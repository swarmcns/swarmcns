# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for DEC-02-01: wiring closed-ended cns_micro_swarm primitives to DecisionsEngine."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from typing import Any, Mapping, Sequence

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_decisions  # noqa: E402
import cns_micro_swarm  # noqa: E402
import cns_security  # noqa: E402


def _init_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    return repo


def _permit_spend(repo: Path) -> None:
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "action_policy.yaml").write_text(
        "schema_version: 1\n"
        "default_effect: deny\n"
        "rules:\n"
        "  - id: allow-spend\n"
        "    effect: permit\n"
        "    effect_classes: [spend]\n"
        "    tools: [cns_micro_swarm_run]\n",
        encoding="utf-8",
    )


class _StubDecisionsEngine:
    """In-process DecisionsEngine test double (zero network)."""

    def __init__(
        self,
        *,
        provider: str = "gemini",
        model: str = "gemini-decision-2",
        calibrated: bool = True,
        ok: bool = True,
        status: str = "ok",
        answers_factory: Any = None,
        cost_usd: float = 0.0002,
        input_tokens: int = 120,
        error: str = "",
    ) -> None:
        self.provider = provider
        self.model = model
        self.calibrated = calibrated
        self.ok = ok
        self.status = status
        self._answers_factory = answers_factory
        self.cost_usd = cost_usd
        self.input_tokens = input_tokens
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def evaluate(
        self,
        shared_input: str,
        questions: Sequence[cns_decisions.DecisionQuestion],
        *,
        scope_id: str,
        policy_ctx: Mapping[str, Any],
        max_egress_rank: str = "any",
        contains_free_text_external: bool = False,
        timeout_s: float = 2.0,
    ) -> cns_decisions.DecisionResult:
        self.calls.append(
            {
                "shared_input": shared_input,
                "questions": list(questions),
                "scope_id": scope_id,
                "policy_ctx": dict(policy_ctx),
                "max_egress_rank": max_egress_rank,
                "contains_free_text_external": contains_free_text_external,
                "timeout_s": timeout_s,
            }
        )
        answers = self._answers_factory(questions) if (self.ok and self._answers_factory) else {}
        return cns_decisions.DecisionResult(
            ok=self.ok,
            provider=self.provider,
            model=self.model,
            calibrated=self.calibrated,
            status=self.status,
            input_sha256=cns_decisions.canonical_input_sha256(shared_input),
            questions_sha256=cns_decisions.canonical_questions_sha256(questions),
            answers=answers,
            input_tokens=self.input_tokens if self.ok else 0,
            output_tokens=0,
            cost_usd=self.cost_usd if self.ok else 0.0,
            latency_ms=12.5,
            egress_rank=max_egress_rank,
            error=self.error,
        )


def _sample_answers_for(primitive: str, *, band: str = "pass", conf: float = 0.92):
    def _factory(questions: Sequence[cns_decisions.DecisionQuestion]) -> dict[str, cns_decisions.DecisionAnswer]:
        out: dict[str, cns_decisions.DecisionAnswer] = {}
        if primitive == "triage":
            lbl = {"pass": "p2", "hold": "needs_human", "reject": "p0"}[band]
            nh = 0.8 if band == "hold" else 0.1
            out["label"] = cns_decisions.ChoiceAnswer(
                id="label", choice=lbl, probabilities={lbl: conf}, confidence=conf
            )
            out["needs_human"] = cns_decisions.NoulAnswer(id="needs_human", noul=nh, confidence=conf)
        elif primitive == "screen":
            verdict = {"pass": "pass", "hold": "uncertain", "reject": "reject"}[band]
            score = {"pass": 3.5, "hold": 2.0, "reject": 0.5}[band]
            out["verdict"] = cns_decisions.ChoiceAnswer(
                id="verdict", choice=verdict, probabilities={verdict: conf}, confidence=conf
            )
            out["score"] = cns_decisions.ScoreAnswer(
                id="score", score=score, probabilities={"3": conf}, confidence=conf
            )
        elif primitive == "rubric_judge":
            verdict = {"pass": "accept", "hold": "borderline", "reject": "reject"}[band]
            score = {"pass": 4.0, "hold": 2.5, "reject": 1.0}[band]
            out["verdict"] = cns_decisions.ChoiceAnswer(
                id="verdict", choice=verdict, probabilities={verdict: conf}, confidence=conf
            )
            out["score"] = cns_decisions.ScoreAnswer(
                id="score", score=score, probabilities={"4": conf}, confidence=conf
            )
            for q in questions:
                if q.id.startswith("criterion_"):
                    out[q.id] = cns_decisions.NoulAnswer(
                        id=q.id, noul=0.9 if q.id == "criterion_0" else 0.2, confidence=conf
                    )
        elif primitive == "ensemble":
            vote = {"pass": "accept", "hold": "abstain", "reject": "reject"}[band]
            out["vote"] = cns_decisions.ChoiceAnswer(
                id="vote", choice=vote, probabilities={vote: conf}, confidence=conf
            )
            out["evidence_sufficient"] = cns_decisions.NoulAnswer(
                id="evidence_sufficient", noul=0.9, confidence=conf
            )
        elif primitive == "duel_par":
            verdict = {"pass": "solved", "hold": "partial", "reject": "unsolved"}[band]
            score = {"pass": 3.0, "hold": 1.5, "reject": 0.0}[band]
            out["verdict"] = cns_decisions.ChoiceAnswer(
                id="verdict", choice=verdict, probabilities={verdict: conf}, confidence=conf
            )
            out["score"] = cns_decisions.ScoreAnswer(
                id="score", score=score, probabilities={"3": conf}, confidence=conf
            )
        return out

    return _factory


