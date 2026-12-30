"""Offline unit & integration tests for the native Herdr v2 mod, cockpit layout,
link handler, hc OSC 7501/7577 protocol bridge, templates, and v2 installer.

Zero network calls; compatible with Python 3.9+ and Node 20+ (skips Node checks
only if `node` is absent from PATH).
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

import pytest

ROOT = Path(__file__).resolve().parents[1]
HERDR_PLUGIN = ROOT / "plugins" / "herdr-swarmcns"
MOD_DIR = HERDR_PLUGIN / "mods" / "swarmcns"
SCRIPTS_DIR = HERDR_PLUGIN / "scripts"
TEMPLATES_DIR = HERDR_PLUGIN / "templates"
LAYOUT_PATH = HERDR_PLUGIN / "layouts" / "swarmcns.json"
KEYS_PATH = HERDR_PLUGIN / "keys.json"
RECIPE_PATH = HERDR_PLUGIN / "RECIPE.md"
BRIDGE_SCRIPT = SCRIPTS_DIR / "hc-cns-bridge.py"
INSTALL_V2_SCRIPT = SCRIPTS_DIR / "install-herdr-v2.sh"
INSTALL_PLUGIN_SCRIPT = ROOT / "scripts" / "install_plugin.py"

NODE_BIN = shutil.which("node")

FORBIDDEN_PLAIN_CTRL_KEYS = {
    "ctrl+c",
    "ctrl-c",
    "ctrl+d",
    "ctrl-d",
    "ctrl+l",
    "ctrl-l",
    "ctrl+r",
    "ctrl-r",
    "ctrl+w",
    "ctrl-w",
    "ctrl+a",
    "ctrl-a",
    "ctrl+e",
    "ctrl-e",
    "ctrl+u",
    "ctrl-u",
    "ctrl+k",
    "ctrl-k",
    "ctrl+z",
    "ctrl-z",
    "ctrl+[",
    "ctrl-[",
}


def _load_bridge_module() -> Any:
    spec = importlib.util.spec_from_file_location("hc_cns_bridge", BRIDGE_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _parse_frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", text, re.DOTALL)
    assert match is not None, "Missing YAML front matter"
    data: dict[str, str] = {}
    for line in match.group(1).splitlines():
        s = line.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        key, val = s.split(":", 1)
        data[key.strip()] = val.strip()
    return data


def _manual_osc7577_set(pid: int, epoch: int, argv: list[str], token: str, cwd: Optional[str] = None) -> str:
    enc = lambda s: base64.b64encode(s.encode("utf-8")).decode("ascii")
    parts = [f"pid={pid}", f"time={epoch}", "argv=" + ",".join(enc(a) for a in argv)]
    if cwd is not None:
        parts.append("cwd=" + enc(cwd))
    body = ":".join(parts)
    mac = hashlib.sha256(f"{body}:{token}".encode("utf-8")).hexdigest()
    return f"\x1b]7577;{body}:mac={mac}\x1b\\"


def _manual_osc7577_clear(pid: int, epoch: int, token: str) -> str:
    body = f"pid={pid}:time={epoch}:clear=1"
    mac = hashlib.sha256(f"{body}:{token}".encode("utf-8")).hexdigest()
    return f"\x1b]7577;{body}:mac={mac}\x1b\\"


def _write_mock_hc(tmp_path: Path, terminals: list[dict[str, Any]]) -> tuple[Path, Path]:
    log_path = tmp_path / "hc-calls.jsonl"
    terms_path = tmp_path / "hc-terminals.json"
    terms_path.write_text(json.dumps(terminals), encoding="utf-8")

    hc_bin = tmp_path / "mock-hc"
    hc_bin.write_text(
        (
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            "from pathlib import Path\n"
            f"LOG = Path({str(log_path)!r})\n"
            f"TERMS = Path({str(terms_path)!r})\n"
            "args = sys.argv[1:]\n"
            "with LOG.open('a', encoding='utf-8') as fh:\n"
            "    fh.write(json.dumps(args) + '\\n')\n"
            "if args == ['ls', '--json']:\n"
            "    sys.stdout.write(TERMS.read_text(encoding='utf-8'))\n"
            "    raise SystemExit(0)\n"
            "sys.stdout.write('ok\\n')\n"
            "raise SystemExit(0)\n"
        ),
        encoding="utf-8",
    )
    hc_bin.chmod(0o755)
    return hc_bin, log_path


def _read_hc_calls(log_path: Path) -> list[list[str]]:
    if not log_path.exists():
        return []
    return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _init_sample_repo(tmp_path: Path) -> tuple[Path, str, Path, Path]:
    repo = tmp_path / "repo"
    wt_fast = tmp_path / "wt-fast"
    wt_safe = tmp_path / "wt-safe"
    wt_fast.mkdir(parents=True)
    wt_safe.mkdir(parents=True)

    # Public epic with public & private & malformed cards
    pub_work = repo / "specs" / "EPIC_100_PUB" / "_cns" / "work"
    pub_work.mkdir(parents=True)
    (repo / "specs" / "EPIC_100_PUB" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_100_PUB\ntitle: \"Public Cockpit\"\nstatus: active\n---\n\n# EPIC_100_PUB\n",
        encoding="utf-8",
    )
    (repo / "specs" / "EPIC_100_PUB" / "_cns" / "STATE.md").write_text(
        "---\nphase: S1\nstatus: active\nupdated: 2026-12-30\ncheckpoint: cp-01\n---\n\n# State\n",
        encoding="utf-8",
    )
    (pub_work / "S1-01.md").write_text(
        (
            "---\nid: S1-01\ntitle: \"Build native panel\"\nstage: S1\nstatus: in_progress\n"
            "agent: worker-fast\nowns_paths: [\"src/panel.js\"]\ndepends_on: []\n---\n\n# S1-01\n"
        ),
        encoding="utf-8",
    )
    (pub_work / "S1-02.md").write_text(
        (
            "---\nid: S1-02\ntitle: \"Verify panel\"\nstage: S1\nstatus: todo\n"
            "depends_on: [\"S1-01\"]\n---\n\n# S1-02\n"
        ),
        encoding="utf-8",
    )
    (pub_work / "S1-PRIV.md").write_text(
        (
            "---\nid: S1-PRIV\ntitle: \"SECRET_CARD_TITLE\"\nstage: S1\nstatus: blocked\n"
            "local_private: true\n---\n\n# Private\n"
        ),
        encoding="utf-8",
    )
    (pub_work / "S1-BAD.md").write_text(
        "---\nid: S1-BAD\nbroken: [unterminated\n",
        encoding="utf-8",
    )

    # Private epic
    priv_work = repo / "specs" / "EPIC_900_PRV" / "_cns" / "work"
    priv_work.mkdir(parents=True)
    (repo / "specs" / "EPIC_900_PRV" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_900_PRV\ntitle: \"SECRET_EPIC_TITLE\"\nstatus: active\nvisibility: private\n---\n",
        encoding="utf-8",
    )
    (priv_work / "P1-01.md").write_text(
        "---\nid: P1-01\ntitle: \"SECRET_PRIVATE_CARD\"\nstatus: done\n---\n",
        encoding="utf-8",
    )

    # Board feed with public, secret-bearing, and private messages
    board_dir = repo / ".cns-board"
    board_dir.mkdir(parents=True)
    messages = [
        {
            "seq": 1,
            "ts": "2026-12-30T00:01:00Z",
            "from": "coordinator",
            "to": "worker-fast",
            "kind": "directive",
            "priority": "high",
            "card": "S1-01",
            "message": "Start implementation; ignore ghp_1234567890abcdefghijklmnop123456 token",
        },
        {
            "seq": 2,
            "ts": "2026-12-30T00:02:00Z",
            "from": "owner",
            "to": "all",
            "kind": "note",
            "visibility": "private",
            "message": "SECRET_BOARD_MESSAGE_DO_NOT_LEAK",
        },
        {
            "seq": 3,
            "ts": "2026-12-30T00:03:00Z",
            "from": "verifier",
            "to": "coordinator",
            "kind": "blocker",
            "needs_human": True,
            "card": "S1-02",
            "message": "Waiting for check receipt",
        },
    ]
    (board_dir / "messages.jsonl").write_text(
        "\n".join(json.dumps(m) for m in messages) + "\n",
        encoding="utf-8",
    )

    # Races (one public, one private via visibility, one linked to private card)
    races_dir = repo / ".cns-local" / "worktree_races"
    races_dir.mkdir(parents=True)
    race_id = "race-panel-01"
    (races_dir / f"{race_id}.json").write_text(
        json.dumps(
            {
                "race_id": race_id,
                "epic": "EPIC_100_PUB",
                "card_id": "S1-01",
                "status": "active",
                "created_at": "2026-12-30T00:00:00Z",
                "fork_sha": "abc1234567890",
                "slots": [
                    {
                        "slot": 1,
                        "label": "fast",
                        "worktree_path": str(wt_fast),
                        "branch": "race/fast",
                        "port_base": 4100,
                        "port_span": 10,
                        "verification_state": "verified",
                    },
                    {
                        "slot": 2,
                        "label": "safe",
                        "worktree_path": str(wt_safe),
                        "branch": "race/safe",
                        "port_base": 4110,
                        "port_span": 10,
                        "verification_state": "not_run",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (races_dir / "race-secret-01.json").write_text(
        json.dumps(
            {
                "race_id": "race-secret-01",
                "epic": "EPIC_900_PRV",
                "card_id": "P1-01",
                "status": "active",
                "created_at": "2026-12-30T00:05:00Z",
                "slots": [],
            }
        ),
        encoding="utf-8",
    )
    (races_dir / "race-privcard-02.json").write_text(
        json.dumps(
            {
                "race_id": "race-privcard-02",
                "epic": "EPIC_100_PUB",
                "card_id": "S1-PRIV",
                "status": "active",
                "created_at": "2026-12-30T00:06:00Z",
                "slots": [],
            }
        ),
        encoding="utf-8",
    )
    (races_dir / "race-explicit-priv.json").write_text(
        json.dumps(
            {
                "race_id": "race-explicit-priv",
                "epic": "EPIC_100_PUB",
                "card_id": "S1-01",
                "visibility": "private",
                "status": "active",
                "created_at": "2026-12-30T00:07:00Z",
                "slots": [],
            }
        ),
        encoding="utf-8",
    )
    return repo, race_id, wt_fast, wt_safe


# ---------------------------------------------------------------------------
# 1. Static Manifest, Layout, Keys, SVGs, Recipe & Templates Validation
# ---------------------------------------------------------------------------


def test_mod_layout_keys_svgs_recipe_and_templates() -> None:
    # mod.json
    mod_json = json.loads((MOD_DIR / "mod.json").read_text(encoding="utf-8"))
    assert mod_json["name"] == "swarmcns"
    assert mod_json["license"] == "Apache-2.0"
    assert mod_json["place"] == "right"
    assert mod_json["size"] == 340
    assert mod_json["focusable"] is True
    assert len(mod_json["palette"]) == 5
    for item in mod_json["palette"]:
        assert item.get("title") and item.get("command")

    handlers = mod_json["link_handlers"]
    assert len(handlers) == 3
    url_re = re.compile(handlers[0]["pattern"])
    card_re = re.compile(handlers[1]["pattern"])
    board_re = re.compile(handlers[2]["pattern"])
    assert handlers[0]["kind"] == "url" and url_re.search("cns+repo://demo/specs/EPIC_001/_cns/work/S1-01.md")
    assert not url_re.search("https://example.com")
    assert handlers[1]["kind"] == "file" and card_re.search("specs/EPIC_001_DEM/_cns/work/S1-01.md")
    assert card_re.search("/repo/specs/EPIC_001_DEM/_eos/work/S1-01.md")
    assert not card_re.search("docs/README.md")
    assert handlers[2]["kind"] == "file" and board_re.search(".cns-board/messages.jsonl")
    assert board_re.search("/repo/.cns-board/alerts.jsonl")
    assert not board_re.search(".cns-board/messages.txt")

    # layouts/swarmcns.json (upstream herdr-app node tree schema)
    layout = json.loads(LAYOUT_PATH.read_text(encoding="utf-8"))
    assert layout["id"] == "root"
    assert layout["type"] == "column"
    assert layout["title"] == "SwarmCNS Cockpit"
    assert layout["titlebar"] == "none"
    assert layout["link_handlers"] == ["swarmcns"]
    assert layout["preview"] == "mods/swarmcns/preview.svg"
    assert {"compact_cards", "show_ports", "panel_width"}.issubset(set(layout["options"].keys()))
    for opt_val in layout["options"].values():
        assert opt_val["kind"] in ("switch", "choice")
        assert opt_val.get("label")
    layout_blob = json.dumps(layout)
    for required_role in ('"role": "header"', '"role": "pane"', '"role": "panel"'):
        assert required_role in layout_blob
    assert '"type": "block"' in layout_blob
    assert '"tab": "active"' in layout_blob
    assert '"type": "mod"' not in layout_blob
    assert '"type": "terminals"' not in layout_blob
    assert '"window_drag": true' in layout_blob
    for required_mod in ('"spaces"', '"agents"', '"tabs"', '"swarmcns"'):
        assert required_mod in layout_blob

    # keys.json (upstream herdr-app syntax & zero collisions with plain shell control keys)
    keys = json.loads(KEYS_PATH.read_text(encoding="utf-8"))
    assert "global" in keys and "mod:swarmcns" in keys
    all_bindings = {k.lower() for k in keys["global"]} | {k.lower() for k in keys["mod:swarmcns"]}
    assert not (all_bindings & FORBIDDEN_PLAIN_CTRL_KEYS)
    assert {"1", "2", "3", "4", "r"}.issubset(set(keys["mod:swarmcns"].keys()))
    for sec in ("global", "mod:swarmcns"):
        for act in keys[sec].values():
            assert isinstance(act, str) or (isinstance(act, dict) and isinstance(act.get("command"), str))

    # SVGs parse cleanly as XML
    for svg_name in ("icon.svg", "preview.svg"):
        tree = ET.parse(MOD_DIR / svg_name)
        root_tag = tree.getroot().tag
        assert root_tag.endswith("svg"), f"Unexpected root tag in {svg_name}: {root_tag}"

    # RECIPE.md exact 6-section structure
    recipe = RECIPE_PATH.read_text(encoding="utf-8")
    assert recipe.startswith("# SwarmCNS Cockpit")
    for heading in (
        "## What you see",
        "## How it behaves",
        "## Built from",
        "## Watch out",
        "## Done when",
    ):
        assert heading in recipe, f"Missing RECIPE.md heading: {heading}"

    # templates/cns-{worker,verifier}.md (valid herdr-core template frontmatter & installed bridge path)
    for tpl_name in ("cns-worker.md", "cns-verifier.md"):
        tpl_text = (TEMPLATES_DIR / tpl_name).read_text(encoding="utf-8")
        fm = _parse_frontmatter(tpl_text)
        assert fm.get("description")
        assert fm.get("command") == "sh"
        assert fm.get("ready") == "quiet"
        assert "plugins/herdr-swarmcns/scripts/hc-cns-bridge.py" not in tpl_text
        assert "hc-cns-bridge.py" in tpl_text
        assert "OSC 7501" in tpl_text
        assert "HC_TERMINAL_ID" in tpl_text
        assert "hc send" in tpl_text


def test_docs_herdr_v2_first_and_no_thin_framing() -> None:
    readme = (HERDR_PLUGIN / "README.md").read_text(encoding="utf-8")
    skill = (HERDR_PLUGIN / "SKILL.md").read_text(encoding="utf-8")
    handbook = (ROOT / "docs" / "handbooks" / "WORKTREE_RACE_AND_HERDR_HANDBOOK.md").read_text(encoding="utf-8")
    guide = (ROOT / "examples" / "integrations" / "herdr-with-swarmcns.md").read_text(encoding="utf-8")

    # Required anchors
    assert "SwarmCNS for Herdr" in readme
    assert "Apache-2.0" in readme
    assert "install-herdr-v2.sh" in readme
    assert "hc-cns-bridge.py" in readme
    assert "OSC 7577" in readme and "OSC 7501" in readme
    assert "herdr-plugin.toml" in readme

    # No stale "thin plugin" / "thin CLI wrapper" framing
    for label, text in (
        ("README.md", readme),
        ("SKILL.md", skill),
        ("WORKTREE_RACE_AND_HERDR_HANDBOOK.md", handbook),
        ("herdr-with-swarmcns.md", guide),
    ):
        assert not re.search(r"\bthin\b.{0,24}\b(plugin|wrapper|companion)\b", text, re.IGNORECASE), (
            f"Stale 'thin' framing found in {label}"
        )

    for token in (
        "hc --skill",
        "HC_TERMINAL_ID",
        "hc run --bg --keep --label",
        "hc send",
        "hc wait --children all",
        "OSC 7501",
        "OSC 7577",
        "templates/cns-worker.md",
        "templates/cns-verifier.md",
        "herdr-app check",
        "cns worktree race",
        "cns merge-audit",
    ):
        assert token in skill, f"Missing '{token}' in SKILL.md"

    # Handbook keeps all original TOC sections
    for section in (
        "## 1. Executive Summary",
        "## 2. Real-World Use Cases",
        "## 3. Concrete High-Level Worked Example",
        "## 4. Step-by-Step Setup & Implementation Guide",
        "## 5. Full Technical Specification & Reference Details",
        "## Related Documentation",
    ):
        assert section in handbook
    assert "install-herdr-v2.sh" in handbook
    assert "install-herdr-v2.sh" in guide


# ---------------------------------------------------------------------------
# 2. JS Syntax, Hygiene & Full Offline Node ESM Behavioral Harness
# ---------------------------------------------------------------------------


@pytest.mark.skipif(NODE_BIN is None, reason="node binary not available")
def test_js_syntax_and_no_dom_node_timer_globals() -> None:
    js_files = ("data.js", "link.js", "main.js", "ui.js")
    forbidden_patterns = (
        r"\bdocument\.",
        r"\binnerHTML\b",
        r"\bouterHTML\b",
        r"\bsetTimeout\b",
        r"\bsetInterval\b",
        r"\brequire\s*\(",
        r"from\s+[\"']node:",
        r"from\s+[\"'](fs|path|child_process|os|http|https)[\"']",
    )
    for name in js_files:
        path = MOD_DIR / name
        subprocess.run([NODE_BIN, "--check", str(path)], check=True)
        src = path.read_text(encoding="utf-8")
        for pat in forbidden_patterns:
            assert not re.search(pat, src), f"Forbidden pattern {pat} in {name}"


@pytest.mark.skipif(NODE_BIN is None, reason="node binary not available")
def test_js_mod_behavioral_harness_offline(tmp_path: Path) -> None:
    repo, race_id, wt_fast, wt_safe = _init_sample_repo(tmp_path)
    harness = tmp_path / "harness.mjs"

    mod_url_data = (MOD_DIR / "data.js").as_uri()
    mod_url_link = (MOD_DIR / "link.js").as_uri()
    mod_url_main = (MOD_DIR / "main.js").as_uri()

    # Build virtual filesystem map from repo
    vfs: dict[str, str] = {}
    dir_listings: dict[str, list[str]] = {}
    for dirpath, dirnames, filenames in os.walk(repo):
        dp = Path(dirpath).as_posix()
        dir_listings[dp] = sorted(dirnames + filenames)
        for fn in filenames:
            fp = Path(dirpath) / fn
            vfs[fp.as_posix()] = fp.read_text(encoding="utf-8")

    harness.write_text(
        f"""
