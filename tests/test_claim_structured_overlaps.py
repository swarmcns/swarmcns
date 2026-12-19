"""Regression tests for INB-20261217-001: structured `overlaps` in `cns_claim` / `cns claim --json`
and strict PRIV-06 / viewer scope redaction.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_mcp  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(
    tmp_path: Path,
    *,
    strict_path_locks: bool = False,
    shared_additive_paths: list[str] | None = None,
) -> Path:
    repo = tmp_path / "ov_repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n.eos-local/\n.eos-board/\n", encoding="utf-8")
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "src" / "pkg" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "src" / "routes").mkdir(parents=True)
    (repo / "src" / "routes" / "api.py").write_text("R = 1\n", encoding="utf-8")
    (repo / "src" / "shared.py").write_text("S = 1\n", encoding="utf-8")
    (repo / "cns").mkdir()
    cfg_lines = [
        "repo_id: ov-demo",
        f"strict_path_locks: {'true' if strict_path_locks else 'false'}",
    ]
    if shared_additive_paths:
        cfg_lines.append("shared_additive_paths:")
        for p in shared_additive_paths:
            cfg_lines.append(f"  - {p}")
    (repo / "cns" / "cns_repo_config.yaml").write_text("\n".join(cfg_lines) + "\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "initial")
    return repo


def _create_epic(
    repo: Path,
    epic_id: str,
    *,
    visibility: str | None = None,
    private: bool = False,
    rel_dir: str | None = None,
) -> tuple[Path, epic.Epic]:
    ep_dir = repo / (rel_dir or f"specs/{epic_id}")
    epic.init_epic(ep_dir, epic_id=epic_id, title=f"Epic {epic_id}")
    if visibility is not None or private:
        epic_md = ep_dir / "_cns" / "EPIC.md"
        text = epic_md.read_text(encoding="utf-8")
        extra = ""
        if visibility is not None:
            extra += f"visibility: {visibility}\n"
        if private:
            extra += "private: true\n"
        assert text.startswith("---\n")
        text = text.replace("---\n", f"---\n{extra}", 1)
        epic_md.write_text(text, encoding="utf-8")
    return ep_dir, epic.Epic(ep_dir)


def _create_card(
    ep: epic.Epic,
    card_id: str,
    *,
    owns_paths: list[str],
    visibility: str | None = None,
    private: bool = False,
) -> Path:
    epic.new_card(
        ep,
        card_id,
        title=f"Card {card_id}",
        stage="S1",
        scope="Test scope.",
        acceptance="Tests pass.",
    )
    cpath = ep.work / f"{card_id}.md"
    txt = cpath.read_text(encoding="utf-8")
    owns_yaml = "[" + ", ".join(owns_paths) + "]"
    txt = txt.replace("owns_paths: []", f"owns_paths: {owns_yaml}")
    extra = ""
    if visibility is not None:
        extra += f"visibility: {visibility}\n"
    if private:
        extra += "private: true\n"
    if extra:
        txt = txt.replace("---\n", f"---\n{extra}", 1)
    cpath.write_text(txt, encoding="utf-8")
    return cpath


def _cli_claim_json(repo: Path, ep_dir: Path, card_id: str, agent: str, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "claim",
            card_id,
            "--epic",
            str(ep_dir),
            "--agent",
            agent,
            "--json",
            *extra,
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )


def test_clean_claim_returns_empty_overlaps_cli_mcp_and_api(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    ep_dir, ep = _create_epic(repo, "EPIC_001_CLN")
    _create_card(ep, "S1-01", owns_paths=["src/shared.py"])
    _create_card(ep, "S1-02", owns_paths=["src/pkg/mod.py"])
    _create_card(ep, "S1-03", owns_paths=["src/routes/api.py"])

    # CLI
    proc = _cli_claim_json(repo, ep_dir, "S1-01", "agent-a", "--owns-paths", "src/shared.py")
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["overlaps"] == []
    assert "warnings" not in data

    # MCP
    srv = cns_mcp.EosMcpServer(repo_root=repo, profile="full")
    res = cns_mcp._tool_claim(
        srv,
        {"card_id": "S1-02", "epic": "EPIC_001_CLN", "agent": "agent-b", "owns_paths": ["src/pkg/mod.py"]},
    )
    assert res["ok"] is True
    assert res["overlaps"] == []
    assert "warnings" not in res

    # Python API
    w_out: list[str] = []
    o_out: list[dict[str, object]] = []
    epic.claim_card(
        ep,
        "S1-03",
        agent="agent-c",
        owns_paths=["src/routes/api.py"],
        warnings_out=w_out,
        overlaps_out=o_out,
        ack_precedence="test",
    )
    assert w_out == []
    assert o_out == []


def test_intra_epic_cross_worktree_structured_overlaps_cli_and_mcp(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, strict_path_locks=False)
    ep_dir, ep = _create_epic(repo, "EPIC_001_XWT")
    _create_card(ep, "S1-01", owns_paths=["src/pkg/mod.py"])
    _create_card(ep, "S1-02", owns_paths=["src/pkg"])
    _create_card(ep, "S1-03", owns_paths=["src/pkg/mod.py"])

    wt1 = tmp_path / "wt1"
    wt2 = tmp_path / "wt2"
    wt3 = tmp_path / "wt3"
    _git(repo, "worktree", "add", "-b", "feat/1", str(wt1))
    _git(repo, "worktree", "add", "-b", "feat/2", str(wt2))
    _git(repo, "worktree", "add", "-b", "feat/3", str(wt3))

    p1 = _cli_claim_json(
        repo, ep_dir, "S1-01", "agent-a",
        "--owns-paths", "src/pkg/mod.py",
        "--worktree", str(wt1), "--branch", "feat/1",
    )
    assert json.loads(p1.stdout)["overlaps"] == []

    # Distinct overlapping paths: claimed "src/pkg" vs other "src/pkg/mod.py"
    p2 = _cli_claim_json(
        repo, ep_dir, "S1-02", "agent-b",
        "--owns-paths", "src/pkg",
        "--worktree", str(wt2), "--branch", "feat/2",
    )
    assert "WARN:" in p2.stderr
    d2 = json.loads(p2.stdout)
    assert any("strict_path_locks" in w and "S1-01" in w for w in d2["warnings"])
    assert d2["overlaps"] == [
        {
            "path": "src/pkg",
            "other_path": "src/pkg/mod.py",
            "card": "S1-01",
            "holder": "agent-a",
            "kind": "cross_worktree",
        }
    ]

    # MCP cns_claim surfaces overlaps with both S1-01 and S1-02
    srv = cns_mcp.EosMcpServer(repo_root=repo, profile="full")
    r3 = cns_mcp._tool_claim(
        srv,
        {
            "card_id": "S1-03",
            "epic": "EPIC_001_XWT",
            "agent": "agent-c",
            "owns_paths": ["src/pkg/mod.py"],
            "worktree": str(wt3),
            "branch": "feat/3",
        },
    )
    assert r3["ok"] is True
    assert len(r3["warnings"]) == 2
    assert r3["overlaps"] == [
        {
            "path": "src/pkg/mod.py",
            "other_path": "src/pkg/mod.py",
            "card": "S1-01",
            "holder": "agent-a",
            "kind": "cross_worktree",
        },
        {
            "path": "src/pkg/mod.py",
            "other_path": "src/pkg",
            "card": "S1-02",
            "holder": "agent-b",
            "kind": "cross_worktree",
        },
    ]


def test_shared_additive_structured_overlaps_cli_and_mcp(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, shared_additive_paths=["src/routes/"])
    ep_dir, ep = _create_epic(repo, "EPIC_001_ADD")
    _create_card(ep, "S1-01", owns_paths=["src/routes/api.py"])
    _create_card(ep, "S1-02", owns_paths=["src/routes/"])
    _create_card(ep, "S1-03", owns_paths=["src/routes/api.py"])

    p1 = _cli_claim_json(repo, ep_dir, "S1-01", "agent-a", "--owns-paths", "src/routes/api.py")
    assert json.loads(p1.stdout)["overlaps"] == []

    p2 = _cli_claim_json(repo, ep_dir, "S1-02", "agent-b", "--owns-paths", "src/routes/")
    d2 = json.loads(p2.stdout)
    assert any("shares additive hub path" in w for w in d2["warnings"])
    assert d2["overlaps"] == [
        {
            "path": "src/routes",
            "other_path": "src/routes/api.py",
            "card": "S1-01",
            "holder": "agent-a",
            "kind": "shared_additive",
        }
    ]

    srv = cns_mcp.EosMcpServer(repo_root=repo, profile="full")
    r3 = cns_mcp._tool_claim(
        srv,
        {"card_id": "S1-03", "epic": "EPIC_001_ADD", "agent": "agent-c", "owns_paths": ["src/routes/api.py"]},
    )
    assert r3["ok"] is True
    assert r3["overlaps"] == [
        {
            "path": "src/routes/api.py",
            "other_path": "src/routes/api.py",
            "card": "S1-01",
            "holder": "agent-a",
            "kind": "shared_additive",
        },
        {
            "path": "src/routes/api.py",
            "other_path": "src/routes",
            "card": "S1-02",
            "holder": "agent-b",
            "kind": "shared_additive",
        },
    ]


def test_cross_epic_structured_overlaps_include_epic_field(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, shared_additive_paths=["src/routes/api.py"])
    ep1_dir, ep1 = _create_epic(repo, "EPIC_001_PUB")
    ep2_dir, ep2 = _create_epic(repo, "EPIC_002_PUB")
    _create_card(ep1, "S1-01", owns_paths=["src/shared.py", "src/routes/api.py"])
    _create_card(ep2, "S1-01", owns_paths=["src/shared.py", "src/routes/api.py"])

    wt1 = tmp_path / "x_wt1"
    wt2 = tmp_path / "x_wt2"
    _git(repo, "worktree", "add", "-b", "feat/x1", str(wt1))
    _git(repo, "worktree", "add", "-b", "feat/x2", str(wt2))

    _cli_claim_json(
        repo, ep1_dir, "S1-01", "agent-a",
        "--owns-paths", "src/shared.py", "src/routes/api.py",
        "--worktree", str(wt1), "--branch", "feat/x1",
    )
    p2 = _cli_claim_json(
        repo, ep2_dir, "S1-01", "agent-b",
        "--owns-paths", "src/shared.py", "src/routes/api.py",
        "--worktree", str(wt2), "--branch", "feat/x2",
    )
    d2 = json.loads(p2.stdout)
    assert any("cross-epic active card EPIC_001_PUB/S1-01" in w for w in d2["warnings"])
    assert any("shares additive hub path" in w and "EPIC_001_PUB/S1-01" in w for w in d2["warnings"])
    assert d2["overlaps"] == [
        {
            "path": "src/routes/api.py",
            "other_path": "src/routes/api.py",
            "card": "EPIC_001_PUB/S1-01",
            "holder": "agent-a",
            "kind": "shared_additive",
            "epic": "EPIC_001_PUB",
        },
        {
            "path": "src/shared.py",
            "other_path": "src/shared.py",
            "card": "EPIC_001_PUB/S1-01",
            "holder": "agent-a",
            "kind": "cross_worktree",
            "epic": "EPIC_001_PUB",
        },
    ]


def test_priv06_redacts_intra_epic_private_card_overlaps_and_errors(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, shared_additive_paths=["src/routes/api.py"])
    ep_dir, ep = _create_epic(repo, "EPIC_001_MIX")
    _create_card(ep, "S1-99", owns_paths=["src/pkg/secret_mod.py", "src/routes/api.py"], visibility="local_private")
    _create_card(ep, "S1-01", owns_paths=["src/pkg", "src/routes/api.py"])
    _create_card(ep, "S1-02", owns_paths=["src/pkg"])

    wt1 = tmp_path / "p_wt1"
    wt2 = tmp_path / "p_wt2"
    _git(repo, "worktree", "add", "-b", "feat/p1", str(wt1))
    _git(repo, "worktree", "add", "-b", "feat/p2", str(wt2))

    # Claim the private card first
    epic.claim_card(
        ep,
        "S1-99",
        agent="secret-holder",
        owns_paths=["src/pkg/secret_mod.py", "src/routes/api.py"],
        worktree=str(wt1),
        branch="feat/p1",
    )

    # Same-tree hard refusal must NOT leak private card id, holder, or path
    with pytest.raises(epic.CardClaimedError) as exc_info:
        epic.claim_card(
            ep,
            "S1-02",
            agent="pub-agent",
            owns_paths=["src/pkg"],
            worktree=str(wt1),
            branch="feat/p1",
            ack_precedence="test",
        )
    err_msg = str(exc_info.value)
    assert "S1-99" not in err_msg
    assert "secret-holder" not in err_msg
    assert "secret_mod.py" not in err_msg

    # Separate worktree CLI claim must redact BOTH warnings and overlaps
    p2 = _cli_claim_json(
        repo, ep_dir, "S1-01", "pub-agent",
        "--owns-paths", "src/pkg", "src/routes/api.py",
        "--worktree", str(wt2), "--branch", "feat/p2",
    )
    d2 = json.loads(p2.stdout)
    assert d2["overlaps"] == []
    blob = json.dumps(d2) + "\n" + p2.stderr
    assert "S1-99" not in blob
    assert "secret-holder" not in blob
    assert "secret_mod.py" not in blob
    assert "details redacted" in p2.stderr
    assert any("details redacted" in w for w in d2["warnings"])


def test_priv06_redacts_cross_epic_private_and_allows_private_to_public(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, shared_additive_paths=["src/routes/api.py"])
    pub_dir, pub_ep = _create_epic(repo, "EPIC_001_PUB")
    priv_dir, priv_ep = _create_epic(repo, "EPIC_002_PRV", visibility="local_private")
    rpriv_dir, rpriv_ep = _create_epic(repo, "EPIC_003_RPR", visibility="repo_private")

    _create_card(priv_ep, "S2-01", owns_paths=["src/pkg/secret_file.py", "src/routes/api.py"])
    _create_card(rpriv_ep, "S3-01", owns_paths=["src/shared.py"])
    _create_card(pub_ep, "S1-01", owns_paths=["src/pkg", "src/routes/api.py", "src/shared.py"])
    _create_card(priv_ep, "S2-02", owns_paths=["src/pkg/secret_file.py"])

    wt1 = tmp_path / "c_wt1"
    wt2 = tmp_path / "c_wt2"
    wt3 = tmp_path / "c_wt3"
    wt4 = tmp_path / "c_wt4"
    for idx, wt in enumerate((wt1, wt2, wt3, wt4), start=1):
        _git(repo, "worktree", "add", "-b", f"feat/c{idx}", str(wt))

    epic.claim_card(
        priv_ep, "S2-01", agent="priv-bot",
        owns_paths=["src/pkg/secret_file.py", "src/routes/api.py"],
        worktree=str(wt1), branch="feat/c1",
    )
    epic.claim_card(
        rpriv_ep, "S3-01", agent="rpriv-bot",
        owns_paths=["src/shared.py"],
        worktree=str(wt2), branch="feat/c2",
    )

    # Public epic claiming overlapping paths via MCP (even full profile!) sees ZERO private details
    srv = cns_mcp.EosMcpServer(repo_root=repo, profile="full")
    res_pub = cns_mcp._tool_claim(
        srv,
        {
            "card_id": "S1-01",
            "epic": "EPIC_001_PUB",
            "agent": "pub-bot",
            "owns_paths": ["src/pkg", "src/routes/api.py", "src/shared.py"],
            "worktree": str(wt3),
            "branch": "feat/c3",
        },
    )
    assert res_pub["ok"] is True
    assert res_pub["overlaps"] == []
    pub_blob = json.dumps(res_pub)
    for forbidden in ("EPIC_002_PRV", "S2-01", "priv-bot", "secret_file.py", "EPIC_003_RPR", "S3-01", "rpriv-bot"):
        assert forbidden not in pub_blob, f"leaked {forbidden!r} in {pub_blob}"
    assert any("details redacted" in w for w in res_pub["warnings"])

    # Private -> Public direction IS allowed under PRIV-06
    p_priv = _cli_claim_json(
        repo, priv_dir, "S2-02", "priv-bot-2",
        "--owns-paths", "src/pkg/secret_file.py",
        "--worktree", str(wt4), "--branch", "feat/c4",
    )
    d_priv = json.loads(p_priv.stdout)
    cards_seen = {ov["card"] for ov in d_priv["overlaps"]}
    assert "EPIC_001_PUB/S1-01" in cards_seen
    assert "S2-01" in cards_seen


def test_mcp_sidecar_scope_map_defense_in_depth_redacts_overlaps_and_warnings(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pub_dir, pub_ep = _create_epic(repo, "EPIC_001_PUB")
    side_dir, side_ep = _create_epic(repo, "EPIC_002_SID")
    _create_card(side_ep, "S4-01", owns_paths=["src/shared.py"])
    _create_card(pub_ep, "S1-01", owns_paths=["src/shared.py"])

    # Mark EPIC_002_SID/S4-01 as local_private strictly via .cns-local sidecar scope map
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_002_SID/_cns/work/S4-01.md": "local_private",
                },
            }
        ),
        encoding="utf-8",
    )

    wt1 = tmp_path / "s_wt1"
    wt2 = tmp_path / "s_wt2"
    _git(repo, "worktree", "add", "-b", "feat/s1", str(wt1))
    _git(repo, "worktree", "add", "-b", "feat/s2", str(wt2))

    epic.claim_card(
        side_ep, "S4-01", agent="side-holder",
        owns_paths=["src/shared.py"],
        worktree=str(wt1), branch="feat/s1",
    )

    srv = cns_mcp.EosMcpServer(repo_root=repo, profile="full")
    res = cns_mcp._tool_claim(
        srv,
        {
            "card_id": "S1-01",
            "epic": "EPIC_001_PUB",
            "agent": "pub-holder",
            "owns_paths": ["src/shared.py"],
            "worktree": str(wt2),
            "branch": "feat/s2",
        },
    )
    assert res["ok"] is True
    assert res["overlaps"] == []
    blob = json.dumps(res)
    for forbidden in ("EPIC_002_SID", "S4-01", "side-holder"):
        assert forbidden not in blob, f"leaked {forbidden!r} in {blob}"
    assert any("details redacted" in w for w in res["warnings"])


def test_direct_viewer_scope_redacts_repo_private_overlap(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _ep_dir, ep = _create_epic(repo, "EPIC_001_RPR", visibility="repo_private")
    _create_card(ep, "S1-01", owns_paths=["src/shared.py"])
    _create_card(ep, "S1-02", owns_paths=["src/shared.py"])

    wt1 = tmp_path / "v_wt1"
    wt2 = tmp_path / "v_wt2"
    _git(repo, "worktree", "add", "-b", "feat/v1", str(wt1))
    _git(repo, "worktree", "add", "-b", "feat/v2", str(wt2))

    epic.claim_card(ep, "S1-01", agent="holder-1", owns_paths=["src/shared.py"], worktree=str(wt1), branch="feat/v1")

    w_out: list[str] = []
    o_out: list[dict[str, object]] = []
    pub_viewer = cns_storage.ViewerContext.public_only()
    epic.claim_card(
        ep,
        "S1-02",
        agent="holder-2",
        owns_paths=["src/shared.py"],
        worktree=str(wt2),
        branch="feat/v2",
        warnings_out=w_out,
        overlaps_out=o_out,
        viewer=pub_viewer,
    )
    assert o_out == []
    joined = " ".join(w_out)
    assert "S1-01" not in joined
    assert "holder-1" not in joined
    assert "src/shared.py" not in joined
    assert "details redacted" in joined


def test_p1_r27_2_policy_private_tags_redacted_in_cli_and_mcp_even_with_duplicate_bare_card_id(
    tmp_path: Path,
) -> None:
    """P1-R27-2: tags:[crm] cards redact overlaps/errors in CLI & MCP even when another epic shares the bare card ID."""
    repo = _init_repo(tmp_path)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    ep_dir, ep = _create_epic(repo, "EPIC_001_MIX")
    _pub2_dir, pub2 = _create_epic(repo, "EPIC_002_PUB")

    # Card S1-99 in EPIC_001_MIX has NO explicit visibility: local_private, only tags: [crm]
    _create_card(ep, "S1-99", owns_paths=["src/pkg/secret_crm.py"])
    s99_path = ep.work / "S1-99.md"
    s99_text = s99_path.read_text(encoding="utf-8")
    assert s99_text.startswith("---\n")
    s99_path.write_text(
        s99_text.replace("---\n", "---\ntags: [crm]\n", 1),
        encoding="utf-8",
    )
    _create_card(ep, "S1-01", owns_paths=["src/pkg"])
    _create_card(ep, "S1-02", owns_paths=["src/pkg"])
    # Duplicate bare card ID S1-99 in another public epic (tests oos_card_uids full-UID matching in cns_mcp)
    _create_card(pub2, "S1-99", owns_paths=["src/other.py"])

    wt1 = tmp_path / "r27_wt1"
    wt2 = tmp_path / "r27_wt2"
    wt3 = tmp_path / "r27_wt3"
    for idx, wt in enumerate((wt1, wt2, wt3), start=1):
        _git(repo, "worktree", "add", "-b", f"feat/r27_{idx}", str(wt))

    epic.claim_card(
        ep,
        "S1-99",
        agent="crm-secret-holder",
        owns_paths=["src/pkg/secret_crm.py"],
        worktree=str(wt1),
        branch="feat/r27_1",
    )

    # 1. Same-worktree claim must NOT disclose S1-99, crm-secret-holder, or secret_crm.py
    with pytest.raises(epic.CardClaimedError) as exc_info:
        epic.claim_card(
            ep,
            "S1-02",
            agent="pub-agent",
            owns_paths=["src/pkg"],
            worktree=str(wt1),
            branch="feat/r27_1",
            ack_precedence="test",
            viewer=cns_storage.ViewerContext.public_only(),
        )
    msg = str(exc_info.value)
    assert "S1-99" not in msg
    assert "crm-secret-holder" not in msg
    assert "secret_crm.py" not in msg

    # 2. Separate worktree CLI claim redacts overlaps + warnings
    p_cli = _cli_claim_json(
        repo, ep_dir, "S1-01", "pub-agent",
        "--owns-paths", "src/pkg",
        "--worktree", str(wt2), "--branch", "feat/r27_2",
    )
    d_cli = json.loads(p_cli.stdout)
    assert d_cli["overlaps"] == []
    blob_cli = json.dumps(d_cli) + "\n" + p_cli.stderr
    assert "S1-99" not in blob_cli
    assert "crm-secret-holder" not in blob_cli
    assert "secret_crm.py" not in blob_cli

    # 3. MCP cns_claim with allowed_scopes={"public"} and duplicate bare S1-99 in EPIC_002_PUB
    srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes={"public"})
    resp = srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 77,
            "method": "tools/call",
            "params": {
                "name": "cns_claim",
                "arguments": {
                    "epic": "EPIC_001_MIX",
                    "card_id": "S1-02",
                    "agent": "pub-mcp-agent",
                    "owns_paths": ["src/pkg"],
                    "worktree": str(wt3),
                    "branch": "feat/r27_3",
                },
            },
        }
    )
    assert resp is not None and not resp["result"].get("isError"), resp
    mcp_res = json.loads(resp["result"]["content"][0]["text"])
    assert [ov["card"] for ov in mcp_res["overlaps"]] == ["S1-01"]
    blob_mcp = json.dumps(mcp_res)
    assert "S1-99" not in blob_mcp
    assert "crm-secret-holder" not in blob_mcp
    assert "secret_crm.py" not in blob_mcp
    assert any("details redacted" in w for w in mcp_res.get("warnings") or [])


def test_p1_r28_2_mcp_epic_scope_info_clamps_policy_private_epic_and_scalar_tags(
    tmp_path: Path,
) -> None:
    """P1-R28-2: EPIC.md with tags:[crm] (or scalar tags: crm) is hidden from public MCP overview and cns_claim."""
    repo = _init_repo(tmp_path)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    ep_dir, ep = _create_epic(repo, "EPIC_010_CRM")
    epic_md = ep_dir / "_cns" / "EPIC.md"
    epic_md.write_text(
        epic_md.read_text(encoding="utf-8").replace("---\n", "---\nscope_id: public\ntags: crm\n", 1),
        encoding="utf-8",
    )
    _create_card(ep, "S1-01", owns_paths=["src/pkg/secret_crm.py"])

    is_priv, ep_sc = cns_mcp._epic_scope_info(repo, ep)
    assert is_priv is True
    assert ep_sc == cns_storage.SCOPE_LOCAL_PRIVATE

    srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes={"public"})
    ov_resp = srv.handle_message(
        {"jsonrpc": "2.0", "id": 81, "method": "tools/call", "params": {"name": "cns_overview", "arguments": {}}}
    )
    assert ov_resp is not None and not ov_resp["result"].get("isError")
    assert "EPIC_010_CRM" not in ov_resp["result"]["content"][0]["text"]

    cl_resp = srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 82,
            "method": "tools/call",
            "params": {
                "name": "cns_claim",
                "arguments": {"epic": "EPIC_010_CRM", "card_id": "S1-01", "agent": "pub-agent"},
            },
        }
    )
    assert cl_resp is not None and cl_resp["result"].get("isError") is True
    cl_payload = json.loads(cl_resp["result"]["content"][0]["text"])
    assert cl_payload["error_type"] in ("PrivacyPolicyError", "ArtifactLockedError", "CnsError")


def test_p1_r29_2_board_scope_stale_site_and_isolated_visibility_narrowing(
    tmp_path: Path,
) -> None:
    """P1-R29-2: policy-private EPIC.md clamps collect_private_board_scope/cns_site, and scope_id:public + visibility:mount:vault narrows to mount:vault."""
    import cns_privacy
    import cns_site
    import streams as streams_mod

    repo = _init_repo(tmp_path)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    ep_crm_dir, ep_crm = _create_epic(repo, "EPIC_010_CRM")
    crm_md = ep_crm_dir / "_cns" / "EPIC.md"
    crm_md.write_text(
        crm_md.read_text(encoding="utf-8").replace("---\n", "---\nscope_id: public\ntags: \"public, crm\"\n", 1),
        encoding="utf-8",
    )
    _create_card(ep_crm, "S1-CRM-ONLY", owns_paths=["src/crm.py"])

    ep_mnt_dir, ep_mnt = _create_epic(repo, "EPIC_020_MNT")
    mnt_md = ep_mnt_dir / "_cns" / "EPIC.md"
    mnt_md.write_text(
        mnt_md.read_text(encoding="utf-8").replace("---\n", "---\nscope_id: public\nvisibility: mount:vault\n", 1),
        encoding="utf-8",
    )

    # 1. streams._derive_item_scope_id narrows public + visibility:mount:vault -> mount:vault and unknown -> local_private
    assert streams_mod._derive_item_scope_id(explicit_scope="public", visibility="mount:vault") == "mount:vault"
    assert streams_mod._derive_item_scope_id(explicit_scope="mount:vault", visibility="mount:other") == "local_private"
    assert streams_mod._derive_item_scope_id(explicit_scope=None, visibility="confidential") == "local_private"
    assert cns_privacy.card_has_local_private_policy({"visibility": "mount:vault"}, repo) is False

    # 2. _epic_scope_info preserves mount:vault (NOT public!) for EPIC_020_MNT
    is_priv_m, sc_m = cns_mcp._epic_scope_info(repo, ep_mnt)
    assert is_priv_m is True
    assert sc_m == "mount:vault"

    # 3. collect_private_board_scope & cns_site._resolve_epic_stream_scope clamp EPIC_010_CRM
    pub_v = cns_storage.ViewerContext.public_only()
    board_scope = streams_mod.collect_private_board_scope(repo, viewer=pub_v)
    assert "EPIC_010_CRM" in board_scope["priv_epic_names"]
    assert "EPIC_010_CRM/S1-CRM-ONLY" in board_scope["priv_card_uids"]
    assert "EPIC_020_MNT" in board_scope["priv_epic_names"]

    site_priv, site_sc = cns_site._resolve_epic_stream_scope(
        repo, ep_crm_dir, {"scope_id": "public", "tags": "public, crm"}
    )
    assert site_priv is True
    assert site_sc == "local_private"
