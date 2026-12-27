"""Tests for EPIC_067_LNS/S2-03: Built-In Mission Lenses (Experiments Trajectory & Dialectical Reasoning).

Covers:
  - node --check syntax validation
  - Zero DOM HTML sinks, zero inline event handlers, zero external CDN URLs, zero legacy EOS tokens
  - Complete i18n key hygiene (mission.exp.* / mission.dialectic.*) and t(key, vars) delegation
  - window.CnsMissionLenses registration & match() behavior
  - Node mock-DOM rendering for Experiments Trajectory (min & max directions, Par/control-arm overlay,
    branching mutation tree filtering, hover/click Inspector, failure note, card/run click-through)
  - Node mock-DOM rendering for Dialectical Reasoning (Open Questions -> Hypotheses -> supports vs
    refutes/contradicts -> supersedes -> Chosen DEC-* graph, relation filters, synthesized & explicit
    Epistemic Feed across all 8 reasoning acts, newest/most_cited sorting, Cites backlinks, typed
    reply stances, 4-tier epistemic badges, card & decision click-through)
  - Empty-state, cyclic-graph, NaN-metric, XSS URL, RTL, and async error/retry safety
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
LENS_JS = ROOT / "framework" / "site_assets" / "lens_exp_dialectic.js"


def _require_node() -> str:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node runtime unavailable in test environment")
    return node_bin


def _run_node(script: str) -> dict[str, Any]:
    node_bin = _require_node()
    proc = subprocess.run(
        [node_bin, "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"Node test script failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    out = proc.stdout.strip()
    return json.loads(out) if out else {}


_MOCK_DOM_PREAMBLE = r"""
class MockTextNode {
  constructor(text) {
    this.nodeType = 3;
    this._text = String(text == null ? "" : text);
    this.parentNode = null;
  }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v == null ? "" : v); }
}

class MockClassList {
  constructor(el) { this._el = el; this._set = new Set(); }
  _syncFromAttr() {
    this._set = new Set(String(this._el._attrs.class || "").split(/\s+/).filter(Boolean));
  }
  _syncToAttr() {
    this._el._attrs.class = Array.from(this._set).join(" ");
  }
  add(...names) { names.forEach((n) => n && this._set.add(n)); this._syncToAttr(); }
  remove(...names) { names.forEach((n) => this._set.delete(n)); this._syncToAttr(); }
  contains(n) { return this._set.has(n); }
  toggle(n, force) {
    const next = force === undefined ? !this._set.has(n) : Boolean(force);
    if (next) this._set.add(n); else this._set.delete(n);
    this._syncToAttr();
    return next;
  }
}

