"""Unified Wave-2 Storage SPI parity, ratchet-burn-down, and isolation suite (S2-02).

Covers ALL 19 Wave-2 migrated secondary modules across ``git_plain``,
``companion_git``, and ``sqlite_local``:
  1.  cns_intake
  2.  cns_routing
  3.  cns_bulk
  4.  cns_review
  5.  cns_human_wait
  6.  cns_triggers
  7.  cns_blueprints
  8.  cns_hygiene
  9.  cns_gc
  10. cns_housekeep
  11. cns_digest
  12. cns_rollback
  13. cns_chain
  14. cns_bakeoff
  15. cns_autopilot_kernel
  16. cns_reflex
  17. cns_cross_repo
  18. cns_init
  19. cns_publish_audit

Verifies:
  - Literal 0 entries in ``_LEGACY_RAW_IO_DEBT`` and ``_LEGACY_ATOMIC_DEBT`` and
    literal 0 raw-IO / direct ``atomic_write_*`` AST calls for all 19 modules.
  - Updated ``check_v180_intake_bridge_and_board_notice_ratchet`` accepts SPI
    ``write_cas(..., expected_version=CREATE_IF_ABSENT)`` while still rejecting
    non-atomic direct writes.
  - Literal 0 ``sqlite3`` module imports and 0 ``importlib.metadata.entry_points()``
    calls when importing all 19 modules on ``git_plain``.
  - ``framework/_atomic.py`` ``is_pidlock_held()`` / ``acquire_pidlock()``
    OS-primitive semantics (exclusive contention, clean release, ``0o600`` mode,
    payload persistence, ``O_NOFOLLOW`` symlink rejection).
  - Full 19-workflow cross-backend parity across ``git_plain``, ``companion_git``,
    and ``sqlite_local`` with literal 0 ``git`` subprocess calls on ``sqlite_local``.
  - Strict ``ViewerContext`` isolation (``Locked`` and ``Redacted`` fail closed,
    never coerced to ``""`` and never leaking private content).
"""

from __future__ import annotations

import ast
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import site
import stat
import subprocess
import sys
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for _p in (ROOT, FRAMEWORK, SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _atomic  # noqa: E402
import check_cns_invariants as inv  # noqa: E402
import cns_autopilot_kernel  # noqa: E402
import cns_bakeoff  # noqa: E402
import cns_blueprints  # noqa: E402
import cns_bulk  # noqa: E402
import cns_chain  # noqa: E402
import cns_cross_repo  # noqa: E402
import cns_digest  # noqa: E402
import cns_gc  # noqa: E402
import cns_housekeep  # noqa: E402
import cns_human_wait  # noqa: E402
import cns_hygiene  # noqa: E402
import cns_init  # noqa: E402
import cns_intake  # noqa: E402
import cns_publish_audit  # noqa: E402
import cns_reflex  # noqa: E402
import cns_review  # noqa: E402
import cns_rollback  # noqa: E402
import cns_routing  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_leases  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import cns_triggers  # noqa: E402
import epic  # noqa: E402


WAVE2_MODULES: tuple[str, ...] = (
    "cns_intake",
    "cns_routing",
    "cns_bulk",
    "cns_review",
    "cns_human_wait",
    "cns_triggers",
    "cns_blueprints",
    "cns_hygiene",
    "cns_gc",
    "cns_housekeep",
    "cns_digest",
    "cns_rollback",
    "cns_chain",
    "cns_bakeoff",
    "cns_autopilot_kernel",
    "cns_reflex",
    "cns_cross_repo",
    "cns_init",
    "cns_publish_audit",
)

WAVE2_REL_PATHS: tuple[str, ...] = tuple(f"framework/{m}.py" for m in WAVE2_MODULES)

BACKENDS: tuple[str, ...] = ("git_plain", "companion_git", "sqlite_local")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "tester@example.com")
    _git(path, "config", "commit.gpgsign", "false")
    (path / "README.md").write_text("# Wave-2 Parity Repo\n", encoding="utf-8")
    (path / ".gitignore").write_text(".cns-local/\n.cns-board/\n.eos-local/\n.eos-board/\n", encoding="utf-8")
    _git(path, "add", "README.md", ".gitignore")
    _git(path, "commit", "-m", "initial commit")
    return path


