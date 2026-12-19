"""Integration and unit tests for companion_git adapter, single-mount epics, and 2-phase claim_intent (S2-02)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git as cg  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_leases as sl  # noqa: E402
import cns_worktree  # noqa: E402
import epic  # noqa: E402


def _init_git_repo(repo_dir: Path, *, initial_file: str = "README.md", content: str = "hello\n") -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo_dir), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "tester@example.com"], check=True)
    (repo_dir / initial_file).write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", initial_file], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", "init"], check=True)
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _create_epic_fixture(repo_root: Path, epic_id: str = "EPIC_001_TST", card_id: str = "T1-01") -> tuple[epic.Epic, Path]:
    ep_dir = repo_root / "specs" / epic_id
    meta = ep_dir / "_cns"
    work = meta / "work"
    gen = meta / "generated"
    for d in (work, gen):
        d.mkdir(parents=True, exist_ok=True)
    (meta / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: Test Epic\nstatus: active\n---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    (meta / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (meta / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (meta / "STATE.md").write_text("# State\n", encoding="utf-8")
    card_path = work / f"{card_id}.md"
    card_path.write_text(
        f"""---
id: {card_id}
title: "Test card"
stage: T1
lane: null
gate: G1
status: todo
owner: null
depends_on: []
decisions: []
spec: []
evidence: []
created: "2026-12-18"
updated: "2026-12-18"
---

# {card_id} — Test card

## Scope

Test scope.

## Acceptance

Test acceptance.

## Key facts

none

## History

- 2026-12-18 12:00 ET — created (todo).

## Remaining

