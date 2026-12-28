# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Comprehensive S4-01 tests for Zero-Back-Edge Query + Scoped Notify (<=240B),
Opaque Shadow Refs, Pre-Bisect STALE_CONTRACT Eviction, Disjoint-Trie MAX_BATCH_CAP (64..128),
4-Tier Epistemic AND-OR Falsification Percolation, Lean #109 / RefSyncPrivacyGateMatrix & TLA+ #20.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO_ROOT / "framework"
SCRIPTS = REPO_ROOT / "scripts"
LEAN_DIR = REPO_ROOT / "formal" / "lean"
TLA_DIR = REPO_ROOT / "formal" / "tla"

for _p in (FRAMEWORK, SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_cortex  # noqa: E402
import cns_cortex_sync  # noqa: E402
import cns_frontier  # noqa: E402
import cns_merge_train  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage  # noqa: E402
import export_cns_tables_to_lean as exporter  # noqa: E402
import run_tlc  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_TRUSTED_RUNTIME", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_config._REPO_CONFIG_CACHE.clear()
    cns_board.clear_caches()
    cns_cortex_sync.reset_mirror_coalescers()
    return fake_home


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo(
    path: Path,
    *,
    posture: str = "public",
    extra_cfg: dict[str, Any] | None = None,
) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "s401@swarmcns.local")
    _git(path, "config", "user.name", "S4-01 Test")
    (path / ".gitignore").write_text(
        ".cns-local/\n.cns-board/\n.cns-site/\ninternal/private/\n",
        encoding="utf-8",
    )
    (path / ".cns-board").mkdir(parents=True, exist_ok=True)
    (path / ".cns-local").mkdir(parents=True, exist_ok=True)
    (path / "cns").mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {
        "repo_id": path.name,
        "privacy": {"repo_posture": posture},
    }
    if extra_cfg:
        cfg.update(extra_cfg)
    (path / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    (path / "README.md").write_text(f"# {path.name}\n", encoding="utf-8")
    _git(path, "add", ".gitignore", "cns/cns_repo_config.yaml", "README.md")
    _git(path, "commit", "-m", "init")
    return path


def _make_branch(repo: Path, branch: str, files: dict[str, str], base: str = "main") -> str:
    _git(repo, "checkout", "-b", branch, base)
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        _git(repo, "add", rel)
    _git(repo, "commit", "-m", f"branch {branch}")
    sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    return sha


def _write_passing_receipt(repo: Path, card_id: str = "S4-01") -> str:
    ev_dir = repo / "specs" / "EPIC_070_ADP" / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    rcpt_path = ev_dir / f"verify-{card_id}.log"
    raw = (
        "SwarmCNS Verification Receipt (v2.14.0)\n"
        f"Card: {card_id}\n"
        "Epic: EPIC_070_ADP\n"
        "Command: pytest -q\n"
        "Status: PASS\n"
        "Exit Code: 0\n"
        "Duration (s): 0.42\n"
        "Holdout Gate: NONE\n"
        "\n--- STDOUT ---\nOK\n"
    ).encode("utf-8")
    rcpt_path.write_bytes(raw)
    return "sha256:" + hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# 1. Exhaustive Lean #109 (1,024 States), Extended RefSyncPrivacy (288 States) & TLA+ #20
# ---------------------------------------------------------------------------


def _reference_percolation_gate(
    r_mark: str,
    t_mark: str,
    n_kind: str,
    scope_leq: bool,
    viable_or: bool,
    dwell_ok: bool,
    flip_fuse: bool,
    halt: bool,
) -> str:
    r_val = cns_frontier.EPISTEMIC_RANK[r_mark]
    t_val = cns_frontier.EPISTEMIC_RANK[t_mark]
    if halt:
        return "halt_percolation_paused"
    if not scope_leq:
        return "spawn_clean_room_public_probe"
    if r_val < t_val:
        return "deny_lower_epistemic_rank"
    if r_val <= 1:
        return "mark_contested_query_only"
    if flip_fuse:
        return "quarantine_premise_oscillation"
    if r_val == 2 and not dwell_ok:
        return "enter_suspect_hold_dwell"
    if n_kind == "or_node" and viable_or:
        return "absorb_or_sibling"
    return "percolate_falsified_and_notify"


def test_lean_109_falsification_percolation_gate_exhaustive_1024_states_and_suite_counts() -> None:
    all_mods = sorted((LEAN_DIR / "CnsFormal").glob("*.lean"))
    assert len(all_mods) == 112
    assert len(exporter.generate_lean_files()) == 105
    assert exporter.check_lean_files(LEAN_DIR) == []

    root_lean = (LEAN_DIR / "CnsFormal.lean").read_text(encoding="utf-8")
    for mod in (
        "EpicSplitGateMatrix",
        "FalsificationPercolationGateMatrix",
        "RaceRollUpCommitGateMatrix",
        "DynamicSurgeCeremonyGateMatrix",
        "PodCheckpointFailoverGateMatrix",
    ):
        assert re.search(rf"^import\s+CnsFormal\.{mod}\s*$", root_lean, flags=re.MULTILINE)

    lean_path = LEAN_DIR / "CnsFormal" / "FalsificationPercolationGateMatrix.lean"
    lean_txt = lean_path.read_text(encoding="utf-8")
    for forbidden in ("sorry", "admit", "axiom"):
        assert not re.search(rf"\b{forbidden}\b", lean_txt, flags=re.IGNORECASE)

    for thm in (
        "table_matches_model",
        "reverse_scope_never_percolates",
        "claim_or_agreement_never_cancels_lease",
        "viable_or_sibling_absorbs_percolation",
        "oscillation_fuse_quarantines",
        "lower_rank_never_overturns_higher_rank",
        "roundtrip_unelapsed_dwell_holds_without_lease_cancel",
        "percolate_falsified_iff",
        "gate_exhaustive_coverage",
    ):
        assert re.search(rf"\btheorem\s+{re.escape(thm)}\b", lean_txt), f"Missing theorem {thm}"

    arms = re.findall(
        r"^\s*\|\s*EpistemicRank\.(\w+),\s*EpistemicRank\.(\w+),\s*AndOrKind\.(\w+),\s*"
        r"(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false)\s*=>\s*"
        r"FalsificationPercolationDecision\.(\w+)\s*$",
        lean_txt,
        flags=re.MULTILINE,
    )
    assert len(arms) == 1024
    parsed_lean = {
        (row[0], row[1], row[2], *(b == "true" for b in row[3:8])): row[8]
        for row in arms
    }
    assert len(parsed_lean) == 1024

    seen: set[str] = set()
    for r_mark, t_mark, n_kind, s_ok, v_or, d_ok, f_tr, halt in itertools.product(
        cns_frontier.EPISTEMIC_MARKS,
        cns_frontier.EPISTEMIC_MARKS,
        cns_frontier.PERCOLATION_NODE_KINDS,
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
    ):
        actual = cns_frontier.evaluate_falsification_percolation_gate(
            r_mark, t_mark, n_kind, s_ok, v_or, d_ok, f_tr, halt
        )
        expected = _reference_percolation_gate(
            r_mark, t_mark, n_kind, s_ok, v_or, d_ok, f_tr, halt
        )
        assert actual == expected
        assert parsed_lean[(r_mark, t_mark, n_kind, s_ok, v_or, d_ok, f_tr, halt)] == actual
        seen.add(actual)

        # Invariant spot-checks across all 1,024 states
        if not s_ok:
            assert actual != "percolate_falsified_and_notify"
            assert actual != "absorb_or_sibling"
        if r_mark in ("claim", "agreement"):
            assert actual not in ("percolate_falsified_and_notify", "absorb_or_sibling")
        if n_kind == "or_node" and v_or:
            assert actual != "percolate_falsified_and_notify"

    assert seen == set(cns_frontier.FALSIFICATION_PERCOLATION_DECISIONS)


def test_extended_ref_sync_privacy_gate_288_states_and_opaque_shadow_refs(tmp_path: Path) -> None:
    ref_lean = (LEAN_DIR / "CnsFormal" / "RefSyncPrivacyGateMatrix.lean").read_text(encoding="utf-8")
    assert not re.search(r"\b(sorry|admit|axiom)\b", ref_lean)

    ext_arms = re.findall(
        r"^\s*\|\s*ExtendedRefSyncOp\.(\w+),\s*(true|false),\s*RefSyncScope\.(\w+),\s*"
        r"(true|false),\s*(true|false),\s*(true|false)\s*=>\s*ExtendedRefSyncDecision\.(\w+)\s*$",
        ref_lean,
        flags=re.MULTILINE,
    )
    assert len(ext_arms) == 288
    scope_from_ctor = {
        "scope_public": "public",
        "scope_repo_private": "repo_private",
        "scope_local_private": "local_private",
    }
    parsed_ext = {
        (
            row[0],
            row[1] == "true",
            scope_from_ctor[row[2]],
            row[3] == "true",
            row[4] == "true",
            row[5] == "true",
        ): row[6]
        for row in ext_arms
    }

    seen: set[str] = set()
    for op, sec_ok, sc, post_ok, has_sec, push_ok in itertools.product(
        cns_privacy.EXTENDED_REF_SYNC_OPS,
        (False, True),
        cns_privacy.REF_SYNC_SCOPES,
        (False, True),
        (False, True),
        (False, True),
    ):
        dec = cns_privacy.evaluate_ref_sync_privacy_gate(
            op, sec_ok, sc, post_ok, has_sec, push_ok
        )
        assert parsed_ext[(op, sec_ok, sc, post_ok, has_sec, push_ok)] == dec
        seen.add(dec)
        if sc == "local_private" and op != "pull":
            assert not dec.startswith("allow_push")

    assert seen == set(cns_privacy.EXTENDED_REF_SYNC_DECISIONS)

    # Verify opaque shadow ref routing leaks zero raw scope/card/symbol tokens.
    pub_repo = _init_repo(tmp_path / "pub_repo", posture="public")
    team_repo = _init_repo(tmp_path / "team_repo", posture="private_team")

    shadow_pub = cns_privacy.route_shadow_ref_sync(
        pub_repo,
        op="push_shadow",
        scope_id="public",
        pod_id="pod-alpha",
        slot_key="EPIC_SECRET_CARD/symbol:TopSecretLemma",
        hmac_secret=b"unit-test-hmac-secret",
    )
    assert shadow_pub["decision"] == "allow_push_shadow"
    assert shadow_pub["allowed"] is True
    assert cns_privacy.validate_opaque_shadow_ref_name(shadow_pub["ref_name"]) is True
    assert "EPIC_SECRET" not in shadow_pub["ref_name"]
    assert "TopSecret" not in shadow_pub["ref_name"]
    assert "public" not in shadow_pub["ref_name"]

    for op in ("push_shadow", "push_notify", "push_checkpoint"):
        priv_route = cns_privacy.route_shadow_ref_sync(
            team_repo,
            op=op,
            scope_id="local_private",
            pod_id="pod-alpha",
            slot_key="priv-slot",
            hmac_secret=b"unit-test-hmac-secret",
        )
        assert priv_route["decision"] == "skip_local_only_private"
        assert priv_route["push_allowed"] is False

    # repo_private allowed on private_team (non-public remote), skipped on public posture.
    rp_pub = cns_privacy.route_shadow_ref_sync(
        pub_repo, op="push_shadow", scope_id="repo_private", pod_id="pod-a"
    )
    rp_team = cns_privacy.route_shadow_ref_sync(
        team_repo, op="push_shadow", scope_id="repo_private", pod_id="pod-a"
    )
    assert rp_pub["decision"] == "skip_local_only_private"
    assert rp_team["decision"] == "allow_push_shadow"


def test_tla_20_falsification_percolation_tlc_verification() -> None:
    assert len(run_tlc.KNOWN_TLA_MODULES) == 22
    assert "CnsFalsificationPercolation" in run_tlc.KNOWN_TLA_MODULES
    tla_file = TLA_DIR / "CnsFalsificationPercolation.tla"
    assert tla_file.is_file()
    txt = tla_file.read_text(encoding="utf-8")
    for inv in (
        "InvPriv06ZeroLeakage",
        "InvNoUnverifiedLeaseCancel",
        "InvMonotonicInvalidationEpoch",
        "IndInv",
        "LivenessPercolationTerminates",
    ):
        assert inv in txt

    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "run_tlc.py"), "--module", "CnsFalsificationPercolation", "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    if not payload.get("skipped"):
        assert len(payload["results"]) == 3
        assert all(r["ok"] for r in payload["results"])