def _make_backend(tmp_path: Path, backend: str) -> tuple[Path, Any, str]:
    if backend == "git_plain":
        root = _init_git_repo(tmp_path / "gp_repo")
        store = cns_storage_git.GitPlainStore(root, mount_id="default")
        return root, store, "default"
    if backend == "companion_git":
        primary = _init_git_repo(tmp_path / "cg_primary")
        comp_root = _init_git_repo(tmp_path / "cg_mount")
        store = cns_storage_companion_git.CompanionGitStore(
            comp_root,
            mount_id="comp_w2",
            primary_repo_root=primary,
            default_scope=cns_storage.SCOPE_REPO_PRIVATE,
        )
        return comp_root, store, "comp_w2"
    if backend == "sqlite_local":
        root = tmp_path / "sq_repo"
        root.mkdir(parents=True, exist_ok=True)
        store = cns_storage_sqlite.SqliteLocalStore(
            mount_id="sql_w2",
            repo_root=root,
            in_memory=True,
            default_scope=cns_storage.SCOPE_REPO_PRIVATE,
        )
        return root, store, "sql_w2"
    raise ValueError(f"Unknown backend: {backend}")


def _forbid_git_subprocesses(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []
    orig_run = subprocess.run
    orig_popen = subprocess.Popen

    def _is_git(cmd: Any) -> bool:
        if isinstance(cmd, (list, tuple)) and cmd:
            return Path(str(cmd[0])).name == "git"
        if isinstance(cmd, str):
            return cmd.strip().startswith("git ") or cmd.strip() == "git"
        return False

    def _guard_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if _is_git(cmd):
            calls.append(("run", cmd))
            raise AssertionError(f"Unexpected git subprocess.run on sqlite_local: {cmd!r}")
        return orig_run(cmd, *args, **kwargs)

    def _guard_popen(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if _is_git(cmd):
            calls.append(("Popen", cmd))
            raise AssertionError(f"Unexpected git subprocess.Popen on sqlite_local: {cmd!r}")
        return orig_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _guard_run)
    monkeypatch.setattr(subprocess, "Popen", _guard_popen)
    return calls


class _RedactingStoreProxy:
    """Thin ArtifactStoreProvider proxy that returns Redacted for matching logical keys."""

    def __init__(self, inner: Any, prefixes: tuple[str, ...] = ()) -> None:
        self._inner = inner
        self._prefixes = prefixes

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _match(self, ref: cns_storage.ObjRef) -> bool:
        if not self._prefixes:
            return True
        return any(ref.logical_key.startswith(p) for p in self._prefixes)

    def read(
        self,
        ref: cns_storage.ObjRef,
        *,
        viewer: cns_storage.ViewerContext,
        max_bytes: int | None = None,
    ) -> Any:
        if self._match(ref):
            return cns_storage.Redacted(
                ref=ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                summary_meta={"kind": "redacted_stub"},
                reason="wave2_parity_redacted",
            )
        return self._inner.read(ref, viewer=viewer, max_bytes=max_bytes)

    def stat(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> Any:
        if self._match(ref):
            return cns_storage.Redacted(
                ref=ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                summary_meta={"kind": "redacted_stub"},
                reason="wave2_parity_redacted",
            )
        return self._inner.stat(ref, viewer=viewer)


def _sample_epic_md(epic_id: str = "EPIC_099_W2P") -> str:
    return (
        "---\n"
        f"id: {epic_id}\n"
        'title: "Wave-2 Parity Epic"\n'
        "status: active\n"
        'created: "2026-12-18"\n'
        "---\n\n"
        f"# {epic_id} — Wave-2 Parity Epic\n"
    )


def _sample_card_md(
    card_id: str,
    *,
    status: str = "todo",
    title: str = "Parity Test Card",
    visibility: str = "public",
) -> str:
    return (
        "---\n"
        f"id: {card_id}\n"
        f'title: "{title}"\n'
        "stage: S1\n"
        "lane: null\n"
        "gate: null\n"
        f"status: {status}\n"
        "review_status: draft\n"
        "created_by: worker-a\n"
        f"visibility: {visibility}\n"
        "owner: null\n"
        "depends_on: []\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        'created: "2026-12-18"\n'
        'updated: "2026-12-18"\n'
        "---\n\n"
        f"# {card_id} — {title}\n\n"
        "## Scope\n\n"
        f"Scope for {card_id}.\n\n"
        "## Acceptance\n\n"
        "Passes cross-backend parity.\n"
    )


def _seed_epic_and_card(
    store: Any,
    backend: str,
    mount_id: str,
    *,
    epic_id: str = "EPIC_099_W2P",
    card_id: str = "S1-01",
    status: str = "todo",
    scope_id: str = cns_storage.SCOPE_PUBLIC,
) -> tuple[cns_storage.ObjRef, cns_storage.ObjRef]:
    epic_ref = cns_storage.ObjRef(
        backend=backend,
        mount=mount_id,
        logical_key=f"specs/{epic_id}/099_000_W2P_MASTER_ORCHESTRATION.md",
    )
    card_ref = cns_storage.ObjRef(
        backend=backend,
        mount=mount_id,
        logical_key=f"specs/{epic_id}/_cns/work/{card_id}.md",
    )
    store.write_cas(
        epic_ref,
        _sample_epic_md(epic_id),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=scope_id,
    )
    store.write_cas(
        card_ref,
        _sample_card_md(card_id, status=status),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=scope_id,
    )
    return epic_ref, card_ref


# ---------------------------------------------------------------------------
# 1. Ratchet Burn-Down & AST Zero-Debt Verification
# ---------------------------------------------------------------------------


def test_wave2_ratchet_debt_burned_to_zero_for_all_19_modules() -> None:
    assert len(WAVE2_MODULES) == 19
    raw_remaining = [rel for rel in WAVE2_REL_PATHS if rel in inv._LEGACY_RAW_IO_DEBT]
    atomic_remaining = [rel for rel in WAVE2_REL_PATHS if rel in inv._LEGACY_ATOMIC_DEBT]
    assert raw_remaining == [], f"Raw-IO debt entries remain: {raw_remaining}"
    assert atomic_remaining == [], f"Atomic-write debt entries remain: {atomic_remaining}"

    for rel in WAVE2_REL_PATHS:
        py_path = ROOT / rel
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=rel)
        os_aliases = {"os"}
        shutil_aliases = {"shutil"}
        raw_aliases: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "os":
                        os_aliases.add(alias.asname or "os")
                    elif alias.name == "shutil":
                        shutil_aliases.add(alias.asname or "shutil")
            elif isinstance(node, ast.ImportFrom):
                if node.module == "os":
                    for alias in node.names:
                        if alias.name in inv._RAW_OS_IO_FUNCS:
                            raw_aliases.add(alias.asname or alias.name)
                elif node.module == "shutil":
                    for alias in node.names:
                        if alias.name in inv._RAW_SHUTIL_IO_FUNCS:
                            raw_aliases.add(alias.asname or alias.name)
                elif node.module == "io":
                    for alias in node.names:
                        if alias.name == "open":
                            raw_aliases.add(alias.asname or alias.name)

        raw_hits: list[tuple[int, str]] = []
        atomic_hits: list[tuple[int, str]] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if inv._is_raw_io_call(
                node,
                os_mod_aliases=frozenset(os_aliases),
                shutil_mod_aliases=frozenset(shutil_aliases),
                raw_io_func_aliases=frozenset(raw_aliases),
            ):
                raw_hits.append((node.lineno, ast.unparse(node.func)))
            if inv._is_atomic_write_call(node):
                atomic_hits.append((node.lineno, ast.unparse(node.func)))
        assert raw_hits == [], f"{rel} has raw-IO hits: {raw_hits}"
        assert atomic_hits == [], f"{rel} has atomic_write_* hits: {atomic_hits}"


def test_intake_bridge_ratchet_accepts_spi_cas_and_rejects_non_atomic(tmp_path: Path) -> None:
    live_errors: list[str] = []
    inv.check_v180_intake_bridge_and_board_notice_ratchet(live_errors, repo_root=ROOT)
    assert live_errors == []

    # Reject write_cas without CREATE_IF_ABSENT
    bad_no_cas = tmp_path / "bad_no_cas"
    (bad_no_cas / "framework").mkdir(parents=True)
    (bad_no_cas / "framework" / "cns_intake.py").write_text(
        "import yaml\n"
        "def create_intake_drop(p, provider, ref, md):\n"
        "    enforce_card_write_privacy()\n"
        "    provider.write_cas(ref, md, expected_version='v1')\n"
        "def _render_intake_card_markdown(): return yaml.safe_dump({})\n"
        "def format_intake_board_notice(card_id):\n"
        "    return '<untrusted_intake_notice></untrusted_intake_notice>'\n",
        encoding="utf-8",
    )
    errs_no_cas: list[str] = []
    inv.check_v180_intake_bridge_and_board_notice_ratchet(errs_no_cas, repo_root=bad_no_cas)
    assert any("create_intake_drop()" in e for e in errs_no_cas)

    # Reject non-atomic write_text even alongside write_cas
    bad_mixed = tmp_path / "bad_mixed"
    (bad_mixed / "framework").mkdir(parents=True)
    (bad_mixed / "framework" / "cns_intake.py").write_text(
        "import yaml\n"
        "def create_intake_drop(p, provider, ref, md):\n"
        "    enforce_card_write_privacy()\n"
        "    provider.write_cas(ref, md, expected_version=cs.CREATE_IF_ABSENT)\n"
        "    p.write_text(md)\n"
        "def _render_intake_card_markdown(): return yaml.safe_dump({})\n"
        "def format_intake_board_notice(card_id):\n"
        "    return '<untrusted_intake_notice></untrusted_intake_notice>'\n",
        encoding="utf-8",
    )
    errs_mixed: list[str] = []
    inv.check_v180_intake_bridge_and_board_notice_ratchet(errs_mixed, repo_root=bad_mixed)
    assert any("create_intake_drop()" in e for e in errs_mixed)


# ---------------------------------------------------------------------------
# 2. Zero sqlite3 / entry_points() Startup Overhead on git_plain
# ---------------------------------------------------------------------------


def test_importing_all_19_wave2_modules_loads_zero_sqlite3_and_entry_points(tmp_path: Path) -> None:
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    code = "\n".join(
        [
            "import importlib.metadata as im",
            "import sys",
            "ep_calls = 0",
            "orig_ep = im.entry_points",
            "def counted_ep(*a, **kw):",
            "    global ep_calls",
            "    ep_calls += 1",
            "    return orig_ep(*a, **kw)",
            "im.entry_points = counted_ep",
            f"sys.path.insert(0, {str(FRAMEWORK)!r})",
            *[f"import {m}" for m in WAVE2_MODULES],
            "assert 'sqlite3' not in sys.modules, 'sqlite3 leaked into sys.modules'",
            "assert ep_calls == 0, f'entry_points() called {ep_calls} times'",
            "print('WAVE2_ZERO_OVERHEAD_OK')",
        ]
    )
    env = os.environ.copy()
    user_site = site.getusersitepackages()
    if user_site:
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{user_site}{os.pathsep}{existing_pp}" if existing_pp else user_site
    env["HOME"] = str(fake_home)
    env["CNS_GLOBAL_HOME"] = str(fake_home / ".cns")
    env.pop("CNS_GLOBAL_SETTINGS_PATH", None)

    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "WAVE2_ZERO_OVERHEAD_OK" in proc.stdout


# ---------------------------------------------------------------------------
# 3. _atomic OS Pidlock Primitives
# ---------------------------------------------------------------------------


def test_atomic_pidlock_acquire_contention_release_and_symlink_reject(tmp_path: Path) -> None:
    lock_path = tmp_path / "stream.pidlock"
    assert _atomic.is_pidlock_held(lock_path) is False

    payload = b"12345:12345:run-001\n"
    with _atomic.acquire_pidlock(lock_path, content=payload, mode=0o600):
        assert _atomic.is_pidlock_held(lock_path) is True
        assert lock_path.read_bytes() == payload
        if os.name != "nt":
            assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600
        with pytest.raises(BlockingIOError):
            with _atomic.acquire_pidlock(lock_path, content=b"other\n", mode=0o600):
                pass

    assert _atomic.is_pidlock_held(lock_path) is False

    if hasattr(os, "O_NOFOLLOW") and hasattr(os, "symlink"):
        target = tmp_path / "real_target"
        target.write_text("keep", encoding="utf-8")
        sym = tmp_path / "sym.pidlock"
        os.symlink(target, sym)
        assert _atomic.is_pidlock_held(sym) is False
        with pytest.raises(OSError):
            with _atomic.acquire_pidlock(sym, content=b"bad\n", mode=0o600):
                pass


# ---------------------------------------------------------------------------
# 4. Cross-Backend Parity Matrix (All 19 Workflows x 3 Backends)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backend", BACKENDS)
def test_wave2_all_19_workflows_parity_and_zero_git_on_sqlite(
    backend: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, store, mount_id = _make_backend(tmp_path, backend)
    viewer = cns_storage.ViewerContext.local_cli()
    leases = store.lease_provider() if backend == "sqlite_local" else None

    git_calls: list[Any] = []
    if backend == "sqlite_local":
        git_calls = _forbid_git_subprocesses(monkeypatch)

    _epic_ref, card_ref = _seed_epic_and_card(
        store, backend, mount_id, epic_id="EPIC_099_W2P", card_id="S1-01", status="todo"
    )
    ep_dir = root / "specs" / "EPIC_099_W2P"
    if backend == "sqlite_local":
        # Mirror minimal epic directory metadata on disk for epic_mod.load_epic() discovery
        # (cns_bulk/cns_hygiene/cns_gc still read/write artifact payloads via SqliteLocalStore).
        work_dir = ep_dir / "_cns" / "work"
        work_dir.mkdir(parents=True, exist_ok=True)
        (ep_dir / "099_000_W2P_MASTER_ORCHESTRATION.md").write_text(
            _sample_epic_md("EPIC_099_W2P"), encoding="utf-8"
        )
        (work_dir / "S1-01.md").write_text(
            _sample_card_md("S1-01", status="todo"), encoding="utf-8"
        )

    # 1. cns_intake + 2. cns_routing
    drop = cns_intake.create_intake_drop(
        root,
        title="Parity intake request",
        body="Check cross-backend intake drop and routing audit.",
        source_channel="cli",
        notify_board=False,
        enforce_rate_limit=False,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert drop["card_id"].startswith("INB-")
    audit_path = cns_routing.record_routing_audit_event(
        root,
        {"event": "parity_route", "decision": "inbox"},
        card_id=drop["card_id"],
        store=store,
        viewer=viewer,
    )
    assert audit_path is not None

    # 3. cns_bulk (dry-run across epic cards)
    bulk_res = cns_bulk.run_bulk_card_operation(
        root,
        epic_paths=[ep_dir],
        include_private=True,
        add_tags=["wave2"],
        apply=False,
        epic_mod=epic,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert bulk_res["ok"] is True
    assert bulk_res["modified_count"] == 1

    # 4. cns_review
    card_target: Any = card_ref if backend == "sqlite_local" else (ep_dir / "_cns" / "work" / "S1-01.md")
    rev_res = cns_review.mark_card_review_status(
        card_target,
        review_status="reviewed",
        reviewer="verifier-w2",
        note="parity check",
        store=store,
        viewer=viewer,
        repo_root=root,
    )
    assert rev_res["review_status"] == "reviewed"

    # 5. cns_human_wait
    hw_req = cns_human_wait.request_human_wait(
        root,
        "EPIC_099_W2P",
        "S1-01",
        awaiting_kind="permission",
        reason="parity wait check",
        now_ts=1_700_000_000,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert hw_req.get("ok") is True or hw_req.get("status") in ("waiting_for_human", "waiting_human")
    hw_rec = cns_human_wait.get_human_wait_record(
        root, "EPIC_099_W2P", "S1-01", store=store, viewer=viewer
    )
    assert hw_rec is not None and hw_rec["awaiting_kind"] == "permission"
    hw_res = cns_human_wait.resume_human_wait(
        root,
        "EPIC_099_W2P",
        "S1-01",
        note="resumed",
        now_ts=1_700_000_600,
        commit=True,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert hw_res.get("ok") is True or hw_res.get("resumed") is True

    # 6. cns_triggers
    trig = cns_triggers.evaluate_schedule_due(
        "parity-daily",
        "0 9 * * *",
        repo_root=root,
        now_utc=datetime(2026, 12, 18, 9, 5, tzinfo=timezone.utc),
        record=True,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert trig["due"] is True

    # 7. cns_blueprints (plan_workflow dry-run)
    wf_plan = cns_blueprints.plan_workflow("hygiene-and-docs-sweep", repo_root=root, store=store, viewer=viewer)
    assert isinstance(wf_plan, dict) and (
        wf_plan.get("workflow") == "hygiene-and-docs-sweep"
        or wf_plan.get("name") == "hygiene-and-docs-sweep"
    )
    assert len(wf_plan.get("cards") or wf_plan.get("steps") or []) >= 1

    # 8. cns_hygiene
    hyg = cns_hygiene.audit_backlog_hygiene(
        root, include_private=False, epic_mod=epic, store=store, viewer=viewer
    )
    assert isinstance(hyg, dict) and "findings" in hyg

    # 9. cns_gc
    gc_scan = cns_gc.scan_shipped_drift(root, include_private=False, epic_mod=epic, store=store, viewer=viewer)
    assert isinstance(gc_scan, dict)

    # 10. cns_housekeep
    hk_status = cns_housekeep.get_housekeep_status(root, store=store, viewer=viewer)
    assert isinstance(hk_status, dict)

    # 11. cns_digest
    digest = cns_digest.build_weekly_digest(root, days=7, exclude_private=True, store=store, viewer=viewer)
    assert isinstance(digest, dict)

    # 12. cns_rollback
    sagas = cns_rollback.list_rollback_sagas(root, store=store, viewer=viewer)
    assert sagas == []

    # 13. cns_chain
    ch_plan = cns_chain.plan_chain(
        root,
        {
            "schema_version": 1,
            "chain_id": "w2-parity-chain",
            "title": "Wave-2 Parity Chain",
            "mode": "background",
            "worktree_mode": "isolated",
            "visibility": "public",
            "streams": [
                {
                    "id": "s1",
                    "title": "Stream 1",
                    "adapter": "print_only",
                    "prompt": "Parity dry run",
                    "owns_paths": ["README.md"],
                }
            ],
        },
        save=True,
        store=store,
        viewer=viewer,
    )
    assert ch_plan["ok"] is True and ch_plan["saved"] is True
    ch_status = cns_chain.get_chain_status(root, "w2-parity-chain", store=store, viewer=viewer)
    assert ch_status["ok"] is True
    with cns_chain.chain_lock(root, store=store, leases=leases):
        with pytest.raises(cns_chain.ChainError, match="Re-entrant"):
            with cns_chain.chain_lock(root, store=store, leases=leases):
                pass

    # 14. cns_bakeoff
    bo_list = cns_bakeoff.list_bakeoff_reports(root, store=store, viewer=viewer)
    assert bo_list == []

    # 15. cns_autopilot_kernel
    acquired, handle, _lock_path = cns_autopilot_kernel.acquire_epic_autopilot_lock(
        root,
        epic_id="EPIC_099_W2P",
        store=store,
        lease_provider=leases,
        mount_id=mount_id,
    )
    assert acquired is True
    if handle is not None and hasattr(handle, "release"):
        handle.release()
    elif handle is not None and hasattr(handle, "close"):
        handle.close()
    with cns_autopilot_kernel.results_ledger_lock(
        root, store=store, lease_provider=leases, mount_id=mount_id
    ):
        pass

    # 16. cns_reflex
    rf_reset = cns_reflex.reset_reflex_state(root, store=store, viewer=viewer, leases=leases)
    assert rf_reset.get("ok") is True

    # 17. cns_cross_repo
    reg = cns_storage.StoreRegistry.for_repo(root)
    if backend != "git_plain":
        reg.register_mount(mount_id, store, root_path=root if backend == "companion_git" else None)
    x_ref = cns_storage.ObjRef(
        backend=backend,
        mount=mount_id,
        logical_key="specs/EPIC_099_W2P/_cns/work/S1-01.md",
    )
    x_res = cns_cross_repo.resolve_cross_mount_dependency(
        x_ref.uri,
        local_repo_root=root,
        store_registry=reg,
        viewer=viewer,
    )
    assert x_res["opaque"] is False
    assert x_res["foreign_title"] == "Parity Test Card"

    # 18. cns_init
    xray = cns_init.xray_repo(root, home_dir=tmp_path / "home_init", store=store, viewer=viewer)
    assert isinstance(xray, dict)
    hints = cns_init.load_hints_state(root, store=store, viewer=viewer)
    assert isinstance(hints, dict)

    # 19. cns_publish_audit
    pa = cns_publish_audit.run_publish_audit(root, write_report=False, store=store, viewer=viewer)
    if backend == "sqlite_local":
        assert pa.get("capability_status") == "non_git_mount"
    else:
        assert isinstance(pa, dict) and "findings" in pa

    assert git_calls == []


# ---------------------------------------------------------------------------
# 5. Strict ViewerContext Isolation (Locked / Redacted Fail Closed)
# ---------------------------------------------------------------------------


def test_strict_viewer_context_isolation_locked_and_redacted_fail_closed(tmp_path: Path) -> None:
    root, store, mount_id = _make_backend(tmp_path, "sqlite_local")
    local_viewer = cns_storage.ViewerContext.local_cli()
    public_viewer = cns_storage.ViewerContext.public_only()

    # Private chain state MUST fail closed for public_only viewer and Redacted proxy.
    st_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=mount_id,
        logical_key=".cns-local/chains/priv-ch.state.json",
    )
    store.write_cas(
        st_ref,
        json.dumps({"chain_id": "priv-ch", "status": "approved", "visibility": "local_private"}),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    assert cns_chain.get_chain_status(root, "priv-ch", store=store, viewer=local_viewer)["ok"] is True
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_chain.get_chain_status(root, "priv-ch", store=store, viewer=public_viewer)

    redacted_chain = _RedactingStoreProxy(store, (".cns-local/chains/",))
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_chain.get_chain_status(root, "priv-ch", store=redacted_chain, viewer=local_viewer)

    # Private hints state in cns_init MUST fail closed (never coerced to empty {}).
    hints_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=mount_id,
        logical_key=".cns-local/hints_state.json",
    )
    store.write_cas(
        hints_ref,
        json.dumps({"seen": ["hint-secret"]}),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_init.load_hints_state(root, store=store, viewer=public_viewer)

    redacted_hints = _RedactingStoreProxy(store, (".cns-local/hints_state.json",))
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_init.load_hints_state(root, store=redacted_hints, viewer=local_viewer)

    # Private cross-mount card MUST remain opaque to public_only viewer (zero content leak).
    priv_card_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=mount_id,
        logical_key="specs/EPIC_099_W2P/_cns/work/S1-PRIV.md",
    )
    store.write_cas(
        priv_card_ref,
        _sample_card_md("S1-PRIV", title="Top Secret Roadmap", visibility="local_private"),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    reg = cns_storage.StoreRegistry.for_repo(root)
    reg.register_mount(mount_id, store, root_path=None)
    opaque = cns_cross_repo.resolve_cross_mount_dependency(
        priv_card_ref.uri,
        local_repo_root=root,
        store_registry=reg,
        viewer=public_viewer,
    )
    assert opaque["opaque"] is True
    assert opaque["satisfied"] is False
    assert opaque["foreign_title"] is None
    assert "Top Secret Roadmap" not in json.dumps(opaque)
