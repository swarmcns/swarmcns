"""Wave-2 Storage SPI parity, fail-closed 3-state read, and zero-overhead tests (S1-01).

Covers:
  - framework/cns_intake.py
  - framework/cns_routing.py
  - framework/cns_bulk.py
  - framework/cns_review.py
  - framework/cns_human_wait.py
  - framework/cns_triggers.py

Verifies:
  1. Zero raw-IO and zero atomic-write AST hits across all 6 migrated modules.
  2. Literal 0 sqlite3 / importlib.metadata imports on default git_plain startup.
  3. End-to-end parity across git_plain, companion_git, and sqlite_local.
  4. Non-bypassable #1 Inbox quarantine and PRIV-06 promoted_from linkage.
  5. Fail-closed Locked and Redacted ReadResult handling (never coerced to "").
  6. Zero git subprocess calls on sqlite_local.
"""

from __future__ import annotations

import ast
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cns_bulk
import cns_config
import cns_human_wait
import cns_intake
import cns_review
import cns_routing
import cns_storage
import cns_storage_companion_git
import cns_storage_git
import cns_storage_leases
import cns_storage_sqlite
import cns_triggers
import check_cns_invariants as ci


MIGRATED_MODULES: tuple[str, ...] = (
    "framework/cns_intake.py",
    "framework/cns_routing.py",
    "framework/cns_bulk.py",
    "framework/cns_review.py",
    "framework/cns_human_wait.py",
    "framework/cns_triggers.py",
)


class _RedactingStoreWrapper:
    """Thin ArtifactStoreProvider proxy that returns Redacted on read/stat."""

    def __init__(self, inner: Any, *, redact_keys: set[str] | None = None) -> None:
        self._inner = inner
        self._redact_keys = redact_keys

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _should_redact(self, ref: cns_storage.ObjRef) -> bool:
        if self._redact_keys is None:
            return True
        return ref.logical_key in self._redact_keys

    def read(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext, max_bytes: int | None = None) -> Any:
        if self._should_redact(ref):
            return cns_storage.Redacted(
                ref=ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                summary_meta={"kind": "redacted_stub"},
                reason="test_policy_redacted",
            )
        return self._inner.read(ref, viewer=viewer, max_bytes=max_bytes)

    def stat(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> Any:
        if self._should_redact(ref):
            return cns_storage.Redacted(
                ref=ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                summary_meta={"kind": "redacted_stub"},
                reason="test_policy_redacted",
            )
        return self._inner.stat(ref, viewer=viewer)


def _init_repo_dir(base: Path, *, git_init: bool = False) -> Path:
    repo = base / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n.cns-board/\n", encoding="utf-8")
    (repo / "cns").mkdir(exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: spi_wave2_test\nprivacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    if git_init:
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def _make_backend(backend: str, tmp_path: Path) -> tuple[Path, Any, Any, cns_storage.ViewerContext]:
    repo = _init_repo_dir(tmp_path / backend, git_init=(backend in ("git_plain", "companion_git")))
    viewer = cns_storage.ViewerContext.local_cli()
    if backend == "git_plain":
        store: Any = cns_storage_git.GitPlainStore(repo)
        leases: Any = cns_storage_leases.GitPlainLeaseProvider(repo)
        return repo, store, leases, viewer
    if backend == "companion_git":
        comp_root = tmp_path / f"{backend}_mount"
        comp_root.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(comp_root)], check=True)
        (comp_root / ".gitignore").write_text(".cns-local/\n.eos-local/\n.cns-board/\n", encoding="utf-8")
        store = cns_storage_companion_git.CompanionGitStore(
            comp_root,
            mount_id="comp",
            primary_repo_root=repo,
            default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
        )
        leases = cns_storage_companion_git.CompanionGitLeaseProvider(
            comp_root,
            mount_id="comp",
            primary_repo_root=repo,
        )
        return comp_root, store, leases, viewer
    if backend == "sqlite_local":
        store = cns_storage_sqlite.SqliteLocalStore(
            mount_id="sqlm",
            repo_root=repo,
            in_memory=True,
            default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
        )
        leases = store.lease_provider()
        return repo, store, leases, viewer
    raise ValueError(backend)


