# Reproducible Visual Scale & Swarm Duel Replay Films (Deferred) — Decisions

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

## D-20261229-01 — Carve Out Visual Scale & Replay Films as a Separate Deferred Epic

- **date/time (ET):** 2026-12-29 23:42
- **by:** Project Owner
- **decision:** Separate Reproducible Visual Scale & Swarm Duel Replay Films into its own epic (`EPIC_074_FLM`) with all cards (`S1-01`..`S3-01`) set to `deferred`, keeping `EPIC_073_MSW` cleanly scoped for the next release (`v2.17.0`). When un-deferred, ship zero-CDN strict-CSP HTML5 Canvas player (`film.html`) + 1200×630 Poster SVG with zero mandatory binary dependencies, optional hardened RGB24 frame-pipe `ffmpeg` MP4 muxer (zero `drawtext`, `-protocol_whitelist pipe,file`, frame-bomb caps), pure-DOM `#replayExportDialog` refactor, pre-existing `S3` `POST /api/replay/export` `ViewerContext` fix, and Lean 4 `#120 FilmExportGateMatrix.lean`.
- **verbatim:** "The video is a second issue, separate from the first three. ... You can carve the video idea as well as a possible marketing idea, but put that as deferred."
- **rationale:** Keeps the `v2.17.0` engineering release tightly focused on core inference/topology capabilities while preserving the full Crucible-vetted architecture for reproducible 20s scale & duel replay films in a clean deferred backlog.
- **supersedes:** []
- **standing:** true
- **source:** `specs/EPIC_074_FLM/074_000_FLM_MASTER_ORCHESTRATION.md`