@pytest.mark.parametrize("primitive", sorted(cns_micro_swarm.CLOSED_ENDED_DECISION_PRIMITIVES))
def test_closed_ended_primitives_dispatch_and_quarantine(tmp_path: Path, primitive: str) -> None:
    repo = _init_git_repo(tmp_path)
    _permit_spend(repo)
    engine = _StubDecisionsEngine(answers_factory=_sample_answers_for(primitive, band="pass"))

    res = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive=primitive,
        items=[{"agent_id": "a1", "prompt": "Evaluate this benign work item."}],
        opt_in=True,
        dry_run=False,
        decision_engine=engine,
        shadow_mode=False,
        persist_summary=False,
    )

    assert res["ok"] is True
    assert res["dispatch_backend"] == "decisions"
    assert res["gate_decision"] == "dispatch_execute"
    assert res["total_output_tokens"] == 0
    assert res["network_calls"] == 1
    assert len(engine.calls) == 1
    item_res = res["results"][0]
    assert item_res.ok is True
    assert item_res.status == "ok"
    assert item_res.decision_gate_verdict == "allow_advisory_pass"
    assert item_res.output_tokens == 0
    assert item_res.trust_tier == cns_security.MICRO_SWARM_TRUST_TIER
    assert item_res.mutation_authority == "none"
    assert item_res.parsed_output is not None
    assert "<untrusted_micro_swarm" in item_res.fenced_text
    assert 'trust_tier="unverified_micro_swarm"' in item_res.fenced_text


def test_red_team_remains_strictly_generative(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    _permit_spend(repo)
    engine = _StubDecisionsEngine()

    assert cns_micro_swarm.is_closed_ended_decision_primitive("red_team") is False
    for prim in ("triage", "screen", "rubric_judge", "ensemble", "duel_par"):
        assert cns_micro_swarm.is_closed_ended_decision_primitive(prim) is True

    with pytest.raises(cns_micro_swarm.MicroSwarmError) as exc_build:
        cns_micro_swarm.build_decision_questions_for_primitive("red_team")
    assert exc_build.value.code == "primitive_generative_only"

    with pytest.raises(cns_micro_swarm.MicroSwarmError) as exc_est:
        cns_micro_swarm.estimate_micro_swarm_cost(
            "red_team", [{"agent_id": "a1", "prompt": "hi"}], use_decisions=True
        )
    assert exc_est.value.code == "primitive_generative_only"

    with pytest.raises(cns_micro_swarm.MicroSwarmError) as exc_run1:
        cns_micro_swarm.run_micro_swarm(
            repo,
            primitive="red_team",
            items=[{"agent_id": "a1", "prompt": "audit code"}],
            opt_in=True,
            dry_run=False,
            use_decisions=True,
        )
    assert exc_run1.value.code == "primitive_generative_only"

    with pytest.raises(cns_micro_swarm.MicroSwarmError) as exc_run2:
        cns_micro_swarm.run_micro_swarm(
            repo,
            primitive="red_team",
            items=[{"agent_id": "a1", "prompt": "audit code"}],
            opt_in=True,
            dry_run=False,
            decision_engine=engine,
        )
    assert exc_run2.value.code == "primitive_generative_only"
    assert len(engine.calls) == 0

    # Generative path stays completely intact for red_team free-text findings.
    def _gen_call(**_kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "text": json.dumps(
                {
                    "severity": "high",
                    "finding": "Missing length bound check before buffer copy.",
                    "reproduction_hint": "Supply a payload exceeding 64 KiB.",
                }
            ),
            "input_tokens": 30,
            "output_tokens": 25,
            "cost_usd": 0.0,
        }

    gen_res = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="red_team",
        items=[{"agent_id": "rt1", "prompt": "review parser"}],
        opt_in=True,
        dry_run=False,
        llm_callable=_gen_call,
        persist_summary=False,
    )
    assert gen_res["ok"] is True
    assert gen_res["results"][0].parsed_output["finding"].startswith("Missing length bound")
    assert gen_res["total_output_tokens"] == 25


