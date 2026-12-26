# 063_001_HEB — Hebbian Memory Graph UX Overhaul & DOC-05 Legacy Polish

**Epic:** `EPIC_063_HEB` (`v2.8.1`)
**Promoted From:** `INB-037`, `INB-036`
**Synthesized From:** Phase-1 2-Critic Review (`@ux-arch-critic` + `@perf-sec-critic`)

---

## 1. Backend Contract (`S1-01`: `cns_recall.py`, `cns_recall_shards.py`, `cns_site.py`)

### 1.1 Live Agent Recall vs Historical Backfill Schema (`source` + `organic_hits`)
- Add two columns to `edge_reinforcement_public`, `edge_reinforcement_private` (`framework/cns_recall.py`), and `edge_reinforcement` (`framework/cns_recall_shards.py`):
  - `source TEXT NOT NULL DEFAULT 'organic'`
  - `organic_hits REAL NOT NULL DEFAULT 0.0`
- Apply idempotent `ALTER TABLE ... ADD COLUMN` migration in `_ensure_hebbian_tables()` and shard table setup.
- **Read-only `0o444` pre-v2.8.1 DB safety:** Inspect `PRAGMA table_info(...)` before selecting `source`/`organic_hits` so read-only pre-v2.8.1 databases never raise `OperationalError: no such column` (falling back safely to `source='organic'`, `organic_hits=hits` or `0.0`).
- **Backfill write path:** Historical backfill (`INSERT OR IGNORE`) writes `source='backfill'`, `organic_hits=0.0`.
- **Live reinforcement write path (`_upsert_hebbian_edges`):** Increments `organic_hits = decayed_organic + 1.0` and sets `source = signal_kind` (never downgrading an organic live edge back to `'backfill'`).
- **Graph payload (`_assemble_recall_graph_payload` + sharded path):**
  - Per edge: expose `source` (`"backfill"` | signal kind), `organic_hits` (`float`), and `is_live_recall` (`bool`: `organic_hits > 0`).
  - In `stats`: expose `live_reinforced_edges` (`int`) and `backfill_reinforced_edges` (`int`).

### 1.2 Privacy-Filtered Cross-Epic Code Hotspots (`stats.top_shared_paths`)
- Compute `stats.top_shared_paths` (capped at `15` entries, sorted by `(epic_count DESC, card_count DESC, path ASC)`) strictly over `did in allowed_nodes`:
  `{ "path": str, "epic_count": int, "card_count": int, "epics": list[str], "sample_node_ids": list[str] }` (only paths touched by `>= 2` distinct epics).
- In `_export_recall_graph_via_shard_provider`, load `doc_meta` unconditionally for visible shards (not only when `eff_sidecar_map` is non-empty).
- **Fail-closed privacy boundary:** When `eff_exclude_private=True`, exclude any `owns_paths` entry matching `_is_local_private_rel_posix(p)` (`.cns-local/`, `.eos-local/`, `internal/`, `.private-provenance/`) or non-public mount prefixes so private paths or private epic IDs never leak into `stats.top_shared_paths`.

### 1.3 Backend Query & ETag Cache Performance
- In `cns_recall.py`, replace `SELECT * FROM docs` in graph export paths with explicit non-`body` columns (`doc_id, kind, epic_id, card_id, title, status, provenance_tier, review_status, rel_path, updated_epoch, visibility, is_private, scope_id`).
- In `cns_site.py` (`/api/recall/graph`), add a viewer-isolated `(etag, raw_bytes)` cache keyed by `(repo_id, req_viewer.viewer_clearance_hash, recall_db_mtime_ns)` (honoring the unkeyed-cache AST ratchet — key MUST reference `viewer_clearance_hash`) so `If-None-Match` returns `304` in `< 1 ms`.
- **Zero raw-IO headroom invariant:** Do NOT add raw `open()` / `Path.read_text()` calls in `cns_recall.py`, `cns_site.py`, `cns_doctor.py`, or `cns_housekeep.py` (`scripts/check_cns_invariants.py`).

---

## 2. Fail-Closed `DOC-05` Legacy Complete Pre-Ledger Polish (`S1-02`: `cns_doctor.py`, `cns_housekeep.py`)

