"""Tests for S1-01 (Scale & Workload Advisor) and S1-02 (Autopilot Micro-Swarm Step Routing)."""

from __future__ import annotations

import ast
import itertools
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
AUTOPILOT_DIR = ROOT / "modules" / "autopilot"
for _p in (str(FRAMEWORK), str(AUTOPILOT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import autopilot  # noqa: E402
import cns_action_policy  # noqa: E402
import cns_autopilot_kernel  # noqa: E402
import cns_init  # noqa: E402
import cns_scale_advisor  # noqa: E402
import cns_security  # noqa: E402
import cns_storage  # noqa: E402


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


def _write_card(
    epic_dir: Path,
    card_id: str,
    *,
    title: str = "General task",
    status: str = "todo",
    owner: str = "",
    tags: list[str] | None = None,
    scope_id: str = "public",
    body: str = "",
    extra_fm: dict | None = None,
) -> Path:
    meta_dir = epic_dir / "_cns"
    work_dir = meta_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    ep_md = meta_dir / "EPIC.md"
    if not ep_md.exists():
        ep_md.write_text("---\nid: EPIC_TEST\nscope_id: public\n---\n# Test Epic\n", encoding="utf-8")
    lines = [
        "---",
        f"id: {card_id}",
        f"title: {json.dumps(title)}",
        f"status: {status}",
        f"scope_id: {scope_id}",
    ]
    if owner:
        lines.append(f"owner: {owner}")
    if tags:
        lines.append(f"tags: {json.dumps(tags)}")
    for k, v in (extra_fm or {}).items():
        lines.append(f"{k}: {json.dumps(v)}")
    lines.append("---")
    lines.append(body or f"# {card_id}")
    p = work_dir / f"{card_id}.md"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _snapshot_tree(root: Path) -> dict[str, tuple[int, int]]:
    snap: dict[str, tuple[int, int]] = {}
    for p in sorted(root.rglob("*")):
        if ".git" in p.parts:
            continue
        if p.is_file() and not p.is_symlink():
            st = p.stat()
            snap[str(p.relative_to(root))] = (st.st_size, st.st_mtime_ns)
    return snap


# ---------------------------------------------------------------------------
# S1-01: Static Hygiene & Pure Gate Tests
# ---------------------------------------------------------------------------


def test_scale_advisor_zero_network_zero_raw_io_zero_modules_import() -> None:
    src = (FRAMEWORK / "cns_scale_advisor.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    banned_imports = {
        "socket",
        "ssl",
        "http",
        "http.client",
        "http.server",
        "urllib",
        "urllib.parse",
        "urllib.request",
        "urllib.error",
        "requests",
        "httpx",
        "aiohttp",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name not in banned_imports, f"Disallowed import: {alias.name}"
                assert not alias.name.startswith("modules"), f"Disallowed modules import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert mod not in banned_imports, f"Disallowed from-import: {mod}"
            assert not mod.startswith("modules"), f"Disallowed modules from-import: {mod}"
        elif isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            assert name not in {"open", "read_text", "write_text", "read_bytes", "write_bytes", "atomic_write_text"}, (
                f"Disallowed raw IO call: {name}"
            )


def test_evaluate_scale_advisor_gate_all_32_states() -> None:
    seen = set()
    for above, configured, dismissed, privacy_ok, read_only in itertools.product((False, True), repeat=5):
        got = cns_scale_advisor.evaluate_scale_advisor_gate(
            above_threshold=above,
            feature_already_configured=configured,
            hint_dismissed=dismissed,
            privacy_scope_allowed=privacy_ok,
            read_only_mode=read_only,
        )
        assert got in cns_scale_advisor.VALID_SCALE_ADVISOR_DECISIONS
        seen.add(got)
        if not read_only:
            expected = "deny_write_mode"
        elif not privacy_ok:
            expected = "deny_privacy_scope"
        elif not above:
            expected = "skip_below_threshold"
        elif configured:
            expected = "skip_configured"
        elif dismissed:
            expected = "skip_dismissed"
        else:
            expected = "recommend"
        assert got == expected
    assert seen == set(cns_scale_advisor.VALID_SCALE_ADVISOR_DECISIONS)


def test_evaluate_autopilot_micro_swarm_gate_all_256_states() -> None:
    seen = set()
    for (
        opt_in,
        ks_clear,
        exec_req,
        ap_ok,
        budget_ok,
        quarantine_ok,
        mutation_req,
        remote_clamped,
    ) in itertools.product((False, True), repeat=8):
        got = cns_autopilot_kernel.evaluate_autopilot_micro_swarm_gate(
            opt_in_enabled=opt_in,
            kill_switch_clear=ks_clear,
            execute_requested=exec_req,
            action_policy_approved=ap_ok,
            budget_reserved=budget_ok,
            quarantine_enforced=quarantine_ok,
            mutation_requested=mutation_req,
            remote_private_clamped=remote_clamped,
        )
        assert got in cns_autopilot_kernel.VALID_AUTOPILOT_MICRO_SWARM_DECISIONS
        seen.add(got)
        if not ks_clear:
            expected = "deny_kill_switch"
        elif mutation_req:
            expected = "deny_mutation_authority"
        elif not opt_in:
            expected = "deny_not_opted_in"
        elif not quarantine_ok:
            expected = "deny_missing_quarantine"
        elif not remote_clamped:
            expected = "deny_privacy_unclamped"
        elif not exec_req:
            expected = "allow_dry_run"
        elif not ap_ok:
            expected = "deny_action_policy"
        elif not budget_ok:
            expected = "deny_budget_unreserved"
        else:
            expected = "allow_execute_quarantined"
        assert got == expected
    assert seen == set(cns_autopilot_kernel.VALID_AUTOPILOT_MICRO_SWARM_DECISIONS)


# ---------------------------------------------------------------------------
# S1-01: Workload Thresholds, Dismissal, Privacy & Read-Only Tests
# ---------------------------------------------------------------------------


def test_scale_advisor_zero_noise_below_thresholds_and_read_only(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    now = time.time()
    sessions = {
        f"s{i}": {"session_id": f"s{i}", "agent": f"a{i}", "status": "active", "expires_at": now + 600}
        for i in range(7)
    }
    _write_json(repo / ".cns-board" / "presence.json", {"sessions": sessions})
    ep = repo / "specs" / "EPIC_001_TST"
    for i in range(19):
        _write_card(ep, f"INB-{i:03d}", title=f"Inbox item {i}", status="untriaged")
    _write_json(
        repo / ".cns-local" / "models.json",
        {"profiles": {"local1": {"provider": "ollama", "base_url": "http://127.0.0.1:11434"}}},
        mode=0o600,
    )
    before = _snapshot_tree(repo)
    advisories = cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now)
    after = _snapshot_tree(repo)
    assert advisories == []
    assert before == after
    assert cns_scale_advisor.format_scale_advisories_text(advisories) == ""
    assert cns_scale_advisor.evaluate_scale_advisories(repo, read_only_mode=False, now_epoch=now) == []


def test_scale_advisor_topology_presets_and_configured_suppression(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    now = time.time()
    # 7 presence + 1 ambient + 1 expired = 8 active (expired excluded)
    sessions = {
        f"s{i}": {"session_id": f"s{i}", "agent": f"a{i}", "status": "active", "expires_at": now + 300}
        for i in range(7)
    }
    sessions["expired"] = {"session_id": "expired", "agent": "old", "status": "active", "expires_at": now - 10}
    sessions["done"] = {"session_id": "done", "agent": "finished", "status": "completed", "expires_at": now + 300}
    _write_json(repo / ".cns-board" / "presence.json", {"sessions": sessions})
    _write_json(
        repo / ".cns-local" / "ambient.json",
        {"sessions": {"amb1": {"session_id": "amb1", "agent": "amb-agent", "status": "active", "expires_at": now + 300}}},
    )

    advs = cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now)
    topo = [a for a in advs if a["hint_id"] == "scale_advisor_topology"]
    assert len(topo) == 1
    assert topo[0]["observed"] == 8
    assert topo[0]["recommended_preset"] == "hierarchical"
    assert topo[0]["command"] == "cns topology plan --preset hierarchical --json"
    text = cns_scale_advisor.format_scale_advisories_text(advs)
    assert "cns topology plan --preset hierarchical --json" in text

    # Bump to 12 active agents via active card claims -> peer_to_peer_groups
    ep = repo / "specs" / "EPIC_002_BIG"
    for i in range(4):
        _write_card(ep, f"W-{i:03d}", status="in_progress", owner=f"claim-worker-{i}")
    advs_12 = cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now)
    topo_12 = [a for a in advs_12 if a["hint_id"] == "scale_advisor_topology"]
    assert len(topo_12) == 1
    assert topo_12[0]["observed"] == 12
    assert topo_12[0]["recommended_preset"] == "peer_to_peer_groups"
    assert topo_12[0]["command"] == "cns topology plan --preset peer_to_peer_groups --json"

    # Inline topology config suppresses advisory
    cfg = repo / "cns" / "cns_repo_config.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("topology:\n  preset: hierarchical\n", encoding="utf-8")
    assert all(a["hint_id"] != "scale_advisor_topology" for a in cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now))

    # cns/topology.yaml also suppresses advisory
    cfg.write_text("runtime: cli\n", encoding="utf-8")
    (repo / "cns" / "topology.yaml").write_text("preset: peer_to_peer_groups\n", encoding="utf-8")
    assert all(a["hint_id"] != "scale_advisor_topology" for a in cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now))


