"""Tests for EPIC_066_HSC S1-02: Sharded topic channels, $0 PRIV-06 digests,
k=4..8 coordination tree budgets, scoped orchestrator_tick, and Root Escape coalescing.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "framework"))

import cns_board  # noqa: E402
import cns_board_digest  # noqa: E402
import cns_orchestrator  # noqa: E402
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


def test_sharded_channels_opt_in_rotation_idx_and_traversal_guard(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "sharded_basic")

    # Tier-0 default: manifest.json absent => flat layout untouched.
    assert cns_board.is_sharded_board(repo) is False
    assert cns_board.list_channels(repo) == []

    # Reject path traversal and unknown prefixes.
    with pytest.raises(ValueError):
        cns_board.normalize_channel_name("epic/../global")
    with pytest.raises(ValueError):
        cns_board.normalize_channel_name("unknown/foo")

    assert cns_board.normalize_channel_name("epic:EPIC_001") == "epic/EPIC_001"
    init = cns_board.init_sharded_channels(repo, channels=["epic/EPIC_001", "squad/S1", "events/EPIC_001"])
    assert init["ok"] is True
    assert cns_board.is_sharded_board(repo) is True
    assert set(cns_board.list_channels(repo)) == {"global", "epic/EPIC_001", "squad/S1", "events/EPIC_001"}

    # Append 5 messages with segment_max_lines=2 => forces rotation across 3 segments.
    for i in range(5):
        res = cns_board.append_channel_message(
            repo,
            "squad/S1",
            {"id": f"M-{i}", "ts": f"2026-12-27T02:00:0{i}Z", "from_agent": "w1", "message": f"msg {i}"},
            segment_max_lines=2,
        )
        assert res["seq"] == i + 1

    cdir = cns_board.board_dir(repo) / "channels" / "squad" / "S1"
    segs = sorted(p.name for p in cdir.glob("seg-*.jsonl"))
    idxs = sorted(p.name for p in cdir.glob("seg-*.idx"))
    assert segs == ["seg-0001.jsonl", "seg-0002.jsonl", "seg-0003.jsonl"]
    assert idxs == ["seg-0001.idx", "seg-0002.idx", "seg-0003.idx"]

    # Read from seq=3 via .idx sidecar returns only seq 4 and 5.
    tail = cns_board.read_channel_messages(repo, "squad/S1", since_seq=3)
    assert [m["id"] for m in tail["messages"]] == ["M-3", "M-4"]
    assert tail["last_seq"] == 5

    # post_message and emit_card_event mirror into sharded channels without nested locks.
    pm = cns_board.post_message(
        repo, from_agent="w1", squad="S1", epic="EPIC_001", message="mirrored note"
    )
    assert pm["id"]
    sq_msgs = cns_board.read_channel_messages(repo, "squad/S1", since_seq=5)
    assert len(sq_msgs["messages"]) == 1
    assert sq_msgs["messages"][0]["message"] == "mirrored note"

    ev = cns_board.emit_card_event(
        repo, event="card_freed", epic="EPIC_001", card_id="C-1", status="todo"
    )
    ev_msgs = cns_board.read_channel_messages(repo, "events/EPIC_001")
    assert [m["id"] for m in ev_msgs["messages"]] == [ev["id"]]


def test_board_transport_spi_protocol_is_open_and_runtime_checkable(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "spi_proto")
    t = cns_board.BoardTransport(repo)
    assert isinstance(t, cns_board.BoardTransportSPI)

    class _CustomRelay:
        def on_presence_updated(self, record: dict) -> None:
            return None

        def on_message_posted(self, message: dict) -> None:
            return None

        def pull_remote(self):
            return {}, []

    assert isinstance(_CustomRelay(), cns_board.BoardTransportSPI)


def test_digest_priv06_scope_partition_and_redacted_escalation(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "digest_priv06")
    cns_board.init_sharded_channels(repo, channels=["epic/EPIC_066"])

    cns_board.append_channel_message(
        repo,
        "epic/EPIC_066",
        {
            "id": "PUB-1",
            "ts": "2026-12-27T02:10:00Z",
            "from_agent": "coord",
            "kind": "directive",
            "priority": "critical",
            "message": "Public rollout green",
            "scope_id": "public",
        },
        scope_id="public",
    )
    cns_board.append_channel_message(
        repo,
        "epic/EPIC_066",
        {
            "id": "PRIV-1",
            "ts": "2026-12-27T02:10:01Z",
            "from_agent": "sec",
            "kind": "escalation",
            "priority": "critical",
            "message": "ULTRA_SECRET_TOKEN_XYZ",
            "scope_id": "local_private",
        },
        scope_id="local_private",
    )
    cns_board.append_channel_message(
        repo,
        "epic/EPIC_066",
        {
            "id": "TEN-1",
            "ts": "2026-12-27T02:10:02Z",
            "from_agent": "beta",
            "kind": "escalation",
            "priority": "critical",
            "message": "TENANT_BETA_SECRET_DATA",
            "scope_id": "tenant:beta",
        },
        scope_id="tenant:beta",
    )

    pub_viewer = cns_storage.ViewerContext.create(viewer_id="pub", visible=frozenset({"public"}))
    dig_pub = cns_board_digest.generate_board_digest(
        repo,
        epic="EPIC_066",
        tier="area",
        viewer=pub_viewer,
        fmt="md",
    )
    rendered = dig_pub["rendered"]
    assert "Public rollout green" in rendered
    assert "ULTRA_SECRET_TOKEN_XYZ" not in rendered
    assert "TENANT_BETA_SECRET_DATA" not in rendered
    assert len(dig_pub["redacted_escalations"]) == 2
    assert {r["scope_id"] for r in dig_pub["redacted_escalations"]} == {"local_private", "tenant:beta"}
    # Cache stored under scope_hash dir.
    assert Path(dig_pub["cache_path"]).is_file()

    # Even a viewer with BOTH public & local_private asking for scope_id="public" must NOT mix private plaintext.
    wide_viewer = cns_storage.ViewerContext.create(
        viewer_id="wide", visible=frozenset({"public", "local_private", "tenant:beta"})
    )
    dig_wide_pub = cns_board_digest.generate_board_digest(
        repo,
        epic="EPIC_066",
        tier="domain",
        viewer=wide_viewer,
        scope_id="public",
        fmt="json",
    )
    assert "ULTRA_SECRET_TOKEN_XYZ" not in dig_wide_pub["rendered"]
    assert "TENANT_BETA_SECRET_DATA" not in dig_wide_pub["rendered"]
    assert dig_wide_pub["cache_path"] != dig_pub["cache_path"]

    # JSON format parses cleanly and respects cache_hit when use_cache=True.
    parsed = json.loads(dig_wide_pub["rendered"])
    assert parsed["budget_tokens"] == 16000
    cached = cns_board_digest.generate_board_digest(
        repo,
        epic="EPIC_066",
        tier="domain",
        viewer=wide_viewer,
        scope_id="public",
        use_cache=True,
    )
    assert cached["cache_hit"] is True


def test_coordination_tree_plan_and_scoped_orchestrator_tick(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "orch_tree")
    with pytest.raises(ValueError):
        cns_orchestrator.coordination_tree_plan(100, fan_in=3)
    with pytest.raises(ValueError):
        cns_orchestrator.coordination_tree_plan(100, fan_in=9)

    p1 = cns_orchestrator.coordination_tree_plan(6, fan_in=6)
    assert p1["tier_count"] == 1
    p4 = cns_orchestrator.coordination_tree_plan(1500, fan_in=6)
    assert p4["tier_count"] == 4
    assert p4["budgets"]["squad"]["total"] == 8000
    assert p4["budgets"]["area"]["total"] == 12000
    assert p4["budgets"]["domain"]["total"] == 16000
    assert p4["budgets"]["program"]["total"] == 24000
    p5 = cns_orchestrator.coordination_tree_plan(5000, fan_in=6)
    assert p5["tier_count"] == 5
    assert p5["budgets"]["worker"]["total"] == 4000

    # Solo default: zero overhead with scope & token budget echoed cleanly.
    tick_off = cns_orchestrator.orchestrator_tick(repo, scope="squad/S1")
    assert tick_off["enabled"] is False
    assert tick_off["zero_overhead"] is True
    assert tick_off["scope"] == "squad/S1"
    assert tick_off["token_budget"]["total"] == 8000

    with pytest.raises(ValueError):
        cns_orchestrator.parse_orchestrator_scope("badscope")
    with pytest.raises(ValueError):
        cns_orchestrator.parse_orchestrator_scope("squad/../root")


def test_root_human_escape_coalescing_human_only_and_anti_aba_cas(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "escape_coalesce")
    _write_repo_cfg(
        repo,
        "team:\n"
        "  mode: multi_user\n"
        "  leader: owner\n"
        "  members:\n"
        "    - handle: owner\n"
        "      uid: u-owner\n"
        "      role: leader\n"
        "    - handle: worker-1\n"
        "      uid: u-w1\n"
        "      role: member\n",
    )

    raw_escs = [
        {
            "action": "trust revoke",
            "reason": "  Suspect   Key  ",
            "source_scope": "public",
            "epic": "EPIC_1",
            "card_id": "C-1",
            "non_delegable_escape": True,
            "final_target": "root_human",
        },
        {
            "action": "trust revoke",
            "reason": "suspect key",
            "source_scope": "public",
            "epic": "EPIC_1",
            "card_id": "C-2",
            "non_delegable_escape": True,
            "final_target": "root_human",
        },
        {
            "action": "destructive_delete",
            "reason": "PRIVATE_ESCAPE_REASON",
            "source_scope": "local_private",
            "epic": "EPIC_PRIV",
            "card_id": "P-1",
            "non_delegable_escape": True,
            "final_target": "root_human",
        },
    ]

    coalesced = cns_orchestrator.coalesce_root_human_escapes(raw_escs)
    assert len(coalesced) == 2
    pub_env = next(e for e in coalesced if e["scope_id"] == "public")
    assert pub_env["affected_count"] == 2
    assert pub_env["resolved_by_type"] == "human"
    assert pub_env["authority_used"] == "escalate_and_wait"
    assert pub_env["non_delegable_escape"] is True

    cns_orchestrator._persist_coalesced_escapes(repo, coalesced)

    pub_viewer = cns_storage.ViewerContext.create(viewer_id="pub", visible=frozenset({"public"}))
    listed = cns_orchestrator.list_coalesced_escapes(repo, viewer=pub_viewer)
    assert len(listed["escapes"]) == 1
    assert len(listed["redacted_escalations"]) == 1
    assert "PRIVATE_ESCAPE_REASON" not in json.dumps(listed)
    cas = listed["cas"]

    # 100% human-only bypass: agent cannot decide a Root Human Escape.
    with pytest.raises(PermissionError):
        cns_orchestrator.decide_coalesced_escape(
            repo,
            envelope_key=pub_env["envelope_key"],
            decision="approve",
            actor="worker-1",
            actor_type="agent",
            expected_scope_epoch=cas["scope_epoch"],
            expected_visible_count=cas["visible_count"],
            expected_sorted_ids_sha256=cas["sorted_ids_sha256"],
            viewer=pub_viewer,
        )

    # Anti-ABA CAS mismatch raises EscapeCasConflictError (409).
    with pytest.raises(cns_orchestrator.EscapeCasConflictError) as exc_info:
        cns_orchestrator.decide_coalesced_escape(
            repo,
            envelope_key=pub_env["envelope_key"],
            decision="approve",
            actor="owner",
            actor_type="human",
            expected_scope_epoch=cas["scope_epoch"] + 99,
            expected_visible_count=cas["visible_count"],
            expected_sorted_ids_sha256=cas["sorted_ids_sha256"],
            viewer=pub_viewer,
        )
    assert exc_info.value.status_code == 409

    # Valid human leader approval with matching CAS succeeds.
    dec = cns_orchestrator.decide_coalesced_escape(
        repo,
        envelope_key=pub_env["envelope_key"],
        decision="approve",
        actor="owner",
        actor_type="human",
        reason="confirmed rotation",
        expected_scope_epoch=cas["scope_epoch"],
        expected_visible_count=cas["visible_count"],
        expected_sorted_ids_sha256=cas["sorted_ids_sha256"],
        viewer=pub_viewer,
    )
    assert dec["ok"] is True
    assert dec["escape"]["status"] == "approved"
    assert dec["escape"]["decided_by_type"] == "human"
