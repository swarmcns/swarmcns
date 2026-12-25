#!/bin/sh
# SwarmCNS universal POSIX cloud bootstrap script (Mode A air-gapped & Mode B runtime HTTP MCP).
# Strict POSIX sh: zero bashisms (no pipefail, [[, arrays, source, local).
# Zero repo-tracked secrets; runtime $HOME MCP configs are written with mode 0600 only.
set -eu

REPO_ROOT=$(pwd)
CNS_VENV_DIR=${CNS_VENV:-"$HOME/.cns-venv"}

is_thin_cli_repo() {
    for cfg in "$REPO_ROOT/cns/cns_repo_config.yaml" "$REPO_ROOT/eos/cns_repo_config.yaml" "$REPO_ROOT/eos/eos_repo_config.yaml"; do
        if [ -f "$cfg" ] && grep -Eq '^[[:space:]]*runtime:[[:space:]]*["'\'']?(cli|thin)["'\'']?[[:space:]]*(#.*)?$' "$cfg" 2>/dev/null; then
            return 0
        fi
    done
    return 1
}

detect_epic_py() {
    if [ "${CNS_TRUSTED_RUNTIME:-}" = "1" ] || is_thin_cli_repo; then
        return 1
    fi
    if [ -f "$REPO_ROOT/cns/epic.py" ]; then
        printf '%s\n' "$REPO_ROOT/cns/epic.py"
        return 0
    fi
    if [ -f "$REPO_ROOT/eos/epic.py" ]; then
        printf '%s\n' "$REPO_ROOT/eos/epic.py"
        return 0
    fi
    if [ -f "$REPO_ROOT/framework/epic.py" ]; then
        printf '%s\n' "$REPO_ROOT/framework/epic.py"
        return 0
    fi
    return 1
}

ensure_runtime() {
    if ! command -v python3 >/dev/null 2>&1; then
        printf '%s\n' "cns cloud setup: python3 is required" >&2
        exit 1
    fi

    # 1. Offline wheelhouse install into PEP-668-safe venv
    if [ -n "${CNS_WHEELHOUSE:-}" ] && [ -d "$CNS_WHEELHOUSE" ]; then
        if [ ! -x "$CNS_VENV_DIR/bin/python" ]; then
            python3 -m venv "$CNS_VENV_DIR"
        fi
        "$CNS_VENV_DIR/bin/pip" install --quiet --no-index --find-links "$CNS_WHEELHOUSE" swarmcns >/dev/null 2>&1 || true
        if [ -x "$CNS_VENV_DIR/bin/cns" ]; then
            printf '%s\n' "cns cloud setup: installed from offline wheelhouse into $CNS_VENV_DIR"
            return 0
        fi
    fi

    # 2. Existing venv binary
    if [ -x "$CNS_VENV_DIR/bin/cns" ]; then
        printf '%s\n' "cns cloud setup: using existing venv at $CNS_VENV_DIR"
        return 0
    fi

    # 3. Zero-install Mode A fallback using vendored epic.py + pure-stdlib cns_yaml_fallback
    if EPIC_PY=$(detect_epic_py); then
        if python3 "$EPIC_PY" --help >/dev/null 2>&1; then
            printf '%s\n' "cns cloud setup: zero-install Mode A ready via $EPIC_PY"
            return 0
        fi
    fi

    # 4. System cns binary if already on PATH
    if command -v cns >/dev/null 2>&1; then
        printf '%s\n' "cns cloud setup: using system cns on PATH"
        return 0
    fi

    printf '%s\n' "cns cloud setup: no wheelhouse, system cns, or vendored cns/epic.py found; install with 'pip install swarmcns' or run via 'uvx swarmcns --help' (no auto-install performed)"
    return 0
}

detect_provider() {
    if [ -n "${CNS_CLOUD_PROVIDER:-}" ]; then
        printf '%s\n' "$CNS_CLOUD_PROVIDER"
        return 0
    fi
    if [ -d "$HOME/.gemini/config" ] || [ -n "${ANTIGRAVITY_HOME:-}" ]; then
        printf '%s\n' "antigravity"
    elif [ -d "$HOME/.claude" ] || [ -n "${CLAUDE_CODE_REMOTE:-}" ]; then
        printf '%s\n' "claude"
    elif [ -d "$HOME/.codex" ] || [ -n "${CODEX_ENV_ID:-}" ]; then
        printf '%s\n' "codex"
    elif [ -d "$HOME/.cursor" ]; then
        printf '%s\n' "cursor"
    elif [ -d "$HOME/.devin" ]; then
        printf '%s\n' "devin"
    elif [ -d "$HOME/.openhands" ]; then
        printf '%s\n' "openhands"
    elif [ "${GITHUB_ACTIONS:-}" = "true" ]; then
        printf '%s\n' "copilot"
    else
        printf '%s\n' "generic"
    fi
}