def test_scale_advisor_micro_swarm_and_privacy_filtering(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    ep_pub = repo / "specs" / "EPIC_010_PUB"
    ep_priv = repo / "specs" / "EPIC_011_PRIV"
    (ep_priv / "_cns").mkdir(parents=True, exist_ok=True)
    (ep_priv / "_cns" / "EPIC.md").write_text("---\nid: EPIC_PRIV\nscope_id: local_private\n---\n", encoding="utf-8")

    # 15 public triage/inbox items + 10 private rubric items = 25 total
    for i in range(15):
        _write_card(ep_pub, f"INB-{i:03d}", title=f"Triage bug {i}", status="untriaged")
    for i in range(10):
        _write_card(ep_priv, f"RUB-{i:03d}", title=f"Rubric score eval {i}", status="todo", scope_id="local_private")

    # Local CLI sees all 25 -> recommends triage (15 inbox vs 10 rubric)
    adv_local = cns_scale_advisor.evaluate_scale_advisories(repo)
    msw_local = [a for a in adv_local if a["hint_id"] == "scale_advisor_micro_swarm"]
    assert len(msw_local) == 1
    assert msw_local[0]["observed"] == 25
    assert msw_local[0]["recommended_primitive"] == "triage"
    assert msw_local[0]["dry_run_only"] is True
    assert "cns micro-swarm run --primitive triage" in msw_local[0]["command"]

    # Public viewer / exclude_private sees only 15 (< 20) -> suppressed (zero leakage!)
    pub_viewer = cns_storage.ViewerContext(viewer_id="public_user", visible=frozenset({"public"}))
    assert cns_scale_advisor.evaluate_scale_advisories(repo, viewer=pub_viewer) == []
    assert cns_scale_advisor.evaluate_scale_advisories(repo, exclude_private=True) == []

    # Add 20 public rubric items -> recommends rubric_judge even for public viewer
    for i in range(20):
        _write_card(ep_pub, f"EVAL-{i:03d}", title=f"Rubric score criteria {i}", status="todo")
    adv_pub = cns_scale_advisor.evaluate_scale_advisories(repo, viewer=pub_viewer)
    msw_pub = [a for a in adv_pub if a["hint_id"] == "scale_advisor_micro_swarm"]
    assert len(msw_pub) == 1
    assert msw_pub[0]["observed"] == 35
    assert msw_pub[0]["recommended_primitive"] == "rubric_judge"
    assert "cns micro-swarm run --primitive rubric_judge" in msw_pub[0]["command"]


def test_scale_advisor_replica_pool_privacy_and_metadata_exclusion(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    _write_json(
        repo / ".cns-local" / "models.json",
        {
            "profiles": {
                "vllm_a": {"provider": "vllm", "base_url": "http://127.0.0.1:8000/v1"},
                "lan_b": {"provider": "openai_compat", "base_url": "http://192.168.1.50:8001/v1"},
                "cloud": {"provider": "openai", "base_url": "https://api.openai.com/v1"},
                "meta": {"provider": "custom", "base_url": "http://169.254.169.254/latest/meta-data"},
            }
        },
        mode=0o600,
    )
    adv = cns_scale_advisor.evaluate_scale_advisories(repo)
    pool = [a for a in adv if a["hint_id"] == "scale_advisor_replica_pool"]
    assert len(pool) == 1
    assert pool[0]["observed"] == 2
    assert pool[0]["command"] == "cns models pool status --json"

    # Public viewer / exclude_private must NEVER leak local endpoint advisory
    pub_viewer = cns_storage.ViewerContext(viewer_id="public_user", visible=frozenset({"public"}))
    assert cns_scale_advisor.evaluate_scale_advisories(repo, viewer=pub_viewer) == []
    assert cns_scale_advisor.evaluate_scale_advisories(repo, exclude_private=True) == []

    # Configured replica_pool suppresses advisory
    _write_json(
        repo / ".cns-local" / "models.json",
        {
            "profiles": {
                "vllm_a": {"provider": "vllm", "base_url": "http://127.0.0.1:8000/v1"},
                "vllm_b": {"provider": "vllm", "base_url": "http://127.0.0.1:8001/v1"},
            },
            "replica_pool": {"replicas": [{"replica_id": "r1", "base_url": "http://127.0.0.1:8000/v1"}]},
        },
        mode=0o600,
    )
    assert cns_scale_advisor.evaluate_scale_advisories(repo) == []


def test_scale_advisor_dismissal_config_and_symlink_refusal(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    # Verify all 3 IDs registered in cns_init.JIT_HINT_CATALOG
    for hid in cns_scale_advisor.SCALE_ADVISOR_HINT_IDS:
        assert hid in cns_init.JIT_HINT_CATALOG

    # Custom threshold via scale_advisor config
    cfg = repo / "cns" / "cns_repo_config.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        "scale_advisor:\n  concurrent_agents_threshold: 2\n  backlog_queue_threshold: 3\n  local_endpoints_threshold: 2\n",
        encoding="utf-8",
    )
    now = time.time()
    _write_json(
        repo / ".cns-board" / "presence.json",
        {
            "sessions": {
                "a1": {"session_id": "a1", "agent": "a1", "status": "active", "expires_at": now + 600},
                "a2": {"session_id": "a2", "agent": "a2", "status": "active", "expires_at": now + 600},
            }
        },
    )
    ep = repo / "specs" / "EPIC_020_SM"
    for i in range(3):
        _write_card(ep, f"INB-{i:03d}", status="untriaged")
    _write_json(
        repo / ".cns-local" / "models.json",
        {
            "profiles": {
                "r1": {"provider": "vllm", "base_url": "http://127.0.0.1:8000"},
                "r2": {"provider": "ollama", "base_url": "http://127.0.0.1:11434"},
            }
        },
        mode=0o600,
    )

    assert len(cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now)) == 3

    # Dismiss one hint and verify 0o600 state file
    res = cns_init.dismiss_hint(repo, "scale_advisor_topology")
    assert res["ok"] is True
    assert cns_init.is_hint_dismissed(repo, "scale_advisor_topology") is True
    hints_file = cns_init.hints_state_path(repo)
    assert stat.S_IMODE(hints_file.stat().st_mode) == 0o600

    rem = cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now)
    assert {a["hint_id"] for a in rem} == {"scale_advisor_micro_swarm", "scale_advisor_replica_pool"}

    all_inc = cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now, include_dismissed=True)
    assert len(all_inc) == 3
    topo_inc = next(a for a in all_inc if a["hint_id"] == "scale_advisor_topology")
    assert topo_inc["dismissed"] is True
    assert topo_inc["gate_decision"] == "skip_dismissed"

    # dismiss_hint("all") suppresses remaining scale_advisor_* hints too
    cns_init.dismiss_hint(repo, "all")
    assert cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now) == []

    # Symlinked models.json must be refused cleanly
    cns_init.reset_hints(repo)
    outside = tmp_path / "outside_models.json"
    _write_json(
        outside,
        {
            "profiles": {
                "r1": {"provider": "vllm", "base_url": "http://127.0.0.1:8000"},
                "r2": {"provider": "vllm", "base_url": "http://127.0.0.1:8001"},
            }
        },
        mode=0o600,
    )
    models_link = repo / ".cns-local" / "models.json"
    models_link.unlink()
    models_link.symlink_to(outside)
    adv_sym = cns_scale_advisor.evaluate_scale_advisories(repo, now_epoch=now)
    assert all(a["hint_id"] != "scale_advisor_replica_pool" for a in adv_sym)


