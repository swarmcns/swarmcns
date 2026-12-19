"""Regression tests for Round-35 finding P2-R35-1 (remaining git -C probes under $HOME/.git)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_doctor  # noqa: E402
import cns_gc  # noqa: E402
import cns_intake  # noqa: E402
import cns_routing  # noqa: E402
import cns_sentinel  # noqa: E402
import cns_showcase  # noqa: E402
import cns_triggers  # noqa: E402
import epic  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}"
    return proc.stdout.strip()


def _write(path: Path, text: str, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None and os.name != "nt":
        path.chmod(mode)


def _init_git_repo_with_artifacts(
    repo: Path,
    *,
    tag_name: str,
    tracked_finops: bool = True,
) -> tuple[str, str]:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _write(repo / "README.md", f"# {repo.name}\n")
    _write(repo / ".cns-local" / "bridge.yaml", "mode: test\n", mode=0o600)
    to_add = ["README.md", ".cns-local/bridge.yaml"]
    if tracked_finops:
        _write(repo / ".cns-local" / "finops_rollup.json", "{}\n", mode=0o600)
        to_add.append(".cns-local/finops_rollup.json")
    _git(repo, "add", "-f", *to_add)
    _git(
        repo,
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "init",
    )
    _git(repo, "tag", tag_name)
    full_sha = _git(repo, "rev-parse", "HEAD")
    short_sha = _git(repo, "log", "-n", "1", "--format=%h", "--", "README.md")
    return full_sha, short_sha


def _init_home_with_linked_worktree(tmp_path: Path) -> tuple[Path, Path, str, str]:
    fake_home = tmp_path / "fake_home"
    home_sha, home_short = _init_git_repo_with_artifacts(fake_home, tag_name="v9.9.9-home")
    wt_home = tmp_path / "wt_home"
    _git(fake_home, "worktree", "add", "--detach", str(wt_home), "HEAD")
    if os.name != "nt":
        (wt_home / ".cns-local" / "bridge.yaml").chmod(0o600)
    return fake_home, wt_home, home_sha, home_short


def test_r35_1_all_seven_probes_reject_non_git_workspace_and_home_worktree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home, wt_home, home_sha, home_short = _init_home_with_linked_worktree(tmp_path)

    cns_ws = fake_home / "projects" / "cns_only_ws"
    _write(cns_ws / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    _write(cns_ws / "specs" / "CNS_HOME.md", "# CNS Home\n")
    _write(cns_ws / "README.md", "# ws\n")
    _write(cns_ws / ".cns-local" / "bridge.yaml", "mode: test\n", mode=0o600)

    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    git_calls: list[list[str]] = []
    orig_run = subprocess.run

    def _spy_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]) == "git":
            git_calls.append([str(x) for x in cmd])
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _spy_run)

    # 1. Non-Git workspace nested inside uninitialized $HOME/.git: zero git subprocesses and no leaked metadata.
    assert cns_doctor._has_local_git_root(cns_ws) is False
    finops_findings, _, _ = cns_doctor._scan_finops_hygiene_doc15(cns_ws)
    assert not any(f.get("category") == "finops_local_tracked" for f in finops_findings)
    assert cns_sentinel._detect_git_head(cns_ws) == ""
    assert cns_triggers._list_git_tags(cns_ws) == set()
    assert cns_gc._list_git_tags(cns_ws) == set()
    assert cns_routing._is_git_tracked(cns_ws, cns_ws / "README.md") is False
    safe_ws_bridge = cns_intake._assert_safe_bridge_config_path(
        cns_ws / ".cns-local" / "bridge.yaml",
        repo_root=cns_ws,
    )
    assert safe_ws_bridge == (cns_ws / ".cns-local" / "bridge.yaml").resolve()
    assert cns_showcase._git_short_sha(cns_ws / "README.md", cns_ws) == ""
    assert git_calls == [], f"Unexpected git subprocess calls on non-Git workspace: {git_calls}"

    # 2. Linked worktree of uninitialized $HOME/.git (has .git gitfile on disk): all 7 probes must reject it.
    assert (wt_home / ".git").exists()
    assert cns_doctor._has_local_git_root(wt_home) is False
    wt_finops_findings, _, _ = cns_doctor._scan_finops_hygiene_doc15(wt_home)
    assert not any(f.get("category") == "finops_local_tracked" for f in wt_finops_findings)
    assert cns_sentinel._detect_git_head(wt_home) != home_sha
    assert cns_sentinel._detect_git_head(wt_home) == ""
    assert cns_triggers._list_git_tags(wt_home) == set()
    assert cns_gc._list_git_tags(wt_home) == set()
    assert cns_routing._is_git_tracked(wt_home, wt_home / "README.md") is False
    safe_wt_bridge = cns_intake._assert_safe_bridge_config_path(
        wt_home / ".cns-local" / "bridge.yaml",
        repo_root=wt_home,
    )
    assert safe_wt_bridge == (wt_home / ".cns-local" / "bridge.yaml").resolve()
    wt_short = cns_showcase._git_short_sha(wt_home / "README.md", wt_home)
    assert wt_short == ""
    assert wt_short != home_short


def test_r35_1_all_seven_probes_preserve_git_detection_on_valid_repo_and_worktree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home, _wt_home, _home_sha, _home_short = _init_home_with_linked_worktree(tmp_path)
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    repo = fake_home / "projects" / "real_repo"
    repo_sha, repo_short = _init_git_repo_with_artifacts(repo, tag_name="v1.2.3-real")
    normal_wt = tmp_path / "real_repo_wt"
    _git(repo, "worktree", "add", "--detach", str(normal_wt), "HEAD")
    if os.name != "nt":
        (normal_wt / ".cns-local" / "bridge.yaml").chmod(0o600)

    for target in (repo, normal_wt):
        assert cns_doctor._has_local_git_root(target) is True
        finops_findings, _, _ = cns_doctor._scan_finops_hygiene_doc15(target)
        assert any(f.get("category") == "finops_local_tracked" for f in finops_findings)
        assert cns_sentinel._detect_git_head(target) == repo_sha
        assert "v1.2.3-real" in cns_triggers._list_git_tags(target)
        assert "v1.2.3-real" in cns_gc._list_git_tags(target)
        assert cns_routing._is_git_tracked(target, target / "README.md") is True
        assert cns_routing._is_git_tracked(target, target / "untracked_file.md") is False
        with pytest.raises(cns_intake.IntakeConfigError, match="Git-tracked inbox bridge config"):
            cns_intake._assert_safe_bridge_config_path(
                target / ".cns-local" / "bridge.yaml",
                repo_root=target,
            )
        assert cns_showcase._git_short_sha(target / "README.md", target) == repo_short
