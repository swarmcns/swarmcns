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

    # Unmigrated legacy _eos epic keeps new writes in _eos (no split-brain _cns dir!)
    written = store.write_cas(
        ObjRef.local("specs/EPIC_001/_eos/work/NEW_CARD.md"),
        "legacy epic new card",
        expected_version=CREATE_IF_ABSENT,
        scope_id=SCOPE_REPO_PRIVATE,
    )
    assert written.ref.logical_key == "specs/EPIC_001/_eos/work/NEW_CARD.md"
    assert (repo / "specs/EPIC_001/_eos/work/NEW_CARD.md").is_file()
    assert not (repo / "specs/EPIC_001/_cns").exists()

    # CAS overwrite and append_record via canonical _cns ref stay inside legacy _eos
    legacy_existing = unwrap_readable(
        store.read(ObjRef.local("specs/EPIC_001/_cns/work/LEGACY.md"), viewer=viewer)
    )
    updated_legacy = store.write_cas(
        ObjRef.local("specs/EPIC_001/_cns/work/LEGACY.md"),
        "updated legacy content",
        expected_version=legacy_existing.version_token,
        scope_id=SCOPE_REPO_PRIVATE,
    )
    assert updated_legacy.ref.logical_key == "specs/EPIC_001/_eos/work/LEGACY.md"
    assert eos_card.read_text(encoding="utf-8") == "updated legacy content"

    appended_legacy = store.append_record(
        ObjRef.local("specs/EPIC_001/_cns/DECISIONS.md"),
        "- decision 1",
        scope_id=SCOPE_REPO_PRIVATE,
    )
    assert appended_legacy.ref.logical_key == "specs/EPIC_001/_eos/DECISIONS.md"
    assert (repo / "specs/EPIC_001/_eos/DECISIONS.md").is_file()
    assert not (repo / "specs/EPIC_001/_cns").exists()

    # StoreRegistry.to_local_path agrees with GitPlainStore.read()
    reg = StoreRegistry.for_repo(repo)
    assert reg.to_local_path(ObjRef.local("specs/EPIC_001/_cns/work/LEGACY.md")) == eos_card.resolve()

    # Brand-new epic (neither _cns nor _eos exists) canonicalizes _eos -> _cns
    brand_new = store.write_cas(
        ObjRef.local("specs/EPIC_002/_eos/work/FIRST.md"),
        "canonical content",
        expected_version=CREATE_IF_ABSENT,
        scope_id=SCOPE_REPO_PRIVATE,
    )
    assert brand_new.ref.logical_key == "specs/EPIC_002/_cns/work/FIRST.md"
    assert (repo / "specs/EPIC_002/_cns/work/FIRST.md").is_file()
    assert not (repo / "specs/EPIC_002/_eos").exists()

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

        # storage.plugins / default_backend / backend / extensions.storage_plugins opt-ins (P2-2)
        for idx, cfg_yaml in enumerate(
            [
                "storage:\n  plugins:\n    - my_plugin\n",
                "storage:\n  default_backend: sqlite_local\n",
                "storage:\n  backend: sqlite_local\n",
                "extensions:\n  storage_plugins:\n    - my_store\n",
            ],
            start=5,
        ):
            (repo / "cns/cns_repo_config.yaml").write_text(cfg_yaml, encoding="utf-8")
            assert epic_mod._repo_declares_storage_or_extensions(repo) is True
            epic_mod.build_parser(_pre_repo_root=repo, _argv=["status"])
            assert calls == idx

        # Default git_plain storage config preserves zero-overhead fast path
        (repo / "cns/cns_repo_config.yaml").write_text(
            "storage:\n  default_backend: git_plain\n  backend: git_plain\n",
            encoding="utf-8",
        )
        assert epic_mod._repo_declares_storage_or_extensions(repo) is False
        epic_mod.build_parser(_pre_repo_root=repo, _argv=["status"])
        assert calls == 8
    finally:
        cns_extensions.has_installed_extensions = orig_has  # type: ignore[assignment]
        cns_extensions.clear_registered_extensions()


# ---------------------------------------------------------------------------
# 7. Durable Scope Sidecar & Mode Tightening (P0-2)
# ---------------------------------------------------------------------------