# ---------------------------------------------------------------------------
# S1-02: Autopilot Micro-Swarm Step Routing & Execution Tests
# ---------------------------------------------------------------------------


def _sample_items() -> list[dict]:
    return [{"agent_id": "t1", "role": "triager", "prompt": "Classify bug #42: crash on empty list."}]


def _write_action_policy(repo: Path, yaml_text: str) -> None:
    p = repo / "cns" / "action_policy.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml_text, encoding="utf-8")


def test_resolve_autopilot_step_class_route_micro_swarm(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    # Default implement behavior unchanged when composition unconfigured
    assert autopilot.resolve_autopilot_step_class_route(repo, step_class="implement") is None

    # micro_swarm denied by default without opt-in
    denied = autopilot.resolve_autopilot_step_class_route(repo, step_class="micro_swarm", primitive="triage")
    assert denied is not None and denied["ok"] is False
    assert denied["gate_decision"] == "deny_not_opted_in"
    assert denied["can_mutate"] is False and denied["can_claim"] is False

    # Invalid primitive rejected
    bad_prim = autopilot.resolve_autopilot_step_class_route(
        repo,
        step_class="micro_swarm",
        primitive="rm_rf_repo",
        opt_in=True,
    )
    assert bad_prim is not None and bad_prim["ok"] is False
    assert bad_prim["gate_decision"] == "deny_invalid_micro_swarm_primitive"

    # Opt-in allows all 6 primitives as dry-run advisory with zero mutation authority
    for prim in ("triage", "screen", "rubric_judge", "ensemble", "red_team", "duel_par"):
        routed = autopilot.resolve_autopilot_step_class_route(
            repo,
            step_class="micro_swarm",
            primitive=prim,
            repo_config={"autopilot": {"allow_micro_swarm_steps": True}},
        )
        assert routed is not None and routed["ok"] is True
        assert routed["gate_decision"] == "allow_dry_run"
        assert routed["primitive"] == prim
        assert routed["dry_run_default"] is True
        assert routed["can_mutate"] is False
        assert routed["can_claim"] is False
        assert routed["mutation_authority"] == "none"
        assert routed["owner_authorized_remote_private"] is False

    # master_policy clamp disables opt-in even if repo_config enables it
    clamped = autopilot.resolve_autopilot_step_class_route(
        repo,
        step_class="micro_swarm",
        primitive="triage",
        opt_in=True,
        master_policy={"autopilot": {"allow_micro_swarm_steps": False}},
    )
    assert clamped is not None and clamped["ok"] is False
    assert clamped["gate_decision"] == "deny_not_opted_in"


def test_run_autopilot_micro_swarm_step_safety_gates(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    items = _sample_items()
    calls = {"n": 0}

    def _fake_llm(**_kwargs):
        calls["n"] += 1
        return {
            "ok": True,
            "text": json.dumps({"label": "p1", "confidence": 0.9, "rationale": "Crash on empty input"}),
            "model": "local-test-model",
            "input_tokens": 50,
            "output_tokens": 25,
            "cost_usd": 0.0,
        }

    # Not opted in
    r_no_opt = autopilot.run_autopilot_micro_swarm_step(
        repo, primitive="triage", items=items, llm_callable=_fake_llm
    )
    assert r_no_opt["ok"] is False and r_no_opt["gate_decision"] == "deny_not_opted_in"
    assert calls["n"] == 0

    # Opt-in + default execute=False -> $0 dry-run, zero LLM calls
    r_dry = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        repo_config={"autopilot": {"allow_micro_swarm_steps": True}},
        llm_callable=_fake_llm,
    )
    assert r_dry["ok"] is True
    assert r_dry["mode"] == "dry_run"
    assert r_dry["gate_decision"] == "allow_dry_run"
    assert r_dry["network_calls"] == 0
    assert r_dry["total_cost_usd"] == 0.0
    assert r_dry["can_mutate"] is False and r_dry["can_claim"] is False
    assert calls["n"] == 0

    # Mutation authority refused
    for kw in ({"allow_writes": True}, {"allow_claims": True}, {"mutation_authority": True}):
        r_mut = autopilot.run_autopilot_micro_swarm_step(
            repo, primitive="triage", items=items, opt_in=True, execute=True, llm_callable=_fake_llm, **kw
        )
        assert r_mut["ok"] is False and r_mut["gate_decision"] == "deny_mutation_authority"
    assert calls["n"] == 0

    # Quarantine disabled refused
    r_no_q = autopilot.run_autopilot_micro_swarm_step(
        repo, primitive="triage", items=items, opt_in=True, quarantine_enforced=False, llm_callable=_fake_llm
    )
    assert r_no_q["ok"] is False and r_no_q["gate_decision"] == "deny_missing_quarantine"

    # PRIV-06 unclamped remote private refused
    r_priv = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        opt_in=True,
        owner_authorized_remote_private=True,
        llm_callable=_fake_llm,
    )
    assert r_priv["ok"] is False and r_priv["gate_decision"] == "deny_privacy_unclamped"

    # Tightening-only pre-flight hints refuse execute
    r_ap = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        opt_in=True,
        execute=True,
        action_policy_approved=False,
        llm_callable=_fake_llm,
    )
    assert r_ap["ok"] is False and r_ap["gate_decision"] == "deny_action_policy"

    r_bud = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        opt_in=True,
        execute=True,
        budget_reserved=False,
        llm_callable=_fake_llm,
    )
    assert r_bud["ok"] is False and r_bud["gate_decision"] == "deny_budget_unreserved"
    assert calls["n"] == 0

    # Kill switch before dispatch
    r_ks_pre = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        opt_in=True,
        execute=True,
        kill_switch_check=lambda: True,
        llm_callable=_fake_llm,
    )
    assert r_ks_pre["ok"] is False and r_ks_pre["gate_decision"] == "deny_kill_switch"
    assert calls["n"] == 0


