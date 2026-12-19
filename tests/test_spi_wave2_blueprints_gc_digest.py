"""Wave 2 Storage Substrate SPI parity tests for S1-02 (EPIC_056_P2M).

Verifies ``cns_blueprints.py``, ``cns_hygiene.py``, ``cns_gc.py``,
``cns_housekeep.py``, and ``cns_digest.py`` across ``git_plain``,
``companion_git``, and ``sqlite_local``:

- Zero raw-IO hits, zero direct ``atomic_write_*`` hits, zero top-level ``sqlite3``
  imports across all 5 modules (matching ``scripts/check_cns_invariants.py``).
- Zero ``git`` subprocess calls on ``sqlite_local`` (even if ``repo_root/.git`` exists).
- Fail-closed 3-state ``ReadResult`` handling (``Readable | Redacted | Locked``;
  never coerces ``Locked``/``Redacted`` to ``""``).
- ``cns_digest.py --strategy`` ``0o600`` local-private confinement on
  ``public`` / ``private_may_publish`` repos.
- Zero-deletion invariants in ``cns_gc.py``, ``cns_housekeep.py``, and
  ``cns_blueprints.py`` batch-write rollback (``transition_bucket``).
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import cns_blueprints  # noqa: E402
import cns_digest  # noqa: E402
import cns_gc  # noqa: E402
import cns_housekeep  # noqa: E402
import cns_hygiene  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic  # noqa: E402


EPIC_ACTIVE_MD = """---
id: {epic_id}
title: "Wave 2 Test Epic"
status: active
created: "2026-12-18"
---

# {epic_id} — Wave 2 Test Epic
"""

CARD_DONE_MD = """---
id: {cid}
title: "{title}"
stage: S1
lane: null
gate: null
status: done
owner: null
depends_on: []
decisions: []
spec: []
evidence: []
created: "2026-12-18"
updated: "2026-12-18"
---

# {cid} — {title}

## Scope

Done scope for {cid}.

## Acceptance

Done acceptance for {cid}.

## Prior Attempt Summary (Do Not Repeat)

- Avoid raw filesystem bypass in {cid}.

## History

- 2026-12-18 10:00 ET — created (todo).
- 2026-12-18 11:00 ET — status todo -> done.
"""

CARD_LINKED_OPEN_MD = """---
id: {cid}
title: "{title}"
stage: IDE
kind: idea
status: todo
target_epic: "{target_epic}"
owner: null
depends_on: []
decisions: []
spec: []
evidence: []
created: "2026-01-01"
updated: "2026-01-01"
---

# {cid} — {title}

## Scope

<placeholder scope>

## Acceptance

<placeholder acceptance>

## History

- 2026-01-01 10:00 ET — created (todo).
"""

CARD_PRIVATE_MD = """---
id: {cid}
title: "SECRET_PRIVATE_TOKEN_{cid}"
stage: S1
status: todo
visibility: local_private
owner: null
depends_on: []
decisions: []
spec: []
evidence: []
created: "2026-01-01"
updated: "2026-01-01"
---

# {cid} — SECRET_PRIVATE_TOKEN_{cid}

## Scope

SECRET_PRIVATE_BODY_{cid}

## Acceptance

SECRET_PRIVATE_ACCEPT_{cid}

## History

- 2026-01-01 10:00 ET — created (todo).
"""

DECISIONS_MD = """# Decisions

## D-20261218-01 — Adopt Wave 2 Storage SPI

