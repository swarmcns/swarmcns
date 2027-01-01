"""Regression tests for SwarmCNS v2.10.1 board hardening (EPIC_066_HSC / BUG-01).

Covers:
1. Priority-preserving rollover in ``_save_messages_unlocked`` and ``_merge_messages``,
   plus archiving ephemeral overflow (never silent drops) and monotonic ``next_archive_seq``
   in ``archive/index.json`` (one-time legacy ``rglob`` seed fallback).
2. Card wake event overflow archiving in ``emit_card_event`` (public & scoped).
3. ``epic:<EPIC_ID>`` routing (no silent ``@all`` broadcasts) across
   ``_resolve_epic_recipients_unlocked``, ``read_messages``, ``read_messages_with_meta``,
   ``watch_board``, and ``_has_unread_escalations``.
4. ``O(M + S)`` cursor lookup in ``_unacked_priority_directives_unlocked``.
5. Stat-gated ``events.jsonl`` and ``presence.json`` in ``_watch_board_wake_on_message``.
6. Streaming ``record_filter`` pagination in ``read_archive`` (exact ``total``, ``offset``,
   ``limit``, ``has_more``, single-pass filter evaluation, UTF-8 chunk boundaries).
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_storage  # noqa: E402


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=path, check=True, capture_output=True)
    (path / ".gitignore").write_text(".cns-board/\n.cns-local/\n.eos-board/\n", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, capture_output=True)
    return path


def _read_all_archived_ids(repo: Path) -> set[str]:
    ids: set[str] = set()
    for arc in cns_board.list_archives(repo):
        data = cns_board.read_archive(repo, arc["id"], limit=1000, offset=0)
        for m in data["messages"]:
            ids.add(str(m["id"]))
    return ids


# ---------------------------------------------------------------------------
# 1. Priority-preserving rollover & monotonic next_archive_seq
# ---------------------------------------------------------------------------


def test_save_messages_preserves_unacked_pinned_and_archives_ephemeral(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "pinned_rollover")
    monkeypatch.setattr(cns_board, "MAX_BOARD_MESSAGES", 4)

    m_crit = cns_board.post_message(
        repo, from_agent="worker-a", to="@worker-b", kind="note", priority="critical", message="Critical alert"
    )
    m_dir = cns_board.post_message(
        repo, from_agent="owner", sender_type="human_owner", to="@all", kind="directive", message="Owner directive"
    )
    m_esc = cns_board.post_message(
        repo, from_agent="worker-a", to="@owner", kind="escalation", message="Need owner approval"
    )
    m_collab = cns_board.post_message(
        repo, from_agent="alice", sender_type="human_collaborator", to="@all", kind="request", message="Collab request"
    )
    m_human = cns_board.post_message(
        repo, from_agent="worker-a", to="@all", kind="note", needs_human=True, message="Needs human decision"
    )
    pinned_ids = {m_crit["id"], m_dir["id"], m_esc["id"], m_collab["id"], m_human["id"]}

    note_ids: list[str] = []
    for i in range(9):
        n = cns_board.post_message(
            repo, from_agent="worker-a", to="@all", kind="note", priority="normal", message=f"chatter-{i}"
        )
        note_ids.append(n["id"])

    active = cns_board.read_messages(repo, limit=100, fence=False)
    active_ids = {m["id"] for m in active}
    # All 5 unacked pinned messages survive alongside the 4 newest ephemeral notes.
    assert pinned_ids.issubset(active_ids)
    assert set(note_ids[-4:]).issubset(active_ids)
    assert len(active) == 9

    # The 5 oldest ephemeral notes were archived (not silently dropped).
    archived_ids = _read_all_archived_ids(repo)
    assert set(note_ids[:5]).issubset(archived_ids)
    assert not (pinned_ids & archived_ids)

    # Once worker-b acks m_crit, it leaves the pinned lane on the next rollover;
    # m_human stays pinned because no human:* cursor acked it.
    cns_board.ack_messages(repo, agent="worker-b", up_to_id=m_crit["id"])
    for i in range(9, 15):
        cns_board.post_message(
            repo, from_agent="worker-a", to="@all", kind="note", priority="normal", message=f"chatter-{i}"
        )
    active_after = cns_board.read_messages(repo, limit=100, fence=False)
    active_after_ids = {m["id"] for m in active_after}
    assert m_crit["id"] not in active_after_ids
    assert m_crit["id"] in _read_all_archived_ids(repo)
    assert m_human["id"] in active_after_ids


def test_merge_messages_preserves_pinned_and_archives_overflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "merge_rollover")
    monkeypatch.setattr(cns_board, "MAX_BOARD_MESSAGES", 5)
    monkeypatch.setattr(cns_board, "MAX_MESSAGES_PER_PEER", 3)

    now = datetime.now(timezone.utc)
    local = [
        {
            "id": "MSG-PIN-CRIT",
            "ts": cns_board._utc_iso(now - timedelta(minutes=30)),
            "from_agent": "coord-1",
            "to": "@worker-x",
            "kind": "note",
            "priority": "critical",
            "sender_type": "agent",
            "message": "Keep me pinned",
        },
        {
            "id": "MSG-PIN-ESC",
            "ts": cns_board._utc_iso(now - timedelta(minutes=25)),
            "from_agent": "worker-x",
            "to": "@owner",
            "kind": "escalation",
            "priority": "high",
            "sender_type": "agent",
            "message": "Escalate",
        },
    ]
    remote: list[dict[str, Any]] = []
    # Flood 5 notes from peer-a (exceeds MAX_MESSAGES_PER_PEER=3) and 5 from peer-b (total > MAX_BOARD_MESSAGES=5)
    for peer in ("peer-a", "peer-b"):
        for i in range(5):
            remote.append(
                {
                    "id": f"MSG-{peer}-{i}",
                    "ts": cns_board._utc_iso(now - timedelta(minutes=20) + timedelta(seconds=i * 10)),
                    "from_agent": peer,
                    "to": "@all",
                    "kind": "note",
                    "priority": "normal",
                    "sender_type": "agent",
                    "message": f"{peer} note {i}",
                }
            )

    merged = cns_board._merge_messages(local, remote, now=now, repo_root=repo)
    merged_ids = {m["id"] for m in merged}
    assert "MSG-PIN-CRIT" in merged_ids
    assert "MSG-PIN-ESC" in merged_ids
    # 5 newest ephemeral kept (3 from peer-b + 2 newest from peer-a) + 2 pinned = 7
    assert len(merged) == 7

    archived_ids = _read_all_archived_ids(repo)
    # Overflow from BOTH per-peer cap and MAX_BOARD_MESSAGES ring cap was archived, zero silent drops.
    expected_archived = {f"MSG-{peer}-{i}" for peer in ("peer-a", "peer-b") for i in range(5)} - merged_ids
    assert len(expected_archived) == 5
    assert expected_archived == archived_ids


def test_archive_index_persists_monotonic_next_seq_without_repeated_rglob(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "archive_seq")
    bdir = cns_board.board_dir(repo)
    legacy_bucket = bdir / "archive" / "EPIC_LEGACY"
    legacy_bucket.mkdir(parents=True, exist_ok=True)
    # Seed a legacy archive file with no index.json next_archive_seq.
    (legacy_bucket / "board-007.jsonl").write_text(
        json.dumps({"id": "MSG-OLD", "ts": "2026-01-01T00:00:00Z", "message": "legacy"}) + "\n",
        encoding="utf-8",
    )

    rglob_calls = 0
    orig_rglob = Path.rglob

    def _counting_rglob(self: Path, pattern: str):  # type: ignore[no-untyped-def]
        nonlocal rglob_calls
        if pattern == "board-*.jsonl":
            rglob_calls += 1
        return orig_rglob(self, pattern)

    monkeypatch.setattr(Path, "rglob", _counting_rglob)

    with cns_board.board_lock(repo) as locked_bdir:
        meta1 = cns_board._write_archive_chunk_unlocked(
            locked_bdir, [{"id": "MSG-1", "ts": "2026-01-02T00:00:00Z", "message": "one"}]
        )
        assert meta1["id"] == "board-008"
        assert rglob_calls <= 1  # At most one legacy seed scan (pruned os.scandir uses 0)
        rglob_after_seed = rglob_calls

        raw_idx = json.loads((locked_bdir / "archive" / "index.json").read_text(encoding="utf-8"))
        assert raw_idx["next_archive_seq"] == 9

        meta2 = cns_board._write_archive_chunk_unlocked(
            locked_bdir, [{"id": "MSG-2", "ts": "2026-01-03T00:00:00Z", "message": "two"}]
        )
        assert meta2["id"] == "board-009"
        assert rglob_calls == rglob_after_seed  # Zero extra rglob calls after next_archive_seq persisted!

        meta3 = cns_board._write_archive_chunk_unlocked(
            locked_bdir, [{"id": "MSG-3", "ts": "2026-01-04T00:00:00Z", "message": "three"}]
        )
        assert meta3["id"] == "board-010"
        assert rglob_calls == rglob_after_seed


# ---------------------------------------------------------------------------
# 2. Card wake event overflow archiving (public & scoped)
# ---------------------------------------------------------------------------


def test_emit_card_event_archives_overflow_public_and_scoped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "event_archive")
    monkeypatch.setattr(cns_board, "MAX_BOARD_EVENTS", 3)

    # Public events
    pub_ids: list[str] = []
    for i in range(6):
        ev = cns_board.emit_card_event(
            repo, event="card_freed", epic="EPIC_001_PUB", card_id=f"PUB-{i}", status="todo"
        )
        pub_ids.append(ev["id"])

    active_pub = cns_board.read_board_events(repo, limit=100)
    assert [e["id"] for e in active_pub] == pub_ids[-3:]

    ev_arc_files = sorted((cns_board.board_dir(repo) / "archive" / "events").glob("events-*.jsonl"))
    assert len(ev_arc_files) >= 1
    archived_pub_ids = [
        json.loads(line)["id"]
        for p in ev_arc_files
        for line in p.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert set(pub_ids[:3]).issubset(set(archived_pub_ids))

    # Scoped private events must archive ONLY inside the private scope, never in public archive/events/
    priv_ids: list[str] = []
    for i in range(5):
        ev = cns_board.emit_card_event(
            repo,
            event="card_unblocked",
            epic="EPIC_PRIV",
            card_id=f"PRIV-{i}",
            status="todo",
            private=True,
        )
        priv_ids.append(ev["id"])

    priv_viewer = cns_storage.ViewerContext.create(viewer_id="priv-cli", visible=frozenset({"local_private"}))
    active_priv = cns_board.read_board_events(repo, viewer=priv_viewer, limit=100)
    assert [e["id"] for e in active_priv] == priv_ids[-3:]

    # Public event archive must NOT contain any private event IDs.
    pub_arc_after = [
        json.loads(line)["id"]
        for p in (cns_board.board_dir(repo) / "archive" / "events").glob("events-*.jsonl")
        for line in p.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert not (set(priv_ids) & set(pub_arc_after))

    scope_hash = cns_board._scope_dir_hash("local_private")
    scoped_arc_path = cns_board.board_dir(repo) / "scopes" / scope_hash / "events-archive.jsonl"
    assert scoped_arc_path.is_file()
    scoped_arc_ids = {
        json.loads(line)["id"]
        for line in scoped_arc_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    assert set(priv_ids[:2]) == scoped_arc_ids


# ---------------------------------------------------------------------------
# 3. epic:<EPIC_ID> routing (no silent @all broadcasts)
# ---------------------------------------------------------------------------


def test_epic_channel_routing_targets_only_matching_epic_and_resolved_recipients(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "epic_routing")

    # Multi-coordinator scenario
    cns_board.record_presence(repo, agent="coord-a", role="coordinator", epic="EPIC_001_ALPHA")
    cns_board.record_presence(repo, agent="coord-b", role="coordinator", epic="specs/EPIC_001_ALPHA")
    cns_board.record_presence(repo, agent="worker-a", role="worker", epic="EPIC_001_ALPHA")
    cns_board.record_presence(repo, agent="other-epic", role="coordinator", epic="EPIC_002_BETA")

    msg = cns_board.post_message(
        repo,
        from_agent="owner",
        sender_type="human_owner",
        to_epic="EPIC_001_ALPHA",
        kind="directive",
        message="Alpha coordinators sync",
    )
    assert msg["to"] == "epic:EPIC_001_ALPHA"
    assert set(msg["resolved_recipients"]) == {"coord-a", "coord-b", "worker-a"}
    assert "other-epic" not in msg["resolved_recipients"]

    # Delivery check via read_messages & read_messages_with_meta
    assert [m["id"] for m in cns_board.read_messages(repo, for_agent="coord-a", unread_only=True)] == [msg["id"]]
    assert [m["id"] for m in cns_board.read_messages(repo, for_agent="worker-a", unread_only=True)] == [msg["id"]]
    assert cns_board.read_messages(repo, for_agent="other-epic", unread_only=True) == []
    assert cns_board.read_messages_with_meta(repo, for_agent="other-epic", unread_only=True)["total_matched"] == 0

    # New late-joining agent on EPIC_001_ALPHA receives offline-queued epic:EPIC_001_ALPHA message
    offline_msg = cns_board.post_message(
        repo,
        from_agent="owner",
        to_epic="EPIC_003_GAMMA",
        allow_offline=True,
        kind="directive",
        message="Queued for Gamma",
    )
    assert offline_msg["to"] == "epic:EPIC_003_GAMMA"
    assert offline_msg["resolved_recipients"] == []
    assert offline_msg["offline_fallback"] is True

    # Unrelated epic does NOT receive it
    assert cns_board.read_messages(repo, for_agent="other-epic", unread_only=True) == []

    # Agent joining EPIC_003_GAMMA DOES receive it
    cns_board.record_presence(repo, agent="gamma-dev", role="worker", epic="EPIC_003_GAMMA")
    assert [m["id"] for m in cns_board.read_messages(repo, for_agent="gamma-dev", unread_only=True)] == [
        offline_msg["id"]
    ]

    # watch_board wakes matching agent and does NOT wake unrelated epic agent
    rc_other, payload_other = cns_board.watch_board(
        repo,
        agent="other-epic",
        epic="EPIC_002_BETA",
        wake_on_message=True,
        timeout_seconds=0.12,
        poll_interval=0.04,
    )
    assert rc_other == 0
    assert payload_other["status"] == "TIMEOUT"

    rc_gamma, payload_gamma = cns_board.watch_board(
        repo,
        agent="gamma-dev",
        epic="EPIC_003_GAMMA",
        wake_on_message=True,
        timeout_seconds=0.5,
        poll_interval=0.04,
    )
    assert rc_gamma == cns_board.EXIT_NEW_BOARD_MESSAGE
    assert [m["id"] for m in payload_gamma["messages"]] == [offline_msg["id"]]


# ---------------------------------------------------------------------------
# 4. O(M + S) cursor lookup in _unacked_priority_directives_unlocked
# ---------------------------------------------------------------------------


def test_unacked_priority_directives_dict_lookup_exactness(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "unacked_priority")
    bdir = cns_board.board_dir(repo)
    bdir.mkdir(parents=True, exist_ok=True)

    base = datetime(2026, 6, 1, tzinfo=timezone.utc)
    msgs = []
    for i in range(40):
        is_prio = i in (5, 20, 35)
        msgs.append(
            {
                "id": f"MSG-{i:04d}",
                "ts": cns_board._utc_iso(base + timedelta(seconds=i)),
                "from_agent": "owner" if is_prio else "worker",
                "sender_type": "human_owner" if is_prio else "agent",
                "kind": "directive" if is_prio else "note",
                "priority": "high" if is_prio else "normal",
                "to": "@all",
                "message": f"m-{i}",
            }
        )
    cns_board._save_messages_unlocked(bdir, msgs)

    active = [
        {"agent": "a1", "uid": "", "user": ""},
        {"agent": "a2", "uid": "", "user": ""},
    ]

    # No cursors -> all 3 priority directives unacked
    res0 = cns_board._unacked_priority_directives_unlocked(repo, bdir, active)
    assert [m["id"] for m in res0] == ["MSG-0005", "MSG-0020", "MSG-0035"]

    # a1 read past 35, a2 only read through 10 -> 20 and 35 unacked
    cns_board._save_cursors_unlocked(
        bdir,
        {
            "a1": {"last_read_id": "MSG-0039", "last_read_ts": msgs[39]["ts"]},
            "a2": {"last_read_id": "MSG-0010", "last_read_ts": msgs[10]["ts"]},
        },
    )
    res1 = cns_board._unacked_priority_directives_unlocked(repo, bdir, active)
    assert [m["id"] for m in res1] == ["MSG-0020", "MSG-0035"]

    # Cursor referencing archived message ID falls back to timestamp safely
    cns_board._save_cursors_unlocked(
        bdir,
        {
            "a1": {"last_read_id": "MSG-ARCHIVED", "last_read_ts": msgs[25]["ts"]},
            "a2": {"last_read_id": "MSG-0039", "last_read_ts": msgs[39]["ts"]},
        },
    )
    res2 = cns_board._unacked_priority_directives_unlocked(repo, bdir, active)
    assert [m["id"] for m in res2] == ["MSG-0035"]

    # Both acked past 35 -> none unacked
    cns_board._save_cursors_unlocked(
        bdir,
        {
            "a1": {"last_read_id": "MSG-0039", "last_read_ts": msgs[39]["ts"]},
            "a2": {"last_read_id": "MSG-0035", "last_read_ts": msgs[35]["ts"]},
        },
    )
    assert cns_board._unacked_priority_directives_unlocked(repo, bdir, active) == []


# ---------------------------------------------------------------------------
# 5. Stat-gated events.jsonl and presence.json in _watch_board_wake_on_message
# ---------------------------------------------------------------------------


def test_watch_board_stat_gates_events_and_presence_including_scoped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "stat_gate")
    cns_board.emit_card_event(repo, event="card_freed", epic="EPIC_001_SG", card_id="S1-01", status="todo")
    cns_board.record_presence(repo, agent="holder", epic="EPIC_001_SG", card="S1-01")

    ev_reads = 0
    pres_reads = 0
    orig_read_events = cns_board.read_board_events
    orig_load_pres = cns_board._load_presence_unlocked

    def _count_events(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        nonlocal ev_reads
        ev_reads += 1
        return orig_read_events(*args, **kwargs)

    def _count_pres(*args: Any, **kwargs: Any) -> dict[str, dict[str, Any]]:
        nonlocal pres_reads
        pres_reads += 1
        return orig_load_pres(*args, **kwargs)

    monkeypatch.setattr(cns_board, "read_board_events", _count_events)
    monkeypatch.setattr(cns_board, "_load_presence_unlocked", _count_pres)

    # Public watcher over ~5 poll ticks with unchanged files: exactly 1 initial load each.
    rc, payload = cns_board.watch_board(
        repo,
        agent="waiter",
        epic="EPIC_001_SG",
        wake_on_release=True,
        card_id="S1-02",
        timeout_seconds=0.22,
        poll_interval=0.04,
        ignore_git_op=True,
    )
    assert rc == 0
    assert payload["status"] == "TIMEOUT"
    assert ev_reads == 1
    assert pres_reads == 1

    # Scoped (non-public) viewer with registry=None also stat-gates quiet ticks!
    cns_board.emit_card_event(
        repo, event="card_freed", epic="EPIC_PRIV", card_id="P-01", status="todo", private=True
    )
    priv_viewer = cns_storage.ViewerContext.create(viewer_id="priv-watch", visible=frozenset({"local_private"}))
    ev_reads = 0
    pres_reads = 0
    rc_priv, _ = cns_board.watch_board(
        repo,
        agent="priv-waiter",
        epic="EPIC_PRIV",
        wake_on_release=True,
        card_id="P-02",
        timeout_seconds=0.22,
        poll_interval=0.04,
        ignore_git_op=True,
        viewer=priv_viewer,
    )
    assert rc_priv == 0
    assert ev_reads == 1
    assert pres_reads == 1

    # Async scoped event still wakes the watcher promptly!
    def _emit_later() -> None:
        time.sleep(0.08)
        cns_board.emit_card_event(
            repo, event="card_unblocked", epic="EPIC_PRIV", card_id="P-02", status="todo", private=True
        )

    t = threading.Thread(target=_emit_later, daemon=True)
    t.start()
    rc_wake, wake_payload = cns_board.watch_board(
        repo,
        agent="priv-waiter",
        epic="EPIC_PRIV",
        wake_on_release=True,
        card_id="P-02",
        timeout_seconds=2.0,
        poll_interval=0.04,
        ignore_git_op=True,
        viewer=priv_viewer,
    )
    t.join(timeout=2)
    assert rc_wake == cns_board.EXIT_CARD_RELEASED
    assert wake_payload["card_id"] == "P-02"


# ---------------------------------------------------------------------------
# 6. read_archive(..., record_filter=...) streaming pagination
# ---------------------------------------------------------------------------


def test_read_archive_record_filter_exact_pagination_single_pass_and_utf8(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "archive_filter")
    records = [
        {
            "id": f"MSG-{i:03d}",
            "ts": f"2026-06-01T00:00:{i:02d}Z",
            "from_agent": "priv" if i % 2 == 0 else "pub",
            "message": f"entry {i} — café résumé naïve 日本語",
        }
        for i in range(15)
    ]
    with cns_board.board_lock(repo) as bdir:
        meta = cns_board._write_archive_chunk_unlocked(bdir, records, epic="EPIC_FILT")
    arc_id = meta["id"]

    # Inject a corrupt line and blank line into the archive file to verify graceful skipping.
    arc_path = cns_board._resolve_archive_file_unlocked(cns_board.board_dir(repo), arc_id)
    with arc_path.open("a", encoding="utf-8") as fh:
        fh.write("\n{bad-json\n")

    seen_ids: list[str] = []

    def _keep_pub(obj: dict[str, Any]) -> bool:
        seen_ids.append(str(obj["id"]))
        return obj.get("from_agent") == "pub"

    # Expected matching IDs: MSG-001, 003, 005, 007, 009, 011, 013 (7 total)
    page1 = cns_board.read_archive(repo, arc_id, limit=3, offset=0, record_filter=_keep_pub)
    assert page1["total"] == 7
    assert page1["offset"] == 0
    assert page1["limit"] == 3
    assert page1["has_more"] is True
    assert [m["id"] for m in page1["messages"]] == ["MSG-009", "MSG-011", "MSG-013"]
    assert len(seen_ids) == 15  # Called strictly once per valid record

    # Page 2
    page2 = cns_board.read_archive(repo, arc_id, limit=3, offset=3, record_filter=_keep_pub)
    assert page2["total"] == 7
    assert page2["has_more"] is True
    assert [m["id"] for m in page2["messages"]] == ["MSG-003", "MSG-005", "MSG-007"]

    # Page 3 (final partial page)
    page3 = cns_board.read_archive(repo, arc_id, limit=3, offset=6, record_filter=_keep_pub)
    assert page3["total"] == 7
    assert page3["has_more"] is False
    assert [m["id"] for m in page3["messages"]] == ["MSG-001"]

    # Beyond end
    page_empty = cns_board.read_archive(repo, arc_id, limit=3, offset=10, record_filter=_keep_pub)
    assert page_empty["total"] == 7
    assert page_empty["has_more"] is False
    assert page_empty["messages"] == []

    # Small chunk_size exercises multi-byte UTF-8 boundary splitting directly.
    utf8_page, utf8_total = cns_board._read_archive_page_reverse(
        arc_path,
        limit=2,
        offset=0,
        record_filter=lambda o: o.get("from_agent") == "pub",
        chunk_size=17,
    )
    assert utf8_total == 7
    assert [m["id"] for m in utf8_page] == ["MSG-011", "MSG-013"]
    assert all("café résumé naïve 日本語" in m["message"] for m in utf8_page)


# ---------------------------------------------------------------------------
# Wave 1 Adversarial Polish Round regressions (#11 / #12)
# ---------------------------------------------------------------------------


def _write_multi_user_config(repo: Path, *, messaging_policy: str = "leader_only") -> None:
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "\n".join(
            [
                "repo_id: test_repo",
                "team:",
                "  mode: multi_user",
                "  leader: lead",
                f"  messaging_policy: {messaging_policy}",
                "  members:",
                "    - uid: u_lead_01",
                "      handle: lead",
                "      role: leader",
                "      aliases: [boss]",
                "    - uid: u_alice_02",
                "      handle: alice",
                "      role: member",
                "    - uid: u_obs_03",
                "      handle: obs",
                "      role: observer",
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_merge_messages_authz_before_watermark_and_exempts_unacked_critical(tmp_path: Path) -> None:
    """Fix #1 (#12-1): revoke/policy run before watermark; unacked critical skips archive watermark."""
    repo = _init_git_repo(tmp_path / "merge_wm_authz")
    _write_multi_user_config(repo, messaging_policy="leader_only")
    with cns_board.board_lock(repo) as bdir:
        cns_board._save_archive_index_unlocked(
            bdir,
            [],
            archive_watermark_ts="2026-12-26T12:05:00Z",
            next_archive_seq=2,
        )
        ctrl = cns_board._load_control_unlocked(bdir, allow_repair=True)
        ctrl["revoked_members"] = ["u_rev_04"]
        cns_board._save_control_unlocked(bdir, ctrl)

    quarantined: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    remote = [
        # Backdated unacked critical escalation from leader (approved under leader_only) -> must stay active!
        {
            "id": "MSG-CRIT-OLD",
            "ts": "2026-12-26T12:04:00Z",
            "from_agent": "lead",
            "from_user": "lead",
            "from_uid": "u_lead_01",
            "to": "@alice",
            "kind": "escalation",
            "priority": "critical",
            "needs_human": True,
            "message": "Unacked critical before watermark",
        },
        # Backdated ephemeral note from leader (approved under leader_only) -> archived as older_than_watermark.
        {
            "id": "MSG-NOTE-OLD",
            "ts": "2026-12-26T12:04:10Z",
            "from_agent": "lead",
            "from_user": "lead",
            "from_uid": "u_lead_01",
            "to": "@alice",
            "kind": "note",
            "priority": "normal",
            "message": "Old note before watermark",
        },
        # Backdated direct member message under leader_only -> pending_moderation, NOT archived.
        {
            "id": "MSG-MOD-OLD",
            "ts": "2026-12-26T12:04:05Z",
            "from_agent": "alice",
            "from_user": "alice",
            "from_uid": "u_alice_02",
            "to": "@lead",
            "kind": "note",
            "priority": "normal",
            "message": "Member direct note needing moderation",
        },
        # Backdated revoked sender -> must be quarantined, NOT archived.
        {
            "id": "MSG-REV-OLD",
            "ts": "2026-12-26T12:03:00Z",
            "from_agent": "mallory",
            "from_user": "mallory",
            "from_uid": "u_rev_04",
            "to": "@lead",
            "kind": "note",
            "message": "Revoked injection attempt",
        },
        # Backdated observer under leader_only -> must be denied/quarantined, NOT archived.
        {
            "id": "MSG-OBS-OLD",
            "ts": "2026-12-26T12:03:30Z",
            "from_agent": "obs",
            "from_user": "obs",
            "from_uid": "u_obs_03",
            "to": "@lead",
            "kind": "note",
            "message": "Observer injection attempt",
        },
        # Backdated member epic broadcast under leader_only -> denied/quarantined, NOT archived.
        {
            "id": "MSG-EPIC-OLD",
            "ts": "2026-12-26T12:03:45Z",
            "from_agent": "alice",
            "from_user": "alice",
            "from_uid": "u_alice_02",
            "to": "epic:EPIC_066_HSC",
            "kind": "note",
            "message": "Backdated epic fanout",
        },
    ]

    merged = cns_board._merge_messages(
        [],
        remote,
        now=datetime(2026, 12, 26, 12, 10, 0, tzinfo=timezone.utc),
        repo_root=repo,
        quarantined_out=quarantined,
        pending_moderation_out=pending,
    )
    merged_ids = {m["id"] for m in merged}
    archived_ids = _read_all_archived_ids(repo)
    quarantined_ids = {q["record"]["id"] for q in quarantined}
    pending_ids = {p["id"] for p in pending}

    assert "MSG-CRIT-OLD" in merged_ids
    assert "MSG-CRIT-OLD" not in archived_ids
    assert "MSG-NOTE-OLD" not in merged_ids
    assert "MSG-NOTE-OLD" in archived_ids
    assert "MSG-MOD-OLD" in pending_ids
    assert "MSG-MOD-OLD" not in archived_ids
    assert "MSG-REV-OLD" in quarantined_ids
    assert "MSG-REV-OLD" not in archived_ids
    assert "MSG-OBS-OLD" in quarantined_ids
    assert "MSG-OBS-OLD" not in archived_ids
    assert "MSG-EPIC-OLD" in quarantined_ids
    assert "MSG-EPIC-OLD" not in archived_ids


