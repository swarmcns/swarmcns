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
exec "$CNS_CMD" board tail "$@"
