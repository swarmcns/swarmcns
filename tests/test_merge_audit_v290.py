# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Real-git tests for SwarmCNS outside_conflict merge-resolution audit (S1-03)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Sequence

import pytest

_FRAMEWORK_DIR = Path(__file__).resolve().parent.parent / "framework"
if str(_FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(_FRAMEWORK_DIR))

import cns_merge_audit  # noqa: E402


def _git(repo: Path, args: Sequence[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, ["init", "-b", "main"])
    _git(repo, ["config", "user.name", "SwarmCNS Test"])
    _git(repo, ["config", "user.email", "test@swarmcns.invalid"])
    (repo / "alpha.txt").write_text("line1\nline2\nline3\n", encoding="utf-8")
    (repo / "beta.txt").write_text("b1\nb2\nb3\n", encoding="utf-8")
    _git(repo, ["add", "."])
    _git(repo, ["commit", "-m", "initial commit"])
    return repo


def _head_sha(repo: Path) -> str:
    return _git(repo, ["rev-parse", "HEAD"]).stdout.strip()


def test_clean_auto_merge(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, ["checkout", "-b", "feature"])
    (repo / "alpha.txt").write_text("line1-feat\nline2\nline3\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt"])
    _git(repo, ["commit", "-m", "feature edits alpha"])

    _git(repo, ["checkout", "main"])
    (repo / "beta.txt").write_text("b1\nb2-main\nb3\n", encoding="utf-8")
    _git(repo, ["add", "beta.txt"])
    _git(repo, ["commit", "-m", "main edits beta"])

    _git(repo, ["merge", "--no-ff", "feature", "-m", "clean merge"])
    result = cns_merge_audit.audit_merge_commit(repo, "HEAD")

    assert result["ok"] is True
    assert result["status"] == "clean"
    assert result["is_clean_resolution"] is True
    assert result["had_conflicts"] is False
    assert result["conflicted_paths"] == []
    assert result["changed_vs_auto"] == []
    assert result["outside_conflict_paths"] == []
    assert len(result["parents"]) == 2
    assert result["diffstat"]["total_files"] == 0
    assert "CLEAN" in cns_merge_audit.format_merge_audit_summary(result)

    buf = io.StringIO()
    rc = cns_merge_audit.run_merge_audit_cli(repo, "HEAD", strict=True, as_json=False, stream=buf)
    assert rc == 0
    assert "CLEAN" in buf.getvalue()


def test_evil_merge_modifying_non_conflicted_file(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, ["checkout", "-b", "feature"])
    (repo / "alpha.txt").write_text("line1-feat\nline2\nline3\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt"])
    _git(repo, ["commit", "-m", "feature edits alpha"])

    _git(repo, ["checkout", "main"])
    (repo / "beta.txt").write_text("b1\nb2-main\nb3\n", encoding="utf-8")
    _git(repo, ["add", "beta.txt"])
    _git(repo, ["commit", "-m", "main edits beta"])

    # Create an evil merge: no conflicts, yet sneakily modify beta.txt and add sneaky.txt.
    _git(repo, ["merge", "--no-commit", "--no-ff", "feature"])
    (repo / "beta.txt").write_text("b1\nb2-main\nb3-evil\n", encoding="utf-8")
    (repo / "sneaky.txt").write_text("smuggled\nline2\n", encoding="utf-8")
    _git(repo, ["add", "beta.txt", "sneaky.txt"])
    _git(repo, ["commit", "-m", "evil merge"])

    result = cns_merge_audit.audit_merge_commit(repo, "HEAD")

    assert result["ok"] is True
    assert result["status"] == "outside_conflict"
    assert result["is_clean_resolution"] is False
    assert result["had_conflicts"] is False
    assert result["conflicted_paths"] == []
    assert result["outside_conflict_paths"] == ["beta.txt", "sneaky.txt"]
    assert result["diffstat"]["total_files"] == 2
    assert result["diffstat"]["total_insertions"] == 3
    assert result["diffstat"]["total_deletions"] == 1
    by_path = {f["path"]: f for f in result["diffstat"]["files"]}
    assert by_path["beta.txt"]["status"] == "M"
    assert by_path["beta.txt"]["summary"] == "+1/-1"
    assert by_path["beta.txt"]["hunk_count"] == 1
    assert by_path["beta.txt"]["hunks"][0]["added"] == 1
    assert by_path["beta.txt"]["hunks"][0]["removed"] == 1
    assert by_path["sneaky.txt"]["status"] == "A"
    assert by_path["sneaky.txt"]["summary"] == "+2/-0"
    assert by_path["sneaky.txt"]["hunk_count"] == 1

    summary = cns_merge_audit.format_merge_audit_summary(result)
    assert "FLAGGED" in summary
    assert "beta.txt" in summary
    assert "sneaky.txt" in summary

    # Non-strict returns 0; strict returns 1.
    buf_non_strict = io.StringIO()
    assert cns_merge_audit.run_merge_audit_cli(repo, "HEAD", strict=False, stream=buf_non_strict) == 0
    buf_strict = io.StringIO()
    assert cns_merge_audit.run_merge_audit_cli(repo, "HEAD", strict=True, stream=buf_strict) == 1
    assert "beta.txt" in buf_strict.getvalue()
    assert "sneaky.txt" in buf_strict.getvalue()


