"""Nous Research Hermes Agent plugin entrypoint for SwarmCNS.

Thin, zero-dependency wrapper around the Global Trusted SwarmCNS CLI MCP server
(``~/.cns/bin/cns mcp serve --profile <profile>``). Performs zero monkey-patching
and zero network imports.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import Any

PLUGIN_NAME = "cns"
PLUGIN_VERSION = "2.14.0"
DEFAULT_COMMAND = "cns"
VALID_PROFILES: tuple[str, ...] = (
    "core",
    "primitives",
    "cloud_worker",
    "readonly",
    "owner_readonly",
    "inbox_only",
    "cos",
    "full",
)


def resolve_mcp_command() -> str:
    """Resolve an executable SwarmCNS CLI path without returning an unexpanded ``~/`` prefix."""
    homes: list[Path] = []
    for env_key in ("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            homes.append(Path(raw).expanduser())
    home = Path.home()
    homes.extend([home / ".cns", home / ".eos"])
    for base in homes:
        for bin_name in ("cns", "eos"):
            cand = base / "bin" / bin_name
            try:
                if cand.is_file() and os.access(cand, os.X_OK):
                    return str(cand.resolve())
            except OSError:
                continue
    for exe_name in ("cns", "eos"):
        found = shutil.which(exe_name)
        if found:
            return found
    return DEFAULT_COMMAND


def get_mcp_server_config(profile: str = "cos", repo: str | None = None) -> dict[str, Any]:
    """Return the stdio MCP server configuration dict for ``cns mcp serve``."""
    clean_profile = str(profile or "").strip().lower()
    if clean_profile not in VALID_PROFILES:
        raise ValueError(
            f"Unsupported SwarmCNS MCP profile {profile!r}; expected one of {', '.join(VALID_PROFILES)}"
        )
    args = ["mcp", "serve", "--profile", clean_profile]
    if repo is not None and str(repo).strip():
        args.extend(["--repo", str(repo).strip()])
    return {
        "name": PLUGIN_NAME,
        "transport": "stdio",
        "command": resolve_mcp_command(),
        "args": args,
        "profile": clean_profile,
    }


def register(ctx: Any = None, *, profile: str = "cos", repo: str | None = None) -> dict[str, Any]:
    """Register the SwarmCNS stdio MCP server on a Hermes plugin context if provided."""
    mcp_cfg = get_mcp_server_config(profile=profile, repo=repo)
    if ctx is not None:
        register_fn = getattr(ctx, "register_mcp_server", None)
        if callable(register_fn):
            register_fn(PLUGIN_NAME, mcp_cfg)
        elif isinstance(ctx, dict):
            servers = ctx.setdefault("mcp_servers", {})
            if isinstance(servers, dict):
                servers[PLUGIN_NAME] = mcp_cfg
    return {
        "name": PLUGIN_NAME,
        "version": PLUGIN_VERSION,
        "mcp_server": mcp_cfg,
    }
