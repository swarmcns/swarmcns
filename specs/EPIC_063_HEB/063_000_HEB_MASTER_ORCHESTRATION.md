# EPIC_063_HEB — Hebbian Memory Graph UX Overhaul & DOC-05 Legacy Polish (`v2.8.1`)

**Theme:** Turn the SwarmCNS™ Dashboard's **Graphs → Hebbian Memory** view into a fast, human-legible institutional memory cockpit (fixing identical lenses, adding a HiDPI 2D Canvas renderer, user-configurable Edge Limit, relation filters, Epic Macro View, disambiguated labels, and actionable Operator Insights), and teach `cns doctor` (`DOC-05`) to report legacy `status: complete` pre-ledger epics cleanly as `INFO`.

## Architecture & Spec Index
- [063_001_HEB_MEMORY_GRAPH_UX_AND_DOC05.md](063_001_HEB_MEMORY_GRAPH_UX_AND_DOC05.md) — Critic-hardened architecture, backend schema/cache/privacy contract, frontend Canvas/lens/Macro-View/Operator-Insights spec, and fail-closed `DOC-05` + `cns_housekeep` contract.
- Live operational state, DAG, ledger, and decisions live exclusively in `_cns/STATE.md`, `_cns/generated/LEDGER.md`, `_cns/generated/DAG.md`, and `_cns/DECISIONS.md` (never duplicated here).

## Target Release
- **SwarmCNS `v2.8.1`** (patch release per `docs/RELEASE_PLAYBOOK.md`, Gates 0–5 verified before Gate 6 push/tag).
