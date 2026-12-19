"""Regression tests for Round-31 finding P1-R31-3 and epic._is_private_card_visibility (P1-R31-2)."""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_mcp  # noqa: E402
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


def _init_real_git_repo(repo_dir: Path, *, with_commit: bool = False) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", "main")
    if with_commit:
        (repo_dir / "README.md").write_text("# dotfiles\n", encoding="utf-8")
        _git(repo_dir, "add", "README.md")
        _git(
            repo_dir,
            "-c",
            "user.name=Test User",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-m",
            "init",
        )
    return repo_dir


def _make_cns_only_workspace(
    parent: Path,
    name: str = "cns_only_ws",
    *,
    worktree_cfg: dict[str, Any] | None = None,
) -> Path:
    ws = parent / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "specs").mkdir(parents=True, exist_ok=True)
    (ws / "specs" / "CNS_HOME.md").write_text("# CNS Home\n", encoding="utf-8")
    (ws / "cns").mkdir(parents=True, exist_ok=True)
    lines = [f"repo_id: {name}"]
    if worktree_cfg:
        lines.append("worktree:")
        for k, v in worktree_cfg.items():
            lines.append(f"  {k}: {v}")
    (ws / "cns" / "cns_repo_config.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ws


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


class _StubCard:
    def __init__(self, card_id: str, vis: Any) -> None:
        self.id = card_id
        self._vis = vis

    def opt(self, key: str, default: Any = None) -> Any:
        return self._vis if key == "visibility" else default


def test_real_home_git_does_not_hijack_non_git_cns_workspace_or_mcp_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = _init_real_git_repo(tmp_path / "fake_home")
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    cns_ws = _make_cns_only_workspace(
        fake_home / "projects",
        worktree_cfg={"enabled": "true", "max_worktrees": 7},
    )
    ep_dir = cns_ws / "specs" / "EPIC_001_CNS"
    epic.init_epic(ep_dir, epic_id="EPIC_001_CNS", title="Non-Git CNS Epic")
    ep = epic.Epic(ep_dir)
    _add_card(ep, "S1-01", owns_paths=["src/app.py"])

    # Zero git subprocess calls on non-Git SwarmCNS workspace or plain dir under $HOME/.git.
    def _forbid_git(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("git subprocess must not be invoked on non-Git workspace under uninitialized $HOME")

    scratch = fake_home / "projects" / "scratch"
    scratch.mkdir(parents=True)

    with monkeypatch.context() as m:
        m.setattr(cns_worktree, "_run_git", _forbid_git)
        assert cns_worktree.resolve_primary_repo_root(cns_ws) == cns_ws.resolve()
        assert cns_worktree.resolve_primary_repo_root(ep_dir) == cns_ws.resolve()
        assert cns_worktree.resolve_git_common_dir(cns_ws) is None
        assert cns_worktree.resolve_git_common_dir(ep_dir) is None
        assert cns_worktree.get_worktree_settings(cns_ws) == {"enabled": True, "max_worktrees": 7}
        assert cns_worktree.resolve_primary_repo_root(scratch) == scratch.resolve()
        assert cns_worktree.resolve_git_common_dir(scratch) is None

    # MCP cns_claim writes acceptance_pins.json inside cns_ws/.cns-local/, never fake_home/.
    server = cns_mcp.CnsMcpServer(cns_ws, profile="full", agent="mcp-worker")
    assert server.repo_root == cns_ws.resolve()
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "cns_claim",
                "arguments": {
                    "epic": "EPIC_001_CNS",
                    "card_id": "S1-01",
                    "agent": "mcp-worker",
                    "owns_paths": ["src/app.py"],
                },
            },
        }
    )
    assert resp is not None and "result" in resp, resp
    assert resp["result"].get("isError") is False, resp["result"]
    assert (cns_ws / ".cns-local" / "acceptance_pins.json").is_file()
    assert not (fake_home / ".cns-local").exists()
    assert not (fake_home / ".eos-local").exists()
    assert not (fake_home / ".cns-board").exists()
    assert not (fake_home / ".eos-board").exists()


@pytest.mark.parametrize(
    "marker_parts",
    [
        ("specs", "CNS_HOME.md"),
        ("specs", "EOS_HOME.md"),
        ("cns", "cns_repo_config.yaml"),
        ("eos", "cns_repo_config.yaml"),
        ("eos", "eos_repo_config.yaml"),
        ("framework", "cns_repo_config.yaml"),
    ],
)
def test_worktree_resolvers_stop_at_non_git_workspace_markers_before_outer_git(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_parts: tuple[str, ...],
) -> None:
    fake_home = _init_real_git_repo(tmp_path / "fake_home")
    monkeypatch.setenv("HOME", str(fake_home))

    outer = _init_real_git_repo(tmp_path / "outer_git")
    nested_ws = outer / "nested_cns_ws"
    marker = nested_ws.joinpath(*marker_parts)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("# marker\n", encoding="utf-8")
    sub = nested_ws / "sub" / "deep"
    sub.mkdir(parents=True)

    assert cns_worktree.resolve_primary_repo_root(nested_ws) == nested_ws.resolve()
    assert cns_worktree.resolve_primary_repo_root(sub) == nested_ws.resolve()
    assert cns_worktree.resolve_git_common_dir(nested_ws) is None
    assert cns_worktree.resolve_git_common_dir(sub) is None


