---
description: Preview and apply opt-in composable & bounded-recursive SwarmCNS workflows (combining objectives, teams, panels, blueprints, and loops).
license: Apache-2.0
---

# /cns-flow — Composable & Bounded-Recursive SwarmCNS Workflows

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Workflow slug, topic, or options (optional): `$ARGUMENTS`

*(100% opt-in — never required in lightweight/simple SwarmCNS mode; substitute `framework/epic.py` inside the SwarmCNS source repo.)*

1. **Discover & preview (`$0`, read-only):**
   ```sh
   cns workflow list
   cns workflow plan <workflow-slug> --var topic="<topic>"
   ```
   Starter workflows: `research-to-spec`, `full-sdlc-delivery`, `iterative-refinement-loop`, `design-to-delivery`. Optional named teams (`core_delivery`, `research_lab`, `product_discovery`, `program_governance`, `design_studio`): `cns teams list`.
2. **Apply atomically under `epic_lock` (cycle-checked, bounded depth/cards/loops):**
   ```sh
   cns workflow apply <workflow-slug> --epic <EPIC_DIR> --var topic="<topic>" --dry-run
   cns workflow apply <workflow-slug> --epic <EPIC_DIR> --var topic="<topic>"
   ```
