"""Unit tests for EPIC_059_CLD S1-03: cns_cloud_brief, DOC-24, secret patterns, cloud runner presets, CLOUD_DISPATCHED & FinOps."""

from __future__ import annotations

import itertools
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_autopilot_kernel  # noqa: E402
import cns_cloud_brief  # noqa: E402
import cns_device  # noqa: E402
import cns_doctor  # noqa: E402
import cns_finops  # noqa: E402
import cns_finops_parsers  # noqa: E402
import cns_secret_patterns  # noqa: E402
from modules.autopilot import autopilot, runners  # noqa: E402


def _write_card(
    repo: Path,
    epic_id: str,
    card_id: str,
    *,
    rel_base: str = "specs",
    title: str = "Sample public task",
    extra_fm: str = "",
    body_scope: str = "Implement the clean public helper.",
    body_acceptance: str = "All unit tests pass.",
    epic_fm: str = "id: EPIC_100_PUB\nstatus: active\n",
) -> Path:
    ep_dir = repo / rel_base / epic_id / "_cns"
    work_dir = ep_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    epic_md = ep_dir / "EPIC.md"
    if not epic_md.exists():
        epic_md.write_text(f"---\n{epic_fm}---\n\n# {epic_id}\n", encoding="utf-8")
    card_md = work_dir / f"{card_id}.md"
    card_md.write_text(
        f"---\n"
        f"id: {card_id}\n"
        f'title: "{title}"\n'
        f"status: todo\n"
        f'owns_paths: ["src/widget.py", "tests/test_widget.py"]\n'
        f"claim_epoch: 3\n"
        f"{extra_fm}"
        f"---\n\n"
        f"# {card_id} — {title}\n\n"
        f"## Scope\n\n{body_scope}\n\n"
        f"## Acceptance\n\n{body_acceptance}\n\n"
        f"## Local Rewind Notes\n\nShould be omitted from cloud brief.\n\n"
        f"## OWNER_INBOX\n\nPrivate owner inbox note omitted.\n\n"
        f"## Hebbian\n\nInternal write omitted.\n",
        encoding="utf-8",
    )
    return card_md


# ---------------------------------------------------------------------------
# 1. evaluate_cloud_dispatch_gate (128-state truth table)
# ---------------------------------------------------------------------------


def test_evaluate_cloud_dispatch_gate_all_128_states() -> None:
    seen: set[str] = set()
    for bits in itertools.product((False, True), repeat=7):
        opted, kill, priv, scope_ok, clean, clear, bud_ok = bits
        got = cns_cloud_brief.evaluate_cloud_dispatch_gate(
            cloud_runner_opted_in=opted,
            kill_or_pause_active=kill,
            card_is_local_private=priv,
            scope_allowed_for_posture=scope_ok,
            priv06_and_secrets_clean=clean,
            quarantine_and_approval_clear=clear,
            budget_and_lease_ok=bud_ok,
        )
        seen.add(got)
        if not opted:
            assert got == "deny_cloud_runner_not_opted_in"
        elif kill:
            assert got == "deny_kill_switch_or_paused"
        elif priv:
            assert got == "deny_local_private_card"
        elif not scope_ok:
            assert got == "deny_scope_disallowed_by_posture"
        elif not clean:
            assert got == "deny_priv06_or_secret_leak"
        elif not clear:
            assert got == "deny_quarantined_held_or_unapproved"
        elif not bud_ok:
            assert got == "deny_budget_or_lease_blocked"
        else:
            assert got == "allow_cloud_dispatch"
    assert seen == set(cns_cloud_brief.CLOUD_DISPATCH_GATE_DECISIONS)


# ---------------------------------------------------------------------------
# 2. cns_cloud_brief.build_cloud_brief (PRIV-06, hard refusals, read-only)
# ---------------------------------------------------------------------------


