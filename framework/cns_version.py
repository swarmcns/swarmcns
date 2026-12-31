"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.18.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Zero-Cost Scale & Workload Advisor, Opt-In Autopilot Micro-Swarm Routing, Neutral Core Plugin SPI v1.4, Hub v1.3 Schema Mirror & Reactive Board Subloop",
    "highlights": [
        "Zero-Cost Scale & Workload Advisor & Opt-In Autopilot Micro-Swarm Routing (framework/cns_scale_advisor.py, framework/cns_autopilot_kernel.py, modules/autopilot/autopilot.py): offline read-only threshold detection (DOC-25, cns hints, cns next, Hidden-when-empty Overview banner) recommending topology, $0 dry-run micro-swarm triage/rubric, and local replica pools only when warranted with 0o600 dismissal; opt-in Autopilot micro_swarm step routing with kill-switch preemption, ActionPolicy single-use approval, atomic spend reservation, PRIV-06 remote clamping, S5 <untrusted_micro_swarm> quarantine, and zero mutation/claim authority.",
        "Neutral Core Plugin SPI v1.4 & Hub v1.3 Schema Mirror (scripts/install_global.py, framework/cns_extensions.py, framework/cns_site.py, framework/cns_hub.py, framework/cns_join.py): non-symlink Python >=3.10 runtime pinning (~/.cns/runtime.json), register_dashboard_tabs(context) with v1.3 zero-arg compat, endpoint_class='read_post' on read-only repos, hard-locked POST CSRF, scope='portfolio' tabs and /api/portfolio/ext/<plugin>/* with domain-separated portfolio_csrf_token, per-repo trust-anchor quarantine, sanitized extension_diagnostics, and Hub v1.3 topology_preset & advisory-only micro_swarm_rubric mirroring with zero Cred effect.",
        "Native Reactive Board Subloop, Unread-HOLD Barrier & Formal Verification Parity (framework/cns_board.py, formal/lean, formal/tla, framework/cns_sim.py): sub-second kqueue/inotify board wake watcher with live presence heartbeats and dead-PID pruning, shell=False --on-message hook refusing untrusted drops by default, ship-check Unread-HOLD barrier (exit 12, non-overridable when paused or non-interactive), Lean 4 #120-#123 (123 modules / 1,058 public / 204 private / 1,262 total theorems, 0 sorry, 0 axiom), TLA+ #26 CnsAutopilotMicroSwarmDispatch (26 models / 57 configs), 27 $0 Sim-Lab scenarios (micro_swarm=6), and 3,771 UI keys x 14 locales.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
