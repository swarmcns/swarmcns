#!/usr/bin/env sh
# Shared helpers for SwarmCNS for Herdr plugin scripts (Apache-2.0).
# Calls only the standard `cns` CLI; zero coupling to unstable Herdr internals.

cns_herdr_resolve_bin() {
    if [ -n "${CNS_BIN:-}" ]; then
        if [ -x "$CNS_BIN" ]; then
            printf '%s\n' "$CNS_BIN"
            return 0
        fi
        printf 'Error: CNS_BIN is set to "%s", which is not executable.\n' "$CNS_BIN" >&2
        printf 'Install SwarmCNS CLI with: python3 scripts/install_global.py\n' >&2
        return 127
    fi

    if command -v cns >/dev/null 2>&1; then
        command -v cns
        return 0
    fi

    if [ -n "${HOME:-}" ] && [ -x "$HOME/.cns/bin/cns" ]; then
        printf '%s\n' "$HOME/.cns/bin/cns"
        return 0
    fi

    printf "Error: SwarmCNS CLI ('cns') not found on PATH or at ~/.cns/bin/cns.\n" >&2
    printf 'Install it with: python3 scripts/install_global.py (docs: https://swarmcns.ai/docs/installation)\n' >&2
    return 127
}

cns_herdr_resolve_repo() {
    if [ -n "${CNS_REPO_ROOT:-}" ]; then
        printf '%s\n' "$CNS_REPO_ROOT"
    elif [ -n "${HERDR_WORKSPACE_PATH:-}" ]; then
        printf '%s\n' "$HERDR_WORKSPACE_PATH"
    else
        pwd
    fi
}
