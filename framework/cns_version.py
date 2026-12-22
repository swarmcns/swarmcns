"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.7.2"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Dashboard UX Polish: Auto-Sentinel Sweep, Memory Click-Through, Kanban Guardrails & Interactive Next Batch",
    "highlights": [
        "Auto-sweep completed `origin: auto` sentinels during `cns gc --shipped --apply`, `cns housekeep`, and `cns sentinel sweep` (preserving manual `explicit` chaining gates), plus `<10ms` instant `POST /api/sentinels`, immediate button busy feedback, and a **Clear Completed** Dashboard action.",
        "Renamed topbar `Recall` to **Memory** (`SwarmCNS Memory`) with plain-English guidance, Memory Guide link, and explicit **Open Card** / **Open Spec** / **Open Decision** buttons across Memory search, Owner Inbox, Wake Triggers, Sentinels, and the new expandable 5-bucket **Overview Next Batch** queue.",
        "Added Kanban reprioritize guardrails blocking finished/archived epics (`409 epic_closed`) and done cards (`409 card_terminal_status`) with a dismissible first-drag confirmation modal, plus an offline **How Pricing Works** modal and FinOps Handbook link in the FinOps fallback banner across all 14 locales (`2,838` keys × `14`).",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
