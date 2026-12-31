"""Tests for EPIC_076_MSA S1-05: OS event board watcher, heartbeat, --on-message hook,
ship-check unread-HOLD barrier, and neutral shipped agent rules/skills parity.
"""

from __future__ import annotations

import ast
import itertools
import json
import os
import re
import select
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_board  # noqa: E402


SHIPPED_RULE_AND_SKILL_FILES: tuple[str, ...] = (
    "plugins/antigravity-swarmcns/rules/AGENTS.md",
    "instructions/AGENTS.example.md",
    "instructions/CNS_AGENT_RULES.md",
    ".agents/skills/cns-workflow/SKILL.md",
    "plugins/antigravity-swarmcns/skills/cns-workflow/SKILL.md",
    "plugins/claude-swarmcns/skills/cns-workflow/SKILL.md",
    "plugins/agent-plugin/skills/cns-workflow/SKILL.md",
)

SKILL_MIRROR_FILES: tuple[str, ...] = (
    ".agents/skills/cns-workflow/SKILL.md",
    "plugins/antigravity-swarmcns/skills/cns-workflow/SKILL.md",
    "plugins/claude-swarmcns/skills/cns-workflow/SKILL.md",
    "plugins/agent-plugin/skills/cns-workflow/SKILL.md",
)


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test User"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@example.com"], check=True)
    return path


# ---------------------------------------------------------------------------
# 1. Pure Lean-exportable gate: evaluate_ship_check_unread_hold_gate
# ---------------------------------------------------------------------------


def test_evaluate_ship_check_unread_hold_gate_truth_table() -> None:
    assert cns_board.VALID_SHIP_CHECK_UNREAD_HOLD_DECISIONS == (
        "allow",
        "block_paused",
        "block_unread_hold",
        "block_unread_directive",
        "allow_human_override",
    )
    for high_dir, hold_sig, paused, override, interactive in itertools.product(
        (False, True), repeat=5
    ):
        decision = cns_board.evaluate_ship_check_unread_hold_gate(
            unread_high_directive=high_dir,
            unread_hold_signal=hold_sig,
            board_paused=paused,
            human_override_flag=override,
            interactive_cli=interactive,
        )
        assert decision in cns_board.VALID_SHIP_CHECK_UNREAD_HOLD_DECISIONS
        if paused:
            assert decision == "block_paused"
        elif not hold_sig and not high_dir:
            assert decision == "allow"
        elif override and interactive:
            assert decision == "allow_human_override"
        elif hold_sig:
            assert decision == "block_unread_hold"
        else:
            assert decision == "block_unread_directive"

        # Hard invariant: never allow override when non-interactive or paused.
        if (paused or not interactive) and decision == "allow_human_override":
            pytest.fail("Override must never be allowed when paused or non-interactive")


# ---------------------------------------------------------------------------
# 2. check_unread_hold_barrier (exit 12 fail-closed, read-only, formatting)
# ---------------------------------------------------------------------------


