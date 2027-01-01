"""10-Second Repo X-Ray & Reversible Onboarding Engine for SwarmCNS (`cns init`).

Pure Python 3.9+ stdlib + PyYAML + sibling SwarmCNS modules.
- Zero network imports (`urllib`, `http`, `socket`, `ssl`, `requests`, etc.).
- Zero nested ``epic_lock`` + ``board_lock``.
- Never writes ephemeral ``uvx`` / ``pipx`` / cache virtualenv paths into repo configs.
- Default X-Ray inspects docs, manifests, installed IDEs, and rule lint ONLY;
  source-code ``TODO``/``FIXME`` scanning is strictly opt-in via ``--scan-todos``.
"""

from __future__ import annotations

import builtins
import hashlib
import json
import os
import re
import stat
import subprocess
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

try:
    from _atomic import read_text_safe
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import read_text_safe  # type: ignore[no-redef]

def _storage_spi() -> Any:
    """Lazy-load pure-stdlib ``cns_storage`` (+ default ``git_plain`` factory)."""
    try:
        import cns_storage as _cs
        import cns_storage_git as _csg  # noqa: F401
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs  # type: ignore[no-redef]
        from . import cns_storage_git as _csg  # type: ignore[no-redef,F401]
    return _cs


def _store_is_posix(store: Any = None, repo_root: Path | str | None = None) -> bool:
    if store is None:
        if repo_root is None:
            return True
        store = _storage_spi().StoreRegistry.for_repo(Path(repo_root).expanduser().resolve()).get_provider()
    return bool(store.capabilities().posix_path_backed)


def _resolve_store_and_ref(
    path_or_ref: Path | str | Any,
    *,
    repo_root: Path | None = None,
    store: Any = None,
    for_write: bool = False,
) -> tuple[Any, Any]:
    cs = _storage_spi()
    if isinstance(path_or_ref, cs.ObjRef):
        if store is not None:
            return store, path_or_ref
        eff_root = Path(repo_root).expanduser().resolve() if repo_root is not None else Path.cwd().resolve()
        reg = cs.StoreRegistry.for_repo(eff_root)
        return reg.provider_for(path_or_ref), path_or_ref

    path = Path(path_or_ref)
    if store is not None:
        caps = store.capabilities()
        mount_id = str(getattr(store, "mount_id", None) or cs.DEFAULT_MOUNT)
        backend_id = caps.backend_id
        store_root = getattr(store, "mount_root", None) or getattr(store, "repo_root", None) or repo_root
        if path.is_absolute() and store_root is not None:
            try:
                rel_posix = path.resolve().relative_to(Path(store_root).expanduser().resolve()).as_posix()
            except ValueError:
                rel_posix = path.as_posix().lstrip("/")
        else:
            rel_posix = path.as_posix().lstrip("/")
        return store, cs.ObjRef(backend=backend_id, mount=mount_id, logical_key=rel_posix)

    eff_root = Path(repo_root).expanduser().resolve() if repo_root is not None else path.parent.resolve()
    try:
        if not path.expanduser().resolve().is_relative_to(eff_root):
            eff_root = path.parent.resolve()
    except OSError:
        eff_root = path.parent.resolve()
    reg = cs.StoreRegistry.for_repo(eff_root)
    ref = reg.to_ref(path, repo_root=eff_root, for_write=for_write)
    return reg.get_provider(ref.mount), ref


def _spi_read_bytes(
    path_or_ref: Path | str | Any,
    *,
    repo_root: Path | None = None,
    store: Any = None,
    viewer: Any = None,
    max_bytes: int | None = None,
) -> bytes:
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    provider, ref = _resolve_store_and_ref(path_or_ref, repo_root=repo_root, store=store, for_write=False)
    res = provider.read_blob(ref, viewer=eff_viewer) if max_bytes is None else provider.read(ref, viewer=eff_viewer, max_bytes=max_bytes)
    return cs.unwrap_readable(res).as_bytes()


def _spi_read_text(
    path_or_ref: Path | str | Any,
    *,
    repo_root: Path | None = None,
    store: Any = None,
    viewer: Any = None,
    errors: str = "strict",
) -> str:
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    provider, ref = _resolve_store_and_ref(path_or_ref, repo_root=repo_root, store=store, for_write=False)
    readable = cs.unwrap_readable(provider.read(ref, viewer=eff_viewer))
    if errors == "strict":
        return readable.as_text()
    return readable.as_bytes().decode("utf-8", errors=errors)


def _non_posix_mount_scope_floor(
    cs: Any,
    csg: Any,
    reg: Any,
    root_res: Path,
    resolved_p: Path,
) -> str | None:
    """Return clamped ``default_scope`` from any non-POSIX ``storage.mounts`` entry covering ``resolved_p``."""
    try:
        cfg = cs.StoreRegistry._lazy_load_repo_storage_config(root_res)
    except Exception:
        return csg._SCOPE_CONFLICT
    storage_cfg = cfg.get("storage") if isinstance(cfg, Mapping) else None
    raw_mounts = storage_cfg.get("mounts") if isinstance(storage_cfg, Mapping) else None
    if not raw_mounts:
        return None
    if isinstance(raw_mounts, Mapping):
        entries = [(str(mid), ms) for mid, ms in sorted(raw_mounts.items()) if isinstance(ms, Mapping)]
    elif isinstance(raw_mounts, (list, tuple)):
        entries = [
            (str(ms.get("mount_id") or ms.get("id") or "").strip(), ms)
            for ms in raw_mounts
            if isinstance(ms, Mapping)
        ]
    else:
        return None
    floor: str | None = None
    for mid, mspec in entries:
        if not mid or mid == cs.DEFAULT_MOUNT:
            continue
        backend = str(mspec.get("backend") or "companion_git").strip()
        if backend == cs.DEFAULT_BACKEND:
            continue
        try:
            m_reg = reg.get_mount(mid) if reg.has_mount(mid) else None
        except Exception:
            return csg._SCOPE_CONFLICT
        if m_reg is not None and bool(m_reg.provider.capabilities().posix_path_backed):
            continue
        raw_path = mspec.get("path")
        if not (isinstance(raw_path, str) and raw_path.strip()):
            raw_path = mspec.get("root")
        if not (isinstance(raw_path, str) and raw_path.strip()):
            continue
        m_path = Path(raw_path.strip()).expanduser()
        if not m_path.is_absolute():
            m_path = root_res / m_path
        try:
            m_res = m_path.resolve()
        except OSError:
            return csg._SCOPE_CONFLICT
        if resolved_p == m_res or resolved_p.is_relative_to(m_res):
            m_scope_raw = m_reg.default_scope if m_reg is not None else mspec.get("default_scope")
            if m_scope_raw is None or (isinstance(m_scope_raw, str) and not m_scope_raw.strip()):
                m_scope = cs.SCOPE_REPO_PRIVATE
            elif not isinstance(m_scope_raw, str):
                return csg._SCOPE_CONFLICT
            else:
                ms_low = m_scope_raw.strip().lower()
                m_scope = ms_low if cs.is_valid_scope_id(ms_low) else csg._SCOPE_CONFLICT
            floor = m_scope if floor is None else csg._clamp_boundary_scope(floor, m_scope)
    return floor


def _enforce_non_posix_scope_clearance(
    cs: Any,
    csg: Any,
    eff_viewer: Any,
    mount_scope: str,
    *,
    ref: Any = None,
) -> None:
    """Raise ``ArtifactLockedError`` if ``eff_viewer`` lacks clearance for ``mount_scope``."""
    if mount_scope == csg._SCOPE_CONFLICT:
        raise cs.ArtifactLockedError(
            "Artifact locked due to scope conflict under non-POSIX mount",
            ref=ref,
            scope_id=cs.SCOPE_LOCAL_PRIVATE,
            reason="scope_conflict",
        )
    if not eff_viewer.can_see(mount_scope):
        raise cs.ArtifactLockedError(
            f"Artifact locked: viewer lacks clearance for non-POSIX mount scope {mount_scope!r}",
            ref=ref,
            scope_id=mount_scope,
            reason="missing_scope_clearance",
        )


def _resolve_posix_target_for_workspace_path(
    path: Path,
    *,
    repo_root: Path,
    store: Any = None,
    viewer: Any = None,
) -> tuple[Any, Any, Path]:
    """Resolve ``(store_to_use, path_or_ref, eff_root)`` enforcing sub-mount and non-POSIX scope checks."""
    cs = _storage_spi()
    try:
        import cns_storage_git as _csg
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_git as _csg  # type: ignore[no-redef]
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    root_res = Path(repo_root).expanduser().resolve()
    resolved_p = Path(path).resolve()

    mount_default_scope: str | None = None
    resolved_ref: Any = None
    if store is not None:
        if bool(store.capabilities().posix_path_backed):
            return store, path, root_res
        raw_ds = getattr(store, "default_scope", None)
        if raw_ds is None:
            raw_ds = getattr(store, "_default_scope", None)
        if raw_ds is None:
            mid = str(getattr(store, "mount_id", "") or "").strip()
            if mid:
                try:
                    _reg = cs.StoreRegistry.for_repo(root_res)
                    if _reg.has_mount(mid):
                        raw_ds = _reg.get_mount(mid).default_scope
                except Exception:
                    raw_ds = None
        if raw_ds is None:
            mount_default_scope = cs.SCOPE_LOCAL_PRIVATE
        else:
            rds_low = str(raw_ds).strip().lower()
            mount_default_scope = rds_low if cs.is_valid_scope_id(rds_low) else _csg._SCOPE_CONFLICT
    else:
        reg = cs.StoreRegistry.for_repo(root_res)
        cand = resolved_p if (resolved_p.is_relative_to(root_res) and not Path(path).is_symlink()) else path
        np_floor: str | None = None
        if resolved_p.is_relative_to(root_res):
            np_floor = _non_posix_mount_scope_floor(cs, _csg, reg, root_res, resolved_p)
            if np_floor is not None:
                _enforce_non_posix_scope_clearance(cs, _csg, eff_viewer, np_floor)
        if resolved_p.is_relative_to(root_res) or bool(reg.get_provider().capabilities().posix_path_backed):
            ref = reg.to_ref(cand, repo_root=root_res, for_write=False)
            eff_mount = reg.get_mount(ref.mount)
            eff_store = eff_mount.provider
            if bool(eff_store.capabilities().posix_path_backed):
                return eff_store, ref, (reg.get_mount_root(ref.mount) or root_res)
            resolved_ref = ref
            rm_low = str(eff_mount.default_scope).strip().lower()
            mount_default_scope = rm_low if cs.is_valid_scope_id(rm_low) else _csg._SCOPE_CONFLICT
        else:
            eff_mount = reg.get_mount()
            rm_low = str(eff_mount.default_scope).strip().lower()
            mount_default_scope = rm_low if cs.is_valid_scope_id(rm_low) else _csg._SCOPE_CONFLICT
        if np_floor is not None:
            mount_default_scope = (
                _csg._clamp_boundary_scope(mount_default_scope, np_floor)
                if mount_default_scope is not None
                else np_floor
            )

    eff_scope = mount_default_scope if mount_default_scope is not None else cs.SCOPE_LOCAL_PRIVATE
    _enforce_non_posix_scope_clearance(cs, _csg, eff_viewer, eff_scope, ref=resolved_ref)

    if resolved_p.is_relative_to(root_res):
        if root_res.name in (".cns", ".eos", ".cns-local", ".eos-local"):
            fb_scope = eff_scope if _csg._is_isolated_scope(eff_scope) else cs.SCOPE_LOCAL_PRIVATE
            return _csg.GitPlainStore(root_res, default_scope=fb_scope), resolved_p, root_res
        return _csg.GitPlainStore(root_res, default_scope=eff_scope), resolved_p, root_res
    fb_scope = eff_scope if _csg._is_isolated_scope(eff_scope) else cs.SCOPE_LOCAL_PRIVATE
    return (
        _csg.GitPlainStore(resolved_p.parent, default_scope=fb_scope),
        resolved_p,
        resolved_p.parent,
    )


def _posix_store_for_workspace_path(
    path: Path,
    *,
    repo_root: Path,
    store: Any = None,
    viewer: Any = None,
) -> tuple[Any, Path]:
    """Return ``(store_to_use, eff_root)`` so verified POSIX files remain readable on non-POSIX backends."""
    eff_store, _target, eff_root = _resolve_posix_target_for_workspace_path(
        path, repo_root=repo_root, store=store, viewer=viewer
    )
    return eff_store, eff_root


def _spi_read_posix_bytes(
    path: Path,
    *,
    repo_root: Path,
    store: Any = None,
    viewer: Any = None,
    max_bytes: int | None = None,
) -> bytes:
    eff_store, eff_target, eff_root = _resolve_posix_target_for_workspace_path(
        path, repo_root=repo_root, store=store, viewer=viewer
    )
    return _spi_read_bytes(eff_target, repo_root=eff_root, store=eff_store, viewer=viewer, max_bytes=max_bytes)


def _spi_read_posix_text(
    path: Path,
    *,
    repo_root: Path,
    store: Any = None,
    viewer: Any = None,
    errors: str = "strict",
) -> str:
    eff_store, eff_target, eff_root = _resolve_posix_target_for_workspace_path(
        path, repo_root=repo_root, store=store, viewer=viewer
    )
    return _spi_read_text(eff_target, repo_root=eff_root, store=eff_store, viewer=viewer, errors=errors)


def _spi_write_text(
    path_or_ref: Path | str | Any,
    content: str,
    *,
    repo_root: Path | None = None,
    store: Any = None,
    scope_id: str | None = None,
    mode: int | None = None,
) -> Any:
    cs = _storage_spi()
    provider, ref = _resolve_store_and_ref(path_or_ref, repo_root=repo_root, store=store, for_write=True)
    eff_scope = scope_id if scope_id is not None else cs.SCOPE_PUBLIC
    return provider.write_cas(
        ref,
        content,
        expected_version=cs.UNCONDITIONAL,
        scope_id=eff_scope,
        mode=mode,
    )


def _spi_write_bytes(
    path_or_ref: Path | str | Any,
    data: bytes,
    *,
    repo_root: Path | None = None,
    store: Any = None,
    scope_id: str | None = None,
    mode: int | None = 0o644,
) -> Any:
    cs = _storage_spi()
    provider, ref = _resolve_store_and_ref(path_or_ref, repo_root=repo_root, store=store, for_write=True)
    eff_scope = scope_id if scope_id is not None else cs.SCOPE_PUBLIC
    return provider.write_blob(
        ref,
        data,
        expected_version=cs.UNCONDITIONAL,
        scope_id=eff_scope,
        mode=mode,
    )


def _spi_remove_managed_file(
    target_root: Path,
    path_or_ref: Path | str | Any,
    *,
    store: Any = None,
    reason: str = "Explicit user cns init --uninstall",
) -> None:
    """Remove a SwarmCNS-managed file strictly via trash transition + human-gated purge."""
    cs = _storage_spi()
    provider, src_ref = _resolve_store_and_ref(path_or_ref, repo_root=target_root, store=store, for_write=False)
    token = uuid.uuid4().hex[:12]
    leaf = Path(src_ref.logical_key).name
    trash_key = f".cns-local/trash/uninstall/{token}/{leaf}"
    trash_ref = cs.ObjRef(backend=src_ref.backend, mount=src_ref.mount, logical_key=trash_key)
    provider.transition_bucket(
        src_ref,
        trash_ref,
        None,
        expected_src_version=cs.UNCONDITIONAL,
        scope_id=cs.SCOPE_LOCAL_PRIVATE,
    )
    provider.purge_trashed_only(
        trash_ref,
        actor="cns_init_uninstall",
        reason=reason,
        gate_verdict=cs.PURGE_ALLOWED_GATE_VERDICT,
    )


def _prune_empty_dir_confined(directory: Path, *, stop_parent: Path) -> None:
    """Remove ``directory`` (and empty ancestors) strictly below ``stop_parent``."""
    try:
        dir_res = directory.resolve()
        stop_res = stop_parent.resolve()
    except OSError:
        return
    if dir_res == stop_res or not dir_res.is_relative_to(stop_res):
        return
    if not dir_res.is_dir() or directory.is_symlink():
        return
    try:
        if any(dir_res.iterdir()):
            return
        # Ensure at least one ancestor strictly below stop_res's parent stays non-empty
        # so os.removedirs never removes stop_res itself or climbs above it.
        cur = dir_res
        while cur != stop_res:
            parent = cur.parent
            if parent == cur:
                return
            siblings = sum(1 for _ in parent.iterdir())
            if siblings >= 2:
                break
            if parent == stop_res:
                return
            cur = parent
        os.removedirs(str(dir_res))
    except OSError:
        pass

try:
    import cns_clients
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_clients  # type: ignore[no-redef]

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]

try:
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_privacy  # type: ignore[no-redef]

try:
    import cns_rules_lint
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_rules_lint  # type: ignore[no-redef]

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security  # type: ignore[no-redef]

try:
    import cns_trust
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_trust  # type: ignore[no-redef]

try:
    from cns_version import CNS_VERSION
except ImportError:  # pragma: no cover - package-relative fallback
    from .cns_version import CNS_VERSION


VALID_INIT_MARKER_STATES: tuple[str, ...] = ("absent", "valid", "malformed")
VALID_INIT_MODES: tuple[str, ...] = ("dry_run", "yes", "interactive", "uninstall")
VALID_INIT_GATE_DECISIONS: tuple[str, ...] = (
    "allow_apply",
    "dry_run_only",
    "refuse_symlink",
    "refuse_malformed_markers",
    "refuse_non_tty_without_yes",
)

VALID_REPO_PURPOSES: tuple[str, ...] = ("coding", "lean", "research", "ops")

REPO_PURPOSE_CATALOG: dict[str, dict[str, str]] = {
    "coding": {
        "label": "Software engineering / product delivery",
        "summary": "Delivery frontier, github_bridge module (plus releases on Full profile).",
    },
    "lean": {
        "label": "Formal math / theorem & conjecture proving",
        "summary": "Lean module, problem_solving frontier, Mission tab, and blind review.",
    },
    "research": {
        "label": "Theoretical research / AutoResearch",
        "summary": "Theory + experiments modules, problem_solving frontier, and Mission tab.",
    },
    "ops": {
        "label": "Company / team operations",
        "summary": "Ops module, private_team posture default (unless pinned/overridden), optional action_policy.yaml.",
    },
}

_PURPOSE_NUMBER_MAP: dict[str, str] = {
    "1": "coding",
    "2": "lean",
    "3": "research",
    "4": "ops",
}

_MAX_PURPOSE_DETECT_DEPTH: int = 3
_MAX_PURPOSE_DETECT_DIRS: int = 128

STARTER_OPS_ACTION_POLICY_YAML: str = (
    'version: "1"\n'
    "default_effect: deny\n"
    "description: Starter default-deny action policy for ops repositories (generated by cns init).\n"
    "rules:\n"
    "  - id: allow-reads\n"
    "    effect: permit\n"
    "    effect_class: read\n"
    '    reason: "Permit read-only operations by default."\n'
    "  - id: ask-writes\n"
    "    effect: ask\n"
    "    effect_class: write\n"
    '    reason: "Require human approval for state-changing or outbound ops actions."\n'
    "  - id: forbid-destructive\n"
    "    effect: forbid\n"
    "    effect_class: destructive\n"
    '    reason: "Block irreversible destructive actions unless policy is explicitly updated."\n'
)

MANIFEST_FILENAME = "CNS_MANIFEST.json"
DEFAULT_UPSTREAM_REPO = "swarmcns/swarmcns"
MAX_TODO_SCAN_FILES = 200
MAX_TODO_ITEMS = 25
MAX_TODO_FILE_BYTES = 256 * 1024
MAX_TODO_LINE_CHARS = 120
MAX_INIT_RULE_BLOCK_CHARS = 1500
AUTOPILOT_COST_ADVISORY = (
    "Tip: Running unattended Autopilot loops? Set a Policy Studio daily USD cap "
    "and consider cheaper/local models via `cns models status` to avoid runaway token burn."
)

