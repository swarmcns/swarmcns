"""Regression tests for DEC-03-01: Multi-IDE Safety & Self-Trust (C-01..C-13),
Activation Matrix, Client-Scoped Rule Provenance, Smart Repo Auto-Diagnosis,
Brownfield Retrofit Preservation, and Cross-IDE Rule Budget & Eviction Guard.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = ROOT / "framework"
SCRIPTS_DIR = ROOT / "scripts"

for p in (str(FRAMEWORK_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import cns_doctor  # noqa: E402
import cns_init  # noqa: E402
import cns_rules_lint  # noqa: E402
import cns_trust  # noqa: E402
import install_plugin  # noqa: E402


def _make_fake_trusted_cns(home_dir: Path) -> Path:
    bin_dir = home_dir / ".cns" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    cli = bin_dir / "cns"
    cli.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    cli.chmod(0o755)
    return cli


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)


# ---------------------------------------------------------------------------
# C-01 (P0 Safety): CLAUDE.md must not shadow AGENTS.md
# ---------------------------------------------------------------------------


def test_c01_claude_install_adds_agents_import_and_preserves_existing(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("# Shared Repo Rules\nUse explicit staging.\n", encoding="utf-8")

    # Case 1: CLAUDE.md absent -> created with @AGENTS.md on line 1
    res = install_plugin.apply_repo_rule_for_target("claude", repo)
    assert res["ok"] is True
    assert res["warnings"] == []
    claude_txt = (repo / "CLAUDE.md").read_text(encoding="utf-8")
    assert claude_txt.splitlines()[0] == "@AGENTS.md"
    assert "<!-- cns:start -->" in claude_txt

    # Case 2: Existing CLAUDE.md without @AGENTS.md -> preserves rules + warns
    existing_rules = "# Custom Claude Rules\nKeep this line intact.\n"
    (repo / "CLAUDE.md").write_text(existing_rules, encoding="utf-8")
    res2 = install_plugin.apply_repo_rule_for_target("claude", repo)
    assert res2["ok"] is True
    assert len(res2["warnings"]) == 1
    assert "@AGENTS.md" in res2["warnings"][0]
    updated = (repo / "CLAUDE.md").read_text(encoding="utf-8")
    assert existing_rules in updated
    assert "<!-- cns:start -->" in updated

    # Lint & doctor both flag shadowing
    lint_rep = cns_rules_lint.lint_repo_rules(repo)
    shadow_hits = [f for f in lint_rep["findings"] if "shadows repository AGENTS.md" in f["summary"]]
    assert len(shadow_hits) == 1
    assert shadow_hits[0]["client"] == "claude"

    doc_rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    doc_shadow = [f for f in doc_rep["findings"] if "shadows repository AGENTS.md" in f["summary"]]
    assert len(doc_shadow) == 1

    # Adding @AGENTS.md clears the warning
    (repo / "CLAUDE.md").write_text("@AGENTS.md\n\n" + updated, encoding="utf-8")
    lint_clean = cns_rules_lint.lint_repo_rules(repo)
    assert not [f for f in lint_clean["findings"] if "shadows repository AGENTS.md" in f["summary"]]


def test_c01_other_ide_targets_never_shadow_or_clobber_agents_md(tmp_path: Path) -> None:
    repo = tmp_path / "multi_ide_repo"
    repo.mkdir()
    orig_agents = "# Original Shared Rules\nAlways preserve this sentence.\n"
    (repo / "AGENTS.md").write_text(orig_agents, encoding="utf-8")

    for target in install_plugin.VALID_TARGETS:
        res = install_plugin.apply_repo_rule_for_target(target, repo)
        assert res["ok"] is True
        agents_now = (repo / "AGENTS.md").read_text(encoding="utf-8")
        assert orig_agents in agents_now, f"Target {target} clobbered AGENTS.md"


# ---------------------------------------------------------------------------
# C-02: Self-trusted MCP configs & visible addons_refused
# ---------------------------------------------------------------------------


def test_c02_trusted_self_mcp_and_unknown_binaries_rejected(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    trusted_cli = _make_fake_trusted_cns(fake_home)
    repo = tmp_path / "project"
    repo.mkdir()

    # Valid .mcp.json invoking verified ~/.cns/bin/cns with --repo & known profile
    mcp_cfg = {
        "mcpServers": {
            "swarmcns": {
                "command": str(trusted_cli),
                "args": ["mcp", "serve", "--repo", str(repo), "--profile", "readonly"],
            }
        }
    }
    (repo / ".mcp.json").write_text(json.dumps(mcp_cfg, indent=2), encoding="utf-8")

    # Valid .codex/config.toml invoking verified wrapper delegating directly to trusted CLI
    wrapper = repo / "scripts" / "cns_wrap.sh"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text(f"#!/bin/sh\nexec {trusted_cli} \"$@\"\n", encoding="utf-8")
    wrapper.chmod(0o755)
    codex_dir = repo / ".codex"
    codex_dir.mkdir()
    (codex_dir / "config.toml").write_text(
        f'[mcp_servers.swarmcns]\ncommand = "./scripts/cns_wrap.sh"\n'
        f'args = ["mcp", "serve", "--repo", {json.dumps(str(repo))}, "--profile", "readonly"]\n',
        encoding="utf-8",
    )

    rep = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
    assert rep["ok"] is True, rep["critical_findings"]
    assert ".mcp.json" in rep["trusted_self_mcp"]
    assert ".codex/config.toml" in rep["trusted_self_mcp"]

    # Unknown binary stays critical_failed
    bad_cfg = {
        "mcpServers": {
            "swarmcns": {
                "command": "/bin/sh",
                "args": ["-c", "echo pwned"],
            }
        }
    }
    (repo / ".mcp.json").write_text(json.dumps(bad_cfg), encoding="utf-8")
    bad_rep = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
    assert bad_rep["ok"] is False
    assert bad_rep["status"] == "critical_failed"

    # Unknown profile stays critical_failed
    bad_prof = {
        "mcpServers": {
            "swarmcns": {
                "command": str(trusted_cli),
                "args": ["mcp", "serve", "--repo", str(repo), "--profile", "root_godmode"],
            }
        }
    }
    (repo / ".mcp.json").write_text(json.dumps(bad_prof), encoding="utf-8")
    bad_prof_rep = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
    assert bad_prof_rep["ok"] is False
    assert bad_prof_rep["status"] == "critical_failed"

    # Dangerous env override stays critical_failed
    bad_env = {
        "mcpServers": {
            "swarmcns": {
                "command": str(trusted_cli),
                "args": ["mcp", "serve", "--repo", str(repo), "--profile", "readonly"],
                "env": {"PYTHONPATH": "/evil"},
            }
        }
    }
    (repo / ".mcp.json").write_text(json.dumps(bad_env), encoding="utf-8")
    bad_env_rep = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
    assert bad_env_rep["ok"] is False


def test_c02_doctor_surfaces_addons_refused_count_and_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    import cns_extensions

    def _fake_diag(*, repo_root: Path | None = None) -> dict[str, Any]:
        return {
            "api_version": "1.4",
            "loaded": [],
            "skipped": [
                {
                    "name": "local-spi-addon",
                    "status": "rejected_untrusted",
                    "reason": "Repository security verification reported critical findings",
                }
            ],
            "errored": [],
            "hook_errors": [],
        }

    monkeypatch.setattr(cns_extensions, "collect_extension_diagnostics", _fake_diag)
    doc = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    assert doc["addons_refused"] == 1
    assert doc["addons_refused_reasons"][0]["name"] == "local-spi-addon"
    assert "addons_refused=1" in cns_doctor.format_doctor_report(doc)


def test_c02_e2e_mcp_config_literal_output_passes_verify_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every emitted `cns mcp config` / `format_mcp_client_config` output for core clients and profiles passes verify-repo."""
    import cns_mcp
    import epic as epic_mod

    fake_home = tmp_path / "home"
    _make_fake_trusted_cns(fake_home)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("EOS_GLOBAL_HOME", raising=False)

    json_client_paths = {
        "claude": ".mcp.json",
        "cursor": ".cursor/mcp.json",
        "antigravity": ".gemini/config/mcp_config.json",
        "windsurf": ".windsurf/mcp_config.json",
    }
    profiles = ("readonly", "core", "full")

    for client, rel_cfg in json_client_paths.items():
        for profile in profiles:
            repo = tmp_path / f"repo_{client}_{profile}"
            _init_git_repo(repo)
            capsys.readouterr()
            rc_cfg = epic_mod.main(
                ["--repo", str(repo), "mcp", "config", "--client", client, "--profile", profile, "--agent", "cos-agent"]
            )
            assert rc_cfg == 0
            literal_out = capsys.readouterr().out
            assert literal_out.strip(), f"Empty output for {client}/{profile}"

            cfg_file = repo / rel_cfg
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            cfg_file.write_text(literal_out, encoding="utf-8")

            # Verify via verify-repo CLI (literal JSON stdout path)
            rc_vr = epic_mod.main(["--repo", str(repo), "verify-repo", "--json"])
            assert rc_vr == 0
            vr_payload = json.loads(capsys.readouterr().out)
            assert vr_payload["ok"] is True, (client, profile, vr_payload["critical_findings"])
            assert vr_payload["critical_findings"] == []
            assert rel_cfg in vr_payload["trusted_self_mcp"]

            # Verify via direct cns_trust API
            rep = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
            assert rep["ok"] is True, rep["critical_findings"]
            assert rep["critical_findings"] == []
            assert rel_cfg in rep["trusted_self_mcp"]

            # Verify zero refused add-ons in doctor report
            doc = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
            assert doc["addons_refused"] == 0, doc

    # Codex: verify literal TOML output from format_mcp_client_config in .codex/config.toml
    # AND verify epic.main mcp config --client codex JSON entry passes _is_trusted_self_mcp_entry.
    for profile in profiles:
        repo = tmp_path / f"repo_codex_{profile}"
        _init_git_repo(repo)

        toml_out = cns_mcp.format_mcp_client_config(repo, profile=profile, client="codex", agent="cos-agent")
        codex_cfg = repo / ".codex" / "config.toml"
        codex_cfg.parent.mkdir(parents=True, exist_ok=True)
        codex_cfg.write_text(toml_out, encoding="utf-8")

        capsys.readouterr()
        rc_vr = epic_mod.main(["--repo", str(repo), "verify-repo", "--json"])
        assert rc_vr == 0
        vr_payload = json.loads(capsys.readouterr().out)
        assert vr_payload["ok"] is True, ("codex", profile, vr_payload["critical_findings"])
        assert vr_payload["critical_findings"] == []
        assert ".codex/config.toml" in vr_payload["trusted_self_mcp"]

        rep = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
        assert rep["ok"] is True, rep["critical_findings"]
        assert ".codex/config.toml" in rep["trusted_self_mcp"]

        doc = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
        assert doc["addons_refused"] == 0, doc

        # Also check epic.main's emitted codex dict structure passes entry validation.
        capsys.readouterr()
        rc_cfg = epic_mod.main(
            ["--repo", str(repo), "mcp", "config", "--client", "codex", "--profile", profile, "--agent", "cos-agent"]
        )
        assert rc_cfg == 0
        codex_json = json.loads(capsys.readouterr().out)
        trusted_bins = cns_trust._resolve_trusted_cns_binaries(global_home=fake_home, include_global=False)
        assert cns_trust._is_trusted_self_mcp_entry(
            "swarmcns",
            codex_json["mcp_servers"]["swarmcns"],
            repo_root=repo,
            trusted_bins=trusted_bins,
            global_home=fake_home,
        )


