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


def test_attention_inline_reply_posts_to_board_for_direct_mentions_and_decisions(tmp_path: Path) -> None:
    import importlib.util
    import cns_board

    repo = tmp_path / "reply_repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)

    # 1. Create a direct mention needing human attention
    m = cns_board.post_message(
        repo,
        from_agent="worker-1",
        to="@owner",
        kind="question",
        needs_human=True,
        message="Should we ship v2.19.1 today?",
    )
    att1 = cns_attention.collect_owner_attention(repo)
    assert any(i["id"] == m["id"] for i in att1["categories"]["direct_mentions"])

    res_dm = cns_attention.resolve_owner_attention_item(
        repo,
        m["id"],
        category="direct_mentions",
        action="answer",
        note="Yes, ship v2.19.1 after verifier PASS.",
        actor="owner",
    )
    assert res_dm["ok"] is True
    assert res_dm["action"] == "answered"
    assert res_dm["source"] == "board_reply"

    msgs = cns_board.read_messages(repo)
    reply_msgs = [r for r in msgs if r.get("reply_to") == m["id"] and r.get("kind") == "answer"]
    assert len(reply_msgs) == 1
    assert "Yes, ship v2.19.1 after verifier PASS." in reply_msgs[0]["message"]
    assert reply_msgs[0].get("sender_type") == "human_owner"

    att2 = cns_attention.collect_owner_attention(repo)
    assert all(i["id"] != m["id"] for i in att2["categories"]["direct_mentions"])
    unread_after_reply = cns_board.read_messages(repo, for_agent="owner", unread_only=True)
    assert all(r.get("id") != m["id"] for r in unread_after_reply)

    # 1b. PRIV-06: exclude_private=True cannot resolve or leak a local_private decision,
    #     and authorized owner reply preserves scope_id="local_private" (zero scope widening).
    dl_dir = repo / ".cns-local"
    dl_dir.mkdir(exist_ok=True)
    (dl_dir / "decision_ledger.json").write_text(
        json.dumps(
            {
                "decisions": {
                    "D-20261231-99": {
                        "id": "D-20261231-99",
                        "status": "pending",
                        "title": "Confidential pricing decision",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    res_priv_denied = cns_attention.resolve_owner_attention_item(
        repo,
        "D-20261231-99",
        category="decisions",
        action="answer",
        note="Should never leak",
        actor="owner",
        exclude_private=True,
    )
    assert res_priv_denied["ok"] is False
    assert res_priv_denied["error"] == "item_not_found"

    res_priv_ok = cns_attention.resolve_owner_attention_item(
        repo,
        "D-20261231-99",
        category="decisions",
        action="answer",
        note="Private answer stays local_private",
        actor="owner",
    )
    assert res_priv_ok["ok"] is True
    priv_posts = [r for r in cns_board.read_messages(repo) if "[Owner Decision D-20261231-99]" in str(r.get("message") or "")]
    assert len(priv_posts) == 1
    assert priv_posts[0].get("scope_id") == "local_private"

    # Explicit scope_id="local_private" board records are stripped for public_only/exclude_private
    # even when the repo has ZERO private epic directories on disk!
    import cns_storage
    import streams

    pub_viewer = cns_storage.ViewerContext.public_only()
    filtered_pub = streams.filter_board_records_for_private(repo, cns_board.read_messages(repo), viewer=pub_viewer)
    assert all("[Owner Decision D-20261231-99]" not in str(r.get("message") or "") for r in filtered_pub)
    filtered_excl = streams.filter_board_records_for_private(repo, cns_board.read_messages(repo))
    assert all("[Owner Decision D-20261231-99]" not in str(r.get("message") or "") for r in filtered_excl)

    # Private direct_mention is hidden from exclude_private/public_only attention & cannot be answered
    pm = cns_board.post_message(
        repo,
        from_agent="worker-1",
        to="@owner",
        kind="question",
        needs_human=True,
        scope_id="local_private",
        message="Private confidential question",
    )
    att_pub_dm = cns_attention.collect_owner_attention(repo, exclude_private=True)
    assert all(i["id"] != pm["id"] for i in att_pub_dm["categories"]["direct_mentions"])
    att_pub_v = cns_attention.collect_owner_attention(repo, viewer=pub_viewer)
    assert all(i["id"] != pm["id"] for i in att_pub_v["categories"]["direct_mentions"])
    res_pm_denied = cns_attention.resolve_owner_attention_item(
        repo,
        pm["id"],
        category="direct_mentions",
        action="answer",
        note="Should never post",
        actor="owner",
        exclude_private=True,
    )
    assert res_pm_denied["ok"] is False
    assert res_pm_denied["error"] == "item_not_found"
    redacted_snap = streams.redact_board_snapshot_for_private(
        repo, cns_board.collect_board_snapshot(repo), viewer=pub_viewer
    )
    assert all(r.get("id") != pm["id"] for r in redacted_snap.get("messages") or [])
    assert all(r.get("id") != pm["id"] for r in redacted_snap.get("human_attention_items") or [])

    # 2. Create a non-FO-* open decision in DECISIONS.md
    ep_dir = repo / "specs" / "EPIC_001_TST" / "_cns"
    ep_dir.mkdir(parents=True)
    (ep_dir / "EPIC.md").write_text("---\nid: EPIC_001_TST\ntitle: Test\nstatus: active\n---\n", encoding="utf-8")
    (ep_dir / "DECISIONS.md").write_text(
        "# Decisions\n\n## D-20261231-01 — Default window\n- **Status:** Pending owner decision\n",
        encoding="utf-8",
    )
    att3 = cns_attention.collect_owner_attention(repo)
    assert any(i["id"] == "D-20261231-01" for i in att3["categories"]["decisions"])

    res_dec = cns_attention.resolve_owner_attention_item(
        repo,
        "D-20261231-01",
        category="decisions",
        action="answer",
        note="Use 30m default window.",
        actor="owner",
    )
    assert res_dec["ok"] is True
    assert res_dec["action"] == "answered"
    assert res_dec["source"] == "board_and_local_ack"

    msgs2 = cns_board.read_messages(repo)
    dec_posts = [r for r in msgs2 if "[Owner Decision D-20261231-01]" in str(r.get("message") or "")]
    assert len(dec_posts) == 1
    assert "Use 30m default window." in dec_posts[0]["message"]
    att4 = cns_attention.collect_owner_attention(repo)
    assert all(i["id"] != "D-20261231-01" for i in att4["categories"]["decisions"])

    # 3. PreInvocation hook skips expired unlinked chat decisions from BOTH open_count and active_decisions
    poll_path = ROOT / "plugins" / "antigravity-swarmcns" / "hooks" / "cns_board_poll.py"
    spec = importlib.util.spec_from_file_location("cns_board_poll_test", poll_path)
    assert spec and spec.loader
    poll_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(poll_mod)
    fo_path = repo / ".cns-board" / "followons.json"
    fo_path.write_text(
        json.dumps(
            {
                "items": [
                    {
                        "id": "FO-20261220-001",
                        "kind": "decision",
                        "status": "open",
                        "severity": "P1",
                        "title": "Expired unlinked chat decision",
                        "created_at": "2026-12-20T00:00:00Z",
                        "updated_at": "2026-12-20T00:00:00Z",
                        "source_session": "sess-old",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    assert poll_mod._inspect_followon_radar(repo) == ""

