"""Regression tests for Verifier Round-8 findings P0-R8-1 and P1-R8-1(a)."""
from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import autopilot as autopilot_mod  # noqa: E402
import cns_site  # noqa: E402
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


def _make_r8_repo(tmp_path: Path, name: str = "r8_repo", *, posture: str = "private_team") -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": name,
        "privacy": {"repo_posture": posture},
        "streams": [
            {
                "id": "main_specs",
                "kind": "epics_dir",
                "path": "specs",
                "visibility": "public",
            },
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

    # Public epic with card ALREADY done so default dry-run reaches later epics!
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(
        pub_ep,
        "S1-PUB",
        "PublicDoneCard",
        status="done",
        body="PUBLIC_OK_SENTINEL",
        extra_meta={"visibility": "public"},
    )

    # Stream-inherited repo_private epic (unmarked card + child attempting visibility: public)
    team_ep = repo / "specs" / "team" / "EPIC_002_STR"
    _write_epic(team_ep, "EPIC_002_STR")
    _write_card(team_ep, "S1-STR", "StreamInheritedTeamCard", body="TEAM_ONLY_DOC_SENTINEL")
    _write_card(
        team_ep,
        "S2-WIDEN",
        "AttemptedWidenTeamCard",
        body="TEAM_WIDEN_SENTINEL",
        extra_meta={"visibility": "public"},
    )

    # Local-private epic with child attempting visibility: public
    lp_ep = repo / "specs" / "EPIC_003_LPE"
    _write_epic(lp_ep, "EPIC_003_LPE", extra_meta={"private": True, "visibility": "local_private"})
    _write_card(
        lp_ep,
        "S1-LPE",
        "LocalEpicCard",
        body="LP_SECRET_SENTINEL",
        extra_meta={"visibility": "public"},
    )

    # Non-dot private: true stream
    ls_ep = repo / "specs" / "secret_local" / "EPIC_004_LPR"
    _write_epic(ls_ep, "EPIC_004_LPR")
    _write_card(ls_ep, "S1-LOC", "LocalStreamCard", body="LOCAL_STREAM_SENTINEL")

    # Direct EPIC.md repo_private
    rpd_ep = repo / "specs" / "EPIC_005_RPD"
    _write_epic(rpd_ep, "EPIC_005_RPD", extra_meta={"visibility": "repo_private"})
    _write_card(
        rpd_ep,
        "S1-RPD",
        "DirectRepoPrivateCard",
        body="RPD_ONLY_DOC_SENTINEL",
        extra_meta={"visibility": "repo_private"},
    )

    # Isolated scope epic (mount:vault)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_epic(mnt_ep, "EPIC_006_MNT", extra_meta={"scope_id": "mount:vault"})
    _write_card(mnt_ep, "S1-MNT", "IsolatedMountCard", body="MNT_ONLY_SENTINEL")

    return repo


def _invoke_site(srv, method: str, target: str, *, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    buf = io.BytesIO()

    class _FakeSocket:
        def makefile(self, mode: str, *_a, **_kw):
            if "r" in mode:
                raw = f"{method} {target} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                for k, v in hdrs.items():
                    raw += f"{k}: {v}\r\n"
                raw += "\r\n"
                return io.BytesIO(raw.encode("utf-8"))
            return buf

        def sendall(self, data: bytes) -> None:
            buf.write(data)

        def close(self) -> None:
            pass

    srv.RequestHandlerClass(_FakeSocket(), ("127.0.0.1", 12345), srv)
    raw_resp = buf.getvalue()
    head_bytes, _, body = raw_resp.partition(b"\r\n\r\n")
    lines = head_bytes.decode("latin1").split("\r\n")
    status = int(lines[0].split()[1])
    resp_hdrs: dict[str, str] = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            resp_hdrs[k.strip().lower()] = v.strip()
    return status, resp_hdrs, body


def test_p0_r8_1_autopilot_dry_run_scopes_installed_and_fallback(tmp_path: Path) -> None:
    for posture in ("private_team", "local_only"):
        repo = _make_r8_repo(tmp_path, name=f"r8_ap_{posture}", posture=posture)
        srv = cns_site.create_live_server(
            repo,
            host="127.0.0.1",
            port=0,
            exclude_private=False,
            writable=False,
            epic_mod=epic_mod,
        )
        try:
            # --- X-CNS-Scopes: public (installed module path) ---
            st, _h, b = _invoke_site(srv, "GET", "/api/autopilot/dry-run", headers={"X-CNS-Scopes": "public"})
            assert st == 200
            data = json.loads(b.decode("utf-8"))
            assert data.get("module_installed") is True
            assert data.get("candidate_cards") == [], data

            for hidden_ep in ("EPIC_002_STR", "EPIC_003_LPE", "EPIC_004_LPR", "EPIC_005_RPD", "EPIC_006_MNT"):
                st_e, _he, b_e = _invoke_site(
                    srv,
                    "GET",
                    f"/api/autopilot/dry-run?epic={hidden_ep}",
                    headers={"X-CNS-Scopes": "public"},
                )
                assert st_e == 200
                data_e = json.loads(b_e.decode("utf-8"))
                assert data_e.get("candidate_cards") == [], (posture, hidden_ep, data_e)

            # Direct dispatch_epic call with public viewer also hides everything non-public
            direct_pub = autopilot_mod.dispatch_epic(
                repo,
                dry_run=True,
                once=True,
                max_workers=10,
                viewer=cns_storage.ViewerContext.public_only(),
            )
            assert direct_pub.get("candidate_cards") == [], direct_pub

            # --- X-CNS-Scopes: public,repo_private (installed module path) ---
            st_rp_str, _h_rs, b_rs = _invoke_site(
                srv,
                "GET",
                "/api/autopilot/dry-run?epic=EPIC_002_STR",
                headers={"X-CNS-Scopes": "public,repo_private"},
            )
            assert st_rp_str == 200
            rs_json = json.loads(b_rs.decode("utf-8"))
            assert rs_json.get("candidate_cards") == ["EPIC_002_STR/S1-STR"], (posture, rs_json)

            st_rp_rpd, _h_rr, b_rr = _invoke_site(
                srv,
                "GET",
                "/api/autopilot/dry-run?epic=EPIC_005_RPD",
                headers={"X-CNS-Scopes": "public,repo_private"},
            )
            assert st_rp_rpd == 200
            rr_json = json.loads(b_rr.decode("utf-8"))
            assert rr_json.get("candidate_cards") == ["EPIC_005_RPD/S1-RPD"], (posture, rr_json)

            for denied_ep in ("EPIC_003_LPE", "EPIC_004_LPR", "EPIC_006_MNT"):
                st_d, _hd, b_d = _invoke_site(
                    srv,
                    "GET",
                    f"/api/autopilot/dry-run?epic={denied_ep}",
                    headers={"X-CNS-Scopes": "public,repo_private"},
                )
                assert st_d == 200
                d_json = json.loads(b_d.decode("utf-8"))
                assert d_json.get("candidate_cards") == [], (posture, denied_ep, d_json)

            # Explicit ?exclude_private=true overrides public,repo_private and hides repo_private
            st_excl, _hex, b_excl = _invoke_site(
                srv,
                "GET",
                "/api/autopilot/dry-run?epic=EPIC_002_STR&exclude_private=true",
                headers={"X-CNS-Scopes": "public,repo_private"},
            )
            assert st_excl == 200
            assert json.loads(b_excl.decode("utf-8")).get("candidate_cards") == []

            # --- Fallback path (modules/autopilot absent) ---
            with patch.object(cns_site, "_load_cns_autopilot_module", return_value=None):
                st_fb_pub, _hf1, b_fb_pub = _invoke_site(
                    srv, "GET", "/api/autopilot/dry-run", headers={"X-CNS-Scopes": "public"}
                )
                assert st_fb_pub == 200
                fb_pub_uids = {it.get("card_uid") for it in json.loads(b_fb_pub.decode("utf-8")).get("dispatched") or []}
                assert fb_pub_uids == set(), (posture, fb_pub_uids)

                st_fb_rp, _hf2, b_fb_rp = _invoke_site(
                    srv, "GET", "/api/autopilot/dry-run", headers={"X-CNS-Scopes": "public,repo_private"}
                )
                assert st_fb_rp == 200
                fb_rp_uids = {it.get("card_uid") for it in json.loads(b_fb_rp.decode("utf-8")).get("dispatched") or []}
                assert "EPIC_002_STR/S1-STR" in fb_rp_uids
                assert "EPIC_005_RPD/S1-RPD" in fb_rp_uids
                assert "EPIC_003_LPE/S1-LPE" not in fb_rp_uids
                assert "EPIC_004_LPR/S1-LOC" not in fb_rp_uids
                assert "EPIC_006_MNT/S1-MNT" not in fb_rp_uids
        finally:
            srv.server_close()


def test_p1_r8_1a_site_http_clean_repo_private_and_isolation(tmp_path: Path) -> None:
    repo = _make_r8_repo(tmp_path, name="r8_http_repo", posture="private_team")

    # Add a public card upgraded to mount:vault via sidecar and a downgrade attempt on S1-STR
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_card(pub_ep, "S2-SC", "SidecarIsolatedCard", body="SIDECAR_MNT_SENTINEL", extra_meta={"visibility": "public"})
    sidecar = repo / ".cns-local" / "storage_scopes_default.json"
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/team/EPIC_002_STR/_cns/work/S1-STR.md": "public",
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:vault",
                },
            }
        ),
        encoding="utf-8",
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
        # 1. GET /api/snapshot.json
        st_sn_pub, _hsp, b_sn_pub = _invoke_site(srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public"})
        assert st_sn_pub == 200
        uids_pub = {it.get("uid") for it in json.loads(b_sn_pub.decode("utf-8")).get("items") or []}
        assert "EPIC_001_PUB/S1-PUB" in uids_pub
        for hidden_uid in (
            "EPIC_002_STR/S1-STR",
            "EPIC_002_STR/S2-WIDEN",
            "EPIC_003_LPE/S1-LPE",
            "EPIC_004_LPR/S1-LOC",
            "EPIC_005_RPD/S1-RPD",
            "EPIC_006_MNT/S1-MNT",
            "EPIC_001_PUB/S2-SC",
        ):
            assert hidden_uid not in uids_pub, hidden_uid

        st_sn_rp, _hsr, b_sn_rp = _invoke_site(
            srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public,repo_private"}
        )
        assert st_sn_rp == 200
        uids_rp = {it.get("uid") for it in json.loads(b_sn_rp.decode("utf-8")).get("items") or []}
        assert "EPIC_002_STR/S1-STR" in uids_rp
        assert "EPIC_005_RPD/S1-RPD" in uids_rp
        for hidden_rp in ("EPIC_003_LPE/S1-LPE", "EPIC_004_LPR/S1-LOC", "EPIC_006_MNT/S1-MNT", "EPIC_001_PUB/S2-SC"):
            assert hidden_rp not in uids_rp, hidden_rp

        # 2. GET /api/doc (?path= and ?uid=)
        doc_targets_rp_ok = [
            ("/api/doc?path=specs/team/EPIC_002_STR/_cns/work/S1-STR.md", b"TEAM_ONLY_DOC_SENTINEL"),
            ("/api/doc?uid=EPIC_002_STR/S1-STR", b"TEAM_ONLY_DOC_SENTINEL"),
            ("/api/doc?path=specs/team/EPIC_002_STR/_cns/work/S2-WIDEN.md", b"TEAM_WIDEN_SENTINEL"),
            ("/api/doc?path=specs/EPIC_005_RPD/_cns/work/S1-RPD.md", b"RPD_ONLY_DOC_SENTINEL"),
            ("/api/doc?uid=EPIC_005_RPD/S1-RPD", b"RPD_ONLY_DOC_SENTINEL"),
        ]
        for url, sentinel in doc_targets_rp_ok:
            st_p, _hp, b_p = _invoke_site(srv, "GET", url, headers={"X-CNS-Scopes": "public"})
            if "?uid=" in url:
                assert st_p in (403, 404), (url, st_p, b_p)
            else:
                assert st_p == 403, (url, st_p, b_p)
            assert sentinel not in b_p

            st_r, _hr, b_r = _invoke_site(srv, "GET", url, headers={"X-CNS-Scopes": "public,repo_private"})
            assert st_r == 200, (url, st_r, b_r)
            assert sentinel in b_r

            st_ex, _hex, b_ex = _invoke_site(
                srv, "GET", f"{url}&exclude_private=true", headers={"X-CNS-Scopes": "public,repo_private"}
            )
            if "?uid=" in url:
                assert st_ex in (403, 404), (url, st_ex, b_ex)
            else:
                assert st_ex == 403, (url, st_ex, b_ex)
            assert sentinel not in b_ex

        doc_targets_lp_denied = [
            ("/api/doc?path=specs/EPIC_003_LPE/_cns/work/S1-LPE.md", b"LP_SECRET_SENTINEL"),
            ("/api/doc?path=specs/secret_local/EPIC_004_LPR/_cns/work/S1-LOC.md", b"LOCAL_STREAM_SENTINEL"),
            ("/api/doc?path=specs/EPIC_006_MNT/_cns/work/S1-MNT.md", b"MNT_ONLY_SENTINEL"),
            ("/api/doc?path=specs/EPIC_001_PUB/_cns/work/S2-SC.md", b"SIDECAR_MNT_SENTINEL"),
        ]
        for url, sentinel in doc_targets_lp_denied:
            for hdr_val in ("public", "public,repo_private"):
                st_d, _hd, b_d = _invoke_site(srv, "GET", url, headers={"X-CNS-Scopes": hdr_val})
                assert st_d == 403, (hdr_val, url, st_d, b_d)
                assert sentinel not in b_d

        # local_private viewer can read local_private docs, still blocked on isolated mount:vault
        st_lp_ok, _hlp, b_lp_ok = _invoke_site(
            srv,
            "GET",
            "/api/doc?path=specs/EPIC_003_LPE/_cns/work/S1-LPE.md",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st_lp_ok == 200
        assert b"LP_SECRET_SENTINEL" in b_lp_ok

        st_lp_mnt, _hmnt, b_lp_mnt = _invoke_site(
            srv,
            "GET",
            "/api/doc?path=specs/EPIC_006_MNT/_cns/work/S1-MNT.md",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st_lp_mnt == 403
        assert b"MNT_ONLY_SENTINEL" not in b_lp_mnt

        # 3. GET /api/card/dirty-diff and GET /api/card/attempts
        for route_tmpl in (
            "/api/card/dirty-diff?epic={ep}&card={cid}",
            "/api/card/attempts?epic={ep}&card={cid}",
        ):
            for ep, cid in (("EPIC_002_STR", "S1-STR"), ("EPIC_005_RPD", "S1-RPD")):
                url = route_tmpl.format(ep=ep, cid=cid)
                st_p, _hp, _bp = _invoke_site(srv, "GET", url, headers={"X-CNS-Scopes": "public"})
                assert st_p == 403, (url, st_p)

                st_r, _hr, _br = _invoke_site(srv, "GET", url, headers={"X-CNS-Scopes": "public,repo_private"})
                assert st_r == 200, (url, st_r, _br)

                st_ex, _hex, _bex = _invoke_site(
                    srv, "GET", f"{url}&exclude_private=true", headers={"X-CNS-Scopes": "public,repo_private"}
                )
                assert st_ex == 403, (url, st_ex)

            for ep, cid in (
                ("EPIC_003_LPE", "S1-LPE"),
                ("EPIC_004_LPR", "S1-LOC"),
                ("EPIC_006_MNT", "S1-MNT"),
                ("EPIC_001_PUB", "S2-SC"),
            ):
                url = route_tmpl.format(ep=ep, cid=cid)
                for hdr_val in ("public", "public,repo_private"):
                    st_d, _hd, _bd = _invoke_site(srv, "GET", url, headers={"X-CNS-Scopes": hdr_val})
                    assert st_d == 403, (hdr_val, url, st_d)
    finally:
        srv.server_close()
