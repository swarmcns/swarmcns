"""Tests for EPIC_066_HSC S1-01: Anti-flood critical quotas, quarantine triage,
bounded archive dedup index, soft pinned warning, and protected wakeup events.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "framework"))

import cns_board  # noqa: E402
import cns_storage  # noqa: E402


def _init_git_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test User"], check=True)
    return root


def _write_repo_cfg(repo: Path, yaml_text: str) -> None:
    cfg_dir = repo / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "cns_repo_config.yaml").write_text(yaml_text, encoding="utf-8")


def test_local_critical_quota_quarantines_excess_and_coalesces_alert(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "quota_local")
    _write_repo_cfg(
        repo,
        "board:\n"
        "  max_unacked_critical_per_agent: 2\n"
        "  pinned_warning_threshold: 3\n",
    )

    # First 2 criticals from worker-1 pin normally.
    for i in range(2):
        r = cns_board.post_message(
            repo,
            from_agent="worker-1",
            message=f"critical issue {i}",
            kind="escalation",
            priority="critical",
        )
        assert not r.get("quarantined")

    # Excess criticals spill to quarantine/priority_overflow.jsonl + 1 coalesced alert.
    q1 = cns_board.post_message(
        repo,
        from_agent="worker-1",
        message="critical flood 3",
        kind="escalation",
        priority="critical",
    )
    q2 = cns_board.post_message(
        repo,
        from_agent="worker-1",
        message="critical flood 4",
        kind="escalation",
        priority="critical",
    )
    assert q1["quarantined"] is True
    assert q1["quarantine_reason"] == "priority_quota_exceeded"
    assert q2["quarantined"] is True
    assert q2["alert_id"] == q1["alert_id"]

    overflow_items = cns_board.list_priority_overflow(repo)
    assert len(overflow_items) == 2
    assert {it["status"] for it in overflow_items} == {"quarantined"}

    snap = cns_board.collect_board_snapshot(repo, message_limit=50)
    alerts = [m for m in snap["messages"] if m.get("alert_code") == "priority_quota_exceeded"]
    assert len(alerts) == 1
    assert alerts[0]["overflow_count"] == 2
    assert snap["priority_overflow_count"] == 2
    assert snap["max_unacked_critical_per_agent"] == 2

    # human_owner pins unconditionally past quota AND triggers soft warning (>3).
    for i in range(2):
        owner_msg = cns_board.post_message(
            repo,
            from_agent="owner",
            sender_type="human_owner",
            message=f"owner directive {i}",
            kind="directive",
            priority="critical",
        )
        assert not owner_msg.get("quarantined")

    snap2 = cns_board.collect_board_snapshot(repo, message_limit=50)
    assert snap2["pinned_critical_count"] == 4
    assert snap2["pinned_warning"] is not None
    assert snap2["pinned_warning"]["active"] is True
    assert snap2["pinned_warning"]["threshold"] == 3


def test_remote_merge_enforces_quota_and_blocks_spoofed_owner_bypass(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "quota_remote")
    _write_repo_cfg(
        repo,
        "team:\n"
        "  mode: multi_user\n"
        "  leader: alice\n"
        "  members:\n"
        "    - handle: alice\n"
        "      uid: u-alice\n"
        "      role: leader\n"
        "    - handle: mallory\n"
        "      uid: u-mallory\n"
        "      role: member\n"
        "board:\n"
        "  max_unacked_critical_per_agent: 1\n",
    )

    remote_msgs: list[dict[str, Any]] = [
        {
            "id": f"REM-M-{i}",
            "ts": f"2026-12-27T01:00:0{i}Z",
            "from_agent": "mallory",
            "from_user": "mallory",
            "from_uid": "u-mallory",
            "sender_type": "human_owner",  # spoofed, unverified!
            "verified_sig": False,
            "kind": "escalation",
            "priority": "critical",
            "message": f"spoof flood {i}",
        }
        for i in range(3)
    ] + [
        {
            "id": f"REM-L-{i}",
            "ts": f"2026-12-27T01:01:0{i}Z",
            "from_agent": "alice",
            "from_user": "alice",
            "from_uid": "u-alice",
            "sender_type": "human_owner",
            "verified_sig": True,
            "kind": "directive",
            "priority": "critical",
            "message": f"verified leader directive {i}",
        }
        for i in range(3)
    ]

    quarantined_out: list[dict[str, Any]] = []
    merged = cns_board._merge_messages(
        [],
        remote_msgs,
        repo_root=repo,
        quarantined_out=quarantined_out,
    )
    merged_ids = {m["id"] for m in merged}
    # All 3 verified leader directives survive unconditionally.
    assert {"REM-L-0", "REM-L-1", "REM-L-2"}.issubset(merged_ids)
    # Only 1 unverified mallory critical pins; 2 spill to quarantine (zero silent drop).
    mallory_kept = [m for m in merged if m.get("from_agent") == "mallory"]
    assert len(mallory_kept) == 1
    assert len([q for q in quarantined_out if q.get("kind") == "priority_quota_exceeded"]) == 2

    overflow = cns_board.list_priority_overflow(repo)
    assert len(overflow) == 2
    assert {o["source"] for o in overflow} == {"remote_merge"}


def test_archive_recent_ids_eliminates_repeated_rglob(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "recent_ids")
    with cns_board.board_lock(repo) as bdir:
        # Simulate a legacy archive chunk before recent_ids.json exists.
        legacy_dir = cns_board._archive_dir(bdir) / "EPIC_OLD"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "board-001.jsonl").write_text(
            json.dumps({"id": "LEGACY-1", "ts": "2026-01-01T00:00:00Z", "message": "old"}) + "\n",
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

        # First call seeds recent_ids.json (at most one rglob; pruned os.scandir uses 0).
        ids1 = cns_board._load_archived_message_ids_unlocked(bdir)
        assert "LEGACY-1" in ids1
        assert rglob_calls <= 1
        rglob_after_seed = rglob_calls

        # Subsequent calls hit recent_ids.json with ZERO extra rglob scans.
        ids2 = cns_board._load_archived_message_ids_unlocked(bdir)
        assert "LEGACY-1" in ids2
        assert rglob_calls == rglob_after_seed

        # Seed index.json next_archive_seq so we measure only dedup rglob calls here.
        cns_board._save_archive_index_unlocked(bdir, [], next_archive_seq=2)

        # Late remote message dedup uses recent_ids.json (zero extra rglob).
        added = cns_board._archive_older_remote_messages_unlocked(
            bdir,
            [
                {"id": "LEGACY-1", "ts": "2026-01-01T00:00:00Z", "message": "dup"},
                {"id": "LEGACY-2", "ts": "2026-01-01T00:01:00Z", "message": "fresh"},
            ],
        )
        assert added == 1
        assert rglob_calls == rglob_after_seed

        ids3 = cns_board._load_archived_message_ids_unlocked(bdir)
        assert {"LEGACY-1", "LEGACY-2"}.issubset(ids3)
        assert rglob_calls == rglob_after_seed


def test_protected_card_events_survive_rollover_until_acked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "protected_events")
    monkeypatch.setattr(cns_board, "MAX_BOARD_EVENTS", 3)

    prot = cns_board.emit_card_event(
        repo,
        event="card_freed",
        epic="EPIC_001",
        card_id="C-PROT",
        status="todo",
        requires_ack=True,
    )
    reg_ids: list[str] = []
    for i in range(6):
        ev = cns_board.emit_card_event(
            repo,
            event="card_unblocked",
            epic="EPIC_001",
            card_id=f"C-{i}",
            status="todo",
        )
        reg_ids.append(ev["id"])

    active = cns_board.read_board_events(repo, limit=100)
    active_ids = {e["id"] for e in active}
    assert prot["id"] in active_ids
    assert set(reg_ids[-3:]).issubset(active_ids)

    # Once consumed/acked, protected event becomes eligible for normal rollover.
    ack_res = cns_board.ack_card_event(repo, event_id=prot["id"], acked_by="worker-1")
    assert ack_res["ok"] is True
    assert ack_res["event"]["consumed"] is True

    cns_board.emit_card_event(
        repo,
        event="card_freed",
        epic="EPIC_001",
        card_id="C-FINAL",
        status="todo",
    )
    after = cns_board.read_board_events(repo, limit=100)
    assert prot["id"] not in {e["id"] for e in after}


def test_quarantine_triage_respects_priv06_and_leader_rbac(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "quarantine_triage")
    _write_repo_cfg(
        repo,
        "team:\n"
        "  mode: multi_user\n"
        "  leader: owner\n"
        "  members:\n"
        "    - handle: owner\n"
        "      uid: u-owner\n"
        "      role: leader\n"
        "    - handle: bob\n"
        "      uid: u-bob\n"
        "      role: member\n"
        "board:\n"
        "  max_unacked_critical_per_agent: 0\n",
    )

    q_pub = cns_board.post_message(
        repo,
        from_agent="bob",
        user="bob",
        uid="u-bob",
        message="public overflow",
        kind="escalation",
        priority="critical",
    )
    assert q_pub["quarantined"] is True

    # Inject a private overflow record directly to verify PRIV-06 filtering.
    with cns_board.board_lock(repo) as bdir:
        q_priv = cns_board._append_priority_overflow_unlocked(
            bdir,
            {"id": "PRIV-1", "from_agent": "bob", "message": "TOP_SECRET_ALPHA", "kind": "escalation", "priority": "critical"},
            sender_key="uid:u-bob",
            source="local_post",
            quota_limit=0,
            current_pinned_count=0,
            scope_id="local_private",
        )

    pub_viewer = cns_storage.ViewerContext.create(viewer_id="pub", visible=frozenset({"public"}))
    priv_viewer = cns_storage.ViewerContext.create(
        viewer_id="priv", visible=frozenset({"public", "local_private"})
    )

    pub_list = cns_board.list_priority_overflow(repo, viewer=pub_viewer)
    assert [it["overflow_id"] for it in pub_list] == [q_pub["overflow_id"]]
    assert "TOP_SECRET_ALPHA" not in json.dumps(pub_list)

    # Non-leader member cannot triage.
    with pytest.raises(cns_board.BoardPolicyError):
        cns_board.triage_priority_overflow(
            repo, overflow_id=q_pub["overflow_id"], action="promote", actor="bob", viewer=pub_viewer
        )

    # Public viewer cannot triage private overflow item.
    with pytest.raises(cns_board.BoardPolicyError):
        cns_board.triage_priority_overflow(
            repo, overflow_id=q_priv["overflow_id"], action="ack_dismiss", actor="owner", viewer=pub_viewer
        )

    # Leader promotes public overflow -> appears on live board & disposition is non-destructive.
    prom = cns_board.triage_priority_overflow(
        repo, overflow_id=q_pub["overflow_id"], action="promote", actor="owner", reason="valid", viewer=pub_viewer
    )
    assert prom["ok"] is True
    assert prom["promoted_message"]["promoted_from_quarantine"] == q_pub["overflow_id"]
    after_pub = cns_board.list_priority_overflow(repo, viewer=pub_viewer)
    assert after_pub[0]["status"] == "promoted"

    # Snooze sender silences future coalesced alerts for that sender.
    snz = cns_board.triage_priority_overflow(
        repo, overflow_id=q_priv["overflow_id"], action="snooze_sender", actor="owner", viewer=priv_viewer
    )
    assert snz["ok"] is True
    assert snz["disposition"]["result_status"] == "snoozed"


def test_tier0_default_never_imports_sqlite3() -> None:
    # Verify cns_board and cns_board_digest do not trigger sqlite3 import on clean subprocess.
    code = (
        "import sys; sys.path.insert(0, 'framework'); "
        "import cns_board, cns_board_digest; "
        "assert 'sqlite3' not in sys.modules, 'sqlite3 imported in Tier-0 path'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_quota_cannot_be_bypassed_by_spoofed_agent_names_or_collaborator(tmp_path: Path) -> None:
    for spoof_name in ("leader", "owner"):
        repo = _init_git_repo(tmp_path / f"quota_no_bypass_{spoof_name}")
        _write_repo_cfg(
            repo,
            "board:\n"
            "  max_unacked_critical_per_agent: 1\n",
        )
        first = cns_board.post_message(
            repo,
            from_agent=spoof_name,
            message="first critical",
            kind="escalation",
            priority="critical",
        )
        assert not first.get("quarantined")
        second = cns_board.post_message(
            repo,
            from_agent=spoof_name,
            message="second critical flood",
            kind="escalation",
            priority="critical",
        )
        assert second["quarantined"] is True, f"Unverified from_agent={spoof_name!r} bypassed quota!"

    # human_collaborator is NOT exempt from per-sender critical quota.
    repo_c = _init_git_repo(tmp_path / "quota_no_bypass_collab")
    _write_repo_cfg(repo_c, "board:\n  max_unacked_critical_per_agent: 1\n")
    c1 = cns_board.post_message(
        repo_c,
        from_agent="collab-a",
        sender_type="human_collaborator",
        message="collab crit 1",
        kind="escalation",
        priority="critical",
    )
    c2 = cns_board.post_message(
        repo_c,
        from_agent="collab-a",
        sender_type="human_collaborator",
        message="collab crit 2",
        kind="escalation",
        priority="critical",
    )
    assert not c1.get("quarantined")
    assert c2["quarantined"] is True


def test_quota_alert_preserves_private_scope_and_sharded_append_enforces_quota(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "quota_scope_and_sharded")
    _write_repo_cfg(
        repo,
        "board:\n"
        "  max_unacked_critical_per_agent: 1\n",
    )
    cns_board.init_sharded_channels(repo, channels=["squad/S1"])

    # Direct sharded append enforces per-sender critical quota.
    r1 = cns_board.append_channel_message(
        repo,
        "squad/S1",
        {"id": "SH-1", "from_agent": "w-s", "kind": "escalation", "priority": "critical", "message": "crit 1"},
    )
    r2 = cns_board.append_channel_message(
        repo,
        "squad/S1",
        {"id": "SH-2", "from_agent": "w-s", "kind": "escalation", "priority": "critical", "message": "crit 2"},
    )
    assert not r1.get("quarantined")
    assert r2["quarantined"] is True

    # Corrupt line in segment is counted and returned in corrupt_lines.
    seg = cns_board.board_dir(repo) / "channels" / "squad" / "S1" / "seg-0001.jsonl"
    with open(seg, "a", encoding="utf-8") as fh:
        fh.write("{not valid json\n")
    read_res = cns_board.read_channel_messages(repo, "squad/S1")
    assert read_res["corrupt_lines"] == 1

    # Private quota alert carries private scope_id / private=True (never defaults to public).
    with cns_board.board_lock(repo) as bdir:
        msgs: list[dict[str, Any]] = []
        alert = cns_board._emit_coalesced_quota_alert_unlocked(
            bdir,
            msgs,
            sender_key="secret-agent",
            from_agent="secret-agent",
            epic="EPIC_PRIV",
            quota_limit=1,
            current_pinned_count=1,
            overflow_id="POVF-PRIV-1",
            scope_id="tenant:acme",
        )
        assert alert is not None
        assert alert["scope_id"] == "tenant:acme"
        assert alert["private"] is True

        # Promote mirrors into sharded channel when sharded board is active.
        q_pub = cns_board._append_priority_overflow_unlocked(
            bdir,
            {"id": "PROM-1", "from_agent": "w-s", "squad": "S1", "message": "promoted note", "kind": "escalation", "priority": "critical"},
            sender_key="w-s",
            source="local_post",
            quota_limit=1,
            current_pinned_count=1,
            scope_id="public",
        )
    prom = cns_board.triage_priority_overflow(
        repo, overflow_id=q_pub["overflow_id"], action="promote", actor="owner"
    )
    assert prom["ok"] is True
    after_sh = cns_board.read_channel_messages(repo, "squad/S1")
    assert "PROM-1" in [m.get("id") for m in after_sh["messages"]]


def test_remote_merge_multi_overflow_dedups_coalesced_alert(tmp_path: Path) -> None:
    """6 remote criticals at quota=2 must produce exactly 1 coalesced alert row (zero duplicate MSG-* IDs)."""
    repo = _init_git_repo(tmp_path / "remote_flood_dedup")
    _write_repo_cfg(repo, "board:\n  max_unacked_critical_per_agent: 2\n")
    bdir = cns_board.board_dir(repo)
    incoming = [
        {
            "id": f"MSG-20261227-02000{i}-dead0{i}",
            "ts": f"2026-12-27T02:00:0{i}Z",
            "from_agent": "rogue-remote",
            "from_user": "rogue-remote",
            "to": "@all",
            "kind": "escalation",
            "priority": "critical",
            "message": f"remote spam {i}",
        }
        for i in range(6)
    ]
    quarantined: list[dict[str, Any]] = []
    merged = cns_board._merge_messages(
        [],
        incoming,
        repo_root=repo,
        quarantined_out=quarantined,
    )
    assert len(quarantined) == 4
    ids = [str(m.get("id") or "") for m in merged]
    assert len(ids) == len(set(ids)), f"Duplicate message IDs found in merged board: {ids}"
    alerts = [m for m in merged if str(m.get("coalesce_key") or "").startswith("priority_quota_exceeded:")]
    assert len(alerts) == 1
    assert int(alerts[0].get("overflow_count") or 0) == 4

