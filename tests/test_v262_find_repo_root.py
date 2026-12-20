"""Regression tests for find_repo_root() with nested specs_root (e.g. internal/specs)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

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


def _clear_resolver_caches() -> None:
    cns_board.clear_caches()
    epic.clear_path_caches()
    epic._resolve_shared_epic_root_cached.cache_clear()


def _assert_all_resolvers_primary_repo(start: Path, expected: Path, *, expected_mcp: Path | None = None) -> None:
    _clear_resolver_caches()
    exp_res = expected.resolve()
    exp_mcp = (expected_mcp if expected_mcp is not None else expected).resolve()
    assert epic.find_repo_root(start) == exp_res
    assert cns_board.resolve_primary_repo_root(start) == exp_res
    assert cns_worktree.resolve_primary_repo_root(start) == exp_res
    assert cns_rewind._resolve_primary_root(start) == exp_res
    assert cns_mandates._resolve_primary_root(start) == exp_res
    assert cns_mcp._find_workspace_repo_root(start.resolve()) == exp_mcp


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def test_find_repo_root_git_repo_with_internal_specs_home_doc(tmp_path: Path) -> None:
    """Git repo with specs_root: internal/specs and internal/specs/EOS_HOME.md resolves <repo>, not <repo>/internal."""
    repo = tmp_path / "novalist"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "qa@example.com")
    _git(repo, "config", "user.name", "QA")

    # Configure repo with specs_root: internal/specs and a home ledger at internal/specs/EOS_HOME.md
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "version: 1\nspecs_root: internal/specs\n",
        encoding="utf-8",
    )
    (repo / "internal" / "specs").mkdir(parents=True)
    (repo / "internal" / "specs" / "EOS_HOME.md").write_text("# Home\n", encoding="utf-8")

    # Create a repo-root file referenced in owns_paths and a verification script
    (repo / "packages").mkdir()
    (repo / "packages" / "core.py").write_text("VALUE = 42\n", encoding="utf-8")
    (repo / "scripts").mkdir()
    (repo / "scripts" / "check_ok.py").write_text(
        "from pathlib import Path\nassert Path('packages/core.py').is_file()\nprint('REPO_ROOT_CWD_OK')\n",
        encoding="utf-8",
    )

    epic_dir = repo / "internal" / "specs" / "INCOMPLETE" / "EPIC_001_TST"
    subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "init-epic",
            "--epic",
            str(epic_dir),
            "--id",
            "EPIC_001_TST",
            "--title",
            "Internal Specs Test",
            "--light",
        ],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    ep = epic.Epic(epic_dir)
    assert ep.repo_root == repo.resolve()

    # Create a card owning repo-root path packages/core.py
    card_path = epic_dir / "_cns" / "work" / "S1-01.md"
    card_path.write_text(
        "---\n"
        "id: S1-01\n"
        "title: Verify internal specs root\n"
        "stage: S1\n"
        "status: todo\n"
        "owns_paths:\n"
        "  - packages/core.py\n"
        "depends_on: []\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        "created: '2026-12-20'\n"
        "updated: '2026-12-20 15:00'\n"
        "---\n\n"
        "# S1-01\n\n"
        "## Scope\n\nTest repo root resolution.\n\n"
        "## Acceptance\n\nPasses from repo root.\n\n"
        "## History\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")

    # 1. All 7 resolvers from nested epic dir and card path return <repo>, not <repo>/internal
    _assert_all_resolvers_primary_repo(epic_dir.resolve(), repo)
    _assert_all_resolvers_primary_repo(card_path.parent.resolve(), repo)
    assert epic._resolve_shared_epic_root_cached(str(epic_dir.resolve())) is None
    assert cns_worktree.resolve_git_common_dir(epic_dir.resolve()) == (repo / ".git").resolve()

    # 2. Epic.display() returns path relative to <repo> (starting with internal/specs/...)
    disp = ep.display(card_path)
    assert disp == "internal/specs/INCOMPLETE/EPIC_001_TST/_cns/work/S1-01.md", f"got {disp!r}"

    # 3. Also test CNS_HOME.md variant across all resolvers
    (repo / "internal" / "specs" / "CNS_HOME.md").write_text("# CNS Home\n", encoding="utf-8")
    _assert_all_resolvers_primary_repo(epic_dir.resolve(), repo)
    assert epic._resolve_shared_epic_root_cached(str(epic_dir.resolve())) is None

    # 4. End-to-end `cns verify` runs with cwd=<repo>, hashes packages/core.py (non-empty), and records internal/specs/... evidence
    proc = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "verify",
            "S1-01",
            "--epic",
            str(epic_dir),
            "--",
            sys.executable,
            "scripts/check_ok.py",
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"verify failed: stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "internal/specs/INCOMPLETE/EPIC_001_TST/evidence/verify-S1-01.log" in proc.stdout
    log_path = epic_dir / "evidence" / "verify-S1-01.log"
    assert log_path.is_file()
    log_text = log_path.read_text(encoding="utf-8")
    assert "REPO_ROOT_CWD_OK" in log_text
    assert "Owned Files SHA-256: sha256:empty" not in log_text
    assert "Owned Files SHA-256: sha256:" in log_text
    card_after = card_path.read_text(encoding="utf-8")
    assert "internal/specs/INCOMPLETE/EPIC_001_TST/evidence/verify-S1-01.log" in card_after
    assert "  - specs/INCOMPLETE/" not in card_after


def test_find_repo_root_non_git_workspace_still_uses_specs_home_fallback(tmp_path: Path) -> None:
    """A pure non-Git workspace with only specs/CNS_HOME.md (no .git or repo config) still resolves via Pass 1b."""
    ws = tmp_path / "non_git_ws"
    (ws / "specs").mkdir(parents=True)
    (ws / "specs" / "CNS_HOME.md").write_text("# Non-Git Home\n", encoding="utf-8")
    nested = ws / "specs" / "EPIC_001_NG" / "_cns" / "work"
    nested.mkdir(parents=True)
    assert epic.find_repo_root(nested) == ws


def test_all_resolvers_git_repo_with_custom_specs_root_home_doc(tmp_path: Path) -> None:
    """Git repo with custom specs_root: custom_dir/specs and custom_dir/specs/CNS_HOME.md resolves <repo> across all 7 resolvers."""
    repo = tmp_path / "custom_repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "qa@example.com")
    _git(repo, "config", "user.name", "QA")
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "version: 1\nspecs_root: custom_dir/specs\n",
        encoding="utf-8",
    )
    epic_dir = repo / "custom_dir" / "specs" / "EPIC_001_CUS"
    (epic_dir / "_cns" / "work").mkdir(parents=True)
    (repo / "custom_dir" / "specs" / "CNS_HOME.md").write_text("# Custom Home\n", encoding="utf-8")
    (epic_dir / "_cns" / "EPIC.md").write_text("---\nid: EPIC_001_CUS\ntitle: Custom\nstatus: active\n---\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")

    _assert_all_resolvers_primary_repo(epic_dir.resolve(), repo)
    assert epic._resolve_shared_epic_root_cached(str(epic_dir.resolve())) is None
    assert cns_worktree.resolve_git_common_dir(epic_dir.resolve()) == (repo / ".git").resolve()

    # Standalone sibling non-Git workspace under the same repo (not referenced by specs_root) still isolates.
    standalone = repo / "standalone_ws"
    (standalone / "specs").mkdir(parents=True)
    (standalone / "specs" / "CNS_HOME.md").write_text("# Standalone\n", encoding="utf-8")
    sub = standalone / "sub"
    sub.mkdir()
    _assert_all_resolvers_primary_repo(sub.resolve(), standalone)
    assert cns_worktree.resolve_git_common_dir(sub.resolve()) is None


def test_standalone_non_git_workspace_nested_in_outer_git_stops_at_workspace(tmp_path: Path) -> None:
    """Standalone outer_git/nested_cns_ws/specs/CNS_HOME.md (no specs_root pointing there) stops at nested_cns_ws."""
    outer = tmp_path / "outer_git"
    outer.mkdir()
    _git(outer, "init", "-q")
    _git(outer, "config", "user.email", "qa@example.com")
    _git(outer, "config", "user.name", "QA")
    (outer / "cns").mkdir()
    (outer / "cns" / "cns_repo_config.yaml").write_text("version: 1\nspecs_root: specs\n", encoding="utf-8")
    (outer / "README.md").write_text("outer\n", encoding="utf-8")
    _git(outer, "add", "-A")
    _git(outer, "commit", "-q", "-m", "init")

    nested = outer / "nested_cns_ws"
    (nested / "specs").mkdir(parents=True)
    (nested / "specs" / "CNS_HOME.md").write_text("# Nested WS\n", encoding="utf-8")
    ep_dir = nested / "specs" / "EPIC_001_ISO" / "_cns" / "work"
    ep_dir.mkdir(parents=True)

    _assert_all_resolvers_primary_repo(ep_dir.resolve(), nested)
    assert cns_worktree.resolve_git_common_dir(ep_dir.resolve()) is None
    assert epic._resolve_shared_epic_root_cached(str(ep_dir.resolve())) is None


def test_linked_worktree_shared_epic_root_not_stopped_by_internal_specs_home(tmp_path: Path) -> None:
    """In a linked worktree with internal/specs/EOS_HOME.md, all resolvers climb to the worktree/primary root while nested non-Git workspaces stay isolated."""
    repo = tmp_path / "primary"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "qa@example.com")
    _git(repo, "config", "user.name", "QA")
    (repo / "internal" / "specs" / "EPIC_001_WT" / "_cns" / "work").mkdir(parents=True)
    (repo / "internal" / "specs" / "EOS_HOME.md").write_text("# Home\n", encoding="utf-8")
    (repo / "internal" / "specs" / "EPIC_001_WT" / "_cns" / "EPIC.md").write_text("---\nid: EPIC_001_WT\ntitle: WT\nstatus: active\n---\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")

    wt = tmp_path / "linked_wt"
    _git(repo, "worktree", "add", "-q", "-b", "wt-branch", str(wt))
    wt_ep = (wt / "internal" / "specs" / "EPIC_001_WT").resolve()
    _clear_resolver_caches()
    resolved = epic._resolve_shared_epic_root_cached(str(wt_ep))
    assert resolved == str((repo / "internal" / "specs" / "EPIC_001_WT").resolve())
    assert cns_worktree.resolve_primary_repo_root(wt_ep) == repo.resolve()
    assert cns_board.resolve_primary_repo_root(wt_ep) == repo.resolve()
    assert cns_rewind._resolve_primary_root(wt_ep) == repo.resolve()
    assert cns_mandates._resolve_primary_root(wt_ep) == repo.resolve()
    assert epic.find_repo_root(wt_ep) == wt.resolve()
    assert cns_mcp._find_workspace_repo_root(wt_ep) == wt.resolve()

    # Standalone non-Git workspace nested inside a linked worktree must NOT climb to the worktree .git file.
    nested = wt / "nested_cns_ws"
    (nested / "specs" / "EPIC_001_ISO").mkdir(parents=True)
    (nested / "specs" / "CNS_HOME.md").write_text("# Isolated\n", encoding="utf-8")
    nested_ep = (nested / "specs" / "EPIC_001_ISO").resolve()
    _clear_resolver_caches()
    assert epic._resolve_shared_epic_root_cached(str(nested_ep)) is None
    _assert_all_resolvers_primary_repo(nested_ep, nested)
