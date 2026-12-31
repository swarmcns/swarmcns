"""Shared canonical IDE/agent client registry and reversible marker helpers for SwarmCNS.

Pure Python 3.9+ stdlib ONLY — zero third-party dependencies, zero network imports,
zero filesystem mutations on detection. Bundled inside the PyPI wheel (``swarmcns_pkg/_framework``)
so both ``framework/cns_init.py`` and ``scripts/install_plugin.py`` consume a single
wheel-safe source of truth.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

CNS_MARKER_START = "<!-- cns:start -->"
CNS_MARKER_END = "<!-- cns:end -->"
LEGACY_EOS_MARKER_START = "<!-- eos:start -->"
LEGACY_EOS_MARKER_END = "<!-- eos:end -->"

VALID_MARKER_STATES: tuple[str, ...] = ("absent", "valid", "malformed")

VALID_MCP_CLIENTS: tuple[str, ...] = (
    "claude",
    "antigravity",
    "cursor",
    "devin",
    "openclaw",
    "vscode",
    "windsurf",
    "generic",
    "opencode",
    "codex",
    "cline",
    "roo",
    "zed",
    "goose",
    "amp",
    "gemini-cli",
)

# Canonical repo-relative MCP config paths shared with cns_trust.verify_repo().
REPO_MCP_CONFIG_CANDIDATES: tuple[str, ...] = (
    ".mcp.json",
    ".cursor/mcp.json",
    ".gemini/settings.json",
    ".gemini/config/mcp_config.json",
    ".claude/settings.json",
    ".vscode/mcp.json",
    ".windsurf/mcp_config.json",
    "opencode.json",
    "opencode.jsonc",
    ".opencode/opencode.json",
    ".opencode/opencode.jsonc",
    ".roo/mcp.json",
    ".cline/mcp.json",
    ".zed/settings.json",
    ".amp/settings.json",
)


class MarkerRuleError(ValueError):
    """Raised when an instruction file contains malformed, unpaired, or nested SwarmCNS markers."""


@dataclass(frozen=True)
class ClientDetectionSpec:
    """Declarative metadata for detecting and wiring an AI coding client."""

    client_id: str
    display_name: str
    repo_markers: tuple[str, ...]
    home_markers: tuple[str, ...]
    plugin_target: str | None
    plugin_prefix_rel: str | None
    repo_rule_path: str
    rule_mode: str  # "marker" | "dedicated"


CLIENT_DETECTION_SPECS: tuple[ClientDetectionSpec, ...] = (
    ClientDetectionSpec(
        client_id="antigravity",
        display_name="Antigravity",
        repo_markers=(".gemini", ".gemini/settings.json", "GEMINI.md"),
        home_markers=(".gemini/config", ".gemini/config/plugins/cns", ".gemini/config/plugins/eos"),
        plugin_target="antigravity",
        plugin_prefix_rel=".gemini/config",
        repo_rule_path="GEMINI.md",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="claude",
        display_name="Claude Code",
        repo_markers=("CLAUDE.md", ".claude", ".claude/settings.json", ".claude/settings.local.json"),
        home_markers=(".claude",),
        plugin_target="claude",
        plugin_prefix_rel=".claude",
        repo_rule_path="CLAUDE.md",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="cursor",
        display_name="Cursor",
        repo_markers=(".cursor", ".cursor/rules", ".cursorrules", ".cursor/mcp.json"),
        home_markers=(".cursor",),
        plugin_target="cursor",
        plugin_prefix_rel=".cursor",
        repo_rule_path=".cursor/rules/cns.mdc",
        rule_mode="dedicated",
    ),
    ClientDetectionSpec(
        client_id="codex",
        display_name="Codex",
        repo_markers=(".codex", ".codex/config.toml", "AGENTS.md"),
        home_markers=(".codex",),
        plugin_target="codex",
        plugin_prefix_rel=".codex",
        repo_rule_path="AGENTS.md",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="opencode",
        display_name="OpenCode",
        repo_markers=("opencode.json", "opencode.md", ".opencode", ".opencode/plugins"),
        home_markers=(".config/opencode", ".config/opencode/plugins/cns.ts"),
        plugin_target="opencode",
        plugin_prefix_rel=".config/opencode",
        repo_rule_path="opencode.md",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="cline",
        display_name="Cline",
        repo_markers=(".clinerules", ".cline", ".cline/mcp.json"),
        home_markers=(".cline",),
        plugin_target="cline",
        plugin_prefix_rel=".cline",
        repo_rule_path=".clinerules",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="roo",
        display_name="Roo Code",
        repo_markers=(".roo", ".roo/rules", ".roo/mcp.json"),
        home_markers=(".roo",),
        plugin_target="roo",
        plugin_prefix_rel=".roo",
        repo_rule_path=".roo/rules/cns.md",
        rule_mode="dedicated",
    ),
    ClientDetectionSpec(
        client_id="windsurf",
        display_name="Windsurf",
        repo_markers=(".windsurfrules", ".windsurf"),
        home_markers=(".codeium/windsurf",),
        plugin_target=None,
        plugin_prefix_rel=None,
        repo_rule_path=".windsurfrules",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="devin",
        display_name="Devin",
        repo_markers=(".devin", "devin.json"),
        home_markers=(".devin",),
        plugin_target=None,
        plugin_prefix_rel=None,
        repo_rule_path="AGENTS.md",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="zed",
        display_name="Zed",
        repo_markers=(".rules", ".zed", ".zed/settings.json"),
        home_markers=(".config/zed", ".config/zed/settings.json"),
        plugin_target="zed",
        plugin_prefix_rel=".config/zed",
        repo_rule_path=".rules",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="goose",
        display_name="Block Goose",
        repo_markers=(".goosehints", ".goose"),
        home_markers=(".config/goose", ".config/goose/config.yaml"),
        plugin_target="goose",
        plugin_prefix_rel=".config/goose",
        repo_rule_path=".goosehints",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="amp",
        display_name="Sourcegraph Amp",
        repo_markers=(".amp", ".amp/settings.json"),
        home_markers=(".config/amp", ".config/amp/settings.json"),
        plugin_target="amp",
        plugin_prefix_rel=".config/amp",
        repo_rule_path="AGENTS.md",
        rule_mode="marker",
    ),
    ClientDetectionSpec(
        client_id="gemini-cli",
        display_name="Google Gemini CLI",
        repo_markers=(".gemini/settings.json",),
        home_markers=(".gemini/settings.json", ".gemini/GEMINI.md"),
        plugin_target=None,
        plugin_prefix_rel=None,
        repo_rule_path="GEMINI.md",
        rule_mode="marker",
    ),
)

CLIENT_SPECS_BY_ID: dict[str, ClientDetectionSpec] = {
    spec.client_id: spec for spec in CLIENT_DETECTION_SPECS
}


def supported_clients() -> tuple[str, ...]:
    """Return all registered client IDs in canonical detection order."""
    return tuple(spec.client_id for spec in CLIENT_DETECTION_SPECS)


def _safe_non_symlink_exists(base: Path, rel: str) -> bool:
    """Return True iff ``base / rel`` exists safely without traversing symlinks."""
    try:
        base_res = base.resolve()
        cur = base
        for part in Path(rel).parts:
            cur = cur / part
            if cur.is_symlink():
                return False
        if not cur.exists():
            return False
        return cur.resolve().is_relative_to(base_res)
    except (OSError, ValueError):
        return False


def detect_installed_clients(
    repo_root: Path | str | None,
    home_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Detect installed coding IDEs/agents strictly read-only without creating any directories."""
    eff_repo: Path | None = None
    if repo_root is not None:
        raw_repo = Path(repo_root).expanduser()
        try:
            if not raw_repo.is_symlink() and raw_repo.is_dir():
                eff_repo = raw_repo.resolve()
        except OSError:
            eff_repo = None

    eff_home: Path | None = None
    raw_home = Path(home_dir).expanduser() if home_dir is not None else Path.home()
    try:
        if not raw_home.is_symlink() and raw_home.is_dir():
            eff_home = raw_home.resolve()
    except OSError:
        eff_home = None

    detected: list[dict[str, Any]] = []
    for spec in CLIENT_DETECTION_SPECS:
        repo_hits: list[str] = []
        home_hits: list[str] = []
        if eff_repo is not None:
            for rel in spec.repo_markers:
                if _safe_non_symlink_exists(eff_repo, rel):
                    repo_hits.append(rel)
        if eff_home is not None:
            for rel in spec.home_markers:
                if _safe_non_symlink_exists(eff_home, rel):
                    home_hits.append(f"~/{rel}")
        if repo_hits or home_hits:
            detected.append(
                {
                    "client_id": spec.client_id,
                    "display_name": spec.display_name,
                    "in_repo": bool(repo_hits),
                    "in_home": bool(home_hits),
                    "detected_via": [*repo_hits, *home_hits],
                    "plugin_target": spec.plugin_target,
                    "repo_rule_path": spec.repo_rule_path,
                    "rule_mode": spec.rule_mode,
                }
            )
    return detected


