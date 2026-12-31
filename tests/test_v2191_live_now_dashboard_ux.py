"""Regression tests for EPIC_078_P29/S1-07: Live-Now Dashboard UX, 5m/30m/1h/3h/24h
Recent Activity Window, Multi-Epic Live Focus, Two-Way Attention/Chat Parity, and
Shipped/Expired Follow-On Decision GC.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_attention  # noqa: E402
import cns_followon  # noqa: E402


def _node_bin() -> str:
    nb = shutil.which("node")
    if not nb:
        pytest.skip("node not available")
    return nb


def test_live_now_progress_map_windows_multi_epic_and_kanban_stream_sort() -> None:
    node = _node_bin()
    app_js = (FRAMEWORK / "site_assets" / "app.js").resolve()
    script = r"""
const assert = require("assert");
const app = require(process.argv[1]);

const nowMs = Date.parse("2026-12-31T14:30:00Z");

// 1. Multi-epic live work focuses "__recent__" so concurrent live epics are shown together
const multiEpics = [
  { id: "EPIC_010_DONE", epic_num: 10, status: "complete", updated_at: "2026-12-31T14:25:00Z" },
  { id: "EPIC_011_LIVE_A", epic_num: 11, status: "active", updated_at: "2026-12-31T14:28:00Z" },
  { id: "EPIC_012_LIVE_B", epic_num: 12, status: "active", updated_at: "2026-12-31T14:29:00Z" },
  { id: "EPIC_001_STALE_OPEN", epic_num: 1, status: "active", updated_at: "2026-12-10T10:00:00Z" },
];
const multiItems = [
  { uid: "EPIC_010_DONE/S1-01", id: "S1-01", epic_id: "EPIC_010_DONE", item_kind: "card", stage: "S1", status: "done", effective_status: "done", updated_at: "2026-12-31T14:25:00Z" },
  { uid: "EPIC_011_LIVE_A/S1-01", id: "S1-01", epic_id: "EPIC_011_LIVE_A", item_kind: "card", stage: "S1", status: "in_progress", effective_status: "claimed", claimed: true, claimed_by: "a1", updated_at: "2026-12-31T14:28:00Z" },
  { uid: "EPIC_012_LIVE_B/S1-01", id: "S1-01", epic_id: "EPIC_012_LIVE_B", item_kind: "card", stage: "S1", status: "in_progress", effective_status: "claimed", claimed: true, claimed_by: "a2", updated_at: "2026-12-31T14:29:00Z" },
  { uid: "EPIC_001_STALE_OPEN/S1-01", id: "S1-01", epic_id: "EPIC_001_STALE_OPEN", item_kind: "card", stage: "S1", status: "todo", effective_status: "ready", updated_at: "2026-12-10T10:00:00Z" },
];
const snap = { epics: multiEpics, items: multiItems, board: { presence: [] } };

const r30 = app.getRecentActivityEpicIds(multiItems, multiEpics, { windowMin: 30, snapshot: snap, nowMs });
assert.deepStrictEqual(r30.liveIds.sort(), ["EPIC_011_LIVE_A", "EPIC_012_LIVE_B"]);
assert.strictEqual(r30.recentOpenIds.includes("EPIC_001_STALE_OPEN"), false, "2-week-old open epic must NOT appear in 30m Recent Activity");
assert.strictEqual(
  app.pickDefaultProgressMapEpic(multiItems, multiEpics, { windowMin: 30, snapshot: snap, nowMs }),
  "__recent__",
  "2+ concurrently live epics must default to __recent__ multi-epic focus"
);

// 2. Time window selector (5m vs 60m) filters open-recent epics accurately
const winEpics = [
  { id: "EPIC_020_RECENT_45M", epic_num: 20, status: "active", updated_at: "2026-12-31T13:45:00Z" },
  { id: "EPIC_021_DONE_2M", epic_num: 21, status: "complete", updated_at: "2026-12-31T14:28:00Z" },
];
const winItems = [
  { uid: "EPIC_020_RECENT_45M/S1-01", id: "S1-01", epic_id: "EPIC_020_RECENT_45M", item_kind: "card", stage: "S1", status: "todo", effective_status: "ready", updated_at: "2026-12-31T13:45:00Z" },
  { uid: "EPIC_021_DONE_2M/S1-01", id: "S1-01", epic_id: "EPIC_021_DONE_2M", item_kind: "card", stage: "S1", status: "done", effective_status: "done", updated_at: "2026-12-31T14:28:00Z" },
];
const winSnap = { epics: winEpics, items: winItems, board: { presence: [] } };
const r5 = app.getRecentActivityEpicIds(winItems, winEpics, { windowMin: 5, snapshot: winSnap, nowMs });
assert.deepStrictEqual(r5.recentOpenIds, []);
const r60 = app.getRecentActivityEpicIds(winItems, winEpics, { windowMin: 60, snapshot: winSnap, nowMs });
assert.deepStrictEqual(r60.recentOpenIds, ["EPIC_020_RECENT_45M"]);
assert.strictEqual(
  app.pickDefaultProgressMapEpic(winItems, winEpics, { windowMin: 30, snapshot: winSnap, nowMs }),
  "EPIC_020_RECENT_45M",
  "Open epic must beat completed epic on initial load even when <=80 cards"
);

