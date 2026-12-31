"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.17.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Micro-Swarm Bulk Inference, Declarative Communication Topologies, Replica KV Prefix-Cache Affinity, Native Herdr v2 Mod & Inbox/DX Hardening",
    "highlights": [
        "Opt-In Micro-Swarm Bulk Inference & S5 Quarantine (framework/cns_micro_swarm.py, framework/cns_security.py): zero-network default with mandatory $0 dry-run cost estimation, bounded concurrent batches grouped by system prefix, 6 strict JSON-schema primitives, atomic pre-flight worst-case spend reservations, PRIV-06 remote prompt clamping, unconditional <untrusted_micro_swarm> fencing even in solo mode, and full-only ActionPolicy-gated MCP execution (95 tools total; core=20, primitives=7, cloud_worker=14, inbox_only=2 frozen).",
        "Declarative Communication Topologies & Stable Replica Prefix-Cache Affinity (framework/cns_topology.py, framework/cns_replica_router.py, framework/cns_llm_router.py): per-role board/panel/pod access & send/char/model-tier budgets with host-bound sender identity, DNS-rebinding IP pinning, vLLM/SGLang/llama.cpp wire traits, deterministic jump-hash replica pinning with local-only 0o600 private-LAN opt-in, FinOps prefix-cache telemetry, Lean 4 #117-#119 (119 modules / 1,027 public / 1,231 total theorems, 0 sorry), and TLA+ #24-#25 (25 models / 55 configs).",
        "Native Herdr v2 Integration, Progressive Dashboard UI (3,727 keys x 14 locales), 58 Handbooks & Inbox/DX Fixes: native Herdr v2 herdr-app GPUI-Kit mod + cockpit layout + hc OSC 7501/7577 bridge, zero-tab-bloat Dashboard panels, Handbook #57 (Micro-Swarms/Topologies/Cache Affinity) & #58 (Plugin SPI), ProfileDeniedError allowed_profiles hints, solo-TTY owner done-card re-seal fix, install --upgrade ops-card triage, follow-on harvester dedup, and CI timing/ETag stabilization.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