def test_epic_target_treated_as_broadcast_for_policy_local_and_remote(tmp_path: Path) -> None:
    """Fix #2 (#11-2 & #12-3): epic:<ID> is broadcast for messaging policy locally & remotely."""
    repo = _init_git_repo(tmp_path / "epic_bcast_policy")
    _write_multi_user_config(repo, messaging_policy="leader_only")
    assert cns_board._is_broadcast_target("epic:EPIC_066_HSC") is False
    assert cns_board._is_broadcast_policy_target("epic:EPIC_066_HSC") is True

    # Local post_message with --to-epic --allow-offline -> denied for member under leader_only
    # (same as @all broadcast), approved for leader.
    with pytest.raises(cns_board.BoardPolicyError):
        cns_board.post_message(
            repo,
            from_agent="alice",
            user="alice",
            uid="u_alice_02",
            to_epic="EPIC_066_HSC",
            allow_offline=True,
            kind="note",
            message="Member epic fanout",
        )

    res_lead = cns_board.post_message(
        repo,
        from_agent="lead",
        user="lead",
        uid="u_lead_01",
        to_epic="EPIC_066_HSC",
        allow_offline=True,
        kind="note",
        message="Leader epic fanout",
    )
    assert res_lead["approval_state"] == "approved"

    # Observer denied locally for epic:<ID>
    with pytest.raises(cns_board.BoardPolicyError):
        cns_board.post_message(
            repo,
            from_agent="obs",
            user="obs",
            uid="u_obs_03",
            to_epic="EPIC_066_HSC",
            allow_offline=True,
            kind="note",
            message="Observer epic fanout",
        )

    # Remote _merge_messages treats epic:<ID> as broadcast too (member & observer both denied).
    pending_out: list[dict[str, Any]] = []
    quarantined_out: list[dict[str, Any]] = []
    remote = [
        {
            "id": "MSG-REM-MEM-EPIC",
            "ts": "2026-12-26T12:00:00Z",
            "from_agent": "alice",
            "from_user": "alice",
            "from_uid": "u_alice_02",
            "to": "epic:EPIC_066_HSC",
            "kind": "note",
            "message": "Remote member epic",
        },
        {
            "id": "MSG-REM-OBS-EPIC",
            "ts": "2026-12-26T12:00:01Z",
            "from_agent": "obs",
            "from_user": "obs",
            "from_uid": "u_obs_03",
            "to": "epic:EPIC_066_HSC",
            "kind": "note",
            "message": "Remote observer epic",
        },
    ]
    merged = cns_board._merge_messages(
        [],
        remote,
        now=datetime(2026, 12, 26, 12, 5, 0, tzinfo=timezone.utc),
        repo_root=repo,
        pending_moderation_out=pending_out,
        quarantined_out=quarantined_out,
    )
    assert merged == []
    assert pending_out == []
    assert {q["record"]["id"] for q in quarantined_out} == {"MSG-REM-MEM-EPIC", "MSG-REM-OBS-EPIC"}


