# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Plane 4 Cross-Seam Regression Suite (S5-03: P4-01..P4-14, P1-05, P1-09, P2-12, P2-14)."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
MODULES_LEAN = ROOT / "modules" / "lean"
SCRIPTS = ROOT / "scripts"
for _p in (str(FRAMEWORK), str(MODULES_LEAN), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_acp  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_cortex  # noqa: E402
import cns_cortex_sync  # noqa: E402
import cns_frontier  # noqa: E402
import cns_mcp  # noqa: E402
import cns_mcp_http  # noqa: E402
import cns_merge_train  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import install as install_mod  # noqa: E402
import lean_dag  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_TRUSTED_RUNTIME", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    return fake_home


def _init_git_repo(
    base: Path,
    *,
    extra_cfg: dict[str, Any] | None = None,
    with_epic: bool = False,
) -> Path:
    import yaml

    base.mkdir(parents=True, exist_ok=True)
    _git(base, "init", "-b", "main")
    _git(base, "config", "user.name", "Test Operator")
    _git(base, "config", "user.email", "operator@example.test")
    (base / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    (base / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")

    cns_dir = base / "cns"
    if with_epic:
        install_mod.install(base)
        cfg_file = cns_dir / "cns_repo_config.yaml"
        loaded = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
        if extra_cfg:
            loaded.update(extra_cfg)
        cfg_file.write_text(yaml.safe_dump(loaded, sort_keys=False), encoding="utf-8")
        ep_dir = base / "specs" / "EPIC_001_TST"
        epic_mod.init_epic(
            ep_dir,
            "EPIC_001_TST",
            "Cross Seam Test Epic",
            light=False,
            scope="Cross seam verification epic",
        )
        ep = epic_mod.load_epic(ep_dir)
        epic_mod.new_card(
            ep,
            "S1-01",
            "Baseline card",
            "S1",
            depends_on=[],
            decisions=[],
            spec=[],
            evidence=["README.md"],
            scope="Baseline scope",
            owns_paths=["README.md"],
        )
    else:
        cfg_doc: dict[str, Any] = {
            "repo_id": base.name,
            "privacy": {"repo_posture": "public"},
            "site": {"title": base.name},
        }
        if extra_cfg:
            cfg_doc.update(extra_cfg)
        cns_dir.mkdir(parents=True, exist_ok=True)
        (cns_dir / "cns_repo_config.yaml").write_text(
            yaml.safe_dump(cfg_doc, sort_keys=False),
            encoding="utf-8",
        )

    _git(base, "add", ".")
    _git(base, "commit", "-m", "init test repo")
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    return base


def _write_passing_receipt(
    repo: Path,
    card_id: str = "S1-01",
    *,
    epic_id: str = "EPIC_001_TST",
    receipt_name: str | None = None,
) -> tuple[str, Path]:
    ev_dir = repo / "specs" / epic_id / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    fname = receipt_name or f"verify-{card_id}.log"
    rcpt_path = ev_dir / fname
    content = (
        "SwarmCNS Verification Receipt (v2.14.0)\n"
        f"Card: {card_id}\n"
        f"Epic: {epic_id}\n"
        "Command: pytest -q\n"
        "Status: PASS\n"
        "Exit Code: 0\n"
        "Duration (s): 0.12\n"
        "Holdout Gate: NONE\n"
        "\n--- STDOUT ---\n1 passed\n"
    )
    raw = content.encode("utf-8")
    rcpt_path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest(), rcpt_path


def _make_branch(repo: Path, branch: str, files: dict[str, str], *, base_ref: str = "main") -> str:
    _git(repo, "checkout", "-B", branch, base_ref)
    for rel, body in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        _git(repo, "add", rel)
    _git(repo, "commit", "-m", f"branch {branch}")
    oid = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "checkout", "main")
    return oid


def _rpc(
    srv: cns_acp.AcpServer,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    req_id: int | str = 1,
) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    resp = srv.handle_message(msg)
    assert resp is not None
    return resp


# ---------------------------------------------------------------------------
# 1. P4-01 (P0): ACP 8x8 Subset-Monotonic Non-Escalation, Tool Parity & Primitives Prompt
# ---------------------------------------------------------------------------


def test_p4_01_acp_exhaustive_8x8_non_escalation_and_mcp_http_parity(tmp_path: Path) -> None:
    modes = cns_acp.VALID_ACP_MODES
    assert len(modes) == 8
    assert set(modes) == set(cns_config.VALID_MCP_PROFILES)

    repo = _init_git_repo(tmp_path / "acp_8x8_repo", with_epic=True)

    # Exhaustive 8 x 8 = 64 pairs non-escalation check across tools, resources, and privacy ceiling!
    for server_mode, requested_mode in itertools.product(modes, modes):
        effective = cns_acp._clamp_session_mode(server_mode, requested_mode)
        eff_tools = cns_acp._builtin_permitted_tool_names(effective)
        srv_tools = cns_acp._builtin_permitted_tool_names(server_mode)
        req_tools = cns_acp._builtin_permitted_tool_names(requested_mode)

        # 1. Effective mode toolset NEVER exceeds server_mode toolset.
        assert eff_tools <= srv_tools, (
            f"Tool escalation on ({server_mode!r}, {requested_mode!r}) -> {effective!r}: "
            f"extra={sorted(eff_tools - srv_tools)}"
        )
        # 2. Resource capability NEVER escalates (inbox_only has no resources).
        assert cns_acp._mode_allows_resources(effective) <= cns_acp._mode_allows_resources(server_mode)
        # 3. Private opt-in ceiling NEVER escalates (readonly/inbox_only/cloud_worker cannot widen).
        assert cns_acp._mode_allows_private_opt_in(effective) <= cns_acp._mode_allows_private_opt_in(server_mode)
        # 4. Exact 3-axis subset partial order across all 64 pairs.
        expected_subset_leq = (
            (req_tools <= srv_tools)
            and (cns_acp._mode_allows_resources(requested_mode) <= cns_acp._mode_allows_resources(server_mode))
            and (cns_acp._mode_allows_private_opt_in(requested_mode) <= cns_acp._mode_allows_private_opt_in(server_mode))
        )
        assert cns_acp.acp_mode_leq(requested_mode, server_mode) is expected_subset_leq
        if expected_subset_leq:
            assert effective == requested_mode
            assert req_tools <= srv_tools
        else:
            assert effective == server_mode

        # Verify live session/new enforces the exact clamped mode & privacy ceiling.
        srv = cns_acp.AcpServer(repo, mode=server_mode, exclude_private=False)
        resp = _rpc(
            srv,
            "session/new",
            {"sessionId": f"s-{server_mode}-{requested_mode}", "mode": requested_mode, "exclude_private": False},
        )
        assert resp["result"]["mode"] == effective

    # Explicit cross-profile non-escalation regression assertions (P4-01):
    assert cns_acp._clamp_session_mode("readonly", "inbox_only") == "readonly"
    assert cns_acp._clamp_session_mode("readonly", "cloud_worker") == "readonly"
    assert cns_acp._clamp_session_mode("primitives", "inbox_only") == "primitives"
    assert cns_acp._clamp_session_mode("primitives", "readonly") == "primitives"
    assert cns_acp._clamp_session_mode("core", "owner_readonly") == "core"
    assert cns_acp._clamp_session_mode("cos", "core") == "cos"


def test_p4_01_acp_tools_list_call_and_primitives_prompt_routing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.metadata as _im

    monkeypatch.setattr(_im, "entry_points", lambda *_a, **_kw: ())
    repo = _init_git_repo(tmp_path / "acp_tools_repo", with_epic=True)

    expected_counts = {
        "inbox_only": 2,
        "primitives": 7,
        "cloud_worker": 14,
        "core": 20,
        "readonly": 48,
        "owner_readonly": 48,
        "cos": 90,
        "full": 92,
    }
    for profile, exp_count in expected_counts.items():
        srv = cns_acp.AcpServer(repo, mode=profile)
        _rpc(srv, "session/new", {"sessionId": f"sess-{profile}", "mode": profile})
        mcp_ref = cns_mcp.CnsMcpServer(repo, profile=profile)
        mcp_names = {t["name"] for t in mcp_ref._permitted_tools()}

        listed = _rpc(srv, "cns/tools/list", {"sessionId": f"sess-{profile}"})["result"]["tools"]
        acp_names = {t["name"] for t in listed}
        assert acp_names == mcp_names
        assert len(acp_names) == exp_count

    # Under primitives: cns_overview is denied on cns/tools/call, cns_frontier_status succeeds,
    # and session/prompt "status" + "overview" succeed cleanly via cns_frontier_status!
    prim_srv = cns_acp.AcpServer(repo, mode="primitives")
    _rpc(prim_srv, "session/new", {"sessionId": "sess-prim", "mode": "primitives"})

    denied = _rpc(
        prim_srv,
        "cns/tools/call",
        {"sessionId": "sess-prim", "name": "cns_overview", "arguments": {}},
    )
    assert ("error" in denied) or (denied.get("result", {}).get("isError") is True)

    allowed = _rpc(
        prim_srv,
        "cns/tools/call",
        {"sessionId": "sess-prim", "name": "cns_frontier_status", "arguments": {}},
    )
    assert "result" in allowed and allowed["result"].get("isError") is not True

    for prompt_text in ("status", "overview"):
        pr = _rpc(
            prim_srv,
            "session/prompt",
            {"sessionId": "sess-prim", "prompt": prompt_text},
        )
        assert "result" in pr
        assert pr["result"]["stopReason"] == "end_turn"
        assert pr["result"]["outcome_state"] == "done"


# ---------------------------------------------------------------------------
# 2. P4-02 (P0), P4-10, P4-12, P4-14: Merge Train Contract Folding, Retry, Ladder & Tail Status
# ---------------------------------------------------------------------------


def test_p4_02_multi_hop_contract_changed_folding_retry_and_all_clean(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "mt_contract_fold",
        extra_cfg={
            "merge_train": {
                "batch_cap": 32,
                "disjoint_batch_cap": 64,
                "max_batch_cap": 128,
                "initial_batch_size": 16,
                "stale_contract_preflight": True,
            }
        },
    )
    viewer = cns_storage.ViewerContext.public_only()
    rcpt_sha, _ = _write_passing_receipt(repo, "S4-MT")

    # Publish 2 sequential CONTRACT_CHANGED updates: 11111111 -> 22222222 -> 33333333.
    cns_cortex.publish_fact(
        repo,
        fact_type="CONTRACT_CHANGED",
        target_key="symbol:Core.Sig",
        payload={"old_sha": "11111111", "new_sha": "22222222"},
        scope_id="public",
        author="producer-1",
        viewer=viewer,
    )
    cns_cortex.publish_fact(
        repo,
        fact_type="CONTRACT_CHANGED",
        target_key="symbol:Core.Sig",
        payload={"old_sha": "22222222", "new_sha": "33333333"},
        scope_id="public",
        author="producer-2",
        viewer=viewer,
    )

    # Branch A is freshly rebased onto latest contract SHA 33333333 (must NOT brick!).
    _make_branch(repo, "br-latest", {"pkg/a.py": "A = 1\n"})
    cns_merge_train.enqueue_branch(
        repo,
        "br-latest",
        verify_receipt_sha=rcpt_sha,
        owns_paths=["path:pkg/a.py"],
        imported_contract_shas={"symbol:Core.Sig": "33333333"},
        viewer=viewer,
    )

    # Branch B is pinned to stale intermediate SHA 22222222 (must evict in preflight without halving batch_size!).
    _make_branch(repo, "br-stale", {"pkg/b.py": "B = 1\n"})
    cns_merge_train.enqueue_branch(
        repo,
        "br-stale",
        verify_receipt_sha=rcpt_sha,
        owns_paths=["path:pkg/b.py"],
        imported_contract_shas={"symbol:Core.Sig": "22222222"},
        viewer=viewer,
    )

    st_before = cns_merge_train.get_merge_train_status(repo, viewer=viewer)
    assert st_before["batch_size"] == 16

    r1 = cns_merge_train.run_merge_train(repo, target_ref="refs/heads/main")
    assert [e["branch"] for e in r1["landed"]] == ["br-latest"]
    assert [e["branch"] for e in r1["bounced"]] == ["br-stale"]
    # Preflight eviction must NOT penalize batch_size (preserved at 16 instead of halving to 8!).
    st_mid = cns_merge_train.get_merge_train_status(repo, viewer=viewer)
    assert st_mid["batch_size"] == 16

    # Advance br-stale onto a new commit and retry_branch with refreshed contract pin -> lands cleanly!
    _make_branch(repo, "br-stale", {"pkg/b.py": "B = 2\n"})
    cns_merge_train.control_merge_train(
        repo,
        action="retry_branch",
        expected_epoch=st_mid["epoch"],
        actor="operator",
        branch="br-stale",
        imported_contract_shas={"symbol:Core.Sig": "33333333"},
        verify_receipt_sha=rcpt_sha,
        viewer=viewer,
    )
    r2 = cns_merge_train.run_merge_train(repo, target_ref="refs/heads/main")
    assert [e["branch"] for e in r2["landed"]] == ["br-stale"]
    assert r2["bounced_count"] == 0


def test_p4_12_merge_train_disjoint_ladder_persistence_and_tail_status(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "mt_ladder_repo",
        extra_cfg={
            "merge_train": {
                "batch_cap": 32,
                "disjoint_batch_cap": 96,
                "max_batch_cap": 128,
                "initial_batch_size": 32,
            }
        },
    )
    rcpt_sha, _ = _write_passing_receipt(repo, "S4-LAD")

    # 96 disjoint branches with initial_batch_size=32 -> Batch 1 lands 32 and steps 32 -> 64;
    # Batch 2 lands remaining 64 and steps 64 -> 96!
    for i in range(96):
        br = f"w1-br-{i:02d}"
        _make_branch(repo, br, {f"mod/w1_{i:02d}.py": f"X = {i}\n"})
        cns_merge_train.enqueue_branch(
            repo,
            br,
            verify_receipt_sha=rcpt_sha,
            owns_paths=[f"path:mod/w1_{i:02d}.py"],
        )

    w1 = cns_merge_train.run_merge_train(repo, target_ref="refs/heads/main")
    assert w1["landed_count"] == 32
    assert cns_merge_train.get_merge_train_status(repo)["batch_size"] == 64

    w2 = cns_merge_train.run_merge_train(repo, target_ref="refs/heads/main")
    assert w2["landed_count"] == 64

    # Reload state from disk via get_merge_train_status -> batch_size=96 (> batch_cap=32) MUST survive!
    st = cns_merge_train.get_merge_train_status(repo)
    assert st["batch_size"] == 96
    assert st["landed_count"] == 96
    assert len(st["landed"]) == 20
    assert st["landed"][-1]["branch"] == "w1-br-95"


# ---------------------------------------------------------------------------
# 3. P4-04, P4-05, P4-06, P2-14: Percolation Lease Retargeting, Polarity Flips, Disk Sig & Rotation
# ---------------------------------------------------------------------------


def test_p4_04_or_sibling_retargets_active_leases_and_blocks_cross_scope_leak(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "perc_retarget_repo")
    pub_viewer = cns_storage.ViewerContext.public_only()
    priv_viewer = cns_storage.ViewerContext.local_cli()
    rcpt_sha, _ = _write_passing_receipt(repo, "S4-ORT")

    cns_cortex.claim_semantic_lease(
        repo, "subgoal:Approach.A", holder="worker-1", scope_id="public", viewer=pub_viewer
    )
    graph = {
        "Approach.A": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": [],
            "target_key": "subgoal:Approach.A",
        },
        "Approach.B": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": [],
            "target_key": "subgoal:Approach.B",
        },
        "Goal.OR": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "OR",
            "children": ["Approach.A", "Approach.B"],
            "target_key": "subgoal:Goal.OR",
        },
    }
    res = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Approach.A",
        refuter_rank="kernel",
        refuter_scope_id="public",
        graph_nodes=graph,
        verify_receipt_sha=rcpt_sha,
        viewer=pub_viewer,
    )
    assert res["absorbed_or_nodes"] == ["Goal.OR"]
    assert res["cancelled_leases"] == []
    assert len(res["retargeted_leases"]) == 1
    assert res["retargeted_leases"][0]["lease_key"] == "subgoal:Approach.A"
    assert res["retargeted_leases"][0]["retargeted_to_key"] == "subgoal:Approach.B"
    assert res["retargeted_leases"][0]["status"] == "retargeted"

    # Cross-scope PRIV-06 guard: public leaf consumed by local_private OR parent with local_private sibling
    # MUST cancel the public lease rather than leaking the local_private sibling key into public!
    cns_cortex.claim_semantic_lease(
        repo, "subgoal:Pub.Leaf", holder="pub-worker", scope_id="public", viewer=pub_viewer
    )
    cross_graph = {
        "Pub.Leaf": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": [],
            "target_key": "subgoal:Pub.Leaf",
        },
        "Priv.SecretAlt": {
            "scope_id": "local_private",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": [],
            "target_key": "subgoal:Priv.SecretAlt",
        },
        "Priv.GoalOR": {
            "scope_id": "local_private",
            "epistemic_mark": "claim",
            "node_kind": "OR",
            "children": ["Pub.Leaf", "Priv.SecretAlt"],
            "target_key": "subgoal:Priv.GoalOR",
        },
    }
    cross_res = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Pub.Leaf",
        refuter_rank="kernel",
        refuter_scope_id="public",
        graph_nodes=cross_graph,
        verify_receipt_sha=rcpt_sha,
        viewer=priv_viewer,
    )
    assert cross_res["absorbed_or_nodes"] == ["Priv.GoalOR"]
    assert cross_res["retargeted_leases"] == []
    assert len(cross_res["cancelled_leases"]) == 1
    pub_leases_dump = json.dumps(cns_cortex.list_semantic_leases(repo, viewer=pub_viewer))
    assert "Priv.SecretAlt" not in pub_leases_dump