# ---------------------------------------------------------------------------
# 2. Zero-Back-Edge Tries, <=240B Scoped Notify (500ms Debounce) & Cortex Query
# ---------------------------------------------------------------------------


def test_zero_back_edge_private_import_of_public_leaks_zero_bits(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "zbe_repo")
    pub_viewer = cns_storage.ViewerContext.public_only()
    priv_viewer = cns_storage.ViewerContext.local_cli()

    # Baseline public state before any local_private activity.
    cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="symbol:Core.PublicTheorem",
        payload={"signature": "theorem PublicTheorem : True"},
        scope_id="public",
        author="pub-prover",
        viewer=pub_viewer,
    )
    pub_facts_before = (repo / ".cns-board" / "cortex" / "facts.jsonl").read_bytes()
    pub_meta_before = (repo / ".cns-board" / "cortex" / "meta.json").read_bytes()

    # A public branch is FORBIDDEN from importing a local_private symbol.
    with pytest.raises(cns_cortex.CortexPermissionError):
        cns_cortex.register_reverse_dependency(
            repo,
            holder="pub-worker",
            imported_keys=["symbol:Stealth.SecretLemma"],
            subscriber_scope_id="public",
            imported_scope_id="local_private",
            viewer=priv_viewer,
        )

    # Multiple local_private workers subscribe to symbol:Core.PublicTheorem (and claim private leases).
    for idx in range(5):
        cns_cortex.register_reverse_dependency(
            repo,
            holder=f"priv-worker-{idx}",
            imported_keys=["symbol:Core.PublicTheorem"],
            subscriber_scope_id="local_private",
            imported_scope_id="public",
            branch=f"priv/br-{idx}",
            card_id=f"P-{idx}",
            contract_shas={"symbol:Core.PublicTheorem": "11112222"},
            viewer=priv_viewer,
        )
    cns_cortex.claim_semantic_lease(
        repo,
        "symbol:Stealth.SecretConsumer",
        holder="priv-worker-0",
        scope_id="local_private",
        viewer=priv_viewer,
    )

    # Public files and public trie are 100% untouched (0 back-edges, 0 count side-channels)!
    assert (repo / ".cns-board" / "cortex" / "facts.jsonl").read_bytes() == pub_facts_before
    assert (repo / ".cns-board" / "cortex" / "meta.json").read_bytes() == pub_meta_before
    pub_subs = cns_cortex.list_scope_reverse_dependencies(repo, scope_id="public", viewer=pub_viewer)
    assert pub_subs["subscriber_count"] == 0

    who_pub = cns_cortex.cortex_query(
        repo, "who-owns", target_key="symbol:Core.PublicTheorem", viewer=pub_viewer
    )
    assert who_pub["subscriber_count"] == 0
    assert who_pub["owner_count"] == 0

    # Cleared local_private viewer sees all 5 subscribers in local_private.
    who_priv = cns_cortex.cortex_query(
        repo, "who-owns", target_key="symbol:Core.PublicTheorem", viewer=priv_viewer
    )
    assert who_priv["subscriber_count"] == 5

    # Public CONTRACT_CHANGED notifies local_private holders via pull without mutating public notify cursor!
    pub_change = cns_cortex.publish_fact(
        repo,
        fact_type="CONTRACT_CHANGED",
        target_key="symbol:Core.PublicTheorem",
        payload={"old_sha": "11112222aaaa", "new_sha": "99998888bbbb"},
        scope_id="public",
        author="pub-lead",
        viewer=pub_viewer,
    )
    assert pub_change["scoped_notify"] is not None
    wire_bytes = cns_cortex.validate_scoped_notify_delta(pub_change["scoped_notify"])
    assert len(wire_bytes) <= 240

    poll_priv = cns_cortex.poll_scoped_notifications(
        repo,
        subscriber_scope_id="local_private",
        viewer=priv_viewer,
        now_ms=10_000,
    )
    assert poll_priv["delivered_count"] == 5
    assert all(d["wire_bytes"] <= 240 for d in poll_priv["deliveries"])

    # Conversely, a local_private CONTRACT_CHANGED is completely invisible to public Query & Notify!
    cns_cortex.publish_fact(
        repo,
        fact_type="CONTRACT_CHANGED",
        target_key="symbol:Stealth.SecretConsumer",
        payload={"old_sha": "aaaa0000", "new_sha": "bbbb1111"},
        scope_id="local_private",
        author="priv-lead",
        viewer=priv_viewer,
    )
    changed_pub = cns_cortex.cortex_query(repo, "changed-since", since_seq=0, viewer=pub_viewer)
    assert all(f["scope_id"] == "public" for f in changed_pub["facts"])
    assert all("Stealth" not in d["key"] for d in changed_pub["notify_deltas"])

    cold_pub = cns_cortex.cortex_query(
        repo, "cold-scopes", idle_seconds=60, now_epoch=9_999_999_999, viewer=pub_viewer
    )
    assert [s["scope_id"] for s in cold_pub["cold_scopes"]] == ["public"]
    assert cold_pub["hot_scopes"] == []