def test_conflicted_merge_resolved_cleanly(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, ["checkout", "-b", "feature"])
    (repo / "alpha.txt").write_text("line1-feat\nline2\nline3\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt"])
    _git(repo, ["commit", "-m", "feature edits alpha line1"])

    _git(repo, ["checkout", "main"])
    (repo / "alpha.txt").write_text("line1-main\nline2\nline3\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt"])
    _git(repo, ["commit", "-m", "main edits alpha line1"])

    merge_proc = _git(repo, ["merge", "--no-ff", "feature"], check=False)
    assert merge_proc.returncode != 0
    (repo / "alpha.txt").write_text("line1-resolved\nline2\nline3\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt"])
    _git(repo, ["commit", "-m", "resolve conflict cleanly"])

    result = cns_merge_audit.audit_merge_commit(repo, "HEAD")

    assert result["ok"] is True
    assert result["status"] == "clean"
    assert result["is_clean_resolution"] is True
    assert result["had_conflicts"] is True
    assert result["conflicted_paths"] == ["alpha.txt"]
    assert result["outside_conflict_paths"] == []
    assert "alpha.txt" in result["changed_vs_auto"]
    assert "resolved cleanly" in cns_merge_audit.format_merge_audit_summary(result)

    buf = io.StringIO()
    assert cns_merge_audit.run_merge_audit_cli(repo, "HEAD", strict=True, stream=buf) == 0