def _find_marker_pair(text: str) -> tuple[str, str, str]:
    """Return ``(state, start_marker, end_marker)`` supporting both canonical and legacy markers."""
    mg_start = text.count(CNS_MARKER_START)
    mg_end = text.count(CNS_MARKER_END)
    eos_start = text.count(LEGACY_EOS_MARKER_START)
    eos_end = text.count(LEGACY_EOS_MARKER_END)

    if mg_start == 0 and mg_end == 0 and eos_start == 0 and eos_end == 0:
        return ("absent", CNS_MARKER_START, CNS_MARKER_END)
    if (mg_start > 0 or mg_end > 0) and (eos_start > 0 or eos_end > 0):
        return ("malformed", CNS_MARKER_START, CNS_MARKER_END)

    for s_tok, e_tok, s_cnt, e_cnt in (
        (CNS_MARKER_START, CNS_MARKER_END, mg_start, mg_end),
        (LEGACY_EOS_MARKER_START, LEGACY_EOS_MARKER_END, eos_start, eos_end),
    ):
        if s_cnt == 0 and e_cnt == 0:
            continue
        if s_cnt == 1 and e_cnt == 1:
            start_idx = text.find(s_tok)
            end_idx = text.find(e_tok)
            if 0 <= start_idx < end_idx:
                return ("valid", s_tok, e_tok)
        return ("malformed", s_tok, e_tok)

    return ("malformed", CNS_MARKER_START, CNS_MARKER_END)


