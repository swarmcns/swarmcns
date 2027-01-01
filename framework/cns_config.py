"""Repository configuration for the standalone SwarmCNS framework (loaded by epic.py)."""

from __future__ import annotations

import getpass
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import warnings
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

try:
    import yaml
except ModuleNotFoundError:  # pragma: no cover - air-gapped PyYAML fallback
    try:
        import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    except ImportError:
        from . import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    sys.modules.setdefault("yaml", yaml)

_YAML_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def yaml_safe_load(stream: Any) -> Any:
    """Load YAML via libyaml CSafeLoader when available, falling back to SafeLoader."""
    return yaml.load(stream, Loader=_YAML_SAFE_LOADER)

_CONFIG: dict[str, Any] | None = None
_REPO_CONFIG_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_BOUND_REPO_ROOT: ContextVar[Path | None] = ContextVar("cns_bound_repo_root", default=None)
_TOOL_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = _TOOL_DIR / "cns_repo_config.yaml"
DEFAULT_LEGACY_CONFIG_PATH = _TOOL_DIR / "eos_repo_config.yaml"
DEFAULT_LOCAL_STREAMS_PATH = _TOOL_DIR / "cns_local_streams.yaml"
FOOTERS_DIR = _TOOL_DIR / "footers"

# Environment variables carry a repository-local prefix so a variable exported for UPSTREAM's own
# tool can never change this copy's behaviour, and nothing set for this copy can change UPSTREAM's.
_prefix_file = _TOOL_DIR / "ENV_PREFIX"
_ENV_PREFIX = _prefix_file.read_text().strip() if _prefix_file.exists() else "EXAMPLE"
if not re.fullmatch(r"[A-Z][A-Z0-9_]*", _ENV_PREFIX):
    raise ValueError("invalid SwarmCNS environment prefix")
CONFIG_ENV_VAR = f"{_ENV_PREFIX}_CNS_CONFIG"
LEGACY_CONFIG_ENV_VAR = f"{_ENV_PREFIX}_EOS_CONFIG"
WORKTREE_GUARD_ENV_VAR = f"{_ENV_PREFIX}_CNS_WORKTREE_GUARD"
LEGACY_WORKTREE_GUARD_ENV_VAR = f"{_ENV_PREFIX}_EOS_WORKTREE_GUARD"
VALIDATE_WORKTREE_CHECK_ENV_VAR = f"{_ENV_PREFIX}_CNS_VALIDATE_WORKTREE_CHECK"
LEGACY_VALIDATE_WORKTREE_CHECK_ENV_VAR = f"{_ENV_PREFIX}_EOS_VALIDATE_WORKTREE_CHECK"


def get_env(primary: str, legacy: str | None = None, default: str = "") -> str:
    """Read canonical ``CNS_*`` env var, falling back cleanly to legacy ``EOS_*``."""
    val = os.environ.get(primary, "").strip()
    if val:
        return val
    if legacy is None and primary.startswith("CNS_"):
        legacy = "EOS_" + primary[len("CNS_"):]
    if legacy:
        lval = os.environ.get(legacy, "").strip()
        if lval:
            return lval
    return default


def get_env_raw(primary: str, legacy: str | None = None, default: str | None = None) -> str | None:
    """Read exact env var value without stripping, falling back from ``CNS_*`` to ``EOS_*``."""
    if primary in os.environ:
        return os.environ[primary]
    if legacy is None and primary.startswith("CNS_"):
        legacy = "EOS_" + primary[len("CNS_"):]
    if legacy and legacy in os.environ:
        return os.environ[legacy]
    return default


def global_home_dir(*, for_write: bool = False) -> Path:
    """Resolve user global SwarmCNS home (``~/.cns`` with transparent dual-read of ``~/.eos``)."""
    env = get_env("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME")
    if env:
        return Path(env).expanduser().resolve()
    raw_canonical = Path.home() / ".cns"
    try:
        canonical = raw_canonical.resolve()
    except PermissionError:
        return raw_canonical
    if not for_write:
        try:
            if canonical.exists():
                return canonical
        except PermissionError:
            return canonical
        try:
            legacy = (Path.home() / ".eos").resolve()
            if legacy.exists():
                return legacy
        except PermissionError:
            return canonical
    return canonical


def resolve_global_file(filename: str, *, for_write: bool = False) -> Path:
    """Resolve a file inside global home (``~/.cns/<file>`` falling back to ``~/.eos/<file>``)."""
    env = get_env("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME")
    if env:
        return (Path(env).expanduser().resolve() / filename).resolve()
    raw_canonical = Path.home() / ".cns" / filename
    try:
        canonical = raw_canonical.resolve()
    except PermissionError:
        return raw_canonical
    if for_write:
        return canonical
    try:
        if canonical.exists():
            return canonical
    except PermissionError:
        return canonical
    try:
        legacy = (Path.home() / ".eos" / filename).resolve()
        if legacy.exists():
            return legacy
    except PermissionError:
        return canonical
    return canonical


_LEGACY_STATE_DIR_PAIRS: dict[str, str] = {
    ".cns-local": ".eos-local",
    ".cns-board": ".eos-board",
    ".cns-site": ".eos-site",
    ".cns-chat": ".eos-chat",
    ".cns-public": ".eos-public",
    "cns": "eos",
    "_cns": "_eos",
}


def _gitignore_ignores_dir_name(root: Path, dir_name: str) -> bool:
    """Return True when ``<root>/.gitignore`` explicitly covers ``dir_name``."""
    gi = root / ".gitignore"
    try:
        if gi.is_symlink() or not gi.is_file():
            return False
        text = gi.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    target = dir_name.strip().strip("/")
    if not target:
        return False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        while line.startswith("./"):
            line = line[2:]
        if line.startswith("/"):
            line = line[1:]
        norm = line.rstrip("/")
        if norm in (target, f"{target}/*", f"{target}/**", f"**/{target}", f"**/{target}/*", f"**/{target}/**"):
            return True
    return False


def resolve_repo_state_dir(
    repo_root: Path | str,
    canonical_name: str,
    legacy_name: str | None = None,
    *,
    for_write: bool = False,
) -> Path:
    """Resolve repo-scoped SwarmCNS directory with transparent dual-read of legacy ``.eos-*`` / ``_eos`` / ``eos``."""
    root = Path(repo_root).expanduser().resolve()
    leg = legacy_name or _LEGACY_STATE_DIR_PAIRS.get(canonical_name, "")
    cand_new = root / canonical_name
    if cand_new.is_symlink() or cand_new.exists():
        return cand_new
    if leg:
        cand_old = root / leg
        if cand_old.is_symlink() or cand_old.exists():
            return cand_old
        if _gitignore_ignores_dir_name(root, leg) and not _gitignore_ignores_dir_name(root, canonical_name):
            return cand_old
    return cand_new


def resolve_epic_meta_dir(epic_root: Path | str) -> Path:
    """Return ``<epic_root>/_cns`` or existing legacy ``<epic_root>/_eos``."""
    root = Path(epic_root)
    mg = root / "_cns"
    if mg.is_dir():
        return mg
    eos = root / "_eos"
    if eos.is_dir():
        return eos
    return mg


def resolve_epic_subdir(epic_root: Path | str, subdir: str) -> Path:
    """Return ``<epic_root>/_cns/<subdir>`` or existing legacy ``<epic_root>/_eos/<subdir>``.

    Checks ``_cns/<subdir>`` first, then legacy ``_eos/<subdir>``, and falls back to
    ``resolve_epic_meta_dir(epic_root) / subdir`` so new writes follow the epic's active
    metadata directory. Rejects absolute or ``..`` traversal segments.
    """
    rel = Path(subdir)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"unsafe relative epic subdir: {subdir!r}")
    root = Path(epic_root)
    cand_cns = root / "_cns" / rel
    if cand_cns.exists():
        return cand_cns
    cand_eos = root / "_eos" / rel
    if cand_eos.exists():
        return cand_eos
    return resolve_epic_meta_dir(root) / rel


def has_epic_meta_dir(epic_root: Path | str) -> bool:
    """Return True when ``epic_root`` contains ``_cns/`` or legacy ``_eos/``."""
    root = Path(epic_root)
    return (root / "_cns").is_dir() or (root / "_eos").is_dir()


def resolve_repo_config_file(repo_root: Path | str) -> Path | None:
    """Return existing tracked repo config YAML path (SwarmCNS canonical or legacy EOS)."""
    root = Path(repo_root).expanduser().resolve()
    for rel in (
        ("cns", "cns_repo_config.yaml"),
        ("eos", "cns_repo_config.yaml"),
        ("eos", "eos_repo_config.yaml"),
        ("framework", "cns_repo_config.yaml"),
        ("framework", "eos_repo_config.yaml"),
    ):
        cand = root.joinpath(*rel)
        if cand.is_file():
            return cand
    return None


def resolve_runtime_dir(repo_root: Path | str) -> Path:
    """Return vendored SwarmCNS runtime dir (``<repo_root>/cns`` or legacy ``<repo_root>/eos``)."""
    root = Path(repo_root).expanduser().resolve()
    cand_new = root / "cns"
    if cand_new.is_dir():
        return cand_new
    cand_old = root / "eos"
    if cand_old.is_dir():
        return cand_old
    return cand_new


def resolve_runtime_file(repo_root: Path | str, filename: str) -> Path:
    """Return ``cns/<filename>`` if present, else legacy ``eos/<filename>``, defaulting to ``cns/<filename>``."""
    root = Path(repo_root).expanduser().resolve()
    cand_new = root / "cns" / filename
    if cand_new.exists():
        return cand_new
    cand_old = root / "eos" / filename
    if cand_old.exists():
        return cand_old
    return resolve_runtime_dir(root) / filename


def resolve_home_doc(repo_root: Path | str) -> Path:
    """Return ``specs/CNS_HOME.md`` or existing legacy ``specs/EOS_HOME.md``."""
    root = Path(repo_root).expanduser().resolve()
    cand_new = root / "specs" / "CNS_HOME.md"
    if cand_new.is_file():
        return cand_new
    cand_old = root / "specs" / "EOS_HOME.md"
    if cand_old.is_file():
        return cand_old
    return cand_new


AUTHORITATIVE_REPO_CONFIG_MARKERS: tuple[tuple[str, ...], ...] = (
    ("cns", "cns_repo_config.yaml"),
    ("eos", "cns_repo_config.yaml"),
    ("eos", "eos_repo_config.yaml"),
    ("framework", "cns_repo_config.yaml"),
)
NON_GIT_HOME_DOC_MARKERS: tuple[tuple[str, ...], ...] = (
    ("specs", "CNS_HOME.md"),
    ("specs", "EOS_HOME.md"),
)
EXPLICIT_HOME_CNS_MARKERS: tuple[tuple[str, ...], ...] = (
    *NON_GIT_HOME_DOC_MARKERS,
    ("cns", "cns_repo_config.yaml"),
    ("eos", "cns_repo_config.yaml"),
    ("eos", "eos_repo_config.yaml"),
)
NON_GIT_WORKSPACE_ROOT_MARKERS: tuple[tuple[str, ...], ...] = (
    *EXPLICIT_HOME_CNS_MARKERS,
    ("framework", "cns_repo_config.yaml"),
)
_AUTHORITATIVE_REPO_CONFIG_MARKER_RELS: tuple[str, ...] = tuple(
    os.path.join(*parts) for parts in AUTHORITATIVE_REPO_CONFIG_MARKERS
)


def _find_authoritative_repo_config_file(dir_str: str) -> str | None:
    for rel in _AUTHORITATIVE_REPO_CONFIG_MARKER_RELS:
        cand = os.path.join(dir_str, rel)
        try:
            if os.path.isfile(cand):
                return cand
        except OSError:
            continue
    return None


def is_enclosing_repo_specs_container(
    cand: Path | str,
    ancestors: Iterable[Path | str],
    *,
    is_uninitialized_home: Any = None,
    skip_ancestor: Any = None,
) -> bool:
    """Return True iff ``cand`` (with ``specs/{CNS,EOS}_HOME.md``) is owned by an enclosing repo.

    Callers invoke this only when ``cand`` has ``specs/CNS_HOME.md`` or ``specs/EOS_HOME.md``
    and does NOT itself carry ``.git`` or an authoritative repo config marker.
    Returns ``True`` (skip ``cand`` and keep climbing) iff:
      (a) ``cand`` is named ``internal`` and its immediate parent (when not skipped or
          uninitialized ``$HOME``) carries ``.git`` or an authoritative repo config marker; OR
      (b) An enclosing ancestor above ``cand`` (when not skipped or uninitialized ``$HOME``)
          carries an authoritative repo config whose configured ``specs_root`` resolves to
          ``cand / "specs"``.
    Otherwise returns ``False`` so standalone non-Git SwarmCNS workspaces still stop
    immediately before any unrelated outer ``.git``.
    """
    cand_str = os.fspath(cand)
    anc_list = [os.fspath(a) for a in ancestors]
    if not anc_list:
        return False

    def _should_skip(anc_str: str) -> bool:
        if skip_ancestor is not None and skip_ancestor(anc_str):
            return True
        if is_uninitialized_home is not None and is_uninitialized_home(anc_str):
            return True
        return False

    # (a) Built-in <repo>/internal/specs convention (fast path: zero YAML parsing).
    parent_str = anc_list[0]
    if os.path.basename(os.path.normpath(cand_str)) == "internal" and not _should_skip(parent_str):
        try:
            if os.path.exists(os.path.join(parent_str, ".git")):
                return True
        except OSError:
            pass
        if _find_authoritative_repo_config_file(parent_str) is not None:
            return True

    # (b) Explicit custom specs_root declared in an enclosing ancestor's repo config.
    cand_specs_real: str | None = None
    for anc_str in anc_list:
        if _should_skip(anc_str):
            continue
        cfg_file = _find_authoritative_repo_config_file(anc_str)
        if cfg_file is None:
            continue
        cfg = load_repo_config(path=Path(cfg_file))
        raw_sr = cfg.get("specs_root")
        if not isinstance(raw_sr, str):
            continue
        sr = raw_sr.strip()
        if not sr or "\x00" in sr or "\n" in sr:
            continue
        sr_path = Path(sr).expanduser()
        if not sr_path.is_absolute():
            sr_path = Path(anc_str) / sr_path
        try:
            sr_real = os.path.realpath(str(sr_path))
            if cand_specs_real is None:
                cand_specs_real = os.path.realpath(os.path.join(cand_str, "specs"))
        except OSError:
            continue
        if sr_real == cand_specs_real:
            return True
    return False


class SwarmCNSConfigError(Exception):
    """The repo config is missing or does not set something the tool needs."""


def get_bound_repo_root() -> Path | None:
    """Return the context-local active repository root bound via ``bind_repo_root()``, if any."""
    return _BOUND_REPO_ROOT.get()


@contextmanager
def bind_repo_root(repo_root: Path | str | None) -> Iterator[Path | None]:
    """Bind a repository root to the current execution context for repo-scoped ``load_config()`` calls."""
    resolved = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    token = _BOUND_REPO_ROOT.set(resolved)
    try:
        yield resolved
    finally:
        _BOUND_REPO_ROOT.reset(token)


def config_path() -> Path:
    env = get_env(CONFIG_ENV_VAR, LEGACY_CONFIG_ENV_VAR)
    if env:
        return Path(env).expanduser().resolve()
    bound = _BOUND_REPO_ROOT.get()
    if bound is not None:
        bound_cfg = resolve_repo_config_file(bound)
        if bound_cfg is not None:
            return bound_cfg
    if DEFAULT_CONFIG_PATH.is_file():
        return DEFAULT_CONFIG_PATH
    if DEFAULT_LEGACY_CONFIG_PATH.is_file():
        return DEFAULT_LEGACY_CONFIG_PATH
    return DEFAULT_CONFIG_PATH


def _load_yaml_config_cached(path: Path) -> dict[str, Any]:
    resolved = path.resolve()
    st = resolved.stat()
    key = (str(resolved), int(st.st_mtime_ns), int(st.st_size))
    cached = _REPO_CONFIG_CACHE.get(key)
    if cached is not None:
        return cached
    with resolved.open(encoding="utf-8") as fh:
        loaded = yaml_safe_load(fh)
    if not isinstance(loaded, dict):
        raise SwarmCNSConfigError(f"SwarmCNS repo config {resolved} must be a YAML mapping, got {type(loaded).__name__}")
    _REPO_CONFIG_CACHE[key] = loaded
    return loaded


def load_config(
    cfg_path: Path | str | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Load the active repository configuration.

    Resolution order:
      1. Explicit ``cfg_path`` (raises ``SwarmCNSConfigError`` if missing or invalid).
      2. Explicit ``repo_root`` (cached by path/mtime/size; returns ``{}`` if uninitialized).
      3. Context-local ``bind_repo_root()`` repo root (if set).
      4. ``CONFIG_ENV_VAR`` / bundled ``DEFAULT_CONFIG_PATH`` singleton fallback.
    """
    global _CONFIG
    if cfg_path is not None:
        path = Path(cfg_path).expanduser().resolve()
        if not path.is_file():
            raise SwarmCNSConfigError(f"SwarmCNS repo config not found at {path}.")
        return _load_yaml_config_cached(path)

    if repo_root is not None:
        eff_root = Path(repo_root).expanduser().resolve()
        cand = resolve_repo_config_file(eff_root)
        if cand is not None and cand.is_file():
            return _load_yaml_config_cached(cand)
        env = get_env(CONFIG_ENV_VAR, LEGACY_CONFIG_ENV_VAR)
        if env:
            env_path = Path(env).expanduser().resolve()
            if env_path.is_file():
                return _load_yaml_config_cached(env_path)
        return {}

    if not get_env(CONFIG_ENV_VAR, LEGACY_CONFIG_ENV_VAR):
        bound_root = _BOUND_REPO_ROOT.get()
        if bound_root is not None:
            cand = resolve_repo_config_file(bound_root)
            if cand is not None and cand.is_file():
                return _load_yaml_config_cached(cand)
            return {}

    if _CONFIG is not None:
        return _CONFIG
    path = config_path()
    if not path.is_file():
        raise SwarmCNSConfigError(
            f"SwarmCNS repo config not found at {path} "
            f"({'set by ' + CONFIG_ENV_VAR if get_env(CONFIG_ENV_VAR, LEGACY_CONFIG_ENV_VAR) else 'default path'}). "
            f"Restore {DEFAULT_CONFIG_PATH} or point {CONFIG_ENV_VAR} at an existing config file."
        )
    with path.open(encoding="utf-8") as fh:
        loaded = yaml_safe_load(fh)
    if not isinstance(loaded, dict):
        raise SwarmCNSConfigError(f"SwarmCNS repo config {path} must be a YAML mapping, got {type(loaded).__name__}")
    _CONFIG = loaded
    return _CONFIG


_ORIG_LOAD_CONFIG = load_config
_EPIC_ID_CFG_CACHE: dict[tuple[str, str], tuple[str, int, int, dict[str, Any]]] = {}


def _load_epic_id_config() -> dict[str, Any]:
    """Return ``load_config().get('epic_id') or {}`` via an mtime/size-keyed fast cache.

    Avoids re-resolving ``cns_repo_config.yaml`` thousands of times inside hot
    ``epic_display_name()`` / ``logical_epic_id()`` loops when ``bind_repo_root()``
    is active, while delegating non-bound/env-override cases directly to ``load_config()``
    (already O(1) via ``_CONFIG``) and preserving live invalidation on file edits,
    higher-precedence ``cns/cns_repo_config.yaml`` creation, ``_REPO_CONFIG_CACHE.clear()``,
    and test monkeypatches of ``load_config``.
    """
    if load_config is not _ORIG_LOAD_CONFIG:
        return load_config().get("epic_id") or {}
    env_cfg = get_env(CONFIG_ENV_VAR, LEGACY_CONFIG_ENV_VAR) or ""
    bound_root = _BOUND_REPO_ROOT.get()
    if env_cfg or bound_root is None:
        epic_id_cfg = load_config().get("epic_id") or {}
        return epic_id_cfg if isinstance(epic_id_cfg, dict) else {}
    cache_key = ("", str(bound_root))
    entry = _EPIC_ID_CFG_CACHE.get(cache_key)
    if entry is not None and _REPO_CONFIG_CACHE:
        cfg_path_str, cached_mtime_ns, cached_size, cached_epic_id_cfg = entry
        primary_cfg = bound_root / "cns" / "cns_repo_config.yaml"
        higher_prec_appeared = cfg_path_str != str(primary_cfg) and primary_cfg.is_file()
        if not higher_prec_appeared:
            try:
                st = os.stat(cfg_path_str)
                if int(st.st_mtime_ns) == cached_mtime_ns and int(st.st_size) == cached_size:
                    return cached_epic_id_cfg
            except OSError:
                pass
    full_cfg = load_config()
    epic_id_cfg = full_cfg.get("epic_id") or {}
    cfg_p = resolve_repo_config_file(bound_root)
    if cfg_p is not None:
        try:
            st = os.stat(cfg_p)
            _EPIC_ID_CFG_CACHE[cache_key] = (
                str(cfg_p),
                int(st.st_mtime_ns),
                int(st.st_size),
                epic_id_cfg if isinstance(epic_id_cfg, dict) else {},
            )
        except OSError:
            pass
    return epic_id_cfg if isinstance(epic_id_cfg, dict) else {}


def get_repo_runtime_mode(
    repo_root: Path | str,
    cfg: dict[str, Any] | None = None,
) -> str:
    """Return ``'cli'``, ``'vendored'``, or ``'none'`` for ``repo_root``."""
    root = Path(repo_root).expanduser().resolve()
    eff_cfg = cfg if isinstance(cfg, dict) else load_repo_config(repo_root=root)
    raw_rt = eff_cfg.get("runtime") if isinstance(eff_cfg, dict) else None
    if isinstance(raw_rt, str):
        norm = raw_rt.strip().lower()
        if norm in ("cli", "thin"):
            return "cli"
        if norm in ("vendored", "vendor"):
            return "vendored"
    if (root / "cns" / "epic.py").is_file() or (root / "eos" / "epic.py").is_file():
        return "vendored"
    cfg_file = resolve_repo_config_file(root)
    if cfg_file is None:
        env = get_env(CONFIG_ENV_VAR, LEGACY_CONFIG_ENV_VAR)
        if env:
            env_path = Path(env).expanduser().resolve()
            if env_path.is_file():
                cfg_file = env_path
    if cfg_file is not None:
        if cfg_file.parent == root / "framework" and (root / "framework" / "epic.py").is_file():
            return "vendored"
        if cfg_file.parent.name == "eos":
            return "vendored"
        raw_tp = str((eff_cfg.get("tool_path") if isinstance(eff_cfg, dict) else "") or "").strip().replace("\\", "/")
        tp_tokens = raw_tp.split()
        if len(tp_tokens) >= 2 and Path(tp_tokens[0]).name.lower() in ("python", "python3"):
            raw_tp = " ".join(tp_tokens[1:])
        if raw_tp.endswith("/epic.py") or raw_tp == "epic.py":
            tp_path = Path(os.path.expandvars(raw_tp)).expanduser()
            if tp_path.is_absolute():
                try:
                    tp_resolved = tp_path.resolve(strict=False)
                except OSError:
                    tp_resolved = tp_path
                vendored_dirs = (
                    (root / "cns").resolve(strict=False),
                    (root / "eos").resolve(strict=False),
                    (root / "framework").resolve(strict=False),
                )
                in_vendored_dir = any(
                    tp_resolved == d or tp_resolved.is_relative_to(d) for d in vendored_dirs
                )
                if in_vendored_dir or (root / "scripts" / "install.py").is_file():
                    return "vendored"
                return "cli"
            return "vendored"
        return "cli"
    return "none"


_SEMVER_RE = re.compile(
    r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?"
    r"(?:(?:[-.]?(alpha|beta|rc|a|b|pre|preview|dev)([.\-]?\d+)?)|(?:-([0-9A-Za-z.-]+)))?"
    r"(?:\+[0-9A-Za-z.-]+)?$"
)


def parse_semver_tuple(raw: Any) -> tuple[int, int, int, int, str]:
    """Parse a semver or PEP 440 version string into ``(major, minor, patch, is_release, prerelease)``.

    Pads missing minor/patch components to 3 integers and orders prereleases below final releases
    (e.g. ``(2, 8, 0, 0, 'rc1') < (2, 8, 0, 1, '')``).
    """
    if isinstance(raw, bool) or raw is None:
        raise ValueError(f"Invalid version value: {raw!r}")
    text = str(raw).strip()
    m = _SEMVER_RE.fullmatch(text)
    if not m:
        raise ValueError(f"Invalid semantic version string: {raw!r}")
    major = int(m.group(1))
    minor = int(m.group(2) or 0)
    patch = int(m.group(3) or 0)
    pep_pre = m.group(4)
    pep_num = m.group(5) or ""
    sem_pre = m.group(6)
    if pep_pre is not None:
        pre = f"{pep_pre.lower()}{pep_num.lstrip('.-')}"
        return (major, minor, patch, 0, pre)
    if sem_pre is not None:
        return (major, minor, patch, 0, sem_pre.lower())
    return (major, minor, patch, 1, "")


def _read_trusted_source_dir(here_path: Path) -> Path | None:
    """Read ``source_dir`` from ``<prefix>/runtime.json`` for a ``~/.cns/trusted`` runtime."""
    trusted_dir: Path | None = None
    for parent in here_path.parents:
        if parent.name == "trusted" and parent.parent.name in (".cns", ".eos"):
            trusted_dir = parent
            break
    if trusted_dir is None:
        return None
    pin_path = trusted_dir.parent / "runtime.json"
    if pin_path.is_symlink() or not pin_path.is_file():
        return None
    try:
        data = json.loads(pin_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    raw_src = data.get("source_dir")
    if not isinstance(raw_src, str) or not raw_src.strip():
        return None
    try:
        src_path = Path(raw_src).expanduser().resolve()
        return src_path if src_path.is_dir() else None
    except (OSError, RuntimeError, ValueError):
        return None


def _detect_runtime_upgrade_hint(repo_root: Path, cfg: dict[str, Any] | None = None) -> str:
    root = Path(repo_root).expanduser().resolve()
    mode = get_repo_runtime_mode(root, cfg)
    here_path = Path(__file__).resolve()
    pkg_root = here_path.parents[1]
    here = str(here_path).replace("\\", "/").lower()
    in_trusted = "/.cns/trusted" in here or "/.eos/trusted" in here
    source_dir = _read_trusted_source_dir(here_path) if in_trusted else None
    if mode == "vendored":
        installer_cand = pkg_root / "scripts" / "install.py"
        if installer_cand.is_file():
            return f"python3 {installer_cand} --destination {root} --upgrade"
        if source_dir is not None:
            src_installer = source_dir / "scripts" / "install.py"
            if src_installer.is_file():
                return f"python3 {src_installer} --destination {root} --upgrade"
        return f"python3 /path/to/swarmcns/scripts/install.py --destination {root} --upgrade"
    if any(marker in here for marker in ("/.cache/", "/uv/", "/pipx/", "archive-v0")):
        return "uvx swarmcns@latest"
    if in_trusted:
        global_installer_cand = pkg_root / "scripts" / "install_global.py"
        if global_installer_cand.is_file():
            return f"python3 {global_installer_cand} --upgrade"
        if source_dir is not None:
            src_global_installer = source_dir / "scripts" / "install_global.py"
            if src_global_installer.is_file():
                return f"python3 {src_global_installer} --upgrade"
        return "python3 /path/to/swarmcns/scripts/install_global.py --upgrade"
    return "pip install -U swarmcns"


def check_min_cns_version(
    repo_root: Path | str,
    *,
    current_version: str | None = None,
    mutating: bool = False,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Check whether the running SwarmCNS version satisfies ``min_cns_version`` in repo config."""
    root = Path(repo_root).expanduser().resolve()
    eff_cfg = cfg if isinstance(cfg, dict) else load_repo_config(repo_root=root)
    if current_version is None:
        try:
            from cns_version import CNS_VERSION as _cns_ver
        except ImportError:  # pragma: no cover
            from .cns_version import CNS_VERSION as _cns_ver  # type: ignore[no-redef]
        cur_str = str(_cns_ver)
    else:
        cur_str = str(current_version)

    raw_req = eff_cfg.get("min_cns_version") if isinstance(eff_cfg, dict) else None
    if raw_req is None or (isinstance(raw_req, str) and not raw_req.strip()):
        return {
            "ok": True,
            "required": None,
            "current": cur_str,
            "severity": "ok",
            "upgrade_hint": None,
            "message": "",
        }

    hint = _detect_runtime_upgrade_hint(root, eff_cfg)
    severity = "error" if mutating else "warning"
    if isinstance(raw_req, bool) or not isinstance(raw_req, (str, int, float)):
        return {
            "ok": False,
            "required": str(raw_req),
            "current": cur_str,
            "severity": severity,
            "upgrade_hint": hint,
            "message": f"Invalid min_cns_version {raw_req!r}; expected a quoted semver string (e.g. \"2.8.0\").",
        }
    req_is_unquoted = not isinstance(raw_req, str)
    req_str = str(raw_req).strip()
    try:
        req_tuple = parse_semver_tuple(req_str)
        cur_tuple = parse_semver_tuple(cur_str)
    except ValueError as exc:
        return {
            "ok": False,
            "required": req_str,
            "current": cur_str,
            "severity": severity,
            "upgrade_hint": hint,
            "message": f"Invalid min_cns_version {raw_req!r}: {exc}",
        }

    quote_note = " (quote min_cns_version as a string in YAML)" if req_is_unquoted else ""
    if cur_tuple >= req_tuple:
        if req_is_unquoted:
            return {
                "ok": True,
                "required": req_str,
                "current": cur_str,
                "severity": "warning",
                "upgrade_hint": None,
                "message": f"min_cns_version {raw_req!r} should be a quoted string (e.g. \"{req_str}\").",
            }
        return {
            "ok": True,
            "required": req_str,
            "current": cur_str,
            "severity": "ok",
            "upgrade_hint": None,
            "message": "",
        }
    return {
        "ok": False,
        "required": req_str,
        "current": cur_str,
        "severity": severity,
        "upgrade_hint": hint,
        "message": (
            f"Repository requires SwarmCNS >= {req_str}, but running {cur_str}{quote_note}. "
            f"Upgrade with: {hint}"
        ),
    }


def load_repo_config(path: Path | None = None, *, repo_root: Path | None = None) -> dict[str, Any]:
    """Load a specific repository's cns_repo_config.yaml (or legacy eos_repo_config.yaml) without mutating the global cache."""
    cand = path
    if cand is None and repo_root is not None:
        cand = resolve_repo_config_file(repo_root)
    if cand is None:
        env = get_env(CONFIG_ENV_VAR, LEGACY_CONFIG_ENV_VAR)
        if env:
            env_path = Path(env).expanduser().resolve()
            if env_path.is_file():
                cand = env_path
    if cand is None or not Path(cand).is_file():
        return {}
    try:
        with Path(cand).open(encoding="utf-8") as fh:
            loaded = yaml_safe_load(fh)
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def epic_id_re() -> re.Pattern[str]:
    cfg = load_config().get("epic_id") or {}
    pat = cfg.get("pattern") or r"^EPIC_\d+_[A-Z0-9]{3}$"
    return re.compile(pat)


CORE_STAGES: tuple[str, ...] = (
    "S1", "S2", "S3", "S4", "S5", "S6", "S7",
    "X", "Z", "D", "COND", "BUG", "INB", "KFL", "DEC", "PAP", "CRM", "IDE", "WCH", "NOT",
)
CORE_LEDGER_STAGES: frozenset[str] = frozenset({"PAP", "CRM", "IDE", "WCH", "NOT"})

# Canonical card front-matter keys that carry references to other cards, epics, specs or
# decisions. Shared by recall graph materialization (``cns_recall``) and the PRIV-06
# confidential-split scanner (``cns_privacy``) so a relation edge can never exist in one
# without being inspected by the other.
CARD_RELATION_METADATA_KEYS: tuple[str, ...] = (
    "moved_to",
    "moved_from",
    "promoted_from",
    "depends_on",
    "depends_on_repo",
    "inherited_from",
    "spec",
    "evidence",
    "related",
    "parent",
    "public_ref",
    "supersedes",
    "supports",
    "derives_from",
    "refutes",
    "contradicts",
    "governs",
    "superseded_by",
    "amends",
    "decisions",
    "blocks",
)
_STAGE_TOKEN_RE = re.compile(r"^[A-Z][A-Z0-9]{1,7}$")
CUSTOM_CARD_ID_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]{1,7}$")
RESERVED_CUSTOM_CARD_ID_PREFIXES: frozenset[str] = frozenset({"D", "OI", "EPIC", "MSG", "DEC", "X", "Z"})
_NUMERIC_STAGE_RESERVED_RE = re.compile(r"^S[1-9][0-9]*$")
_SAFE_CARD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
D_ID_RE = re.compile(r"^D-\d{8}-\d{2,}$")
_TYPED_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?$")

VALID_STREAM_SKEPTIC_POLICIES: tuple[str, ...] = ("inherit", "require", "skip_non_code", "skip")
NON_CODE_STANDING_STREAM_IDS: frozenset[str] = frozenset({
    "inbox", "crm", "notes", "ideas", "watchlist",
    "advisory", "marketing", "knowledge", "support", "community",
})
_STANDING_STREAM_KINDS: frozenset[str] = frozenset({
    "triage_inbox", "markdown_table", "markdown_dir", "knowledge_index",
})
_DELIVERY_EPIC_KINDS: frozenset[str] = frozenset({
    "epics_dir", "epics_list", "epic_stream", "cns_epics",
})
BUILTIN_STREAM_PREFIXES: dict[str, str] = {
    "inbox": "INB",
    "ideas": "IDE",
    "crm": "CRM",
    "watchlist": "WCH",
    "notes": "NOT",
    "bugs": "BUG",
}
_PRIVATE_STORAGE_PREFIXES: tuple[str, ...] = (
    ".cns-local/",
    ".eos-local/",
    "internal/private/",
    "internal/founder-private/",
)

V19_CARD_SCHEMA: dict[str, str] = {
    "supersedes": "list[str]",
    "supports": "list[str]",
    "derives_from": "list[str]",
    "refutes": "list[str]",
    "contradicts": "list[str]",
    "governs": "list[str]",
    "knowledge_kind": "str",
    "valid_until": "date",
    "ttl_days": "int",
    "depends_on_repo": "list[str]",
    "moved_from": "str",
    "inherited_from": "str",
    "schedule": "str",
    "depends_on_decision": "list[str]",
    "awaiting_decision": "str",
    "decision_domains": "list[str]",
    "source_visibility": "str",
    "triage_classification": "str",
    "ship_notify_pending": "bool",
    "promoted_from": "str",
    "public_ref": "str",
    "superseded_by": "list[str]",
    "enriched_at": "str",
    "enrichment_status": "str",
    "persona": "str",
    "ac_format": "str",
    "loop_contract": "dict",
    "methodology": "str",
    "team": "str",
    "housekeep_fingerprint": "str",
    "department": "str",
    "sender_email": "str",
    "reply_to": "str",
    "target_stream": "str",
    "route_id": "str",
    "routing_method": "str",
    "routing_gate_decision": "str",
    "routing_confidence": "float",
    "created_by_identity": "str",
    "resolution": "str",
    "resolution_note": "str",
    "reply_url": "str",
    "resolved_by": "str",
    "resolved_at": "str",
}
V19_CARD_OPTIONAL_KEYS: tuple[str, ...] = tuple(V19_CARD_SCHEMA.keys())

VALID_STREAM_ENRICHMENT_MODES: tuple[str, ...] = ("off", "local_links", "background_agent")


def validate_custom_card_id_prefix(prefix: Any) -> str:
    """Validate a custom card-ID prefix token against EOS syntax and reserved tokens."""
    if not isinstance(prefix, str):
        raise ValueError("Custom card_id_prefix must be a string")
    clean = prefix.strip()
    if not CUSTOM_CARD_ID_PREFIX_RE.fullmatch(clean):
        raise ValueError(
            f"Invalid card_id_prefix {clean!r}: must match {CUSTOM_CARD_ID_PREFIX_RE.pattern}"
        )
    if clean in RESERVED_CUSTOM_CARD_ID_PREFIXES or _NUMERIC_STAGE_RESERVED_RE.fullmatch(clean):
        raise ValueError(f"card_id_prefix {clean!r} is reserved")
    return clean


def is_safe_existing_card_id(
    card_id: Any,
    *,
    work_dir: Path | None = None,
    epic_root: Path | None = None,
    require_on_disk: bool = True,
) -> bool:
    """Return True when ``card_id`` is path-safe, not a ``D-*`` decision, and (optionally) exists in ``work_dir``."""
    if not isinstance(card_id, str):
        return False
    clean = card_id.strip()
    if not clean or "\x00" in clean or "/" in clean or "\\" in clean or ".." in clean:
        return False
    if not _SAFE_CARD_ID_RE.fullmatch(clean) or D_ID_RE.match(clean):
        return False
    target_work = work_dir
    if target_work is None and epic_root is not None:
        target_work = resolve_epic_meta_dir(epic_root) / "work"
    if target_work is not None:
        try:
            w_path = Path(target_work)
            if w_path.is_symlink():
                return False
            work_root = w_path.resolve()
            cand = w_path / f"{clean}.md"
            if cand.is_symlink():
                return False
            cand_res = cand.resolve()
            if not cand_res.is_relative_to(work_root):
                return False
            if require_on_disk and not cand_res.is_file():
                return False
        except OSError:
            return False
    return True


def _try_valid_prefix(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    try:
        return validate_custom_card_id_prefix(raw)
    except ValueError:
        return None


def _extract_prefixes_from_mapping(mapping: Any) -> list[str]:
    if not isinstance(mapping, dict):
        return []
    out: list[str] = []
    seen: set[str] = set()

    def _add(tok: Any) -> None:
        v = _try_valid_prefix(tok)
        if v and v not in seen:
            seen.add(v)
            out.append(v)

    _add(mapping.get("card_id_prefix"))
    raw_multi = mapping.get("card_id_prefixes")
    if isinstance(raw_multi, str):
        _add(raw_multi)
    elif isinstance(raw_multi, (list, tuple)):
        for item in raw_multi:
            _add(item)
    settings = mapping.get("settings")
    if isinstance(settings, dict):
        _add(settings.get("card_id_prefix"))
        smulti = settings.get("card_id_prefixes")
        if isinstance(smulti, (list, tuple)):
            for item in smulti:
                _add(item)
    return out


def _read_yaml_mapping_no_symlink(path: Path) -> dict[str, Any]:
    if not path.exists() or path.is_symlink() or not path.is_file():
        return {}
    try:
        with path.open(encoding="utf-8") as fh:
            loaded = yaml_safe_load(fh)
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def _read_epic_front_matter(epic_root: Path) -> dict[str, Any]:
    ep_md = resolve_epic_meta_dir(epic_root) / "EPIC.md"
    if not ep_md.exists() or ep_md.is_symlink() or not ep_md.is_file():
        return {}
    try:
        raw = ep_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            try:
                loaded = yaml_safe_load("\n".join(lines[1:idx]))
                return loaded if isinstance(loaded, dict) else {}
            except Exception:
                return {}
    return {}


def _stream_entry_is_private(entry: dict[str, Any], *, default_private: bool = False) -> bool:
    vis = str(entry.get("visibility") or "").strip().lower()
    if vis in ("private", "local_private"):
        return True
    if "private" in entry and entry["private"] is not None:
        return bool(entry["private"])
    return default_private


def _iter_local_stream_files(
    *,
    repo_root: Path | None = None,
    base_config_path: Path | None = None,
) -> list[Path]:
    paths: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path | None) -> None:
        if p is None:
            return
        try:
            rp = p.expanduser().resolve()
        except OSError:
            rp = p
        if rp not in seen:
            seen.add(rp)
            paths.append(p)

    if repo_root is not None:
        rr = Path(repo_root).expanduser().resolve()
        shared_cfg, local_file = resolve_streams_target_files(base_config_path=base_config_path, repo_root=rr)
        _add(local_streams_path(shared_cfg))
        _add(local_file)
        for tool_dir_name in ("cns", "eos"):
            for fname in ("cns_local_streams.yaml", "eos_local_streams.yaml"):
                _add(rr / tool_dir_name / fname)
        for local_dir_name in (".cns-local", ".eos-local"):
            for fname in ("cns_local_streams.yaml", "eos_local_streams.yaml"):
                _add(rr / local_dir_name / fname)
    elif base_config_path is not None:
        _add(local_streams_path(base_config_path))
    else:
        _add(local_streams_path(config_path()))
    return paths


def _is_private_epic_root(
    epic_root: Path,
    *,
    repo_root: Path | None = None,
) -> bool:
    try:
        ep_res = Path(epic_root).expanduser().resolve()
    except OSError:
        return True
    fm = _read_epic_front_matter(ep_res)
    if bool(fm.get("private")) or str(fm.get("visibility") or "").strip().lower() in ("private", "local_private"):
        return True
    norm_ep = ep_res.as_posix().lower()
    _is_pod_mount_path = (
        "/.cns-local/pods/" in norm_ep
        or "/.eos-local/pods/" in norm_ep
        or norm_ep.endswith("/.cns-local/pods")
        or norm_ep.endswith("/.eos-local/pods")
    )
    if (
        (not _is_pod_mount_path and ("/.cns-local/" in norm_ep or "/.eos-local/" in norm_ep))
        or "/internal/private/" in norm_ep
        or "/internal/founder-private/" in norm_ep
    ):
        return True
    if repo_root is not None:
        try:
            rr = Path(repo_root).expanduser().resolve()
            if ep_res.is_relative_to(rr):
                rel_ep = ep_res.relative_to(rr).as_posix().strip("/").lower()
                if not _is_pod_mount_path and any(
                    rel_ep == p.strip("/") or rel_ep.startswith(p) for p in _PRIVATE_STORAGE_PREFIXES
                ):
                    return True
                for lf in _iter_local_stream_files(repo_root=rr):
                    doc = _read_yaml_mapping_no_symlink(lf)
                    raw_s = doc.get("streams")
                    if not isinstance(raw_s, list):
                        continue
                    for item in raw_s:
                        if not isinstance(item, dict):
                            continue
                        if not _stream_entry_is_private(item, default_private=True):
                            continue
                        try:
                            rel_paths = _normalized_stream_rel_paths(item)
                        except SwarmCNSConfigError:
                            continue
                        for sp in rel_paths:
                            cand = (rr / sp).resolve()
                            if ep_res == cand or ep_res.is_relative_to(cand):
                                return True
        except OSError:
            pass
    return False


def stage_regex_fragment(extra_stages: tuple[str, ...] = ()) -> str:
    """Return the regex alternation fragment for core + optional module/custom stage prefixes."""
    base = [r"S[1-9][0-9]*", "X", "Z", "D", "COND", "BUG", "INB", "KFL", "DEC", "PAP", "CRM", "IDE", "WCH", "NOT"]
    seen = set(base) | set(CORE_STAGES)
    for st in extra_stages:
        clean = str(st or "").strip().upper()
        if clean and clean not in seen and _STAGE_TOKEN_RE.fullmatch(clean):
            seen.add(clean)
            base.append(re.escape(clean))
    return "|".join(base)


def custom_card_id_prefixes(
    *,
    repo_root: Path | None = None,
    config: dict[str, Any] | None = None,
    include_local: bool = False,
    epic_root: Path | None = None,
) -> tuple[str, ...]:
    """Collect validated declarative custom card-ID prefixes, partitioning private prefixes behind ``include_local``."""
    out: list[str] = []
    seen: set[str] = set()

    def _add_many(tokens: list[str]) -> None:
        for tok in tokens:
            if tok not in seen:
                seen.add(tok)
                out.append(tok)

    if config is not None:
        cfg = config if isinstance(config, dict) else {}
    elif repo_root is not None:
        cfg = load_repo_config(repo_root=repo_root)
    else:
        try:
            cfg = load_config()
        except SwarmCNSConfigError:
            cfg = {}

    # Collect private stream IDs from local streams so tracked stream_settings can never expose them on include_local=False
    local_private_sids: set[str] = set()
    local_docs: list[dict[str, Any]] = []
    if repo_root is not None or config is None:
        for lf in _iter_local_stream_files(repo_root=repo_root):
            doc = _read_yaml_mapping_no_symlink(lf)
            if not doc:
                continue
            local_docs.append(doc)
            raw_ls = doc.get("streams")
            if isinstance(raw_ls, list):
                for entry in raw_ls:
                    if isinstance(entry, dict) and _stream_entry_is_private(entry, default_private=True):
                        sid = str(entry.get("id") or "").strip()
                        if sid:
                            local_private_sids.add(sid)

    # 1. Tracked config prefixes (skip private streams unless include_local=True)
    _add_many(_extract_prefixes_from_mapping(cfg))
    raw_streams = cfg.get("streams")
    if isinstance(raw_streams, list):
        for entry in raw_streams:
            if not isinstance(entry, dict):
                continue
            is_priv = _stream_entry_is_private(entry, default_private=False)
            if is_priv and not include_local:
                sid = str(entry.get("id") or "").strip()
                if sid:
                    local_private_sids.add(sid)
                continue
            _add_many(_extract_prefixes_from_mapping(entry))

    raw_ss = cfg.get("stream_settings")
    if isinstance(raw_ss, dict):
        for sid_key, s_cfg in raw_ss.items():
            if not isinstance(s_cfg, dict):
                continue
            if str(sid_key) in local_private_sids and not include_local:
                continue
            _add_many(_extract_prefixes_from_mapping(s_cfg))

    # 2. Epic-local _eos/EPIC.md front matter (skip private epic when include_local=False)
    if epic_root is not None:
        if include_local or not _is_private_epic_root(epic_root, repo_root=repo_root):
            _add_many(_extract_prefixes_from_mapping(_read_epic_front_matter(epic_root)))

    # 3. Gitignored local streams & stream_settings (strictly gated on include_local=True)
    if include_local:
        for doc in local_docs:
            _add_many(_extract_prefixes_from_mapping(doc))
            raw_ls = doc.get("streams")
            if isinstance(raw_ls, list):
                for entry in raw_ls:
                    if isinstance(entry, dict):
                        _add_many(_extract_prefixes_from_mapping(entry))
            raw_lss = doc.get("stream_settings")
            if isinstance(raw_lss, dict):
                for s_cfg in raw_lss.values():
                    if isinstance(s_cfg, dict):
                        _add_many(_extract_prefixes_from_mapping(s_cfg))

    return tuple(out)


def private_exclusive_prefixes(
    *,
    repo_root: Path | None = None,
    config: dict[str, Any] | None = None,
) -> frozenset[str]:
    """Return custom prefixes exclusive to private/local streams (never declared in public/core/module stages)."""
    public_set = set(all_stages(repo_root=repo_root, config=config, include_local=False))
    all_set = set(all_stages(repo_root=repo_root, config=config, include_local=True))
    return frozenset(all_set - public_set)


def card_id_re(
    *,
    repo_root: Path | None = None,
    config: dict[str, Any] | None = None,
    include_modules: bool = True,
    include_local: bool = False,
    epic_root: Path | None = None,
) -> re.Pattern[str]:
    extra: list[str] = []
    if include_modules:
        try:
            extra.extend(module_extra_stages(repo_root=repo_root, config=config))
        except SwarmCNSConfigError:
            pass
    extra.extend(
        custom_card_id_prefixes(
            repo_root=repo_root,
            config=config,
            include_local=include_local,
            epic_root=epic_root,
        )
    )
    frag = stage_regex_fragment(tuple(extra))
    return re.compile(rf"^(?:{frag})-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$")


def moved_to_re(
    *,
    repo_root: Path | None = None,
    config: dict[str, Any] | None = None,
    include_modules: bool = True,
    include_local: bool = False,
    epic_root: Path | None = None,
) -> re.Pattern[str]:
    epic_part = r"EPIC_\d+_[A-Z0-9]{3}"
    extra: list[str] = []
    if include_modules:
        try:
            extra.extend(module_extra_stages(repo_root=repo_root, config=config))
        except SwarmCNSConfigError:
            pass
    extra.extend(
        custom_card_id_prefixes(
            repo_root=repo_root,
            config=config,
            include_local=include_local,
            epic_root=epic_root,
        )
    )
    frag = stage_regex_fragment(tuple(extra))
    card = rf"(?:{frag})-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*"
    return re.compile(rf"^({epic_part})/({card})$")


def card_id_ref_re(
    *,
    repo_root: Path | None = None,
    config: dict[str, Any] | None = None,
    include_modules: bool = True,
    include_local: bool = False,
    epic_root: Path | None = None,
) -> re.Pattern[str]:
    """Return compiled card-ID reference regex unioned with modules and custom prefixes."""
    extra: list[str] = []
    if include_modules:
        try:
            extra.extend(module_extra_stages(repo_root=repo_root, config=config))
        except SwarmCNSConfigError:
            pass
    extra.extend(
        custom_card_id_prefixes(
            repo_root=repo_root,
            config=config,
            include_local=include_local,
            epic_root=epic_root,
        )
    )
    frag = stage_regex_fragment(tuple(extra))
    return re.compile(rf"\b(?:(EPIC_\d+_[A-Z0-9]{{3}})/)?((?:{frag})-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\b")


DEFAULT_WORKTREE_PORT_START: int = 4100
DEFAULT_WORKTREE_PORT_SPAN: int = 10
MIN_WORKTREE_PORT: int = 1024
MAX_WORKTREE_PORT: int = 65535
MIN_WORKTREE_PORT_SPAN: int = 1
MAX_WORKTREE_PORT_SPAN: int = 1000


def _validate_worktree_port_fields(raw: dict[str, Any], prefix: str) -> list[str]:
    """Validate optional ``port_start`` and ``port_span`` keys inside a worktree(s) mapping."""
    errors: list[str] = []
    valid_start: int | None = None
    valid_span: int | None = None

    if "port_start" in raw and raw["port_start"] is not None:
        ps = raw["port_start"]
        if isinstance(ps, bool) or not isinstance(ps, int) or ps < MIN_WORKTREE_PORT or ps > MAX_WORKTREE_PORT:
            errors.append(
                f"{prefix}.port_start must be an integer in [{MIN_WORKTREE_PORT}, {MAX_WORKTREE_PORT}]"
            )
        else:
            valid_start = ps
    if "port_span" in raw and raw["port_span"] is not None:
        sp = raw["port_span"]
        if (
            isinstance(sp, bool)
            or not isinstance(sp, int)
            or sp < MIN_WORKTREE_PORT_SPAN
            or sp > MAX_WORKTREE_PORT_SPAN
        ):
            errors.append(
                f"{prefix}.port_span must be an integer in [{MIN_WORKTREE_PORT_SPAN}, {MAX_WORKTREE_PORT_SPAN}]"
            )
        else:
            valid_span = sp

    eff_start = valid_start if valid_start is not None else DEFAULT_WORKTREE_PORT_START
    eff_span = valid_span if valid_span is not None else DEFAULT_WORKTREE_PORT_SPAN
    if (valid_start is not None or valid_span is not None) and (eff_start + eff_span - 1 > MAX_WORKTREE_PORT):
        errors.append(
            f"{prefix} port range [{eff_start}, {eff_start + eff_span - 1}] exceeds {MAX_WORKTREE_PORT}"
        )
    return errors


def _apply_worktree_port_overrides(out: dict[str, Any], raw: dict[str, Any]) -> None:
    if "port_start" in raw and raw["port_start"] is not None and not isinstance(raw["port_start"], bool):
        try:
            ps = int(raw["port_start"])
            if MIN_WORKTREE_PORT <= ps <= MAX_WORKTREE_PORT:
                out["port_start"] = ps
        except (TypeError, ValueError):
            pass
    if "port_span" in raw and raw["port_span"] is not None and not isinstance(raw["port_span"], bool):
        try:
            sp = int(raw["port_span"])
            if MIN_WORKTREE_PORT_SPAN <= sp <= MAX_WORKTREE_PORT_SPAN:
                out["port_span"] = sp
        except (TypeError, ValueError):
            pass


def worktree_enabled() -> bool:
    wt = load_config().get("worktree") or {}
    return bool(wt.get("enabled", True))


def worktree_validate() -> bool:
    val = load_config().get("validate") or {}
    if not worktree_enabled():
        return False
    return bool(val.get("worktree_check", True))


def load_worktree_config(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse optional ``worktree:`` / ``worktrees:`` configuration blocks with safe defaults."""
    defaults: dict[str, Any] = {
        "enabled": True,
        "root": None,
        "branch_prefix": "eos",
        "default_target": None,
        "squash_merge_check": True,
        "max_worktrees": 40,
        "stale_dirty_hours": 24.0,
        "clone_mode": "standard",
        "seed_from": [],
        "allow_cow_fallback": True,
        "allocate_ports": False,
        "port_start": DEFAULT_WORKTREE_PORT_START,
        "port_span": DEFAULT_WORKTREE_PORT_SPAN,
    }
    if cfg is None:
        try:
            cfg = load_config()
        except SwarmCNSConfigError:
            cfg = {}
    if not isinstance(cfg, dict):
        return defaults
    raw = cfg.get("worktree")
    raw_plural = cfg.get("worktrees")
    out = dict(defaults)
    if isinstance(raw, dict) and raw:
        if "enabled" in raw and raw["enabled"] is not None:
            coerced = _coerce_opt_bool(raw["enabled"])
            if coerced is not None:
                out["enabled"] = coerced
        if "root" in raw and raw["root"] is not None:
            r_str = str(raw["root"]).strip()
            out["root"] = r_str or None
        if "branch_prefix" in raw and raw["branch_prefix"] is not None:
            bp = str(raw["branch_prefix"]).strip().strip("/")
            if bp:
                out["branch_prefix"] = bp
        if "default_target" in raw and raw["default_target"] is not None:
            dt = str(raw["default_target"]).strip()
            out["default_target"] = dt or None
        if "squash_merge_check" in raw and raw["squash_merge_check"] is not None:
            coerced_sq = _coerce_opt_bool(raw["squash_merge_check"])
            if coerced_sq is not None:
                out["squash_merge_check"] = coerced_sq
        if "max_worktrees" in raw and raw["max_worktrees"] is not None and not isinstance(raw["max_worktrees"], bool):
            try:
                mw = int(raw["max_worktrees"])
                if mw >= 1:
                    out["max_worktrees"] = mw
            except (TypeError, ValueError):
                pass
        if "stale_dirty_hours" in raw and raw["stale_dirty_hours"] is not None and not isinstance(raw["stale_dirty_hours"], bool):
            try:
                sdh = float(raw["stale_dirty_hours"])
                if sdh > 0:
                    out["stale_dirty_hours"] = sdh
            except (TypeError, ValueError):
                pass
        if "clone_mode" in raw and raw["clone_mode"] is not None:
            cm = str(raw["clone_mode"]).strip().lower()
            if cm in ("standard", "cow"):
                out["clone_mode"] = cm
        if "seed_from" in raw and isinstance(raw["seed_from"], (list, tuple)):
            out["seed_from"] = [str(p).strip() for p in raw["seed_from"] if str(p).strip()]
        if "allow_cow_fallback" in raw and raw["allow_cow_fallback"] is not None:
            coerced_fb = _coerce_opt_bool(raw["allow_cow_fallback"])
            if coerced_fb is not None:
                out["allow_cow_fallback"] = coerced_fb
        if "allocate_ports" in raw and raw["allocate_ports"] is not None:
            coerced_ap = _coerce_opt_bool(raw["allocate_ports"])
            if coerced_ap is not None:
                out["allocate_ports"] = coerced_ap
        _apply_worktree_port_overrides(out, raw)
    if isinstance(raw_plural, dict) and raw_plural:
        if "allocate_ports" in raw_plural and raw_plural["allocate_ports"] is not None:
            coerced_ap_p = _coerce_opt_bool(raw_plural["allocate_ports"])
            if coerced_ap_p is not None:
                out["allocate_ports"] = coerced_ap_p
        _apply_worktree_port_overrides(out, raw_plural)
    return out


def validate_worktrees_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``worktrees:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("worktrees")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["worktrees must be a mapping"]

    errors: list[str] = []
    known = {"port_start", "port_span", "max_race_slots", "allocate_ports"}
    unknown = sorted(k for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"worktrees has unknown key(s): {', '.join(str(k) for k in unknown)}")
    if "allocate_ports" in raw and raw["allocate_ports"] is not None and not isinstance(raw["allocate_ports"], bool):
        errors.append("worktrees.allocate_ports must be a boolean")
    errors.extend(_validate_worktree_port_fields(raw, "worktrees"))
    if "max_race_slots" in raw and raw["max_race_slots"] is not None:
        mrs = raw["max_race_slots"]
        if isinstance(mrs, bool) or not isinstance(mrs, int) or mrs < 1 or mrs > 64:
            errors.append("worktrees.max_race_slots must be an integer in [1, 64]")
    return errors


def validate_worktree_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``worktree:`` and ``worktrees:`` blocks in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    errors: list[str] = []
    raw = cfg.get("worktree")
    if raw is not None and raw != {}:
        if not isinstance(raw, dict):
            return ["worktree must be a mapping"]
        known = {
            "enabled",
            "root",
            "branch_prefix",
            "default_target",
            "squash_merge_check",
            "max_worktrees",
            "stale_dirty_hours",
            "clone_mode",
            "seed_from",
            "allow_cow_fallback",
            "allocate_ports",
            "port_start",
            "port_span",
        }
        unknown = sorted(k for k in raw if str(k) not in known)
        if unknown:
            errors.append(f"worktree has unknown key(s): {', '.join(str(k) for k in unknown)}")
        for bk in ("enabled", "squash_merge_check", "allow_cow_fallback", "allocate_ports"):
            if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
                errors.append(f"worktree.{bk} must be a boolean")
        if "clone_mode" in raw and raw["clone_mode"] is not None:
            cm = raw["clone_mode"]
            if not isinstance(cm, str) or cm.strip().lower() not in ("standard", "cow"):
                errors.append("worktree.clone_mode must be 'standard' or 'cow'")
        if "seed_from" in raw and raw["seed_from"] is not None:
            sf = raw["seed_from"]
            if not isinstance(sf, list) or not all(isinstance(item, str) for item in sf):
                errors.append("worktree.seed_from must be a list of strings")
            else:
                for item in sf:
                    s_item = item.strip()
                    if (
                        not s_item
                        or s_item.startswith(("/", "~", "-"))
                        or ".." in Path(s_item).parts
                        or any(ch in s_item for ch in ("*", "?", "[", "\x00"))
                    ):
                        errors.append(f"worktree.seed_from contains unsafe path: {item!r}")
        if "root" in raw and raw["root"] is not None:
            if not isinstance(raw["root"], str):
                errors.append("worktree.root must be a string or null")
            else:
                r_s = raw["root"].strip()
                if r_s.startswith("~") or ".." in Path(r_s).parts:
                    errors.append("worktree.root must not contain '..' or '~'")
        for sk in ("branch_prefix", "default_target"):
            if sk in raw and raw[sk] is not None and not isinstance(raw[sk], str):
                errors.append(f"worktree.{sk} must be a string or null")
        if "max_worktrees" in raw and raw["max_worktrees"] is not None:
            mv = raw["max_worktrees"]
            if isinstance(mv, bool) or not isinstance(mv, int) or mv < 1:
                errors.append("worktree.max_worktrees must be an integer >= 1")
        if "stale_dirty_hours" in raw and raw["stale_dirty_hours"] is not None:
            sv = raw["stale_dirty_hours"]
            if isinstance(sv, bool) or not isinstance(sv, (int, float)) or float(sv) <= 0:
                errors.append("worktree.stale_dirty_hours must be a positive number")
        errors.extend(_validate_worktree_port_fields(raw, "worktree"))
    errors.extend(validate_worktrees_config(cfg))
    return errors


def validate_ambient_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``ambient:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("ambient")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["ambient must be a mapping"]
    errors: list[str] = []
    known = {"resolved_conflict_ttl_hours"}
    unknown = sorted(k for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"ambient has unknown key(s): {', '.join(str(k) for k in unknown)}")
    if "resolved_conflict_ttl_hours" in raw and raw["resolved_conflict_ttl_hours"] is not None:
        rv = raw["resolved_conflict_ttl_hours"]
        if isinstance(rv, bool) or not isinstance(rv, (int, float)):
            errors.append("ambient.resolved_conflict_ttl_hours must be a finite non-negative number")
        else:
            rf = float(rv)
            if not math.isfinite(rf) or rf < 0.0:
                errors.append("ambient.resolved_conflict_ttl_hours must be a finite non-negative number")
    return errors


def require_signed_commits(cfg: dict[str, Any] | None = None) -> bool:
    """Return True when ``security.require_signed_commits`` is enabled (default False)."""
    if not isinstance(cfg, dict):
        return False
    sec = cfg.get("security")
    if not isinstance(sec, dict):
        return False
    val = sec.get("require_signed_commits")
    if val is None:
        return False
    coerced = _coerce_opt_bool(val)
    return bool(coerced) if coerced is not None else False


def validate_security_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``security:`` block in ``cns_repo_config.yaml``."""
    if cfg is None or not isinstance(cfg, dict):
        return []
    raw = cfg.get("security")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["security must be a mapping"]
    errors: list[str] = []
    if "require_signed_commits" in raw and raw["require_signed_commits"] is not None:
        if not isinstance(raw["require_signed_commits"], bool):
            errors.append("security.require_signed_commits must be a boolean")
    if "protected_paths" in raw and raw["protected_paths"] is not None:
        pp = raw["protected_paths"]
        if not isinstance(pp, list) or not all(isinstance(x, str) and x.strip() for x in pp):
            errors.append("security.protected_paths must be a list of non-empty strings")
    return errors


VALID_PUSH_POLICIES: tuple[str, ...] = ("no_push", "push_on_release", "push_on_complete")
DEFAULT_PUSH_POLICY: str = "no_push"
_PUSH_POLICY_RANK: dict[str, int] = {
    "no_push": 0,
    "push_on_release": 1,
    "push_on_complete": 2,
}
_PUSH_DENY_ALIASES: frozenset[str] = frozenset({"no_push", "deny", "disabled", "false", "0"})
_PUSH_ORCHESTRATOR_ROLES: frozenset[str] = frozenset({
    "orchestrator",
    "coordinator",
    "wave_orchestrator",
    "epic_orchestrator",
    "program_orchestrator",
    "leader",
})
_PUSH_LEAF_ROLES: frozenset[str] = frozenset({
    "worker",
    "leaf",
    "leaf_agent",
    "agent",
    "subagent",
    "mcp",
    "mcp_client",
})


def resolve_push_policy(
    cfg: dict[str, Any] | None = None,
    *,
    repo_root: Path | None = None,
    master_policy: dict[str, Any] | None = None,
) -> str:
    """Resolve effective 3-tier ``push_policy`` (``no_push`` | ``push_on_release`` | ``push_on_complete``).

    Applies monotonic clamping from optional ``master_policy`` (where
    ``no_push < push_on_release < push_on_complete``) and defaults to ``no_push``.
    """
    eff_cfg = cfg if isinstance(cfg, dict) else (load_repo_config(repo_root=repo_root) if repo_root is not None else {})
    raw = str(eff_cfg.get("push_policy") or DEFAULT_PUSH_POLICY).strip().lower()
    if not raw or raw in _PUSH_DENY_ALIASES:
        pol = "no_push"
    elif raw in VALID_PUSH_POLICIES:
        pol = raw
    else:
        pol = raw

    mp = master_policy if isinstance(master_policy, dict) else load_master_policy()
    if isinstance(mp, dict) and mp.get("push_policy") is not None:
        mp_raw = str(mp.get("push_policy") or "").strip().lower()
        if not mp_raw or mp_raw in _PUSH_DENY_ALIASES:
            mp_pol = "no_push"
        elif mp_raw in VALID_PUSH_POLICIES:
            mp_pol = mp_raw
        else:
            mp_pol = "no_push"
        if pol in _PUSH_POLICY_RANK and mp_pol in _PUSH_POLICY_RANK:
            if _PUSH_POLICY_RANK[mp_pol] < _PUSH_POLICY_RANK[pol]:
                pol = mp_pol
        elif mp_pol == "no_push":
            pol = "no_push"
    return pol


def push_policy_allows_autonomous_push(
    push_policy: Any,
    *,
    actor_role: str = "orchestrator",
    at_exit_gate: bool = True,
    allow_legacy_aliases: bool = False,
) -> bool:
    """Return True only when ``push_policy`` authorizes an autonomous remote push.

    - ``no_push`` and ``push_on_release`` strictly deny autonomous pushes.
    - ``push_on_complete`` is narrowed exclusively to an authorized epic/wave
      orchestrator at the exit gate (never leaf/worker agents or mid-wave edits).
    """
    raw = str(push_policy or DEFAULT_PUSH_POLICY).strip().lower()
    if not raw or raw in _PUSH_DENY_ALIASES or raw == "push_on_release":
        return False
    if raw == "push_on_complete":
        role = str(actor_role or "").strip().lower()
        if not role or role in _PUSH_LEAF_ROLES or role not in _PUSH_ORCHESTRATOR_ROLES:
            return False
        return bool(at_exit_gate)
    if allow_legacy_aliases and raw in ("allow", "pr_only"):
        return True
    return False


def validate_push_policy_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional top-level ``push_policy`` in ``cns_repo_config.yaml``."""
    if cfg is None or not isinstance(cfg, dict):
        return []
    if "push_policy" not in cfg or cfg["push_policy"] is None:
        return []
    raw = cfg["push_policy"]
    if not isinstance(raw, str) or raw.strip().lower() not in VALID_PUSH_POLICIES:
        return [
            f"push_policy {raw!r} is invalid (expected one of {', '.join(VALID_PUSH_POLICIES)})"
        ]
    return []


def strict_path_locks() -> bool:
    """Return True when overlapping ``owns_paths`` should hard-refuse even across separate worktrees."""
    cfg = load_config()
    if "strict_path_locks" in cfg:
        return bool(cfg.get("strict_path_locks"))
    coord = cfg.get("coordination") or {}
    if isinstance(coord, dict) and "strict_path_locks" in coord:
        return bool(coord.get("strict_path_locks"))
    return False


def board_config() -> dict[str, Any]:
    """Return optional cross-session board configuration mapping from ``cns_repo_config.yaml``."""
    raw = load_config().get("board")
    return dict(raw) if isinstance(raw, dict) else {}


def logical_epic_id(folder: Path) -> str | None:
    cfg = _load_epic_id_config()
    mapping = cfg.get("logical_id_map") or {}
    if folder.name in mapping:
        return str(mapping[folder.name])
    m = re.match(r"^(EPIC_\d+_[A-Z0-9]{3})", folder.name)
    if m:
        return m.group(1)
    if cfg.get("allow_lowercase_folder"):
        fp = cfg.get("folder_pattern") or r"^epic_(?P<num>\d+)_(?P<rest>.+)$"
        fm = re.match(fp, folder.name)
        if fm and mapping:
            return mapping.get(folder.name)
    return None


def folder_matches_epic_id(root: Path, epic_id: str) -> bool:
    if root.name == epic_id or root.name.startswith(epic_id + "_"):
        return True
    cfg = _load_epic_id_config()
    if not cfg.get("allow_lowercase_folder"):
        return False
    logical = logical_epic_id(root)
    return logical == epic_id


def epic_display_name(epic_root: Path) -> str:
    logical = logical_epic_id(epic_root)
    if logical:
        return logical
    m = re.match(r"^(EPIC_\d+_[A-Z0-9]{3})", epic_root.name)
    return m.group(1) if m else epic_root.name


def safety_footer() -> str:
    """The binding safety footer for agent briefs, read from footers/<brief.footer_template>.md.

    There is no default footer: a brief without the configured project rules
    must not be produced.
    """
    path_cfg = config_path()
    name = (load_config().get("brief") or {}).get("footer_template")
    if not isinstance(name, str) or not name.strip():
        raise SwarmCNSConfigError(
            f"{path_cfg} does not set brief.footer_template; set it to the name of a file in {FOOTERS_DIR} "
            f"without the .md suffix (for this repo: `brief: {{footer_template: portable}}`)"
        )
    footer = FOOTERS_DIR / f"{name.strip()}.md"
    if not footer.is_file():
        available = sorted(p.stem for p in FOOTERS_DIR.glob("*.md"))
        raise SwarmCNSConfigError(
            f"{path_cfg} sets brief.footer_template: {name!r}, but {footer} does not exist "
            f"(available: {', '.join(available) or 'none'})"
        )
    return footer.read_text(encoding="utf-8")


def map_legacy_status(raw: str) -> tuple[str, list[str]]:
    """Map epic 105 (and legacy) status strings to EOS status + tags."""
    cfg = load_config()
    ext = cfg.get("status_extensions") or {}
    text = raw.strip().upper()
    tags: list[str] = []
    if text in ("HELD", "PARKED", "CONDITIONAL"):
        key = text.lower()
        eos = ext.get(key, "deferred")
        tags.append(key)
        return eos, tags
    if text in ("PLANNED", "TODO"):
        return ext.get("planned", "todo"), tags
    if text in ("DONE", "COMPLETE"):
        return ext.get("done", "done"), tags
    if text in ("IN PROGRESS", "IN_PROGRESS"):
        return "in_progress", tags
    if text == "BLOCKED":
        return "blocked", tags
    return raw.lower() if raw else "todo", tags


BUILTIN_STREAM_IDS: frozenset[str] = frozenset({
    "inbox",
    "epics",
    "ideas",
    "crm",
    "watchlist",
    "notes",
    "advisory",
    "marketing",
    "knowledge",
})


def local_streams_path(base_config_path: Path | None = None) -> Path:
    """Return the optional gitignored local-streams YAML file beside the repo config."""
    cfg = base_config_path or config_path()
    cand_new = cfg.parent / "cns_local_streams.yaml"
    if cand_new.is_file():
        return cand_new
    cand_old = cfg.parent / "eos_local_streams.yaml"
    if cand_old.is_file():
        return cand_old
    return cand_new


def resolve_streams_target_files(
    *,
    base_config_path: Path | None = None,
    repo_root: Path | None = None,
) -> tuple[Path, Path]:
    """Return ``(shared_config_path, local_streams_path)`` for reading/writing stream configs."""
    resolved_root = repo_root.expanduser().resolve() if repo_root is not None else None
    if base_config_path is not None:
        cfg_file = Path(base_config_path).expanduser().resolve()
    elif resolved_root is not None:
        existing = resolve_repo_config_file(resolved_root)
        if existing is not None:
            cfg_file = existing
        elif (resolved_root / "cns").is_dir():
            cfg_file = resolved_root / "cns" / "cns_repo_config.yaml"
        elif (resolved_root / "eos").is_dir():
            cfg_file = resolved_root / "eos" / "cns_repo_config.yaml"
        else:
            cfg_file = resolved_root / "cns" / "cns_repo_config.yaml"
    else:
        cfg_file = config_path().resolve()

    if resolved_root is not None and (
        cfg_file.parent == resolved_root / "framework"
        or get_repo_runtime_mode(resolved_root) == "cli"
    ):
        local_dir = resolve_repo_state_dir(resolved_root, ".cns-local", ".eos-local")
        cand_new = local_dir / "cns_local_streams.yaml"
        cand_old = local_dir / "eos_local_streams.yaml"
        local_file = cand_old if (not cand_new.is_file() and cand_old.is_file()) else cand_new
    else:
        local_file = local_streams_path(cfg_file)
    return cfg_file, local_file


def _normalized_stream_rel_paths(entry: dict[str, Any]) -> list[str]:
    raw_cands: list[str] = []
    if entry.get("path"):
        raw_cands.append(str(entry["path"]))
    raw_paths = entry.get("paths")
    if isinstance(raw_paths, (list, tuple)):
        for p in raw_paths:
            if p:
                raw_cands.append(str(p))
    out: list[str] = []
    seen: set[str] = set()
    for cand in raw_cands:
        norm = cand.strip().replace("\\", "/")
        if "\x00" in norm or norm.startswith("/"):
            raise SwarmCNSConfigError(f"Unsafe stream path {cand!r}: must be repo-relative without null bytes")
        while norm.startswith("./"):
            norm = norm[2:]
        norm = re.sub(r"/+", "/", norm).strip("/")
        if not norm:
            continue
        parts = norm.split("/")
        if any(seg in ("", ".", "..") for seg in parts):
            raise SwarmCNSConfigError(f"Unsafe stream path {cand!r}: '.' and '..' path segments are forbidden")
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _infer_stream_kind(stream_or_id: str | dict[str, Any]) -> str:
    if isinstance(stream_or_id, dict):
        explicit = str(stream_or_id.get("stream_kind") or "").strip().lower()
        if explicit in ("delivery_epic", "standing_stream"):
            return explicit
        kind = str(stream_or_id.get("kind") or "epics_dir").strip().lower()
        sid = str(stream_or_id.get("id") or "").strip().lower()
        cat = str(stream_or_id.get("category") or "").strip().lower()
        if kind in _STANDING_STREAM_KINDS:
            return "standing_stream"
        if cat in NON_CODE_STANDING_STREAM_IDS or sid in NON_CODE_STANDING_STREAM_IDS or sid == "bugs":
            return "standing_stream"
        return "delivery_epic"
    sid = str(stream_or_id or "").strip().lower()
    if sid in NON_CODE_STANDING_STREAM_IDS or sid == "bugs":
        return "standing_stream"
    return "delivery_epic"


def _paths_overlap_rel(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def load_streams_config(
    *,
    base_config_path: Path | None = None,
    extra_config_path: Path | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Load stream & site configuration, merging optional gitignored local streams.

    Returns a dict with ``streams`` (list of stream dicts), ``site`` (dict),
    and ``auto_discover`` (bool | None). Missing optional local-streams files are
    ignored cleanly; malformed YAML or local-stream shadowing of shared/built-in
    IDs or ``delivery_epic`` paths raises ``SwarmCNSConfigError``.
    """
    resolved_root = repo_root.expanduser().resolve() if repo_root is not None else None
    if base_config_path is not None:
        cfg_file = base_config_path
        if resolved_root is not None and cfg_file.resolve().parent == resolved_root / "framework":
            _ldir = resolve_repo_state_dir(resolved_root, ".cns-local", ".eos-local")
            _lnew = _ldir / "cns_local_streams.yaml"
            _lold = _ldir / "eos_local_streams.yaml"
            local_file = _lold if (not _lnew.is_file() and _lold.is_file()) else _lnew
        else:
            local_file = local_streams_path(cfg_file)
    elif resolved_root is not None:
        existing_cfg = resolve_repo_config_file(resolved_root)
        default_cfg = config_path().resolve()
        if existing_cfg is not None:
            cfg_file = existing_cfg
        elif get_env(CONFIG_ENV_VAR, LEGACY_CONFIG_ENV_VAR) or default_cfg.is_relative_to(resolved_root):
            cfg_file = default_cfg
        else:
            # Target repo has no cns_repo_config.yaml; never borrow a foreign repo's config.
            cfg_file = resolved_root / "cns" / "cns_repo_config.yaml"
        if cfg_file.resolve().parent == resolved_root / "framework":
            _ldir = resolve_repo_state_dir(resolved_root, ".cns-local", ".eos-local")
            _lnew = _ldir / "cns_local_streams.yaml"
            _lold = _ldir / "eos_local_streams.yaml"
            local_file = _lold if (not _lnew.is_file() and _lold.is_file()) else _lnew
        else:
            local_file = local_streams_path(cfg_file)
    else:
        cfg_file = config_path()
        local_file = local_streams_path(cfg_file)
    if cfg_file.is_file():
        with cfg_file.open(encoding="utf-8") as fh:
            primary = yaml_safe_load(fh) or {}
        if not isinstance(primary, dict):
            raise SwarmCNSConfigError(f"EOS repo config {cfg_file} must be a YAML mapping")
    else:
        primary = {}

    streams: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    primary_ids: set[str] = set()
    primary_delivery_paths: list[str] = []
    raw_primary_streams_pre = primary.get("streams")
    has_primary_non_custom_pre = (
        any(isinstance(s, dict) and not bool(s.get("custom")) for s in raw_primary_streams_pre)
        if isinstance(raw_primary_streams_pre, list)
        else False
    )
    primary_site_pre = dict(primary.get("site") or {}) if isinstance(primary.get("site"), dict) else {}
    primary_auto_discover = primary_site_pre.get("auto_discover")
    default_discovery_applies = (
        primary_auto_discover is True
        or (primary_auto_discover is not False and not has_primary_non_custom_pre)
    )

    def _merge_stream_list(raw_streams: Any, *, source_label: str, default_private: bool, is_local_file: bool = False) -> None:
        if raw_streams is None:
            return
        if not isinstance(raw_streams, list):
            raise SwarmCNSConfigError(f"{source_label}: 'streams' must be a YAML list")
        for idx, entry in enumerate(raw_streams):
            if not isinstance(entry, dict):
                raise SwarmCNSConfigError(f"{source_label}: streams[{idx}] must be a mapping")
            item = dict(entry)
            if "private" not in item and default_private:
                item["private"] = True
            sid = str(item.get("id") or "").strip()
            if is_local_file:
                if sid.lower() in ("epics", "bugs") or (sid and sid in primary_ids):
                    raise SwarmCNSConfigError(
                        f"{source_label}: local stream {sid!r} cannot shadow built-in or shared stream ID"
                    )
                for lp in _normalized_stream_rel_paths(item):
                    lp_low = lp.lower()
                    if lp_low == "specs" or (default_discovery_applies and _paths_overlap_rel(lp_low, "specs")):
                        raise SwarmCNSConfigError(
                            f"{source_label}: local stream {sid or idx!r} path {lp!r} overlaps default delivery_epic root 'specs'"
                        )
                    for dp in primary_delivery_paths:
                        if _paths_overlap_rel(lp_low, dp.lower()):
                            raise SwarmCNSConfigError(
                                f"{source_label}: local stream {sid or idx!r} path {lp!r} overlaps tracked delivery_epic path {dp!r}"
                            )
            if sid and sid in seen_ids:
                streams[:] = [s for s in streams if str(s.get("id") or "").strip() != sid]
            if sid:
                seen_ids.add(sid)
                if not is_local_file:
                    primary_ids.add(sid)
            if not is_local_file and _infer_stream_kind(item) == "delivery_epic":
                for dp in _normalized_stream_rel_paths(item):
                    if dp not in primary_delivery_paths:
                        primary_delivery_paths.append(dp)
            streams.append(item)

    _merge_stream_list(primary.get("streams"), source_label=str(cfg_file), default_private=False, is_local_file=False)

    site_cfg = dict(primary.get("site") or {}) if isinstance(primary.get("site"), dict) else {}
    auto_discover = site_cfg.get("auto_discover")

    sidecar_local = local_streams_path(cfg_file)
    opt_sources: list[tuple[Path | None, bool]] = []
    seen_local_paths: set[Path] = set()
    local_cands: list[Path | None] = [sidecar_local, local_file]
    if resolved_root is not None:
        local_cands.append(resolved_root / ".cns-local" / "cns_local_streams.yaml")
        local_cands.append(resolved_root / ".cns-local" / "eos_local_streams.yaml")
        local_cands.append(resolved_root / ".eos-local" / "cns_local_streams.yaml")
        local_cands.append(resolved_root / ".eos-local" / "eos_local_streams.yaml")
    for cand_lp in local_cands:
        if cand_lp is None:
            continue
        try:
            res_lp = cand_lp.expanduser().resolve()
        except OSError:
            res_lp = cand_lp
        if res_lp not in seen_local_paths:
            seen_local_paths.add(res_lp)
            opt_sources.append((cand_lp, True))
    opt_sources.append((extra_config_path, False))
    for opt_path, default_priv in opt_sources:
        if opt_path is None or not opt_path.is_file():
            continue
        with opt_path.open(encoding="utf-8") as fh:
            extra = yaml_safe_load(fh) or {}
        if not isinstance(extra, dict):
            raise SwarmCNSConfigError(f"EOS streams config {opt_path} must be a YAML mapping")
        _merge_stream_list(
            extra.get("streams"),
            source_label=str(opt_path),
            default_private=default_priv,
            is_local_file=default_priv,
        )
        if isinstance(extra.get("site"), dict):
            site_cfg.update(extra["site"])
            if "auto_discover" in extra["site"]:
                auto_discover = extra["site"]["auto_discover"]

    fallback_repo_id = resolved_root.name if resolved_root is not None else cfg_file.parent.parent.name
    board_cfg = dict(primary.get("board") or {}) if isinstance(primary.get("board"), dict) else {}
    raw_primary_streams = primary.get("streams")
    has_primary_non_custom = (
        any(isinstance(s, dict) and not bool(s.get("custom")) for s in raw_primary_streams)
        if isinstance(raw_primary_streams, list)
        else False
    )
    return {
        "repo_id": str(primary.get("repo_id") or fallback_repo_id),
        "approval_authority": str(primary.get("approval_authority") or "Project Owner"),
        "streams": streams,
        "has_primary_streams": has_primary_non_custom,
        "site": site_cfg,
        "auto_discover": auto_discover,
        "board": board_cfg,
    }


def _apply_stream_settings_layer(dst: dict[str, Any], raw_layer: Any) -> None:
    if not isinstance(raw_layer, dict):
        return
    for k, v in raw_layer.items():
        key = "skeptic_policy" if str(k) == "skeptic" else str(k)
        if v is None and key != "card_id_prefix":
            continue
        if key == "enrichment" and isinstance(v, dict) and isinstance(dst.get("enrichment"), dict):
            merged_enr = dict(dst["enrichment"])
            merged_enr.update(v)
            dst["enrichment"] = merged_enr
        else:
            dst[key] = v


def evaluate_card_enrichment_policy(
    stream_settings: Mapping[str, Any] | None,
    *,
    created_by: str = "owner",
    stage: str = "",
    entity_type: str = "",
    external_refs: Sequence[str] = (),
    spec: Sequence[str] = (),
    enriched_at: str | None = None,
    enrichment_status: str | None = None,
    force_enrich: bool = False,
    no_enrich: bool = False,
) -> dict[str, Any]:
    """Deterministically decide whether a card should receive optional background enrichment.

    100% pure-Python offline policy evaluator. Defaults to ``mode="off"`` so quick drops
    never surprise-burn LLM tokens unless opted in via ``stream_settings.<stream>.enrichment``
    or ``force_enrich=True``. Strictly idempotent: skips when ``enriched_at`` is set,
    ``enrichment_status`` is ``done``/``complete``/``skipped``, or a ``spec`` teardown already exists.
    """
    raw_enr = (
        stream_settings.get("enrichment")
        if isinstance(stream_settings, dict) and isinstance(stream_settings.get("enrichment"), dict)
        else {}
    )
    mode = str(raw_enr.get("mode") or "off").strip().lower()
    if mode not in VALID_STREAM_ENRICHMENT_MODES:
        mode = "off"

    opt_persona = str(raw_enr.get("persona") or "").strip() or None
    opt_ac_format = str(raw_enr.get("ac_format") or "").strip().lower() or None

    def _with_enrichment_hints(payload: dict[str, Any]) -> dict[str, Any]:
        if opt_persona is not None:
            payload["persona"] = opt_persona
        if opt_ac_format is not None:
            payload["ac_format"] = opt_ac_format
        return payload

    clean_status = str(enrichment_status or "").strip().lower()
    skip_if_spec = bool(raw_enr.get("skip_if_spec_exists", True))
    already_enriched = bool(
        (isinstance(enriched_at, str) and enriched_at.strip())
        or clean_status in {"done", "complete", "completed", "skipped"}
        or (skip_if_spec and any(str(s).strip() for s in (spec or ())))
    )

    if no_enrich:
        return _with_enrichment_hints({
            "mode": mode,
            "enrichment_needed": False,
            "already_enriched": already_enriched,
            "reason": "disabled_by_flag",
            "steps": [],
        })

    if mode == "off" and not force_enrich:
        return _with_enrichment_hints({
            "mode": "off",
            "enrichment_needed": False,
            "already_enriched": already_enriched,
            "reason": "policy_off",
            "steps": [],
        })

    if already_enriched and not force_enrich:
        return _with_enrichment_hints({
            "mode": mode,
            "enrichment_needed": False,
            "already_enriched": True,
            "reason": "already_enriched",
            "steps": [],
        })

    eff_mode = mode if mode != "off" else "local_links"
    clean_creator = str(created_by or "owner").strip().lower()
    creator_bucket = "agent" if clean_creator == "agent" else "user"
    raw_creators = raw_enr.get("trigger_for_creators")
    if isinstance(raw_creators, (list, tuple)) and raw_creators and not force_enrich:
        allowed_creators = {str(c).strip().lower() for c in raw_creators if str(c).strip()}
        if clean_creator not in allowed_creators and creator_bucket not in allowed_creators:
            return _with_enrichment_hints({
                "mode": eff_mode,
                "enrichment_needed": False,
                "already_enriched": already_enriched,
                "reason": f"creator_{clean_creator}_excluded",
                "steps": [],
            })

    raw_stages = raw_enr.get("trigger_for_stages")
    if isinstance(raw_stages, (list, tuple)) and raw_stages and not force_enrich:
        allowed_stages = {str(s).strip().upper() for s in raw_stages if str(s).strip()}
        if str(stage or "").strip().upper() not in allowed_stages:
            return _with_enrichment_hints({
                "mode": eff_mode,
                "enrichment_needed": False,
                "already_enriched": already_enriched,
                "reason": f"stage_{stage or 'none'}_excluded",
                "steps": [],
            })

    raw_types = raw_enr.get("trigger_for_entity_types")
    if isinstance(raw_types, (list, tuple)) and raw_types and not force_enrich:
        allowed_types = {str(t).strip().lower() for t in raw_types if str(t).strip()}
        if str(entity_type or "").strip().lower() not in allowed_types:
            return _with_enrichment_hints({
                "mode": eff_mode,
                "enrichment_needed": False,
                "already_enriched": already_enriched,
                "reason": f"entity_type_{entity_type or 'none'}_excluded",
                "steps": [],
            })

    raw_steps = raw_enr.get("steps")
    if isinstance(raw_steps, (list, tuple)) and raw_steps:
        steps = [str(s).strip() for s in raw_steps if str(s).strip()]
    elif eff_mode == "local_links":
        steps = ["local_related_links"]
    else:
        has_url = any(str(u).strip().lower().startswith(("http://", "https://")) for u in (external_refs or ()))
        steps = ["local_related_links", "web_research_teardown" if has_url else "background_scope_enrich"]

    return _with_enrichment_hints({
        "mode": eff_mode,
        "enrichment_needed": True,
        "already_enriched": already_enriched,
        "reason": "forced_by_flag" if force_enrich else "matched_stream_enrichment_policy",
        "steps": steps,
    })


def resolve_stream_settings(
    stream_or_id: str | dict[str, Any],
    *,
    repo_root: Path | None = None,
    base_config_path: Path | None = None,
    extra_config_path: Path | None = None,
    primary_doc: dict[str, Any] | None = None,
    local_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve 4-layer stream settings (``_defaults`` -> ``by_kind`` -> inline -> ``stream_settings[id]``)."""
    resolved_root = repo_root.expanduser().resolve() if repo_root is not None else None
    stream_obj: dict[str, Any] = dict(stream_or_id) if isinstance(stream_or_id, dict) else {}
    sid = str(stream_obj.get("id") or (stream_or_id if isinstance(stream_or_id, str) else "")).strip()

    if primary_doc is None or local_doc is None:
        shared_cfg, local_cfg = resolve_streams_target_files(
            base_config_path=base_config_path,
            repo_root=resolved_root,
        )
        if primary_doc is None:
            primary_doc = _read_yaml_mapping_no_symlink(shared_cfg)
        if local_doc is None:
            merged_local: dict[str, Any] = {}
            for lf in _iter_local_stream_files(repo_root=resolved_root, base_config_path=base_config_path):
                if lf.resolve() == shared_cfg.resolve():
                    continue
                d = _read_yaml_mapping_no_symlink(lf)
                if not d:
                    continue
                if isinstance(d.get("streams"), list):
                    merged_local.setdefault("streams", []).extend(d["streams"])
                if isinstance(d.get("stream_settings"), dict):
                    lss = merged_local.setdefault("stream_settings", {})
                    for lk, lv in d["stream_settings"].items():
                        if isinstance(lv, dict):
                            cur = dict(lss.get(lk) or {}) if isinstance(lss.get(lk), dict) else {}
                            cur.update(lv)
                            lss[lk] = cur
            if local_cfg.is_file() and not merged_local:
                merged_local = _read_yaml_mapping_no_symlink(local_cfg)
            local_doc = merged_local

    if not stream_obj and sid:
        for src in (local_doc.get("streams"), primary_doc.get("streams")):
            if isinstance(src, list):
                for item in src:
                    if isinstance(item, dict) and str(item.get("id") or "").strip() == sid:
                        stream_obj = dict(item)
                        break
            if stream_obj:
                break

    in_local_streams = False
    if sid and isinstance(local_doc.get("streams"), list):
        in_local_streams = any(
            isinstance(item, dict) and str(item.get("id") or "").strip() == sid
            for item in local_doc["streams"]
        )
    is_private = _stream_entry_is_private(stream_obj, default_private=in_local_streams)
    stream_kind = _infer_stream_kind(stream_obj if stream_obj else sid)
    raw_kind = str(stream_obj.get("kind") or "").strip().lower()
    is_inbox = (sid.lower() == "inbox" or raw_kind == "triage_inbox")

    # Built-in base defaults
    resolved: dict[str, Any] = {
        "card_id_prefix": BUILTIN_STREAM_PREFIXES.get(sid.lower()),
        "skeptic_policy": "skip_non_code" if (stream_kind == "standing_stream" and sid.lower() != "bugs") else "inherit",
        "human_fast_trash": True if is_inbox else False,
        "auto_dispatch": False if is_inbox else True,
    }

    p_ss = primary_doc.get("stream_settings") if isinstance(primary_doc.get("stream_settings"), dict) else {}
    l_ss = local_doc.get("stream_settings") if isinstance(local_doc.get("stream_settings"), dict) else {}

    # Layer 1: _defaults
    _apply_stream_settings_layer(resolved, p_ss.get("_defaults"))
    if is_private:
        _apply_stream_settings_layer(resolved, l_ss.get("_defaults"))

    # Layer 2: by_kind[delivery_epic | standing_stream]
    p_bk = p_ss.get("by_kind") if isinstance(p_ss.get("by_kind"), dict) else {}
    _apply_stream_settings_layer(resolved, p_bk.get(stream_kind))
    if is_private:
        l_bk = l_ss.get("by_kind") if isinstance(l_ss.get("by_kind"), dict) else {}
        _apply_stream_layer = l_bk.get(stream_kind)
        _apply_stream_settings_layer(resolved, _apply_stream_layer)

    # Layer 3: inline stream fields + stream.settings
    if stream_obj:
        if stream_obj.get("card_id_prefix") is not None:
            resolved["card_id_prefix"] = stream_obj.get("card_id_prefix")
        if "auto_dispatch" in stream_obj and stream_obj["auto_dispatch"] is not None:
            resolved["auto_dispatch"] = bool(stream_obj["auto_dispatch"])
        if "human_fast_trash" in stream_obj and stream_obj["human_fast_trash"] is not None:
            resolved["human_fast_trash"] = bool(stream_obj["human_fast_trash"])
        if stream_obj.get("skeptic_policy") is not None:
            resolved["skeptic_policy"] = stream_obj.get("skeptic_policy")
        elif stream_obj.get("skeptic") is not None:
            resolved["skeptic_policy"] = stream_obj.get("skeptic")
        _apply_stream_settings_layer(resolved, stream_obj.get("settings"))

    # Layer 4: stream_settings[stream_id] (private streams strictly read from local_doc)
    if sid:
        if is_private:
            _apply_stream_settings_layer(resolved, l_ss.get(sid))
        else:
            _apply_stream_settings_layer(resolved, p_ss.get(sid))

    # Normalize & enforce invariants
    raw_prefix = resolved.get("card_id_prefix")
    if isinstance(raw_prefix, str) and raw_prefix.strip():
        resolved["card_id_prefix"] = _try_valid_prefix(raw_prefix)
    else:
        resolved["card_id_prefix"] = None

    raw_sk = str(resolved.get("skeptic_policy") or "").strip().lower()
    if raw_sk not in VALID_STREAM_SKEPTIC_POLICIES:
        raw_sk = "skip_non_code" if (stream_kind == "standing_stream" and sid.lower() != "bugs") else "inherit"
    resolved["skeptic_policy"] = raw_sk
    resolved["human_fast_trash"] = bool(resolved.get("human_fast_trash", False))
    resolved["auto_dispatch"] = False if is_inbox else bool(resolved.get("auto_dispatch", True))
    resolved["stream_id"] = sid
    resolved["stream_kind"] = stream_kind
    resolved["private"] = is_private
    resolved["source_scope"] = "local_private" if is_private else "tracked"
    return resolved


def load_all_stream_settings(
    *,
    repo_root: Path | None = None,
    base_config_path: Path | None = None,
    extra_config_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Resolve 4-layer settings for every configured stream (plus synthetic inbox)."""
    scfg = load_streams_config(
        base_config_path=base_config_path,
        extra_config_path=extra_config_path,
        repo_root=repo_root,
    )
    out: dict[str, dict[str, Any]] = {}
    for entry in scfg.get("streams") or []:
        if not isinstance(entry, dict):
            continue
        sid = str(entry.get("id") or "").strip()
        if sid:
            out[sid] = resolve_stream_settings(
                entry,
                repo_root=repo_root,
                base_config_path=base_config_path,
                extra_config_path=extra_config_path,
            )
    if "inbox" not in out:
        out["inbox"] = resolve_stream_settings(
            {"id": "inbox", "kind": "triage_inbox", "private": True},
            repo_root=repo_root,
            base_config_path=base_config_path,
            extra_config_path=extra_config_path,
        )
    return out


_REPO_CONFIG_WRITE_LOCK = threading.Lock()


@contextmanager
def repo_config_write_guard(repo_root: Path | str) -> Iterator[None]:
    """Serialize repo-config read-modify-write across threads and processes via flock."""
    with _REPO_CONFIG_WRITE_LOCK:
        state_dir = resolve_repo_state_dir(repo_root, ".cns-local", ".eos-local")
        state_dir.mkdir(parents=True, exist_ok=True)
        lock_path = state_dir / "repo_config.lock"
        fd: int | None = None
        _fcntl_mod: Any = None
        try:
            import fcntl as _fcntl_mod  # noqa: PLC0415
        except ImportError:
            _fcntl_mod = None
        if _fcntl_mod is not None:
            flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(str(lock_path), flags, 0o600)
            try:
                _fcntl_mod.flock(fd, _fcntl_mod.LOCK_EX)
            except Exception:
                os.close(fd)
                raise
        try:
            yield
        finally:
            if fd is not None:
                try:
                    if _fcntl_mod is not None:
                        _fcntl_mod.flock(fd, _fcntl_mod.LOCK_UN)
                except OSError:
                    pass
                try:
                    os.close(fd)
                except OSError:
                    pass


def _atomic_write_yaml_mapping(path: Path, data: dict[str, Any], *, mode: int | None = None) -> None:
    if path.is_symlink():
        raise SwarmCNSConfigError(f"Refusing symlinked stream config at {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    dumped = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    try:
        try:
            from _atomic import atomic_write_text  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover
            from ._atomic import atomic_write_text  # type: ignore[no-redef]
        atomic_write_text(path, dumped, mode=mode if mode is not None else 0o644)
    except ImportError:  # pragma: no cover
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        tmp_path.write_text(dumped, encoding="utf-8")
        if mode is not None and os.name != "nt":
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)


def save_stream_settings(
    repo_root: Path | str,
    stream_id: str,
    updates: dict[str, Any],
    *,
    base_config_path: Path | None = None,
    extra_config_path: Path | None = None,
    is_private: bool | None = None,
) -> dict[str, Any]:
    """Validate and persist per-stream settings to tracked or private local YAML config."""
    clean_sid = str(stream_id or "").strip()
    if not clean_sid or clean_sid in ("_defaults", "by_kind"):
        raise ValueError(f"Invalid stream_id {stream_id!r}")
    if not isinstance(updates, dict):
        raise ValueError("updates must be a mapping")

    rr = Path(repo_root).expanduser().resolve()
    shared_cfg, local_cfg = resolve_streams_target_files(base_config_path=base_config_path, repo_root=rr)
    dot_local_dir = resolve_repo_state_dir(rr, ".cns-local", ".eos-local")
    dot_local_cfg = dot_local_dir / "cns_local_streams.yaml"
    primary_doc = _read_yaml_mapping_no_symlink(shared_cfg)
    local_file_candidates: list[Path] = []
    for cand in (
        dot_local_cfg,
        dot_local_dir / "eos_local_streams.yaml",
        local_cfg,
        rr / ".eos-local" / "cns_local_streams.yaml",
        rr / ".eos-local" / "eos_local_streams.yaml",
    ):
        if cand.resolve() not in {c.resolve() for c in local_file_candidates}:
            local_file_candidates.append(cand)

    stream_entry: dict[str, Any] = {}
    found_in_local = False
    found_in_primary = False
    matched_local_path: Path | None = None
    for lf_cand in local_file_candidates:
        ldoc_cand = _read_yaml_mapping_no_symlink(lf_cand)
        for s in (ldoc_cand.get("streams") or []):
            if isinstance(s, dict) and str(s.get("id") or "").strip() == clean_sid:
                stream_entry = dict(s)
                found_in_local = True
                matched_local_path = lf_cand
                break
        if found_in_local:
            break
    if not found_in_local:
        for lf_cand in local_file_candidates:
            ldoc_cand = _read_yaml_mapping_no_symlink(lf_cand)
            lss_cand = ldoc_cand.get("stream_settings")
            if isinstance(lss_cand, dict) and clean_sid in lss_cand:
                matched_local_path = lf_cand
                break
    if not found_in_local:
        for s in (primary_doc.get("streams") or []):
            if isinstance(s, dict) and str(s.get("id") or "").strip() == clean_sid:
                stream_entry = dict(s)
                found_in_primary = True
                break
    target_local_path = matched_local_path or dot_local_cfg
    local_doc = _read_yaml_mapping_no_symlink(target_local_path)

    if found_in_local:
        target_private = _stream_entry_is_private(stream_entry, default_private=True)
    elif found_in_primary:
        target_private = _stream_entry_is_private(stream_entry, default_private=False)
        if target_private:
            raise SwarmCNSConfigError(
                f"Private stream {clean_sid!r} cannot store settings in tracked {shared_cfg.name}"
            )
    elif is_private is not None:
        target_private = bool(is_private)
    else:
        target_private = (clean_sid.lower() == "inbox")

    if is_private is True and found_in_primary and not target_private:
        raise SwarmCNSConfigError(f"Stream {clean_sid!r} is tracked and cannot be forced private")
    if is_private is False and target_private:
        raise SwarmCNSConfigError(f"Private stream {clean_sid!r} cannot be routed to tracked cns_repo_config.yaml")

    norm_updates: dict[str, Any] = {}
    is_inbox = (clean_sid.lower() == "inbox" or str(stream_entry.get("kind") or "").strip().lower() == "triage_inbox")
    for k, v in updates.items():
        key = "skeptic_policy" if str(k) == "skeptic" else str(k)
        if key == "card_id_prefix":
            if v is None or (isinstance(v, str) and not v.strip()):
                norm_updates[key] = None
            else:
                norm_updates[key] = validate_custom_card_id_prefix(v)
        elif key == "skeptic_policy":
            sk = str(v or "").strip().lower()
            if sk not in VALID_STREAM_SKEPTIC_POLICIES:
                raise ValueError(
                    f"Invalid skeptic_policy {v!r}; expected one of {', '.join(VALID_STREAM_SKEPTIC_POLICIES)}"
                )
            norm_updates[key] = sk
        elif key == "human_fast_trash":
            if not isinstance(v, bool):
                raise ValueError("human_fast_trash must be a boolean")
            norm_updates[key] = v
        elif key == "auto_dispatch":
            if not isinstance(v, bool):
                raise ValueError("auto_dispatch must be a boolean")
            if is_inbox and v is True:
                raise ValueError("inbox.auto_dispatch is locked off and cannot be enabled")
            norm_updates[key] = False if is_inbox else v
        else:
            norm_updates[key] = v

    target_path = target_local_path if target_private else shared_cfg
    target_doc = dict(local_doc if target_private else primary_doc)
    ss_block = dict(target_doc.get("stream_settings") or {}) if isinstance(target_doc.get("stream_settings"), dict) else {}
    cur_entry = dict(ss_block.get(clean_sid) or {}) if isinstance(ss_block.get(clean_sid), dict) else {}
    for k, v in norm_updates.items():
        if k == "card_id_prefix" and v is None:
            cur_entry.pop("card_id_prefix", None)
        else:
            cur_entry[k] = v
    ss_block[clean_sid] = cur_entry
    target_doc["stream_settings"] = ss_block
    if not target_private and not target_path.exists():
        target_doc.setdefault("repo_id", rr.name)
    _atomic_write_yaml_mapping(target_path, target_doc, mode=0o600 if target_private else None)
    return resolve_stream_settings(
        stream_entry or clean_sid,
        repo_root=rr,
        base_config_path=base_config_path,
        extra_config_path=extra_config_path,
    )


def find_tracked_private_stream_settings_leaks(
    repo_root: Path | str,
    *,
    base_config_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Detect private stream IDs leaked into tracked ``stream_settings`` and invalid stream prefixes/settings (for DOC-11)."""
    rr = Path(repo_root).expanduser().resolve()
    shared_cfg, _local_cfg = resolve_streams_target_files(base_config_path=base_config_path, repo_root=rr)
    shared_rel = shared_cfg.relative_to(rr).as_posix() if shared_cfg.is_relative_to(rr) else str(shared_cfg)
    primary_doc = _read_yaml_mapping_no_symlink(shared_cfg)

    tracked_sids = {
        str(s.get("id") or "").strip()
        for s in (primary_doc.get("streams") or [])
        if isinstance(s, dict) and str(s.get("id") or "").strip() and not _stream_entry_is_private(s, default_private=False)
    }
    private_sids: set[str] = set()
    local_docs: list[tuple[str, dict[str, Any]]] = []
    for lf in _iter_local_stream_files(repo_root=rr, base_config_path=base_config_path):
        ldoc = _read_yaml_mapping_no_symlink(lf)
        if not ldoc:
            continue
        lrel = lf.relative_to(rr).as_posix() if lf.is_relative_to(rr) else str(lf)
        local_docs.append((lrel, ldoc))
        for s in (ldoc.get("streams") or []):
            if isinstance(s, dict) and _stream_entry_is_private(s, default_private=True):
                sid = str(s.get("id") or "").strip()
                if sid:
                    private_sids.add(sid)
        lss = ldoc.get("stream_settings")
        if isinstance(lss, dict):
            for sid in lss:
                sid_s = str(sid).strip()
                if sid_s and sid_s not in ("_defaults", "by_kind") and sid_s not in tracked_sids and sid_s.lower() != "epics":
                    private_sids.add(sid_s)

    findings: list[dict[str, Any]] = []

    def _validate_mapping_fields(src_rel: str, label: str, m: dict[str, Any]) -> None:
        raw_pfx = m.get("card_id_prefix")
        if raw_pfx is not None and str(raw_pfx).strip():
            try:
                validate_custom_card_id_prefix(raw_pfx)
            except ValueError as exc:
                findings.append({
                    "code": "DOC-11",
                    "category": "invalid_stream_prefix",
                    "severity": "error",
                    "path": src_rel,
                    "summary": f"{label} has invalid card_id_prefix {raw_pfx!r}: {exc}",
                })
        raw_multi = m.get("card_id_prefixes")
        if isinstance(raw_multi, (list, tuple)):
            for item in raw_multi:
                try:
                    validate_custom_card_id_prefix(item)
                except ValueError as exc:
                    findings.append({
                        "code": "DOC-11",
                        "category": "invalid_stream_prefix",
                        "severity": "error",
                        "path": src_rel,
                        "summary": f"{label} has invalid card_id_prefixes entry {item!r}: {exc}",
                    })
        sk = m.get("skeptic_policy", m.get("skeptic"))
        if sk is not None and str(sk).strip().lower() not in VALID_STREAM_SKEPTIC_POLICIES:
            findings.append({
                "code": "DOC-11",
                "category": "invalid_stream_settings",
                "severity": "error",
                "path": src_rel,
                "summary": f"{label} has invalid skeptic_policy {sk!r}",
            })
        enr = m.get("enrichment")
        if enr is not None:
            if not isinstance(enr, dict):
                findings.append({
                    "code": "DOC-11",
                    "category": "invalid_stream_settings",
                    "severity": "error",
                    "path": src_rel,
                    "summary": f"{label}.enrichment must be a YAML mapping",
                })
            else:
                enr_mode = enr.get("mode")
                if enr_mode is not None and str(enr_mode).strip().lower() not in VALID_STREAM_ENRICHMENT_MODES:
                    findings.append({
                        "code": "DOC-11",
                        "category": "invalid_stream_settings",
                        "severity": "error",
                        "path": src_rel,
                        "summary": f"{label}.enrichment.mode {enr_mode!r} must be one of {', '.join(VALID_STREAM_ENRICHMENT_MODES)}",
                    })

    for s in (primary_doc.get("streams") or []):
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "").strip()
        if _stream_entry_is_private(s, default_private=False):
            if sid:
                private_sids.add(sid)
            findings.append({
                "code": "DOC-11",
                "category": "private_stream_in_tracked_config",
                "severity": "error",
                "path": shared_rel,
                "summary": f"Tracked {shared_rel} declares private stream {sid!r}; private streams belong exclusively in .eos-local/cns_local_streams.yaml.",
            })
        _validate_mapping_fields(shared_rel, f"stream '{sid or '?'}'", s)
        if isinstance(s.get("settings"), dict):
            _validate_mapping_fields(shared_rel, f"stream '{sid or '?'}'.settings", s["settings"])

    p_ss = primary_doc.get("stream_settings")
    if isinstance(p_ss, dict):
        for sid, s_cfg in p_ss.items():
            sid_str = str(sid)
            if sid_str in ("_defaults", "by_kind"):
                if sid_str == "_defaults" and isinstance(s_cfg, dict):
                    _validate_mapping_fields(shared_rel, "stream_settings._defaults", s_cfg)
                elif sid_str == "by_kind" and isinstance(s_cfg, dict):
                    for k_name, k_val in s_cfg.items():
                        if isinstance(k_val, dict):
                            _validate_mapping_fields(shared_rel, f"stream_settings.by_kind.{k_name}", k_val)
                continue
            if sid_str in private_sids:
                findings.append({
                    "code": "DOC-11",
                    "category": "private_stream_settings_in_tracked_config",
                    "severity": "error",
                    "path": shared_rel,
                    "summary": f"Private stream {sid_str!r} settings leaked into tracked {shared_rel}; move to .eos-local/cns_local_streams.yaml.",
                    "details": {"stream_id": sid_str},
                })
            if isinstance(s_cfg, dict):
                _validate_mapping_fields(shared_rel, f"stream_settings.{sid_str}", s_cfg)
                if sid_str.lower() == "inbox" and s_cfg.get("auto_dispatch") is True:
                    findings.append({
                        "code": "DOC-11",
                        "category": "inbox_auto_dispatch_violation",
                        "severity": "error",
                        "path": shared_rel,
                        "summary": "stream_settings.inbox.auto_dispatch cannot be true (Inbox is permanently quarantined).",
                    })
    return findings


# ---------------------------------------------------------------------------
# Optional modules (opt-in; see modules/README.md in the EOS source)
# ---------------------------------------------------------------------------

#: Optional modules EOS knows about. A module is active only when the repo config lists it under ``modules:``
#: (for example ``modules: [theory]``); otherwise nothing from it is imported and core behaviour is unchanged.
KNOWN_MODULES: tuple[str, ...] = ("theory", "lean", "experiments", "releases", "ops", "github_bridge", "trackers", "autopilot")


def _is_trusted_runtime() -> bool:
    return get_env("CNS_TRUSTED_RUNTIME", "EOS_TRUSTED_RUNTIME") == "1"


def _is_package_install() -> bool:
    return get_env("CNS_PACKAGE_INSTALL", "EOS_PACKAGE_INSTALL") == "1"


def enabled_modules(*, repo_root: Path | None = None, config: dict[str, Any] | None = None) -> list[str]:
    """Module names listed under ``modules:`` in the repo config (a list, or a mapping of name -> true)."""
    if config is not None:
        raw = config.get("modules")
    elif repo_root is not None:
        cfg = load_repo_config(repo_root=repo_root)
        raw = cfg.get("modules") if cfg else None
    else:
        raw = load_config().get("modules")
    if not raw:
        return []
    if isinstance(raw, dict):
        if "enabled" in raw and isinstance(raw["enabled"], (list, tuple)):
            return [str(x) for x in raw["enabled"] if x]
        return [str(k) for k, v in raw.items() if v and str(k) != "enabled"]
    if isinstance(raw, (list, tuple)):
        return [str(x) for x in raw if x]
    raise SwarmCNSConfigError("repo config 'modules' must be a list of module names, e.g. modules: [theory]")


def module_dir(name: str, *, repo_root: Path | None = None) -> Path | None:
    """Folder of an installed optional module.

    Under ``CNS_TRUSTED_RUNTIME=1`` (Global Trusted CLI or PyPI package install),
    strictly restricts lookup to ``<trusted_dir>/modules/<name>`` (read-only ``0444``)
    or wheel-bundled ``swarmcns_pkg/_modules/<name>`` when ``CNS_PACKAGE_INSTALL=1`` and
    never falls back to a target repository's ``eos/modules/``.
    """
    here = Path(__file__).resolve().parent
    candidates: list[Path] = []
    if _is_trusted_runtime():
        if _is_package_install() and here.name == "_framework":
            wheel_mods = here.parent / "_modules"
            if wheel_mods.is_dir() and not wheel_mods.is_symlink():
                candidates.append(wheel_mods)
        candidates.append(here / "modules")
    else:
        if repo_root is not None:
            resolved_rr = Path(repo_root).expanduser().resolve()
            candidates.append(resolved_rr / "cns" / "modules")
            candidates.append(resolved_rr / "eos" / "modules")
            candidates.append(resolved_rr / "modules")
        candidates.append(here / "modules")
        candidates.append(here.parent / "modules")
        if here.name == "_framework":
            wheel_mods = here.parent / "_modules"
            if wheel_mods.is_dir() and not wheel_mods.is_symlink():
                candidates.append(wheel_mods)
    seen: set[Path] = set()
    for base in candidates:
        try:
            resolved_base = base.resolve()
        except OSError:
            continue
        if resolved_base in seen:
            continue
        seen.add(resolved_base)
        cand = resolved_base / name
        if (cand / "hooks.py").is_file() and not (cand / "hooks.py").is_symlink():
            return cand
    return None


def _verify_module_manifest_sha256(folder: Path, name: str) -> None:
    """Verify module Python files against OFFICIAL_MANIFEST.json or CNS_MANIFEST.json before exec_module."""
    here = Path(__file__).resolve().parent.resolve()
    resolved_folder = folder.resolve()
    trusted_rt = _is_trusted_runtime()
    pkg_install = _is_package_install()

    manifest_path: Path | None = None
    require_listed = False
    if trusted_rt:
        wheel_mods_raw = here.parent / "_modules"
        in_here = resolved_folder.is_relative_to(here)
        in_wheel_modules = (
            pkg_install
            and here.name == "_framework"
            and wheel_mods_raw.is_dir()
            and not wheel_mods_raw.is_symlink()
            and resolved_folder.is_relative_to(wheel_mods_raw.resolve())
        )
        if not in_here and not in_wheel_modules:
            raise SwarmCNSConfigError(
                f"Refusing to load module {name!r} from untrusted path {resolved_folder} under CNS_TRUSTED_RUNTIME=1"
            )
        manifest_path = here / "OFFICIAL_MANIFEST.json"
        if not manifest_path.is_file():
            manifest_path = here / "CNS_MANIFEST.json"
        if not manifest_path.is_file():
            if in_wheel_modules:
                wheel_mods_res = wheel_mods_raw.resolve()
                for py_file in sorted(resolved_folder.rglob("*.py")):
                    if "__pycache__" in py_file.parts:
                        continue
                    if py_file.is_symlink() or not py_file.resolve().is_relative_to(wheel_mods_res):
                        raise SwarmCNSConfigError(
                            f"Refusing to load symlinked or escaping wheel module file {py_file}"
                        )
                return
            raise SwarmCNSConfigError(
                f"Missing OFFICIAL_MANIFEST.json / CNS_MANIFEST.json in trusted runtime {here}; refusing to load module {name!r}"
            )
        require_listed = True
    else:
        # If running from an installed copy with CNS_MANIFEST.json alongside the module's parent eos/ dir,
        # verify hashes for any manifest-tracked module file (fail closed on tamper).
        parent_eos = resolved_folder.parent.parent  # <eos>/modules/<name> -> <eos>
        cand_manifest = parent_eos / "CNS_MANIFEST.json"
        if cand_manifest.is_file() and not cand_manifest.is_symlink():
            manifest_path = cand_manifest
            require_listed = False

    if manifest_path is None:
        return

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SwarmCNSConfigError(f"Failed to read module manifest {manifest_path}: {exc}") from exc
    file_sha256 = manifest.get("file_sha256") if isinstance(manifest, dict) else None
    if not isinstance(file_sha256, dict):
        raise SwarmCNSConfigError(f"Invalid manifest {manifest_path}: missing 'file_sha256'")

    base_dir = manifest_path.parent.resolve()
    for py_file in sorted(resolved_folder.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        if py_file.is_symlink():
            raise SwarmCNSConfigError(f"Refusing to load symlinked module file {py_file}")
        try:
            rel_posix = py_file.relative_to(base_dir).as_posix()
        except ValueError as exc:
            raise SwarmCNSConfigError(f"Module file {py_file} escapes manifest root {base_dir}") from exc
        expected = file_sha256.get(rel_posix)
        if expected is None:
            if require_listed:
                raise SwarmCNSConfigError(
                    f"Module file {rel_posix!r} is not pinned in {manifest_path.name}; refusing to load under CNS_TRUSTED_RUNTIME=1"
                )
            continue
        actual = hashlib.sha256(py_file.read_bytes()).hexdigest()
        if actual != str(expected).strip().lower():
            raise SwarmCNSConfigError(
                f"SHA-256 mismatch for module file {rel_posix!r} against {manifest_path.name}; refusing to execute tampered module"
            )


_MODULE_HOOKS: dict[tuple[str, str], Any] = {}
_MODULE_LOAD_LOCK = threading.RLock()


def clear_module_hook_cache() -> None:
    """Clear the cached module hooks (used in tests or multi-repo reloads)."""
    with _MODULE_LOAD_LOCK:
        _MODULE_HOOKS.clear()


def module_hooks_by_name(
    *,
    repo_root: Path | None = None,
    config: dict[str, Any] | None = None,
) -> list[tuple[str, Any]]:
    """Return ``[(module_name, hooks_module), ...]`` for every enabled module; keyed by ``(resolved_dir, name)``."""
    out: list[tuple[str, Any]] = []
    for name in enabled_modules(repo_root=repo_root, config=config):
        if name not in KNOWN_MODULES:
            raise SwarmCNSConfigError(f"repo config lists unknown module {name!r} (known: {', '.join(KNOWN_MODULES)})")
        folder = module_dir(name, repo_root=repo_root)
        if folder is None:
            eff_root = repo_root if repo_root is not None else _BOUND_REPO_ROOT.get()
            is_thin_or_pkg = (
                (eff_root is not None and get_repo_runtime_mode(eff_root, config) == "cli")
                or get_env("CNS_PACKAGE_INSTALL", "EOS_PACKAGE_INSTALL") == "1"
                or get_env("CNS_TRUSTED_RUNTIME", "EOS_TRUSTED_RUNTIME") == "1"
            )
            if is_thin_or_pkg:
                raise SwarmCNSConfigError(
                    f"module {name!r} is enabled in the repo config but not installed in the active SwarmCNS runtime; "
                    "upgrade via `pip install -U swarmcns` or reinstall `~/.cns/trusted` (`scripts/install_global.py --upgrade`)."
                )
            raise SwarmCNSConfigError(
                f"module {name!r} is enabled in the repo config but not installed; run "
                f"scripts/install.py --destination <repo> --upgrade --with-module {name}")
        resolved_folder = str(folder.resolve())
        cache_key = (resolved_folder, name)
        with _MODULE_LOAD_LOCK:
            cached = _MODULE_HOOKS.get(cache_key)
            if cached is None:
                _verify_module_manifest_sha256(folder, name)
                import importlib.util
                import sys as _sys
                import types as _types
                dir_hash = hashlib.sha256(resolved_folder.encode("utf-8")).hexdigest()[:10]
                pkg_name = f"cns_module_{name}_{dir_hash}"
                if pkg_name not in _sys.modules:
                    pkg = _types.ModuleType(pkg_name)
                    pkg.__path__ = [resolved_folder]
                    pkg.__package__ = pkg_name
                    pkg.__file__ = str(folder / "__init__.py")
                    _sys.modules[pkg_name] = pkg
                mod_ident = f"{pkg_name}.hooks"
                spec = importlib.util.spec_from_file_location(mod_ident, folder / "hooks.py")
                if spec is None or spec.loader is None:
                    raise SwarmCNSConfigError(f"Could not create module spec for {name!r} at {folder / 'hooks.py'}")
                mod = importlib.util.module_from_spec(spec)
                mod.__package__ = pkg_name
                _sys.modules[mod_ident] = mod
                prev_dont_write = _sys.dont_write_bytecode
                _sys.dont_write_bytecode = True
                try:
                    spec.loader.exec_module(mod)  # type: ignore[union-attr]
                finally:
                    _sys.dont_write_bytecode = prev_dont_write
                if not getattr(mod, "MODULE_NAME", None):
                    setattr(mod, "MODULE_NAME", name)
                _MODULE_HOOKS[cache_key] = mod
                cached = mod
        out.append((name, cached))
    return out


def module_hooks(*, repo_root: Path | None = None, config: dict[str, Any] | None = None) -> list[Any]:
    """Imported ``hooks`` of every enabled module; raises SwarmCNSConfigError for an unknown or uninstalled module."""
    return [mod for _name, mod in module_hooks_by_name(repo_root=repo_root, config=config)]


def module_card_schema(*, repo_root: Path | None = None, config: dict[str, Any] | None = None) -> dict[str, str]:
    """Return merged typed card front-matter schema ``{key: type_spec}`` across enabled modules.

    Supported ``type_spec`` values: ``list[str]``, ``str``, ``int``, ``float``, ``bool``, ``date``,
    or ``enum:val1,val2,...``. Legacy ``CARD_KEYS`` entries default to ``list[str]``.
    """
    schema: dict[str, str] = {}
    for _name, mod in module_hooks_by_name(repo_root=repo_root, config=config):
        raw_schema = getattr(mod, "CARD_SCHEMA", None)
        if isinstance(raw_schema, dict):
            for k, v in raw_schema.items():
                if isinstance(k, str) and k.strip():
                    schema[k.strip()] = str(v or "str").strip()
        for k in getattr(mod, "CARD_KEYS", ()):
            if isinstance(k, str) and k.strip() and k.strip() not in schema:
                schema[k.strip()] = "list[str]"
    return schema


def validate_typed_field(key: str, value: Any, type_spec: str) -> str | None:
    """Validate a single card front-matter value against a ``CARD_SCHEMA`` type spec; return error or None."""
    if value is None:
        return None
    spec = str(type_spec or "str").strip()
    if spec == "list[str]":
        if not (isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value)):
            return f"'{key}' must be a list of non-empty strings (use [] for none)"
        return None
    if spec == "str":
        if not isinstance(value, str):
            return f"'{key}' must be a string or null"
        return None
    if spec == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            return f"'{key}' must be an integer or null"
        return None
    if spec == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"'{key}' must be a number (float/int) or null"
        return None
    if spec == "bool":
        if not isinstance(value, bool):
            return f"'{key}' must be true, false, or null"
        return None
    if spec == "dict":
        if not isinstance(value, dict):
            return f"'{key}' must be a mapping (dict) or null"
        return None
    if spec == "any":
        return None
    if spec == "date":
        if not (isinstance(value, str) and _TYPED_DATE_RE.match(value)):
            return f"'{key}' must be 'YYYY-MM-DD' (optionally ' HH:MM') or null"
        return None
    if spec.startswith("enum:"):
        allowed = [opt.strip() for opt in spec[5:].split(",") if opt.strip()]
        if not isinstance(value, str) or value not in allowed:
            return f"'{key}' must be one of {', '.join(allowed)} or null (got {value!r})"
        return None
    return f"'{key}' has unsupported CARD_SCHEMA type {spec!r}"


def module_card_keys(*, repo_root: Path | None = None, config: dict[str, Any] | None = None) -> tuple[str, ...]:
    """Extra card front-matter keys that enabled modules allow (empty when no module is enabled)."""
    return tuple(module_card_schema(repo_root=repo_root, config=config).keys())


def module_extra_stages(*, repo_root: Path | None = None, config: dict[str, Any] | None = None) -> tuple[str, ...]:
    """Extra card stage prefixes contributed by enabled modules (``EXTRA_STAGES`` + ``EXTRA_LEDGER_STAGES``)."""
    out: list[str] = []
    seen: set[str] = set()
    for _name, mod in module_hooks_by_name(repo_root=repo_root, config=config):
        for attr in ("EXTRA_STAGES", "EXTRA_LEDGER_STAGES"):
            for raw in getattr(mod, attr, ()) or ():
                st = str(raw or "").strip().upper()
                if st and _STAGE_TOKEN_RE.fullmatch(st) and st not in seen:
                    seen.add(st)
                    out.append(st)
    return tuple(out)


def module_extra_ledger_stages(*, repo_root: Path | None = None, config: dict[str, Any] | None = None) -> frozenset[str]:
    """Extra standing ledger stage prefixes contributed by enabled modules (``EXTRA_LEDGER_STAGES``)."""
    out: set[str] = set()
    for _name, mod in module_hooks_by_name(repo_root=repo_root, config=config):
        for raw in getattr(mod, "EXTRA_LEDGER_STAGES", ()) or ():
            st = str(raw or "").strip().upper()
            if st and _STAGE_TOKEN_RE.fullmatch(st):
                out.add(st)
    return frozenset(out)


def all_stages(
    *,
    repo_root: Path | None = None,
    config: dict[str, Any] | None = None,
    include_local: bool = False,
    epic_root: Path | None = None,
) -> tuple[str, ...]:
    """Return core stages unioned with enabled module ``EXTRA_STAGES`` and declarative custom prefixes."""
    try:
        extras = module_extra_stages(repo_root=repo_root, config=config)
    except SwarmCNSConfigError:
        extras = ()
    custom = custom_card_id_prefixes(
        repo_root=repo_root,
        config=config,
        include_local=include_local,
        epic_root=epic_root,
    )
    out = list(CORE_STAGES)
    seen = set(out)
    for st in (*extras, *custom):
        if st not in seen:
            seen.add(st)
            out.append(st)
    return tuple(out)


def is_valid_stage_token(
    stage: Any,
    *,
    repo_root: Path | None = None,
    config: dict[str, Any] | None = None,
    include_local: bool = False,
    epic_root: Path | None = None,
) -> bool:
    """Return True when ``stage`` is in ``all_stages(...)`` or matches numeric ``S[1-9][0-9]*``."""
    if not isinstance(stage, str):
        return False
    clean = stage.strip()
    if not clean:
        return False
    if _NUMERIC_STAGE_RESERVED_RE.fullmatch(clean):
        return True
    return clean in all_stages(
        repo_root=repo_root,
        config=config,
        include_local=include_local,
        epic_root=epic_root,
    )


def all_ledger_stages(*, repo_root: Path | None = None, config: dict[str, Any] | None = None) -> frozenset[str]:
    """Return core ledger stages unioned with enabled module ``EXTRA_LEDGER_STAGES``."""
    try:
        extras = module_extra_ledger_stages(repo_root=repo_root, config=config)
    except SwarmCNSConfigError:
        extras = frozenset()
    return CORE_LEDGER_STAGES | extras


def _read_policy_json(path: Path, *, allow_permission_error: bool = False) -> dict[str, Any]:
    try:
        is_file = path.is_file()
    except PermissionError:
        if allow_permission_error:
            return {}
        raise
    if not is_file:
        return {}
    try:
        raw = path.read_text(encoding="utf-8")
    except PermissionError:
        if allow_permission_error:
            return {}
        raise
    except OSError as exc:
        raise SwarmCNSConfigError(f"Failed to read local policy at {path}: {exc}") from exc
    if not raw.strip():
        return {}
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SwarmCNSConfigError(f"Invalid JSON in local policy {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise SwarmCNSConfigError(f"Local policy {path} must be a JSON object, got {type(loaded).__name__}")
    return loaded


def _normalize_allowlist(value: Any, *, key: str, source: Path) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise SwarmCNSConfigError(f"Local policy {source} key {key!r} must be a JSON list of strings")
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise SwarmCNSConfigError(f"Local policy {source} key {key!r} entries must be strings")
        clean = item.strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def load_local_policy(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Load local security policy, merging ``<repo_root>/.cns-local/policy.json`` (or legacy ``.eos-local/policy.json``) over ``~/.cns/local_policy.json`` (or ``~/.eos/local_policy.json``).

    Never reads executable allowlists from Git-tracked ``cns_repo_config.yaml``.
    Supports ``allowed_transports``, ``allowed_plugins``, and ``ignore_remote_pause``.
    """
    global_path = resolve_global_file("local_policy.json", for_write=False)
    merged: dict[str, Any] = {
        "allowed_transports": [],
        "allowed_plugins": [],
        "ignore_remote_pause": False,
    }
    sources: list[Path] = [global_path]
    if repo_root is not None:
        resolved_root = Path(repo_root).expanduser().resolve()
        local_dir = resolve_repo_state_dir(resolved_root, ".cns-local", ".eos-local")
        sources.append(local_dir / "policy.json")

    for src in sources:
        data = _read_policy_json(src, allow_permission_error=(src == global_path))
        if not data:
            continue
        for k, v in data.items():
            if k in ("allowed_transports", "allowed_plugins"):
                merged[k] = _normalize_allowlist(v, key=k, source=src)
            elif k == "ignore_remote_pause":
                merged[k] = bool(v)
            else:
                merged[k] = v
    return merged


# ---------------------------------------------------------------------------
# Multi-user team governance, identity resolution, and messaging policy
# ---------------------------------------------------------------------------

HANDLE_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
RESERVED_HANDLES = frozenset({"owner", "all", "everyone", "leader", "humans", "system", "admin"})
VALID_TEAM_MODES = ("solo", "multi_user")
VALID_MESSAGING_POLICIES = ("all_authorized", "moderated", "leader_only")
VALID_TEAM_ROLES = ("leader", "member", "contributor", "observer")
ROLE_AUTHORITY_RANK = {
    "leader": 3,
    "member": 2,
    "contributor": 1,
    "observer": 0,
    "unknown": -1,
}
try:
    from cns_security import DEFAULT_PROTECTED_PATHS as DEFAULT_PROTECTED_PATHS  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from .cns_security import DEFAULT_PROTECTED_PATHS as DEFAULT_PROTECTED_PATHS
    except ImportError:
        DEFAULT_PROTECTED_PATHS = (
            "eos/**",
            ".github/**",
            ".git/**",
            "AGENTS.md",
            "CLAUDE.md",
            "GEMINI.md",
            ".cursorrules",
            ".windsurfrules",
            ".clinerules",
            ".cursor/**",
            ".vscode/**",
            ".devcontainer/**",
            ".mcp.json",
            ".gemini/**",
            ".claude/**",
            ".codex/**",
            ".antigravity/**",
            ".openhands/**",
            ".devin/**",
            ".cns-cloud/**",
            ".env",
            ".env.*",
            "lakefile.lean",
            "lakefile.toml",
        )

MESSAGING_POLICY_MATRIX: dict[tuple[str, str, bool], str] = {
    ("leader", "all_authorized", True): "approved",
    ("leader", "all_authorized", False): "approved",
    ("leader", "moderated", True): "approved",
    ("leader", "moderated", False): "approved",
    ("leader", "leader_only", True): "approved",
    ("leader", "leader_only", False): "approved",
    ("member", "all_authorized", True): "approved",
    ("member", "all_authorized", False): "approved",
    ("member", "moderated", True): "pending_moderation",
    ("member", "moderated", False): "pending_moderation",
    ("member", "leader_only", True): "denied",
    ("member", "leader_only", False): "pending_moderation",
    ("contributor", "all_authorized", True): "approved",
    ("contributor", "all_authorized", False): "approved",
    ("contributor", "moderated", True): "pending_moderation",
    ("contributor", "moderated", False): "pending_moderation",
    ("contributor", "leader_only", True): "denied",
    ("contributor", "leader_only", False): "pending_moderation",
    ("observer", "all_authorized", True): "denied",
    ("observer", "all_authorized", False): "denied",
    ("observer", "moderated", True): "denied",
    ("observer", "moderated", False): "denied",
    ("observer", "leader_only", True): "denied",
    ("observer", "leader_only", False): "denied",
}


def validate_handle(handle: str) -> str:
    """Validate and trim a team member handle, rejecting invalid syntax or reserved tokens."""
    if not isinstance(handle, str):
        raise ValueError("Handle must be a string")
    clean = handle.strip()
    if not HANDLE_RE.fullmatch(clean):
        raise ValueError(
            f"Invalid handle {clean!r}: must match {HANDLE_RE.pattern}"
        )
    if clean in RESERVED_HANDLES:
        raise ValueError(f"Handle {clean!r} is reserved")
    return clean


def _normalize_str_list(raw: Any, *, lowercase: bool = False) -> list[str]:
    """Normalize a string or sequence of strings into a deduplicated list."""
    if raw is None:
        return []
    items = [raw] if isinstance(raw, str) else list(raw) if isinstance(raw, (list, tuple)) else []
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        clean = str(item or "").strip()
        if lowercase:
            clean = clean.lower()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def _default_solo_team_config() -> dict[str, Any]:
    return {
        "mode": "solo",
        "leader": "",
        "messaging_policy": "all_authorized",
        "require_signed_board": False,
        "allowed_signers_file": "eos/allowed_signers",
        "members": [],
    }


def _normalize_member_entry(entry: dict[str, Any]) -> dict[str, Any]:
    handle = str(entry.get("handle") or "").strip()
    uid_raw = entry.get("uid")
    if "uid" in entry and uid_raw is not None:
        uid = str(uid_raw).strip()
    else:
        uid = handle
    role_raw = entry.get("role")
    role = str(role_raw).strip() if role_raw is not None else "member"
    display_name = str(entry.get("display_name") or entry.get("name") or handle).strip()
    return {
        "uid": uid,
        "handle": handle,
        "aliases": _normalize_str_list(entry.get("aliases")),
        "role": role,
        "git_emails": _normalize_str_list(entry.get("git_emails"), lowercase=True),
        "display_name": display_name,
    }


def load_team_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Parse and normalize optional ``team:`` governance settings, defaulting cleanly to solo mode."""
    if not isinstance(cfg, dict):
        return _default_solo_team_config()
    raw_team = cfg.get("team")
    if not isinstance(raw_team, dict) or not raw_team:
        return _default_solo_team_config()

    mode = str(raw_team.get("mode") or "solo").strip()
    leader = str(raw_team.get("leader") or "").strip()
    messaging_policy = str(raw_team.get("messaging_policy") or "all_authorized").strip()
    require_signed_board = bool(raw_team.get("require_signed_board", False))
    allowed_signers_file = (
        str(raw_team.get("allowed_signers_file") or "eos/allowed_signers").strip()
        or "eos/allowed_signers"
    )

    raw_members = raw_team.get("members")
    members: list[dict[str, Any]] = []
    if isinstance(raw_members, list):
        for entry in raw_members:
            if isinstance(entry, dict):
                members.append(_normalize_member_entry(entry))

    return {
        "mode": mode,
        "leader": leader,
        "messaging_policy": messaging_policy,
        "require_signed_board": require_signed_board,
        "allowed_signers_file": allowed_signers_file,
        "members": members,
    }


def validate_team_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``team:`` block and return a list of human-readable error strings."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw_team = cfg.get("team")
    if raw_team is None or raw_team == {}:
        return []
    if not isinstance(raw_team, dict):
        return ["team must be a mapping"]

    errors: list[str] = []
    mode = str(raw_team.get("mode") or "solo").strip()
    if mode not in VALID_TEAM_MODES:
        errors.append(
            f"team.mode {mode!r} is invalid (expected one of {', '.join(VALID_TEAM_MODES)})"
        )

    messaging_policy = str(raw_team.get("messaging_policy") or "all_authorized").strip()
    if messaging_policy not in VALID_MESSAGING_POLICIES:
        errors.append(
            f"team.messaging_policy {messaging_policy!r} is invalid "
            f"(expected one of {', '.join(VALID_MESSAGING_POLICIES)})"
        )

    raw_members = raw_team.get("members")
    if raw_members is not None and not isinstance(raw_members, list):
        errors.append("team.members must be a list")
        raw_members = []

    seen_uids: set[str] = set()
    seen_tokens: dict[str, str] = {}
    member_identities: set[str] = set()

    for idx, entry in enumerate(raw_members or []):
        if not isinstance(entry, dict):
            errors.append(f"team.members[{idx}] must be a mapping")
            continue

        norm = _normalize_member_entry(entry)
        handle = norm["handle"]
        uid = norm["uid"]
        role = norm["role"]

        try:
            valid_handle = validate_handle(handle)
        except ValueError as exc:
            errors.append(f"team.members[{idx}]: {exc}")
        else:
            if valid_handle in seen_tokens:
                errors.append(
                    f"team.members[{idx}]: handle {valid_handle!r} collides with {seen_tokens[valid_handle]}"
                )
            else:
                seen_tokens[valid_handle] = f"member[{idx}] handle"
            member_identities.add(valid_handle)

        if not uid:
            errors.append(f"team.members[{idx}]: missing non-empty uid")
        elif uid in seen_uids:
            errors.append(f"team.members[{idx}]: duplicate uid {uid!r}")
        else:
            seen_uids.add(uid)
            member_identities.add(uid)

        raw_aliases = entry.get("aliases")
        if raw_aliases is not None and not isinstance(raw_aliases, (list, tuple)):
            errors.append(f"team.members[{idx}]: aliases must be a list")
        else:
            for raw_alias in raw_aliases or []:
                if not isinstance(raw_alias, str):
                    errors.append(f"team.members[{idx}] alias: must be a string")
                    continue
                try:
                    valid_alias = validate_handle(raw_alias)
                except ValueError as exc:
                    errors.append(f"team.members[{idx}] alias: {exc}")
                    continue
                if valid_alias in seen_tokens:
                    errors.append(
                        f"team.members[{idx}]: alias {valid_alias!r} collides with {seen_tokens[valid_alias]}"
                    )
                else:
                    seen_tokens[valid_alias] = f"member[{idx}] alias"

        if role not in VALID_TEAM_ROLES:
            errors.append(
                f"team.members[{idx}]: invalid role {role!r} "
                f"(expected one of {', '.join(VALID_TEAM_ROLES)})"
            )

    leader = str(raw_team.get("leader") or "").strip()
    if mode == "multi_user":
        if not leader:
            errors.append("team.leader is required in multi_user mode")
        elif leader not in member_identities:
            errors.append(
                f"team.leader {leader!r} must match an existing member handle or uid"
            )

    return errors


def is_multi_user_mode(cfg: dict[str, Any] | None) -> bool:
    """Return True iff the effective team configuration enables ``multi_user`` mode."""
    return load_team_config(cfg)["mode"] == "multi_user"


def _coerce_team_cfg(team_cfg: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(team_cfg, dict):
        return _default_solo_team_config()
    if "members" in team_cfg:
        return team_cfg
    if "team" in team_cfg:
        return load_team_config(team_cfg)
    return team_cfg


def find_team_member(
    team_cfg: dict[str, Any],
    *,
    handle: str = "",
    uid: str = "",
    email: str = "",
) -> dict[str, Any] | None:
    """Find a normalized team member by ``uid``, ``handle``, ``aliases``, or ``git_emails`` (case-insensitive)."""
    resolved = _coerce_team_cfg(team_cfg)
    members = resolved.get("members") or []
    if not isinstance(members, list):
        return None

    q_uid = str(uid or "").strip().lower()
    q_handle = str(handle or "").strip().lower()
    q_email = str(email or "").strip().lower()

    if q_uid:
        for member in members:
            if isinstance(member, dict) and str(member.get("uid") or "").strip().lower() == q_uid:
                return dict(member)

    if q_handle:
        for member in members:
            if isinstance(member, dict) and str(member.get("handle") or "").strip().lower() == q_handle:
                return dict(member)
        for member in members:
            if not isinstance(member, dict):
                continue
            aliases = [str(a or "").strip().lower() for a in (member.get("aliases") or [])]
            if q_handle in aliases:
                return dict(member)

    if q_email:
        for member in members:
            if not isinstance(member, dict):
                continue
            emails = [str(e or "").strip().lower() for e in (member.get("git_emails") or [])]
            if q_email in emails:
                return dict(member)

    return None


def member_authority_rank(
    team_cfg: dict[str, Any],
    *,
    handle: str = "",
    uid: str = "",
) -> int:
    """Return numeric authority rank for a member (3 in solo mode; -1 when unknown in multi_user)."""
    resolved = _coerce_team_cfg(team_cfg)
    if str(resolved.get("mode") or "solo").strip() != "multi_user":
        return ROLE_AUTHORITY_RANK["leader"]
    member = find_team_member(resolved, handle=handle, uid=uid)
    if member is None:
        return ROLE_AUTHORITY_RANK["unknown"]
    role = str(member.get("role") or "unknown").strip().lower()
    return ROLE_AUTHORITY_RANK.get(role, ROLE_AUTHORITY_RANK["unknown"])


def _sanitize_handle_fallback(raw: str) -> str:
    clean = re.sub(r"[^a-z0-9_-]+", "-", str(raw or "").strip().lower()).strip("-_")
    if not clean or not clean[0].isalpha():
        clean = f"u-{clean}" if clean else "owner"
    if len(clean) < 2:
        clean = f"{clean}0"
    clean = clean[:32]
    if clean in RESERVED_HANDLES:
        clean = f"u-{clean}"[:32]
    return clean


def _read_optional_json_dict(path: Path) -> dict[str, Any]:
    try:
        if not path.is_file():
            return {}
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


_GIT_EMAIL_CACHE_LOCK = threading.Lock()
_GIT_EMAIL_CACHE: dict[str, tuple[tuple[Any, ...], str]] = {}


def _git_config_sig(repo_root: Path) -> tuple[Any, ...]:
    def _m(p: Path) -> tuple[int, int, int]:
        try:
            st = p.stat()
            return (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return (0, 0, 0)

    git_entry = repo_root / ".git"
    repo_cfgs: list[tuple[int, int, int]] = []
    if git_entry.is_dir():
        repo_cfgs.append(_m(git_entry / "config"))
    elif git_entry.is_file():
        repo_cfgs.append(_m(git_entry))
        try:
            first = git_entry.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
            if first.lower().startswith("gitdir:"):
                raw_gd = first.split(":", 1)[1].strip()
                gd = Path(raw_gd)
                if not gd.is_absolute():
                    gd = (repo_root / gd).resolve()
                repo_cfgs.append(_m(gd / "config"))
                commondir_file = gd / "commondir"
                if commondir_file.is_file():
                    cd_raw = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
                    if cd_raw:
                        cd = Path(cd_raw)
                        if not cd.is_absolute():
                            cd = (gd / cd).resolve()
                        repo_cfgs.append(_m(cd / "config"))
        except (OSError, IndexError):
            pass

    xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "git" / "config"
    git_global_env = os.environ.get("GIT_CONFIG_GLOBAL", "")
    global_sig = _m(Path(git_global_env)) if git_global_env else (0, 0, 0)
    env_sig = (
        git_global_env,
        os.environ.get("GIT_CONFIG_SYSTEM", ""),
        os.environ.get("GIT_CONFIG_NOSYSTEM", ""),
        os.environ.get("GIT_CONFIG_PARAMETERS", ""),
        os.environ.get("GIT_CONFIG_COUNT", ""),
        os.environ.get("HOME", ""),
    )
    return (tuple(repo_cfgs), _m(Path.home() / ".gitconfig"), _m(xdg_cfg), global_sig, env_sig)


def _read_git_email(repo_root: Path) -> str:
    key = str(repo_root)
    sig = _git_config_sig(repo_root)
    with _GIT_EMAIL_CACHE_LOCK:
        hit = _GIT_EMAIL_CACHE.get(key)
    if hit is not None and hit[0] == sig:
        return hit[1]
    email = ""
    git_ok = False
    try:
        try:
            import cns_worktree as _cns_wt
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
        git_ok = _cns_wt.resolve_git_common_dir(repo_root) is not None
    except Exception:  # noqa: BLE001
        git_ok = False
    if git_ok:
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo_root), "config", "--get", "user.email"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            if proc.returncode == 0:
                email = proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            email = ""
    with _GIT_EMAIL_CACHE_LOCK:
        if len(_GIT_EMAIL_CACHE) > 256:
            _GIT_EMAIL_CACHE.clear()
        _GIT_EMAIL_CACHE[key] = (sig, email)
    return email


def _read_os_user() -> str:
    try:
        return getpass.getuser() or os.environ.get("USER") or ""
    except Exception:  # noqa: BLE001
        return os.environ.get("USER") or ""


def resolve_local_identity(repo_root: Path, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve local actor identity without mutating git config.

    Precedence:
    1. ``<repo_root>/.eos-local/identity.json``
    2. ``~/.eos/settings.json`` (top-level or nested ``identity`` object)
    3. Matching ``team.members`` by ``git config user.email`` / OS user
    4. Solo fallback (``handle="owner"``) or fail-closed unmatched multi-user fallback.
    """
    root = Path(repo_root).expanduser().resolve()
    effective_cfg = cfg
    if effective_cfg is None:
        effective_cfg = load_repo_config(repo_root=root)

    team_cfg = load_team_config(effective_cfg)
    multi_user = team_cfg["mode"] == "multi_user"

    def _from_record(record: dict[str, Any], *, source: str) -> dict[str, Any] | None:
        raw_uid = str(record.get("uid") or "").strip()
        raw_handle = str(record.get("handle") or record.get("user_handle") or "").strip()
        raw_display = str(record.get("display_name") or record.get("name") or "").strip()
        raw_email = str(record.get("email") or "").strip()
        raw_role = str(record.get("role") or "").strip()
        if not (raw_uid or raw_handle or raw_display or raw_email):
            return None

        member = (
            find_team_member(team_cfg, uid=raw_uid, handle=raw_handle, email=raw_email)
            if team_cfg["members"]
            else None
        )
        if member is not None:
            return {
                "uid": member["uid"],
                "handle": member["handle"],
                "display_name": raw_display or member["display_name"] or member["handle"],
                "role": member["role"],
                "source": source,
            }

        handle = raw_handle or _sanitize_handle_fallback(raw_uid or raw_display or "owner")
        uid = raw_uid or handle
        display_name = raw_display or handle
        # In multi_user mode an identity absent from team.members cannot self-assign authority.
        role = "unknown" if multi_user else (raw_role if raw_role in VALID_TEAM_ROLES else "leader")
        return {
            "uid": uid,
            "handle": handle,
            "display_name": display_name,
            "role": role,
            "source": source,
        }

    for _cand_dir_name in (".cns-local", ".eos-local"):
        _cand_dir = root / _cand_dir_name
        if _cand_dir.is_symlink():
            continue
        local_identity_data = _read_optional_json_dict(_cand_dir / "identity.json")
        if local_identity_data:
            resolved = _from_record(local_identity_data, source=f"{_cand_dir_name}/identity.json")
            if resolved is not None:
                return resolved

    settings_override = get_env("CNS_GLOBAL_SETTINGS_PATH", "EOS_GLOBAL_SETTINGS_PATH")
    global_settings_path = (
        Path(settings_override).expanduser().resolve()
        if settings_override
        else resolve_global_file("settings.json", for_write=False)
    )
    global_data = _read_optional_json_dict(global_settings_path)
    if global_data:
        nested = global_data.get("identity")
        candidate = nested if isinstance(nested, dict) and nested else global_data
        resolved = _from_record(candidate, source=str(global_settings_path))
        if resolved is not None:
            return resolved

    git_email = _read_git_email(root)
    os_user = _read_os_user()
    if team_cfg["members"]:
        if git_email:
            member = find_team_member(team_cfg, email=git_email)
            if member is not None:
                return {
                    "uid": member["uid"],
                    "handle": member["handle"],
                    "display_name": member["display_name"] or member["handle"],
                    "role": member["role"],
                    "source": "git_config",
                }
        if os_user:
            member = find_team_member(team_cfg, handle=os_user) or find_team_member(
                team_cfg, handle=_sanitize_handle_fallback(os_user)
            )
            if member is not None:
                return {
                    "uid": member["uid"],
                    "handle": member["handle"],
                    "display_name": member["display_name"] or member["handle"],
                    "role": member["role"],
                    "source": "os_user",
                }

    if not multi_user:
        return {
            "uid": "owner",
            "handle": "owner",
            "display_name": "Owner",
            "role": "leader",
            "source": "solo_fallback",
        }

    fallback_handle = _sanitize_handle_fallback(os_user or "anonymous")
    return {
        "uid": "",
        "handle": fallback_handle,
        "display_name": os_user or fallback_handle,
        "role": "unknown",
        "source": "unmatched",
    }


def get_protected_paths(cfg: dict[str, Any] | None) -> tuple[str, ...]:
    """Return configured ``security.protected_paths`` globs, falling back to ``DEFAULT_PROTECTED_PATHS``."""
    if not isinstance(cfg, dict):
        return DEFAULT_PROTECTED_PATHS
    sec = cfg.get("security")
    if not isinstance(sec, dict):
        return DEFAULT_PROTECTED_PATHS
    raw = sec.get("protected_paths")
    cleaned = _normalize_str_list(raw)
    return tuple(cleaned) if cleaned else DEFAULT_PROTECTED_PATHS


def evaluate_messaging_policy(role: str, policy: str, *, is_broadcast: bool = True) -> str:
    """Pure finite decision matrix for messaging authorization.

    Returns one of ``"approved"``, ``"pending_moderation"``, or ``"denied"``.
    Fail-closed on unknown roles or unknown policies.
    """
    role_norm = str(role or "").strip().lower()
    policy_norm = str(policy or "").strip().lower()
    return MESSAGING_POLICY_MATRIX.get((role_norm, policy_norm, bool(is_broadcast)), "denied")


def can_approve_moderation(role: str) -> bool:
    """Return True iff ``role`` has authority to approve or reject moderated messages."""
    return str(role or "").strip().lower() == "leader"


def can_override_pause(role: str) -> bool:
    """Return True iff ``role`` has authority to override or lift a global pause."""
    return str(role or "").strip().lower() == "leader"


def can_manage_team(role: str) -> bool:
    """Return True iff ``role`` has authority to create/accept invites or revoke team members."""
    return str(role or "").strip().lower() == "leader"


def load_reclaim_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Parse optional ``reclaim:`` auto-reclaim policy block with safe defaults."""
    defaults: dict[str, Any] = {
        "auto_reclaim_enabled": False,
        "idle_timeout_minutes": 60,
        "blocking_timeout_minutes": 30,
        "max_blocking_claim_minutes": None,
        "local_stall_minutes": 20,
        "local_dirty_action": "block",
        "remote_uncommitted_action": "todo",
        "boost_blocking_priority": True,
        "notify_board": True,
        "retry_loop_threshold": 5,
    }
    if not isinstance(cfg, dict):
        return defaults
    if isinstance(cfg.get("storage"), dict) and str(cfg["storage"].get("mode") or "").strip() in ("git_indexed", "federated_refs"):
        defaults["auto_reclaim_enabled"] = True
    raw = cfg.get("reclaim")
    if not isinstance(raw, dict) or not raw:
        return defaults

    def _pos_int(val: Any, default: int) -> int:
        if val is None or isinstance(val, bool):
            return default
        try:
            parsed = int(val)
        except (TypeError, ValueError):
            return default
        return max(1, parsed)

    def _nonneg_int(val: Any, default: int) -> int:
        if val is None or isinstance(val, bool):
            return default
        try:
            parsed = int(val)
        except (TypeError, ValueError):
            return default
        return max(0, parsed)

    def _opt_pos_int(val: Any) -> int | None:
        if val is None or isinstance(val, bool) or str(val).strip() == "":
            return None
        try:
            parsed = int(val)
        except (TypeError, ValueError):
            return None
        return parsed if parsed > 0 else None

    out = dict(defaults)
    if "auto_reclaim_enabled" in raw and raw["auto_reclaim_enabled"] is not None:
        out["auto_reclaim_enabled"] = bool(raw["auto_reclaim_enabled"])
    elif isinstance(cfg.get("storage"), dict) and str(cfg["storage"].get("mode") or "").strip() in ("git_indexed", "federated_refs"):
        out["auto_reclaim_enabled"] = True
    if "idle_timeout_minutes" in raw:
        out["idle_timeout_minutes"] = _pos_int(raw["idle_timeout_minutes"], 60)
    if "blocking_timeout_minutes" in raw:
        out["blocking_timeout_minutes"] = _pos_int(raw["blocking_timeout_minutes"], 30)
    if "max_blocking_claim_minutes" in raw:
        out["max_blocking_claim_minutes"] = _opt_pos_int(raw["max_blocking_claim_minutes"])
    if "local_stall_minutes" in raw:
        out["local_stall_minutes"] = _pos_int(raw["local_stall_minutes"], 20)
    if "local_dirty_action" in raw and raw["local_dirty_action"] is not None:
        act = str(raw["local_dirty_action"]).strip().lower()
        if act in ("block", "todo"):
            out["local_dirty_action"] = act
    if "remote_uncommitted_action" in raw and raw["remote_uncommitted_action"] is not None:
        ract = str(raw["remote_uncommitted_action"]).strip().lower()
        if ract in ("todo", "block"):
            out["remote_uncommitted_action"] = ract
    if "boost_blocking_priority" in raw and raw["boost_blocking_priority"] is not None:
        out["boost_blocking_priority"] = bool(raw["boost_blocking_priority"])
    if "notify_board" in raw and raw["notify_board"] is not None:
        out["notify_board"] = bool(raw["notify_board"])
    if "retry_loop_threshold" in raw:
        out["retry_loop_threshold"] = _nonneg_int(raw["retry_loop_threshold"], 5)
    return out


DEFAULT_UPSTREAM_REPO = "swarmcns/swarmcns"
_UPSTREAM_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")


def load_updates_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Parse optional ``updates:`` block with strictly opt-in defaults.

    ``check_enabled`` defaults to ``False`` so EOS never performs network calls
    or version checks unless the repository explicitly opts in.
    """
    defaults: dict[str, Any] = {
        "check_enabled": False,
        "upstream_repo": DEFAULT_UPSTREAM_REPO,
    }
    if not isinstance(cfg, dict):
        return defaults
    raw = cfg.get("updates")
    if not isinstance(raw, dict) or not raw:
        return defaults
    out = dict(defaults)
    if "check_enabled" in raw and raw["check_enabled"] is not None:
        val = raw["check_enabled"]
        if isinstance(val, str):
            out["check_enabled"] = val.strip().lower() in ("1", "true", "yes", "on")
        else:
            out["check_enabled"] = bool(val)
    if "upstream_repo" in raw and raw["upstream_repo"] is not None:
        repo = str(raw["upstream_repo"]).strip().strip("/")
        if _UPSTREAM_REPO_RE.fullmatch(repo):
            out["upstream_repo"] = repo
    return out


# ---------------------------------------------------------------------------
# Metaswarm Master Orchestrator configuration & Master Policy loading
# ---------------------------------------------------------------------------

MASTER_POLICY_ENV_VAR = "CNS_MASTER_POLICY_PATH"
VALID_ORCHESTRATOR_LEADER_TYPES = ("human", "agent")
VALID_ORCHESTRATOR_ESCALATION_TARGETS = ("human", "parent_orchestrator")
# ``ack``: acknowledged [Budget Escalation] entries start the unclaimed clock at their
# Owner Inbox ``Acked At`` (pending entries still anchor at creation). ``escalation``:
# legacy behavior, only pending entries are watched.
VALID_UNCLAIMED_WATCHDOG_ANCHORS = ("ack", "escalation")
DEFAULT_UNCLAIMED_WATCHDOG_ANCHOR = "ack"
VALID_AUTHORITY_LEVELS = ("escalate_and_wait", "decide_and_notify", "auto_decide")


def _master_policy_env_override_allowed(allow_env_override: bool | None = None) -> bool:
    if allow_env_override is not None:
        return bool(allow_env_override)
    return bool(os.environ.get("PYTEST_CURRENT_TEST", "").strip())


def master_policy_path(*, allow_env_override: bool | None = None) -> Path:
    """Return path to optional user-level Master Policy YAML (``~/.cns/master_policy.yaml`` or legacy ``~/.eos/master_policy.yaml``)."""
    override = get_env(MASTER_POLICY_ENV_VAR, "EOS_MASTER_POLICY_PATH")
    if override:
        if _master_policy_env_override_allowed(allow_env_override):
            return Path(override).expanduser().resolve()
        warnings.warn(
            f"Ignoring {MASTER_POLICY_ENV_VAR} outside test mode; using default global master_policy.yaml",
            RuntimeWarning,
            stacklevel=2,
        )
    global_home = get_env("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME")
    if global_home:
        return (Path(global_home).expanduser().resolve() / "master_policy.yaml").resolve()
    return resolve_global_file("master_policy.yaml", for_write=False)


def load_master_policy(
    path: Path | str | None = None,
    *,
    allow_env_override: bool | None = None,
) -> dict[str, Any]:
    """Load optional user-level Master Policy YAML (``~/.eos/master_policy.yaml``).

    Returns ``{}`` when the file is absent; raises ``SwarmCNSConfigError`` when malformed.
    """
    target = (
        Path(path).expanduser().resolve()
        if path is not None
        else master_policy_path(allow_env_override=allow_env_override)
    )
    try:
        is_file = target.is_file()
    except PermissionError:
        if path is None:
            return {}
        raise
    if not is_file:
        return {}
    try:
        raw_text = target.read_text(encoding="utf-8")
    except PermissionError:
        if path is None:
            return {}
        raise
    except OSError as exc:
        raise SwarmCNSConfigError(f"Failed to read Master Policy at {target}: {exc}") from exc
    if not raw_text.strip():
        return {}
    try:
        loaded = yaml_safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise SwarmCNSConfigError(f"Invalid YAML in Master Policy {target}: {exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise SwarmCNSConfigError(f"Master Policy {target} must be a YAML mapping, got {type(loaded).__name__}")
    # Support either top-level fields or nested under `orchestrator:`
    nested = loaded.get("orchestrator")
    if isinstance(nested, dict) and len(loaded) == 1:
        return dict(nested)
    merged = dict(loaded)
    if isinstance(nested, dict):
        for k, v in nested.items():
            merged.setdefault(k, v)
    return merged


def _coerce_opt_bool(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    return bool(val)


def load_orchestrator_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Parse optional ``orchestrator:`` block with tool-agnostic solo/multi_user defaults.

    - ``multi_user`` mode: ``enabled`` defaults to ``True`` (conservative safe defaults).
    - ``solo`` mode: ``enabled`` defaults to ``False`` (zero overhead, 1-line opt-in ``enabled: true``).
    - 1-switch kill-switch: explicit ``orchestrator.enabled: false`` always disables orchestration.
    """
    multi_user = is_multi_user_mode(cfg)
    default_enabled = True if multi_user else False
    raw_orch = cfg.get("orchestrator") if isinstance(cfg, dict) else None
    raw = dict(raw_orch) if isinstance(raw_orch, dict) else {}

    explicit_enabled = _coerce_opt_bool(raw.get("enabled")) if "enabled" in raw else None
    enabled = explicit_enabled if explicit_enabled is not None else default_enabled

    leader_type = str(raw.get("leader_type") or "human").strip().lower()
    if leader_type not in VALID_ORCHESTRATOR_LEADER_TYPES:
        leader_type = "human"

    escalation_target = str(raw.get("escalation_target") or "human").strip().lower()
    if escalation_target not in VALID_ORCHESTRATOR_ESCALATION_TARGETS:
        escalation_target = "human"

    depth_raw = raw.get("max_escalation_depth", 3)
    explicit_max_depth = "max_escalation_depth" in raw and raw.get("max_escalation_depth") is not None
    try:
        max_depth = max(1, int(depth_raw)) if depth_raw is not None and not isinstance(depth_raw, bool) else 3
    except (TypeError, ValueError):
        max_depth = 3

    top_skeptic = dict(cfg.get("skeptic") or {}) if isinstance(cfg, dict) and isinstance(cfg.get("skeptic"), dict) else {}
    orch_skeptic = dict(raw.get("skeptic") or {}) if isinstance(raw.get("skeptic"), dict) else {}
    merged_skeptic = {**top_skeptic, **orch_skeptic}

    unclaimed_watchdog_minutes: float | None = None
    raw_uw = raw.get("unclaimed_watchdog")
    if isinstance(raw_uw, dict):
        uw_enabled = _coerce_opt_bool(raw_uw.get("enabled"))
        if uw_enabled is True:
            unclaimed_watchdog_minutes = _positive_finite_float(raw_uw.get("threshold_minutes")) or 30.0
        elif uw_enabled is None and raw_uw.get("threshold_minutes") is not None:
            unclaimed_watchdog_minutes = _positive_finite_float(raw_uw.get("threshold_minutes"))
    if "unclaimed_watchdog_minutes" in raw and raw["unclaimed_watchdog_minutes"] is not None:
        parsed_uw = _positive_finite_float(raw["unclaimed_watchdog_minutes"])
        if parsed_uw is not None:
            unclaimed_watchdog_minutes = parsed_uw

    anchor_raw = raw.get("unclaimed_watchdog_anchor")
    if anchor_raw is None and isinstance(raw_uw, dict):
        anchor_raw = raw_uw.get("anchor")
    unclaimed_watchdog_anchor = str(anchor_raw or "").strip().lower()
    if unclaimed_watchdog_anchor not in VALID_UNCLAIMED_WATCHDOG_ANCHORS:
        unclaimed_watchdog_anchor = DEFAULT_UNCLAIMED_WATCHDOG_ANCHOR

    return {
        "enabled": enabled,
        "explicit_enabled": explicit_enabled,
        "mode": "multi_user" if multi_user else "solo",
        "leader_type": leader_type,
        "leader_id": str(raw.get("leader_id") or "").strip(),
        "escalation_target": escalation_target,
        "parent_repo": str(raw.get("parent_repo") or "").strip() or None,
        "parent_channel": str(raw.get("parent_channel") or "").strip() or None,
        "parent_agent_id": str(raw.get("parent_agent_id") or "").strip() or None,
        "max_escalation_depth": max_depth,
        "explicit_max_escalation_depth": explicit_max_depth,
        "root_human_handle": str(raw.get("root_human_handle") or "").strip() or None,
        "default_ceiling": str(raw.get("default_ceiling") or "").strip().lower() or None,
        "authority_matrix": dict(raw.get("authority_matrix") or {}) if isinstance(raw.get("authority_matrix"), dict) else {},
        "circuit_breaker": dict(raw.get("circuit_breaker") or {}) if isinstance(raw.get("circuit_breaker"), dict) else {},
        "skeptic": merged_skeptic,
        "unclaimed_watchdog_minutes": unclaimed_watchdog_minutes,
        "unclaimed_watchdog_anchor": unclaimed_watchdog_anchor,
    }


DEFAULT_RECOMMENDED_PAIRINGS: dict[str, str] = {
    "google_gemini": "anthropic_claude",
    "anthropic_claude": "google_gemini",
    "openai": "anthropic_claude",
}


def load_skeptic_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Parse optional ``skeptic:`` (or ``orchestrator.skeptic:``) settings with safe opt-in defaults.

    Works in both ``solo`` and ``multi_user`` modes:
    - ``enabled``: explicit solo opt-in to run ``orchestrator skeptic`` without enabling the full orchestrator
    - ``auto_on_done``: opt-in (default ``False``) to run Skeptic QA automatically when a card transitions to ``done``
    - ``require_different_agent``: opt-in (default ``False``) to reject/flag self-audit when the skeptic matches the card worker
    - ``require_different_model_family``: opt-in (default ``False``) to enforce ``Writer != Auditor`` across model families
    - ``allow_unknown_model_family``: opt-in (default ``False``) to allow unrecognized custom model names
    - ``enforce_cross_model_attestation``: fail-closed (default ``True``) to reject declared family vs local tool conflicts
    - ``allowed_writer_models`` / ``allowed_auditor_models``: optional allowlists of model IDs or canonical families
    - ``recommended_auditor_model`` / ``recommended_pairings``: optional pairing hints surfaced on self-audit/same-family defects
    - ``preferred_model``: optional advisory model/provider name for independent skeptic/audit passes
    """
    defaults: dict[str, Any] = {
        "enabled": None,
        "auto_on_done": False,
        "require_different_agent": False,
        "require_different_model_family": False,
        "allow_unknown_model_family": False,
        "enforce_cross_model_attestation": True,
        "require_evidence_files": False,
        "preferred_model": "",
        "allowed_writer_models": [],
        "allowed_auditor_models": [],
        "recommended_auditor_model": None,
        "recommended_pairings": dict(DEFAULT_RECOMMENDED_PAIRINGS),
        "reopen_on_defect": True,
        "open_bug_on_defect": True,
        "require_acceptance_section": True,
        "require_test_run_record": True,
        "require_fresh_evidence": True,
    }
    if not isinstance(cfg, dict):
        return defaults
    top = cfg.get("skeptic")
    orch = cfg.get("orchestrator")
    orch_sk = orch.get("skeptic") if isinstance(orch, dict) else None
    merged_raw: dict[str, Any] = {}
    if isinstance(top, dict):
        merged_raw.update(top)
    if isinstance(orch_sk, dict):
        merged_raw.update(orch_sk)
    if not merged_raw:
        return defaults

    out = dict(defaults)
    for bkey in (
        "auto_on_done",
        "require_different_agent",
        "require_different_model_family",
        "allow_unknown_model_family",
        "enforce_cross_model_attestation",
        "require_evidence_files",
        "reopen_on_defect",
        "open_bug_on_defect",
        "require_acceptance_section",
        "require_test_run_record",
        "require_fresh_evidence",
    ):
        if bkey in merged_raw and merged_raw[bkey] is not None:
            coerced = _coerce_opt_bool(merged_raw[bkey])
            if coerced is not None:
                out[bkey] = coerced
    if "enabled" in merged_raw and merged_raw["enabled"] is not None:
        out["enabled"] = _coerce_opt_bool(merged_raw["enabled"])
    if "preferred_model" in merged_raw and merged_raw["preferred_model"] is not None:
        out["preferred_model"] = str(merged_raw["preferred_model"]).strip()
    if "recommended_auditor_model" in merged_raw:
        raw_rec = merged_raw["recommended_auditor_model"]
        out["recommended_auditor_model"] = str(raw_rec).strip() or None if raw_rec is not None else None
    for lkey in ("allowed_writer_models", "allowed_auditor_models"):
        if lkey in merged_raw and merged_raw[lkey] is not None:
            raw_list = merged_raw[lkey]
            if isinstance(raw_list, (list, tuple)):
                out[lkey] = [str(item).strip() for item in raw_list if item is not None and str(item).strip()]
    if "recommended_pairings" in merged_raw and merged_raw["recommended_pairings"] is not None:
        raw_pairings = merged_raw["recommended_pairings"]
        if isinstance(raw_pairings, dict):
            parsed_pairings: dict[str, Any] = {}
            for pk, pv in raw_pairings.items():
                if pk is None or pv is None:
                    continue
                k_clean = str(pk).strip()
                if not k_clean:
                    continue
                if isinstance(pv, (list, tuple)):
                    parsed_pairings[k_clean] = [str(x).strip() for x in pv if x is not None and str(x).strip()]
                else:
                    v_clean = str(pv).strip()
                    if v_clean:
                        parsed_pairings[k_clean] = v_clean
            out["recommended_pairings"] = parsed_pairings
        elif isinstance(raw_pairings, (list, tuple)):
            out["recommended_pairings"] = list(raw_pairings)
    return out


def validate_skeptic_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``skeptic:`` and ``orchestrator.skeptic:`` blocks."""
    if cfg is None or not isinstance(cfg, dict):
        return []
    errors: list[str] = []
    blocks: list[tuple[str, Any]] = []
    if "skeptic" in cfg and cfg["skeptic"] is not None:
        blocks.append(("skeptic", cfg["skeptic"]))
    orch = cfg.get("orchestrator")
    if isinstance(orch, dict) and "skeptic" in orch and orch["skeptic"] is not None:
        blocks.append(("orchestrator.skeptic", orch["skeptic"]))
    bool_keys = (
        "enabled",
        "auto_on_done",
        "require_different_agent",
        "require_different_model_family",
        "allow_unknown_model_family",
        "enforce_cross_model_attestation",
        "require_evidence_files",
        "reopen_on_defect",
        "open_bug_on_defect",
        "require_acceptance_section",
        "require_test_run_record",
        "require_fresh_evidence",
    )
    for label, blk in blocks:
        if not isinstance(blk, dict):
            errors.append(f"{label} must be a mapping")
            continue
        for bk in bool_keys:
            if bk in blk and blk[bk] is not None and not isinstance(blk[bk], bool):
                errors.append(f"{label}.{bk} must be a boolean")
        if "preferred_model" in blk and blk["preferred_model"] is not None and not isinstance(blk["preferred_model"], str):
            errors.append(f"{label}.preferred_model must be a string")
        if (
            "recommended_auditor_model" in blk
            and blk["recommended_auditor_model"] is not None
            and not isinstance(blk["recommended_auditor_model"], str)
        ):
            errors.append(f"{label}.recommended_auditor_model must be a string or null")
        for lkey in ("allowed_writer_models", "allowed_auditor_models"):
            if lkey in blk and blk[lkey] is not None:
                val = blk[lkey]
                if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
                    errors.append(f"{label}.{lkey} must be a list of non-empty strings")
        if "recommended_pairings" in blk and blk["recommended_pairings"] is not None:
            rp = blk["recommended_pairings"]
            if isinstance(rp, dict):
                for pk, pv in rp.items():
                    if not isinstance(pk, str) or not pk.strip():
                        errors.append(f"{label}.recommended_pairings keys must be non-empty strings")
                    elif isinstance(pv, list):
                        if not all(isinstance(x, str) and x.strip() for x in pv):
                            errors.append(f"{label}.recommended_pairings[{pk!r}] list items must be non-empty strings")
                    elif not isinstance(pv, str) or not pv.strip():
                        errors.append(f"{label}.recommended_pairings[{pk!r}] must be a non-empty string or list of strings")
            elif isinstance(rp, list):
                for item in rp:
                    if isinstance(item, (list, tuple)):
                        if len(item) != 2 or not all(isinstance(x, str) and x.strip() for x in item):
                            errors.append(f"{label}.recommended_pairings list pairs must be 2 non-empty strings")
                    elif isinstance(item, dict):
                        if not item:
                            errors.append(f"{label}.recommended_pairings dict entries must be non-empty")
                    else:
                        errors.append(f"{label}.recommended_pairings list entries must be [writer, auditor] pairs or mappings")
            else:
                errors.append(f"{label}.recommended_pairings must be a mapping or list")
    return errors


def validate_pr_proof_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``pr_proof:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("pr_proof")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["pr_proof must be a mapping"]

    errors: list[str] = []
    bool_keys = (
        "strict_scope",
        "require_scope_within_owns_paths",
        "require_cross_model",
        "require_head_match",
        "allow_unlinked_prs",
        "case_insensitive",
        "require_signed_commits",
        "require_verified",
        "require_acceptance_unchanged",
        "strict_test_weakening",
        "fail_on_test_weakening",
    )
    int_keys = ("max_changed_files", "max_changed_lines")
    known_keys = set(bool_keys) | set(int_keys) | {"allowed_unowned_globs"}
    unknown = sorted(k for k in raw if str(k) not in known_keys)
    if unknown:
        errors.append(f"pr_proof has unknown key(s): {', '.join(str(k) for k in unknown)}")
    for bk in bool_keys:
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"pr_proof.{bk} must be a boolean")
    for ik in int_keys:
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < 0:
                errors.append(f"pr_proof.{ik} must be a non-negative integer")
    if "allowed_unowned_globs" in raw and raw["allowed_unowned_globs"] is not None:
        globs = raw["allowed_unowned_globs"]
        if not isinstance(globs, list) or not all(isinstance(g, str) and g.strip() for g in globs):
            errors.append("pr_proof.allowed_unowned_globs must be a list of non-empty glob strings")
        else:
            for g in globs:
                norm_g = g.strip().replace("\\", "/")
                if norm_g.startswith("/") or ".." in Path(norm_g).parts:
                    errors.append(f"pr_proof.allowed_unowned_globs entry {g!r} must be a repo-relative path without '..'")
    return errors


def validate_orchestrator_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``orchestrator:`` block and return human-readable error strings."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("orchestrator")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["orchestrator must be a mapping"]

    errors: list[str] = []
    if "enabled" in raw and raw["enabled"] is not None and not isinstance(raw["enabled"], bool):
        errors.append("orchestrator.enabled must be a boolean")

    if "leader_type" in raw and raw["leader_type"] is not None:
        lt = str(raw["leader_type"]).strip().lower()
        if lt not in VALID_ORCHESTRATOR_LEADER_TYPES:
            errors.append(
                f"orchestrator.leader_type {lt!r} is invalid (expected {', '.join(VALID_ORCHESTRATOR_LEADER_TYPES)})"
            )

    if "escalation_target" in raw and raw["escalation_target"] is not None:
        et = str(raw["escalation_target"]).strip().lower()
        if et not in VALID_ORCHESTRATOR_ESCALATION_TARGETS:
            errors.append(
                f"orchestrator.escalation_target {et!r} is invalid "
                f"(expected {', '.join(VALID_ORCHESTRATOR_ESCALATION_TARGETS)})"
            )

    if "max_escalation_depth" in raw and raw["max_escalation_depth"] is not None:
        val = raw["max_escalation_depth"]
        if isinstance(val, bool) or not isinstance(val, int) or val < 1:
            errors.append("orchestrator.max_escalation_depth must be an integer >= 1")

    if "default_ceiling" in raw and raw["default_ceiling"] is not None:
        dc = str(raw["default_ceiling"]).strip().lower()
        if dc and dc not in VALID_AUTHORITY_LEVELS:
            errors.append(
                f"orchestrator.default_ceiling {dc!r} is invalid "
                f"(expected {', '.join(VALID_AUTHORITY_LEVELS)})"
            )

    matrix = raw.get("authority_matrix")
    if matrix is not None:
        if not isinstance(matrix, dict):
            errors.append("orchestrator.authority_matrix must be a mapping")
        else:
            for k, v in matrix.items():
                lvl = str(v or "").strip().lower()
                if lvl not in VALID_AUTHORITY_LEVELS:
                    errors.append(
                        f"orchestrator.authority_matrix[{k!r}] = {v!r} is invalid "
                        f"(expected {', '.join(VALID_AUTHORITY_LEVELS)})"
                    )
    if "unclaimed_watchdog_minutes" in raw and raw["unclaimed_watchdog_minutes"] is not None:
        uwm = raw["unclaimed_watchdog_minutes"]
        if isinstance(uwm, bool) or not isinstance(uwm, (int, float)) or not math.isfinite(float(uwm)) or float(uwm) <= 0:
            errors.append("orchestrator.unclaimed_watchdog_minutes must be a positive finite number")
    for anchor_val, anchor_label in (
        (raw.get("unclaimed_watchdog_anchor"), "orchestrator.unclaimed_watchdog_anchor"),
        (
            raw["unclaimed_watchdog"].get("anchor") if isinstance(raw.get("unclaimed_watchdog"), dict) else None,
            "orchestrator.unclaimed_watchdog.anchor",
        ),
    ):
        if anchor_val is not None and str(anchor_val).strip().lower() not in VALID_UNCLAIMED_WATCHDOG_ANCHORS:
            errors.append(
                f"{anchor_label} = {anchor_val!r} is invalid "
                f"(expected {', '.join(VALID_UNCLAIMED_WATCHDOG_ANCHORS)})"
            )
    if "unclaimed_watchdog" in raw and raw["unclaimed_watchdog"] is not None:
        uw = raw["unclaimed_watchdog"]
        if not isinstance(uw, dict):
            errors.append("orchestrator.unclaimed_watchdog must be a mapping")
        else:
            if "enabled" in uw and uw["enabled"] is not None and not isinstance(uw["enabled"], bool):
                errors.append("orchestrator.unclaimed_watchdog.enabled must be a boolean")
            if "threshold_minutes" in uw and uw["threshold_minutes"] is not None:
                tm = uw["threshold_minutes"]
                if isinstance(tm, bool) or not isinstance(tm, (int, float)) or not math.isfinite(float(tm)) or float(tm) <= 0:
                    errors.append("orchestrator.unclaimed_watchdog.threshold_minutes must be a positive finite number")
    return errors


# ---------------------------------------------------------------------------
# v1.7.0 Autopilot, Reflex & Budget-Pacing Declarative Config & Clamping
# ---------------------------------------------------------------------------

DEFAULT_AUTOPILOT_PROFILE = "basic"
DEFAULT_AUTOPILOT_MAX_WORKERS = 1
DEFAULT_AUTOPILOT_IDLE_TIMEOUT_SECONDS = 120.0
MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS = 86400.0
DEFAULT_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD = 25
MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD = 500
DEFAULT_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS = 60.0
MAX_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS = 3600.0
DEFAULT_MAX_CONSECUTIVE_FAILURES = 3
MIN_MAX_CONSECUTIVE_FAILURES = 1
MAX_MAX_CONSECUTIVE_FAILURES = 20
DEFAULT_REFLEX_MAX_HOPS = 3
MIN_REFLEX_MAX_HOPS = 1
MAX_REFLEX_MAX_HOPS = 20
DEFAULT_REFLEX_COOLDOWN_SECONDS = 60
MIN_REFLEX_COOLDOWN_SECONDS = 0
MAX_REFLEX_COOLDOWN_SECONDS = 86400
DEFAULT_REFLEX_SLOT_CAP = 4
MIN_REFLEX_SLOT_CAP = 1
MAX_REFLEX_SLOT_CAP = 64
DEFAULT_REFLEX_STALE_CLAIM_SECONDS = 1800
DEFAULT_BUDGET_DAILY_CAP_USD = 20.0
DEFAULT_BUDGET_AMBER_PCT = 0.60
DEFAULT_BUDGET_ORANGE_PCT = 0.80
DEFAULT_BUDGET_RED_PCT = 0.95

VALID_COGNITIVE_METHODOLOGY_MODES: tuple[str, ...] = ("off", "recommend_only", "auto_spawn")
_COGNITIVE_MODE_ORDER: dict[str, int] = {"off": 0, "recommend_only": 1, "auto_spawn": 2}
VALID_COGNITIVE_BUDGET_ZONES: tuple[str, ...] = ("green", "amber", "yellow", "orange", "red")
_COGNITIVE_BUDGET_ZONE_RANK: dict[str, int] = {
    "green": 0,
    "amber": 1,
    "yellow": 1,
    "orange": 2,
    "red": 3,
}
DEFAULT_AUTOPILOT_COGNITIVE_METHODOLOGIES: dict[str, Any] = {
    "mode": "recommend_only",
    "require_budget_zone": "green",
    "min_rewinds_before_breakthrough": 2,
    "max_panels_per_epic": 2,
    "max_breakthroughs_per_epic": 2,
    "max_designs_per_epic": 2,
    "allowed_methodologies": [
        "breakthrough-discovery",
        "dialectical-panel",
        "rigorous-design-loop",
    ],
}
VALID_AUTOPILOT_REPORTING_SCHEDULES: tuple[str, ...] = (
    "off",
    "hourly",
    "daily",
    "custom_minutes",
)
MIN_AUTOPILOT_REPORTING_CUSTOM_MINUTES: int = 5
MAX_AUTOPILOT_REPORTING_CUSTOM_MINUTES: int = 10080
MIN_AUTOPILOT_REPORTING_HISTORY_LIMIT: int = 50
MAX_AUTOPILOT_REPORTING_HISTORY_LIMIT: int = 2000
DEFAULT_AUTOPILOT_REPORTING: dict[str, Any] = {
    "on_blocker_or_question": True,
    "on_goal_complete": True,
    "on_task_complete": False,
    "schedule": "daily",
    "custom_minutes": None,
    "post_to_board": False,
    "render_tracked_status_md": False,
    "webhook_digest": False,
    "history_limit": 200,
}


def _clamp_int_bound(raw: Any, *, default: int, minimum: int, maximum: int) -> int:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, val))


def _nonneg_finite_float(raw: Any, *, default: float, maximum: float) -> float:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val) or val < 0.0:
        return default
    return min(maximum, val)


def _clamp_stall_float(repo_val: float, mp_raw: Any, *, maximum: float) -> float:
    """Monotonically tighten a non-negative timeout where 0 means disabled."""
    if mp_raw is None or isinstance(mp_raw, bool):
        return repo_val
    try:
        mp_val = float(mp_raw)
    except (TypeError, ValueError):
        return repo_val
    if not math.isfinite(mp_val) or mp_val < 0.0:
        return repo_val
    mp_clamped = min(maximum, mp_val)
    if mp_clamped == 0.0:
        return repo_val
    if repo_val == 0.0:
        return mp_clamped
    return min(repo_val, mp_clamped)


def _clamp_stall_int(repo_val: int, mp_raw: Any, *, maximum: int) -> int:
    """Monotonically tighten a non-negative threshold where 0 means disabled."""
    if mp_raw is None or isinstance(mp_raw, bool):
        return repo_val
    try:
        mp_val = int(mp_raw)
    except (TypeError, ValueError):
        return repo_val
    if mp_val < 0:
        return repo_val
    mp_clamped = min(maximum, mp_val)
    if mp_clamped == 0:
        return repo_val
    if repo_val == 0:
        return mp_clamped
    return min(repo_val, mp_clamped)


def _load_runner_stall_overrides(
    ap: Mapping[str, Any],
    mp_srcs: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    raw_ro = ap.get("runner_overrides")
    overrides: dict[str, dict[str, Any]] = {}
    if isinstance(raw_ro, Mapping):
        for rname, rcfg in raw_ro.items():
            clean_name = str(rname or "").strip()
            if not clean_name or not isinstance(rcfg, Mapping):
                continue
            entry: dict[str, Any] = {}
            if "idle_timeout_seconds" in rcfg and rcfg["idle_timeout_seconds"] is not None:
                entry["idle_timeout_seconds"] = _nonneg_finite_float(
                    rcfg["idle_timeout_seconds"],
                    default=DEFAULT_AUTOPILOT_IDLE_TIMEOUT_SECONDS,
                    maximum=MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS,
                )
            if "repeat_output_threshold" in rcfg and rcfg["repeat_output_threshold"] is not None:
                entry["repeat_output_threshold"] = _clamp_int_bound(
                    rcfg["repeat_output_threshold"],
                    default=DEFAULT_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD,
                    minimum=0,
                    maximum=MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD,
                )
            if "repeat_output_window_seconds" in rcfg and rcfg["repeat_output_window_seconds"] is not None:
                win_v = _positive_finite_float(rcfg["repeat_output_window_seconds"])
                if win_v is not None:
                    entry["repeat_output_window_seconds"] = max(1.0, min(MAX_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS, win_v))
            if entry:
                overrides[clean_name] = entry
    for mp_src in mp_srcs:
        mp_ro = mp_src.get("runner_overrides") if isinstance(mp_src, Mapping) else None
        if not isinstance(mp_ro, Mapping):
            continue
        for rname, rcfg in mp_ro.items():
            clean_name = str(rname or "").strip()
            if not clean_name or not isinstance(rcfg, Mapping):
                continue
            cur = overrides.setdefault(clean_name, {})
            if "idle_timeout_seconds" in rcfg and rcfg["idle_timeout_seconds"] is not None:
                base_idle = float(cur.get("idle_timeout_seconds", DEFAULT_AUTOPILOT_IDLE_TIMEOUT_SECONDS))
                cur["idle_timeout_seconds"] = _clamp_stall_float(
                    base_idle,
                    rcfg["idle_timeout_seconds"],
                    maximum=MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS,
                )
            if "repeat_output_threshold" in rcfg and rcfg["repeat_output_threshold"] is not None:
                base_rep = int(cur.get("repeat_output_threshold", DEFAULT_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD))
                cur["repeat_output_threshold"] = _clamp_stall_int(
                    base_rep,
                    rcfg["repeat_output_threshold"],
                    maximum=MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD,
                )
            if "repeat_output_window_seconds" in rcfg and rcfg["repeat_output_window_seconds"] is not None:
                mp_win = _positive_finite_float(rcfg["repeat_output_window_seconds"])
                if mp_win is not None:
                    clamped_win = max(1.0, min(MAX_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS, mp_win))
                    cur["repeat_output_window_seconds"] = min(
                        float(cur.get("repeat_output_window_seconds", DEFAULT_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS)),
                        clamped_win,
                    )
    return overrides


def _positive_finite_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0.0:
        return None
    return val


def _fraction_float(raw: Any, *, default: float) -> float:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val) or val <= 0.0:
        return default
    if val > 1.0:
        return 1.0
    return val


def _raw_master_policy_path(*, allow_env_override: bool | None = None) -> Path:
    override = get_env(MASTER_POLICY_ENV_VAR, "EOS_MASTER_POLICY_PATH")
    if override and _master_policy_env_override_allowed(allow_env_override):
        return Path(override).expanduser()
    global_home = get_env("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME")
    if global_home:
        return Path(global_home).expanduser() / "master_policy.yaml"
    canonical = Path.home() / ".cns" / "master_policy.yaml"
    try:
        if canonical.exists() or canonical.is_symlink():
            return canonical
    except PermissionError:
        return canonical
    legacy = Path.home() / ".eos" / "master_policy.yaml"
    try:
        if legacy.exists() or legacy.is_symlink():
            return legacy
    except PermissionError:
        return canonical
    return canonical


def _resolve_master_policy_for_clamp(
    master_policy: dict[str, Any] | None,
    *,
    allow_env_override: bool | None = None,
) -> dict[str, Any]:
    if master_policy is not None:
        return dict(master_policy) if isinstance(master_policy, dict) else {}
    raw_mp = _raw_master_policy_path(allow_env_override=allow_env_override)
    # Reject symlinked leaf OR symlinked CNS_GLOBAL_HOME / ~/.cns / ~/.eos parent directory.
    check_dirs: list[Path] = [raw_mp.parent]
    global_home = get_env("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME")
    if global_home:
        check_dirs.append(Path(global_home).expanduser())
    else:
        check_dirs.append(Path.home() / ".cns")
        check_dirs.append(Path.home() / ".eos")
    for cand in check_dirs:
        try:
            cand_sym = os.path.islink(str(cand)) or cand.is_symlink()
        except PermissionError:
            cand_sym = False
        if cand_sym:
            raise SwarmCNSConfigError(f"Refusing symlinked Master Policy directory at {cand}")
    try:
        raw_sym = os.path.islink(str(raw_mp)) or raw_mp.is_symlink()
    except PermissionError:
        raw_sym = False
    if raw_sym:
        raise SwarmCNSConfigError(f"Refusing symlinked Master Policy at {raw_mp}")
    return load_master_policy(allow_env_override=allow_env_override)


VALID_PRIVACY_POSTURES: tuple[str, ...] = (
    "public",
    "private_may_publish",
    "private_team",
    "local_only",
)


def load_master_privacy_config(
    posture: str | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
    allow_env_override: bool | None = None,
) -> dict[str, Any]:
    """Resolve posture-scoped ``defaults_by_posture`` and monotonic ``hard_floor`` from Master Policy."""
    mp = _resolve_master_policy_for_clamp(master_policy, allow_env_override=allow_env_override)
    raw_priv = mp.get("privacy")
    priv = dict(raw_priv) if isinstance(raw_priv, dict) else {}
    defaults_map = priv.get("defaults_by_posture")
    posture_defaults: dict[str, Any] = {}
    if isinstance(defaults_map, dict) and posture:
        clean_p = str(posture).strip().lower()
        if isinstance(defaults_map.get(clean_p), dict):
            posture_defaults = dict(defaults_map[clean_p])
    hard_floor = dict(priv.get("hard_floor")) if isinstance(priv.get("hard_floor"), dict) else {}
    legacy_priv = {k: v for k, v in priv.items() if k not in ("defaults_by_posture", "hard_floor")}
    return {
        "defaults_by_posture": posture_defaults,
        "hard_floor": hard_floor,
        "privacy": legacy_priv,
    }


def validate_privacy_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``privacy:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("privacy")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["privacy must be a mapping"]
    errors: list[str] = []
    if "repo_posture" in raw and raw["repo_posture"] is not None:
        rp = raw["repo_posture"]
        if not isinstance(rp, str) or rp.strip().lower() not in VALID_PRIVACY_POSTURES:
            errors.append(
                f"privacy.repo_posture must be one of {', '.join(VALID_PRIVACY_POSTURES)}"
            )
    for bk in ("auto_redirect_enabled", "strict_pinning"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"privacy.{bk} must be a boolean")
    for lk in (
        "force_private_categories",
        "force_private_streams",
        "force_private_tags",
        "private_departments",
        "allowed_public_emails",
    ):
        if lk in raw and raw[lk] is not None:
            lv = raw[lk]
            if not isinstance(lv, list) or not all(isinstance(x, str) and x.strip() for x in lv):
                errors.append(f"privacy.{lk} must be a list of non-empty strings")
    return errors


def load_autopilot_config(
    cfg: dict[str, Any] | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``autopilot:`` block with opt-in disabled defaults and monotonic clamping.

    Autopilot is strictly opt-in (``enabled: False`` by default) and can only be tightened
    by ``master_policy.yaml`` (never loosened).
    """
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_ap = raw_cfg.get("autopilot")
    ap = dict(raw_ap) if isinstance(raw_ap, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_ap_raw = mp.get("autopilot")
    mp_ap = dict(mp_ap_raw) if isinstance(mp_ap_raw, dict) else {}

    in_modules = "autopilot" in enabled_modules(config=raw_cfg) if raw_cfg else False
    explicit_enabled = _coerce_opt_bool(ap.get("enabled")) if "enabled" in ap and ap.get("enabled") is not None else None
    if explicit_enabled is False:
        enabled = False
    elif explicit_enabled is True or in_modules:
        enabled = True
    else:
        enabled = False

    # Master policy monotonic enabled clamp (can only disable; neither nested nor top-level shadows)
    for mp_src in (mp_ap, mp):
        if "enabled" in mp_src and mp_src.get("enabled") is not None:
            if _coerce_opt_bool(mp_src.get("enabled")) is False:
                enabled = False

    profile = DEFAULT_AUTOPILOT_PROFILE
    raw_prof = ap.get("profile")
    if isinstance(raw_prof, str):
        clean_prof = raw_prof.strip()
        if clean_prof and "/" not in clean_prof and "\\" not in clean_prof and ".." not in clean_prof:
            profile = clean_prof

    max_workers = _clamp_int_bound(ap.get("max_workers"), default=DEFAULT_AUTOPILOT_MAX_WORKERS, minimum=1, maximum=64)
    for mp_src in (mp_ap, mp):
        if "max_workers" in mp_src and mp_src["max_workers"] is not None:
            mp_mw = _clamp_int_bound(mp_src["max_workers"], default=max_workers, minimum=1, maximum=64)
            max_workers = min(max_workers, mp_mw)

    req_wt = True
    if "require_worktree_isolation" in ap and ap["require_worktree_isolation"] is not None:
        coerced_wt = _coerce_opt_bool(ap["require_worktree_isolation"])
        if coerced_wt is not None:
            req_wt = coerced_wt
    for mp_src in (mp_ap, mp):
        if mp_src.get("require_worktree_isolation") is True:
            req_wt = True

    allow_spi = True
    if "allow_spi_plugins" in ap and ap["allow_spi_plugins"] is not None:
        coerced_spi = _coerce_opt_bool(ap["allow_spi_plugins"])
        if coerced_spi is not None:
            allow_spi = coerced_spi
    for mp_src in (mp_ap, mp):
        if mp_src.get("allow_spi_plugins") is False:
            allow_spi = False

    cap_candidates: list[float] = []
    for src in (ap, mp_ap, mp):
        for key in ("daily_cap_usd", "max_daily_cap_usd", "max_daily_cost_usd"):
            cand = _positive_finite_float(src.get(key))
            if cand is not None:
                cap_candidates.append(cand)
    daily_cap_usd = min(cap_candidates) if cap_candidates else None

    _DENY_KEYS = ("deny", "denied_capabilities", "deny_capabilities")
    deny_caps: set[str] = set()
    for src in (ap, mp_ap, mp):
        for _k in _DENY_KEYS:
            if _k in src and src[_k] is not None:
                deny_caps.update(_normalize_str_list(src[_k], lowercase=True))

    _ALLOW_KEYS = ("allow", "allow_capabilities", "allowed_capabilities")
    ap_has_allow = False
    allow_caps: list[str] = []
    for _k in _ALLOW_KEYS:
        if _k in ap and ap[_k] is not None:
            cur_ap_allow = _normalize_str_list(ap[_k], lowercase=True)
            if not ap_has_allow:
                allow_caps = cur_ap_allow
                ap_has_allow = True
            else:
                allow_caps = [c for c in allow_caps if c in cur_ap_allow]

    mp_has_allow = False
    mp_allow_list: list[str] = []
    for mp_src in (mp_ap, mp):
        for _k in _ALLOW_KEYS:
            if _k in mp_src and mp_src[_k] is not None:
                cur_mp_allow = _normalize_str_list(mp_src[_k], lowercase=True)
                if not mp_has_allow:
                    mp_allow_list = cur_mp_allow
                    mp_has_allow = True
                else:
                    mp_allow_list = [c for c in mp_allow_list if c in cur_mp_allow]

    if mp_has_allow:
        if ap_has_allow:
            allow_caps = [c for c in allow_caps if c in mp_allow_list]
        else:
            allow_caps = list(mp_allow_list)
    if deny_caps:
        allow_caps = [c for c in allow_caps if c not in deny_caps]

    cognitive_methodologies = _load_cognitive_methodologies_config(ap, mp_ap, mp)
    reporting = load_autopilot_reporting_config({"autopilot": ap}, master_policy=mp)

    idle_timeout_seconds = _nonneg_finite_float(
        ap.get("idle_timeout_seconds"),
        default=DEFAULT_AUTOPILOT_IDLE_TIMEOUT_SECONDS,
        maximum=MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS,
    )
    repeat_output_threshold = _clamp_int_bound(
        ap.get("repeat_output_threshold"),
        default=DEFAULT_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD,
        minimum=0,
        maximum=MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD,
    )
    win_cand = _positive_finite_float(ap.get("repeat_output_window_seconds"))
    repeat_output_window_seconds = (
        max(1.0, min(MAX_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS, win_cand))
        if win_cand is not None
        else DEFAULT_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS
    )
    max_consecutive_failures = _clamp_int_bound(
        ap.get("max_consecutive_failures"),
        default=DEFAULT_MAX_CONSECUTIVE_FAILURES,
        minimum=MIN_MAX_CONSECUTIVE_FAILURES,
        maximum=MAX_MAX_CONSECUTIVE_FAILURES,
    )
    mp_v2 = mp.get("autopilot_v2") if isinstance(mp.get("autopilot_v2"), dict) else {}
    for mp_src in (mp_ap, mp_v2, mp):
        if "idle_timeout_seconds" in mp_src:
            idle_timeout_seconds = _clamp_stall_float(
                idle_timeout_seconds,
                mp_src.get("idle_timeout_seconds"),
                maximum=MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS,
            )
        if "repeat_output_threshold" in mp_src:
            repeat_output_threshold = _clamp_stall_int(
                repeat_output_threshold,
                mp_src.get("repeat_output_threshold"),
                maximum=MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD,
            )
        mp_win = _positive_finite_float(mp_src.get("repeat_output_window_seconds"))
        if mp_win is not None:
            repeat_output_window_seconds = min(
                repeat_output_window_seconds,
                max(1.0, min(MAX_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS, mp_win)),
            )
        if "max_consecutive_failures" in mp_src and mp_src["max_consecutive_failures"] is not None:
            mp_mcf = _clamp_int_bound(
                mp_src["max_consecutive_failures"],
                default=max_consecutive_failures,
                minimum=MIN_MAX_CONSECUTIVE_FAILURES,
                maximum=MAX_MAX_CONSECUTIVE_FAILURES,
            )
            max_consecutive_failures = min(max_consecutive_failures, mp_mcf)

    runner_overrides = _load_runner_stall_overrides(ap, (mp_ap, mp_v2, mp))
    multi_user_cfg = load_autopilot_multi_user_config(raw_cfg, master_policy=mp)

    return {
        "enabled": enabled,
        "explicit_enabled": explicit_enabled,
        "profile": profile,
        "max_workers": max_workers,
        "require_worktree_isolation": req_wt,
        "allow_spi_plugins": allow_spi,
        "daily_cap_usd": daily_cap_usd,
        "allow_capabilities": allow_caps,
        "deny_capabilities": sorted(deny_caps),
        "cognitive_methodologies": cognitive_methodologies,
        "reporting": reporting,
        "multi_user": multi_user_cfg,
        "idle_timeout_seconds": idle_timeout_seconds,
        "repeat_output_threshold": repeat_output_threshold,
        "repeat_output_window_seconds": repeat_output_window_seconds,
        "max_consecutive_failures": max_consecutive_failures,
        "runner_overrides": runner_overrides,
    }


def load_autopilot_multi_user_config(
    cfg: dict[str, Any] | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Load ``autopilot.multi_user`` settings with solo/multi_user defaults and monotonic clamping."""
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    multi_user_mode = is_multi_user_mode(raw_cfg)
    raw_ap = raw_cfg.get("autopilot")
    ap = dict(raw_ap) if isinstance(raw_ap, dict) else {}
    raw_mu = ap.get("multi_user")
    mu = dict(raw_mu) if isinstance(raw_mu, dict) else {}

    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_ap = dict(mp.get("autopilot")) if isinstance(mp.get("autopilot"), dict) else {}
    mp_mu = dict(mp_ap.get("multi_user")) if isinstance(mp_ap.get("multi_user"), dict) else {}

    explicit_sync = _coerce_opt_bool(mu.get("board_sync_on_wave")) if "board_sync_on_wave" in mu else None
    board_sync_on_wave = bool(multi_user_mode) if explicit_sync is None else bool(explicit_sync)
    for mp_src in (mp_mu, mp_ap, mp):
        if mp_src.get("board_sync_on_wave") is True:
            board_sync_on_wave = True

    raw_remote = mu.get("board_sync_remote")
    board_sync_remote = "origin"
    if isinstance(raw_remote, str) and raw_remote.strip():
        cand = raw_remote.strip()
        if _SAFE_LEASE_REMOTE_RE.fullmatch(cand) and ".." not in cand:
            board_sync_remote = cand

    return {
        "board_sync_on_wave": board_sync_on_wave,
        "board_sync_remote": board_sync_remote,
    }


def _extract_reporting_block(raw_cfg: Mapping[str, Any]) -> dict[str, Any]:
    if "autopilot" in raw_cfg:
        ap = raw_cfg.get("autopilot")
        if isinstance(ap, Mapping) and isinstance(ap.get("reporting"), Mapping):
            return dict(ap["reporting"])
        return {}
    if "reporting" in raw_cfg:
        rep = raw_cfg.get("reporting")
        return dict(rep) if isinstance(rep, Mapping) else {}
    return dict(raw_cfg)


def load_autopilot_reporting_config(
    repo_root: Path | str | Mapping[str, Any] | None = None,
    *,
    cfg: Mapping[str, Any] | None = None,
    master_policy: dict[str, Any] | None = None,
    once: bool | None = None,
) -> dict[str, Any]:
    """Load ``autopilot.reporting`` settings with defaults and monotonic ``master_policy.yaml`` clamping."""
    if cfg is not None:
        raw_cfg: Mapping[str, Any] = cfg
    elif isinstance(repo_root, Mapping):
        raw_cfg = repo_root
    elif repo_root is not None:
        raw_cfg = load_repo_config(repo_root=Path(repo_root).expanduser())
    else:
        raw_cfg = {}

    rep = _extract_reporting_block(raw_cfg)
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_ap_raw = mp.get("autopilot")
    mp_ap = dict(mp_ap_raw) if isinstance(mp_ap_raw, Mapping) else {}
    mp_rep_raw = mp_ap.get("reporting") if isinstance(mp_ap.get("reporting"), Mapping) else mp.get("autopilot_reporting")
    mp_rep = dict(mp_rep_raw) if isinstance(mp_rep_raw, Mapping) else {}

    def _bool_val(key: str, default: bool) -> bool:
        if key in rep and rep[key] is not None:
            coerced = _coerce_opt_bool(rep[key])
            if coerced is not None:
                return coerced
        return default

    on_blocker_or_question = _bool_val("on_blocker_or_question", True)
    on_goal_complete = _bool_val("on_goal_complete", True)
    on_task_complete = _bool_val("on_task_complete", False)
    post_to_board = _bool_val("post_to_board", False)
    render_tracked_status_md = _bool_val("render_tracked_status_md", False)
    webhook_digest = _bool_val("webhook_digest", False)

    # Monotonic policy clamping on boolean flags
    if _coerce_opt_bool(mp_rep.get("on_blocker_or_question")) is True:
        on_blocker_or_question = True
    if _coerce_opt_bool(mp_rep.get("on_goal_complete")) is True:
        on_goal_complete = True
    if _coerce_opt_bool(mp_rep.get("on_task_complete")) is False:
        on_task_complete = False
    if _coerce_opt_bool(mp_rep.get("post_to_board")) is False:
        post_to_board = False
    if _coerce_opt_bool(mp_rep.get("render_tracked_status_md")) is False:
        render_tracked_status_md = False
    if _coerce_opt_bool(mp_rep.get("webhook_digest")) is False:
        webhook_digest = False

    default_schedule = "off" if once is True else "daily"
    raw_sched = rep.get("schedule")
    if isinstance(raw_sched, str) and raw_sched.strip().lower() in VALID_AUTOPILOT_REPORTING_SCHEDULES:
        schedule = raw_sched.strip().lower()
    else:
        schedule = default_schedule

    mp_sched_raw = mp_rep.get("schedule")
    if isinstance(mp_sched_raw, str) and mp_sched_raw.strip().lower() == "off":
        schedule = "off"

    custom_minutes: int | None = None
    if schedule == "custom_minutes":
        custom_minutes = _clamp_int_bound(
            rep.get("custom_minutes"),
            default=60,
            minimum=MIN_AUTOPILOT_REPORTING_CUSTOM_MINUTES,
            maximum=MAX_AUTOPILOT_REPORTING_CUSTOM_MINUTES,
        )

    # Monotonic policy floor on reporting cadence (can only clamp interval upward).
    policy_min_candidates: list[int] = []
    for k in ("policy_min_minutes", "min_custom_minutes", "min_minutes", "custom_minutes"):
        val = mp_rep.get(k)
        if val is not None and not isinstance(val, bool):
            try:
                ival = int(val)
                if ival > 0:
                    policy_min_candidates.append(
                        max(
                            MIN_AUTOPILOT_REPORTING_CUSTOM_MINUTES,
                            min(MAX_AUTOPILOT_REPORTING_CUSTOM_MINUTES, ival),
                        )
                    )
            except (TypeError, ValueError):
                pass
    if policy_min_candidates and schedule != "off":
        policy_min_minutes = max(policy_min_candidates)
        if schedule == "custom_minutes":
            assert custom_minutes is not None
            custom_minutes = max(custom_minutes, policy_min_minutes)
        elif schedule == "hourly" and policy_min_minutes > 60:
            schedule = "custom_minutes"
            custom_minutes = policy_min_minutes
        elif schedule == "daily" and policy_min_minutes > 1440:
            schedule = "custom_minutes"
            custom_minutes = policy_min_minutes

    history_limit = _clamp_int_bound(
        rep.get("history_limit"),
        default=int(DEFAULT_AUTOPILOT_REPORTING["history_limit"]),
        minimum=MIN_AUTOPILOT_REPORTING_HISTORY_LIMIT,
        maximum=MAX_AUTOPILOT_REPORTING_HISTORY_LIMIT,
    )
    if "history_limit" in mp_rep and mp_rep["history_limit"] is not None:
        mp_hl = _clamp_int_bound(
            mp_rep["history_limit"],
            default=history_limit,
            minimum=MIN_AUTOPILOT_REPORTING_HISTORY_LIMIT,
            maximum=MAX_AUTOPILOT_REPORTING_HISTORY_LIMIT,
        )
        history_limit = min(history_limit, mp_hl)

    return {
        "on_blocker_or_question": on_blocker_or_question,
        "on_goal_complete": on_goal_complete,
        "on_task_complete": on_task_complete,
        "schedule": schedule,
        "custom_minutes": custom_minutes,
        "post_to_board": post_to_board,
        "render_tracked_status_md": render_tracked_status_md,
        "webhook_digest": webhook_digest,
        "history_limit": history_limit,
    }


def autopilot_reporting_interval_seconds(reporting_cfg: Mapping[str, Any] | None) -> int | None:
    """Return scheduled report interval in seconds, or ``None`` when ``schedule == 'off'``."""
    if not isinstance(reporting_cfg, Mapping):
        return None
    sched = str(reporting_cfg.get("schedule") or "off").strip().lower()
    if sched == "off":
        return None
    if sched == "hourly":
        return 3600
    if sched == "daily":
        return 86400
    if sched == "custom_minutes":
        mins = _clamp_int_bound(
            reporting_cfg.get("custom_minutes"),
            default=60,
            minimum=MIN_AUTOPILOT_REPORTING_CUSTOM_MINUTES,
            maximum=MAX_AUTOPILOT_REPORTING_CUSTOM_MINUTES,
        )
        return mins * 60
    return None


def validate_autopilot_reporting_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``autopilot.reporting`` configuration."""
    if cfg is None or cfg == {}:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]

    if "autopilot" in cfg:
        ap = cfg.get("autopilot")
        if ap is None or ap == {}:
            return []
        if not isinstance(ap, dict):
            return ["autopilot must be a mapping"]
        raw = ap.get("reporting")
    elif "reporting" in cfg:
        raw = cfg.get("reporting")
    else:
        raw = cfg

    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["autopilot.reporting must be a mapping"]

    errors: list[str] = []
    known_keys = set(DEFAULT_AUTOPILOT_REPORTING.keys())
    unknown = sorted(str(k) for k in raw if str(k) not in known_keys)
    if unknown:
        errors.append(f"autopilot.reporting has unknown key(s): {', '.join(unknown)}")

    for bk in (
        "on_blocker_or_question",
        "on_goal_complete",
        "on_task_complete",
        "post_to_board",
        "render_tracked_status_md",
        "webhook_digest",
    ):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"autopilot.reporting.{bk} must be a boolean")

    sched_val: str | None = None
    if "schedule" in raw and raw["schedule"] is not None:
        rs = raw["schedule"]
        if not isinstance(rs, str) or rs.strip().lower() not in VALID_AUTOPILOT_REPORTING_SCHEDULES:
            errors.append(
                f"autopilot.reporting.schedule must be one of {', '.join(VALID_AUTOPILOT_REPORTING_SCHEDULES)}"
            )
        else:
            sched_val = rs.strip().lower()

    if "custom_minutes" in raw and raw["custom_minutes"] is not None:
        cm = raw["custom_minutes"]
        if (
            isinstance(cm, bool)
            or not isinstance(cm, int)
            or cm < MIN_AUTOPILOT_REPORTING_CUSTOM_MINUTES
            or cm > MAX_AUTOPILOT_REPORTING_CUSTOM_MINUTES
        ):
            errors.append(
                f"autopilot.reporting.custom_minutes must be an integer between "
                f"{MIN_AUTOPILOT_REPORTING_CUSTOM_MINUTES} and {MAX_AUTOPILOT_REPORTING_CUSTOM_MINUTES}"
            )
    elif sched_val == "custom_minutes":
        errors.append("autopilot.reporting.custom_minutes is required when schedule is 'custom_minutes'")

    if "history_limit" in raw and raw["history_limit"] is not None:
        hl = raw["history_limit"]
        if (
            isinstance(hl, bool)
            or not isinstance(hl, int)
            or hl < MIN_AUTOPILOT_REPORTING_HISTORY_LIMIT
            or hl > MAX_AUTOPILOT_REPORTING_HISTORY_LIMIT
        ):
            errors.append(
                f"autopilot.reporting.history_limit must be an integer between "
                f"{MIN_AUTOPILOT_REPORTING_HISTORY_LIMIT} and {MAX_AUTOPILOT_REPORTING_HISTORY_LIMIT}"
            )

    return errors


def _load_cognitive_methodologies_config(
    ap: dict[str, Any],
    mp_ap: dict[str, Any],
    mp: dict[str, Any],
) -> dict[str, Any]:
    """Parse ``autopilot.cognitive_methodologies`` with safe defaults and monotonic clamping."""
    raw_cm = ap.get("cognitive_methodologies")
    cm = dict(raw_cm) if isinstance(raw_cm, dict) else {}

    mode = str(DEFAULT_AUTOPILOT_COGNITIVE_METHODOLOGIES["mode"])
    raw_mode = cm.get("mode")
    if isinstance(raw_mode, str) and raw_mode.strip().lower() in VALID_COGNITIVE_METHODOLOGY_MODES:
        mode = raw_mode.strip().lower()

    req_bz = str(DEFAULT_AUTOPILOT_COGNITIVE_METHODOLOGIES["require_budget_zone"])
    raw_bz = cm.get("require_budget_zone")
    if isinstance(raw_bz, str) and raw_bz.strip().lower() in VALID_COGNITIVE_BUDGET_ZONES:
        req_bz = raw_bz.strip().lower()

    min_rewinds = _clamp_int_bound(
        cm.get("min_rewinds_before_breakthrough"),
        default=int(DEFAULT_AUTOPILOT_COGNITIVE_METHODOLOGIES["min_rewinds_before_breakthrough"]),
        minimum=1,
        maximum=10,
    )
    max_panels = _clamp_int_bound(
        cm.get("max_panels_per_epic"),
        default=int(DEFAULT_AUTOPILOT_COGNITIVE_METHODOLOGIES["max_panels_per_epic"]),
        minimum=0,
        maximum=10,
    )
    max_breakthroughs = _clamp_int_bound(
        cm.get("max_breakthroughs_per_epic"),
        default=int(DEFAULT_AUTOPILOT_COGNITIVE_METHODOLOGIES["max_breakthroughs_per_epic"]),
        minimum=0,
        maximum=10,
    )
    max_designs = _clamp_int_bound(
        cm.get("max_designs_per_epic"),
        default=int(DEFAULT_AUTOPILOT_COGNITIVE_METHODOLOGIES["max_designs_per_epic"]),
        minimum=0,
        maximum=10,
    )

    allowed_methodologies = list(DEFAULT_AUTOPILOT_COGNITIVE_METHODOLOGIES["allowed_methodologies"])
    if "allowed_methodologies" in cm and cm["allowed_methodologies"] is not None:
        raw_am = cm["allowed_methodologies"]
        if isinstance(raw_am, (list, tuple, set, str)):
            allowed_methodologies = _normalize_str_list(
                list(raw_am) if isinstance(raw_am, set) else raw_am,
                lowercase=True,
            )

    mp_cm_sources: list[dict[str, Any]] = []
    for mp_src in (mp_ap, mp):
        raw_mp_cm = mp_src.get("cognitive_methodologies")
        if isinstance(raw_mp_cm, dict):
            mp_cm_sources.append(raw_mp_cm)

    for mp_cm in mp_cm_sources:
        raw_mp_mode = mp_cm.get("mode")
        if isinstance(raw_mp_mode, str) and raw_mp_mode.strip().lower() in VALID_COGNITIVE_METHODOLOGY_MODES:
            mp_mode = raw_mp_mode.strip().lower()
            if _COGNITIVE_MODE_ORDER[mp_mode] < _COGNITIVE_MODE_ORDER[mode]:
                mode = mp_mode

        raw_mp_bz = mp_cm.get("require_budget_zone")
        if isinstance(raw_mp_bz, str) and raw_mp_bz.strip().lower() in VALID_COGNITIVE_BUDGET_ZONES:
            mp_bz = raw_mp_bz.strip().lower()
            if _COGNITIVE_BUDGET_ZONE_RANK[mp_bz] < _COGNITIVE_BUDGET_ZONE_RANK[req_bz]:
                req_bz = mp_bz

        if "min_rewinds_before_breakthrough" in mp_cm and mp_cm["min_rewinds_before_breakthrough"] is not None:
            mp_mr = _clamp_int_bound(
                mp_cm["min_rewinds_before_breakthrough"],
                default=min_rewinds,
                minimum=1,
                maximum=10,
            )
            min_rewinds = max(min_rewinds, mp_mr)

        if "max_panels_per_epic" in mp_cm and mp_cm["max_panels_per_epic"] is not None:
            mp_mp = _clamp_int_bound(
                mp_cm["max_panels_per_epic"],
                default=max_panels,
                minimum=0,
                maximum=10,
            )
            max_panels = min(max_panels, mp_mp)

        if "max_breakthroughs_per_epic" in mp_cm and mp_cm["max_breakthroughs_per_epic"] is not None:
            mp_mb = _clamp_int_bound(
                mp_cm["max_breakthroughs_per_epic"],
                default=max_breakthroughs,
                minimum=0,
                maximum=10,
            )
            max_breakthroughs = min(max_breakthroughs, mp_mb)

        if "max_designs_per_epic" in mp_cm and mp_cm["max_designs_per_epic"] is not None:
            mp_md = _clamp_int_bound(
                mp_cm["max_designs_per_epic"],
                default=max_designs,
                minimum=0,
                maximum=10,
            )
            max_designs = min(max_designs, mp_md)

        if "allowed_methodologies" in mp_cm and mp_cm["allowed_methodologies"] is not None:
            mp_am_raw = mp_cm["allowed_methodologies"]
            if isinstance(mp_am_raw, (list, tuple, set, str)):
                mp_allowed = _normalize_str_list(
                    list(mp_am_raw) if isinstance(mp_am_raw, set) else mp_am_raw,
                    lowercase=True,
                )
                allowed_methodologies = [m for m in allowed_methodologies if m in mp_allowed]

    return {
        "mode": mode,
        "require_budget_zone": req_bz,
        "min_rewinds_before_breakthrough": min_rewinds,
        "max_panels_per_epic": max_panels,
        "max_breakthroughs_per_epic": max_breakthroughs,
        "max_designs_per_epic": max_designs,
        "allowed_methodologies": allowed_methodologies,
    }


COGNITIVE_WORKFLOW_SLUGS: frozenset[str] = frozenset(
    {"rigorous-design-loop", "dialectical-panel", "breakthrough-discovery"}
)


def _normalize_card_tags_lower(raw_tags: Any) -> set[str]:
    if isinstance(raw_tags, str):
        return {t.strip().lower() for t in raw_tags.split(",") if t.strip()}
    if isinstance(raw_tags, (list, tuple, set)):
        return {str(t).strip().lower() for t in raw_tags if str(t).strip()}
    return set()


def _normalize_card_deps(raw_deps: Any) -> list[str]:
    if isinstance(raw_deps, str):
        return [d.strip() for d in raw_deps.split(",") if d.strip()]
    if isinstance(raw_deps, (list, tuple, set)):
        return [str(d).strip() for d in raw_deps if str(d).strip()]
    return []


def _count_connected_runs(card_deps: dict[str, list[str]]) -> int:
    if not card_deps:
        return 0
    adj: dict[str, set[str]] = {cid: set() for cid in card_deps}
    for cid, deps in card_deps.items():
        for dep in deps:
            if dep in card_deps and dep != cid:
                adj[cid].add(dep)
                adj[dep].add(cid)
    visited: set[str] = set()
    components = 0
    for cid in sorted(card_deps):
        if cid in visited:
            continue
        components += 1
        stack = [cid]
        visited.add(cid)
        while stack:
            cur = stack.pop()
            for nxt in adj[cur]:
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
    return components


def count_cognitive_methodology_runs(
    card_records: Iterable[tuple[str, Mapping[str, Any]]],
) -> dict[str, int]:
    """Count distinct panel, breakthrough, and design-loop runs without inflating multi-card blueprints."""
    panels_by_meth: dict[str, list[str]] = {}
    bts_by_meth: dict[str, list[str]] = {}
    designs_by_meth: dict[str, list[str]] = {}
    legacy_panels = 0
    legacy_bts = 0
    legacy_designs = 0

    for idx, (raw_cid, meta) in enumerate(card_records):
        if not isinstance(meta, Mapping) or bool(meta.get("trashed")):
            continue
        cid = str(raw_cid or meta.get("id") or f"__anon_{idx}").strip()
        meth_raw = str(meta.get("methodology") or "").strip().lower()
        meth = meth_raw.split(":", 1)[-1].strip() if ":" in meth_raw else meth_raw
        deps = _normalize_card_deps(meta.get("depends_on"))
        if meth == "dialectical-panel":
            panels_by_meth[cid] = deps
            continue
        if meth == "breakthrough-discovery":
            bts_by_meth[cid] = deps
            continue
        if meth == "rigorous-design-loop":
            designs_by_meth[cid] = deps
            continue
        tset = _normalize_card_tags_lower(meta.get("tags"))
        if tset & {"panel", "dialectical"}:
            legacy_panels += 1
        if tset & {"breakthrough", "discovery"}:
            legacy_bts += 1
        if tset & {"design-loop", "rigorous-design"}:
            legacy_designs += 1

    return {
        "panels": _count_connected_runs(panels_by_meth) + legacy_panels,
        "breakthroughs": _count_connected_runs(bts_by_meth) + legacy_bts,
        "designs": _count_connected_runs(designs_by_meth) + legacy_designs,
    }


def evaluate_cognitive_methodology_trigger(
    repo_root: Path | str | None,
    *,
    card_meta: Mapping[str, Any] | None = None,
    negative_memory_count: int = 0,
    budget_zone: str = "green",
    existing_panels_in_epic: int = 0,
    existing_breakthroughs_in_epic: int = 0,
    existing_designs_in_epic: int = 0,
    config: dict[str, Any] | None = None,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate cognitive methodology recommendations/auto-spawn at ``$0``.

    Pure Python, zero network, zero LLM calls. Respects ``master_policy.yaml`` monotonic
    clamping, budget-zone gating (blocks ``auto_spawn`` outside required zone), and epic caps.
    """
    if config is None:
        raw_rc = load_repo_config(repo_root=Path(repo_root).expanduser()) if repo_root else {}
        ap_cfg = load_autopilot_config(raw_rc, master_policy=master_policy)
    elif isinstance(config, dict):
        if "autopilot" in config:
            ap_cfg = load_autopilot_config(config, master_policy=master_policy)
        elif "cognitive_methodologies" in config:
            ap_cfg = load_autopilot_config({"autopilot": config}, master_policy=master_policy)
        elif any(
            k in config
            for k in (
                "mode",
                "require_budget_zone",
                "min_rewinds_before_breakthrough",
                "max_panels_per_epic",
                "max_breakthroughs_per_epic",
                "max_designs_per_epic",
                "allowed_methodologies",
            )
        ):
            ap_cfg = load_autopilot_config(
                {"autopilot": {"cognitive_methodologies": config}},
                master_policy=master_policy,
            )
        else:
            ap_cfg = load_autopilot_config(config, master_policy=master_policy)
    else:
        ap_cfg = load_autopilot_config({}, master_policy=master_policy)

    cm = ap_cfg["cognitive_methodologies"]
    mode = str(cm["mode"])
    req_bz = str(cm["require_budget_zone"])
    min_rewinds = int(cm["min_rewinds_before_breakthrough"])
    max_panels = int(cm["max_panels_per_epic"])
    max_breakthroughs = int(cm["max_breakthroughs_per_epic"])
    max_designs = int(cm["max_designs_per_epic"])
    allowed_set = {str(m).strip().lower() for m in (cm.get("allowed_methodologies") or ()) if str(m).strip()}

    if mode == "off":
        return {
            "mode": "off",
            "should_recommend": False,
            "should_auto_spawn": False,
            "recommended_blueprint": None,
            "trigger_reasons": [],
            "blocked_reason": "mode_off",
        }

    meta = dict(card_meta) if isinstance(card_meta, Mapping) else {}
    raw_meth = str(meta.get("methodology") or "").strip().lower()
    norm_meth = raw_meth.split(":", 1)[-1].strip() if ":" in raw_meth else raw_meth
    raw_spawned = meta.get("spawned_cognitive_methodology")
    spawned_str = str(raw_spawned or "").strip().lower()
    spawned_norm = spawned_str.split(":", 1)[-1].strip() if ":" in spawned_str else spawned_str
    if (
        norm_meth in COGNITIVE_WORKFLOW_SLUGS
        or (isinstance(raw_spawned, bool) and raw_spawned)
        or (bool(spawned_norm) and spawned_norm != "false")
    ):
        return {
            "mode": mode,
            "should_recommend": False,
            "should_auto_spawn": False,
            "recommended_blueprint": None,
            "trigger_reasons": [],
            "blocked_reason": "already_in_cognitive_workflow",
        }
    card_status = str(meta.get("status") or "").strip().lower()
    card_kind = str(meta.get("kind") or "").strip().lower()
    raw_tags = meta.get("tags") or ()
    if isinstance(raw_tags, str):
        card_tags = {t.strip().lower() for t in raw_tags.split(",") if t.strip()}
    elif isinstance(raw_tags, (list, tuple, set)):
        card_tags = {str(t).strip().lower() for t in raw_tags if str(t).strip()}
    else:
        card_tags = set()

    try:
        eff_neg = 0 if isinstance(negative_memory_count, bool) else max(0, int(negative_memory_count or 0))
    except (TypeError, ValueError):
        eff_neg = 0
    for rkey in ("rewind_count", "negative_memory_count", "reclaim_count"):
        raw_rc = meta.get(rkey)
        if isinstance(raw_rc, int) and not isinstance(raw_rc, bool) and raw_rc > eff_neg:
            eff_neg = raw_rc

    bt_reasons: list[str] = []
    if eff_neg >= min_rewinds:
        bt_reasons.append(f"negative_memory_count>={min_rewinds} ({eff_neg})")
    if card_status == "blocked":
        bt_reasons.append("card_status=blocked")
    if card_kind == "spike":
        bt_reasons.append("card_kind=spike")
    bt_tags = sorted(
        card_tags & {"stuck", "roadblock", "breakthrough", "discovery", "invention", "hard-problem", "research"}
    )
    if bt_tags:
        bt_reasons.append(f"tags={','.join(bt_tags)}")

    panel_reasons: list[str] = []
    panel_tags = sorted(
        card_tags
        & {
            "panel",
            "dialectical",
            "genius-team",
            "tiger-team",
            "user-panel",
            "debate",
            "brainstorm",
            "consensus",
            "ui-review",
            "spec-review",
            "management-team",
            "board-of-directors",
        }
    )
    if panel_tags:
        panel_reasons.append(f"tags={','.join(panel_tags)}")

    design_reasons: list[str] = []
    design_tags = sorted(card_tags & {"design-loop", "rigorous-design", "multi-critic", "redesign", "visual-qa"})
    if design_tags:
        design_reasons.append(f"tags={','.join(design_tags)}")

    candidates: list[tuple[str, list[str]]] = []
    if bt_reasons:
        candidates.append(("breakthrough-discovery", bt_reasons))
    if panel_reasons:
        candidates.append(("dialectical-panel", panel_reasons))
    if design_reasons:
        candidates.append(("rigorous-design-loop", design_reasons))

    if not candidates:
        return {
            "mode": mode,
            "should_recommend": False,
            "should_auto_spawn": False,
            "recommended_blueprint": None,
            "trigger_reasons": [],
            "blocked_reason": None,
        }

    chosen_bp: str | None = None
    chosen_reasons: list[str] = []
    for bp_slug, rlist in candidates:
        if bp_slug in allowed_set:
            chosen_bp = bp_slug
            chosen_reasons = list(rlist)
            break

    if chosen_bp is None:
        all_reasons = [r for _bp, rlist in candidates for r in rlist]
        return {
            "mode": mode,
            "should_recommend": False,
            "should_auto_spawn": False,
            "recommended_blueprint": None,
            "trigger_reasons": all_reasons,
            "blocked_reason": f"methodology_not_allowed:{candidates[0][0]}",
        }

    try:
        panels_count = 0 if isinstance(existing_panels_in_epic, bool) else max(0, int(existing_panels_in_epic or 0))
    except (TypeError, ValueError):
        panels_count = 0
    try:
        bt_count = (
            0 if isinstance(existing_breakthroughs_in_epic, bool) else max(0, int(existing_breakthroughs_in_epic or 0))
        )
    except (TypeError, ValueError):
        bt_count = 0
    try:
        designs_count = (
            0 if isinstance(existing_designs_in_epic, bool) else max(0, int(existing_designs_in_epic or 0))
        )
    except (TypeError, ValueError):
        designs_count = 0

    cap_blocked: str | None = None
    if chosen_bp == "dialectical-panel" and panels_count >= max_panels:
        cap_blocked = f"max_panels_per_epic_reached:{panels_count}>={max_panels}"
    elif chosen_bp == "breakthrough-discovery" and bt_count >= max_breakthroughs:
        cap_blocked = f"max_breakthroughs_per_epic_reached:{bt_count}>={max_breakthroughs}"
    elif chosen_bp == "rigorous-design-loop" and designs_count >= max_designs:
        cap_blocked = f"max_designs_per_epic_reached:{designs_count}>={max_designs}"

    norm_zone = str(budget_zone or "").strip().lower()
    req_rank = _COGNITIVE_BUDGET_ZONE_RANK.get(req_bz, 0)
    if norm_zone not in _COGNITIVE_BUDGET_ZONE_RANK:
        budget_blocked: str | None = "budget_zone_unknown"
    elif _COGNITIVE_BUDGET_ZONE_RANK[norm_zone] > req_rank:
        budget_blocked = f"budget_zone_blocked:{norm_zone}>require:{req_bz}"
    else:
        budget_blocked = None

    should_recommend = True
    if mode == "recommend_only":
        should_auto_spawn = False
        blocked_reason = cap_blocked
    elif not ap_cfg.get("enabled", False):
        should_auto_spawn = False
        blocked_reason = "autopilot_disabled"
    else:
        if cap_blocked is not None:
            should_auto_spawn = False
            blocked_reason = cap_blocked
        elif budget_blocked is not None:
            should_auto_spawn = False
            blocked_reason = budget_blocked
        else:
            should_auto_spawn = True
            blocked_reason = None

    return {
        "mode": mode,
        "should_recommend": should_recommend,
        "should_auto_spawn": should_auto_spawn,
        "recommended_blueprint": chosen_bp,
        "trigger_reasons": chosen_reasons,
        "blocked_reason": blocked_reason,
    }


def validate_autopilot_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``autopilot:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("autopilot")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["autopilot must be a mapping"]

    errors: list[str] = []
    for bk in ("enabled", "require_worktree_isolation", "allow_spi_plugins"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"autopilot.{bk} must be a boolean")
    if "max_workers" in raw and raw["max_workers"] is not None:
        mw = raw["max_workers"]
        if isinstance(mw, bool) or not isinstance(mw, int) or mw < 1:
            errors.append("autopilot.max_workers must be an integer >= 1")
    if "profile" in raw and raw["profile"] is not None:
        pr = raw["profile"]
        if not isinstance(pr, str) or not pr.strip() or "/" in pr or "\\" in pr or ".." in pr:
            errors.append("autopilot.profile must be a safe non-empty profile name string")
    for ck in ("daily_cap_usd", "max_daily_cap_usd"):
        if ck in raw and raw[ck] is not None:
            cv = raw[ck]
            if isinstance(cv, bool) or not isinstance(cv, (int, float)) or not math.isfinite(float(cv)) or float(cv) <= 0:
                errors.append(f"autopilot.{ck} must be a positive finite number")
    for lk in ("allow", "allow_capabilities", "allowed_capabilities", "deny", "deny_capabilities", "denied_capabilities"):
        if lk in raw and raw[lk] is not None:
            lv = raw[lk]
            if not isinstance(lv, list) or not all(isinstance(x, str) and x.strip() for x in lv):
                errors.append(f"autopilot.{lk} must be a list of non-empty strings")
    if "cognitive_methodologies" in raw and raw["cognitive_methodologies"] is not None:
        cm_raw = raw["cognitive_methodologies"]
        if not isinstance(cm_raw, dict):
            errors.append("autopilot.cognitive_methodologies must be a mapping")
        else:
            if "mode" in cm_raw and cm_raw["mode"] is not None:
                cm_mode = cm_raw["mode"]
                if not isinstance(cm_mode, str) or cm_mode.strip().lower() not in VALID_COGNITIVE_METHODOLOGY_MODES:
                    errors.append(
                        f"autopilot.cognitive_methodologies.mode must be one of {', '.join(VALID_COGNITIVE_METHODOLOGY_MODES)}"
                    )
            if "require_budget_zone" in cm_raw and cm_raw["require_budget_zone"] is not None:
                cm_bz = cm_raw["require_budget_zone"]
                if not isinstance(cm_bz, str) or cm_bz.strip().lower() not in VALID_COGNITIVE_BUDGET_ZONES:
                    errors.append(
                        f"autopilot.cognitive_methodologies.require_budget_zone must be one of {', '.join(VALID_COGNITIVE_BUDGET_ZONES)}"
                    )
            for ik, lo, hi in (
                ("min_rewinds_before_breakthrough", 1, 10),
                ("max_panels_per_epic", 0, 10),
                ("max_breakthroughs_per_epic", 0, 10),
                ("max_designs_per_epic", 0, 10),
            ):
                if ik in cm_raw and cm_raw[ik] is not None:
                    iv = cm_raw[ik]
                    if isinstance(iv, bool) or not isinstance(iv, int) or iv < lo or iv > hi:
                        errors.append(
                            f"autopilot.cognitive_methodologies.{ik} must be an integer between {lo} and {hi}"
                        )
            if "allowed_methodologies" in cm_raw and cm_raw["allowed_methodologies"] is not None:
                am = cm_raw["allowed_methodologies"]
                if not isinstance(am, list) or not all(isinstance(x, str) and x.strip() for x in am):
                    errors.append(
                        "autopilot.cognitive_methodologies.allowed_methodologies must be a list of non-empty strings"
                    )
    if "reporting" in raw and raw["reporting"] is not None:
        errors.extend(validate_autopilot_reporting_config({"autopilot": {"reporting": raw["reporting"]}}))
    if "idle_timeout_seconds" in raw and raw["idle_timeout_seconds"] is not None:
        it = raw["idle_timeout_seconds"]
        if (
            isinstance(it, bool)
            or not isinstance(it, (int, float))
            or not math.isfinite(float(it))
            or float(it) < 0.0
            or float(it) > MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS
        ):
            errors.append(
                f"autopilot.idle_timeout_seconds must be a finite number between 0 and {int(MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS)}"
            )
    if "repeat_output_threshold" in raw and raw["repeat_output_threshold"] is not None:
        rt = raw["repeat_output_threshold"]
        if isinstance(rt, bool) or not isinstance(rt, int) or rt < 0 or rt > MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD:
            errors.append(
                f"autopilot.repeat_output_threshold must be an integer between 0 and {MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD}"
            )
    if "repeat_output_window_seconds" in raw and raw["repeat_output_window_seconds"] is not None:
        rw = raw["repeat_output_window_seconds"]
        if (
            isinstance(rw, bool)
            or not isinstance(rw, (int, float))
            or not math.isfinite(float(rw))
            or float(rw) < 1.0
            or float(rw) > MAX_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS
        ):
            errors.append(
                f"autopilot.repeat_output_window_seconds must be a finite number between 1 and {int(MAX_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS)}"
            )
    if "max_consecutive_failures" in raw and raw["max_consecutive_failures"] is not None:
        mcf = raw["max_consecutive_failures"]
        if (
            isinstance(mcf, bool)
            or not isinstance(mcf, int)
            or mcf < MIN_MAX_CONSECUTIVE_FAILURES
            or mcf > MAX_MAX_CONSECUTIVE_FAILURES
        ):
            errors.append(
                f"autopilot.max_consecutive_failures must be an integer between "
                f"{MIN_MAX_CONSECUTIVE_FAILURES} and {MAX_MAX_CONSECUTIVE_FAILURES}"
            )
    if "runner_overrides" in raw and raw["runner_overrides"] is not None:
        ro = raw["runner_overrides"]
        if not isinstance(ro, dict):
            errors.append("autopilot.runner_overrides must be a mapping")
        else:
            for rname, rcfg in ro.items():
                if not isinstance(rname, str) or not rname.strip() or not isinstance(rcfg, dict):
                    errors.append("autopilot.runner_overrides entries must map runner names to mappings")
                    continue
                if "idle_timeout_seconds" in rcfg and rcfg["idle_timeout_seconds"] is not None:
                    rit = rcfg["idle_timeout_seconds"]
                    if (
                        isinstance(rit, bool)
                        or not isinstance(rit, (int, float))
                        or not math.isfinite(float(rit))
                        or float(rit) < 0.0
                        or float(rit) > MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS
                    ):
                        errors.append(f"autopilot.runner_overrides.{rname}.idle_timeout_seconds is invalid")
                if "repeat_output_threshold" in rcfg and rcfg["repeat_output_threshold"] is not None:
                    rrt = rcfg["repeat_output_threshold"]
                    if isinstance(rrt, bool) or not isinstance(rrt, int) or rrt < 0 or rrt > MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD:
                        errors.append(f"autopilot.runner_overrides.{rname}.repeat_output_threshold is invalid")
                if "repeat_output_window_seconds" in rcfg and rcfg["repeat_output_window_seconds"] is not None:
                    rrw = rcfg["repeat_output_window_seconds"]
                    if (
                        isinstance(rrw, bool)
                        or not isinstance(rrw, (int, float))
                        or not math.isfinite(float(rrw))
                        or float(rrw) < 1.0
                        or float(rrw) > MAX_AUTOPILOT_REPEAT_OUTPUT_WINDOW_SECONDS
                    ):
                        errors.append(f"autopilot.runner_overrides.{rname}.repeat_output_window_seconds is invalid")
    if "multi_user" in raw and raw["multi_user"] is not None:
        mu_raw = raw["multi_user"]
        if not isinstance(mu_raw, dict):
            errors.append("autopilot.multi_user must be a mapping")
        else:
            mu_unknown = sorted(str(k) for k in mu_raw if str(k) not in {"board_sync_on_wave", "board_sync_remote"})
            if mu_unknown:
                errors.append(f"autopilot.multi_user has unknown key(s): {', '.join(mu_unknown)}")
            if "board_sync_on_wave" in mu_raw and mu_raw["board_sync_on_wave"] is not None and not isinstance(mu_raw["board_sync_on_wave"], bool):
                errors.append("autopilot.multi_user.board_sync_on_wave must be a boolean")
            if "board_sync_remote" in mu_raw and mu_raw["board_sync_remote"] is not None:
                bsr = mu_raw["board_sync_remote"]
                if not isinstance(bsr, str) or not _SAFE_LEASE_REMOTE_RE.fullmatch(bsr.strip()) or bsr.strip() != bsr or ".." in bsr:
                    errors.append(f"autopilot.multi_user.board_sync_remote {bsr!r} must be a valid Git remote name")
    if "llm_proxy" in raw and raw["llm_proxy"] is not None:
        lp_raw = raw["llm_proxy"]
        if not isinstance(lp_raw, dict):
            errors.append("autopilot.llm_proxy must be a mapping")
        else:
            lp_known = {"enabled", "provider", "upstream_base_url", "upstream_api_key_env", "max_tokens", "budget_cap_usd"}
            lp_unknown = sorted(str(k) for k in lp_raw if str(k) not in lp_known)
            if lp_unknown:
                errors.append(f"autopilot.llm_proxy has unknown key(s): {', '.join(lp_unknown)}")
            if "enabled" in lp_raw and lp_raw["enabled"] is not None and not isinstance(lp_raw["enabled"], bool):
                errors.append("autopilot.llm_proxy.enabled must be a boolean")
            for sk in ("provider", "upstream_base_url", "upstream_api_key_env"):
                if sk in lp_raw and lp_raw[sk] is not None and not isinstance(lp_raw[sk], str):
                    errors.append(f"autopilot.llm_proxy.{sk} must be a string")
            if "max_tokens" in lp_raw and lp_raw["max_tokens"] is not None:
                mt = lp_raw["max_tokens"]
                if isinstance(mt, bool) or not isinstance(mt, int) or mt < 1:
                    errors.append("autopilot.llm_proxy.max_tokens must be a positive integer")
            if "budget_cap_usd" in lp_raw and lp_raw["budget_cap_usd"] is not None:
                bc = lp_raw["budget_cap_usd"]
                if isinstance(bc, bool) or not isinstance(bc, (int, float)) or not math.isfinite(float(bc)) or float(bc) <= 0.0:
                    errors.append("autopilot.llm_proxy.budget_cap_usd must be a positive finite number")
    return errors


def load_reflex_config(
    cfg: dict[str, Any] | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``reflex:`` block with safe defaults and monotonic clamping."""
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_rx = raw_cfg.get("reflex")
    rx = dict(raw_rx) if isinstance(raw_rx, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_ap = mp.get("autopilot") if isinstance(mp.get("autopilot"), dict) else {}
    mp_rx_candidates = [
        src for src in (mp.get("reflex"), mp_ap.get("reflex")) if isinstance(src, dict)
    ]

    max_hops = _clamp_int_bound(
        rx.get("max_reflex_hops"),
        default=DEFAULT_REFLEX_MAX_HOPS,
        minimum=MIN_REFLEX_MAX_HOPS,
        maximum=MAX_REFLEX_MAX_HOPS,
    )
    cooldown_seconds = _clamp_int_bound(
        rx.get("cooldown_seconds"),
        default=DEFAULT_REFLEX_COOLDOWN_SECONDS,
        minimum=MIN_REFLEX_COOLDOWN_SECONDS,
        maximum=MAX_REFLEX_COOLDOWN_SECONDS,
    )
    slot_cap = _clamp_int_bound(
        rx.get("slot_cap"),
        default=DEFAULT_REFLEX_SLOT_CAP,
        minimum=MIN_REFLEX_SLOT_CAP,
        maximum=MAX_REFLEX_SLOT_CAP,
    )
    stale_claim_seconds = _clamp_int_bound(
        rx.get("stale_claim_seconds"),
        default=DEFAULT_REFLEX_STALE_CLAIM_SECONDS,
        minimum=60,
        maximum=86400 * 7,
    )

    for mp_rx in mp_rx_candidates:
        if "max_reflex_hops" in mp_rx and mp_rx["max_reflex_hops"] is not None:
            mp_hops = _clamp_int_bound(
                mp_rx["max_reflex_hops"],
                default=max_hops,
                minimum=MIN_REFLEX_MAX_HOPS,
                maximum=MAX_REFLEX_MAX_HOPS,
            )
            max_hops = min(max_hops, mp_hops)
        if "cooldown_seconds" in mp_rx and mp_rx["cooldown_seconds"] is not None:
            mp_cd = _clamp_int_bound(
                mp_rx["cooldown_seconds"],
                default=cooldown_seconds,
                minimum=MIN_REFLEX_COOLDOWN_SECONDS,
                maximum=MAX_REFLEX_COOLDOWN_SECONDS,
            )
            cooldown_seconds = max(cooldown_seconds, mp_cd)
        if "slot_cap" in mp_rx and mp_rx["slot_cap"] is not None:
            mp_sc = _clamp_int_bound(
                mp_rx["slot_cap"],
                default=slot_cap,
                minimum=MIN_REFLEX_SLOT_CAP,
                maximum=MAX_REFLEX_SLOT_CAP,
            )
            slot_cap = min(slot_cap, mp_sc)
        if "stale_claim_seconds" in mp_rx and mp_rx["stale_claim_seconds"] is not None:
            mp_stale = _clamp_int_bound(
                mp_rx["stale_claim_seconds"],
                default=stale_claim_seconds,
                minimum=60,
                maximum=86400 * 7,
            )
            stale_claim_seconds = min(stale_claim_seconds, mp_stale)

    return {
        "max_reflex_hops": max_hops,
        "cooldown_seconds": cooldown_seconds,
        "slot_cap": slot_cap,
        "stale_claim_seconds": stale_claim_seconds,
    }


def validate_reflex_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``reflex:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("reflex")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["reflex must be a mapping"]

    errors: list[str] = []
    for ik in ("max_reflex_hops", "cooldown_seconds", "slot_cap", "stale_claim_seconds"):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int):
                errors.append(f"reflex.{ik} must be an integer")
    if "rules" in raw and raw["rules"] is not None:
        rules = raw["rules"]
        if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
            errors.append("reflex.rules must be a list of mappings")
    return errors


def load_budget_pacing_config(
    cfg: dict[str, Any] | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``budget_pacing:`` block with safe defaults and monotonic clamping."""
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_bp = raw_cfg.get("budget_pacing")
    bp = dict(raw_bp) if isinstance(raw_bp, dict) else {}
    raw_ap = raw_cfg.get("autopilot")
    ap = dict(raw_ap) if isinstance(raw_ap, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_ap = mp.get("autopilot") if isinstance(mp.get("autopilot"), dict) else {}
    mp_bp = mp.get("budget_pacing") if isinstance(mp.get("budget_pacing"), dict) else {}
    mp_ap_bp = mp_ap.get("budget_pacing") if isinstance(mp_ap.get("budget_pacing"), dict) else {}

    cap_candidates: list[float] = []
    for src in (bp, ap, mp_bp, mp_ap_bp, mp_ap, mp):
        for key in ("daily_cap_usd", "max_daily_cap_usd", "max_daily_cost_usd"):
            cand = _positive_finite_float(src.get(key))
            if cand is not None:
                cap_candidates.append(cand)
    daily_cap_usd = min(cap_candidates) if cap_candidates else DEFAULT_BUDGET_DAILY_CAP_USD

    amber_pct = _fraction_float(bp.get("amber_pct"), default=DEFAULT_BUDGET_AMBER_PCT)
    orange_pct = _fraction_float(bp.get("orange_pct"), default=DEFAULT_BUDGET_ORANGE_PCT)
    red_pct = _fraction_float(bp.get("red_pct"), default=DEFAULT_BUDGET_RED_PCT)

    for mp_src in (mp_bp, mp_ap_bp, mp_ap):
        if "amber_pct" in mp_src and mp_src["amber_pct"] is not None:
            amber_pct = min(amber_pct, _fraction_float(mp_src["amber_pct"], default=amber_pct))
        if "orange_pct" in mp_src and mp_src["orange_pct"] is not None:
            orange_pct = min(orange_pct, _fraction_float(mp_src["orange_pct"], default=orange_pct))
        if "red_pct" in mp_src and mp_src["red_pct"] is not None:
            red_pct = min(red_pct, _fraction_float(mp_src["red_pct"], default=red_pct))

    # Enforce monotonic threshold ordering: 0 < amber_pct <= orange_pct <= red_pct <= 1.0
    if orange_pct > red_pct:
        orange_pct = red_pct
    if amber_pct > orange_pct:
        amber_pct = orange_pct

    return {
        "daily_cap_usd": daily_cap_usd,
        "amber_pct": amber_pct,
        "orange_pct": orange_pct,
        "red_pct": red_pct,
    }


def validate_budget_pacing_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``budget_pacing:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("budget_pacing")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["budget_pacing must be a mapping"]

    errors: list[str] = []
    for ck in ("daily_cap_usd", "max_daily_cap_usd"):
        if ck in raw and raw[ck] is not None:
            cv = raw[ck]
            if isinstance(cv, bool) or not isinstance(cv, (int, float)) or not math.isfinite(float(cv)) or float(cv) <= 0:
                errors.append(f"budget_pacing.{ck} must be a positive finite number")
    pct_vals: dict[str, float] = {
        "amber_pct": DEFAULT_BUDGET_AMBER_PCT,
        "orange_pct": DEFAULT_BUDGET_ORANGE_PCT,
        "red_pct": DEFAULT_BUDGET_RED_PCT,
    }
    for pk in ("amber_pct", "orange_pct", "red_pct"):
        if pk in raw and raw[pk] is not None:
            pv = raw[pk]
            if (
                isinstance(pv, bool)
                or not isinstance(pv, (int, float))
                or not math.isfinite(float(pv))
                or float(pv) <= 0.0
                or float(pv) > 1.0
            ):
                errors.append(f"budget_pacing.{pk} must be a finite number in (0, 1]")
            else:
                pct_vals[pk] = float(pv)
    if pct_vals["amber_pct"] > pct_vals["orange_pct"] or pct_vals["orange_pct"] > pct_vals["red_pct"]:
        errors.append("budget_pacing thresholds must satisfy amber_pct <= orange_pct <= red_pct")
    return errors


# ---------------------------------------------------------------------------
# v1.8.0 Quarantined Inbox & Consumer Release Playbook Configs
# ---------------------------------------------------------------------------

DEFAULT_INBOX_RATE_LIMIT_PER_HOUR = 30
MIN_INBOX_RATE_LIMIT_PER_HOUR = 1
MAX_INBOX_RATE_LIMIT_PER_HOUR = 1000
DEFAULT_INBOX_MAX_BODY_BYTES = 32_768
MIN_INBOX_MAX_BODY_BYTES = 512
MAX_INBOX_MAX_BODY_BYTES = 1_048_576

VALID_RELEASE_PLAYBOOK_PROFILES: tuple[str, ...] = ("minimal", "standard", "high_assurance")
_RELEASE_PLAYBOOK_PROFILE_RANK: dict[str, int] = {
    "minimal": 0,
    "standard": 1,
    "high_assurance": 2,
}


def _safe_rel_inbox_path(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    clean = raw.strip()
    if not clean or "\x00" in clean or clean.startswith(("/", "\\", "~")):
        return None
    if ".." in Path(clean).parts:
        return None
    return clean


def _normalize_release_playbook_profile(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip().lower().replace("-", "_")
    return s if s in VALID_RELEASE_PLAYBOOK_PROFILES else None


def load_inbox_config(
    cfg: dict[str, Any] | None = None,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``inbox:`` block with permanent quarantine and monotonic clamping.

    ``quarantine`` is ALWAYS forced ``True`` and ``auto_dispatch`` is ALWAYS forced
    ``False`` regardless of repo config. ``master_policy.yaml`` can only tighten
    ``enabled``, ``auto_route_allowlisted_intel``, ``rate_limit_per_hour``, and
    ``max_body_bytes`` (symlinked ``CNS_GLOBAL_HOME`` / ``master_policy.yaml`` fails closed).
    """
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_inb = raw_cfg.get("inbox")
    inb = dict(raw_inb) if isinstance(raw_inb, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_inb_raw = mp.get("inbox")
    mp_inb = dict(mp_inb_raw) if isinstance(mp_inb_raw, dict) else {}

    enabled = True
    if "enabled" in inb and inb["enabled"] is not None:
        coerced_en = _coerce_opt_bool(inb["enabled"])
        if coerced_en is not None:
            enabled = coerced_en
    if "enabled" in mp_inb and mp_inb["enabled"] is not None:
        if _coerce_opt_bool(mp_inb["enabled"]) is False:
            enabled = False

    auto_route = False
    if "auto_route_allowlisted_intel" in inb and inb["auto_route_allowlisted_intel"] is not None:
        coerced_ar = _coerce_opt_bool(inb["auto_route_allowlisted_intel"])
        if coerced_ar is not None:
            auto_route = coerced_ar
    if "auto_route_allowlisted_intel" in mp_inb and mp_inb["auto_route_allowlisted_intel"] is not None:
        if _coerce_opt_bool(mp_inb["auto_route_allowlisted_intel"]) is False:
            auto_route = False

    rate_limit = _clamp_int_bound(
        inb.get("rate_limit_per_hour"),
        default=DEFAULT_INBOX_RATE_LIMIT_PER_HOUR,
        minimum=MIN_INBOX_RATE_LIMIT_PER_HOUR,
        maximum=MAX_INBOX_RATE_LIMIT_PER_HOUR,
    )
    if "rate_limit_per_hour" in mp_inb and mp_inb["rate_limit_per_hour"] is not None:
        mp_rl = _clamp_int_bound(
            mp_inb["rate_limit_per_hour"],
            default=rate_limit,
            minimum=MIN_INBOX_RATE_LIMIT_PER_HOUR,
            maximum=MAX_INBOX_RATE_LIMIT_PER_HOUR,
        )
        rate_limit = min(rate_limit, mp_rl)

    max_body_bytes = _clamp_int_bound(
        inb.get("max_body_bytes"),
        default=DEFAULT_INBOX_MAX_BODY_BYTES,
        minimum=MIN_INBOX_MAX_BODY_BYTES,
        maximum=MAX_INBOX_MAX_BODY_BYTES,
    )
    if "max_body_bytes" in mp_inb and mp_inb["max_body_bytes"] is not None:
        mp_mb = _clamp_int_bound(
            mp_inb["max_body_bytes"],
            default=max_body_bytes,
            minimum=MIN_INBOX_MAX_BODY_BYTES,
            maximum=MAX_INBOX_MAX_BODY_BYTES,
        )
        max_body_bytes = min(max_body_bytes, mp_mb)

    stream_path = _safe_rel_inbox_path(inb.get("stream_path")) or _safe_rel_inbox_path(inb.get("path"))

    return {
        "enabled": enabled,
        "quarantine": True,
        "auto_dispatch": False,
        "auto_route_allowlisted_intel": auto_route,
        "rate_limit_per_hour": rate_limit,
        "max_body_bytes": max_body_bytes,
        "stream_path": stream_path,
    }


def validate_inbox_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``inbox:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("inbox")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["inbox must be a mapping"]

    errors: list[str] = []
    for bk in ("enabled", "quarantine", "auto_dispatch", "auto_route_allowlisted_intel"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"inbox.{bk} must be a boolean")
    if raw.get("auto_dispatch") is True:
        errors.append("inbox.auto_dispatch cannot be true (triage_inbox is permanently quarantined)")
    if raw.get("quarantine") is False:
        errors.append("inbox.quarantine cannot be false")
    for pk in ("stream_path", "path"):
        if pk in raw and raw[pk] is not None:
            if _safe_rel_inbox_path(raw[pk]) is None:
                errors.append(f"inbox.{pk} must be a safe repo-relative path")
    for ik in ("rate_limit_per_hour", "max_body_bytes"):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < 1:
                errors.append(f"inbox.{ik} must be a positive integer")
    return errors


def load_release_playbook_config(
    cfg: dict[str, Any] | None = None,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``release_playbook:`` block with monotonic assurance clamping.

    ``master_policy.yaml`` can only raise the assurance ``profile`` or enable stricter
    gates (``require_clean_tree``, ``require_head_pinned_receipts``, ``formal_qa``,
    ``visual_qa``, ``i18n_sync``), never weaken them. Symlinked ``CNS_GLOBAL_HOME`` /
    ``master_policy.yaml`` fails closed with ``SwarmCNSConfigError``.
    """
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_rp = raw_cfg.get("release_playbook")
    rp = dict(raw_rp) if isinstance(raw_rp, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_rp_raw = mp.get("release_playbook")
    mp_rp = dict(mp_rp_raw) if isinstance(mp_rp_raw, dict) else {}

    profile = _normalize_release_playbook_profile(rp.get("profile")) or "standard"
    mp_profile = _normalize_release_playbook_profile(mp_rp.get("profile"))
    if mp_profile and _RELEASE_PLAYBOOK_PROFILE_RANK[mp_profile] > _RELEASE_PLAYBOOK_PROFILE_RANK[profile]:
        profile = mp_profile

    require_clean_tree = True
    if "require_clean_tree" in rp and rp["require_clean_tree"] is not None:
        coerced_ct = _coerce_opt_bool(rp["require_clean_tree"])
        if coerced_ct is not None:
            require_clean_tree = coerced_ct
    if mp_rp.get("require_clean_tree") is True:
        require_clean_tree = True

    require_head_pinned = True
    if "require_head_pinned_receipts" in rp and rp["require_head_pinned_receipts"] is not None:
        coerced_hp = _coerce_opt_bool(rp["require_head_pinned_receipts"])
        if coerced_hp is not None:
            require_head_pinned = coerced_hp
    if mp_rp.get("require_head_pinned_receipts") is True:
        require_head_pinned = True

    raw_fq = rp.get("formal_qa") if isinstance(rp.get("formal_qa"), dict) else {}
    mp_fq = mp_rp.get("formal_qa") if isinstance(mp_rp.get("formal_qa"), dict) else {}

    fq_enabled = False
    if "enabled" in raw_fq and raw_fq["enabled"] is not None:
        coerced_fq = _coerce_opt_bool(raw_fq["enabled"])
        if coerced_fq is not None:
            fq_enabled = coerced_fq
    if mp_fq.get("enabled") is True:
        fq_enabled = True

    fq_tier = _normalize_release_playbook_profile(raw_fq.get("tier")) or (
        str(raw_fq.get("tier") or "").strip().lower().replace("-", "_") or profile
    )
    mp_fq_tier = _normalize_release_playbook_profile(mp_fq.get("tier"))
    if (
        mp_fq_tier
        and fq_tier in _RELEASE_PLAYBOOK_PROFILE_RANK
        and _RELEASE_PLAYBOOK_PROFILE_RANK[mp_fq_tier] > _RELEASE_PLAYBOOK_PROFILE_RANK[fq_tier]
    ):
        fq_tier = mp_fq_tier
    elif mp_fq_tier and fq_tier not in _RELEASE_PLAYBOOK_PROFILE_RANK:
        fq_tier = mp_fq_tier

    req_cm = False
    if "require_cross_model_verifier" in raw_fq and raw_fq["require_cross_model_verifier"] is not None:
        coerced_cm = _coerce_opt_bool(raw_fq["require_cross_model_verifier"])
        if coerced_cm is not None:
            req_cm = coerced_cm
    if mp_fq.get("require_cross_model_verifier") is True:
        req_cm = True

    fq_commands = _normalize_str_list(raw_fq.get("commands"), lowercase=False)
    for mp_cmd in _normalize_str_list(mp_fq.get("commands"), lowercase=False):
        if mp_cmd not in fq_commands:
            fq_commands.append(mp_cmd)

    def _sub_enabled(key: str) -> bool:
        val = False
        sub = rp.get(key)
        if isinstance(sub, dict) and sub.get("enabled") is not None:
            c = _coerce_opt_bool(sub.get("enabled"))
            if c is not None:
                val = c
        mp_sub = mp_rp.get(key)
        if isinstance(mp_sub, dict) and mp_sub.get("enabled") is True:
            val = True
        return val

    publish_channels = _normalize_str_list(rp.get("publish_channels"), lowercase=False)

    return {
        "profile": profile,
        "require_clean_tree": require_clean_tree,
        "require_head_pinned_receipts": require_head_pinned,
        "formal_qa": {
            "enabled": fq_enabled,
            "tier": fq_tier,
            "require_cross_model_verifier": req_cm,
            "commands": fq_commands,
        },
        "visual_qa": {"enabled": _sub_enabled("visual_qa")},
        "i18n_sync": {"enabled": _sub_enabled("i18n_sync")},
        "publish_channels": publish_channels,
    }


def validate_release_playbook_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``release_playbook:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("release_playbook")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["release_playbook must be a mapping"]

    errors: list[str] = []
    if "profile" in raw and raw["profile"] is not None:
        if not isinstance(raw["profile"], str) or _normalize_release_playbook_profile(raw["profile"]) is None:
            errors.append("release_playbook.profile must be minimal, standard, or high_assurance")
    for bk in ("require_clean_tree", "require_head_pinned_receipts"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"release_playbook.{bk} must be a boolean")
    if "formal_qa" in raw and raw["formal_qa"] is not None:
        fq = raw["formal_qa"]
        if not isinstance(fq, dict):
            errors.append("release_playbook.formal_qa must be a mapping")
        else:
            for bk in ("enabled", "require_cross_model_verifier"):
                if bk in fq and fq[bk] is not None and not isinstance(fq[bk], bool):
                    errors.append(f"release_playbook.formal_qa.{bk} must be a boolean")
            if "tier" in fq and fq["tier"] is not None and not isinstance(fq["tier"], str):
                errors.append("release_playbook.formal_qa.tier must be a string")
            if "commands" in fq and fq["commands"] is not None:
                cmds = fq["commands"]
                if not isinstance(cmds, list) or not all(isinstance(c, str) and c.strip() for c in cmds):
                    errors.append("release_playbook.formal_qa.commands must be a list of non-empty strings")
    for sub_k in ("visual_qa", "i18n_sync"):
        if sub_k in raw and raw[sub_k] is not None:
            sub = raw[sub_k]
            if not isinstance(sub, dict):
                errors.append(f"release_playbook.{sub_k} must be a mapping")
            elif "enabled" in sub and sub["enabled"] is not None and not isinstance(sub["enabled"], bool):
                errors.append(f"release_playbook.{sub_k}.enabled must be a boolean")
    if "publish_channels" in raw and raw["publish_channels"] is not None:
        pc = raw["publish_channels"]
        if not isinstance(pc, list) or not all(isinstance(c, str) and c.strip() for c in pc):
            errors.append("release_playbook.publish_channels must be a list of non-empty strings")
    return errors


# ---------------------------------------------------------------------------
# v1.9.0 Governance, Autopilot v2, Cross-Repo & Community Configs (Zero-Tax Off)
# ---------------------------------------------------------------------------

VALID_GOVERNANCE_MODES: tuple[str, ...] = ("off", "shadow", "enforced")
_GOVERNANCE_MODE_RANK: dict[str, int] = {
    "off": 0,
    "shadow": 1,
    "enforced": 2,
}
VALID_SELF_IMPROVEMENT_TIERS: tuple[str, ...] = ("L0", "L1", "L2", "L3", "L4")
_SELF_IMPROVEMENT_TIER_RANK: dict[str, int] = {
    "L0": 0,
    "L1": 1,
    "L2": 2,
    "L3": 3,
    "L4": 4,
}
VALID_OVERRIDE_EXPIRE_ACTIONS: tuple[str, ...] = ("hold_until_human_resume", "revert_to_base")
VALID_COMMUNITY_SUPPORT_MODES: tuple[str, ...] = (
    "support_public_quarantined",
    "private_only",
    "disabled",
)
_CROSS_REPO_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def _normalize_self_improvement_tier(raw: Any) -> str | None:
    if raw is None:
        return None
    clean = str(raw).strip().upper()
    return clean if clean in _SELF_IMPROVEMENT_TIER_RANK else None


def _normalize_governance_mode(raw: Any) -> str | None:
    if raw is None:
        return None
    clean = str(raw).strip().lower()
    return clean if clean in _GOVERNANCE_MODE_RANK else None


def load_governance_config(
    cfg: dict[str, Any] | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``governance:`` block with zero-tax off defaults and monotonic clamping."""
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_gov = raw_cfg.get("governance")
    gov = dict(raw_gov) if isinstance(raw_gov, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_gov = mp.get("governance") if isinstance(mp.get("governance"), dict) else {}

    explicit_enabled = _coerce_opt_bool(gov.get("enabled")) if "enabled" in gov and gov.get("enabled") is not None else None
    enabled = bool(explicit_enabled) if explicit_enabled is not None else False
    if "enabled" in mp_gov and mp_gov.get("enabled") is not None:
        if _coerce_opt_bool(mp_gov.get("enabled")) is False:
            enabled = False

    mode = _normalize_governance_mode(gov.get("mode")) or ("shadow" if enabled else "off")
    if not enabled:
        mode = "off"
    mp_mode = _normalize_governance_mode(mp_gov.get("mode"))
    if mp_mode is not None and _GOVERNANCE_MODE_RANK[mode] > _GOVERNANCE_MODE_RANK[mp_mode]:
        mode = mp_mode
        if mode == "off":
            enabled = False

    constitution_enabled = True
    if "constitution_enabled" in gov and gov["constitution_enabled"] is not None:
        coerced_ce = _coerce_opt_bool(gov["constitution_enabled"])
        if coerced_ce is not None:
            constitution_enabled = coerced_ce
    if mp_gov.get("constitution_enabled") is True or mp.get("constitution_enabled") is True:
        constitution_enabled = True

    tier = _normalize_self_improvement_tier(gov.get("self_improvement_tier")) or "L1"
    mp_tier = _normalize_self_improvement_tier(mp_gov.get("self_improvement_tier") or mp.get("self_improvement_tier"))
    if mp_tier is not None and _SELF_IMPROVEMENT_TIER_RANK[mp_tier] < _SELF_IMPROVEMENT_TIER_RANK[tier]:
        tier = mp_tier

    daily_candidates: list[float] = []
    hourly_candidates: list[float] = []
    for src in (gov, mp_gov, mp):
        dc = _positive_finite_float(src.get("daily_cap_usd"))
        if dc is not None:
            daily_candidates.append(dc)
        hc = _positive_finite_float(src.get("spend_cap_hourly_usd"))
        if hc is not None:
            hourly_candidates.append(hc)
    daily_cap_usd = min(daily_candidates) if daily_candidates else None
    spend_cap_hourly_usd = min(hourly_candidates) if hourly_candidates else None

    max_open_dec = _clamp_int_bound(gov.get("max_open_agent_decisions_per_epic"), default=10, minimum=1, maximum=100)
    if "max_open_agent_decisions_per_epic" in mp_gov and mp_gov["max_open_agent_decisions_per_epic"] is not None:
        max_open_dec = min(
            max_open_dec,
            _clamp_int_bound(mp_gov["max_open_agent_decisions_per_epic"], default=max_open_dec, minimum=1, maximum=100),
        )

    arbiter_cascade_limit = _clamp_int_bound(gov.get("arbiter_cascade_limit"), default=1, minimum=0, maximum=10)
    if "arbiter_cascade_limit" in mp_gov and mp_gov["arbiter_cascade_limit"] is not None:
        arbiter_cascade_limit = min(
            arbiter_cascade_limit,
            _clamp_int_bound(mp_gov["arbiter_cascade_limit"], default=arbiter_cascade_limit, minimum=0, maximum=10),
        )

    shadow_require_coverage = True
    if "shadow_require_coverage" in gov and gov["shadow_require_coverage"] is not None:
        coerced_sc = _coerce_opt_bool(gov["shadow_require_coverage"])
        if coerced_sc is not None:
            shadow_require_coverage = coerced_sc
    if mp_gov.get("shadow_require_coverage") is True:
        shadow_require_coverage = True

    default_ttl = _clamp_int_bound(gov.get("default_override_ttl_seconds"), default=3600, minimum=60, maximum=86400)
    if "default_override_ttl_seconds" in mp_gov and mp_gov["default_override_ttl_seconds"] is not None:
        default_ttl = min(
            default_ttl,
            _clamp_int_bound(mp_gov["default_override_ttl_seconds"], default=default_ttl, minimum=60, maximum=86400),
        )

    on_expire = str(gov.get("on_expire") or "hold_until_human_resume").strip().lower()
    if on_expire not in VALID_OVERRIDE_EXPIRE_ACTIONS:
        on_expire = "hold_until_human_resume"
    if str(mp_gov.get("on_expire") or "").strip().lower() == "hold_until_human_resume":
        on_expire = "hold_until_human_resume"

    preset: str | None = None
    raw_preset = gov.get("preset")
    if isinstance(raw_preset, str):
        clean_p = raw_preset.strip()
        if clean_p and "/" not in clean_p and "\\" not in clean_p and ".." not in clean_p:
            preset = clean_p

    return {
        "enabled": enabled,
        "explicit_enabled": explicit_enabled,
        "mode": mode,
        "constitution_enabled": constitution_enabled,
        "constitution_immutable": True,
        "self_improvement_tier": tier,
        "daily_cap_usd": daily_cap_usd,
        "spend_cap_hourly_usd": spend_cap_hourly_usd,
        "max_open_agent_decisions_per_epic": max_open_dec,
        "arbiter_cascade_limit": arbiter_cascade_limit,
        "shadow_require_coverage": shadow_require_coverage,
        "default_override_ttl_seconds": default_ttl,
        "on_expire": on_expire,
        "preset": preset,
    }


def validate_governance_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``governance:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("governance")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["governance must be a mapping"]

    errors: list[str] = []
    for bk in ("enabled", "constitution_enabled", "shadow_require_coverage"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"governance.{bk} must be a boolean")
    if raw.get("constitution_immutable") is False:
        errors.append("governance.constitution_immutable cannot be false")
    if "mode" in raw and raw["mode"] is not None:
        if not isinstance(raw["mode"], str) or _normalize_governance_mode(raw["mode"]) is None:
            errors.append(f"governance.mode must be one of {', '.join(VALID_GOVERNANCE_MODES)}")
    if "self_improvement_tier" in raw and raw["self_improvement_tier"] is not None:
        if not isinstance(raw["self_improvement_tier"], str) or _normalize_self_improvement_tier(raw["self_improvement_tier"]) is None:
            errors.append(f"governance.self_improvement_tier must be one of {', '.join(VALID_SELF_IMPROVEMENT_TIERS)}")
    for fk in ("daily_cap_usd", "spend_cap_hourly_usd"):
        if fk in raw and raw[fk] is not None:
            fv = raw[fk]
            if isinstance(fv, bool) or not isinstance(fv, (int, float)) or not math.isfinite(float(fv)) or float(fv) <= 0:
                errors.append(f"governance.{fk} must be a positive finite number")
    for ik, lo, hi in (
        ("max_open_agent_decisions_per_epic", 1, 100),
        ("arbiter_cascade_limit", 0, 10),
        ("default_override_ttl_seconds", 60, 86400),
    ):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < lo or iv > hi:
                errors.append(f"governance.{ik} must be an integer between {lo} and {hi}")
    if "on_expire" in raw and raw["on_expire"] is not None:
        oe = raw["on_expire"]
        if not isinstance(oe, str) or oe.strip().lower() not in VALID_OVERRIDE_EXPIRE_ACTIONS:
            errors.append(f"governance.on_expire must be one of {', '.join(VALID_OVERRIDE_EXPIRE_ACTIONS)}")
    if "preset" in raw and raw["preset"] is not None:
        pr = raw["preset"]
        if not isinstance(pr, str) or not pr.strip() or "/" in pr or "\\" in pr or ".." in pr:
            errors.append("governance.preset must be a safe non-empty preset string")
    return errors


def load_autopilot_v2_config(
    cfg: dict[str, Any] | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``autopilot_v2:`` block with zero-tax off defaults and monotonic clamping."""
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_v2 = raw_cfg.get("autopilot_v2")
    v2 = dict(raw_v2) if isinstance(raw_v2, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_ap = mp.get("autopilot") if isinstance(mp.get("autopilot"), dict) else {}
    mp_v2 = mp.get("autopilot_v2") if isinstance(mp.get("autopilot_v2"), dict) else {}

    def _bool_opt(key: str, *, default: bool = False) -> bool:
        val = default
        if key in v2 and v2[key] is not None:
            c = _coerce_opt_bool(v2[key])
            if c is not None:
                val = c
        for src in (mp_v2, mp_ap, mp):
            if key in src and src[key] is not None and _coerce_opt_bool(src[key]) is False:
                val = False
        return val

    enabled = _bool_opt("enabled", default=False)
    if mp_ap.get("enabled") is False or mp.get("enabled") is False:
        enabled = False

    self_heal_enabled = _bool_opt("self_heal_enabled", default=False) if enabled else False
    multi_wave_enabled = _bool_opt("multi_wave_enabled", default=False) if enabled else False
    auto_pr_enabled = _bool_opt("auto_pr_enabled", default=False) if enabled else False

    def _int_min_clamp(key: str, *, default: int, minimum: int, maximum: int) -> int:
        val = _clamp_int_bound(v2.get(key), default=default, minimum=minimum, maximum=maximum)
        for src in (mp_v2, mp_ap):
            if key in src and src[key] is not None:
                val = min(val, _clamp_int_bound(src[key], default=val, minimum=minimum, maximum=maximum))
        return val

    canary_gate_enabled = True
    if "canary_gate_enabled" in v2 and v2["canary_gate_enabled"] is not None:
        c_can = _coerce_opt_bool(v2["canary_gate_enabled"])
        if c_can is not None:
            canary_gate_enabled = c_can
    if mp_v2.get("canary_gate_enabled") is True or mp_ap.get("canary_gate_enabled") is True:
        canary_gate_enabled = True

    floor_candidates: list[float] = [0.50]
    for src in (v2, mp_v2, mp_ap):
        fl = _positive_finite_float(src.get("default_run_cost_floor_usd"))
        if fl is not None:
            floor_candidates.append(fl)
    default_run_cost_floor_usd = max(floor_candidates)

    idle_timeout_seconds = _nonneg_finite_float(
        v2.get("idle_timeout_seconds"),
        default=DEFAULT_AUTOPILOT_IDLE_TIMEOUT_SECONDS,
        maximum=MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS,
    )
    repeat_output_threshold = _clamp_int_bound(
        v2.get("repeat_output_threshold"),
        default=DEFAULT_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD,
        minimum=0,
        maximum=MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD,
    )
    for src in (mp_v2, mp_ap, mp):
        if "idle_timeout_seconds" in src:
            idle_timeout_seconds = _clamp_stall_float(
                idle_timeout_seconds,
                src.get("idle_timeout_seconds"),
                maximum=MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS,
            )
        if "repeat_output_threshold" in src:
            repeat_output_threshold = _clamp_stall_int(
                repeat_output_threshold,
                src.get("repeat_output_threshold"),
                maximum=MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD,
            )

    return {
        "enabled": enabled,
        "self_heal_enabled": self_heal_enabled,
        "max_self_heal_retries": _int_min_clamp("max_self_heal_retries", default=2, minimum=0, maximum=10),
        "max_total_self_heal_retries_per_epic_24h": _int_min_clamp(
            "max_total_self_heal_retries_per_epic_24h", default=10, minimum=0, maximum=50
        ),
        "multi_wave_enabled": multi_wave_enabled,
        "max_waves": _int_min_clamp("max_waves", default=1, minimum=1, maximum=20),
        "max_verifier_rounds": _int_min_clamp("max_verifier_rounds", default=2, minimum=1, maximum=5),
        "auto_pr_enabled": auto_pr_enabled,
        "auto_merge": False,
        "max_card_files": _int_min_clamp("max_card_files", default=25, minimum=1, maximum=200),
        "max_card_loc": _int_min_clamp("max_card_loc", default=1500, minimum=50, maximum=20000),
        "max_runner_invocations_per_hour": _int_min_clamp(
            "max_runner_invocations_per_hour", default=12, minimum=1, maximum=120
        ),
        "max_runner_wall_minutes_per_hour": _int_min_clamp(
            "max_runner_wall_minutes_per_hour", default=90, minimum=1, maximum=480
        ),
        "default_run_cost_floor_usd": default_run_cost_floor_usd,
        "consecutive_rollback_cooloff_threshold": _int_min_clamp(
            "consecutive_rollback_cooloff_threshold", default=2, minimum=1, maximum=10
        ),
        "rejected_pr_cooloff_threshold": _int_min_clamp(
            "rejected_pr_cooloff_threshold", default=3, minimum=1, maximum=20
        ),
        "canary_gate_enabled": canary_gate_enabled,
        "max_reflex_wakes_per_minute": _int_min_clamp(
            "max_reflex_wakes_per_minute", default=5, minimum=1, maximum=60
        ),
        "max_consecutive_failures": _int_min_clamp(
            "max_consecutive_failures",
            default=DEFAULT_MAX_CONSECUTIVE_FAILURES,
            minimum=MIN_MAX_CONSECUTIVE_FAILURES,
            maximum=MAX_MAX_CONSECUTIVE_FAILURES,
        ),
        "idle_timeout_seconds": idle_timeout_seconds,
        "repeat_output_threshold": repeat_output_threshold,
    }


def validate_autopilot_v2_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``autopilot_v2:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("autopilot_v2")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["autopilot_v2 must be a mapping"]

    errors: list[str] = []
    for bk in (
        "enabled",
        "self_heal_enabled",
        "multi_wave_enabled",
        "auto_pr_enabled",
        "auto_merge",
        "canary_gate_enabled",
    ):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"autopilot_v2.{bk} must be a boolean")
    if raw.get("auto_merge") is True:
        errors.append("autopilot_v2.auto_merge cannot be true (human merge is mandatory)")
    for ik, lo, hi in (
        ("max_self_heal_retries", 0, 10),
        ("max_total_self_heal_retries_per_epic_24h", 0, 50),
        ("max_waves", 1, 20),
        ("max_verifier_rounds", 1, 5),
        ("max_card_files", 1, 200),
        ("max_card_loc", 50, 20000),
        ("max_runner_invocations_per_hour", 1, 120),
        ("max_runner_wall_minutes_per_hour", 1, 480),
        ("consecutive_rollback_cooloff_threshold", 1, 10),
        ("rejected_pr_cooloff_threshold", 1, 20),
        ("max_reflex_wakes_per_minute", 1, 60),
        ("max_consecutive_failures", MIN_MAX_CONSECUTIVE_FAILURES, MAX_MAX_CONSECUTIVE_FAILURES),
        ("repeat_output_threshold", 0, MAX_AUTOPILOT_REPEAT_OUTPUT_THRESHOLD),
    ):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < lo or iv > hi:
                errors.append(f"autopilot_v2.{ik} must be an integer between {lo} and {hi}")
    if "idle_timeout_seconds" in raw and raw["idle_timeout_seconds"] is not None:
        it = raw["idle_timeout_seconds"]
        if (
            isinstance(it, bool)
            or not isinstance(it, (int, float))
            or not math.isfinite(float(it))
            or float(it) < 0.0
            or float(it) > MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS
        ):
            errors.append(
                f"autopilot_v2.idle_timeout_seconds must be a finite number between 0 and {int(MAX_AUTOPILOT_IDLE_TIMEOUT_SECONDS)}"
            )
    if "default_run_cost_floor_usd" in raw and raw["default_run_cost_floor_usd"] is not None:
        fv = raw["default_run_cost_floor_usd"]
        if isinstance(fv, bool) or not isinstance(fv, (int, float)) or not math.isfinite(float(fv)) or float(fv) <= 0:
            errors.append("autopilot_v2.default_run_cost_floor_usd must be a positive finite number")
    return errors


def load_cross_repo_config(
    cfg: dict[str, Any] | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``cross_repo:`` block with zero-tax off defaults and monotonic clamping."""
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_cr = raw_cfg.get("cross_repo")
    cr = dict(raw_cr) if isinstance(raw_cr, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_cr = mp.get("cross_repo") if isinstance(mp.get("cross_repo"), dict) else {}

    enabled = False
    if "enabled" in cr and cr["enabled"] is not None:
        c_en = _coerce_opt_bool(cr["enabled"])
        if c_en is not None:
            enabled = c_en
    if mp_cr.get("enabled") is False or mp.get("cross_repo_enabled") is False:
        enabled = False

    stall_candidates: list[float] = []
    for src in (cr, mp_cr):
        for sk in ("opaque_stall_hours", "cross_repo_opaque_stall_hours"):
            val = _positive_finite_float(src.get(sk))
            if val is not None:
                stall_candidates.append(min(8760.0, val))
    opaque_stall_hours = min(stall_candidates) if stall_candidates else 24.0

    max_depth = _clamp_int_bound(cr.get("max_depth"), default=8, minimum=1, maximum=16)
    if "max_depth" in mp_cr and mp_cr["max_depth"] is not None:
        max_depth = min(max_depth, _clamp_int_bound(mp_cr["max_depth"], default=max_depth, minimum=1, maximum=16))

    verify_trust = True
    if "verify_trust" in cr and cr["verify_trust"] is not None:
        c_vt = _coerce_opt_bool(cr["verify_trust"])
        if c_vt is not None:
            verify_trust = c_vt
    if mp_cr.get("verify_trust") is True:
        verify_trust = True

    allowed_repos = [
        s for s in _normalize_str_list(cr.get("allowed_repos"), lowercase=True)
        if _CROSS_REPO_SLUG_RE.fullmatch(s)
    ]
    if isinstance(mp_cr.get("allowed_repos"), list):
        mp_allowed = {
            s for s in _normalize_str_list(mp_cr.get("allowed_repos"), lowercase=True)
            if _CROSS_REPO_SLUG_RE.fullmatch(s)
        }
        allowed_repos = [s for s in allowed_repos if s in mp_allowed] if allowed_repos else sorted(mp_allowed)

    return {
        "enabled": enabled,
        "opaque_stall_hours": opaque_stall_hours,
        "max_depth": max_depth,
        "verify_trust": verify_trust,
        "allow_private_metadata_leak": False,
        "allowed_repos": allowed_repos,
    }


def validate_cross_repo_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``cross_repo:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("cross_repo")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["cross_repo must be a mapping"]

    errors: list[str] = []
    for bk in ("enabled", "verify_trust", "allow_private_metadata_leak"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"cross_repo.{bk} must be a boolean")
    if raw.get("allow_private_metadata_leak") is True:
        errors.append("cross_repo.allow_private_metadata_leak cannot be true (opaque isolation is mandatory)")
    for sk in ("opaque_stall_hours", "cross_repo_opaque_stall_hours"):
        if sk in raw and raw[sk] is not None:
            sv = raw[sk]
            if isinstance(sv, bool) or not isinstance(sv, (int, float)) or not math.isfinite(float(sv)) or float(sv) <= 0:
                errors.append(f"cross_repo.{sk} must be a positive finite number")
    if "max_depth" in raw and raw["max_depth"] is not None:
        md = raw["max_depth"]
        if isinstance(md, bool) or not isinstance(md, int) or md < 1 or md > 16:
            errors.append("cross_repo.max_depth must be an integer between 1 and 16")
    if "allowed_repos" in raw and raw["allowed_repos"] is not None:
        ar = raw["allowed_repos"]
        if not isinstance(ar, list) or not all(isinstance(x, str) and _CROSS_REPO_SLUG_RE.fullmatch(x.strip()) for x in ar):
            errors.append("cross_repo.allowed_repos must be a list of valid lowercase repo slugs")
    return errors


def load_community_config(
    cfg: dict[str, Any] | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``community:`` block with zero-tax off defaults and monotonic clamping."""
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_cm = raw_cfg.get("community")
    cm = dict(raw_cm) if isinstance(raw_cm, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_cm = mp.get("community") if isinstance(mp.get("community"), dict) else {}

    def _bool_opt(key: str, *, default: bool = False) -> bool:
        val = default
        if key in cm and cm[key] is not None:
            c = _coerce_opt_bool(cm[key])
            if c is not None:
                val = c
        if key in mp_cm and mp_cm[key] is not None and _coerce_opt_bool(mp_cm[key]) is False:
            val = False
        return val

    enabled = _bool_opt("enabled", default=False)
    github_sync_enabled = _bool_opt("github_sync_enabled", default=False) if enabled else False
    support_email_enabled = _bool_opt("support_email_enabled", default=False) if enabled else False
    ship_notify_enabled = _bool_opt("ship_notify_enabled", default=False) if enabled else False

    support_mode = str(cm.get("support_mode") or "support_public_quarantined").strip().lower()
    if support_mode not in VALID_COMMUNITY_SUPPORT_MODES:
        support_mode = "support_public_quarantined"
    mp_sm = str(mp_cm.get("support_mode") or "").strip().lower()
    if mp_sm == "disabled":
        support_mode = "disabled"
    elif mp_sm == "private_only" and support_mode == "support_public_quarantined":
        support_mode = "private_only"

    def _rate_clamp(key: str, *, default: int, maximum: int) -> int:
        val = _clamp_int_bound(cm.get(key), default=default, minimum=0, maximum=maximum)
        if key in mp_cm and mp_cm[key] is not None:
            val = min(val, _clamp_int_bound(mp_cm[key], default=val, minimum=0, maximum=maximum))
        return val

    owner_repo: str | None = None
    raw_or = cm.get("owner_repo")
    if isinstance(raw_or, str):
        clean_or = raw_or.strip().strip("/")
        if _UPSTREAM_REPO_RE.fullmatch(clean_or):
            owner_repo = clean_or

    return {
        "enabled": enabled,
        "github_sync_enabled": github_sync_enabled,
        "support_email_enabled": support_email_enabled,
        "support_mode": support_mode,
        "auto_send_replies": False,
        "ship_notify_enabled": ship_notify_enabled,
        "max_prs_per_hour": _rate_clamp("max_prs_per_hour", default=3, maximum=20),
        "max_github_replies_per_hour": _rate_clamp("max_github_replies_per_hour", default=10, maximum=60),
        "max_emails_per_hour": _rate_clamp("max_emails_per_hour", default=5, maximum=60),
        "max_replies_per_thread_per_day": _rate_clamp("max_replies_per_thread_per_day", default=2, maximum=10),
        "owner_repo": owner_repo,
    }


def validate_community_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``community:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("community")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["community must be a mapping"]

    errors: list[str] = []
    for bk in (
        "enabled",
        "github_sync_enabled",
        "support_email_enabled",
        "auto_send_replies",
        "ship_notify_enabled",
    ):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"community.{bk} must be a boolean")
    if raw.get("auto_send_replies") is True:
        errors.append("community.auto_send_replies cannot be true (human send confirmation is mandatory)")
    if "support_mode" in raw and raw["support_mode"] is not None:
        sm = raw["support_mode"]
        if not isinstance(sm, str) or sm.strip().lower() not in VALID_COMMUNITY_SUPPORT_MODES:
            errors.append(f"community.support_mode must be one of {', '.join(VALID_COMMUNITY_SUPPORT_MODES)}")
    for ik, hi in (
        ("max_prs_per_hour", 20),
        ("max_github_replies_per_hour", 60),
        ("max_emails_per_hour", 60),
        ("max_replies_per_thread_per_day", 10),
    ):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < 0 or iv > hi:
                errors.append(f"community.{ik} must be an integer between 0 and {hi}")
    if "owner_repo" in raw and raw["owner_repo"] is not None:
        or_val = raw["owner_repo"]
        if not isinstance(or_val, str) or not _UPSTREAM_REPO_RE.fullmatch(or_val.strip().strip("/")):
            errors.append("community.owner_repo must be a valid 'owner/repo' slug")
    return errors


PINNED_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SAFE_CATALOG_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._:/-]{0,127}$")
VALID_OSI_SKILL_LICENSES: tuple[str, ...] = (
    "MIT",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "BSD-3-Clause-Clear",
    "BSD-2-Clause-Patent",
    "ISC",
    "CC0-1.0",
)
DEFAULT_MAX_EXTERNAL_SKILL_BYTES = 65_536
DEFAULT_MAX_EXTERNAL_SKILL_FRONTMATTER_BYTES = 1_024


def _normalize_catalog_subdir(raw: Any) -> tuple[str, str | None]:
    """Normalize optional ``skills_subdir`` / ``path_prefix`` and reject path traversal."""
    if raw is None:
        return ("", None)
    if not isinstance(raw, str):
        return ("", "skills_subdir must be a string")
    s = raw.strip().replace("\\", "/")
    if "\x00" in s:
        return ("", "skills_subdir contains null byte")
    if s.startswith("/"):
        return ("", "skills_subdir must be repo-relative (no leading '/')")
    while s.startswith("./"):
        s = s[2:]
    s = re.sub(r"/+", "/", s).strip("/")
    if not s or s == ".":
        return ("", None)
    parts = s.split("/")
    if any(p in ("", ".", "..") for p in parts) or any(p.startswith(".") for p in parts):
        return ("", f"skills_subdir contains unsafe path segment: {raw!r}")
    return (s, None)


def _normalize_osi_license_token(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    low = s.lower()
    for canonical in VALID_OSI_SKILL_LICENSES:
        if low == canonical.lower():
            return canonical
    if low == "bsd-2" or low == "bsd 2-clause":
        return "BSD-2-Clause"
    if low == "bsd-3" or low == "bsd 3-clause":
        return "BSD-3-Clause"
    if low in ("apache", "apache2", "apache 2.0", "apache-2"):
        return "Apache-2.0"
    if low in ("cc0", "cc0 1.0"):
        return "CC0-1.0"
    return None


def _parse_trusted_catalog_entry(
    raw_entry: Any,
    *,
    default_allow_sidecars: bool,
    master_allow_mandated: bool | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Parse one ``skills.trusted_catalogs`` entry; fail closed on non-40-char refs or unsafe slugs."""
    if not isinstance(raw_entry, dict):
        return None, {"raw": str(raw_entry), "reason": "catalog_entry_must_be_mapping"}

    raw_repo = raw_entry.get("repo") or raw_entry.get("github_repo") or ""
    clean_repo = str(raw_repo).strip().strip("/")
    if not clean_repo or not _UPSTREAM_REPO_RE.fullmatch(clean_repo):
        return None, {"repo": clean_repo, "reason": "invalid_catalog_repo_slug"}

    raw_sha = (
        raw_entry.get("commit_sha")
        if raw_entry.get("commit_sha") is not None
        else (
            raw_entry.get("sha")
            if raw_entry.get("sha") is not None
            else raw_entry.get("ref")
        )
    )
    clean_sha = str(raw_sha or "").strip().lower()
    if not PINNED_GIT_SHA_RE.fullmatch(clean_sha):
        return None, {
            "repo": clean_repo,
            "ref": str(raw_sha or ""),
            "reason": "unpinned_ref_requires_40_char_sha",
        }

    subdir_raw = raw_entry.get("skills_subdir") if raw_entry.get("skills_subdir") is not None else raw_entry.get("path_prefix")
    subdir, subdir_err = _normalize_catalog_subdir(subdir_raw)
    if subdir_err:
        return None, {"repo": clean_repo, "commit_sha": clean_sha, "reason": subdir_err}

    raw_id = str(raw_entry.get("id") or raw_entry.get("catalog_id") or clean_repo.lower()).strip().lower()
    if not _SAFE_CATALOG_ID_RE.fullmatch(raw_id):
        return None, {"repo": clean_repo, "commit_sha": clean_sha, "reason": "invalid_catalog_id"}

    enabled = True
    if raw_entry.get("enabled") is not None:
        coerced_en = _coerce_opt_bool(raw_entry.get("enabled"))
        if coerced_en is not None:
            enabled = coerced_en

    # D-20261210-05: allow_mandated_agent_constrained defaults strictly to False.
    allow_mandated = False
    if raw_entry.get("allow_mandated_agent_constrained") is not None:
        coerced_ma = _coerce_opt_bool(raw_entry.get("allow_mandated_agent_constrained"))
        if coerced_ma is True:
            allow_mandated = True
    if master_allow_mandated is False:
        allow_mandated = False

    allow_sidecars = False
    if default_allow_sidecars and raw_entry.get("allow_executable_sidecars") is not None:
        coerced_sc = _coerce_opt_bool(raw_entry.get("allow_executable_sidecars"))
        if coerced_sc is True:
            allow_sidecars = True

    desc = str(raw_entry.get("description") or "").strip()[:200]
    return (
        {
            "id": raw_id,
            "provider": "github",
            "repo": clean_repo,
            "commit_sha": clean_sha,
            "skills_subdir": subdir,
            "enabled": enabled,
            "allow_mandated_agent_constrained": allow_mandated,
            "allow_executable_sidecars": allow_sidecars,
            "description": desc,
        },
        None,
    )


def load_skills_catalog_config(
    cfg: dict[str, Any] | None = None,
    *,
    master_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse optional ``skills:`` external catalog block with zero-network OFF defaults and monotonic tightening.

    Enforces:
      - ``external_discovery_enabled: false`` default
      - ``allow_executable_sidecars: false`` default
      - ``allow_mandated_agent_constrained: false`` default (per ``D-20261210-05``)
      - Immutable 40-char Git commit SHAs ONLY (rejecting floating branches/tags)
      - Fail-closed ``64 KiB`` skill content and ``1024 B`` frontmatter caps
      - Monotonic tightening from ``~/.eos/master_policy.yaml``
    """
    raw_cfg = cfg if isinstance(cfg, dict) else {}
    raw_skills = raw_cfg.get("skills")
    sk = dict(raw_skills) if isinstance(raw_skills, dict) else {}
    mp = _resolve_master_policy_for_clamp(master_policy)
    mp_skills = mp.get("skills") if isinstance(mp.get("skills"), dict) else {}

    external_discovery_enabled = False
    if sk.get("external_discovery_enabled") is not None:
        coerced_ed = _coerce_opt_bool(sk.get("external_discovery_enabled"))
        if coerced_ed is True:
            external_discovery_enabled = True
    if mp_skills.get("external_discovery_enabled") is not None:
        if _coerce_opt_bool(mp_skills.get("external_discovery_enabled")) is False:
            external_discovery_enabled = False
    if mp.get("skills_external_discovery_enabled") is not None:
        if _coerce_opt_bool(mp.get("skills_external_discovery_enabled")) is False:
            external_discovery_enabled = False

    allow_executable_sidecars = False
    if sk.get("allow_executable_sidecars") is not None:
        coerced_es = _coerce_opt_bool(sk.get("allow_executable_sidecars"))
        if coerced_es is True:
            allow_executable_sidecars = True
    if mp_skills.get("allow_executable_sidecars") is not None:
        if _coerce_opt_bool(mp_skills.get("allow_executable_sidecars")) is False:
            allow_executable_sidecars = False

    master_allow_mandated: bool | None = None
    if "allow_mandated_agent_constrained" in mp_skills and mp_skills["allow_mandated_agent_constrained"] is not None:
        master_allow_mandated = _coerce_opt_bool(mp_skills["allow_mandated_agent_constrained"])
    allow_mandated_agent_constrained = False
    if sk.get("allow_mandated_agent_constrained") is not None:
        if _coerce_opt_bool(sk.get("allow_mandated_agent_constrained")) is True:
            allow_mandated_agent_constrained = True
    if master_allow_mandated is False:
        allow_mandated_agent_constrained = False

    max_skill_bytes = _clamp_int_bound(
        sk.get("max_skill_bytes"),
        default=DEFAULT_MAX_EXTERNAL_SKILL_BYTES,
        minimum=1024,
        maximum=DEFAULT_MAX_EXTERNAL_SKILL_BYTES,
    )
    if "max_skill_bytes" in mp_skills and mp_skills["max_skill_bytes"] is not None:
        max_skill_bytes = min(
            max_skill_bytes,
            _clamp_int_bound(
                mp_skills["max_skill_bytes"],
                default=max_skill_bytes,
                minimum=1024,
                maximum=DEFAULT_MAX_EXTERNAL_SKILL_BYTES,
            ),
        )

    max_frontmatter_bytes = _clamp_int_bound(
        sk.get("max_frontmatter_bytes"),
        default=DEFAULT_MAX_EXTERNAL_SKILL_FRONTMATTER_BYTES,
        minimum=128,
        maximum=4096,
    )
    if "max_frontmatter_bytes" in mp_skills and mp_skills["max_frontmatter_bytes"] is not None:
        max_frontmatter_bytes = min(
            max_frontmatter_bytes,
            _clamp_int_bound(
                mp_skills["max_frontmatter_bytes"],
                default=max_frontmatter_bytes,
                minimum=128,
                maximum=4096,
            ),
        )

    allowed_licenses = list(VALID_OSI_SKILL_LICENSES)
    if isinstance(sk.get("allowed_licenses"), list):
        repo_lics = [
            norm for x in sk["allowed_licenses"]
            for norm in [_normalize_osi_license_token(x)]
            if norm is not None
        ]
        allowed_licenses = list(dict.fromkeys(repo_lics))
    if isinstance(mp_skills.get("allowed_licenses"), list):
        mp_lics = {
            norm for x in mp_skills["allowed_licenses"]
            for norm in [_normalize_osi_license_token(x)]
            if norm is not None
        }
        allowed_licenses = [lic for lic in allowed_licenses if lic in mp_lics]

    rejected_catalogs: list[dict[str, Any]] = []
    mp_catalogs_present = "trusted_catalogs" in mp_skills and isinstance(mp_skills.get("trusted_catalogs"), list)
    mp_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    if mp_catalogs_present:
        for raw_mp_cat in mp_skills.get("trusted_catalogs") or ():
            parsed_mp, rej_mp = _parse_trusted_catalog_entry(
                raw_mp_cat,
                default_allow_sidecars=allow_executable_sidecars,
                master_allow_mandated=master_allow_mandated,
            )
            if rej_mp is not None:
                rejected_catalogs.append({**rej_mp, "source": "master_policy"})
            elif parsed_mp is not None:
                mp_by_key[(parsed_mp["repo"].lower(), parsed_mp["commit_sha"])] = parsed_mp

    trusted_catalogs: list[dict[str, Any]] = []
    repo_raw_cats = sk.get("trusted_catalogs") if isinstance(sk.get("trusted_catalogs"), list) else []
    repo_cats_present = "trusted_catalogs" in sk and isinstance(sk.get("trusted_catalogs"), list)

    if repo_cats_present:
        for raw_cat in repo_raw_cats:
            parsed, rej = _parse_trusted_catalog_entry(
                raw_cat,
                default_allow_sidecars=allow_executable_sidecars,
                master_allow_mandated=master_allow_mandated,
            )
            if rej is not None:
                rejected_catalogs.append({**rej, "source": "repo_config"})
                continue
            assert parsed is not None
            if mp_catalogs_present:
                key = (parsed["repo"].lower(), parsed["commit_sha"])
                mp_match = mp_by_key.get(key)
                if mp_match is None:
                    rejected_catalogs.append(
                        {
                            "id": parsed["id"],
                            "repo": parsed["repo"],
                            "commit_sha": parsed["commit_sha"],
                            "reason": "blocked_by_master_policy",
                            "source": "repo_config",
                        }
                    )
                    continue
                parsed["enabled"] = bool(parsed["enabled"]) and bool(mp_match["enabled"])
                parsed["allow_mandated_agent_constrained"] = (
                    bool(parsed["allow_mandated_agent_constrained"])
                    and bool(mp_match["allow_mandated_agent_constrained"])
                )
                parsed["allow_executable_sidecars"] = (
                    bool(parsed["allow_executable_sidecars"])
                    and bool(mp_match["allow_executable_sidecars"])
                )
                if mp_match["skills_subdir"] and not parsed["skills_subdir"]:
                    parsed["skills_subdir"] = mp_match["skills_subdir"]
                elif mp_match["skills_subdir"] and parsed["skills_subdir"] != mp_match["skills_subdir"]:
                    if not parsed["skills_subdir"].startswith(mp_match["skills_subdir"] + "/"):
                        rejected_catalogs.append(
                            {
                                "id": parsed["id"],
                                "repo": parsed["repo"],
                                "commit_sha": parsed["commit_sha"],
                                "reason": "subdir_outside_master_policy_scope",
                                "source": "repo_config",
                            }
                        )
                        continue
            if parsed["enabled"]:
                trusted_catalogs.append(parsed)
    elif mp_catalogs_present:
        for mp_cat in mp_by_key.values():
            if mp_cat["enabled"]:
                trusted_catalogs.append(dict(mp_cat))

    return {
        "external_discovery_enabled": external_discovery_enabled,
        "allow_executable_sidecars": allow_executable_sidecars,
        "allow_mandated_agent_constrained": allow_mandated_agent_constrained,
        "max_skill_bytes": max_skill_bytes,
        "max_frontmatter_bytes": max_frontmatter_bytes,
        "allowed_licenses": allowed_licenses,
        "trusted_catalogs": trusted_catalogs,
        "rejected_catalogs": rejected_catalogs,
        "master_policy_clamped": bool(mp_skills),
    }


def validate_skills_catalog_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``skills:`` external catalog block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("skills")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["skills must be a mapping"]

    errors: list[str] = []
    for bk in ("external_discovery_enabled", "allow_executable_sidecars", "allow_mandated_agent_constrained"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"skills.{bk} must be a boolean")

    if "max_skill_bytes" in raw and raw["max_skill_bytes"] is not None:
        v = raw["max_skill_bytes"]
        if isinstance(v, bool) or not isinstance(v, int) or v < 1024 or v > DEFAULT_MAX_EXTERNAL_SKILL_BYTES:
            errors.append(f"skills.max_skill_bytes must be an integer between 1024 and {DEFAULT_MAX_EXTERNAL_SKILL_BYTES}")
    if "max_frontmatter_bytes" in raw and raw["max_frontmatter_bytes"] is not None:
        v = raw["max_frontmatter_bytes"]
        if isinstance(v, bool) or not isinstance(v, int) or v < 128 or v > 4096:
            errors.append("skills.max_frontmatter_bytes must be an integer between 128 and 4096")

    if "allowed_licenses" in raw and raw["allowed_licenses"] is not None:
        al = raw["allowed_licenses"]
        if not isinstance(al, list):
            errors.append("skills.allowed_licenses must be a list of OSI SPDX identifiers")
        else:
            for item in al:
                if _normalize_osi_license_token(item) is None:
                    errors.append(
                        f"skills.allowed_licenses contains non-OSI or unsupported license {item!r} "
                        f"(allowed: {', '.join(VALID_OSI_SKILL_LICENSES)})"
                    )

    if "trusted_catalogs" in raw and raw["trusted_catalogs"] is not None:
        tc = raw["trusted_catalogs"]
        if not isinstance(tc, list):
            errors.append("skills.trusted_catalogs must be a list of catalog entries")
        else:
            for idx, entry in enumerate(tc):
                if not isinstance(entry, dict):
                    errors.append(f"skills.trusted_catalogs[{idx}] must be a mapping")
                    continue
                _parsed, rej = _parse_trusted_catalog_entry(
                    entry,
                    default_allow_sidecars=True,
                    master_allow_mandated=None,
                )
                if rej is not None:
                    errors.append(f"skills.trusted_catalogs[{idx}] invalid ({rej.get('reason')})")
                for bk in ("enabled", "allow_mandated_agent_constrained", "allow_executable_sidecars"):
                    if bk in entry and entry[bk] is not None and not isinstance(entry[bk], bool):
                        errors.append(f"skills.trusted_catalogs[{idx}].{bk} must be a boolean")
    return errors


_SAFE_LEASE_REMOTE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _validate_safe_rel_playbook_path(raw: Any, label: str) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return f"{label} must be a non-empty repo-relative path string"
    norm = raw.strip().replace("\\", "/")
    if "\x00" in norm or norm.startswith("/") or norm.startswith("~") or re.match(r"^[A-Za-z]:", norm):
        return f"{label} {raw!r} must be repo-relative without leading '/' or '~'"
    if ".." in Path(norm).parts:
        return f"{label} {raw!r} must not contain '..' traversal"
    return None


def load_sync_config(
    cfg: dict[str, Any] | None = None,
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Load optional ``sync:`` block from repo config (defaults ``auto_refs=False`` when omitted)."""
    if isinstance(cfg, dict):
        eff_cfg = cfg
    elif repo_root is not None:
        eff_cfg = load_repo_config(repo_root=Path(repo_root))
    else:
        eff_cfg = load_config()
    raw = eff_cfg.get("sync") if isinstance(eff_cfg, dict) else None
    sec = raw if isinstance(raw, dict) else {}
    auto_refs = sec.get("auto_refs") if isinstance(sec.get("auto_refs"), bool) else False
    raw_remote = sec.get("remote")
    if isinstance(raw_remote, str) and _SAFE_LEASE_REMOTE_RE.fullmatch(raw_remote.strip()) and ".." not in raw_remote:
        remote = raw_remote.strip()
    else:
        remote = "origin"
    raw_timeout = sec.get("timeout_seconds")
    if isinstance(raw_timeout, int) and not isinstance(raw_timeout, bool) and 1 <= raw_timeout <= 120:
        timeout_seconds = raw_timeout
    else:
        timeout_seconds = 8
    read_only_fallback = sec.get("read_only_fallback") if isinstance(sec.get("read_only_fallback"), bool) else True
    return {
        "auto_refs": auto_refs,
        "remote": remote,
        "timeout_seconds": timeout_seconds,
        "read_only_fallback": read_only_fallback,
    }


def validate_sync_config(raw: Any) -> list[str]:
    """Validate optional ``sync:`` block in ``cns_repo_config.yaml``."""
    if raw is None:
        return []
    if not isinstance(raw, dict):
        return ["Configuration must be a YAML mapping"]
    sec = raw.get("sync")
    if sec is None or sec == {}:
        return []
    if not isinstance(sec, dict):
        return ["sync must be a mapping"]

    errors: list[str] = []
    known = {"auto_refs", "remote", "timeout_seconds", "read_only_fallback"}
    unknown = sorted(str(k) for k in sec if str(k) not in known)
    if unknown:
        errors.append(f"sync has unknown key(s): {', '.join(unknown)}")
    for bk in ("auto_refs", "read_only_fallback"):
        if bk in sec and sec[bk] is not None and not isinstance(sec[bk], bool):
            errors.append(f"sync.{bk} must be a boolean")
    if "remote" in sec and sec["remote"] is not None:
        rem = sec["remote"]
        if not isinstance(rem, str) or not _SAFE_LEASE_REMOTE_RE.fullmatch(rem.strip()) or rem.strip() != rem or ".." in rem:
            errors.append(f"sync.remote {rem!r} must be a valid Git remote name")
    if "timeout_seconds" in sec and sec["timeout_seconds"] is not None:
        ts = sec["timeout_seconds"]
        if isinstance(ts, bool) or not isinstance(ts, int) or ts < 1 or ts > 120:
            errors.append("sync.timeout_seconds must be an integer between 1 and 120")
    return errors


def validate_leases_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``leases:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("leases")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["leases must be a mapping"]

    errors: list[str] = []
    known = {
        "remote_enabled",
        "require_remote_lease",
        "remote",
        "ttl_seconds",
        "default_ttl_seconds",
        "fail_open_when_offline",
        "auto_acquire_on_claim",
        "auto_sync_board",
        "cloud_ttl_seconds",
        "read_only_fallback",
        "timeout_seconds",
        "skew_grace_seconds",
        "auto_reclaim_enabled",
        "reclaim_shard_size",
        "cas_max_retries",
        "cas_retry_min_delay_seconds",
        "cas_retry_max_delay_seconds",
    }
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"leases has unknown key(s): {', '.join(unknown)}")
    for bk in (
        "remote_enabled",
        "require_remote_lease",
        "fail_open_when_offline",
        "auto_acquire_on_claim",
        "auto_sync_board",
        "read_only_fallback",
        "auto_reclaim_enabled",
    ):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"leases.{bk} must be a boolean")
    if "remote" in raw and raw["remote"] is not None:
        rem = raw["remote"]
        if not isinstance(rem, str) or not _SAFE_LEASE_REMOTE_RE.fullmatch(rem.strip()) or rem.strip() != rem or ".." in rem:
            errors.append(f"leases.remote {rem!r} must be a valid Git remote name")
    for tk in ("ttl_seconds", "default_ttl_seconds", "cloud_ttl_seconds"):
        if tk in raw and raw[tk] is not None:
            ttl = raw[tk]
            if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl < 60 or ttl > 86400:
                errors.append(f"leases.{tk} must be an integer between 60 and 86400")
    if "timeout_seconds" in raw and raw["timeout_seconds"] is not None:
        ts = raw["timeout_seconds"]
        if isinstance(ts, bool) or not isinstance(ts, int) or ts < 1 or ts > 120:
            errors.append("leases.timeout_seconds must be an integer between 1 and 120")
    if "skew_grace_seconds" in raw and raw["skew_grace_seconds"] is not None:
        sg = raw["skew_grace_seconds"]
        if isinstance(sg, bool) or not isinstance(sg, int) or sg < 0 or sg > 3600:
            errors.append("leases.skew_grace_seconds must be an integer between 0 and 3600")
    if "reclaim_shard_size" in raw and raw["reclaim_shard_size"] is not None:
        rs = raw["reclaim_shard_size"]
        if isinstance(rs, bool) or not isinstance(rs, int) or rs < 1 or rs > 256:
            errors.append("leases.reclaim_shard_size must be an integer between 1 and 256")
    if "cas_max_retries" in raw and raw["cas_max_retries"] is not None:
        cmr = raw["cas_max_retries"]
        if isinstance(cmr, bool) or not isinstance(cmr, int) or cmr < 0 or cmr > 30:
            errors.append("leases.cas_max_retries must be an integer between 0 and 30")
    for dk, lo, hi in (
        ("cas_retry_min_delay_seconds", 0.01, 10.0),
        ("cas_retry_max_delay_seconds", 0.01, 60.0),
    ):
        if dk in raw and raw[dk] is not None:
            dv = raw[dk]
            if isinstance(dv, bool) or not isinstance(dv, (int, float)) or not math.isfinite(float(dv)) or float(dv) < lo or float(dv) > hi:
                errors.append(f"leases.{dk} must be a number between {lo} and {hi}")
    min_d = raw.get("cas_retry_min_delay_seconds")
    max_d = raw.get("cas_retry_max_delay_seconds")
    if (
        isinstance(min_d, (int, float))
        and not isinstance(min_d, bool)
        and isinstance(max_d, (int, float))
        and not isinstance(max_d, bool)
        and float(max_d) < float(min_d)
    ):
        errors.append("leases.cas_retry_max_delay_seconds must be >= leases.cas_retry_min_delay_seconds")
    return errors


VALID_STORAGE_MODES: tuple[str, ...] = ("git_plain", "git_indexed", "federated_refs")
VALID_FSYNC_MODES: tuple[str, ...] = ("strict", "batch", "checkpoint")

DEFAULT_LEASE_TTL_SECONDS: int = 1800
DEFAULT_CAS_MAX_RETRIES: int = 3
DEFAULT_CAS_RETRY_MIN_DELAY_SECONDS: float = 0.1
DEFAULT_CAS_RETRY_MAX_DELAY_SECONDS: float = 0.8
DEFAULT_MAX_RANGE_COMMITS: int = 500


def load_storage_config(cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Parse optional ``storage:`` block with zero-overhead Tier-0 defaults."""
    defaults: dict[str, Any] = {
        "mode": "git_plain",
        "fsync_mode": "strict",
        "auto_scale": True,
        "pinned": False,
        "sqlite_max_retry_attempts": 4,
        "sqlite_retry_min_ms": 25,
        "sqlite_retry_max_ms": 150,
        "sqlite_busy_timeout_ms": 5000,
        "hint_worktrees_threshold": 20,
        "hint_cards_threshold": 250,
        "hint_lock_wait_ms": 500,
    }
    if not isinstance(cfg, Mapping):
        return defaults
    raw = cfg.get("storage")
    if not isinstance(raw, Mapping) or not raw:
        return defaults
    out = dict(defaults)
    mode = raw.get("mode")
    if isinstance(mode, str) and mode.strip() in VALID_STORAGE_MODES:
        out["mode"] = mode.strip()
    fsync_mode = raw.get("fsync_mode")
    if isinstance(fsync_mode, str) and fsync_mode.strip() in VALID_FSYNC_MODES:
        out["fsync_mode"] = fsync_mode.strip()
    if isinstance(raw.get("auto_scale"), bool):
        out["auto_scale"] = raw["auto_scale"]
    if isinstance(raw.get("pinned"), bool):
        out["pinned"] = raw["pinned"]
    for ik, lo, hi in (
        ("sqlite_max_retry_attempts", 1, 20),
        ("sqlite_retry_min_ms", 1, 1000),
        ("sqlite_retry_max_ms", 1, 10000),
        ("sqlite_busy_timeout_ms", 500, 60000),
        ("hint_worktrees_threshold", 1, 100000),
        ("hint_cards_threshold", 1, 1000000),
        ("hint_lock_wait_ms", 1, 60000),
    ):
        val = raw.get(ik)
        if isinstance(val, int) and not isinstance(val, bool) and lo <= val <= hi:
            out[ik] = val
    if int(out["sqlite_retry_max_ms"]) < int(out["sqlite_retry_min_ms"]):
        out["sqlite_retry_max_ms"] = int(out["sqlite_retry_min_ms"])
    return out


DEFAULT_SIZE_WARN_CARDS: int = 500
DEFAULT_SIZE_WARN_DECISIONS: int = 400
MAX_SIZE_WARN_THRESHOLD: int = 1_000_000


def load_epic_size_config(cfg: Mapping[str, Any] | None = None) -> dict[str, int | None]:
    """Parse optional ``epic:`` size-warning thresholds from ``cns/cns_repo_config.yaml``.

    Supports ``epic.size_warn_cards`` and ``epic.size_warn_decisions`` (or a
    ``validation:`` fallback block). Defaults remain ``500`` cards / ``400``
    decisions when unset; an explicit value of ``0`` disables that warning.
    """
    out: dict[str, int | None] = {
        "size_warn_cards": None,
        "size_warn_decisions": None,
    }
    if not isinstance(cfg, Mapping):
        return out
    raw = cfg.get("epic")
    if not isinstance(raw, Mapping):
        raw = cfg.get("validation")
    if not isinstance(raw, Mapping):
        return out
    for key in ("size_warn_cards", "size_warn_decisions"):
        val = raw.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and 0 <= val <= MAX_SIZE_WARN_THRESHOLD:
            out[key] = val
    return out


def validate_storage_config(cfg: Any) -> list[str]:
    """Validate optional ``storage:`` block strictly (mode, fsync_mode, auto_scale, pinned, retry tuning)."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("storage")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["storage must be a mapping"]

    errors: list[str] = []
    known = {
        "mode",
        "fsync_mode",
        "auto_scale",
        "pinned",
        "sqlite_max_retry_attempts",
        "sqlite_retry_min_ms",
        "sqlite_retry_max_ms",
        "sqlite_busy_timeout_ms",
        "hint_worktrees_threshold",
        "hint_cards_threshold",
        "hint_lock_wait_ms",
        "mounts",
        "default_mount",
        "default_backend",
        "default_scope",
        "projection_sinks",
        "allow_plaintext_disk_index",
        "projection_metadata_allowlist",
    }
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"storage has unknown key(s): {', '.join(unknown)}")
    if "mode" in raw and raw["mode"] is not None:
        mode = raw["mode"]
        if not isinstance(mode, str) or mode.strip() not in VALID_STORAGE_MODES:
            errors.append(f"storage.mode must be one of {', '.join(VALID_STORAGE_MODES)}")
    if "fsync_mode" in raw and raw["fsync_mode"] is not None:
        fm = raw["fsync_mode"]
        if not isinstance(fm, str) or fm.strip() not in VALID_FSYNC_MODES:
            errors.append(f"storage.fsync_mode must be one of {', '.join(VALID_FSYNC_MODES)}")
    for bk in ("auto_scale", "pinned", "allow_plaintext_disk_index"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"storage.{bk} must be a boolean")
    for ik, lo, hi in (
        ("sqlite_max_retry_attempts", 1, 20),
        ("sqlite_retry_min_ms", 1, 1000),
        ("sqlite_retry_max_ms", 1, 10000),
        ("sqlite_busy_timeout_ms", 500, 60000),
        ("hint_worktrees_threshold", 1, 100000),
        ("hint_cards_threshold", 1, 1000000),
        ("hint_lock_wait_ms", 1, 60000),
    ):
        if ik in raw and raw[ik] is not None:
            val = raw[ik]
            if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi:
                errors.append(f"storage.{ik} must be an integer between {lo} and {hi}")
    rmin = raw.get("sqlite_retry_min_ms")
    rmax = raw.get("sqlite_retry_max_ms")
    if (
        isinstance(rmin, int)
        and not isinstance(rmin, bool)
        and isinstance(rmax, int)
        and not isinstance(rmax, bool)
        and rmax < rmin
    ):
        errors.append("storage.sqlite_retry_max_ms must be >= storage.sqlite_retry_min_ms")
    return errors


VALID_POD_STRATEGIES: tuple[str, ...] = (
    "balanced",
    "owns_paths",
    "epic",
    "domain",
    "round_robin",
)
VALID_POD_TOPOLOGIES: tuple[str, ...] = (
    "flat",
    "hierarchical",
    "tiered_5",
    "federated",
)
POD_FAILOVER_KEYS: frozenset[str] = frozenset(
    {
        "checkpoint_interval_s",
        "checkpoint_min_interval_s",
        "checkpoint_max_interval_s",
        "pod_heartbeat_ttl_s",
        "skew_grace_seconds",
        "eviction_flush_timeout_s",
        "cas_max_retries",
    }
)
POD_SUBMAPPING_EXTRA_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "pod_id",
        "domain",
        "role",
        "mirror_path",
        "mirror_root",
        "max_agents",
        "max_agents_per_pod",
        "target_agents",
        "enabled",
        "strategy",
        "topology",
        "epics",
        "owns_paths",
    }
)


def _validate_pod_failover_fields(raw: Mapping[str, Any], prefix: str) -> list[str]:
    errors: list[str] = []
    float_bounds = (
        ("checkpoint_interval_s", 0.1, 86400.0),
        ("checkpoint_min_interval_s", 0.1, 86400.0),
        ("checkpoint_max_interval_s", 0.1, 86400.0),
        ("pod_heartbeat_ttl_s", 1.0, 86400.0),
        ("skew_grace_seconds", 0.0, 86400.0),
        ("eviction_flush_timeout_s", 0.1, 3600.0),
    )
    for fk, lo, hi in float_bounds:
        if fk in raw and raw[fk] is not None:
            fv = raw[fk]
            if (
                isinstance(fv, bool)
                or not isinstance(fv, (int, float))
                or not math.isfinite(float(fv))
                or float(fv) < lo
                or float(fv) > hi
            ):
                errors.append(f"{prefix}.{fk} must be a finite number between {lo} and {hi}")
    if "cas_max_retries" in raw and raw["cas_max_retries"] is not None:
        cmr = raw["cas_max_retries"]
        if isinstance(cmr, bool) or not isinstance(cmr, int) or cmr < 0 or cmr > 100:
            errors.append(f"{prefix}.cas_max_retries must be an integer between 0 and 100")
    cmin = raw.get("checkpoint_min_interval_s")
    cmax = raw.get("checkpoint_max_interval_s")
    if (
        isinstance(cmin, (int, float))
        and not isinstance(cmin, bool)
        and isinstance(cmax, (int, float))
        and not isinstance(cmax, bool)
        and float(cmax) < float(cmin)
    ):
        errors.append(
            f"{prefix}.checkpoint_max_interval_s must be >= {prefix}.checkpoint_min_interval_s"
        )
    return errors


def _validate_single_pod_submapping(spec: Mapping[str, Any], prefix: str) -> list[str]:
    errors: list[str] = []
    if "enabled" in spec and spec["enabled"] is not None and not isinstance(spec["enabled"], bool):
        errors.append(f"{prefix}.enabled must be a boolean")
    for ik in ("max_agents", "max_agents_per_pod", "target_agents"):
        if ik in spec and spec[ik] is not None:
            iv = spec[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < 1:
                errors.append(f"{prefix}.{ik} must be a positive integer")
    for sk in ("mirror_path", "mirror_root", "domain", "role", "mount_id", "mount_path", "ref_format", "scope_hint", "status"):
        if sk in spec and spec[sk] is not None:
            sv = spec[sk]
            if not isinstance(sv, str) or not sv.strip():
                errors.append(f"{prefix}.{sk} must be a non-empty string")
    for lk in ("epics", "owns_paths"):
        if lk in spec and spec[lk] is not None:
            lv = spec[lk]
            if not isinstance(lv, list) or not all(isinstance(x, str) and x.strip() for x in lv):
                errors.append(f"{prefix}.{lk} must be a list of non-empty strings")
    errors.extend(_validate_pod_failover_fields(spec, prefix))
    return errors


def validate_pods_config(cfg: Any) -> list[str]:
    """Validate optional top-level ``pods:`` block strictly (including failover keys & per-pod sub-mappings)."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("pods")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["pods must be a mapping"]

    errors: list[str] = []
    known = {
        "enabled",
        "strategy",
        "target_agents",
        "max_agents_per_pod",
        "subpod_target_agents",
        "min_cards_per_pod",
        "max_pods",
        "target_agents_per_pod",
        "lease_ttl_s",
        "checkpoint_every_steps",
        "mirror_root",
        "topology",
        "pods",
        *POD_FAILOVER_KEYS,
    }
    unknown: list[str] = []
    direct_pod_submappings: list[tuple[str, Mapping[str, Any]]] = []
    for k, v in raw.items():
        ks = str(k)
        if ks in known:
            continue
        if isinstance(v, Mapping) and ".." not in ks and _STORAGE_MOUNT_ID_RE.fullmatch(ks):
            direct_pod_submappings.append((ks, v))
        else:
            unknown.append(ks)
    if unknown:
        errors.append(f"pods has unknown key(s): {', '.join(sorted(unknown))}")
    if "enabled" in raw and raw["enabled"] is not None and not isinstance(raw["enabled"], bool):
        errors.append("pods.enabled must be a boolean")
    if "strategy" in raw and raw["strategy"] is not None:
        strat = raw["strategy"]
        if not isinstance(strat, str) or strat.strip().lower() not in VALID_POD_STRATEGIES:
            errors.append(f"pods.strategy must be one of {', '.join(VALID_POD_STRATEGIES)}")
    if "topology" in raw and raw["topology"] is not None:
        topo = raw["topology"]
        if not isinstance(topo, str) or topo.strip().lower() not in VALID_POD_TOPOLOGIES:
            errors.append(f"pods.topology must be one of {', '.join(VALID_POD_TOPOLOGIES)}")
    for ik in (
        "target_agents",
        "max_agents_per_pod",
        "subpod_target_agents",
        "min_cards_per_pod",
        "max_pods",
        "target_agents_per_pod",
        "checkpoint_every_steps",
    ):
        if ik in raw and raw[ik] is not None:
            val = raw[ik]
            if isinstance(val, bool) or not isinstance(val, int) or val < 1:
                errors.append(f"pods.{ik} must be a positive integer")
    if "lease_ttl_s" in raw and raw["lease_ttl_s"] is not None:
        ltv = raw["lease_ttl_s"]
        if isinstance(ltv, bool) or not isinstance(ltv, (int, float)) or not math.isfinite(float(ltv)) or float(ltv) < 1.0:
            errors.append("pods.lease_ttl_s must be a positive finite number")
    if "mirror_root" in raw and raw["mirror_root"] is not None:
        mr = raw["mirror_root"]
        if not isinstance(mr, str) or not mr.strip():
            errors.append("pods.mirror_root must be a non-empty string")
    errors.extend(_validate_pod_failover_fields(raw, "pods"))
    for pid, pspec in sorted(direct_pod_submappings, key=lambda item: item[0]):
        errors.extend(_validate_single_pod_submapping(pspec, f"pods.{pid}"))
    if "pods" in raw and raw["pods"] is not None:
        plist = raw["pods"]
        if isinstance(plist, dict):
            for pid, spec in plist.items():
                clean = str(pid or "").strip()
                if not clean or ".." in clean or not _STORAGE_MOUNT_ID_RE.fullmatch(clean):
                    errors.append(f"pods.pods has invalid pod id: {pid!r}")
                if spec is not None and not isinstance(spec, dict):
                    errors.append(f"pods.pods.{clean or pid} must be a mapping")
                elif isinstance(spec, dict):
                    errors.extend(_validate_single_pod_submapping(spec, f"pods.pods.{clean or pid}"))
        elif isinstance(plist, list):
            for idx, item in enumerate(plist):
                if isinstance(item, str):
                    clean = item.strip()
                    if not clean or ".." in clean or not _STORAGE_MOUNT_ID_RE.fullmatch(clean):
                        errors.append(f"pods.pods[{idx}] has invalid pod id: {item!r}")
                elif isinstance(item, dict):
                    pid = str(item.get("id") or item.get("pod_id") or "").strip()
                    if not pid or ".." in pid or not _STORAGE_MOUNT_ID_RE.fullmatch(pid):
                        errors.append(f"pods.pods[{idx}] must include a valid 'id' or 'pod_id'")
                    errors.extend(_validate_single_pod_submapping(item, f"pods.pods[{idx}]"))
                else:
                    errors.append(f"pods.pods[{idx}] must be a string or mapping")
        else:
            errors.append("pods.pods must be a list or mapping")
    return errors


def load_leases_config(cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Parse optional ``leases:`` block with Tier-aware ``auto_reclaim_enabled`` default."""
    storage_mode = load_storage_config(cfg).get("mode", "git_plain")
    tier_default_reclaim = storage_mode in ("git_indexed", "federated_refs")
    defaults: dict[str, Any] = {
        "remote_enabled": False,
        "require_remote_lease": False,
        "default_ttl_seconds": DEFAULT_LEASE_TTL_SECONDS,
        "auto_reclaim_enabled": tier_default_reclaim,
        "reclaim_shard_size": 16,
        "cas_max_retries": DEFAULT_CAS_MAX_RETRIES,
        "cas_retry_min_delay_seconds": DEFAULT_CAS_RETRY_MIN_DELAY_SECONDS,
        "cas_retry_max_delay_seconds": DEFAULT_CAS_RETRY_MAX_DELAY_SECONDS,
    }
    if not isinstance(cfg, Mapping):
        return defaults
    raw = cfg.get("leases")
    if not isinstance(raw, Mapping) or not raw:
        return defaults
    out = dict(defaults)
    if isinstance(raw.get("remote_enabled"), bool):
        out["remote_enabled"] = raw["remote_enabled"]
        if raw["remote_enabled"] and "auto_reclaim_enabled" not in raw:
            out["auto_reclaim_enabled"] = True
    if isinstance(raw.get("require_remote_lease"), bool):
        out["require_remote_lease"] = raw["require_remote_lease"]
    if isinstance(raw.get("auto_reclaim_enabled"), bool):
        out["auto_reclaim_enabled"] = raw["auto_reclaim_enabled"]
    ttl_raw = raw.get("default_ttl_seconds", raw.get("ttl_seconds"))
    if isinstance(ttl_raw, int) and not isinstance(ttl_raw, bool) and 60 <= ttl_raw <= 86400:
        out["default_ttl_seconds"] = ttl_raw
    rs = raw.get("reclaim_shard_size")
    if isinstance(rs, int) and not isinstance(rs, bool) and 1 <= rs <= 256:
        out["reclaim_shard_size"] = rs
    cmr = raw.get("cas_max_retries")
    if isinstance(cmr, int) and not isinstance(cmr, bool) and 0 <= cmr <= 30:
        out["cas_max_retries"] = cmr
    cmin = raw.get("cas_retry_min_delay_seconds")
    if isinstance(cmin, (int, float)) and not isinstance(cmin, bool) and 0.01 <= float(cmin) <= 10.0:
        out["cas_retry_min_delay_seconds"] = float(cmin)
    cmax = raw.get("cas_retry_max_delay_seconds")
    if isinstance(cmax, (int, float)) and not isinstance(cmax, bool) and 0.01 <= float(cmax) <= 60.0:
        out["cas_retry_max_delay_seconds"] = max(float(out["cas_retry_min_delay_seconds"]), float(cmax))
    return out


def load_merge_audit_config(cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Parse optional ``merge_audit:`` settings (including ``max_range_commits``)."""
    defaults: dict[str, Any] = {"max_range_commits": DEFAULT_MAX_RANGE_COMMITS}
    if not isinstance(cfg, Mapping):
        return defaults
    raw = cfg.get("merge_audit")
    if not isinstance(raw, Mapping) or not raw:
        return defaults
    out = dict(defaults)
    mrc = raw.get("max_range_commits")
    if isinstance(mrc, int) and not isinstance(mrc, bool) and 1 <= mrc <= 50000:
        out["max_range_commits"] = mrc
    return out


def validate_merge_audit_config(cfg: Any) -> list[str]:
    """Validate optional ``merge_audit:`` block."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("merge_audit")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["merge_audit must be a mapping"]
    errors: list[str] = []
    known = {"max_range_commits"}
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"merge_audit has unknown key(s): {', '.join(unknown)}")
    if "max_range_commits" in raw and raw["max_range_commits"] is not None:
        mrc = raw["max_range_commits"]
        if isinstance(mrc, bool) or not isinstance(mrc, int) or mrc < 1 or mrc > 50000:
            errors.append("merge_audit.max_range_commits must be an integer between 1 and 50000")
    return errors


def validate_plan_gate_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``plan_gate:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("plan_gate")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["plan_gate must be a mapping"]

    errors: list[str] = []
    bool_keys = (
        "enabled",
        "require_spec",
        "require_plan_and_test_plan",
        "lock_even_for_human",
        "require_gherkin_ac",
    )
    list_keys = ("crucible_tags", "spec_checks", "compliance_policies")
    known = set(bool_keys) | set(list_keys) | {"require_crucible", "playbook_path", "playbook_paths"}
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"plan_gate has unknown key(s): {', '.join(unknown)}")
    for bk in bool_keys:
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"plan_gate.{bk} must be a boolean")
    if "require_crucible" in raw and raw["require_crucible"] is not None:
        rc = raw["require_crucible"]
        if not isinstance(rc, str) or rc.strip().lower() not in ("off", "tagged", "all"):
            errors.append("plan_gate.require_crucible must be one of off, tagged, all")
    for lk in list_keys:
        if lk in raw and raw[lk] is not None:
            val = raw[lk]
            if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
                errors.append(f"plan_gate.{lk} must be a list of non-empty strings")
    if "playbook_path" in raw and raw["playbook_path"] is not None:
        err = _validate_safe_rel_playbook_path(raw["playbook_path"], "plan_gate.playbook_path")
        if err:
            errors.append(err)
    if "playbook_paths" in raw and raw["playbook_paths"] is not None:
        pbs = raw["playbook_paths"]
        if not isinstance(pbs, list):
            errors.append("plan_gate.playbook_paths must be a list of repo-relative paths")
        else:
            for idx, pb in enumerate(pbs):
                err = _validate_safe_rel_playbook_path(pb, f"plan_gate.playbook_paths[{idx}]")
                if err:
                    errors.append(err)
    return errors


def validate_qa_gate_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``qa_gate:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("qa_gate")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["qa_gate must be a mapping"]

    errors: list[str] = []
    bool_keys = (
        "enabled",
        "lock_even_for_human",
        "require_human_review_before_release",
        "allow_mandated_agent_human_review",
        "strict_human_only",
    )
    list_keys = (
        "planes",
        "required_planes",
        "harnesses",
        "methodologies",
        "compliance_policies",
        "test_plans",
        "simulation_plans",
    )
    known = set(bool_keys) | set(list_keys) | {"playbook_path", "playbook_paths", "surface_rules"}
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"qa_gate has unknown key(s): {', '.join(unknown)}")
    for bk in bool_keys:
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"qa_gate.{bk} must be a boolean")
    for lk in list_keys:
        if lk in raw and raw[lk] is not None:
            val = raw[lk]
            if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
                errors.append(f"qa_gate.{lk} must be a list of non-empty strings")
    if "playbook_path" in raw and raw["playbook_path"] is not None:
        err = _validate_safe_rel_playbook_path(raw["playbook_path"], "qa_gate.playbook_path")
        if err:
            errors.append(err)
    if "playbook_paths" in raw and raw["playbook_paths"] is not None:
        pbs = raw["playbook_paths"]
        if not isinstance(pbs, list):
            errors.append("qa_gate.playbook_paths must be a list of repo-relative paths")
        else:
            for idx, pb in enumerate(pbs):
                err = _validate_safe_rel_playbook_path(pb, f"qa_gate.playbook_paths[{idx}]")
                if err:
                    errors.append(err)
    if "surface_rules" in raw and raw["surface_rules"] is not None:
        sr = raw["surface_rules"]
        if not isinstance(sr, list) or not all(isinstance(r, dict) for r in sr):
            errors.append("qa_gate.surface_rules must be a list of mappings")
    return errors


VALID_PERSONA_RESEARCH_ACCESS: tuple[str, ...] = ("local_only", "related_repos", "web_and_apis")
_PERSONA_CONFIG_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def validate_personas_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``personas:`` mapping in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("personas")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["personas must be a mapping"]

    errors: list[str] = []
    for pname, pspec in raw.items():
        if not isinstance(pname, str) or not pname.strip() or not _PERSONA_CONFIG_SLUG_RE.fullmatch(pname.strip()):
            errors.append(
                f"personas key {pname!r} must be a valid slug matching {_PERSONA_CONFIG_SLUG_RE.pattern}"
            )
            continue
        slug = pname.strip()
        if not isinstance(pspec, dict):
            errors.append(f"personas.{slug} must be a mapping")
            continue
        if "role" in pspec and pspec["role"] is not None:
            if not isinstance(pspec["role"], str) or not pspec["role"].strip():
                errors.append(f"personas.{slug}.role must be a non-empty string")
        if "can_edit_code" in pspec and pspec["can_edit_code"] is not None:
            if not isinstance(pspec["can_edit_code"], bool):
                errors.append(f"personas.{slug}.can_edit_code must be a boolean")
        if "allowed_write_paths" in pspec and pspec["allowed_write_paths"] is not None:
            awp = pspec["allowed_write_paths"]
            if not isinstance(awp, list) or not all(isinstance(x, str) and x.strip() and "\x00" not in x for x in awp):
                errors.append(f"personas.{slug}.allowed_write_paths must be a list of non-empty path strings")
            else:
                for pat in awp:
                    norm_p = pat.strip().replace("\\", "/")
                    while norm_p.startswith("./"):
                        norm_p = norm_p[2:]
                    parts = [seg for seg in norm_p.split("/") if seg]
                    if (
                        not parts
                        or norm_p.startswith("/")
                        or norm_p.startswith("~")
                        or re.match(r"^[A-Za-z]:", norm_p)
                        or ".." in Path(norm_p).parts
                        or any(ch in "*?[" for ch in parts[0])
                    ):
                        errors.append(
                            f"personas.{slug}.allowed_write_paths entry {pat!r} must be repo-relative with a literal top-level directory"
                        )
        if "research_access" in pspec and pspec["research_access"] is not None:
            ra = pspec["research_access"]
            if not isinstance(ra, str) or ra.strip().lower() not in VALID_PERSONA_RESEARCH_ACCESS:
                errors.append(
                    f"personas.{slug}.research_access must be one of {', '.join(VALID_PERSONA_RESEARCH_ACCESS)}"
                )
        for str_k in ("model_profile", "recommended_model_tier", "default_ac_format", "brief_guidance", "source_format", "template"):
            if str_k in pspec and pspec[str_k] is not None and not isinstance(pspec[str_k], str):
                errors.append(f"personas.{slug}.{str_k} must be a string")
        if "composable_capability" in pspec and pspec["composable_capability"] is not None:
            if not isinstance(pspec["composable_capability"], bool):
                errors.append(f"personas.{slug}.composable_capability must be a boolean")
    return errors


VALID_HOUSEKEEPING_MODES: tuple[str, ...] = ("report", "auto_do", "auto_do_and_card")
_HOUSEKEEPING_MODE_RANK: dict[str, int] = {
    "report": 0,
    "auto_do": 1,
    "auto_do_and_card": 2,
}
DEFAULT_HOUSEKEEPING_COOLDOWN_SECONDS: int = 900
MIN_HOUSEKEEPING_COOLDOWN_SECONDS: int = 60
MAX_HOUSEKEEPING_COOLDOWN_SECONDS: int = 86400
DEFAULT_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS: int = 24
MIN_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS: int = 1
MAX_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS: int = 168
DEFAULT_HOUSEKEEPING_MAX_AUTO_CARDS: int = 5
MIN_HOUSEKEEPING_MAX_AUTO_CARDS: int = 1
MAX_HOUSEKEEPING_MAX_AUTO_CARDS: int = 20

DEFAULT_HOUSEKEEPING_TRIGGERS: dict[str, bool] = {
    "post_checkpoint": False,
    "post_gc": False,
    "post_wave": True,
    "periodic": True,
}
DEFAULT_HOUSEKEEPING_TIER1: dict[str, bool] = {
    "close_shipped": True,
    "prune_stale_board": True,
    "warm_indexes": True,
}
DEFAULT_HOUSEKEEPING_TIER2: dict[str, bool] = {
    "stale_receipts": True,
    "forgotten_cards": True,
    "dirty_worktrees": True,
    "invalid_epics": True,
}


def load_housekeeping_config(
    repo_root: Path | str | Mapping[str, Any] | None = None,
    cfg: Mapping[str, Any] | None = None,
    *,
    master_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Load opt-in ``housekeeping:`` settings with monotonic ``master_policy.yaml`` clamping."""
    if cfg is not None:
        raw_cfg: Mapping[str, Any] = cfg
    elif isinstance(repo_root, Mapping):
        raw_cfg = repo_root
    elif repo_root is not None:
        raw_cfg = load_repo_config(repo_root=Path(repo_root).expanduser())
    else:
        raw_cfg = {}

    raw_hk = raw_cfg.get("housekeeping") if isinstance(raw_cfg, Mapping) else None
    hk = dict(raw_hk) if isinstance(raw_hk, Mapping) else {}

    mp_in = dict(master_policy) if isinstance(master_policy, Mapping) else master_policy
    mp = _resolve_master_policy_for_clamp(mp_in)
    mp_hk_raw = mp.get("housekeeping")
    mp_hk = dict(mp_hk_raw) if isinstance(mp_hk_raw, Mapping) else {}

    enabled = False
    if "enabled" in hk and hk["enabled"] is not None:
        coerced_en = _coerce_opt_bool(hk["enabled"])
        if coerced_en is not None:
            enabled = coerced_en
    master_disabled = False
    for mp_src in (mp_hk,):
        if "enabled" in mp_src and mp_src["enabled"] is not None:
            if _coerce_opt_bool(mp_src["enabled"]) is False:
                enabled = False
                master_disabled = True
    if _coerce_opt_bool(mp.get("housekeeping_enabled")) is False:
        enabled = False
        master_disabled = True

    raw_mode = hk.get("mode")
    mode = "report"
    if isinstance(raw_mode, str):
        cand_mode = raw_mode.strip().lower()
        if cand_mode in _HOUSEKEEPING_MODE_RANK:
            mode = cand_mode

    for mp_mode_raw in (mp_hk.get("mode"), mp.get("housekeeping_mode")):
        if mp_mode_raw is not None:
            if isinstance(mp_mode_raw, str) and mp_mode_raw.strip().lower() in _HOUSEKEEPING_MODE_RANK:
                mp_mode = mp_mode_raw.strip().lower()
                if _HOUSEKEEPING_MODE_RANK[mp_mode] < _HOUSEKEEPING_MODE_RANK[mode]:
                    mode = mp_mode
            else:
                mode = "report"
    if master_disabled:
        mode = "report"

    cooldown_seconds = _clamp_int_bound(
        hk.get("cooldown_seconds"),
        default=DEFAULT_HOUSEKEEPING_COOLDOWN_SECONDS,
        minimum=MIN_HOUSEKEEPING_COOLDOWN_SECONDS,
        maximum=MAX_HOUSEKEEPING_COOLDOWN_SECONDS,
    )
    for mp_key in ("cooldown_seconds", "min_cooldown_seconds"):
        if mp_key in mp_hk and mp_hk[mp_key] is not None:
            mp_cd = _clamp_int_bound(
                mp_hk[mp_key],
                default=cooldown_seconds,
                minimum=MIN_HOUSEKEEPING_COOLDOWN_SECONDS,
                maximum=MAX_HOUSEKEEPING_COOLDOWN_SECONDS,
            )
            cooldown_seconds = max(cooldown_seconds, mp_cd)

    periodic_interval_hours = _clamp_int_bound(
        hk.get("periodic_interval_hours"),
        default=DEFAULT_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS,
        minimum=MIN_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS,
        maximum=MAX_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS,
    )
    for mp_key in ("periodic_interval_hours", "min_periodic_interval_hours"):
        if mp_key in mp_hk and mp_hk[mp_key] is not None:
            mp_pi = _clamp_int_bound(
                mp_hk[mp_key],
                default=periodic_interval_hours,
                minimum=MIN_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS,
                maximum=MAX_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS,
            )
            periodic_interval_hours = max(periodic_interval_hours, mp_pi)

    max_auto_cards_per_run = _clamp_int_bound(
        hk.get("max_auto_cards_per_run"),
        default=DEFAULT_HOUSEKEEPING_MAX_AUTO_CARDS,
        minimum=MIN_HOUSEKEEPING_MAX_AUTO_CARDS,
        maximum=MAX_HOUSEKEEPING_MAX_AUTO_CARDS,
    )
    if "max_auto_cards_per_run" in mp_hk and mp_hk["max_auto_cards_per_run"] is not None:
        mp_max = _clamp_int_bound(
            mp_hk["max_auto_cards_per_run"],
            default=max_auto_cards_per_run,
            minimum=MIN_HOUSEKEEPING_MAX_AUTO_CARDS,
            maximum=MAX_HOUSEKEEPING_MAX_AUTO_CARDS,
        )
        max_auto_cards_per_run = min(max_auto_cards_per_run, mp_max)

    def _merge_bool_block(
        defaults: Mapping[str, bool],
        section_name: str,
    ) -> dict[str, bool]:
        repo_sec = hk.get(section_name)
        repo_map = dict(repo_sec) if isinstance(repo_sec, Mapping) else {}
        mp_sec = mp_hk.get(section_name)
        mp_map = dict(mp_sec) if isinstance(mp_sec, Mapping) else {}
        out: dict[str, bool] = {}
        for k, dval in defaults.items():
            eff = bool(dval)
            if k in repo_map and repo_map[k] is not None:
                cval = _coerce_opt_bool(repo_map[k])
                if cval is not None:
                    eff = cval
            if k in mp_map and mp_map[k] is not None:
                if _coerce_opt_bool(mp_map[k]) is False:
                    eff = False
            out[k] = eff
        return out

    triggers = _merge_bool_block(DEFAULT_HOUSEKEEPING_TRIGGERS, "triggers")
    tier1_auto_do = _merge_bool_block(DEFAULT_HOUSEKEEPING_TIER1, "tier1_auto_do")
    tier2_auto_card = _merge_bool_block(DEFAULT_HOUSEKEEPING_TIER2, "tier2_auto_card")

    return {
        "enabled": enabled,
        "mode": mode,
        "cooldown_seconds": cooldown_seconds,
        "periodic_interval_hours": periodic_interval_hours,
        "max_auto_cards_per_run": max_auto_cards_per_run,
        "triggers": triggers,
        "tier1_auto_do": tier1_auto_do,
        "tier2_auto_card": tier2_auto_card,
    }


def validate_housekeeping_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``housekeeping:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("housekeeping")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["housekeeping must be a mapping"]

    errors: list[str] = []
    known = {
        "enabled",
        "mode",
        "cooldown_seconds",
        "periodic_interval_hours",
        "max_auto_cards_per_run",
        "triggers",
        "tier1_auto_do",
        "tier2_auto_card",
    }
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"housekeeping has unknown key(s): {', '.join(unknown)}")
    if "enabled" in raw and raw["enabled"] is not None and not isinstance(raw["enabled"], bool):
        errors.append("housekeeping.enabled must be a boolean")
    if "mode" in raw and raw["mode"] is not None:
        m = raw["mode"]
        if not isinstance(m, str) or m.strip().lower() not in VALID_HOUSEKEEPING_MODES:
            errors.append(
                f"housekeeping.mode must be one of {', '.join(VALID_HOUSEKEEPING_MODES)}"
            )
    int_bounds = (
        ("cooldown_seconds", MIN_HOUSEKEEPING_COOLDOWN_SECONDS, MAX_HOUSEKEEPING_COOLDOWN_SECONDS),
        ("periodic_interval_hours", MIN_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS, MAX_HOUSEKEEPING_PERIODIC_INTERVAL_HOURS),
        ("max_auto_cards_per_run", MIN_HOUSEKEEPING_MAX_AUTO_CARDS, MAX_HOUSEKEEPING_MAX_AUTO_CARDS),
    )
    for key, lo, hi in int_bounds:
        if key in raw and raw[key] is not None:
            val = raw[key]
            if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi:
                errors.append(f"housekeeping.{key} must be an integer between {lo} and {hi}")

    for sec_name, defaults in (
        ("triggers", DEFAULT_HOUSEKEEPING_TRIGGERS),
        ("tier1_auto_do", DEFAULT_HOUSEKEEPING_TIER1),
        ("tier2_auto_card", DEFAULT_HOUSEKEEPING_TIER2),
    ):
        if sec_name in raw and raw[sec_name] is not None:
            sec = raw[sec_name]
            if not isinstance(sec, dict):
                errors.append(f"housekeeping.{sec_name} must be a mapping")
                continue
            bad_k = sorted(str(k) for k in sec if str(k) not in defaults)
            if bad_k:
                errors.append(f"housekeeping.{sec_name} has unknown key(s): {', '.join(bad_k)}")
            for bk in defaults:
                if bk in sec and sec[bk] is not None and not isinstance(sec[bk], bool):
                    errors.append(f"housekeeping.{sec_name}.{bk} must be a boolean")
    return errors


VALID_PREFLIGHT_MODES: tuple[str, ...] = ("light", "off", "deep")
VALID_PREFLIGHT_BLOCK_ON: tuple[str, ...] = ("hard_only", "warn_only")
VALID_ADOPTION_PROFILES: tuple[str, ...] = ("light", "full")


def load_preflight_config(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse optional ``preflight:`` configuration block with safe v2.4.0 defaults."""
    defaults: dict[str, Any] = {
        "mode": "light",
        "block_on": "hard_only",
    }
    if cfg is None:
        try:
            cfg = load_config()
        except SwarmCNSConfigError:
            cfg = {}
    if not isinstance(cfg, Mapping):
        return defaults
    raw = cfg.get("preflight")
    if not isinstance(raw, Mapping):
        return defaults
    out = dict(defaults)
    mode = str(raw.get("mode") or "").strip().lower()
    if mode in VALID_PREFLIGHT_MODES:
        out["mode"] = mode
    block_on = str(raw.get("block_on") or "").strip().lower()
    if block_on in VALID_PREFLIGHT_BLOCK_ON:
        out["block_on"] = block_on
    return out


def validate_preflight_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``preflight:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("preflight")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["preflight must be a mapping"]
    errors: list[str] = []
    known = {"mode", "block_on"}
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"preflight has unknown key(s): {', '.join(unknown)}")
    if "mode" in raw and raw["mode"] is not None:
        m = raw["mode"]
        if not isinstance(m, str) or m.strip().lower() not in VALID_PREFLIGHT_MODES:
            errors.append(f"preflight.mode must be one of {', '.join(VALID_PREFLIGHT_MODES)}")
    if "block_on" in raw and raw["block_on"] is not None:
        b = raw["block_on"]
        if not isinstance(b, str) or b.strip().lower() not in VALID_PREFLIGHT_BLOCK_ON:
            errors.append(f"preflight.block_on must be one of {', '.join(VALID_PREFLIGHT_BLOCK_ON)}")
    return errors


def load_adoption_config(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse optional ``adoption:`` configuration block (Light vs Full profile)."""
    defaults: dict[str, Any] = {"profile": "light"}
    if cfg is None:
        try:
            cfg = load_config()
        except SwarmCNSConfigError:
            cfg = {}
    if not isinstance(cfg, Mapping):
        return defaults
    raw = cfg.get("adoption")
    if not isinstance(raw, Mapping):
        return defaults
    out = dict(defaults)
    prof = str(raw.get("profile") or "").strip().lower()
    if prof in VALID_ADOPTION_PROFILES:
        out["profile"] = prof
    return out


def validate_adoption_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``adoption:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("adoption")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["adoption must be a mapping"]
    errors: list[str] = []
    unknown = sorted(str(k) for k in raw if str(k) not in {"profile"})
    if unknown:
        errors.append(f"adoption has unknown key(s): {', '.join(unknown)}")
    if "profile" in raw and raw["profile"] is not None:
        p = raw["profile"]
        if not isinstance(p, str) or p.strip().lower() not in VALID_ADOPTION_PROFILES:
            errors.append(f"adoption.profile must be one of {', '.join(VALID_ADOPTION_PROFILES)}")
    return errors


def load_shared_additive_paths_config(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse optional ``shared_additive_paths`` and ``merge_driver`` config."""
    defaults: dict[str, Any] = {
        "shared_additive_paths": [],
        "merge_driver": {"enabled": False, "argv": [], "timeout_seconds": 30},
    }
    if cfg is None:
        try:
            cfg = load_config()
        except SwarmCNSConfigError:
            cfg = {}
    if not isinstance(cfg, Mapping):
        return defaults
    out = {
        "shared_additive_paths": [],
        "merge_driver": dict(defaults["merge_driver"]),
    }
    raw_paths = cfg.get("shared_additive_paths")
    if isinstance(raw_paths, (list, tuple)):
        out["shared_additive_paths"] = [str(p).strip() for p in raw_paths if str(p).strip()]
    raw_md = cfg.get("merge_driver")
    if isinstance(raw_md, Mapping):
        en = _coerce_opt_bool(raw_md.get("enabled"))
        if en is not None:
            out["merge_driver"]["enabled"] = en
        argv = raw_md.get("argv")
        if isinstance(argv, (list, tuple)):
            out["merge_driver"]["argv"] = [str(a) for a in argv if str(a).strip()]
        ts = raw_md.get("timeout_seconds")
        if ts is not None and not isinstance(ts, bool):
            try:
                out["merge_driver"]["timeout_seconds"] = max(1, min(30, int(ts)))
            except (TypeError, ValueError):
                pass
    return out


def validate_shared_additive_paths_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``shared_additive_paths`` and ``merge_driver`` config."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    errors: list[str] = []
    raw_paths = cfg.get("shared_additive_paths")
    if raw_paths is not None:
        if not isinstance(raw_paths, list) or not all(isinstance(p, str) for p in raw_paths):
            errors.append("shared_additive_paths must be a list of strings")
    raw_md = cfg.get("merge_driver")
    if raw_md is not None and raw_md != {}:
        if not isinstance(raw_md, dict):
            errors.append("merge_driver must be a mapping")
        else:
            unknown = sorted(str(k) for k in raw_md if str(k) not in {"enabled", "argv", "timeout_seconds"})
            if unknown:
                errors.append(f"merge_driver has unknown key(s): {', '.join(unknown)}")
            if "enabled" in raw_md and raw_md["enabled"] is not None and not isinstance(raw_md["enabled"], bool):
                errors.append("merge_driver.enabled must be a boolean")
            if "argv" in raw_md and raw_md["argv"] is not None:
                if not isinstance(raw_md["argv"], list) or not all(isinstance(x, str) for x in raw_md["argv"]):
                    errors.append("merge_driver.argv must be a list of strings")
            if "timeout_seconds" in raw_md and raw_md["timeout_seconds"] is not None:
                ts = raw_md["timeout_seconds"]
                if isinstance(ts, bool) or not isinstance(ts, (int, float)) or float(ts) <= 0 or float(ts) > 30:
                    errors.append("merge_driver.timeout_seconds must be a number between 1 and 30")
    return errors


_SOURCE_ID_REPO_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SOURCE_ID_KIND_RE = re.compile(r"[^a-z0-9_-]+")
_SOURCE_ID_REF_RE = re.compile(r"[^A-Za-z0-9._/-]+")
_SOURCE_ID_MULTI_DASH_RE = re.compile(r"-{2,}")
_SOURCE_ID_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_SOURCE_ID_REV_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _normalize_source_id_revision(raw: str) -> str:
    """Validate and normalize a colon-free revision token for ``format_source_id()``."""
    cand = str(raw or "").strip()
    if not cand:
        return ""
    if ":" in cand or ".." in cand or not _SOURCE_ID_REV_TOKEN_RE.fullmatch(cand):
        raise ValueError(
            f"Invalid source_id revision token {raw!r}: must be colon-free and match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$"
        )
    if _SOURCE_ID_SHA_RE.fullmatch(cand):
        return cand[:7].lower()
    return cand


def format_source_id(
    repo_root: Path | str | None,
    artifact_kind: str,
    artifact_ref: str | None = None,
    *,
    repo_id: str | None = None,
    git_sha: str | None = None,
    revision: str | None = None,
    changeset_provider: Any = None,
    redact_ref: bool = False,
) -> str:
    """Return a compact, PRIV-06-safe provenance stamp: ``<repo_id>@<rev>:<artifact>``.

    Emits Git short SHAs on Git mounts and colon-free revision tokens (for
    example ``rev-42`` from :class:`ChangeSetProvider`) on non-Git mounts
    instead of bare ``nogit``. Never emits absolute filesystem paths, home
    directories, or private card identifiers (when ``redact_ref=True`` or
    ``artifact_ref`` is omitted).
    """
    resolved_root: Path | None = None
    if repo_root is not None:
        try:
            resolved_root = Path(repo_root).expanduser().resolve()
        except OSError:
            resolved_root = None

    raw_repo = str(repo_id or "").strip()
    if not raw_repo and resolved_root is not None:
        try:
            cfg = load_repo_config(repo_root=resolved_root)
            if isinstance(cfg, Mapping):
                raw_repo = str(cfg.get("repo_id") or "").strip()
        except Exception:  # noqa: BLE001
            raw_repo = ""
    if not raw_repo and resolved_root is not None:
        raw_repo = resolved_root.name
    clean_repo = _SOURCE_ID_MULTI_DASH_RE.sub("-", _SOURCE_ID_REPO_RE.sub("-", raw_repo)).strip("-.")[:48].strip("-") or "repo"

    clean_sha = ""
    raw_sha = str(git_sha or "").strip()
    if _SOURCE_ID_SHA_RE.match(raw_sha):
        clean_sha = raw_sha[:7].lower()
    elif revision is not None and str(revision).strip():
        clean_sha = _normalize_source_id_revision(str(revision))
    elif changeset_provider is not None:
        try:
            avail_fn = getattr(changeset_provider, "is_available", None)
            is_avail = bool(avail_fn()) if callable(avail_fn) else True
            if is_avail:
                head_cand = changeset_provider.resolve_base_revision("HEAD")
                if isinstance(head_cand, str) and head_cand.strip():
                    clean_sha = _normalize_source_id_revision(head_cand)
        except Exception:  # noqa: BLE001
            clean_sha = ""
    if not clean_sha and resolved_root is not None:
        _git_ok = True
        try:
            try:
                import cns_worktree as _cns_wt
            except ImportError:  # pragma: no cover - package-relative fallback
                from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
        except ImportError:
            _cns_wt = None
        if _cns_wt is not None:
            try:
                _git_ok = _cns_wt.resolve_git_common_dir(resolved_root) is not None
            except Exception:  # noqa: BLE001
                _git_ok = False
        if _git_ok:
            try:
                proc = subprocess.run(
                    ["git", "-C", str(resolved_root), "rev-parse", "--short=7", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                cand = (proc.stdout or "").strip()
                if proc.returncode == 0 and _SOURCE_ID_SHA_RE.match(cand):
                    clean_sha = cand[:7].lower()
            except Exception:  # noqa: BLE001
                clean_sha = ""
    if not clean_sha:
        clean_sha = "nogit"

    clean_kind = _SOURCE_ID_MULTI_DASH_RE.sub(
        "-", _SOURCE_ID_KIND_RE.sub("-", str(artifact_kind or "export").strip().lower())
    ).strip("-")[:32].strip("-") or "export"

    clean_ref = ""
    if artifact_ref and not redact_ref:
        raw_ref = str(artifact_ref).strip().replace("\\", "/")
        parts = [
            _SOURCE_ID_MULTI_DASH_RE.sub("-", _SOURCE_ID_REF_RE.sub("-", seg)).strip("-.")
            for seg in raw_ref.split("/")
            if seg and seg not in (".", "..")
        ]
        parts = [p for p in parts if p]
        if parts:
            clean_ref = _SOURCE_ID_MULTI_DASH_RE.sub("-", "/".join(parts))[:64].strip("/-")

    if clean_ref:
        return f"{clean_repo}@{clean_sha}:{clean_kind}/{clean_ref}"
    return f"{clean_repo}@{clean_sha}:{clean_kind}"


VALID_UPSTREAM_REMEDIATION_MODES: tuple[str, ...] = ("report_only", "approve_pr", "autopilot_patch")
_UPSTREAM_MODE_RANK: dict[str, int] = {m: i for i, m in enumerate(VALID_UPSTREAM_REMEDIATION_MODES)}


def load_upstream_watch_config(
    repo_root: Path | str | None = None,
    cfg: Mapping[str, Any] | None = None,
    *,
    master_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Load ``upstream_watch:`` policy clamps with monotonic OFF enforcement from ``master_policy.yaml`` and ``cns_repo_config.yaml``."""
    resolved_root: Path | None = None
    if cfg is not None:
        raw_repo_cfg: Mapping[str, Any] = cfg
    elif isinstance(repo_root, Mapping):
        raw_repo_cfg = repo_root
    elif repo_root is not None:
        resolved_root = Path(repo_root).expanduser().resolve()
        raw_repo_cfg = load_repo_config(repo_root=resolved_root)
    else:
        raw_repo_cfg = {}

    raw_uw_cfg = raw_repo_cfg.get("upstream_watch") if isinstance(raw_repo_cfg, Mapping) else None
    repo_uw = dict(raw_uw_cfg) if isinstance(raw_uw_cfg, Mapping) else {}

    watch_manifest: dict[str, Any] = {}
    if resolved_root is not None:
        mf_path = resolve_runtime_file(resolved_root, "upstream_watch.yaml")
        if mf_path.is_file() and not mf_path.is_symlink():
            try:
                loaded_mf = yaml_safe_load(mf_path.read_text(encoding="utf-8"))
                if isinstance(loaded_mf, Mapping):
                    inner = loaded_mf.get("upstream_watch")
                    watch_manifest = dict(inner) if isinstance(inner, Mapping) else dict(loaded_mf)
            except (OSError, UnicodeDecodeError, yaml.YAMLError):
                watch_manifest = {}

    mp_in = dict(master_policy) if isinstance(master_policy, Mapping) else master_policy
    mp = _resolve_master_policy_for_clamp(mp_in)
    mp_uw_raw = mp.get("upstream_watch")
    mp_uw = dict(mp_uw_raw) if isinstance(mp_uw_raw, Mapping) else {}

    enabled = False
    for src in (watch_manifest, repo_uw):
        if "enabled" in src and src["enabled"] is not None:
            coerced = _coerce_opt_bool(src["enabled"])
            if coerced is not None:
                enabled = coerced

    clamped_off = False
    if "enabled" in repo_uw and repo_uw["enabled"] is not None:
        if _coerce_opt_bool(repo_uw["enabled"]) is False:
            enabled = False
            clamped_off = True
    if "enabled" in mp_uw and mp_uw["enabled"] is not None:
        if _coerce_opt_bool(mp_uw["enabled"]) is False:
            enabled = False
            clamped_off = True
    if _coerce_opt_bool(mp.get("upstream_watch_enabled")) is False:
        enabled = False
        clamped_off = True

    remediation_mode = "report_only"
    if isinstance(watch_manifest.get("remediation_mode"), str):
        cand = watch_manifest["remediation_mode"].strip()
        if cand in _UPSTREAM_MODE_RANK:
            remediation_mode = cand
    elif not watch_manifest and isinstance(repo_uw.get("remediation_mode"), str):
        cand = repo_uw["remediation_mode"].strip()
        if cand in _UPSTREAM_MODE_RANK:
            remediation_mode = cand

    clamped_mode = False
    for clamp_src in (repo_uw.get("remediation_mode"), mp_uw.get("remediation_mode"), mp.get("upstream_watch_remediation_mode")):
        if clamp_src is not None:
            if isinstance(clamp_src, str) and clamp_src.strip() in _UPSTREAM_MODE_RANK:
                clamp_m = clamp_src.strip()
                if _UPSTREAM_MODE_RANK[clamp_m] < _UPSTREAM_MODE_RANK[remediation_mode]:
                    remediation_mode = clamp_m
                    clamped_mode = True
            else:
                remediation_mode = "report_only"
                clamped_mode = True

    if clamped_off:
        remediation_mode = "report_only"

    return {
        "enabled": enabled,
        "remediation_mode": remediation_mode,
        "clamped_off": clamped_off,
        "clamped_mode": clamped_mode,
    }


DEFAULT_FINOPS_AUTO_INGEST_ENABLED: bool = False
DEFAULT_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES: int = 15
MIN_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES: int = 5
MAX_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES: int = 1440
DEFAULT_FINOPS_BILLING_MODE: str = "api"
VALID_FINOPS_BILLING_MODES: tuple[str, ...] = ("api", "subscription")


def load_finops_config(cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Parse optional ``finops:`` configuration block with strict opt-in defaults."""
    defaults: dict[str, Any] = {
        "auto_ingest_enabled": DEFAULT_FINOPS_AUTO_INGEST_ENABLED,
        "auto_ingest_cooldown_minutes": DEFAULT_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES,
        "billing_mode": DEFAULT_FINOPS_BILLING_MODE,
    }
    if cfg is None:
        try:
            cfg = load_config()
        except SwarmCNSConfigError:
            cfg = {}
    if not isinstance(cfg, Mapping):
        return defaults
    raw = cfg.get("finops")
    if not isinstance(raw, Mapping):
        return defaults
    out = dict(defaults)
    if "auto_ingest_enabled" in raw and raw["auto_ingest_enabled"] is not None:
        coerced = _coerce_opt_bool(raw.get("auto_ingest_enabled"))
        if coerced is not None:
            out["auto_ingest_enabled"] = bool(coerced)
    out["auto_ingest_cooldown_minutes"] = _clamp_int_bound(
        raw.get("auto_ingest_cooldown_minutes"),
        default=DEFAULT_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES,
        minimum=MIN_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES,
        maximum=MAX_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES,
    )
    raw_bm = raw.get("billing_mode")
    if isinstance(raw_bm, str):
        norm_bm = raw_bm.strip().lower()
        if norm_bm in VALID_FINOPS_BILLING_MODES:
            out["billing_mode"] = norm_bm
    return out


def validate_finops_config(cfg: dict[str, Any] | None) -> list[str]:
    """Validate optional ``finops:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("finops")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["finops must be a mapping"]
    errors: list[str] = []
    known = {"auto_ingest_enabled", "auto_ingest_cooldown_minutes", "billing_mode"}
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"finops has unknown key(s): {', '.join(unknown)}")
    if "auto_ingest_enabled" in raw and raw["auto_ingest_enabled"] is not None:
        if not isinstance(raw["auto_ingest_enabled"], bool):
            errors.append("finops.auto_ingest_enabled must be a boolean")
    if "auto_ingest_cooldown_minutes" in raw and raw["auto_ingest_cooldown_minutes"] is not None:
        val = raw["auto_ingest_cooldown_minutes"]
        if (
            isinstance(val, bool)
            or not isinstance(val, int)
            or val < MIN_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES
            or val > MAX_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES
        ):
            errors.append(
                f"finops.auto_ingest_cooldown_minutes must be an integer between "
                f"{MIN_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES} and {MAX_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES}"
            )
    if "billing_mode" in raw and raw["billing_mode"] is not None:
        bm_val = raw["billing_mode"]
        if (
            not isinstance(bm_val, str)
            or bm_val.strip().lower() not in VALID_FINOPS_BILLING_MODES
        ):
            errors.append(
                f"finops.billing_mode must be one of: {', '.join(VALID_FINOPS_BILLING_MODES)}"
            )
    return errors


VALID_MCP_PROFILES: tuple[str, ...] = (
    "readonly",
    "owner_readonly",
    "inbox_only",
    "primitives",
    "cloud_worker",
    "core",
    "cos",
    "full",
)
DEFAULT_MCP_PROFILE: str = "core"

CLOUD_DISPATCH_GATE_DECISIONS: tuple[str, ...] = (
    "allow_cloud_dispatch",
    "deny_cloud_runner_not_opted_in",
    "deny_kill_switch_or_paused",
    "deny_local_private_card",
    "deny_scope_disallowed_by_posture",
    "deny_priv06_or_secret_leak",
    "deny_quarantined_held_or_unapproved",
    "deny_budget_or_lease_blocked",
)


def evaluate_cloud_dispatch_gate(
    cloud_runner_opted_in: bool,
    kill_or_pause_active: bool,
    card_is_local_private: bool,
    scope_allowed_for_posture: bool,
    priv06_and_secrets_clean: bool,
    quarantine_and_approval_clear: bool,
    budget_and_lease_ok: bool,
) -> str:
    """Pure 128-state finite gate for dispatching work to a remote/cloud runner.

    Exported into Lean 4 (``CnsFormal/CloudDispatchGateMatrix.lean``) by
    ``scripts/export_cns_tables_to_lean.py``.

    ``card_is_local_private=True`` unconditionally denies cloud dispatch with
    ``"deny_local_private_card"`` (zero unlock override per ``D-20261220-06``).
    """
    if not bool(cloud_runner_opted_in):
        return "deny_cloud_runner_not_opted_in"
    if bool(kill_or_pause_active):
        return "deny_kill_switch_or_paused"
    if bool(card_is_local_private):
        return "deny_local_private_card"
    if not bool(scope_allowed_for_posture):
        return "deny_scope_disallowed_by_posture"
    if not bool(priv06_and_secrets_clean):
        return "deny_priv06_or_secret_leak"
    if not bool(quarantine_and_approval_clear):
        return "deny_quarantined_held_or_unapproved"
    if not bool(budget_and_lease_ok):
        return "deny_budget_or_lease_blocked"
    return "allow_cloud_dispatch"


_STORAGE_MOUNT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_STORAGE_DEFAULT_SCOPE = "repo_private"


def _is_valid_storage_scope_id(value: str) -> bool:
    """Delegate ScopeId validation to ``cns_storage.is_valid_scope_id`` lazily."""
    if __package__:
        from .cns_storage import is_valid_scope_id
    else:  # pragma: no cover - direct framework/ import path
        from cns_storage import is_valid_scope_id  # type: ignore[no-redef]
    return bool(is_valid_scope_id(value))


def _normalize_single_storage_mount(
    mount_id: str,
    raw_spec: Mapping[str, Any],
    *,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    clean_id = str(mount_id or "").strip()
    if not clean_id or ".." in clean_id or not _STORAGE_MOUNT_ID_RE.fullmatch(clean_id):
        raise SwarmCNSConfigError(f"Invalid storage mount_id: {mount_id!r}")
    if clean_id == "default":
        raise SwarmCNSConfigError("storage.mounts cannot override reserved mount_id 'default'")
    raw_backend = str(raw_spec.get("backend") or "companion_git").strip()
    if not raw_backend or ".." in raw_backend or not _STORAGE_MOUNT_ID_RE.fullmatch(raw_backend):
        raise SwarmCNSConfigError(f"Invalid backend for storage mount {clean_id!r}: {raw_backend!r}")
    raw_path = raw_spec.get("path")
    if raw_path is None and raw_backend == "git_plain" and "root" in raw_spec:
        raw_path = raw_spec.get("root")
    resolved_path: str | None = None
    if raw_path is not None:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise SwarmCNSConfigError(f"storage.mounts.{clean_id}.path must be a non-empty string")
        clean_path = raw_path.strip()
        p = Path(clean_path).expanduser()
        if raw_backend == "git_plain" and not p.is_absolute() and not p.parts:
            raise SwarmCNSConfigError(
                f"storage.mounts.{clean_id}.path cannot resolve to the default repository root"
            )
        if not p.is_absolute() and repo_root is not None:
            repo_res = repo_root.expanduser().resolve()
            p = repo_res / p
            if raw_backend == "git_plain":
                try:
                    same_as_root = p.resolve() == repo_res
                except OSError:
                    same_as_root = False
                if same_as_root:
                    raise SwarmCNSConfigError(
                        f"storage.mounts.{clean_id}.path cannot resolve to the default repository root"
                    )
        elif raw_backend == "git_plain" and repo_root is not None:
            repo_res = repo_root.expanduser().resolve()
            try:
                same_as_root = p.resolve() == repo_res
            except OSError:
                same_as_root = False
            if same_as_root:
                raise SwarmCNSConfigError(
                    f"storage.mounts.{clean_id}.path cannot resolve to the default repository root"
                )
        resolved_path = str(p)
    elif raw_backend == "companion_git":
        raise SwarmCNSConfigError(f"storage.mounts.{clean_id}.path is required for companion_git mounts")
    elif raw_backend == "git_plain":
        raise SwarmCNSConfigError(f"storage.mounts.{clean_id}.path (or root) is required for git_plain mounts")

    if "default_scope" in raw_spec and raw_spec["default_scope"] is not None:
        if not isinstance(raw_spec["default_scope"], str):
            raise SwarmCNSConfigError(
                f"Invalid default_scope for storage mount {clean_id!r}: {raw_spec['default_scope']!r}"
            )
        raw_scope = raw_spec["default_scope"].strip()
    else:
        raw_scope = _STORAGE_DEFAULT_SCOPE
    if not raw_scope or not _is_valid_storage_scope_id(raw_scope):
        raise SwarmCNSConfigError(
            f"Invalid default_scope for storage mount {clean_id!r}: {raw_scope!r}; "
            "expected 'public', 'repo_private', 'local_private', 'mount:<id>', 'tenant:<id>', or 'stream:<id>'"
        )

    read_only = bool(raw_spec.get("read_only", False))
    norm: dict[str, Any] = {
        "mount_id": clean_id,
        "backend": raw_backend,
        "path": resolved_path,
        "default_scope": raw_scope,
        "read_only": read_only,
    }
    if "db_dir" in raw_spec and raw_spec["db_dir"] is not None:
        raw_db_dir = raw_spec["db_dir"]
        if not isinstance(raw_db_dir, str) or not raw_db_dir.strip():
            raise SwarmCNSConfigError(f"storage.mounts.{clean_id}.db_dir must be a non-empty string")
        clean_db_dir = raw_db_dir.strip()
        if clean_db_dir == ":memory:":
            norm["db_dir"] = ":memory:"
        else:
            dp = Path(clean_db_dir).expanduser()
            if not dp.is_absolute() and repo_root is not None:
                dp = repo_root.expanduser().resolve() / dp
            norm["db_dir"] = str(dp)
    if "in_memory" in raw_spec:
        if not isinstance(raw_spec["in_memory"], bool):
            raise SwarmCNSConfigError(f"storage.mounts.{clean_id}.in_memory must be a boolean")
        norm["in_memory"] = raw_spec["in_memory"]
    if "allow_plaintext_disk_index" in raw_spec:
        if not isinstance(raw_spec["allow_plaintext_disk_index"], bool):
            raise SwarmCNSConfigError(
                f"storage.mounts.{clean_id}.allow_plaintext_disk_index must be a boolean"
            )
        norm["allow_plaintext_disk_index"] = raw_spec["allow_plaintext_disk_index"]
    if "allow_view_plugins" in raw_spec:
        if not isinstance(raw_spec["allow_view_plugins"], bool):
            raise SwarmCNSConfigError(
                f"storage.mounts.{clean_id}.allow_view_plugins must be a boolean"
            )
        norm["allow_view_plugins"] = raw_spec["allow_view_plugins"]
    if "epics" in raw_spec and raw_spec["epics"] is not None:
        raw_epics = raw_spec["epics"]
        if not isinstance(raw_epics, list) or not all(isinstance(x, str) and x.strip() for x in raw_epics):
            raise SwarmCNSConfigError(
                f"storage.mounts.{clean_id}.epics must be a list of non-empty epic/stream IDs"
            )
        norm["epics"] = sorted({x.strip() for x in raw_epics})
    if "projection_metadata_allowlist" in raw_spec and raw_spec["projection_metadata_allowlist"] is not None:
        raw_allow = raw_spec["projection_metadata_allowlist"]
        if not isinstance(raw_allow, list) or not all(isinstance(x, str) and x.strip() for x in raw_allow):
            raise SwarmCNSConfigError(
                f"storage.mounts.{clean_id}.projection_metadata_allowlist must be a list of non-empty field names"
            )
        norm["projection_metadata_allowlist"] = sorted({x.strip() for x in raw_allow})
    return norm


def load_storage_mounts_config(
    cfg: Mapping[str, Any] | None = None,
    *,
    repo_root: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Parse optional ``storage.mounts`` configuration cleanly with zero startup overhead.

    Returns a dictionary keyed by validated ``mount_id`` in canonical
    lexicographic order. Returns ``{}`` immediately when ``storage.mounts`` is
    absent or empty.
    """
    if cfg is None:
        try:
            cfg = load_config()
        except SwarmCNSConfigError:
            return {}
    if not isinstance(cfg, Mapping):
        return {}
    storage_cfg = cfg.get("storage")
    if not isinstance(storage_cfg, Mapping):
        return {}
    raw_mounts = storage_cfg.get("mounts")
    if not raw_mounts:
        return {}

    parsed: dict[str, dict[str, Any]] = {}
    if isinstance(raw_mounts, Mapping):
        for mid in sorted(raw_mounts.keys()):
            spec = raw_mounts[mid]
            if not isinstance(spec, Mapping):
                raise SwarmCNSConfigError(f"storage.mounts.{mid} must be a mapping")
            norm = _normalize_single_storage_mount(str(mid), spec, repo_root=repo_root)
            parsed[norm["mount_id"]] = norm
    elif isinstance(raw_mounts, list):
        for idx, spec in enumerate(raw_mounts):
            if not isinstance(spec, Mapping):
                raise SwarmCNSConfigError(f"storage.mounts[{idx}] must be a mapping")
            mid = str(spec.get("mount_id") or spec.get("id") or "").strip()
            if not mid:
                raise SwarmCNSConfigError(f"storage.mounts[{idx}] requires 'mount_id' or 'id'")
            if mid in parsed:
                raise SwarmCNSConfigError(f"Duplicate storage mount_id {mid!r} in storage.mounts")
            norm = _normalize_single_storage_mount(mid, spec, repo_root=repo_root)
            parsed[norm["mount_id"]] = norm
    else:
        raise SwarmCNSConfigError("storage.mounts must be a mapping or list of mappings")

    return dict(sorted(parsed.items()))


# ---------------------------------------------------------------------------
# v2.14.0 Declarative Scale, Failover, Adaptive, Cortex, Train, Replica,
# Credential Gateway & Models Config Validation (P1-05, P4-12)
# ---------------------------------------------------------------------------

_SAFE_CONFIG_ENV_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")
_SAFE_CONFIG_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:_-]{0,252}$")
VALID_MODEL_EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "max")
VALID_MODEL_EFFORT_WIRE_FORMATS: tuple[str, ...] = (
    "none",
    "gemini_thinking",
    "gemini_thinking_level",
    "anthropic_thinking",
    "anthropic_adaptive",
    "openai_reasoning_effort",
    "openrouter_reasoning",
)
VALID_MODEL_MAX_TOKENS_PARAMS: tuple[str, ...] = (
    "max_tokens",
    "max_completion_tokens",
    "maxOutputTokens",
)
VALID_MODEL_CEREMONY_HINTS: tuple[str, ...] = ("C0", "C1", "C2")
VALID_REPLICA_CIPHERS: tuple[str, ...] = ("stdlib-aead", "age", "none")
VALID_CRED_GATEWAY_BIND_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1"})
_FORBIDDEN_REPLICA_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "access_key",
        "secret_key",
        "aws_secret_access_key",
        "aws_access_key_id",
        "session_token",
        "passphrase",
        "password",
        "private_key",
        "age_identity",
        "identity_key",
    }
)
_FORBIDDEN_MODELS_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "secret_key",
        "token",
        "bearer_token",
        "password",
        "openrouter_api_key",
        "openai_api_key",
        "anthropic_api_key",
        "gemini_api_key",
    }
)


def _validate_safe_allowed_hosts(raw_hosts: Any, field_name: str) -> list[str]:
    if not isinstance(raw_hosts, list):
        return [f"{field_name} must be a list of hostname strings"]
    errors: list[str] = []
    for idx, item in enumerate(raw_hosts):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{field_name}[{idx}] must be a non-empty hostname string")
            continue
        clean = item.strip().rstrip(".")
        if clean.startswith("[") and clean.endswith("]"):
            clean = clean[1:-1].strip()
        if (
            not clean
            or "*" in clean
            or "://" in clean
            or "/" in clean
            or "@" in clean
            or any(ord(ch) < 0x20 or ch.isspace() for ch in clean)
            or not _SAFE_CONFIG_HOST_RE.fullmatch(clean)
        ):
            errors.append(
                f"{field_name}[{idx}] {item!r} is invalid (wildcards, URLs, paths, and credentials are forbidden)"
            )
    return errors


def load_scale_config(cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Parse optional ``scale:`` configuration block with Tier-0 defaults."""
    defaults: dict[str, Any] = {
        "auto_scale": True,
        "pinned": False,
        "max_tier": 2,
        "tier0_to_1_agents": 12,
        "tier0_to_1_agents_consecutive_ticks": 2,
        "tier0_to_1_worktrees": 16,
        "tier0_to_1_cards": 250,
        "tier0_to_1_p95_lock_ms": 250.0,
        "tier1_to_2_agents": 120,
        "tier1_to_2_sqlite_busy_pct": 8.0,
        "tier1_to_2_cas_retries_per_min": 15.0,
        "tier1_to_2_train_depth": 64,
        "demote_hysteresis_factor": 0.4,
        "demote_dwell_seconds": 900.0,
    }
    if not isinstance(cfg, Mapping):
        return defaults
    raw = cfg.get("scale")
    if not isinstance(raw, Mapping) or not raw:
        return defaults
    out = dict(defaults)
    for bk in ("auto_scale", "pinned"):
        if isinstance(raw.get(bk), bool):
            out[bk] = raw[bk]
    if isinstance(raw.get("max_tier"), int) and not isinstance(raw.get("max_tier"), bool) and 0 <= raw["max_tier"] <= 2:
        out["max_tier"] = raw["max_tier"]
    for ik in (
        "tier0_to_1_agents",
        "tier0_to_1_agents_consecutive_ticks",
        "tier0_to_1_worktrees",
        "tier0_to_1_cards",
        "tier1_to_2_agents",
        "tier1_to_2_train_depth",
    ):
        iv = raw.get(ik)
        if isinstance(iv, int) and not isinstance(iv, bool) and iv >= 1:
            out[ik] = iv
    for fk, lo, hi in (
        ("tier0_to_1_p95_lock_ms", 1.0, 600000.0),
        ("tier1_to_2_sqlite_busy_pct", 0.01, 100.0),
        ("tier1_to_2_cas_retries_per_min", 0.01, 100000.0),
        ("demote_hysteresis_factor", 0.01, 0.99),
        ("demote_dwell_seconds", 0.0, 604800.0),
    ):
        fv = raw.get(fk)
        if isinstance(fv, (int, float)) and not isinstance(fv, bool) and math.isfinite(float(fv)) and lo <= float(fv) <= hi:
            out[fk] = float(fv)
    return out


def validate_scale_config(cfg: Any) -> list[str]:
    """Validate optional ``scale:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("scale")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["scale must be a mapping"]
    errors: list[str] = []
    known = {
        "auto_scale",
        "pinned",
        "max_tier",
        "tier0_to_1_agents",
        "tier0_to_1_agents_consecutive_ticks",
        "tier0_to_1_worktrees",
        "tier0_to_1_cards",
        "tier0_to_1_p95_lock_ms",
        "tier1_to_2_agents",
        "tier1_to_2_sqlite_busy_pct",
        "tier1_to_2_cas_retries_per_min",
        "tier1_to_2_train_depth",
        "demote_hysteresis_factor",
        "demote_dwell_seconds",
    }
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"scale has unknown key(s): {', '.join(unknown)}")
    for bk in ("auto_scale", "pinned"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"scale.{bk} must be a boolean")
    if "max_tier" in raw and raw["max_tier"] is not None:
        mt = raw["max_tier"]
        if isinstance(mt, bool) or not isinstance(mt, int) or mt < 0 or mt > 2:
            errors.append("scale.max_tier must be an integer in [0, 2]")
    for ik in (
        "tier0_to_1_agents",
        "tier0_to_1_agents_consecutive_ticks",
        "tier0_to_1_worktrees",
        "tier0_to_1_cards",
        "tier1_to_2_agents",
        "tier1_to_2_train_depth",
    ):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < 1:
                errors.append(f"scale.{ik} must be a positive integer")
    for fk, lo, hi in (
        ("tier0_to_1_p95_lock_ms", 1.0, 600000.0),
        ("tier1_to_2_sqlite_busy_pct", 0.01, 100.0),
        ("tier1_to_2_cas_retries_per_min", 0.01, 100000.0),
        ("demote_hysteresis_factor", 0.01, 0.99),
        ("demote_dwell_seconds", 0.0, 604800.0),
    ):
        if fk in raw and raw[fk] is not None:
            fv = raw[fk]
            if isinstance(fv, bool) or not isinstance(fv, (int, float)) or not math.isfinite(float(fv)) or float(fv) < lo or float(fv) > hi:
                errors.append(f"scale.{fk} must be a finite number between {lo} and {hi}")
    return errors


def validate_pod_failover_config(cfg: Any) -> list[str]:
    """Validate optional ``pod_failover:`` and ``pod_checkpoint:`` blocks in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    errors: list[str] = []
    for block_name in ("pod_failover", "pod_checkpoint"):
        raw = cfg.get(block_name)
        if raw is None or raw == {}:
            continue
        if not isinstance(raw, dict):
            errors.append(f"{block_name} must be a mapping")
            continue
        unknown = sorted(str(k) for k in raw if str(k) not in POD_FAILOVER_KEYS)
        if unknown:
            errors.append(f"{block_name} has unknown key(s): {', '.join(unknown)}")
        errors.extend(_validate_pod_failover_fields(raw, block_name))
    return errors


def validate_adaptive_config(cfg: Any) -> list[str]:
    """Validate optional ``adaptive:`` block in ``cns_repo_config.yaml`` (including hard safety floors)."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("adaptive")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["adaptive must be a mapping"]

    errors: list[str] = []
    known = {
        "enabled",
        "weights",
        "startup_context",
        "ceremony",
        "bandit",
        "stall_breaker",
        "dossier",
        "impossibility",
        "model_traits",
    }
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"adaptive has unknown key(s): {', '.join(unknown)}")
    if "enabled" in raw and raw["enabled"] is not None and not isinstance(raw["enabled"], bool):
        errors.append("adaptive.enabled must be a boolean")
    if "impossibility" in raw and raw["impossibility"] is not None and not isinstance(raw["impossibility"], dict):
        errors.append("adaptive.impossibility must be a mapping")
    if "model_traits" in raw and raw["model_traits"] is not None:
        mt_map = raw["model_traits"]
        if not isinstance(mt_map, dict):
            errors.append("adaptive.model_traits must be a mapping")
        else:
            for mk, mspec in mt_map.items():
                if not str(mk or "").strip():
                    errors.append("adaptive.model_traits keys must be non-empty strings")
                    continue
                errors.extend(_validate_model_capability_entry(mspec, f"adaptive.model_traits[{str(mk).strip()!r}]"))

    if "weights" in raw and raw["weights"] is not None:
        w = raw["weights"]
        if not isinstance(w, dict):
            errors.append("adaptive.weights must be a mapping")
        else:
            w_known = {"w_crit", "w_gap", "w_heb", "w_stall", "w_salience"}
            w_unk = sorted(str(k) for k in w if str(k) not in w_known)
            if w_unk:
                errors.append(f"adaptive.weights has unknown key(s): {', '.join(w_unk)}")
            for wk in w_known:
                if wk in w and w[wk] is not None:
                    wv = w[wk]
                    if isinstance(wv, bool) or not isinstance(wv, (int, float)) or not math.isfinite(float(wv)) or float(wv) < 0.0:
                        errors.append(f"adaptive.weights.{wk} must be a non-negative finite number")

    if "startup_context" in raw and raw["startup_context"] is not None:
        sc = raw["startup_context"]
        if not isinstance(sc, dict):
            errors.append("adaptive.startup_context must be a mapping")
        else:
            sc_known = {"max_tokens", "chars_per_token", "max_dead_ends", "max_proved", "max_skills", "max_obs_items"}
            sc_unk = sorted(str(k) for k in sc if str(k) not in sc_known)
            if sc_unk:
                errors.append(f"adaptive.startup_context has unknown key(s): {', '.join(sc_unk)}")
            if "max_tokens" in sc and sc["max_tokens"] is not None:
                mt = sc["max_tokens"]
                if isinstance(mt, bool) or not isinstance(mt, int) or mt < 64 or mt > 1200:
                    errors.append("adaptive.startup_context.max_tokens must be an integer between 64 and 1200")
            if "chars_per_token" in sc and sc["chars_per_token"] is not None:
                cpt = sc["chars_per_token"]
                if isinstance(cpt, bool) or not isinstance(cpt, int) or cpt < 1 or cpt > 8:
                    errors.append("adaptive.startup_context.chars_per_token must be an integer between 1 and 8")
            for ik in ("max_dead_ends", "max_proved", "max_skills", "max_obs_items"):
                if ik in sc and sc[ik] is not None:
                    iv = sc[ik]
                    if isinstance(iv, bool) or not isinstance(iv, int) or iv < 0 or iv > 64:
                        errors.append(f"adaptive.startup_context.{ik} must be an integer between 0 and 64")

    if "ceremony" in raw and raw["ceremony"] is not None:
        cer = raw["ceremony"]
        if not isinstance(cer, dict):
            errors.append("adaptive.ceremony must be a mapping")
        else:
            c_known = {
                "level",
                "window_waves",
                "stall_waves_threshold",
                "churn_ratio_threshold",
                "negative_memory_threshold",
                "downshift_velocity_threshold",
                "downshift_window_multiplier",
            }
            c_unk = sorted(str(k) for k in cer if str(k) not in c_known)
            if c_unk:
                errors.append(f"adaptive.ceremony has unknown key(s): {', '.join(c_unk)}")
            if "level" in cer and cer["level"] is not None:
                lv = cer["level"]
                valid_lvls = ("auto", "c0", "c1", "c2", "c0_frontier_primitives", "c1_guided_dag", "c2_structured_scaffold")
                if not isinstance(lv, str) or lv.strip().lower() not in valid_lvls:
                    errors.append(f"adaptive.ceremony.level must be one of {', '.join(valid_lvls)}")
            for ik in ("window_waves", "stall_waves_threshold", "negative_memory_threshold", "downshift_window_multiplier"):
                if ik in cer and cer[ik] is not None:
                    iv = cer[ik]
                    if isinstance(iv, bool) or not isinstance(iv, int) or iv < 1:
                        errors.append(f"adaptive.ceremony.{ik} must be a positive integer")
            for fk in ("churn_ratio_threshold", "downshift_velocity_threshold"):
                if fk in cer and cer[fk] is not None:
                    fv = cer[fk]
                    if isinstance(fv, bool) or not isinstance(fv, (int, float)) or not math.isfinite(float(fv)) or float(fv) < 0.0 or float(fv) > 1.0:
                        errors.append(f"adaptive.ceremony.{fk} must be a number in [0.0, 1.0]")

    if "bandit" in raw and raw["bandit"] is not None:
        b = raw["bandit"]
        if not isinstance(b, dict):
            errors.append("adaptive.bandit must be a mapping")
        else:
            b_known = {
                "discount_gamma",
                "prior_kappa",
                "epsilon_floor",
                "impossibility_theta_threshold",
                "impossibility_prob_threshold",
                "impossibility_min_families",
                "impossibility_min_escalations",
                "max_reframe_generations",
                "min_alpha",
                "min_beta",
            }
            b_unk = sorted(str(k) for k in b if str(k) not in b_known)
            if b_unk:
                errors.append(f"adaptive.bandit has unknown key(s): {', '.join(b_unk)}")
            if "epsilon_floor" in b and b["epsilon_floor"] is not None:
                ef = b["epsilon_floor"]
                if isinstance(ef, bool) or not isinstance(ef, (int, float)) or not math.isfinite(float(ef)) or float(ef) < 0.10 or float(ef) > 1.0:
                    errors.append("adaptive.bandit.epsilon_floor must be a number in [0.10, 1.0]")
            if "max_reframe_generations" in b and b["max_reframe_generations"] is not None:
                mrg = b["max_reframe_generations"]
                if isinstance(mrg, bool) or not isinstance(mrg, int) or mrg < 0 or mrg > 2:
                    errors.append("adaptive.bandit.max_reframe_generations must be an integer in [0, 2]")
            if "discount_gamma" in b and b["discount_gamma"] is not None:
                dg = b["discount_gamma"]
                if isinstance(dg, bool) or not isinstance(dg, (int, float)) or not math.isfinite(float(dg)) or float(dg) <= 0.0 or float(dg) > 1.0:
                    errors.append("adaptive.bandit.discount_gamma must be a number in (0.0, 1.0]")

    if "stall_breaker" in raw and raw["stall_breaker"] is not None:
        sb = raw["stall_breaker"]
        if not isinstance(sb, dict):
            errors.append("adaptive.stall_breaker must be a mapping")
        else:
            sb_known = {"max_spawns", "min_waves", "max_depth", "max_children_per_node", "max_emergent_cards_per_goal"}
            sb_unk = sorted(str(k) for k in sb if str(k) not in sb_known)
            if sb_unk:
                errors.append(f"adaptive.stall_breaker has unknown key(s): {', '.join(sb_unk)}")
            if "max_depth" in sb and sb["max_depth"] is not None:
                md = sb["max_depth"]
                if isinstance(md, bool) or not isinstance(md, int) or md < 1 or md > 12:
                    errors.append("adaptive.stall_breaker.max_depth must be an integer in [1, 12]")
            for ik in ("max_spawns", "min_waves", "max_children_per_node", "max_emergent_cards_per_goal"):
                if ik in sb and sb[ik] is not None:
                    iv = sb[ik]
                    if isinstance(iv, bool) or not isinstance(iv, int) or iv < 1:
                        errors.append(f"adaptive.stall_breaker.{ik} must be a positive integer")

    if "dossier" in raw and raw["dossier"] is not None:
        dos = raw["dossier"]
        if not isinstance(dos, dict):
            errors.append("adaptive.dossier must be a mapping")
        else:
            d_known = {"default_mandate", "allow_autonomous_reframing", "max_dossiers"}
            d_unk = sorted(str(k) for k in dos if str(k) not in d_known)
            if d_unk:
                errors.append(f"adaptive.dossier has unknown key(s): {', '.join(d_unk)}")
            if "allow_autonomous_reframing" in dos and dos["allow_autonomous_reframing"] is not None:
                if not isinstance(dos["allow_autonomous_reframing"], bool):
                    errors.append("adaptive.dossier.allow_autonomous_reframing must be a boolean")
            if "default_mandate" in dos and dos["default_mandate"] is not None:
                dm = dos["default_mandate"]
                valid_mandates = ("hold_for_human", "draft_only", "autonomous_reframe", "autonomous_breakthrough")
                if not isinstance(dm, str) or dm.strip().lower() not in valid_mandates:
                    errors.append(f"adaptive.dossier.default_mandate must be one of {', '.join(valid_mandates)}")
    return errors


def validate_merge_train_config(cfg: Any) -> list[str]:
    """Validate optional ``merge_train:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("merge_train")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["merge_train must be a mapping"]

    errors: list[str] = []
    known = {"batch_cap", "disjoint_batch_cap", "max_batch_cap", "initial_batch_size", "stale_contract_preflight"}
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"merge_train has unknown key(s): {', '.join(unknown)}")
    for ik in ("batch_cap", "disjoint_batch_cap", "max_batch_cap", "initial_batch_size"):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < 1 or iv > 128:
                errors.append(f"merge_train.{ik} must be an integer between 1 and 128")
    if "stale_contract_preflight" in raw and raw["stale_contract_preflight"] is not None:
        if not isinstance(raw["stale_contract_preflight"], bool):
            errors.append("merge_train.stale_contract_preflight must be a boolean")
    max_c = raw.get("max_batch_cap")
    if isinstance(max_c, int) and not isinstance(max_c, bool):
        for ck in ("batch_cap", "disjoint_batch_cap"):
            cv = raw.get(ck)
            if isinstance(cv, int) and not isinstance(cv, bool) and cv > max_c:
                errors.append(f"merge_train.{ck} ({cv}) must be <= merge_train.max_batch_cap ({max_c})")
    return errors


def validate_cortex_config(cfg: Any) -> list[str]:
    """Validate optional ``cortex:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("cortex")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["cortex must be a mapping"]

    errors: list[str] = []
    known = {
        "notify_max_bytes",
        "notify_debounce_ms",
        "cold_scope_idle_seconds",
        "max_subtasks_per_goal",
        "max_subtask_depth",
        "max_children_per_node",
        "spawn_stall_breaker_threshold",
        "lease_ttl_seconds",
    }
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"cortex has unknown key(s): {', '.join(unknown)}")
    for ik, lo, hi in (
        ("notify_max_bytes", 1024, 67108864),
        ("notify_debounce_ms", 0, 60000),
        ("max_subtasks_per_goal", 1, 100000),
        ("max_subtask_depth", 1, 12),
        ("max_children_per_node", 1, 1024),
        ("spawn_stall_breaker_threshold", 1, 10000),
        ("lease_ttl_seconds", 10, 86400),
    ):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < lo or iv > hi:
                errors.append(f"cortex.{ik} must be an integer between {lo} and {hi}")
    if "cold_scope_idle_seconds" in raw and raw["cold_scope_idle_seconds"] is not None:
        cv = raw["cold_scope_idle_seconds"]
        if isinstance(cv, bool) or not isinstance(cv, (int, float)) or not math.isfinite(float(cv)) or float(cv) < 60.0:
            errors.append("cortex.cold_scope_idle_seconds must be a finite number >= 60")
    return errors


def validate_cortex_sync_config(cfg: Any) -> list[str]:
    """Validate optional ``cortex_sync:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("cortex_sync")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["cortex_sync must be a mapping"]

    errors: list[str] = []
    known = {
        "max_pull_records",
        "max_records",
        "max_delta_limit",
        "max_batch_bytes",
        "max_payload_bytes",
        "max_receipt_bytes",
        "coalesce_window_ms",
        "max_writers_per_ref",
        "cursor_ttl_seconds",
        "ttl_seconds",
        "timeout_seconds",
        "allowed_hosts",
    }
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"cortex_sync has unknown key(s): {', '.join(unknown)}")
    for ik, lo, hi in (
        ("max_pull_records", 1, 10000),
        ("max_records", 1, 10000),
        ("max_delta_limit", 1, 10000),
        ("max_batch_bytes", 1024, 16777216),
        ("max_payload_bytes", 1024, 16777216),
        ("max_receipt_bytes", 1024, 16777216),
        ("coalesce_window_ms", 0, 60000),
        ("max_writers_per_ref", 1, 1024),
        ("cursor_ttl_seconds", 60, 2592000),
        ("ttl_seconds", 60, 2592000),
    ):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < lo or iv > hi:
                errors.append(f"cortex_sync.{ik} must be an integer between {lo} and {hi}")
    if "timeout_seconds" in raw and raw["timeout_seconds"] is not None:
        tv = raw["timeout_seconds"]
        if isinstance(tv, bool) or not isinstance(tv, (int, float)) or not math.isfinite(float(tv)) or float(tv) < 1.0 or float(tv) > 120.0:
            errors.append("cortex_sync.timeout_seconds must be a finite number between 1 and 120")
    if "allowed_hosts" in raw and raw["allowed_hosts"] is not None:
        errors.extend(_validate_safe_allowed_hosts(raw["allowed_hosts"], "cortex_sync.allowed_hosts"))
    return errors


def validate_percolation_config(cfg: Any) -> list[str]:
    """Validate optional ``percolation:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("percolation")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["percolation must be a mapping"]

    errors: list[str] = []
    known = {"base_dwell_seconds", "oscillation_window_seconds", "max_flips_before_quarantine"}
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"percolation has unknown key(s): {', '.join(unknown)}")
    for fk, lo in (("base_dwell_seconds", 0.001), ("oscillation_window_seconds", 1.0)):
        if fk in raw and raw[fk] is not None:
            fv = raw[fk]
            if isinstance(fv, bool) or not isinstance(fv, (int, float)) or not math.isfinite(float(fv)) or float(fv) < lo:
                errors.append(f"percolation.{fk} must be a finite number >= {lo}")
    if "max_flips_before_quarantine" in raw and raw["max_flips_before_quarantine"] is not None:
        mf = raw["max_flips_before_quarantine"]
        if isinstance(mf, bool) or not isinstance(mf, int) or mf < 1 or mf > 100:
            errors.append("percolation.max_flips_before_quarantine must be an integer between 1 and 100")
    return errors


def validate_replica_config(cfg: Any) -> list[str]:
    """Validate optional ``replica:`` block in ``cns_repo_config.yaml`` (rejecting raw secrets)."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("replica")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["replica must be a mapping"]

    errors: list[str] = []
    for key in sorted(str(k) for k in raw):
        if key.strip().lower() in _FORBIDDEN_REPLICA_SECRET_KEYS:
            errors.append(
                f"replica.{key} is forbidden in tracked cns_repo_config.yaml; use *_env environment variable references instead"
            )
    known = {
        "repo_id",
        "endpoint",
        "bucket",
        "region",
        "prefix",
        "cipher",
        "access_key_env",
        "secret_key_env",
        "session_token_env",
        "passphrase_env",
        "age_recipient",
        "age_recipients",
        "age_recipient_file",
        "age_identity_file",
        "age_identity_env",
        "include_local_checkpoints",
        "allow_local_endpoint",
        "path_style",
        "timeout_seconds",
        "pbkdf2_iterations",
        "max_bundle_bytes",
        "git_timeout_s",
        "age_timeout_s",
        "s3_max_retries",
        "s3_retry_backoff_s",
    }
    unknown = sorted(
        str(k)
        for k in raw
        if str(k) not in known and str(k).strip().lower() not in _FORBIDDEN_REPLICA_SECRET_KEYS
    )
    if unknown:
        errors.append(f"replica has unknown key(s): {', '.join(unknown)}")
    if "cipher" in raw and raw["cipher"] is not None:
        ciph = raw["cipher"]
        if not isinstance(ciph, str) or ciph.strip().lower() not in VALID_REPLICA_CIPHERS:
            errors.append(f"replica.cipher must be one of {', '.join(VALID_REPLICA_CIPHERS)}")
    for env_k in ("access_key_env", "secret_key_env", "session_token_env", "passphrase_env", "age_identity_env"):
        if env_k in raw and raw[env_k] is not None:
            ev = raw[env_k]
            if not isinstance(ev, str) or not _SAFE_CONFIG_ENV_VAR_RE.fullmatch(ev.strip()):
                errors.append(f"replica.{env_k} must be a valid uppercase environment variable name")
    for bk in ("include_local_checkpoints", "allow_local_endpoint", "path_style"):
        if bk in raw and raw[bk] is not None and not isinstance(raw[bk], bool):
            errors.append(f"replica.{bk} must be a boolean")
    if "age_recipients" in raw and raw["age_recipients"] is not None:
        ar = raw["age_recipients"]
        if not isinstance(ar, list) or not all(isinstance(x, str) and x.strip() for x in ar):
            errors.append("replica.age_recipients must be a list of non-empty strings")
    for sk in ("repo_id", "endpoint", "bucket", "region", "prefix", "age_recipient", "age_recipient_file", "age_identity_file"):
        if sk in raw and raw[sk] is not None and not isinstance(raw[sk], str):
            errors.append(f"replica.{sk} must be a string")
    for fk, lo, hi in (
        ("timeout_seconds", 1.0, 120.0),
        ("git_timeout_s", 1.0, 600.0),
        ("age_timeout_s", 1.0, 300.0),
        ("s3_retry_backoff_s", 0.01, 60.0),
    ):
        if fk in raw and raw[fk] is not None:
            fv = raw[fk]
            if isinstance(fv, bool) or not isinstance(fv, (int, float)) or not math.isfinite(float(fv)) or float(fv) < lo or float(fv) > hi:
                errors.append(f"replica.{fk} must be a finite number between {lo} and {hi}")
    for ik, lo_i, hi_i in (
        ("pbkdf2_iterations", 1000, 2000000),
        ("max_bundle_bytes", 1024, 1073741824),
        ("s3_max_retries", 0, 10),
    ):
        if ik in raw and raw[ik] is not None:
            iv = raw[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < lo_i or iv > hi_i:
                errors.append(f"replica.{ik} must be an integer between {lo_i} and {hi_i}")
    return errors


def validate_credential_gateway_config(cfg: Any) -> list[str]:
    """Validate optional ``credential_gateway:`` block in ``cns_repo_config.yaml``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("credential_gateway")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["credential_gateway must be a mapping"]

    errors: list[str] = []
    known = {
        "enabled",
        "bind_host",
        "port",
        "timeout_seconds",
        "max_response_bytes",
        "max_redirects",
        "allowed_hosts",
    }
    unknown = sorted(str(k) for k in raw if str(k) not in known)
    if unknown:
        errors.append(f"credential_gateway has unknown key(s): {', '.join(unknown)}")
    if "enabled" in raw and raw["enabled"] is not None and not isinstance(raw["enabled"], bool):
        errors.append("credential_gateway.enabled must be a boolean")
    if "bind_host" in raw and raw["bind_host"] is not None:
        bh = raw["bind_host"]
        if not isinstance(bh, str) or bh.strip() not in VALID_CRED_GATEWAY_BIND_HOSTS:
            errors.append("credential_gateway.bind_host must be '127.0.0.1' or '::1'")
    if "port" in raw and raw["port"] is not None:
        pt = raw["port"]
        if isinstance(pt, bool) or not isinstance(pt, int) or pt < 1024 or pt > 65535:
            errors.append("credential_gateway.port must be an integer between 1024 and 65535")
    if "timeout_seconds" in raw and raw["timeout_seconds"] is not None:
        tv = raw["timeout_seconds"]
        if isinstance(tv, bool) or not isinstance(tv, (int, float)) or not math.isfinite(float(tv)) or float(tv) < 0.5 or float(tv) > 120.0:
            errors.append("credential_gateway.timeout_seconds must be a finite number between 0.5 and 120")
    if "max_response_bytes" in raw and raw["max_response_bytes"] is not None:
        mrb = raw["max_response_bytes"]
        if isinstance(mrb, bool) or not isinstance(mrb, int) or mrb < 1024 or mrb > 16777216:
            errors.append("credential_gateway.max_response_bytes must be an integer between 1024 and 16777216")
    if "max_redirects" in raw and raw["max_redirects"] is not None:
        mr = raw["max_redirects"]
        if isinstance(mr, bool) or not isinstance(mr, int) or mr < 0 or mr > 10:
            errors.append("credential_gateway.max_redirects must be an integer between 0 and 10")
    if "allowed_hosts" in raw and raw["allowed_hosts"] is not None:
        errors.extend(_validate_safe_allowed_hosts(raw["allowed_hosts"], "credential_gateway.allowed_hosts"))
    return errors


def _validate_model_capability_entry(entry: Any, prefix: str) -> list[str]:
    if not isinstance(entry, dict):
        return [f"{prefix} must be a mapping"]
    errors: list[str] = []
    bool_keys = {
        "supports_effort",
        "supports_thinking_budget",
        "supports_thinking_level",
        "supports_temperature",
        "supports_json_mode",
        "omit_max_tokens_by_default",
    }
    known = bool_keys | {
        "effort_wire_format",
        "wire_format",
        "max_tokens_param",
        "max_tokens_field",
        "default_ceremony_hint",
        "cost_tier",
        "context_limit",
        "max_output_tokens",
        "min_response_tokens",
        "thinking_budget",
        "max_thinking_tokens",
        "min_thinking_budget",
        "effort_levels",
        "effort_map",
        "thinking_budget_ratios",
    }
    unknown = sorted(str(k) for k in entry if str(k) not in known)
    if unknown:
        errors.append(f"{prefix} has unknown key(s): {', '.join(unknown)}")
    for bk in bool_keys:
        if bk in entry and entry[bk] is not None and not isinstance(entry[bk], bool):
            errors.append(f"{prefix}.{bk} must be a boolean")
    for wf_k in ("effort_wire_format", "wire_format"):
        if wf_k in entry and entry[wf_k] is not None:
            wf = entry[wf_k]
            if not isinstance(wf, str) or wf.strip().lower() not in VALID_MODEL_EFFORT_WIRE_FORMATS:
                errors.append(
                    f"{prefix}.{wf_k} must be one of {', '.join(VALID_MODEL_EFFORT_WIRE_FORMATS)}"
                )
    for mtp_k in ("max_tokens_param", "max_tokens_field"):
        if mtp_k in entry and entry[mtp_k] is not None:
            mtp = entry[mtp_k]
            if not isinstance(mtp, str) or mtp.strip() not in VALID_MODEL_MAX_TOKENS_PARAMS:
                errors.append(
                    f"{prefix}.{mtp_k} must be one of {', '.join(VALID_MODEL_MAX_TOKENS_PARAMS)}"
                )
    if "cost_tier" in entry and entry["cost_tier"] is not None:
        ct = entry["cost_tier"]
        if not isinstance(ct, str) or ct.strip().lower() not in ("zero", "low", "standard", "frontier"):
            errors.append(f"{prefix}.cost_tier must be one of zero, low, standard, frontier")
    if "default_ceremony_hint" in entry and entry["default_ceremony_hint"] is not None:
        ch = entry["default_ceremony_hint"]
        if not isinstance(ch, str) or ch.strip().upper() not in VALID_MODEL_CEREMONY_HINTS:
            errors.append(
                f"{prefix}.default_ceremony_hint must be one of {', '.join(VALID_MODEL_CEREMONY_HINTS)}"
            )
    if "context_limit" in entry and entry["context_limit"] is not None:
        cl = entry["context_limit"]
        if isinstance(cl, bool) or not isinstance(cl, int) or cl < 0:
            errors.append(f"{prefix}.context_limit must be a non-negative integer")
    for ik in ("max_output_tokens", "min_response_tokens", "thinking_budget", "max_thinking_tokens", "min_thinking_budget"):
        if ik in entry and entry[ik] is not None:
            iv = entry[ik]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv < 1:
                errors.append(f"{prefix}.{ik} must be a positive integer")
    if "effort_levels" in entry and entry["effort_levels"] is not None:
        els = entry["effort_levels"]
        if not isinstance(els, list) or not all(
            isinstance(x, str) and x.strip().lower() in VALID_MODEL_EFFORT_LEVELS for x in els
        ):
            errors.append(
                f"{prefix}.effort_levels must be a list of {', '.join(VALID_MODEL_EFFORT_LEVELS)}"
            )
    if "effort_map" in entry and entry["effort_map"] is not None:
        em = entry["effort_map"]
        if not isinstance(em, dict):
            errors.append(f"{prefix}.effort_map must be a mapping")
        else:
            for k, v in em.items():
                if str(k).strip().lower() not in VALID_MODEL_EFFORT_LEVELS or not isinstance(v, str) or not v.strip():
                    errors.append(f"{prefix}.effort_map entries must map valid effort levels to non-empty strings")
                    break
    if "thinking_budget_ratios" in entry and entry["thinking_budget_ratios"] is not None:
        tbr = entry["thinking_budget_ratios"]
        if not isinstance(tbr, dict):
            errors.append(f"{prefix}.thinking_budget_ratios must be a mapping")
        else:
            for k, v in tbr.items():
                if (
                    str(k).strip().lower() not in VALID_MODEL_EFFORT_LEVELS
                    or isinstance(v, bool)
                    or not isinstance(v, (int, float))
                    or not math.isfinite(float(v))
                    or not (0.0 < float(v) < 1.0)
                ):
                    errors.append(
                        f"{prefix}.thinking_budget_ratios entries must map valid effort levels to numbers in (0.0, 1.0)"
                    )
                    break
    return errors


def validate_models_config(cfg: Any) -> list[str]:
    """Validate optional ``models:`` block in ``cns_repo_config.yaml`` (``default_effort``, ``capabilities``, zero secrets)."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    raw = cfg.get("models")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, dict):
        return ["models must be a mapping"]

    errors: list[str] = []
    for k in sorted(str(key) for key in raw):
        if k.strip().lower() in _FORBIDDEN_MODELS_SECRET_KEYS:
            errors.append(
                f"models.{k} is forbidden in tracked cns_repo_config.yaml; store only *_env names or .cns-local/models.json"
            )
    known = {
        "default_effort",
        "default_max_tokens_per_call",
        "capabilities",
        "default_profile",
        "profiles",
        "surfaces",
        "composition",
        "zdr_providers",
        "scope_egress",
        "budget",
    }
    unknown = sorted(
        str(k)
        for k in raw
        if str(k) not in known and str(k).strip().lower() not in _FORBIDDEN_MODELS_SECRET_KEYS
    )
    if unknown:
        errors.append(f"models has unknown key(s): {', '.join(unknown)}")
    if "default_effort" in raw and raw["default_effort"] is not None:
        de = raw["default_effort"]
        if not isinstance(de, str) or de.strip().lower() not in VALID_MODEL_EFFORT_LEVELS:
            errors.append(f"models.default_effort must be one of {', '.join(VALID_MODEL_EFFORT_LEVELS)}")
    if "default_max_tokens_per_call" in raw and raw["default_max_tokens_per_call"] is not None:
        dmt = raw["default_max_tokens_per_call"]
        if isinstance(dmt, bool) or not isinstance(dmt, int) or dmt < 64:
            errors.append("models.default_max_tokens_per_call must be an integer >= 64")
    if "default_profile" in raw and raw["default_profile"] is not None:
        dp = raw["default_profile"]
        if not isinstance(dp, str) or not dp.strip():
            errors.append("models.default_profile must be a non-empty string")
    if "capabilities" in raw and raw["capabilities"] is not None:
        caps = raw["capabilities"]
        if not isinstance(caps, dict):
            errors.append("models.capabilities must be a mapping")
        else:
            for model_key, spec in caps.items():
                mk = str(model_key or "").strip()
                if not mk:
                    errors.append("models.capabilities keys must be non-empty strings")
                    continue
                errors.extend(_validate_model_capability_entry(spec, f"models.capabilities[{mk!r}]"))
    for map_k in ("profiles", "surfaces", "composition", "scope_egress", "budget"):
        if map_k in raw and raw[map_k] is not None and not isinstance(raw[map_k], dict):
            errors.append(f"models.{map_k} must be a mapping")
    if "zdr_providers" in raw and raw["zdr_providers"] is not None:
        zp = raw["zdr_providers"]
        if not isinstance(zp, list) or not all(isinstance(x, str) and x.strip() for x in zp):
            errors.append("models.zdr_providers must be a list of non-empty provider strings")
    return errors


def validate_v214_repo_config_sections(cfg: Any) -> list[str]:
    """Run all v2.14.0 declarative config validators on ``cfg``."""
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["Configuration must be a YAML mapping"]
    errors: list[str] = []
    for validator in (
        validate_storage_config,
        validate_pods_config,
        validate_scale_config,
        validate_pod_failover_config,
        validate_adaptive_config,
        validate_merge_train_config,
        validate_cortex_config,
        validate_cortex_sync_config,
        validate_percolation_config,
        validate_replica_config,
        validate_credential_gateway_config,
        validate_models_config,
    ):
        errors.extend(validator(cfg))
    return errors


# ---------------------------------------------------------------------------
# v2.15.0 Optional Window Budgets Metadata (Standing Epics & Streams)
# ---------------------------------------------------------------------------

VALID_WINDOW_BUDGET_KEYS: tuple[str, ...] = (
    "daily_action_cap",
    "replenish_target",
    "circuit_breakers",
)
_WINDOW_BUDGET_INT_KEYS: tuple[str, ...] = ("daily_action_cap", "replenish_target")
_WINDOW_BUDGET_KEY_SET: frozenset[str] = frozenset(VALID_WINDOW_BUDGET_KEYS)


def _is_non_negative_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_non_negative_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0.0
    )


def validate_window_budgets(
    raw: Any,
    *,
    field_prefix: str = "window_budgets",
) -> list[str]:
    """Validate optional domain-neutral ``window_budgets`` metadata.

    Accepts ``None`` or a mapping containing any subset of:
    - ``daily_action_cap``: non-negative integer (booleans rejected)
    - ``replenish_target``: non-negative integer (booleans rejected)
    - ``circuit_breakers``: mapping of non-empty breaker names (no control chars)
      to non-negative finite numbers (booleans rejected)
    """
    if raw is None:
        return []
    if not isinstance(raw, Mapping):
        return [f"{field_prefix} must be a mapping"]

    errors: list[str] = []
    unknown = sorted(str(k) for k in raw if str(k) not in _WINDOW_BUDGET_KEY_SET)
    if unknown:
        errors.append(f"{field_prefix} has unknown key(s): {', '.join(unknown)}")

    for key in _WINDOW_BUDGET_INT_KEYS:
        if key in raw and raw[key] is not None:
            val = raw[key]
            if not _is_non_negative_strict_int(val):
                errors.append(f"{field_prefix}.{key} must be a non-negative integer")

    if "circuit_breakers" in raw and raw["circuit_breakers"] is not None:
        cb = raw["circuit_breakers"]
        if not isinstance(cb, Mapping):
            errors.append(f"{field_prefix}.circuit_breakers must be a mapping")
        else:
            for bk, bv in cb.items():
                if not isinstance(bk, str) or not bk.strip() or any(ord(ch) < 0x20 for ch in bk):
                    errors.append(
                        f"{field_prefix}.circuit_breakers keys must be non-empty strings without control characters"
                    )
                    continue
                if not _is_non_negative_finite_number(bv):
                    errors.append(
                        f"{field_prefix}.circuit_breakers.{bk.strip()} must be a non-negative finite number"
                    )
    return errors


def parse_window_budgets(
    raw: Any,
    *,
    field_prefix: str = "window_budgets",
) -> dict[str, Any] | None:
    """Parse and validate optional ``window_budgets`` metadata.

    Returns ``None`` immediately when omitted (``None``, empty mapping, or all
    values ``None``) so unused repos pay zero overhead. Raises ``ValueError``
    when present with negative values, booleans, unknown keys, or invalid types.
    """
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError(f"{field_prefix} must be a mapping")
    if not raw:
        return None

    errors = validate_window_budgets(raw, field_prefix=field_prefix)
    if errors:
        raise ValueError("; ".join(errors))

    out: dict[str, Any] = {}
    for key in _WINDOW_BUDGET_INT_KEYS:
        if key in raw and raw[key] is not None:
            out[key] = int(raw[key])
    if "circuit_breakers" in raw and raw["circuit_breakers"] is not None:
        cb_norm: dict[str, int | float] = {}
        for bk in sorted(raw["circuit_breakers"].keys(), key=lambda k: str(k).strip()):
            bv = raw["circuit_breakers"][bk]
            cb_norm[str(bk).strip()] = bv if isinstance(bv, int) else float(bv)
        out["circuit_breakers"] = cb_norm
    return out or None