def test_conflicted_merge_with_out_of_conflict_edit_flagged_and_strict_nonzero(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, ["checkout", "-b", "feature"])
    (repo / "alpha.txt").write_text("line1-feat\nline2\nline3\n", encoding="utf-8")
    (repo / "gamma space.txt").write_text("clean-gamma\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt", "gamma space.txt"])
    _git(repo, ["commit", "-m", "feature edits alpha and adds gamma"])

    _git(repo, ["checkout", "main"])
    (repo / "alpha.txt").write_text("line1-main\nline2\nline3\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt"])
    _git(repo, ["commit", "-m", "main edits alpha"])

    merge_proc = _git(repo, ["merge", "--no-ff", "feature"], check=False)
    assert merge_proc.returncode != 0
    # Resolve alpha.txt conflict AND sneakily edit non-conflicted beta.txt & gamma space.txt.
    (repo / "alpha.txt").write_text("line1-resolved\nline2\nline3\n", encoding="utf-8")
    (repo / "beta.txt").write_text("b1\nb2-sneak\nb3\n", encoding="utf-8")
    (repo / "gamma space.txt").write_text("edited-gamma\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt", "beta.txt", "gamma space.txt"])
    _git(repo, ["commit", "-m", "resolve conflict with scope creep"])

    result = cns_merge_audit.audit_merge_commit(repo, "HEAD")

    assert result["ok"] is True
    assert result["status"] == "outside_conflict"
    assert result["is_clean_resolution"] is False
    assert result["had_conflicts"] is True
    assert result["conflicted_paths"] == ["alpha.txt"]
    assert result["outside_conflict_paths"] == ["beta.txt", "gamma space.txt"]
    assert result["diffstat"]["total_files"] == 2
    by_path = {f["path"]: f for f in result["diffstat"]["files"]}
    assert by_path["beta.txt"]["summary"] == "+1/-1"
    assert by_path["gamma space.txt"]["summary"] == "+1/-1"

    buf = io.StringIO()
    rc = cns_merge_audit.run_merge_audit_cli(repo, "HEAD", strict=True, as_json=True, stream=buf)
    assert rc == 1
    parsed = json.loads(buf.getvalue())
    assert parsed["status"] == "outside_conflict"
    assert parsed["outside_conflict_paths"] == ["beta.txt", "gamma space.txt"]


