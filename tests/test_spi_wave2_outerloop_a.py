"""Wave-2 S2-01 Part A Storage Substrate SPI parity tests.

Covers:
  - framework/cns_rollback.py
  - framework/cns_chain.py
  - framework/cns_bakeoff.py
  - framework/cns_reflex.py
  - framework/cns_cross_repo.py

Across ``git_plain``, ``companion_git``, and ``sqlite_local`` with fail-closed
3-state ``ReadResult`` (``Readable | Redacted | Locked``) verification, explicit
``non_git_mount`` capability checks, zero ``git`` subprocess calls on
``sqlite_local``, and zero ``sqlite3`` / ``entry_points()`` startup overhead on
``git_plain``.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
for _p in (str(FRAMEWORK),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_bakeoff  # noqa: E402
import cns_chain  # noqa: E402
import cns_config  # noqa: E402
import cns_cross_repo  # noqa: E402
import cns_reflex  # noqa: E402
import cns_rollback  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_leases  # noqa: E402
import cns_storage_sqlite  # noqa: E402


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
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test User")
    (path / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "init")
    return path


def _forbid_git_subprocesses(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []
    orig_run = subprocess.run
    orig_popen = subprocess.Popen

    def _guard_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        first = str(cmd[0]) if isinstance(cmd, (list, tuple)) and cmd else str(cmd)
        if Path(first).name == "git":
            calls.append(cmd)
            raise AssertionError(f"Unexpected git subprocess call on sqlite_local: {cmd!r}")
        return orig_run(cmd, *args, **kwargs)

    def _guard_popen(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        first = str(cmd[0]) if isinstance(cmd, (list, tuple)) and cmd else str(cmd)
        if Path(first).name == "git":
            calls.append(cmd)
            raise AssertionError(f"Unexpected git Popen call on sqlite_local: {cmd!r}")
        return orig_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _guard_run)
    monkeypatch.setattr(subprocess, "Popen", _guard_popen)
    return calls


class _RedactingStoreProxy:
    """Thin proxy returning ``Redacted`` for targeted keys to test fail-closed handling."""

    def __init__(self, inner: Any, redacted_prefixes: tuple[str, ...] = ()) -> None:
        self._inner = inner
        self._prefixes = redacted_prefixes

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _is_redacted(self, ref: Any) -> bool:
        key = ref.logical_key if hasattr(ref, "logical_key") else str(ref)
        return any(key.startswith(p) or key == p for p in self._prefixes)

    def read(self, ref: Any, *, viewer: Any, max_bytes: int | None = None) -> Any:
        if self._is_redacted(ref):
            obj_ref = ref if isinstance(ref, cns_storage.ObjRef) else cns_storage.ObjRef(
                backend=self._inner.capabilities().backend_id,
                mount=str(getattr(self._inner, "mount_id", cns_storage.DEFAULT_MOUNT)),
                logical_key=str(ref),
            )
            return cns_storage.Redacted(
                ref=obj_ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                summary_meta={"redacted": True},
                reason="policy_redacted",
            )
        return self._inner.read(ref, viewer=viewer, max_bytes=max_bytes)

    def read_blob(self, ref: Any, *, viewer: Any) -> Any:
        if self._is_redacted(ref):
            obj_ref = ref if isinstance(ref, cns_storage.ObjRef) else cns_storage.ObjRef(
                backend=self._inner.capabilities().backend_id,
                mount=str(getattr(self._inner, "mount_id", cns_storage.DEFAULT_MOUNT)),
                logical_key=str(ref),
            )
            return cns_storage.Redacted(
                ref=obj_ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                summary_meta={"redacted": True},
                reason="policy_redacted",
            )
        return self._inner.read_blob(ref, viewer=viewer)


@pytest.fixture(autouse=True)
def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.setattr(cns_config, "_CONFIG", None)


def _make_sqlite_store(repo_root: Path, mount_id: str = "db") -> Any:
    return cns_storage_sqlite.SqliteLocalStore(
        mount_id=mount_id,
        repo_root=repo_root,
        in_memory=True,
        default_scope=cns_storage.SCOPE_REPO_PRIVATE,
    )


def _make_companion_store(tmp_path: Path, primary: Path, mount_id: str = "comp") -> Any:
    comp_root = _init_git_repo(tmp_path / f"companion_{mount_id}")
    return cns_storage_companion_git.CompanionGitStore(
        comp_root,
        mount_id=mount_id,
        primary_repo_root=primary,
        default_scope=cns_storage.SCOPE_REPO_PRIVATE,
    )


# ---------------------------------------------------------------------------
# 1. cns_rollback.py
# ---------------------------------------------------------------------------


def test_rollback_git_plain_and_companion_sagas(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo_rb")
    sagas_dir = repo / ".cns-local" / "rollback_sagas"
    sagas_dir.mkdir(parents=True, exist_ok=True)
    saga_file = sagas_dir / "saga-1.json"
    saga_file.write_text(json.dumps({"saga_id": "saga-1", "status": "completed"}), encoding="utf-8")

    loaded = cns_rollback.load_rollback_saga(repo, "saga-1")
    assert loaded is not None and loaded["saga_id"] == "saga-1"
    listed = cns_rollback.list_rollback_sagas(repo)
    assert len(listed) == 1 and listed[0]["saga_id"] == "saga-1"
    # Reject traversal IDs
    assert cns_rollback.load_rollback_saga(repo, "../escape") is None
    # Fail closed on Locked viewer
    pub_viewer = cns_storage.ViewerContext.public_only()
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_rollback.load_rollback_saga(repo, "saga-1", viewer=pub_viewer)

    # companion_git
    comp = _make_companion_store(tmp_path, repo, mount_id="rbcomp")
    c_sagas = comp.mount_root / ".cns-local" / "rollback_sagas"
    c_sagas.mkdir(parents=True, exist_ok=True)
    (c_sagas / "saga-c.json").write_text(json.dumps({"saga_id": "saga-c", "status": "completed"}), encoding="utf-8")
    c_loaded = cns_rollback.load_rollback_saga(comp.mount_root, "saga-c", store=comp)
    assert c_loaded is not None and c_loaded["saga_id"] == "saga-c"
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_rollback.load_rollback_saga(comp.mount_root, "saga-c", store=comp, viewer=pub_viewer)


def test_rollback_sqlite_local_snapshot_revision_and_zero_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _forbid_git_subprocesses(monkeypatch)
    repo = tmp_path / "sqlite_rb_repo"
    repo.mkdir()
    store = _make_sqlite_store(repo, mount_id="rbdb")
    viewer = cns_storage.ViewerContext.local_cli()
    snaps = cns_storage_leases.StoreBackedSnapshotProvider(store, mount_id="rbdb", viewer=viewer)
    changes = cns_storage_leases.StoreBackedChangeSetProvider(store, mount_id="rbdb", viewer=viewer)

    applied: list[dict[str, Any]] = []
    snaps.set_state_applier(applied.append)

    snap = snaps.stamp_pre_claim(
        "EPIC_001/S1-01",
        claim_epoch=1,
        state_payload={"status": "todo", "val": "before"},
    )
    doc_ref = cns_storage.ObjRef(backend="sqlite_local", mount="rbdb", logical_key="specs/doc.md")
    store.write_cas(doc_ref, "v2 content", expected_version=cns_storage.CREATE_IF_ABSENT, scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)
    r1 = changes.record_revision("r1", blobs={doc_ref.uri: b"v1 content"}, changed_refs=[doc_ref.uri])
    changes.record_revision("r2", parent_revision=r1, blobs={doc_ref.uri: b"v2 content"}, changed_refs=[doc_ref.uri])

    # Dry-run preview
    preview = cns_rollback.execute_decision_rollback(
        repo,
        "DEC-100",
        dry_run=True,
        store=store,
        viewer=viewer,
        snapshots=snaps,
        changesets=changes,
        card_uid="EPIC_001/S1-01",
        claim_epoch=1,
        target_revision="r1",
    )
    assert preview["ok"] is True
    assert preview["non_git_mount"] is True
    assert preview["git_subprocesses"] == 0
    assert preview["snapshot_id"] == snap.snapshot_id

    # Human-Commit Guard blocks rollback when human commits are present
    blocked = cns_rollback.execute_decision_rollback(
        repo,
        "DEC-100",
        dry_run=False,
        confirm_sha=preview["preview_sha"],
        store=store,
        viewer=viewer,
        snapshots=snaps,
        changesets=changes,
        card_uid="EPIC_001/S1-01",
        claim_epoch=1,
        target_revision="r1",
        human_commits_by_card={"EPIC_001/S1-01": ["abc1234"]},
    )
    assert blocked["ok"] is False
    assert "human" in blocked["gate_verdict"]

    # Apply real rollback via snapshot + revision ledger
    res = cns_rollback.execute_decision_rollback(
        repo,
        "DEC-100",
        dry_run=False,
        confirm_sha=preview["preview_sha"],
        reason="Revert experimental decision",
        saga_id="saga-sq-1",
        store=store,
        viewer=viewer,
        snapshots=snaps,
        changesets=changes,
        card_uid="EPIC_001/S1-01",
        claim_epoch=1,
        target_revision="r1",
    )
    assert res["ok"] is True
    assert res["non_git_mount"] is True
    assert applied == [{"status": "todo", "val": "before"}]
    restored_doc = cns_storage.unwrap_readable(store.read(doc_ref, viewer=viewer)).as_text()
    assert restored_doc == "v1 content"

    # Load & list persisted saga
    loaded = cns_rollback.load_rollback_saga(repo, "saga-sq-1", store=store, viewer=viewer)
    assert loaded is not None and loaded["status"] == "completed"
    all_sagas = cns_rollback.list_rollback_sagas(repo, store=store, viewer=viewer)
    assert len(all_sagas) == 1

    # Fail-closed Locked & Redacted
    pub_viewer = cns_storage.ViewerContext.public_only()
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_rollback.load_rollback_saga(repo, "saga-sq-1", store=store, viewer=pub_viewer)
    redacted_store = _RedactingStoreProxy(store, (".cns-local/rollback_sagas/",))
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_rollback.load_rollback_saga(repo, "saga-sq-1", store=redacted_store, viewer=viewer)

    assert calls == []


# ---------------------------------------------------------------------------
# 2. cns_chain.py
# ---------------------------------------------------------------------------


def _sample_chain_manifest(chain_id: str = "demo-chain") -> dict[str, Any]:
    return {
        "schema_version": 1,
        "chain_id": chain_id,
        "title": "Demo Chain",
        "mode": "background",
        "worktree_mode": "isolated",
        "visibility": "public",
        "streams": [
            {
                "id": "s1",
                "title": "Stream 1",
                "adapter": "print_only",
                "prompt": "hello",
                "owns_paths": ["src/a.py"],
            }
        ],
    }


def test_chain_git_plain_and_companion_and_lock(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo_ch")
    plan = cns_chain.plan_chain(repo, _sample_chain_manifest("ch-git"), save=True)
    assert plan["ok"] is True and plan["saved"] is True
    approved = cns_chain.approve_chain(repo, "ch-git", confirm_sha=plan["manifest_sha256"][:12])
    assert approved["ok"] is True
    st = cns_chain.get_chain_status(repo, "ch-git")
    assert st["ok"] is True and st["count"] == 1
    with cns_chain.chain_lock(repo):
        with pytest.raises(cns_chain.ChainError, match="Re-entrant"):
            with cns_chain.chain_lock(repo):
                pass
    # Fail closed on Locked viewer
    pub_viewer = cns_storage.ViewerContext.public_only()
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_chain._load_state_unlocked(repo, "ch-git", viewer=pub_viewer) if False else cns_chain._read_bytes_nofollow(
            repo / ".cns-local" / "chains" / "ch-git.state.json",
            boundary_root=repo,
            label="chain_state",
            viewer=pub_viewer,
        )


def test_chain_sqlite_local_non_git_mount_and_zero_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _forbid_git_subprocesses(monkeypatch)
    repo = tmp_path / "sqlite_ch_repo"
    repo.mkdir()
    store = _make_sqlite_store(repo, mount_id="chdb")
    viewer = cns_storage.ViewerContext.local_cli()

    plan = cns_chain.plan_chain(repo, _sample_chain_manifest("ch-sq"), save=True, store=store, viewer=viewer)
    assert plan["ok"] is True and plan["draft_path"].startswith("cns://sqlite_local/chdb/")

    # chain_lock works via LeaseProvider on sqlite_local
    with cns_chain.chain_lock(repo, store=store):
        with pytest.raises(cns_chain.ChainError, match="Re-entrant"):
            with cns_chain.chain_lock(repo, store=store):
                pass

    # tick_chain MUST fail closed with explicit non_git_mount capability status
    tick_res = cns_chain.tick_chain(repo, chain_id="ch-sq", store=store, viewer=viewer)
    assert tick_res["ok"] is False
    assert tick_res["status"] == "non_git_mount"
    assert tick_res["error_code"] == "non_git_mount"
    assert tick_res["git_subprocesses"] == 0

    # Persist a chain state directly and verify status + Locked/Redacted fail-closed
    st_ref = cns_storage.ObjRef(
        backend="sqlite_local", mount="chdb", logical_key=".cns-local/chains/ch-sq.state.json"
    )
    store.write_cas(
        st_ref,
        json.dumps({"chain_id": "ch-sq", "status": "approved", "visibility": "public"}),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    st = cns_chain.get_chain_status(repo, "ch-sq", store=store, viewer=viewer)
    assert st["ok"] is True and st["count"] == 1

    pub_viewer = cns_storage.ViewerContext.public_only()
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_chain.get_chain_status(repo, "ch-sq", store=store, viewer=pub_viewer)

    redacted_store = _RedactingStoreProxy(store, (".cns-local/chains/",))
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_chain.get_chain_status(repo, "ch-sq", store=redacted_store, viewer=viewer)

    assert calls == []


# ---------------------------------------------------------------------------
# 3. cns_bakeoff.py
# ---------------------------------------------------------------------------


def test_bakeoff_git_plain_companion_and_sqlite_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "repo_bo")
    report = {"bakeoff_id": "bo-1", "created_at": "2026-12-18T12:00:00Z", "winner": "a"}
    saved_path = cns_bakeoff._save_bakeoff_report(repo, report)
    assert Path(saved_path).is_file()
    if os.name != "nt":
        assert stat.S_IMODE(Path(saved_path).stat().st_mode) == 0o600
    listed = cns_bakeoff.list_bakeoff_reports(repo)
    assert len(listed) == 1 and listed[0]["bakeoff_id"] == "bo-1"

    pub_viewer = cns_storage.ViewerContext.public_only()
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_bakeoff.list_bakeoff_reports(repo, viewer=pub_viewer)

    # companion_git
    comp = _make_companion_store(tmp_path, repo, mount_id="bocomp")
    c_saved = cns_bakeoff._save_bakeoff_report(comp.mount_root, {"bakeoff_id": "bo-c", "created_at": "2026-12-18T12:01:00Z"}, store=comp)
    assert Path(c_saved).is_file()
    assert len(cns_bakeoff.list_bakeoff_reports(comp.mount_root, store=comp)) == 1

    # sqlite_local with zero git subprocesses
    calls = _forbid_git_subprocesses(monkeypatch)
    sq_repo = tmp_path / "sq_bo_repo"
    sq_repo.mkdir()
    sq_store = _make_sqlite_store(sq_repo, mount_id="bodb")
    viewer = cns_storage.ViewerContext.local_cli()
    uri = cns_bakeoff._save_bakeoff_report(
        sq_repo,
        {"bakeoff_id": "bo-sq", "created_at": "2026-12-18T12:02:00Z"},
        store=sq_store,
    )
    assert str(uri).startswith("cns://sqlite_local/bodb/")
    sq_list = cns_bakeoff.list_bakeoff_reports(sq_repo, store=sq_store, viewer=viewer)
    assert len(sq_list) == 1 and sq_list[0]["bakeoff_id"] == "bo-sq"

    # sqlite_local list_refs hides locked items (zero metadata leakage), and direct read returns Locked
    assert cns_bakeoff.list_bakeoff_reports(sq_repo, store=sq_store, viewer=pub_viewer) == []
    bo_ref = cns_storage.ObjRef.from_uri(str(uri))
    assert isinstance(sq_store.read(bo_ref, viewer=pub_viewer), cns_storage.Locked)
    redacted_store = _RedactingStoreProxy(sq_store, (".cns-local/bakeoffs/",))
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_bakeoff.list_bakeoff_reports(sq_repo, store=redacted_store, viewer=viewer)

    with pytest.raises(cns_bakeoff.BakeoffError, match="non_git_mount"):
        cns_bakeoff.compare_bakeoff_runs(sq_repo, "a", "b", store=sq_store)
    with pytest.raises(cns_bakeoff.BakeoffError, match="non_git_mount"):
        cns_bakeoff.run_bakeoff(sq_repo, "S1-01", "m1:high", "m2:high", store=sq_store)

    assert calls == []


# ---------------------------------------------------------------------------
# 4. cns_reflex.py
# ---------------------------------------------------------------------------


def test_reflex_git_plain_companion_and_sqlite_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "repo_rx")
    reset_res = cns_reflex.reset_reflex_state(repo)
    assert reset_res["ok"] is True
    st, exists, corrupt, mode_ok = cns_reflex._load_reflex_state_readonly(repo)
    assert exists is True and corrupt is False and mode_ok is True
    assert cns_reflex._is_kill_switch_active_on_disk(repo) is False

    pub_viewer = cns_storage.ViewerContext.public_only()
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_reflex._load_reflex_state_readonly(repo, viewer=pub_viewer)
    # Kill-switch fails closed (True) when viewer cannot read local state
    ks_ref = repo / ".cns-local" / "kill_switch.json"
    ks_ref.write_text(json.dumps({"active": False}), encoding="utf-8")
    assert cns_reflex._is_kill_switch_active_on_disk(repo, viewer=pub_viewer) is True

    # companion_git
    comp = _make_companion_store(tmp_path, repo, mount_id="rxcomp")
    c_reset = cns_reflex.reset_reflex_state(comp.mount_root, store=comp)
    assert c_reset["ok"] is True
    _cs, c_ex, c_co, c_ok = cns_reflex._load_reflex_state_readonly(comp.mount_root, store=comp)
    assert c_ex is True and c_co is False and c_ok is True

    # sqlite_local with zero git subprocesses
    calls = _forbid_git_subprocesses(monkeypatch)
    sq_repo = tmp_path / "sq_rx_repo"
    sq_repo.mkdir()
    sq_store = _make_sqlite_store(sq_repo, mount_id="rxdb")
    viewer = cns_storage.ViewerContext.local_cli()
    sq_reset = cns_reflex.reset_reflex_state(sq_repo, store=sq_store, viewer=viewer)
    assert sq_reset["ok"] is True
    _ss, s_ex, s_co, s_ok = cns_reflex._load_reflex_state_readonly(sq_repo, store=sq_store, viewer=viewer)
    assert s_ex is True and s_co is False and s_ok is True
    assert cns_reflex._is_kill_switch_active_on_disk(sq_repo, store=sq_store, viewer=viewer) is False

    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_reflex._load_reflex_state_readonly(sq_repo, store=sq_store, viewer=pub_viewer)
    redacted_store = _RedactingStoreProxy(sq_store, (".cns-local/reflex_state.json", ".cns-local/kill_switch.json"))
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_reflex._load_reflex_state_readonly(sq_repo, store=redacted_store, viewer=viewer)
    assert cns_reflex._is_kill_switch_active_on_disk(sq_repo, store=redacted_store, viewer=viewer) is True

    assert calls == []


# ---------------------------------------------------------------------------
# 5. cns_cross_repo.py
# ---------------------------------------------------------------------------


def test_cross_repo_objref_links_and_legacy_compat_across_backends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Legacy ref parser remains strictly backward compatible
    legacy = cns_cross_repo.parse_cross_repo_ref("peer:EPIC_001_TST/S1-01")
    assert legacy["slug"] == "peer" and legacy["card_uid"] == "EPIC_001_TST/S1-01"
    with pytest.raises(cns_cross_repo.CrossRepoError):
        cns_cross_repo.parse_cross_repo_ref("https://example.com/a/b")

    # Cross-mount ObjRef parser accepts cns:// and rejects non-cns:// schemes
    cm = cns_cross_repo.parse_cross_mount_ref("cns://sqlite_local/xmdb/specs/EPIC_001/S1-01.md")
    assert cm["backend"] == "sqlite_local" and cm["mount"] == "xmdb"
    with pytest.raises(cns_cross_repo.CrossRepoError):
        cns_cross_repo.parse_cross_mount_ref("file:///tmp/bad")

    primary = _init_git_repo(tmp_path / "xm_primary")
    comp = _make_companion_store(tmp_path, primary, mount_id="xmcomp")
    sq_store = _make_sqlite_store(primary, mount_id="xmdb")

    reg = cns_storage.StoreRegistry.for_repo(primary)
    reg.register_mount("xmcomp", comp, root_path=comp.mount_root)
    reg.register_mount("xmdb", sq_store, root_path=None)

    # Seed public DONE card in git_plain & companion_git, plus private card in sqlite_local
    pub_card = "---\nid: S1-01\ntitle: Public Done\nstatus: done\nvisibility: public\n---\n# Done\n"
    priv_card = "---\nid: S1-02\ntitle: Secret Plan\nstatus: todo\nvisibility: local_private\n---\n# Secret\n"

    gp_ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key="specs/EPIC_001/S1-01.md")
    reg.provider_for(gp_ref).write_cas(gp_ref, pub_card, expected_version=cns_storage.CREATE_IF_ABSENT, scope_id=cns_storage.SCOPE_PUBLIC)

    cg_ref = cns_storage.ObjRef(backend="companion_git", mount="xmcomp", logical_key="specs/EPIC_001/S1-01.md")
    comp.write_cas(cg_ref, pub_card, expected_version=cns_storage.CREATE_IF_ABSENT, scope_id=cns_storage.SCOPE_PUBLIC)

    sq_pub_ref = cns_storage.ObjRef(backend="sqlite_local", mount="xmdb", logical_key="specs/EPIC_001/S1-01.md")
    sq_priv_ref = cns_storage.ObjRef(backend="sqlite_local", mount="xmdb", logical_key="specs/EPIC_001/S1-02.md")
    sq_store.write_cas(sq_pub_ref, pub_card, expected_version=cns_storage.CREATE_IF_ABSENT, scope_id=cns_storage.SCOPE_PUBLIC)
    sq_store.write_cas(sq_priv_ref, priv_card, expected_version=cns_storage.CREATE_IF_ABSENT, scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)

    calls = _forbid_git_subprocesses(monkeypatch)
    local_viewer = cns_storage.ViewerContext.local_cli()
    pub_viewer = cns_storage.ViewerContext.public_only()

    for ref in (gp_ref, cg_ref, sq_pub_ref):
        res = cns_cross_repo.resolve_cross_repo_dependency(
            ref.uri,
            local_repo_root=primary,
            store_registry=reg,
            viewer=pub_viewer,
        )
        assert res["satisfied"] is True
        assert res["opaque"] is False
        assert res["foreign_title"] == "Public Done"

    # Private card on sqlite_local is strictly opaque to public viewer
    locked_res = cns_cross_repo.resolve_cross_repo_dependency(
        sq_priv_ref.uri,
        local_repo_root=primary,
        store_registry=reg,
        viewer=pub_viewer,
    )
    assert locked_res["satisfied"] is False
    assert locked_res["opaque"] is True
    assert locked_res["foreign_title"] is None
    assert locked_res["foreign_path"] is None
    assert "Secret" not in json.dumps(locked_res)

    # Cleared local viewer can read it
    ok_priv = cns_cross_repo.resolve_cross_repo_dependency(
        sq_priv_ref.uri,
        local_repo_root=primary,
        store_registry=reg,
        viewer=local_viewer,
    )
    assert ok_priv["foreign_title"] == "Secret Plan"

    # evaluate_repo_cross_links resolves cns:// depends_on_repo entries end-to-end
    ep_work = primary / "specs" / "EPIC_002_TST" / "_cns" / "work"
    ep_work.mkdir(parents=True, exist_ok=True)
    (primary / "specs" / "EPIC_002_TST" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_002_TST\ntitle: Consumer\nstatus: active\n---\n", encoding="utf-8"
    )
    card_meta = {
        "id": "S2-01",
        "title": "Consumer Card",
        "status": "todo",
        "depends_on_repo": [sq_pub_ref.uri, sq_priv_ref.uri],
    }
    (ep_work / "S2-01.md").write_text(
        f"---\n{yaml.safe_dump(card_meta, sort_keys=False)}---\n# Body\n", encoding="utf-8"
    )
    ev = cns_cross_repo.evaluate_repo_cross_links(primary, store_registry=reg, viewer=pub_viewer)
    assert ev["summary"]["total_links"] == 2
    assert ev["summary"]["satisfied_links"] == 1
    assert len(ev["blocked_cards"]) == 1

    assert calls == []


# ---------------------------------------------------------------------------
# 6. Zero-Overhead git_plain Startup Test
# ---------------------------------------------------------------------------


def test_zero_sqlite_and_entry_points_overhead_on_import() -> None:
    import site

    extra_paths = [p for p in [site.getusersitepackages(), *sys.path] if isinstance(p, str) and p]
    code = f"""
import importlib.metadata as im, sys
ep_calls = []
orig_ep = im.entry_points
def _spy(*a, **k):
    ep_calls.append((a, k))
    return orig_ep(*a, **k)
im.entry_points = _spy
for p in {extra_paths!r}:
    if p not in sys.path:
        sys.path.append(p)
sys.path.insert(0, "framework")
import cns_rollback, cns_chain, cns_bakeoff, cns_reflex, cns_cross_repo
assert "sqlite3" not in sys.modules, f"sqlite3 imported at startup: {{sys.modules.get('sqlite3')}}"
assert ep_calls == [], f"entry_points() called at startup: {{ep_calls}}"
print("OK")
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "OK"