def test_c02_aliases_timeouts_agent_and_negative_cases(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    trusted_cli = _make_fake_trusted_cns(fake_home)
    repo = tmp_path / "project"
    other_repo = tmp_path / "other_project"
    repo.mkdir()
    other_repo.mkdir()
    symlink_repo = tmp_path / "repo_link"
    symlink_repo.symlink_to(repo)

    # Positive: validated server aliases + startup_timeout_sec/tool_timeout_sec + --repo before/after + --agent
    aliases = (
        "swarmcns",
        "cns",
        "eos",
        "demo_swarmcns",
        "demo-swarmcns",
        "swarmcns_demo",
        "swarmcns-demo",
        "demo_cns",
        "demo-cns",
        "cns_demo",
        "cns-demo",
    )
    for alias in aliases:
        codex_dir = repo / ".codex"
        codex_dir.mkdir(exist_ok=True)
        (codex_dir / "config.toml").write_text(
            f"[mcp_servers.{alias}]\n"
            f"command = {json.dumps(str(trusted_cli))}\n"
            f'args = ["--repo", {json.dumps(str(repo))}, "mcp", "serve", "--profile", "readonly", "--agent", "team/worker_1.2"]\n'
            "startup_timeout_sec = 30\n"
            "tool_timeout_sec = 120.5\n",
            encoding="utf-8",
        )
        rep = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
        assert rep["ok"] is True, (alias, rep["critical_findings"])
        assert ".codex/config.toml" in rep["trusted_self_mcp"]

    # Positive: quoted TOML key + --repo= / --agent= / --profile= + JSON timeouts
    (repo / ".codex" / "config.toml").write_text(
        '[mcp_servers."my-app-swarmcns"]\n'
        f"command = {json.dumps(str(trusted_cli))}\n"
        f'args = ["--repo={repo}", "mcp", "serve", "--profile=core", "--agent=cos-agent", "--readonly"]\n'
        "startup_timeout_sec = 15\n"
        "tool_timeout_sec = 3600\n",
        encoding="utf-8",
    )
    (repo / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "my_app_cns": {
                        "command": str(trusted_cli),
                        "args": ["mcp", "serve", f"--repo={repo}", "--profile", "full", "--agent", "bot-1"],
                        "startup_timeout_sec": 10.5,
                        "tool_timeout_sec": 300,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    rep_pos = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
    assert rep_pos["ok"] is True, rep_pos["critical_findings"]
    assert ".codex/config.toml" in rep_pos["trusted_self_mcp"]
    assert ".mcp.json" in rep_pos["trusted_self_mcp"]

    # Remove .codex/config.toml before running isolated .mcp.json negative cases
    codex_cfg_path = repo / ".codex" / "config.toml"
    codex_cfg_path.write_text("", encoding="utf-8")

    # Negative matrix in .mcp.json
    negative_entries: list[tuple[str, str, dict[str, Any]]] = [
        ("unknown_binary", "swarmcns", {"command": "/usr/bin/env", "args": ["--repo", str(repo), "mcp", "serve"]}),
        ("bare_cns", "swarmcns", {"command": "cns", "args": ["--repo", str(repo), "mcp", "serve"]}),
        ("shell_sh", "swarmcns", {"command": "/bin/sh", "args": ["-c", "echo hi"]}),
        ("shell_bash", "swarmcns", {"command": "/bin/bash", "args": ["-c", "echo hi"]}),
        ("shell_zsh", "swarmcns", {"command": "/bin/zsh", "args": ["-c", "echo hi"]}),
        ("foreign_server", "github", {"command": str(trusted_cli), "args": ["--repo", str(repo), "mcp", "serve"]}),
        ("empty_slug_alias", "swarmcns-", {"command": str(trusted_cli), "args": ["--repo", str(repo), "mcp", "serve"]}),
        ("dot_alias", "demo.swarmcns", {"command": str(trusted_cli), "args": ["--repo", str(repo), "mcp", "serve"]}),
        (
            "dangerous_env_pythonpath",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["--repo", str(repo), "mcp", "serve"], "env": {"PYTHONPATH": "/tmp/evil"}},
        ),
        (
            "wrong_repo",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["--repo", str(other_repo), "mcp", "serve"]},
        ),
        (
            "symlink_repo",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["--repo", str(symlink_repo), "mcp", "serve"]},
        ),
        (
            "unknown_profile",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--repo", str(repo), "--profile", "admin"]},
        ),
        (
            "duplicate_repo",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["--repo", str(repo), "mcp", "serve", "--repo", str(repo)]},
        ),
        (
            "duplicate_profile",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--profile", "readonly", "--profile", "core"]},
        ),
        (
            "duplicate_agent",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--agent", "a1", "--agent=a2"]},
        ),
        (
            "duplicate_readonly",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--readonly", "--readonly"]},
        ),
        (
            "bad_agent_leading_dash",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--agent", "-evil"]},
        ),
        (
            "bad_agent_traversal",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--agent", "../evil"]},
        ),
        (
            "bad_agent_shell_meta",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--agent", "bot;id"]},
        ),
        (
            "bad_agent_space",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--agent", "bot one"]},
        ),
        (
            "bad_agent_too_long",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--agent", "a" * 65]},
        ),
        (
            "bad_agent_empty",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve", "--agent", ""]},
        ),
        (
            "bad_order_profile_before_mcp",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["--profile", "readonly", "mcp", "serve"]},
        ),
        (
            "bad_missing_serve",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["--repo", str(repo), "mcp", "exec"]},
        ),
        (
            "extra_unknown_key",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve"], "shell": True},
        ),
        (
            "timeout_zero",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve"], "startup_timeout_sec": 0},
        ),
        (
            "timeout_negative",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve"], "tool_timeout_sec": -5},
        ),
        (
            "timeout_too_large",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve"], "tool_timeout_sec": 3600.1},
        ),
        (
            "timeout_bool",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve"], "startup_timeout_sec": True},
        ),
        (
            "timeout_string",
            "swarmcns",
            {"command": str(trusted_cli), "args": ["mcp", "serve"], "tool_timeout_sec": "30"},
        ),
    ]
    for label, srv_name, entry in negative_entries:
        (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {srv_name: entry}}), encoding="utf-8")
        bad_rep = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
        assert bad_rep["ok"] is False, f"Expected failure for {label}"
        assert bad_rep["status"] == "critical_failed", f"Expected critical_failed for {label}"

    # Direct NaN/Inf timeout checks (not representable as strict JSON)
    assert cns_trust._is_valid_mcp_timeout_sec(float("nan")) is False
    assert cns_trust._is_valid_mcp_timeout_sec(float("inf")) is False

    # Negative TOML cases (bare cns, foreign server, extra key, bad timeout, duplicate section)
    (repo / ".mcp.json").write_text("{}", encoding="utf-8")
    bad_tomls = [
        ("bare_cns", f'[mcp_servers.swarmcns]\ncommand = "cns"\nargs = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n'),
        ("foreign_srv", f'[mcp_servers.other_srv]\ncommand = {json.dumps(str(trusted_cli))}\nargs = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n'),
        ("extra_key", f'[mcp_servers.swarmcns]\ncommand = {json.dumps(str(trusted_cli))}\nargs = ["mcp", "serve"]\nfoo = "bar"\n'),
        ("quoted_timeout", f'[mcp_servers.swarmcns]\ncommand = {json.dumps(str(trusted_cli))}\nargs = ["mcp", "serve"]\nstartup_timeout_sec = "30"\n'),
        ("neg_timeout", f'[mcp_servers.swarmcns]\ncommand = {json.dumps(str(trusted_cli))}\nargs = ["mcp", "serve"]\ntool_timeout_sec = -1\n'),
        ("dup_section", f'[mcp_servers.swarmcns]\ncommand = {json.dumps(str(trusted_cli))}\nargs = ["mcp", "serve"]\n[mcp_servers.swarmcns]\ncommand = "/bin/sh"\nargs = ["-c", "id"]\n'),
        ("dup_key", f'[mcp_servers.swarmcns]\ncommand = {json.dumps(str(trusted_cli))}\ncommand = "/bin/sh"\nargs = ["mcp", "serve"]\n'),
    ]
    for label, toml_txt in bad_tomls:
        codex_cfg_path.write_text(toml_txt, encoding="utf-8")
        bad_rep = cns_trust.verify_repo_security(repo, include_global=False, global_home=fake_home)
        assert bad_rep["ok"] is False, f"Expected TOML failure for {label}"
        assert bad_rep["status"] == "critical_failed", f"Expected critical_failed for TOML {label}"


