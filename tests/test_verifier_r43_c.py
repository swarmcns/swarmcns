"""Regression tests for Round-43 finding P1-R43-3 (stat-keyed Git cache invalidation / fail-closed safety)."""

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

import cns_privacy  # noqa: E402
import cns_sim  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}"
    return proc.stdout.strip()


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


def test_r43_3_companion_git_commondir_symlink_retarget_invalidates_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_home = tmp_path / "other_home"
    other_home.mkdir()
    monkeypatch.setenv("HOME", str(other_home))
    cns_storage_companion_git.clear_companion_git_cache()

    prim = tmp_path / "prim"
    comp = tmp_path / "comp"
    _init_git_repo(prim, initial_file="prim.txt", body="primary\n")
    _init_git_repo(comp, initial_file="comp.txt", body="companion\n")

    wt = tmp_path / "wt_mount"
    _git(comp, "worktree", "add", "--detach", str(wt), "HEAD")

    dot_git_text = (wt / ".git").read_text(encoding="utf-8").strip()
    assert dot_git_text.startswith("gitdir:")
    wt_gitdir = Path(dot_git_text[len("gitdir:"):].strip())
    if not wt_gitdir.is_absolute():
        wt_gitdir = wt / wt_gitdir

    sym_common = tmp_path / "sym_common"
    sym_common.symlink_to(comp / ".git")
    _write(wt_gitdir / "commondir", f"{sym_common}\n")

    resolved_wt, resolved_common = cns_storage_companion_git.validate_companion_mount_root(
        wt,
        primary_repo_root=prim,
    )
    assert resolved_wt == Path(os.path.realpath(wt))
    assert resolved_common == Path(os.path.realpath(comp / ".git"))

    # Retarget symlink without touching wt/.git or wt_gitdir/commondir itself.
    sym_common.unlink()
    sym_common.symlink_to(prim / ".git")

    with pytest.raises(
        cns_storage.PathEscapeError,
        match=r"shares --git-common-dir .* with primary repo root",
    ):
        cns_storage_companion_git.validate_companion_mount_root(
            wt,
            primary_repo_root=prim,
        )