def test_durable_scope_sidecar_cross_process_and_mode_tightening(tmp_path: Path) -> None:
    import stat as stat_mod

    repo = tmp_path / "repo"
    repo.mkdir()
    store_a = GitPlainStore(repo)
    cli_viewer = ViewerContext.local_cli()
    pub_viewer = ViewerContext.public_only()
    tenant_viewer = ViewerContext.create("acme", visible={"tenant:acme"})
    mount_viewer = ViewerContext.create("client_a", visible={"mount:client_a"})

    # Default-scope write (public on mount="default") does NOT lazily create a scope sidecar
    default_ref = ObjRef.local("specs/EPIC_001/_cns/work/DEFAULT.md")
    store_a.write_cas(default_ref, "# default", expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_PUBLIC)
    sidecar = repo / ".cns-local" / "storage_scopes_default.json"
    assert not sidecar.exists()

    # Non-default scopes persist to 0o600 sidecar
    repo_priv_ref = ObjRef.local("specs/EPIC_001/_cns/work/TEAM_ONLY.md")
    store_a.write_cas(repo_priv_ref, "# team only", expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_REPO_PRIVATE)
    tenant_ref = ObjRef.local("data/acme.json")
    mount_ref = ObjRef.local("data/client_a.bin")
    priv_ref = ObjRef.local("data/secret.jsonl")
    pub_ref = ObjRef.local("docs/PUBLIC.md")
    fm_override_ref = ObjRef.local("docs/FM_OVERRIDE.md")

    store_a.write_cas(tenant_ref, '{"k":"v"}', expected_version=CREATE_IF_ABSENT, scope_id="tenant:acme")
    store_a.write_blob(mount_ref, b"\x01\x02", expected_version=CREATE_IF_ABSENT, scope_id="mount:client_a")
    store_a.append_record(priv_ref, {"s": "secret"}, scope_id=SCOPE_LOCAL_PRIVATE)
    store_a.write_cas(pub_ref, "# public no fm", expected_version=CREATE_IF_ABSENT, scope_id=SCOPE_PUBLIC)
    store_a.write_cas(
        fm_override_ref,
        "---\nvisibility: public\n---\n# actually tenant\n",
        expected_version=CREATE_IF_ABSENT,
        scope_id="tenant:acme",
    )

    assert sidecar.is_file()
    assert stat_mod.S_IMODE(sidecar.stat().st_mode) == 0o600

    # Fresh GitPlainStore (simulating new process) preserves every scope without downgrade
    store_b = GitPlainStore(repo)
    res_tenant = store_b.read(tenant_ref, viewer=cli_viewer)
    assert isinstance(res_tenant, Locked) and res_tenant.scope_id == "tenant:acme"
    assert unwrap_readable(store_b.read(tenant_ref, viewer=tenant_viewer)).as_text() == '{"k":"v"}'

    res_mount = store_b.read_blob(mount_ref, viewer=cli_viewer)
    assert isinstance(res_mount, Locked) and res_mount.scope_id == "mount:client_a"
    assert unwrap_readable(store_b.read_blob(mount_ref, viewer=mount_viewer)).content == b"\x01\x02"

    res_priv = store_b.read(priv_ref, viewer=pub_viewer)
    assert isinstance(res_priv, Locked) and res_priv.scope_id == SCOPE_LOCAL_PRIVATE
    assert stat_mod.S_IMODE((repo / "data/secret.jsonl").stat().st_mode) == 0o600

    # Explicit public without front matter remains readable to public_only() after restart
    assert unwrap_readable(store_b.read(pub_ref, viewer=pub_viewer)).as_text() == "# public no fm"

    # Explicit isolated scope overrides contradictory public front matter after restart
    res_fm = store_b.read(fm_override_ref, viewer=pub_viewer)
    assert isinstance(res_fm, Locked) and res_fm.scope_id == "tenant:acme"

    # Cross-instance cache invalidation: store_a updates scope, store_b sees it immediately
    store_a.write_cas(
        ObjRef.local("data/live_update.json"),
        "{}",
        expected_version=CREATE_IF_ABSENT,
        scope_id="tenant:acme",
    )
    res_live = store_b.read(ObjRef.local("data/live_update.json"), viewer=cli_viewer)
    assert isinstance(res_live, Locked) and res_live.scope_id == "tenant:acme"

    # Sidecar itself is excluded from list_refs
    cli_keys = [e.ref.logical_key for e in store_b.list_refs("", viewer=cli_viewer)]
    assert ".cns-local/storage_scopes_default.json" not in cli_keys

    # Existing 0o644 file upgraded to local_private tightens mode to 0o600 in write_cas, write_blob, append_record
    up_cas = repo / "data/upgrade_cas.txt"
    up_cas.write_text("public\n", encoding="utf-8")
    os.chmod(up_cas, 0o644)
    store_b.write_cas(
        ObjRef.local("data/upgrade_cas.txt"),
        "private\n",
        expected_version=UNCONDITIONAL,
        scope_id=SCOPE_LOCAL_PRIVATE,
    )
    assert stat_mod.S_IMODE(up_cas.stat().st_mode) == 0o600

    up_blob = repo / "data/upgrade_blob.bin"
    up_blob.write_bytes(b"pub")
    os.chmod(up_blob, 0o644)
    store_b.write_blob(
        ObjRef.local("data/upgrade_blob.bin"),
        b"priv",
        expected_version=UNCONDITIONAL,
        scope_id=SCOPE_LOCAL_PRIVATE,
    )
    assert stat_mod.S_IMODE(up_blob.stat().st_mode) == 0o600

    up_app = repo / "data/upgrade_app.jsonl"
    up_app.write_text('{"a":1}\n', encoding="utf-8")
    os.chmod(up_app, 0o644)
    store_b.append_record(
        ObjRef.local("data/upgrade_app.jsonl"),
        {"b": 2},
        scope_id=SCOPE_LOCAL_PRIVATE,
    )
    assert stat_mod.S_IMODE(up_app.stat().st_mode) == 0o600

    # Corrupt sidecar fails loudly (never silently downgrades scopes to default)
    corrupt_repo = tmp_path / "corrupt_repo"
    (corrupt_repo / ".cns-local").mkdir(parents=True)
    (corrupt_repo / "data").mkdir(parents=True)
    (corrupt_repo / "data/item.json").write_text("{}", encoding="utf-8")
    (corrupt_repo / ".cns-local/storage_scopes_default.json").write_text("{not-json", encoding="utf-8")
    corrupt_store = GitPlainStore(corrupt_repo)
    with pytest.raises(StorageError):
        corrupt_store.read(ObjRef.local("data/item.json"), viewer=pub_viewer)

    # Fresh subprocess verification across real process restart
    sub_code = "\n".join(
        [
            "import framework.cns_storage as s",
            "from framework.cns_storage_git import GitPlainStore",
            f"st = GitPlainStore({str(repo)!r})",
            "r = st.read(s.ObjRef.local('data/acme.json'), viewer=s.ViewerContext.local_cli())",
            "assert isinstance(r, s.Locked) and r.scope_id == 'tenant:acme', f'got {r!r}'",
            "p = st.read(s.ObjRef.local('docs/PUBLIC.md'), viewer=s.ViewerContext.public_only())",
            "assert isinstance(p, s.Readable), f'got {p!r}'",
            "print('CROSS_PROCESS_SCOPE_OK')",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-c", sub_code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "CROSS_PROCESS_SCOPE_OK" in proc.stdout


def test_native_front_matter_scope_skips_sidecar_and_clears_stale_override(tmp_path: Path) -> None:
    import json

    repo = tmp_path / "fm_repo"
    repo.mkdir()
    store = GitPlainStore(repo)
    sidecar = repo / ".cns-local" / "storage_scopes_default.json"

    # Writing Markdown cards whose front matter already encodes visibility: public / local_private
    # MUST NOT create a redundant scope sidecar file.
    pub_ref = ObjRef.local("specs/EPIC_001/_cns/work/PUB-1.md")
    priv_ref = ObjRef.local("specs/EPIC_001/_cns/work/PRV-1.md")
    store.write_cas(
        pub_ref,
        "---\nid: PUB-1\nvisibility: public\n---\n# Public card\n",
        expected_version=CREATE_IF_ABSENT,
        scope_id=SCOPE_PUBLIC,
    )
    store.write_cas(
        priv_ref,
        "---\nid: PRV-1\nvisibility: local_private\n---\n# Local private card\n",
        expected_version=CREATE_IF_ABSENT,
        scope_id=SCOPE_LOCAL_PRIVATE,
    )
    assert not sidecar.exists()

    pub_res = store.read(pub_ref, viewer=ViewerContext.public_only())
    assert isinstance(pub_res, Readable)
    export_res = store.read(pub_ref, viewer=ViewerContext.for_static_export())
    assert isinstance(export_res, Readable)
    priv_res = store.read(priv_ref, viewer=ViewerContext.public_only())
    assert isinstance(priv_res, Locked) and priv_res.scope_id == SCOPE_LOCAL_PRIVATE

    # If a stale override existed in sidecar, rewriting with matching native front-matter scope clears it.
    store.write_cas(
        pub_ref,
        "---\nid: PUB-1\nvisibility: public\n---\n# Overridden\n",
        expected_version=UNCONDITIONAL,
        scope_id=SCOPE_REPO_PRIVATE,
    )
    assert sidecar.is_file()
    store.write_cas(
        pub_ref,
        "---\nid: PUB-1\nvisibility: public\n---\n# Back to public\n",
        expected_version=UNCONDITIONAL,
        scope_id=SCOPE_PUBLIC,
    )
    assert "specs/EPIC_001/_cns/work/PUB-1.md" not in json.loads(sidecar.read_text(encoding="utf-8"))["scopes"]


def test_read_local_path_bounded_special_chars_and_truncation(tmp_path: Path) -> None:
    from framework.cns_storage import ArtifactLockedError, PathEscapeError

    repo = tmp_path / "bounded_repo"
    (repo / "docs").mkdir(parents=True)
    store = GitPlainStore(repo)

    special = repo / "docs" / "Notes (2026) @team+v1.md"
    special.write_text("---\nvisibility: public\n---\n" + ("A" * 200), encoding="utf-8")

    raw, truncated = store.read_local_path_bounded(
        special, viewer=ViewerContext.public_only(), max_bytes=64
    )
    assert truncated is True
    assert len(raw) == 64

    # Private special-filename file still fails closed for public_only viewer.
    priv_special = repo / "docs" / "Secret (2026) @team.md"
    priv_special.write_text("---\nvisibility: local_private\n---\nsecret body", encoding="utf-8")
    with pytest.raises(ArtifactLockedError):
        store.read_local_path_bounded(
            priv_special, viewer=ViewerContext.public_only(), max_bytes=16
        )

    # Symlink escape inside repo_root is rejected.
    outside = tmp_path / "outside.md"
    outside.write_text("outside", encoding="utf-8")
    sym = repo / "docs" / "sym (2026).md"
    sym.symlink_to(outside)
    with pytest.raises(PathEscapeError):
        store.read_local_path_bounded(sym, viewer=ViewerContext.local_cli(), max_bytes=64)


def test_p0_3_front_matter_precedence_and_mount_floor(tmp_path: Path) -> None:
    import json

    repo = tmp_path / "prec_repo"
    (repo / "specs/EPIC_001/_cns/work").mkdir(parents=True)
    (repo / ".cns-local").mkdir(parents=True)

    # P1-2: Unmarked tracked file on default mount defaults to public;
    # explicit default_scope is honored; non-default mount_id defaults to repo_private.
    unmarked = repo / "specs/EPIC_001/_cns/work/UNMARKED.md"
    unmarked.write_text("---\nid: UNMARKED\nstatus: todo\n---\n# Unmarked\n", encoding="utf-8")
    default_store = GitPlainStore(repo)
    assert unwrap_readable(
        default_store.read(ObjRef.local("specs/EPIC_001/_cns/work/UNMARKED.md"), viewer=ViewerContext.public_only())
    ).scope_id == SCOPE_PUBLIC

    explicit_rp_store = GitPlainStore(repo, default_scope=SCOPE_REPO_PRIVATE)
    rp_res = explicit_rp_store.read(
        ObjRef.local("specs/EPIC_001/_cns/work/UNMARKED.md"), viewer=ViewerContext.public_only()
    )
    assert isinstance(rp_res, Locked) and rp_res.scope_id == SCOPE_REPO_PRIVATE

    other_mount_store = GitPlainStore(repo, mount_id="secondary")
    sec_res = other_mount_store.read(
        ObjRef("git_plain", "secondary", "specs/EPIC_001/_cns/work/UNMARKED.md"),
        viewer=ViewerContext.public_only(),
    )
    assert isinstance(sec_res, Locked) and sec_res.scope_id == SCOPE_REPO_PRIVATE

    # P0-3: Full front-matter scan & deterministic precedence regardless of line order.
    cases = [
        (
            "pub_then_mount.md",
            '---\nvisibility: public # comment\nscope_id: "mount:client_a" # owner\n---\n# A\n',
            "mount:client_a",
        ),
        (
            "mount_then_pub.md",
            '---\nscope_id: "mount:client_a"\nvisibility: public\n---\n# B\n',
            "mount:client_a",
        ),
        (
            "pub_then_local_priv.md",
            '---\nvisibility: public\nscope_id: "local_private"\n---\n# C\n',
            SCOPE_LOCAL_PRIVATE,
        ),
        (
            "pub_then_invalid_scope.md",
            '---\nvisibility: public\nscope_id: "bogus invalid!!"\n---\n# D\n',
            SCOPE_LOCAL_PRIVATE,
        ),
        (
            "pub_then_private_true.md",
            "---\nvisibility: public\nprivate: true\n---\n# E\n",
            SCOPE_LOCAL_PRIVATE,
        ),
        (
            "pub_then_repo_priv.md",
            "---\nvisibility: public\nvisibility: repo_private\n---\n# F\n",
            SCOPE_REPO_PRIVATE,
        ),
        (
            "conflict_dup_scope.md",
            '---\nscope_id: "mount:client_a"\nscope_id: "mount:client_b"\n---\n# G\n',
            SCOPE_LOCAL_PRIVATE,
        ),
        (
            "null_scope_falls_through.md",
            "---\nvisibility: public\nscope_id: null\n---\n# H\n",
            SCOPE_PUBLIC,
        ),
    ]
    pub_v = ViewerContext.public_only()
    cli_v = ViewerContext.local_cli()
    client_a_v = ViewerContext.create("ca", visible=frozenset({SCOPE_PUBLIC, "mount:client_a"}))
    for fname, body, expected_scope in cases:
        rel = f"specs/EPIC_001/_cns/work/{fname}"
        (repo / rel).write_text(body, encoding="utf-8")
        ref = ObjRef.local(rel)
        if expected_scope == SCOPE_PUBLIC:
            assert unwrap_readable(default_store.read(ref, viewer=pub_v)).scope_id == SCOPE_PUBLIC
        elif expected_scope == "mount:client_a":
            lk_pub = default_store.read(ref, viewer=pub_v)
            assert isinstance(lk_pub, Locked) and lk_pub.scope_id == "mount:client_a", fname
            lk_cli = default_store.read(ref, viewer=cli_v)
            assert isinstance(lk_cli, Locked) and lk_cli.scope_id == "mount:client_a", fname
            assert unwrap_readable(default_store.read(ref, viewer=client_a_v)).scope_id == "mount:client_a"
        else:
            lk = default_store.read(ref, viewer=pub_v)
            assert isinstance(lk, Locked) and lk.scope_id == expected_scope, fname
            with pytest.raises(ArtifactLockedError):
                default_store.read_local_path_bounded(repo / rel, viewer=pub_v, max_bytes=64)

    # .cns-local path cannot be downgraded to public via front matter.
    local_pub = repo / ".cns-local/TRICK.md"
    local_pub.write_text("---\nvisibility: public\n---\n# trick\n", encoding="utf-8")
    lk_local = default_store.read(ObjRef.local(".cns-local/TRICK.md"), viewer=pub_v)
    assert isinstance(lk_local, Locked) and lk_local.scope_id == SCOPE_LOCAL_PRIVATE

    # Isolated / local_private mount default_scope acts as a non-downgradable floor.
    iso_repo = tmp_path / "iso_repo"
    (iso_repo / "specs/EPIC_I/_cns/work").mkdir(parents=True)
    (iso_repo / ".cns-local").mkdir(parents=True)
    iso_card = iso_repo / "specs/EPIC_I/_cns/work/C1.md"
    iso_card.write_text("---\nid: C1\nvisibility: public\n---\n# Inside partner\n", encoding="utf-8")
    (iso_repo / ".cns-local/storage_scopes_partner.json").write_text(
        json.dumps({"version": 1, "scopes": {"specs/EPIC_I/_cns/work/C1.md": "public"}}),
        encoding="utf-8",
    )
    partner_store = GitPlainStore(iso_repo, mount_id="partner", default_scope="mount:partner")
    partner_ref = ObjRef("git_plain", "partner", "specs/EPIC_I/_cns/work/C1.md")
    res_pub = partner_store.read(partner_ref, viewer=pub_v)
    assert isinstance(res_pub, Locked) and res_pub.scope_id == "mount:partner"
    partner_v = ViewerContext.create("p", visible=frozenset({SCOPE_PUBLIC, "mount:partner"}))
    assert unwrap_readable(partner_store.read(partner_ref, viewer=partner_v)).scope_id == "mount:partner"
    with pytest.raises(ArtifactLockedError):
        partner_store.read_local_path_bounded(iso_card, viewer=pub_v, max_bytes=64)

    lp_store = GitPlainStore(iso_repo, mount_id="sealed", default_scope=SCOPE_LOCAL_PRIVATE)
    sealed_ref = ObjRef("git_plain", "sealed", "specs/EPIC_I/_cns/work/C1.md")
    res_sealed = lp_store.read(sealed_ref, viewer=pub_v)
    assert isinstance(res_sealed, Locked) and res_sealed.scope_id == SCOPE_LOCAL_PRIVATE