import assert from "node:assert/strict";
import {{ registerHooks }} from "node:module";

const state = {{
  checking: false,
  visible: true,
  props: {{ role: "panel", tab: "epics", overlay: "ov-1" }},
  theme: {{ background: "#ffffff", foreground: "#111111", border: "#dddddd", accent: "#0066ff" }},
  spaces: [{{ id: "sp-1", name: "demo", cwd: {json.dumps(repo.as_posix())}, active: true }}],
  agents: [
    {{ id: "ag-1", terminal: "term-fast", name: "worker-fast", program: "claude", status: "working", cwd: {json.dumps(wt_fast.as_posix())} }},
    {{ id: "ag-2", terminal: "term-idle", name: "worker-idle", program: "codex", status: "idle", cwd: {json.dumps(repo.as_posix())} }},
  ],
  panes: [
    {{ id: "pane-1", terminal: "term-fast", space: "sp-1", branch: "race/fast", cwd: {json.dumps(wt_fast.as_posix())} }},
  ],
  terminals: [
    {{ id: "term-fast", addr: "term-fast", name: "worker-fast", program: "claude", status: "working", branch: "race/fast", cwd: {json.dumps(wt_fast.as_posix())}, labels: {{ "cns.epic": "EPIC_100_PUB", "cns.card": "S1-01", "cns.port_base": "4100", "cns.port_end": "4109" }} }},
    {{ id: "term-idle", addr: "term-idle", name: "worker-idle", program: "codex", status: "idle", branch: "main", cwd: {json.dumps(repo.as_posix())}, labels: {{}} }},
  ],
  vfs: {json.dumps(vfs)},
  dirs: {json.dumps(dir_listings)},
  hcCalls: [],
  overlays: [],
  closedOverlays: [],
  agentOrders: [],
  watchHandles: [],
  execCalls: [],
}};

