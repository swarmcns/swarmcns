"""DOM & pure-helper regression tests for Dashboard UX v2 (DEC-05-01).

Covers:
1. Kanban single 'Paused (On Hold)' pill invariant (no duplicate footer pill).
2. Universal all-tab loading skeleton & spinner coverage (including board, mission, module, ext-*).
3. Persistent Focus Bar state, Active/Dormant repo grouping, safe IDE URI builder.
4. Recap UX v2: never bare UUID headline, deterministic IDE/CLI/Headless/MCP/Autopilot/CI/Idle badges,
   clickable provenance & inline drill-ins, Section 4 Specs/Artifacts/Swarms, Action Proposal confirmation.
5. Graphs Hyperscale Macro/Meso/Micro overhaul: active-epic default (never INBOX), untruncated Macro labels,
   Meso clustering by real Epics/Workstreams (not generic type buckets), collision-free Micro layout.
6. Settings -> Calibrated Decisions pure-DOM invariants & 14-locale parity.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ASSETS_DIR = ROOT / "framework" / "site_assets"
I18N_DIR = ASSETS_DIR / "i18n"

EXPECTED_LOCALES = (
    "en", "es", "fr", "de", "pt", "ja", "zh", "zh-TW",
    "ar", "ko", "hi", "it", "nl", "he",
)

NEW_V2_KEYS = (
    "decisions.egress_summary",
    "decisions.handbook_link",
    "decisions.heading",
    "decisions.shadow_mode_active",
    "decisions.shadow_mode_note",
    "decisions.shadow_mode_off",
    "focus.bar_aria",
    "focus.clear_aria",
    "focus.copied_toast",
    "focus.copy_chat_name",
    "focus.copy_failed_toast",
    "focus.copy_session_id",
    "focus.focused_on",
    "focus.open_ide",
    "focus.open_ide_error",
    "focus.open_ide_ok",
    "hsc.graph.breadcrumb_all",
    "hsc.graph.focus_aria",
    "hsc.graph.focus_default",
    "hsc.graph.zoom_fit",
    "hsc.graph.zoom_in",
    "hsc.graph.zoom_out",
    "hsc.graph.zoom_reset",
    "portfolio.group_active",
    "portfolio.group_dormant",
    "portfolio.upgrade_banner",
    "portfolio.upgrade_banner_dismiss",
    "progressive.tab_board",
    "progressive.tab_ext",
    "progressive.tab_mission",
    "progressive.tab_module",
    "progressive.tab_recap",
    "recap.action_confirm_btn",
    "recap.action_confirmed_toast",
    "recap.action_copy_prompt",
    "recap.action_error_toast",
    "recap.action_placeholder",
    "recap.action_proposal_label",
    "recap.action_propose_btn",
    "recap.action_submit_aria",
    "recap.action_title_default",
    "recap.badge_autopilot",
    "recap.badge_ci",
    "recap.badge_cli",
    "recap.badge_headless",
    "recap.badge_idle",
    "recap.badge_mcp_bot",
    "recap.badge_sentinel",
    "recap.badge_swarm_workers",
    "recap.commits_summary",
    "recap.sub_artifacts",
    "recap.sub_specs",
    "recap.sub_swarms",
    "recap.untitled_session",
)


def _run_node(script: str) -> str:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed in test environment")
    proc = subprocess.run(
        [node_bin, "-"],
        input=script,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Node exited {proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return proc.stdout


def test_kanban_single_paused_pill_invariant() -> None:
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const en = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));
const sandbox = {
  window: { __EOS_I18N_EN__: en, __EOS_I18N_BUNDLES__: { en } },
  module: { exports: {} },
  console,
  Map, Set, Array, Object, Number, String, Boolean, Math, Date, RegExp, JSON, Promise, Error, URL, URLSearchParams, Intl,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), sandbox);
const app = sandbox.module.exports;

const heldCard = {
  uid: "EPIC_001_TST/T-01",
  id: "T-01",
  epic_id: "EPIC_001_TST",
  item_kind: "card",
  status: "todo",
  effective_status: "held",
  hold: "Waiting on spec clarification",
  title: "Held card test",
  claimed: false,
  tags: [],
};

const html = app.renderKanbanCard(heldCard, null, { disablePriorityDrag: true });
const matches = html.match(/Paused \(On Hold\)/g) || [];
assert.strictEqual(matches.length, 1, `Expected exactly 1 'Paused (On Hold)' pill, got ${matches.length}:\n${html}`);

const liveHeldCard = Object.assign({}, heldCard, {
  claimed: true,
  claimed_by: "agent-alpha",
  status: "in_progress",
});
const htmlLive = app.renderKanbanCard(liveHeldCard, null, { disablePriorityDrag: true });
const liveMatches = htmlLive.match(/Paused \(On Hold\)/g) || [];
assert.strictEqual(liveMatches.length, 1, `Expected 1 paused pill on held card even when claimed, got ${liveMatches.length}`);
console.log("KANBAN_PAUSED_PILL_OK");
"""
    assert "KANBAN_PAUSED_PILL_OK" in _run_node(script)