class MockElement {
  constructor(tagName, ownerDocument, ns) {
    this.nodeType = 1;
    this.tagName = String(tagName || "div").toLowerCase();
    this.ownerDocument = ownerDocument;
    this.namespaceURI = ns || "http://www.w3.org/1999/xhtml";
    this._attrs = {};
    this.style = {};
    this.childNodes = [];
    this.parentNode = null;
    this._listeners = {};
    this.classList = new MockClassList(this);
    this._text = "";
    this.type = "";
  }
  get className() { return this._attrs.class || ""; }
  set className(v) {
    this._attrs.class = String(v == null ? "" : v);
    this.classList._syncFromAttr();
  }
  get firstChild() { return this.childNodes.length ? this.childNodes[0] : null; }
  get textContent() {
    if (!this.childNodes.length) return this._text;
    return this.childNodes.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    this.childNodes = [];
    this._text = String(v == null ? "" : v);
  }
  setAttribute(k, v) {
    this._attrs[String(k)] = String(v);
    if (k === "class") this.classList._syncFromAttr();
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null;
  }
  appendChild(child) {
    if (!child) return child;
    if (this._text) {
      const tn = new MockTextNode(this._text);
      tn.parentNode = this;
      this.childNodes.push(tn);
      this._text = "";
    }
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.childNodes.indexOf(child);
    if (idx !== -1) {
      this.childNodes.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }
  addEventListener(type, fn) {
    if (!this._listeners[type]) this._listeners[type] = [];
    this._listeners[type].push(fn);
  }
  dispatchEvent(type, extra) {
    const list = this._listeners[type] || [];
    const ev = Object.assign({ type, target: this, preventDefault() {} }, extra || {});
    for (const fn of list) fn(ev);
  }
  click() { this.dispatchEvent("click"); }
  querySelectorAll(pred) {
    const out = [];
    const walk = (node) => {
      for (const ch of node.childNodes) {
        if (ch.nodeType === 1) {
          if (pred(ch)) out.push(ch);
          walk(ch);
        }
      }
    };
    walk(this);
    return out;
  }
  querySelector(pred) {
    const hits = this.querySelectorAll(pred);
    return hits.length ? hits[0] : null;
  }
}

function makeDoc(dir = "ltr") {
  const doc = {
    documentElement: { dir },
    head: null,
    createElement(tag) { return new MockElement(tag, doc, "http://www.w3.org/1999/xhtml"); },
    createElementNS(ns, tag) { return new MockElement(tag, doc, ns); },
    createTextNode(txt) { return new MockTextNode(txt); },
    querySelector(sel) {
      if (sel === "style[data-cns-exp-dialectic-styles]") {
        return doc.head.querySelector((n) => n.tagName === "style" && n.getAttribute("data-cns-exp-dialectic-styles") !== null);
      }
      return null;
    }
  };
  doc.head = new MockElement("head", doc);
  return doc;
}

function hasClass(el, cls) {
  return String(el.getAttribute("class") || "").split(/\s+/).includes(cls);
}
"""


def test_lens_exp_dialectic_static_security_and_syntax() -> None:
    assert LENS_JS.is_file(), f"Missing {LENS_JS}"
    node_bin = _require_node()
    check = subprocess.run([node_bin, "--check", str(LENS_JS)], capture_output=True, text=True)
    assert check.returncode == 0, f"node --check failed:\n{check.stderr}"

    src = LENS_JS.read_text(encoding="utf-8")

    # Zero DOM HTML injection sinks anywhere in the file (including comments).
    assert not re.search(
        r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write(?:ln)?|eval\s*\(|new\s+Function\b)",
        src,
    ), "Forbidden DOM/code injection sink detected"
    assert not re.search(r"</script\b", src, re.IGNORECASE), "Forbidden closing script tag token"

    # Zero inline event handler strings (on*=).
    assert not re.search(
        r"\bon(?:click|load|error|mouseover|mouseenter|mouseleave|focus|blur|change|input|keydown|keyup)\s*=",
        src,
        re.IGNORECASE,
    ), "Inline event handler attribute detected"

    # Zero external CDN or non-SVG network URLs.
    urls = re.findall(r"https?://[^\s'\"`)]+", src)
    assert all(u == "http://www.w3.org/2000/svg" for u in urls), f"Unexpected external URLs: {urls}"

    # Zero legacy EOS brand tokens.
    assert not re.search(r"\b(?:EOS|epicos\.dev|eos_[a-z0-9_]+|_eos/)\b", src), "Legacy EOS token found"

    # Every static localize() literal key must exist in FALLBACK_I18N and use mission.exp.* or mission.dialectic.*.
    literal_keys = re.findall(r'localize\(\s*tFn\s*,\s*"([^"]+)"\s*[,)]', src)
    assert literal_keys, "No localize() calls found"
    info = _run_node(
        f"const mod = require({json.dumps(str(LENS_JS))});"
        "console.log(JSON.stringify({ keys: mod.I18N_KEYS, acts: mod.REASONING_ACTS }));"
    )
    keys = set(info["keys"])
    assert len(info["acts"]) == 8
    assert set(info["acts"]) == {
        "question",
        "finding",
        "lemma",
        "refutation",
        "synthesis",
        "stuck",
        "plan",
        "answer",
    }
    for k in keys:
        assert k.startswith(("mission.exp.", "mission.dialectic.")), f"Unexpected key namespace: {k}"
    missing = [k for k in literal_keys if k not in keys]
    assert not missing, f"localize() references missing FALLBACK_I18N keys: {missing}"
    # Verify all dynamic prefix expansions exist in FALLBACK_I18N too.
    for prefix, values in (
        ("mission.exp.outcome_", ("keep", "beam_keep", "discard", "backtracked", "testing", "ready", "stuck", "blocked", "solved")),
        ("mission.exp.arm_", ("board", "no_board", "random")),
        ("mission.dialectic.rel_", ("supports", "derives_from", "refutes", "contradicts", "supersedes", "governs")),
        ("mission.dialectic.lane_", ("questions", "hypotheses", "evidence", "superseded", "decisions")),
        ("mission.dialectic.act_", ("question", "finding", "lemma", "refutation", "synthesis", "stuck", "plan", "answer")),
        ("mission.dialectic.stance_", ("supports", "disputes")),
        ("mission.dialectic.stamp_", ("kernel", "roundtrip", "agreement", "claim")),
    ):
        for val in values:
            assert f"{prefix}{val}" in keys, f"Missing dynamic i18n key: {prefix}{val}"


def test_registration_hook_on_window_mission_lenses() -> None:
    res = _run_node(
        f"""
        const registered = [];
        globalThis.window = {{
          CnsMissionLenses: {{
            register(spec) {{ registered.push(spec); return true; }}
          }}
        }};
        delete require.cache[require.resolve({json.dumps(str(LENS_JS))})];
        require({json.dumps(str(LENS_JS))});
        const exp = registered.find((s) => s.id === "experiments-search");
        const dia = registered.find((s) => s.id === "reasoning-dialectic");
        console.log(JSON.stringify({{
          count: registered.length,
          expLabelKey: exp && exp.labelKey,
          diaLabelKey: dia && dia.labelKey,
          expOrder: exp && exp.order,
          diaOrder: dia && dia.order,
          expMatchesList: exp ? exp.match({{ lenses: [{{ lens_id: "experiments-search" }}] }}) : false,
          expMissesLean: exp ? exp.match({{ lenses: [{{ lens_id: "lean-proof" }}] }}) : true,
          diaMatchesFilter: dia ? dia.match({{ lens_filter: "reasoning-dialectic" }}) : false,
          expHasRender: typeof (exp && exp.render) === "function",
          diaHasRender: typeof (dia && dia.render) === "function"
        }}));
        """
    )
    assert res["count"] == 2
    assert res["expLabelKey"] == "mission.exp.tab_label"
    assert res["diaLabelKey"] == "mission.dialectic.tab_label"
    assert res["expOrder"] < res["diaOrder"]
    assert res["expMatchesList"] is True
    assert res["expMissesLean"] is False
    assert res["diaMatchesFilter"] is True
    assert res["expHasRender"] is True
    assert res["diaHasRender"] is True


def test_experiments_lens_trajectory_tree_inspector_and_overlays() -> None:
    fixture = {
        "lens_id": "experiments-search",
        "attempt_honesty": {
            "total_attempts": 11,
            "passed_attempts": 4,
            "failed_attempts": 7,
            "discarded_attempts": 5,
            "active_races": 1,
        },
        "par_series": [10.0, 9.2, 8.7, 8.4],
        "nodes": [
            {
                "node_id": "exp:EPIC_010/E01",
                "lens_id": "experiments-search",
                "domain": "experiments",
                "state": "solved",
                "epistemic_mark": "kernel",
                "depth": 0,
                "title": "Baseline attention kernel",
                "parents": [],
                "epic": "EPIC_010",
                "card_id": "E01",
                "control_arm": "board",
                "models_tried": ["gemini-helium"],
                "attempts": {"total": 2, "passed": 2, "failed": 0, "discarded": 0, "active_races": 0},
                "updated_at": "2026-12-20T10:00:00Z",
                "metric": {
                    "metric_name": "latency_ms",
                    "metric_direction": "min",
                    "baseline_value": 10.0,
                    "candidate_value": 9.5,
                    "delta": -0.5,
                    "keep_decision": "keep",
                    "wave": 0,
                    "platform": "m3-max",
                },
                "href": "https://example.org/runs/e01",
            },
            {
                "node_id": "exp:EPIC_010/E02",
                "lens_id": "experiments-search",
                "domain": "experiments",
                "state": "solved",
                "epistemic_mark": "roundtrip",
                "depth": 1,
                "title": "Tiled softmax beam candidate",
                "parents": ["exp:EPIC_010/E01"],
                "epic": "EPIC_010",
                "card_id": "E02",
                "control_arm": "no_board",
                "models_tried": ["gemini-neon"],
                "attempts": {"total": 3, "passed": 1, "failed": 2, "discarded": 1, "active_races": 0},
                "updated_at": "2026-12-21T10:00:00Z",
                "metric": {
                    "metric_name": "latency_ms",
                    "metric_direction": "min",
                    "baseline_value": 9.5,
                    "candidate_value": 8.2,
                    "delta": -1.3,
                    "keep_decision": "beam_keep",
                    "wave": 1,
                    "platform": "h100",
                },
                "href": "javascript:alert(1)",
            },
            {
                "node_id": "exp:EPIC_010/E03",
                "lens_id": "experiments-search",
                "domain": "experiments",
                "state": "backtracked",
                "epistemic_mark": "claim",
                "depth": 1,
                "title": "Aggressive FP8 warp split",
                "parents": ["exp:EPIC_010/E01"],
                "epic": "EPIC_010",
                "card_id": "E03",
                "control_arm": "board",
                "models_tried": ["gemini-helium"],
                "attempts": {"total": 4, "passed": 0, "failed": 4, "discarded": 3, "active_races": 0},
                "error_signature": "CUDA shared memory overflow on 128-head batch",
                "negative_memory": ["Do not exceed 48KB shared mem per CTA"],
                "updated_at": "2026-12-22T10:00:00Z",
                "metric": {
                    "metric_name": "latency_ms",
                    "metric_direction": "min",
                    "baseline_value": 9.5,
                    "candidate_value": 12.4,
                    "delta": 2.9,
                    "keep_decision": "backtracked",
                    "wave": 1,
                    "platform": "a100",
                },
            },
            {
                "node_id": "exp:EPIC_010/E04",
                "lens_id": "experiments-search",
                "domain": "experiments",
                "state": "backtracked",
                "epistemic_mark": "claim",
                "depth": 2,
                "title": "Naive unroll discard",
                "parents": ["exp:EPIC_010/E02"],
                "epic": "EPIC_010",
                "card_id": "E04",
                "control_arm": "random",
                "attempts": {"total": 2, "passed": 0, "failed": 2, "discarded": 1, "active_races": 0},
                "updated_at": "2026-12-23T10:00:00Z",
                "metric": {
                    "metric_name": "latency_ms",
                    "metric_direction": "min",
                    "baseline_value": 8.2,
                    "candidate_value": 9.8,
                    "delta": 1.6,
                    "keep_decision": "discard",
                    "wave": 2,
                    "platform": "m3-max",
                },
            },
        ],
        "edges": [
            {"from": "exp:EPIC_010/E01", "to": "exp:EPIC_010/E02", "rel": "depends_on"},
            {"from": "exp:EPIC_010/E01", "to": "exp:EPIC_010/E03", "rel": "depends_on"},
            {"from": "exp:EPIC_010/E02", "to": "exp:EPIC_010/E04", "rel": "depends_on"},
        ],
    }

    res = _run_node(
        f"""
        {_MOCK_DOM_PREAMBLE}
        const mod = require({json.dumps(str(LENS_JS))});
        const doc = makeDoc("ltr");
        const container = doc.createElement("div");
        const opened = [];
        mod.renderExperimentsLens(container, {{
          lensData: {json.dumps(fixture)},
          dir: "ltr",
          onOpenCard(ref) {{ opened.push(ref); }}
        }});
        const kpiVals = container.querySelectorAll((n) => hasClass(n, "cns-ed-kpi-val")).map((n) => n.textContent);
        const frontierLines = container.querySelectorAll((n) => n.tagName === "polyline" && n.getAttribute("data-series") === "frontier").length;
        const parBefore = container.querySelectorAll((n) => n.tagName === "polyline" && n.getAttribute("data-series") === "par-bot").length;
        const keptMarkers = container.querySelectorAll((n) => n.getAttribute("data-marker") === "kept-baseline").length;
        const branchPaths = container.querySelectorAll((n) => n.tagName === "path" && n.getAttribute("data-branch-outcome")).length;

