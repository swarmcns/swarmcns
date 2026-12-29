---
id: 071_000_SPI
epic: EPIC_071_SPI
title: "SwarmCNS Core v2.15.0 Plugin SPI v1.3 — Master Orchestration"
status: active
created: "2026-12-29"
updated: "2026-12-29"
---

# 071_000_SPI — SwarmCNS Core `v2.15.0` Plugin SPI `v1.3` (Evergreen Streams & Inbound Webhooks)

> **1-Sentence Theme:** Extend Fair-Source SwarmCNS Core cleanly (`EXTENSION_API_VERSION = "1.3"`, backwards-compatible with `"1.0"`–`"1.2"`, zero overhead when unused, 100% domain-neutral) with config-aware standing-stream protection + optional window budgets, `wake_on.external_event`, a dedicated DMZ inbound webhook SPI, and active/compacted card promotion with append-only JSONL provenance.

---

## Scope & Strict Boundaries

- **100% Domain-Neutral Fair-Source Core:** Zero SaaS, vertical, or external-product logic in Core code, tests, docs, or Lean models.
- **Zero-Overhead Default:** When unused, existing repos experience `0 ms` overhead and unchanged CLI/MCP/Dashboard/storage behavior.
- **Backwards Compatibility:** `EXTENSION_API_VERSION = "1.3"`, `SUPPORTED_EXTENSION_API_VERSIONS = ("1.0", "1.1", "1.2", "1.3")`. Zero changes to existing card `status` enums (`STATUSES`). Zero raw file deletions (honoring SwarmCNS non-deletion invariants).

---

## Workstream Breakdown

### `S1-01` — Config-Aware `standing_stream` Protection & Optional `window_budgets:` Metadata
- **Owned files:** `framework/cns_gc.py`, `framework/cns_config.py`, `framework/cns_site.py`, `tests/test_v2150_standing_stream_and_budgets.py`.
- Extend `_is_standing_stream_epic()` in `framework/cns_gc.py` to honor `cns/cns_repo_config.yaml` and `cns/cns_local_streams.yaml` stream entries marked `stream_kind: standing_stream` / `standing_stream: true` / `kind: standing_stream` (in addition to existing `EPIC.md` frontmatter and legacy suffixes).
- Add pure-stdlib `parse_window_budgets()` / `validate_window_budgets()` in `framework/cns_config.py` for optional domain-neutral `window_budgets:` metadata (`daily_action_cap`, `replenish_target`, `circuit_breakers`) on standing epics/streams; surface read-only in `framework/cns_site.py` only when present.

### `S1-02` — `wake_on.external_event` Key in `cns_triggers.py` & `cns_reflex.py` + Lean 4 Gate
- **Owned files:** `framework/cns_triggers.py`, `framework/cns_reflex.py`, `formal/lean/CnsFormal/ExternalEventWakeGateMatrix.lean`, `tests/test_v2150_external_event_wake.py`.
- Extend `WAKE_ON_ALLOWED_KEYS` and `WAKE_ON_CONDITION_KEYS` in `framework/cns_triggers.py` with `external_event` (token or list of tokens, strict validation, no new card status enum) alongside `snoozed_until`, waking a sleeping `todo`/`blocked`/`deferred` card deterministically when *either* `snoozed_until` expires *or* a matching `external_event` arrives.
- Add pure finite `evaluate_external_event_wake_gate()` with Lean 4 `decide` proof (`0 sorry`, `0 axiom`) and wire deterministic `$0` matching into `cns_reflex.py`.

### `S1-03` — Dedicated DMZ `register_inbound_webhook_handlers` SPI (`EXTENSION_API_VERSION = "1.3"`) + Lean 4 Gate
- **Owned files:** `framework/cns_extensions.py`, `framework/cns_inbound_hooks.py`, `formal/lean/CnsFormal/InboundWebhookGateMatrix.lean`, `tests/test_v2150_inbound_webhook_spi.py`.
- Bump `EXTENSION_API_VERSION` to `"1.3"`, add `"1.3"` to `SUPPORTED_EXTENSION_API_VERSIONS`, add `"register_inbound_webhook_handlers"` to `VALID_EXTENSION_HOOKS`, and add trusted `load_inbound_webhook_handlers()` discovery.
- Create pure-stdlib `framework/cns_inbound_hooks.py` (strictly separate from loopback `cns_mcp_http.py` and outbound `cns_webhooks.py`, zero network imports): constant-time HMAC-SHA256 verification + replay-window & event-ID dedup, mandatory `<untrusted_external>` fencing, pure finite `evaluate_inbound_webhook_gate()` with Lean 4 `decide` proof (`0 sorry`, `0 axiom`), and batched CAS card transitions under `epic_lock` without starving `cns_reflex.py`'s 5/min LLM wake bucket.

### `S1-04` — `cns promote --allow-active --compact-source` & `_cns/promoted_ledger.jsonl` Provenance
- **Owned files:** `framework/cns_backlog.py`, `framework/cns_card_lifecycle.py`, `framework/epic.py`, `tests/test_v2150_promote_compact_ledger.py`.
- Extend `promote_card()` and `cns promote` CLI with `--allow-active` (allowing `in_progress`/`blocked` cards to promote cleanly across epics while default remains fail-closed to `deferred`/`todo`) and `--compact-source` (appending SHA-256 provenance to `_cns/promoted_ledger.jsonl` and archiving the closed `moved` stub out of `_cns/work/` with zero file deletion so `_cns/work/` stays below epic size warning limits).
- Update `resolve_moved_to()` and `validate()` in `framework/epic.py` and cross-epic backlink resolution in `framework/cns_card_lifecycle.py` to resolve provenance seamlessly across both `_cns/work/` stubs and `_cns/promoted_ledger.jsonl` while honoring `PRIV-06` and `ViewerContext`.

### `S2-01` — Lean 4 Export Wiring, Cross-Seam Integration, Cold `@verifier` & `v2.15.0` Release
- Wire `scripts/export_cns_tables_to_lean.py` and `formal/lean/CnsFormal.lean`, verify `lake --dir formal/lean build` (`0 sorry`, `0 axiom`), update version-pin assertions (`EXTENSION_API_VERSION = "1.3"`), sync docs/architecture/Assistant Knowledge/`docs/i18n/`, run cold cross-model `@verifier` (`0 P0 / 0 P1 / 0 P2`), and ship `v2.15.0` via Release Playbook Gates 0–6 after `v2.14.4` completes.