def _create_epic_and_card(repo: Path, *, epic_id: str = "EPIC_001_TST", card_id: str = "S1-01") -> tuple[Path, Path]:
    ep_dir = repo / "specs" / epic_id
    cns_dir = ep_dir / "_cns"
    work_dir = cns_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (cns_dir / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: Test Epic\nstatus: active\n---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    (cns_dir / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (cns_dir / "STATE.md").write_text("# State\n", encoding="utf-8")
    card_path = work_dir / f"{card_id}.md"
    card_path.write_text(
        f"---\n"
        f"id: {card_id}\n"
        f"title: \"Wave 2 SPI card\"\n"
        f"kind: task\n"
        f"stage: S1\n"
        f"lane: null\n"
        f"gate: null\n"
        f"status: todo\n"
        f"owner: null\n"
        f"depends_on: []\n"
        f"decisions: []\n"
        f"spec: []\n"
        f"evidence: []\n"
        f"tags: [alpha]\n"
        f"review_status: draft\n"
        f"created_by: worker-a\n"
        f"created: \"2026-12-18\"\n"
        f"updated: \"2026-12-18\"\n"
        f"---\n\n"
        f"# {card_id} — Wave 2 SPI card\n\n"
        f"## Scope\n\nVerify Wave 2 SPI parity.\n\n"
        f"## Acceptance\n\nTests pass.\n\n"
        f"## Key facts\n\nNone.\n\n"
        f"## History\n\n- 2026-12-18 10:00 ET — created.\n\n"
        f"## Remaining\n\nNone.\n",
        encoding="utf-8",
    )
    return ep_dir, card_path


def _block_git_subprocesses(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []
    real_run = subprocess.run

    def _guarded(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(cmd, (list, tuple)) and cmd and Path(str(cmd[0])).name == "git":
            calls.append([str(x) for x in cmd])
            raise AssertionError(f"Unexpected git subprocess call on sqlite_local: {cmd!r}")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _guarded)
    return calls


# ---------------------------------------------------------------------------
# 1. AST Raw-IO & Atomic-Write Zero-Hit Verification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rel_path", MIGRATED_MODULES)
def test_migrated_modules_zero_raw_io_and_zero_atomic_calls(rel_path: str) -> None:
    p = REPO_ROOT / rel_path
    src = p.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=rel_path)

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
                    if alias.name in ci._RAW_OS_IO_FUNCS:
                        raw_aliases.add(alias.asname or alias.name)
            elif node.module == "shutil":
                for alias in node.names:
                    if alias.name in ci._RAW_SHUTIL_IO_FUNCS:
                        raw_aliases.add(alias.asname or alias.name)
            elif node.module == "io":
                for alias in node.names:
                    if alias.name == "open":
                        raw_aliases.add(alias.asname or alias.name)

    raw_hits = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and ci._is_raw_io_call(
            node,
            os_mod_aliases=frozenset(os_aliases),
            shutil_mod_aliases=frozenset(shutil_aliases),
            raw_io_func_aliases=frozenset(raw_aliases),
        )
    ]
    atomic_hits = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and ci._is_atomic_write_call(node)
    ]
    assert raw_hits == [], f"{rel_path} still has raw-IO calls at lines {raw_hits}"
    assert atomic_hits == [], f"{rel_path} still has direct atomic_write_* calls at lines {atomic_hits}"


# ---------------------------------------------------------------------------
# 2. Zero sqlite3 / entry_points Startup Overhead on git_plain
# ---------------------------------------------------------------------------