        // Toggle Par/control-arm overlay off
        const overlayBtn = container.querySelector((n) => hasClass(n, "cns-ed-chip") && n.textContent.includes("control arms"));
        overlayBtn.click();
        const parAfter = container.querySelectorAll((n) => n.tagName === "polyline" && n.getAttribute("data-series") === "par-bot").length;

        // Verify javascript: link is stripped on E02
        const e02Btn = container.querySelector((n) => hasClass(n, "cns-ed-node-card") && n.getAttribute("data-node-id") === "exp:EPIC_010/E02");
        e02Btn.click();
        const e02Links = container.querySelectorAll((n) => n.tagName === "a").map((a) => a.getAttribute("href"));

        // Click backtracked E03 and inspect failure notes, platform, honesty, and card click-through
        const e03Btn = container.querySelector((n) => hasClass(n, "cns-ed-node-card") && n.getAttribute("data-node-id") === "exp:EPIC_010/E03");
        e03Btn.click();
        const inspector = container.querySelector((n) => n.tagName === "aside" && hasClass(n, "cns-ed-inspector"));
        const inspText = inspector.textContent;
        const openBtn = inspector.querySelector((n) => n.getAttribute("data-open-item") !== null);
        openBtn.click();

        // Filter branch tree to backtracked only
        const btFilter = container.querySelector((n) => n.getAttribute("data-outcome-filter") === "backtracked");
        btFilter.click();
        const visibleAfterFilter = container.querySelectorAll((n) => hasClass(n, "cns-ed-node-card")).map((n) => n.getAttribute("data-node-id"));

