---
id: EPIC_059_CLD
title: "Universal Cloud & Remote Agents Pack (Antigravity Remote, Claude Cloud, Codex Cloud, Cursor Cloud, Copilot Agent, Devin & OpenHands)"
status: complete
scope: "Vendor-neutral turnkey SwarmCNS integration for cloud/remote coding agents: dual-mode coordination (Git-native air-gapped fallback + live remote Streamable-HTTP MCP), ephemeral card-scoped TTL cloud_worker MCP tokens (Lean 4 verified), cns cloud init multi-vendor bootstrap generator, PRIV-06-safe cns brief --cloud prompt packets + Dashboard Copy Cloud Prompt button (14 locales), opt-in cloud runner presets with private-card fencing, DOC-24 hygiene check, and Cloud & Remote Agents Handbook."
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: ["execution state: see _cns/STATE.md and the cards in _cns/work/ (open work is not restated here)"]
created: "2026-12-20"
---

# Universal Cloud & Remote Agents Pack (Antigravity Remote, Claude Cloud, Codex Cloud, Cursor Cloud, Copilot Agent, Devin & OpenHands) — Charter

<!-- Front matter above is the SwarmCNS front-matter contract: `epic.py validate` checks it. status: active | complete | superseded | investigation-record. Keep `tracked_by` pointing at `_cns/STATE.md` (or card ids) while the epic has open work, so the work-tracking map never reports it as a dropped ball. Execution progress lives in the cards, not in `open_items`. -->

## Goal and north star

Make SwarmCNS™ a turnkey, vendor-neutral control plane for cloud and remote coding agents across **Google Antigravity Remote Agents**, **Anthropic Claude Code on the Web (`--cloud`)**, **OpenAI Codex Cloud (`--cloud`)**, **Cursor Cloud Agents**, **GitHub Copilot Coding Agent**, **Cognition Devin**, and **OpenHands Cloud** — supporting both **Mode A (Git-native air-gapped execution)** and **Mode B (live least-privilege remote Streamable-HTTP MCP)** with zero secrets committed to Git and zero `local_private` leakage.

## Scope and non-goals

- **In scope:**
  1. `cloud_worker` least-privilege MCP HTTP profile with `--ttl` expiration, mandatory `allowed_scopes` fencing (never `local_private` by default), optional `--bind-epic`/`--bind-card` restriction, and a machine-checked Lean 4 decision matrix (`CloudWorkerTokenGateMatrix.lean`).
  2. Vendor-neutral `cns cloud init|status|verify` scaffolding one shared portable `cns/cloud_setup.sh` plus native provider adapters (Antigravity Remote, Claude Cloud, Codex Cloud, Cursor Cloud `.cursor/environment.json`, GitHub Copilot `.github/workflows/copilot-setup-steps.yml` + MCP JSON, and generic POSIX VMs).
  3. `PRIV-06`-safe `cns brief <CARD_ID> --cloud` (CLI + MCP + 14-locale Dashboard **Copy Cloud Agent Prompt** button), opt-in Autopilot cloud runner presets (`antigravity-remote`, `claude-cloud`, `codex-cloud`, `cursor-cloud`) with hard `local_private` dispatch fencing, Cloud FinOps `execution_env="cloud"` tagging, and `DOC-24` read-only cloud-config secret/hygiene audit.
  4. Updated operational handbook (`docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md`), 14-locale Dashboard UI, 14 `docs/i18n/` front doors, `$0` Assistant, and Release Playbook Gates 0–6.
- **Not in scope:** Vendor-proprietary cloud API billing proxies, auto-provisioning third-party cloud VMs, or bypassing provider auth/sandboxes.
- **Interface with other epics:** Supersedes and expands `internal/private/INBOX/INB-031` (Antigravity Remote Agents) into a full vendor-neutral multi-platform release; builds on `cns_mcp_http.py`, `cns_remote_lease` (`epic.py lease`), `cns_proof.py` (`check-pr`), and Storage Substrate SPI (`v2.6.0`).

## Standing rules

Follow `AGENTS.md` and `docs/RELEASE_PLAYBOOK.md` Gates 0–6: pure Python 3.10+ stdlib + `PyYAML`, 100% vendor-neutral Core, zero raw secrets in generated files, zero `local_private` leakage into cloud prompts or cloud dispatches, Lean 4 `0 sorry` for the `cloud_worker` token gate, 14-locale Dashboard UI parity, and Cold Cross-Model `@verifier` (`0 P0/P1/P2 PASS`).

## Specs

- `059_001_CLD` — [059_001_CLD_UNIVERSAL_CLOUD_REMOTE_AGENTS.md](../059_001_CLD_UNIVERSAL_CLOUD_REMOTE_AGENTS.md)

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