def test_p4_05_p4_06_p2_14_dwell_graduation_frontier_overlay_disk_sig_and_probe_rotation(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path / "perc_overlay_repo")
    pub_viewer = cns_storage.ViewerContext.public_only()
    priv_viewer = cns_storage.ViewerContext.local_cli()

    graph = {
        "Lemma.Dwell": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": [],
            "target_key": "subgoal:Lemma.Dwell",
        }
    }
    # Enter suspect_hold at t=2000 (dwell=60s -> hold_until=2060)
    h1 = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Lemma.Dwell",
        refuter_rank="roundtrip",
        refuter_scope_id="public",
        graph_nodes=graph,
        now_epoch=2000.0,
        viewer=pub_viewer,
    )
    assert h1["suspect_hold_nodes"] == ["Lemma.Dwell"]
    st1 = cns_frontier.get_percolation_node_state(repo, "Lemma.Dwell", viewer=pub_viewer)
    assert st1["suspect_hold_until_epoch"] == 2060.0

    # Duplicate delivery at t=2025 preserves hold_until=2060.0 and flip_count_window=1
    cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Lemma.Dwell",
        refuter_rank="roundtrip",
        refuter_scope_id="public",
        graph_nodes=graph,
        now_epoch=2025.0,
        viewer=pub_viewer,
    )
    st_dup = cns_frontier.get_percolation_node_state(repo, "Lemma.Dwell", viewer=pub_viewer)
    assert st_dup["suspect_hold_until_epoch"] == 2060.0
    assert st_dup["flip_count_window"] == 1

    # Frontier lens projection overlays SUSPECT_HOLD -> state == "blocked"
    sig_before = cns_frontier.frontier_disk_signature(repo)
    lenses_mid, _, _, _, _, _ = cns_frontier._collect_all_lenses(repo, viewer=pub_viewer)
    assert lenses_mid["reasoning-dialectic"]["Lemma.Dwell"]["state"] == "blocked"
    assert lenses_mid["reasoning-dialectic"]["Lemma.Dwell"]["meta"]["suspect_hold"] is True

    # Post-dwell delivery at t=2065 graduates cleanly to FALSIFIED (not quarantine!) and bumps disk signature!
    grad = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Lemma.Dwell",
        refuter_rank="roundtrip",
        refuter_scope_id="public",
        graph_nodes=graph,
        now_epoch=2065.0,
        viewer=pub_viewer,
    )
    assert grad["falsified_nodes"] == ["Lemma.Dwell"]
    assert grad["quarantined_nodes"] == []
    sig_after = cns_frontier.frontier_disk_signature(repo)
    assert sig_after != sig_before

    # In-place Cortex fact append ALSO updates frontier_disk_signature
    cns_cortex.publish_fact(
        repo,
        fact_type="NEEDED_LEMMA",
        target_key="Lemma.Extra",
        payload={"summary": "extra"},
        scope_id="public",
        viewer=pub_viewer,
    )
    sig_after_fact = cns_frontier.frontier_disk_signature(repo)
    assert sig_after_fact != sig_after

    # P2-14: Bounded clean_room_probes.jsonl rotation to .1.jsonl
    root = cns_board.resolve_primary_repo_root(repo)
    for idx in range(5):
        cns_frontier._append_clean_room_probe_unlocked(
            root,
            "local_private",
            {"event": "clean_room_public_reproducer_probe", "seq": idx},
            max_entries=3,
        )
    active_probes = cns_frontier.list_clean_room_public_probes(repo, viewer=priv_viewer)
    all_probes = cns_frontier.list_clean_room_public_probes(
        repo, viewer=priv_viewer, include_rotated=True
    )
    assert len(active_probes) == 2
    assert len(all_probes) == 5
    assert cns_frontier.list_clean_room_public_probes(repo, viewer=pub_viewer, include_rotated=True) == []


