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
if [ "$#" -ge 1 ]; then
    exec "$CNS_CMD" worktree compare "$@"
fi
if [ -n "${CNS_RACE_ID:-}" ]; then
    exec "$CNS_CMD" worktree compare "$CNS_RACE_ID"
fi

printf 'No race ID provided; listing active worktrees.\n' >&2
printf 'Tip: pass a race ID (or set CNS_RACE_ID) to compare slots: cns-race-compare.sh <race_id>\n' >&2
exec "$CNS_CMD" worktree list