- **Date/Time (ET):** 2026-12-18 12:00 ET
- **By:** owner
- **Decision:** Route secondary modules through ArtifactStoreProvider.
- **Verbatim:** Route secondary modules through ArtifactStoreProvider.
- **Rationale:** Backend-agnostic parity across git_plain, companion_git, and sqlite_local.
"""


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n.cns-board/\n", encoding="utf-8")
    (repo / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", ".gitignore", "README.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)


def _write_public_posture_config(repo: Path, *, housekeep_enabled: bool = True) -> None:
    cfg_dir = repo / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "cns_repo_config.yaml").write_text(
        "privacy:\n"
        "  repo_posture: public\n"
        "housekeeping:\n"
        f"  enabled: {'true' if housekeep_enabled else 'false'}\n"
        "  mode: auto_do\n"
        "  cooldown_seconds: 0\n"
        "  tier1_auto_do:\n"
        "    close_shipped: true\n"
        "    prune_stale_board: false\n"
        "    warm_indexes: false\n"
        "  tier2_auto_card:\n"
        "    forgotten_cards: false\n"
        "    invalid_epics: false\n"
        "    dirty_worktrees: false\n"
        "    stale_receipts: false\n",
        encoding="utf-8",
    )


def _seed_store(store: Any, key: str, content: str, *, scope_id: str) -> None:
    caps = store.capabilities()
    ref = cns_storage.ObjRef(
        backend=caps.backend_id,
        mount=store.mount_id,
        logical_key=key,
    )
    store.write_cas(
        ref,
        content,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=scope_id,
        mode=0o600 if scope_id == cns_storage.SCOPE_LOCAL_PRIVATE else None,
    )


def _make_backend_env(tmp_path: Path, backend: str) -> tuple[Path, Any, Any]:
    """Return ``(repo_root, store, lease_provider)`` for the given backend."""
    primary = tmp_path / f"repo_{backend}"
    _init_git_repo(primary)
    _write_public_posture_config(primary)

    if backend == "git_plain":
        store = cns_storage_git.GitPlainStore(primary)
        return primary, store, None
    if backend == "companion_git":
        comp = tmp_path / f"companion_{backend}"
        _init_git_repo(comp)
        _write_public_posture_config(comp)
        store = cns_storage_companion_git.CompanionGitStore(
            comp, mount_id="comp", primary_repo_root=primary
        )
        lp = cns_storage_companion_git.CompanionGitLeaseProvider(
            comp, mount_id="comp", primary_repo_root=primary
        )
        return comp, store, lp
    if backend == "sqlite_local":
        db_dir = tmp_path / f"sqlite_{backend}"
        store = cns_storage_sqlite.SqliteLocalStore(
            mount_id="sq", repo_root=primary, db_dir=db_dir
        )
        lp = cns_storage_sqlite.SqliteLocalLeaseProvider(store)
        return primary, store, lp
    raise AssertionError(f"Unknown backend: {backend}")


class _RedactingStoreWrapper:
    """Test wrapper that forces ``Redacted`` or ``Locked`` on targeted logical keys."""

    def __init__(self, inner: Any, *, locked_keys: set[str] = (), redacted_keys: set[str] = ()) -> None:
        self._inner = inner
        self._locked = set(locked_keys)
        self._redacted = set(redacted_keys)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def read(self, ref: Any, *, viewer: Any, max_bytes: int | None = None) -> Any:
        if ref.logical_key in self._locked:
            return cns_storage.Locked(
                ref=ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                reason="test_forced_locked",
            )
        if ref.logical_key in self._redacted:
            return cns_storage.Redacted(
                ref=ref,
                scope_id=cns_storage.SCOPE_REPO_PRIVATE,
                summary_meta={"kind": "redacted"},
                reason="test_forced_redacted",
            )
        return self._inner.read(ref, viewer=viewer, max_bytes=max_bytes)


# ---------------------------------------------------------------------------
# 1. Static AST Ratchet & Startup Overhead Checks
# ---------------------------------------------------------------------------


def test_five_wave2_modules_have_zero_raw_io_zero_atomic_and_lazy_sqlite3() -> None:
    import check_cns_invariants as ci

    targets = [
        "framework/cns_blueprints.py",
        "framework/cns_hygiene.py",
        "framework/cns_gc.py",
        "framework/cns_housekeep.py",
        "framework/cns_digest.py",
    ]
    for rel in targets:
        path = ROOT / rel
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        os_aliases = {"os"}
        shutil_aliases = {"shutil"}
        raw_aliases: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == "os":
                        os_aliases.add(a.asname or "os")
                    elif a.name == "shutil":
                        shutil_aliases.add(a.asname or "shutil")
            elif isinstance(node, ast.ImportFrom):
                if node.module == "os":
                    for a in node.names:
                        if a.name in ci._RAW_OS_IO_FUNCS:
                            raw_aliases.add(a.asname or a.name)
                elif node.module == "shutil":
                    for a in node.names:
                        if a.name in ci._RAW_SHUTIL_IO_FUNCS:
                            raw_aliases.add(a.asname or a.name)
                elif node.module == "io":
                    for a in node.names:
                        if a.name == "open":
                            raw_aliases.add(a.asname or a.name)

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
        top_sqlite = ci._find_top_level_sqlite_imports(tree)
        assert raw_hits == [], f"{rel} has raw IO hits at lines {raw_hits}"
        assert atomic_hits == [], f"{rel} has direct atomic_write_* hits at lines {atomic_hits}"
        assert top_sqlite == [], f"{rel} has top-level sqlite3 import at lines {top_sqlite}"


def test_importing_wave2_modules_loads_zero_sqlite3_and_zero_entry_points() -> None:
    code = (
        "import sys; sys.path.insert(0, 'framework'); "
        "import cns_blueprints, cns_hygiene, cns_gc, cns_housekeep, cns_digest; "
        "assert 'sqlite3' not in sys.modules, 'sqlite3 loaded on import'; "
        "assert 'importlib.metadata' not in sys.modules, 'importlib.metadata loaded on import'; "
        "print('ZERO_OVERHEAD_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "ZERO_OVERHEAD_OK" in proc.stdout


# ---------------------------------------------------------------------------
# 2. Multi-Backend Parity: git_plain, companion_git, sqlite_local
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_blueprints_and_workflow_parity_across_backends(tmp_path: Path, backend: str) -> None:
    repo, store, lp = _make_backend_env(tmp_path, backend)
    ep_dir = repo / "specs" / "EPIC_001_BP"
    _seed_store(store, "specs/EPIC_001_BP/_cns/EPIC.md", EPIC_ACTIVE_MD.format(epic_id="EPIC_001_BP"), scope_id=cns_storage.SCOPE_PUBLIC)
    if backend != "sqlite_local":
        ep = epic.load_epic(ep_dir)
    else:
        ep = epic.Epic(ep_dir)
        ep.repo_root = repo

    bp_res = cns_blueprints.apply_blueprint(
        ep,
        "hygiene-and-docs-sweep",
        epic_mod=epic,
        variables={"scope": "storage-spi"},
        store=store,
        lease_provider=lp,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert bp_res["ok"] is True
    assert len(bp_res["created_ids"]) >= 3

    # Verify cards exist in the target store
    for cid in bp_res["created_ids"]:
        ref = cns_storage.ObjRef(
            backend=store.capabilities().backend_id,
            mount=store.mount_id,
            logical_key=f"specs/EPIC_001_BP/_cns/work/{cid}.md",
        )
        rd = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
        assert isinstance(rd, cns_storage.Readable)
        assert f"id: {cid}" in rd.as_text()

    # Instantiate a workflow into the same epic (verifies existing-ID collision avoidance via SPI)
    wf_res = cns_blueprints.apply_workflow(
        ep,
        "hygiene-and-docs-sweep",
        epic_mod=epic,
        variables={"scope": "workflow-pass"},
        store=store,
        lease_provider=lp,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert wf_res["ok"] is True
    assert set(wf_res["created_ids"]).isdisjoint(set(bp_res["created_ids"]))

    if backend == "sqlite_local":
        assert not (ep_dir / "_cns" / "work").exists(), "sqlite_local must not write cards to POSIX disk"


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_hygiene_gc_housekeep_and_digests_parity_across_backends(
    tmp_path: Path, backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, store, lp = _make_backend_env(tmp_path, backend)

    # Track git subprocesses strictly forbidden on sqlite_local
    git_calls: list[list[str]] = []
    real_run = subprocess.run

    def _spy_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]) == "git":
            git_calls.append([str(x) for x in cmd])
        return real_run(cmd, *args, **kwargs)

    if backend == "sqlite_local":
        monkeypatch.setattr(subprocess, "run", _spy_run)

    # Seed Epic 1 (all cards done -> still active -> GC closes epic to complete)
    _seed_store(store, "specs/EPIC_001_DONE/_cns/EPIC.md", EPIC_ACTIVE_MD.format(epic_id="EPIC_001_DONE"), scope_id=cns_storage.SCOPE_PUBLIC)
    _seed_store(store, "specs/EPIC_001_DONE/_cns/work/S1-01.md", CARD_DONE_MD.format(cid="S1-01", title="Finished Work"), scope_id=cns_storage.SCOPE_PUBLIC)
    _seed_store(store, "specs/EPIC_001_DONE/_cns/DECISIONS.md", DECISIONS_MD, scope_id=cns_storage.SCOPE_PUBLIC)

    # Seed Epic 2 (linked open idea card targeting EPIC_001_DONE + stale/placeholder + private card)
    _seed_store(store, "specs/EPIC_002_IDE/_cns/EPIC.md", EPIC_ACTIVE_MD.format(epic_id="EPIC_002_IDE"), scope_id=cns_storage.SCOPE_PUBLIC)
    _seed_store(
        store,
        "specs/EPIC_002_IDE/_cns/work/IDE-01.md",
        CARD_LINKED_OPEN_MD.format(cid="IDE-01", title="Linked Idea", target_epic="EPIC_001_DONE"),
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    _seed_store(
        store,
        "specs/EPIC_002_IDE/_cns/work/PRV-01.md",
        CARD_PRIVATE_MD.format(cid="PRV-01"),
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )

    # 1. Backlog hygiene (public viewer must never see PRV-01)
    hyg = cns_hygiene.audit_backlog_hygiene(
        repo,
        exclude_private=True,
        include_private=False,
        store=store,
        viewer=cns_storage.ViewerContext.from_exclude_private(True),
    )
    assert hyg["ok"] is True
    assert hyg["summary"]["epics_scanned"] == 2
    assert hyg["summary"]["placeholder_count"] >= 1
    assert "SECRET_PRIVATE_TOKEN" not in json.dumps(hyg)

    # 2. Shipped GC (dry-run then apply via housekeep Tier 1 auto_do)
    dry_gc = cns_gc.run_shipped_gc(repo, apply=False, include_private=False, store=store, viewer=cns_storage.ViewerContext.from_exclude_private(True))
    assert dry_gc["mode"] == "dry_run"
    assert dry_gc["deleted_files"] == []
    assert dry_gc["counts"]["completed_epics_still_active"] == 1
    assert dry_gc["counts"]["linked_shipped_cards_open"] == 1

    # 3. Housekeep status + apply (closes EPIC_001_DONE & IDE-01 with zero deletions)
    st_before = cns_housekeep.get_housekeep_status(repo, store=store)
    assert st_before["ok"] is True
    hk = cns_housekeep.run_housekeep(
        repo,
        apply=True,
        mode="auto_do",
        exclude_private=True,
        store=store,
        lease_provider=lp,
        viewer=cns_storage.ViewerContext.from_exclude_private(True),
    )
    assert hk["ok"] is True
    assert hk["deleted_files"] == []
    assert hk["summary"]["applied_count"] >= 1

    # Verify GC closed the card and epic without deleting them
    ide_ref = cns_storage.ObjRef(
        backend=store.capabilities().backend_id,
        mount=store.mount_id,
        logical_key="specs/EPIC_002_IDE/_cns/work/IDE-01.md",
    )
    ide_rd = cns_storage.unwrap_readable(store.read(ide_ref, viewer=cns_storage.ViewerContext.local_cli()))
    assert "status: done" in ide_rd.as_text()

    ep1_ref = cns_storage.ObjRef(
        backend=store.capabilities().backend_id,
        mount=store.mount_id,
        logical_key="specs/EPIC_001_DONE/_cns/EPIC.md",
    )
    ep1_rd = cns_storage.unwrap_readable(store.read(ep1_ref, viewer=cns_storage.ViewerContext.local_cli()))
    assert "status: complete" in ep1_rd.as_text()

    if backend in ("git_plain", "companion_git") and os.name != "nt":
        hk_state = cns_housekeep.housekeep_state_path(repo)
        assert hk_state.is_file()
        assert (hk_state.stat().st_mode & 0o777) == 0o600

    # 4. Weekly digest & lessons (PRIV-06 excludes PRV-01)
    weekly = cns_digest.build_weekly_digest(
        repo,
        days=30,
        exclude_private=True,
        now_epoch=1_797_600_000.0,  # ~2026-12-18
        store=store,
        viewer=cns_storage.ViewerContext.from_exclude_private(True),
    )
    assert weekly["ok"] is True
    assert "SECRET_PRIVATE_TOKEN" not in weekly["markdown"]
    assert any(c["card_id"] == "S1-01" for c in weekly["completed_cards"])
    assert any("Avoid raw filesystem bypass" in ls["summary"] for ls in weekly["lessons"])

    # 5. Strategy digest confinement & 0o600 persistence
    with pytest.raises(cns_digest.DigestValidationError):
        cns_digest.build_strategy_digest(
            repo,
            write=True,
            out_path="docs/LEAKED_STRATEGY.md",
            exclude_private=True,
            store=store,
        )

    strat = cns_digest.build_strategy_digest(
        repo,
        days=30,
        write=True,
        out_path=".cns-local/STRATEGY_BRIEF.md",
        exclude_private=True,
        now_epoch=1_797_600_000.0,
        store=store,
        viewer=cns_storage.ViewerContext.from_exclude_private(True),
    )
    assert strat["ok"] is True
    assert strat["written"] is True
    assert "SECRET_PRIVATE_TOKEN" not in strat["markdown"]

    strat_ref = cns_storage.ObjRef(
        backend=store.capabilities().backend_id,
        mount=store.mount_id,
        logical_key=".cns-local/STRATEGY_BRIEF.md",
    )
    strat_rd = cns_storage.unwrap_readable(store.read(strat_ref, viewer=cns_storage.ViewerContext.local_cli()))
    assert strat_rd.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE
    assert "SwarmCNS Strategy Brief" in strat_rd.as_text()

    if backend in ("git_plain", "companion_git") and os.name != "nt":
        assert ((repo / ".cns-local" / "STRATEGY_BRIEF.md").stat().st_mode & 0o777) == 0o600

    # 6. Zero git subprocess calls on sqlite_local even though repo/.git exists
    if backend == "sqlite_local":
        assert git_calls == [], f"Unexpected git subprocess calls on sqlite_local: {git_calls}"


# ---------------------------------------------------------------------------
# 3. Fail-Closed 3-State Reads (Locked / Redacted Never Coerced to "")
# ---------------------------------------------------------------------------


def test_fail_closed_locked_and_redacted_reads_never_coerce_to_empty(tmp_path: Path) -> None:
    repo, store, _lp = _make_backend_env(tmp_path, "sqlite_local")
    _seed_store(store, "specs/EPIC_001_LCK/_cns/EPIC.md", EPIC_ACTIVE_MD.format(epic_id="EPIC_001_LCK"), scope_id=cns_storage.SCOPE_PUBLIC)
    _seed_store(store, "specs/EPIC_001_LCK/_cns/work/S1-01.md", CARD_DONE_MD.format(cid="S1-01", title="Locked Card"), scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)
    _seed_store(store, ".cns-local/housekeep_state.json", json.dumps({"schema_version": 1}), scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)

    locked_store = _RedactingStoreWrapper(
        store,
        locked_keys={"specs/EPIC_001_LCK/_cns/work/S1-01.md", ".cns-local/housekeep_state.json"},
    )
    redacted_store = _RedactingStoreWrapper(
        store,
        redacted_keys={"specs/EPIC_001_LCK/_cns/work/S1-01.md", ".cns-local/housekeep_state.json"},
    )
    cli_viewer = cns_storage.ViewerContext.local_cli()

    # cns_gc: include_private=True raises loudly on Locked / Redacted
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_gc.scan_shipped_drift(repo, include_private=True, store=locked_store, viewer=cli_viewer)
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_gc.scan_shipped_drift(repo, include_private=True, store=redacted_store, viewer=cli_viewer)

    # cns_hygiene: include_private=True raises loudly on Locked / Redacted
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_hygiene.audit_backlog_hygiene(repo, exclude_private=False, include_private=True, store=locked_store, viewer=cli_viewer)
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_hygiene.audit_backlog_hygiene(repo, exclude_private=False, include_private=True, store=redacted_store, viewer=cli_viewer)

    # cns_housekeep: Locked / Redacted state JSON raises loudly instead of resetting state
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_housekeep.get_housekeep_status(repo, store=locked_store, viewer=cli_viewer)
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_housekeep.get_housekeep_status(repo, store=redacted_store, viewer=cli_viewer)

    # cns_digest: exclude_private=False raises loudly on Locked / Redacted
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_digest.build_weekly_digest(repo, exclude_private=False, store=locked_store, viewer=cli_viewer)
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_digest.build_weekly_digest(repo, exclude_private=False, store=redacted_store, viewer=cli_viewer)

    # cns_blueprints: Locked / Redacted read via _read_text_spi raises loudly
    locked_ref = repo / "specs" / "EPIC_001_LCK" / "_cns" / "work" / "S1-01.md"
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_blueprints._read_text_spi(locked_ref, root_dir=repo, store=locked_store, viewer=cli_viewer)
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_blueprints._read_text_spi(locked_ref, root_dir=repo, store=redacted_store, viewer=cli_viewer)


def test_blueprints_batch_rollback_uses_transition_bucket_not_delete(tmp_path: Path) -> None:
    repo, store, lp = _make_backend_env(tmp_path, "sqlite_local")
    ep_dir = repo / "specs" / "EPIC_009_RB"
    _seed_store(store, "specs/EPIC_009_RB/_cns/EPIC.md", EPIC_ACTIVE_MD.format(epic_id="EPIC_009_RB"), scope_id=cns_storage.SCOPE_PUBLIC)
    ep = epic.Epic(ep_dir)
    ep.repo_root = repo

    class _FailOnSecondWriteStore:
        def __init__(self, inner: Any) -> None:
            self._inner = inner
            self._writes = 0
            self.transitions: list[tuple[str, str]] = []

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        def write_cas(self, ref: Any, content: Any, **kwargs: Any) -> Any:
            self._writes += 1
            if self._writes == 2:
                raise RuntimeError("injected_second_write_failure")
            return self._inner.write_cas(ref, content, **kwargs)

        def transition_bucket(self, src_ref: Any, dst_ref: Any, *args: Any, **kwargs: Any) -> Any:
            self.transitions.append((src_ref.logical_key, dst_ref.logical_key))
            return self._inner.transition_bucket(src_ref, dst_ref, *args, **kwargs)

    fault_store = _FailOnSecondWriteStore(store)
    with pytest.raises(RuntimeError, match="injected_second_write_failure"):
        cns_blueprints.apply_blueprint(
            ep,
            "hygiene-and-docs-sweep",
            epic_mod=epic,
            variables={"scope": "rollback-test"},
            store=fault_store,
            lease_provider=lp,
            viewer=cns_storage.ViewerContext.local_cli(),
        )

    assert len(fault_store.transitions) == 1
    src_key, dst_key = fault_store.transitions[0]
    assert src_key.startswith("specs/EPIC_009_RB/_cns/work/")
    assert dst_key.startswith(".cns-local/rollback_trash/")
    assert store.list_refs("specs/EPIC_009_RB/_cns/work", viewer=cns_storage.ViewerContext.local_cli()) == []
