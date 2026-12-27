"""``companion_git`` Reference Adapter for the SwarmCNS Storage Substrate SPI.

Pure Python standard-library adapter mounting an external Git repository at a
configured local path under canonical ``cns://companion_git/<mount_id>/<key>``
addressing with zero import-time ``sqlite3``, ``importlib.metadata``, ``yaml``,
or third-party overhead.

Guarantees:
  - Mount identity is keyed by ``realpath(--git-common-dir)`` resolved under
    stripped Git environment variables (validating the target is a real Git
    repository).
  - Rejects mount paths that equal, sit inside, contain, or share a Git common
    dir with ``primary_repo_root`` (raising :class:`PathEscapeError`).
  - Rejects symlink mount roots and any symlink/traversal escaping mount
    boundaries (``O_NOFOLLOW`` + lexical confinement inherited from
    :class:`GitPlainStore`).
  - All Git subprocesses execute ``git -C <mount_root>`` with ``GIT_DIR``,
    ``GIT_WORK_TREE``, ``GIT_INDEX_FILE``, ``GIT_OBJECT_DIRECTORY``,
    ``GIT_ALTERNATE_OBJECT_DIRECTORIES``, and ``GIT_COMMON_DIR`` stripped from
    the subprocess environment so primary-repo dirty state, staged index, or
    refs never bleed into mounted companion repositories.
  - Provides :class:`CompanionGitLeaseProvider`,
    :class:`CompanionGitSnapshotProvider`, and
    :class:`CompanionGitChangeSetProvider` compatible with
    :func:`acquire_multi_mount_mutexes`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time
from typing import Any, Iterator, Mapping, Sequence

if __package__:
    from .cns_storage import (
        AppendResult,
        ArtifactEntry,
        ArtifactMeta,
        DEFAULT_BACKEND,
        DEFAULT_SCOPE_LATTICE,
        ExpectedVersion,
        InvalidObjRefError,
        Locked,
        MountNotFoundError,
        ObjRef,
        PathEscapeError,
        ReadResult,
        Readable,
        Redacted,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        StatResult,
        StorageError,
        StoreCapabilities,
        UnsupportedCapabilityError,
        VersionConflictError,
        ViewerContext,
        WriteResult,
        _check_confined_lexical_path,
        validate_backend_id,
        validate_mount_id,
        validate_scope_id,
    )
    from .cns_storage_git import GitPlainStore
    from .cns_storage_leases import (
        DEFAULT_LEASE_TTL_S,
        FenceVerdict,
        GitPlainLeaseProvider,
        LeaseCapabilities,
        LeaseRecord,
        MutexHandle,
        MutexScope,
        NON_GIT_NEGATIVE_MEMORY_PREFIX,
        ScopedRefPattern,
        SnapshotDiffStat,
        SnapshotRecord,
        VALID_MUTEX_SCOPES,
        WorkspaceCapabilities,
        _coerce_ref_or_pattern,
        normalize_owns_refs,
        pattern_matches_ref,
    )
else:  # pragma: no cover - direct framework/ import path
    from cns_storage import (  # type: ignore[no-redef]
        AppendResult,
        ArtifactEntry,
        ArtifactMeta,
        DEFAULT_BACKEND,
        DEFAULT_SCOPE_LATTICE,
        ExpectedVersion,
        InvalidObjRefError,
        Locked,
        MountNotFoundError,
        ObjRef,
        PathEscapeError,
        ReadResult,
        Readable,
        Redacted,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        StatResult,
        StorageError,
        StoreCapabilities,
        UnsupportedCapabilityError,
        VersionConflictError,
        ViewerContext,
        WriteResult,
        _check_confined_lexical_path,
        validate_backend_id,
        validate_mount_id,
        validate_scope_id,
    )
    from cns_storage_git import GitPlainStore  # type: ignore[no-redef]
    from cns_storage_leases import (  # type: ignore[no-redef]
        DEFAULT_LEASE_TTL_S,
        FenceVerdict,
        GitPlainLeaseProvider,
        LeaseCapabilities,
        LeaseRecord,
        MutexHandle,
        MutexScope,
        NON_GIT_NEGATIVE_MEMORY_PREFIX,
        ScopedRefPattern,
        SnapshotDiffStat,
        SnapshotRecord,
        VALID_MUTEX_SCOPES,
        WorkspaceCapabilities,
        _coerce_ref_or_pattern,
        normalize_owns_refs,
        pattern_matches_ref,
    )


COMPANION_GIT_BACKEND: str = "companion_git"
PRE_CLAIM_REF_PREFIX: str = "refs/cns/pre-claim"
LEGACY_PRE_CLAIM_REF_PREFIX: str = "refs/eos/pre-claim"  # legacy dual-read compatibility shim

STRIPPED_GIT_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)

_GIT_TIMEOUT_SECONDS: float = 30.0
_SAFE_REF_COMPONENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_FORBIDDEN_REF_SUBSTRINGS: tuple[str, ...] = ("..", "//", "@{", "\\", "~", "^", ":", "?", "*", "[")

_COMPANION_LOCK = threading.RLock()
_COMPANION_STORES: dict[tuple[Path, str], CompanionGitStore] = {}


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or (0x7F <= ord(ch) <= 0x9F) for ch in value)


def _realpath_path(path: Path | str) -> Path:
    return Path(os.path.realpath(os.fspath(path)))


def build_sanitized_git_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a copy of ``base_env`` (or ``os.environ``) with repo-bleed Git vars removed."""
    env = dict(os.environ if base_env is None else base_env)
    for var in STRIPPED_GIT_ENV_VARS:
        env.pop(var, None)
    return env


