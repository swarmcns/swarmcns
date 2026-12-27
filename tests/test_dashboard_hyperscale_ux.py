"""Regression tests for EPIC_066_HSC S2-04 Hyperscale Human Dashboard Visual UX."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "framework" / "site_assets"
I18N_DIR = ASSETS / "i18n"


def _run_node(script: str) -> str:
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(ROOT),
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout


def test_s204_pure_hyperscale_helpers_at_10k_cards() -> None:
    """Verify Tier-0 gate, 10k-card virtualization (<=30 rows), 200-row ring buffer, and Macro/Meso/Micro caps."""
    script = r'''
const assert = require("assert");
const app = require("./framework/site_assets/app.js");

assert.strictEqual(app.HSC_HYPERSCALE_THRESHOLD, 250);
assert.strictEqual(app.HSC_VIRTUAL_WINDOW_SIZE, 30);
assert.strictEqual(app.HSC_BOARD_RING_BUFFER_MAX, 200);
assert.strictEqual(app.HSC_MACRO_MAX_NODES, 20);
assert.strictEqual(app.HSC_MICRO_MAX_NODES, 150);

// 1. Tier-0 (<=250 active cards) does NOT auto-activate hierarchy mode
const small = Array.from({ length: 250 }, (_, i) => ({
  uid: `E1/C-${i}`, id: `C-${i}`, epic_id: "E1", item_kind: "card", status: "todo", effective_status: "ready", stage: "S1", title: `T${i}`,
}));
assert.strictEqual(app.shouldAutoActivateHyperscaleKanban(small), false);

// 2. 10,000 active cards auto-activates and virtual window strictly caps at <=30 DOM rows
const tenK = Array.from({ length: 10000 }, (_, i) => ({
  uid: `E${(i % 28) + 1}/C-${i}`,
  id: `C-${i}`,
  epic_id: `E${(i % 28) + 1}`,
  item_kind: "card",
  status: i % 5 === 0 ? "done" : "todo",
  effective_status: i % 11 === 0 ? "blocked" : (i % 5 === 0 ? "done" : "ready"),
  stage: `S${(i % 4) + 1}`,
  claimed_by: i % 7 === 0 ? `agent-${i % 12}` : "",
  title: `Card ${i}`,
}));
assert.strictEqual(app.shouldAutoActivateHyperscaleKanban(tenK), true);

const winTop = app.computeVirtualWindowSlice(10000, 0, 58, 30);
assert.strictEqual(winTop.startIdx, 0);
assert.strictEqual(winTop.renderedCount, 30);
assert.strictEqual(winTop.totalHeight, 580000);

const winMid = app.computeVirtualWindowSlice(10000, 29000, 58, 30);
assert.strictEqual(winMid.startIdx, 500);
assert.strictEqual(winMid.renderedCount, 30);
assert.strictEqual(winMid.offsetTop, 29000);

const winEnd = app.computeVirtualWindowSlice(10000, 9999999, 58, 30);
assert.strictEqual(winEnd.endIdx, 10000);
assert.strictEqual(winEnd.renderedCount, 30);

// Rollups cover all 28 epics cleanly
const rollups = app.computeKanbanHierarchyRollups(tenK, [], "all");
assert.strictEqual(rollups.length, 28);
assert(rollups[0].total > 0 && rollups[0].groups.length > 0);

// Filter chips narrow rollups accurately
const blockedRollups = app.computeKanbanHierarchyRollups(tenK, [], "blocked");
assert(blockedRollups.every((r) => r.blocked === r.total));

// 3. 200-row client ring buffer bounds 1,200 incoming messages to latest 200
const rawMsgs = Array.from({ length: 1200 }, (_, i) => ({ id: `M-${i}` }));
const buffered = app.applyRingBuffer(rawMsgs, 200);
assert.strictEqual(buffered.length, 200);
assert.strictEqual(buffered[0].id, "M-1000");
assert.strictEqual(buffered[199].id, "M-1199");

// 4. Semantic Zoom Graph: Macro <=20 super-nodes, Meso clusters, Micro k=2-hop <=150 drawn nodes
const bigNodes = Array.from({ length: 400 }, (_, i) => ({
  id: `N-${i}`,
  label: `Node ${i}`,
  epic_id: `EPIC_${String((i % 26) + 1).padStart(3, "0")}`,
  stage: `S${(i % 5) + 1}`,
  status: i % 10 === 0 ? "blocked" : "todo",
}));
const bigEdges = [];
for (let i = 1; i < 400; i += 1) {
  bigEdges.push({ from: `N-0`, to: `N-${i}`, rel: "depends_on" });
}
const macro = app.computeSemanticZoomGraph(bigNodes, bigEdges, { level: 0 });
assert.strictEqual(macro.level, 0);
assert(macro.nodes.length <= 20, `Macro exceeded 20 super-nodes: ${macro.nodes.length}`);
assert.strictEqual(macro.capped, true);
assert(macro.edges.length > 0);

const meso = app.computeSemanticZoomGraph(bigNodes, bigEdges, { level: 1, macroId: "EPIC_001" });
assert.strictEqual(meso.level, 1);
assert(meso.nodes.length > 0 && meso.nodes.length <= 150);

const micro = app.computeSemanticZoomGraph(bigNodes, bigEdges, { level: 2, focusId: "N-0" });
assert.strictEqual(micro.level, 2);
assert(micro.nodes.length <= 150, `Micro exceeded 150 nodes: ${micro.nodes.length}`);
assert(micro.nodes.some((n) => n.id === "N-0" && n.isFocus === true));
assert.strictEqual(micro.capped, true);

console.log("S204_PURE_HELPERS_OK");
'''
    out = _run_node(script)
    assert "S204_PURE_HELPERS_OK" in out


def test_s204_zero_dom_html_sinks_and_dialog_wiring() -> None:
    """All S2-04 code uses pure DOM builders (zero innerHTML / inline scripts / inline on*=) and wires exact Wave 2 APIs."""
    app_js = (ASSETS / "app.js").read_text(encoding="utf-8")
    marker = "// EPIC_066_HSC S2-04 — Hyperscale Human Dashboard Visual UX"
    start = app_js.index(marker)
    end = app_js.index("if (typeof module !== \"undefined\" && module.exports)", start)
    s204_block = app_js[start:end]

    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "dangerouslySetInnerHTML", "eval(", "new Function"):
        assert forbidden not in s204_block, f"Forbidden DOM/JS sink {forbidden!r} in S2-04 module"

    for api_path in (
        "/orchestrator/escapes",
        "/orchestrator/escapes/decide",
        "/board/quarantine",
        "/board/quarantine/triage",
        "/admin/scale-config",
        "/admin/scale/action",
        "/items?",
        "/board/digest",
        "/board/events/archive",
        "/ambient/conflicts/archive",
        "/cortex/facts",
        "/cortex/leases",
        "/cortex/dead-end/invalidate",
        "/cortex/lease/reclaim",
        "/merge-train/status",
        "/merge-train/control",
    ):
        assert api_path in s204_block, f"Missing API wiring {api_path!r} in S2-04 module"

    for cas_field in ("expected_scope_epoch", "expected_visible_count", "expected_sorted_ids_sha256", "expected_sha256", "expected_epoch"):
        assert cas_field in s204_block, f"Missing CAS guard field {cas_field!r} in S2-04 module"

    # Verify _hscPostJson is used (wrapping apiPostJson's {res, data} return shape)
    assert "apiPostJson(`${base}" not in s204_block, "Must use _hscPostJson wrapper, not raw apiPostJson"

    index_html = (ASSETS / "index.html").read_text(encoding="utf-8")
    for token in (
        'id="hscConfirmDialog"',
        'id="hscConfirmReasonCode"',
        'id="hscConfirmReason"',
        'id="hscConfirmTargetInput"',
        'id="hscConfirmError"',
    ):
        assert token in index_html, f"Missing confirm dialog element {token!r} in index.html"


def test_s204_14_locale_parity_zh_distinct_and_rtl_css() -> None:
    """All 82 hsc.* keys exist natively across all 14 locales with matching placeholders, distinct zh/zh-TW, and RTL CSS."""
    locales = json.loads((I18N_DIR / "locales.json").read_text(encoding="utf-8"))
    assert len(locales) == 14
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    hsc_keys = sorted(k for k in en_cat if k.startswith("hsc."))
    assert len(hsc_keys) == 83, f"Expected 83 hsc.* keys, got {len(hsc_keys)}"

    ph_re = re.compile(r"\{[a-zA-Z0-9_]+\}")
    for meta in locales:
        code = meta["code"]
        cat = json.loads((I18N_DIR / f"{code}.json").read_text(encoding="utf-8"))
        same_as_en = 0
        for k in hsc_keys:
            val = cat.get(k)
            assert isinstance(val, str) and val.strip(), f"Missing/empty {k} in {code}.json"
            assert sorted(ph_re.findall(val)) == sorted(ph_re.findall(en_cat[k])), (
                f"Placeholder mismatch in {code}.json[{k}]"
            )
            if code != "en" and val == en_cat[k]:
                same_as_en += 1
        if code != "en":
            translated_ratio = 1.0 - (same_as_en / len(hsc_keys))
            assert translated_ratio >= 0.90, (
                f"{code}.json translated only {translated_ratio:.1%} of hsc.* keys"
            )

    zh = json.loads((I18N_DIR / "zh.json").read_text(encoding="utf-8"))
    zh_tw = json.loads((I18N_DIR / "zh-TW.json").read_text(encoding="utf-8"))
    diff_count = sum(1 for k in hsc_keys if zh[k] != zh_tw[k])
    assert diff_count / len(hsc_keys) >= 0.85, (
        f"zh and zh-TW differ on only {diff_count}/{len(hsc_keys)} hsc.* keys"
    )

    css = (ASSETS / "styles.css").read_text(encoding="utf-8")
    for token in (
        ".hsc-triage-strip",
        ".hsc-virtual-viewport",
        ".hsc-semzoom-canvas",
        ".hsc-frontier-panel",
        ".hsc-train-strip",
        "border-inline-start",
        '[dir="rtl"] .hsc-back-arrow',
        '[dir="rtl"] .hsc-rollup-card',
    ):
        assert token in css, f"Missing CSS rule {token!r} in styles.css"


def test_s204_wave2_polish_contracts() -> None:
    """Verify Wave 2 QA & cross-seam UI contracts (fsync enum, digest tiers/keys, escape fields, merge train, cortex, dedup chip)."""
    app_js = (ASSETS / "app.js").read_text(encoding="utf-8")
    marker = "// EPIC_066_HSC S2-04 — Hyperscale Human Dashboard Visual UX"
    s204_block = app_js[app_js.index(marker):]

    # P1.3: fsync_mode options must match VALID_FSYNC_MODES ("strict", "batch", "checkpoint")
    assert '["strict", "batch", "checkpoint"]' in s204_block
    assert '["strict", "normal", "relaxed"]' not in s204_block

    # P1.1: Digest channel tiers map cleanly to program/domain/squad and clear stale alert on switch
    assert 'ch === "epic" ? "domain" : ch === "squad" ? "squad" : "program"' in s204_block
    assert 'state.hscDigestError = "";' in s204_block

    # P1.7: Digest & escape triage field fallbacks
    assert "state.hscDigestData.pinned_critical" in s204_block
    assert "state.hscDigestData.open_blockers" in s204_block
    assert "escItem.reason || escItem.summary" in s204_block
    assert "escItem.affected_cards" in s204_block

    # P1.6: Virtualized Kanban Level-2 forwards active stage/group filter
    assert 'params.set("stage", state.hscKanbanGroup)' in s204_block

    # P1.4: Merge train renders skip_branch on queue, passes tier on ALL control POSTs
    mt_calls = re.findall(r'_hscPostJson\(`\$\{base\}/merge-train/control`,\s*\{([^}]+)\}', s204_block)
    assert len(mt_calls) >= 4, f"Expected >=4 merge-train control POSTs, got {len(mt_calls)}"
    for body_src in mt_calls:
        assert "tier:" in body_src, f"Missing tier in merge-train control POST body: {body_src!r}"
    assert "Array.isArray(mt.queue)" in s204_block

    # P2.1 & P1.5: Cortex facts include LANDED, verify_receipt_sha, payload.summary, target_key; leases use lease_mode & record_key
    assert '"LANDED"' in s204_block
    assert "f.verify_receipt_sha || f.receipt_sha" in s204_block
    assert "f.payload && f.payload.summary" in s204_block
    assert "f.target_key" in s204_block
    assert "ls.lease_mode || ls.approach" in s204_block
    assert "ls.record_key || ls.lease_key" in s204_block

    # P2.13: Ring-buffer attach removes any existing #boardNewEventsChip before inserting
    assert 'parent.querySelector("#boardNewEventsChip")' in s204_block
    assert "existingChip.remove()" in s204_block
