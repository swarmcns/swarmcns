"""Contract and zero-overhead CLI startup tests for GitPlainStore (S1-02)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import framework.cns_clients as cns_clients
import framework.cns_config as cns_config
import framework.cns_mcp as cns_mcp
import framework.cns_storage as cns_storage
import framework.cns_storage_git as cns_storage_git
from framework.cns_storage import (
    ArtifactLockedError,
    ArtifactMeta,
    ArtifactNotFoundError,
    ArtifactStoreProvider,
    CREATE_IF_ABSENT,
    DEFAULT_BACKEND,
    DEFAULT_MOUNT,
    Locked,
    MountNotFoundError,
    ObjRef,
    PURGE_ALLOWED_GATE_VERDICT,
    PathEscapeError,
    Readable,
    SCOPE_LOCAL_PRIVATE,
    SCOPE_PUBLIC,
    SCOPE_REPO_PRIVATE,
    ScopeViolationError,
    StorageError,
    StoreRegistry,
    UNCONDITIONAL,
    VersionConflictError,
    ViewerContext,
    unwrap_readable,
)
from framework.cns_storage_git import (
    GitPlainStore,
    clear_git_plain_store_cache,
    get_git_plain_store,
)


# ---------------------------------------------------------------------------
# 1. Protocol, Capabilities, Singleton Fast Path, and Zero-Overhead Imports
# ---------------------------------------------------------------------------


def test_git_plain_store_protocol_and_capabilities(tmp_path: Path) -> None:
    store = GitPlainStore(tmp_path)
    assert isinstance(store, ArtifactStoreProvider)
    assert not hasattr(store, "delete")
    assert not hasattr(store, "unlink")

    caps = store.capabilities()
    assert caps.backend_id == DEFAULT_BACKEND
    assert caps.posix_path_backed is True
    assert caps.supports_cas is True
    assert caps.supports_append_log is True
    assert caps.supports_blobs is True
    assert caps.supports_worktrees is True
    assert caps.supports_git_history is True
    assert caps.supports_locking is True
    assert caps.allow_plaintext_disk_index is True


def test_store_registry_fast_path_singleton_and_zero_overhead(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    clear_git_plain_store_cache()
    reg1 = StoreRegistry.for_repo(repo)
    reg2 = StoreRegistry.for_repo(repo)
    p1 = reg1.get_provider(DEFAULT_MOUNT)
    p2 = reg2.get_provider(DEFAULT_MOUNT)
    assert isinstance(p1, GitPlainStore)
    assert p1 is p2
    assert p1 is get_git_plain_store(repo)

    # Non-default storage config does not hijack into GitPlainStore fast path.
    reg_custom = StoreRegistry.for_repo(
        repo,
        config={"storage": {"default_backend": "sqlite_local"}},
    )
    assert not isinstance(reg_custom.get_provider(DEFAULT_MOUNT), GitPlainStore)

    # Fresh subprocess check: zero sqlite3, importlib.metadata, or yaml on StoreRegistry.for_repo()
    code = "\n".join(
        [
            "import sys",
            "import framework.cns_storage as s",
            f"reg = s.StoreRegistry.for_repo({str(repo)!r})",
            "prov = reg.get_provider('default')",
            "assert prov.capabilities().backend_id == 'git_plain'",
            "assert 'sqlite3' not in sys.modules, 'sqlite3 leaked'",
            "assert 'importlib.metadata' not in sys.modules, 'importlib.metadata leaked'",
            "assert 'yaml' not in sys.modules, 'yaml leaked'",
            "print('FAST_PATH_ZERO_OVERHEAD_OK')",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "FAST_PATH_ZERO_OVERHEAD_OK" in proc.stdout
    # Zero extra lockfiles created in repo
    assert list(repo.iterdir()) == []


# ---------------------------------------------------------------------------
# 2. CAS Write/Read/Stat, Content-Hashed Version Tokens, and Coarse Mtime
# ---------------------------------------------------------------------------


def test_write_cas_content_hashed_version_token_and_coarse_mtime(tmp_path: Path) -> None:
    store = GitPlainStore(tmp_path)
    viewer = ViewerContext.local_cli()
    ref = ObjRef.local("specs/EPIC_001/_cns/work/S1-02.md")

    # Missing read / stat
    with pytest.raises(ArtifactNotFoundError):
        store.read(ref, viewer=viewer)
    assert store.stat(ref, viewer=viewer) is None

    # Create if absent
    w1 = store.write_cas(
        ref,
        "alpha\n",
        expected_version=CREATE_IF_ABSENT,
        scope_id=SCOPE_REPO_PRIVATE,
    )
    assert w1.created is True
    assert w1.previous_version_token is None
    assert w1.local_path == (tmp_path / "specs/EPIC_001/_cns/work/S1-02.md").resolve()

    # Second CREATE_IF_ABSENT fails
    with pytest.raises(VersionConflictError):
        store.write_cas(
            ref,
            "beta\n",
            expected_version=CREATE_IF_ABSENT,
            scope_id=SCOPE_REPO_PRIVATE,
        )

    # Read back & verify exact mtime_ns:size:sha256[:16] token format
    r1 = unwrap_readable(store.read(ref, viewer=viewer))
    assert r1.as_text() == "alpha\n"
    assert r1.version_token == w1.version_token
    st = w1.local_path.stat()
    expected_sha = hashlib.sha256(b"alpha\n").hexdigest()
    assert r1.content_hash == expected_sha
    assert r1.version_token == f"{st.st_mtime_ns}:{st.st_size}:{expected_sha[:16]}"

    # Simulate coarse filesystem mtime granularity: overwrite with same byte length and identical mtime_ns
    fixed_ns = st.st_mtime_ns
    w2 = store.write_cas(
        ref,
        "bravo\n",  # exact same byte length (6 bytes) as "alpha\n"
        expected_version=w1.version_token,
        scope_id=SCOPE_REPO_PRIVATE,
    )
    os.utime(w2.local_path, ns=(fixed_ns, fixed_ns))
    r2 = unwrap_readable(store.read(ref, viewer=viewer))
    assert r2.version_token != w1.version_token
    assert r2.version_token.startswith(f"{fixed_ns}:6:")

    # Stale token from w1 must still fail even when mtime_ns and size match!
    with pytest.raises(VersionConflictError):
        store.write_cas(
            ref,
            "charl\n",
            expected_version=w1.version_token,
            scope_id=SCOPE_REPO_PRIVATE,
        )

    # UNCONDITIONAL succeeds regardless of version
    w3 = store.write_cas(
        ref,
        "delta\n",
        expected_version=UNCONDITIONAL,
        scope_id=SCOPE_REPO_PRIVATE,
    )
    assert w3.created is False
    assert unwrap_readable(store.read(ref, viewer=viewer)).as_text() == "delta\n"

    # Non-existent artifact with explicit version fails CAS
    missing_ref = ObjRef.local("specs/EPIC_001/_cns/work/MISSING.md")
    with pytest.raises(VersionConflictError):
        store.write_cas(
            missing_ref,
            "nope",
            expected_version="123:4:deadbeef",
            scope_id=SCOPE_REPO_PRIVATE,
        )


# ---------------------------------------------------------------------------
# 3. Fail-Closed Viewer Clearance, 3-State Reads, and Front-Matter Scopes
# ---------------------------------------------------------------------------


def test_viewer_clearance_fail_closed_locked_and_list_refs(tmp_path: Path) -> None:
    store = GitPlainStore(tmp_path)
    pub_viewer = ViewerContext.public_only()
    cli_viewer = ViewerContext.local_cli()

    pub_ref = ObjRef.local("docs/PUBLIC.md")
    repo_priv_ref = ObjRef.local("specs/EPIC_001/_cns/work/TEAM.md")
    local_priv_ref = ObjRef.local(".cns-local/SECRET.md")

    store.write_cas(pub_ref, "# public", expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_PUBLIC)
    store.write_cas(repo_priv_ref, "# team", expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_REPO_PRIVATE)
    store.write_cas(local_priv_ref, "# secret", expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_LOCAL_PRIVATE)

    # Public viewer reads public, gets Locked (never "") for private
    assert unwrap_readable(store.read(pub_ref, viewer=pub_viewer)).as_text() == "# public"

    for priv_ref, expected_scope in (
        (repo_priv_ref, SCOPE_REPO_PRIVATE),
        (local_priv_ref, SCOPE_LOCAL_PRIVATE),
    ):
        res = store.read(priv_ref, viewer=pub_viewer)
        assert isinstance(res, Locked)
        assert res.read_state == "locked"
        assert res.scope_id == expected_scope
        with pytest.raises(ArtifactLockedError):
            unwrap_readable(res)

        st_res = store.stat(priv_ref, viewer=pub_viewer)
        assert isinstance(st_res, Locked)

    # Local CLI viewer reads all three
    st_meta = store.stat(local_priv_ref, viewer=cli_viewer)
    assert isinstance(st_meta, ArtifactMeta)
    assert st_meta.scope_id == SCOPE_LOCAL_PRIVATE
    assert unwrap_readable(store.read(local_priv_ref, viewer=cli_viewer)).as_text() == "# secret"

    # list_refs filters out uncleared scopes (zero existence/filename disclosure)
    pub_listed = store.list_refs("", viewer=pub_viewer, recursive=True)
    assert [e.ref.logical_key for e in pub_listed] == ["docs/PUBLIC.md"]

    cli_listed = store.list_refs("", viewer=cli_viewer, recursive=True)
    assert [e.ref.logical_key for e in cli_listed] == [
        ".cns-local/SECRET.md",
        "docs/PUBLIC.md",
        "specs/EPIC_001/_cns/work/TEAM.md",
    ]

    # Front-matter scope inference on pre-existing markdown file without in-memory write
    pre_card = tmp_path / "specs/EPIC_001/_cns/work/PRE_PRIV.md"
    pre_card.parent.mkdir(parents=True, exist_ok=True)
    pre_card.write_text("---\nid: PRE_PRIV\nvisibility: private\n---\n# Secret\n", encoding="utf-8")
    fresh_store = GitPlainStore(tmp_path)
    pre_res = fresh_store.read(ObjRef.local("specs/EPIC_001/_cns/work/PRE_PRIV.md"), viewer=pub_viewer)
    assert isinstance(pre_res, Locked)
    assert pre_res.scope_id == SCOPE_LOCAL_PRIVATE


def test_max_bytes_enforcement(tmp_path: Path) -> None:
    store = GitPlainStore(tmp_path)
    viewer = ViewerContext.local_cli()
    ref = ObjRef.local("docs/BIG.md")
    store.write_cas(ref, "x" * 200, expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_PUBLIC)
    with pytest.raises(StorageError):
        store.read(ref, viewer=viewer, max_bytes=50)
    assert unwrap_readable(store.read(ref, viewer=viewer, max_bytes=200)).as_text() == "x" * 200


# ---------------------------------------------------------------------------
# 4. _cns / _eos Dual-Read and Confinement
# ---------------------------------------------------------------------------


def test_dual_read_cns_eos_and_symlink_confinement(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    eos_card = repo / "specs/EPIC_001/_eos/work/LEGACY.md"
    eos_card.parent.mkdir(parents=True, exist_ok=True)
    eos_card.write_text("legacy content", encoding="utf-8")

    store = GitPlainStore(repo)
    viewer = ViewerContext.local_cli()

    # Read legacy _eos artifact via canonical _cns key
    res = unwrap_readable(store.read(ObjRef.local("specs/EPIC_001/_cns/work/LEGACY.md"), viewer=viewer))
    assert res.as_text() == "legacy content"
    assert res.ref.logical_key == "specs/EPIC_001/_eos/work/LEGACY.md"
    assert res.legacy_path == eos_card.resolve()

    # list_refs via _cns prefix also resolves legacy _eos dir
    listed = store.list_refs("specs/EPIC_001/_cns/work", viewer=viewer)
    assert [e.ref.logical_key for e in listed] == ["specs/EPIC_001/_eos/work/LEGACY.md"]

    # New write targeting _eos canonicalizes to _cns
    written = store.write_cas(
        ObjRef.local("specs/EPIC_001/_eos/work/NEW_CARD.md"),
        "canonical content",
        expected_version=CREATE_IF_ABSENT,
        scope_id=SCOPE_REPO_PRIVATE,
    )
    assert written.ref.logical_key == "specs/EPIC_001/_cns/work/NEW_CARD.md"
    assert (repo / "specs/EPIC_001/_cns/work/NEW_CARD.md").is_file()
    assert not (repo / "specs/EPIC_001/_eos/work/NEW_CARD.md").exists()

    # Symlink and mount mismatch rejections
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    sym = repo / "specs/escape.md"
    os.symlink(outside, sym)
    with pytest.raises(PathEscapeError):
        store.read(ObjRef.local("specs/escape.md"), viewer=viewer)

    with pytest.raises(MountNotFoundError):
        store.read(ObjRef("sqlite_local", "default", "docs/A.md"), viewer=viewer)
    with pytest.raises(MountNotFoundError):
        store.read(ObjRef("git_plain", "other_mount", "docs/A.md"), viewer=viewer)


# ---------------------------------------------------------------------------
# 5. append_record, transition_bucket, Blobs, and purge_trashed_only
# ---------------------------------------------------------------------------


def test_append_record_with_idempotency_deduplication(tmp_path: Path) -> None:
    store = GitPlainStore(tmp_path)
    viewer = ViewerContext.local_cli()
    ev_ref = ObjRef.local(".cns-board/events.jsonl")

    a1 = store.append_record(
        ev_ref,
        {"event": "card_freed", "card_id": "S1-01", "idempotency_key": "k1"},
        idempotency_key="k1",
        scope_id=SCOPE_LOCAL_PRIVATE,
    )
    assert a1.seq == 1
    assert a1.deduplicated is False

    # Duplicate key returns deduplicated=True and does not append
    a1_dup = store.append_record(
        ev_ref,
        {"event": "card_freed", "card_id": "S1-01", "idempotency_key": "k1"},
        idempotency_key="k1",
        scope_id=SCOPE_LOCAL_PRIVATE,
    )
    assert a1_dup.deduplicated is True
    assert a1_dup.seq == 1

    # Even a fresh GitPlainStore instance detects JSONL idempotency_key on disk
    fresh = GitPlainStore(tmp_path)
    a1_fresh_dup = fresh.append_record(
        ev_ref,
        {"event": "card_freed", "card_id": "S1-01", "idempotency_key": "k1"},
        idempotency_key="k1",
        scope_id=SCOPE_LOCAL_PRIVATE,
    )
    assert a1_fresh_dup.deduplicated is True

    a2 = store.append_record(
        ev_ref,
        {"event": "card_done", "card_id": "S1-02"},
        idempotency_key="k2",
        scope_id=SCOPE_LOCAL_PRIVATE,
    )
    assert a2.seq == 2
    assert a2.deduplicated is False

    raw = unwrap_readable(store.read(ev_ref, viewer=viewer)).as_text()
    assert len(raw.splitlines()) == 2


def test_transition_bucket_blobs_and_purge_trashed_only(tmp_path: Path) -> None:
    store = GitPlainStore(tmp_path)
    viewer = ViewerContext.local_cli()

    work_ref = ObjRef.local("specs/EPIC_001/_cns/work/CARD.md")
    trash_ref = ObjRef.local("specs/EPIC_001/_cns/trash/CARD.md")
    w = store.write_cas(work_ref, "status: todo\n", expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_REPO_PRIVATE)

    # CAS mismatch on transition fails
    with pytest.raises(VersionConflictError):
        store.transition_bucket(
            work_ref,
            trash_ref,
            "status: dropped\n",
            expected_src_version="bad:version:token",
            scope_id=SCOPE_REPO_PRIVATE,
        )

    # Valid transition moves atomically
    tr = store.transition_bucket(
        work_ref,
        trash_ref,
        "status: dropped\n",
        expected_src_version=w.version_token,
        scope_id=SCOPE_REPO_PRIVATE,
    )
    assert tr.local_path == (tmp_path / "specs/EPIC_001/_cns/trash/CARD.md").resolve()
    with pytest.raises(ArtifactNotFoundError):
        store.read(work_ref, viewer=viewer)
    assert unwrap_readable(store.read(trash_ref, viewer=viewer)).as_text() == "status: dropped\n"

    # purge_trashed_only refuses non-trashed paths and non-human gate verdicts
    other_ref = ObjRef.local("specs/EPIC_001/_cns/work/KEEP.md")
    store.write_cas(other_ref, "keep", expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_REPO_PRIVATE)
    with pytest.raises(ScopeViolationError):
        store.purge_trashed_only(
            other_ref,
            actor="human_owner",
            reason="cleanup",
            gate_verdict=PURGE_ALLOWED_GATE_VERDICT,
        )
    with pytest.raises(ScopeViolationError):
        store.purge_trashed_only(
            trash_ref,
            actor="agent",
            reason="cleanup",
            gate_verdict="deny_purge_human_only",
        )

    # Valid human-gated trash purge removes only the trashed artifact
    store.purge_trashed_only(
        trash_ref,
        actor="human_owner",
        reason="confirmed obsolete",
        gate_verdict=PURGE_ALLOWED_GATE_VERDICT,
    )
    with pytest.raises(ArtifactNotFoundError):
        store.read(trash_ref, viewer=viewer)

    # Binary blobs
    blob_ref = ObjRef.local(".cns-local/blobs/sample.bin")
    payload = b"\x00\x01\xffbinary-blob\xfe"
    bw = store.write_blob(blob_ref, payload, expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_LOCAL_PRIVATE)
    br = unwrap_readable(store.read_blob(blob_ref, viewer=viewer))
    assert br.content == payload
    assert br.meta.is_binary is True
    assert br.version_token == bw.version_token


# ---------------------------------------------------------------------------
# 6. Zero-Overhead CLI Startup Fixes (Leaks 1, 2, 3)
# ---------------------------------------------------------------------------


def test_mcp_constants_synced_without_importing_cns_mcp() -> None:
    assert cns_mcp.VALID_MCP_PROFILES == cns_config.VALID_MCP_PROFILES
    assert cns_mcp.VALID_MCP_CLIENTS == cns_clients.VALID_MCP_CLIENTS
    assert tuple(cns_mcp.MCP_CLIENT_SPECS.keys()) == cns_clients.VALID_MCP_CLIENTS


@pytest.mark.parametrize("subcmd", ["status", "ready"])
def test_cli_status_and_ready_zero_sqlite_zero_entry_points_zero_mcp(subcmd: str) -> None:
    code = "\n".join(
        [
            "import importlib.metadata as im",
            "import sys",
            "calls = 0",
            "orig_ep = im.entry_points",
            "def counted_ep(*a, **kw):",
            "    global calls",
            "    calls += 1",
            "    return orig_ep(*a, **kw)",
            "im.entry_points = counted_ep",
            "sys.path.insert(0, 'framework')",
            "import epic",
            f"rc = epic.main([{subcmd!r}, '--epic', 'examples/EPIC_001_DEM'])",
            "assert rc == 0, f'unexpected exit code {rc}'",
            "assert 'sqlite3' not in sys.modules, 'sqlite3 leaked at startup'",
            "assert 'cns_mcp' not in sys.modules, 'cns_mcp leaked at startup'",
            "assert 'cns_extensions' not in sys.modules, 'cns_extensions leaked at startup'",
            "assert calls == 0, f'entry_points() called {calls} times'",
            "print('CLI_ZERO_OVERHEAD_OK')",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "CLI_ZERO_OVERHEAD_OK" in proc.stdout


def test_build_parser_argv_skip_and_opt_in_compatibility(tmp_path: Path) -> None:
    import cns_extensions
    import epic as epic_mod

    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns/cns_repo_config.yaml").write_text("streams:\n  default: {}\n", encoding="utf-8")

    # _argv=["status"] skips entry_points when no programmatic extensions and no opt-in
    cns_extensions.clear_registered_extensions()
    calls = 0
    orig_has = cns_extensions.has_installed_extensions

    def _spy_has(*, refresh: bool = False) -> bool:
        nonlocal calls
        calls += 1
        return orig_has(refresh=refresh)

    cns_extensions.has_installed_extensions = _spy_has  # type: ignore[assignment]
    try:
        p_fast = epic_mod.build_parser(_pre_repo_root=repo, _argv=["status"])
        assert p_fast.parse_args(["status", "--epic", "x"]).cmd == "status"
        assert calls == 0

        # --help still scans extensions
        epic_mod.build_parser(_pre_repo_root=repo, _argv=["--help"])
        assert calls == 1

        # Unknown subcommand still scans extensions
        epic_mod.build_parser(_pre_repo_root=repo, _argv=["custom-ext-cmd"])
        assert calls == 2

        # _argv=None callers stay 100% compatible
        epic_mod.build_parser(_pre_repo_root=repo)
        assert calls == 3

        # extensions.enabled: true in repo config still scans extensions
        (repo / "cns/cns_repo_config.yaml").write_text(
            "extensions:\n  enabled: true\n",
            encoding="utf-8",
        )
        epic_mod.build_parser(_pre_repo_root=repo, _argv=["status"])
        assert calls == 4
    finally:
        cns_extensions.has_installed_extensions = orig_has  # type: ignore[assignment]
        cns_extensions.clear_registered_extensions()
