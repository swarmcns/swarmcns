# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Pure-stdlib ``outside_conflict`` merge-resolution audit engine for SwarmCNS.

Uses ``git merge-tree --write-tree --name-only -z <p1> <p2>`` (Git >= 2.38) to
detect files and hunks modified during a merge commit outside its automatic
merge conflicts — catching evil merges and silent conflict-resolver scope creep
without mutating the working tree, index, or refs.

Guarantees:
  - Pure Python 3.9+ stdlib only (zero third-party deps, zero network imports,
    zero ``shell=True``, zero raw file IO calls).
  - Fails closed with ``git_version_unsupported`` when Git < 2.38 or when
    ``git merge-tree --write-tree`` is unavailable.
  - Returns clean ``not_a_merge`` status for single-parent (or root) commits.
  - Rejects unsafe revision/range strings and passes ``--`` before pathspecs.
  - Sanitizes terminal escape/control/BiDi characters in formatted summaries.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

MIN_GIT_VERSION: tuple[int, int] = (2, 38)
MIN_GIT_VERSION_STR: str = "2.38"
_GIT_TIMEOUT_SECONDS: int = 30
MAX_HUNK_FILES: int = 50
MAX_HUNKS_PER_FILE: int = 20
MAX_RANGE_COMMITS: int = 500
MAX_SUMMARY_PATHS: int = 5

_GIT_VERSION_RE = re.compile(r"\bgit version\s+(\d+)\.(\d+)(?:\.(\d+))?", re.IGNORECASE)
_HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
_UNSAFE_REV_RE = re.compile(r"[\x00-\x20\x7f]")
_HUNK_HEADER_RE = re.compile(
    r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@(.*)$"
)
_ANSI_ESC_RE = re.compile(
    r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])"
)
_CTRL_BIDI_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)


def _sanitize_text(value: str) -> str:
    """Strip ANSI escapes, C0/C1 control chars, and Unicode BiDi overrides."""
    cleaned = _ANSI_ESC_RE.sub("", str(value))
    return _CTRL_BIDI_RE.sub("", cleaned)


def _git_env() -> dict[str, str]:
    """Return a locale-stable, non-interactive environment for Git commands."""
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    return env


def _run_git(
    repo_root: Path | None,
    args: Sequence[str],
    *,
    timeout: int = _GIT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    """Execute a read-only Git subprocess with safe defaults."""
    cmd = ["git", *args]
    cwd = str(repo_root) if repo_root is not None else None
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=_git_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _validate_rev(rev: str, *, label: str = "revision") -> tuple[str, str | None]:
    """Validate a Git revision or range string against option injection."""
    raw = str(rev or "").strip()
    if not raw:
        return "", f"empty {label}"
    if raw.startswith("-"):
        return "", f"invalid {label}: must not start with '-'"
    if _UNSAFE_REV_RE.search(raw):
        return "", f"invalid {label}: contains control characters or whitespace"
    return raw, None


def _parse_git_version(output: str) -> tuple[int, int, int] | None:
    """Extract (major, minor, patch) from ``git --version`` stdout."""
    match = _GIT_VERSION_RE.search(output or "")
    if not match:
        return None
    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3) or "0")
    return (major, minor, patch)


def _is_merge_tree_unsupported_stderr(returncode: int, stderr: str) -> bool:
    """Detect older Git rejecting ``merge-tree --write-tree``."""
    low = (stderr or "").lower()
    return (
        returncode == 129
        or "usage: git merge-tree" in low
        or "unknown option" in low
        or "unrecognized" in low
    )


def _error_result(
    *,
    status: str,
    commit_sha: str = "",
    diagnostic: str,
    parents: list[str] | None = None,
    git_version: str = "",
) -> dict[str, Any]:
    return {
        "status": status,
        "ok": False,
        "is_clean_resolution": False,
        "commit_sha": commit_sha,
        "parents": list(parents or []),
        "had_conflicts": False,
        "auto_tree": "",
        "conflicted_paths": [],
        "changed_vs_auto": [],
        "outside_conflict_paths": [],
        "diffstat": {
            "total_files": 0,
            "total_insertions": 0,
            "total_deletions": 0,
            "summary": "",
            "files": [],
        },
        "git_version": git_version,
        "diagnostic": diagnostic,
        "error": diagnostic,
    }


