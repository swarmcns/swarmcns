"""Comprehensive real-git tests for SwarmCNS v2.9.0 worktree safety (S1-01).

Covers:
1. Deterministic non-overlapping localhost port allocation (worktrees:/worktree: YAML,
   git config cns.portStart/cns.portSpan fallback, lineage persistence, slot_index,
   overflow fail-closed, .cns-worktree-env + .git/info/exclude, thread concurrency).
2. Opt-in OS read-only verifier worktree mode (0o555 dirs, 0o444 non-exec files,
   0o555 exec files, .git untouched, symlink escape refused, automatic unlock on gc/remove).
3. Automatic pre-discard safety snapshots (refs/cns-backups/* via temp GIT_INDEX_FILE,
   real index untouched, tracked + untracked non-ignored captured, ignored excluded,
   dirty discard refusal without verified backup ref, list/prune dry-run + active guard).
4. Exhaustive 512-state verification of evaluate_worktree_safety_gate().
"""

from __future__ import annotations

import ast
import concurrent.futures
import itertools
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_config  # noqa: E402
import cns_worktree  # noqa: E402


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed in {cwd} (rc={proc.returncode}): {proc.stderr or proc.stdout}"
        )
    return proc


def _init_repo(repo_dir: Path, *, default_branch: str = "main", configure_user: bool = True) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", default_branch)
    if configure_user:
        _git(repo_dir, "config", "user.email", "cns-test@example.com")
        _git(repo_dir, "config", "user.name", "CNS Test")
    (repo_dir / ".gitignore").write_text(".cns-local/\n*.ignored\nsecrets/\n", encoding="utf-8")
    (repo_dir / "README.md").write_text("# Safety Test Repo\n", encoding="utf-8")
    (repo_dir / "sub").mkdir()
    (repo_dir / "sub" / "data.txt").write_text("hello world\n", encoding="utf-8")
    run_sh = repo_dir / "sub" / "run.sh"
    run_sh.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    os.chmod(run_sh, 0o755)
    _git(repo_dir, "add", ".gitignore", "README.md", "sub/data.txt", "sub/run.sh")
    if configure_user:
        _git(repo_dir, "commit", "-m", "initial commit")
    else:
        env = dict(os.environ)
        env["GIT_AUTHOR_NAME"] = "Init"
        env["GIT_AUTHOR_EMAIL"] = "init@example.com"
        env["GIT_COMMITTER_NAME"] = "Init"
        env["GIT_COMMITTER_EMAIL"] = "init@example.com"
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "commit", "-m", "initial commit"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout
    return repo_dir


def _write_repo_cfg(repo: Path, yaml_text: str) -> Path:
    cns_dir = repo / "cns"
    cns_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = cns_dir / "cns_repo_config.yaml"
    cfg_path.write_text(yaml_text, encoding="utf-8")
    return cfg_path


def _is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def test_module_safety_invariants_no_force_remove_no_network() -> None:
    src = (FRAMEWORK / "cns_worktree.py").read_text(encoding="utf-8")
    tree = ast.parse(src, str(FRAMEWORK / "cns_worktree.py"))
    banned_net = {"urllib", "http", "socket", "ssl", "requests", "httpx", "aiohttp"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".", 1)[0] not in banned_net
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".", 1)[0] not in banned_net
        elif isinstance(node, (ast.List, ast.Tuple)):
            elts = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            assert not ("worktree" in elts and "remove" in elts and ("--force" in elts or "-f" in elts))