def test_conflicted_filename_with_spaces_resolved_cleanly(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    spaced = repo / "my notes.txt"
    spaced.write_text("hello\n", encoding="utf-8")
    _git(repo, ["add", "my notes.txt"])
    _git(repo, ["commit", "-m", "add spaced file"])

    _git(repo, ["checkout", "-b", "feature"])
    spaced.write_text("hello-feat\n", encoding="utf-8")
    _git(repo, ["add", "my notes.txt"])
    _git(repo, ["commit", "-m", "feature edits spaced file"])

    _git(repo, ["checkout", "main"])
    spaced.write_text("hello-main\n", encoding="utf-8")
    _git(repo, ["add", "my notes.txt"])
    _git(repo, ["commit", "-m", "main edits spaced file"])

    assert _git(repo, ["merge", "--no-ff", "feature"], check=False).returncode != 0
    spaced.write_text("hello-resolved\n", encoding="utf-8")
    _git(repo, ["add", "my notes.txt"])
    _git(repo, ["commit", "-m", "resolve spaced conflict"])

    result = cns_merge_audit.audit_merge_commit(repo, "HEAD")
    assert result["ok"] is True
    assert result["status"] == "clean"
    assert result["is_clean_resolution"] is True
    assert result["conflicted_paths"] == ["my notes.txt"]
    assert result["outside_conflict_paths"] == []


def test_single_parent_and_root_not_a_merge(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    root_sha = _head_sha(repo)

    (repo / "alpha.txt").write_text("updated\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt"])
    _git(repo, ["commit", "-m", "second commit"])
    second_sha = _head_sha(repo)

    res_single = cns_merge_audit.audit_merge_commit(repo, second_sha)
    assert res_single["ok"] is True
    assert res_single["status"] == "not_a_merge"
    assert res_single["is_clean_resolution"] is True
    assert res_single["parents"] == [root_sha]
    assert "SKIPPED" in cns_merge_audit.format_merge_audit_summary(res_single)

    res_root = cns_merge_audit.audit_merge_commit(repo, root_sha)
    assert res_root["ok"] is True
    assert res_root["status"] == "not_a_merge"
    assert res_root["is_clean_resolution"] is True
    assert res_root["parents"] == []

    buf = io.StringIO()
    assert cns_merge_audit.run_merge_audit_cli(repo, second_sha, strict=True, stream=buf) == 0


def test_audit_merge_range_mixed_and_empty(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    base_sha = _head_sha(repo)

    # Empty merge range check.
    (repo / "note.txt").write_text("linear\n", encoding="utf-8")
    _git(repo, ["add", "note.txt"])
    _git(repo, ["commit", "-m", "linear commit"])
    linear_sha = _head_sha(repo)
    empty_res = cns_merge_audit.audit_merge_range(repo, f"{base_sha}..{linear_sha}")
    assert empty_res["ok"] is True
    assert empty_res["status"] == "no_merges"
    assert empty_res["is_clean_resolution"] is True
    assert empty_res["merge_count"] == 0
    assert "0 merges" in cns_merge_audit.format_merge_audit_summary(empty_res)

    # Merge 1: clean merge.
    _git(repo, ["checkout", "-b", "clean-br"])
    (repo / "c1.txt").write_text("clean\n", encoding="utf-8")
    _git(repo, ["add", "c1.txt"])
    _git(repo, ["commit", "-m", "clean-br"])
    _git(repo, ["checkout", "main"])
    _git(repo, ["merge", "--no-ff", "clean-br", "-m", "merge clean-br"])
    after_clean_sha = _head_sha(repo)

    clean_range = cns_merge_audit.audit_merge_range(repo, f"{base_sha}..{after_clean_sha}")
    assert clean_range["ok"] is True
    assert clean_range["status"] == "clean"
    assert clean_range["is_clean_resolution"] is True
    assert clean_range["merge_count"] == 1
    assert clean_range["clean_count"] == 1
    assert clean_range["flagged_count"] == 0

    # Merge 2: evil merge.
    _git(repo, ["checkout", "-b", "evil-br"])
    (repo / "e1.txt").write_text("evil-src\n", encoding="utf-8")
    _git(repo, ["add", "e1.txt"])
    _git(repo, ["commit", "-m", "evil-br"])
    _git(repo, ["checkout", "main"])
    _git(repo, ["merge", "--no-commit", "--no-ff", "evil-br"])
    (repo / "beta.txt").write_text("b1\nb2-tampered\nb3\n", encoding="utf-8")
    _git(repo, ["add", "beta.txt"])
    _git(repo, ["commit", "-m", "merge evil-br"])

    mixed_range = cns_merge_audit.audit_merge_range(repo, f"{base_sha}..HEAD")
    assert mixed_range["ok"] is True
    assert mixed_range["status"] == "outside_conflict"
    assert mixed_range["is_clean_resolution"] is False
    assert mixed_range["merge_count"] == 2
    assert mixed_range["clean_count"] == 1
    assert mixed_range["flagged_count"] == 1
    assert mixed_range["outside_conflict_paths"] == ["beta.txt"]
    assert "1/2 merges flagged" in cns_merge_audit.format_merge_audit_summary(mixed_range)

    buf = io.StringIO()
    assert cns_merge_audit.run_merge_audit_cli(repo, f"{base_sha}..HEAD", strict=True, stream=buf) == 1
    assert "beta.txt" in buf.getvalue()


def test_older_git_version_guard_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _init_repo(tmp_path)
    real_run = subprocess.run

    def fake_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and len(cmd) >= 2 and cmd[0] == "git" and cmd[1] == "--version":
            return subprocess.CompletedProcess(
                cmd, returncode=0, stdout="git version 2.37.3\n", stderr=""
            )
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(cns_merge_audit.subprocess, "run", fake_run)

    ver = cns_merge_audit.check_git_merge_tree_supported(repo)
    assert ver["supported"] is False
    assert ver["status"] == "git_version_unsupported"
    assert "2.37.3" in ver["diagnostic"]
    assert "2.38" in ver["diagnostic"]

    res = cns_merge_audit.audit_merge_commit(repo, "HEAD")
    assert res["ok"] is False
    assert res["status"] == "git_version_unsupported"
    assert res["is_clean_resolution"] is False
    assert "UNSUPPORTED" in cns_merge_audit.format_merge_audit_summary(res)

    range_res = cns_merge_audit.audit_merge_range(repo, "HEAD~1..HEAD")
    assert range_res["ok"] is False
    assert range_res["status"] == "git_version_unsupported"

    buf = io.StringIO()
    assert cns_merge_audit.run_merge_audit_cli(repo, "HEAD", strict=False, stream=buf) == 2
    assert "git_version_unsupported" in buf.getvalue()


def test_merge_tree_exit_129_fails_closed_as_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, ["checkout", "-b", "feature"])
    (repo / "alpha.txt").write_text("f\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt"])
    _git(repo, ["commit", "-m", "feat"])
    _git(repo, ["checkout", "main"])
    (repo / "beta.txt").write_text("m\n", encoding="utf-8")
    _git(repo, ["add", "beta.txt"])
    _git(repo, ["commit", "-m", "main"])
    _git(repo, ["merge", "--no-ff", "feature", "-m", "merge"])

    real_run = subprocess.run

    def fake_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and len(cmd) >= 3 and cmd[0] == "git" and cmd[1] == "merge-tree" and cmd[2] == "--write-tree":
            return subprocess.CompletedProcess(
                cmd,
                returncode=129,
                stdout="",
                stderr="usage: git merge-tree <base-tree> <branch1> <branch2>",
            )
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(cns_merge_audit.subprocess, "run", fake_run)

    res = cns_merge_audit.audit_merge_commit(repo, "HEAD")
    assert res["ok"] is False
    assert res["status"] == "git_version_unsupported"
    assert res["is_clean_resolution"] is False


