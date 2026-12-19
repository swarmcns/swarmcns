"""Regression tests for Verifier Round-22 finding P1-R22-3.

Covers:
1. Status-log rows for symlinked-meta epics (``EPIC_011_SYM`` dangling ``_cns``,
   ``EPIC_012_SYM`` symlinked ``EPIC.md``) and ``mount:vault`` epics
   (``EPIC_007_ABS``) NEVER leak ``why_stopped`` / ``question_for_human`` /
   ``history`` to ``public``, ``public,repo_private``, or
   ``public,repo_private,local_private`` across:
   - ``cns_autopilot_kernel.load_autopilot_status_log``
   - ``cns_autopilot_kernel.build_autopilot_status_report``
   - ``cns_mcp`` ``cns_autopilot_report``
   - ``GET /api/autopilot/status``
   - ``GET /api/autopilot/report``
   while authorized ``public,mount:vault`` viewers still see ``EPIC_007_ABS``
   and benign ``EPIC_001_PUB`` rows stay visible.
2. All-viewer ``fail_closed`` on ``GET /api/autopilot/report`` (plus kernel
   helpers) under invalid ``storage.default_scope``, invalid
   ``storage.mounts.bad``, and corrupt sidecar JSON.
3. ``cns_reflex_status`` checks ``rx_fail_closed`` BEFORE resolving ``epic``
   (zero existence oracle comparing ``EPIC_007_ABS`` vs ``EPIC_999_NOPE``),
   and enforces viewer scope clearance inside ``_resolve_reflex_epic_scope``
   for ``EPIC_007_ABS``, ``EPIC_011_SYM``, and ``EPIC_012_SYM``.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_autopilot_kernel  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_site  # noqa: E402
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


def _append_status_log_rows(repo: Path, rows: list[dict[str, Any]]) -> Path:
    log_path = repo / ".cns-local" / "autopilot_status_log.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    return log_path


def _setup_r22_repo(tmp_path: Path) -> Path:
    repo = _make_r12_b_repo(tmp_path)

    # Absent-EPIC.md mount:vault epic
    abs_ep = repo / "specs" / "EPIC_007_ABS"
    (abs_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    _write_card(abs_ep, "S1-ABS", "AbsVaultCard", status="pending", body="ABS_VAULT_BODY")

    # Dangling _cns symlink epic
    sym11_ep = repo / "specs" / "EPIC_011_SYM"
    sym11_ep.mkdir(parents=True, exist_ok=True)
    (sym11_ep / "_cns").symlink_to(tmp_path / "nonexistent_meta_target_11")

    # Real _cns dir with symlinked EPIC.md
    sym12_ep = repo / "specs" / "EPIC_012_SYM"
    (sym12_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    outside_md = tmp_path / "outside_epic_12.md"
    outside_md.write_text("---\nid: EPIC_012_SYM\ntitle: Outside\n---\n", encoding="utf-8")
    (sym12_ep / "_cns" / "EPIC.md").symlink_to(outside_md)
    _write_card(sym12_ep, "S1-SYM12", "Sym12Card", status="pending", body="SYM12_BODY")

    _update_cfg(
        repo,
        lambda cfg: cfg.setdefault("storage", {}).setdefault("mounts", {}).update(
            {
                "vault_abs": {
                    "backend": "git_plain",
                    "root": "specs/EPIC_007_ABS",
                    "default_scope": "mount:vault",
                },
            }
        ),
    )
    return repo


def test_p1_r22_3_status_log_symlink_and_mount_secrets_never_leak_to_local_private(tmp_path: Path) -> None:
    """Status-log why_stopped/question_for_human for EPIC_011_SYM, EPIC_012_SYM, EPIC_007_ABS never leak to local_private."""
    repo = _setup_r22_repo(tmp_path)
    now = time.time()
    _append_status_log_rows(
        repo,
        [
            {
                "ts_epoch": now - 60,
                "ts_utc": "2026-12-19T17:00:00Z",
                "epic_id": "EPIC_001_PUB",
                "state": "idle",
                "escalation_tier": 0,
                "why_stopped": {"code": "pub_done", "summary": "PUB1_BENIGN_SUMMARY"},
                "question_for_human": "PUB1_BENIGN_QUESTION?",
                "what_succeeded": ["EPIC_001_PUB/S1-PUB"],
                "blockers": [],
            },
            {
                "ts_epoch": now - 30,
                "ts_utc": "2026-12-19T17:01:00Z",
                "epic_id": "EPIC_007_ABS",
                "state": "blocked",
                "escalation_tier": 2,
                "why_stopped": {"code": "abs7_stop", "summary": "ABS7_WHY_SECRET_666"},
                "question_for_human": "ABS7_QUESTION_SECRET_666?",
                "blockers": [{"card_uid": "EPIC_007_ABS/S1-ABS", "reason": "ABS7_BLK_SECRET_666"}],
            },
            {
                "ts_epoch": now - 20,
                "ts_utc": "2026-12-19T17:02:00Z",
                "epic_id": "EPIC_012_SYM",
                "state": "blocked",
                "escalation_tier": 2,
                "why_stopped": {"code": "sym12_stop", "summary": "SYM12_WHY_SECRET_888"},
                "question_for_human": "SYM12_QUESTION_SECRET_888?",
                "blockers": [{"card_uid": "EPIC_012_SYM/S1-SYM12", "reason": "SYM12_BLK_SECRET_888"}],
            },
            {
                "ts_epoch": now - 10,
                "ts_utc": "2026-12-19T17:03:00Z",
                "epic_id": "EPIC_011_SYM",
                "state": "blocked",
                "escalation_tier": 2,
                "why_stopped": {"code": "sym11_stop", "summary": "SYM11_WHY_SECRET_999"},
                "question_for_human": "SYM11_QUESTION_SECRET_999?",
                "blockers": [],
            },
        ],
    )

    all_secrets = (
        "ABS7_WHY_SECRET_666",
        "ABS7_QUESTION_SECRET_666?",
        "ABS7_BLK_SECRET_666",
        "SYM11_WHY_SECRET_999",
        "SYM11_QUESTION_SECRET_999?",
        "SYM12_WHY_SECRET_888",
        "SYM12_QUESTION_SECRET_888?",
        "SYM12_BLK_SECRET_888",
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
        for scopes in (
            ["public"],
            ["public", "repo_private"],
            ["public", "repo_private", "local_private"],
        ):
            v = _viewer(scopes)
            # 1. Kernel load_autopilot_status_log
            rows = cns_autopilot_kernel.load_autopilot_status_log(repo, exclude_private=False, viewer=v)
            assert [r.get("epic_id") for r in rows] == ["EPIC_001_PUB"], (scopes, rows)
            blob_log = json.dumps(rows)
            for s in all_secrets:
                assert s not in blob_log, (scopes, "load_log", s)

            # 2. Kernel build_autopilot_status_report
            k_rep = cns_autopilot_kernel.build_autopilot_status_report(
                repo, since="24h", history=10, exclude_private=False, viewer=v
            )
            assert [r.get("epic_id") for r in k_rep["history"]] == ["EPIC_001_PUB"], (scopes, k_rep["history"])
            assert "PUB1_BENIGN_SUMMARY" in json.dumps(k_rep.get("why_stopped"))
            assert "PUB1_BENIGN_QUESTION?" in str(k_rep.get("question_for_human"))
            blob_k = json.dumps(k_rep)
            for s in all_secrets:
                assert s not in blob_k, (scopes, "kernel_report", s)

            # 3. MCP cns_autopilot_report
            srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
            is_err, m_pay = _call_tool(srv, "cns_autopilot_report", {"exclude_private": False, "history": 10})
            assert not is_err, (scopes, m_pay)
            assert [r.get("epic_id") for r in m_pay["history"]] == ["EPIC_001_PUB"], (scopes, m_pay["history"])
            blob_m = json.dumps(m_pay)
            for s in all_secrets:
                assert s not in blob_m, (scopes, "mcp_report", s)

            # 4. HTTP GET /api/autopilot/status and GET /api/autopilot/report
            hdr = ",".join(scopes)
            for ep_url in ("/api/autopilot/status", "/api/autopilot/report?since=24h&history=10&include_markdown=1"):
                st, _, body = _invoke_site(site_srv, "GET", ep_url, headers={"X-CNS-Scopes": hdr})
                assert st == 200, (scopes, ep_url, st)
                raw = body.decode("utf-8")
                for s in all_secrets:
                    assert s not in raw, (scopes, ep_url, s)
                pay = json.loads(raw)
                hist = pay["reporting"]["history"] if ep_url.startswith("/api/autopilot/status") else pay["history"]
                assert [r.get("epic_id") for r in hist] == ["EPIC_001_PUB"], (scopes, ep_url, hist)

        # Authorized mount:vault viewer sees EPIC_007_ABS, still NOT EPIC_011_SYM or EPIC_012_SYM.
        v_vault = _viewer(["public", "mount:vault"])
        k_rep_v = cns_autopilot_kernel.build_autopilot_status_report(
            repo, since="24h", history=10, exclude_private=False, viewer=v_vault
        )
        assert [r.get("epic_id") for r in k_rep_v["history"]] == ["EPIC_007_ABS", "EPIC_001_PUB"]
        blob_v = json.dumps(k_rep_v)
        assert "ABS7_WHY_SECRET_666" in blob_v
        for sym_s in (
            "SYM11_WHY_SECRET_999",
            "SYM11_QUESTION_SECRET_999?",
            "SYM12_WHY_SECRET_888",
            "SYM12_QUESTION_SECRET_888?",
            "SYM12_BLK_SECRET_888",
        ):
            assert sym_s not in blob_v, sym_s
    finally:
        site_srv.server_close()


def test_p1_r22_3_mcp_autopilot_report_derives_top_fields_from_filtered_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defense in depth: _tool_autopilot_report never forwards stale why_stopped/question when top history row is dropped."""
    repo = _setup_r22_repo(tmp_path)

    def _fake_build_report(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "state": "blocked",
            "escalation_tier": 2,
            "summary_one_liner": "blocked",
            "why_stopped": {"code": "sym11_stop", "summary": "SYM11_WHY_SECRET_999"},
            "question_for_human": "SYM11_QUESTION_SECRET_999?",
            "blockers": [],
            "what_succeeded": [],
            "breakers": {"quarantined_cards": [], "consecutive_failures": 0},
            "history": [
                {
                    "epic_id": "EPIC_011_SYM",
                    "why_stopped": {"code": "sym11_stop", "summary": "SYM11_WHY_SECRET_999"},
                    "question_for_human": "SYM11_QUESTION_SECRET_999?",
                    "blockers": [],
                    "what_succeeded": [],
                },
                {
                    "epic_id": "EPIC_001_PUB",
                    "why_stopped": {"code": "pub_ok", "summary": "PUB1_SAFE_SUMMARY"},
                    "question_for_human": "PUB1_SAFE_QUESTION?",
                    "blockers": [],
                    "what_succeeded": [],
                },
            ],
            "status_markdown": "SYM11_WHY_SECRET_999\nPUB1_SAFE_SUMMARY",
        }

    monkeypatch.setattr(cns_autopilot_kernel, "build_autopilot_status_report", _fake_build_report)
    srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"])
    is_err, pay = _call_tool(srv, "cns_autopilot_report", {"exclude_private": False, "history": 10})
    assert not is_err, pay
    blob = json.dumps(pay)
    assert "SYM11_WHY_SECRET_999" not in blob
    assert "SYM11_QUESTION_SECRET_999?" not in blob
    assert [h.get("epic_id") for h in pay["history"]] == ["EPIC_001_PUB"]
    assert pay["why_stopped"]["summary"] == "PUB1_SAFE_SUMMARY"
    assert pay["question_for_human"] == "PUB1_SAFE_QUESTION?"