# ---------------------------------------------------------------------------
# 4. P1-09, P4-10, P4-13, P2-12: Subtask Epochs & Tier-0 Zero-SQLite, Notify Per-Key Coalescing & PRIV-06 Sync
# ---------------------------------------------------------------------------


def test_p1_09_subtask_epoch_isolation_stall_threshold_and_tier0_zero_sqlite(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "tier0_pinned_subtasks",
        extra_cfg={"storage": {"mode": "git_plain", "pinned": True, "auto_scale": False}},
    )
    viewer = cns_storage.ViewerContext.public_only()
    stmt_sha = hashlib.sha256(b"theorem goal : True").hexdigest()
    run_sha = hashlib.sha256(b"run-token-1").hexdigest()
    rcpt_sha, _ = _write_passing_receipt(repo, "S4-SUB")

    def _env(path_pat: str, epoch: int) -> dict[str, Any]:
        return {
            "scope_id": "public",
            "owns_paths_trie_prefix": [path_pat],
            "parent_budget_pool_id": "pool-main",
            "parent_acceptance_sha256": stmt_sha,
            "parent_claim_epoch": epoch,
            "run_token_sha256": run_sha,
        }

    # Epoch 1 spawns subtask 'sub-a' (depth=2) and stalls before completion.
    s_e1 = cns_cortex.spawn_cortex_subtask(
        repo,
        goal_id="EPIC_001_TST/S1-01",
        subtask_id="sub-a",
        parent_id="EPIC_001_TST/S1-01",
        depth=2,
        envelope=_env("pkg/a.py", 1),
        viewer=viewer,
    )
    assert s_e1["backend"] == "jsonl_fallback"
    assert list(repo.rglob("*.sqlite")) == []

    # Reclaimed at parent_claim_epoch=2: same subtask_id 'sub-a' succeeds (isolated from epoch 1)
    # and rollup succeeds cleanly on epoch 2 despite unverified epoch-1 orphan!
    cns_cortex.spawn_cortex_subtask(
        repo,
        goal_id="EPIC_001_TST/S1-01",
        subtask_id="sub-a",
        parent_id="EPIC_001_TST/S1-01",
        depth=2,
        envelope=_env("pkg/a.py", 2),
        viewer=viewer,
    )
    cns_cortex.complete_cortex_subtask(
        repo,
        goal_id="EPIC_001_TST/S1-01",
        subtask_id="sub-a",
        claim_epoch=2,
        verify_receipt_sha=rcpt_sha,
        statement_sha256=stmt_sha,
        viewer=viewer,
    )
    roll = cns_cortex.rollup_cortex_subtasks(
        repo,
        goal_id="EPIC_001_TST/S1-01",
        expected_acceptance_sha256=stmt_sha,
        expected_claim_epoch=2,
        viewer=viewer,
    )
    assert roll["ok"] is True
    assert rcpt_sha in json.dumps(roll)

    exp = cns_cortex.expire_stale_subtask_epochs(
        repo, goal_id="EPIC_001_TST/S1-01", active_claim_epoch=2
    )
    assert exp["expired_count"] == 1
    assert list(repo.rglob("*.sqlite")) == []

    # Spawn stall breaker uses strict '>' threshold across >=2 waves (max_spawns=2 allows 2 spawns, trips on 3rd).
    for idx in (1, 2):
        ok_sp = cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-02",
            subtask_id=f"sp-{idx}",
            parent_id="EPIC_001_TST/S1-02",
            depth=2,
            wave=idx,
            envelope=_env(f"pkg/sp_{idx}.py", 1),
            check_spawn_stall_breaker=True,
            stall_breaker_max_spawns=2,
            viewer=viewer,
        )
        assert ok_sp["ok"] is True
    with pytest.raises(cns_cortex.CortexSubtaskLimitError):
        cns_cortex.spawn_cortex_subtask(
            repo,
            goal_id="EPIC_001_TST/S1-02",
            subtask_id="sp-3",
            parent_id="EPIC_001_TST/S1-02",
            depth=2,
            wave=2,
            envelope=_env("pkg/sp_3.py", 1),
            check_spawn_stall_breaker=True,
            stall_breaker_max_spawns=2,
            viewer=viewer,
        )