def test_check_unread_hold_barrier_states_and_overrides(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "barrier_repo")

    # Clean repo with no .cns-board/ yet -> allow, exit 0, zero mutations.
    clean = cns_board.check_unread_hold_barrier(repo, agent="coordinator")
    assert clean["ok"] is True
    assert clean["exit_code"] == 0
    assert clean["decision"] == "allow"
    assert clean["blocking_messages"] == []
    assert not (repo / ".cns-board" / "messages.jsonl").exists()
    assert not (repo / ".cns-board" / "cursors.json").exists()

    # Normal note with non-HOLD prose ("threshold", "placeholder", "hold off") -> allow.
    cns_board.post_message(
        repo,
        from_agent="peer-1",
        to="coordinator",
        kind="note",
        priority="normal",
        message="Checking threshold placeholder; please hold off on coffee until noon.",
    )
    normal_res = cns_board.check_unread_hold_barrier(repo, agent="coordinator")
    assert normal_res["ok"] is True
    assert normal_res["exit_code"] == 0
    assert normal_res["decision"] == "allow"

    # High-priority directive -> block_unread_directive, exit 12.
    dir_msg = cns_board.post_message(
        repo,
        from_agent="reviewer",
        to="coordinator",
        kind="directive",
        priority="high",
        message="Sync docs before cutting the tag.",
    )
    dir_res = cns_board.check_unread_hold_barrier(repo, agent="coordinator")
    assert dir_res["ok"] is False
    assert dir_res["exit_code"] == 12
    assert dir_res["decision"] == "block_unread_directive"
    assert any(m["id"] == dir_msg["id"] and m["reason"] == "high_directive" for m in dir_res["blocking_messages"])
    rendered = cns_board.format_unread_hold_barrier(dir_res)
    assert dir_msg["id"] in rendered
    assert "reviewer" in rendered
    assert "high" in rendered
    assert "Sync docs before cutting the tag." in rendered

    # Non-interactive override MUST remain blocked (exit 12).
    mcp_res = cns_board.check_unread_hold_barrier(
        repo,
        agent="coordinator",
        allow_unread_directives=True,
        interactive_cli=False,
    )
    assert mcp_res["ok"] is False
    assert mcp_res["exit_code"] == 12
    assert mcp_res["decision"] == "block_unread_directive"

    # Interactive CLI override allows when not paused.
    ov_res = cns_board.check_unread_hold_barrier(
        repo,
        agent="coordinator",
        allow_unread_directives=True,
        interactive_cli=True,
    )
    assert ov_res["ok"] is True
    assert ov_res["exit_code"] == 0
    assert ov_res["decision"] == "allow_human_override"
    assert ov_res["human_override_applied"] is True

    # Acknowledge directive -> clear again.
    cns_board.ack_messages(repo, agent="coordinator", up_to=dir_msg["id"])
    after_ack = cns_board.check_unread_hold_barrier(repo, agent="coordinator")
    assert after_ack["ok"] is True
    assert after_ack["exit_code"] == 0
    assert after_ack["decision"] == "allow"

    # [CONTROL -> BOTS: HOLD] even on a normal-priority note -> block_unread_hold, exit 12.
    hold_msg = cns_board.post_message(
        repo,
        from_agent="release-mgr",
        to="@all",
        kind="note",
        priority="normal",
        message="[CONTROL -> BOTS: HOLD] Waiting for upstream verification.",
    )
    hold_res = cns_board.check_unread_hold_barrier(repo, agent="coordinator")
    assert hold_res["ok"] is False
    assert hold_res["exit_code"] == 12
    assert hold_res["decision"] == "block_unread_hold"
    assert any(m["id"] == hold_msg["id"] and m["reason"] == "hold_signal" for m in hold_res["blocking_messages"])

    # Acknowledge -> clear, then test uppercase standalone HOLD warning.
    cns_board.ack_messages(repo, agent="coordinator", up_to=hold_msg["id"])
    warn_hold = cns_board.post_message(
        repo,
        from_agent="release-mgr",
        to="coordinator",
        kind="warning",
        priority="normal",
        message="HOLD: do not push until migration finishes.",
    )
    warn_res = cns_board.check_unread_hold_barrier(repo, agent="coordinator")
    assert warn_res["ok"] is False
    assert warn_res["exit_code"] == 12
    assert warn_res["decision"] == "block_unread_hold"
    assert any(m["id"] == warn_hold["id"] for m in warn_res["blocking_messages"])

    # Paused board -> block_paused, exit 12 even with interactive override!
    cns_board.pause_board(repo, message="Emergency freeze", by="owner")
    paused_res = cns_board.check_unread_hold_barrier(
        repo,
        agent="coordinator",
        allow_unread_directives=True,
        interactive_cli=True,
    )
    assert paused_res["ok"] is False
    assert paused_res["exit_code"] == 12
    assert paused_res["decision"] == "block_paused"
    assert "PAUSED" in cns_board.format_unread_hold_barrier(paused_res)


def test_check_unread_hold_barrier_detects_explicit_hold_field(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "barrier_explicit_hold")
    bdir = cns_board.board_dir(repo)
    bdir.mkdir(parents=True, exist_ok=True)
    msg = {
        "id": "MSG-20261230-000001-abcdef",
        "ts": "2026-12-30T12:00:00Z",
        "from_agent": "lead",
        "to": "coordinator",
        "kind": "note",
        "priority": "normal",
        "control_signal": "HOLD",
        "message": "Pause pushes temporarily.",
    }
    (bdir / "messages.jsonl").write_text(json.dumps(msg) + "\n", encoding="utf-8")

    res = cns_board.check_unread_hold_barrier(repo, agent="coordinator")
    assert res["ok"] is False
    assert res["exit_code"] == 12
    assert res["decision"] == "block_unread_hold"
    assert res["blocking_messages"][0]["id"] == msg["id"]


# ---------------------------------------------------------------------------
# 3. OS Event Watcher (kqueue/fallback), sub-second wake, zero-subprocess AST
# ---------------------------------------------------------------------------


