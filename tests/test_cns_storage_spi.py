"""Unit tests for the core SwarmCNS Storage Substrate SPI (framework/cns_storage.py)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Mapping

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import framework.cns_storage as cns_storage
from framework.cns_storage import (
    AppendResult,
    ArtifactEntry,
    ArtifactLockedError,
    ArtifactMeta,
    ArtifactNotFoundError,
    ArtifactRedactedError,
    ArtifactStoreProvider,
    CORE_SCOPE_TIERS,
    CREATE_IF_ABSENT,
    DEFAULT_BACKEND,
    DEFAULT_MOUNT,
    DEFAULT_SCOPE_LATTICE,
    InvalidObjRefError,
    Locked,
    MountNotFoundError,
    ObjRef,
    PURGE_ALLOWED_GATE_VERDICT,
    PathEscapeError,
    ReadResult,
    Readable,
    Redacted,
    SCOPE_LOCAL_PRIVATE,
    SCOPE_PUBLIC,
    SCOPE_REPO_PRIVATE,
    ScopeId,
    ScopeLattice,
    ScopeViolationError,
    StatResult,
    StorageError,
    StoreCapabilities,
    StoreRegistry,
    UNCONDITIONAL,
    UnsupportedCapabilityError,
    VersionConflictError,
    ViewerContext,
    WriteResult,
    from_uri,
    is_valid_scope_id,
    normalize_scope_id,
    parse_obj_ref,
    to_uri,
    unwrap_readable,
    validate_purge_trashed_only,
    validate_scope_id,
)


class _DummyStore:
    """Minimal ArtifactStoreProvider test double parameterizable by posix_path_backed."""

    def __init__(self, backend_id: str, *, posix_path_backed: bool) -> None:
        self._caps = StoreCapabilities(
            backend_id=backend_id,
            posix_path_backed=posix_path_backed,
            supports_cas=True,
            supports_append_log=True,
            supports_blobs=True,
            supports_worktrees=posix_path_backed,
            supports_git_history=posix_path_backed,
            supports_locking=True,
            allow_plaintext_disk_index=posix_path_backed,
        )

    def capabilities(self) -> StoreCapabilities:
        return self._caps

    def read(self, ref: ObjRef, *, viewer: ViewerContext, max_bytes: int | None = None) -> ReadResult:
        return Locked(ref=ref, scope_id=SCOPE_LOCAL_PRIVATE, reason="dummy")

    def stat(self, ref: ObjRef, *, viewer: ViewerContext) -> StatResult:
        return None

    def list_refs(
        self,
        prefix: ObjRef | str,
        *,
        viewer: ViewerContext,
        recursive: bool = True,
    ) -> list[ArtifactEntry]:
        return []

    def write_cas(
        self,
        ref: ObjRef,
        content: bytes | str,
        *,
        expected_version: Any,
        scope_id: ScopeId,
        mode: int | None = None,
        actor: str = "",
    ) -> WriteResult:
        return WriteResult(ref=ref, version_token="v1", content_hash="abc", scope_id=scope_id)

    def append_record(
        self,
        ref: ObjRef,
        entry: Mapping[str, Any] | str | bytes,
        *,
        idempotency_key: str | None = None,
        scope_id: ScopeId,
    ) -> AppendResult:
        return AppendResult(ref=ref, scope_id=scope_id, seq=1)

    def transition_bucket(
        self,
        src_ref: ObjRef,
        dst_ref: ObjRef,
        updated_content: bytes | str | None,
        *,
        expected_src_version: Any,
        scope_id: ScopeId,
    ) -> WriteResult:
        return WriteResult(ref=dst_ref, version_token="v2", content_hash="def", scope_id=scope_id)

    def read_blob(self, ref: ObjRef, *, viewer: ViewerContext) -> ReadResult:
        return Locked(ref=ref, scope_id=SCOPE_LOCAL_PRIVATE, reason="dummy_blob")

    def write_blob(
        self,
        ref: ObjRef,
        data: bytes,
        *,
        expected_version: Any,
        scope_id: ScopeId,
        mode: int | None = None,
    ) -> WriteResult:
        return WriteResult(ref=ref, version_token="b1", content_hash="ghi", scope_id=scope_id)

    def purge_trashed_only(
        self,
        ref: ObjRef,
        *,
        actor: str,
        reason: str,
        gate_verdict: str,
    ) -> None:
        validate_purge_trashed_only(actor=actor, reason=reason, gate_verdict=gate_verdict)


# ---------------------------------------------------------------------------
# 1. Zero-overhead import boundary
# ---------------------------------------------------------------------------


def test_import_zero_overhead_in_fresh_subprocess(tmp_path: Path) -> None:
    code = (
        "import sys; "
        "import framework.cns_storage as s; "
        f"reg = s.StoreRegistry.for_repo({str(tmp_path)!r}); "
        "assert 'sqlite3' not in sys.modules, 'sqlite3 leaked'; "
        "assert 'importlib.metadata' not in sys.modules, 'importlib.metadata leaked'; "
        "assert 'yaml' not in sys.modules, 'yaml leaked'; "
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
# 2. ObjRef validation, normalization, URI round-tripping
# ---------------------------------------------------------------------------


def test_obj_ref_valid_file_and_entity_keys() -> None:
    file_ref = ObjRef("git_plain", "default", "specs/EPIC_001/_cns/work/S1-01.md")
    assert file_ref.uri == "cns://git_plain/default/specs/EPIC_001/_cns/work/S1-01.md"
    assert str(file_ref) == file_ref.uri
    assert to_uri(file_ref) == file_ref.uri
    assert from_uri(file_ref.uri) == file_ref
    assert parse_obj_ref(file_ref.uri) == file_ref
    assert parse_obj_ref(file_ref) == file_ref

    entity_ref = parse_obj_ref("cards/S1-01")
    assert entity_ref == ObjRef(DEFAULT_BACKEND, DEFAULT_MOUNT, "cards/S1-01")

    row_ref = ObjRef("sqlite_local", "client-a_1", "rows/cards/S1-01")
    assert row_ref.to_uri() == "cns://sqlite_local/client-a_1/rows/cards/S1-01"
    assert ObjRef.from_uri(row_ref.uri) == row_ref
    assert row_ref.with_mount("client_b", backend="postgres_ext").mount == "client_b"
    assert row_ref.with_logical_key("cards/S1-02").logical_key == "cards/S1-02"


@pytest.mark.parametrize(
    "bad_backend",
    ["", "GitPlain", "-lead", ".lead", "a..b", "bad/slash", "x" * 65, "bad space"],
)
def test_obj_ref_rejects_invalid_backend(bad_backend: str) -> None:
    with pytest.raises(InvalidObjRefError):
        ObjRef(bad_backend, "default", "cards/S1-01")


@pytest.mark.parametrize(
    "bad_mount",
    ["", "Default", "-m", ".m", "m..1", "m/sub", "m" * 65, "m 1"],
)
def test_obj_ref_rejects_invalid_mount(bad_mount: str) -> None:
    with pytest.raises(InvalidObjRefError):
        ObjRef("git_plain", bad_mount, "cards/S1-01")


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "..",
        "../secret.md",
        "specs/../../etc/passwd",
        "specs/a..b.md",
        "specs\\work\\S1-01.md",
        "specs/work\x00/S1-01.md",
        "specs/with space/S1-01.md",
        "specs/tab\tkey",
        "/leading/slash.md",
        "trailing/slash/",
        "double//slash.md",
        "./relative/dot.md",
        "specs/./S1-01.md",
        "cards/S1-01?query=1",
        "cards/S1-01#frag",
    ],
)
def test_obj_ref_rejects_unsafe_logical_key(bad_key: str) -> None:
    with pytest.raises(InvalidObjRefError):
        ObjRef("git_plain", "default", bad_key)


@pytest.mark.parametrize(
    "bad_uri",
    [
        "file:///etc/passwd",
        "http://example.com/a/b",
        "cns://git_plain/default",
        "cns://git_plain/default/",
        "cns:///default/cards/S1-01",
        "cns://git_plain//cards/S1-01",
        "cns://git_plain/default/../../etc/passwd",
    ],
)
def test_from_uri_and_parse_obj_ref_reject_malformed_uris(bad_uri: str) -> None:
    with pytest.raises(InvalidObjRefError):
        from_uri(bad_uri)
    with pytest.raises(InvalidObjRefError):
        parse_obj_ref(bad_uri)


# ---------------------------------------------------------------------------
# 3. ScopeId validation, fail-closed normalization, and ScopeLattice
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "valid_scope",
    [
        "public",
        "repo_private",
        "local_private",
        "mount:client_a",
        "tenant:acme-01",
        "stream:inbox_main",
        "mount:org:repo-1",
    ],
)
def test_scope_id_valid(valid_scope: str) -> None:
    assert is_valid_scope_id(valid_scope) is True
    assert validate_scope_id(valid_scope) == valid_scope
    assert normalize_scope_id(valid_scope) == valid_scope


@pytest.mark.parametrize(
    "bad_scope",
    [
        "",
        None,
        123,
        "unknown",
        "secret",
        "tracked",
        "PUBLIC",
        " public ",
        "mount:",
        "mount:.bad",
        "tenant:-bad",
        "stream:a/b",
        "mount:a..b",
        "a" * 65,
    ],
)
def test_scope_id_fails_closed_to_local_private(bad_scope: Any) -> None:
    assert is_valid_scope_id(bad_scope) is False
    assert normalize_scope_id(bad_scope) == SCOPE_LOCAL_PRIVATE
    with pytest.raises(ScopeViolationError):
        validate_scope_id(bad_scope)


def test_scope_lattice_default_partial_order() -> None:
    lat = DEFAULT_SCOPE_LATTICE
    assert lat.leq("public", "public")
    assert lat.leq("public", "repo_private")
    assert lat.leq("repo_private", "local_private")
    assert lat.leq("public", "local_private")
    assert lat.lt("public", "repo_private")
    assert not lat.leq("repo_private", "public")
    assert not lat.leq("local_private", "repo_private")

    # PRIV-06 downward reference rule
    assert lat.allows_downward_ref("local_private", "repo_private")
    assert lat.allows_downward_ref("local_private", "public")
    assert not lat.allows_downward_ref("public", "repo_private")
    assert not lat.allows_downward_ref("public", "local_private")

    # Namespaced scopes are incomparable by default
    assert lat.leq("mount:client_a", "mount:client_a")
    assert not lat.comparable("mount:client_a", "mount:client_b")
    assert not lat.comparable("mount:client_a", "repo_private")
    assert not lat.comparable("tenant:t1", "stream:s1")
    assert not lat.allows_downward_ref("mount:client_a", "mount:client_b")

    # Least upper bound
    assert lat.least_upper_bound("public", "repo_private") == "repo_private"
    assert lat.least_upper_bound("public", "local_private") == "local_private"
    assert lat.least_upper_bound("mount:client_a", "mount:client_a") == "mount:client_a"
    assert lat.least_upper_bound("mount:client_a", "mount:client_b") is None
    assert lat.least_upper_bound("mount:client_a", "repo_private") is None
    assert lat.least_upper_bound() is None


def test_scope_lattice_policy_and_cycle_rejection() -> None:
    custom = ScopeLattice(
        extra_edges=[("public", "mount:client_a"), ("mount:client_a", "mount:org_hub")]
    )
    assert custom.leq("public", "mount:client_a")
    assert custom.leq("public", "mount:org_hub")
    assert custom.least_upper_bound("public", "mount:client_a") == "mount:client_a"
    assert not custom.comparable("mount:client_a", "repo_private")

    with pytest.raises(ScopeViolationError):
        ScopeLattice(extra_edges=[("mount:a", "mount:b"), ("mount:b", "mount:a")])


# ---------------------------------------------------------------------------
# 4. ViewerContext clearance hashing, clamping, and non-widening
# ---------------------------------------------------------------------------


def test_viewer_context_hash_determinism_and_static_export_clamping() -> None:
    vc = ViewerContext.create(
        "agent-1",
        visible={"local_private", "public", "repo_private"},
        is_static_export=False,
    )
    expected_raw = "|".join(["local_private", "public", "repo_private"]) + "|static=0"
    expected_hash = hashlib.sha256(expected_raw.encode("utf-8")).hexdigest()[:16]
    assert vc.viewer_clearance_hash == expected_hash
    assert vc.can_see("local_private")
    assert not vc.can_see("mount:other")

    static_vc = ViewerContext(
        viewer_id="exporter",
        visible=frozenset(CORE_SCOPE_TIERS),
        is_static_export=True,
    )
    assert static_vc.visible == frozenset({SCOPE_PUBLIC})
    expected_static_hash = hashlib.sha256(b"public|static=1").hexdigest()[:16]
    assert static_vc.viewer_clearance_hash == expected_static_hash

    # Static-export clamp intersects rather than widening non-public scopes (P1-2)
    tenant_static = ViewerContext(
        viewer_id="tenant-exporter",
        visible=frozenset({"tenant:acme"}),
        is_static_export=True,
    )
    assert tenant_static.visible == frozenset()
    assert tenant_static.is_static_export is True

    empty_static = ViewerContext(viewer_id="nobody", visible=frozenset(), is_static_export=True)
    assert empty_static.visible == frozenset()


def test_evaluate_multi_scope_visibility_gate_bm25_non_bleed() -> None:
    for tier in cns_storage.MULTI_SCOPE_VISIBILITY_TIERS:
        # Ungranted incomparable/upward BM25 must deny across ALL 4 scope tiers (P1-4).
        assert (
            cns_storage.evaluate_multi_scope_visibility_gate(
                tier, True, "incomparable_or_upward", "bm25", False
            )
            == "deny_cross_scope_incomparable"
        )
        # Explicit bridge_grant allows cleared BM25.
        assert (
            cns_storage.evaluate_multi_scope_visibility_gate(
                tier, True, "incomparable_or_upward", "bm25", True
            )
            == "allow"
        )
        # Incomparable/upward Hebbian always denies even with grant.
        assert (
            cns_storage.evaluate_multi_scope_visibility_gate(
                tier, True, "incomparable_or_upward", "hebbian", True
            )
            == "deny_cross_scope_incomparable"
        )


def test_viewer_context_factories_and_non_widening_intersection() -> None:
    default_vc = ViewerContext.create()
    assert default_vc.visible == frozenset({SCOPE_PUBLIC})

    cli_vc = ViewerContext.local_cli()
    assert cli_vc.visible == frozenset(CORE_SCOPE_TIERS)

    assert ViewerContext.from_exclude_private(True).visible == frozenset({SCOPE_PUBLIC})
    assert ViewerContext.from_exclude_private(False).visible == frozenset(CORE_SCOPE_TIERS)
    assert ViewerContext.from_exclude_private(False, is_static_export=True).visible == frozenset({SCOPE_PUBLIC})

    narrowed = default_vc.restrict(["public", "local_private"])
    assert narrowed.visible == frozenset({SCOPE_PUBLIC})

    narrowed_static = cli_vc.restrict(is_static_export=True)
    assert narrowed_static.visible == frozenset({SCOPE_PUBLIC})
    assert narrowed_static.is_static_export is True

    intersected = cli_vc.intersect_scopes(["public", "repo_private"], ["repo_private", "mount:x"])
    assert intersected.visible == frozenset({SCOPE_REPO_PRIVATE})

    with pytest.raises(ScopeViolationError):
        ViewerContext(viewer_id="bad", visible=frozenset({"unknown_scope"}))

    with pytest.raises(ScopeViolationError):
        ViewerContext(
            viewer_id="tampered",
            visible=frozenset({SCOPE_PUBLIC}),
            viewer_clearance_hash="0000000000000000",
        )


# ---------------------------------------------------------------------------
# 5. Typed 3-state ReadResult, unwrap_readable, sentinels, and Protocol
# ---------------------------------------------------------------------------


def test_read_result_three_states_and_unwrap_fail_closed() -> None:
    ref = ObjRef("git_plain", "default", "specs/EPIC_001/_cns/work/S1-01.md")
    meta = ArtifactMeta(ref=ref, scope_id=SCOPE_PUBLIC, size_bytes=5, version_token="v1", content_hash="h1")

    r_ok = Readable(
        ref=ref,
        content="hello",
        meta=meta,
        version_token="v1",
        content_hash="h1",
        scope_id=SCOPE_PUBLIC,
    )
    assert r_ok.read_state == "readable"
    assert r_ok.as_text() == "hello"
    assert r_ok.as_bytes() == b"hello"
    assert unwrap_readable(r_ok) is r_ok

    r_bytes = Readable(
        ref=ref,
        content=b"bytes",
        meta=meta,
        version_token="v1",
        content_hash="h1",
        scope_id=SCOPE_PUBLIC,
    )
    assert r_bytes.as_text() == "bytes"
    assert r_bytes.as_bytes() == b"bytes"

    r_locked = Locked(ref=ref, scope_id=SCOPE_LOCAL_PRIVATE, reason="missing_key", unlock_hint="cns unlock")
    assert r_locked.read_state == "locked"
    with pytest.raises(ArtifactLockedError) as locked_exc:
        unwrap_readable(r_locked)
    assert locked_exc.value.ref == ref
    assert locked_exc.value.unlock_hint == "cns unlock"

    r_redacted = Redacted(
        ref=ref,
        scope_id=SCOPE_REPO_PRIVATE,
        summary_meta={"id": "S1-01"},
        reason="insufficient_clearance",
    )
    assert r_redacted.read_state == "redacted"
    with pytest.raises(ArtifactRedactedError) as redacted_exc:
        unwrap_readable(r_redacted)
    assert redacted_exc.value.ref == ref
    assert redacted_exc.value.summary_meta == {"id": "S1-01"}


def test_sentinels_and_protocol_no_generic_delete() -> None:
    assert CREATE_IF_ABSENT != UNCONDITIONAL
    assert CREATE_IF_ABSENT != "CREATE_IF_ABSENT"
    assert UNCONDITIONAL != "UNCONDITIONAL"

    posix_store = _DummyStore("git_plain", posix_path_backed=True)
    sqlite_store = _DummyStore("sqlite_local", posix_path_backed=False)
    assert isinstance(posix_store, ArtifactStoreProvider)
    assert isinstance(sqlite_store, ArtifactStoreProvider)
    assert not hasattr(ArtifactStoreProvider, "delete")
    assert not hasattr(ArtifactStoreProvider, "unlink")

    validate_purge_trashed_only(
        actor="human_owner",
        reason="confirmed duplicate",
        gate_verdict=PURGE_ALLOWED_GATE_VERDICT,
    )
    with pytest.raises(ScopeViolationError):
        validate_purge_trashed_only(actor="agent", reason="cleanup", gate_verdict="deny_purge_human_only")
    with pytest.raises(ScopeViolationError):
        validate_purge_trashed_only(actor="", reason="cleanup", gate_verdict=PURGE_ALLOWED_GATE_VERDICT)

    # Confirm all expected exception classes inherit from StorageError
    for exc_cls in (
        ArtifactNotFoundError,
        ArtifactLockedError,
        ArtifactRedactedError,
        VersionConflictError,
        UnsupportedCapabilityError,
        ScopeViolationError,
        MountNotFoundError,
    ):
        assert issubclass(exc_cls, StorageError)


# ---------------------------------------------------------------------------
# 6. StoreRegistry and bidirectional Path <-> ObjRef shim
# ---------------------------------------------------------------------------


def test_store_registry_dual_read_cns_eos_mapping(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    eos_card = repo / "specs" / "EPIC_001" / "_eos" / "work" / "S1-01.md"
    eos_card.parent.mkdir(parents=True, exist_ok=True)
    eos_card.write_text("# legacy", encoding="utf-8")

    cns_card = repo / "specs" / "EPIC_002" / "_cns" / "work" / "S1-02.md"
    cns_card.parent.mkdir(parents=True, exist_ok=True)
    cns_card.write_text("# canonical", encoding="utf-8")

    reg = StoreRegistry.for_repo(repo)
    assert reg.list_mounts() == ("default",)

    # Existing _eos artifact preserved on read via either _eos or _cns path
    ref_from_eos = reg.to_ref(eos_card)
    ref_from_cns_alias = reg.to_ref("specs/EPIC_001/_cns/work/S1-01.md")
    assert ref_from_eos.uri == "cns://git_plain/default/specs/EPIC_001/_eos/work/S1-01.md"
    assert ref_from_cns_alias == ref_from_eos
    assert reg.to_local_path(ref_from_eos) == eos_card.resolve()

    # Unmigrated legacy _eos epic keeps new writes in _eos (no split-brain _cns dir!)
    new_legacy_write_ref = StoreRegistry.to_ref(
        "specs/EPIC_001/_eos/work/NEW_CARD.md",
        repo_root=repo,
        for_write=True,
    )
    assert new_legacy_write_ref.uri == "cns://git_plain/default/specs/EPIC_001/_eos/work/NEW_CARD.md"
    new_cns_alias_write = StoreRegistry.to_ref(
        "specs/EPIC_001/_cns/work/NEW_CARD.md",
        repo_root=repo,
        for_write=True,
    )
    assert new_cns_alias_write.uri == "cns://git_plain/default/specs/EPIC_001/_eos/work/NEW_CARD.md"
    assert not (repo / "specs" / "EPIC_001" / "_cns").exists()

    # to_local_path resolves canonical _cns ref to existing legacy _eos path
    assert reg.to_local_path(ObjRef.local("specs/EPIC_001/_cns/work/S1-01.md")) == eos_card.resolve()

    # Brand-new epic (neither _cns nor _eos exists) canonicalizes _eos -> _cns
    brand_new_ref = StoreRegistry.to_ref(
        "specs/EPIC_003/_eos/work/FIRST.md",
        repo_root=repo,
        for_write=True,
    )
    assert brand_new_ref.uri == "cns://git_plain/default/specs/EPIC_003/_cns/work/FIRST.md"

    # Existing _cns artifact stays canonical even if queried with legacy _eos path
    ref_cns = reg.to_ref("specs/EPIC_002/_eos/work/S1-02.md")
    assert ref_cns.uri == "cns://git_plain/default/specs/EPIC_002/_cns/work/S1-02.md"
    assert reg.to_local_path(ref_cns) == cns_card.resolve()

    # Unmigrated .eos-local repo state dir preserves .eos-local without creating .cns-local
    (repo / ".eos-local").mkdir(parents=True, exist_ok=True)
    state_ref = reg.to_ref(".cns-local/state.json", for_write=True)
    assert state_ref.uri == "cns://git_plain/default/.eos-local/state.json"


def test_store_registry_rejects_traversal_and_symlinks(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("secret", encoding="utf-8")

    reg = StoreRegistry.for_repo(repo)

    with pytest.raises(PathEscapeError):
        reg.to_ref("../outside.md")

    with pytest.raises(PathEscapeError):
        reg.to_ref(outside)

    link_file = repo / "specs" / "escape.md"
    link_file.parent.mkdir(parents=True)
    os.symlink(outside, link_file)
    with pytest.raises(PathEscapeError):
        reg.to_ref(link_file)

    link_dir = repo / "specs" / "symdir"
    os.symlink(tmp_path, link_dir)
    with pytest.raises(PathEscapeError):
        reg.to_ref("specs/symdir/outside.md")
    with pytest.raises(PathEscapeError):
        reg.to_local_path(ObjRef("git_plain", "default", "specs/symdir/outside.md"))

    # Unresolved root symlink alias (e.g. /var -> /private/var) + intra-repo symlink dir (P1-1)
    real_dir = repo / "specs" / "real_dir"
    real_dir.mkdir(parents=True, exist_ok=True)
    real_card = real_dir / "card.md"
    real_card.write_text("# real", encoding="utf-8")
    intra_sym = repo / "specs" / "intra_sym"
    os.symlink(real_dir, intra_sym)
    root_alias = tmp_path / "repo_alias"
    os.symlink(repo.resolve(), root_alias)

    # Normal file through root alias succeeds and resolves cleanly
    alias_ok = reg.to_ref(root_alias / "specs" / "real_dir" / "card.md")
    assert alias_ok.logical_key == "specs/real_dir/card.md"

    # Intra-repo symlink dir through root alias MUST still raise PathEscapeError
    with pytest.raises(PathEscapeError):
        reg.to_ref(root_alias / "specs" / "intra_sym" / "card.md")


def test_store_registry_non_posix_backend_returns_none_local_path(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    reg = StoreRegistry.for_repo(repo)

    sqlite_store = _DummyStore("sqlite_local", posix_path_backed=False)
    reg.register_mount("analytics", sqlite_store)

    with pytest.raises(StorageError):
        reg.register_mount("bad_non_posix", sqlite_store, root_path=repo)

    sql_ref = ObjRef("sqlite_local", "analytics", "cards/S1-01")
    assert reg.provider_for(sql_ref) is sqlite_store
    assert reg.get_mount_root("analytics") is None
    assert reg.to_local_path(sql_ref) is None

    with pytest.raises(MountNotFoundError):
        reg.to_local_path(ObjRef("sqlite_local", "missing_mount", "cards/S1-01"))

    with pytest.raises(MountNotFoundError):
        reg.provider_for(ObjRef("git_plain", "analytics", "cards/S1-01"))