- **Strict `re.fullmatch` predicate** (never unanchored `re.search`):
  `^[^:\r\n]+: verification receipt integrity failed: v2 verification receipt [^\r\n]+ \[sha256:[0-9a-f]{12,64}\] was not recorded in (?:\.cns-local/|\.eos-local/)?verify_receipts\.jsonl\.$`
- **All-or-nothing per epic:** Downgrade an epic from `epics_failing` (`severity="warning"`) to `epic_summary["pre_ledger_historical"]` (`severity="info"`) **ONLY IF**:
  1. `EPIC.md` frontmatter `status == "complete"` (loaded via `em.load_epic(ep_dir)` / storage SPI — zero raw-IO calls added! Any error/unreadable status stays fail-closed), **AND**
  2. `len(rep.errors) > 0` and **`all(_PRE_LEDGER_MISSING_MIRROR_RE.fullmatch(e) for e in rep.errors)`**.
- **Never downgrade:** Any SHA-256 mismatch, mirror mismatch, missing evidence file, mutated owned file, `reads_paths` drift, `receipt_mirror_error`, stale `STATE.md`, or non-`complete` epic remains in `epic_summary["failing"]` (`warning`/`error`).
- Propagate `pre_ledger_historical` through cross-repo subprocess JSON reporting in `cns_doctor.py`.
- **Cross-seam guard (`framework/cns_housekeep.py`):** Skip `DOC-05` findings where `severity == "info"` so Housekeep never auto-files intake cards for downgraded legacy pre-ledger epics.

---

## 3. Frontend Hebbian Memory Graph UX Overhaul (`S1-03`: `app.js`, `styles.css`)

### 3.1 Single HiDPI 2D Canvas Renderer (`<canvas id="hebbianCanvas">`)
- Replace the 10,500-node SVG + `feGaussianBlur` hairball with a single HiDPI `<canvas id="hebbianCanvas">` rendering both **Epic Macro View** and **Card Detail View**.
- **Batched edge drawing:** Group edges into 4–6 stroke buckets by `(style, dash, colorBand)` and issue batched `ctx.stroke()` calls; render hot glow as a `2.2x` width `0.22` alpha under-stroke (never `ctx.shadowBlur` on `> 500` edges).
- **Layout optimization:** Pre-resolve `[pa, pb, weight, target]` edge tuples once before the force loop and scale iterations (`edges > 3000 ? 24 : edges > 1200 ? 32 : nodes > 240 ? 45 : 68`). Include `viewMode`, `edgeLimit`, `relFilters`, and `hotSource` in `layoutKey`.
- **O(1) / O(deg) hit-testing & drag:** Precompute `adjByNode` + `64px` spatial hash grid for edge picking; throttle pointer moves with `requestAnimationFrame`.
- **PNG Export compatibility:** Update `captureActiveTabPngBlob()` so when `Graphs -> Hebbian Memory` is active, it composites `#hebbianCanvas` over `--bg-surface` onto an offscreen canvas and returns `toBlob("image/png")`.
- **Keyboard Accessibility & RTL:** Keep `#hebbianStage` `tabindex="0"`, add `<div id="hebbianA11yLive" class="sr-only" aria-live="polite">`, support `[` / `]` (or Arrow keys) to cycle nodes/super-nodes, `Enter` to select/drill-down, `Backspace` to exit Macro drill-down, `0/+/-/Escape` to fit/zoom/clear. Add `[dir="rtl"] canvas.hebbian-canvas { direction: ltr; }`.