def test_zero_network_dry_run_default_and_micro_reserve_estimate(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("triage", band="pass"))

    res_default = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "a1", "prompt": "check item"}],
        decision_engine=engine,
        persist_summary=False,
    )
    assert res_default["ok"] is True
    assert res_default["mode"] == "dry_run"
    assert res_default["gate_decision"] == "dry_run_only"
    assert res_default["network_calls"] == 0
    assert res_default["total_cost_usd"] == 0.0
    assert res_default["estimate"]["estimated_output_tokens"] == 0
    assert len(engine.calls) == 0

    res_explicit_dry = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "a1", "prompt": "check item"}],
        opt_in=True,
        dry_run=True,
        decision_engine=engine,
        persist_summary=False,
    )
    assert res_explicit_dry["mode"] == "dry_run"
    assert res_explicit_dry["network_calls"] == 0
    assert len(engine.calls) == 0

    # Paid estimate uses dynamic micro-reserve (far below $0.50 flat fallback).
    est = cns_micro_swarm.estimate_micro_swarm_cost(
        "triage",
        [{"agent_id": "a1", "prompt": "short triage text"}],
        is_paid=True,
        use_decisions=True,
        repo_root=repo,
    )
    assert est["dispatch_backend"] == "decisions"
    assert est["estimated_output_tokens"] == 0
    assert est["pricing_source"] == "finops_pricing"
    assert 0.0 < est["estimated_cost_usd"] < 0.01

    # Oversized input rejected locally in estimate (no silent truncation).
    huge_text = "x" * (cns_decisions.DECISION_MAX_INPUT_TOKENS * 3)
    est_big = cns_micro_swarm.estimate_micro_swarm_cost(
        "triage",
        [{"agent_id": "big1", "prompt": huge_text}],
        is_paid=True,
        use_decisions=True,
        repo_root=repo,
    )
    assert est_big["within_caps"] is False
    assert any("decision_input_too_large" in e for e in est_big["cap_errors"])


def test_deterministic_fallback_default_and_shadow_mode_0600_log(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    _permit_spend(repo)
    secret_marker = "DO_NOT_PERSIST_PLAINTEXT_MARKER_98765"

    # Default shadow_mode=True + offline DeterministicFallbackEngine default.
    res_shadow = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "fb1", "prompt": f"Check item {secret_marker}"}],
        opt_in=True,
        dry_run=False,
        use_decisions=True,
        persist_summary=False,
    )
    assert res_shadow["ok"] is True
    assert res_shadow["decision_shadow_mode"] is True
    assert res_shadow["decision_provider"] == "deterministic_fallback"
    assert res_shadow["network_calls"] == 0
    assert res_shadow["total_cost_usd"] == 0.0
    assert res_shadow["total_output_tokens"] == 0
    assert res_shadow["decision_shadow_log_count"] == 1
    item_res = res_shadow["results"][0]
    assert item_res.decision_gate_verdict == "shadow_log_only"
    assert item_res.status == "shadow_log_only"
    assert item_res.decision_calibrated is False
    assert item_res.parsed_output is None

    shadow_file = repo / cns_decisions.SHADOW_LOG_REL_PATH
    assert shadow_file.exists()
    mode = stat.S_IMODE(os.stat(shadow_file).st_mode)
    assert mode == 0o600
    raw = shadow_file.read_text(encoding="utf-8")
    assert secret_marker not in raw
    rec = json.loads(raw.strip().splitlines()[-1])
    assert rec["seam"] == "micro_swarm:triage"
    assert rec["output_tokens"] == 0
    assert rec["gate_verdict"] == "shadow_log_only"
    assert rec["provider"] == "deterministic_fallback"

    # Active mode with DeterministicFallbackEngine fails closed to HOLD / DENY.
    res_active_hold = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "fb2", "prompt": "check item"}],
        opt_in=True,
        dry_run=False,
        use_decisions=True,
        shadow_mode=False,
        decision_action_is_autonomous=False,
        persist_summary=False,
    )
    assert res_active_hold["ok"] is False
    assert res_active_hold["results"][0].decision_gate_verdict == "hold_engine_unavailable"

    res_active_deny = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "fb3", "prompt": "check item"}],
        opt_in=True,
        dry_run=False,
        use_decisions=True,
        shadow_mode=False,
        decision_action_is_autonomous=True,
        persist_summary=False,
    )
    assert res_active_deny["ok"] is False
    assert res_active_deny["results"][0].decision_gate_verdict == "deny_engine_unavailable"


