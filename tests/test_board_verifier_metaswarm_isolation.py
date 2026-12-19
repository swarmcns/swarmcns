"""Tests for EPIC_055_SUB S4-02:
- Scope-isolated .cns-board/ events, sentinels, and follow-ons behind ViewerContext
- Zero-overhead public compatibility + non-POSIX sqlite_local StoreRegistry routing
- Clearance-matched @verifier dispatch in skeptic_audit() and route_control_event()
- Scope-preserving route_escalation() direct bypass vs RedactedEscalation envelope
- Exhaustive 192-state verification of evaluate_scope_matched_dispatch_gate()
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_control_loops  # noqa: E402
import cns_followon  # noqa: E402
import cns_orchestrator  # noqa: E402
import cns_sentinel  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_git_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Test\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return repo


def _create_epic_with_card(
    repo: Path,
    *,
    epic_id: str,
    private_epic: bool = False,
    card_id: str = "S1-01",
    title: str = "Secret Feature Alpha",
    status: str = "done",
    scope_id: str | None = None,
    visibility: str | None = None,
) -> epic_mod.Epic:
    if private_epic:
        gi = repo / ".gitignore"
        existing = gi.read_text(encoding="utf-8") if gi.exists() else ""
        if "internal/private/" not in existing:
            gi.write_text(existing + "\ninternal/private/\n.cns-local/\n.cns-board/\n", encoding="utf-8")
        ep_root = repo / "internal" / "private" / "specs" / epic_id
        cfg_dir = repo / ".cns-local"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_path = repo / "cns" / "cns_repo_config.yaml"
        if not cfg_path.exists():
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(
                "repo_posture: public\n"
                "streams:\n"
                "  - id: private_work\n"
                "    private: true\n"
                "    specs_dir: internal/private/specs\n",
                encoding="utf-8",
            )
    else:
        ep_root = repo / "specs" / epic_id
    meta = ep_root / "_cns"
    work = meta / "work"
    work.mkdir(parents=True, exist_ok=True)
    (ep_root / f"{epic_id}_000_MASTER.md").write_text(f"# {epic_id}\n", encoding="utf-8")
    (meta / "STATE.md").write_text(f"# {epic_id} State\n", encoding="utf-8")
    (meta / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")

    extra_fm = []
    if scope_id is not None:
        extra_fm.append(f"scope_id: {scope_id}")
    if visibility is not None:
        extra_fm.append(f"visibility: {visibility}")
    extra_block = ("\n".join(extra_fm) + "\n") if extra_fm else ""
    (work / f"{card_id}.md").write_text(
        "---\n"
        f"id: {card_id}\n"
        f'title: "{title}"\n'
        "kind: task\n"
        "stage: S1\n"
        f"status: {status}\n"
        "owns_paths: [\"src/secret_mod.py\"]\n"
        "agent: worker-a\n"
        "writer_model_family: claude\n"
        f"{extra_block}"
        "---\n\n"
        f"# {card_id} — {title}\n\n"
        "## Scope\nImplement secret feature.\n\n"
        "## Acceptance\nAll checks pass.\n\n"
        "## Remaining\nnone\n",
        encoding="utf-8",
    )
    return epic_mod.load_epic(ep_root, repo_root=repo)


def _sqlite_registry(repo: Path, *, mount_id: str = "sec-sqlite", default_scope: str = "mount:alpha") -> cns_storage.StoreRegistry:
    reg = cns_storage.StoreRegistry.for_repo(repo)
    store = cns_storage_sqlite.SqliteLocalStore(
        mount_id=mount_id,
        repo_root=repo,
        default_scope=default_scope,
        in_memory=True,
    )
    reg.register_mount(mount_id, store, root_path=None, default_scope=default_scope)
    return reg


# ---------------------------------------------------------------------------
# 1. Board events & watch_board isolation (git_plain + sqlite_local)
# ---------------------------------------------------------------------------


def test_board_events_scope_isolation_git_plain_and_watch_no_wakeup_oracle(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)

    pub = cns_board.emit_card_event(
        repo, event="card_freed", epic="EPIC_001_PUB", card_id="P1-01", status="todo", source="release"
    )
    priv = cns_board.emit_card_event(
        repo, event="card_freed", epic="EPIC_999_PRV", card_id="X1-01", status="todo", source="release", private=True
    )
    m_alpha = cns_board.emit_card_event(
        repo, event="card_unblocked", epic="EPIC_010_ALP", card_id="A1-01", status="todo", scope_id="mount:alpha"
    )
    m_beta = cns_board.emit_card_event(
        repo, event="card_unblocked", epic="EPIC_020_BET", card_id="B1-01", status="todo", scope_id="mount:beta"
    )

    assert "scope_id" not in pub  # zero-overhead exact legacy public schema
    assert priv["scope_id"] == "local_private"
    assert m_alpha["scope_id"] == "mount:alpha"
    assert m_beta["scope_id"] == "mount:beta"

    # Public events.jsonl MUST NOT contain non-public events
    ev_path = cns_board._events_path(cns_board.board_dir(repo))
    raw_pub = ev_path.read_text(encoding="utf-8")
    assert "P1-01" in raw_pub
    assert "X1-01" not in raw_pub
    assert "A1-01" not in raw_pub
    assert "B1-01" not in raw_pub

    # Scoped file exists with 0o600 permissions
    scoped_files = list((cns_board.board_dir(repo) / "scopes").rglob("events.jsonl"))
    assert len(scoped_files) == 3
    if os.name != "nt":
        for sf in scoped_files:
            assert stat.S_IMODE(sf.stat().st_mode) == 0o600

    # Strict ViewerContext filtering
    v_pub = cns_storage.ViewerContext.public_only()
    v_alpha = cns_storage.ViewerContext.create(viewer_id="alpha", visible={"mount:alpha"})
    v_beta = cns_storage.ViewerContext.create(viewer_id="beta", visible={"mount:beta"})
    v_local = cns_storage.ViewerContext.local_cli()

    assert [e["card_id"] for e in cns_board.read_board_events(repo, viewer=v_pub)] == ["P1-01"]
    assert [e["card_id"] for e in cns_board.read_board_events(repo, viewer=v_alpha)] == ["A1-01"]
    assert [e["card_id"] for e in cns_board.read_board_events(repo, viewer=v_beta)] == ["B1-01"]
    assert {e["card_id"] for e in cns_board.read_board_events(repo, viewer=v_local)} == {"P1-01", "X1-01"}

    # watch_board: public watcher MUST NOT wake on local_private or mount:beta events (zero wakeup oracle)
    rc_pub, payload_pub = cns_board.watch_board(
        repo,
        agent="pub-watcher",
        wake_on_release=True,
        card_id="B1-01",
        timeout_seconds=0.05,
        poll_interval=0.01,
        viewer=v_pub,
    )
    assert rc_pub == 0 and payload_pub["status"] == "TIMEOUT"

    # watch_board: cleared mount:beta watcher wakes cleanly
    rc_beta, payload_beta = cns_board.watch_board(
        repo,
        agent="beta-watcher",
        wake_on_release=True,
        card_id="B1-01",
        timeout_seconds=0.2,
        poll_interval=0.01,
        viewer=v_beta,
    )
    assert rc_beta == 14 and payload_beta["card_id"] == "B1-01"


def test_board_events_sqlite_non_posix_isolation(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    reg = _sqlite_registry(repo, mount_id="sec-sqlite", default_scope="mount:alpha")

    cns_board.emit_card_event(
        repo, event="card_freed", epic="EPIC_SQL_A", card_id="SA-01", status="todo",
        scope_id="mount:alpha", registry=reg, mount_id="sec-sqlite",
    )
    cns_board.emit_card_event(
        repo, event="card_freed", epic="EPIC_SQL_B", card_id="SB-01", status="todo",
        scope_id="mount:beta", registry=reg, mount_id="sec-sqlite",
    )

    # Zero leakage onto POSIX .cns-board/
    assert not (cns_board.board_dir(repo) / "events.jsonl").exists()

    v_pub = cns_storage.ViewerContext.public_only()
    v_alpha = cns_storage.ViewerContext.create(viewer_id="alpha", visible={"mount:alpha"})
    v_beta = cns_storage.ViewerContext.create(viewer_id="beta", visible={"mount:beta"})

    assert cns_board.read_board_events(repo, viewer=v_pub, registry=reg) == []
    assert [e["card_id"] for e in cns_board.read_board_events(repo, viewer=v_alpha, registry=reg)] == ["SA-01"]
    assert [e["card_id"] for e in cns_board.read_board_events(repo, viewer=v_beta, registry=reg)] == ["SB-01"]

    rc_wake, payload_wake = cns_board.watch_board(
        repo,
        agent="alpha-sql",
        wake_on_release=True,
        card_id="SA-01",
        timeout_seconds=0.2,
        poll_interval=0.01,
        viewer=v_alpha,
        registry=reg,
    )
    assert rc_wake == 14 and payload_wake["card_id"] == "SA-01"


# ---------------------------------------------------------------------------
# 2. Sentinels isolation (git_plain + sqlite_local + auto-sentinel)
# ---------------------------------------------------------------------------


def test_sentinels_scope_isolation_and_no_public_broadcast(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    priv_ep = _create_epic_with_card(repo, epic_id="EPIC_999_PRV", private_epic=True, status="done")

    cns_sentinel.set_sentinel(repo, "pub-wave", status="READY", notes="Public release")
    cns_sentinel.set_sentinel(
        repo, "sec-alpha", status="BLOCKED", error_summary="Secret alpha key rotation",
        broadcast=True, scope_id="mount:alpha",
    )
    cns_sentinel.set_sentinel(
        repo, "sec-beta", status="PENDING", notes="Secret beta build", scope_id="mount:beta"
    )
    sync_res = cns_sentinel.sync_epic_auto_sentinel(repo, priv_ep.root, trigger="checkpoint")
    assert sync_res["ok"] is True
    assert sync_res["scope_id"] == "local_private"

    # Public sentinels dir contains ONLY pub-wave
    pub_files = sorted(p.name for p in cns_sentinel.sentinels_dir(repo).glob("*.json"))
    assert pub_files == ["pub-wave.json"]

    # Plaintext broadcast for non-public sentinel was suppressed on public board
    snap = cns_board.collect_board_snapshot(repo)
    assert not any("Secret alpha key rotation" in str(m.get("message") or "") for m in snap.get("messages") or [])

    v_pub = cns_storage.ViewerContext.public_only()
    v_alpha = cns_storage.ViewerContext.create(viewer_id="alpha", visible={"mount:alpha"})
    v_beta = cns_storage.ViewerContext.create(viewer_id="beta", visible={"mount:beta"})
    v_local = cns_storage.ViewerContext.local_cli()

    assert [s["slug"] for s in cns_sentinel.list_sentinels(repo, viewer=v_pub)] == ["pub-wave"]
    assert [s["slug"] for s in cns_sentinel.list_sentinels(repo, viewer=v_alpha)] == ["sec-alpha"]
    assert [s["slug"] for s in cns_sentinel.list_sentinels(repo, viewer=v_beta)] == ["sec-beta"]
    assert {s["slug"] for s in cns_sentinel.list_sentinels(repo, viewer=v_local)} == {"pub-wave", "epic_999_prv"}

    # sqlite_local non-POSIX isolation
    reg = _sqlite_registry(repo, mount_id="sent-sql", default_scope="tenant:acme")
    cns_sentinel.set_sentinel(
        repo, "acme-gate", status="READY", notes="Acme tenant ready",
        scope_id="tenant:acme", registry=reg, mount_id="sent-sql",
    )
    assert [s["slug"] for s in cns_sentinel.list_sentinels(repo, viewer=v_pub, registry=reg)] == ["pub-wave"]
    v_acme = cns_storage.ViewerContext.create(viewer_id="acme", visible={"tenant:acme"})
    assert [s["slug"] for s in cns_sentinel.list_sentinels(repo, viewer=v_acme, registry=reg)] == ["acme-gate"]


# ---------------------------------------------------------------------------
# 3. Follow-ons isolation (git_plain + sqlite_local + zero dedup oracle)
# ---------------------------------------------------------------------------


def test_followons_scope_isolation_and_zero_cross_scope_dedup(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)

    r_pub = cns_followon.add_followon(repo, kind="explicit", title="Public docs tweak")
    r_alpha = cns_followon.add_followon(
        repo, kind="explicit", title="Shared title", scope_id="mount:alpha"
    )
    r_beta = cns_followon.add_followon(
        repo, kind="explicit", title="Shared title", scope_id="mount:beta"
    )
    r_priv = cns_followon.add_followon(
        repo, kind="decision", title="Private pricing choice", visibility="local_private"
    )

    assert r_pub["deduplicated"] is False
    assert r_alpha["deduplicated"] is False
    assert r_beta["deduplicated"] is False  # zero cross-scope dedup oracle

    # Public followons.json contains ONLY public item
    pub_raw = (cns_board.board_dir(repo) / "followons.json").read_text(encoding="utf-8")
    assert "Public docs tweak" in pub_raw
    assert "Shared title" not in pub_raw
    assert "Private pricing choice" not in pub_raw

    v_pub = cns_storage.ViewerContext.public_only()
    v_alpha = cns_storage.ViewerContext.create(viewer_id="alpha", visible={"mount:alpha"})
    v_beta = cns_storage.ViewerContext.create(viewer_id="beta", visible={"mount:beta"})
    v_local = cns_storage.ViewerContext.local_cli()

    assert [f["title"] for f in cns_followon.list_followons(repo, viewer=v_pub)] == ["Public docs tweak"]
    assert [f["title"] for f in cns_followon.list_followons(repo, viewer=v_alpha)] == ["Shared title"]
    assert [f["scope_id"] for f in cns_followon.list_followons(repo, viewer=v_alpha)] == ["mount:alpha"]
    assert [f["scope_id"] for f in cns_followon.list_followons(repo, viewer=v_beta)] == ["mount:beta"]
    assert {f["title"] for f in cns_followon.list_followons(repo, viewer=v_local)} == {
        "Public docs tweak", "Private pricing choice"
    }
    assert cns_followon.get_followon(repo, r_priv["followon"]["id"], viewer=v_pub) is None
    assert cns_followon.get_followon(repo, r_priv["followon"]["id"], viewer=v_local) is not None

    # resolve_followon works on isolated local_private item
    resolved = cns_followon.resolve_followon(
        repo,
        r_priv["followon"]["id"],
        action="answer",
        answer="Keep tier pricing private",
        by="owner",
        record_decision=False,
        post_to_board=False,
    )
    assert resolved["ok"] is True
    assert resolved["followon"]["status"] == "answered"

    # sqlite_local non-POSIX isolation
    reg = _sqlite_registry(repo, mount_id="fo-sql", default_scope="tenant:zen")
    cns_followon.add_followon(
        repo, kind="bug", title="Zen tenant defect",
        scope_id="tenant:zen", registry=reg, mount_id="fo-sql",
    )
    assert [f["title"] for f in cns_followon.list_followons(repo, viewer=v_pub, registry=reg)] == ["Public docs tweak"]
    v_zen = cns_storage.ViewerContext.create(viewer_id="zen", visible={"tenant:zen"})
    assert [f["title"] for f in cns_followon.list_followons(repo, viewer=v_zen, registry=reg)] == ["Zen tenant defect"]


# ---------------------------------------------------------------------------
# 4. Clearance-matched @verifier dispatch (skeptic_audit + route_control_event)
# ---------------------------------------------------------------------------


def test_skeptic_audit_blocks_uncleared_verifier_without_leaking_card(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    ep = _create_epic_with_card(
        repo,
        epic_id="EPIC_055_SEC",
        card_id="S1-01",
        title="UltraConfidentialAcquisition",
        scope_id="mount:secret",
    )

    blocked = cns_orchestrator.skeptic_audit(
        repo,
        epic=ep.root,
        allow_solo=True,
        apply=False,
        verifier_clearance=["public", "repo_private"],
    )
    assert blocked["ok"] is False
    assert blocked["status"] == "blocked_no_cleared_verifier"
    assert blocked["audited_count"] == 0
    assert blocked["blocked_verifier_count"] == 1
    assert blocked["blocked_verifiers"][0]["reason"] == "blocked_no_cleared_verifier"
    assert blocked["blocked_verifiers"][0]["scope_id"] == "mount:secret"
    # Zero plaintext title leak in blocked record
    raw_blocked = json.dumps(blocked["blocked_verifiers"])
    assert "UltraConfidentialAcquisition" not in raw_blocked
    assert "S1-01" not in raw_blocked

    allowed = cns_orchestrator.skeptic_audit(
        repo,
        epic=ep.root,
        allow_solo=True,
        apply=False,
        verifier_clearance=["public", "mount:secret"],
    )
    assert allowed["ok"] is True
    assert allowed["status"] == "ok"
    assert allowed["audited_count"] == 1
    assert allowed["blocked_verifier_count"] == 0


def test_route_control_event_blocks_uncleared_verifier(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    denied = cns_control_loops.route_control_event(
        repo,
        event_kind="verifier_dispatch",
        actor="swarm_coordinator",
        target_epic="EPIC_055_SEC",
        card_id="S1-01",
        target_scope="mount:secret",
        verifier_clearance=["public"],
    )
    assert denied["decision"] == "blocked_no_cleared_verifier"
    assert denied["allowed"] is False
    assert denied["scope_gate"] == "blocked_no_cleared_verifier"

    permitted = cns_control_loops.route_control_event(
        repo,
        event_kind="verifier_dispatch",
        actor="swarm_coordinator",
        target_epic="EPIC_055_SEC",
        card_id="S1-01",
        target_scope="mount:secret",
        verifier_clearance=["public", "mount:secret"],
    )
    assert permitted["scope_gate"] == "allow_dispatch"
    assert permitted["decision"] != "blocked_no_cleared_verifier"


# ---------------------------------------------------------------------------
# 5. Scope-preserving route_escalation() + RedactedEscalation
# ---------------------------------------------------------------------------


def _write_orch_cfg(
    repo: Path,
    *,
    leader_type: str = "agent",
    escalation_target: str = "human",
    parent_repo: Path | None = None,
    clearance: list[str] | None = None,
) -> None:
    lines = [
        "orchestrator:",
        "  enabled: true",
        "  mode: autonomous",
        f"  leader_type: {leader_type}",
        f"  escalation_target: {escalation_target}",
        "  max_escalation_depth: 4",
        "  authority_matrix:",
        "    skeptic_spot_check: auto_decide",
    ]
    if parent_repo is not None:
        lines.append(f"  parent_repo: {parent_repo}")
    if clearance is not None:
        lines.append("  clearance: [" + ", ".join(clearance) + "]")
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_route_escalation_bypass_to_cleared_ancestor_and_redacted_summary(tmp_path: Path) -> None:
    grand = _init_git_repo(tmp_path, "grand")
    mid = _init_git_repo(tmp_path, "mid")
    child = _init_git_repo(tmp_path, "child")

    _write_orch_cfg(grand, leader_type="agent", escalation_target="human", clearance=["public", "mount:sec"])
    _write_orch_cfg(mid, leader_type="agent", escalation_target="parent_orchestrator", parent_repo=grand, clearance=["public"])
    _write_orch_cfg(child, leader_type="agent", escalation_target="parent_orchestrator", parent_repo=mid, clearance=["public", "mount:sec"])

    # (a) direct_routing_enabled=True bypasses uncleared mid directly to cleared grand
    res_bypass = cns_orchestrator.route_escalation(
        child,
        "skeptic_spot_check",
        reason="Top secret defect details",
        card_id="S1-09",
        epic="EPIC_999_SEC",
        details={"secret_key": "xyz"},
        source_scope="mount:sec",
        direct_routing_enabled=True,
    )
    assert res_bypass["source_scope"] == "mount:sec"
    assert res_bypass["resolved"] is True
    assert res_bypass["bypassed_intermediate_agents"] is True
    assert res_bypass["termination_reason"] == "bypassed_to_cleared_ancestor"
    assert res_bypass["parent_repo"] == str(grand.resolve())
    assert str(mid.resolve()) in res_bypass["bypassed_uncleared_parents"]

    # (b) direct_routing_enabled=False emits metadata-only RedactedEscalation (zero plaintext leak!)
    res_redacted = cns_orchestrator.route_escalation(
        child,
        "skeptic_spot_check",
        reason="Top secret defect details",
        card_id="S1-09",
        epic="EPIC_999_SEC",
        details={"secret_key": "xyz"},
        source_scope="mount:sec",
        direct_routing_enabled=False,
    )
    assert res_redacted["redacted"] is True
    assert res_redacted["resolved"] is False
    assert res_redacted["termination_reason"] == "forward_redacted_summary"
    assert res_redacted["reason"] == ""
    assert res_redacted["details"] == {}
    assert res_redacted["card_id"] is None
    assert res_redacted["epic"] is None
    env = res_redacted["redacted_escalation"]
    assert set(env.keys()) == {"escalation_id", "scope_id", "opaque_ref", "action_class"}
    assert env["scope_id"] == "mount:sec"
    assert env["action_class"] == "skeptic_spot_check"
    raw_redacted = json.dumps(res_redacted)
    assert "Top secret defect details" not in raw_redacted
    assert "S1-09" not in raw_redacted
    assert "EPIC_999_SEC" not in raw_redacted
    assert "secret_key" not in raw_redacted

    # (c) No cleared ancestor + direct_routing_enabled=True -> bypass straight to root_human
    _write_orch_cfg(grand, leader_type="agent", escalation_target="human", clearance=["public"])
    res_root = cns_orchestrator.route_escalation(
        child,
        "skeptic_spot_check",
        reason="No cleared ancestor test",
        source_scope="mount:sec",
        direct_routing_enabled=True,
    )
    assert res_root["final_target"] == "root_human"
    assert res_root["resolved"] is False
    assert res_root["bypassed_intermediate_agents"] is True
    assert res_root["termination_reason"] == "uncleared_parent_bypass_to_root_human"


# ---------------------------------------------------------------------------
# 6. Exhaustive 192-state decision matrix check
# ---------------------------------------------------------------------------


def test_evaluate_scope_matched_dispatch_gate_192_states() -> None:
    count = 0
    for tier in cns_orchestrator.SCOPE_MATCHED_TARGET_TIERS:
        for actor in cns_orchestrator.SCOPE_MATCHED_ACTOR_KINDS:
            for cleared in (False, True):
                for is_esc in (False, True):
                    for has_parent in (False, True):
                        for bypass in (False, True):
                            v = cns_orchestrator.evaluate_scope_matched_dispatch_gate(
                                tier, actor, cleared, is_esc, has_parent, bypass
                            )
                            count += 1
                            assert v in cns_orchestrator.SCOPE_MATCHED_VERDICTS
                            if is_esc:
                                assert v == "bypass_to_root_human"
                            elif actor == "verifier" and not cleared:
                                assert v == "blocked_no_cleared_verifier"
                            elif actor == "parent_orchestrator" and not cleared:
                                assert v != "allow_dispatch"
                                if not bypass:
                                    assert v == "forward_redacted_summary"
                                elif has_parent:
                                    assert v == "bypass_to_cleared_parent"
                                else:
                                    assert v == "bypass_to_root_human"
                            else:
                                assert v == "allow_dispatch"
    assert count == 192


def test_skeptic_audit_blocks_visibility_private_and_redacts_escalations(tmp_path: Path) -> None:
    """Finding #4: visibility: private / internal / inherited EPIC.md scope fail-closed & redacted escalations."""
    repo = _init_git_repo(tmp_path)
    ep = _create_epic_with_card(
        repo,
        epic_id="EPIC_055_PRIV",
        card_id="S1-01",
        title="PrivateBoardStrategy",
        status="done",
        visibility="private",
    )
    # Also add an unmarked card inside an epic whose EPIC.md declares scope_id: mount:alpha
    ep_mt = _create_epic_with_card(
        repo,
        epic_id="EPIC_055_MT",
        card_id="M1-01",
        title="MountInheritedSecret",
        status="done",
    )
    (ep_mt.eos / "EPIC.md").write_text(
        "---\nid: EPIC_055_MT\ntitle: Mount Epic\nstatus: active\nscope_id: mount:alpha\n---\n\n# MT\n",
        encoding="utf-8",
    )

    res_priv = cns_orchestrator.skeptic_audit(
        repo,
        epic=ep.root,
        allow_solo=True,
        apply=True,
        verifier_clearance=["public"],
    )
    assert res_priv["ok"] is False
    assert res_priv["status"] == "blocked_no_cleared_verifier"
    assert res_priv["audited_count"] == 0
    assert res_priv["blocked_verifier_count"] == 1
    assert res_priv["blocked_verifiers"][0]["scope_id"] == "local_private"
    # Escalations returned to uncleared caller MUST be redacted (no raw card_id / epic / title / details)
    assert len(res_priv["escalations"]) == 1
    esc = res_priv["escalations"][0]
    assert esc["redacted"] is True
    assert esc["card_id"] is None
    assert esc["epic"] is None
    assert esc["details"] == {}
    raw_esc = json.dumps(res_priv["escalations"])
    assert "S1-01" not in raw_esc
    assert "EPIC_055_PRIV" not in raw_esc
    assert "PrivateBoardStrategy" not in raw_esc

    # visibility: internal also fails closed to local_private
    (ep.eos / "work" / "S1-01.md").write_text(
        (ep.eos / "work" / "S1-01.md").read_text(encoding="utf-8").replace("visibility: private", "visibility: internal"),
        encoding="utf-8",
    )
    card_internal = epic_mod.parse_card(ep.eos / "work" / "S1-01.md")
    assert cns_orchestrator._resolve_card_scope_id(repo, ep, card_internal) == "local_private"

    # Unmarked card inherits enclosing EPIC.md scope_id: mount:alpha
    res_mt = cns_orchestrator.skeptic_audit(
        repo,
        epic=ep_mt.root,
        allow_solo=True,
        apply=True,
        verifier_clearance=["public", "local_private"],
    )
    assert res_mt["ok"] is False
    assert res_mt["blocked_verifier_count"] == 1
    assert res_mt["blocked_verifiers"][0]["scope_id"] == "mount:alpha"
    assert "M1-01" not in json.dumps(res_mt["escalations"])
    assert "EPIC_055_MT" not in json.dumps(res_mt["escalations"])


