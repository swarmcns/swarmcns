"""Universal Cloud & Remote Agents adapter generator for SwarmCNS (EPIC_059_CLD).

Pure Python 3.9+ stdlib + sibling SwarmCNS modules ONLY.
All repository file reads, writes, and deletes route strictly through
``cns_storage.StoreRegistry.for_repo(eff_root)`` (zero raw filesystem IO or
direct ``atomic_write_*`` bypass calls).

Supports 7 cloud/remote coding platforms:
  - Google Antigravity Remote Agents (``antigravity``)
  - Anthropic Claude Code Cloud (``claude``)
  - OpenAI Codex Cloud (``codex``)
  - Cursor Cloud Agents (``cursor``)
  - GitHub Copilot Coding Agent (``copilot``)
  - Cognition Devin (``devin``)
  - OpenHands Cloud / Generic POSIX VM (``openhands``)

Modes:
  - ``auto``: Mode A ready out-of-the-box; Mode B activates automatically at VM
    boot when ``$CNS_MCP_URL`` and ``$CNS_MCP_TOKEN`` are injected into runtime env.
  - ``mode_a``: Air-gapped Git-native (vendored ``cns/epic.py`` + pure-stdlib
    ``cns_yaml_fallback.py`` + remote Git CAS leases + PR Proofs).
  - ``mode_b``: Live remote HTTP MCP via runtime ``$HOME`` (``0600``) config by
    default. Repo-tracked MCP configs are emitted ONLY when
    ``write_repo_mcp=True`` with an explicit ``https://`` ``mcp_url`` and
    strictly env-var-only auth placeholders (zero raw tokens ever written).
"""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

try:
    import cns_clients
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_clients  # type: ignore[no-redef]

try:
    import cns_storage
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage  # type: ignore[no-redef]

try:
    import cns_secret_patterns
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_secret_patterns  # type: ignore[no-redef]

CLOUD_PROVIDERS: tuple[str, ...] = (
    "antigravity",
    "claude",
    "codex",
    "cursor",
    "copilot",
    "devin",
    "openhands",
)

VALID_CLOUD_MODES: tuple[str, ...] = ("auto", "mode_a", "mode_b")

# Strict 14-tool default allowlist for Mode B cloud_worker HTTP MCP (D-20261220-01).
CLOUD_WORKER_ALLOWLIST_TOOLS: tuple[str, ...] = (
    "cns_overview",
    "cns_ready",
    "cns_card_read",
    "cns_cloud_brief",
    "cns_search",
    "cns_recall_related",
    "cns_board_snapshot",
    "cns_validate",
    "cns_check_pr_proof",
    "cns_preflight_check",
    "cns_board_post",
    "cns_followon_add",
    "cns_usage_record",
    "cns_request_human_permission",
)

_CODEX_BLOCK_START = "# cns:cloud:start"
_CODEX_BLOCK_END = "# cns:cloud:end"

_CLOUD_SETUP_REL = ".cns-cloud/cloud_setup.sh"
_VENDORED_SETUP_REL = "cns/cns_templates/cloud/cloud_setup.sh"
_LEGACY_VENDORED_SETUP_REL = "eos/cns_templates/cloud/cloud_setup.sh"
_CURSOR_ENV_REL = ".cursor/environment.json"
_CURSOR_MCP_REL = ".cursor/mcp.json"
_CLAUDE_MCP_REL = ".mcp.json"
_CODEX_TOML_REL = ".codex/config.toml"
_COPILOT_WF_REL = ".github/workflows/copilot-setup-steps.yml"
_OPENHANDS_SETUP_REL = ".openhands/setup.sh"

_LOCAL_PRIVATE_MARKERS: tuple[str, ...] = (
    ".cns-local",
    ".eos-local",
    "internal/private",
    "mcp_http_tokens.json",
    "cns_local_streams.yaml",
    "eos_local_streams.yaml",
)

_BASHISM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pipefail", re.compile(r"\bset\s+-[A-Za-z]*o\s+pipefail\b")),
    ("double-bracket [[", re.compile(r"(?m)(?:^|[;&|]\s*)\[\[\s")),
    ("bash source builtin", re.compile(r"(?m)^\s*source\s+")),
    ("bash array syntax", re.compile(r"(?m)^\s*[A-Za-z_][A-Za-z0-9_]*=\([^)]*\)")),
)

_RAW_BEARER_RE = re.compile(r"\bBearer\s+(?!\$)[A-Za-z0-9._~+/=-]{20,}", re.IGNORECASE)
_CNS_RAW_TOKEN_RE = re.compile(r"\bcns_mcp_[A-Za-z0-9_-]{20,}\b")
_EOS_RAW_TOKEN_RE = re.compile(r"\beos_mcp_[A-Za-z0-9_-]{20,}\b")

