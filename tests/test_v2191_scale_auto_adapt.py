# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for EPIC_078_P29 S1-06: Autonomous Runtime Scale Adaptation.

Covers:
- Pure 128-state evaluate_scale_auto_adapt_gate & Lean 4 ScaleAutoAdaptGateMatrix (#128)
- Hysteresis enter/exit anti-flapping & deadband handling
- Ephemeral runtime topology overlay in 0o600 .cns-local/scale_runtime.json (preserving existing keys)
- Zero tracked-file mutations (never writes cns/topology.yaml)
- Kill-switch immediate preemption
- Explicit user config non-override (topology.yaml, inline topology, explicit replica_pool)
- auto_adapt_mode ("off" | "safe_local" | "full") & $0 dry-run micro-swarm preview
- PRIV-06 strict zero existence oracle for non-local_private viewers
- Automatic local/LAN-pinned replica affinity synthesis in cns_replica_router
- Fail-safe reflex & autopilot wiring
- Paired TLA+ model #29 (CnsScaleAutoAdaptHysteresis) & Sim-Lab scenario #31
"""

from __future__ import annotations

import itertools
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
AUTOPILOT_DIR = ROOT / "modules" / "autopilot"
SCRIPTS = ROOT / "scripts"
LEAN_DIR = ROOT / "formal" / "lean"
TLA_DIR = ROOT / "formal" / "tla"

for _p in (str(FRAMEWORK), str(AUTOPILOT_DIR), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import autopilot  # noqa: E402
import cns_reflex  # noqa: E402
import cns_replica_router  # noqa: E402
import cns_scale  # noqa: E402
import cns_scale_advisor  # noqa: E402
import cns_sim  # noqa: E402
import cns_storage  # noqa: E402
import run_tlc  # noqa: E402


def _init_git_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    return repo


def _write_json(path: Path, payload: dict, mode: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if mode is not None:
        os.chmod(path, mode)
    return path


def _write_active_agents(repo: Path, count: int, now: float) -> None:
    sessions = {
        f"s{i}": {"session_id": f"s{i}", "agent": f"a{i}", "status": "active", "expires_at": now + 600}
        for i in range(count)
    }
    _write_json(repo / ".cns-board" / "presence.json", {"sessions": sessions}, mode=0o600)


def _write_backlog_cards(repo: Path, count: int, *, title: str = "Triage item") -> None:
    work_dir = repo / "specs" / "EPIC_001_TST" / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    ep_md = repo / "specs" / "EPIC_001_TST" / "_cns" / "EPIC.md"
    if not ep_md.exists():
        ep_md.write_text(
            "---\nid: EPIC_001_TST\nkind: triage_inbox\nstatus: active\nscope_id: public\n---\n# Test\n",
            encoding="utf-8",
        )
    for i in range(count):
        (work_dir / f"INB-{i:03d}.md").write_text(
            f"---\nid: INB-{i:03d}\nstatus: untriaged\ntitle: {json.dumps(f'{title} {i}')}\nscope_id: public\n---\n",
            encoding="utf-8",
        )


def _expected_gate(
    ks_clear: bool,
    enabled: bool,
    explicit_absent: bool,
    above: bool,
    hyst_ok: bool,
    priv_ok: bool,
    spend_ok: bool,
) -> str:
    if not ks_clear:
        return "deny_kill_switch"
    if not enabled:
        return "skip_disabled"
    if not priv_ok:
        return "deny_privacy_scope"
    if not explicit_absent:
        return "skip_explicit_config"
    if not spend_ok:
        return "deny_spend_unapproved"
    if not above:
        return "relax_below_threshold"
    if not hyst_ok:
        return "hold_hysteresis"
    return "apply_adaptation"


# ---------------------------------------------------------------------------
# 1. Pure 128-state Gate & Lean 4 ScaleAutoAdaptGateMatrix (#128)
# ---------------------------------------------------------------------------


def test_evaluate_scale_auto_adapt_gate_all_128_states_and_lean_parity() -> None:
    seen: set[str] = set()
    lean_path = LEAN_DIR / "CnsFormal" / "ScaleAutoAdaptGateMatrix.lean"
    assert lean_path.is_file()
    lean_text = lean_path.read_text(encoding="utf-8")
    assert "sorry" not in lean_text
    assert "axiom " not in lean_text
    assert "admit" not in lean_text

    # Imported in CnsFormal.lean
    root_lean = (LEAN_DIR / "CnsFormal.lean").read_text(encoding="utf-8")
    assert "import CnsFormal.ScaleAutoAdaptGateMatrix" in root_lean

    for thm in (
        "table_matches_model",
        "kill_switch_always_denies",
        "privacy_scope_always_denied",
        "explicit_config_never_overridden",
        "spend_unapproved_always_denied",
        "hysteresis_unsatisfied_never_applies",
        "apply_iff_all_guards_pass",
    ):
        assert f"theorem {thm}" in lean_text

    arm_re = re.compile(
        r"^\s*\|\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false)\s*=>\s*ScaleAutoAdaptDecision\.([a-z_]+)\s*$",
        re.MULTILINE,
    )
    lean_table = {
        tuple(g == "true" for g in m.groups()[:7]): m.group(8)
        for m in arm_re.finditer(lean_text)
    }
    assert len(lean_table) == 128

    for combo in itertools.product((False, True), repeat=7):
        got = cns_scale_advisor.evaluate_scale_auto_adapt_gate(*combo)
        exp = _expected_gate(*combo)
        assert got == exp, f"mismatch for {combo}: got={got}, exp={exp}"
        assert lean_table[combo] == got, f"Lean mismatch for {combo}"
        seen.add(got)
    assert seen == set(cns_scale_advisor.VALID_SCALE_AUTO_ADAPT_DECISIONS)


# ---------------------------------------------------------------------------
# 2. Hysteresis Anti-Flapping, Overlay Preservation & Zero Tracked Mutation
# ---------------------------------------------------------------------------


def test_hysteresis_enter_deadband_exit_and_preserves_existing_runtime_keys(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    now = 1_800_000_000.0
    rt_path = repo / ".cns-local" / "scale_runtime.json"

    # Below threshold: silent no-op, never creates scale_runtime.json
    r0 = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now)
    assert r0["ok"] is True
    assert r0["gate_decision"] == "relax_below_threshold"
    assert r0["persisted"] is False
    assert not rt_path.exists()

    # Pre-seed Tier-1 scale overlay keys to confirm they are preserved verbatim
    _write_json(
        rt_path,
        {"version": 1, "tier": 1, "mode": "git_indexed", "virtual_pods": {"pod-a": 3}, "history": [{"ev": "init"}]},
        mode=0o600,
    )

    # Tick 1 at 8 agents: hold_hysteresis (inactive!)
    _write_active_agents(repo, 8, now)
    t1 = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 1)
    assert t1["ephemeral_topology"]["active"] is False
    assert t1["ephemeral_topology"]["enter_ticks"] == 1
    assert t1["ephemeral_topology"]["gate_decision"] == "hold_hysteresis"
    assert cns_scale_advisor.load_ephemeral_topology_overlay(repo) is None

    # Tick 2 at 8 agents: activates hierarchical overlay with 0o600 permissions
    t2 = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 2)
    assert t2["persisted"] is True
    assert t2["ephemeral_topology"]["active"] is True
    assert t2["ephemeral_topology"]["preset"] == "hierarchical"
    assert t2["ephemeral_topology"]["gate_decision"] == "apply_adaptation"
    assert stat.S_IMODE(rt_path.stat().st_mode) == 0o600
    assert not (repo / "cns" / "topology.yaml").exists()

    # Existing Tier-1 keys preserved!
    rt_doc = json.loads(rt_path.read_text(encoding="utf-8"))
    assert rt_doc["tier"] == 1
    assert rt_doc["mode"] == "git_indexed"
    assert rt_doc["virtual_pods"] == {"pod-a": 3}
    assert rt_doc["history"] == [{"ev": "init"}]
    # cns_scale.load_scale_runtime_state still loads seamlessly!
    loaded = cns_scale.load_scale_runtime_state(repo)
    assert loaded["tier"] == 1 and loaded["mode"] == "git_indexed"

    overlay = cns_scale_advisor.load_ephemeral_topology_overlay(repo)
    assert overlay is not None
    assert overlay["active"] is True
    assert overlay["preset"] == "hierarchical"
    assert overlay["source"] == "auto_adapt"

    # Advisory now flags auto_adapt_active=True
    advs = cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now + 2)
    topo_adv = next(a for a in advs if a["hint_id"] == cns_scale_advisor.HINT_ID_TOPOLOGY)
    assert topo_adv["auto_adapt_active"] is True
    assert topo_adv["auto_adapt_mode"] == "safe_local"

    # Bump to 12 agents -> upgrades to peer_to_peer_groups
    _write_active_agents(repo, 12, now)
    t3 = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 3)
    assert t3["ephemeral_topology"]["active"] is True
    assert t3["ephemeral_topology"]["preset"] == "peer_to_peer_groups"

    # Deadband (6 agents, between exit=4 and enter=8): stays active, exit_ticks=0
    _write_active_agents(repo, 6, now)
    db = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 4)
    assert db["ephemeral_topology"]["active"] is True
    assert db["ephemeral_topology"]["exit_ticks"] == 0
    assert db["ephemeral_topology"]["gate_decision"] == "hold_hysteresis"

    # Exit tick 1 at 4 agents -> holds active
    _write_active_agents(repo, 4, now)
    e1 = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 5)
    assert e1["ephemeral_topology"]["active"] is True
    assert e1["ephemeral_topology"]["exit_ticks"] == 1

    # Bounce back to 6 -> resets exit_ticks=0 (anti-flap!)
    _write_active_agents(repo, 6, now)
    b1 = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 6)
    assert b1["ephemeral_topology"]["active"] is True
    assert b1["ephemeral_topology"]["exit_ticks"] == 0

    # Two consecutive ticks at <= 4 relaxes cleanly
    _write_active_agents(repo, 4, now)
    e2 = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 7)
    assert e2["ephemeral_topology"]["active"] is True
    e3 = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 8)
    assert e3["ephemeral_topology"]["active"] is False
    assert e3["ephemeral_topology"]["gate_decision"] == "relax_below_threshold"
    assert cns_scale_advisor.load_ephemeral_topology_overlay(repo) is None
    assert "relaxed_ephemeral_topology" in e3["actions_taken"]


# ---------------------------------------------------------------------------
# 3. Kill-Switch, Explicit Config Non-Override, Modes & Backlog Preview
# ---------------------------------------------------------------------------


def test_kill_switch_explicit_config_and_micro_swarm_modes(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    now = 1_800_000_000.0
    _write_active_agents(repo, 9, now)
    _write_backlog_cards(repo, 22, title="Rubric judge eval")

    # safe_local default: activates overlay + $0 dry-run preview (NOT autopilot-eligible)
    cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 1)
    r_on = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 2)
    assert r_on["ephemeral_topology"]["active"] is True
    assert r_on["micro_swarm_preview"]["active"] is True
    assert r_on["micro_swarm_preview"]["primitive"] == "rubric_judge"
    assert r_on["micro_swarm_preview"]["item_count"] == 22
    assert r_on["micro_swarm_preview"]["estimated_cost_usd"] == 0.0
    assert r_on["micro_swarm_preview"]["estimated_tokens"] > 0
    assert r_on["micro_swarm_preview"]["eligible_for_autopilot_execute"] is False

    # Opt-in auto_adapt_mode: full -> eligible_for_autopilot_execute=True when kill-switch clear
    cfg = repo / "cns" / "cns_repo_config.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("scale_advisor:\n  auto_adapt_mode: full\n", encoding="utf-8")
    r_full = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 3)
    assert r_full["auto_adapt_mode"] == "full"
    assert r_full["micro_swarm_preview"]["eligible_for_autopilot_execute"] is True

    # Kill-switch immediately deactivates EVERYTHING
    _write_json(repo / ".cns-local" / "kill_switch.json", {"active": True}, mode=0o600)
    r_ks = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 4)
    assert r_ks["gate_decision"] == "deny_kill_switch"
    assert r_ks["ephemeral_topology"]["active"] is False
    assert r_ks["micro_swarm_preview"]["active"] is False
    assert r_ks["micro_swarm_preview"]["eligible_for_autopilot_execute"] is False
    assert cns_scale_advisor.load_ephemeral_topology_overlay(repo) is None

    # Clear kill-switch, add explicit cns/topology.yaml -> skip_explicit_config
    _write_json(repo / ".cns-local" / "kill_switch.json", {"active": False}, mode=0o600)
    (repo / "cns" / "topology.yaml").write_text("preset: flat\n", encoding="utf-8")
    cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 5)
    r_exp = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 6)
    assert r_exp["ephemeral_topology"]["active"] is False
    assert r_exp["ephemeral_topology"]["gate_decision"] == "skip_explicit_config"
    assert cns_scale_advisor.load_ephemeral_topology_overlay(repo) is None

    # auto_adapt_mode: off disables all adaptations cleanly
    cfg.write_text("scale_advisor:\n  auto_adapt_mode: off\n", encoding="utf-8")
    r_off = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 7)
    assert r_off["gate_decision"] == "skip_disabled"
    assert r_off["micro_swarm_preview"]["active"] is False


# ---------------------------------------------------------------------------
# 4. PRIV-06 Zero Existence Oracle
# ---------------------------------------------------------------------------


def test_priv06_zero_existence_oracle_for_public_viewer(tmp_path: Path) -> None:
    empty_repo = _init_git_repo(tmp_path, "empty")
    busy_repo = _init_git_repo(tmp_path, "busy")
    now = 1_800_000_000.0
    _write_active_agents(busy_repo, 10, now)
    _write_json(
        busy_repo / ".cns-local" / "models.json",
        {
            "profiles": {
                "loc1": {"provider": "vllm", "base_url": "http://127.0.0.1:8001/v1"},
                "loc2": {"provider": "vllm", "base_url": "http://127.0.0.1:8002/v1"},
            }
        },
        mode=0o600,
    )
    cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(busy_repo, now_epoch=now)
    cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(busy_repo, now_epoch=now + 1)

    pub_viewer = cns_storage.ViewerContext(viewer_id="pub", visible=frozenset({"public"}))
    assert cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(busy_repo, viewer=pub_viewer) == (
        cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(empty_repo, viewer=pub_viewer)
    )
    assert cns_scale_advisor.describe_scale_auto_adapt_status(busy_repo, viewer=pub_viewer) == (
        cns_scale_advisor.describe_scale_auto_adapt_status(empty_repo, viewer=pub_viewer)
    )
    assert cns_scale_advisor.load_ephemeral_topology_overlay(busy_repo, viewer=pub_viewer) is None
    assert len(cns_replica_router.load_replica_pool_from_local_config(busy_repo, viewer=pub_viewer).replicas) == 0


# ---------------------------------------------------------------------------
# 5. Local Replica Affinity Auto-Synthesis & Metadata/LAN Security
# ---------------------------------------------------------------------------


def test_replica_router_auto_synthesizes_safe_local_pool_only(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    _write_json(
        repo / ".cns-local" / "models.json",
        {
            "profiles": {
                "vllm_a": {"provider": "vllm", "base_url": "http://127.0.0.1:8101/v1", "model": "qwen"},
                "vllm_b": {"provider": "sglang", "base_url": "http://127.0.0.1:8102/v1", "model": "qwen"},
                "cloud": {"provider": "openai", "base_url": "https://api.openai.com/v1"},
                "meta": {"provider": "vllm", "base_url": "http://169.254.169.254/latest/meta-data"},
                "unpinned_lan": {"provider": "vllm", "base_url": "http://192.168.10.20:8000/v1"},
            }
        },
        mode=0o600,
    )
    pool = cns_replica_router.load_replica_pool_from_local_config(repo)
    assert sorted(r.replica_id for r in pool.replicas) == ["vllm_a", "vllm_b"]
    assert all(r.metadata.get("source") == "auto_adapt_local_affinity" for r in pool.replicas)

    # Sticky Jump Consistent Hash routing works deterministically
    d1 = pool.route(scope_id="public", repo_id="r", affinity_key="agent-7", model_id="qwen", egress_policy="local_only")
    pool.release_slot(d1.replica_id)
    d2 = pool.route(scope_id="public", repo_id="r", affinity_key="agent-7", model_id="qwen", egress_policy="local_only")
    assert d1.ok and d2.ok and d1.replica_id == d2.replica_id

    # Scale advisor also records auto_replica_pool after 2 ticks
    now = 1_800_000_000.0
    cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now)
    r_pool = cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 1)
    assert r_pool["auto_replica_pool"]["active"] is True
    assert r_pool["auto_replica_pool"]["replica_ids"] == ["vllm_a", "vllm_b"]

    # Pinned private-LAN endpoint IS accepted when explicitly pinned in 0o600 models.json
    _write_json(
        repo / ".cns-local" / "models.json",
        {
            "allow_private_lan_replicas": True,
            "allowed_lan_cidrs": ["192.168.10.0/24"],
            "profiles": {
                "vllm_a": {"provider": "vllm", "base_url": "http://127.0.0.1:8101/v1"},
                "lan_gpu": {
                    "provider": "vllm",
                    "base_url": "http://192.168.10.20:8000/v1",
                    "allow_insecure_lan_http": True,
                },
            },
        },
        mode=0o600,
    )
    pinned_pool = cns_replica_router.load_replica_pool_from_local_config(repo)
    assert sorted(r.replica_id for r in pinned_pool.replicas) == ["lan_gpu", "vllm_a"]

    # Kill-switch disables auto-synthesis
    _write_json(repo / ".cns-local" / "kill_switch.json", {"active": True}, mode=0o600)
    assert len(cns_replica_router.load_replica_pool_from_local_config(repo).replicas) == 0
    _write_json(repo / ".cns-local" / "kill_switch.json", {"active": False}, mode=0o600)

    # auto_adapt_mode: off disables auto-synthesis
    cfg = repo / "cns" / "cns_repo_config.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("scale_advisor:\n  auto_adapt_mode: off\n", encoding="utf-8")
    assert len(cns_replica_router.load_replica_pool_from_local_config(repo).replicas) == 0


# ---------------------------------------------------------------------------
# 6. Reflex & Autopilot Wiring
# ---------------------------------------------------------------------------


def test_reflex_and_autopilot_auto_adapt_wiring(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    now = time.time()
    _write_active_agents(repo, 8, now)

    # dry_run=True does NOT create scale_runtime.json
    rf_dry = cns_reflex.evaluate_reflexes(repo, dry_run=True, event_overrides=[], now=now)
    assert "scale_auto_adapt" in rf_dry
    assert rf_dry["scale_auto_adapt"]["persisted"] is False
    assert not (repo / ".cns-local" / "scale_runtime.json").exists()

    # dry_run=False advances hysteresis tick 1 -> tick 2 activates overlay
    rf1 = cns_reflex.evaluate_reflexes(repo, dry_run=False, event_overrides=[], now=now + 1)
    assert rf1["scale_auto_adapt"]["ephemeral_topology"]["enter_ticks"] == 1
    assert rf1["scale_auto_adapt"]["ephemeral_topology"]["active"] is False

    ap_res = autopilot.run_autopilot_scale_and_surge_tick(
        repo,
        total_fleet_workers=8,
        node_metrics=[{"node_id": "n1", "cpu_pct": 20.0, "mem_pct": 30.0, "active_workers": 8}],
        now_ts=now + 2,
    )
    assert "auto_adapt" in ap_res
    assert ap_res["auto_adapt"]["ephemeral_topology"]["active"] is True
    assert ap_res["auto_adapt"]["ephemeral_topology"]["preset"] == "hierarchical"


# ---------------------------------------------------------------------------
# 7. TLA+ Model #29 & Sim-Lab Scenario #31
# ---------------------------------------------------------------------------


def test_tla_model_29_and_sim_lab_31() -> None:
    assert "CnsScaleAutoAdaptHysteresis" in run_tlc.KNOWN_TLA_MODULES
    assert (TLA_DIR / "CnsScaleAutoAdaptHysteresis.tla").is_file()
    assert (TLA_DIR / "CnsScaleAutoAdaptHysteresis_Fixed.cfg").is_file()
    assert (TLA_DIR / "CnsScaleAutoAdaptHysteresis_Buggy.cfg").is_file()

    if run_tlc.find_java() and run_tlc.find_tla2tools_jar():
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "run_tlc.py"), "--module", "CnsScaleAutoAdaptHysteresis", "--require-tlc"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
        assert "[PASS] formal/tla/CnsScaleAutoAdaptHysteresis_Fixed.cfg" in proc.stdout
        assert "[PASS] formal/tla/CnsScaleAutoAdaptHysteresis_Buggy.cfg" in proc.stdout

    res = cns_sim.run_sim_lab(suite="all")
    assert res["total_count"] == 33
    assert res["passed_count"] == 33, res
    assert res["all_passed"] is True, res
    ids = {sc["id"] for sc in res["scenarios"]}
    assert "scale_auto_adapt_hysteresis_and_overlay" in ids


def test_presence_ttl_30min_and_idle_paused_excluded(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    now = 1_800_000_000.0
    sessions = {
        "live1": {"session_id": "live1", "agent": "a1", "status": "active", "last_seen": now - 60},
        "live2": {"session_id": "live2", "agent": "a2", "status": "active", "last_seen": now - 1790},
        "stale1": {"session_id": "stale1", "agent": "a3", "status": "active", "last_seen": now - 1801},
        "stale2": {"session_id": "stale2", "agent": "a4", "status": "active", "last_seen": now - 7200},
        "idle1": {"session_id": "idle1", "agent": "a5", "status": "idle", "last_seen": now - 10},
        "paused1": {"session_id": "paused1", "agent": "a6", "status": "paused", "last_seen": now - 10},
        "live3": {"session_id": "live3", "agent": "a7", "status": "active", "last_seen": now - 30},
        "live4": {"session_id": "live4", "agent": "a8", "status": "active", "last_seen": now - 30},
        "live5": {"session_id": "live5", "agent": "a9", "status": "active", "last_seen": now - 30},
        "live6": {"session_id": "live6", "agent": "a10", "status": "active", "last_seen": now - 30},
        "live7": {"session_id": "live7", "agent": "a11", "status": "active", "last_seen": now - 30},
        "live8": {"session_id": "live8", "agent": "a12", "status": "active", "last_seen": now - 30},
    }
    _write_json(repo / ".cns-board" / "presence.json", {"sessions": sessions}, mode=0o600)
    assert cns_scale_advisor._PRESENCE_DEFAULT_MAX_AGE_SECONDS == 1800.0
    advs = cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now)
    topo = [a for a in advs if a["hint_id"] == cns_scale_advisor.HINT_ID_TOPOLOGY]
    assert len(topo) == 1
    assert topo[0]["observed"] == 8
    assert topo[0]["recommended_preset"] == "hierarchical"


def test_topology_loader_uses_ephemeral_overlay_and_hints_surfaces_auto_adapt(tmp_path: Path) -> None:
    import cns_topology

    repo = _init_git_repo(tmp_path)
    now = 1_800_000_000.0
    sessions = {
        f"live{i}": {"session_id": f"live{i}", "agent": f"a{i}", "status": "active", "last_seen": now - 30}
        for i in range(1, 10)
    }
    _write_json(repo / ".cns-board" / "presence.json", {"sessions": sessions}, mode=0o600)

    # 2 consecutive ticks activate ephemeral topology overlay
    cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now)
    cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 5)

    # 1. load_topology resolves ephemeral overlay automatically when no explicit topology exists
    spec = cns_topology.load_topology(repo)
    assert spec is not None
    assert spec.preset == "hierarchical"
    assert "auto_adapt" in spec.source

    # 2. Public/non-local_private viewer gets None (PRIV-06 zero existence oracle)
    pub_viewer = cns_storage.ViewerContext(viewer_id="pub", visible=frozenset({"public"}))
    assert cns_topology.load_topology(repo, viewer=pub_viewer) is None

    # 3. cns hints list --json includes auto_adapt payload
    proc = subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), "--repo", str(repo), "hints", "list", "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["auto_adapt"]["available"] is True
    assert "ephemeral_topology" in payload["auto_adapt"]["active_adaptations"]

    # 4. Explicit cns/topology.yaml always takes precedence over ephemeral overlay
    (repo / "cns").mkdir(exist_ok=True)
    (repo / "cns" / "topology.yaml").write_text("schema_version: 1\npreset: debate\n", encoding="utf-8")
    spec_user = cns_topology.load_topology(repo)
    assert spec_user is not None
    assert spec_user.preset == "debate"
    assert spec_user.source == "cns/topology.yaml"


def test_board_enforces_ephemeral_overlay_without_self_dos_and_rejects_invalid_presets(tmp_path: Path) -> None:
    import cns_board
    import cns_topology

    assert "star" not in cns_scale_advisor._VALID_EPHEMERAL_PRESETS
    assert "flat" not in cns_scale_advisor._VALID_EPHEMERAL_PRESETS

    repo = _init_git_repo(tmp_path)
    now = 1_800_000_000.0
    sessions = {
        f"live{i}": {"session_id": f"live{i}", "agent": f"worker-{i}", "status": "active", "last_seen": now - 30}
        for i in range(1, 10)
    }
    _write_json(repo / ".cns-board" / "presence.json", {"sessions": sessions}, mode=0o600)

    # Activate ephemeral hierarchical overlay via 2 ticks (no cns/topology.yaml, no topology_bindings.json)
    cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now)
    cns_scale_advisor.evaluate_and_apply_scale_auto_adapt(repo, now_epoch=now + 5)

    # _load_topology_outside_lock now discovers the ephemeral overlay with enforce_sender_binding=False
    _tm, active_spec, _bindings = cns_board._load_topology_outside_lock(repo)
    assert active_spec is not None
    assert active_spec.preset == "hierarchical"
    assert active_spec.enforce_sender_binding is False

    # Unbound coordinator can still post to @all (mapped to director), and unbound worker can post to #reports
    coord_post = cns_board.post_message(
        repo,
        from_agent="coordinator",
        to="@all",
        kind="note",
        message="Coordinating active wave",
    )
    assert coord_post["id"].startswith("MSG-")
    worker_post = cns_board.post_message(
        repo,
        from_agent="worker-1",
        to="#reports",
        channel="reports",
        kind="note",
        message="Worker status report",
    )
    assert worker_post["id"].startswith("MSG-")

    # Ephemeral hierarchical topology IS actually enforced on board posts: worker cannot broadcast @all
    with pytest.raises(cns_board.BoardPolicyError, match="cannot broadcast to @all"):
        cns_board.post_message(
            repo,
            from_agent="worker-1",
            to="@all",
            kind="note",
            message="Unauthorized worker broadcast",
        )

    # Unbound worker can still read its permitted channels without self-DOS
    msgs = cns_board.read_messages(repo, for_agent="worker-1", channel="directives")
    assert isinstance(msgs, list)

    # Explicit cns/topology.yaml keeps strict enforce_sender_binding=True (fail-closed)
    (repo / "cns").mkdir(exist_ok=True)
    (repo / "cns" / "topology.yaml").write_text("schema_version: 1\npreset: hierarchical\n", encoding="utf-8")
    spec_strict = cns_topology.load_topology(repo)
    assert spec_strict is not None and spec_strict.enforce_sender_binding is True
    with pytest.raises(cns_board.BoardPolicyError, match="spoofed_sender"):
        cns_board.post_message(
            repo,
            from_agent="worker-1",
            to="#reports",
            channel="reports",
            kind="note",
            message="Must fail without binding under explicit topology.yaml",
        )



