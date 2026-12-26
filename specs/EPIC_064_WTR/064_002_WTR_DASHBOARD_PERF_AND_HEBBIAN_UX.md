# 064_002_WTR — Dashboard Sub-500ms Progressive Loading, Polling Performance & Hebbian Canvas UX Polish

**Epic:** `EPIC_064_WTR` (`v2.9.0`)  
**Master Orchestration:** [064_000_WTR_MASTER_ORCHESTRATION.md](064_000_WTR_MASTER_ORCHESTRATION.md)

---

## 1. Dashboard Polling & FinOps Attribution Performance (`S1-05`: `cns_finops.py`, `cns_site.py`)

### 1.1 Eliminate `O(Events × Cards)` FinOps Window Scan (`framework/cns_finops.py`)
- Replace the nested linear scan over `(events × cards)` in `cns_finops.py` (`_window_matches()` loop around `L2934–L3063`) with an indexed / bisected interval lookup (`bisect` over sorted card claim windows grouped by repo/epic) so attribution scales linearly `O(Events log Cards)` instead of executing millions of per-event comparisons.
- Cache `compute_finops_leaderboard()` and `usage_24h` rollups keyed by `(repo_id, viewer_clearance_hash, billing_mode, since_days, ledger_mtime_ns, ledger_size, rollup_mtime_ns, rollup_size)` so repeated Dashboard `/api/board` and snapshot builds reuse warm FinOps aggregations in `< 5 ms`.

### 1.2 Fast Cached `/api/board`, Scoped Privacy Reads & Memoized Completed-Epic Proof Readiness (`framework/cns_site.py`)
- Wrap `enrich_board_payload()` (`cns_site.py:L11131`) inside `cns_privacy.repo_scan_scope()` so privacy policy and YAML files are not re-read hundreds of times per request.
- Cache `/api/board` responses (including `ETag`/`304`) keyed by `(repo_id, req_viewer.viewer_clearance_hash, board_dir_sig, finops_sig)` so unchanged board polls return `304` in `< 50 ms` instead of `5–6s`.
- Memoize `_attach_proof_readiness()` (`cns_site.py:L1253`) per epic by `(epic_dir, epic_mtime_sig, status)` so immutable `status: complete` epics cost `~0 ms` on subsequent snapshot rebuilds instead of `~755 ms`.
- Use `allow_stale_when_busy=True` with non-blocking background refresh on `/api/snapshot.json` polling so concurrent polls never pile up behind `build_lock` for `12–35s`.
- **Zero raw-IO debt & viewer isolation:** Preserve zero new raw-IO debt in `cns_site.py` / `cns_finops.py` and include `viewer_clearance_hash` in every new cache key (`scripts/check_cns_invariants.py`).

### 1.3 Regression Benchmark Tests (`tests/test_dashboard_perf_v290.py`)
- Verify linear FinOps attribution scaling on synthetic multi-thousand-event ledgers, `< 100 ms` warm `/api/board` polls with `ETag`/`304`, viewer-clearance cache isolation, and completed-epic `proof_readiness` memoization invalidation when an epic file changes.

---

## 2. Hebbian Memory Graph Canvas Theme, Macro Controls, Pop-Open Legend & Layout (`S1-06`: `app.js`, `styles.css`)

### 2.1 Resolve CSS `light-dark()` Tokens Before Canvas 2D & PNG/SVG Export (`P0`)
- Update `resolveThemeVarsMap()` (`framework/site_assets/app.js:L23738–L23775`) to evaluate CSS Color 5 `light-dark(lightVal, darkVal)` expressions (and nested `var(...)` references) down to concrete `#hex` / `rgb(...)` values matching the active theme (`document.documentElement` explicit theme attribute / `meta[name="color-scheme"]` + `window.matchMedia("(prefers-color-scheme: dark)")`).
- Fixes all downstream Canvas 2D rejection symptoms:
  1. No `#000000` black Macro super-nodes in System, Dark, or Light modes.
  2. Crisp readable labels across Macro, Detail, and Drilldown views in all three theme modes.
  3. Zero stroke-color bleed (no prior `#10b981` green progress ring leaking onto slug text halos when `ctx.strokeStyle = surfaceBg` was rejected).
  4. Accurate resolved background fill in `captureActiveTabPngBlob()` and `resolveSvgCssVars()` standalone exports.
- Update `applyTheme()` (`app.js:L3028–L3052`) and register a `prefers-color-scheme` `MediaQueryList` listener so switching themes (or toggling macOS System appearance) immediately redraws the active Hebbian Canvas without reloading.

