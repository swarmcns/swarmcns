# 081_001_DEC — Calibrated Decisions API Adversarial Crucible & Domain-Neutral SPI

**Epic:** `EPIC_081_DEC`
**Status:** Crucible Complete (Round 1 + Round 2 Cross-Examination + Cold Cross-Model Verification) — Proposal Awaiting Maintainer Approval
**Scope:** Neutral Fair-Source Core (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge). Strictly domain-neutral (`PRIV-06` clean): zero private, commercial, or third-party product internals anywhere in this specification, code, docs, tests, or schemas.

---

## 1. Executive Thesis

SwarmCNS™ (`CNS`) separates **deterministic governance** from **probabilistic semantic triage**. Modern calibrated decision APIs (such as `gemini-decision-2`, which evaluates `1..1,000` independent closed-ended `noul`, `choice`, or `score` questions over a shared `262,144`-token context in a single prefill pass with `0` output tokens at `$0.10 / 1M` input tokens and `~120–170 ms` end-to-end latency) unlock a strict, low-cost middle tier between brittle regexes and slow generative JSON prompts.

This Crucible locks a single governing rule across SwarmCNS Core:

1. **Deterministic & Lean-4-proved logic remains 100% sovereign** for every security, privacy (`PRIV-05`/`PRIV-06`/`PRIV-08`), access-control (`ViewerContext`, RBAC), trust-pinning, cryptographic approval, destructive-guard, kill-switch, lease/merge-train, and FinOps budget-cap invariant. No probabilistic engine may ever sit inside, override, weaken, or short-circuit these gates.
2. **Calibrated Decisions plug in strictly as an opt-in, monotonic semantic layer** (`default = $0` offline `DeterministicFallbackEngine`) where closed-ended classification, multi-criteria rubric scoring, or semantic duplicate/drift detection currently wastes generative output tokens (e.g., `cns_micro_swarm.py` closed-ended primitives, `cns_email_cos.py` inbox triage) or hits hard lexical-regex ceilings (e.g., `cns_followon.py`, `cns_backlog.py`, `cns_recall.py`).
3. **Zero mutation authority, zero inline `<10 ms` UI latency, and mandatory Shadow-Mode Graduation:** Every decision output carries `trust_tier = "unverified_decision"` and `mutation_authority = "none"`, never runs on interactive `<10 ms` Dashboard/PreInvocation read paths, and graduates from shadow logging to active monotonic tightening only on measured repo-local evidence.

---

## 2. Monotonic Composition Law

Let $D_{\text{det}}(x) \in \{\text{DENY}, \text{HOLD}, \text{ALLOW}\}$ be the deterministic hard-gate verdict under strict total order $\text{DENY} \succ \text{HOLD} \succ \text{ALLOW}$, and let $D_{\text{ai}}(x) \in \{\text{REJECT}, \text{HOLD}, \text{PASS}, \text{ABSTAIN}\}$ be a calibrated decision mapped from configured `(pass_threshold, reject_threshold, min_confidence)` bands.

1. **Tighten-Only Join:**
   $$D_{\text{eff}}(x) = \max_{\succ}\bigl(D_{\text{det}}(x),\; D_{\text{ai}}(x)\bigr)$$
   When $D_{\text{det}}(x) = \text{DENY}$, the Decisions engine **must not be invoked** (zero external egress, zero spend, zero timing oracle), and $D_{\text{eff}}(x) = \text{DENY}$ unconditionally.
2. **Fail-Closed Degradation:** Timeout, HTTP `429`/`5xx`, malformed payload, circuit-open, budget exhaustion, privacy egress denial, low clustering confidence, or `ABSTAIN` maps strictly to `HOLD` (review/queue surfaces) or `DENY` (autonomous-action surfaces) — **never** `PASS`.
3. **Zero Mutation Authority:** `DecisionsEngine` returns strictly epistemic/advisory signals (`mutation_authority = "none"`), fenced under `cns_security.py` quarantine helpers. State mutations, card claims, external writes, and approval consumption always require the existing deterministic gate + cryptographic approval.
4. **No Policy Lowering:** Calibrated decisions may add advisory flags, raise urgency/priority, or tighten an eligible pass into `HOLD` — never suppress an alert, archive a live item, downgrade severity, or clear a deterministic finding.

---

## 3. Exhaustive Core NEVER-AI Hard Determinism & Formal Boundary Ledger

Every subsystem below is permanently **NEVER-AI**. Probabilistic models must never replace, wrap, or weaken these modules:

| Subsystem | Verified Core Anchor (`path:line`) | Formal Proof / Invariant |
|---|---|---|
| **Secrets, PII & Hard-Never-Commit Redaction** | `framework/cns_secret_patterns.py:19-132` (`SECRET_PATTERNS`, `PII_PATTERNS`, `_luhn_valid`, `has_raw_credential`, `redact_secret_tokens`); `framework/cns_privacy.py:211` (`_LAYER0_NON_EXCEPTABLE_RULES`) | Layer-0 non-exceptable; `CardPrivacyGateMatrix.lean` |
| **Card / Posture / Exception & Ref-Sync Privacy (`PRIV-05/06/08`)** | `framework/cns_privacy.py:345` (`evaluate_card_privacy_gate`), `framework/cns_privacy.py:434` (`evaluate_ref_sync_privacy_gate`), `route_shadow_ref_sync` | `CardPrivacyGateMatrix.lean`, `VisibilityExceptionGateMatrix.lean`, `RefSyncPrivacyGateMatrix.lean` |
| **Multi-Scope `ViewerContext` & RBAC Lattice** | `framework/cns_storage.py` (`ScopeLattice`, `ViewerContext`, `is_static_export` clamping to `{public}`, non-widening `intersect_scopes`); `scripts/export_cns_tables_to_lean.py` | `MultiScopeVisibilityMatrix.lean`, `GovernanceMatrix.lean` |
| **Causal Pause Lattice, Terminal Card Lifecycle & Zero-Trust Claims** | `scripts/export_cns_tables_to_lean.py` (`mergeControl`, `evaluateZeroTrustClaimGate`); `framework/cns_trust.py` (`TamperedRepoError`, `DangerousCardError`, `SandboxRequiredError`) | `ControlLattice.lean`, `ZeroTrustClaimMatrix.lean` |
| **Prompt-Injection Fencing, Card Execution Hash & Consent** | `framework/cns_security.py:191` (`sanitize_untrusted_text`), `framework/cns_security.py:323` (`quarantine_micro_swarm_output` hard-coding `mutation_authority="none"`), `canonical_card_execution_hash`, `0o600` `approvals.json` | Non-bypassable quarantine (S5) |
| **Destructive-Command Guard & Edit-Scope Freeze** | `framework/cns_guard.py` (`evaluate_destructive_guard_gate`, `block_protected_immutable`, symlink-safe `0o600` `guard_freeze.json`) | `DestructiveGuardGateMatrix.lean` |
| **Default-Deny Action Policy & Single-Use Approval Tokens** | `framework/cns_action_policy.py:255` (`evaluate_action_policy_gate`, `forbid` dominates), `framework/cns_action_policy.py:292` (`evaluate_single_use_approval_gate`, `flock` + `args_sha256` + `binding_sha256`) | `ActionPolicyGateMatrix.lean` (#102), `SingleUseApprovalGateMatrix.lean` (#103), TLA+ #19 |
| **Constitutional Mandates & Immutable Path Tiers** | `framework/cns_mandates.py` (`CONSTITUTIONAL_HUMAN_ONLY_WALLS`, L0–L4 path tiers) | Offline constitutional invariant |
| **Autopilot Safety Kernel & Micro-Swarm Dispatch Gate** | `framework/cns_autopilot_kernel.py` (Layer-1 bookends, kill switch, capability/budget gates); `framework/cns_micro_swarm.py:178` (`evaluate_micro_swarm_dispatch_gate`, AST ReDoS & strict schema checks) | `MicroSwarmDispatchGateMatrix.lean` (#117), Autopilot Lean/TLA+ models |
| **Credential Gateway, SSRF Pinning, Router Gate & Extension Trust** | `framework/cns_cred_gateway.py`; `framework/cns_llm_router.py:101,663,1547` (`CIRCUIT_BREAKER_THRESHOLD`, `evaluate_model_routing_budget_gate`, IP-pinned `_send_http_json`, `_NoRedirectHandler`, 4 MiB cap); `framework/cns_extensions.py:141` (`SPI_PLUGIN_GATE_VERDICTS`, pre-import origin/trust/pin check) | `CredentialGatewayGateMatrix.lean` (#104), `ModelRoutingBudgetGateMatrix.lean` (#59) |
| **FinOps Attribution, Spend Caps & Pre-Flight Reservation** | `framework/cns_finops.py:110,734` (`DEFAULT_PRICING_FALLBACK`, `evaluate_finops_attribution_gate`) | `FinOpsAttributionGateMatrix.lean`, atomic pre-flight reservation |
| **CAS Remote Leases, Speculative Merge Train & Review Transitions** | `framework/cns_remote_leases.py` (`--force-with-lease`, monotonic `fencing_token`); `framework/cns_merge_train.py` (`git merge-tree`, 3-arg `update-ref` CAS, `PathRadixTrie`); `framework/cns_review.py` (`evaluate_review_transition`) | `RemoteCasLeaseGateMatrix.lean`, `CnsRemoteCasLease.tla`, merge-train TLA+ |
| **Owner Email Auth & Quarantine Gates** | `framework/cns_email_cos.py:165` (`evaluate_owner_email_cos_gate`: SPF/DKIM/DMARC/owner/loop/replay); `framework/cns_intake.py` (`evaluate_inbox_quarantine_gate`, `evaluate_email_intake_gate`) | Offline deterministic auth/quarantine gates |
| **Scale Advisor & Backlog/Follow-On Policy Gates** | `framework/cns_scale_advisor.py`; `framework/cns_backlog.py:453` (`evaluate_backlog_promotion_gate`); `framework/cns_followon.py:358` (`evaluate_followon_triage_gate`) | `ScaleAdvisorGateMatrix.lean` (#120), backlog/follow-on Lean matrices |

---

## 4. Core Seam Verdict Matrix (Round-2 Consensus)

| # | Core Seam (`path:line`) | Current Mechanism | Calibrated Decision Role | Verdict | Latency / Safety Constraint |
|---|---|---|---|---|---|
| **C1** | `framework/cns_micro_swarm.py:2114` (`triage`, `screen`, `rubric_judge`, `ensemble`, `duel_par`) | Generative JSON via `route_llm_call` (output tokens + truncation/parse risk) | Batched `choice` / `noul` / `score` via `cns_decisions.py` (`0` output tokens; keep `red_team` generative for free-text findings) | **ADOPT-HIGH-ROI** (Wave 1) | Explicit opt-in CLI/batch (`~150 ms`/batch); preserves `evaluate_micro_swarm_dispatch_gate` (`:178`) & `PRIV-06` clamping (`:719`). |
| **C2** | `framework/cns_email_cos.py:1747` (`triage_inbox_item_with_router`) | Generative `route_llm_call(surface="inbox_triage", min_response_tokens=1024)` | Single-pass batched `choice` (priority/route) + `noul` (injection/spam/needs-owner/dup) + `score` (urgency) over scrubbed `<untrusted_inbox_item>` | **ADOPT-HIGH-ROI** (Wave 1) | Eliminates `1024`-token output floor; mandates `contains_free_text_external=True` (`max_egress_rank="zdr_only"` regardless of `scope_id == "public"` or `card_meta=None`); strictly `escalate_or_tag_only` (never suppresses/hides); `evaluate_owner_email_cos_gate` (`:165`) stays **NEVER-AI**. |
| **C3** | `framework/cns_backlog.py:2115` (`_scan_overlap_partition`) | Lexical Jaccard (`>= 0.25`) / title overlap (`>= 0.45`) | Post-lexical batched `noul` duplicate/already-shipped check over candidate `(deferred, done)` pairs on `public` (or ZDR-attested scrubbed `repo_private`) partitions | **ADOPT-HIGH-ROI** (Wave 2, Shadow-First) | Explicit audit/checkpoint CLI only; `local_private` stays `$0` lexical; `evaluate_backlog_promotion_gate` (`:453`) stays **NEVER-AI**. |
| **C4** | `framework/cns_followon.py:1717` (`extract_followons_from_text`) | Regex bullet extraction + exact SHA-256 `dedup_fingerprint` | Batched `noul` semantic dedup against open follow-ons + `choice` (`kind`/`severity`) for untagged prose bullets | **ADOPT-HIGH-ROI** (Wave 2, Shadow-First) | Session-end harvest / explicit CLI only; strictly `escalate_or_tag_only`; `evaluate_followon_triage_gate` (`:358`) stays **NEVER-AI**. |
| **C5** | `framework/cns_recall.py` (`contradictions: []` slot) | Explicit frontmatter `refutes`/`contradicts` edges only | Background CLI (`cns recall audit-drift`): batched `noul` (`contradicts?`, `supersedes?`, `drifted_from_decision?`) strictly within a single visibility partition (`fts_public` or ZDR-attested `fts_private`, never mixed) | **ADOPT-HIGH-ROI** (Wave 2, Shadow-First) | Emits advisory candidate flags only; never auto-writes graph edges or crosses `ViewerContext` boundaries. |
| **C6** | `framework/cns_plan_gate.py` (plan AC review) | Deterministic 256-state gate + regex Gherkin check | Opt-in CLI semantic AC testability `score` + missing-threat-model `noul` | **ADVISORY-ONLY** (Wave 2) | Never overrides `evaluate_plan_and_qa_gate` digest/override checks. |
| **C7** | `framework/cns_intake.py` (post-quarantine tagging) | Deterministic 48/64-state quarantine gates + HTML stripper | Downstream async noise/category/injection tagger strictly after quarantine write | **ADVISORY-ONLY** (Wave 2) | Mandates `contains_free_text_external=True` (`max_egress_rank="zdr_only"` regardless of `scope_id`); strictly `escalate_or_tag_only`; quarantine gates stay **NEVER-AI**. |
| **C8** | `framework/cns_action_policy.py:255` (pre-`ask_human` hook) | Deterministic glob + 128-state Lean `#102/#103` gate | **CUT** — keep `cns_action_policy.py` 100% offline, `<1 ms`, zero-network | **NEVER-AI / CUT** | Eliminates latency/availability hazard on policy hot path. |
| **C9** | `framework/cns_blind_review.py` | Reasoning-stripped blind packet + cross-vendor rules | RAM-only mount rule (`allow_plaintext_disk_index=False`) forbids external egress | **DEFER** | Cross-vendor review families already cover independence. |
| **C10** | `framework/cns_attention.py` & `framework/cns_control.py` | `<10 ms` local rollup & slash fast-path | Inline UI/PreInvocation re-ranking breaks `<10 ms` offline SLA | **DEFER** | Hard rule: **NEVER** call Decisions APIs on `<10 ms` UI or `PreInvocation` read paths. |
| **C11** | `framework/cns_scale_advisor.py`, `cns_llm_router.py:663`, `cns_extensions.py` | Exact numeric thresholds, budget/SSRF gates, trust pinning | Zero semantic gap; `cns_llm_router.py` acts as transport host only | **NEVER-AI / SKIP** | Pure deterministic control plane. |

---

## 5. External-Egress, ZDR & Deterministic Pre-Egress Scrubbing Contract

Remote decision providers transmit shared input payloads off-machine. SwarmCNS Core enforces a strict fail-closed egress pipeline before any remote decision call:

1. **Three-Rank Egress Lattice (`egress_rank`):**
   - `local_only` (rank `0`): Loopback-only (`127.0.0.1` / `::1`) or offline `DeterministicFallbackEngine`. Unconditionally denies all remote HTTPS egress (`deny_priv06_egress`).
   - `zdr_only` (rank `1`): Remote endpoint permitted **only** when the repository config carries an explicit Owner attestation (`zdr_attested: true` + pinned policy reference — never inferred from env vars or model names) AND `owner_authorized_remote_private: true` for scrubbed `repo_private` scopes.
   - `any` (rank `2`, **default for remote `gemini-decision-2`**): Permitted **only** for `scope_id == "public"` scrubbed structured/internal inputs where `contains_free_text_external == False` and `max_egress_rank == "any"`. Whenever `contains_free_text_external == True` (e.g., inbound emails or quarantine items in `cns_email_cos.py` / `cns_intake.py`, even on a `public` repo or with `card_meta=None`), the effective policy cap clamps fail-closed to `min_rank(max_egress_rank, "zdr_only")`, denying rank `any` unconditionally. `local_private`, encrypted/opaque storage mounts, and unattested private scopes are always denied fail-closed.
2. **Mandatory Three-Stage Pre-Egress Scrubber (`scrub_with_placeholders`):**
   - **Stage 1 (Normalization):** Apply Unicode NFKC normalization and strip ANSI/OSC/bidi/zero-width/tag characters via `cns_security.sanitize_untrusted_text()` (`framework/cns_security.py:191`) so obfuscation cannot evade detectors.
   - **Stage 2 (Deterministic Placeholder Substitution):** Replace structured PII and credentials with stable per-request placeholders (`[EMAIL_1]`, `[PHONE_1]`, `[SSN_1]`, `[PAN_1]`, `[URL_1]`) while running `cns_secret_patterns.redact_secret_tokens`, `cns_micro_swarm.scrub_prompt_sensitive_data` (`:699`), and encrypted-URI stripping. Keep any ephemeral mapping strictly in RAM and discard immediately — never log or persist reverse maps.
   - **Stage 3 (Fail-Closed Re-Scan):** Re-run `has_raw_credential()` and `PII_PATTERNS` checks with **zero exemptions** after substitution. Any remaining hit aborts egress immediately (`deny_pii_or_secret`).
   - **Free-Text Honesty Caveat:** Deterministic regexes cannot reliably redact arbitrary free-form person or organization names inside unstructured external prose. Workloads operating on arbitrary external messages (e.g., inbound email bodies) must require **either** `zdr_attested: true` + explicit Owner opt-in **or** loopback local inference.
3. **Prompt-Injection Fencing & Schema Separation:**
   - Wrap all untrusted shared context in `<untrusted_* trust_tier="...">` tags (`framework/cns_security.py:191+`) with closing-tag breakout neutralization.
   - Question specifications (`instructions`, `criteria`) are strictly developer-owned typed schemas — **never** interpolated from untrusted external text.
4. **Provenance-Only Audit Receipts:**
   - Persist only `input_sha256` (over canonical redacted UTF-8 input), `questions_sha256`, `provider`, `model`, `input_tokens`, `output_tokens: 0`, `cost_usd`, `latency_ms`, `calibration_version`, numeric probabilities/clustering confidence, and `gate_verdict`. Never persist raw untrusted bodies or unredacted inputs into Git-tracked files or audit logs.

---

## 6. FinOps, Latency & Dynamic Micro-Reserve Economics

Pricing anchors from `framework/cns_finops.py` (`DEFAULT_PRICING_FALLBACK`, `:110`) and official `gemini-decision-2` specifications (`$0.10 / 1M` input tokens, `$0.00` output tokens, `262,144`-token context window, `1..1,000` independent questions billed once over shared input, `~120–170 ms` end-to-end latency):

| Workload Scenario | `gemini-decision-2` (Calibrated, `0` out) | `gpt-5.4-nano` (JSON) | `gemini-2.5-flash` (JSON) | `gemini-4-flash` (JSON) | `gemini-4-helium` (JSON) | Local (`ollama`/`vllm`) |
|---|---:|---:|---:|---:|---:|---:|
| **A. Single triage / check** (`2k` in, `1` Q vs `200` out) | **\$0.00020** (1×) | \$0.00028 (1.4×) | \$0.00110 (5.5×) | \$0.00160 (8.0×) | \$0.00450 (22.5×) | \$0.00000 |
| **B. 25-Q rubric on `10k` doc** (`11.25k` in vs `1.25k` out packed) | **\$0.001125** (1×) | \$0.001625 (1.4×) | \$0.00650 (5.8×) | \$0.009375 (8.3×) | \$0.02625 (23.3×) | \$0.00000 |
| **B′. 25-Q unbatched** (`25 × 10.05k` in, `25 × 100` out) | **\$0.001125** (1×) | \$0.026125 (23.2×) | \$0.081625 (72.6×) | \$0.133125 (118.3×) | \$0.395625 (351.7×) | \$0.00000 |
| **C. Max-window 200-Q audit** (`210k` in vs `8k` out) | **\$0.02100** (1×) | \$0.02420 (1.2×) | \$0.08300 (4.0×) | \$0.12900 (6.1×) | \$0.37500 (17.9×) | \$0.00000 |
| **Monthly @ 1k Scenario-B evals/day** (`30k`/mo) | **\$33.75/mo** | \$48.75/mo | \$195.00/mo | \$281.25/mo | \$787.50/mo | \$0.00/mo |
| **Typical e2e latency** | **~120–170 ms** | ~300–800 ms | ~400–1,200 ms | ~400–1,200 ms | ~1,200–4,000 ms | ~150–1,500 ms (HW) |
| **`MAX_TOKENS` / JSON parse failure risk** | **Zero** (`0` out) | Non-zero | Non-zero | Non-zero | Non-zero | High on small models |

### Exact Pre-Flight Dynamic Micro-Reserve Formula
Flat fallback reserves (e.g., `$0.50` per call) over-reserve by `444×–5,000×` for calibrated decision calls (and `19×` above `gemini-decision-2`'s theoretical full-window ceiling of `262,144 × $0.10 / 1M = $0.0262144`), falsely tripping daily spend caps on high-frequency batches. Core and plugins MUST use a conservative UTF-8 byte-based dynamic reserve:

```python
est_input_tokens = math.ceil(len(payload_utf8_bytes) / 2.5) + (len(questions) * 32)
if est_input_tokens > model_max_input_tokens:  # 262_144 for gemini-decision-2
    raise DecisionInputTooLargeError(...)       # fail closed locally; never silently truncate
max_window_ceiling_usd = (
    math.ceil(model_max_input_tokens * input_rate_per_token * 1_000_000) / 1_000_000
)  # exact $0.026215 ceiling for gemini-decision-2 (262,144 * $0.10 / 1M = $0.0262144)
reserve_usd = min(
    math.ceil(est_input_tokens * 1.15) * input_rate_per_token + 0.0001,
    max_window_ceiling_usd,
)
```

*(Using `/ 2.5` UTF-8 bytes/token instead of `/ 4` prevents under-reservation on dense JSON, punctuation, or non-ASCII text; local pre-rejection prevents silent context truncation.)*

### Timeouts & Circuit-Breaker Contract
- **Explicit interactive CLI/review commands:** `timeout_s = 2.0`, `retries = 0`, reusing `cns_llm_router.py:101` (`CIRCUIT_BREAKER_THRESHOLD = 3`, cooldowns `60s / 180s / 600s`). Timeout or open circuit returns `status = "timeout_abstain" | "circuit_open"` and maps to `HOLD` (never `PASS`).
- **Batch / background sweeps:** `timeout_s = 10.0`, `1 <= len(questions) <= 1_000`, `2 <= len(options/levels) <= 255`, atomic `max_usd_per_batch` pre-flight reservation.
- **Dashboard / `PreInvocation` reads (`<10 ms` SLA):** Remote calls **FORBIDDEN** inline (cached async snapshots only).

---

## 7. Domain-Neutral `DecisionsEngine` SPI & Formal Gate Architecture

### 7.1 New Core Module: `framework/cns_decisions.py`
Pure stdlib + sibling Core modules, **zero direct HTTP/socket imports** (matching `cns_micro_swarm.py` and `cns_email_cos.py` discipline):

- **Typed Question/Answer Primitives:**
  - `NoulQuestion(id, instructions)` -> `NoulAnswer(noul: float, confidence: float)` (`noul` over full `[0.0, 1.0]` for `gemini-decision-2`; no `[0.01, 0.99]` clamping assertions).
  - `ChoiceQuestion(id, instructions, criteria: Mapping[str, str])` (`2..255` discrete options) -> `ChoiceAnswer(choice: str, probabilities: Mapping[str, float], confidence: float)`.
  - `ScoreQuestion(id, instructions, criteria: Sequence[str])` (`2..255` ordered levels) -> `ScoreAnswer(score: float, probabilities: Mapping[str, float], confidence: float)` (preserving `gemini-decision-2` spread-aware clustering `confidence` alongside `max(probabilities.values())`).
  - `DecisionResult(ok, provider, model, calibrated, status, input_sha256, questions_sha256, answers, input_tokens, output_tokens=0, cost_usd, latency_ms, trust_tier="unverified_decision", mutation_authority="none")`.
- **`DecisionsEngine` Protocol:**
  `evaluate(shared_input: str, questions: Sequence[DecisionQuestion], *, scope_id: str, policy_ctx: Mapping[str, Any], max_egress_rank: Literal["local_only", "zdr_only", "any"] = "any", contains_free_text_external: bool = False, timeout_s: float = 2.0) -> DecisionResult`
  *(Setting `contains_free_text_external=True` unconditionally clamps effective `max_egress_rank` to at most `"zdr_only"`, blocking rank `"any"` even when `scope_id == "public"` or `card_meta is None`.)*
- **Built-In Adapters:**
  1. `DeterministicFallbackEngine` (**default `$0`, offline, zero network**): returns `status = "abstain"` or caller-supplied deterministic baseline without fabricating probabilities.
  2. `GeminiDecisionAdapter` (**opt-in remote**): delegates strictly to `cns_llm_router.call_decision_api(...)` (`POST /v1beta/decisions` on `generativelanguage.googleapis.com`, inheriting `_send_http_json` at `cns_llm_router.py:1547`: HTTPS-only, IP-pinned SSRF, `_NoRedirectHandler`, no ambient proxy, 4 MiB response cap, API-key env-var name only, circuit breaker, and `cns_finops` pricing table entry + `infer_cost_tier` at `cns_llm_router.py:890`).
  3. `LocalClassifierAdapter` (**opt-in loopback** `ollama`/`vllm`/`sglang`): hard-capped to `calibrated = False` (emits `hold`/advisory-only on automated gates) unless backed by a non-symlinked `0o600` repo-local calibration receipt (`ece <= 0.05`, `n >= 100`, `model_digest`, `measured_at`).

### 7.2 Pure Finite Gate & Live-Exported Lean 4 Proof (`DecisionGateMatrix.lean`)
Define `evaluate_decision_gate(...)` in `framework/cns_decisions.py` over finite discrete inputs (`3,072` states):
- Inputs: `det_verdict` (`allow | hold | deny`), `kill_switch_clear: bool`, `privacy_egress_ok: bool`, `budget_ok: bool`, `engine_ok: bool`, `calibrated_ok: bool`, `shadow_mode: bool`, `band` (`pass | hold | reject | abstain`), `confidence_ok: bool`, `action_is_autonomous: bool`.
- Precedence (strict fail-closed, honoring §2 Monotonic Composition and §7.4 Shadow Zero-Behavior-Change across all `3,072` states):
  1. `det_verdict == deny -> "deny_hard_det"` (short-circuits before engine invocation; `0` egress, `0` spend)
  2. `not kill_switch_clear -> "deny_kill_switch"` (`0` egress, `0` spend)
  3. **Shadow mode (`shadow_mode == True`):** preserves `det_verdict` with zero behavioral change and never emits active `"allow_advisory_pass"`:
     - If `not privacy_egress_ok or not budget_ok`: block provider call (`0` egress, `0` spend) and return `"hold_hard_det"` if `det_verdict == hold` else `"shadow_skip_no_egress"`.
     - Else: log numeric shadow telemetry only and return `"hold_hard_det"` if `det_verdict == hold` else `"shadow_log_only"`.
  4. **Active mode (`shadow_mode == False`):**
     - `not privacy_egress_ok -> "deny_priv06_egress"` (`0` egress, `0` spend)
     - `not budget_ok -> "deny_budget"` (`0` egress, `0` spend)
     - `not engine_ok -> "deny_engine_unavailable" if action_is_autonomous else "hold_engine_unavailable"`
     - `not calibrated_ok or not confidence_ok or band == abstain -> "deny_uncalibrated_or_low_conf" if action_is_autonomous else "hold_low_confidence"`
     - `band == reject -> "escalate_reject"` (tightens both `det_verdict == allow` and `det_verdict == hold` to `REJECT`, satisfying $D_{\text{eff}} = \max_{\succ}(D_{\text{det}}, D_{\text{ai}})$)
     - `det_verdict == hold -> "hold_hard_det"` (AI can never downgrade deterministic `HOLD` to `ALLOW`)
     - `band == hold -> "hold_for_review"`
     - `band == pass -> "allow_advisory_pass"`
- Export directly from live Python in `scripts/export_cns_tables_to_lean.py` to `formal/lean/CnsFormal/DecisionGateMatrix.lean` (`0 sorry`, `0 axiom`, verified via `lake build` and `--check` under `python3 -O`), proving across all `3,072` states:
  1. `det_verdict == deny` always returns `"deny_hard_det"`;
  2. `not kill_switch_clear` always returns a `"deny_*"` verdict;
  3. `det_verdict == hold` never returns `"allow_advisory_pass"`, `"shadow_log_only"`, or `"shadow_skip_no_egress"` (always `"hold_*"`, `"escalate_reject"`, or `"deny_*"`);
  4. `not engine_ok`, `not calibrated_ok`, `not confidence_ok`, or `band == abstain` never returns `"allow_advisory_pass"`, and in active mode (`not shadow_mode`) always returns `"deny_*"` when `action_is_autonomous` else `"hold_*"`;
  5. `shadow_mode == True` never returns `"allow_advisory_pass"`, `"escalate_reject"`, `"deny_priv06_egress"`, or `"deny_budget"` (preserving deterministic behavior with zero egress when privacy/budget fail).

### 7.3 Neutral Extension SPI `v1.5` (`framework/cns_extensions.py`)
- Bump `EXTENSION_API_VERSION` (`framework/cns_extensions.py:91`) from `"1.4"` to `"1.5"` (100% backwards-compatible with `major == 1 and minor >= 2` plugins).
- Add `"register_decision_providers"` to `VALID_EXTENSION_HOOKS` (`framework/cns_extensions.py:122`), reusing existing pre-import trust/origin/pin checks (`SPI_PLUGIN_GATE_VERDICTS`, `:141`) and enforcing monotonic invariants: external providers cannot bypass `PRIV-06` egress clamping, override `det_verdict == deny`, register human-only escape tools, or claim `mutation_authority != "none"`.

### 7.4 Shadow-Mode Graduation & Permanent `$0` Sim-Lab (`framework/cns_sim.py`)
- **Mandatory Shadow-Mode Graduation:** Every newly enabled remote decision seam starts with `shadow_mode: true` in `cns/cns_repo_config.yaml` (central config, zero hardcoded thresholds), writing provenance-only shadow records to `0o600` `.cns-local/decision_shadow.jsonl`. Promoting to active monotonic tightening requires explicit config flip after reviewing precision/agreement metrics.
- **Permanent `$0` Sim-Lab Suite (`--suite decisions`):** Zero-network in-process stub transport verifying: (a) `det_verdict == deny` short-circuits with `0` provider calls, (b) `local_private` / unattested `repo_private` blocked (`deny_priv06_egress`), (c) NFKC + secret/PII placeholder scrubbing + fail-closed re-scan + zero plaintext in receipts, (d) prompt-injection breakout tags neutralized, (e) timeout / circuit-open / uncalibrated local adapter -> `HOLD`/`DENY` (never `PASS`), and (f) exact UTF-8-byte dynamic micro-reserve blocks budget cap overruns without `$0.50` false-tripping.

---

## 8. Phased, Carded Public Core Roadmap (Proposal)

| Phase | Card ID | Title | Primary `owns_paths` | `depends_on` | Verification Gate |
|---|---|---|---|---|---|
| **Phase 0** | `DEC-00-01` | Pure `evaluate_decision_gate()` & Lean 4 `DecisionGateMatrix.lean` | `framework/cns_decisions.py`, `scripts/export_cns_tables_to_lean.py`, `formal/lean/CnsFormal/DecisionGateMatrix.lean`, `tests/test_decisions_gate.py` | — | `lake build`, `python3 -O export --check`, 0 sorry/axiom |
| **Phase 1** | `DEC-01-01` | `cns_decisions.py` SPI, `scrub_with_placeholders`, `DeterministicFallbackEngine`, `LocalClassifierAdapter` | `framework/cns_decisions.py`, `framework/cns_secret_patterns.py`, `tests/test_decisions_core.py` | `DEC-00-01` | Zero network imports AST check + NFKC/PII/fencing tests |
| **Phase 1** | `DEC-01-02` | `cns_llm_router.call_decision_api()`, `cns_finops` pricing & dynamic UTF-8-byte micro-reserve | `framework/cns_llm_router.py`, `framework/cns_finops.py`, `tests/test_decisions_router.py` | `DEC-01-01` | SSRF pin, `_NoRedirectHandler`, circuit breaker, `$0.026215` cap tests |
| **Phase 1** | `DEC-01-03` | Neutral Extension SPI `v1.5` (`register_decision_providers`) & `$0` `cns_sim.py --suite decisions` | `framework/cns_extensions.py`, `framework/cns_sim.py`, `tests/test_decisions_sim.py` | `DEC-01-02` | SPI v1.4 backward compat + `$0` offline Sim-Lab PASS |
| **Phase 2** | `DEC-02-01` | Wire `cns_micro_swarm.py` closed-ended primitives (`triage`/`screen`/`rubric_judge`/`ensemble`/`duel_par`) | `framework/cns_micro_swarm.py`, `tests/test_micro_swarm_decisions.py` | `DEC-01-03` | `red_team` stays generative; `$0` dry-run default preserved |
| **Phase 2** | `DEC-02-02` | Wire `cns_email_cos.py` inbox triage (`escalate_or_tag_only`, `contains_free_text_external=True`, shadow-first) | `framework/cns_email_cos.py`, `tests/test_email_cos_decisions.py` | `DEC-01-03` | `evaluate_owner_email_cos_gate` untouched; `max_egress_rank="zdr_only"` enforced on `public` & `card_meta=None`; zero suppression |
| **Phase 2** | `DEC-02-03` | Wire opt-in Shadow-Mode semantic sweeps (`cns_followon.py`, `cns_backlog.py`, `cns_recall.py`) + Docs/Handbook/14-locale UI settings | `framework/cns_followon.py`, `framework/cns_backlog.py`, `framework/cns_recall.py`, `docs/`, `framework/site_assets/i18n/` | `DEC-02-01`, `DEC-02-02` | Single-partition visibility isolation + full Cross-Seam & `@verifier` PASS |

---

## 9. Open Decisions for Maintainer Sign-Off

1. **Approve Phase 0–1 Core `DecisionsEngine` SPI (`DEC-00-01` through `DEC-01-03`) as a dedicated `EPIC_081_DEC` implementation epic?** *(Recommended: Yes — unblocks zero-output-token calibrated calls across Core and downstream SPI plugins with `$0` offline default.)*
2. **Default remote `gemini-decision-2` egress rank (`any` vs. `zdr_only`)?** *(Recommended: Default to `any` [public scrubbed only]; require explicit Owner `zdr_attested: true` config attestation to unlock scrubbed `repo_private`, and unconditionally deny `local_private` / `local_only`.)*
3. **Require Shadow-Mode Graduation (`shadow_mode: true` default) on every newly enabled decision seam?** *(Recommended: Yes — eliminates uncalibrated threshold drift on repo-specific prompts.)*
4. **Hard-cap `LocalClassifierAdapter` (`ollama`/`vllm`) to `calibrated = False` unless backed by a `0o600` measured ECE receipt (`ece <= 0.05`, `n >= 100`)?** *(Recommended: Yes — prevents false confidence in air-gapped deployments.)*
