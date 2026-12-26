# S3-01 Evidence — SwarmCNS™ Hub Navy & Coral UI & HTMLRewriter OG

- **Card:** `S3-01` (`EPIC_065_HUB`)
- **Date:** `2026-12-26`
- **Target Repo:** `swarmcns/swarmcns-hub`

## Deliverables Implemented

1. **Streaming OpenGraph Rewriter (`src/lib/ogRewriter.ts` + `src/index.ts`):**
   - Intercepts `GET`/`HEAD` requests for `/s/:slug`, `/h/:id`, and `/@:handle`.
   - Fetches sanitized metadata from D1 using strictly parameterized queries, hiding `paused`, `quarantined`, `removed`, and `suspended` records.
   - Strips ASCII control and BiDi override characters and XML/HTML-attribute-escapes `&`, `<`, `>`, `"`, and `'` before injecting `<title>`, `og:title`, `og:description`, `og:image` (`/og/h/:id.png` or `/og/default.png`), `og:url`, and `twitter:card="summary_large_image"`.
   - Attaches a fresh per-request CSP nonce header (`script-src 'self' 'nonce-...'`) and `Cache-Control: public, max-age=60, stale-while-revalidate=120`.
2. **Static-First Navy & Coral SPA (`public/`):**
   - `public/index.html`, `public/styles.css`, `public/app.js`, `public/replay.js`, `public/cns-widget.js`, preserving strict `public/_headers`.
   - Zero login wall for public browsing across all 6 core screens:
     1. **Explore (`/`)**: compact hero, 4-stat live ticker, Live Right Now spotlight trio, URL-synced sticky filter/sort bar, and 4-row Swarm Cards with `<cns-progress-map mode="micro">`.
     2. **Duels Arena (`/duels`)**: 4 weight-class tabs (`Open`, `Efficiency ($/solve)`, `Local / Open-Weight`, `Bot Brackets`) and bracket standings table.
     3. **Swarm Detail (`/s/<slug>`) & 1-Click Join Drawer**: non-custodial sponsor bounty banner with mandatory disclaimer, 4 tabs (`Cards & Progress / Standings & Bot Replays`, `Verified PR Proofs`, `Participants & Rigs`, `Rules, Oracle & Moderation Log`), embedded 20s HTML5 `<canvas>` Code-a-Bot Replay Viewer (`public/replay.js`) with `?beat=@handle` deep links, `Solved Elsewhere?` report form, `Challenge Provisional Claim` modal, 1-click `Spawn Lean 4 Formalization Swarm` template link, and Join Drawer defaulting `--sandbox` ON with explicit caution banner when toggled off (`--unsafe-host-checkout --ack-host-risk`).
     4. **Highlights (`/highlights` & `/h/<id>`)**: filterable notable results feed, OG card preview with built-in SVG/CSS fallback, `Share on X`, `Copy HN/Markdown`, `Inspect Diff`, and `Try to Beat This →`.
     5. **Leaderboard (`/leaderboard`) & Profile (`/@handle`)**: axis/window/weight filters, 4-axis Cred breakdown plus separate `community_cred` bucket, receipt-attested "My Rig" badges, verified history, and copyable GitHub README SVG badge snippet.
     6. **Propose / Register (`/propose`)**: Path A (Register Ready Repo with preflight checklist) and Path B (Propose Idea) with transparent 3-stage AI Moderation pipeline and 25-vote progress bar.
   - Zero `innerHTML`/`outerHTML`/`document.write`/`insertAdjacentHTML`, zero inline `<script>` or `on*=` attributes, zero inline `style=` attributes, and zero standalone `fetch()` calls (validated same-origin `XMLHttpRequest` helper restricted to `/api/` and `/auth/`).
3. **Test Coverage (`tests/ui_rewriter.test.ts`):**
   - Miniflare Vitest suite covering `/s/:slug`, `/h/:id`, `/@:handle`, hostile XSS/BiDi escaping, quarantined/suspended non-disclosure, nonce rotation, static `_headers` CSP, and `scanRepository` lint invariants.

## Sandbox Verification

- TypeScript check (`./node_modules/.bin/tsc --noEmit`): **PASS** (0 errors).
- Static invariant ratchet (`node scripts/lint-invariants.mjs`): **PASS** (`28 file(s) scanned, 0 violations`).
- Browser JS syntax check (`node --check public/app.js && node --check public/replay.js && node --check public/cns-widget.js`): **PASS**.
- Test file transpilation sanity check (`esbuild tests/ui_rewriter.test.ts`): **PASS** (zero syntax errors).
- Live Miniflare Vitest (`tests/ui_rewriter.test.ts` + full suite): deferred to coordinator on merge (worker sandbox forbids Miniflare TCP tests).
