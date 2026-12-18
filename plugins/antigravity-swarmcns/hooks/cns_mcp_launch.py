#!/usr/bin/env python3
"""Portable pure-stdlib SwarmCNS MCP launcher for Antigravity plugin bundles.

Antigravity spawns plugin stdio MCP servers via Go ``exec.Command`` (no shell,
no ``~`` expansion) with ``cwd`` set to the plugin directory. This launcher
expands the user's home directory at runtime and execs the Global Trusted
SwarmCNS CLI (``~/.cns/bin/cns``), falling back to legacy ``~/.eos/bin/eos``,
a ``cns`` executable on ``PATH``, or ``python3 -m swarmcns_pkg``.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys


def _resolve_launcher_argv(cli_args: list[str]) -> list[str] | None:
    """Resolve the executable argv for SwarmCNS without relying on shell ``~`` expansion."""
    candidate_homes: list[Path] = []
    for env_key in ("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            candidate_homes.append(Path(raw).expanduser())
    home = Path.home()
    candidate_homes.extend([home / ".cns", home / ".eos"])

    seen: set[str] = set()
    for base in candidate_homes:
        try:
            resolved = base.resolve()
        except OSError:
            resolved = base
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        for bin_name in ("cns", "eos"):
            cand = resolved / "bin" / bin_name
            try:
                if cand.is_file() and os.access(cand, os.X_OK):
                    return [str(cand), *cli_args]
            except OSError:
                continue

    for exe_name in ("cns", "eos"):
        found = shutil.which(exe_name)
        if found:
            return [found, *cli_args]

    if importlib.util.find_spec("swarmcns_pkg") is not None:
        return [sys.executable, "-m", "swarmcns_pkg", *cli_args]

    return None


def main(argv: list[str] | None = None) -> int:
    cli_args = list(sys.argv[1:] if argv is None else argv)
    if not cli_args:
        cli_args = ["mcp", "serve", "--profile", "cos"]

    target_argv = _resolve_launcher_argv(cli_args)
    if target_argv is None:
        sys.stderr.write(
            "SwarmCNS MCP launcher could not find `~/.cns/bin/cns`, `cns` on PATH, or `swarmcns` package.\n"
            "Install the Global Trusted CLI once (`python3 scripts/install_global.py`) or `pip install swarmcns`.\n"
        )
        return 127

    if os.name == "nt":
        return subprocess.run(target_argv, check=False).returncode
    os.execv(target_argv[0], target_argv)
    return 0  # pragma: no cover


if __name__ == "__main__":
    raise SystemExit(main())
