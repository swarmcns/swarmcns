"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.14.3"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Explain-This Board Click Hotfix & Smarter $0 Message Explanations",
    "highlights": [
        "Fixed Board 'Explain This' Click Handler: switched [data-explain-board-msg] to global delegated click handling with active/attention/archive/search lookup and DOM body fallback so every Explain This button on Board & Swarms opens SwarmCNS Chat reliably.",
        "Smarter $0 Local Explanations: added dedicated recognition for untrusted_intake_notice cards (checking live card status) and ambient_conflict_resolved notices, fixed article grammar, and suppressed noisy archived-chat footers on Explain-This replies.",
        "Verified Live in Real Browser: confirmed Main Board feed and Direct-to-You Explain-This clicks open SwarmCNS Chat with 200 OK /api/chat responses and zero console or network errors.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