def test_scoped_notify_240b_zero_prose_budget_500ms_debounce_and_cross_pod_sync(tmp_path: Path) -> None:
    repo = _init_repo(
        tmp_path / "notify_repo",
        extra_cfg={"cortex": {"notify_max_bytes": 240, "notify_debounce_ms": 500, "cold_scope_idle_seconds": 300}},
    )
    viewer = cns_storage.ViewerContext.public_only()

    # Prose / unknown keys are rejected fail-closed.
    with pytest.raises(ValueError, match="prose"):
        cns_cortex.emit_scoped_notify(
            repo,
            ev="CONTRACT_CHANGED",
            key="symbol:Api.Auth",
            extra_fields={"prose_message": "Hey everyone I changed Auth!"},
            viewer=viewer,
        )
    with pytest.raises(ValueError):
        cns_cortex.build_scoped_notify_delta("CONTRACT_CHANGED", "symbol:has spaces prose")

    # Overlong deep key compacts deterministically within <= 240B UTF-8 wire budget.
    deep_key = "symbol:" + "/".join(f"very_deep_submodule_segment_{i:02d}" for i in range(14))
    compact_delta = cns_cortex.build_scoped_notify_delta(
        "CONTRACT_CHANGED",
        deep_key,
        old_sha="abcdef0123456789",
        new_sha="9876543210fedcba",
        rank=3,
        epoch=42,
    )
    assert len(cns_cortex.validate_scoped_notify_delta(compact_delta)) <= 240

    # Register 1 subscriber and emit rapid deltas to test 500ms per-holder debounce.
    cns_cortex.register_reverse_dependency(
        repo,
        holder="holder-alpha",
        imported_keys=["path:src/api/**"],
        subscriber_scope_id="public",
        viewer=viewer,
    )

    cns_cortex.emit_scoped_notify(
        repo, ev="CONTRACT_CHANGED", key="path:src/api/v1.py", old_sha="1111", new_sha="2222", epoch=1, viewer=viewer
    )
    p1 = cns_cortex.poll_scoped_notifications(repo, subscriber_scope_id="public", viewer=viewer, now_ms=1000)
    assert p1["delivered_count"] == 1
    assert p1["deliveries"][0]["coalesced_count"] == 1

    # Two rapid updates at t=1150ms and t=1350ms (inside 500ms cooldown) buffer without duplicate wakeups!
    cns_cortex.emit_scoped_notify(
        repo, ev="CONTRACT_CHANGED", key="path:src/api/v2.py", old_sha="2222", new_sha="3333", epoch=2, viewer=viewer
    )
    p2 = cns_cortex.poll_scoped_notifications(repo, subscriber_scope_id="public", viewer=viewer, now_ms=1150)
    assert p2["delivered_count"] == 0
    assert p2["buffered_holders"] == ["holder-alpha"]

    cns_cortex.emit_scoped_notify(
        repo, ev="CONTRACT_CHANGED", key="path:src/api/v3.py", old_sha="3333", new_sha="4444", epoch=3, viewer=viewer
    )
    p3 = cns_cortex.poll_scoped_notifications(repo, subscriber_scope_id="public", viewer=viewer, now_ms=1350)
    assert p3["delivered_count"] == 0

    # At t=1500ms (500ms elapsed), both buffered deltas coalesce into 1 single <=240B wakeup!
    p4 = cns_cortex.poll_scoped_notifications(repo, subscriber_scope_id="public", viewer=viewer, now_ms=1500)
    assert p4["delivered_count"] == 1
    assert p4["deliveries"][0]["coalesced_count"] == 2
    assert p4["deliveries"][0]["wire_delta"]["epoch"] == 3
    assert p4["deliveries"][0]["wire_bytes"] <= 240

    # Cross-pod notify sync via GitRefCortexSync pushes public and skips local_private.
    mirror = tmp_path / "notify_mirror.git"
    mirror.mkdir()
    _git(mirror, "init", "--bare")
    pod_b = _init_repo(tmp_path / "pod_b")
    sync_a = cns_cortex_sync.GitRefCortexSync(repo, mirror, pod_id="pod-a")
    sync_b = cns_cortex_sync.GitRefCortexSync(pod_b, mirror, pod_id="pod-b")

    deltas_pub = cns_cortex.list_scoped_notify_deltas(repo, scope_id="public", viewer=viewer)
    push_pub = sync_a.push_scoped_notifications(deltas_pub, scope_id="public")
    assert push_pub["decision"] == "allow_push_notify"
    assert push_pub["pushed"] == len(deltas_pub)

    push_priv = sync_a.push_scoped_notifications(deltas_pub, scope_id="local_private")
    assert push_priv["decision"] == "skip_local_only_private"
    assert push_priv["pushed"] == 0

    pulled_on_b = sync_b.pull_scoped_notifications(scope_id="public", exclude_pod="pod-b")
    assert len(pulled_on_b) == len(deltas_pub)


