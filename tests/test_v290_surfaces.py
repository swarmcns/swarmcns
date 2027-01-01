"""Comprehensive tests for SwarmCNS v2.9.0 MCP, Dashboard Races API, Manifests, and Handbook #50 (S2-01)."""

from __future__ import annotations

import http.client
import json
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_mcp  # noqa: E402
import cns_site  # noqa: E402
import cns_worktree_race  # noqa: E402
import epic  # noqa: E402
from cns_version import CNS_VERSION  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo(repo: Path, *, repo_id: str = "v290-surfaces-repo") -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Tester")
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "cns_repo_config.yaml").write_text(
        f"repo_id: {repo_id}\n"
        "approval_authority: Owner\n"
        "worktree:\n  enabled: false\n"
        "validate:\n  worktree_check: false\n",
        encoding="utf-8",
    )
    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n.eos-local/\n.eos-board/\n", encoding="utf-8")
    (repo / "app.txt").write_text("base\n", encoding="utf-8")
    (repo / "helper.txt").write_text("helper\n", encoding="utf-8")
    epic.init_epic(repo / "specs" / "EPIC_001_PUB", "EPIC_001_PUB", "Public Epic", light=True)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    return repo


def _call_tool(srv: cns_mcp.CnsMcpServer, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    resp = srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    res = resp["result"]
    text = res["content"][0]["text"]
    payload = json.loads(text)
    return bool(res.get("isError")), payload


def test_v290_mcp_profile_matrix_and_core_20_unchanged(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "matrix")
    expected_tools = {"cns_worktree_race_status", "cns_merge_audit"}
    for tname in expected_tools:
        spec = cns_mcp.TOOL_REGISTRY[tname]
        assert spec.tier == "read"
        assert spec.effect_class == "read"
        assert spec.idempotent_hint is True
        assert spec.open_world_hint is False
        assert spec.input_schema["additionalProperties"] is False
        assert tname not in cns_mcp.CORE_PROFILE_TOOLS
        assert tname not in cns_mcp.CLOUD_WORKER_PROFILE_TOOLS

    assert len(cns_mcp.CORE_PROFILE_TOOLS) == 20
    assert len(cns_mcp.CLOUD_WORKER_PROFILE_TOOLS) == 14
    assert len(cns_mcp.TOOL_REGISTRY) == 97

    expected_counts = {
        "readonly": 52,
        "owner_readonly": 52,
        "inbox_only": 2,
        "cloud_worker": 14,
        "core": 20,
        "cos": 94,
        "full": 97,
    }
    for prof, exp_n in expected_counts.items():
        srv = cns_mcp.CnsMcpServer(repo, profile=prof)
        listed = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        names = {t["name"] for t in listed}
        assert len(names) == exp_n, f"profile={prof} expected={exp_n} got={len(names)}"
        if prof in ("readonly", "owner_readonly", "cos", "full"):
            assert expected_tools.issubset(names)
        else:
            assert expected_tools.isdisjoint(names)


def test_v290_mcp_worktree_race_status_real_git_and_privacy(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "race_mcp")
    priv_ep = repo / "specs" / "EPIC_002_PRV"
    epic.init_epic(priv_ep, "EPIC_002_PRV", "Private Epic", light=True)
    priv_epic_md = priv_ep / "_cns" / "EPIC.md"
    priv_txt = priv_epic_md.read_text(encoding="utf-8")
    assert "private: true" in priv_txt or priv_txt.startswith("---\n")
    priv_txt = re.sub(r"^---\n", "---\nprivate: true\n", priv_txt, count=1)
    priv_epic_md.write_text(priv_txt, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "add private epic")

    race_pub = cns_worktree_race.start_worktree_race(
        repo,
        card_id="S1-01",
        epic="EPIC_001_PUB",
        slots=2,
        labels=["alpha", "beta"],
        base_ref="main",
    )
    wt_a = Path(race_pub["slots"][0]["worktree_path"])
    (wt_a / "app.txt").write_text("alpha-change\n", encoding="utf-8")
    _git(wt_a, "add", "app.txt")
    _git(wt_a, "commit", "-m", "alpha work")

    # Add a private race manifest targeting EPIC_002_PRV
    race_priv = cns_worktree_race.start_worktree_race(
        repo,
        card_id="S1-01",
        epic="EPIC_002_PRV",
        slots=1,
        labels=["secret"],
        base_ref="main",
    )

    ro_srv = cns_mcp.CnsMcpServer(repo, profile="readonly")
    full_srv = cns_mcp.CnsMcpServer(repo, profile="full")

    # Invalid race_id rejected cleanly
    _is_err, bad = _call_tool(ro_srv, "cns_worktree_race_status", {"race_id": "../evil"})
    assert bad["ok"] is False and bad["error"] == "invalid_race_id"

    # List mode on readonly hides private race; full sees both
    is_err, ro_list = _call_tool(ro_srv, "cns_worktree_race_status", {})
    assert is_err is False and ro_list["ok"] is True
    ro_ids = {r["race_id"] for r in ro_list["races"]}
    assert race_pub["race_id"] in ro_ids
    assert race_priv["race_id"] not in ro_ids
    assert ro_list["filtered_private_count"] >= 1

    is_err, full_list = _call_tool(full_srv, "cns_worktree_race_status", {"exclude_private": False})
    assert is_err is False and full_list["ok"] is True
    full_ids = {r["race_id"] for r in full_list["races"]}
    assert race_pub["race_id"] in full_ids and race_priv["race_id"] in full_ids

    # Compare mode on public race succeeds with unified diff
    is_err, cmp_res = _call_tool(
        ro_srv,
        "cns_worktree_race_status",
        {"race_id": race_pub["race_id"], "diff_a": "alpha", "diff_b": "beta"},
    )
    assert is_err is False and cmp_res["ok"] is True and cmp_res["mode"] == "compare"
    assert len(cmp_res["slots"]) == 2
    assert cmp_res["slots"][0]["port_base"] is not None

    # Compare mode on private race is blocked on readonly
    is_err, priv_cmp = _call_tool(ro_srv, "cns_worktree_race_status", {"race_id": race_priv["race_id"]})
    assert is_err is True and priv_cmp["error_type"] == "PrivacyPolicyError"


def test_v290_mcp_merge_audit_real_git_and_redaction(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "merge_audit_mcp")
    ro_srv = cns_mcp.CnsMcpServer(repo, profile="readonly")

    # Single-parent commit -> not_a_merge
    is_err, single = _call_tool(ro_srv, "cns_merge_audit", {"rev": "HEAD"})
    assert is_err is False and single["status"] == "not_a_merge" and single["is_clean_resolution"] is True

    # Create evil merge commit touching helper.txt outside conflict
    _git(repo, "checkout", "-b", "feat")
    (repo / "app.txt").write_text("feat-change\n", encoding="utf-8")
    _git(repo, "add", "app.txt")
    _git(repo, "commit", "-m", "feat change")

    _git(repo, "checkout", "main")
    (repo / "other.txt").write_text("main-side\n", encoding="utf-8")
    _git(repo, "add", "other.txt")
    _git(repo, "commit", "-m", "main side")

    _git(repo, "merge", "--no-ff", "--no-commit", "feat")
    (repo / "helper.txt").write_text("sneaky-evil-merge-edit\n", encoding="utf-8")
    _git(repo, "add", "helper.txt")
    _git(repo, "commit", "-m", "evil merge")

    is_err, evil = _call_tool(ro_srv, "cns_merge_audit", {"rev": "HEAD"})
    assert is_err is False
    assert evil["is_clean_resolution"] is False
    assert "helper.txt" in evil["outside_conflict_paths"]

    # Range mode scans merge commits
    is_err, rng = _call_tool(ro_srv, "cns_merge_audit", {"rev": "HEAD~2..HEAD", "is_range": True})
    assert is_err is False and rng["mode"] == "range"
    assert rng.get("merge_count", len(rng.get("commits") or [])) >= 1


def test_v290_dashboard_worktrees_races_endpoint_and_viewer_cache(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "dash_races")
    race = cns_worktree_race.start_worktree_race(
        repo,
        card_id="S1-01",
        epic="EPIC_001_PUB",
        slots=2,
        labels=["fast", "safe"],
        base_ref="main",
    )
    srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=False, epic_mod=epic)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    host, port = srv.server_address[:2]

    def _get(path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection(host, port, timeout=5)
        try:
            conn.request("GET", path, headers=headers or {})
            resp = conn.getresponse()
            body = resp.read()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, body
        finally:
            conn.close()

    try:
        # Traversal race_id rejected with 400
        st_bad, _h, _b = _get("/api/worktrees/races?race_id=../evil")
        assert st_bad == 400

        # Valid 200 JSON with ETag
        st1, h1, b1 = _get("/api/worktrees/races")
        assert st1 == 200
        etag1 = h1["etag"]
        data1 = json.loads(b1.decode("utf-8"))
        assert data1["ok"] is True
        assert data1["summary"]["active"] == 1
        assert data1["races"][0]["race_id"] == race["race_id"]
        assert len(data1["races"][0]["slots"]) == 2
        assert data1["races"][0]["slots"][0]["port_base"] is not None
        assert data1["races"][0]["slots"][0]["port_end"] is not None

        # Warm 304 Not Modified with matching ETag
        st_304, _h304, _b304 = _get("/api/worktrees/races", headers={"If-None-Match": etag1})
        assert st_304 == 304

        # Cache isolation across exclude_private=1 vs default viewer
        st_priv, h_priv, _b_priv = _get("/api/worktrees/races?exclude_private=1")
        assert st_priv == 200
        assert "etag" in h_priv

        # invalidate_cache() clears endpoint cache cleanly
        ctx = next(iter(srv.cns_repo_registry.values()))
        assert any(k[0] == "worktrees_races" for k in ctx._endpoint_cache)
        ctx.invalidate_cache()
        assert not any(k[0] == "worktrees_races" for k in ctx._endpoint_cache)
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=3)