def test_watch_board_ast_has_zero_subprocess_in_wake_loop() -> None:
    src = (FRAMEWORK_DIR / "cns_board.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    watch_fn = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "_watch_board_wake_on_message"
    )
    for node in ast.walk(watch_fn):
        if isinstance(node, ast.Name) and node.id == "subprocess":
            pytest.fail("_watch_board_wake_on_message must not reference subprocess")


def test_watch_board_kqueue_or_os_event_subsecond_wake_and_atomic_replace(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "kqueue_wake")
    cns_board.board_dir(repo).mkdir(parents=True, exist_ok=True)

    # Even with poll_interval=10.0s, kqueue should wake in sub-second latency.
    def _post_soon() -> None:
        time.sleep(0.08)
        cns_board.post_message(
            repo,
            from_agent="sender",
            to="coordinator",
            kind="directive",
            priority="high",
            message="wake now",
        )

    t = threading.Thread(target=_post_soon, daemon=True)
    t0 = time.monotonic()
    t.start()
    rc, payload = cns_board.watch_board(
        repo,
        agent="coordinator",
        wake_on_message=True,
        timeout_seconds=5.0,
        poll_interval=10.0 if hasattr(select, "kqueue") else 0.05,
    )
    elapsed = time.monotonic() - t0
    t.join(timeout=2.0)

    assert rc == cns_board.EXIT_NEW_BOARD_MESSAGE
    assert payload["count"] == 1
    assert payload["messages"][0]["message"] == "wake now"
    if hasattr(select, "kqueue"):
        assert payload["watcher_backend"] == "kqueue"
    assert elapsed < 1.0

    # Verify waiter re-arms cleanly on atomic replace (rename) as well.
    target = cns_board.board_dir(repo) / "messages.jsonl"
    waiter = cns_board._BoardFileEventWaiter([cns_board.board_dir(repo), target], allow_os_events=True)
    try:
        def _atomic_rewrite() -> None:
            time.sleep(0.05)
            tmp_file = target.with_suffix(".jsonl.tmp")
            tmp_file.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
            os.replace(tmp_file, target)

        tw = threading.Thread(target=_atomic_rewrite, daemon=True)
        tw.start()
        fired = waiter.wait(2.0)
        tw.join(timeout=2.0)
        if hasattr(select, "kqueue"):
            assert waiter.backend == "kqueue"
            assert fired is True
    finally:
        waiter.close()


def test_board_file_event_waiter_stat_poll_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = tmp_path / "fallback_dir"
    d.mkdir()
    waiter = cns_board._BoardFileEventWaiter([d], allow_os_events=False)
    try:
        assert waiter.backend == "stat_poll"
        assert waiter.wait(0.02) is False
    finally:
        waiter.close()

    # Monkeypatched time.sleep forces stat_poll fallback cleanly.
    slept: list[float] = []
    monkeypatch.setattr(cns_board.time, "sleep", lambda dt: slept.append(dt))
    waiter2 = cns_board._BoardFileEventWaiter([d], allow_os_events=True)
    try:
        assert waiter2.backend == "stat_poll"
        assert waiter2.wait(0.03) is False
        assert slept == [0.03]
    finally:
        waiter2.close()


# ---------------------------------------------------------------------------
# 4. Presence heartbeat registration, refresh, finally cleanup & dead-PID pruning
# ---------------------------------------------------------------------------