# ---------------------------------------------------------------------------
# 3. Pre-Bisect STALE_CONTRACT Short-Circuit & Disjoint-Trie MAX_BATCH_CAP (64..128)
# ---------------------------------------------------------------------------


def test_merge_train_pre_bisect_stale_contract_eviction_and_priv06_isolation(tmp_path: Path) -> None:
    repo = _init_repo(
        tmp_path / "mt_stale_repo",
        extra_cfg={
            "merge_train": {
                "batch_cap": 32,
                "disjoint_batch_cap": 96,
                "max_batch_cap": 128,
                "initial_batch_size": 8,
                "stale_contract_preflight": True,
            }
        },
    )
    rcpt_sha = _write_passing_receipt(repo, "S4-MT")
    priv_viewer = cns_storage.ViewerContext.local_cli()
    pub_viewer = cns_storage.ViewerContext.public_only()

    # Land a public CONTRACT_CHANGED on symbol:Auth.Token and a verified FALSIFIED(rank=3) on symbol:Math.BadLemma.
    cns_cortex.publish_fact(
        repo,
        fact_type="CONTRACT_CHANGED",
        target_key="symbol:Auth.Token",
        payload={"old_sha": "old11111", "new_sha": "new22222"},
        scope_id="public",
        author="lead",
        viewer=pub_viewer,
    )
    cns_cortex.publish_fact(
        repo,
        fact_type="FALSIFIED",
        target_key="symbol:Math.BadLemma",
        payload={"reason": "Counterexample n=0"},
        scope_id="public",
        verify_receipt_sha=rcpt_sha,
        author="lean-kernel",
        viewer=pub_viewer,
    )
    # Unverified rank-0 FALSIFIED claim on symbol:Math.GoodLemma MUST NOT evict branches!
    cns_cortex.publish_fact(
        repo,
        fact_type="FALSIFIED",
        target_key="symbol:Math.GoodLemma",
        payload={"rank": 0, "reason": "unverified rumour"},
        scope_id="public",
        author="rumour-agent",
        viewer=pub_viewer,
    )
    # Private local_private CONTRACT_CHANGED MUST NOT evict public branches!
    cns_cortex.publish_fact(
        repo,
        fact_type="CONTRACT_CHANGED",
        target_key="symbol:Shared.PublicInterface",
        payload={"old_sha": "pub00000", "new_sha": "priv9999"},
        scope_id="local_private",
        author="priv-lead",
        viewer=priv_viewer,
    )

    _make_branch(repo, "br-stale-contract", {"stale1.py": "x = 1\n"})
    _make_branch(repo, "br-falsified-dep", {"stale2.py": "x = 2\n"})
    _make_branch(repo, "br-clean-1", {"clean1.py": "x = 3\n"})
    _make_branch(repo, "br-clean-2", {"clean2.py": "x = 4\n"})

    cns_merge_train.enqueue_branch(
        repo,
        "br-stale-contract",
        verify_receipt_sha=rcpt_sha,
        scope_id="public",
        imported_contract_shas={"symbol:Auth.Token": "old11111"},
    )
    cns_merge_train.enqueue_branch(
        repo,
        "br-falsified-dep",
        verify_receipt_sha=rcpt_sha,
        scope_id="public",
        imported_contract_shas={"symbol:Math.BadLemma": "abcd1234"},
    )
    cns_merge_train.enqueue_branch(
        repo,
        "br-clean-1",
        verify_receipt_sha=rcpt_sha,
        scope_id="public",
        imported_contract_shas={
            "symbol:Auth.Token": "new22222",
            "symbol:Math.GoodLemma": "good5555",
            "symbol:Shared.PublicInterface": "pub00000",
        },
    )
    cns_merge_train.enqueue_branch(
        repo,
        "br-clean-2",
        verify_receipt_sha=rcpt_sha,
        scope_id="public",
    )

    verify_calls: list[list[str]] = []

    def _verify_hook(_root: Path, _tree_oid: str, entries: list[dict[str, Any]]) -> tuple[bool, str]:
        verify_calls.append([str(e["branch"]) for e in entries])
        return True, ""

    res = cns_merge_train.run_merge_train(
        repo,
        target_ref="refs/heads/main",
        verify_tree_fn=_verify_hook,
        max_batch_size=4,
    )
    assert res["ok"] is True
    assert res["stale_contract_evicted_count"] == 2
    evicted_names = {e["branch"] for e in res["stale_contract_evicted"]}
    assert evicted_names == {"br-stale-contract", "br-falsified-dep"}
    assert all(e["eviction_code"] == "STALE_CONTRACT" for e in res["stale_contract_evicted"])

    # Clean siblings landed in 1 single speculative pass (ZERO bisection runs wasted on stale branches)!
    assert {e["branch"] for e in res["landed"]} == {"br-clean-1", "br-clean-2"}
    assert res["bisect_steps"] == 1
    assert verify_calls == [["br-clean-1", "br-clean-2"]]