def inspect_marker_state(text: str) -> str:
    """Inspect ``text`` for reversible SwarmCNS/EOS marker integrity.

    Returns:
      - ``"absent"`` when neither start nor end marker is present.
      - ``"valid"`` when exactly one start marker precedes exactly one matching end marker
        cleanly (supporting both ``<!-- cns:start/end -->`` and legacy ``<!-- eos:start/end -->``).
      - ``"malformed"`` on unpaired, reversed, duplicated, mixed, or nested markers.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a str")
    state, _, _ = _find_marker_pair(text)
    return state


def apply_marker_rule(existing_text: str, block_body: str) -> str:
    """Insert or replace the ``<!-- cns:start --> ... <!-- cns:end -->`` block byte-safely.

    Migrates legacy ``<!-- eos:start/end -->`` blocks in-place to ``<!-- cns:start/end -->``.
    Preserves all surrounding user prose byte-for-byte. Fails closed with
    ``MarkerRuleError`` if ``existing_text`` contains malformed/unpaired/nested markers
    or if ``block_body`` embeds marker tokens.
    """
    if not isinstance(existing_text, str):
        raise TypeError("existing_text must be a str")
    state, active_start, active_end = _find_marker_pair(existing_text)
    if state == "malformed":
        raise MarkerRuleError(
            "Malformed EOS marker block (unpaired, reversed, or nested markers); refusing to modify file."
        )
    if any(
        tok in block_body
        for tok in (CNS_MARKER_START, CNS_MARKER_END, LEGACY_EOS_MARKER_START, LEGACY_EOS_MARKER_END)
    ):
        raise MarkerRuleError("block_body must not contain EOS marker tokens.")

    clean_body = block_body.strip("\n")
    wrapped = (
        f"{CNS_MARKER_START}\n{clean_body}\n{CNS_MARKER_END}"
        if clean_body
        else f"{CNS_MARKER_START}\n{CNS_MARKER_END}"
    )

    if state == "valid":
        start_idx = existing_text.index(active_start)
        end_idx = existing_text.index(active_end) + len(active_end)
        return existing_text[:start_idx] + wrapped + existing_text[end_idx:]

    if existing_text == "":
        return wrapped + "\n"
    if existing_text.endswith("\n\n"):
        return existing_text + wrapped + "\n"
    if existing_text.endswith("\n"):
        return existing_text + "\n" + wrapped + "\n"
    return existing_text + "\n\n" + wrapped + "\n"


def remove_marker_rule(existing_text: str) -> str:
    """Remove the SwarmCNS or legacy EOS marker block while preserving user prose.

    Fails closed with ``MarkerRuleError`` on malformed markers.
    """
    if not isinstance(existing_text, str):
        raise TypeError("existing_text must be a str")
    state, active_start, active_end = _find_marker_pair(existing_text)
    if state == "absent":
        return existing_text
    if state == "malformed":
        raise MarkerRuleError(
            "Malformed EOS marker block (unpaired, reversed, or nested markers); refusing to modify file."
        )

    start_idx = existing_text.index(active_start)
    end_idx = existing_text.index(active_end) + len(active_end)
    before = existing_text[:start_idx]
    after = existing_text[end_idx:]

    if before == "" and after in ("", "\n"):
        return ""
    if after in ("", "\n"):
        if before.endswith("\n\n"):
            return before[:-1]
        return before
    if before == "":
        if after.startswith("\n\n"):
            return after[2:]
        if after.startswith("\n"):
            return after[1:]
        return after
    if before.endswith("\n\n") and after.startswith("\n\n"):
        return before + after[2:]
    if before.endswith("\n") and after.startswith("\n"):
        return before + after[1:]
    return before + after


CLOUD_RULE_PATHS: dict[str, tuple[str, str]] = {
    "antigravity": ("GEMINI.md", "marker"),
    "claude": ("CLAUDE.md", "marker"),
    "codex": ("AGENTS.md", "marker"),
    "cursor": (".cursor/rules/cns.mdc", "dedicated"),
    "copilot": (".github/copilot-instructions.md", "marker"),
    "devin": ("AGENTS.md", "marker"),
    "openhands": ("AGENTS.md", "marker"),
}


def resolve_cloud_rule_path(provider: str) -> tuple[str, str]:
    """Return ``(repo_rel_path, rule_mode)`` for a supported cloud agent provider."""
    key = str(provider or "").strip().lower()
    if key not in CLOUD_RULE_PATHS:
        raise ValueError(f"Unsupported cloud provider {provider!r}; expected one of {tuple(CLOUD_RULE_PATHS)}")
    return CLOUD_RULE_PATHS[key]


# ---------------------------------------------------------------------------
# 1-Command Auto-Detect IDE MCP Setup (`cns mcp setup`, v2.15.0 / S5-06)
# ---------------------------------------------------------------------------

MCP_SETUP_IDES: tuple[str, ...] = (
    "antigravity",
    "claude",
    "codex",
    "cursor",
    "opencode",
    "windsurf",
)

MCP_SETUP_PROFILES: tuple[str, ...] = (
    "readonly",
    "owner_readonly",
    "inbox_only",
    "primitives",
    "cloud_worker",
    "core",
    "cos",
    "full",
)

DEFAULT_MCP_SETUP_PROFILE: str = "core"
DEFAULT_MCP_HTTP_URL: str = "http://127.0.0.1:8766/mcp"
_MCP_SERVER_KEY: str = "swarmcns"

_RAW_SECRET_RE = re.compile(
    r"(?:cns_mcp_[A-Za-z0-9_-]{8,}|eos_mcp_[A-Za-z0-9_-]{8,}|"
    r"sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"glpat-[A-Za-z0-9_-]{16,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"AIza[0-9A-Za-z_-]{20,})"
)
_HTTP_URL_RE = re.compile(r"^(https?)://([^/?#\s]+)(/[^?#\s]*)?(\?[^#\s]*)?(#\S*)?$")
_TOML_HEADER_RE = re.compile(r"^\s*\[\s*([^\[\]]+?)\s*\]\s*(?:#.*)?$")
_TOML_ARRAY_HEADER_RE = re.compile(r"^\s*\[\[\s*([^\[\]]+?)\s*\]\]\s*(?:#.*)?$")


@dataclass(frozen=True)
class _McpSetupIdeSpec:
    ide_id: str
    display_name: str
    config_format: str  # "json" | "toml"
    home_detect_markers: tuple[str, ...]
    repo_detect_markers: tuple[str, ...]
    user_config_rel: str
    user_config_alt_rels: tuple[str, ...]
    repo_config_rel: str
    wrapper_path: tuple[str, ...]
    command_mode: str  # "split" | "argv" | "toml"


_MCP_SETUP_SPECS: dict[str, _McpSetupIdeSpec] = {
    "antigravity": _McpSetupIdeSpec(
        ide_id="antigravity",
        display_name="Antigravity",
        config_format="json",
        home_detect_markers=(
            ".gemini/config",
            ".gemini/config/mcp_config.json",
            ".gemini/config/plugins/cns",
            ".gemini/config/plugins/eos",
        ),
        repo_detect_markers=(".gemini", ".gemini/settings.json", ".gemini/config/mcp_config.json"),
        user_config_rel=".gemini/config/mcp_config.json",
        user_config_alt_rels=(),
        repo_config_rel=".gemini/settings.json",
        wrapper_path=("mcpServers", _MCP_SERVER_KEY),
        command_mode="split",
    ),
    "claude": _McpSetupIdeSpec(
        ide_id="claude",
        display_name="Claude Code",
        config_format="json",
        home_detect_markers=(".claude", ".claude.json", ".claude/settings.json"),
        repo_detect_markers=(".claude", ".claude/settings.json", ".mcp.json"),
        user_config_rel=".claude.json",
        user_config_alt_rels=(".claude/settings.json",),
        repo_config_rel=".mcp.json",
        wrapper_path=("mcpServers", _MCP_SERVER_KEY),
        command_mode="split",
    ),
    "codex": _McpSetupIdeSpec(
        ide_id="codex",
        display_name="Codex",
        config_format="toml",
        home_detect_markers=(".codex", ".codex/config.toml"),
        repo_detect_markers=(".codex", ".codex/config.toml"),
        user_config_rel=".codex/config.toml",
        user_config_alt_rels=(),
        repo_config_rel=".codex/config.toml",
        wrapper_path=("mcp_servers", _MCP_SERVER_KEY),
        command_mode="toml",
    ),
    "cursor": _McpSetupIdeSpec(
        ide_id="cursor",
        display_name="Cursor",
        config_format="json",
        home_detect_markers=(".cursor", ".cursor/mcp.json"),
        repo_detect_markers=(".cursor", ".cursor/mcp.json"),
        user_config_rel=".cursor/mcp.json",
        user_config_alt_rels=(),
        repo_config_rel=".cursor/mcp.json",
        wrapper_path=("mcpServers", _MCP_SERVER_KEY),
        command_mode="split",
    ),
    "opencode": _McpSetupIdeSpec(
        ide_id="opencode",
        display_name="OpenCode",
        config_format="json",
        home_detect_markers=(".config/opencode", ".config/opencode/opencode.json"),
        repo_detect_markers=("opencode.json", ".opencode"),
        user_config_rel=".config/opencode/opencode.json",
        user_config_alt_rels=(),
        repo_config_rel="opencode.json",
        wrapper_path=("mcp", _MCP_SERVER_KEY),
        command_mode="argv",
    ),
    "windsurf": _McpSetupIdeSpec(
        ide_id="windsurf",
        display_name="Windsurf",
        config_format="json",
        home_detect_markers=(".codeium/windsurf", ".codeium/windsurf/mcp_config.json"),
        repo_detect_markers=(".windsurf", ".windsurf/mcp_config.json"),
        user_config_rel=".codeium/windsurf/mcp_config.json",
        user_config_alt_rels=(),
        repo_config_rel=".windsurf/mcp_config.json",
        wrapper_path=("mcpServers", _MCP_SERVER_KEY),
        command_mode="split",
    ),
}


def _resolve_user_config_rel(eff_home: Path | None, spec: _McpSetupIdeSpec) -> str:
    """Pick existing canonical user config path (preferring primary, falling back to alt if only alt exists)."""
    if eff_home is not None:
        if _safe_non_symlink_exists(eff_home, spec.user_config_rel):
            return spec.user_config_rel
        for alt in spec.user_config_alt_rels:
            if _safe_non_symlink_exists(eff_home, alt):
                return alt
    return spec.user_config_rel


def _check_confined_no_symlink(base: Path, rel: str) -> Path:
    """Resolve ``base / rel`` safely, refusing symlinks on any component or root escape."""
    base_res = base.resolve()
    cur = base_res
    for part in Path(rel).parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"Path escapes base directory: {rel!r}")
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Refusing symlinked config path: {cur}")
    resolved = cur.resolve()
    if not resolved.is_relative_to(base_res):
        raise ValueError(f"Config path escapes base directory: {resolved}")
    return resolved


def detect_installed_ides(
    home_dir: Path | str | None = None,
    repo_root: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Auto-detect installed AI IDEs for ``cns mcp setup`` strictly read-only.

    Covers Antigravity, Claude Code, Codex, Cursor, OpenCode, and Windsurf.
    Never creates directories or modifies files. Always returns expanded absolute
    config paths (never unexpanded ``~/`` prefixes).
    """
    raw_home = Path(home_dir).expanduser() if home_dir is not None else Path.home()
    eff_home: Path | None = None
    try:
        if not raw_home.is_symlink():
            resolved_home = raw_home.resolve()
            eff_home = resolved_home
    except OSError:
        eff_home = None

    eff_repo: Path | None = None
    if repo_root is not None:
        raw_repo = Path(repo_root).expanduser()
        try:
            if not raw_repo.is_symlink() and raw_repo.is_dir():
                eff_repo = raw_repo.resolve()
        except OSError:
            eff_repo = None

    home_exists = bool(eff_home is not None and eff_home.is_dir())
    results: list[dict[str, Any]] = []
    for ide_id in MCP_SETUP_IDES:
        spec = _MCP_SETUP_SPECS[ide_id]
        home_hits: list[str] = []
        repo_hits: list[str] = []
        if home_exists and eff_home is not None:
            for rel in spec.home_detect_markers:
                if _safe_non_symlink_exists(eff_home, rel):
                    home_hits.append(str(eff_home.joinpath(*Path(rel).parts)))
        if eff_repo is not None:
            for rel in spec.repo_detect_markers:
                if _safe_non_symlink_exists(eff_repo, rel):
                    repo_hits.append(str(eff_repo.joinpath(*Path(rel).parts)))
        if not (home_hits or repo_hits):
            continue
        user_rel = _resolve_user_config_rel(eff_home if home_exists else None, spec)
        user_cfg = eff_home.joinpath(*Path(user_rel).parts) if eff_home is not None else Path(user_rel)
        user_cfg_exists = bool(home_exists and eff_home is not None and _safe_non_symlink_exists(eff_home, user_rel))
        repo_cfg: Path | None = None
        repo_cfg_exists = False
        if eff_repo is not None:
            repo_cfg = eff_repo.joinpath(*Path(spec.repo_config_rel).parts)
            repo_cfg_exists = _safe_non_symlink_exists(eff_repo, spec.repo_config_rel)
        results.append(
            {
                "ide": ide_id,
                "display_name": spec.display_name,
                "config_format": spec.config_format,
                "in_home": bool(home_hits),
                "in_repo": bool(repo_hits),
                "detected_via": [*repo_hits, *home_hits],
                "user_config_path": str(user_cfg),
                "user_config_exists": user_cfg_exists,
                "repo_config_path": str(repo_cfg) if repo_cfg is not None else None,
                "repo_config_exists": repo_cfg_exists,
            }
        )
    return results