def test_uid_cursors_and_leader_tokens_unpin_critical_and_needs_human(tmp_path: Path) -> None:
    """Fix #3 (#12-2) & Fix #5 (#12-4 board side): UID-keyed cursors & owner/leader unpin."""
    repo = _init_git_repo(tmp_path / "uid_unpin")
    _write_multi_user_config(repo, messaging_policy="all_authorized")
    cns_board.record_presence(repo, agent="alice", epic="EPIC_066_HSC")
    # Attach user/uid to presence record to mirror multi-user runtime.
    with cns_board.board_lock(repo) as bdir:
        pres = cns_board._load_presence_unlocked(bdir)
        for rec in pres.values():
            if rec.get("agent") == "alice":
                rec["user"] = "alice"
                rec["uid"] = "u_alice_02"
        cns_board._save_presence_unlocked(bdir, pres)

    m_direct = cns_board.post_message(
        repo,
        from_agent="lead",
        user="lead",
        uid="u_lead_01",
        to="@alice",
        kind="directive",
        priority="critical",
        message="Direct critical for alice",
    )
    m_bcast = cns_board.post_message(
        repo,
        from_agent="lead",
        user="lead",
        uid="u_lead_01",
        to="@all",
        kind="directive",
        priority="critical",
        message="Broadcast critical",
    )
    m_owner = cns_board.post_message(
        repo,
        from_agent="alice",
        user="alice",
        uid="u_alice_02",
        to="@owner",
        kind="escalation",
        priority="critical",
        needs_human=True,
        message="Owner escalation needs human",
    )

    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert {m["id"] for _i, m in pinned} == {m_direct["id"], m_bcast["id"], m_owner["id"]}

    # Alice acks via UID -> m_direct and m_bcast unpin; m_owner stays pinned.
    cns_board.ack_messages(repo, agent="alice", user="alice", uid="u_alice_02", up_to=m_bcast["id"])
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert {m["id"] for _i, m in pinned} == {m_owner["id"]}

    # Leader acks via UID -> m_owner (to=@owner + needs_human) unpins.
    cns_board.ack_messages(repo, agent="lead", user="lead", uid="u_lead_01", up_to=m_owner["id"])
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert pinned == []

    # Standalone needs_human item is unpinned by plain `owner` cursor too.
    m_nh2 = cns_board.post_message(
        repo,
        from_agent="alice",
        user="alice",
        uid="u_alice_02",
        to="@all",
        kind="note",
        needs_human=True,
        message="Needs human 2",
    )
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert m_nh2["id"] in {m["id"] for _i, m in pinned}
    cns_board.ack_messages(repo, agent="owner", up_to=m_nh2["id"])
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert m_nh2["id"] not in {m["id"] for _i, m in pinned}