def test_watcher_heartbeat_lifecycle_and_dead_pid_pruning(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "heartbeat_repo")
    # Seed an existing coordinator session record.
    cns_board.record_presence(repo, agent="coordinator", role="coordinator", status="active")

    observed: dict[str, Any] = {}
    stop_event = threading.Event()

    def _run_watcher() -> None:
        rc, payload = cns_board.watch_board(
            repo,
            agent="coordinator",
            role="coordinator",
            wake_on_message=True,
            timeout_seconds=5.0,
            poll_interval=0.2,
            heartbeat_interval=0.06,
        )
        observed["rc"] = rc
        observed["payload"] = payload
        stop_event.set()

    wt = threading.Thread(target=_run_watcher, daemon=True)
    wt.start()

    # Poll briefly until heartbeat appears in presence.json.
    hb_first = None
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        rows = cns_board.list_presence(repo)
        coord = next((r for r in rows if r.get("agent") == "coordinator"), None)
        if coord and coord.get("board_watcher_active") is True:
            hb_first = coord
            break
        time.sleep(0.02)

    assert hb_first is not None
    assert hb_first["watcher_pid"] == os.getpid()
    assert hb_first["watcher_agent"] == "coordinator"
    assert hb_first["last_heartbeat"]

    # Record presence while watcher is active -> must preserve live watcher fields.
    cns_board.record_presence(repo, agent="coordinator", role="coordinator", status="active", note="working")
    rows_mid = cns_board.list_presence(repo)
    coord_mid = next(r for r in rows_mid if r.get("agent") == "coordinator")
    assert coord_mid["board_watcher_active"] is True
    assert coord_mid["watcher_pid"] == os.getpid()

    # Trigger wake so finally block clears heartbeat.
    cns_board.post_message(repo, from_agent="peer", to="coordinator", kind="note", message="done waiting")
    assert stop_event.wait(timeout=3.0)
    wt.join(timeout=2.0)
    assert observed["rc"] == cns_board.EXIT_NEW_BOARD_MESSAGE

    rows_after = cns_board.list_presence(repo)
    coord_after = next(r for r in rows_after if r.get("agent") == "coordinator")
    assert coord_after["board_watcher_active"] is False
    assert coord_after["watcher_pid"] is None

    # Watcher-only session must NOT leave a ghost session behind after exit.
    cns_board.watch_board(
        repo,
        agent="ephemeral-watcher",
        wake_on_message=True,
        timeout_seconds=0.05,
        poll_interval=0.02,
    )
    assert not any(r.get("agent") == "ephemeral-watcher" for r in cns_board.list_presence(repo))

    # Inject a dead PID watcher-only entry + expired heartbeat on real session.
    bdir = cns_board.board_dir(repo)
    pres_path = bdir / "presence.json"
    data = json.loads(pres_path.read_text(encoding="utf-8"))
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    stale_iso = (datetime.now(timezone.utc) - timedelta(hours=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    data["sessions"]["watcher:ghost@localhost:99999999"] = {
        "key": "watcher:ghost@localhost:99999999",
        "agent": "ghost",
        "host": "localhost",
        "status": "active",
        "watcher_only": True,
        "board_watcher_active": True,
        "watcher_pid": 99999999,
        "watcher_agent": "ghost",
        "last_heartbeat": now_iso,
        "last_seen": now_iso,
    }
    for rec in data["sessions"].values():
        if rec.get("agent") == "coordinator":
            rec["board_watcher_active"] = True
            rec["watcher_pid"] = os.getpid()
            rec["watcher_agent"] = "coordinator"
            rec["last_heartbeat"] = stale_iso
    pres_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # list_presence() prunes both on read.
    view_rows = cns_board.list_presence(repo)
    assert not any(r.get("agent") == "ghost" for r in view_rows)
    coord_view = next(r for r in view_rows if r.get("agent") == "coordinator")
    assert coord_view["board_watcher_active"] is False
    assert coord_view["watcher_pid"] is None

    # prune_dead_watcher_heartbeats() persists cleanup to disk.
    pruned = cns_board.prune_dead_watcher_heartbeats(repo)
    assert pruned == 2
    persisted = json.loads(pres_path.read_text(encoding="utf-8"))
    assert "watcher:ghost@localhost:99999999" not in persisted["sessions"]
    assert any(
        r.get("agent") == "coordinator" and r.get("board_watcher_active") is False
        for r in persisted["sessions"].values()
    )


def test_watcher_clear_does_not_clobber_different_pid(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "heartbeat_peer_pid")
    bdir = cns_board.board_dir(repo)
    bdir.mkdir(parents=True, exist_ok=True)
    # Use parent PID (guaranteed alive and != os.getpid()).
    other_pid = os.getppid()
    assert other_pid != os.getpid()
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    pres_path = bdir / "presence.json"
    pres_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "updated_at": now_iso,
                "sessions": {
                    "coordinator@localhost": {
                        "key": "coordinator@localhost",
                        "agent": "coordinator",
                        "host": "localhost",
                        "status": "active",
                        "board_watcher_active": True,
                        "watcher_pid": other_pid,
                        "watcher_agent": "coordinator",
                        "last_heartbeat": now_iso,
                        "last_seen": now_iso,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    cns_board._clear_watcher_heartbeat(repo, watcher_key="coordinator@localhost")
    persisted = json.loads(pres_path.read_text(encoding="utf-8"))
    assert persisted["sessions"]["coordinator@localhost"]["board_watcher_active"] is True
    assert persisted["sessions"]["coordinator@localhost"]["watcher_pid"] == other_pid


# ---------------------------------------------------------------------------
# 5. --on-message hook: shell=False, stdin JSON, env vars, untrusted refusal
# ---------------------------------------------------------------------------


def test_execute_on_message_hook_shell_false_and_untrusted_refusal(tmp_path: Path) -> None:
    sentinel = tmp_path / "should_not_exist"
    out_file = tmp_path / "hook_capture.json"
    hook_script = tmp_path / "hook.py"
    hook_script.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "payload = json.loads(sys.stdin.read())\n"
        f"Path({str(out_file)!r}).write_text(json.dumps({{\n"
        "    'event_id': os.environ.get('CNS_BOARD_EVENT_ID'),\n"
        "    'event_kind': os.environ.get('CNS_BOARD_EVENT_KIND'),\n"
        "    'payload': payload,\n"
        "}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    cmd = f"{sys.executable} {hook_script}"

    # Malicious shell metacharacters in message body must NEVER execute.
    trusted_event = {
        "status": "NEW_BOARD_MESSAGE",
        "event": "NEW_BOARD_MESSAGE",
        "exit_code": 12,
        "agent": "coordinator",
        "count": 1,
        "messages": [
            {
                "id": "MSG-20261230-111111-aaaaaa",
                "kind": "directive",
                "priority": "high",
                "from_agent": "owner",
                "to": "coordinator",
                "trust_tier": "local_self",
                "message": f"$(touch {sentinel}); `touch {sentinel}` | echo nope\x00\x07",
            }
        ],
    }
    res = cns_board.execute_on_message_hook(cmd, trusted_event)
    assert res["ok"] is True
    assert res["executed"] is True
    assert res["refused"] is False
    assert res["event_id"] == "MSG-20261230-111111-aaaaaa"
    assert res["event_kind"] == "directive"
    assert not sentinel.exists()

    captured = json.loads(out_file.read_text(encoding="utf-8"))
    assert captured["event_id"] == "MSG-20261230-111111-aaaaaa"
    assert captured["event_kind"] == "directive"
    assert "\x00" not in captured["payload"]["messages"][0]["message"]
    assert "\x07" not in captured["payload"]["messages"][0]["message"]

    # Untrusted external message MUST be refused by default.
    untrusted_event = {
        "status": "NEW_BOARD_MESSAGE",
        "event": "NEW_BOARD_MESSAGE",
        "exit_code": 12,
        "agent": "coordinator",
        "count": 1,
        "messages": [
            {
                "id": "MSG-20261230-222222-bbbbbb",
                "kind": "note",
                "trust_tier": "untrusted_external",
                "message": "external ping",
            }
        ],
    }
    out_file.unlink()
    refused = cns_board.execute_on_message_hook(cmd, untrusted_event)
    assert refused["ok"] is False
    assert refused["executed"] is False
    assert refused["refused"] is True
    assert refused["reason"] == "untrusted_external_refused"
    assert not out_file.exists()

    # NEW_INBOX_DROP is also quarantined and refused by default.
    inbox_event = {
        "status": "NEW_INBOX_DROP",
        "event": "NEW_INBOX_DROP",
        "exit_code": 13,
        "agent": "coordinator",
        "count": 1,
        "drops": [{"card_id": "INB-20261230-001", "title": "secret raw title"}],
    }
    refused_inbox = cns_board.execute_on_message_hook(cmd, inbox_event)
    assert refused_inbox["refused"] is True
    assert refused_inbox["executed"] is False

    # Explicit opt-in allow_untrusted_hook=True permits execution with sanitized metadata-only drops.
    allowed = cns_board.execute_on_message_hook(cmd, inbox_event, allow_untrusted_hook=True)
    assert allowed["ok"] is True
    assert allowed["executed"] is True
    captured_inbox = json.loads(out_file.read_text(encoding="utf-8"))
    assert captured_inbox["event_id"] == "INB-20261230-001"
    assert "secret raw title" not in json.dumps(captured_inbox)

    # Empty command raises ValueError.
    with pytest.raises(ValueError):
        cns_board.execute_on_message_hook("   ", trusted_event)


def test_watch_board_invokes_on_message_hook_end_to_end(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "watch_hook_e2e")
    out_file = tmp_path / "e2e_hook.json"
    hook_script = tmp_path / "e2e_hook.py"
    hook_script.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        f"Path({str(out_file)!r}).write_text(json.dumps({{\n"
        "    'id': os.environ.get('CNS_BOARD_EVENT_ID'),\n"
        "    'kind': os.environ.get('CNS_BOARD_EVENT_KIND'),\n"
        "}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    msg = cns_board.post_message(
        repo,
        from_agent="owner",
        to="coordinator",
        kind="directive",
        priority="high",
        message="Run hook",
    )
    rc, payload = cns_board.watch_board(
        repo,
        agent="coordinator",
        wake_on_message=True,
        timeout_seconds=1.0,
        on_message_cmd=f"{sys.executable} {hook_script}",
    )
    assert rc == 12
    assert payload["hook_result"]["ok"] is True
    assert json.loads(out_file.read_text(encoding="utf-8")) == {
        "id": msg["id"],
        "kind": "directive",
    }


# ---------------------------------------------------------------------------
# 6. Neutral shipped agent rules & skills parity
# ---------------------------------------------------------------------------


def test_neutral_shipped_rules_and_skills_parity() -> None:
    forbidden_patterns = (r"/Users/", r"C:\\Users\\", r"proprietary-ops")
    for rel in SHIPPED_RULE_AND_SKILL_FILES:
        path = REPO_ROOT / rel
        assert path.is_file(), f"Missing shipped file: {rel}"
        text = path.read_text(encoding="utf-8")
        low = text.lower()
        for pat in forbidden_patterns:
            assert re.search(pat, text) is None, f"Forbidden repo-specific pattern {pat!r} found in {rel}"
        # (a) Background board watch --wake-on-message on waiting/chained/long chats
        assert "board watch" in low and "--wake-on-message" in low, f"Missing board watch guidance in {rel}"
        # (b) Finish-What-You-Started (zero trailing optional polish deferrals)
        assert ("finish-what-you-started" in low or "finish what you started" in low), (
            f"Missing Finish-What-You-Started in {rel}"
        )
        assert "trailing optional polish" in low, f"Missing trailing polish deferral rule in {rel}"
        # (c) Pre-Push / ship-check Unread-HOLD Barrier (exit 12)
        assert "ship-check" in low and "unread-hold" in low and "12" in text, (
            f"Missing Unread-HOLD Barrier (exit 12) in {rel}"
        )

    # All 4 skill mirrors must stay byte-identical.
    contents = [(REPO_ROOT / rel).read_text(encoding="utf-8") for rel in SKILL_MIRROR_FILES]
    for rel, body in zip(SKILL_MIRROR_FILES[1:], contents[1:]):
        assert body == contents[0], f"Skill mirror drift in {rel}"

    # Always-on plugin rule must stay concise within rule budget.
    plugin_rule = (REPO_ROOT / "plugins/antigravity-swarmcns/rules/AGENTS.md").read_text(encoding="utf-8")
    assert len(plugin_rule.encode("utf-8")) <= 3200


# ---------------------------------------------------------------------------
# 7. Cross-seam remediations (inotify re-arm, PID slot hijack, untrusted HOLD, env sanitization)
# ---------------------------------------------------------------------------


def test_inotify_waiter_sets_ctypes_sigs_and_rearms_on_atomic_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ctypes
    import struct

    target = tmp_path / "messages.jsonl"
    target.write_text('{"id":"m1"}\n', encoding="utf-8")

    added: list[tuple[bytes, int]] = []
    removed: list[int] = []
    next_wd = {"v": 1}

    class _FakeFn:
        def __init__(self, impl: Any) -> None:
            self._impl = impl
            self.argtypes = None
            self.restype = None

        def __call__(self, *args: Any) -> Any:
            return self._impl(*args)

    class _FakeLibc:
        def __init__(self) -> None:
            self.inotify_init1 = _FakeFn(lambda _flags: 42)
            self.inotify_add_watch = _FakeFn(self._add)
            self.inotify_rm_watch = _FakeFn(lambda _fd, wd: removed.append(wd) or 0)

        def _add(self, _fd: int, path_bytes: bytes, mask: int) -> int:
            wd = next_wd["v"]
            next_wd["v"] += 1
            added.append((path_bytes, mask))
            return wd

    fake_libc = _FakeLibc()
    monkeypatch.setattr(cns_board.sys, "platform", "linux")
    monkeypatch.setattr(cns_board.ctypes, "CDLL", lambda *_a, **_kw: fake_libc)

    waiter = cns_board._BoardFileEventWaiter([target], allow_os_events=False)
    try:
        assert waiter._init_inotify() is True
        assert waiter.backend == "inotify"
        # Explicit ctypes signatures set on all inotify functions.
        assert fake_libc.inotify_init1.argtypes == [ctypes.c_int]
        assert fake_libc.inotify_init1.restype is ctypes.c_int
        assert fake_libc.inotify_add_watch.argtypes == [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        assert fake_libc.inotify_add_watch.restype is ctypes.c_int
        assert fake_libc.inotify_rm_watch.argtypes == [ctypes.c_int, ctypes.c_int]
        assert fake_libc.inotify_rm_watch.restype is ctypes.c_int
        assert len(added) == 1
        old_wd = waiter._inotify_wds[str(target)]

        # Atomic replace changes inode; wait() receives IN_MOVE_SELF + re-arms watch.
        replacement = tmp_path / "messages.jsonl.tmp"
        replacement.write_text('{"id":"m2"}\n', encoding="utf-8")
        os.replace(replacement, target)

        raw_ev = struct.pack("<iIII", old_wd, waiter._IN_MOVE_SELF, 0, 0)
        read_chunks = [raw_ev, b""]
        monkeypatch.setattr(cns_board.select, "select", lambda *_a, **_kw: ([42], [], []))
        monkeypatch.setattr(cns_board.os, "read", lambda _fd, _n: read_chunks.pop(0) if read_chunks else b"")
        monkeypatch.setattr(cns_board.os, "close", lambda _fd: None)

        assert waiter.wait(0.1) is True
        assert old_wd in removed
        assert len(added) == 2
        assert waiter._inotify_wds[str(target)] != old_wd
        assert waiter._inotify_inos[str(target)] == target.stat().st_ino

        # Direct inode change without prior IN_MOVE_SELF event also re-arms in _sync_inotify_watches().
        prev_wd = waiter._inotify_wds[str(target)]
        replacement2 = tmp_path / "messages.jsonl.tmp2"
        replacement2.write_text('{"id":"m3"}\n', encoding="utf-8")
        os.replace(replacement2, target)
        waiter._sync_inotify_watches()
        assert prev_wd in removed
        assert len(added) == 3
        assert waiter._inotify_wds[str(target)] != prev_wd
    finally:
        waiter.close()


def test_watcher_register_does_not_hijack_live_sibling_pid_same_agent(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "watcher_hijack_repo")
    bdir = cns_board.board_dir(repo)
    bdir.mkdir(parents=True, exist_ok=True)
    sibling_pid = os.getppid()
    assert sibling_pid != os.getpid()
    host = cns_board._current_host()
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    pres_path = bdir / "presence.json"
    pres_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "updated_at": now_iso,
                "sessions": {
                    f"coordinator@{host}": {
                        "key": f"coordinator@{host}",
                        "agent": "coordinator",
                        "host": host,
                        "status": "active",
                        "board_watcher_active": True,
                        "watcher_pid": sibling_pid,
                        "watcher_agent": "coordinator",
                        "last_heartbeat": now_iso,
                        "last_seen": now_iso,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    my_key = cns_board._register_watcher_heartbeat(repo, clean_agent="coordinator")
    assert my_key == f"watcher:coordinator@{host}:{os.getpid()}"
    data = json.loads(pres_path.read_text(encoding="utf-8"))
    assert data["sessions"][f"coordinator@{host}"]["watcher_pid"] == sibling_pid
    assert data["sessions"][my_key]["watcher_pid"] == os.getpid()

    # Clearing our slot must leave the sibling PID's slot intact.
    cns_board._clear_watcher_heartbeat(repo, watcher_key=my_key)
    after = json.loads(pres_path.read_text(encoding="utf-8"))
    assert my_key not in after["sessions"]
    assert after["sessions"][f"coordinator@{host}"]["board_watcher_active"] is True
    assert after["sessions"][f"coordinator@{host}"]["watcher_pid"] == sibling_pid


def test_unread_hold_barrier_ignores_untrusted_records(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "untrusted_hold_repo")
    bdir = cns_board.board_dir(repo)
    bdir.mkdir(parents=True, exist_ok=True)
    msgs_path = bdir / "messages.jsonl"
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    untrusted_msgs = [
        {
            "id": "ext-1",
            "from_agent": "external-drop",
            "to": "coordinator",
            "kind": "directive",
            "priority": "critical",
            "hold": True,
            "trust_tier": "untrusted_external",
            "message": "HOLD everything!",
            "ts": now_iso,
        },
        {
            "id": "ext-2",
            "from_agent": "intake",
            "to": "coordinator",
            "kind": "directive",
            "priority": "high",
            "quarantined": True,
            "message": "Stop pushing now",
            "ts": now_iso,
        },
    ]
    msgs_path.write_text("\n".join(json.dumps(m) for m in untrusted_msgs) + "\n", encoding="utf-8")

    res = cns_board.check_unread_hold_barrier(repo, agent="coordinator")
    assert res["ok"] is True
    assert res["exit_code"] == 0
    assert res["decision"] == "allow"
    assert res["blocking_messages"] == []


def test_execute_on_message_hook_strips_newlines_and_tabs_from_env_vars(tmp_path: Path) -> None:
    out_file = tmp_path / "env_dump.json"
    script = tmp_path / "dump_env.py"
    script.write_text(
        "import json, os, sys\n"
        f"open({str(out_file)!r}, 'w', encoding='utf-8').write(json.dumps({{"
        "'id': os.environ.get('CNS_BOARD_EVENT_ID'), "
        "'kind': os.environ.get('CNS_BOARD_EVENT_KIND')"
        "}))\n",
        encoding="utf-8",
    )
    res = cns_board.execute_on_message_hook(
        f"{sys.executable} {script}",
        {
            "status": "NEW_MESSAGE",
            "messages": [
                {
                    "id": "m1\r\nINJECT=1\tX",
                    "kind": "directive\nFAKE\r\tZ",
                    "from_agent": "peer",
                    "to": "coordinator",
                    "message": "hello\nworld",
                }
            ],
        },
    )
    assert res["ok"] is True
    dumped = json.loads(out_file.read_text(encoding="utf-8"))
    assert "\r" not in dumped["id"] and "\n" not in dumped["id"] and "\t" not in dumped["id"]
    assert "\r" not in dumped["kind"] and "\n" not in dumped["kind"] and "\t" not in dumped["kind"]


def test_is_interactive_human_cli_and_ship_check_override_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import subprocess

    class _FakeStdin(io.StringIO):
        def __init__(self, tty: bool) -> None:
            super().__init__("")
            self._tty = tty

        def isatty(self) -> bool:
            return self._tty

    for env_key in ("CNS_MCP_CLIENT", "EOS_MCP_CLIENT", "CNS_ACTOR_KIND", "CNS_AGENT_ID", "CI", "GITHUB_ACTIONS"):
        monkeypatch.delenv(env_key, raising=False)

    monkeypatch.setattr(sys, "stdin", _FakeStdin(True))
    assert cns_board.is_interactive_human_cli() is True
    assert cns_board._is_interactive_human_cli() is True

    monkeypatch.setenv("CNS_ACTOR_KIND", "human")
    assert cns_board.is_interactive_human_cli() is True
    monkeypatch.delenv("CNS_ACTOR_KIND", raising=False)

    # Non-TTY MUST return False.
    monkeypatch.setattr(sys, "stdin", _FakeStdin(False))
    assert cns_board.is_interactive_human_cli() is False

    # Even with a TTY, every MCP/agent/CI marker MUST return False.
    monkeypatch.setattr(sys, "stdin", _FakeStdin(True))
    for k, v in (
        ("CNS_MCP_CLIENT", "1"),
        ("EOS_MCP_CLIENT", "1"),
        ("CNS_ACTOR_KIND", "agent"),
        ("CNS_AGENT_ID", "worker-1"),
        ("CI", "true"),
        ("GITHUB_ACTIONS", "true"),
    ):
        monkeypatch.setenv(k, v)
        assert cns_board.is_interactive_human_cli() is False, f"{k}={v} must block interactive override"
        monkeypatch.delenv(k, raising=False)

    # Default interactive_cli=None in check_unread_hold_barrier uses is_interactive_human_cli().
    repo = _init_git_repo(tmp_path / "barrier_nonint_repo")
    cns_board.post_message(
        repo,
        from_agent="reviewer",
        to="coordinator",
        kind="directive",
        priority="high",
        message="Hold before pushing.",
    )
    monkeypatch.setenv("CNS_MCP_CLIENT", "1")
    res_mcp = cns_board.check_unread_hold_barrier(repo, agent="coordinator", allow_unread_directives=True)
    assert res_mcp["ok"] is False
    assert res_mcp["exit_code"] == 12
    assert res_mcp["decision"] == "block_unread_directive"

    # Real non-TTY CLI subprocess running `cns ship-check --allow-unread-directives` MUST exit 12.
    for env_override in ({}, {"CNS_MCP_CLIENT": "1"}, {"CI": "true"}):
        env = dict(os.environ)
        for ek in ("CNS_MCP_CLIENT", "EOS_MCP_CLIENT", "CNS_ACTOR_KIND", "CNS_AGENT_ID", "CI", "GITHUB_ACTIONS"):
            env.pop(ek, None)
        env.update(env_override)
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "framework" / "epic.py"),
                "ship-check",
                "--repo",
                str(repo),
                "--agent",
                "coordinator",
                "--allow-unread-directives",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        assert proc.returncode == 12, f"env={env_override} stdout={proc.stdout!r} stderr={proc.stderr!r}"
