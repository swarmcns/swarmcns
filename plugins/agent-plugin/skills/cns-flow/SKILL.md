---
name: cns-flow
description: Preview and apply opt-in composable & bounded-recursive SwarmCNS workflows (combining objectives, teams, panels, blueprints, and loops).
license: Apache-2.0
---

# /cns-flow — Composable & Bounded-Recursive SwarmCNS Workflows

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Optional power tool for previewing and applying pure-YAML composable workflows (never required in lightweight/simple SwarmCNS mode).

## 1. Discover & Preview a Workflow (`$0`, Read-Only)

List built-in and repo-local composable workflows and blueprints (substitute `framework/epic.py` inside the SwarmCNS source repo):
```sh
cns workflow list
cns workflow plan <workflow-slug> --var topic="<topic>"
```

## 2. Built-In Starter Workflows & Named Teams (100% Opt-In)

- **`research-to-spec`:** Composes `breakthrough-discovery` -> `dialectical-panel` -> spec lock + `plan_gate`.
- **`full-sdlc-delivery`:** Composes `product-onramp` -> `rigorous-design-loop` -> hardened delivery + `docs_sync` + `qa_gate`.
- **`iterative-refinement-loop`:** Bounded `loop:` (`max_iterations: 3`, `evaluator-optimizer`, `on_stall: dialectical-panel`).
- **`design-to-delivery`:** Composes `design-direction-sprint` (precedent + IA audit, offline direction portfolio, owner pick, app-wide spine) -> `rigorous-design-loop` -> `cross-seam-hunt` -> owner delivery sign-off (`design_studio` team).
- **Named Teams:** Optionally pair workflows or steps with reusable rosters (`core_delivery`, `research_lab`, `product_discovery`, `program_governance`, `design_studio`) via `cns teams list`.

## 3. Apply Atomically Under `epic_lock`

Dry-run first, then apply to materialize compliant DAG-wired cards:
```sh
cns workflow apply <workflow-slug> --epic <EPIC_DIR> --var topic="<topic>" --dry-run
cns workflow apply <workflow-slug> --epic <EPIC_DIR> --var topic="<topic>"
```
Every nested `include_workflow:` is cycle-checked and bounded (`max_depth <= 6`, `<= 40` cards, `loop.max_iterations <= 10`).