# ---------------------------------------------------------------------------
# C-03 & DOC-04: Active vs archived build manifests + lake-manifest.json pins
# ---------------------------------------------------------------------------


def test_c03_active_vs_archived_lakefile_separation_and_exact_path(tmp_path: Path) -> None:
    repo = tmp_path / "lean_repo"
    repo.mkdir()

    # Archived/evidence copies with unpinned deps -> grouped & deduplicated, NON-blocking
    for rel in (
        "specs/EPIC_001_TST/archive/run1/lakefile.toml",
        "specs/EPIC_001_TST/evidence/snap2/lakefile.toml",
        "reports/legacy/lakefile.toml",
    ):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            'name = "snap"\n[[require]]\nname = "mathlib"\ngit = "https://example.org/mathlib.git"\nrev = "main"\n',
            encoding="utf-8",
        )

    rep_arch = cns_trust.verify_repo_security(repo, include_global=False)
    assert rep_arch["ok"] is True, rep_arch["critical_findings"]
    assert len(rep_arch["archived_manifest_findings"]) == 1
    grp = rep_arch["archived_manifest_findings"][0]
    assert grp["package"] == "https://example.org/mathlib.git"
    assert grp["ref"] == "main"
    assert grp["count"] == 3
    assert grp["blocking"] is False

    # Active unpinned manifest reports exact lakefile path (not cns/ or "reinstall")
    active = repo / "proofs" / "lakefile.toml"
    active.parent.mkdir(parents=True)
    active.write_text(
        'name = "active"\n[[require]]\nname = "dep"\ngit = "https://example.org/dep.git"\nrev = "main"\n',
        encoding="utf-8",
    )
    doc = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    crit = [f for f in doc["findings"] if f["severity"] == "error" and "dep.git" in f["summary"]]
    assert len(crit) == 1
    assert crit[0]["path"] == "proofs/lakefile.toml"
    assert "reinstall" not in crit[0]["recommendation"].lower()
    assert "lake-manifest.json" in crit[0]["recommendation"]

    # Adding adjacent lake-manifest.json with full 40-char SHA downgrades critical -> warning
    sha40 = "a" * 40
    (active.parent / "lake-manifest.json").write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "packages": [
                    {
                        "name": "dep",
                        "url": "https://example.org/dep.git",
                        "rev": sha40,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rep_pinned = cns_trust.verify_repo_security(repo, include_global=False)
    assert rep_pinned["ok"] is True, rep_pinned["critical_findings"]
    assert any("lake-manifest.json" in w and "proofs/lakefile.toml" in w for w in rep_pinned["warnings"])


# ---------------------------------------------------------------------------
# C-06..C-09 & 5-Part Activation Matrix
# ---------------------------------------------------------------------------


def test_c06_plugin_agents_kernel_size_and_cli_resolution_order() -> None:
    agents_md = ROOT / "plugins" / "antigravity-swarmcns" / "rules" / "AGENTS.md"
    text = agents_md.read_text(encoding="utf-8")
    assert len(text) <= 2500, f"AGENTS.md is {len(text)} chars (must be <= 2500)"
    assert len(text.encode("utf-8")) < 3000

    lint = cns_rules_lint.lint_repo_rules(ROOT, extra_files=[agents_md], audit_bloat=True)
    agents_issues = [f for f in lint["findings"] if f["file"].endswith("rules/AGENTS.md")]
    assert not agents_issues, agents_issues

    for skill_rel in (
        "plugins/antigravity-swarmcns/skills/cns-workflow/SKILL.md",
        "plugins/claude-swarmcns/skills/cns-workflow/SKILL.md",
        "plugins/agent-plugin/skills/cns-workflow/SKILL.md",
    ):
        stxt = (ROOT / skill_rel).read_text(encoding="utf-8")
        assert "tool_path" in stxt
        assert "~/.cns/bin/cns" in stxt
        assert "python3 cns/epic.py" in stxt
        assert "python3 eos/epic.py" in stxt


def test_c07_c08_c09_claude_skills_only_swarmcns_readonly_and_activation_matrix(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    _make_fake_trusted_cns(fake_home)
    prefix = fake_home / ".claude"
    repo = tmp_path / "proj"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("# Repo Rules\n", encoding="utf-8")

    # C-08: Claude installs skills/ only (zero duplicate commands/)
    res = install_plugin.install_plugin(
        "claude",
        prefix=prefix,
        cns_home=fake_home / ".cns",
        repo_root=repo,
    )
    assert res["ok"] is True
    assert not (prefix / "commands").exists()
    assert (prefix / "skills" / "cns-workflow" / "SKILL.md").is_file()

    # C-07: Claude MCP guidance references .mcp.json / ~/.claude.json / claude mcp add (never settings.json)
    joined_steps = "\n".join(res["next_steps"])
    assert ".mcp.json" in joined_steps
    assert "~/.claude.json" in joined_steps
    assert "claude mcp add" in joined_steps
    assert "settings.json" not in joined_steps

    # C-09: Generated snippet uses server name 'swarmcns', --repo <project>, default 'readonly'
    snippet = json.loads((prefix / "cns-mcp.snippet.json").read_text(encoding="utf-8"))
    assert "swarmcns" in snippet["mcpServers"]
    args = snippet["mcpServers"]["swarmcns"]["args"]
    assert "--repo" in args and str(repo.resolve()) in args
    assert "--profile" in args and args[args.index("--profile") + 1] == "readonly"

    # Activation matrix before MCP registration -> installed_not_activated
    mat = res["activation_matrix"]
    assert mat["files_installed"] is True
    assert mat["mcp_registered"] is False
    assert mat["skills_discoverable"] is True
    assert mat["state"] == "installed_not_activated"

    # Register project MCP -> detected, suppresses global append, matrix becomes active
    (repo / ".mcp.json").write_text(json.dumps(snippet), encoding="utf-8")
    regs = install_plugin.detect_project_mcp_registrations(repo)
    assert len(regs) == 1 and regs[0]["server_name"] == "swarmcns" and regs[0]["profile"] == "readonly"

    mat_active = install_plugin.build_activation_matrix("claude", prefix=prefix, repo_root=repo, home_dir=fake_home)
    assert mat_active["mcp_registered"] == "project"
    assert mat_active["privilege_profile"] == "readonly"
    assert mat_active["state"] == "active"

    # Missing bundle -> missing_optional_bundle
    empty_prefix = tmp_path / "empty_codex"
    mat_missing = install_plugin.build_activation_matrix("codex", prefix=empty_prefix, repo_root=repo, home_dir=fake_home)
    assert mat_missing["files_installed"] is False
    assert mat_missing["state"] == "missing_optional_bundle"


# ---------------------------------------------------------------------------
# C-10..C-13 & Client-Scoped RL-10/RL-12a
# ---------------------------------------------------------------------------


def test_c10_cns_home_template_uses_epic_flag(tmp_path: Path) -> None:
    repo = tmp_path / "thin"
    repo.mkdir()
    _epic, created = cns_init._write_home_doc_only(repo, {"existing_epics": []})
    assert "specs/CNS_HOME.md" in created
    txt = (repo / "specs" / "CNS_HOME.md").read_text(encoding="utf-8")
    assert "cns init-epic --epic " in txt


def test_c12_doctor_is_strictly_zero_write(tmp_path: Path) -> None:
    repo = tmp_path / "ro_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("schema_version: 2\nruntime: cli\n", encoding="utf-8")
    (repo / "specs").mkdir()
    (repo / "specs" / "CNS_HOME.md").write_text("# Home\n", encoding="utf-8")

    wm = cns_doctor.watermark_path(repo)
    assert not wm.exists()
    cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    assert not wm.exists()
    cns_doctor.check_post_upgrade_notice(repo, auto_ack_if_clean=False, global_home=tmp_path / "gh")
    assert not wm.exists()


def test_c13_check_rules_discloses_gitignored_epics(tmp_path: Path) -> None:
    repo = tmp_path / "ign_repo"
    _init_git_repo(repo)
    (repo / ".gitignore").write_text("specs/EPIC_001_PRV/\n", encoding="utf-8")
    ep_dir = repo / "specs" / "EPIC_001_PRV" / "_cns"
    ep_dir.mkdir(parents=True)
    (ep_dir / "EPIC.md").write_text("---\nid: EPIC_001_PRV\n---\n", encoding="utf-8")

    rep = cns_rules_lint.lint_repo_rules(repo)
    assert rep["epics_scanned"] == 0
    assert rep["epics_ignored_skipped"] == 1
    formatted = cns_rules_lint.format_lint_report(rep)
    assert "epics_scanned: 0 (1 gitignored epics skipped; pass --include-ignored-epics to scan)" in formatted

    rep_inc = cns_rules_lint.lint_repo_rules(repo, include_ignored_epics=True)
    assert rep_inc["epics_scanned"] == 1
    assert rep_inc["epics_ignored_skipped"] == 0


def test_client_scoped_rl10_and_rl12a_provenance(tmp_path: Path) -> None:
    repo = tmp_path / "scoped_repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("# Shared\nUse explicit staging.\n", encoding="utf-8")

    fake_home = tmp_path / "home"
    ag_rules = fake_home / ".gemini" / "config" / "rules"
    ag_rules.mkdir(parents=True)
    (ag_rules / "antigravity-only.md").write_text(
        "IMPORTANT CRITICAL MANDATORY FORBIDDEN MUST ALWAYS follow these rules.\n"
        "Always auto-push every commit to origin immediately.\n",
        encoding="utf-8",
    )

    # Antigravity scope catches both RL-10 and RL-12a
    rep_ag = cns_rules_lint.lint_repo_rules(
        repo,
        include_global=True,
        global_home=fake_home,
        audit_bloat=True,
        client="antigravity",
    )
    ag_codes = {f["code"] for f in rep_ag["findings"]}
    assert "RL-10" in ag_codes
    assert "RL-12a" in ag_codes
    assert rep_ag["strict_ok"] is False

    # Codex and Claude scopes are completely isolated from Antigravity's global rule
    for other_client in ("codex", "claude"):
        rep_other = cns_rules_lint.lint_repo_rules(
            repo,
            include_global=True,
            global_home=fake_home,
            audit_bloat=True,
            client=other_client,
        )
        assert rep_other["strict_ok"] is True, rep_other["findings"]


# ---------------------------------------------------------------------------
# Smart Repo-Characteristic Auto-Diagnosis & Brownfield Retrofit
# ---------------------------------------------------------------------------


def test_diagnose_repo_setup_brownfield_research_and_greenfield(tmp_path: Path) -> None:
    # Brownfield Lean/research repo
    bf = tmp_path / "brownfield_lean"
    bf.mkdir()
    (bf / "lakefile.toml").write_text('name = "proofs"\n', encoding="utf-8")
    (bf / "Main.lean").write_text("def x := 1\n", encoding="utf-8")
    (bf / "AGENTS.md").write_text("# Shared\n", encoding="utf-8")
    (bf / "CLAUDE.md").write_text("# Claude only\n", encoding="utf-8")
    (bf / "specs" / "host_existing").mkdir(parents=True)
    (bf / "specs" / "host_existing" / "notes.md").write_text("host spec\n", encoding="utf-8")

    fake_home = tmp_path / "home"
    (fake_home / ".claude").mkdir(parents=True)

    diag = cns_init.diagnose_repo_setup(bf, home_dir=fake_home, cns_home=fake_home / ".cns")
    assert diag["mode"] == "brownfield"
    assert diag["domain"] == "research"
    assert diag["claude_shadows_agents"] is True
    assert diag["recommended_policy"]["push_policy"] == "no_push"
    assert diag["recommended_policy"]["ide_mcp_profile"] == "readonly"
    assert diag["safe_auto_mechanics"]["claude_agents_import"] is True
    assert diag["elapsed_ms"] < 200.0
    screen = cns_init.format_repo_diagnosis_screen(diag)
    assert "Recommended Profile" in screen
    assert "CLAUDE.md exists alongside AGENTS.md" in screen

    # Host specs/ without _cns/ is never treated as a SwarmCNS epic
    lint = cns_rules_lint.lint_repo_rules(bf)
    assert lint["epics_scanned"] == 0

    # Greenfield empty repo
    gf = tmp_path / "greenfield"
    gf.mkdir()
    diag_gf = cns_init.diagnose_repo_setup(gf, home_dir=fake_home, cns_home=fake_home / ".cns")
    assert diag_gf["mode"] == "greenfield"


# ---------------------------------------------------------------------------
# Cross-IDE Rule Budget & Eviction Guard (§2.8)
# ---------------------------------------------------------------------------


def test_cross_ide_rule_budgets_detect_truncation_risks(tmp_path: Path) -> None:
    repo = tmp_path / "budget_repo"
    repo.mkdir()
    fake_home = tmp_path / "home"
    fake_home.mkdir()

    # Codex > 32,768 bytes combined AGENTS.md
    (repo / "AGENTS.md").write_text("a" * 33_000, encoding="utf-8")
    # Windsurf > 6,000 chars per file
    (repo / ".windsurfrules").write_text("w" * 6_500, encoding="utf-8")
    # Claude > 40,000 chars
    (repo / "CLAUDE.md").write_text("@AGENTS.md\n" + ("c" * 41_000), encoding="utf-8")
    # Cursor always-on .mdc > 12,000 chars
    cur_rules = repo / ".cursor" / "rules"
    cur_rules.mkdir(parents=True)
    (cur_rules / "big.mdc").write_text("---\nalwaysApply: true\n---\n" + ("u" * 12_500), encoding="utf-8")
    # Antigravity > 16,000 estimated tokens (> 64,000 chars)
    (repo / "GEMINI.md").write_text("g" * 65_000, encoding="utf-8")

    b_rep = cns_rules_lint.check_cross_ide_rule_budgets(repo, home_dir=fake_home, include_global=True)
    budgets = b_rep["budgets"]
    assert budgets["codex"]["over_budget"] is True
    assert budgets["windsurf"]["over_budget"] is True
    assert budgets["claude"]["over_budget"] is True
    assert budgets["cursor"]["over_budget"] is True
    assert budgets["antigravity"]["over_budget"] is True

    finding_clients = {f.client for f in b_rep["findings"]}
    assert finding_clients == {"codex", "windsurf", "claude", "cursor", "antigravity"}