none
""",
        encoding="utf-8",
    )
    return epic.Epic(ep_dir), card_path


class _FakeFencedLeaseProvider:
    """In-memory TTL+CAS LeaseProvider recording exact phase ordering for 2-phase claim_intent tests."""

    def __init__(self, *, supports_worktrees: bool = True, backend_id: str = "companion_git") -> None:
        self.backend_id = backend_id
        self._supports_worktrees = supports_worktrees
        self._next_token = 1
        self.events: list[tuple[str, Any]] = []
        self.active_leases: dict[str, sl.LeaseRecord] = {}
        self.released_tokens: list[tuple[str, int]] = []

    def capabilities(self) -> sl.LeaseCapabilities:
        return sl.LeaseCapabilities(
            supports_fencing_tokens=True,
            supports_ttl=True,
            supports_remote_cas=True,
            authoritative_clock="local_monotonic",
            lock_granularity="row",
            lock_kind="ttl_lease",
        )

    def workspace_capabilities(self) -> sl.WorkspaceCapabilities:
        return sl.default_workspace_capabilities(self._supports_worktrees)

    def acquire_mutex(self, mount_id: str, scope: sl.MutexScope, *, key: str, shared: bool = False):
        raise cns_storage.UnsupportedCapabilityError("not used in fake")

    def acquire(
        self,
        resource: cns_storage.ObjRef,
        *,
        holder: str,
        ttl_s: int = sl.DEFAULT_LEASE_TTL_S,
        expected_epoch: int | None = None,
        expected_token: int | None = None,
    ) -> sl.LeaseRecord:
        del expected_token
        tok = self._next_token
        self._next_token += 1
        rec = sl.LeaseRecord(
            resource=resource,
            holder=holder,
            fencing_token=tok,
            status="active",
            claim_epoch=expected_epoch,
            ttl_s=ttl_s,
            acquired_at_epoch=1000.0,
            renewed_at_epoch=1000.0,
            expires_at_epoch=1000.0 + ttl_s,
            lease_id=f"lease-{tok}",
            lock_kind="ttl_lease",
        )
        self.active_leases[resource.uri] = rec
        self.events.append(("acquire", (resource.uri, holder, tok, expected_epoch)))
        return rec

    def renew(self, resource: cns_storage.ObjRef, *, holder: str, fencing_token: int, ttl_s: int = sl.DEFAULT_LEASE_TTL_S) -> sl.LeaseRecord:
        raise NotImplementedError

    def release(self, resource: cns_storage.ObjRef, *, holder: str, fencing_token: int) -> sl.LeaseRecord:
        cur = self.active_leases.pop(resource.uri, None)
        self.released_tokens.append((resource.uri, fencing_token))
        self.events.append(("release", (resource.uri, holder, fencing_token)))
        if cur is None:
            raise sl.LeaseError("not active")
        return sl.LeaseRecord(
            resource=resource,
            holder=holder,
            fencing_token=fencing_token,
            status="released",
            ttl_s=cur.ttl_s,
            acquired_at_epoch=cur.acquired_at_epoch,
            renewed_at_epoch=cur.renewed_at_epoch,
            expires_at_epoch=cur.expires_at_epoch,
            lease_id=cur.lease_id,
            lock_kind="ttl_lease",
        )

    def inspect(self, resource: cns_storage.ObjRef) -> sl.LeaseRecord | None:
        return self.active_leases.get(resource.uri)

    def revoke(self, resource: cns_storage.ObjRef, *, actor: str, actor_kind: str, reason: str) -> sl.LeaseRecord:
        raise NotImplementedError

    def fence_check(self, resource: cns_storage.ObjRef, *, holder: str, fencing_token: int, claim_epoch: int | None = None) -> sl.FenceVerdict:
        cur = self.active_leases.get(resource.uri)
        if cur and cur.holder == holder and cur.fencing_token == fencing_token:
            return sl.FenceVerdict(allowed=True, code="ok", resource=resource, holder=holder, fencing_token=fencing_token)
        return sl.FenceVerdict(allowed=False, code="deny", resource=resource, holder=holder, fencing_token=fencing_token)


# ---------------------------------------------------------------------------
# 1. CompanionGitStore Protocol, CRUD, Scopes & Pure-Stdlib Guarantee
# ---------------------------------------------------------------------------


def test_companion_git_store_protocol_and_crud(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    companion = tmp_path / "companion"
    _init_git_repo(primary, content="primary\n")
    _init_git_repo(companion, content="companion\n")

    store = cg.CompanionGitStore(companion, mount_id="alpha", primary_repo_root=primary)
    assert isinstance(store, cns_storage.ArtifactStoreProvider)
    caps = store.capabilities()
    assert caps.backend_id == "companion_git"
    assert caps.posix_path_backed is True
    assert caps.supports_worktrees is True
    assert caps.supports_git_history is True
    assert caps.allow_plaintext_disk_index is True
    assert store.workspace_capabilities().supports_worktrees is True

    viewer_all = cns_storage.ViewerContext.local_cli()
    viewer_pub = cns_storage.ViewerContext.public_only()

    ref = cns_storage.ObjRef(backend="companion_git", mount="alpha", logical_key="specs/EPIC_001/_cns/work/A1.md")
    wr = store.write_cas(
        ref,
        "---\nid: A1\n---\n# Card A1\n",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id="repo_private",
    )
    assert wr.ref.uri == "cns://companion_git/alpha/specs/EPIC_001/_cns/work/A1.md"
    assert wr.created is True

    # CAS mismatch fails closed.
    with pytest.raises(cns_storage.VersionConflictError):
        store.write_cas(ref, "bad", expected_version="wrong", scope_id="repo_private")

    # Viewer scope enforcement returns Locked rather than "".
    locked = store.read(ref, viewer=viewer_pub)
    assert isinstance(locked, cns_storage.Locked)
    assert locked.ref.backend == "companion_git"
    assert store.list_refs("specs", viewer=viewer_pub) == []

    readable = store.read(ref, viewer=viewer_all)
    assert isinstance(readable, cns_storage.Readable)
    assert readable.ref.backend == "companion_git"
    assert "Card A1" in readable.as_text()

    meta = store.stat(ref, viewer=viewer_all)
    assert isinstance(meta, cns_storage.ArtifactMeta)
    assert meta.ref.backend == "companion_git"

    entries = store.list_refs("specs", viewer=viewer_all)
    assert [e.ref.uri for e in entries] == [ref.uri]

    # Append with idempotency.
    log_ref = cns_storage.ObjRef(backend="companion_git", mount="alpha", logical_key=".cns-board/events.jsonl")
    a1 = store.append_record(log_ref, {"event": "hi"}, idempotency_key="k1", scope_id="local_private")
    a2 = store.append_record(log_ref, {"event": "hi"}, idempotency_key="k1", scope_id="local_private")
    assert a1.ref.backend == "companion_git"
    assert a2.deduplicated is True

    # Blob read/write.
    bref = cns_storage.ObjRef(backend="companion_git", mount="alpha", logical_key="blobs/data.bin")
    store.write_blob(bref, b"\x00\x01\x02", expected_version=cns_storage.CREATE_IF_ABSENT, scope_id="public")
    bread = store.read_blob(bref, viewer=viewer_pub)
    assert isinstance(bread, cns_storage.Readable)
    assert bread.as_bytes() == b"\x00\x01\x02"

    # Transition bucket -> trash -> human-gated purge.
    trash_ref = cns_storage.ObjRef(backend="companion_git", mount="alpha", logical_key="specs/EPIC_001/_cns/trash/A1.md")
    tr = store.transition_bucket(
        ref,
        trash_ref,
        "---\nid: A1\ntrashed: true\n---\n",
        expected_src_version=wr.version_token,
        scope_id="repo_private",
    )
    assert tr.ref.uri == trash_ref.uri
    assert store.stat(ref, viewer=viewer_all) is None
    with pytest.raises(cns_storage.ScopeViolationError):
        store.purge_trashed_only(trash_ref, actor="bot", reason="nope", gate_verdict="deny")
    store.purge_trashed_only(
        trash_ref,
        actor="owner",
        reason="cleanup",
        gate_verdict=cns_storage.PURGE_ALLOWED_GATE_VERDICT,
    )
    assert store.stat(trash_ref, viewer=viewer_all) is None

    # Wrong backend/mount ref rejected.
    wrong_ref = cns_storage.ObjRef(backend="git_plain", mount="alpha", logical_key="README.md")
    with pytest.raises(cns_storage.MountNotFoundError):
        store.read(wrong_ref, viewer=viewer_all)


def test_companion_git_overlap_and_symlink_rejections(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    _init_git_repo(primary)
    inside = primary / "nested_repo"
    _init_git_repo(inside)
    parent = tmp_path / "outer"
    _init_git_repo(parent)
    inner_primary = parent / "inner_primary"
    _init_git_repo(inner_primary)

    # Exact same repo rejected.
    with pytest.raises(cns_storage.PathEscapeError):
        cg.CompanionGitStore(primary, mount_id="same", primary_repo_root=primary)

    # Nested inside primary rejected.
    with pytest.raises(cns_storage.PathEscapeError):
        cg.CompanionGitStore(inside, mount_id="inside", primary_repo_root=primary)

    # Primary nested inside companion rejected.
    with pytest.raises(cns_storage.PathEscapeError):
        cg.CompanionGitStore(parent, mount_id="parent", primary_repo_root=inner_primary)

    # Linked worktree sharing --git-common-dir with primary rejected.
    wt_dir = tmp_path / "primary_wt"
    subprocess.run(
        ["git", "-C", str(primary), "worktree", "add", "-q", "-b", "wt-branch", str(wt_dir)],
        check=True,
    )
    with pytest.raises(cns_storage.PathEscapeError):
        cg.CompanionGitStore(wt_dir, mount_id="linked", primary_repo_root=primary)

    # Symlink mount root rejected.
    real_comp = tmp_path / "real_comp"
    _init_git_repo(real_comp)
    sym_comp = tmp_path / "sym_comp"
    sym_comp.symlink_to(real_comp)
    with pytest.raises(cns_storage.PathEscapeError):
        cg.CompanionGitStore(sym_comp, mount_id="sym", primary_repo_root=primary)

    # Intermediate symlink inside primary_repo_root pointing to an external real repo rejected.
    ext_container = tmp_path / "ext_container"
    ext_nested_comp = ext_container / "comp_real"
    _init_git_repo(ext_nested_comp)
    (primary / "mounts_sym").symlink_to(ext_container)
    with pytest.raises(cns_storage.PathEscapeError):
        cg.CompanionGitStore(primary / "mounts_sym" / "comp_real", mount_id="isym", primary_repo_root=primary)

    # External intermediate symlink rejected as well.
    ext_sym_parent = tmp_path / "ext_sym_parent"
    ext_sym_parent.symlink_to(ext_container)
    with pytest.raises(cns_storage.PathEscapeError):
        cg.CompanionGitStore(ext_sym_parent / "comp_real", mount_id="esym", primary_repo_root=primary)

    # Non-git directory rejected.
    non_git = tmp_path / "not_a_repo"
    non_git.mkdir()
    with pytest.raises(cns_storage.StorageError):
        cg.CompanionGitStore(non_git, mount_id="nogit", primary_repo_root=primary)

    # Symlink escaping inside mount root rejected on read/write.
    secret = tmp_path / "outside_secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")
    escape_link = real_comp / "escape.md"
    escape_link.symlink_to(secret)
    store = cg.CompanionGitStore(real_comp, mount_id="safe", primary_repo_root=primary)
    esc_ref = cns_storage.ObjRef(backend="companion_git", mount="safe", logical_key="escape.md")
    with pytest.raises(cns_storage.PathEscapeError):
        store.read(esc_ref, viewer=cns_storage.ViewerContext.local_cli())
    with pytest.raises(cns_storage.PathEscapeError):
        store.write_cas(esc_ref, "overwrite", expected_version=cns_storage.UNCONDITIONAL, scope_id="repo_private")

    # Symlinked directory skipped in list_refs.
    ext_dir = tmp_path / "ext_dir"
    ext_dir.mkdir()
    (ext_dir / "leak.md").write_text("leak", encoding="utf-8")
    (real_comp / "dir_link").symlink_to(ext_dir)
    listed = store.list_refs("", viewer=cns_storage.ViewerContext.local_cli())
    assert all("leak.md" not in e.ref.logical_key and "escape.md" not in e.ref.logical_key for e in listed)


# ---------------------------------------------------------------------------
# 2. Stripped-Env Git Isolation (Zero Ref / Dirty-State Bleed)
# ---------------------------------------------------------------------------


def test_stripped_git_env_prevents_primary_bleed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    primary = tmp_path / "primary"
    companion = tmp_path / "companion"
    primary_sha = _init_git_repo(primary, initial_file="primary.txt", content="primary-v1\n")
    companion_sha = _init_git_repo(companion, initial_file="comp.txt", content="comp-v1\n")
    assert primary_sha != companion_sha

    # Dirty & stage changes and create a custom ref in primary.
    (primary / "dirty_primary.txt").write_text("STAGED DIRTY\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(primary), "add", "dirty_primary.txt"], check=True)
    subprocess.run(["git", "-C", str(primary), "update-ref", "refs/cns/primary-only", primary_sha], check=True)

    # Poison process environment with all 6 bleed vectors pointing at primary!
    monkeypatch.setenv("GIT_DIR", str(primary / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(primary))
    monkeypatch.setenv("GIT_INDEX_FILE", str(primary / ".git" / "index"))
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(primary / ".git" / "objects"))
    monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", str(primary / ".git" / "objects"))
    monkeypatch.setenv("GIT_COMMON_DIR", str(primary / ".git"))

    store = cg.CompanionGitStore(companion, mount_id="ext", primary_repo_root=primary)
    assert store.git_common_dir == Path(os.path.realpath(str(companion / ".git")))
    assert store.git_common_dir != Path(os.path.realpath(str(primary / ".git")))

    head_proc = store.run_git(["rev-parse", "HEAD"])
    assert head_proc.returncode == 0
    assert head_proc.stdout.strip() == companion_sha

    status_proc = store.run_git(["status", "--porcelain"])
    assert status_proc.returncode == 0
    assert "dirty_primary.txt" not in status_proc.stdout

    ref_proc = store.run_git(["show-ref", "refs/cns/primary-only"])
    assert ref_proc.returncode != 0

    # CompanionGitSnapshotProvider writes refs/cns/pre-claim/* strictly inside companion.
    snap_prov = cg.CompanionGitSnapshotProvider(companion, mount_id="ext", primary_repo_root=primary)
    assert isinstance(snap_prov, sl.SnapshotProvider)
    snap = snap_prov.stamp_pre_claim("EPIC_001:C1", claim_epoch=1)
    assert snap.revision_token == companion_sha
    assert snap.ref_name == "refs/cns/pre-claim/EPIC_001/C1/epoch_1"
    assert snap.backend == "companion_git"
    assert snap.mount == "ext"

    # Primary does NOT see companion's stamped ref!
    primary_chk = subprocess.run(
        ["git", "-C", str(primary), "rev-parse", "--verify", "--quiet", snap.ref_name],
        env=cg.build_sanitized_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert primary_chk.returncode != 0

    # Dual-read legacy refs/eos/pre-claim/* works cleanly too.
    leg_ref = "refs/eos/pre-claim/EPIC_001/C2/epoch_3"
    subprocess.run(
        ["git", "-C", str(companion), "update-ref", leg_ref, companion_sha],
        env=cg.build_sanitized_git_env(),
        check=True,
    )
    leg_snap = snap_prov.resolve_snapshot("EPIC_001:C2")
    assert leg_snap is not None
    assert leg_snap.claim_epoch == 3
    assert leg_snap.ref_name == leg_ref

    # CompanionGitChangeSetProvider operates purely in companion without bleeding.
    cs_prov = cg.CompanionGitChangeSetProvider(companion, mount_id="ext", primary_repo_root=primary)
    assert isinstance(cs_prov, sl.ChangeSetProvider)
    assert cs_prov.is_available() is True
    (companion / "comp2.txt").write_text("line1\nline2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(companion), "add", "comp2.txt"], env=cg.build_sanitized_git_env(), check=True)
    subprocess.run(["git", "-C", str(companion), "commit", "-q", "-m", "add comp2"], env=cg.build_sanitized_git_env(), check=True)
    comp_head = store.run_git(["rev-parse", "HEAD"]).stdout.strip()
    assert cs_prov.is_ancestor(companion_sha, comp_head) is True
    changed = cs_prov.changed_refs(companion_sha, comp_head)
    assert [r.uri for r in changed] == ["cns://companion_git/ext/comp2.txt"]
    assert cs_prov.diff_line_count(companion_sha, comp_head) == 2

    # Cross-mount ObjRefs ignored when computing owned digest.
    digest_other = cs_prov.compute_owned_digest(
        [cns_storage.ObjRef(backend="git_plain", mount="default", logical_key="comp2.txt")],
        revision=comp_head,
    )
    assert digest_other == "sha256:empty"
    digest_same = cs_prov.compute_owned_digest(
        [cns_storage.ObjRef(backend="companion_git", mount="ext", logical_key="comp2.txt")],
        revision=comp_head,
    )
    assert digest_same is not None and digest_same.startswith("sha256:") and digest_same != "sha256:empty"

    # Count-only diffstat after modifying companion file.
    (companion / "comp.txt").write_text("comp-v2\nline2\n", encoding="utf-8")
    ds = snap_prov.diff_since_snapshot(snap)
    assert ds.files_changed == 2
    assert "comp.txt" not in ds.one_line

    # Restore rejects primary checkout reset unless allow_primary_reset=True.
    denied = snap_prov.restore_snapshot(snap)
    assert denied["ok"] is False
    assert denied["decision"] == "deny_primary_checkout_reset"
    restored = snap_prov.restore_snapshot(snap, allow_primary_reset=True)
    assert restored["ok"] is True


# ---------------------------------------------------------------------------
# 3. Config Loading, StoreRegistry Wiring, Single-Mount & Lexicographic Locks
# ---------------------------------------------------------------------------


def test_load_storage_mounts_config_and_store_registry_wiring(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    comp_a = tmp_path / "comp_a"
    comp_b = tmp_path / "comp_b"
    _init_git_repo(primary)
    _init_git_repo(comp_a)
    _init_git_repo(comp_b)

    # Absent storage.mounts returns {} cleanly.
    assert cns_config.load_storage_mounts_config({}) == {}
    assert cns_config.load_storage_mounts_config({"storage": {}}) == {}

    # Mapping form returns lexicographically sorted mounts.
    cfg_map = {
        "storage": {
            "mounts": {
                "zeta": {"backend": "companion_git", "path": str(comp_b)},
                "alpha": {"backend": "companion_git", "path": str(comp_a), "default_scope": "mount:alpha"},
            }
        }
    }
    parsed_map = cns_config.load_storage_mounts_config(cfg_map, repo_root=primary)
    assert list(parsed_map.keys()) == ["alpha", "zeta"]
    assert parsed_map["alpha"]["default_scope"] == "mount:alpha"

    # List form also supported.
    cfg_list = {
        "storage": {
            "mounts": [
                {"id": "beta", "backend": "companion_git", "path": str(comp_b)},
                {"mount_id": "alpha", "backend": "companion_git", "path": str(comp_a)},
            ]
        }
    }
    assert list(cns_config.load_storage_mounts_config(cfg_list).keys()) == ["alpha", "beta"]

    # Rejects overriding reserved mount_id 'default'.
    with pytest.raises(cns_config.SwarmCNSConfigError):
        cns_config.load_storage_mounts_config(
            {"storage": {"mounts": {"default": {"backend": "companion_git", "path": str(comp_a)}}}}
        )

    # Rejects missing path for companion_git.
    with pytest.raises(cns_config.SwarmCNSConfigError):
        cns_config.load_storage_mounts_config(
            {"storage": {"mounts": {"alpha": {"backend": "companion_git"}}}}
        )

    # Rejects invalid ScopeId strings like "bogus_scope" (P1-5).
    with pytest.raises(cns_config.SwarmCNSConfigError):
        cns_config.load_storage_mounts_config(
            {
                "storage": {
                    "mounts": {
                        "alpha": {
                            "backend": "companion_git",
                            "path": str(comp_a),
                            "default_scope": "bogus_scope",
                        }
                    }
                }
            }
        )

    # Preserves sqlite_local config fields (db_dir, in_memory, allow_plaintext_disk_index) (P1-5).
    cfg_sqlite = {
        "storage": {
            "mounts": {
                "sq_mem": {
                    "backend": "sqlite_local",
                    "default_scope": "tenant:acme",
                    "db_dir": ":memory:",
                    "in_memory": True,
                    "allow_plaintext_disk_index": False,
                },
                "sq_disk": {
                    "backend": "sqlite_local",
                    "default_scope": "local_private",
                    "db_dir": ".cns-local/custom-sq",
                    "in_memory": False,
                    "allow_plaintext_disk_index": True,
                },
            }
        }
    }
    parsed_sq = cns_config.load_storage_mounts_config(cfg_sqlite, repo_root=primary)
    assert parsed_sq["sq_mem"]["db_dir"] == ":memory:"
    assert parsed_sq["sq_mem"]["in_memory"] is True
    assert parsed_sq["sq_mem"]["allow_plaintext_disk_index"] is False
    assert parsed_sq["sq_mem"]["default_scope"] == "tenant:acme"
    assert parsed_sq["sq_disk"]["db_dir"] == str(primary.resolve() / ".cns-local/custom-sq")
    assert parsed_sq["sq_disk"]["in_memory"] is False
    assert parsed_sq["sq_disk"]["allow_plaintext_disk_index"] is True

    with pytest.raises(cns_config.SwarmCNSConfigError):
        cns_config.load_storage_mounts_config(
            {"storage": {"mounts": {"sq_bad": {"backend": "sqlite_local", "in_memory": "yes"}}}}
        )
    with pytest.raises(cns_config.SwarmCNSConfigError):
        cns_config.load_storage_mounts_config(
            {
                "storage": {
                    "mounts": {"sq_bad": {"backend": "sqlite_local", "allow_plaintext_disk_index": "no"}}
                }
            }
        )

    # StoreRegistry.for_repo() registers companion_git mounts alongside default git_plain.
    reg = cns_storage.StoreRegistry.for_repo(primary, config=cfg_map)
    assert reg.list_mounts() == ("alpha", "default", "zeta")
    assert isinstance(reg.get_provider("default"), cns_storage_git.GitPlainStore)
    assert isinstance(reg.get_provider("alpha"), cg.CompanionGitStore)
    assert isinstance(reg.get_provider("zeta"), cg.CompanionGitStore)
    assert reg.to_local_path("cns://companion_git/alpha/README.md") == (comp_a.resolve() / "README.md")

    # Fast path when storage.mounts is absent registers only default.
    reg_plain = cns_storage.StoreRegistry.for_repo(primary, config={})
    assert reg_plain.list_mounts() == ("default",)


def test_single_authoritative_mount_per_epic_and_lexicographic_mutexes(tmp_path: Path) -> None:
    # Single mount passes.
    auth = cns_storage.validate_single_authoritative_mount_per_epic(
        "EPIC_010",
        {
            "card:A1": "cns://companion_git/alpha/specs/EPIC_010/_cns/work/A1.md",
            "decisions": "cns://companion_git/alpha/specs/EPIC_010/_cns/DECISIONS.md",
            "state": "cns://companion_git/alpha/specs/EPIC_010/_cns/STATE.md",
        },
        expected_mount="alpha",
        expected_backend="companion_git",
    )
    assert auth == ("companion_git", "alpha")

    # Split across mounts raises ScopeViolationError.
    with pytest.raises(cns_storage.ScopeViolationError, match="Single-Authoritative-Mount-Per-Epic"):
        cns_storage.validate_single_authoritative_mount_per_epic(
            "EPIC_010",
            {
                "card:A1": "cns://companion_git/alpha/specs/EPIC_010/_cns/work/A1.md",
                "decisions": "cns://git_plain/default/specs/EPIC_010/_cns/DECISIONS.md",
            },
        )

    # Multi-mount mutex acquisition enforces canonical lexicographic mount_id order.
    primary = tmp_path / "primary"
    comp_a = tmp_path / "comp_a"
    comp_b = tmp_path / "comp_b"
    _init_git_repo(primary)
    _init_git_repo(comp_a)
    _init_git_repo(comp_b)
    ep_p, _ = _create_epic_fixture(primary, "EPIC_P", "P1-01")
    ep_a, _ = _create_epic_fixture(comp_a, "EPIC_A", "A1-01")
    ep_b, _ = _create_epic_fixture(comp_b, "EPIC_B", "B1-01")

    providers: dict[str, sl.LeaseProvider] = {
        "alpha": cg.CompanionGitLeaseProvider(comp_a, mount_id="alpha", primary_repo_root=primary),
        "default": sl.GitPlainLeaseProvider(primary, mount_id="default"),
        "zeta": cg.CompanionGitLeaseProvider(comp_b, mount_id="zeta", primary_repo_root=primary),
    }
    epic_dirs = {"alpha": str(ep_a.root), "default": str(ep_p.root), "zeta": str(ep_b.root)}

    with sl.acquire_multi_mount_mutexes(
        providers,
        ["alpha", "default", "zeta"],
        "epic",
        key_for_mount=lambda m: epic_dirs[m],
    ) as handles:
        assert [h.mount_id for h in handles] == ["alpha", "default", "zeta"]

    with pytest.raises(sl.LockOrderViolationError):
        with sl.acquire_multi_mount_mutexes(
            providers,
            ["zeta", "alpha"],
            "epic",
            key_for_mount=lambda m: epic_dirs[m],
        ):
            pass

    with pytest.raises(sl.LockOrderViolationError):
        with sl.acquire_multi_mount_mutexes(
            providers,
            ["alpha", "alpha"],
            "epic",
            key_for_mount=lambda m: epic_dirs[m],
        ):
            pass


# ---------------------------------------------------------------------------
# 4. 2-Phase claim_intent & Compensating Rollback in epic.claim_card()
# ---------------------------------------------------------------------------


def test_claim_card_two_phase_claim_intent_success_and_rollbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    ep, card_path = _create_epic_fixture(repo, "EPIC_099_INT", "I1-01")
    pre_text = card_path.read_text(encoding="utf-8")

    # Success path: lease acquired before card write; claim_intent metadata persisted.
    lease_prov = _FakeFencedLeaseProvider(supports_worktrees=True, backend_id="companion_git")
    epic.claim_card(
        ep,
        "I1-01",
        agent="worker-1",
        lease_provider=lease_prov,
        mount_id="alpha",
    )
    assert len(lease_prov.events) == 1
    assert lease_prov.events[0][0] == "acquire"
    assert lease_prov.released_tokens == []
    claimed = epic.parse_card(card_path)
    assert claimed.status == "in_progress"
    assert claimed.opt("claim_intent_backend") == "companion_git"
    assert claimed.opt("claim_intent_mount") == "alpha"
    assert claimed.opt("claim_intent_token") == "1"

    # Reset card to todo for rollback tests.
    card_path.write_text(pre_text, encoding="utf-8")

    # Sibling card on conflicting mount triggers Single-Authoritative-Mount-Per-Epic error and releases lease!
    sib_path = ep.work / "I1-02.md"
    sib_path.write_text(
        pre_text.replace("id: I1-01", "id: I1-02").replace(
            'updated: "2026-12-18"',
            'updated: "2026-12-18"\nauthoritative_mount: beta',
        ),
        encoding="utf-8",
    )
    lease_prov_conflict = _FakeFencedLeaseProvider(supports_worktrees=True, backend_id="companion_git")
    with pytest.raises(cns_storage.ScopeViolationError, match="Single-Authoritative-Mount-Per-Epic"):
        epic.claim_card(
            ep,
            "I1-01",
            agent="worker-2",
            lease_provider=lease_prov_conflict,
            mount_id="alpha",
        )
    assert len(lease_prov_conflict.released_tokens) == 1
    assert epic.parse_card(card_path).status == "todo"
    sib_path.unlink()

    # Worktree unsupported capability fails closed with UnsupportedCapabilityError before mutating card or acquiring lease.
    lease_no_wt = _FakeFencedLeaseProvider(supports_worktrees=False, backend_id="companion_git")
    with pytest.raises(cns_storage.UnsupportedCapabilityError):
        epic.claim_card(
            ep,
            "I1-01",
            agent="worker-3",
            worktree="auto",
            lease_provider=lease_no_wt,
            mount_id="alpha",
        )
    assert lease_no_wt.events == []
    assert epic.parse_card(card_path).status == "todo"

    # Mid-claim worktree spawn failure rolls back card AND releases acquired lease.
    def _boom_spawn(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise cns_worktree.WorktreeError("simulated spawn failure")

    monkeypatch.setattr(cns_worktree, "spawn_worktree", _boom_spawn)
    lease_spawn_fail = _FakeFencedLeaseProvider(supports_worktrees=True, backend_id="companion_git")
    with pytest.raises(epic.CnsError, match="simulated spawn failure"):
        epic.claim_card(
            ep,
            "I1-01",
            agent="worker-4",
            worktree="auto",
            lease_provider=lease_spawn_fail,
            mount_id="alpha",
        )
    assert len(lease_spawn_fail.released_tokens) == 1
    assert lease_spawn_fail.active_leases == {}
    restored_after_spawn = epic.parse_card(card_path)
    assert restored_after_spawn.status == "todo"
    assert restored_after_spawn.opt("claim_intent_token") is None

    # Mid-claim presence failure rolls back card AND releases acquired lease.
    def _boom_presence(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("simulated presence boom")

    monkeypatch.setattr(cns_board, "record_presence", _boom_presence)
    lease_pres_fail = _FakeFencedLeaseProvider(supports_worktrees=True, backend_id="companion_git")
    with pytest.raises(epic.CnsError, match="simulated presence boom"):
        epic.claim_card(
            ep,
            "I1-01",
            agent="worker-5",
            lease_provider=lease_pres_fail,
            mount_id="alpha",
        )
    assert len(lease_pres_fail.released_tokens) == 1
    assert lease_pres_fail.active_leases == {}
    restored_after_pres = epic.parse_card(card_path)
    assert restored_after_pres.status == "todo"
    assert restored_after_pres.opt("claim_intent_token") is None


def test_companion_git_module_cache_keyed_by_common_dir(tmp_path: Path) -> None:
    cg.clear_companion_git_store_cache()
    primary = tmp_path / "primary"
    comp = tmp_path / "comp"
    _init_git_repo(primary)
    _init_git_repo(comp)

    s1 = cg.get_companion_git_store(comp, mount_id="ext", primary_repo_root=primary)
    s2 = cg.get_companion_git_store(comp, mount_id="ext", primary_repo_root=primary)
    assert s1 is s2
    assert s1.common_dir_key == str(Path(os.path.realpath(str(comp / ".git"))))
    s3 = cg.get_companion_git_store(
        comp, mount_id="ext", primary_repo_root=primary, default_scope="mount:ext"
    )
    assert s3 is not s1
    cg.clear_companion_git_store_cache()


def test_p0_3_companion_mount_floor_and_front_matter_precedence(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    comp = tmp_path / "partner_repo"
    _init_git_repo(primary)
    _init_git_repo(comp)

    work = comp / "specs/EPIC_P/_cns/work"
    work.mkdir(parents=True)
    (work / "PUB_FM.md").write_text(
        "---\nid: PUB_FM\nvisibility: public\n---\n# Partner secret marked public\n",
        encoding="utf-8",
    )
    (work / "LOCAL_FM.md").write_text(
        '---\nvisibility: public\nscope_id: "local_private"\n---\n# Stricter local_private\n',
        encoding="utf-8",
    )

    store = cg.CompanionGitStore(
        comp, mount_id="partner", primary_repo_root=primary, default_scope="mount:partner"
    )
    pub_v = cns_storage.ViewerContext.public_only()
    partner_v = cns_storage.ViewerContext.create(
        "partner_agent", visible=frozenset({"public", "mount:partner"})
    )
    ref_pub = cns_storage.ObjRef("companion_git", "partner", "specs/EPIC_P/_cns/work/PUB_FM.md")
    ref_loc = cns_storage.ObjRef("companion_git", "partner", "specs/EPIC_P/_cns/work/LOCAL_FM.md")

    # Isolated mount default_scope cannot be downgraded by visibility: public.
    lk = store.read(ref_pub, viewer=pub_v)
    assert isinstance(lk, cns_storage.Locked) and lk.scope_id == "mount:partner"
    assert store.list_refs("specs", viewer=pub_v) == []
    rd = store.read(ref_pub, viewer=partner_v)
    assert isinstance(rd, cns_storage.Readable) and rd.scope_id == "mount:partner"

    # More restrictive scope_id: local_private stays locked even for partner_agent.
    lk_loc = store.read(ref_loc, viewer=partner_v)
    assert isinstance(lk_loc, cns_storage.Locked) and lk_loc.scope_id == "local_private"


def test_companion_git_changeset_globs_special_filenames_and_three_dot_diff(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    comp = tmp_path / "comp"
    _init_git_repo(primary)
    _init_git_repo(comp)

    def _git(*args: str) -> str:
        proc = subprocess.run(["git", "-C", str(comp), *args], capture_output=True, text=True, check=True)
        return proc.stdout.strip()

    # Commit files with globs target + spaces/()/@/+/[] filenames.
    for rel, content in (
        ("framework/mod.py", "x = 1\n"),
        ("app/(auth)/page.tsx", "export default function Page() { return null; }\n"),
        ("app/[id]/page.tsx", "export default function IdPage() { return 0; }\n"),
        ("pkg/@scope/index.ts", "export const v = 1;\n"),
        ("docs/Notes (2026).md", "hello\n"),
        ("README.md", "top\n"),
        ("other.txt", "unrelated\n"),
    ):
        p = comp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    _git("add", "-A")
    _git("commit", "-q", "-m", "initial")
    base_sha = _git("rev-parse", "HEAD")
    _git("branch", "-M", "base")

    cs_prov = cg.CompanionGitChangeSetProvider(comp, mount_id="comp", primary_repo_root=primary)
    pats = ["framework/*.py", "app/(auth)/page.tsx", "pkg/@scope/*.ts", "docs/Notes (2026).md"]
    d_head_1 = cs_prov.compute_owned_digest(pats, revision="HEAD")
    d_wt_1 = cs_prov.compute_owned_digest(pats, revision=None)
    assert d_head_1 is not None and d_head_1.startswith("sha256:") and d_head_1 != "sha256:empty"
    assert d_head_1 == d_wt_1

    # normalize_owns_refs() returns ScopedRefPattern entries that compute_owned_digest() must honor.
    norm_pats = sl.normalize_owns_refs(["*.md", "app/**"], default_backend="companion_git", default_mount="comp")
    assert any(isinstance(p, sl.ScopedRefPattern) for p in norm_pats)
    d_norm = cs_prov.compute_owned_digest(norm_pats, revision="HEAD")
    d_raw = cs_prov.compute_owned_digest(["*.md", "app/**"], revision="HEAD")
    assert d_norm is not None and d_norm != "sha256:empty" and d_norm == d_raw

    # One-way pattern_matches_ref: concrete repo file app/[id]/page.tsx must NOT match literal app/i/page.tsx.
    assert cs_prov.compute_owned_digest(["app/i/page.tsx"], revision="HEAD") == "sha256:empty"
    # Exact match on app/[id]/page.tsx still hashes it cleanly.
    assert cs_prov.compute_owned_digest(["app/[id]/page.tsx"], revision="HEAD") != "sha256:empty"

    # Unrelated file change leaves owned digest stable; matching special-char file changes digest.
    (comp / "other.txt").write_text("changed\n", encoding="utf-8")
    assert cs_prov.compute_owned_digest(pats, revision=None) == d_head_1
    (comp / "app/(auth)/page.tsx").write_text("export default function Page() { return 1; }\n", encoding="utf-8")
    assert cs_prov.compute_owned_digest(pats, revision=None) != d_head_1
    (comp / "other.txt").write_text("unrelated\n", encoding="utf-8")
    (comp / "app/(auth)/page.tsx").write_text("export default function Page() { return null; }\n", encoding="utf-8")

    # Diverge base and feature branches to verify merge-base + three-dot diff (P2-3).
    _git("checkout", "-q", "-b", "feature")
    (comp / "feat_only.txt").write_text("line1\nline2\n", encoding="utf-8")
    (comp / "app/(auth)/page.tsx").write_text("export default function Page() { return 2; }\n", encoding="utf-8")
    (comp / "app/[id]/page.tsx").write_text("export default function IdPage() { return 2; }\n", encoding="utf-8")
    _git("add", "-A")
    _git("commit", "-q", "-m", "feature commit")

    _git("checkout", "-q", "base")
    (comp / "base_only.txt").write_text("a\nb\nc\nd\ne\n", encoding="utf-8")
    _git("add", "-A")
    _git("commit", "-q", "-m", "base advance")

    # resolve_base_revision returns merge-base SHA, not advanced tip of base.
    assert cs_prov.resolve_base_revision("base", "feature") == base_sha
    # changed_refs returns ScopedRefPattern for special-char paths (never silently drops them) and excludes base_only.txt.
    changed = cs_prov.changed_refs("base", "feature")
    assert [r.logical_key for r in changed] == ["app/(auth)/page.tsx", "app/[id]/page.tsx", "feat_only.txt"]
    by_key = {r.logical_key: r for r in changed}
    assert isinstance(by_key["app/(auth)/page.tsx"], sl.ScopedRefPattern)
    assert isinstance(by_key["app/[id]/page.tsx"], sl.ScopedRefPattern)
    assert isinstance(by_key["feat_only.txt"], cns_storage.ObjRef)
    # read_blob accepts both ObjRef and ScopedRefPattern cleanly.
    assert cs_prov.read_blob("feature", by_key["app/(auth)/page.tsx"]) == b"export default function Page() { return 2; }\n"
    assert cs_prov.read_blob("feature", by_key["app/[id]/page.tsx"]) == b"export default function IdPage() { return 2; }\n"
    assert cs_prov.read_blob("feature", by_key["feat_only.txt"]) == b"line1\nline2\n"
    # Cross-mount ScopedRefPattern is rejected by read_blob.
    wrong_mount = sl.ScopedRefPattern(backend="companion_git", mount="other", pattern="app/(auth)/page.tsx")
    assert cs_prov.read_blob("feature", wrong_mount) is None
    # diff_line_count uses three-dot diff (excludes base_only.txt's 5 lines):
    # 2 added in feat_only.txt + 1 del/1 add in app/(auth)/page.tsx + 1 del/1 add in app/[id]/page.tsx = 6.
    assert cs_prov.diff_line_count("base", "feature") == 6
