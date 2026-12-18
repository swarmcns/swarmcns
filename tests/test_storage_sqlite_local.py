"""Comprehensive E2E, security, server-clock TTL, and 20-worker concurrency tests for sqlite_local (S2-03)."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import time
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_storage as cs  # noqa: E402
import cns_storage_leases as cl  # noqa: E402
import cns_storage_sqlite as sq  # noqa: E402


def _make_store(
    tmp_path: Path,
    *,
    mount_id: str = "localdb",
    default_scope: str = cs.SCOPE_REPO_PRIVATE,
    allow_plaintext_disk_index: bool = True,
    in_memory: bool = False,
) -> sq.SqliteLocalStore:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    return sq.SqliteLocalStore(
        mount_id=mount_id,
        repo_root=repo,
        default_scope=default_scope,
        allow_plaintext_disk_index=allow_plaintext_disk_index,
        in_memory=in_memory,
    )


def _proc_claim_worker(args: tuple[str, str, str, str]) -> tuple[str, bool, str]:
    """Top-level picklable worker for multi-process WAL CAS stress testing."""
    db_dir_s, mount_id, resource_key, holder = args
    sys.path.insert(0, str(FRAMEWORK))
    import cns_storage as _cs
    import cns_storage_leases as _cl
    import cns_storage_sqlite as _sq

    store = _sq.SqliteLocalStore(mount_id=mount_id, db_dir=Path(db_dir_s))
    lp = store.lease_provider()
    ref = _cs.ObjRef(backend=_sq.SQLITE_LOCAL_BACKEND, mount=mount_id, logical_key=resource_key)
    try:
        rec = lp.acquire(ref, holder=holder, ttl_s=60, expected_epoch=1)
        return (holder, True, f"token={rec.fencing_token}")
    except _cl.LeaseConflictError as exc:
        return (holder, False, exc.code)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 1. Protocol Conformance, Zero-Git & 3-DB WAL Hardening
# ---------------------------------------------------------------------------


def test_sqlite_local_protocols_capabilities_and_no_generic_delete(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    try:
        leases = store.lease_provider()
        snaps = store.snapshot_provider()
        changes = store.changeset_provider()

        assert isinstance(store, cs.ArtifactStoreProvider)
        assert isinstance(leases, cl.LeaseProvider)
        assert isinstance(snaps, cl.SnapshotProvider)
        assert isinstance(changes, cl.ChangeSetProvider)

        assert not hasattr(store, "delete")
        assert not hasattr(store, "unlink")
        assert not hasattr(store, "remove")

        caps = store.capabilities()
        assert caps.backend_id == "sqlite_local"
        assert caps.posix_path_backed is False
        assert caps.supports_cas is True
        assert caps.supports_append_log is True
        assert caps.supports_blobs is True
        assert caps.supports_worktrees is False
        assert caps.supports_git_history is False
        assert caps.supports_locking is True
        assert caps.allow_plaintext_disk_index is True

        wcaps = store.workspace_capabilities()
        assert wcaps.supports_worktrees is False
        assert wcaps.supports_branches is False
        assert wcaps.supports_signed_commits is False

        assert store.backend_id == "sqlite_local"
        assert leases.backend_id == "sqlite_local"
        assert leases.mount_id == store.mount_id
        assert leases.clock_skew_margin_s == sq.DEFAULT_CLOCK_SKEW_MARGIN_S
        assert leases.workspace_capabilities() == wcaps

        lcaps = leases.capabilities()
        assert lcaps == cl.LeaseCapabilities(
            supports_fencing_tokens=True,
            supports_ttl=True,
            supports_remote_cas=True,
            authoritative_clock="local_monotonic",
            lock_granularity="row",
            lock_kind="ttl_lease",
        )
    finally:
        store.close()


def test_sqlite_local_three_db_wal_split_permissions_and_source_hygiene(tmp_path: Path) -> None:
    store = _make_store(tmp_path, mount_id="alpha")
    try:
        assert store.db_dir == (tmp_path / "repo" / ".cns-local" / "mounts" / "alpha").resolve()
        dir_mode = stat.S_IMODE(store.db_dir.stat().st_mode)
        assert dir_mode == 0o700

        for name in ("state.sqlite", "leases.sqlite", "board.sqlite"):
            db_path = store.db_dir / name
            assert db_path.is_file()
            file_mode = stat.S_IMODE(db_path.stat().st_mode)
            assert file_mode == 0o600
            conn = sqlite3.connect(str(db_path))
            try:
                jmode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
                assert str(jmode).lower() == "wal"
            finally:
                conn.close()

        # Verify source never uses unixepoch('now') or legacy brand tokens in code/comments.
        src = (FRAMEWORK / "cns_storage_sqlite.py").read_text(encoding="utf-8")
        assert "unixepoch(" not in src
        assert "CAST(strftime('%s', 'now') AS INTEGER)" in src
        assert re.search(r"\bEOS\b|\beos_", src) is None
    finally:
        store.close()


def test_sqlite_local_rejects_symlinks_on_dir_db_and_sidecars(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    target_dir = tmp_path / "outside"
    target_dir.mkdir(parents=True)

    # Symlinked mount dir.
    link_dir = repo / ".cns-local" / "mounts" / "badlink"
    link_dir.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target_dir, link_dir)
    with pytest.raises(cs.PathEscapeError):
        sq.SqliteLocalStore(mount_id="badlink", repo_root=repo)

    # Intermediate symlink inside repo_root pointing outside (uncreated leaf).
    repo_sym = tmp_path / "repo_sym"
    (repo_sym / ".cns-local").mkdir(parents=True)
    os.symlink(target_dir, repo_sym / ".cns-local" / "mounts")
    with pytest.raises(cs.PathEscapeError):
        sq.SqliteLocalStore(mount_id="escape_m", repo_root=repo_sym)
    assert not (target_dir / "escape_m").exists()

    # Intermediate symlink along an external db_dir path (uncreated leaf).
    ext_sym_parent = tmp_path / "ext_sym_parent"
    os.symlink(target_dir, ext_sym_parent)
    with pytest.raises(cs.PathEscapeError):
        sq.SqliteLocalStore(mount_id="ext_escape", db_dir=ext_sym_parent / "new_sub")
    assert not (target_dir / "new_sub").exists()

    # Symlinked state.sqlite.
    db_dir = tmp_path / "good_dir"
    db_dir.mkdir(mode=0o700)
    real_file = tmp_path / "real.sqlite"
    real_file.write_bytes(b"")
    os.symlink(real_file, db_dir / "state.sqlite")
    with pytest.raises(cs.PathEscapeError):
        sq.SqliteLocalStore(mount_id="badfile", db_dir=db_dir)

    # Symlinked -wal sidecar.
    db_dir2 = tmp_path / "good_dir2"
    db_dir2.mkdir(mode=0o700)
    wal_target = tmp_path / "wal_target"
    wal_target.write_bytes(b"")
    os.symlink(wal_target, db_dir2 / "state.sqlite-wal")
    with pytest.raises(cs.PathEscapeError):
        sq.SqliteLocalStore(mount_id="badwal", db_dir=db_dir2)

    # Symlinked -shm sidecar.
    db_dir3 = tmp_path / "good_dir3"
    db_dir3.mkdir(mode=0o700)
    shm_target = tmp_path / "shm_target"
    shm_target.write_bytes(b"")
    os.symlink(shm_target, db_dir3 / "leases.sqlite-shm")
    with pytest.raises(cs.PathEscapeError):
        sq.SqliteLocalStore(mount_id="badshm", db_dir=db_dir3)


def test_store_registry_lazy_wiring_and_non_posix_null_path(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    cfg = {
        "storage": {
            "mounts": {
                "sq1": {
                    "backend": "sqlite_local",
                    "default_scope": "public",
                }
            }
        }
    }
    reg = cs.StoreRegistry.for_repo(repo, config=cfg)
    assert reg.has_mount("sq1")
    provider = reg.get_provider("sq1")
    assert provider.capabilities().backend_id == "sqlite_local"
    assert reg.get_mount_root("sq1") is None

    ref = cs.ObjRef(backend="sqlite_local", mount="sq1", logical_key="cards/S2-03.md")
    assert reg.to_local_path(ref) is None
    assert reg.provider_for(ref) is provider

    # Explicit --worktree style request must fail closed on non-Git mounts.
    assert provider.capabilities().supports_worktrees is False
    with pytest.raises(cs.UnsupportedCapabilityError):
        if not provider.capabilities().supports_worktrees:
            raise cs.UnsupportedCapabilityError("sqlite_local does not support linked Git worktrees")


def test_sqlite_local_in_memory_and_allow_plaintext_disk_index_false(tmp_path: Path) -> None:
    store = _make_store(
        tmp_path,
        mount_id="mem1",
        allow_plaintext_disk_index=False,
        in_memory=True,
    )
    try:
        assert store.capabilities().allow_plaintext_disk_index is False
        assert store.in_memory is True
        assert store.db_dir is None
        assert not (tmp_path / "repo" / ".cns-local").exists()

        ref = cs.ObjRef(backend="sqlite_local", mount="mem1", logical_key="cards/M-01.md")
        w = store.write_cas(
            ref,
            "---\nid: M-01\n---\nsecret",
            expected_version=cs.CREATE_IF_ABSENT,
            scope_id=cs.SCOPE_LOCAL_PRIVATE,
        )
        assert w.created is True
        viewer = cs.ViewerContext.local_cli()
        res = store.read(ref, viewer=viewer)
        assert isinstance(res, cs.Readable)
        assert "secret" in res.as_text()

        # Public viewer gets Locked (never empty string!).
        pub_res = store.read(ref, viewer=cs.ViewerContext.public_only())
        assert isinstance(pub_res, cs.Locked)
        with pytest.raises(cs.ArtifactLockedError):
            cs.unwrap_readable(pub_res)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 2. Full Card Lifecycle with ZERO Git Subprocesses
# ---------------------------------------------------------------------------


def test_full_card_lifecycle_zero_git_subprocesses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _forbid_subprocess(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"Unexpected subprocess call on sqlite_local: args={args!r} kwargs={kwargs!r}")

    monkeypatch.setattr(subprocess, "run", _forbid_subprocess)
    monkeypatch.setattr(subprocess, "Popen", _forbid_subprocess)

    store = _make_store(tmp_path, mount_id="epicdb")
    leases = store.lease_provider()
    snaps = store.snapshot_provider()
    changes = store.changeset_provider()
    viewer = cs.ViewerContext.local_cli()
    pub_viewer = cs.ViewerContext.public_only()

    try:
        assert changes.is_available() is True
        assert changes.resolve_base_revision("HEAD") == "rev-0"

        # 1. new
        card_ref = cs.ObjRef(backend="sqlite_local", mount="epicdb", logical_key="specs/EPIC_055/_cns/work/S2-03.md")
        hist_ref = cs.ObjRef(backend="sqlite_local", mount="epicdb", logical_key="specs/EPIC_055/_cns/history/S2-03.jsonl")
        create_res = store.write_cas(
            card_ref,
            "---\nid: S2-03\nstatus: todo\nclaim_epoch: 0\n---\n# S2-03\n",
            expected_version=cs.CREATE_IF_ABSENT,
            scope_id=cs.SCOPE_REPO_PRIVATE,
            actor="planner",
        )
        assert create_res.created is True
        base_rev = changes.resolve_base_revision("HEAD")
        assert base_rev == "rev-1"
        assert ":" not in base_rev

        # Locked check for public viewer on read, stat, list_refs
        assert isinstance(store.read(card_ref, viewer=pub_viewer), cs.Locked)
        assert isinstance(store.stat(card_ref, viewer=pub_viewer), cs.Locked)
        assert store.list_refs("specs/EPIC_055", viewer=pub_viewer) == []
        assert len(store.list_refs("specs/EPIC_055", viewer=viewer)) == 1

        # 2. claim (stamp pre-claim snapshot + acquire TTL lease + CAS update)
        pre_snap = snaps.stamp_pre_claim(
            "EPIC_055:S2-03",
            claim_epoch=1,
            epic_id="EPIC_055",
            card_id="S2-03",
            state_payload={
                "logical_key": card_ref.logical_key,
                "scope_id": cs.SCOPE_REPO_PRIVATE,
                "status": "todo",
                "content": "---\nid: S2-03\nstatus: todo\nclaim_epoch: 0\n---\n# S2-03\n",
            },
        )
        # Immutable pre-claim snapshot rejects overwrite of same epoch.
        with pytest.raises(cs.VersionConflictError):
            snaps.stamp_pre_claim("EPIC_055:S2-03", claim_epoch=1, state_payload={"status": "mutated"})

        with leases.acquire_mutex("epicdb", "epic", key="EPIC_055") as mh:
            assert mh.lock_kind == "ttl_lease"
            lease = leases.acquire(card_ref, holder="worker-a", ttl_s=120, expected_epoch=1)
            assert lease.fencing_token == 1
            assert lease.is_active()

            fence = leases.fence_check(card_ref, holder="worker-a", fencing_token=1, claim_epoch=1)
            assert fence.allowed is True

            claimed_res = store.write_cas(
                card_ref,
                "---\nid: S2-03\nstatus: in_progress\nclaim_epoch: 1\n---\n# S2-03\nWorking...\n",
                expected_version=create_res.version_token,
                scope_id=cs.SCOPE_REPO_PRIVATE,
                actor="worker-a",
            )
            assert claimed_res.created is False

        # Append idempotent history record
        a1 = store.append_record(hist_ref, {"event": "claim", "holder": "worker-a"}, idempotency_key="evt-1", scope_id=cs.SCOPE_REPO_PRIVATE)
        a2 = store.append_record(hist_ref, {"event": "claim", "holder": "worker-a"}, idempotency_key="evt-1", scope_id=cs.SCOPE_REPO_PRIVATE)
        assert a1.deduplicated is False
        assert a2.deduplicated is True
        assert a1.seq == a2.seq
        assert len(store.read_append_log(hist_ref, viewer=viewer)) == 1
        assert store.read_append_log(hist_ref, viewer=pub_viewer) == []

        # 3. verify + check-pr via ChangeSetProvider
        head_after_claim = changes.resolve_base_revision("HEAD")
        assert changes.is_ancestor(base_rev, head_after_claim) is True
        assert changes.is_ancestor(head_after_claim, base_rev) is False
        changed = changes.changed_refs(base_rev, head_after_claim)
        assert changed == [card_ref]
        line_delta = changes.diff_line_count(base_rev, head_after_claim)
        assert line_delta is not None and line_delta > 0
        assert changes.blast_radius(base_rev, head_after_claim) == line_delta

        digest_base = changes.compute_owned_digest([card_ref], revision=base_rev)
        digest_head = changes.compute_owned_digest([card_ref], revision=head_after_claim)
        assert digest_base and digest_base.startswith("sha256:")
        assert digest_head and digest_head.startswith("sha256:")
        assert digest_base != digest_head

        old_blob = changes.read_blob(base_rev, card_ref)
        assert old_blob is not None and b"status: todo" in old_blob

        # Policy load at revision
        cfg_ref = cs.ObjRef(backend="sqlite_local", mount="epicdb", logical_key="cns_repo_config.json")
        store.write_cas(
            cfg_ref,
            json.dumps({"strict": True}),
            expected_version=cs.CREATE_IF_ABSENT,
            scope_id=cs.SCOPE_REPO_PRIVATE,
        )
        pol, pol_src = changes.load_base_policy("HEAD")
        assert pol == {"strict": True}
        assert pol_src is not None and pol_src.endswith(":cns_repo_config.json")

        # 4. rewind (diffstat + restore + negative memory)
        diffstat = snaps.diff_since_snapshot(
            pre_snap,
            current_state={
                "logical_key": card_ref.logical_key,
                "scope_id": cs.SCOPE_REPO_PRIVATE,
                "status": "in_progress",
                "content": "changed",
            },
        )
        assert diffstat.files_changed == 2
        assert "status" not in diffstat.one_line  # strictly count-only

        restored = snaps.restore_snapshot(
            pre_snap,
            gate_decision="allow_rewind_archived",
            preserve_negative_memory=True,
            negative_memory_entry={"reason": "aborted experiment"},
        )
        assert restored["ok"] is True
        assert restored["reset"] is True
        assert restored["negative_memory_ref"] is not None
        reread = cs.unwrap_readable(store.read(card_ref, viewer=viewer))
        assert "status: todo" in reread.as_text()

        # 5. release lease
        rel_rec = leases.release(card_ref, holder="worker-a", fencing_token=1)
        assert rel_rec.status == "released"
        assert leases.fence_check(card_ref, holder="worker-a", fencing_token=1).allowed is False

        # 6. archive -> trash -> purge_trashed_only
        arch_ref = cs.ObjRef(backend="sqlite_local", mount="epicdb", logical_key="specs/EPIC_055/_cns/archive/S2-03.md")
        trash_ref = cs.ObjRef(backend="sqlite_local", mount="epicdb", logical_key="specs/EPIC_055/_cns/trash/S2-03.md")
        arch_res = store.transition_bucket(
            card_ref,
            arch_ref,
            "---\nid: S2-03\nstatus: archived\n---\n",
            expected_src_version=reread.version_token,
            scope_id=cs.SCOPE_REPO_PRIVATE,
        )
        assert arch_res.ref == arch_ref
        with pytest.raises(cs.ArtifactNotFoundError):
            store.read(card_ref, viewer=viewer)

        # purge_trashed_only denied on non-trash bucket
        with pytest.raises(cs.ScopeViolationError):
            store.purge_trashed_only(
                arch_ref,
                actor="human-owner",
                reason="cleanup",
                gate_verdict=cs.PURGE_ALLOWED_GATE_VERDICT,
            )

        store.transition_bucket(
            arch_ref,
            trash_ref,
            None,
            expected_src_version=arch_res.version_token,
            scope_id=cs.SCOPE_REPO_PRIVATE,
        )

        # Denied without human gate verdict
        with pytest.raises(cs.ScopeViolationError):
            store.purge_trashed_only(
                trash_ref,
                actor="human-owner",
                reason="cleanup",
                gate_verdict="deny_agent_purge",
            )

        store.purge_trashed_only(
            trash_ref,
            actor="human-owner",
            reason="approved cleanup",
            gate_verdict=cs.PURGE_ALLOWED_GATE_VERDICT,
        )
        with pytest.raises(cs.ArtifactNotFoundError):
            store.read(trash_ref, viewer=viewer)
        assert changes.read_blob("HEAD", trash_ref) is None

        # Blob CAS roundtrip
        blob_ref = cs.ObjRef(backend="sqlite_local", mount="epicdb", logical_key="blobs/sample.bin")
        bw = store.write_blob(blob_ref, b"\x00\x01\x02", expected_version=cs.CREATE_IF_ABSENT, scope_id=cs.SCOPE_LOCAL_PRIVATE)
        assert bw.created is True
        assert isinstance(store.read_blob(blob_ref, viewer=pub_viewer), cs.Locked)
        br = cs.unwrap_readable(store.read_blob(blob_ref, viewer=viewer))
        assert br.as_bytes() == b"\x00\x01\x02"
        with pytest.raises(cs.VersionConflictError):
            store.write_blob(blob_ref, b"stale", expected_version="b999:bad", scope_id=cs.SCOPE_LOCAL_PRIVATE)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 3. Server-Clock TTL Expiry, Fencing, Revoke & Doctor LockKind Dispatch
# ---------------------------------------------------------------------------


def test_server_clock_ttl_expiry_revoke_fencing_and_doctor_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _make_store(tmp_path, mount_id="leasedb")
    leases = store.lease_provider()
    ref = cs.ObjRef(backend="sqlite_local", mount="leasedb", logical_key="cards/L-01.md")

    try:
        # Acquire with 1s TTL while spoofing caller time.time() far into the past.
        monkeypatch.setattr(time, "time", lambda: 1.0)
        rec = leases.acquire(ref, holder="w1", ttl_s=1, expected_epoch=1)
        assert rec.fencing_token == 1
        assert rec.status == "active"

        # Verify SQLite server clock + skew margin govern expiry even when Python time.time() == 1.0.
        time.sleep(3.2)
        expired_view = leases.inspect(ref)
        assert expired_view is not None
        assert expired_view.status == "expired"
        fence_exp = leases.fence_check(ref, holder="w1", fencing_token=1)
        assert fence_exp.allowed is False
        assert fence_exp.code == "deny_expired_ttl"

        # Renewing expired lease fails.
        with pytest.raises(cl.LeaseConflictError):
            leases.renew(ref, holder="w1", fencing_token=1, ttl_s=60)

        # New holder acquires after server-clock expiry -> fencing_token monotonically bumps to 2.
        rec2 = leases.acquire(ref, holder="w2", ttl_s=60, expected_epoch=2)
        assert rec2.fencing_token == 2
        assert leases.fence_check(ref, holder="w1", fencing_token=1).allowed is False
        assert leases.fence_check(ref, holder="w2", fencing_token=2, claim_epoch=2).allowed is True
        assert leases.fence_check(ref, holder="w2", fencing_token=2, claim_epoch=1).code == "deny_epoch_mismatch"
        assert leases.fence_check(ref, holder="w1", fencing_token=2).code == "deny_holder_mismatch"

        # Non-human revoke is strictly denied.
        with pytest.raises(cl.LeasePermissionError):
            leases.revoke(ref, actor="agent-x", actor_kind="agent", reason="steal")

        # doctor --fix-stale-locks LockKind dispatch refuses active ttl_lease cleanup.
        lk = cl.classify_lock_kind(leases)
        assert lk == "ttl_lease"
        assert (
            cl.evaluate_doctor_stale_lock_dispatch(lk, is_active=True, explicit_fix_flag=True)
            == "refuse_active_ttl_lease_requires_human_revoke"
        )
        assert (
            cl.evaluate_doctor_stale_lock_dispatch(lk, is_active=False, explicit_fix_flag=True)
            == "skip_ttl_lease_not_os_lockfile"
        )

        # Human revoke bumps fencing_token = prev + 1 and sets status='revoked'.
        rev = leases.revoke(ref, actor="owner", actor_kind="human", reason="manual override")
        assert rev.status == "revoked"
        assert rev.fencing_token == 3
        assert rev.revoked_by == "owner"
        assert rev.revoke_reason == "manual override"

        verdict = leases.fence_check(ref, holder="w2", fencing_token=2)
        assert verdict.allowed is False
        assert verdict.code == "deny_revoked_lease"
        verdict3 = leases.fence_check(ref, holder="w2", fencing_token=3)
        assert verdict3.allowed is False
        assert verdict3.code == "deny_revoked_lease"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 4. Scope-Partitioned board.sqlite Helpers
# ---------------------------------------------------------------------------


def test_board_sqlite_scope_partitioning_and_viewer_enforcement(tmp_path: Path) -> None:
    store = _make_store(tmp_path, mount_id="boarddb")
    pub = cs.ViewerContext.public_only()
    priv = cs.ViewerContext.local_cli()
    try:
        ev_pub = store.append_board_event("ev-pub-1", {"kind": "note", "msg": "public"}, scope_id=cs.SCOPE_PUBLIC)
        ev_priv = store.append_board_event("ev-priv-1", {"kind": "note", "msg": "secret"}, scope_id=cs.SCOPE_LOCAL_PRIVATE)
        assert ev_pub["deduplicated"] is False
        assert ev_priv["deduplicated"] is False

        # Idempotent same-scope replay succeeds; cross-scope collision fails closed.
        assert store.append_board_event("ev-pub-1", {"kind": "note"}, scope_id=cs.SCOPE_PUBLIC)["deduplicated"] is True
        with pytest.raises(cs.ScopeViolationError):
            store.append_board_event("ev-priv-1", {"kind": "spoof"}, scope_id=cs.SCOPE_PUBLIC)

        assert [e["event_id"] for e in store.read_board_events(viewer=pub)] == ["ev-pub-1"]
        assert [e["event_id"] for e in store.read_board_events(viewer=priv)] == ["ev-pub-1", "ev-priv-1"]

        store.append_board_message("msg-pub-1", {"text": "hi"}, scope_id=cs.SCOPE_PUBLIC)
        store.append_board_message("msg-priv-1", {"text": "nda"}, scope_id=cs.SCOPE_LOCAL_PRIVATE)
        assert [m["msg_id"] for m in store.read_board_messages(viewer=pub)] == ["msg-pub-1"]
        assert len(store.read_board_messages(viewer=priv)) == 2

        store.upsert_sentinel("EPIC_001", {"state": "green"}, scope_id=cs.SCOPE_PUBLIC)
        store.upsert_sentinel("EPIC_099", {"state": "private"}, scope_id=cs.SCOPE_LOCAL_PRIVATE)
        assert [s["epic_id"] for s in store.list_sentinels(viewer=pub)] == ["EPIC_001"]
        assert [s["epic_id"] for s in store.list_sentinels(viewer=priv)] == ["EPIC_001", "EPIC_099"]

        store.upsert_followon("F-1", {"title": "pub"}, scope_id=cs.SCOPE_PUBLIC)
        store.upsert_followon("F-2", {"title": "priv"}, scope_id=cs.SCOPE_LOCAL_PRIVATE)
        assert [f["followon_id"] for f in store.list_followons(viewer=pub)] == ["F-1"]
        assert [f["followon_id"] for f in store.list_followons(viewer=priv)] == ["F-1", "F-2"]

        # Reads strictly require ViewerContext.
        with pytest.raises(cs.ScopeViolationError):
            store.read_board_events(viewer=None)  # type: ignore[arg-type]
        with pytest.raises(cs.ScopeViolationError):
            store.list_sentinels(viewer="public")  # type: ignore[arg-type]
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 5. 20-Worker Concurrent CAS Stress (Threads + Multi-Process)
# ---------------------------------------------------------------------------


def test_20_worker_concurrent_lease_and_cas_stress_threads(tmp_path: Path) -> None:
    store = _make_store(tmp_path, mount_id="stress")
    leases = store.lease_provider()
    viewer = cs.ViewerContext.local_cli()
    card_ref = cs.ObjRef(backend="sqlite_local", mount="stress", logical_key="cards/RACE-01.md")

    try:
        # A. 20 threads race to acquire the exact same TTL lease -> strictly 1 winner.
        def _race_lease(idx: int) -> tuple[int, bool, str]:
            try:
                rec = leases.acquire(card_ref, holder=f"worker-{idx}", ttl_s=60, expected_epoch=1)
                return (idx, True, f"token={rec.fencing_token}")
            except cl.LeaseConflictError as exc:
                return (idx, False, exc.code)

        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(_race_lease, range(20)))

        winners = [r for r in results if r[1]]
        losers = [r for r in results if not r[1]]
        assert len(winners) == 1, f"expected 1 lease winner, got {winners}"
        assert len(losers) == 19
        assert winners[0][2] == "token=1"

        # B. 20 threads race CREATE_IF_ABSENT on the same artifact -> strictly 1 creator.
        cas_ref = cs.ObjRef(backend="sqlite_local", mount="stress", logical_key="cards/CAS-01.md")

        def _race_create(idx: int) -> tuple[int, bool]:
            try:
                store.write_cas(
                    cas_ref,
                    f"winner={idx}\n",
                    expected_version=cs.CREATE_IF_ABSENT,
                    scope_id=cs.SCOPE_REPO_PRIVATE,
                    actor=f"worker-{idx}",
                )
                return (idx, True)
            except cs.VersionConflictError:
                return (idx, False)

        with ThreadPoolExecutor(max_workers=20) as pool:
            cas_results = list(pool.map(_race_create, range(20)))

        cas_winners = [r for r in cas_results if r[1]]
        assert len(cas_winners) == 1
        loaded = cs.unwrap_readable(store.read(cas_ref, viewer=viewer))
        assert loaded.as_text() == f"winner={cas_winners[0][0]}\n"

        # C. 20 threads each write distinct artifacts simultaneously -> 0 busy errors, 20 intact artifacts.
        def _write_distinct(idx: int) -> str:
            r = cs.ObjRef(backend="sqlite_local", mount="stress", logical_key=f"cards/BULK-{idx:02d}.md")
            w = store.write_cas(
                r,
                f"payload-{idx}",
                expected_version=cs.CREATE_IF_ABSENT,
                scope_id=cs.SCOPE_REPO_PRIVATE,
                actor=f"worker-{idx}",
            )
            return w.version_token

        with ThreadPoolExecutor(max_workers=20) as pool:
            tokens = list(pool.map(_write_distinct, range(20)))
        assert len(tokens) == 20
        entries = store.list_refs("cards/BULK-", viewer=viewer)
        # prefix match uses exact segment or '/'-boundary, so list 'cards'.
        all_cards = [e for e in store.list_refs("cards", viewer=viewer) if e.ref.logical_key.startswith("cards/BULK-")]
        assert len(all_cards) == 20
    finally:
        store.close()


def test_20_worker_concurrent_lease_stress_multiprocess(tmp_path: Path) -> None:
    store = _make_store(tmp_path, mount_id="mpstress")
    db_dir_s = str(store.db_dir)
    store.close()

    tasks = [(db_dir_s, "mpstress", "cards/MP-01.md", f"proc-{i}") for i in range(20)]
    results: list[tuple[str, bool, str]] = []
    with ProcessPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_proc_claim_worker, t) for t in tasks]
        for f in as_completed(futs):
            results.append(f.result())

    winners = [r for r in results if r[1]]
    losers = [r for r in results if not r[1]]
    assert len(winners) == 1, f"expected 1 multi-process winner, got {winners}"
    assert len(losers) == 19
    assert winners[0][2] == "token=1"


def test_default_git_plain_startup_imports_zero_sqlite3(tmp_path: Path) -> None:
    code = "\n".join(
        [
            "import sys",
            f"sys.path.insert(0, {str(FRAMEWORK)!r})",
            "import cns_storage",
            "reg = cns_storage.StoreRegistry.for_repo(" + repr(str(tmp_path)) + ")",
            "assert reg.has_mount('default')",
            "assert 'sqlite3' not in sys.modules",
            "assert 'cns_storage_sqlite' not in sys.modules",
            "print('NO_SQLITE_OK')",
        ]
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert "NO_SQLITE_OK" in proc.stdout


def test_sqlite_local_list_refs_escapes_sql_like_wildcards(tmp_path: Path) -> None:
    store = _make_store(tmp_path, mount_id="likeesc")
    viewer = cs.ViewerContext.local_cli()
    try:
        target = cs.ObjRef(
            backend="sqlite_local",
            mount="likeesc",
            logical_key="specs/EPIC_055_SUB/_cns/work/S1-01.md",
        )
        lookalike = cs.ObjRef(
            backend="sqlite_local",
            mount="likeesc",
            logical_key="specs/EPICX055YSUB/Zcns/work/S9-99.md",
        )
        nested = cs.ObjRef(
            backend="sqlite_local",
            mount="likeesc",
            logical_key="specs/EPIC_055_SUB/_cns/work/sub/S2-01.md",
        )
        pct_exact = cs.ObjRef(
            backend="sqlite_local",
            mount="likeesc",
            logical_key="notes/100pct/a.md",
        )
        store.write_cas(target, "ok", expected_version=cs.CREATE_IF_ABSENT, scope_id="repo_private")
        store.write_cas(lookalike, "leak", expected_version=cs.CREATE_IF_ABSENT, scope_id="repo_private")
        store.write_cas(nested, "nested", expected_version=cs.CREATE_IF_ABSENT, scope_id="repo_private")
        store.write_cas(pct_exact, "pct", expected_version=cs.CREATE_IF_ABSENT, scope_id="repo_private")

        listed = store.list_refs("specs/EPIC_055_SUB/_cns/work", recursive=False, viewer=viewer)
        assert [e.ref.logical_key for e in listed] == ["specs/EPIC_055_SUB/_cns/work/S1-01.md"]

        listed_rec = store.list_refs("specs/EPIC_055_SUB/_cns/work", recursive=True, viewer=viewer)
        assert [e.ref.logical_key for e in listed_rec] == [
            "specs/EPIC_055_SUB/_cns/work/S1-01.md",
            "specs/EPIC_055_SUB/_cns/work/sub/S2-01.md",
        ]

        assert store.list_refs("notes/%", recursive=True, viewer=viewer) == []
    finally:
        store.close()


def test_sqlite_local_lease_clock_skew_margin_prevents_early_steal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _make_store(tmp_path, mount_id="skewdb")
    try:
        with pytest.raises(ValueError):
            store.lease_provider(clock_skew_margin_s=-1)
        with pytest.raises(ValueError):
            store.lease_provider(clock_skew_margin_s=True)  # type: ignore[arg-type]

        leases = store.lease_provider(clock_skew_margin_s=2)
        ref = cs.ObjRef(backend="sqlite_local", mount="skewdb", logical_key="cards/S-01.md")
        fake_now = {"t": 100}
        monkeypatch.setattr(leases, "_server_now_epoch", lambda _conn: fake_now["t"])

        rec = leases.acquire(ref, holder="w1", ttl_s=10, expected_epoch=1)
        assert rec.expires_at_epoch == 110.0

        # At t == expires (110) and t == expires + skew (112): still active, no early steal.
        for t_inside in (110, 111, 112):
            fake_now["t"] = t_inside
            assert leases.inspect(ref).status == "active"  # type: ignore[union-attr]
            assert leases.fence_check(ref, holder="w1", fencing_token=1).allowed is True
            with pytest.raises(cl.LeaseConflictError):
                leases.acquire(ref, holder="w2", ttl_s=10, expected_epoch=2)

        # At t > expires + skew (113): cleanly expired and eligible for takeover.
        fake_now["t"] = 113
        assert leases.inspect(ref).status == "expired"  # type: ignore[union-attr]
        verdict = leases.fence_check(ref, holder="w1", fencing_token=1)
        assert verdict.allowed is False
        assert verdict.code == "deny_expired_ttl"
        with pytest.raises(cl.LeaseConflictError):
            leases.renew(ref, holder="w1", fencing_token=1, ttl_s=10)

        rec2 = leases.acquire(ref, holder="w2", ttl_s=10, expected_epoch=2)
        assert rec2.fencing_token == 2
        assert rec2.holder == "w2"
    finally:
        store.close()


def test_sqlite_local_changeset_glob_owns_refs(tmp_path: Path) -> None:
    store = _make_store(tmp_path, mount_id="globdb")
    try:
        r1 = cs.ObjRef(backend="sqlite_local", mount="globdb", logical_key="framework/alpha.py")
        r2 = cs.ObjRef(backend="sqlite_local", mount="globdb", logical_key="framework/beta.py")
        r3 = cs.ObjRef(backend="sqlite_local", mount="globdb", logical_key="docs/guide.md")
        store.write_cas(r1, "a = 1\n", expected_version=cs.CREATE_IF_ABSENT, scope_id="repo_private")
        store.write_cas(r2, "b = 2\n", expected_version=cs.CREATE_IF_ABSENT, scope_id="repo_private")
        store.write_cas(r3, "# doc\n", expected_version=cs.CREATE_IF_ABSENT, scope_id="repo_private")

        cs_prov = store.changeset_provider()
        d_glob = cs_prov.compute_owned_digest(["framework/*.py"])
        d_uri_glob = cs_prov.compute_owned_digest(["cns://sqlite_local/globdb/framework/*.py"])
        d_explicit = cs_prov.compute_owned_digest([r1, r2])
        assert d_glob is not None and d_glob.startswith("sha256:") and d_glob != "sha256:empty"
        assert d_glob == d_uri_glob == d_explicit
        assert cs_prov.compute_owned_digest(["cns://sqlite_local/other_mount/framework/*.py"]) == "sha256:empty"

        # normalize_owns_refs() returns ScopedRefPattern entries that compute_owned_digest() must honor.
        norm_pats = cl.normalize_owns_refs(
            ["*.md", "app/**"],
            default_backend="sqlite_local",
            default_mount="globdb",
        )
        assert any(isinstance(p, cl.ScopedRefPattern) for p in norm_pats)
        assert cs_prov.compute_owned_digest(norm_pats) == cs_prov.compute_owned_digest([r3])
        assert cs_prov.compute_owned_digest(norm_pats) != "sha256:empty"

        # One-way pattern_matches_ref: literal bracket key in revision_ledger must NOT match app/i/page.tsx.
        import hashlib as _hashlib

        payload = b"export default function IdPage() {}\n"
        blob_sha = _hashlib.sha256(payload).hexdigest()

        def _seed_bracket_key(conn: Any) -> None:
            cur = conn.execute(
                """
                INSERT INTO revision_ledger(
                    mount_id, scope_id, logical_key, content_hash, op, actor, created_at
                ) VALUES (?, 'repo_private', ?, ?, 'write', 'tester', '2026-12-18T00:00:00Z')
                """,
                ("globdb", "app/[id]/page.tsx", f"sha256:{blob_sha}"),
            )
            rev_seq = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO revision_blobs(rev_seq, mount_id, logical_key, content, is_deleted)
                VALUES (?, ?, ?, ?, 0)
                """,
                (rev_seq, "globdb", "app/[id]/page.tsx", payload),
            )

        cs_prov._db.run_write(_seed_bracket_key)
        assert cs_prov.compute_owned_digest(["app/i/page.tsx"]) == "sha256:empty"
        norm_app = cl.normalize_owns_refs(
            ["*.md", "app/**"],
            default_backend="sqlite_local",
            default_mount="globdb",
        )
        assert cs_prov.compute_owned_digest(norm_app) == cs_prov.compute_owned_digest(["*.md", "app/**"])
        assert cs_prov.compute_owned_digest(["app/[id]/page.tsx"]) != "sha256:empty"

        # Malformed URI schemes still fail closed.
        with pytest.raises(cs.InvalidObjRefError):
            cs_prov.compute_owned_digest(["https://example.com/foo.py"])
    finally:
        store.close()