validate_mcp_url() {
    case "$1" in
        https://*)
            return 0
            ;;
        http://127.0.0.1:*|http://127.0.0.1/*|http://localhost:*|http://localhost/*|http://host.docker.internal:*|http://host.docker.internal/*)
            return 0
            ;;
        *)
            printf '%s\n' "cns cloud setup: refusing non-HTTPS CNS_MCP_URL (only https:// or loopback http:// allowed)" >&2
            return 1
            ;;
    esac
}

register_home_mcp() {
    if [ -z "${CNS_MCP_URL:-}" ] || [ -z "${CNS_MCP_TOKEN:-}" ]; then
        return 0
    fi

    validate_mcp_url "$CNS_MCP_URL"
    PROVIDER=$(detect_provider)

    if [ "$PROVIDER" = "copilot" ]; then
        printf '%s\n' "cns cloud setup: Copilot MCP must be configured via GitHub Repo Settings using \$COPILOT_MCP_CNS_TOKEN"
        return 0
    fi

    # Write untracked $HOME MCP configuration strictly with 0600 permissions.
    # Token is read from environment inside Python; never passed on argv or printed.
    (
        umask 077
        CNS_CLOUD_RESOLVED_PROVIDER="$PROVIDER" python3 - <<'PYEOF'
import json
import os
from pathlib import Path

provider = os.environ.get("CNS_CLOUD_RESOLVED_PROVIDER", "generic").strip().lower()
mcp_url = os.environ["CNS_MCP_URL"].strip()
mcp_token = os.environ["CNS_MCP_TOKEN"].strip()
home = Path.home()

def write_0600(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(str(path), 0o600)
    except OSError:
        pass

def merge_json_server(path: Path, entry: dict) -> None:
    data = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            data = {}
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers
    servers["cns"] = entry
    write_0600(path, json.dumps(data, indent=2) + "\n")

inline_token = os.environ.get("CNS_MCP_INLINE_TOKEN", "").strip().lower() in ("1", "true", "yes")
auth_header = f"Bearer {mcp_token}" if inline_token else "Bearer ${CNS_MCP_TOKEN}"

if provider == "antigravity":
    merge_json_server(
        home / ".gemini" / "config" / "mcp_config.json",
        {"serverUrl": mcp_url, "headers": {"Authorization": auth_header}},
    )
elif provider == "claude":
    merge_json_server(
        home / ".claude" / "mcp.json",
        {"type": "http", "url": mcp_url, "headers": {"Authorization": "Bearer ${CNS_MCP_TOKEN}"}},
    )
elif provider == "codex":
    toml_path = home / ".codex" / "config.toml"
    existing = toml_path.read_text(encoding="utf-8") if toml_path.is_file() else ""
    start_m = "# cns:cloud:start"
    end_m = "# cns:cloud:end"
    escaped_url = mcp_url.replace("\\", "\\\\").replace('"', '\\"')
    block = (
        f"{start_m}\n"
        "[mcp_servers.cns]\n"
        f'url = "{escaped_url}"\n'
        'bearer_token_env_var = "CNS_MCP_TOKEN"\n'
        f"{end_m}\n"
    )
    if start_m in existing and end_m in existing:
        s_idx = existing.index(start_m)
        e_idx = existing.index(end_m) + len(end_m)
        updated = existing[:s_idx] + block.rstrip("\n") + existing[e_idx:]
    else:
        sep = "\n\n" if existing.strip() else ""
        updated = existing.rstrip() + sep + block
    write_0600(toml_path, updated)
elif provider == "cursor":
    merge_json_server(
        home / ".cursor" / "mcp.json",
        {"url": mcp_url, "headers": {"Authorization": "Bearer ${env:CNS_MCP_TOKEN}"}},
    )
elif provider == "devin":
    merge_json_server(
        home / ".devin" / "mcp.json",
        {"url": mcp_url, "headers": {"Authorization": auth_header}},
    )
elif provider == "openhands":
    merge_json_server(
        home / ".openhands" / "mcp.json",
        {"url": mcp_url, "headers": {"Authorization": auth_header}},
    )
else:
    merge_json_server(
        home / ".cns" / "mcp_cloud.json",
        {"type": "http", "url": mcp_url, "headers": {"Authorization": auth_header}},
    )
PYEOF
    )
    printf '%s\n' "cns cloud setup: registered Mode B $HOME MCP config for provider=$PROVIDER (0600)"
}

ensure_runtime
register_home_mcp
exit 0
