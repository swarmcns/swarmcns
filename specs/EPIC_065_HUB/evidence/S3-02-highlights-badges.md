# S3-02 Evidence — Viral Highlights Engine (OG PNG Renderer, README SVG Badges & Atom 1.0 Feeds)

- **Card:** `S3-02`
- **Date:** 2026-12-26
- **Companion Repo:** `swarmcns/swarmcns-hub` commit `e5d1dc1`
- **Agent:** `w-s302`

## Summary of Changes (`swarmcns/swarmcns-hub`)

1. **`src/lib/ogRenderer.ts` — Async `@cf-wasm/resvg` 1200×630 OG PNG Pipeline**
   - `escapeXml()` and `sanitizeXmlText()` strip ASCII control chars, XML-invalid chars, and Unicode BiDi overrides/isolates while escaping `&`, `<`, `>`, `"`, `'` (neutralizing `]]>` CDATA breakouts).
   - `buildHighlightOgSvg()` generates a pure TypeScript 1200×630 Navy (`#0F1B2D`) & Coral (`#E2553F`) SVG template showing `VERIFIED RESULT`, event kind label, short SHA-256 receipt hash, hero Par delta, wrapped swarm title, receipt-attested Rig strip, and `gh/<handle>` (zero Satori WASM, zero external asset fetches, 100% XML-escaped).
   - `renderSvgToPng()` uses `@cf-wasm/resvg/others` (`Resvg.async`) with `loadSystemFonts: false`, frees WASM handles in `finally`, and validates PNG magic bytes (`89 50 4E 47 0D 0A 1A 0A`).
   - `processRenderOgQueueJob()` validates IDs against traversal, checks verified-only D1 state (skipping `provisional`/`refuted`/`quarantined`/`removed`/`suspended`), writes immutably to R2 `ARTIFACTS` at `og/h/<id>.png` (`public, max-age=31536000, immutable`), and updates `notable_results.og_r2_key`.
   - `DEFAULT_OG_PNG_BYTES` pre-bakes a valid 1200×630 Navy & Coral PNG (`14,118` bytes) so hot `GET /og/h/:id.png` cache misses and `GET /og/default.png` never execute synchronous WASM.

2. **`src/routes/media.ts` — Public Media, Badge & Atom 1.0 Endpoints**
   - `GET /og/h/:id.png`: R2 read with `Cache-Control: public, max-age=31536000, immutable` and `X-Content-Type-Options: nosniff`; cache miss serves `DEFAULT_OG_PNG_BYTES` with short cache TTL and `X-Hub-Og-Fallback: default`.
   - `GET /og/default.png`: serves pre-baked default 1200×630 Hub OG PNG.
   - `GET /u/:handle/badge.svg?theme=auto|dark|light`: embeddable GitHub README SVG badge (`Content-Type: image/svg+xml; charset=utf-8`, `Cache-Control: public, max-age=300`, `X-Content-Type-Options: nosniff`, SVG sandbox CSP) displaying 4-axis Cred total + breakdown (and separate `community_cred`) plus receipt-attested Rig pills; returns 404 on missing or `suspended` accounts; 100% `escapeXml()`.
   - `GET /feed.atom` and `GET /feed/weekly.atom`: RFC 4287 Atom 1.0 XML (`Content-Type: application/atom+xml; charset=utf-8`) listing verified Notable Results (strictly excluding `provisional`, `refuted`, `disputed`, `disqualified`, `unranked_self_hosted`, `paused`, `quarantined`, `removed`, and `suspended` accounts), with `/h/:id` permalinks, SHA-256 receipt refs, and OG PNG enclosure links.

3. **`src/index.ts`, `src/wasm.d.ts`, and `wrangler.jsonc`**
   - Wired `@cf-wasm/resvg/workerd` initialization for production Workers bundling (`CompiledWasm`).
   - Wired `isMediaRoute()` -> `handleMediaRequest()` and `body.kind === "render_og_png"` queue consumer (acks terminal/skipped outcomes, retries transient errors with 30s delay).
   - Added `/feed/weekly.atom` to `assets.run_worker_first` in `wrangler.jsonc`.

4. **`tests/helpers/bundleWorker.ts` & `tests/highlights_media.test.ts`**
   - Added `bundleWorkerWithWasm()` esbuild helper to externalize `resvg.wasm` as a Miniflare `CompiledWasm` module; updated `tests/bootstrap.test.ts`, `tests/auth_oidc.test.ts`, and `tests/ui_rewriter.test.ts` to share it.
   - Added `tests/highlights_media.test.ts` covering R2 PNG generation + IHDR `1200x630` magic check, immutable vs fallback serving, hostile XML/SVG/CDATA/BiDi escaping across all 3 surfaces, `auto|dark|light` badges + 404 on suspended/missing, Atom 1.0 validity + strict exclusion of non-verified/quarantined/suspended records, and invariant lint check.

## Sandbox Verification Results

- `./node_modules/.bin/tsc --noEmit`: **PASS** (0 errors)
- `node scripts/lint-invariants.mjs`: **PASS** (31 file(s) scanned, 0 violations)
- Pure-Node `@cf-wasm/resvg/node` check on `src/lib/ogRenderer.ts` & `src/routes/media.ts`:
  - `DEFAULT_OG_PNG_BYTES`: valid PNG magic `89 50 4E 47 0D 0A 1A 0A`, `1200x630`
  - `buildHighlightOgSvg()` -> `renderSvgToPng()`: **45,880 bytes**, `1200x630`, magic `89 50 4E 47 0D 0A 1A 0A`
  - `buildDefaultOgSvg()` -> `renderSvgToPng()`: **10,621 bytes**, `1200x630`
  - `escapeXml()`, `buildUserBadgeSvg()` (`auto`/`dark`/`light`), and `buildAtomFeedXml()` hostile XML/SVG/CDATA/BiDi checks: **PASS**
- `esbuild` bundle checks:
  - Worker (`src/index.ts` with `resvg.wasm` externalized): **455,535 bytes** (`import resvgWasmModule from "./resvg.wasm";`)
  - All 4 Miniflare test suites (`bootstrap`, `auth_oidc`, `ui_rewriter`, `highlights_media`): **PASS**
- Live Miniflare `npm test` (TCP-bound): pending coordinator merge run.