def test_shadow_mode_zero_behavior_change_and_no_egress_skip(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    _permit_spend(repo)
    engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("screen", band="reject"))

    # Shadow mode never emits active escalate_reject or allow_advisory_pass.
    res = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="screen",
        items=[
            {"agent_id": "allow-item", "prompt": "ok item", "metadata": {"det_verdict": "allow"}},
            {"agent_id": "hold-item", "prompt": "held item", "metadata": {"det_verdict": "hold"}},
            {"agent_id": "deny-item", "prompt": "denied item", "metadata": {"det_verdict": "deny"}},
        ],
        opt_in=True,
        dry_run=False,
        decision_engine=engine,
        shadow_mode=True,
        persist_summary=False,
    )
    by_id = {r.agent_id: r for r in res["results"]}
    assert by_id["allow-item"].decision_gate_verdict == "shadow_log_only"
    assert by_id["allow-item"].ok is True
    assert by_id["hold-item"].decision_gate_verdict == "hold_hard_det"
    assert by_id["hold-item"].ok is False
    assert by_id["deny-item"].decision_gate_verdict == "deny_hard_det"
    assert by_id["deny-item"].ok is False
    # det_verdict == deny must short-circuit with zero engine call.
    assert len(engine.calls) == 2

    # contains_free_text_external=True without ZDR attestation skips egress in shadow mode.
    engine2 = _StubDecisionsEngine(answers_factory=_sample_answers_for("screen", band="pass"))
    res_no_egress = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="screen",
        items=[{"agent_id": "ext1", "prompt": "external free-text message"}],
        opt_in=True,
        dry_run=False,
        decision_engine=engine2,
        shadow_mode=True,
        contains_free_text_external=True,
        persist_summary=False,
    )
    assert res_no_egress["decision_egress_rank"] == "zdr_only"
    assert res_no_egress["results"][0].decision_gate_verdict == "shadow_skip_no_egress"
    assert res_no_egress["network_calls"] == 0
    assert res_no_egress["total_cost_usd"] == 0.0
    assert len(engine2.calls) == 0


