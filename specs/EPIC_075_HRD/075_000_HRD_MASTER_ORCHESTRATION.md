# 075_000_HRD — Herdr v2 Native Mod, Layout, Link Handler & HC Protocol Bridge (Master Orchestration)

## Goal

Promote `INB-20261230-003` into `EPIC_075_HRD` and upgrade `plugins/herdr-swarmcns/` (`Apache-2.0`, mirrored to `swarmcns/herdr-swarmcns`) from thin CLI shell wrappers into a substantive, standalone **Herdr v2** integration (`herdr-app` GPUI-Kit mod, cockpit layout, terminal link handler, keymap, recipe, `herdr-core` `hc` protocol bridge with `OSC 7501`/`OSC 7577`, and agent templates) that satisfies `yigitkonur/awesome-herdr` `AGENTS.md` §§3 and 7 while remaining 100% backwards-compatible with existing `scripts/install_plugin.py --target herdr` and `tests/test_herdr_ecosystem_v290.py` contracts.

## Child Specifications

- [075_001_HRD_NATIVE_MOD_AND_HC_BRIDGE.md](075_001_HRD_NATIVE_MOD_AND_HC_BRIDGE.md) — Complete technical design grounded in upstream `herdrdev/herdr-app` (`defaults/AGENTS.md`, `defaults/herdr.d.ts`, `herdrdev/herdr-layout-examples/board`) and `herdrdev/herdr-core` (`crates/herdr-core/src/resume/protocol.rs`, `docs/commands.md`, `docs/templates.md`).

## Execution Topology & DAG

| Card | Stage | Lane | Scope | Depends On |
| :--- | :--- | :--- | :--- | :--- |
| `S1-01` | `S1` | `native-mod` | Promoted from `INB-20261230-003`: Native `herdr-app` mod (`mods/swarmcns/{mod.json,main.js,data.js,ui.js,link.js,icon.svg,preview.svg}`), `layouts/swarmcns.json`, `keys.json`, and `RECIPE.md` | — |
| `S1-02` | `S1` | `core-bridge` | Native `herdr-core` (`hc`) protocol bridge (`scripts/hc-cns-bridge.py`), `OSC 7501`/`OSC 7577` hooks, `cns-hc-*.sh` wrappers, `templates/cns-{worker,verifier}.md`, `scripts/install-herdr-v2.sh`, `herdr-plugin.toml` refresh, and `scripts/install_plugin.py` `.py` mode parity | — |
| `S2-01` | `S2` | `qa-docs` | Rewrite `plugins/herdr-swarmcns/{README.md,SKILL.md}`, update `docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md` and `examples/integrations/herdr-with-swarmcns.md`, and build comprehensive offline unit/integration + Node ESM behavioral test suite (`tests/test_herdr_v2_native_mod.py`) | `S1-01`, `S1-02` |
| `S3-01` | `S3` | `release-gate` | Cold Cross-Model `@verifier` (`0 P0/P1/P2`), `swarmcns/herdr-swarmcns` mirror sync prep, `yigitkonur/awesome-herdr` PR draft (owner approval required; no external PR opened), `specs/CNS_HOME.md` sync, `ship-check --strict`, scoped local commit, and release handoff | `S2-01` |

## Standing Invariants

1. **Apache-2.0 Edge Cleanliness:** Every file under `plugins/herdr-swarmcns/` is Apache-2.0 licensed (`plugins/herdr-swarmcns/LICENSE` byte-identical to `plugins/LICENSE`), zero private paths/IDs/PII (`PRIV-06`), zero proprietary/internal references.
2. **Backwards Compatibility:** `herdr-plugin.toml` preserves `id = "swarmcns.cns"`, `version = CNS_VERSION` (`2.16.1`), `min_herdr_version = "0.7.4"`, `platforms = ["macos", "linux"]`, and its 5 workspace/pane actions; `scripts/install_plugin.py` preserves `len(VALID_TARGETS) == 10` and passes all existing `tests/test_herdr_ecosystem_v290.py` and `tests/test_v290_surfaces.py` assertions.
3. **Zero Unstable Herdr v1 APIs:** None of the scripts contain forbidden legacy v1 phrases (`agent start`, `agent prompt`, `herdr agent`).
4. **No External Mutations Without Approval:** Do NOT open external PRs on `yigitkonur/awesome-herdr` or push `swarmcns/swarmcns` `main` (local `565e211d` sits ahead of `origin/main` and `push_policy: no_push`). Prepare the mirror sync command and PR draft cleanly for Project Owner approval.
