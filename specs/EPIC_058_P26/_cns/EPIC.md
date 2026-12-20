---
id: EPIC_058_P26
title: "SwarmCNS v2.6.3 Patch — FinOps Subscription Billing Mode & Verify/Cache Polish"
status: complete
scope: "Ship SwarmCNS v2.6.3 with opt-in FinOps subscription billing_mode preset across config/CLI/MCP/14-locale Dashboard UI, self-referential verify receipt owns_paths exclusion (FO-20261220-020), immediate parent_repo streams-settings cache invalidation (FO-20261220-013), and full Gates 0-6 verification & publish."
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: []
created: "2026-12-20"
---

# SwarmCNS v2.6.3 Patch — FinOps Subscription Billing Mode & Verify/Cache Polish — Charter

## Goal and north star

Deliver `SwarmCNS v2.6.3` with an opt-in flat-rate `billing_mode: "subscription"` FinOps preset across config, CLI, MCP, and all 14 Dashboard UI locales (`2,765` keys), self-referential `owns_paths` exclusion in `cns verify` / Skeptic QA / Autopilot (including linked Git worktrees), and instant external `orchestrator.parent_repo` cache invalidation in `/api/streams/settings`.

## Scope and non-goals

- In scope: `finops.billing_mode` (`api` | `subscription`), `card_self_referential_excludes()` in `compute_owned_files_sha256()`, `_parent_repo_configs_lstat_sig()` in `_STREAMS_SETTINGS_CACHE`, 14-locale Dashboard FinOps/Settings UI, 14 packaging manifests & 14 `docs/i18n/` front doors, full Gate 5/5B verification, Cold Cross-Model `@verifier` PASS, and Gate 6 publish.
- Not in scope: Antigravity Remote Agents support (carded separately in `internal/private/INBOX/INB-031` for a subsequent dot release).
- Interface with other epics: none.

## Standing rules

Follow `AGENTS.md` and `docs/RELEASE_PLAYBOOK.md` Gates 0–6 (pure Python stdlib + `PyYAML`, zero hardcoded English in `site_assets`, Cold Cross-Model `@verifier` `0 P0/P1/P2 PASS`, Gate 5 full suite + Gate 5B live Browser QA).

## Specs

Tracked directly in `specs/EPIC_058_P26/_cns/work/{S1-01,S1-02,S2-01,S3-01}.md`.

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