def _validate_http_mcp_url(raw_url: str | None) -> str:
    """Validate HTTP MCP URL without urllib imports; fail closed on embedded secrets or userinfo."""
    url = (str(raw_url).strip() if raw_url is not None else "") or DEFAULT_MCP_HTTP_URL
    if url.startswith("~/"):
        raise ValueError(f"MCP HTTP URL must not start with '~/': {url!r}")
    match = _HTTP_URL_RE.match(url)
    if not match:
        raise ValueError(f"Invalid MCP HTTP URL {url!r}; expected http(s)://<host>[:port][/path].")
    authority = match.group(2)
    if "@" in authority:
        raise ValueError("MCP HTTP URL must not embed credentials (userinfo '@') — use CNS_MCP_TOKEN env var.")
    if _RAW_SECRET_RE.search(url):
        raise ValueError("MCP HTTP URL appears to contain a raw secret/token — use CNS_MCP_TOKEN env var.")
    query = match.group(4) or ""
    if query and re.search(r"(?:^|[?&])(?:token|api_key|apikey|key|secret|auth|bearer)=", query, re.IGNORECASE):
        raise ValueError("MCP HTTP URL must not embed auth tokens in query parameters — use CNS_MCP_TOKEN env var.")
    return url


def _resolve_mcp_stdio_command(
    *,
    eff_home: Path,
    home_dir_explicit: bool,
    cli_path: Path | str | None = None,
) -> tuple[str, list[str]]:
    """Resolve expanded absolute stdio command + prefix args (never emits raw ``~/``)."""
    if cli_path is not None:
        raw_cli = str(cli_path).strip()
        if not raw_cli:
            raise ValueError("cli_path must be non-empty when provided.")
        resolved_cli = Path(raw_cli).expanduser().resolve()
        cmd_str = str(resolved_cli)
        if cmd_str.startswith("~/") or not resolved_cli.is_absolute():
            raise ValueError(f"Resolved CLI path must be absolute without '~/': {cmd_str!r}")
        return cmd_str, []

    candidates: list[Path] = []
    if not home_dir_explicit:
        for env_key in ("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME"):
            env_home = os.environ.get(env_key, "").strip()
            if env_home:
                env_base = Path(env_home).expanduser().resolve()
                candidates.append(env_base / "bin" / "cns")
                candidates.append(env_base / "bin" / "eos")
                break
    candidates.append(eff_home / ".cns" / "bin" / "cns")
    candidates.append(eff_home / ".eos" / "bin" / "eos")

    for cand in candidates:
        try:
            if not cand.is_symlink() and cand.is_file():
                resolved_cand = cand.resolve()
                return str(resolved_cand), []
        except OSError:
            continue

    # Fall back to the local framework entrypoint with absolute path (never '~/').
    epic_py = Path(__file__).resolve().parent / "epic.py"
    if epic_py.is_file():
        return str(Path(sys.executable).resolve()), [str(epic_py.resolve())]
    return str(Path(sys.executable).resolve()), ["-m", "swarmcns_pkg"]