        // Verify safe https link on E01
        const allFilter = container.querySelector((n) => n.getAttribute("data-outcome-filter") === "all");
        allFilter.click();
        const e01Btn = container.querySelector((n) => hasClass(n, "cns-ed-node-card") && n.getAttribute("data-node-id") === "exp:EPIC_010/E01");
        e01Btn.dispatchEvent("mouseenter");
        const e01Links = container.querySelectorAll((n) => n.tagName === "a").map((a) => a.getAttribute("href"));

        console.log(JSON.stringify({{
          kpiVals,
          frontierLines,
          parBefore,
          parAfter,
          keptMarkers,
          branchPaths,
          e02Links,
          e01Links,
          inspText,
          opened,
          visibleAfterFilter
        }}));
        """
    )
    assert res["kpiVals"][0] == "8.2"  # best min metric
    assert res["kpiVals"][1] == "2"    # kept + beam_keep
    assert res["kpiVals"][2] == "2"    # discard + backtracked
    assert res["kpiVals"][3] == "4 / 11"  # attempt honesty
    assert res["frontierLines"] == 1
    assert res["parBefore"] == 1
    assert res["parAfter"] == 0
    assert res["keptMarkers"] == 2
    assert res["branchPaths"] == 3
    assert res["e02Links"] == []
    assert res["e01Links"] == ["https://example.org/runs/e01"]
    assert "a100" in res["inspText"]
    assert "+2.9" in res["inspText"]
    assert "CUDA shared memory overflow" in res["inspText"]
    assert "Do not exceed 48KB shared mem per CTA" in res["inspText"]
    assert "0 passed / 4 total" in res["inspText"]
    assert res["opened"] == ["EPIC_010/E03"]
    assert res["visibleAfterFilter"] == ["exp:EPIC_010/E03"]


def test_experiments_lens_max_direction() -> None:
    fixture = {
        "lens_id": "experiments-search",
        "nodes": [
            {
                "node_id": "exp:E1",
                "title": "Start",
                "depth": 0,
                "state": "solved",
                "metric": {"metric_name": "acc", "metric_direction": "max", "candidate_value": 0.71, "keep_decision": "keep", "wave": 0},
            },
            {
                "node_id": "exp:E2",
                "title": "Better",
                "depth": 1,
                "state": "solved",
                "metric": {"metric_name": "acc", "metric_direction": "max", "candidate_value": 0.89, "keep_decision": "keep", "wave": 1},
            },
            {
                "node_id": "exp:E3",
                "title": "Worse",
                "depth": 2,
                "state": "backtracked",
                "metric": {"metric_name": "acc", "metric_direction": "max", "candidate_value": 0.65, "keep_decision": "discard", "wave": 2},
            },
        ],
    }
    res = _run_node(
        f"""
        {_MOCK_DOM_PREAMBLE}
        const mod = require({json.dumps(str(LENS_JS))});
        const doc = makeDoc("ltr");
        const container = doc.createElement("div");
        mod.renderExperimentsLens(container, {{ lensData: {json.dumps(fixture)} }});
        const kpis = container.querySelectorAll((n) => hasClass(n, "cns-ed-kpi-val")).map((n) => n.textContent);
        const sub = container.querySelector((n) => hasClass(n, "cns-ed-kpi-sub")).textContent;
        console.log(JSON.stringify({{ kpis, sub }}));
        """
    )
    assert res["kpis"][0] == "0.89"
    assert "higher is better" in res["sub"]


def test_dialectical_lens_argument_graph_and_epistemic_feed() -> None:
    fixture = {
        "lens_id": "reasoning-dialectic",
        "nodes": [
            {
                "node_id": "theory:claim/EPIC_020/Q1",
                "title": "Should we switch cache eviction to LIRS?",
                "state": "ready",
                "epistemic_mark": "claim",
                "epic": "EPIC_020",
                "meta": {"kind": "question", "derived_state": "live"},
            },
            {
                "node_id": "theory:claim/EPIC_020/H1",
                "title": "LIRS beats LRU on scan-heavy traces",
                "state": "solved",
                "epistemic_mark": "agreement",
                "epic": "EPIC_020",
                "meta": {"kind": "claim", "derived_state": "live", "verdict": "conditional"},
            },
            {
                "node_id": "theory:claim/EPIC_020/H0",
                "title": "Static FIFO is sufficient",
                "state": "backtracked",
                "epistemic_mark": "claim",
                "epic": "EPIC_020",
                "meta": {"kind": "claim", "derived_state": "superseded"},
            },
            {
                "node_id": "theory:card/EPIC_020/C1",
                "title": "Benchmark trace replay suite",
                "state": "solved",
                "epistemic_mark": "kernel",
                "epic": "EPIC_020",
                "card_id": "C1",
                "meta": {"kind": "card", "derived_state": "live"},
            },
            {
                "node_id": "theory:decision/EPIC_020/DEC-042",
                "title": "DEC-042: Adopt LIRS with bounded ghost queue",
                "state": "solved",
                "epistemic_mark": "roundtrip",
                "epic": "EPIC_020",
                "meta": {"kind": "decision", "derived_state": "live"},
            },
        ],
        "edges": [
            {"from": "theory:card/EPIC_020/C1", "to": "theory:claim/EPIC_020/H1", "rel": "supports"},
            {"from": "theory:card/EPIC_020/C1", "to": "theory:claim/EPIC_020/H0", "rel": "refutes"},
            {"from": "theory:claim/EPIC_020/H1", "to": "theory:claim/EPIC_020/H0", "rel": "supersedes"},
            {"from": "theory:claim/EPIC_020/H1", "to": "theory:decision/EPIC_020/DEC-042", "rel": "supports"},
            {"from": "theory:claim/EPIC_020/Q1", "to": "theory:claim/EPIC_020/H1", "rel": "contradicts"},
        ],
        "feed": [
            {
                "id": "p-question",
                "act": "question",
                "title": "Open question on eviction",
                "body": "Which eviction policy avoids thrashing?",
                "author": "panel-chair",
                "created_at": "2026-12-20T09:00:00Z",
                "epistemic_mark": "claim",
                "cites": [],
                "cited_by_count": 3,
            },
            {
                "id": "p-finding",
                "act": "finding",
                "title": "Scan trace finding",
                "body": "LIRS cut misses by 22%.",
                "author": "analyst-a",
                "created_at": "2026-12-21T09:00:00Z",
                "epistemic_mark": "roundtrip",
                "stance": "supports",
                "cites": ["p-question"],
                "cited_by_count": 5,
                "replies": [
                    {"author": "critic-b", "stance": "disputes", "text": "Only tested at 2GB heap."},
                    {"author": "verifier-c", "stance": "supports", "text": "Reproduced on 8GB heap."},
                ],
                "epic": "EPIC_020",
                "card_id": "C1",
            },
            {
                "id": "p-lemma",
                "act": "lemma",
                "title": "Ghost queue bound lemma",
                "epistemic_mark": "kernel",
                "created_at": "2026-12-22T09:00:00Z",
                "cites": ["p-finding"],
                "cited_by_count": 1,
            },
            {
                "id": "p-refutation",
                "act": "refutation",
                "title": "FIFO counterexample",
                "epistemic_mark": "kernel",
                "stance": "disputes",
                "created_at": "2026-12-23T09:00:00Z",
                "cites": ["p-question"],
                "cited_by_count": 2,
            },
            {
                "id": "p-synthesis",
                "act": "synthesis",
                "title": "Synthesis memo",
                "epistemic_mark": "agreement",
                "created_at": "2026-12-24T09:00:00Z",
                "cites": ["p-finding", "p-lemma"],
                "cited_by_count": 0,
            },
            {
                "id": "p-stuck",
                "act": "stuck",
                "title": "Stuck on NUMA contention",
                "epistemic_mark": "claim",
                "created_at": "2026-12-25T09:00:00Z",
                "cited_by_count": 0,
            },
            {
                "id": "p-plan",
                "act": "plan",
                "title": "Rollout plan behind flag",
                "epistemic_mark": "claim",
                "created_at": "2026-12-26T09:00:00Z",
                "cited_by_count": 0,
            },
            {
                "id": "p-answer",
                "act": "answer",
                "title": "Adopted DEC-042",
                "epistemic_mark": "roundtrip",
                "created_at": "2026-12-27T09:00:00Z",
                "cites": ["p-synthesis", "theory:claim/EPIC_020/H1"],
                "cited_by_count": 4,
                "epic": "EPIC_020",
                "decision_id": "DEC-042",
            },
        ],
    }

    res = _run_node(
        f"""
        {_MOCK_DOM_PREAMBLE}
        const mod = require({json.dumps(str(LENS_JS))});
        const doc = makeDoc("ltr");
        const container = doc.createElement("div");
        const openedCards = [];
        const openedDecs = [];
        mod.renderDialecticalLens(container, {{
          lensData: {json.dumps(fixture)},
          onOpenCard(ref) {{ openedCards.push(ref); }},
          onOpenDecision(ref) {{ openedDecs.push(ref); }}
        }});