def test_p1_r22_3_api_autopilot_report_fails_closed_all_viewers(tmp_path: Path) -> None:
    """GET /api/autopilot/report fails closed across ALL viewers on bad mount/default_scope or corrupt sidecar."""
    repo = _setup_r22_repo(tmp_path)
    now = time.time()
    _append_status_log_rows(
        repo,
        [
            {
                "ts_epoch": now - 10,
                "ts_utc": "2026-12-19T17:03:00Z",
                "epic_id": "EPIC_007_ABS",
                "state": "blocked",
                "escalation_tier": 2,
                "why_stopped": {"code": "abs7_stop", "summary": "ABS7_WHY_SECRET_666"},
                "question_for_human": "ABS7_QUESTION_SECRET_666?",
                "blockers": [],
            }
        ],
    )
    all_scope_sets = (
        ["public"],
        ["public", "repo_private"],
        ["public", "repo_private", "local_private"],
        ["public", "mount:vault"],
    )
    sc_path = repo / ".cns-local" / "storage_scopes_default.json"
    sc_path.parent.mkdir(parents=True, exist_ok=True)

    for case_name, setup_fn, teardown_fn in (
        (
            "bad_default_scope",
            lambda: _update_cfg(repo, lambda cfg: cfg.setdefault("storage", {}).update({"default_scope": "bad scope!!"})),
            lambda: _update_cfg(repo, lambda cfg: cfg.setdefault("storage", {}).pop("default_scope", None)),
        ),
        (
            "bad_mount_entry",
            lambda: _update_cfg(
                repo,
                lambda cfg: cfg.setdefault("storage", {}).setdefault("mounts", {}).update(
                    {"bad": {"backend": "git_plain", "root": "specs/EPIC_001_PUB", "default_scope": "bad scope!!"}}
                ),
            ),
            lambda: _update_cfg(repo, lambda cfg: cfg.setdefault("storage", {}).get("mounts", {}).pop("bad", None)),
        ),
        (
            "corrupt_sidecar",
            lambda: sc_path.write_text("{corrupt json", encoding="utf-8"),
            lambda: sc_path.write_text("{}", encoding="utf-8"),
        ),
    ):
        setup_fn()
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
                hdr = ",".join(scopes)
                st, _, body = _invoke_site(
                    site_srv,
                    "GET",
                    "/api/autopilot/report?since=24h&history=10&include_markdown=1",
                    headers={"X-CNS-Scopes": hdr},
                )
                assert st == 200, (case_name, hdr, st)
                raw = body.decode("utf-8")
                pay = json.loads(raw)
                assert pay.get("ok") is False, (case_name, hdr, pay)
                assert pay.get("fail_closed") is True, (case_name, hdr, pay)
                assert pay.get("scope_warnings"), (case_name, hdr, pay)
                assert pay.get("history") == [], (case_name, hdr, pay)
                assert pay.get("latest") is None, (case_name, hdr, pay)
                assert pay.get("question_for_human") is None, (case_name, hdr, pay)
                assert "ABS7_WHY_SECRET_666" not in raw, (case_name, hdr)
                assert "ABS7_QUESTION_SECRET_666?" not in raw, (case_name, hdr)

                # Also verify direct kernel report fails closed
                k_rep = cns_autopilot_kernel.build_autopilot_status_report(
                    repo, since="24h", history=10, exclude_private=False, viewer=_viewer(scopes)
                )
                assert k_rep.get("fail_closed") is True, (case_name, scopes, k_rep)
                assert k_rep.get("history") == []
                assert "ABS7_WHY_SECRET_666" not in json.dumps(k_rep)
                assert "ABS7_QUESTION_SECRET_666?" not in json.dumps(k_rep)
        finally:
            site_srv.server_close()
            teardown_fn()


