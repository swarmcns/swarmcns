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

cns_herdr_resolve_hc() {
    if [ -n "${HC_BIN:-}" ]; then
        if [ -x "$HC_BIN" ]; then
            printf '%s\n' "$HC_BIN"
            return 0
        fi
        printf 'Error: HC_BIN is set to "%s", which is not executable.\n' "$HC_BIN" >&2
        return 127
    fi

    if command -v hc >/dev/null 2>&1; then
        command -v hc
        return 0
    fi

    printf "Error: herdr-core CLI ('hc') not found on PATH.\n" >&2
    return 127
}

cns_herdr_parent_terminal() {
    if [ -n "${HC_TERMINAL_ID:-}" ]; then
        printf '%s\n' "$HC_TERMINAL_ID"
        return 0
    fi
    return 1
}

cns_herdr_resolve_python() {
    if [ -n "${PYTHON_BIN:-}" ] && [ -x "$PYTHON_BIN" ]; then
        printf '%s\n' "$PYTHON_BIN"
        return 0
    fi
    if command -v python3 >/dev/null 2>&1; then
        command -v python3
        return 0
    fi
    printf "Error: python3 not found on PATH.\n" >&2
    return 127
}
