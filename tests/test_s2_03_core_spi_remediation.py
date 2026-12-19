"""Regression tests for S2-03 Core SPI, Drivers, Leases, Snapshots, Recall Shards & Governance fixes."""

from __future__ import annotations

import gzip
import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
for _p in (ROOT, FRAMEWORK):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_extensions  # noqa: E402
import cns_recall  # noqa: E402
import cns_recall_shards  # noqa: E402
import cns_source_resolve  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_governance  # noqa: E402
import cns_storage_leases  # noqa: E402
import cns_storage_sqlite  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    (repo / "README.md").write_text("# test\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "init")
    return _git(repo, "rev-parse", "HEAD")


# ---------------------------------------------------------------------------
# 1. cns_storage.py: StoreRegistry.for_repo()
# ---------------------------------------------------------------------------


def test_store_registry_rejects_unknown_mount_backend(tmp_path: Path) -> None:
    cfg = {
        "storage": {
            "mounts": {
                "bad": {"backend": "sqlite_typo", "path": str(tmp_path / "db")},
            }
        }
    }
    with pytest.raises(cns_storage.StorageError, match="Unknown storage backend"):
        cns_storage.StoreRegistry.for_repo(tmp_path, config=cfg)


def test_store_registry_lazy_loads_config_and_default_backend(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "cns"
    cfg_dir.mkdir(parents=True)
    db_dir = tmp_path / "sqlite_default"
    (cfg_dir / "cns_repo_config.yaml").write_text(
        f"storage:\n  default_backend: sqlite_local\n  db_dir: {db_dir}\n",
        encoding="utf-8",
    )
    reg = cns_storage.StoreRegistry.for_repo(tmp_path)
    prov = reg.get_provider("default")
    assert prov.capabilities().backend_id == "sqlite_local"
    ref = cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/A.md")
    prov.write_cas(
        ref,
        "hello",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_REPO_PRIVATE,
    )
    res = prov.read(ref, viewer=cns_storage.ViewerContext.local_cli())
    assert isinstance(res, cns_storage.Readable)
    assert res.as_text() == "hello"


# ---------------------------------------------------------------------------
# 2. cns_storage_git.py: front matter floor, O_CREAT|O_EXCL, persisted idem, list_refs skip
# ---------------------------------------------------------------------------


def test_git_plain_front_matter_is_private_not_downgraded_by_scope_public(tmp_path: Path) -> None:
    doc = tmp_path / "specs" / "EPIC_1" / "card.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("---\nscope_id: public\nis_private: true\n---\n\nsecret\n", encoding="utf-8")
    store = cns_storage_git.GitPlainStore(tmp_path)
    ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key="specs/EPIC_1/card.md")
    res = store.read(ref, viewer=cns_storage.ViewerContext.public_only())
    assert isinstance(res, cns_storage.Locked)
    assert res.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE


def test_git_plain_append_record_persists_idempotency_across_instances(tmp_path: Path) -> None:
    ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key="logs/events.jsonl")
    store1 = cns_storage_git.GitPlainStore(tmp_path)
    r1 = store1.append_record(
        ref,
        {"msg": "once"},
        idempotency_key="idem-1",
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    assert r1.deduplicated is False

    # Fresh store instance simulating process restart.
    store2 = cns_storage_git.GitPlainStore(tmp_path)
    r2 = store2.append_record(
        ref,
        {"msg": "once"},
        idempotency_key="idem-1",
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    assert r2.deduplicated is True
    lines = (tmp_path / "logs" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1


def test_git_plain_list_refs_skips_oversized_file(tmp_path: Path) -> None:
    store = cns_storage_git.GitPlainStore(tmp_path)
    small = tmp_path / "docs" / "small.md"
    big = tmp_path / "docs" / "huge.bin"
    small.parent.mkdir(parents=True)
    small.write_text("ok\n", encoding="utf-8")
    with open(big, "wb") as fh:
        fh.seek(store.capabilities().max_artifact_bytes + 10)
        fh.write(b"\x00")
    entries = store.list_refs("docs", viewer=cns_storage.ViewerContext.local_cli(), recursive=True)
    keys = [e.ref.logical_key for e in entries]
    assert "docs/small.md" in keys
    assert "docs/huge.bin" not in keys


def test_git_plain_create_if_absent_rejects_existing(tmp_path: Path) -> None:
    store = cns_storage_git.GitPlainStore(tmp_path)
    ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key="docs/new.md")
    store.write_cas(
        ref,
        "first",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    with pytest.raises(cns_storage.VersionConflictError):
        store.write_cas(
            ref,
            "second",
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=cns_storage.SCOPE_PUBLIC,
        )


# ---------------------------------------------------------------------------
# 3. cns_storage_companion_git.py: divergent ancestor, ZERO_OID, negative memory
# ---------------------------------------------------------------------------


def test_companion_git_divergent_commit_stamp_no_overwrite_and_negative_memory(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    companion = tmp_path / "companion"
    _init_git_repo(primary)
    base_sha = _init_git_repo(companion)

    _git(companion, "checkout", "-q", "-b", "side")
    (companion / "side.txt").write_text("side\n", encoding="utf-8")
    _git(companion, "add", "side.txt")
    _git(companion, "commit", "-q", "-m", "side")
    side_sha = _git(companion, "rev-parse", "HEAD")

    _git(companion, "checkout", "-q", "main" if _git(companion, "branch", "--list", "main") else "master")
    (companion / "main.txt").write_text("main\n", encoding="utf-8")
    _git(companion, "add", "main.txt")
    _git(companion, "commit", "-q", "-m", "main")
    head_sha = _git(companion, "rev-parse", "HEAD")

    cs = cns_storage_companion_git.CompanionGitChangeSetProvider(
        companion, mount_id="cg", primary_repo_root=primary
    )
    assert cs.resolve_base_revision(side_sha, head_sha) == base_sha
    assert cs.is_ancestor(side_sha, head_sha) is False
    assert cs.is_ancestor(base_sha, head_sha) is True

    # resolve_source_id must reject divergent non-ancestor side_sha as "unknown"
    (companion / "specs" / "EPIC_D" / "_cns" / "work").mkdir(parents=True)
    (companion / "specs" / "EPIC_D" / "_cns" / "work" / "D1.md").write_text("---\nid: D1\n---\n", encoding="utf-8")
    _git(companion, "add", ".")
    _git(companion, "commit", "-q", "-m", "add D1")
    reg = cns_storage.StoreRegistry(repo_root=primary)
    reg.register_mount(
        "cg",
        cns_storage_companion_git.CompanionGitStore(companion, mount_id="cg", primary_repo_root=primary),
        root_path=companion,
        default_scope="mount:cg",
    )
    r_div = cns_source_resolve.resolve_source_id(
        primary,
        f"cg@{side_sha}:card/EPIC_D/D1",
        mount_id="cg",
        registry=reg,
        viewer=cns_storage.ViewerContext.create("v", visible=frozenset({"public", "mount:cg"})),
    )
    assert r_div["verdict"] == "unknown"

    snaps = cns_storage_companion_git.CompanionGitSnapshotProvider(
        companion, mount_id="cg", primary_repo_root=primary
    )
    s1 = snaps.stamp_pre_claim("EPIC_1:C1", claim_epoch=1, target_rev=base_sha)
    with pytest.raises(cns_storage.VersionConflictError):
        snaps.stamp_pre_claim("EPIC_1:C1", claim_epoch=1, target_rev=head_sha)

    res = snaps.restore_snapshot(
        s1,
        allow_primary_reset=True,
        preserve_negative_memory=True,
        negative_memory_entry={"reason": "failed test"},
    )
    assert res["ok"] is True
    assert res["negative_memory_ref"] is not None
    nm_files = list((companion / ".cns-local" / "negative-memory").rglob("*.json"))
    assert len(nm_files) == 1
    assert json.loads(nm_files[0].read_text(encoding="utf-8"))["summary"]["reason"] == "failed test"


# ---------------------------------------------------------------------------
# 4. cns_storage_sqlite.py: idem partitioning, gaps, lease safety, snapshot floor, write_cas, yaml
# ---------------------------------------------------------------------------


def test_sqlite_append_log_scope_partition_gaps_and_read_parity(tmp_path: Path) -> None:
    store = cns_storage_sqlite.SqliteLocalStore(mount_id="sq", db_dir=tmp_path / "db", default_scope="public")
    ref = cns_storage.ObjRef(backend="sqlite_local", mount="sq", logical_key="logs/audit.jsonl")

    r_pub = store.append_record(ref, {"v": 1}, idempotency_key="shared-k", scope_id="public")
    r_priv = store.append_record(ref, {"v": 2}, idempotency_key="shared-k", scope_id="local_private")
    assert r_pub.deduplicated is False
    assert r_priv.deduplicated is False
    assert r_priv.seq != r_pub.seq

    with pytest.raises(cns_storage.StorageError):
        store.append_record(ref, {"v": 3}, idempotency_key="   ", scope_id="public")

    with pytest.raises(cns_storage.StorageError):
        store.append_record(
            ref,
            "x" * (store.capabilities().max_artifact_bytes + 1),
            scope_id="public",
        )

    # read_append_log(include_locked=True) surfaces locked gap sentinel without body
    rows = store.read_append_log(ref, viewer=cns_storage.ViewerContext.public_only(), include_locked=True)
    assert len(rows) == 2
    assert rows[0]["locked"] is False
    assert rows[1]["locked"] is True
    assert rows[1]["entry_text"] is None

    # read() parity for append-log-only refs
    r_read = store.read(ref, viewer=cns_storage.ViewerContext.public_only())
    assert isinstance(r_read, cns_storage.Readable)
    assert r_read.meta.extra.get("has_locked_gaps") is True
    assert '{"v":1}' in r_read.as_text()
    assert '{"v":2}' not in r_read.as_text()


def test_sqlite_write_cas_rejects_invalid_type_and_board_scope_partition(tmp_path: Path) -> None:
    store = cns_storage_sqlite.SqliteLocalStore(mount_id="sq", db_dir=tmp_path / "db")
    ref = cns_storage.ObjRef(backend="sqlite_local", mount="sq", logical_key="docs/t.md")
    with pytest.raises(TypeError):
        store.write_cas(
            ref,
            {"not": "bytes"},  # type: ignore[arg-type]
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id="public",
        )

    # Same event_id/msg_id across different scopes fails closed (ScopeViolationError)
    # matching existing test_storage_sqlite_local.py contract; mount-partitioned.
    e1 = store.append_board_event("evt-1", {"a": 1}, scope_id="local_private")
    assert e1["deduplicated"] is False
    with pytest.raises(cns_storage.ScopeViolationError):
        store.append_board_event("evt-1", {"a": 2}, scope_id="public")
    m1 = store.append_board_message("msg-1", {"b": 1}, scope_id="local_private")
    assert m1["deduplicated"] is False
    with pytest.raises(cns_storage.ScopeViolationError):
        store.append_board_message("msg-1", {"b": 2}, scope_id="public")


def test_sqlite_lease_no_hijack_and_revoked_release_rejected(tmp_path: Path) -> None:
    store = cns_storage_sqlite.SqliteLocalStore(mount_id="sq", db_dir=tmp_path / "db")
    leases = store.lease_provider()
    res_ref = cns_storage.ObjRef(backend="sqlite_local", mount="sq", logical_key="specs/E/C1.md")

    l1 = leases.acquire(res_ref, holder="w1", ttl_s=60)
    with pytest.raises(cns_storage_leases.LeaseConflictError):
        leases.acquire(res_ref, holder="w2", ttl_s=60, expected_token=l1.fencing_token)

    rev = leases.revoke(res_ref, actor="human", actor_kind="human", reason="abort")
    with pytest.raises(cns_storage_leases.LeaseConflictError, match="revoked"):
        leases.release(res_ref, holder=rev.holder, fencing_token=rev.fencing_token)


def test_sqlite_snapshot_restore_preserves_stricter_scope_and_checks_sha(tmp_path: Path) -> None:
    store = cns_storage_sqlite.SqliteLocalStore(mount_id="sq", db_dir=tmp_path / "db", default_scope="public")
    snaps = store.snapshot_provider()
    ref = cns_storage.ObjRef(backend="sqlite_local", mount="sq", logical_key="specs/E/C1.md")

    store.write_cas(ref, "v1", expected_version=cns_storage.CREATE_IF_ABSENT, scope_id="public")
    snap = snaps.stamp_pre_claim(
        "E:C1",
        claim_epoch=1,
        state_payload={"logical_key": "specs/E/C1.md", "scope_id": "public", "content": "v1"},
    )

    # Elevate artifact scope to local_private after snapshot.
    store.write_cas(ref, "v2-secret", expected_version=cns_storage.UNCONDITIONAL, scope_id="local_private")

    # Tampered caller content_sha256 rejected.
    bad_snap = cns_storage_leases.SnapshotRecord(
        snapshot_id=snap.snapshot_id,
        card_uid=snap.card_uid,
        claim_epoch=snap.claim_epoch,
        revision_token=snap.revision_token,
        content_sha256="sha256:" + "0" * 64,
    )
    bad_res = snaps.restore_snapshot(bad_snap)
    assert bad_res["decision"] == "deny_corrupt_snapshot"

    # Valid restore preserves stricter local_private scope floor.
    ok_res = snaps.restore_snapshot(snap)
    assert ok_res["ok"] is True
    assert isinstance(store.read(ref, viewer=cns_storage.ViewerContext.public_only()), cns_storage.Locked)


def test_sqlite_load_base_policy_supports_yaml(tmp_path: Path) -> None:
    store = cns_storage_sqlite.SqliteLocalStore(mount_id="sq", db_dir=tmp_path / "db")
    ref = cns_storage.ObjRef(backend="sqlite_local", mount="sq", logical_key="cns/cns_repo_config.yaml")
    wr = store.write_cas(
        ref,
        "repo_id: demo-sq\nprivacy:\n  repo_posture: private_team\n",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id="repo_private",
    )
    del wr
    cs = store.changeset_provider()
    pol, src = cs.load_base_policy(cs.resolve_base_revision("HEAD"))
    assert pol is not None and pol["repo_id"] == "demo-sq"
    assert src is not None and src.endswith(".yaml")


# ---------------------------------------------------------------------------
# 5. cns_storage_leases.py: mount_id inference & fail-closed locked errors
# ---------------------------------------------------------------------------


def test_store_backed_providers_infer_mount_and_fail_closed(tmp_path: Path) -> None:
    store = cns_storage_sqlite.SqliteLocalStore(mount_id="custom_m", db_dir=tmp_path / "db")
    snaps_priv = cns_storage_leases.StoreBackedSnapshotProvider(store, viewer=cns_storage.ViewerContext.local_cli())
    snap = snaps_priv.stamp_pre_claim("E:1", claim_epoch=1, state_payload={"x": 1})
    assert snap.mount == "custom_m"

    snaps_pub = cns_storage_leases.StoreBackedSnapshotProvider(store, viewer=cns_storage.ViewerContext.public_only())
    with pytest.raises(cns_storage.ArtifactLockedError):
        snaps_pub.resolve_snapshot("E:1", claim_epoch=1)

    rest_res = snaps_pub.restore_snapshot(snap)
    assert rest_res["decision"] == "deny_locked_snapshot"

    cs_priv = cns_storage_leases.StoreBackedChangeSetProvider(store, viewer=cns_storage.ViewerContext.local_cli())
    cs_priv.record_revision("rev-1", changed_refs=[])
    cs_pub = cns_storage_leases.StoreBackedChangeSetProvider(store, viewer=cns_storage.ViewerContext.public_only())
    with pytest.raises(cns_storage.ArtifactLockedError):
        cs_pub._load_ledger()


# ---------------------------------------------------------------------------
# 6. cns_storage_governance.py + cns_extensions.py
# ---------------------------------------------------------------------------


def test_core_validate_provider_preserves_incomplete_and_error() -> None:
    cvp = cns_storage_governance.CoreValidateProvider()
    assert cvp.validate({}, {"verdict": "INCOMPLETE"})["verdict"] == "INCOMPLETE"
    assert cvp.validate({}, {"verdict": "ERROR"})["verdict"] == "ERROR"


def test_boundary_closure_matches_cns_uris_and_nested_globs() -> None:
    res_uri = cns_storage_governance.compute_boundary_closure(
        {"public"},
        touched_paths=["framework/secret.py"],
        active_locked_cards=[
            {"status": "in_progress", "scope_id": "local_private", "owns_refs": ["cns://sqlite_local/m1/framework/secret.py"]}
        ],
    )
    assert res_uri.crossed is True

    res_glob = cns_storage_governance.compute_boundary_closure(
        {"public"},
        touched_paths=["framework/f*.py"],
        active_locked_cards=[
            {"status": "in_progress", "scope_id": "local_private", "owns_paths": ["framework/foo/*.py"]}
        ],
    )
    assert res_glob.crossed is True


def test_governance_skips_entry_points_when_disabled(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls = 0

    def _counted_ep(*a: Any, **kw: Any) -> Any:
        nonlocal calls
        calls += 1
        return ()

    monkeypatch.setattr(importlib.metadata, "entry_points", _counted_ep)
    cns_extensions.clear_registered_extensions()
    cns_storage_governance.compose_validate_providers(
        {"verdict": "PASS"},
        context={},
        repo_root=tmp_path,
    )
    cns_storage_governance.compose_privacy_gate_providers(
        core_decision={"allow": True, "scope_id": "public", "redacted": False, "findings": [], "reasons": [], "payload": {}},
        repo_root=tmp_path,
    )
    assert calls == 0


def test_extensions_caches_py39_entry_points_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def _py39_ep() -> dict[str, list[Any]]:
        nonlocal calls
        calls += 1
        return {"swarmcns.plugins": [], "cns_extensions": []}

    monkeypatch.setattr(importlib.metadata, "entry_points", _py39_ep)
    assert cns_extensions._query_dual_entry_points() == ()
    assert calls == 1


# ---------------------------------------------------------------------------
# 7. cns_recall_shards.py + cns_recall.py + cns_source_resolve.py
# ---------------------------------------------------------------------------


def test_recall_shards_mount_infer_and_gzip_cap(tmp_path: Path) -> None:
    store = cns_storage_sqlite.SqliteLocalStore(mount_id="my_vault", db_dir=tmp_path / "db")
    opaque = cns_recall_shards.StoreBackedOpaqueShardStore(store)
    assert opaque._mount == "my_vault"

    oversized_json = b"{" + b" " * (cns_recall_shards.MAX_BUNDLE_UNCOMPRESSED_BYTES + 1024) + b"}"
    bomb = cns_recall_shards.GZIP_BUNDLE_MAGIC + gzip.compress(oversized_json, mtime=0)
    with pytest.raises(cns_recall_shards.ShardCodecError, match="safety cap"):
        cns_recall_shards.deserialize_shard_gzip_bundle(bomb, scope_id="public")


def test_recall_resolve_viewer_context_allows_solo_cli_isolated_scope() -> None:
    eff = cns_recall.resolve_viewer_context(exclude_private=False, requested_scopes="mount:vault")
    assert eff.can_see("mount:vault") is True
    eff_restricted = cns_recall.resolve_viewer_context(
        viewer=cns_storage.ViewerContext.public_only(),
        requested_scopes="mount:vault",
    )
    assert eff_restricted.can_see("mount:vault") is False


def test_source_resolve_exact_epic_filter_and_solo_mount_scope(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    companion = tmp_path / "companion"
    _init_git_repo(primary)
    _init_git_repo(companion)

    (companion / "specs" / "EPIC_010" / "_cns" / "work").mkdir(parents=True)
    (companion / "specs" / "EPIC_010" / "_cns" / "work" / "C1.md").write_text(
        "---\nid: C1\nstatus: todo\n---\n\n# C1\n", encoding="utf-8"
    )
    _git(companion, "add", ".")
    _git(companion, "commit", "-q", "-m", "add epic 010")
    c_sha = _git(companion, "rev-parse", "HEAD")

    cfg_dir = primary / "cns"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "cns_repo_config.yaml").write_text(
        "storage:\n  mounts:\n    vault:\n      backend: companion_git\n"
        f"      path: {companion}\n      default_scope: mount:vault\n",
        encoding="utf-8",
    )

    # Exact epic_filter EPIC_01 must NOT match EPIC_010.
    r_wrong = cns_source_resolve.resolve_source_id(
        primary,
        f"vault@{c_sha}:card/EPIC_01/C1",
        mount_id="vault",
        scopes=["mount:vault"],
    )
    assert r_wrong["verdict"] == "unknown"

    # Solo CLI passing --scopes mount:vault resolves EPIC_010 cleanly.
    r_ok = cns_source_resolve.resolve_source_id(
        primary,
        f"vault@{c_sha}:card/EPIC_010/C1",
        mount_id="vault",
        scopes=["mount:vault"],
    )
    assert r_ok["verdict"] == "current"
