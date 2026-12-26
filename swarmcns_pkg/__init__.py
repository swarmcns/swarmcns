"""PyPI distribution launcher for SwarmCNS.

Provides the ``cns`` and ``cns-mcp`` console entrypoints (plus
deprecated ``eos`` / ``eos-mcp`` aliases with a 12-month / v3.0 sunset) using
pure Python stdlib, preserving the zero-trust import boundary used by the
Global Trusted CLI (never importing untrusted ``.py`` code from ``cwd`` or
``--repo``).
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path
from typing import Sequence

__version__ = "2.10.0"


def resolve_framework_dir() -> Path:
    """Locate the packaged ``_framework`` directory (or repo ``framework/`` in a checkout)."""
    pkg_dir = Path(__file__).resolve().parent
    bundled = pkg_dir / "_framework"
    if (bundled / "epic.py").is_file():
        return bundled
    checkout = pkg_dir.parent / "framework"
    if (checkout / "epic.py").is_file():
        return checkout
    raise FileNotFoundError(
        f"SwarmCNS framework directory not found under {bundled} or {checkout}"
    )


def resolve_instructions_dir() -> Path:
    """Locate the packaged ``_instructions`` directory (or repo ``instructions/`` in a checkout)."""
    pkg_dir = Path(__file__).resolve().parent
    bundled = pkg_dir / "_instructions"
    if bundled.is_dir() and not bundled.is_symlink():
        return bundled
    checkout = pkg_dir.parent / "instructions"
    if checkout.is_dir() and not checkout.is_symlink():
        return checkout
    raise FileNotFoundError(
        f"SwarmCNS instructions directory not found under {bundled} or {checkout}"
    )


_BLOCKED_REPO_SUBDIRS: tuple[str, ...] = (
    "",
    "cns",
    "eos",
    "modules",
    os.path.join("cns", "modules"),
    os.path.join("eos", "modules"),
)


def _read_linked_worktree_git_roots(anc_dir: str) -> list[str]:
    """Parse ``<anc_dir>/.git`` linked-worktree pointer (``gitdir:`` + ``commondir``) into extra paths to block."""
    dot_git = os.path.join(anc_dir, ".git")
    try:
        if os.path.islink(dot_git) or not os.path.isfile(dot_git):
            return []
        with open(dot_git, encoding="utf-8", errors="replace") as fh:
            raw = fh.read(4096)
    except OSError:
        return []
    gitdir_raw = ""
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("gitdir:"):
            gitdir_raw = stripped[len("gitdir:") :].strip()
            break
    if not gitdir_raw:
        return []
    gitdir_exp = os.path.expanduser(gitdir_raw)
    gitdir_abs = os.path.abspath(
        gitdir_exp if os.path.isabs(gitdir_exp) else os.path.join(anc_dir, gitdir_exp)
    )
    roots: list[str] = [gitdir_abs, os.path.realpath(gitdir_abs)]
    for gd_base in (gitdir_abs, os.path.realpath(gitdir_abs)):
        commondir_file = os.path.join(gd_base, "commondir")
        try:
            if os.path.islink(commondir_file) or not os.path.isfile(commondir_file):
                continue
            with open(commondir_file, encoding="utf-8", errors="replace") as cfh:
                lines = [ln.strip() for ln in cfh.read(4096).splitlines() if ln.strip()]
        except OSError:
            lines = []
        if lines:
            cd_exp = os.path.expanduser(lines[0])
            common_abs = os.path.abspath(
                cd_exp if os.path.isabs(cd_exp) else os.path.join(gd_base, cd_exp)
            )
            roots.append(common_abs)
            roots.append(os.path.realpath(common_abs))
    return roots


def _blocked_import_paths(argv: Sequence[str], cwd: str | None = None) -> set[str]:
    """Compute repository, worktree common-dir, and ancestor paths excluded from ``sys.path`` before execution."""
    base_cwd = (
        os.path.abspath(os.path.expanduser(str(cwd)))
        if cwd is not None
        else os.getcwd()
    )
    visited_ancs: set[str] = set()
    blocked: set[str] = set()

    def _add_with_ancestors(raw_path: str) -> None:
        if not raw_path or not str(raw_path).strip():
            return
        exp = os.path.expanduser(str(raw_path))
        abs_start = os.path.abspath(exp if os.path.isabs(exp) else os.path.join(base_cwd, exp))
        queue: list[str] = [abs_start, os.path.realpath(abs_start)]
        while queue:
            cur = queue.pop()
            while cur not in visited_ancs:
                visited_ancs.add(cur)
                real_cur = os.path.realpath(cur)
                if real_cur != cur and real_cur not in visited_ancs:
                    queue.append(real_cur)
                for sub in _BLOCKED_REPO_SUBDIRS:
                    cand = os.path.normpath(os.path.join(cur, sub)) if sub else cur
                    blocked.add(cand)
                    blocked.add(os.path.realpath(cand))
                for extra_root in _read_linked_worktree_git_roots(cur):
                    if extra_root not in visited_ancs:
                        queue.append(extra_root)
                parent = os.path.dirname(cur)
                if parent == cur:
                    break
                cur = parent

    _add_with_ancestors(base_cwd)
    tokens = list(argv)
    for idx, tok in enumerate(tokens):
        if tok == "--repo" and idx + 1 < len(tokens):
            _add_with_ancestors(tokens[idx + 1])
        elif tok.startswith("--repo="):
            _add_with_ancestors(tok.split("=", 1)[1])
    return blocked


def _prepare_isolated_sys_path(
    framework_dir: Path,
    argv: Sequence[str],
    *,
    current_sys_path: Sequence[str] | None = None,
    cwd: str | None = None,
) -> list[str]:
    """Return a clean ``sys.path`` starting with ``framework_dir`` and excluding untrusted repo paths."""
    base_cwd = (
        os.path.abspath(os.path.expanduser(str(cwd)))
        if cwd is not None
        else os.getcwd()
    )
    blocked = _blocked_import_paths(argv, cwd=base_cwd)
    base = list(sys.path if current_sys_path is None else current_sys_path)
    fw_abs = os.path.abspath(os.path.expanduser(str(framework_dir)))
    fw_str = os.path.realpath(fw_abs)
    clean: list[str] = []
    for entry in base:
        if entry in ("", "."):
            continue
        exp_entry = os.path.expanduser(entry)
        abs_entry = os.path.abspath(
            exp_entry if os.path.isabs(exp_entry) else os.path.join(base_cwd, exp_entry)
        )
        real_entry = os.path.realpath(abs_entry)
        if (
            abs_entry in blocked
            or real_entry in blocked
            or abs_entry in (fw_abs, fw_str)
            or real_entry in (fw_abs, fw_str)
        ):
            continue
        clean.append(entry)
    return [fw_str, *clean]


def main(argv: Sequence[str] | None = None) -> int:
    """Run the SwarmCNS CLI (``epic.py``) with zero-trust import isolation."""
    args = list(sys.argv[1:] if argv is None else argv)
    framework_dir = resolve_framework_dir()
    epic_py = framework_dir / "epic.py"

    old_sys_path = sys.path[:]
    old_argv = sys.argv[:]
    env_keys = (
        "CNS_TRUSTED_RUNTIME",
        "EOS_TRUSTED_RUNTIME",
        "CNS_PACKAGE_INSTALL",
        "EOS_PACKAGE_INSTALL",
        "PYTHONPATH",
        "PYTHONSTARTUP",
    )
    saved_env = {k: (k in os.environ, os.environ.get(k)) for k in env_keys}

    sys.path[:] = _prepare_isolated_sys_path(framework_dir, args)
    os.environ.pop("PYTHONPATH", None)
    os.environ.pop("PYTHONSTARTUP", None)
    for k in env_keys[:4]:
        os.environ.setdefault(k, "1")
    sys.argv = [str(epic_py), *args]
    try:
        runpy.run_path(str(epic_py), run_name="__main__")
        return 0
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return exc.code
        print(str(exc.code), file=sys.stderr)
        return 1
    finally:
        sys.argv = old_argv
        sys.path[:] = old_sys_path
        for k, (existed, val) in saved_env.items():
            if existed:
                os.environ[k] = val or ""
            else:
                os.environ.pop(k, None)


def main_mcp(argv: Sequence[str] | None = None) -> int:
    """Run the SwarmCNS stdio MCP server (defaults to ``--profile core`` when omitted)."""
    args = list(sys.argv[1:] if argv is None else argv)
    has_profile = any(
        tok == "--profile" or tok.startswith("--profile=") for tok in args
    )
    has_help = any(tok in ("-h", "--help") for tok in args)
    if not has_profile and not has_help:
        args = ["--profile", "core", *args]
    return main(["mcp", "serve", *args])


def _emit_legacy_cli_deprecation(old_cmd: str, new_cmd: str) -> None:
    if os.environ.get("CNS_SUPPRESS_DEPRECATION_WARNING"):
        return
    if not sys.stderr.isatty():
        return
    print(
        f"Warning: `{old_cmd}` is deprecated (12-month / v3.0 sunset); use `{new_cmd}` instead. "
        "Set CNS_SUPPRESS_DEPRECATION_WARNING=1 to silence.",
        file=sys.stderr,
    )


def main_legacy_eos(argv: Sequence[str] | None = None) -> int:
    """Deprecated ``eos`` CLI alias forwarding to ``cns`` (sunset v3.0)."""
    _emit_legacy_cli_deprecation("eos", "cns")
    return main(argv)


def main_legacy_eos_mcp(argv: Sequence[str] | None = None) -> int:
    """Deprecated ``eos-mcp`` CLI alias forwarding to ``cns-mcp`` (sunset v3.0)."""
    _emit_legacy_cli_deprecation("eos-mcp", "cns-mcp")
    return main_mcp(argv)