def test_p4_10_p4_13_changed_since_target_key_per_key_coalesce_unregister_and_cold_scopes(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path / "cortex_notify_repo")
    viewer = cns_storage.ViewerContext.public_only()

    cns_cortex.publish_fact(
        repo,
        fact_type="CONTRACT_CHANGED",
        target_key="symbol:Alpha",
        payload={"old_sha": "aaaa1111", "new_sha": "aaaa2222"},
        scope_id="public",
        viewer=viewer,
    )
    cns_cortex.publish_fact(
        repo,
        fact_type="CONTRACT_CHANGED",
        target_key="symbol:Beta",
        payload={"old_sha": "bbbb1111", "new_sha": "bbbb2222"},
        scope_id="public",
        viewer=viewer,
    )

    # P4-10: cortex_query("changed-since", target_key=...) filters strictly to target_key!
    cs = cns_cortex.cortex_query(
        repo, "changed-since", target_key="symbol:Alpha", since_seq=0, viewer=viewer
    )
    assert [f["target_key"] for f in cs["facts"]] == ["symbol:Alpha"]

    # P4-13: Buffered notifications across TWO distinct keys never cross-corrupt old_sha8/new_sha8!
    reg = cns_cortex.register_reverse_dependency(
        repo,
        holder="worker-coalesce",
        imported_keys=["path:src/api/**"],
        subscriber_scope_id="public",
        viewer=viewer,
    )
    cns_cortex.emit_scoped_notify(
        repo,
        ev="CONTRACT_CHANGED",
        key="path:src/api/a.py",
        old_sha="aaaa0000",
        new_sha="aaaa1111",
        epoch=1,
        viewer=viewer,
    )
    first_poll = cns_cortex.poll_scoped_notifications(
        repo, subscriber_scope_id="public", viewer=viewer, now_ms=1000
    )
    assert first_poll["delivered_count"] == 1

    # Inside 500ms debounce window: update key a.py twice and key b.py once!
    cns_cortex.emit_scoped_notify(
        repo,
        ev="CONTRACT_CHANGED",
        key="path:src/api/a.py",
        old_sha="aaaa1111",
        new_sha="aaaa2222",
        epoch=2,
        viewer=viewer,
    )
    cns_cortex.emit_scoped_notify(
        repo,
        ev="CONTRACT_CHANGED",
        key="path:src/api/b.py",
        old_sha="bbbb1111",
        new_sha="bbbb9999",
        epoch=3,
        viewer=viewer,
    )
    cns_cortex.emit_scoped_notify(
        repo,
        ev="CONTRACT_CHANGED",
        key="path:src/api/a.py",
        old_sha="aaaa2222",
        new_sha="aaaa3333",
        epoch=4,
        viewer=viewer,
    )
    mid_poll = cns_cortex.poll_scoped_notifications(
        repo, subscriber_scope_id="public", viewer=viewer, now_ms=1200
    )
    assert mid_poll["delivered_count"] == 0

    flushed = cns_cortex.poll_scoped_notifications(
        repo, subscriber_scope_id="public", viewer=viewer, now_ms=1600
    )
    assert flushed["delivered_count"] == 1
    delivery = flushed["deliveries"][0]
    by_key = delivery["wire_deltas_by_key"]
    assert by_key["path:src/api/a.py"]["old_sha8"] == "aaaa1111"
    assert by_key["path:src/api/a.py"]["new_sha8"] == "aaaa3333"
    assert by_key["path:src/api/b.py"]["old_sha8"] == "bbbb1111"
    assert by_key["path:src/api/b.py"]["new_sha8"] == "bbbb9999"

    # Unchanged cursor polling performs zero redundant disk rewrites on notify_cursor.json
    cursor_path = cns_cortex._notify_cursor_path(cns_board.resolve_primary_repo_root(repo), "public")
    mtime_before = cursor_path.stat().st_mtime_ns
    idle_poll = cns_cortex.poll_scoped_notifications(
        repo, subscriber_scope_id="public", viewer=viewer, now_ms=2500
    )
    assert idle_poll["delivered_count"] == 0
    assert cursor_path.stat().st_mtime_ns == mtime_before

    # Unregister reverse dependency removes subscriber cleanly
    unreg = cns_cortex.unregister_reverse_dependency(
        repo,
        subscription_id=reg["subscription"]["subscription_id"],
        subscriber_scope_id="public",
        viewer=viewer,
    )
    assert unreg["ok"] is True
    assert unreg["removed_count"] == 1

    # Cold-scope detection honors meta.json timestamp across scopes
    cold = cns_cortex.query_cold_scopes(repo, idle_seconds=3600, now_epoch=int(1e11), viewer=viewer)
    assert any(item["scope_id"] == "public" for item in cold["cold_scopes"])


