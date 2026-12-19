"""Regression tests for Verifier Round-8 finding P1-R8-1(b)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
if str(FW) not in sys.path:
    sys.path.insert(0, str(FW))

import cns_bulk  # noqa: E402
import cns_mcp  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _write_epic(ep_dir: Path, epic_id: str, *, extra_meta: dict | None = None) -> None:
    meta_dir = ep_dir / "_cns"
    (meta_dir / "work").mkdir(parents=True, exist_ok=True)
    meta: dict = {"id": epic_id, "title": epic_id, "status": "active"}
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    (meta_dir / "EPIC.md").write_text(f"---\n{fm}\n---\n\n# {epic_id}\n", encoding="utf-8")


def _write_card(
    ep_dir: Path,
    card_id: str,
    title: str,
    *,
    status: str = "todo",
    body: str = "Card body.",
    extra_meta: dict | None = None,
) -> Path:
    work = ep_dir / "_cns" / "work"
    work.mkdir(parents=True, exist_ok=True)
    meta: dict = {
        "id": card_id,
        "title": title,
        "stage": "S1",
        "status": status,
        "risk": "low",
        "estimated_effort": "S",
        "tags": ["feat"],
    }
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    out = work / f"{card_id}.md"
    out.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    return out


def _make_r8_repo(tmp_path: Path, *, posture: str = "private_team") -> Path:
    repo = tmp_path / f"r8_mcp_{posture}"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": f"r8_mcp_{posture}",
        "privacy": {"repo_posture": posture},
        "streams": [
            {
                "id": "team_stream",
                "kind": "epics_dir",
                "path": "specs/team",
                "visibility": "repo_private",
            },
            {
                "id": "local_stream_non_dot",
                "kind": "epics_dir",
                "path": "specs/secret_local",
                "private": True,
            },
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    # 1. Public epic with:
    #    - public card S1-PUB
    #    - explicit card-level repo_private card S1-CRD
    #    - mixed private: true + scope_id: repo_private card S1-MIX (MUST stay local_private!)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(pub_ep, "S1-PUB", "PublicVisibleCard", body="PUB_SENTINEL", extra_meta={"visibility": "public"})
    _write_card(pub_ep, "S1-CRD", "CardLevelRepoPrivCard", body="CRD_RP_SENTINEL", extra_meta={"visibility": "repo_private"})
    _write_card(
        pub_ep,
        "S1-MIX",
        "MixedLocalPrivCard",
        body="MIX_LP_SENTINEL",
        extra_meta={"private": True, "scope_id": "repo_private"},
    )

    # 2. Stream-inherited repo_private epic (no visibility key on EPIC.md or card)
    team_ep = repo / "specs" / "team" / "EPIC_002_STR"
    _write_epic(team_ep, "EPIC_002_STR")
    _write_card(team_ep, "S1-STR", "StreamInheritedTeamCard", body="STR_RP_SENTINEL")

    # 3. Direct EPIC.md + card visibility: repo_private
    rpd_ep = repo / "specs" / "EPIC_005_RPD"
    _write_epic(rpd_ep, "EPIC_005_RPD", extra_meta={"visibility": "repo_private"})
    _write_card(rpd_ep, "S1-RPD", "DirectEpicRepoPrivCard", body="RPD_RP_SENTINEL", extra_meta={"visibility": "repo_private"})

    # 4. Dot-prefixed local_private epic
    lp_dot = repo / ".cns-local" / "streams" / "EPIC_900_PRV"
    _write_epic(lp_dot, "EPIC_900_PRV", extra_meta={"private": True, "visibility": "local_private"})
    _write_card(lp_dot, "S1-LOC", "LocalDotPrivateCard", body="LOC_DOT_SENTINEL")

    # 5. Non-dot private: true stream epic
    lp_nd = repo / "specs" / "secret_local" / "EPIC_902_LOC"
    _write_epic(lp_nd, "EPIC_902_LOC")
    _write_card(lp_nd, "S1-LND", "LocalNonDotPrivateCard", body="LOC_ND_SENTINEL")

    return repo


def _call_mcp(server: cns_mcp.CnsMcpServer, tool: str, args: dict) -> tuple[bool, dict]:
    resp = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
    )
    assert resp is not None
    res = resp.get("result") or {}
    is_err = bool(res.get("isError"))
    content = res.get("content") or []
    txt = content[0]["text"] if content else "{}"
    try:
        payload = json.loads(txt)
    except json.JSONDecodeError:
        payload = {"error": txt}
    return is_err, payload


def _assert_no_local_private(dump: str) -> None:
    for tok in (
        "EPIC_900_PRV",
        "EPIC_902_LOC",
        "S1-LOC",
        "S1-LND",
        "S1-MIX",
        "LOC_DOT_SENTINEL",
        "LOC_ND_SENTINEL",
        "MIX_LP_SENTINEL",
    ):
        assert tok not in dump, f"local_private token {tok!r} leaked"


def _assert_no_repo_private(dump: str) -> None:
    for tok in ("EPIC_002_STR", "EPIC_005_RPD", "S1-STR", "S1-RPD", "S1-CRD"):
        assert tok not in dump, f"repo_private token {tok!r} leaked"


@pytest.mark.parametrize("posture", ["private_team", "local_only"])
def test_p1_r8_1b_mcp_public_only_hides_repo_private_and_local_private(tmp_path: Path, posture: str) -> None:
    repo = _make_r8_repo(tmp_path, posture=posture)
    pub_srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])

    # Even with explicit exclude_private=False and include_private=True, public-only token stays strictly public.
    is_err, nb = _call_mcp(pub_srv, "cns_next_batch", {"exclude_private": False})
    assert not is_err
    nb_dump = json.dumps(nb)
    assert "EPIC_001_PUB/S1-PUB" in nb_dump
    _assert_no_repo_private(nb_dump)
    _assert_no_local_private(nb_dump)
    assert nb["exclude_private"] is True

    is_err, hyg = _call_mcp(pub_srv, "cns_backlog_hygiene", {"exclude_private": False, "include_private": True})
    assert not is_err
    hyg_dump = json.dumps(hyg)
    assert hyg["summary"]["total_cards"] == 1
    assert "private_summary" not in hyg
    _assert_no_repo_private(hyg_dump)
    _assert_no_local_private(hyg_dump)
    assert hyg["exclude_private"] is True

    is_err, bulk = _call_mcp(
        pub_srv,
        "cns_bulk_preview",
        {"all_epics": True, "exclude_private": False, "include_private": True, "add_tags": ["t"]},
    )
    assert not is_err
    bulk_uids = [c.get("uid") for c in bulk.get("matched_cards") or []]
    assert bulk_uids == ["EPIC_001_PUB/S1-PUB"]
    _assert_no_local_private(json.dumps(bulk))
    assert bulk["exclude_private"] is True


@pytest.mark.parametrize("posture", ["private_team", "local_only"])
def test_p1_r8_1b_mcp_repo_private_viewer_gets_both_forms_not_local_private(tmp_path: Path, posture: str) -> None:
    repo = _make_r8_repo(tmp_path, posture=posture)
    rp_srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private"])

    # 1. cns_next_batch with exclude_private=False
    is_err, nb = _call_mcp(rp_srv, "cns_next_batch", {"exclude_private": False})
    assert not is_err
    nb_dump = json.dumps(nb)
    for uid in ("EPIC_001_PUB/S1-PUB", "EPIC_001_PUB/S1-CRD", "EPIC_002_STR/S1-STR", "EPIC_005_RPD/S1-RPD"):
        assert uid in nb_dump, f"missing {uid} in cns_next_batch"
    _assert_no_local_private(nb_dump)
    assert nb["exclude_private"] is True

    # 2. cns_backlog_hygiene with exclude_private=False, include_private=True
    is_err, hyg = _call_mcp(rp_srv, "cns_backlog_hygiene", {"exclude_private": False, "include_private": True})
    assert not is_err
    hyg_dump = json.dumps(hyg)
    assert "EPIC_001_PUB" in hyg_dump
    assert "EPIC_002_STR" in hyg_dump
    assert "EPIC_005_RPD" in hyg_dump
    assert hyg["summary"]["total_cards"] == 1
    assert hyg["private_summary"]["total_cards"] == 3
    priv_epics = {row.get("epic") for row in hyg.get("private_per_epic") or []}
    assert {"EPIC_001_PUB", "EPIC_002_STR", "EPIC_005_RPD"} == priv_epics
    _assert_no_local_private(hyg_dump)
    assert hyg["exclude_private"] is True

    # 3. cns_bulk_preview with include_private=True, exclude_private=False
    is_err, bulk = _call_mcp(
        rp_srv,
        "cns_bulk_preview",
        {"all_epics": True, "include_private": True, "exclude_private": False, "add_tags": ["t"]},
    )
    assert not is_err
    bulk_uids = {c.get("uid") for c in bulk.get("matched_cards") or []}
    assert bulk_uids == {
        "EPIC_001_PUB/S1-PUB",
        "EPIC_001_PUB/S1-CRD",
        "EPIC_002_STR/S1-STR",
        "EPIC_005_RPD/S1-RPD",
    }
    _assert_no_local_private(json.dumps(bulk))
    assert bulk["exclude_private"] is True

    # 4. cns_bulk_preview with include_private=False, exclude_private=False treats all clean repo_private forms consistently
    is_err, bulk_no_incl = _call_mcp(
        rp_srv,
        "cns_bulk_preview",
        {"all_epics": True, "include_private": False, "exclude_private": False, "add_tags": ["t"]},
    )
    assert not is_err
    bulk_no_incl_uids = {c.get("uid") for c in bulk_no_incl.get("matched_cards") or []}
    assert bulk_no_incl_uids == {
        "EPIC_001_PUB/S1-PUB",
        "EPIC_001_PUB/S1-CRD",
        "EPIC_002_STR/S1-STR",
        "EPIC_005_RPD/S1-RPD",
    }
    _assert_no_local_private(json.dumps(bulk_no_incl))


def test_p1_r8_1b_mcp_explicit_restrictions_and_local_private_epic_blocks(tmp_path: Path) -> None:
    repo = _make_r8_repo(tmp_path, posture="private_team")
    rp_srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private"])

    # Explicit exclude_private=True MUST hide repo_private even on repo_private server
    is_err, nb_excl = _call_mcp(rp_srv, "cns_next_batch", {"exclude_private": True})
    assert not is_err
    _assert_no_repo_private(json.dumps(nb_excl))
    _assert_no_local_private(json.dumps(nb_excl))

    is_err, hyg_excl = _call_mcp(rp_srv, "cns_backlog_hygiene", {"exclude_private": True, "include_private": True})
    assert not is_err
    assert hyg_excl["summary"]["total_cards"] == 1
    assert "private_summary" not in hyg_excl
    _assert_no_repo_private(json.dumps(hyg_excl))
    _assert_no_local_private(json.dumps(hyg_excl))

    is_err, bulk_excl = _call_mcp(
        rp_srv,
        "cns_bulk_preview",
        {"all_epics": True, "exclude_private": True, "include_private": True, "add_tags": ["t"]},
    )
    assert not is_err
    assert [c.get("uid") for c in bulk_excl.get("matched_cards") or []] == ["EPIC_001_PUB/S1-PUB"]

    # Explicit scopes=["public"] narrowing via handler args MUST hide repo_private across all 3 tools
    nb_sc = cns_mcp._tool_next_batch(rp_srv, {"exclude_private": False, "scopes": ["public"]})
    _assert_no_repo_private(json.dumps(nb_sc))
    _assert_no_local_private(json.dumps(nb_sc))

    hyg_sc = cns_mcp._tool_backlog_hygiene(
        rp_srv,
        {"exclude_private": False, "include_private": True, "scopes": ["public"]},
    )
    assert hyg_sc["summary"]["total_cards"] == 1
    assert "private_summary" not in hyg_sc
    _assert_no_repo_private(json.dumps(hyg_sc))
    _assert_no_local_private(json.dumps(hyg_sc))

    bulk_sc = cns_mcp._tool_bulk_preview(
        rp_srv,
        {"all_epics": True, "exclude_private": False, "include_private": True, "scopes": ["public"], "add_tags": ["t"]},
    )
    assert [c.get("uid") for c in bulk_sc.get("matched_cards") or []] == ["EPIC_001_PUB/S1-PUB"]

    # Explicit local_private epic target MUST fail closed
    is_err, err_hyg = _call_mcp(
        rp_srv,
        "cns_backlog_hygiene",
        {"epic": "EPIC_902_LOC", "exclude_private": False, "include_private": True},
    )
    assert is_err
    _assert_no_local_private(json.dumps(err_hyg).replace("EPIC_902_LOC", ""))

    is_err, err_bulk = _call_mcp(
        rp_srv,
        "cns_bulk_preview",
        {"epic": "EPIC_900_PRV", "exclude_private": False, "include_private": True, "add_tags": ["t"]},
    )
    assert is_err
    _assert_no_local_private(json.dumps(err_bulk).replace("EPIC_900_PRV", ""))

    # Readonly profile MUST stay public-only even with allowed_scopes=["public", "repo_private"]
    ro_srv = cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["public", "repo_private"])
    is_err, nb_ro = _call_mcp(ro_srv, "cns_next_batch", {"exclude_private": False})
    assert not is_err
    _assert_no_repo_private(json.dumps(nb_ro))
    _assert_no_local_private(json.dumps(nb_ro))

    # Direct cns_bulk with viewer=public_only and viewer=None/include_private=False stays strictly public
    bulk_pub = cns_bulk.run_bulk_card_operation(
        repo,
        all_epics=True,
        include_private=False,
        add_tags=["t"],
        apply=False,
        viewer=cns_storage.ViewerContext.public_only(),
        epic_mod=epic_mod,
    )
    assert [c.get("uid") for c in bulk_pub.get("matched_cards") or []] == ["EPIC_001_PUB/S1-PUB"]

    bulk_def = cns_bulk.run_bulk_card_operation(
        repo,
        all_epics=True,
        include_private=False,
        add_tags=["t"],
        apply=False,
        epic_mod=epic_mod,
    )
    assert [c.get("uid") for c in bulk_def.get("matched_cards") or []] == ["EPIC_001_PUB/S1-PUB"]
