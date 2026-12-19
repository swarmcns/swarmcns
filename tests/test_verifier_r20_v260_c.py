"""Regression tests for Verifier Round-20 finding P1-R20-3.

Covers:
1. Absent-``EPIC.md`` mount-only ``EPIC_007_ABS`` (``_cns/work/`` only, no
   ``EPIC.md``, ``storage.mounts.vault_abs.default_scope: mount:vault``):
   - Discovered by ``cns_mcp._discover_repo_epics`` (both via ``streams``
     ``epics_list`` and via ``storage.mounts`` alone).
   - ``cns_mcp._epic_scope_info``, ``cns_autopilot_status``, and
     ``cns_skills_status`` hide ``is_private=True`` epic/card records from
     ``public`` and ``public,repo_private,local_private`` while exposing them
     to ``public,mount:vault``.
   - ``cns_site._collect_autopilot_scope_index``, ``GET /api/autopilot/status``,
     and ``cns_site._filter_quarantined_cards_for_viewer`` do the same.
   - ``cns_site._is_path_in_private_scope`` and
     ``GET /api/doc?path=specs/EPIC_007_ABS/nonexistent_secret.md`` return
     ``403`` for ``public`` / ``public,repo_private,local_private`` (zero
     existence oracle) and ``404`` for ``public,mount:vault``.
2. Dangling-symlink ``EPIC.md`` epics (``_cns/EPIC.md`` -> nonexistent target,
   with or without ``work/``, and dual-dir ``_cns/`` + dangling
   ``_eos/EPIC.md``) are discovered and fail closed to ``local_private`` across
   MCP, HTTP autopilot status, quarantine filtering, and ``GET /api/doc``.
3. ``_is_path_in_private_scope`` folds ancestor epic sidecars (``<ep_rel>``,
   ``<ep_rel>/EPIC.md``, ``_cns/EPIC.md``, ``_eos/EPIC.md``) even when
   ``EPIC.md`` and the target file do not exist, and fails closed on invalid
   ``storage.mounts`` config or corrupt/symlinked sidecars (for both
   ``viewer=None`` and scoped viewers).
4. ``STATE.md``-only epic (no ``EPIC.md``, no ``work/``) under a mount root
   is discovered and isolated to the mount's ``default_scope``.
"""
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
import cns_mcp  # noqa: E402
import cns_site  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
from test_verifier_r12_v260_b import _call_tool, _make_r12_b_repo  # noqa: E402
from test_verifier_r9_v260_a import _invoke_site, _write_card  # noqa: E402


