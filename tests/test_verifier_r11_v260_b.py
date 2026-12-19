"""Regression tests for Verifier Round-11 findings (batch B: housekeep, proof-packets, validate, URI redaction, autopilot report)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_doctor  # noqa: E402
import cns_housekeep  # noqa: E402
import cns_mcp  # noqa: E402
import cns_proof  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic as epic_mod  # noqa: E402
from test_verifier_r9_v260_a import _init_git_repo, _write_card, _write_epic  # noqa: E402


def _call_tool(server: cns_mcp.CnsMcpServer, name: str, arguments: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
    res = server._handle_tools_call({"name": name, "arguments": arguments or {}})
    is_err = bool(res.get("isError"))
    text = (res.get("content") or [{}])[0].get("text") or "{}"
    return is_err, json.loads(text)


def _read_resource(server: cns_mcp.CnsMcpServer, uri: str, *, exclude_private: bool | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {"uri": uri}
    if exclude_private is not None:
        params["exclude_private"] = exclude_private
    res = server._handle_resources_read(params)
    text = (res.get("contents") or [{}])[0].get("text") or "{}"
    return json.loads(text)


def _make_r11_b_repo(tmp_path: Path, *, with_second_pub: bool = False) -> Path:
    repo = tmp_path / "r11_b_repo"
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
        "housekeeping": {
            "enabled": True,
            "mode": "report",
        },
    }
    if with_second_pub:
        cfg["streams"].append({"id": "public-second", "path": "specs/EPIC_004_PB2", "visibility": "public"})
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(pub_ep, "S1-PUB", "PublicOpenCard", status="pending", body="PUB_BODY", extra_meta={"visibility": "public"})
    _write_card(pub_ep, "S2-SC-LP", "SidecarLocalPrivCard", status="pending", body="SC_LP_BODY")
    _write_card(pub_ep, "S3-SC-MNT", "SidecarVaultCard", status="pending", body="SC_MNT_BODY")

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
    lp_ref = reg.to_ref(pub_ep / "_cns" / "work" / "S2-SC-LP.md", repo_root=repo, for_write=False)
    mnt_ref = reg.to_ref(pub_ep / "_cns" / "work" / "S3-SC-MNT.md", repo_root=repo, for_write=False)
    gp.write_cas(
        lp_ref,
        (pub_ep / "_cns" / "work" / "S2-SC-LP.md").read_text(encoding="utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
    )
    gp.write_cas(
        mnt_ref,
        (pub_ep / "_cns" / "work" / "S3-SC-MNT.md").read_text(encoding="utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )
    return repo


def test_p0_r11_2_housekeep_plan_filters_by_viewer_scopes(tmp_path: Path) -> None:
    repo = _make_r11_b_repo(tmp_path)
    fake_doctor = {
        "ok": False,
        "findings": [
            {
                "code": "DOC-06",
                "category": "forgotten_cards",
                "severity": "warning",
                "details": {
                    "cards": [
                        {"epic": "EPIC_001_PUB", "epic_rel": "specs/EPIC_001_PUB", "id": "S1-PUB"},
                        {"epic": "EPIC_001_PUB", "epic_rel": "specs/EPIC_001_PUB", "id": "S2-SC-LP"},
                        {"epic": "EPIC_001_PUB", "epic_rel": "specs/EPIC_001_PUB", "id": "S3-SC-MNT"},
                        {"epic": "EPIC_002_STR", "epic_rel": "specs/team/EPIC_002_STR", "id": "S1-STR"},
                        {"epic": "EPIC_003_LPE", "epic_rel": ".cns-local/streams/EPIC_003_LPE", "id": "S1-LPE"},
                        {"epic": "EPIC_006_MNT", "epic_rel": "specs/EPIC_006_MNT", "id": "S1-MNT"},
                    ]
                },
            },
            {
                "code": "DOC-15",
                "category": "vault_issue",
                "severity": "warning",
                "path": "specs/EPIC_006_MNT/_cns/work/S1-MNT.md",
                "summary": "Issue on specs/EPIC_006_MNT/_cns/work/S1-MNT.md",
                "recommendation": "Check S1-MNT.md",
            },
            {
                "code": "DOC-15",
                "category": "sidecar_lp_issue",
                "severity": "warning",
                "path": "specs/EPIC_001_PUB/_cns/work/S2-SC-LP.md",
                "summary": "Issue on S2-SC-LP.md",
                "recommendation": "Check S2-SC-LP.md",
            },
            {
                "code": "DOC-15",
                "category": "public_issue",
                "severity": "warning",
                "path": "specs/EPIC_001_PUB/_cns/work/S1-PUB.md",
                "summary": "Issue on S1-PUB.md",
                "recommendation": "Check S1-PUB.md",
            },
        ],
    }

    with patch.object(cns_doctor, "run_doctor", return_value=fake_doctor):
        # 1. public only
        srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
        is_err, out_pub = _call_tool(srv_pub, "cns_housekeep_plan", {"exclude_private": False})
        assert not is_err
        assert out_pub["visible_scopes"] == ["public"]
        blob_pub = json.dumps({"tier2": out_pub["tier2_cards"], "tier3": out_pub["tier3_escalations"]})
        assert "EPIC_001_PUB" in blob_pub
        assert "S1-PUB" in blob_pub
        for forbidden in ("EPIC_002_STR", "EPIC_003_LPE", "EPIC_006_MNT", "S1-STR", "S1-LPE", "S1-MNT", "S2-SC-LP", "S3-SC-MNT"):
            assert forbidden not in blob_pub, f"leaked {forbidden!r} to public viewer: {blob_pub}"

        # 2. public,repo_private
        srv_rp = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private"])
        is_err, out_rp = _call_tool(srv_rp, "cns_housekeep_plan", {"exclude_private": False})
        assert not is_err
        blob_rp = json.dumps({"tier2": out_rp["tier2_cards"], "tier3": out_rp["tier3_escalations"]})
        assert "EPIC_002_STR" in blob_rp
        assert "S1-STR" in blob_rp
        for forbidden in ("EPIC_003_LPE", "EPIC_006_MNT", "S1-LPE", "S1-MNT", "S2-SC-LP", "S3-SC-MNT"):
            assert forbidden not in blob_rp, f"leaked {forbidden!r} to public,repo_private viewer: {blob_rp}"

        # 3. public,mount:vault
        srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
        is_err, out_mnt = _call_tool(srv_mnt, "cns_housekeep_plan", {"exclude_private": False})
        assert not is_err
        blob_mnt = json.dumps({"tier2": out_mnt["tier2_cards"], "tier3": out_mnt["tier3_escalations"]})
        assert "EPIC_006_MNT" in blob_mnt
        assert "S1-MNT" in blob_mnt
        assert "S3-SC-MNT" in blob_mnt
        for forbidden in ("EPIC_002_STR", "EPIC_003_LPE", "S1-STR", "S1-LPE", "S2-SC-LP"):
            assert forbidden not in blob_mnt, f"leaked {forbidden!r} to public,mount:vault viewer: {blob_mnt}"

        # 4. public,repo_private,local_private (no mount:vault)
        srv_lp = cns_mcp.CnsMcpServer(
            repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"]
        )
        is_err, out_lp = _call_tool(srv_lp, "cns_housekeep_plan", {"exclude_private": False})
        assert not is_err
        blob_lp = json.dumps({"tier2": out_lp["tier2_cards"], "tier3": out_lp["tier3_escalations"]})
        assert "EPIC_003_LPE" in blob_lp
        assert "S2-SC-LP" in blob_lp
        for forbidden in ("EPIC_006_MNT", "S1-MNT", "S3-SC-MNT"):
            assert forbidden not in blob_lp, f"leaked {forbidden!r} to public,repo_private,local_private viewer: {blob_lp}"


def test_p0_r11_2_proof_packets_sqlite_local_scope_isolation(tmp_path: Path) -> None:
    repo = tmp_path / "r11_sqlite_repo"
    repo.mkdir(parents=True, exist_ok=True)
    _init_git_repo(repo)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg = {
        "schema_version": 1,
        "privacy": {"repo_posture": "private_team"},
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
        "---\nid: S1-SQL-PUB\ntitle: SqlitePubCard\nstage: S1\nstatus: done\nvisibility: public\n---\n\nPublic.\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    # Intentionally NO frontmatter visibility/private flags — scope lives ONLY in SqliteLocalStore!
    sql_store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_001_PUB/_cns/work/S2-SQL-LP.md"),
        "---\nid: S2-SQL-LP\ntitle: SqlitePrivNoFmVis\nstage: S1\nstatus: done\n---\n\nSecret.\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
    )
    sql_store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_001_PUB/_cns/work/S3-SQL-MNT.md"),
        "---\nid: S3-SQL-MNT\ntitle: SqliteVaultNoFmVis\nstage: S1\nstatus: done\n---\n\nVault.\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )

    srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    pp_pub = _read_resource(srv_pub, "cns://proof-packets", exclude_private=False)
    ids_pub = {c["id"] for c in pp_pub["cards"]}
    assert ids_pub == {"S1-SQL-PUB"}
    assert "SqlitePrivNoFmVis" not in json.dumps(pp_pub)
    assert "SqliteVaultNoFmVis" not in json.dumps(pp_pub)

    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    pp_mnt = _read_resource(srv_mnt, "cns://proof-packets", exclude_private=False)
    ids_mnt = {c["id"] for c in pp_mnt["cards"]}
    assert ids_mnt == {"S1-SQL-PUB", "S3-SQL-MNT"}
    assert "SqlitePrivNoFmVis" not in json.dumps(pp_mnt)

    srv_lp = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"])
    pp_lp = _read_resource(srv_lp, "cns://proof-packets", exclude_private=False)
    ids_lp = {c["id"] for c in pp_lp["cards"]}
    assert ids_lp == {"S1-SQL-PUB", "S2-SQL-LP"}
    assert "SqliteVaultNoFmVis" not in json.dumps(pp_lp)

    # Direct snapshot API also tags exact stored scope_id and enforces viewer isolation.
    snap_pub = cns_proof.compute_proof_readiness_snapshot(
        repo, viewer=cns_storage.ViewerContext.create("p", visible=frozenset({"public"}))
    )
    assert {c["id"]: c["scope_id"] for c in snap_pub["cards"]} == {"S1-SQL-PUB": "public"}
    snap_mnt = cns_proof.compute_proof_readiness_snapshot(
        repo, viewer=cns_storage.ViewerContext.create("m", visible=frozenset({"public", "mount:vault"}))
    )
    assert {c["id"]: c["scope_id"] for c in snap_mnt["cards"]} == {
        "S1-SQL-PUB": "public",
        "S3-SQL-MNT": "mount:vault",
    }


def test_p0_r11_2_validate_multi_epic_filters_out_of_scope_names(tmp_path: Path) -> None:
    repo_multi = _make_r11_b_repo(tmp_path, with_second_pub=True)
    srv_pub = cns_mcp.CnsMcpServer(repo_multi, profile="full", allowed_scopes=["public"])
    is_err, err_out = _call_tool(srv_pub, "cns_validate", {})
    assert is_err
    msg = str(err_out.get("message") or "")
    assert "Multiple epics exist" in msg
    assert "EPIC_001_PUB" in msg
    assert "EPIC_004_PB2" in msg
    for forbidden in ("EPIC_002_STR", "EPIC_003_LPE", "EPIC_006_MNT"):
        assert forbidden not in msg

    # Single visible public epic resolves cleanly without mentioning hidden epics.
    repo_single = _make_r11_b_repo(tmp_path / "single", with_second_pub=False)
    srv_single = cns_mcp.CnsMcpServer(repo_single, profile="full", allowed_scopes=["public"])
    is_err_s, out_s = _call_tool(srv_single, "cns_validate", {})
    assert not is_err_s
    assert out_s.get("epic") == "EPIC_001_PUB" or "EPIC_001_PUB" in json.dumps(out_s)
    for forbidden in ("EPIC_002_STR", "EPIC_003_LPE", "EPIC_006_MNT"):
        assert forbidden not in json.dumps(out_s)


def test_p0_r11_2_error_tool_result_always_redacts_cns_uris(tmp_path: Path) -> None:
    repo = _make_r11_b_repo(tmp_path)
    srv = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        allowed_scopes=["public", "repo_private", "local_private"],
    )
    v_rp_lp = cns_storage.ViewerContext.create(
        viewer_id="rp-lp-no-vault",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    raw_uri = "cns://git_plain/default/specs/EPIC_006_MNT/_cns/EPIC.md"
    for err_type in ("ArtifactLockedError", "ArtifactRedactedError", "PrivacyPolicyError"):
        res = srv._error_tool_result(
            err_type,
            f"Access denied for {raw_uri}",
            extra={"details": {"uri": raw_uri}, "refs": [raw_uri]},
            viewer=v_rp_lp,
        )
        assert res["isError"] is True
        body_text = res["content"][0]["text"]
        assert "cns://git_plain" not in body_text
        assert "EPIC_006_MNT" not in body_text
        assert "cns://<redacted>" in body_text


def test_p0_r11_1_mcp_autopilot_report_passes_explicit_excl_and_viewer(tmp_path: Path) -> None:
    repo = _make_r11_b_repo(tmp_path)
    captured: list[dict[str, Any]] = []

    def _fake_report(repo_root: Any, *, since: Any, history: Any, epic: Any, include_markdown: Any, exclude_private: Any, repo_config: Any, viewer: Any = None) -> dict[str, Any]:
        captured.append({"exclude_private": exclude_private, "viewer": viewer})
        return {"ok": True, "history": [], "breakers": {"quarantined_cards": []}}

    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    with patch.object(cns_mcp.cns_autopilot_kernel, "build_autopilot_status_report", new=_fake_report):
        is_err, _ = _call_tool(srv_mnt, "cns_autopilot_report", {"exclude_private": False})
    assert not is_err
    assert len(captured) == 1
    assert captured[0]["exclude_private"] is False
    assert captured[0]["viewer"] is not None
    assert captured[0]["viewer"].visible == frozenset({"public", "mount:vault"})

    # Legacy signature without viewer parameter stays fail-closed (exclude_private=True for non-local_private).
    captured_legacy: list[dict[str, Any]] = []

    def _fake_report_legacy(repo_root: Any, *, since: Any, history: Any, epic: Any, include_markdown: Any, exclude_private: Any, repo_config: Any) -> dict[str, Any]:
        captured_legacy.append({"exclude_private": exclude_private})
        return {"ok": True, "history": [], "breakers": {"quarantined_cards": []}}

    with patch.object(cns_mcp.cns_autopilot_kernel, "build_autopilot_status_report", new=_fake_report_legacy):
        is_err_l, _ = _call_tool(srv_mnt, "cns_autopilot_report", {"exclude_private": False})
    assert not is_err_l
    assert len(captured_legacy) == 1
    assert captured_legacy[0]["exclude_private"] is True
