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

import epic  # noqa: E402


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

    # 1. find_repo_root from nested epic dir and card path returns <repo>, not <repo>/internal
    assert epic.find_repo_root(epic_dir) == repo
    assert epic.find_repo_root(card_path.parent) == repo

    # 2. Epic.display() returns path relative to <repo> (starting with internal/specs/...)
    disp = ep.display(card_path)
    assert disp == "internal/specs/INCOMPLETE/EPIC_001_TST/_cns/work/S1-01.md", f"got {disp!r}"

    # 3. Also test CNS_HOME.md variant
    (repo / "internal" / "specs" / "CNS_HOME.md").write_text("# CNS Home\n", encoding="utf-8")
    assert epic.find_repo_root(epic_dir) == repo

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


def test_linked_worktree_shared_epic_root_not_stopped_by_internal_specs_home(tmp_path: Path) -> None:
    """In a linked worktree with internal/specs/EOS_HOME.md, _resolve_shared_epic_root_cached reaches the worktree .git file."""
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
    epic._resolve_shared_epic_root_cached.cache_clear()
    resolved = epic._resolve_shared_epic_root_cached(str(wt_ep))
    assert resolved == str((repo / "internal" / "specs" / "EPIC_001_WT").resolve())