        const lanes = container.querySelectorAll((n) => n.getAttribute("data-lane")).map((n) => n.getAttribute("data-lane"));
        const allEdges = container.querySelectorAll((n) => n.tagName === "path" && n.getAttribute("data-edge-rel")).length;

        // Filter argument graph edges by refutes
        container.querySelector((n) => n.getAttribute("data-rel-filter") === "refutes").click();
        const refutedEdges = container.querySelectorAll((n) => n.tagName === "path" && n.getAttribute("data-edge-rel")).length;
        container.querySelector((n) => n.getAttribute("data-rel-filter") === "all").click();

        // Click decision node and open it
        const decNode = container.querySelector((n) => hasClass(n, "cns-ed-node-card") && n.getAttribute("data-node-id") === "theory:decision/EPIC_020/DEC-042");
        decNode.click();
        const insp = container.querySelector((n) => n.tagName === "aside" && hasClass(n, "cns-ed-inspector"));
        insp.querySelector((n) => n.getAttribute("data-open-decision") !== null).click();

        // Click card node and open it
        const cardNode = container.querySelector((n) => hasClass(n, "cns-ed-node-card") && n.getAttribute("data-node-id") === "theory:card/EPIC_020/C1");
        cardNode.click();
        insp.querySelector((n) => n.getAttribute("data-open-item") !== null).click();