def test_p1_r22_3_reflex_status_no_existence_oracle_and_enforces_epic_scope(tmp_path: Path) -> None:
    """cns_reflex_status checks fail_closed before resolving epic and enforces viewer scope on healthy config."""
    repo = _setup_r22_repo(tmp_path)
    srv_lp = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"])
    srv_vault = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])

    # 1. Under invalid mount config: EPIC_007_ABS vs EPIC_999_NOPE return IDENTICAL fail_closed response.
    _update_cfg(
        repo,
        lambda cfg: cfg.setdefault("storage", {}).setdefault("mounts", {}).update(
            {"bad": {"backend": "git_plain", "root": "specs/EPIC_001_PUB", "default_scope": "bad scope!!"}}
        ),
    )
    err_abs, pay_abs = _call_tool(srv_lp, "cns_reflex_status", {"epic": "EPIC_007_ABS", "exclude_private": False})
    err_nope, pay_nope = _call_tool(srv_lp, "cns_reflex_status", {"epic": "EPIC_999_NOPE", "exclude_private": False})
    assert not err_abs and not err_nope, (pay_abs, pay_nope)
    assert pay_abs.get("fail_closed") is True
    assert pay_abs == pay_nope

    # 2. Under healthy config: public,repo_private,local_private is refused on EPIC_007_ABS, EPIC_011_SYM, EPIC_012_SYM.
    _update_cfg(repo, lambda cfg: cfg.setdefault("storage", {}).get("mounts", {}).pop("bad", None))
    for blocked_ep in ("EPIC_007_ABS", "EPIC_011_SYM", "EPIC_012_SYM"):
        is_err, pay = _call_tool(srv_lp, "cns_reflex_status", {"epic": blocked_ep, "exclude_private": False})
        assert is_err, (blocked_ep, pay)
        assert "outside caller scope" in json.dumps(pay).lower() or "deny_private_epic" in json.dumps(pay).lower(), (
            blocked_ep,
            pay,
        )
        with pytest.raises(cns_privacy.PrivacyPolicyError):
            cns_mcp._resolve_reflex_epic_scope(
                srv_lp,
                blocked_ep,
                exclude_private=False,
                viewer=_viewer(["public", "repo_private", "local_private"]),
            )

    # Authorized caller CAN target EPIC_001_PUB (and vault viewer CAN target EPIC_007_ABS).
    err_pub, pay_pub = _call_tool(srv_lp, "cns_reflex_status", {"epic": "EPIC_001_PUB", "exclude_private": False})
    assert not err_pub, pay_pub
    err_v_abs, pay_v_abs = _call_tool(srv_vault, "cns_reflex_status", {"epic": "EPIC_007_ABS", "exclude_private": False})
    assert not err_v_abs, pay_v_abs
    # Vault viewer is still refused on symlinked EPIC_011_SYM / EPIC_012_SYM.
    for sym_ep in ("EPIC_011_SYM", "EPIC_012_SYM"):
        is_err, pay = _call_tool(srv_vault, "cns_reflex_status", {"epic": sym_ep, "exclude_private": False})
        assert is_err, (sym_ep, pay)
