"""Tests for EPIC_067_LNS/S3-02: Hub Tier-1 Declarative Lens Export (cns.hub.lens.v1)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_cortex  # noqa: E402
import cns_frontier  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _init_repo(tmp_path: Path, *, with_config: str = "", hub_yaml: str | None = None) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(with_config or "modules: []\n", encoding="utf-8")
    if hub_yaml is not None:
        (repo / "cns" / "hub.yaml").write_text(hub_yaml, encoding="utf-8")
    return repo


def _write_epic_and_cards(
    repo: Path,
    epic_id: str,
    cards: dict[str, tuple[str, dict[str, object]]],
) -> Path:
    ep_dir = repo / "specs" / epic_id
    work_dir = ep_dir / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: Test Epic {epic_id}\nstatus: active\n---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    for cid, (title, meta) in cards.items():
        lines = ["---", f"id: {cid}", f'title: "{title}"']
        for k, v in meta.items():
            lines.append(f"{k}: {json.dumps(v)}")
        lines.extend(["---", "", f"# {cid} — {title}", ""])
        (work_dir / f"{cid}.md").write_text("\n".join(lines), encoding="utf-8")
    return ep_dir


def _block_map(snapshot: dict[str, object]) -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for blk in snapshot["blocks"]:  # type: ignore[index]
        out[str(blk["type"])] = blk  # type: ignore[assignment]
    return out


class _FakeLeanHook:
    def site_snapshot(self, root: Path, *, exclude_private: bool = False) -> dict[str, object]:
        cards: list[dict[str, object]] = [
            {
                "id": "L-01",
                "epic": "EPIC_LEAN",
                "status": "done",
                "axioms_checked": True,
                "owns_paths": ["Proof/Core.lean"],
                "scope_id": "public",
            },
            {
                "id": "L-02",
                "epic": "EPIC_LEAN",
                "status": "in_progress",
                "axioms_checked": False,
                "owns_paths": ["Proof/Main.lean"],
                "scope_id": "public",
            },
        ]
        nodes: list[dict[str, object]] = [
            {
                "id": "Core.base_lemma",
                "name": "base_lemma",
                "file": "Proof/Core.lean",
                "kind": "lemma",
                "has_sorry": False,
                "is_goal": False,
                "scope_id": "public",
            },
            {
                "id": "Main.target_thm",
                "name": "target_thm",
                "file": "Proof/Main.lean",
                "kind": "theorem",
                "has_sorry": True,
                "is_goal": True,
                "scope_id": "public",
            },
        ]
        if not exclude_private:
            nodes.append(
                {
                    "id": "Secret.private_lemma",
                    "name": "SENTINEL_LEAN_PRIVATE",
                    "file": "Proof/Secret.lean",
                    "kind": "theorem",
                    "has_sorry": False,
                    "scope_id": "local_private",
                }
            )
        # Even if a buggy hook ignores exclude_private for one custom-scoped node,
        # cns_frontier MUST still drop it before aggregation.
        nodes.append(
            {
                "id": "Mount.hidden_thm",
                "name": "SENTINEL_MOUNT_SECRET",
                "file": "Proof/Mount.lean",
                "kind": "theorem",
                "has_sorry": False,
                "scope_id": "mount:enclave",
            }
        )
        return {
            "cards": cards,
            "sorry_burndown": [
                {"file": "Proof/Core.lean", "module": "Proof.Core"},
                {"file": "Proof/Main.lean", "module": "Proof.Main"},
            ],
            "load_bearing_graph": {
                "nodes": nodes,
                "edges": [{"from": "Main.target_thm", "to": "Core.base_lemma"}],
            },
        }


class _FakeExperimentsHook:
    def site_snapshot(self, root: Path, *, exclude_private: bool = False) -> dict[str, object]:
        leaderboard = [
            {
                "id": "E-01",
                "epic": "EPIC_EXP",
                "title": "Baseline run",
                "wave": 0,
                "keep_decision": "keep",
                "oracle_type": "benchmark",
                "metric_name": "cost_usd",
                "metric_direction": "min",
                "baseline_value": 4.80,
                "candidate_value": 4.80,
                "scope_id": "public",
            },
            {
                "id": "E-02",
                "epic": "EPIC_EXP",
                "title": "Candidate pruning",
                "wave": 1,
                "parent_exp": "E-01",
                "keep_decision": "discard",
                "metric_name": "cost_usd",
                "metric_direction": "min",
                "baseline_value": 4.80,
                "candidate_value": 6.10,
                "scope_id": "public",
            },
            {
                "id": "E-03",
                "epic": "EPIC_EXP",
                "title": "Flash quantized",
                "wave": 2,
                "parent_exp": "E-01",
                "keep_decision": "beam_keep",
                "eval_script_sha256": "a" * 64,
                "metric_name": "cost_usd",
                "metric_direction": "min",
                "baseline_value": 4.80,
                "candidate_value": 1.25,
                "scope_id": "public",
            },
            {
                "id": "E-PRIV",
                "epic": "EPIC_EXP",
                "title": "SENTINEL_EXP_TENANT",
                "wave": 3,
                "keep_decision": "keep",
                "candidate_value": 0.01,
                "scope_id": "tenant:acme",
            },
        ]
        return {"leaderboard": leaderboard, "recent_ledger": []}


class _FakeTheoryHook:
    def site_snapshot(self, root: Path, *, exclude_private: bool = False) -> dict[str, object]:
        return {
            "nodes": [
                {
                    "key": "Q1",
                    "kind": "question",
                    "title": "Does bound hold for k=4?",
                    "state": "live",
                    "status": "in_progress",
                    "scope_id": "public",
                },
                {
                    "key": "H1",
                    "kind": "claim",
                    "title": "Spectral gap implies bound",
                    "state": "live",
                    "status": "done",
                    "verdict": "established",
                    "verified_receipt": True,
                    "scope_id": "public",
                },
                {
                    "key": "H2",
                    "kind": "claim",
                    "title": "Naive greedy suffices",
                    "state": "refuted",
                    "status": "done",
                    "scope_id": "public",
                },
                {
                    "key": "SECRET-Q",
                    "kind": "question",
                    "title": "SENTINEL_THEORY_REPO_PRIVATE",
                    "state": "live",
                    "status": "done",
                    "scope_id": "repo_private",
                },
            ],
            "edges": [
                {"from": "H1", "to": "Q1", "rel": "supports"},
                {"from": "H2", "to": "Q1", "rel": "refutes"},
            ],
        }


# ---------------------------------------------------------------------------
# 1. Strict public-only clamping (zero private/custom scope leak or count oracle)
# ---------------------------------------------------------------------------


def test_export_hub_lens_public_only_clamping_zero_leak_or_count_oracle(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)

    # Emit public nodes (including a failing gap node)
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="lean-proof",
        node_id="lean:Pub.ok",
        state="solved",
        domain="lean",
        epistemic_mark="kernel",
        title="Public solved lemma",
        depth=0,
        scope_id="public",
        outcome="pass",
    )
    for idx in range(3):
        cns_frontier.emit_frontier_event(
            repo,
            lens_id="lean-proof",
            node_id="lean:Pub.gap",
            state="testing",
            domain="lean",
            title="Public stuck lemma",
            depth=1,
            scope_id="public",
            outcome="fail",
            model=f"model-{idx}",
            error_signature="unsolved goals",
        )

    baseline = cns_frontier.export_hub_lens_snapshot(repo, lens_id="lean-proof")
    assert cns_frontier.validate_hub_lens_snapshot(baseline) == []

    # Add private, repo_private, mount:*, tenant:* stream events + cortex facts
    for sc, sentinel in (
        ("local_private", "SENTINEL_LOCAL_PRIVATE_NODE"),
        ("repo_private", "SENTINEL_REPO_PRIVATE_NODE"),
        ("mount:enclave", "SENTINEL_MOUNT_ENCLAVE_NODE"),
        ("tenant:acme", "SENTINEL_TENANT_ACME_NODE"),
    ):
        for i in range(4):
            cns_frontier.emit_frontier_event(
                repo,
                lens_id="lean-proof",
                node_id=f"lean:Priv.{sentinel}_{i}",
                state="solved" if i == 0 else "testing",
                domain="lean",
                epistemic_mark="kernel",
                title=sentinel,
                depth=2 + i,
                scope_id=sc,
                outcome="fail" if i > 0 else "pass",
                model=f"priv-m-{i}",
                error_signature=sentinel,
            )

    cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="SENTINEL_CORTEX_PRIVATE",
        payload={"summary": "SENTINEL_CORTEX_SECRET_REASON"},
        scope_id="local_private",
    )

    after = cns_frontier.export_hub_lens_snapshot(repo, lens_id="lean-proof")
    assert cns_frontier.validate_hub_lens_snapshot(after) == []

    raw = json.dumps(after)
    for forbidden in (
        "SENTINEL_LOCAL_PRIVATE_NODE",
        "SENTINEL_REPO_PRIVATE_NODE",
        "SENTINEL_MOUNT_ENCLAVE_NODE",
        "SENTINEL_TENANT_ACME_NODE",
        "SENTINEL_CORTEX_PRIVATE",
        "SENTINEL_CORTEX_SECRET_REASON",
        "local_private",
        "repo_private",
        "mount:enclave",
        "tenant:acme",
        "visible_scopes",
        "viewer_clearance_hash",
        "scope_id",
    ):
        assert forbidden not in raw

    # Exact zero count-oracle check
    assert after["counts"] == baseline["counts"]
    assert after["epistemic_counts"] == baseline["epistemic_counts"]
    assert after["gap_count"] == baseline["gap_count"]
    assert after["attempt_honesty"] == baseline["attempt_honesty"]
    assert after["sparkline"] == baseline["sparkline"]
    assert after["headline_value"] == baseline["headline_value"]


def test_export_private_only_custom_lens_raises_not_found(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="secret-lab",
        node_id="s:1",
        state="solved",
        title="SENTINEL_SECRET_LENS",
        scope_id="local_private",
    )
    with pytest.raises(cns_frontier.LensNotFoundError):
        cns_frontier.export_hub_lens_snapshot(repo, lens_id="secret-lab")


# ---------------------------------------------------------------------------
# 2. All built-in lenses + delivery mode + custom declarative lens
# ---------------------------------------------------------------------------


def test_export_lean_proof_lens_blocks_and_metadata(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    snap = cns_frontier.export_hub_lens_snapshot(
        repo,
        extra_module_hooks={"lean": _FakeLeanHook()},
    )
    assert cns_frontier.validate_hub_lens_snapshot(snap) == []
    assert snap["schema_version"] == "cns.hub.lens.v1"
    assert snap["lens_id"] == "lean-proof"
    assert snap["lens_kind"] == "lean-proof"
    assert snap["frontier_mode"] == "problem_solving"
    assert snap["headline_metric"] == "lemmas_proved"
    assert snap["headline_value"] == "1/2"
    assert snap["truncated"] is False
    assert snap["counts"]["total"] == 2
    assert snap["epistemic_counts"]["kernel"] == 1
    raw = json.dumps(snap)
    assert "SENTINEL_LEAN_PRIVATE" not in raw
    assert "SENTINEL_MOUNT_SECRET" not in raw

    blocks = _block_map(snap)
    assert {"kpi_strip", "frontier_sparkline", "depth_histogram", "solution_tree", "gap_ledger", "key_value_table"} <= set(blocks)
    assert len(blocks["depth_histogram"]["bins"]) >= 2
    assert len(blocks["solution_tree"]["nodes"]) == 2
    assert len(blocks["solution_tree"]["edges"]) == 1


def test_export_experiments_search_lens_trajectory_and_best_metric(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    snap = cns_frontier.export_hub_lens_snapshot(
        repo,
        lens_id="experiments-search",
        extra_module_hooks={"experiments": _FakeExperimentsHook()},
    )
    assert cns_frontier.validate_hub_lens_snapshot(snap) == []
    assert snap["lens_kind"] == "experiments-search"
    assert snap["frontier_mode"] == "problem_solving"
    assert snap["headline_metric"] == "best_metric"
    assert snap["headline_value"] == "1.25"
    assert "SENTINEL_EXP_TENANT" not in json.dumps(snap)

    blocks = _block_map(snap)
    traj = blocks["trajectory_plot"]
    assert traj["baseline"] == 4.8
    assert traj["lower_is_better"] is True
    assert [p["value"] for p in traj["points"]] == [4.8, 6.1, 1.25]
    assert [p["status"] for p in traj["points"]] == ["keep", "discard", "beam_keep"]
    # Best-so-far sparkline monotonically improves (4.8 -> 4.8 -> 1.25)
    assert snap["sparkline"] == [4.8, 4.8, 1.25]


def test_export_reasoning_dialectic_lens_epistemic_feed(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    snap = cns_frontier.export_hub_lens_snapshot(
        repo,
        lens_id="reasoning-dialectic",
        extra_module_hooks={"theory": _FakeTheoryHook()},
    )
    assert cns_frontier.validate_hub_lens_snapshot(snap) == []
    assert snap["lens_kind"] == "reasoning-dialectic"
    assert snap["frontier_mode"] == "problem_solving"
    assert snap["headline_metric"] == "resolved_questions"
    assert "SENTINEL_THEORY_REPO_PRIVATE" not in json.dumps(snap)

    blocks = _block_map(snap)
    feed = blocks["epistemic_feed"]
    assert len(feed["entries"]) == 3
    by_id = {e["id"]: e for e in feed["entries"]}
    assert by_id["theory:Q1"]["cited_by_count"] == 2
    assert by_id["theory:H1"]["stance"] == "supports"
    assert by_id["theory:H2"]["stance"] == "disputes"
    assert by_id["theory:H1"]["epistemic_mark"] == "kernel"


def test_export_delivery_mode_as_frontier_lens(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _write_epic_and_cards(
        repo,
        "EPIC_001_BLD",
        {
            "T-01": ("Done card", {"status": "done", "verify_receipt_sha": "d" * 64}),
            "T-02": ("Open card", {"status": "todo", "depends_on": ["T-01"]}),
            "T-PRIV": ("SENTINEL_PRIVATE_CARD", {"status": "done", "scope_id": "local_private"}),
        },
    )
    snap = cns_frontier.export_hub_lens_snapshot(repo)
    assert cns_frontier.validate_hub_lens_snapshot(snap) == []
    assert snap["lens_id"] == "delivery"
    assert snap["lens_kind"] == "frontier"
    assert snap["frontier_mode"] == "delivery"
    assert snap["headline_metric"] == "cards_done"
    assert snap["headline_value"] == "1/2"
    assert snap["epistemic_counts"]["kernel"] == 1
    assert "SENTINEL_PRIVATE_CARD" not in json.dumps(snap)

    # Alias --lens frontier maps cleanly to delivery
    aliased = cns_frontier.export_hub_lens_snapshot(repo, lens_id="frontier")
    assert aliased["lens_id"] == "delivery"
    assert aliased["lens_kind"] == "frontier"


def test_export_custom_declarative_lens_and_hub_yaml_hints(tmp_path: Path) -> None:
    hub_yaml = (
        "schema_version: 1\n"
        "mode: research\n"
        "lens:\n"
        "  default: circuit-opt\n"
        "  headline_metric: acceptance_rate\n"
        "  headline_label: Gate Pass Rate\n"
    )
    repo = _init_repo(tmp_path, hub_yaml=hub_yaml)
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="circuit-opt",
        node_id="c:1",
        state="solved",
        domain="custom",
        epistemic_mark="roundtrip",
        title="Adder v1",
        scope_id="public",
        outcome="pass",
        meta={"metric_value": 42.0, "href": "https://github.com/swarmcns/swarmcns/pull/1"},
    )
    snap = cns_frontier.export_hub_lens_snapshot(repo)
    assert cns_frontier.validate_hub_lens_snapshot(snap) == []
    assert snap["lens_id"] == "circuit-opt"
    assert snap["lens_kind"] == "custom-declarative"
    assert snap["headline_metric"] == "acceptance_rate"
    assert snap["headline_label"] == "Gate Pass Rate"
    assert snap["headline_value"] == "100.0%"
    blocks = _block_map(snap)
    assert "trajectory_plot" in blocks
    assert "epistemic_feed" in blocks
    assert blocks["solution_tree"]["nodes"][0]["href"] == "https://github.com/swarmcns/swarmcns/pull/1"


# ---------------------------------------------------------------------------
# 3. Text/HTML sanitization, safe URLs, and closed-enum validation
# ---------------------------------------------------------------------------


def test_export_sanitizes_html_scripts_bidi_and_unsafe_urls(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="lean-proof",
        node_id="lean:xss1",
        state="testing",
        domain="lean",
        title='<script>alert("xss")</script><img src=x onerror=alert(1)>Safe\u202eTitle',
        error_signature='<iframe src="https://evil.test"></iframe>bad\u200bstate',
        scope_id="public",
        outcome="fail",
        meta={"href": "javascript:alert(1)", "file": "../../etc/passwd"},
    )
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="lean-proof",
        node_id="lean:xss2",
        state="solved",
        domain="lean",
        title="Cred URL test",
        scope_id="public",
        outcome="pass",
        meta={"href": "https://user:pass@example.com/secret"},
    )
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="lean-proof",
        node_id="lean:safe_rel",
        state="solved",
        domain="lean",
        title="Relative URL ok",
        scope_id="public",
        outcome="pass",
        meta={"href": "/s/demo/proof/1", "file": "Proof/Demo.lean"},
    )
    snap = cns_frontier.export_hub_lens_snapshot(repo, lens_id="lean-proof")
    assert cns_frontier.validate_hub_lens_snapshot(snap) == []

    nodes = {n["node_id"]: n for n in _block_map(snap)["solution_tree"]["nodes"]}
    assert "script" not in nodes["lean:xss1"]["title"].lower()
    assert "onerror" not in nodes["lean:xss1"]["title"].lower()
    assert "\u202e" not in nodes["lean:xss1"]["title"]
    assert "SafeTitle" in nodes["lean:xss1"]["title"]
    assert "iframe" not in nodes["lean:xss1"]["error_signature"].lower()
    assert "href" not in nodes["lean:xss1"]
    assert "file" not in nodes["lean:xss1"]
    assert "href" not in nodes["lean:xss2"]
    assert nodes["lean:safe_rel"]["href"] == "/s/demo/proof/1"
    assert nodes["lean:safe_rel"]["file"] == "Proof/Demo.lean"


def test_validate_hub_lens_snapshot_rejects_bad_enums_urls_markup_and_forbidden_keys(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    snap = cns_frontier.export_hub_lens_snapshot(repo, lens_id="lean-proof")
    assert cns_frontier.validate_hub_lens_snapshot(snap) == []

    bad = json.loads(json.dumps(snap))
    bad["lens_kind"] = "arbitrary_js_plugin"
    bad["blocks"].append({"type": "sandboxed_iframe", "src": "https://evil.test"})
    bad["blocks"][0]["items"][0]["href"] = "javascript:alert(1)"
    bad["headline_label"] = "<script>alert(1)</script>"
    bad["scope_id"] = "local_private"
    errs = cns_frontier.validate_hub_lens_snapshot(bad)
    assert any("lens_kind" in e for e in errs)
    assert any("not in allowed primitives" in e for e in errs)
    assert any("Unsafe href URL" in e for e in errs)
    assert any("HTML/script markup" in e for e in errs)
    assert any("Forbidden key leaked" in e for e in errs)


# ---------------------------------------------------------------------------
# 4. 512 KiB hard budget & graceful non-gap truncation
# ---------------------------------------------------------------------------


def test_export_enforces_512kib_budget_and_preserves_gaps_first(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    # Emit 1 high-priority gap node + 600 verbose public solved leaves
    for i in range(4):
        cns_frontier.emit_frontier_event(
            repo,
            lens_id="lean-proof",
            node_id="lean:Critical.gap",
            state="testing",
            domain="lean",
            title="Critical bottleneck gap",
            depth=5,
            scope_id="public",
            outcome="fail",
            model=f"m{i}",
            error_signature="timeout in simp",
        )
    long_note = "x" * 240
    for idx in range(320):
        cns_frontier.emit_frontier_event(
            repo,
            lens_id="lean-proof",
            node_id=f"lean:Leaf.n{idx:04d}",
            state="solved",
            domain="lean",
            epistemic_mark="kernel",
            title=f"Leaf lemma {idx:04d} " + long_note[:60],
            depth=idx % 4,
            scope_id="public",
            outcome="pass",
            error_signature=long_note,
        )

    # First check default 512 KiB budget
    default_snap = cns_frontier.export_hub_lens_snapshot(repo, lens_id="lean-proof")
    raw_default = json.dumps(default_snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert len(raw_default) <= cns_frontier.HUB_LENS_MAX_BYTES
    assert default_snap["truncated"] is True
    assert default_snap["counts"]["total"] == 321
    assert default_snap["gap_count"] == 1
    assert cns_frontier.validate_hub_lens_snapshot(default_snap) == []

    # Tight budget (12 KiB) forces multi-stage graceful truncation while keeping critical gap
    tight_snap = cns_frontier.export_hub_lens_snapshot(repo, lens_id="lean-proof", max_bytes=12 * 1024)
    raw_tight = json.dumps(tight_snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert len(raw_tight) <= 12 * 1024
    assert tight_snap["truncated"] is True
    assert tight_snap["gap_count"] == 1
    assert tight_snap["counts"]["total"] == 321
    assert cns_frontier.validate_hub_lens_snapshot(tight_snap, max_bytes=12 * 1024) == []
    blocks = _block_map(tight_snap)
    assert blocks["gap_ledger"]["gaps"][0]["node_id"] == "lean:Critical.gap"
    if "solution_tree" in blocks and blocks["solution_tree"]["nodes"]:
        assert blocks["solution_tree"]["nodes"][0]["node_id"] == "lean:Critical.gap"
    # Depth histogram still accounts for all 321 public nodes
    assert sum(b["solved"] + b["stuck"] for b in blocks["depth_histogram"]["bins"]) == 321


def test_export_rejects_out_of_bounds_max_bytes(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    with pytest.raises(cns_frontier.FrontierError):
        cns_frontier.export_hub_lens_snapshot(repo, max_bytes=128)
    with pytest.raises(cns_frontier.FrontierError):
        cns_frontier.export_hub_lens_snapshot(repo, max_bytes=cns_frontier.HUB_LENS_MAX_BYTES + 1)


# ---------------------------------------------------------------------------
# 5. CLI: cns frontier export --format hub-lens
# ---------------------------------------------------------------------------


def test_cli_frontier_export_stdout_and_file_and_symlink_refusal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init_repo(tmp_path)
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="lean-proof",
        node_id="lean:Cli.thm",
        state="solved",
        domain="lean",
        epistemic_mark="kernel",
        title="CLI theorem",
        scope_id="public",
        outcome="pass",
    )

    rc = epic.main(["frontier", "export", "--format", "hub-lens", "--lens", "lean-proof", "--repo", str(repo), "--json"])
    assert rc == 0
    stdout_payload = json.loads(capsys.readouterr().out)
    assert stdout_payload["schema_version"] == "cns.hub.lens.v1"
    assert stdout_payload["lens_kind"] == "lean-proof"
    assert cns_frontier.validate_hub_lens_snapshot(stdout_payload) == []

    out_file = tmp_path / "out" / "hub-lens.json"
    rc = epic.main(
        [
            "frontier",
            "export",
            "--format",
            "hub-lens",
            "--lens",
            "lean-proof",
            "--output",
            str(out_file),
            "--repo",
            str(repo),
            "--json",
        ]
    )
    assert rc == 0
    meta = json.loads(capsys.readouterr().out)
    assert meta["ok"] is True
    assert meta["format"] == "hub-lens"
    assert meta["bytes"] == len(out_file.read_bytes())
    assert meta["bytes"] <= cns_frontier.HUB_LENS_MAX_BYTES
    written = json.loads(out_file.read_text(encoding="utf-8"))
    assert cns_frontier.validate_hub_lens_snapshot(written) == []

    # Refuse symlinked output target
    link_target = tmp_path / "victim.json"
    link_target.write_text("KEEP", encoding="utf-8")
    symlink_path = tmp_path / "link.json"
    symlink_path.symlink_to(link_target)
    rc_sym = epic.main(
        [
            "frontier",
            "export",
            "--format",
            "hub-lens",
            "--lens",
            "lean-proof",
            "--output",
            str(symlink_path),
            "--repo",
            str(repo),
        ]
    )
    assert rc_sym != 0
    assert "symlink" in capsys.readouterr().err.lower()
    assert link_target.read_text(encoding="utf-8") == "KEEP"