def test_cns_config_worktrees_port_validation_and_precedence() -> None:
    defaults = cns_config.load_worktree_config({})
    assert defaults["port_start"] == 4100
    assert defaults["port_span"] == 10

    loaded = cns_config.load_worktree_config(
        {
            "worktree": {"port_start": 5000, "port_span": 20},
            "worktrees": {"port_start": 6200, "port_span": 5, "max_race_slots": 4},
        }
    )
    assert loaded["port_start"] == 6200
    assert loaded["port_span"] == 5

    assert cns_config.validate_worktrees_config({"worktrees": {"port_start": 4100, "port_span": 10}}) == []
    assert cns_config.validate_worktrees_config({"worktrees": {"port_start": 65535, "port_span": 1}}) == []
    assert cns_config.validate_worktrees_config({"worktrees": {"port_start": 1024, "port_span": 1000}}) == []

    # Invalid cases rejected
    assert cns_config.validate_worktrees_config({"worktrees": {"port_start": 1023}})
    assert cns_config.validate_worktrees_config({"worktrees": {"port_start": 65536}})
    assert cns_config.validate_worktrees_config({"worktrees": {"port_start": True}})
    assert cns_config.validate_worktrees_config({"worktrees": {"port_span": 0}})
    assert cns_config.validate_worktrees_config({"worktrees": {"port_span": 1001}})
    assert cns_config.validate_worktrees_config({"worktrees": {"port_start": 65530, "port_span": 10}})
    assert cns_config.validate_worktrees_config({"worktrees": {"unknown_key": 1}})
    assert cns_config.validate_worktrees_config({"worktrees": {"max_race_slots": 0}})
    assert cns_config.validate_worktrees_config({"worktrees": {"max_race_slots": 65}})

    # validate_worktree_config also validates worktrees: block
    assert cns_config.validate_worktree_config({"worktrees": {"port_start": 80}})
    assert cns_config.validate_worktree_config({"worktree": {"port_start": 80}})


def test_port_config_resolution_yaml_and_git_config_fallback(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "cfg-repo")
    # Default when neither YAML nor git config is set
    assert cns_worktree.resolve_port_config(repo) == (4100, 10)

    # git config fallback
    _git(repo, "config", "cns.portStart", "5200")
    _git(repo, "config", "cns.portSpan", "15")
    assert cns_worktree.resolve_port_config(repo) == (5200, 15)

    # worktree: singular overrides git config
    _write_repo_cfg(repo, "worktree:\n  port_start: 6100\n  port_span: 8\n")
    assert cns_worktree.resolve_port_config(repo) == (6100, 8)

    # worktrees: plural overrides worktree: singular
    _write_repo_cfg(
        repo,
        "worktree:\n  port_start: 6100\n  port_span: 8\nworktrees:\n  port_start: 7100\n  port_span: 12\n",
    )
    assert cns_worktree.resolve_port_config(repo) == (7100, 12)

    # Explicit args override everything
    assert cns_worktree.resolve_port_config(repo, port_start=8100, port_span=4) == (8100, 4)

    # Invalid git config fails closed
    repo_bad_git = _init_repo(tmp_path / "bad-git-repo")
    _git(repo_bad_git, "config", "cns.portStart", "80")
    with pytest.raises(cns_worktree.WorktreeError, match="port_start"):
        cns_worktree.resolve_port_config(repo_bad_git)

    _git(repo_bad_git, "config", "cns.portStart", "4100")
    _git(repo_bad_git, "config", "cns.portSpan", "1500")
    with pytest.raises(cns_worktree.WorktreeError, match="port_span"):
        cns_worktree.resolve_port_config(repo_bad_git)

    # Invalid YAML fails closed (never silently falls back)
    repo_bad_yaml = _init_repo(tmp_path / "bad-yaml-repo")
    _write_repo_cfg(repo_bad_yaml, "worktrees:\n  port_start: 65530\n  port_span: 20\n")
    with pytest.raises(cns_worktree.WorktreeError, match="65535"):
        cns_worktree.resolve_port_config(repo_bad_yaml)

    # Boolean rejected strictly
    with pytest.raises(cns_worktree.WorktreeError, match="boolean"):
        cns_worktree.resolve_port_config(repo, port_start=True)  # type: ignore[arg-type]