def test_offline_epic_directive_and_escalation_unpin_and_clear_once_epic_agents_ack(
    tmp_path: Path,
) -> None:
    """Fix #4 (#12-3 & #11-3): offline epic:<ID> unpins & clears escalation once epic agents ack."""
    repo = _init_git_repo(tmp_path / "offline_epic_unpin")
    m_dir = cns_board.post_message(
        repo,
        from_agent="coord",
        to_epic="EPIC_066_HSC",
        allow_offline=True,
        kind="directive",
        priority="critical",
        message="Offline critical directive",
    )
    m_esc = cns_board.post_message(
        repo,
        from_agent="coord",
        to_epic="EPIC_066_HSC",
        allow_offline=True,
        kind="escalation",
        message="Offline escalation",
    )
    assert m_dir["to"] == "epic:EPIC_066_HSC"
    assert m_dir["resolved_recipients"] == []

    # With 0 agents on the epic, both stay pinned and escalation stays unread.
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert {m["id"] for _i, m in pinned} == {m_dir["id"], m_esc["id"]}
        assert cns_board._has_unread_escalations(msgs, {}, presence={}) is True

    # Two agents join EPIC_066_HSC; neither has acked yet.
    cns_board.record_presence(repo, agent="worker-1", epic="specs/EPIC_066_HSC")
    cns_board.record_presence(repo, agent="worker-2", epic="EPIC_066_HSC")
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert {m["id"] for _i, m in pinned} == {m_dir["id"], m_esc["id"]}
        pres = cns_board._load_presence_unlocked(bdir)
        assert cns_board._has_unread_escalations(msgs, {}, presence=pres) is True

    # worker-1 acks: pin requires ALL active epic agents, escalation clears once read by an epic agent.
    cns_board.ack_messages(repo, agent="worker-1", up_to=m_esc["id"])
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert {m["id"] for _i, m in pinned} == {m_dir["id"], m_esc["id"]}
        cursors = cns_board._load_cursors_unlocked(bdir)
        pres = cns_board._load_presence_unlocked(bdir)
        assert cns_board._has_unread_escalations(msgs, cursors, presence=pres) is False

    # worker-2 acks: both unpin cleanly.
    cns_board.ack_messages(repo, agent="worker-2", up_to=m_esc["id"])
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert pinned == []


