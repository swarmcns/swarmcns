# Storage Substrate SPI Wave 2: Secondary Module Parity Migration — Decisions

Append-only. One entry per ruling, newest last: `## D-YYYYMMDD-NN — title`, then the seven fields below. Record a decision here before or with the chat reply that announces it. Never edit or remove an entry; to change one, append a new entry with `Supersedes: D-...` (`epic.py validate` checks this against git). The title names the decision (a date alone is not a title), and `decision` states it.

```markdown
## D-YYYYMMDD-NN — Short title that names the decision

- **date/time (ET):** YYYY-MM-DD HH:MM
- **by:** Project Owner | Orchestrator | <agent id>
- **decision:** What was decided, in full.
- **verbatim:** Project Owner's exact words, or `none recorded`.
- **rationale:** Why.
- **supersedes:** [] or D-YYYYMMDD-NN
- **amends:** [] or D-YYYYMMDD-NN (a partial correction; the earlier entry stays)
- **standing:** true when this is a freeze, an approved architecture, or a spending line that belongs under STANDING RULINGS OF PROJECT OWNER in STATE.md
- **reviewed_by_owner:** yes when Project Owner has explicitly accepted a delegated ruling that amends or supersedes a standing one
- **source:** Where it came from (chat time, spec section, evidence file).
```

Optional fields, written the same way: `amends`, `standing: true` (a freeze, an approved architecture, or a spending line) and `reviewed_by_owner: yes` (Project Owner has accepted a delegated change to a standing ruling). Before appending by hand, read the real last lines of the file and add after the final line; searching for the last `## D-` heading and inserting after its last matched field splits the previous entry and reads as an edit of a committed decision.

Open questions for a person are not entries here: put them on the card they block (`awaiting: owner` and a `question` line), where `STATE.md` shows them.

## D-20261218-01 — Worker Lineup and Wave-2 Closeout Docs & Assistant Sync Scope

- **date/time (ET):** 2026-12-18 17:37
- **by:** Project Owner
- **decision:** Use Gemini Helium (High) (`gemini-helium-high`) for coding workers (Gemini Neon High for `@coordinator`, Gemini Carbon High for cold cross-model `@verifier`). Fold into `S3-01` closeout: refine the concise 2-3 line Storage-Agnostic Substrate SPI highlight in `README.md` and `docs/i18n/README.*.md` (no big new section); extend `docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md` with the 19-module secondary parity & capability matrix (vs. OS/network utilities) and practical `non_git_mount` fail-closed guidance (`cns chain` worktrees, `cns audit-public` Plane-2 Git history); sync `docs/ARCHITECTURE.md`, `docs/PLATFORM_ARCHITECTURE_MAP.md`, `docs/FAQ.md`, `docs/VERIFICATION.md`, `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `framework/cns_control.py` (+ `tests/test_cns_assistant.py`), and `llms.txt`; keep all commits local on `main` (`push_policy: no_push`) until explicit push / Release Playbook Gate 6 approval.
- **verbatim:** Amendment to EPIC_056_P2M closeout & docs sync (fold into final closeout alongside EPIC_055_SUB's docs): 1. Worker lineup: Use Gemini Helium (High) (`gemini-helium-high`) for coding workers... 2. README.md (and docs/i18n/README.*.md): Do NOT add a big new section — refine the concise 2-3 line Storage-Agnostic Substrate SPI highlight landed by EPIC_055_SUB... 3. Handbook update (docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md): Extend the Storage Substrate SPI Handbook... 4. Core docs, FAQ & $0 Assistant sync... 5. Keep all local commits held on `main` (`push_policy: no_push`) until explicit push / Release Playbook Gate 6 approval.
- **rationale:** Aligns Wave-2 documentation directly onto the handbook and README structure landed by `EPIC_055_SUB` without duplication, keeps front-door docs crisp, and optimizes worker model selection.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Project Owner chat amendment 2026-12-18 17:37 ET

## D-20261218-02 — Mandatory Pre-Closeout Hardcore Cross-Epic Bug & Gap Hunt Across EPIC_055_SUB and EPIC_056_P2M

- **date/time (ET):** 2026-12-18 20:40
- **by:** Project Owner
- **decision:** Add a dedicated pre-closeout card (`S2-03`, gated ahead of `S3-01` and before any push) executing a hardcore cross-seam bug, gap, failure-mode, and whole-app integration hunt across BOTH `EPIC_055_SUB` (Wave 1) and `EPIC_056_P2M` (Wave 2). Remediate every real P0/P1/P2 finding with regression tests and full re-verification before final `@verifier` sign-off.
- **verbatim:** add to this epic - before we push - a hardcore bug and gap hunt across epics 056 and 055 to identify gaps, errors, check seams, look for other failure modes as well as how they integrate across the app given these new functions. Let's make sure we didn't miss anything. Before we finalize and push.
- **rationale:** Two consecutive major substrate epics touch nearly every framework subsystem; an inverted cross-seam sweep across CLI, MCP, Dashboard, hooks, privacy, locks, and non-Git mounts catches integration blindspots before finalizing.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Project Owner chat amendment 2026-12-18 20:40 ET

## D-20261218-03 — Authorization to Release SwarmCNS v2.6.0 End-to-End Through Gate 6

- **date/time (ET):** 2026-12-18 23:41
- **by:** Project Owner
- **decision:** Authorize cutting minor release `v2.6.0` (covering `EPIC_055_SUB` + `EPIC_056_P2M` + `S2-03` cross-epic hardening) and executing full `docs/RELEASE_PLAYBOOK.md` Gates 0–6 unattended after full docs/handbooks/`SECURITY.md`/14-file `docs/i18n/` front-door sweep, full verification, Gate 5B live QA, and Cold Cross-Model `@verifier` PASS (`0 P0 / 0 P1 / 0 P2`). Overrides the prior `push_policy: no_push` hold for Gate 6 publish.
- **verbatim:** Make sure, before you push, you do a full sweep on the docs, the handbooks, the README, and other sections of the site (including the security model section and any other sections of the GitHub site that should be updated after Epics 055 and 056)... We should update all the surfaces and the front doors in 14 languages as well, or however many languages we actually did them in... Ideally, I'd like you to finish the release and release it without having to wait for me to approve that, if that's possible. / Okay, that's good, and I do agree. v2.6.0 is the version it should be.
- **rationale:** `EPIC_055_SUB` + `EPIC_056_P2M` ship the major Storage-Agnostic Multi-Backend Substrate SPI, 19-module Wave-2 parity, 87th MCP tool (`cns_resolve_source_id`), 5 Lean 4 modules, and 14th TLA+ model, warranting minor release `v2.6.0` with full multi-channel publication.
- **supersedes:** []
- **amends:** [D-20261218-01]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Project Owner chat authorization 2026-12-18 23:38–23:41 ET
