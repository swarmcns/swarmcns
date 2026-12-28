# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Comprehensive verification suite for EPIC_070_ADP / S3-02:
  1. Exhaustive 3 x 3 x 2^6 = 576-state Python-to-Lean 1:1 parity with
     ``formal/lean/CnsFormal/DynamicSurgeCeremonyGateMatrix.lean`` (#111), proving
     ``asymmetric_ceremony_never_lowers_mechanical_gates``, ``depth_above_12_blocked``,
     ``hold_for_human_emits_dossier_without_auto_reframe``, and ``non_green_budget_blocks_surge``.
  2. Zero-Config Ephemeral Runtime Tier ``0 <-> 1 <-> 2`` Auto-Scaling via gitignored
     ``0o600`` ``.cns-local/scale_runtime.json`` (zero tracked ``cns_repo_config.yaml``
     mutations, 15m ``< 0.4x`` hysteresis + 0-active-lease demotion, and strict
     ``allow_plaintext_disk_index: false`` enforcement).
  3. Hybrid Two-Tier ``depth 2..12`` ephemeral ``cortex_subtasks`` (SQLite + ``0o600``
     JSONL fallback) enforcing the non-widening 6-tuple envelope via ``PathRadixTrie``
     & ``ScopeLattice.leq``.
  4. 2,400 ``depth 2..10`` ``cortex_subtasks`` with zero ``_cns/work/*.md`` churn,
     Merkle-folded ``RollUpDecisionNode`` receipts (``fold_rollup_merkle_sha256``),
     and roll-up-only cross-model review in ``modules/autopilot/autopilot.py``.
  5. ``<1%``-ETA critical-path **Split-Before-Surge** (75% max fleet, 3-tick / 120s dwell,
     25%/tick ramp, 20% starvation reserve) across virtual ``reftable`` sub-pods with
     per-squad Cortex refs (``<= 16`` writers/ref) + 750-writer concurrent push over the
     1-writer ``250ms`` micro-batch coalescer with 0 CAS collapses.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import itertools
import json
import math
from pathlib import Path
import re
import stat
import subprocess
import sys
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO_ROOT / "framework"
AUTOPILOT_DIR = REPO_ROOT / "modules" / "autopilot"
for _p in (FRAMEWORK, AUTOPILOT_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import autopilot  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_cortex  # noqa: E402
import cns_cortex_sync  # noqa: E402
import cns_multipod  # noqa: E402
import cns_path_trie  # noqa: E402
import cns_scale  # noqa: E402
import cns_storage  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_config._REPO_CONFIG_CACHE.clear()
    cns_board.clear_caches()
    cns_storage.clear_lazy_storage_config_cache()
    cns_cortex.close_subtask_stores()
    cns_cortex_sync.reset_mirror_coalescers()
    yield fake_home
    cns_cortex.close_subtask_stores()
    cns_cortex_sync.reset_mirror_coalescers()


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )


def _init_git_repo(
    path: Path,
    name: str = "repo",
    *,
    config_dict: dict[str, Any] | None = None,
) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@swarmcns.local")
    _git(path, "config", "user.name", name)
    (path / ".gitignore").write_text(".cns-local/\n.cns-board/\n.cns-worktrees/\n", encoding="utf-8")
    (path / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (path / ".cns-board").mkdir(parents=True, exist_ok=True)
    (path / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")
    (path / ".cns-local").mkdir(parents=True, exist_ok=True)
    (path / "cns").mkdir(parents=True, exist_ok=True)
    cfg_payload = config_dict if config_dict is not None else {"repo_id": name, "site": {"title": name}}
    (path / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg_payload, sort_keys=False),
        encoding="utf-8",
    )
    ep_meta = path / "specs" / "EPIC_001_TST" / "_cns"
    (ep_meta / "work").mkdir(parents=True, exist_ok=True)
    (ep_meta / "EPIC.md").write_text(
        "---\nid: EPIC_001_TST\ntitle: Test Epic\nstatus: active\ncreated: 2026-12-27\nupdated: 2026-12-27\n---\n\n# Test Epic\n",
        encoding="utf-8",
    )
    (ep_meta / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (ep_meta / "STATE.md").write_text("# State\n", encoding="utf-8")
    (ep_meta / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Checkpoint 1\nstage: S1\nstatus: todo\nowns_paths: [\"src/auth/**\"]\ndepends_on: []\ncreated: 2026-12-27\nupdated: 2026-12-27\n---\n\n## Scope\nRoot checkpoint.\n\n## Acceptance\nPass.\n\n## Key facts\n\n## History\n",
        encoding="utf-8",
    )
    _git(path, "add", ".gitignore", "README.md", "cns/cns_repo_config.yaml", "specs/EPIC_001_TST")
    _git(path, "commit", "-m", "init")
    return path


def _reference_dynamic_surge_ceremony_gate(
    ceremony: str,
    spend_band: str,
    mechanical_ok: bool,
    depth_le_12: bool,
    impossibility: bool,
    auto_reframe_mandate: bool,
    surge_triggered: bool,
    stall_detected: bool,
) -> str:
    if not mechanical_ok:
        return "deny_mechanical_floor_violation"
    if not depth_le_12:
        return "deny_depth_above_12"
    if impossibility:
        if auto_reframe_mandate and spend_band == "green":
            return "allow_autonomous_reframe"
        return "emit_dossier_hold_for_human"
    if surge_triggered:
        if spend_band == "green":
            return "allow_split_before_surge"
        return "deny_non_green_budget_surge"
    if spend_band == "red":
        return "deny_non_green_budget_surge"
    if stall_detected and ceremony != "c2_structured_scaffold":
        return "allow_ceremony_upshift"
    return "allow_steady_dispatch"


# ---------------------------------------------------------------------------
# 1. Exhaustive 576-State Lean #111 Parity
# ---------------------------------------------------------------------------


def test_lean_111_dynamic_surge_ceremony_gate_exhaustive_576_state_parity() -> None:
    assert len(cns_scale.CEREMONY_LEVELS) == 3
    assert len(cns_scale.SURGE_SPEND_BANDS) == 3
    assert len(cns_scale.DYNAMIC_SURGE_CEREMONY_GATE_DECISIONS) == 8

    seen_outcomes: set[str] = set()
    state_count = 0

    for cer in cns_scale.CEREMONY_LEVELS:
        for band in cns_scale.SURGE_SPEND_BANDS:
            for bits in itertools.product((False, True), repeat=6):
                state_count += 1
                actual = cns_scale.evaluate_dynamic_surge_ceremony_gate(cer, band, *bits)
                expected = _reference_dynamic_surge_ceremony_gate(cer, band, *bits)
                assert actual == expected, f"Mismatch at {(cer, band, *bits)}: {actual} != {expected}"
                assert actual in cns_scale.DYNAMIC_SURGE_CEREMONY_GATE_DECISIONS
                seen_outcomes.add(actual)

                mech_ok, depth_ok, imposs, auto_mandate, surge_trig, _stall = bits
                # Key formal invariants across all 576 states:
                if not mech_ok:
                    assert actual == "deny_mechanical_floor_violation"
                if not depth_ok:
                    assert actual in ("deny_mechanical_floor_violation", "deny_depth_above_12")
                if mech_ok and depth_ok and imposs and not auto_mandate:
                    assert actual == "emit_dossier_hold_for_human"
                if band != "green":
                    assert actual != "allow_split_before_surge"
                    assert actual != "allow_autonomous_reframe"
                if surge_trig and mech_ok and depth_ok and not imposs and band != "green":
                    assert actual == "deny_non_green_budget_surge"

    assert state_count == 576
    assert seen_outcomes == set(cns_scale.DYNAMIC_SURGE_CEREMONY_GATE_DECISIONS)

    # Verify asymmetric ceremony invariance: C0, C1, C2 never change allow/deny or surge authorization!
    allow_set = {
        "allow_autonomous_reframe",
        "allow_split_before_surge",
        "allow_ceremony_upshift",
        "allow_steady_dispatch",
    }
    for band in cns_scale.SURGE_SPEND_BANDS:
        for bits in itertools.product((False, True), repeat=6):
            decs = [cns_scale.evaluate_dynamic_surge_ceremony_gate(c, band, *bits) for c in cns_scale.CEREMONY_LEVELS]
            allows = [d in allow_set for d in decs]
            surges = [d == "allow_split_before_surge" for d in decs]
            assert len(set(allows)) == 1
            assert len(set(surges)) == 1

    lean_path = REPO_ROOT / "formal" / "lean" / "CnsFormal" / "DynamicSurgeCeremonyGateMatrix.lean"
    assert lean_path.is_file()
    txt = lean_path.read_text(encoding="utf-8")
    for forbidden in ("sorry", "admit", "axiom"):
        assert not re.search(rf"\b{forbidden}\b", txt, flags=re.IGNORECASE), (
            f"Forbidden token {forbidden!r} in DynamicSurgeCeremonyGateMatrix.lean"
        )

    required_theorems = (
        "table_matches_model",
        "asymmetric_ceremony_never_lowers_mechanical_gates",
        "depth_above_12_blocked",
        "hold_for_human_emits_dossier_without_auto_reframe",
        "non_green_budget_blocks_surge",
        "allow_split_before_surge_iff",
        "gate_exhaustive_coverage",
    )
    for thm in required_theorems:
        assert re.search(rf"\btheorem\s+{re.escape(thm)}\b", txt), f"Missing theorem {thm}"

    table_block = txt.split("def evaluateDynamicSurgeCeremonyGate", 1)[1].split(
        "theorem table_matches_model", 1
    )[0]
    arms = re.findall(
        r"^\s*\|\s*CeremonyLevel\.(\w+),\s*SpendBand\.(\w+),\s*"
        r"(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false)\s*=>\s*"
        r"DynamicSurgeCeremonyDecision\.(\w+)\s*$",
        table_block,
        flags=re.MULTILINE,
    )
    assert len(arms) == 576
    parsed_table = {
        (row[0], row[1], *(col == "true" for col in row[2:8])): row[8]
        for row in arms
    }
    assert len(parsed_table) == 576
    for cer in cns_scale.CEREMONY_LEVELS:
        for band in cns_scale.SURGE_SPEND_BANDS:
            for bits in itertools.product((False, True), repeat=6):
                assert parsed_table[(cer, band, *bits)] == cns_scale.evaluate_dynamic_surge_ceremony_gate(
                    cer, band, *bits
                )


# ---------------------------------------------------------------------------
# 2. Zero-Config Runtime Tier 0 <-> 1 <-> 2 Auto-Scaling & Privacy Preservation
# ---------------------------------------------------------------------------


def test_zero_config_runtime_autoscale_tier_0_1_2_hysteresis_zero_git_dirt(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "autoscale_repo")
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg_sha_before = hashlib.sha256(cfg_path.read_bytes()).hexdigest()

    # Subprocess Tier-0 check: importing cns_scale + checking effective_scale_tier loads ZERO sqlite3.
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(FRAMEWORK)!r}); "
                "import cns_scale; "
                f"assert cns_scale.effective_scale_tier({str(repo)!r}) == 0; "
                "assert 'sqlite3' not in sys.modules"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0

    t0 = 1_700_000_000.0
    # Tick 1: agents=15 (>12) for only 1 tick -> stays Tier 0!
    r1 = cns_scale.auto_scale_tick(repo, agents=15, worktrees=2, cards=10, p95_lock_ms=20.0, now_ts=t0)
    assert r1["tier"] == 0
    assert r1["transition"] == "none"
    assert r1["tier0_agents_high_ticks"] == 1

    rt_file = repo / ".cns-local" / "scale_runtime.json"
    assert rt_file.is_file()
    assert stat.S_IMODE(rt_file.stat().st_mode) == 0o600

    # Tick 2: agents=16 (>12) for 2nd consecutive tick -> promotes Tier 0 -> Tier 1!
    r2 = cns_scale.auto_scale_tick(repo, agents=16, worktrees=2, cards=10, p95_lock_ms=20.0, now_ts=t0 + 30.0)
    assert r2["transition"] == "promote_0_to_1"
    assert r2["tier"] == 1
    assert r2["mode"] == "git_indexed"
    assert cns_scale.is_tier1_indexed(repo) is True
    assert cns_scale.effective_scale_tier(repo) == 1

    # Tick 3: sqlite_busy_pct=9.5 (>8%) -> promotes Tier 1 -> Tier 2!
    r3 = cns_scale.auto_scale_tick(
        repo,
        agents=80,
        sqlite_busy_pct=9.5,
        cas_retries_per_min=4.0,
        train_depth=10,
        now_ts=t0 + 60.0,
    )
    assert r3["transition"] == "promote_1_to_2"
    assert r3["tier"] == 2
    assert r3["mode"] == "federated_refs"
    assert cns_scale.effective_scale_tier(repo) == 2

    # Inject a non-default virtual pod binding in runtime state to verify drain on Tier 2 -> 1.
    rt_state = cns_scale.load_scale_runtime_state(repo)
    rt_state["virtual_pods"]["vpod-surge-001"] = {"pod_id": "vpod-surge-001", "active_leases": 0}
    cns_scale.save_scale_runtime_state(repo, rt_state)

    # Demotion hysteresis: drop < 0.4x Tier-2 thresholds (agents<48, busy<3.2, cas<6, train<25.6)
    t_quiet_start = t0 + 100.0
    r_d1 = cns_scale.auto_scale_tick(
        repo,
        agents=10,
        sqlite_busy_pct=0.5,
        cas_retries_per_min=0.0,
        train_depth=2,
        non_default_pod_leases=1,
        now_ts=t_quiet_start,
    )
    assert r_d1["tier"] == 2
    assert r_d1["transition"] == "none"

    # At +600s (< 900s dwell): still holds at Tier 2 even with 0 leases.
    r_d2 = cns_scale.auto_scale_tick(
        repo,
        agents=10,
        sqlite_busy_pct=0.5,
        cas_retries_per_min=0.0,
        train_depth=2,
        non_default_pod_leases=0,
        now_ts=t_quiet_start + 600.0,
    )
    assert r_d2["tier"] == 2
    assert r_d2["transition"] == "none"

    # At +905s (>= 900s dwell) WITH 1 active non-default pod lease: blocked from demoting!
    r_d3 = cns_scale.auto_scale_tick(
        repo,
        agents=10,
        sqlite_busy_pct=0.5,
        cas_retries_per_min=0.0,
        train_depth=2,
        non_default_pod_leases=1,
        now_ts=t_quiet_start + 905.0,
    )
    assert r_d3["tier"] == 2
    assert r_d3["transition"] == "none"

    # At +910s with 0 non-default pod leases: demotes Tier 2 -> Tier 1 and drains vpod-surge-001!
    r_d4 = cns_scale.auto_scale_tick(
        repo,
        agents=10,
        sqlite_busy_pct=0.5,
        cas_retries_per_min=0.0,
        train_depth=2,
        non_default_pod_leases=0,
        now_ts=t_quiet_start + 910.0,
    )
    assert r_d4["transition"] == "demote_2_to_1"
    assert r_d4["tier"] == 1
    assert r_d4["side_effects"]["drained_virtual_pods"] == ["vpod-surge-001"]

    # Now drop < 0.4x Tier-1 thresholds (agents<4.8, worktrees<6.4, cards<100, p95<100ms) for 15m:
    t_t1_quiet = t_quiet_start + 920.0
    cns_scale.auto_scale_tick(
        repo, agents=2, worktrees=1, cards=5, p95_lock_ms=10.0, active_leases=0, now_ts=t_t1_quiet
    )
    # Blocked when active_leases > 0 even after 905s:
    r_t1_hold = cns_scale.auto_scale_tick(
        repo,
        agents=2,
        worktrees=1,
        cards=5,
        p95_lock_ms=10.0,
        active_leases=1,
        now_ts=t_t1_quiet + 905.0,
    )
    assert r_t1_hold["tier"] == 1
    assert r_t1_hold["transition"] == "none"

    # Once active_leases == 0 after >= 900s: exports plain and collapses back to Tier 0!
    r_t1_done = cns_scale.auto_scale_tick(
        repo,
        agents=2,
        worktrees=1,
        cards=5,
        p95_lock_ms=10.0,
        active_leases=0,
        now_ts=t_t1_quiet + 910.0,
    )
    assert r_t1_done["transition"] == "demote_1_to_0"
    assert r_t1_done["tier"] == 0
    assert r_t1_done["mode"] == "git_plain"
    assert cns_scale.is_tier1_indexed(repo) is False

    # Verify ZERO mutations to tracked cns/cns_repo_config.yaml across full 0->1->2->1->0 lifecycle!
    assert hashlib.sha256(cfg_path.read_bytes()).hexdigest() == cfg_sha_before
    git_cfg_status = _git(repo, "status", "--porcelain", "cns/cns_repo_config.yaml").stdout.strip()
    assert git_cfg_status == ""


def test_autoscale_honors_allow_plaintext_disk_index_false(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "nodisk_autoscale",
        config_dict={
            "repo_id": "nodisk_autoscale",
            "storage": {
                "allow_plaintext_disk_index": False,
            },
        },
    )
    # Immediate 1-tick promotion via worktrees > 16:
    p1 = cns_scale.auto_scale_tick(repo, agents=4, worktrees=20, cards=10, now_ts=1000.0)
    assert p1["transition"] == "promote_0_to_1"
    assert p1["tier"] == 1
    assert p1["allow_plaintext_disk_index"] is False
    assert p1["in_memory_index"] is True
    assert list(repo.rglob("*.sqlite")) == []

    # Promote 1 -> 2 via train_depth > 64: still zero plaintext disk index/mirror artifacts!
    p2 = cns_scale.auto_scale_tick(repo, agents=50, train_depth=80, now_ts=1030.0)
    assert p2["transition"] == "promote_1_to_2"
    assert p2["tier"] == 2
    assert p2["side_effects"]["pod_mirror"]["in_memory_only"] is True
    assert list(repo.rglob("*.sqlite")) == []


# ---------------------------------------------------------------------------
# 3. 6-Tuple Non-Widening Envelope & PathRadixTrie Prefix Containment
# ---------------------------------------------------------------------------


def test_path_radix_trie_prefix_narrowing_and_6_tuple_envelope_enforcement(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "envelope_repo")
    priv_viewer = cns_storage.ViewerContext.create(
        "full",
        visible=frozenset(
            {
                cns_storage.SCOPE_PUBLIC,
                cns_storage.SCOPE_REPO_PRIVATE,
                cns_storage.SCOPE_LOCAL_PRIVATE,
            }
        ),
    )

    # Direct PathRadixTrie narrowing tests
    ok_n1, v1 = cns_path_trie.check_prefix_narrowing(
        ["src/auth/login.py", "src/auth/oauth/**", "symbol:Cns.Auth.Token.verify"],
        ["src/auth/**", "symbol:Cns.Auth"],
    )
    assert ok_n1 is True and v1 == []

    ok_w1, vw1 = cns_path_trie.check_prefix_narrowing(["src/**"], ["src/auth/**"])
    assert ok_w1 is False and vw1 == ["src/**"]

    ok_w2, vw2 = cns_path_trie.check_prefix_narrowing(["src/billing/pay.py"], ["src/auth/**"])
    assert ok_w2 is False and vw2 == ["src/billing/pay.py"]

    ok_w3, vw3 = cns_path_trie.check_prefix_narrowing(["src/auth/../secrets.py"], ["src/auth/**"])
    assert ok_w3 is False

    acc_sha = hashlib.sha256(b"theorem root_goal : Soundness").hexdigest()
    secret_run_token = "rtok_SUPER_SECRET_SENTINEL_998877"
    root_env = cns_cortex.SubtaskEnvelope.coerce(
        (
            "local_private",
            ["src/auth/**", "symbol:Cns.Auth"],
            "pool-S3-02",
            acc_sha,
            3,
            secret_run_token,
        )
    )

    # Spawn valid depth-2 child narrowing owns_paths:
    s2 = cns_cortex.spawn_cortex_subtask(
        repo,
        goal_id="EPIC_001_TST/S1-01",
        subtask_id="L2-auth",
        parent_id="S1-01",
        depth=2,
        parent_envelope=root_env,
        envelope={
            "scope_id": "local_private",
            "owns_paths_trie_prefix": ["src/auth/jwt/**"],
            "parent_budget_pool_id": "pool-S3-02",
            "parent_acceptance_sha256": acc_sha,
            "parent_claim_epoch": 3,
            "CNS_RUN_TOKEN": secret_run_token,
        },
        viewer=priv_viewer,
    )
    assert s2["ok"] is True
    assert s2["backend"] == "sqlite"

    # (a) Scope widening (local_private -> public) rejected!
    with pytest.raises(cns_cortex.CortexEnvelopeViolationError, match="scope widening"):
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id="L3-bad-scope",
            parent_id="L2-auth",
            depth=3,
            envelope={
                "scope_id": "public",
                "owns_paths_trie_prefix": ["src/auth/jwt/verify.py"],
                "parent_budget_pool_id": "pool-S3-02",
                "parent_acceptance_sha256": acc_sha,
                "parent_claim_epoch": 3,
                "CNS_RUN_TOKEN": secret_run_token,
            },
            viewer=priv_viewer,
        )

    # (b) Path widening (src/auth/jwt/** -> src/auth/**) rejected!
    with pytest.raises(cns_cortex.CortexEnvelopeViolationError, match="owns_paths_trie_prefix widening"):
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id="L3-bad-path",
            parent_id="L2-auth",
            depth=3,
            envelope={
                "scope_id": "local_private",
                "owns_paths_trie_prefix": ["src/auth/session.py"],
                "parent_budget_pool_id": "pool-S3-02",
                "parent_acceptance_sha256": acc_sha,
                "parent_claim_epoch": 3,
                "CNS_RUN_TOKEN": secret_run_token,
            },
            viewer=priv_viewer,
        )

    # (c) Budget pool drift rejected!
    with pytest.raises(cns_cortex.CortexEnvelopeViolationError, match="parent_budget_pool_id"):
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id="L3-bad-pool",
            parent_id="L2-auth",
            depth=3,
            envelope={
                "scope_id": "local_private",
                "owns_paths_trie_prefix": ["src/auth/jwt/verify.py"],
                "parent_budget_pool_id": "pool-hijacked",
                "parent_acceptance_sha256": acc_sha,
                "parent_claim_epoch": 3,
                "CNS_RUN_TOKEN": secret_run_token,
            },
            viewer=priv_viewer,
        )

    # (d) Acceptance SHA-256 drift rejected!
    with pytest.raises(cns_cortex.CortexEnvelopeViolationError, match="parent_acceptance_sha256"):
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id="L3-bad-acc",
            parent_id="L2-auth",
            depth=3,
            envelope={
                "scope_id": "local_private",
                "owns_paths_trie_prefix": ["src/auth/jwt/verify.py"],
                "parent_budget_pool_id": "pool-S3-02",
                "parent_acceptance_sha256": "b" * 64,
                "parent_claim_epoch": 3,
                "CNS_RUN_TOKEN": secret_run_token,
            },
            viewer=priv_viewer,
        )

    # (e) Stale parent_claim_epoch rejected!
    with pytest.raises(cns_cortex.CortexEnvelopeViolationError, match="parent_claim_epoch"):
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id="L3-bad-epoch",
            parent_id="L2-auth",
            depth=3,
            envelope={
                "scope_id": "local_private",
                "owns_paths_trie_prefix": ["src/auth/jwt/verify.py"],
                "parent_budget_pool_id": "pool-S3-02",
                "parent_acceptance_sha256": acc_sha,
                "parent_claim_epoch": 2,
                "CNS_RUN_TOKEN": secret_run_token,
            },
            viewer=priv_viewer,
        )

    # (f) Forged CNS_RUN_TOKEN rejected!
    with pytest.raises(cns_cortex.CortexEnvelopeViolationError, match="CNS_RUN_TOKEN"):
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id="L3-bad-token",
            parent_id="L2-auth",
            depth=3,
            envelope={
                "scope_id": "local_private",
                "owns_paths_trie_prefix": ["src/auth/jwt/verify.py"],
                "parent_budget_pool_id": "pool-S3-02",
                "parent_acceptance_sha256": acc_sha,
                "parent_claim_epoch": 3,
                "CNS_RUN_TOKEN": "rtok_FORGED",
            },
            viewer=priv_viewer,
        )

    # (g) Depth > 12 blocked mechanically via Lean #111 gate!
    chain_parent = "L2-auth"
    for d in range(3, 13):
        node_id = f"L{d}-chain"
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id=node_id,
            parent_id=chain_parent,
            depth=d,
            envelope={
                "scope_id": "local_private",
                "owns_paths_trie_prefix": ["src/auth/jwt/verify.py"],
                "parent_budget_pool_id": "pool-S3-02",
                "parent_acceptance_sha256": acc_sha,
                "parent_claim_epoch": 3,
                "CNS_RUN_TOKEN": secret_run_token,
            },
            viewer=priv_viewer,
        )
        chain_parent = node_id

    with pytest.raises(cns_cortex.CortexSubtaskLimitError) as exc_info:
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id="L13-overflow",
            parent_id=chain_parent,
            depth=13,
            envelope={
                "scope_id": "local_private",
                "owns_paths_trie_prefix": ["src/auth/jwt/verify.py"],
                "parent_budget_pool_id": "pool-S3-02",
                "parent_acceptance_sha256": acc_sha,
                "parent_claim_epoch": 3,
                "CNS_RUN_TOKEN": secret_run_token,
            },
            viewer=priv_viewer,
        )
    assert exc_info.value.gate_decision == "deny_depth_above_12"

    # Verify raw secret_run_token NEVER appears in plaintext in board.sqlite!
    board_db_bytes = (repo / ".cns-local" / "tier1" / "board.sqlite").read_bytes()
    wal_path = repo / ".cns-local" / "tier1" / "board.sqlite-wal"
    wal_bytes = wal_path.read_bytes() if wal_path.is_file() else b""
    assert secret_run_token.encode("utf-8") not in (board_db_bytes + wal_bytes)

    # PRIV-06 visibility: public viewer sees ZERO local_private subtasks.
    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))
    assert cns_cortex.list_cortex_subtasks(repo, goal_id="EPIC_001_TST/S1-01", viewer=pub_viewer)["count"] == 0
    assert cns_cortex.list_cortex_subtasks(repo, goal_id="EPIC_001_TST/S1-01", viewer=priv_viewer)["count"] == 11


def test_cortex_subtasks_jsonl_fallback_when_allow_plaintext_disk_index_false(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "nodisk_subtasks",
        config_dict={
            "repo_id": "nodisk_subtasks",
            "storage": {"allow_plaintext_disk_index": False},
        },
    )
    acc_sha = hashlib.sha256(b"jsonl_fallback_stmt").hexdigest()
    env = {
        "scope_id": "public",
        "owns_paths_trie_prefix": ["src/**"],
        "parent_budget_pool_id": "pool-jsonl",
        "parent_acceptance_sha256": acc_sha,
        "parent_claim_epoch": 1,
        "CNS_RUN_TOKEN": "tok-jsonl-1",
    }
    res = cns_cortex.spawn_cortex_subtask(
        repo,
        goal_id="G-JSONL",
        subtask_id="SG-2",
        parent_id="ROOT",
        depth=2,
        parent_envelope=env,
        envelope=env,
    )
    assert res["backend"] == "jsonl_fallback"
    assert list(repo.rglob("*.sqlite")) == []

    rcpt = json.dumps(
        {"schema": "cns.test", "status": "PASS", "exit_code": 0, "statement_sha256": acc_sha}
    ).encode("utf-8")
    cns_cortex.complete_cortex_subtask(
        repo,
        goal_id="G-JSONL",
        subtask_id="SG-2",
        receipt_bytes=rcpt,
        proof_tokens=12,
        check_time_ms=4.5,
    )
    roll = cns_cortex.rollup_cortex_subtasks(
        repo,
        goal_id="G-JSONL",
        expected_acceptance_sha256=acc_sha,
        expected_claim_epoch=1,
    )
    assert roll["ok"] is True
    assert roll["gate_decision"] == "allow_commit_and_supersede"
    assert list(repo.rglob("*.sqlite")) == []


def test_cortex_subtask_caps_and_spawn_stall_breaker(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "stall_breaker_repo")
    acc_sha = hashlib.sha256(b"stall_breaker_stmt").hexdigest()
    env = {
        "scope_id": "public",
        "owns_paths_trie_prefix": ["src/**"],
        "parent_budget_pool_id": "pool-sb",
        "parent_acceptance_sha256": acc_sha,
        "parent_claim_epoch": 1,
        "CNS_RUN_TOKEN": "tok-sb",
    }
    # Spawn 20 nodes in wave 1 + 12 nodes in wave 2 (32 total) with 0 verified completions -> allowed up to 32
    for i in range(32):
        w = 1 if i < 20 else 2
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="G-STALL",
            subtask_id=f"SB-{i:02d}",
            parent_id="ROOT",
            depth=2,
            wave=w,
            parent_envelope=env,
            envelope=env,
            check_spawn_stall_breaker=True,
        )
    # 33rd spawn across 2 waves with 0 verified completions trips freeze_spawn_stall_breaker!
    with pytest.raises(cns_cortex.CortexSubtaskLimitError) as sb_exc:
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="G-STALL",
            subtask_id="SB-33",
            parent_id="ROOT",
            depth=2,
            wave=2,
            parent_envelope=env,
            envelope=env,
            check_spawn_stall_breaker=True,
        )
    assert sb_exc.value.gate_decision == "freeze_spawn_stall_breaker"

    # Once 1 subtask is receipt-verified, stall breaker clears and allows spawning!
    rcpt = json.dumps(
        {"schema": "cns.test", "status": "PASS", "exit_code": 0, "statement_sha256": acc_sha}
    ).encode("utf-8")
    cns_cortex.complete_cortex_subtask(repo, goal_id="G-STALL", subtask_id="SB-00", receipt_bytes=rcpt)
    ok_33 = cns_cortex.spawn_cortex_subtask(
        repo,
        goal_id="G-STALL",
        subtask_id="SB-33",
        parent_id="ROOT",
        depth=2,
        wave=2,
        parent_envelope=env,
        envelope=env,
        check_spawn_stall_breaker=True,
    )
    assert ok_33["ok"] is True


# ---------------------------------------------------------------------------
# 4. 2,400 Depth-10 Subtasks, 0 Markdown Churn & Roll-Up-Only Cross-Model Review
# ---------------------------------------------------------------------------


def test_2400_depth_10_subtasks_zero_markdown_churn_and_rollup_only_review(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "subtree_2400")
    work_dir = repo / "specs" / "EPIC_001_TST" / "_cns" / "work"
    md_before = sorted(p.name for p in work_dir.glob("*.md"))
    assert md_before == ["S1-01.md"]

    acc_sha = hashlib.sha256(b"theorem big_conjecture : P -> Q").hexdigest()
    base_env = cns_cortex.SubtaskEnvelope.coerce(
        {
            "scope_id": "public",
            "owns_paths_trie_prefix": ["src/auth/**"],
            "parent_budget_pool_id": "pool-2400",
            "parent_acceptance_sha256": acc_sha,
            "parent_claim_epoch": 1,
            "CNS_RUN_TOKEN": "tok-2400",
        }
    )

    # Build a 2,400-node tree reaching depth 10:
    # - 1 spine from depth 2 -> depth 9 (8 nodes), including an OR/RACE decision node at depth 9
    #   with 2 racing depth-10 proof candidates (10 nodes total), plus 2,390 sibling subtasks
    #   distributed across depths 2..10 = exactly 2,400 subtasks!
    total_spawned = 0
    spine_prev = "S1-01"
    for d in range(2, 10):
        sid = f"SPINE-D{d}"
        kind = "RACE" if d == 9 else "AND"
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id=sid,
            parent_id=spine_prev,
            depth=d,
            node_kind=kind,
            parent_envelope=base_env if d == 2 else None,
            envelope={
                "scope_id": "public",
                "owns_paths_trie_prefix": [f"src/auth/mod_d{d}/**"] if d == 2 else ["src/auth/mod_d2/**"],
                "parent_budget_pool_id": "pool-2400",
                "parent_acceptance_sha256": acc_sha,
                "parent_claim_epoch": 1,
                "CNS_RUN_TOKEN": "tok-2400",
            },
        )
        total_spawned += 1
        spine_prev = sid

    # Two competing depth-10 racers under SPINE-D9 (RACE node):
    for racer_id in ("RACE-D10-LONG", "RACE-D10-SHORT"):
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-01",
            subtask_id=racer_id,
            parent_id="SPINE-D9",
            depth=10,
            envelope={
                "scope_id": "public",
                "owns_paths_trie_prefix": ["src/auth/mod_d2/proof.lean"],
                "parent_budget_pool_id": "pool-2400",
                "parent_acceptance_sha256": acc_sha,
                "parent_claim_epoch": 1,
                "CNS_RUN_TOKEN": "tok-2400",
            },
        )
        total_spawned += 1

    # Fill remaining 2,390 subtasks across depths 2..10 (239 chains of 10? No, 239 * 9 = 2151 + 239 = 2390!):
    # Let's spawn 265 depth-2 roots + leaves across depths 3..10 to hit exact 2,400 total!
    branch_idx = 0
    while total_spawned < 2400:
        branch_idx += 1
        b_prev = "S1-01"
        for d in range(2, 11):
            if total_spawned >= 2400:
                break
            sid = f"B{branch_idx:04d}-D{d}"
            cns_cortex.spawn_cortex_subtask(
                repo,
                goal_id="EPIC_001_TST/S1-01",
                subtask_id=sid,
                parent_id=b_prev,
                depth=d,
                parent_envelope=base_env if d == 2 else None,
                envelope={
                    "scope_id": "public",
                    "owns_paths_trie_prefix": ["src/auth/sub/**"],
                    "parent_budget_pool_id": "pool-2400",
                    "parent_acceptance_sha256": acc_sha,
                    "parent_claim_epoch": 1,
                    "CNS_RUN_TOKEN": "tok-2400",
                },
            )
            total_spawned += 1
            b_prev = sid

    assert total_spawned == 2400
    listed = cns_cortex.list_cortex_subtasks(repo, goal_id="EPIC_001_TST/S1-01")
    assert listed["count"] == 2400

    # ZERO _cns/work/*.md churn across 2,400 depth-10 subtasks!
    md_after = sorted(p.name for p in work_dir.glob("*.md"))
    assert md_after == ["S1-01.md"]
    assert list(repo.rglob("_cns/work/*.md")) == [work_dir / "S1-01.md"]

    # Execute hybrid subtask tree with deterministic leaf oracle + cross-model verifier at roll-up root ONLY!
    cross_model_calls: list[dict[str, Any]] = []

    def _leaf_oracle(subtask: dict[str, Any]) -> dict[str, Any]:
        sid = subtask["subtask_id"]
        if sid == "RACE-D10-LONG":
            return {
                "passed": True,
                "axiom_count": 0,
                "proof_tokens": 95,
                "check_time_ms": 18.0,
                "helper_lemmas": ["lemma_aux_from_superseded_racer"],
            }
        if sid == "RACE-D10-SHORT":
            return {
                "passed": True,
                "axiom_count": 0,
                "proof_tokens": 22,
                "check_time_ms": 9.0,
                "helper_lemmas": [],
            }
        return {
            "passed": True,
            "axiom_count": 0,
            "proof_tokens": 10,
            "check_time_ms": 2.0,
        }

    def _mock_cross_model_verifier(ctx: dict[str, Any]) -> dict[str, Any]:
        cross_model_calls.append(ctx)
        return {
            "passed": True,
            "auditor": "verifier-neon",
            "auditor_model_family": "google_gemini",
        }

    exec_res = autopilot.execute_hybrid_subtask_rollup(
        repo,
        goal_id="EPIC_001_TST/S1-01",
        parent_envelope=base_env,
        leaf_oracle_fn=_leaf_oracle,
        cross_model_verifier=_mock_cross_model_verifier,
        writer_model_family="anthropic_claude",
    )
    assert exec_res["ok"] is True
    assert exec_res["phase"] == "DONE"
    assert exec_res["leaf_llm_reviews"] == 0
    assert exec_res["rollup_llm_reviews"] == 1
    assert len(cross_model_calls) == 1
    assert cross_model_calls[0]["is_rollup_root"] is True
    assert cross_model_calls[0]["subtask_count"] == 2400
    assert cross_model_calls[0]["max_depth"] == 10

    # Verify RollUpDecisionNode selected RACE-D10-SHORT and retained helper lemma from RACE-D10-LONG!
    rollup_info = exec_res["rollup"]
    assert rollup_info["superseded_subtasks"] == ["RACE-D10-LONG"]
    assert rollup_info["retained_helper_lemmas"] == ["lemma_aux_from_superseded_racer"]
    expected_merkle = cns_cortex.fold_rollup_merkle_sha256(rollup_info["rollup_receipt"]["child_receipt_shas"])
    assert exec_res["merkle_rollup_sha256"] == expected_merkle

    # Verify _should_skip_leaf_cross_model_review policy directly
    assert autopilot._should_skip_leaf_cross_model_review({"subtask_depth": 3}, {"ok": True}) is True
    assert autopilot._should_skip_leaf_cross_model_review({"subtask_depth": 3}, {"ok": False}) is False
    assert autopilot._should_skip_leaf_cross_model_review({"subtask_depth": 1}, {"ok": True}) is False
    assert autopilot._should_skip_leaf_cross_model_review({"subtask_depth": 3, "gate": "G1"}, {"ok": True}) is False
    assert autopilot._should_skip_leaf_cross_model_review({}, {"ok": True}) is False


# ---------------------------------------------------------------------------
# 5. <1%-ETA Split-Before-Surge, Per-Squad Sharding & 750-Writer 1-Writer Coalescer
# ---------------------------------------------------------------------------


def test_split_before_surge_1000_fleet_and_750_concurrent_writers_zero_cas_collapse(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "surge_fleet")
    mirror = tmp_path / "shared_mirror.git"
    init_m = cns_multipod.init_pod_mirror(mirror, repo, prefer_reftable=True)
    assert init_m["ok"] is True

    # Publish structured worker ETA_CONFIDENCE fact reporting severe slowdown on critical node V-CRIT:
    cns_cortex.publish_fact(
        repo,
        fact_type="ETA_CONFIDENCE",
        target_key="subgoal:V-CRIT",
        payload={
            "estimated_remaining_s": 1800.0,
            "sigma_rem_s": 150.0,
            "confidence": 0.95,
        },
        author="worker-lead",
    )

    crit_metrics = [
        {
            "node_id": "V-CRIT",
            "target_key": "subgoal:V-CRIT",
            "time_remaining_s": 300.0,
            "remaining_subgoals": 25,
            "rolling_velocity_per_s": 0.015,
            "rewind_count": 2,
            "slack_s": 0.0,
        },
        {
            "node_id": "V-HIGH-SLACK",
            "time_remaining_s": 5000.0,
            "remaining_subgoals": 4,
            "rolling_velocity_per_s": 0.05,
            "slack_s": 3600.0,
        },
    ]

    t0 = 1_750_000_000.0
    # Tick 1 (t0): P(on_time) < 0.01, consecutive_ticks=1, dwell=0s -> holds without surging!
    s1 = cns_multipod.evaluate_split_before_surge_tick(
        repo,
        total_fleet_workers=1000,
        node_metrics=crit_metrics,
        max_agents_per_pod=150,
        now_ts=t0,
    )
    assert s1["bottleneck_node"] == "V-CRIT"
    assert s1["bottleneck_p_on_time"] < 0.01
    assert s1["dwell_ready"] is False
    assert s1["surge_workers"] == 0

    # Tick 2 (t0 + 60s): consecutive_ticks=2, dwell=60s (< 120s) -> still dwelling!
    s2 = cns_multipod.evaluate_split_before_surge_tick(
        repo,
        total_fleet_workers=1000,
        node_metrics=crit_metrics,
        max_agents_per_pod=150,
        now_ts=t0 + 60.0,
    )
    assert s2["dwell_ready"] is False
    assert s2["surge_workers"] == 0

    # Non-green budget check at Tick 3 (t0 + 125s, spend_band="amber"): blocked by Lean #111 gate!
    s_amber = cns_multipod.evaluate_split_before_surge_tick(
        repo,
        total_fleet_workers=1000,
        node_metrics=crit_metrics,
        spend_band="amber",
        max_agents_per_pod=150,
        now_ts=t0 + 125.0,
    )
    assert s_amber["dwell_ready"] is True
    assert s_amber["gate_decision"] == "deny_non_green_budget_surge"
    assert s_amber["surge_workers"] == 0

    # Green budget ramp: max 25%/tick (+250/tick) up to 75% (750) keeping >= 20% (>= 200) reserve!
    s_r1 = cns_multipod.evaluate_split_before_surge_tick(
        repo,
        total_fleet_workers=1000,
        node_metrics=crit_metrics,
        spend_band="green",
        max_agents_per_pod=150,
        now_ts=t0 + 130.0,
    )
    assert s_r1["gate_decision"] == "allow_split_before_surge"
    assert s_r1["surge_workers"] == 250
    assert s_r1["split_before_surge"] is True
    assert s_r1["subpod_count"] == math.ceil(250 / 150) == 2

    s_r2 = cns_multipod.evaluate_split_before_surge_tick(
        repo,
        total_fleet_workers=1000,
        node_metrics=crit_metrics,
        spend_band="green",
        max_agents_per_pod=150,
        now_ts=t0 + 160.0,
    )
    assert s_r2["surge_workers"] == 500
    assert s_r2["subpod_count"] == math.ceil(500 / 150) == 4

    s_r3 = autopilot.run_autopilot_scale_and_surge_tick(
        repo,
        total_fleet_workers=1000,
        node_metrics=crit_metrics,
        spend_band="green",
        max_agents_per_pod=150,
        now_ts=t0 + 190.0,
    )["surge"]
    assert s_r3["surge_workers"] == 750
    assert s_r3["non_surge_reserve_workers"] == 250 >= 200

    # Further tick stays clamped at 75% (750), never starving the >= 20% non-surge reserve:
    s_r4 = cns_multipod.evaluate_split_before_surge_tick(
        repo,
        total_fleet_workers=1000,
        node_metrics=crit_metrics,
        spend_band="green",
        max_agents_per_pod=150,
        now_ts=t0 + 220.0,
    )
    assert s_r4["surge_workers"] == 750
    assert s_r4["split_before_surge"] is True
    assert s_r4["subpod_count"] == math.ceil(750 / 150) == 5
    assert s_r4["max_writers_per_ref"] <= 16
    assert len(s_r4["worker_assignments"]) == 750

    for vpod in s_r4["virtual_subpods"]:
        assert vpod["assigned_workers"] <= 150
        for sq in vpod["squads"]:
            assert sq["writer_count"] <= 16

    # Stress-test 750 concurrent surging writers pushing facts simultaneously to the shared bare mirror
    # across the 5 virtual sub-pods and 50 per-squad Cortex refs via the 1-writer 250ms coalescer!
    assignments = s_r4["worker_assignments"]

    def _push_one_writer(assignment: dict[str, Any]) -> int:
        w_idx = int(assignment["worker_index"])
        sync_client = cns_cortex_sync.GitRefCortexSync(
            repo,
            mirror,
            pod_id=str(assignment["subpod_id"]),
            squad_id=str(assignment["squad_id"]),
            coalesce_window_ms=25.0,
        )
        res = sync_client.push_facts(
            [
                {
                    "seq": w_idx + 1,
                    "origin_seq": w_idx + 1,
                    "fact_id": f"CTX-SURGE-{w_idx:05d}",
                    "fact_type": "NEEDED_LEMMA",
                    "target_key": f"subgoal:V-CRIT.step_{w_idx:04d}",
                    "scope_id": "public",
                    "author": f"surger-{w_idx:04d}",
                    "payload": {"step": w_idx},
                }
            ]
        )
        return int(res["pushed"])

    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
        pushed_counts = list(pool.map(_push_one_writer, assignments))

    assert sum(pushed_counts) == 750
    cstats = cns_cortex_sync.get_mirror_coalescer_stats(mirror)
    assert cstats["requests_submitted"] == 750
    assert cstats["cas_collapses"] == 0
    assert cstats["requests_coalesced"] > 0

    # Verify a consumer pod pulls all 750 facts across all 50 per-squad Cortex refs with zero loss!
    reader_pod = _init_git_repo(tmp_path / "reader_pod", "reader-pod")
    reader_sync = cns_cortex_sync.GitRefCortexSync(reader_pod, mirror, pod_id="pod-reader")
    pulled = reader_sync.pull_facts(since_seq=0, scope_id="public", limit=1000)
    assert len(pulled) == 750
    pulled_ids = {rec["fact_id"] for rec in pulled}
    assert pulled_ids == {f"CTX-SURGE-{i:05d}" for i in range(750)}
