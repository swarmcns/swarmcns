"""Unit and regression tests for FinOps ``billing_mode`` preset (S1-01, v2.6.3).

Covers:
1. ``cns_config.load_finops_config()`` default and case/strip normalization.
2. ``cns_config.validate_finops_config()`` acceptance and fail-closed validation.
3. ``cns_finops.resolve_finops_billing_mode()`` precedence and invalid override errors.
4. ``compute_finops_leaderboard()`` / ``build_finops_leaderboard()`` summary metadata,
   repo config vs explicit override precedence, and 100% numeric backward compatibility.
5. ``format_leaderboard_text()`` and ``format_share_card()`` subscription mode rendering.
6. MCP ``cns_finops_leaderboard`` schema, handler parity, invalid input fail-closed,
   and ``cns://finops`` resource repo-config default propagation.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_config  # noqa: E402
import cns_finops  # noqa: E402
import cns_mcp  # noqa: E402


def _init_repo_with_billing_mode(tmp_path: Path, name: str, billing_mode: str | None = None) -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    if billing_mode is not None:
        (repo / "cns" / "cns_repo_config.yaml").write_text(
            f"finops:\n  billing_mode: {billing_mode}\n",
            encoding="utf-8",
        )
    return repo


def _write_ledger(repo: Path, events: list[dict[str, Any]]) -> None:
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "usage_ledger.json").write_text(
        json.dumps({"version": 1, "events": events}),
        encoding="utf-8",
    )


def _sample_events(now: float) -> list[dict[str, Any]]:
    return [
        {
            "card_uid": "",
            "tool": "antigravity",
            "model": "gemini-4-neon-high",
            "tokens": 10000,
            "input_tokens": 2000,
            "output_tokens": 1000,
            "cache_read_tokens": 7000,
            "cache_denom_tokens": 9000,
            "cost_usd": 1.25,
            "cost_source": "estimated_fallback",
            "kind": "usage",
            "ts_epoch": now - 600.0,
        },
    ]


# ---------------------------------------------------------------------------
# 1. Config defaults & validation
# ---------------------------------------------------------------------------


def test_finops_config_billing_mode_defaults_and_normalization() -> None:
    assert cns_config.DEFAULT_FINOPS_BILLING_MODE == "api"
    assert cns_config.VALID_FINOPS_BILLING_MODES == ("api", "subscription")

    assert cns_config.load_finops_config(None)["billing_mode"] == "api"
    assert cns_config.load_finops_config({})["billing_mode"] == "api"
    assert cns_config.load_finops_config({"finops": {}})["billing_mode"] == "api"
    assert cns_config.load_finops_config({"finops": {"billing_mode": None}})["billing_mode"] == "api"
    assert cns_config.load_finops_config({"finops": {"billing_mode": "subscription"}})["billing_mode"] == "subscription"
    assert cns_config.load_finops_config({"finops": {"billing_mode": "  Subscription  "}})["billing_mode"] == "subscription"
    assert cns_config.load_finops_config({"finops": {"billing_mode": " API "}})["billing_mode"] == "api"

    # Invalid values fall back safely to strict default 'api' in loader.
    for bad in ("", "local", "enterprise", 123, True, ["subscription"]):
        assert cns_config.load_finops_config({"finops": {"billing_mode": bad}})["billing_mode"] == "api"


@pytest.mark.parametrize(
    "valid_mode",
    [None, "api", "subscription", "API", "  Subscription  "],
)
def test_validate_finops_config_accepts_valid_billing_mode(valid_mode: Any) -> None:
    assert cns_config.validate_finops_config({"finops": {"billing_mode": valid_mode}}) == []


@pytest.mark.parametrize(
    "invalid_mode",
    ["", "   ", "local", "pro", "ultra", True, False, 42, ["api"]],
)
def test_validate_finops_config_rejects_invalid_billing_mode(invalid_mode: Any) -> None:
    errors = cns_config.validate_finops_config({"finops": {"billing_mode": invalid_mode}})
    assert any("finops.billing_mode" in err for err in errors), f"Expected billing_mode error for {invalid_mode!r}, got {errors}"


# ---------------------------------------------------------------------------
# 2. Resolver & leaderboard precedence / backward compatibility
# ---------------------------------------------------------------------------


def test_resolve_finops_billing_mode_precedence_and_errors(tmp_path: Path) -> None:
    repo_default = _init_repo_with_billing_mode(tmp_path, "repo_default", None)
    repo_sub = _init_repo_with_billing_mode(tmp_path, "repo_sub", "subscription")

    assert cns_finops.resolve_finops_billing_mode(repo_default) == "api"
    assert cns_finops.resolve_finops_billing_mode(repo_sub) == "subscription"
    assert cns_finops.resolve_finops_billing_mode(repo_sub, billing_mode="api") == "api"
    assert cns_finops.resolve_finops_billing_mode(repo_default, billing_mode="  SUBSCRIPTION ") == "subscription"

    for bad in ("", "  ", "local", "invalid", True, 99):
        with pytest.raises(ValueError, match="Invalid billing_mode"):
            cns_finops.resolve_finops_billing_mode(repo_default, billing_mode=bad)  # type: ignore[arg-type]


def test_leaderboard_billing_mode_fields_precedence_and_numeric_parity(tmp_path: Path) -> None:
    now = time.time()
    repo_default = _init_repo_with_billing_mode(tmp_path, "lb_default", None)
    _write_ledger(repo_default, _sample_events(now))

    lb_api = cns_finops.compute_finops_leaderboard(repo_default, now_epoch=now)
    assert lb_api["billing_mode"] == "api"
    assert lb_api["filters"]["billing_mode"] == "api"
    assert lb_api["summary"]["billing_mode"] == "api"
    assert lb_api["summary"]["is_subscription_mode"] is False
    assert lb_api["summary"]["cost_basis"] == "api_billed_or_estimated"
    assert lb_api["summary"]["cost_display_label"] == "USD"

    lb_sub = cns_finops.build_finops_leaderboard(
        repo_default,
        now_epoch=now,
        billing_mode="  Subscription ",
    )
    assert lb_sub["billing_mode"] == "subscription"
    assert lb_sub["filters"]["billing_mode"] == "subscription"
    assert lb_sub["summary"]["billing_mode"] == "subscription"
    assert lb_sub["summary"]["is_subscription_mode"] is True
    assert lb_sub["summary"]["cost_basis"] == "api_equivalent_estimate"
    assert lb_sub["summary"]["cost_display_label"] == "API-equiv est."

    # All numeric dollar/token/cache fields remain 100% intact across toggle.
    for key in (
        "verified_cost_usd",
        "rework_cost_usd",
        "unattributed_cost_usd",
        "estimated_cost_usd",
        "total_cost_usd",
        "total_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "cache_denom_tokens",
        "cache_hit_ratio",
        "cache_hit_pct",
    ):
        assert lb_sub["summary"][key] == lb_api["summary"][key]
    assert lb_sub["rows"] == lb_api["rows"]

    # Repo config default = subscription, explicit override = api.
    repo_sub = _init_repo_with_billing_mode(tmp_path, "lb_repo_sub", "subscription")
    _write_ledger(repo_sub, _sample_events(now))
    lb_repo_sub = cns_finops.compute_finops_leaderboard(repo_sub, now_epoch=now)
    assert lb_repo_sub["summary"]["billing_mode"] == "subscription"
    assert lb_repo_sub["summary"]["is_subscription_mode"] is True

    lb_override_api = cns_finops.compute_finops_leaderboard(repo_sub, now_epoch=now, billing_mode="api")
    assert lb_override_api["summary"]["billing_mode"] == "api"
    assert lb_override_api["summary"]["is_subscription_mode"] is False

    with pytest.raises(ValueError, match="Invalid billing_mode"):
        cns_finops.compute_finops_leaderboard(repo_default, now_epoch=now, billing_mode="local")


# ---------------------------------------------------------------------------
# 3. Text & share-card formatting
# ---------------------------------------------------------------------------


def test_format_leaderboard_text_and_share_card_subscription_mode(tmp_path: Path) -> None:
    now = time.time()
    repo = _init_repo_with_billing_mode(tmp_path, "fmt_repo", "subscription")
    _write_ledger(repo, _sample_events(now))

    lb_sub = cns_finops.compute_finops_leaderboard(repo, now_epoch=now)
    txt_sub = cns_finops.format_leaderboard_text(lb_sub)
    assert "billing_mode=subscription" in txt_sub
    assert "total_tokens=10000" in txt_sub
    assert "cache_hit=77.8%" in txt_sub
    assert "API-equiv est." in txt_sub
    assert "cost_per_card(API-equiv est.)=" in txt_sub

    lb_api = cns_finops.compute_finops_leaderboard(repo, now_epoch=now, billing_mode="api")
    txt_api = cns_finops.format_leaderboard_text(lb_api)
    assert "billing_mode=subscription" not in txt_api
    assert "API-equiv est." not in txt_api
    assert "cache_hit=77.8%" in txt_api

    share_sub = cns_finops.format_share_card(lb_sub, repo_root=repo, anonymize=True)
    assert "subscription" in share_sub
    assert "API-equiv est." in share_sub

    share_api = cns_finops.format_share_card(lb_api, repo_root=repo, anonymize=True)
    assert "Billing Mode:** `subscription`" not in share_api

    # Unmetered row in subscription mode still renders No telemetry (never $0.0000).
    repo_unmetered = _init_repo_with_billing_mode(tmp_path, "fmt_unmetered", "subscription")
    _write_ledger(
        repo_unmetered,
        [
            {
                "card_uid": "",
                "tool": "antigravity",
                "model": "unknown-unpriced-model",
                "tokens": 500,
                "cost_usd": 0.0,
                "cost_source": "unattributed",
                "kind": "usage",
                "ts_epoch": now - 60.0,
            }
        ],
    )
    lb_unm = cns_finops.compute_finops_leaderboard(repo_unmetered, now_epoch=now)
    txt_unm = cns_finops.format_leaderboard_text(lb_unm)
    assert "billing_mode=subscription" in txt_unm
    assert "No telemetry" in txt_unm
    assert "$0.0000" not in txt_unm


# ---------------------------------------------------------------------------
# 4. MCP tool schema, handler parity & resource default
# ---------------------------------------------------------------------------


def test_mcp_finops_leaderboard_billing_mode_parity(tmp_path: Path) -> None:
    now = time.time()
    repo = _init_repo_with_billing_mode(tmp_path, "mcp_repo", "subscription")
    _write_ledger(repo, _sample_events(now))

    tool_spec = cns_mcp._build_tool_registry()["cns_finops_leaderboard"]
    assert tool_spec.input_schema["additionalProperties"] is False
    bm_schema = tool_spec.input_schema["properties"]["billing_mode"]
    assert bm_schema["type"] == "string"
    assert bm_schema["enum"] == ["api", "subscription"]

    srv = cns_mcp.EosMcpServer(repo, profile="readonly", agent="ro-agent")

    def _call(args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        resp = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "cns_finops_leaderboard", "arguments": args},
            }
        )
        assert resp is not None
        res = resp["result"]
        text = res["content"][0]["text"]
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = {"raw": text}
        return bool(res.get("isError")), payload

    # Omitting billing_mode respects repo config ('subscription').
    is_err, lb_default = _call({})
    assert is_err is False
    assert lb_default["billing_mode"] == "subscription"
    assert lb_default["summary"]["is_subscription_mode"] is True
    assert lb_default["summary"]["cost_basis"] == "api_equivalent_estimate"
    assert lb_default["summary"]["cost_display_label"] == "API-equiv est."
    assert lb_default["summary"]["total_cost_usd"] == pytest.approx(1.25, abs=1e-6)

    # Explicit billing_mode overrides repo config.
    is_err, lb_api = _call({"billing_mode": "api"})
    assert is_err is False
    assert lb_api["billing_mode"] == "api"
    assert lb_api["summary"]["is_subscription_mode"] is False
    assert lb_api["summary"]["cost_basis"] == "api_billed_or_estimated"
    assert lb_api["summary"]["total_cost_usd"] == pytest.approx(1.25, abs=1e-6)

    # Invalid billing_mode fails closed via both MCP tools/call and direct handler.
    is_err, _ = _call({"billing_mode": "enterprise"})
    assert is_err is True

    with pytest.raises(ValueError, match="Invalid billing_mode"):
        cns_mcp._tool_finops_leaderboard(srv, {"billing_mode": "enterprise"})

    with pytest.raises(ValueError, match="Invalid billing_mode"):
        cns_mcp._tool_finops_leaderboard(srv, {"billing_mode": ""})

    # Resource cns://finops picks up repo config default.
    res_payload = cns_mcp._read_resource_finops(srv)
    assert res_payload["summary"]["billing_mode"] == "subscription"
    assert res_payload["summary"]["is_subscription_mode"] is True