        // Feed ordering: newest first vs most_cited
        const newestOrder = container.querySelectorAll((n) => hasClass(n, "cns-ed-feed-card")).map((n) => n.getAttribute("data-feed-id"));
        const sortBtn = container.querySelector((n) => n.getAttribute("data-feed-sort") !== null);
        sortBtn.click();
        const citedOrder = container.querySelectorAll((n) => hasClass(n, "cns-ed-feed-card")).map((n) => n.getAttribute("data-feed-id"));

        // Verify reply stance badges & epistemic marks exist
        const badges = container.querySelectorAll((n) => n.getAttribute("data-epistemic-mark")).map((n) => n.getAttribute("data-epistemic-mark"));
        const replyText = container.querySelector((n) => hasClass(n, "cns-ed-replies")).textContent;

        // Filter feed to refutation only
        container.querySelector((n) => n.getAttribute("data-act-filter") === "refutation").click();
        const refFeedIds = container.querySelectorAll((n) => hasClass(n, "cns-ed-feed-card")).map((n) => n.getAttribute("data-feed-id"));

        // Back to all & click a cite pill pointing to argument node H1
        container.querySelector((n) => n.getAttribute("data-act-filter") === "all").click();
        container.querySelector((n) => n.getAttribute("data-cite-target") === "theory:claim/EPIC_020/H1").click();
        const selectedAfterCite = container.querySelector((n) => hasClass(n, "cns-ed-node-card") && n.classList.contains("is-selected")).getAttribute("data-node-id");

        // Highlighted feed card check via p-question cite
        container.querySelector((n) => n.getAttribute("data-cite-target") === "p-question").click();
        const highlightedId = container.querySelector((n) => hasClass(n, "cns-ed-feed-card") && n.classList.contains("is-highlighted")).getAttribute("data-feed-id");

        console.log(JSON.stringify({{
          lanes,
          allEdges,
          refutedEdges,
          openedCards,
          openedDecs,
          newestFirst: newestOrder[0],
          citedFirst: citedOrder[0],
          badges,
          replyText,
          refFeedIds,
          selectedAfterCite,
          highlightedId
        }}));
        """
    )
    assert set(res["lanes"]) == {"questions", "hypotheses", "evidence", "superseded", "decisions"}
    assert res["allEdges"] == 5
    assert res["refutedEdges"] == 1
    assert res["openedDecs"] == ["EPIC_020/DEC-042"]
    assert res["openedCards"] == ["EPIC_020/C1"]
    assert res["newestFirst"] == "p-answer"
    assert res["citedFirst"] == "p-finding"
    for mark in ("kernel", "roundtrip", "agreement", "claim"):
        assert mark in res["badges"]
    assert "disputes" in res["replyText"]
    assert "supports" in res["replyText"]
    assert res["refFeedIds"] == ["p-refutation"]
    assert res["selectedAfterCite"] == "theory:claim/EPIC_020/H1"
    assert res["highlightedId"] == "p-question"


def test_dialectical_synthesized_feed_from_nodes_and_edges() -> None:
    fixture = {
        "lens_id": "reasoning-dialectic",
        "nodes": [
            {
                "node_id": "theory:claim/E/A",
                "title": "Why does convergence stall?",
                "state": "stuck",
                "epistemic_mark": "claim",
                "epic": "E",
                "meta": {"kind": "question", "derived_state": "live"},
            },
            {
                "node_id": "theory:card/E/B",
                "title": "Counterexample on step 12",
                "state": "solved",
                "epistemic_mark": "kernel",
                "epic": "E",
                "card_id": "B",
                "relations": [{"type": "refutes", "target": "theory:claim/E/A"}],
                "meta": {"kind": "card", "derived_state": "live"},
            },
        ],
        "edges": [],
    }
    res = _run_node(
        f"""
        {_MOCK_DOM_PREAMBLE}
        const mod = require({json.dumps(str(LENS_JS))});
        const doc = makeDoc("rtl");
        const container = doc.createElement("div");
        mod.renderDialecticalLens(container, {{ lensData: {json.dumps(fixture)}, dir: "rtl" }});
        const rootDir = container.querySelector((n) => hasClass(n, "cns-ed-root")).getAttribute("dir");
        const feedCards = container.querySelectorAll((n) => hasClass(n, "cns-ed-feed-card"));
        console.log(JSON.stringify({{
          rootDir,
          feedCount: feedCards.length,
          acts: feedCards.map((c) => c.getAttribute("data-act")).sort()
        }}));
        """
    )
    assert res["rootDir"] == "rtl"
    assert res["feedCount"] == 2
    assert res["acts"] == ["answer", "question"]


def test_empty_states_cycles_nan_metrics_and_i18n_delegation() -> None:
    res = _run_node(
        f"""
        {_MOCK_DOM_PREAMBLE}
        const mod = require({json.dumps(str(LENS_JS))});
        const doc = makeDoc("ltr");

