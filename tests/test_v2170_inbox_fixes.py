"""Regression tests for SwarmCNS v2.17.0 inbox fixes (S1-05 & S1-06).

- S1-05 (INB-20261229-003): Interactive solo-TTY owner re-seal of an already-``done``
  card with ``--agent owner --override-skeptic`` succeeds cleanly while preserving
  strict fail-closed anti-spoofing in non-TTY, ``multi_user``, MCP, worker env,
  locked-for-human, missing-reason, and non-done card contexts.
- S1-06 (INB-20261228-001): ``ProfileDeniedError`` includes sorted ``allowed_profiles``
  in both ``message`` and structured JSON payload without enabling self-escalation,
  leaving ``UnknownToolError`` and ``HumanOnlyEscapeDenied`` unchanged.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_mcp  # noqa: E402
import epic as epic_mod  # noqa: E402


def _make_repo_with_epic(
    tmp_path: Path,
    *,
    card_status: str = "done",
    card_agent: str | None = None,
    team_mode: str = "solo",
    root_human_handle: str | None = None,
    lock_even_for_human: bool = False,
) -> tuple[Path, Path]:
    (tmp_path / "cns").mkdir(parents=True, exist_ok=True)
    orch_lines = ["orchestrator:", "  enabled: true"]
    if root_human_handle:
        orch_lines.append(f"  root_human_handle: {root_human_handle}")
    cfg_lines = [
        f"team:\n  mode: {team_mode}",
        "\n".join(orch_lines),
        (
            "skeptic:\n"
            "  auto_on_done: true\n"
            "  reopen_on_defect: true\n"
            f"  lock_even_for_human: {'true' if lock_even_for_human else 'false'}"
        ),
    ]
    (tmp_path / "cns" / "cns_repo_config.yaml").write_text(
        "\n".join(cfg_lines) + "\n", encoding="utf-8"
    )
    ep_dir = tmp_path / "specs" / "EPIC_001_FIX"
    epic_mod.init_epic(ep_dir, "EPIC_001_FIX", "Inbox Fixes Test", light=True)
    ep = epic_mod.load_epic(ep_dir)
    agent_val = f'"{card_agent}"' if card_agent else "null"
    card_text = (
        "---\n"
        "id: S1-01\n"
        "title: Sample card\n"
        "stage: S1\n"
        f"status: {card_status}\n"
        f"agent: {agent_val}\n"
        "depends_on: []\n"
        "owns_paths: []\n"
        "evidence: []\n"
        "updated: 2026-12-30\n"
        "---\n\n"
        "# S1-01 — Sample card\n\n"
        "## Acceptance\n\nDone.\n\n"
        "## History\n\n- 2026-12-30 — Created\n"
    )
    (ep.work / "S1-01.md").write_text(card_text, encoding="utf-8")
    return tmp_path, ep_dir


def _clear_actor_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("CNS_AGENT_ID", "CNS_ACTOR_KIND", "CNS_MCP_CLIENT", "CNS_MASTER_POLICY_PATH"):
        monkeypatch.delenv(var, raising=False)


def _call_mcp_tool(server: cns_mcp.CnsMcpServer, name: str, arguments: dict | None = None) -> tuple[bool, dict]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
    )
    assert resp is not None
    result = resp["result"]
    payload = json.loads(result["content"][0]["text"])
    return bool(result.get("isError")), payload


# ---------------------------------------------------------------------------
# S1-05: Owner interactive TTY --agent owner --override-skeptic re-seal
# ---------------------------------------------------------------------------


def test_s1_05_reseal_done_card_with_agent_owner_on_solo_tty_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_actor_env(monkeypatch)
    _repo, ep_dir = _make_repo_with_epic(tmp_path, card_status="done")
    ep = epic_mod.load_epic(ep_dir)

    with mock.patch("sys.stdin.isatty", return_value=True):
        epic_mod.set_status(
            ep,
            "S1-01",
            "done",
            "Re-sealing already-done card metadata",
            agent="owner",
            override_skeptic=True,
            override_reason="Human owner verified prior done receipt",
        )
    card = epic_mod.parse_card(ep.work / "S1-01.md")
    assert card.status == "done"
    assert card.opt("skeptic_override_actor_kind") == "human"
    assert card.opt("skeptic_override_by") == "owner"
    assert card.opt("skeptic_override_reason") == "Human owner verified prior done receipt"
    assert card.opt("skeptic_by") is None
    assert not card.evidence_hashes


def test_s1_05_reseal_done_card_respects_custom_root_human_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_actor_env(monkeypatch)
    _repo, ep_dir = _make_repo_with_epic(tmp_path, card_status="done", root_human_handle="alice")
    ep = epic_mod.load_epic(ep_dir)
    cards, _ = epic_mod.load_cards(ep)

    with mock.patch("sys.stdin.isatty", return_value=True):
        plan_wrong = epic_mod._pre_mutation_skeptic_plan_for_done(
            ep,
            cards["S1-01"],
            note="Wrong handle",
            agent_arg="owner",
            override_skeptic=True,
            override_reason="Re-seal",
        )
        plan_right = epic_mod._pre_mutation_skeptic_plan_for_done(
            ep,
            cards["S1-01"],
            note="Configured owner handle",
            agent_arg="alice",
            override_skeptic=True,
            override_reason="Re-seal by alice",
        )
    assert plan_wrong["proceed"] is False
    assert plan_wrong["gate"] == "deny_override_unauthorized"
    assert plan_right["proceed"] is True
    assert plan_right["gate"] == "allow_human_override"
    assert plan_right["override_meta"]["skeptic_override_by"] == "alice"


def test_s1_05_reseal_done_card_via_release_card_succeeds_for_owner_tty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_actor_env(monkeypatch)
    _repo, ep_dir = _make_repo_with_epic(tmp_path, card_status="done", card_agent="owner")
    ep = epic_mod.load_epic(ep_dir)

    with mock.patch("sys.stdin.isatty", return_value=True):
        epic_mod.release_card(
            ep,
            "S1-01",
            status="done",
            agent="owner",
            note="Re-seal release",
            override_skeptic=True,
            override_reason="Owner re-sealed done card",
        )
    card = epic_mod.parse_card(ep.work / "S1-01.md")
    assert card.status == "done"
    assert card.opt("skeptic_override_actor_kind") == "human"
    assert card.opt("skeptic_override_by") == "owner"


@pytest.mark.parametrize(
    "case",
    [
        "non_tty",
        "multi_user",
        "mcp_env",
        "actor_kind_worker",
        "actor_kind_human_spoof",
        "cns_agent_id_env",
        "wrong_agent",
        "held_by_other_agent",
        "in_progress_card",
    ],
)
def test_s1_05_anti_spoofing_remains_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    _clear_actor_env(monkeypatch)
    card_status = "in_progress" if case == "in_progress_card" else "done"
    card_agent = "worker-1" if case == "held_by_other_agent" else None
    team_mode = "multi_user" if case == "multi_user" else "solo"
    agent_arg = "worker-1" if case == "wrong_agent" else "owner"
    is_tty = case != "non_tty"

    if case == "mcp_env":
        monkeypatch.setenv("CNS_MCP_CLIENT", "true")
    elif case == "actor_kind_worker":
        monkeypatch.setenv("CNS_ACTOR_KIND", "worker")
    elif case == "actor_kind_human_spoof":
        monkeypatch.setenv("CNS_ACTOR_KIND", "human")
    elif case == "cns_agent_id_env":
        monkeypatch.setenv("CNS_AGENT_ID", "owner")

    _repo, ep_dir = _make_repo_with_epic(
        tmp_path,
        card_status=card_status,
        card_agent=card_agent,
        team_mode=team_mode,
    )
    ep = epic_mod.load_epic(ep_dir)
    cards, _ = epic_mod.load_cards(ep)

    with mock.patch("sys.stdin.isatty", return_value=is_tty):
        plan = epic_mod._pre_mutation_skeptic_plan_for_done(
            ep,
            cards["S1-01"],
            note="Override attempt",
            agent_arg=agent_arg,
            override_skeptic=True,
            override_reason="Attempted override",
        )
    assert plan["proceed"] is False, f"Expected deny for case={case}, got {plan}"
    assert plan["gate"] == "deny_override_unauthorized"
    assert "omit --agent" in plan["defects"][0]["message"]


def test_s1_05_owner_reseal_still_enforces_reason_and_human_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_actor_env(monkeypatch)
    _repo, ep_dir = _make_repo_with_epic(tmp_path, card_status="done")
    ep = epic_mod.load_epic(ep_dir)
    cards, _ = epic_mod.load_cards(ep)

    with mock.patch("sys.stdin.isatty", return_value=True):
        plan_no_reason = epic_mod._pre_mutation_skeptic_plan_for_done(
            ep,
            cards["S1-01"],
            note="Missing reason",
            agent_arg="owner",
            override_skeptic=True,
            override_reason="   ",
        )
    assert plan_no_reason["proceed"] is False
    assert plan_no_reason["gate"] == "deny_override_missing_reason"

    mp_locked = tmp_path / "master_lock.yaml"
    mp_locked.write_text(
        "schema_version: 1\nskeptic:\n  auto_on_done: true\n  lock_even_for_human: true\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CNS_MASTER_POLICY_PATH", str(mp_locked))
    with mock.patch("sys.stdin.isatty", return_value=True):
        plan_locked = epic_mod._pre_mutation_skeptic_plan_for_done(
            ep,
            cards["S1-01"],
            note="Under lock_even_for_human",
            agent_arg="owner",
            override_skeptic=True,
            override_reason="Valid reason",
        )
    assert plan_locked["proceed"] is False
    assert plan_locked["gate"] == "deny_override_locked_for_human"


def test_s1_05_cli_non_tty_owner_override_denied(tmp_path: Path) -> None:
    repo, ep_dir = _make_repo_with_epic(tmp_path, card_status="done")
    proc = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK_DIR / "epic.py"),
            "status",
            "S1-01",
            "done",
            "--epic",
            str(ep_dir),
            "--agent",
            "owner",
            "--override-skeptic",
            "--override-reason",
            "non-tty cli test",
            "--note",
            "attempt",
        ],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "deny_override_unauthorized" in (proc.stderr + proc.stdout)


# ---------------------------------------------------------------------------
# S1-06: ProfileDeniedError includes allowed_profiles without escalation
# ---------------------------------------------------------------------------


def test_s1_06_profile_denied_includes_allowed_profiles_and_no_escalation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_actor_env(monkeypatch)
    repo, _ep_dir = _make_repo_with_epic(tmp_path, card_status="todo")

    # readonly calling a cos_write tool -> lists exact permitted profiles, excludes readonly/owner_readonly/inbox_only
    srv_ro = cns_mcp.CnsMcpServer(repo_root=repo, profile="readonly")
    reg_all = srv_ro._effective_tool_registry()
    cos_write_tool = sorted(n for n, s in reg_all.items() if s.tier == "cos_write")[0]
    is_err, payload = _call_mcp_tool(srv_ro, cos_write_tool, {})
    assert is_err is True
    assert payload["error_type"] == "ProfileDeniedError"
    allowed = payload["allowed_profiles"]
    assert isinstance(allowed, list) and allowed == sorted(allowed) and len(allowed) > 0
    assert "readonly" not in allowed
    assert "owner_readonly" not in allowed
    assert "inbox_only" not in allowed
    assert "full" in allowed
    assert f"Allowed profiles: {', '.join(allowed)}." in payload["message"]
    assert srv_ro.profile == "readonly"

    # core calling a tool excluded from CORE_PROFILE_TOOLS -> allowed_profiles excludes core and includes full
    full_only_tools = [
        spec.name
        for spec in srv_ro._effective_tool_registry().values()
        if spec.tier != "human_only_escape" and spec.name not in cns_mcp.CORE_PROFILE_TOOLS
    ]
    assert full_only_tools, "Expected at least one tool outside CORE_PROFILE_TOOLS"
    target_tool = sorted(full_only_tools)[0]
    srv_core = cns_mcp.CnsMcpServer(repo_root=repo, profile="core")
    is_err_c, payload_c = _call_mcp_tool(srv_core, target_tool, {})
    assert is_err_c is True
    assert payload_c["error_type"] == "ProfileDeniedError"
    allowed_c = payload_c["allowed_profiles"]
    assert allowed_c == sorted(allowed_c)
    assert "core" not in allowed_c
    assert "full" in allowed_c
    assert f"Allowed profiles: {', '.join(allowed_c)}." in payload_c["message"]
    assert srv_core.profile == "core"

    # inbox_only calling a read tool -> allowed_profiles present, sorted, no inbox_only, no path leakage
    srv_inb = cns_mcp.CnsMcpServer(repo_root=repo, profile="inbox_only")
    is_err_i, payload_i = _call_mcp_tool(srv_inb, "cns_overview", {})
    assert is_err_i is True
    assert payload_i["error_type"] == "ProfileDeniedError"
    allowed_i = payload_i["allowed_profiles"]
    assert allowed_i == sorted(allowed_i)
    assert "inbox_only" not in allowed_i
    assert "readonly" in allowed_i and "full" in allowed_i
    assert str(repo) not in payload_i["message"]
    assert srv_inb.profile == "inbox_only"


def test_s1_06_allowed_profiles_matches_live_is_tool_permitted_and_respects_ext_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_actor_env(monkeypatch)
    repo, _ep_dir = _make_repo_with_epic(tmp_path, card_status="todo")
    srv = cns_mcp.CnsMcpServer(repo_root=repo, profile="readonly")
    reg = srv._effective_tool_registry()
    for name, spec in reg.items():
        computed = srv._allowed_profiles_for_tool(spec)
        expected = sorted(
            p for p in cns_mcp.VALID_MCP_PROFILES if srv._is_tool_permitted_for_profile(p, spec)[0]
        )
        assert computed == expected, f"Mismatch for {name}: {computed} != {expected}"

    # Verify extension allowed_profiles constraint is reflected accurately.
    sample_spec = reg["cns_overview"]
    srv._ext_allowed_profiles["cns_overview"] = ("cos", "full")
    assert srv._allowed_profiles_for_tool(sample_spec) == ["cos", "full"]
    is_err, payload = _call_mcp_tool(srv, "cns_overview", {})
    assert is_err is True
    assert payload["error_type"] == "ProfileDeniedError"
    assert payload["allowed_profiles"] == ["cos", "full"]


def test_s1_06_unknown_tool_and_human_only_escape_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_actor_env(monkeypatch)
    repo, _ep_dir = _make_repo_with_epic(tmp_path, card_status="todo")
    srv = cns_mcp.CnsMcpServer(repo_root=repo, profile="core")

    is_err_u, payload_u = _call_mcp_tool(srv, "cns_does_not_exist_xyz", {})
    assert is_err_u is True
    assert payload_u["error_type"] == "UnknownToolError"
    assert "allowed_profiles" not in payload_u
    assert "Allowed profiles" not in payload_u["message"]

    is_err_h, payload_h = _call_mcp_tool(srv, "cns_override_skeptic", {})
    assert is_err_h is True
    assert payload_h["error_type"] == "HumanOnlyEscapeDenied"
    assert "allowed_profiles" not in payload_h
