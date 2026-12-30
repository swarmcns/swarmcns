#!/usr/bin/env sh
# SPDX-License-Identifier: Apache-2.0
# POSIX wrapper around hc-cns-bridge.py OSC 7577 resume protocol commands.
set -eu

case "$0" in
    */*) _script_parent="${0%/*}" ;;
    *) _script_parent="." ;;
esac
SCRIPT_DIR="$(CDPATH= cd -- "${_script_parent:-/}" && pwd)"
# shellcheck source=common.sh
. "$SCRIPT_DIR/common.sh"

PY_CMD="$(cns_herdr_resolve_python)"

mode="${1:-emit}"
if [ "$#" -ge 1 ]; then
    shift
fi

case "$mode" in
    emit|set)
        exec "$PY_CMD" "$SCRIPT_DIR/hc-cns-bridge.py" osc7577-emit "$@"
        ;;
    clear)
        exec "$PY_CMD" "$SCRIPT_DIR/hc-cns-bridge.py" osc7577-clear "$@"
        ;;
    verify)
        exec "$PY_CMD" "$SCRIPT_DIR/hc-cns-bridge.py" osc7577-verify "$@"
        ;;
    -h|--help|help)
        printf 'Usage: cns-osc7577.sh [emit|clear|verify] [bridge flags...] [-- argv...]\n'
        exit 0
        ;;
    *)
        printf 'Error: unknown mode "%s" (expected emit, clear, or verify).\n' "$mode" >&2
        exit 2
        ;;
esac
