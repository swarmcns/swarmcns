#!/usr/bin/env python3
"""Install the out-of-repo Global Trusted SwarmCNS runtime (`~/.cns/trusted` + `~/.cns/bin/cns`).

Running `~/.cns/bin/cns --repo /path/to/untrusted-repo ...` executes ONLY the
verified framework files inside `~/.cns/trusted/` (never importing `.py` code from
the target repository) and stores `~/.cns/trusted/OFFICIAL_MANIFEST.json` so
`cns verify-repo` can detect tampered forks even if `<repo>/cns/CNS_MANIFEST.json`
or `<repo>/eos/CNS_MANIFEST.json` was rewritten by an attacker.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_FRAMEWORK_DIR = str(ROOT / "framework")
if _FRAMEWORK_DIR not in sys.path:
    sys.path.insert(0, _FRAMEWORK_DIR)
_SCRIPTS_DIR = str(ROOT / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from cns_version import CNS_VERSION  # noqa: E402
from cns_trust import CORE_REQUIRED_EOS_FILES, PRESERVED_UNHASHED_EOS_FILES, is_legacy_v1_shipped_rel  # noqa: E402
import cns_selforg  # noqa: E402
import cns_service  # noqa: E402
import install_plugin  # noqa: E402

OFFICIAL_UPSTREAM_REPO = "swarmcns/swarmcns"
OFFICIAL_SOURCE_URL = "https://github.com/swarmcns/swarmcns"
PRESERVED_IN_REPO = PRESERVED_UNHASHED_EOS_FILES
RUNTIME_PIN_FILENAME = "runtime.json"
RUNTIME_PIN_SCHEMA_VERSION = 1
PLUGIN_ENTRY_POINT_GROUP = "swarmcns.plugins"
MIN_PREFERRED_PYTHON: tuple[int, int] = (3, 10)
_APPLE_CLT_PYTHON_PATHS: frozenset[str] = frozenset({"/usr/bin/python3", "/usr/bin/python"})


def _atomic_write_bytes(dest: Path, data: bytes, *, mode: int = 0o644) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not dest.is_symlink():
        try:
            os.chmod(dest, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
    fd, tmp_raw = tempfile.mkstemp(prefix=".cns-global.", suffix=".tmp", dir=str(dest.parent))
    tmp = Path(tmp_raw)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.chmod(tmp, mode)
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _is_ignored_global_source(path: Path) -> bool:
    return (
        "__pycache__" in path.parts
        or path.is_symlink()
        or path.suffix in (".pyc", ".pyo")
        or path.name in (".DS_Store", "Thumbs.db", "desktop.ini")
        or path.name.startswith("._")
    )


LOCAL_TRUSTED_LEDGER_FILES = frozenset(
    {
        "OFFICIAL_MANIFEST.json",
        "CNS_GLOBAL_SAFETY_RULE.md",
        "git_hooks.json",
        "OFFICIAL_SIGNERS",
    }
)


def _build_official_manifest(
    trusted_dir: Path,
    *,
    shipped_rel_files: set[str] | frozenset[str] | None = None,
) -> dict[str, object]:
    file_sha256: dict[str, str] = {}
    for p in sorted(trusted_dir.rglob("*")):
        if _is_ignored_global_source(p) or not p.is_file():
            continue
        rel = p.relative_to(trusted_dir).as_posix()
        if rel in PRESERVED_IN_REPO or rel in LOCAL_TRUSTED_LEDGER_FILES:
            continue
        if rel.startswith(("footers/", "instructions/")):
            continue
        if shipped_rel_files is not None and rel not in shipped_rel_files:
            continue
        file_sha256[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return {
        "schema_version": 1,
        "cns_version": CNS_VERSION,
        "installed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "upstream_repo": OFFICIAL_UPSTREAM_REPO,
        "official_source_url": OFFICIAL_SOURCE_URL,
        "file_sha256": file_sha256,
    }


def _launcher_script(python_exe: str, trusted_dir: Path) -> str:
    py_code = (
        "import os, runpy, sys\n"
        f"TRUSTED_DIR = {str(trusted_dir)!r}\n"
        "_SUBS = ('', 'cns', 'eos', 'modules', os.path.join('cns', 'modules'), os.path.join('eos', 'modules'))\n"
        "def _git_wt_roots(anc):\n"
        "    dg = os.path.join(anc, '.git')\n"
        "    try:\n"
        "        if os.path.islink(dg) or not os.path.isfile(dg):\n"
        "            return []\n"
        "        with open(dg, encoding='utf-8', errors='replace') as fh:\n"
        "            raw = fh.read(4096)\n"
        "    except OSError:\n"
        "        return []\n"
        "    gd = ''\n"
        "    for ln in raw.splitlines():\n"
        "        s = ln.strip()\n"
        "        if s.lower().startswith('gitdir:'):\n"
        "            gd = s[7:].strip()\n"
        "            break\n"
        "    if not gd:\n"
        "        return []\n"
        "    gde = os.path.expanduser(gd)\n"
        "    gda = os.path.abspath(gde if os.path.isabs(gde) else os.path.join(anc, gde))\n"
        "    out = [gda, os.path.realpath(gda)]\n"
        "    for base in (gda, os.path.realpath(gda)):\n"
        "        cf = os.path.join(base, 'commondir')\n"
        "        try:\n"
        "            if os.path.islink(cf) or not os.path.isfile(cf):\n"
        "                continue\n"
        "            with open(cf, encoding='utf-8', errors='replace') as cfh:\n"
        "                lns = [x.strip() for x in cfh.read(4096).splitlines() if x.strip()]\n"
        "        except OSError:\n"
        "            lns = []\n"
        "        if lns:\n"
        "            cde = os.path.expanduser(lns[0])\n"
        "            ca = os.path.abspath(cde if os.path.isabs(cde) else os.path.join(base, cde))\n"
        "            out.extend((ca, os.path.realpath(ca)))\n"
        "    return out\n"
        "def _block_tree(path, base_cwd):\n"
        "    out, seen = set(), set()\n"
        "    if not path or not str(path).strip():\n"
        "        return out\n"
        "    exp = os.path.expanduser(str(path))\n"
        "    a0 = os.path.abspath(exp if os.path.isabs(exp) else os.path.join(base_cwd, exp))\n"
        "    q = [a0, os.path.realpath(a0)]\n"
        "    while q:\n"
        "        cur = q.pop()\n"
        "        while cur not in seen:\n"
        "            seen.add(cur)\n"
        "            rc = os.path.realpath(cur)\n"
        "            if rc != cur and rc not in seen:\n"
        "                q.append(rc)\n"
        "            for sub in _SUBS:\n"
        "                cand = os.path.normpath(os.path.join(cur, sub)) if sub else cur\n"
        "                out.add(cand)\n"
        "                out.add(os.path.realpath(cand))\n"
        "            for xr in _git_wt_roots(cur):\n"
        "                if xr not in seen:\n"
        "                    q.append(xr)\n"
        "            parent = os.path.dirname(cur)\n"
        "            if parent == cur:\n"
        "                break\n"
        "            cur = parent\n"
        "    return out\n"
        "base_cwd = os.getcwd()\n"
        "blocked = _block_tree(base_cwd, base_cwd)\n"
        "for idx, tok in enumerate(sys.argv[1:]):\n"
        "    if tok == '--repo' and idx + 2 < len(sys.argv):\n"
        "        blocked.update(_block_tree(sys.argv[idx + 2], base_cwd))\n"
        "    elif tok.startswith('--repo='):\n"
        "        blocked.update(_block_tree(tok.split('=', 1)[1], base_cwd))\n"
        "os.environ.pop('PYTHONPATH', None)\n"
        "os.environ.pop('PYTHONSTARTUP', None)\n"
        "td_abs = os.path.abspath(os.path.expanduser(TRUSTED_DIR))\n"
        "td_real = os.path.realpath(td_abs)\n"
        "clean_path = []\n"
        "for p in sys.path:\n"
        "    if p in ('', '.'):\n"
        "        continue\n"
        "    ep = os.path.expanduser(p)\n"
        "    ap = os.path.abspath(ep if os.path.isabs(ep) else os.path.join(base_cwd, ep))\n"
        "    rp = os.path.realpath(ap)\n"
        "    if ap in blocked or rp in blocked or ap in (td_abs, td_real) or rp in (td_abs, td_real):\n"
        "        continue\n"
        "    clean_path.append(p)\n"
        "sys.path[:] = [td_real, *clean_path]\n"
        "os.environ.setdefault('CNS_TRUSTED_RUNTIME', '1')\n"
        "os.environ.setdefault('EOS_TRUSTED_RUNTIME', '1')\n"
        "sys.argv[0] = os.path.join(td_real, 'epic.py')\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    return (
        "#!/bin/sh\n"
        "# Trusted out-of-repo SwarmCNS CLI launcher (strips PYTHONPATH/PYTHONSTARTUP before Python starts).\n"
        "unset PYTHONPATH\n"
        "unset PYTHONSTARTUP\n"
        f"exec {shlex.quote(python_exe)} -c {shlex.quote(py_code)} \"$@\"\n"
    )


def _cns_alias_wrapper_script() -> str:
    return (
        "#!/bin/sh\n"
        "# Convenience SwarmCNS CLI alias delegating cleanly to 'cns'.\n"
        "SCRIPT_DIR=$(CDPATH= cd -- \"$(dirname -- \"$0\")\" && pwd)\n"
        "exec \"$SCRIPT_DIR/cns\" \"$@\"\n"
    )


def _legacy_eos_wrapper_script() -> str:
    return (
        "#!/bin/sh\n"
        "# Deprecated EOS compatibility alias delegating to SwarmCNS CLI.\n"
        "if [ -t 2 ] && [ -z \"${CNS_SUPPRESS_DEPRECATION_WARNING:-}\" ]; then\n"
        "  echo \"[cns] WARNING: 'eos' command is deprecated in v2.0.0; use 'cns' instead (set CNS_SUPPRESS_DEPRECATION_WARNING=1 to silence).\" >&2\n"
        "fi\n"
        "SCRIPT_DIR=$(CDPATH= cd -- \"$(dirname -- \"$0\")\" && pwd)\n"
        "exec \"$SCRIPT_DIR/cns\" \"$@\"\n"
    )


def _path_is_inside(candidate: str, root: Path) -> bool:
    try:
        return Path(candidate).resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def _probe_python_info(python_exe: str) -> dict[str, Any] | None:
    """Probe an interpreter for its version tuple and whether ``yaml`` is importable."""
    probe_code = (
        "import json, sys\n"
        "try:\n"
        "    import yaml  # noqa: F401\n"
        "    has_yaml = True\n"
        "except Exception:\n"
        "    has_yaml = False\n"
        "print(json.dumps({'version': list(sys.version_info[:3]), 'has_yaml': has_yaml}))\n"
    )
    try:
        proc = subprocess.run(
            [python_exe, "-c", probe_code],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode != 0:
            return None
        data = json.loads((proc.stdout or "").strip().splitlines()[-1])
        ver_list = data.get("version")
        if not isinstance(ver_list, list) or len(ver_list) < 2:
            return None
        nums = tuple(int(x) for x in ver_list[:3])
        while len(nums) < 3:
            nums = (*nums, 0)
        return {
            "version_tuple": nums,
            "python_version": ".".join(str(x) for x in nums),
            "has_yaml": bool(data.get("has_yaml")),
        }
    except (OSError, subprocess.SubprocessError, ValueError, IndexError, KeyError, TypeError):
        return None


def _select_global_python(python_exe: str | None = None) -> str:
    """Select a non-symlink out-of-repo Python interpreter for ``~/.cns/bin/cns``.

    Preference order:
      1. Python >= 3.10 with ``yaml`` installed (avoiding Apple CLT 3.9.6).
      2. Any Python >= 3.10.
      3. Older Python with ``yaml`` installed.
      4. First usable non-symlink out-of-repo Python.
    """
    if python_exe:
        raw_explicit = os.path.expanduser(str(python_exe).strip())
        if not raw_explicit or "\x00" in raw_explicit:
            raise ValueError(f"Invalid explicit python_exe: {python_exe!r}")
        real_explicit = os.path.realpath(raw_explicit)
        if (
            os.path.islink(real_explicit)
            or not os.path.isfile(real_explicit)
            or not os.access(real_explicit, os.X_OK)
            or _path_is_inside(real_explicit, ROOT)
        ):
            raise ValueError(
                f"Explicit python_exe must be an executable non-symlink file outside repo root: {python_exe!r}"
            )
        return real_explicit

    raw_candidates: list[str] = [sys.executable]
    conda_prefix = os.environ.get("CONDA_PREFIX", "").strip()
    if conda_prefix:
        raw_candidates.append(str(Path(conda_prefix) / "bin" / "python"))
        raw_candidates.append(str(Path(conda_prefix) / "bin" / "python3"))
    for name in ("python3", "python3.13", "python3.12", "python3.11", "python3.10"):
        found = shutil.which(name)
        if found:
            raw_candidates.append(found)
    raw_candidates.extend(
        (
            "/opt/homebrew/bin/python3",
            "/opt/homebrew/bin/python3.13",
            "/opt/homebrew/bin/python3.12",
            "/opt/homebrew/bin/python3.11",
            "/opt/homebrew/bin/python3.10",
            "/usr/local/bin/python3",
            str(Path.home() / ".pyenv" / "shims" / "python3"),
            "/usr/bin/python3",
        )
    )

    real_candidates: list[tuple[int, str, bool]] = []
    seen_real: set[str] = set()
    for idx, cand in enumerate(raw_candidates):
        if not cand:
            continue
        is_apple_clt = os.path.abspath(cand) in _APPLE_CLT_PYTHON_PATHS
        real = os.path.realpath(cand)
        if real in seen_real:
            continue
        if not os.path.isfile(real) or os.path.islink(real) or not os.access(real, os.X_OK):
            continue
        if _path_is_inside(real, ROOT):
            continue
        seen_real.add(real)
        real_candidates.append((idx, real, is_apple_clt or (real in _APPLE_CLT_PYTHON_PATHS)))

    if not real_candidates:
        return os.path.realpath(sys.executable) if sys.executable else "/usr/bin/env python3"

    best_key: tuple[int, int, int, int] | None = None
    best_path: str | None = None
    for idx, real, is_clt in real_candidates:
        info = _probe_python_info(real)
        if info is None:
            continue
        ver = info["version_tuple"]
        ge_310 = 1 if ver >= MIN_PREFERRED_PYTHON else 0
        has_yaml = 1 if info["has_yaml"] else 0
        not_clt = 0 if is_clt else 1
        # Prioritize >= 3.10, then yaml, then non-Apple-CLT, then earlier discovery order
        rank = (ge_310, has_yaml, not_clt, -idx)
        if best_key is None or rank > best_key:
            best_key = rank
            best_path = real

    if best_path is not None:
        return best_path
    return real_candidates[0][1]


def write_runtime_pin(
    prefix: Path | str | None = None,
    *,
    python_exe: str | None = None,
    entry_point_group: str = PLUGIN_ENTRY_POINT_GROUP,
    source_dir: Path | str | None = None,
) -> Path:
    """Atomically persist ``<prefix>/runtime.json`` (``0o600``) pinning the global Python runtime."""
    base = _resolve_global_prefix(prefix)
    base.mkdir(parents=True, exist_ok=True)
    pin_path = base / RUNTIME_PIN_FILENAME
    if pin_path.is_symlink():
        raise RuntimeError(f"Refusing symlinked runtime pin file: {pin_path}")
    py = _select_global_python(python_exe)
    info = _probe_python_info(py) if os.path.isfile(py) else None
    py_ver = (
        str(info["python_version"])
        if info is not None
        else (f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")
    )
    resolved_source_dir = (
        Path(source_dir).expanduser().resolve() if source_dir is not None else ROOT.resolve()
    )
    payload: dict[str, Any] = {
        "schema_version": RUNTIME_PIN_SCHEMA_VERSION,
        "runtime_python": py,
        "python_version": py_ver,
        "source_dir": str(resolved_source_dir),
        "selected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "entry_point_group": str(entry_point_group or PLUGIN_ENTRY_POINT_GROUP),
    }
    _atomic_write_bytes(pin_path, (json.dumps(payload, indent=2) + "\n").encode("utf-8"), mode=0o600)
    return pin_path


def read_runtime_pin(prefix: Path | str | None = None) -> dict[str, Any] | None:
    """Read and validate ``<prefix>/runtime.json`` (refusing symlinks)."""
    base = _resolve_global_prefix(prefix)
    pin_path = base / RUNTIME_PIN_FILENAME
    if pin_path.is_symlink() or not pin_path.is_file():
        return None
    try:
        data = json.loads(pin_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    raw_py = data.get("runtime_python")
    if not isinstance(raw_py, str) or not raw_py.strip():
        return None
    return data


def _resolve_global_prefix(prefix: Path | str | None = None) -> Path:
    if prefix is not None:
        return Path(prefix).expanduser().resolve()
    for env_key in ("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME"):
        env_home = os.environ.get(env_key, "").strip()
        if env_home:
            return Path(env_home).expanduser().resolve()
    return (Path.home() / ".cns").resolve()


def _sync_trusted_dir(trusted_dir: Path) -> tuple[dict[str, object], Path]:
    """Populate/refresh a read-only ``trusted/`` runtime directory and write ``OFFICIAL_MANIFEST.json``."""
    trusted_dir.mkdir(parents=True, exist_ok=True)
    trusted_res = trusted_dir.resolve()
    current_rel_files: set[str] = set()

    for src in sorted((ROOT / "framework").rglob("*")):
        if _is_ignored_global_source(src):
            continue
        rel = src.relative_to(ROOT / "framework")
        dest = trusted_dir / rel
        if src.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
        elif src.is_file():
            rel_posix = rel.as_posix()
            current_rel_files.add(rel_posix)
            data = src.read_bytes()
            if rel_posix == "cns_repo_config.yaml":
                data = data.replace(b"tool_path: framework/epic.py", b"tool_path: cns")
            _atomic_write_bytes(dest, data, mode=0o444)

    for extra_name in ("CNS_AGENT_RULES.md", "EPIC_DEVELOPMENT_DISCIPLINE.md", "CNS_GLOBAL_SAFETY_RULE.md"):
        extra_src = ROOT / "instructions" / extra_name
        if extra_src.is_file():
            current_rel_files.add(extra_name)
            _atomic_write_bytes(trusted_dir / extra_name, extra_src.read_bytes(), mode=0o444)

    for instr_name in ("AGENTS.example.md", "CNS_AGENT_RULES.md", "EPIC_DEVELOPMENT_DISCIPLINE.md"):
        instr_src = ROOT / "instructions" / instr_name
        if instr_src.is_file():
            _atomic_write_bytes(trusted_dir / "instructions" / instr_name, instr_src.read_bytes(), mode=0o444)

    opencode_src = ROOT / "plugins" / "opencode-swarmcns" / "cns.ts"
    if opencode_src.is_file() and not opencode_src.is_symlink():
        current_rel_files.add("_opencode_plugin/cns.ts")
        _atomic_write_bytes(trusted_dir / "_opencode_plugin" / "cns.ts", opencode_src.read_bytes(), mode=0o444)

    modules_root = ROOT / "modules"
    if modules_root.is_dir():
        for mod_src in sorted(modules_root.rglob("*")):
            if _is_ignored_global_source(mod_src):
                continue
            rel = mod_src.relative_to(modules_root)
            dest = trusted_dir / "modules" / rel
            if mod_src.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            elif mod_src.is_file():
                current_rel_files.add(f"modules/{rel.as_posix()}")
                _atomic_write_bytes(dest, mod_src.read_bytes(), mode=0o444)

    # Prune obsolete legacy v1.x framework files from trusted_dir so OFFICIAL_MANIFEST.json stays synced with v2.x
    for existing in sorted(trusted_dir.rglob("*")):
        if existing.is_symlink() or not existing.is_file():
            continue
        try:
            if not existing.resolve().is_relative_to(trusted_res):
                continue
        except OSError:
            continue
        rel_posix = existing.relative_to(trusted_dir).as_posix()
        if rel_posix in current_rel_files or rel_posix == "OFFICIAL_MANIFEST.json":
            continue
        if is_legacy_v1_shipped_rel(rel_posix, include_manifest=True):
            try:
                os.chmod(existing, stat.S_IRUSR | stat.S_IWUSR)
            except OSError:
                pass
            try:
                existing.unlink()
            except OSError:
                pass

    manifest = _build_official_manifest(trusted_dir, shipped_rel_files=current_rel_files)
    _staged_v19_core = frozenset(
        {
            "cns_remote_transport.py",
            "cns_v19_gates.py",
            "cns_cross_repo.py",
            "cns_mandates.py",
        }
    )
    missing_core = [
        f
        for f in CORE_REQUIRED_EOS_FILES
        if f not in manifest["file_sha256"]
        and (f not in _staged_v19_core or (ROOT / "framework" / f).is_file())
    ]
    if missing_core:
        raise RuntimeError(
            f"Refusing global SwarmCNS install: missing required core runtime file(s) in {trusted_dir}: {', '.join(missing_core)}"
        )
    manifest_path = trusted_dir / "OFFICIAL_MANIFEST.json"
    _atomic_write_bytes(manifest_path, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"), mode=0o444)
    return manifest, manifest_path


def _legacy_eos_trusted_candidates(base: Path, home_dir: Path | str | None = None) -> list[Path]:
    """Return existing non-symlink legacy ``.eos/trusted`` directories that should stay synced on ``--upgrade``."""
    candidates: list[Path] = []
    if base.name == ".cns":
        candidates.append(base.parent / ".eos" / "trusted")
    if home_dir is not None:
        candidates.append(Path(home_dir).expanduser().resolve() / ".eos" / "trusted")
    out: list[Path] = []
    seen: set[Path] = set()
    primary_trusted = (base / "trusted").resolve() if (base / "trusted").exists() else (base / "trusted")
    for cand in candidates:
        eos_parent = cand.parent
        if eos_parent.is_symlink() or cand.is_symlink() or not cand.is_dir():
            continue
        try:
            res_cand = cand.resolve()
        except OSError:
            continue
        if res_cand == primary_trusted or res_cand in seen:
            continue
        seen.add(res_cand)
        out.append(cand)
    return out


def install_global_cns(
    prefix: Path | str | None = None,
    *,
    python_exe: str | None = None,
    install_global_rule_to: Path | str | None = None,
    upgrade: bool = False,
    force: bool = False,
    home_dir: Path | str | None = None,
    exclude_repo: Path | str | None = None,
) -> dict[str, Path]:
    """Install read-only official SwarmCNS runtime to ``<prefix>/trusted`` and launcher to ``<prefix>/bin/cns``.

    Acquires ``<prefix>/shared_runtime.lock`` (OS ``fcntl.flock``) and refuses to
    overwrite an existing shared runtime while registered sibling repos have live
    claimed/editing sessions unless ``force=True`` (idle board-only sessions and
    maintenance ``HOLD`` control posts do not block).
    """
    base = _resolve_global_prefix(prefix)
    trusted_dir = base / "trusted"
    bin_dir = base / "bin"
    check_busy = bool(upgrade or trusted_dir.exists())

    with cns_selforg.SharedRuntimeLock(
        global_home=base,
        timeout_seconds=0.0,
        holder="install_global",
        check_busy=check_busy,
        exclude_repo=exclude_repo,
        force=force,
    ):
        bin_dir.mkdir(parents=True, exist_ok=True)

        _manifest, manifest_path = _sync_trusted_dir(trusted_dir)

        legacy_manifest_paths: list[Path] = []
        if upgrade:
            for legacy_trusted in _legacy_eos_trusted_candidates(base, home_dir=home_dir):
                _l_manifest, l_manifest_path = _sync_trusted_dir(legacy_trusted)
                legacy_manifest_paths.append(l_manifest_path)

        launcher_path = bin_dir / "cns"
        scns_launcher_path = bin_dir / "scns"
        swarmcns_launcher_path = bin_dir / "swarmcns"
        legacy_launcher_path = bin_dir / "eos"
        py = _select_global_python(python_exe)
        runtime_pin_path = write_runtime_pin(base, python_exe=py)
        _atomic_write_bytes(launcher_path, _launcher_script(py, trusted_dir).encode("utf-8"), mode=0o755)
        _atomic_write_bytes(scns_launcher_path, _cns_alias_wrapper_script().encode("utf-8"), mode=0o755)
        _atomic_write_bytes(swarmcns_launcher_path, _cns_alias_wrapper_script().encode("utf-8"), mode=0o755)
        _atomic_write_bytes(legacy_launcher_path, _legacy_eos_wrapper_script().encode("utf-8"), mode=0o755)

        out: dict[str, Path] = {
            "prefix": base,
            "trusted_dir": trusted_dir,
            "manifest_path": manifest_path,
            "runtime_pin_path": runtime_pin_path,
            "launcher_path": launcher_path,
            "scns_launcher_path": scns_launcher_path,
            "swarmcns_launcher_path": swarmcns_launcher_path,
            "legacy_launcher_path": legacy_launcher_path,
        }
        if legacy_manifest_paths:
            out["legacy_manifest_path"] = legacy_manifest_paths[0]
        if install_global_rule_to is not None:
            rule_dest_dir = Path(install_global_rule_to).expanduser().resolve()
            rule_dest_dir.mkdir(parents=True, exist_ok=True)
            rule_dest = rule_dest_dir / "cns-global-safety.md"
            legacy_rule_dest = rule_dest_dir / "eos-global-safety.md"
            rule_src = ROOT / "instructions" / "CNS_GLOBAL_SAFETY_RULE.md"
            existing_rule = rule_dest if rule_dest.exists() else (legacy_rule_dest if legacy_rule_dest.exists() else None)
            if existing_rule is not None and not (upgrade or force):
                out["global_rule_preserved"] = existing_rule
            else:
                rule_bytes = rule_src.read_bytes()
                _atomic_write_bytes(rule_dest, rule_bytes, mode=0o644)
                if legacy_rule_dest.exists() and not legacy_rule_dest.is_symlink():
                    _atomic_write_bytes(legacy_rule_dest, rule_bytes, mode=0o644)
                out["global_rule_path"] = rule_dest
        return out


install_global_eos = install_global_cns


def _audit_global_rules_and_plugins(current_version: str, *, home_dir: Path | None = None) -> dict[str, Any]:
    """Read-only hygiene scan after global install/upgrade: detect stale global IDE rules or IDE plugins."""
    stale_rules: list[dict[str, Any]] = []
    stale_plugins: list[dict[str, Any]] = []
    plugin_upgrade_hint: str | None = None
    raw_home = home_dir if home_dir is not None else Path.home()
    eff_home = Path(raw_home).expanduser()
    try:
        eff_home = eff_home.resolve()
    except OSError:
        pass
    try:
        import cns_doctor
        import cns_rules_lint

        for gf in cns_rules_lint._discover_global_rule_files(eff_home):
            try:
                gtext = gf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "eos" not in gtext.lower():
                continue
            for lineno, stale_v, _excerpt in cns_doctor._find_stale_eos_version_refs(gf, current_version):
                stale_rules.append({"path": str(gf), "line": lineno, "stale_version": stale_v})
    except Exception:  # noqa: BLE001
        pass

    def _parse_sv(ver: str | None) -> tuple[int, int, int] | None:
        if not ver:
            return None
        parts = ver.strip().lstrip("v").split("-")[0].split(".")
        if len(parts) < 2 or not all(pt.isdigit() for pt in parts[:3]):
            return None
        nums = [int(pt) for pt in parts[:3]]
        while len(nums) < 3:
            nums.append(0)
        return (nums[0], nums[1], nums[2])

    cur_sv = _parse_sv(current_version)
    for p in install_plugin.detect_installed_plugins(home_dir=eff_home):
        pver = p.get("version")
        p_sv = _parse_sv(str(pver) if pver else None)
        is_stale = p_sv is None or (cur_sv is not None and p_sv < cur_sv)
        if is_stale:
            stale_plugins.append(
                {
                    "target": p["target"],
                    "install_dir": p["install_dir"],
                    "manifest_path": p["manifest_path"],
                    "installed_version": pver,
                    "expected_version": current_version,
                    "legacy_unstamped": bool(p.get("legacy_unstamped")),
                }
            )

    if len(stale_plugins) == 1:
        sp = stale_plugins[0]
        ver_label = f"on v{sp['installed_version']}" if sp["installed_version"] else "un-stamped (legacy)"
        target_label = "Antigravity" if sp["target"] == "antigravity" else sp["target"].capitalize()
        plugin_upgrade_hint = (
            f"{target_label} SwarmCNS plugin at {sp['install_dir']} is {ver_label} "
            f"(expected v{current_version}); run: python3 scripts/install_plugin.py --target {sp['target']} --upgrade "
            "(or --target all --upgrade)"
        )
    elif len(stale_plugins) > 1:
        summary = ", ".join(
            f"{sp['target']} ({'v' + sp['installed_version'] if sp['installed_version'] else 'un-stamped'})"
            for sp in stale_plugins
        )
        plugin_upgrade_hint = (
            f"{len(stale_plugins)} SwarmCNS IDE plugins differ from v{current_version} ({summary}); "
            "run: python3 scripts/install_plugin.py --target all --upgrade"
        )

    return {
        "stale_global_rules": stale_rules,
        "stale_plugins": stale_plugins,
        "plugin_upgrade_hint": plugin_upgrade_hint,
    }


def _maybe_restart_dashboard_service(
    *,
    upgrade: bool,
    no_restart_service: bool,
    dry_run: bool,
    home_dir: Path | None = None,
    target_dir: Path | None = None,
    os_name: str | None = None,
    subprocess_runner: Any | None = None,
) -> dict[str, Any]:
    """On ``--upgrade``, gracefully restart an already-installed opt-in Dashboard service (never installs new daemons)."""
    if not upgrade or no_restart_service:
        return {
            "checked": False,
            "installed": False,
            "dashboard_service_restarted": False,
            "message": None,
            "warning": None,
        }
    raw_home = home_dir if home_dir is not None else Path.home()
    eff_home = Path(raw_home).expanduser()
    try:
        eff_home = eff_home.resolve()
    except OSError:
        pass

    try:
        installed = cns_service.is_service_installed(
            "dashboard",
            os_name=os_name,
            target_dir=target_dir,
            home_dir=home_dir,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "checked": True,
            "installed": False,
            "dashboard_service_restarted": False,
            "message": None,
            "warning": f"Skipped dashboard service restart check: {exc}",
        }

    if not installed:
        return {
            "checked": True,
            "installed": False,
            "dashboard_service_restarted": False,
            "message": None,
            "warning": None,
        }

    try:
        rst = cns_service.restart_services(
            None,
            services=("dashboard",),
            os_name=os_name,
            target_dir=target_dir,
            home_dir=home_dir,
            dry_run=dry_run,
            subprocess_runner=subprocess_runner,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "checked": True,
            "installed": True,
            "dashboard_service_restarted": False,
            "message": None,
            "warning": f"Dashboard service restart failed (upgrade succeeded): {exc}",
        }

    if dry_run:
        return {
            "checked": True,
            "installed": True,
            "dashboard_service_restarted": False,
            "dry_run_would_restart": bool(rst.get("planned")),
            "message": "Dry run: installed SwarmCNS Dashboard service would be restarted.",
            "warning": None,
            "detail": rst,
        }
    if rst.get("restarted"):
        method = rst["restarted"][0].get("method", "restart")
        return {
            "checked": True,
            "installed": True,
            "dashboard_service_restarted": True,
            "message": f"Restarted installed SwarmCNS Dashboard service ({method}).",
            "warning": None,
            "detail": rst,
        }
    if rst.get("failed"):
        err = rst["failed"][0].get("error", "unknown error")
        return {
            "checked": True,
            "installed": True,
            "dashboard_service_restarted": False,
            "message": None,
            "warning": f"Dashboard service restart failed (upgrade succeeded): {err}",
            "detail": rst,
        }
    reason = (rst.get("skipped") or [{}])[0].get("reason", "skipped")
    return {
        "checked": True,
        "installed": True,
        "dashboard_service_restarted": False,
        "message": f"Installed SwarmCNS Dashboard service detected (restart skipped: {reason}).",
        "warning": None,
        "detail": rst,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--prefix", type=Path, default=None, help="target global SwarmCNS prefix (default: ~/.cns)")
    ap.add_argument(
        "--install-rule-dir",
        type=Path,
        default=None,
        help="optional global agent rules directory (e.g. ~/.gemini/config/rules) to write cns-global-safety.md",
    )
    ap.add_argument("--upgrade", action="store_true", help="update an existing cns-global-safety.md / eos-global-safety.md rule file")
    ap.add_argument("--force", action="store_true", help="overwrite an existing cns-global-safety.md / eos-global-safety.md rule file")
    ap.add_argument(
        "--upgrade-plugins",
        action="store_true",
        help="after installing/upgrading ~/.cns/trusted, also upgrade every already-installed IDE plugin",
    )
    ap.add_argument("--dry-run", action="store_true", help="preview planned plugin upgrades without modifying disk")
    ap.add_argument(
        "--home-dir",
        type=Path,
        default=None,
        help="optional user home override when auditing or upgrading IDE plugins (default: ~)",
    )
    ap.add_argument("--no-global-audit", action="store_true", help="skip read-only stale global IDE rule / plugin check")
    ap.add_argument(
        "--no-restart-service",
        dest="no_restart_service",
        action="store_true",
        help="skip restarting an already-installed SwarmCNS Dashboard background service on --upgrade",
    )
    ap.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="optional caller repo path excluded from sibling runtime busy check",
    )
    ap.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    args = ap.parse_args(argv)
    if args.dry_run:
        eff_prefix = _resolve_global_prefix(args.prefix)
        res: dict[str, Any] = {
            "prefix": eff_prefix,
            "trusted_dir": eff_prefix / "trusted",
            "manifest_path": eff_prefix / "trusted" / "OFFICIAL_MANIFEST.json",
            "runtime_pin_path": eff_prefix / RUNTIME_PIN_FILENAME,
            "launcher_path": eff_prefix / "bin" / "cns",
            "legacy_launcher_path": eff_prefix / "bin" / "eos",
            "dry_run": True,
        }
        if args.upgrade:
            legacy_cands = _legacy_eos_trusted_candidates(eff_prefix, home_dir=args.home_dir)
            if legacy_cands:
                res["legacy_manifest_path"] = legacy_cands[0] / "OFFICIAL_MANIFEST.json"
    else:
        try:
            res = install_global_cns(
                args.prefix,
                install_global_rule_to=args.install_rule_dir,
                upgrade=args.upgrade,
                force=args.force,
                home_dir=args.home_dir,
                exclude_repo=args.repo,
            )
        except cns_selforg.SharedRuntimeLockError as exc:
            err_payload: dict[str, Any] = {
                "ok": False,
                "reason_code": exc.reason_code,
                "error": str(exc),
                "lock_path": str(exc.lock_path) if exc.lock_path is not None else None,
                "busy_repos": exc.busy_repos,
                "remediation": exc.remediation,
            }
            if args.as_json:
                print(json.dumps(err_payload, indent=2))
            else:
                print(f"Error ({exc.reason_code}): {exc}", file=sys.stderr)
                if exc.remediation:
                    print(f"Remediation: {exc.remediation}", file=sys.stderr)
            return 2
    upgraded_plugins: dict[str, Any] | None = None
    if args.upgrade_plugins:
        upgraded_plugins = install_plugin.upgrade_installed_plugins(
            home_dir=args.home_dir,
            dry_run=args.dry_run,
            cns_home=res["prefix"],
        )
    audit = (
        {"stale_global_rules": [], "stale_plugins": [], "plugin_upgrade_hint": None}
        if args.no_global_audit
        else _audit_global_rules_and_plugins(CNS_VERSION, home_dir=args.home_dir)
    )
    svc_restart = _maybe_restart_dashboard_service(
        upgrade=args.upgrade,
        no_restart_service=args.no_restart_service,
        dry_run=args.dry_run,
        home_dir=args.home_dir,
    )
    if args.as_json:
        payload: dict[str, Any] = {k: (str(v) if isinstance(v, Path) else v) for k, v in res.items()}
        if not args.dry_run:
            pin_info = read_runtime_pin(res["prefix"])
            if pin_info is not None:
                payload["runtime_python"] = pin_info.get("runtime_python")
                payload["python_version"] = pin_info.get("python_version")
        payload["stale_global_rules"] = audit["stale_global_rules"]
        payload["stale_plugins"] = audit["stale_plugins"]
        payload["dashboard_service_restarted"] = bool(svc_restart["dashboard_service_restarted"])
        if svc_restart.get("message"):
            payload["dashboard_service_message"] = svc_restart["message"]
        if svc_restart.get("warning"):
            payload["dashboard_service_warning"] = svc_restart["warning"]
        if audit["plugin_upgrade_hint"]:
            payload["plugin_upgrade_hint"] = audit["plugin_upgrade_hint"]
        if upgraded_plugins is not None:
            payload["upgraded_plugins"] = upgraded_plugins
        print(json.dumps(payload, indent=2))
    else:
        if args.dry_run:
            print(f"Dry run: official SwarmCNS v{CNS_VERSION} trusted runtime target:")
        else:
            print(f"Installed official SwarmCNS v{CNS_VERSION} trusted runtime:")
        print(f"  Launcher:          {res['launcher_path']} (legacy alias: {res['legacy_launcher_path']})")
        print(f"  Trusted runtime:   {res['trusted_dir']} (read-only 0444)")
        print(f"  Official manifest: {res['manifest_path']}")
        if "legacy_manifest_path" in res:
            print(f"  Legacy manifest:   {res['legacy_manifest_path']}")
        if "global_rule_path" in res:
            print(f"  Global agent rule: {res['global_rule_path']}")
        if upgraded_plugins is not None:
            print(f"\nIDE plugins: {upgraded_plugins['message']}")
            for item in upgraded_plugins["results"]:
                print(f"  - {item['target']}: {item['status']} ({item['install_dir']})")
        if audit["stale_global_rules"]:
            print("\n⚠️  Stale SwarmCNS/EOS version references detected in global IDE rules:")
            for hit in audit["stale_global_rules"]:
                print(
                    f"  - {hit['path']}:{hit['line']} references older v{hit['stale_version']} "
                    f"(consider removing hardcoded upper version numbers so global rules stay version-agnostic)"
                )
        if audit["plugin_upgrade_hint"]:
            print(f"\n⚠️  {audit['plugin_upgrade_hint']}")
        if svc_restart.get("message"):
            print(f"\n{svc_restart['message']}")
        if svc_restart.get("warning"):
            print(f"\n⚠️  {svc_restart['warning']}")
        print(f'\nAdd `{res["launcher_path"].parent}` to your PATH, then verify external repos safely with:')
        print("  cns verify-repo --strict --repo /path/to/repo")
    return 0 if (upgraded_plugins is None or upgraded_plugins.get("ok")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