def test_worktree_resolvers_reject_uninitialized_home_from_git_rev_parse_and_honor_explicit_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = _init_real_git_repo(tmp_path / "fake_home", with_commit=True)
    wt_home = tmp_path / "wt_from_home"
    _git(fake_home, "worktree", "add", "--detach", str(wt_home), "HEAD")
    monkeypatch.setenv("HOME", str(fake_home))

    # Linked worktree pointing into uninitialized $HOME/.git must be rejected.
    assert cns_worktree.resolve_git_common_dir(wt_home) is None
    assert cns_worktree.resolve_primary_repo_root(wt_home) == wt_home.resolve()

    # Explicitly initialized $HOME (with specs/CNS_HOME.md) IS accepted.
    (fake_home / "specs").mkdir(parents=True, exist_ok=True)
    (fake_home / "specs" / "CNS_HOME.md").write_text("# Home CNS\n", encoding="utf-8")
    assert cns_worktree.resolve_git_common_dir(fake_home) == (fake_home / ".git").resolve()
    assert cns_worktree.resolve_primary_repo_root(fake_home) == fake_home.resolve()
    assert cns_worktree.resolve_git_common_dir(wt_home) == (fake_home / ".git").resolve()
    assert cns_worktree.resolve_primary_repo_root(wt_home) == fake_home.resolve()


def test_shared_epic_root_cached_respects_home_and_non_git_markers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = _init_real_git_repo(tmp_path / "fake_home", with_commit=True)
    other_home = tmp_path / "other_home"
    other_home.mkdir()

    # Create a matching epic in fake_home and a linked worktree wt_home with the same relative epic dir.
    ep_rel = Path("specs") / "EPIC_001_HOM"
    home_ep_dir = fake_home / ep_rel
    epic.init_epic(home_ep_dir, epic_id="EPIC_001_HOM", title="Home Epic")
    wt_home = tmp_path / "wt_home"
    _git(fake_home, "worktree", "add", "--detach", str(wt_home), "HEAD")
    wt_ep_dir = wt_home / ep_rel
    epic.init_epic(wt_ep_dir, epic_id="EPIC_001_HOM", title="Worktree Epic")

    epic.clear_path_caches()

    # Under other_home, fake_home is treated as a normal repo so wt_ep_dir resolves to home_ep_dir.
    monkeypatch.setenv("HOME", str(other_home))
    assert epic.resolve_shared_epic_for_claim(epic.Epic(wt_ep_dir)).root == home_ep_dir.resolve()

    # Switching HOME to fake_home (without clearing caches) must NOT reuse the cached result.
    monkeypatch.setenv("HOME", str(fake_home))
    assert epic.resolve_shared_epic_for_claim(epic.Epic(wt_ep_dir)).root == wt_ep_dir.resolve()

    # Explicit HOME marker restores resolution to home_ep_dir under a new cache entry / cleared cache.
    (fake_home / "specs" / "CNS_HOME.md").write_text("# Home CNS\n", encoding="utf-8")
    epic.clear_path_caches()
    assert epic.resolve_shared_epic_for_claim(epic.Epic(wt_ep_dir)).root == home_ep_dir.resolve()

    # Non-Git workspace marker inside a linked worktree stops walk before outer .git file.
    nested_ws = wt_home / "nested_ws"
    (nested_ws / "cns").mkdir(parents=True)
    (nested_ws / "cns" / "cns_repo_config.yaml").write_text("repo_id: nested_ws\n", encoding="utf-8")
    nested_ep = nested_ws / "specs" / "EPIC_002_NST"
    epic.init_epic(nested_ep, epic_id="EPIC_002_NST", title="Nested Non-Git Epic")
    (fake_home / "nested_ws" / "specs" / "EPIC_002_NST" / "_cns").mkdir(parents=True)
    assert epic._resolve_shared_epic_root_cached(str(nested_ep.resolve()), str(other_home.resolve())) is None

    # Uninitialized $HOME/.git as a .git file is skipped in _resolve_shared_epic_root_cached.
    home_file_root = tmp_path / "home_git_file"
    home_file_root.mkdir()
    real_repo = _init_real_git_repo(tmp_path / "real_repo", with_commit=True)
    real_ep = real_repo / ep_rel
    epic.init_epic(real_ep, epic_id="EPIC_001_HOM", title="Real Epic")
    home_wt = tmp_path / "home_wt_placeholder"
    _git(real_repo, "worktree", "add", "--detach", str(home_wt), "HEAD")
    # Put the worktree's .git file directly into home_file_root so HOME itself has a .git file.
    (home_file_root / ".git").write_text((home_wt / ".git").read_text(encoding="utf-8"), encoding="utf-8")
    sub_ep = home_file_root / ep_rel
    epic.init_epic(sub_ep, epic_id="EPIC_001_HOM", title="Sub Epic")
    assert epic._resolve_shared_epic_root_cached(str(sub_ep.resolve()), str(home_file_root.resolve())) is None


def test_is_private_card_visibility_handles_isolated_scopes_without_spurious_warnings(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        for vis in ("tenant:org:team", "mount:vault", "stream:finance"):
            assert epic._is_private_card_visibility(_StubCard("S1-ISO", vis)) is True
        for vis in ("public", "repo_private", "", None):
            assert epic._is_private_card_visibility(_StubCard("S1-PUB", vis)) is False
    assert "Unrecognized visibility" not in caplog.text

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        assert epic._is_private_card_visibility(_StubCard("S1-BAD", "mount:a..b")) is True
    assert "Unrecognized visibility" in caplog.text
