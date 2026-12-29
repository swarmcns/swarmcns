"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.14.2"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Human-Readable Exception Triage, Chat Explain-This, Pop-Out Hardening & Skeptic UX Fixes",
    "highlights": [
        "Human-Readable Operator Exception Triage & Auto-Sweep: plain-English quarantine summaries, completed-epic badges, collapsed raw agent prompts, Discard All Stale, completed-epic flood-quota exclusion, and automatic cns gc --shipped --apply sweep.",
        "One-Click 'Explain This' in Triage & Board: ask SwarmCNS Chat directly from any quarantined exception or Board message to explain what it is, verify whether it is still relevant, and recommend what to do next.",
        "Dashboard Pop-Out & Skeptic UX Hardening: embedded Electron/IDE webview tab fallback with Copy Pop-Out URL, post-hydration module/extension pop-out support, actionable human-TTY --override-skeptic guidance, 100%-done active epic completion notices, and done_with_open_dependency reopen deadlock protection.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