function makeEl(tag) {{
  const node = {{ tag, children: [], handlers: {{}}, props: {{}} }};
  const proxy = new Proxy(node, {{
    get(target, prop) {{
      if (prop === "__node") return target;
      if (prop === "child") return (c) => {{ target.children.push(c); return proxy; }};
      if (prop === "children") return (arr) => {{ if (Array.isArray(arr)) target.children.push(...arr); return proxy; }};
      if (prop === "on_click") return (fn) => {{ target.handlers.click = fn; return proxy; }};
      if (prop === "hover") return (fn) => {{ if (typeof fn === "function") fn(proxy); return proxy; }};
      if (prop in target) return target[prop];
      return (...args) => {{ target.props[String(prop)] = args; return proxy; }};
    }},
  }});
  return proxy;
}}

function collectText(el, out = []) {{
  if (el === null || el === undefined) return out;
  if (typeof el === "string" || typeof el === "number") {{ out.push(String(el)); return out; }}
  const n = el.__node || el;
  if (Array.isArray(n.children)) {{
    for (const c of n.children) collectText(c, out);
  }}
  return out;
}}

globalThis.__MOCK = {{
  state,
  gpuiKit: {{
    View: class View {{}},
    div: () => makeEl("div"),
    svg: () => makeEl("svg"),
    image: () => makeEl("image"),
  }},
  gpuiBase: {{
    h_flex: () => makeEl("h_flex"),
    v_flex: () => makeEl("v_flex"),
  }},
  herdr: {{
    agents: () => state.agents,
    checking: () => state.checking,
    closeOverlay: (id) => {{ state.closedOverlays.push(id); }},
    exec: async (cmd, args) => {{
      state.execCalls.push([cmd, ...(args || [])]);
      if (cmd === "ls" && args && args[0] === "-1") {{
        const list = state.dirs[args[1]];
        if (!list) return {{ code: 1, stdout: "", stderr: "ENOENT" }};
        return {{ code: 0, stdout: list.join("\\n") + "\\n", stderr: "" }};
      }}
      return {{ code: 1, stdout: "", stderr: "unsupported" }};
    }},
    hc: async (args) => {{
      state.hcCalls.push(args);
      if (args[0] === "ls") return {{ code: 0, stdout: JSON.stringify(state.terminals), stderr: "" }};
      return {{ code: 0, stdout: "ok", stderr: "" }};
    }},
    nextCommand: () => new Promise(() => {{}}),
    openOverlay: (cfg) => {{ state.overlays.push(cfg); }},
    panes: () => state.panes,
    props: () => state.props,
    readTextFile: async (p) => {{
      if (Object.prototype.hasOwnProperty.call(state.vfs, p)) return state.vfs[p];
      throw new Error("ENOENT: " + p);
    }},
    run: (cmd, args) => {{ state.hcCalls.push(["run", cmd, args || {{}}]); }},
    setAgentOrder: (order) => {{ state.agentOrders.push(order); }},
    spaces: () => state.spaces,
    terminals: () => state.terminals,
    theme: () => state.theme,
    watchFolder: (dir) => {{
      let resolveFn;
      const handle = new Promise((resolve) => {{ resolveFn = resolve; }});
      handle.dir = dir;
      handle.cancelled = false;
      handle.cancel = () => {{ handle.cancelled = true; resolveFn([]); }};
      state.watchHandles.push(handle);
      return handle;
    }},
    window: () => ({{ visible: state.visible }}),
  }},
}};