def test_watch_board_polls_scoped_events_when_storage_mounts_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix #6 (#12-7): watcher polls _load_visible_events() when storage.mounts is configured."""
    repo = _init_git_repo(tmp_path / "watch_mounted_scopes")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "\n".join(
            [
                "repo_id: mounted_test",
                "storage:",
                "  mounts:",
                "    - mount_id: ext_mount",
                "      backend: git_plain",
                "",
            ]
        ),
        encoding="utf-8",
    )
    poll_calls = 0
    released_event = {
        "id": "EV-MOUNT-1",
        "seq": 1,
        "event": "card_freed",
        "epic": "EPIC_066_HSC",
        "card_id": "BUG-01",
        "ts": "2026-12-26T12:00:00Z",
        "scope_id": "local_private",
    }

    def _fake_read_events(root: Any, *, viewer: Any = None, registry: Any = None, limit: int = 200):
        nonlocal poll_calls
        poll_calls += 1
        return [] if poll_calls == 1 else [released_event]

    monkeypatch.setattr(cns_board, "read_board_events", _fake_read_events)
    monkeypatch.setattr(cns_board, "_scoped_events_stat_sig", lambda _bdir: (_ for _ in ()).throw(AssertionError("should not use local stat sig")))

    code, payload = cns_board.watch_board(
        repo,
        agent="worker-1",
        wake_on_message=False,
        wake_on_release=True,
        epic="EPIC_066_HSC",
        card_id="BUG-01",
        timeout_seconds=1.5,
        poll_interval=0.05,
        ignore_git_op=True,
    )
    assert code == 14
    assert payload.get("event") in ("CARD_RELEASED", "CARD_FREED", "RELEASE_READY") or payload.get("events")
    assert poll_calls >= 2


