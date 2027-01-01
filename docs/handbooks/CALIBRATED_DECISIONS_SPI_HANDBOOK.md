# Calibrated Decisions SPI & Monotonic Semantic Sweeps Handbook

This handbook explains how SwarmCNS™ separates deterministic governance from optional calibrated semantic classification, and how teams enable shadow-first semantic sweeps safely at zero default cost. It is written for both newcomers evaluating optional semantic helpers and platform engineers configuring remote providers, privacy boundaries, or custom extension plugins.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

SwarmCNS keeps every security, privacy, approval, access-control, destructive-guard, and spend-cap decision strictly deterministic. A probabilistic model can never replace, override, or weaken those hard rules.

The Calibrated Decisions Service Provider Interface (SPI) adds an optional, zero-output-token middle tier between brittle regular expressions and expensive generative JSON prompts. Instead of generating prose, a calibrated decision engine evaluates closed-ended binary probabilities, discrete choices, and ordered scores over one shared input payload in a single pass.

By default, every seam runs offline with a zero-dollar deterministic fallback engine and zero network calls. When you opt into a provider, every new seam starts in **Shadow Mode**, writing numeric-only provenance receipts without changing existing behavior until your team reviews measured agreement metrics.

Key non-destructive guarantees include:

- **Tighten-only monotonic composition:** Calibrated signals may flag candidates, escalate priority, or tighten an eligible pass into a review hold, but they can never suppress an alert, downgrade severity, or clear a deterministic block.
- **Zero mutation authority:** Every decision result is tagged as an unverified decision with no mutation authority, meaning it can never edit cards, write knowledge-graph edges, or execute external actions.
- **Fail-closed privacy lattice:** Local-private and opaque scopes never leave the machine, and external free-text inputs clamp unconditionally to zero-data-retention attested endpoints.
- **Zero inline UI latency:** Interactive dashboards and sub-10 ms read paths never invoke remote decision APIs inline; sweeps run only on explicit commands or background batches.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

The table below shows where teams commonly enable optional calibrated semantic sweeps and how deterministic safeguards remain sovereign.

| Role or Team | Trigger | Practical Outcome | Safety Boundary |
|---|---|---|---|
| **Backlog maintainer** | Periodic reconciliation audit of deferred cards against completed work | Flags paraphrased duplicates that lexical title overlap misses | Runs per visibility partition only; local-private stays offline lexical |
| **Release coordinator** | Session-end harvest of untagged prose follow-on bullets | Suggests follow-on category, severity escalation, and semantic duplicate hints | Tag-and-escalate only; never drops or downgrades explicit severity |
| **Knowledge steward** | Explicit recall drift audit over a single FTS visibility partition | Surfaces candidate contradictions, superseding notes, and decision drift | Single partition only; never writes graph edges automatically |
| **Plan reviewer** | Optional acceptance-criteria check before sign-off | Scores AC testability and flags missing threat-model sections | Advisory only; never overrides digest approvals or hard gates |
| **Inbox operator** | Post-quarantine async triage of newly persisted intake drops | Adds noise, category, and prompt-injection alert tags after quarantine write | Free-text external clamp forces ZDR-only egress; quarantine stays locked |
| **Air-gapped engineer** | Local classifier deployment on loopback inference | Runs closed-ended classification without internet egress | Treated as uncalibrated unless backed by a strict local ECE receipt |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Imagine a repository maintainer preparing for a quarterly cleanup across sixty deferred backlog items and forty completed cards. Lexical overlap catches exact keyword matches, but it misses pairs phrased differently—such as a deferred card requesting single-sign-on session timeout hardening and a completed card covering idle token expiry.