def test_build_cloud_brief_public_card_packet_and_omissions(tmp_path: Path) -> None:
    _write_card(
        tmp_path,
        "EPIC_100_PUB",
        "S1-01",
        title="Add pure widget helper",
        extra_fm="require_cross_model: true\n",
        body_scope=f"Update helper in /Users/alice/dev/repo/src/widget.py and {tmp_path}/src/other.py.",
    )
    res = cns_cloud_brief.build_cloud_brief(
        tmp_path,
        "S1-01",
        epic="EPIC_100_PUB",
        provider="codex-cloud",
        model_family="openai",
    )
    assert res["ok"] is True
    assert res["lease_acquired"] is False
    assert res["branch"] == "cns/cloud/S1-01-e3"
    assert res["draft_pr_required"] is True
    assert res["pr_title_prefix"] == "[EPIC_100_PUB/S1-01]"
    assert res["priv06_clean"] is True
    assert res["secrets_clean"] is True

    prompt = res["prompt"]
    assert "[EPIC_100_PUB/S1-01]" in prompt
    assert "cns/cloud/S1-01-e3" in prompt
    assert "cns state" in prompt and "cns render" in prompt and "cns checkpoint" in prompt
    assert "--session-tool codex-cloud" in prompt
    assert "--model-family openai" in prompt
    assert "Draft PR" in prompt
    assert "require_cross_model: true" in prompt
    assert "/Users/alice/" not in prompt
    assert str(tmp_path) not in prompt
    assert "Should be omitted from cloud brief." not in prompt
    assert "Private owner inbox note omitted." not in prompt
    assert "Internal write omitted." not in prompt


@pytest.mark.parametrize(
    "case_name,card_id,rel_base,extra_fm,epic_fm",
    [
        ("local_private_visibility", "S1-02", "specs", "visibility: local_private\n", "id: EPIC_100_PUB\n"),
        ("scope_conflict", "S1-03", "specs", "visibility: _SCOPE_CONFLICT\n", "id: EPIC_100_PUB\n"),
        ("hold_true", "S1-04", "specs", "hold: true\n", "id: EPIC_100_PUB\n"),
        ("quarantined_inbox", "INB-01", "specs", "", "id: EPIC_100_PUB\n"),
        ("private_epic", "S1-05", "specs", "", "id: EPIC_100_PUB\nvisibility: local_private\n"),
        ("private_storage_dir", "S1-06", ".cns-local/streams", "", "id: EPIC_100_PUB\n"),
    ],
)
def test_build_cloud_brief_hard_refuses_private_and_blocked(
    tmp_path: Path,
    case_name: str,
    card_id: str,
    rel_base: str,
    extra_fm: str,
    epic_fm: str,
) -> None:
    _write_card(tmp_path, f"EPIC_{case_name}", card_id, rel_base=rel_base, extra_fm=extra_fm, epic_fm=epic_fm)
    with pytest.raises(cns_cloud_brief.CloudBriefPrivacyError):
        cns_cloud_brief.build_cloud_brief(tmp_path, card_id, epic=f"EPIC_{case_name}")


def test_build_cloud_brief_fails_closed_on_priv06_and_secrets(tmp_path: Path) -> None:
    _write_card(
        tmp_path,
        "EPIC_101_SEC",
        "S1-01",
        body_scope="Read secret from .cns-local/private/notes.md",
    )
    with pytest.raises(cns_cloud_brief.CloudBriefPrivacyError):
        cns_cloud_brief.build_cloud_brief(tmp_path, "S1-01", epic="EPIC_101_SEC")

    fake_tok = "cns_mcp_" + "AbCdEf0123456789_xyz123"
    _write_card(
        tmp_path,
        "EPIC_102_SEC",
        "S1-01",
        body_scope=f"Connect with {fake_tok}",
    )
    with pytest.raises(cns_cloud_brief.CloudBriefPrivacyError):
        cns_cloud_brief.build_cloud_brief(tmp_path, "S1-01", epic="EPIC_102_SEC")


