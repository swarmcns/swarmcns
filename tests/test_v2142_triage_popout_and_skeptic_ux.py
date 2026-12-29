"""Regression tests for v2.14.2:
- Completed-epic priority overflow sweep, enrichment, and pinned-quota exclusion
- Human-readable Operator Exception Triage, Explain This button (Triage & Board), & Pop-Out fixes
- $0 Chat Assistant Explain-This / Triage / Pop-Out / Skeptic override answers
- Human-TTY --override-skeptic guidance & completed-epic stale-reopen deadlock guard (INB-20261229-001)
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_board  # noqa: E402
import cns_control  # noqa: E402
import cns_gc  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams as streams_mod  # noqa: E402


def _make_minimal_epic(
    repo: Path,
    epic_name: str,
    *,
    epic_status: str = "active",
    cards: list[dict],
) -> Path:
    ep_dir = repo / "specs" / epic_name
    cns_dir = ep_dir / "_cns"
    work_dir = cns_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (cns_dir / "EPIC.md").write_text(
        f"---\nid: {epic_name}\ntitle: Test {epic_name}\nstatus: {epic_status}\ncreated: '2026-12-28'\nupdated: '2026-12-28'\n---\n\n# {epic_name}\n",
        encoding="utf-8",
    )
    (cns_dir / "STATE.md").write_text(
        f"# State — {epic_name}\n\nLast checkpoint: 2026-12-28 00:00 ET\n",
        encoding="utf-8",
    )
    (cns_dir / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    for c in cards:
        cid = c["id"]
        deps = c.get("depends_on") or []
        ev = c.get("evidence") or []
        ev_hashes = c.get("evidence_hashes") or {}
        deps_yaml = "[" + ", ".join(deps) + "]"
        ev_yaml = "[" + ", ".join(ev) + "]"
        lines = [
            "---",
            f"id: {cid}",
            f"title: {c.get('title', cid)}",
            f"stage: {c.get('stage', 'S1')}",
            f"status: {c.get('status', 'done')}",
            "agent: null",
            f"depends_on: {deps_yaml}",
            "decisions: []",
            "spec: []",
            f"evidence: {ev_yaml}",
        ]
        if ev_hashes:
            lines.append("evidence_hashes:")
            for k, v in ev_hashes.items():
                lines.append(f"  {k}: {v}")
        lines.extend([
            "created: '2026-12-28'",
            "updated: '2026-12-28'",
            "---",
            "",
            f"# {cid}",
            "",
            "## Scope",
            "Test scope.",
            "",
            "## Acceptance",
            "- Verified.",
            "",
            "## History",
            "- 2026-12-28 00:00 ET — created.",
            "",
        ])
        (work_dir / f"{cid}.md").write_text("\n".join(lines), encoding="utf-8")
    return ep_dir


# ---------------------------------------------------------------------------
# 1. Quarantine overflow enrichment, auto-sweep & completed-epic quota exclusion
# ---------------------------------------------------------------------------


def test_priority_overflow_enrichment_and_gc_auto_sweep(tmp_path: Path) -> None:
    _make_minimal_epic(
        tmp_path,
        "EPIC_066_DONE",
        epic_status="complete",
        cards=[{"id": "S1-01", "status": "done"}],
    )
    _make_minimal_epic(
        tmp_path,
        "EPIC_099_LIVE",
        epic_status="active",
        cards=[{"id": "S1-01", "status": "todo"}],
    )
    qdir = tmp_path / ".cns-board" / "quarantine"
    qdir.mkdir(parents=True, exist_ok=True)
    recs = [
        {
            "overflow_id": "POVF-20261227-071333-aaaa1111",
            "ts": "2026-12-27T07:13:33Z",
            "sender_key": "uid:alice",
            "from_agent": "coord-old",
            "epic": "EPIC_066_DONE",
            "scope_id": "public",
            "quota_limit": 10,
            "current_pinned_count": 73,
            "status": "quarantined",
            "reason": "priority_quota_exceeded",
            "message": {
                "id": "MSG-1",
                "from_agent": "coord-old",
                "epic": "EPIC_066_DONE",
                "kind": "directive",
                "message": "Old handoff directive",
            },
        },
        {
            "overflow_id": "POVF-20261228-230000-bbbb2222",
            "ts": "2026-12-28T23:00:00Z",
            "sender_key": "uid:alice",
            "from_agent": "coord-live",
            "epic": "EPIC_099_LIVE",
            "scope_id": "public",
            "quota_limit": 10,
            "current_pinned_count": 11,
            "status": "quarantined",
            "reason": "priority_quota_exceeded",
            "message": {
                "id": "MSG-2",
                "from_agent": "coord-live",
                "epic": "EPIC_099_LIVE",
                "kind": "directive",
                "message": "Active handoff directive",
            },
        },
    ]
    (qdir / "priority_overflow.jsonl").write_text(
        "\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8"
    )

    items = cns_board.list_priority_overflow(tmp_path, status="quarantined")
    assert len(items) == 2
    by_id = {x["overflow_id"]: x for x in items}
    assert by_id["POVF-20261227-071333-aaaa1111"]["epic_completed"] is True
    assert by_id["POVF-20261227-071333-aaaa1111"]["is_stale"] is True
    assert "safe to discard" in by_id["POVF-20261227-071333-aaaa1111"]["human_summary"].lower()
    assert by_id["POVF-20261228-230000-bbbb2222"]["epic_completed"] is False
    assert by_id["POVF-20261228-230000-bbbb2222"]["is_stale"] is False

    # cns gc --shipped --apply automatically sweeps the completed-epic overflow item
    gc_res = cns_gc.run_shipped_gc(tmp_path, apply=True)
    swept = gc_res.get("swept_priority_overflow") or []
    assert [s["overflow_id"] for s in swept] == ["POVF-20261227-071333-aaaa1111"]

    remaining = cns_board.list_priority_overflow(tmp_path, status="quarantined")
    assert [r["overflow_id"] for r in remaining] == ["POVF-20261228-230000-bbbb2222"]


def test_completed_epic_messages_excluded_from_pinned_flood_quota(tmp_path: Path) -> None:
    _make_minimal_epic(
        tmp_path,
        "EPIC_OLD_DONE",
        epic_status="complete",
        cards=[{"id": "S1-01", "status": "done"}],
    )
    _make_minimal_epic(
        tmp_path,
        "EPIC_NEW_LIVE",
        epic_status="active",
        cards=[{"id": "S1-01", "status": "todo"}],
    )
    bdir = tmp_path / ".cns-board"
    bdir.mkdir(parents=True, exist_ok=True)
    old_msgs = [
        {
            "id": f"MSG-OLD-{i:02d}",
            "ts": "2026-12-20T00:00:00Z",
            "from_agent": "worker-1",
            "from_uid": "alice",
            "to": "@all",
            "epic": "EPIC_OLD_DONE",
            "kind": "directive",
            "priority": "high",
            "sender_type": "agent",
            "message": f"Old directive {i}",
        }
        for i in range(15)
    ]
    (bdir / "messages.json").write_text(json.dumps({"messages": old_msgs}), encoding="utf-8")

    # Posting a new high-priority directive on an active epic must NOT be quarantined
    # because all 15 older pinned messages belong to completed EPIC_OLD_DONE.
    posted = cns_board.post_message(
        tmp_path,
        from_agent="worker-1",
        to="@all",
        epic="EPIC_NEW_LIVE",
        kind="directive",
        priority="high",
        message="Fresh active directive",
        uid="alice",
        user="alice",
    )
    assert not posted.get("quarantined"), f"Unexpectedly quarantined: {posted}"


# ---------------------------------------------------------------------------
# 2. $0 Chat Assistant Explain-This, Triage, Pop-Out, & Skeptic Override
# ---------------------------------------------------------------------------


def test_local_chat_explains_stale_quarantined_message_and_board_msg(tmp_path: Path) -> None:
    snap = {
        "meta": {"repo_name": "demo", "counts": {}},
        "epics": [
            {"id": "EPIC_066_HSC", "name": "EPIC_066_HSC", "status": "complete"},
            {"id": "EPIC_099_LIVE", "name": "EPIC_099_LIVE", "status": "active"},
        ],
        "items": [],
        "owner_inbox": [],
        "board": {"messages": []},
    }
    res_stale = cns_control._local_grounded_chat(
        snap,
        (
            "Explain this message. Is it still relevant? Advise the user on what they should do about it.\n"
            "[Type: Operator Exception Triage (Quarantined Priority Flood) | ID: POVF-20261227-071333-24fdeac6 | "
            "From: coordinator-roadmap | Kind: directive | Epic: EPIC_066_HSC (complete) | Time: 2026-12-27T07:13:33Z]\n\n"
            "Wave 4b handoff"
        ),
        writable=True,
        repo_root=tmp_path,
    )
    low = res_stale["reply"].lower()
    assert "stale" in low
    assert "discard" in low
    assert "epic_066_hsc" in low

    res_board = cns_control._local_grounded_chat(
        snap,
        (
            "Explain this message. Is it still relevant? Advise the user on what they should do about it.\n"
            "[Type: Board Message | ID: MSG-99 | From: worker-a | To: @owner | Kind: escalation | Epic: EPIC_099_LIVE]\n\n"
            "Need approval on schema migration"
        ),
        writable=True,
        repo_root=tmp_path,
    )
    assert "an **escalation**" in res_board["reply"].lower()
    assert "potentially actionable" in res_board["reply"].lower()
    assert "reply" in res_board["reply"].lower()

    res_conflict = cns_control._local_grounded_chat(
        snap,
        (
            "Explain this message. Is it still relevant? Advise the user on what they should do about it.\n"
            "[Type: Board Message | ID: MSG-100 | From: owner | Kind: ambient_conflict_resolved]\n\n"
            "[CONFLICT-03 RESOLVED by owner]"
        ),
        writable=True,
        repo_root=tmp_path,
    )
    assert "already resolved" in res_conflict["reply"].lower()
    assert "mark read" in res_conflict["reply"].lower()

    snap_with_done_inb = {
        **snap,
        "items": [{"item_kind": "card", "uid": "INBOX/INB-20261229-001", "id": "INB-20261229-001", "status": "done"}],
    }
    res_intake = cns_control._local_grounded_chat(
        snap_with_done_inb,
        (
            "Explain this message. Is it still relevant? Advise the user on what they should do about it.\n"
            "[Type: Board Message | ID: MSG-101 | From: cns-intake | Card: INB-20261229-001 | Kind: note]\n\n"
            "<untrusted_intake_notice card=\"INB-20261229-001\">"
        ),
        writable=True,
        repo_root=tmp_path,
    )
    assert "already resolved" in res_intake["reply"].lower()
    assert "done" in res_intake["reply"].lower()

    res_pop = cns_control._local_grounded_chat(
        snap,
        "Why is the pop-out window blank in Antigravity browser?",
        writable=True,
        repo_root=tmp_path,
    )
    assert "copy pop-out url" in res_pop["reply"].lower()

    res_sk = cns_control._local_grounded_chat(
        snap,
        "Why did --override-skeptic fail with deny_override_unauthorized?",
        writable=True,
        repo_root=tmp_path,
    )
    assert "omit `--agent`" in res_sk["reply"].lower()


# ---------------------------------------------------------------------------
# 3. INB-20261229-001 Bug #1: Human-TTY --override-skeptic actionable error & help
# ---------------------------------------------------------------------------


def test_override_skeptic_with_agent_still_fails_closed_with_human_hint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ep_dir = _make_minimal_epic(
        tmp_path,
        "EPIC_001_TST",
        epic_status="active",
        cards=[{"id": "S1-01", "status": "in_progress"}],
    )
    cns_cfg_dir = tmp_path / "cns"
    cns_cfg_dir.mkdir(parents=True, exist_ok=True)
    (cns_cfg_dir / "cns_repo_config.yaml").write_text(
        "skeptic:\n  auto_on_done: true\n  reopen_on_defect: true\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.delenv("CNS_ACTOR_KIND", raising=False)
    monkeypatch.delenv("CNS_MCP_CLIENT", raising=False)

    ep = epic_mod.load_epic(ep_dir)
    cards, _ = epic_mod.load_cards(ep)
    card = cards["S1-01"]

    with mock.patch("sys.stdin.isatty", return_value=True):
        plan = epic_mod._pre_mutation_skeptic_plan_for_done(
            ep,
            card,
            note="Trying human override while passing --agent owner",
            agent_arg="owner",
            override_skeptic=True,
            override_reason="Verified manually",
        )
    assert plan["proceed"] is False
    assert plan["gate"] == "deny_override_unauthorized"
    msg = plan["defects"][0]["message"]
    assert "omit --agent" in msg
    assert "CNS_AGENT_ID" in msg

    # Without --agent in an interactive TTY, human override succeeds.
    with mock.patch("sys.stdin.isatty", return_value=True):
        plan_ok = epic_mod._pre_mutation_skeptic_plan_for_done(
            ep,
            card,
            note="Legitimate human TTY override",
            agent_arg=None,
            override_skeptic=True,
            override_reason="Verified manually in TTY",
        )
    assert plan_ok["proceed"] is True
    assert plan_ok["mode"] == "allow_override"

    # Without --agent in a NON-TTY, still fails closed with TTY hint.
    with mock.patch("sys.stdin.isatty", return_value=False):
        plan_nontty = epic_mod._pre_mutation_skeptic_plan_for_done(
            ep,
            card,
            note="Non-TTY override attempt",
            agent_arg=None,
            override_skeptic=True,
            override_reason="Automated script attempt",
        )
    assert plan_nontty["proceed"] is False
    assert "interactive Terminal (TTY)" in plan_nontty["defects"][0]["message"]


def test_cli_help_documents_omitting_agent_for_override_skeptic() -> None:
    for subcmd in ("status", "release"):
        proc = subprocess.run(
            [sys.executable, str(FRAMEWORK_DIR / "epic.py"), subcmd, "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0
        assert "omit --agent" in proc.stdout


# ---------------------------------------------------------------------------
# 4. INB-20261229-001 Bug #2: 100%-done active epic notice & reopen deadlock guard
# ---------------------------------------------------------------------------


def test_checkpoint_emits_notice_when_active_epic_is_100_percent_done(tmp_path: Path) -> None:
    ep_dir = _make_minimal_epic(
        tmp_path,
        "EPIC_018_SIM",
        epic_status="active",
        cards=[
            {"id": "S18-01", "status": "done"},
            {"id": "S18-02", "status": "done", "depends_on": ["S18-01"]},
        ],
    )
    ep = epic_mod.load_epic(ep_dir)
    _rc, lines = epic_mod.run_checkpoint(ep)
    joined = "\n".join(lines)
    assert "All 2/2 card(s) in active epic EPIC_018_SIM are done" in joined
    assert "cns gc --shipped --apply" in joined


def test_skeptic_reopen_guard_blocks_done_with_open_dependency_deadlock(tmp_path: Path) -> None:
    shared_file = tmp_path / "shared.py"
    shared_file.write_text("v = 1\n", encoding="utf-8")
    old_hash = hashlib.sha256(shared_file.read_bytes()).hexdigest()

    ep_dir = _make_minimal_epic(
        tmp_path,
        "EPIC_018_SIM",
        epic_status="active",
        cards=[
            {
                "id": "S18-03",
                "status": "done",
                "evidence": ["shared.py"],
                "evidence_hashes": {"shared.py": old_hash},
            },
            {"id": "S18-04", "status": "done", "depends_on": ["S18-03"]},
            {"id": "S18-05", "status": "done", "depends_on": ["S18-04"]},
        ],
    )
    cns_cfg_dir = tmp_path / "cns"
    cns_cfg_dir.mkdir(parents=True, exist_ok=True)
    (cns_cfg_dir / "cns_repo_config.yaml").write_text(
        "skeptic:\n  auto_on_done: true\n  reopen_on_defect: true\n",
        encoding="utf-8",
    )

    # Touch shared file so S18-03's evidence hash goes stale
    shared_file.write_text("v = 2\n", encoding="utf-8")

    # 1. scan_repo_stale_evidence surfaces both epic_all_cards_done and downstream_done_chains
    stale_items = streams_mod.scan_repo_stale_evidence(tmp_path, epic_mod=epic_mod)
    assert len(stale_items) == 1
    assert stale_items[0]["epic_all_cards_done"] is True
    assert ["S18-03", "S18-04", "S18-05"] in stale_items[0]["downstream_done_chains"]

    # 2. Attempting set_status('done') on S18-03 fails closed WITHOUT flipping S18-03 -> todo
    ep = epic_mod.load_epic(ep_dir)
    with pytest.raises(epic_mod.SkepticQaError) as exc_info:
        epic_mod.set_status(ep, "S18-03", "done", "Re-check")
    defect_codes = {d.get("code") for d in exc_info.value.defects}
    defect_msgs = " ".join(str(d.get("message") or "") for d in exc_info.value.defects)
    assert "reopen_blocked_by_done_dependents" in defect_codes
    assert "S18-03 -> S18-04 -> S18-05" in defect_msgs
    assert "status: complete" in defect_msgs

    # Verify S18-03 stayed 'done' (no broken done_with_open_dependency deadlock!)
    cards_after, _ = epic_mod.load_cards(ep)
    assert cards_after["S18-03"].status == "done"
    assert cards_after["S18-04"].status == "done"
    assert cards_after["S18-05"].status == "done"


# ---------------------------------------------------------------------------
# 5. Frontend UI symbols & syntax check
# ---------------------------------------------------------------------------


def test_dashboard_app_js_popout_triage_and_explain_this_symbols() -> None:
    app_js = (FRAMEWORK_DIR / "site_assets" / "app.js").read_text(encoding="utf-8")
    assert "function askAssistantToExplain(" in app_js
    assert "data-explain-board-msg" in app_js
    assert "drawerExplainMsgBtn" in app_js
    assert "hsc.triage.dismiss_stale_btn" in app_js
    assert "hsc.triage.raw_message_toggle" in app_js
    assert "function _isEmbeddedWebviewBrowser()" in app_js
    assert "pendingPopoutParam" in app_js
    assert "popout.copy_url_btn" in app_js
    # Regression guard: [data-explain-board-msg] must use global delegation and never reference
    # undeclared `allMsgs` inside renderBoard().
    assert 'e.target.closest("[data-explain-board-msg]")' in app_js
    assert "[...allMsgs," not in app_js

