"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.15.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Plugin SPI v1.3: Standing Streams, External Event Triggers, DMZ Inbound Webhooks & Compacted Promotion",
    "highlights": [
        "Config-Aware Standing Streams & Compacted Promotion: cns gc --shipped honors stream_kind: standing_stream in config with validated optional window_budgets metadata, and cns promote --allow-active --compact-source promotes active cards with append-only _cns/promoted_ledger.jsonl provenance and zero file deletions.",
        "wake_on.external_event & $0 Reflex Wiring (Lean 4 #113): wake todo/blocked/deferred cards deterministically when either snoozed_until expires or matching external_event tokens arrive (mode: any/all) with zero new card status enums and zero LLM wake budget consumption.",
        "Dedicated DMZ Inbound Webhook SPI v1.3 (Lean 4 #114): EXTENSION_API_VERSION = '1.3' adds register_inbound_webhook_handlers (framework/cns_inbound_hooks.py, zero network imports, constant-time HMAC-SHA256, trusted-handler replay dedup, <untrusted_external> fencing, and batched CAS transitions under epic_lock).",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
