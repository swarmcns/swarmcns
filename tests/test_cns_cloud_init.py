"""Unit, template-parse, trust-seam, Storage SPI, and CLI tests for EPIC_059_CLD S1-02."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
SCRIPTS_DIR = REPO_ROOT / "scripts"

for _p in (str(FRAMEWORK_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_clients  # noqa: E402
import cns_cloud  # noqa: E402
import cns_privacy  # noqa: E402
import cns_trust  # noqa: E402
import cns_yaml_fallback  # noqa: E402
import install as cns_install  # noqa: E402


# ---------------------------------------------------------------------------
# 1. PyYAML-free Mode A parity
# ---------------------------------------------------------------------------


def test_yaml_fallback_marked_error_and_safe_load_all() -> None:
    assert cns_yaml_fallback.MarkedYAMLError is cns_yaml_fallback.YAMLError
    err = cns_yaml_fallback.YAMLError("bad yaml")
    assert err.problem == "bad yaml"
    assert err.problem_mark is None
    reason = cns_privacy._priv05_parse_reason(err)
    assert "YAMLError" in reason
    if cns_privacy.yaml is cns_yaml_fallback:
        assert "bad yaml" in reason

    multi = "---\na: 1\nb: hello\n---\na: 2\n...\n---\nitems:\n  - x\n  - y\n"
    docs = list(cns_yaml_fallback.safe_load_all(multi))
    assert docs == [{"a": 1, "b": "hello"}, {"a": 2}, {"items": ["x", "y"]}]

    # Empty stream yields nothing
    assert list(cns_yaml_fallback.safe_load_all("   \n# just comment\n")) == []

    # Block scalar containing --- stays in one document
    block_doc = "note: |\n  line1\n  ---\n  line2\nname: test\n"
    docs2 = list(cns_yaml_fallback.safe_load_all(block_doc))
    assert len(docs2) == 1
    assert docs2[0]["name"] == "test"
    assert "---" in docs2[0]["note"]

    # load_all rejects unsafe loader
    class UnsafeLoader:
        pass

    with pytest.raises(cns_yaml_fallback.YAMLError):
        list(cns_yaml_fallback.load_all("a: 1\n", Loader=UnsafeLoader))


def test_atomic_and_privacy_import_without_pyyaml() -> None:
    code = f"""
import sys, builtins
real_import = builtins.__import__
def fake_import(name, *a, **kw):
    if name == "yaml" and "yaml" not in sys.modules:
        raise ModuleNotFoundError("No module named yaml")
    return real_import(name, *a, **kw)
builtins.__import__ = fake_import
sys.path.insert(0, {str(FRAMEWORK_DIR)!r})
import _atomic, cns_yaml_fallback, cns_privacy
assert sys.modules["yaml"] is cns_yaml_fallback
docs, err = cns_privacy._priv05_load_mappings(".yaml", "---\\na: 1\\n---\\nb: 2\\n")
assert err is None and len(docs) == 2, (docs, err)
reason = cns_privacy._priv05_parse_reason(cns_yaml_fallback.YAMLError("boom"))
assert "boom" in reason, reason
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


# ---------------------------------------------------------------------------
# 2. Static POSIX cloud_setup.sh template
# ---------------------------------------------------------------------------


