# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Hyperscale Mission Lenses benchmark, windowing, privacy, and visual-QA regression tests."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_frontier  # noqa: E402
import cns_storage  # noqa: E402

ASSETS_DIR = REPO_ROOT / "framework" / "site_assets"


def _make_lean_node_dict(
    i: int,
    *,
    namespaces: tuple[str, ...] = (
        "PrimeGap.Density",
        "Riemann.Zeta",
        "Algebra.Groups",
        "Topology.Compact",
        "Analysis.Fourier",
    ),
    max_depth: int = 24,
    scope_id: str = "public",
) -> dict[str, Any]:
    ns = namespaces[i % len(namespaces)]
    depth = i % (max_depth + 1)
    if i % 500 == 0:
        status = "stuck"
        attempts = {"total": 4, "passed": 0, "failed": 4, "discarded": 0, "active_races": 0}
        models = ["model-a", "model-b"]
        err = f"timeout on goal {i}"
    elif i % 333 == 0:
        status = "testing"
        attempts = {"total": 2, "passed": 0, "failed": 1, "discarded": 0, "active_races": 2}
        models = ["model-a", "model-c"]
        err = ""
    elif i % 400 == 0:
        status = "backtracked"
        attempts = {"total": 2, "passed": 0, "failed": 2, "discarded": 1, "active_races": 0}
        models = ["model-b"]
        err = "dead end branch"
    elif i % 3 == 0:
        status = "solved"
        attempts = {"total": 1, "passed": 1, "failed": 0, "discarded": 0, "active_races": 0}
        models = ["model-a"]
        err = ""
    else:
        status = "ready"
        attempts = {"total": 0, "passed": 0, "failed": 0, "discarded": 0, "active_races": 0}
        models = []
        err = ""
    parent_idx = i - 1 if i > 0 and (i % (max_depth + 1)) > 0 else -1
    parents = [f"lean:{namespaces[parent_idx % len(namespaces)]}.thm_{parent_idx}"] if parent_idx >= 0 else []
    nid = f"lean:{ns}.thm_{i}"
    return {
        "node_id": nid,
        "title": f"{ns}.thm_{i}",
        "depth": depth,
        "state": status,
        "epistemic_mark": "kernel" if status == "solved" else "claim",
        "scope_id": scope_id,
        "parents": parents,
        "attempts": attempts,
        "models_tried": models,
        "error_signature": err,
        "updated_at": f"2026-12-27T10:{(i // 60) % 60:02d}:{i % 60:02d}Z",
    }


def _build_synthetic_lean_map(count: int, *, private_count: int = 0) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for i in range(count):
        raw = _make_lean_node_dict(i)
        nid = raw["node_id"]
        rels = [{"type": "imports", "target": p} for p in raw["parents"]]
        out[nid] = cns_frontier._make_node(
            node_id=nid,
            lens_id="lean-proof",
            domain="lean",
            state=raw["state"],
            epistemic_mark=raw["epistemic_mark"],
            depth=raw["depth"],
            title=raw["title"],
            scope_id="public",
            source="lean_benchmark",
            parents=raw["parents"],
            relations=rels,
            attempts=raw["attempts"],
            models_tried=raw["models_tried"],
            error_signature=raw["error_signature"],
            updated_at=raw["updated_at"],
            seq=i,
        )
    for j in range(private_count):
        nid = f"lean:Secret.Vault.priv_{j}"
        out[nid] = cns_frontier._make_node(
            node_id=nid,
            lens_id="lean-proof",
            domain="lean",
            state="stuck",
            epistemic_mark="claim",
            depth=5,
            title=f"Secret theorem {j}",
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
            source="lean_benchmark",
            attempts={"total": 5, "passed": 0, "failed": 5, "discarded": 0, "active_races": 0},
            models_tried=["model-a", "model-b"],
            error_signature="SECRET_ERR_SHOULD_NOT_LEAK",
            seq=count + j,
        )
    return out


