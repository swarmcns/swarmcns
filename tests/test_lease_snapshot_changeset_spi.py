"""Contract and regression tests for EPIC_055_SUB S2-01.

Covers:
  - LeaseProvider, SnapshotProvider, ChangeSetProvider protocols & adapters
  - 256-state evaluate_multi_mount_lease_gate() safety invariants
  - Strict lexicographic acquire_multi_mount_mutexes() ordering
  - Mount-scoped owns_refs overlap isolation (cns_ambient + cns_guard)
  - Non-Git WorkspaceCapabilities & fail-closed UnsupportedCapabilityError
  - Non-Git StoreBackedSnapshotProvider (0o600, count-only diffstat, Negative Memory)
  - Non-Git StoreBackedChangeSetProvider (ancestry, owned digest, blast_radius, cns_proof hooks)
  - refs/cns/* immediate write cutover with refs/eos/* dual-read compatibility
  - LockKind dispatch in doctor --fix-stale-locks (never unlinks/steals TTL leases)
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Mapping
import contextlib

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_ambient  # noqa: E402
import cns_board  # noqa: E402
import cns_doctor  # noqa: E402
import cns_guard  # noqa: E402
import cns_orchestrator  # noqa: E402
import cns_proof  # noqa: E402
import cns_remote_leases as rl  # noqa: E402
import cns_rewind  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_leases as csl  # noqa: E402
import cns_worktree  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo_with_bare_remote(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "remote.git"
    bare.mkdir()
    _git(bare, "init", "--bare")

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# test\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "initial")
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "push", "-u", "origin", "main")
    return repo, bare


class _InMemoryStore:
    """Minimal non-POSIX ArtifactStoreProvider for contract testing non-Git silos."""

    def __init__(self, backend_id: str = "mem_silo", mount_id: str = "m1") -> None:
        self._caps = cs.StoreCapabilities(
            backend_id=backend_id,
            posix_path_backed=False,
            supports_cas=True,
            supports_append_log=True,
            supports_blobs=True,
            supports_worktrees=False,
            supports_git_history=False,
            supports_locking=True,
            allow_plaintext_disk_index=False,
        )
        self._mount_id = mount_id
        self.items: dict[str, tuple[str, cs.ScopeId, int | None, int]] = {}
        self._seq = 0

    def capabilities(self) -> cs.StoreCapabilities:
        return self._caps

    def read(self, ref: cs.ObjRef, *, viewer: cs.ViewerContext, max_bytes: int | None = None) -> cs.ReadResult:
        del max_bytes
        rec = self.items.get(ref.logical_key)
        if rec is None:
            raise cs.ArtifactNotFoundError(ref.uri)
        content, scope_id, _mode, seq = rec
        if not viewer.can_see(scope_id):
            return cs.Locked(ref=ref, scope_id=scope_id, reason="locked")
        vtok = f"v{seq}"
        meta = cs.ArtifactMeta(ref=ref, scope_id=scope_id, size_bytes=len(content), version_token=vtok)
        return cs.Readable(ref=ref, content=content, meta=meta, version_token=vtok, content_hash=f"h{seq}", scope_id=scope_id)

    def stat(self, ref: cs.ObjRef, *, viewer: cs.ViewerContext) -> cs.StatResult:
        rec = self.items.get(ref.logical_key)
        if rec is None:
            return None
        content, scope_id, _mode, seq = rec
        if not viewer.can_see(scope_id):
            return cs.Locked(ref=ref, scope_id=scope_id, reason="locked")
        return cs.ArtifactMeta(ref=ref, scope_id=scope_id, size_bytes=len(content), version_token=f"v{seq}")

    def list_refs(self, prefix: cs.ObjRef | str, *, viewer: cs.ViewerContext, recursive: bool = True) -> list[cs.ArtifactEntry]:
        del recursive
        pfx = prefix.logical_key if isinstance(prefix, cs.ObjRef) else str(prefix).strip("/")
        out: list[cs.ArtifactEntry] = []
        for k, (content, scope_id, _mode, seq) in sorted(self.items.items()):
            if pfx and not k.startswith(pfx):
                continue
            if not viewer.can_see(scope_id):
                continue
            ref = cs.ObjRef(backend=self._caps.backend_id, mount=self._mount_id, logical_key=k)
            out.append(cs.ArtifactEntry(ref=ref, scope_id=scope_id, version_token=f"v{seq}", size_bytes=len(content)))
        return out

    def write_cas(
        self,
        ref: cs.ObjRef,
        content: bytes | str,
        *,
        expected_version: cs.ExpectedVersion,
        scope_id: cs.ScopeId,
        mode: int | None = None,
        actor: str = "",
    ) -> cs.WriteResult:
        del actor
        text = content.decode("utf-8") if isinstance(content, (bytes, bytearray)) else str(content)
        existing = self.items.get(ref.logical_key)
        if expected_version == cs.CREATE_IF_ABSENT and existing is not None:
            raise cs.VersionConflictError(ref.uri)
        if isinstance(expected_version, str):
            if existing is None or f"v{existing[3]}" != expected_version:
                raise cs.VersionConflictError(ref.uri)
        self._seq += 1
        self.items[ref.logical_key] = (text, scope_id, mode, self._seq)
        return cs.WriteResult(
            ref=ref,
            version_token=f"v{self._seq}",
            content_hash=f"h{self._seq}",
            scope_id=scope_id,
            size_bytes=len(text),
            created=existing is None,
        )

    def append_record(self, ref: cs.ObjRef, entry: Mapping[str, Any] | str | bytes, *, idempotency_key: str | None = None, scope_id: cs.ScopeId) -> cs.AppendResult:
        del ref, entry, idempotency_key
        return cs.AppendResult(ref=cs.ObjRef(self._caps.backend_id, self._mount_id, "log"), scope_id=scope_id)

    def transition_bucket(self, src_ref: cs.ObjRef, dst_ref: cs.ObjRef, updated_content: bytes | str | None, *, expected_src_version: cs.ExpectedVersion, scope_id: cs.ScopeId) -> cs.WriteResult:
        del updated_content, expected_src_version
        return self.write_cas(dst_ref, self.items.pop(src_ref.logical_key)[0], expected_version=cs.UNCONDITIONAL, scope_id=scope_id)

    def read_blob(self, ref: cs.ObjRef, *, viewer: cs.ViewerContext) -> cs.ReadResult:
        return self.read(ref, viewer=viewer)

    def write_blob(self, ref: cs.ObjRef, data: bytes, *, expected_version: cs.ExpectedVersion, scope_id: cs.ScopeId, mode: int | None = None) -> cs.WriteResult:
        return self.write_cas(ref, data, expected_version=expected_version, scope_id=scope_id, mode=mode)

    def purge_trashed_only(self, ref: cs.ObjRef, *, actor: str, reason: str, gate_verdict: str) -> None:
        del ref, actor, reason, gate_verdict


class _RecordingLeaseProvider:
    """Minimal LeaseProvider recording mutex acquire/release order and fencing verdicts."""

    def __init__(self, events: list[str], *, allow_fence: bool = True, lock_kind: csl.LockKind = "ttl_lease") -> None:
        self._events = events
        self._allow_fence = allow_fence
        self._caps = csl.LeaseCapabilities(
            supports_fencing_tokens=True,
            supports_ttl=True,
            supports_remote_cas=False,
            authoritative_clock="db_server",
            lock_granularity="row",
            lock_kind=lock_kind,
        )

    def capabilities(self) -> csl.LeaseCapabilities:
        return self._caps

    @contextlib.contextmanager
    def acquire_mutex(self, mount_id: str, scope: csl.MutexScope, *, key: str, shared: bool = False):
        self._events.append(f"enter:{mount_id}:{scope}:{key}")
        try:
            yield csl.MutexHandle(mount_id=mount_id, scope=scope, key=key, shared=shared, lock_kind=self._caps.lock_kind)
        finally:
            self._events.append(f"exit:{mount_id}:{scope}:{key}")

    def acquire(self, resource: cs.ObjRef, *, holder: str, ttl_s: int = 1800, expected_epoch: int | None = None, expected_token: int | None = None) -> csl.LeaseRecord:
        del ttl_s, expected_epoch
        return csl.LeaseRecord(resource=resource, holder=holder, fencing_token=(expected_token or 0) + 1, status="active", expires_at_epoch=time.time() + 60)

    def renew(self, resource: cs.ObjRef, *, holder: str, fencing_token: int, ttl_s: int = 1800) -> csl.LeaseRecord:
        del ttl_s
        return csl.LeaseRecord(resource=resource, holder=holder, fencing_token=fencing_token, status="active", expires_at_epoch=time.time() + 60)

    def release(self, resource: cs.ObjRef, *, holder: str, fencing_token: int) -> csl.LeaseRecord:
        return csl.LeaseRecord(resource=resource, holder=holder, fencing_token=fencing_token, status="released")

    def inspect(self, resource: cs.ObjRef) -> csl.LeaseRecord | None:
        del resource
        return None

    def revoke(self, resource: cs.ObjRef, *, actor: str, actor_kind: str, reason: str) -> csl.LeaseRecord:
        if actor_kind != "human":
            raise csl.LeasePermissionError("human only")
        return csl.LeaseRecord(resource=resource, holder="prev", fencing_token=2, status="revoked", revoked_by=actor, revoke_reason=reason)

    def fence_check(self, resource: cs.ObjRef, *, holder: str, fencing_token: int, claim_epoch: int | None = None) -> csl.FenceVerdict:
        return csl.FenceVerdict(
            allowed=self._allow_fence,
            code="valid" if self._allow_fence else "stale_fencing_token",
            reason="ok" if self._allow_fence else "stale token",
            resource=resource,
            holder=holder,
            fencing_token=fencing_token,
            claim_epoch=claim_epoch,
        )


def test_protocols_and_zero_overhead_imports(tmp_path: Path) -> None:
    store = _InMemoryStore()
    assert isinstance(csl.GitPlainLeaseProvider(tmp_path), csl.LeaseProvider)
    assert isinstance(csl.RemoteGitCasLeaseAdapter(tmp_path), csl.LeaseProvider)
    assert isinstance(csl.GitSnapshotProvider(tmp_path), csl.SnapshotProvider)
    assert isinstance(csl.GitChangeSetProvider(tmp_path), csl.ChangeSetProvider)
    assert isinstance(csl.StoreBackedSnapshotProvider(store), csl.SnapshotProvider)
    assert isinstance(csl.StoreBackedChangeSetProvider(store), csl.ChangeSetProvider)

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(FRAMEWORK_DIR)!r}); "
                "import cns_storage_leases; "
                "assert 'sqlite3' not in sys.modules; "
                "assert 'importlib.metadata' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0


def test_evaluate_multi_mount_lease_gate_exhaustive_256_states() -> None:
    seen_verdicts: set[str] = set()
    for bits in itertools.product((False, True), repeat=8):
        (
            is_revoke_op,
            actor_is_human,
            mount_order_monotonic,
            lease_exists,
            lease_revoked,
            lease_expired,
            holder_matches,
            fencing_token_current,
        ) = bits
        verdict = csl.evaluate_multi_mount_lease_gate(*bits)
        assert verdict in csl.MULTI_MOUNT_LEASE_GATE_DECISIONS
        seen_verdicts.add(verdict)

        if not mount_order_monotonic:
            assert verdict == "deny_mount_order"
        elif is_revoke_op:
            if not actor_is_human:
                assert verdict == "deny_non_human_revoke"
            elif not lease_exists:
                assert verdict == "deny_missing_lease"
            else:
                assert verdict == "allow_revoke"
        else:
            if lease_revoked or lease_expired or not fencing_token_current or not holder_matches or not lease_exists:
                assert verdict != "allow_write"
            else:
                assert verdict == "allow_write"

    assert seen_verdicts == set(csl.MULTI_MOUNT_LEASE_GATE_DECISIONS)


def test_acquire_multi_mount_mutexes_enforces_lexicographic_order() -> None:
    events: list[str] = []
    providers = {
        "m1": _RecordingLeaseProvider(events),
        "m2": _RecordingLeaseProvider(events),
        "m3": _RecordingLeaseProvider(events),
    }

    with csl.acquire_multi_mount_mutexes(
        providers,
        ["m1", "m2", "m3"],
        "epic",
        key_for_mount=lambda mid: f"ep-{mid}",
    ) as handles:
        assert [h.mount_id for h in handles] == ["m1", "m2", "m3"]

    assert events == [
        "enter:m1:epic:ep-m1",
        "enter:m2:epic:ep-m2",
        "enter:m3:epic:ep-m3",
        "exit:m3:epic:ep-m3",
        "exit:m2:epic:ep-m2",
        "exit:m1:epic:ep-m1",
    ]

    with pytest.raises(csl.LockOrderViolationError):
        with csl.acquire_multi_mount_mutexes(
            providers,
            ["m2", "m1"],
            "epic",
            key_for_mount=lambda mid: mid,
        ):
            pass

    with pytest.raises(csl.LockOrderViolationError):
        with csl.acquire_multi_mount_mutexes(
            providers,
            ["m1", "m1"],
            "epic",
            key_for_mount=lambda mid: mid,
        ):
            pass


def test_mount_scoped_owns_refs_and_ambient_no_false_collision(tmp_path: Path) -> None:
    a_m1 = cs.ObjRef("git_plain", "m1", "src/app.py")
    b_m1 = cs.ObjRef("git_plain", "m1", "src/app.py")
    b_m2 = cs.ObjRef("git_plain", "m2", "src/app.py")
    b_sq = cs.ObjRef("sqlite_local", "m1", "src/app.py")

    assert csl.refs_overlap(a_m1, b_m1) is True
    assert csl.refs_overlap(a_m1, b_m2) is False
    assert csl.refs_overlap(a_m1, b_sq) is False
    assert csl.overlapping_refs([a_m1], [b_m2, b_sq]) == []
    assert csl.overlapping_refs([a_m1], [b_m1]) == [a_m1]

    # Ambient leases on identical relative paths in DIFFERENT mounts must NOT collide.
    r1 = cns_ambient.acquire_ambient_lease(
        tmp_path,
        session_id="s1",
        agent="agent-a",
        paths=["src/app.py"],
        backend="git_plain",
        mount_id="mount-a",
        now_ts=1000.0,
    )
    assert r1["ok"] is True

    r2 = cns_ambient.acquire_ambient_lease(
        tmp_path,
        session_id="s2",
        agent="agent-b",
        paths=["src/app.py"],
        backend="git_plain",
        mount_id="mount-b",
        now_ts=1001.0,
    )
    assert r2["ok"] is True
    assert r2["overlapping_peers"] == []

    # Same (backend, mount_id) MUST detect overlap.
    r3 = cns_ambient.acquire_ambient_lease(
        tmp_path,
        session_id="s3",
        agent="agent-c",
        paths=["src/app.py"],
        backend="git_plain",
        mount_id="mount-a",
        now_ts=1002.0,
    )
    assert r3["ok"] is False
    assert len(r3["overlapping_peers"]) == 1


def test_non_git_workspace_capabilities_fail_closed(tmp_path: Path) -> None:
    non_git = tmp_path / "plain_dir"
    non_git.mkdir()
    store = _InMemoryStore()

    assert cns_worktree.get_workspace_capabilities(non_git).supports_worktrees is False
    assert cns_worktree.get_workspace_capabilities(store).supports_worktrees is False
    assert cns_worktree.discover_worktrees(non_git) == []
    assert cns_worktree.discover_worktrees(non_git, workspace_provider=store) == []

    with pytest.raises(cs.UnsupportedCapabilityError):
        cns_worktree.spawn_worktree(non_git, "EPIC_001_DEM", "S1-01")

    repo, _bare = _init_git_repo_with_bare_remote(tmp_path)
    assert cns_worktree.get_workspace_capabilities(repo).supports_worktrees is True
    with pytest.raises(cs.UnsupportedCapabilityError):
        cns_worktree.spawn_worktree(repo, "EPIC_001_DEM", "S1-01", workspace_provider=store)


def test_non_git_snapshot_provider_rewind_and_negative_memory() -> None:
    store = _InMemoryStore(backend_id="mem_silo", mount_id="db1")
    snap_prov = csl.StoreBackedSnapshotProvider(store, mount_id="db1")

    restored_state: dict[str, Any] = {}
    snap_prov.set_state_applier(lambda s: restored_state.update(s))

    snap = snap_prov.stamp_pre_claim(
        "EPIC_055_SUB:S2-01",
        claim_epoch=1,
        epic_id="EPIC_055_SUB",
        card_id="S2-01",
        state_payload={"status": "todo", "secret_api_key": "sk-super-secret-value"},
    )
    resolved = snap_prov.resolve_snapshot("EPIC_055_SUB:S2-01")
    assert resolved is not None
    assert resolved.snapshot_id == snap.snapshot_id

    # Verify stored snapshot is 0o600 local_private.
    stored_key = f"{csl.NON_GIT_SNAPSHOT_PREFIX}/EPIC_055_SUB_S2-01/epoch_1.json"
    _content, scope_id, mode, _seq = store.items[stored_key]
    assert scope_id == cs.SCOPE_LOCAL_PRIVATE
    assert mode == 0o600

    # Diffstat MUST be strictly count-only (zero secret values or key names).
    diff = snap_prov.diff_since_snapshot(
        snap,
        current_state={"status": "in_progress", "secret_api_key": "sk-changed-secret", "extra": 42},
    )
    assert diff.files_changed == 3
    assert "secret_api_key" not in diff.one_line
    assert "sk-super-secret-value" not in diff.one_line
    assert "sk-changed-secret" not in diff.one_line

    # Restore preserves 0o600 Negative Memory.
    res = snap_prov.restore_snapshot(
        snap,
        gate_decision="allow_rewind_archived",
        preserve_negative_memory=True,
        negative_memory_entry={"reason": "verify failed", "attempt": 1},
    )
    assert res["ok"] is True
    assert res["reset"] is True
    assert restored_state["status"] == "todo"
    assert res["negative_memory_ref"] is not None
    nm_key = f"{csl.NON_GIT_NEGATIVE_MEMORY_PREFIX}/EPIC_055_SUB_S2-01/epoch_1.json"
    _nm_text, nm_scope, nm_mode, _nm_seq = store.items[nm_key]
    assert nm_scope == cs.SCOPE_LOCAL_PRIVATE
    assert nm_mode == 0o600


def test_non_git_changeset_provider_and_orchestrator_guard_proof_integration(tmp_path: Path) -> None:
    store = _InMemoryStore(backend_id="mem_silo", mount_id="db1")
    cs_prov = csl.StoreBackedChangeSetProvider(store, mount_id="db1")
    assert cs_prov.is_available() is False

    r1 = cs_prov.record_revision(
        "rev-1",
        changed_refs=["cards/S1-01.md"],
        blobs={"cards/S1-01.md": "v1"},
        line_count=5,
        policy={"pr_proof": {"enabled": True}},
    )
    r2 = cs_prov.record_revision(
        "rev-2",
        changed_refs=["cards/S1-02.md"],
        blobs={"cards/S1-02.md": "hello"},
        line_count=12,
    )
    assert cs_prov.is_available() is True
    assert cs_prov.is_ancestor(r1, r2) is True
    assert cs_prov.is_ancestor(r2, r1) is False
    assert cs_prov.resolve_base_revision(r1) == r1
    assert [r.logical_key for r in cs_prov.changed_refs(r1, r2)] == ["cards/S1-02.md"]
    assert cs_prov.diff_line_count(r1, r2) == 12
    assert cs_prov.blast_radius(r1, r2) == 12

    d1 = cs_prov.compute_owned_digest(["cards/S1-01.md"], revision=r1)
    d2 = cs_prov.compute_owned_digest(["cards/S1-01.md"], revision=r2)
    assert d1 is not None and d1.startswith("sha256:")
    assert d1 == d2
    assert cs_prov.compute_owned_digest(["cards/missing.md"], revision=r2) == "sha256:empty"
    assert cs_prov.load_base_policy(r1)[0] == {"pr_proof": {"enabled": True}}

    # cns_proof optional changeset_provider delegation.
    assert cns_proof.collect_git_diff_paths(tmp_path, r1, r2, changeset_provider=cs_prov) == ["cards/S1-02.md"]
    assert cns_proof._collect_git_diff_line_count(tmp_path, r1, r2, changeset_provider=cs_prov) == 12
    assert cns_proof.compute_owned_files_sha256(tmp_path, ["cards/S1-01.md"], git_rev=r1, changeset_provider=cs_prov) == d1
    drifted, drifted_files, _reason = cns_proof._check_git_head_drift(
        tmp_path, r1, r2, ["cards/S1-02.md"], [], changeset_provider=cs_prov
    )
    assert drifted is True and drifted_files == ["cards/S1-02.md"]
    not_drifted, _, _ = cns_proof._check_git_head_drift(
        tmp_path, r1, r2, ["cards/S1-01.md"], [], changeset_provider=cs_prov
    )
    assert not_drifted is False
    assert cns_proof._resolve_approved_base_commit(tmp_path, r1, r2, changeset_provider=cs_prov) == r1
    assert cns_proof._load_approved_base_config(tmp_path, r1, changeset_provider=cs_prov)[0] == {"pr_proof": {"enabled": True}}

    # cns_orchestrator._compute_git_blast_radius fallback without Git worktree.
    assert (
        cns_orchestrator._compute_git_blast_radius(
            tmp_path, None, None, changeset_provider=cs_prov, base_ref=r1, head_ref=r2
        )
        == 12
    )

    # cns_guard pre-mutation fence_check + owns_refs.
    denied_guard = cns_guard.check_staged_claim_scope(
        tmp_path,
        ["cns://mem_silo/db1/cards/S1-01.md"],
        lease_provider=_RecordingLeaseProvider([], allow_fence=False),
        holder="worker-a",
        fencing_token=1,
        card_id="S1-01",
    )
    assert denied_guard["ok"] is False

    bad_ref_guard = cns_guard.check_staged_claim_scope(
        tmp_path,
        ["cns://mem_silo/other/cards/S1-01.md"],
        owns_refs=["cns://mem_silo/db1/cards/S1-01.md"],
    )
    assert bad_ref_guard["ok"] is False

    ok_guard = cns_guard.check_staged_claim_scope(
        tmp_path,
        ["cns://mem_silo/db1/cards/S1-01.md"],
        lease_provider=_RecordingLeaseProvider([], allow_fence=True),
        holder="worker-a",
        fencing_token=2,
        owns_refs=["cns://mem_silo/db1/cards/S1-01.md"],
    )
    assert ok_guard["ok"] is True


def test_refs_cns_write_cutover_and_refs_eos_dual_read(tmp_path: Path) -> None:
    repo, bare = _init_git_repo_with_bare_remote(tmp_path)

    # 1. Board compatibility constants preserved intact.
    assert cns_board.DEFAULT_GIT_BOARD_REF == "refs/eos/board"
    assert cns_board.USER_REFS_PREFIX == "refs/eos/users/"
    assert cns_board.CONTROL_GIT_REF == "refs/eos/control"

    # 2. Pre-claim refs: write refs/cns/pre-claim/*, dual-read refs/eos/pre-claim/*.
    head_sha = _git(repo, "rev-parse", "HEAD")
    legacy_pc = "refs/eos/pre-claim/EPIC_055_SUB/S2-01/epoch_1"
    _git(repo, "update-ref", legacy_pc, head_sha)
    assert cns_rewind.resolve_pre_claim_ref(repo, "EPIC_055_SUB", "S2-01", epoch=1) == head_sha
    assert cns_rewind.latest_pre_claim_ref_info(repo, "EPIC_055_SUB", "S2-01")["ref_name"] == legacy_pc

    stamp = cns_rewind.stamp_pre_claim_ref(repo, "EPIC_055_SUB", "S2-01", epoch=2)
    assert stamp["ok"] is True
    assert stamp["ref_name"] == "refs/cns/pre-claim/EPIC_055_SUB/S2-01/epoch_2"

    # 3. Pre-decision refs: write refs/cns/pre-decision/*, dual-read refs/eos/pre-decision/*.
    legacy_pd = "refs/eos/pre-decision/DEC-001"
    _git(repo, "update-ref", legacy_pd, head_sha)
    assert cns_worktree.resolve_pre_decision_ref(repo, "DEC-001") == head_sha

    pd_stamp = cns_worktree.stamp_pre_decision_ref(repo, "DEC-002")
    assert pd_stamp["ok"] is True
    assert pd_stamp["ref"] == "refs/cns/pre-decision/DEC-002"

    # 4. Remote CAS leases: write refs/cns/leases/*, dual-read refs/eos/leases/*.
    assert rl.LEASE_REF_PREFIX == "refs/cns/leases"
    assert rl.LEGACY_LEASE_REF_PREFIX == "refs/eos/leases"
    assert rl.lease_ref_for("EPIC_055_SUB", "S2-01") == "refs/cns/leases/EPIC_055_SUB/S2-01"
    assert rl.validate_lease_ref("refs/eos/leases/EPIC_055_SUB/S2-01") == "refs/eos/leases/EPIC_055_SUB/S2-01"

    adapter = csl.RemoteGitCasLeaseAdapter(repo, remote="origin", remote_enabled=True)
    res_ref = cs.ObjRef("git_plain", "default", "EPIC_055_SUB/S2-01")
    rec = adapter.acquire(res_ref, holder="worker-a", ttl_s=120)
    assert rec.raw_ref == "refs/cns/leases/EPIC_055_SUB/S2-01"
    assert rec.fencing_token == 1
    assert adapter.inspect(res_ref).fencing_token == 1
    assert adapter.fence_check(res_ref, holder="worker-a", fencing_token=1).allowed is True
    renewed = adapter.renew(res_ref, holder="worker-a", fencing_token=1, ttl_s=180)
    assert renewed.fencing_token == 1
    with pytest.raises(csl.LeasePermissionError):
        adapter.revoke(res_ref, actor="agent-x", actor_kind="agent", reason="nope")
    revoked = adapter.revoke(res_ref, actor="owner", actor_kind="human", reason="manual override")
    assert revoked.status == "revoked"
    assert revoked.fencing_token == 2
    assert adapter.fence_check(res_ref, holder="worker-a", fencing_token=1).allowed is False

    # Seed a legacy refs/eos/leases/* entry and confirm dual-read + canonical takeover.
    canon_oid = _git(bare, "rev-parse", "refs/cns/leases/EPIC_055_SUB/S2-01")
    now = time.time()
    legacy_rec = rl.RemoteLeaseRecord(
        schema_version=rl.SCHEMA_VERSION,
        epic_id="EPIC_055_SUB",
        card_id="LEGACY-1",
        holder="legacy-worker",
        fencing_token=3,
        lease_id="legacyid1234",
        acquired_at=rl._utc_iso(now - 200),
        renewed_at=rl._utc_iso(now - 200),
        expires_at=rl._utc_iso(now + 600),
        status="active",
        revoked_by=None,
        revoke_reason=None,
        acquired_at_epoch=now - 200,
        renewed_at_epoch=now - 200,
        expires_at_epoch=now + 600,
        ttl_seconds=800,
    )
    leg_commit = rl._create_lease_commit(repo, legacy_rec, parent_oid="", commit_message="legacy seed")
    _git(repo, "push", "origin", f"{leg_commit}:refs/eos/leases/EPIC_055_SUB/LEGACY-1")
    del canon_oid

    inspected = rl.inspect_remote_lease(repo, "EPIC_055_SUB", "LEGACY-1", remote="origin", remote_enabled=True)
    assert inspected["exists"] is True
    assert inspected["ref"] == "refs/eos/leases/EPIC_055_SUB/LEGACY-1"
    assert inspected["lease"]["fencing_token"] == 3

    # Active legacy lease blocks concurrent acquire on canonical ref.
    with pytest.raises(rl.LeaseConflictError):
        rl.acquire_remote_lease(repo, "EPIC_055_SUB", "LEGACY-1", holder="worker-b", remote="origin", remote_enabled=True)

    # Expired legacy lease takeover writes canonical refs/cns/leases/* with bumped token (3 -> 4)
    # and atomically deletes legacy refs/eos/leases/*.
    takeover = rl.acquire_remote_lease(
        repo,
        "EPIC_055_SUB",
        "LEGACY-1",
        holder="worker-b",
        remote="origin",
        remote_enabled=True,
        now_epoch=now + 700,
    )
    assert takeover["ref"] == "refs/cns/leases/EPIC_055_SUB/LEGACY-1"
    assert takeover["fencing_token"] == 4
    legacy_after = _git(bare, "for-each-ref", "refs/eos/leases/EPIC_055_SUB/LEGACY-1")
    assert legacy_after == ""
    canon_after = _git(bare, "for-each-ref", "refs/cns/leases/EPIC_055_SUB/LEGACY-1")
    assert canon_after != ""


def test_glob_and_special_char_owns_refs_and_guard_scope(tmp_path: Path) -> None:
    repo, _bare = _init_git_repo_with_bare_remote(tmp_path)

    # Glob wildcards and valid repo filenames with spaces, (), @, +, [] normalize cleanly.
    norm = csl.normalize_owns_refs(
        [
            "framework/*.py",
            "cns://git_plain/default/framework/*.py",
            "app/(auth)/page.tsx",
            "pkg/@scope/index.ts",
            "docs/Notes (2026).md",
            "src/a+b.py",
            "app/[id]/page.tsx",
            "./framework/cns_guard.py",
        ]
    )
    uris = [r.uri for r in norm]
    assert "cns://git_plain/default/framework/*.py" in uris
    assert uris.count("cns://git_plain/default/framework/*.py") == 1
    assert "cns://git_plain/default/app/(auth)/page.tsx" in uris
    assert "cns://git_plain/default/pkg/@scope/index.ts" in uris
    assert "cns://git_plain/default/docs/Notes (2026).md" in uris
    assert "cns://git_plain/default/src/a+b.py" in uris
    assert "cns://git_plain/default/app/[id]/page.tsx" in uris
    assert "cns://git_plain/default/framework/cns_guard.py" in uris

    # Unsafe patterns remain strictly rejected.
    for bad in ("../escape", "a/../b", "/etc/passwd", "a\\b", "bad\x00name", "cns://git_plain/default/../bad", "cns://git_plain/default/a\\b"):
        with pytest.raises(cs.InvalidObjRefError):
            csl.normalize_owns_refs([bad])

    # Glob overlap matches matching concrete files without falsely matching sibling extensions.
    hits = csl.overlapping_refs(["framework/cns_guard.py", "framework/README.md"], ["framework/*.py"])
    assert [h.uri for h in hits] == ["cns://git_plain/default/framework/cns_guard.py"]
    assert csl.overlapping_refs(["framework/*.py"], ["framework/sub/*.py"]) != []
    assert csl.overlapping_refs(["cns://git_plain/other/framework/cns_guard.py"], ["framework/*.py"]) == []

    # pattern_matches_ref treats literal brackets in candidate paths literally.
    lit_cand = csl.parse_scoped_ref_pattern("app/[id]/other.tsx")
    unrelated_pat = csl.parse_scoped_ref_pattern("app/i/other.tsx")
    assert csl.pattern_matches_ref(lit_cand, unrelated_pat) is False
    assert csl.pattern_matches_ref(lit_cand, lit_cand) is True

    # cns_guard.check_staged_claim_scope supports glob owns_refs and special-char filenames.
    ok_glob = cns_guard.check_staged_claim_scope(
        repo,
        ["framework/cns_guard.py"],
        owns_refs=["framework/*.py"],
    )
    assert ok_glob["ok"] is True

    denied_glob = cns_guard.check_staged_claim_scope(
        repo,
        ["framework/README.md"],
        owns_refs=["framework/*.py"],
    )
    assert denied_glob["ok"] is False
    assert "cns://git_plain/default/framework/README.md" in denied_glob["out_of_scope_paths"]

    ok_special = cns_guard.check_staged_claim_scope(
        repo,
        ["docs/Notes (2026).md", "app/(auth)/page.tsx", "pkg/@scope/index.ts", "src/a+b.py"],
        owns_refs=["docs/*.md", "app/(auth)/page.tsx", "pkg/@scope/*.ts", "src/a+b.py"],
    )
    assert ok_special["ok"] is True

    bad_owns = cns_guard.check_staged_claim_scope(
        repo,
        ["framework/cns_guard.py"],
        owns_refs=["../escape"],
    )
    assert bad_owns["ok"] is False

    # GitChangeSetProvider handles spaces, (), @, +, and glob owns_refs + mount scoping.
    base_rev = _git(repo, "rev-parse", "HEAD")
    special_files = [
        "docs/Notes (2026).md",
        "app/(auth)/page.tsx",
        "pkg/@scope/index.ts",
        "src/a+b.py",
    ]
    for rel in special_files:
        fp = repo / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(f"content:{rel}\n", encoding="utf-8")
    _git(repo, "add", *special_files)
    _git(repo, "commit", "-m", "add special char paths")
    head_rev = _git(repo, "rev-parse", "HEAD")

    git_cs = csl.GitChangeSetProvider(repo)
    changed = git_cs.changed_refs(base_rev, head_rev)
    assert {r.logical_key for r in changed} == set(special_files)
    digest_glob = git_cs.compute_owned_digest(["docs/*.md", "cns://sqlite_local/other/ignored.py"], revision=head_rev)
    assert digest_glob is not None and digest_glob.startswith("sha256:") and digest_glob != "sha256:empty"
    assert git_cs.compute_owned_digest(["cns://sqlite_local/other/docs/*.md"], revision=head_rev) == "sha256:empty"


def test_store_backed_changeset_cas_retry_and_binary_blob_roundtrip() -> None:
    class _ContendedStore(_InMemoryStore):
        def __init__(self) -> None:
            super().__init__(backend_id="mem_silo", mount_id="db1")
            self.seen_expected_versions: list[Any] = []
            self.inject_conflict_once = False

        def write_cas(
            self,
            ref: cs.ObjRef,
            content: bytes | str,
            *,
            expected_version: cs.ExpectedVersion,
            scope_id: cs.ScopeId,
            mode: int | None = None,
            actor: str = "",
        ) -> cs.WriteResult:
            self.seen_expected_versions.append(expected_version)
            assert expected_version != cs.UNCONDITIONAL
            if self.inject_conflict_once:
                self.inject_conflict_once = False
                # Simulate a concurrent writer advancing the ledger first.
                existing = self.items.get(ref.logical_key)
                if existing is not None:
                    cur = json.loads(existing[0])
                    prev_blobs = dict(cur["revisions"][-1].get("blobs") or {})
                    prev_blobs["cns://mem_silo/db1/cards/CONC.md"] = {"content": "concurrent"}
                    cur["revisions"].append(
                        {
                            "revision_id": "rev-concurrent",
                            "parent_revision": cur["revisions"][-1]["revision_id"],
                            "seq": len(cur["revisions"]) + 1,
                            "created_at_epoch": time.time(),
                            "changed_refs": ["cns://mem_silo/db1/cards/CONC.md"],
                            "line_count": 3,
                            "blobs": prev_blobs,
                            "policy": None,
                        }
                    )
                    self._seq += 1
                    self.items[ref.logical_key] = (json.dumps(cur), scope_id, mode, self._seq)
                raise cs.VersionConflictError("simulated concurrent ledger update")
            return super().write_cas(
                ref,
                content,
                expected_version=expected_version,
                scope_id=scope_id,
                mode=mode,
                actor=actor,
            )

    import hashlib

    store = _ContendedStore()
    cs_prov = csl.StoreBackedChangeSetProvider(store, mount_id="db1")

    raw_bin = b"\x00\xff\xfe\x80PNG\r\n\x1a\n\x81\x90\xff\x7f"
    bin_rel = "docs/Notes (2026).bin"
    r1 = cs_prov.record_revision(
        "rev-1",
        changed_refs=[bin_rel],
        blobs={bin_rel: raw_bin},
        line_count=1,
    )
    assert r1 == "rev-1"
    assert store.seen_expected_versions[0] == cs.CREATE_IF_ABSENT

    # Trigger a single CAS conflict; record_revision must reload, re-sequence, and preserve both revisions.
    store.inject_conflict_once = True
    r2 = cs_prov.record_revision(
        changed_refs=["cards/S2-02.md"],
        blobs={"cards/S2-02.md": b"ok"},
        line_count=4,
    )
    assert r2 == "rev-3"
    assert cs_prov.is_ancestor("rev-1", "rev-concurrent") is True
    assert cs_prov.is_ancestor("rev-concurrent", "rev-3") is True
    assert isinstance(store.seen_expected_versions[1], str)
    assert isinstance(store.seen_expected_versions[2], str)

    # Lossless binary round-trip in read_blob and compute_owned_digest.
    bin_pat = csl.parse_scoped_ref_pattern(bin_rel, default_backend="mem_silo", default_mount="db1")
    assert cs_prov.read_blob("rev-1", bin_pat) == raw_bin
    assert cs_prov.read_blob("rev-3", bin_pat) == raw_bin

    expected_h = hashlib.sha256()
    expected_h.update(bin_rel.encode("utf-8"))
    expected_h.update(b"\x00")
    expected_h.update(raw_bin)
    expected_h.update(b"\x00")
    assert cs_prov.compute_owned_digest(["docs/*.bin"], revision="rev-3") == f"sha256:{expected_h.hexdigest()}"

    # Backwards-compatible decoding of tagged {"content": ...} entries.
    conc_ref = cs.ObjRef("mem_silo", "db1", "cards/CONC.md")
    assert cs_prov.read_blob("rev-concurrent", conc_ref) == b"concurrent"


def test_doctor_fix_stale_locks_dispatches_by_lock_kind(tmp_path: Path) -> None:
    repo, _bare = _init_git_repo_with_bare_remote(tmp_path)
    active_ttl = csl.LeaseRecord(
        resource=cs.ObjRef("sqlite_local", "m1", "EPIC_055_SUB/S2-01"),
        holder="worker-live",
        fencing_token=7,
        status="active",
        ttl_s=1800,
        expires_at_epoch=time.time() + 1800,
        lock_kind="ttl_lease",
        raw_ref="refs/cns/leases/EPIC_055_SUB/S2-01",
    )
    expired_ttl = {
        "ref": "refs/cns/leases/EPIC_055_SUB/S2-02",
        "holder": "worker-old",
        "fencing_token": 2,
        "status": "active",
        "expires_at_epoch": time.time() - 60,
        "lock_kind": "ttl_lease",
    }

    findings, applied, summary = cns_doctor._scan_workspace_friction_doc18(
        repo,
        fix_stale_locks=True,
        ttl_leases=[active_ttl, expired_ttl],
    )
    assert summary["ttl_leases_found"] == 2
    assert summary["ttl_leases_refused"] == 1
    assert summary["locks_removed"] == 0
    assert applied == []

    active_findings = [f for f in findings if f.get("category") == "active_ttl_lease"]
    assert len(active_findings) == 1
    assert active_findings[0]["auto_fixable"] is False
    assert "revoke" in active_findings[0]["recommendation"].lower()
    assert active_findings[0]["details"]["lock_kind"] == "ttl_lease"
    assert active_findings[0]["details"]["dispatch_decision"] == "refuse_active_ttl_lease_requires_human_revoke"

    inactive_findings = [f for f in findings if f.get("category") == "inactive_ttl_lease"]
    assert len(inactive_findings) == 1
    assert inactive_findings[0]["details"]["dispatch_decision"] == "skip_ttl_lease_not_os_lockfile"
