#!/usr/bin/env sh
# SPDX-License-Identifier: Apache-2.0
# Zero-dependency POSIX installer for SwarmCNS Herdr v2 (herdr-app mod/layout + herdr-core templates).
set -eu

case "$0" in
    */*) _script_parent="${0%/*}" ;;
    *) _script_parent="." ;;
esac
SCRIPT_DIR="$(CDPATH= cd -- "${_script_parent:-/}" && pwd)"
BUNDLE_DIR="$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)"

APP_HOME="${HERDR_APP_HOME:-${HOME:-}/.config/herdr-app}"
CORE_HOME="${HERDR_CORE_HOME:-${HOME:-}/.config/herdr-core}"
DRY_RUN=0
CHECK_MODE=0
UPGRADE=0
SKIP_TEMPLATES=0

usage() {
    cat <<'EOF'
Usage: install-herdr-v2.sh [options]

Install SwarmCNS native Herdr v2 assets non-destructively:
  - mods/swarmcns/              -> <app-home>/mods/swarmcns/
  - layouts/swarmcns.json       -> <app-home>/layouts/swarmcns.json
  - templates/cns-*.md          -> <core-home>/templates/
  - scripts/hc-cns-bridge.py    -> <core-home>/scripts/hc-cns-bridge.py (0755)

Options:
  --app-home <dir>    Override herdr-app config dir (default: ~/.config/herdr-app)
  --core-home <dir>   Override herdr-core config dir (default: ~/.config/herdr-core)
  --dry-run           Print planned actions without modifying disk
  --check             Verify installed files match bundled source byte-for-byte
  --upgrade           Allow overwriting existing destination files
  --skip-templates    Skip installing herdr-core agent templates
  -h, --help          Show this help text
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --app-home)
            if [ "$#" -lt 2 ]; then
                printf 'Error: --app-home requires a directory argument.\n' >&2
                exit 2
            fi
            APP_HOME="$2"
            shift 2
            ;;
        --core-home)
            if [ "$#" -lt 2 ]; then
                printf 'Error: --core-home requires a directory argument.\n' >&2
                exit 2
            fi
            CORE_HOME="$2"
            shift 2
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --check)
            CHECK_MODE=1
            shift
            ;;
        --upgrade)
            UPGRADE=1
            shift
            ;;
        --skip-templates)
            SKIP_TEMPLATES=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            printf 'Error: unknown option "%s".\n' "$1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [ -z "$APP_HOME" ]; then
    printf 'Error: could not resolve herdr-app home directory (pass --app-home).\n' >&2
    exit 2
fi
if [ "$SKIP_TEMPLATES" -eq 0 ] && [ -z "$CORE_HOME" ]; then
    printf 'Error: could not resolve herdr-core home directory (pass --core-home or --skip-templates).\n' >&2
    exit 2
fi

SRC_MOD_DIR="$BUNDLE_DIR/mods/swarmcns"
SRC_LAYOUT="$BUNDLE_DIR/layouts/swarmcns.json"
SRC_TEMPLATES_DIR="$BUNDLE_DIR/templates"
SRC_BRIDGE="$BUNDLE_DIR/scripts/hc-cns-bridge.py"

if [ ! -d "$SRC_MOD_DIR" ]; then
    printf 'Error: missing bundled mod directory: %s\n' "$SRC_MOD_DIR" >&2
    exit 1
fi
if [ ! -f "$SRC_LAYOUT" ]; then
    printf 'Error: missing bundled layout file: %s\n' "$SRC_LAYOUT" >&2
    exit 1
fi
if [ "$SKIP_TEMPLATES" -eq 0 ]; then
    for tpl in cns-worker.md cns-verifier.md; do
        if [ ! -f "$SRC_TEMPLATES_DIR/$tpl" ]; then
            printf 'Error: missing bundled template: %s/%s\n' "$SRC_TEMPLATES_DIR" "$tpl" >&2
            exit 1
        fi
    done
    if [ ! -f "$SRC_BRIDGE" ]; then
        printf 'Error: missing bundled bridge script: %s\n' "$SRC_BRIDGE" >&2
        exit 1
    fi
fi

CONFLICTS=0
DRIFT=0
MISSING=0
COPIED=0
CHECKED=0

record_pair() {
    src="$1"
    dst="$2"
    mode="${3:-0644}"
    CHECKED=$((CHECKED + 1))

    if [ "$CHECK_MODE" -eq 1 ]; then
        if [ -L "$dst" ]; then
            printf 'SYMLINK: %s\n' "$dst"
            DRIFT=$((DRIFT + 1))
        elif [ ! -f "$dst" ]; then
            printf 'MISSING: %s\n' "$dst"
            MISSING=$((MISSING + 1))
        elif ! cmp -s "$src" "$dst"; then
            printf 'DRIFT: %s\n' "$dst"
            DRIFT=$((DRIFT + 1))
        elif [ "$mode" = "0755" ] && [ ! -x "$dst" ]; then
            printf 'MODE_DRIFT: %s (expected executable)\n' "$dst"
            DRIFT=$((DRIFT + 1))
        else
            printf 'OK: %s\n' "$dst"
        fi
        return 0
    fi

    if [ -e "$dst" ] || [ -L "$dst" ]; then
        if [ "$UPGRADE" -ne 1 ]; then
            printf 'CONFLICT: %s already exists (re-run with --upgrade to overwrite)\n' "$dst" >&2
            CONFLICTS=$((CONFLICTS + 1))
            return 0
        fi
    fi

    if [ "$DRY_RUN" -eq 1 ]; then
        printf 'DRY-RUN: copy %s -> %s (%s)\n' "$src" "$dst" "$mode"
        COPIED=$((COPIED + 1))
        return 0
    fi

    dst_dir="${dst%/*}"
    mkdir -p -- "$dst_dir"
    if [ -L "$dst" ]; then
        rm -f -- "$dst"
    fi
    cp -- "$src" "$dst"
    chmod "$mode" "$dst"
    printf 'INSTALLED: %s\n' "$dst"
    COPIED=$((COPIED + 1))
}

# Enumerate mod files deterministically.
mod_list="$(find "$SRC_MOD_DIR" -type f | LC_ALL=C sort)"

# Phase 1: check conflicts before writing when --upgrade is not set.
if [ "$CHECK_MODE" -eq 0 ] && [ "$DRY_RUN" -eq 0 ] && [ "$UPGRADE" -ne 1 ]; then
    OLD_IFS="$IFS"
    IFS='
'
    for src in $mod_list; do
        rel="${src#"$SRC_MOD_DIR"/}"
        dst="$APP_HOME/mods/swarmcns/$rel"
        if [ -e "$dst" ] || [ -L "$dst" ]; then
            printf 'CONFLICT: %s already exists (re-run with --upgrade to overwrite)\n' "$dst" >&2
            CONFLICTS=$((CONFLICTS + 1))
        fi
    done
    IFS="$OLD_IFS"

    dst_layout="$APP_HOME/layouts/swarmcns.json"
    if [ -e "$dst_layout" ] || [ -L "$dst_layout" ]; then
        printf 'CONFLICT: %s already exists (re-run with --upgrade to overwrite)\n' "$dst_layout" >&2
        CONFLICTS=$((CONFLICTS + 1))
    fi

    if [ "$SKIP_TEMPLATES" -eq 0 ]; then
        for tpl in cns-worker.md cns-verifier.md; do
            dst_tpl="$CORE_HOME/templates/$tpl"
            if [ -e "$dst_tpl" ] || [ -L "$dst_tpl" ]; then
                printf 'CONFLICT: %s already exists (re-run with --upgrade to overwrite)\n' "$dst_tpl" >&2
                CONFLICTS=$((CONFLICTS + 1))
            fi
        done
        dst_bridge="$CORE_HOME/scripts/hc-cns-bridge.py"
        if [ -e "$dst_bridge" ] || [ -L "$dst_bridge" ]; then
            printf 'CONFLICT: %s already exists (re-run with --upgrade to overwrite)\n' "$dst_bridge" >&2
            CONFLICTS=$((CONFLICTS + 1))
        fi
    fi

    if [ "$CONFLICTS" -gt 0 ]; then
        printf 'Refusing to overwrite %d existing file(s) without --upgrade.\n' "$CONFLICTS" >&2
        exit 1
    fi
fi

# Phase 2: apply or verify all files.
OLD_IFS="$IFS"
IFS='
'
for src in $mod_list; do
    rel="${src#"$SRC_MOD_DIR"/}"
    record_pair "$src" "$APP_HOME/mods/swarmcns/$rel"
done
IFS="$OLD_IFS"

record_pair "$SRC_LAYOUT" "$APP_HOME/layouts/swarmcns.json"

if [ "$SKIP_TEMPLATES" -eq 0 ]; then
    for tpl in cns-worker.md cns-verifier.md; do
        record_pair "$SRC_TEMPLATES_DIR/$tpl" "$CORE_HOME/templates/$tpl" 0644
    done
    record_pair "$SRC_BRIDGE" "$CORE_HOME/scripts/hc-cns-bridge.py" 0755
fi

if [ "$CHECK_MODE" -eq 1 ]; then
    if [ "$MISSING" -gt 0 ] || [ "$DRIFT" -gt 0 ]; then
        printf 'Check failed: %d missing, %d drifted (of %d checked).\n' "$MISSING" "$DRIFT" "$CHECKED" >&2
        exit 1
    fi
    printf 'Check passed: %d file(s) match bundled source.\n' "$CHECKED"
    exit 0
fi

if [ "$DRY_RUN" -eq 1 ]; then
    if [ "$CONFLICTS" -gt 0 ]; then
        printf 'Dry-run detected %d existing file conflict(s) (pass --upgrade to overwrite).\n' "$CONFLICTS" >&2
        exit 1
    fi
    printf 'Dry-run complete: %d file(s) would be installed.\n' "$COPIED"
    exit 0
fi

printf 'Install complete: %d file(s) written.\n' "$COPIED"
