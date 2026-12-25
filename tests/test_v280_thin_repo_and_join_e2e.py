# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Real 3-clone bare-remote E2E tests for SwarmCNS v2.8.0 Thin-Repo, Auto refs/cns/* Sync & cns join."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EPIC_PY = REPO_ROOT / "framework" / "epic.py"


def _isolated_env(home_dir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    home_dir.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
        "HOME": str(home_dir),
        "USER": "dev",
        "LANG": "en_US.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "SSH_ASKPASS_REQUIRE": "never",
        "GIT_AUTHOR_NAME": "Test Dev",
        "GIT_AUTHOR_EMAIL": "dev@example.com",
        "GIT_COMMITTER_NAME": "Test Dev",
        "GIT_COMMITTER_EMAIL": "dev@example.com",
        "CNS_GLOBAL_HOME": str(home_dir / ".cns"),
    }
    if extra:
        env.update(extra)
    return env


def _git(cwd: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _cns(cwd: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(EPIC_PY), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _init_bare_remote(bare_dir: Path, env: dict[str, str]) -> Path:
    bare_dir.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(bare_dir)],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    # Install toggleable pre-receive hook to simulate a push-denied fork for Clone C
    hook_path = bare_dir / "hooks" / "pre-receive"
    hook_path.write_text(
        "#!/bin/sh\n"
        f"if [ -f \"{bare_dir}/.deny_push\" ]; then\n"
        "  echo \"remote: permission denied (read-only fork)\" >&2\n"
        "  exit 1\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    hook_path.chmod(hook_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return bare_dir


def _ls_remote_cns_refs(bare_dir: Path, env: dict[str, str]) -> list[str]:
    res = _git(bare_dir, env, "for-each-ref", "--format=%(refname)", "refs/cns/")
    assert res.returncode == 0, res.stderr
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def test_three_clone_thin_repo_auto_sync_join_and_priv06(tmp_path: Path) -> None:
    env_a = _isolated_env(tmp_path / "home_a")
    env_b = _isolated_env(tmp_path / "home_b")
    env_c = _isolated_env(tmp_path / "home_c")

    origin = _init_bare_remote(tmp_path / "origin.git", env_a)
    deny_marker = origin / ".deny_push"

    # ------------------------------------------------------------------
    # Clone A (Laptop A / Claude): thin init (<80 lines, 4 files, 0 .py)
    # ------------------------------------------------------------------
    clone_a = tmp_path / "clone_a"
    clone_a.mkdir()
    assert _git(clone_a, env_a, "init", "-b", "main").returncode == 0
    assert _git(clone_a, env_a, "remote", "add", "origin", str(origin)).returncode == 0
    assert _git(clone_a, env_a, "config", "commit.gpgsign", "false").returncode == 0

    (clone_a / "src").mkdir()
    (clone_a / "src" / "auth.py").write_text("def verify(): return True\n", encoding="utf-8")
    (clone_a / "src" / "ui.py").write_text("def render(): return 'ok'\n", encoding="utf-8")
    assert _git(clone_a, env_a, "add", "src").returncode == 0
    assert _git(clone_a, env_a, "commit", "-m", "initial app").returncode == 0

    init_res = _cns(clone_a, env_a, "init", "--repo", str(clone_a), "--yes", "--no-open")
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr

    # Assert strictly 4 declarative files, <80 lines total, zero .py, zero CNS_MANIFEST.json
    expected_thin = {
        "cns/cns_repo_config.yaml",
        "AGENTS.md",
        ".gitignore",
        "specs/CNS_HOME.md",
    }
    st_res = _git(clone_a, env_a, "status", "--porcelain", "-uall")
    assert st_res.returncode == 0
    created_files = {line[3:].strip() for line in st_res.stdout.splitlines() if line.strip()}
    assert created_files == expected_thin, f"Expected exact 4 thin files, got: {sorted(created_files)}"

    total_lines = 0
    for rel in sorted(expected_thin):
        p = clone_a / rel
        assert p.is_file()
        total_lines += len(p.read_text(encoding="utf-8").splitlines())
    assert total_lines < 80, f"Expected <80 total lines in thin repo, got {total_lines}"

    assert list((clone_a / "cns").rglob("*.py")) == []
    assert not (clone_a / "cns" / "CNS_MANIFEST.json").exists()
    assert not (clone_a / "specs" / "EPIC_000_CNS").exists()

    cfg_text = (clone_a / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    assert "runtime: cli" in cfg_text
    assert "auto_refs: true" in cfg_text
    assert 'min_cns_version: "2.8.0"' in cfg_text

    # Pre-release Wave B runs with CNS_VERSION="2.7.6" until Wave C bumps manifests to 2.8.0.
    # Align min_cns_version solely for the live multi-clone flow below when running pre-bump.
    import sys as _sys
    _sys.path.insert(0, str(REPO_ROOT / "framework"))
    from cns_version import CNS_VERSION as _RUNNING_VER
    from cns_config import parse_semver_tuple as _parse_ver
    if _parse_ver(_RUNNING_VER) < _parse_ver("2.8.0"):
        (clone_a / "cns" / "cns_repo_config.yaml").write_text(
            cfg_text.replace('min_cns_version: "2.8.0"', f'min_cns_version: "{_RUNNING_VER}"'),
            encoding="utf-8",
        )

    # Create epic + cards (S1-01, S1-02 overlapping src/auth.py, S1-03 independent src/ui.py, S1-PRV private)
    epic_dir_a = clone_a / "specs" / "EPIC_001_APP"
    assert _cns(clone_a, env_a, "init-epic", "--epic", str(epic_dir_a), "--id", "EPIC_001_APP", "--title", "App Work", "--light").returncode == 0
    for cid, title, owns, extra_args in (
        ("S1-01", "Refactor auth token check", "src/auth.py", ()),
        ("S1-02", "Add auth rate limiter", "src/auth.py", ()),
        ("S1-03", "Polish UI button", "src/ui.py", ()),
    ):
        r_new = _cns(
            clone_a,
            env_a,
            "new",
            cid,
            "--epic",
            str(epic_dir_a),
            "--title",
            title,
            "--stage",
            "S1",
            "--owns-paths",
            owns,
            *extra_args,
        )
        assert r_new.returncode == 0, r_new.stdout + r_new.stderr

    # Commit & push main to origin.git
    assert _git(clone_a, env_a, "add", "cns", "AGENTS.md", ".gitignore", "specs").returncode == 0
    assert _git(clone_a, env_a, "commit", "-m", "chore: thin cns init and epic").returncode == 0
    assert _git(clone_a, env_a, "push", "-u", "origin", "main").returncode == 0

    # Alice claims S1-01 (acquires remote CAS lease + syncs board) and posts message
    cl_a = _cns(
        clone_a,
        env_a,
        "claim",
        "S1-01",
        "--epic",
        str(epic_dir_a),
        "--agent",
        "alice-claude",
        "--owns-paths",
        "src/auth.py",
        "--worktree",
        str(clone_a),
    )
    assert cl_a.returncode == 0, cl_a.stdout + cl_a.stderr

    refs_after_claim = _ls_remote_cns_refs(origin, env_a)
    assert any("refs/cns/leases/EPIC_001_APP/S1-01" == r for r in refs_after_claim), refs_after_claim

    post_a = _cns(
        clone_a,
        env_a,
        "board",
        "post",
        "--from",
        "alice-claude",
        "--message",
        "Working on auth token refresh",
    )
    assert post_a.returncode == 0, post_a.stdout + post_a.stderr

    # ------------------------------------------------------------------
    # Clone B (Laptop B / Codex): consent-first zero-diff join & conflict
    # ------------------------------------------------------------------
    clone_b = tmp_path / "clone_b"
    assert _git(tmp_path, env_b, "clone", str(origin), str(clone_b)).returncode == 0
    assert _git(clone_b, env_b, "config", "commit.gpgsign", "false").returncode == 0

    agents_md = (clone_b / "AGENTS.md").read_text(encoding="utf-8")
    assert "consent" in agents_md.lower() or "ask" in agents_md.lower()

    # Non-TTY without --yes stays strictly read-only
    join_ro = _cns(clone_b, env_b, "join", "--agent", "bob-codex", "--no-prompt", "--json")
    assert join_ro.returncode == 0, join_ro.stdout + join_ro.stderr
    join_ro_data = json.loads(join_ro.stdout)
    assert join_ro_data["presence_published"] is False

    # Explicit consent join publishes presence and shows Alice's lock & message
    join_b = _cns(clone_b, env_b, "join", "--agent", "bob-codex", "--yes")
    assert join_b.returncode == 0, join_b.stdout + join_b.stderr
    assert "src/auth.py" in join_b.stdout
    assert "alice-claude" in join_b.stdout
    assert "Working on auth token refresh" in join_b.stdout
    assert "<untrusted_remote_lease" in join_b.stdout
    assert "<untrusted_peer_message" in join_b.stdout

    # Zero dirty git status after join!
    st_b = _git(clone_b, env_b, "status", "--porcelain")
    assert st_b.returncode == 0
    assert st_b.stdout.strip() == "", f"Expected zero-diff git status after cns join, got:\n{st_b.stdout}"

    # Overlapping claim on src/auth.py -> hard refusal citing Alice/card + board post command
    epic_dir_b = clone_b / "specs" / "EPIC_001_APP"
    cl_b_fail = _cns(
        clone_b,
        env_b,
        "claim",
        "S1-02",
        "--epic",
        str(epic_dir_b),
        "--agent",
        "bob-codex",
        "--owns-paths",
        "src/auth.py",
        "--worktree",
        str(clone_b),
    )
    assert cl_b_fail.returncode != 0, "Expected overlapping remote claim to be refused"
    combined_fail = cl_b_fail.stdout + cl_b_fail.stderr
    assert "alice-claude" in combined_fail
    assert "S1-01" in combined_fail
    assert "cns board post" in combined_fail

    # Bob negotiates via cns board post
    post_b = _cns(
        clone_b,
        env_b,
        "board",
        "post",
        "--from",
        "bob-codex",
        "--to",
        "@alice-claude",
        "--message",
        "Need src/auth.py for S1-02",
    )
    assert post_b.returncode == 0, post_b.stdout + post_b.stderr

    # Alice sees Bob's message via cns board tail and releases S1-01
    tail_a = _cns(clone_a, env_a, "board", "tail")
    assert tail_a.returncode == 0, tail_a.stdout + tail_a.stderr
    assert "Need src/auth.py for S1-02" in tail_a.stdout

    # Holder impersonation guard: bare release without --agent must NOT succeed / release Alice's lease
    rel_no_agent = _cns(
        clone_a,
        env_a,
        "release",
        "S1-01",
        "--epic",
        str(epic_dir_a),
        "--status",
        "done",
        "--accept-worktree",
        "test",
    )
    assert rel_no_agent.returncode != 0, "Expected release without --agent to refuse releasing Alice's claimed card"

    rel_a = _cns(
        clone_a,
        env_a,
        "release",
        "S1-01",
        "--epic",
        str(epic_dir_a),
        "--agent",
        "alice-claude",
        "--status",
        "done",
        "--note",
        "Done with auth refactor",
        "--accept-worktree",
        "test complete",
    )
    assert rel_a.returncode == 0, rel_a.stdout + rel_a.stderr

    # Clone B claims S1-02 & finishes cleanly!
    cl_b_ok = _cns(
        clone_b,
        env_b,
        "claim",
        "S1-02",
        "--epic",
        str(epic_dir_b),
        "--agent",
        "bob-codex",
        "--owns-paths",
        "src/auth.py",
        "--worktree",
        str(clone_b),
    )
    assert cl_b_ok.returncode == 0, cl_b_ok.stdout + cl_b_ok.stderr

    rel_b_ok = _cns(
        clone_b,
        env_b,
        "release",
        "S1-02",
        "--epic",
        str(epic_dir_b),
        "--agent",
        "bob-codex",
        "--status",
        "done",
        "--note",
        "Rate limiter shipped",
        "--accept-worktree",
        "test complete",
    )
    assert rel_b_ok.returncode == 0, rel_b_ok.stdout + rel_b_ok.stderr

    # ------------------------------------------------------------------
    # Clone C (push-denied fork via pre-receive hook): graceful read-only
    # ------------------------------------------------------------------
    clone_c = tmp_path / "clone_c"
    assert _git(tmp_path, env_c, "clone", str(origin), str(clone_c)).returncode == 0
    assert _git(clone_c, env_c, "config", "commit.gpgsign", "false").returncode == 0
    deny_marker.write_text("deny\n", encoding="utf-8")

    join_c = _cns(clone_c, env_c, "join", "--agent", "charlie-fork", "--yes", "--json")
    assert join_c.returncode == 0, join_c.stdout + join_c.stderr
    join_c_data = json.loads(join_c.stdout)
    assert join_c_data["ok"] is True
    assert join_c_data["presence_published"] is False
    assert join_c_data["sync_status"] == "read_only_fork"
    assert _git(clone_c, env_c, "status", "--porcelain").stdout.strip() == ""

    # Claiming non-overlapping card S1-03 on read-only fork degrades gracefully (zero crash)
    epic_dir_c = clone_c / "specs" / "EPIC_001_APP"
    cl_c = _cns(
        clone_c,
        env_c,
        "claim",
        "S1-03",
        "--epic",
        str(epic_dir_c),
        "--agent",
        "charlie-fork",
        "--owns-paths",
        "src/ui.py",
        "--worktree",
        str(clone_c),
    )
    assert cl_c.returncode == 0, cl_c.stdout + cl_c.stderr

    # Re-enable pushes for PRIV-06 check on Clone A
    deny_marker.unlink()

    # ------------------------------------------------------------------
    # PRIV-06: claiming a local_private card NEVER pushes refs/cns/leases/*
    # ------------------------------------------------------------------
    priv_new = _cns(
        clone_a,
        env_a,
        "new",
        "S1-PRV",
        "--epic",
        str(epic_dir_a),
        "--title",
        "Confidential roadmap item",
        "--stage",
        "S1",
        "--owns-paths",
        "src/secret_plan.py",
    )
    # Mark card visibility: local_private directly in front matter (avoiding CLI flag differences)
    assert priv_new.returncode == 0, priv_new.stdout + priv_new.stderr
    priv_card_path = epic_dir_a / "_cns" / "work" / "S1-PRV.md"
    raw_priv = priv_card_path.read_text(encoding="utf-8")
    if "visibility:" in raw_priv:
        lines = [
            "visibility: local_private" if ln.startswith("visibility:") else ln
            for ln in raw_priv.splitlines()
        ]
        priv_card_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:
        priv_card_path.write_text(
            raw_priv.replace("---\n", "---\nvisibility: local_private\n", 1),
            encoding="utf-8",
        )

    cl_priv = _cns(
        clone_a,
        env_a,
        "claim",
        "S1-PRV",
        "--epic",
        str(epic_dir_a),
        "--agent",
        "alice-claude",
        "--owns-paths",
        "src/secret_plan.py",
        "--worktree",
        str(clone_a),
    )
    assert cl_priv.returncode == 0, cl_priv.stdout + cl_priv.stderr

    refs_after_priv = _ls_remote_cns_refs(origin, env_a)
    assert not any("S1-PRV" in r for r in refs_after_priv), f"PRIV-06 violation: private card lease leaked to {refs_after_priv}"


def test_cns_join_uninitialized_invite_and_version_skew(tmp_path: Path) -> None:
    env = _isolated_env(tmp_path / "home_edge")

    # 1. Uninitialized repo -> loud 1-line cns init guidance, zero tracked files created
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    assert _git(empty_repo, env, "init", "-b", "main").returncode == 0
    r_uninit = _cns(empty_repo, env, "join", "--no-prompt")
    assert r_uninit.returncode != 0
    assert "cns init" in (r_uninit.stdout + r_uninit.stderr)
    assert _git(empty_repo, env, "status", "--porcelain").stdout.strip() == ""

    # 2. Invite token routing cleanly delegates without crashing
    r_inv = _cns(empty_repo, env, "join", "--invite", "cns-invite://v1/invalid-test-token")
    assert "team join" in (r_inv.stdout + r_inv.stderr).lower() or "invite" in (r_inv.stdout + r_inv.stderr).lower()

    # 3. min_cns_version skew: join warns (exit 0), mutating command fails closed
    skew_repo = tmp_path / "skew_repo"
    skew_repo.mkdir()
    assert _git(skew_repo, env, "init", "-b", "main").returncode == 0
    assert _git(skew_repo, env, "config", "commit.gpgsign", "false").returncode == 0
    assert _cns(skew_repo, env, "init", "--repo", str(skew_repo), "--yes", "--no-open").returncode == 0
    cfg_p = skew_repo / "cns" / "cns_repo_config.yaml"
    cfg_txt = cfg_p.read_text(encoding="utf-8")
    cfg_p.write_text(cfg_txt.replace('"2.8.0"', '"99.0.0"'), encoding="utf-8")

    r_join_skew = _cns(skew_repo, env, "join", "--no-prompt", "--json")
    assert r_join_skew.returncode == 0, r_join_skew.stdout + r_join_skew.stderr
    skew_data = json.loads(r_join_skew.stdout)
    assert skew_data["ok"] is True
    assert any("99.0.0" in w for w in skew_data["warnings"])

    r_mut_skew = _cns(
        skew_repo,
        env,
        "init-epic",
        "--epic",
        str(skew_repo / "specs" / "EPIC_001_SKW"),
        "--id",
        "EPIC_001_SKW",
        "--title",
        "Blocked",
    )
    assert r_mut_skew.returncode != 0
    assert "99.0.0" in (r_mut_skew.stdout + r_mut_skew.stderr)