def test_spawn_worktree_disjoint_ports_env_exclude_and_gap_reuse(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "ports-repo")
    sp1 = cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-01", epoch=1, base_ref="main", allocate_ports=True)
    sp2 = cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-02", epoch=1, base_ref="main", allocate_ports=True)
    sp3 = cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-03", epoch=1, base_ref="main", allocate_ports=True)

    assert (sp1["port_base"], sp1["port_span"], sp1["port_end"]) == (4100, 10, 4109)
    assert (sp2["port_base"], sp2["port_span"], sp2["port_end"]) == (4110, 10, 4119)
    assert (sp3["port_base"], sp3["port_span"], sp3["port_end"]) == (4120, 10, 4129)

    assert sp1["CNS_WORKTREE_PORT_BASE"] == 4100
    assert sp1["CNS_WORKTREE_PORT_SPAN"] == 10
    assert sp1["CNS_WORKTREE_PORT_END"] == 4109
    assert sp1["read_only"] is False
    # forked_from stays strictly 3 keys for backward compatibility
    assert set(sp1["forked_from"].keys()) == {"base_commit", "parent_branch", "card_uid"}

    # Verify .cns-worktree-env contents and git exclusion
    wt1 = Path(sp1["worktree"])
    env_file = wt1 / ".cns-worktree-env"
    assert env_file.is_file()
    env_text = env_file.read_text(encoding="utf-8")
    assert "CNS_WORKTREE_PORT_BASE=4100" in env_text
    assert "CNS_WORKTREE_PORT_SPAN=10" in env_text
    assert "CNS_WORKTREE_PORT_END=4109" in env_text
    exclude_text = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert ".cns-worktree-env" in exclude_text.splitlines()
    assert _git(wt1, "status", "--porcelain").stdout.strip() == ""
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""

    # Lineage persists port_base/port_span/port_end/read_only
    lineage = cns_worktree.load_worktree_lineage(repo)["worktrees"]
    rec2 = lineage[str(Path(os.path.realpath(sp2["worktree"])))]
    assert rec2["port_base"] == 4110
    assert rec2["port_span"] == 10
    assert rec2["port_end"] == 4119
    assert rec2["read_only"] is False

    # discover_worktrees surfaces port metadata
    discovered = {w["path"]: w for w in cns_worktree.discover_worktrees(repo)}
    assert discovered[str(Path(os.path.realpath(sp2["worktree"])))]["port_base"] == 4110
    assert discovered[str(Path(os.path.realpath(sp2["worktree"])))]["read_only"] is False

    # Remove middle worktree via gc_worktrees -> frees [4110, 4119] for reuse
    gc_res = cns_worktree.gc_worktrees(
        repo,
        card_statuses={"S1-01": "in_progress", "S1-02": "done", "S1-03": "in_progress"},
        target_branch="main",
        confirm=True,
    )
    assert len(gc_res["removed"]) == 1
    assert Path(gc_res["removed"][0]["path"]) == Path(os.path.realpath(sp2["worktree"]))

    sp4 = cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-04", epoch=1, base_ref="main", allocate_ports=True)
    assert (sp4["port_base"], sp4["port_span"], sp4["port_end"]) == (4110, 10, 4119)

    # Explicit slot_index overlap refused without leaving a worktree behind
    with pytest.raises(cns_worktree.WorktreeError, match="overlaps"):
        cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-05", slot_index=0, base_ref="main", allocate_ports=True)
    assert not (tmp_path / "ports-repo-wt-EPIC_064_WTR-S1-05-e1").exists()

    # Overflow above 65535 fails closed without creating a worktree
    with pytest.raises(cns_worktree.WorktreeError, match="65535"):
        cns_worktree.spawn_worktree(
            repo,
            "EPIC_064_WTR",
            "S1-06",
            port_start=65530,
            port_span=10,
            base_ref="main",
            allocate_ports=True,
        )
    assert not (tmp_path / "ports-repo-wt-EPIC_064_WTR-S1-06-e1").exists()


