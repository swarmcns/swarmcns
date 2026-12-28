"""Tests for S5-06: 1-Command Auto-Detect IDE MCP Setup (`cns mcp setup`)."""

from __future__ import annotations

import ast
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_clients  # noqa: E402
import cns_config  # noqa: E402
import cns_deps  # noqa: E402
import cns_doctor  # noqa: E402

EPIC_PY = FRAMEWORK / "epic.py"


def _run_epic(*args: str, cwd: Path | None = None, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(EPIC_PY), *args],
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _seed_fake_cns_bin(home: Path) -> Path:
    bin_path = home / ".cns" / "bin" / "cns"
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    bin_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(bin_path, 0o755)
    return bin_path.resolve()


def _seed_all_six_ides_home(home: Path) -> dict[str, Path]:
    paths = {
        "antigravity": home / ".gemini" / "config" / "mcp_config.json",
        "claude": home / ".claude.json",
        "codex": home / ".codex" / "config.toml",
        "cursor": home / ".cursor" / "mcp.json",
        "opencode": home / ".config" / "opencode" / "opencode.json",
        "windsurf": home / ".codeium" / "windsurf" / "mcp_config.json",
    }
    for p in paths.values():
        p.parent.mkdir(parents=True, exist_ok=True)

    paths["antigravity"].write_text(
        json.dumps(
            {
                "mcpServers": {
                    "github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]},
                },
                "customSetting": True,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    paths["claude"].write_text(
        json.dumps(
            {
                "mcpServers": {
                    "fs": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]},
                },
                "numStartups": 42,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    paths["codex"].write_text(
        "# Existing Codex config\n"
        'model = "gpt-5"\n\n'
        "[mcp_servers.github]\n"
        'command = "npx"\n'
        'args = ["-y", "@modelcontextprotocol/server-github"]\n',
        encoding="utf-8",
    )
    paths["cursor"].write_text(
        json.dumps(
            {
                "mcpServers": {
                    "linear": {"command": "npx", "args": ["-y", "mcp-remote", "https://mcp.linear.app/sse"]},
                }
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    paths["opencode"].write_text(
        json.dumps(
            {
                "$schema": "https://opencode.ai/config.json",
                "mcp": {
                    "docs": {"type": "local", "command": ["echo", "docs"], "enabled": True},
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    paths["windsurf"].write_text(
        json.dumps(
            {
                "mcpServers": {
                    "postgres": {"command": "uvx", "args": ["mcp-server-postgres"]},
                }
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return paths


def _extract_command_tokens(ide: str, data: dict[str, Any]) -> list[str]:
    if ide == "opencode":
        entry = data["mcp"]["swarmcns"]
        return list(entry["command"])
    if ide == "codex":
        entry = data["mcp_servers"]["swarmcns"]
        return [entry["command"], *entry["args"]]
    entry = data["mcpServers"]["swarmcns"]
    return [entry["command"], *entry["args"]]


def test_registry_sync_and_zero_network_imports() -> None:
    assert cns_clients.MCP_SETUP_IDES == (
        "antigravity",
        "claude",
        "codex",
        "cursor",
        "opencode",
        "windsurf",
    )
    assert cns_clients.MCP_SETUP_PROFILES == cns_config.VALID_MCP_PROFILES
    assert cns_clients.DEFAULT_MCP_SETUP_PROFILE == "core"

    tree = ast.parse((FRAMEWORK / "cns_clients.py").read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint({"urllib", "http", "socket", "ssl", "requests", "httpx"})

    # Keep epic.py startup lazy (cns_clients not imported until `mcp setup` runs).
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(FRAMEWORK)!r}); "
                "import epic; epic.build_parser(_argv=['status']); "
                "assert 'cns_clients' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stdout + probe.stderr


def test_detect_installed_ides_empty_multi_alt_and_symlink_safety(tmp_path: Path) -> None:
    empty_home = tmp_path / "empty_home"
    empty_repo = tmp_path / "empty_repo"
    empty_home.mkdir()
    empty_repo.mkdir()
    assert cns_clients.detect_installed_ides(home_dir=empty_home, repo_root=empty_repo) == []
    assert list(empty_home.iterdir()) == []
    assert list(empty_repo.iterdir()) == []

    # AGENTS.md alone must not trigger Codex auto-detection.
    (empty_repo / "AGENTS.md").write_text("# Shared AGENTS\n", encoding="utf-8")
    assert cns_clients.detect_installed_ides(home_dir=empty_home, repo_root=empty_repo) == []

    # Repo-only `.codex/` should detect Codex and expose expanded absolute paths.
    (empty_repo / ".codex").mkdir()
    repo_only = cns_clients.detect_installed_ides(home_dir=empty_home, repo_root=empty_repo)
    assert [d["ide"] for d in repo_only] == ["codex"]
    assert repo_only[0]["in_repo"] is True
    assert repo_only[0]["in_home"] is False
    assert Path(repo_only[0]["user_config_path"]).is_absolute()
    assert not repo_only[0]["user_config_path"].startswith("~/")
    assert Path(repo_only[0]["repo_config_path"]).is_absolute()

    # Full 6-IDE home detection (with Claude falling back to `.claude/settings.json` when `.claude.json` absent).
    home = tmp_path / "multi_home"
    (home / ".gemini" / "config").mkdir(parents=True)
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
    (home / ".codex").mkdir(parents=True)
    (home / ".cursor").mkdir(parents=True)
    (home / ".config" / "opencode").mkdir(parents=True)
    (home / ".codeium" / "windsurf").mkdir(parents=True)

    found = cns_clients.detect_installed_ides(home_dir=home)
    by_ide = {d["ide"]: d for d in found}
    assert set(by_ide) == set(cns_clients.MCP_SETUP_IDES)
    assert by_ide["claude"]["user_config_path"] == str((home / ".claude" / "settings.json").resolve())
    assert by_ide["claude"]["user_config_exists"] is True
    for ide, info in by_ide.items():
        assert not info["user_config_path"].startswith("~/"), ide
        assert Path(info["user_config_path"]).is_absolute(), ide

    # Symlinked `.cursor` directory must not be detected.
    sym_home = tmp_path / "sym_home"
    sym_home.mkdir()
    outside = tmp_path / "outside_cursor"
    outside.mkdir()
    (sym_home / ".cursor").symlink_to(outside)
    assert cns_clients.detect_installed_ides(home_dir=sym_home) == []


def test_setup_dry_run_writes_nothing_and_returns_diffs(tmp_path: Path) -> None:
    home = tmp_path / "dry_home"
    _seed_fake_cns_bin(home)
    paths = _seed_all_six_ides_home(home)
    originals = {ide: p.read_bytes() for ide, p in paths.items()}

    res = cns_clients.setup_mcp_clients(
        ide="all",
        profile="core",
        scope="user",
        home_dir=home,
        dry_run=True,
    )
    assert res["ok"] is True
    assert res["status"] == "dry_run"
    assert res["dry_run"] is True
    assert res["apply"] is False
    assert set(res["selected_ides"]) == set(cns_clients.MCP_SETUP_IDES)
    assert res["summary"]["would_update"] == 6
    assert res["summary"]["updated"] == 0
    assert res["summary"]["created"] == 0

    for item in res["results"]:
        assert item["status"] == "would_update"
        assert item["backup_path"] is None
        assert "swarmcns" in item["diff"]
        assert "---" in item["diff"] and "+++" in item["diff"]

    # Zero bytes changed and zero .bak files created on dry-run.
    for ide, p in paths.items():
        assert p.read_bytes() == originals[ide], ide
    assert list(home.rglob("*.bak")) == []


def test_setup_apply_preserves_siblings_creates_0600_backups_doc23_doc24_and_idempotent(tmp_path: Path) -> None:
    home = tmp_path / "apply_home"
    repo = tmp_path / "sample_repo"
    repo.mkdir()
    cns_bin = _seed_fake_cns_bin(home)
    paths = _seed_all_six_ides_home(home)
    originals = {ide: p.read_bytes() for ide, p in paths.items()}

    res = cns_clients.setup_mcp_clients(
        ide="all",
        profile="core",
        scope="user",
        home_dir=home,
        dry_run=False,
    )
    assert res["ok"] is True
    assert res["status"] == "applied"
    assert res["summary"]["updated"] == 6
    assert res["summary"]["errors"] == 0

    for item in res["results"]:
        ide = item["ide"]
        cfg_path = paths[ide]
        bak_path = Path(item["backup_path"])
        assert bak_path.is_file()
        assert bak_path.name.startswith(f"{cfg_path.name}.") and bak_path.name.endswith(".bak")
        assert bak_path.read_bytes() == originals[ide]
        assert stat.S_IMODE(bak_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600

        raw = cfg_path.read_text(encoding="utf-8")
        if ide == "codex":
            parsed = cns_deps._parse_toml(raw)
            assert parsed["model"] == "gpt-5"
            assert parsed["mcp_servers"]["github"]["command"] == "npx"
            assert "swarmcns" in parsed["mcp_servers"]
        else:
            parsed = json.loads(raw)
            if ide == "antigravity":
                assert parsed["customSetting"] is True
                assert "github" in parsed["mcpServers"]
                assert "swarmcns" in parsed["mcpServers"]
            elif ide == "claude":
                assert parsed["numStartups"] == 42
                assert "fs" in parsed["mcpServers"]
                assert "swarmcns" in parsed["mcpServers"]
            elif ide == "cursor":
                assert "linear" in parsed["mcpServers"]
                assert "swarmcns" in parsed["mcpServers"]
            elif ide == "opencode":
                assert parsed["$schema"] == "https://opencode.ai/config.json"
                assert "docs" in parsed["mcp"]
                assert parsed["mcp"]["swarmcns"]["type"] == "local"
                assert parsed["mcp"]["swarmcns"]["enabled"] is True
            elif ide == "windsurf":
                assert "postgres" in parsed["mcpServers"]
                assert "swarmcns" in parsed["mcpServers"]

        cmd_tokens = _extract_command_tokens(ide, parsed)
        assert cmd_tokens[0] == str(cns_bin)
        assert "--profile" in cmd_tokens and cmd_tokens[cmd_tokens.index("--profile") + 1] == "core"
        for tok in cmd_tokens:
            assert not tok.startswith("~/"), f"DOC-23 violation for {ide}: {tok!r}"

    # Verify DOC-23 and DOC-24 scanners report zero findings against the fake home.
    doc23_findings, _ = cns_doctor._scan_unexpanded_tilde_mcp_configs_doc23(repo, include_global=True, home_dir=home)
    assert doc23_findings == []
    doc24_findings, _ = cns_doctor._scan_cloud_mcp_configs_doc24(repo, include_global=True, home_dir=home)
    assert doc24_findings == []

    # Idempotent re-run produces `unchanged` and creates zero extra backups.
    bak_count_before = len(list(home.rglob("*.bak")))
    rerun = cns_clients.setup_mcp_clients(
        ide="all",
        profile="core",
        scope="user",
        home_dir=home,
        dry_run=False,
    )
    assert rerun["ok"] is True
    assert rerun["status"] == "unchanged"
    assert rerun["summary"]["unchanged"] == 6
    assert rerun["summary"]["updated"] == 0
    assert len(list(home.rglob("*.bak"))) == bak_count_before


@pytest.mark.parametrize("profile", ["primitives", "core", "readonly"])
def test_setup_profiles_and_profile_switch_backup(tmp_path: Path, profile: str) -> None:
    home = tmp_path / f"prof_{profile}"
    _seed_fake_cns_bin(home)
    cursor_cfg = home / ".cursor" / "mcp.json"
    codex_cfg = home / ".codex" / "config.toml"
    cursor_cfg.parent.mkdir(parents=True)
    codex_cfg.parent.mkdir(parents=True)
    cursor_cfg.write_text('{"mcpServers": {"other": {"command": "echo"}}}\n', encoding="utf-8")
    codex_cfg.write_text('[mcp_servers.other]\ncommand = "echo"\n', encoding="utf-8")

    first = cns_clients.setup_mcp_clients(ide="all", profile=profile, scope="user", home_dir=home, dry_run=False)
    assert first["ok"] is True
    assert first["summary"]["updated"] == 2

    cur_data = json.loads(cursor_cfg.read_text(encoding="utf-8"))
    assert cur_data["mcpServers"]["other"] == {"command": "echo"}
    assert cur_data["mcpServers"]["swarmcns"]["args"][-3:] == [profile, "--agent", "cos-agent"]

    cx_data = cns_deps._parse_toml(codex_cfg.read_text(encoding="utf-8"))
    assert cx_data["mcp_servers"]["other"] == {"command": "echo"}
    assert cx_data["mcp_servers"]["swarmcns"]["args"][-3:] == [profile, "--agent", "cos-agent"]

    # Switching to another profile updates cleanly and saves a backup containing the prior profile.
    next_profile = "readonly" if profile != "readonly" else "primitives"
    second = cns_clients.setup_mcp_clients(ide="cursor", profile=next_profile, scope="user", home_dir=home, dry_run=False)
    assert second["ok"] is True
    assert second["results"][0]["status"] == "updated"
    bak_text = Path(second["results"][0]["backup_path"]).read_text(encoding="utf-8")
    assert f'"{profile}"' in bak_text
    assert f'"{next_profile}"' in cursor_cfg.read_text(encoding="utf-8")


def test_setup_repo_scope_and_http_transport_zero_secrets(tmp_path: Path) -> None:
    home = tmp_path / "repo_home"
    repo = tmp_path / "my_repo"
    home.mkdir()
    repo.mkdir()
    _seed_fake_cns_bin(home)

    # HTTP transport uses env-var placeholder ONLY (never raw tokens).
    for ide in cns_clients.MCP_SETUP_IDES:
        res = cns_clients.setup_mcp_clients(
            ide=ide,
            profile="cloud_worker",
            scope="repo",
            transport="http",
            http_url="https://hub.example.test/mcp",
            repo_root=repo,
            home_dir=home,
            dry_run=False,
        )
        assert res["ok"] is True, (ide, res)
        cfg_path = Path(res["results"][0]["config_path"])
        assert cfg_path.is_file()
        raw = cfg_path.read_text(encoding="utf-8")
        assert "CNS_MCP_TOKEN" in raw
        assert "cns_mcp_" not in raw
        assert "~/" not in raw

    # DOC-23 & DOC-24 clean across repo configs.
    doc23_findings, _ = cns_doctor._scan_unexpanded_tilde_mcp_configs_doc23(repo, include_global=False)
    assert doc23_findings == []
    doc24_findings, _ = cns_doctor._scan_cloud_mcp_configs_doc24(repo, include_global=False)
    assert doc24_findings == []

    # Negative: raw secret / query token / userinfo / bad params fail closed.
    for bad_url in (
        "https://hub.example.test/mcp?token=cns_mcp_supersecret12345",
        "https://user:pass@hub.example.test/mcp",
        "https://hub.example.test/cns_mcp_abcdef1234567890",
        "ftp://hub.example.test/mcp",
        "~/local/socket",
    ):
        with pytest.raises(ValueError):
            cns_clients.setup_mcp_clients(
                ide="cursor",
                scope="repo",
                transport="http",
                http_url=bad_url,
                repo_root=repo,
                home_dir=home,
                dry_run=True,
            )

    with pytest.raises(ValueError):
        cns_clients.setup_mcp_clients(ide="bogus", home_dir=home)
    with pytest.raises(ValueError):
        cns_clients.setup_mcp_clients(ide="cursor", profile="bogus", home_dir=home)
    with pytest.raises(ValueError):
        cns_clients.setup_mcp_clients(ide="cursor", scope="bogus", home_dir=home)
    with pytest.raises(ValueError):
        cns_clients.setup_mcp_clients(ide="cursor", scope="repo", repo_root=None, home_dir=home)
    with pytest.raises(ValueError):
        cns_clients.setup_mcp_clients(ide="cursor", transport="sse", home_dir=home)


def test_setup_fails_closed_on_corrupt_files_and_symlinks(tmp_path: Path) -> None:
    home = tmp_path / "bad_home"
    (home / ".cursor").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)
    (home / ".claude").mkdir(parents=True)
    (home / ".gemini" / "config").mkdir(parents=True)

    bad_json = home / ".cursor" / "mcp.json"
    bad_json.write_text("{not valid json", encoding="utf-8")

    bad_toml = home / ".codex" / "config.toml"
    bad_toml.write_text("[mcp_servers.swarmcns]\ncommand = 'a'\n\n[mcp_servers.swarmcns]\ncommand = 'b'\n", encoding="utf-8")

    outside = tmp_path / "outside.json"
    outside.write_text('{"mcpServers": {}}\n', encoding="utf-8")
    sym_cfg = home / ".gemini" / "config" / "mcp_config.json"
    sym_cfg.symlink_to(outside)

    bad_container = home / ".claude.json"
    bad_container.write_text('{"mcpServers": ["not-a-dict"]}\n', encoding="utf-8")

    res = cns_clients.setup_mcp_clients(ide="all", scope="user", home_dir=home, dry_run=False)
    assert res["ok"] is False
    assert res["status"] == "error"
    assert res["summary"]["errors"] == 4
    assert bad_json.read_text(encoding="utf-8") == "{not valid json"
    assert outside.read_text(encoding="utf-8") == '{"mcpServers": {}}\n'
    assert bad_container.read_text(encoding="utf-8") == '{"mcpServers": ["not-a-dict"]}\n'
    assert list(home.rglob("*.bak")) == []


def test_cli_mcp_setup_end_to_end(tmp_path: Path) -> None:
    home = tmp_path / "cli_home"
    home.mkdir()
    _seed_fake_cns_bin(home)

    # Empty home -> clean noop exit 0, zero dirs created beyond .cns
    noop = _run_epic("mcp", "setup", "--home-dir", str(home), "--json")
    assert noop.returncode == 0, noop.stdout + noop.stderr
    noop_data = json.loads(noop.stdout)
    assert noop_data["status"] == "noop"
    assert not (home / ".cursor").exists()

    # Seed Cursor + Codex
    (home / ".cursor").mkdir()
    (home / ".cursor" / "mcp.json").write_text('{"mcpServers": {"keep": {"command": "true"}}}\n', encoding="utf-8")
    (home / ".codex").mkdir()
    (home / ".codex" / "config.toml").write_text('[mcp_servers.keep]\ncommand = "true"\n', encoding="utf-8")

    # Default (no --apply / --yes) is dry-run and writes nothing.
    dry = _run_epic("mcp", "setup", "--home-dir", str(home), "--profile", "primitives", "--json")
    assert dry.returncode == 0, dry.stdout + dry.stderr
    dry_data = json.loads(dry.stdout)
    assert dry_data["dry_run"] is True
    assert dry_data["status"] == "dry_run"
    assert "swarmcns" not in (home / ".cursor" / "mcp.json").read_text(encoding="utf-8")

    # --dry-run overrides --apply (safety first).
    override = _run_epic("mcp", "setup", "--home-dir", str(home), "--dry-run", "--apply", "--json")
    assert override.returncode == 0, override.stdout + override.stderr
    assert json.loads(override.stdout)["dry_run"] is True
    assert "swarmcns" not in (home / ".cursor" / "mcp.json").read_text(encoding="utf-8")

    # --apply writes atomically with 0o600 .bak backups.
    applied = _run_epic("mcp", "setup", "--home-dir", str(home), "--profile", "primitives", "--apply", "--json")
    assert applied.returncode == 0, applied.stdout + applied.stderr
    app_data = json.loads(applied.stdout)
    assert app_data["ok"] is True
    assert app_data["status"] == "applied"
    assert app_data["summary"]["updated"] == 2
    assert json.loads((home / ".cursor" / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["keep"] == {"command": "true"}
    assert "swarmcns" in (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert len(list(home.rglob("*.bak"))) == 2

    # --yes works cleanly too (human output, idempotent unchanged).
    yes_run = _run_epic("mcp", "setup", "--home-dir", str(home), "--profile", "primitives", "--yes")
    assert yes_run.returncode == 0, yes_run.stdout + yes_run.stderr
    assert "status=unchanged" in yes_run.stdout

    # Corrupt file returns non-zero exit without clobbering.
    (home / ".cursor" / "mcp.json").write_text("{broken", encoding="utf-8")
    bad_cli = _run_epic("mcp", "setup", "--home-dir", str(home), "--ide", "cursor", "--apply", "--json")
    assert bad_cli.returncode == 1
    assert json.loads(bad_cli.stdout)["ok"] is False
    assert (home / ".cursor" / "mcp.json").read_text(encoding="utf-8") == "{broken"
