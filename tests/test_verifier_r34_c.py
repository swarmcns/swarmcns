"""Regression tests for Round-34 finding P1-R34-3 (companion_git & sibling probes under $HOME/.git)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_digest  # noqa: E402
import cns_rules_lint  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import epic  # noqa: E402
import streams  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}"
    return proc.stdout.strip()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _init_git_repo(repo: Path, *, initial_file: str = "README.md", body: str = "# init\n") -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _write(repo / initial_file, body)
    _git(repo, "add", initial_file)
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
    return _git(repo, "rev-parse", "--short=7", "HEAD").lower()


def _init_home_with_linked_worktree(tmp_path: Path) -> tuple[Path, Path, str]:
    fake_home = tmp_path / "fake_home"
    home_sha = _init_git_repo(fake_home, initial_file="README.md", body="# dotfiles\n")
    _write(fake_home / ".gitignore", "ignored_secret.txt\n")
    wt_home = tmp_path / "wt_home"
    _git(fake_home, "worktree", "add", "--detach", str(wt_home), "HEAD")
    return fake_home, wt_home, home_sha


def test_r34_3_companion_git_and_sibling_probes_reject_uninitialized_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home, wt_home, home_sha = _init_home_with_linked_worktree(tmp_path)

    plain_mount = fake_home / "projects" / "plain_non_git_mount"
    plain_mount.mkdir(parents=True)

    cns_ws = fake_home / "projects" / "cns_only_ws"
    _write(cns_ws / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    _write(cns_ws / "specs" / "CNS_HOME.md", "# CNS Home\n")
    _write(cns_ws / "ignored_secret.txt", "ws secret\n")
    _write(wt_home / "ignored_secret.txt", "wt secret\n")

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

    # Non-Git directories under uninitialized $HOME/.git must not spawn any git subprocess.
    assert cns_storage_companion_git.resolve_companion_git_common_dir(plain_mount) is None
    with pytest.raises(
        cns_storage.StorageError,
        match=r"companion_git mount path is not a valid Git repository",
    ):
        cns_storage_companion_git.validate_companion_mount_root(plain_mount)

    assert streams._batch_gitignored(cns_ws, ["ignored_secret.txt"]) == set()
    assert cns_rules_lint._git_ignored_paths(cns_ws, ["ignored_secret.txt"]) == set()
    assert cns_digest._is_git_ignored(cns_ws, "ignored_secret.txt") is False
    src_id_ws = cns_config.format_source_id(cns_ws, "export")
    assert "@nogit:" in src_id_ws
    assert f"@{home_sha}:" not in src_id_ws
    assert git_calls == [], f"Unexpected git subprocess calls on non-Git paths: {git_calls}"

    # Linked worktree of uninitialized $HOME/.git has a .git gitfile on disk; all probes must still reject it.
    assert (wt_home / ".git").exists()
    assert cns_storage_companion_git.resolve_companion_git_common_dir(wt_home) is None
    with pytest.raises(
        cns_storage.StorageError,
        match=r"companion_git mount path is not a valid Git repository",
    ):
        cns_storage_companion_git.validate_companion_mount_root(wt_home)
    assert streams._batch_gitignored(wt_home, ["ignored_secret.txt"]) == set()
    assert cns_rules_lint._git_ignored_paths(wt_home, ["ignored_secret.txt"]) == set()
    assert cns_digest._is_git_ignored(wt_home, "ignored_secret.txt") is False
    assert cns_digest._is_git_tracked(wt_home, "README.md") is False
    src_id_wt = cns_config.format_source_id(wt_home, "export")
    assert "@nogit:" in src_id_wt
    assert f"@{home_sha}:" not in src_id_wt


def test_r34_3_valid_repos_and_companion_repo_inside_home_preserve_git_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home, _wt_home, _home_sha = _init_home_with_linked_worktree(tmp_path)
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    # Companion repo initialized inside $HOME must still validate and bind to its own .git.
    companion_repo = fake_home / "projects" / "companion_repo"
    _init_git_repo(companion_repo, initial_file="README.md", body="# companion\n")
    _write(companion_repo / ".gitignore", "ignored_secret.txt\n")
    _git(companion_repo, "add", ".gitignore")
    _git(
        companion_repo,
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "add gitignore",
    )
    companion_sha = _git(companion_repo, "rev-parse", "--short=7", "HEAD").lower()
    _write(companion_repo / "ignored_secret.txt", "companion secret\n")

    resolved_mount, common_dir = cns_storage_companion_git.validate_companion_mount_root(companion_repo)
    assert resolved_mount == companion_repo.resolve()
    assert common_dir == (companion_repo / ".git").resolve()

    assert streams._batch_gitignored(companion_repo, ["ignored_secret.txt", "README.md"]) == {
        "ignored_secret.txt"
    }
    assert cns_rules_lint._git_ignored_paths(companion_repo, ["ignored_secret.txt", "README.md"]) == {
        "ignored_secret.txt"
    }
    assert cns_digest._is_git_ignored(companion_repo, "ignored_secret.txt") is True
    assert cns_digest._is_git_ignored(companion_repo, "README.md") is False
    assert cns_digest._is_git_tracked(companion_repo, "README.md") is True
    src_id_comp = cns_config.format_source_id(companion_repo, "export")
    assert f"@{companion_sha}:" in src_id_comp

    # Linked worktree of a real repo (not uninitialized $HOME) preserves Git detection.
    normal_wt = tmp_path / "companion_wt"
    _git(companion_repo, "worktree", "add", "--detach", str(normal_wt), "HEAD")
    assert cns_rules_lint._git_ignored_paths(normal_wt, ["ignored_secret.txt", "README.md"]) == {
        "ignored_secret.txt"
    }
    assert cns_digest._is_git_ignored(normal_wt, "ignored_secret.txt") is True
    assert cns_digest._is_git_tracked(normal_wt, "README.md") is True
    assert f"@{companion_sha}:" in cns_config.format_source_id(normal_wt, "export")