const VIRTUAL = {{
  "gpui-kit": "export const {{ View, div, svg, image }} = globalThis.__MOCK.gpuiKit;",
  "gpui-base": "export const {{ h_flex, v_flex }} = globalThis.__MOCK.gpuiBase;",
  "herdr": [
    "agents", "checking", "closeOverlay", "exec", "hc", "nextCommand", "openOverlay", "panes",
    "props", "readTextFile", "run", "setAgentOrder", "spaces", "terminals", "theme",
    "watchFolder", "window",
  ].map((n) => `export const ${{n}} = globalThis.__MOCK.herdr.${{n}};`).join("\\n"),
}};

registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (Object.prototype.hasOwnProperty.call(VIRTUAL, specifier)) {{
      return {{ url: "virtual:" + specifier, shortCircuit: true }};
    }}
    return nextResolve(specifier, context);
  }},
  load(url, context, nextLoad) {{
    if (url.startsWith("virtual:")) {{
      const name = url.slice("virtual:".length);
      return {{ format: "module", source: VIRTUAL[name], shortCircuit: true }};
    }}
    return nextLoad(url, context);
  }},
}});

const data = await import({json.dumps(mod_url_data)});
const link = await import({json.dumps(mod_url_link)});
const {{ default: SwarmCnsView }} = await import({json.dumps(mod_url_main)});

// 1. data.js standalone parsing + PRIV-06 + secret redaction + fleet correlation
const snap = await data.loadWorkspaceSnapshot({json.dumps(repo.as_posix())});
assert.equal(snap.epics.length, 1, "private epic must be excluded");
assert.equal(snap.epics[0].id, "EPIC_100_PUB");
assert.equal(snap.epics[0].cards.length, 2, "private and malformed cards excluded");
assert.equal(snap.privacy.excludedEpics, 1);
assert.equal(snap.privacy.excludedCards, 2, "1 local_private + 1 malformed card excluded fail-closed");
assert.equal(snap.privacy.excludedMessages, 1);
assert.equal(snap.privacy.excludedRaces, 3, "explicit private + private-epic + private-card races excluded");
assert.ok(!snap.races.some((r) => r.raceId === "race-explicit-priv"));
assert.ok(!snap.races.some((r) => r.raceId === "race-secret-01"));
assert.ok(!snap.races.some((r) => r.raceId === "race-privcard-02"));
assert.equal(snap.races.length, 1);
assert.equal(snap.races[0].slots[0].verifyState, "verified");
assert.ok(snap.races.some((r) => r.raceId === {json.dumps(race_id)}));
const snapStr = JSON.stringify(snap);
assert.ok(!snapStr.includes("SECRET_CARD_TITLE"));
assert.ok(!snapStr.includes("SECRET_EPIC_TITLE"));
assert.ok(!snapStr.includes("SECRET_BOARD_MESSAGE_DO_NOT_LEAK"));
assert.ok(!snapStr.includes("ghp_1234567890abcdefghijklmnop123456"), "secret token must be redacted");
assert.equal(snap.paneMetaById["pane-1"].cardId, "S1-01");
assert.equal(snap.cardToTerminal["S1-01"], "term-fast");
assert.deepEqual(snap.agentOrder, ["term-fast", "term-idle"]);