def test_active_mode_monotonic_gate_and_priv06_enforcement(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    _permit_spend(repo)

    # AI PASS cannot lower deterministic HOLD.
    pass_engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("triage", band="pass"))
    res_hold = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "h1", "prompt": "held", "metadata": {"det_verdict": "hold"}}],
        opt_in=True,
        dry_run=False,
        decision_engine=pass_engine,
        shadow_mode=False,
        persist_summary=False,
    )
    assert res_hold["results"][0].decision_gate_verdict == "hold_hard_det"
    assert res_hold["results"][0].ok is False

    # AI REJECT tightens deterministic ALLOW.
    rej_engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("triage", band="reject"))
    res_rej = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "r1", "prompt": "urgent regression"}],
        opt_in=True,
        dry_run=False,
        decision_engine=rej_engine,
        shadow_mode=False,
        persist_summary=False,
    )
    assert res_rej["results"][0].decision_gate_verdict == "escalate_reject"
    assert res_rej["results"][0].ok is False
    assert res_rej["results"][0].parsed_output["label"] == "p0"

    # Low confidence -> hold_low_confidence (interactive) / deny_uncalibrated_or_low_conf (auto).
    low_engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("screen", band="pass", conf=0.4))
    res_low = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="screen",
        items=[{"agent_id": "l1", "prompt": "ambiguous"}],
        opt_in=True,
        dry_run=False,
        decision_engine=low_engine,
        shadow_mode=False,
        persist_summary=False,
    )
    assert res_low["results"][0].decision_gate_verdict == "hold_low_confidence"
    res_low_auto = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="screen",
        items=[{"agent_id": "l2", "prompt": "ambiguous"}],
        opt_in=True,
        dry_run=False,
        decision_engine=low_engine,
        shadow_mode=False,
        decision_action_is_autonomous=True,
        persist_summary=False,
    )
    assert res_low_auto["results"][0].decision_gate_verdict == "deny_uncalibrated_or_low_conf"

    # contains_free_text_external=True blocks active remote egress without ZDR, passes with ZDR.
    ext_engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("screen", band="pass"))
    res_ext_deny = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="screen",
        items=[{"agent_id": "e1", "prompt": "external prose"}],
        opt_in=True,
        dry_run=False,
        decision_engine=ext_engine,
        shadow_mode=False,
        contains_free_text_external=True,
        persist_summary=False,
    )
    assert res_ext_deny["results"][0].decision_gate_verdict == "deny_priv06_egress"
    assert len(ext_engine.calls) == 0

    res_ext_zdr = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="screen",
        items=[{"agent_id": "e2", "prompt": "external prose"}],
        opt_in=True,
        dry_run=False,
        decision_engine=ext_engine,
        shadow_mode=False,
        contains_free_text_external=True,
        decision_policy_ctx={"zdr_attested": True, "zdr_policy_ref": "policy://zdr-test"},
        persist_summary=False,
    )
    assert res_ext_zdr["ok"] is True
    assert ext_engine.calls[0]["max_egress_rank"] == "zdr_only"
    assert ext_engine.calls[0]["contains_free_text_external"] is True

    # Remote local_private scope is blocked by Lean #117 before engine call.
    priv_engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("screen", band="pass"))
    res_priv = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="screen",
        items=[{"agent_id": "p1", "prompt": "secret local note", "scope_id": "local_private"}],
        opt_in=True,
        dry_run=False,
        decision_engine=priv_engine,
        shadow_mode=False,
        persist_summary=False,
    )
    assert res_priv["ok"] is False
    assert res_priv["gate_decision"] == "deny_priv06_remote_scope"
    assert len(priv_engine.calls) == 0


def test_rubric_criteria_ensemble_options_secret_scrub_and_kill_switch(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    _permit_spend(repo)

    # Rubric criteria populate criteria_met from calibrated NoulAnswers.
    rub_engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("rubric_judge", band="pass"))
    res_rub = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="rubric_judge",
        items=[{"agent_id": "rj1", "prompt": "evaluate draft"}],
        opt_in=True,
        dry_run=False,
        decision_engine=rub_engine,
        shadow_mode=False,
        rubric_criteria=["soundness", "clarity"],
        persist_summary=False,
    )
    assert res_rub["ok"] is True
    assert res_rub["results"][0].parsed_output["criteria_met"] == ["soundness"]

    # Custom ensemble options + invalid option key rejection.
    qs = cns_micro_swarm.build_decision_questions_for_primitive(
        "ensemble", decision_options={"alpha_1": "First choice", "beta-2": "Second choice"}
    )
    assert list(qs[0].criteria.keys()) == ["alpha_1", "beta-2"]
    with pytest.raises(cns_micro_swarm.MicroSwarmSchemaError):
        cns_micro_swarm.build_decision_questions_for_primitive(
            "ensemble", decision_options={"bad option!": "Invalid key"}
        )

    # Secrets and enclave URIs are scrubbed before reaching DecisionsEngine.
    scrub_engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("triage", band="pass"))
    fake_secret = "sk-" + "A" * 32
    res_scrub = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "s1", "prompt": f"token={fake_secret} uri=cns+enc://vault/item1"}],
        opt_in=True,
        dry_run=False,
        decision_engine=scrub_engine,
        shadow_mode=False,
        persist_summary=False,
    )
    sent = scrub_engine.calls[0]["shared_input"]
    assert fake_secret not in sent
    assert "cns+enc://vault/item1" not in sent
    assert res_scrub["redaction_count"] >= 2

    # Kill switch blocks dispatch with zero engine calls.
    ks_engine = _StubDecisionsEngine(answers_factory=_sample_answers_for("triage", band="pass"))
    res_ks = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "k1", "prompt": "blocked"}],
        opt_in=True,
        dry_run=False,
        decision_engine=ks_engine,
        shadow_mode=False,
        kill_switch_check=lambda: True,
        persist_summary=False,
    )
    assert res_ks["ok"] is False
    assert res_ks["gate_decision"] == "deny_kill_switch_active"
    assert len(ks_engine.calls) == 0