def test_universal_all_tab_skeleton_coverage() -> None:
    script = r"""
const assert = require("assert");
const app = require("./framework/site_assets/app.js");

const requiredTabs = [
  "overview", "board", "mission", "module", "ext-custom",
  "kanban", "epics", "graphs", "audit", "chronology", "finops", "recap",
];
for (const tab of requiredTabs) {
  assert.strictEqual(app.isProgressiveFullTab(tab), true, `Expected ${tab} in progressive full tabs`);
  const html = app.renderTabSkeletonHtml(tab, {});
  assert(html.includes('role="status"'), `Missing status role for ${tab}`);
  assert(html.includes("prog-skel-spinner"), `Missing spinner for ${tab}`);
  assert(html.includes(`data-progressive-skeleton="${tab}"`), `Missing skeleton data attr for ${tab}`);
}
console.log("SKELETONS_OK");
"""
    assert "SKELETONS_OK" in _run_node(script)


def test_persistent_focus_and_safe_ide_uri() -> None:
    script = r"""
const assert = require("assert");
const app = require("./framework/site_assets/app.js");

app.clearPersistentFocus({ applyToTabs: true });
let f = app.getPersistentFocus();
assert.strictEqual(f.epic, "");

f = app.setPersistentFocus({
  repo: "demo-repo",
  epic: "EPIC_042_TST",
  chatTitle: "UI Polish Session",
  sessionId: "12345678-1234-1234-1234-123456789abc",
  ideClient: "Cursor",
}, { applyToTabs: true });
assert.strictEqual(f.epic, "EPIC_042_TST");
assert.strictEqual(f.chatTitle, "UI Polish Session");
assert.strictEqual(app.getHebbianState().kanbanEpic, "EPIC_042_TST");
assert.strictEqual(app.getHebbianState().dagEpic, "EPIC_042_TST");

app.clearPersistentFocus({ applyToTabs: true });
assert.strictEqual(app.getPersistentFocus().epic, "");
assert.strictEqual(app.getHebbianState().kanbanEpic, "all");

// Safe IDE URI builder
assert.strictEqual(app.buildSafeIdeUri("cursor", "/workspace/my-repo"), "cursor://file/workspace/my-repo");
assert.strictEqual(app.buildSafeIdeUri("vscode", "/workspace/my repo"), "vscode://file/workspace/my%20repo");
assert.strictEqual(app.buildSafeIdeUri("javascript", "/workspace/my-repo"), "");
assert.strictEqual(app.buildSafeIdeUri("cursor", "/workspace/../etc/passwd"), "");
assert.strictEqual(app.buildSafeIdeUri("cursor", "relative/path"), "");
console.log("FOCUS_AND_URI_OK");
"""
    assert "FOCUS_AND_URI_OK" in _run_node(script)


def test_recap_v2_display_meta_never_bare_uuid_and_runtime_badges() -> None:
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const en = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));
const sandbox = {
  window: { __EOS_I18N_EN__: en, __EOS_I18N_BUNDLES__: { en } },
  module: { exports: {} },
  console,
  Map, Set, Array, Object, Number, String, Boolean, Math, Date, RegExp, JSON, Promise, Error, URL, URLSearchParams, Intl,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync("framework/site_assets/app.js", "utf8"), sandbox);
const app = sandbox.module.exports;

const uuid = "9f12c34e-5678-4abc-9def-0123456789ab";
assert.strictEqual(app.isBareUuid(uuid), true);
assert.strictEqual(app.isBareUuid("Release Dashboard Polish"), false);

// 1. IDE chat with bare UUID title falls back to epic/human title, never UUID
const ideMeta = app.resolveSessionDisplayMeta({
  title: uuid,
  session_id: uuid,
  ide_client: "Antigravity",
  epic_id: "EPIC_042_TST",
  epic_title: "Hyperscale UX",
  swarm_active: true,
  worker_count: 4,
});
assert.strictEqual(app.isBareUuid(ideMeta.headline), false);
assert.strictEqual(ideMeta.runtimeLabel, "Antigravity");
assert.strictEqual(ideMeta.swarmActive, true);
assert.strictEqual(ideMeta.workerCount, 4);
assert.strictEqual(ideMeta.sessionId, uuid);

