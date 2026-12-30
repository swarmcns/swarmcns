#!/usr/bin/env sh
# SPDX-License-Identifier: Apache-2.0
# POSIX wrapper around hc-cns-bridge.py spawn-worker.
set -eu

case "$0" in
    */*) _script_parent="${0%/*}" ;;
    *) _script_parent="." ;;
esac
SCRIPT_DIR="$(CDPATH= cd -- "${_script_parent:-/}" && pwd)"
# shellcheck source=common.sh
. "$SCRIPT_DIR/common.sh"

PY_CMD="$(cns_herdr_resolve_python)"
exec "$PY_CMD" "$SCRIPT_DIR/hc-cns-bridge.py" spawn-worker "$@"
