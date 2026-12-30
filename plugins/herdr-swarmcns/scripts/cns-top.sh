#!/usr/bin/env sh
set -eu

case "$0" in
    */*) _script_parent="${0%/*}" ;;
    *) _script_parent="." ;;
esac
SCRIPT_DIR="$(CDPATH= cd -- "${_script_parent:-/}" && pwd)"
# shellcheck source=common.sh
. "$SCRIPT_DIR/common.sh"

CNS_CMD="$(cns_herdr_resolve_bin)"
REPO_DIR="$(cns_herdr_resolve_repo)"

cd -- "$REPO_DIR"
ABS_REPO_DIR="$(pwd)"
if [ -n "${OSC7577_TOKEN:-}" ]; then
    if _py_cmd="$(cns_herdr_resolve_python 2>/dev/null)"; then
        "$_py_cmd" "$SCRIPT_DIR/hc-cns-bridge.py" osc7577-emit --pid "$$" --cwd "$ABS_REPO_DIR" -- "$CNS_CMD" top "$@" || true
    fi
fi
exec "$CNS_CMD" top "$@"