def test_p2_12_cortex_sync_priv06_private_stream_reference_block_and_config(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "sync_priv06_repo",
        extra_cfg={
            "cortex_sync": {
                "max_pull_records": 120,
                "max_batch_bytes": 131072,
                "coalesce_window_ms": 25,
            }
        },
        with_epic=True,
    )
    # Configure a private stream with custom prefix PRV and epic EPIC_900_SEC
    priv_ep_dir = repo / ".cns-local" / "private" / "EPIC_900_SEC"
    epic_mod.init_epic(
        priv_ep_dir,
        "EPIC_900_SEC",
        "Private Commercial Roadmap",
        light=False,
        scope="Private commercial roadmap",
    )
    local_streams_yaml = (
        "streams:\n"
        "  - id: commercial_roadmap\n"
        "    name: Commercial Roadmap\n"
        "    kind: epics_dir\n"
        "    private: true\n"
        "    card_id_prefix: PRV\n"
        "    path: .cns-local/private\n"
    )
    (repo / ".cns-local" / "cns_local_streams.yaml").write_text(local_streams_yaml, encoding="utf-8")

    sync_cfg = cns_cortex_sync.load_cortex_sync_config(repo)
    assert sync_cfg["max_pull_records"] == 120
    assert sync_cfg["max_batch_bytes"] == 131072

    # Payload referencing private epic EPIC_900_SEC or private card PRV-01 MUST fail scan_payload_safety for public!
    leak_scan = cns_cortex_sync.scan_payload_safety(
        {"summary": "Derived from EPIC_900_SEC and PRV-01"},
        target_scope="public",
        repo_root=repo,
    )
    assert leak_scan["clean"] is False
    assert any(v["code"] == "PRIV-06" for v in leak_scan["violations"])

    mirror = tmp_path / "priv06_mirror.git"
    mirror.mkdir()
    _git(mirror, "init", "--bare")
    adapter = cns_cortex_sync.GitRefCortexSync(repo, mirror, pod_id="pod-1")
    with pytest.raises(cns_cortex_sync.CortexSyncSecurityError):
        adapter.push_facts(
            [
                {
                    "fact_id": "CF-LEAK",
                    "fact_type": "PROVED",
                    "target_key": "Theorem.Public",
                    "scope_id": "public",
                    "payload": {"summary": "See EPIC_900_SEC/PRV-01"},
                }
            ],
        )