// 3. Kanban stream sort puts claimed -> ready -> blocked -> todo strictly ABOVE done/moved
const streamCards = [
  { id: "S1-01", epic_id: "E1", status: "done", effective_status: "done", priority: 1, completed_at: "2026-12-01T00:00:00Z" },
  { id: "S1-02", epic_id: "E2", status: "done", effective_status: "done", priority: 2, completed_at: "2026-12-31T10:00:00Z" },
  { id: "S1-03", epic_id: "E3", status: "todo", effective_status: "ready", priority: 10 },
  { id: "S1-04", epic_id: "E4", status: "in_progress", effective_status: "claimed", claimed: true, priority: 99 },
];
const sortedStream = app.sortKanbanStreamItems(streamCards).map((c) => c.id);
assert.deepStrictEqual(sortedStream, ["S1-04", "S1-03", "S1-02", "S1-01"]);

// 4. Stale passive auto-sentinel (>30m old, 0 claimed cards) folds into completed; explicit PENDING stays active
const part = app.partitionSentinels(
  [
    { slug: "EPIC_020_RECENT_45M", status: "PENDING", origin: "auto", updated_at_utc: "2026-12-31T13:00:00Z" },
    { slug: "EPIC_020_RECENT_45M", status: "PENDING", origin: "explicit", updated_at_utc: "2026-12-31T13:00:00Z" },
    { slug: "EPIC_011_LIVE_A", status: "PENDING", origin: "auto", updated_at_utc: "2026-12-31T13:00:00Z" },
  ],
  [...multiEpics, ...winEpics],
  [...multiItems, ...winItems],
  nowMs
);
assert.strictEqual(part.active.length, 2, "Explicit PENDING + live-epic auto PENDING stay active");
assert.strictEqual(part.completed.length, 1, "Idle >30m auto PENDING sentinel folds into completed drawer");

console.log("LIVE_NOW_UX_OK");
"""
    proc = subprocess.run([node, "-e", script, str(app_js)], capture_output=True, text=True, check=True)
    assert "LIVE_NOW_UX_OK" in proc.stdout


def test_attention_resolves_real_followon_and_flushes_shipped_and_expired(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)

    # Create a completed epic
    ep_dir = repo / "specs" / "EPIC_064_WTR" / "_cns"
    ep_dir.mkdir(parents=True)
    (ep_dir / "EPIC.md").write_text("---\nid: EPIC_064_WTR\ntitle: Done\nstatus: complete\n---\n", encoding="utf-8")

    # Add 3 open follow-on decisions:
    # (1) shipped epic ref -> should auto-flush
    # (2) old unlinked chat harvest (>48h) -> should auto-expire from attention & auto-flush
    # (3) fresh active decision -> should stay open and be resolvable via resolve_owner_attention_item
    f1 = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Stage EPIC_064_WTR for v2.9.0",
        created_by="session-old",
    )["followon"]
    f2 = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Old chat question without epic link",
        created_by="session-old",
    )["followon"]
    f3 = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Should we enable auto-adapt safe_local by default?",
        created_by="coordinator",
    )["followon"]

    # Backdate f2 by 72 hours in followons.json
    fo_path = repo / ".cns-board" / "followons.json"
    doc = json.loads(fo_path.read_text(encoding="utf-8"))
    for row in doc["items"]:
        if row["id"] == f2["id"]:
            row["created_at"] = "2026-12-20T00:00:00Z"
            row["updated_at"] = "2026-12-20T00:00:00Z"
            row["source_session"] = "sess-123"
            row["harvest_key"] = "deadbeef1234"
    fo_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

    # collect_owner_attention immediately hides expired unlinked chat harvest (f2)
    att = cns_attention.collect_owner_attention(repo)
    dec_ids = {i["id"] for i in att["categories"]["decisions"]}
    assert f2["id"] not in dec_ids
    assert f3["id"] in dec_ids

    # flush_shipped_followon_decisions closes both f1 (shipped epic/version) and f2 (expired >48h), keeping f3
    flushed = cns_attention.flush_shipped_followon_decisions(
        repo,
        dry_run=False,
        completed_epic_ids={"EPIC_064_WTR"},
        current_version="2.19.1",
    )
    flushed_ids = {r["id"] for r in flushed["flushed"]}
    assert f1["id"] in flushed_ids
    assert f2["id"] in flushed_ids
    assert f3["id"] not in flushed_ids

    # Resolving f3 via Owner Attention Hub actually resolves it in followons.json (Chat <-> Board parity!)
    res = cns_attention.resolve_owner_attention_item(
        repo,
        f3["id"],
        category="decisions",
        action="answer",
        note="Yes, default safe_local",
        actor="owner",
    )
    assert res["ok"] is True
    assert res["source"] == "followon_ledger"
    remaining = cns_followon.list_followons(repo, status="open", kind="decision")
    assert all(r["id"] != f3["id"] for r in remaining)
    att_after = cns_attention.collect_owner_attention(repo)
    assert att_after["counts"]["decisions"] == 0
