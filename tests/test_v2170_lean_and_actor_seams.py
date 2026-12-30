"""Regression tests for SwarmCNS v2.17.0 Lean parity & actor-hint seams (S1-07).

Covers:
1. ``scripts/export_cns_tables_to_lean.py``:
   - Zero Python-side ``_ref_model`` shadow duplicates remain.
   - ``render_a2a_profile_gate_matrix_lean()`` validates all 8,192 live states
     against live ``cns_a2a`` constants/helpers with full decision coverage.
   - ``export_cns_tables_to_lean.py --check`` passes with zero drift.
2. Env-mediated actor hints & trust boundaries:
   - Untrusted ``CNS_ACTOR_KIND``, ``CNS_MCP_CLIENT``, and ``CNS_AGENT_ID`` can only
     narrow authority (fail closed to ``worker_or_mcp``), never elevate to ``human``
     or ``mandated_orchestrator``.
   - Ambient ``CNS_DISPATCHER_ATTESTATION=dispatcher_observed`` cannot self-elevate
     card claim attestation to ``dispatcher_observed``.
   - ``cns_trust.is_sandbox_required_for_actor()`` and
     ``cns_security.compute_trust_tier()`` ignore ambient actor env hints.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
SCRIPTS_DIR = REPO_ROOT / "scripts"
for _p in (str(REPO_ROOT), str(FRAMEWORK_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_a2a  # noqa: E402
import cns_security  # noqa: E402
import cns_trust  # noqa: E402
import epic as epic_mod  # noqa: E402
import export_cns_tables_to_lean as exporter  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Lean exporter: zero Python-side _ref_model shadows & live check green
# ---------------------------------------------------------------------------


def test_s1_07_exporter_has_no_python_ref_model_shadow() -> None:
    exporter_path = SCRIPTS_DIR / "export_cns_tables_to_lean.py"
    src = exporter_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(exporter_path))
    shadow_defs = [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_ref_model"
    ]
    assert shadow_defs == [], f"Unexpected Python-side shadow model helper(s): {shadow_defs}"
    assert "no Python-side duplicate" in (ast.get_docstring(tree) or "")


def test_s1_07_exporter_check_passes_and_a2a_covers_8192_live_states() -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "export_cns_tables_to_lean.py"), "--check"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "OK:" in proc.stdout

    # Confirm all 9 A2A gate decisions are reachable from the live function across 8,192 states
    rendered = exporter.render_a2a_profile_gate_matrix_lean()
    assert "CnsFormal.A2aProfileGateMatrix" in rendered
    assert "8,192 live states verified" in rendered
    assert set(cns_a2a.A2A_GATE_DECISIONS) == {
        "deny_non_loopback_bind",
        "deny_invalid_token_or_ttl",
        "deny_human_only_escape",
        "deny_scope_noninterference",
        "deny_profile_ceiling",
        "deny_skill_tier",
        "deny_action_policy",
        "return_input_required",
        "allow_dispatch",
    }


# ---------------------------------------------------------------------------
# 2. Env-mediated actor hints can ONLY narrow (fail closed), never elevate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "env_kind",
    ["human", "owner", "admin", "root", "mandated_orchestrator", "worker", "worker_or_mcp", "mcp", "agent", "bogus"],
)
def test_s1_07_cns_actor_kind_env_never_elevates(monkeypatch: pytest.MonkeyPatch, env_kind: str) -> None:
    monkeypatch.delenv("CNS_MCP_CLIENT", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.setenv("CNS_ACTOR_KIND", env_kind)

    with mock.patch("sys.stdin.isatty", return_value=True):
        kind, _actor_id = epic_mod._resolve_skeptic_actor_kind(
            explicit_actor_kind=None,
            agent_arg=None,
            policy={"leader_type": "agent", "leader_id": "cos-1", "root_human_handle": "owner"},
            override_explicit=True,
            override_reason_supplied=True,
            card_already_done=True,
            team_mode="solo",
        )
    assert kind == "worker_or_mcp"


@pytest.mark.parametrize("env_mcp", ["1", "true", "TRUE", "yes", "custom-mcp"])
def test_s1_07_cns_mcp_client_env_fails_closed(monkeypatch: pytest.MonkeyPatch, env_mcp: str) -> None:
    monkeypatch.delenv("CNS_ACTOR_KIND", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.setenv("CNS_MCP_CLIENT", env_mcp)

    with mock.patch("sys.stdin.isatty", return_value=True):
        kind, _actor_id = epic_mod._resolve_skeptic_actor_kind(
            explicit_actor_kind=None,
            agent_arg="owner",
            policy={"leader_type": "human", "root_human_handle": "owner"},
            override_explicit=True,
            override_reason_supplied=True,
            card_already_done=True,
            team_mode="solo",
        )
    assert kind == "worker_or_mcp"


@pytest.mark.parametrize("env_mcp", ["", "0", "false", "no", "off"])
def test_s1_07_cns_mcp_client_falsey_allows_solo_tty_owner(
    monkeypatch: pytest.MonkeyPatch, env_mcp: str
) -> None:
    monkeypatch.delenv("CNS_ACTOR_KIND", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.setenv("CNS_MCP_CLIENT", env_mcp)

    with mock.patch("sys.stdin.isatty", return_value=True):
        kind, actor_id = epic_mod._resolve_skeptic_actor_kind(
            explicit_actor_kind=None,
            agent_arg="owner",
            policy={"leader_type": "human", "root_human_handle": "owner"},
            override_explicit=True,
            override_reason_supplied=True,
            card_already_done=True,
            team_mode="solo",
        )
    assert (kind, actor_id) == ("human", "owner")


def test_s1_07_cns_agent_id_env_never_activates_owner_tty_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CNS_ACTOR_KIND", raising=False)
    monkeypatch.delenv("CNS_MCP_CLIENT", raising=False)
    monkeypatch.setenv("CNS_AGENT_ID", "owner")

    with mock.patch("sys.stdin.isatty", return_value=True):
        kind, _actor_id = epic_mod._resolve_skeptic_actor_kind(
            explicit_actor_kind=None,
            agent_arg="owner",
            policy={"leader_type": "human", "root_human_handle": "owner"},
            override_explicit=True,
            override_reason_supplied=True,
            card_already_done=True,
            team_mode="solo",
        )
    assert kind == "worker_or_mcp"


def test_s1_07_ambient_dispatcher_attestation_env_cannot_self_elevate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CNS_ACTOR_KIND", raising=False)
    monkeypatch.delenv("CNS_MCP_CLIENT", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.setenv("CNS_DISPATCHER_ATTESTATION", "dispatcher_observed")

    ep_dir = tmp_path / "specs" / "EPIC_001_ATT"
    epic_mod.init_epic(ep_dir, "EPIC_001_ATT", "Attestation Test", light=True)
    ep = epic_mod.load_epic(ep_dir)
    (ep.work / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        "title: Attestation seam card\n"
        "stage: S1\n"
        "status: todo\n"
        "agent: null\n"
        "depends_on: []\n"
        "owns_paths: []\n"
        "evidence: []\n"
        "updated: 2026-12-30\n"
        "---\n\n"
        "# S1-01\n\n## History\n\n- 2026-12-30 — Created\n",
        encoding="utf-8",
    )

    epic_mod.claim_card(
        ep,
        "S1-01",
        agent="worker-1",
        model_family="google_gemini",
        session_tool="antigravity",
    )
    card = epic_mod.parse_card(ep.work / "S1-01.md")
    assert card.opt("cross_model_attestation") != "dispatcher_observed"
    assert card.opt("cross_model_attestation") in ("self_reported", "transcript_corroborated")


def test_s1_07_trust_and_security_helpers_ignore_actor_env_hints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CNS_ACTOR_KIND", "human")
    monkeypatch.setenv("CNS_AGENT_ID", "leader")
    monkeypatch.setenv("CNS_MCP_CLIENT", "false")

    team_cfg = {"mode": "multi_user", "leader": "leader", "members": ["leader", "eve"]}
    cns_trust.update_local_trust_policy(tmp_path, require_sandbox=True, joined_multi_user=True)
    assert cns_trust.is_sandbox_required_for_actor(tmp_path, team_cfg=team_cfg, actor_handle="eve") is True
    assert cns_trust.is_sandbox_required_for_actor(tmp_path, team_cfg=team_cfg, actor_handle="eve/ide-1") is True

    # Even in solo mode, remote_ingested without verified signature cannot reach local_self
    assert (
        cns_security.compute_trust_tier(
            "leader",
            "leader",
            {"mode": "solo"},
            verified_sig=False,
            remote_ingested=True,
        )
        == "unverified_peer"
    )