def test_run_autopilot_micro_swarm_step_action_policy_quarantine_and_midrun_kill(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    _write_action_policy(
        repo,
        "\n".join(
            [
                "schema_version: 1",
                "default_effect: deny",
                "rules:",
                "  - id: ask_msw",
                "    effect: ask",
                "    effect_classes: [spend]",
                "    tools: [cns_micro_swarm_run]",
            ]
        )
        + "\n",
    )
    items = _sample_items()
    calls = {"n": 0}

    def _fake_llm(**_kwargs):
        calls["n"] += 1
        return {
            "ok": True,
            "text": json.dumps({"label": "p1", "confidence": 0.95, "rationale": "Verified crash"}),
            "model": "local-test-model",
            "input_tokens": 60,
            "output_tokens": 30,
            "cost_usd": 0.0,
        }

    # Execute without approval token fails closed via ActionPolicy
    r_denied = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        opt_in=True,
        execute=True,
        is_paid=False,
        llm_callable=_fake_llm,
    )
    assert r_denied["ok"] is False
    assert r_denied["gate_decision"] == "deny_action_policy"
    assert r_denied.get("request_id")
    assert calls["n"] == 0

    # Approve single-use token and execute -> strictly quarantined output
    approved = cns_action_policy.approve_action(repo, r_denied["request_id"], approver="human-owner")
    token = approved["approval_token"]
    r_ok = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        opt_in=True,
        execute=True,
        approval_token=token,
        is_paid=False,
        llm_callable=_fake_llm,
    )
    assert r_ok["ok"] is True
    assert r_ok["gate_decision"] == "allow_execute_quarantined"
    assert r_ok["trust_tier"] == cns_security.MICRO_SWARM_TRUST_TIER
    assert r_ok["mutation_authority"] == "none"
    assert r_ok["can_mutate"] is False
    assert r_ok["can_claim"] is False
    assert r_ok["owner_authorized_remote_private"] is False
    assert len(r_ok["results"]) == 1
    row = r_ok["results"][0]
    assert row["fenced_text"].startswith("<untrusted_micro_swarm ")
    assert row["fenced_text"].endswith("</untrusted_micro_swarm>")
    assert row["can_mutate"] is False and row["can_claim"] is False
    assert calls["n"] == 1

    # Replaying the same single-use token is refused
    r_replay = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        opt_in=True,
        execute=True,
        approval_token=token,
        is_paid=False,
        llm_callable=_fake_llm,
    )
    assert r_replay["ok"] is False
    assert r_replay["gate_decision"] == "deny_action_policy"
    assert calls["n"] == 1

    # Kill switch tripping mid-execution discards outputs fail-closed
    ks_state = {"tripped": False}

    def _trip_midrun(**_kwargs):
        ks_state["tripped"] = True
        return _fake_llm()

    r_req2 = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        opt_in=True,
        execute=True,
        is_paid=False,
        llm_callable=_trip_midrun,
    )
    token2 = cns_action_policy.approve_action(repo, r_req2["request_id"], approver="human-owner")["approval_token"]
    r_mid = autopilot.run_autopilot_micro_swarm_step(
        repo,
        primitive="triage",
        items=items,
        opt_in=True,
        execute=True,
        approval_token=token2,
        is_paid=False,
        kill_switch_check=lambda: ks_state["tripped"],
        llm_callable=_trip_midrun,
    )
    assert r_mid["ok"] is False
    assert r_mid["gate_decision"] == "deny_kill_switch"
    assert r_mid["results"] == []
    assert r_mid["succeeded"] == 0
    assert r_mid["can_mutate"] is False and r_mid["can_claim"] is False