def test_invalid_ref_and_option_injection_rejected(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    res_flag = cns_merge_audit.audit_merge_commit(repo, "--all")
    assert res_flag["ok"] is False
    assert res_flag["status"] == "invalid_ref"

    res_missing = cns_merge_audit.audit_merge_commit(repo, "does-not-exist-ref")
    assert res_missing["ok"] is False
    assert res_missing["status"] == "invalid_ref"

    res_range_flag = cns_merge_audit.audit_merge_range(repo, "--all..HEAD")
    assert res_range_flag["ok"] is False
    assert res_range_flag["status"] == "invalid_ref"


def test_octopus_merge_fails_closed(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, ["checkout", "-b", "b1"])
    (repo / "b1.txt").write_text("one\n", encoding="utf-8")
    _git(repo, ["add", "b1.txt"])
    _git(repo, ["commit", "-m", "branch 1"])

    _git(repo, ["checkout", "main"])
    _git(repo, ["checkout", "-b", "b2"])
    (repo / "b2.txt").write_text("two\n", encoding="utf-8")
    _git(repo, ["add", "b2.txt"])
    _git(repo, ["commit", "-m", "branch 2"])

    _git(repo, ["checkout", "main"])
    _git(repo, ["merge", "--no-ff", "b1", "b2", "-m", "octopus merge"])

    res = cns_merge_audit.audit_merge_commit(repo, "HEAD")
    assert res["ok"] is False
    assert res["status"] == "unsupported_octopus_merge"
    assert res["is_clean_resolution"] is False
    assert len(res["parents"]) == 3
    assert "ERROR" in cns_merge_audit.format_merge_audit_summary(res)

    buf = io.StringIO()
    assert cns_merge_audit.run_merge_audit_cli(repo, "HEAD", strict=False, stream=buf) == 2


def test_modify_delete_conflict_clean_and_evil_delete_flagged(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, ["checkout", "-b", "feature"])
    _git(repo, ["rm", "alpha.txt"])
    _git(repo, ["commit", "-m", "delete alpha"])

    _git(repo, ["checkout", "main"])
    (repo / "alpha.txt").write_text("line1-mod\nline2\nline3\n", encoding="utf-8")
    _git(repo, ["add", "alpha.txt"])
    _git(repo, ["commit", "-m", "modify alpha"])

    assert _git(repo, ["merge", "--no-ff", "feature"], check=False).returncode != 0
    # Resolve modify/delete cleanly on alpha.txt.
    _git(repo, ["rm", "alpha.txt"])
    _git(repo, ["commit", "-m", "accept delete on alpha"])

    clean_res = cns_merge_audit.audit_merge_commit(repo, "HEAD")
    assert clean_res["ok"] is True
    assert clean_res["status"] == "clean"
    assert clean_res["is_clean_resolution"] is True
    assert clean_res["had_conflicts"] is True
    assert clean_res["conflicted_paths"] == ["alpha.txt"]
    assert clean_res["outside_conflict_paths"] == []

    # Now amend isn't needed — make a second merge that deletes beta.txt silently outside conflict.
    _git(repo, ["checkout", "-b", "side"])
    (repo / "side.txt").write_text("side\n", encoding="utf-8")
    _git(repo, ["add", "side.txt"])
    _git(repo, ["commit", "-m", "add side"])
    _git(repo, ["checkout", "main"])
    _git(repo, ["merge", "--no-commit", "--no-ff", "side"])
    _git(repo, ["rm", "beta.txt"])
    _git(repo, ["commit", "-m", "sneaky delete beta"])

    evil_res = cns_merge_audit.audit_merge_commit(repo, "HEAD")
    assert evil_res["ok"] is True
    assert evil_res["status"] == "outside_conflict"
    assert evil_res["outside_conflict_paths"] == ["beta.txt"]
    assert evil_res["diffstat"]["files"][0]["status"] == "D"
    assert evil_res["diffstat"]["files"][0]["deletions"] == 3


def test_format_summary_sanitizes_terminal_escapes() -> None:
    malicious = {
        "status": "outside_conflict",
        "commit_sha": "deadbeef" * 5,
        "outside_conflict_paths": ["safe\x1b]52;c;ZXZpbA==\x07\u202efile.py"],
        "diffstat": {
            "files": [
                {
                    "path": "safe\x1b]52;c;ZXZpbA==\x07\u202efile.py",
                    "summary": "+1/-0\x1b[31m",
                }
            ]
        },
    }
    summary = cns_merge_audit.format_merge_audit_summary(malicious)
    assert "\x1b" not in summary
    assert "\x07" not in summary
    assert "\u202e" not in summary
    assert "safefile.py" in summary


def test_pr_proof_merge_audit_hook_and_merge_confidence(tmp_path: Path) -> None:
    import cns_proof

    repo = _init_repo(tmp_path)
    base_sha = _git(repo, ["rev-parse", "HEAD"]).stdout.strip()
    _git(repo, ["checkout", "-b", "feat"])
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, ["add", "feat.txt"])
    _git(repo, ["commit", "-m", "feat"])
    _git(repo, ["checkout", "main"])
    _git(repo, ["merge", "--no-commit", "--no-ff", "feat"])
    (repo / "beta.txt").write_text("evil\n", encoding="utf-8")
    _git(repo, ["add", "beta.txt"])
    _git(repo, ["commit", "-m", "evil merge"])
    head_sha = _git(repo, ["rev-parse", "HEAD"]).stdout.strip()

    res = cns_proof.run_pr_proof_check(
        repo,
        base=base_sha,
        head=head_sha,
        allow_unlinked_prs=True,
        audit_merges=True,
    )
    assert "merge_audit" in res
    assert res["merge_audit"]["ok"] is True
    assert res["merge_audit"]["outside_conflict_paths"] == ["beta.txt"]
    assert res["merge_confidence"]["level"] in ("MEDIUM", "LOW")
    assert any("outside-conflict" in r for r in res["merge_confidence"]["reasons"])
    assert "Merge Resolution Audit:" in res["markdown"]
    assert "beta.txt" in res["markdown"]

    # Clean merge_audit produces no merge-resolution warning
    clean_mc = cns_proof.compute_merge_confidence(
        {
            "verdict": "pass_verified",
            "passed": True,
            "cards": [],
            "blast_radius": {"total_files": 1, "in_scope": ["a.py"]},
            "cross_model": {"distinct": True, "required": False},
            "merge_audit": {
                "ok": True,
                "status": "clean",
                "is_clean_resolution": True,
                "outside_conflict_paths": [],
            },
        }
    )
    assert clean_mc["level"] == "HIGH"


