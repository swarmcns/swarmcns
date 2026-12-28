"""Pure-stdlib native Git worktree engine, IDE auto-discovery, and merge gate for EOS.

Pure Python 3.10+ stdlib + sibling EOS modules (``_atomic``, ``cns_diff``,
``cns_config``) only. Zero third-party dependencies, zero network imports,
zero ``shell=True``, and zero nested locks.

Capabilities:
1. Pure formalizable release gate ``evaluate_worktree_release_gate()`` (32 states
   -> 6 deterministic decisions).
2. IDE worktree auto-discovery (``git worktree list --porcelain -z``) and
   ``--git-common-dir`` primary checkout resolution handling ``.git`` files vs.
   directories, detached HEAD, active Git ops, and linked-worktree ``_eos/``
   split-brain detection.
3. Sibling worktree spawn, bind, and boundary validation unified with
   ``cns_diff.is_path_inside_worktree_boundary()``.
4. Symlink-safe ``.eos-local/worktree_env_allowlist`` bootstrapping.
5. Squash-merge-safe ``verify_branch_merged()`` supporting both Git >= 2.38
   ``merge-tree --write-tree`` and Git < 2.38 ``cherry`` / ``patch-id``
   equivalence fallbacks without mutating any working tree.
6. Non-destructive ``gc_worktrees()`` defaulting to dry-run and never using
   ``--force``.
7. Pure-stdlib commit signature verification helpers (``verify-commit --raw``)
   failing closed on unsigned/untrusted/bad commits.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows fallback
    _fcntl = None  # type: ignore[assignment]

try:
    from _atomic import atomic_write_text
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import atomic_write_text

try:
    import cns_config
    import cns_diff
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config, cns_diff


class WorktreeError(ValueError):
    """Raised when worktree path validation, spawn, bind, or allowlist copy fails."""


WORKTREE_RELEASE_GATE_DECISIONS: tuple[str, ...] = (
    "allow_no_worktree",
    "allow_clean_merged",
    "allow_accepted_override",
    "block_missing_worktree",
    "block_dirty_worktree",
    "block_unmerged_worktree",
)

WORKTREE_COW_SEED_GATE_DECISIONS: tuple[str, ...] = (
    "noop_disabled",
    "deny_untrusted_seed_config",
    "deny_active_git_op",
    "deny_unsafe_seed_path",
    "deny_symlink_escape",
    "deny_secret_or_env_path",
    "allow_cow_cloned",
    "allow_safe_copy_fallback",
    "deny_cow_unsupported_no_fallback",
)

WORKTREE_SAFETY_GATE_DECISIONS: tuple[str, ...] = (
    "deny_port_range_out_of_bounds",
    "deny_port_slot_overlap",
    "deny_symlink_escape",
    "deny_write_in_read_only_mode",
    "deny_dirty_discard_without_backup",
    "deny_active_backup_prune_unconfirmed",
    "allow_safe_operation",
)

DEFAULT_PORT_START: int = cns_config.DEFAULT_WORKTREE_PORT_START
DEFAULT_PORT_SPAN: int = cns_config.DEFAULT_WORKTREE_PORT_SPAN
MIN_WORKTREE_PORT: int = cns_config.MIN_WORKTREE_PORT
MAX_WORKTREE_PORT: int = cns_config.MAX_WORKTREE_PORT
MIN_WORKTREE_PORT_SPAN: int = cns_config.MIN_WORKTREE_PORT_SPAN
MAX_WORKTREE_PORT_SPAN: int = cns_config.MAX_WORKTREE_PORT_SPAN
WORKTREE_ENV_FILENAME: str = ".cns-worktree-env"
BACKUP_REF_PREFIX: str = "refs/cns-backups"
_BACKUP_TS_PREFIX_RE = re.compile(r"^\d{8}T\d{6}Z(?:-\d+)?-")

WORKTREE_PROVIDERS: tuple[str, ...] = (
    "antigravity",
    "claude-code",
    "cursor",
    "devin",
    "eos",
    "manual",
)

CLOSED_CARD_STATUSES: frozenset[str] = frozenset({"done", "dropped", "moved"})
DEFAULT_BRANCH_PREFIX: str = "eos"
DEFAULT_MAX_WORKTREES: int = 40
WORKTREE_LINEAGE_FILENAME: str = "worktree_lineage.json"
WORKTREE_LINEAGE_LOCK_FILENAME: str = "worktree_lineage.lock"
PRE_DECISION_REF_PREFIX: str = "refs/cns/pre-decision"
LEGACY_PRE_DECISION_REF_PREFIX: str = "refs/eos/pre-decision"
_LINEAGE_INPROC_LOCK_GUARD = threading.Lock()
_LINEAGE_INPROC_LOCKS: dict[str, threading.Lock] = {}
_LINEAGE_HELD_TLS = threading.local()
_GIT_TIMEOUT_SECONDS: float = 15.0
_MAX_PATCH_ID_LOG_COMMITS: int = 200

_FORBIDDEN_ALLOWLIST_PREFIXES: frozenset[str] = frozenset(
    {
        ".git",
        "_cns",
        ".cns-board",
        ".cns-local",
        ".cns-site",
        ".cns-chat",
        "_eos",
        ".eos-board",
        ".eos-local",
        ".eos-site",
        ".eos-chat",
        ".ssh",
        ".aws",
        ".kube",
        ".gnupg",
    }
)
_COW_SECRET_EXACT_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".htpasswd",
    }
)
_COW_SECRET_SUFFIXES: tuple[str, ...] = (".pem", ".key", ".p12")
_COW_GLOB_CHARS: tuple[str, ...] = ("*", "?", "[", "]")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_HEX_OID_RE = re.compile(r"^[0-9a-fA-F]{40,64}$")
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_GOOD_GPG_RE = re.compile(r"(?m)^\[GNUPG:\]\s*(?:GOODSIG|VALIDSIG)\b")
_BAD_GPG_RE = re.compile(r"(?m)^\[GNUPG:\]\s*(?:BADSIG|ERRSIG|REVKEYSIG|EXPKEYSIG|EXPSIG|NO_PUBKEY)\b")


def evaluate_worktree_cow_seed_gate(
    cow_opted_in: bool,
    repo_trusted_or_local_seed: bool,
    paths_lexical_safe: bool,
    no_symlink_escape: bool,
    no_secret_or_env_match: bool,
    no_active_git_op: bool,
    cow_copy_succeeded: bool,
    allow_safe_copy_fallback: bool,
) -> dict[str, Any]:
    """Pure 256-state finite gate for worktree copy-on-write seeding (Lean 4 decidable)."""
    if not bool(cow_opted_in):
        return {"decision": "noop_disabled", "allow": False}
    if not bool(repo_trusted_or_local_seed):
        return {"decision": "deny_untrusted_seed_config", "allow": False}
    if not bool(no_active_git_op):
        return {"decision": "deny_active_git_op", "allow": False}
    if not bool(paths_lexical_safe):
        return {"decision": "deny_unsafe_seed_path", "allow": False}
    if not bool(no_symlink_escape):
        return {"decision": "deny_symlink_escape", "allow": False}
    if not bool(no_secret_or_env_match):
        return {"decision": "deny_secret_or_env_path", "allow": False}
    if bool(cow_copy_succeeded):
        return {"decision": "allow_cow_cloned", "allow": True}
    if bool(allow_safe_copy_fallback):
        return {"decision": "allow_safe_copy_fallback", "allow": True}
    return {"decision": "deny_cow_unsupported_no_fallback", "allow": False}


def evaluate_worktree_release_gate(
    worktree_configured: bool,
    worktree_exists: bool,
    is_dirty: bool,
    merge_verified: bool,
    accept_worktree_override: bool,
) -> str:
    """Pure finite release gate for card worktree checks (Lean 4 decidable)."""
    if not bool(worktree_configured):
        return "allow_no_worktree"
    if bool(accept_worktree_override):
        return "allow_accepted_override"
    if not bool(worktree_exists):
        return "block_missing_worktree"
    if bool(is_dirty):
        return "block_dirty_worktree"
    if not bool(merge_verified):
        return "block_unmerged_worktree"
    return "allow_clean_merged"


def evaluate_worktree_safety_gate(
    port_range_valid: bool,
    no_port_overlap: bool,
    no_symlink_escape: bool,
    read_only_mode: bool,
    is_write_op: bool,
    is_dirty_discard: bool,
    backup_ref_verified: bool,
    is_active_backup_prune: bool,
    prune_confirmed: bool = False,
) -> dict[str, Any]:
    """Pure 512-state finite gate for worktree port, read-only, and backup safety (Lean 4 decidable)."""
    if not bool(port_range_valid):
        return {"decision": "deny_port_range_out_of_bounds", "allow": False}
    if not bool(no_port_overlap):
        return {"decision": "deny_port_slot_overlap", "allow": False}
    if not bool(no_symlink_escape):
        return {"decision": "deny_symlink_escape", "allow": False}
    if bool(read_only_mode) and bool(is_write_op):
        return {"decision": "deny_write_in_read_only_mode", "allow": False}
    if bool(is_dirty_discard) and not bool(backup_ref_verified):
        return {"decision": "deny_dirty_discard_without_backup", "allow": False}
    if bool(is_active_backup_prune) and not bool(prune_confirmed):
        return {"decision": "deny_active_backup_prune_unconfirmed", "allow": False}
    return {"decision": "allow_safe_operation", "allow": True}


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_compact_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _has_control_chars(value: str) -> bool:
    for ch in value:
        code = ord(ch)
        if code < 32 or (0x7F <= code <= 0x9F):
            return True
    return False


def _realpath_path(path: Path | str) -> Path:
    return Path(os.path.realpath(os.fspath(path)))


def _read_utf8_text(path: Path) -> str:
    """Read UTF-8 text from ``path`` via Storage SPI ``GitPlainStore`` (zero raw file IO)."""
    if __package__:
        from . import cns_storage as _cs_wt
        from . import cns_storage_git as _cs_git_wt
    else:  # pragma: no cover
        import cns_storage as _cs_wt  # type: ignore[no-redef]
        import cns_storage_git as _cs_git_wt  # type: ignore[no-redef]
    p_obj = Path(path)
    store = _cs_git_wt.GitPlainStore(p_obj.parent)
    ref = _cs_wt.ObjRef(_cs_wt.DEFAULT_BACKEND, _cs_wt.DEFAULT_MOUNT, p_obj.name)
    res = store.read(ref, viewer=_cs_wt.ViewerContext.local_cli())
    if not isinstance(res, _cs_wt.Readable):
        raise OSError(f"Artifact is not readable: {p_obj}")
    raw = res.content
    return raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)


def _run_git(
    cwd: Path | str,
    args: list[str],
    *,
    timeout: float = _GIT_TIMEOUT_SECONDS,
    input_text: str | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Execute git with list argv only (zero shell=True)."""
    cmd = ["git", "-C", str(cwd), *args]
    try:
        return subprocess.run(
            cmd,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(cmd, returncode=127, stdout="", stderr=str(exc))


def _coerce_existing_dir(path: Path | str) -> Path:
    raw = str(path or "").strip()
    if not raw or _has_control_chars(raw):
        raise WorktreeError("Repository path must be a non-empty valid path")
    p = Path(raw).expanduser()
    if p.is_file():
        p = p.parent
    if p.exists():
        return _realpath_path(p)
    for anc in p.parents:
        if anc.exists():
            return _realpath_path(anc)
    return _realpath_path(p)


def _resolve_git_rev_parse_path(base: Path, raw_out: str) -> Path | None:
    clean = str(raw_out or "").strip()
    if not clean or _has_control_chars(clean):
        return None
    cand = Path(clean)
    if not cand.is_absolute():
        cand = base / cand
    return _realpath_path(cand)


_GIT_ENV_OVERRIDES: tuple[str, ...] = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE")
_GIT_REV_PARSE_CACHE_LOCK = threading.Lock()
_GIT_REV_PARSE_CACHE: dict[tuple[str, int, int, int], tuple[Path | None, Path | None, Path | None]] = {}
_GIT_REV_PARSE_CACHE_MAX = 256


def _has_git_env_override() -> bool:
    return any(os.environ.get(k) for k in _GIT_ENV_OVERRIDES)


def _fast_git_dir_paths(
    marker_root: Path | None,
) -> tuple[Path, Path] | None:
    """Return ``(real_git_dir, real_parent)`` without spawning ``git`` for a standard ``.git/`` dir."""
    if marker_root is None or _has_git_env_override():
        return None
    git_entry = marker_root / ".git"
    try:
        if git_entry.is_symlink() or not git_entry.is_dir():
            return None
        if not (git_entry / "HEAD").is_file():
            return None
    except OSError:
        return None
    real_git_dir = _realpath_path(git_entry)
    real_parent = _realpath_path(real_git_dir.parent)
    return (real_git_dir, real_parent)


def _cached_rev_parse_triplet(
    base: Path,
    marker_root: Path | None,
) -> tuple[Path | None, Path | None, Path | None]:
    """Run ``git rev-parse --git-dir --git-common-dir --show-toplevel`` with lstat-keyed caching."""
    cache_key: tuple[str, int, int, int] | None = None
    if marker_root is not None and not _has_git_env_override():
        try:
            st = os.lstat(marker_root / ".git")
            cache_key = (str(marker_root), int(st.st_ino), int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            cache_key = None
    if cache_key is not None:
        with _GIT_REV_PARSE_CACHE_LOCK:
            hit = _GIT_REV_PARSE_CACHE.get(cache_key)
        if hit is not None:
            return hit

    proc = _run_git(base, ["rev-parse", "--git-dir", "--git-common-dir", "--show-toplevel"])
    if proc.returncode != 0:
        return (None, None, None)
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if not lines:
        return (None, None, None)
    git_dir = _resolve_git_rev_parse_path(base, lines[0])
    common_dir = _resolve_git_rev_parse_path(base, lines[1]) if len(lines) >= 2 else None
    top_dir = _resolve_git_rev_parse_path(base, lines[2]) if len(lines) >= 3 else None
    result = (git_dir, common_dir, top_dir)
    if cache_key is not None and git_dir is not None:
        with _GIT_REV_PARSE_CACHE_LOCK:
            if len(_GIT_REV_PARSE_CACHE) >= _GIT_REV_PARSE_CACHE_MAX:
                _GIT_REV_PARSE_CACHE.clear()
            _GIT_REV_PARSE_CACHE[cache_key] = result
    return result


def resolve_git_dir(path: Path | str) -> Path | None:
    """Resolve the git admin directory for ``path`` (handling ``.git`` file vs. directory)."""
    base = _coerce_existing_dir(path)
    if not base.is_dir():
        return None
    has_git, marker_root, home_resolved = _find_git_boundary_or_workspace_root(base)
    if not has_git:
        return None
    fast = _fast_git_dir_paths(marker_root)
    if fast is not None:
        git_dir, git_parent = fast
        if git_dir.name == ".git" and _is_uninitialized_home(git_parent, home_resolved):
            return None
        return git_dir
    git_dir, common_dir, _top_dir = _cached_rev_parse_triplet(base, marker_root)
    if git_dir is None:
        return None
    if git_dir.name == ".git" and _is_uninitialized_home(git_dir.parent, home_resolved):
        return None
    if (
        common_dir is not None
        and common_dir.name == ".git"
        and _is_uninitialized_home(common_dir.parent, home_resolved)
    ):
        return None
    return git_dir


_EXPLICIT_HOME_CNS_MARKERS: tuple[tuple[str, ...], ...] = cns_config.EXPLICIT_HOME_CNS_MARKERS
_NON_GIT_WORKSPACE_ROOT_MARKERS: tuple[tuple[str, ...], ...] = (
    cns_config.NON_GIT_WORKSPACE_ROOT_MARKERS
)


def _has_marker_file(path: Path, markers: tuple[tuple[str, ...], ...]) -> bool:
    for parts in markers:
        try:
            if path.joinpath(*parts).is_file():
                return True
        except OSError:
            continue
    return False


def _current_home_resolved() -> Path | None:
    try:
        return _realpath_path(Path.home())
    except (OSError, RuntimeError):
        return None


def _is_uninitialized_home(path: Path, home_resolved: Path | None) -> bool:
    if home_resolved is None:
        return False
    return _realpath_path(path) == home_resolved and not _has_marker_file(path, _EXPLICIT_HOME_CNS_MARKERS)


def _find_git_boundary_or_workspace_root(base: Path) -> tuple[bool, Path | None, Path | None]:
    """Walk ``(base, *base.parents)`` innermost-first before invoking ``git``.

    Skips uninitialized ``$HOME`` (unless it carries explicit CNS home markers) and
    stops at explicit non-Git SwarmCNS workspace root markers before any outer ``.git``.
    """
    home_resolved = _current_home_resolved()
    ancestors = [base, *base.parents]

    def _is_uninit_home_str(cand_str: str) -> bool:
        if home_resolved is None:
            return False
        cand_path = Path(cand_str)
        return cand_path == home_resolved and not _has_marker_file(cand_path, _EXPLICIT_HOME_CNS_MARKERS)

    for idx, p in enumerate(ancestors):
        if home_resolved is not None and p == home_resolved and not _has_marker_file(p, _EXPLICIT_HOME_CNS_MARKERS):
            continue
        git_entry = p / ".git"
        try:
            if git_entry.is_dir() or git_entry.is_file():
                return (True, p, home_resolved)
        except OSError:
            continue
        if _has_marker_file(p, cns_config.AUTHORITATIVE_REPO_CONFIG_MARKERS):
            return (False, p, home_resolved)
        if _has_marker_file(p, cns_config.NON_GIT_HOME_DOC_MARKERS):
            if cns_config.is_enclosing_repo_specs_container(
                p,
                ancestors[idx + 1 :],
                is_uninitialized_home=_is_uninit_home_str,
            ):
                continue
            return (False, p, home_resolved)
    return (False, None, home_resolved)


def resolve_git_common_dir(path: Path | str) -> Path | None:
    """Resolve the shared ``--git-common-dir`` for ``path``."""
    base = _coerce_existing_dir(path)
    if not base.is_dir():
        return None
    has_git, marker_root, home_resolved = _find_git_boundary_or_workspace_root(base)
    if not has_git:
        return None
    fast = _fast_git_dir_paths(marker_root)
    if fast is not None:
        common_dir, git_parent = fast
        if common_dir.name == ".git" and _is_uninitialized_home(git_parent, home_resolved):
            return None
        return common_dir
    _git_dir, common_dir, _top_dir = _cached_rev_parse_triplet(base, marker_root)
    if common_dir is None:
        return None
    if common_dir.name == ".git" and _is_uninitialized_home(common_dir.parent, home_resolved):
        return None
    return common_dir


def resolve_primary_repo_root(path: Path | str) -> Path:
    """Resolve the primary Git checkout root via ``--git-common-dir``."""
    base = _coerce_existing_dir(path)
    if not base.is_dir():
        return base
    has_git, marker_root, home_resolved = _find_git_boundary_or_workspace_root(base)
    if not has_git:
        return marker_root if marker_root is not None else base
    fast = _fast_git_dir_paths(marker_root)
    if fast is not None:
        _git_dir, common_parent = fast
        if _is_uninitialized_home(common_parent, home_resolved):
            return marker_root if marker_root is not None else base
        return common_parent
    _git_dir, common_dir, top_dir = _cached_rev_parse_triplet(base, marker_root)
    if common_dir is not None and common_dir.name == ".git":
        common_parent = _realpath_path(common_dir.parent)
        if _is_uninitialized_home(common_parent, home_resolved):
            return marker_root if marker_root is not None else base
        return common_parent
    if top_dir is not None:
        if _is_uninitialized_home(top_dir, home_resolved):
            return marker_root if marker_root is not None else base
        return top_dir
    return base


def get_worktree_settings(repo_root: Path | str) -> dict[str, Any]:
    """Read optional ``worktree:`` configuration from the target repo's ``cns_repo_config.yaml``."""
    primary = resolve_primary_repo_root(repo_root)
    cfg = cns_config.load_repo_config(repo_root=primary)
    raw = cfg.get("worktree") if isinstance(cfg, dict) else None
    return dict(raw) if isinstance(raw, dict) else {}


def classify_worktree_provider(
    worktree_path: Path | str,
    branch: str | None = None,
    *,
    branch_prefix: str = DEFAULT_BRANCH_PREFIX,
) -> str:
    """Heuristically classify worktree provider (informational only; never a security boundary)."""
    norm = str(worktree_path or "").replace("\\", "/").lower()
    br = str(branch or "").strip().lower()
    pfx = (branch_prefix or DEFAULT_BRANCH_PREFIX).strip().lower()
    base_name = Path(norm).name if norm else ""

    if (
        "/.gemini/antigravity/worktrees/" in norm
        or "/antigravity/worktrees/" in norm
        or br.startswith(("antigravity/", "swarm-"))
    ):
        return "antigravity"
    if "/.claude/worktrees/" in norm or "/claude/worktrees/" in norm or br.startswith("claude/"):
        return "claude-code"
    if "/.cursor/worktrees/" in norm or "/cursor/worktrees/" in norm or br.startswith("cursor/"):
        return "cursor"
    if "/.devin/worktrees/" in norm or "/devin/worktrees/" in norm or br.startswith(("devin/", "devin-")):
        return "devin"
    if (pfx and br.startswith(f"{pfx}/")) or br.startswith("eos/") or "-wt-" in base_name:
        return "eos"
    return "manual"


_ACTIVE_GIT_OP_MARKERS: tuple[str, ...] = (
    "rebase-merge",
    "rebase-apply",
    "MERGE_HEAD",
    "REBASE_HEAD",
    "CHERRY_PICK_HEAD",
    "BISECT_LOG",
)


def _fast_resolve_worktree_git_dirs(wt_path: Path) -> tuple[Path | None, Path | None]:
    """Resolve ``(git_dir, common_dir)`` from ``.git`` without spawning git subprocesses when safe."""
    git_entry = wt_path / ".git"
    try:
        if git_entry.is_symlink():
            return (None, None)
        if git_entry.is_dir():
            gdir = _realpath_path(git_entry)
            cfile = gdir / "commondir"
            if cfile.is_file() and not cfile.is_symlink():
                raw_cd = _read_utf8_text(cfile).strip()
                if raw_cd and not _has_control_chars(raw_cd):
                    cpath = Path(raw_cd)
                    if not cpath.is_absolute():
                        cpath = gdir / cpath
                    return (gdir, _realpath_path(cpath))
            return (gdir, gdir)
        if git_entry.is_file():
            raw = _read_utf8_text(git_entry)[:4096]
            first_line = raw.splitlines()[0].strip() if raw.splitlines() else ""
            if first_line.lower().startswith("gitdir:"):
                raw_gd = first_line[7:].strip()
                if raw_gd and not _has_control_chars(raw_gd):
                    gd_path = Path(raw_gd)
                    if not gd_path.is_absolute():
                        gd_path = wt_path / gd_path
                    gdir = _realpath_path(gd_path)
                    if gdir.is_dir():
                        cfile = gdir / "commondir"
                        if cfile.is_file() and not cfile.is_symlink():
                            raw_cd = _read_utf8_text(cfile).strip()
                            if raw_cd and not _has_control_chars(raw_cd):
                                cpath = Path(raw_cd)
                                if not cpath.is_absolute():
                                    cpath = gdir / cpath
                                return (gdir, _realpath_path(cpath))
                        return (gdir, gdir)
    except OSError:
        return (None, None)
    return (None, None)


def _detect_active_git_op_in_dir(git_dir: Path | None) -> str | None:
    if git_dir is None or not git_dir.is_dir():
        return None
    for marker in _ACTIVE_GIT_OP_MARKERS:
        try:
            os.lstat(git_dir / marker)
            return marker
        except OSError:
            continue
    return None


def detect_active_git_op(worktree_path: Path | str) -> str | None:
    """Detect in-progress Git operations (merge, rebase, cherry-pick, bisect) inside ``worktree_path``."""
    wt = _coerce_existing_dir(worktree_path)
    git_dir, _ = _fast_resolve_worktree_git_dirs(wt)
    if git_dir is None:
        git_dir = resolve_git_dir(worktree_path)
    return _detect_active_git_op_in_dir(git_dir)


def check_git_index_lock_preflight(
    repo_root: Path | str,
    *,
    stale_seconds: float = 120.0,
) -> dict[str, Any]:
    """Fast O(1) ``os.lstat`` preflight checking ``.git/index.lock`` (primary & linked worktrees).

    Never spawns subprocesses, never mutates files, and never follows symlinked
    ``.git`` or ``index.lock`` entries.
    """
    stale_threshold = max(0.0, float(stale_seconds))
    raw = str(repo_root or "").strip()
    if not raw or _has_control_chars(raw):
        return {
            "ok": True,
            "present": False,
            "stale": False,
            "is_git": False,
            "lock_path": None,
            "git_dir": None,
            "age_seconds": None,
            "stale_seconds": stale_threshold,
            "is_symlink": False,
            "is_regular_file": False,
            "nlink": 0,
            "warning": None,
            "recommendation": None,
        }

    base = Path(raw).expanduser()
    dot_git = base / ".git"
    try:
        dot_st = os.lstat(dot_git)
    except OSError:
        return {
            "ok": True,
            "present": False,
            "stale": False,
            "is_git": False,
            "lock_path": None,
            "git_dir": None,
            "age_seconds": None,
            "stale_seconds": stale_threshold,
            "is_symlink": False,
            "is_regular_file": False,
            "nlink": 0,
            "warning": None,
            "recommendation": None,
        }

    if stat.S_ISLNK(dot_st.st_mode):
        return {
            "ok": False,
            "present": False,
            "stale": False,
            "is_git": False,
            "lock_path": None,
            "git_dir": None,
            "age_seconds": None,
            "stale_seconds": stale_threshold,
            "is_symlink": True,
            "is_regular_file": False,
            "nlink": int(dot_st.st_nlink),
            "warning": f"Git entry {dot_git} is a symlink (refusing to follow).",
            "recommendation": "Inspect and replace symlinked .git with a real directory or gitdir file.",
        }

    git_dir: Path | None = None
    if stat.S_ISDIR(dot_st.st_mode):
        git_dir = dot_git
    elif stat.S_ISREG(dot_st.st_mode):
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(dot_git), flags)
        except OSError:
            fd = -1
        if fd >= 0:
            try:
                raw_bytes = os.read(fd, 4096)
            finally:
                os.close(fd)
            text = raw_bytes.decode("utf-8", errors="replace")
            for ln in text.splitlines():
                if ln.lower().startswith("gitdir:"):
                    raw_gd = ln.split(":", 1)[1].strip()
                    if raw_gd and not _has_control_chars(raw_gd):
                        cand = Path(raw_gd)
                        if not cand.is_absolute():
                            cand = base / cand
                        git_dir = Path(os.path.normpath(str(cand)))
                    break

    if git_dir is None:
        return {
            "ok": True,
            "present": False,
            "stale": False,
            "is_git": False,
            "lock_path": None,
            "git_dir": None,
            "age_seconds": None,
            "stale_seconds": stale_threshold,
            "is_symlink": False,
            "is_regular_file": False,
            "nlink": 0,
            "warning": None,
            "recommendation": None,
        }

    try:
        gd_st = os.lstat(git_dir)
    except OSError:
        return {
            "ok": True,
            "present": False,
            "stale": False,
            "is_git": False,
            "lock_path": None,
            "git_dir": str(git_dir),
            "age_seconds": None,
            "stale_seconds": stale_threshold,
            "is_symlink": False,
            "is_regular_file": False,
            "nlink": 0,
            "warning": None,
            "recommendation": None,
        }

    if stat.S_ISLNK(gd_st.st_mode):
        return {
            "ok": False,
            "present": False,
            "stale": False,
            "is_git": False,
            "lock_path": None,
            "git_dir": str(git_dir),
            "age_seconds": None,
            "stale_seconds": stale_threshold,
            "is_symlink": True,
            "is_regular_file": False,
            "nlink": int(gd_st.st_nlink),
            "warning": f"Git admin directory {git_dir} is a symlink (refusing to follow).",
            "recommendation": "Inspect the linked worktree gitdir pointer and run `git worktree repair` if needed.",
        }

    if not stat.S_ISDIR(gd_st.st_mode):
        return {
            "ok": True,
            "present": False,
            "stale": False,
            "is_git": False,
            "lock_path": None,
            "git_dir": str(git_dir),
            "age_seconds": None,
            "stale_seconds": stale_threshold,
            "is_symlink": False,
            "is_regular_file": False,
            "nlink": 0,
            "warning": None,
            "recommendation": None,
        }

    lock_path = git_dir / "index.lock"
    try:
        lock_st = os.lstat(lock_path)
    except OSError:
        return {
            "ok": True,
            "present": False,
            "stale": False,
            "is_git": True,
            "lock_path": str(lock_path),
            "git_dir": str(git_dir),
            "age_seconds": None,
            "stale_seconds": stale_threshold,
            "is_symlink": False,
            "is_regular_file": False,
            "nlink": 0,
            "warning": None,
            "recommendation": None,
        }

    is_symlink = stat.S_ISLNK(lock_st.st_mode)
    is_regular = stat.S_ISREG(lock_st.st_mode)
    nlink = int(lock_st.st_nlink)
    age_seconds = max(0.0, time.time() - (lock_st.st_mtime_ns / 1e9))
    stale = bool(is_regular and not is_symlink and age_seconds >= stale_threshold)

    if is_symlink:
        warning = f"Git index.lock at {lock_path} is a symlink (refusing to follow); inspect manually."
        recommendation = "Inspect and remove the symlinked index.lock manually after verifying no git process is active."
    elif not is_regular:
        warning = f"Non-regular Git index.lock entry detected at {lock_path}; inspect manually."
        recommendation = "Inspect the non-regular index.lock entry manually."
    elif stale:
        warning = (
            f"Stale Git index.lock detected at {lock_path} "
            f"(age {age_seconds:.0f}s >= {stale_threshold:.0f}s). "
            "Verify no git process is running, then run `cns doctor --fix-stale-locks`."
        )
        recommendation = "Verify no git writer is running, then run `cns doctor --fix-stale-locks`."
    else:
        warning = (
            f"Active or recent Git index.lock detected at {lock_path} "
            f"(age {age_seconds:.1f}s < {stale_threshold:.0f}s). "
            "Wait for the concurrent git command to finish before retrying."
        )
        recommendation = "Wait for the active git operation to complete, or run `cns doctor` after 120s."

    return {
        "ok": False,
        "present": True,
        "stale": stale,
        "is_git": True,
        "lock_path": str(lock_path),
        "git_dir": str(git_dir),
        "age_seconds": round(age_seconds, 3),
        "stale_seconds": stale_threshold,
        "is_symlink": is_symlink,
        "is_regular_file": is_regular,
        "nlink": nlink,
        "warning": warning,
        "recommendation": recommendation,
    }


def _is_eos_state_relpath(rel_path: str) -> bool:
    norm = str(rel_path or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/").rstrip("/")
    if not norm:
        return False
    return norm in ("_cns", "_eos") or norm.startswith(("_cns/", "_eos/")) or "/_cns/" in f"/{norm}" or "/_eos/" in f"/{norm}" or norm.endswith(("/_cns", "/_eos"))


def _is_untracked_eos_bytecode(code: str, rel_path: str) -> bool:
    """Return True only for untracked Python bytecode emitted under vendored ``cns/`` or ``eos/`` by running ``epic.py``."""
    if code != "??":
        return False
    norm = str(rel_path or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    if not norm.startswith(("cns/", "eos/")):
        return False
    parts = [p for p in norm.rstrip("/").split("/") if p]
    if "__pycache__" not in parts:
        return False
    if norm.endswith("/"):
        return parts[-1] == "__pycache__"
    return parts[-1].endswith((".pyc", ".pyo"))


def _inspect_porcelain_status(wt_path: Path, *, is_primary: bool) -> tuple[int, list[str]]:
    """Return ``(dirty_file_count, dirty_eos_files)`` using NUL-delimited ``git status``."""
    if not wt_path.is_dir():
        return (0, [])
    proc = _run_git(wt_path, ["status", "--porcelain=v1", "-z", "-uall"])
    if proc.returncode != 0:
        return (0, [])
    tokens = proc.stdout.split("\x00")
    dirty_count = 0
    dirty_eos: list[str] = []
    idx = 0
    n = len(tokens)
    while idx < n:
        entry = tokens[idx]
        idx += 1
        if not entry:
            continue
        if len(entry) < 4:
            continue
        code = entry[:2]
        rel = entry[3:]
        if _is_untracked_eos_bytecode(code, rel):
            continue
        dirty_count += 1
        if not is_primary and _is_eos_state_relpath(rel) and rel not in dirty_eos:
            dirty_eos.append(rel)
        if code[0] in ("R", "C") and idx < n:
            orig_rel = tokens[idx]
            idx += 1
            if not is_primary and orig_rel and _is_eos_state_relpath(orig_rel) and orig_rel not in dirty_eos:
                dirty_eos.append(orig_rel)
    return (dirty_count, dirty_eos)


def resolve_default_target_branch(repo_root: Path | str, preferred: str | None = None) -> str | None:
    """Resolve a valid commit-bearing target branch (explicit, origin/HEAD, main, master, or HEAD)."""
    primary = resolve_primary_repo_root(repo_root)
    if preferred:
        clean_pref = str(preferred).strip()
        if clean_pref and not _has_control_chars(clean_pref) and not clean_pref.startswith("-"):
            check = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{clean_pref}^{{commit}}"])
            if check.returncode == 0:
                return clean_pref
            return None

    sym = _run_git(primary, ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"])
    candidates: list[str] = []
    if sym.returncode == 0 and sym.stdout.strip():
        remote_head = sym.stdout.strip()
        if remote_head.startswith("origin/"):
            candidates.append(remote_head[len("origin/") :])
        candidates.append(remote_head)
    candidates.extend(["main", "master", "HEAD"])
    for cand in candidates:
        check = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{cand}^{{commit}}"])
        if check.returncode == 0:
            return cand
    return None


def _parse_worktree_porcelain_stanzas(primary: Path) -> list[dict[str, Any]]:
    proc = _run_git(primary, ["worktree", "list", "--porcelain", "-z"])
    if proc.returncode == 0:
        tokens = proc.stdout.split("\x00")
        stanzas: list[list[str]] = []
        cur: list[str] = []
        for tok in tokens:
            if tok == "":
                if cur:
                    stanzas.append(cur)
                    cur = []
            else:
                cur.append(tok)
        if cur:
            stanzas.append(cur)
    else:
        fallback = _run_git(primary, ["worktree", "list", "--porcelain"])
        if fallback.returncode != 0:
            return []
        stanzas = []
        cur = []
        for ln in fallback.stdout.splitlines():
            if not ln.strip():
                if cur:
                    stanzas.append(cur)
                    cur = []
            else:
                cur.append(ln)
        if cur:
            stanzas.append(cur)

    parsed: list[dict[str, Any]] = []
    for idx, lines in enumerate(stanzas):
        rec: dict[str, Any] = {
            "index": idx,
            "raw_path": "",
            "head_sha": None,
            "branch": None,
            "branch_ref": None,
            "detached": False,
            "bare": False,
            "locked": False,
            "lock_reason": None,
            "prunable": False,
            "prunable_reason": None,
        }
        for item in lines:
            if item.startswith("worktree "):
                rec["raw_path"] = item[len("worktree ") :]
            elif item.startswith("HEAD "):
                sha = item[len("HEAD ") :].strip()
                rec["head_sha"] = sha if sha and not set(sha) == {"0"} else None
            elif item.startswith("branch "):
                ref = item[len("branch ") :].strip()
                rec["branch_ref"] = ref
                rec["branch"] = ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else ref
            elif item == "detached":
                rec["detached"] = True
            elif item == "bare":
                rec["bare"] = True
            elif item == "locked" or item.startswith("locked "):
                rec["locked"] = True
                reason = item[len("locked") :].strip()
                rec["lock_reason"] = reason or None
            elif item == "prunable" or item.startswith("prunable "):
                rec["prunable"] = True
                reason = item[len("prunable") :].strip()
                rec["prunable_reason"] = reason or None
        if rec["raw_path"]:
            parsed.append(rec)
    return parsed


def _resolve_safe_worktree_local_dir(primary: Path) -> Path:
    for cand_name in (".cns-local", ".eos-local"):
        cand = primary / cand_name
        if cand.is_symlink():
            raise WorktreeError(f"Refusing symlinked {cand_name} directory: {cand}")
    local_dir = cns_config.resolve_repo_state_dir(primary, ".cns-local", ".eos-local")
    if local_dir.exists() and not _realpath_path(local_dir).is_relative_to(primary):
        raise WorktreeError(f"{local_dir.name} escapes repository root: {local_dir}")
    return local_dir


def worktree_lineage_path(repo_root: Path | str) -> Path:
    """Return the symlink-checked path to ``.cns-local/worktree_lineage.json`` (or ``.eos-local/...``)."""
    primary = resolve_primary_repo_root(repo_root)
    cns_local = _resolve_safe_worktree_local_dir(primary)
    lineage_file = cns_local / WORKTREE_LINEAGE_FILENAME
    if lineage_file.is_symlink():
        raise WorktreeError(f"Refusing symlinked worktree_lineage.json: {lineage_file}")
    if lineage_file.exists() and not _realpath_path(lineage_file).is_relative_to(primary):
        raise WorktreeError(f"worktree_lineage.json escapes repository root: {lineage_file}")
    return lineage_file


def worktree_lineage_lock_path(repo_root: Path | str) -> Path:
    """Return the symlink-checked path to ``.cns-local/worktree_lineage.lock`` (or ``.eos-local/...``)."""
    primary = resolve_primary_repo_root(repo_root)
    cns_local = _resolve_safe_worktree_local_dir(primary)
    lock_file = cns_local / WORKTREE_LINEAGE_LOCK_FILENAME
    if lock_file.is_symlink():
        raise WorktreeError(f"Refusing symlinked worktree_lineage.lock: {lock_file}")
    if lock_file.exists() and not _realpath_path(lock_file).is_relative_to(primary):
        raise WorktreeError(f"worktree_lineage.lock escapes repository root: {lock_file}")
    return lock_file


def _lineage_inproc_lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _LINEAGE_INPROC_LOCK_GUARD:
        lk = _LINEAGE_INPROC_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _LINEAGE_INPROC_LOCKS[key] = lk
        return lk


@contextlib.contextmanager
def worktree_lineage_lock(repo_root: Path | str) -> Iterator[Path]:
    """Acquire non-nested ``.eos-local/worktree_lineage.lock`` (never nest with other EOS locks)."""
    primary = resolve_primary_repo_root(repo_root)
    lock_path = worktree_lineage_lock_path(primary)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    held: list[str] = getattr(_LINEAGE_HELD_TLS, "locks", None)
    if held is None:
        held = []
        _LINEAGE_HELD_TLS.locks = held
    if "worktree_lineage_lock" in held:
        yield lock_path
        return

    inproc = _lineage_inproc_lock_for(lock_path)
    with inproc:
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(lock_path), flags, 0o600)
        try:
            if os.name != "nt":
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass
            if _fcntl is not None:
                _fcntl.flock(fd, _fcntl.LOCK_EX)
            held.append("worktree_lineage_lock")
            try:
                yield lock_path
            finally:
                if "worktree_lineage_lock" in held:
                    held.remove("worktree_lineage_lock")
                if _fcntl is not None:
                    try:
                        _fcntl.flock(fd, _fcntl.LOCK_UN)
                    except OSError:
                        pass
        finally:
            os.close(fd)


def load_worktree_lineage(repo_root: Path | str) -> dict[str, Any]:
    """Load ``.eos-local/worktree_lineage.json`` safely with ``O_NOFOLLOW``."""
    path = worktree_lineage_path(repo_root)
    if not path.exists():
        return {"version": 1, "worktrees": {}}
    if not path.is_file():
        raise WorktreeError(f"worktree_lineage.json is not a regular file: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise WorktreeError(f"Failed to open {path}: {exc}") from exc
    with os.fdopen(fd, "r", encoding="utf-8") as fh:
        raw = fh.read()
    if not raw.strip():
        return {"version": 1, "worktrees": {}}
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WorktreeError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise WorktreeError(f"worktree_lineage.json must be a JSON object, got {type(loaded).__name__}")
    worktrees = loaded.get("worktrees")
    if worktrees is None:
        worktrees = {}
    elif not isinstance(worktrees, dict):
        raise WorktreeError("worktree_lineage.json 'worktrees' field must be a JSON object")
    clean_worktrees: dict[str, dict[str, Any]] = {}
    for k, v in worktrees.items():
        if isinstance(k, str) and isinstance(v, dict):
            clean_worktrees[k] = dict(v)
    return {"version": int(loaded.get("version") or 1), "worktrees": clean_worktrees}


def _resolve_parent_branch_for_base(
    primary: Path,
    base_ref: str,
    *,
    explicit_parent_branch: str | None = None,
) -> str | None:
    if explicit_parent_branch is not None:
        clean_pb = str(explicit_parent_branch).strip()
        if clean_pb:
            if _has_control_chars(clean_pb):
                raise WorktreeError(f"Invalid parent_branch {explicit_parent_branch!r}")
            return clean_pb
    clean_ref = str(base_ref or "HEAD").strip()
    if clean_ref and clean_ref != "HEAD" and not _HEX_OID_RE.match(clean_ref):
        ab = _run_git(primary, ["rev-parse", "--abbrev-ref", clean_ref])
        if ab.returncode == 0 and ab.stdout.strip() and ab.stdout.strip() != "HEAD":
            return ab.stdout.strip()
    sym = _run_git(primary, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    if sym.returncode == 0 and sym.stdout.strip():
        return sym.stdout.strip()
    return resolve_default_target_branch(primary)


def _parse_strict_port_int(raw: Any, label: str) -> int:
    if isinstance(raw, bool):
        raise WorktreeError(f"{label} must be an integer, got boolean {raw!r}")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if re.fullmatch(r"-?\d+", text):
            return int(text)
    raise WorktreeError(f"{label} must be an integer, got {raw!r}")


def _validate_port_bounds(port_start: int, port_span: int) -> tuple[int, int]:
    ps_ok = MIN_WORKTREE_PORT <= port_start <= MAX_WORKTREE_PORT
    sp_ok = MIN_WORKTREE_PORT_SPAN <= port_span <= MAX_WORKTREE_PORT_SPAN
    end_ok = ps_ok and sp_ok and (port_start + port_span - 1 <= MAX_WORKTREE_PORT)
    gate = evaluate_worktree_safety_gate(
        port_range_valid=end_ok,
        no_port_overlap=True,
        no_symlink_escape=True,
        read_only_mode=False,
        is_write_op=False,
        is_dirty_discard=False,
        backup_ref_verified=True,
        is_active_backup_prune=False,
        prune_confirmed=False,
    )
    if not gate["allow"]:
        if not ps_ok:
            raise WorktreeError(
                f"port_start must be in [{MIN_WORKTREE_PORT}, {MAX_WORKTREE_PORT}] (got {port_start})"
            )
        if not sp_ok:
            raise WorktreeError(
                f"port_span must be in [{MIN_WORKTREE_PORT_SPAN}, {MAX_WORKTREE_PORT_SPAN}] (got {port_span})"
            )
        raise WorktreeError(
            f"Port range [{port_start}, {port_start + port_span - 1}] exceeds {MAX_WORKTREE_PORT}"
        )
    return (port_start, port_span)


def _read_git_config_value(primary: Path, key: str) -> str | None:
    proc = _run_git(primary, ["config", "--get", key])
    if proc.returncode != 0:
        return None
    val = proc.stdout.strip()
    return val if val else None


def resolve_port_config(
    repo_root: Path | str,
    *,
    port_start: int | None = None,
    port_span: int | None = None,
) -> tuple[int, int]:
    """Resolve ``(port_start, port_span)`` from args, ``worktrees:``/``worktree:`` YAML, ``git config``, or defaults."""
    primary = resolve_primary_repo_root(repo_root)
    repo_cfg = cns_config.load_repo_config(repo_root=primary)
    wt_plural = repo_cfg.get("worktrees") if isinstance(repo_cfg, dict) else None
    wt_singular = repo_cfg.get("worktree") if isinstance(repo_cfg, dict) else None

    def _lookup_yaml(field: str) -> tuple[bool, Any]:
        if isinstance(wt_plural, dict) and field in wt_plural and wt_plural[field] is not None:
            return (True, wt_plural[field])
        if isinstance(wt_singular, dict) and field in wt_singular and wt_singular[field] is not None:
            return (True, wt_singular[field])
        return (False, None)

    if port_start is not None:
        eff_start = _parse_strict_port_int(port_start, "port_start")
    else:
        found, raw_ps = _lookup_yaml("port_start")
        if found:
            eff_start = _parse_strict_port_int(raw_ps, "worktrees.port_start")
        else:
            git_ps = _read_git_config_value(primary, "cns.portStart")
            eff_start = (
                _parse_strict_port_int(git_ps, "git config cns.portStart")
                if git_ps is not None
                else DEFAULT_PORT_START
            )

    if port_span is not None:
        eff_span = _parse_strict_port_int(port_span, "port_span")
    else:
        found, raw_sp = _lookup_yaml("port_span")
        if found:
            eff_span = _parse_strict_port_int(raw_sp, "worktrees.port_span")
        else:
            git_sp = _read_git_config_value(primary, "cns.portSpan")
            eff_span = (
                _parse_strict_port_int(git_sp, "git config cns.portSpan")
                if git_sp is not None
                else DEFAULT_PORT_SPAN
            )

    return _validate_port_bounds(eff_start, eff_span)


def _resolve_allocate_ports(
    repo_root: Path | str,
    *,
    allocate_ports: bool | None = None,
    port_start: int | None = None,
    port_span: int | None = None,
    slot_index: int | None = None,
) -> bool:
    """Return True when a worktree spawn should allocate a disjoint localhost port range.

    Lazy/opt-in policy (Tier-0 zero ceiling): allocates only when ``allocate_ports is True``,
    any explicit port arg (``port_start``/``port_span``/``slot_index``) is provided, or
    ``allocate_ports is None`` and ``worktrees.allocate_ports`` (or ``worktree.allocate_ports``)
    is ``true`` in ``cns_repo_config.yaml``.
    """
    if allocate_ports is not None and not isinstance(allocate_ports, bool):
        raise WorktreeError(f"allocate_ports must be a boolean or None, got {allocate_ports!r}")
    if allocate_ports is True:
        return True
    if port_start is not None or port_span is not None or slot_index is not None:
        return True
    if allocate_ports is None:
        primary = resolve_primary_repo_root(repo_root)
        repo_cfg = cns_config.load_repo_config(repo_root=primary)
        wt_plural = repo_cfg.get("worktrees") if isinstance(repo_cfg, dict) else None
        wt_singular = repo_cfg.get("worktree") if isinstance(repo_cfg, dict) else None
        raw_val: Any = None
        if isinstance(wt_plural, dict) and "allocate_ports" in wt_plural and wt_plural["allocate_ports"] is not None:
            raw_val = wt_plural["allocate_ports"]
        elif (
            isinstance(wt_singular, dict)
            and "allocate_ports" in wt_singular
            and wt_singular["allocate_ports"] is not None
        ):
            raw_val = wt_singular["allocate_ports"]
        if raw_val is not None:
            if not isinstance(raw_val, bool):
                raise WorktreeError(f"worktrees.allocate_ports must be a boolean, got {raw_val!r}")
            return raw_val
    return False


def _collect_active_port_ranges(
    lineage_map: dict[str, dict[str, Any]],
    *,
    exclude_worktree: str | None = None,
) -> list[tuple[int, int]]:
    occupied: list[tuple[int, int]] = []
    for key, rec in lineage_map.items():
        if not isinstance(rec, dict):
            continue
        if exclude_worktree and key == exclude_worktree:
            continue
        status = str(rec.get("status") or "").strip().lower()
        if status in ("removed", "archived", "deleted") or rec.get("active") is False:
            continue
        pb = rec.get("port_base")
        ps = rec.get("port_span")
        if isinstance(pb, bool) or isinstance(ps, bool):
            continue
        if not isinstance(pb, int) or not isinstance(ps, int):
            continue
        if ps < 1 or pb < 0:
            continue
        occupied.append((pb, pb + ps - 1))
    occupied.sort()
    return occupied


def _select_disjoint_port_range(
    occupied: list[tuple[int, int]],
    port_start: int,
    port_span: int,
    *,
    slot_index: int | None = None,
) -> dict[str, int]:
    eff_start, eff_span = _validate_port_bounds(port_start, port_span)

    if slot_index is not None:
        idx = _parse_strict_port_int(slot_index, "slot_index")
        if idx < 0:
            raise WorktreeError(f"slot_index must be >= 0 (got {slot_index!r})")
        cand_base = eff_start + idx * eff_span
        cand_end = cand_base + eff_span - 1
        range_ok = cand_base >= MIN_WORKTREE_PORT and cand_end <= MAX_WORKTREE_PORT
        overlaps = any(cand_base <= o_end and o_start <= cand_end for o_start, o_end in occupied)
        gate = evaluate_worktree_safety_gate(
            port_range_valid=range_ok,
            no_port_overlap=not overlaps,
            no_symlink_escape=True,
            read_only_mode=False,
            is_write_op=False,
            is_dirty_discard=False,
            backup_ref_verified=True,
            is_active_backup_prune=False,
            prune_confirmed=False,
        )
        if not gate["allow"]:
            if not range_ok:
                raise WorktreeError(
                    f"Port range [{cand_base}, {cand_end}] for slot_index={idx} is outside "
                    f"[{MIN_WORKTREE_PORT}, {MAX_WORKTREE_PORT}]"
                )
            raise WorktreeError(
                f"Port range [{cand_base}, {cand_end}] for slot_index={idx} overlaps an active worktree"
            )
        return {"port_base": cand_base, "port_span": eff_span, "port_end": cand_end}

    cand_base = eff_start
    while cand_base + eff_span - 1 <= MAX_WORKTREE_PORT:
        cand_end = cand_base + eff_span - 1
        overlapping_ends = [o_end for o_start, o_end in occupied if cand_base <= o_end and o_start <= cand_end]
        if not overlapping_ends:
            return {"port_base": cand_base, "port_span": eff_span, "port_end": cand_end}
        cand_base = max(overlapping_ends) + 1

    gate = evaluate_worktree_safety_gate(
        port_range_valid=False,
        no_port_overlap=True,
        no_symlink_escape=True,
        read_only_mode=False,
        is_write_op=False,
        is_dirty_discard=False,
        backup_ref_verified=True,
        is_active_backup_prune=False,
        prune_confirmed=False,
    )
    raise WorktreeError(
        f"No available non-overlapping port range of span {eff_span} in [{eff_start}, {MAX_WORKTREE_PORT}] "
        f"({gate['decision']})"
    )


def allocate_worktree_port_range(
    repo_root: Path | str,
    *,
    port_start: int | None = None,
    port_span: int | None = None,
    slot_index: int | None = None,
    exclude_worktree: Path | str | None = None,
) -> dict[str, int]:
    """Allocate the lowest non-overlapping ``[port_base, port_base + port_span - 1]`` range."""
    primary = resolve_primary_repo_root(repo_root)
    eff_start, eff_span = resolve_port_config(primary, port_start=port_start, port_span=port_span)
    excl_key = str(_realpath_path(exclude_worktree)) if exclude_worktree is not None else None
    lineage_map = _safe_load_lineage_map(primary)
    occupied = _collect_active_port_ranges(lineage_map, exclude_worktree=excl_key)
    return _select_disjoint_port_range(occupied, eff_start, eff_span, slot_index=slot_index)


def _write_utf8_atomic(path: Path | str, text: str, *, mode: int = 0o600) -> Path:
    """Atomically write UTF-8 text via ``_atomic.atomic_write_text``."""
    return atomic_write_text(path, text, mode=mode)


def _write_json_atomic(path: Path | str, data: Any, *, mode: int = 0o600) -> Path:
    """Atomically write formatted JSON (with trailing newline) via ``_write_utf8_atomic``."""
    return _write_utf8_atomic(path, f"{json.dumps(data, indent=2, ensure_ascii=False)}\n", mode=mode)


def _ensure_git_info_exclude(primary: Path, pattern: str) -> Path | None:
    """Ensure ``pattern`` is present in ``<git-common-dir>/info/exclude`` without touching tracked files."""
    clean_pattern = str(pattern or "").strip()
    if not clean_pattern or _has_control_chars(clean_pattern):
        raise WorktreeError(f"Invalid exclude pattern {pattern!r}")
    common_dir = resolve_git_common_dir(primary)
    if common_dir is None:
        return None
    info_dir = common_dir / "info"
    if info_dir.is_symlink():
        raise WorktreeError(f"Refusing symlinked git info directory: {info_dir}")
    exclude_path = info_dir / "exclude"
    if exclude_path.is_symlink():
        raise WorktreeError(f"Refusing symlinked git exclude file: {exclude_path}")
    existing = _read_utf8_text(exclude_path) if exclude_path.is_file() else ""
    existing_lines = {ln.strip() for ln in existing.splitlines() if ln.strip() and not ln.strip().startswith("#")}
    if clean_pattern not in existing_lines:
        prefix = existing
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        _write_utf8_atomic(exclude_path, f"{prefix}{clean_pattern}\n", mode=0o644)
    return exclude_path


def _write_worktree_env_file(
    primary: Path,
    wt_dir: Path,
    *,
    port_base: int,
    port_span: int,
    port_end: int,
) -> Path:
    """Write ``.cns-worktree-env`` inside ``wt_dir`` and ensure it is excluded via ``.git/info/exclude``."""
    _ensure_git_info_exclude(primary, WORKTREE_ENV_FILENAME)
    env_path = wt_dir / WORKTREE_ENV_FILENAME
    if env_path.is_symlink():
        raise WorktreeError(f"Refusing symlinked {WORKTREE_ENV_FILENAME}: {env_path}")
    content = (
        f"CNS_WORKTREE_PORT_BASE={int(port_base)}\n"
        f"CNS_WORKTREE_PORT_SPAN={int(port_span)}\n"
        f"CNS_WORKTREE_PORT_END={int(port_end)}\n"
    )
    _write_utf8_atomic(env_path, content, mode=0o600)
    return env_path


def _tier1_lineage_store(primary: Path) -> Any | None:
    """Lazily open Tier-1 ``leases.sqlite`` store ONLY when ``storage.mode: git_indexed``."""
    try:
        if __package__:
            from . import cns_scale
        else:  # pragma: no cover
            import cns_scale  # type: ignore[no-redef]
        if not cns_scale.is_tier1_indexed(primary):
            return None
        return cns_scale._open_tier1_store(primary)
    except Exception:  # noqa: BLE001
        return None


def _remove_worktree_lineage_entry(primary: Path, wt_path: Path | str) -> bool:
    """Remove ``wt_path`` from ``worktree_lineage.json`` (and Tier-1 ``leases.sqlite`` if active)."""
    wt_key = str(_realpath_path(wt_path))
    removed_sqlite = False
    t1 = _tier1_lineage_store(primary)
    if t1 is not None:
        try:
            removed_sqlite = bool(t1.delete_worktree_lineage(wt_key))
        finally:
            t1.close()
    with worktree_lineage_lock(primary):
        data = load_worktree_lineage(primary)
        if wt_key not in data["worktrees"]:
            return removed_sqlite
        del data["worktrees"][wt_key]
        _write_json_atomic(worktree_lineage_path(primary), data, mode=0o600)
        return True


def _validate_read_only_target(worktree_path: Path | str, *, primary_root: Path | str | None = None) -> Path:
    raw = str(worktree_path or "").strip()
    if not raw or _has_control_chars(raw):
        raise WorktreeError("worktree_path must be a non-empty valid path")
    cand = Path(raw).expanduser()
    try:
        top_st = os.lstat(cand)
    except OSError as exc:
        raise WorktreeError(f"Worktree path does not exist: {cand}") from exc
    if stat.S_ISLNK(top_st.st_mode):
        gate = evaluate_worktree_safety_gate(
            port_range_valid=True,
            no_port_overlap=True,
            no_symlink_escape=False,
            read_only_mode=True,
            is_write_op=False,
            is_dirty_discard=False,
            backup_ref_verified=True,
            is_active_backup_prune=False,
            prune_confirmed=False,
        )
        raise WorktreeError(f"Refusing symlinked worktree root {cand} ({gate['decision']})")
    if not stat.S_ISDIR(top_st.st_mode):
        raise WorktreeError(f"Worktree path is not a directory: {cand}")
    wt_root = _realpath_path(cand)
    if primary_root is not None:
        primary = resolve_primary_repo_root(primary_root)
        if wt_root == primary:
            raise WorktreeError(f"Refusing to modify read-only permissions on primary checkout {primary}")
        validate_worktree_path(primary, wt_root)
    return wt_root


def apply_read_only_worktree(
    worktree_path: Path | str,
    *,
    primary_root: Path | str | None = None,
) -> dict[str, Any]:
    """Harden a linked worktree OS read-only (``0o555`` dirs, ``0o444`` non-exec files, ``0o555`` exec files).

    Never touches ``.git`` metadata and never follows symlinks outside ``worktree_path``.
    """
    wt_root = _validate_read_only_target(worktree_path, primary_root=primary_root)
    dirs_to_lock: list[Path] = []
    files_to_lock: list[tuple[Path, int]] = []
    skipped_symlinks = 0
    skipped_git = 0

    for dirpath, dirnames, filenames in os.walk(wt_root, topdown=True, followlinks=False):
        dp = Path(dirpath)
        kept_dirs: list[str] = []
        for dname in dirnames:
            if dname == ".git":
                skipped_git += 1
                continue
            dpath = dp / dname
            try:
                dst = os.lstat(dpath)
            except OSError:
                continue
            if stat.S_ISLNK(dst.st_mode):
                skipped_symlinks += 1
                continue
            if not stat.S_ISDIR(dst.st_mode):
                continue
            if not _realpath_path(dpath).is_relative_to(wt_root):
                skipped_symlinks += 1
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs
        dirs_to_lock.append(dp)

        for fname in filenames:
            if fname == ".git":
                skipped_git += 1
                continue
            fpath = dp / fname
            try:
                fst = os.lstat(fpath)
            except OSError:
                continue
            if stat.S_ISLNK(fst.st_mode):
                skipped_symlinks += 1
                continue
            if not stat.S_ISREG(fst.st_mode):
                continue
            if not _realpath_path(fpath).is_relative_to(wt_root):
                skipped_symlinks += 1
                continue
            files_to_lock.append((fpath, stat.S_IMODE(fst.st_mode)))

    files_locked = 0
    for fpath, cur_mode in files_to_lock:
        target_mode = 0o555 if (cur_mode & 0o111) else 0o444
        os.chmod(fpath, target_mode)
        files_locked += 1

    dirs_locked = 0
    for dp in reversed(dirs_to_lock):
        os.chmod(dp, 0o555)
        dirs_locked += 1

    return {
        "path": str(wt_root),
        "read_only": True,
        "dirs_locked": dirs_locked,
        "files_locked": files_locked,
        "skipped_symlinks": skipped_symlinks,
        "skipped_git": skipped_git,
    }


def unlock_read_only_worktree(
    worktree_path: Path | str,
    *,
    primary_root: Path | str | None = None,
) -> dict[str, Any]:
    """Restore owner write/traverse permissions on a read-only worktree before cleanup/removal.

    Never touches ``.git`` metadata and never follows symlinks outside ``worktree_path``.
    """
    wt_root = _validate_read_only_target(worktree_path, primary_root=primary_root)
    try:
        root_st = os.lstat(wt_root)
        os.chmod(wt_root, stat.S_IMODE(root_st.st_mode) | 0o700)
    except OSError as exc:
        raise WorktreeError(f"Failed to unlock worktree root {wt_root}: {exc}") from exc

    dirs_unlocked = 1
    files_unlocked = 0
    skipped_symlinks = 0
    skipped_git = 0

    for dirpath, dirnames, filenames in os.walk(wt_root, topdown=True, followlinks=False):
        dp = Path(dirpath)
        kept_dirs: list[str] = []
        for dname in dirnames:
            if dname == ".git":
                skipped_git += 1
                continue
            dpath = dp / dname
            try:
                dst = os.lstat(dpath)
            except OSError:
                continue
            if stat.S_ISLNK(dst.st_mode):
                skipped_symlinks += 1
                continue
            if not stat.S_ISDIR(dst.st_mode):
                continue
            if not _realpath_path(dpath).is_relative_to(wt_root):
                skipped_symlinks += 1
                continue
            new_dmode = stat.S_IMODE(dst.st_mode) | 0o700
            if new_dmode != stat.S_IMODE(dst.st_mode):
                os.chmod(dpath, new_dmode)
                dirs_unlocked += 1
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in filenames:
            if fname == ".git":
                skipped_git += 1
                continue
            fpath = dp / fname
            try:
                fst = os.lstat(fpath)
            except OSError:
                continue
            if stat.S_ISLNK(fst.st_mode):
                skipped_symlinks += 1
                continue
            if not stat.S_ISREG(fst.st_mode):
                continue
            if not _realpath_path(fpath).is_relative_to(wt_root):
                skipped_symlinks += 1
                continue
            cur_mode = stat.S_IMODE(fst.st_mode)
            new_fmode = cur_mode | 0o200
            if new_fmode != cur_mode:
                os.chmod(fpath, new_fmode)
                files_unlocked += 1

    return {
        "path": str(wt_root),
        "read_only": False,
        "dirs_unlocked": dirs_unlocked,
        "files_unlocked": files_unlocked,
        "skipped_symlinks": skipped_symlinks,
        "skipped_git": skipped_git,
    }


def _sanitize_backup_label(label: str) -> str:
    raw = str(label or "").strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", raw)
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    cleaned = cleaned.replace("..", "-")
    cleaned = cleaned.strip(".-_")
    if len(cleaned) > 64:
        cleaned = cleaned[:64].rstrip(".-_")
    return cleaned or "snapshot"


def _verify_backup_ref(primary: Path, backup_ref: str) -> str | None:
    clean = str(backup_ref or "").strip()
    if (
        not clean
        or _has_control_chars(clean)
        or clean.startswith("-")
        or ".." in clean
        or not clean.startswith(f"{BACKUP_REF_PREFIX}/")
    ):
        return None
    proc = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{clean}^{{commit}}"])
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha if _HEX_OID_RE.fullmatch(sha) else None


def snapshot_dirty_worktree(
    repo_root: Path | str,
    wt_path: Path | str,
    label: str = "snapshot",
) -> dict[str, Any]:
    """Capture tracked and untracked non-ignored files to ``refs/cns-backups/<utc-ts>-<label>``.

    Uses a temporary ``GIT_INDEX_FILE`` so the worktree's real Git index is never mutated.
    """
    primary = resolve_primary_repo_root(repo_root)
    wt_resolved = validate_worktree_path(primary, wt_path)
    if not wt_resolved.is_dir():
        raise WorktreeError(f"Worktree directory does not exist: {wt_resolved}")
    safe_label = _sanitize_backup_label(label)
    ts = _utc_compact_ts()
    created_at = _utc_iso()

    with tempfile.TemporaryDirectory(prefix="cns-wt-backup-") as tmpdir:
        tmp_index = Path(tmpdir) / "index"
        git_env = dict(os.environ)
        git_env["GIT_INDEX_FILE"] = str(tmp_index)

        head_proc = _run_git(wt_resolved, ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"])
        head_sha = head_proc.stdout.strip() if (head_proc.returncode == 0 and head_proc.stdout.strip()) else None

        if head_sha is not None:
            rt_proc = _run_git(wt_resolved, ["read-tree", head_sha], env=git_env)
            if rt_proc.returncode != 0:
                detail = (rt_proc.stderr or rt_proc.stdout or "git read-tree failed").strip()
                raise WorktreeError(f"Failed to seed temporary backup index for {wt_resolved}: {detail}")

        add_proc = _run_git(wt_resolved, ["add", "-A"], env=git_env)
        if add_proc.returncode != 0:
            detail = (add_proc.stderr or add_proc.stdout or "git add -A failed").strip()
            raise WorktreeError(f"Failed to stage files into temporary backup index for {wt_resolved}: {detail}")

        wt_proc = _run_git(wt_resolved, ["write-tree"], env=git_env)
        tree_sha = wt_proc.stdout.strip()
        if wt_proc.returncode != 0 or not _HEX_OID_RE.fullmatch(tree_sha):
            detail = (wt_proc.stderr or wt_proc.stdout or "git write-tree failed").strip()
            raise WorktreeError(f"Failed to write backup tree for {wt_resolved}: {detail}")

        commit_env = dict(git_env)
        author_name = _read_git_config_value(primary, "user.name")
        author_email = _read_git_config_value(primary, "user.email")
        if not author_name:
            commit_env.setdefault("GIT_AUTHOR_NAME", "SwarmCNS Backup")
            commit_env.setdefault("GIT_COMMITTER_NAME", "SwarmCNS Backup")
        if not author_email:
            commit_env.setdefault("GIT_AUTHOR_EMAIL", "backup@swarmcns.local")
            commit_env.setdefault("GIT_COMMITTER_EMAIL", "backup@swarmcns.local")

        commit_args = ["commit-tree", tree_sha]
        if head_sha is not None:
            commit_args.extend(["-p", head_sha])
        commit_args.extend(["-m", f"SwarmCNS worktree safety snapshot: {safe_label}"])
        cm_proc = _run_git(wt_resolved, commit_args, env=commit_env)
        commit_sha = cm_proc.stdout.strip()
        if cm_proc.returncode != 0 or not _HEX_OID_RE.fullmatch(commit_sha):
            detail = (cm_proc.stderr or cm_proc.stdout or "git commit-tree failed").strip()
            raise WorktreeError(f"Failed to create backup commit for {wt_resolved}: {detail}")

        ref_name = f"{BACKUP_REF_PREFIX}/{ts}-{safe_label}"
        suffix = 1
        while _run_git(primary, ["show-ref", "--verify", "--quiet", ref_name]).returncode == 0:
            ref_name = f"{BACKUP_REF_PREFIX}/{ts}-{suffix}-{safe_label}"
            suffix += 1

        upd_proc = _run_git(primary, ["update-ref", ref_name, commit_sha])
        if upd_proc.returncode != 0:
            detail = (upd_proc.stderr or upd_proc.stdout or "git update-ref failed").strip()
            raise WorktreeError(f"Failed to write backup ref {ref_name}: {detail}")

    verified_sha = _verify_backup_ref(primary, ref_name)
    if verified_sha != commit_sha:
        raise WorktreeError(f"Backup ref verification failed for {ref_name}")

    return {
        "ok": True,
        "ref": ref_name,
        "sha": commit_sha,
        "tree_sha": tree_sha,
        "parent_sha": head_sha,
        "worktree": str(wt_resolved),
        "label": safe_label,
        "created_at": created_at,
        "verified": True,
    }


def _collect_active_backup_tokens(
    primary: Path,
    active_labels: Sequence[str] | None = None,
) -> set[str]:
    tokens: set[str] = set()
    for raw in active_labels or ():
        s = _sanitize_backup_label(str(raw))
        if s and s != "snapshot":
            tokens.add(s.lower())

    for rec in _parse_worktree_porcelain_stanzas(primary):
        raw_p = str(rec.get("raw_path") or "")
        if not raw_p or _has_control_chars(raw_p):
            continue
        p = _realpath_path(raw_p)
        if p == primary or rec.get("bare"):
            continue
        if p.name:
            tokens.add(_sanitize_backup_label(p.name).lower())
        br = str(rec.get("branch") or "").strip()
        if br:
            tokens.add(_sanitize_backup_label(br).lower())
            if "/" in br:
                tokens.add(_sanitize_backup_label(br.rsplit("/", 1)[-1]).lower())

    for wt_key, rec in _safe_load_lineage_map(primary).items():
        if not isinstance(rec, dict):
            continue
        status = str(rec.get("status") or "").strip().lower()
        if status in ("removed", "archived", "deleted") or rec.get("active") is False:
            continue
        tokens.add(_sanitize_backup_label(Path(wt_key).name).lower())
        card_uid = str(rec.get("card_uid") or "").strip()
        if card_uid:
            tokens.add(_sanitize_backup_label(card_uid).lower())
    tokens.discard("snapshot")
    return tokens


def list_backup_refs(
    repo_root: Path | str,
    *,
    active_labels: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """List ``refs/cns-backups/*`` safety snapshot refs sorted newest-first."""
    primary = resolve_primary_repo_root(repo_root)
    proc = _run_git(
        primary,
        [
            "for-each-ref",
            "--sort=-creatordate",
            "--format=%(refname)%00%(objectname)%00%(creatordate:iso-strict)%00%(subject)",
            BACKUP_REF_PREFIX,
        ],
    )
    if proc.returncode != 0:
        return []
    active_tokens = _collect_active_backup_tokens(primary, active_labels=active_labels)
    rows: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\x00")
        if len(parts) < 4:
            continue
        ref_name, sha, created_at, subject = parts[0].strip(), parts[1].strip(), parts[2].strip(), parts[3].strip()
        if not ref_name.startswith(f"{BACKUP_REF_PREFIX}/"):
            continue
        short_name = ref_name[len(BACKUP_REF_PREFIX) + 1 :]
        extracted_label = _BACKUP_TS_PREFIX_RE.sub("", short_name).lower()
        belongs_active = any(
            extracted_label == tok or extracted_label.startswith(f"{tok}-") or extracted_label.endswith(f"-{tok}")
            for tok in active_tokens
            if tok
        )
        rows.append(
            {
                "ref": ref_name,
                "name": short_name,
                "label": extracted_label,
                "sha": sha,
                "created_at": created_at,
                "subject": subject,
                "belongs_to_active": belongs_active,
            }
        )
    return rows


def prune_backup_refs(
    repo_root: Path | str,
    *,
    keep_latest: int = 0,
    refs: Sequence[str] | None = None,
    active_labels: Sequence[str] | None = None,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """List (default ``dry_run=True``) or prune ``refs/cns-backups/*`` snapshot refs.

    Refs belonging to an active worktree or race are refused unless ``confirm=True``.
    """
    primary = resolve_primary_repo_root(repo_root)
    keep_n = max(0, int(keep_latest))
    eff_dry_run = bool(dry_run)
    eff_confirm = bool(confirm)
    ref_filter = {str(r).strip() for r in refs if str(r).strip()} if refs is not None else None

    all_refs = list_backup_refs(primary, active_labels=active_labels)
    eligible: list[dict[str, Any]] = []
    pruned: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for idx, row in enumerate(all_refs):
        if ref_filter is not None and row["ref"] not in ref_filter and row["name"] not in ref_filter:
            skipped.append({**row, "reason": "not_selected"})
            continue
        if idx < keep_n:
            skipped.append({**row, "reason": "kept_latest"})
            continue
        gate = evaluate_worktree_safety_gate(
            port_range_valid=True,
            no_port_overlap=True,
            no_symlink_escape=True,
            read_only_mode=False,
            is_write_op=False,
            is_dirty_discard=False,
            backup_ref_verified=True,
            is_active_backup_prune=bool(row["belongs_to_active"]),
            prune_confirmed=eff_confirm,
        )
        if not gate["allow"]:
            skipped.append({**row, "reason": gate["decision"]})
            continue
        eligible.append(row)

    if not eff_dry_run:
        for row in eligible:
            del_proc = _run_git(primary, ["update-ref", "-d", row["ref"], row["sha"]])
            if del_proc.returncode == 0:
                pruned.append(row)
            else:
                err = (del_proc.stderr or del_proc.stdout or "update-ref -d failed").strip()
                skipped.append({**row, "reason": f"prune_failed:{err}"})

    return {
        "dry_run": eff_dry_run,
        "confirm": eff_confirm,
        "eligible": eligible,
        "pruned": pruned,
        "skipped": skipped,
    }


def _clean_dirty_linked_worktree_for_removal(primary: Path, wt_resolved: Path) -> tuple[bool, str | None]:
    """Reset tracked and untracked non-ignored files in a backed-up linked worktree so remove succeeds without --force."""
    if wt_resolved == primary:
        return (False, "refusing_to_clean_primary")
    head_chk = _run_git(wt_resolved, ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"])
    if head_chk.returncode == 0:
        reset_proc = _run_git(wt_resolved, ["reset", "--hard", "HEAD"])
        if reset_proc.returncode != 0:
            return (False, (reset_proc.stderr or reset_proc.stdout or "git reset failed").strip())
    clean_proc = _run_git(wt_resolved, ["clean", "-fd"])
    if clean_proc.returncode != 0:
        return (False, (clean_proc.stderr or clean_proc.stdout or "git clean failed").strip())
    return (True, None)


def discard_worktree(
    repo_root: Path | str,
    worktree_path: Path | str,
    *,
    backup_ref: str | None = None,
    create_snapshot: bool = True,
    label: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Discard a linked worktree safely, refusing dirty removal without a verified ``refs/cns-backups/*`` ref."""
    primary = resolve_primary_repo_root(repo_root)
    wt_resolved = validate_worktree_path(primary, worktree_path)
    if wt_resolved == primary:
        raise WorktreeError(f"Refusing to discard primary checkout {primary}")
    if not wt_resolved.is_dir():
        return {
            "ok": False,
            "decision": "block_missing_worktree",
            "worktree": str(wt_resolved),
            "removed": False,
            "backup_ref": None,
            "backup_sha": None,
        }

    dirty_files, _ = _inspect_porcelain_status(wt_resolved, is_primary=False)
    active_op = detect_active_git_op(wt_resolved)
    is_dirty = bool(dirty_files > 0 or active_op is not None)

    verified_ref: str | None = None
    verified_sha: str | None = None
    if backup_ref is not None and str(backup_ref).strip():
        cand_ref = str(backup_ref).strip()
        verified_sha = _verify_backup_ref(primary, cand_ref)
        if verified_sha is not None:
            verified_ref = cand_ref

    if not confirm:
        return {
            "ok": True,
            "dry_run": True,
            "decision": "would_snapshot_and_remove" if is_dirty else "would_remove_clean",
            "worktree": str(wt_resolved),
            "is_dirty": is_dirty,
            "dirty_files": dirty_files,
            "active_git_op": active_op,
            "removed": False,
            "backup_ref": verified_ref,
            "backup_sha": verified_sha,
        }

    if is_dirty and verified_sha is None:
        if create_snapshot and backup_ref is None:
            snap = snapshot_dirty_worktree(primary, wt_resolved, label=label or wt_resolved.name)
            verified_ref = snap["ref"]
            verified_sha = _verify_backup_ref(primary, verified_ref)

    gate = evaluate_worktree_safety_gate(
        port_range_valid=True,
        no_port_overlap=True,
        no_symlink_escape=True,
        read_only_mode=False,
        is_write_op=False,
        is_dirty_discard=is_dirty,
        backup_ref_verified=(verified_sha is not None),
        is_active_backup_prune=False,
        prune_confirmed=False,
    )
    if not gate["allow"]:
        return {
            "ok": False,
            "dry_run": False,
            "decision": gate["decision"],
            "worktree": str(wt_resolved),
            "is_dirty": is_dirty,
            "dirty_files": dirty_files,
            "active_git_op": active_op,
            "removed": False,
            "backup_ref": verified_ref,
            "backup_sha": verified_sha,
            "error": "Refusing dirty worktree discard without a verified refs/cns-backups/* snapshot",
        }

    if not os.access(wt_resolved, os.W_OK) or bool(
        (_safe_load_lineage_map(primary).get(str(wt_resolved)) or {}).get("read_only")
    ):
        unlock_read_only_worktree(wt_resolved, primary_root=primary)

    if is_dirty:
        cleaned_ok, clean_err = _clean_dirty_linked_worktree_for_removal(primary, wt_resolved)
        if not cleaned_ok:
            return {
                "ok": False,
                "dry_run": False,
                "decision": "remove_failed",
                "worktree": str(wt_resolved),
                "is_dirty": is_dirty,
                "removed": False,
                "backup_ref": verified_ref,
                "backup_sha": verified_sha,
                "error": clean_err,
            }

    rm_proc = _run_git(primary, ["worktree", "remove", str(wt_resolved)])
    if rm_proc.returncode != 0:
        err = (rm_proc.stderr or rm_proc.stdout or "git worktree remove failed").strip()
        return {
            "ok": False,
            "dry_run": False,
            "decision": "remove_failed",
            "worktree": str(wt_resolved),
            "is_dirty": is_dirty,
            "removed": False,
            "backup_ref": verified_ref,
            "backup_sha": verified_sha,
            "error": err,
        }

    _remove_worktree_lineage_entry(primary, wt_resolved)
    return {
        "ok": True,
        "dry_run": False,
        "decision": "allow_safe_operation",
        "worktree": str(wt_resolved),
        "is_dirty": is_dirty,
        "removed": True,
        "backup_ref": verified_ref,
        "backup_sha": verified_sha,
    }


def record_worktree_lineage(
    repo_root: Path | str,
    worktree_path: Path | str,
    *,
    base_commit: str | None = None,
    parent_branch: str | None = None,
    card_uid: str | None = None,
    port_base: int | None = None,
    port_span: int | None = None,
    port_end: int | None = None,
    read_only: bool | None = None,
) -> dict[str, Any]:
    """Atomically record ``forked_from`` lineage metadata into ``.cns-local/worktree_lineage.json`` (0o600)."""
    primary = resolve_primary_repo_root(repo_root)
    wt_resolved = validate_worktree_path(primary, worktree_path)

    eff_parent = _resolve_parent_branch_for_base(
        primary,
        "HEAD",
        explicit_parent_branch=parent_branch,
    )

    eff_base: str | None = None
    if base_commit is not None and str(base_commit).strip():
        clean_base = str(base_commit).strip()
        if _has_control_chars(clean_base) or clean_base.startswith("-"):
            raise WorktreeError(f"Invalid base_commit {base_commit!r}")
        chk = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{clean_base}^{{commit}}"])
        eff_base = chk.stdout.strip() if (chk.returncode == 0 and chk.stdout.strip()) else clean_base
    elif wt_resolved.is_dir():
        head_proc = _run_git(wt_resolved, ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"])
        head_sha = head_proc.stdout.strip() if head_proc.returncode == 0 else ""
        if head_sha and eff_parent:
            mb_proc = _run_git(primary, ["merge-base", eff_parent, head_sha])
            if mb_proc.returncode == 0 and mb_proc.stdout.strip():
                eff_base = mb_proc.stdout.strip()
        if not eff_base and head_sha:
            eff_base = head_sha

    clean_uid: str | None = None
    if card_uid is not None and str(card_uid).strip():
        clean_uid = str(card_uid).strip()
        if _has_control_chars(clean_uid):
            raise WorktreeError(f"Invalid card_uid {card_uid!r}")

    with worktree_lineage_lock(primary):
        data = load_worktree_lineage(primary)
        wt_key = str(wt_resolved)
        prev = data["worktrees"].get(wt_key) if isinstance(data["worktrees"].get(wt_key), dict) else {}
        entry: dict[str, Any] = {
            "worktree": wt_key,
            "base_commit": eff_base,
            "parent_branch": eff_parent,
            "card_uid": clean_uid,
            "recorded_at": _utc_iso(),
        }
        eff_pb = port_base if port_base is not None else prev.get("port_base")
        eff_ps = port_span if port_span is not None else prev.get("port_span")
        eff_pe = port_end if port_end is not None else prev.get("port_end")
        if eff_pb is not None:
            entry["port_base"] = int(eff_pb)
        if eff_ps is not None:
            entry["port_span"] = int(eff_ps)
        if eff_pe is not None:
            entry["port_end"] = int(eff_pe)
        elif eff_pb is not None and eff_ps is not None:
            entry["port_end"] = int(eff_pb) + int(eff_ps) - 1
        eff_ro = read_only if read_only is not None else prev.get("read_only", False)
        entry["read_only"] = bool(eff_ro)
        data["worktrees"][wt_key] = entry
        _write_json_atomic(worktree_lineage_path(primary), data, mode=0o600)
    t1 = _tier1_lineage_store(primary)
    if t1 is not None:
        try:
            t1.upsert_worktree_lineage(wt_key, entry)
        finally:
            t1.close()
    return {
        "base_commit": eff_base,
        "parent_branch": eff_parent,
        "card_uid": clean_uid,
    }


def _validate_decision_ref_id(decision_id: str) -> str:
    clean = str(decision_id or "").strip()
    if (
        not clean
        or _has_control_chars(clean)
        or "/" in clean
        or "\\" in clean
        or ".." in clean
        or clean.startswith("-")
        or clean.startswith(".")
        or clean.endswith(".")
        or not _SAFE_TOKEN_RE.fullmatch(clean)
    ):
        raise WorktreeError(f"Invalid decision_id {decision_id!r} for pre-decision ref")
    return clean


def get_workspace_capabilities(repo_root_or_provider: Any) -> Any:
    """Return ``WorkspaceCapabilities`` for a repository path or storage/workspace provider."""
    try:
        if __package__:
            from .cns_storage_leases import WorkspaceCapabilities, default_workspace_capabilities
        else:  # pragma: no cover
            from cns_storage_leases import WorkspaceCapabilities, default_workspace_capabilities  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        return None

    if hasattr(repo_root_or_provider, "workspace_capabilities") and callable(
        repo_root_or_provider.workspace_capabilities
    ):
        caps = repo_root_or_provider.workspace_capabilities()
        if isinstance(caps, WorkspaceCapabilities):
            return caps

    if hasattr(repo_root_or_provider, "capabilities") and callable(
        repo_root_or_provider.capabilities
    ):
        caps = repo_root_or_provider.capabilities()
        if isinstance(caps, WorkspaceCapabilities):
            return caps
        if hasattr(caps, "supports_worktrees"):
            return default_workspace_capabilities(bool(getattr(caps, "supports_worktrees")))

    primary = resolve_primary_repo_root(repo_root_or_provider)
    has_git = resolve_git_common_dir(primary) is not None
    return default_workspace_capabilities(has_git)


def pre_decision_ref_name(decision_id: str) -> str:
    """Return canonical Git ref ``refs/cns/pre-decision/<DEC-ID>``."""
    return f"{PRE_DECISION_REF_PREFIX}/{_validate_decision_ref_id(decision_id)}"


def resolve_pre_decision_ref(repo_root: Path | str, decision_id: str) -> str | None:
    """Return the commit SHA pointed to by ``refs/cns/pre-decision/<DEC-ID>`` (dual-reading ``refs/eos/pre-decision/*``)."""
    primary = resolve_primary_repo_root(repo_root)
    clean_dec = _validate_decision_ref_id(decision_id)
    canon_ref = f"{PRE_DECISION_REF_PREFIX}/{clean_dec}"
    legacy_ref = f"{LEGACY_PRE_DECISION_REF_PREFIX}/{clean_dec}"
    for ref_name in (canon_ref, legacy_ref):
        proc = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{ref_name}^{{commit}}"])
        if proc.returncode == 0:
            sha = proc.stdout.strip()
            if sha:
                return sha
    return None


def stamp_pre_decision_ref(
    repo_root: Path | str,
    decision_id: str,
    *,
    target_sha: str = "HEAD",
) -> dict[str, Any]:
    """Atomically stamp ``refs/eos/pre-decision/<DEC-ID>`` under ``worktree_lineage_lock``."""
    primary = resolve_primary_repo_root(repo_root)
    clean_dec = _validate_decision_ref_id(decision_id)
    ref_name = pre_decision_ref_name(clean_dec)
    clean_target = str(target_sha or "HEAD").strip()
    if not clean_target or _has_control_chars(clean_target) or clean_target.startswith("-"):
        raise WorktreeError(f"Invalid target_sha {target_sha!r}")

    if resolve_git_common_dir(primary) is None:
        return {"ok": False, "decision_id": clean_dec, "ref": ref_name, "sha": None, "reason": "not_a_git_repo"}

    with worktree_lineage_lock(primary):
        rev = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{clean_target}^{{commit}}"])
        if rev.returncode != 0 or not rev.stdout.strip():
            return {
                "ok": False,
                "decision_id": clean_dec,
                "ref": ref_name,
                "sha": None,
                "reason": "unresolvable_target_commit",
            }
        sha = rev.stdout.strip()
        upd = _run_git(primary, ["update-ref", ref_name, sha])
        if upd.returncode != 0:
            err = (upd.stderr or upd.stdout or "git update-ref failed").strip()
            return {
                "ok": False,
                "decision_id": clean_dec,
                "ref": ref_name,
                "sha": None,
                "reason": err,
            }
    return {
        "ok": True,
        "decision_id": clean_dec,
        "ref": ref_name,
        "sha": sha,
    }


def get_worktree_lineage(repo_root: Path | str, worktree_path: Path | str) -> dict[str, Any] | None:
    """Return recorded ``forked_from`` metadata for ``worktree_path``, or None if absent."""
    primary = resolve_primary_repo_root(repo_root)
    wt_resolved = _realpath_path(worktree_path)
    wt_key = str(wt_resolved)
    t1 = _tier1_lineage_store(primary)
    if t1 is not None:
        try:
            rec_sql = t1.get_worktree_lineage(wt_key)
            if isinstance(rec_sql, dict):
                return {
                    "base_commit": rec_sql.get("base_commit"),
                    "parent_branch": rec_sql.get("parent_branch"),
                    "card_uid": rec_sql.get("card_uid"),
                }
        finally:
            t1.close()
    data = load_worktree_lineage(primary)
    rec = data["worktrees"].get(wt_key)
    if not isinstance(rec, dict):
        return None
    return {
        "base_commit": rec.get("base_commit"),
        "parent_branch": rec.get("parent_branch"),
        "card_uid": rec.get("card_uid"),
    }


def _safe_load_lineage_map(primary: Path) -> dict[str, dict[str, Any]]:
    try:
        return load_worktree_lineage(primary).get("worktrees", {})
    except WorktreeError:
        return {}


def discover_worktrees(
    repo_root: Path | str,
    *,
    target_branch: str | None = None,
    workspace_provider: Any = None,
) -> list[dict[str, Any]]:
    """Discover all registered worktrees sharing ``--git-common-dir`` with ``repo_root``."""
    if workspace_provider is not None:
        ws_caps = get_workspace_capabilities(workspace_provider)
        if ws_caps is not None and not ws_caps.supports_worktrees:
            return []
    primary = resolve_primary_repo_root(repo_root)
    primary_common = resolve_git_common_dir(primary)
    if primary_common is None:
        return []

    stanzas = _parse_worktree_porcelain_stanzas(primary)
    eff_target = resolve_default_target_branch(primary, target_branch)
    eff_target_sha = ""
    if eff_target:
        tsha_proc = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{eff_target}^{{commit}}"])
        if tsha_proc.returncode == 0:
            eff_target_sha = tsha_proc.stdout.strip()
    cfg = get_worktree_settings(primary)
    branch_prefix = str(cfg.get("branch_prefix") or DEFAULT_BRANCH_PREFIX).strip() or DEFAULT_BRANCH_PREFIX
    lineage_map = _safe_load_lineage_map(primary)

    results: list[dict[str, Any]] = []
    for rec in stanzas:
        raw_path = str(rec["raw_path"])
        if _has_control_chars(raw_path):
            continue
        wt_path = _realpath_path(raw_path)
        exists = wt_path.is_dir()
        git_entry = wt_path / ".git"
        if git_entry.is_file():
            git_entry_type = "file"
        elif git_entry.is_dir():
            git_entry_type = "dir"
        else:
            git_entry_type = "missing"

        is_primary = bool(rec["index"] == 0 and not rec["bare"]) or (wt_path == primary and git_entry_type == "dir")
        is_linked = bool(not is_primary and not rec["bare"])

        shares_common = False
        active_op: str | None = None
        if exists and not rec["bare"]:
            fast_git_dir, fast_common_dir = _fast_resolve_worktree_git_dirs(wt_path)
            if fast_common_dir is not None:
                shares_common = fast_common_dir == primary_common
            else:
                wt_common = resolve_git_common_dir(wt_path)
                shares_common = wt_common is not None and wt_common == primary_common
            if fast_git_dir is not None:
                active_op = _detect_active_git_op_in_dir(fast_git_dir)
            else:
                active_op = detect_active_git_op(wt_path)
        dirty_count, dirty_eos_files = (
            _inspect_porcelain_status(wt_path, is_primary=is_primary)
            if exists and not rec["bare"]
            else (0, [])
        )

        ahead_commits = 0
        head_sha = rec["head_sha"]
        if eff_target and head_sha and not rec["bare"]:
            if eff_target_sha and head_sha == eff_target_sha:
                ahead_commits = 0
            else:
                cnt_proc = _run_git(primary, ["rev-list", "--count", f"{eff_target}..{head_sha}"])
                if cnt_proc.returncode == 0:
                    try:
                        ahead_commits = max(0, int(cnt_proc.stdout.strip() or "0"))
                    except ValueError:
                        ahead_commits = 0

        provider = classify_worktree_provider(wt_path, rec["branch"], branch_prefix=branch_prefix)
        forked_from: dict[str, Any] | None = None
        lin_rec = lineage_map.get(str(wt_path))
        if isinstance(lin_rec, dict):
            forked_from = {
                "base_commit": lin_rec.get("base_commit"),
                "parent_branch": lin_rec.get("parent_branch"),
                "card_uid": lin_rec.get("card_uid"),
            }
        elif is_linked and eff_target and head_sha:
            if eff_target_sha and head_sha == eff_target_sha:
                forked_from = {
                    "base_commit": eff_target_sha,
                    "parent_branch": eff_target,
                    "card_uid": None,
                }
            else:
                mb_proc = _run_git(primary, ["merge-base", eff_target, head_sha])
                if mb_proc.returncode == 0 and mb_proc.stdout.strip():
                    forked_from = {
                        "base_commit": mb_proc.stdout.strip(),
                        "parent_branch": eff_target,
                        "card_uid": None,
                    }
        results.append(
            {
                "path": str(wt_path),
                "raw_path": raw_path,
                "exists": exists,
                "is_primary": is_primary,
                "is_linked": is_linked,
                "git_entry_type": git_entry_type,
                "shares_common_dir": shares_common,
                "head_sha": head_sha,
                "branch": rec["branch"],
                "branch_ref": rec["branch_ref"],
                "detached": bool(rec["detached"]),
                "bare": bool(rec["bare"]),
                "locked": bool(rec["locked"]),
                "lock_reason": rec["lock_reason"],
                "prunable": bool(rec["prunable"]),
                "prunable_reason": rec["prunable_reason"],
                "provider": provider,
                "active_git_op": active_op,
                "in_progress_git_op": active_op is not None,
                "dirty_files": dirty_count,
                "is_dirty": bool(dirty_count > 0 or active_op is not None),
                "ahead_commits": ahead_commits,
                "target_branch": eff_target,
                "split_brain_eos_diff": bool(is_linked and len(dirty_eos_files) > 0),
                "dirty_eos_files": dirty_eos_files,
                "forked_from": forked_from,
                "port_base": lin_rec.get("port_base") if isinstance(lin_rec, dict) else None,
                "port_span": lin_rec.get("port_span") if isinstance(lin_rec, dict) else None,
                "port_end": lin_rec.get("port_end") if isinstance(lin_rec, dict) else None,
                "read_only": bool(lin_rec.get("read_only", False)) if isinstance(lin_rec, dict) else False,
            }
        )
    return results


def _reject_unsafe_raw_worktree_input(raw_path: Path | str, *, label: str = "worktree path") -> str:
    if raw_path is None:
        raise WorktreeError(f"{label} must not be None")
    raw = str(raw_path).strip()
    if not raw:
        raise WorktreeError(f"{label} must not be empty")
    if _has_control_chars(raw):
        raise WorktreeError(f"{label} contains forbidden control characters")
    if raw.startswith("~"):
        raise WorktreeError(f"{label} must not use '~' home expansion: {raw!r}")
    parts = [p for p in re.split(r"[/\\]+", raw) if p]
    if ".." in parts or ".." in Path(raw).parts:
        raise WorktreeError(f"{label} must not contain '..' traversal: {raw!r}")
    return raw


def validate_worktree_path(repo_root: Path | str, candidate_path: Path | str) -> Path:
    """Validate ``candidate_path`` via ``cns_diff.is_path_inside_worktree_boundary()`` and ``--git-common-dir``."""
    raw = _reject_unsafe_raw_worktree_input(candidate_path, label="worktree path")
    primary = resolve_primary_repo_root(repo_root)
    primary_common = resolve_git_common_dir(primary)
    if primary_common is None:
        raise WorktreeError(f"Repository {primary} has no valid git common dir")

    cand_obj = Path(raw)
    if not cand_obj.is_absolute():
        cand_obj = primary / cand_obj
    resolved_cand = _realpath_path(cand_obj)

    if not cns_diff.is_path_inside_worktree_boundary(primary, resolved_cand):
        raise WorktreeError(f"Worktree path {raw!r} is outside registered worktree boundary for {primary}")

    if resolved_cand.exists():
        cand_common = resolve_git_common_dir(resolved_cand)
        if cand_common is None or cand_common != primary_common:
            raise WorktreeError(
                f"Worktree path {raw!r} does not share --git-common-dir with primary checkout {primary}"
            )
    return resolved_cand


def detect_current_linked_worktree(
    cwd: Path | str,
    primary_root: Path | str | None = None,
) -> dict[str, Any] | None:
    """Auto-detect if ``cwd`` sits inside a registered linked worktree (for IDE auto-bind)."""
    cwd_path = _coerce_existing_dir(cwd)
    if not cwd_path.is_dir():
        return None
    primary = resolve_primary_repo_root(primary_root if primary_root is not None else cwd_path)
    primary_common = resolve_git_common_dir(primary)
    cwd_common = resolve_git_common_dir(cwd_path)
    if primary_common is None or cwd_common is None or cwd_common != primary_common:
        return None

    for wt in discover_worktrees(primary):
        if not wt["is_linked"] or not wt["exists"]:
            continue
        wt_root = Path(wt["path"])
        if cwd_path == wt_root or cwd_path.is_relative_to(wt_root):
            return wt
    return None


def _validate_git_branch_name(branch: str) -> str:
    clean = str(branch or "").strip()
    if (
        not clean
        or _has_control_chars(clean)
        or any(ch.isspace() for ch in clean)
        or clean.startswith(("/", "-"))
        or clean.endswith(("/", "."))
        or clean.endswith(".lock")
        or ".." in clean
        or "//" in clean
        or "@{" in clean
        or any(ch in clean for ch in ("~", "^", ":", "?", "*", "[", "\\"))
    ):
        raise WorktreeError(f"Invalid git branch name {branch!r}")
    return clean


def _validate_safe_id_token(value: str, label: str) -> str:
    clean = str(value or "").strip()
    if not clean or _has_control_chars(clean) or "/" in clean or "\\" in clean or ".." in clean:
        raise WorktreeError(f"Invalid {label} {value!r}")
    if not _SAFE_TOKEN_RE.match(clean):
        raise WorktreeError(f"Invalid {label} {value!r}: allowed characters [A-Za-z0-9._-]")
    return clean


def _is_secret_or_env_relpath(rel_path: str, *, include_env_variants: bool = True) -> bool:
    """Return True if any path segment matches secret, credential, key, or internal CNS/Git dirs."""
    norm = str(rel_path or "").strip().replace("\\", "/")
    if not norm:
        return False
    parts = [p.lower() for p in norm.split("/") if p]
    for seg in parts:
        if seg in _FORBIDDEN_ALLOWLIST_PREFIXES or seg in _COW_SECRET_EXACT_NAMES:
            if not include_env_variants and seg == ".env":
                continue
            return True
        if include_env_variants and seg.startswith(".env."):
            return True
        if seg.endswith(_COW_SECRET_SUFFIXES):
            return True
    return False


def _validate_allowlist_entry(raw_entry: str) -> str:
    if _has_control_chars(raw_entry):
        raise WorktreeError(f"Allowlist entry contains control characters: {raw_entry!r}")
    norm = raw_entry.strip().replace("\\", "/")
    if not norm:
        raise WorktreeError("Allowlist entry must not be empty")
    if norm.startswith("/") or norm.startswith("~") or _WINDOWS_DRIVE_RE.match(norm):
        raise WorktreeError(f"Allowlist entry must be repo-relative (got {raw_entry!r})")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.rstrip("/")
    if not norm or norm == ".":
        raise WorktreeError(f"Allowlist entry must name a concrete subpath (got {raw_entry!r})")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in ("..", ".") for p in parts):
        raise WorktreeError(f"Allowlist entry contains forbidden path traversal: {raw_entry!r}")
    if any(p.lower() in _FORBIDDEN_ALLOWLIST_PREFIXES for p in parts) or _is_secret_or_env_relpath(
        norm, include_env_variants=False
    ):
        raise WorktreeError(f"Allowlist entry targets forbidden CNS/Git/secret path: {raw_entry!r}")
    return "/".join(parts)


def _assert_no_symlinks_under(root: Path, rel_parts: list[str], *, label: str) -> Path:
    resolved_root = _realpath_path(root)
    cur = root
    for part in rel_parts:
        cur = cur / part
        if cur.is_symlink():
            raise WorktreeError(f"Refusing symlink component in {label}: {cur}")
    if cur.exists():
        resolved_cur = _realpath_path(cur)
        if not resolved_cur.is_relative_to(resolved_root):
            raise WorktreeError(f"Path {cur} escapes root {resolved_root}")
        if resolved_cur.is_dir():
            for dirpath, dirnames, filenames in os.walk(resolved_cur, followlinks=False):
                dp = Path(dirpath)
                if dp.is_symlink():
                    raise WorktreeError(f"Refusing symlink directory in {label}: {dp}")
                for dname in dirnames:
                    dpath = dp / dname
                    if dpath.is_symlink():
                        raise WorktreeError(f"Refusing symlink directory in {label}: {dpath}")
                for fname in filenames:
                    fpath = dp / fname
                    if fpath.is_symlink():
                        raise WorktreeError(f"Refusing symlink file in {label}: {fpath}")
                    if not _realpath_path(fpath).is_relative_to(resolved_root):
                        raise WorktreeError(f"File {fpath} escapes root {resolved_root}")
    return cur


def sync_worktree_env_allowlist(
    primary_root: Path | str,
    worktree_path: Path | str,
) -> dict[str, Any]:
    """Safely copy allowlisted non-secret local env paths from ``primary_root`` to ``worktree_path``.

    Reads ``<primary_root>/.eos-local/worktree_env_allowlist`` strictly from the
    primary checkout, rejects symlinks on any path component, rejects traversal /
    absolute paths / ``.git`` / ``_eos`` / ``.eos-board`` / ``.eos-local``,
    and copies regular files/directories without overwriting existing targets.
    """
    primary = resolve_primary_repo_root(primary_root)
    wt_resolved = validate_worktree_path(primary, worktree_path)
    if not wt_resolved.is_dir():
        raise WorktreeError(f"Target worktree directory does not exist: {wt_resolved}")

    cns_local = _resolve_safe_worktree_local_dir(primary)
    allowlist_file = cns_local / "worktree_env_allowlist"
    if allowlist_file.is_symlink():
        raise WorktreeError(f"Refusing symlinked worktree_env_allowlist: {allowlist_file}")
    if not allowlist_file.exists():
        return {"present": False, "copied": [], "skipped": []}
    if not allowlist_file.is_file():
        raise WorktreeError(f"worktree_env_allowlist is not a regular file: {allowlist_file}")
    if not _realpath_path(allowlist_file).is_relative_to(_realpath_path(cns_local)):
        raise WorktreeError(f"worktree_env_allowlist resolves outside {cns_local.name}: {allowlist_file}")

    raw_text = _read_utf8_text(allowlist_file)
    validated_entries: list[tuple[str, Path, Path]] = []
    seen: set[str] = set()
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        rel = _validate_allowlist_entry(stripped)
        if rel in seen:
            continue
        seen.add(rel)
        parts = rel.split("/")
        src = _assert_no_symlinks_under(primary, parts, label=f"allowlist source {rel!r}")
        dst = _assert_no_symlinks_under(wt_resolved, parts, label=f"allowlist destination {rel!r}")
        validated_entries.append((rel, src, dst))

    copied: list[str] = []
    skipped: list[dict[str, str]] = []
    for rel, src, dst in validated_entries:
        if not src.exists():
            skipped.append({"entry": rel, "reason": "missing"})
            continue
        if src.is_file():
            if dst.exists() or dst.is_symlink():
                skipped.append({"entry": rel, "reason": "exists"})
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst, follow_symlinks=False)
            copied.append(rel)
        elif src.is_dir():
            copied_any = False
            skipped_any = False
            for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
                dp = Path(dirpath)
                dirnames[:] = [
                    d
                    for d in dirnames
                    if not (dp / d).is_symlink()
                    and not _is_secret_or_env_relpath(
                        (dp / d).relative_to(primary).as_posix(),
                        include_env_variants=True,
                    )
                ]
                rel_sub = dp.relative_to(src)
                dst_dir = dst / rel_sub
                dst_dir.mkdir(parents=True, exist_ok=True)
                for fname in filenames:
                    src_file = dp / fname
                    if _is_secret_or_env_relpath(
                        src_file.relative_to(primary).as_posix(),
                        include_env_variants=True,
                    ):
                        skipped_any = True
                        continue
                    dst_file = dst_dir / fname
                    if dst_file.exists() or dst_file.is_symlink():
                        skipped_any = True
                        continue
                    if src_file.is_file() and not src_file.is_symlink():
                        shutil.copy2(src_file, dst_file, follow_symlinks=False)
                        copied_any = True
            if copied_any:
                copied.append(rel)
            elif skipped_any:
                skipped.append({"entry": rel, "reason": "exists"})
        else:
            skipped.append({"entry": rel, "reason": "unsupported_type"})

    return {"present": True, "copied": copied, "skipped": skipped}


def _validate_cow_seed_lexical_path(raw_entry: Any) -> str:
    """Validate lexical safety of a single ``seed_paths`` entry before any filesystem access."""
    if not isinstance(raw_entry, str):
        raise WorktreeError(f"COW seed path must be a string (got {type(raw_entry).__name__})")
    if _has_control_chars(raw_entry):
        raise WorktreeError(f"COW seed path contains control characters: {raw_entry!r}")
    stripped = raw_entry.strip()
    if not stripped:
        raise WorktreeError("COW seed path must not be empty")
    if stripped.startswith("-"):
        raise WorktreeError(f"COW seed path must not start with '-': {raw_entry!r}")
    norm = stripped.replace("\\", "/")
    if norm.startswith("/") or norm.startswith("~") or _WINDOWS_DRIVE_RE.match(norm):
        raise WorktreeError(f"COW seed path must be repo-relative (got {raw_entry!r})")
    if any(ch in norm for ch in _COW_GLOB_CHARS):
        raise WorktreeError(f"COW seed path must not contain glob wildcards: {raw_entry!r}")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.rstrip("/")
    if not norm or norm == ".":
        raise WorktreeError(f"COW seed path must name a concrete subpath (got {raw_entry!r})")
    if norm.startswith("-"):
        raise WorktreeError(f"COW seed path must not start with '-': {raw_entry!r}")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in ("..", ".") for p in parts):
        raise WorktreeError(f"COW seed path contains forbidden traversal: {raw_entry!r}")
    return "/".join(parts)


def _cow_copy_regular_file(
    src_file: Path,
    dst_file: Path,
    *,
    allow_fallback: bool,
) -> tuple[str, bool]:
    """Copy a single regular file using OS COW clone, falling back to ``shutil.copy2`` if allowed."""
    cmd = (
        ["cp", "-c", "--", str(src_file), str(dst_file)]
        if sys.platform == "darwin"
        else ["cp", "--reflink=always", "--", str(src_file), str(dst_file)]
    )
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
            timeout=30.0,
        )
        if proc.returncode == 0:
            return ("cow", True)
    except (OSError, subprocess.SubprocessError):
        pass
    if allow_fallback:
        shutil.copy2(src_file, dst_file, follow_symlinks=False)
        return ("fallback", True)
    return ("failed", False)


def _cow_copy_directory(
    src_dir: Path,
    dst_dir: Path,
    *,
    allow_fallback: bool,
) -> tuple[str, bool]:
    """Clone a symlink-free, secret-scrubbed directory in a single recursive OS CoW call.

    Uses ``cp -cR`` (APFS ``clonefile``) on macOS and ``cp -a --reflink=auto``
    (or ``--reflink=always`` when ``allow_fallback=False``) on Linux.
    ``dst_dir`` must NOT already exist when invoking this helper.
    """
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        cmd = ["cp", "-cR", "--", str(src_dir), str(dst_dir)]
    else:
        reflink_flag = "--reflink=auto" if allow_fallback else "--reflink=always"
        cmd = ["cp", "-a", reflink_flag, "--", str(src_dir), str(dst_dir)]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
            timeout=120.0,
        )
        if proc.returncode == 0:
            return ("cow", True)
    except (OSError, subprocess.SubprocessError):
        pass
    if allow_fallback:
        shutil.copytree(src_dir, dst_dir, symlinks=False, dirs_exist_ok=True)
        return ("fallback", True)
    return ("failed", False)


def _audit_cow_directory(
    src_base: Path,
    src_entry: Path,
    resolved_src_root: Path,
) -> dict[str, Any]:
    """Audit a directory tree once for symlinks, secrets, escapes, and stat digest."""
    hasher = hashlib.sha256()
    eligible_files = 0
    has_dirty = False
    skipped: list[dict[str, str]] = []
    blocked_secrets: list[str] = []
    skipped_any = False

    for dirpath, dirnames, filenames in os.walk(src_entry, followlinks=False):
        dp = Path(dirpath)
        if dp.is_symlink() or not _realpath_path(dp).is_relative_to(resolved_src_root):
            has_dirty = True
            skipped_any = True
            dirnames[:] = []
            continue

        dirnames.sort()
        filenames.sort()
        rel_dp = dp.relative_to(src_entry).as_posix()
        hasher.update(f"D:{rel_dp}\n".encode("utf-8", errors="surrogateescape"))

        kept_dirs: list[str] = []
        for dname in dirnames:
            dpath = dp / dname
            sub_rel = dpath.relative_to(src_base).as_posix()
            if dpath.is_symlink():
                skipped.append({"entry": sub_rel, "reason": "symlink"})
                has_dirty = True
                skipped_any = True
                continue
            if _is_secret_or_env_relpath(sub_rel, include_env_variants=True):
                skipped.append({"entry": sub_rel, "reason": "secret_or_env_blocked"})
                blocked_secrets.append(sub_rel)
                has_dirty = True
                skipped_any = True
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in filenames:
            src_file = dp / fname
            file_rel = src_file.relative_to(src_base).as_posix()
            try:
                fst = os.lstat(src_file)
            except OSError:
                skipped.append({"entry": file_rel, "reason": "missing"})
                has_dirty = True
                skipped_any = True
                continue
            if stat.S_ISLNK(fst.st_mode):
                skipped.append({"entry": file_rel, "reason": "symlink"})
                has_dirty = True
                skipped_any = True
                continue
            if not stat.S_ISREG(fst.st_mode):
                skipped.append({"entry": file_rel, "reason": "non_regular"})
                has_dirty = True
                skipped_any = True
                continue
            if _is_secret_or_env_relpath(file_rel, include_env_variants=True):
                skipped.append({"entry": file_rel, "reason": "secret_or_env_blocked"})
                blocked_secrets.append(file_rel)
                has_dirty = True
                skipped_any = True
                continue
            if not _realpath_path(src_file).is_relative_to(resolved_src_root):
                skipped.append({"entry": file_rel, "reason": "symlink_escape"})
                has_dirty = True
                skipped_any = True
                continue
            eligible_files += 1
            rel_f = src_file.relative_to(src_entry).as_posix()
            hasher.update(
                f"F:{rel_f}:{fst.st_size}:{fst.st_mtime_ns}\n".encode(
                    "utf-8", errors="surrogateescape"
                )
            )

    return {
        "eligible_files": eligible_files,
        "has_dirty": has_dirty,
        "skipped": skipped,
        "blocked_secrets": blocked_secrets,
        "skipped_any": skipped_any,
        "snapshot_digest": hasher.hexdigest(),
    }


def _resolve_safe_warm_cache_root(
    src_base: Path,
    warm_cache_dir: Path | str | None,
) -> Path:
    """Resolve and confine the warm-cache directory without following symlinks."""
    if warm_cache_dir is not None:
        base = Path(warm_cache_dir).expanduser()
        if base.is_symlink():
            raise WorktreeError(f"Refusing symlinked warm_cache_dir: {base}")
        base.mkdir(parents=True, exist_ok=True)
        return base
    cns_local = src_base / ".cns-local"
    if cns_local.is_symlink():
        raise WorktreeError(f"Refusing symlinked .cns-local directory: {cns_local}")
    wc_root = cns_local / "warm-cache"
    if wc_root.is_symlink():
        raise WorktreeError(f"Refusing symlinked warm-cache directory: {wc_root}")
    wc_root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(wc_root, 0o700)
    except OSError:
        pass
    return wc_root


def _ensure_scrubbed_warm_cache_snapshot(
    src_base: Path,
    src_entry: Path,
    rel: str,
    audit: dict[str, Any],
    *,
    resolved_src_root: Path,
    warm_cache_dir: Path | str | None,
    allow_fallback: bool,
) -> tuple[Path | None, bool, bool, int, int]:
    """Ensure a symlink-free, secret-scrubbed warm-cache snapshot exists for ``src_entry``.

    Returns ``(snapshot_dir_or_none, cache_hit, built_now, scrub_cow_files, scrub_fallback_files)``.
    """
    wc_root = _resolve_safe_warm_cache_root(src_base, warm_cache_dir)
    digest16 = str(audit["snapshot_digest"])[:16]
    rel_key = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:8]
    snap_bundle = wc_root / f"{digest16}-{rel_key}"
    snap_dir = snap_bundle / "tree"
    manifest_path = snap_bundle / "manifest.json"

    if (
        not snap_bundle.is_symlink()
        and not snap_dir.is_symlink()
        and not manifest_path.is_symlink()
        and snap_dir.is_dir()
        and manifest_path.is_file()
    ):
        try:
            meta = json.loads(_read_utf8_text(manifest_path))
            if (
                isinstance(meta, dict)
                and meta.get("snapshot_digest") == audit["snapshot_digest"]
                and meta.get("rel") == rel
                and meta.get("scrubbed") is True
            ):
                return snap_dir, True, False, 0, 0
        except (OSError, ValueError, TypeError):
            pass

    if snap_bundle.is_symlink():
        raise WorktreeError(f"Refusing symlinked warm-cache snapshot: {snap_bundle}")
    snap_bundle.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(snap_bundle, 0o700)
    except OSError:
        pass
    stage_dir = (snap_bundle / f".stage-{os.getpid()}-{time.time_ns()}").resolve()
    stage_dir.mkdir(parents=True, exist_ok=True)

    scrub_cow = 0
    scrub_fb = 0
    try:
        for dirpath, dirnames, filenames in os.walk(src_entry, followlinks=False):
            dp = Path(dirpath)
            if dp.is_symlink() or not _realpath_path(dp).is_relative_to(resolved_src_root):
                dirnames[:] = []
                continue
            dirnames[:] = [
                d
                for d in dirnames
                if not (dp / d).is_symlink()
                and not _is_secret_or_env_relpath(
                    (dp / d).relative_to(src_base).as_posix(),
                    include_env_variants=True,
                )
            ]
            rel_sub = dp.relative_to(src_entry)
            dst_sub = stage_dir / rel_sub
            dst_sub.mkdir(parents=True, exist_ok=True)
            for fname in filenames:
                src_file = dp / fname
                file_rel = src_file.relative_to(src_base).as_posix()
                try:
                    fst = os.lstat(src_file)
                except OSError:
                    continue
                if stat.S_ISLNK(fst.st_mode) or not stat.S_ISREG(fst.st_mode):
                    continue
                if _is_secret_or_env_relpath(file_rel, include_env_variants=True):
                    continue
                if not _realpath_path(src_file).is_relative_to(resolved_src_root):
                    continue
                mode_used, ok_copy = _cow_copy_regular_file(
                    src_file, dst_sub / fname, allow_fallback=allow_fallback
                )
                if not ok_copy:
                    return None, False, False, scrub_cow, scrub_fb
                if mode_used == "cow":
                    scrub_cow += 1
                else:
                    scrub_fb += 1

        if not snap_dir.exists():
            try:
                os.replace(stage_dir, snap_dir)
            except OSError:
                if not snap_dir.is_dir():
                    raise
        manifest_payload = {
            "snapshot_digest": audit["snapshot_digest"],
            "rel": rel,
            "scrubbed": True,
            "eligible_files": audit["eligible_files"],
            "blocked_secrets": audit["blocked_secrets"],
        }
        _write_json_atomic(manifest_path, manifest_payload, mode=0o600)
        return snap_dir, False, True, scrub_cow, scrub_fb
    finally:
        if (
            stage_dir.exists()
            and not stage_dir.is_symlink()
            and stage_dir.parent == snap_bundle.resolve()
        ):
            shutil.rmtree(str(stage_dir), ignore_errors=True)


def _merge_cloned_dir_no_overwrite(
    cloned_src: Path,
    dst_entry: Path,
    src_base: Path,
    rel: str,
) -> tuple[bool, int, list[dict[str, str]]]:
    """Move non-existing entries from a single-shot cloned staging dir into ``dst_entry``."""
    moved_any = False
    skipped_items: list[dict[str, str]] = []
    moved_count = 0
    for dirpath, dirnames, filenames in os.walk(cloned_src, followlinks=False):
        dp = Path(dirpath)
        rel_sub = dp.relative_to(cloned_src)
        target_dir = dst_entry / rel_sub
        if target_dir.is_symlink():
            dirnames[:] = []
            continue
        target_dir.mkdir(parents=True, exist_ok=True)
        for fname in filenames:
            sfile = dp / fname
            dfile = target_dir / fname
            file_rel = f"{rel}/{(rel_sub / fname).as_posix()}" if str(rel_sub) != "." else f"{rel}/{fname}"
            if dfile.exists() or dfile.is_symlink():
                skipped_items.append({"entry": file_rel, "reason": "exists"})
                continue
            os.replace(sfile, dfile)
            moved_count += 1
            moved_any = True
    return moved_any, moved_count, skipped_items


def seed_worktree_cow(
    src_root: Path | str,
    dst_worktree: Path | str,
    seed_paths: Sequence[str] | None,
    *,
    clone_mode: str = "standard",
    repo_trusted: bool = True,
    allow_fallback: bool = True,
    warm_cache_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Safely seed non-secret directories/files into a linked worktree via single-shot OS CoW.

    100% no-op unless ``clone_mode == "cow"`` and ``seed_paths`` is non-empty.
    Clean directories are cloned directly via a single recursive OS CoW call
    (``cp -cR`` on macOS / ``cp -a --reflink=auto`` on Linux). Directories
    containing symlinks, non-regular entries, or secret/env paths are scrubbed
    once into a symlink-free warm-cache snapshot under ``.cns-local/warm-cache/``
    (or ``warm_cache_dir``) and then cloned in a single recursive CoW call.
    """
    eff_mode = str(clone_mode or "standard").strip().lower() or "standard"
    raw_entries = list(seed_paths) if seed_paths is not None else []
    if eff_mode != "cow" or not raw_entries:
        gate = evaluate_worktree_cow_seed_gate(
            cow_opted_in=False,
            repo_trusted_or_local_seed=bool(repo_trusted),
            paths_lexical_safe=True,
            no_symlink_escape=True,
            no_secret_or_env_match=True,
            no_active_git_op=True,
            cow_copy_succeeded=False,
            allow_safe_copy_fallback=bool(allow_fallback),
        )
        return {
            "ok": True,
            "decision": gate["decision"],
            "allow": gate["allow"],
            "clone_mode": eff_mode,
            "seeded": [],
            "skipped": [],
            "blocked_secrets": [],
            "cow_files": 0,
            "fallback_files": 0,
            "active_git_op": None,
        }

    if not bool(repo_trusted):
        gate = evaluate_worktree_cow_seed_gate(
            cow_opted_in=True,
            repo_trusted_or_local_seed=False,
            paths_lexical_safe=True,
            no_symlink_escape=True,
            no_secret_or_env_match=True,
            no_active_git_op=True,
            cow_copy_succeeded=False,
            allow_safe_copy_fallback=bool(allow_fallback),
        )
        return {
            "ok": False,
            "decision": gate["decision"],
            "allow": gate["allow"],
            "clone_mode": eff_mode,
            "error": "Refusing COW seed from untrusted repository configuration",
            "seeded": [],
            "skipped": [],
            "blocked_secrets": [],
            "cow_files": 0,
            "fallback_files": 0,
            "active_git_op": None,
        }

    src_base = Path(src_root).expanduser()
    dst_base = Path(dst_worktree).expanduser()
    for candidate_dir in (src_base, dst_base):
        if candidate_dir.is_dir():
            gdir, _ = _fast_resolve_worktree_git_dirs(candidate_dir)
            active_op = _detect_active_git_op_in_dir(gdir)
            if active_op is not None:
                gate = evaluate_worktree_cow_seed_gate(
                    cow_opted_in=True,
                    repo_trusted_or_local_seed=True,
                    paths_lexical_safe=True,
                    no_symlink_escape=True,
                    no_secret_or_env_match=True,
                    no_active_git_op=False,
                    cow_copy_succeeded=False,
                    allow_safe_copy_fallback=bool(allow_fallback),
                )
                return {
                    "ok": False,
                    "decision": gate["decision"],
                    "allow": gate["allow"],
                    "clone_mode": eff_mode,
                    "error": f"Active Git operation in progress ({active_op}); COW seed refused",
                    "seeded": [],
                    "skipped": [],
                    "blocked_secrets": [],
                    "cow_files": 0,
                    "fallback_files": 0,
                    "active_git_op": active_op,
                }

    normalized_entries: list[str] = []
    seen: set[str] = set()
    for raw_item in raw_entries:
        try:
            rel = _validate_cow_seed_lexical_path(raw_item)
        except WorktreeError as exc:
            gate = evaluate_worktree_cow_seed_gate(
                cow_opted_in=True,
                repo_trusted_or_local_seed=True,
                paths_lexical_safe=False,
                no_symlink_escape=True,
                no_secret_or_env_match=True,
                no_active_git_op=True,
                cow_copy_succeeded=False,
                allow_safe_copy_fallback=bool(allow_fallback),
            )
            return {
                "ok": False,
                "decision": gate["decision"],
                "allow": gate["allow"],
                "clone_mode": eff_mode,
                "error": str(exc),
                "seeded": [],
                "skipped": [],
                "blocked_secrets": [],
                "cow_files": 0,
                "fallback_files": 0,
                "active_git_op": None,
            }
        if rel not in seen:
            seen.add(rel)
            normalized_entries.append(rel)

    if src_base.is_symlink() or dst_base.is_symlink() or not src_base.is_dir() or not dst_base.is_dir():
        gate = evaluate_worktree_cow_seed_gate(
            cow_opted_in=True,
            repo_trusted_or_local_seed=True,
            paths_lexical_safe=True,
            no_symlink_escape=False,
            no_secret_or_env_match=True,
            no_active_git_op=True,
            cow_copy_succeeded=False,
            allow_safe_copy_fallback=bool(allow_fallback),
        )
        return {
            "ok": False,
            "decision": gate["decision"],
            "allow": gate["allow"],
            "clone_mode": eff_mode,
            "error": "Source or destination worktree is missing or symlinked",
            "seeded": [],
            "skipped": [],
            "blocked_secrets": [],
            "cow_files": 0,
            "fallback_files": 0,
            "active_git_op": None,
        }

    resolved_src_root = _realpath_path(src_base)
    resolved_dst_root = _realpath_path(dst_base)

    # Check symlink escapes across all declared path prefixes before touching anything.
    entry_pairs: list[tuple[str, Path, Path]] = []
    for rel in normalized_entries:
        parts = rel.split("/")
        cur_src = src_base
        cur_dst = dst_base
        for part in parts:
            cur_src = cur_src / part
            cur_dst = cur_dst / part
            if cur_src.is_symlink() or cur_dst.is_symlink():
                gate = evaluate_worktree_cow_seed_gate(
                    cow_opted_in=True,
                    repo_trusted_or_local_seed=True,
                    paths_lexical_safe=True,
                    no_symlink_escape=False,
                    no_secret_or_env_match=True,
                    no_active_git_op=True,
                    cow_copy_succeeded=False,
                    allow_safe_copy_fallback=bool(allow_fallback),
                )
                return {
                    "ok": False,
                    "decision": gate["decision"],
                    "allow": gate["allow"],
                    "clone_mode": eff_mode,
                    "error": f"Refusing symlink component in COW seed path {rel!r}",
                    "seeded": [],
                    "skipped": [],
                    "blocked_secrets": [],
                    "cow_files": 0,
                    "fallback_files": 0,
                    "active_git_op": None,
                }
        if cur_src.exists() and not _realpath_path(cur_src).is_relative_to(resolved_src_root):
            gate = evaluate_worktree_cow_seed_gate(
                cow_opted_in=True,
                repo_trusted_or_local_seed=True,
                paths_lexical_safe=True,
                no_symlink_escape=False,
                no_secret_or_env_match=True,
                no_active_git_op=True,
                cow_copy_succeeded=False,
                allow_safe_copy_fallback=bool(allow_fallback),
            )
            return {
                "ok": False,
                "decision": gate["decision"],
                "allow": gate["allow"],
                "clone_mode": eff_mode,
                "error": f"COW seed source {rel!r} escapes {resolved_src_root}",
                "seeded": [],
                "skipped": [],
                "blocked_secrets": [],
                "cow_files": 0,
                "fallback_files": 0,
                "active_git_op": None,
            }
        if cur_dst.exists() and not _realpath_path(cur_dst).is_relative_to(resolved_dst_root):
            gate = evaluate_worktree_cow_seed_gate(
                cow_opted_in=True,
                repo_trusted_or_local_seed=True,
                paths_lexical_safe=True,
                no_symlink_escape=False,
                no_secret_or_env_match=True,
                no_active_git_op=True,
                cow_copy_succeeded=False,
                allow_safe_copy_fallback=bool(allow_fallback),
            )
            return {
                "ok": False,
                "decision": gate["decision"],
                "allow": gate["allow"],
                "clone_mode": eff_mode,
                "error": f"COW seed destination {rel!r} escapes {resolved_dst_root}",
                "seeded": [],
                "skipped": [],
                "blocked_secrets": [],
                "cow_files": 0,
                "fallback_files": 0,
                "active_git_op": None,
            }
        entry_pairs.append((rel, cur_src, cur_dst))

    # Reject declared entries targeting secret/env/internal paths.
    for rel, _src, _dst in entry_pairs:
        if _is_secret_or_env_relpath(rel, include_env_variants=True):
            gate = evaluate_worktree_cow_seed_gate(
                cow_opted_in=True,
                repo_trusted_or_local_seed=True,
                paths_lexical_safe=True,
                no_symlink_escape=True,
                no_secret_or_env_match=False,
                no_active_git_op=True,
                cow_copy_succeeded=False,
                allow_safe_copy_fallback=bool(allow_fallback),
            )
            return {
                "ok": False,
                "decision": gate["decision"],
                "allow": gate["allow"],
                "clone_mode": eff_mode,
                "error": f"Refusing secret or internal path in COW seed_from: {rel!r}",
                "seeded": [],
                "skipped": [],
                "blocked_secrets": [rel],
                "cow_files": 0,
                "fallback_files": 0,
                "active_git_op": None,
            }

    seeded: list[str] = []
    skipped: list[dict[str, str]] = []
    blocked_secrets: list[str] = []
    cow_files = 0
    fallback_files = 0
    cow_dir_calls = 0
    warm_cache_hits = 0
    warm_cache_builds = 0

    for rel, src_entry, dst_entry in entry_pairs:
        try:
            st_entry = os.lstat(src_entry)
        except OSError:
            skipped.append({"entry": rel, "reason": "missing"})
            continue

        if stat.S_ISLNK(st_entry.st_mode):
            skipped.append({"entry": rel, "reason": "symlink"})
            continue

        if stat.S_ISREG(st_entry.st_mode):
            if dst_entry.exists() or dst_entry.is_symlink():
                skipped.append({"entry": rel, "reason": "exists"})
                continue
            dst_entry.parent.mkdir(parents=True, exist_ok=True)
            mode_used, ok_copy = _cow_copy_regular_file(
                src_entry, dst_entry, allow_fallback=bool(allow_fallback)
            )
            if not ok_copy:
                gate = evaluate_worktree_cow_seed_gate(
                    cow_opted_in=True,
                    repo_trusted_or_local_seed=True,
                    paths_lexical_safe=True,
                    no_symlink_escape=True,
                    no_secret_or_env_match=True,
                    no_active_git_op=True,
                    cow_copy_succeeded=False,
                    allow_safe_copy_fallback=False,
                )
                return {
                    "ok": False,
                    "decision": gate["decision"],
                    "allow": gate["allow"],
                    "clone_mode": eff_mode,
                    "error": f"COW copy failed for {rel!r} with fallback disabled",
                    "seeded": seeded,
                    "skipped": skipped,
                    "blocked_secrets": blocked_secrets,
                    "cow_files": cow_files,
                    "fallback_files": fallback_files,
                    "active_git_op": None,
                }
            if mode_used == "cow":
                cow_files += 1
            else:
                fallback_files += 1
            seeded.append(rel)
            continue

        if not stat.S_ISDIR(st_entry.st_mode):
            skipped.append({"entry": rel, "reason": "non_regular"})
            continue

        audit = _audit_cow_directory(src_base, src_entry, resolved_src_root)
        skipped.extend(audit["skipped"])
        blocked_secrets.extend(audit["blocked_secrets"])
        eligible_files = int(audit["eligible_files"])
        skipped_any = bool(audit["skipped_any"])

        if eligible_files == 0:
            if not skipped_any and not dst_entry.exists():
                dst_entry.mkdir(parents=True, exist_ok=True)
            if skipped_any:
                skipped.append({"entry": rel, "reason": "no_eligible_files"})
            continue

        clone_source = src_entry
        if audit["has_dirty"]:
            try:
                snap_dir, cache_hit, built_now, _scrub_cow, scrub_fb = _ensure_scrubbed_warm_cache_snapshot(
                    src_base,
                    src_entry,
                    rel,
                    audit,
                    resolved_src_root=resolved_src_root,
                    warm_cache_dir=warm_cache_dir,
                    allow_fallback=bool(allow_fallback),
                )
            except WorktreeError as exc:
                gate = evaluate_worktree_cow_seed_gate(
                    cow_opted_in=True,
                    repo_trusted_or_local_seed=True,
                    paths_lexical_safe=True,
                    no_symlink_escape=False,
                    no_secret_or_env_match=True,
                    no_active_git_op=True,
                    cow_copy_succeeded=False,
                    allow_safe_copy_fallback=bool(allow_fallback),
                )
                return {
                    "ok": False,
                    "decision": gate["decision"],
                    "allow": gate["allow"],
                    "clone_mode": eff_mode,
                    "error": str(exc),
                    "seeded": seeded,
                    "skipped": skipped,
                    "blocked_secrets": blocked_secrets,
                    "cow_files": cow_files,
                    "fallback_files": fallback_files,
                    "cow_dir_calls": cow_dir_calls,
                    "warm_cache_hits": warm_cache_hits,
                    "warm_cache_builds": warm_cache_builds,
                    "active_git_op": None,
                }
            if snap_dir is None:
                gate = evaluate_worktree_cow_seed_gate(
                    cow_opted_in=True,
                    repo_trusted_or_local_seed=True,
                    paths_lexical_safe=True,
                    no_symlink_escape=True,
                    no_secret_or_env_match=True,
                    no_active_git_op=True,
                    cow_copy_succeeded=False,
                    allow_safe_copy_fallback=False,
                )
                return {
                    "ok": False,
                    "decision": gate["decision"],
                    "allow": gate["allow"],
                    "clone_mode": eff_mode,
                    "error": f"COW warm-cache snapshot failed for {rel!r} with fallback disabled",
                    "seeded": seeded,
                    "skipped": skipped,
                    "blocked_secrets": blocked_secrets,
                    "cow_files": cow_files,
                    "fallback_files": fallback_files,
                    "cow_dir_calls": cow_dir_calls,
                    "warm_cache_hits": warm_cache_hits,
                    "warm_cache_builds": warm_cache_builds,
                    "active_git_op": None,
                }
            if cache_hit:
                warm_cache_hits += 1
            if built_now:
                warm_cache_builds += 1
            if scrub_fb > 0:
                fallback_files += scrub_fb
            clone_source = snap_dir

        if not dst_entry.exists():
            mode_used, ok_copy = _cow_copy_directory(
                clone_source, dst_entry, allow_fallback=bool(allow_fallback)
            )
            cow_dir_calls += 1
            if not ok_copy:
                gate = evaluate_worktree_cow_seed_gate(
                    cow_opted_in=True,
                    repo_trusted_or_local_seed=True,
                    paths_lexical_safe=True,
                    no_symlink_escape=True,
                    no_secret_or_env_match=True,
                    no_active_git_op=True,
                    cow_copy_succeeded=False,
                    allow_safe_copy_fallback=False,
                )
                return {
                    "ok": False,
                    "decision": gate["decision"],
                    "allow": gate["allow"],
                    "clone_mode": eff_mode,
                    "error": f"COW directory clone failed for {rel!r} with fallback disabled",
                    "seeded": seeded,
                    "skipped": skipped,
                    "blocked_secrets": blocked_secrets,
                    "cow_files": cow_files,
                    "fallback_files": fallback_files,
                    "cow_dir_calls": cow_dir_calls,
                    "warm_cache_hits": warm_cache_hits,
                    "warm_cache_builds": warm_cache_builds,
                    "active_git_op": None,
                }
            if mode_used == "cow":
                cow_files += eligible_files
            else:
                fallback_files += eligible_files
            copied_any = True
        else:
            with tempfile.TemporaryDirectory(
                prefix=".cns-cow-stage-",
                dir=str(dst_entry.parent),
            ) as tmp_stage:
                staged_dst = Path(tmp_stage) / "tree"
                mode_used, ok_copy = _cow_copy_directory(
                    clone_source, staged_dst, allow_fallback=bool(allow_fallback)
                )
                cow_dir_calls += 1
                if not ok_copy:
                    gate = evaluate_worktree_cow_seed_gate(
                        cow_opted_in=True,
                        repo_trusted_or_local_seed=True,
                        paths_lexical_safe=True,
                        no_symlink_escape=True,
                        no_secret_or_env_match=True,
                        no_active_git_op=True,
                        cow_copy_succeeded=False,
                        allow_safe_copy_fallback=False,
                    )
                    return {
                        "ok": False,
                        "decision": gate["decision"],
                        "allow": gate["allow"],
                        "clone_mode": eff_mode,
                        "error": f"COW directory clone failed for {rel!r} with fallback disabled",
                        "seeded": seeded,
                        "skipped": skipped,
                        "blocked_secrets": blocked_secrets,
                        "cow_files": cow_files,
                        "fallback_files": fallback_files,
                        "cow_dir_calls": cow_dir_calls,
                        "warm_cache_hits": warm_cache_hits,
                        "warm_cache_builds": warm_cache_builds,
                        "active_git_op": None,
                    }
                copied_any, moved_count, merge_skipped = _merge_cloned_dir_no_overwrite(
                    staged_dst, dst_entry, src_base, rel
                )
                if merge_skipped:
                    skipped.extend(merge_skipped)
                    skipped_any = True
                if mode_used == "cow":
                    cow_files += moved_count
                else:
                    fallback_files += moved_count

        if copied_any:
            seeded.append(rel)
        elif skipped_any:
            skipped.append({"entry": rel, "reason": "no_eligible_files"})

    cow_succeeded = fallback_files == 0
    gate = evaluate_worktree_cow_seed_gate(
        cow_opted_in=True,
        repo_trusted_or_local_seed=True,
        paths_lexical_safe=True,
        no_symlink_escape=True,
        no_secret_or_env_match=True,
        no_active_git_op=True,
        cow_copy_succeeded=cow_succeeded,
        allow_safe_copy_fallback=bool(allow_fallback),
    )
    return {
        "ok": bool(gate["allow"]),
        "decision": gate["decision"],
        "allow": gate["allow"],
        "clone_mode": eff_mode,
        "seeded": seeded,
        "skipped": skipped,
        "blocked_secrets": blocked_secrets,
        "cow_files": cow_files,
        "fallback_files": fallback_files,
        "cow_dir_calls": cow_dir_calls,
        "warm_cache_hits": warm_cache_hits,
        "warm_cache_builds": warm_cache_builds,
        "active_git_op": None,
    }


def spawn_worktree(
    repo_root: Path | str,
    epic_id: str,
    card_id: str,
    epoch: int = 1,
    base_ref: str = "HEAD",
    worktree_root: Path | str | None = None,
    branch_prefix: str | None = None,
    *,
    sync_allowlist: bool = True,
    card_uid: str | None = None,
    parent_branch: str | None = None,
    record_lineage: bool = True,
    clone_mode: str | None = None,
    seed_from: Sequence[str] | None = None,
    repo_trusted: bool | None = None,
    allow_cow_fallback: bool = True,
    workspace_provider: Any = None,
    port_start: int | None = None,
    port_span: int | None = None,
    slot_index: int | None = None,
    allocate_ports: bool | None = None,
    read_only: bool = False,
    write_env_file: bool = True,
) -> dict[str, Any]:
    """Create a sibling worktree ``../<repo>-wt-<epic_slug>-<card_slug>-e<epoch>`` on ``<branch_prefix>/<epic_id>/<card_id>``."""
    if workspace_provider is not None:
        ws_caps = get_workspace_capabilities(workspace_provider)
        if ws_caps is not None and not ws_caps.supports_worktrees:
            if __package__:
                from .cns_storage import UnsupportedCapabilityError
            else:  # pragma: no cover
                from cns_storage import UnsupportedCapabilityError  # type: ignore[no-redef]
            raise UnsupportedCapabilityError(
                f"Backend does not support Git worktrees (supports_worktrees=False); "
                f"refusing to spawn worktree for {epic_id}/{card_id}"
            )
    primary = resolve_primary_repo_root(repo_root)
    if resolve_git_common_dir(primary) is None:
        if __package__:
            from .cns_storage import UnsupportedCapabilityError
        else:  # pragma: no cover
            from cns_storage import UnsupportedCapabilityError  # type: ignore[no-redef]
        raise UnsupportedCapabilityError(
            f"Repository {primary} is not a Git repository (supports_worktrees=False)"
        )

    safe_epic = _validate_safe_id_token(epic_id, "epic_id")
    safe_card = _validate_safe_id_token(card_id, "card_id")
    epoch_num = int(epoch)
    if epoch_num < 1:
        raise WorktreeError(f"epoch must be >= 1 (got {epoch!r})")

    do_allocate_ports = _resolve_allocate_ports(
        primary,
        allocate_ports=allocate_ports,
        port_start=port_start,
        port_span=port_span,
        slot_index=slot_index,
    )
    eff_port_start: int | None = None
    eff_port_span: int | None = None
    if do_allocate_ports:
        eff_port_start, eff_port_span = resolve_port_config(
            primary,
            port_start=port_start,
            port_span=port_span,
        )
        # Fail closed before creating the worktree if no port slot is available.
        _select_disjoint_port_range(
            _collect_active_port_ranges(_safe_load_lineage_map(primary)),
            eff_port_start,
            eff_port_span,
            slot_index=slot_index,
        )

    cfg = get_worktree_settings(primary)
    eff_prefix = (branch_prefix if branch_prefix is not None else cfg.get("branch_prefix")) or DEFAULT_BRANCH_PREFIX
    eff_prefix = str(eff_prefix).strip().strip("/")
    base_branch = _validate_git_branch_name(f"{eff_prefix}/{safe_epic}/{safe_card}")
    if epoch_num > 1:
        branch_name = _validate_git_branch_name(f"{base_branch}-e{epoch_num}")
    else:
        ref_chk = _run_git(primary, ["show-ref", "--verify", "--quiet", f"refs/heads/{base_branch}"])
        if ref_chk.returncode == 0:
            branch_name = _validate_git_branch_name(f"{base_branch}-e{epoch_num}")
        else:
            branch_name = base_branch

    clean_base_ref = str(base_ref or "HEAD").strip()
    if not clean_base_ref or _has_control_chars(clean_base_ref) or clean_base_ref.startswith("-"):
        raise WorktreeError(f"Invalid base_ref {base_ref!r}")
    base_proc = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{clean_base_ref}^{{commit}}"])
    if base_proc.returncode != 0 or not base_proc.stdout.strip():
        raise WorktreeError(f"Cannot resolve base_ref {clean_base_ref!r} to a commit in {primary}")
    base_sha = base_proc.stdout.strip()

    eff_root_arg = worktree_root if worktree_root is not None else cfg.get("root")
    if eff_root_arg is not None and str(eff_root_arg).strip():
        raw_root = _reject_unsafe_raw_worktree_input(eff_root_arg, label="worktree_root")
        root_obj = Path(raw_root)
        if not root_obj.is_absolute():
            root_obj = primary / root_obj
        parent_dir = _realpath_path(root_obj)
    else:
        parent_dir = _realpath_path(primary.parent)

    epic_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", safe_epic).strip(".-") or "epic"
    card_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", safe_card).strip(".-") or "card"
    dir_name = f"{primary.name}-wt-{epic_slug}-{card_slug}-e{epoch_num}"
    if len(dir_name) > 200:
        epic_hash = hashlib.sha256(safe_epic.encode("utf-8")).hexdigest()[:8]
        short_epic = (epic_slug[:48].rstrip(".-") or "epic") + f"-{epic_hash}"
        dir_name = f"{primary.name}-wt-{short_epic}-{card_slug}-e{epoch_num}"
    wt_dir = parent_dir / dir_name
    if wt_dir.exists() or wt_dir.is_symlink():
        raise WorktreeError(f"Target worktree path already exists: {wt_dir}")

    parent_dir.mkdir(parents=True, exist_ok=True)
    add_proc = _run_git(primary, ["worktree", "add", "-b", branch_name, str(wt_dir), base_sha])
    if add_proc.returncode != 0:
        detail = (add_proc.stderr or add_proc.stdout or "git worktree add failed").strip()
        raise WorktreeError(f"Failed to spawn worktree at {wt_dir}: {detail}")

    allowlist_res: dict[str, Any] = {"present": False, "copied": [], "skipped": []}
    if sync_allowlist:
        allowlist_res = sync_worktree_env_allowlist(primary, wt_dir)

    eff_clone_mode = (
        str(clone_mode if clone_mode is not None else cfg.get("clone_mode", "standard")).strip().lower()
        or "standard"
    )
    raw_seed_from = seed_from if seed_from is not None else cfg.get("seed_from")
    eff_seed_from = (
        [str(x) for x in raw_seed_from if str(x or "").strip()]
        if isinstance(raw_seed_from, (list, tuple))
        else []
    )
    if repo_trusted is None:
        if eff_clone_mode == "cow":
            try:
                import cns_trust as _cns_trust  # noqa: PLC0415

                eff_repo_trusted = bool(_cns_trust.verify_repo_security(primary).get("ok", False))
            except Exception:
                eff_repo_trusted = False
        else:
            eff_repo_trusted = True
    else:
        eff_repo_trusted = bool(repo_trusted)
    cow_seed_res = seed_worktree_cow(
        primary,
        wt_dir,
        eff_seed_from,
        clone_mode=eff_clone_mode,
        repo_trusted=eff_repo_trusted,
        allow_fallback=allow_cow_fallback,
    )

    resolved_wt = _realpath_path(wt_dir)
    eff_card_uid = (
        str(card_uid).strip()
        if card_uid is not None and str(card_uid).strip()
        else f"{safe_epic}/{safe_card}"
    )
    eff_parent_branch = _resolve_parent_branch_for_base(
        primary,
        clean_base_ref,
        explicit_parent_branch=parent_branch,
    )
    eff_read_only = bool(read_only)
    if record_lineage:
        with worktree_lineage_lock(primary):
            data = load_worktree_lineage(primary)
            wt_key = str(resolved_wt)
            if do_allocate_ports:
                assert eff_port_start is not None and eff_port_span is not None
                occupied = _collect_active_port_ranges(data["worktrees"], exclude_worktree=wt_key)
                port_alloc: dict[str, int | None] = dict(
                    _select_disjoint_port_range(
                        occupied,
                        eff_port_start,
                        eff_port_span,
                        slot_index=slot_index,
                    )
                )
            else:
                port_alloc = {"port_base": None, "port_span": None, "port_end": None}
            data["worktrees"][wt_key] = {
                "worktree": wt_key,
                "base_commit": base_sha,
                "parent_branch": eff_parent_branch,
                "card_uid": eff_card_uid,
                "recorded_at": _utc_iso(),
                "port_base": port_alloc["port_base"],
                "port_span": port_alloc["port_span"],
                "port_end": port_alloc["port_end"],
                "read_only": eff_read_only,
            }
            _write_json_atomic(worktree_lineage_path(primary), data, mode=0o600)
        forked_from = {
            "base_commit": base_sha,
            "parent_branch": eff_parent_branch,
            "card_uid": eff_card_uid,
        }
    else:
        if do_allocate_ports:
            assert eff_port_start is not None and eff_port_span is not None
            occupied = _collect_active_port_ranges(_safe_load_lineage_map(primary))
            port_alloc = dict(
                _select_disjoint_port_range(
                    occupied,
                    eff_port_start,
                    eff_port_span,
                    slot_index=slot_index,
                )
            )
        else:
            port_alloc = {"port_base": None, "port_span": None, "port_end": None}
        forked_from = {
            "base_commit": base_sha,
            "parent_branch": eff_parent_branch,
            "card_uid": eff_card_uid,
        }

    env_file_path: str | None = None
    if (
        write_env_file
        and port_alloc["port_base"] is not None
        and port_alloc["port_span"] is not None
        and port_alloc["port_end"] is not None
    ):
        env_file_path = str(
            _write_worktree_env_file(
                primary,
                resolved_wt,
                port_base=port_alloc["port_base"],
                port_span=port_alloc["port_span"],
                port_end=port_alloc["port_end"],
            )
        )

    read_only_info: dict[str, Any] | None = None
    if eff_read_only:
        read_only_info = apply_read_only_worktree(resolved_wt, primary_root=primary)

    return {
        "worktree": str(resolved_wt),
        "branch": branch_name,
        "head_sha": base_sha,
        "base_ref": clean_base_ref,
        "base_sha": base_sha,
        "epoch": epoch_num,
        "provider": "eos",
        "primary_root": str(primary),
        "allowlist_sync": allowlist_res,
        "cow_seed": cow_seed_res,
        "forked_from": forked_from,
        "port_base": port_alloc["port_base"],
        "port_span": port_alloc["port_span"],
        "port_end": port_alloc["port_end"],
        "CNS_WORKTREE_PORT_BASE": port_alloc["port_base"],
        "CNS_WORKTREE_PORT_SPAN": port_alloc["port_span"],
        "CNS_WORKTREE_PORT_END": port_alloc["port_end"],
        "env_file": env_file_path,
        "read_only": eff_read_only,
        "read_only_info": read_only_info,
    }


def spawn_chain_worktree(
    repo_root: Path | str,
    chain_id: str,
    stream_id: str,
    *,
    epoch: int = 1,
    base_ref: str = "HEAD",
    upstream_branch: str | None = None,
    upstream_worktree: Path | str | None = None,
    worktree_root: Path | str | None = None,
    branch_prefix: str = "cns-chain",
    sync_allowlist: bool = True,
    parent_branch: str | None = None,
    record_lineage: bool = True,
    clone_mode: str | None = None,
    seed_from: Sequence[str] | None = None,
    repo_trusted: bool | None = None,
    allow_cow_fallback: bool = True,
    port_start: int | None = None,
    port_span: int | None = None,
    slot_index: int | None = None,
    allocate_ports: bool | None = None,
    read_only: bool = False,
    write_env_file: bool = True,
) -> dict[str, Any]:
    """Spawn an isolated worktree for a SwarmCNS chain stream using ``branch_prefix="cns-chain"``.

    When ``base_ref == "HEAD"`` and a single completed ``upstream_branch`` (and optional
    clean ``upstream_worktree``) is provided, propagates ``base_ref`` from that upstream
    branch; otherwise defaults cleanly to primary ``HEAD``.
    """
    primary = resolve_primary_repo_root(repo_root)
    safe_chain = _validate_safe_id_token(chain_id, "chain_id")
    safe_stream = _validate_safe_id_token(stream_id, "stream_id")
    clean_prefix = str(branch_prefix or "cns-chain").strip().strip("/")
    if not clean_prefix or _has_control_chars(clean_prefix) or clean_prefix.startswith("-"):
        raise WorktreeError(f"Invalid branch_prefix {branch_prefix!r}")

    eff_base_ref = str(base_ref or "HEAD").strip() or "HEAD"
    eff_parent_branch = parent_branch
    propagated_from_upstream = False

    if eff_base_ref == "HEAD" and upstream_branch is not None and str(upstream_branch).strip():
        cand_branch = str(upstream_branch).strip()
        if not _has_control_chars(cand_branch) and not cand_branch.startswith("-"):
            rev = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{cand_branch}^{{commit}}"])
            if rev.returncode == 0 and rev.stdout.strip():
                upstream_clean = True
                if upstream_worktree is not None and str(upstream_worktree).strip():
                    try:
                        up_wt_path = validate_worktree_path(primary, upstream_worktree)
                        if up_wt_path.is_dir():
                            dirty_cnt, _ = _inspect_porcelain_status(up_wt_path, is_primary=False)
                            active_op = detect_active_git_op(up_wt_path)
                            if dirty_cnt > 0 or active_op is not None:
                                upstream_clean = False
                        else:
                            upstream_clean = False
                    except WorktreeError:
                        upstream_clean = False
                if upstream_clean:
                    eff_base_ref = cand_branch
                    if eff_parent_branch is None:
                        eff_parent_branch = cand_branch
                    propagated_from_upstream = True

    res = spawn_worktree(
        primary,
        safe_chain,
        safe_stream,
        epoch=epoch,
        base_ref=eff_base_ref,
        worktree_root=worktree_root,
        branch_prefix=clean_prefix,
        sync_allowlist=sync_allowlist,
        card_uid=f"chain:{safe_chain}/{safe_stream}",
        parent_branch=eff_parent_branch,
        record_lineage=record_lineage,
        clone_mode=clone_mode,
        seed_from=seed_from,
        repo_trusted=repo_trusted,
        allow_cow_fallback=allow_cow_fallback,
        port_start=port_start,
        port_span=port_span,
        slot_index=slot_index,
        allocate_ports=allocate_ports,
        read_only=read_only,
        write_env_file=write_env_file,
    )
    res["chain_id"] = safe_chain
    res["stream_id"] = safe_stream
    res["propagated_from_upstream"] = propagated_from_upstream
    return res


def bind_worktree(
    repo_root: Path | str,
    candidate_path: Path | str,
    *,
    card_uid: str | None = None,
    base_commit: str | None = None,
    parent_branch: str | None = None,
    record_lineage: bool = False,
) -> dict[str, Any]:
    """Validate and normalize an existing registered worktree and return its metadata."""
    primary = resolve_primary_repo_root(repo_root)
    resolved = validate_worktree_path(primary, candidate_path)
    if not resolved.is_dir():
        raise WorktreeError(f"Worktree directory does not exist: {resolved}")

    matched: dict[str, Any] | None = None
    for wt in sorted(
        discover_worktrees(primary),
        key=lambda item: (len(Path(item["path"]).parts), len(str(item["path"]))),
        reverse=True,
    ):
        wt_root = Path(wt["path"])
        if resolved == wt_root or resolved.is_relative_to(wt_root):
            matched = wt
            break
    if matched is None:
        raise WorktreeError(f"Worktree path {resolved} is not registered in git worktree list for {primary}")
    if not matched["shares_common_dir"]:
        raise WorktreeError(f"Worktree {matched['path']} does not share --git-common-dir with {primary}")

    forked_from = matched.get("forked_from")
    should_record = bool(
        record_lineage
        or (card_uid is not None and str(card_uid).strip())
        or (base_commit is not None and str(base_commit).strip())
        or (parent_branch is not None and str(parent_branch).strip())
    )
    if should_record and matched.get("is_linked"):
        existing_ff = forked_from if isinstance(forked_from, dict) else {}
        forked_from = record_worktree_lineage(
            primary,
            matched["path"],
            base_commit=base_commit if base_commit is not None else existing_ff.get("base_commit"),
            parent_branch=parent_branch if parent_branch is not None else existing_ff.get("parent_branch"),
            card_uid=card_uid if card_uid is not None else existing_ff.get("card_uid"),
        )

    return {
        "worktree": matched["path"],
        "branch": matched["branch"],
        "head_sha": matched["head_sha"],
        "provider": matched["provider"],
        "is_primary": matched["is_primary"],
        "is_linked": matched["is_linked"],
        "detached": matched["detached"],
        "is_dirty": matched["is_dirty"],
        "dirty_files": matched["dirty_files"],
        "active_git_op": matched["active_git_op"],
        "split_brain_eos_diff": matched["split_brain_eos_diff"],
        "primary_root": str(primary),
        "forked_from": forked_from,
    }


def bind_current_worktree(
    cwd: Path | str,
    repo_root: Path | str | None = None,
    *,
    card_uid: str | None = None,
    base_commit: str | None = None,
    parent_branch: str | None = None,
    record_lineage: bool = False,
) -> dict[str, Any] | None:
    """Auto-bind when invoked inside an existing linked IDE/CLI worktree; None if on primary."""
    wt = detect_current_linked_worktree(cwd, primary_root=repo_root)
    if wt is None:
        return None
    return bind_worktree(
        repo_root if repo_root is not None else wt["path"],
        wt["path"],
        card_uid=card_uid,
        base_commit=base_commit,
        parent_branch=parent_branch,
        record_lineage=record_lineage,
    )


def _compute_diff_patch_id(primary: Path, diff_args: list[str]) -> str | None:
    diff_proc = _run_git(primary, diff_args)
    if diff_proc.returncode != 0 or not diff_proc.stdout.strip():
        return None
    pid_proc = _run_git(primary, ["patch-id", "--stable"], input_text=diff_proc.stdout)
    if pid_proc.returncode != 0:
        return None
    for ln in pid_proc.stdout.splitlines():
        parts = ln.strip().split()
        if parts:
            return parts[0]
    return None


def _verify_squash_fallback_lt_238(
    primary: Path,
    target_ref: str,
    head_sha: str,
    merge_base: str,
) -> tuple[bool, str | None]:
    """Pure read-only Git < 2.38 squash/rebase equivalence fallback."""
    diff_identical = _run_git(primary, ["diff", "--quiet", target_ref, head_sha])
    if diff_identical.returncode == 0:
        return (True, "identical_tree")

    diff_empty = _run_git(primary, ["diff", "--quiet", merge_base, head_sha])
    if diff_empty.returncode == 0:
        return (True, "no_net_diff")

    cherry_proc = _run_git(primary, ["cherry", target_ref, head_sha])
    if cherry_proc.returncode == 0:
        non_empty = [ln.strip() for ln in cherry_proc.stdout.splitlines() if ln.strip()]
        if non_empty and all(ln.startswith("-") for ln in non_empty):
            return (True, "cherry_equivalent")

    branch_pid = _compute_diff_patch_id(primary, ["diff", "--full-index", merge_base, head_sha])
    if not branch_pid:
        return (False, None)

    log_proc = _run_git(
        primary,
        ["log", "-p", "--full-index", f"-n{_MAX_PATCH_ID_LOG_COMMITS}", f"{merge_base}..{target_ref}"],
    )
    if log_proc.returncode != 0 or not log_proc.stdout.strip():
        return (False, None)
    pid_proc = _run_git(primary, ["patch-id", "--stable"], input_text=log_proc.stdout)
    if pid_proc.returncode != 0:
        return (False, None)
    for ln in pid_proc.stdout.splitlines():
        parts = ln.strip().split()
        if parts and parts[0] == branch_pid:
            return (True, "squash_patch_id")
    return (False, None)


def verify_branch_merged(
    repo_root: Path | str,
    worktree_path: Path | str,
    branch: str | None = None,
    head_sha: str | None = None,
    target_branch: str | None = None,
    *,
    _force_merge_tree_unsupported: bool = False,
) -> dict[str, Any]:
    """Verify whether a worktree's commit is merged (ancestor or squash/rebase tree equivalent)."""
    primary = resolve_primary_repo_root(repo_root)

    def _fail(method: str, *, active_op: str | None = None, dirty_files: int = 0, ahead: int = 0, eff_head: str | None = None, eff_target: str | None = None) -> dict[str, Any]:
        return {
            "merged": False,
            "method": method,
            "equivalence_detail": None,
            "target_branch": eff_target,
            "head_sha": eff_head,
            "ahead_commits": ahead,
            "dirty_files": dirty_files,
            "active_git_op": active_op,
        }

    try:
        wt_path = validate_worktree_path(primary, worktree_path)
    except WorktreeError:
        return _fail("outside_boundary")
    if not wt_path.is_dir():
        return _fail("missing")

    active_op = detect_active_git_op(wt_path)
    dirty_files, _dirty_eos = _inspect_porcelain_status(wt_path, is_primary=(wt_path == primary))

    eff_target = resolve_default_target_branch(primary, target_branch)
    if not eff_target:
        return _fail("missing_target", active_op=active_op, dirty_files=dirty_files)

    eff_head: str | None = None
    if head_sha:
        clean_sha = str(head_sha).strip()
        if not clean_sha or _has_control_chars(clean_sha) or clean_sha.startswith("-"):
            return _fail("invalid_head", active_op=active_op, dirty_files=dirty_files, eff_target=eff_target)
        chk = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{clean_sha}^{{commit}}"])
        if chk.returncode == 0:
            eff_head = chk.stdout.strip()
    elif branch:
        clean_br = str(branch).strip()
        if clean_br and not _has_control_chars(clean_br) and not clean_br.startswith("-"):
            chk = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{clean_br}^{{commit}}"])
            if chk.returncode == 0:
                eff_head = chk.stdout.strip()
    if eff_head is None:
        chk = _run_git(wt_path, ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"])
        if chk.returncode == 0 and chk.stdout.strip():
            eff_head = chk.stdout.strip()

    if eff_head is None:
        return _fail("unborn_head", active_op=active_op, dirty_files=dirty_files, eff_target=eff_target)

    ahead = 0
    cnt_proc = _run_git(primary, ["rev-list", "--count", f"{eff_target}..{eff_head}"])
    if cnt_proc.returncode == 0:
        try:
            ahead = max(0, int(cnt_proc.stdout.strip() or "0"))
        except ValueError:
            ahead = 0

    if active_op is not None:
        return _fail("in_progress_git_op", active_op=active_op, dirty_files=dirty_files, ahead=ahead, eff_head=eff_head, eff_target=eff_target)
    if dirty_files > 0:
        return _fail("dirty", active_op=None, dirty_files=dirty_files, ahead=ahead, eff_head=eff_head, eff_target=eff_target)

    anc = _run_git(primary, ["merge-base", "--is-ancestor", eff_head, eff_target])
    if anc.returncode == 0:
        return {
            "merged": True,
            "method": "ancestor",
            "equivalence_detail": "is_ancestor",
            "target_branch": eff_target,
            "head_sha": eff_head,
            "ahead_commits": ahead,
            "dirty_files": 0,
            "active_git_op": None,
        }

    mb_proc = _run_git(primary, ["merge-base", eff_target, eff_head])
    if mb_proc.returncode != 0 or not mb_proc.stdout.strip():
        return _fail("unmerged", ahead=ahead, eff_head=eff_head, eff_target=eff_target)
    merge_base = mb_proc.stdout.strip()

    target_tree_proc = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{eff_target}^{{tree}}"])
    target_tree_oid = target_tree_proc.stdout.strip() if target_tree_proc.returncode == 0 else ""

    merge_tree_unsupported = bool(_force_merge_tree_unsupported)
    if not merge_tree_unsupported and target_tree_oid:
        mt_proc = _run_git(primary, ["merge-tree", "--write-tree", eff_target, eff_head])
        if mt_proc.returncode == 0:
            first_line = next((ln.strip() for ln in mt_proc.stdout.splitlines() if ln.strip()), "")
            if first_line and _HEX_OID_RE.match(first_line) and first_line == target_tree_oid:
                return {
                    "merged": True,
                    "method": "tree_equivalent",
                    "equivalence_detail": "merge_tree_write_tree",
                    "target_branch": eff_target,
                    "head_sha": eff_head,
                    "ahead_commits": ahead,
                    "dirty_files": 0,
                    "active_git_op": None,
                }
        else:
            err_low = (mt_proc.stderr or "").lower()
            if mt_proc.returncode == 129 or "usage:" in err_low or "unrecognized" in err_low or "unknown option" in err_low:
                merge_tree_unsupported = True

    eq_ok, eq_detail = _verify_squash_fallback_lt_238(primary, eff_target, eff_head, merge_base)
    if eq_ok:
        return {
            "merged": True,
            "method": "tree_equivalent",
            "equivalence_detail": eq_detail,
            "target_branch": eff_target,
            "head_sha": eff_head,
            "ahead_commits": ahead,
            "dirty_files": 0,
            "active_git_op": None,
        }

    return _fail("unmerged", ahead=ahead, eff_head=eff_head, eff_target=eff_target)


def check_worktree(
    repo_root: Path | str,
    worktree_path: Path | str,
    *,
    target_branch: str | None = None,
    accept_worktree_override: bool = False,
) -> dict[str, Any]:
    """Evaluate worktree existence, dirty/split-brain state, merge verification, and release gate."""
    primary = resolve_primary_repo_root(repo_root)
    try:
        resolved = validate_worktree_path(primary, worktree_path)
    except WorktreeError as exc:
        decision = evaluate_worktree_release_gate(
            worktree_configured=True,
            worktree_exists=False,
            is_dirty=False,
            merge_verified=False,
            accept_worktree_override=accept_worktree_override,
        )
        return {
            "decision": decision,
            "worktree": str(worktree_path),
            "exists": False,
            "in_boundary": False,
            "is_dirty": False,
            "merge_verified": False,
            "split_brain_eos_diff": False,
            "dirty_eos_files": [],
            "error": str(exc),
        }

    wt_info = next(
        (w for w in discover_worktrees(primary, target_branch=target_branch) if Path(w["path"]) == resolved),
        None,
    )
    exists = resolved.is_dir() and wt_info is not None and wt_info["exists"]
    is_dirty = bool(wt_info["is_dirty"]) if wt_info is not None else False
    split_brain = bool(wt_info["split_brain_eos_diff"]) if wt_info is not None else False
    dirty_eos = list(wt_info["dirty_eos_files"]) if wt_info is not None else []

    merge_res = (
        verify_branch_merged(
            primary,
            resolved,
            branch=wt_info["branch"] if wt_info else None,
            head_sha=wt_info["head_sha"] if wt_info else None,
            target_branch=target_branch,
        )
        if exists
        else {"merged": False, "method": "missing", "ahead_commits": 0, "dirty_files": 0, "active_git_op": None}
    )
    merge_ok = bool(merge_res.get("merged"))
    decision = evaluate_worktree_release_gate(
        worktree_configured=True,
        worktree_exists=exists,
        is_dirty=is_dirty,
        merge_verified=merge_ok,
        accept_worktree_override=accept_worktree_override,
    )
    return {
        "decision": decision,
        "worktree": str(resolved),
        "exists": exists,
        "in_boundary": True,
        "provider": wt_info["provider"] if wt_info else "manual",
        "branch": wt_info["branch"] if wt_info else None,
        "head_sha": wt_info["head_sha"] if wt_info else None,
        "is_dirty": is_dirty,
        "dirty_files": wt_info["dirty_files"] if wt_info else 0,
        "active_git_op": wt_info["active_git_op"] if wt_info else None,
        "split_brain_eos_diff": split_brain,
        "dirty_eos_files": dirty_eos,
        "merge_verified": merge_ok,
        "merge": merge_res,
    }


def _match_bound_card_id(
    wt: dict[str, Any],
    card_statuses: dict[str, str] | None,
    card_worktrees: dict[str, str] | None,
) -> str | None:
    wt_path = wt["path"]
    if card_worktrees:
        for cid, raw_cwt in card_worktrees.items():
            if not raw_cwt:
                continue
            try:
                if str(_realpath_path(raw_cwt)) == wt_path:
                    return cid
            except OSError:
                continue
    if card_statuses:
        if wt_path in card_statuses:
            return wt_path
        branch = str(wt.get("branch") or "")
        if "/" in branch:
            tail = branch.rsplit("/", 1)[-1]
            if tail in card_statuses:
                return tail
    return None


def gc_worktrees(
    repo_root: Path | str,
    card_statuses: dict[str, str] | None = None,
    active_presence_worktrees: set[str] | list[str] | tuple[str, ...] | None = None,
    target_branch: str | None = None,
    confirm: bool = False,
    *,
    dry_run: bool | None = None,
    card_worktrees: dict[str, str] | None = None,
    allow_dirty_with_backup: bool = False,
) -> dict[str, Any]:
    """List (default dry-run) or non-destructively remove clean, merged, unlocked, non-active worktrees."""
    primary = resolve_primary_repo_root(repo_root)
    effective_confirm = (not bool(dry_run)) if dry_run is not None else bool(confirm)

    active_set: set[str] = set()
    for p in active_presence_worktrees or ():
        s = str(p or "").strip()
        if s and not _has_control_chars(s):
            active_set.add(str(_realpath_path(Path(s).expanduser())))

    eligible: list[dict[str, Any]] = []
    eligible_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    removed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    skipped_active_prunable = False

    for wt in discover_worktrees(primary, target_branch=target_branch):
        wt_path = wt["path"]
        is_prunable_missing = bool(wt["prunable"] or not wt["exists"])
        if wt["is_primary"] or wt["bare"]:
            skipped.append({"path": wt_path, "reason": "primary_or_bare"})
            continue
        if wt["locked"]:
            skipped.append({"path": wt_path, "reason": "locked"})
            continue
        if wt["active_git_op"] is not None:
            skipped.append({"path": wt_path, "reason": f"active_git_op:{wt['active_git_op']}"})
            continue
        requires_backup = False
        if wt["dirty_files"] > 0:
            if not allow_dirty_with_backup:
                skipped.append({"path": wt_path, "reason": f"dirty:{wt['dirty_files']}"})
                continue
            requires_backup = True
        if wt_path in active_set:
            if is_prunable_missing:
                skipped_active_prunable = True
            skipped.append({"path": wt_path, "reason": "active_presence"})
            continue

        bound_card = _match_bound_card_id(wt, card_statuses, card_worktrees)
        if bound_card is not None and card_statuses is not None:
            status = str(card_statuses.get(bound_card) or "").strip().lower()
            if status not in CLOSED_CARD_STATUSES:
                if is_prunable_missing:
                    skipped_active_prunable = True
                skipped.append({"path": wt_path, "reason": f"active_card:{bound_card}:{status or 'unknown'}"})
                continue

        if wt["prunable"] and not wt["exists"]:
            merge_res = {"merged": True, "method": "prunable"}
        elif requires_backup:
            merge_res = {"merged": False, "method": "dirty_with_backup"}
        else:
            merge_res = verify_branch_merged(
                primary,
                wt_path,
                branch=wt["branch"],
                head_sha=wt["head_sha"],
                target_branch=target_branch,
            )
            if not merge_res["merged"]:
                skipped.append({"path": wt_path, "reason": f"unmerged:{merge_res['method']}"})
                continue

        entry: dict[str, Any] = {
            "path": wt_path,
            "branch": wt["branch"],
            "provider": wt["provider"],
            "bound_card": bound_card,
            "merge_method": merge_res["method"],
            "prunable": wt["prunable"],
            "read_only": bool(wt.get("read_only", False)),
            "requires_backup": requires_backup,
        }
        eligible.append(entry)
        eligible_pairs.append((wt, entry))

    if effective_confirm:
        prunable_entries: list[dict[str, Any]] = []
        for wt, entry in eligible_pairs:
            if wt["exists"]:
                wt_obj = Path(entry["path"])
                backup_ref: str | None = None
                backup_sha: str | None = None
                if entry["requires_backup"]:
                    try:
                        snap = snapshot_dirty_worktree(primary, wt_obj, label=wt_obj.name)
                        backup_ref = snap["ref"]
                        backup_sha = _verify_backup_ref(primary, backup_ref)
                    except WorktreeError as exc:
                        skipped.append({"path": entry["path"], "reason": f"backup_failed:{exc}"})
                        continue
                    gate = evaluate_worktree_safety_gate(
                        port_range_valid=True,
                        no_port_overlap=True,
                        no_symlink_escape=True,
                        read_only_mode=False,
                        is_write_op=False,
                        is_dirty_discard=True,
                        backup_ref_verified=(backup_sha is not None),
                        is_active_backup_prune=False,
                        prune_confirmed=False,
                    )
                    if not gate["allow"]:
                        skipped.append({"path": entry["path"], "reason": gate["decision"]})
                        continue

                if entry["read_only"] or not os.access(wt_obj, os.W_OK):
                    try:
                        unlock_read_only_worktree(wt_obj, primary_root=primary)
                    except WorktreeError as exc:
                        skipped.append({"path": entry["path"], "reason": f"unlock_failed:{exc}"})
                        continue

                if entry["requires_backup"]:
                    cleaned_ok, clean_err = _clean_dirty_linked_worktree_for_removal(primary, wt_obj)
                    if not cleaned_ok:
                        skipped.append({"path": entry["path"], "reason": f"remove_failed:{clean_err}"})
                        continue

                rm_proc = _run_git(primary, ["worktree", "remove", entry["path"]])
                if rm_proc.returncode == 0:
                    _remove_worktree_lineage_entry(primary, entry["path"])
                    if backup_ref is not None:
                        entry = {**entry, "backup_ref": backup_ref, "backup_sha": backup_sha}
                    removed.append(entry)
                else:
                    err = (rm_proc.stderr or rm_proc.stdout or "worktree remove failed").strip()
                    skipped.append({"path": entry["path"], "reason": f"remove_failed:{err}"})
            else:
                prunable_entries.append(entry)

        if prunable_entries:
            if skipped_active_prunable:
                for entry in prunable_entries:
                    skipped.append({"path": entry["path"], "reason": "skipped_prune_active_prunable"})
            else:
                prune_proc = _run_git(primary, ["worktree", "prune"])
                if prune_proc.returncode == 0:
                    for entry in prunable_entries:
                        _remove_worktree_lineage_entry(primary, entry["path"])
                    removed.extend(prunable_entries)
                else:
                    err = (prune_proc.stderr or prune_proc.stdout or "worktree prune failed").strip()
                    for entry in prunable_entries:
                        skipped.append({"path": entry["path"], "reason": f"remove_failed:{err}"})

    return {
        "dry_run": not effective_confirm,
        "eligible": eligible,
        "removed": removed,
        "skipped": skipped,
    }


def _detect_signature_format(output: str) -> str | None:
    low = output.lower()
    if "[gnupg:]" in low or "gpg:" in low:
        if "gpgsm" in low or "x.509" in low:
            return "x509"
        return "gpg"
    if 'good "git" signature' in low or "ssh" in low:
        return "ssh"
    return None


def verify_commit_signature(repo_root: Path | str, rev: str = "HEAD") -> dict[str, Any]:
    """Verify a commit's GPG/SSH/X.509 signature via ``git verify-commit --raw`` (fail-closed)."""
    clean_rev = str(rev or "").strip()
    if not clean_rev or _has_control_chars(clean_rev) or clean_rev.startswith("-"):
        return {
            "rev": str(rev or ""),
            "signed": False,
            "valid": False,
            "format": None,
            "reason": "invalid_rev",
        }
    primary = resolve_primary_repo_root(repo_root)
    proc = _run_git(primary, ["verify-commit", "--raw", clean_rev])
    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part).strip()
    low = combined.lower()
    sig_format = _detect_signature_format(combined)

    if proc.returncode != 0:
        has_sig_evidence = (
            "[gnupg:]" in low
            or ("signature" in low and "no signature" not in low)
        )
        if "no signature" in low or not has_sig_evidence:
            reason = "no_signature"
            signed = False
        elif _BAD_GPG_RE.search(combined):
            reason = "bad_or_untrusted_signature"
            signed = True
        else:
            reason = combined.splitlines()[-1].strip() if combined else f"git_exit_{proc.returncode}"
            signed = has_sig_evidence
        return {
            "rev": clean_rev,
            "signed": signed,
            "valid": False,
            "format": sig_format,
            "reason": reason,
        }

    if not combined:
        return {
            "rev": clean_rev,
            "signed": False,
            "valid": False,
            "format": None,
            "reason": "empty_verification_output",
        }

    if _BAD_GPG_RE.search(combined) or "no signature" in low or "bad signature" in low:
        return {
            "rev": clean_rev,
            "signed": True,
            "valid": False,
            "format": sig_format,
            "reason": "bad_or_untrusted_signature",
        }

    good_sig = bool(
        _GOOD_GPG_RE.search(combined)
        or 'good "git" signature' in low
        or "good signature" in low
    )
    if not good_sig:
        return {
            "rev": clean_rev,
            "signed": True,
            "valid": False,
            "format": sig_format,
            "reason": "unrecognized_verification_output",
        }

    return {
        "rev": clean_rev,
        "signed": True,
        "valid": True,
        "format": sig_format or "unknown",
        "reason": "verified",
    }


def verify_commits_signed(repo_root: Path | str, revs: list[str]) -> dict[str, Any]:
    """Verify signatures across all ``revs``; fails closed on any unsigned or untrusted commit."""
    primary = resolve_primary_repo_root(repo_root)
    results: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    for rev in revs:
        res = verify_commit_signature(primary, rev)
        results.append(res)
        if not res["valid"]:
            failed.append({"rev": res["rev"], "reason": res["reason"]})

    checked = len(results)
    if checked == 0:
        summary = "0 commit(s) checked"
    elif failed:
        summary = f"{checked - len(failed)}/{checked} commit(s) verified signed; {len(failed)} failed"
    else:
        summary = f"all {checked} commit(s) verified signed"

    return {
        "ok": len(failed) == 0,
        "checked": checked,
        "failed": failed,
        "results": results,
        "summary": summary,
    }


def commits_touching_paths(
    repo_root: Path | str,
    paths: list[str],
    rev_range: str = "HEAD",
    max_count: int = 20,
) -> list[str]:
    """Return commit SHAs (up to ``max_count``) touching any of ``paths`` in ``rev_range``."""
    clean_range = str(rev_range or "HEAD").strip()
    if not clean_range or _has_control_chars(clean_range) or clean_range.startswith("-"):
        raise WorktreeError(f"Invalid rev_range {rev_range!r}")
    limit = max(1, int(max_count))
    clean_paths: list[str] = []
    for p in paths:
        s = str(p or "").strip()
        if not s or _has_control_chars(s) or s.startswith("-"):
            raise WorktreeError(f"Invalid path filter {p!r}")
        clean_paths.append(s)
    if not clean_paths:
        return []

    primary = resolve_primary_repo_root(repo_root)
    proc = _run_git(
        primary,
        ["log", "--format=%H", f"-n{limit}", clean_range, "--", *clean_paths],
    )
    if proc.returncode != 0:
        return []
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
