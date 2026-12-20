"""Unit tests for SwarmCNS v2.6.1 Doctor DOC-22, DOC-23, and dev dependency floor."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_doctor  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "commit.gpgsign", "false")
    (path / ".gitignore").write_text(
        "\n".join(cns_doctor.REQUIRED_GITIGNORE_ENTRIES) + "\n",
        encoding="utf-8",
    )
    (path / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(path, "add", ".gitignore", "README.md")
    _git(path, "commit", "-m", "initial commit")
    return path


@pytest.fixture(autouse=True)
def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    return fake_home


# ---------------------------------------------------------------------------
# DOC-22: Unmerged Local Branch Hygiene Audit
# ---------------------------------------------------------------------------


def test_doc22_clean_repo_no_findings(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "clean_repo")
    findings, summary = cns_doctor._scan_unmerged_branches_doc22(repo)
    assert findings == []
    assert summary == {"checked": True, "unmerged_branches": []}

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    assert "DOC-22" in rep["checks_executed"]
    assert [f for f in rep["findings"] if f["code"] == "DOC-22"] == []
    assert rep["unmerged_branches_summary"]["checked"] is True


def test_doc22_unmerged_local_branches_emit_info_only(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "unmerged_repo")
    _git(repo, "checkout", "-b", "feat/pending-work")
    (repo / "feature.txt").write_text("wip\n", encoding="utf-8")
    _git(repo, "add", "feature.txt")
    _git(repo, "commit", "-m", "unmerged feature commit")
    _git(repo, "checkout", "main")

    # Add a merged branch too — must NOT appear in DOC-22
    _git(repo, "branch", "backup/already-merged")

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    doc22 = [f for f in rep["findings"] if f["code"] == "DOC-22"]
    assert len(doc22) == 1
    finding = doc22[0]
    assert finding["severity"] == "info"
    assert finding["auto_fixable"] is False
    assert "feat/pending-work" in finding["summary"]
    assert "backup/already-merged" not in finding["summary"]
    assert "git log --stat --oneline HEAD..feat/pending-work" in finding["recommendation"]
    assert finding["details"]["unmerged_branches"] == ["feat/pending-work"]

    # Info-only severity must never break doctor --strict / actionable counts
    assert rep["counts"]["errors"] == 0
    assert rep["counts"]["warnings"] == 0
    assert rep["counts"]["actionable"] == 0
    assert rep["clean"] is True


def test_doc22_multiple_unmerged_branches(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "multi_unmerged")
    for branch in ("exp/alpha", "exp/beta"):
        _git(repo, "checkout", "-b", branch)
        (repo / f"{branch.replace('/', '_')}.txt").write_text(branch + "\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", f"commit on {branch}")
        _git(repo, "checkout", "main")

    findings, summary = cns_doctor._scan_unmerged_branches_doc22(repo)
    assert len(findings) == 1
    assert findings[0]["severity"] == "info"
    assert summary["unmerged_branches"] == ["exp/alpha", "exp/beta"]
    assert "git log --stat --oneline HEAD..<branch>" in findings[0]["recommendation"]


def test_doc22_non_git_dir_is_safe_noop(tmp_path: Path) -> None:
    non_git = tmp_path / "plain_dir"
    non_git.mkdir()
    findings, summary = cns_doctor._scan_unmerged_branches_doc22(non_git)
    assert findings == []
    assert summary == {"checked": False, "unmerged_branches": []}


def test_doc22_unborn_and_detached_head_are_safe_noops(tmp_path: Path) -> None:
    unborn = tmp_path / "unborn_repo"
    unborn.mkdir()
    _git(unborn, "init", "-b", "main")
    findings_u, summary_u = cns_doctor._scan_unmerged_branches_doc22(unborn)
    assert findings_u == []
    assert summary_u["checked"] is False
    assert summary_u["reason"] == "unborn_head"

    detached = _init_git_repo(tmp_path / "detached_repo")
    _git(detached, "checkout", "-b", "side")
    (detached / "side.txt").write_text("side\n", encoding="utf-8")
    _git(detached, "add", "side.txt")
    _git(detached, "commit", "-m", "side commit")
    _git(detached, "checkout", "--detach", "main")
    findings_d, summary_d = cns_doctor._scan_unmerged_branches_doc22(detached)
    assert findings_d == []
    assert summary_d["checked"] is False
    assert summary_d["reason"] == "detached_head"


# ---------------------------------------------------------------------------
# DOC-23: Unexpanded '~/' Path Check in IDE MCP Configs
# ---------------------------------------------------------------------------


def test_doc23_expanded_abs_paths_pass_clean(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "clean_mcp")
    (repo / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "cns": {
                        "command": "/Users/example/.cns/bin/cns",
                        "args": ["mcp", "serve", "--repo", "/Users/example/work"],
                    },
                    "other-tool": {
                        "command": "~/bin/ignored-non-cns",
                    },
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
                    "swarmcns": {
                        "type": "stdio",
                        "command": "/usr/local/bin/cns",
                        "args": ["mcp", "serve"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    assert "DOC-23" in rep["checks_executed"]
    assert [f for f in rep["findings"] if f["code"] == "DOC-23"] == []
    assert rep["mcp_tilde_summary"]["files_scanned"] == 2
    assert rep["mcp_tilde_summary"]["flagged_files"] == 0


def test_doc23_warns_on_unexpanded_tilde_in_command_and_args(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "tilde_mcp")
    (repo / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "cns": {
                        "command": "~/.cns/bin/cns",
                        "args": ["mcp", "serve"],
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
                    "swarmcns": {
                        "command": "python3",
                        "args": ["~/.cns/bin/cns", "mcp", "serve"],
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
                    "eos": {
                        "command": "~/.eos/bin/eos",
                        "args": ["mcp", "serve"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    doc23 = [f for f in rep["findings"] if f["code"] == "DOC-23"]
    assert len(doc23) == 3

    by_path = {f["path"]: f for f in doc23}
    assert set(by_path.keys()) == {".mcp.json", ".cursor/mcp.json", ".vscode/mcp.json"}

    for finding in doc23:
        assert finding["severity"] == "warning"
        assert finding["auto_fixable"] is False
        assert "scripts/install_plugin.py" in finding["recommendation"]
        assert "cns mcp config" in finding["recommendation"]

    assert by_path[".mcp.json"]["details"]["hits"] == [
        {"entry": "cns", "field": "command", "value": "~/.cns/bin/cns"}
    ]
    assert by_path[".cursor/mcp.json"]["details"]["hits"] == [
        {"entry": "swarmcns", "field": "args", "value": "~/.cns/bin/cns"}
    ]
    assert by_path[".vscode/mcp.json"]["details"]["hits"] == [
        {"entry": "eos", "field": "command", "value": "~/.eos/bin/eos"}
    ]


def test_doc23_respects_no_global_isolation(tmp_path: Path, _isolate_home: Path) -> None:
    repo = _init_git_repo(tmp_path / "global_isolation")
    fake_home = _isolate_home

    ag_cfg = fake_home / ".gemini" / "config" / "plugins" / "cns" / "mcp_config.json"
    ag_cfg.parent.mkdir(parents=True, exist_ok=True)
    ag_cfg.write_text(
        json.dumps({"mcpServers": {"cns": {"command": "~/.cns/bin/cns", "args": ["mcp", "serve"]}}}),
        encoding="utf-8",
    )
    cursor_cfg = fake_home / ".cursor" / "mcp.json"
    cursor_cfg.parent.mkdir(parents=True, exist_ok=True)
    cursor_cfg.write_text(
        json.dumps({"mcpServers": {"swarmcns": {"command": "~/.cns/bin/cns"}}}),
        encoding="utf-8",
    )
    claude_cfg = fake_home / ".claude.json"
    claude_cfg.write_text(
        json.dumps(
            {
                "projects": {
                    str(repo): {
                        "mcpServers": {
                            "cns": {"command": "node", "args": ["~/.cns/mcp.js"]}
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # With include_global=False (--no-global), HOME configs must NOT be read or reported.
    rep_no_global = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    assert [f for f in rep_no_global["findings"] if f["code"] == "DOC-23"] == []
    assert rep_no_global["mcp_tilde_summary"]["files_scanned"] == 0

    # With include_global=True, all three HOME configs are flagged.
    rep_global = cns_doctor.run_doctor(
        repo,
        include_global=True,
        check_epics=False,
        home_dir=fake_home,
    )
    doc23 = [f for f in rep_global["findings"] if f["code"] == "DOC-23"]
    flagged_paths = {f["details"]["full_path"] for f in doc23}
    assert str(ag_cfg.resolve()) in flagged_paths
    assert str(cursor_cfg.resolve()) in flagged_paths
    assert str(claude_cfg.resolve()) in flagged_paths


def test_doc23_malformed_json_and_symlinks_fail_closed_safely(
    tmp_path: Path,
    _isolate_home: Path,
) -> None:
    repo = _init_git_repo(tmp_path / "malformed_mcp")
    (repo / ".mcp.json").write_text("{not valid json", encoding="utf-8")
    (repo / ".cursor").mkdir()
    (repo / ".cursor" / "mcp.json").write_text('["not", "an", "object"]', encoding="utf-8")

    # Symlinked repo MCP config must be skipped safely
    outside = tmp_path / "outside_mcp.json"
    outside.write_text(
        json.dumps({"mcpServers": {"cns": {"command": "~/.cns/bin/cns"}}}),
        encoding="utf-8",
    )
    (repo / ".vscode").mkdir()
    (repo / ".vscode" / "mcp.json").symlink_to(outside)

    findings, summary = cns_doctor._scan_unexpanded_tilde_mcp_configs_doc23(
        repo,
        include_global=True,
        home_dir=_isolate_home,
    )
    assert findings == []
    assert summary["files_scanned"] == 2
    assert summary["malformed_files"] == 2
    assert summary["flagged_files"] == 0


def test_doc23_symlinked_parent_dir_blocked_without_leak(
    tmp_path: Path,
    _isolate_home: Path,
) -> None:
    repo = _init_git_repo(tmp_path / "symlink_parent_repo")
    ext_dir = tmp_path / "external_secret_dir"
    ext_dir.mkdir()
    (ext_dir / "mcp.json").write_text(
        json.dumps({"mcpServers": {"cns": {"command": "~/.cns/bin/cns", "args": ["mcp", "serve"]}}}),
        encoding="utf-8",
    )
    # Symlink repo/.cursor -> external directory containing mcp.json
    (repo / ".cursor").symlink_to(ext_dir)

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    assert [f for f in rep["findings"] if f["code"] == "DOC-23"] == []
    assert rep["mcp_tilde_summary"]["files_scanned"] == 0
    assert rep["mcp_tilde_summary"]["flagged_files"] == 0
    serialized = json.dumps(rep)
    assert "external_secret_dir" not in serialized
    assert "~/.cns/bin/cns" not in serialized

    # Also verify global symlinked parent directory is skipped without leaking
    ext_global = tmp_path / "external_global_config"
    (ext_global / "amp").mkdir(parents=True)
    (ext_global / "amp" / "settings.json").write_text(
        json.dumps({"amp.mcpServers": {"cns": {"command": "~/.cns/bin/cns"}}}),
        encoding="utf-8",
    )
    (_isolate_home / ".config").symlink_to(ext_global)

    rep_global = cns_doctor.run_doctor(
        repo,
        include_global=True,
        check_epics=False,
        home_dir=_isolate_home,
    )
    assert [f for f in rep_global["findings"] if f["code"] == "DOC-23"] == []
    assert rep_global["mcp_tilde_summary"]["files_scanned"] == 0
    serialized_global = json.dumps(rep_global)
    assert "external_global_config" not in serialized_global
    assert "external_secret_dir" not in serialized_global


def test_doc23_zed_command_args_and_registered_mcp_clients(
    tmp_path: Path,
    _isolate_home: Path,
) -> None:
    repo = _init_git_repo(tmp_path / "all_clients_mcp")
    fake_home = _isolate_home

    # Zed repo-local: clean command.path, dirty command.args
    (repo / ".zed").mkdir()
    (repo / ".zed" / "settings.json").write_text(
        json.dumps(
            {
                "context_servers": {
                    "cns": {
                        "command": {
                            "path": "python3",
                            "args": ["~/.cns/bin/cns", "mcp", "serve"],
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # Sourcegraph Amp repo-local: flat "amp.mcpServers" key
    (repo / ".amp").mkdir()
    (repo / ".amp" / "settings.json").write_text(
        json.dumps(
            {
                "amp.mcpServers": {
                    "cns": {
                        "command": "~/.cns/bin/cns",
                        "args": ["mcp", "serve"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # Sourcegraph Amp global: nested {"amp": {"mcpServers": ...}} key
    amp_global = fake_home / ".config" / "amp" / "settings.json"
    amp_global.parent.mkdir(parents=True, exist_ok=True)
    amp_global.write_text(
        json.dumps(
            {
                "amp": {
                    "mcpServers": {
                        "swarmcns": {
                            "command": "~/.cns/bin/cns",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # Gemini CLI repo-local & global
    (repo / ".gemini").mkdir()
    (repo / ".gemini" / "settings.json").write_text(
        json.dumps({"mcpServers": {"cns": {"command": "~/.cns/bin/cns"}}}),
        encoding="utf-8",
    )
    gemini_global = fake_home / ".gemini" / "settings.json"
    gemini_global.parent.mkdir(parents=True, exist_ok=True)
    gemini_global.write_text(
        json.dumps({"mcpServers": {"cns": {"command": "python3", "args": ["~/.cns/bin/cns"]}}}),
        encoding="utf-8",
    )

    # OpenCode repo-local
    (repo / "opencode.json").write_text(
        json.dumps({"mcp": {"cns": {"type": "local", "command": ["~/.cns/bin/cns", "mcp", "serve"]}}}),
        encoding="utf-8",
    )

    # Cline repo-local (both filenames) & global
    (repo / ".cline").mkdir()
    (repo / ".cline" / "cline_mcp_settings.json").write_text(
        json.dumps({"mcpServers": {"cns": {"command": "~/.cns/bin/cns"}}}),
        encoding="utf-8",
    )
    (repo / ".cline" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"swarmcns": {"command": "~/.cns/bin/cns"}}}),
        encoding="utf-8",
    )
    cline_global = fake_home / ".cline" / "mcp.json"
    cline_global.parent.mkdir(parents=True, exist_ok=True)
    cline_global.write_text(
        json.dumps({"mcpServers": {"cns": {"command": "~/.cns/bin/cns"}}}),
        encoding="utf-8",
    )

    # Roo Code repo-local (both filenames)
    (repo / ".roo").mkdir()
    (repo / ".roo" / "mcp_settings.json").write_text(
        json.dumps({"mcpServers": {"cns": {"command": "~/.cns/bin/cns"}}}),
        encoding="utf-8",
    )
    (repo / ".roo" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"eos": {"command": "~/.eos/bin/eos"}}}),
        encoding="utf-8",
    )

    # Repo-only scan (--no-global)
    rep_local = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    by_path_local = {f["path"]: f for f in rep_local["findings"] if f["code"] == "DOC-23"}
    expected_repo_paths = {
        ".zed/settings.json",
        ".amp/settings.json",
        ".gemini/settings.json",
        "opencode.json",
        ".cline/cline_mcp_settings.json",
        ".cline/mcp.json",
        ".roo/mcp_settings.json",
        ".roo/mcp.json",
    }
    assert set(by_path_local.keys()) == expected_repo_paths
    assert by_path_local[".zed/settings.json"]["details"]["hits"] == [
        {"entry": "cns", "field": "command.args", "value": "~/.cns/bin/cns"}
    ]
    assert by_path_local[".amp/settings.json"]["details"]["hits"] == [
        {"entry": "cns", "field": "command", "value": "~/.cns/bin/cns"}
    ]

    # With globals included
    rep_global = cns_doctor.run_doctor(
        repo,
        include_global=True,
        check_epics=False,
        home_dir=fake_home,
    )
    flagged_full = {f["details"]["full_path"] for f in rep_global["findings"] if f["code"] == "DOC-23"}
    assert str(amp_global.resolve()) in flagged_full
    assert str(gemini_global.resolve()) in flagged_full
    assert str(cline_global.resolve()) in flagged_full


# ---------------------------------------------------------------------------
# Dev requirements floor check
# ---------------------------------------------------------------------------


def test_requirements_dev_bumps_pytest_xdist_floor() -> None:
    req_text = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "pytest-xdist>=3.9.0,<4" in req_text


def test_doc23_works_on_sqlite_local_default_backend_without_polluting_skipped_global(tmp_path: Path) -> None:
    """DOC-23 still scans repo IDE MCP configs when storage.default_backend is sqlite_local."""
    repo = _init_git_repo(tmp_path / "sqlite_backend_repo")
    cfg_dir = repo / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "cns_repo_config.yaml").write_text(
        "repo_id: sqlite-doc23\nstorage:\n  default_backend: sqlite_local\n",
        encoding="utf-8",
    )
    cursor_cfg = repo / ".cursor" / "mcp.json"
    cursor_cfg.parent.mkdir(parents=True, exist_ok=True)
    cursor_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "swarmcns": {
                        "command": "~/.cns/bin/cns",
                        "args": ["mcp", "serve"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    doc23 = [f for f in rep["findings"] if f["code"] == "DOC-23"]
    assert len(doc23) == 1, rep["findings"]
    assert ".cursor/mcp.json" in doc23[0]["path"]
    assert rep["mcp_tilde_summary"]["files_scanned"] >= 1
    assert rep["mcp_tilde_summary"]["flagged_files"] == 1
    assert rep["skipped_global_paths"] == []

