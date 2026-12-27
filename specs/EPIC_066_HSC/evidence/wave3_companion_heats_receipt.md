# EPIC 066 Wave 3 (`S5-03`) Companion Batched Merkle PR Heats & Federated 2-of-3 Quorum Evaluators Receipt

- **Date (ET):** 2026-12-27 02:47 ET
- **Card:** `S5-03` (`specs/EPIC_066_HSC/_cns/work/S5-03.md`)
- **Authorizing Decisions:** `D-20261226-04`, `D-20261226-06`, `D-20261226-07`
- **Reference Specs:** `specs/EPIC_066_HSC/066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md` (§3.2, §3.3)
- **Underlying Wave 3 Companion Build Receipt:** `specs/EPIC_066_HSC/evidence/wave3_companion_hub_receipt.md`
- **Status:** VERIFIED GREEN LOCALLY (`0` failures across all 3 repos; **LOCAL ONLY — pushes, tags, remote D1 migrations, and Worker deploys HELD for Wave 4b**)

---

## 1. Verified Local Commits Across All Three Companion Surfaces

| Repository | Verified Local Commit / Working Tree | Key `S5-03` + `S5-08` Scope |
|---|---|---|
| `swarmcns/swarmcns-hub` | `94057ab` (Wave 3 `v1.2.0` Batch Heats + 2-of-3 Quorum) → `096da13` / `5d3f777` (Wave 4a `/admin`) → `S5-08` `$200/mo` Budget Ceiling & Progressive Alert Ladder (pending Wave 3 commit after Adversarial Polish) | `migrations/0004_wave3_batch_heats_and_quorum.sql`, `POST /api/v1/attestations/batch` (128× GitHub API reduction: 2 calls / 64 PRs), `POST/GET /api/v1/attestations/federated`, `/api/v1/admin/federated-operators`, RFC 8785 JCS + domain-separated SHA-256 Merkle verification, Web Crypto Ed25519/ES256/RS256 2-of-3 quorum promotion, plus `S5-08` `$50/$100/$150/$200` budget guardrails |
| `swarmcns/hub-evaluator` | `0d745c4d5cf491c334c04ab6648636672804e35c` → `124973dd65d6a8e60c10eb61b780f43b5d3e0ef1` (`v1.2.0` held) | `runners/batch_heat/{collect_heat.py,submit_batch.py}`, `.github/workflows/batch-heat-eval.yml` (`K = 16..64` PRs/heat, immutable runner SHA pin), pure-stdlib `runners/federated_quorum/{ed25519_stdlib.py,quorum.py}` |
| `swarmcns/swarmcns` | `b5e2f13925da487bf03e1c8a6848c2e240eb44fb` (`actions/cns-hub-report/`) | Fail-closed `ranked_eligible` / `fast_gate` enforcement, pure-stdlib `--batch-manifest` RFC 8785 JCS verification, `POST /api/v1/attestations/batch`, Sigstore `subject-digest: sha256:${manifest_sha256}` |

---

## 2. Fresh Core Wave 3 Cross-Repo Verification Runs (2026-12-27)

| Check | Repository | Result |
|---|---|---|
| `npm run lint:invariants` | `swarmcns/swarmcns-hub` | **PASS** (`45` files scanned, `0` violations) |
| `npm run typecheck` | `swarmcns/swarmcns-hub` | **PASS** (`tsc --noEmit` exit `0`) |
| `npm test` (real Miniflare D1 + R2) | `swarmcns/swarmcns-hub` | **PASS** (`15/15` test files, **`139/139` tests passed** in `57.84s`, including `tests/wave3_batch_quorum.test.ts` + `tests/s508_budget_guards.test.ts`) |
| `npm run dry-run` (`wrangler deploy --dry-run`) | `swarmcns/swarmcns-hub` | **PASS** (`3790.28 KiB / gzip: 1382.50 KiB`, zero missing bindings) |
| `python3 -m pytest -q` | `swarmcns/hub-evaluator` | **PASS** (**`101/101` tests passed** in `11.65s`, including RFC 8032 Ed25519 interop, ES2015 JCS parity, and `git show` pinned runner SHA check) |
| Verified `bench:tier-c` Merkle reduction (see `wave3_companion_hub_receipt.md`) | `swarmcns/swarmcns-hub` | **PASS** (`64`-PR batch ingested in `245.7ms` using `2` GitHub API calls vs `256` = **`128×` reduction**, `10` 2-of-3 quorum promotions, `5` quorum conflict detections) |