        // Empty experiments
        const c1 = doc.createElement("div");
        mod.renderExperimentsLens(c1, {{ lensData: {{ nodes: [] }} }});
        const expEmpty = c1.querySelector((n) => n.getAttribute("data-empty-state") === "true") !== null;

        // Empty dialectic
        const c2 = doc.createElement("div");
        mod.renderDialecticalLens(c2, {{ lensData: {{ nodes: [], edges: [], feed: [] }} }});
        const diaEmpty = c2.querySelector((n) => n.getAttribute("data-empty-state") === "true") !== null;

        // Cyclic experiments + NaN metric values
        const c3 = doc.createElement("div");
        mod.renderExperimentsLens(c3, {{
          lensData: {{
            nodes: [
              {{ node_id: "a", title: "Node A", parents: ["b"], metric: {{ candidate_value: "not-a-number" }} }},
              {{ node_id: "b", title: "Node B", parents: ["a"], metric: {{ candidate_value: null }} }}
            ]
          }}
        }});
        const chartEmptyMsg = c3.textContent.includes("No numeric metric points available");

        // Custom i18n t() override
        const c4 = doc.createElement("div");
        mod.renderExperimentsLens(c4, {{
          lensData: {{ nodes: [] }},
          t(key) {{
            if (key === "mission.exp.title") return "Trajectoire Personnalisée";
            if (key === "mission.exp.empty") return "Aucune expérience.";
            return key;
          }}
        }});
        const i18nOk = c4.textContent.includes("Trajectoire Personnalisée") && c4.textContent.includes("Aucune expérience.");