def test_scale_advisor_public_viewer_ignores_private_dismissals(tmp_path: Path) -> None:
    import cns_storage_git

    repo = _init_git_repo(tmp_path, "public_viewer_repo")
    cns_init.dismiss_hint(repo, "scale_advisor_topology")
    store = cns_storage_git.GitPlainStore(repo)

    # Local CLI viewer (has local_private clearance) sees the dismissal.
    local_dismissed = cns_scale_advisor._load_dismissed_hint_ids(
        repo,
        store,
        cns_storage.ViewerContext.local_cli(),
    )
    assert "scale_advisor_topology" in local_dismissed

    # Public viewer (no local_private clearance) MUST return empty set without escalating.
    public_viewer = cns_storage.ViewerContext.public_only()
    pub_dismissed = cns_scale_advisor._load_dismissed_hint_ids(repo, store, public_viewer)
    assert pub_dismissed == set()

    # exclude_private=True MUST also return empty set even for local CLI viewer.
    excl_dismissed = cns_scale_advisor._load_dismissed_hint_ids(
        repo,
        store,
        cns_storage.ViewerContext.local_cli(),
        exclude_private=True,
    )
    assert excl_dismissed == set()


def test_scale_advisor_cli_e2e_hints_next_and_doctor_doc25(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path, "cli_e2e_repo")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "project:\n  name: cli-e2e-repo\nscale_advisor:\n  enabled: true\n  concurrent_agents_threshold: 2\n",
        encoding="utf-8",
    )
    (repo / "specs" / "EPIC_001_TST" / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    sessions = {
        f"worker-{i}@localhost": {
            "agent": f"worker-{i}",
            "host": "localhost",
            "status": "active",
            "last_seen": now_iso,
        }
        for i in range(3)
    }
    _write_json(repo / ".cns-board" / "presence.json", {"schema_version": 1, "sessions": sessions})

    epic_py = str(FRAMEWORK / "epic.py")
    env = dict(os.environ)
    env["CNS_DISABLE_DOTENV"] = "1"

    # 1. cns hints list --json
    p_hints = subprocess.run(
        [sys.executable, epic_py, "hints", "list", "--repo", str(repo), "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert p_hints.returncode == 0, p_hints.stderr or p_hints.stdout
    hints_data = json.loads(p_hints.stdout)
    assert hints_data["ok"] is True
    assert any(a["hint_id"] == "scale_advisor_topology" for a in hints_data["scale_advisories"])
    assert hints_data["scale_metrics"]["active_agent_count"] == 3

    # 2. cns next --json
    p_next = subprocess.run(
        [sys.executable, epic_py, "next", "--repo", str(repo), "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert p_next.returncode == 0, p_next.stderr or p_next.stdout
    next_data = json.loads(p_next.stdout)
    assert any(a["hint_id"] == "scale_advisor_topology" for a in next_data.get("advisories", []))

    # 3. cns doctor --no-global --json (DOC-25)
    p_doc = subprocess.run(
        [sys.executable, epic_py, "doctor", "--repo", str(repo), "--no-global", "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert p_doc.returncode in (0, 1), p_doc.stderr or p_doc.stdout
    doc_data = json.loads(p_doc.stdout)
    doc25 = [f for f in doc_data.get("findings", []) if f.get("code") == "DOC-25"]
    assert doc25, f"Expected DOC-25 finding in doctor output: {doc_data.get('scale_advisor')}"
    assert doc25[0]["details"]["hint_id"] == "scale_advisor_topology"
    assert doc25[0]["details"]["preset"] == "hierarchical"
    assert doc25[0]["details"]["observed"] == 3


def test_doctor_extension_diagnostics_fallback_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cns_doctor
    import cns_extensions

    repo = _init_git_repo(tmp_path, "doc_diag_fallback_repo")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("project:\n  name: doc-fb\n", encoding="utf-8")

    monkeypatch.setattr(
        cns_extensions,
        "collect_extension_diagnostics",
        lambda **_kw: (_ for _ in ()).throw(RuntimeError("diag boom")),
    )
    rep = cns_doctor.run_doctor(repo, include_global=False)
    ext_diag = rep["extension_diagnostics"]
    assert "errors" not in ext_diag
    assert isinstance(ext_diag["errored"], list) and len(ext_diag["errored"]) == 1
    assert ext_diag["errored"][0]["status"] == "error_load"
    assert ext_diag["hook_errors"] == []


def test_dismiss_hint_allowlist_unit_and_cli(tmp_path: Path) -> None:
    import cns_init

    repo = _init_git_repo(tmp_path, "hint_allowlist_repo")
    with pytest.raises(ValueError, match="Unknown hint_id"):
        cns_init.dismiss_hint(repo, "not_a_real_hint")
    with pytest.raises(ValueError, match="Unknown hint_id"):
        cns_init.dismiss_hint(repo, "../evil")
    with pytest.raises(ValueError, match="non-empty"):
        cns_init.dismiss_hint(repo, "   ")
    assert not cns_init.hints_state_path(repo).exists()

    # CLI `cns hints dismiss <bad>` returns exit 2 and does not create/pollute hints_state.json.
    p_bad = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "hints",
            "dismiss",
            "not_a_real_hint",
            "--repo",
            str(repo),
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert p_bad.returncode == 2
    bad_payload = json.loads(p_bad.stdout)
    assert bad_payload["ok"] is False and bad_payload["error"] == "invalid_hint_id"
    assert not cns_init.hints_state_path(repo).exists()

    # Valid "all" still works via CLI.
    p_all = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "hints",
            "dismiss",
            "all",
            "--repo",
            str(repo),
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert p_all.returncode == 0, p_all.stderr or p_all.stdout
    all_payload = json.loads(p_all.stdout)
    assert all_payload["ok"] is True
    assert set(all_payload["dismissed"]) == set(cns_init.JIT_HINT_CATALOG.keys())


def test_cns_sim_main_accepts_micro_swarm_suite(capsys: pytest.CaptureFixture[str]) -> None:
    import cns_sim

    rc = cns_sim.main(["--suite", "micro_swarm", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["all_passed"] is True
    assert out["suite"] == "micro_swarm"