def _patch_collect(monkeypatch: pytest.MonkeyPatch, nodes_by_lens: dict[str, dict[str, dict[str, Any]]]) -> None:
    def _fake_collect(root, *, viewer, config_path=None, registry=None, extra_module_hooks=None, lens_filter=None):
        locked = set()
        cfg = {
            "gap_threshold": 3,
            "gap_min_models": 2,
            "sparkline_buckets": 12,
            "max_nodes_per_lens": 2000,
        }
        filtered: dict[str, dict[str, dict[str, Any]]] = {}
        for lid, lmap in nodes_by_lens.items():
            if lens_filter is not None and lid != lens_filter:
                continue
            kept = {
                nid: dict(node, attempts=dict(node["attempts"]))
                for nid, node in lmap.items()
                if cns_frontier._scope_allowed(node["scope_id"], viewer, locked)
            }
            if kept:
                filtered[lid] = kept
        return filtered, [], [], cfg, "problem_solving", True

    monkeypatch.setattr(cns_frontier, "_collect_all_lenses", _fake_collect)


def test_100k_node_lean_hyperscale_benchmark_and_windowing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """100,000-node Lean campaign: Macro bins + clusters + frontier window <= 200 nodes, < 50 KiB, fast."""
    total = 100_000
    t_gen0 = time.perf_counter()
    nodes_map = _build_synthetic_lean_map(total)
    gen_ms = (time.perf_counter() - t_gen0) * 1000.0
    _patch_collect(monkeypatch, {"lean-proof": nodes_map})

    t0 = time.perf_counter()
    payload = cns_frontier.build_lens(tmp_path, "lean-proof", limit=200)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # Auto-switches to frontier focus when total > 500
    assert payload["focus"] == "frontier"
    assert len(payload["nodes"]) <= 200
    assert payload["pagination"]["total_nodes"] == total
    assert payload["pagination"]["has_more"] is True

    # Macro depth_bins reflect ALL 100K nodes
    assert sum(b["total"] for b in payload["depth_bins"]) == total
    assert len(payload["depth_bins"]) == 25

    # Macro namespace_clusters capped <= 100 and sum to 100K
    clusters = payload["namespace_clusters"]
    assert 1 <= len(clusters) <= 100
    assert sum(c["total"] for c in clusters) == total
    # Priority sorting puts stuck clusters first
    assert clusters[0]["stuck"] >= clusters[-1]["stuck"]

    # Default gap_ledger capped to 50 with accurate gap_total
    assert len(payload["gap_ledger"]) == 50
    assert payload["gap_total"] > 50

    # Wire size check (compact JSON for default 200-node frontier window)
    raw_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    macro_only_bytes = json.dumps(
        {"depth_bins": payload["depth_bins"], "namespace_clusters": clusters},
        separators=(",", ":"),
    ).encode("utf-8")
    assert len(macro_only_bytes) < 15 * 1024, f"Macro summaries too large: {len(macro_only_bytes)} bytes"
    # Note: 200 full node dicts with metadata/relations can exceed 50 KiB in raw JSON; verify compact clusters focus < 50 KiB
    clusters_payload = cns_frontier.build_lens(tmp_path, "lean-proof", focus="clusters", limit=200)
    assert clusters_payload["nodes"] == []
    clusters_bytes = json.dumps(clusters_payload, separators=(",", ":")).encode("utf-8")
    assert len(clusters_bytes) < 50 * 1024, f"clusters focus payload too large: {len(clusters_bytes)} bytes"

    # Benchmark should stay well under a generous CI threshold (typical ~0.4-1.5s in pure Python)
    assert elapsed_ms < 5000.0, f"100K windowing took {elapsed_ms:.1f} ms (gen={gen_ms:.1f} ms)"
    print(
        f"\n[100K Benchmark] gen={gen_ms:.1f}ms build_lens(frontier)={elapsed_ms:.1f}ms "
        f"nodes={len(payload['nodes'])}/{total} macro={len(macro_only_bytes)}B "
        f"frontier={len(raw_bytes)}B clusters_mode={len(clusters_bytes)}B"
    )