THIN_GITIGNORE_ENTRIES: tuple[str, ...] = (
    ".cns-site/",
    ".cns-chat/",
    ".cns-board/",
    ".cns-local/",
    "internal/private/",
    "**/.cns.lock",
)

REQUIRED_GITIGNORE_ENTRIES: tuple[str, ...] = (
    ".cns-site/",
    ".cns-chat/",
    ".cns-board/",
    ".cns-local/",
    ".eos-site/",
    ".eos-chat/",
    ".eos-board/",
    ".eos-local/",
    "internal/private/",
    "**/.cns.lock",
    "**/.eos.lock",
    "cns/cns_local_streams.yaml",
    "eos/cns_local_streams.yaml",
)

PRESERVED_ON_UPGRADE: frozenset[str] = cns_trust.PRESERVED_UNHASHED_EOS_FILES

_SKIP_COPY_FILENAMES: frozenset[str] = (
    frozenset(
        {
            ".DS_Store",
            "Thumbs.db",
            "desktop.ini",
            MANIFEST_FILENAME,
            "OFFICIAL_MANIFEST.json",
            "OFFICIAL_MANIFEST.json.sig",
            "OFFICIAL_SIGNERS",
            "CNS_GLOBAL_SAFETY_RULE.md",
        }
    )
    | PRESERVED_ON_UPGRADE
)

_SKIP_COPY_TOP_DIRS: frozenset[str] = frozenset({"modules", "instructions", "__pycache__"})

_SCAN_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".lake",
        ".cns-site",
        ".cns-board",
        ".cns-chat",
        ".cns-local",
        ".eos-site",
        ".eos-board",
        ".eos-chat",
        ".eos-local",
        ".private-provenance",
        "examples",
        "cns",
        "eos",
        "build",
        "dist",
        "target",
    }
)

_SENSITIVE_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
    }
)
_SENSITIVE_SUFFIXES: tuple[str, ...] = (".pem", ".key", ".p12", ".pfx", ".crt")

_EPHEMERAL_TOOL_PATH_MARKERS: tuple[str, ...] = (
    "/cache/",
    "/.cache/",
    "/tmp/",
    "/var/folders/",
    "/uv/",
    "/pipx/",
    "archive-v0",
)

_DOC_CANDIDATES: tuple[str, ...] = (
    "README.md",
    "ROADMAP.md",
    "TODO.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "ARCHITECTURE.md",
)

_MANIFEST_STACK_MAP: tuple[tuple[str, str], ...] = (
    ("pyproject.toml", "python"),
    ("requirements.txt", "python"),
    ("package.json", "javascript/typescript"),
    ("Cargo.toml", "rust"),
    ("go.mod", "go"),
    ("pom.xml", "java/jvm"),
    ("build.gradle", "java/jvm"),
    ("build.gradle.kts", "java/jvm"),
    ("CMakeLists.txt", "c/c++"),
    ("meson.build", "c/c++"),
    ("compile_commands.json", "c/c++"),
    ("Makefile", "make"),
)

_STACK_PROFILER_HINTS: dict[str, dict[str, Any]] = {
    "python": {
        "stack": "python",
        "tools": ["cProfile", "py-spy"],
        "commands": [
            "python3 -m cProfile -s tottime <script.py>",
            "py-spy top --pid <pid>",
        ],
        "hint": "Profile CPU hot paths with stdlib cProfile or py-spy before optimizing.",
    },
    "rust": {
        "stack": "rust",
        "tools": ["cargo-flamegraph", "criterion"],
        "commands": [
            "cargo flamegraph --bin <target>",
            "cargo bench",
        ],
        "hint": "Capture flamegraphs with cargo-flamegraph and microbenchmark hot loops with criterion.",
    },
    "go": {
        "stack": "go",
        "tools": ["go test -cpuprofile", "pprof"],
        "commands": [
            "go test -cpuprofile=cpu.prof -bench=.",
            "go tool pprof -http=:0 cpu.prof",
        ],
        "hint": "Collect CPU/alloc profiles via go test -cpuprofile and inspect with pprof.",
    },
    "javascript/typescript": {
        "stack": "javascript/typescript",
        "tools": ["--cpu-prof"],
        "commands": [
            "node --cpu-prof <entry.js>",
            "node --cpu-prof --prof-process <isolate.log>",
        ],
        "hint": "Record V8 CPU profiles with node --cpu-prof before optimizing JS/TS hot paths.",
    },
    "java/jvm": {
        "stack": "java/jvm",
        "tools": ["async-profiler", "JFR"],
        "commands": [
            "asprof -d 30 -f profile.html <pid>",
            "jcmd <pid> JFR.start duration=30s filename=rec.jfr",
        ],
        "hint": "Sample JVM CPU/allocations with async-profiler or Java Flight Recorder.",
    },
    "c/c++": {
        "stack": "c/c++",
        "tools": ["perf", "Instruments"],
        "commands": [
            "perf record -F 99 -g -- ./<bin> && perf report",
            "xcrun xctrace record --template 'Time Profiler' --launch -- ./<bin>",
        ],
        "hint": "Profile native C/C++ binaries with Linux perf or macOS Instruments.",
    },
}