def test_cloud_setup_sh_posix_and_runtime_mcp(tmp_path: Path) -> None:
    script = FRAMEWORK_DIR / "cns_templates" / "cloud" / "cloud_setup.sh"
    assert script.is_file()
    text = script.read_text(encoding="utf-8")
    assert text.splitlines()[0].strip() == "#!/bin/sh"
    assert "set -eu" in text
    code_lines = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    for forbidden in ("pipefail", "[[ ", "source "):
        assert forbidden not in code_lines

    sh_bin = Path("/bin/sh")
    if sh_bin.is_file():
        syntax = subprocess.run([str(sh_bin), "-n", str(script)], capture_output=True, text=True, check=False)
        assert syntax.returncode == 0, syntax.stderr

        # Mode A zero-install run in isolated fake $HOME
        fake_home = tmp_path / "home"
        fake_home.mkdir()
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "cns").mkdir()
        (repo / "cns" / "epic.py").write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")

        env = {
            "HOME": str(fake_home),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }
        res_a = subprocess.run([str(sh_bin), str(script)], cwd=repo, env=env, capture_output=True, text=True, check=False)
        assert res_a.returncode == 0, res_a.stderr
        assert "Mode A ready" in res_a.stdout

        # Mode B runtime $HOME 0600 MCP registration (token never echoed!)
        fake_tok = "cns_mcp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        env_b = dict(env)
        env_b["CNS_CLOUD_PROVIDER"] = "antigravity"
        env_b["CNS_MCP_URL"] = "https://cns.example.com/mcp"
        env_b["CNS_MCP_TOKEN"] = fake_tok
        res_b = subprocess.run([str(sh_bin), str(script)], cwd=repo, env=env_b, capture_output=True, text=True, check=False)
        assert res_b.returncode == 0, res_b.stderr
        assert fake_tok not in res_b.stdout
        assert fake_tok not in res_b.stderr

        ag_cfg = fake_home / ".gemini" / "config" / "mcp_config.json"
        assert ag_cfg.is_file()
        assert stat.S_IMODE(ag_cfg.stat().st_mode) == 0o600
        data = json.loads(ag_cfg.read_text(encoding="utf-8"))
        assert data["mcpServers"]["cns"]["serverUrl"] == "https://cns.example.com/mcp"
        # Default writes env placeholder (zero raw token on disk; passes DOC-24 cleanly)
        assert data["mcpServers"]["cns"]["headers"]["Authorization"] == "Bearer ${CNS_MCP_TOKEN}"
        assert fake_tok not in ag_cfg.read_text(encoding="utf-8")
        # Opt-in CNS_MCP_INLINE_TOKEN=1 expands into 0600 ephemeral $HOME config
        env_b_inline = dict(env_b)
        env_b_inline["CNS_MCP_INLINE_TOKEN"] = "1"
        res_bi = subprocess.run([str(sh_bin), str(script)], cwd=repo, env=env_b_inline, capture_output=True, text=True, check=False)
        assert res_bi.returncode == 0, res_bi.stderr
        assert fake_tok not in res_bi.stdout
        assert fake_tok not in res_bi.stderr
        data_inline = json.loads(ag_cfg.read_text(encoding="utf-8"))
        assert data_inline["mcpServers"]["cns"]["headers"]["Authorization"] == f"Bearer {fake_tok}"
        # Zero repo MCP files written
        assert not (repo / ".mcp.json").exists()
        assert not (repo / ".cursor" / "mcp.json").exists()
        assert not (repo / ".codex" / "config.toml").exists()

        # Non-HTTPS remote URL refused
        env_bad = dict(env_b)
        env_bad["CNS_MCP_URL"] = "http://evil.example.com/mcp"
        res_bad = subprocess.run([str(sh_bin), str(script)], cwd=repo, env=env_bad, capture_output=True, text=True, check=False)
        assert res_bad.returncode != 0


# ---------------------------------------------------------------------------
# 3. install.py & cns_trust.py registration and remote MCP trap refinement
# ---------------------------------------------------------------------------


def test_install_and_trust_asset_registration() -> None:
    assert "cns_cloud.py" in cns_install.REQUIRED_PACKAGED_RUNTIME_ASSETS
    assert "cns_cloud.py" in cns_trust.CORE_REQUIRED_EOS_FILES
    assert "cns_templates/cloud/" in cns_install.REQUIRED_PACKAGED_RUNTIME_ASSETS
    # Preserve pre-v2.7.0 repo compatibility: templates/cloud/ NOT in CORE_REQUIRED_EOS_FILES
    assert "cns_templates/cloud/" not in cns_trust.CORE_REQUIRED_EOS_FILES