def test_v290_version_manifests_and_handbook_50_parity() -> None:
    assert CNS_VERSION == "2.19.1"

    json_manifests = [
        "server.json",
        "plugins/antigravity-swarmcns/plugin.json",
        "plugins/agent-plugin/plugin.json",
        "plugins/claude-swarmcns/.claude-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
        ".claude-plugin/plugin.json",
        ".cursor-plugin/plugin.json",
    ]
    for rel in json_manifests:
        data = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        if rel == ".claude-plugin/marketplace.json":
            assert data["metadata"]["version"] == CNS_VERSION, rel
            for pl in data["plugins"]:
                assert pl["version"] == CNS_VERSION, rel
        else:
            assert data["version"] == CNS_VERSION, rel
        if rel == "server.json":
            for pkg in data.get("packages") or []:
                assert pkg["version"] == CNS_VERSION, rel

    text_manifests = {
        "swarmcns_pkg/__init__.py": f'__version__ = "{CNS_VERSION}"',
        "pyproject.toml": f'version = "{CNS_VERSION}"',
        "plugins/hermes-swarmcns/plugin.yaml": f'version: "{CNS_VERSION}"',
        "plugins/hermes-swarmcns/__init__.py": f'PLUGIN_VERSION = "{CNS_VERSION}"',
        "examples/integrations/hermes-plugin-catalog-swarmcns.yaml": f'version: "{CNS_VERSION}"',
        "plugins/herdr-swarmcns/herdr-plugin.toml": f'version = "{CNS_VERSION}"',
    }
    for rel, needle in text_manifests.items():
        assert needle in (ROOT / rel).read_text(encoding="utf-8"), f"{rel} missing {needle!r}"

    # Handbook #50 exists and matches exact count
    handbooks = sorted(
        p.name for p in (ROOT / "docs" / "handbooks").glob("*.md")
        if p.name.endswith(("_HANDBOOK.md", "_RUNBOOK.md"))
    )
    assert len(handbooks) == 62
    assert "WORKTREE_RACE_AND_HERDR_HANDBOOK.md" in handbooks
    assert "HYPERSCALE_SWARMS_HANDBOOK.md" in handbooks
    hb_readme = (ROOT / "docs" / "handbooks" / "README.md").read_text(encoding="utf-8")
    assert "WORKTREE_RACE_AND_HERDR_HANDBOOK.md" in hb_readme
    assert "HYPERSCALE_SWARMS_HANDBOOK.md" in hb_readme
    assert "All 62 Handbooks" in hb_readme

    # All 21 docs/i18n/ front doors match exact SHA-256 of README.md / QUICKSTART.md / docs/CAPABILITIES.md
    import hashlib
    readme_sha = hashlib.sha256((ROOT / "README.md").read_bytes()).hexdigest()
    qs_sha = hashlib.sha256((ROOT / "QUICKSTART.md").read_bytes()).hexdigest()
    cap_sha = hashlib.sha256((ROOT / "docs" / "CAPABILITIES.md").read_bytes()).hexdigest()
    for p in sorted((ROOT / "docs" / "i18n").glob("README.*.md")):
        m = re.search(r"<!-- cns-i18n-source-sha256: ([0-9a-f]{64}) -->", p.read_text(encoding="utf-8"))
        assert m is not None and m.group(1) == readme_sha, f"SHA mismatch in {p.name}"
    for p in sorted((ROOT / "docs" / "i18n").glob("QUICKSTART.*.md")):
        m = re.search(r"<!-- cns-i18n-source-sha256: ([0-9a-f]{64}) -->", p.read_text(encoding="utf-8"))
        assert m is not None and m.group(1) == qs_sha, f"SHA mismatch in {p.name}"
    cap_i18n = sorted((ROOT / "docs" / "i18n").glob("CAPABILITIES.*.md"))
    assert len(cap_i18n) == 7, f"Expected 7 CAPABILITIES.*.md translations, got {len(cap_i18n)}"
    for p in cap_i18n:
        m = re.search(r"<!-- cns-i18n-source-sha256: ([0-9a-f]{64}) -->", p.read_text(encoding="utf-8"))
        assert m is not None and m.group(1) == cap_sha, f"SHA mismatch in {p.name}"