_MANAGED_RULE_BODY = """## SwarmCNS Cloud Worker Protocol

- **Card-only PR mode:** Commit only the card's `owns_paths`, its card file under `_cns/work/<CARD_ID>.md`, and `<epic>/evidence/verify-<CARD_ID>.log`. Do **not** run `cns state`, `cns render`, or `cns checkpoint` inside cloud branches — the coordinator updates shared state post-merge.
- **PR title & commits:** Prefix PR titles and commit subjects with `[<EPIC_ID>/<CARD_ID>]`.
- **Bootstrap:** Run `sh ./.cns-cloud/cloud_setup.sh` (Thin-Repo default using the installed `cns` CLI; vendored repos may use `sh ./cns/cns_templates/cloud/cloud_setup.sh`). Thin Repos (`runtime: cli`) never execute repo-local `cns/epic.py`.
- **Zero secrets & privacy:** Never commit credentials, machine-local private streams, or untracked local state. Mode B HTTP MCP uses runtime `$CNS_MCP_URL` / `$CNS_MCP_TOKEN` only.
- **Cross-model sign-off:** When `require_cross_model: true`, commit code + `cns verify` receipt keeping `status: in_progress` and open a Draft PR for an independent auditor."""


class CloudConfigError(ValueError):
    """Raised when cloud adapter configuration or inputs fail validation."""


# ---------------------------------------------------------------------------
# Storage SPI helpers (zero raw IO, zero atomic_write_*)
# ---------------------------------------------------------------------------


def _eff_root(repo_root: Path | str) -> Path:
    return Path(repo_root).expanduser().resolve()


def _resolve_cloud_viewer(
    viewer: cns_storage.ViewerContext | None = None,
) -> cns_storage.ViewerContext:
    """Clamp cloud adapter reads strictly to static-export public scope."""
    if viewer is None:
        return cns_storage.ViewerContext.for_static_export(viewer_id="cns_cloud")
    return viewer.restrict(
        frozenset({cns_storage.SCOPE_PUBLIC}),
        is_static_export=True,
    )


def _spi_read_text(
    path: Path,
    *,
    repo_root: Path,
    viewer: cns_storage.ViewerContext | None = None,
) -> str | None:
    if not path.is_file() or path.is_symlink():
        return None
    reg = cns_storage.StoreRegistry.for_repo(repo_root)
    ref = reg.to_ref(path, repo_root=repo_root, for_write=False)
    eff_viewer = _resolve_cloud_viewer(viewer)
    res = reg.get_provider(ref.mount).read(ref, viewer=eff_viewer)
    readable = cns_storage.unwrap_readable(res)
    return readable.as_text()


def _spi_write_text(
    path: Path,
    content: str,
    *,
    repo_root: Path,
    mode: int | None = 0o644,
) -> None:
    reg = cns_storage.StoreRegistry.for_repo(repo_root)
    ref = reg.to_ref(path, repo_root=repo_root, for_write=True)
    reg.get_provider(ref.mount).write_cas(
        ref,
        content,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_PUBLIC,
        mode=mode,
    )