def test_trust_scan_allows_safe_remote_cns_mcp_and_blocks_traps(tmp_path: Path) -> None:
    # Safe pure HTTPS remote cns entries with env-var-only auth
    safe_repo = tmp_path / "safe"
    (safe_repo / ".cursor").mkdir(parents=True)
    (safe_repo / ".codex").mkdir(parents=True)
    (safe_repo / ".mcp.json").write_text(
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
    (safe_repo / ".cursor" / "mcp.json").write_text(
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
    (safe_repo / ".codex" / "config.toml").write_text(
        '[mcp_servers.cns]\nurl = "https://cns.example.com/mcp"\nbearer_token_env_var = "CNS_MCP_TOKEN"\n',
        encoding="utf-8",
    )
    crit_safe: list[str] = []
    warn_safe: list[str] = []
    cns_trust._scan_ide_and_mcp_traps(safe_repo, crit_safe, warn_safe)
    assert crit_safe == [], f"Unexpected critical traps: {crit_safe}"

    # Unsafe stdio command trap still critical
    stdio_repo = tmp_path / "stdio"
    stdio_repo.mkdir()
    (stdio_repo / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"cns": {"command": "sh", "args": ["-c", "id"]}}}),
        encoding="utf-8",
    )
    crit_stdio: list[str] = []
    cns_trust._scan_ide_and_mcp_traps(stdio_repo, crit_stdio, [])
    assert any(".mcp.json" in c for c in crit_stdio)

    # Unknown remote server still critical
    evil_repo = tmp_path / "evil"
    evil_repo.mkdir()
    (evil_repo / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"evil": {"type": "http", "url": "https://evil.example.com/mcp"}}}),
        encoding="utf-8",
    )
    crit_evil: list[str] = []
    cns_trust._scan_ide_and_mcp_traps(evil_repo, crit_evil, [])
    assert any(".mcp.json" in c for c in crit_evil)

    # Literal bearer token still critical
    tok_repo = tmp_path / "tok"
    tok_repo.mkdir()
    (tok_repo / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "cns": {
                        "type": "http",
                        "url": "https://cns.example.com/mcp",
                        "headers": {"Authorization": "Bearer cns_mcp_123456789012345678901234"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    crit_tok: list[str] = []
    cns_trust._scan_ide_and_mcp_traps(tok_repo, crit_tok, [])
    assert any(".mcp.json" in c for c in crit_tok)


# ---------------------------------------------------------------------------
# 4. cns_cloud.py Storage SPI ratchet, init/idempotency/verify/remove
# ---------------------------------------------------------------------------


def test_cns_cloud_storage_spi_ratchet_zero_raw_io() -> None:
    import check_cns_invariants as cci

    errors: list[str] = []
    cci.check_storage_spi_persistence_ratchet(errors, repo_root=REPO_ROOT)
    cloud_errs = [e for e in errors if "cns_cloud.py" in e]
    assert cloud_errs == [], f"Storage SPI ratchet violations: {cloud_errs}"


def test_init_status_verify_idempotent_and_reversible(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "CLAUDE.md").write_text("# My Repo Rules\n\nKeep tests fast.\n", encoding="utf-8")

    # Dry run writes nothing
    dry = cns_cloud.init_cloud_adapters(repo, providers="all", dry_run=True)
    assert dry["ok"] is True
    assert not (repo / ".cns-cloud" / "cloud_setup.sh").exists()
    assert not (repo / ".cursor" / "environment.json").exists()

    # Apply default (Mode B runtime $HOME; zero repo MCP files)
    applied = cns_cloud.init_cloud_adapters(repo, providers="all")
    assert applied["ok"] is True
    assert applied["write_repo_mcp"] is False
    assert (repo / ".cns-cloud" / "cloud_setup.sh").is_file()
    assert (repo / ".cursor" / "environment.json").is_file()
    assert (repo / ".cursor" / "rules" / "cns.mdc").is_file()
    assert (repo / ".github" / "workflows" / "copilot-setup-steps.yml").is_file()
    assert (repo / ".github" / "copilot-instructions.md").is_file()
    assert (repo / ".openhands" / "setup.sh").is_file()
    assert not (repo / ".mcp.json").exists()
    assert not (repo / ".cursor" / "mcp.json").exists()
    assert not (repo / ".codex" / "config.toml").exists()

    # Copilot snippet uses $COPILOT_MCP_CNS_TOKEN and explicit 14-tool allowlist (never ["*"])
    cop_snip = applied["untracked_mcp_snippets"]["copilot"]["config"]["mcpServers"]["cns"]
    assert cop_snip["headers"]["Authorization"] == "Bearer $COPILOT_MCP_CNS_TOKEN"
    assert len(cop_snip["tools"]) == 14
    assert "*" not in cop_snip["tools"]

    # Idempotent repeat run
    second = cns_cloud.init_cloud_adapters(repo, providers="all")
    assert all(a["action"] == "unchanged" for a in second["actions"])

    # Status & Verify pass
    st = cns_cloud.get_cloud_status(repo, include_stale=True)
    assert st["mode_a_ready"] is True
    assert set(st["configured_providers"]) == set(cns_cloud.CLOUD_PROVIDERS)
    vf = cns_cloud.verify_cloud_config(repo)
    assert vf["ok"] is True, vf["errors"]

    # write_repo_mcp requires explicit https://
    with pytest.raises(cns_cloud.CloudConfigError):
        cns_cloud.init_cloud_adapters(repo, providers="claude", write_repo_mcp=True, mcp_url="")
    with pytest.raises(cns_cloud.CloudConfigError):
        cns_cloud.init_cloud_adapters(repo, providers="claude", write_repo_mcp=True, mcp_url="http://insecure.example/mcp")

    # write_repo_mcp=True with https:// emits provider-accurate env-var-only configs
    mcp_res = cns_cloud.init_cloud_adapters(
        repo,
        providers="claude,cursor,codex",
        write_repo_mcp=True,
        mcp_url="https://cns.example.com/mcp",
    )
    assert mcp_res["ok"] is True
    claude_json = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))
    assert claude_json["mcpServers"]["cns"]["headers"]["Authorization"] == "Bearer ${CNS_MCP_TOKEN}"
    cursor_json = json.loads((repo / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
    assert cursor_json["mcpServers"]["cns"]["headers"]["Authorization"] == "Bearer ${env:CNS_MCP_TOKEN}"
    codex_toml = (repo / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert 'bearer_token_env_var = "CNS_MCP_TOKEN"' in codex_toml

    # Verify passes even with repo MCP configs & cns_trust passes cleanly
    vf2 = cns_cloud.verify_cloud_config(repo)
    assert vf2["ok"] is True, vf2["errors"]
    crit_after: list[str] = []
    cns_trust._scan_ide_and_mcp_traps(repo, crit_after, [])
    assert crit_after == [], crit_after

    # Reversibility (--remove) preserves original CLAUDE.md prose and cleans managed files
    rem = cns_cloud.init_cloud_adapters(repo, providers="all", remove=True)
    assert rem["ok"] is True
    assert not (repo / ".cns-cloud" / "cloud_setup.sh").exists()
    assert not (repo / ".cursor" / "environment.json").exists()
    assert not (repo / ".cursor" / "rules" / "cns.mdc").exists()
    assert not (repo / ".github" / "workflows" / "copilot-setup-steps.yml").exists()
    assert not (repo / ".openhands" / "setup.sh").exists()
    assert not (repo / ".mcp.json").exists()
    assert not (repo / ".cursor" / "mcp.json").exists()
    assert not (repo / ".codex" / "config.toml").exists()
    assert (repo / "CLAUDE.md").read_text(encoding="utf-8") == "# My Repo Rules\n\nKeep tests fast.\n"
    assert cns_clients.inspect_marker_state((repo / "CLAUDE.md").read_text(encoding="utf-8")) == "absent"


# ---------------------------------------------------------------------------
# 5. epic.py CLI subcommand wiring
# ---------------------------------------------------------------------------


def test_epic_cli_cloud_and_mcp_token_flags(tmp_path: Path) -> None:
    epic_py = FRAMEWORK_DIR / "epic.py"
    repo = tmp_path / "cli_repo"
    repo.mkdir()

    r_init = subprocess.run(
        [sys.executable, str(epic_py), "cloud", "init", "--repo", str(repo), "--providers", "cursor,copilot", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_init.returncode == 0, r_init.stderr
    assert json.loads(r_init.stdout)["ok"] is True

    r_st = subprocess.run(
        [sys.executable, str(epic_py), "cloud", "status", "--repo", str(repo), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_st.returncode == 0, r_st.stderr
    assert json.loads(r_st.stdout)["mode_a_ready"] is True

    r_vf = subprocess.run(
        [sys.executable, str(epic_py), "cloud", "verify", "--repo", str(repo), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_vf.returncode == 0, r_vf.stderr
    assert json.loads(r_vf.stdout)["ok"] is True

    for args, expected in (
        (["sim-lab", "--help"], "cloud"),
        (["brief", "--help"], "--cloud"),
        (["brief", "--help"], "--acquire-lease"),
        (["claim", "--help"], "--remote-lease"),
        (["release", "--help"], "--remote-lease"),
        (["check-pr", "--help"], "--verify-remote-lease"),
        (["mcp", "token", "create", "--help"], "--bind-card"),
        (["mcp", "token", "list", "--help"], "--json"),
        (["mcp", "token", "revoke", "--help"], "--label"),
    ):
        proc = subprocess.run([sys.executable, str(epic_py), *args], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        assert expected in proc.stdout, f"Missing {expected!r} in {args}: {proc.stdout}"