def test_wake_events_scope_routing_and_watch_per_scope_cursors(tmp_path: Path) -> None:
    """Finding #5: epic.py wake emitters forward scope_id & watch_board uses per-scope seq cursors."""
    repo = _init_git_repo(tmp_path)
    ep = _create_epic_with_card(
        repo,
        epic_id="EPIC_055_WAKE",
        card_id="W1-01",
        title="Repo Private Wake",
        status="in_progress",
        visibility="repo_private",
    )
    # Seed 5 public events so public max seq (5) > first scoped event seq (1)
    for idx in range(5):
        cns_board.emit_card_event(
            repo, event="card_freed", epic="EPIC_001_PUB", card_id=f"P-{idx}", status="todo", source="release"
        )

    # Emit wake event through epic._emit_wake_events_best_effort for a repo_private card
    # (and verify EPIC.md scope_id inheritance for an unmarked card in mount:alpha)
    epic_mod._emit_wake_events_best_effort(
        repo,
        ep,
        freed_card={"card_id": "W1-01", "status": "todo", "claim_epoch": 1, "private": True, "scope_id": "repo_private"},
        source="release",
    )
    pub_raw = cns_board._events_path(cns_board.board_dir(repo)).read_text(encoding="utf-8")
    assert "W1-01" not in pub_raw

    v_pub = cns_storage.ViewerContext.public_only()
    pub_read = cns_board.read_board_events(repo, viewer=v_pub)
    assert len(pub_read) == 5
    assert all(e["card_id"].startswith("P-") for e in pub_read)
    # Note: GitPlainStore clamps `.cns-board/` non-isolated scopes to `local_private`,
    # so local_cli sees the repo_private event with its preserved `scope_id="repo_private"`
    # while public-only viewers never see it.
    v_local = cns_storage.ViewerContext.local_cli()
    rp_events = [e for e in cns_board.read_board_events(repo, viewer=v_local) if e["card_id"] == "W1-01"]
    assert len(rp_events) == 1
    assert rp_events[0]["scope_id"] == "repo_private"
    assert rp_events[0]["seq"] == 1  # strictly less than public max seq (5)

    # Verify per-scope baseline cursor matching does NOT drop scoped seq=1 when public max seq=5
    matched = cns_board._match_release_events(
        cns_board.read_board_events(repo, viewer=v_local),
        min_seq_by_scope={"public": 5},
    )
    assert [e["card_id"] for e in matched] == ["W1-01"]

    # Local CLI watch_board (viewer=None) observes scoped local_private wake event with seq=1 < public seq=5
    priv_ep = _create_epic_with_card(
        repo,
        epic_id="EPIC_055_LPRV",
        private_epic=True,
        card_id="L1-01",
        status="in_progress",
    )
    import threading
    import time

    def _emit_later() -> None:
        time.sleep(0.05)
        epic_mod._emit_wake_events_best_effort(
            repo,
            priv_ep,
            freed_card={"card_id": "L1-01", "status": "todo", "claim_epoch": 1},
            source="release",
        )

    t = threading.Thread(target=_emit_later, daemon=True)
    t.start()
    rc_watch, payload_watch = cns_board.watch_board(
        repo,
        agent="cli-watcher",
        wake_on_release=True,
        timeout_seconds=1.0,
        poll_interval=0.02,
    )
    t.join(timeout=2.0)
    assert rc_watch == 14, payload_watch
    assert payload_watch["card_id"] == "L1-01"
    assert payload_watch["latest_event"]["scope_id"] == "local_private"
    assert payload_watch["latest_event"]["seq"] == 1