1. **Offline dry run:** Running the audit with default settings uses the offline fallback engine, records zero network calls, and costs `$0.00`.
2. **Shadow-mode enablement:** The maintainer opts into a remote calibrated decision provider with Shadow Mode enabled (the default). Public candidate pairs are scrubbed with deterministic placeholders and evaluated inside one batched request with zero output tokens.
3. **Provenance-only logging:** SwarmCNS appends a numeric-only JSONL entry to local private storage with input and question SHA-256 digests, token counts, cost, latency, gate verdict, and calibrated probabilities—never raw card text.
4. **Human review:** After reviewing shadow precision against known duplicates, the maintainer sees three high-confidence overlap candidates and decides which deferred items to close or promote using normal deterministic workflows.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

Follow these steps to verify the offline simulation suite, inspect the formal gate checks, and enable shadow-first semantic sweeps deliberately.

### Step 1: Run the offline decisions simulation suite

Confirm that every privacy clamp, scrubbing rule, injection fence, fail-closed timeout, and dynamic micro-reserve cap passes locally with zero network access.

```sh
# Run the permanent $0 offline simulation suite for calibrated decisions
~/.cns/bin/cns sim-lab --suite decisions
```

### Step 2: Check the formal decision-gate matrix

SwarmCNS exports its pure 3,072-state finite decision gate directly from live Python code into a machine-checked Lean 4 specification. Run the drift check to confirm the exported table matches the active implementation.

```sh
# Verify the Lean 4 decision-gate table matches live Python logic
python3 -O scripts/export_cns_tables_to_lean.py --check
```

### Step 3: Run a single-partition recall drift audit

By default, the drift audit inspects the public partition offline with zero graph mutations. Never mix public and private partitions in a single sweep.

```sh
# Audit the public partition offline (advisory flags only, edges_written=0)
python3 -c "import sys; sys.path.insert(0, 'framework'); import cns_recall; print(cns_recall.audit_drift_with_decisions('.'))"
```

### Step 4: Configure Shadow-Mode defaults in your repository config

Keep tunable decision controls centralized in repository configuration rather than hardcoding thresholds in scripts. Keep Shadow Mode enabled until you measure agreement on your own workload.

```yaml
decisions:
  provider: deterministic_fallback
  shadow_mode: true
  max_egress_rank: zdr_only
  zdr_attested: false
  zdr_policy_ref: ""
  owner_authorized_remote_private: false
  interactive_timeout_s: 2.0
  batch_timeout_s: 10.0
```

### Step 5: Promote a local loopback classifier only with measured calibration

If you run a loopback model on localhost, SwarmCNS treats it as uncalibrated until you supply a non-symlinked, owner-only calibration receipt measuring expected calibration error on at least 100 labeled samples.

```sh
# Restrict the local calibration receipt to owner read/write only
chmod 0600 .cns-local/local_calibration_receipt.json
```

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### Core Seam Coverage & Hard Deterministic Boundaries

Every semantic seam is opt-in and preserves its corresponding hard deterministic gate untouched.

| Seam | Module | Function / Entry Point | Question Primitives | Default Mode | Hard Deterministic Gate (Never AI) |
|---|---|---|---|---|---|
| Micro-swarm closed primitives | `framework/cns_micro_swarm.py` | Closed-ended primitives (`triage`, `screen`, `rubric_judge`, `ensemble`, `duel_par`) | `noul`, `choice`, `score` | Offline `$0`, shadow-first | Dispatch gate, remote privacy clamping, red-team stays generative |
| Owner inbox triage | `framework/cns_email_cos.py` | `triage_inbox_item_with_router` | `choice`, `noul`, `score` | Offline `$0`, shadow-first, ZDR-clamped | SPF/DKIM/DMARC/owner/loop/replay authentication gate |
| Backlog duplicate sweep | `framework/cns_backlog.py` | `audit_overlap_with_decisions` | Batched `noul` | Offline `$0`, shadow-first | `evaluate_backlog_promotion_gate` |
| Follow-on semantic dedup & tagging | `framework/cns_followon.py` | `classify_and_dedup_followons_with_decisions` | Batched `choice`, `noul` | Offline `$0`, shadow-first, tag/escalate only | `evaluate_followon_triage_gate` |
| Recall drift audit | `framework/cns_recall.py` | `audit_drift_with_decisions` | Batched `noul` (`contradicts`, `supersedes`, `drifted_from_decision`) | Offline `$0`, shadow-first, single partition | `ViewerContext` clearance and dual-table FTS isolation |
| Plan AC advisory review | `framework/cns_plan_gate.py` | `review_plan_ac_with_decisions` | `score`, `noul` | Offline `$0`, shadow-first, advisory only | `evaluate_plan_and_qa_gate` digest & override checks |
| Post-quarantine intake tagger | `framework/cns_intake.py` | `tag_quarantined_intake_with_decisions` | `noul`, `choice` | Offline `$0`, shadow-first, ZDR-clamped | `evaluate_inbox_quarantine_gate`, `evaluate_email_intake_gate` |