def _range_error_result(
    *,
    status: str,
    rev_range: str,
    diagnostic: str,
    git_version: str = "",
) -> dict[str, Any]:
    return {
        "status": status,
        "ok": False,
        "is_clean_resolution": False,
        "rev_range": rev_range,
        "merge_count": 0,
        "clean_count": 0,
        "flagged_count": 0,
        "error_count": 1,
        "outside_conflict_paths": [],
        "total_outside_conflict_files": 0,
        "truncated": False,
        "results": [],
        "git_version": git_version,
        "diagnostic": diagnostic,
        "error": diagnostic,
    }


def check_git_merge_tree_supported(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Verify local Git is >= 2.38 for ``git merge-tree --write-tree``.

    Fails closed with ``status="git_version_unsupported"`` when Git is missing,
    older than 2.38, or emits an unparseable version string.
    """
    cwd: Path | None = None
    if repo_root is not None:
        candidate = Path(repo_root).expanduser().resolve()
        if candidate.is_dir():
            cwd = candidate

    try:
        proc = _run_git(cwd, ["--version"])
    except (OSError, subprocess.SubprocessError) as exc:
        diag = f"git_version_unsupported: unable to invoke git ({exc})"
        return {
            "supported": False,
            "status": "git_version_unsupported",
            "version": None,
            "version_str": "",
            "version_raw": "",
            "min_required": MIN_GIT_VERSION_STR,
            "diagnostic": diag,
        }

    raw = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode != 0:
        diag = f"git_version_unsupported: git --version exited {proc.returncode}: {raw}"
        return {
            "supported": False,
            "status": "git_version_unsupported",
            "version": None,
            "version_str": "",
            "version_raw": raw,
            "min_required": MIN_GIT_VERSION_STR,
            "diagnostic": diag,
        }

    parsed = _parse_git_version(raw)
    if parsed is None:
        diag = f"git_version_unsupported: could not parse git version from '{raw}'"
        return {
            "supported": False,
            "status": "git_version_unsupported",
            "version": None,
            "version_str": "",
            "version_raw": raw,
            "min_required": MIN_GIT_VERSION_STR,
            "diagnostic": diag,
        }

    version_str = f"{parsed[0]}.{parsed[1]}.{parsed[2]}"
    if (parsed[0], parsed[1]) < MIN_GIT_VERSION:
        diag = (
            f"git_version_unsupported: Git {version_str} is older than minimum "
            f"required {MIN_GIT_VERSION_STR} for git merge-tree --write-tree"
        )
        return {
            "supported": False,
            "status": "git_version_unsupported",
            "version": list(parsed),
            "version_str": version_str,
            "version_raw": raw,
            "min_required": MIN_GIT_VERSION_STR,
            "diagnostic": diag,
        }

    return {
        "supported": True,
        "status": "ok",
        "version": list(parsed),
        "version_str": version_str,
        "version_raw": raw,
        "min_required": MIN_GIT_VERSION_STR,
        "diagnostic": "",
    }


def _parse_merge_tree_output(stdout: str, *, had_conflicts: bool) -> tuple[str, list[str], str | None]:
    """Parse ``git merge-tree --write-tree --name-only -z`` output.

    Returns ``(auto_tree_oid, sorted_conflicted_paths, error_or_none)``.
    """
    tokens = (stdout or "").split("\0")
    if not tokens:
        return "", [], "git merge-tree produced empty output"

    auto_tree = tokens[0].strip()
    if not _HEX_OID_RE.match(auto_tree):
        # Defensive fallback if a wrapper emitted newline-separated text.
        first_line = next((ln.strip() for ln in (stdout or "").splitlines() if ln.strip()), "")
        if _HEX_OID_RE.match(first_line):
            auto_tree = first_line
            if not had_conflicts:
                return auto_tree, [], None
            raw_paths: list[str] = []
            for ln in (stdout or "").splitlines()[1:]:
                if not ln.strip():
                    break
                raw_paths.append(ln.strip())
            return auto_tree, sorted(set(raw_paths)), None
        return "", [], f"git merge-tree returned invalid tree OID: {auto_tree!r}"

    if not had_conflicts:
        return auto_tree, [], None

    conflicted: list[str] = []
    for tok in tokens[1:]:
        if tok == "":
            break
        conflicted.append(tok)
    return auto_tree, sorted(set(conflicted)), None


def _parse_name_status_z(stdout: str) -> dict[str, str]:
    """Parse ``git diff --no-renames --name-status -z`` into ``{path: status}``."""
    result: dict[str, str] = {}
    tokens = (stdout or "").split("\0")
    idx = 0
    while idx + 1 < len(tokens):
        status_tok = tokens[idx]
        path_tok = tokens[idx + 1]
        idx += 2
        if not status_tok or not path_tok:
            continue
        result[path_tok] = status_tok[:1]
    return result


def _parse_numstat_z(stdout: str) -> dict[str, tuple[int, int, bool]]:
    """Parse ``git diff --no-renames --numstat -z`` into ``{path: (ins, dels, is_binary)}``."""
    result: dict[str, tuple[int, int, bool]] = {}
    for entry in (stdout or "").split("\0"):
        if not entry:
            continue
        parts = entry.split("\t", 2)
        if len(parts) != 3:
            continue
        add_s, del_s, path = parts
        if add_s == "-" or del_s == "-":
            result[path] = (0, 0, True)
        else:
            try:
                ins = max(0, int(add_s))
                dels = max(0, int(del_s))
            except ValueError:
                ins, dels = 0, 0
            result[path] = (ins, dels, False)
    return result


def _collect_file_hunks(
    root: Path,
    auto_tree: str,
    commit_sha: str,
    path: str,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Collect compact hunk summaries for one path between ``auto_tree`` and ``commit_sha``."""
    try:
        proc = _run_git(
            root,
            [
                "-c",
                "core.quotepath=false",
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--no-renames",
                "-U0",
                auto_tree,
                commit_sha,
                "--",
                path,
            ],
        )
    except (OSError, subprocess.SubprocessError):
        return [], 0, False

    if proc.returncode != 0:
        return [], 0, False

    hunks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    total_hunks = 0
    truncated = False

    for line in (proc.stdout or "").splitlines():
        match = _HUNK_HEADER_RE.match(line)
        if match:
            total_hunks += 1
            if len(hunks) >= MAX_HUNKS_PER_FILE:
                current = None
                truncated = True
                continue
            old_start = int(match.group(1))
            old_count = int(match.group(2)) if match.group(2) is not None else 1
            new_start = int(match.group(3))
            new_count = int(match.group(4)) if match.group(4) is not None else 1
            context = match.group(5).strip()
            current = {
                "header": line,
                "old_start": old_start,
                "old_count": old_count,
                "new_start": new_start,
                "new_count": new_count,
                "added": 0,
                "removed": 0,
                "context": context,
            }
            hunks.append(current)
            continue

        if current is not None:
            if line.startswith("+"):
                current["added"] += 1
            elif line.startswith("-"):
                current["removed"] += 1

    return hunks, total_hunks, truncated


def _build_outside_conflict_diffstat(
    root: Path,
    auto_tree: str,
    commit_sha: str,
    outside_paths: list[str],
    status_map: dict[str, str],
) -> dict[str, Any]:
    """Compute per-file diffstat and hunk summaries for ``outside_conflict_paths``."""
    if not outside_paths:
        return {
            "total_files": 0,
            "total_insertions": 0,
            "total_deletions": 0,
            "summary": "",
            "files": [],
        }

    numstat_map: dict[str, tuple[int, int, bool]] = {}
    # Chunk pathspecs to avoid ARG_MAX on unusually large merges.
    chunk_size = 100
    for start in range(0, len(outside_paths), chunk_size):
        chunk = outside_paths[start : start + chunk_size]
        try:
            proc = _run_git(
                root,
                [
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-color",
                    "--no-renames",
                    "--numstat",
                    "-z",
                    auto_tree,
                    commit_sha,
                    "--",
                    *chunk,
                ],
            )
            if proc.returncode == 0:
                numstat_map.update(_parse_numstat_z(proc.stdout))
        except (OSError, subprocess.SubprocessError):
            pass

    files: list[dict[str, Any]] = []
    total_ins = 0
    total_dels = 0
    for idx, path in enumerate(outside_paths):
        ins, dels, is_binary = numstat_map.get(path, (0, 0, False))
        total_ins += ins
        total_dels += dels
        file_status = status_map.get(path, "M")
        if is_binary:
            summary = "binary"
            hunks: list[dict[str, Any]] = []
            hunk_count = 0
            hunks_truncated = False
        elif idx < MAX_HUNK_FILES:
            hunks, hunk_count, hunks_truncated = _collect_file_hunks(
                root, auto_tree, commit_sha, path
            )
            if ins == 0 and dels == 0 and hunk_count == 0 and file_status == "M":
                summary = "mode/meta"
            else:
                summary = f"+{ins}/-{dels}"
        else:
            hunks = []
            hunk_count = 0
            hunks_truncated = True
            summary = f"+{ins}/-{dels}"

        files.append(
            {
                "path": path,
                "status": file_status,
                "insertions": ins,
                "deletions": dels,
                "binary": is_binary,
                "summary": summary,
                "hunks": hunks,
                "hunk_count": hunk_count,
                "hunks_truncated": hunks_truncated,
            }
        )

    noun = "file" if len(outside_paths) == 1 else "files"
    overall = f"{len(outside_paths)} {noun} changed, +{total_ins}/-{total_dels}"
    return {
        "total_files": len(outside_paths),
        "total_insertions": total_ins,
        "total_deletions": total_dels,
        "summary": overall,
        "files": files,
    }


def audit_merge_commit(
    repo_root: Path | str,
    commit_sha: str = "HEAD",
) -> dict[str, Any]:
    """Audit a single merge commit for edits outside automatic merge conflicts.

    For single-parent (or root) commits, returns ``status="not_a_merge"`` with
    ``ok=True`` and ``is_clean_resolution=True``. Fails closed with
    ``status="git_version_unsupported"`` when Git < 2.38.
    """
    root = Path(repo_root).expanduser().resolve()
    ver = check_git_merge_tree_supported(root)
    git_version = str(ver.get("version_str") or "")
    if not ver["supported"]:
        return _error_result(
            status="git_version_unsupported",
            commit_sha=str(commit_sha or ""),
            diagnostic=str(ver["diagnostic"]),
            git_version=git_version,
        )

    safe_rev, rev_err = _validate_rev(commit_sha, label="commit")
    if rev_err:
        return _error_result(
            status="invalid_ref",
            commit_sha=str(commit_sha or ""),
            diagnostic=rev_err,
            git_version=git_version,
        )

    if not root.is_dir():
        return _error_result(
            status="error",
            commit_sha=safe_rev,
            diagnostic=f"repository path is not a directory: {root}",
            git_version=git_version,
        )

    try:
        resolve_proc = _run_git(
            root, ["rev-parse", "--verify", "--quiet", f"{safe_rev}^{{commit}}"]
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return _error_result(
            status="error",
            commit_sha=safe_rev,
            diagnostic=f"failed to resolve commit '{safe_rev}': {exc}",
            git_version=git_version,
        )

    full_sha = (resolve_proc.stdout or "").strip()
    if resolve_proc.returncode != 0 or not _HEX_OID_RE.match(full_sha):
        stderr = (resolve_proc.stderr or "").strip()
        detail = f": {stderr}" if stderr else ""
        return _error_result(
            status="invalid_ref",
            commit_sha=safe_rev,
            diagnostic=f"could not resolve commit '{safe_rev}'{detail}",
            git_version=git_version,
        )

    try:
        parents_proc = _run_git(root, ["rev-list", "--parents", "-n", "1", full_sha])
    except (OSError, subprocess.SubprocessError) as exc:
        return _error_result(
            status="error",
            commit_sha=full_sha,
            diagnostic=f"failed to inspect parents for {full_sha}: {exc}",
            git_version=git_version,
        )

    if parents_proc.returncode != 0:
        return _error_result(
            status="error",
            commit_sha=full_sha,
            diagnostic=f"git rev-list --parents failed: {(parents_proc.stderr or '').strip()}",
            git_version=git_version,
        )

    fields = (parents_proc.stdout or "").strip().split()
    if not fields:
        return _error_result(
            status="error",
            commit_sha=full_sha,
            diagnostic=f"git rev-list --parents returned empty output for {full_sha}",
            git_version=git_version,
        )
    parents = fields[1:]

    if len(parents) < 2:
        parent_label = "0 parents (root commit)" if not parents else "1 parent"
        return {
            "status": "not_a_merge",
            "ok": True,
            "is_clean_resolution": True,
            "commit_sha": full_sha,
            "parents": parents,
            "had_conflicts": False,
            "auto_tree": "",
            "conflicted_paths": [],
            "changed_vs_auto": [],
            "outside_conflict_paths": [],
            "diffstat": {
                "total_files": 0,
                "total_insertions": 0,
                "total_deletions": 0,
                "summary": "",
                "files": [],
            },
            "git_version": git_version,
            "diagnostic": f"commit has {parent_label}; not a merge commit",
            "error": "",
        }

    if len(parents) > 2:
        return _error_result(
            status="unsupported_octopus_merge",
            commit_sha=full_sha,
            parents=parents,
            diagnostic=(
                f"octopus merge with {len(parents)} parents is not supported by "
                "pairwise git merge-tree --write-tree"
            ),
            git_version=git_version,
        )

    p1, p2 = parents[0], parents[1]
    try:
        mt_proc = _run_git(root, ["merge-tree", "--write-tree", "--name-only", "-z", p1, p2])
    except (OSError, subprocess.SubprocessError) as exc:
        return _error_result(
            status="error",
            commit_sha=full_sha,
            parents=parents,
            diagnostic=f"git merge-tree failed: {exc}",
            git_version=git_version,
        )

    if mt_proc.returncode not in (0, 1):
        stderr = (mt_proc.stderr or "").strip()
        if _is_merge_tree_unsupported_stderr(mt_proc.returncode, stderr):
            return _error_result(
                status="git_version_unsupported",
                commit_sha=full_sha,
                parents=parents,
                diagnostic=(
                    f"git_version_unsupported: git merge-tree --write-tree rejected "
                    f"(exit {mt_proc.returncode}): {stderr}"
                ),
                git_version=git_version,
            )
        return _error_result(
            status="error",
            commit_sha=full_sha,
            parents=parents,
            diagnostic=f"git merge-tree exited {mt_proc.returncode}: {stderr}",
            git_version=git_version,
        )

    had_conflicts = mt_proc.returncode == 1
    auto_tree, conflicted_paths, parse_err = _parse_merge_tree_output(
        mt_proc.stdout, had_conflicts=had_conflicts
    )
    if parse_err:
        return _error_result(
            status="error",
            commit_sha=full_sha,
            parents=parents,
            diagnostic=parse_err,
            git_version=git_version,
        )

    try:
        diff_proc = _run_git(
            root,
            [
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--no-renames",
                "--name-status",
                "-z",
                auto_tree,
                full_sha,
                "--",
            ],
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return _error_result(
            status="error",
            commit_sha=full_sha,
            parents=parents,
            diagnostic=f"git diff against auto-merge tree failed: {exc}",
            git_version=git_version,
        )

    if diff_proc.returncode != 0:
        return _error_result(
            status="error",
            commit_sha=full_sha,
            parents=parents,
            diagnostic=f"git diff exited {diff_proc.returncode}: {(diff_proc.stderr or '').strip()}",
            git_version=git_version,
        )

    status_map = _parse_name_status_z(diff_proc.stdout)
    changed_vs_auto = sorted(status_map.keys())
    conflict_set = set(conflicted_paths)
    outside_conflict_paths = sorted(p for p in changed_vs_auto if p not in conflict_set)
    is_clean = len(outside_conflict_paths) == 0

    diffstat = _build_outside_conflict_diffstat(
        root, auto_tree, full_sha, outside_conflict_paths, status_map
    )

    if is_clean:
        status = "clean"
        if had_conflicts:
            diagnostic = (
                f"conflicts in {len(conflicted_paths)} file(s) resolved cleanly; "
                "0 outside-conflict edits"
            )
        else:
            diagnostic = "clean auto-merge; 0 outside-conflict edits"
    else:
        status = "outside_conflict"
        diagnostic = (
            f"{len(outside_conflict_paths)} file(s) modified outside automatic merge conflicts"
        )

    return {
        "status": status,
        "ok": True,
        "is_clean_resolution": is_clean,
        "commit_sha": full_sha,
        "parents": parents,
        "had_conflicts": had_conflicts,
        "auto_tree": auto_tree,
        "conflicted_paths": conflicted_paths,
        "changed_vs_auto": changed_vs_auto,
        "outside_conflict_paths": outside_conflict_paths,
        "diffstat": diffstat,
        "git_version": git_version,
        "diagnostic": diagnostic,
        "error": "",
    }


def resolve_max_range_commits(repo_root: Path | str | None = None) -> int:
    """Resolve ``merge_audit.max_range_commits`` from repo config (fallback ``MAX_RANGE_COMMITS``)."""
    try:
        if __package__:
            from . import cns_config
        else:  # pragma: no cover - direct framework/ import path
            import cns_config  # type: ignore[no-redef]
        cfg = cns_config.load_repo_config(repo_root=Path(repo_root).expanduser().resolve() if repo_root else None)
        ma_cfg = cns_config.load_merge_audit_config(cfg)
        val = ma_cfg.get("max_range_commits")
        if isinstance(val, int) and not isinstance(val, bool) and val >= 1:
            return val
    except Exception:  # noqa: BLE001
        pass
    return MAX_RANGE_COMMITS


def audit_merge_range(
    repo_root: Path | str,
    rev_range: str,
    *,
    max_commits: int | None = None,
) -> dict[str, Any]:
    """Scan all merge commits in ``git rev-list --merges <rev_range>``."""
    root = Path(repo_root).expanduser().resolve()
    eff_max_commits = (
        max(1, int(max_commits))
        if max_commits is not None
        else resolve_max_range_commits(root)
    )
    ver = check_git_merge_tree_supported(root)
    git_version = str(ver.get("version_str") or "")
    if not ver["supported"]:
        return _range_error_result(
            status="git_version_unsupported",
            rev_range=str(rev_range or ""),
            diagnostic=str(ver["diagnostic"]),
            git_version=git_version,
        )

    safe_range, range_err = _validate_rev(rev_range, label="revision range")
    if range_err:
        return _range_error_result(
            status="invalid_ref",
            rev_range=str(rev_range or ""),
            diagnostic=range_err,
            git_version=git_version,
        )

    if not root.is_dir():
        return _range_error_result(
            status="error",
            rev_range=safe_range,
            diagnostic=f"repository path is not a directory: {root}",
            git_version=git_version,
        )

    try:
        proc = _run_git(root, ["rev-list", "--merges", safe_range])
    except (OSError, subprocess.SubprocessError) as exc:
        return _range_error_result(
            status="error",
            rev_range=safe_range,
            diagnostic=f"git rev-list --merges failed: {exc}",
            git_version=git_version,
        )

    if proc.returncode != 0:
        return _range_error_result(
            status="invalid_ref",
            rev_range=safe_range,
            diagnostic=(
                f"git rev-list --merges '{safe_range}' exited {proc.returncode}: "
                f"{(proc.stderr or '').strip()}"
            ),
            git_version=git_version,
        )

    shas = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    cap = eff_max_commits
    truncated = len(shas) > cap
    selected_shas = shas[:cap]

    results: list[dict[str, Any]] = []
    clean_count = 0
    flagged_count = 0
    error_count = 0
    outside_union: set[str] = set()

    for sha in selected_shas:
        item = audit_merge_commit(root, sha)
        results.append(item)
        if not item.get("ok"):
            error_count += 1
        elif item.get("is_clean_resolution"):
            clean_count += 1
        else:
            flagged_count += 1
            outside_union.update(item.get("outside_conflict_paths") or [])

    outside_paths = sorted(outside_union)
    overall_ok = error_count == 0
    overall_clean = overall_ok and flagged_count == 0 and not truncated

    if error_count > 0:
        status = "error"
        diagnostic = f"{error_count} of {len(selected_shas)} merge commit(s) could not be audited"
    elif not selected_shas:
        status = "no_merges"
        diagnostic = f"0 merge commits found in range {safe_range}"
    elif flagged_count > 0:
        status = "outside_conflict"
        diagnostic = (
            f"{flagged_count}/{len(selected_shas)} merge commit(s) modified "
            f"{len(outside_paths)} file(s) outside automatic merge conflicts"
        )
    elif truncated:
        status = "truncated"
        diagnostic = (
            f"range contained {len(shas)} merge commits; audited first {len(selected_shas)}"
        )
    else:
        status = "clean"
        diagnostic = f"{len(selected_shas)} merge commit(s) audited; 0 outside-conflict edits"

    return {
        "status": status,
        "ok": overall_ok,
        "is_clean_resolution": overall_clean,
        "rev_range": safe_range,
        "merge_count": len(selected_shas),
        "total_merges_found": len(shas),
        "clean_count": clean_count,
        "flagged_count": flagged_count,
        "error_count": error_count,
        "outside_conflict_paths": outside_paths,
        "total_outside_conflict_files": len(outside_paths),
        "truncated": truncated,
        "results": results,
        "git_version": git_version,
        "diagnostic": diagnostic,
        "error": diagnostic if not overall_ok else "",
    }


def _short_sha(sha: str) -> str:
    return _sanitize_text(sha)[:8] if sha else "unknown"


def _format_path_list(paths: Sequence[str], diffstat_files: Sequence[dict[str, Any]] | None = None) -> str:
    if not paths:
        return ""
    summary_by_path: dict[str, str] = {}
    if diffstat_files:
        for entry in diffstat_files:
            p = entry.get("path")
            s = entry.get("summary")
            if p and s:
                summary_by_path[str(p)] = str(s)

    shown: list[str] = []
    for p in paths[:MAX_SUMMARY_PATHS]:
        safe_p = _sanitize_text(p)
        stat_s = summary_by_path.get(p)
        if stat_s:
            shown.append(f"{safe_p} ({_sanitize_text(stat_s)})")
        else:
            shown.append(safe_p)
    remainder = len(paths) - len(shown)
    if remainder > 0:
        shown.append(f"+{remainder} more")
    return ", ".join(shown)


def format_merge_audit_summary(result: dict[str, Any]) -> str:
    """Format a single-commit or range audit result as a concise summary line."""
    status = str(result.get("status") or "error")
    is_range = "rev_range" in result

    if status == "git_version_unsupported":
        diag = _sanitize_text(str(result.get("diagnostic") or "git_version_unsupported"))
        return f"Merge Resolution Audit: UNSUPPORTED ({diag})"

    if is_range:
        rev_range = _sanitize_text(str(result.get("rev_range") or ""))
        merge_count = int(result.get("merge_count") or 0)
        flagged_count = int(result.get("flagged_count") or 0)
        error_count = int(result.get("error_count") or 0)
        outside = list(result.get("outside_conflict_paths") or [])
        if status == "no_merges":
            return f"Merge Resolution Audit: CLEAN (0 merges in range {rev_range})"
        if status == "clean":
            return (
                f"Merge Resolution Audit: CLEAN ({merge_count} merges checked, "
                "0 outside-conflict files)"
            )
        if status == "outside_conflict":
            listed = _format_path_list(outside)
            noun = "file" if len(outside) == 1 else "files"
            return (
                f"Merge Resolution Audit: FLAGGED ({flagged_count}/{merge_count} merges "
                f"flagged — {len(outside)} outside-conflict {noun}: {listed})"
            )
        if status == "truncated":
            return (
                f"Merge Resolution Audit: INCOMPLETE (audited {merge_count} of "
                f"{int(result.get('total_merges_found') or merge_count)} merges in {rev_range})"
            )
        diag = _sanitize_text(str(result.get("diagnostic") or f"{error_count} audit error(s)"))
        return f"Merge Resolution Audit: ERROR ({diag})"

    sha = _short_sha(str(result.get("commit_sha") or ""))
    if status == "not_a_merge":
        parent_count = len(result.get("parents") or [])
        noun = "parent" if parent_count == 1 else "parents"
        return f"Merge Resolution Audit: SKIPPED ({sha} is not a merge commit; {parent_count} {noun})"
    if status == "clean":
        if result.get("had_conflicts"):
            n_conf = len(result.get("conflicted_paths") or [])
            noun = "file" if n_conf == 1 else "files"
            return (
                f"Merge Resolution Audit: CLEAN ({sha} — 0 outside-conflict files; "
                f"{n_conf} conflicted {noun} resolved cleanly)"
            )
        return f"Merge Resolution Audit: CLEAN ({sha} — 0 outside-conflict files, no conflicts)"
    if status == "outside_conflict":
        outside = list(result.get("outside_conflict_paths") or [])
        ds_files = list((result.get("diffstat") or {}).get("files") or [])
        listed = _format_path_list(outside, ds_files)
        noun = "file" if len(outside) == 1 else "files"
        return (
            f"Merge Resolution Audit: FLAGGED ({sha} — {len(outside)} outside-conflict "
            f"{noun}: {listed})"
        )
    diag = _sanitize_text(str(result.get("diagnostic") or status))
    return f"Merge Resolution Audit: ERROR ({sha} — {diag})"


def run_merge_audit_cli(
    repo_root: Path | str,
    target: str | None = "HEAD",
    strict: bool = False,
    as_json: bool = False,
    *,
    stream: TextIO | None = None,
) -> int:
    """CLI entrypoint helper for ``cns merge-audit [<commit_or_range>] [--strict] [--json]``.

    Exit codes:
      - ``0``: clean resolution, non-merge skip, empty range, or flagged without ``strict=True``.
      - ``1``: ``strict=True`` and at least one ``outside_conflict`` edit (or truncated range).
      - ``2``: audit error or unsupported Git version (fail-closed).
    """
    eff_target = str(target or "").strip() or "HEAD"
    if ".." in eff_target:
        result = audit_merge_range(repo_root, eff_target)
    else:
        result = audit_merge_commit(repo_root, eff_target)

    out = stream if stream is not None else sys.stdout
    if as_json:
        out.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    else:
        out.write(format_merge_audit_summary(result) + "\n")
        if result.get("status") == "outside_conflict":
            if "rev_range" in result:
                for item in result.get("results") or []:
                    if item.get("status") == "outside_conflict":
                        out.write(f"  - {format_merge_audit_summary(item)}\n")
            else:
                for entry in (result.get("diffstat") or {}).get("files") or []:
                    safe_p = _sanitize_text(str(entry.get("path") or ""))
                    safe_s = _sanitize_text(str(entry.get("summary") or ""))
                    n_hunks = int(entry.get("hunk_count") or 0)
                    h_noun = "hunk" if n_hunks == 1 else "hunks"
                    out.write(f"  - {safe_p} [{entry.get('status', 'M')}] {safe_s} ({n_hunks} {h_noun})\n")

    if not result.get("ok"):
        return 2
    if strict and not result.get("is_clean_resolution"):
        return 1
    return 0