def build_profiler_hints(
    stacks: list[str] | tuple[str, ...],
    *,
    manifests: list[str] | tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Return zero-dependency multi-language profiler hints for detected repo stacks."""
    hints: list[dict[str, Any]] = []
    seen: set[str] = set()
    effective_stacks = list(stacks or [])
    if "make" in effective_stacks and "c/c++" not in effective_stacks:
        # Offer native perf/Instruments hint for Makefile-based native projects when no higher-level stack matched
        if not any(s in _STACK_PROFILER_HINTS for s in effective_stacks):
            effective_stacks.append("c/c++")
    for raw_stack in effective_stacks:
        key = str(raw_stack or "").strip().lower()
        if key in _STACK_PROFILER_HINTS and key not in seen:
            seen.add(key)
            entry = dict(_STACK_PROFILER_HINTS[key])
            entry["tools"] = list(entry["tools"])
            entry["commands"] = list(entry["commands"])
            hints.append(entry)
    return hints

_TODO_COMMENT_RE = re.compile(r"\b(TODO|FIXME)\b\s*:?\s*(.+)", re.IGNORECASE)
_ROADMAP_CHECKBOX_RE = re.compile(r"^\s*[-*]\s+\[\s\]\s+(.+)$")

_CURSOR_RULE_FRONTMATTER = (
    "---\n"
    "description: SwarmCNS pointer rule for repositories using specs/CNS_HOME.md or cns/epic.py\n"
    "globs:\n"
    "alwaysApply: true\n"
    "---\n\n"
)

CNS_INIT_RULE_BLOCK_BODY = (
    "# SwarmCNS — Repo Pointer\n\n"
    "This repo uses SwarmCNS (`cns/cns_repo_config.yaml`, `specs/CNS_HOME.md`).\n\n"
    "1. **First run (ask first):** If `cns` is missing, ask the user before installing (`pip install swarmcns` or `uvx swarmcns`). Never install or run `cns join` silently.\n"
    "2. **Rehydrate first:** Read `specs/CNS_HOME.md` and the active epic's `_cns/STATE.md`, `DECISIONS.md`, and `work/<ID>.md` before editing.\n"
    "3. **Ownership:** Claim via `cns claim <ID> --agent <you> --epic <EPIC> --owns-paths <files>`, stage explicit paths, then `cns release` and `cns checkpoint`."
)

CNS_INIT_RULE_BLOCK_BODY_VENDORED = (
    "# SwarmCNS — Always-On Pointer\n\n"
    "When working in this repository (`specs/CNS_HOME.md`, `_cns/`, or `cns/epic.py`):\n\n"
    "1. **Rehydrate first:** Read `specs/CNS_HOME.md` and the active epic's `_cns/STATE.md` "
    "(or `_eos/STATE.md`), `DECISIONS.md` (append-only), and `work/<ID>.md` before editing.\n"
    "2. **Rules & skill:** Follow `cns/CNS_AGENT_RULES.md` (use `cns-workflow` on demand for full steps).\n"
    "3. **Atomic ownership:** Claim via `python3 cns/epic.py claim <ID> --agent <you> --epic <EPIC> "
    "--owns-paths <files>`, stage explicit file paths (`git add <file1> <file2>`), and verify + checkpoint "
    "with `python3 cns/epic.py release` and `python3 cns/epic.py checkpoint`."
)


def evaluate_init_target_gate(
    target_is_git: bool,
    target_is_symlink: bool,
    marker_state: str,
    is_tty: bool,
    init_mode: str,
) -> str:
    """Pure finite decision gate for ``cns init`` safety checks.

    Deterministic 96-state truth table (over ``marker_state`` in
    ``("absent", "valid", "malformed")`` and ``init_mode`` in
    ``("dry_run", "yes", "interactive", "uninstall")``):
      - Symlinks always fail closed with ``"refuse_symlink"``.
      - Malformed/unpaired/nested markers always fail closed with ``"refuse_malformed_markers"``.
      - ``dry_run`` mode never mutates (``"dry_run_only"``).
      - Non-TTY ``interactive`` invocations fail closed with ``"refuse_non_tty_without_yes"``.
      - Non-Git targets never allow apply in the pure gate (``"dry_run_only"``).
      - Otherwise returns ``"allow_apply"``.
    """
    if marker_state not in VALID_INIT_MARKER_STATES:
        raise ValueError(f"Invalid marker_state: {marker_state!r}")
    if init_mode not in VALID_INIT_MODES:
        raise ValueError(f"Invalid init_mode: {init_mode!r}")

    if bool(target_is_symlink):
        return "refuse_symlink"
    if marker_state == "malformed":
        return "refuse_malformed_markers"
    if init_mode == "dry_run":
        return "dry_run_only"
    if not bool(is_tty) and init_mode == "interactive":
        return "refuse_non_tty_without_yes"
    if not bool(target_is_git):
        return "dry_run_only"
    return "allow_apply"


def resolve_framework_dir() -> Path:
    """Return the active SwarmCNS framework directory (checkout ``framework/`` or wheel ``swarmcns_pkg/_framework/``)."""
    here = Path(__file__).resolve().parent
    if (here / "epic.py").is_file():
        return here
    raise FileNotFoundError(f"SwarmCNS framework directory could not be resolved from {here}")


def resolve_instructions_dir(framework_dir: Path | None = None) -> Path | None:
    """Return the active SwarmCNS instructions directory (trusted ``instructions/``, ``_instructions/`` in wheel, or ``instructions/`` in checkout)."""
    fw_dir = framework_dir if framework_dir is not None else resolve_framework_dir()
    for cand in (fw_dir / "instructions", fw_dir.parent / "_instructions", fw_dir.parent / "instructions"):
        if cand.is_dir() and not cand.is_symlink():
            return cand
    return None


def validate_tool_path(tool_path: str | None) -> str:
    """Validate configured ``tool_path`` and reject ephemeral ``uvx`` / ``pipx`` / temp paths."""
    if tool_path is None or not str(tool_path).strip():
        return "cns"
    cleaned = str(tool_path).strip()
    norm = cleaned.replace("\\", "/").lower()
    if any(marker in norm for marker in _EPHEMERAL_TOOL_PATH_MARKERS):
        raise ValueError(
            f"Refusing ephemeral cache/virtualenv path in cns_repo_config.yaml tool_path: {cleaned!r}"
        )
    allowed = ("cns", "swarmcns", "cns/epic.py", "eos/epic.py", "~/.cns/bin/cns", "~/.eos/bin/eos")
    if cleaned not in allowed:
        raise ValueError(
            f"Unsupported tool_path {cleaned!r}; expected one of {', '.join(repr(x) for x in allowed)}."
        )
    return cleaned


def _redact_xray_text(text: str, *, repo_root: Path | None = None) -> tuple[str, bool]:
    """Scrub secrets, PII, and local home paths from scanned X-Ray text before preview or card creation."""
    import cns_site

    cleaned = " ".join(str(text or "").splitlines()).strip()
    redacted = False

    if repo_root is not None:
        resolved_root = str(repo_root.resolve())
        if len(resolved_root) > 3 and resolved_root in cleaned:
            cleaned = cleaned.replace(resolved_root, ".")
            redacted = True

    for _label, pat in cns_site._PUBLIC_HYGIENE_PATTERNS:
        if pat.search(cleaned):
            cleaned = pat.sub("[REDACTED]", cleaned)
            redacted = True

    suspicious = cns_security.scan_suspicious_content(cleaned, protected_paths=())
    if suspicious:
        cleaned = "[REDACTED: suspicious payload stripped]"
        redacted = True

    if len(cleaned) > MAX_TODO_LINE_CHARS:
        cleaned = cleaned[: MAX_TODO_LINE_CHARS - 3].rstrip() + "..."
    return cleaned, redacted


def _run_git(root: Path, args: list[str], *, input_bytes: bytes | None = None, timeout: int = 10) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        input=input_bytes,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _inspect_git_repo(root: Path) -> dict[str, Any]:
    try:
        try:
            import cns_worktree as _cns_wt
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
    except ImportError:
        _cns_wt = None
    if _cns_wt is not None:
        try:
            if _cns_wt.resolve_git_common_dir(root) is None:
                return {"is_git": False, "is_worktree": False, "toplevel": None, "branch": None}
        except Exception:
            return {"is_git": False, "is_worktree": False, "toplevel": None, "branch": None}
    try:
        inside = _run_git(root, ["rev-parse", "--is-inside-work-tree"], timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {"is_git": False, "is_worktree": False, "toplevel": None, "branch": None}
    if inside.returncode != 0 or inside.stdout.decode("utf-8", errors="replace").strip() != "true":
        return {"is_git": False, "is_worktree": False, "toplevel": None, "branch": None}

    top_proc = _run_git(root, ["rev-parse", "--show-toplevel"], timeout=5)
    git_dir_proc = _run_git(root, ["rev-parse", "--git-dir"], timeout=5)
    common_dir_proc = _run_git(root, ["rev-parse", "--git-common-dir"], timeout=5)
    branch_proc = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=5)

    toplevel = top_proc.stdout.decode("utf-8", errors="replace").strip() if top_proc.returncode == 0 else None
    g_dir = git_dir_proc.stdout.decode("utf-8", errors="replace").strip() if git_dir_proc.returncode == 0 else ""
    c_dir = common_dir_proc.stdout.decode("utf-8", errors="replace").strip() if common_dir_proc.returncode == 0 else ""
    is_worktree = False
    if g_dir and c_dir:
        try:
            g_res = (root / g_dir).resolve() if not Path(g_dir).is_absolute() else Path(g_dir).resolve()
            c_res = (root / c_dir).resolve() if not Path(c_dir).is_absolute() else Path(c_dir).resolve()
            is_worktree = g_res != c_res
        except OSError:
            is_worktree = False

    branch = branch_proc.stdout.decode("utf-8", errors="replace").strip() if branch_proc.returncode == 0 else None
    return {
        "is_git": True,
        "is_worktree": is_worktree,
        "toplevel": toplevel,
        "branch": branch,
    }


def _is_sensitive_path(rel_posix: str) -> bool:
    name = Path(rel_posix).name.lower()
    if name in _SENSITIVE_FILENAMES or name.startswith(".env."):
        return True
    if name.endswith(_SENSITIVE_SUFFIXES):
        return True
    parts = Path(rel_posix).parts
    return any(part in _SCAN_SKIP_DIRS for part in parts)


def _git_ignored_set(root: Path, rel_paths: list[str]) -> set[str]:
    if not rel_paths:
        return set()
    payload = ("\x00".join(rel_paths) + "\x00").encode("utf-8")
    try:
        proc = _run_git(root, ["-c", "core.quotepath=false", "check-ignore", "-z", "--stdin"], input_bytes=payload)
    except (OSError, subprocess.SubprocessError):
        return set()
    if proc.returncode not in (0, 1):
        return set()
    return {
        raw.decode("utf-8", errors="replace").replace("\\", "/")
        for raw in proc.stdout.split(b"\x00")
        if raw
    }


def _collect_todo_scan_candidates(root: Path, *, is_git: bool) -> list[Path]:
    rel_candidates: list[str] = []
    if is_git:
        proc = _run_git(root, ["-c", "core.quotepath=false", "ls-files", "-z"], timeout=10)
        if proc.returncode == 0:
            for raw in proc.stdout.split(b"\x00"):
                if not raw:
                    continue
                rel = raw.decode("utf-8", errors="replace").replace("\\", "/")
                if not _is_sensitive_path(rel):
                    rel_candidates.append(rel)
    if not rel_candidates:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d not in _SCAN_SKIP_DIRS)
            cur = Path(dirpath)
            for fname in sorted(filenames):
                p = cur / fname
                try:
                    rel = p.relative_to(root).as_posix()
                except ValueError:
                    continue
                if not _is_sensitive_path(rel):
                    rel_candidates.append(rel)
                if len(rel_candidates) >= MAX_TODO_SCAN_FILES * 2:
                    break
            if len(rel_candidates) >= MAX_TODO_SCAN_FILES * 2:
                break

    if is_git and rel_candidates:
        ignored = _git_ignored_set(root, rel_candidates[: MAX_TODO_SCAN_FILES * 2])
        rel_candidates = [r for r in rel_candidates if r not in ignored]

    # Prioritize src/ and top-level files deterministically
    def _sort_key(rel: str) -> tuple[int, str]:
        if rel.startswith(("src/", "app/", "lib/", "pkg/")):
            return (0, rel)
        if "/" not in rel:
            return (1, rel)
        return (2, rel)

    out: list[Path] = []
    root_res = root.resolve()
    for rel in sorted(dict.fromkeys(rel_candidates), key=_sort_key):
        cand = root / rel
        if cand.is_symlink() or not cand.is_file():
            continue
        try:
            if not cand.resolve().is_relative_to(root_res):
                continue
            if cand.stat().st_size > MAX_TODO_FILE_BYTES:
                continue
        except OSError:
            continue
        out.append(cand)
        if len(out) >= MAX_TODO_SCAN_FILES:
            break
    return out


def _scan_source_todos(
    root: Path,
    *,
    is_git: bool,
    store: Any = None,
    viewer: Any = None,
) -> tuple[list[dict[str, Any]], int]:
    cs = _storage_spi()
    candidates = _collect_todo_scan_candidates(root, is_git=is_git)
    items: list[dict[str, Any]] = []
    files_scanned = 0
    for file_path in candidates:
        files_scanned += 1
        try:
            raw_bytes = _spi_read_posix_bytes(
                file_path,
                repo_root=root,
                store=store,
                viewer=viewer,
                max_bytes=MAX_TODO_FILE_BYTES,
            )
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            raise
        except (OSError, cs.StorageError):
            continue
        if b"\x00" in raw_bytes[:4096]:
            continue
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            continue
        rel = file_path.relative_to(root).as_posix()
        for lineno, line in enumerate(text.splitlines(), 1):
            m = _TODO_COMMENT_RE.search(line)
            if not m:
                continue
            tag = m.group(1).upper()
            raw_body = m.group(2).strip()
            clean_text, was_redacted = _redact_xray_text(raw_body, repo_root=root)
            if not clean_text:
                continue
            items.append(
                {
                    "kind": tag,
                    "file": rel,
                    "line": lineno,
                    "text": clean_text,
                    "redacted": was_redacted,
                }
            )
            if len(items) >= MAX_TODO_ITEMS:
                return items, files_scanned
    return items, files_scanned


def _inspect_repo_docs_and_manifests(
    root: Path,
    *,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any]:
    cs = _storage_spi()
    docs_found: list[str] = []
    roadmap_items: list[dict[str, Any]] = []
    for rel in _DOC_CANDIDATES:
        p = root / rel
        if p.is_symlink() or not p.is_file():
            continue
        docs_found.append(rel)
        if rel in ("ROADMAP.md", "TODO.md") and len(roadmap_items) < MAX_TODO_ITEMS:
            try:
                txt = _spi_read_posix_text(p, repo_root=root, store=store, viewer=viewer, errors="replace")
            except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
                raise
            except (OSError, cs.StorageError):
                continue
            for lineno, line in enumerate(txt.splitlines(), 1):
                m = _ROADMAP_CHECKBOX_RE.match(line)
                if not m:
                    continue
                clean, was_redacted = _redact_xray_text(m.group(1), repo_root=root)
                if clean:
                    roadmap_items.append(
                        {
                            "kind": "ROADMAP",
                            "file": rel,
                            "line": lineno,
                            "text": clean,
                            "redacted": was_redacted,
                        }
                    )
                    if len(roadmap_items) >= MAX_TODO_ITEMS:
                        break

    manifests: list[str] = []
    stacks: list[str] = []
    project_name = root.name
    for rel, stack in _MANIFEST_STACK_MAP:
        p = root / rel
        if p.is_symlink() or not p.is_file():
            continue
        manifests.append(rel)
        if stack not in stacks:
            stacks.append(stack)
        if rel == "package.json":
            try:
                pkg = json.loads(_spi_read_posix_text(p, repo_root=root, store=store, viewer=viewer, errors="replace"))
                if isinstance(pkg, dict) and isinstance(pkg.get("name"), str) and pkg["name"].strip():
                    project_name = pkg["name"].strip()
            except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
                raise
            except (OSError, ValueError, cs.StorageError):
                pass
        elif rel == "pyproject.toml":
            try:
                py_txt = _spi_read_posix_text(p, repo_root=root, store=store, viewer=viewer, errors="replace")
                m = re.search(r'^\s*name\s*=\s*"([^"]+)"', py_txt, re.MULTILINE)
                if m and m.group(1).strip():
                    project_name = m.group(1).strip()
            except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
                raise
            except (OSError, cs.StorageError):
                pass

    return {
        "project_name": project_name,
        "docs_found": docs_found,
        "manifests": manifests,
        "stacks": stacks,
        "roadmap_items": roadmap_items,
    }


def _candidate_rule_paths(
    root: Path,
    detected_clients: list[dict[str, Any]],
    *,
    all_clients: bool = False,
) -> list[str]:
    """Return repo-relative rule paths to inspect/manage.

    By default (``all_clients=False``), only existing rule files are patched
    (falling back to ``AGENTS.md`` when none exist). When ``all_clients=True``,
    rule files are also created for every detected local IDE.
    """
    detected_ids = {str(c.get("client_id")) for c in detected_clients}
    targets: list[str] = []

    def _add(rel: str) -> None:
        if rel not in targets:
            targets.append(rel)

    if (root / "AGENTS.md").exists() or (root / "AGENTS.md").is_symlink():
        _add("AGENTS.md")
    if (root / "CLAUDE.md").exists() or (root / "CLAUDE.md").is_symlink() or (all_clients and "claude" in detected_ids):
        _add("CLAUDE.md")
    if (
        (root / "GEMINI.md").exists()
        or (root / "GEMINI.md").is_symlink()
        or (all_clients and "gemini-cli" in detected_ids)
    ):
        _add("GEMINI.md")
    if (
        (root / ".cursor" / "rules" / "cns.mdc").exists()
        or (root / ".cursor" / "rules" / "cns.mdc").is_symlink()
    ):
        _add(".cursor/rules/cns.mdc")
    elif (
        (root / ".cursor" / "rules" / "eos.mdc").exists()
        or (root / ".cursor" / "rules" / "eos.mdc").is_symlink()
    ):
        _add(".cursor/rules/eos.mdc")
    elif all_clients and "cursor" in detected_ids:
        _add(".cursor/rules/cns.mdc")
    if (root / ".clinerules").exists() or (root / ".clinerules").is_symlink() or (all_clients and "cline" in detected_ids):
        _add(".clinerules")
    if (
        (root / ".roo" / "rules" / "cns.md").exists()
        or (root / ".roo" / "rules" / "cns.md").is_symlink()
    ):
        _add(".roo/rules/cns.md")
    elif (
        (root / ".roo" / "rules" / "eos.md").exists()
        or (root / ".roo" / "rules" / "eos.md").is_symlink()
    ):
        _add(".roo/rules/eos.md")
    elif all_clients and "roo" in detected_ids:
        _add(".roo/rules/cns.md")
    if (root / "opencode.md").exists() or (root / "opencode.md").is_symlink() or (all_clients and "opencode" in detected_ids):
        _add("opencode.md")
    if (root / ".windsurfrules").exists() or (root / ".windsurfrules").is_symlink() or (all_clients and "windsurf" in detected_ids):
        _add(".windsurfrules")

    if not targets:
        _add("AGENTS.md")
    return targets


def _inspect_target_symlinks_and_markers(
    raw_root: Path,
    resolved_root: Path,
    rule_rels: list[str],
    *,
    store: Any = None,
    viewer: Any = None,
) -> tuple[bool, str, dict[str, str]]:
    """Return ``(target_is_symlink, combined_marker_state, per_file_states)`` strictly read-only."""
    cs = _storage_spi()
    if raw_root.is_symlink():
        return True, "absent", {}

    for fixed_rel in ("cns", "eos", "specs", ".gitignore"):
        if (resolved_root / fixed_rel).is_symlink():
            return True, "absent", {}

    per_file: dict[str, str] = {}
    has_malformed = False
    has_valid = False

    for rel in rule_rels:
        cur = resolved_root
        for part in Path(rel).parts:
            cur = cur / part
            if cur.is_symlink():
                return True, "absent", per_file
        p = resolved_root / rel
        if p.exists():
            if not p.is_file():
                continue
            try:
                if not p.resolve().is_relative_to(resolved_root):
                    return True, "absent", per_file
                txt = _spi_read_posix_text(p, repo_root=resolved_root, store=store, viewer=viewer, errors="replace")
            except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
                raise
            except (OSError, cs.StorageError):
                continue
            state = cns_clients.inspect_marker_state(txt)
            per_file[rel] = state
            if state == "malformed":
                has_malformed = True
            elif state == "valid":
                has_valid = True
        else:
            per_file[rel] = "absent"

    if has_malformed:
        return False, "malformed", per_file
    if has_valid:
        return False, "valid", per_file
    return False, "absent", per_file


def parse_repo_purposes(
    raw: str | Sequence[str] | None,
    *,
    allow_numbers: bool = False,
) -> list[str]:
    """Validate and canonicalize single or combined repository purpose presets."""
    if raw is None:
        raise ValueError(
            f"Empty purpose selection; expected one or more of {', '.join(VALID_REPO_PURPOSES)}, or 'all'."
        )
    raw_items: list[str]
    if isinstance(raw, str):
        raw_items = [tok for tok in re.split(r"[,\s]+", raw.strip()) if tok]
    elif isinstance(raw, Sequence):
        raw_items = []
        for entry in raw:
            if not isinstance(entry, str):
                raise ValueError(
                    f"Invalid purpose {entry!r}; expected one or more of {', '.join(VALID_REPO_PURPOSES)}, or 'all'."
                )
            raw_items.extend(tok for tok in re.split(r"[,\s]+", entry.strip()) if tok)
    else:
        raise ValueError(
            f"Invalid purpose {raw!r}; expected one or more of {', '.join(VALID_REPO_PURPOSES)}, or 'all'."
        )

    if not raw_items:
        raise ValueError(
            f"Empty purpose selection; expected one or more of {', '.join(VALID_REPO_PURPOSES)}, or 'all'."
        )

    selected: set[str] = set()
    for token in raw_items:
        norm = token.strip().lower()
        if not norm:
            continue
        if norm == "all":
            selected.update(VALID_REPO_PURPOSES)
        elif allow_numbers and norm in _PURPOSE_NUMBER_MAP:
            selected.add(_PURPOSE_NUMBER_MAP[norm])
        elif norm in VALID_REPO_PURPOSES:
            selected.add(norm)
        else:
            valid_hint = ", ".join(VALID_REPO_PURPOSES)
            raise ValueError(f"Unknown purpose {token!r}; expected one or more of {valid_hint}, or 'all'.")

    if not selected:
        raise ValueError(
            f"Empty purpose selection; expected one or more of {', '.join(VALID_REPO_PURPOSES)}, or 'all'."
        )
    return [p for p in VALID_REPO_PURPOSES if p in selected]


def _detect_repo_purpose_signals(
    repo_root: Path | str,
    xray: Mapping[str, Any] | None = None,
) -> tuple[list[str], dict[str, list[str]]]:
    """Inspect repo files and manifests to suggest matching SwarmCNS purposes."""
    root = Path(repo_root).expanduser().resolve()
    signals: dict[str, list[str]] = {p: [] for p in VALID_REPO_PURPOSES}

    def _add(purpose: str, marker: str) -> None:
        if marker not in signals[purpose]:
            signals[purpose].append(marker)

    if root.is_dir():
        # Lean signals
        for fname in ("lakefile.lean", "lakefile.toml", "lean-toolchain"):
            p = root / fname
            if p.is_file() and not p.is_symlink():
                _add("lean", fname)

        # Research signals
        exp_tsv = root / "experiments" / "results.tsv"
        if exp_tsv.is_file() and not exp_tsv.is_symlink():
            _add("research", "experiments/results.tsv")
        papers_dir = root / "papers"
        if papers_dir.is_dir() and not papers_dir.is_symlink():
            _add("research", "papers/")
        try:
            for entry in sorted(root.iterdir()):
                if entry.is_symlink():
                    continue
                low = entry.name.lower()
                if entry.is_file() and low.startswith("theory") and low.endswith(".md"):
                    _add("research", entry.name)
                elif entry.is_file() and low.endswith(".lean"):
                    _add("lean", entry.name)
        except OSError:
            pass

        # Ops signals
        for dname in ("crm", "ops", "runbooks"):
            d = root / dname
            if d.is_dir() and not d.is_symlink():
                _add("ops", f"{dname}/")

        # Coding signals
        src_dir = root / "src"
        if src_dir.is_dir() and not src_dir.is_symlink():
            _add("coding", "src/")
        manifest_list: list[str] = []
        if isinstance(xray, Mapping) and isinstance(xray.get("manifests"), Sequence):
            manifest_list = [str(m) for m in xray["manifests"] if m]
        if manifest_list:
            for m in manifest_list:
                _add("coding", m)
        else:
            for mname, _stack in _MANIFEST_STACK_MAP:
                mp = root / mname
                if mp.is_file() and not mp.is_symlink():
                    _add("coding", mname)

        # Bounded shallow walk for nested *.lean files if not yet detected
        if not signals["lean"]:
            dirs_visited = 0
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dirs_visited += 1
                if dirs_visited > _MAX_PURPOSE_DETECT_DIRS:
                    break
                cur = Path(dirpath)
                try:
                    depth = len(cur.relative_to(root).parts)
                except ValueError:
                    break
                if depth >= _MAX_PURPOSE_DETECT_DEPTH:
                    dirnames[:] = []
                else:
                    dirnames[:] = sorted(d for d in dirnames if d not in _SCAN_SKIP_DIRS)
                for fn in sorted(filenames):
                    if fn.endswith(".lean"):
                        cand = cur / fn
                        if not cand.is_symlink():
                            try:
                                _add("lean", cand.relative_to(root).as_posix())
                            except ValueError:
                                _add("lean", fn)
                            break
                if signals["lean"]:
                    break

    detected = [p for p in VALID_REPO_PURPOSES if signals[p]]
    if not detected:
        detected = ["coding"]
    active_signals = {p: vals for p, vals in signals.items() if vals}
    return detected, active_signals


def detect_repo_purposes(
    repo_root: Path | str,
    xray: Mapping[str, Any] | None = None,
) -> list[str]:
    """Auto-detect SwarmCNS purposes from Repo X-Ray and workspace signals (fallback ``['coding']``)."""
    detected, _signals = _detect_repo_purpose_signals(repo_root, xray=xray)
    return detected


def build_purpose_plan(
    purposes: Sequence[str] | str,
    *,
    profile: str = "light",
    scaffold_action_policy: bool = False,
) -> dict[str, Any]:
    """Compute declarative config settings implied by one or more SwarmCNS purposes."""
    eff_purposes = parse_repo_purposes(purposes, allow_numbers=False)
    clean_profile = "full" if str(profile or "light").strip().lower() == "full" else "light"

    modules: list[str] = []

    def _add_mod(name: str) -> None:
        if name not in modules:
            modules.append(name)

    if "coding" in eff_purposes:
        _add_mod("github_bridge")
        if clean_profile == "full":
            _add_mod("releases")
    if "lean" in eff_purposes:
        _add_mod("lean")
    if "research" in eff_purposes:
        _add_mod("theory")
        _add_mod("experiments")
    if "ops" in eff_purposes:
        _add_mod("ops")

    if "lean" in eff_purposes or "research" in eff_purposes:
        frontier_cfg: dict[str, Any] = {
            "mode": "problem_solving",
            "auto_show_mission_tab": True,
        }
    else:
        frontier_cfg = {
            "mode": "delivery",
            "auto_show_mission_tab": False,
        }

    review_cfg: dict[str, Any] | None = {"blind_mode": True} if "lean" in eff_purposes else None
    suggested_posture: str | None = "private_team" if "ops" in eff_purposes else None
    eff_scaffold_policy = bool(scaffold_action_policy and "ops" in eff_purposes)

    return {
        "purposes": eff_purposes,
        "modules": modules,
        "frontier": frontier_cfg,
        "review": review_cfg,
        "suggested_posture": suggested_posture,
        "scaffold_action_policy": eff_scaffold_policy,
    }


def _merge_enabled_modules(existing_modules: Any, add_modules: Sequence[str]) -> dict[str, Any]:
    """Merge ``add_modules`` into an existing ``modules:`` YAML value without dropping existing modules."""
    ordered: list[str] = []
    extra_keys: dict[str, Any] = {}

    def _push(name: str) -> None:
        clean = str(name or "").strip()
        if clean and clean not in ordered:
            ordered.append(clean)

    if isinstance(existing_modules, list):
        for item in existing_modules:
            _push(str(item))
    elif isinstance(existing_modules, Mapping):
        raw_enabled = existing_modules.get("enabled")
        if isinstance(raw_enabled, (list, tuple)):
            for item in raw_enabled:
                _push(str(item))
        for k, v in existing_modules.items():
            sk = str(k)
            if sk == "enabled":
                continue
            if isinstance(v, bool):
                if v:
                    _push(sk)
            else:
                extra_keys[sk] = v

    for mod in add_modules:
        _push(mod)

    merged: dict[str, Any] = {"enabled": ordered}
    merged.update(extra_keys)
    return merged


def _apply_purpose_to_repo_config(
    target_root: Path,
    purpose_plan: Mapping[str, Any],
    *,
    update_posture: str | None = None,
    scaffold_action_policy: bool = False,
) -> tuple[list[str], str | None]:
    """Idempotently merge a purpose plan into ``cns/cns_repo_config.yaml`` and optionally scaffold ``action_policy.yaml``."""
    runtime_rel = (
        "eos"
        if (
            (
                (target_root / "eos" / "epic.py").is_file()
                or (target_root / "eos" / "cns_repo_config.yaml").is_file()
                or (target_root / "eos" / "eos_repo_config.yaml").is_file()
            )
            and not (target_root / "cns").exists()
        )
        else "cns"
    )
    cfg_path = cns_config.resolve_repo_config_file(target_root)
    if cfg_path is None:
        cfg_path = target_root / runtime_rel / "cns_repo_config.yaml"
    if cfg_path.is_symlink():
        raise ValueError(f"Refusing symlinked config path: {cfg_path}")

    written: list[str] = []
    if cfg_path.is_file():
        raw_text = _spi_read_text(cfg_path, repo_root=target_root)
        parsed = cns_config.yaml_safe_load(raw_text)
        if parsed is None:
            loaded: dict[str, Any] = {}
        elif isinstance(parsed, dict):
            loaded = dict(parsed)
        else:
            raise ValueError(f"Config file is not a YAML mapping: {cfg_path}")

        updated = json.loads(json.dumps(loaded))
        updated["purposes"] = list(purpose_plan.get("purposes") or [])
        updated["modules"] = _merge_enabled_modules(updated.get("modules"), purpose_plan.get("modules") or [])

        existing_frontier = updated.get("frontier")
        merged_frontier = dict(existing_frontier) if isinstance(existing_frontier, Mapping) else {}
        for fk, fv in (purpose_plan.get("frontier") or {}).items():
            merged_frontier[fk] = fv
        updated["frontier"] = merged_frontier

        plan_review = purpose_plan.get("review")
        if isinstance(plan_review, Mapping) and plan_review:
            existing_review = updated.get("review")
            merged_review = dict(existing_review) if isinstance(existing_review, Mapping) else {}
            for rk, rv in plan_review.items():
                merged_review[rk] = rv
            updated["review"] = merged_review

        if update_posture is not None:
            existing_privacy = updated.get("privacy")
            merged_privacy = dict(existing_privacy) if isinstance(existing_privacy, Mapping) else {}
            merged_privacy["repo_posture"] = update_posture
            updated["privacy"] = merged_privacy

        rendered = _quote_min_cns_version_yaml(yaml.safe_dump(updated, sort_keys=False, allow_unicode=True))
        if rendered != raw_text:
            _spi_write_text(cfg_path, rendered, repo_root=target_root)
            try:
                written.append(cfg_path.relative_to(target_root).as_posix())
            except ValueError:
                written.append(f"{runtime_rel}/{cfg_path.name}")

    action_policy_written: str | None = None
    if scaffold_action_policy and "ops" in (purpose_plan.get("purposes") or ()):
        policy_dir = target_root / runtime_rel
        policy_path = policy_dir / "action_policy.yaml"
        legacy_policy = target_root / "eos" / "action_policy.yaml"
        if policy_path.is_symlink():
            raise ValueError(f"Refusing symlinked action policy path: {policy_path}")
        if not policy_path.exists() and not (runtime_rel == "cns" and legacy_policy.exists()):
            policy_dir.mkdir(parents=True, exist_ok=True)
            _spi_write_text(policy_path, STARTER_OPS_ACTION_POLICY_YAML, repo_root=target_root)
            action_policy_written = f"{runtime_rel}/action_policy.yaml"
            written.append(action_policy_written)

    return written, action_policy_written


def _resolve_privacy_ledger_overrides(home_dir: Path | str | None) -> tuple[Path | None, Path | None]:
    if (
        home_dir is not None
        and not cns_config.get_env("CNS_HOME", "EOS_HOME")
        and not cns_config.get_env("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME")
    ):
        resolved_h = Path(home_dir).expanduser().resolve()
        mg_home = resolved_h / ".cns"
        eos_home = resolved_h / ".eos"
        eff_home_dir = eos_home if (not mg_home.exists() and eos_home.exists()) else mg_home
        return eff_home_dir / "repo_privacy_ledger.json", eff_home_dir / "privacy_exceptions.json"
    return None, None


def _has_existing_posture_pin_or_config(
    resolved_root: Path,
    posture_info: Mapping[str, Any],
    *,
    ledger_path: Path | None = None,
) -> bool:
    src = str(posture_info.get("source") or "").strip().lower()
    if src and src not in ("inferred", "inferred_remote", "inferred_local"):
        return True
    try:
        pin_chk = cns_privacy.verify_repo_privacy_pin(resolved_root, ledger_path=ledger_path)
    except (cns_privacy.PrivacyPolicyError, OSError, PermissionError, ValueError):
        # Fail closed: never override posture with a preset default when pin state cannot be verified.
        return True
    return bool(pin_chk.get("pinned"))


def _format_purpose_wizard_prompt(detected_purposes: Sequence[str]) -> str:
    default_label = ",".join(detected_purposes)
    lines = ["Repository purpose setup (combine with commas, e.g. 1,3 or coding,research or all):"]
    for idx, pid in enumerate(VALID_REPO_PURPOSES, 1):
        meta = REPO_PURPOSE_CATALOG[pid]
        lines.append(f"  {idx}={pid:<8} — {meta['label']}")
    lines.append(f"Select purpose(s) [1-4/names/all, Enter={default_label}]: ")
    return "\n".join(lines)


def _prompt_for_purposes(
    prompt_reader: Callable[[str], str],
    detected_purposes: Sequence[str],
    *,
    max_attempts: int = 3,
) -> tuple[list[str] | None, bool, str | None]:
    """Prompt interactively for one or more purposes.

    Returns ``(purposes, answered, error_message)``.
    ``answered=False`` indicates EOF/StopIteration before an answer was given.
    """
    prompt = _format_purpose_wizard_prompt(detected_purposes)
    last_err: str | None = None
    for _ in range(max_attempts):
        try:
            raw_ans = prompt_reader(prompt)
        except (EOFError, StopIteration):
            return list(detected_purposes), False, None
        cleaned = str(raw_ans or "").strip()
        if not cleaned:
            return list(detected_purposes), True, None
        try:
            parsed = parse_repo_purposes(cleaned, allow_numbers=True)
            return parsed, True, None
        except ValueError as exc:
            last_err = str(exc)
    return None, True, last_err or "Invalid purpose selection."


def _prompt_ops_action_policy(prompt_reader: Callable[[str], str]) -> bool:
    """Ask interactively whether to scaffold starter ``cns/action_policy.yaml`` for ``ops`` repos."""
    try:
        ans = prompt_reader(
            "Scaffold starter default-deny `cns/action_policy.yaml` for ops guardrails? [y/N]: "
        )
    except (EOFError, StopIteration):
        return False
    return str(ans or "").strip().lower() in ("y", "yes")


def xray_repo(
    repo_root: Path | str,
    *,
    scan_todos: bool = False,
    home_dir: Path | str | None = None,
    all_clients: bool = False,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any]:
    """Perform a strictly read-only 10-second Repo X-Ray over ``repo_root``."""
    raw_root = Path(repo_root).expanduser()
    resolved_root = raw_root.resolve()
    cs = _storage_spi()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(resolved_root).get_provider()

    if not _store_is_posix(eff_store, resolved_root):
        git_info: dict[str, Any] = {
            "is_git": False,
            "is_worktree": False,
            "toplevel": None,
            "branch": None,
        }
    else:
        git_info = _inspect_git_repo(resolved_root) if resolved_root.is_dir() else {
            "is_git": False,
            "is_worktree": False,
            "toplevel": None,
            "branch": None,
        }
    clients = cns_clients.detect_installed_clients(resolved_root, home_dir=home_dir)
    rule_targets = _candidate_rule_paths(resolved_root, clients, all_clients=all_clients)
    is_sym, marker_state, marker_states = _inspect_target_symlinks_and_markers(
        raw_root,
        resolved_root,
        rule_targets,
        store=eff_store,
        viewer=viewer,
    )
    docs_info = _inspect_repo_docs_and_manifests(resolved_root, store=eff_store, viewer=viewer) if resolved_root.is_dir() else {
        "project_name": resolved_root.name,
        "docs_found": [],
        "manifests": [],
        "stacks": [],
        "roadmap_items": [],
    }
    lint_report = (
        cns_rules_lint.lint_repo_rules(resolved_root, include_global=False)
        if resolved_root.is_dir()
        else {"ok": True, "strict_ok": True, "counts": {"errors": 0, "warnings": 0, "info": 0}, "findings": []}
    )

    if scan_todos and resolved_root.is_dir():
        todos, files_scanned = _scan_source_todos(
            resolved_root,
            is_git=bool(git_info["is_git"]),
            store=eff_store,
            viewer=viewer,
        )
    else:
        todos, files_scanned = [], 0

    existing_epics: list[str] = []
    specs_dir = resolved_root / "specs"
    if specs_dir.is_dir() and not specs_dir.is_symlink():
        for child in sorted(specs_dir.iterdir()):
            if child.is_dir() and not child.is_symlink() and cns_config.has_epic_meta_dir(child):
                existing_epics.append(child.relative_to(resolved_root).as_posix())

    try:
        posture_info = cns_privacy.resolve_repo_posture(resolved_root)
    except cns_privacy.PrivacyPolicyError:
        has_rem = cns_privacy._detect_git_remote_offline(resolved_root)
        inferred = "private_may_publish" if has_rem else "local_only"
        posture_info = {
            "posture": inferred,
            "source": "inferred_remote" if has_rem else "inferred_local",
            "has_remote": has_rem,
            "oss_signals": cns_privacy._detect_oss_signals(resolved_root),
            "inferred_default": inferred,
        }

    detected_purposes, purpose_signals = _detect_repo_purpose_signals(resolved_root, xray={"manifests": docs_info["manifests"]})

    return {
        "repo_root": str(resolved_root),
        "project_name": docs_info["project_name"],
        "is_git": bool(git_info["is_git"]),
        "is_worktree": bool(git_info["is_worktree"]),
        "branch": git_info["branch"],
        "target_is_symlink": is_sym,
        "marker_state": marker_state,
        "marker_states": marker_states,
        "rule_targets": rule_targets,
        "detected_clients": clients,
        "docs_found": docs_info["docs_found"],
        "manifests": docs_info["manifests"],
        "stacks": docs_info["stacks"],
        "detected_purposes": detected_purposes,
        "purpose_signals": purpose_signals,
        "profiler_hints": build_profiler_hints(docs_info["stacks"], manifests=docs_info["manifests"]),
        "roadmap_items": docs_info["roadmap_items"],
        "todo_scan_enabled": bool(scan_todos),
        "todo_files_scanned": files_scanned,
        "todos": todos,
        "existing_epics": existing_epics,
        "has_cns_config": cns_config.resolve_repo_config_file(resolved_root) is not None,
        "runtime_mode": cns_config.get_repo_runtime_mode(resolved_root),
        "has_eos_dir": (resolved_root / "cns" / "epic.py").is_file() or (resolved_root / "eos" / "epic.py").is_file(),
        "posture_info": posture_info,
        "rule_lint": {
            "ok": bool(lint_report.get("ok")),
            "strict_ok": bool(lint_report.get("strict_ok")),
            "counts": dict(lint_report.get("counts") or {}),
            "findings": list(lint_report.get("findings") or []),
        },
    }


def build_rule_file_content(
    rel_path: str,
    existing_text: str,
    *,
    vendored: bool = False,
) -> str:
    """Build updated rule file text in memory and pre-flight validate with ``cns_rules_lint``."""
    raw_block = CNS_INIT_RULE_BLOCK_BODY_VENDORED if vendored else CNS_INIT_RULE_BLOCK_BODY
    block_body = raw_block.strip("\n")
    if len(block_body) >= MAX_INIT_RULE_BLOCK_CHARS:
        raise ValueError(
            f"SwarmCNS pointer block length ({len(block_body)}) exceeds {MAX_INIT_RULE_BLOCK_CHARS} chars"
        )

    block_lint = cns_rules_lint.lint_rule_text(
        cns_clients.apply_marker_rule("", block_body),
        display_path=rel_path,
    )
    if not block_lint["strict_ok"]:
        raise ValueError(f"Generated SwarmCNS rule snippet failed lint pre-flight: {block_lint['findings']}")

    if rel_path in (".cursor/rules/cns.mdc", ".cursor/rules/eos.mdc") and not existing_text.strip():
        candidate = _CURSOR_RULE_FRONTMATTER + cns_clients.apply_marker_rule("", block_body)
    else:
        candidate = cns_clients.apply_marker_rule(existing_text, block_body)

    full_lint = cns_rules_lint.lint_rule_text(candidate, display_path=rel_path)
    if not full_lint["ok"]:
        raise ValueError(
            f"Rule file {rel_path} failed in-memory cns_rules_lint pre-flight: {full_lint['findings']}"
        )
    return candidate


def _quote_min_cns_version_yaml(yaml_text: str) -> str:
    """Ensure ``min_cns_version`` is double-quoted in serialized YAML."""
    return re.sub(
        r"^(min_cns_version:\s*)(?!['\"])(\S.*)$",
        r'\1"\2"',
        yaml_text,
        flags=re.MULTILINE,
    )


def _build_repo_config_yaml(
    repo_root: Path,
    *,
    tool_path: str,
    cross_model: bool,
    push_policy: str = "no_push",
    repo_posture: str = "private_may_publish",
    profile: str = "light",
    runtime: str = "cli",
    auto_sync: bool = True,
    min_cns_version: str = "2.8.0",
) -> str:
    safe_tool_path = validate_tool_path(tool_path)
    raw_name = repo_root.name or "project"
    repo_id = re.sub(r"[^A-Za-z0-9._-]+", "-", raw_name).strip("-") or "project"
    clean_profile = "full" if str(profile or "").strip().lower() == "full" else "light"
    clean_runtime = "vendored" if str(runtime or "").strip().lower() == "vendored" else "cli"
    eff_cm = True if (clean_profile == "full" and cross_model is not False) else bool(cross_model)

    skeptic_cfg: dict[str, Any]
    if eff_cm:
        skeptic_cfg = {
            "auto_on_done": True,
            "require_different_agent": True,
            "require_different_model_family": True,
        }
    else:
        skeptic_cfg = {
            "require_different_model_family": False,
        }

    if clean_runtime == "cli":
        cfg_obj: dict[str, Any] = {
            "repo_id": repo_id,
            "runtime": "cli",
            "min_cns_version": str(min_cns_version),
            "adoption": {"profile": clean_profile},
            "push_policy": push_policy,
            "privacy": {"repo_posture": repo_posture},
            "preflight": {"mode": "light", "block_on": "hard_only"},
            "worktree": {"enabled": clean_profile == "full"},
            "brief": {"footer_template": "portable"},
            "tool_path": safe_tool_path,
            "sync": {
                "auto_refs": bool(auto_sync),
                "remote": "origin",
                "timeout_seconds": 8,
                "read_only_fallback": True,
            },
            "skeptic": skeptic_cfg,
        }
        if clean_profile == "full":
            cfg_obj["validate"] = {"worktree_check": True}
        return _quote_min_cns_version_yaml(yaml.safe_dump(cfg_obj, sort_keys=False, allow_unicode=True))

    cfg_obj = {
        "repo_id": repo_id,
        "runtime": "vendored",
        "approval_authority": "Project Owner",
        "adoption": {"profile": clean_profile},
        "epic_id": {
            "pattern": r"^EPIC_(?P<num>\d+)_(?P<suffix>[A-Z0-9]{3})$",
            "allow_lowercase_folder": False,
            "logical_id_map": {},
        },
        "push_policy": push_policy,
        "privacy": {
            "repo_posture": repo_posture,
        },
        "preflight": {"mode": "light", "block_on": "hard_only"},
        "worktree": {"enabled": clean_profile == "full"},
        "validate": {"worktree_check": clean_profile == "full", "plugins": ["optional_audit", "paper_changes"]},
        "render": {"plugins": ["optional_audit", "paper_changes"]},
        "brief": {"footer_template": "portable"},
        "tool_path": safe_tool_path,
        "skeptic": skeptic_cfg,
    }
    return yaml.safe_dump(cfg_obj, sort_keys=False, allow_unicode=True)


def _is_excluded_from_manifest(rel_posix: str) -> bool:
    parts = Path(rel_posix).parts
    if "__pycache__" in parts:
        return True
    if rel_posix == MANIFEST_FILENAME or rel_posix in PRESERVED_ON_UPGRADE:
        return True
    if parts and parts[0] == "footers":
        return True
    return False


def _atomic_copy_bytes(
    dest: Path,
    data: bytes,
    *,
    repo_root: Path | None = None,
    store: Any = None,
) -> None:
    cs = _storage_spi()
    if _store_is_posix(store, repo_root):
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and not dest.is_symlink():
            try:
                os.chmod(dest, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
            except OSError:
                pass
    _spi_write_bytes(
        dest,
        data,
        repo_root=repo_root,
        store=store,
        scope_id=cs.SCOPE_PUBLIC,
        mode=0o644,
    )


_THIN_RUNTIME_LINE_RE = re.compile(
    r"^(\s*runtime\s*:\s*)['\"]?(?:cli|thin)['\"]?([ \t]*(?:#[^\r\n]*)?)$",
    re.MULTILINE | re.IGNORECASE,
)
_CLI_TOOL_PATH_LINE_RE = re.compile(
    r"^(\s*tool_path\s*:\s*)['\"]?(?:cns|swarmcns|~/\.cns/bin/cns|~/\.eos/bin/eos)['\"]?([ \t]*(?:#[^\r\n]*)?)$",
    re.MULTILINE,
)


def upgrade_thin_repo_config_to_vendored(
    cfg_text: str,
    *,
    vendored_tool_path: str = "cns/epic.py",
) -> str:
    """Rewrite an existing Thin-Repo YAML config (`runtime: cli`) in place to `runtime: vendored`."""
    has_thin_runtime = bool(_THIN_RUNTIME_LINE_RE.search(cfg_text))
    has_any_runtime = bool(re.search(r"^\s*runtime\s*:", cfg_text, flags=re.MULTILINE | re.IGNORECASE))
    if not has_thin_runtime and has_any_runtime:
        return cfg_text
    updated = _THIN_RUNTIME_LINE_RE.sub(r"\1vendored\2", cfg_text)
    updated = _CLI_TOOL_PATH_LINE_RE.sub(
        lambda m: f"{m.group(1)}{vendored_tool_path}{m.group(2)}",
        updated,
    )
    return updated


def _copy_framework_into_repo(
    target_root: Path,
    *,
    tool_path: str,
    cross_model: bool,
    push_policy: str = "no_push",
    repo_posture: str = "private_may_publish",
    profile: str = "light",
) -> list[str]:
    """Atomically copy SwarmCNS framework files into ``target_root/cns/`` (or existing legacy ``eos/``) and write ``CNS_MANIFEST.json``."""
    fw_dir = resolve_framework_dir()
    instr_dir = resolve_instructions_dir(fw_dir)
    runtime_rel = (
        "eos"
        if (
            (
                (target_root / "eos" / "epic.py").is_file()
                or (target_root / "eos" / "cns_repo_config.yaml").is_file()
                or (target_root / "eos" / "eos_repo_config.yaml").is_file()
            )
            and not (target_root / "cns").exists()
        )
        else "cns"
    )
    eff_tool_path = "eos/epic.py" if (runtime_rel == "eos" and tool_path == "cns/epic.py") else tool_path
    target_cns = target_root / runtime_rel
    if target_cns.is_symlink():
        raise ValueError(f"Refusing symlinked {runtime_rel}/ directory: {target_cns}")
    target_cns.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    file_sha256: dict[str, str] = {}

    for src in sorted(fw_dir.rglob("*")):
        rel = src.relative_to(fw_dir)
        rel_posix = rel.as_posix()
        if (
            "__pycache__" in src.parts
            or (rel.parts and rel.parts[0] in _SKIP_COPY_TOP_DIRS)
            or src.is_symlink()
            or src.suffix in (".pyc", ".pyo")
            or src.name in _SKIP_COPY_FILENAMES
            or src.name.startswith("._")
            or (instr_dir is not None and rel_posix in ("CNS_AGENT_RULES.md", "EPIC_DEVELOPMENT_DISCIPLINE.md"))
        ):
            continue
        dest = target_cns / rel
        if src.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        if not src.is_file():
            continue
        if dest.is_symlink():
            raise ValueError(f"Refusing symlinked framework destination: {dest}")
        data = _spi_read_bytes(src, repo_root=fw_dir)
        _atomic_copy_bytes(dest, data, repo_root=target_root)
        written.append(f"{runtime_rel}/{rel_posix}")
        if not _is_excluded_from_manifest(rel_posix):
            file_sha256[rel_posix] = hashlib.sha256(data).hexdigest()

    if instr_dir is not None:
        for extra_name in ("CNS_AGENT_RULES.md", "EPIC_DEVELOPMENT_DISCIPLINE.md"):
            extra_src = instr_dir / extra_name
            if extra_src.is_file() and not extra_src.is_symlink():
                dest = target_cns / extra_name
                if dest.is_symlink():
                    raise ValueError(f"Refusing symlinked instruction destination: {dest}")
                data = _spi_read_bytes(extra_src, repo_root=instr_dir)
                _atomic_copy_bytes(dest, data, repo_root=target_root)
                written.append(f"{runtime_rel}/{extra_name}")
                file_sha256[extra_name] = hashlib.sha256(data).hexdigest()

        agents_ex = instr_dir / "AGENTS.example.md"
        if agents_ex.is_file() and not agents_ex.is_symlink():
            guide_name = "AGENTS.eos.example.md" if (runtime_rel == "eos" and (target_root / "AGENTS.eos.example.md").exists()) else "AGENTS.cns.example.md"
            guide_dest = target_root / guide_name
            if not guide_dest.exists() and not guide_dest.is_symlink():
                guide_text = _spi_read_text(agents_ex, repo_root=instr_dir).replace("framework/", f"{runtime_rel}/")
                _spi_write_text(guide_dest, guide_text, repo_root=target_root)
                written.append(guide_name)

    cfg_dest = target_cns / "cns_repo_config.yaml"
    legacy_cfg = target_cns / "eos_repo_config.yaml"
    if cfg_dest.is_symlink() or legacy_cfg.is_symlink():
        raise ValueError(f"Refusing symlinked config destination: {cfg_dest}")
    if not cfg_dest.exists() and not legacy_cfg.exists():
        cfg_text = _build_repo_config_yaml(
            target_root,
            tool_path=eff_tool_path,
            cross_model=cross_model,
            push_policy=push_policy,
            repo_posture=repo_posture,
            profile=profile,
            runtime="vendored",
        )
        _spi_write_text(cfg_dest, cfg_text, repo_root=target_root)
        written.append(f"{runtime_rel}/cns_repo_config.yaml")
    else:
        existing_cfg = cfg_dest if cfg_dest.is_file() else legacy_cfg
        if existing_cfg.is_file():
            orig_cfg_text = _spi_read_text(existing_cfg, repo_root=target_root)
            upgraded_cfg_text = upgrade_thin_repo_config_to_vendored(
                orig_cfg_text,
                vendored_tool_path=eff_tool_path,
            )
            if upgraded_cfg_text != orig_cfg_text:
                _spi_write_text(existing_cfg, upgraded_cfg_text, repo_root=target_root)
                written.append(f"{runtime_rel}/{existing_cfg.name}")

    manifest_payload = {
        "schema_version": 1,
        "cns_version": CNS_VERSION,
        "installed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "upstream_repo": DEFAULT_UPSTREAM_REPO,
        "file_sha256": file_sha256,
    }
    manifest_dest = target_cns / MANIFEST_FILENAME
    _spi_write_text(
        manifest_dest,
        json.dumps(manifest_payload, indent=2) + "\n",
        repo_root=target_root,
    )
    written.append(f"{runtime_rel}/{MANIFEST_FILENAME}")
    return written


def _write_thin_repo_config(
    target_root: Path,
    *,
    tool_path: str,
    cross_model: bool,
    push_policy: str = "no_push",
    repo_posture: str = "private_may_publish",
    profile: str = "light",
    auto_sync: bool = True,
) -> list[str]:
    """Write strictly declarative ``cns/cns_repo_config.yaml`` (zero .py, zero CNS_MANIFEST.json)."""
    runtime_rel = (
        "eos"
        if ((target_root / "eos" / "cns_repo_config.yaml").is_file() and not (target_root / "cns").exists())
        else "cns"
    )
    target_cns = target_root / runtime_rel
    if target_cns.is_symlink():
        raise ValueError(f"Refusing symlinked {runtime_rel}/ directory: {target_cns}")
    target_cns.mkdir(parents=True, exist_ok=True)
    cfg_dest = target_cns / "cns_repo_config.yaml"
    legacy_cfg = target_cns / "eos_repo_config.yaml"
    if cfg_dest.is_symlink():
        raise ValueError(f"Refusing symlinked config destination: {cfg_dest}")
    if cfg_dest.exists() or legacy_cfg.exists():
        return []
    cfg_text = _build_repo_config_yaml(
        target_root,
        tool_path=tool_path,
        cross_model=cross_model,
        push_policy=push_policy,
        repo_posture=repo_posture,
        profile=profile,
        runtime="cli",
        auto_sync=auto_sync,
    )
    _spi_write_text(cfg_dest, cfg_text, repo_root=target_root)
    return [f"{runtime_rel}/cns_repo_config.yaml"]


def _ensure_gitignore_entries(
    target_root: Path,
    *,
    thin: bool = False,
    store: Any = None,
    viewer: Any = None,
) -> bool:
    gi_path = target_root / ".gitignore"
    if gi_path.is_symlink():
        raise ValueError(f"Refusing symlinked .gitignore: {gi_path}")
    existing = _spi_read_text(gi_path, repo_root=target_root, store=store, viewer=viewer) if gi_path.is_file() else ""
    existing_lines = {line.strip() for line in existing.splitlines() if line.strip()}
    required = THIN_GITIGNORE_ENTRIES if thin else REQUIRED_GITIGNORE_ENTRIES
    missing = [entry for entry in required if entry not in existing_lines]
    if not missing:
        return False
    prefix = existing
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    if prefix and not prefix.endswith("\n\n"):
        prefix += "\n"
    addition = "# SwarmCNS local runtime & private artifacts\n" + "\n".join(missing) + "\n"
    _spi_write_text(gi_path, prefix + addition, repo_root=target_root, store=store)
    return True


def _write_home_doc_only(target_root: Path, xray: dict[str, Any]) -> tuple[str | None, list[str]]:
    """Write minimal ``specs/CNS_HOME.md`` for Thin Repos without scaffolding a starter epic."""
    specs_dir = target_root / "specs"
    if specs_dir.is_symlink():
        raise ValueError(f"Refusing symlinked specs/ directory: {specs_dir}")
    specs_dir.mkdir(parents=True, exist_ok=True)
    home_path = specs_dir / "CNS_HOME.md"
    legacy_home_path = specs_dir / "EOS_HOME.md"
    if home_path.is_symlink():
        raise ValueError(f"Refusing symlinked {home_path}")
    existing_epics = xray.get("existing_epics") or []
    first_epic = str(existing_epics[0]) if existing_epics else None
    if home_path.exists() or legacy_home_path.exists():
        return first_epic, []
    if first_epic:
        content = (
            "# SwarmCNS Home\n\n"
            f"- **Active Epic:** `{first_epic}`\n"
            "- **CLI:** `cns` (configured in `cns/cns_repo_config.yaml`, `runtime: cli`)\n"
            "- **Dashboard:** `cns ui --port 8765`\n"
        )
    else:
        content = (
            "# SwarmCNS Home\n\n"
            "Short entrypoint for humans and AI agents. Rehydrate from here and any active epic's `_cns/STATE.md`.\n\n"
            "- **CLI:** `cns` (configured in `cns/cns_repo_config.yaml`, `runtime: cli`)\n"
            "- **Dashboard:** `cns ui --port 8765`\n"
            "- **Start an epic:** `cns init-epic --epic specs/EPIC_001_<XXX> --id EPIC_001_<XXX> --title \"<Title>\"`\n"
            "- **Team join:** `cns join` (read-only/local-only until you opt in)\n"
        )
    _spi_write_text(home_path, content, repo_root=target_root)
    return first_epic, ["specs/CNS_HOME.md"]


def _scaffold_starter_epic(target_root: Path, xray: dict[str, Any]) -> dict[str, Any]:
    """Create ``specs/CNS_HOME.md`` and an initial onboarding epic when none exist yet."""
    import epic as epic_mod

    specs_dir = target_root / "specs"
    if specs_dir.is_symlink():
        raise ValueError(f"Refusing symlinked specs/ directory: {specs_dir}")
    specs_dir.mkdir(parents=True, exist_ok=True)

    home_path = specs_dir / "CNS_HOME.md"
    legacy_home_path = specs_dir / "EOS_HOME.md"
    if home_path.is_symlink():
        raise ValueError(f"Refusing symlinked {home_path}")

    if xray.get("existing_epics"):
        first_epic = str(xray["existing_epics"][0])
        if not home_path.exists() and not legacy_home_path.exists():
            _spi_write_text(
                home_path,
                "# SwarmCNS Home\n\n"
                f"- **Active Epic:** `{first_epic}`\n"
                "- **Dashboard:** `python3 cns/epic.py site serve --writable --port 8765`\n",
                repo_root=target_root,
            )
        return {"created": False, "epic_dir": first_epic, "cards": []}

    raw_candidates: list[dict[str, Any]] = []
    if xray.get("todo_scan_enabled"):
        raw_candidates.extend(xray.get("todos") or [])
    raw_candidates.extend(xray.get("roadmap_items") or [])

    policy = cns_privacy.load_privacy_policy(target_root)
    safe_items: list[dict[str, Any]] = []
    for item in raw_candidates[:8]:
        tags = ["onboarding", "xray", str(item.get("kind") or "todo").lower()]
        matches_priv = cns_privacy.card_matches_private_policy(
            visibility="public",
            tags=tags,
            policy=policy,
            repo_root=target_root,
        )
        gate = cns_privacy.evaluate_card_privacy_gate(
            matches_private_policy=matches_priv,
            target_is_private_stream=False,
            target_is_gitignored=False,
            is_staged_or_tracked=False,
            auto_redirect_enabled=False,
        )
        if gate != "allow_tracked":
            continue
        safe_items.append(item)

    starter_id = "EPIC_001_XRY" if safe_items else "EPIC_000_CNS"
    starter_dir = specs_dir / starter_id
    if starter_dir.exists() or starter_dir.is_symlink():
        return {"created": False, "epic_dir": f"specs/{starter_id}", "cards": []}

    epic_title = (
        f"{xray.get('project_name') or target_root.name} — Initial SwarmCNS Onboarding & X-Ray"
        if safe_items
        else "SwarmCNS Setup & Onboarding"
    )
    epic_mod.init_epic(
        starter_dir,
        starter_id,
        epic_title,
        light=False,
        scope="Starter onboarding epic generated by `cns init`.",
    )
    ep = epic_mod.load_epic(starter_dir)
    created_cards: list[str] = []

    if safe_items:
        for idx, item in enumerate(safe_items[:5], 1):
            cid = f"S1-{idx:02d}"
            title_clean, _ = _redact_xray_text(str(item.get("text") or "Follow up item"), repo_root=target_root)
            src_ref = f"{item.get('file', 'repo')}:{item.get('line', 1)}"
            epic_mod.new_card(
                ep,
                cid,
                title_clean or f"Follow up {src_ref}",
                "S1",
                depends_on=[],
                decisions=[],
                spec=[],
                evidence=[str(item.get("file") or "README.md")],
                scope=f"Discovered via `cns init` X-Ray at `{src_ref}`: {title_clean}",
                status="todo",
                tags=["onboarding", "xray"],
            )
            created_cards.append(cid)
    else:
        epic_mod.new_card(
            ep,
            "S1-01",
            "Review cns/cns_repo_config.yaml and agent rule wiring",
            "S1",
            depends_on=[],
            decisions=[],
            spec=[],
            evidence=["cns/cns_repo_config.yaml"],
            scope="Verify repo_id, push_policy, skeptic settings, and rule markers.",
            status="todo",
            tags=["cns", "onboarding"],
        )
        epic_mod.new_card(
            ep,
            "S1-02",
            "Start your first feature or bugfix epic",
            "S1",
            depends_on=["S1-01"],
            decisions=[],
            spec=[],
            evidence=["specs/CNS_HOME.md"],
            scope="Create specs/EPIC_001_<XXX> via `python3 cns/epic.py init --id EPIC_001_<XXX> --title ...`.",
            status="todo",
            tags=["cns", "onboarding"],
        )
        created_cards = ["S1-01", "S1-02"]

    epic_mod.render_epic(ep)
    epic_mod.update_state(ep)

    if not home_path.exists() and not legacy_home_path.exists():
        _spi_write_text(
            home_path,
            "# SwarmCNS Home\n\n"
            "Short entrypoint for humans and AI agents. Rehydrate from here and the active epic's `_cns/STATE.md`.\n\n"
            "## Active Epic\n\n"
            f"- **Epic:** `specs/{starter_id}` — {epic_title}\n"
            f"- **Next authorized action:** Claim `{created_cards[0]}` via `python3 cns/epic.py claim {created_cards[0]} --agent <you> --epic specs/{starter_id}`.\n"
            "- **Dashboard:** `python3 cns/epic.py site serve --writable --port 8765`\n",
            repo_root=target_root,
        )

    return {"created": True, "epic_dir": f"specs/{starter_id}", "cards": created_cards}


def _verify_repo_after_apply(target_root: Path, starter_epic_rel: str | None) -> dict[str, Any]:
    import epic as epic_mod

    lint_rep = cns_rules_lint.lint_repo_rules(target_root, include_global=False)
    val_ok = True
    val_errors: list[str] = []
    if starter_epic_rel:
        ep_dir = target_root / starter_epic_rel
        if (cns_config.resolve_epic_meta_dir(ep_dir) / "EPIC.md").is_file():
            ep = epic_mod.load_epic(ep_dir)
            chk_rc, _chk_lines = epic_mod.run_checkpoint(ep)
            rep = epic_mod.validate(ep, strict=True)
            val_ok = bool(rep.ok and chk_rc == 0)
            val_errors = list(rep.errors)
    return {
        "lint_ok": bool(lint_rep.get("ok")),
        "lint_strict_ok": bool(lint_rep.get("strict_ok")),
        "lint_findings": list(lint_rep.get("findings") or []),
        "validate_ok": val_ok,
        "validate_errors": val_errors,
    }


def _plan_apply_actions(
    target_root: Path,
    xray: dict[str, Any],
    *,
    vendor: bool = False,
    with_starter: bool = False,
    purpose_plan: Mapping[str, Any] | None = None,
) -> list[str]:
    runtime_rel = "eos" if ((target_root / "eos" / "epic.py").is_file() and not (target_root / "cns").exists()) else "cns"
    if vendor:
        planned = [f"{runtime_rel}/ (SwarmCNS framework runtime + CNS_MANIFEST.json)", f"{runtime_rel}/cns_repo_config.yaml", ".gitignore"]
    else:
        planned = [f"{runtime_rel}/cns_repo_config.yaml", ".gitignore"]
    if isinstance(purpose_plan, Mapping) and purpose_plan.get("scaffold_action_policy"):
        policy_path = target_root / runtime_rel / "action_policy.yaml"
        if not policy_path.exists():
            planned.append(f"{runtime_rel}/action_policy.yaml")
    for rel in xray.get("rule_targets") or ["AGENTS.md"]:
        planned.append(f"{rel} (wrapped in {cns_clients.CNS_MARKER_START} ... {cns_clients.CNS_MARKER_END})")
    planned.append("specs/CNS_HOME.md")
    if with_starter and not xray.get("existing_epics"):
        starter_id = "EPIC_001_XRY" if (xray.get("todo_scan_enabled") and xray.get("todos")) or xray.get("roadmap_items") else "EPIC_000_CNS"
        planned.append(f"specs/{starter_id}/")
    return planned


def _uninstall_repo_eos(target_root: Path, xray: dict[str, Any]) -> dict[str, Any]:
    """Reversibly strip SwarmCNS marker blocks and remove installed runtime/config files without touching user prose or specs."""
    removed_files: list[str] = []
    updated_files: list[str] = []

    dedicated_rules = (".cursor/rules/cns.mdc", ".cursor/rules/eos.mdc", ".roo/rules/cns.md", ".roo/rules/eos.md")
    for rel in xray.get("rule_targets") or []:
        p = target_root / rel
        if not p.is_file() or p.is_symlink():
            continue
        orig = _spi_read_text(p, repo_root=target_root)
        state = cns_clients.inspect_marker_state(orig)
        if state == "malformed":
            raise cns_clients.MarkerRuleError(f"Malformed SwarmCNS markers in {rel}; aborting uninstall.")
        if state == "absent":
            continue
        stripped = cns_clients.remove_marker_rule(orig)
        is_dedicated_empty = (
            rel in dedicated_rules
            and (not stripped.strip() or stripped.strip() == _CURSOR_RULE_FRONTMATTER.strip())
        )
        if stripped == "" or is_dedicated_empty:
            _spi_remove_managed_file(target_root, p)
            removed_files.append(rel)
            if rel in dedicated_rules:
                _prune_empty_dir_confined(p.parent, stop_parent=target_root)
                _prune_empty_dir_confined(p.parent.parent, stop_parent=target_root)
        else:
            _spi_write_text(p, stripped, repo_root=target_root)
            updated_files.append(rel)

    for guide_name in ("AGENTS.cns.example.md", "AGENTS.eos.example.md"):
        guide = target_root / guide_name
        if guide.is_file() and not guide.is_symlink():
            _spi_remove_managed_file(target_root, guide)
            removed_files.append(guide_name)

    fw_dir = resolve_framework_dir()
    for runtime_rel in ("cns", "eos"):
        cns_dir = target_root / runtime_rel
        if cns_dir.is_dir() and not cns_dir.is_symlink():
            cns_res = cns_dir.resolve()
            # Remove SwarmCNS-managed config, and only walk framework files when vendored or manifested.
            known_rels: set[str] = {
                MANIFEST_FILENAME,
                "EOS_MANIFEST.json",
                "cns_repo_config.yaml",
                "eos_repo_config.yaml",
                "CNS_AGENT_RULES.md",
                "EOS_AGENT_RULES.md",
                "EPIC_DEVELOPMENT_DISCIPLINE.md",
            }
            cs = _storage_spi()
            has_manifest = False
            for m_name in (MANIFEST_FILENAME, "EOS_MANIFEST.json"):
                manifest_path = cns_dir / m_name
                if manifest_path.is_file() and not manifest_path.is_symlink():
                    has_manifest = True
                    try:
                        m_data = json.loads(_spi_read_text(manifest_path, repo_root=target_root))
                        if isinstance(m_data, dict) and isinstance(m_data.get("file_sha256"), dict):
                            known_rels.update(str(k) for k in m_data["file_sha256"].keys())
                    except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
                        raise
                    except (OSError, ValueError, cs.StorageError):
                        pass
            if has_manifest or (cns_dir / "epic.py").is_file():
                for src in fw_dir.rglob("*"):
                    if src.is_file() and not src.is_symlink() and "__pycache__" not in src.parts:
                        known_rels.add(src.relative_to(fw_dir).as_posix())

            for rel_cns in sorted(known_rels):
                cand = cns_dir / rel_cns
                if cand.is_symlink() or not cand.is_file():
                    continue
                cand_res = cand.resolve()
                if cand_res.is_relative_to(cns_res):
                    _spi_remove_managed_file(target_root, cand_res)
                    removed_files.append(f"{runtime_rel}/{rel_cns}")

            # Prune __pycache__ and empty directories inside runtime dir
            for dirpath, dirnames, filenames in os.walk(cns_res, topdown=False, followlinks=False):
                cur = Path(dirpath)
                if cur.name == "__pycache__":
                    for fn in filenames:
                        fp = cur / fn
                        if not fp.is_symlink() and fp.resolve().is_relative_to(cns_res):
                            _spi_remove_managed_file(target_root, fp, reason="Prune __pycache__ on cns init --uninstall")
                _prune_empty_dir_confined(cur, stop_parent=target_root)

    return {
        "removed_files": removed_files,
        "updated_files": updated_files,
        "preserved_specs": xray.get("existing_epics") or [],
    }


def _launch_dashboard_best_effort(target_root: Path, *, port: int = 8765, serve_fn: Callable[..., Any] | None = None) -> None:
    if serve_fn is not None:
        serve_fn(target_root, port=port, writable=True, open_browser=True)
        return
    import cns_site

    try:
        cns_site.serve_site(target_root, port=port, writable=True, open_browser=True)
    except OSError:
        cns_site.serve_site(target_root, port=0, writable=True, open_browser=True)


def run_repo_init(
    repo_root: Path | str,
    *,
    dry_run: bool = False,
    yes: bool = False,
    trial: bool = False,
    uninstall: bool = False,
    scan_todos: bool = False,
    cross_model: bool | None = None,
    posture: str | None = None,
    profile: str = "light",
    no_open: bool = False,
    allow_non_git: bool = False,
    tool_path: str | None = None,
    vendor: bool = False,
    runtime: str | None = None,
    with_starter: bool | None = None,
    all_clients: bool = False,
    auto_sync: bool = True,
    purpose: str | Sequence[str] | None = None,
    wizard: bool = False,
    scaffold_action_policy: bool | None = None,
    home_dir: Path | str | None = None,
    is_tty: bool | None = None,
    input_fn: Callable[[str], str] | None = None,
    port: int = 8765,
    serve_fn: Callable[..., Any] | None = None,
    install_services: bool | None = None,
    services: Sequence[str] | str | None = None,
    service_os: str | None = None,
    service_target_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Run 10-second Repo X-Ray and reversible onboarding (Thin-Repo ``runtime: cli`` by default)."""
    if runtime is not None:
        clean_rt = str(runtime).strip().lower()
        if clean_rt in ("cli", "thin"):
            eff_vendor = False
        elif clean_rt in ("vendored", "vendor"):
            eff_vendor = True
        else:
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": "refuse_invalid_runtime",
                "error": f"Invalid --runtime {runtime!r}; expected 'cli' or 'vendored'.",
            }
    else:
        eff_vendor = bool(vendor)
    eff_with_starter = eff_vendor if with_starter is None else bool(with_starter)
    eff_runtime = "vendored" if eff_vendor else "cli"
    eff_tool_path = validate_tool_path(
        ("cns/epic.py" if eff_vendor else "cns") if tool_path is None else tool_path
    )
    clean_profile = str(profile or "light").strip().lower()
    if clean_profile not in ("light", "full"):
        return {
            "ok": False,
            "status": "refused",
            "exit_code": 2,
            "gate": "refuse_invalid_profile",
            "error": f"Invalid --profile {profile!r}; expected 'light' or 'full'.",
        }
    explicit_posture: str | None = None
    if posture is not None:
        clean_posture = str(posture).strip().lower()
        if clean_posture not in cns_privacy.VALID_REPO_POSTURES:
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": "refuse_invalid_posture",
                "error": (
                    f"Invalid --posture {posture!r}; expected one of "
                    f"{', '.join(cns_privacy.VALID_REPO_POSTURES)}."
                ),
            }
        explicit_posture = clean_posture
    explicit_purposes: list[str] | None = None
    if purpose is not None:
        try:
            explicit_purposes = parse_repo_purposes(purpose, allow_numbers=False)
        except ValueError as exc:
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": "refuse_invalid_purpose",
                "error": str(exc),
            }
    raw_root = Path(repo_root).expanduser()
    if not raw_root.exists() and not raw_root.is_symlink():
        return {
            "ok": False,
            "status": "error",
            "exit_code": 2,
            "gate": "refuse_missing",
            "error": f"Repository directory does not exist: {raw_root}",
        }

    eff_tty = bool(is_tty) if is_tty is not None else False  # caller checks sys.stdin.isatty() unless passed
    if is_tty is None:
        import sys
        eff_tty = bool(sys.stdin.isatty() and sys.stdout.isatty())

    init_mode = (
        "dry_run"
        if dry_run
        else ("uninstall" if uninstall else ("yes" if yes else "interactive"))
    )

    xray = xray_repo(raw_root, scan_todos=scan_todos, home_dir=home_dir, all_clients=all_clients)
    resolved_root = Path(xray["repo_root"])

    gate = evaluate_init_target_gate(
        target_is_git=bool(xray["is_git"]),
        target_is_symlink=bool(xray["target_is_symlink"]),
        marker_state=str(xray["marker_state"]),
        is_tty=eff_tty,
        init_mode=init_mode,
    )

    if gate == "refuse_symlink":
        return {
            "ok": False,
            "status": "refused",
            "exit_code": 2,
            "gate": gate,
            "xray": xray,
            "error": f"Refusing symlinked target or SwarmCNS/rule path inside {raw_root}.",
        }
    if gate == "refuse_malformed_markers":
        return {
            "ok": False,
            "status": "refused",
            "exit_code": 2,
            "gate": gate,
            "xray": xray,
            "error": (
                "Malformed, unpaired, or nested <!-- cns:start --> / <!-- cns:end --> markers detected; "
                "fix markers manually before re-running `cns init`."
            ),
        }
    if gate == "refuse_non_tty_without_yes":
        return {
            "ok": False,
            "status": "refused",
            "exit_code": 2,
            "gate": gate,
            "xray": xray,
            "error": "Non-interactive terminal detected. Pass --dry-run to preview or --yes to apply non-interactively.",
        }

    prompt_reader = input_fn or builtins.input

    if trial and not xray["is_git"]:
        return {
            "ok": False,
            "status": "refused",
            "exit_code": 2,
            "gate": gate,
            "xray": xray,
            "error": "--trial requires a Git repository so a local sibling clone can be created safely.",
        }

    if not xray["is_git"] and not dry_run and not uninstall:
        if allow_non_git:
            pass
        elif eff_tty and init_mode == "interactive":
            ans = prompt_reader("Target directory is not a Git repository. Initialize Git (`git init`) now? [y/N]: ")
            if ans.strip().lower() in ("y", "yes"):
                subprocess.run(["git", "init", "-b", "main"], cwd=str(resolved_root), capture_output=True, check=True)
                xray = xray_repo(resolved_root, scan_todos=scan_todos, home_dir=home_dir)
                gate = evaluate_init_target_gate(
                    target_is_git=bool(xray["is_git"]),
                    target_is_symlink=bool(xray["target_is_symlink"]),
                    marker_state=str(xray["marker_state"]),
                    is_tty=eff_tty,
                    init_mode=init_mode,
                )
            else:
                return {
                    "ok": False,
                    "status": "aborted",
                    "exit_code": 2,
                    "gate": gate,
                    "xray": xray,
                    "error": "Aborted: target is not a Git repository (pass --allow-non-git or run `git init`).",
                }
        else:
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": gate,
                "xray": xray,
                "error": "Target directory is not a Git repository. Run `git init`, pass --dry-run, or pass --allow-non-git.",
            }

    if dry_run:
        detected_purposes = list(xray.get("detected_purposes") or detect_repo_purposes(resolved_root, xray))
        eff_purposes = list(explicit_purposes) if explicit_purposes is not None else detected_purposes
        purpose_source = "cli" if explicit_purposes is not None else "detected"
        apply_purpose = explicit_purposes is not None or bool(wizard)
        eff_scaffold_policy = bool(scaffold_action_policy) if scaffold_action_policy is not None else False
        dry_purpose_plan = build_purpose_plan(
            eff_purposes,
            profile=clean_profile,
            scaffold_action_policy=eff_scaffold_policy,
        )
        ledger_override, _exc_override = _resolve_privacy_ledger_overrides(home_dir)
        posture_info = dict(xray.get("posture_info") or {})
        has_pin_or_cfg = _has_existing_posture_pin_or_config(resolved_root, posture_info, ledger_path=ledger_override)
        ops_posture_default = bool(
            apply_purpose
            and explicit_posture is None
            and not has_pin_or_cfg
            and dry_purpose_plan.get("suggested_posture") == "private_team"
        )
        preview_posture = (
            explicit_posture
            or ("private_team" if ops_posture_default else str(posture_info.get("posture") or "private_may_publish"))
        )
        preview_source = (
            "cli"
            if explicit_posture
            else ("purpose_default" if ops_posture_default else posture_info.get("source", "inferred"))
        )
        trial_dir = resolved_root.parent / f"{resolved_root.name}-cns-trial" if trial else None
        planned = _plan_apply_actions(
            trial_dir or resolved_root,
            xray,
            vendor=eff_vendor,
            with_starter=eff_with_starter,
            purpose_plan=dry_purpose_plan if apply_purpose else None,
        )
        svc_preview: dict[str, Any] | None = None
        if install_services:
            import cns_service as _eos_service  # noqa: PLC0415

            svc_preview = _eos_service.install_services(
                resolved_root,
                os_name=service_os,
                services=services,
                target_dir=service_target_dir,
                home_dir=home_dir,
                dry_run=True,
                port=port,
            )
            for svc_item in svc_preview.get("services") or []:
                planned.append(f"service:{svc_item['service']} -> {svc_item['dest_path']}")
        preview_banner = cns_privacy.format_posture_banner(
            resolved_root,
            policy={
                "repo_posture": preview_posture,
                "repo_posture_source": preview_source,
            },
        )
        runtime_rel = "eos" if ((resolved_root / "eos" / "epic.py").is_file() and not (resolved_root / "cns").exists()) else "cns"
        action_policy_rel = (
            f"{runtime_rel}/action_policy.yaml"
            if (apply_purpose and dry_purpose_plan.get("scaffold_action_policy"))
            else None
        )
        return {
            "ok": True,
            "status": "dry_run",
            "exit_code": 0,
            "gate": gate,
            "xray": xray,
            "trial": bool(trial),
            "trial_dir": str(trial_dir) if trial_dir else None,
            "runtime": eff_runtime,
            "vendor": eff_vendor,
            "with_starter": eff_with_starter,
            "all_clients": bool(all_clients),
            "auto_sync": bool(auto_sync),
            "planned_files": planned,
            "cross_model": bool(cross_model) if cross_model is not None else False,
            "purposes": eff_purposes,
            "purpose_plan": {
                **dry_purpose_plan,
                "detected_purposes": detected_purposes,
                "source": purpose_source,
                "applied": apply_purpose,
                "posture_applied": ops_posture_default,
                "action_policy_path": action_policy_rel,
                "action_policy_written": None,
            },
            "repo_posture": preview_posture,
            "posture_info": xray.get("posture_info"),
            "posture_banner": preview_banner,
            "install_services": bool(install_services),
            "service_preview": svc_preview,
            "autopilot_advisory": AUTOPILOT_COST_ADVISORY,
            "message": f"Dry run preview complete for {resolved_root.name}: zero files modified.",
        }

    if uninstall:
        res_un = _uninstall_repo_eos(resolved_root, xray)
        return {
            "ok": True,
            "status": "uninstalled",
            "exit_code": 0,
            "gate": gate,
            "xray": xray,
            **res_un,
            "message": f"Reversibly removed SwarmCNS markers and runtime files from {resolved_root}.",
        }

    # Resolve interactive purpose wizard (runs first ONLY when wizard=True so legacy prompt ordering stays intact)
    detected_purposes = list(xray.get("detected_purposes") or detect_repo_purposes(resolved_root, xray))
    eff_purposes = list(detected_purposes)
    purpose_source = "detected"
    apply_purpose_to_config = False
    eff_scaffold_policy = bool(scaffold_action_policy) if scaffold_action_policy is not None else False
    purpose_prompted = False

    if explicit_purposes is not None:
        eff_purposes = list(explicit_purposes)
        purpose_source = "cli"
        apply_purpose_to_config = True
    elif wizard and eff_tty and init_mode == "interactive":
        purpose_prompted = True
        picked, answered, p_err = _prompt_for_purposes(prompt_reader, detected_purposes)
        if picked is None:
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": "refuse_invalid_purpose",
                "xray": xray,
                "error": p_err or "Invalid purpose selection.",
            }
        if answered:
            eff_purposes = picked
            purpose_source = "interactive"
            apply_purpose_to_config = True
            if "ops" in eff_purposes and scaffold_action_policy is None:
                eff_scaffold_policy = _prompt_ops_action_policy(prompt_reader)
    elif wizard:
        eff_purposes = list(detected_purposes)
        purpose_source = "detected"
        apply_purpose_to_config = True

    # Resolve interactive confirmations & Cross-Model Writer != Auditor opt-in
    if cross_model is None:
        if clean_profile == "full":
            eff_cross_model = True
        elif eff_tty and init_mode == "interactive":
            cm_ans = prompt_reader(
                "Enable Cross-Model Writer != Auditor QA (`skeptic.require_different_model_family: true`)? [y/N]: "
            )
            eff_cross_model = cm_ans.strip().lower() in ("y", "yes")
        else:
            eff_cross_model = False
    else:
        eff_cross_model = bool(cross_model)

    if eff_tty and init_mode == "interactive" and not trial:
        apply_ans = prompt_reader(f"Apply SwarmCNS onboarding setup to {resolved_root}? [Y/n]: ")
        if apply_ans.strip().lower() in ("n", "no"):
            return {
                "ok": False,
                "status": "aborted",
                "exit_code": 0,
                "gate": gate,
                "xray": xray,
                "message": "SwarmCNS init cancelled by user; zero files modified.",
            }

    # Strictly opt-in background service consent (never silent in non-interactive/--yes runs; defaults to N)
    services_prompt_defaulted = False
    if install_services is None:
        if eff_tty and init_mode == "interactive" and not trial:
            svc_prompt = (
                "Optional OS background services (watcher, reflex, dashboard) auto-start across reboots, "
                "poll email/inbox queues, and run $0 Autopilot reflexes on wake.\n"
                "Note: Local polling and Autopilot pause while your machine sleeps or is offline "
                "(inbound Gmail/GitHub items queue upstream and catch up on wake).\n"
                "Install opt-in user background services now? [y/N]: "
            )
            try:
                svc_ans = prompt_reader(svc_prompt)
                eff_install_services = svc_ans.strip().lower() in ("y", "yes")
            except (EOFError, StopIteration):
                eff_install_services = False
                services_prompt_defaulted = True
        else:
            eff_install_services = False
    else:
        eff_install_services = bool(install_services)

    posture_info = dict(xray.get("posture_info") or {})
    ledger_override, exceptions_override = _resolve_privacy_ledger_overrides(home_dir)
    existing_pin_check = cns_privacy.verify_repo_privacy_pin(
        resolved_root,
        ledger_path=ledger_override,
    )
    if existing_pin_check.get("pinned") and not existing_pin_check.get("valid"):
        return {
            "ok": False,
            "status": "refused",
            "exit_code": 2,
            "gate": "deny_policy_pin_tampered",
            "xray": xray,
            "error": str(
                existing_pin_check.get("message")
                or (
                    "Repository privacy pin mismatch (deny_policy_pin_tampered). "
                    "Restore cns/cns_repo_config.yaml or run `cns privacy posture --set <posture>` as a human."
                )
            ),
        }
    existing_valid_pin_posture: str | None = (
        str(existing_pin_check.get("repo_posture") or "").strip().lower()
        if (existing_pin_check.get("pinned") and existing_pin_check.get("valid"))
        else None
    )
    has_existing_pin_or_cfg = _has_existing_posture_pin_or_config(
        resolved_root, posture_info, ledger_path=ledger_override
    )
    default_posture = str(posture_info.get("posture") or posture_info.get("inferred_default") or "private_may_publish")
    ops_posture_default = False
    if apply_purpose_to_config and "ops" in eff_purposes and explicit_posture is None and not has_existing_pin_or_cfg:
        default_posture = "private_team"
        ops_posture_default = True
    if explicit_posture is not None:
        eff_posture = explicit_posture
        posture_source = "cli"
    elif eff_tty and init_mode == "interactive" and not trial:
        oss_note = (
            f" OSS signals: {', '.join(posture_info.get('oss_signals') or [])}."
            if posture_info.get("oss_signals")
            else ""
        )
        remote_note = "Git remote detected" if posture_info.get("has_remote") else "No Git remote detected"
        posture_prompt = (
            f"Privacy posture ({remote_note}.{oss_note} Default={default_posture}):\n"
            "  1=public  2=private_may_publish  3=private_team  4=local_only\n"
            f"Select posture [1-4/name, Enter={default_posture}]: "
        )
        _num_map = {
            "1": "public",
            "2": "private_may_publish",
            "3": "private_team",
            "4": "local_only",
        }
        try:
            p_ans = prompt_reader(posture_prompt).strip().lower()
            if not p_ans:
                eff_posture = default_posture
                posture_source = (
                    "purpose_default"
                    if ops_posture_default
                    else str(posture_info.get("source") or "inferred")
                )
            elif p_ans in _num_map:
                eff_posture = _num_map[p_ans]
                posture_source = "interactive"
            elif p_ans in cns_privacy.VALID_REPO_POSTURES:
                eff_posture = p_ans
                posture_source = "interactive"
            else:
                eff_posture = default_posture
                posture_source = (
                    "purpose_default"
                    if ops_posture_default
                    else str(posture_info.get("source") or "inferred")
                )
        except (EOFError, StopIteration):
            eff_posture = default_posture
            posture_source = (
                "purpose_default"
                if ops_posture_default
                else str(posture_info.get("source") or "inferred")
            )
    else:
        eff_posture = default_posture
        posture_source = (
            "purpose_default"
            if ops_posture_default
            else str(posture_info.get("source") or "inferred")
        )

    # Trailing optional Purpose Wizard prompt when wizard=False and purpose=None (preserves legacy 4-prompt order)
    if (
        not purpose_prompted
        and explicit_purposes is None
        and not wizard
        and eff_tty
        and init_mode == "interactive"
        and not trial
    ):
        picked, answered, p_err = _prompt_for_purposes(prompt_reader, detected_purposes)
        if picked is None:
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": "refuse_invalid_purpose",
                "xray": xray,
                "error": p_err or "Invalid purpose selection.",
            }
        if answered:
            eff_purposes = picked
            purpose_source = "interactive"
            apply_purpose_to_config = True
            if "ops" in eff_purposes and scaffold_action_policy is None:
                eff_scaffold_policy = _prompt_ops_action_policy(prompt_reader)
            if (
                "ops" in eff_purposes
                and explicit_posture is None
                and posture_source not in ("interactive", "cli")
                and not has_existing_pin_or_cfg
            ):
                eff_posture = "private_team"
                posture_source = "purpose_default"
                ops_posture_default = True

    purpose_plan = build_purpose_plan(
        eff_purposes,
        profile=clean_profile,
        scaffold_action_policy=eff_scaffold_policy,
    )

    _posture_rank = {p: idx for idx, p in enumerate(cns_privacy.VALID_REPO_POSTURES)}
    if existing_valid_pin_posture is not None and not trial and eff_posture != existing_valid_pin_posture:
        if _posture_rank.get(eff_posture, 99) > _posture_rank.get(existing_valid_pin_posture, 0):
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": "deny_weaken_privacy_pin",
                "xray": xray,
                "error": (
                    f"Refusing to weaken existing privacy pin from {existing_valid_pin_posture!r} "
                    f"to {eff_posture!r} via cns init. Run `cns privacy posture --set {eff_posture}` "
                    "explicitly as a human if intended."
                ),
            }

    target_root = resolved_root
    trial_dir_str: str | None = None
    if trial:
        trial_dir = resolved_root.parent / f"{resolved_root.name}-cns-trial"
        if trial_dir.exists() or trial_dir.is_symlink():
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": gate,
                "xray": xray,
                "error": f"Trial directory already exists: {trial_dir}. Remove or rename it before re-running --trial.",
            }
        clone_proc = subprocess.run(
            ["git", "clone", "--local", str(resolved_root), str(trial_dir)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        if clone_proc.returncode != 0:
            return {
                "ok": False,
                "status": "error",
                "exit_code": 1,
                "gate": gate,
                "xray": xray,
                "error": f"Failed to create trial clone {trial_dir}: {clone_proc.stderr.strip()}",
            }
        target_root = trial_dir.resolve()
        trial_dir_str = str(target_root)

    # Pre-flight all rule files in memory BEFORE mutating disk
    rule_targets = list(xray.get("rule_targets") or ["AGENTS.md"])
    prepared_rules: list[tuple[Path, str, str]] = []
    for rel in rule_targets:
        dest = target_root / rel
        if dest.is_symlink():
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": "refuse_symlink",
                "xray": xray,
                "error": f"Refusing symlinked rule file: {dest}",
            }
        existing_txt = _spi_read_text(dest, repo_root=target_root) if dest.is_file() else ""
        try:
            updated_txt = build_rule_file_content(rel, existing_txt, vendored=eff_vendor)
        except (ValueError, cns_clients.MarkerRuleError) as exc:
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": gate,
                "xray": xray,
                "error": str(exc),
            }
        prepared_rules.append((dest, rel, updated_txt))

    if eff_vendor:
        written_files = _copy_framework_into_repo(
            target_root,
            tool_path=eff_tool_path,
            cross_model=eff_cross_model,
            push_policy="no_push",
            repo_posture=eff_posture,
            profile=clean_profile,
        )
    else:
        written_files = _write_thin_repo_config(
            target_root,
            tool_path=eff_tool_path,
            cross_model=eff_cross_model,
            push_policy="no_push",
            repo_posture=eff_posture,
            profile=clean_profile,
            auto_sync=bool(auto_sync),
        )
    if _ensure_gitignore_entries(target_root, thin=not eff_vendor):
        written_files.append(".gitignore")

    action_policy_written: str | None = None
    if apply_purpose_to_config:
        try:
            should_update_posture_in_cfg = (
                posture_source in ("cli", "interactive", "purpose_default")
                and (existing_valid_pin_posture is None or trial or eff_posture != existing_valid_pin_posture)
            )
            purpose_written, action_policy_written = _apply_purpose_to_repo_config(
                target_root,
                purpose_plan,
                update_posture=(eff_posture if should_update_posture_in_cfg else None),
                scaffold_action_policy=eff_scaffold_policy,
            )
        except ValueError as exc:
            return {
                "ok": False,
                "status": "refused",
                "exit_code": 2,
                "gate": "refuse_invalid_config",
                "xray": xray,
                "error": str(exc),
            }
        for rel_pw in purpose_written:
            if rel_pw not in written_files:
                written_files.append(rel_pw)

    if existing_valid_pin_posture is not None and not trial and eff_posture == existing_valid_pin_posture:
        pin_result = {
            "ok": True,
            "repo_root": str(target_root),
            "repo_posture": existing_valid_pin_posture,
            "privacy_policy_sha256": str(existing_pin_check.get("privacy_policy_sha256") or ""),
            "pinned_by": "preserved_existing_pin",
            "preserved": True,
            "ledger_path": str(existing_pin_check.get("ledger_path") or ""),
        }
    else:
        pin_result = cns_privacy.pin_repo_privacy_posture(
            target_root,
            eff_posture,
            by="cns_init",
            ledger_path=ledger_override,
            update_config=(explicit_posture is not None or posture_source in ("interactive", "purpose_default")),
        )
    posture_banner = cns_privacy.format_posture_banner(
        target_root,
        policy={
            "repo_posture": eff_posture,
            "repo_posture_source": posture_source,
        },
        ledger_path=ledger_override,
        exceptions_path=exceptions_override,
    )

    for dest, rel, updated_txt in prepared_rules:
        dest.parent.mkdir(parents=True, exist_ok=True)
        _spi_write_text(dest, updated_txt, repo_root=target_root)
        written_files.append(rel)

    target_xray = xray_repo(target_root, scan_todos=scan_todos, home_dir=home_dir, all_clients=all_clients)
    if eff_with_starter:
        starter_res = _scaffold_starter_epic(target_root, target_xray)
        verify_res = _verify_repo_after_apply(target_root, starter_res.get("epic_dir"))
    else:
        first_epic, home_written = _write_home_doc_only(target_root, target_xray)
        written_files.extend(home_written)
        starter_res = {"created": False, "epic_dir": first_epic, "cards": []}
        verify_res = _verify_repo_after_apply(target_root, None)

    services_result: dict[str, Any] | None = None
    if eff_install_services:
        import cns_service as _eos_service  # noqa: PLC0415

        services_result = _eos_service.install_services(
            target_root,
            os_name=service_os,
            services=services,
            target_dir=service_target_dir,
            home_dir=home_dir,
            dry_run=False,
            port=port,
        )

    should_open = (
        not no_open
        and eff_tty
        and not os.environ.get("CI")
        and not os.environ.get("SSH_CONNECTION")
        and not trial
    )
    if should_open:
        _launch_dashboard_best_effort(target_root, port=port, serve_fn=serve_fn)

    badge_md = build_verified_badge_snippet(resolved_root)
    starter_epic_dir = str(starter_res.get("epic_dir") or "specs/EPIC_001_...")
    if trial and eff_vendor:
        next_steps = [
            f"python3 {trial_dir_str}/cns/epic.py site serve --writable --port 8766",
            f"python3 {trial_dir_str}/cns/epic.py ready --epic {starter_epic_dir}",
            f"python3 {trial_dir_str}/cns/epic.py mcp config --client claude",
        ]
    elif trial:
        next_steps = [
            f"cns --repo {trial_dir_str} ui --port 8766",
            f"cns --repo {trial_dir_str} ready --epic {starter_epic_dir}",
            f"cns --repo {trial_dir_str} mcp config --client claude",
        ]
    else:
        next_steps = [
            "cns ui --port 8766",
            f"cns ready --epic {starter_epic_dir}",
            "cns mcp config --client <claude|cursor|codex|antigravity>",
        ]

    return {
        "ok": True,
        "status": "trial_applied" if trial else "applied",
        "exit_code": 0,
        "gate": gate,
        "repo_root": str(target_root),
        "original_repo_root": str(resolved_root),
        "trial": bool(trial),
        "trial_dir": trial_dir_str,
        "runtime": eff_runtime,
        "vendor": eff_vendor,
        "with_starter": eff_with_starter,
        "all_clients": bool(all_clients),
        "auto_sync": bool(auto_sync),
        "profile": clean_profile,
        "purposes": list(eff_purposes),
        "purpose_plan": {
            **purpose_plan,
            "detected_purposes": list(detected_purposes),
            "source": purpose_source,
            "applied": apply_purpose_to_config,
            "posture_applied": bool(ops_posture_default and posture_source == "purpose_default"),
            "action_policy_path": action_policy_written,
            "action_policy_written": action_policy_written,
        },
        "cross_model": eff_cross_model,
        "cross_model_hint": (
            None
            if eff_cross_model or is_hint_dismissed(target_root, "cross_model_qa")
            else CROSS_MODEL_DISCOVERY_HINT
        ),
        "repo_posture": eff_posture,
        "posture_info": posture_info,
        "posture_pin": pin_result,
        "posture_banner": posture_banner,
        "install_services": eff_install_services,
        "services_prompt_defaulted": services_prompt_defaulted,
        "services_result": services_result,
        "tool_path": eff_tool_path,
        "xray": xray,
        "diagnosis": diagnose_repo_setup(target_root),
        "written_files": written_files,
        "starter_epic": starter_res,
        "verification": verify_res,
        "dashboard_opened": bool(should_open),
        "verified_badge_markdown": badge_md,
        "autopilot_advisory": AUTOPILOT_COST_ADVISORY,
        "next_steps": next_steps,
        "message": (
            f"Initialized SwarmCNS trial copy at {target_root} (original repo untouched)."
            if trial
            else f"Initialized SwarmCNS v{CNS_VERSION} cleanly at {target_root}."
        ),
    }


