"""Regression tests for Round-37 finding P2-R37-1 (cns_replay and cns_config git -C probes)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_replay  # noqa: E402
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


def _create_epic(
    ep_dir: Path,
    ep_id: str,
    title: str,
    *,
    cards: list[tuple[str, str]] | None = None,
) -> Path:
    fm = {"id": ep_id, "title": title, "status": "active"}
    _write(ep_dir / "_cns" / "EPIC.md", f"---\n{yaml.safe_dump(fm, sort_keys=False)}---\n\n# {title}\n")
    (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "evidence").mkdir(parents=True, exist_ok=True)
    for cid, ctitle in cards or []:
        cfm = {
            "id": cid,
            "epic": ep_id,
            "title": ctitle,
            "status": "ready",
            "stage": "BUILD",
            "priority": "P1",
            "type": "task",
            "owner": "dev-a",
            "summary": ctitle,
            "acceptance_criteria": [f"{cid} verified."],
            "depends_on": [],
            "updated": "2026-12-19 12:00 PM ET",
        }
        _write(ep_dir / "_cns" / "work" / f"{cid}.md", f"---\n{yaml.safe_dump(cfm, sort_keys=False)}---\n\n## History\n")
    return ep_dir


def _init_git_repo(
    repo: Path,
    *,
    local_email: str,
    commit_subject: str,
) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "--local", "user.name", "Test Author")
    _git(repo, "config", "--local", "user.email", local_email)
    _write(repo / "README.md", f"# {repo.name}\n")
    _create_epic(
        repo / "specs" / "EPIC_001_TST",
        "EPIC_001_TST",
        "Test Epic",
        cards=[("S1-01", "Verify target")],
    )
    _git(repo, "add", "-f", "README.md", "specs/EPIC_001_TST")
    _git(repo, "commit", "-m", commit_subject)
    return _git(repo, "rev-parse", "HEAD")


def _multi_user_cfg(email: str, handle: str = "homeuser") -> dict:
    return {
        "team": {
            "mode": "multi_user",
            "leader": handle,
            "members": [
                {
                    "uid": f"u-{handle}",
                    "handle": handle,
                    "display_name": handle.title(),
                    "git_emails": [email],
                    "role": "leader",
                }
            ],
        }
    }


def _clear_caches() -> None:
    cns_board.clear_caches()
    epic.clear_path_caches()
    with cns_config._GIT_EMAIL_CACHE_LOCK:
        cns_config._GIT_EMAIL_CACHE.clear()


def test_r37_1_replay_and_config_email_reject_non_git_workspace_and_home_worktree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "fake_home"
    home_secret_email = "home-secret@example.com"
    home_secret_subject = "feat: HOME_REPO_SECRET_COMMIT_SENTINEL"
    _init_git_repo(
        fake_home,
        local_email=home_secret_email,
        commit_subject=home_secret_subject,
    )
    wt_home = tmp_path / "wt_home"
    _git(fake_home, "worktree", "add", "--detach", str(wt_home), "HEAD")

    cns_ws = fake_home / "projects" / "cns_only_ws"
    _write(cns_ws / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    _write(cns_ws / "specs" / "CNS_HOME.md", "# CNS Home\n")
    _write(cns_ws / "README.md", "# ws\n")
    _create_epic(
        cns_ws / "specs" / "EPIC_001_WS",
        "EPIC_001_WS",
        "WS Epic",
        cards=[("S1-01", "WS Card")],
    )

    empty_gc = tmp_path / "empty.gitconfig"
    empty_gc.write_text("", encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_gc))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("CNS_GLOBAL_HOME", raising=False)
    monkeypatch.delenv("EOS_GLOBAL_HOME", raising=False)
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.delenv("EOS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.setattr(cns_config.getpass, "getuser", lambda: "unmatched-user")
    _clear_caches()

    git_calls: list[list[str]] = []
    orig_run = subprocess.run

    def _spy_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]) == "git":
            git_calls.append([str(x) for x in cmd])
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _spy_run)

    home_team_cfg = _multi_user_cfg(home_secret_email)

    # 1. Non-Git workspace nested inside uninitialized $HOME/.git: zero git subprocesses and no leaks.
    assert cns_replay._read_git_commits(cns_ws) == []
    ws_bundle = cns_replay.compile_replay_bundle(cns_ws)
    assert home_secret_subject not in json.dumps(ws_bundle, sort_keys=True)
    assert cns_config._read_git_email(cns_ws) == ""
    ws_ident = cns_config.resolve_local_identity(cns_ws, home_team_cfg)
    assert ws_ident["source"] == "unmatched"
    assert ws_ident["role"] == "unknown"
    assert git_calls == [], f"Unexpected git subprocess calls on non-Git workspace: {git_calls}"

    # 2. Linked worktree of uninitialized $HOME/.git (has .git gitfile on disk): reject without git log / git config.
    assert (wt_home / ".git").exists()
    git_calls.clear()
    assert cns_replay._read_git_commits(wt_home) == []
    wt_bundle = cns_replay.compile_replay_bundle(wt_home)
    assert home_secret_subject not in json.dumps(wt_bundle, sort_keys=True)
    assert cns_config._read_git_email(wt_home) == ""
    wt_ident = cns_config.resolve_local_identity(wt_home, home_team_cfg)
    assert wt_ident["source"] == "unmatched"
    assert wt_ident["role"] == "unknown"
    for call in git_calls:
        assert "log" not in call, f"Unexpected git log call on $HOME/.git worktree: {call}"
        assert "config" not in call, f"Unexpected git config call on $HOME/.git worktree: {call}"


def test_r37_1_replay_and_config_email_preserve_valid_repo_and_linked_worktree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "fake_home"
    _init_git_repo(
        fake_home,
        local_email="home-secret@example.com",
        commit_subject="feat: HOME_REPO_SECRET_COMMIT_SENTINEL",
    )

    repo = fake_home / "projects" / "real_repo"
    real_email = "real-dev@example.com"
    real_subject = "feat: REAL_REPO_COMMIT_OK"
    real_sha = _init_git_repo(
        repo,
        local_email=real_email,
        commit_subject=real_subject,
    )
    normal_wt = tmp_path / "real_repo_wt"
    _git(repo, "worktree", "add", "--detach", str(normal_wt), "HEAD")

    empty_gc = tmp_path / "empty.gitconfig"
    empty_gc.write_text("", encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_gc))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("CNS_GLOBAL_HOME", raising=False)
    monkeypatch.delenv("EOS_GLOBAL_HOME", raising=False)
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.delenv("EOS_GLOBAL_SETTINGS_PATH", raising=False)
    _clear_caches()

    team_cfg = _multi_user_cfg(real_email, handle="realdev")

    for target in (repo, normal_wt):
        commits = cns_replay._read_git_commits(target)
        assert any(c["sha"] == real_sha and c["subject"] == real_subject for c in commits)
        assert all("HOME_REPO_SECRET_COMMIT_SENTINEL" not in c["subject"] for c in commits)
        assert cns_config._read_git_email(target) == real_email
        ident = cns_config.resolve_local_identity(target, team_cfg)
        assert ident["handle"] == "realdev"
        assert ident["source"] == "git_config"

    # Confirm cache invalidation still works on genuine linked worktree.
    time.sleep(0.02)
    _git(normal_wt, "config", "--local", "user.email", "updated@example.com")
    assert cns_config._read_git_email(normal_wt) == "updated@example.com"
