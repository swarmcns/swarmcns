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
    """S1-01: sweep clears completed origin=auto sentinels while preserving active auto and manual explicit sentinels."""
    repo = _init_repo(tmp_path / "sentinel_sweep_repo")
    _make_epic(repo, "EPIC_001_DONE", status="complete", cards=[("S1-01", "done")])
    _make_epic(repo, "EPIC_002_ACT", status="active", cards=[("S1-01", "todo")])

    # 1. Completed auto sentinel -> should be swept
    cns_sentinel.set_sentinel(
        repo,
        "epic_001_done",
        status="READY",
        completed_epics=["EPIC_001_DONE"],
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
    # 3. Manual explicit sentinel (even pointing at a completed epic) -> must be kept!
    cns_sentinel.set_sentinel(
        repo,
        "overnight_chain_gate",
        status="READY",
        completed_epics=["EPIC_001_DONE"],
        origin=cns_sentinel.ORIGIN_EXPLICIT,
    )

    # Dry-run previews without deleting
    dry = cns_sentinel.sweep_completed_auto_sentinels(repo, dry_run=True)
    assert dry["ok"] is True
    assert dry["cleared_count"] == 1
    assert dry["cleared"][0]["slug"] == "epic_001_done"
    assert dry["kept_count"] == 2
    assert len(cns_sentinel.list_sentinels(repo)) == 3

    # CLI `cns sentinel sweep --json` applies cleanly
    capsys.readouterr()
    rc = epic.main(["sentinel", "sweep", "--repo", str(repo), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["cleared_count"] == 1
    assert out["cleared"][0]["slug"] == "epic_001_done"
    remaining_slugs = {s["slug"] for s in cns_sentinel.list_sentinels(repo)}
    assert remaining_slugs == {"epic_002_act", "overnight_chain_gate"}

    # GC --shipped --apply also sweeps completed auto-sentinels automatically
    cns_sentinel.set_sentinel(
        repo,
        "epic_001_done",
        status="READY",
        completed_epics=["EPIC_001_DONE"],
        origin=cns_sentinel.ORIGIN_AUTO,
    )
    gc_res = cns_gc.run_shipped_gc(repo, apply=True, epic_mod=epic)
    assert any(s["slug"] == "epic_001_done" for s in gc_res.get("swept_sentinels") or [])
    assert "epic_001_done" not in {s["slug"] for s in cns_sentinel.list_sentinels(repo)}


def test_v272_kanban_reorder_rejects_closed_epic_and_terminal_card(tmp_path: Path) -> None:
    """S1-06: reorder_cards rejects complete/archived epics (409 epic_closed) and done cards (409 card_terminal_status)."""
    repo = _init_repo(tmp_path / "kanban_guard_repo")
    _make_epic(repo, "EPIC_001_CLOSED", status="complete", cards=[("S1-01", "deferred"), ("S1-02", "todo")])
    _make_epic(repo, "EPIC_002_OPEN", status="active", cards=[("S1-01", "done"), ("S1-02", "todo"), ("S1-03", "todo")])

    with pytest.raises(cns_control.ControlError) as exc_closed:
        cns_control.reorder_cards(
            repo,
            "EPIC_001_CLOSED",
            ["S1-02", "S1-01"],
            dragged_card_id="S1-02",
            epic_mod=epic,
        )
    assert exc_closed.value.status == 409
    assert exc_closed.value.code == "epic_closed"

    with pytest.raises(cns_control.ControlError) as exc_done:
        cns_control.reorder_cards(
            repo,
            "EPIC_002_OPEN",
            ["S1-01", "S1-02", "S1-03"],
            dragged_card_id="S1-01",
            epic_mod=epic,
        )
    assert exc_done.value.status == 409
    assert exc_done.value.code == "card_terminal_status"

    # Valid unclaimed cards in active epic still reorder cleanly
    ok_res = cns_control.reorder_cards(
        repo,
        "EPIC_002_OPEN",
        ["S1-03", "S1-02"],
        dragged_card_id="S1-03",
        epic_mod=epic,
    )
    assert ok_res["ok"] is True
    assert set(ok_res["updated_ids"]) == {"S1-02", "S1-03"}


def test_v272_next_batch_summary_includes_all_five_buckets_and_items(tmp_path: Path) -> None:
    """S1-07: _build_next_batch_summary includes draft_blocked count and compact items across all 5 buckets."""
    repo = _init_repo(tmp_path / "nb_repo")
    _make_epic(repo, "EPIC_001_NB", status="active", cards=[("S1-01", "todo"), ("S1-02", "blocked")])

    summary = cns_site._build_next_batch_summary(repo, epic_mod=epic)
    assert summary["total_actionable"] >= 2
    assert "draft_blocked" in summary
    assert "items" in summary
    items = summary["items"]
    assert set(items.keys()) == {"intake", "followons", "closeouts", "draft_blocked", "ready"}
    assert any(it["id"] == "S1-02" for it in items["draft_blocked"])


def test_v272_dashboard_assets_contain_all_new_ux_controls_and_14_locale_keys() -> None:
    """S1-01..S1-07: verify Dashboard HTML/JS/CSS and all 14 locale JSONs ship every new UX control."""
    assets = REPO_ROOT / "framework" / "site_assets"
    html = (assets / "index.html").read_text(encoding="utf-8")
    js = (assets / "app.js").read_text(encoding="utf-8")

    # S1-01 & S1-02: Clear Completed button + busy state
    assert "sweepCompletedSentinelsBtn" in js
    assert 'action: "sweep_completed"' in js
    assert "is-busy" in js

    # S1-03: FinOps inline pricing help modal + valid handbook anchor
    assert 'id="pricingHelpDialog"' in html
    assert "step-3-configure-local-pricing-overrides-optional" in html
    assert "data-open-pricing-help" in js

    # S1-04 & S1-05: Recall renamed to Memory + explicit Open Card/Spec/Decision buttons
    assert 'data-i18n="recall.guide_link"' in html
    assert 't("recall.open_card")' in js
    assert 't("recall.open_spec")' in js
    assert 't("recall.open_decision")' in js

    # S1-06: Kanban finished-epic / done-card guards + confirmation modal
    assert 'id="reprioritizeConfirmDialog"' in html
    assert "cns_skip_reprioritize_confirm" in js
    assert "drag_epic_closed" in js
    assert "drag_card_done" in js

    # S1-07: Interactive Next Batch strip with draft_blocked & Inspect Queue
    assert "data-nb-toggle" in js
    assert "overviewNextBatchDetails" in js
    assert "next_batch.count_draft_blocked" in js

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
    """S1-01/S1-02/S1-06: live HTTP endpoints for instant POST /api/sentinels sweep & 409 Kanban reorder guards."""
    import urllib.error
    import urllib.request

    repo = _init_repo(tmp_path / "live_http_v272")
    _make_epic(repo, "EPIC_001_DON", status="complete", cards=[("S1-01", "done"), ("S1-02", "todo")])
    _make_epic(repo, "EPIC_002_ACT", status="active", cards=[("S1-01", "done"), ("S1-02", "todo"), ("S1-03", "todo")])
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

    srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=True, epic_mod=epic)
    import threading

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
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read().decode("utf-8"))

        # 1. sweep_completed clears completed auto sentinel, keeps manual explicit sentinel, and skips snapshot rebuild
        st, body = _post("/api/sentinels", {"action": "sweep_completed"})
        assert st == 200
        assert body["ok"] is True
        assert body["result"]["cleared_count"] == 1
        assert "snapshot" not in body
        assert [s["slug"] for s in body["sentinels"]] == ["manual_chain"]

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