Action policy checks, blind review RAM-only mounts, sub-10 ms attention/control read paths, scale advisor thresholds, router budget/SSRF checks, and extension trust pinning remain permanently offline and deterministic.

### External Egress Lattice & Three-Stage Pre-Egress Scrubber

Remote providers only receive payloads that pass both the egress lattice check and the three-stage scrubber.

| Egress Rank | Numeric Order | Allowed Remote Scope | Required Attestation |
|---|---:|---|---|
| `local_only` | `0` | None (loopback or offline fallback only) | Always allowed locally; remote HTTPS unconditionally denied |
| `zdr_only` | `1` | Scrubbed `public` or scrubbed `repo_private` | Explicit `zdr_attested: true` plus pinned `zdr_policy_ref`; `repo_private` also requires `owner_authorized_remote_private: true` |
| `any` | `2` | Scrubbed `public` structured inputs only | Denied whenever `contains_free_text_external` is true (clamped down to `zdr_only`) |

Before any payload leaves the scrubber:

1. **Normalization:** Strip ANSI/OSC/bidi/zero-width/tag characters, apply Unicode NFKC normalization, and re-sanitize to defeat fullwidth breakout tags.
2. **Deterministic placeholder substitution:** Replace credentials, enclave URIs, URLs, SSNs, Luhn-valid payment card numbers, email addresses, and US phone numbers with ephemeral per-request tokens (`[URL_1]`, `[SSN_1]`, `[PAN_1]`, `[EMAIL_1]`, `[PHONE_1]`). Reverse maps remain strictly in memory and are discarded immediately.
3. **Zero-exemption fail-closed re-scan:** Re-run credential and PII scanners with zero exemptions. Any residual hit aborts egress before invoking a provider.

Deterministic regexes cannot guarantee redaction of arbitrary free-form person or organization names inside unstructured external messages. Workloads processing arbitrary external prose—such as email triage and post-quarantine intake tagging—always enforce zero-data-retention attestation or loopback-only execution.

### Question, Answer & Result Contracts

All primitives live in `framework/cns_decisions.py` with zero direct HTTP, socket, or SSL imports. Remote calls delegate strictly to `framework/cns_llm_router.py` (`call_decision_api`), inheriting IP-pinned SSRF protection, redirect blocking, a 4 MiB response cap, and circuit breaking (`CIRCUIT_BREAKER_THRESHOLD = 3`).

| Primitive | Key Fields | Constraints |
|---|---|---|
| `NoulQuestion` / `NoulAnswer` | `id`, `instructions` -> `noul`, `confidence` | Probabilities span `[0.0, 1.0]` |
| `ChoiceQuestion` / `ChoiceAnswer` | `id`, `instructions`, `criteria` mapping -> `choice`, `probabilities`, `confidence` | `2..255` discrete options |
| `ScoreQuestion` / `ScoreAnswer` | `id`, `instructions`, `criteria` sequence -> `score`, `probabilities`, `confidence` | `2..255` ordered levels; preserves spread-aware confidence |
| `DecisionResult` | `ok`, `provider`, `model`, `calibrated`, `status`, SHA-256 digests, `input_tokens`, `output_tokens=0`, `cost_usd`, `latency_ms` | Hard-locked `trust_tier="unverified_decision"` and `mutation_authority="none"` |