def _spi_delete_file(path: Path, *, repo_root: Path) -> bool:
    """Remove a managed cloud adapter file strictly through Storage SPI."""
    if not path.exists() or path.is_symlink():
        return False
    reg = cns_storage.StoreRegistry.for_repo(repo_root)
    src_ref = reg.to_ref(path, repo_root=repo_root, for_write=False)
    provider = reg.get_provider(src_ref.mount)
    trash_path = repo_root / ".cns-cloud" / "trash" / f"{uuid.uuid4().hex[:12]}-{path.name}"
    trash_ref = reg.to_ref(trash_path, repo_root=repo_root, for_write=True)
    provider.transition_bucket(
        src_ref,
        trash_ref,
        None,
        expected_src_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    provider.purge_trashed_only(
        trash_ref,
        actor="cns-cloud-remove",
        reason="reversible removal requested by cns cloud init --remove",
        gate_verdict=cns_storage.PURGE_ALLOWED_GATE_VERDICT,
    )
    return True


def _load_static_cloud_setup_template() -> str:
    """Load the packaged static POSIX ``cloud_setup.sh`` template via Storage SPI."""
    tmpl_path = Path(__file__).resolve().parent / "cns_templates" / "cloud" / "cloud_setup.sh"
    text = _spi_read_text(tmpl_path, repo_root=tmpl_path.parent)
    if text is None:
        raise CloudConfigError(f"Packaged cloud setup template not found: {tmpl_path}")
    return text


# ---------------------------------------------------------------------------
# Validation & normalization helpers
# ---------------------------------------------------------------------------


def normalize_providers(providers: str | Iterable[str] | None) -> tuple[str, ...]:
    """Normalize provider selector(s), expanding ``'all'`` to all 7 supported providers."""
    if providers is None:
        return CLOUD_PROVIDERS
    items: list[str] = []
    if isinstance(providers, str):
        raw_parts = [p.strip().lower() for p in providers.split(",") if p.strip()]
    else:
        raw_parts = []
        for entry in providers:
            for p in str(entry).split(","):
                clean = p.strip().lower()
                if clean:
                    raw_parts.append(clean)
    if not raw_parts:
        raise CloudConfigError("At least one cloud provider must be specified.")
    if "all" in raw_parts:
        return CLOUD_PROVIDERS
    seen: set[str] = set()
    for p in raw_parts:
        if p not in CLOUD_PROVIDERS:
            raise CloudConfigError(
                f"Unsupported cloud provider {p!r}; expected one of {CLOUD_PROVIDERS} or 'all'."
            )
        if p not in seen:
            seen.add(p)
            items.append(p)
    return tuple(items)


def _validate_https_mcp_url(mcp_url: str) -> str:
    clean = str(mcp_url or "").strip()
    if not clean:
        raise CloudConfigError("write_repo_mcp=True requires an explicit --mcp-url https://...")
    if any(ch.isspace() for ch in clean):
        raise CloudConfigError("mcp_url must not contain whitespace.")
    if _CNS_RAW_TOKEN_RE.search(clean) or _EOS_RAW_TOKEN_RE.search(clean):
        raise CloudConfigError("mcp_url must not embed raw MCP tokens.")
    parsed = urlsplit(clean)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise CloudConfigError(
            f"Repo-tracked MCP config requires a strict https:// URL (got {clean!r})."
        )
    if parsed.username is not None or parsed.password is not None:
        raise CloudConfigError("mcp_url must not contain embedded userinfo/credentials.")
    return clean


def _is_thin_cli_or_trusted_runtime(repo_root: Path) -> bool:
    import os as _os

    if _os.environ.get("CNS_TRUSTED_RUNTIME", "").strip() == "1":
        return True
    try:
        try:
            import cns_config as _cns_cfg  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover
            from . import cns_config as _cns_cfg  # type: ignore[no-redef]
        return _cns_cfg.get_repo_runtime_mode(repo_root) == "cli"
    except Exception:  # noqa: BLE001
        return False


def _resolve_setup_command(repo_root: Path) -> tuple[str, bool]:
    """Return ``(shell_command, uses_vendored_template)`` for repo setup scripts."""
    if _is_thin_cli_or_trusted_runtime(repo_root):
        return (f"sh ./{_CLOUD_SETUP_REL}", False)
    vendored = repo_root / _VENDORED_SETUP_REL
    if vendored.is_file() and not vendored.is_symlink():
        return (f"sh ./{_VENDORED_SETUP_REL}", True)
    legacy_vendored = repo_root / _LEGACY_VENDORED_SETUP_REL
    if legacy_vendored.is_file() and not legacy_vendored.is_symlink():
        return (f"sh ./{_LEGACY_VENDORED_SETUP_REL}", True)
    return (f"sh ./{_CLOUD_SETUP_REL}", False)


def _build_copilot_workflow(setup_cmd: str) -> str:
    return (
        "name: Copilot Setup Steps\n"
        "\n"
        "on:\n"
        "  workflow_dispatch:\n"
        "\n"
        "permissions:\n"
        "  contents: read\n"
        "\n"
        "jobs:\n"
        "  copilot-setup-steps:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - name: Checkout repository\n"
        "        uses: actions/checkout@v4\n"
        "        with:\n"
        "          fetch-depth: 0\n"
        "      - name: SwarmCNS cloud bootstrap\n"
        f"        run: {setup_cmd}\n"
    )


def _build_openhands_setup(setup_cmd: str) -> str:
    return (
        "#!/bin/sh\n"
        "set -eu\n"
        f"exec {setup_cmd} \"$@\"\n"
    )


def _build_cursor_mdc() -> str:
    body = (
        "---\n"
        "description: SwarmCNS Cloud Worker protocol (card-only PR mode, zero secrets)\n"
        "alwaysApply: true\n"
        "---\n\n"
    )
    return cns_clients.apply_marker_rule(body, _MANAGED_RULE_BODY)


def _build_untracked_mcp_snippets(providers: tuple[str, ...], mcp_url: str) -> dict[str, dict[str, Any]]:
    display_url = mcp_url or "https://<your-cns-host>/mcp"
    snippets: dict[str, dict[str, Any]] = {}
    if "antigravity" in providers:
        snippets["antigravity"] = {
            "target": "~/.gemini/config/mcp_config.json (0600, runtime only)",
            "command": 'agy mcp add --type http --header "Authorization: Bearer $CNS_MCP_TOKEN" cns "$CNS_MCP_URL"',
            "config": {
                "mcpServers": {
                    "cns": {
                        "serverUrl": display_url,
                        "headers": {"Authorization": "Bearer $CNS_MCP_TOKEN"},
                    }
                }
            },
        }
    if "copilot" in providers:
        snippets["copilot"] = {
            "target": "GitHub Repo Settings -> Copilot -> Coding agent -> MCP configuration (untracked snippet only)",
            "secret_env": "COPILOT_MCP_CNS_TOKEN",
            "config": {
                "mcpServers": {
                    "cns": {
                        "type": "http",
                        "url": display_url,
                        "headers": {"Authorization": "Bearer $COPILOT_MCP_CNS_TOKEN"},
                        "tools": list(CLOUD_WORKER_ALLOWLIST_TOOLS),
                    }
                }
            },
        }
    if "devin" in providers:
        snippets["devin"] = {
            "target": "~/.devin/mcp.json (0600, runtime only)",
            "config": {
                "mcpServers": {
                    "cns": {
                        "url": display_url,
                        "headers": {"Authorization": "Bearer $CNS_MCP_TOKEN"},
                    }
                }
            },
        }
    if "openhands" in providers:
        snippets["openhands"] = {
            "target": "~/.openhands/mcp.json (0600, runtime only)",
            "config": {
                "mcpServers": {
                    "cns": {
                        "url": display_url,
                        "headers": {"Authorization": "Bearer $CNS_MCP_TOKEN"},
                    }
                }
            },
        }
    return snippets


def _merge_json_mcp_file(
    existing_text: str | None,
    entry: dict[str, Any],
    *,
    remove: bool,
) -> tuple[str | None, bool]:
    """Merge or remove ``mcpServers.cns``. Returns ``(new_text_or_None_to_delete, changed)``."""
    data: dict[str, Any] = {}
    if existing_text is not None and existing_text.strip():
        try:
            loaded = json.loads(existing_text)
        except ValueError as exc:
            raise CloudConfigError(f"Refusing to modify invalid JSON MCP config: {exc}") from exc
        if not isinstance(loaded, dict):
            raise CloudConfigError("Refusing to modify non-object JSON MCP config.")
        data = dict(loaded)

    servers_raw = data.get("mcpServers")
    if servers_raw is not None and not isinstance(servers_raw, dict):
        raise CloudConfigError("Refusing to modify JSON MCP config with non-object 'mcpServers'.")
    servers = dict(servers_raw) if isinstance(servers_raw, dict) else {}

    if remove:
        if "cns" not in servers:
            return (existing_text, False)
        del servers["cns"]
        if servers:
            data["mcpServers"] = servers
        else:
            data.pop("mcpServers", None)
        if not data:
            return (None, True)
        return (json.dumps(data, indent=2) + "\n", True)

    servers["cns"] = entry
    data["mcpServers"] = servers
    new_text = json.dumps(data, indent=2) + "\n"
    return (new_text, new_text != (existing_text or ""))


def _merge_codex_toml(
    existing_text: str | None,
    mcp_url: str,
    *,
    remove: bool,
) -> tuple[str | None, bool]:
    """Merge or remove the managed ``# cns:cloud:start..end`` block in ``.codex/config.toml``."""
    cur = existing_text or ""
    has_start = _CODEX_BLOCK_START in cur
    has_end = _CODEX_BLOCK_END in cur
    if has_start != has_end:
        raise CloudConfigError("Malformed # cns:cloud:start/end markers in .codex/config.toml.")

    if remove:
        if not has_start:
            return (existing_text, False)
        s_idx = cur.index(_CODEX_BLOCK_START)
        e_idx = cur.index(_CODEX_BLOCK_END) + len(_CODEX_BLOCK_END)
        before = cur[:s_idx].rstrip("\n")
        after = cur[e_idx:].lstrip("\n")
        if before and after:
            updated = f"{before}\n\n{after}\n"
        elif before:
            updated = f"{before}\n"
        elif after:
            updated = f"{after}\n"
        else:
            return (None, True)
        return (updated, True)

    esc_url = mcp_url.replace("\\", "\\\\").replace('"', '\\"')
    block = (
        f"{_CODEX_BLOCK_START}\n"
        "[mcp_servers.cns]\n"
        f'url = "{esc_url}"\n'
        'bearer_token_env_var = "CNS_MCP_TOKEN"\n'
        f"{_CODEX_BLOCK_END}"
    )
    if has_start:
        s_idx = cur.index(_CODEX_BLOCK_START)
        e_idx = cur.index(_CODEX_BLOCK_END) + len(_CODEX_BLOCK_END)
        new_text = cur[:s_idx] + block + cur[e_idx:]
    elif cur.strip():
        new_text = cur.rstrip("\n") + "\n\n" + block + "\n"
    else:
        new_text = block + "\n"
    return (new_text, new_text != cur)


def _merge_cursor_env_json(
    existing_text: str | None,
    setup_cmd: str,
    *,
    remove: bool,
) -> tuple[str | None, bool]:
    data: dict[str, Any] = {}
    if existing_text is not None and existing_text.strip():
        try:
            loaded = json.loads(existing_text)
        except ValueError as exc:
            raise CloudConfigError(f"Refusing to modify invalid .cursor/environment.json: {exc}") from exc
        if not isinstance(loaded, dict):
            raise CloudConfigError("Refusing to modify non-object .cursor/environment.json.")
        data = dict(loaded)

    cur_install = str(data.get("install") or "")
    is_ours = "cloud_setup.sh" in cur_install
    if remove:
        if not is_ours:
            return (existing_text, False)
        data.pop("install", None)
        if not data:
            return (None, True)
        return (json.dumps(data, indent=2) + "\n", True)

    if cur_install and not is_ours:
        raise CloudConfigError(
            ".cursor/environment.json already has a custom 'install' command; refusing to overwrite."
        )
    data["install"] = setup_cmd
    new_text = json.dumps(data, indent=2) + "\n"
    return (new_text, new_text != (existing_text or ""))


def _record_plan_change(
    *,
    repo_root: Path,
    rel_path: str,
    existing_text: str | None,
    new_text: str | None,
    dry_run: bool,
    mode: int | None,
    actions: list[dict[str, str]],
) -> None:
    target = repo_root / rel_path
    if new_text is None:
        if existing_text is None:
            return
        actions.append({"path": rel_path, "action": "remove"})
        if not dry_run:
            _spi_delete_file(target, repo_root=repo_root)
        return
    if existing_text == new_text:
        actions.append({"path": rel_path, "action": "unchanged"})
        return
    act = "create" if existing_text is None else "update"
    actions.append({"path": rel_path, "action": act})
    if not dry_run:
        _spi_write_text(target, new_text, repo_root=repo_root, mode=mode)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def init_cloud_adapters(
    repo_root: Path | str,
    *,
    providers: str | Iterable[str] | None = "all",
    mode: str = "auto",
    mcp_url: str = "",
    write_repo_mcp: bool = False,
    dry_run: bool = False,
    remove: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Generate, preview (``dry_run``), or reverse (``remove``) cloud adapters.

    Defaults to runtime ``$HOME`` (``0600``) Mode B MCP registration (zero
    repo-tracked MCP files). Repo MCP configs are written ONLY when
    ``write_repo_mcp=True`` together with a strict ``https://`` ``mcp_url``.
    """
    root = _eff_root(repo_root)
    eff_viewer = _resolve_cloud_viewer(viewer)
    norm_providers = normalize_providers(providers)
    clean_mode = str(mode or "auto").strip().lower()
    if clean_mode not in VALID_CLOUD_MODES:
        raise CloudConfigError(f"Invalid cloud mode {mode!r}; expected one of {VALID_CLOUD_MODES}.")

    eff_mcp_url = ""
    if write_repo_mcp and not remove:
        eff_mcp_url = _validate_https_mcp_url(mcp_url)
    elif mcp_url and not remove:
        eff_mcp_url = _validate_https_mcp_url(mcp_url)

    setup_cmd, uses_vendored = _resolve_setup_command(root)
    actions: list[dict[str, str]] = []

    # 1. Shared POSIX bootstrap script at .cns-cloud/cloud_setup.sh (unless vendored & unchanged)
    if remove:
        setup_path = root / _CLOUD_SETUP_REL
        existing_setup = _spi_read_text(setup_path, repo_root=root, viewer=eff_viewer)
        if existing_setup is not None:
            _record_plan_change(
                repo_root=root,
                rel_path=_CLOUD_SETUP_REL,
                existing_text=existing_setup,
                new_text=None,
                dry_run=dry_run,
                mode=None,
                actions=actions,
            )
    elif not uses_vendored:
        tmpl_text = _load_static_cloud_setup_template()
        existing_setup = _spi_read_text(root / _CLOUD_SETUP_REL, repo_root=root, viewer=eff_viewer)
        _record_plan_change(
            repo_root=root,
            rel_path=_CLOUD_SETUP_REL,
            existing_text=existing_setup,
            new_text=tmpl_text,
            dry_run=dry_run,
            mode=0o755,
            actions=actions,
        )

    # 2. Instruction marker rules via cns_clients (deduplicated for shared AGENTS.md)
    handled_rule_paths: set[str] = set()
    for provider in norm_providers:
        rel_rule, rule_mode = cns_clients.resolve_cloud_rule_path(provider)
        if rel_rule in handled_rule_paths:
            continue
        handled_rule_paths.add(rel_rule)
        rule_path = root / rel_rule
        existing_rule = _spi_read_text(rule_path, repo_root=root, viewer=eff_viewer)
        if remove:
            if existing_rule is None:
                continue
            if rule_mode == "dedicated":
                _record_plan_change(
                    repo_root=root,
                    rel_path=rel_rule,
                    existing_text=existing_rule,
                    new_text=None,
                    dry_run=dry_run,
                    mode=None,
                    actions=actions,
                )
            else:
                cleaned = cns_clients.remove_marker_rule(existing_rule)
                target_text: str | None = cleaned if cleaned != "" else None
                _record_plan_change(
                    repo_root=root,
                    rel_path=rel_rule,
                    existing_text=existing_rule,
                    new_text=target_text,
                    dry_run=dry_run,
                    mode=0o644,
                    actions=actions,
                )
        else:
            if rule_mode == "dedicated":
                new_rule = _build_cursor_mdc()
            else:
                new_rule = cns_clients.apply_marker_rule(existing_rule or "", _MANAGED_RULE_BODY)
            _record_plan_change(
                repo_root=root,
                rel_path=rel_rule,
                existing_text=existing_rule,
                new_text=new_rule,
                dry_run=dry_run,
                mode=0o644,
                actions=actions,
            )

    # 3. Provider-specific bootstrap files
    if "cursor" in norm_providers:
        existing_ce = _spi_read_text(root / _CURSOR_ENV_REL, repo_root=root, viewer=eff_viewer)
        new_ce, _ = _merge_cursor_env_json(existing_ce, setup_cmd, remove=remove)
        _record_plan_change(
            repo_root=root,
            rel_path=_CURSOR_ENV_REL,
            existing_text=existing_ce,
            new_text=new_ce,
            dry_run=dry_run,
            mode=0o644,
            actions=actions,
        )

    if "copilot" in norm_providers:
        existing_wf = _spi_read_text(root / _COPILOT_WF_REL, repo_root=root, viewer=eff_viewer)
        new_wf: str | None = None if remove else _build_copilot_workflow(setup_cmd)
        _record_plan_change(
            repo_root=root,
            rel_path=_COPILOT_WF_REL,
            existing_text=existing_wf,
            new_text=new_wf,
            dry_run=dry_run,
            mode=0o644,
            actions=actions,
        )

    if "openhands" in norm_providers:
        existing_oh = _spi_read_text(root / _OPENHANDS_SETUP_REL, repo_root=root, viewer=eff_viewer)
        new_oh: str | None = None if remove else _build_openhands_setup(setup_cmd)
        _record_plan_change(
            repo_root=root,
            rel_path=_OPENHANDS_SETUP_REL,
            existing_text=existing_oh,
            new_text=new_oh,
            dry_run=dry_run,
            mode=0o755,
            actions=actions,
        )

    # 4. Optional repo-tracked Mode B MCP configs (ONLY when write_repo_mcp=True or remove=True)
    if write_repo_mcp or remove:
        if "claude" in norm_providers:
            existing_cm = _spi_read_text(root / _CLAUDE_MCP_REL, repo_root=root, viewer=eff_viewer)
            if existing_cm is not None or not remove:
                claude_entry = {
                    "type": "http",
                    "url": eff_mcp_url,
                    "headers": {"Authorization": "Bearer ${CNS_MCP_TOKEN}"},
                }
                new_cm, _ = _merge_json_mcp_file(existing_cm, claude_entry, remove=remove)
                _record_plan_change(
                    repo_root=root,
                    rel_path=_CLAUDE_MCP_REL,
                    existing_text=existing_cm,
                    new_text=new_cm,
                    dry_run=dry_run,
                    mode=0o644,
                    actions=actions,
                )

        if "cursor" in norm_providers:
            existing_cur = _spi_read_text(root / _CURSOR_MCP_REL, repo_root=root, viewer=eff_viewer)
            if existing_cur is not None or not remove:
                cursor_entry = {
                    "url": eff_mcp_url,
                    "headers": {"Authorization": "Bearer ${env:CNS_MCP_TOKEN}"},
                }
                new_cur, _ = _merge_json_mcp_file(existing_cur, cursor_entry, remove=remove)
                _record_plan_change(
                    repo_root=root,
                    rel_path=_CURSOR_MCP_REL,
                    existing_text=existing_cur,
                    new_text=new_cur,
                    dry_run=dry_run,
                    mode=0o644,
                    actions=actions,
                )

        if "codex" in norm_providers:
            existing_cx = _spi_read_text(root / _CODEX_TOML_REL, repo_root=root, viewer=eff_viewer)
            if existing_cx is not None or not remove:
                new_cx, _ = _merge_codex_toml(existing_cx, eff_mcp_url, remove=remove)
                _record_plan_change(
                    repo_root=root,
                    rel_path=_CODEX_TOML_REL,
                    existing_text=existing_cx,
                    new_text=new_cx,
                    dry_run=dry_run,
                    mode=0o644,
                    actions=actions,
                )

    untracked_snippets = {} if remove else _build_untracked_mcp_snippets(norm_providers, eff_mcp_url)

    return {
        "ok": True,
        "repo_root": str(root),
        "providers": list(norm_providers),
        "mode": clean_mode,
        "setup_command": setup_cmd,
        "uses_vendored_setup": uses_vendored,
        "write_repo_mcp": bool(write_repo_mcp and not remove),
        "dry_run": bool(dry_run),
        "remove": bool(remove),
        "actions": actions,
        "untracked_mcp_snippets": untracked_snippets,
    }


def _inspect_stale_cloud_branches(repo_root: Path) -> list[str]:
    """Best-effort read-only list of ``cns/cloud/*`` local branches."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "branch", "--list", "cns/cloud/*"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return []
        return [ln.lstrip("* ").strip() for ln in proc.stdout.splitlines() if ln.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def get_cloud_status(
    repo_root: Path | str,
    *,
    include_stale: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Read-only status summary for cloud adapters, Mode A/B readiness, and repo MCP configs."""
    root = _eff_root(repo_root)
    eff_viewer = _resolve_cloud_viewer(viewer)
    setup_cmd, uses_vendored = _resolve_setup_command(root)
    repo_setup_present = (root / _CLOUD_SETUP_REL).is_file() or uses_vendored

    providers_status: dict[str, dict[str, Any]] = {}
    for provider in CLOUD_PROVIDERS:
        rule_rel, _ = cns_clients.resolve_cloud_rule_path(provider)
        rule_text = _spi_read_text(root / rule_rel, repo_root=root, viewer=eff_viewer)
        rule_state = cns_clients.inspect_marker_state(rule_text) if rule_text is not None else "absent"
        adapter_files: list[str] = []
        if provider == "cursor" and (root / _CURSOR_ENV_REL).is_file():
            adapter_files.append(_CURSOR_ENV_REL)
        if provider == "copilot" and (root / _COPILOT_WF_REL).is_file():
            adapter_files.append(_COPILOT_WF_REL)
        if provider == "openhands" and (root / _OPENHANDS_SETUP_REL).is_file():
            adapter_files.append(_OPENHANDS_SETUP_REL)
        providers_status[provider] = {
            "rule_path": rule_rel,
            "rule_marker_state": rule_state,
            "adapter_files": adapter_files,
            "configured": rule_state == "valid" or bool(adapter_files),
        }

    repo_mcp_configs = [
        rel
        for rel in (_CLAUDE_MCP_REL, _CURSOR_MCP_REL, _CODEX_TOML_REL)
        if (root / rel).is_file()
    ]

    result: dict[str, Any] = {
        "ok": True,
        "repo_root": str(root),
        "setup_command": setup_cmd,
        "uses_vendored_setup": uses_vendored,
        "mode_a_ready": bool(repo_setup_present),
        "mode_b_default": "runtime_home_0600",
        "repo_mcp_configs": repo_mcp_configs,
        "providers": providers_status,
        "configured_providers": [p for p, info in providers_status.items() if info["configured"]],
    }
    if include_stale:
        result["cloud_branches"] = _inspect_stale_cloud_branches(root)
        try:
            import cns_remote_leases as _cns_rl_st  # noqa: PLC0415

            _exp_fn = getattr(_cns_rl_st, "list_expired_remote_leases", None)
            if callable(_exp_fn):
                result["expired_remote_leases"] = _exp_fn(root)
        except Exception:  # noqa: BLE001
            pass
    return result


def _scan_text_hygiene(rel_path: str, text: str, errors: list[str]) -> None:
    """Check a single cloud adapter file for raw tokens or local_private path leaks."""
    for finding in cns_secret_patterns.scan_secrets(text):
        label = finding.get("label") or finding.get("kind") or "secret"
        preview = finding.get("match_preview_redacted") or "***"
        errors.append(f"{rel_path}: secret pattern detected ({label}: {preview})")
    if _CNS_RAW_TOKEN_RE.search(text) or _EOS_RAW_TOKEN_RE.search(text):
        errors.append(f"{rel_path}: contains raw MCP bearer token")
    if _RAW_BEARER_RE.search(text):
        errors.append(f"{rel_path}: contains literal Authorization Bearer token (use env var placeholder)")
    for marker in _LOCAL_PRIVATE_MARKERS:
        # Allow policy documentation that says "Never commit .cns-local/"
        for line in text.splitlines():
            if marker not in line:
                continue
            low = line.lower()
            if "never commit" in low or "never write" in low or "must not" in low or "refuse" in low:
                continue
            errors.append(f"{rel_path}: references local_private/untracked path {marker!r}")
            break


def _verify_posix_shell_script(repo_root: Path, rel_path: str, text: str, errors: list[str], warnings: list[str]) -> None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "#!/bin/sh":
        errors.append(f"{rel_path}: must start with strict POSIX shebang '#!/bin/sh'")
    if "set -eu" not in text:
        warnings.append(f"{rel_path}: recommended 'set -eu' is missing")
    for label, pat in _BASHISM_PATTERNS:
        if pat.search(text):
            errors.append(f"{rel_path}: contains non-POSIX bashism ({label})")
    sh_bin = Path("/bin/sh")
    if sh_bin.is_file():
        try:
            proc = subprocess.run(
                [str(sh_bin), "-n", str(repo_root / rel_path)],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode != 0:
                errors.append(f"{rel_path}: POSIX sh -n syntax check failed: {proc.stderr.strip()}")
        except (OSError, subprocess.SubprocessError) as exc:
            warnings.append(f"{rel_path}: skipped sh -n check ({exc})")


def verify_cloud_config(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Read-only verification of generated cloud adapter scripts, workflows, and MCP configs."""
    root = _eff_root(repo_root)
    eff_viewer = _resolve_cloud_viewer(viewer)
    errors: list[str] = []
    warnings: list[str] = []
    checked_files: list[str] = []

    candidates = (
        _CLOUD_SETUP_REL,
        _VENDORED_SETUP_REL,
        _CURSOR_ENV_REL,
        _COPILOT_WF_REL,
        _OPENHANDS_SETUP_REL,
        _CLAUDE_MCP_REL,
        _CURSOR_MCP_REL,
        _CODEX_TOML_REL,
    )

    for rel in candidates:
        path = root / rel
        if not path.is_file():
            continue
        if path.is_symlink():
            errors.append(f"{rel}: symlink cloud adapter file is refused")
            continue
        text = _spi_read_text(path, repo_root=root, viewer=eff_viewer)
        if text is None:
            continue
        checked_files.append(rel)
        _scan_text_hygiene(rel, text, errors)

        if rel.endswith(".sh"):
            _verify_posix_shell_script(root, rel, text, errors, warnings)

        if rel == _COPILOT_WF_REL:
            if "copilot-setup-steps:" not in text:
                errors.append(f"{rel}: missing required job ID 'copilot-setup-steps'")
            if not re.search(r"(?m)^\s*contents:\s*read\b", text):
                errors.append(f"{rel}: must declare 'permissions: contents: read'")
            if "actions/checkout@v4" not in text or not re.search(r"(?m)^\s*fetch-depth:\s*0\b", text):
                errors.append(f"{rel}: must use actions/checkout@v4 with fetch-depth: 0")
            if "github.event." in text:
                errors.append(f"{rel}: must not interpolate untrusted github.event.* inline")

        if rel == _CURSOR_ENV_REL:
            try:
                parsed = json.loads(text)
                if not isinstance(parsed, dict) or not isinstance(parsed.get("install"), str):
                    errors.append(f"{rel}: must be a JSON object with string 'install' command")
            except ValueError as exc:
                errors.append(f"{rel}: invalid JSON ({exc})")

        if rel in (_CLAUDE_MCP_REL, _CURSOR_MCP_REL):
            try:
                parsed = json.loads(text)
                servers = parsed.get("mcpServers") if isinstance(parsed, dict) else None
                if isinstance(servers, dict) and "cns" in servers:
                    cns_cfg = servers["cns"]
                    if isinstance(cns_cfg, dict):
                        raw_url = cns_cfg.get("url") or cns_cfg.get("serverUrl") or ""
                        if raw_url and not str(raw_url).startswith("https://"):
                            errors.append(f"{rel}: remote MCP URL must use https:// (got {raw_url!r})")
            except ValueError as exc:
                errors.append(f"{rel}: invalid JSON ({exc})")

        if rel == _CODEX_TOML_REL:
            bvar_m = re.search(r'(?m)^\s*bearer_token_env_var\s*=\s*"([^"]*)"', text)
            if bvar_m:
                bvar = bvar_m.group(1)
                if bvar.startswith("$") or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", bvar):
                    errors.append(
                        f"{rel}: bearer_token_env_var must be a bare env var name without '$' (got {bvar!r})"
                    )
            if re.search(r'(?m)^\s*url\s*=\s*"http://', text):
                errors.append(f"{rel}: Codex remote MCP url must use https://")

    return {
        "ok": not errors,
        "repo_root": str(root),
        "checked_files": checked_files,
        "errors": errors,
        "warnings": warnings,
    }


__all__ = [
    "CLOUD_PROVIDERS",
    "CLOUD_WORKER_ALLOWLIST_TOOLS",
    "VALID_CLOUD_MODES",
    "CloudConfigError",
    "get_cloud_status",
    "init_cloud_adapters",
    "normalize_providers",
    "verify_cloud_config",
]
