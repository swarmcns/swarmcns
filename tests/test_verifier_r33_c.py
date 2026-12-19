"""Regression tests for Round-33 finding P1-R33-3 (uninitialized $HOME/.git isolation)."""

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
import cns_init  # noqa: E402
import cns_mandates  # noqa: E402
import cns_preflight  # noqa: E402
import cns_proof  # noqa: E402
import cns_rewind  # noqa: E402
import cns_security  # noqa: E402
import cns_worktree  # noqa: E402
import epic  # noqa: E402
import streams  # noqa: E402


def _git(cwd: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _init_git_repo(repo: Path, *, initial_file: str = "README.md", body: str = "# init\n") -> None:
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


def _init_home_with_linked_worktree(tmp_path: Path) -> tuple[Path, Path]:
    fake_home = tmp_path / "fake_home"
    _init_git_repo(fake_home, initial_file="README.md", body="# dotfiles\n")
    wt_home = tmp_path / "wt_home"
    _git(fake_home, "worktree", "add", "--detach", str(wt_home), "HEAD")
    return fake_home, wt_home


def test_r33_3_resolve_primary_repo_root_and_preflight_fast_isolate_wt_home_and_subdirs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home, wt_home = _init_home_with_linked_worktree(tmp_path)
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    # Seed worktree config in wt_home ONLY (do NOT create fake_home/cns/cns_repo_config.yaml
    # or fake_home/specs/CNS_HOME.md yet — those are explicit CNS home markers!).
    _write(wt_home / "cns" / "cns_repo_config.yaml", "worktree:\n  branch_prefix: wt-pfx\n")
    # Seed a decoy epic in fake_home to verify preflight does not climb and scan $HOME.
    home_ep_dir = fake_home / "specs" / "EPIC_999_HOM"
    _write(home_ep_dir / "_cns" / "work" / "S1-HOME.md", "---\nid: S1-HOME\nstatus: open\n---\n# Home\n")

    wt_sub = wt_home / "sub" / "nested"
    wt_sub.mkdir(parents=True)

    # Part 1: cns_worktree.resolve_primary_repo_root matches sibling resolvers on subdirs.
    assert cns_worktree.resolve_primary_repo_root(wt_home) == wt_home.resolve()
    assert cns_worktree.resolve_primary_repo_root(wt_sub) == wt_home.resolve()
    assert cns_board.resolve_primary_repo_root(wt_sub) == wt_home.resolve()
    assert cns_rewind._resolve_primary_root(wt_sub) == wt_home.resolve()
    assert cns_mandates._resolve_primary_root(wt_sub) == wt_home.resolve()
    assert cns_worktree.get_worktree_settings(wt_sub).get("branch_prefix") == "wt-pfx"

    # Part 2: cns_preflight._resolve_primary_root_fast stays anchored at wt_home.
    assert cns_preflight._resolve_primary_root_fast(wt_home) == wt_home.resolve()
    assert cns_preflight._resolve_primary_root_fast(wt_sub) == wt_home.resolve()

    # Initialize an epic in wt_home and verify run_preflight_check scans wt_home, not fake_home.
    ep_dir = wt_home / "specs" / "EPIC_001_WTH"
    epic.init_epic(ep_dir, epic_id="EPIC_001_WTH", title="WT Preflight")
    pf_res = cns_preflight.run_preflight_check(wt_home)
    assert Path(str(pf_res.get("repo_root", wt_home))).resolve() == wt_home.resolve()
    assert "EPIC_999_HOM" not in str(pf_res)

    # With explicit CNS home markers in fake_home, both resolvers follow the link to fake_home.
    _write(fake_home / "cns" / "cns_repo_config.yaml", "worktree:\n  branch_prefix: home-pfx\n")
    _write(fake_home / "specs" / "CNS_HOME.md", "# Explicit Home CNS\n")
    cns_board.clear_caches()
    epic.clear_path_caches()
    assert cns_worktree.resolve_primary_repo_root(wt_home) == fake_home.resolve()
    assert cns_worktree.resolve_primary_repo_root(wt_sub) == fake_home.resolve()
    assert cns_preflight._resolve_primary_root_fast(wt_home) == fake_home.resolve()
    assert cns_preflight._resolve_primary_root_fast(wt_sub) == fake_home.resolve()
    assert cns_worktree.get_worktree_settings(wt_sub).get("branch_prefix") == "home-pfx"


def test_r33_3_git_detection_probes_reject_uninitialized_home_without_git_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home, wt_home = _init_home_with_linked_worktree(tmp_path)
    _write(fake_home / ".gitignore", "ignored_secret.txt\n")
    _write(fake_home / "holdout.txt", "modified in home\n")
    _write(wt_home / "holdout.txt", "modified in wt\n")

    cns_ws = fake_home / "projects" / "cns_only_ws"
    _write(cns_ws / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    _write(cns_ws / "specs" / "CNS_HOME.md", "# CNS Home\n")
    cns_sub = cns_ws / "sub" / "nested"
    cns_sub.mkdir(parents=True)

    # Create an epic + card + verify-*.log receipt so check_receipt_head_drift reaches the git gate.
    ep_dir = cns_ws / "specs" / "EPIC_001_NGW"
    epic.init_epic(ep_dir, epic_id="EPIC_001_NGW", title="Non-Git Workspace")
    ep = epic.Epic(ep_dir)
    epic.new_card(
        ep,
        "S1-01",
        title="Verify Receipt Card",
        stage="S1",
        scope="Test scope.",
        acceptance="Tests pass.",
    )
    verify_log = ep.meta_dir / "evidence" / "verify-s1-01.log"
    _write(verify_log, "Git HEAD: 0123456789abcdef0123456789abcdef01234567\nPASS\n")
    card_path = ep.work / "S1-01.md"
    card_txt = card_path.read_text(encoding="utf-8")
    card_txt = card_txt.replace("evidence: []", f"evidence: [{verify_log.relative_to(ep_dir).as_posix()}]")
    card_path.write_text(card_txt, encoding="utf-8")
    card = epic.parse_card(card_path)

    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    # Non-Git workspace fast preflight resolution stops at cns_ws.
    assert cns_preflight._resolve_primary_root_fast(cns_ws) == cns_ws.resolve()
    assert cns_preflight._resolve_primary_root_fast(cns_sub) == cns_ws.resolve()

    # Count git subprocess invocations: must be ZERO for non-Git cns_ws.
    git_calls: list[list[str]] = []
    orig_run = subprocess.run

    def _spy_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]) == "git":
            git_calls.append([str(x) for x in cmd])
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _spy_run)

    # All Git detection probes treat cns_ws as non-Git without spawning git.
    assert cns_init._inspect_git_repo(cns_ws) == {
        "is_git": False,
        "is_worktree": False,
        "toplevel": None,
        "branch": None,
    }
    assert cns_proof._is_git_repo(cns_ws) is False
    assert cns_security.find_modified_holdout_paths(cns_ws, ("holdout.txt",)) == []
    drift_res = epic.check_receipt_head_drift(ep, card, repo_root=cns_ws)
    assert drift_res["checked"] is False
    assert drift_res["drifted"] is False
    assert streams._is_gitignored(cns_ws, "ignored_secret.txt") is False
    assert streams._is_git_untracked_or_ignored(cns_ws, ["ignored_secret.txt"]) is False
    assert git_calls == [], f"Unexpected git subprocess calls on non-Git cns_ws: {git_calls}"

    # Linked worktree of uninitialized $HOME/.git is also ignored by cns_security holdout check
    # even though (wt_home / ".git").exists() is True.
    assert cns_security.find_modified_holdout_paths(wt_home, ("holdout.txt",)) == []