def test_local_classifier_adapter_uncalibrated_capped_to_hold(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    _permit_spend(repo)

    def _local_stub(**_kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "input_tokens": 50,
            "answers": {
                "label": {"choice": "p2", "probabilities": {"p2": 0.95}, "confidence": 0.95},
                "needs_human": {"noul": 0.05, "confidence": 0.95},
            },
        }

    local_engine = cns_decisions.LocalClassifierAdapter(
        base_url="http://127.0.0.1:11434",
        model="local-triage",
        receipt_path=None,  # Missing 0o600 ECE receipt -> calibrated=False.
        caller=_local_stub,
    )
    res = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "loc1", "prompt": "classify local note", "scope_id": "local_private"}],
        opt_in=True,
        dry_run=False,
        decision_engine=local_engine,
        shadow_mode=False,
        persist_summary=False,
    )
    assert res["ok"] is False
    assert res["network_calls"] == 0
    assert res["total_cost_usd"] == 0.0
    assert res["results"][0].decision_calibrated is False
    assert res["results"][0].decision_gate_verdict == "hold_low_confidence"


def test_wall_timeout_routes_through_decision_gate_and_userinfo_local_url_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_git_repo(tmp_path)
    _permit_spend(repo)

    # Force deadline expiry deterministically (0 remaining seconds).
    ticks = iter([100.0, 200.0, 200.0, 200.0, 200.0, 200.0])
    monkeypatch.setattr(cns_micro_swarm.time, "monotonic", lambda: next(ticks, 200.0))

    eng = _StubDecisionsEngine()
    res_shadow = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "t1", "prompt": "classify me", "scope_id": "public"}],
        opt_in=True,
        dry_run=False,
        decision_engine=eng,
        shadow_mode=True,
        caps={"wall_timeout_seconds": 1.0},
        persist_summary=False,
    )
    assert res_shadow["results"][0].decision_gate_verdict == "shadow_log_only"
    assert res_shadow["results"][0].ok is True
    assert eng.calls == []

    # Active mode with expired deadline fails closed with wall_timeout_exceeded.
    ticks2 = iter([100.0, 200.0, 200.0, 200.0, 200.0, 200.0])
    monkeypatch.setattr(cns_micro_swarm.time, "monotonic", lambda: next(ticks2, 200.0))
    res_active = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "t2", "prompt": "classify me", "scope_id": "public"}],
        opt_in=True,
        dry_run=False,
        decision_engine=eng,
        shadow_mode=False,
        caps={"wall_timeout_seconds": 1.0},
        persist_summary=False,
    )
    assert res_active["results"][0].ok is False
    assert res_active["results"][0].status == "wall_timeout_exceeded"
    assert res_active["results"][0].decision_gate_verdict == "hold_engine_unavailable"
    assert eng.calls == []

    # Non-loopback userinfo URL inside LocalClassifierAdapter must NOT be treated as loopback.
    spoof_calls: list[int] = []

    def _spoof_caller(**_kw: Any) -> dict[str, Any]:
        spoof_calls.append(1)
        return {"ok": True, "input_tokens": 10, "answers": {}}

    spoof = cns_decisions.LocalClassifierAdapter(
        base_url="http://127.0.0.1@evil.example.com:11434",
        model="local-triage",
        caller=_spoof_caller,
    )
    res_spoof = cns_micro_swarm.run_micro_swarm(
        repo,
        primitive="triage",
        items=[{"agent_id": "s1", "prompt": "local secret", "scope_id": "local_private"}],
        opt_in=True,
        dry_run=False,
        decision_engine=spoof,
        shadow_mode=False,
        persist_summary=False,
    )
    assert res_spoof["ok"] is False
    assert spoof_calls == []
    assert res_spoof["mode"] == "denied"
    assert res_spoof["gate_decision"] in ("deny_priv06_egress", "deny_remote_local_private") or "local_private" in res_spoof.get("error", "")
