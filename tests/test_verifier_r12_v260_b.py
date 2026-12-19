"""Regression tests for Verifier Round-12 findings (batch B: MCP sidecar scopes, autopilot report, multi-epic resolver, board filtering, sqlite_local card_read)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_autopilot_kernel  # noqa: E402
import cns_board  # noqa: E402
import cns_mcp  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
from test_verifier_r9_v260_a import _init_git_repo, _write_card, _write_epic  # noqa: E402


def _call_tool(
    server: cns_mcp.CnsMcpServer,
    name: str,
    arguments: dict[str, Any] | None = None,
) -> tuple[bool, dict[str, Any]]:
    res = server._handle_tools_call({"name": name, "arguments": arguments or {}})
    is_err = bool(res.get("isError"))
    text = (res.get("content") or [{}])[0].get("text") or "{}"
    return is_err, json.loads(text)


def _read_resource(
    server: cns_mcp.CnsMcpServer,
    uri: str,
    *,
    exclude_private: bool | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {"uri": uri}
    if exclude_private is not None:
        params["exclude_private"] = exclude_private
    res = server._handle_resources_read(params)
    text = (res.get("contents") or [{}])[0].get("text") or "{}"
    return json.loads(text)


def _make_r12_b_repo(tmp_path: Path, *, with_second_pub: bool = False) -> Path:
    repo = tmp_path / "r12_b_repo"
    repo.mkdir(parents=True, exist_ok=True)
    _init_git_repo(repo)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {
        "schema_version": 1,
        "privacy": {
            "repo_posture": "private_team",
            "enforce_local_private_isolation": True,
        },
        "streams": [
            {"id": "public-main", "path": "specs/EPIC_001_PUB", "visibility": "public"},
            {"id": "team-stream", "path": "specs/team", "visibility": "repo_private"},
            {"id": "local-stream", "path": ".cns-local/streams", "visibility": "local_private", "private": True},
        ],
        "storage": {
            "default_backend": "git_plain",
            "mounts": {
                "vault": {
                    "backend": "git_plain",
                    "root": "specs/EPIC_006_MNT",
                    "default_scope": "mount:vault",
                }
            },
        },
    }
    if with_second_pub:
        cfg["streams"].append({"id": "public-second", "path": "specs/EPIC_004_PB2", "visibility": "public"})
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(pub_ep, "S1-PUB", "PublicOpenCard", status="pending", body="PUB_BODY", extra_meta={"visibility": "public"})
    # Intentionally NO frontmatter visibility/private flags — scope lives ONLY in sidecar storage_scopes_default.json!
    _write_card(pub_ep, "S2-SIDECAR-LP", "SidecarLocalPrivCard", status="pending", body="SC_LP_BODY")
    _write_card(pub_ep, "S2-SC", "SidecarVaultCard", status="pending", body="SC_MNT_BODY")

    if with_second_pub:
        pub2_ep = repo / "specs" / "EPIC_004_PB2"
        _write_epic(pub2_ep, "EPIC_004_PB2", extra_meta={"visibility": "public"})
        _write_card(pub2_ep, "S1-PUB2", "SecondPublicCard", status="pending", body="PUB2_BODY", extra_meta={"visibility": "public"})

    team_ep = repo / "specs" / "team" / "EPIC_002_STR"
    _write_epic(team_ep, "EPIC_002_STR", extra_meta={"visibility": "repo_private"})
    _write_card(team_ep, "S1-STR", "TeamRepoPrivCard", status="pending", body="TEAM_RP_BODY", extra_meta={"visibility": "repo_private"})

    lp_ep = repo / ".cns-local" / "streams" / "EPIC_003_LPE"
    _write_epic(lp_ep, "EPIC_003_LPE", extra_meta={"visibility": "local_private", "private": True})
    _write_card(lp_ep, "S1-LPE", "LocalPrivCard", status="pending", body="LP_SECRET", extra_meta={"visibility": "local_private", "private": True})

    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_epic(mnt_ep, "EPIC_006_MNT", extra_meta={"scope_id": "mount:vault"})
    _write_card(mnt_ep, "S1-MNT", "VaultMountCard", status="pending", body="MNT_SECRET", extra_meta={"scope_id": "mount:vault"})

    reg = cns_storage.StoreRegistry.for_repo(repo)
    gp = reg.get_provider(cns_storage.DEFAULT_MOUNT)
    lp_ref = reg.to_ref(pub_ep / "_cns" / "work" / "S2-SIDECAR-LP.md", repo_root=repo, for_write=False)
    mnt_ref = reg.to_ref(pub_ep / "_cns" / "work" / "S2-SC.md", repo_root=repo, for_write=False)
    gp.write_cas(
        lp_ref,
        (pub_ep / "_cns" / "work" / "S2-SIDECAR-LP.md").read_text(encoding="utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
    )
    gp.write_cas(
        mnt_ref,
        (pub_ep / "_cns" / "work" / "S2-SC.md").read_text(encoding="utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )
    return repo


def test_p0_r12_1_collect_private_card_scope_includes_sidecars(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    priv_ep_names, priv_rel_prefixes, priv_ep_dirs = cns_mcp._collect_private_epic_scope(repo)
    priv_uids, priv_only_cids = cns_mcp._collect_private_card_scope(
        repo, priv_ep_names, priv_rel_prefixes, priv_ep_dirs
    )
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in priv_uids
    assert "S2-SIDECAR-LP" in priv_only_cids
    assert "EPIC_001_PUB/S2-SC" in priv_uids
    assert "S2-SC" in priv_only_cids
    assert "EPIC_006_MNT/S1-MNT" in priv_uids
    assert "S1-MNT" in priv_only_cids
    assert "EPIC_001_PUB/S1-PUB" not in priv_uids
    assert "S1-PUB" not in priv_only_cids

    # Legacy .eos-local sidecar fallback is also honored.
    eos_dir = repo / ".eos-local"
    eos_dir.mkdir(parents=True, exist_ok=True)
    cns_sc = repo / ".cns-local" / "storage_scopes_default.json"
    eos_sc = eos_dir / "storage_scopes_default.json"
    eos_sc.write_text(cns_sc.read_text(encoding="utf-8"), encoding="utf-8")
    cns_sc.rename(repo / ".cns-local" / "storage_scopes_default.bak")

    priv_uids_leg, priv_only_leg = cns_mcp._collect_private_card_scope(
        repo, priv_ep_names, priv_rel_prefixes, priv_ep_dirs
    )
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in priv_uids_leg
    assert "S2-SIDECAR-LP" in priv_only_leg
    assert "EPIC_001_PUB/S2-SC" in priv_uids_leg
    assert "S2-SC" in priv_only_leg


def test_p0_r12_1_autopilot_report_filters_sidecar_and_isolated_scopes(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    # 1. Clean public entry (visible to all scopes including public).
    cns_autopilot_kernel.append_autopilot_status_entry(
        repo,
        {
            "state": "running",
            "escalation_tier": 0,
            "is_private": False,
            "summary_one_liner": "Public progress on S1-PUB",
            "blockers": [{"card_uid": "EPIC_001_PUB/S1-PUB", "reason": "PUBLIC_REASON"}],
            "what_succeeded": ["EPIC_001_PUB/S1-PUB"],
            "status_markdown": "## Autopilot\n- OK: EPIC_001_PUB/S1-PUB (PUBLIC_REASON)\n",
        },
    )
    # 2. Mixed sidecar entry written via append_autopilot_status_entry: automatically tagged is_private=True
    # because it references sidecar-scoped S2-SIDECAR-LP and S2-SC, so public viewers never see it,
    # while local_private viewers see S2-SIDECAR-LP and never S2-SC.
    mixed_rec = cns_autopilot_kernel.append_autopilot_status_entry(
        repo,
        {
            "state": "paused",
            "escalation_tier": 1,
            "is_private": False,
            "summary_one_liner": "Blocked on S1-PUB, S2-SIDECAR-LP, and S2-SC",
            "why_stopped": {"code": "blocked", "summary": "S2-SIDECAR-LP SECRET_LP_REASON; S2-SC SECRET_VAULT_REASON"},
            "blockers": [
                {"card_uid": "EPIC_001_PUB/S1-PUB", "reason": "PUBLIC_REASON"},
                {"card_uid": "EPIC_001_PUB/S2-SIDECAR-LP", "reason": "SECRET_LP_REASON"},
                {"card_uid": "EPIC_001_PUB/S2-SC", "reason": "SECRET_VAULT_REASON"},
            ],
            "what_succeeded": [
                "EPIC_001_PUB/S1-PUB",
                "EPIC_001_PUB/S2-SIDECAR-LP",
                "EPIC_001_PUB/S2-SC",
            ],
            "status_markdown": (
                "## Autopilot\n"
                "- OK: EPIC_001_PUB/S1-PUB (PUBLIC_REASON)\n"
                "- Blocked: EPIC_001_PUB/S2-SIDECAR-LP (SECRET_LP_REASON)\n"
                "- Blocked: EPIC_001_PUB/S2-SC (SECRET_VAULT_REASON)\n"
            ),
        },
    )
    assert mixed_rec["is_private"] is True

    # 3. Also test legacy raw is_private=False status_log lines (defense-in-depth read scrubbing):
    # one referencing S2-SIDECAR-LP + S2-SC, and one referencing only S1-PUB + S2-SC (no local_private).
    import time as _time_mod

    now_ep = _time_mod.time()
    log_path = cns_autopilot_kernel.autopilot_status_log_path(repo)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "ts_epoch": now_ep,
                    "state": "paused",
                    "escalation_tier": 1,
                    "is_private": False,
                    "summary_one_liner": "Legacy entry S1-PUB S2-SIDECAR-LP S2-SC",
                    "why_stopped": {"code": "blocked", "summary": "S2-SIDECAR-LP SECRET_LP_REASON; S2-SC SECRET_VAULT_REASON"},
                    "blockers": [
                        {"card_uid": "EPIC_001_PUB/S1-PUB", "reason": "PUBLIC_REASON"},
                        {"card_uid": "EPIC_001_PUB/S2-SIDECAR-LP", "reason": "SECRET_LP_REASON"},
                        {"card_uid": "EPIC_001_PUB/S2-SC", "reason": "SECRET_VAULT_REASON"},
                    ],
                    "what_succeeded": [
                        "EPIC_001_PUB/S1-PUB",
                        "EPIC_001_PUB/S2-SIDECAR-LP",
                        "EPIC_001_PUB/S2-SC",
                    ],
                }
            )
            + "\n"
            + json.dumps(
                {
                    "ts_epoch": now_ep + 1.0,
                    "state": "paused",
                    "escalation_tier": 1,
                    "is_private": False,
                    "summary_one_liner": "Vault entry S1-PUB S2-SC",
                    "blockers": [
                        {"card_uid": "EPIC_001_PUB/S1-PUB", "reason": "PUBLIC_REASON"},
                        {"card_uid": "EPIC_001_PUB/S2-SC", "reason": "SECRET_VAULT_REASON"},
                    ],
                    "what_succeeded": [
                        "EPIC_001_PUB/S1-PUB",
                        "EPIC_001_PUB/S2-SC",
                    ],
                }
            )
            + "\n"
        )

    for profile, req_args in (("readonly", {}), ("full", {"exclude_private": False})):
        srv_pub = cns_mcp.CnsMcpServer(repo, profile=profile, allowed_scopes=["public"])
        is_err, rep_pub = _call_tool(srv_pub, "cns_autopilot_report", {"include_markdown": True, **req_args})
        assert not is_err, rep_pub
        blob_pub = json.dumps(rep_pub)
        assert "S1-PUB" in blob_pub
        for secret in ("S2-SIDECAR-LP", "SECRET_LP_REASON", "S2-SC", "SECRET_VAULT_REASON"):
            assert secret not in blob_pub, f"leaked {secret!r} under profile={profile}, public"

    # Viewer with local_private (NO mount:vault) must NOT see S2-SC / SECRET_VAULT_REASON.
    srv_lp = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"])
    is_err_lp, rep_lp = _call_tool(srv_lp, "cns_autopilot_report", {"include_markdown": True, "exclude_private": False})
    assert not is_err_lp, rep_lp
    blob_lp = json.dumps(rep_lp)
    assert "S1-PUB" in blob_lp
    assert "S2-SIDECAR-LP" in blob_lp
    assert "SECRET_LP_REASON" in blob_lp
    assert "S2-SC" not in blob_lp
    assert "SECRET_VAULT_REASON" not in blob_lp

    # Explicit request for out-of-scope mount epic fails closed even when exclude_private=False.
    is_err_ep, rep_ep = _call_tool(srv_lp, "cns_autopilot_report", {"epic": "EPIC_006_MNT", "exclude_private": False})
    assert is_err_ep
    assert "PrivacyPolicyError" in json.dumps(rep_ep)

    # Viewer with mount:vault (NO local_private) sees S1-PUB and S2-SC but NOT S2-SIDECAR-LP.
    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    is_err_mnt, rep_mnt = _call_tool(srv_mnt, "cns_autopilot_report", {"include_markdown": True, "exclude_private": False})
    assert not is_err_mnt, rep_mnt
    blob_mnt = json.dumps(rep_mnt)
    assert "S1-PUB" in blob_mnt
    assert "S2-SC" in blob_mnt
    assert "S2-SIDECAR-LP" not in blob_mnt
    assert "SECRET_LP_REASON" not in blob_mnt


def test_p0_r12_2_resolve_epic_and_card_filters_out_of_scope_epics(tmp_path: Path) -> None:
    # Case 1: Only 1 public epic visible -> resolves directly without leaking EPIC_002_STR or EPIC_006_MNT.
    repo1 = _make_r12_b_repo(tmp_path / "one_pub", with_second_pub=False)
    srv_pub1 = cns_mcp.CnsMcpServer(repo1, profile="readonly", allowed_scopes=["public"])

    is_err_cr, cr_pub = _call_tool(srv_pub1, "cns_card_read", {"card_id": "S1-PUB"})
    assert not is_err_cr, cr_pub
    assert cr_pub["epic"] == "EPIC_001_PUB"
    assert "EPIC_006_MNT" not in json.dumps(cr_pub)
    assert "EPIC_002_STR" not in json.dumps(cr_pub)

    is_err_dd, dd_pub = _call_tool(srv_pub1, "cns_get_card_dirty_diff", {"card_id": "S1-PUB"})
    assert "EPIC_006_MNT" not in json.dumps(dd_pub)
    assert "EPIC_002_STR" not in json.dumps(dd_pub)
    assert "Multiple epics" not in json.dumps(dd_pub)
    assert not is_err_dd, dd_pub

    # Non-mount viewer with local_private sees EPIC_001_PUB and EPIC_002_STR, NEVER EPIC_006_MNT.
    srv_lp1 = cns_mcp.CnsMcpServer(repo1, profile="full", allowed_scopes=["public", "repo_private", "local_private"])
    is_err_cr_lp, cr_lp = _call_tool(srv_lp1, "cns_card_read", {"card_id": "S1-PUB", "exclude_private": False})
    assert is_err_cr_lp
    blob_cr_lp = json.dumps(cr_lp)
    assert "Multiple epics" in blob_cr_lp
    assert "EPIC_001_PUB" in blob_cr_lp
    assert "EPIC_002_STR" in blob_cr_lp
    assert "EPIC_006_MNT" not in blob_cr_lp

    is_err_dd_lp, dd_lp = _call_tool(srv_lp1, "cns_get_card_dirty_diff", {"card_id": "S1-PUB", "exclude_private": False})
    assert is_err_dd_lp
    blob_dd_lp = json.dumps(dd_lp)
    assert "Multiple epics" in blob_dd_lp
    assert "EPIC_006_MNT" not in blob_dd_lp

    # Other auto-discovery callers (e.g., cns_checkpoint) also filter out-of-scope epics.
    is_err_cp, cp_lp = _call_tool(srv_lp1, "cns_checkpoint", {"exclude_private": False})
    assert is_err_cp
    assert "EPIC_006_MNT" not in json.dumps(cp_lp)

    # Case 2: 2 public epics visible -> error lists ONLY public epics.
    repo2 = _make_r12_b_repo(tmp_path / "two_pub", with_second_pub=True)
    srv_pub2 = cns_mcp.CnsMcpServer(repo2, profile="readonly", allowed_scopes=["public"])
    is_err_2, cr_2 = _call_tool(srv_pub2, "cns_card_read", {"card_id": "S1-PUB"})
    assert is_err_2
    blob_2 = json.dumps(cr_2)
    assert "EPIC_001_PUB" in blob_2
    assert "EPIC_004_PB2" in blob_2
    assert "EPIC_002_STR" not in blob_2
    assert "EPIC_006_MNT" not in blob_2


def test_p1_r12_1_board_resource_and_snapshot_filter_mount_and_sidecar_cards(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    cns_board.post_message(
        repo,
        from_agent="worker-pub",
        to="@all",
        message="TOK_BOARD_PUB public update",
        epic="EPIC_001_PUB",
        card="S1-PUB",
    )
    cns_board.post_message(
        repo,
        from_agent="worker-lp",
        to="@all",
        message="TOK_BOARD_SC_LP sidecar lp update",
        epic="EPIC_001_PUB",
        card="S2-SIDECAR-LP",
    )
    cns_board.post_message(
        repo,
        from_agent="worker-scm",
        to="@all",
        message="TOK_BOARD_SC_MNT sidecar vault update",
        epic="EPIC_001_PUB",
        card="S2-SC",
    )
    cns_board.post_message(
        repo,
        from_agent="worker-mnt",
        to="@all",
        message="TOK_BOARD_MNT vault epic update",
        epic="EPIC_006_MNT",
        card="S1-MNT",
    )

    # Public viewer: only TOK_BOARD_PUB.
    srv_pub = cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["public"])
    res_pub = _read_resource(srv_pub, "cns://board")
    _, tool_pub = _call_tool(srv_pub, "cns_board_snapshot", {})
    for payload in (res_pub, tool_pub):
        blob = json.dumps(payload)
        assert "TOK_BOARD_PUB" in blob
        for secret in ("TOK_BOARD_SC_LP", "TOK_BOARD_SC_MNT", "TOK_BOARD_MNT", "EPIC_006_MNT", "S2-SIDECAR-LP", "S2-SC", "S1-MNT"):
            assert secret not in blob, f"leaked {secret!r} to public viewer"

    # Viewer with public,repo_private,local_private (NO mount:vault): sees PUB + SC_LP, NEVER MNT or SC_MNT.
    srv_lp = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"])
    res_lp = _read_resource(srv_lp, "cns://board", exclude_private=False)
    _, tool_lp = _call_tool(srv_lp, "cns_board_snapshot", {"exclude_private": False})
    _, srch_lp = _call_tool(srv_lp, "cns_search", {"query": "TOK_BOARD", "scope": "board", "exclude_private": False})
    for payload in (res_lp, tool_lp, srch_lp):
        blob = json.dumps(payload)
        assert "TOK_BOARD_PUB" in blob
        assert "TOK_BOARD_SC_LP" in blob
        for secret in ("TOK_BOARD_SC_MNT", "TOK_BOARD_MNT", "EPIC_006_MNT", "S1-MNT", "S2-SC"):
            assert secret not in blob, f"leaked {secret!r} to non-mount viewer"

    # Viewer with public,mount:vault (NO local_private): sees PUB + MNT + SC_MNT, NEVER SC_LP.
    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    res_mnt = _read_resource(srv_mnt, "cns://board", exclude_private=False)
    blob_mnt = json.dumps(res_mnt)
    assert "TOK_BOARD_PUB" in blob_mnt
    assert "TOK_BOARD_MNT" in blob_mnt
    assert "TOK_BOARD_SC_MNT" in blob_mnt
    assert "TOK_BOARD_SC_LP" not in blob_mnt
    assert "S2-SIDECAR-LP" not in blob_mnt


def test_p1_r12_2_card_read_on_sqlite_local(tmp_path: Path) -> None:
    repo = tmp_path / "r12_sqlite_repo"
    repo.mkdir(parents=True, exist_ok=True)
    _init_git_repo(repo)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg = {
        "schema_version": 1,
        "privacy": {
            "repo_posture": "private_team",
            "enforce_local_private_isolation": True,
        },
        "streams": [
            {"id": "public-main", "path": "specs/EPIC_001_PUB", "visibility": "public"},
        ],
        "storage": {
            "default_backend": "sqlite_local",
            "mounts": {
                "vault": {
                    "backend": "git_plain",
                    "root": "specs/EPIC_006_MNT",
                    "default_scope": "mount:vault",
                }
            },
        },
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    pub_ep = repo / "specs" / "EPIC_001_PUB"
    (pub_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})

    sql_store = cns_storage_sqlite.SqliteLocalStore(mount_id="default", repo_root=repo)
    sql_store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_001_PUB/_cns/EPIC.md"),
        (pub_ep / "_cns" / "EPIC.md").read_text(encoding="utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    sql_store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_001_PUB/_cns/work/S1-SQL-PUB.md"),
        "---\nid: S1-SQL-PUB\ntitle: SqlitePubCard\nstage: S1\nstatus: done\nvisibility: public\n---\n\nSQL_PUB_BODY\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    # No frontmatter visibility/private flags — scope lives ONLY in SqliteLocalStore!
    sql_store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_001_PUB/_cns/work/S2-SQL-LP.md"),
        "---\nid: S2-SQL-LP\ntitle: SqlitePrivNoFmVis\nstage: S2\nstatus: pending\n---\n\nSQL_LP_SECRET\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
    )
    sql_store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_001_PUB/_cns/work/S3-SQL-MNT.md"),
        "---\nid: S3-SQL-MNT\ntitle: SqliteVaultNoFmVis\nstage: S3\nstatus: pending\n---\n\nSQL_MNT_SECRET\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )

    # Confirm none of the card files exist on disk.
    for cid in ("S1-SQL-PUB", "S2-SQL-LP", "S3-SQL-MNT"):
        assert not (pub_ep / "_cns" / "work" / f"{cid}.md").exists()

    srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    is_err_ok, pub_res = _call_tool(srv_pub, "cns_card_read", {"epic": "EPIC_001_PUB", "card_id": "S1-SQL-PUB"})
    assert not is_err_ok, pub_res
    assert pub_res["card_id"] == "S1-SQL-PUB"
    assert "SQL_PUB_BODY" in pub_res["body"]

    # Out-of-scope cards are blocked with PrivacyPolicyError and leak no body/title.
    for blocked_cid, secret_tok in (("S2-SQL-LP", "SQL_LP_SECRET"), ("S3-SQL-MNT", "SQL_MNT_SECRET")):
        is_err_blk, blk_res = _call_tool(srv_pub, "cns_card_read", {"epic": "EPIC_001_PUB", "card_id": blocked_cid})
        assert is_err_blk
        blk_blob = json.dumps(blk_res)
        assert "PrivacyPolicyError" in blk_blob
        assert secret_tok not in blk_blob

    # Authorized mount viewer reads S3-SQL-MNT, blocked from S2-SQL-LP.
    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    is_err_mnt, mnt_res = _call_tool(srv_mnt, "cns_card_read", {"epic": "EPIC_001_PUB", "card_id": "S3-SQL-MNT", "exclude_private": False})
    assert not is_err_mnt, mnt_res
    assert "SQL_MNT_SECRET" in mnt_res["body"]
    is_err_mnt_lp, mnt_lp_res = _call_tool(srv_mnt, "cns_card_read", {"epic": "EPIC_001_PUB", "card_id": "S2-SQL-LP", "exclude_private": False})
    assert is_err_mnt_lp
    assert "SQL_LP_SECRET" not in json.dumps(mnt_lp_res)

    # Authorized local_private viewer reads S2-SQL-LP, blocked from S3-SQL-MNT.
    srv_lp = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"])
    is_err_lp, lp_res = _call_tool(srv_lp, "cns_card_read", {"epic": "EPIC_001_PUB", "card_id": "S2-SQL-LP", "exclude_private": False})
    assert not is_err_lp, lp_res
    assert "SQL_LP_SECRET" in lp_res["body"]
    is_err_lp_mnt, lp_mnt_res = _call_tool(srv_lp, "cns_card_read", {"epic": "EPIC_001_PUB", "card_id": "S3-SQL-MNT", "exclude_private": False})
    assert is_err_lp_mnt
    assert "SQL_MNT_SECRET" not in json.dumps(lp_mnt_res)

    # Truly missing card still reports not found.
    is_err_miss, miss_res = _call_tool(srv_pub, "cns_card_read", {"epic": "EPIC_001_PUB", "card_id": "S9-SQL-MISS"})
    assert is_err_miss
    assert "not found" in json.dumps(miss_res).lower()