_GITHUB_SCHEME_REMOTE_RE = re.compile(
    r"^(?:https?|ssh|git)://(?:[^/@\s]+@)?github\.com(?::\d{1,5})?/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)
_GITHUB_SCP_REMOTE_RE = re.compile(
    r"^git@github\.com:/?([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)


def _parse_github_owner_repo(raw_url: str) -> str | None:
    """Extract ``owner/repo`` from a GitHub HTTPS, SSH, git://, or SCP remote URL without network imports."""
    s = str(raw_url or "").strip()
    if not s:
        return None
    m = _GITHUB_SCHEME_REMOTE_RE.match(s) or _GITHUB_SCP_REMOTE_RE.match(s)
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    if not owner or not repo:
        return None
    return f"{owner}/{repo}"


def build_verified_badge_snippet(
    repo_root: Path | str,
    *,
    workflow_file: str = "cns-pr-proof.yml",
    store: Any = None,
) -> str:
    """Return a copy-ready Markdown ``Verified by SwarmCNS`` live GitHub Actions badge for ``README.md``.

    Purely offline (reads local ``git remote get-url origin`` if present and supported by the store,
    falling back to ``<owner>/<repo>`` placeholders when no GitHub remote is configured).
    """
    resolved_root = Path(repo_root).expanduser().resolve()
    owner_repo = "<owner>/<repo>"
    try:
        eff_store = store if store is not None else _storage_spi().StoreRegistry.for_repo(resolved_root).get_provider()
        supports_git = bool(eff_store.capabilities().supports_git_history)
    except Exception:
        supports_git = False
    if supports_git:
        try:
            try:
                import cns_worktree as _cns_wt
            except ImportError:  # pragma: no cover - package-relative fallback
                from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
            if _cns_wt.resolve_git_common_dir(resolved_root) is None:
                supports_git = False
        except Exception:
            supports_git = False
    if supports_git:
        try:
            proc = subprocess.run(
                ["git", "-C", str(resolved_root), "remote", "get-url", "origin"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                parsed_repo = _parse_github_owner_repo(proc.stdout.strip())
                if parsed_repo:
                    owner_repo = parsed_repo
        except (OSError, subprocess.SubprocessError):
            pass
    safe_wf = re.sub(r"[^A-Za-z0-9._-]+", "", str(workflow_file or "cns-pr-proof.yml")) or "cns-pr-proof.yml"
    badge_img = f"https://github.com/{owner_repo}/actions/workflows/{safe_wf}/badge.svg"
    return f"[![Verified by SwarmCNS]({badge_img})](https://github.com/{DEFAULT_UPSTREAM_REPO})"


def format_init_summary(result: dict[str, Any]) -> str:
    """Format ``run_repo_init()`` output for concise human-readable terminal display."""
    lines: list[str] = [str(result.get("message") or result.get("error") or result.get("status") or "")]
    xray = result.get("xray")
    if isinstance(xray, dict):
        clients = [str(c.get("display_name") or c.get("client_id")) for c in xray.get("detected_clients") or []]
        lines.append(f"  IDEs detected:  {', '.join(clients) if clients else 'none'}")
        lines.append(f"  Rule targets:   {', '.join(xray.get('rule_targets') or [])}")
        lint_counts = (xray.get("rule_lint") or {}).get("counts") or {}
        lines.append(
            f"  Rule lint:      {lint_counts.get('errors', 0)} error(s), {lint_counts.get('warnings', 0)} warning(s)"
        )
        if xray.get("profiler_hints"):
            hint_strs = [
                f"{h['stack']}: {', '.join(h['tools'])}"
                for h in xray["profiler_hints"]
                if isinstance(h, dict) and h.get("stack") and h.get("tools")
            ]
            if hint_strs:
                lines.append(f"  Profiler hints: {'; '.join(hint_strs)}")
        if xray.get("todo_scan_enabled"):
            lines.append(
                f"  TODO X-Ray:     {len(xray.get('todos') or [])} item(s) from {xray.get('todo_files_scanned', 0)} file(s)"
            )
    if result.get("planned_files"):
        lines.append("  Planned files:")
        for pf in result["planned_files"]:
            lines.append(f"    - {pf}")
    if result.get("written_files"):
        lines.append(f"  Files written:  {len(result['written_files'])}")
    if result.get("starter_epic") and isinstance(result["starter_epic"], dict):
        ep = result["starter_epic"]
        lines.append(f"  Starter epic:   {ep.get('epic_dir')} ({len(ep.get('cards') or [])} card(s))")
    if result.get("verified_badge_markdown"):
        lines.append(f"  README badge:   {result['verified_badge_markdown']}")
    if result.get("services_result") and isinstance(result["services_result"], dict):
        sr = result["services_result"]
        lines.append(
            f"  Services:       installed {sr.get('count', 0)} ({sr.get('os_name')}) -> {sr.get('target_dir')}"
        )
    elif result.get("service_preview") and isinstance(result["service_preview"], dict):
        sp = result["service_preview"]
        lines.append(
            f"  Service preview:{sp.get('count', 0)} ({sp.get('os_name')}) -> {sp.get('target_dir')}"
        )
    if result.get("posture_banner"):
        for b_line in str(result["posture_banner"]).splitlines():
            lines.append(f"  {b_line}")
    if result.get("trial_dir"):
        lines.append(f"  Trial copy:     {result['trial_dir']}")
        if result.get("vendor"):
            lines.append(f"  Launch UI:      python3 {result['trial_dir']}/cns/epic.py site serve --writable --port 8766")
        else:
            lines.append(f"  Launch UI:      cns --repo {result['trial_dir']} ui --port 8766")
    elif result.get("status") == "applied":
        starter = result.get("starter_epic") if isinstance(result.get("starter_epic"), dict) else {}
        epic_dir = str(starter.get("epic_dir") or "specs/EPIC_001_...")
        lines.append("  Next 3 Steps:")
        lines.append("    1. Launch live UI:   cns ui --port 8766")
        lines.append(f"    2. View ready cards: cns ready --epic {epic_dir}")
        lines.append("    3. Wire IDE / MCP:   cns mcp config --client <claude|cursor|codex|antigravity>")
    if result.get("profile"):
        lines.append(f"  Profile:        {result['profile']}")
    if result.get("purposes"):
        lines.append(f"  Purposes:       {', '.join(str(p) for p in result['purposes'])}")
    purpose_plan = result.get("purpose_plan")
    if isinstance(purpose_plan, dict):
        if purpose_plan.get("applied") or result.get("status") == "dry_run":
            mods = purpose_plan.get("modules") or []
            fr = purpose_plan.get("frontier") or {}
            if mods:
                lines.append(f"  Modules:        {', '.join(str(m) for m in mods)}")
            if fr.get("mode"):
                lines.append(
                    f"  Frontier:       mode={fr['mode']} (mission_tab={bool(fr.get('auto_show_mission_tab'))})"
                )
        if purpose_plan.get("action_policy_written"):
            lines.append(f"  Action policy:  {purpose_plan['action_policy_written']}")
        elif result.get("status") == "dry_run" and purpose_plan.get("action_policy_path"):
            lines.append(f"  Action policy:  {purpose_plan['action_policy_path']} (planned)")
    if result.get("diagnosis") and isinstance(result["diagnosis"], dict):
        lines.append("")
        lines.append(format_repo_diagnosis_screen(result["diagnosis"]))
    if result.get("cross_model_hint"):
        lines.append(f"  Tip:            {result['cross_model_hint']}")
    advisory = str(result.get("autopilot_advisory") or AUTOPILOT_COST_ADVISORY).strip()
    if advisory:
        lines.append(f"  Cost guardrail: {advisory}")
    return "\n".join(lines)


CROSS_MODEL_DISCOVERY_HINT = (
    "Enable cross-model Writer != Auditor QA (`cns upgrade-profile full --apply` "
    "or set `skeptic.require_different_model_family: true`). "
    "Dismiss: `cns hints dismiss cross_model_qa`"
)

JIT_HINT_CATALOG: dict[str, dict[str, str]] = {
    "cross_model_qa": {
        "title": "Cross-Model Writer != Auditor QA",
        "text": CROSS_MODEL_DISCOVERY_HINT,
    },
    "preflight_cross_epic": {
        "title": "Two-Tier Cross-Epic Preflight Gate",
        "text": (
            "Run `cns preflight --epics <E1> <E2>` before multi-epic swarms to catch collisions in <200ms. "
            "Dismiss: `cns hints dismiss preflight_cross_epic`"
        ),
    },
    "worktree_parallel": {
        "title": "Isolated Git Worktrees",
        "text": (
            "Running multiple cards in parallel? Isolate workers with `cns upgrade-profile full --apply` "
            "or `cns worktree spawn`. Dismiss: `cns hints dismiss worktree_parallel`"
        ),
    },
    "full_profile_upgrade": {
        "title": "Upgrade from Light to Full Profile",
        "text": (
            "Ready for cross-model QA and worktree isolation? Preview with `cns upgrade-profile full --dry-run`. "
            "Dismiss: `cns hints dismiss full_profile_upgrade`"
        ),
    },
    "scale_advisor_topology": {
        "title": "Multi-Agent Topology Recommendation",
        "text": (
            "Multiple concurrent agents/sessions detected without `cns/topology.yaml`. "
            "Preview with `cns topology plan --preset hierarchical --json` (or `peer_to_peer_groups` at 12+). "
            "Dismiss: `cns hints dismiss scale_advisor_topology`"
        ),
    },
    "scale_advisor_micro_swarm": {
        "title": "Micro-Swarm Backlog Queue Recommendation",
        "text": (
            "Large untriaged inbox or open classification/rubric queue detected. "
            "Preview a $0 dry-run with `cns micro-swarm run --primitive triage --items-file <file> --json`. "
            "Dismiss: `cns hints dismiss scale_advisor_micro_swarm`"
        ),
    },
    "scale_advisor_replica_pool": {
        "title": "Local Replica Pool Recommendation",
        "text": (
            "Multiple unpooled local/LAN inference endpoints detected in `.cns-local/models.json`. "
            "Check KV prefix-cache pooling with `cns models pool status --json`. "
            "Dismiss: `cns hints dismiss scale_advisor_replica_pool`"
        ),
    },
}

HINTS_STATE_FILENAME = "hints_state.json"
HINTS_GLOBAL_COOLDOWN_SECONDS = 86400
HINTS_MAX_AUTO_SHOWS = 3


def hints_state_path(repo_root: Path | str) -> Path:
    root = Path(repo_root).expanduser().resolve()
    return cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local") / HINTS_STATE_FILENAME


def load_hints_state(
    repo_root: Path | str,
    *,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any]:
    cs = _storage_spi()
    root = Path(repo_root).expanduser().resolve()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    base: dict[str, Any] = {
        "schema_version": 1,
        "global_last_shown_epoch": 0.0,
        "hints": {},
    }
    if not _store_is_posix(eff_store, root):
        caps = eff_store.capabilities()
        mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
        ref = cs.ObjRef(
            backend=caps.backend_id,
            mount=mount_id,
            logical_key=f".cns-local/{HINTS_STATE_FILENAME}",
        )
        try:
            raw_text = _spi_read_text(ref, repo_root=root, store=eff_store, viewer=viewer)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            raise
        except (cs.ArtifactNotFoundError, cs.StorageError):
            return base
        try:
            raw = json.loads(raw_text)
        except json.JSONDecodeError:
            return base
    else:
        path = hints_state_path(root)
        if not path.is_file() or path.is_symlink():
            return base
        try:
            raw = json.loads(_spi_read_text(path, repo_root=root, store=eff_store, viewer=viewer))
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            raise
        except (OSError, json.JSONDecodeError, cs.StorageError):
            return base
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    out["global_last_shown_epoch"] = float(raw.get("global_last_shown_epoch") or 0.0)
    hints = raw.get("hints")
    out["hints"] = dict(hints) if isinstance(hints, dict) else {}
    return out


def _save_hints_state(
    repo_root: Path | str,
    state: dict[str, Any],
    *,
    store: Any = None,
) -> Path | str:
    cs = _storage_spi()
    root = Path(repo_root).expanduser().resolve()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    payload = json.dumps(state, indent=2, sort_keys=True) + "\n"
    if not _store_is_posix(eff_store, root):
        caps = eff_store.capabilities()
        mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
        ref = cs.ObjRef(
            backend=caps.backend_id,
            mount=mount_id,
            logical_key=f".cns-local/{HINTS_STATE_FILENAME}",
        )
        _spi_write_text(
            ref,
            payload,
            repo_root=root,
            store=eff_store,
            scope_id=cs.SCOPE_LOCAL_PRIVATE,
            mode=0o600,
        )
        return ref.uri
    path = hints_state_path(root)
    if path.is_symlink():
        raise ValueError(f"Refusing symlinked hints state file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    _spi_write_text(
        path,
        payload,
        repo_root=root,
        store=store,
        scope_id=cs.SCOPE_LOCAL_PRIVATE,
        mode=0o600,
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def is_hint_dismissed(repo_root: Path | str, hint_id: str) -> bool:
    state = load_hints_state(repo_root)
    entry = (state.get("hints") or {}).get(str(hint_id))
    if not isinstance(entry, dict):
        return False
    return bool(entry.get("dismissed", False))


def dismiss_hint(repo_root: Path | str, hint_id: str) -> dict[str, Any]:
    clean_id = str(hint_id).strip()
    if not clean_id:
        raise ValueError("hint_id must be a non-empty string or 'all'.")
    if clean_id.lower() == "all":
        targets = list(JIT_HINT_CATALOG.keys())
    elif clean_id in JIT_HINT_CATALOG:
        targets = [clean_id]
    else:
        valid = ", ".join(sorted(JIT_HINT_CATALOG.keys()))
        raise ValueError(f"Unknown hint_id {clean_id!r}. Valid values: 'all', {valid}.")
    state = load_hints_state(repo_root)
    hints = dict(state.get("hints") or {})
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for tid in targets:
        cur = dict(hints.get(tid) or {})
        cur["dismissed"] = True
        cur["dismissed_at"] = now_iso
        hints[tid] = cur
    state["hints"] = hints
    _save_hints_state(repo_root, state)
    return {"ok": True, "dismissed": targets, "state": state}


def reset_hints(repo_root: Path | str) -> dict[str, Any]:
    state = {"schema_version": 1, "global_last_shown_epoch": 0.0, "hints": {}}
    _save_hints_state(repo_root, state)
    return {"ok": True, "state": state}


def maybe_emit_jit_hint(
    repo_root: Path | str,
    hint_id: str,
    *,
    is_tty: bool = True,
    json_mode: bool = False,
    quiet: bool = False,
    no_hints: bool = False,
    now_epoch: float | None = None,
    bypass_cooldown: bool = False,
) -> str | None:
    """Return a single quiet JIT discovery hint line if allowed by anti-nagging rules, else None."""
    if json_mode or quiet or no_hints or not is_tty or os.environ.get("CI"):
        return None
    meta = JIT_HINT_CATALOG.get(hint_id)
    if not meta:
        return None
    import time as _time

    now = float(now_epoch) if now_epoch is not None else _time.time()
    state = load_hints_state(repo_root)
    hints = dict(state.get("hints") or {})
    entry = dict(hints.get(hint_id) or {})
    if entry.get("dismissed"):
        return None
    shown_count = int(entry.get("shown_count") or 0)
    if shown_count >= HINTS_MAX_AUTO_SHOWS:
        return None
    last_global = float(state.get("global_last_shown_epoch") or 0.0)
    if not bypass_cooldown and last_global > 0 and (now - last_global) < HINTS_GLOBAL_COOLDOWN_SECONDS:
        return None

    entry["shown_count"] = shown_count + 1
    entry["last_shown_epoch"] = now
    hints[hint_id] = entry
    state["hints"] = hints
    state["global_last_shown_epoch"] = now
    try:
        _save_hints_state(repo_root, state)
    except OSError:
        pass
    return meta["text"]


def upgrade_repo_profile(
    repo_root: Path | str,
    target_profile: str,
    *,
    apply: bool = False,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any]:
    """Preview or reversibly apply a Light <-> Full adoption profile transition.

    Never deletes any `_cns/` / `_eos/` cards, decisions, receipts, or modules.
    Writes a `0o600` backup under `.cns-local/profile_backup_<ts>.yaml` before applying.
    """
    cs = _storage_spi()
    clean_target = str(target_profile or "").strip().lower()
    if clean_target not in ("light", "full"):
        return {
            "ok": False,
            "exit_code": 2,
            "error": f"Invalid target profile {target_profile!r}; expected 'light' or 'full'.",
        }
    root = Path(repo_root).expanduser().resolve()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    is_posix = _store_is_posix(eff_store, root)
    cfg_exists = False
    raw_text = ""
    loaded: dict[str, Any] = {}
    if not is_posix and eff_store is not None:
        caps = eff_store.capabilities()
        mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
        cfg_ref = cs.ObjRef(
            backend=caps.backend_id,
            mount=mount_id,
            logical_key="cns/cns_repo_config.yaml",
        )
        cfg_path: Any = cfg_ref.uri
        try:
            raw_text = _spi_read_text(cfg_ref, repo_root=root, store=eff_store, viewer=viewer)
            cfg_exists = True
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            raise
        except cs.ArtifactNotFoundError:
            cfg_exists = False
        if cfg_exists:
            parsed = cns_config.yaml_safe_load(raw_text) or {}
            if not isinstance(parsed, dict):
                return {"ok": False, "exit_code": 2, "error": f"Config file is not a YAML mapping: {cfg_path}"}
            loaded = parsed
    else:
        cfg_path_obj = cns_config.resolve_repo_config_file(root)
        if cfg_path_obj is None:
            cfg_path_obj = root / "cns" / "cns_repo_config.yaml"
        if cfg_path_obj.is_symlink():
            return {"ok": False, "exit_code": 2, "error": f"Refusing symlinked config path: {cfg_path_obj}"}
        cfg_path = cfg_path_obj
        if cfg_path_obj.is_file():
            raw_text = _spi_read_text(cfg_path_obj, repo_root=root, store=eff_store, viewer=viewer)
            parsed = cns_config.yaml_safe_load(raw_text) or {}
            if not isinstance(parsed, dict):
                return {"ok": False, "exit_code": 2, "error": f"Config file is not a YAML mapping: {cfg_path_obj}"}
            loaded = parsed
            cfg_exists = True

    before_profile = str((loaded.get("adoption") or {}).get("profile") or "light").strip().lower()
    updated = json.loads(json.dumps(loaded))
    if not cfg_exists:
        updated.setdefault("runtime", "cli")
        updated.setdefault("min_cns_version", "2.8.0")
        updated.setdefault("tool_path", "cns")
    updated.setdefault("adoption", {})
    if not isinstance(updated["adoption"], dict):
        updated["adoption"] = {}
    updated["adoption"]["profile"] = clean_target

    updated.setdefault("preflight", {})
    if isinstance(updated["preflight"], dict):
        updated["preflight"].setdefault("mode", "light")
        updated["preflight"].setdefault("block_on", "hard_only")

    updated.setdefault("skeptic", {})
    if not isinstance(updated["skeptic"], dict):
        updated["skeptic"] = {}
    updated.setdefault("worktree", {})
    if not isinstance(updated["worktree"], dict):
        updated["worktree"] = {}
    updated.setdefault("validate", {})
    if not isinstance(updated["validate"], dict):
        updated["validate"] = {}

    if clean_target == "full":
        updated["skeptic"]["auto_on_done"] = True
        updated["skeptic"]["require_different_agent"] = True
        updated["skeptic"]["require_different_model_family"] = True
        updated["worktree"]["enabled"] = True
        updated["validate"]["worktree_check"] = True
    else:
        updated["skeptic"]["require_different_model_family"] = False
        updated["worktree"]["enabled"] = False
        updated["validate"]["worktree_check"] = False

    changes: list[dict[str, Any]] = []
    for section, keys in (
        ("adoption", ("profile",)),
        ("skeptic", ("auto_on_done", "require_different_agent", "require_different_model_family")),
        ("worktree", ("enabled",)),
        ("validate", ("worktree_check",)),
        ("preflight", ("mode", "block_on")),
    ):
        old_sec = loaded.get(section) if isinstance(loaded.get(section), dict) else {}
        new_sec = updated.get(section) if isinstance(updated.get(section), dict) else {}
        for k in keys:
            if old_sec.get(k) != new_sec.get(k):
                changes.append({"key": f"{section}.{k}", "before": old_sec.get(k), "after": new_sec.get(k)})

    backup_path: str | None = None
    if apply:
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        rendered_cfg = _quote_min_cns_version_yaml(yaml.safe_dump(updated, sort_keys=False, allow_unicode=True))
        if not is_posix and eff_store is not None:
            caps = eff_store.capabilities()
            mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
            if cfg_exists:
                b_ref = cs.ObjRef(
                    backend=caps.backend_id,
                    mount=mount_id,
                    logical_key=f".cns-local/profile_backup_{ts}.yaml",
                )
                _spi_write_text(
                    b_ref,
                    raw_text,
                    repo_root=root,
                    store=eff_store,
                    scope_id=cs.SCOPE_LOCAL_PRIVATE,
                    mode=0o600,
                )
                backup_path = b_ref.uri
            _spi_write_text(
                cfg_ref,
                rendered_cfg,
                repo_root=root,
                store=eff_store,
                scope_id=cs.SCOPE_PUBLIC,
            )
        else:
            local_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")
            local_dir.mkdir(parents=True, exist_ok=True)
            b_path = local_dir / f"profile_backup_{ts}.yaml"
            if cfg_exists:
                _spi_write_text(
                    b_path,
                    raw_text,
                    repo_root=root,
                    store=store,
                    scope_id=cs.SCOPE_LOCAL_PRIVATE,
                    mode=0o600,
                )
                try:
                    os.chmod(b_path, 0o600)
                except OSError:
                    pass
                backup_path = str(b_path)
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            _spi_write_text(
                cfg_path,
                rendered_cfg,
                repo_root=root,
                store=store,
                scope_id=cs.SCOPE_PUBLIC,
            )

    return {
        "ok": True,
        "exit_code": 0,
        "applied": bool(apply),
        "config_path": str(cfg_path),
        "before_profile": before_profile,
        "target_profile": clean_target,
        "changes": changes,
        "backup_path": backup_path,
        "reversible": True,
        "cards_deleted": 0,
    }


_DIAGNOSE_SKIP_DIRS: frozenset[str] = frozenset(
    {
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
        ".cns-local",
        ".eos-local",
        ".cns-board",
        ".eos-board",
    }
)


def _check_claude_shadowing(repo_root: Path) -> bool:
    """Return True iff ``CLAUDE.md`` exists alongside ``AGENTS.md`` without ``@AGENTS.md``."""
    agents_p = repo_root / "AGENTS.md"
    claude_p = repo_root / "CLAUDE.md"
    if not (agents_p.is_file() and claude_p.is_file()) or agents_p.is_symlink() or claude_p.is_symlink():
        return False
    try:
        txt = read_text_safe(claude_p, encoding="utf-8", errors="replace")
    except OSError:
        return False
    return not cns_rules_lint._has_agents_md_import(txt)


def _detect_repo_mcp_servers(repo_root: Path) -> set[str]:
    """Read-only shallow scan of project MCP config files for registered SwarmCNS server names."""
    found: set[str] = set()
    candidates = (
        ".mcp.json",
        ".cursor/mcp.json",
        ".codex/config.toml",
        ".claude/settings.json",
        ".claude/settings.local.json",
        ".vscode/mcp.json",
        "opencode.json",
        ".opencode/opencode.json",
        ".roo/mcp.json",
        ".cline/mcp.json",
    )
    for rel in candidates:
        p = repo_root / rel
        if p.is_symlink() or not p.is_file():
            continue
        try:
            raw = read_text_safe(p, encoding="utf-8", errors="replace")
        except OSError:
            continue
        low = raw.lower()
        for key in ("swarmcns", '"cns"', "[mcp_servers.cns]", "[mcp_servers.swarmcns]"):
            if key in low:
                found.add(rel)
                break
    return found


def diagnose_repo_setup(
    repo_root: Path | str,
    *,
    home_dir: Path | str | None = None,
    cns_home: Path | str | None = None,
    max_depth: int = 3,
    max_entries: int = 5000,
) -> dict[str, Any]:
    """Fast (<200ms) read-only shallow auto-diagnosis of repository characteristics.

    Detects brownfield vs greenfield, domain signals (``*.lean``/``*.tex`` -> ``research``,
    app/CI -> ``coding``, deploy/infra -> ``ops``), bounded scale tier, existing rule files
    and wrappers, ``CLAUDE.md`` shadowing ``AGENTS.md``, pre-purpose configs, and installed
    IDEs lacking bundle or MCP activation. Never writes to disk.
    """
    import time

    t0 = time.monotonic()
    root = Path(repo_root).expanduser().resolve()
    raw_home = Path(home_dir).expanduser() if home_dir is not None else Path.home()
    try:
        eff_home = raw_home.resolve()
    except OSError:
        eff_home = raw_home
    eff_cns_home = Path(cns_home).expanduser().resolve() if cns_home is not None else (eff_home / ".cns")

    domain_signals: dict[str, list[str]] = {"research": [], "coding": [], "ops": []}
    entries_sampled = 0
    has_non_dot_files = False
    truncated = False
    wrapper_candidates: list[str] = []

    def _add_sig(dom: str, marker: str) -> None:
        lst = domain_signals[dom]
        if marker not in lst and len(lst) < 8:
            lst.append(marker)

    if root.is_dir():
        for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
            cur = Path(dirpath)
            if cur.is_symlink():
                dirnames[:] = []
                continue
            try:
                rel_dir = cur.relative_to(root)
            except ValueError:
                dirnames[:] = []
                continue
            depth = len(rel_dir.parts)
            if depth >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = sorted(d for d in dirnames if d not in _DIAGNOSE_SKIP_DIRS)

            for dname in dirnames:
                dl = dname.lower()
                if dl in ("k8s", "helm", "terraform", "charts", "deploy"):
                    _add_sig("ops", dname + "/")
                elif dl in ("src", "app", "lib", "packages", "tests"):
                    _add_sig("coding", dname + "/")

            for fn in sorted(filenames):
                entries_sampled += 1
                if not fn.startswith("."):
                    has_non_dot_files = True
                fl = fn.lower()
                rel_f = (rel_dir / fn).as_posix() if depth > 0 else fn
                if fl in ("lakefile.lean", "lakefile.toml", "lean-toolchain") or fl.endswith(".lean"):
                    _add_sig("research", rel_f)
                elif fl.endswith(".tex") or fl.endswith(".bib"):
                    _add_sig("research", rel_f)
                elif fl in ("pyproject.toml", "package.json", "cargo.toml", "go.mod", "tsconfig.json", "makefile"):
                    _add_sig("coding", rel_f)
                elif fl in ("dockerfile", "docker-compose.yml", "docker-compose.yaml", "chart.yaml") or fl.endswith(".tf"):
                    _add_sig("ops", rel_f)
                if depth <= 1 and fn in ("cns", "cns.sh", "cns-wrapper", "cns_local.sh"):
                    wrapper_candidates.append(rel_f)
                if entries_sampled >= max_entries:
                    truncated = True
                    dirnames[:] = []
                    break
            if truncated:
                break

    if (root / ".github" / "workflows").is_dir():
        _add_sig("coding", ".github/workflows/")
    if (root / "deploy" / "charts").is_dir():
        _add_sig("ops", "deploy/charts/")

    existing_rules = [
        name
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", ".cursorrules", ".windsurfrules", ".clinerules", "opencode.md")
        if (root / name).is_file() and not (root / name).is_symlink()
    ]
    has_cns_cfg = (root / "cns" / "cns_repo_config.yaml").is_file() or (root / "eos" / "eos_repo_config.yaml").is_file() or (root / "eos" / "cns_repo_config.yaml").is_file()
    has_cns_state = (root / "specs" / "CNS_HOME.md").is_file() or (root / "specs" / "EOS_HOME.md").is_file() or (root / "_cns").is_dir() or (root / "_eos").is_dir()
    pre_purpose_repo = False
    if has_cns_cfg:
        cfg_file = next(
            (
                root / rel
                for rel in ("cns/cns_repo_config.yaml", "eos/cns_repo_config.yaml", "eos/eos_repo_config.yaml")
                if (root / rel).is_file() and not (root / rel).is_symlink()
            ),
            None,
        )
        if cfg_file is not None:
            try:
                cfg_txt = read_text_safe(cfg_file, encoding="utf-8", errors="replace")
                if "purposes:" not in cfg_txt and "purpose:" not in cfg_txt:
                    pre_purpose_repo = True
            except OSError:
                pass

    is_brownfield = bool(
        has_non_dot_files
        and (
            bool(existing_rules)
            or bool(domain_signals["research"])
            or bool(domain_signals["coding"])
            or bool(domain_signals["ops"])
            or (root / "specs").is_dir()
            or entries_sampled >= 5
        )
    )
    mode = "brownfield" if is_brownfield else "greenfield"

    scores = {k: len(v) for k, v in domain_signals.items()}
    best_domain = max(scores, key=lambda k: (scores[k], 1 if k == "research" else 0)) if any(scores.values()) else "general"

    if truncated or entries_sampled >= 1000:
        scale_tier = "large"
    elif entries_sampled >= 150:
        scale_tier = "medium"
    else:
        scale_tier = "small"

    claude_shadows_agents = _check_claude_shadowing(root)
    project_mcp_configs = sorted(_detect_repo_mcp_servers(root))

    detected_clients = cns_clients.detect_installed_clients(root, home_dir=eff_home)
    ide_activation: list[dict[str, Any]] = []
    for cl in detected_clients:
        cid = str(cl.get("client_id") or "")
        spec = cns_clients.CLIENT_SPECS_BY_ID.get(cid)
        bundle_installed = False
        if spec is not None and spec.plugin_prefix_rel:
            pdir = eff_home.joinpath(*Path(spec.plugin_prefix_rel).parts)
            if cid == "antigravity":
                bundle_installed = (pdir / "plugins" / "cns" / "plugin.json").is_file() or (pdir / "plugins" / "eos" / "plugin.json").is_file()
            else:
                bundle_installed = (pdir / ".cns-plugin.json").is_file() or (pdir / ".eos-plugin.json").is_file()
        mcp_registered = bool(project_mcp_configs)
        if not mcp_registered and cid == "claude":
            cj = eff_home / ".claude.json"
            try:
                if cj.is_file() and not cj.is_symlink():
                    cj_low = read_text_safe(cj, encoding="utf-8", errors="replace").lower()
                    mcp_registered = "swarmcns" in cj_low or '"cns"' in cj_low
            except OSError:
                mcp_registered = False
        elif not mcp_registered and cid == "codex":
            cfg_t = eff_home / ".codex" / "config.toml"
            if cfg_t.is_file() and not cfg_t.is_symlink():
                try:
                    t_low = read_text_safe(cfg_t, encoding="utf-8", errors="replace").lower()
                    mcp_registered = "[mcp_servers.swarmcns]" in t_low or "[mcp_servers.cns]" in t_low
                except OSError:
                    pass
        state = (
            "active"
            if (bundle_installed and mcp_registered)
            else ("installed_not_activated" if bundle_installed else "missing_optional_bundle")
        )
        ide_activation.append(
            {
                "client_id": cid,
                "display_name": cl.get("display_name") or cid,
                "in_repo": bool(cl.get("in_repo")),
                "in_home": bool(cl.get("in_home")),
                "bundle_installed": bundle_installed,
                "mcp_registered": mcp_registered,
                "state": state,
            }
        )

    # Conservative default: private/research signals default to no_push
    rec_push_policy = "no_push" if (best_domain == "research" or not is_brownfield) else "no_push"
    rec_privacy_posture = "private_may_publish" if best_domain == "research" else "private_team"

    safe_auto_mechanics = {
        "tree_index_fts5": True,
        "prune_lake_and_archives": bool(domain_signals["research"] or scale_tier == "large"),
        "claude_agents_import": claude_shadows_agents,
    }
    recommended_policy = {
        "purpose": best_domain,
        "privacy_posture": rec_privacy_posture,
        "push_policy": rec_push_policy,
        "ide_mcp_profile": "readonly",
    }
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        "repo_root": str(root),
        "mode": mode,
        "domain": best_domain,
        "domain_signals": domain_signals,
        "scale_tier": scale_tier,
        "entries_sampled": entries_sampled,
        "truncated": truncated,
        "existing_files": {
            "rule_files": existing_rules,
            "has_gitignore": (root / ".gitignore").is_file(),
            "has_cns_config": has_cns_cfg,
            "has_cns_state": has_cns_state,
            "custom_wrappers": wrapper_candidates,
            "project_mcp_configs": project_mcp_configs,
        },
        "pre_purpose_repo": pre_purpose_repo,
        "claude_shadows_agents": claude_shadows_agents,
        "global_cli_installed": (eff_cns_home / "bin" / "cns").is_file(),
        "installed_ides": ide_activation,
        "safe_auto_mechanics": safe_auto_mechanics,
        "recommended_policy": recommended_policy,
        "dry_run_safe": True,
        "elapsed_ms": elapsed_ms,
    }


def format_repo_diagnosis_screen(diag: dict[str, Any]) -> str:
    """Format ``diagnose_repo_setup()`` as a concise 1-screen Recommended Profile."""
    pol = diag.get("recommended_policy") or {}
    mech = diag.get("safe_auto_mechanics") or {}
    ef = diag.get("existing_files") or {}
    ides = diag.get("installed_ides") or []
    lines = [
        f"Recommended Profile ({diag.get('mode')}, domain={diag.get('domain')}, scale={diag.get('scale_tier')}, {diag.get('elapsed_ms', 0)}ms):",
        f"  Policy choices (confirm before applying):",
        f"    purpose={pol.get('purpose')}  privacy_posture={pol.get('privacy_posture')}  push_policy={pol.get('push_policy')}  mcp_profile={pol.get('ide_mcp_profile')}",
        f"  Safe auto-applied mechanics:",
        f"    tree_index_fts5={bool(mech.get('tree_index_fts5'))}  prune_lake_and_archives={bool(mech.get('prune_lake_and_archives'))}  claude_agents_import={bool(mech.get('claude_agents_import'))}",
    ]
    if diag.get("claude_shadows_agents"):
        lines.append("  Warning: CLAUDE.md exists alongside AGENTS.md without '@AGENTS.md' (shadowing shared rules).")
    if diag.get("pre_purpose_repo"):
        lines.append("  Note: pre-purpose config detected; preview changes with `cns onboard --refresh --dry-run`.")
    if ef.get("rule_files"):
        lines.append(f"  Existing rules: {', '.join(ef['rule_files'])}")
    if ef.get("project_mcp_configs"):
        lines.append(f"  Existing MCP:   {', '.join(ef['project_mcp_configs'])}")
    if ides:
        ide_summary = ", ".join(f"{i['client_id']} ({i['state']})" for i in ides[:6])
        lines.append(f"  Installed IDEs: {ide_summary}")
    return "\n".join(lines)


__all__ = [
    "AUTOPILOT_COST_ADVISORY",
    "CNS_INIT_RULE_BLOCK_BODY",
    "CNS_INIT_RULE_BLOCK_BODY_VENDORED",
    "MAX_INIT_RULE_BLOCK_CHARS",
    "MAX_TODO_FILE_BYTES",
    "MAX_TODO_ITEMS",
    "MAX_TODO_SCAN_FILES",
    "REQUIRED_GITIGNORE_ENTRIES",
    "REPO_PURPOSE_CATALOG",
    "STARTER_OPS_ACTION_POLICY_YAML",
    "THIN_GITIGNORE_ENTRIES",
    "VALID_INIT_GATE_DECISIONS",
    "VALID_INIT_MARKER_STATES",
    "VALID_INIT_MODES",
    "VALID_REPO_PURPOSES",
    "build_profiler_hints",
    "build_purpose_plan",
    "build_rule_file_content",
    "build_verified_badge_snippet",
    "detect_repo_purposes",
    "diagnose_repo_setup",
    "evaluate_init_target_gate",
    "format_init_summary",
    "format_repo_diagnosis_screen",
    "parse_repo_purposes",
    "resolve_framework_dir",
    "resolve_instructions_dir",
    "run_repo_init",
    "validate_tool_path",
    "xray_repo",
]