def test_zero_sqlite3_and_entry_points_overhead_on_git_plain(tmp_path: Path) -> None:
    repo = _init_repo_dir(tmp_path)
    code = (
        f"import sys; sys.path.insert(0, {str(FRAMEWORK_DIR)!r}); "
        "import cns_intake, cns_routing, cns_bulk, cns_review, cns_human_wait, cns_triggers; "
        f"cns_human_wait.list_active_human_waits({str(repo)!r}); "
        f"cns_triggers.evaluate_schedule_due('test:zero', '@daily', repo_root={str(repo)!r}, record=False); "
        f"cns_routing.load_routing_config({str(repo)!r}); "
        "assert 'sqlite3' not in sys.modules, 'sqlite3 imported on git_plain'; "
        "assert 'importlib.metadata' not in sys.modules, 'importlib.metadata imported on git_plain'; "
        "print('ZERO_OVERHEAD_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "ZERO_OVERHEAD_OK" in proc.stdout


# ---------------------------------------------------------------------------
# 3. Cross-Backend Parity (git_plain, companion_git, sqlite_local)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_intake_drop_quarantine_and_routing_audit_parity(backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, store, leases, viewer = _make_backend(backend, tmp_path)
    if backend == "sqlite_local":
        _block_git_subprocesses(monkeypatch)

    drop = cns_intake.create_intake_drop(
        repo,
        title="External bug report about billing refund",
        body="Please refund invoice #123.",
        source_channel="cli",
        sender="ext-user",
        notify_board=False,
        now_ts=1766000000.0,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert drop["card_id"].startswith("INB-")
    assert drop["quarantine"] is True
    assert drop["auto_dispatch"] is False

    # Routing executable code without human promotion MUST fail closed to inbox quarantine
    rt = cns_routing.resolve_intake_route(
        repo,
        title="Run arbitrary code change",
        body="Modify framework/epic.py directly",
        target_stream="EPIC_999_TST",
        has_human_promotion=False,
        trust_tier="untrusted_external",
        resolve_dns=False,
    )
    assert rt["quarantined_to_inbox"] is True
    assert rt["gate_decision"] == "quarantine_executable_unpromoted"

    audit_path = cns_routing.record_routing_audit_event(
        repo,
        rt["audit_record"],
        card_id=drop["card_id"],
        store=store,
        viewer=viewer,
    )
    assert audit_path is not None
    if backend == "sqlite_local":
        ref = cns_storage.ObjRef(
            backend=store.capabilities().backend_id,
            mount=store.mount_id,
            logical_key=".cns-local/intake_routing_audit.json",
        )
        res = store.read(ref, viewer=viewer)
        payload = json.loads(cns_storage.unwrap_readable(res).as_text())
        assert payload["events"][-1]["card_id"] == drop["card_id"]
        # Fail-closed check: public viewer cannot read local_private audit log
        pub_viewer = cns_storage.ViewerContext.public_only()
        locked_res = store.read(ref, viewer=pub_viewer)
        assert isinstance(locked_res, cns_storage.Locked)
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_routing.record_routing_audit_event(
                repo,
                rt["audit_record"],
                card_id="INB-LOCKED",
                store=store,
                viewer=pub_viewer,
            )
    else:
        assert audit_path.is_file()
        if os.name != "nt":
            assert stat.S_IMODE(audit_path.stat().st_mode) == 0o600


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_review_status_parity_and_fail_closed(backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, store, _leases, viewer = _make_backend(backend, tmp_path)
    if backend == "sqlite_local":
        _block_git_subprocesses(monkeypatch)
        ref = cns_storage.ObjRef(
            backend=store.capabilities().backend_id,
            mount=store.mount_id,
            logical_key="specs/EPIC_001_TST/_cns/work/S1-01.md",
        )
        card_text = (
            "---\nid: S1-01\ntitle: In-DB card\nstatus: todo\n"
            "review_status: draft\ncreated_by: worker-a\n---\n\n# S1-01\n\nBody.\n"
        )
        store.write_cas(
            ref,
            card_text,
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        )
        target: Any = ref
    else:
        _ep, target = _create_epic_and_card(repo)

    # Fail-closed self-review denial
    with pytest.raises(cns_review.ReviewTransitionError):
        cns_review.mark_card_review_status(
            target,
            review_status="reviewed",
            reviewer="worker-a",
            owner_override=False,
            store=store,
            viewer=viewer,
            repo_root=repo,
        )

    # Distinct reviewer succeeds
    res = cns_review.mark_card_review_status(
        target,
        review_status="reviewed",
        reviewer="verifier-neon",
        note="Verified across backends",
        store=store,
        viewer=viewer,
        repo_root=repo,
    )
    assert res["ok"] is True
    assert res["review_status"] == "reviewed"

    # Locked viewer fails closed (never coerces to "")
    if backend == "sqlite_local":
        pub_viewer = cns_storage.ViewerContext.public_only()
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_review.mark_card_review_status(
                target,
                review_status="draft",
                reviewer="verifier-neon",
                store=store,
                viewer=pub_viewer,
                repo_root=repo,
            )

    # Redacted ReadResult fails closed
    redacted_store = _RedactingStoreWrapper(store)
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_review.mark_card_review_status(
            target,
            review_status="draft",
            reviewer="verifier-neon",
            store=redacted_store,
            viewer=viewer,
            repo_root=repo,
        )


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_human_wait_and_resume_parity(backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, store, leases, viewer = _make_backend(backend, tmp_path)
    if backend == "sqlite_local":
        _block_git_subprocesses(monkeypatch)

    req = cns_human_wait.request_human_wait(
        repo,
        "EPIC_001_TST",
        "S1-01",
        awaiting_kind="permission",
        reason="Approve prod key rotation",
        actor="agent",
        reminder_threshold_minutes=15.0,
        now_ts=1000.0,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert req["ok"] is True
    assert req["status"] == "waiting_for_human"
    assert cns_human_wait.is_human_wait_exempt_from_reclaim(
        repo, "EPIC_001_TST", "S1-01", store=store, viewer=viewer
    ) is True

    eff_mins = cns_human_wait.compute_effective_wall_minutes(
        repo,
        "EPIC_001_TST",
        "S1-01",
        total_elapsed_seconds=1200.0,
        now_ts=1600.0,
        store=store,
        viewer=viewer,
    )
    assert abs(eff_mins - 10.0) < 0.01

    rem = cns_human_wait.evaluate_human_wait_reminder(
        repo,
        "EPIC_001_TST",
        "S1-01",
        now_ts=2000.0,
        record_sent=True,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert rem["should_remind"] is True
    assert rem["recorded"] is True

    # Non-human resume denied
    with pytest.raises(cns_human_wait.HumanWaitPermissionError):
        cns_human_wait.resume_human_wait(
            repo,
            "EPIC_001_TST",
            "S1-01",
            actor="agent",
            now_ts=2200.0,
            store=store,
            viewer=viewer,
            leases=leases,
        )

    resumed = cns_human_wait.resume_human_wait(
        repo,
        "EPIC_001_TST",
        "S1-01",
        actor="human",
        note="Approved",
        now_ts=2200.0,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert resumed["status"] == "resumed"
    assert abs(resumed["paused_wall_seconds"] - 1200.0) < 0.01

    # Redacted ReadResult fails closed
    redacted_store = _RedactingStoreWrapper(store)
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_human_wait.get_human_wait_record(
            repo, "EPIC_001_TST", "S1-01", store=redacted_store, viewer=viewer
        )

    # Uncleared viewer fails closed on sqlite_local
    if backend == "sqlite_local":
        pub_viewer = cns_storage.ViewerContext.public_only()
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_human_wait.get_human_wait_record(
                repo, "EPIC_001_TST", "S1-01", store=store, viewer=pub_viewer
            )


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_triggers_schedule_and_wake_on_parity(backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, store, leases, viewer = _make_backend(backend, tmp_path)
    if backend == "sqlite_local":
        _block_git_subprocesses(monkeypatch)
        # Seed pure in-DB cards (zero files on disk!)
        done_ref = cns_storage.ObjRef(
            backend=store.capabilities().backend_id,
            mount=store.mount_id,
            logical_key="specs/EPIC_001_TST/_cns/work/S1-01.md",
        )
        wait_ref = cns_storage.ObjRef(
            backend=store.capabilities().backend_id,
            mount=store.mount_id,
            logical_key="specs/EPIC_001_TST/_cns/work/S1-02.md",
        )
        tag_ref = cns_storage.ObjRef(
            backend=store.capabilities().backend_id,
            mount=store.mount_id,
            logical_key="specs/EPIC_001_TST/_cns/work/S1-03.md",
        )
        store.write_cas(
            done_ref,
            "---\nid: S1-01\ntitle: Done blocker\nstatus: done\n---\n\n# S1-01\n",
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=cns_storage.SCOPE_PUBLIC,
        )
        store.write_cas(
            wait_ref,
            "---\nid: S1-02\ntitle: Waiting card\nstatus: deferred\nwake_on:\n  card_done: EPIC_001_TST/S1-01\n---\n\n# S1-02\n",
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=cns_storage.SCOPE_PUBLIC,
        )
        store.write_cas(
            tag_ref,
            "---\nid: S1-03\ntitle: Tag waiter\nstatus: deferred\nwake_on:\n  git_tag: v9.9.9\n---\n\n# S1-03\n",
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=cns_storage.SCOPE_PUBLIC,
        )
    else:
        ep_dir, _c1 = _create_epic_and_card(repo, card_id="S1-01")
        (ep_dir / "_cns" / "work" / "S1-01.md").write_text(
            "---\nid: S1-01\ntitle: Done blocker\nstatus: done\n---\n\n# S1-01\n",
            encoding="utf-8",
        )
        (ep_dir / "_cns" / "work" / "S1-02.md").write_text(
            "---\nid: S1-02\ntitle: Waiting card\nstatus: deferred\nwake_on:\n  card_done: EPIC_001_TST/S1-01\n---\n\n# S1-02\n",
            encoding="utf-8",
        )

    scan = cns_triggers.scan_repo_wake_triggers(
        repo,
        exclude_private=False,
        today=date(2026, 12, 18),
        store=store,
        viewer=viewer,
    )
    woken_ids = {item["card_id"] for item in scan["woken_candidates"]}
    assert "S1-02" in woken_ids
    if backend == "sqlite_local":
        waiting_ids = {item["card_id"] for item in scan["waiting_triggers"]}
        assert "S1-03" in waiting_ids

    now = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)
    r1 = cns_triggers.evaluate_schedule_due(
        "card:EPIC_001_TST/S1-02",
        "@daily",
        repo_root=repo,
        now_utc=now,
        record=True,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert r1["due"] is True
    assert r1["recorded"] is True

    # Coalescing repeat in same UTC minute -> not due
    r2 = cns_triggers.evaluate_schedule_due(
        "card:EPIC_001_TST/S1-02",
        "@daily",
        repo_root=repo,
        now_utc=now,
        record=True,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert r2["due"] is False

    # Redacted ReadResult fails closed
    redacted_store = _RedactingStoreWrapper(store)
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_triggers.evaluate_schedule_due(
            "card:EPIC_001_TST/S1-02",
            "@daily",
            repo_root=repo,
            now_utc=now,
            record=False,
            store=redacted_store,
            viewer=viewer,
        )


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_bulk_ops_and_fail_closed_reads(backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, store, leases, viewer = _make_backend(backend, tmp_path)
    ep_dir, card_path = _create_epic_and_card(repo, card_id="S1-01")
    if backend == "sqlite_local":
        _block_git_subprocesses(monkeypatch)
        ref = cns_storage.ObjRef(
            backend=store.capabilities().backend_id,
            mount=store.mount_id,
            logical_key="specs/EPIC_001_TST/_cns/work/S1-01.md",
        )
        store.write_cas(
            ref,
            card_path.read_text(encoding="utf-8"),
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        )

    dry = cns_bulk.run_bulk_card_operation(
        repo,
        epic_paths=[ep_dir],
        include_private=True,
        add_tags=["spi-wave2"],
        apply=False,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert dry["modified_count"] == 1

    applied = cns_bulk.run_bulk_card_operation(
        repo,
        epic_paths=[ep_dir],
        include_private=True,
        add_tags=["spi-wave2"],
        apply=True,
        store=store,
        viewer=viewer,
        leases=leases,
    )
    assert applied["ok"] is True
    assert applied["modified_count"] == 1

    if backend == "sqlite_local":
        ref = cns_storage.ObjRef(
            backend=store.capabilities().backend_id,
            mount=store.mount_id,
            logical_key="specs/EPIC_001_TST/_cns/work/S1-01.md",
        )
        updated_text = cns_storage.unwrap_readable(store.read(ref, viewer=viewer)).as_text()
        assert "spi-wave2" in updated_text
        pub_viewer = cns_storage.ViewerContext.public_only()
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_bulk.run_bulk_card_operation(
                repo,
                epic_paths=[ep_dir],
                include_private=True,
                add_tags=["should-fail"],
                apply=False,
                store=store,
                viewer=pub_viewer,
            )
    else:
        assert "spi-wave2" in card_path.read_text(encoding="utf-8")

    # Redacted ReadResult fails closed
    redacted_store = _RedactingStoreWrapper(store)
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_bulk.run_bulk_card_operation(
            repo,
            epic_paths=[ep_dir],
            include_private=True,
            add_tags=["should-fail"],
            apply=False,
            store=redacted_store,
            viewer=viewer,
        )


def test_promote_preserves_priv06_promoted_from_linkage(tmp_path: Path) -> None:
    repo = _init_repo_dir(tmp_path, git_init=True)
    ep_dir, _ = _create_epic_and_card(repo, epic_id="EPIC_001_TST", card_id="S1-01")
    drop = cns_intake.create_intake_drop(
        repo,
        title="Customer feature request",
        body="Add keyboard shortcut help modal.",
        source_channel="cli",
        sender="customer",
        notify_board=False,
    )
    promoted = cns_intake.promote_intake_card(
        repo,
        card_id=drop["card_id"],
        to_epic=str(ep_dir),
        new_id="S1-02",
        visibility="public",
        confirm=True,
    )
    assert promoted["ok"] is True
    dest_path = Path(promoted["dest_path"])
    assert dest_path.is_file()
    dest_text = dest_path.read_text(encoding="utf-8")
    assert "promoted_from:" in dest_text
    assert drop["card_id"] in dest_text
