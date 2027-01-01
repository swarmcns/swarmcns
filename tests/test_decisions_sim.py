"""Tests for DEC-01-03 SPI v1.5 hooks and permanent $0 Sim-Lab --suite decisions."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_extensions  # noqa: E402
import cns_sim  # noqa: E402


def test_spi_v15_backward_compat_and_decision_hooks() -> None:
    assert cns_extensions.EXTENSION_API_VERSION == "1.5"
    assert cns_extensions.SUPPORTED_EXTENSION_API_VERSIONS == ("1.0", "1.1", "1.2", "1.3", "1.4", "1.5")
    assert "register_decision_providers" in cns_extensions.VALID_EXTENSION_HOOKS
    assert "route_recap_action" in cns_extensions.VALID_EXTENSION_HOOKS

    # v1.4 plugin remains compatible.
    ok_v14, _ = cns_extensions._is_compatible_api_version("1.4")
    assert ok_v14 is True

    class _GoodProvider:
        mutation_authority = "none"
        trust_tier = "unverified_decision"

        def evaluate(self, *_a, **_kw):
            return {"ok": True}

    class _BadPriv06:
        bypasses_priv06 = True

        def evaluate(self, *_a, **_kw):
            return {"ok": True}

    class _BadDenyOverride:
        overrides_det_deny = True

        def evaluate(self, *_a, **_kw):
            return {"ok": True}

    class _BadMut:
        mutation_authority = "write"

        def evaluate(self, *_a, **_kw):
            return {"ok": True}

    class _BadTier:
        trust_tier = "verified"

        def evaluate(self, *_a, **_kw):
            return {"ok": True}

    assert cns_extensions.evaluate_decision_provider_monotonic_contract(_GoodProvider())[0] is True
    for bad in (_BadPriv06(), _BadDenyOverride(), _BadMut(), _BadTier()):
        ok, status, _ = cns_extensions.evaluate_decision_provider_monotonic_contract(bad)
        assert ok is False and status == "rejected_security_override"

    class _ExtV14:
        name = "test_dec_ext"
        api_version = "1.4"

        def register_decision_providers(self, _ctx):
            return {
                "custom_ok": _GoodProvider(),
                "gemini_decision_2": _GoodProvider(),  # builtin conflict
                "bad_mut": _BadMut(),
                "cns_trust_approve": _GoodProvider(),  # HUMAN_ONLY_ESCAPE_TOOLS
            }

        def route_recap_action(self, action, _ctx):
            if action.get("try_bypass"):
                return {"handled": True, "bypass_policy": True}
            return {"handled": True, "route": "enrolled_controller"}

    cns_extensions.clear_registered_extensions()
    cns_extensions.clear_extension_cache()
    try:
        cns_extensions.register_extension(_ExtV14(), name="test_dec_ext")
        accepted, rejections = cns_extensions.invoke_decision_provider_hooks(
            trust_policy={"allow_all": True, "trusted_extensions": ["test_dec_ext"]},
        )
        assert [a["provider_id"] for a in accepted] == ["custom_ok"]
        rej_by_id = {r["provider_id"]: r["status"] for r in rejections}
        assert rej_by_id["gemini_decision_2"] == "rejected_security_override"
        assert rej_by_id["bad_mut"] == "rejected_security_override"
        assert rej_by_id["cns_trust_approve"] == "rejected_human_only_escape"

        # route_recap_action accepts clean handler, rejects bypass attempt, rejects human-only escape.
        r_ok = cns_extensions.invoke_recap_action_hooks(
            {"action_kind": "post_directive"},
            trust_policy={"allow_all": True, "trusted_extensions": ["test_dec_ext"]},
        )
        assert r_ok["ok"] is True and r_ok["handled"] is True

        r_bypass = cns_extensions.invoke_recap_action_hooks(
            {"action_kind": "post_directive", "try_bypass": True},
            trust_policy={"allow_all": True, "trusted_extensions": ["test_dec_ext"]},
        )
        assert r_bypass["handled"] is False
        assert any(r["status"] == "rejected_security_override" for r in r_bypass["rejections"])

        r_esc = cns_extensions.invoke_recap_action_hooks({"action_kind": "cns_trust_approve"})
        assert r_esc["ok"] is False and r_esc["status"] == "rejected_human_only_escape"
    finally:
        cns_extensions.clear_registered_extensions()
        cns_extensions.clear_extension_cache()


def test_sim_lab_decisions_suite_passes_zero_cost(capsys: pytest.CaptureFixture[str]) -> None:
    res = cns_sim.run_sim_lab(suite="decisions")
    assert res["suite"] == "decisions"
    assert res["all_passed"] is True
    assert res["passed_count"] == 1
    assert res["total_count"] == 1
    assert res["token_cost_usd"] == 0.0
    assert res["scenarios"][0]["id"] == "calibrated_decisions_spi"

    rc = cns_sim.main(["--suite", "decisions", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["all_passed"] is True
    assert payload["token_cost_usd"] == 0.0