def _build_mcp_setup_entry(
    spec: _McpSetupIdeSpec,
    *,
    profile: str,
    transport: str,
    agent: str,
    repo_root: Path | None,
    scope: str,
    eff_home: Path,
    home_dir_explicit: bool,
    http_url: str | None = None,
    cli_path: Path | str | None = None,
) -> tuple[dict[str, Any], str]:
    """Build the ``swarmcns`` MCP server entry dict and verify zero ``~/`` or raw secrets."""
    if transport == "http":
        clean_url = _validate_http_mcp_url(http_url)
        if spec.config_format == "toml":
            entry: dict[str, Any] = {
                "url": clean_url,
                "bearer_token_env_var": "CNS_MCP_TOKEN",
            }
            lines = [
                f"[mcp_servers.{_MCP_SERVER_KEY}]",
                f"url = {json.dumps(clean_url)}",
                'bearer_token_env_var = "CNS_MCP_TOKEN"',
            ]
            rendered = "\n".join(lines) + "\n"
        elif spec.command_mode == "argv":
            entry = {
                "type": "remote",
                "url": clean_url,
                "enabled": True,
                "headers": {"Authorization": "Bearer ${CNS_MCP_TOKEN}"},
            }
            rendered = json.dumps(entry)
        else:
            entry = {
                "type": "http",
                "url": clean_url,
                "headers": {"Authorization": "Bearer ${CNS_MCP_TOKEN}"},
            }
            rendered = json.dumps(entry)
    else:
        command, prefix_args = _resolve_mcp_stdio_command(
            eff_home=eff_home,
            home_dir_explicit=home_dir_explicit,
            cli_path=cli_path,
        )
        args = list(prefix_args)
        if repo_root is not None:
            args.extend(["--repo", str(repo_root.resolve())])
        args.extend(["mcp", "serve", "--profile", profile, "--agent", agent])
        for tok in (command, *args):
            if tok.startswith("~/"):
                raise ValueError(f"Refusing unexpanded '~/' path in MCP config (DOC-23): {tok!r}")
        if spec.config_format == "toml":
            entry = {"command": command, "args": args}
            args_toml = ", ".join(json.dumps(a) for a in args)
            rendered = (
                f"[mcp_servers.{_MCP_SERVER_KEY}]\n"
                f"command = {json.dumps(command)}\n"
                f"args = [{args_toml}]\n"
            )
        elif spec.command_mode == "argv":
            entry = {"type": "local", "command": [command, *args], "enabled": True}
            rendered = json.dumps(entry)
        else:
            entry = {"command": command, "args": args}
            rendered = json.dumps(entry)

    if _RAW_SECRET_RE.search(rendered):
        raise ValueError("Refusing to write raw secret/token into MCP config (PRIV-05/DOC-24).")
    return entry, rendered


def _strip_toml_quotes(part: str) -> str:
    s = part.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        return s[1:-1]
    return s


def _split_toml_header_parts(header: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    in_quote: str | None = None
    escaped = False
    for ch in header:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if in_quote is not None:
            buf.append(ch)
            if in_quote == '"' and ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            buf.append(ch)
        elif ch == ".":
            parts.append(_strip_toml_quotes("".join(buf)))
            buf = []
        else:
            buf.append(ch)
    parts.append(_strip_toml_quotes("".join(buf)))
    return [p for p in parts if p != ""]


def _validate_toml_text(text: str) -> None:
    """Validate TOML syntax using stdlib ``tomllib`` (3.11+) or ``cns_deps._parse_toml`` (3.9/3.10)."""
    if not text.strip():
        return
    try:
        import tomllib  # type: ignore[import-not-found]  # noqa: PLC0415
    except ImportError:
        try:
            import cns_deps as _cns_deps  # noqa: PLC0415
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_deps as _cns_deps  # type: ignore[no-redef]  # noqa: PLC0415

        _cns_deps._parse_toml(text)
        return
    tomllib.loads(text)


def _find_toml_section_spans(lines: list[str], target_path: list[str]) -> list[tuple[int, int]]:
    """Return ``(start_idx, end_idx)`` line spans for exact TOML table headers matching ``target_path``."""
    header_positions: list[tuple[int, list[str], bool]] = []
    in_triple: str | None = None
    for idx, line in enumerate(lines):
        if in_triple is not None:
            if in_triple in line:
                in_triple = None
            continue
        m_arr = _TOML_ARRAY_HEADER_RE.match(line)
        if m_arr:
            header_positions.append((idx, _split_toml_header_parts(m_arr.group(1)), True))
            continue
        m_tbl = _TOML_HEADER_RE.match(line)
        if m_tbl:
            header_positions.append((idx, _split_toml_header_parts(m_tbl.group(1)), False))
            continue
        for delim in ('"""', "'''"):
            if line.count(delim) % 2 == 1:
                in_triple = delim
                break

    spans: list[tuple[int, int]] = []
    for pos_i, (start_idx, parts, is_array) in enumerate(header_positions):
        if not is_array and parts == target_path:
            end_idx = header_positions[pos_i + 1][0] if pos_i + 1 < len(header_positions) else len(lines)
            spans.append((start_idx, end_idx))
    return spans


def _merge_codex_toml_mcp_config(
    existing_text: str,
    block_text: str,
) -> tuple[str, bool]:
    """Non-destructively insert or replace ``[mcp_servers.swarmcns]`` inside a Codex TOML file."""
    _validate_toml_text(existing_text)
    block_lines = [ln for ln in block_text.rstrip("\n").splitlines()]
    lines = existing_text.splitlines()
    target_path = ["mcp_servers", _MCP_SERVER_KEY]
    spans = _find_toml_section_spans(lines, target_path)
    if len(spans) > 1:
        raise ValueError("Duplicate [mcp_servers.swarmcns] sections found in TOML config; refusing to edit.")

    if spans:
        start_idx, end_idx = spans[0]
        # Preserve trailing blank lines separating this section from the next header.
        content_end = end_idx
        while content_end > start_idx and not lines[content_end - 1].strip():
            content_end -= 1
        existing_section = lines[start_idx:content_end]
        if existing_section == block_lines:
            return existing_text, False
        trailing_blanks = lines[content_end:end_idx]
        new_lines = [*lines[:start_idx], *block_lines, *trailing_blanks, *lines[end_idx:]]
        new_text = "\n".join(new_lines) + "\n"
    elif existing_text.strip():
        new_text = existing_text.rstrip("\n") + "\n\n" + "\n".join(block_lines) + "\n"
    else:
        new_text = "\n".join(block_lines) + "\n"

    _validate_toml_text(new_text)
    return new_text, new_text != existing_text


def _strip_jsonc_comments(text: str) -> str:
    """Strip ``//`` line and ``/* ... */`` block comments outside JSON string literals."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = min(n, i + 2)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_jsonc_trailing_commas(text: str) -> str:
    """Remove trailing commas before ``}`` or ``]`` outside JSON string literals."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in ("}", "]"):
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _parse_jsonc(text: str) -> Any:
    """Parse JSON or JSONC (comments + trailing commas)."""
    cleaned = _strip_jsonc_trailing_commas(_strip_jsonc_comments(text))
    return json.loads(cleaned)


def _merge_json_mcp_config(
    existing_text: str,
    wrapper_path: tuple[str, ...],
    entry: dict[str, Any],
) -> tuple[str, bool]:
    """Non-destructively insert or update only ``wrapper_path`` (``swarmcns``) in a JSON/JSONC MCP config."""
    if existing_text.strip():
        data = _parse_jsonc(existing_text)
        if not isinstance(data, dict):
            raise ValueError("Existing MCP config root must be a JSON object.")
    else:
        data = {}

    cur: dict[str, Any] = data
    for key in wrapper_path[:-1]:
        existing_val = cur.get(key)
        if existing_val is None:
            nxt: dict[str, Any] = {}
            cur[key] = nxt
            cur = nxt
        elif isinstance(existing_val, dict):
            cur = existing_val
        else:
            raise ValueError(f"Existing MCP config key {key!r} must be a JSON object.")

    leaf_key = wrapper_path[-1]
    if leaf_key in cur and cur[leaf_key] == entry:
        return existing_text, False

    cur[leaf_key] = entry
    new_text = json.dumps(data, indent=2) + "\n"
    reparsed = json.loads(new_text)
    if not isinstance(reparsed, dict):
        raise ValueError("Serialized MCP config failed JSON object validation.")
    return new_text, new_text != existing_text


