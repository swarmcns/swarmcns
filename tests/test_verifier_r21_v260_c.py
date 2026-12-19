"""Regression tests for Verifier Round-21 finding P1-R21-3.

Covers:
1. Invalid ``storage.default_scope: "bad scope!!"`` and invalid
   ``storage.mounts.bad`` fail closed across ALL viewers (including
   ``public,repo_private,local_private`` and ``public,mount:vault``) on
   ``cns_autopilot_status``, ``cns_skills_status``, ``cns_autopilot_report``,
   ``cns_reflex_status``, and ``GET /api/autopilot/status`` with
   ``fail_closed=True`` and diagnostic ``scope_warnings``.
2. Corrupt/symlinked sidecar JSON fails closed across ALL viewers on
   ``cns_autopilot_status``, ``cns_skills_status``, and
   ``GET /api/autopilot/status``.
3. ``GET /api/doc`` returns ``403`` unconditionally (zero ``403``/``422`` vs
   ``404`` existence oracle) for ``public``, ``public,local_private``, and
   ``public,mount:vault`` under corrupt sidecar JSON or invalid
   ``storage.mounts.bad`` for both existing and nonexistent files.
4. Symlinked ``_cns`` / ``_eos`` meta dirs (including dangling ``_cns`` symlink
   on ``specs/EPIC_011_SYM``) are discovered by ``_is_discoverable_epic_dir``
   in both ``cns_mcp`` and ``cns_site`` and blocked for ALL viewers (including
   ``public,repo_private,local_private``) across ``cns_autopilot_status``,
   ``cns_skills_status``, ``GET /api/autopilot/status``,
   ``_filter_quarantined_cards_for_viewer``, and ``GET /api/doc``.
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


def _record_epic_sentinels(repo: Path, epic_id: str, prefix: str, card_id: str | None = None) -> tuple[str, ...]:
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


def _setup_vault_epics(tmp_path: Path) -> tuple[Path, tuple[str, ...]]:
    repo = _make_r12_b_repo(tmp_path)
    abs_ep = repo / "specs" / "EPIC_007_ABS"
    (abs_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    _write_card(abs_ep, "S1-ABS", "AbsVaultCard", status="pending", body="ABS_VAULT_BODY")

    unl_ep = repo / "specs" / "EPIC_009_UNL"
    (unl_ep / "_cns").mkdir(parents=True, exist_ok=True)
    (unl_ep / "_cns" / "STATE.md").write_text("# State\nUNL_VAULT_STATE\n", encoding="utf-8")

    s_abs = _record_epic_sentinels(repo, "EPIC_007_ABS", "ABS701", card_id="S1-ABS")
    s_unl = _record_epic_sentinels(repo, "EPIC_009_UNL", "UNL902")

    _update_cfg(
        repo,
        lambda cfg: cfg.setdefault("storage", {}).setdefault("mounts", {}).update(
            {
                "vault_abs": {
                    "backend": "git_plain",
                    "root": "specs/EPIC_007_ABS",
                    "default_scope": "mount:vault",
                },
                "vault_unl": {
                    "backend": "git_plain",
                    "root": "specs/EPIC_009_UNL",
                    "default_scope": "mount:vault",
                },
            }
        ),
    )
    return repo, s_abs + s_unl


def test_p1_r21_3_invalid_default_scope_and_invalid_mount_fail_closed_all_viewers(tmp_path: Path) -> None:
    """Live Repro A: invalid storage.default_scope or storage.mounts.bad never leaks mount:vault to local_private."""
    repo, sentinels = _setup_vault_epics(tmp_path)
    all_scope_sets = (
        ["public"],
        ["public", "repo_private"],
        ["public", "repo_private", "local_private"],
        ["public", "mount:vault"],
    )

    for case_name, mutator in (
        (
            "bad_default_scope",
            lambda cfg: cfg.setdefault("storage", {}).update({"default_scope": "bad scope!!"}),
        ),
        (
            "bad_mount_entry",
            lambda cfg: cfg.setdefault("storage", {}).setdefault("mounts", {}).update(
                {"bad": {"backend": "git_plain", "root": "specs/EPIC_001_PUB", "default_scope": "bad scope!!"}}
            ),
        ),
    ):
        _update_cfg(repo, mutator)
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
            for scopes in all_scope_sets:
                srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
                for tool in ("cns_autopilot_status", "cns_skills_status", "cns_autopilot_report", "cns_reflex_status"):
                    is_err, pay = _call_tool(srv, tool, {"exclude_private": False})
                    assert not is_err, (case_name, scopes, tool, pay)
                    assert pay.get("fail_closed") is True, (case_name, scopes, tool, pay)
                    assert pay.get("scope_warnings"), (case_name, scopes, tool, pay)
                    blob = json.dumps(pay)
                    for s in sentinels:
                        assert s not in blob, (case_name, scopes, tool, s)
                _, ap_pay = _call_tool(srv, "cns_autopilot_status", {"exclude_private": False})
                assert ap_pay["ledger"]["recent"] == []
                assert ap_pay["ledger"]["retained_count"] == 0
                assert ap_pay["agents"] == []
                _, sk_pay = _call_tool(srv, "cns_skills_status", {"exclude_private": False})
                assert sk_pay["observations"] == []
                assert sk_pay["admitted_skills"] == []
                assert sk_pay["tampered"] == []

                hdr = ",".join(scopes)
                st, _, body = _invoke_site(
                    site_srv,
                    "GET",
                    "/api/autopilot/status",
                    headers={"X-CNS-Scopes": hdr},
                )
                assert st == 200, (case_name, hdr, st)
                http_pay = json.loads(body.decode("utf-8"))
                assert http_pay.get("fail_closed") is True, (case_name, hdr, http_pay)
                assert http_pay.get("scope_warnings"), (case_name, hdr, http_pay)
                assert http_pay["ledger"]["recent"] == []
                assert http_pay["skills"]["observations"] == []
                assert http_pay["skills"]["admitted_skills"] == []
                assert http_pay["skills"]["tampered"] == []
                assert http_pay["wave_history"] == []
                assert http_pay["agents"] == []
                assert http_pay["quarantined_cards"] == []
                raw = body.decode("utf-8")
                for s in sentinels:
                    assert s not in raw, (case_name, hdr, s)
        finally:
            site_srv.server_close()

        # Reset bad fields before next case.
        _update_cfg(
            repo,
            lambda cfg: (
                cfg.setdefault("storage", {}).pop("default_scope", None),
                cfg.setdefault("storage", {}).get("mounts", {}).pop("bad", None),
            ),
        )


def test_p1_r21_3_corrupt_sidecar_fails_closed_all_viewers(tmp_path: Path) -> None:
    """Corrupt sidecar JSON fails closed for ALL viewers including public,repo_private,local_private."""
    repo, sentinels = _setup_vault_epics(tmp_path)
    sc_path = repo / ".cns-local" / "storage_scopes_default.json"
    sc_path.parent.mkdir(parents=True, exist_ok=True)
    sc_path.write_text("{invalid json", encoding="utf-8")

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
        for scopes in (
            ["public"],
            ["public", "repo_private", "local_private"],
            ["public", "mount:vault"],
        ):
            srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
            for tool in ("cns_autopilot_status", "cns_skills_status"):
                is_err, pay = _call_tool(srv, tool, {"exclude_private": False})
                assert not is_err, pay
                assert pay.get("fail_closed") is True
                blob = json.dumps(pay)
                for s in sentinels:
                    assert s not in blob, (scopes, tool, s)

            hdr = ",".join(scopes)
            st, _, body = _invoke_site(
                site_srv,
                "GET",
                "/api/autopilot/status",
                headers={"X-CNS-Scopes": hdr},
            )
            assert st == 200
            http_pay = json.loads(body.decode("utf-8"))
            assert http_pay.get("fail_closed") is True
            raw = body.decode("utf-8")
            for s in sentinels:
                assert s not in raw, (hdr, s)
    finally:
        site_srv.server_close()


def test_p1_r21_3_api_doc_no_existence_oracle_on_corrupt_sidecar_and_bad_mount(tmp_path: Path) -> None:
    """Live Repro B: GET /api/doc returns 403 for public,local_private under corrupt sidecar & invalid mount."""
    repo, _ = _setup_vault_epics(tmp_path)
    existing_abs = repo / "specs" / "EPIC_007_ABS" / "secret_note.md"
    existing_abs.write_text("# Top secret\n", encoding="utf-8")
    sc_dir = repo / "specs" / "EPIC_009_SC_DIR"
    sc_dir.mkdir(parents=True, exist_ok=True)
    existing_sc = sc_dir / "secret_note.md"
    existing_sc.write_text("# Sidecar secret\n", encoding="utf-8")

    sc_path = repo / ".cns-local" / "storage_scopes_default.json"
    sc_path.parent.mkdir(parents=True, exist_ok=True)
    paths = (
        "specs/EPIC_007_ABS/secret_note.md",
        "specs/EPIC_007_ABS/nonexistent_secret.md",
        "specs/EPIC_009_SC_DIR/secret_note.md",
        "specs/EPIC_009_SC_DIR/nonexistent_secret.md",
    )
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
        # 1. Corrupt sidecar -> 403 for ALL viewers on BOTH existing and missing files.
        sc_path.write_text("{corrupt", encoding="utf-8")
        for p in paths:
            for hdr in ("public", "public,local_private", "public,mount:vault"):
                st, _, _ = _invoke_site(
                    site_srv,
                    "GET",
                    f"/api/doc?path={p}",
                    headers={"X-CNS-Scopes": hdr},
                )
                assert st == 403, ("corrupt_sidecar", p, hdr, st)

        # 2. Healthy sidecar + invalid mount -> 403 for ALL viewers on BOTH existing and missing files.
        sc_path.write_text(json.dumps({"specs/EPIC_009_SC_DIR": "mount:vault"}), encoding="utf-8")
        _update_cfg(
            repo,
            lambda cfg: cfg.setdefault("storage", {}).setdefault("mounts", {}).update(
                {"bad": {"backend": "git_plain", "root": "specs/EPIC_001_PUB", "default_scope": "bad scope!!"}}
            ),
        )
        for p in paths:
            for hdr in ("public", "public,local_private", "public,mount:vault"):
                st, _, _ = _invoke_site(
                    site_srv,
                    "GET",
                    f"/api/doc?path={p}",
                    headers={"X-CNS-Scopes": hdr},
                )
                assert st == 403, ("bad_mount", p, hdr, st)
    finally:
        site_srv.server_close()


def test_p1_r21_3_symlinked_meta_dir_discovered_and_blocked_all_viewers(tmp_path: Path) -> None:
    """EPIC_011_SYM with dangling _cns symlink never leaks ledger or skills to public,repo_private,local_private."""
    repo = _make_r12_b_repo(tmp_path)
    sym_ep = repo / "specs" / "EPIC_011_SYM"
    sym_ep.mkdir(parents=True, exist_ok=True)
    (sym_ep / "_cns").symlink_to(tmp_path / "nonexistent_meta_target")
    (sym_ep / "README.md").write_text("# Sym epic\n", encoding="utf-8")

    # Also test a non-dangling symlinked _eos meta dir (points to a real dir).
    target_dir = tmp_path / "real_eos_meta"
    (target_dir / "work").mkdir(parents=True, exist_ok=True)
    (target_dir / "EPIC.md").write_text("---\nscope_id: mount:vault\n---\n# Real\n", encoding="utf-8")
    sym_ep2 = repo / "specs" / "EPIC_012_SYM"
    sym_ep2.mkdir(parents=True, exist_ok=True)
    (sym_ep2 / "_eos").symlink_to(target_dir)

    s_sym1 = _record_epic_sentinels(repo, "EPIC_011_SYM", "SYM111")
    s_sym2 = _record_epic_sentinels(repo, "EPIC_012_SYM", "SYM122")
    all_sentinels = s_sym1 + s_sym2

    assert cns_mcp._is_discoverable_epic_dir(sym_ep) is True
    assert cns_mcp._is_discoverable_epic_dir(sym_ep2) is True
    assert cns_site._is_discoverable_epic_dir(sym_ep) is True
    assert cns_site._is_discoverable_epic_dir(sym_ep2) is True

    _, mcp_sym_dirs = cns_mcp._discover_repo_epics_and_symlink_meta(repo)
    mcp_sym_names = {p.name for p in mcp_sym_dirs}
    assert "EPIC_011_SYM" in mcp_sym_names
    assert "EPIC_012_SYM" in mcp_sym_names
    assert cns_mcp._epic_scope_info(repo, sym_ep) == (True, "local_private")
    assert cns_mcp._epic_scope_info(repo, sym_ep2) == (True, "local_private")

    for scopes in (
        ["public"],
        ["public", "repo_private", "local_private"],
        ["public", "mount:vault"],
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
        for tool in ("cns_autopilot_status", "cns_skills_status"):
            is_err, pay = _call_tool(srv, tool, {"exclude_private": False})
            assert not is_err, pay
            blob = json.dumps(pay)
            for s in all_sentinels:
                assert s not in blob, (scopes, tool, s)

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
        for hdr in ("public", "public,repo_private,local_private", "public,mount:vault"):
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
                "specs/EPIC_011_SYM/README.md",
                "specs/EPIC_011_SYM/nonexistent_secret.md",
                "specs/EPIC_012_SYM/nonexistent_secret.md",
            ):
                st_doc, _, _ = _invoke_site(
                    site_srv,
                    "GET",
                    f"/api/doc?path={p}",
                    headers={"X-CNS-Scopes": hdr},
                )
                assert st_doc == 403, (hdr, p, st_doc)
    finally:
        site_srv.server_close()

    q_uids = ["EPIC_011_SYM/S1-SYM", "EPIC_012_SYM/S1-SYM", "EPIC_001_PUB/S1-PUB"]
    for scopes in (
        ["public"],
        ["public", "repo_private", "local_private"],
        ["public", "mount:vault"],
    ):
        assert cns_site._filter_quarantined_cards_for_viewer(
            repo, q_uids, viewer=_viewer(scopes), epic_mod=epic_mod
        ) == ["EPIC_001_PUB/S1-PUB"]