def run_companion_git(
    mount_root: Path | str,
    args: Sequence[str],
    *,
    timeout: float = _GIT_TIMEOUT_SECONDS,
    input_bytes: bytes | None = None,
    input_text: str | None = None,
    text: bool = True,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[Any]:
    """Execute ``git -C <mount_root> <args...>`` with stripped Git environment variables."""
    resolved_root = _realpath_path(Path(mount_root).expanduser())
    cmd = ["git", "-C", str(resolved_root), *[str(a) for a in args]]
    clean_env = build_sanitized_git_env(env)
    try:
        return subprocess.run(
            cmd,
            input=input_text if text else input_bytes,
            capture_output=True,
            text=text,
            timeout=timeout,
            env=clean_env,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        empty: Any = "" if text else b""
        err_val: Any = str(exc) if text else str(exc).encode("utf-8", errors="replace")
        return subprocess.CompletedProcess(cmd, returncode=127, stdout=empty, stderr=err_val)


def _resolve_rev_parse_path(base: Path, raw_out: str) -> Path | None:
    clean = str(raw_out or "").strip()
    if not clean or _has_control_chars(clean):
        return None
    cand = Path(clean)
    if not cand.is_absolute():
        cand = base / cand
    return _realpath_path(cand)


_COMPANION_COMMON_DIR_CACHE: dict[str, tuple[tuple[Any, ...], Path | None]] = {}
_COMPANION_COMMON_DIR_CACHE_LOCK = threading.Lock()
_COMPANION_COMMON_DIR_CACHE_MAX = 256


def clear_companion_git_cache() -> None:
    """Clear the bounded stat-keyed companion ``--git-common-dir`` cache."""
    with _COMPANION_COMMON_DIR_CACHE_LOCK:
        _COMPANION_COMMON_DIR_CACHE.clear()


def _lstat_sig(path: Path) -> tuple[int, int, int, int] | None:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return (st.st_mode, st.st_ino, st.st_size, st.st_mtime_ns)


def _load_cns_worktree() -> Any:
    try:
        if __package__:
            from . import cns_worktree
        else:  # pragma: no cover - direct framework/ import path
            import cns_worktree  # type: ignore[no-redef]
        return cns_worktree
    except ImportError:
        return None


def _commondir_target_sig(git_dir: Path) -> tuple[Any, ...] | None:
    cd_file = git_dir / "commondir"
    cd_sig = _lstat_sig(cd_file)
    if cd_sig is None:
        return (None, None, None, None)
    if not stat.S_ISREG(cd_sig[0]) or cd_sig[2] > 1024:
        # Symlink, non-regular, or oversized commondir pointer: probe live without caching.
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(cd_file, flags)
    except OSError:
        return None
    try:
        raw = os.read(fd, 1024).decode("utf-8", errors="replace")
    except OSError:
        return None
    finally:
        os.close(fd)
    target_raw = raw.strip()
    if not target_raw or _has_control_chars(target_raw):
        return None
    target = Path(target_raw)
    if not target.is_absolute():
        target = git_dir / target
    common_dir = _realpath_path(target)
    return (
        cd_sig,
        str(common_dir),
        _lstat_sig(common_dir),
        _lstat_sig(common_dir / "HEAD"),
    )


def _home_marker_cache_sig(
    base: Path,
    common_dir_hint: Path | None = None,
) -> tuple[bool, tuple[bool, ...] | None]:
    """Return ``(cacheable, marker_presence_tuple)`` for ``realpath(HOME)`` checks."""
    home_env = os.environ.get("HOME")
    if home_env:
        try:
            home_resolved: Path | None = _realpath_path(Path(home_env).expanduser())
        except OSError:
            return (False, None)
    else:
        try:
            home_resolved = _realpath_path(Path.home())
        except (OSError, RuntimeError):
            home_resolved = None
    if home_resolved is None:
        return (True, None)
    applies = base == home_resolved or (
        common_dir_hint is not None
        and common_dir_hint.name == ".git"
        and common_dir_hint.parent == home_resolved
    )
    if not applies:
        return (True, None)
    cns_worktree = _load_cns_worktree()
    if cns_worktree is None:
        return (False, None)
    markers = cns_worktree._EXPLICIT_HOME_CNS_MARKERS
    return (True, tuple(cns_worktree._has_marker_file(home_resolved, (parts,)) for parts in markers))


def _read_gitfile_target_sig(dot_git: Path, base: Path) -> tuple[Any, ...] | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(dot_git, flags)
    except OSError:
        return None
    try:
        if os.fstat(fd).st_size > 1024:
            return None
        raw = os.read(fd, 1024).decode("utf-8", errors="replace")
    except OSError:
        return None
    finally:
        os.close(fd)
    first = raw.splitlines()[0].strip() if raw else ""
    if not first.startswith("gitdir:"):
        return None
    target_raw = first[len("gitdir:"):].strip()
    if not target_raw or _has_control_chars(target_raw):
        return None
    target = Path(target_raw)
    if not target.is_absolute():
        target = base / target
    target_resolved = _realpath_path(target)
    t_sig = _lstat_sig(target_resolved)
    if t_sig is None or stat.S_ISLNK(t_sig[0]):
        return None
    cd_target_sig = _commondir_target_sig(target_resolved)
    if cd_target_sig is None:
        return None
    return (str(target_resolved), t_sig, cd_target_sig, _lstat_sig(target_resolved / "HEAD"))


def _companion_common_dir_cache_sig(base: Path) -> tuple[Any, ...] | None:
    dot_git = base / ".git"
    dg_sig = _lstat_sig(dot_git)
    if dg_sig is None or stat.S_ISLNK(dg_sig[0]):
        return None
    home_env = os.environ.get("HOME")
    if stat.S_ISDIR(dg_sig[0]):
        cd_target_sig = _commondir_target_sig(dot_git)
        if cd_target_sig is None:
            return None
        common_hint = Path(cd_target_sig[1]) if cd_target_sig[1] is not None else dot_git
        cacheable, home_markers_sig = _home_marker_cache_sig(base, common_hint)
        if not cacheable:
            return None
        return (home_env, home_markers_sig, "dir", dg_sig, cd_target_sig, _lstat_sig(dot_git / "HEAD"))
    if stat.S_ISREG(dg_sig[0]):
        gf_sig = _read_gitfile_target_sig(dot_git, base)
        if gf_sig is None:
            return None
        target_resolved_str, _t_sig, cd_target_sig, _head_sig = gf_sig
        common_hint = Path(cd_target_sig[1]) if cd_target_sig[1] is not None else Path(target_resolved_str)
        cacheable, home_markers_sig = _home_marker_cache_sig(base, common_hint)
        if not cacheable:
            return None
        return (home_env, home_markers_sig, "file", dg_sig, gf_sig)
    return None


def resolve_companion_git_common_dir(mount_root: Path | str) -> Path | None:
    """Resolve ``realpath(--git-common-dir)`` strictly under a sanitized Git environment."""
    raw = str(mount_root or "").strip()
    if not raw or _has_control_chars(raw):
        return None
    base = _realpath_path(Path(raw).expanduser())
    if not base.is_dir():
        return None
    cache_key = str(base)
    cache_sig = _companion_common_dir_cache_sig(base)
    if cache_sig is not None:
        with _COMPANION_COMMON_DIR_CACHE_LOCK:
            cached = _COMPANION_COMMON_DIR_CACHE.get(cache_key)
            if cached is not None and cached[0] == cache_sig:
                return cached[1]
    cns_worktree = _load_cns_worktree()
    home_resolved: Path | None = None
    if cns_worktree is not None:
        try:
            has_git, _marker_root, home_resolved = cns_worktree._find_git_boundary_or_workspace_root(base)
            if not has_git:
                return None
        except Exception:
            return None
    proc = run_companion_git(base, ["rev-parse", "--git-common-dir"])
    if proc.returncode != 0:
        return None
    try:
        if cns_worktree is not None:
            common_dir = cns_worktree._resolve_git_rev_parse_path(base, proc.stdout)
        else:
            common_dir = _resolve_rev_parse_path(base, proc.stdout)
    except Exception:
        common_dir = _resolve_rev_parse_path(base, proc.stdout)
    if (
        common_dir is not None
        and cns_worktree is not None
        and common_dir.name == ".git"
        and cns_worktree._is_uninitialized_home(common_dir.parent, home_resolved)
    ):
        return None
    if cache_sig is not None:
        post_sig = _companion_common_dir_cache_sig(base)
        if post_sig == cache_sig:
            with _COMPANION_COMMON_DIR_CACHE_LOCK:
                if cache_key not in _COMPANION_COMMON_DIR_CACHE and len(_COMPANION_COMMON_DIR_CACHE) >= _COMPANION_COMMON_DIR_CACHE_MAX:
                    _COMPANION_COMMON_DIR_CACHE.pop(next(iter(_COMPANION_COMMON_DIR_CACHE)))
                _COMPANION_COMMON_DIR_CACHE[cache_key] = (cache_sig, common_dir)
    return common_dir


def _reject_intermediate_symlinks(
    expanded: Path,
    *,
    primary_repo_root: Path | str | None = None,
) -> None:
    """Reject symlinks on ``expanded`` and any intermediate ancestor segment."""
    if os.path.islink(str(expanded)) or expanded.is_symlink():
        raise PathEscapeError(f"Symlink companion_git mount root rejected: {expanded}")
    expanded_abs = expanded if expanded.is_absolute() else (Path.cwd() / expanded)
    if ".." in expanded_abs.parts:
        raise PathEscapeError(f"Path traversal ('..') rejected in companion_git mount root: {expanded}")

    if primary_repo_root is not None:
        primary_raw = Path(primary_repo_root).expanduser()
        primary_resolved = _realpath_path(primary_raw)
        rel_lexical: Path | None = None
        for anchor in (primary_raw, primary_resolved):
            try:
                rel_lexical = expanded_abs.relative_to(anchor)
                break
            except ValueError:
                continue
        if rel_lexical is None:
            for ancestor in reversed(expanded_abs.parents):
                try:
                    if _realpath_path(ancestor) == primary_resolved:
                        if os.path.islink(str(ancestor)) or ancestor.is_symlink():
                            raise PathEscapeError(
                                f"Symlink ancestor inside companion_git mount path rejected: {ancestor}"
                            )
                        rel_lexical = expanded_abs.relative_to(ancestor)
                        break
                except OSError:
                    continue
        if rel_lexical is not None:
            cursor = primary_resolved
            for part in rel_lexical.parts:
                cursor = cursor / part
                if os.path.islink(str(cursor)) or cursor.is_symlink():
                    raise PathEscapeError(
                        f"Intermediate symlink inside primary repo rejected for companion_git mount: {cursor}"
                    )

    # Skip only top-level OS aliases like /var -> /private/var and /tmp -> /private/tmp.
    cursor = Path(expanded_abs.parts[0]) if expanded_abs.parts else expanded_abs
    for idx, part in enumerate(expanded_abs.parts[1:], start=1):
        cursor = cursor / part
        if idx >= 2 and (os.path.islink(str(cursor)) or cursor.is_symlink()):
            raise PathEscapeError(f"Intermediate symlink rejected for companion_git mount root: {cursor}")


def validate_companion_mount_root(
    mount_root: Path | str,
    *,
    primary_repo_root: Path | str | None = None,
) -> tuple[Path, Path]:
    """Validate companion mount directory, symlink safety, Git identity, and non-overlap.

    Returns ``(resolved_mount_root, realpath_git_common_dir)``.
    """
    raw_str = str(mount_root or "").strip()
    if not raw_str or _has_control_chars(raw_str):
        raise PathEscapeError(f"Invalid companion_git mount path: {mount_root!r}")

    expanded = Path(raw_str).expanduser()
    _reject_intermediate_symlinks(expanded, primary_repo_root=primary_repo_root)
    if not expanded.exists():
        raise StorageError(f"companion_git mount path does not exist: {expanded}")
    if not expanded.is_dir():
        raise StorageError(f"companion_git mount path is not a directory: {expanded}")

    resolved_mount = _realpath_path(expanded)
    common_dir = resolve_companion_git_common_dir(resolved_mount)
    if common_dir is None:
        raise StorageError(
            f"companion_git mount path is not a valid Git repository: {resolved_mount}"
        )

    if primary_repo_root is not None:
        primary_resolved = _realpath_path(Path(primary_repo_root).expanduser())
        if resolved_mount == primary_resolved:
            raise PathEscapeError(
                f"companion_git mount root {resolved_mount} overlaps primary repo root {primary_resolved}"
            )
        if resolved_mount.is_relative_to(primary_resolved):
            raise PathEscapeError(
                f"companion_git mount root {resolved_mount} lies inside primary repo root {primary_resolved}"
            )
        if primary_resolved.is_relative_to(resolved_mount):
            raise PathEscapeError(
                f"primary repo root {primary_resolved} lies inside companion_git mount root {resolved_mount}"
            )
        primary_common = resolve_companion_git_common_dir(primary_resolved)
        if primary_common is not None and common_dir == primary_common:
            raise PathEscapeError(
                f"companion_git mount root {resolved_mount} shares --git-common-dir "
                f"{common_dir} with primary repo root {primary_resolved}"
            )

    return resolved_mount, common_dir


def _validate_git_ref(ref: str, *, label: str = "ref") -> str:
    clean = str(ref or "").strip()
    if not clean or _has_control_chars(clean) or any(ch.isspace() for ch in clean):
        raise StorageError(f"Invalid {label}: {ref!r}")
    if clean.startswith("-"):
        raise StorageError(f"Unsafe {label} starting with '-': {ref!r}")
    for bad in _FORBIDDEN_REF_SUBSTRINGS:
        if bad in clean:
            raise StorageError(f"Unsafe {label} containing {bad!r}: {ref!r}")
    return clean


def _validate_ref_segment(value: str, *, label: str) -> str:
    clean = str(value or "").strip()
    if not clean or not _SAFE_REF_COMPONENT_RE.fullmatch(clean):
        raise StorageError(f"Invalid {label} segment for Git ref: {value!r}")
    return clean


def _split_card_uid(card_uid: str, epic_id: str, card_id: str) -> tuple[str, str]:
    if epic_id and card_id:
        return epic_id, card_id
    raw = str(card_uid or "").strip()
    if ":" in raw:
        left, right = raw.split(":", 1)
        if left and right:
            return left, right
    if "/" in raw:
        left, right = raw.split("/", 1)
        if left and right:
            return left, right
    raise ValueError(f"Cannot derive (epic_id, card_id) from card_uid={card_uid!r}")


class CompanionGitStore:
    """``ArtifactStoreProvider`` mounting an external Git repository under ``companion_git``."""

    def __init__(
        self,
        mount_root: Path | str,
        *,
        mount_id: str,
        primary_repo_root: Path | str | None = None,
        default_scope: ScopeId = SCOPE_REPO_PRIVATE,
        scope_resolver: Any = None,
        allow_plaintext_disk_index: bool = True,
    ) -> None:
        validate_mount_id(mount_id)
        validate_scope_id(default_scope)
        resolved_mount, common_dir = validate_companion_mount_root(
            mount_root,
            primary_repo_root=primary_repo_root,
        )
        self._mount_id = mount_id
        self._mount_root = resolved_mount
        self._git_common_dir = common_dir
        self._primary_repo_root = (
            _realpath_path(Path(primary_repo_root).expanduser())
            if primary_repo_root is not None
            else None
        )
        self._default_scope = default_scope
        self._allow_plaintext_disk_index = bool(allow_plaintext_disk_index)
        self._caps = StoreCapabilities(
            backend_id=COMPANION_GIT_BACKEND,
            posix_path_backed=True,
            supports_cas=True,
            supports_append_log=True,
            supports_blobs=True,
            supports_worktrees=True,
            supports_git_history=True,
            supports_locking=True,
            allow_plaintext_disk_index=self._allow_plaintext_disk_index,
        )
        self._workspace_caps = WorkspaceCapabilities(
            supports_worktrees=True,
            supports_branches=True,
            supports_signed_commits=True,
        )
        self._delegate = GitPlainStore(
            resolved_mount,
            mount_id=mount_id,
            default_scope=default_scope,
            scope_resolver=scope_resolver,
            allow_plaintext_disk_index=self._allow_plaintext_disk_index,
        )

    @property
    def mount_id(self) -> str:
        return self._mount_id

    @property
    def mount_root(self) -> Path:
        return self._mount_root

    @property
    def git_common_dir(self) -> Path:
        return self._git_common_dir

    @property
    def common_dir_key(self) -> str:
        return str(self._git_common_dir)

    @property
    def primary_repo_root(self) -> Path | None:
        return self._primary_repo_root

    def capabilities(self) -> StoreCapabilities:
        return self._caps

    def workspace_capabilities(self) -> WorkspaceCapabilities:
        return self._workspace_caps

    def run_git(
        self,
        args: Sequence[str],
        *,
        timeout: float = _GIT_TIMEOUT_SECONDS,
        input_bytes: bytes | None = None,
        input_text: str | None = None,
        text: bool = True,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[Any]:
        """Run ``git`` strictly inside this companion mount with stripped Git env vars."""
        return run_companion_git(
            self._mount_root,
            args,
            timeout=timeout,
            input_bytes=input_bytes,
            input_text=input_text,
            text=text,
            env=env,
        )

    def _to_delegate_ref(self, ref: ObjRef) -> ObjRef:
        if not isinstance(ref, ObjRef):
            raise TypeError(f"Expected ObjRef, got {type(ref).__name__}")
        if ref.backend != COMPANION_GIT_BACKEND or ref.mount != self._mount_id:
            raise MountNotFoundError(
                f"CompanionGitStore({self._mount_id!r}) cannot serve ref {ref.uri!r}"
            )
        return ObjRef(backend=DEFAULT_BACKEND, mount=self._mount_id, logical_key=ref.logical_key)

    def _remap_ref(self, ref: ObjRef) -> ObjRef:
        return ObjRef(backend=COMPANION_GIT_BACKEND, mount=self._mount_id, logical_key=ref.logical_key)

    def _remap_meta(self, meta: ArtifactMeta) -> ArtifactMeta:
        return ArtifactMeta(
            ref=self._remap_ref(meta.ref),
            scope_id=meta.scope_id,
            size_bytes=meta.size_bytes,
            version_token=meta.version_token,
            content_hash=meta.content_hash,
            updated_epoch=meta.updated_epoch,
            media_type=meta.media_type,
            is_binary=meta.is_binary,
            bucket=meta.bucket,
            legacy_path=meta.legacy_path,
            extra=meta.extra,
        )

    def _remap_read_result(self, res: ReadResult) -> ReadResult:
        if isinstance(res, Readable):
            return Readable(
                ref=self._remap_ref(res.ref),
                content=res.content,
                meta=self._remap_meta(res.meta),
                version_token=res.version_token,
                content_hash=res.content_hash,
                scope_id=res.scope_id,
                encoding=res.encoding,
                legacy_path=res.legacy_path,
            )
        if isinstance(res, Redacted):
            return Redacted(
                ref=self._remap_ref(res.ref),
                scope_id=res.scope_id,
                summary_meta=res.summary_meta,
                reason=res.reason,
            )
        if isinstance(res, Locked):
            return Locked(
                ref=self._remap_ref(res.ref),
                scope_id=res.scope_id,
                reason=res.reason,
                unlock_hint=res.unlock_hint,
            )
        return res

    def _remap_write_result(self, res: WriteResult) -> WriteResult:
        return WriteResult(
            ref=self._remap_ref(res.ref),
            version_token=res.version_token,
            content_hash=res.content_hash,
            scope_id=res.scope_id,
            size_bytes=res.size_bytes,
            created=res.created,
            previous_version_token=res.previous_version_token,
            local_path=res.local_path,
        )

    def read(
        self,
        ref: ObjRef,
        *,
        viewer: ViewerContext,
        max_bytes: int | None = None,
    ) -> ReadResult:
        dref = self._to_delegate_ref(ref)
        return self._remap_read_result(self._delegate.read(dref, viewer=viewer, max_bytes=max_bytes))

    def stat(self, ref: ObjRef, *, viewer: ViewerContext) -> StatResult:
        dref = self._to_delegate_ref(ref)
        res = self._delegate.stat(dref, viewer=viewer)
        if res is None:
            return None
        if isinstance(res, ArtifactMeta):
            return self._remap_meta(res)
        if isinstance(res, Redacted):
            return Redacted(
                ref=self._remap_ref(res.ref),
                scope_id=res.scope_id,
                summary_meta=res.summary_meta,
                reason=res.reason,
            )
        if isinstance(res, Locked):
            return Locked(
                ref=self._remap_ref(res.ref),
                scope_id=res.scope_id,
                reason=res.reason,
                unlock_hint=res.unlock_hint,
            )
        return res

    def list_refs(
        self,
        prefix: ObjRef | str,
        *,
        viewer: ViewerContext,
        recursive: bool = True,
    ) -> list[ArtifactEntry]:
        if isinstance(prefix, ObjRef):
            delegate_prefix: ObjRef | str = self._to_delegate_ref(prefix)
        elif isinstance(prefix, str) and "://" in prefix:
            parsed = ObjRef.from_uri(prefix)
            delegate_prefix = self._to_delegate_ref(parsed)
        else:
            delegate_prefix = prefix

        raw_entries = self._delegate.list_refs(delegate_prefix, viewer=viewer, recursive=recursive)
        return [
            ArtifactEntry(
                ref=self._remap_ref(entry.ref),
                scope_id=entry.scope_id,
                version_token=entry.version_token,
                content_hash=entry.content_hash,
                size_bytes=entry.size_bytes,
                updated_epoch=entry.updated_epoch,
                bucket=entry.bucket,
                is_binary=entry.is_binary,
                legacy_path=entry.legacy_path,
                meta=self._remap_meta(entry.meta) if entry.meta is not None else None,
            )
            for entry in raw_entries
        ]

    def write_cas(
        self,
        ref: ObjRef,
        content: bytes | str,
        *,
        expected_version: ExpectedVersion,
        scope_id: ScopeId,
        mode: int | None = None,
        actor: str = "",
    ) -> WriteResult:
        dref = self._to_delegate_ref(ref)
        res = self._delegate.write_cas(
            dref,
            content,
            expected_version=expected_version,
            scope_id=scope_id,
            mode=mode,
            actor=actor,
        )
        return self._remap_write_result(res)

    def append_record(
        self,
        ref: ObjRef,
        entry: Mapping[str, Any] | str | bytes,
        *,
        idempotency_key: str | None = None,
        scope_id: ScopeId,
    ) -> AppendResult:
        dref = self._to_delegate_ref(ref)
        res = self._delegate.append_record(
            dref,
            entry,
            idempotency_key=idempotency_key,
            scope_id=scope_id,
        )
        return AppendResult(
            ref=self._remap_ref(res.ref),
            scope_id=res.scope_id,
            seq=res.seq,
            version_token=res.version_token,
            content_hash=res.content_hash,
            idempotency_key=res.idempotency_key,
            deduplicated=res.deduplicated,
        )

    def transition_bucket(
        self,
        src_ref: ObjRef,
        dst_ref: ObjRef,
        updated_content: bytes | str | None,
        *,
        expected_src_version: ExpectedVersion,
        scope_id: ScopeId,
    ) -> WriteResult:
        dsrc = self._to_delegate_ref(src_ref)
        ddst = self._to_delegate_ref(dst_ref)
        res = self._delegate.transition_bucket(
            dsrc,
            ddst,
            updated_content,
            expected_src_version=expected_src_version,
            scope_id=scope_id,
        )
        return self._remap_write_result(res)

    def read_blob(self, ref: ObjRef, *, viewer: ViewerContext) -> ReadResult:
        dref = self._to_delegate_ref(ref)
        return self._remap_read_result(self._delegate.read_blob(dref, viewer=viewer))

    def write_blob(
        self,
        ref: ObjRef,
        data: bytes,
        *,
        expected_version: ExpectedVersion,
        scope_id: ScopeId,
        mode: int | None = None,
    ) -> WriteResult:
        dref = self._to_delegate_ref(ref)
        res = self._delegate.write_blob(
            dref,
            data,
            expected_version=expected_version,
            scope_id=scope_id,
            mode=mode,
        )
        return self._remap_write_result(res)

    def purge_trashed_only(
        self,
        ref: ObjRef,
        *,
        actor: str,
        reason: str,
        gate_verdict: str,
    ) -> None:
        dref = self._to_delegate_ref(ref)
        self._delegate.purge_trashed_only(
            dref,
            actor=actor,
            reason=reason,
            gate_verdict=gate_verdict,
        )


def get_companion_git_store(
    mount_root: Path | str,
    *,
    mount_id: str,
    primary_repo_root: Path | str | None = None,
    default_scope: ScopeId = SCOPE_REPO_PRIVATE,
) -> CompanionGitStore:
    """Return a cached :class:`CompanionGitStore` keyed by ``(realpath(--git-common-dir), mount_id)``."""
    validate_mount_id(mount_id)
    validate_scope_id(default_scope)
    resolved_mount, common_dir = validate_companion_mount_root(
        mount_root,
        primary_repo_root=primary_repo_root,
    )
    key = (common_dir, mount_id)
    with _COMPANION_LOCK:
        existing = _COMPANION_STORES.get(key)
        if (
            existing is not None
            and existing.mount_root == resolved_mount
            and existing._default_scope == default_scope
        ):
            return existing
        store = CompanionGitStore(
            resolved_mount,
            mount_id=mount_id,
            primary_repo_root=primary_repo_root,
            default_scope=default_scope,
        )
        _COMPANION_STORES[key] = store
        return store


def clear_companion_git_store_cache() -> None:
    """Clear cached :class:`CompanionGitStore` instances (intended for tests)."""
    with _COMPANION_LOCK:
        _COMPANION_STORES.clear()


class CompanionGitLeaseProvider:
    """``LeaseProvider`` bound strictly to a mounted companion Git repository."""

    def __init__(
        self,
        mount_root: Path | str,
        *,
        mount_id: str,
        primary_repo_root: Path | str | None = None,
    ) -> None:
        validate_mount_id(mount_id)
        resolved_mount, common_dir = validate_companion_mount_root(
            mount_root,
            primary_repo_root=primary_repo_root,
        )
        self._mount_id = mount_id
        self._mount_root = resolved_mount
        self._git_common_dir = common_dir
        self._delegate = GitPlainLeaseProvider(resolved_mount, mount_id=mount_id)

    @property
    def mount_id(self) -> str:
        return self._mount_id

    @property
    def mount_root(self) -> Path:
        return self._mount_root

    @property
    def git_common_dir(self) -> Path:
        return self._git_common_dir

    def capabilities(self) -> LeaseCapabilities:
        return self._delegate.capabilities()

    def workspace_capabilities(self) -> WorkspaceCapabilities:
        return self._delegate.workspace_capabilities()

    @contextlib.contextmanager
    def acquire_mutex(
        self,
        mount_id: str,
        scope: MutexScope,
        *,
        key: str,
        shared: bool = False,
    ) -> Iterator[MutexHandle]:
        mid = validate_mount_id(mount_id)
        if mid != self._mount_id:
            raise MountNotFoundError(
                f"CompanionGitLeaseProvider({self._mount_id!r}) cannot lock mount {mid!r}"
            )
        if scope not in VALID_MUTEX_SCOPES:
            raise ValueError(f"Unsupported mutex scope: {scope!r}")
        if scope == "epic":
            with self._delegate.acquire_mutex(mid, "epic", key=key, shared=shared) as handle:
                yield handle
            return
        if scope == "board":
            with self._delegate.acquire_mutex(mid, "board", key=key, shared=shared) as handle:
                yield handle
            return
        if scope == "chain":
            with self._delegate.acquire_mutex(mid, "chain", key=key, shared=shared) as handle:
                yield handle
            return
        if scope == "followon":
            with self._delegate.acquire_mutex(mid, "followon", key=key, shared=shared) as handle:
                yield handle
            return
        if scope == "worktree_lineage":
            with self._delegate.acquire_mutex(mid, "worktree_lineage", key=key, shared=shared) as handle:
                yield handle
            return
        if scope == "guard":
            with self._delegate.acquire_mutex(mid, "guard", key=key, shared=shared) as handle:
                yield handle
            return
        with self._delegate.acquire_mutex(mid, "repo_claim", key=key, shared=shared) as handle:
            yield handle

    def acquire(
        self,
        resource: ObjRef,
        *,
        holder: str,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
        expected_epoch: int | None = None,
        expected_token: int | None = None,
    ) -> LeaseRecord:
        del resource, holder, ttl_s, expected_epoch, expected_token
        raise UnsupportedCapabilityError(
            "CompanionGitLeaseProvider supports local OS mutexes only; "
            "pair with a TTL/CAS LeaseProvider for fenced leases."
        )

    def renew(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
    ) -> LeaseRecord:
        del resource, holder, fencing_token, ttl_s
        raise UnsupportedCapabilityError(
            "CompanionGitLeaseProvider does not support TTL lease renewal."
        )

    def release(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
    ) -> LeaseRecord:
        del resource, holder, fencing_token
        raise UnsupportedCapabilityError(
            "CompanionGitLeaseProvider does not support TTL lease release."
        )

    def inspect(self, resource: ObjRef) -> LeaseRecord | None:
        del resource
        return None

    def revoke(
        self,
        resource: ObjRef,
        *,
        actor: str,
        actor_kind: str,
        reason: str,
    ) -> LeaseRecord:
        del resource, actor, actor_kind, reason
        raise UnsupportedCapabilityError(
            "CompanionGitLeaseProvider does not support TTL lease revocation."
        )

    def fence_check(
        self,
        resource: ObjRef,
        *,
        holder: str,
        fencing_token: int,
        claim_epoch: int | None = None,
    ) -> FenceVerdict:
        return FenceVerdict(
            allowed=False,
            code="unsupported_capability",
            reason="CompanionGitLeaseProvider uses OS lockfiles, not fenced TTL leases.",
            resource=resource,
            holder=holder,
            fencing_token=fencing_token,
            claim_epoch=claim_epoch,
        )


class CompanionGitSnapshotProvider:
    """``SnapshotProvider`` operating strictly inside a companion Git mount with stripped env."""

    def __init__(
        self,
        mount_root: Path | str,
        *,
        mount_id: str,
        primary_repo_root: Path | str | None = None,
    ) -> None:
        validate_mount_id(mount_id)
        resolved_mount, common_dir = validate_companion_mount_root(
            mount_root,
            primary_repo_root=primary_repo_root,
        )
        self._mount_id = mount_id
        self._mount_root = resolved_mount
        self._git_common_dir = common_dir
        self._primary_repo_root = (
            _realpath_path(Path(primary_repo_root).expanduser())
            if primary_repo_root is not None
            else None
        )

    def _ref_name(self, epic_id: str, card_id: str, epoch: int, *, prefix: str = PRE_CLAIM_REF_PREFIX) -> str:
        ep = _validate_ref_segment(epic_id, label="epic_id")
        cid = _validate_ref_segment(card_id, label="card_id")
        if isinstance(epoch, bool) or int(epoch) < 1:
            raise ValueError(f"claim_epoch must be >= 1, got {epoch!r}")
        return f"{prefix}/{ep}/{cid}/epoch_{int(epoch)}"

    def stamp_pre_claim(
        self,
        card_uid: str,
        *,
        claim_epoch: int,
        epic_id: str = "",
        card_id: str = "",
        worktree_path: Path | str | None = None,
        target_rev: str = "HEAD",
        state_payload: Mapping[str, Any] | None = None,
    ) -> SnapshotRecord:
        del state_payload
        ep_id, cid = _split_card_uid(card_uid, epic_id, card_id)
        safe_rev = _validate_git_ref(target_rev, label="target_rev")
        cwd = self._mount_root
        if worktree_path is not None:
            wt_resolved = _realpath_path(Path(worktree_path).expanduser())
            wt_common = resolve_companion_git_common_dir(wt_resolved)
            if wt_common != self._git_common_dir:
                raise PathEscapeError(
                    f"worktree_path {wt_resolved} does not belong to companion mount {self._mount_id!r}"
                )
            cwd = wt_resolved

        rev_proc = run_companion_git(cwd, ["rev-parse", "--verify", f"{safe_rev}^{{commit}}"])
        if rev_proc.returncode != 0:
            raise StorageError(
                f"Failed to resolve {safe_rev!r} in companion mount {self._mount_id!r}: {rev_proc.stderr.strip()}"
            )
        sha = rev_proc.stdout.strip()
        ref_name = self._ref_name(ep_id, cid, claim_epoch)
        zero_oid = "0" * (len(sha) if len(sha) in (40, 64) else 40)
        upd_proc = run_companion_git(self._mount_root, ["update-ref", ref_name, sha, zero_oid])
        if upd_proc.returncode != 0:
            err_msg = upd_proc.stderr.strip()
            exists_proc = run_companion_git(
                self._mount_root, ["rev-parse", "--verify", "--quiet", ref_name]
            )
            if exists_proc.returncode == 0 and exists_proc.stdout.strip():
                raise VersionConflictError(
                    f"Immutable pre-claim snapshot ref {ref_name} already exists in mount {self._mount_id!r}"
                )
            raise StorageError(
                f"Failed to update {ref_name} in companion mount {self._mount_id!r}: {err_msg}"
            )
        return SnapshotRecord(
            snapshot_id=f"{ep_id}:{cid}:epoch_{int(claim_epoch)}",
            card_uid=card_uid or f"{ep_id}:{cid}",
            claim_epoch=int(claim_epoch),
            revision_token=sha,
            content_sha256=f"sha256:{hashlib.sha256(sha.encode('utf-8')).hexdigest()}",
            created_at_epoch=time.time(),
            ref_name=ref_name,
            backend=COMPANION_GIT_BACKEND,
            mount=self._mount_id,
        )

    def resolve_snapshot(
        self,
        card_uid: str,
        *,
        claim_epoch: int | None = None,
        epic_id: str = "",
        card_id: str = "",
    ) -> SnapshotRecord | None:
        ep_id, cid = _split_card_uid(card_uid, epic_id, card_id)
        if claim_epoch is not None:
            for pfx in (PRE_CLAIM_REF_PREFIX, LEGACY_PRE_CLAIM_REF_PREFIX):
                ref_name = self._ref_name(ep_id, cid, claim_epoch, prefix=pfx)
                proc = run_companion_git(
                    self._mount_root, ["rev-parse", "--verify", "--quiet", ref_name]
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    sha = proc.stdout.strip()
                    return SnapshotRecord(
                        snapshot_id=f"{ep_id}:{cid}:epoch_{int(claim_epoch)}",
                        card_uid=card_uid or f"{ep_id}:{cid}",
                        claim_epoch=int(claim_epoch),
                        revision_token=sha,
                        content_sha256=f"sha256:{hashlib.sha256(sha.encode('utf-8')).hexdigest()}",
                        ref_name=ref_name,
                        backend=COMPANION_GIT_BACKEND,
                        mount=self._mount_id,
                    )
            return None

        ep_seg = _validate_ref_segment(ep_id, label="epic_id")
        cid_seg = _validate_ref_segment(cid, label="card_id")
        best: tuple[int, str, str] | None = None
        for pfx in (PRE_CLAIM_REF_PREFIX, LEGACY_PRE_CLAIM_REF_PREFIX):
            proc = run_companion_git(
                self._mount_root,
                [
                    "for-each-ref",
                    "--format=%(refname) %(objectname)",
                    f"{pfx}/{ep_seg}/{cid_seg}/",
                ],
            )
            if proc.returncode != 0:
                continue
            for line in proc.stdout.splitlines():
                parts = line.strip().split()
                if len(parts) != 2:
                    continue
                rname, sha = parts
                m = re.search(r"/epoch_(\d+)$", rname)
                if not m:
                    continue
                ep_num = int(m.group(1))
                if best is None or ep_num > best[0]:
                    best = (ep_num, rname, sha)
        if best is None:
            return None
        ep_num, rname, sha = best
        return SnapshotRecord(
            snapshot_id=f"{ep_id}:{cid}:epoch_{ep_num}",
            card_uid=card_uid or f"{ep_id}:{cid}",
            claim_epoch=ep_num,
            revision_token=sha,
            content_sha256=f"sha256:{hashlib.sha256(sha.encode('utf-8')).hexdigest()}",
            ref_name=rname,
            backend=COMPANION_GIT_BACKEND,
            mount=self._mount_id,
        )

    def diff_since_snapshot(
        self,
        snapshot: SnapshotRecord,
        *,
        current_state: Mapping[str, Any] | None = None,
        worktree_path: Path | str | None = None,
    ) -> SnapshotDiffStat:
        del current_state
        cwd = self._mount_root
        if worktree_path is not None:
            wt_resolved = _realpath_path(Path(worktree_path).expanduser())
            if resolve_companion_git_common_dir(wt_resolved) != self._git_common_dir:
                raise PathEscapeError(
                    f"worktree_path {wt_resolved} does not belong to companion mount {self._mount_id!r}"
                )
            cwd = wt_resolved
        base_ref = _validate_git_ref(snapshot.ref_name or snapshot.revision_token or "HEAD", label="base_ref")
        proc = run_companion_git(cwd, ["diff", "--numstat", base_ref])
        files_changed = 0
        insertions = 0
        deletions = 0
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                cols = line.split("\t")
                if len(cols) < 3:
                    continue
                files_changed += 1
                if cols[0].isdigit():
                    insertions += int(cols[0])
                if cols[1].isdigit():
                    deletions += int(cols[1])
        return SnapshotDiffStat(
            files_changed=files_changed,
            insertions=insertions,
            deletions=deletions,
            untracked_files=0,
        )

    def restore_snapshot(
        self,
        snapshot: SnapshotRecord,
        *,
        worktree_path: Path | str | None = None,
        gate_decision: str = "allow_rewind_archived",
        allow_primary_reset: bool = False,
        preserve_negative_memory: bool = True,
        negative_memory_entry: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if gate_decision not in ("allow_rewind_clean", "allow_rewind_archived"):
            return {
                "ok": False,
                "reset": False,
                "decision": gate_decision,
                "error": f"Rewind blocked by gate decision: {gate_decision}",
            }
        target_wt = self._mount_root if worktree_path is None else _realpath_path(Path(worktree_path).expanduser())
        if resolve_companion_git_common_dir(target_wt) != self._git_common_dir:
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_outside_worktree_boundary",
                "error": f"worktree_path {target_wt} is outside companion mount {self._mount_id!r}",
            }
        if target_wt == self._mount_root and not allow_primary_reset:
            return {
                "ok": False,
                "reset": False,
                "decision": "deny_primary_checkout_reset",
                "error": "Primary companion checkout reset requires allow_primary_reset=True",
            }
        target_ref = _validate_git_ref(snapshot.ref_name or snapshot.revision_token, label="snapshot_ref")
        proc = run_companion_git(target_wt, ["reset", "--hard", target_ref])
        if proc.returncode != 0:
            return {
                "ok": False,
                "reset": False,
                "decision": "git_reset_failed",
                "error": proc.stderr.strip(),
            }
        neg_mem_ref: str | None = None
        if preserve_negative_memory and negative_memory_entry is not None:
            safe_uid = "".join(
                ch if ch.isalnum() or ch in "._-" else "_" for ch in str(snapshot.card_uid or "card")
            )
            rel_nm = f"{NON_GIT_NEGATIVE_MEMORY_PREFIX}/{safe_uid}/epoch_{int(snapshot.claim_epoch)}.json"
            nm_path = _check_confined_lexical_path(self._mount_root, Path(rel_nm))
            nm_path.parent.mkdir(parents=True, exist_ok=True)
            nm_payload = {
                "version": 1,
                "card_uid": snapshot.card_uid,
                "claim_epoch": int(snapshot.claim_epoch),
                "recorded_at_epoch": time.time(),
                "summary": dict(negative_memory_entry),
            }
            nm_bytes = (json.dumps(nm_payload, sort_keys=True, indent=2) + "\n").encode("utf-8")
            fd = os.open(
                str(nm_path),
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            try:
                os.write(fd, nm_bytes)
                os.fsync(fd)
                if hasattr(os, "fchmod"):
                    os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
            neg_mem_ref = ObjRef(
                backend=COMPANION_GIT_BACKEND,
                mount=self._mount_id,
                logical_key=rel_nm,
            ).uri
        return {
            "ok": True,
            "reset": True,
            "decision": gate_decision,
            "snapshot_id": snapshot.snapshot_id,
            "revision_token": snapshot.revision_token,
            "mount_id": self._mount_id,
            "negative_memory_ref": neg_mem_ref,
        }


class CompanionGitChangeSetProvider:
    """``ChangeSetProvider`` operating strictly inside a companion Git mount with stripped env."""

    def __init__(
        self,
        mount_root: Path | str,
        *,
        mount_id: str,
        primary_repo_root: Path | str | None = None,
    ) -> None:
        validate_mount_id(mount_id)
        resolved_mount, common_dir = validate_companion_mount_root(
            mount_root,
            primary_repo_root=primary_repo_root,
        )
        self._mount_id = mount_id
        self._mount_root = resolved_mount
        self._git_common_dir = common_dir

    @property
    def mount_id(self) -> str:
        return self._mount_id

    @property
    def mount_root(self) -> Path:
        return self._mount_root

    def is_available(self) -> bool:
        return resolve_companion_git_common_dir(self._mount_root) == self._git_common_dir

    def resolve_base_revision(self, base_ref: str, head_ref: str = "HEAD") -> str:
        safe_base = _validate_git_ref(base_ref, label="base_ref")
        safe_head = _validate_git_ref(head_ref or "HEAD", label="head_ref")
        mb_proc = run_companion_git(self._mount_root, ["merge-base", safe_base, safe_head])
        if mb_proc.returncode == 0:
            mb_sha = mb_proc.stdout.strip()
            if mb_sha:
                return mb_sha
        proc = run_companion_git(self._mount_root, ["rev-parse", "--verify", f"{safe_base}^{{commit}}"])
        if proc.returncode != 0:
            raise StorageError(
                f"Unable to resolve base revision {safe_base!r} in mount {self._mount_id!r}: {proc.stderr.strip()}"
            )
        return proc.stdout.strip()

    def changed_refs(self, base_ref: str, head_ref: str = "HEAD") -> list[ObjRef | ScopedRefPattern]:
        safe_base = _validate_git_ref(base_ref, label="base_ref")
        safe_head = _validate_git_ref(head_ref, label="head_ref")
        proc = run_companion_git(
            self._mount_root,
            ["diff", "--no-renames", "--name-only", "-z", f"{safe_base}...{safe_head}"],
            text=False,
        )
        if proc.returncode != 0:
            return []
        out: list[ObjRef | ScopedRefPattern] = []
        for raw_entry in proc.stdout.split(b"\x00"):
            if not raw_entry:
                continue
            rel = raw_entry.decode("utf-8", errors="surrogateescape").replace("\\", "/").strip("/")
            if not rel:
                continue
            out.append(_coerce_ref_or_pattern(COMPANION_GIT_BACKEND, self._mount_id, rel))
        out.sort(key=lambda r: r.logical_key)
        return out

    def diff_line_count(self, base_ref: str | None, head_ref: str = "HEAD") -> int | None:
        safe_head = _validate_git_ref(head_ref, label="head_ref")
        if base_ref is None:
            args = ["diff", "--numstat", safe_head]
        else:
            safe_base = _validate_git_ref(base_ref, label="base_ref")
            args = ["diff", "--no-renames", "--numstat", f"{safe_base}...{safe_head}"]
        proc = run_companion_git(self._mount_root, args)
        if proc.returncode != 0:
            return None
        total = 0
        for line in proc.stdout.splitlines():
            cols = line.split("\t")
            if len(cols) < 3:
                continue
            if cols[0].isdigit():
                total += int(cols[0])
            if cols[1].isdigit():
                total += int(cols[1])
        return total

    def _read_blob_key(self, revision: str, rel_key: str) -> bytes | None:
        if not rel_key or "\x00" in rel_key:
            return None
        safe_rev = _validate_git_ref(revision, label="revision")
        proc = run_companion_git(
            self._mount_root,
            ["show", f"{safe_rev}:{rel_key}"],
            text=False,
        )
        if proc.returncode != 0:
            return None
        return bytes(proc.stdout)

    def read_blob(self, revision: str, ref: ObjRef | ScopedRefPattern) -> bytes | None:
        if ref.backend != COMPANION_GIT_BACKEND or ref.mount != self._mount_id:
            return None
        key = ref.logical_key if isinstance(ref, ObjRef) else ref.pattern
        return self._read_blob_key(revision, key)

    def is_ancestor(self, ancestor_rev: str, descendant_rev: str) -> bool:
        safe_anc = _validate_git_ref(ancestor_rev, label="ancestor_rev")
        safe_desc = _validate_git_ref(descendant_rev, label="descendant_rev")
        proc = run_companion_git(
            self._mount_root,
            ["merge-base", "--is-ancestor", safe_anc, safe_desc],
        )
        return proc.returncode == 0

    def compute_owned_digest(
        self,
        owns_refs: Sequence[ObjRef | ScopedRefPattern | str],
        *,
        revision: str | None = None,
        case_insensitive: bool = False,
    ) -> str | None:
        norm_owns = normalize_owns_refs(
            owns_refs,
            default_backend=COMPANION_GIT_BACKEND,
            default_mount=self._mount_id,
        )
        scoped_owns = [
            pat
            for pat in norm_owns
            if (pat.backend, pat.mount) == (COMPANION_GIT_BACKEND, self._mount_id)
        ]
        if not scoped_owns:
            return "sha256:empty"

        matched: list[tuple[str, bytes]] = []
        if revision is not None:
            safe_rev = _validate_git_ref(revision, label="revision")
            ls_proc = run_companion_git(
                self._mount_root,
                ["ls-tree", "-r", "-z", "--name-only", safe_rev],
                text=False,
            )
            if ls_proc.returncode != 0:
                return None
            for raw_name in ls_proc.stdout.split(b"\x00"):
                if not raw_name:
                    continue
                rel = raw_name.decode("utf-8", errors="surrogateescape")
                cand = _coerce_ref_or_pattern(COMPANION_GIT_BACKEND, self._mount_id, rel)
                if any(pattern_matches_ref(cand, pat, case_insensitive=case_insensitive) for pat in scoped_owns):
                    blob = self._read_blob_key(safe_rev, rel)
                    if blob is not None:
                        matched.append((rel, blob))
        else:
            ls_proc = run_companion_git(
                self._mount_root,
                ["ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                text=False,
            )
            if ls_proc.returncode != 0:
                return None
            seen_rel: set[str] = set()
            for raw_name in ls_proc.stdout.split(b"\x00"):
                if not raw_name:
                    continue
                rel = raw_name.decode("utf-8", errors="surrogateescape")
                if rel in seen_rel:
                    continue
                seen_rel.add(rel)
                cand = _coerce_ref_or_pattern(COMPANION_GIT_BACKEND, self._mount_id, rel)
                if not any(pattern_matches_ref(cand, pat, case_insensitive=case_insensitive) for pat in scoped_owns):
                    continue
                try:
                    confined = _check_confined_lexical_path(self._mount_root, Path(rel))
                except PathEscapeError:
                    continue
                if confined.is_file():
                    matched.append((rel, confined.read_bytes()))

        if not matched:
            return "sha256:empty"
        h = hashlib.sha256()
        for rel, data in sorted(matched, key=lambda item: item[0]):
            h.update(rel.encode("utf-8"))
            h.update(b"\x00")
            h.update(data)
            h.update(b"\x00")
        return f"sha256:{h.hexdigest()}"

    def load_base_policy(self, base_rev: str) -> tuple[dict[str, Any] | None, str | None]:
        for rel in (
            "cns/cns_repo_config.yaml",
            "eos/cns_repo_config.yaml",  # legacy dual-read compatibility shim
            "eos/eos_repo_config.yaml",  # legacy dual-read compatibility shim
        ):
            ref = ObjRef(backend=COMPANION_GIT_BACKEND, mount=self._mount_id, logical_key=rel)
            blob = self.read_blob(base_rev, ref)
            if blob is None:
                continue
            try:
                import yaml  # noqa: PLC0415 - lazy import keeps module pure stdlib at import time
                parsed = yaml.safe_load(blob.decode("utf-8"))
            except Exception:
                return None, None
            if isinstance(parsed, dict):
                return parsed, f"{base_rev}:{rel}"
        return None, None

    def blast_radius(self, base_ref: str, head_ref: str = "HEAD") -> int | None:
        return self.diff_line_count(base_ref, head_ref)


__all__ = [
    "COMPANION_GIT_BACKEND",
    "CompanionGitChangeSetProvider",
    "CompanionGitLeaseProvider",
    "CompanionGitSnapshotProvider",
    "CompanionGitStore",
    "LEGACY_PRE_CLAIM_REF_PREFIX",
    "PRE_CLAIM_REF_PREFIX",
    "STRIPPED_GIT_ENV_VARS",
    "build_sanitized_git_env",
    "clear_companion_git_store_cache",
    "get_companion_git_store",
    "resolve_companion_git_common_dir",
    "run_companion_git",
    "validate_companion_mount_root",
]