def _spi_read_bytes(base_root: Path, rel_path: str, *, max_bytes: int = 16 * 1024 * 1024) -> bytes:
    """Read a confined regular file via ``GitPlainStore.read_local_path_bounded`` (zero raw IO)."""
    try:
        import cns_storage as _cns_storage  # noqa: PLC0415
        import cns_storage_git as _cns_storage_git  # noqa: PLC0415
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cns_storage  # type: ignore[no-redef]  # noqa: PLC0415
        from . import cns_storage_git as _cns_storage_git  # type: ignore[no-redef]  # noqa: PLC0415

    store = _cns_storage_git.GitPlainStore(base_root)
    viewer = _cns_storage.ViewerContext.for_static_export(viewer_id="cns_mcp_setup")
    data, truncated = store.read_local_path_bounded(
        base_root.joinpath(*Path(rel_path).parts),
        viewer=viewer,
        max_bytes=max_bytes,
    )
    if truncated:
        raise ValueError(f"Refusing to modify config larger than {max_bytes} bytes: {rel_path}")
    return data


def _spi_write_bytes(base_root: Path, rel_path: str, content: bytes, *, mode: int) -> None:
    """Write ``content`` atomically via ``GitPlainStore.write_cas`` (zero raw IO, fsync + mode)."""
    try:
        import cns_storage as _cns_storage  # noqa: PLC0415
        import cns_storage_git as _cns_storage_git  # noqa: PLC0415
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cns_storage  # type: ignore[no-redef]  # noqa: PLC0415
        from . import cns_storage_git as _cns_storage_git  # type: ignore[no-redef]  # noqa: PLC0415

    norm_rel = Path(rel_path).as_posix().lstrip("/")
    store = _cns_storage_git.GitPlainStore(base_root)
    ref = _cns_storage.ObjRef(
        backend=_cns_storage.DEFAULT_BACKEND,
        mount=_cns_storage.DEFAULT_MOUNT,
        logical_key=norm_rel,
    )
    store.write_cas(
        ref,
        content,
        expected_version=_cns_storage.UNCONDITIONAL,
        scope_id=_cns_storage.SCOPE_PUBLIC,
        mode=mode,
    )


def _create_timestamped_backup(base_root: Path, rel_path: str, raw: bytes) -> Path:
    """Create a timestamped ``0o600`` ``.bak`` backup alongside ``rel_path`` without deleting anything."""
    dest = base_root.joinpath(*Path(rel_path).parts)
    rel_parent = Path(rel_path).parent
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bak_name = f"{dest.name}.{stamp}.bak"
    bak_rel = (rel_parent / bak_name).as_posix() if str(rel_parent) != "." else bak_name
    cand = base_root.joinpath(*Path(bak_rel).parts)
    counter = 1
    while cand.exists() or cand.is_symlink():
        bak_name = f"{dest.name}.{stamp}_{counter}.bak"
        bak_rel = (rel_parent / bak_name).as_posix() if str(rel_parent) != "." else bak_name
        cand = base_root.joinpath(*Path(bak_rel).parts)
        counter += 1
    _spi_write_bytes(base_root, bak_rel, raw, mode=0o600)
    return cand


def _unified_config_diff(dest: Path, before: str, after: str) -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=str(dest),
            tofile=str(dest),
        )
    )