def test_archive_events_chunk_uses_scope_public_and_raises_on_cas_exhaustion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix #7 (#12-8): public event archive uses SCOPE_PUBLIC and fails loudly on 8x CAS conflict."""
    repo = _init_git_repo(tmp_path / "events_archive_cas")
    recorded_scopes: list[str] = []
    orig_for_repo = cns_storage.StoreRegistry.for_repo

    class _RecordingProvider:
        def __init__(self, inner: Any, *, fail_cas: bool = False) -> None:
            self._inner = inner
            self._fail_cas = fail_cas

        def capabilities(self) -> Any:
            return self._inner.capabilities()

        def read(self, ref: Any, *, viewer: Any) -> Any:
            return self._inner.read(ref, viewer=viewer)

        def write_cas(self, ref: Any, data: Any, *, expected_version: Any, scope_id: str, mode: int | None = None) -> Any:
            recorded_scopes.append(scope_id)
            if self._fail_cas:
                raise cns_storage.VersionConflictError(f"conflict for {ref.uri}")
            return self._inner.write_cas(ref, data, expected_version=expected_version, scope_id=scope_id, mode=mode)

    class _RecordingRegistry:
        def __init__(self, inner: Any, *, fail_cas: bool = False) -> None:
            self._inner = inner
            self._fail_cas = fail_cas

        def get_provider(self, mount_id: str = cns_storage.DEFAULT_MOUNT) -> Any:
            return _RecordingProvider(self._inner.get_provider(mount_id), fail_cas=self._fail_cas)

    sample_events = [
        {"id": "EV-1", "seq": 1, "ts": "2026-12-26T12:00:00Z", "event": "card_freed", "epic": "EPIC_066_HSC", "card": "C1"}
    ]

    # 1. Verify SCOPE_PUBLIC on normal write.
    monkeypatch.setattr(
        cns_storage.StoreRegistry,
        "for_repo",
        classmethod(lambda cls, r: _RecordingRegistry(orig_for_repo(r), fail_cas=False)),
    )
    with cns_board.board_lock(repo) as bdir:
        cns_board._archive_events_chunk_unlocked(bdir, sample_events)
    assert recorded_scopes == [cns_storage.SCOPE_PUBLIC]

    # 2. Verify BoardPolicyError raised if all 8 CAS attempts fail.
    recorded_scopes.clear()
    monkeypatch.setattr(
        cns_storage.StoreRegistry,
        "for_repo",
        classmethod(lambda cls, r: _RecordingRegistry(orig_for_repo(r), fail_cas=True)),
    )
    sample_events_2 = [
        {"id": "EV-2", "seq": 2, "ts": "2026-12-26T12:01:00Z", "event": "card_freed", "epic": "EPIC_066_HSC", "card": "C2"}
    ]
    with cns_board.board_lock(repo) as bdir:
        with pytest.raises(cns_board.BoardPolicyError, match="CAS retries"):
            cns_board._archive_events_chunk_unlocked(bdir, sample_events_2)
    assert len(recorded_scopes) == 8


