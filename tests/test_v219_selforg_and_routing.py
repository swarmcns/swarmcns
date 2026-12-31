"""Unit, security, concurrency, and seeded chaos tests for EPIC_077_EXT S1-01.

Covers:
  - framework/cns_selforg.py (4-mode neutral self-org, 0o600 registries, flock,
    PRIV-06 presence/handoffs, Mode 3 duplicate-coordinator fail-closed gate)
  - framework/cns_ambient.py (inspect_peer_ambient_readonly, check_pre_action_route)
  - framework/cns_top.py (portfolio auto-register/forget/presence helpers & abs_path)
  - scripts/install_global.py (SharedRuntimeLock + sibling busy guard + --force)
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import itertools
import json
import os
import random
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cns_ambient  # noqa: E402
import cns_board  # noqa: E402
import cns_cross_repo  # noqa: E402
import cns_selforg  # noqa: E402
import cns_top  # noqa: E402
import install_global  # noqa: E402


def _make_repo(base: Path, name: str, *, posture: str = "public", deps: list[str] | None = None) -> Path:
    repo = base / name
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg_lines = [
        "privacy:",
        f"  repo_posture: {posture}",
    ]
    if deps:
        cfg_lines.append("cross_repo:")
        cfg_lines.append("  depends_on:")
        for d in deps:
            cfg_lines.append(f"    - {d}")
    (repo / "cns" / "cns_repo_config.yaml").write_text("\n".join(cfg_lines) + "\n", encoding="utf-8")
    return repo


# ---------------------------------------------------------------------------
# 1. Static neutrality & zero-network invariants
# ---------------------------------------------------------------------------


def test_selforg_module_has_zero_network_subprocess_or_delete_calls() -> None:
    src_path = FRAMEWORK_DIR / "cns_selforg.py"
    src = src_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(src_path))

    forbidden_modules = {
        "socket",
        "urllib",
        "http",
        "ssl",
        "requests",
        "httpx",
        "subprocess",
        "shutil",
        "sqlite3",
    }
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".", 1)[0])
    assert not (imported & forbidden_modules), f"Forbidden imports in cns_selforg.py: {imported & forbidden_modules}"

    forbidden_calls = {"eval", "exec", "unlink", "remove", "rmtree", "system", "popen"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in forbidden_calls:
                pytest.fail(f"Forbidden call {node.func.id}() at line {node.lineno}")
            if isinstance(node.func, ast.Attribute) and node.func.attr in forbidden_calls:
                pytest.fail(f"Forbidden call .{node.func.attr}() at line {node.lineno}")

    lower_src = src.lower()
    for bad in ("atc-coordinator", "nova-repos-atc", "novaslist", "mindcorp", "/users/nova"):
        assert bad not in lower_src, f"Non-neutral marker {bad!r} found in cns_selforg.py"


# ---------------------------------------------------------------------------
# 2. Exhaustive pure deterministic decision matrices (Lean 4 export-ready)
# ---------------------------------------------------------------------------


def test_evaluate_selforg_coordinator_gate_all_32_states() -> None:
    results = []
    for combo in itertools.product((False, True), repeat=5):
        repo_gt1, has_coord, overlap, busy, force = combo
        allowed, action, reason = cns_selforg.evaluate_selforg_coordinator_gate(
            repo_count_gt_one=repo_gt1,
            has_registered_coordinator=has_coord,
            has_overlapping_live_coordinator=overlap,
            sibling_runtime_busy=busy,
            force_override=force,
        )
        assert isinstance(allowed, bool)
        assert action in cns_selforg.SELFORG_GATE_ACTIONS
        assert isinstance(reason, str) and reason
        if overlap:
            # Mode 3 is ALWAYS fail-closed, even under force_override.
            assert allowed is False
            assert action == "deny_duplicate_coordinator_conflict"
            assert reason == cns_selforg.ERR_DUPLICATE_COORDINATOR_CONFLICT
        elif busy and not force:
            assert allowed is False
            assert action == "deny_sibling_runtime_busy"
            assert reason == cns_selforg.ERR_SHARED_RUNTIME_BUSY
        elif busy and force:
            assert allowed is True
            assert action == "allow_force_override"
        elif has_coord:
            assert allowed is True
            assert action == "mode_2_fleet_coordinator"
        elif repo_gt1:
            assert allowed is True
            assert action == "mode_1_cooperative_peer"
        else:
            assert allowed is True
            assert action == "mode_0_solo"
        results.append((combo, allowed, action, reason))
    assert len(results) == 32


def test_evaluate_pre_action_route_verdict_all_16_states() -> None:
    seen_verdicts: set[str] = set()
    for target_cur, active, late, has_coord in itertools.product((False, True), repeat=4):
        verdict, touch_ok, reason = cns_selforg.evaluate_pre_action_route_verdict(
            target_is_current_repo=target_cur,
            sibling_swarm_active=active,
            active_stage_is_late_or_verifying=late,
            has_fleet_coordinator=has_coord,
        )
        assert verdict in cns_selforg.PRE_ACTION_ROUTE_VERDICTS
        assert isinstance(touch_ok, bool)
        assert isinstance(reason, str) and reason
        seen_verdicts.add(verdict)
        if verdict == "EXECUTE_HERE":
            assert touch_ok is True
            assert target_cur is True and active is False
        else:
            assert touch_ok is False
        if not target_cur:
            assert verdict == "ROUTE_CROSS_REPO"
        elif active and late:
            assert verdict == "CHAIN_SENTINEL_BEHIND"
        elif active and not late:
            assert verdict == "PROPOSE_BUNDLE_TO_ACTIVE"
    assert seen_verdicts == set(cns_selforg.PRE_ACTION_ROUTE_VERDICTS)


# ---------------------------------------------------------------------------
# 3. Mode 0 / Mode 1 portfolio auto-register, 0o600, opt-out & forget
# ---------------------------------------------------------------------------


def test_portfolio_auto_register_symlink_collision_optout_and_forget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ghome = tmp_path / "global_cns"
    repo_a = _make_repo(tmp_path / "ws1", "alpha", posture="public", deps=["beta"])
    repo_b = _make_repo(tmp_path / "ws2", "alpha", posture="private_team")
    sym_a = tmp_path / "alpha_link"
    sym_a.symlink_to(repo_a)

    # Opt-out honors CNS_NO_PORTFOLIO_REGISTER=1
    monkeypatch.setenv("CNS_NO_PORTFOLIO_REGISTER", "1")
    skipped = cns_selforg.auto_register_repo(repo_a, global_home=ghome)
    assert skipped["ok"] is True
    assert skipped["skipped"] is True
    assert not (ghome / "portfolio.yaml").exists()
    monkeypatch.delenv("CNS_NO_PORTFOLIO_REGISTER", raising=False)

    # Register repo A -> Mode 0 Solo
    res_a = cns_selforg.auto_register_repo(repo_a, global_home=ghome, now_ts=1700000000.0)
    assert res_a["ok"] is True
    assert res_a["mode"] == 0
    assert res_a["mode_name"] == "solo"
    assert res_a["entry"]["slug"] == "alpha"
    assert res_a["entry"]["posture"] == "public"
    assert res_a["entry"]["detected_deps"] == ["beta"]
    assert res_a["entry"]["abs_path"] == str(repo_a.resolve())
    assert res_a["entry"]["path"] == str(repo_a.resolve())

    pf_path = ghome / "portfolio.yaml"
    assert pf_path.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(pf_path.stat().st_mode) == 0o600

    # Re-registering via symlink updates in place (no duplicate)
    res_sym = cns_top.auto_register_portfolio_repo(sym_a, global_home=ghome)
    assert res_sym["ok"] is True
    assert res_sym["repo_count"] == 1
    assert res_sym["entry"]["abs_path"] == str(repo_a.resolve())

    # Second repo with same directory name gets suffixed unique slug -> Mode 1 Cooperative Peer
    res_b = cns_selforg.auto_register_repo(repo_b, global_home=ghome, now_ts=1700000010.0)
    assert res_b["ok"] is True
    assert res_b["mode"] == 1
    assert res_b["mode_name"] == "cooperative_peer"
    assert res_b["repo_count"] == 2
    assert res_b["entry"]["slug"] == "alpha-2"
    assert res_b["entry"]["posture"] == "private_team"

    # Cross-reader compatibility: cns_cross_repo loads portfolio.yaml strictly
    xreg = cns_cross_repo.load_user_repo_registry(pf_path, strict_permissions=True)
    assert xreg["ok"] is True
    assert set(xreg["repos"].keys()) == {"alpha", "alpha-2"}

    # Forget removes entry cleanly without touching repo files
    fg = cns_top.forget_portfolio_repo("alpha-2", global_home=ghome)
    assert fg["ok"] is True and fg["removed"] is True and fg["remaining_count"] == 1
    assert repo_b.is_dir()

    # After forgetting back to 1 repo, discover_portfolio_repos sees only repo_a
    # Note: cns_top.discover_portfolio_repos expects global_home to be parent of .cns
    gh_parent = tmp_path / "home_parent"
    cns_dir = gh_parent / ".cns"
    cns_selforg.auto_register_repo(repo_a, global_home=cns_dir)
    found = cns_top.discover_portfolio_repos(global_home=gh_parent)
    assert repo_a.resolve() in found


# ---------------------------------------------------------------------------
# 4. Read-only PRIV-06-safe cooperative peer presence
# ---------------------------------------------------------------------------


def test_collect_portfolio_presence_is_readonly_and_priv06_safe(tmp_path: Path) -> None:
    ghome = tmp_path / "global_cns"
    pub_repo = _make_repo(tmp_path, "pub-repo", posture="public")
    priv_repo = _make_repo(tmp_path, "priv-repo", posture="local_only")
    now = time.time()

    cns_selforg.auto_register_repo(pub_repo, global_home=ghome, now_ts=now)
    cns_selforg.auto_register_repo(priv_repo, global_home=ghome, now_ts=now)

    # Create active lease + session in private repo (with private path)
    cns_ambient.acquire_ambient_lease(
        priv_repo,
        session_id="sess-priv",
        agent="w-priv",
        paths=[".cns-local/secret_plan.md"],
        intent="editing private roadmap",
        ttl_seconds=600,
        now_ts=now,
    )
    cns_board.post_message(
        priv_repo,
        from_agent="w-priv",
        message="working",
        epic="EPIC_SECRET_001",
        card="S1-01",
        presence_status="active",
        allow_offline=True,
        update_presence=True,
    )

    pres = cns_top.collect_portfolio_presence(
        global_home=ghome,
        current_repo=pub_repo,
        now_ts=now,
    )
    assert pres["ok"] is True
    assert pres["mode"] == 1
    assert pres["repo_count"] == 2
    assert pres["busy_repo_count"] == 1

    by_slug = {r["slug"]: r for r in pres["repos"]}
    assert by_slug["pub-repo"]["status"] == "idle"
    assert by_slug["pub-repo"]["runtime_busy"] is False
    assert by_slug["priv-repo"]["runtime_busy"] is True
    assert by_slug["priv-repo"]["posture_redacted"] is True
    assert "abs_path" not in by_slug["priv-repo"]

    serialized = json.dumps(pres)
    assert "secret_plan.md" not in serialized
    assert "EPIC_SECRET_001" not in serialized
    assert str(priv_repo.resolve()) not in serialized


# ---------------------------------------------------------------------------
# 5. SharedRuntimeLock & install_global.py busy guard
# ---------------------------------------------------------------------------


def test_shared_runtime_lock_mutual_exclusion(tmp_path: Path) -> None:
    ghome = tmp_path / "global_cns"
    lock1 = cns_selforg.SharedRuntimeLock(global_home=ghome, holder="first")
    lock2 = cns_selforg.SharedRuntimeLock(global_home=ghome, holder="second", timeout_seconds=0.0)
    with lock1:
        assert lock2.is_locked() is True
        with pytest.raises(cns_selforg.SharedRuntimeLockError) as exc_info:
            lock2.acquire()
        assert exc_info.value.reason_code == cns_selforg.ERR_SHARED_RUNTIME_BUSY
    assert lock2.is_locked() is False
    with lock2:
        assert lock2.is_locked() is True


def test_install_global_blocks_when_sibling_busy_and_allows_force(tmp_path: Path) -> None:
    prefix = tmp_path / "global_cns"
    # Initial install on empty prefix succeeds cleanly
    initial = install_global.install_global_cns(prefix)
    assert (initial["trusted_dir"] / "OFFICIAL_MANIFEST.json").is_file()
    old_manifest = (initial["trusted_dir"] / "OFFICIAL_MANIFEST.json").read_text(encoding="utf-8")

    # Register a sibling repo with a live editing lease
    sibling = _make_repo(tmp_path, "sibling-busy", posture="public")
    caller = _make_repo(tmp_path, "caller-repo", posture="public")
    now = time.time()
    cns_selforg.auto_register_repo(sibling, global_home=prefix, now_ts=now)
    cns_selforg.auto_register_repo(caller, global_home=prefix, now_ts=now)
    cns_ambient.acquire_ambient_lease(
        sibling,
        session_id="sess-sib",
        agent="w-sib",
        paths=["src/app.py"],
        ttl_seconds=600,
        now_ts=now,
    )

    # Upgrade blocked fail-closed when sibling is busy
    with pytest.raises(cns_selforg.SharedRuntimeLockError) as exc_info:
        install_global.install_global_cns(prefix, upgrade=True, exclude_repo=caller)
    assert exc_info.value.reason_code == cns_selforg.ERR_SHARED_RUNTIME_BUSY
    assert any(r["slug"] == "sibling-busy" for r in exc_info.value.busy_repos)
    assert (initial["trusted_dir"] / "OFFICIAL_MANIFEST.json").read_text(encoding="utf-8") == old_manifest

    # CLI exits non-zero with structured JSON
    rc = install_global.main(
        ["--prefix", str(prefix), "--upgrade", "--repo", str(caller), "--no-global-audit", "--no-restart-service", "--json"]
    )
    assert rc == 2

    # Explicit --force overrides sibling busy check
    forced = install_global.install_global_cns(prefix, upgrade=True, force=True, exclude_repo=caller)
    assert (forced["trusted_dir"] / "OFFICIAL_MANIFEST.json").is_file()


# ---------------------------------------------------------------------------
# 6. Posture-safe peer board handoff
# ---------------------------------------------------------------------------


def test_peer_board_handoff_enforces_priv06(tmp_path: Path) -> None:
    ghome = tmp_path / "global_cns"
    priv = _make_repo(tmp_path, "priv-src", posture="local_only")
    pub = _make_repo(tmp_path, "pub-dst", posture="public")
    cns_selforg.auto_register_repo(priv, global_home=ghome)
    cns_selforg.auto_register_repo(pub, global_home=ghome)

    # Blocked: private path marker going local_only -> public
    blocked_path = cns_selforg.peer_board_handoff(
        priv,
        "pub-dst",
        from_agent="w-priv",
        summary="Please review .cns-local/internal_notes.md",
        global_home=ghome,
    )
    assert blocked_path["ok"] is False
    assert blocked_path["reason_code"] == cns_selforg.ERR_PRIV06_HANDOFF_BLOCKED

    # Blocked: secret token regardless of posture
    blocked_secret = cns_selforg.peer_board_handoff(
        pub,
        "priv-src",
        from_agent="w-pub",
        summary="token is sk-1234567890abcdef1234567890abcdef",
        global_home=ghome,
    )
    assert blocked_secret["ok"] is False
    assert blocked_secret["reason_code"] == cns_selforg.ERR_PRIV06_HANDOFF_BLOCKED

    # Blocked: PII email going local_only -> public
    blocked_pii = cns_selforg.peer_board_handoff(
        priv,
        "pub-dst",
        from_agent="w-priv",
        summary="contact alice@example.com for details",
        global_home=ghome,
    )
    assert blocked_pii["ok"] is False
    assert blocked_pii["reason_code"] == cns_selforg.ERR_PRIV06_HANDOFF_BLOCKED

    # Allowed: clean metadata-only handoff (epic clamped when crossing to more public)
    ok_res = cns_selforg.peer_board_handoff(
        priv,
        "pub-dst",
        from_agent="w-priv",
        summary="Shared CLI contract updated for v2.19; please verify consumer tests.",
        epic="EPIC_INTERNAL",
        global_home=ghome,
    )
    assert ok_res["ok"] is True
    assert ok_res["posture_clamped"] is True
    assert ok_res["message_id"]

    # Unknown slug fails loudly
    missing = cns_selforg.peer_board_handoff(
        pub,
        "nonexistent-repo",
        from_agent="w-pub",
        summary="hello",
        global_home=ghome,
    )
    assert missing["ok"] is False
    assert missing["reason_code"] == cns_selforg.ERR_TARGET_REPO_NOT_FOUND


# ---------------------------------------------------------------------------
# 7. Mode 2 / Mode 3 fleet coordinator registry & duplicate conflict
# ---------------------------------------------------------------------------


def test_fleet_coordinator_disjoint_allowed_and_overlap_fails_closed(tmp_path: Path) -> None:
    ghome = tmp_path / "global_cns"
    now = time.time()
    pid = os.getpid()

    # Coordinator A claims personal repos -> Mode 2
    reg_a = cns_selforg.register_fleet_coordinator(
        "coord-personal",
        board_dir=tmp_path / "board-a",
        scopes=["personal-a", "personal-b"],
        pid=pid,
        ttl_seconds=3600,
        global_home=ghome,
        now_ts=now,
    )
    assert reg_a["ok"] is True
    assert reg_a["mode"] == 2
    owners_path = ghome / "fleet_owners.json"
    if os.name != "nt":
        assert stat.S_IMODE(owners_path.stat().st_mode) == 0o600

    # Coordinator B claims strictly disjoint work repos -> allowed!
    reg_b = cns_selforg.register_fleet_coordinator(
        "coord-work",
        board_dir=tmp_path / "board-b",
        scopes=["work-c"],
        pid=pid,
        ttl_seconds=3600,
        global_home=ghome,
        now_ts=now,
    )
    assert reg_b["ok"] is True
    assert reg_b["active_count"] == 2

    # Coordinator C overlaps "work-c" -> Mode 3 ERR_DUPLICATE_COORDINATOR_CONFLICT
    reg_c = cns_selforg.register_fleet_coordinator(
        "coord-dup",
        board_dir=tmp_path / "board-c",
        scopes=["work-c", "work-d"],
        pid=pid,
        ttl_seconds=3600,
        global_home=ghome,
        now_ts=now,
    )
    assert reg_c["ok"] is False
    assert reg_c["mode"] == 3
    assert reg_c["reason_code"] == cns_selforg.ERR_DUPLICATE_COORDINATOR_CONFLICT
    assert reg_c["overlapping_scopes"] == ["work-c"]

    # Wildcard coordinator overlaps live coordinators -> blocked!
    reg_wild = cns_selforg.register_fleet_coordinator(
        "coord-wild",
        board_dir=tmp_path / "board-w",
        scopes=["*"],
        pid=pid,
        ttl_seconds=3600,
        global_home=ghome,
        now_ts=now,
    )
    assert reg_wild["ok"] is False
    assert reg_wild["reason_code"] == cns_selforg.ERR_DUPLICATE_COORDINATOR_CONFLICT

    # Same coordinator renewing itself is allowed
    renew_b = cns_selforg.register_fleet_coordinator(
        "coord-work",
        board_dir=tmp_path / "board-b",
        scopes=["work-c", "work-e"],
        pid=pid,
        ttl_seconds=3600,
        global_home=ghome,
        now_ts=now + 10,
    )
    assert renew_b["ok"] is True

    # Stale (dead PID or expired TTL) coordinator does NOT block registration
    stale_doc = {
        "schema_version": 1,
        "coordinators": [
            {
                "coordinator_id": "dead-coord",
                "board_dir": str(tmp_path / "board-dead"),
                "scopes": ["legacy-repo"],
                "pid": 99999999,
                "started_at": "2020-01-01T00:00:00Z",
                "started_ts": now - 100,
                "ttl_seconds": 3600,
                "expires_at_ts": now + 3500,
            },
            {
                "coordinator_id": "expired-coord",
                "board_dir": str(tmp_path / "board-exp"),
                "scopes": ["old-repo"],
                "pid": pid,
                "started_at": "2020-01-01T00:00:00Z",
                "started_ts": now - 7200,
                "ttl_seconds": 60,
                "expires_at_ts": now - 10,
            },
        ],
    }
    owners_path.write_text(json.dumps(stale_doc, indent=2), encoding="utf-8")
    if os.name != "nt":
        os.chmod(owners_path, 0o600)

    takeover = cns_selforg.register_fleet_coordinator(
        "fresh-coord",
        board_dir=tmp_path / "board-fresh",
        scopes=["legacy-repo", "old-repo"],
        pid=pid,
        ttl_seconds=3600,
        global_home=ghome,
        now_ts=now,
    )
    assert takeover["ok"] is True

    # Hand-injected overlapping live entries surface as Mode 3 in status()
    conflict_doc = {
        "schema_version": 1,
        "coordinators": [
            {
                "coordinator_id": "c1",
                "board_dir": str(tmp_path / "b1"),
                "scopes": ["shared"],
                "pid": pid,
                "expires_at_ts": now + 3600,
            },
            {
                "coordinator_id": "c2",
                "board_dir": str(tmp_path / "b2"),
                "scopes": ["shared"],
                "pid": pid,
                "expires_at_ts": now + 3600,
            },
        ],
    }
    owners_path.write_text(json.dumps(conflict_doc, indent=2), encoding="utf-8")
    st = cns_selforg.fleet_coordinator_status(repo_slug="shared", global_home=ghome, now_ts=now)
    assert st["ok"] is False
    assert st["mode"] == 3
    assert st["reason_code"] == cns_selforg.ERR_DUPLICATE_COORDINATOR_CONFLICT

    # Unregister removes cleanly
    unreg = cns_selforg.unregister_fleet_coordinator("c1", global_home=ghome)
    assert unreg["ok"] is True and unreg["removed"] is True and unreg["remaining_count"] == 1
    st2 = cns_selforg.fleet_coordinator_status(repo_slug="shared", global_home=ghome, now_ts=now)
    assert st2["ok"] is True and st2["mode"] == 2


# ---------------------------------------------------------------------------
# 8. Pre-action routing & CLI handler smoke checks
# ---------------------------------------------------------------------------


def test_pre_action_routing_all_four_verdicts_and_cli_handlers(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ghome = tmp_path / "global_cns"
    repo_cur = _make_repo(tmp_path, "cur-repo", posture="public")
    repo_other = _make_repo(tmp_path, "other-repo", posture="public")
    now = time.time()
    cns_selforg.auto_register_repo(repo_cur, global_home=ghome, now_ts=now)
    cns_selforg.auto_register_repo(repo_other, global_home=ghome, now_ts=now)

    # 1. Idle current repo -> EXECUTE_HERE
    r1 = cns_ambient.check_pre_action_route(repo_cur, global_home=ghome, now_ts=now)
    assert r1["verdict"] == "EXECUTE_HERE"
    assert r1["touch_files_allowed"] is True

    # 2. Active early-stage sibling -> PROPOSE_BUNDLE_TO_ACTIVE
    cns_ambient.acquire_ambient_lease(
        repo_cur,
        session_id="sess-early",
        agent="w-builder",
        paths=["src/mod.py"],
        intent="implementing initial feature S1",
        ttl_seconds=600,
        now_ts=now,
    )
    r2 = cns_ambient.check_pre_action_route(
        repo_cur,
        session_id="sess-new",
        global_home=ghome,
        now_ts=now,
    )
    assert r2["verdict"] == "PROPOSE_BUNDLE_TO_ACTIVE"
    assert r2["touch_files_allowed"] is False

    # 3. Active late/verifying sibling -> CHAIN_SENTINEL_BEHIND
    r3 = cns_ambient.check_pre_action_route(
        repo_cur,
        session_id="sess-new",
        stage_hint="verifying",
        global_home=ghome,
        now_ts=now,
    )
    assert r3["verdict"] == "CHAIN_SENTINEL_BEHIND"
    assert r3["touch_files_allowed"] is False

    # 4. Target != current repo (no coordinator) -> ROUTE_CROSS_REPO with readonly peer ambient
    cns_ambient.acquire_ambient_lease(
        repo_other,
        session_id="sess-other",
        agent="w-other",
        paths=["lib/core.py"],
        intent="verifying release gate",
        ttl_seconds=600,
        now_ts=now,
    )
    r4 = cns_ambient.check_pre_action_route(
        repo_cur,
        target_slug="other-repo",
        global_home=ghome,
        now_ts=now,
    )
    assert r4["verdict"] == "ROUTE_CROSS_REPO"
    assert r4["touch_files_allowed"] is False
    assert r4["reason_code"] == "route_cross_repo_peer_check"
    assert r4["peer_ambient_summary"]["busy"] is True
    assert "verifying" in r4["peer_ambient_summary"]["active_stages"]

    # With coordinator covering other-repo -> route_via_fleet_coordinator
    cns_selforg.register_fleet_coordinator(
        "coord-main",
        board_dir=tmp_path / "coord-board",
        scopes=["other-repo"],
        pid=os.getpid(),
        ttl_seconds=3600,
        global_home=ghome,
        now_ts=now,
    )
    r5 = cns_selforg.route_pre_action(
        repo_cur,
        target_slug="other-repo",
        global_home=ghome,
        now_ts=now,
    )
    assert r5["verdict"] == "ROUTE_CROSS_REPO"
    assert r5["reason_code"] == "route_via_fleet_coordinator"

    # CLI handlers emit clean JSON & return expected exit codes
    rc_pres = cns_selforg.cmd_portfolio_presence(
        argparse.Namespace(repo=str(repo_cur), global_home=str(ghome), json=True)
    )
    assert rc_pres == 0
    pres_out = json.loads(capsys.readouterr().out)
    assert pres_out["repo_count"] == 2

    rc_route = cns_selforg.cmd_ambient_route_check(
        argparse.Namespace(
            repo=str(repo_cur),
            target_repo=None,
            target_slug="other-repo",
            stage=None,
            session_id=None,
            global_home=str(ghome),
            json=True,
        )
    )
    assert rc_route == 0
    route_out = json.loads(capsys.readouterr().out)
    assert route_out["verdict"] == "ROUTE_CROSS_REPO"

    rc_cs = cns_selforg.cmd_portfolio_coordinator(
        argparse.Namespace(coordinator_action="status", global_home=str(ghome), repo_slug="other-repo", json=True)
    )
    assert rc_cs == 0
    cs_out = json.loads(capsys.readouterr().out)
    assert cs_out["mode"] == 2

    rc_cu = cns_selforg.cmd_portfolio_coordinator(
        argparse.Namespace(coordinator_action="unregister", id="coord-main", global_home=str(ghome), json=True)
    )
    assert rc_cu == 0
    cu_out = json.loads(capsys.readouterr().out)
    assert cu_out["removed"] is True

    rc_fg = cns_selforg.cmd_portfolio_forget(
        argparse.Namespace(slug="other-repo", global_home=str(ghome), json=True)
    )
    assert rc_fg == 0
    fg_out = json.loads(capsys.readouterr().out)
    assert fg_out["removed"] is True


# ---------------------------------------------------------------------------
# 9. Seeded multi-thread chaos test
# ---------------------------------------------------------------------------


def test_seeded_chaos_concurrent_selforg_preserves_invariants(tmp_path: Path) -> None:
    ghome = tmp_path / "global_cns"
    repos = [_make_repo(tmp_path, f"r{i}", posture="public" if i % 2 == 0 else "private_team") for i in range(5)]
    errors: list[Exception] = []
    err_lock = threading.Lock()
    master_rng = random.Random(20261231)
    seeds = [master_rng.randint(1, 1_000_000) for _ in range(4)]

    def _worker(seed: int) -> None:
        rng = random.Random(seed)
        pid = os.getpid()
        for _ in range(25):
            op = rng.choice(("reg_repo", "forget_repo", "reg_coord", "unreg_coord", "presence", "status"))
            try:
                if op == "reg_repo":
                    r = rng.choice(repos)
                    cns_selforg.auto_register_repo(r, global_home=ghome)
                elif op == "forget_repo":
                    cns_selforg.forget_portfolio_repo(f"r{rng.randint(0, 4)}", global_home=ghome)
                elif op == "reg_coord":
                    cid = f"coord-{rng.randint(0, 3)}"
                    scopes = [f"r{rng.randint(0, 4)}"]
                    res = cns_selforg.register_fleet_coordinator(
                        cid,
                        board_dir=tmp_path / f"b-{cid}",
                        scopes=scopes,
                        pid=pid,
                        ttl_seconds=3600,
                        global_home=ghome,
                    )
                    assert res["ok"] is True or res.get("reason_code") == cns_selforg.ERR_DUPLICATE_COORDINATOR_CONFLICT
                elif op == "unreg_coord":
                    cns_selforg.unregister_fleet_coordinator(f"coord-{rng.randint(0, 3)}", global_home=ghome)
                elif op == "presence":
                    p = cns_selforg.collect_portfolio_presence(global_home=ghome, current_repo=repos[0])
                    assert p["ok"] is True
                else:
                    st = cns_selforg.fleet_coordinator_status(global_home=ghome)
                    assert st["conflicts"] == [], f"Overlapping live coordinators slipped through: {st['conflicts']}"
            except Exception as exc:  # noqa: BLE001
                with err_lock:
                    errors.append(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_worker, s) for s in seeds]
        for fut in futures:
            fut.result()

    assert not errors, f"Chaos worker errors: {errors}"
    final_status = cns_selforg.fleet_coordinator_status(global_home=ghome)
    assert final_status["ok"] is True
    assert final_status["conflicts"] == []
    if os.name != "nt":
        for fn in ("portfolio.yaml", "fleet_owners.json"):
            p = ghome / fn
            if p.exists():
                assert stat.S_IMODE(p.stat().st_mode) == 0o600


# ---------------------------------------------------------------------------
# Cross-seam security & privacy regression tests (Worker 1 / w-fix-sec)
# ---------------------------------------------------------------------------


def test_route_pre_action_rejects_symlink_target_and_redacts_stricter_posture(
    tmp_path: Path,
) -> None:
    ghome = tmp_path / "global_cns"
    pub_repo = _make_repo(tmp_path, "pub-caller", posture="public")
    priv_repo = _make_repo(tmp_path, "priv-target", posture="local_only")
    cns_selforg.auto_register_repo(pub_repo, global_home=ghome)
    cns_selforg.auto_register_repo(priv_repo, global_home=ghome)

    now = time.time()
    cns_ambient.acquire_ambient_lease(
        priv_repo,
        session_id="sess-priv",
        agent="secret-agent",
        paths=["src/secret.py"],
        intent="verifying confidential gate",
        ttl_seconds=600,
        now_ts=now,
    )

    res = cns_selforg.route_pre_action(
        pub_repo,
        target_slug="priv-target",
        global_home=ghome,
        now_ts=now,
    )
    assert res["ok"] is True
    assert res["verdict"] == "ROUTE_CROSS_REPO"
    pa = res["peer_ambient_summary"]
    assert pa is not None
    assert pa["busy"] is True
    assert pa["posture_redacted"] is True
    assert pa["active_agents"] == []
    assert pa["active_stages"] == []

    # Symlinked target repo path must fail closed
    link_target = tmp_path / "symlink-repo"
    os.symlink(priv_repo, link_target)
    sym_res = cns_selforg.route_pre_action(
        pub_repo,
        target_repo=link_target,
        global_home=ghome,
        now_ts=now,
    )
    assert sym_res["ok"] is False
    assert sym_res["touch_files_allowed"] is False
    assert sym_res["reason_code"] == "ERR_UNSAFE_TARGET_PATH"
    assert sym_res["peer_ambient_summary"] is None


def test_peer_board_handoff_and_presence_use_live_repo_posture(
    tmp_path: Path,
) -> None:
    ghome = tmp_path / "global_cns"
    src_repo = _make_repo(tmp_path, "src-priv", posture="local_only")
    dst_repo = _make_repo(tmp_path, "dst-target", posture="local_only")
    cns_selforg.auto_register_repo(src_repo, global_home=ghome)
    cns_selforg.auto_register_repo(dst_repo, global_home=ghome)

    # Flip dst-target live posture to PUBLIC without updating stale portfolio.yaml cache.
    (dst_repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    handoff = cns_selforg.peer_board_handoff(
        src_repo,
        "dst-target",
        from_agent="w-test",
        summary="check .cns-local/private/dossier.md please",
        global_home=ghome,
    )
    assert handoff["ok"] is False
    assert handoff["reason_code"] == cns_selforg.ERR_PRIV06_HANDOFF_BLOCKED
    assert handoff["target_posture"] == "public"

    # Now register a repo cached as public, then tighten it live to local_only and verify presence redacts.
    strict_repo = _make_repo(tmp_path, "strict-now", posture="public")
    cns_selforg.auto_register_repo(strict_repo, global_home=ghome)
    (strict_repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: local_only\n",
        encoding="utf-8",
    )
    cns_board.record_presence(
        strict_repo,
        agent="w-priv",
        session_id="s-priv",
        epic="EPIC_SECRET",
        status="active",
    )
    pres = cns_selforg.collect_portfolio_presence(
        global_home=ghome,
        current_repo=dst_repo,
    )
    row = next(r for r in pres["repos"] if r["slug"] == "strict-now")
    assert row["posture"] == "local_only"
    assert row["posture_redacted"] is True


def test_coordinator_conflict_clears_matching_and_clamps_lock_and_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ghome = tmp_path / "global_cns"
    ghome.mkdir(parents=True)
    repo_a = _make_repo(tmp_path, "repo-a", posture="public")
    repo_b = _make_repo(tmp_path, "repo-b", posture="public")
    cns_selforg.auto_register_repo(repo_a, global_home=ghome)
    cns_selforg.auto_register_repo(repo_b, global_home=ghome)

    now = time.time()
    conflicting_doc = {
        "coordinators": [
            {
                "coordinator_id": "coord-1",
                "board_dir": str(tmp_path / "b1"),
                "scopes": ["repo-a"],
                "pid": os.getpid(),
                "expires_at_ts": now + 3600,
                "heartbeat_ts": now,
            },
            {
                "coordinator_id": "coord-2",
                "board_dir": str(tmp_path / "b2"),
                "scopes": ["repo-a"],
                "pid": os.getpid(),
                "expires_at_ts": now + 3600,
                "heartbeat_ts": now,
            },
        ]
    }
    owners_path = ghome / "fleet_owners.json"
    owners_path.write_text(json.dumps(conflicting_doc), encoding="utf-8")
    os.chmod(owners_path, 0o600)

    # fleet_coordinator_status clears matching_coordinator when conflicts exist.
    st = cns_selforg.fleet_coordinator_status(repo_slug="repo-a", global_home=ghome, now_ts=now)
    assert st["ok"] is False
    assert st["conflicts"]
    assert st["matching_coordinator"] is None

    # route_pre_action clamps touch_files_allowed, has_fleet_coordinator, and recommended_actions.
    verdict = cns_selforg.route_pre_action(repo_a, global_home=ghome, now_ts=now)
    assert verdict["ok"] is False
    assert verdict["coordinator_conflict"] is True
    assert verdict["touch_files_allowed"] is False
    assert verdict["has_fleet_coordinator"] is False
    assert verdict["reason_code"] == cns_selforg.ERR_DUPLICATE_COORDINATOR_CONFLICT
    assert "proceed_local" not in verdict["recommended_actions"]
    assert "notify_fleet_coordinator" not in verdict["recommended_actions"]

    # SharedRuntimeLock.acquire(check_busy=True) rejects overlapping live coordinators.
    lock = cns_selforg.SharedRuntimeLock(global_home=ghome, check_busy=True, force=True)
    with pytest.raises(cns_selforg.SharedRuntimeLockError) as exc_info:
        lock.acquire()
    assert exc_info.value.reason_code == cns_selforg.ERR_DUPLICATE_COORDINATOR_CONFLICT

    # SharedRuntimeLock.acquire(check_busy=True) fails closed when busy_info["ok"] is False.
    monkeypatch.setattr(
        cns_selforg,
        "check_sibling_runtime_busy",
        lambda **kwargs: {"ok": False, "busy": False, "busy_repos": [], "checked_count": 0, "error": "boom"},
    )
    lock2 = cns_selforg.SharedRuntimeLock(global_home=ghome, check_busy=True, force=True)
    with pytest.raises(cns_selforg.SharedRuntimeLockError) as exc_info2:
        lock2.acquire()
    assert exc_info2.value.reason_code == "ERR_PORTFOLIO_UNREADABLE"