### FinOps Dynamic Micro-Reserve Formula

Calibrated decision models bill only input tokens with zero output tokens. To avoid falsely tripping daily spend caps with flat generative fallback reserves, SwarmCNS computes a conservative UTF-8 byte-based pre-flight reserve:

```python
est_input_tokens = math.ceil(len(payload_utf8_bytes) / 2.5) + (num_questions * 32)
if est_input_tokens > model_max_input_tokens:
    raise DecisionInputTooLargeError(...)
max_window_ceiling_usd = (
    math.ceil(model_max_input_tokens * input_rate_per_token * 1_000_000) / 1_000_000
)
reserve_usd = min(
    math.ceil(est_input_tokens * 1.15) * input_rate_per_token + 0.0001,
    max_window_ceiling_usd,
)
```

For `gemini-decision-2` (`$0.10 / 1M` input tokens, `$0.00` output tokens, `262,144`-token context limit), the exact full-window ceiling is `$0.026215`. Inputs exceeding the token limit are rejected locally before any network request rather than silently truncated.

### Built-In Adapters & Local Calibration Receipt

| Adapter | Default | Network | Calibration Rule |
|---|---|---|---|
| `DeterministicFallbackEngine` | Yes | None (`$0.00`) | Returns `status="abstain"` without fabricating probabilities |
| `GeminiDecisionAdapter` | Opt-in | HTTPS via `cns_llm_router.call_decision_api` | Uses `timeout_s=2.0` (interactive) or `10.0` (batch) |
| `LocalClassifierAdapter` | Opt-in | Loopback only (`127.0.0.1`, `::1`, `localhost`) | `calibrated=False` unless non-symlinked `0o600` receipt has `ece <= 0.05`, `n >= 100`, matching `model_digest`, and `measured_at` |

### Shadow-Mode Provenance JSONL Schema

Shadow records are appended to `.cns-local/decision_shadow.jsonl` with strict `0o600` permissions (refusing symlinks) and an allowlisted schema that omits all raw input text:

- `timestamp`, `seam`, `provider`, `model`, `status`, `gate_verdict`, `egress_rank`
- `input_sha256`, `questions_sha256`
- `input_tokens`, `output_tokens` (always `0`), `cost_usd`, `latency_ms`
- `calibrated`, `calibration_version`
- `answers_summary` (numeric probabilities, scores, and choice labels only)

### Extension SPI Support

Extension API v1.5 registers the `register_decision_providers` hook alongside existing plugin trust and origin pinning. External providers cannot bypass privacy egress clamping, override deterministic denials, or claim mutation authority.

### Troubleshooting

- **`shadow_skip_no_egress` or `deny_priv06_egress`:** Check `partition_scope` / `scope_id`, confirm `local_private` is not targeting a remote provider, and verify `zdr_attested: true` plus `zdr_policy_ref` for `zdr_only` or external free-text seams.
- **Cross-partition refusal in recall or backlog sweeps:** Ensure every document or candidate pair matches the single requested partition before calling the sweep; never combine public and private items in one batch.
- **Local adapter stays uncalibrated:** Confirm the receipt file is a regular non-symlinked file with mode `0o600`, `ece <= 0.05`, `n >= 100`, and an exact `model_digest` match.
- **Post-quarantine tagger raises `IntakeQuarantineError`:** Persist the intake drop first so `drop_result["quarantine"]` is `True` and `card_id` is populated before invoking the tagger.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Model Routing & API Keys Handbook](MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- [Plugin SPI & External Extensions Handbook](PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md)
- [Micro-Swarms, Topology & Cache Affinity Handbook](MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)
- [Inbox Triage & Email Bridge Handbook](INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)
- [Recall Triggers & Bakeoff Handbook](RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- [Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md)
- [Security Policy](../../SECURITY.md)
- [SwarmCNS Vocabulary](../VOCABULARY.md)

[↑ Back to Top](#table-of-contents)
