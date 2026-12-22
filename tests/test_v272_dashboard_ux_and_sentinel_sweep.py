"""v2.7.2 regression tests: auto-sentinel sweep, instant sentinel controls, Kanban guardrails, Memory UX, FinOps help & Next Batch queue."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_control  # noqa: E402
import cns_gc  # noqa: E402
import cns_sentinel  # noqa: E402
import cns_site  # noqa: E402
import epic  # noqa: E402


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@example.com"], check=True)
    return path


def _make_epic(
    repo: Path,
    epic_id: str,
    *,
    status: str = "active",
    cards: list[tuple[str, str]] | None = None,
) -> Path:
    ep_dir = repo / "specs" / epic_id
    cns = ep_dir / "_cns"
    (cns / "work").mkdir(parents=True, exist_ok=True)
    (cns / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: {epic_id}\nstatus: {status}\nscope: test\n---\n# {epic_id}\n",
        encoding="utf-8",
    )
    (cns / "STATE.md").write_text("# State\n", encoding="utf-8")
    (cns / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    for cid, cst in (cards or [("S1-01", "todo")]):
        (cns / "work" / f"{cid}.md").write_text(
            f"---\nid: {cid}\ntitle: Card {cid}\nstatus: {cst}\n---\n# {cid}\n",
            encoding="utf-8",
        )
    return ep_dir


def test_v272_sweep_completed_auto_sentinels_preserves_explicit_and_active(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """S1-01: sweep clears completed origin=auto sentinels while preserving active, mixed, and explicit sentinels."""
    repo = _init_repo(tmp_path / "sentinel_sweep_repo")
    _make_epic(repo, "EPIC_001_DON", status="complete", cards=[("S1-01", "done")])
    _make_epic(repo, "EPIC_002_ACT", status="active", cards=[("S1-01", "todo")])
    _make_epic(repo, "EPIC_003_INV", status="investigation-record", cards=[("S1-01", "done")])

    # Archived epic under specs/archive/EPIC_004_ARC and custom specs_root epic
    arch_dir = repo / "specs" / "archive" / "EPIC_004_ARC"
    (arch_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (arch_dir / "_cns" / "EPIC.md").write_text("---\nid: EPIC_004_ARC\nstatus: active\n---\n", encoding="utf-8")

    (repo / "cns").mkdir(exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("specs_root: custom_specs\n", encoding="utf-8")
    cust_dir = repo / "custom_specs" / "EPIC_005_CST"
    (cust_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (cust_dir / "_cns" / "EPIC.md").write_text("---\nid: EPIC_005_CST\nstatus: complete\n---\n", encoding="utf-8")

    # 1. Completed auto sentinels (complete, investigation-record, archived dir, custom specs_root) -> swept
    for slug, ep_id in (
        ("epic_001_don", "EPIC_001_DON"),
        ("epic_003_inv", "EPIC_003_INV"),
        ("epic_004_arc", "EPIC_004_ARC"),
        ("epic_005_cst", "EPIC_005_CST"),
    ):
        cns_sentinel.set_sentinel(
            repo,
            slug,
            status="READY",
            completed_epics=[ep_id],
            origin=cns_sentinel.ORIGIN_AUTO,
        )
    # 2. Active auto sentinel -> must be kept
    cns_sentinel.set_sentinel(
        repo,
        "epic_002_act",
        status="PENDING",
        completed_epics=["EPIC_002_ACT"],
        origin=cns_sentinel.ORIGIN_AUTO,
    )
    # 3. Mixed multi-epic auto sentinel (one done, one still active) -> MUST be kept!
    cns_sentinel.set_sentinel(
        repo,
        "mixed_series",
        status="PENDING",
        completed_epics=["EPIC_001_DON", "EPIC_002_ACT"],
        origin=cns_sentinel.ORIGIN_AUTO,
    )
    # 4. Manual explicit sentinel (even pointing at a completed epic) -> must be kept!
    cns_sentinel.set_sentinel(
        repo,
        "overnight_chain_gate",
        status="READY",
        completed_epics=["EPIC_001_DON"],
        origin=cns_sentinel.ORIGIN_EXPLICIT,
    )

    # Dry-run previews without deleting
    dry = cns_sentinel.sweep_completed_auto_sentinels(repo, dry_run=True)
    assert dry["ok"] is True
    assert dry["cleared_count"] == 4
    assert {c["slug"] for c in dry["cleared"]} == {
        "epic_001_don",
        "epic_003_inv",
        "epic_004_arc",
        "epic_005_cst",
    }
    assert dry["kept_count"] == 3
    assert len(cns_sentinel.list_sentinels(repo)) == 7

    # CLI `cns sentinel sweep --json` applies cleanly
    capsys.readouterr()
    rc = epic.main(["sentinel", "sweep", "--repo", str(repo), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["cleared_count"] == 4
    remaining_slugs = {s["slug"] for s in cns_sentinel.list_sentinels(repo)}
    assert remaining_slugs == {"epic_002_act", "mixed_series", "overnight_chain_gate"}

    # GC --shipped --apply and cns housekeep --apply (even with 0 shipped drift!) sweep completed auto-sentinels
    cns_sentinel.set_sentinel(
        repo,
        "epic_001_don",
        status="READY",
        completed_epics=["EPIC_001_DON"],
        origin=cns_sentinel.ORIGIN_AUTO,
    )
    gc_res = cns_gc.run_shipped_gc(repo, apply=True, epic_mod=epic)
    assert any(s["slug"] == "epic_001_don" for s in gc_res.get("swept_sentinels") or [])
    assert "epic_001_don" not in {s["slug"] for s in cns_sentinel.list_sentinels(repo)}

    import cns_housekeep  # noqa: PLC0415

    cns_sentinel.set_sentinel(
        repo,
        "epic_001_don",
        status="READY",
        completed_epics=["EPIC_001_DON"],
        origin=cns_sentinel.ORIGIN_AUTO,
    )
    hk_dry = cns_housekeep.run_housekeep(repo, mode="auto_do", apply=False)
    assert any(a["kind"] == "sweep_completed_sentinels" and not a["applied"] for a in hk_dry.get("tier1_actions") or [])
    hk_apply = cns_housekeep.run_housekeep(repo, mode="auto_do", apply=True)
    assert any(a["kind"] == "sweep_completed_sentinels" and a["applied"] for a in hk_apply.get("tier1_actions") or [])
    assert "epic_001_don" not in {s["slug"] for s in cns_sentinel.list_sentinels(repo)}


def test_v272_kanban_reorder_rejects_closed_epic_and_terminal_card(tmp_path: Path) -> None:
    """S1-06: reorder_cards rejects closed/investigation-record epics and done/archived/trashed cards with 409."""
    repo = _init_repo(tmp_path / "kanban_guard_repo")
    _make_epic(repo, "EPIC_001_CLS", status="complete", cards=[("S1-01", "deferred"), ("S1-02", "todo")])
    _make_epic(repo, "EPIC_003_INV", status="investigation-record", cards=[("S1-01", "todo"), ("S1-02", "todo")])
    ep_open = _make_epic(repo, "EPIC_002_OPN", status="active", cards=[("S1-01", "done"), ("S1-02", "todo"), ("S1-03", "todo")])
    # Add an archived todo card to EPIC_002_OPN
    (ep_open / "_cns" / "work" / "S1-04.md").write_text(
        "---\nid: S1-04\ntitle: Archived Card\nstatus: todo\narchived: true\n---\n# S1-04\n",
        encoding="utf-8",
    )

    for closed_id in ("EPIC_001_CLS", "EPIC_003_INV"):
        with pytest.raises(cns_control.ControlError) as exc_closed:
            cns_control.reorder_cards(
                repo,
                closed_id,
                ["S1-02", "S1-01"],
                dragged_card_id="S1-02",
                epic_mod=epic,
            )
        assert exc_closed.value.status == 409
        assert exc_closed.value.code == "epic_closed"

    for term_cid in ("S1-01", "S1-04"):
        with pytest.raises(cns_control.ControlError) as exc_done:
            cns_control.reorder_cards(
                repo,
                "EPIC_002_OPN",
                [term_cid, "S1-02", "S1-03"],
                dragged_card_id=term_cid,
                epic_mod=epic,
            )
        assert exc_done.value.status == 409
        assert exc_done.value.code == "card_terminal_status"

    # Also rejects when dragged_card_id is omitted and all specified cards are terminal/archived
    with pytest.raises(cns_control.ControlError) as exc_all_term:
        cns_control.reorder_cards(
            repo,
            "EPIC_002_OPN",
            ["S1-01", "S1-04"],
            dragged_card_id=None,
            epic_mod=epic,
        )
    assert exc_all_term.value.status == 409
    assert exc_all_term.value.code == "card_terminal_status"

    # Valid unclaimed cards in active epic still reorder cleanly (and ignore archived S1-04)
    ok_res = cns_control.reorder_cards(
        repo,
        "EPIC_002_OPN",
        ["S1-03", "S1-02"],
        dragged_card_id="S1-03",
        epic_mod=epic,
    )
    assert ok_res["ok"] is True
    assert set(ok_res["updated_ids"]) == {"S1-02", "S1-03"}
    assert not ok_res.get("filtered_mode", False)


def test_v272_next_batch_summary_includes_all_five_buckets_and_items(tmp_path: Path) -> None:
    """S1-07: _build_next_batch_summary includes draft_blocked, closeout kind=epic, and planned_epics kind=card."""
    repo = _init_repo(tmp_path / "nb_repo")
    _make_epic(repo, "EPIC_001_NBB", status="active", cards=[("S1-01", "todo"), ("S1-02", "blocked")])
    _make_epic(repo, "EPIC_002_CLS", status="active", cards=[("S1-01", "done")])

    summary = cns_site._build_next_batch_summary(repo, epic_mod=epic)
    assert summary["total_actionable"] >= 2
    assert "draft_blocked" in summary
    assert "items" in summary
    items = summary["items"]
    assert set(items.keys()) == {"intake", "followons", "closeouts", "draft_blocked", "ready"}
    assert any(it["id"] == "S1-02" for it in items["draft_blocked"])
    if items["closeouts"]:
        assert all(it["kind"] == "epic" for it in items["closeouts"])
    if items["ready"]:
        assert all(it["kind"] == "card" for it in items["ready"])


def test_v272_dashboard_assets_contain_all_new_ux_controls_and_14_locale_keys() -> None:
    """S1-01..S1-07: verify Dashboard HTML/JS/CSS and all 14 locale JSONs ship every new UX control."""
    assets = REPO_ROOT / "framework" / "site_assets"
    html = (assets / "index.html").read_text(encoding="utf-8")
    js = (assets / "app.js").read_text(encoding="utf-8")

    # S1-01 & S1-02: Clear Completed button + busy state + scoped sentinel attrs
    assert "sweepCompletedSentinelsBtn" in js
    assert 'action: "sweep_completed"' in js
    assert "is-busy" in js
    assert "data-sentinel-scope" in js

    # S1-03: FinOps inline pricing help modal + valid handbook anchor
    assert 'id="pricingHelpDialog"' in html
    assert "step-3-configure-local-pricing-overrides-optional" in html
    assert "data-open-pricing-help" in js

    # S1-04 & S1-05: Recall renamed to Memory + explicit Open Card/Spec/Decision buttons + child spec jump
    assert 'data-i18n="recall.guide_link"' in html
    assert 't("recall.open_card")' in js
    assert 't("recall.open_spec")' in js
    assert 't("recall.open_decision")' in js
    assert "data-jump-spec-key" in js
    assert "toggleRecallDrawer(false)" in js

    # S1-06: Kanban finished-epic / done-card guards + confirmation modal
    assert 'id="reprioritizeConfirmDialog"' in html
    assert "cns_skip_reprioritize_confirm" in js
    assert "drag_epic_closed" in js
    assert "drag_card_done" in js
    assert "investigation-record" in js

    # S1-07: Interactive Next Batch strip with draft_blocked & Inspect Queue + chains jump
    assert "data-nb-toggle" in js
    assert "overviewNextBatchDetails" in js
    assert "next_batch.count_draft_blocked" in js
    assert "data-jump-chains-panel" in js

    # 14-locale parity check on all new v2.7.2 keys
    locales = json.loads((assets / "i18n" / "locales.json").read_text(encoding="utf-8"))
    en = json.loads((assets / "i18n" / "en.json").read_text(encoding="utf-8"))
    assert en["topbar.recall"] == "Memory"
    assert en["recall.title"] == "SwarmCNS Memory"
    required_new = [
        "board.clear_completed_sentinels",
        "board.clearing_sentinel",
        "finops.pricing_help_btn",
        "finops.pricing_handbook_link",
        "finops.pricing_help_title",
        "recall.guide_link",
        "recall.open_card",
        "recall.open_spec",
        "recall.open_decision",
        "kanban.drag_epic_closed",
        "kanban.drag_card_done",
        "kanban.reprioritize_confirm_title",
        "kanban.reprioritize_dont_warn",
        "next_batch.count_draft_blocked",
        "next_batch.inspect_queue",
        "next_batch.subtitle",
    ]
    for entry in locales:
        loc_data = json.loads((assets / "i18n" / f"{entry['code']}.json").read_text(encoding="utf-8"))
        for k in required_new:
            assert k in loc_data and loc_data[k].strip(), f"Missing {k} in {entry['code']}.json"


def test_v272_live_http_sentinels_instant_and_reorder_409(tmp_path: Path) -> None:
    """S1-01/S1-02/S1-06: live HTTP endpoints for instant POST /api/sentinels sweep, scoped privacy & 409 Kanban guards."""
    import urllib.error
    import urllib.request

    repo = _init_repo(tmp_path / "live_http_v272")
    _make_epic(repo, "EPIC_001_DON", status="complete", cards=[("S1-01", "done"), ("S1-02", "todo")])
    _make_epic(repo, "EPIC_002_ACT", status="active", cards=[("S1-01", "done"), ("S1-02", "todo"), ("S1-03", "todo")])
    # Private completed epic in .cns-local
    priv_ep = repo / ".cns-local" / "private" / "EPIC_099_PRV"
    (priv_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (priv_ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_099_PRV\ntitle: Private Secret Epic\nstatus: complete\nvisibility: private\n---\n",
        encoding="utf-8",
    )
    cns_sentinel.set_sentinel(
        repo,
        "epic_001_don",
        status="READY",
        completed_epics=["EPIC_001_DON"],
        origin=cns_sentinel.ORIGIN_AUTO,
    )
    cns_sentinel.set_sentinel(
        repo,
        "manual_chain",
        status="READY",
        completed_epics=["EPIC_001_DON"],
        origin=cns_sentinel.ORIGIN_EXPLICIT,
    )
    cns_sentinel.set_sentinel(
        repo,
        "epic_099_prv",
        status="READY",
        completed_epics=["EPIC_099_PRV"],
        origin=cns_sentinel.ORIGIN_AUTO,
        scope_id="local_private",
    )

    try:
        srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=True, epic_mod=epic)
    except PermissionError:
        pytest.skip("Loopback socket bind blocked in restricted sandbox")
    import threading

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        csrf = srv.cns_csrf_token

        def _post(path: str, payload: dict) -> tuple[int, dict]:
            req = urllib.request.Request(
                base + path,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-SwarmCNS-CSRF": csrf,
                },
                method="POST",
            )
            try:
                with opener.open(req, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read().decode("utf-8"))

        # 0. Restricted viewer (?exclude_private=1) cannot clear/set scoped local_private sentinel -> 403 scope_violation
        st_priv_deny, body_priv_deny = _post(
            "/api/sentinels?exclude_private=1",
            {"action": "clear", "slug": "epic_099_prv", "scope_id": "local_private"},
        )
        assert st_priv_deny == 403
        assert body_priv_deny["error"] == "scope_violation"

        # Restricted viewer sweep_completed sweeps ONLY public epic_001_don and NEVER touches/leaks epic_099_prv!
        st_pub_sw, body_pub_sw = _post("/api/sentinels?exclude_private=1", {"action": "sweep_completed"})
        assert st_pub_sw == 200
        assert body_pub_sw["ok"] is True
        assert body_pub_sw["result"]["cleared_count"] == 1
        assert [c["slug"] for c in body_pub_sw["result"]["cleared"]] == ["epic_001_don"]
        assert "epic_099_prv" not in json.dumps(body_pub_sw)
        assert "snapshot" not in body_pub_sw

        # 1. Full viewer can set & clear scoped local_private sentinel cleanly without leaking into public dir
        st_sc_set, body_sc_set = _post(
            "/api/sentinels",
            {"action": "set", "slug": "epic_099_prv", "status": "READY", "scope_id": "local_private"},
        )
        assert st_sc_set == 200
        assert not (repo / ".cns-board" / "sentinels" / "epic_099_prv.json").exists()
        st_sc_clr, body_sc_clr = _post(
            "/api/sentinels",
            {"action": "clear", "slug": "epic_099_prv", "scope_id": "local_private"},
        )
        assert st_sc_clr == 200
        assert body_sc_clr["result"]["cleared"] is True
        assert [s["slug"] for s in body_sc_clr["sentinels"]] == ["manual_chain"]

        # 2. clear removes manual sentinel instantly with no snapshot rebuild
        st2, body2 = _post("/api/sentinels", {"action": "clear", "slug": "manual_chain"})
        assert st2 == 200
        assert body2["ok"] is True
        assert "snapshot" not in body2
        assert body2["sentinels"] == []

        # 3. POST /api/card/reorder on complete epic returns 409 epic_closed
        st3, body3 = _post(
            "/api/card/reorder",
            {"epic_id": "EPIC_001_DON", "dragged_card_id": "S1-02", "ordered_card_ids": ["S1-02", "S1-01"]},
        )
        assert st3 == 409
        assert (body3.get("error") or body3.get("code")) == "epic_closed"

        # 4. POST /api/card/reorder on done card returns 409 card_terminal_status
        st4, body4 = _post(
            "/api/card/reorder",
            {"epic_id": "EPIC_002_ACT", "dragged_card_id": "S1-01", "ordered_card_ids": ["S1-01", "S1-02", "S1-03"]},
        )
        assert st4 == 409
        assert (body4.get("error") or body4.get("code")) == "card_terminal_status"
    finally:
        srv.shutdown()
        srv.server_close()