# ---------------------------------------------------------------------------
# 5. P4-07 & P4-11: Explicit Skill Receipt/Bakeoff Refs, Card Binding & Context-Bill Drift/Boosters
# ---------------------------------------------------------------------------


def test_p4_07_p4_11_skill_explicit_refs_card_binding_and_context_bill_drift(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "skills_gate_repo")
    rcpt_sha, _ = _write_passing_receipt(repo, "S1-01", epic_id="EPIC_001_TST", receipt_name="rcpt-s1.log")
    _write_passing_receipt(repo, "S9-99", epic_id="EPIC_999_OTH", receipt_name="rcpt-other.log")

    bo_dir = repo / ".cns-local" / "bakeoffs"
    bo_dir.mkdir(parents=True, exist_ok=True)
    bo_payload = {
        "version": 1,
        "bakeoff_id": "bake-s1",
        "epic_id": "EPIC_001_TST",
        "card_id": "S1-01",
        "winner": "stack_a",
        "bakeoff_delta": 0.25,
        "stack_a": {"verify": {"passed": True}, "protected_rejected": False},
    }
    bo_bytes = (json.dumps(bo_payload, indent=2) + "\n").encode("utf-8")
    (bo_dir / "bake-s1.json").write_bytes(bo_bytes)
    bo_sha = hashlib.sha256(bo_bytes).hexdigest()

    obs = cns_skills.record_observation(
        repo,
        "Validate schema bounds before writing state.",
        name="schema-bounds",
        source_card_uid="EPIC_001_TST/S1-01",
        epic_id="EPIC_001_TST",
    )

    # 1. Empty receipt/bakeoff refs MUST fail closed when human_approved=False!
    with pytest.raises(cns_skills.SkillsGateDeniedError) as exc_empty:
        cns_skills.admit_skill(
            repo,
            obs["observation_id"],
            verify_receipt_ok=True,
            bakeoff_delta=0.25,
            human_approved=False,
            local_only=True,
        )
    assert exc_empty.value.reason == "deny_missing_verify_receipt"

    # 2. Receipt belonging to a DIFFERENT card/epic MUST fail closed!
    with pytest.raises(cns_skills.SkillsGateDeniedError) as exc_mismatch:
        cns_skills.admit_skill(
            repo,
            obs["observation_id"],
            verify_receipt_ok=True,
            bakeoff_delta=0.25,
            human_approved=False,
            local_only=True,
            verify_receipt_id="rcpt-other",
            bakeoff_report_id="bake-s1",
        )
    assert exc_mismatch.value.reason == "deny_missing_verify_receipt"

    # 3. Matching explicit SHA refs admit cleanly!
    admitted = cns_skills.admit_skill(
        repo,
        obs["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=0.25,
        human_approved=False,
        local_only=True,
        verify_receipt_sha=rcpt_sha,
        bakeoff_report_sha=bo_sha,
    )
    assert admitted["status"] == "admitted"

    # 4. P4-11: audit_skills_context_bill catches commands/cns-ship.md CLI drift & high booster_count!
    skill_dir = repo / "plugins" / "antigravity-swarmcns" / "skills" / "cns-ship"
    cmd_dir = repo / "plugins" / "claude-swarmcns" / "commands"
    skill_dir.mkdir(parents=True, exist_ok=True)
    cmd_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: cns-ship\ndescription: Run ship-check.\n---\n"
        "IMPORTANT CRITICAL MANDATORY MUST NEVER FORBIDDEN ABSOLUTELY\n"
        "```sh\npython3 cns/epic.py ship-check --strict --json\n```\n",
        encoding="utf-8",
    )
    (cmd_dir / "cns-ship.md").write_text(
        "---\ndescription: Old multi-step ship gate.\n---\n"
        "```sh\npython3 cns/epic.py check-pr --strict\npython3 cns/epic.py stale --strict\n```\n",
        encoding="utf-8",
    )
    bill = cns_skills.audit_skills_context_bill(repo, audit_bloat=True, max_boosters=5)
    assert bill["ok"] is False
    codes = {w["code"] for w in bill["bloat_warnings"]}
    assert "SKILL-COMMAND-DRIFT" in codes
    assert "SKILL-BOOSTER-BLOAT" in codes