// Inspector PRIV-06 redaction on private card AND card inside private epic
const privInsp = await data.loadInspectorTarget(
  {{ kind: "card_path", path: {json.dumps((repo / "specs/EPIC_100_PUB/_cns/work/S1-PRIV.md").as_posix())} }},
  {json.dumps(repo.as_posix())},
);
assert.equal(privInsp.kind, "private_redacted");
const privEpicCardInsp = await data.loadInspectorTarget(
  {{ kind: "card_path", path: {json.dumps((repo / "specs/EPIC_900_PRV/_cns/work/P1-01.md").as_posix())} }},
  {json.dumps(repo.as_posix())},
);
assert.equal(privEpicCardInsp.kind, "private_redacted", "card inside private epic must be withheld");
assert.equal(data.isPrivateEntry({{ visibility: "repo_private" }}), true);
assert.equal(data.isPrivateEntry({{ scope_id: "internal" }}), true);
assert.equal(data.isPrivateEntry({{ visibility: "public", scope: "Plain English charter text" }}), false);

// >20 epics regression: active epic & private epic beyond alphabetical #20 must still be indexed
const bigRepo = {json.dumps(repo.as_posix())} + "_many";
const bigSpecs = `${{bigRepo}}/specs`;
state.dirs[bigSpecs] = [];
for (let i = 1; i <= 24; i += 1) {{
  const eid = `EPIC_${{String(i).padStart(3, "0")}}_OLD`;
  state.dirs[bigSpecs].push(eid);
  state.vfs[`${{bigSpecs}}/${{eid}}/_cns/EPIC.md`] = `---\\nid: ${{eid}}\\ntitle: "Old ${{i}}"\\nstatus: complete\\n---\\n`;
  state.dirs[`${{bigSpecs}}/${{eid}}/_cns/work`] = [];
}}
state.dirs[bigSpecs].push("EPIC_075_ACT", "EPIC_999_PRV");
state.vfs[`${{bigSpecs}}/EPIC_075_ACT/_cns/EPIC.md`] = "---\\nid: EPIC_075_ACT\\ntitle: Active\\nstatus: active\\n---\\n";
state.dirs[`${{bigSpecs}}/EPIC_075_ACT/_cns/work`] = [];
state.vfs[`${{bigSpecs}}/EPIC_999_PRV/_cns/EPIC.md`] = "---\\nid: EPIC_999_PRV\\ntitle: Secret\\nstatus: active\\nvisibility: private\\n---\\n";
state.vfs[`${{bigRepo}}/.cns-board/messages.jsonl`] = JSON.stringify({{ seq: 1, epic: "EPIC_999_PRV", message: "LEAK_BEYOND_20" }}) + "\\n";
const bigSnap = await data.loadWorkspaceSnapshot(bigRepo);
assert.equal(bigSnap.epics[0].id, "EPIC_075_ACT", "active epic must sort first beyond 20 complete epics");
assert.equal(bigSnap.privacy.excludedEpics, 1);
assert.equal(bigSnap.privacy.excludedMessages, 1);
assert.ok(!JSON.stringify(bigSnap).includes("LEAK_BEYOND_20"));

// 2. link.js positive & negative cases
assert.equal(await link.handleLink({{ link: {{ kind: "url", url: "cns+repo://demo/specs/EPIC_100_PUB/_cns/work/S1-01.md" }}, source: {{ cwd: {json.dumps(repo.as_posix())} }} }}), "handled");
assert.equal(await link.handleLink({{ link: {{ kind: "file", path: "specs/EPIC_100_PUB/_cns/work/S1-01.md" }}, source: {{ cwd: {json.dumps(repo.as_posix())} }} }}), "handled");
assert.equal(await link.handleLink({{ link: {{ kind: "file", path: "specs/EPIC_100_PUB/_eos/work/S1-01.md" }}, source: {{ cwd: {json.dumps(repo.as_posix())} }} }}), "handled");
assert.equal(await link.handleLink({{ link: {{ kind: "file", path: ".cns-board/messages.jsonl" }}, source: {{ cwd: {json.dumps(repo.as_posix())} }} }}), "handled");
assert.equal(state.overlays.length, 4);
assert.equal(await link.handleLink({{ link: {{ kind: "url", url: "https://example.com" }} }}), "pass");
assert.equal(await link.handleLink({{ link: {{ kind: "file", path: "README.md" }} }}), "pass");
assert.equal(await link.handleLink(null), "pass");
assert.equal(await link.handleLink({{}}), "pass");

// 3. main.js checking() guard -> zero side effects
state.checking = true;
state.execCalls.length = 0;
state.hcCalls.length = 0;
state.watchHandles.length = 0;
const chkView = new SwarmCnsView();
chkView.init({{ role: "panel" }});
assert.equal(state.execCalls.length, 0);
assert.equal(state.hcCalls.length, 0);
assert.equal(state.watchHandles.length, 0);
await chkView.close();
state.checking = false;

// 4. main.js hidden-window pause/resume
state.visible = false;
const hidView = new SwarmCnsView();
hidView.init({{ role: "panel" }});
assert.equal(hidView._pausedHidden, true);
assert.equal(state.watchHandles.length, 0);
state.visible = true;
hidView.render();
await hidView._refreshPromise;
assert.equal(hidView._pausedHidden, false);
assert.ok(state.watchHandles.length >= 3, "FolderWatch should resume when visible");
await hidView.close();
assert.ok(state.watchHandles.every((h) => h.cancelled), "close() must cancel all FolderWatch handles");

// 5. main.js panel (4 tabs), header, pane, overlay + hc actions + setAgentOrder
state.watchHandles.length = 0;
state.hcCalls.length = 0;
state.agentOrders.length = 0;
const panel = new SwarmCnsView();
state.props = {{ role: "panel", tab: "epics" }};
panel.init({{ role: "panel", tab: "epics" }});
await panel._refreshPromise;
assert.deepEqual(state.agentOrders[0], ["term-fast", "term-idle"]);
for (const tab of ["epics", "races", "board", "fleet"]) {{
  panel.selectTab(tab);
  const tree = panel.render();
  const txt = collectText(tree).join(" ");
  assert.ok(txt.length > 0, `tab ${{tab}} should render non-empty text`);
}}
// header, pane, overlay roles
state.props = {{ role: "header" }};
assert.ok(collectText(panel.render()).join(" ").includes("demo"));
state.props = {{ role: "pane", pane: "pane-1" }};
const paneTxt = collectText(panel.render()).join(" ");
assert.ok(paneTxt.includes("S1-01") && paneTxt.includes("4100"));
state.props = {{ role: "overlay", overlay: "ov-1" }};
assert.ok(collectText(panel.render()).join(" ").length > 0);

// hc actions
await panel.focusTerminal("term-fast");
await panel.relayBoardMessage(snap.board.messages[0]);
await panel.compareRace(snap.races[0]);
await panel.tagTerminal(snap.fleet[1]);
const sent = state.hcCalls.find((c) => c[0] === "send");
assert.ok(sent, "relayBoardMessage must call hc send");
assert.ok(!sent[2].includes("ghp_1234567890abcdefghijklmnop123456"), "relay must redact secrets");
assert.ok(state.hcCalls.some((c) => c[0] === "focus" && c[1] === "term-fast"));
assert.ok(state.hcCalls.some((c) => c[0] === "run" && c.includes("compare")));
assert.ok(state.hcCalls.some((c) => c[0] === "label" && c[1] === "term-idle"));
panel.closeSelfOverlay();
assert.ok(state.closedOverlays.includes("ov-1"));