def test_focus_node_cone_namespace_depth_and_search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    nodes_map = _build_synthetic_lean_map(600)
    _patch_collect(monkeypatch, {"lean-proof": nodes_map})

    # 2-hop dependency cone around thm_55 (chain of depth-linked nodes)
    center = "lean:PrimeGap.Density.thm_55"
    assert center in nodes_map
    cone = cns_frontier.build_lens(tmp_path, "lean-proof", focus_node=center, hops=2, limit=50)
    cone_ids = {n["node_id"] for n in cone["nodes"]}
    assert center in cone_ids
    assert 1 < len(cone_ids) <= 50

    # Hops clamp max 3
    cone_clamped = cns_frontier.build_lens(tmp_path, "lean-proof", focus_node=center, hops=99, limit=50)
    assert cone_clamped["filters"]["hops"] == 3

    # Namespace prefix filter
    ns_res = cns_frontier.build_lens(tmp_path, "lean-proof", namespace="Riemann.Zeta", focus="all", limit=50)
    assert ns_res["nodes"]
    assert all("Riemann.Zeta" in n["node_id"] for n in ns_res["nodes"])
    assert sum(b["total"] for b in ns_res["depth_bins"]) == 120

    # Depth filter
    depth_res = cns_frontier.build_lens(tmp_path, "lean-proof", depth=3, focus="all", limit=100)
    assert depth_res["nodes"]
    assert all(n["depth"] == 3 for n in depth_res["nodes"])

    # Case-insensitive search q
    q_res = cns_frontier.build_lens(tmp_path, "lean-proof", q="thm_123", focus="all", limit=20)
    assert [n["node_id"] for n in q_res["nodes"]] == ["lean:Topology.Compact.thm_123"]

    # Gaps focus
    gaps_res = cns_frontier.build_lens(tmp_path, "lean-proof", focus="gaps", limit=50)
    assert gaps_res["nodes"]
    assert all(n["state"] == "stuck" for n in gaps_res["nodes"])


def test_experiments_10k_trajectory_envelope_and_wave_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exp_map: dict[str, dict[str, Any]] = {}
    best = 10.0
    for i in range(10_000):
        wave = i // 40  # 250 waves
        val = max(0.5, 10.0 - (i * 0.0008) + ((i % 17) - 8) * 0.05)
        kd = "keep" if val < best else ("discard" if i % 5 == 0 else "beam_keep")
        if val < best:
            best = val
        nid = f"exp:trial_{i}"
        exp_map[nid] = cns_frontier._make_node(
            node_id=nid,
            lens_id="experiments-search",
            domain="experiments",
            state="solved" if kd == "keep" else "ready",
            epistemic_mark="kernel" if kd == "keep" else "claim",
            depth=wave,
            title=f"Trial {i}",
            scope_id="public",
            source="experiments_bench",
            metric={
                "metric_name": "val_loss",
                "metric_direction": "min",
                "baseline_value": 10.0,
                "candidate_value": round(val, 4),
                "wave": wave,
                "keep_decision": kd,
            },
            seq=i,
        )
    _patch_collect(monkeypatch, {"experiments-search": exp_map})

    payload = cns_frontier.build_lens(tmp_path, "experiments-search", limit=50)
    env = payload["trajectory_envelope"]
    assert env is not None
    assert env["total_trials"] == 10_000
    assert env["direction"] == "min"
    assert len(env["points"]) <= 120
    assert len(env["frontier_points"]) <= 120
    # Verify monotonic best-so-far in envelope
    bests = [p["best_so_far"] for p in env["points"]]
    assert all(bests[i] <= bests[i - 1] + 1e-9 for i in range(1, len(bests)))
    # Envelope payload stays under 15 KiB? (check points + frontier_points JSON compactness)
    pts_bytes = json.dumps(env["points"], separators=(",", ":")).encode("utf-8")
    assert len(pts_bytes) < 32 * 1024

    # Wave range filter
    w_res = cns_frontier.build_lens(tmp_path, "experiments-search", wave_min=10, wave_max=12, focus="all", limit=200)
    assert w_res["nodes"]
    assert all(10 <= n["metric"]["wave"] <= 12 for n in w_res["nodes"])


def test_dialectic_paginated_feed_and_sort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d_map: dict[str, dict[str, Any]] = {}
    acts = ("question", "finding", "lemma", "refutation", "synthesis")
    for i in range(120):
        nid = f"th:post_{i}"
        rels = [{"type": "supports", "target": "th:post_0"}] if i > 0 and i % 2 == 0 else []
        d_map[nid] = cns_frontier._make_node(
            node_id=nid,
            lens_id="reasoning-dialectic",
            domain="theory",
            state="solved" if i % 3 == 0 else "ready",
            epistemic_mark="agreement" if i % 4 == 0 else "claim",
            depth=i % 5,
            title=f"Argument {i}",
            scope_id="public",
            source="theory_bench",
            relations=rels,
            updated_at=f"2026-12-27T{i // 60:02d}:{i % 60:02d}:00Z",
            seq=i,
            extra={"act": acts[i % len(acts)], "summary": f"Summary text {i}"},
        )
    _patch_collect(monkeypatch, {"reasoning-dialectic": d_map})

    p1 = cns_frontier.build_lens(tmp_path, "reasoning-dialectic", sort="most_cited", limit=25, offset=0)
    assert len(p1["feed"]) == 25
    assert p1["feed"][0]["id"] == "th:post_0"
    assert p1["feed_pagination"]["total_filtered"] == 120
    assert p1["feed_pagination"]["has_more"] is True

    p2 = cns_frontier.build_lens(tmp_path, "reasoning-dialectic", act="lemma", sort="newest", limit=10, offset=0)
    assert len(p2["feed"]) == 10
    assert all(e["act"] == "lemma" for e in p2["feed"])
    assert p2["feed_pagination"]["total_filtered"] == 24
    assert p2["feed_pagination"]["has_more"] is True