# ---------------------------------------------------------------------------
# 6. P4-08 & P4-14: Lean Symlink Rejection, Forward-Cone Abs/Lakefile Fallback & Batched Waves
# ---------------------------------------------------------------------------


def test_p4_08_p4_14_lean_symlink_rejection_forward_cone_and_batched_waves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "lean_proj"
    (repo / "Proofs").mkdir(parents=True)
    (repo / "lakefile.lean").write_text("import Lake\nopen Lake DSL\npackage demo\n", encoding="utf-8")
    (repo / "lean-toolchain").write_text("leanprover/lean4:v4.15.0\n", encoding="utf-8")
    (repo / "Base.lean").write_text("def baseVal : Nat := 1\n", encoding="utf-8")
    (repo / "Proofs" / "Left.lean").write_text("import Base\ntheorem left_ok : baseVal = 1 := rfl\n", encoding="utf-8")
    (repo / "Proofs" / "Right.lean").write_text("import Base\ntheorem right_ok : baseVal = 1 := rfl\n", encoding="utf-8")
    (repo / "Top.lean").write_text(
        "import Proofs.Left\nimport Proofs.Right\ntheorem top_ok : baseVal = 1 := left_ok\n",
        encoding="utf-8",
    )

    # 1. seed_cow_lake_cache rejects top-level symlinked src AND dangling symlinked dst before .resolve()
    real_warm = tmp_path / "real_warm"
    (real_warm / "lib").mkdir(parents=True)
    (real_warm / "lib" / "Base.olean").write_bytes(b"olean")
    sym_src = tmp_path / "sym_warm"
    sym_src.symlink_to(real_warm)
    rej_src = lean_dag.seed_cow_lake_cache(sym_src, tmp_path / "clean_dst")
    assert rej_src["ok"] is False
    assert rej_src["mode"] == "audit_rejected"

    dangling_dst = tmp_path / "dangling_dst"
    dangling_dst.symlink_to(tmp_path / "nonexistent_escape_target")
    rej_dst = lean_dag.seed_cow_lake_cache(real_warm, dangling_dst)
    assert rej_dst["ok"] is False
    assert rej_dst["mode"] == "audit_rejected"

    # 2. compute_forward_cone handles absolute paths AND falls back to full DAG on lakefile.* / lean-toolchain
    dag = lean_dag.build_lean_dag(repo)
    abs_left = str((repo / "Proofs" / "Left.lean").resolve())
    assert lean_dag.compute_forward_cone(dag, [abs_left]) == ["Proofs.Left", "Top"]
    full_mods = ["Base", "Proofs.Left", "Proofs.Right", "Top"]
    assert lean_dag.compute_forward_cone(dag, ["lakefile.lean"]) == full_mods
    assert lean_dag.compute_forward_cone(dag, [str((repo / "lean-toolchain").resolve())]) == full_mods

    # 3. verify_lean_dag_parallel batches each antichain wave into a SINGLE `lake build *lvl` invocation
    fake_home = tmp_path / "lean_home"
    lake_exe = fake_home / ".elan" / "bin" / "lake"
    lake_exe.parent.mkdir(parents=True, exist_ok=True)
    lake_exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    lake_exe.chmod(0o755)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("ELAN_HOME", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty_bin"))

    lake_build_Argv: list[list[str]] = []

    def _fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        if cmd[0] == str(lake_exe) and cmd[1] == "build":
            lake_build_Argv.append(list(cmd[2:]))
            return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")
        raise AssertionError(f"Unexpected command: {cmd!r}")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    vres = lean_dag.verify_lean_dag_parallel(repo, changed_modules=["lakefile.lean"], run_axiom_check=False)
    assert vres["ok"] is True
    assert lake_build_Argv == [["Base"], ["Proofs.Left", "Proofs.Right"], ["Top"]]


# ---------------------------------------------------------------------------
# 7. P1-05 & P4-12: Declarative v2.14.0 Config Validation & Zero Spurious Fallback Warnings
# ---------------------------------------------------------------------------


def test_p1_05_p4_12_v214_declarative_config_validators_and_zero_warning_spam(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    valid_cfg: dict[str, Any] = {
        "storage": {
            "mode": "git_plain",
            "fsync_mode": "strict",
            "auto_scale": False,
            "pinned": True,
        },
        "pods": {
            "enabled": True,
            "strategy": "balanced",
            "topology": "tiered_5",
            "pod_heartbeat_ttl_s": 90.0,
            "checkpoint_interval_s": 20.0,
            "checkpoint_min_interval_s": 15.0,
            "checkpoint_max_interval_s": 30.0,
            "skew_grace_seconds": 60,
            "eviction_flush_timeout_s": 10.0,
            "cas_max_retries": 6,
            "pod-alpha": {"pod_heartbeat_ttl_s": 45.0, "max_agents": 100},
            "pods": {"pod-beta": {"checkpoint_interval_s": 25.0, "mirror_path": ".cns-local/mirrors/b.git"}},
        },
        "scale": {
            "auto_scale": True,
            "pinned": False,
            "max_tier": 2,
            "tier0_to_1_agents": 12,
            "tier1_to_2_agents": 120,
            "demote_hysteresis_factor": 0.4,
            "demote_dwell_seconds": 900.0,
        },
        "pod_failover": {
            "pod_heartbeat_ttl_s": 90.0,
            "checkpoint_interval_s": 20.0,
            "cas_max_retries": 6,
        },
        "adaptive": {
            "enabled": True,
            "startup_context": {"max_tokens": 1200, "chars_per_token": 4},
            "ceremony": {"level": "auto", "stall_waves_threshold": 3},
            "bandit": {"epsilon_floor": 0.10, "max_reframe_generations": 2},
            "stall_breaker": {"max_depth": 10, "max_spawns": 32},
            "dossier": {"default_mandate": "hold_for_human", "allow_autonomous_reframing": False},
        },
        "merge_train": {
            "batch_cap": 32,
            "disjoint_batch_cap": 96,
            "max_batch_cap": 128,
            "initial_batch_size": 8,
            "stale_contract_preflight": True,
        },
        "cortex": {
            "notify_max_bytes": 16777216,
            "notify_debounce_ms": 500,
            "cold_scope_idle_seconds": 2592000,
            "max_subtask_depth": 10,
        },
        "cortex_sync": {
            "max_pull_records": 500,
            "max_batch_bytes": 262144,
            "coalesce_window_ms": 50,
            "allowed_hosts": ["hub.swarmcns.ai"],
        },
        "percolation": {
            "base_dwell_seconds": 60.0,
            "oscillation_window_seconds": 1800.0,
            "max_flips_before_quarantine": 2,
        },
        "replica": {
            "endpoint": "https://s3.example.test",
            "bucket": "cns-backups",
            "cipher": "stdlib-aead",
            "access_key_env": "CNS_S3_ACCESS_KEY",
            "secret_key_env": "CNS_S3_SECRET_KEY",
            "passphrase_env": "CNS_REPLICA_PASSPHRASE",
            "pbkdf2_iterations": 210000,
        },
        "credential_gateway": {
            "enabled": True,
            "bind_host": "127.0.0.1",
            "port": 8787,
            "allowed_hosts": ["api.openai.com", "openrouter.ai"],
        },
        "models": {
            "default_effort": "high",
            "capabilities": {
                "google/gemini-test": {
                    "supports_effort": True,
                    "supports_thinking_budget": True,
                    "effort_wire_format": "gemini_thinking",
                    "max_tokens_param": "maxOutputTokens",
                    "default_ceremony_hint": "C0",
                    "context_limit": 1000000,
                    "max_output_tokens": 65536,
                    "effort_levels": ["low", "medium", "high", "max"],
                }
            },
        },
    }
    assert cns_config.validate_v214_repo_config_sections(valid_cfg) == []
    st_parsed = cns_config.load_storage_config(valid_cfg)
    assert st_parsed["auto_scale"] is False
    assert st_parsed["pinned"] is True

    # Negative checks: reject raw secrets, non-loopback gateway bind, wildcard hosts, and safety floor violations
    bad_cfg: dict[str, Any] = {
        "storage": {"auto_scale": "yes"},
        "adaptive": {"startup_context": {"max_tokens": 5000}, "bandit": {"epsilon_floor": 0.01}},
        "replica": {"secret_key": "raw-secret-forbidden"},
        "credential_gateway": {"bind_host": "0.0.0.0", "allowed_hosts": ["*.evil.test"]},
        "models": {"default_effort": "ultra", "api_key": "sk-forbidden"},
    }
    errs = cns_config.validate_v214_repo_config_sections(bad_cfg)
    assert any("storage.auto_scale" in e for e in errs)
    assert any("adaptive.startup_context.max_tokens" in e for e in errs)
    assert any("adaptive.bandit.epsilon_floor" in e for e in errs)
    assert any("replica.secret_key is forbidden" in e for e in errs)
    assert any("credential_gateway.bind_host" in e for e in errs)
    assert any("credential_gateway.allowed_hosts" in e for e in errs)
    assert any("models.default_effort" in e for e in errs)
    assert any("models.api_key is forbidden" in e for e in errs)

    # Zero spurious fallback warning spam when valid cns_repo_config.yaml omits optional sections
    clean_repo = _init_git_repo(tmp_path / "clean_valid_cfg_repo")
    cns_merge_train._WARNED_MERGE_TRAIN_FALLBACK_ROOTS.clear()
    cns_cortex._WARNED_CORTEX_CONFIG_FALLBACK_ROOTS.clear()
    cns_frontier._WARNED_PERCOLATION_FALLBACK_ROOTS.clear()
    caplog.clear()
    with caplog.at_level("WARNING"):
        cns_merge_train.load_merge_train_config(clean_repo)
        cns_cortex.load_cortex_notify_config(clean_repo)
        cns_frontier.load_percolation_config(clean_repo)
    assert not any("FALLBACK" in r.message for r in caplog.records)