        console.log(JSON.stringify({{ expEmpty, diaEmpty, chartEmptyMsg, i18nOk }}));
        """
    )
    assert res["expEmpty"] is True
    assert res["diaEmpty"] is True
    assert res["chartEmptyMsg"] is True
    assert res["i18nOk"] is True


def test_async_fetch_error_and_retry_flow() -> None:
    res = _run_node(
        f"""
        {_MOCK_DOM_PREAMBLE}
        const mod = require({json.dumps(str(LENS_JS))});
        const doc = makeDoc("ltr");
        const container = doc.createElement("div");
        let calls = 0;
        const fetchLens = () => {{
          calls += 1;
          if (calls === 1) return Promise.reject(new Error("offline"));
          return Promise.resolve({{
            nodes: [{{ node_id: "exp:1", title: "Recovered run", state: "solved", metric: {{ candidate_value: 1.5, keep_decision: "keep", wave: 0 }} }}]
          }});
        }};
        mod.renderExperimentsLens(container, {{ fetchLens }});
        (async () => {{
          await new Promise((r) => setTimeout(r, 20));
          const hadError = container.textContent.includes("offline");
          const retryBtn = container.querySelector((n) => hasClass(n, "cns-ed-btn"));
          retryBtn.click();
          await new Promise((r) => setTimeout(r, 20));
          const recovered = container.textContent.includes("Recovered run");
          console.log(JSON.stringify({{ calls, hadError, recovered }}));
        }})();
        """
    )
    assert res["calls"] == 2
    assert res["hadError"] is True
    assert res["recovered"] is True


def test_dialectic_server_pagination_reloads_offset_zero_and_live_pulsing() -> None:
    initial_payload = {
        "lens_id": "reasoning-dialectic",
        "nodes": [
            {
                "node_id": "theory:question/E/Q1",
                "title": "Open live question",
                "state": "testing",
                "epistemic_mark": "claim",
                "meta": {"kind": "question", "derived_state": "open"},
            },
            {
                "node_id": "theory:decision/E/D1",
                "title": "Resolved decision",
                "state": "solved",
                "epistemic_mark": "roundtrip",
                "meta": {"kind": "decision", "derived_state": "closed"},
            },
        ],
        "edges": [],
        "feed": [
            {
                "id": "p-page1-only",
                "act": "finding",
                "title": "Page 1 finding",
                "created_at": "2026-12-27T09:00:00Z",
                "epistemic_mark": "claim",
                "cited_by_count": 1,
            }
        ],
        "feed_pagination": {
            "limit": 1,
            "offset": 0,
            "total_filtered": 2,
            "has_more": True,
        },
    }
    res = _run_node(
        f"""
        {_MOCK_DOM_PREAMBLE}
        const mod = require({json.dumps(str(LENS_JS))});
        const doc = makeDoc("ltr");
        const container = doc.createElement("div");
        const requests = [];
        const fetchLens = (_lid, params, qs) => {{
          requests.push({{ params, qs }});
          if (params.act === "refutation") {{
            return Promise.resolve({{
              feed: [{{
                id: "p-offpage-ref",
                act: "refutation",
                title: "Off-page refutation",
                "created_at": "2026-12-26T09:00:00Z",
                epistemic_mark: "kernel",
                cited_by_count: 9,
              }}],
              feed_pagination: {{ limit: 1, offset: 0, total_filtered: 1, has_more: false }},
            }});
          }}
          return Promise.resolve({{
            feed: [{{
              id: "p-most-cited-p1",
              act: "lemma",
              title: "Most cited lemma",
              created_at: "2026-12-25T09:00:00Z",
              epistemic_mark: "kernel",
              cited_by_count: 15,
            }}],
            feed_pagination: {{ limit: 1, offset: 0, total_filtered: 2, has_more: true }},
          }});
        }};
        mod.renderDialecticalLens(container, {{
          lensData: {json.dumps(initial_payload)},
          fetchLens,
        }});
        (async () => {{
          // Click Sort -> must reload offset=0 with sort=most_cited
          container.querySelector((n) => n.getAttribute("data-feed-sort") !== null).click();
          await new Promise((r) => setTimeout(r, 15));
          const afterSortIds = container.querySelectorAll((n) => hasClass(n, "cns-ed-feed-card")).map((n) => n.getAttribute("data-feed-id"));

          // Click act filter "refutation" -> must reload offset=0 with act=refutation
          container.querySelector((n) => n.getAttribute("data-act-filter") === "refutation").click();
          await new Promise((r) => setTimeout(r, 15));
          const afterActIds = container.querySelectorAll((n) => hasClass(n, "cns-ed-feed-card")).map((n) => n.getAttribute("data-feed-id"));

          // Check live pulsing rings & cards
          const liveRings = container.querySelectorAll((n) => hasClass(n, "cns-ed-live-ring")).length;
          const liveCards = container.querySelectorAll((n) => n.getAttribute("data-live-active") === "true").length;

          // Experiments live trial pulsing
          const expHost = doc.createElement("div");
          mod.renderExperimentsLens(expHost, {{
            lensData: {{
              nodes: [
                {{ node_id: "exp:run", title: "Live trial", state: "testing", metric: {{ candidate_value: 2.0, wave: 0 }} }},
                {{ node_id: "exp:done", title: "Done trial", state: "solved", metric: {{ candidate_value: 1.0, keep_decision: "keep", wave: 1 }} }},
              ],
            }},
          }});
          const expLiveRings = expHost.querySelectorAll((n) => hasClass(n, "cns-ed-live-ring")).length;
          const expLiveCards = expHost.querySelectorAll((n) => n.getAttribute("data-live-active") === "true").length;

          console.log(JSON.stringify({{
            requests,
            afterSortIds,
            afterActIds,
            liveRings,
            liveCards,
            expLiveRings,
            expLiveCards,
          }}));
        }})();
        """
    )
    assert res["requests"][0]["params"]["offset"] == 0
    assert res["requests"][0]["params"]["sort"] == "most_cited"
    assert res["afterSortIds"] == ["p-most-cited-p1"]
    assert res["requests"][1]["params"]["offset"] == 0
    assert res["requests"][1]["params"]["act"] == "refutation"
    assert res["afterActIds"] == ["p-offpage-ref"]
    assert res["liveRings"] == 1
    assert res["liveCards"] == 1
    assert res["expLiveRings"] == 1
    assert res["expLiveCards"] == 1


def test_multirepo_eos_runtime_lens_api_fallback() -> None:
    res = _run_node(
        f"""
        {_MOCK_DOM_PREAMBLE}
        const fs = require("fs");
        const vm = require("vm");
        const urls = [];
        const sandbox = {{
          window: {{ __EOS_RUNTIME__: {{ lens_api: "/r/demo-repo/api/lens" }} }},
          fetch: (url) => {{
            urls.push(url);
            return Promise.resolve({{ ok: true, json: () => Promise.resolve({{ nodes: [], edges: [] }}) }});
          }},
          console,
          Promise,
          setTimeout,
          module: {{ exports: {{}} }},
        }};
        sandbox.globalThis = sandbox.window;
        vm.runInNewContext(fs.readFileSync({json.dumps(str(LENS_JS))}, "utf8"), sandbox);
        const doc = makeDoc("ltr");
        sandbox.module.exports.renderDialecticalLens(doc.createElement("div"), {{}});
        setTimeout(() => console.log(JSON.stringify({{ urls }})), 15);
        """
    )
    assert res["urls"] == ["/r/demo-repo/api/lens/reasoning-dialectic"]