def test_port_allocation_heterogeneous_spans_and_concurrent_spawns(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "conc-repo")
    # Seed a non-standard span directly in lineage: [4100, 4104]
    lineage_file = cns_worktree.worktree_lineage_path(repo)
    lineage_file.parent.mkdir(parents=True, exist_ok=True)
    lineage_file.write_text(
        json.dumps(
            {
                "version": 1,
                "worktrees": {
                    str(tmp_path / "synthetic"): {
                        "worktree": str(tmp_path / "synthetic"),
                        "port_base": 4100,
                        "port_span": 5,
                        "port_end": 4104,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    alloc = cns_worktree.allocate_worktree_port_range(repo, port_start=4100, port_span=10)
    assert alloc == {"port_base": 4105, "port_span": 10, "port_end": 4114}

    # Parallel spawns never collide
    def _spawn(idx: int) -> dict[str, Any]:
        return cns_worktree.spawn_worktree(
            repo,
            "EPIC_064_WTR",
            f"C-{idx}",
            epoch=1,
            base_ref="main",
            allocate_ports=True,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_spawn, range(1, 5)))

    ranges = sorted((r["port_base"], r["port_end"]) for r in results)
    for (s1, e1), (s2, e2) in zip(ranges, ranges[1:]):
        assert e1 < s2, f"Overlapping port ranges: {(s1, e1)} vs {(s2, e2)}"
    assert ranges[0][0] >= 4105


def test_read_only_verifier_worktree_permissions_symlinks_and_auto_unlock(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "ro-repo")
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "external.txt"
    outside_file.write_text("keep writable\n", encoding="utf-8")
    os.chmod(outside_file, 0o644)

    # First spawn normal to place an escaping symlink inside the worktree, then lock it
    sp_sym = cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-SYM", epoch=1, base_ref="main")
    wt_sym = Path(sp_sym["worktree"])
    (wt_sym / "escape-file").symlink_to(outside_file)
    (wt_sym / "escape-dir").symlink_to(outside_dir)
    dot_git_mode_before = stat.S_IMODE((wt_sym / ".git").lstat().st_mode)

    lock_res = cns_worktree.apply_read_only_worktree(wt_sym, primary_root=repo)
    try:
        assert lock_res["read_only"] is True
        assert lock_res["skipped_symlinks"] >= 2
        assert lock_res["skipped_git"] >= 1
        assert stat.S_IMODE(wt_sym.lstat().st_mode) == 0o555
        assert stat.S_IMODE((wt_sym / "sub").lstat().st_mode) == 0o555
        assert stat.S_IMODE((wt_sym / "sub" / "data.txt").lstat().st_mode) == 0o444
        assert stat.S_IMODE((wt_sym / "sub" / "run.sh").lstat().st_mode) == 0o555
        assert stat.S_IMODE((wt_sym / ".git").lstat().st_mode) == dot_git_mode_before
        # External symlink target untouched!
        assert stat.S_IMODE(outside_file.lstat().st_mode) == 0o644
        assert stat.S_IMODE(outside_dir.lstat().st_mode) & 0o200

        if not _is_root():
            with pytest.raises(PermissionError):
                (wt_sym / "new.txt").write_text("blocked\n", encoding="utf-8")
            with pytest.raises(PermissionError):
                (wt_sym / "sub" / "data.txt").write_text("blocked\n", encoding="utf-8")
    finally:
        unlock_res = cns_worktree.unlock_read_only_worktree(wt_sym, primary_root=repo)
        assert unlock_res["read_only"] is False
        assert stat.S_IMODE(wt_sym.lstat().st_mode) & 0o200
        assert stat.S_IMODE((wt_sym / "sub" / "data.txt").lstat().st_mode) & 0o200
        assert stat.S_IMODE((wt_sym / "sub" / "run.sh").lstat().st_mode) == 0o755
        assert stat.S_IMODE((wt_sym / ".git").lstat().st_mode) == dot_git_mode_before

    # Direct spawn_worktree(read_only=True) + automatic unlock during gc_worktrees()
    sp_ro = cns_worktree.spawn_worktree(
        repo,
        "EPIC_064_WTR",
        "S1-RO",
        epoch=1,
        base_ref="main",
        read_only=True,
    )
    wt_ro = Path(sp_ro["worktree"])
    assert sp_ro["read_only"] is True
    assert stat.S_IMODE(wt_ro.lstat().st_mode) == 0o555
    assert stat.S_IMODE((wt_ro / "README.md").lstat().st_mode) == 0o444
    assert stat.S_IMODE((wt_ro / "sub" / "run.sh").lstat().st_mode) == 0o555
    assert _git(wt_ro, "status", "--porcelain").stdout.strip() == ""

    discovered = {w["path"]: w for w in cns_worktree.discover_worktrees(repo)}
    assert discovered[str(wt_ro)]["read_only"] is True

    # Primary checkout and symlinked root are refused
    with pytest.raises(cns_worktree.WorktreeError, match="primary"):
        cns_worktree.apply_read_only_worktree(repo, primary_root=repo)
    sym_root = tmp_path / "sym-wt-root"
    sym_root.symlink_to(wt_ro)
    with pytest.raises(cns_worktree.WorktreeError, match="symlink"):
        cns_worktree.apply_read_only_worktree(sym_root, primary_root=repo)

    # gc_worktrees auto-unlocks read-only worktree before removing
    gc_res = cns_worktree.gc_worktrees(
        repo,
        card_statuses={"S1-RO": "done", "S1-SYM": "in_progress"},
        target_branch="main",
        confirm=True,
    )
    removed_paths = {Path(r["path"]) for r in gc_res["removed"]}
    assert wt_ro in removed_paths
    assert not wt_ro.exists()


def test_snapshot_dirty_worktree_preserves_index_and_captures_all_non_ignored(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "snap-repo", configure_user=False)
    sp = cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-SNAP", epoch=1, base_ref="main")
    wt = Path(sp["worktree"])

    # Stage one change in real index, modify another tracked file unstaged, add untracked + ignored
    (wt / "staged.txt").write_text("staged-content\n", encoding="utf-8")
    _git(wt, "add", "staged.txt")
    (wt / "README.md").write_text("modified-readme\n", encoding="utf-8")
    (wt / "untracked.txt").write_text("untracked-content\n", encoding="utf-8")
    (wt / "skip.ignored").write_text("do-not-capture\n", encoding="utf-8")

    git_dir = cns_worktree.resolve_git_dir(wt)
    assert git_dir is not None
    real_index_path = git_dir / "index"
    real_index_bytes_before = real_index_path.read_bytes()
    status_before = _git(wt, "status", "--porcelain").stdout

    snap1 = cns_worktree.snapshot_dirty_worktree(repo, wt, label="my / weird label!!")
    snap2 = cns_worktree.snapshot_dirty_worktree(repo, wt, label="my / weird label!!")

    assert snap1["ok"] is True
    assert snap1["verified"] is True
    assert snap1["ref"].startswith("refs/cns-backups/")
    assert snap2["ref"] != snap1["ref"]
    assert snap2["ref"].startswith("refs/cns-backups/")

    # Real Git index and status are completely untouched
    assert real_index_path.read_bytes() == real_index_bytes_before
    assert _git(wt, "status", "--porcelain").stdout == status_before

    # Backup commit captures staged, modified tracked, and untracked non-ignored files, NOT ignored files
    assert _git(repo, "show", f"{snap1['ref']}:staged.txt").stdout == "staged-content\n"
    assert _git(repo, "show", f"{snap1['ref']}:README.md").stdout == "modified-readme\n"
    assert _git(repo, "show", f"{snap1['ref']}:untracked.txt").stdout == "untracked-content\n"
    ignored_chk = _git(repo, "show", f"{snap1['ref']}:skip.ignored", check=False)
    assert ignored_chk.returncode != 0


def test_discard_worktree_and_gc_backup_guards(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "disc-repo")
    sp_dirty = cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-D1", epoch=1, base_ref="main", allocate_ports=True)
    wt_dirty = Path(sp_dirty["worktree"])
    (wt_dirty / "wip.txt").write_text("important wip\n", encoding="utf-8")
    (wt_dirty / "README.md").write_text("changed readme\n", encoding="utf-8")

    # Dry run removes nothing
    dry = cns_worktree.discard_worktree(repo, wt_dirty, confirm=False)
    assert dry["dry_run"] is True
    assert dry["decision"] == "would_snapshot_and_remove"
    assert wt_dirty.is_dir()

    # Refuses dirty discard without backup snapshot
    refused = cns_worktree.discard_worktree(repo, wt_dirty, create_snapshot=False, confirm=True)
    assert refused["ok"] is False
    assert refused["decision"] == "deny_dirty_discard_without_backup"
    assert refused["removed"] is False
    assert wt_dirty.is_dir()

    # Refuses invalid/unverified backup ref
    bad_ref = cns_worktree.discard_worktree(
        repo,
        wt_dirty,
        backup_ref="refs/cns-backups/does-not-exist",
        create_snapshot=False,
        confirm=True,
    )
    assert bad_ref["ok"] is False
    assert bad_ref["decision"] == "deny_dirty_discard_without_backup"
    assert wt_dirty.is_dir()

    # Refuses primary checkout discard
    with pytest.raises(cns_worktree.WorktreeError, match="primary"):
        cns_worktree.discard_worktree(repo, repo, confirm=True)

    # Default gc_worktrees skips dirty worktree
    gc_skip = cns_worktree.gc_worktrees(repo, target_branch="main", confirm=True)
    assert wt_dirty.is_dir()
    assert gc_skip["removed"] == []
    assert any(s["reason"].startswith("dirty:") for s in gc_skip["skipped"])

    # Verified discard creates backup ref, removes worktree without --force, frees port range
    ok_disc = cns_worktree.discard_worktree(repo, wt_dirty, confirm=True, label="pre-discard-test")
    assert ok_disc["ok"] is True
    assert ok_disc["removed"] is True
    assert ok_disc["backup_ref"].startswith("refs/cns-backups/")
    assert not wt_dirty.exists()
    assert _git(repo, "show", f"{ok_disc['backup_ref']}:wip.txt").stdout == "important wip\n"
    assert _git(repo, "show", f"{ok_disc['backup_ref']}:README.md").stdout == "changed readme\n"

    # Port 4100 is freed and reused on next spawn
    sp_reuse = cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-D2", epoch=1, base_ref="main", allocate_ports=True)
    assert sp_reuse["port_base"] == 4100
    wt_d2 = Path(sp_reuse["worktree"])
    (wt_d2 / "gc_wip.txt").write_text("gc saved me\n", encoding="utf-8")

    # gc_worktrees(allow_dirty_with_backup=True, confirm=True) snapshots & removes
    gc_bak = cns_worktree.gc_worktrees(
        repo,
        target_branch="main",
        confirm=True,
        allow_dirty_with_backup=True,
    )
    assert len(gc_bak["removed"]) == 1
    bak_ref = gc_bak["removed"][0]["backup_ref"]
    assert bak_ref.startswith("refs/cns-backups/")
    assert not wt_d2.exists()
    assert _git(repo, "show", f"{bak_ref}:gc_wip.txt").stdout == "gc saved me\n"


def test_list_and_prune_backup_refs_dry_run_and_active_protection(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "prune-repo")
    sp_active = cns_worktree.spawn_worktree(repo, "EPIC_064_WTR", "S1-ACT", epoch=1, base_ref="main")
    wt_active = Path(sp_active["worktree"])
    (wt_active / "a.txt").write_text("active wip\n", encoding="utf-8")

    snap_active = cns_worktree.snapshot_dirty_worktree(repo, wt_active, label="S1-ACT")
    snap_stale_1 = cns_worktree.snapshot_dirty_worktree(repo, wt_active, label="old-race-slot-1")
    snap_stale_2 = cns_worktree.snapshot_dirty_worktree(repo, wt_active, label="old-race-slot-2")

    listed = cns_worktree.list_backup_refs(repo, active_labels=["old-race-slot-2"])
    by_ref = {r["ref"]: r for r in listed}
    assert by_ref[snap_active["ref"]]["belongs_to_active"] is True
    assert by_ref[snap_stale_1["ref"]]["belongs_to_active"] is False
    assert by_ref[snap_stale_2["ref"]]["belongs_to_active"] is True

    # Default dry_run=True deletes nothing (even with confirm=True)
    dry1 = cns_worktree.prune_backup_refs(repo)
    assert dry1["dry_run"] is True
    assert dry1["pruned"] == []
    dry2 = cns_worktree.prune_backup_refs(repo, dry_run=True, confirm=True)
    assert dry2["dry_run"] is True
    assert dry2["pruned"] == []
    assert len(cns_worktree.list_backup_refs(repo)) == 3

    # dry_run=False, confirm=False prunes ONLY non-active ref
    unconfirmed = cns_worktree.prune_backup_refs(
        repo,
        active_labels=["old-race-slot-2"],
        dry_run=False,
        confirm=False,
    )
    assert {r["ref"] for r in unconfirmed["pruned"]} == {snap_stale_1["ref"]}
    assert any(s["reason"] == "deny_active_backup_prune_unconfirmed" for s in unconfirmed["skipped"])
    remaining = {r["ref"] for r in cns_worktree.list_backup_refs(repo)}
    assert remaining == {snap_active["ref"], snap_stale_2["ref"]}

    # dry_run=False, confirm=True prunes active refs too
    confirmed = cns_worktree.prune_backup_refs(
        repo,
        active_labels=["old-race-slot-2"],
        dry_run=False,
        confirm=True,
    )
    assert {r["ref"] for r in confirmed["pruned"]} == {snap_active["ref"], snap_stale_2["ref"]}
    assert cns_worktree.list_backup_refs(repo) == []


def test_evaluate_worktree_safety_gate_all_512_states() -> None:
    seen: set[str] = set()
    states = list(itertools.product([False, True], repeat=9))
    assert len(states) == 512

    for (
        port_range_valid,
        no_port_overlap,
        no_symlink_escape,
        read_only_mode,
        is_write_op,
        is_dirty_discard,
        backup_ref_verified,
        is_active_backup_prune,
        prune_confirmed,
    ) in states:
        res = cns_worktree.evaluate_worktree_safety_gate(
            port_range_valid=port_range_valid,
            no_port_overlap=no_port_overlap,
            no_symlink_escape=no_symlink_escape,
            read_only_mode=read_only_mode,
            is_write_op=is_write_op,
            is_dirty_discard=is_dirty_discard,
            backup_ref_verified=backup_ref_verified,
            is_active_backup_prune=is_active_backup_prune,
            prune_confirmed=prune_confirmed,
        )
        decision = res["decision"]
        allow = res["allow"]
        assert decision in cns_worktree.WORKTREE_SAFETY_GATE_DECISIONS
        assert allow is (decision == "allow_safe_operation")
        seen.add(decision)

        if not port_range_valid:
            assert decision == "deny_port_range_out_of_bounds"
        elif not no_port_overlap:
            assert decision == "deny_port_slot_overlap"
        elif not no_symlink_escape:
            assert decision == "deny_symlink_escape"
        elif read_only_mode and is_write_op:
            assert decision == "deny_write_in_read_only_mode"
        elif is_dirty_discard and not backup_ref_verified:
            assert decision == "deny_dirty_discard_without_backup"
        elif is_active_backup_prune and not prune_confirmed:
            assert decision == "deny_active_backup_prune_unconfirmed"
        else:
            assert decision == "allow_safe_operation"

    assert seen == set(cns_worktree.WORKTREE_SAFETY_GATE_DECISIONS)
