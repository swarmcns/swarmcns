"""Hyperscale top-down pruned tree walker, request memoization, and SQLite/FTS5 index.

Pure Python stdlib (``os.scandir``, ``sqlite3`` WAL + ``FTS5``) with zero mandatory
external binaries and strict ``PRIV-06`` / ``ViewerContext`` fail-closed partitioning.

Design guarantees:
- Canonical ``COMMON_SCAN_SKIP_DIRS`` pruned top-down via ``os.scandir`` (never ``Path.rglob``).
- Operational scans prune ``OPERATIONAL_PRUNE_SUBTREES`` beneath epics unless ``include_evidence=True``.
- Brownfield coexistence: epic discovery anchors strictly on directories containing
  ``_cns/EPIC.md`` or ``_eos/EPIC.md`` (never treating arbitrary host ``specs/`` trees as epics).
- Read-only callers (``read_only=True``, context-scoped readonly mode, or read-only filesystems)
  perform zero disk writes inside the target repository and fall back cleanly to in-memory caching.
- Persistent ``.cns-local/tree_index.sqlite`` (``0o600``, WAL) partitions full-text search into
  ``fts_public`` and ``fts_private`` and invalidates immediately whenever privacy/ACL/posture
  configuration changes.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
import re
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence


def _sqlite3_mod() -> Any:
    """Lazy-load stdlib ``sqlite3`` so Tier-0 imports never pay SQLite startup cost."""
    import sqlite3 as _sq

    return _sq

try:
    from _atomic import read_bytes_safe, read_text_safe
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import read_bytes_safe, read_text_safe  # type: ignore[no-redef]

COMMON_SCAN_SKIP_DIRS: frozenset[str] = frozenset({
    ".git",
    ".lake",
    "lake-packages",
    ".elan",
    "build",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "target",
    "dist",
    ".next",
    ".nuxt",
    ".turbo",
    ".cache",
    ".cns-worktrees",
    ".eos-worktrees",
})

OPERATIONAL_PRUNE_SUBTREES: frozenset[str] = frozenset({
    "evidence",
    "archive",
    "archived",
    "reports",
    "artifacts",
    "snapshots",
})

LOCAL_STATE_SKIP_DIRS: frozenset[str] = frozenset({
    ".cns-local",
    ".eos-local",
    ".cns-board",
    ".eos-board",
    ".cns-site",
    ".eos-site",
    ".cns-chat",
    ".eos-chat",
    ".private-provenance",
})

TREE_INDEX_FILENAME = "tree_index.sqlite"
TREE_INDEX_SCHEMA_VERSION = 1

_MAX_MEMORY_CACHE_ENTRIES = 16
_MAX_HEADER_BYTES = 4096
_MAX_BODY_HEAD_CHARS = 1200

_EPIC_META_DIRS: tuple[str, ...] = ("_cns", "_eos")
_STANDARD_CONTAINER_DIRS: tuple[str, ...] = (
    "specs",
    "specs/INCOMPLETE",
    "specs/INCOMPLETE/IN-PROCESS",
    "internal/specs",
    "epics",
    "streams",
)
_PRIVATE_CONTAINER_DIRS: tuple[str, ...] = (
    "private",
    "internal/private",
    ".cns-local/private",
    ".eos-local/private",
)
_PRIVACY_ACL_CANDIDATES: tuple[str, ...] = (
    "cns/cns_repo_config.yaml",
    "eos/eos_repo_config.yaml",
    "cns/privacy_policy.yaml",
    "eos/privacy_policy.yaml",
    "cns/policy.yaml",
    ".cns-local/cns_local_streams.yaml",
    ".cns-local/eos_local_streams.yaml",
    ".eos-local/cns_local_streams.yaml",
    ".eos-local/eos_local_streams.yaml",
    ".cns-local/privacy_policy.yaml",
    ".eos-local/privacy_policy.yaml",
    ".cns-local/trust_cooloff.json",
    ".cns-local/kill_switch.json",
    ".cns-local/guard_freeze.json",
    ".eos-local/trust_cooloff.json",
    ".eos-local/kill_switch.json",
    ".eos-local/guard_freeze.json",
)
_PRIVACY_ACL_LOCAL_DIRS: tuple[str, ...] = (".cns-local", ".eos-local")
_PRIVACY_POLICY_SUBDIRS: tuple[str, ...] = ("cns/policies", "eos/policies")

_SAFE_EPIC_REF_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_SCOPE_ID_TOKEN_RE = re.compile(r"^[a-z][a-z0-9_:-]{0,63}$")
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_FRONTMATTER_KV_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$")
_STREAM_PATH_LINE_RE = re.compile(r"^\s*(?:-\s*)?path\s*:\s*(.+?)\s*$")
_STREAM_PATHS_INLINE_RE = re.compile(r"^\s*paths\s*:\s*\[([^\]]*)\]\s*$")
_STREAM_PATHS_ITEM_RE = re.compile(r"^\s*-\s+(['\"]?)([^'\"#\n]+?)\1\s*$")


@dataclass(frozen=True)
class EpicEntry:
    rel_path: str
    epic_id: str
    title: str
    status: str
    scope_id: str
    is_private: bool
    meta_dir: str
    mtime_ns: int


@dataclass(frozen=True)
class ItemEntry:
    rel_path: str
    epic_id: str
    kind: str
    item_id: str
    title: str
    status: str
    lane: str
    scope_id: str
    is_private: bool
    mtime_ns: int
    body_head: str = ""


@dataclass(frozen=True)
class RepoTreeSnapshot:
    repo_root: str
    epics: tuple[EpicEntry, ...]
    items: tuple[ItemEntry, ...]
    dirs: dict[str, int]
    privacy_acl_sig: str
    include_evidence: bool
    cache_source: str
    walk_count: int
    duration_ms: float
    persisted: bool


_CACHE_LOCK = threading.Lock()
_MEMORY_CACHE: dict[tuple[str, bool], RepoTreeSnapshot] = {}
_STATS_LOCK = threading.Lock()
_SCAN_STATS: dict[str, int] = {
    "walk_count": 0,
    "dirs_visited": 0,
    "memory_hits": 0,
    "request_memo_hits": 0,
    "sqlite_warm_hits": 0,
    "sqlite_incremental_hits": 0,
    "cold_scans": 0,
    "sqlite_writes": 0,
    "in_memory_fallbacks": 0,
}

_REQUEST_MEMO_VAR: contextvars.ContextVar[dict[tuple[str, bool], RepoTreeSnapshot] | None] = (
    contextvars.ContextVar("cns_tree_index_request_memo", default=None)
)
_READ_ONLY_VAR: contextvars.ContextVar[bool] = (
    contextvars.ContextVar("cns_tree_index_read_only", default=False)
)


def reset_scan_stats() -> None:
    """Reset process-local tree scan counters (used by tests and diagnostics)."""
    with _STATS_LOCK:
        for k in _SCAN_STATS:
            _SCAN_STATS[k] = 0


def get_scan_stats() -> dict[str, int]:
    """Return a copy of process-local tree scan counters."""
    with _STATS_LOCK:
        return dict(_SCAN_STATS)


def _bump_stat(key: str, delta: int = 1) -> None:
    with _STATS_LOCK:
        _SCAN_STATS[key] = _SCAN_STATS.get(key, 0) + delta


def clear_memory_cache(repo_root: Path | str | None = None) -> None:
    """Drop in-memory cached tree snapshots for one repo or all repos."""
    with _CACHE_LOCK:
        if repo_root is None:
            _MEMORY_CACHE.clear()
            return
        target = str(Path(repo_root).expanduser().resolve())
        for key in [k for k in _MEMORY_CACHE if k[0] == target]:
            _MEMORY_CACHE.pop(key, None)


@contextlib.contextmanager
def tree_index_read_only(enabled: bool = True) -> Iterator[None]:
    """Enforce zero disk writes for tree index operations within this context."""
    tok = _READ_ONLY_VAR.set(bool(enabled) or _READ_ONLY_VAR.get())
    try:
        yield
    finally:
        _READ_ONLY_VAR.reset(tok)


@contextlib.contextmanager
def request_tree_memo(
    repo_root: Path | str | None = None,
    *,
    read_only: bool | None = None,
) -> Iterator[dict[tuple[str, bool], RepoTreeSnapshot]]:
    """Share one structural tree snapshot across callers within a single request."""
    del repo_root
    existing = _REQUEST_MEMO_VAR.get()
    ro_tok = None
    if read_only is not None:
        ro_tok = _READ_ONLY_VAR.set(bool(read_only) or _READ_ONLY_VAR.get())
    try:
        if existing is not None:
            yield existing
            return
        bucket: dict[tuple[str, bool], RepoTreeSnapshot] = {}
        tok = _REQUEST_MEMO_VAR.set(bucket)
        try:
            yield bucket
        finally:
            _REQUEST_MEMO_VAR.reset(tok)
    finally:
        if ro_tok is not None:
            _READ_ONLY_VAR.reset(ro_tok)


def is_epic_dir(path: Path) -> bool:
    """Return True strictly when ``path`` holds ``_cns/EPIC.md`` or ``_eos/EPIC.md``."""
    try:
        if path.is_symlink() or not path.is_dir():
            return False
        for meta_name in _EPIC_META_DIRS:
            meta_dir = path / meta_name
            if meta_dir.is_symlink() or not meta_dir.is_dir():
                continue
            epic_md = meta_dir / "EPIC.md"
            if not epic_md.is_symlink() and epic_md.is_file():
                return True
    except OSError:
        return False
    return False


def _detect_epic_meta_name(path: Path) -> str | None:
    try:
        if path.is_symlink() or not path.is_dir():
            return None
        for meta_name in _EPIC_META_DIRS:
            meta_dir = path / meta_name
            if meta_dir.is_symlink() or not meta_dir.is_dir():
                continue
            epic_md = meta_dir / "EPIC.md"
            if not epic_md.is_symlink() and epic_md.is_file():
                return meta_name
    except OSError:
        return None
    return None


def _is_within_root(path: Path, root_res: Path) -> bool:
    try:
        resolved = path.resolve()
        return resolved == root_res or resolved.is_relative_to(root_res)
    except OSError:
        return False


def _lstat_token(path: Path) -> str:
    try:
        st = os.lstat(str(path))
    except OSError:
        return "missing"
    if stat.S_ISLNK(st.st_mode):
        try:
            tgt = os.readlink(str(path))
        except OSError:
            tgt = "?"
        return f"L:{st.st_mtime_ns}:{st.st_size}:{st.st_ino}:{tgt}"
    return f"F:{st.st_mode}:{st.st_mtime_ns}:{st.st_size}:{st.st_ino}"


def _small_file_digest_token(path: Path, max_bytes: int = 131072) -> str:
    tok = _lstat_token(path)
    if not tok.startswith("F:"):
        return tok
    try:
        data = read_bytes_safe(path, max_bytes=max_bytes)
        digest = hashlib.sha256(data).hexdigest()[:16]
        return f"{tok}:{digest}"
    except OSError:
        return f"{tok}:unreadable"


def compute_privacy_acl_sig(repo_root: Path | str) -> str:
    """Compute a fast SHA-256 signature over privacy, posture, stream, and ACL config files."""
    root = Path(repo_root).expanduser().resolve()
    h = hashlib.sha256()
    for rel in _PRIVACY_ACL_CANDIDATES:
        h.update(f"{rel}={_small_file_digest_token(root / rel)}\n".encode("utf-8"))
    for local_rel in _PRIVACY_ACL_LOCAL_DIRS:
        ldir = root / local_rel
        if ldir.is_symlink() or not ldir.is_dir():
            continue
        try:
            with os.scandir(str(ldir)) as it:
                names = sorted(
                    e.name
                    for e in it
                    if e.name.startswith("storage_scopes_")
                    or e.name.endswith("_streams.yaml")
                    or e.name == "privacy_policy.yaml"
                )
        except OSError:
            h.update(f"dir:{local_rel}=err\n".encode("utf-8"))
            continue
        for name in names:
            h.update(f"{local_rel}/{name}={_small_file_digest_token(ldir / name)}\n".encode("utf-8"))
    for pol_rel in _PRIVACY_POLICY_SUBDIRS:
        pdir = root / pol_rel
        if pdir.is_symlink() or not pdir.is_dir():
            continue
        try:
            with os.scandir(str(pdir)) as it:
                names = sorted(e.name for e in it if e.name.endswith((".yaml", ".yml", ".json")))
        except OSError:
            continue
        for name in names:
            h.update(f"{pol_rel}/{name}={_small_file_digest_token(pdir / name)}\n".encode("utf-8"))
    return h.hexdigest()


def _extract_stream_entries_from_yaml(path: Path) -> list[tuple[str, str, bool]]:
    """Best-effort pure-stdlib extraction of ``(path, scope_id, is_private)`` stream entries from YAML."""
    out: list[tuple[str, str, bool]] = []
    if path.is_symlink() or not path.is_file():
        return out
    try:
        raw = read_text_safe(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    if "streams:" not in raw and '"streams"' not in raw and "'streams'" not in raw:
        return out
    in_streams = False
    in_paths_list = False
    streams_indent = 0
    item_indent = -1
    paths_indent = 0
    cur_paths: list[str] = []
    cur_meta: dict[str, str] = {}

    def _flush_item() -> None:
        if not cur_paths:
            return
        vis = str(cur_meta.get("visibility") or "").strip().lower()
        sc_id = str(cur_meta.get("scope_id") or "").strip().lower()
        sc_fb = str(cur_meta.get("scope") or "").strip().lower()
        sc = sc_id if sc_id else (sc_fb if sc_fb and _SCOPE_ID_TOKEN_RE.match(sc_fb) else "")
        priv = str(cur_meta.get("private") or "").strip().lower() in ("true", "1", "yes")
        local_priv = str(cur_meta.get("local_private") or "").strip().lower() in ("true", "1", "yes")
        if local_priv or vis == "local_private" or sc == "local_private":
            eff_sc, eff_priv = "local_private", True
        elif priv or vis == "private":
            eff_sc, eff_priv = "local_private", True
        elif sc and sc != "public":
            eff_sc, eff_priv = sc, True
        elif vis and vis != "public":
            eff_sc, eff_priv = vis, True
        else:
            eff_sc, eff_priv = "public", False
        for p in cur_paths:
            norm = _normalize_safe_rel_dir(p)
            if norm:
                out.append((norm, eff_sc, eff_priv))

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if stripped in ("streams:", '"streams":', "'streams':"):
            _flush_item()
            cur_paths = []
            cur_meta = {}
            in_streams = True
            in_paths_list = False
            streams_indent = indent
            item_indent = -1
            continue
        if in_streams and indent <= streams_indent and not stripped.startswith("-"):
            _flush_item()
            cur_paths = []
            cur_meta = {}
            in_streams = False
            in_paths_list = False
            item_indent = -1
            continue
        if not in_streams:
            continue
        if stripped.startswith("- ") and (item_indent == -1 or indent <= item_indent) and not in_paths_list:
            _flush_item()
            cur_paths = []
            cur_meta = {}
            item_indent = indent
            in_paths_list = False
            after_dash = stripped[2:].strip()
            m_kv = _FRONTMATTER_KV_RE.match(after_dash)
            if m_kv:
                k = m_kv.group(1).strip().lower()
                v = m_kv.group(2).strip().strip("'\"")
                if k == "path" and v:
                    cur_paths.append(v)
                elif k in ("visibility", "scope_id", "scope", "private", "local_private"):
                    cur_meta[k] = v
            continue
        if in_paths_list:
            if indent > paths_indent:
                m_item = _STREAM_PATHS_ITEM_RE.match(line)
                if m_item:
                    cur_paths.append(m_item.group(2).strip())
                continue
            in_paths_list = False
        m_inline = _STREAM_PATHS_INLINE_RE.match(line)
        if m_inline:
            for part in m_inline.group(1).split(","):
                cleaned = part.strip().strip("'\"")
                if cleaned:
                    cur_paths.append(cleaned)
            in_paths_list = False
            continue
        if stripped == "paths:":
            in_paths_list = True
            paths_indent = indent
            continue
        m_single = _STREAM_PATH_LINE_RE.match(line)
        if m_single:
            val = m_single.group(1).strip().strip("'\"")
            if val:
                cur_paths.append(val)
            continue
        m_kv = _FRONTMATTER_KV_RE.match(stripped)
        if m_kv:
            k = m_kv.group(1).strip().lower()
            v = m_kv.group(2).strip().strip("'\"")
            if k in ("visibility", "scope_id", "scope", "private", "local_private"):
                cur_meta[k] = v
    _flush_item()
    return out


def _extract_stream_paths_from_yaml(path: Path) -> list[str]:
    """Best-effort pure-stdlib extraction of stream directory paths from YAML."""
    return [p for p, _sc, _pr in _extract_stream_entries_from_yaml(path)]


def _normalize_safe_rel_dir(raw: str) -> str | None:
    s = str(raw or "").strip().replace("\\", "/")
    if not s or "\x00" in s or s.startswith("/") or Path(s).is_absolute():
        return None
    parts = [p for p in s.strip("/").split("/") if p and p != "."]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def _configured_stream_entries(root: Path) -> list[tuple[str, str, bool]]:
    """Return deduplicated ``(rel_dir, scope_id, is_private)`` entries across repo & local stream configs."""
    by_rel: dict[str, tuple[str, bool]] = {}
    cfg_files = (
        root / "cns" / "cns_repo_config.yaml",
        root / "eos" / "eos_repo_config.yaml",
        root / ".cns-local" / "cns_local_streams.yaml",
        root / ".cns-local" / "eos_local_streams.yaml",
        root / ".eos-local" / "cns_local_streams.yaml",
        root / ".eos-local" / "eos_local_streams.yaml",
    )
    for cfg in cfg_files:
        for norm, sc, is_priv in _extract_stream_entries_from_yaml(cfg):
            prev = by_rel.get(norm)
            if prev is None:
                by_rel[norm] = (sc, is_priv)
            else:
                prev_sc, prev_priv = prev
                if prev_sc == "local_private" or sc == "local_private":
                    by_rel[norm] = ("local_private", True)
                elif is_priv and not prev_priv:
                    by_rel[norm] = (sc, True)
                elif sc != "public" and prev_sc == "public":
                    by_rel[norm] = (sc, True)
    return [(p, sc, is_priv) for p, (sc, is_priv) in by_rel.items()]


def _configured_stream_rel_paths(root: Path) -> list[str]:
    return [p for p, _sc, _pr in _configured_stream_entries(root)]


def _match_stream_scope(
    rel_path: str, stream_entries: Sequence[tuple[str, str, bool]]
) -> tuple[str, bool]:
    """Return strictest matching ``(scope_id, is_private)`` for ``rel_path`` by prefix."""
    norm = rel_path.replace("\\", "/").strip("/")
    best_len = -1
    best_sc = "public"
    best_priv = False
    for s_rel, sc, is_priv in stream_entries:
        if norm == s_rel or norm.startswith(s_rel + "/"):
            if sc == "local_private":
                return "local_private", True
            if len(s_rel) > best_len or (len(s_rel) == best_len and is_priv and not best_priv):
                best_len = len(s_rel)
                best_sc = sc
                best_priv = is_priv
    return best_sc, best_priv


def _is_private_rel_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").strip("/")
    return (
        norm.startswith(".cns-local/private")
        or norm.startswith(".eos-local/private")
        or norm.startswith("private/")
        or norm == "private"
        or norm.startswith("internal/private")
    )


def _parse_frontmatter_and_head_with_raw(path: Path) -> tuple[dict[str, str], dict[str, Any], str, str]:
    """Read bounded frontmatter + YAML dict + head text without loading large markdown files."""
    try:
        st = os.lstat(str(path))
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return {}, {}, "", ""
        raw = read_bytes_safe(path, max_bytes=_MAX_HEADER_BYTES)
    except OSError:
        return {}, {}, "", ""
    text = raw.decode("utf-8", errors="replace")
    meta: dict[str, str] = {}
    meta_raw: dict[str, Any] = {}
    body = text
    fm_block = ""
    if text.startswith("---\n"):
        end_idx = text.find("\n---\n", 4)
        if end_idx != -1:
            fm_block = text[4:end_idx]
            body = text[end_idx + 5 :]
    elif text.startswith("---\r\n"):
        end_idx = text.find("\r\n---\r\n", 5)
        if end_idx != -1:
            fm_block = text[5:end_idx]
            body = text[end_idx + 7 :]
    if fm_block:
        for line in fm_block.splitlines():
            m = _FRONTMATTER_KV_RE.match(line)
            if m:
                key = m.group(1).strip().lower()
                val = m.group(2).strip().strip("'\"")
                if key and key not in meta:
                    meta[key] = val
        try:
            import cns_config as _ccfg  # noqa: PLC0415
            parsed_fm = _ccfg.yaml_safe_load(fm_block)
            if isinstance(parsed_fm, dict):
                meta_raw = dict(parsed_fm)
        except Exception:  # noqa: BLE001
            meta_raw = dict(meta)
    title = meta.get("title", "")
    if not title:
        for line in body.splitlines():
            s = line.strip()
            if s.startswith("#"):
                title = s.lstrip("#").strip()
                break
    body_head = re.sub(r"\s+", " ", body).strip()[:_MAX_BODY_HEAD_CHARS]
    return meta, meta_raw, title, body_head


def _parse_frontmatter_and_head(path: Path) -> tuple[dict[str, str], str, str]:
    """Read bounded frontmatter + head text without loading large markdown files."""
    meta, _meta_raw, title, body_head = _parse_frontmatter_and_head_with_raw(path)
    return meta, title, body_head


def _clamp_tree_scope(cur: str, nxt: str) -> str:
    """Monotonically clamp two scope IDs using ``cns_storage_git._clamp_boundary_scope``."""
    c = str(cur or "public").strip().lower() or "public"
    n = str(nxt or "public").strip().lower() or "public"
    if c == "public":
        return n
    if n == "public" or c == n:
        return c
    try:
        import cns_storage_git as _csg  # noqa: PLC0415
        return str(_csg._clamp_boundary_scope(c, n))
    except Exception:  # noqa: BLE001
        if c == "local_private" or n == "local_private":
            return "local_private"
        return "__cns_scope_conflict__"


def _tree_conflict_scope() -> str:
    try:
        import cns_storage_git as _csg  # noqa: PLC0415
        return str(_csg._SCOPE_CONFLICT)
    except Exception:  # noqa: BLE001
        return "__scope_conflict__"


def _load_repo_scope_context(root_res: Path) -> dict[str, Any]:
    """Load merged sidecar scope overrides, storage.default_scope/mounts, and privacy_policy.yaml (fail-closed)."""
    sidecar_ok = True
    sidecar_map: dict[str, str] = {}
    try:
        import cns_storage_git as _cs_git_sc  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        _cs_git_sc = None
    for dname in (".cns-local", ".eos-local"):
        ldir = root_res / dname
        try:
            if ldir.is_symlink():
                sidecar_ok = False
                break
            sp = ldir / "storage_scopes_default.json"
            if sp.is_symlink():
                sidecar_ok = False
                break
            if sp.is_file():
                raw_b = read_bytes_safe(sp, max_bytes=2 * 1024 * 1024)
                parsed = json.loads(raw_b.decode("utf-8"))
                if not isinstance(parsed, dict):
                    sidecar_ok = False
                    break
                if (
                    "scopes" in parsed
                    and isinstance(parsed.get("scopes"), dict)
                    and set(parsed.keys()) <= {"version", "scopes"}
                ):
                    raw_entries = parsed["scopes"]
                else:
                    raw_entries = parsed
                for k, v in raw_entries.items():
                    if not isinstance(k, str) or not k.strip() or "\x00" in k:
                        sidecar_ok = False
                        break
                    rk = k.strip().replace("\\", "/")
                    while rk.startswith("./"):
                        rk = rk[2:]
                    rk = rk.strip("/")
                    if not rk or any(seg in ("", ".", "..") for seg in rk.split("/")):
                        sidecar_ok = False
                        break
                    if not isinstance(v, str) or not v.strip():
                        sidecar_ok = False
                        break
                    rv = v.strip().lower()
                    if _cs_git_sc is not None and not _cs_git_sc.is_valid_scope_id(rv):
                        sidecar_ok = False
                        break
                    prev = sidecar_map.get(rk)
                    sidecar_map[rk] = _clamp_tree_scope(prev, rv) if prev else rv
                if not sidecar_ok:
                    break
        except Exception:  # noqa: BLE001
            sidecar_ok = False
            break

    mounts_ok = True
    mount_roots: list[tuple[Path, str]] = []
    try:
        import cns_config as _ccfg  # noqa: PLC0415
        import cns_storage as _cs  # noqa: PLC0415

        cfg_doc = _ccfg.load_repo_config(repo_root=root_res)
        if isinstance(cfg_doc, dict):
            storage_cfg = cfg_doc.get("storage")
            if isinstance(storage_cfg, dict):
                raw_def_sc = str(storage_cfg.get("default_scope") or "").strip()
                if raw_def_sc:
                    norm_def = _cs.validate_scope_id(raw_def_sc)
                    if norm_def != _cs.SCOPE_PUBLIC:
                        mount_roots.append((root_res, norm_def))
                if storage_cfg.get("mounts"):
                    mounts_cfg = _ccfg.load_storage_mounts_config(cfg_doc, repo_root=root_res)
                    for mspec in mounts_cfg.values():
                        if not isinstance(mspec, dict):
                            continue
                        raw_ms = str(mspec.get("default_scope") or "").strip()
                        if not raw_ms:
                            continue
                        norm_ms = _cs.validate_scope_id(raw_ms)
                        if norm_ms == _cs.SCOPE_PUBLIC:
                            continue
                        raw_p = mspec.get("path") or mspec.get("root")
                        if not isinstance(raw_p, str) or not raw_p.strip():
                            continue
                        mp = Path(raw_p.strip()).expanduser()
                        if not mp.is_absolute():
                            mp = root_res / mp
                        mount_roots.append((mp.resolve(), norm_ms))
    except Exception:  # noqa: BLE001
        mounts_ok = False
        mount_roots = []

    policy_ok = True
    priv_policy: dict[str, Any] = {}
    try:
        import cns_privacy as _cpriv  # noqa: PLC0415
        priv_policy = _cpriv.load_privacy_policy(root_res)
    except Exception:  # noqa: BLE001
        policy_ok = False
        priv_policy = {}

    return {
        "sidecar_ok": sidecar_ok,
        "sidecar_map": sidecar_map,
        "mounts_ok": mounts_ok,
        "mount_roots": mount_roots,
        "policy_ok": policy_ok,
        "privacy_policy": priv_policy,
    }


def _sidecar_lookup_rel(sidecar_map: Mapping[str, str], rel_path: str) -> str:
    norm = str(rel_path or "").strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.strip("/")
    if not norm or not sidecar_map:
        return ""
    eff = ""
    parts = norm.split("/")
    for i in range(1, len(parts) + 1):
        cand = "/".join(parts[:i])
        alts = [cand]
        if "/_cns/" in cand:
            alts.append(cand.replace("/_cns/", "/_eos/", 1))
        elif "/_eos/" in cand:
            alts.append(cand.replace("/_eos/", "/_cns/", 1))
        elif cand.endswith("/_cns"):
            alts.append(cand[:-5] + "/_eos")
        elif cand.endswith("/_eos"):
            alts.append(cand[:-5] + "/_cns")
        for key in alts:
            val = sidecar_map.get(key)
            if val:
                eff = _clamp_tree_scope(eff, val) if eff else val
    return eff


def _apply_scope_context(
    base_scope: str,
    base_priv: bool,
    rel_path: str,
    target_path: Path,
    *,
    meta_raw: Mapping[str, Any],
    epic_root: Path,
    root_res: Path,
    scope_ctx: Mapping[str, Any] | None,
) -> tuple[str, bool]:
    if scope_ctx is None:
        return base_scope, base_priv
    if not (scope_ctx.get("sidecar_ok") and scope_ctx.get("mounts_ok") and scope_ctx.get("policy_ok")):
        return _tree_conflict_scope(), True

    eff = base_scope or "public"
    sc_ov = _sidecar_lookup_rel(scope_ctx.get("sidecar_map") or {}, rel_path)
    if sc_ov:
        eff = _clamp_tree_scope(eff, sc_ov)

    mount_roots = scope_ctx.get("mount_roots") or []
    if mount_roots:
        try:
            import cns_storage_git as _csg  # noqa: PLC0415
            t_res = target_path.resolve()
            for mr, m_sc in mount_roots:
                if t_res != mr and not t_res.is_relative_to(mr):
                    continue
                if mr == root_res and t_res.is_relative_to(root_res):
                    if _csg._is_local_private_rel(t_res.relative_to(root_res).as_posix()):
                        continue
                eff = _clamp_tree_scope(eff, m_sc)
        except Exception:  # noqa: BLE001
            return _tree_conflict_scope(), True

    if meta_raw:
        try:
            import cns_privacy as _cpriv  # noqa: PLC0415
            priv_pol = scope_ctx.get("privacy_policy") or {}
            if _cpriv.card_has_local_private_policy(
                meta_raw,
                root_res,
                epic_root=epic_root,
                policy=priv_pol,
            ):
                eff = _clamp_tree_scope(eff, "local_private")
            elif _cpriv.card_matches_private_policy(
                card_meta=dict(meta_raw),
                policy=priv_pol,
                repo_root=root_res,
            ):
                raw_vis = str(meta_raw.get("visibility") or "").strip().lower()
                raw_sc = str(meta_raw.get("scope_id") or "").strip().lower()
                if raw_vis == "repo_private" or raw_sc == "repo_private":
                    eff = _clamp_tree_scope(eff, "repo_private")
                else:
                    eff = _clamp_tree_scope(eff, "local_private")
        except Exception:  # noqa: BLE001
            return _tree_conflict_scope(), True

    return eff, (eff != "public")


def _infer_scope_and_privacy(
    meta: Mapping[str, str],
    rel_path: str,
    *,
    parent_private: bool = False,
    parent_scope: str = "public",
) -> tuple[str, bool]:
    vis = str(meta.get("visibility") or "").strip().lower()
    scope_id_raw = str(meta.get("scope_id") or "").strip().lower()
    scope_fb_raw = str(meta.get("scope") or "").strip().lower()
    scope_raw = scope_id_raw if scope_id_raw else (scope_fb_raw if scope_fb_raw and _SCOPE_ID_TOKEN_RE.match(scope_fb_raw) else "")
    priv_flag = str(meta.get("private") or "").strip().lower() in ("true", "1", "yes")
    local_priv_flag = str(meta.get("local_private") or "").strip().lower() in ("true", "1", "yes")
    eff = parent_scope or "public"
    if parent_private and eff in ("", "public"):
        eff = "local_private"
    if _is_private_rel_path(rel_path):
        eff = _clamp_tree_scope(eff, "local_private")
    if local_priv_flag or vis == "local_private" or scope_raw == "local_private" or priv_flag or vis == "private":
        eff = _clamp_tree_scope(eff, "local_private")
    if scope_raw and scope_raw not in ("public", "local_private"):
        eff = _clamp_tree_scope(eff, scope_raw)
    if vis and vis not in ("public", "local_private", "private"):
        eff = _clamp_tree_scope(eff, vis)
    return eff, (eff != "public")


def walk_pruned_dirs(
    base_dir: Path,
    *,
    repo_root: Path | None = None,
    extra_skip_dirs: frozenset[str] = frozenset(),
    include_evidence: bool = False,
    max_depth: int | None = None,
    stop_at_git_subrepo: bool = True,
    stop_inside_epic_meta: bool = True,
) -> Iterator[tuple[Path, list[os.DirEntry[str]], list[os.DirEntry[str]], bool]]:
    """Top-down iterative ``os.scandir`` walker pruning ``COMMON_SCAN_SKIP_DIRS`` and operational subtrees.

    Yields ``(dir_path, kept_subdir_entries, file_entries, is_epic)``.
    Never follows symlinks and never uses ``Path.rglob``.
    """
    base_res = base_dir.resolve()
    root_res = repo_root.resolve() if repo_root is not None else base_res
    skip = COMMON_SCAN_SKIP_DIRS | extra_skip_dirs
    seen_inodes: set[tuple[int, int]] = set()
    stack: list[tuple[Path, int, bool]] = [(base_res, 0, False)]
    _bump_stat("walk_count", 1)

    while stack:
        cur, depth, inside_epic = stack.pop()
        if max_depth is not None and depth > max_depth:
            continue
        try:
            st_cur = os.lstat(str(cur))
        except OSError:
            continue
        if stat.S_ISLNK(st_cur.st_mode) or not stat.S_ISDIR(st_cur.st_mode):
            continue
        inode_key = (int(st_cur.st_dev), int(st_cur.st_ino))
        if inode_key in seen_inodes:
            continue
        seen_inodes.add(inode_key)
        if stop_at_git_subrepo and cur != root_res and cur != base_res:
            try:
                if os.path.lexists(str(cur / ".git")):
                    continue
            except OSError:
                continue

        _bump_stat("dirs_visited", 1)
        try:
            with os.scandir(str(cur)) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue

        file_entries: list[os.DirEntry[str]] = []
        raw_subdirs: list[os.DirEntry[str]] = []
        has_epic_md = False
        for ent in entries:
            name = ent.name
            try:
                est = ent.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(est.st_mode):
                continue
            if stat.S_ISDIR(est.st_mode):
                if name in _EPIC_META_DIRS:
                    epic_md = Path(ent.path) / "EPIC.md"
                    try:
                        if not epic_md.is_symlink() and epic_md.is_file():
                            has_epic_md = True
                    except OSError:
                        pass
                raw_subdirs.append(ent)
            elif stat.S_ISREG(est.st_mode):
                file_entries.append(ent)

        epic_here = has_epic_md
        eff_inside_epic = inside_epic or epic_here
        kept_subdirs: list[os.DirEntry[str]] = []
        for ent in raw_subdirs:
            name = ent.name
            if name in skip:
                continue
            if stop_inside_epic_meta and epic_here and name in _EPIC_META_DIRS:
                continue
            if eff_inside_epic and not include_evidence and name in OPERATIONAL_PRUNE_SUBTREES:
                continue
            kept_subdirs.append(ent)

        yield cur, kept_subdirs, file_entries, epic_here

        if max_depth is None or depth < max_depth:
            for ent in reversed(kept_subdirs):
                stack.append((Path(ent.path), depth + 1, eff_inside_epic))


def resolve_epic_dir_o1(
    repo_root: Path | str,
    epic_ref: str,
) -> Path | None:
    """Resolve an epic directory in O(1) without scanning sibling epics.

    Returns the resolved ``Path`` if and only if ``epic_ref`` points directly to a
    directory containing ``_cns/EPIC.md`` or ``_eos/EPIC.md`` inside ``repo_root``.
    """
    raw = str(epic_ref or "").strip().replace("\\", "/").strip("/")
    if not raw or "\x00" in raw or not _SAFE_EPIC_REF_RE.match(raw):
        return None
    parts = [p for p in raw.split("/") if p and p != "."]
    if not parts or ".." in parts:
        return None
    root_res = Path(repo_root).expanduser().resolve()

    candidates: list[Path] = []
    seen_cands: set[str] = set()

    def _add_cand(p: Path) -> None:
        key = str(p)
        if key not in seen_cands:
            seen_cands.add(key)
            candidates.append(p)

    # 1. Exact relative path (e.g. specs/EPIC_001_FOO or .cns-local/private/EPIC_999)
    _add_cand(root_res.joinpath(*parts))

    leaf = parts[-1]
    if len(parts) == 1:
        # 2. Standard and private containers (single stat each, zero directory scans)
        for container in (*_STANDARD_CONTAINER_DIRS, *_PRIVATE_CONTAINER_DIRS):
            _add_cand(root_res / container / leaf)
        # 3. Configured stream paths
        for s_rel in _configured_stream_rel_paths(root_res):
            _add_cand(root_res / s_rel / leaf)

    for cand in candidates:
        try:
            if cand.is_symlink() or not cand.is_dir():
                continue
            cand_res = cand.resolve()
            if not (cand_res == root_res or cand_res.is_relative_to(root_res)):
                continue
        except OSError:
            continue
        if is_epic_dir(cand_res):
            return cand_res

    # 3.5 Shallow 1-level prefix match (e.g. EPIC_002_XYZ -> specs/INCOMPLETE/EPIC_002_XYZ_FULL_TITLE)
    if len(parts) == 1:
        prefix_under = leaf + "_"
        containers = (
            *_STANDARD_CONTAINER_DIRS,
            "specs/INCOMPLETE",
            "specs/INCOMPLETE/IN-PROCESS",
            "specs/COMPLETE",
            "specs/DEFERRED",
            *_PRIVATE_CONTAINER_DIRS,
            *_configured_stream_rel_paths(root_res),
        )
        seen_cont: set[str] = set()
        for rel_c in containers:
            if rel_c in seen_cont:
                continue
            seen_cont.add(rel_c)
            cdir = root_res / rel_c
            if not cdir.is_dir() or cdir.is_symlink():
                continue
            try:
                with os.scandir(str(cdir)) as it:
                    for ent in sorted(it, key=lambda e: e.name):
                        if ent.name != leaf and not ent.name.startswith(prefix_under):
                            continue
                        try:
                            if ent.is_symlink() or not ent.is_dir(follow_symlinks=False):
                                continue
                            cand_res = Path(ent.path).resolve()
                            if not (cand_res == root_res or cand_res.is_relative_to(root_res)):
                                continue
                        except OSError:
                            continue
                        if is_epic_dir(cand_res):
                            return cand_res
            except OSError:
                continue

    # 4. Persistent SQLite index lookup (if already built, read-only open)
    db_path = _tree_index_db_path(root_res)
    if db_path.is_file() and not db_path.is_symlink():
        try:
            conn = _open_sqlite_ro(db_path)
            try:
                row = conn.execute(
                    "SELECT rel_path FROM epics WHERE epic_id = ? OR rel_path = ? LIMIT 1",
                    (leaf, "/".join(parts)),
                ).fetchone()
                if row is not None:
                    cand = root_res / str(row[0])
                    if not cand.is_symlink() and cand.is_dir() and _is_within_root(cand, root_res):
                        cand_res = cand.resolve()
                        if is_epic_dir(cand_res):
                            return cand_res
            finally:
                conn.close()
        except (_sqlite3_mod().Error, OSError):
            pass
    return None


def _tree_index_db_path(root_res: Path) -> Path:
    cns_local = root_res / ".cns-local"
    return cns_local / TREE_INDEX_FILENAME


@contextlib.contextmanager
def _privacy_scan_scope() -> Iterator[None]:
    """Enter ``cns_privacy.repo_scan_scope()`` when available so cold scans reuse policy/stream lookups."""
    try:
        import cns_privacy as _cpriv  # noqa: PLC0415
        cm = _cpriv.repo_scan_scope()
    except Exception:  # noqa: BLE001
        cm = contextlib.nullcontext()
    with cm:
        yield


def _open_sqlite_ro(db_path: Path) -> Any:
    import urllib.parse  # noqa: PLC0415

    sq = _sqlite3_mod()
    wal_path = db_path.parent / f"{db_path.name}-wal"
    shm_path = db_path.parent / f"{db_path.name}-shm"
    journal_path = db_path.parent / f"{db_path.name}-journal"
    encoded = urllib.parse.quote(str(db_path))
    has_active_wal = wal_path.exists() and wal_path.stat().st_size > 0
    if has_active_wal:
        if not shm_path.exists():
            # Opening a WAL-mode DB with ?mode=ro creates a -shm file on disk;
            # fail closed to in-memory scan so read-only callers perform zero writes.
            raise OSError(f"Active WAL without SHM at {db_path}")
        uri = f"file:{encoded}?mode=ro"
    elif journal_path.exists():
        uri = f"file:{encoded}?mode=ro"
    else:
        uri = f"file:{encoded}?mode=ro&immutable=1"
    conn = sq.connect(uri, uri=True, timeout=2.0)
    conn.row_factory = sq.Row
    return conn


def _open_sqlite_rw(root_res: Path) -> tuple[Any | None, Path | None]:
    """Open ``.cns-local/tree_index.sqlite`` (0o600, WAL) safely, or return ``(None, None)``."""
    local_dir = root_res / ".cns-local"
    if local_dir.is_symlink():
        return None, None
    try:
        local_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None, None
    db_path = local_dir / TREE_INDEX_FILENAME
    if db_path.is_symlink():
        return None, None
    sq = _sqlite3_mod()
    try:
        conn = sq.connect(str(db_path), timeout=5.0)
        conn.row_factory = sq.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        try:
            os.chmod(str(db_path), 0o600)
        except OSError:
            pass
        _ensure_schema(conn)
        return conn, db_path
    except (sq.Error, OSError):
        return None, None


def _fts5_supported(conn: Any) -> bool:
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _fts5_probe USING fts5(x)")
        conn.execute("DROP TABLE IF EXISTS _fts5_probe")
        return True
    except _sqlite3_mod().Error:
        return False


def _ensure_schema(conn: Any) -> bool:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dirs (
            rel_path TEXT PRIMARY KEY,
            mtime_ns INTEGER NOT NULL,
            is_epic INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS epics (
            rel_path TEXT PRIMARY KEY,
            epic_id TEXT NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            scope_id TEXT NOT NULL,
            is_private INTEGER NOT NULL,
            meta_dir TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS items (
            rel_path TEXT PRIMARY KEY,
            epic_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            item_id TEXT NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            lane TEXT NOT NULL,
            scope_id TEXT NOT NULL,
            is_private INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            body_head TEXT NOT NULL
        )
        """
    )
    has_fts = _fts5_supported(conn)
    if has_fts:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS fts_public USING fts5(
                rel_path UNINDEXED,
                epic_id,
                kind UNINDEXED,
                item_id,
                title,
                body_head
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS fts_private USING fts5(
                rel_path UNINDEXED,
                epic_id,
                kind UNINDEXED,
                item_id,
                title,
                body_head,
                scope_id UNINDEXED
            )
            """
        )
    conn.commit()
    return has_fts


def _parse_single_epic(
    root_res: Path,
    epic_dir: Path,
    meta_name: str,
    *,
    include_evidence: bool,
    stream_scope: str = "public",
    stream_private: bool = False,
    scope_ctx: Mapping[str, Any] | None = None,
) -> tuple[EpicEntry, list[ItemEntry]]:
    rel_epic = epic_dir.relative_to(root_res).as_posix()
    meta_dir = epic_dir / meta_name
    epic_md = meta_dir / "EPIC.md"
    try:
        ep_st = os.lstat(str(epic_md))
        ep_mtime = int(ep_st.st_mtime_ns)
    except OSError:
        ep_mtime = 0
    fm, fm_raw, ep_title, ep_body = _parse_frontmatter_and_head_with_raw(epic_md)
    epic_id = fm.get("id") or fm.get("epic_id") or epic_dir.name
    ep_status = fm.get("status") or "active"
    ep_scope, ep_priv = _infer_scope_and_privacy(
        fm, rel_epic, parent_private=stream_private, parent_scope=stream_scope
    )
    ep_scope, ep_priv = _apply_scope_context(
        ep_scope,
        ep_priv,
        rel_epic,
        epic_dir,
        meta_raw=fm_raw,
        epic_root=epic_dir,
        root_res=root_res,
        scope_ctx=scope_ctx,
    )
    ep_md_rel = f"{rel_epic}/{meta_name}/EPIC.md"
    ep_md_scope, ep_md_priv = _apply_scope_context(
        ep_scope,
        ep_priv,
        ep_md_rel,
        epic_md,
        meta_raw=fm_raw,
        epic_root=epic_dir,
        root_res=root_res,
        scope_ctx=scope_ctx,
    )
    epic_entry = EpicEntry(
        rel_path=rel_epic,
        epic_id=epic_id,
        title=ep_title or epic_id,
        status=ep_status,
        scope_id=ep_md_scope,
        is_private=ep_md_priv,
        meta_dir=meta_name,
        mtime_ns=ep_mtime,
    )
    items: list[ItemEntry] = [
        ItemEntry(
            rel_path=ep_md_rel,
            epic_id=epic_id,
            kind="epic",
            item_id=epic_id,
            title=ep_title or epic_id,
            status=ep_status,
            lane="",
            scope_id=ep_md_scope,
            is_private=ep_md_priv,
            mtime_ns=ep_mtime,
            body_head=ep_body,
        )
    ]

    # Parse active work cards
    work_dir = meta_dir / "work"
    if work_dir.is_dir() and not work_dir.is_symlink():
        try:
            with os.scandir(str(work_dir)) as it:
                card_entries = sorted(
                    (e for e in it if e.name.endswith(".md")),
                    key=lambda e: e.name,
                )
        except OSError:
            card_entries = []
        for ce in card_entries:
            try:
                cst = ce.stat(follow_symlinks=False)
                if not stat.S_ISREG(cst.st_mode):
                    continue
                c_mtime = int(cst.st_mtime_ns)
            except OSError:
                continue
            cp = Path(ce.path)
            cfm, cfm_raw, ctitle, cbody = _parse_frontmatter_and_head_with_raw(cp)
            c_rel = cp.relative_to(root_res).as_posix()
            c_id = cfm.get("id") or cp.stem
            c_scope, c_priv = _infer_scope_and_privacy(
                cfm, c_rel, parent_private=ep_md_priv, parent_scope=ep_md_scope
            )
            c_scope, c_priv = _apply_scope_context(
                c_scope,
                c_priv,
                c_rel,
                cp,
                meta_raw=cfm_raw,
                epic_root=epic_dir,
                root_res=root_res,
                scope_ctx=scope_ctx,
            )
            items.append(
                ItemEntry(
                    rel_path=c_rel,
                    epic_id=epic_id,
                    kind="card",
                    item_id=c_id,
                    title=ctitle or c_id,
                    status=cfm.get("status") or "",
                    lane=cfm.get("lane") or cfm.get("stage") or "",
                    scope_id=c_scope,
                    is_private=c_priv,
                    mtime_ns=c_mtime,
                    body_head=cbody,
                )
            )

    # Parse DECISIONS.md header
    dec_md = meta_dir / "DECISIONS.md"
    if dec_md.is_file() and not dec_md.is_symlink():
        try:
            dst = os.lstat(str(dec_md))
            d_mtime = int(dst.st_mtime_ns)
        except OSError:
            d_mtime = 0
        dfm, dfm_raw, dtitle, dbody = _parse_frontmatter_and_head_with_raw(dec_md)
        d_rel = dec_md.relative_to(root_res).as_posix()
        d_scope, d_priv = _infer_scope_and_privacy(
            dfm, d_rel, parent_private=ep_md_priv, parent_scope=ep_md_scope
        )
        d_scope, d_priv = _apply_scope_context(
            d_scope,
            d_priv,
            d_rel,
            dec_md,
            meta_raw=dfm_raw,
            epic_root=epic_dir,
            root_res=root_res,
            scope_ctx=scope_ctx,
        )
        items.append(
            ItemEntry(
                rel_path=d_rel,
                epic_id=epic_id,
                kind="decision",
                item_id=f"{epic_id}:DECISIONS",
                title=dtitle or f"{epic_id} Decisions",
                status="",
                lane="",
                scope_id=d_scope,
                is_private=d_priv,
                mtime_ns=d_mtime,
                body_head=dbody,
            )
        )

    # Parse top-level spec markdown files in the epic root (pruning evidence/archive unless requested)
    try:
        with os.scandir(str(epic_dir)) as it:
            top_entries = sorted(it, key=lambda e: e.name)
    except OSError:
        top_entries = []
    for te in top_entries:
        if not te.name.endswith(".md"):
            continue
        try:
            tst = te.stat(follow_symlinks=False)
            if not stat.S_ISREG(tst.st_mode):
                continue
            t_mtime = int(tst.st_mtime_ns)
        except OSError:
            continue
        tp = Path(te.path)
        tfm, tfm_raw, ttitle, tbody = _parse_frontmatter_and_head_with_raw(tp)
        t_rel = tp.relative_to(root_res).as_posix()
        t_scope, t_priv = _infer_scope_and_privacy(
            tfm, t_rel, parent_private=ep_md_priv, parent_scope=ep_md_scope
        )
        t_scope, t_priv = _apply_scope_context(
            t_scope,
            t_priv,
            t_rel,
            tp,
            meta_raw=tfm_raw,
            epic_root=epic_dir,
            root_res=root_res,
            scope_ctx=scope_ctx,
        )
        items.append(
            ItemEntry(
                rel_path=t_rel,
                epic_id=epic_id,
                kind="spec",
                item_id=tp.stem,
                title=ttitle or tp.stem,
                status=tfm.get("status") or "",
                lane="",
                scope_id=t_scope,
                is_private=t_priv,
                mtime_ns=t_mtime,
                body_head=tbody,
            )
        )

    if include_evidence:
        for ev_name in ("evidence", "specs"):
            ev_dir = epic_dir / ev_name
            if not ev_dir.is_dir() or ev_dir.is_symlink():
                continue
            for _d, _subdirs, files, _ep in walk_pruned_dirs(
                ev_dir,
                repo_root=root_res,
                include_evidence=True,
                max_depth=3,
            ):
                for fe in files:
                    if not fe.name.endswith(".md"):
                        continue
                    try:
                        fst = fe.stat(follow_symlinks=False)
                        f_mtime = int(fst.st_mtime_ns)
                    except OSError:
                        continue
                    fp = Path(fe.path)
                    ffm, ffm_raw, ftitle, fbody = _parse_frontmatter_and_head_with_raw(fp)
                    f_rel = fp.relative_to(root_res).as_posix()
                    f_scope, f_priv = _infer_scope_and_privacy(
                        ffm, f_rel, parent_private=ep_md_priv, parent_scope=ep_md_scope
                    )
                    f_scope, f_priv = _apply_scope_context(
                        f_scope,
                        f_priv,
                        f_rel,
                        fp,
                        meta_raw=ffm_raw,
                        epic_root=epic_dir,
                        root_res=root_res,
                        scope_ctx=scope_ctx,
                    )
                    items.append(
                        ItemEntry(
                            rel_path=f_rel,
                            epic_id=epic_id,
                            kind=ev_name,
                            item_id=fp.stem,
                            title=ftitle or fp.stem,
                            status=ffm.get("status") or "",
                            lane="",
                            scope_id=f_scope,
                            is_private=f_priv,
                            mtime_ns=f_mtime,
                            body_head=fbody,
                        )
                    )

    return epic_entry, items


def _stat_dir_mtime(path: Path) -> int | None:
    try:
        st = os.lstat(str(path))
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            return int(st.st_mtime_ns)
    except OSError:
        return None
    return None


def _stat_file_watch_token(path: Path) -> int | None:
    try:
        st = os.lstat(str(path))
        if stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            digest = hashlib.sha256(f"{int(st.st_mtime_ns)}:{int(st.st_size)}".encode("ascii")).hexdigest()
            return int(digest[:15], 16)
    except OSError:
        return None
    return None


_WATCHED_EPIC_META_FILENAMES: frozenset[str] = frozenset({"EPIC.md", "DECISIONS.md", "STATE.md"})


def _record_epic_meta_file_tokens(
    dirs_map: dict[str, int],
    rel_cur: str,
    epic_dir: Path,
    meta_name: str,
) -> None:
    meta_dir = epic_dir / meta_name
    for fn in _WATCHED_EPIC_META_FILENAMES:
        rel_f = f"{rel_cur}/{meta_name}/{fn}" if rel_cur else f"{meta_name}/{fn}"
        tok = _stat_file_watch_token(meta_dir / fn)
        if tok is not None:
            dirs_map[rel_f] = tok
        else:
            dirs_map.pop(rel_f, None)


def _scan_full_repo_tree(
    root_res: Path,
    *,
    include_evidence: bool,
    privacy_acl_sig: str,
) -> tuple[list[EpicEntry], list[ItemEntry], dict[str, int]]:
    """Perform a single top-down pruned scan anchored strictly on ``_cns/EPIC.md`` / ``_eos/EPIC.md``."""
    with _privacy_scan_scope():
        return _scan_full_repo_tree_inner(
            root_res,
            include_evidence=include_evidence,
            privacy_acl_sig=privacy_acl_sig,
        )


def _scan_full_repo_tree_inner(
    root_res: Path,
    *,
    include_evidence: bool,
    privacy_acl_sig: str,
) -> tuple[list[EpicEntry], list[ItemEntry], dict[str, int]]:
    epics_by_rel: dict[str, EpicEntry] = {}
    items_by_rel: dict[str, ItemEntry] = {}
    dirs_map: dict[str, int] = {}
    seen_epics: set[str] = set()
    stream_entries = _configured_stream_entries(root_res)
    scope_ctx = _load_repo_scope_context(root_res)

    def _record_dir_chain(target_dir: Path) -> None:
        cur = target_dir
        while True:
            try:
                rel = "" if cur == root_res else cur.relative_to(root_res).as_posix()
            except ValueError:
                break
            mt = _stat_dir_mtime(cur)
            if mt is not None:
                dirs_map[rel] = mt
            if cur == root_res:
                break
            cur = cur.parent

    # Always watch root + top-level standard/private container dirs if present
    _record_dir_chain(root_res)
    for rel_c in (*_STANDARD_CONTAINER_DIRS, *_PRIVATE_CONTAINER_DIRS):
        cdir = root_res / rel_c
        if cdir.is_dir() and not cdir.is_symlink():
            _record_dir_chain(cdir)

    scan_roots: list[tuple[Path, frozenset[str]]] = [
        (root_res, LOCAL_STATE_SKIP_DIRS),
    ]
    for priv_rel in (".cns-local/private", ".eos-local/private", "private", "internal/private"):
        pdir = root_res / priv_rel
        if pdir.is_dir() and not pdir.is_symlink() and _is_within_root(pdir, root_res):
            scan_roots.append((pdir, frozenset()))
    for s_rel, _s_sc, _s_priv in stream_entries:
        sdir = root_res / s_rel
        if sdir.is_dir() and not sdir.is_symlink() and _is_within_root(sdir, root_res):
            scan_roots.append((sdir, frozenset()))

    # Walk root + private/stream roots with a single logical structural walk count
    # and shared seen_inodes so nested private/stream directories are never walked twice.
    walk_dirs_visited = 0
    seen_inodes: set[tuple[int, int]] = set()
    _bump_stat("walk_count", 1)
    for base_dir, extra_skip in scan_roots:
        skip = COMMON_SCAN_SKIP_DIRS | extra_skip
        stack: list[tuple[Path, bool]] = [(base_dir.resolve(), False)]
        while stack:
            cur, inside_epic = stack.pop()
            try:
                st_cur = os.lstat(str(cur))
            except OSError:
                continue
            if stat.S_ISLNK(st_cur.st_mode) or not stat.S_ISDIR(st_cur.st_mode):
                continue
            ikey = (int(st_cur.st_dev), int(st_cur.st_ino))
            if ikey in seen_inodes:
                continue
            seen_inodes.add(ikey)
            if cur != root_res and cur != base_dir.resolve():
                if os.path.lexists(str(cur / ".git")):
                    continue
            walk_dirs_visited += 1
            try:
                rel_cur = "" if cur == root_res else cur.relative_to(root_res).as_posix()
            except ValueError:
                continue
            # Track directory mtime only for root, configured containers, and epic trees
            # so a 20,000-dir brownfield repo stays O(epics + containers) on warm stat checks.
            if cur == root_res or cur == base_dir.resolve() or (inside_epic and include_evidence):
                dirs_map[rel_cur] = int(st_cur.st_mtime_ns)
            raw_subdirs: list[os.DirEntry[str]] = []
            try:
                with os.scandir(str(cur)) as it:
                    for ent in it:
                        name = ent.name
                        if name in skip and name not in _EPIC_META_DIRS:
                            continue
                        try:
                            if not ent.is_dir(follow_symlinks=False):
                                continue
                        except OSError:
                            continue
                        raw_subdirs.append(ent)
            except OSError:
                continue
            subdirs = sorted(raw_subdirs, key=lambda e: e.name)
            meta_name: str | None = None
            for ent in subdirs:
                if ent.name in _EPIC_META_DIRS:
                    epic_md = Path(ent.path) / "EPIC.md"
                    try:
                        if not epic_md.is_symlink() and epic_md.is_file():
                            meta_name = ent.name
                    except OSError:
                        pass

            if meta_name is not None and rel_cur not in seen_epics:
                seen_epics.add(rel_cur)
                st_scope, st_priv = _match_stream_scope(rel_cur, stream_entries)
                ep_entry, ep_items = _parse_single_epic(
                    root_res,
                    cur,
                    meta_name,
                    include_evidence=include_evidence,
                    stream_scope=st_scope,
                    stream_private=st_priv,
                    scope_ctx=scope_ctx,
                )
                epics_by_rel[ep_entry.rel_path] = ep_entry
                for it_entry in ep_items:
                    items_by_rel[it_entry.rel_path] = it_entry
                _record_dir_chain(cur)
                work_dir = cur / meta_name / "work"
                w_mt = _stat_dir_mtime(work_dir)
                if w_mt is not None:
                    dirs_map[f"{rel_cur}/{meta_name}/work" if rel_cur else f"{meta_name}/work"] = w_mt
                m_mt = _stat_dir_mtime(cur / meta_name)
                if m_mt is not None:
                    dirs_map[f"{rel_cur}/{meta_name}" if rel_cur else meta_name] = m_mt
                _record_epic_meta_file_tokens(dirs_map, rel_cur, cur, meta_name)

            eff_inside = inside_epic or (meta_name is not None)
            for ent in reversed(subdirs):
                name = ent.name
                if name in skip:
                    continue
                if meta_name is not None and name in _EPIC_META_DIRS:
                    continue
                if eff_inside and not include_evidence and name in OPERATIONAL_PRUNE_SUBTREES:
                    continue
                stack.append((Path(ent.path), eff_inside))

    _bump_stat("dirs_visited", walk_dirs_visited)
    epics_list = sorted(epics_by_rel.values(), key=lambda e: e.rel_path)
    items_list = sorted(items_by_rel.values(), key=lambda i: i.rel_path)
    return epics_list, items_list, dirs_map


def _dirs_unchanged(root_res: Path, dirs_map: Mapping[str, int]) -> list[str]:
    """Return list of relative directory or watched-meta-file paths whose token changed or disappeared."""
    changed: list[str] = []
    for rel, old_token in dirs_map.items():
        dpath = root_res if rel == "" else root_res / rel
        if rel and Path(rel).name in _WATCHED_EPIC_META_FILENAMES:
            cur_token = _stat_file_watch_token(dpath)
        else:
            cur_token = _stat_dir_mtime(dpath)
        if cur_token != old_token:
            changed.append(rel)
    return changed


def _persist_snapshot_sqlite(
    root_res: Path,
    *,
    epics: Sequence[EpicEntry],
    items: Sequence[ItemEntry],
    dirs_map: Mapping[str, int],
    privacy_acl_sig: str,
    include_evidence: bool,
) -> bool:
    conn, db_path = _open_sqlite_rw(root_res)
    if conn is None or db_path is None:
        _bump_stat("in_memory_fallbacks", 1)
        return False
    # If creating .cns-local/ changed repo_root's mtime_ns, refresh "" so warm checks hit immediately.
    eff_dirs = dict(dirs_map)
    if "" in eff_dirs:
        cur_root_mt = _stat_dir_mtime(root_res)
        if cur_root_mt is not None:
            eff_dirs[""] = cur_root_mt
    try:
        has_fts = _fts5_supported(conn)
        conn.execute("BEGIN")
        conn.execute("DELETE FROM meta")
        conn.execute("DELETE FROM dirs")
        conn.execute("DELETE FROM epics")
        conn.execute("DELETE FROM items")
        if has_fts:
            conn.execute("DELETE FROM fts_public")
            conn.execute("DELETE FROM fts_private")

        conn.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            [
                ("schema_version", str(TREE_INDEX_SCHEMA_VERSION)),
                ("privacy_acl_sig", privacy_acl_sig),
                ("include_evidence", "1" if include_evidence else "0"),
                ("last_scan_epoch", str(time.time())),
                ("has_fts5", "1" if has_fts else "0"),
            ],
        )
        conn.executemany(
            "INSERT INTO dirs(rel_path, mtime_ns, is_epic) VALUES (?, ?, ?)",
            [(rel, int(mt), 0) for rel, mt in eff_dirs.items()],
        )
        epic_rels = {e.rel_path for e in epics}
        if epic_rels:
            conn.executemany(
                "UPDATE dirs SET is_epic = 1 WHERE rel_path = ?",
                [(r,) for r in epic_rels],
            )
        conn.executemany(
            """
            INSERT INTO epics(rel_path, epic_id, title, status, scope_id, is_private, meta_dir, mtime_ns)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    e.rel_path,
                    e.epic_id,
                    e.title,
                    e.status,
                    e.scope_id,
                    1 if e.is_private else 0,
                    e.meta_dir,
                    int(e.mtime_ns),
                )
                for e in epics
            ],
        )
        conn.executemany(
            """
            INSERT INTO items(rel_path, epic_id, kind, item_id, title, status, lane, scope_id, is_private, mtime_ns, body_head)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    it.rel_path,
                    it.epic_id,
                    it.kind,
                    it.item_id,
                    it.title,
                    it.status,
                    it.lane,
                    it.scope_id,
                    1 if it.is_private else 0,
                    int(it.mtime_ns),
                    it.body_head,
                )
                for it in items
            ],
        )
        if has_fts:
            pub_rows = [
                (it.rel_path, it.epic_id, it.kind, it.item_id, it.title, it.body_head)
                for it in items
                if not it.is_private and it.scope_id == "public"
            ]
            priv_rows = [
                (it.rel_path, it.epic_id, it.kind, it.item_id, it.title, it.body_head, it.scope_id)
                for it in items
                if it.is_private or it.scope_id != "public"
            ]
            if pub_rows:
                conn.executemany(
                    "INSERT INTO fts_public(rel_path, epic_id, kind, item_id, title, body_head) VALUES (?, ?, ?, ?, ?, ?)",
                    pub_rows,
                )
            if priv_rows:
                conn.executemany(
                    "INSERT INTO fts_private(rel_path, epic_id, kind, item_id, title, body_head, scope_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    priv_rows,
                )
        conn.commit()
        try:
            os.chmod(str(db_path), 0o600)
        except OSError:
            pass
        _bump_stat("sqlite_writes", 1)
        return True
    except (_sqlite3_mod().Error, OSError):
        try:
            conn.rollback()
        except _sqlite3_mod().Error:
            pass
        _bump_stat("in_memory_fallbacks", 1)
        return False
    finally:
        conn.close()


def _load_snapshot_from_sqlite(
    root_res: Path,
    *,
    privacy_acl_sig: str,
    include_evidence: bool,
) -> tuple[list[EpicEntry], list[ItemEntry], dict[str, int]] | None:
    db_path = _tree_index_db_path(root_res)
    if not db_path.is_file() or db_path.is_symlink():
        return None
    sq = _sqlite3_mod()
    try:
        conn = _open_sqlite_ro(db_path)
    except (sq.Error, OSError):
        return None
    try:
        meta = {str(r["key"]): str(r["value"]) for r in conn.execute("SELECT key, value FROM meta").fetchall()}
        if meta.get("schema_version") != str(TREE_INDEX_SCHEMA_VERSION):
            return None
        if meta.get("privacy_acl_sig") != privacy_acl_sig:
            return None
        if meta.get("include_evidence") != ("1" if include_evidence else "0"):
            return None
        dirs_map = {
            str(r["rel_path"]): int(r["mtime_ns"])
            for r in conn.execute("SELECT rel_path, mtime_ns FROM dirs").fetchall()
        }
        epics = [
            EpicEntry(
                rel_path=str(r["rel_path"]),
                epic_id=str(r["epic_id"]),
                title=str(r["title"]),
                status=str(r["status"]),
                scope_id=str(r["scope_id"]),
                is_private=bool(r["is_private"]),
                meta_dir=str(r["meta_dir"]),
                mtime_ns=int(r["mtime_ns"]),
            )
            for r in conn.execute("SELECT * FROM epics ORDER BY rel_path").fetchall()
        ]
        items = [
            ItemEntry(
                rel_path=str(r["rel_path"]),
                epic_id=str(r["epic_id"]),
                kind=str(r["kind"]),
                item_id=str(r["item_id"]),
                title=str(r["title"]),
                status=str(r["status"]),
                lane=str(r["lane"]),
                scope_id=str(r["scope_id"]),
                is_private=bool(r["is_private"]),
                mtime_ns=int(r["mtime_ns"]),
                body_head=str(r["body_head"]),
            )
            for r in conn.execute("SELECT * FROM items ORDER BY rel_path").fetchall()
        ]
        return epics, items, dirs_map
    except (sq.Error, OSError):
        return None
    finally:
        conn.close()


def _store_memory_snapshot(key: tuple[str, bool], snap: RepoTreeSnapshot) -> None:
    with _CACHE_LOCK:
        if len(_MEMORY_CACHE) >= _MAX_MEMORY_CACHE_ENTRIES and key not in _MEMORY_CACHE:
            _MEMORY_CACHE.pop(next(iter(_MEMORY_CACHE)), None)
        _MEMORY_CACHE[key] = snap


def _try_incremental_refresh(
    root_res: Path,
    *,
    epics: list[EpicEntry],
    items: list[ItemEntry],
    dirs_map: dict[str, int],
    changed_dirs: list[str],
    include_evidence: bool,
) -> tuple[list[EpicEntry], list[ItemEntry], dict[str, int]] | None:
    """Incrementally re-read only changed epic/work dirs; return ``None`` if structural root changed."""
    epic_rel_set = {e.rel_path for e in epics}
    affected_epics: set[str] = set()
    for ch in changed_dirs:
        if ch in epic_rel_set:
            affected_epics.add(ch)
            continue
        matched_epic = None
        for er in epic_rel_set:
            if ch.startswith(er + "/_cns") or ch.startswith(er + "/_eos"):
                matched_epic = er
                break
        if matched_epic is None:
            # A container or non-epic directory changed -> require a single full pruned scan
            return None
        affected_epics.add(matched_epic)

    new_epics_by_rel = {e.rel_path: e for e in epics if e.rel_path not in affected_epics}
    new_items_by_rel = {
        it.rel_path: it
        for it in items
        if not any(it.rel_path.startswith(er + "/") for er in affected_epics)
    }
    new_dirs = dict(dirs_map)
    with _privacy_scan_scope():
        stream_entries = _configured_stream_entries(root_res)
        scope_ctx = _load_repo_scope_context(root_res)
        for er in sorted(affected_epics):
            ep_path = root_res / er
            meta_name = _detect_epic_meta_name(ep_path)
            if meta_name is None:
                # Epic removed or invalidated
                for dk in [k for k in new_dirs if k == er or k.startswith(er + "/")]:
                    new_dirs.pop(dk, None)
                continue
            st_scope, st_priv = _match_stream_scope(er, stream_entries)
            ep_entry, ep_items = _parse_single_epic(
                root_res,
                ep_path,
                meta_name,
                include_evidence=include_evidence,
                stream_scope=st_scope,
                stream_private=st_priv,
                scope_ctx=scope_ctx,
            )
            new_epics_by_rel[ep_entry.rel_path] = ep_entry
            for it_entry in ep_items:
                new_items_by_rel[it_entry.rel_path] = it_entry
            for drel, dpath in (
                (er, ep_path),
                (f"{er}/{meta_name}", ep_path / meta_name),
                (f"{er}/{meta_name}/work", ep_path / meta_name / "work"),
            ):
                mt = _stat_dir_mtime(dpath)
                if mt is not None:
                    new_dirs[drel] = mt
            _record_epic_meta_file_tokens(new_dirs, er, ep_path, meta_name)
    return (
        sorted(new_epics_by_rel.values(), key=lambda e: e.rel_path),
        sorted(new_items_by_rel.values(), key=lambda i: i.rel_path),
        new_dirs,
    )


def get_repo_tree_snapshot(
    repo_root: Path | str,
    *,
    include_evidence: bool = False,
    read_only: bool | None = None,
    force_refresh: bool = False,
) -> RepoTreeSnapshot:
    """Return a cached or freshly scanned ``RepoTreeSnapshot`` with strict ``PRIV-06`` invalidation."""
    t0 = time.perf_counter()
    root_res = Path(repo_root).expanduser().resolve()
    eff_ro = bool(_READ_ONLY_VAR.get() if read_only is None else (read_only or _READ_ONLY_VAR.get()))
    key = (str(root_res), bool(include_evidence))
    privacy_sig = compute_privacy_acl_sig(root_res)

    # 1. Request-scoped memoization
    memo = _REQUEST_MEMO_VAR.get()
    if not force_refresh and memo is not None:
        hit = memo.get(key)
        if hit is not None and hit.privacy_acl_sig == privacy_sig:
            _bump_stat("request_memo_hits", 1)
            return RepoTreeSnapshot(
                repo_root=hit.repo_root,
                epics=hit.epics,
                items=hit.items,
                dirs=hit.dirs,
                privacy_acl_sig=hit.privacy_acl_sig,
                include_evidence=hit.include_evidence,
                cache_source="request_memo",
                walk_count=0,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                persisted=hit.persisted,
            )

    # 2. Process-level memory cache (verified by O(dirs) stat check)
    if not force_refresh:
        with _CACHE_LOCK:
            mem_hit = _MEMORY_CACHE.get(key)
        if mem_hit is not None and mem_hit.privacy_acl_sig == privacy_sig:
            changed = _dirs_unchanged(root_res, mem_hit.dirs)
            if not changed:
                _bump_stat("memory_hits", 1)
                snap = RepoTreeSnapshot(
                    repo_root=mem_hit.repo_root,
                    epics=mem_hit.epics,
                    items=mem_hit.items,
                    dirs=mem_hit.dirs,
                    privacy_acl_sig=privacy_sig,
                    include_evidence=bool(include_evidence),
                    cache_source="memory",
                    walk_count=0,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    persisted=mem_hit.persisted,
                )
                if memo is not None:
                    memo[key] = snap
                return snap
            inc = _try_incremental_refresh(
                root_res,
                epics=list(mem_hit.epics),
                items=list(mem_hit.items),
                dirs_map=dict(mem_hit.dirs),
                changed_dirs=changed,
                include_evidence=bool(include_evidence),
            )
            if inc is not None:
                epics_l, items_l, dirs_l = inc
                persisted = False
                if not eff_ro:
                    persisted = _persist_snapshot_sqlite(
                        root_res,
                        epics=epics_l,
                        items=items_l,
                        dirs_map=dirs_l,
                        privacy_acl_sig=privacy_sig,
                        include_evidence=bool(include_evidence),
                    )
                _bump_stat("sqlite_incremental_hits", 1)
                snap = RepoTreeSnapshot(
                    repo_root=str(root_res),
                    epics=tuple(epics_l),
                    items=tuple(items_l),
                    dirs=dirs_l,
                    privacy_acl_sig=privacy_sig,
                    include_evidence=bool(include_evidence),
                    cache_source="sqlite_incremental",
                    walk_count=0,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    persisted=persisted,
                )
                _store_memory_snapshot(key, snap)
                if memo is not None:
                    memo[key] = snap
                return snap

    # 3. Persistent SQLite index (cold process / warm disk cache)
    if not force_refresh:
        loaded = _load_snapshot_from_sqlite(
            root_res,
            privacy_acl_sig=privacy_sig,
            include_evidence=bool(include_evidence),
        )
        if loaded is not None:
            epics_l, items_l, dirs_l = loaded
            changed = _dirs_unchanged(root_res, dirs_l)
            if not changed:
                _bump_stat("sqlite_warm_hits", 1)
                snap = RepoTreeSnapshot(
                    repo_root=str(root_res),
                    epics=tuple(epics_l),
                    items=tuple(items_l),
                    dirs=dirs_l,
                    privacy_acl_sig=privacy_sig,
                    include_evidence=bool(include_evidence),
                    cache_source="sqlite_warm",
                    walk_count=0,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    persisted=True,
                )
                _store_memory_snapshot(key, snap)
                if memo is not None:
                    memo[key] = snap
                return snap
            inc = _try_incremental_refresh(
                root_res,
                epics=epics_l,
                items=items_l,
                dirs_map=dirs_l,
                changed_dirs=changed,
                include_evidence=bool(include_evidence),
            )
            if inc is not None:
                epics_i, items_i, dirs_i = inc
                persisted = False
                if not eff_ro:
                    persisted = _persist_snapshot_sqlite(
                        root_res,
                        epics=epics_i,
                        items=items_i,
                        dirs_map=dirs_i,
                        privacy_acl_sig=privacy_sig,
                        include_evidence=bool(include_evidence),
                    )
                _bump_stat("sqlite_incremental_hits", 1)
                snap = RepoTreeSnapshot(
                    repo_root=str(root_res),
                    epics=tuple(epics_i),
                    items=tuple(items_i),
                    dirs=dirs_i,
                    privacy_acl_sig=privacy_sig,
                    include_evidence=bool(include_evidence),
                    cache_source="sqlite_incremental",
                    walk_count=0,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    persisted=persisted,
                )
                _store_memory_snapshot(key, snap)
                if memo is not None:
                    memo[key] = snap
                return snap

    # 4. Single cold top-down pruned scan
    _bump_stat("cold_scans", 1)
    epics_l, items_l, dirs_l = _scan_full_repo_tree(
        root_res,
        include_evidence=bool(include_evidence),
        privacy_acl_sig=privacy_sig,
    )
    persisted = False
    if not eff_ro:
        persisted = _persist_snapshot_sqlite(
            root_res,
            epics=epics_l,
            items=items_l,
            dirs_map=dirs_l,
            privacy_acl_sig=privacy_sig,
            include_evidence=bool(include_evidence),
        )
        if persisted and "" in dirs_l:
            cur_root_mt = _stat_dir_mtime(root_res)
            if cur_root_mt is not None:
                dirs_l[""] = cur_root_mt
    else:
        _bump_stat("in_memory_fallbacks", 1)
    snap = RepoTreeSnapshot(
        repo_root=str(root_res),
        epics=tuple(epics_l),
        items=tuple(items_l),
        dirs=dirs_l,
        privacy_acl_sig=privacy_sig,
        include_evidence=bool(include_evidence),
        cache_source="cold_scan",
        walk_count=1,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        persisted=persisted,
    )
    _store_memory_snapshot(key, snap)
    if memo is not None:
        memo[key] = snap
    return snap


def _build_fts_query(raw_query: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(str(raw_query or "").lower())
    if not tokens:
        return ""
    return " AND ".join(f'"{t}"*' for t in tokens[:12])


def _viewer_allowed_scopes(viewer: Any, *, exclude_private: bool) -> frozenset[str] | None:
    """Resolve visible scopes fail-closed. ``None`` means strict public-only."""
    if exclude_private:
        return frozenset({"public"})
    if viewer is None:
        return frozenset({"public"})
    if bool(getattr(viewer, "is_static_export", False)):
        return frozenset({"public"})
    vis = getattr(viewer, "visible", None)
    if vis is None:
        return frozenset({"public"})
    cleaned = frozenset(str(s) for s in vis)
    if not cleaned:
        return frozenset()
    return cleaned


def search_fts(
    repo_root: Path | str,
    query: str,
    *,
    viewer: Any = None,
    exclude_private: bool = True,
    epic: str | None = None,
    limit: int = 20,
    include_evidence: bool = False,
    read_only: bool | None = None,
) -> list[dict[str, Any]]:
    """Scope-partitioned FTS5 search enforcing fail-closed ``ViewerContext`` / ``PRIV-06`` isolation.

    Public callers read strictly from ``fts_public`` (never touching ``fts_private``).
    Non-public callers read ``fts_public`` + ``fts_private`` and filter every row through
    the caller's visible scopes.
    """
    eff_limit = max(1, min(int(limit), 200))
    fts_q = _build_fts_query(query)
    if not fts_q:
        return []
    allowed_scopes = _viewer_allowed_scopes(viewer, exclude_private=exclude_private)
    if not allowed_scopes:
        return []
    allow_private_partition = any(s != "public" for s in allowed_scopes)
    root_res = Path(repo_root).expanduser().resolve()
    eff_ro = bool(_READ_ONLY_VAR.get() if read_only is None else (read_only or _READ_ONLY_VAR.get()))
    with _privacy_scan_scope():
        snap = get_repo_tree_snapshot(
            root_res,
            include_evidence=include_evidence,
            read_only=eff_ro,
        )
    epic_norm = str(epic or "").strip().rstrip("/") or None
    epic_leaf = Path(epic_norm).name if epic_norm else None

    db_path = _tree_index_db_path(root_res)
    if snap.persisted and db_path.is_file() and not db_path.is_symlink():
        try:
            conn = _open_sqlite_ro(db_path)
            try:
                meta = {
                    str(r["key"]): str(r["value"])
                    for r in conn.execute("SELECT key, value FROM meta").fetchall()
                }
                if (
                    meta.get("privacy_acl_sig") == snap.privacy_acl_sig
                    and meta.get("has_fts5") == "1"
                    and meta.get("include_evidence") == ("1" if include_evidence else "0")
                ):
                    hits: list[dict[str, Any]] = []
                    if "public" in allowed_scopes:
                        pub_sql = (
                            "SELECT rel_path, epic_id, kind, item_id, title, bm25(fts_public) AS rank "
                            "FROM fts_public WHERE fts_public MATCH ? "
                        )
                        pub_params: list[Any] = [fts_q]
                        if epic_norm:
                            pub_sql += "AND (epic_id = ? OR epic_id = ?) "
                            pub_params.extend([epic_norm, epic_leaf])
                        pub_sql += "ORDER BY rank ASC LIMIT ?"
                        pub_params.append(eff_limit)
                        for row in conn.execute(pub_sql, tuple(pub_params)).fetchall():
                            hits.append(
                                {
                                    "rel_path": str(row["rel_path"]),
                                    "epic_id": str(row["epic_id"]),
                                    "kind": str(row["kind"]),
                                    "item_id": str(row["item_id"]),
                                    "title": str(row["title"]),
                                    "scope_id": "public",
                                    "score": float(-row["rank"]),
                                }
                            )
                    priv_scopes = sorted(s for s in allowed_scopes if s != "public")
                    if priv_scopes:
                        placeholders = ", ".join("?" for _ in priv_scopes)
                        priv_sql = (
                            "SELECT rel_path, epic_id, kind, item_id, title, scope_id, bm25(fts_private) AS rank "
                            f"FROM fts_private WHERE fts_private MATCH ? AND scope_id IN ({placeholders}) "
                        )
                        priv_params: list[Any] = [fts_q, *priv_scopes]
                        if epic_norm:
                            priv_sql += "AND (epic_id = ? OR epic_id = ?) "
                            priv_params.extend([epic_norm, epic_leaf])
                        priv_sql += "ORDER BY rank ASC LIMIT ?"
                        priv_params.append(eff_limit)
                        for row in conn.execute(priv_sql, tuple(priv_params)).fetchall():
                            sc = str(row["scope_id"])
                            if sc not in allowed_scopes:
                                continue
                            hits.append(
                                {
                                    "rel_path": str(row["rel_path"]),
                                    "epic_id": str(row["epic_id"]),
                                    "kind": str(row["kind"]),
                                    "item_id": str(row["item_id"]),
                                    "title": str(row["title"]),
                                    "scope_id": sc,
                                    "score": float(-row["rank"]),
                                }
                            )
                    hits.sort(key=lambda h: (-h["score"], h["rel_path"]))
                    return hits[:eff_limit]
            finally:
                conn.close()
        except (_sqlite3_mod().Error, OSError):
            pass

    # Pure in-memory fallback (used in readonly mode without prebuilt SQLite index)
    terms = _FTS_TOKEN_RE.findall(str(query or "").lower())
    mem_hits: list[dict[str, Any]] = []
    for it in snap.items:
        if it.scope_id not in allowed_scopes:
            continue
        if it.is_private and not allow_private_partition:
            continue
        if epic_norm and it.epic_id not in (epic_norm, epic_leaf):
            continue
        hay = f"{it.epic_id} {it.item_id} {it.title} {it.body_head}".lower()
        if all(t in hay for t in terms):
            mem_hits.append(
                {
                    "rel_path": it.rel_path,
                    "epic_id": it.epic_id,
                    "kind": it.kind,
                    "item_id": it.item_id,
                    "title": it.title,
                    "scope_id": it.scope_id,
                    "score": float(len(terms)),
                }
            )
    mem_hits.sort(key=lambda h: (-h["score"], h["rel_path"]))
    return mem_hits[:eff_limit]


__all__ = [
    "COMMON_SCAN_SKIP_DIRS",
    "OPERATIONAL_PRUNE_SUBTREES",
    "LOCAL_STATE_SKIP_DIRS",
    "TREE_INDEX_FILENAME",
    "TREE_INDEX_SCHEMA_VERSION",
    "EpicEntry",
    "ItemEntry",
    "RepoTreeSnapshot",
    "clear_memory_cache",
    "compute_privacy_acl_sig",
    "get_repo_tree_snapshot",
    "get_scan_stats",
    "is_epic_dir",
    "request_tree_memo",
    "reset_scan_stats",
    "resolve_epic_dir_o1",
    "search_fts",
    "tree_index_read_only",
    "walk_pruned_dirs",
]
