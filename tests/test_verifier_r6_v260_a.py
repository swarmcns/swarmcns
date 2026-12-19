"""Regression tests for Verifier Round-6 findings P0-R6-1(b) and P1-R6-1."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
if str(FW) not in sys.path:
    sys.path.insert(0, str(FW))

import cns_backlog  # noqa: E402
import cns_bulk  # noqa: E402
import cns_hygiene  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_replay  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams as streams_mod  # noqa: E402


def _init_git_repo(repo: Path, *, with_remote: bool = False) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    if with_remote:
        subprocess.run(
            ["git", "remote", "add", "origin", "https://example.com/org/repo.git"],
            cwd=repo,
            check=True,
            capture_output=True,
        )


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
        "owner": None,
        "depends_on": [],
        "decisions": [],
        "spec": [],
        "evidence": [],
        "tags": [],
        "created": "2026-12-19",
        "updated": "2026-12-19 02:00",
    }
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    path = work / f"{card_id}.md"
    path.write_text(f"---\n{fm}\n---\n\n# {card_id} — {title}\n\n{body}\n", encoding="utf-8")
    return path


def _call_mcp(server: cns_mcp.CnsMcpServer, tool_name: str, arguments: dict) -> tuple[bool, dict]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
    )
    res = resp.get("result") or {}
    is_err = bool(res.get("isError"))
    content = res.get("content") or []
    txt = content[0]["text"] if content else "{}"
    return is_err, json.loads(txt)


def test_card_has_local_private_policy_distinguishes_repo_private_and_mounts(tmp_path: Path) -> None:
    repo = tmp_path / "policy_repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "policy_repo",
        "privacy": {"repo_posture": "public"},
        "streams": [
            {"id": "team_stream", "kind": "epics_dir", "path": "specs/team", "visibility": "repo_private"},
            {"id": "local_stream", "kind": "epics_dir", "path": "internal/local", "visibility": "local_private"},
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    team_ep = repo / "specs" / "team" / "EPIC_002_TEAM"
    local_ep = repo / "internal" / "local" / "EPIC_003_LOC"
    _write_epic(team_ep, "EPIC_002_TEAM")
    _write_epic(local_ep, "EPIC_003_LOC")

    # Clean repo_private and mount:* are NOT local_private even on public posture
    assert cns_privacy.card_has_local_private_policy({"visibility": "repo_private"}, repo) is False
    assert cns_privacy.card_has_local_private_policy({"scope_id": "repo_private"}, repo) is False
    assert cns_privacy.card_has_local_private_policy(
        {"visibility": "repo_private", "scope_id": "repo_private"}, repo, epic_root=team_ep
    ) is False
    assert cns_privacy.card_has_local_private_policy({"scope_id": "mount:vault"}, repo) is False
    assert cns_privacy.card_has_local_private_policy({"stream": "team_stream"}, repo, epic_root=team_ep) is False

    # Genuine local_private markers return True
    assert cns_privacy.card_has_local_private_policy({"private": True, "scope_id": "repo_private"}, repo) is True
    assert cns_privacy.card_has_local_private_policy({"is_private": True, "scope_id": "repo_private"}, repo) is True
    assert cns_privacy.card_has_local_private_policy({"visibility": "local_private", "scope_id": "repo_private"}, repo) is True
    assert cns_privacy.card_has_local_private_policy({"visibility": "private"}, repo) is True
    assert cns_privacy.card_has_local_private_policy({"scope_id": "local_private"}, repo) is True
    assert cns_privacy.card_has_local_private_policy({"tags": ["crm"], "scope_id": "repo_private"}, repo) is True
    assert cns_privacy.card_has_local_private_policy({"visibility": "public"}, repo, epic_root=local_ep) is True


def test_p0_r6_1b_stream_inherited_repo_private_and_resources_read(tmp_path: Path) -> None:
    repo = tmp_path / "r6_stream_repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "r6_stream_repo",
        "privacy": {"repo_posture": "private_team"},
        "streams": [
            {
                "id": "team_stream",
                "kind": "epics_dir",
                "path": "specs/team",
                "visibility": "repo_private",
            }
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    ep_dir = repo / "specs" / "team" / "EPIC_002_STR"
    _write_epic(ep_dir, "EPIC_002_STR")
    _write_card(ep_dir, "S1-STR", "StreamInheritedTeamCard", body="TEAM_ONLY_SENTINEL")

    # Public viewer must NOT see stream-inherited repo_private across snapshot or MCP tools
    pub_snap = streams_mod.collect_repo_snapshot(repo, viewer=cns_storage.ViewerContext.public_only(), epic_mod=epic_mod)
    assert all(it.get("id") != "S1-STR" for it in pub_snap.get("items") or [])

    pub_srv = cns_mcp.CnsMcpServer(repo, profile="owner_readonly", allowed_scopes=["public"])
    is_err, ready_pub = _call_mcp(pub_srv, "cns_ready", {})
    assert not is_err
    assert all(c.get("id") != "S1-STR" for c in ready_pub.get("cards") or [])

    is_err, _val_pub = _call_mcp(pub_srv, "cns_validate", {"epic": "EPIC_002_STR"})
    assert is_err

    is_err, read_pub = _call_mcp(pub_srv, "cns_card_read", {"epic": "EPIC_002_STR", "card_id": "S1-STR"})
    assert is_err
    assert "TEAM_ONLY_SENTINEL" not in json.dumps(read_pub)

    is_err, search_pub = _call_mcp(pub_srv, "cns_search", {"query": "StreamInheritedTeamCard"})
    assert not is_err
    assert all(c.get("id") != "S1-STR" for c in search_pub.get("cards") or [])

    # public + repo_private viewer MUST see S1-STR
    team_srv = cns_mcp.CnsMcpServer(repo, profile="owner_readonly", allowed_scopes=["public", "repo_private"])
    is_err, ready_team = _call_mcp(team_srv, "cns_ready", {})
    assert not is_err
    assert any(c.get("id") == "S1-STR" for c in ready_team.get("cards") or [])

    is_err, _val_team = _call_mcp(team_srv, "cns_validate", {"epic": "EPIC_002_STR"})
    assert not is_err

    is_err, read_team = _call_mcp(team_srv, "cns_card_read", {"epic": "EPIC_002_STR", "card_id": "S1-STR"})
    assert not is_err
    assert "TEAM_ONLY_SENTINEL" in read_team.get("body", "")

    # resources/read with public + local_private MUST keep eff_bin_excl=True (cannot bypass repo_private exclusion)
    lp_srv = cns_mcp.CnsMcpServer(repo, profile="owner_readonly", allowed_scopes=["public", "local_private"])
    _eff_v, _gate_excl, eff_bin_excl = cns_mcp._resolve_resource_viewer(lp_srv)
    assert eff_bin_excl is True

    captured_finops: list[bool] = []
    captured_trust: list[bool] = []
    orig_finops = cns_mcp._read_resource_finops
    orig_trust = cns_mcp._tool_trust_status

    def _spy_finops(srv, *, exclude_private_requested, viewer=None):
        captured_finops.append(bool(exclude_private_requested))
        return orig_finops(srv, exclude_private_requested=exclude_private_requested, viewer=viewer)

    def _spy_trust(srv, args, *, _for_resource=False):
        captured_trust.append(bool(args.get("exclude_private")))
        return orig_trust(srv, args, _for_resource=_for_resource)

    with (
        patch.object(cns_mcp, "_read_resource_finops", side_effect=_spy_finops),
        patch.object(cns_mcp, "_tool_trust_status", side_effect=_spy_trust),
    ):
        lp_srv.handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": "cns://finops"}}
        )
        lp_srv.handle_message(
            {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "cns://trust"}}
        )
    assert captured_finops and captured_finops[-1] is True
    assert captured_trust and captured_trust[-1] is True


def test_p1_r6_1_private_team_clean_repo_private_accessible_mixed_blocked(tmp_path: Path) -> None:
    repo = tmp_path / "r6_team_repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "r6_team_repo",
        "privacy": {"repo_posture": "private_team"},
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    ep_dir = repo / "specs" / "EPIC_002_RPR"
    _write_epic(ep_dir, "EPIC_002_RPR", extra_meta={"visibility": "repo_private"})
    _write_card(
        ep_dir,
        "S1-TEAM",
        "CleanTeamCard",
        extra_meta={"visibility": "repo_private", "scope_id": "repo_private"},
    )
    _write_card(
        ep_dir,
        "S2-MIX",
        "MixedLocalPrivCard",
        extra_meta={"private": True, "visibility": "repo_private", "scope_id": "repo_private"},
    )

    team_viewer = cns_storage.ViewerContext.create("team", visible=frozenset({"public", "repo_private"}))

    bulk_res = cns_bulk.run_bulk_card_operation(
        repo,
        all_epics=True,
        include_private=True,
        add_tags=["t"],
        apply=False,
        viewer=team_viewer,
        epic_mod=epic_mod,
    )
    assert bulk_res["matched_count"] == 1
    matched_ids = [r.get("card_id") for r in bulk_res.get("matched_cards") or []]
    assert matched_ids == ["S1-TEAM"]
    assert "S2-MIX" not in json.dumps(bulk_res)

    hyg_res = cns_hygiene.audit_backlog_hygiene(
        repo,
        exclude_private=False,
        include_private=True,
        viewer=team_viewer,
        epic_mod=epic_mod,
    )
    assert hyg_res["private_summary"]["total_cards"] == 1
    hyg_dump = json.dumps(hyg_res)
    assert "S1-TEAM" in hyg_dump
    assert "S2-MIX" not in hyg_dump

    nb_res = cns_backlog.build_next_batch_audit(
        repo,
        exclude_private=False,
        viewer=team_viewer,
        epic_mod=epic_mod,
    )
    nb_dump = json.dumps(nb_res)
    assert "S1-TEAM" in nb_dump
    assert "S2-MIX" not in nb_dump


def test_p1_r6_1_public_and_default_postures_clean_repo_private_vs_mixed(tmp_path: Path) -> None:
    for posture_label, write_posture, with_remote in (
        ("public", "public", False),
        ("default_private_may_publish", None, True),
    ):
        repo = tmp_path / f"r6_{posture_label}"
        (repo / "cns").mkdir(parents=True)
        cfg: dict = {"repo_id": f"r6_{posture_label}"}
        if write_posture is not None:
            cfg["privacy"] = {"repo_posture": write_posture}
        (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        _init_git_repo(repo, with_remote=with_remote)

        ep_dir = repo / "specs" / "EPIC_002_RPR"
        _write_epic(ep_dir, "EPIC_002_RPR", extra_meta={"visibility": "repo_private"})
        _write_card(
            ep_dir,
            "S1-OK",
            "CleanRepoPrivOk",
            body="CLEAN_RP_BODY",
            extra_meta={
                "visibility": "repo_private",
                "scope_id": "repo_private",
                "persona": "architect",
            },
        )
        _write_card(
            ep_dir,
            "S2-MIX",
            "MixedLocalPrivBlocked",
            body="SECRET_LP_BODY",
            extra_meta={
                "private": True,
                "visibility": "repo_private",
                "scope_id": "repo_private",
                "persona": "secret_persona",
            },
        )

        team_viewer = cns_storage.ViewerContext.create("team", visible=frozenset({"public", "repo_private"}))
        team_srv = cns_mcp.CnsMcpServer(repo, profile="owner_readonly", allowed_scopes=["public", "repo_private"])

        # Snapshot
        snap = streams_mod.collect_repo_snapshot(repo, viewer=team_viewer, epic_mod=epic_mod)
        snap_ids = {it.get("id") for it in snap.get("items") or []}
        assert "S1-OK" in snap_ids, posture_label
        assert "S2-MIX" not in snap_ids, posture_label
        s1_item = next(it for it in snap["items"] if it.get("id") == "S1-OK")
        assert s1_item.get("scope_id") == "repo_private", posture_label

        # cns_ready
        is_err, ready = _call_mcp(team_srv, "cns_ready", {})
        assert not is_err, posture_label
        ready_ids = {c.get("id") for c in ready.get("cards") or []}
        assert "S1-OK" in ready_ids, posture_label
        assert "S2-MIX" not in ready_ids, posture_label

        # cns_card_read
        is_err, read_ok = _call_mcp(team_srv, "cns_card_read", {"epic": "EPIC_002_RPR", "card_id": "S1-OK"})
        assert not is_err, posture_label
        assert "CLEAN_RP_BODY" in read_ok.get("body", ""), posture_label
        is_err, read_mix = _call_mcp(team_srv, "cns_card_read", {"epic": "EPIC_002_RPR", "card_id": "S2-MIX"})
        assert is_err, posture_label
        assert "SECRET_LP_BODY" not in json.dumps(read_mix), posture_label

        # cns_get_card_dirty_diff
        is_err, _diff_ok = _call_mcp(team_srv, "cns_get_card_dirty_diff", {"epic": "EPIC_002_RPR", "card_id": "S1-OK"})
        assert not is_err, posture_label
        is_err, _diff_mix = _call_mcp(team_srv, "cns_get_card_dirty_diff", {"epic": "EPIC_002_RPR", "card_id": "S2-MIX"})
        assert is_err, posture_label

        # cns_overview
        is_err, ov = _call_mcp(team_srv, "cns_overview", {})
        assert not is_err, posture_label
        assert any(e.get("id") == "EPIC_002_RPR" for e in ov.get("epics") or []), posture_label

        # cns_search
        is_err, srch_ok = _call_mcp(team_srv, "cns_search", {"query": "CleanRepoPrivOk"})
        assert not is_err, posture_label
        assert any(c.get("id") == "S1-OK" for c in srch_ok.get("cards") or []), posture_label
        is_err, srch_mix = _call_mcp(team_srv, "cns_search", {"query": "MixedLocalPrivBlocked"})
        assert not is_err, posture_label
        assert all(c.get("id") != "S2-MIX" for c in srch_mix.get("cards") or []), posture_label

        # cns_site snapshot + orchestration metadata
        site_snap = cns_site.site_snapshot(repo, viewer=team_viewer, epic_mod=epic_mod)
        site_ids = {it.get("id") for it in site_snap.get("items") or []}
        assert "S1-OK" in site_ids, posture_label
        assert "S2-MIX" not in site_ids, posture_label

        orch = cns_site._collect_orchestration_snapshot(
            repo, epic_mod=epic_mod, exclude_private=False, viewer=team_viewer
        )
        orch_dump = json.dumps(orch)
        assert "S1-OK" in orch_dump, posture_label
        assert "S2-MIX" not in orch_dump, posture_label

        # cns_replay scope derivation remains non-clamped for clean repo_private and clamped for mixed
        ep_obj = epic_mod.load_epic(ep_dir)
        c_ok = epic_mod.parse_card(ep_obj.work / "S1-OK.md")
        c_mix = epic_mod.parse_card(ep_obj.work / "S2-MIX.md")
        assert cns_privacy.card_has_local_private_policy(c_ok.meta, repo, epic_root=ep_dir) is False
        assert cns_privacy.card_has_local_private_policy(c_mix.meta, repo, epic_root=ep_dir) is True
        assert streams_mod._derive_item_scope_id(
            explicit_scope=c_ok.meta.get("scope_id"),
            visibility=c_ok.meta.get("visibility"),
            is_private=cns_privacy.card_has_local_private_policy(c_ok.meta, repo, epic_root=ep_dir),
        ) == "repo_private"
        assert streams_mod._derive_item_scope_id(
            explicit_scope=c_mix.meta.get("scope_id"),
            visibility=c_mix.meta.get("visibility"),
            is_private=cns_privacy.card_has_local_private_policy(c_mix.meta, repo, epic_root=ep_dir),
        ) == "local_private"
        # Public replay export still excludes non-public cards
        replay_bundle = cns_replay.compile_replay_bundle(repo, viewer=team_viewer)
        replay_dump = json.dumps(replay_bundle)
        assert "SECRET_LP_BODY" not in replay_dump, posture_label
