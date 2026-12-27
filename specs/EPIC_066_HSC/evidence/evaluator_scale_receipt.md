# EPIC 066 `S3-03` — Canonical Companion `hub-evaluator` PR-Storm & Batch Heat Receipt

- **Card:** `S3-03` (`specs/EPIC_066_HSC/_cns/work/S3-03.md`)
- **Companion Repository:** `swarmcns/hub-evaluator` (zero edits performed in `S3-03` consolidation turn; read-only synthesis of verified Wave 1–3 receipts)
- **Authorizing Decisions:** `D-20261226-01`, `D-20261226-04`, `D-20261226-06`, `D-20261226-07`
- **Reference Spec:** `specs/EPIC_066_HSC/066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md` (§3)
- **Source Receipts:**
  - `specs/EPIC_066_HSC/evidence/wave1_companion_patch_receipt.md` (`v1.0.1`)
  - `specs/EPIC_066_HSC/evidence/wave2_companion_hub_receipt.md` (`v1.1.0`, **pushed & tagged**)
  - `specs/EPIC_066_HSC/evidence/wave3_companion_hub_receipt.md` (`v1.2.0`, **local verified, held for Wave 4b**)
- **Overall Status:** **PASS** — Cold Cross-Model `@verifier` **`P0: 0 | P1: 0 | P2: 0`** on every wave (`v1.0.1`, `v1.1.0`, `v1.2.0`).

---

## 1. Release & Commit Lineage

| Wave | Commit SHA(s) | Tag | Remote State |
|---|---|---|---|
| **Wave 1 (`v1.0.1`)** | `b9d637a98cfa562bd267a42ca98c1ebb7017e15a` | `v1.0.1` | Pushed `origin/main` + tag |
| **Wave 2 (`v1.1.0`)** | `8d5e5f6d75bac83c8f973033e667054fc4f9ac79` (runners) → `9b25c00929f3d12f27620be750c19dac82a134a1` (workflows + SHA pin) | `v1.1.0` | Pushed `origin/main` + tag |
| **Wave 3 (`v1.2.0`)** | `0d745c4d5cf491c334c04ab6648636672804e35c` (runners + tests) → `124973dd65d6a8e60c10eb61b780f43b5d3e0ef1` (`batch-heat-eval.yml` + SHA pins) | `v1.2.0` (target, held) | **LOCAL ONLY** (0 pushes, 0 tags) |

*(Paired Core action update in `swarmcns/swarmcns`: `actions/cns-hub-report/` commit `b5e2f13925da487bf03e1c8a6848c2e240eb44fb`, **local only**, `27/27` tests passing.)*

---

## 2. Implemented Hardening Capabilities

1. **Wave 1 (`v1.0.1`) — PR-Storm Concurrency & Checkout Pinning:**
   - Added stage-namespaced `concurrency: cancel-in-progress` groups across `.github/workflows/evaluate-pr.yml`, `stage1-eval.yml`, and `stage2-report.yml`.
   - Pinned `hub-evaluator` workflow checkouts to immutable commit SHAs.
2. **Wave 2 (`v1.1.0`) — Fast Smoke Gate Split, Stage 2 Ranked Isolation & Merkle Batch Heat Helper:**
   - Added `eval_mode: fast_gate | full_bracket` (default `full_bracket`) with `--fast-gate` 1-match Par-Bot smoke mode (`FAST_GATE_MAX_TURNS = 25`), mode-isolated `concurrency.group`, separate `cns-hub-eval-fast-gate` / `cns-hub-replay-fast-gate` artifact names, dynamic `eval_artifact_name` workflow output, and fail-closed Stage 2 guards rejecting `fast_gate` / `ranked_eligible: false`.
   - Pinned `stage1-eval.yml` and `evaluate-pr.yml` to immutable runner commit `8d5e5f6d75bac83c8f973033e667054fc4f9ac79` (verified via `git show` in `tests/test_hub_evaluator.py`).
   - Shipped pure Python 3.9+ stdlib `runners/batch_heat/manifest.py` implementing domain-separated SHA-256 Merkle tree (`0x00` leaves / `0x01` internal nodes, odd-node promotion), RFC 8785 JCS-compatible float/`-0.0` normalization, strict `(pr_number, commit_sha, submission_id)` sorting, duplicate rejection, `full_bracket`-only guard, and batch cap `1..64`.
3. **Wave 3 (`v1.2.0`, local verified) — Batched Heat Workflow & Pure-Stdlib Ed25519 Federated Quorum Runner:**
   - Added `runners/batch_heat/{collect_heat.py,submit_batch.py}` and `.github/workflows/batch-heat-eval.yml` (`K = 16..64` bounded `ubuntu-latest` matrix shards, `refs/pull/<pr>/head` + `FETCH_HEAD` check, protected-path & file-mode preflight, `--pr-author-id`, `/base:ro` Lean mount, `check=False` per-PR fault isolation, Sigstore `subject-digest: sha256:${manifest_sha256}` gated on `dry_run != true`, and single batched OIDC POST yielding **`128×` GitHub API call reduction**).
   - Added pure-Python 3.9+ stdlib `runners/federated_quorum/{ed25519_stdlib.py,quorum.py}` with RFC 8032 cofactor-8 verification + low-order torsion point rejection, RFC 7638 OKP JWK thumbprints, deterministic `eval_sha256`, 2-of-3 quorum evaluator, and CLI (`keygen | sign | verify | tally | submit`).
   - Executed strict 2-commit SHA pin sequence pinning `batch-heat-eval.yml`, `stage1-eval.yml`, and `evaluate-pr.yml` to immutable Wave 3 runner commit `0d745c4d5cf491c334c04ab6648636672804e35c` (`# pinned-v1.2.0-runners`).

---

## 3. Verification & Audit Metrics

| Check | Wave | Result |
|---|---|---|
| `pytest -q` (`hub-evaluator/tests/`) | `v1.1.0` | **PASS** — **`86/86`** tests in `11.49s` |
| `pytest -q` post-SHA-pin (`hub-evaluator/tests/`) | `v1.2.0` | **PASS** — **`101/101`** tests in `11.69s` (incl. RFC 8032 vectors, Node.js Web Crypto Ed25519 bidirectional interop, ES2015 float parity up to `1e21`, and `git show` runner SHA pin check) |
| Cross-Repo Batch Heat API Reduction (`scripts/bench-tier-c.mjs`) | `v1.2.0` | **PASS** — **`2` GitHub API calls per 64-PR batch vs `256` (`128×` reduction)**; `parity_checks_passed: 6` `[1,2,3,5,16,64]` |
| `pytest -q tests/test_cns_hub_ci_reporter.py tests/test_cns_hub_invariants.py` | Wave 3 (`swarmcns`) | **PASS** — **`27/27`** tests in `1.01s` |
| Cold Cross-Model `@verifier` (Gemini Carbon Medium) | `v1.1.0` / `v1.2.0` | **`VERDICT: PASS (P0: 0 | P1: 0 | P2: 0)`** (`#24`/`#26`, `#27`) |

## 4. Pending Wave 4b Gate
- Public `git push` and `v1.2.0` tagging for `swarmcns/hub-evaluator` (and paired `swarmcns/swarmcns` `actions/cns-hub-report/` update) remain **held locally** pending Wave 4b & Project Owner approval.