def test_merge_train_disjoint_trie_scales_batch_cap_above_64(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    # Bare repo without cns_repo_config.yaml logs DEFAULT_MERGE_TRAIN_CONFIG_FALLBACK once;
    # valid repo config without optional 'merge_train:' suppresses spurious warning spam (P4-12).
    bare_repo = tmp_path / "mt_bare"
    bare_repo.mkdir()
    cns_merge_train._WARNED_MERGE_TRAIN_FALLBACK_ROOTS.clear()
    with caplog.at_level("WARNING"):
        fb_bare = cns_merge_train.load_merge_train_config(bare_repo)
    assert fb_bare["used_fallback"] is True
    assert any("DEFAULT_MERGE_TRAIN_CONFIG_FALLBACK" in r.message for r in caplog.records)

    caplog.clear()
    unconf_repo = _init_repo(tmp_path / "mt_unconf")
    cns_merge_train._WARNED_MERGE_TRAIN_FALLBACK_ROOTS.clear()
    with caplog.at_level("WARNING"):
        fb = cns_merge_train.load_merge_train_config(unconf_repo)
    assert fb["used_fallback"] is True
    assert fb["batch_cap"] == 32
    assert fb["disjoint_batch_cap"] == 64
    assert not any("DEFAULT_MERGE_TRAIN_CONFIG_FALLBACK" in r.message for r in caplog.records)

    repo = _init_repo(
        tmp_path / "mt_disjoint_72",
        extra_cfg={
            "merge_train": {
                "batch_cap": 32,
                "disjoint_batch_cap": 96,
                "max_batch_cap": 128,
                "initial_batch_size": 96,
            }
        },
    )
    rcpt_sha = _write_passing_receipt(repo, "S4-72")

    for i in range(72):
        br = f"disjoint-br-{i:03d}"
        rel_file = f"pkg/m_{i:03d}/impl.py"
        _make_branch(repo, br, {rel_file: f"VAL = {i}\n"})
        cns_merge_train.enqueue_branch(
            repo,
            br,
            verify_receipt_sha=rcpt_sha,
            owns_paths=[f"path:pkg/m_{i:03d}/**", f"symbol:Pkg.M{i:03d}"],
        )

    res = cns_merge_train.run_merge_train(repo, target_ref="refs/heads/main")
    assert res["ok"] is True
    assert res["disjoint_trie_batch"] is True
    assert res["effective_batch_cap"] == 96
    assert res["landed_count"] == 72
    assert res["bounced_count"] == 0
    assert res["bisect_steps"] == 1


# ---------------------------------------------------------------------------
# 4. 4-Tier Epistemic AND-OR Falsification Percolation & Clean-Room PRIV-06 Gate
# ---------------------------------------------------------------------------


def test_epistemic_and_or_percolation_dwell_quarantine_or_absorption_and_clean_room(tmp_path: Path) -> None:
    repo = _init_repo(
        tmp_path / "percolate_repo",
        extra_cfg={
            "percolation": {
                "base_dwell_seconds": 60.0,
                "oscillation_window_seconds": 1800.0,
                "max_flips_before_quarantine": 2,
            }
        },
    )
    pub_viewer = cns_storage.ViewerContext.public_only()
    priv_viewer = cns_storage.ViewerContext.local_cli()
    rcpt_sha = _write_passing_receipt(repo, "S4-PERC")

    # Active semantic leases on leaf A, leaf B (viable OR sibling), OR_NODE, and ROOT_AND.
    for key, holder in (
        ("subgoal:Leaf.A", "worker-a"),
        ("subgoal:Leaf.B", "worker-b"),
        ("subgoal:Node.OR", "worker-or"),
        ("subgoal:Root.AND", "worker-root"),
    ):
        cns_cortex.claim_semantic_lease(
            repo, key, holder=holder, scope_id="public", viewer=pub_viewer
        )

    graph = {
        "Leaf.A": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": [],
            "target_key": "subgoal:Leaf.A",
        },
        "Leaf.B": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": [],
            "target_key": "subgoal:Leaf.B",
        },
        "Node.OR": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "OR",
            "children": ["Leaf.A", "Leaf.B"],
            "target_key": "subgoal:Node.OR",
        },
        "Root.AND": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": ["Node.OR"],
            "target_key": "subgoal:Root.AND",
        },
        "Osc.Node": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": [],
            "target_key": "subgoal:Osc.Node",
        },
    }

    # 1. Claim / Agreement refutations mark CONTESTED only (0 lease cancels!).
    res_claim = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Leaf.A",
        refuter_rank="agreement",
        refuter_scope_id="public",
        graph_nodes=graph,
        viewer=pub_viewer,
    )
    assert res_claim["contested_nodes"] == ["Leaf.A"]
    assert res_claim["cancelled_leases"] == []
    assert res_claim["falsified_nodes"] == []
    leases_after_claim = {
        rec["lease_key"]: rec["status"]
        for rec in cns_cortex.list_semantic_leases(repo, viewer=pub_viewer)["leases"]
    }
    assert leases_after_claim["subgoal:Leaf.A"] == "active"

    # 2. Roundtrip refutation on Osc.Node enters exponential SUSPECT_HOLD (60s, 120s) on genuine polarity flips,
    # preserves dwell on idempotent re-deliveries, and quarantines on >2 polarity flips!
    r_hold1 = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Osc.Node",
        refuter_rank="roundtrip",
        refuter_scope_id="public",
        graph_nodes=graph,
        now_epoch=1000.0,
        viewer=pub_viewer,
    )
    assert r_hold1["suspect_hold_nodes"] == ["Osc.Node"]
    assert r_hold1["events"][0]["dwell_seconds"] == 60.0

    # Idempotent re-delivery while already in suspect_hold preserves dwell & flip count
    r_hold1_dup = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Osc.Node",
        refuter_rank="roundtrip",
        refuter_scope_id="public",
        graph_nodes=graph,
        now_epoch=1005.0,
        viewer=pub_viewer,
    )
    assert r_hold1_dup["events"][0]["dwell_seconds"] == 60.0

    cns_frontier.affirm_or_clear_suspect_hold(
        repo, "Osc.Node", scope_id="public", now_epoch=1008.0, viewer=pub_viewer
    )

    r_hold2 = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Osc.Node",
        refuter_rank="roundtrip",
        refuter_scope_id="public",
        graph_nodes=graph,
        now_epoch=1010.0,
        viewer=pub_viewer,
    )
    assert r_hold2["suspect_hold_nodes"] == ["Osc.Node"]
    assert r_hold2["events"][0]["dwell_seconds"] == 120.0

    cns_frontier.affirm_or_clear_suspect_hold(
        repo, "Osc.Node", scope_id="public", now_epoch=1015.0, viewer=pub_viewer
    )

    r_quar = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Osc.Node",
        refuter_rank="roundtrip",
        refuter_scope_id="public",
        graph_nodes=graph,
        now_epoch=1020.0,
        viewer=pub_viewer,
    )
    assert r_quar["quarantined_nodes"] == ["Osc.Node"]
    osc_state = cns_frontier.get_percolation_node_state(repo, "Osc.Node", scope_id="public", viewer=pub_viewer)
    assert osc_state["quarantined"] is True
    assert osc_state["status"] == "premise_oscillation_quarantine"

    # 3. Kernel (rank 3) refutation on Leaf.A: falsifies Leaf.A, absorbed at Node.OR because Leaf.B is viable!
    r_kern_a = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Leaf.A",
        refuter_rank="kernel",
        refuter_scope_id="public",
        graph_nodes=graph,
        verify_receipt_sha=rcpt_sha,
        viewer=pub_viewer,
    )
    assert r_kern_a["falsified_nodes"] == ["Leaf.A"]
    assert r_kern_a["absorbed_or_nodes"] == ["Node.OR"]
    assert "Root.AND" not in r_kern_a["falsified_nodes"]
    root_st_mid = cns_frontier.get_percolation_node_state(repo, "Root.AND", scope_id="public", viewer=pub_viewer)
    assert root_st_mid["falsified"] is False
    assert root_st_mid["invalidation_epoch"] == 0

    # 4. Now Leaf.B is ALSO kernel-falsified -> Node.OR has 0 viable siblings -> cascades to Node.OR and Root.AND!
    r_kern_b = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Leaf.B",
        refuter_rank="kernel",
        refuter_scope_id="public",
        graph_nodes=graph,
        verify_receipt_sha=rcpt_sha,
        viewer=pub_viewer,
    )
    assert r_kern_b["falsified_nodes"] == ["Leaf.B", "Node.OR", "Root.AND"]
    root_st_end = cns_frontier.get_percolation_node_state(repo, "Root.AND", scope_id="public", viewer=pub_viewer)
    assert root_st_end["falsified"] is True
    assert root_st_end["invalidation_epoch"] == 1
    assert all(len(cns_cortex.validate_scoped_notify_delta(d)) <= 240 for d in r_kern_b["scoped_notifies"])

    # 5. Clean-Room Public Reproducer PRIV-06 Gate: local_private refutation targeting public leaks 0 bits!
    pub_untouched = {
        "Public.Conjecture": {
            "scope_id": "public",
            "epistemic_mark": "claim",
            "node_kind": "AND",
            "premises": [],
            "target_key": "subgoal:Public.Conjecture",
        }
    }
    pub_facts_snapshot = cns_cortex.list_cortex_facts(repo, viewer=pub_viewer)["total_visible"]
    r_priv_to_pub = cns_frontier.percolate_epistemic_falsification(
        repo,
        refuted_node_id="Public.Conjecture",
        refuter_rank="kernel",
        refuter_scope_id="local_private",
        graph_nodes=pub_untouched,
        viewer=priv_viewer,
    )
    assert len(r_priv_to_pub["clean_room_probes"]) == 1
    assert r_priv_to_pub["falsified_nodes"] == []
    assert cns_cortex.list_cortex_facts(repo, viewer=pub_viewer)["total_visible"] == pub_facts_snapshot
    pub_conj_state = cns_frontier.get_percolation_node_state(
        repo, "Public.Conjecture", scope_id="public", viewer=pub_viewer
    )
    assert pub_conj_state["falsified"] is False
    assert pub_conj_state["contested"] is False
    assert cns_frontier.list_clean_room_public_probes(repo, viewer=pub_viewer) == []
    assert len(cns_frontier.list_clean_room_public_probes(repo, viewer=priv_viewer)) == 1