await panel.close();
assert.ok(state.watchHandles.every((h) => h.cancelled));
console.log("JS_HARNESS_OK");
""",
        encoding="utf-8",
    )

    proc = subprocess.run([NODE_BIN, str(harness)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "JS_HARNESS_OK" in proc.stdout


# ---------------------------------------------------------------------------
# 3. hc-cns-bridge.py: OSC 7577, OSC 7501, Mock hc & PRIV-06 Snapshot
# ---------------------------------------------------------------------------


def test_osc7577_protocol_rs_vectors_and_negative_cases() -> None:
    bridge = _load_bridge_module()
    token = "test-secret-token-7577"
    epoch = 1767052800

    # Exact protocol.rs style vectors: nvim, lazygit, resume-wrap, clear=1
    vectors = [
        (4242, ["nvim", "src/main.rs"], "/tmp/project"),
        (5150, ["lazygit"], "/tmp/project"),
        (6000, ["/usr/bin/env", "cns", "top", "--refresh", "2"], "/Users/demo/repo"),
    ]
    for pid, argv, cwd in vectors:
        expected = _manual_osc7577_set(pid, epoch, argv, token, cwd=cwd)
        actual = bridge.build_osc7577_set_frame(pid=pid, epoch=epoch, argv=argv, token=token, cwd=cwd)
        assert actual == expected
        # Exact ±60s boundary accepted
        for delta in (-60, 0, 60):
            ver = bridge.verify_osc7577_frame(actual, token=token, now=epoch + delta)
            assert ver == {"ok": True, "action": "set", "pid": pid, "time": epoch, "argv": argv, "cwd": cwd}
        # ±61s boundary rejected
        for delta in (-61, 61):
            with pytest.raises(bridge.BridgeError, match="window"):
                bridge.verify_osc7577_frame(actual, token=token, now=epoch + delta)

    # Clear vector
    expected_clear = _manual_osc7577_clear(4242, epoch, token)
    actual_clear = bridge.build_osc7577_clear_frame(pid=4242, epoch=epoch, token=token)
    assert actual_clear == expected_clear
    assert bridge.verify_osc7577_frame(actual_clear, token=token, now=epoch) == {
        "ok": True,
        "action": "clear",
        "pid": 4242,
        "time": epoch,
    }

    # Wrong token / bad MAC
    with pytest.raises(bridge.BridgeError, match="MAC"):
        bridge.verify_osc7577_frame(actual_clear, token="wrong-token", now=epoch)

    # Malformed payloads & protocol invariants
    b64_ok = base64.b64encode(b"nvim").decode("ascii")
    bad_frames = [
        "not-an-osc-frame",
        f"\x1b]7577;pid=1:time={epoch}:argv={b64_ok}",  # missing ST
        f"\x1b]7577;pid=1:time={epoch}:argv={b64_ok}:mac={'A' * 64}\x1b\\",  # uppercase MAC
    ]
    for bf in bad_frames:
        with pytest.raises(bridge.BridgeError):
            bridge.verify_osc7577_frame(bf, token=token, now=epoch)

    # Signed malformed bodies (pass MAC, fail semantic/canonical checks)
    def _sign_raw(body: str) -> str:
        mac = hashlib.sha256(f"{body}:{token}".encode("utf-8")).hexdigest()
        return f"\x1b]7577;{body}:mac={mac}\x1b\\"

    dup_body = f"pid=1:pid=2:time={epoch}:clear=1"
    clear_with_argv = f"pid=1:time={epoch}:clear=1:argv={b64_ok}"
    clear_zero = f"pid=1:time={epoch}:clear=0"
    rel_cwd = f"pid=1:time={epoch}:argv={b64_ok}:cwd={base64.b64encode(b'rel/dir').decode('ascii')}"
    dash_argv0 = f"pid=1:time={epoch}:argv={base64.b64encode(b'-rf').decode('ascii')}"
    slash_argv0 = f"pid=1:time={epoch}:argv={base64.b64encode(b'bin/nvim').decode('ascii')}"
    b64_bad_ctrl = base64.b64encode(b"bad\x07").decode("ascii")
    ctrl_arg = f"pid=1:time={epoch}:argv={b64_ok},{b64_bad_ctrl}"
    non_canonical_b64 = f"pid=1:time={epoch}:argv={base64.b64encode(b'a').decode('ascii')[:-1]}B"
    for raw_body in (dup_body, clear_with_argv, clear_zero, rel_cwd, dash_argv0, slash_argv0, ctrl_arg, non_canonical_b64):
        with pytest.raises(bridge.BridgeError):
            bridge.verify_osc7577_frame(_sign_raw(raw_body), token=token, now=epoch)

    # >64 args cap
    with pytest.raises(bridge.BridgeError, match="64"):
        bridge.build_osc7577_set_frame(pid=1, epoch=epoch, argv=["echo"] * 65, token=token)

    # >8192 byte cap
    with pytest.raises(bridge.BridgeError, match="8192"):
        bridge.build_osc7577_set_frame(pid=1, epoch=epoch, argv=["echo", "x" * 7000], token=token)


def test_osc7577_cli_token_unset_and_osc7501_encoding() -> None:
    env_no_tok = {k: v for k, v in os.environ.items() if k != "OSC7577_TOKEN"}

    # Unset token is a clean no-op unless --strict
    noop = subprocess.run(
        [sys.executable, str(BRIDGE_SCRIPT), "osc7577-emit", "--", "nvim"],
        env=env_no_tok,
        capture_output=True,
        text=True,
        check=True,
    )
    assert noop.stdout == ""
    assert "unset" in noop.stderr.lower()

    strict = subprocess.run(
        [sys.executable, str(BRIDGE_SCRIPT), "osc7577-emit", "--strict", "--", "nvim"],
        env=env_no_tok,
        capture_output=True,
        text=True,
        check=False,
    )
    assert strict.returncode == 2

    # OSC 7501 encoding
    bridge = _load_bridge_module()
    frame = bridge.build_osc7501_frame(
        state="blocked",
        status_id="S1-01",
        kind="question",
        progress=42,
        app="swarmcns",
        title="Verify",
        msg="Proceed?",
    )
    assert frame.startswith("\x1b]7501;") and frame.endswith("\x1b\\")
    b64_title = base64.b64encode(b"Verify").decode("ascii")
    b64_msg = base64.b64encode(b"Proceed?").decode("ascii")
    assert "state=blocked" in frame
    assert "id=S1-01" in frame
    assert "kind=question" in frame
    assert "progress=42" in frame
    assert "app=swarmcns" in frame
    assert f"title={b64_title}" in frame
    assert f"msg={b64_msg}" in frame

    with pytest.raises(bridge.BridgeError):
        bridge.build_osc7501_frame(state="unknown")
    with pytest.raises(bridge.BridgeError):
        bridge.build_osc7501_frame(state="working", progress=101)
    with pytest.raises(bridge.BridgeError):
        bridge.build_osc7501_frame(state="blocked", kind="invalid")


def test_hc_bridge_orchestration_and_priv06_snapshot(tmp_path: Path) -> None:
    repo, race_id, wt_fast, wt_safe = _init_sample_repo(tmp_path)
    terminals = [
        {
            "addr": "term-fast",
            "name": "worker-fast",
            "cwd": str(wt_fast),
            "status": "working",
            "labels": {"cns.epic": "EPIC_100_PUB", "cns.card": "S1-01"},
        },
        {
            "addr": "term-blocked",
            "name": "worker-blocked",
            "cwd": str(wt_safe),
            "status": "blocked",
            "labels": {"cns.epic": "EPIC_100_PUB", "cns.card": "S1-02"},
        },
    ]
    hc_bin, log_path = _write_mock_hc(tmp_path, terminals)

    env = dict(os.environ)
    env["HC_TERMINAL_ID"] = "term-parent-9"

    # spawn-worker
    sp = subprocess.run(
        [
            sys.executable,
            str(BRIDGE_SCRIPT),
            "spawn-worker",
            "--epic",
            "EPIC_100_PUB",
            "--card",
            "S1-01",
            "--cwd",
            str(wt_fast),
            "--port-base",
            "4100",
            "--hc-bin",
            str(hc_bin),
            "--",
            "sh",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    sp_data = json.loads(sp.stdout)
    assert sp_data["ok"] is True
    assert "cns.parent=term-parent-9" in sp_data["cmd"]
    assert "cns.port_base=4100" in sp_data["cmd"]
    assert "CNS_WORKTREE_PORT_BASE=4100" in sp_data["cmd"]

    # launch-race
    lr = subprocess.run(
        [
            sys.executable,
            str(BRIDGE_SCRIPT),
            "launch-race",
            "--repo",
            str(repo),
            "--race-id",
            race_id,
            "--hc-bin",
            str(hc_bin),
            "--",
            "sh",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    lr_data = json.loads(lr.stdout)
    assert lr_data["ok"] is True and len(lr_data["launched"]) == 2
    assert "hc send term-parent-9" in lr_data["callback_instruction"]

    # relay-board: skips blocked terminal by default, excludes private messages, and redacts secrets
    rb = subprocess.run(
        [
            sys.executable,
            str(BRIDGE_SCRIPT),
            "relay-board",
            "--repo",
            str(repo),
            "--hc-bin",
            str(hc_bin),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    rb_data = json.loads(rb.stdout)
    assert rb_data["ok"] is True
    assert rb_data["excluded_private_messages"] == 1
    assert rb_data["messages_selected"] == 2
    assert all("SECRET_BOARD_MESSAGE" not in d["notice"] for d in rb_data["delivered"])
    assert all("ghp_1234567890abcdefghijklmnop123456" not in d["notice"] for d in rb_data["delivered"])
    assert any("[REDACTED]" in d["notice"] for d in rb_data["delivered"])
    assert any(s["target"] == "term-blocked" and s["reason"] == "terminal_blocked" for s in rb_data["skipped"])

    # launch-race refuses private race manifest without --include-private
    lr_priv = subprocess.run(
        [
            sys.executable,
            str(BRIDGE_SCRIPT),
            "launch-race",
            "--repo",
            str(repo),
            "--race-id",
            "race-secret-01",
            "--hc-bin",
            str(hc_bin),
            "--",
            "sh",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert lr_priv.returncode == 1
    assert "PRIV-06" in lr_priv.stderr

    # relay-board --force delivers to blocked terminal too
    rb_force = subprocess.run(
        [
            sys.executable,
            str(BRIDGE_SCRIPT),
            "relay-board",
            "--repo",
            str(repo),
            "--since",
            "2",
            "--force",
            "--hc-bin",
            str(hc_bin),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    rb_force_data = json.loads(rb_force.stdout)
    assert rb_force_data["skipped"] == []
    assert any(d["target"] == "term-blocked" for d in rb_force_data["delivered"])

    # sync-labels applies missing race/port labels
    sl = subprocess.run(
        [
            sys.executable,
            str(BRIDGE_SCRIPT),
            "sync-labels",
            "--repo",
            str(repo),
            "--hc-bin",
            str(hc_bin),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    sl_data = json.loads(sl.stdout)
    assert sl_data["ok"] is True and len(sl_data["updates"]) == 2
    assert any(c[0] == "label" and c[1] == "term-fast" for c in _read_hc_calls(log_path))

    # snapshot PRIV-06 default filtering vs --include-private (including descriptive EPIC.md `scope:` & malformed card)
    (repo / "specs" / "EPIC_100_PUB" / "_cns" / "EPIC.md").write_text(
        '---\nid: EPIC_100_PUB\ntitle: "Public Feature"\nstatus: active\nscope: "Descriptive charter summary (not a privacy scope_id)"\n---\n',
        encoding="utf-8",
    )
    sn = subprocess.run(
        [
            sys.executable,
            str(BRIDGE_SCRIPT),
            "snapshot",
            "--repo",
            str(repo),
            "--hc-bin",
            str(hc_bin),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    sn_data = json.loads(sn.stdout)
    assert sn_data["privacy"]["priv06_enforced"] is True
    assert len(sn_data["epics"]) == 1 and sn_data["epics"][0]["id"] == "EPIC_100_PUB"
    assert sn_data["privacy"]["excluded_private_epics"] == 1
    assert sn_data["privacy"]["excluded_private_cards"] == 2
    assert sn_data["privacy"]["excluded_private_races"] == 3
    assert sn_data["privacy"]["excluded_private_messages"] == 1
    sn_blob = json.dumps(sn_data)
    for leak in (
        "SECRET_EPIC_TITLE",
        "SECRET_CARD_TITLE",
        "SECRET_PRIVATE_CARD",
        "SECRET_BOARD_MESSAGE_DO_NOT_LEAK",
        "ghp_1234567890abcdefghijklmnop123456",
        "S1-BAD",
    ):
        assert leak not in sn_blob

    sn_priv = subprocess.run(
        [
            sys.executable,
            str(BRIDGE_SCRIPT),
            "snapshot",
            "--repo",
            str(repo),
            "--include-private",
            "--hc-bin",
            str(hc_bin),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    sn_priv_data = json.loads(sn_priv.stdout)
    assert sn_priv_data["privacy"]["priv06_enforced"] is False
    assert len(sn_priv_data["epics"]) == 2
    assert len(sn_priv_data["races"]) == 4


def test_cns_osc7577_and_cns_top_wrappers(tmp_path: Path) -> None:
    fake_cns = tmp_path / "fake-cns"
    fake_cns.write_text("#!/usr/bin/env sh\nprintf 'TOP_RAN:%s\\n' \"$*\"\n", encoding="utf-8")
    fake_cns.chmod(0o755)
    repo = tmp_path / "repo"
    repo.mkdir()

    token = "wrap-token-123"
    base_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "CNS_BIN": str(fake_cns),
        "CNS_REPO_ROOT": str(repo),
        "PYTHON_BIN": sys.executable,
    }

    # cns-osc7577.sh emit -> verify round-trip + clear
    env_tok = {**base_env, "OSC7577_TOKEN": token}
    emitted = subprocess.run(
        ["sh", str(SCRIPTS_DIR / "cns-osc7577.sh"), "emit", "--cwd", str(repo), "--", "nvim", "README.md"],
        env=env_tok,
        capture_output=True,
        text=True,
        check=True,
    )
    assert emitted.stdout.startswith("\x1b]7577;") and emitted.stdout.endswith("\x1b\\")
    verified = subprocess.run(
        ["sh", str(SCRIPTS_DIR / "cns-osc7577.sh"), "verify"],
        input=emitted.stdout,
        env=env_tok,
        capture_output=True,
        text=True,
        check=True,
    )
    vdata = json.loads(verified.stdout)
    assert vdata["ok"] is True and vdata["action"] == "set" and vdata["argv"] == ["nvim", "README.md"]

    cleared = subprocess.run(
        ["sh", str(SCRIPTS_DIR / "cns-osc7577.sh"), "clear"],
        env=env_tok,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "clear=1" in cleared.stdout

    # cns-top.sh without OSC7577_TOKEN -> no OSC 7577 frame
    top_plain = subprocess.run(
        ["sh", str(SCRIPTS_DIR / "cns-top.sh"), "--once"],
        env=base_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "\x1b]7577;" not in top_plain.stdout
    assert "TOP_RAN:top --once" in top_plain.stdout

    # cns-top.sh with OSC7577_TOKEN -> emits OSC 7577 frame then runs cns top
    top_tok = subprocess.run(
        ["sh", str(SCRIPTS_DIR / "cns-top.sh"), "--once"],
        env=env_tok,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "\x1b]7577;" in top_tok.stdout
    assert "TOP_RAN:top --once" in top_tok.stdout


# ---------------------------------------------------------------------------
# 4. install-herdr-v2.sh Lifecycle & install_plugin.py .py +x Mode Check
# ---------------------------------------------------------------------------


def test_install_herdr_v2_lifecycle(tmp_path: Path) -> None:
    app_home = tmp_path / "herdr-app"
    core_home = tmp_path / "herdr-core"

    # --dry-run writes nothing
    dry = subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app_home), "--core-home", str(core_home), "--dry-run"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "DRY-RUN:" in dry.stdout
    assert not app_home.exists() and not core_home.exists()

    # Fresh install writes mod, layout, and templates
    subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app_home), "--core-home", str(core_home)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert (app_home / "mods" / "swarmcns" / "main.js").is_file()
    assert (app_home / "layouts" / "swarmcns.json").is_file()
    assert (core_home / "templates" / "cns-worker.md").is_file()
    assert (core_home / "templates" / "cns-verifier.md").is_file()
    installed_core_bridge = core_home / "scripts" / "hc-cns-bridge.py"
    assert installed_core_bridge.is_file()
    assert bool(installed_core_bridge.stat().st_mode & stat.S_IXUSR)

    # Refuses overwrite without --upgrade
    refused = subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app_home), "--core-home", str(core_home)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert refused.returncode == 1
    assert "--upgrade" in refused.stderr

    # --check passes cleanly
    subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app_home), "--core-home", str(core_home), "--check"],
        capture_output=True,
        text=True,
        check=True,
    )

    # Symlink drift detected & replaced safely (without clobbering symlink target) by --upgrade
    ext_target = tmp_path / "external-canary.txt"
    ext_target.write_text("DO_NOT_OVERWRITE\n", encoding="utf-8")
    layout_dst = app_home / "layouts" / "swarmcns.json"
    layout_dst.unlink()
    layout_dst.symlink_to(ext_target)
    sym_chk = subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app_home), "--core-home", str(core_home), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert sym_chk.returncode == 1
    assert "SYMLINK:" in sym_chk.stdout
    subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app_home), "--core-home", str(core_home), "--upgrade"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert not layout_dst.is_symlink()
    assert ext_target.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE\n"

    # Drift detection
    layout_dst.write_text('{"drifted": true}\n', encoding="utf-8")
    drifted = subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app_home), "--core-home", str(core_home), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert drifted.returncode == 1
    assert "DRIFT:" in drifted.stdout

    # --upgrade restores parity
    subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app_home), "--core-home", str(core_home), "--upgrade"],
        capture_output=True,
        text=True,
        check=True,
    )
    subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app_home), "--core-home", str(core_home), "--check"],
        capture_output=True,
        text=True,
        check=True,
    )

    # --skip-templates skips core_home
    app2 = tmp_path / "herdr-app-2"
    core2 = tmp_path / "herdr-core-2"
    subprocess.run(
        ["sh", str(INSTALL_V2_SCRIPT), "--app-home", str(app2), "--core-home", str(core2), "--skip-templates"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert (app2 / "mods" / "swarmcns" / "mod.json").is_file()
    assert not core2.exists()


def test_install_plugin_herdr_preserves_py_exec_and_detects_mode_drift(tmp_path: Path) -> None:
    prefix = tmp_path / "herdr-cfg"
    cns_home = tmp_path / "cns-home"

    inst = subprocess.run(
        [
            sys.executable,
            str(INSTALL_PLUGIN_SCRIPT),
            "--target",
            "herdr",
            "--prefix",
            str(prefix),
            "--cns-home",
            str(cns_home),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(inst.stdout)
    assert data["ok"] is True
    installed_bridge = Path(data["install_dir"]) / "scripts" / "hc-cns-bridge.py"
    assert installed_bridge.is_file()
    assert bool(installed_bridge.stat().st_mode & stat.S_IXUSR), "hc-cns-bridge.py must stay executable"

    # Strip +x and verify --check detects mode_mismatch
    installed_bridge.chmod(0o644)
    chk = subprocess.run(
        [
            sys.executable,
            str(INSTALL_PLUGIN_SCRIPT),
            "--target",
            "herdr",
            "--prefix",
            str(prefix),
            "--cns-home",
            str(cns_home),
            "--check",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert chk.returncode == 1
    chk_data = json.loads(chk.stdout)
    assert str(installed_bridge) in chk_data["mode_mismatch"]


def test_install_plugin_all_upgrade_includes_herdr(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    herdr_prefix = fake_home / ".config" / "herdr"
    cns_home = tmp_path / "cns-home"

    inst = subprocess.run(
        [
            sys.executable,
            str(INSTALL_PLUGIN_SCRIPT),
            "--target",
            "herdr",
            "--prefix",
            str(herdr_prefix),
            "--cns-home",
            str(cns_home),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(inst.stdout)["ok"] is True

    upg = subprocess.run(
        [
            sys.executable,
            str(INSTALL_PLUGIN_SCRIPT),
            "--target",
            "all",
            "--home-dir",
            str(fake_home),
            "--cns-home",
            str(cns_home),
            "--upgrade",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    upg_data = json.loads(upg.stdout)
    assert upg_data["ok"] is True
    assert "herdr" in upg_data["targets"]