// 2. Full human chat title preserved verbatim
const namedMeta = app.resolveSessionDisplayMeta({
  chat_title: "CNS - EPIC 042: Focus Bar & Graphs",
  session_id: uuid,
  tool: "claude_code",
  epic_id: "EPIC_042_TST",
});
assert.strictEqual(namedMeta.headline, "CNS - EPIC 042: Focus Bar & Graphs");
assert.strictEqual(namedMeta.runtimeLabel, "Claude Code");

// 3. CLI / Headless / MCP Bot / Autopilot / CI / Idle / Sentinel badges
assert.strictEqual(app.resolveSessionDisplayMeta({ tool: "cli", agent: "runner-a", epic_id: "E1" }).runtimeLabel, "CLI");
assert.strictEqual(app.resolveSessionDisplayMeta({ tool: "headless", epic_id: "E1" }).runtimeLabel, "Headless");
assert.strictEqual(app.resolveSessionDisplayMeta({ tool: "mcp", epic_id: "E1" }).runtimeLabel, "MCP Bot");
assert.strictEqual(app.resolveSessionDisplayMeta({ tool: "autopilot", epic_id: "E1" }).runtimeLabel, "Autopilot");
assert.strictEqual(app.resolveSessionDisplayMeta({ tool: "ci", epic_id: "E1" }).runtimeLabel, "CI");
assert.strictEqual(app.resolveSessionDisplayMeta({ kind: "epic", status: "idle", epic_id: "E1", title: "Calm Epic" }).runtimeLabel, "Idle");
assert.strictEqual(app.resolveSessionDisplayMeta({ kind: "sentinel", epic_id: "E1", title: "Watch" }).runtimeLabel, "Sentinel");
console.log("RECAP_META_OK");
"""
    assert "RECAP_META_OK" in _run_node(script)


def test_graphs_active_epic_default_meso_clustering_and_collision_free_micro() -> None:
    script = r"""
const assert = require("assert");
const app = require("./framework/site_assets/app.js");

const nodes = [
  { id: "INB-1", label: "Inbox Item", epic_id: "INBOX", workstream: "INBOX", stage: "card", kind: "card", status: "todo" },
  { id: "A-1", label: "EPIC_ALPHA_LONG_DOMAIN_NAME Card 1", epic_id: "EPIC_ALPHA_LONG_DOMAIN_NAME", workstream: "ws-ui", stage: "card", kind: "card", status: "todo" },
  { id: "A-2", label: "EPIC_ALPHA_LONG_DOMAIN_NAME Spec 1", epic_id: "EPIC_ALPHA_LONG_DOMAIN_NAME", workstream: "ws-ui", stage: "spec", kind: "spec", status: "todo" },
  { id: "A-3", label: "EPIC_ALPHA_LONG_DOMAIN_NAME Card 2", epic_id: "EPIC_ALPHA_LONG_DOMAIN_NAME", workstream: "ws-api", stage: "card", kind: "card", status: "done" },
  { id: "B-1", label: "EPIC_BETA Card 1", epic_id: "EPIC_BETA", workstream: "ws-core", stage: "epic", kind: "epic", status: "blocked" },
];
const edges = [
  { from: "A-1", to: "A-2", rel: "spec" },
  { from: "A-2", to: "A-3", rel: "depends_on" },
  { from: "A-3", to: "B-1", rel: "depends_on" },
];

// Never silently default to INBOX when non-generic epics exist
assert.notStrictEqual(app.pickDefaultActiveEpic(nodes), "INBOX");

// Macro preserves FULL untruncated cluster label
const macro = app.computeSemanticZoomGraph(nodes, edges, { level: 0 });
const alphaMacro = macro.nodes.find((n) => n.id === "EPIC_ALPHA_LONG_DOMAIN_NAME");
assert(alphaMacro && alphaMacro.label === "EPIC_ALPHA_LONG_DOMAIN_NAME", "Macro label was truncated or missing");
assert.strictEqual(alphaMacro.fullLabel, "EPIC_ALPHA_LONG_DOMAIN_NAME");