def test_tier0_zero_sqlite_import_and_frontier_falsified_projection(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(FRAMEWORK)!r}); "
                "import cns_cortex, cns_cortex_sync, cns_merge_train, cns_privacy, cns_frontier; "
                "assert 'sqlite3' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout

    repo = _init_repo(tmp_path / "frontier_proj_repo")
    pub_viewer = cns_storage.ViewerContext.public_only()
    rcpt_sha = _write_passing_receipt(repo, "S4-FRT")

    cns_cortex.publish_fact(
        repo,
        fact_type="FALSIFIED",
        target_key="subgoal:Conjecture.Alpha",
        payload={"summary": "Disproved at n=0"},
        scope_id="public",
        verify_receipt_sha=rcpt_sha,
        author="lean-kernel",
        viewer=pub_viewer,
    )
    nodes_by_lens: dict[str, dict[str, dict[str, Any]]] = {}
    dead_ends, _races = cns_frontier._enrich_with_cortex(
        repo, nodes_by_lens, viewer=pub_viewer, locked_scopes=set()
    )
    assert any(d["target_key"] == "subgoal:Conjecture.Alpha" for d in dead_ends)
    proj_node = nodes_by_lens["lean-proof"]["cortex:subgoal:Conjecture.Alpha"]
    assert proj_node["state"] == "backtracked"
    assert proj_node["epistemic_mark"] == "kernel"