def test_r33_3_normal_repo_and_linked_worktree_preserve_git_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "empty_home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    repo = tmp_path / "normal_repo"
    _init_git_repo(repo, initial_file="holdout.txt", body="baseline\n")
    _write(repo / "holdout.txt", "changed\n")
    _write(repo / ".gitignore", "ignored_secret.txt\n")

    wt = tmp_path / "normal_wt"
    _git(repo, "worktree", "add", "--detach", str(wt), "HEAD")
    wt_sub = wt / "src" / "pkg"
    wt_sub.mkdir(parents=True)

    assert cns_worktree.resolve_primary_repo_root(wt) == repo.resolve()
    assert cns_worktree.resolve_primary_repo_root(wt_sub) == repo.resolve()
    assert cns_preflight._resolve_primary_root_fast(wt) == repo.resolve()
    assert cns_preflight._resolve_primary_root_fast(wt_sub) == repo.resolve()

    info = cns_init._inspect_git_repo(repo)
    assert info["is_git"] is True
    assert info["toplevel"] == str(repo.resolve())
    assert cns_proof._is_git_repo(repo) is True
    assert cns_security.find_modified_holdout_paths(repo, ("holdout.txt",)) == ["holdout.txt"]
    assert streams._is_gitignored(repo, "ignored_secret.txt") is True
    assert streams._is_git_untracked_or_ignored(repo, ["ignored_secret.txt"]) is True