### 2.2 Wire `Cross-epic only` & `Edge limit` Into Macro View + Align Macro KPIs (`P1`)
- Update `computeHebbianMacroGraph()` (`app.js:L19385–L19498`) to respect both `state.hebbianCrossEpicOnly` and `state.hebbianEdgeLimit`:
  - When `Cross-epic only` is checked in Macro View, filter out unconnected epic super-nodes (`crossEpicDegree === 0`, including isolated `GLOBAL`) so toggling visibly isolates connected cross-epic highways.
  - When `Edge limit > 0` in Macro View, cap rendered highway lanes by deterministic priority (live recall > reinforced > cross-epic weight) and display a concise `top N of M` chip, with a clean default cap in `Full + Code Overlap`.
- Align Macro View KPI card labels and values so visible epics, visible highway lanes, reinforced trails in view, and underlying cross-epic card edges are unambiguous and consistent.

### 2.3 Non-Obstructing Pop-Open Mode-Aware Key / Legend Popover (`P1`)
- Add a compact **Key / Legend** toggle button in the Hebbian Graph toolbar/stage chrome — **closed by default** so it never obscures the canvas.
- Clicking opens a clean dismissible popover/drawer (close button, `Esc`, click-outside) that adapts to the active view mode:
  - **Macro View:** explains super-node radius (card count), center tag/count, green inner completion ring, dashed amber backfill halo vs. solid orange/pink live-recall halo, highway line colors/dashes (lineage, governance, code overlap, backfill, live), red tension dot, and `GLOBAL`.
  - **Detail View:** explains node shapes (Card circle, Decision diamond, Spec square, Ledger triangle), provenance rings, edge heat gradient (`1.0× Cold` → `2.0× Myelinated`), and dashed vs. solid lines.
- Zero hardcoded English: all strings wired via `t(...)` keys (localized across all 14 locales + RTL in `S2-01`).

### 2.4 Macro Super-Node Collision Separation & Isolated Node Contrast (`P2`)
- In `layoutHebbianGraph()` (`app.js:L19680–L19860`), add a deterministic post-force circle-collision separation pass in Macro View guaranteeing minimum center-to-center spacing `>= rA + rB + 26px` (covering halos + slug labels) plus density-scaled spring weights so 69+ epics stay legible in `Full + Code Overlap`.
- Place degree-0 disconnected epics cleanly on an outer halo ring with crisp border contrast (and hide them when `Cross-epic only` is active).

---

## 3. Progressive Overview-First Dashboard Loading & Background Hydration (`S1-07`: `cns_site.py`, `index.html`, `app.js`, `styles.css`)

### 3.1 Instant App Shell & Browser-Cached Static Assets for Live `cns ui`
- On live `cns ui`, serve `GET /` as a lightweight App Shell (`< 100 ms` TTFB) loading content-hashed, `Cache-Control: public, max-age=31536000, immutable` static assets (`/assets/app.js?v=<sha12>`, `/assets/styles.css?v=<sha12>`, `/assets/i18n/<lang>.json?v=<sha12>`) instead of synchronously blocking `11.9s` to inline `7.31 MB` of JSON + JS into HTML on every reload.
- **Static single-file export invariant:** `build_site()` and `cns site export-public` MUST remain 100% self-contained single-file HTML bundles (zero external asset requests) and fail closed on private data.

### 3.2 Fast Overview Bootstrap Tier (`< 400 KB` Raw, `< 500 ms` Paint)
- Add a lightweight viewer-isolated Overview bootstrap endpoint (`/api/overview.json` or `/api/snapshot.json?tier=overview`) returning strictly the Overview-core keys (`< 400 KB` raw / `~45 KB` gzipped) — omitting `knowledge`, `dag`, `progress_map`, historical completed-epic `proof_readiness`, full `decisions` text, and completed-card excerpts/comments — so the Overview tab renders immediately after server startup.
- Cache by `(repo_id, req_viewer.viewer_clearance_hash, overview_sig)` with `ETag`/`304`.

### 3.3 Background & On-Demand Secondary Tab Hydration + Startup Pre-Warm
- Right after Overview paints, automatically fetch the full snapshot / secondary tab payload silently in the background (with low-priority non-blocking UI update).
- If the user clicks `Graphs`, `Kanban`, `Epics & Specs`, `FinOps`, or `Memory` before background hydration finishes, immediately prioritize that fetch and display a clean localized per-tab loading skeleton (zero blank crashes or stale empty states).
- Spawn a daemon pre-warm thread on `cns ui` server startup to warm the snapshot cache immediately before the first browser request arrives.

### 3.4 Verification Targets
- Live Chrome DevTools QA on `/Users/nova/swarmcns` (`69` epics):
  - Cold `GET /` App Shell TTFB `< 100 ms`, Overview meaningful paint `< 500 ms`, warm `/api/board` poll `< 100 ms`.
  - All 3 themes (`System`, `Dark`, `Light`) verified visually across Macro, Detail, and Drilldown views (readable labels, crisp nodes, zero green bleed, pop-open Legend, non-overlapping Macro nodes, crisp PNG export).
  - Static `cns site export-public` single-file HTML verified 100% self-contained.