def test_merge_messages_never_resurrects_already_archived_pinned_critical(tmp_path: Path) -> None:
    """Already-archived critical messages must never resurrect from a stale peer, while brand-new concurrent criticals behind watermark still enter active lane."""
    repo = _init_git_repo(tmp_path / "no_resurrect_pinned")
    esc = cns_board.post_message(
        repo,
        from_agent="coord-1",
        to="@owner",
        kind="escalation",
        priority="critical",
        message="Archived critical",
    )
    cns_board.ack_messages(repo, agent="owner", up_to_id=esc["id"])
    arc = cns_board.archive_board(repo, reason="Clean slate", archived_by="owner")
    assert arc["ok"] is True
    watermark = cns_board.get_archive_watermark(repo)
    assert watermark

    # Stale peer re-pushes the already-archived escalation AND a brand-new unarchived critical at the same timestamp
    stale_archived = dict(esc)
    brand_new_crit = {
        "id": "MSG-20261226-000001-newcrt",
        "ts": watermark,
        "from_agent": "peer-2",
        "to": "@all",
        "kind": "escalation",
        "priority": "critical",
        "needs_human": True,
        "message": "Brand-new unarchived critical behind watermark",
    }
    merged = cns_board._merge_messages(
        [],
        [stale_archived, brand_new_crit],
        repo_root=repo,
        archive_watermark_ts=watermark,
    )
    merged_ids = [m["id"] for m in merged]
    assert esc["id"] not in merged_ids
    assert brand_new_crit["id"] in merged_ids