def test_mcp_merge_audit_redacts_private_paths_commit_and_range(tmp_path: Path) -> None:
    import subprocess
    repo = _init_repo(tmp_path / "repo")
    # Create a private epic directory and a configured private_paths prefix
    priv_ep = repo / "specs" / "EPIC_002_PRV"
    (priv_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (priv_ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_002_PRV\ntitle: Private\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "privacy_policy.yaml").write_text(
        "private_paths:\n  - secret_vault\n",
        encoding="utf-8",
    )
    (repo / "secret_vault").mkdir(parents=True, exist_ok=True)
    (repo / "secret_vault" / "keys.txt").write_text("initial\n", encoding="utf-8")
    (priv_ep / "roadmap.md").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "specs/EPIC_002_PRV", "secret_vault"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "add private files"], cwd=repo, check=True)
    base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    subprocess.run(["git", "checkout", "-b", "feat-priv"], cwd=repo, check=True)
    (repo / "public.txt").write_text("feat\n", encoding="utf-8")
    subprocess.run(["git", "add", "public.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "feat public"], cwd=repo, check=True)

    subprocess.run(["git", "checkout", "main"], cwd=repo, check=True)
    subprocess.run(["git", "merge", "--no-commit", "--no-ff", "feat-priv"], cwd=repo, check=True)
    (priv_ep / "roadmap.md").write_text("SECRET_PRIVATE_HUNK_LINE\n", encoding="utf-8")
    (repo / "secret_vault" / "keys.txt").write_text("SECRET_VAULT_LINE\n", encoding="utf-8")
    subprocess.run(["git", "add", "specs/EPIC_002_PRV/roadmap.md", "secret_vault/keys.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "evil merge touching private paths"], cwd=repo, check=True)
    head_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    srv = cns_mcp.EosMcpServer(repo, profile="readonly")
    # Single-commit mode redacts changed_vs_auto, outside_conflict_paths, and diffstat["files"]
    res_commit = cns_mcp._tool_merge_audit(srv, {"rev": head_sha})
    blob_c = json.dumps(res_commit)
    assert "EPIC_002_PRV" not in blob_c
    assert "roadmap.md" not in blob_c
    assert "secret_vault" not in blob_c
    assert "SECRET_PRIVATE_HUNK_LINE" not in blob_c
    assert "[private-path]" in res_commit["outside_conflict_paths"]
    assert "[private-path]" in res_commit["changed_vs_auto"]
    assert any(f.get("redacted") is True for f in res_commit["diffstat"]["files"])

    # Range mode redacts top-level outside_conflict_paths AND results[*]
    res_range = cns_mcp._tool_merge_audit(srv, {"rev": f"{base_sha}..{head_sha}", "is_range": True})
    blob_r = json.dumps(res_range)
    assert "EPIC_002_PRV" not in blob_r
    assert "roadmap.md" not in blob_r
    assert "secret_vault" not in blob_r
    assert "[private-path]" in res_range["outside_conflict_paths"]
    assert len(res_range["results"]) == 1
    assert "[private-path]" in res_range["results"][0]["outside_conflict_paths"]


def test_mcp_race_status_blocks_local_private_card_and_fences_compare_diff(tmp_path: Path) -> None:
    import subprocess
    import cns_privacy
    import cns_worktree_race

    repo = _init_repo(tmp_path / "repo")
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    (pub_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (pub_ep / "_cns" / "EPIC.md").write_text("---\nid: EPIC_001_PUB\ntitle: Public\n---\n", encoding="utf-8")
    (pub_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Public Card\nstatus: todo\n---\n",
        encoding="utf-8",
    )
    (pub_ep / "_cns" / "work" / "PRV-01.md").write_text(
        "---\nid: PRV-01\ntitle: Secret Card\nstatus: todo\nvisibility: local_private\nprivate: true\n---\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "specs/EPIC_001_PUB"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "add public epic with private card"], cwd=repo, check=True)

    # Race 1: local_private card inside public epic (with epic set)
    r_priv = cns_worktree_race.start_worktree_race(
        repo, "PRV-01", 2, epic="EPIC_001_PUB", labels=["a", "b"]
    )
    # Race 2: same local_private card with --epic omitted (epic=None)
    r_omitted = cns_worktree_race.start_worktree_race(
        repo, "PRV-01", 2, epic=None, labels=["x", "y"]
    )
    # Race 3: public card with a commit + diff containing a secret-like token
    r_pub = cns_worktree_race.start_worktree_race(
        repo, "S1-01", 2, epic="EPIC_001_PUB", labels=["p1", "p2"]
    )
    s1_wt = Path(r_pub["slots"][0]["worktree_path"])
    (s1_wt / "work.txt").write_text("token=ghp_1234567890abcdef1234567890abcdef1234\n", encoding="utf-8")
    subprocess.run(["git", "add", "work.txt"], cwd=s1_wt, check=True)
    subprocess.run(["git", "commit", "-m", "slot1 change"], cwd=s1_wt, check=True)

    srv = cns_mcp.EosMcpServer(repo, profile="readonly")
    # list hides both private-card races
    listed = cns_mcp._tool_worktree_race_status(srv, {})
    listed_ids = {r["race_id"] for r in listed["races"]}
    assert r_priv["race_id"] not in listed_ids
    assert r_omitted["race_id"] not in listed_ids
    assert r_pub["race_id"] in listed_ids
    assert listed["filtered_private_count"] == 2

    # compare refuses both private-card races
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_worktree_race_status(srv, {"race_id": r_priv["race_id"]})
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_mcp._tool_worktree_race_status(srv, {"race_id": r_omitted["race_id"]})

    # compare on public race scrubs host path and fences + redacts unified_diff
    comp = cns_mcp._tool_worktree_race_status(
        srv, {"race_id": r_pub["race_id"], "diff_a": 1, "diff_b": 2}
    )
    assert comp["ok"] is True
    for s in comp["slots"]:
        assert str(tmp_path) not in str(s.get("worktree_path") or "")
    udiff = comp["diff"]["unified_diff"]
    assert "<untrusted_diff" in udiff
    assert "ghp_1234567890abcdef1234567890abcdef1234" not in udiff
    assert comp.get("fenced") is True


def test_pr_proof_merge_audit_scrubs_private_paths_and_no_duplicate_prefix(tmp_path: Path) -> None:
    import subprocess
    import cns_proof

    repo = _init_repo(tmp_path / "repo")
    priv_ep = repo / "specs" / "EPIC_002_PRV"
    (priv_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (priv_ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_002_PRV\ntitle: Private\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    (priv_ep / "secret_roadmap.md").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "specs/EPIC_002_PRV"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "add private epic"], cwd=repo, check=True)
    base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    subprocess.run(["git", "checkout", "-b", "feat-pr"], cwd=repo, check=True)
    (repo / "pub.txt").write_text("ok\n", encoding="utf-8")
    subprocess.run(["git", "add", "pub.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "pub"], cwd=repo, check=True)

    subprocess.run(["git", "checkout", "main"], cwd=repo, check=True)
    subprocess.run(["git", "merge", "--no-commit", "--no-ff", "feat-pr"], cwd=repo, check=True)
    (priv_ep / "secret_roadmap.md").write_text("v2\n", encoding="utf-8")
    subprocess.run(["git", "add", "specs/EPIC_002_PRV/secret_roadmap.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "evil merge"], cwd=repo, check=True)
    head_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    res = cns_proof.run_pr_proof_check(
        repo,
        base=base_sha,
        head=head_sha,
        allow_unlinked_prs=True,
        audit_merges=True,
    )
    ma_json = json.dumps(res["merge_audit"])
    assert "EPIC_002_PRV" not in ma_json
    assert "secret_roadmap.md" not in ma_json
    assert "[REDACTED PRIVATE PATH]" in res["merge_audit"]["outside_conflict_paths"]
    ma_lines = [ln for ln in res["markdown"].splitlines() if "Merge Resolution Audit:" in ln]
    assert len(ma_lines) == 1
    assert "EPIC_002_PRV" not in ma_lines[0]
    assert "secret_roadmap.md" not in ma_lines[0]
    assert "[REDACTED PRIVATE PATH]" in ma_lines[0]
    assert "Merge Resolution Audit: Merge Resolution Audit:" not in ma_lines[0]
    assert ma_lines[0].startswith("- **Merge Resolution Audit:**")

    # Also verify CSS variables and Assistant Knowledge parity (P2 #5)
    css_txt = (ROOT / "framework" / "site_assets" / "styles.css").read_text(encoding="utf-8")
    assert "var(--fg)" not in css_txt
    assert "var(--fg-muted)" not in css_txt
    ak_txt = (ROOT / "framework" / "CNS_ASSISTANT_KNOWLEDGE.md").read_text(encoding="utf-8")
    assert "62` step-by-step operational handbooks" in ak_txt
    assert "`readonly=52`" in ak_txt
    assert "`full=97`" in ak_txt