def setup_mcp_clients(
    *,
    ide: str = "all",
    profile: str = DEFAULT_MCP_SETUP_PROFILE,
    scope: str = "user",
    transport: str = "stdio",
    http_url: str | None = None,
    agent: str = "cos-agent",
    repo_root: Path | str | None = None,
    home_dir: Path | str | None = None,
    cli_path: Path | str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Auto-detect installed AI IDEs and non-destructively wire SwarmCNS MCP configs.

    Fail-closed dry-run by default (``dry_run=True``): computes exact planned paths and
    unified diffs with zero writes. When ``dry_run=False``, validates merged JSON/TOML,
    creates a timestamped ``0o600`` ``.bak`` backup before modifying any existing file,
    writes atomically, preserves all sibling non-SwarmCNS MCP servers, emits only expanded
    absolute paths (never raw ``~/``), and never writes raw API keys or ``cns_mcp_*`` tokens.
    """
    norm_ide = str(ide or "all").strip().lower()
    if norm_ide != "all" and norm_ide not in MCP_SETUP_IDES:
        raise ValueError(f"Invalid IDE {ide!r}; expected one of {', '.join((*MCP_SETUP_IDES, 'all'))}")

    norm_profile = str(profile or DEFAULT_MCP_SETUP_PROFILE).strip()
    if norm_profile not in MCP_SETUP_PROFILES:
        raise ValueError(f"Invalid MCP profile {profile!r}; expected one of {', '.join(MCP_SETUP_PROFILES)}")

    norm_scope = str(scope or "user").strip().lower()
    if norm_scope not in ("user", "repo"):
        raise ValueError(f"Invalid scope {scope!r}; expected 'user' or 'repo'")

    norm_transport = str(transport or "stdio").strip().lower()
    if norm_transport not in ("stdio", "http"):
        raise ValueError(f"Invalid transport {transport!r}; expected 'stdio' or 'http'")

    clean_agent = str(agent or "").strip() or "cos-agent"

    if norm_transport == "http":
        http_url = _validate_http_mcp_url(http_url)

    home_dir_explicit = home_dir is not None
    raw_home = Path(home_dir).expanduser() if home_dir_explicit else Path.home()
    if raw_home.is_symlink():
        raise ValueError(f"Refusing symlinked home directory: {raw_home}")
    eff_home = raw_home.resolve()

    eff_repo: Path | None = None
    if repo_root is not None:
        raw_repo = Path(repo_root).expanduser()
        if raw_repo.is_symlink():
            raise ValueError(f"Refusing symlinked repository root: {raw_repo}")
        if not raw_repo.is_dir():
            raise ValueError(f"Repository root does not exist: {raw_repo}")
        eff_repo = raw_repo.resolve()
    elif norm_scope == "repo":
        raise ValueError("--scope repo requires a valid repository root.")

    detected = detect_installed_ides(home_dir=eff_home, repo_root=eff_repo)
    detected_ids = [d["ide"] for d in detected]
    selected_ids = detected_ids if norm_ide == "all" else [norm_ide]

    summary = {
        "created": 0,
        "updated": 0,
        "unchanged": 0,
        "would_create": 0,
        "would_update": 0,
        "skipped": 0,
        "errors": 0,
    }

    if not selected_ids:
        return {
            "ok": True,
            "status": "noop",
            "dry_run": bool(dry_run),
            "apply": not bool(dry_run),
            "scope": norm_scope,
            "profile": norm_profile,
            "transport": norm_transport,
            "selected_ides": [],
            "detected_ides": detected_ids,
            "results": [],
            "summary": summary,
            "message": "No supported AI IDEs detected. Pass --ide <name> to configure a specific client.",
        }

    results: list[dict[str, Any]] = []
    has_errors = False

    for target_ide in selected_ids:
        spec = _MCP_SETUP_SPECS[target_ide]
        base_root = eff_repo if norm_scope == "repo" else eff_home
        assert base_root is not None
        rel_path = spec.repo_config_rel if norm_scope == "repo" else _resolve_user_config_rel(eff_home, spec)
        item: dict[str, Any] = {
            "ide": target_ide,
            "display_name": spec.display_name,
            "scope": norm_scope,
            "config_format": spec.config_format,
            "config_path": str(base_root.joinpath(*Path(rel_path).parts)),
            "rel_path": rel_path,
            "server_key": _MCP_SERVER_KEY,
            "backup_path": None,
            "changed": False,
            "diff": "",
            "error": None,
            "ok": True,
            "status": "unchanged",
        }
        try:
            dest = _check_confined_no_symlink(base_root, rel_path)
            item["config_path"] = str(dest)
            exists = dest.is_file()
            raw_existing = _spi_read_bytes(base_root, rel_path) if exists else b""
            existing_text = raw_existing.decode("utf-8") if exists else ""

            entry, rendered_block = _build_mcp_setup_entry(
                spec,
                profile=norm_profile,
                transport=norm_transport,
                agent=clean_agent,
                repo_root=eff_repo,
                scope=norm_scope,
                eff_home=eff_home,
                home_dir_explicit=home_dir_explicit,
                http_url=http_url,
                cli_path=cli_path,
            )

            if spec.config_format == "toml":
                new_text, changed = _merge_codex_toml_mcp_config(existing_text, rendered_block)
            else:
                new_text, changed = _merge_json_mcp_config(existing_text, spec.wrapper_path, entry)

            item["changed"] = changed
            if not changed:
                item["status"] = "unchanged"
                summary["unchanged"] += 1
            else:
                item["diff"] = _unified_config_diff(dest, existing_text, new_text)
                if dry_run:
                    item["status"] = "would_update" if exists else "would_create"
                    summary[item["status"]] += 1
                else:
                    if exists:
                        backup = _create_timestamped_backup(base_root, rel_path, raw_existing)
                        item["backup_path"] = str(backup)
                        try:
                            existing_mode = stat.S_IMODE(dest.stat().st_mode)
                        except OSError:
                            existing_mode = 0o600 if norm_scope == "user" else 0o644
                        write_mode = (existing_mode & 0o600) if norm_scope == "user" else existing_mode
                        if write_mode == 0:
                            write_mode = 0o600
                    else:
                        write_mode = 0o600 if norm_scope == "user" else 0o644
                    _spi_write_bytes(base_root, rel_path, new_text.encode("utf-8"), mode=write_mode)
                    item["status"] = "updated" if exists else "created"
                    summary[item["status"]] += 1
        except (OSError, ValueError) as exc:
            has_errors = True
            item["ok"] = False
            item["status"] = "error"
            item["error"] = str(exc)
            summary["errors"] += 1
        results.append(item)

    if has_errors:
        overall_status = "error"
    elif dry_run:
        overall_status = "dry_run" if (summary["would_create"] or summary["would_update"]) else "unchanged"
    else:
        overall_status = "applied" if (summary["created"] or summary["updated"]) else "unchanged"

    return {
        "ok": not has_errors,
        "status": overall_status,
        "dry_run": bool(dry_run),
        "apply": not bool(dry_run),
        "scope": norm_scope,
        "profile": norm_profile,
        "transport": norm_transport,
        "selected_ides": selected_ids,
        "detected_ides": detected_ids,
        "results": results,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# Universal Session Title Capability Registry (`cns session title`, v2.19.0)
# ---------------------------------------------------------------------------

VALID_TITLE_TRANSPORTS: tuple[str, ...] = (
    "loopback_rpc",
    "herdr_hc_osc",
    "osc_terminal",
    "noop_presence",
)


@dataclass(frozen=True)
class ClientTitleCapabilitySpec:
    """Zero-network capability metadata for updating a client's live session title."""

    client_id: str
    display_name: str
    title_transport: str  # one of VALID_TITLE_TRANSPORTS
    supports_rename: bool
    supports_osc_title: bool
    supports_osc_7501: bool
    env_markers: tuple[str, ...]
    rpc_env_vars: tuple[str, ...]
    notes: str


CLIENT_TITLE_CAPABILITIES: tuple[ClientTitleCapabilitySpec, ...] = (
    ClientTitleCapabilitySpec(
        client_id="antigravity",
        display_name="Antigravity",
        title_transport="loopback_rpc",
        supports_rename=True,
        supports_osc_title=False,
        supports_osc_7501=False,
        env_markers=(
            "ANTIGRAVITY_CONVERSATION_ID",
            "ANTIGRAVITY_LS_ADDRESS",
            "ANTIGRAVITY_SERVER_URL",
            "ANTIGRAVITY_ARTIFACT_DIR",
            "ANTIGRAVITY_BRAIN_DIR",
        ),
        rpc_env_vars=(
            "ANTIGRAVITY_LS_ADDRESS",
            "ANTIGRAVITY_CSRF_TOKEN",
            "ANTIGRAVITY_CONVERSATION_ID",
        ),
        notes="Loopback-only ConversationService/UpdateConversation RPC.",
    ),
    ClientTitleCapabilitySpec(
        client_id="herdr",
        display_name="Herdr",
        title_transport="herdr_hc_osc",
        supports_rename=True,
        supports_osc_title=True,
        supports_osc_7501=True,
        env_markers=("HC_TERMINAL_ID", "HERDR_TERMINAL_ID", "HERDR_SESSION"),
        rpc_env_vars=(),
        notes="hc label (shell=False) and/or sanitized OSC 7501 status sequence.",
    ),
    ClientTitleCapabilitySpec(
        client_id="opencode",
        display_name="OpenCode",
        title_transport="loopback_rpc",
        supports_rename=True,
        supports_osc_title=False,
        supports_osc_7501=False,
        env_markers=("OPENCODE_SESSION_ID", "OPENCODE_SERVER_URL", "OPENCODE_PID"),
        rpc_env_vars=("OPENCODE_SERVER_URL", "OPENCODE_SESSION_ID"),
        notes="Loopback-only PATCH /session/<id> RPC.",
    ),
    ClientTitleCapabilitySpec(
        client_id="claude",
        display_name="Claude Code",
        title_transport="osc_terminal",
        supports_rename=True,
        supports_osc_title=True,
        supports_osc_7501=False,
        env_markers=("CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"),
        rpc_env_vars=(),
        notes="Local presence metadata and sanitized OSC 0/2 terminal title.",
    ),
    ClientTitleCapabilitySpec(
        client_id="codex",
        display_name="Codex",
        title_transport="osc_terminal",
        supports_rename=True,
        supports_osc_title=True,
        supports_osc_7501=False,
        env_markers=("CODEX_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SANDBOX"),
        rpc_env_vars=(),
        notes="Local presence metadata and sanitized OSC 0/2 terminal title.",
    ),
    ClientTitleCapabilitySpec(
        client_id="gemini-cli",
        display_name="Google Gemini CLI",
        title_transport="osc_terminal",
        supports_rename=True,
        supports_osc_title=True,
        supports_osc_7501=False,
        env_markers=("GEMINI_CLI_SESSION_ID", "GEMINI_SESSION_ID", "GEMINI_CLI"),
        rpc_env_vars=(),
        notes="Local presence metadata and sanitized OSC 0/2 terminal title.",
    ),
    ClientTitleCapabilitySpec(
        client_id="hermes",
        display_name="Hermes",
        title_transport="osc_terminal",
        supports_rename=True,
        supports_osc_title=True,
        supports_osc_7501=False,
        env_markers=("HERMES_SESSION_ID", "HERMES_AGENT"),
        rpc_env_vars=(),
        notes="Local presence metadata and sanitized OSC 0/2 terminal title.",
    ),
    ClientTitleCapabilitySpec(
        client_id="cursor",
        display_name="Cursor",
        title_transport="noop_presence",
        supports_rename=False,
        supports_osc_title=False,
        supports_osc_7501=False,
        env_markers=("CURSOR_SESSION_ID", "CURSOR_TRACE_ID", "CURSOR_AGENT"),
        rpc_env_vars=(),
        notes="No external chat-rename RPC; updates presence.json session_title.",
    ),
    ClientTitleCapabilitySpec(
        client_id="windsurf",
        display_name="Windsurf",
        title_transport="noop_presence",
        supports_rename=False,
        supports_osc_title=False,
        supports_osc_7501=False,
        env_markers=("WINDSURF_SESSION_ID", "CODEIUM_SESSION_ID"),
        rpc_env_vars=(),
        notes="No external chat-rename RPC; updates presence.json session_title.",
    ),
    ClientTitleCapabilitySpec(
        client_id="zed",
        display_name="Zed",
        title_transport="noop_presence",
        supports_rename=False,
        supports_osc_title=False,
        supports_osc_7501=False,
        env_markers=("ZED_SESSION_ID", "ZED_TERM"),
        rpc_env_vars=(),
        notes="No external chat-rename RPC; updates presence.json session_title.",
    ),
    ClientTitleCapabilitySpec(
        client_id="cline",
        display_name="Cline",
        title_transport="noop_presence",
        supports_rename=False,
        supports_osc_title=False,
        supports_osc_7501=False,
        env_markers=("CLINE_SESSION_ID", "CLINE_TASK_ID"),
        rpc_env_vars=(),
        notes="No external chat-rename RPC; updates presence.json session_title.",
    ),
    ClientTitleCapabilitySpec(
        client_id="roo",
        display_name="Roo Code",
        title_transport="noop_presence",
        supports_rename=False,
        supports_osc_title=False,
        supports_osc_7501=False,
        env_markers=("ROO_SESSION_ID", "ROO_TASK_ID"),
        rpc_env_vars=(),
        notes="No external chat-rename RPC; updates presence.json session_title.",
    ),
    ClientTitleCapabilitySpec(
        client_id="vscode",
        display_name="VS Code",
        title_transport="noop_presence",
        supports_rename=False,
        supports_osc_title=False,
        supports_osc_7501=False,
        env_markers=("VSCODE_IPC_HOOK_CLI", "VSCODE_PID"),
        rpc_env_vars=(),
        notes="No external chat-rename RPC; updates presence.json session_title.",
    ),
)

CLIENT_TITLE_CAPABILITIES_BY_ID: dict[str, ClientTitleCapabilitySpec] = {
    spec.client_id: spec for spec in CLIENT_TITLE_CAPABILITIES
}

VALID_TITLE_CLIENTS: tuple[str, ...] = tuple(spec.client_id for spec in CLIENT_TITLE_CAPABILITIES)

_TITLE_CLIENT_ALIASES: dict[str, str] = {
    "claude-code": "claude",
    "claude_code": "claude",
    "gemini": "gemini-cli",
    "gemini_cli": "gemini-cli",
    "roo-code": "roo",
    "roo_code": "roo",
    "vs-code": "vscode",
    "vs_code": "vscode",
}


def supported_title_clients() -> tuple[str, ...]:
    """Return canonical client IDs supporting ``cns session title`` metadata/adapters."""
    return VALID_TITLE_CLIENTS


def normalize_title_client_id(client_id: str | None) -> str:
    """Normalize a client identifier or alias to its canonical title-registry ID."""
    key = str(client_id or "").strip().lower()
    if not key:
        return ""
    return _TITLE_CLIENT_ALIASES.get(key, key)


def get_client_title_capability(client_id: str | None) -> ClientTitleCapabilitySpec | None:
    """Look up title capability metadata for a client ID (or alias); returns ``None`` if unknown."""
    norm = normalize_title_client_id(client_id)
    if not norm:
        return None
    return CLIENT_TITLE_CAPABILITIES_BY_ID.get(norm)


def detect_active_session_client(env: Mapping[str, str] | None = None) -> str | None:
    """Detect the active IDE/agent session client strictly from environment variables.

    Zero network calls, zero filesystem access. More specific inner CLI/agent markers
    take precedence over outer host terminals (for example, ``claude`` running inside
    a VS Code integrated terminal resolves to ``"claude"``).
    """
    src_env = os.environ if env is None else env
    explicit = normalize_title_client_id(src_env.get("CNS_SESSION_CLIENT"))
    if explicit and explicit in CLIENT_TITLE_CAPABILITIES_BY_ID:
        return explicit

    for spec in CLIENT_TITLE_CAPABILITIES:
        for var in spec.env_markers:
            if str(src_env.get(var, "")).strip():
                return spec.client_id

    if str(src_env.get("TERM_PROGRAM", "")).strip().lower() == "vscode":
        return "vscode"
    return None


__all__ = [
    "CLIENT_DETECTION_SPECS",
    "CLIENT_SPECS_BY_ID",
    "CLIENT_TITLE_CAPABILITIES",
    "CLIENT_TITLE_CAPABILITIES_BY_ID",
    "ClientDetectionSpec",
    "ClientTitleCapabilitySpec",
    "CNS_MARKER_END",
    "CNS_MARKER_START",
    "DEFAULT_MCP_HTTP_URL",
    "DEFAULT_MCP_SETUP_PROFILE",
    "MarkerRuleError",
    "MCP_SETUP_IDES",
    "MCP_SETUP_PROFILES",
    "REPO_MCP_CONFIG_CANDIDATES",
    "VALID_MARKER_STATES",
    "VALID_MCP_CLIENTS",
    "VALID_TITLE_CLIENTS",
    "VALID_TITLE_TRANSPORTS",
    "apply_marker_rule",
    "detect_active_session_client",
    "detect_installed_clients",
    "detect_installed_ides",
    "get_client_title_capability",
    "inspect_marker_state",
    "normalize_title_client_id",
    "remove_marker_rule",
    "resolve_cloud_rule_path",
    "setup_mcp_clients",
    "supported_clients",
    "supported_title_clients",
]