def test_r43_3_companion_git_symlinked_commondir_file_probes_live(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_home = tmp_path / "other_home"
    other_home.mkdir()
    monkeypatch.setenv("HOME", str(other_home))
    cns_storage_companion_git.clear_companion_git_cache()

    prim = tmp_path / "prim"
    comp = tmp_path / "comp"
    _init_git_repo(prim, initial_file="prim.txt", body="primary\n")
    _init_git_repo(comp, initial_file="comp.txt", body="companion\n")

    wt = tmp_path / "wt_mount"
    _git(comp, "worktree", "add", "--detach", str(wt), "HEAD")

    dot_git_text = (wt / ".git").read_text(encoding="utf-8").strip()
    wt_gitdir = Path(dot_git_text[len("gitdir:"):].strip())
    if not wt_gitdir.is_absolute():
        wt_gitdir = wt / wt_gitdir

    cd_comp = tmp_path / "cd_comp"
    cd_prim = tmp_path / "cd_prim"
    _write(cd_comp, f"{comp / '.git'}\n")
    _write(cd_prim, f"{prim / '.git'}\n")
    (wt_gitdir / "commondir").unlink()
    (wt_gitdir / "commondir").symlink_to(cd_comp)

    _, common_dir = cns_storage_companion_git.validate_companion_mount_root(
        wt,
        primary_repo_root=prim,
    )
    assert common_dir == Path(os.path.realpath(comp / ".git"))

    (wt_gitdir / "commondir").unlink()
    (wt_gitdir / "commondir").symlink_to(cd_prim)

    with pytest.raises(
        cns_storage.PathEscapeError,
        match=r"shares --git-common-dir .* with primary repo root",
    ):
        cns_storage_companion_git.validate_companion_mount_root(
            wt,
            primary_repo_root=prim,
        )


def test_r43_3_companion_git_home_marker_invalidation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "fake_home"
    _init_git_repo(fake_home, initial_file="README.md", body="# home\n")
    wt_home = tmp_path / "wt_home"
    _git(fake_home, "worktree", "add", "--detach", str(wt_home), "HEAD")

    marker = fake_home / "specs" / "CNS_HOME.md"
    _write(marker, "# CNS Home\n")
    monkeypatch.setenv("HOME", str(fake_home))
    cns_storage_companion_git.clear_companion_git_cache()

    expected_common = Path(os.path.realpath(fake_home / ".git"))
    assert cns_storage_companion_git.resolve_companion_git_common_dir(fake_home) == expected_common
    assert cns_storage_companion_git.resolve_companion_git_common_dir(wt_home) == expected_common

    # Removing the explicit CNS home marker must invalidate cached entries immediately.
    marker.unlink()
    assert cns_storage_companion_git.resolve_companion_git_common_dir(fake_home) is None
    assert cns_storage_companion_git.resolve_companion_git_common_dir(wt_home) is None


def test_r43_3_privacy_git_tracked_cache_home_and_marker_invalidation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_home = tmp_path / "other_home"
    other_home.mkdir()
    repo = tmp_path / "repo_home"
    _init_git_repo(repo, initial_file="tracked.txt", body="ok\n")

    cns_privacy.clear_git_tracked_cache()
    monkeypatch.setenv("HOME", str(other_home))
    for var in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(var, raising=False)

    ok1, tracked1, staged1 = cns_privacy._git_tracked_and_staged_files(repo)
    assert ok1 is True
    assert "tracked.txt" in tracked1
    assert staged1 == set()

    # Switching HOME to repo (uninitialized $HOME) must invalidate cache and return empty.
    monkeypatch.setenv("HOME", str(repo))
    ok2, tracked2, staged2 = cns_privacy._git_tracked_and_staged_files(repo)
    assert (ok2, tracked2, staged2) == (False, set(), set())

    # Adding an explicit CNS home marker makes HOME initialized again and caches it.
    marker = repo / "specs" / "CNS_HOME.md"
    _write(marker, "# CNS Home\n")
    ok3, tracked3, staged3 = cns_privacy._git_tracked_and_staged_files(repo)
    assert ok3 is True
    assert "tracked.txt" in tracked3
    assert staged3 == set()

    # Removing the marker must immediately invalidate the cache.
    marker.unlink()
    ok4, tracked4, staged4 = cns_privacy._git_tracked_and_staged_files(repo)
    assert (ok4, tracked4, staged4) == (False, set(), set())


def test_r43_3_privacy_git_tracked_cache_respects_git_env_overrides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_home = tmp_path / "other_home"
    other_home.mkdir()
    repo = tmp_path / "repo"
    _init_git_repo(repo, initial_file="base.txt", body="base\n")

    cns_privacy.clear_git_tracked_cache()
    monkeypatch.setenv("HOME", str(other_home))
    for var in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(var, raising=False)

    # Warm cache with normal env.
    ok0, tracked0, staged0 = cns_privacy._git_tracked_and_staged_files(repo)
    assert ok0 is True
    assert tracked0 == {"base.txt"}
    assert staged0 == set()

    alt_index = tmp_path / "alt.index"
    alt_env = dict(os.environ)
    alt_env["GIT_INDEX_FILE"] = str(alt_index)
    _git(repo, "read-tree", "HEAD", env=alt_env)
    _write(repo / "extra.txt", "extra\n")
    _git(repo, "add", "extra.txt", env=alt_env)

    monkeypatch.setenv("GIT_INDEX_FILE", str(alt_index))
    assert cns_privacy._git_tracked_cache_sig(repo) is None
    ok1, tracked1, staged1 = cns_privacy._git_tracked_and_staged_files(repo)
    assert ok1 is True
    assert "extra.txt" in tracked1
    assert "extra.txt" in staged1

    # Mutate alternate index while GIT_INDEX_FILE stays set to the same path.
    _write(repo / "extra2.txt", "extra2\n")
    _git(repo, "add", "extra2.txt", env=alt_env)
    ok2, tracked2, staged2 = cns_privacy._git_tracked_and_staged_files(repo)
    assert ok2 is True
    assert "extra2.txt" in tracked2
    assert "extra2.txt" in staged2

    # Verify GIT_DIR, GIT_WORK_TREE, GIT_COMMON_DIR also bypass stale caching.
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        monkeypatch.delenv("GIT_INDEX_FILE", raising=False)
        monkeypatch.setenv(var, str(repo / ".git" if var != "GIT_WORK_TREE" else repo))
        assert cns_privacy._git_tracked_cache_sig(repo) is None
        monkeypatch.delenv(var, raising=False)


def test_r43_3_sim_reset_runtime_caches_clears_companion_git_store_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        cns_storage_companion_git,
        "clear_companion_git_cache",
        lambda: calls.append("clear_companion_git_cache"),
    )
    monkeypatch.setattr(
        cns_storage_companion_git,
        "clear_companion_git_store_cache",
        lambda: calls.append("clear_companion_git_store_cache"),
    )
    monkeypatch.setattr(
        cns_privacy,
        "clear_git_tracked_cache",
        lambda: calls.append("clear_git_tracked_cache"),
    )

    cns_sim._reset_runtime_caches()

    assert "clear_companion_git_cache" in calls
    assert "clear_companion_git_store_cache" in calls
    assert "clear_git_tracked_cache" in calls
