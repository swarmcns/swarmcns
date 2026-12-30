---
id: 074_000_FLM
epic: EPIC_074_FLM
title: "Reproducible Visual Scale & Swarm Duel Replay Films (Deferred) — Master Orchestration"
status: active
created: "2026-12-29"
updated: "2026-12-29"
---

# 074_000_FLM — Reproducible Visual Scale & Swarm Duel Replay Films (`Deferred`)

> **1-Sentence Theme:** Generate deterministic, zero-CDN, privacy-scrubbed 20-second interactive HTML5 Canvas replay films, Poster SVG/PNGs, browser WebM captures, and optional headless `ffmpeg` MP4 videos directly from `cns sim-scale`, repo timelines (`cns replay`), Hub Swarm Duels, and micro-swarm runs.

> **Queue Status:** **DEFERRED** — All work cards (`S1-01`..`S3-01`) are created with `status: deferred` (`ready = 0`) so this epic stays cleanly out of the immediate `v2.17.0` build queue until explicitly prioritized and reopened (`cns status <ID> todo --epic specs/EPIC_074_FLM --reopen`).

---

## Crucible-Resolved Architecture & Security Contracts

Synthesized from the 3-lens Adversarial Crucible (`A01` Architecture, `A02` Red-Team Security, `A03` UX/UI & Premise):

1. **Zero Mandatory Binary/Third-Party Dependencies:**
   - Default `cns film` emits a self-contained, zero-CDN, strict-CSP interactive HTML5 `<canvas>` player (`framework/site_assets/film.html`) plus a deterministic 1200×630 Poster SVG with **zero** C++ compiler, Pillow, Playwright, or `ffmpeg` required for `pip install swarmcns`.
   - In-browser 1-click **Poster PNG** (`canvas.toDataURL('image/png')`) and **WebM export** (`canvas.captureStream(30)` + `MediaRecorder`, graceful tooltip when unsupported).
   - Optional headless CLI `--mp4` uses a pure-Python stdlib 2D RGB24 frame rasterizer piped into user-installed `ffmpeg` (`shutil.which("ffmpeg")`, `shell=False`), failing loudly with a clear install hint when `ffmpeg` is absent.
2. **Canonical Deterministic `FilmSceneBundle` v1 Schema:**
   - Fixed deterministic timebase `renderFrame(tMs)` (`duration_s` clamped `[1, 60]`, default `20.0`; `fps` clamped `[1, 30]`, default `30`; `max_frames <= 1800`; allowlisted resolutions `<= 1920×1080`; seeded layout). Scrubbing to `t = 10.0s` always draws byte-identical frames.
   - 4 input adapters: (1) `cns sim-scale` JSON (both existing summary-only JSON and opt-in `--emit-trace` `<= 240` buckets), (2) repo timeline via `cns_replay.compile_replay_bundle`, (3) SwarmCNS Hub Duel JSON (sanitized via `cns_hub_client.sanitize_remote_payload()`), (4) `cns micro-swarm` run JSON.
3. **Fail-Closed `PRIV-06`, Pre-Existing `S3` Fix & Subprocess Hardening:**
   - Fixes pre-existing seam `S3` (`framework/cns_site.py:25307-25363` / `framework/cns_control.py:7026-7040`): wires `_resolve_request_viewer_or_400()` and `viewer=req_viewer` into `POST /api/replay/export` and all new film routes.
   - Every film passes through `cns_replay.evaluate_replay_export_filter()` with `ViewerContext.for_static_export()` (never reading Git `%ae`/`%an`, `OWNER_INBOX.md`, `.cns-local/reclaim-diffs/`, or private/ops streams) + `cns_site.check_public_secret_hygiene()` **before** rendering or invoking `ffmpeg`.
   - `ffmpeg` security invariants: never accept executable paths from HTTP/MCP args; **zero `drawtext` filtergraph interpolation** (prevents filtergraph injection & `textfile=` arbitrary file read); mandatory `-nostdin`, `-y`, `-protocol_whitelist pipe,file`, `-f rawvideo`, path containment (`cns_control.export_replay_artifact` rules, rejecting `-flag` names, `..`, symlinks, `.env`), `timeout=60s`, `max_output_bytes <= 50 MiB`, and max `1` concurrent encode per repo (`429` when busy).
   - Strict CSP in `film.html`: `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src blob:;` (zero `http:`/`https:`, zero `unsafe-eval`, zero `innerHTML`/`eval`, zero legacy `"EOS"` tokens — uses `SwarmCNS` / `__CNS_FILM_*__`).
4. **Unified Zero-Tab-Bloat Dashboard UX:**
   - Zero new top-level Dashboard tabs. Adds a single `🎬 Replay Film` button in `.graphs-subbar`, Topbar Export menu, and Command Palette opening an upgraded pure-DOM `#replayExportDialog` (refactoring legacy `openReplayModal` away from `innerHTML`) supporting both `20s Visual Film (HTML5 Canvas)` and `Step-by-Step Replay (SVG)` modes, aspect ratios (`16:9`, `1:1`, `9:16`), theme (`Auto`/`Light`/`Dark`), `@media (prefers-reduced-motion: reduce)`, and embedded single-locale `bundle.labels` across all 14 locales + RTL.
5. **Formal Verification & Ratchets:**
   - Lean 4 `#120 FilmExportGateMatrix.lean` (`2^7 = 128` states, `0 sorry`, `0 axiom`), proving private/dirty/CDN-violating/frame-bomb/path-escape/unsafe-`ffmpeg` exports are unconditionally denied.
   - CI AST ratchet `check_v217_film_asset_security_ratchet` covering `film.html` and `cns_film.py`.
   - Frozen compact MCP profiles (`core=20`, `primitives=7`, `cloud_worker=14`, `inbox_only=2` untouched).

---

## Deferred Workstream Overview

Live card states live in `_cns/STATE.md` and `_cns/work/` (all initialized `deferred`):

- `S1-01` (`deferred`): `framework/cns_film.py` compiler + 4 input adapters + `cns_sim_scale.py --emit-trace` + `S3` `POST /api/replay/export` `ViewerContext` fix + Lean `#120`.
- `S1-02` (`deferred`): Strict-CSP zero-CDN `framework/site_assets/film.html` Canvas player + 1200×630 Poster SVG + opt-in hardened `ffmpeg` RGB24 muxer.
- `S2-01` (`deferred`): `cns film` / `cns replay --film` CLI, scoped MCP tools (`cns_film_manifest`, `cns_film_export`), pure-DOM `#replayExportDialog` + `.graphs-subbar` launch button, 14-locale `film.*` i18n, `$0` Chat Assistant, and CI security ratchet.
- `S2-02` (`deferred`): Handbook `#58`, FAQ, front doors (`README.md` + `docs/i18n/`), and adversarial security/frame-bomb/determinism test suite.
- `S3-01` (`deferred`): Visual browser QA (`390×844`, `ar`/`he` RTL, Poster PNG + WebM under strict CSP), `lake build`, full verification, and Cold Cross-Model `@verifier` gate.
