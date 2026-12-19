"""Regression tests for Verifier Round-10 findings (batch A: snapshot, autopilot, streams, knowledge, sqlite_local, URI redaction)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_control  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic as epic_mod  # noqa: E402
from test_verifier_r9_v260_a import (  # noqa: E402
    _dump_followon_titles,
    _init_git_repo,
    _invoke_site,
    _make_r9_repo,
    _write_card,
    _write_epic,
)


def _make_r10_repo(tmp_path: Path) -> Path:
    repo = _make_r9_repo(tmp_path, name="r10_repo")
    team_ep = repo / "specs" / "team" / "EPIC_002_STR"
    _write_epic(team_ep, "EPIC_002_STR", extra_meta={"visibility": "repo_private"})
    _write_card(
        team_ep,
        "S1-STR",
        "TeamRepoPrivDone",
        status="done",
        body="TEAM_RP_SENTINEL",
        extra_meta={"visibility": "repo_private"},
    )
    return repo


def _proof_card_ids(snap: dict) -> set[str]:
    pr = snap.get("proof_readiness") or {}
    return {
        f"{c.get('epic')}/{c.get('id')}"
        for c in (pr.get("cards") or [])
        if isinstance(c, dict)
    }


def _stream_ids(payload: dict) -> set[str]:
    return {str(s.get("id")) for s in (payload.get("streams") or []) if isinstance(s, dict) and s.get("id")}


def test_p0_r10_1_snapshot_scopes_proof_knowledge_modules_and_streams(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=v_all,
    )
    try:
        # 1. X-CNS-Scopes: public
        st, _, body = _invoke_site(srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public"})
        assert st == 200
        snap_pub = json.loads(body.decode("utf-8"))
        pr_pub = _proof_card_ids(snap_pub)
        for forbidden in (
            "EPIC_001_PUB/S2-SIDECAR-LP",
            "EPIC_001_PUB/S5-RP-QUAR",
            "EPIC_002_STR/S1-STR",
            "EPIC_003_LPE/S1-LPE",
            "EPIC_001_PUB/S4-LP-QUAR",
            "EPIC_001_PUB/S2-SC",
            "EPIC_006_MNT/S1-MNT",
        ):
            assert forbidden not in pr_pub, f"public leaked {forbidden} in proof_readiness"
        assert "EPIC_001_PUB/S1-PUB" in pr_pub
        assert snap_pub["proof_readiness"]["total_cards"] == len(pr_pub)

        cov_pub = json.dumps((snap_pub.get("knowledge") or {}).get("coverage") or {})
        for tok in ("EPIC_003_LPE", "S1-LPE", "LocalPrivCard", "secret_local", "EPIC_002_STR", "S1-STR"):
            assert tok not in cov_pub, f"public leaked {tok} in knowledge.coverage"

        ap_pub = (snap_pub.get("modules") or {}).get("autopilot") or {}
        assert ap_pub.get("exclude_private") is True
        assert (ap_pub.get("budget") or {}).get("redacted") is True or "budget" not in ap_pub
        assert "EPIC_001_PUB/S4-LP-QUAR" not in (ap_pub.get("quarantined_cards") or [])
        assert "EPIC_001_PUB/S5-RP-QUAR" not in (ap_pub.get("quarantined_cards") or [])

        st_pub_ids = _stream_ids(snap_pub)
        assert "local_stream_non_dot" not in st_pub_ids
        assert "team_stream" not in st_pub_ids
        assert "main_specs" in st_pub_ids

        # 2. X-CNS-Scopes: public,repo_private
        st, _, body = _invoke_site(srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public,repo_private"})
        assert st == 200
        snap_rp = json.loads(body.decode("utf-8"))
        pr_rp = _proof_card_ids(snap_rp)
        for forbidden in (
            "EPIC_001_PUB/S2-SIDECAR-LP",
            "EPIC_003_LPE/S1-LPE",
            "EPIC_001_PUB/S4-LP-QUAR",
            "EPIC_001_PUB/S2-SC",
            "EPIC_006_MNT/S1-MNT",
        ):
            assert forbidden not in pr_rp, f"public,repo_private leaked {forbidden} in proof_readiness"
        assert "EPIC_001_PUB/S1-PUB" in pr_rp
        assert "EPIC_002_STR/S1-STR" in pr_rp

        cov_rp = json.dumps((snap_rp.get("knowledge") or {}).get("coverage") or {})
        for tok in ("EPIC_003_LPE", "S1-LPE", "LocalPrivCard", "secret_local", "S2-SIDECAR-LP", "S2-SC"):
            assert tok not in cov_rp, f"public,repo_private leaked {tok} in knowledge.coverage"
        assert "EPIC_002_STR" in cov_rp or "S1-STR" in cov_rp

        ap_rp = (snap_rp.get("modules") or {}).get("autopilot") or {}
        assert ap_rp.get("exclude_private") is True
        assert "budget" not in ap_rp or (ap_rp.get("budget") or {}).get("redacted") is True
        assert "EPIC_001_PUB/S4-LP-QUAR" not in (ap_rp.get("quarantined_cards") or [])
        assert "EPIC_001_PUB/S4-LP-QUAR" not in json.dumps(ap_rp.get("reporting") or {})

        st_rp_ids = _stream_ids(snap_rp)
        assert "local_stream_non_dot" not in st_rp_ids
        assert "team_stream" in st_rp_ids
        assert "main_specs" in st_rp_ids

        # 3. X-CNS-Scopes: public,mount:vault
        st, _, body = _invoke_site(srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public,mount:vault"})
        assert st == 200
        snap_mnt = json.loads(body.decode("utf-8"))
        pr_mnt = _proof_card_ids(snap_mnt)
        for forbidden in (
            "EPIC_001_PUB/S2-SIDECAR-LP",
            "EPIC_001_PUB/S5-RP-QUAR",
            "EPIC_002_STR/S1-STR",
            "EPIC_003_LPE/S1-LPE",
            "EPIC_001_PUB/S4-LP-QUAR",
        ):
            assert forbidden not in pr_mnt, f"public,mount:vault leaked {forbidden} in proof_readiness"
        assert "EPIC_001_PUB/S2-SC" in pr_mnt
        snap_mnt_uids = {str(it.get("uid")) for it in (snap_mnt.get("items") or []) if isinstance(it, dict)}
        assert "EPIC_006_MNT/S1-MNT" in snap_mnt_uids

        cov_mnt = json.dumps((snap_mnt.get("knowledge") or {}).get("coverage") or {})
        for tok in ("EPIC_003_LPE", "S1-LPE", "LocalPrivCard", "secret_local", "EPIC_002_STR", "S1-STR"):
            assert tok not in cov_mnt, f"public,mount:vault leaked {tok} in knowledge.coverage"

        ap_mnt = (snap_mnt.get("modules") or {}).get("autopilot") or {}
        assert ap_mnt.get("exclude_private") is True
        assert "budget" not in ap_mnt or (ap_mnt.get("budget") or {}).get("redacted") is True
        assert "EPIC_001_PUB/S4-LP-QUAR" not in (ap_mnt.get("quarantined_cards") or [])
        assert "EPIC_001_PUB/S5-RP-QUAR" not in (ap_mnt.get("quarantined_cards") or [])

        st_mnt_ids = _stream_ids(snap_mnt)
        assert "local_stream_non_dot" not in st_mnt_ids
        assert "team_stream" not in st_mnt_ids
        assert "main_specs" in st_mnt_ids

        # 4. X-CNS-Scopes: public,repo_private,local_private -> no mount:vault leak in proof_readiness
        st, _, body = _invoke_site(
            srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public,repo_private,local_private"}
        )
        assert st == 200
        snap_lp = json.loads(body.decode("utf-8"))
        pr_lp = _proof_card_ids(snap_lp)
        assert "EPIC_001_PUB/S2-SC" not in pr_lp
        assert "EPIC_006_MNT/S1-MNT" not in pr_lp
        assert "EPIC_003_LPE/S1-LPE" in pr_lp or "[REDACTED PRIVATE EPIC]/S1-LPE" in pr_lp
    finally:
        srv.server_close()


def test_p0_r10_1_autopilot_status_and_streams_settings_scope_filtering(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=v_all,
    )
    try:
        # GET /api/autopilot/status
        for hdr, forbidden in (
            ("public", ("EPIC_001_PUB/S4-LP-QUAR", "EPIC_001_PUB/S5-RP-QUAR")),
            ("public,repo_private", ("EPIC_001_PUB/S4-LP-QUAR",)),
            ("public,mount:vault", ("EPIC_001_PUB/S4-LP-QUAR", "EPIC_001_PUB/S5-RP-QUAR")),
        ):
            st, _, body = _invoke_site(srv, "GET", "/api/autopilot/status", headers={"X-CNS-Scopes": hdr})
            assert st == 200
            data = json.loads(body.decode("utf-8"))
            assert (data.get("reporting") or {}).get("exclude_private") is True
            q_cards = data.get("quarantined_cards") or []
            for f_uid in forbidden:
                assert f_uid not in q_cards, f"{hdr} leaked {f_uid} in /api/autopilot/status"

        # GET /api/streams/settings
        st, _, body = _invoke_site(srv, "GET", "/api/streams/settings", headers={"X-CNS-Scopes": "public"})
        assert st == 200
        ss_pub = _stream_ids(json.loads(body.decode("utf-8")))
        assert "main_specs" in ss_pub
        assert "local_stream_non_dot" not in ss_pub
        assert "team_stream" not in ss_pub

        st, _, body = _invoke_site(
            srv, "GET", "/api/streams/settings", headers={"X-CNS-Scopes": "public,repo_private"}
        )
        assert st == 200
        ss_rp = _stream_ids(json.loads(body.decode("utf-8")))
        assert "main_specs" in ss_rp
        assert "team_stream" in ss_rp
        assert "local_stream_non_dot" not in ss_rp

        st, _, body = _invoke_site(
            srv, "GET", "/api/streams/settings", headers={"X-CNS-Scopes": "public,mount:vault"}
        )
        assert st == 200
        ss_mnt = _stream_ids(json.loads(body.decode("utf-8")))
        assert "main_specs" in ss_mnt
        assert "team_stream" not in ss_mnt
        assert "local_stream_non_dot" not in ss_mnt

        st, _, body = _invoke_site(
            srv,
            "GET",
            "/api/streams/settings",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st == 200
        ss_lp = _stream_ids(json.loads(body.decode("utf-8")))
        assert {"main_specs", "team_stream", "local_stream_non_dot"}.issubset(ss_lp)

        st_bad, _, _ = _invoke_site(
            srv, "GET", "/api/streams/settings", headers={"X-CNS-Scopes": "invalid scope!!"}
        )
        assert st_bad == 400
    finally:
        srv.server_close()


def test_p1_r10_1_autopilot_dry_run_mount_vault_promotes_vault_followon(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=v_all,
    )
    try:
        st, _, body = _invoke_site(
            srv,
            "GET",
            "/api/autopilot/dry-run?epic=EPIC_006_MNT",
            headers={"X-CNS-Scopes": "public,mount:vault"},
        )
        assert st == 200
        d_mnt = json.loads(body.decode("utf-8"))
        titles_mnt = _dump_followon_titles(d_mnt)
        assert "VAULT_MOUNT_FOLLOWON_TITLE" in titles_mnt
        assert "TOP_SECRET_LP_FOLLOWON_TITLE" not in titles_mnt
        assert "REPO_PRIVATE_FOLLOWON_TITLE" not in titles_mnt

        # Explicit exclude_private=true still blocks non-public follow-ons
        st_ex, _, body_ex = _invoke_site(
            srv,
            "GET",
            "/api/autopilot/dry-run?epic=EPIC_006_MNT&exclude_private=true",
            headers={"X-CNS-Scopes": "public,mount:vault"},
        )
        assert st_ex == 200
        titles_ex = _dump_followon_titles(json.loads(body_ex.decode("utf-8")))
        assert "VAULT_MOUNT_FOLLOWON_TITLE" not in titles_ex
    finally:
        srv.server_close()


def test_p1_r10_2_snapshot_sqlite_local_no_attribute_error(tmp_path: Path) -> None:
    repo = tmp_path / "r10_sqlite_repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "r10_sqlite_repo",
        "privacy": {"repo_posture": "private_team"},
        "storage": {"default_backend": "sqlite_local"},
        "streams": [
            {"id": "main_specs", "kind": "epics_dir", "path": "specs", "visibility": "public"},
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})

    sql_store = cns_storage_sqlite.SqliteLocalStore(mount_id="default", repo_root=repo)
    sql_store.write_cas(
        cns_storage.ObjRef(
            backend="sqlite_local",
            mount="default",
            logical_key="specs/EPIC_001_PUB/_cns/EPIC.md",
        ),
        (pub_ep / "_cns" / "EPIC.md").read_text(encoding="utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    sql_store.write_cas(
        cns_storage.ObjRef(
            backend="sqlite_local",
            mount="default",
            logical_key="specs/EPIC_001_PUB/_cns/work/S1-SQL-PUB.md",
        ),
        "---\nid: S1-SQL-PUB\ntitle: SqlitePublicDone\nstage: S1\nstatus: done\nvisibility: public\n---\n\nBody.\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    sql_store.write_cas(
        cns_storage.ObjRef(
            backend="sqlite_local",
            mount="default",
            logical_key="specs/EPIC_001_PUB/_cns/work/S2-SQL-LP.md",
        ),
        "---\nid: S2-SQL-LP\ntitle: SqliteLocalPrivDone\nstage: S1\nstatus: done\nvisibility: local_private\nprivate: true\n---\n\nSecret.\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
    )

    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
    )
    try:
        st, _, body = _invoke_site(srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public"})
        assert st == 200
        snap = json.loads(body.decode("utf-8"))
        cov = json.dumps((snap.get("knowledge") or {}).get("coverage") or {})
        assert "S2-SQL-LP" not in cov
        assert "SqliteLocalPrivDone" not in cov
    finally:
        srv.server_close()


def test_p1_r10_2_try_send_storage_error_redacts_cns_uris(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
    )
    try:
        msg = (
            "Artifact locked at cns://git_plain/default/specs/EPIC_001_PUB/_cns/work/S2-SC.md "
            "and cns://git_plain/default/specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md; denied."
        )
        locked_err = cns_storage.ArtifactLockedError(msg)
        with patch.object(
            cns_site.cns_control,
            "_storage_error_to_control_error",
            return_value=cns_control.ControlError(msg, status=403, code="artifact_locked"),
        ):
            with patch.object(cns_site, "site_snapshot", side_effect=locked_err):
                st, _, body = _invoke_site(
                    srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public"}
                )
        assert st == 403
        raw = body.decode("utf-8")
        assert "cns://git_plain" not in raw
        assert "S2-SC.md" not in raw
        assert "S2-SIDECAR-LP.md" not in raw
        assert "cns://<redacted>" in raw
    finally:
        srv.server_close()