### 3.2 Stratified Distinct Lenses + Configurable Edge Limit + Relation Filters
- **User-adjustable Edge Limit (`state.hebbianEdgeLimit`):** Allowlisted `250 | 500 | 1000 | 2000 | 0 (All)`, default `500`, persisted safely in `localStorage` under `cns_hebbian_edge_limit` (wrapped in `try/catch`, zero `eos-*` keys).
- **Relation Filter Pills (`state.hebbianRelFilters`):** Toggleable pills for `depends_on`, `decisions`, `spec`, `promoted_from`, `owns_paths` (all active by default; lens rules still apply).
- **Distinct per-lens selection budgets (fixing identical-lens bug):**
  - **`semantic` (`Semantic + Cross-Epic`):** Excludes unreinforced `owns_paths`. Reserves `>= 35%` of `edgeLimit` for `cross_epic` semantic edges (`promoted_from`, `depends_on`, `decisions`, `spec`, `supersedes`, `governs`, `amends`, `supports`, `derives_from`, `contradicts`, `refutes`), fills remainder with intra-epic semantic edges with a soft per-epic cap (`<= 25%` when `epic === "all"`).
  - **`hot` (`Hot Trails`):** Requires `reinforced === true`; prioritizes `is_live_recall` (`organic_hits > 0`) ahead of `backfill`-only seeds, bypasses `minWeight` floor for `is_live_recall`, renders live trails with solid amber→pink glow and backfill-only trails with thinner muted warm stroke, and includes a quick `[All Reinforced | Live Recall Only]` switch.
  - **`full` (`Full + Code Overlap`):** Includes all relations including unreinforced `owns_paths`. Reserves `>= 40%` of `edgeLimit` for `owns_paths` (cross-epic overlaps first), `>= 25%` for cross-epic semantic edges, fills remainder by effective weight.
- Highlighted recall query edges (`queryIds`) remain exempt from lens/cap trimming.

### 3.3 Epic Macro View & Drill-Down
- Add `state.hebbianViewMode: "macro" | "detail"` (persisted under `cns_hebbian_view_mode`, explicit `[Macro | Detail]` toggle in toolbar).
- **Super-nodes:** Group visible `data.nodes` by `epic_id` (`__global__` for unscoped). Radius scales with `sqrt(totalNodes)`; halo indicates live recall vs backfill vs cold; center label shows compact epic tag (`E062`) + short slug.
- **Aggregated cross-epic highways:** Collapse cross-epic edges between epic pairs into up to 3 curved Bézier lanes (`lineage`, `governance`, `code_overlap`) respecting active lens and relation filters; stroke width scales with `log2(1 + count)`.
- **Interaction:** Single-click super-node shows Epic Summary in sidebar (with a "Drill into Epic" button); double-click (or `Enter`) drills straight into `detail` view filtered to that epic with a 1-click breadcrumb back to **All Epics (Macro)**.

### 3.4 Disambiguated Labels & 3 High-Signal Operator Insights Sidebar Panels
- `_hebbianEpicTag(epicId)` (`EPIC_062_CAR` → `E062`) + `_hebbianDisambiguatedLabel(node)`: renders `E062/S1-01` (always keeping prefix on All Epics and on external 1-hop neighbors), applied to canvas labels, tooltips, inspector neighbors, and sidebar edge lists (with compact titles).
- **3 Operator Insights panels** (computed strictly over `state.hebbianData`, `esc()`-escaped, zero raw `innerHTML`, 100% localized across all 14 locales):
  1. **Load-Bearing Decisions & Specs:** Top 8 `decision`/`spec` nodes ranked by `(unique_referencing_epics DESC, inbound_degree DESC, live_hits DESC)`. Click focuses node.
  2. **Cross-Epic Code Hotspots:** Top 8 shared file paths from `stats.top_shared_paths` (`epic_count`, `card_count`, `epics`). Click highlights touching nodes on canvas.
  3. **Live Agent Recall Heat vs Backfill:** Compact split bar (`Live` vs `Backfill` counts) + top 8 `is_live_recall` edges sorted by `(organic_hits DESC, last_traversed_epoch DESC)` with an honest empty state when `0` live queries have run yet.

---

## 4. 14-Locale i18n, Assistant Knowledge, Docs & `v2.8.1` Sync (`S1-04`)
- Native translations across all 14 locales (`en, es, fr, de, pt, ja, zh, zh-TW, ar, ko, hi, it, nl, he`), alphabetically sorted, `{placeholder}`-matched, zero orphan keys (`tests/test_i18n_v110.py` + `scripts/check_cns_invariants.py`).
- Sync `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `framework/cns_control.py`, `docs/DASHBOARD_TOUR.md`, `docs/VERIFICATION.md`, `CHANGELOG.md`, `specs/CNS_HOME.md`, and all 14 `2.8.1` version manifests.