// Meso clusters by real workstreams/epics, NOT 3 generic type buckets (epic/card/spec)
const meso = app.computeSemanticZoomGraph(nodes, edges, { level: 1, macroId: "EPIC_ALPHA_LONG_DOMAIN_NAME" });
const mesoLabels = meso.nodes.map((n) => n.label.toLowerCase());
assert(!mesoLabels.includes("epic") && !mesoLabels.includes("card") && !mesoLabels.includes("spec"),
  `Meso leaked generic type buckets: ${mesoLabels.join(", ")}`);
assert(mesoLabels.includes("ws-ui") && mesoLabels.includes("ws-api"), `Expected real workstreams in Meso: ${mesoLabels.join(", ")}`);

// Micro never defaults to INBOX when macroId is omitted
const micro = app.computeSemanticZoomGraph(nodes, edges, { level: 2 });
assert.notStrictEqual(micro.focusId, "INB-1", "Micro silently defaulted to INBOX");

// Collision-free Micro layout: 60 nodes -> zero pairwise circle overlaps & expanded canvas
const manyNodes = Array.from({ length: 60 }, (_, i) => ({
  id: `M-${i}`,
  label: `Node ${i}`,
  epic_id: "EPIC_ALPHA",
  isFocus: i === 0,
  isCluster: false,
}));
const manyEdges = Array.from({ length: 59 }, (_, i) => ({ from: "M-0", to: `M-${i + 1}` }));
const layout = app.computeCollisionFreeMicroLayout(manyNodes, manyEdges, 900, 540);
assert(layout.width > 900 || layout.height > 540, "Expected canvas to expand dynamically for 60 nodes");
const placed = layout.hitBoxes;
for (let i = 0; i < placed.length; i += 1) {
  for (let j = i + 1; j < placed.length; j += 1) {
    const a = placed[i];
    const b = placed[j];
    const dist = Math.hypot(b.x - a.x, b.y - a.y);
    const minCenters = (a.r - 6) + (b.r - 6);
    assert(dist >= minCenters, `Circle overlap between ${a.node.id} and ${b.node.id}: dist=${dist.toFixed(2)} < ${minCenters}`);
  }
}
console.log("GRAPHS_OK");
"""
    assert "GRAPHS_OK" in _run_node(script)


def test_pure_dom_sinks_and_14_locale_parity_for_v2_keys() -> None:
    html = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    for elem_id in ("persistentFocusBar", "vendoredUpgradeBanner", "recapMetaHeader", "recapActionsBar"):
        assert f'id="{elem_id}"' in html, f"Missing #{elem_id} in index.html"
    # Zero inline on*= handlers on newly added markup
    for elem_id in ("persistentFocusBar", "vendoredUpgradeBanner", "recapMetaHeader", "recapActionsBar"):
        m = re.search(rf'<div id="{elem_id}"[^>]*>', html)
        assert m is not None
        assert not re.search(r"\bon[a-z]+\s*=", m.group(0), re.IGNORECASE)

    js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    for fn_name in (
        "function setPersistentFocus(",
        "function syncFocusBarDom(",
        "function renderVendoredUpgradeBannerDom(",
        "function _resolveSessionDisplayMeta(",
        "function _appendRecapTextWithLinks(",
        "function _renderRecapMetaHeaderDom(",
        "function _renderRecapSection4Dom(",
        "function submitConfirmedRecapAction(",
        "function _renderRecapActionsBarDom(",
        "function renderCalibratedDecisionsSettingsDom(",
        "function computeCollisionFreeMicroLayout(",
    ):
        idx = js.index(fn_name)
        rest = js[idx + len(fn_name) :]
        m_end = re.search(r"\n  (?:async )?function ", rest)
        snippet = js[idx : idx + len(fn_name) + (m_end.start() if m_end else 2500)]
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "dangerouslySetInnerHTML"):
            assert forbidden not in snippet, f"Forbidden DOM sink {forbidden} in {fn_name}"

    # Verify all 14 locales contain every new UX v2 key with exact placeholder parity
    en = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    ph_re = re.compile(r"\{[a-zA-Z0-9_]+\}")
    for key in NEW_V2_KEYS:
        assert key in en, f"Missing key {key} in en.json"
    for loc in EXPECTED_LOCALES:
        cat = json.loads((I18N_DIR / f"{loc}.json").read_text(encoding="utf-8"))
        for key in NEW_V2_KEYS:
            assert key in cat and str(cat[key]).strip(), f"Missing/empty key {key} in {loc}.json"
            assert ph_re.findall(cat[key]) == ph_re.findall(en[key]), (
                f"Placeholder mismatch for {key} in {loc}.json: {cat[key]!r} vs {en[key]!r}"
            )
    assert en["recap.section_artifacts"] == "Specs, Artifacts & Swarms"