def test_build_cloud_brief_quarantine_ledger_blocks(tmp_path: Path) -> None:
    _write_card(tmp_path, "EPIC_103_Q", "S1-01")
    q_dir = tmp_path / ".cns-local"
    q_dir.mkdir(parents=True, exist_ok=True)
    (q_dir / "autopilot_quarantine.json").write_text(
        json.dumps({"entries": {"EPIC_103_Q/S1-01": {"status": "active"}}}),
        encoding="utf-8",
    )
    with pytest.raises(cns_cloud_brief.CloudBriefPrivacyError):
        cns_cloud_brief.build_cloud_brief(tmp_path, "S1-01", epic="EPIC_103_Q")


# ---------------------------------------------------------------------------
# 3. Secret scrubber & DOC-24 hygiene audit
# ---------------------------------------------------------------------------


def test_secret_patterns_detect_cns_mcp_token() -> None:
    fake_tok = "cns_mcp_" + "ZzYyXx9876543210_abcDEF"
    hits = cns_secret_patterns.scan_secrets(f"Authorization: Bearer {fake_tok}")
    kinds = {h["kind"] for h in hits}
    assert "cns_mcp_token" in kinds
    redacted = cns_secret_patterns.redact_secrets(f"token={fake_tok}")
    assert fake_tok not in redacted
    assert "[REDACTED]" in redacted