def _viewer(scopes: list[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id="test", visible=frozenset(scopes))


def _update_cfg(repo: Path, mutator: Any) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    mutator(cfg)
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def _record_epic_and_card_sentinels(
    repo: Path,
    epic_id: str,
    card_id: str | None,
    prefix: str,
) -> tuple[str, ...]:
    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    sentinels: list[str] = []
    s_ep_led = f"{prefix}_EPIC_LEDGER"
    ledger.record_outcome("win", epic_id=epic_id, reason=s_ep_led, is_private=True)
    sentinels.append(s_ep_led)
    if card_id:
        s_cd_led = f"{prefix}_CARD_LEDGER"
        ledger.record_outcome(
            "win",
            epic_id=epic_id,
            card_uid=f"{epic_id}/{card_id}",
            card_id=card_id,
            reason=s_cd_led,
            is_private=True,
        )
        sentinels.append(s_cd_led)

    s_ep_sk = f"{prefix}_EPIC_SKILL"
    obs_ep = cns_skills.record_observation(
        repo,
        s_ep_sk,
        name=f"{prefix.lower()}-ep-skill",
        epic_id=epic_id,
        is_private=True,
    )
    cns_skills.admit_skill(
        repo,
        obs_ep["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )
    sentinels.append(s_ep_sk)

    if card_id:
        s_cd_sk = f"{prefix}_CARD_SKILL"
        obs_cd = cns_skills.record_observation(
            repo,
            s_cd_sk,
            name=f"{prefix.lower()}-card-skill",
            epic_id=epic_id,
            source_card_uid=f"{epic_id}/{card_id}",
            is_private=True,
        )
        cns_skills.admit_skill(
            repo,
            obs_cd["observation_id"],
            verify_receipt_ok=True,
            bakeoff_delta=1.0,
            human_approved=True,
            admitted_by="owner",
        )
        sentinels.append(s_cd_sk)
    return tuple(sentinels)


def test_p1_r20_3_absent_epic_md_mount_only_discovery_and_isolation(tmp_path: Path) -> None:
    """Absent-EPIC.md mount-only EPIC_007_ABS isolates ledger/skills/cards to mount:vault."""
    repo = _make_r12_b_repo(tmp_path)

    def _add_abs_mount(cfg: dict[str, Any]) -> None:
        mounts = cfg.setdefault("storage", {}).setdefault("mounts", {})
        mounts["vault_abs"] = {
            "backend": "git_plain",
            "root": "specs/EPIC_007_ABS",
            "default_scope": "mount:vault",
        }
        mounts["vault_unlisted"] = {
            "backend": "git_plain",
            "root": "specs/EPIC_009_UNL",
            "default_scope": "mount:vault",
        }
        cfg.setdefault("streams", []).append(
            {
                "id": "abs-list",
                "kind": "epics_list",
                "paths": ["specs/EPIC_007_ABS"],
                "visibility": "public",
            }
        )

    _update_cfg(repo, _add_abs_mount)

    # Absent EPIC.md epic in BOTH streams.epics_list and storage.mounts.
    abs_ep = repo / "specs" / "EPIC_007_ABS"
    (abs_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    _write_card(abs_ep, "S1-ABS", "AbsentEpicMdCard", status="pending", body="ABS_CARD_SECRET_701")

    # STATE.md-only epic (no EPIC.md, no work/, no streams entry) under storage.mounts alone.
    unlisted_ep = repo / "specs" / "EPIC_009_UNL"
    (unlisted_ep / "_cns").mkdir(parents=True, exist_ok=True)
    (unlisted_ep / "_cns" / "STATE.md").write_text("# Unlisted State\n", encoding="utf-8")

    s_abs = _record_epic_and_card_sentinels(repo, "EPIC_007_ABS", "S1-ABS", "ABS701")
    s_unl = _record_epic_and_card_sentinels(repo, "EPIC_009_UNL", None, "UNL702")
    all_sentinels = s_abs + s_unl

    # Discovery & direct scope helper assertions.
    mcp_ep_names = {ep.name for ep in cns_mcp._discover_repo_epics(repo)}
    assert "EPIC_007_ABS" in mcp_ep_names
    assert "EPIC_009_UNL" in mcp_ep_names
    assert cns_mcp._epic_scope_info(repo, abs_ep) == (True, "mount:vault")
    assert cns_mcp._epic_scope_info(repo, unlisted_ep) == (True, "mount:vault")

    priv_ep_lp, _, _, _, _ = cns_site._collect_autopilot_scope_index(
        repo, epic_mod=epic_mod, viewer=_viewer(["public", "repo_private", "local_private"])
    )
    assert "EPIC_007_ABS" in priv_ep_lp
    assert "EPIC_009_UNL" in priv_ep_lp

    priv_ep_v, _, _, _, (iso_ep_v, _, _, _) = cns_site._collect_autopilot_scope_index(
        repo, epic_mod=epic_mod, viewer=_viewer(["public", "mount:vault"])
    )
    assert "EPIC_007_ABS" not in priv_ep_v
    assert "EPIC_009_UNL" not in priv_ep_v
    assert "EPIC_007_ABS" in iso_ep_v
    assert "EPIC_009_UNL" in iso_ep_v

    # MCP cns_autopilot_status & cns_skills_status.
    for denied in (["public"], ["public", "repo_private", "local_private"]):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=denied)
        for tool in ("cns_autopilot_status", "cns_skills_status"):
            is_err, pay = _call_tool(srv, tool, {"exclude_private": False})
            assert not is_err, pay
            blob = json.dumps(pay)
            for s in all_sentinels:
                assert s not in blob, (denied, tool, s)

    srv_v = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    is_err_ap, pay_ap = _call_tool(srv_v, "cns_autopilot_status", {"exclude_private": False})
    assert not is_err_ap, pay_ap
    ap_blob = json.dumps(pay_ap)
    for s in ("ABS701_EPIC_LEDGER", "ABS701_CARD_LEDGER", "UNL702_EPIC_LEDGER"):
        assert s in ap_blob, ("cns_autopilot_status", s)

    is_err_sk, pay_sk = _call_tool(srv_v, "cns_skills_status", {"exclude_private": False})
    assert not is_err_sk, pay_sk
    sk_blob = json.dumps(pay_sk)
    for s in ("ABS701_EPIC_SKILL", "ABS701_CARD_SKILL", "UNL702_EPIC_SKILL"):
        assert s in sk_blob, ("cns_skills_status", s)

    # HTTP GET /api/autopilot/status & GET /api/doc existence-oracle checks.
    site_srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=_viewer(["public", "repo_private", "local_private", "mount:vault"]),
    )
    try:
        for hdr in ("public", "public,repo_private,local_private"):
            st, _, body = _invoke_site(
                site_srv,
                "GET",
                "/api/autopilot/status",
                headers={"X-CNS-Scopes": hdr},
            )
            assert st == 200
            raw = body.decode("utf-8")
            for s in all_sentinels:
                assert s not in raw, (hdr, s)

            # Non-existent file under absent-EPIC.md mount-only epic MUST return 403, not 404.
            st_doc, _, _ = _invoke_site(
                site_srv,
                "GET",
                "/api/doc?path=specs/EPIC_007_ABS/nonexistent_secret.md",
                headers={"X-CNS-Scopes": hdr},
            )
            assert st_doc == 403, (hdr, st_doc)

            st_unl, _, _ = _invoke_site(
                site_srv,
                "GET",
                "/api/doc?path=specs/EPIC_009_UNL/nonexistent_secret.md",
                headers={"X-CNS-Scopes": hdr},
            )
            assert st_unl == 403, (hdr, st_unl)

        st_v, _, body_v = _invoke_site(
            site_srv,
            "GET",
            "/api/autopilot/status",
            headers={"X-CNS-Scopes": "public,mount:vault"},
        )
        assert st_v == 200
        raw_v = body_v.decode("utf-8")
        for s in all_sentinels:
            assert s in raw_v, ("public,mount:vault", s)

        st_doc_v, _, _ = _invoke_site(
            site_srv,
            "GET",
            "/api/doc?path=specs/EPIC_007_ABS/nonexistent_secret.md",
            headers={"X-CNS-Scopes": "public,mount:vault"},
        )
        assert st_doc_v == 404, st_doc_v
    finally:
        site_srv.server_close()

    # _filter_quarantined_cards_for_viewer must isolate absent-EPIC.md mount-only cards.
    q_uids = ["EPIC_007_ABS/S1-ABS", "EPIC_001_PUB/S1-PUB"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, q_uids, viewer=_viewer(["public"]), epic_mod=epic_mod
    ) == ["EPIC_001_PUB/S1-PUB"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, q_uids, viewer=_viewer(["public", "repo_private", "local_private"]), epic_mod=epic_mod
    ) == ["EPIC_001_PUB/S1-PUB"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, q_uids, viewer=_viewer(["public", "mount:vault"]), epic_mod=epic_mod
    ) == ["EPIC_007_ABS/S1-ABS", "EPIC_001_PUB/S1-PUB"]


def test_p1_r20_3_dangling_symlink_epic_md_fails_closed(tmp_path: Path) -> None:
    """Dangling-symlink EPIC.md (including dual _cns + dangling _eos) fails closed to local_private."""
    repo = _make_r12_b_repo(tmp_path)

    # Dangling symlink _cns/EPIC.md with NO work/ dir, listed via streams.epics_dir: specs.
    dng_ep = repo / "specs" / "EPIC_008_DNG"
    (dng_ep / "_cns").mkdir(parents=True, exist_ok=True)
    (dng_ep / "_cns" / "EPIC.md").symlink_to(tmp_path / "does_not_exist_target.md")

    # Dual-dir epic: _cns/ has work/ (no EPIC.md), _eos/EPIC.md is a dangling symlink.
    dual_ep = repo / "specs" / "EPIC_010_DUL"
    (dual_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (dual_ep / "_eos").mkdir(parents=True, exist_ok=True)
    (dual_ep / "_eos" / "EPIC.md").symlink_to(tmp_path / "does_not_exist_dual.md")
    _write_card(dual_ep, "S1-DUAL", "DualDanglingCard", status="pending", body="DUAL_DNG_SECRET")

    s_dng = _record_epic_and_card_sentinels(repo, "EPIC_008_DNG", None, "DNG801")
    s_dual = _record_epic_and_card_sentinels(repo, "EPIC_010_DUL", "S1-DUAL", "DUAL802")
    all_sentinels = s_dng + s_dual

    # Discovery and _epic_scope_info fail closed to local_private.
    mcp_ep_names = {ep.name for ep in cns_mcp._discover_repo_epics(repo)}
    assert "EPIC_008_DNG" in mcp_ep_names
    assert "EPIC_010_DUL" in mcp_ep_names
    assert cns_mcp._epic_scope_info(repo, dng_ep) == (True, "local_private")
    assert cns_mcp._epic_scope_info(repo, dual_ep) == (True, "local_private")

    # MCP checks: hidden from public and mount:vault, visible to local_private.
    for denied in (["public"], ["public", "mount:vault"], ["public", "repo_private"]):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=denied)
        for tool in ("cns_autopilot_status", "cns_skills_status"):
            is_err, pay = _call_tool(srv, tool, {"exclude_private": False})
            assert not is_err, pay
            blob = json.dumps(pay)
            for s in all_sentinels:
                assert s not in blob, (denied, tool, s)

    srv_lp = cns_mcp.CnsMcpServer(
        repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"]
    )
    is_err_ap, pay_ap = _call_tool(srv_lp, "cns_autopilot_status", {"exclude_private": False})
    assert not is_err_ap, pay_ap
    for s in ("DNG801_EPIC_LEDGER", "DUAL802_EPIC_LEDGER", "DUAL802_CARD_LEDGER"):
        assert s in json.dumps(pay_ap)

    # HTTP checks: hidden from public & mount:vault, visible to local_private; /api/doc returns 403.
    site_srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=_viewer(["public", "repo_private", "local_private", "mount:vault"]),
    )
    try:
        for hdr in ("public", "public,mount:vault"):
            st, _, body = _invoke_site(
                site_srv,
                "GET",
                "/api/autopilot/status",
                headers={"X-CNS-Scopes": hdr},
            )
            assert st == 200
            raw = body.decode("utf-8")
            for s in all_sentinels:
                assert s not in raw, (hdr, s)

            for p in (
                "specs/EPIC_008_DNG/nonexistent_secret.md",
                "specs/EPIC_010_DUL/nonexistent_secret.md",
            ):
                st_doc, _, _ = _invoke_site(
                    site_srv,
                    "GET",
                    f"/api/doc?path={p}",
                    headers={"X-CNS-Scopes": hdr},
                )
                assert st_doc == 403, (hdr, p, st_doc)

        st_lp, _, body_lp = _invoke_site(
            site_srv,
            "GET",
            "/api/autopilot/status",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st_lp == 200
        raw_lp = body_lp.decode("utf-8")
        for s in all_sentinels:
            assert s in raw_lp, s
    finally:
        site_srv.server_close()

    # _filter_quarantined_cards_for_viewer fails closed on dangling-symlink EPIC.md epics.
    q_uids = ["EPIC_010_DUL/S1-DUAL", "EPIC_001_PUB/S1-PUB"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, q_uids, viewer=_viewer(["public", "mount:vault"]), epic_mod=epic_mod
    ) == ["EPIC_001_PUB/S1-PUB"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, q_uids, viewer=_viewer(["public", "repo_private", "local_private"]), epic_mod=epic_mod
    ) == ["EPIC_001_PUB/S1-PUB"]


def test_p1_r20_3_is_path_in_private_scope_sidecar_and_invalid_mount_fail_closed(tmp_path: Path) -> None:
    """_is_path_in_private_scope enforces ancestor sidecars and fails closed on invalid mount/sidecar."""
    repo = _make_r12_b_repo(tmp_path)
    site_srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=_viewer(["public", "repo_private", "local_private", "mount:vault"]),
    )
    try:
        # Ancestor epic sidecars without EPIC.md on disk (and non-existent target doc).
        sc_path = repo / ".cns-local" / "storage_scopes_default.json"
        sc_path.parent.mkdir(parents=True, exist_ok=True)
        sc_path.write_text(
            json.dumps(
                {
                    "specs/EPIC_009_SC_DIR": "mount:vault",
                    "specs/EPIC_009_SC_EMD/EPIC.md": "local_private",
                    "specs/EPIC_009_SC_CNS/_cns/EPIC.md": "mount:vault",
                    "specs/EPIC_009_SC_EOS/_eos/EPIC.md": "local_private",
                }
            ),
            encoding="utf-8",
        )
        for p, denied_hdrs in (
            ("specs/EPIC_009_SC_DIR/nonexistent_secret.md", ("public", "public,local_private")),
            ("specs/EPIC_009_SC_EMD/nonexistent_secret.md", ("public", "public,mount:vault")),
            ("specs/EPIC_009_SC_CNS/nonexistent_secret.md", ("public", "public,local_private")),
            ("specs/EPIC_009_SC_EOS/nonexistent_secret.md", ("public", "public,mount:vault")),
        ):
            for hdr in denied_hdrs:
                st, _, _ = _invoke_site(
                    site_srv,
                    "GET",
                    f"/api/doc?path={p}",
                    headers={"X-CNS-Scopes": hdr},
                )
                assert st == 403, (p, hdr, st)

        # Corrupt sidecar fails closed for GET /api/doc even on public epic.
        sc_path.write_text("{not valid json", encoding="utf-8")
        st_bad_sc, _, _ = _invoke_site(
            site_srv,
            "GET",
            "/api/doc?path=specs/EPIC_001_PUB/nonexistent.md",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_bad_sc == 403, st_bad_sc
        st_bad_sc_lp, _, _ = _invoke_site(
            site_srv,
            "GET",
            "/api/doc?path=specs/EPIC_001_PUB/nonexistent.md",
            headers={"X-CNS-Scopes": "public,local_private"},
        )
        assert st_bad_sc_lp == 404, st_bad_sc_lp

        # Remove corrupt sidecar, then break storage.mounts default_scope -> fail closed.
        sc_path.write_text("{}", encoding="utf-8")
        _update_cfg(
            repo,
            lambda cfg: cfg.setdefault("storage", {}).setdefault("mounts", {}).update(
                {"bad": {"backend": "git_plain", "root": "specs/EPIC_001_PUB", "default_scope": "bad scope!!"}}
            ),
        )
        st_bad_mnt, _, _ = _invoke_site(
            site_srv,
            "GET",
            "/api/doc?path=specs/EPIC_001_PUB/nonexistent.md",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_bad_mnt == 403, st_bad_mnt
        st_bad_mnt_lp, _, _ = _invoke_site(
            site_srv,
            "GET",
            "/api/doc?path=specs/EPIC_001_PUB/nonexistent.md",
            headers={"X-CNS-Scopes": "public,local_private"},
        )
        assert st_bad_mnt_lp == 404, st_bad_mnt_lp
    finally:
        site_srv.server_close()
