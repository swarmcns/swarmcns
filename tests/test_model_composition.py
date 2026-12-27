"""Unit and integration tests for EPIC_069_A2A/S2-01 model composition and FinOps step-class breakdown."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
_FRAMEWORK_DIR = REPO_ROOT / "framework"
_AUTOPILOT_DIR = REPO_ROOT / "modules" / "autopilot"
for _p in (str(_FRAMEWORK_DIR), str(_AUTOPILOT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import autopilot  # noqa: E402
import cns_finops  # noqa: E402
import cns_models  # noqa: E402


def _make_repo(tmp_path: Path, cfg: dict | None = None) -> Path:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    if cfg is not None:
        (repo / "cns" / "cns_repo_config.yaml").write_text(
            yaml.safe_dump(cfg, sort_keys=False),
            encoding="utf-8",
        )
    return repo


def _local_cross_lab_profile() -> dict:
    return {
        "preset": "local_dual_lab",
        "baseline_model": "qwen2.5-coder:14b",
        "steps": {
            "triage_and_format": {"provider": "ollama", "model": "qwen2.5:7b"},
            "plan_and_architect": {"provider": "ollama", "model": "deepseek-r1:14b"},
            "implement": {"provider": "ollama", "model": "qwen2.5-coder:14b"},
            "blind_verify": {"provider": "ollama", "model": "deepseek-r1:14b"},
        },
    }


def _zdr_cross_lab_profile() -> dict:
    return {
        "preset": "zdr_dual_lab",
        "baseline_model": "claude-sonnet-4-6",
        "steps": {
            "triage_and_format": {"provider": "gemini", "model": "gemini-2.5-flash", "zdr_compliant": True},
            "plan_and_architect": {"provider": "anthropic", "model": "claude-sonnet-4-6", "zdr_compliant": True},
            "implement": {"provider": "anthropic", "model": "claude-sonnet-4-6", "zdr_compliant": True},
            "blind_verify": {"provider": "openai", "model": "gpt-5.4", "zdr_compliant": True},
        },
    }


# ---------------------------------------------------------------------------
# 1. Cross-Lab Resolution & Enforcement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "model", "expected_lab"),
    [
        ("gemini", "gemini-2.5-pro", "google"),
        ("openrouter", "google/gemini-2.5-flash", "google"),
        ("anthropic", "claude-sonnet-4-6", "anthropic"),
        ("openrouter", "anthropic/claude-opus-4-6:nitro", "anthropic"),
        ("openai", "gpt-5.4", "openai"),
        ("openai", "o4-mini", "openai"),
        ("xai", "grok-3", "xai"),
        ("openrouter", "x-ai/grok-4", "xai"),
        ("ollama", "qwen2.5-coder:14b", "qwen"),
        ("ollama", "deepseek-r1:14b", "deepseek"),
        ("ollama", "llama-3.3-70b", "meta"),
        ("mistral", "codestral-latest", "mistral"),
        ("openrouter", "openrouter/auto", "unknown"),
        ("openrouter", "openrouter/free", "unknown"),
    ],
)
def test_resolve_model_lab(provider: str, model: str, expected_lab: str) -> None:
    assert cns_models.resolve_model_lab(model, provider=provider) == expected_lab


@pytest.mark.parametrize(
    ("impl", "verify"),
    [
        ({"provider": "gemini", "model": "gemini-2.5-flash"}, {"provider": "gemini", "model": "gemini-2.5-pro"}),
        ({"provider": "anthropic", "model": "claude-sonnet-4-6"}, {"provider": "anthropic", "model": "claude-opus-4-6"}),
        ({"provider": "openai", "model": "gpt-5-mini"}, {"provider": "openai", "model": "gpt-5.4"}),
        (
            {"provider": "openrouter", "model": "anthropic/claude-sonnet-4-6"},
            {"provider": "anthropic", "model": "claude-opus-4-6"},
        ),
        ({"provider": "ollama", "model": "qwen2.5:14b"}, {"provider": "ollama", "model": "qwen2.5:32b"}),
    ],
)
def test_same_lab_blind_verify_rejected(impl: dict, verify: dict) -> None:
    profile = {
        "steps": {
            "triage_and_format": {"provider": "gemini", "model": "gemini-2.5-flash"},
            "plan_and_architect": copy.deepcopy(impl),
            "implement": impl,
            "blind_verify": verify,
        }
    }
    with pytest.raises(cns_models.ModelCompositionError) as exc_info:
        cns_models.validate_composition_profile(profile)
    assert exc_info.value.code == "same_lab_blind_verify"


def test_unknown_lab_fails_closed() -> None:
    profile = {
        "steps": {
            "triage_and_format": {"provider": "gemini", "model": "gemini-2.5-flash"},
            "plan_and_architect": {"provider": "anthropic", "model": "claude-sonnet-4-6"},
            "implement": {"provider": "openrouter", "model": "openrouter/auto"},
            "blind_verify": {"provider": "gemini", "model": "gemini-2.5-pro"},
        }
    }
    with pytest.raises(cns_models.ModelCompositionError) as exc_info:
        cns_models.validate_composition_profile(profile)
    assert exc_info.value.code == "unknown_lab"


def test_spoofed_explicit_lab_rejected() -> None:
    profile = {
        "steps": {
            "triage_and_format": {"provider": "gemini", "model": "gemini-2.5-flash"},
            "plan_and_architect": {"provider": "anthropic", "model": "claude-sonnet-4-6"},
            "implement": {"provider": "anthropic", "model": "claude-sonnet-4-6"},
            "blind_verify": {"provider": "anthropic", "model": "claude-opus-4-6", "lab": "openai"},
        }
    }
    with pytest.raises(cns_models.ModelCompositionError) as exc_info:
        cns_models.validate_composition_profile(profile)
    assert "contradicts" in str(exc_info.value)


def test_missing_and_unknown_step_classes_rejected() -> None:
    incomplete = {"steps": {"implement": {"provider": "anthropic", "model": "claude-sonnet-4-6"}}}
    with pytest.raises(cns_models.ModelCompositionError, match="missing required"):
        cns_models.validate_composition_profile(incomplete)

    extra = copy.deepcopy(cns_models.COMPOSITION_PRESETS["balanced_multi_lab"])
    extra["steps"]["deploy"] = {"provider": "openai", "model": "gpt-5.4"}
    with pytest.raises(cns_models.ModelCompositionError, match="Unknown step class"):
        cns_models.validate_composition_profile(extra)


# ---------------------------------------------------------------------------
# 2. Starter Presets & Idempotent Application via GitPlainStore
# ---------------------------------------------------------------------------


def test_all_starter_presets_valid_cross_lab() -> None:
    presets = cns_models.list_composition_presets()
    assert set(presets.keys()) == {"balanced_multi_lab", "budget_guarded", "high_assurance_cross_lab"}
    for name, spec in presets.items():
        validated = cns_models.validate_composition_profile(spec, profile_name=name)
        assert validated["cross_lab_verified"] is True
        assert validated["implement_lab"] != validated["blind_verify_lab"]
        assert set(validated["steps"].keys()) == set(cns_models.STEP_CLASSES)


def test_apply_composition_preset_idempotent_and_preserves_settings(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "repo_id": "test-comp",
            "push_policy": "no_push",
            "models": {
                "zdr_providers": ["anthropic", "openai"],
                "composition": {
                    "default_egress": "standard",
                    "scope_egress": {"local_private": "local_only"},
                    "egress_overrides": {"local_only": _local_cross_lab_profile()},
                },
            },
        },
    )

    # dry_run does not mutate disk
    dry = cns_models.apply_composition_preset(repo, "balanced_multi_lab", dry_run=True)
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert dry["changed"] is True
    assert dry["wrote"] is False
    before_text = (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    assert "balanced_multi_lab" not in before_text

    # first real apply writes config & preserves unrelated keys + egress settings
    first = cns_models.apply_composition_preset(repo, "balanced_multi_lab")
    assert first["changed"] is True
    assert first["wrote"] is True
    saved = yaml.safe_load((repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert saved["repo_id"] == "test-comp"
    assert saved["push_policy"] == "no_push"
    assert saved["models"]["zdr_providers"] == ["anthropic", "openai"]
    assert saved["models"]["composition"]["preset"] == "balanced_multi_lab"
    assert saved["models"]["composition"]["scope_egress"] == {"local_private": "local_only"}
    assert "local_only" in saved["models"]["composition"]["egress_overrides"]

    # second apply is strictly idempotent (no change, no write)
    text_after_first = (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    second = cns_models.apply_composition_preset(repo, "balanced_multi_lab")
    assert second["changed"] is False
    assert second["wrote"] is False
    assert (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8") == text_after_first


def test_apply_unknown_preset_raises(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, {"repo_id": "test"})
    with pytest.raises(cns_models.ModelCompositionError) as exc_info:
        cns_models.apply_composition_preset(repo, "does_not_exist")
    assert exc_info.value.code == "unknown_preset"


# ---------------------------------------------------------------------------
# 3. Multi-Scope Egress Constraints (local_only / zdr_only)
# ---------------------------------------------------------------------------


def test_local_only_scope_forbids_cloud_and_selects_local_override(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "repo_id": "egress-test",
            "models": {
                "composition": {
                    **copy.deepcopy(cns_models.COMPOSITION_PRESETS["balanced_multi_lab"]),
                    "preset": "balanced_multi_lab",
                    "scope_egress": {"local_private": "local_only"},
                }
            },
        },
    )

    # Without a local_only override, resolving local_private MUST fail closed (never leak to cloud)
    with pytest.raises(cns_models.ModelCompositionError) as exc_info:
        cns_models.resolve_composition_plan(repo, scope_id="local_private")
    assert exc_info.value.code == "egress_violation"

    # Public scope continues to use balanced_multi_lab cloud cross-lab plan
    pub_plan = cns_models.resolve_composition_plan(repo, scope_id="public")
    assert pub_plan["egress_policy"] == "standard"
    assert pub_plan["implement_lab"] == "anthropic"
    assert pub_plan["blind_verify_lab"] == "google"

    # Add compliant local_only override -> local_private resolves cleanly to local cross-lab pair
    cfg = yaml.safe_load((repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    cfg["models"]["composition"]["egress_overrides"] = {"local_only": _local_cross_lab_profile()}
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    local_plan = cns_models.resolve_composition_plan(repo, scope_id="local_private")
    assert local_plan["egress_policy"] == "local_only"
    assert local_plan["implement_lab"] == "qwen"
    assert local_plan["blind_verify_lab"] == "deepseek"
    assert all(step["is_local"] for step in local_plan["steps"].values())
    rendered = cns_models.format_composition_plan_text(local_plan)
    assert "egress=local_only" in rendered
    assert "[local]" in rendered


def test_local_only_candidates_filter_before_cross_lab_and_fail_closed(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, {"repo_id": "cand-test"})

    # Only one local lab + two cloud labs -> MUST NOT leak to cloud labs
    only_one_local = [
        {"provider": "ollama", "model": "qwen2.5-coder:14b"},
        {"provider": "anthropic", "model": "claude-sonnet-4-6"},
        {"provider": "openai", "model": "gpt-5.4"},
    ]
    with pytest.raises(cns_models.ModelCompositionError) as exc_info:
        cns_models.resolve_composition_plan(
            repo,
            egress_policy="local_only",
            candidates=only_one_local,
        )
    assert exc_info.value.code == "no_compliant_cross_lab_pair"

    # Two distinct local labs + cloud labs -> picks strictly local models
    two_local = [
        {"provider": "ollama", "model": "qwen2.5-coder:14b", "tier": "standard"},
        {"provider": "ollama", "model": "deepseek-r1:14b", "tier": "frontier"},
        {"provider": "anthropic", "model": "claude-opus-4-6", "tier": "frontier"},
    ]
    plan = cns_models.resolve_composition_plan(
        repo,
        egress_policy="local_only",
        candidates=two_local,
    )
    assert all(step["is_local"] for step in plan["steps"].values())
    assert {plan["implement_lab"], plan["blind_verify_lab"]} == {"qwen", "deepseek"}


def test_zdr_only_scope_and_mount_egress_monotonicity(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "repo_id": "zdr-test",
            "storage": {
                "mounts": {
                    "vault": {
                        "backend": "companion_git",
                        "path": str(tmp_path / "vault"),
                        "default_scope": "mount:vault",
                        "egress_policy": "local_only",
                    },
                    "partner": {
                        "backend": "companion_git",
                        "path": str(tmp_path / "partner"),
                        "default_scope": "mount:partner",
                        "egress_policy": "zdr_only",
                    },
                }
            },
            "models": {
                "composition": {
                    **copy.deepcopy(cns_models.COMPOSITION_PRESETS["balanced_multi_lab"]),
                    "preset": "balanced_multi_lab",
                    "egress_overrides": {
                        "zdr_only": _zdr_cross_lab_profile(),
                        "local_only": _local_cross_lab_profile(),
                    },
                }
            },
        },
    )

    # mount:partner enforces zdr_only
    partner_plan = cns_models.resolve_composition_plan(repo, scope_id="mount:partner")
    assert partner_plan["egress_policy"] == "zdr_only"
    assert all(step["zdr_compliant"] for step in partner_plan["steps"].values())

    # mount:vault enforces local_only even if caller passes weaker explicit egress_policy="zdr_only"
    vault_plan = cns_models.resolve_composition_plan(
        repo,
        scope_id="mount:vault",
        egress_policy="zdr_only",
    )
    assert vault_plan["egress_policy"] == "local_only"
    assert all(step["is_local"] for step in vault_plan["steps"].values())

    # Bare cloud preset without ZDR attestation MUST fail closed under zdr_only
    with pytest.raises(cns_models.ModelCompositionError) as exc_info:
        cns_models.validate_composition_profile(
            cns_models.COMPOSITION_PRESETS["balanced_multi_lab"],
            egress_policy="zdr_only",
        )
    assert exc_info.value.code == "egress_violation"

    # Repo-level zdr_providers allows attested providers
    zdr_ok = cns_models.validate_composition_profile(
        cns_models.COMPOSITION_PRESETS["balanced_multi_lab"],
        egress_policy="zdr_only",
        zdr_providers=["gemini", "anthropic"],
    )
    assert zdr_ok["egress_policy"] == "zdr_only"


def test_unrecognized_egress_policy_fails_closed(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, {"repo_id": "bad-egress"})
    with pytest.raises(cns_models.ModelCompositionError) as exc_info:
        cns_models.resolve_composition_plan(repo, egress_policy="yolo_open")
    assert exc_info.value.code == "invalid_egress_policy"


# ---------------------------------------------------------------------------
# 4. FinOps Step-Class Attribution & Savings Leaderboard
# ---------------------------------------------------------------------------


def test_finops_step_class_leaderboard_and_savings(tmp_path: Path) -> None:
    repo = _make_repo(
        tmp_path,
        {
            "repo_id": "finops-sc",
            "models": {
                "composition": {
                    **copy.deepcopy(cns_models.COMPOSITION_PRESETS["balanced_multi_lab"]),
                    "preset": "balanced_multi_lab",
                }
            },
        },
    )

    now = 1_798_000_000.0
    # Triage on cheap gemini-2.5-flash ($0.30/1M in, $2.50/1M out) vs baseline claude-sonnet-4-6 ($3/1M in, $15/1M out)
    r1 = cns_finops.record_explicit_usage(
        repo,
        card_uid="EPIC_001_TST/S1-01",
        tool="antigravity",
        model="gemini-2.5-flash",
        input_tokens=100_000,
        output_tokens=10_000,
        step_class="triage_and_format",
        source_fingerprint="fp-sc-1",
        now_epoch=now,
    )
    assert r1["event"]["step_class"] == "triage_and_format"

    # Implement on baseline claude-sonnet-4-6 (savings == $0.0)
    r2 = cns_finops.record_explicit_usage(
        repo,
        card_uid="EPIC_001_TST/S1-01",
        tool="claude",
        model="claude-sonnet-4-6",
        input_tokens=100_000,
        output_tokens=20_000,
        step_class="implement",
        source_fingerprint="fp-sc-2",
        now_epoch=now + 10,
    )
    assert r2["event"]["step_class"] == "implement"

    # Blind verify on gemini-2.5-pro ($1.25/1M in, $10/1M out) vs baseline claude-sonnet-4-6
    r3 = cns_finops.record_explicit_usage(
        repo,
        card_uid="EPIC_001_TST/S1-01",
        tool="antigravity",
        model="gemini-2.5-pro",
        input_tokens=50_000,
        output_tokens=10_000,
        step_class="blind_verify",
        source_fingerprint="fp-sc-3",
        now_epoch=now + 20,
    )
    assert r3["event"]["step_class"] == "blind_verify"

    # Invalid step_class rejected loudly
    with pytest.raises(ValueError, match="Invalid step_class"):
        cns_finops.record_explicit_usage(
            repo,
            card_uid="EPIC_001_TST/S1-01",
            model="gemini-2.5-flash",
            input_tokens=1000,
            step_class="magic_step",
            now_epoch=now + 30,
        )

    sc_lb = cns_finops.build_step_class_leaderboard(repo, now_epoch=now + 60)
    assert sc_lb["baseline_model"] == "claude-sonnet-4-6"
    assert sc_lb["baseline_pricing_known"] is True
    by_sc = {r["step_class"]: r for r in sc_lb["rows"]}
    assert set(by_sc.keys()) == {"triage_and_format", "implement", "blind_verify"}

    # triage: actual = 0.03 + 0.025 = 0.055; baseline = 0.30 + 0.15 = 0.45; savings = 0.395
    assert by_sc["triage_and_format"]["actual_cost_usd"] == pytest.approx(0.055, abs=1e-5)
    assert by_sc["triage_and_format"]["baseline_cost_usd"] == pytest.approx(0.45, abs=1e-5)
    assert by_sc["triage_and_format"]["savings_usd"] == pytest.approx(0.395, abs=1e-5)
    assert by_sc["triage_and_format"]["savings_pct"] > 80.0

    # implement on baseline: savings ~ 0
    assert by_sc["implement"]["savings_usd"] == pytest.approx(0.0, abs=1e-5)

    # blind_verify: actual = 0.0625 + 0.10 = 0.1625; baseline = 0.15 + 0.15 = 0.30; savings = 0.1375
    assert by_sc["blind_verify"]["actual_cost_usd"] == pytest.approx(0.1625, abs=1e-5)
    assert by_sc["blind_verify"]["baseline_cost_usd"] == pytest.approx(0.30, abs=1e-5)
    assert by_sc["blind_verify"]["savings_usd"] == pytest.approx(0.1375, abs=1e-5)

    # Summary totals
    assert sc_lb["summary"]["total_savings_usd"] == pytest.approx(0.5325, abs=1e-5)
    assert sc_lb["summary"]["total_tokens"] == 290_000

    # Also exposed inside standard compute_finops_leaderboard
    std_lb = cns_finops.compute_finops_leaderboard(repo, now_epoch=now + 60)
    assert "by_step_class" in std_lb
    assert {r["step_class"] for r in std_lb["by_step_class"]} == {"triage_and_format", "implement", "blind_verify"}

    rendered = cns_finops.format_step_class_leaderboard_text(sc_lb)
    assert "triage_and_format:" in rendered
    assert "TOTAL:" in rendered
    assert "baseline=claude-sonnet-4-6" in rendered


def test_finops_step_class_unpriced_baseline_and_priv06(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, {"repo_id": "priv-sc"})
    # Mark EPIC_002_PRV as private via front matter
    priv_epic_meta = repo / "specs" / "EPIC_002_PRV" / "_cns"
    priv_card_dir = priv_epic_meta / "work"
    priv_card_dir.mkdir(parents=True, exist_ok=True)
    (priv_epic_meta / "EPIC.md").write_text(
        "---\nid: EPIC_002_PRV\ntitle: Private Epic\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    (priv_card_dir / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Private card\nvisibility: local_private\nstatus: in_progress\n---\n",
        encoding="utf-8",
    )
    now = 1_798_000_000.0
    cns_finops.record_explicit_usage(
        repo,
        card_uid="EPIC_002_PRV/S1-01",
        model="gemini-2.5-flash",
        input_tokens=10_000,
        output_tokens=1000,
        step_class="implement",
        source_fingerprint="fp-priv-1",
        now_epoch=now,
    )

    pub_lb = cns_finops.build_step_class_leaderboard(repo, include_private=False, now_epoch=now + 5)
    assert pub_lb["rows"] == []
    assert pub_lb["summary"]["redacted_private_events"] == 1

    # Unpriced baseline model must return None savings (never fabricate $0.00)
    unp_lb = cns_finops.build_step_class_leaderboard(
        repo,
        include_private=True,
        baseline_model="totally-unknown-model-xyz",
        now_epoch=now + 5,
    )
    assert unp_lb["baseline_pricing_known"] is False
    assert unp_lb["rows"][0]["baseline_cost_usd"] is None
    assert unp_lb["rows"][0]["savings_usd"] is None


# ---------------------------------------------------------------------------
# 5. Autopilot Integration (Opt-In, Zero Behavior Change When Unconfigured)
# ---------------------------------------------------------------------------


def test_autopilot_step_class_route_opt_in_and_fail_closed(tmp_path: Path) -> None:
    unconfigured_repo = _make_repo(tmp_path / "u", {"repo_id": "no-comp"})
    assert autopilot.resolve_autopilot_step_class_route(unconfigured_repo) is None

    configured_repo = _make_repo(
        tmp_path / "c",
        {
            "repo_id": "with-comp",
            "models": {
                "composition": {
                    **copy.deepcopy(cns_models.COMPOSITION_PRESETS["balanced_multi_lab"]),
                    "preset": "balanced_multi_lab",
                    "scope_egress": {"local_private": "local_only"},
                }
            },
        },
    )
    impl_r = autopilot.resolve_autopilot_step_class_route(
        configured_repo, step_class="implement", scope_id="public"
    )
    ver_r = autopilot.resolve_autopilot_step_class_route(
        configured_repo, step_class="blind_verify", scope_id="public"
    )
    assert impl_r is not None and impl_r["ok"] is True
    assert ver_r is not None and ver_r["ok"] is True
    assert impl_r["model_lab"] != ver_r["model_lab"]
    assert impl_r["model_lab"] == "anthropic"
    assert ver_r["model_lab"] == "google"

    # local_private without local_only override fails closed in Autopilot helper
    denied = autopilot.resolve_autopilot_step_class_route(
        configured_repo, step_class="implement", scope_id="local_private"
    )
    assert denied is not None
    assert denied["ok"] is False
    assert denied["gate_decision"] == "deny_model_composition:egress_violation"


def test_non_local_meta_router_cannot_spoof_explicit_lab() -> None:
    profile = copy.deepcopy(cns_models.COMPOSITION_PRESETS["balanced_multi_lab"])
    profile["steps"]["blind_verify"] = {
        "provider": "openrouter",
        "model": "openrouter/auto",
        "lab": "google",
    }
    with pytest.raises(cns_models.ModelCompositionError) as ei:
        cns_models.validate_composition_profile(profile)
    assert ei.value.code == "unknown_lab"