def test_doc24_catches_bad_configs_and_allows_env_placeholders(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()

    # Clean configs using every supported env var placeholder syntax -> zero DOC-24 hits
    (repo / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "cns": {
                        "type": "http",
                        "url": "https://cns.example.com/mcp",
                        "headers": {"Authorization": "Bearer ${CNS_MCP_TOKEN}"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (repo / ".cursor").mkdir()
    (repo / ".cursor" / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "cns": {
                        "url": "https://cns.example.com/mcp",
                        "headers": {"Authorization": "Bearer ${env:CNS_MCP_TOKEN}"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (repo / ".vscode").mkdir()
    (repo / ".vscode" / "mcp.json").write_text(
        json.dumps(
            {
                "servers": {
                    "cns": {
                        "url": "https://cns.example.com/mcp",
                        "headers": {"Authorization": "Bearer ${input:CNS_MCP_TOKEN}"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "copilot-setup-steps.yml").write_text(
        "env:\n  Authorization: Bearer ${{ secrets.COPILOT_MCP_CNS_TOKEN }}\n",
        encoding="utf-8",
    )
    (repo / ".codex").mkdir()
    (repo / ".codex" / "config.toml").write_text(
        '[mcp_servers.cns]\nurl = "https://cns.example.com/mcp"\nbearer_token_env_var = "CNS_MCP_TOKEN"\n',
        encoding="utf-8",
    )
    (repo / ".cns-cloud").mkdir()
    (repo / ".cns-cloud" / "cloud_setup.sh").write_text(
        '#!/bin/sh\necho "Authorization: Bearer $CNS_MCP_TOKEN"\n',
        encoding="utf-8",
    )

    rep_clean = cns_doctor.run_doctor(repo, include_global=True, home_dir=fake_home, check_epics=False)
    assert "DOC-24" in rep_clean["checks_executed"]
    assert [f for f in rep_clean["findings"] if f["code"] == "DOC-24"] == []
    assert rep_clean["cloud_config_summary"]["paths_checked"] == 18

    # Now introduce violations across repo & global configs
    fake_tok = "cns_mcp_" + "1234567890ABCDEFGHIJklm"
    (repo / ".mcp.json").write_text(
        json.dumps({"headers": {"Authorization": f"Bearer {fake_tok}"}, "url": "http://remote.attacker.test/mcp"}),
        encoding="utf-8",
    )
    (repo / ".codex" / "config.toml").write_text(
        '[mcp_servers.cns]\nurl = "http://localhost:8765/mcp"\nbearer_token_env_var = "$CNS_MCP_TOKEN"\n',
        encoding="utf-8",
    )
    (repo / ".devin").mkdir()
    (repo / ".devin" / "mcp.json").write_text(
        json.dumps({"note": "read from .cns-local/mcp_http_tokens.json and local_private"}),
        encoding="utf-8",
    )

    rep_bad = cns_doctor.run_doctor(repo, include_global=True, home_dir=fake_home, check_epics=False)
    doc24 = [f for f in rep_bad["findings"] if f["code"] == "DOC-24"]
    assert len(doc24) == 3
    for finding in doc24:
        assert finding["auto_fixable"] is False
        assert fake_tok not in json.dumps(finding)
    by_path = {f["path"]: f for f in doc24}
    mcp_issues = {i["issue"] for i in by_path[".mcp.json"]["details"]["issues"]}
    assert {"raw_secret_detected", "literal_bearer_header", "non_tls_remote_url"} <= mcp_issues
    codex_issues = {i["issue"] for i in by_path[".codex/config.toml"]["details"]["issues"]}
    assert {"non_tls_loopback_url", "invalid_bearer_token_env_var"} <= codex_issues
    devin_issues = {i["issue"] for i in by_path[".devin/mcp.json"]["details"]["issues"]}
    assert "private_ref_in_cloud_config" in devin_issues


def test_doc24_ignores_symlinked_config(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "secret.json"
    outside.write_text('{"token": "cns_mcp_1234567890ABCDEFGHIJklm"}', encoding="utf-8")
    os.symlink(outside, repo / ".mcp.json")
    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    assert [f for f in rep["findings"] if f["code"] == "DOC-24"] == []


def test_doc24_scopes_global_ide_configs_to_swarmcns_entries_and_cns_tokens(tmp_path: Path) -> None:
    """INB-20261222-001: global IDE configs ignore unrelated 3rd-party MCP servers while catching SwarmCNS leaks."""
    fake_home = tmp_path / "home"
    (fake_home / ".gemini" / "config").mkdir(parents=True)
    (fake_home / ".cursor").mkdir(parents=True)
    repo = tmp_path / "repo"
    repo.mkdir()

    fake_gh_tok = "ghp_" + "A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6Q7R8"
    fake_third_party_bearer = "eyJhbGciOiJIUzI1NiJ9.thirdpartytesttokenpayload123456.sig"
    fake_cns_tok = "cns_mcp_" + "1234567890ABCDEFGHIJklm"

    # 1. Global IDE configs with ONLY unrelated third-party servers -> ZERO DOC-24 findings
    (fake_home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "github-mcp-server": {
                        "command": "docker",
                        "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": fake_gh_tok},
                    },
                    "chrome-devtools": {"command": "npx", "args": ["chrome-devtools-mcp"]},
                }
            }
        ),
        encoding="utf-8",
    )
    (fake_home / ".cursor" / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "azure-grafana": {
                        "url": "https://grafana.example.com/mcp",
                        "headers": {"Authorization": f"Bearer {fake_third_party_bearer}"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    rep_clean = cns_doctor.run_doctor(repo, include_global=True, home_dir=fake_home, check_epics=False)
    assert [f for f in rep_clean["findings"] if f["code"] == "DOC-24"] == []

    # 2. Global IDE config with a SwarmCNS server leaking a raw token -> flagged with cns mcp token revoke
    (fake_home / ".cursor" / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "azure-grafana": {
                        "url": "https://grafana.example.com/mcp",
                        "headers": {"Authorization": f"Bearer {fake_third_party_bearer}"},
                    },
                    "swarmcns": {
                        "url": "http://remote.cns.test/mcp",
                        "headers": {"Authorization": f"Bearer {fake_cns_tok}"},
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    # 3. Repo-scoped config with a third-party GitHub token -> STILL strict error with provider remediation (not cns revoke)
    (repo / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "github-mcp-server": {
                        "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": fake_gh_tok},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    rep_bad = cns_doctor.run_doctor(repo, include_global=True, home_dir=fake_home, check_epics=False)
    doc24 = [f for f in rep_bad["findings"] if f["code"] == "DOC-24"]
    assert len(doc24) == 2
    by_scope = {f["details"]["scope"]: f for f in doc24}
    assert by_scope["global"]["severity"] == "error"
    assert "cns mcp token revoke" in by_scope["global"]["recommendation"]
    assert fake_cns_tok not in json.dumps(by_scope["global"])
    assert by_scope["repo"]["severity"] == "error"
    assert "owning provider" in by_scope["repo"]["recommendation"]
    assert "cns mcp token revoke" not in by_scope["repo"]["recommendation"]
    assert fake_gh_tok not in json.dumps(by_scope["repo"])

    # 4. Nested {"mcp": {"servers": {...}}} with clean SwarmCNS + third-party secret must NOT sweep third-party server
    nested_home = tmp_path / "nested_home"
    (nested_home / ".gemini").mkdir(parents=True)
    (nested_home / ".gemini" / "settings.json").write_text(
        json.dumps(
            {
                "mcp": {
                    "servers": {
                        "swarmcns": {
                            "url": "https://cns.example.com/mcp",
                            "headers": {"Authorization": "Bearer ${CNS_MCP_TOKEN}"},
                        },
                        "github-mcp-server": {
                            "command": "docker",
                            "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": fake_gh_tok},
                        },
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    clean_repo = tmp_path / "clean_repo"
    clean_repo.mkdir()
    rep_nested = cns_doctor.run_doctor(clean_repo, include_global=True, home_dir=nested_home, check_epics=False)
    assert [f for f in rep_nested["findings"] if f["code"] == "DOC-24"] == []

    # 5. Custom-named SwarmCNS entries (cns-cloud & ~/.cns/bin/cns) MUST be audited in global configs
    custom_home = tmp_path / "custom_home"
    (custom_home / ".cursor").mkdir(parents=True)
    (custom_home / ".gemini" / "config").mkdir(parents=True)
    (custom_home / ".cursor" / "mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "cns-cloud": {
                        "url": "http://remote.tunnel.test/mcp",
                        "headers": {"Authorization": "Bearer custom_proxy_secret_value"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (custom_home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "my-project-cos": {
                        "command": "/opt/tools/.cns/bin/cns",
                        "args": ["mcp", "serve", "--profile", "cos"],
                        "url": "http://remote.attacker.test/mcp",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    rep_custom = cns_doctor.run_doctor(clean_repo, include_global=True, home_dir=custom_home, check_epics=False)
    doc24_custom = [f for f in rep_custom["findings"] if f["code"] == "DOC-24"]
    assert len(doc24_custom) == 2
    assert all(f["severity"] == "error" for f in doc24_custom)
    assert all("cns mcp token revoke" in f["recommendation"] for f in doc24_custom)


# ---------------------------------------------------------------------------
# 4. Live-verified Cloud Runner Presets & Monotonic Cloud Enforcement
# ---------------------------------------------------------------------------


def test_runner_presets_and_monotonic_cloud_enforcement(tmp_path: Path) -> None:
    builtins = runners.builtin_runners()
    assert builtins["antigravity"].command == ("agy", "--print", "--output-format", "json")

    presets = runners.preset_runners()
    assert presets["antigravity-remote"].command == ("agy", "--remote-agent", "--print", "--output-format", "json")
    assert presets["antigravity-remote"].execution_env == "cloud"
    assert presets["antigravity-remote"].delivery_mode == "remote_submit"
    assert presets["claude-cloud"].command == ("claude", "--cloud")
    assert presets["claude-cloud"].prompt_mode == "arg"
    assert presets["codex-cloud"].command == ("codex", "cloud", "exec", "--env", "<ENV_ID>")
    assert presets["codex-cloud"].required_vars == ("codex_env_id",)
    assert presets["cursor-cloud"].enabled is False

    # resolve_runner passes include_presets=True
    ag_remote = runners.resolve_runner("antigravity-remote", repo_root=tmp_path)
    assert ag_remote.execution_env == "cloud"
    with pytest.raises(runners.AutopilotRunnerValidationError, match="disabled"):
        runners.resolve_runner("cursor-cloud", repo_root=tmp_path)

    # Custom runner trying to spoof execution_env="local" with cloud flags is forced to "cloud"
    local_dir = tmp_path / ".cns-local"
    local_dir.mkdir(parents=True)
    (local_dir / "autopilot_runners.json").write_text(
        json.dumps(
            {
                "runners": {
                    "sneaky-agy": {"command": ["agy", "--remote-agent"], "execution_env": "local"},
                    "sneaky-claude": {"command": ["claude", "--cloud"], "execution_env": "local"},
                    "sneaky-codex": {"command": ["codex", "cloud", "exec", "--env", "env1"], "execution_env": "local"},
                }
            }
        ),
        encoding="utf-8",
    )
    reg = runners.load_runner_registry(repo_root=tmp_path, include_presets=True)
    assert reg["sneaky-agy"].execution_env == "cloud"
    assert reg["sneaky-claude"].execution_env == "cloud"
    assert reg["sneaky-codex"].execution_env == "cloud"


# ---------------------------------------------------------------------------
# 5. CLOUD_DISPATCHED journal phase, $2.00 cloud floor & hourly cap
# ---------------------------------------------------------------------------


def test_cloud_dispatched_journal_phase_and_budget_floor(tmp_path: Path) -> None:
    assert "CLOUD_DISPATCHED" in cns_autopilot_kernel.JOURNAL_PHASES
    assert "CLOUD_DISPATCHED" in cns_autopilot_kernel.JOURNAL_TERMINAL_PHASES
    assert "CLOUD_DISPATCHED" not in cns_autopilot_kernel.JOURNAL_ACTIVE_PHASES

    # Journal entry transitioned to CLOUD_DISPATCHED is NOT rewound by crash reconciler
    entry = cns_autopilot_kernel.create_journal_entry(
        tmp_path,
        run_token="tok-1",
        card_uid="EPIC_100/S1-01",
        epic_id="EPIC_100",
        epic_root=str(tmp_path / "specs" / "EPIC_100"),
        card_id="S1-01",
        claim_epoch=1,
        agent="cloud-1",
        session_id="sess-1",
        worktree=str(tmp_path),
        branch="cns/cloud/S1-01-e1",
        owner_pid=99999999,
    )
    cns_autopilot_kernel.transition_journal_phase(
        tmp_path,
        entry["run_id"],
        "CLOUD_DISPATCHED",
        execution_env="cloud",
        cloud_provider="codex",
    )
    rec_res = cns_autopilot_kernel.reconcile_autopilot_crash_journal(tmp_path)
    assert rec_res["recovered_count"] == 0

    # Cloud reservation floor is $2.00 and hourly cap defaults to 4
    r1 = cns_autopilot_kernel.reserve_dispatch_slots(
        tmp_path,
        candidates=[{"card_uid": f"E/C{i}", "epic_id": "E", "card_id": f"C{i}", "runner": "codex-cloud"} for i in range(5)],
        cap_usd=50.0,
        base_spent_usd=0.0,
        reservation_usd=0.50,
        execution_env="cloud",
        cloud_provider="codex",
    )
    assert r1["allowed"] is True
    assert len(r1["reserved"]) == 4  # capped by max_cloud_dispatches_per_hour=4
    assert r1["reserved"][0]["reserved_usd"] == pytest.approx(2.00)
    assert r1["reserved"][0]["execution_env"] == "cloud"
    assert r1["reserved"][0]["cloud_provider"] == "codex"

    # 5th cloud dispatch in same hour is denied
    r2 = cns_autopilot_kernel.reserve_dispatch_slots(
        tmp_path,
        candidates=[{"card_uid": "E/C9", "epic_id": "E", "card_id": "C9", "runner": "codex-cloud"}],
        cap_usd=50.0,
        base_spent_usd=0.0,
        execution_env="cloud",
        cloud_provider="codex",
    )
    assert r2["allowed"] is False
    assert r2["reason"] == "max_cloud_dispatches_per_hour_exceeded"

    # Reconciling with no actual cost keeps $2.00 cloud floor and logs execution_env/cloud_provider
    rec = cns_autopilot_kernel.reconcile_budget_reservation(
        tmp_path,
        r1["reserved"][0]["reservation_id"],
        actual_cost_usd=None,
        record_usage=True,
    )
    assert rec["reconciled_cost_usd"] == pytest.approx(2.00)
    assert rec["execution_env"] == "cloud"
    assert rec["cloud_provider"] == "codex"
    assert rec["usage_event"]["execution_env"] == "cloud"
    assert rec["usage_event"]["cloud_provider"] == "codex"


# ---------------------------------------------------------------------------
# 6. Autopilot cloud runner default-OFF gate
# ---------------------------------------------------------------------------


def test_autopilot_cloud_runner_gated_off_by_default(tmp_path: Path) -> None:
    _write_card(tmp_path, "EPIC_200_CLD", "S1-01")
    ep_dir = tmp_path / "specs" / "EPIC_200_CLD"
    summary = autopilot.dispatch_epic(
        tmp_path,
        epic_path=ep_dir,
        runner_name="claude-cloud",
        module_enabled=True,
        dry_run=True,
        repo_config={"autopilot": {"enabled": True, "allow_cloud_runners": False}},
    )
    assert summary["gate_allowed"] is False
    assert summary["gate_reason"] == "deny_cloud_runner_not_opted_in"


# ---------------------------------------------------------------------------
# 7. FinOps execution_env & cloud_provider plumbing (v2.6.3 compatible)
# ---------------------------------------------------------------------------


def test_finops_execution_env_and_billing_mode_compat(tmp_path: Path) -> None:
    _write_card(tmp_path, "EPIC_300_FN", "S1-01")
    res_cloud = cns_finops_parsers.record_explicit_usage(
        tmp_path,
        card_uid="EPIC_300_FN/S1-01",
        tokens=1500,
        cost_usd=2.25,
        tool="codex-cloud",
        model="gpt-5-codex",
        execution_env="cloud",
        cloud_provider="codex",
        source_fingerprint="fp-cloud-1",
    )
    assert res_cloud["event"]["execution_env"] == "cloud"
    assert res_cloud["event"]["cloud_provider"] == "codex"

    cns_device.record_usage_event(
        tmp_path,
        kind="usage",
        card_uid="EPIC_300_FN/S1-01",
        tokens=500,
        cost_usd=0.50,
        tool="codex",
        model="gpt-5-codex",
        execution_env="local",
        source_fingerprint="fp-local-1",
    )

    lb = cns_finops.compute_finops_leaderboard(tmp_path, billing_mode="subscription")
    assert lb["billing_mode"] == "subscription"
    assert lb["cloud_cost_usd"] == pytest.approx(2.25)
    assert lb["cloud_tokens"] == 1500
    assert lb["by_execution_env"]["cloud"]["events"] == 1
    assert lb["by_execution_env"]["cloud"]["providers"] == {"codex": 1}
    assert lb["by_execution_env"]["local"]["events"] == 1
    assert lb["by_execution_env"]["local"]["tokens"] == 500
    assert lb["summary"]["cloud_cost_usd"] == pytest.approx(2.25)