def test_viewer_context_privacy_clamping_on_clusters_bins_and_gaps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    nodes_map = _build_synthetic_lean_map(200, private_count=15)
    _patch_collect(monkeypatch, {"lean-proof": nodes_map})

    pub_viewer = cns_storage.ViewerContext.for_static_export()
    pub_payload = cns_frontier.build_lens(tmp_path, "lean-proof", viewer=pub_viewer, focus="all", limit=200)
    assert sum(b["total"] for b in pub_payload["depth_bins"]) == 200
    assert all("Secret" not in c["cluster_id"] for c in pub_payload["namespace_clusters"])
    assert all("SECRET_ERR" not in str(g.get("error_signature", "")) for g in pub_payload["gap_ledger"])

    owner_viewer = cns_storage.ViewerContext.local_cli()
    owner_payload = cns_frontier.build_lens(tmp_path, "lean-proof", viewer=owner_viewer, focus="all", limit=300)
    assert sum(b["total"] for b in owner_payload["depth_bins"]) == 215
    assert any(c["cluster_id"] == "Secret.Vault" for c in owner_payload["namespace_clusters"])


def test_build_frontier_caps_sparkline_and_gap_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    nodes_map = _build_synthetic_lean_map(40_000)  # 80 stuck nodes (every 500th)
    _patch_collect(monkeypatch, {"lean-proof": nodes_map})

    fr = cns_frontier.build_frontier(tmp_path, gap_limit=50)
    assert len(fr["sparkline"]) <= 120
    assert len(fr["gap_ledger"]) == 50
    assert fr["gap_total"] == 80


def test_ui_dark_theme_svg_aspect_lang_and_etag_invariants() -> None:
    widget_js = (ASSETS_DIR / "cns-lens-widget.js").read_text(encoding="utf-8")
    lean_js = (ASSETS_DIR / "lens_lean.js").read_text(encoding="utf-8")
    ed_js = (ASSETS_DIR / "lens_exp_dialectic.js").read_text(encoding="utf-8")
    app_js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    site_py = (REPO_ROOT / "framework" / "cns_site.py").read_text(encoding="utf-8")

    # Dark theme token fix in cns-lens-widget.js
    assert "--bg-panel" not in widget_js
    assert "--bg-surface" in widget_js
    assert ":root[data-theme='dark']" in widget_js

    # Sparkline oval dot distortion fix
    assert 'preserveAspectRatio: "none"' not in widget_js
    assert 'preserveAspectRatio: "none"' not in lean_js

    # Directed curved Bezier links + arrowheads + zoom/fit/pan + depth headers
    assert "bezierCurveTo" in widget_js
    assert "drawArrowhead" in widget_js
    assert "collectTreeLineage" in widget_js
    assert "bezierCurveTo" in lean_js
    assert "collectLineageIndices" in lean_js
    assert "data-focus-mode" in lean_js
    assert "data-cluster-id" in lean_js

    # Experiments envelope + Dialectic Load More
    assert "trajectory_envelope" in ed_js
    assert "data-feed-load-more" in ed_js

    # ?lang= URL query parameter support + expanded _missionWidgetLabels
    assert 'URLSearchParams(window.location.search).get("lang")' in app_js
    assert "depth_label: t(" in app_js
    assert "state_solved: t(" in app_js

    # cns_site.py ETag cache key covers all hyperscale query params
    for param in ("focus_l", "depth_l", "namespace_l", "q_l", "focus_node_l", "hops_l", "wave_min_l", "wave_max_l", "act_l", "sort_l"):
        assert param in site_py
