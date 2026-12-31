"""Multi-backend freshness and oracle-resistance tests for S3-05 source_id resolution."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_config
import cns_mcp
import cns_source_resolve
from cns_storage import (
    CREATE_IF_ABSENT,
    ObjRef,
    SCOPE_LOCAL_PRIVATE,
    SCOPE_PUBLIC,
    SCOPE_REPO_PRIVATE,
    StoreRegistry,
    UNCONDITIONAL,
    ViewerContext,
)
from cns_storage_companion_git import CompanionGitChangeSetProvider, CompanionGitStore
from cns_storage_git import GitPlainStore
from cns_storage_sqlite import SqliteLocalStore


def _run_git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _run_git(path, "init")
    _run_git(path, "config", "user.name", "Test Agent")
    _run_git(path, "config", "user.email", "test@example.com")


def _commit_all(path: Path, message: str) -> str:
    _run_git(path, "add", "-A")
    _run_git(path, "commit", "-m", message)
    return _run_git(path, "rev-parse", "--short=7", "HEAD")


def _write_card(
    root: Path,
    rel: str,
    *,
    card_id: str,
    status: str = "todo",
    visibility: str = "public",
    body: str = "Card body text.\n",
    extra_fm: dict[str, str] | None = None,
) -> Path:
    dest = root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "---",
        f"id: {card_id}",
        f"status: {status}",
        f"visibility: {visibility}",
    ]
    if extra_fm:
        for k, v in extra_fm.items():
            lines.append(f"{k}: {v}")
    lines.extend(["---", "", f"# {card_id}", "", body.rstrip("\n"), ""])
    dest.write_text("\n".join(lines), encoding="utf-8")
    return dest


# ---------------------------------------------------------------------------
# 1. format_source_id() & parse_source_id() validation
# ---------------------------------------------------------------------------


def test_format_source_id_git_and_nongit_revision_tokens(tmp_path: Path) -> None:
    repo = tmp_path / "demo-repo"
    _init_git_repo(repo)
    _write_card(repo, "specs/EPIC_001_DEM/_cns/work/T1.md", card_id="T1")
    sha1 = _commit_all(repo, "initial")

    # Git short SHA stays identical to legacy format.
    sid_git = cns_config.format_source_id(repo, "card", "EPIC_001_DEM/T1", repo_id="demo")
    assert sid_git == f"demo@{sha1}:card/EPIC_001_DEM/T1"

    # Explicit colon-free revision token (e.g., rev-42).
    sid_rev = cns_config.format_source_id(repo, "brief", "T1", repo_id="demo", revision="rev-42")
    assert sid_rev == "demo@rev-42:brief/T1"

    # Explicit hex revision normalizes to 7 lowercase chars.
    sid_hex = cns_config.format_source_id(
        repo, "digest", repo_id="demo", revision="ABCDEF0123456789"
    )
    assert sid_hex == "demo@abcdef0:digest"

    # Colon or traversal in explicit revision is rejected so ':' delimiter never collides.
    with pytest.raises(ValueError):
        cns_config.format_source_id(repo, "digest", repo_id="demo", revision="rev:42")
    with pytest.raises(ValueError):
        cns_config.format_source_id(repo, "digest", repo_id="demo", revision="rev..42")

    # Non-Git ChangeSetProvider emitting rev-<n> replaces bare nogit.
    non_git_dir = tmp_path / "sqlite-mount-host"
    non_git_dir.mkdir()
    store = SqliteLocalStore(mount_id="sq1", db_dir=tmp_path / "sq1-db", default_scope=SCOPE_PUBLIC)
    try:
        ref = ObjRef(backend="sqlite_local", mount="sq1", logical_key="specs/EPIC_001/_cns/work/C1.md")
        store.write_cas(
            ref,
            "---\nid: C1\nstatus: todo\nvisibility: public\n---\n\n# C1\n",
            expected_version=CREATE_IF_ABSENT,
            scope_id=SCOPE_PUBLIC,
        )
        sid_sq = cns_config.format_source_id(
            non_git_dir,
            "card",
            "EPIC_001/C1",
            repo_id="sqrepo",
            changeset_provider=store.changeset_provider(),
        )
        assert sid_sq == "sqrepo@rev-1:card/EPIC_001/C1"
        assert "nogit" not in sid_sq
    finally:
        store.close()

    # Malformed colon-bearing revision from a buggy provider falls back safely without colliding.
    class _BadCs:
        def is_available(self) -> bool:
            return True

        def resolve_base_revision(self, base_ref: str, head_ref: str = "HEAD") -> str:
            return "bad:rev:1"

    sid_bad = cns_config.format_source_id(
        non_git_dir, "digest", repo_id="sqrepo", changeset_provider=_BadCs()
    )
    assert sid_bad == "sqrepo@nogit:digest"


@pytest.mark.parametrize(
    "good",
    [
        "demo@abc1234:digest",
        "demo@abcdef0123456789abcdef0123456789abcdef01:check-pr",
        "demo@rev-42:card/EPIC_001/T1",
        "demo@nogit:recall",
        "my.repo_1@rev-7:decision/EPIC_001_DEM/DEC-20261218-01",
    ],
)
def test_parse_source_id_valid(good: str) -> None:
    parsed = cns_source_resolve.parse_source_id(good)
    assert parsed.raw == good
    assert ":" not in parsed.revision
    assert parsed.repo_id


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "no-at-sign:digest",
        "a@b@c:digest",
        "repo@rev:a:b",
        "repo@bad rev:digest",
        "repo@rev-1:card/../secret",
        "repo@rev-1:card/./T1",
        "repo@rev-1:card\\T1",
        "repo@rev-1:card/T1\n",
        "repo@rev-1:card/T1\x00",
        "repo@rev-1:card/T1?x=1",
        "repo@rev-1:card/T1#frag",
        "repo@rev-1:card/%2e%2e/x",
        "repo@rev-1:",
        "repo@rev-1:card/",
        "repo@rev-1:card//T1",
        "repo@rev-1:UPPER:x",
        "x" * 257,
    ],
)
def test_parse_source_id_rejects_malformed(bad: str) -> None:
    with pytest.raises(ValueError):
        cns_source_resolve.parse_source_id(bad)


# ---------------------------------------------------------------------------
# 2. git_plain backend: current, stale (count-only), superseded, oracle-resistant
# ---------------------------------------------------------------------------


def test_git_plain_freshness_superseded_and_oracle_resistance(tmp_path: Path) -> None:
    repo = tmp_path / "git-plain-repo"
    _init_git_repo(repo)
    pub_card_rel = "specs/EPIC_001_DEM/_cns/work/PUB-01.md"
    priv_card_rel = "specs/EPIC_001_DEM/_cns/work/PRIV-01.md"
    other_rel = "specs/EPIC_001_DEM/_cns/work/OTHER-01.md"
    sup_rel = "specs/EPIC_001_DEM/_cns/work/SUP-01.md"
    dec_rel = "specs/EPIC_001_DEM/_cns/DECISIONS.md"

    _write_card(repo, pub_card_rel, card_id="PUB-01", visibility="public", body="Original public line.")
    _write_card(repo, priv_card_rel, card_id="PRIV-01", visibility="private", body="TOP_SECRET_MARKER_XYZ")
    _write_card(repo, other_rel, card_id="OTHER-01", visibility="public", body="Other card.")
    _write_card(
        repo,
        sup_rel,
        card_id="SUP-01",
        status="moved",
        visibility="public",
        extra_fm={"moved_to": "NEW-01"},
    )
    _write_card(
        repo,
        "specs/EPIC_001_DEM/_cns/work/NEW-01.md",
        card_id="NEW-01",
        visibility="public",
        body="Replacement public card.",
    )
    (repo / dec_rel).write_text(
        "## DEC-20261218-01 Old Choice\n"
        "- Status: superseded\n"
        "- Superseded by: DEC-20261218-02\n\n"
        "## DEC-20261218-02 New Choice\n"
        "- Status: accepted\n",
        encoding="utf-8",
    )
    sha1 = _commit_all(repo, "rev1")

    pub_viewer = ViewerContext.public_only()
    local_viewer = ViewerContext.local_cli()

    # Current at HEAD
    r_cur = cns_source_resolve.resolve_source_id(
        repo, f"demo@{sha1}:card/EPIC_001_DEM/PUB-01", viewer=pub_viewer
    )
    assert r_cur["verdict"] == "current"
    assert r_cur["fresh"] is True
    assert r_cur["current_revision"] == sha1
    assert r_cur["changed_count"] == 0
    assert r_cur["changed_lines"] == 0

    # Superseded card via moved_to
    r_sup = cns_source_resolve.resolve_source_id(
        repo, f"demo@{sha1}:card/EPIC_001_DEM/SUP-01", viewer=pub_viewer
    )
    assert r_sup["verdict"] == "superseded"
    assert r_sup["fresh"] is False
    assert r_sup["superseded_by"] == "NEW-01"

    # Superseded decision DEC-* (visible to local_viewer; DECISIONS.md defaults to repo_private)
    r_dec = cns_source_resolve.resolve_source_id(
        repo, f"demo@{sha1}:decision/EPIC_001_DEM/DEC-20261218-01", viewer=local_viewer
    )
    assert r_dec["verdict"] == "superseded"
    assert r_dec["superseded_by"] == "DEC-20261218-02"

    # Modify ONLY private card in commit 2 -> aggregate digest MUST still be current for public viewer!
    _write_card(repo, priv_card_rel, card_id="PRIV-01", visibility="private", body="TOP_SECRET_CHANGED_999")
    sha2 = _commit_all(repo, "rev2 private only")

    r_agg_pub = cns_source_resolve.resolve_source_id(repo, f"demo@{sha1}:digest", viewer=pub_viewer)
    assert r_agg_pub["verdict"] == "current"
    assert r_agg_pub["changed_count"] == 0
    assert r_agg_pub["changed_lines"] == 0

    # Same digest IS stale for local_viewer (count-only delta, zero raw secret leak)
    r_agg_local = cns_source_resolve.resolve_source_id(repo, f"demo@{sha1}:digest", viewer=local_viewer)
    assert r_agg_local["verdict"] == "stale"
    assert r_agg_local["fresh"] is False
    assert r_agg_local["current_revision"] == sha2
    assert r_agg_local["changed_count"] == 1
    assert r_agg_local["changed_lines"] == 2
    assert "TOP_SECRET_CHANGED_999" not in json.dumps(r_agg_local)

    # Oracle resistance: public viewer receives IDENTICAL payload for existing private card vs nonexistent card
    r_priv_as_pub = cns_source_resolve.resolve_source_id(
        repo, f"demo@{sha1}:card/EPIC_001_DEM/PRIV-01", viewer=pub_viewer
    )
    r_miss_as_pub = cns_source_resolve.resolve_source_id(
        repo, f"demo@{sha1}:card/EPIC_001_DEM/DOES-NOT-EXIST", viewer=pub_viewer
    )
    assert r_priv_as_pub["verdict"] == "unknown"
    assert r_miss_as_pub["verdict"] == "unknown"
    # Compare every field except echoed source_id / artifact_ref
    cmp_priv = {k: v for k, v in r_priv_as_pub.items() if k not in ("source_id", "artifact_ref")}
    cmp_miss = {k: v for k, v in r_miss_as_pub.items() if k not in ("source_id", "artifact_ref")}
    assert cmp_priv == cmp_miss

    # Modify public card in commit 3 -> stale with count-only delta & zero raw diff text
    _write_card(repo, pub_card_rel, card_id="PUB-01", visibility="public", body="Updated line A\nUNIQUE_DIFF_TOKEN_42\n")
    sha3 = _commit_all(repo, "rev3 public edit")
    r_stale = cns_source_resolve.resolve_source_id(
        repo, f"demo@{sha1}:card/EPIC_001_DEM/PUB-01", viewer=pub_viewer
    )
    assert r_stale["verdict"] == "stale"
    assert r_stale["fresh"] is False
    assert r_stale["current_revision"] == sha3
    assert r_stale["changed_count"] == 1
    assert r_stale["changed_lines"] >= 2
    assert "UNIQUE_DIFF_TOKEN_42" not in json.dumps(r_stale)

    # Unmodified OTHER-01 stays current even though HEAD moved from sha1 -> sha3
    r_other = cns_source_resolve.resolve_source_id(
        repo, f"demo@{sha1}:card/EPIC_001_DEM/OTHER-01", viewer=pub_viewer
    )
    assert r_other["verdict"] == "current"
    assert r_other["fresh"] is True

    # Unknown revision fails closed to unknown
    r_bad_rev = cns_source_resolve.resolve_source_id(
        repo, "demo@deadbee:card/EPIC_001_DEM/PUB-01", viewer=pub_viewer
    )
    assert r_bad_rev["verdict"] == "unknown"
    assert r_bad_rev["current_revision"] is None

    # Archived card moved to archive/ sibling resolves as superseded
    arch_dest = repo / "specs/EPIC_001_DEM/_cns/work/archive/OTHER-01.md"
    arch_dest.parent.mkdir(parents=True, exist_ok=True)
    (repo / other_rel).rename(arch_dest)
    sha4 = _commit_all(repo, "rev4 archive OTHER-01")
    r_arch = cns_source_resolve.resolve_source_id(
        repo, f"demo@{sha1}:card/EPIC_001_DEM/OTHER-01", viewer=pub_viewer
    )
    assert r_arch["verdict"] == "superseded"
    assert r_arch["current_revision"] == sha4


# ---------------------------------------------------------------------------
# 3. companion_git backend + dedicated locked mount
# ---------------------------------------------------------------------------


def test_companion_git_freshness_and_locked_mount(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    companion = tmp_path / "companion"
    _init_git_repo(primary)
    (primary / "README.md").write_text("# primary\n", encoding="utf-8")
    _commit_all(primary, "init primary")
    _init_git_repo(companion)
    _write_card(companion, "specs/EPIC_C/_cns/work/CG-01.md", card_id="CG-01", visibility="public", body="v1")
    c_sha1 = _commit_all(companion, "c1")

    cg_store = CompanionGitStore(
        companion,
        mount_id="partner",
        primary_repo_root=primary,
        default_scope="mount:partner",
    )
    reg = StoreRegistry(repo_root=primary)
    reg.register_mount("default", GitPlainStore(primary), root_path=primary)
    reg.register_mount("partner", cg_store, root_path=companion, default_scope="mount:partner")

    # Uncleared caller gets mount-level "locked" (no per-artifact existence oracle).
    pub_viewer = ViewerContext.public_only()
    r_locked_real = cns_source_resolve.resolve_source_id(
        primary, f"partner@{c_sha1}:card/EPIC_C/CG-01", viewer=pub_viewer, mount_id="partner", registry=reg
    )
    r_locked_fake = cns_source_resolve.resolve_source_id(
        primary, f"partner@{c_sha1}:card/EPIC_C/NONEXISTENT", viewer=pub_viewer, mount_id="partner", registry=reg
    )
    assert r_locked_real["verdict"] == "locked"
    assert r_locked_fake["verdict"] == "locked"
    assert {k: v for k, v in r_locked_real.items() if k not in ("source_id", "artifact_ref")} == {
        k: v for k, v in r_locked_fake.items() if k not in ("source_id", "artifact_ref")
    }

    # Cleared caller resolves current -> stale -> superseded accurately on companion_git.
    partner_viewer = ViewerContext.create("partner_agent", visible=frozenset({SCOPE_PUBLIC, "mount:partner"}))
    r_cur = cns_source_resolve.resolve_source_id(
        primary, f"partner@{c_sha1}:card/EPIC_C/CG-01", viewer=partner_viewer, mount_id="partner", registry=reg
    )
    assert r_cur["verdict"] == "current"
    assert r_cur["fresh"] is True

    _write_card(
        companion,
        "specs/EPIC_C/_cns/work/CG-01.md",
        card_id="CG-01",
        visibility="public",
        body="v2\nCOMPANION_SECRET_DELTA\n",
    )
    c_sha2 = _commit_all(companion, "c2")
    r_stale = cns_source_resolve.resolve_source_id(
        primary,
        f"partner@{c_sha1}:card/EPIC_C/CG-01",
        viewer=partner_viewer,
        mount_id="partner",
        registry=reg,
        changeset_provider=CompanionGitChangeSetProvider(companion, mount_id="partner", primary_repo_root=primary),
    )
    assert r_stale["verdict"] == "stale"
    assert r_stale["current_revision"] == c_sha2
    assert r_stale["changed_count"] == 1
    assert r_stale["changed_lines"] >= 1
    assert "COMPANION_SECRET_DELTA" not in json.dumps(r_stale)

    _write_card(
        companion,
        "specs/EPIC_C/_cns/work/CG-01.md",
        card_id="CG-01",
        status="archived",
        visibility="public",
        body="v3",
    )
    c_sha3 = _commit_all(companion, "c3")
    r_sup = cns_source_resolve.resolve_source_id(
        primary, f"partner@{c_sha1}:card/EPIC_C/CG-01", viewer=partner_viewer, mount_id="partner", registry=reg
    )
    assert r_sup["verdict"] == "superseded"
    assert r_sup["current_revision"] == c_sha3


# ---------------------------------------------------------------------------
# 4. sqlite_local backend (non-Git rev-<n> tokens)
# ---------------------------------------------------------------------------


def test_sqlite_local_rev_tokens_freshness_and_oracle_resistance(tmp_path: Path) -> None:
    host = tmp_path / "host"
    host.mkdir()
    store = SqliteLocalStore(mount_id="sq", db_dir=tmp_path / "sq-db", default_scope=SCOPE_REPO_PRIVATE)
    try:
        pub_ref = ObjRef(backend="sqlite_local", mount="sq", logical_key="specs/EPIC_SQ/_cns/work/SQ-01.md")
        priv_ref = ObjRef(backend="sqlite_local", mount="sq", logical_key="specs/EPIC_SQ/_cns/work/SQ-PRIV.md")
        arch_ref = ObjRef(backend="sqlite_local", mount="sq", logical_key="specs/EPIC_SQ/_cns/work/archive/SQ-01.md")

        wr1 = store.write_cas(
            pub_ref,
            "---\nid: SQ-01\nstatus: todo\nvisibility: public\n---\n\n# SQ-01\n\nv1\n",
            expected_version=CREATE_IF_ABSENT,
            scope_id=SCOPE_PUBLIC,
        )
        store.write_cas(
            priv_ref,
            "---\nid: SQ-PRIV\nstatus: todo\nvisibility: local_private\n---\n\n# SQ-PRIV\n\nSECRET_SQLITE_PAYLOAD\n",
            expected_version=CREATE_IF_ABSENT,
            scope_id=SCOPE_LOCAL_PRIVATE,
        )
        cs = store.changeset_provider()
        pub_viewer = ViewerContext.public_only()

        # Stamp at rev-2 (HEAD after 2 writes)
        sid_head = cns_config.format_source_id(
            host, "card", "EPIC_SQ/SQ-01", repo_id="sqdemo", changeset_provider=cs
        )
        assert sid_head == "sqdemo@rev-2:card/EPIC_SQ/SQ-01"

        r_cur = cns_source_resolve.resolve_source_id(
            host, sid_head, viewer=pub_viewer, mount_id="sq", store=store, changeset_provider=cs
        )
        assert r_cur["verdict"] == "current"
        assert r_cur["fresh"] is True
        assert r_cur["current_revision"] == "rev-2"

        # Oracle resistance on sqlite_local
        r_priv = cns_source_resolve.resolve_source_id(
            host, "sqdemo@rev-2:card/EPIC_SQ/SQ-PRIV", viewer=pub_viewer, mount_id="sq", store=store, changeset_provider=cs
        )
        r_miss = cns_source_resolve.resolve_source_id(
            host, "sqdemo@rev-2:card/EPIC_SQ/SQ-MISSING", viewer=pub_viewer, mount_id="sq", store=store, changeset_provider=cs
        )
        assert r_priv["verdict"] == "unknown"
        assert {k: v for k, v in r_priv.items() if k not in ("source_id", "artifact_ref")} == {
            k: v for k, v in r_miss.items() if k not in ("source_id", "artifact_ref")
        }

        # Mutate SQ-01 -> rev-3 -> stale with count-only delta
        wr2 = store.write_cas(
            pub_ref,
            "---\nid: SQ-01\nstatus: in_progress\nvisibility: public\n---\n\n# SQ-01\n\nv2\nextra\n",
            expected_version=wr1.version_token,
            scope_id=SCOPE_PUBLIC,
        )
        r_stale = cns_source_resolve.resolve_source_id(
            host, sid_head, viewer=pub_viewer, mount_id="sq", store=store, changeset_provider=cs
        )
        assert r_stale["verdict"] == "stale"
        assert r_stale["fresh"] is False
        assert r_stale["current_revision"] == "rev-3"
        assert r_stale["changed_count"] == 1
        assert r_stale["changed_lines"] >= 2
        assert "in_progress" not in json.dumps(r_stale)

        # Archive transition appends remove + archive ledger entries (rev-4, rev-5) -> superseded
        store.transition_bucket(
            pub_ref,
            arch_ref,
            "---\nid: SQ-01\nstatus: archived\nvisibility: public\n---\n\n# SQ-01\n\narchived\n",
            expected_src_version=wr2.version_token,
            scope_id=SCOPE_PUBLIC,
        )
        r_sup = cns_source_resolve.resolve_source_id(
            host, sid_head, viewer=pub_viewer, mount_id="sq", store=store, changeset_provider=cs
        )
        assert r_sup["verdict"] == "superseded"
        assert r_sup["current_revision"] == "rev-5"
        assert r_sup["fresh"] is False
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 5. CLI `cns resolve` subprocess & lazy import check
# ---------------------------------------------------------------------------


def test_cli_resolve_subprocess_and_lazy_import(tmp_path: Path) -> None:
    repo = tmp_path / "cli-repo"
    _init_git_repo(repo)
    _write_card(repo, "specs/EPIC_001_DEM/_cns/work/CLI-01.md", card_id="CLI-01", visibility="public", body="one")
    sha1 = _commit_all(repo, "c1")

    epic_py = FRAMEWORK_DIR / "epic.py"
    proc_ok = subprocess.run(
        [sys.executable, str(epic_py), "resolve", f"clirepo@{sha1}:card/EPIC_001_DEM/CLI-01", "--repo", str(repo), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, proc_ok.stderr
    payload = json.loads(proc_ok.stdout)
    assert payload["verdict"] == "current"
    assert payload["fresh"] is True

    # Malformed stamp returns exit 2
    proc_bad = subprocess.run(
        [sys.executable, str(epic_py), "resolve", "not-a-valid-stamp", "--repo", str(repo), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_bad.returncode == 2
    assert json.loads(proc_bad.stdout)["ok"] is False

    # Confirm build_parser() never eagerly imports cns_source_resolve.
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(FRAMEWORK_DIR)!r}); "
                "import epic; epic.build_parser(_argv=['status']); "
                "assert 'cns_source_resolve' not in sys.modules; "
                "assert 'sqlite3' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr


# ---------------------------------------------------------------------------
# 6. MCP tool `cns_resolve_source_id` & per-token HTTP allowed_scopes
# ---------------------------------------------------------------------------


def test_mcp_resolve_source_id_profiles_and_allowed_scopes(tmp_path: Path) -> None:
    # Registry & profile matrix invariants: core=20 unchanged, totals 44/44/2/20/85/87
    assert "cns_resolve_source_id" in cns_mcp.TOOL_REGISTRY
    assert "cns_resolve_source_id" not in cns_mcp.CORE_PROFILE_TOOLS
    assert len(cns_mcp.CORE_PROFILE_TOOLS) == 20
    assert len(cns_mcp.TOOL_REGISTRY) == 96

    spec = cns_mcp.TOOL_REGISTRY["cns_resolve_source_id"]
    assert spec.tier == "read"
    assert spec.effect_class == "read"
    assert spec.idempotent_hint is True
    assert spec.open_world_hint is False
    assert spec.input_schema["additionalProperties"] is False

    repo = tmp_path / "mcp-repo"
    _init_git_repo(repo)
    _write_card(repo, "specs/EPIC_M/_cns/work/M-PUB.md", card_id="M-PUB", visibility="public", body="pub")
    _write_card(repo, "specs/EPIC_M/_cns/work/M-PRIV.md", card_id="M-PRIV", visibility="local_private", body="priv")
    sha1 = _commit_all(repo, "m1")

    full_srv = cns_mcp.CnsMcpServer(repo, profile="full")
    full_listed = full_srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    outbound_count = sum(1 for t in full_listed if t["annotations"]["openWorldHint"])
    offline_count = sum(1 for t in full_listed if not t["annotations"]["openWorldHint"])
    assert offline_count == 90
    assert outbound_count == 6

    resolve_entry = next(t for t in full_listed if t["name"] == "cns_resolve_source_id")
    assert resolve_entry["annotations"]["openWorldHint"] is False
    assert resolve_entry["annotations"]["readOnlyHint"] is True

    def _call(srv: cns_mcp.CnsMcpServer, arguments: dict) -> dict:
        resp = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "cns_resolve_source_id", "arguments": arguments},
            }
        )
        assert "result" in resp, resp
        return json.loads(resp["result"]["content"][0]["text"])

    # Token restricted to allowed_scopes=['public'] MUST NOT escalate even if args request local_private.
    tok_srv = cns_mcp.CnsMcpServer(repo, profile="cos", allowed_scopes=["public"])
    r_pub = _call(tok_srv, {"source_id": f"m@{sha1}:card/EPIC_M/M-PUB"})
    assert r_pub["verdict"] == "current"

    r_priv_escalate = _call(
        tok_srv,
        {"source_id": f"m@{sha1}:card/EPIC_M/M-PRIV", "scopes": ["public", "local_private"]},
    )
    r_miss = _call(tok_srv, {"source_id": f"m@{sha1}:card/EPIC_M/M-MISSING"})
    assert r_priv_escalate["verdict"] == "unknown"
    assert {k: v for k, v in r_priv_escalate.items() if k not in ("source_id", "artifact_ref")} == {
        k: v for k, v in r_miss.items() if k not in ("source_id", "artifact_ref")
    }

    # Unclamped full server sees local_private card as current.
    r_priv_full = _call(full_srv, {"source_id": f"m@{sha1}:card/EPIC_M/M-PRIV"})
    assert r_priv_full["verdict"] == "current"

    # readonly profile defaults fail-closed to public.
    ro_srv = cns_mcp.CnsMcpServer(repo, profile="readonly")
    r_priv_ro = _call(ro_srv, {"source_id": f"m@{sha1}:card/EPIC_M/M-PRIV"})
    assert r_priv_ro["verdict"] == "unknown"

    # Verify exact profile tool counts across all 6 profiles.
    counts = {
        prof: len(
            cns_mcp.CnsMcpServer(repo, profile=prof).handle_message(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            )["result"]["tools"]
        )
        for prof in cns_mcp.VALID_MCP_PROFILES
    }
    assert counts == {
        "readonly": 51,
        "owner_readonly": 51,
        "inbox_only": 2,
        "primitives": 7,
        "cloud_worker": 14,
        "core": 20,
        "cos": 93,
        "full": 96,
    }


def test_p2_1_superseded_ancestry_target_sanitization_and_repo_id(tmp_path: Path) -> None:
    repo = tmp_path / "p21-repo"
    _init_git_repo(repo)
    (repo / "cns").mkdir(parents=True)
    (repo / "cns/cns_repo_config.yaml").write_text("repo_id: real-app\n", encoding="utf-8")

    # Unmarked public card (P1-2) and cross-epic visible replacement target.
    unmarked = repo / "specs/EPIC_001_DEM/_cns/work/UNM-01.md"
    unmarked.parent.mkdir(parents=True, exist_ok=True)
    unmarked.write_text("---\nid: UNM-01\nstatus: todo\n---\n\n# UNM-01\n\nv1\n", encoding="utf-8")

    _write_card(
        repo,
        "specs/EPIC_002_PUB/_cns/work/NEW-01.md",
        card_id="NEW-01",
        visibility="public",
        body="Public replacement.",
    )
    _write_card(
        repo,
        "specs/EPIC_001_DEM/_cns/work/SECRET-PRIV-99.md",
        card_id="SECRET-PRIV-99",
        visibility="local_private",
        body="HIDDEN_TARGET_BODY",
    )
    _write_card(
        repo,
        "specs/EPIC_001_DEM/_cns/work/SUP-CROSS.md",
        card_id="SUP-CROSS",
        status="moved",
        visibility="public",
        extra_fm={"moved_to": "EPIC_002_PUB/NEW-01"},
    )
    _write_card(
        repo,
        "specs/EPIC_001_DEM/_cns/work/SUP-SECRET.md",
        card_id="SUP-SECRET",
        status="superseded",
        visibility="public",
        extra_fm={"superseded_by": "SECRET-PRIV-99"},
    )
    _write_card(
        repo,
        "specs/EPIC_001_DEM/_cns/work/SUP-GHOST.md",
        card_id="SUP-GHOST",
        status="moved",
        visibility="public",
        extra_fm={"moved_to": "GHOST-99"},
    )
    _write_card(
        repo,
        "specs/EPIC_001_DEM/_cns/work/CYC-A.md",
        card_id="CYC-A",
        status="superseded",
        visibility="public",
        extra_fm={"superseded_by": "CYC-B"},
    )
    _write_card(
        repo,
        "specs/EPIC_001_DEM/_cns/work/CYC-B.md",
        card_id="CYC-B",
        status="superseded",
        visibility="public",
        extra_fm={"superseded_by": "CYC-A"},
    )
    sha1 = _commit_all(repo, "init p21")
    unmarked.write_text("---\nid: UNM-01\nstatus: todo\n---\n\n# UNM-01\n\nv2\n", encoding="utf-8")
    sha2 = _commit_all(repo, "edit unmarked")

    pub_v = ViewerContext.public_only()
    cli_v = ViewerContext.local_cli()

    # P1-2: Unmarked tracked file resolves current at HEAD and stale across commits for public_only().
    assert (
        cns_source_resolve.resolve_source_id(
            repo, f"real-app@{sha2}:card/EPIC_001_DEM/UNM-01", viewer=pub_v
        )["verdict"]
        == "current"
    )
    r_digest_stale = cns_source_resolve.resolve_source_id(
        repo, f"real-app@{sha1}:digest", viewer=pub_v
    )
    assert r_digest_stale["verdict"] == "stale"
    assert r_digest_stale["changed_count"] == 1

    # P2-1a: Configured repo_id mismatch fails closed identically to nonexistent.
    r_wrong_repo = cns_source_resolve.resolve_source_id(
        repo, f"wrong-app@{sha2}:card/EPIC_001_DEM/UNM-01", viewer=pub_v
    )
    r_missing = cns_source_resolve.resolve_source_id(
        repo, f"real-app@{sha2}:card/EPIC_001_DEM/NO-SUCH", viewer=pub_v
    )
    assert r_wrong_repo["verdict"] == "unknown"
    assert {k: v for k, v in r_wrong_repo.items() if k not in ("source_id", "repo_id", "artifact_ref")} == {
        k: v for k, v in r_missing.items() if k not in ("source_id", "repo_id", "artifact_ref")
    }

    # P2-1b: Forged/invalid revisions on superseded cards return unknown (no current_revision leak).
    for bad_rev in ("deadbee", "nogit"):
        r_bad = cns_source_resolve.resolve_source_id(
            repo, f"real-app@{bad_rev}:card/EPIC_001_DEM/SUP-CROSS", viewer=pub_v
        )
        assert r_bad["verdict"] == "unknown"
        assert r_bad["current_revision"] is None
        assert r_bad["superseded_by"] is None

    # P2-1c: Target sanitization checks actual store+viewer visibility.
    r_cross = cns_source_resolve.resolve_source_id(
        repo, f"real-app@{sha1}:card/EPIC_001_DEM/SUP-CROSS", viewer=pub_v
    )
    assert r_cross["verdict"] == "superseded"
    assert r_cross["superseded_by"] == "EPIC_002_PUB/NEW-01"

    r_sec_pub = cns_source_resolve.resolve_source_id(
        repo, f"real-app@{sha1}:card/EPIC_001_DEM/SUP-SECRET", viewer=pub_v
    )
    assert r_sec_pub["verdict"] == "superseded"
    assert r_sec_pub["superseded_by"] == "redacted"
    assert "SECRET-PRIV-99" not in json.dumps(r_sec_pub)

    r_sec_cli = cns_source_resolve.resolve_source_id(
        repo, f"real-app@{sha1}:card/EPIC_001_DEM/SUP-SECRET", viewer=cli_v
    )
    assert r_sec_cli["verdict"] == "superseded"
    assert r_sec_cli["superseded_by"] == "SECRET-PRIV-99"

    r_ghost = cns_source_resolve.resolve_source_id(
        repo, f"real-app@{sha1}:card/EPIC_001_DEM/SUP-GHOST", viewer=pub_v
    )
    assert r_ghost["verdict"] == "superseded"
    assert r_ghost["superseded_by"] == "redacted"

    # Cyclic supersession terminates cleanly without RecursionError.
    r_cyc = cns_source_resolve.resolve_source_id(
        repo, f"real-app@{sha1}:card/EPIC_001_DEM/CYC-A", viewer=pub_v
    )
    assert r_cyc["verdict"] == "superseded"
    assert r_cyc["superseded_by"] == "CYC-B"


def test_canonical_d_decision_id_current_stale_and_append_only_superseded(tmp_path: Path) -> None:
    """Canonical D-YYYYMMDD-NN decisions resolve current/stale/superseded including append-only supersedes."""
    repo = tmp_path / "dec-repo"
    _init_git_repo(repo)
    dec_path = repo / "specs/EPIC_055_DEM/_cns/DECISIONS.md"
    dec_path.parent.mkdir(parents=True, exist_ok=True)
    dec_path.write_text(
        "# Decisions\n\n"
        "- **supersedes:** [] or D-YYYYMMDD-NN\n\n"
        "## D-20261218-01 — Initial Choice\n"
        "- **status:** accepted\n"
        "- **supersedes:** []\n\n"
        "## D-20261218-04 — Amended Entry\n"
        "- **status:** accepted\n"
        "- **supersedes:** []\n",
        encoding="utf-8",
    )
    sha1 = _commit_all(repo, "initial decisions")
    cli_v = ViewerContext.local_cli()

    r_cur = cns_source_resolve.resolve_source_id(
        repo, f"dec-repo@{sha1}:decision/EPIC_055_DEM/D-20261218-01", viewer=cli_v
    )
    assert r_cur["verdict"] == "current"
    assert r_cur["fresh"] is True

    # Edit file -> stale
    with dec_path.open("a", encoding="utf-8") as fh:
        fh.write("\n## D-20261218-05 — Amends Only\n- **amends:** [D-20261218-04]\n- **supersedes:** [D-20261218-010]\n")
    sha2 = _commit_all(repo, "amend 04 and prefix decoy 010")

    r_stale = cns_source_resolve.resolve_source_id(
        repo, f"dec-repo@{sha1}:decision/EPIC_055_DEM/D-20261218-01", viewer=cli_v
    )
    assert r_stale["verdict"] == "stale"
    assert r_stale["fresh"] is False
    assert r_stale["current_revision"] == sha2

    # `amends:` and prefix decoy `D-20261218-010` MUST NOT mark 04 or 01 superseded
    r_04 = cns_source_resolve.resolve_source_id(
        repo, f"dec-repo@{sha2}:decision/EPIC_055_DEM/D-20261218-04", viewer=cli_v
    )
    assert r_04["verdict"] == "current"

    # Append-only bare supersedes
    with dec_path.open("a", encoding="utf-8") as fh:
        fh.write("\n## D-20261218-02 — Replacement Choice\n- **supersedes:** D-20261218-01\n")
    sha3 = _commit_all(repo, "supersede 01 with 02")

    r_sup_bare = cns_source_resolve.resolve_source_id(
        repo, f"dec-repo@{sha1}:decision/EPIC_055_DEM/D-20261218-01", viewer=cli_v
    )
    assert r_sup_bare["verdict"] == "superseded"
    assert r_sup_bare["fresh"] is False
    assert r_sup_bare["superseded_by"] == "D-20261218-02"
    assert r_sup_bare["current_revision"] == sha3

    # Append-only bracket-list supersedes
    with dec_path.open("a", encoding="utf-8") as fh:
        fh.write("\n## D-20261218-03 — Bracket Replacement\n- **supersedes:** [D-20261218-02, D-20261218-99]\n")
    sha4 = _commit_all(repo, "supersede 02 with 03 via bracket list")

    r_sup_list = cns_source_resolve.resolve_source_id(
        repo, f"dec-repo@{sha3}:decision/EPIC_055_DEM/D-20261218-02", viewer=cli_v
    )
    assert r_sup_list["verdict"] == "superseded"
    assert r_sup_list["fresh"] is False
    assert r_sup_list["superseded_by"] == "D-20261218-03"
    assert r_sup_list["current_revision"] == sha4

    r_live = cns_source_resolve.resolve_source_id(
        repo, f"dec-repo@{sha4}:decision/EPIC_055_DEM/D-20261218-03", viewer=cli_v
    )
    assert r_live["verdict"] == "current"
    assert r_live["fresh"] is True
