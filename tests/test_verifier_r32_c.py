"""Regression tests for Round-32 finding P1-R32-3 (linked worktrees of uninitialized $HOME/.git)."""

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
import cns_mandates  # noqa: E402
import cns_mcp  # noqa: E402
import cns_rewind  # noqa: E402
import cns_worktree  # noqa: E402
import epic  # noqa: E402


def _git(cwd: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}"


def _init_home_with_linked_worktree(tmp_path: Path) -> tuple[Path, Path]:
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    _git(fake_home, "init", "-b", "main")
    (fake_home / "README.md").write_text("# dotfiles\n", encoding="utf-8")
    _git(fake_home, "add", "README.md")
    _git(
        fake_home,
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "init",
    )
    wt_home = tmp_path / "wt_home"
    _git(fake_home, "worktree", "add", "--detach", str(wt_home), "HEAD")
    return fake_home, wt_home


def _add_card(ep: epic.Epic, card_id: str, *, owns_paths: list[str]) -> Path:
    epic.new_card(
        ep,
        card_id,
        title=f"Card {card_id}",
        stage="S1",
        scope="Test scope.",
        acceptance="Tests pass.",
    )
    cpath = ep.work / f"{card_id}.md"
    txt = cpath.read_text(encoding="utf-8")
    owns_yaml = "[" + ", ".join(owns_paths) + "]"
    txt = txt.replace("owns_paths: []", f"owns_paths: {owns_yaml}")
    cpath.write_text(txt, encoding="utf-8")
    return cpath


def test_linked_worktree_of_uninitialized_home_is_isolated_across_resolvers_and_mcp_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home, wt_home = _init_home_with_linked_worktree(tmp_path)
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    wt_sub = wt_home / "sub" / "nested"
    wt_sub.mkdir(parents=True)

    # All resolvers reject linked worktrees of uninitialized $HOME/.git.
    assert cns_worktree.resolve_git_dir(wt_home) is None
    assert cns_worktree.resolve_git_common_dir(wt_home) is None
    assert cns_worktree.resolve_primary_repo_root(wt_home) == wt_home.resolve()
    assert cns_board.resolve_primary_repo_root(wt_home) == wt_home.resolve()
    assert cns_rewind._resolve_primary_root(wt_home) == wt_home.resolve()
    assert cns_mandates._resolve_primary_root(wt_home) == wt_home.resolve()

    # Subdirectories inside wt_home stay anchored at wt_home, never climbing into $HOME.
    assert cns_worktree.resolve_git_dir(wt_sub) is None
    assert cns_worktree.resolve_git_common_dir(wt_sub) is None
    assert cns_board.resolve_primary_repo_root(wt_sub) == wt_home.resolve()
    assert cns_rewind._resolve_primary_root(wt_sub) == wt_home.resolve()
    assert cns_mandates._resolve_primary_root(wt_sub) == wt_home.resolve()

    # Initialize an epic inside wt_home and claim a card via MCP.
    ep_dir = wt_home / "specs" / "EPIC_001_WTH"
    epic.init_epic(ep_dir, epic_id="EPIC_001_WTH", title="Worktree Home Isolation")
    ep = epic.Epic(ep_dir)
    _add_card(ep, "S1-01", owns_paths=["src/app.py"])

    server = cns_mcp.CnsMcpServer(wt_home, profile="full", agent="mcp-worker")
    assert server.repo_root == wt_home.resolve()
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "cns_claim",
                "arguments": {
                    "epic": "EPIC_001_WTH",
                    "card_id": "S1-01",
                    "agent": "mcp-worker",
                    "owns_paths": ["src/app.py"],
                },
            },
        }
    )
    assert resp is not None and "result" in resp, resp
    assert resp["result"].get("isError") is False, resp["result"]

    assert (wt_home / ".cns-local").is_dir()
    assert any((wt_home / ".cns-local").rglob("*"))
    assert (wt_home / ".cns-board").is_dir()
    assert any((wt_home / ".cns-board").rglob("*"))

    assert not (fake_home / ".cns-board").exists()
    assert not (fake_home / ".cns-local").exists()
    assert not (fake_home / ".eos-board").exists()
    assert not (fake_home / ".eos-local").exists()


def test_linked_worktree_of_explicit_cns_home_resolves_to_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home, wt_home = _init_home_with_linked_worktree(tmp_path)
    (fake_home / "specs").mkdir(parents=True, exist_ok=True)
    (fake_home / "specs" / "CNS_HOME.md").write_text("# Explicit Home CNS\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    expected_git_dir = (fake_home / ".git" / "worktrees" / "wt_home").resolve()
    assert cns_worktree.resolve_git_dir(wt_home) == expected_git_dir
    assert cns_worktree.resolve_git_common_dir(wt_home) == (fake_home / ".git").resolve()
    assert cns_worktree.resolve_primary_repo_root(wt_home) == fake_home.resolve()
    assert cns_board.resolve_primary_repo_root(wt_home) == fake_home.resolve()
    assert cns_rewind._resolve_primary_root(wt_home) == fake_home.resolve()
    assert cns_mandates._resolve_primary_root(wt_home) == fake_home.resolve()
