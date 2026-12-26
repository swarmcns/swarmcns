"""EOS Site generator (static HTML build) and strict-loopback live server.

Builds a self-contained, zero-CDN HTML/CSS/JS dashboard from ``streams.collect_repo_snapshot()``
using crash-safe atomic writes, or serves the same dashboard live over ``127.0.0.1``.

By default ``site serve`` is strictly **read-only** (``405`` on mutating routes).
Passing ``--writable`` opts into a CSRF-protected local human control plane (priority
reordering, holds, answering awaiting questions, Owner Inbox directives, follow-on cards,
standing-stream quick-capture, and guardrailed agentic chat) that ALWAYS refuses direct
edits on cards currently claimed by an active agent (HTTP ``409 card_claimed_by_agent``).
"""

from __future__ import annotations

import contextlib
import copy
import gzip
import hashlib
import hmac
import html
import http.server
import inspect
import json
import logging
import math
import os
import re
import secrets
import shlex
import shutil
import socketserver
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import yaml

from _atomic import atomic_write_json, atomic_write_text
import cns_version
from cns_version import CNS_VERSION
import cns_board
import cns_chat_store
import cns_config
import cns_control
import cns_privacy
import cns_proof
import cns_replay
import cns_secret_patterns
try:
    import cns_finops
except ImportError:  # pragma: no cover
    cns_finops = None  # type: ignore[assignment]
try:
    import cns_rewind
except ImportError:  # pragma: no cover
    cns_rewind = None  # type: ignore[assignment]
try:
    import cns_worktree
except ImportError:  # pragma: no cover
    cns_worktree = None  # type: ignore[assignment]
try:
    import cns_blueprints
except ImportError:  # pragma: no cover
    cns_blueprints = None  # type: ignore[assignment]
try:
    import cns_community
except ImportError:  # pragma: no cover
    cns_community = None  # type: ignore[assignment]
try:
    import cns_orchestrator
except ImportError:  # pragma: no cover
    cns_orchestrator = None  # type: ignore[assignment]
try:
    import cns_rules_lint
except ImportError:  # pragma: no cover
    cns_rules_lint = None  # type: ignore[assignment]
try:
    import cns_sentinel
except ImportError:  # pragma: no cover
    cns_sentinel = None  # type: ignore[assignment]
try:
    import cns_trust
except ImportError:  # pragma: no cover
    cns_trust = None  # type: ignore[assignment]
try:
    import cns_intake
except ImportError:  # pragma: no cover
    cns_intake = None  # type: ignore[assignment]
try:
    import cns_human_wait
except ImportError:  # pragma: no cover
    cns_human_wait = None  # type: ignore[assignment]
try:
    import cns_card_lifecycle
except ImportError:  # pragma: no cover
    cns_card_lifecycle = None  # type: ignore[assignment]
try:
    import cns_ambient
except ImportError:  # pragma: no cover
    cns_ambient = None  # type: ignore[assignment]
try:
    import cns_openapi
except ImportError:  # pragma: no cover
    cns_openapi = None  # type: ignore[assignment]
try:
    import cns_chain
except ImportError:  # pragma: no cover
    cns_chain = None  # type: ignore[assignment]
try:
    import cns_followon
except ImportError:  # pragma: no cover
    cns_followon = None  # type: ignore[assignment]
try:
    import cns_service
except ImportError:  # pragma: no cover
    cns_service = None  # type: ignore[assignment]
try:
    import cns_cloud
except ImportError:  # pragma: no cover
    cns_cloud = None  # type: ignore[assignment]
try:
    import cns_cloud_brief
except ImportError:  # pragma: no cover
    cns_cloud_brief = None  # type: ignore[assignment]
cns_mcp_http: Any = None


def _get_cns_mcp_http() -> Any:
    """Lazy import of ``cns_mcp_http`` to avoid circular import via ``cns_rewind -> cns_site -> cns_mcp_http -> cns_mcp -> cns_rewind``."""
    global cns_mcp_http
    if cns_mcp_http is None:
        try:
            import cns_mcp_http as _mod  # noqa: PLC0415

            cns_mcp_http = _mod
        except ImportError:  # pragma: no cover
            return None
    return cns_mcp_http
try:
    import cns_doctor
except ImportError:  # pragma: no cover
    cns_doctor = None  # type: ignore[assignment]
import streams

_CLOUD_TOKEN_METADATA_FIELDS: tuple[str, ...] = (
    "label",
    "profile",
    "fingerprint",
    "allowed_scopes",
    "created_at",
    "rotated_at",
    "revoked",
    "revoked_at",
    "revoked_reason",
    "ttl_seconds",
    "expires_at",
    "expired",
    "repo_matched",
    "bind_epic",
    "bind_card",
)
_CLOUD_MINT_CMD_TEMPLATE = (
    "cns mcp token create --profile cloud_worker --ttl 4h "
    "--scopes public --bind-epic <EPIC> --bind-card <CARD>"
)


def _sanitize_cloud_token_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return a strict metadata-only allowlisted cloud_worker token row (zero secrets or SHA-256)."""
    clean: dict[str, Any] = {}
    for key in _CLOUD_TOKEN_METADATA_FIELDS:
        val = row.get(key)
        if key == "allowed_scopes":
            clean[key] = [str(s) for s in val] if isinstance(val, (list, tuple)) else []
        elif key in ("revoked", "expired", "repo_matched"):
            clean[key] = bool(val)
        elif key in ("label", "profile", "fingerprint"):
            clean[key] = str(val or "")
        else:
            clean[key] = val
    return clean


def _list_cloud_worker_token_rows(repo_root: Path) -> tuple[bool, list[dict[str, Any]], str | None]:
    """Return ``(store_valid, metadata_only_cloud_worker_rows, error_reason)``."""
    mcp_http_mod = _get_cns_mcp_http()
    if mcp_http_mod is None:
        return False, [], "mcp_http_module_unavailable"
    try:
        listing = mcp_http_mod.list_mcp_http_tokens(repo_root)
    except Exception as exc:  # noqa: BLE001
        return False, [], f"token_list_error: {cns_secret_patterns.redact_secrets(str(exc))}"
    raw_tokens = listing.get("tokens") if isinstance(listing, Mapping) else []
    rows = [
        _sanitize_cloud_token_row(rec)
        for rec in (raw_tokens or [])
        if isinstance(rec, Mapping) and str(rec.get("profile") or "") == "cloud_worker"
    ]
    reason = str(listing.get("reason") or "") or None if isinstance(listing, Mapping) else None
    return bool(listing.get("token_store_valid", False)) if isinstance(listing, Mapping) else False, rows, reason


def _token_row_visible_to_viewer(row: Mapping[str, Any], viewer: Any) -> bool:
    """Return True iff every scope on a cloud_worker token row is visible to ``viewer``."""
    if viewer is None:
        return True
    visible = getattr(viewer, "visible", None)
    if not visible or not isinstance(visible, (set, frozenset, list, tuple)):
        return False
    visible_set = {str(s).strip().lower() for s in visible if str(s).strip()}
    if not visible_set:
        return False
    scopes = row.get("allowed_scopes")
    if not isinstance(scopes, (list, tuple)) or not scopes:
        return "public" in visible_set
    return all(str(s).strip().lower() in visible_set for s in scopes)


def _collect_cloud_status_payload(
    repo_root: Path,
    *,
    repo_id: str,
    viewer: Any = None,
) -> dict[str, Any]:
    """Build metadata-only ``GET /api/cloud/status`` response payload."""
    cloud_info: dict[str, Any]
    if cns_cloud is None:
        cloud_info = {
            "ok": False,
            "error": "cloud_module_unavailable",
            "setup_command": "",
            "uses_vendored_setup": False,
            "mode_a_ready": False,
            "mode_b_default": "runtime_home_0600",
            "repo_mcp_configs": [],
            "providers": {},
            "configured_providers": [],
        }
    else:
        try:
            raw_status = cns_cloud.get_cloud_status(repo_root)
            cloud_info = {
                "ok": bool(raw_status.get("ok", True)),
                "setup_command": str(raw_status.get("setup_command") or ""),
                "uses_vendored_setup": bool(raw_status.get("uses_vendored_setup", False)),
                "mode_a_ready": bool(raw_status.get("mode_a_ready", False)),
                "mode_b_default": str(raw_status.get("mode_b_default") or "runtime_home_0600"),
                "repo_mcp_configs": [str(p) for p in (raw_status.get("repo_mcp_configs") or [])],
                "providers": dict(raw_status.get("providers") or {}),
                "configured_providers": [str(p) for p in (raw_status.get("configured_providers") or [])],
            }
        except Exception as exc:  # noqa: BLE001
            cloud_info = {
                "ok": False,
                "error": cns_secret_patterns.redact_secrets(str(exc)),
                "setup_command": "",
                "uses_vendored_setup": False,
                "mode_a_ready": False,
                "mode_b_default": "runtime_home_0600",
                "repo_mcp_configs": [],
                "providers": {},
                "configured_providers": [],
            }

    doc24_summary: dict[str, Any] = {
        "available": False,
        "status": "unavailable",
        "files_scanned": 0,
        "flagged_files": 0,
        "paths_checked": 0,
        "findings": [],
    }
    if cns_doctor is not None:
        scan_fn = getattr(cns_doctor, "_scan_cloud_mcp_configs_doc24", None)
        if callable(scan_fn):
            try:
                raw_findings, raw_meta = scan_fn(repo_root, include_global=False)
                safe_findings = [
                    {
                        "code": str(f.get("code") or "DOC-24"),
                        "severity": str(f.get("severity") or "warning"),
                        "path": str(f.get("path") or ""),
                        "summary": cns_secret_patterns.redact_secrets(str(f.get("summary") or "")),
                    }
                    for f in (raw_findings or [])
                    if isinstance(f, Mapping)
                ]
                flagged = int((raw_meta or {}).get("flagged_files", len(safe_findings)))
                doc24_summary = {
                    "available": True,
                    "status": "clean" if flagged == 0 else "issues",
                    "files_scanned": int((raw_meta or {}).get("files_scanned", 0)),
                    "flagged_files": flagged,
                    "paths_checked": int((raw_meta or {}).get("paths_checked", 0)),
                    "findings": safe_findings,
                }
            except Exception as exc:  # noqa: BLE001
                doc24_summary = {
                    "available": False,
                    "status": "error",
                    "error": cns_secret_patterns.redact_secrets(str(exc)),
                    "files_scanned": 0,
                    "flagged_files": 0,
                    "paths_checked": 0,
                    "findings": [],
                }

    store_valid, all_token_rows, token_reason = _list_cloud_worker_token_rows(repo_root)
    token_rows = [r for r in all_token_rows if _token_row_visible_to_viewer(r, viewer)]
    active_count = sum(1 for r in token_rows if not r["revoked"] and not r["expired"])
    revoked_count = sum(1 for r in token_rows if r["revoked"])
    expired_count = sum(1 for r in token_rows if r["expired"] and not r["revoked"])

    return {
        "ok": True,
        "repo_id": repo_id,
        "setup_command": cloud_info["setup_command"],
        "uses_vendored_setup": cloud_info["uses_vendored_setup"],
        "mode_a_ready": cloud_info["mode_a_ready"],
        "mode_b_default": cloud_info["mode_b_default"],
        "mode_b_ready": bool(_get_cns_mcp_http() is not None and (active_count > 0 or bool(cloud_info["repo_mcp_configs"]))),
        "repo_mcp_configs": cloud_info["repo_mcp_configs"],
        "providers": cloud_info["providers"],
        "configured_providers": cloud_info["configured_providers"],
        "doc24": doc24_summary,
        "tokens": token_rows,
        "token_store_valid": store_valid,
        "token_store_reason": token_reason,
        "token_counts": {
            "total": len(token_rows),
            "active": active_count,
            "expired": expired_count,
            "revoked": revoked_count,
        },
        "mint_command_template": _CLOUD_MINT_CMD_TEMPLATE,
    }


def _load_eos_recall() -> Any | None:
    try:
        import cns_recall as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_eos_triggers() -> Any | None:
    try:
        import cns_triggers as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_eos_bakeoff() -> Any | None:
    try:
        import cns_bakeoff as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_eos_device() -> Any | None:
    try:
        import cns_device as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_eos_reflex() -> Any | None:
    try:
        import cns_reflex as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_eos_skills() -> Any | None:
    try:
        import cns_skills as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_eos_autopilot_kernel() -> Any | None:
    try:
        import cns_autopilot_kernel as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_eos_mandates() -> Any | None:
    try:
        import cns_mandates as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_eos_llm_router() -> Any | None:
    try:
        import cns_llm_router as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_cns_routing() -> Any | None:
    try:
        import cns_routing as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_cns_gc() -> Any | None:
    try:
        import cns_gc as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_cns_extensions() -> Any | None:
    try:
        import cns_extensions as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_cns_backlog() -> Any | None:
    try:
        import cns_backlog as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _load_cns_upstream() -> Any | None:
    try:
        import cns_upstream as _mod
        return _mod
    except ImportError:  # pragma: no cover
        return None


def _compute_governance_runtime_flags(
    repo_root: Path | str | None,
    *,
    snapshot: dict[str, Any] | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Compute zero-tax runtime gating flags: autopilot_enabled, governance_configured, pending_human_decisions."""
    autopilot_enabled = False
    governance_configured = False
    pending_human_decisions = 0

    if isinstance(snapshot, dict):
        mods = snapshot.get("modules") if isinstance(snapshot.get("modules"), dict) else {}
        ap_mod = mods.get("autopilot") if isinstance(mods.get("autopilot"), dict) else {}
        if ap_mod.get("enabled"):
            autopilot_enabled = True

    if repo_root:
        try:
            resolved_root = Path(repo_root).expanduser().resolve()
        except OSError:
            resolved_root = None
        if resolved_root is not None and resolved_root.is_dir():
            try:
                cfg = cns_config.load_repo_config(path=config_path, repo_root=resolved_root)
                ap_v1 = cns_config.load_autopilot_config(cfg)
                ap_v2 = cns_config.load_autopilot_v2_config(cfg)
                if ap_v1.get("enabled") or ap_v2.get("enabled"):
                    autopilot_enabled = True
            except Exception:  # noqa: BLE001
                pass
            mand_mod = _load_eos_mandates()
            if mand_mod is not None:
                try:
                    governance_configured = bool(mand_mod.is_governance_configured(resolved_root))
                except Exception:  # noqa: BLE001
                    governance_configured = False
                try:
                    decs = mand_mod.list_decisions(resolved_root)
                    pending_human_decisions = sum(
                        1
                        for d in (decs or [])
                        if isinstance(d, dict) and str(d.get("status") or "").strip().lower() in ("pending", "open")
                    )
                except Exception:  # noqa: BLE001
                    pending_human_decisions = 0

    return {
        "autopilot_enabled": bool(autopilot_enabled),
        "governance_configured": bool(governance_configured),
        "pending_human_decisions": int(pending_human_decisions),
    }

class LocalActorError(Exception):
    """Raised when a POST body's actor handle mismatches local_handle in multi_user mode."""


_DOC_FORBIDDEN_DIRS = frozenset({
    ".git",
    ".cns-local",
    ".cns-board",
    ".cns-chat",
    ".cns-site",
    ".eos-local",
    ".eos-board",
    ".eos-chat",
    ".eos-site",
    ".private-provenance",
})


def _has_symlink_component(path: Path, *, stop_at: Path) -> bool:
    """Return True if ``path`` or any ancestor below ``stop_at`` is a symlink."""
    cur = path
    while True:
        try:
            if cur.is_symlink():
                return True
        except OSError:
            return True
        if cur == stop_at or cur.parent == cur:
            break
        cur = cur.parent
    return False


def _is_forbidden_doc_path(rel_parts: tuple[str, ...], *, allow_private_stream_md: bool = False) -> bool:
    if not rel_parts:
        return True
    for idx, part in enumerate(rel_parts):
        low = part.lower()
        if part in (".cns-local", ".eos-local"):
            # Only allow reading Markdown docs inside local private streams (`.cns-local/streams/.../*.md`,
            # `.eos-local/streams/.../*.md`, or `private/.../*.md`) when exclude_private is False; always forbid identity.json,
            # webhooks.yaml, privacy_policy.yaml, reclaim-diffs/, etc.
            if (
                allow_private_stream_md
                and idx == 0
                and len(rel_parts) >= 3
                and rel_parts[1] in ("streams", "private")
                and rel_parts[-1].lower().endswith(".md")
            ):
                continue
            return True
        if part in _DOC_FORBIDDEN_DIRS or part == "reclaim-diffs":
            return True
        if (
            low == ".env"
            or low.startswith(".env.")
            or low in ("cns_local_streams.yaml", "privacy_policy.yaml", "webhooks.yaml", "identity.json")
            or low.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"))
        ):
            return True
    return False


def _is_private_visibility_card_file(path: Path, *, include_repo_private: bool = False) -> bool:
    """Fail-closed check returning True if a Markdown file declares private visibility or fails to read/parse."""
    try:
        if path.is_symlink():
            return True
        if path.suffix.lower() not in (".md", ".markdown") or not path.is_file():
            return False
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(65536)
    except OSError:
        return True
    if not head.startswith("---"):
        return False
    lines = head.splitlines()
    if not lines or lines[0].strip() != "---":
        return True
    fm_lines: list[str] = []
    closed = False
    for ln in lines[1:]:
        if ln.strip() in ("---", "..."):
            closed = True
            break
        fm_lines.append(ln)
    if not closed:
        return True
    try:
        parsed = cns_config.yaml_safe_load("\n".join(fm_lines)) or {}
    except Exception:  # noqa: BLE001 — fail closed on malformed frontmatter
        return True
    if not isinstance(parsed, dict):
        return True
    if (
        _meta_flag_truthy(parsed.get("private"))
        or _meta_flag_truthy(parsed.get("is_private"))
        or _meta_flag_truthy(parsed.get("local_private"))
    ):
        return True
    raw_scope = parsed.get("scope_id")
    if raw_scope is not None and str(raw_scope).strip():
        sc_raw = str(raw_scope).strip()
        norm_scope = (
            _SCOPE_CONFLICT
            if sc_raw == _SCOPE_CONFLICT
            else streams._storage_spi().normalize_scope_id(sc_raw.lower())
        )
        if norm_scope != "public" and (include_repo_private or norm_scope != "repo_private"):
            return True
    raw_vis = parsed.get("visibility")
    if raw_vis is None or (isinstance(raw_vis, str) and not raw_vis.strip()):
        return False
    try:
        return cns_privacy.is_private_visibility(raw_vis, include_repo_private=include_repo_private)
    except ValueError:
        return True


def _extract_host_port(host_header: str) -> int | None:
    raw = str(host_header or "").strip()
    if not raw:
        return None
    try:
        parsed = urllib.parse.urlsplit(f"http://{raw}")
        return parsed.port
    except ValueError:
        return None

ASSETS_DIR = Path(__file__).resolve().parent / "site_assets"
I18N_DIR = ASSETS_DIR / "i18n"
CNS_VERSION_PATH = Path(__file__).resolve().parent / "cns_version.py"
APP_JS_PATH = ASSETS_DIR / "app.js"
UPSTREAM_LATEST_RELEASE_URL = "https://api.github.com/repos/swarmcns/swarmcns/releases/latest"
UPSTREAM_UPDATE_CACHE_TTL_SECONDS = 86400
_EOS_VERSION_RE = re.compile(r'CNS_VERSION\s*=\s*["\']([^"\']+)["\']')
_HIST_ANY_TS_LINE_RE = re.compile(
    r"^\s*[-*]\s+(\d{4}-\d{2}-\d{2}(?:[T\s]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:\s*(?:ET|EST|EDT|UTC|GMT|Z|[+-]\d{2}:?\d{2}))?)?)\s*(?:—|--|-|:)\s*(.+?)\s*$",
    re.IGNORECASE,
)
_HISTORY_EXEC_START_RE = re.compile(
    r"(?:\bclaimed\b|\bre-?claimed\b|\bstarted\b|\bresumed\b|(?:→|->)\s*in_progress\b)",
    re.IGNORECASE,
)
_HISTORY_EXEC_DONE_RE = re.compile(
    r"(?:(?:→|->)\s*(?:done|moved|dropped)\b|\b(?:completed|verified|marked\s+done)\b)",
    re.IGNORECASE,
)
_NONE_AGENT_TOKENS = frozenset({"", "none", "null", "unassigned", "~"})
_HISTORY_AGENT_RES = (
    re.compile(r";\s*agent\s+\S+\s+replaced\s+by\s+([A-Za-z0-9_@.-]+)", re.IGNORECASE),
    re.compile(r";\s*agent\s+([A-Za-z0-9_@.-]+)\s+assigned\b", re.IGNORECASE),
    re.compile(r";\s*cleared\s+agent\s+(?!\()([A-Za-z0-9_@.-]+)", re.IGNORECASE),
    re.compile(r"\b(?:claimed|completed|released|reclaimed)\s+by\s+([A-Za-z0-9_@.-]+)", re.IGNORECASE),
    re.compile(r"\[rewound\s+by\s+([A-Za-z0-9_@.-]+)\]", re.IGNORECASE),
    re.compile(r"\breleased\b[^()\n]*\(([A-Za-z0-9_@.-]+)\)", re.IGNORECASE),
)
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
CONTENT_SECURITY_POLICY = (
    "default-src 'self' 'unsafe-inline' data: blob:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'"
)
MAX_POST_BYTES = 256 * 1024
GZIP_MIN_BYTES = 65536


def _read_disk_eos_version(version_file: Path | None = None) -> str:
    """Read ``CNS_VERSION`` directly from disk without module caching (<1ms, zero network)."""
    target = version_file if version_file is not None else CNS_VERSION_PATH
    try:
        raw = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return CNS_VERSION
    m = _EOS_VERSION_RE.search(raw)
    return m.group(1).strip() if m else CNS_VERSION


def _compute_assets_sig(
    version_file: Path | None = None,
    app_js_file: Path | None = None,
) -> tuple[tuple[int, int], tuple[int, int]]:
    """Return fast ``(mtime_ns, size)`` signatures for ``cns_version.py`` and ``app.js``."""
    v_path = version_file if version_file is not None else CNS_VERSION_PATH
    a_path = app_js_file if app_js_file is not None else APP_JS_PATH
    sigs: list[tuple[int, int]] = []
    for p in (v_path, a_path):
        try:
            st = p.stat()
            sigs.append((int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            sigs.append((0, 0))
    return (sigs[0], sigs[1])


def _build_live_restart_command(ctx: "_RepoContext", *, port: int | None = None) -> str:
    """Build a copy-pasteable local restart command anchored to ``ctx.repo_root`` (live localhost only)."""
    repo_root = Path(ctx.repo_root).expanduser().resolve()
    try:
        rt_mode = cns_config.get_repo_runtime_mode(repo_root)
    except Exception:  # noqa: BLE001
        rt_mode = "none"
    if rt_mode == "cli":
        cli_cmd = "cns"
    elif (repo_root / "framework" / "epic.py").is_file():
        cli_cmd = "python3 framework/epic.py"
    elif (repo_root / "cns" / "epic.py").is_file():
        cli_cmd = "python3 cns/epic.py"
    elif (repo_root / "eos" / "epic.py").is_file():
        cli_cmd = "python3 eos/epic.py"
    else:
        cli_cmd = "cns"
    parts = [f"cd {shlex.quote(str(repo_root))} && {cli_cmd} site serve"]
    if bool(getattr(ctx, "requested_writable", False) or getattr(ctx, "writable", False)):
        parts.append("--writable")
    if bool(getattr(ctx, "exclude_private", False)):
        parts.append("--exclude-private")
    if isinstance(port, int) and port > 0:
        parts.append(f"--port {port}")
    return " ".join(parts)


def _compute_server_version_status(
    boot_version: str,
    boot_assets_sig: tuple[tuple[int, int], tuple[int, int]],
    *,
    version_file: Path | None = None,
    app_js_file: Path | None = None,
    restart_command: str | None = None,
) -> dict[str, Any]:
    """Compare live server boot version/assets against current files on disk (zero network)."""
    disk_version = _read_disk_eos_version(version_file)
    cur_sig = _compute_assets_sig(version_file, app_js_file)
    out: dict[str, Any] = {
        "boot_version": boot_version,
        "disk_version": disk_version,
        "server_restart_required": bool(disk_version and disk_version != boot_version),
        "assets_changed": bool(cur_sig != boot_assets_sig),
    }
    if restart_command:
        out["restart_command"] = restart_command
    return out


def _parse_semver_tuple(ver: str) -> tuple[int, ...]:
    raw = str(ver or "").strip().lstrip("vV")
    core = raw.split("-", 1)[0].split("+", 1)[0].strip()
    if not core:
        return ()
    parts: list[int] = []
    for seg in core.split("."):
        m = re.match(r"^(\d+)", seg.strip())
        if not m:
            break
        parts.append(int(m.group(1)))
    return tuple(parts)


def check_upstream_latest_release(
    repo_root: Path | str,
    *,
    force: bool = False,
    opener: Any = None,
    now_ts: float | None = None,
    current_version: str | None = None,
) -> dict[str, Any]:
    """Opt-in check against ``UPSTREAM_LATEST_RELEASE_URL`` with 24h local cache and offline fallback."""
    resolved_root = Path(repo_root).expanduser().resolve()
    cache_path = cns_config.resolve_repo_state_dir(resolved_root, ".cns-local", ".eos-local") / "update_check_cache.json"
    now = time.time() if now_ts is None else float(now_ts)
    cur_ver = str(current_version or _read_disk_eos_version() or CNS_VERSION).strip()

    if not force and cache_path.is_file() and not cache_path.is_symlink():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("ok") is True
                and isinstance(cached.get("checked_at_epoch"), (int, float))
                and (now - float(cached["checked_at_epoch"])) < UPSTREAM_UPDATE_CACHE_TTL_SECONDS
            ):
                latest_ver = str(cached.get("latest_version") or "").strip()
                upd = bool(latest_ver and _parse_semver_tuple(latest_ver) > _parse_semver_tuple(cur_ver))
                return {
                    **cached,
                    "current_version": cur_ver,
                    "update_available": upd,
                    "cached": True,
                }
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    req = urllib.request.Request(
        UPSTREAM_LATEST_RELEASE_URL,
        headers={
            "User-Agent": f"EOS/{cur_ver}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        open_fn = opener if opener is not None else urllib.request.urlopen
        with open_fn(req, timeout=5) as resp:
            raw_bytes = resp.read(512 * 1024)
        payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            raise ValueError("Invalid release response payload")
        tag_name = str(payload.get("tag_name") or payload.get("name") or "").strip()
        latest_ver = tag_name.lstrip("vV").strip()
        raw_html_url = str(payload.get("html_url") or "").strip()
        if raw_html_url.startswith("https://github.com/swarmcns/swarmcns/releases"):
            release_url = raw_html_url
        elif tag_name:
            release_url = f"https://github.com/swarmcns/swarmcns/releases/tag/{urllib.parse.quote(tag_name)}"
        else:
            release_url = "https://github.com/swarmcns/swarmcns/releases"
        upd = bool(latest_ver and _parse_semver_tuple(latest_ver) > _parse_semver_tuple(cur_ver))
        record = {
            "ok": True,
            "offline": False,
            "current_version": cur_ver,
            "latest_version": latest_ver,
            "tag_name": tag_name,
            "release_name": str(payload.get("name") or tag_name),
            "published_at": str(payload.get("published_at") or ""),
            "release_url": release_url,
            "update_available": upd,
            "checked_at_epoch": now,
            "checked_at": datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(cache_path, record, indent=2, ensure_ascii=False, mode=0o600)
        return {**record, "cached": False}
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
        return {
            "ok": False,
            "offline": True,
            "cached": False,
            "current_version": cur_ver,
            "latest_version": "",
            "tag_name": "",
            "release_url": "",
            "update_available": False,
            "error": str(exc)[:240],
        }


def is_allowed_loopback_host(host_header: str) -> bool:
    """Return True iff an HTTP ``Host`` header names a loopback host (with optional valid port)."""
    raw = str(host_header or "").strip()
    if not raw or any(ch.isspace() for ch in raw) or "@" in raw or "/" in raw:
        return False

    hostname: str
    port_str: str | None = None

    if raw.startswith("["):
        end_bracket = raw.find("]")
        if end_bracket == -1:
            return False
        hostname = raw[1:end_bracket]
        if hostname != "::1":
            return False
        rest = raw[end_bracket + 1 :]
        if rest:
            if not rest.startswith(":"):
                return False
            port_str = rest[1:]
            if not port_str:
                return False
    elif raw.lower() == "::1":
        hostname = "::1"
    else:
        if raw.count(":") > 1:
            return False
        if ":" in raw:
            hostname, port_str = raw.split(":", 1)
            if not port_str:
                return False
        else:
            hostname = raw

    if port_str is not None:
        if not port_str.isdigit():
            return False
        port = int(port_str)
        if port < 1 or port > 65535:
            return False

    return hostname.lower() in LOOPBACK_HOSTS


def is_allowed_loopback_origin(origin: str, *, expected_port: int | None = None) -> bool:
    """Return True iff an HTTP ``Origin`` header names a same-port loopback origin."""
    raw = str(origin or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    try:
        parsed_o = urllib.parse.urlsplit(raw)
    except ValueError:
        return False
    if parsed_o.scheme not in ("http", "https"):
        return False
    if parsed_o.username is not None or parsed_o.password is not None:
        return False
    hostname = (parsed_o.hostname or "").lower()
    if hostname not in LOOPBACK_HOSTS:
        return False
    if parsed_o.path not in ("", "/") or parsed_o.query or parsed_o.fragment:
        return False
    if expected_port is not None:
        origin_port = parsed_o.port or (443 if parsed_o.scheme == "https" else 80)
        if origin_port != expected_port:
            return False
    return True


def _safe_json_for_script(data: Any, *, compact: bool = False) -> str:
    """Serialize JSON safely for embedding inside an inline ``<script>`` tag."""
    raw = (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if compact
        else json.dumps(data, ensure_ascii=False)
    )
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _load_i18n_locales_meta() -> list[dict[str, str]]:
    """Load the allowlisted 14-locale metadata list from ``site_assets/i18n/locales.json``."""
    meta_path = (I18N_DIR / "locales.json").resolve()
    if not meta_path.is_relative_to(I18N_DIR.resolve()) or not meta_path.is_file():
        return []
    parsed = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(parsed, list):
        return []
    out: list[dict[str, str]] = []
    for item in parsed:
        if isinstance(item, dict) and isinstance(item.get("code"), str) and item["code"]:
            out.append({str(k): str(v) for k, v in item.items()})
    return out


def _allowed_i18n_locale_codes() -> tuple[str, ...]:
    """Return the exact allowlisted locale codes from ``locales.json``."""
    return tuple(item["code"] for item in _load_i18n_locales_meta())


def _resolve_i18n_catalog_path(locale_code: str) -> Path | None:
    """Strictly validate ``locale_code`` against the 14-locale allowlist and resolve its JSON path."""
    if not isinstance(locale_code, str) or not locale_code:
        return None
    if locale_code not in _allowed_i18n_locale_codes():
        return None
    base_dir = I18N_DIR.resolve()
    target = (base_dir / f"{locale_code}.json").resolve()
    if not target.is_relative_to(base_dir) or not target.is_file():
        return None
    return target


def _load_i18n_catalog_bytes(locale_code: str) -> tuple[bytes, str] | None:
    """Load raw UTF-8 JSON bytes and a stable ETag for an allowlisted locale catalog."""
    target = _resolve_i18n_catalog_path(locale_code)
    if target is None:
        return None
    raw_bytes = target.read_bytes()
    parsed = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(parsed, dict):
        return None
    etag = f'"{hashlib.sha256(raw_bytes).hexdigest()[:16]}"'
    return raw_bytes, etag


def _load_i18n_catalog(locale_code: str) -> dict[str, str] | None:
    """Load an allowlisted locale JSON catalog as a string-to-string mapping."""
    target = _resolve_i18n_catalog_path(locale_code)
    if target is None:
        return None
    parsed = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        return None
    return {str(k): str(v) for k, v in parsed.items()}


def _load_all_i18n_bundles(locales_meta: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    """Load all present allowlisted locale catalogs for offline single-file HTML builds."""
    bundles: dict[str, dict[str, str]] = {}
    for item in locales_meta:
        code = item.get("code")
        if not code:
            continue
        catalog = _load_i18n_catalog(code)
        if catalog is not None:
            bundles[code] = catalog
    return bundles


def _build_proof_confidence_report(
    cards: list[dict[str, Any]],
    cfg_raw: dict[str, Any],
) -> dict[str, Any]:
    """Build a synthetic PR Proof report dict from ``proof_readiness`` cards for ``compute_merge_confidence``."""
    req_cm = bool(cfg_raw.get("require_cross_model", False))
    req_signed = bool(cfg_raw.get("require_signed_commits", False))
    rep_cards: list[dict[str, Any]] = []
    any_blocked = False
    all_cm_distinct = True
    any_self_audit = False
    total_receipts = 0
    invalid_receipts = 0
    drifted_receipts = 0
    prot_escapes: list[str] = []

    for c in cards:
        issues = [str(x) for x in (c.get("issues") or [])]
        has_rec = bool(c.get("has_valid_receipt"))
        hash_ok = bool(c.get("hash_matches"))
        head_drifted = "head_drifted" in issues
        missing_ev = [iss for iss in issues if iss in ("missing_verify_receipt", "missing_evidence_file")]
        has_missing_rec = "missing_verify_receipt" in issues
        if "protected_path" in issues:
            prot_escapes.append(str(c.get("id") or "card"))
        if not bool(c.get("proof_ready")):
            any_blocked = True
        if not bool(c.get("cross_model_distinct")):
            all_cm_distinct = False
        if bool(c.get("same_model_self_audit")):
            any_self_audit = True
        if not has_missing_rec:
            total_receipts += 1
            if not (has_rec and hash_ok):
                invalid_receipts += 1
            if head_drifted:
                drifted_receipts += 1
        rep_cards.append({
            "id": c.get("id"),
            "status": c.get("status"),
            "complete": str(c.get("status") or "").strip().lower() in ("done", "moved"),
            "receipts_valid": has_rec and hash_ok,
            "head_drifted": head_drifted,
            "missing_evidence": missing_ev,
            "verify_receipts": [] if has_missing_rec else [{
                "valid": has_rec,
                "hash_matches": hash_ok,
                "head_drifted": head_drifted,
            }],
        })

    passed = (not any_blocked) and (not prot_escapes) and (not req_cm or all_cm_distinct)
    return {
        "verdict": "pass_verified" if passed else "fail_incomplete_cards",
        "overall_status": "pass_verified" if passed else "fail_incomplete_cards",
        "passed": passed,
        "require_cross_model": req_cm,
        "require_signed_commits": req_signed,
        "signed_commits": {"enabled": req_signed, "ok": True, "failed": []} if req_signed else {},
        "blast_radius": {
            "protected_escapes": prot_escapes,
            "protected_outside_owns": bool(prot_escapes),
            "unowned_non_protected": [str(c.get("id") or "card") for c in cards if "empty_owns_paths" in (c.get("issues") or [])],
        },
        "receipts": {
            "total": total_receipts,
            "invalid": invalid_receipts,
            "drifted": drifted_receipts,
            "mutated_in_pr": 0,
        },
        "cross_model": {
            "required": req_cm,
            "distinct": all_cm_distinct if cards else True,
            "same_model_self_audit": any_self_audit,
        },
        "cards": rep_cards,
    }


def _sanitize_merge_confidence(
    raw_mc: Any,
    repo_root: Path,
) -> dict[str, Any]:
    mc = dict(raw_mc) if isinstance(raw_mc, Mapping) else {}
    lvl = str(mc.get("level") or "LOW").strip().upper()
    if lvl not in ("HIGH", "MEDIUM", "LOW"):
        lvl = "LOW"
    summary_line = cns_proof.sanitize_public_text(str(mc.get("summary_line") or ""), repo_root=repo_root)
    primary_blocker = mc.get("primary_blocker")
    clean_blocker = (
        cns_proof.sanitize_public_text(str(primary_blocker), repo_root=repo_root)
        if primary_blocker
        else None
    )
    reasons = [
        cns_proof.sanitize_public_text(str(r), repo_root=repo_root)
        for r in (mc.get("reasons") or [])
        if str(r or "").strip()
    ]
    return {
        "level": lvl,
        "summary_line": summary_line,
        "primary_blocker": clean_blocker,
        "reasons": reasons,
    }


def _sanitize_proof_readiness_payload(
    raw: dict[str, Any],
    repo_root: Path,
    *,
    exclude_private: bool = False,
    allowed_card_uids: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """Sanitize a ``proof_readiness`` dict and strip private/out-of-scope cards."""
    raw_cards = raw.get("cards") if isinstance(raw.get("cards"), list) else []
    private_epics: set[str] = set()
    if exclude_private:
        try:
            private_epics.update(cns_control._find_configured_private_epic_names(repo_root))
        except Exception:  # noqa: BLE001
            pass

    cfg_raw = raw.get("config") if isinstance(raw.get("config"), dict) else {}

    cards_out: list[dict[str, Any]] = []
    _san_memo: dict[str, str] = {}

    def _san_pub(val: str) -> str:
        hit = _san_memo.get(val)
        if hit is None:
            hit = cns_proof.sanitize_public_text(val, repo_root=repo_root)
            _san_memo[val] = hit
        return hit

    allowed_card_ids: set[str] | None = (
        {u.split("/", 1)[1] if "/" in u else u for u in allowed_card_uids}
        if allowed_card_uids is not None
        else None
    )
    for row in raw_cards:
        if not isinstance(row, dict):
            continue
        raw_ep = str(row.get("epic") or "").strip()
        raw_id = str(row.get("id") or "").strip()
        row_uid = f"{raw_ep}/{raw_id}" if (raw_ep and raw_id) else str(row.get("uid") or "").strip()
        if allowed_card_uids is not None and row_uid not in allowed_card_uids:
            if not (
                not exclude_private
                and raw_ep == "[REDACTED PRIVATE EPIC]"
                and allowed_card_ids is not None
                and raw_id in allowed_card_ids
            ):
                continue
        is_priv = bool(row.get("is_private")) or (raw_ep in private_epics)
        if exclude_private and is_priv:
            continue
        cleaned_row = dict(row)
        cleaned_row["epic"] = _san_pub(str(row.get("epic") or ""))
        cleaned_row["id"] = _san_pub(str(row.get("id") or ""))
        cleaned_row["title"] = "[REDACTED PRIVATE CARD]" if is_priv else _san_pub(
            str(row.get("title") or "")
        )
        cleaned_row["issues"] = [
            _san_pub(str(iss))
            for iss in (row.get("issues") or [])
        ]
        raw_card_mc = row.get("merge_confidence")
        if isinstance(raw_card_mc, Mapping) and "level" in raw_card_mc and "summary_line" in raw_card_mc:
            cleaned_row["merge_confidence"] = _sanitize_merge_confidence(raw_card_mc, repo_root)
        else:
            card_rep = _build_proof_confidence_report([cleaned_row], cfg_raw)
            cleaned_row["merge_confidence"] = _sanitize_merge_confidence(
                cns_proof.compute_merge_confidence(card_rep), repo_root
            )
        cards_out.append(cleaned_row)

    done_cards = sum(1 for c in cards_out if c.get("status") == "done")
    ready_cards = sum(1 for c in cards_out if c.get("proof_ready"))
    blocked_cards = sum(1 for c in cards_out if not c.get("proof_ready"))
    missing_receipts = sum(1 for c in cards_out if "missing_verify_receipt" in (c.get("issues") or []))
    stale_or_invalid = sum(
        1 for c in cards_out
        if any(iss in (c.get("issues") or []) for iss in ("invalid_or_unhashed_receipt", "missing_evidence_file"))
    )
    cross_model_cards = sum(1 for c in cards_out if c.get("cross_model_distinct"))
    self_audit_cards = sum(1 for c in cards_out if c.get("same_model_self_audit"))

    raw_top_mc = raw.get("merge_confidence")
    if (
        isinstance(raw_top_mc, Mapping)
        and "level" in raw_top_mc
        and "summary_line" in raw_top_mc
        and not exclude_private
        and allowed_card_uids is None
    ):
        top_mc = _sanitize_merge_confidence(raw_top_mc, repo_root)
    else:
        top_rep = _build_proof_confidence_report(cards_out, cfg_raw)
        top_mc = _sanitize_merge_confidence(cns_proof.compute_merge_confidence(top_rep), repo_root)

    out: dict[str, Any] = {
        "total_cards": len(cards_out),
        "done_cards": done_cards,
        "ready_cards": ready_cards,
        "blocked_cards": blocked_cards,
        "missing_receipts": missing_receipts,
        "stale_or_invalid_receipts": stale_or_invalid,
        "cross_model_cards": cross_model_cards,
        "self_audit_cards": self_audit_cards,
        "merge_confidence": top_mc,
        "config": {
            "strict_scope": bool(cfg_raw.get("strict_scope", False)),
            "require_cross_model": bool(cfg_raw.get("require_cross_model", False)),
            "require_head_match": bool(cfg_raw.get("require_head_match", True)),
            "allow_unlinked_prs": bool(cfg_raw.get("allow_unlinked_prs", False)),
        },
        "cards": cards_out,
    }
    if check_public_secret_hygiene(out, repo_root=repo_root):
        out["cards"] = []
        out["total_cards"] = 0
        out["done_cards"] = 0
        out["ready_cards"] = 0
        out["blocked_cards"] = 0
        out["missing_receipts"] = 0
        out["stale_or_invalid_receipts"] = 0
        out["cross_model_cards"] = 0
        out["self_audit_cards"] = 0
        out["merge_confidence"] = {
            "level": "LOW",
            "summary_line": "Merge Confidence: LOW — redacted by secret hygiene filter.",
            "primary_blocker": "redacted by secret hygiene filter",
            "reasons": ["redacted by secret hygiene filter"],
        }
    return out


_PROOF_READINESS_CACHE_LOCK = threading.Lock()
_PROOF_READINESS_EPIC_CACHE: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
_PROOF_READINESS_CACHE_MAX_ENTRIES = 1024


def clear_proof_readiness_cache(repo_root: Path | str | None = None) -> None:
    """Clear memoized per-epic proof readiness cache (all repos or one repo prefix)."""
    with _PROOF_READINESS_CACHE_LOCK:
        if repo_root is None:
            _PROOF_READINESS_EPIC_CACHE.clear()
            return
        prefix = str(Path(repo_root).expanduser().resolve())
        stale_keys = [
            k for k in _PROOF_READINESS_EPIC_CACHE
            if k[0] == prefix or k[0].startswith(prefix + os.sep)
        ]
        for k in stale_keys:
            _PROOF_READINESS_EPIC_CACHE.pop(k, None)


def _epic_proof_mtime_sig(ep_eos_dir: Path) -> str:
    """Compute a fast ``os.lstat``/``os.scandir`` signature for an epic's proof-readiness inputs."""
    parts: list[str] = []
    ep_md = ep_eos_dir / "EPIC.md"
    try:
        st = os.lstat(str(ep_md))
        parts.append(f"EPIC:{st.st_mtime_ns}:{st.st_size}:{st.st_ino}")
    except OSError:
        parts.append("EPIC:missing")
    for sub_name in ("work", "evidence"):
        sub_dir = ep_eos_dir / sub_name
        try:
            dst = os.lstat(str(sub_dir))
            if not stat.S_ISDIR(dst.st_mode):
                parts.append(f"{sub_name}:nondir")
                continue
            parts.append(f"{sub_name}D:{dst.st_mtime_ns}:{dst.st_ino}")
            with os.scandir(str(sub_dir)) as it:
                entries = sorted(it, key=lambda e: e.name)
            for ent in entries:
                try:
                    est = ent.stat(follow_symlinks=False)
                except OSError:
                    parts.append(f"{sub_name}E:{ent.name}")
                    continue
                if stat.S_ISLNK(est.st_mode):
                    try:
                        tgt = os.readlink(ent.path)
                    except OSError:
                        tgt = "?"
                    parts.append(f"{sub_name}L:{ent.name}:{est.st_mtime_ns}:{tgt}")
                else:
                    parts.append(f"{sub_name}F:{ent.name}:{est.st_mtime_ns}:{est.st_size}:{est.st_ino}")
        except OSError:
            parts.append(f"{sub_name}:missing")
    return hashlib.sha256("\n".join(parts).encode("utf-8", errors="replace")).hexdigest()[:24]


def _compute_proof_readiness_for_single_epic(
    root: Path,
    ep: Any,
    *,
    epic_mod: Any,
    proof_cfg: dict[str, Any],
    sk_cfg_snap: dict[str, Any],
    privacy_policy: dict[str, Any],
    configured_streams: list[dict[str, Any]],
    eff_visible: frozenset[str] | None,
    viewer: Any,
    store_reg_snap: Any,
    cs_snap: Any,
) -> dict[str, Any]:
    """Compute proof-readiness slice for a single epic using ``cns_proof`` helpers."""
    try:
        cards, _ = epic_mod.load_cards(ep, viewer=viewer)
    except Exception:  # noqa: BLE001
        return {
            "cards": [],
            "done_cards": 0,
            "ready_cards": 0,
            "blocked_cards": 0,
            "missing_receipts": 0,
            "stale_or_invalid": 0,
            "cross_model_cards": 0,
            "self_audit_cards": 0,
            "scanned_scopes": (),
            "locked_scopes": (),
            "locked_artifact_count": 0,
        }

    is_ep_priv = cns_proof._is_epic_private(
        root,
        ep,
        policy=privacy_policy,
        configured_streams=configured_streams,
    )
    ep_scope_snap = "local_private" if is_ep_priv else "public"
    try:
        ep_md_snap = Path(ep.eos) / "EPIC.md"
        if ep_md_snap.is_file() and not ep_md_snap.is_symlink():
            em_snap, _ = cns_privacy._split_card_front_matter(ep_md_snap)
            if isinstance(em_snap, dict):
                raw_snap = str(em_snap.get("scope_id") or "").strip()
                if raw_snap:
                    ep_scope_snap = raw_snap
                else:
                    rv_snap = em_snap.get("visibility")
                    if rv_snap is True:
                        ep_scope_snap = "local_private"
                    elif isinstance(rv_snap, str) and rv_snap.strip():
                        vs_snap = rv_snap.strip().lower()
                        if vs_snap == "repo_private":
                            ep_scope_snap = "repo_private"
                        elif vs_snap in ("private", "local_private", "internal"):
                            ep_scope_snap = "local_private"
                    elif bool(em_snap.get("private", False)):
                        ep_scope_snap = "local_private"
        elif store_reg_snap is not None and cs_snap is not None:
            ep_ref_snap = store_reg_snap.to_ref(ep_md_snap, repo_root=root, for_write=False)
            ep_store_snap = store_reg_snap.get_provider(ep_ref_snap.mount)
            ep_stat_snap = ep_store_snap.stat(ep_ref_snap, viewer=cs_snap.ViewerContext.local_cli())
            ep_stored_sc = getattr(ep_stat_snap, "scope_id", None)
            if ep_stored_sc:
                ep_norm_sc = cs_snap.normalize_scope_id(ep_stored_sc)
                if ep_norm_sc == "local_private":
                    ep_scope_snap = "local_private"
                    is_ep_priv = True
                elif ep_scope_snap == "public" or (
                    ep_scope_snap == "repo_private" and ep_norm_sc != "repo_private"
                ):
                    ep_scope_snap = ep_norm_sc
    except Exception:  # noqa: BLE001
        pass

    card_items: list[dict[str, Any]] = []
    done_cards = 0
    ready_cards = 0
    blocked_cards = 0
    missing_receipts = 0
    stale_or_invalid = 0
    self_audit_cards = 0
    cross_model_cards = 0
    scanned_scopes: set[str] = set()
    locked_scopes: set[str] = set()
    locked_artifact_count = 0

    for cid in sorted(cards.keys()):
        c = cards[cid]
        c_rstate_snap = str(getattr(c, "read_state", "readable") or "readable")
        if c_rstate_snap in ("locked", "redacted"):
            lk_match_snap = re.search(r"\(scope=([^)]+)\)", str(getattr(c, "error", "") or ""))
            lk_meta_snap = getattr(c, "meta", None) if isinstance(getattr(c, "meta", None), dict) else {}
            lk_scope_snap = (
                lk_match_snap.group(1).strip()
                if lk_match_snap
                else str(lk_meta_snap.get("scope_id") or ep_scope_snap).strip() or ep_scope_snap
            )
            if eff_visible is None or lk_scope_snap not in eff_visible:
                locked_scopes.add(lk_scope_snap)
                locked_artifact_count += 1
            continue
        if getattr(c, "error", None):
            continue
        is_priv = is_ep_priv or cns_proof._is_card_or_epic_private(
            root,
            ep,
            c,
            policy=privacy_policy,
            configured_streams=configured_streams,
            epic_is_private=is_ep_priv,
        )
        c_meta_snap = getattr(c, "meta", None) if isinstance(getattr(c, "meta", None), dict) else {}
        raw_cs_snap = str(c_meta_snap.get("scope_id") or "").strip()
        if raw_cs_snap:
            c_scope_snap = raw_cs_snap
        else:
            rv_c_snap = c_meta_snap.get("visibility")
            c_vis_low = rv_c_snap.strip().lower() if isinstance(rv_c_snap, str) else ""
            if (
                rv_c_snap is True
                or c_vis_low in ("private", "local_private", "internal")
                or bool(c_meta_snap.get("private", False))
                or c_meta_snap.get("is_private") is True
            ):
                c_scope_snap = "local_private"
            elif c_vis_low == "repo_private":
                c_scope_snap = "repo_private"
            else:
                c_scope_snap = "local_private" if is_priv else ep_scope_snap
        if (
            store_reg_snap is not None
            and cs_snap is not None
            and getattr(c, "ref", None) is not None
            and getattr(c, "path", None) is None
        ):
            try:
                c_store_snap = store_reg_snap.get_provider(c.ref.mount)
                c_stat_snap = c_store_snap.stat(c.ref, viewer=cs_snap.ViewerContext.local_cli())
                c_stored_sc = getattr(c_stat_snap, "scope_id", None)
                if c_stored_sc:
                    c_norm_sc = cs_snap.normalize_scope_id(c_stored_sc)
                    if c_norm_sc == "local_private":
                        c_scope_snap = "local_private"
                        is_priv = True
                    elif c_scope_snap == "public" or (
                        c_scope_snap == "repo_private" and c_norm_sc != "repo_private"
                    ):
                        c_scope_snap = c_norm_sc
            except Exception:  # noqa: BLE001 — fail closed on non-POSIX stat error
                c_scope_snap = "local_private"
                is_priv = True
        if eff_visible is not None and c_scope_snap not in eff_visible:
            locked_scopes.add(c_scope_snap)
            locked_artifact_count += 1
            continue
        scanned_scopes.add(c_scope_snap)
        title = "[REDACTED PRIVATE CARD]" if is_priv else " ".join(
            cns_proof.sanitize_public_text(c.title, repo_root=root).splitlines()
        ).strip()

        ev_refs = list(c.lst("evidence"))
        ev_hashes = dict(c.evidence_hashes)
        recs: list[dict[str, Any]] = []
        missing_ev_snap: list[str] = []
        for raw_ev in ev_refs:
            parsed_ref = epic_mod.parse_evidence_ref(raw_ev)
            norm_ref = parsed_ref or raw_ev
            resolved_ev = epic_mod.resolve_evidence_path(ep, norm_ref, repo_root=ep.repo_root or root)
            if resolved_ev is None:
                looks_like_receipt = "verify-" in str(norm_ref) and str(norm_ref).endswith(".log")
                if parsed_ref is not None or looks_like_receipt:
                    missing_ev_snap.append(str(norm_ref))
                continue
            rec = cns_proof.parse_verify_receipt(
                resolved_ev,
                norm_ref,
                ev_hashes.get(norm_ref),
                expected_card_id=c.id,
                expected_epic_name=ep.name,
                repo_root=root,
            )
            if rec is not None:
                recs.append(rec)

        has_receipt = bool(recs)
        all_rec_valid = bool(recs) and not missing_ev_snap and all(bool(r["valid"]) for r in recs)
        hash_ok = bool(recs) and not missing_ev_snap and all(bool(r["hash_matches"]) for r in recs)
        owns = cns_board.normalize_owned_paths(c.lst("owns_paths"))
        cm_info = cns_proof._extract_audit_attribution(
            c,
            epic_mod,
            require_cross_model=bool(proof_cfg["require_cross_model"]),
            sk_cfg=sk_cfg_snap,
        )

        issues: list[str] = []
        if c.status != "done":
            issues.append(f"status={c.status}")
        else:
            done_cards += 1

        if not has_receipt:
            issues.append("missing_verify_receipt")
            missing_receipts += 1
        elif missing_ev_snap:
            issues.append("missing_evidence_file")
            stale_or_invalid += 1
        elif not all_rec_valid:
            issues.append("invalid_or_unhashed_receipt")
            stale_or_invalid += 1

        if not owns:
            issues.append("empty_owns_paths")

        if cm_info["cross_model_distinct"]:
            cross_model_cards += 1
        if cm_info["same_model_self_audit"]:
            self_audit_cards += 1

        proof_ready = (c.status == "done") and all_rec_valid and hash_ok
        if proof_ready:
            ready_cards += 1
        else:
            blocked_cards += 1

        card_items.append({
            "epic": "[REDACTED PRIVATE EPIC]" if is_ep_priv else ep.name,
            "id": c.id,
            "title": title,
            "status": c.status,
            "scope_id": c_scope_snap,
            "is_private": is_priv,
            "proof_ready": proof_ready,
            "has_valid_receipt": all_rec_valid,
            "hash_matches": hash_ok,
            "has_owns_paths": bool(owns),
            "cross_model_distinct": bool(cm_info["cross_model_distinct"]),
            "same_model_self_audit": bool(cm_info["same_model_self_audit"]),
            "skeptic_override": (
                {"by": "[redacted]", "actor_kind": "[redacted]", "reason": "[redacted]", "at": None}
                if is_priv and cm_info.get("skeptic_override")
                else cm_info.get("skeptic_override")
            ),
            "issues": issues,
        })

    return {
        "cards": card_items,
        "done_cards": done_cards,
        "ready_cards": ready_cards,
        "blocked_cards": blocked_cards,
        "missing_receipts": missing_receipts,
        "stale_or_invalid": stale_or_invalid,
        "cross_model_cards": cross_model_cards,
        "self_audit_cards": self_audit_cards,
        "scanned_scopes": tuple(sorted(scanned_scopes)),
        "locked_scopes": tuple(sorted(locked_scopes)),
        "locked_artifact_count": locked_artifact_count,
    }


def _compute_proof_readiness_snapshot_memoized(
    resolved_root: Path,
    *,
    viewer: Any = None,
    snapshot_epics: list[Any] | None = None,
) -> dict[str, Any]:
    """Compute proof readiness snapshot with per-epic memoization keyed by mtime, status, and viewer hash."""
    pr_fn = cns_proof.compute_proof_readiness_snapshot
    if getattr(pr_fn, "__module__", "") != "cns_proof" and not getattr(pr_fn, "__module__", "").endswith(".cns_proof"):
        return pr_fn(resolved_root, viewer=viewer)

    epic_mod = cns_proof._epic_mod()
    cfg = cns_config.load_repo_config(repo_root=resolved_root)
    proof_cfg = cns_proof.load_pr_proof_config(cfg, repo_root=resolved_root)
    sk_cfg_snap = cns_config.load_skeptic_config(cfg)
    try:
        pol_snap = cns_proof._orchestrator_mod().effective_policy(resolved_root, project_cfg=cfg)
        if isinstance(pol_snap, dict) and isinstance(pol_snap.get("skeptic"), dict):
            sk_cfg_snap = pol_snap["skeptic"]
    except Exception:  # noqa: BLE001
        pass
    epics = cns_proof._discover_epics(resolved_root, epic_mod)
    privacy_policy = cns_privacy.load_privacy_policy(resolved_root)
    configured_streams = cns_privacy._load_all_configured_streams(resolved_root)

    import cns_storage_governance as _gov

    has_mounts = bool(epic_mod._has_configured_storage_mounts(resolved_root))
    cs_snap: Any = None
    store_reg_snap: Any = None
    if has_mounts:
        try:
            import cns_storage as _cs_mod  # noqa: PLC0415

            cs_snap = _cs_mod
            store_reg_snap = _cs_mod.StoreRegistry.for_repo(resolved_root)
        except Exception:  # noqa: BLE001
            cs_snap = None
            store_reg_snap = None

    if viewer is not None:
        eff_visible: frozenset[str] | None = frozenset(str(s) for s in getattr(viewer, "visible", ("public",)))
        viewer_hash: str | None = str(getattr(viewer, "viewer_clearance_hash", "") or "") or None
    else:
        eff_visible = None
        viewer_hash = None
    v_cache_hash = viewer_hash or "local_cli"
    scanned_scopes_snap: set[str] = set(eff_visible) if eff_visible else {"public", "repo_private", "local_private"}
    locked_scopes_snap: set[str] = set()
    locked_artifact_count_snap = 0

    status_map: dict[str, str] = {}
    for sep in snapshot_epics or ():
        if not isinstance(sep, Mapping):
            continue
        sid = str(sep.get("id") or sep.get("name") or "").strip()
        sst = str(sep.get("status") or "").strip().lower()
        if sid:
            status_map[sid] = sst

    cfg_sig = hashlib.sha256(
        json.dumps(
            {
                "proof_cfg": proof_cfg,
                "sk_cfg": sk_cfg_snap,
                "privacy": privacy_policy,
                "streams": configured_streams,
            },
            sort_keys=True,
            default=str,
        ).encode("utf-8", errors="replace")
    ).hexdigest()[:16]

    card_items: list[dict[str, Any]] = []
    done_cards = 0
    ready_cards = 0
    blocked_cards = 0
    missing_receipts = 0
    stale_or_invalid = 0
    self_audit_cards = 0
    cross_model_cards = 0

    for ep in epics:
        ep_dir_key = str(Path(ep.root).expanduser().resolve())
        ep_eos_dir = Path(ep.eos)
        ep_status = status_map.get(str(ep.name or "").strip(), "")
        if not ep_status:
            try:
                ep_md = ep_eos_dir / "EPIC.md"
                if ep_md.is_file() and not ep_md.is_symlink():
                    em, _ = cns_privacy._split_card_front_matter(ep_md)
                    if isinstance(em, dict):
                        ep_status = str(em.get("status") or "").strip().lower()
            except Exception:  # noqa: BLE001
                ep_status = ""
        ep_mtime_sig = _epic_proof_mtime_sig(ep_eos_dir)
        ep_cache_key = (ep_dir_key, ep_mtime_sig, ep_status, v_cache_hash, cfg_sig)

        ep_slice: dict[str, Any] | None = None
        if not has_mounts:
            with _PROOF_READINESS_CACHE_LOCK:
                ep_slice = _PROOF_READINESS_EPIC_CACHE.get(ep_cache_key)
        if ep_slice is None:
            ep_slice = _compute_proof_readiness_for_single_epic(
                resolved_root,
                ep,
                epic_mod=epic_mod,
                proof_cfg=proof_cfg,
                sk_cfg_snap=sk_cfg_snap,
                privacy_policy=privacy_policy,
                configured_streams=configured_streams,
                eff_visible=eff_visible,
                viewer=viewer,
                store_reg_snap=store_reg_snap,
                cs_snap=cs_snap,
            )
            if not has_mounts:
                with _PROOF_READINESS_CACHE_LOCK:
                    _PROOF_READINESS_EPIC_CACHE.pop(ep_cache_key, None)
                    while len(_PROOF_READINESS_EPIC_CACHE) >= _PROOF_READINESS_CACHE_MAX_ENTRIES:
                        _PROOF_READINESS_EPIC_CACHE.pop(next(iter(_PROOF_READINESS_EPIC_CACHE)), None)
                    _PROOF_READINESS_EPIC_CACHE[ep_cache_key] = ep_slice

        card_items.extend(dict(row) for row in ep_slice["cards"])
        done_cards += int(ep_slice["done_cards"])
        ready_cards += int(ep_slice["ready_cards"])
        blocked_cards += int(ep_slice["blocked_cards"])
        missing_receipts += int(ep_slice["missing_receipts"])
        stale_or_invalid += int(ep_slice["stale_or_invalid"])
        cross_model_cards += int(ep_slice["cross_model_cards"])
        self_audit_cards += int(ep_slice["self_audit_cards"])
        scanned_scopes_snap.update(ep_slice["scanned_scopes"])
        locked_scopes_snap.update(ep_slice["locked_scopes"])
        locked_artifact_count_snap += int(ep_slice["locked_artifact_count"])

    cov_snap = _gov.build_coverage(
        scanned_scopes=scanned_scopes_snap,
        locked_skipped_scopes=locked_scopes_snap,
        scanned_artifacts=len(card_items),
        locked_artifact_count=locked_artifact_count_snap,
        include_locked_artifact_count=False,
    )
    snap_out: dict[str, Any] = {
        "total_cards": len(card_items),
        "done_cards": done_cards,
        "ready_cards": ready_cards,
        "blocked_cards": blocked_cards,
        "missing_receipts": missing_receipts,
        "stale_or_invalid_receipts": stale_or_invalid,
        "cross_model_cards": cross_model_cards,
        "self_audit_cards": self_audit_cards,
        "coverage": cov_snap.to_dict(),
        "config": {
            "strict_scope": bool(proof_cfg["strict_scope"]),
            "require_cross_model": bool(proof_cfg["require_cross_model"]),
            "require_head_match": bool(proof_cfg["require_head_match"]),
            "allow_unlinked_prs": bool(proof_cfg["allow_unlinked_prs"]),
            "require_signed_commits": bool(proof_cfg.get("require_signed_commits", False)),
        },
        "cards": card_items,
    }
    if viewer_hash is not None:
        snap_out["viewer_clearance_hash"] = viewer_hash
    return snap_out


def _attach_proof_readiness(
    snapshot: dict[str, Any],
    repo_root: Path | str,
    *,
    exclude_private: bool = False,
    viewer: Any = None,
) -> dict[str, Any]:
    """Attach sanitized ``proof_readiness`` to top-level snapshot and ``modules['github_bridge']``."""
    resolved_root = Path(repo_root).expanduser().resolve()
    modules = snapshot.get("modules") if isinstance(snapshot.get("modules"), dict) else None
    gh_mod = modules.get("github_bridge") if (modules is not None and isinstance(modules.get("github_bridge"), dict)) else None

    allowed_card_uids: set[str] | None = None
    if (exclude_private or viewer is not None) and isinstance(snapshot.get("items"), list):
        allowed_card_uids = set()
        for it in snapshot["items"]:
            if not isinstance(it, Mapping):
                continue
            uid_v = str(it.get("uid") or "").strip()
            if uid_v:
                allowed_card_uids.add(uid_v)
            ep_v = str(it.get("epic_id") or "").strip()
            cid_v = str(it.get("id") or "").strip()
            if ep_v and cid_v:
                allowed_card_uids.add(f"{ep_v}/{cid_v}")

    raw_pr: dict[str, Any] | None = None
    if gh_mod is not None and isinstance(gh_mod.get("proof_readiness"), dict):
        raw_pr = gh_mod["proof_readiness"]
    else:
        try:
            raw_pr = _compute_proof_readiness_snapshot_memoized(
                resolved_root,
                viewer=viewer,
                snapshot_epics=snapshot.get("epics") if isinstance(snapshot.get("epics"), list) else None,
            )
        except Exception:  # noqa: BLE001
            raw_pr = {}

    pr_clean = _sanitize_proof_readiness_payload(
        raw_pr or {},
        resolved_root,
        exclude_private=exclude_private,
        allowed_card_uids=allowed_card_uids,
    )
    snapshot["proof_readiness"] = pr_clean

    if gh_mod is not None:
        gh_mod["proof_readiness"] = pr_clean
        if (exclude_private or allowed_card_uids is not None) and isinstance(gh_mod.get("linked_cards"), list):
            public_linked: list[dict[str, Any]] = []
            epics_with_links: set[str] = set()
            open_linked = 0
            done_linked = 0
            external_created = 0
            for row in gh_mod["linked_cards"]:
                if not isinstance(row, dict):
                    continue
                if exclude_private and row.get("is_private"):
                    continue
                if allowed_card_uids is not None:
                    r_ep = str(row.get("epic") or "").strip()
                    r_id = str(row.get("id") or "").strip()
                    r_uid = f"{r_ep}/{r_id}" if (r_ep and r_id) else str(row.get("uid") or "").strip()
                    if r_uid not in allowed_card_uids:
                        continue
                public_linked.append(row)
                if row.get("epic"):
                    epics_with_links.add(str(row["epic"]))
                st = str(row.get("status") or "").strip().lower()
                if st == "done":
                    done_linked += 1
                elif st not in ("moved", "dropped"):
                    open_linked += 1
                if row.get("created_by") == "external-github-issue":
                    external_created += 1
            gh_mod["linked_cards"] = public_linked
            gh_mod["summary"] = {
                "epics_with_links": len(epics_with_links),
                "linked_cards": len(public_linked),
                "open_linked_cards": open_linked,
                "done_linked_cards": done_linked,
                "external_github_created": external_created,
            }
    return snapshot


def _normalize_agent_handle(raw: Any) -> str:
    """Normalize agent/owner handles and map ``none``/``null`` sentinels to empty string."""
    val = str(raw or "").strip().strip(".,;:()[]")
    if val.lower() in _NONE_AGENT_TOKENS:
        return ""
    return val


def _extract_last_history_agent(body: str) -> str:
    """Return the most recent non-empty agent handle recorded in ``## History``."""
    hist_lines_fn = getattr(streams, "_extract_section_lines", None)
    lines = hist_lines_fn(body, "History") if callable(hist_lines_fn) else []
    last_agent = ""
    for ln in lines:
        hits: list[tuple[int, str]] = []
        for rx in _HISTORY_AGENT_RES:
            for m in rx.finditer(ln):
                cand = _normalize_agent_handle(m.group(1))
                if cand:
                    hits.append((m.start(1), cand))
        if hits:
            hits.sort(key=lambda pair: pair[0])
            last_agent = hits[-1][1]
    return last_agent


def _extract_card_history_ts(body: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    hist_lines_fn = getattr(streams, "_extract_section_lines", None)
    lines = hist_lines_fn(body, "History") if callable(hist_lines_fn) else []
    for ln in lines:
        m = _HIST_ANY_TS_LINE_RE.match(ln)
        if not m:
            continue
        ts_raw = m.group(1).strip()
        note = m.group(2).strip()
        ts_utc = streams.normalize_et_to_utc(ts_raw)
        if ts_utc:
            entries.append({"ts_raw": ts_raw, "ts_utc": ts_utc, "text": note})
    return entries


def _enrich_snapshot_execution_metadata(
    snapshot: dict[str, Any],
    epic_mod: Any | None = None,
    *,
    include_worktree_paths: bool = False,
    repo_root: Path | str | None = None,
    viewer: Any = None,
) -> dict[str, Any]:
    """Attach accurate ``execution_started_at``, ``execution_finished_at``, ``readiness_score``, and claim metadata."""
    if epic_mod is None:
        import epic as epic_mod

    items = snapshot.get("items") if isinstance(snapshot.get("items"), list) else []
    enriched_by_uid: dict[str, dict[str, Any]] = {}

    cards_by_uid: dict[str, dict[str, Any]] = {}
    cards_by_id: dict[str, dict[str, Any]] = {}
    card_ids_by_epic: dict[str, set[str]] = {}
    for raw_it in items:
        if not isinstance(raw_it, dict) or raw_it.get("item_kind") != "card":
            continue
        r_uid = str(raw_it.get("uid") or "").strip()
        r_id = str(raw_it.get("id") or "").strip()
        r_ep = str(raw_it.get("epic_id") or "").strip()
        if r_uid:
            cards_by_uid[r_uid] = raw_it
        if r_id and r_id not in cards_by_id:
            cards_by_id[r_id] = raw_it
        if r_ep and r_id:
            card_ids_by_epic.setdefault(r_ep, set()).add(r_id)

    resolved_root = Path(repo_root).expanduser().resolve() if repo_root else None
    repo_cfg = None
    if resolved_root is not None:
        try:
            repo_cfg = cns_config.load_repo_config(repo_root=resolved_root)
        except Exception:  # noqa: BLE001
            repo_cfg = None

    for it in items:
        if not isinstance(it, dict) or it.get("item_kind") != "card":
            continue
        uid = str(it.get("uid") or "").strip()
        status = str(it.get("status") or "todo").strip().lower()
        start_cands: list[str] = []
        done_cands: list[str] = []

        for k in ("started_at", "claimed_at"):
            val = str(it.get(k) or "").strip()
            if val:
                norm_v = streams.normalize_et_to_utc(val) or val
                start_cands.append(norm_v)

        comp_val = str(it.get("completed_at") or "").strip()
        if comp_val:
            done_cands.append(streams.normalize_et_to_utc(comp_val) or comp_val)

        claimed_session_id = str(it.get("claimed_session_id") or "").strip()
        worktree_val = str(it.get("worktree") or "").strip()
        completed_by_val = _normalize_agent_handle(it.get("completed_by"))
        active_agent_val = _normalize_agent_handle(it.get("agent"))
        claimed_by_val = _normalize_agent_handle(it.get("claimed_by"))
        owner_val = _normalize_agent_handle(it.get("owner"))
        history_agent = ""
        parsed_card_obj = None

        p_str = str(it.get("path") or "").strip()
        if p_str:
            p_obj = Path(p_str)
            if p_obj.is_file():
                try:
                    try:
                        c_obj = epic_mod.parse_card(p_obj, viewer=viewer) if viewer is not None else epic_mod.parse_card(p_obj)
                    except TypeError:
                        c_obj = epic_mod.parse_card(p_obj)
                    parsed_card_obj = c_obj
                    if not claimed_session_id:
                        claimed_session_id = str(c_obj.opt("claimed_session_id") or "").strip()
                    if not worktree_val:
                        worktree_val = str(c_obj.opt("worktree") or "").strip()
                    if not completed_by_val:
                        completed_by_val = _normalize_agent_handle(c_obj.opt("completed_by"))
                    if not active_agent_val:
                        active_agent_val = _normalize_agent_handle(c_obj.opt("agent"))
                    if not owner_val:
                        owner_val = _normalize_agent_handle(c_obj.opt("owner"))
                    raw_wake_on = c_obj.meta.get("wake_on")
                    if isinstance(raw_wake_on, dict) and raw_wake_on:
                        norm_wo: dict[str, Any] = {}
                        for wk, wv in raw_wake_on.items():
                            if isinstance(wk, str):
                                norm_wo[wk] = wv.isoformat()[:10] if hasattr(wv, "isoformat") and callable(getattr(wv, "isoformat")) else wv
                        if norm_wo:
                            it["wake_on"] = norm_wo
                    history_agent = _extract_last_history_agent(c_obj.body)
                    for h in _extract_card_history_ts(c_obj.body):
                        txt = h["text"]
                        ts_u = h["ts_utc"]
                        if _HISTORY_EXEC_START_RE.search(txt):
                            start_cands.append(ts_u)
                        if _HISTORY_EXEC_DONE_RE.search(txt):
                            done_cands.append(ts_u)
                except Exception:  # noqa: BLE001
                    pass

        if status == "todo" and not bool(it.get("claimed", False)):
            if not isinstance(it.get("readiness_score"), dict):
                it["readiness_score"] = cns_control.compute_card_readiness_score(
                    parsed_card_obj if parsed_card_obj is not None else it,
                    cards_by_id=cards_by_id,
                    cards_by_uid=cards_by_uid,
                    repo_root=resolved_root,
                    cfg=repo_cfg,
                    epic_id=str(it.get("epic_id") or "") or None,
                )
        else:
            it.pop("readiness_score", None)

        exec_started = min(start_cands) if start_cands else ""
        if not exec_started:
            exec_started = str(
                it.get("declared_updated_at")
                or it.get("updated_at")
                or it.get("created_at")
                or ""
            ).strip()

        exec_finished = ""
        if status in ("done", "moved", "dropped"):
            if done_cands:
                exec_finished = max(done_cands)
            else:
                exec_finished = str(it.get("declared_updated_at") or it.get("updated_at") or "").strip()
            if exec_started and exec_finished and exec_finished < exec_started:
                exec_finished = exec_started

        live_agent_cand = active_agent_val or (
            claimed_by_val if (bool(it.get("claimed", False)) or status in ("in_progress", "claimed")) else ""
        )
        display_agent = live_agent_cand or completed_by_val or history_agent or owner_val or ""

        it["execution_started_at"] = exec_started
        it["execution_finished_at"] = exec_finished
        it["claimed_session_id"] = claimed_session_id
        it["display_agent"] = display_agent
        if completed_by_val:
            it["completed_by"] = completed_by_val
        it["has_worktree"] = bool(worktree_val)
        if worktree_val and include_worktree_paths:
            it["worktree"] = worktree_val
        elif not include_worktree_paths:
            it.pop("worktree", None)

        import cns_review as _cns_review  # noqa: PLC0415

        rev_meta: dict[str, Any] = dict(getattr(parsed_card_obj, "meta", None) or {})
        if it.get("review_status") and not rev_meta.get("review_status"):
            rev_meta["review_status"] = it.get("review_status")
        if it.get("status") and not rev_meta.get("status"):
            rev_meta["status"] = it.get("status")
        if it.get("evidence") and not rev_meta.get("evidence"):
            rev_meta["evidence"] = it.get("evidence")
        norm_rs = _cns_review.normalize_review_status(rev_meta)
        if norm_rs == "reviewed":
            raw_rb = str(
                it.get("reviewed_by")
                or (parsed_card_obj.opt("reviewed_by") if parsed_card_obj is not None else "")
                or ""
            ).strip()
            raw_ra_obj = (
                it.get("reviewed_at")
                or (parsed_card_obj.meta.get("reviewed_at") if parsed_card_obj is not None and isinstance(getattr(parsed_card_obj, "meta", None), dict) else "")
                or ""
            )
            if hasattr(raw_ra_obj, "isoformat") and callable(getattr(raw_ra_obj, "isoformat")):
                raw_ra = str(raw_ra_obj.isoformat())
            else:
                raw_ra = str(raw_ra_obj).strip()
        else:
            raw_rb = ""
            raw_ra = ""
        it["review_status"] = norm_rs
        it["reviewed_by"] = raw_rb
        it["reviewed_at"] = raw_ra

        if uid:
            enriched_by_uid[uid] = {
                "execution_started_at": exec_started,
                "execution_finished_at": exec_finished,
                "claimed_session_id": claimed_session_id,
                "display_agent": display_agent,
                "completed_by": completed_by_val,
                "owner": owner_val,
                "has_worktree": bool(worktree_val),
                "hold": bool(it.get("hold", False)),
                "hold_reason": str(it.get("hold_reason") or ""),
                "awaiting": str(it.get("awaiting") or ""),
                "claimed": bool(it.get("claimed", False)),
                "claimed_by": str(it.get("claimed_by") or ""),
                "session_tool": str(it.get("session_tool") or ""),
                "review_status": norm_rs,
                "reviewed_by": raw_rb,
                "reviewed_at": raw_ra,
            }

    for container_key in ("progress_map", "dag"):
        container = snapshot.get(container_key)
        nodes = container.get("nodes") if isinstance(container, dict) else None
        if isinstance(nodes, list):
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                extra = enriched_by_uid.get(str(node.get("uid") or "").strip())
                if extra:
                    for ek, ev in extra.items():
                        node.setdefault(ek, ev)
                    node["execution_started_at"] = extra["execution_started_at"]
                    node["execution_finished_at"] = extra["execution_finished_at"]
                    node["display_agent"] = extra["display_agent"]
                    if extra["completed_by"]:
                        node["completed_by"] = extra["completed_by"]
                    if extra["display_agent"]:
                        node["actor"] = extra["display_agent"]

    epics_list = snapshot.get("epics") if isinstance(snapshot.get("epics"), list) else []
    if epics_list:
        board_obj = snapshot.get("board") if isinstance(snapshot.get("board"), dict) else {}
        pres_rows = [p for p in (board_obj.get("presence") or []) if isinstance(p, dict)]
        snap_meta = snapshot.get("meta") if isinstance(snapshot.get("meta"), dict) else {}
        snap_exclude_private = bool(snap_meta.get("exclude_private", False))
        chains_list: list[dict[str, Any]] = []
        if resolved_root is not None:
            try:
                import cns_chain as _cns_chain_mod  # noqa: PLC0415

                ch_res = _cns_chain_mod.get_chain_status(resolved_root, exclude_private=snap_exclude_private)
                chains_list = [ch for ch in (ch_res.get("chains") or []) if isinstance(ch, dict)]
            except Exception:  # noqa: BLE001
                chains_list = []

        for ep in epics_list:
            if not isinstance(ep, dict):
                continue
            ep_id = str(ep.get("id") or "").strip()
            ep_counts = ep.get("status_summary") if isinstance(ep.get("status_summary"), dict) else {}
            charter_status = str(ep.get("charter_status") or ep.get("status") or "").strip().lower()
            if not charter_status and ep.get("path"):
                try:
                    ep_loaded = epic_mod.load_epic(Path(str(ep["path"])))
                    charter_status = epic_mod._epic_declared_status(ep_loaded)
                except Exception:  # noqa: BLE001
                    charter_status = ""
            if not charter_status:
                charter_status = "complete" if str(ep.get("health") or "").strip().lower() == "complete" else "active"

            ep_cids = card_ids_by_epic.get(ep_id, set())
            ep_pres_n = 0
            for p_rec in pres_rows:
                if str(p_rec.get("status") or "").strip().lower() != "active":
                    continue
                p_ep = str(p_rec.get("epic") or "").strip()
                p_card = str(p_rec.get("card") or "").strip()
                if p_ep == ep_id or (not p_ep and p_card and p_card in ep_cids):
                    ep_pres_n += 1

            ep_chain_n = 0
            for ch in chains_list:
                if str(ch.get("status") or "").strip().lower() != "running":
                    continue
                matched_ch = str(ch.get("epic") or "").strip() == ep_id
                if not matched_ch and isinstance(ch.get("streams"), dict):
                    for sr in ch["streams"].values():
                        if (
                            isinstance(sr, dict)
                            and str(sr.get("epic") or "").strip() == ep_id
                            and str(sr.get("status") or "").strip().lower()
                            in ("", "running", "active", "dispatched", "in_progress")
                        ):
                            matched_ch = True
                            break
                if matched_ch:
                    ep_chain_n += 1

            ep["charter_status"] = charter_status
            ep["execution_state"] = epic_mod.compute_epic_execution_state(
                charter_status,
                ep_counts,
                active_presence_count=ep_pres_n,
                running_chain_count=ep_chain_n,
            )

    return snapshot


_BUILTIN_AUTOPILOT_RUNNERS = frozenset(
    {"dry-run", "mock", "claude-code", "codex", "antigravity", "opencode"}
)


def _sanitize_module_snapshots_for_privacy(
    snapshot: dict[str, Any],
    *,
    exclude_private: bool,
) -> dict[str, Any]:
    """Strip local spend, ledger, and custom runner names from ``modules['autopilot']`` when excluding private data."""
    if not exclude_private or not isinstance(snapshot, dict):
        return snapshot
    modules = snapshot.get("modules")
    if not isinstance(modules, dict):
        return snapshot
    raw_ap = modules.get("autopilot")
    if isinstance(raw_ap, dict):
        clean_ap = dict(raw_ap)
        clean_ap.pop("budget", None)
        clean_ap.pop("results_ledger", None)
        clean_ap.pop("ledger", None)
        if isinstance(clean_ap.get("runners"), list):
            clean_ap["runners"] = [
                r
                for r in clean_ap["runners"]
                if isinstance(r, str) and r in _BUILTIN_AUTOPILOT_RUNNERS
            ]
        clean_ap["exclude_private"] = True
        modules["autopilot"] = clean_ap
    return snapshot


def _build_whats_new_payload() -> dict[str, Any]:
    """Return a defensive JSON-safe copy of ``cns_version.CNS_WHATS_NEW``."""
    raw = getattr(cns_version, "CNS_WHATS_NEW", None)
    if not isinstance(raw, Mapping):
        ver = str(getattr(cns_version, "CNS_VERSION", CNS_VERSION) or CNS_VERSION)
        return {
            "version": ver,
            "headline": "",
            "highlights": [],
            "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{ver}",
        }
    ver = str(raw.get("version") or getattr(cns_version, "CNS_VERSION", CNS_VERSION) or CNS_VERSION)
    highlights_raw = raw.get("highlights")
    highlights = [str(h) for h in highlights_raw if str(h).strip()] if isinstance(highlights_raw, (list, tuple)) else []
    return {
        "version": ver,
        "headline": str(raw.get("headline") or ""),
        "highlights": highlights,
        "release_url": str(raw.get("release_url") or f"https://github.com/swarmcns/swarmcns/releases/tag/v{ver}"),
    }


def _extract_audit_bucket_count(sources: tuple[Mapping[str, Any], ...], keys: tuple[str, ...]) -> int | None:
    for src in sources:
        for key in keys:
            if key not in src:
                continue
            val = src.get(key)
            if isinstance(val, bool):
                continue
            if isinstance(val, (int, float)):
                return max(0, int(val))
            if isinstance(val, (list, tuple)):
                return len(val)
    return None


def _build_next_batch_summary(
    repo_root: Path | str,
    *,
    exclude_private: bool = False,
    viewer: Any = None,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Return a compact ``next_batch_summary`` dict via ``cns_backlog.build_next_batch_audit`` if available."""
    backlog_mod = _load_cns_backlog()
    if backlog_mod is None:
        return {}
    audit_fn = getattr(backlog_mod, "build_next_batch_audit", None)
    if not callable(audit_fn):
        return {}
    try:
        sig = inspect.signature(audit_fn)
        kwargs: dict[str, Any] = {}
        if "limit" in sig.parameters:
            kwargs["limit"] = 50
        if "exclude_private" in sig.parameters:
            kwargs["exclude_private"] = exclude_private
        if viewer is not None and "viewer" in sig.parameters:
            kwargs["viewer"] = viewer
        if epic_mod is not None and "epic_mod" in sig.parameters:
            kwargs["epic_mod"] = epic_mod
        res = audit_fn(repo_root, **kwargs)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(res, Mapping):
        return {}

    summary = res.get("summary") if isinstance(res.get("summary"), Mapping) else {}
    counts = res.get("counts") if isinstance(res.get("counts"), Mapping) else {}
    buckets = res.get("buckets") if isinstance(res.get("buckets"), Mapping) else {}
    sources: tuple[Mapping[str, Any], ...] = (summary, counts, buckets, res)

    intake_direct = _extract_audit_bucket_count(sources, ("intake", "intake_count"))
    quarantined = _extract_audit_bucket_count(sources, ("quarantined_intake", "quarantined_intake_count"))
    fast_filed = _extract_audit_bucket_count(sources, ("fast_filed", "fast_filed_count", "fast_filed_triage"))
    if intake_direct is not None:
        intake_count = intake_direct
    else:
        intake_count = (quarantined or 0) + (fast_filed or 0)

    followons_count = _extract_audit_bucket_count(
        sources, ("followons", "followons_count", "open_followons", "open_followons_count")
    ) or 0
    closeouts_count = _extract_audit_bucket_count(
        sources, ("closeouts", "closeouts_count", "closeout_candidates", "closeout_candidates_count")
    ) or 0
    draft_blocked_count = _extract_audit_bucket_count(
        sources,
        (
            "draft_blocked",
            "draft_blocked_count",
            "needs_review_or_blocked",
            "needs_review_or_blocked_count",
            "blocked_or_draft",
            "drafts_and_blocked",
        ),
    ) or 0

    ready_direct = _extract_audit_bucket_count(sources, ("ready", "ready_count", "ready_work", "ready_now"))
    if ready_direct is not None:
        ready_count = ready_direct
    else:
        qw = _extract_audit_bucket_count(sources, ("ready_quick_wins", "quick_wins")) or 0
        pl = _extract_audit_bucket_count(sources, ("ready_planned", "planned_epics")) or 0
        ready_count = qw + pl

    total_explicit = _extract_audit_bucket_count(sources, ("total_actionable", "actionable_total"))
    total_actionable = (
        total_explicit
        if total_explicit is not None
        else (intake_count + followons_count + closeouts_count + draft_blocked_count + ready_count)
    )

    def _compact_nb_items(raw_list: Any, *, kind: str, cap: int = 50) -> list[dict[str, Any]]:
        if not isinstance(raw_list, list):
            return []
        out_items: list[dict[str, Any]] = []
        for entry in raw_list[:cap]:
            if not isinstance(entry, Mapping):
                continue
            eid = str(entry.get("epic") or entry.get("epic_id") or "").strip()
            cid = str(entry.get("id") or entry.get("card_id") or "").strip()
            uid = str(entry.get("uid") or (f"{eid}/{cid}" if (eid and cid) else cid)).strip()
            out_items.append({
                "id": cid,
                "uid": uid,
                "epic": eid,
                "title": str(entry.get("title") or entry.get("summary") or cid or eid)[:200],
                "status": str(entry.get("status") or ""),
                "severity": str(entry.get("severity") or ""),
                "category": str(entry.get("category") or kind),
                "kind": kind,
                "recommended_action": str(entry.get("recommended_action") or "")[:180],
            })
        return out_items

    intake_items = (
        _compact_nb_items(buckets.get("quarantined_intake"), kind="card")
        + _compact_nb_items(buckets.get("fast_filed"), kind="card")
    )[:50]
    followon_items = _compact_nb_items(buckets.get("open_followons"), kind="followon")
    closeout_items = _compact_nb_items(buckets.get("closeout_candidates"), kind="epic")
    for _ci in closeout_items:
        if not _ci.get("epic") and _ci.get("id"):
            _ci["epic"] = _ci["id"]
    draft_blocked_items = _compact_nb_items(buckets.get("needs_review_or_blocked"), kind="card")
    ready_items = (
        _compact_nb_items(buckets.get("ready_quick_wins"), kind="card")
        + _compact_nb_items(buckets.get("planned_epics"), kind="card")
    )[:50]

    out_nb: dict[str, Any] = {
        "total_actionable": total_actionable,
        "intake": intake_count,
        "followons": followons_count,
        "closeouts": closeouts_count,
        "draft_blocked": draft_blocked_count,
        "ready": ready_count,
    }
    if buckets:
        out_nb["items"] = {
            "intake": intake_items,
            "followons": followon_items,
            "closeouts": closeout_items,
            "draft_blocked": draft_blocked_items,
            "ready": ready_items,
        }
    return out_nb


def _format_utc_iso_or_none(epoch_val: Any) -> str | None:
    if isinstance(epoch_val, bool) or epoch_val is None:
        return None
    try:
        return datetime.fromtimestamp(float(epoch_val), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _strip_upstream_host_text(raw: Any, repo_root: Path | None = None) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    if repo_root is not None:
        txt = txt.replace(str(repo_root), ".")
    if cns_rewind is not None:
        txt = cns_rewind.strip_host_paths(txt)
    return re.sub(r"(?:/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/)", "~/", txt)


def _collect_upstream_watch_summary(
    repo_root: Path | str,
    *,
    exclude_private: bool = False,
) -> dict[str, Any]:
    """Return offline, sanitized Upstream Drift Radar summary (ZERO outbound network calls)."""
    up_mod = _load_cns_upstream()
    if up_mod is None:
        return {
            "ok": True,
            "enabled": False,
            "manifest_exists": False,
            "remediation_mode": "report_only",
            "check_interval_hours": 24,
            "include_prereleases": False,
            "clamped_off": False,
            "clamped_mode": False,
            "last_checked_at": None,
            "status": "disabled",
            "counts": {"total": 0, "clean": 0, "actionable": 0, "error": 0},
            "items": [],
            "error": None,
        }

    root = Path(repo_root).expanduser().resolve()
    summary = up_mod.get_upstream_status_summary(root, exclude_private=exclude_private)

    watches_by_id: dict[str, dict[str, Any]] = {}
    watch_order: list[str] = []
    try:
        manifest = up_mod.load_upstream_watch_manifest(root, strict_boundaries=False)
        priv_pol = None
        if exclude_private:
            try:
                priv_pol = cns_privacy.load_privacy_policy(root)
            except Exception:
                priv_pol = None
        for w in manifest.get("watches") or []:
            if not isinstance(w, dict):
                continue
            wid = str(w.get("id") or "").strip()
            if not wid:
                continue
            if exclude_private and up_mod._is_watch_private(root, w, policy=priv_pol):
                continue
            watches_by_id[wid] = w
            watch_order.append(wid)
    except Exception:
        watches_by_id = {}
        watch_order = []

    entries = summary.get("entries") if isinstance(summary.get("entries"), dict) else {}
    ordered_ids = list(watch_order)
    for wid in sorted(entries.keys()):
        if wid not in watches_by_id:
            ordered_ids.append(wid)

    items: list[dict[str, Any]] = []
    for wid in ordered_ids:
        w = watches_by_id.get(wid) or {}
        ent = entries.get(wid) if isinstance(entries.get(wid), dict) else {}
        st_val = str(ent.get("status") or ("pending" if w else "checked_clean"))
        current_ver = str(
            ent.get("last_audited_version") or w.get("last_audited_version") or ""
        ).strip() or None
        latest_ver = str(ent.get("latest_seen_version") or "").strip() or None
        adapters_raw = w.get("owned_adapters") or []
        owned_adapters = [str(a) for a in adapters_raw if str(a or "").strip()]
        items.append(
            {
                "id": wid,
                "display_name": str(w.get("display_name") or wid),
                "source_type": str(w.get("source_type") or ""),
                "status": st_val,
                "actionable": st_val == "actionable_drift",
                "severity": str(w.get("severity") or "P2"),
                "current_version": current_ver,
                "last_audited_version": current_ver,
                "latest_version": latest_ver,
                "bump_kind": str(ent.get("bump_kind") or "none"),
                "reason": str(ent.get("reason") or ""),
                "matched_signals": [str(s) for s in (ent.get("matched_signals") or ())],
                "owned_adapters": owned_adapters,
                "last_card_id": None if exclude_private else ent.get("last_card_id"),
                "last_checked_at": _format_utc_iso_or_none(ent.get("last_checked_epoch")),
                "acked_at": ent.get("acked_at"),
                "acked_by": ent.get("acked_by"),
            }
        )

    enabled = bool(summary.get("enabled", False))
    actionable_count = int(summary.get("actionable_count") or 0)
    clean_count = int(summary.get("clean_count") or 0)
    error_count = int(summary.get("error_count") or 0)
    total_count = int(summary.get("watch_count") or len(items))
    raw_err = summary.get("error")
    clean_err = _strip_upstream_host_text(raw_err, root) if raw_err else None

    if clean_err:
        overall_status = "error"
    elif not enabled:
        overall_status = "disabled"
    elif actionable_count > 0:
        overall_status = "drift"
    elif error_count > 0:
        overall_status = "error"
    else:
        overall_status = "clean"

    last_checked_at = _format_utc_iso_or_none(summary.get("last_check_epoch"))
    if not last_checked_at:
        recent = summary.get("recent_checks") or []
        if isinstance(recent, list) and recent:
            last_rec = recent[-1]
            if isinstance(last_rec, dict) and last_rec.get("timestamp"):
                last_checked_at = str(last_rec["timestamp"])

    return {
        "ok": bool(summary.get("ok", True)),
        "enabled": enabled,
        "manifest_exists": bool(summary.get("manifest_exists", False)),
        "remediation_mode": str(summary.get("remediation_mode") or "report_only"),
        "check_interval_hours": int(summary.get("check_interval_hours") or 24),
        "include_prereleases": bool(summary.get("include_prereleases", False)),
        "clamped_off": bool(summary.get("clamped_off", False)),
        "clamped_mode": bool(summary.get("clamped_mode", False)),
        "last_checked_at": last_checked_at,
        "status": overall_status,
        "counts": {
            "total": total_count,
            "clean": clean_count,
            "actionable": actionable_count,
            "error": error_count,
        },
        "items": items,
        "error": clean_err,
    }


def site_snapshot(
    repo_root: Path | str,
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
    is_static_export: bool = False,
    epic_mod: Any | None = None,
    lite: bool = True,
    include_worktree_paths: bool = False,
    include_post_upgrade_notice: bool = True,
) -> dict[str, Any]:
    """Collect a Dashboard snapshot enriched with sanitized ``proof_readiness`` and execution timestamps."""
    eff_viewer = streams._resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_exclude_private = bool(
        eff_viewer.is_static_export or not eff_viewer.can_see("local_private")
    )
    eff_epic_mod = epic_mod
    if eff_epic_mod is None:
        try:
            import epic as eff_epic_mod  # type: ignore[no-redef]
        except ImportError:
            eff_epic_mod = None
    _cache_ctx = (
        streams._snapshot_scoped_caches(eff_epic_mod)
        if eff_epic_mod is not None
        else contextlib.nullcontext()
    )
    with cns_privacy.repo_scan_scope(), _cache_ctx:
        snapshot = streams.collect_repo_snapshot(
            repo_root,
            config_path=config_path,
            extra_streams_path=extra_streams_path,
            exclude_private=None,
            viewer=eff_viewer,
            epic_mod=eff_epic_mod,
            lite=lite,
            include_post_upgrade_notice=include_post_upgrade_notice,
        )
        if isinstance(snapshot.get("streams"), list) and snapshot["streams"]:
            try:
                _scfg_raw = cns_config.load_streams_config(
                    base_config_path=config_path,
                    extra_config_path=extra_streams_path,
                    repo_root=repo_root,
                )
                _raw_stream_entries = (
                    list(_scfg_raw.get("streams") or [])
                    + list(cns_privacy._load_all_configured_streams(repo_root))
                    + list(cns_privacy.list_private_streams(repo_root))
                )
                _blocked_sids: set[str] = set()
                for _re in _raw_stream_entries:
                    if not isinstance(_re, dict):
                        continue
                    _rsid = str(_re.get("id") or "").strip()
                    if not _rsid:
                        continue
                    if not _viewer_can_see_scope(eff_viewer, _effective_stream_entry_scope(_re)):
                        _blocked_sids.add(_rsid)
                if _blocked_sids:
                    snapshot["streams"] = [
                        _s
                        for _s in snapshot["streams"]
                        if not (isinstance(_s, dict) and str(_s.get("id") or "").strip() in _blocked_sids)
                    ]
            except Exception:  # noqa: BLE001 — fail closed on stream scope check error
                snapshot["streams"] = []
        snapshot = _sanitize_module_snapshots_for_privacy(snapshot, exclude_private=eff_exclude_private)
        snapshot = _attach_proof_readiness(
            snapshot,
            repo_root,
            exclude_private=eff_exclude_private,
            viewer=eff_viewer,
        )
        snapshot = _enrich_snapshot_execution_metadata(
            snapshot,
            epic_mod=eff_epic_mod,
            include_worktree_paths=include_worktree_paths,
            repo_root=repo_root,
            viewer=eff_viewer,
        )
        meta = snapshot.setdefault("meta", {})
        if isinstance(meta, dict):
            gov_flags = _compute_governance_runtime_flags(
                repo_root,
                snapshot=snapshot,
                config_path=config_path,
            )
            meta.setdefault("autopilot_enabled", gov_flags["autopilot_enabled"])
            meta.setdefault("governance_configured", gov_flags["governance_configured"])
            meta.setdefault("pending_human_decisions", gov_flags["pending_human_decisions"])
            meta.setdefault("finops_billing_mode", _resolve_repo_finops_billing_mode(repo_root))
        snapshot["orchestration"] = _collect_orchestration_snapshot(
            repo_root,
            snapshot=snapshot,
            epic_mod=eff_epic_mod,
            config_path=config_path,
            exclude_private=bool(eff_viewer.is_static_export),
            viewer=eff_viewer,
        )
        snapshot["whats_new"] = _build_whats_new_payload()
        snapshot["next_batch_summary"] = _build_next_batch_summary(
            repo_root,
            exclude_private=eff_exclude_private,
            viewer=eff_viewer,
            epic_mod=eff_epic_mod,
        )
        snapshot["upstream_watch"] = _collect_upstream_watch_summary(
            repo_root,
            exclude_private=exclude_private,
        )
    return snapshot


def render_site_html(
    snapshot: dict[str, Any],
    *,
    live_api_url: str | None = None,
    writable: bool = False,
    csrf_token: str | None = None,
    server_boot_id: str | None = None,
    repo_id: str | None = None,
    is_multi_repo: bool = False,
    portfolio: list[dict[str, Any]] | None = None,
    api_base: str = "",
    untrusted_forced_readonly: bool = False,
    trust_warnings: list[str] | None = None,
    cns_version: str | None = None,
) -> str:
    """Render the self-contained SwarmCNS Dashboard HTML document."""
    template = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    css = (ASSETS_DIR / "styles.css").read_text(encoding="utf-8")
    js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    meta = snapshot.get("meta") if isinstance(snapshot.get("meta"), dict) else {}
    repo_name = str(meta.get("repo_name") or "SwarmCNS Dashboard")
    page_title = html.escape(f"{repo_name} — SwarmCNS Dashboard", quote=True)

    is_live = bool(live_api_url)
    eff_forced_ro = bool(untrusted_forced_readonly or meta.get("untrusted_forced_readonly", False))
    is_write = bool(writable and live_api_url and not eff_forced_ro)
    eff_repo_id = str(repo_id or meta.get("repo_id") or "")
    eff_eos_version = str(cns_version or meta.get("cns_version") or CNS_VERSION)
    eff_trust_warnings = list(
        trust_warnings if trust_warnings is not None else (meta.get("trust_warnings") or [])
    )
    eff_api_base = str(api_base or "").rstrip("/")
    prefix = eff_api_base if eff_api_base else "/api"
    gov_flags = _compute_governance_runtime_flags(
        meta.get("repo_root"),
        snapshot=snapshot,
    )
    eff_autopilot_enabled = bool(meta.get("autopilot_enabled", gov_flags["autopilot_enabled"]))
    eff_governance_configured = bool(meta.get("governance_configured", gov_flags["governance_configured"]))
    try:
        eff_pending_decisions = int(meta.get("pending_human_decisions", gov_flags["pending_human_decisions"]) or 0)
    except (TypeError, ValueError):
        eff_pending_decisions = 0
    eff_reg_banner_dismissed = False
    eff_finops_auto_ingest_enabled = cns_config.DEFAULT_FINOPS_AUTO_INGEST_ENABLED
    eff_finops_auto_ingest_cooldown_minutes = cns_config.DEFAULT_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES
    eff_finops_billing_mode = "api"
    if meta.get("repo_root"):
        try:
            _rr_cfg = cns_config.load_repo_config(repo_root=Path(meta["repo_root"]))
            _fn_cfg = cns_config.load_finops_config(_rr_cfg)
            eff_finops_auto_ingest_enabled = bool(_fn_cfg.get("auto_ingest_enabled", False))
            eff_finops_auto_ingest_cooldown_minutes = int(
                _fn_cfg.get(
                    "auto_ingest_cooldown_minutes",
                    cns_config.DEFAULT_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES,
                )
            )
            eff_finops_billing_mode = _resolve_repo_finops_billing_mode(meta["repo_root"], cfg_dict=_rr_cfg)
        except Exception:
            eff_finops_auto_ingest_enabled = cns_config.DEFAULT_FINOPS_AUTO_INGEST_ENABLED
            eff_finops_auto_ingest_cooldown_minutes = cns_config.DEFAULT_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES
            eff_finops_billing_mode = "api"
    if is_live and meta.get("repo_root"):
        try:
            eff_reg_banner_dismissed = bool(
                cns_chat_store.load_settings(meta["repo_root"]).get("registration_banner_dismissed", False)
            )
        except Exception:
            eff_reg_banner_dismissed = False
    runtime_cfg = {
        "live_api": live_api_url,
        "writable": is_write,
        "csrf_token": csrf_token if is_live else None,
        "server_boot_id": server_boot_id if is_live else None,
        "cns_version": eff_eos_version,
        "state_api": f"{prefix}/state" if is_live else None,
        "check_updates_api": f"{prefix}/check-updates" if is_write else None,
        "repo_id": eff_repo_id,
        "is_multi_repo": bool(is_multi_repo),
        "portfolio": list(portfolio or []),
        "api_base": eff_api_base,
        "untrusted_forced_readonly": eff_forced_ro,
        "trust_warnings": eff_trust_warnings,
        "portfolio_api": "/api/portfolio" if is_live else None,
        "rules_check_api": f"{prefix}/rules-check" if is_live else None,
        "sentinels_api": f"{prefix}/sentinels" if is_live else None,
        "orchestrator_api": f"{prefix}/orchestrator" if is_live else None,
        "applications_api": f"{prefix}/board/applications" if is_live else None,
        "templates_api": f"{prefix}/templates" if is_live else None,
        "apply_blueprint_api": f"{prefix}/templates/apply-blueprint" if is_write else None,
        "action_api": f"{prefix}/action" if is_write else None,
        "reorder_api": f"{prefix}/card/reorder" if is_write else None,
        "card_reorder_api": f"{prefix}/card/reorder" if is_write else None,
        "quick_add_api": f"{prefix}/card/quick-add" if is_write else None,
        "card_quick_add_api": f"{prefix}/card/quick-add" if is_write else None,
        "card_edit_api": f"{prefix}/card/edit" if is_write else None,
        "card_comment_api": f"{prefix}/card/comment" if is_write else None,
        "card_reclaim_api": f"{prefix}/card/reclaim" if is_write else None,
        "card_attempts_api": f"{prefix}/card/attempts" if is_live else None,
        "card_rewind_api": f"{prefix}/card/rewind" if is_write else None,
        "dirty_diff_api": f"{prefix}/card/dirty-diff" if is_live else None,
        "dirty_diff_triage_api": f"{prefix}/card/dirty-diff/triage" if is_write else None,
        "worktrees_api": f"{prefix}/worktrees" if is_live else None,
        "worktrees_gc_api": f"{prefix}/worktrees/gc" if is_write else None,
        "finops_leaderboard_api": f"{prefix}/finops/leaderboard" if is_live else None,
        "finops_ingest_api": f"{prefix}/finops/ingest" if is_write else None,
        "finops_auto_ingest_enabled": eff_finops_auto_ingest_enabled,
        "finops_auto_ingest_cooldown_minutes": eff_finops_auto_ingest_cooldown_minutes,
        "finops_billing_mode": eff_finops_billing_mode,
        "doctor_notice_api": f"{prefix}/doctor/notice" if is_live else None,
        "recall_api": f"{prefix}/recall" if is_live else None,
        "recall_graph_api": f"{prefix}/recall/graph" if is_live else None,
        "wake_triggers_api": f"{prefix}/wake-triggers" if is_live else None,
        "card_wake_api": f"{prefix}/card/wake" if is_write else None,
        "card_snooze_api": f"{prefix}/card/snooze" if is_write else None,
        "inbox_promote_api": f"{prefix}/inbox/promote" if is_write else None,
        "inbox_route_api": f"{prefix}/inbox/route" if is_write else None,
        "inbox_drop_api": f"{prefix}/inbox/drop" if is_write else None,
        "bakeoffs_api": f"{prefix}/bakeoffs" if is_live else None,
        "privacy_streams_api": f"{prefix}/privacy/streams" if is_live else None,
        "card_move_private_api": f"{prefix}/card/move-to-private" if is_write else None,
        "replay_download_api": f"{prefix}/replay/download" if is_live else None,
        "replay_export_api": f"{prefix}/replay/export" if is_write else None,
        "stream_create_api": f"{prefix}/stream/create" if is_write else None,
        "stream_delete_api": f"{prefix}/stream/delete" if is_write else None,
        "streams_settings_api": f"{prefix}/streams/settings" if is_live else None,
        "card_status_api": f"{prefix}/card/status" if is_write else None,
        "doc_api": f"{prefix}/doc" if is_live else None,
        "chronology_api": f"{prefix}/chronology" if is_live else None,
        "chat_api": f"{prefix}/chat" if is_live else None,
        "chat_state_api": f"{prefix}/chat/state" if is_live else None,
        "chat_search_api": f"{prefix}/chat/search" if is_live else None,
        "chat_new_phase_api": f"{prefix}/chat/new-phase" if is_live else None,
        "settings_api": f"{prefix}/settings" if is_live else None,
        "detect_models_api": f"{prefix}/settings/detect-models" if is_live else None,
        "models_config_api": f"{prefix}/models/config" if is_live else None,
        "test_connection_api": f"{prefix}/settings/test-connection" if is_write else None,
        "transcript_api": f"{prefix}/transcript" if is_live else None,
        "board_api": f"{prefix}/board" if is_live else None,
        "board_post_api": f"{prefix}/board/post" if is_write else None,
        "board_ack_api": f"{prefix}/board/ack" if is_write else None,
        "board_moderate_api": f"{prefix}/board/moderate" if is_write else None,
        "board_identity_api": f"{prefix}/board/identity" if is_write else None,
        "board_governance_api": f"{prefix}/board/governance" if is_write else None,
        "board_device_api": f"{prefix}/board/device" if is_write else None,
        "board_invite_api": f"{prefix}/board/invite" if is_write else None,
        "board_kick_api": f"{prefix}/board/kick" if is_write else None,
        "board_search_api": f"{prefix}/board/search" if is_live else None,
        "board_archive_read_api": f"{prefix}/board/archive" if is_live else None,
        "board_pause_api": f"{prefix}/board/pause" if is_write else None,
        "board_resume_api": f"{prefix}/board/resume" if is_write else None,
        "board_archive_api": f"{prefix}/board/archive" if is_write else None,
        "autopilot_status_api": f"{prefix}/autopilot/status" if is_live else None,
        "autopilot_report_api": f"{prefix}/autopilot/report" if is_live else None,
        "autopilot_dry_run_api": f"{prefix}/autopilot/dry-run" if is_live else None,
        "autopilot_reporting_cadence_api": f"{prefix}/autopilot/reporting-cadence" if is_write else None,
        "autopilot_kill_switch_api": f"{prefix}/autopilot/kill-switch" if is_write else None,
        "autopilot_enabled": eff_autopilot_enabled,
        "governance_configured": eff_governance_configured,
        "pending_human_decisions": eff_pending_decisions,
        "governance_state_api": f"{prefix}/governance/state" if is_live else None,
        "governance_setup_api": f"{prefix}/governance/setup" if is_write else None,
        "governance_freeze_api": f"{prefix}/governance/freeze" if is_write else None,
        "governance_canary_unlock_api": f"{prefix}/governance/canary-unlock" if is_write else None,
        "governance_policy_studio_api": f"{prefix}/governance/policy-studio" if is_write else None,
        "governance_proposal_decide_api": f"{prefix}/governance/proposals/decide" if is_write else None,
        "external_skills_decide_api": f"{prefix}/governance/external-skills/decide" if is_write else None,
        "flight_recorder_api": f"{prefix}/flight-recorder" if is_live else None,
        "decision_rollback_preview_api": f"{prefix}/decisions/rollback-preview" if is_write else None,
        "decision_rollback_api": f"{prefix}/decisions/rollback" if is_write else None,
        "stall_remediate_api": f"{prefix}/streams/stall-remediate" if is_write else None,
        "cards_resume_human_api": f"{prefix}/cards/resume-human" if is_write else None,
        "cards_lifecycle_api": f"{prefix}/cards/lifecycle" if is_live else None,
        "cards_archive_api": f"{prefix}/cards/archive" if is_write else None,
        "cards_unarchive_api": f"{prefix}/cards/unarchive" if is_write else None,
        "cards_trash_api": f"{prefix}/cards/trash" if is_write else None,
        "cards_restore_api": f"{prefix}/cards/restore" if is_write else None,
        "cards_purge_api": f"{prefix}/cards/purge" if is_write else None,
        "intake_routes_api": f"{prefix}/intake/routes" if is_live else None,
        "gc_shipped_api": f"{prefix}/gc/shipped" if is_live else None,
        "gc_shipped_apply_api": f"{prefix}/gc/shipped" if is_write else None,
        "ambient_status_api": f"{prefix}/ambient/status" if is_live else None,
        "ambient_resolve_api": f"{prefix}/ambient/resolve" if is_write else None,
        "chains_status_api": f"{prefix}/chains/status" if is_live else None,
        "chains_control_api": f"{prefix}/chains/control" if is_write else None,
        "upstream_status_api": f"{prefix}/upstream/status" if is_live else None,
        "upstream_check_api": f"{prefix}/upstream/check" if is_write else None,
        "upstream_ack_api": f"{prefix}/upstream/ack" if is_write else None,
        "cloud_brief_api": f"{prefix}/card/cloud-brief" if is_live else None,
        "cloud_status_api": f"{prefix}/cloud/status" if is_live else None,
        "cloud_token_revoke_api": f"{prefix}/cloud/tokens/revoke" if is_write else None,
        "followons_api": f"{prefix}/followons" if is_live else None,
        "followons_add_api": f"{prefix}/followons/add" if is_write else None,
        "followons_resolve_api": f"{prefix}/followons/resolve" if is_write else None,
        "followons_promote_api": f"{prefix}/followons/promote" if is_write else None,
        "extension_tabs": _collect_extension_tabs_for_repo(meta.get("repo_root") or None) if is_live else [],
        "i18n_api": f"{prefix}/i18n" if is_live else None,
        "registration_banner_dismissed": eff_reg_banner_dismissed,
        "updates_portal_url": "https://updates.swarmcns.ai",
    }

    locales_meta = _load_i18n_locales_meta()
    en_catalog = _load_i18n_catalog("en") or {}
    i18n_bundles = _load_all_i18n_bundles(locales_meta) if not is_live else None

    rendered = template.replace("__EOS_PAGE_TITLE__", page_title)
    rendered = rendered.replace("__EOS_INLINE_CSS__", css)
    rendered = rendered.replace("__EOS_SNAPSHOT_JSON__", _safe_json_for_script(snapshot))
    rendered = rendered.replace("__EOS_LIVE_API_JSON__", _safe_json_for_script(live_api_url))
    rendered = rendered.replace("__EOS_RUNTIME_JSON__", _safe_json_for_script(runtime_cfg))
    rendered = rendered.replace("__EOS_I18N_META_JSON__", _safe_json_for_script(locales_meta, compact=True))
    rendered = rendered.replace("__EOS_I18N_EN_JSON__", _safe_json_for_script(en_catalog, compact=True))
    rendered = rendered.replace(
        "__EOS_I18N_BUNDLES_JSON__",
        _safe_json_for_script(i18n_bundles, compact=True) if i18n_bundles is not None else "null",
    )
    rendered = rendered.replace("__EOS_INLINE_JS__", js)
    return rendered


def build_site(
    repo_root: Path | str,
    output_dir: Path | str,
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
    is_static_export: bool = False,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Generate ``index.html`` and ``snapshot.json`` atomically in ``output_dir``."""
    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    eff_viewer = streams._resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_exclude_private = eff_viewer.is_static_export or eff_viewer.visible.issubset({"public"})

    snapshot = None
    with cns_config.bind_repo_root(repo_root):
        snapshot = site_snapshot(
            repo_root,
            config_path=config_path,
            extra_streams_path=extra_streams_path,
            exclude_private=eff_exclude_private,
            viewer=eff_viewer,
            is_static_export=eff_viewer.is_static_export,
            epic_mod=epic_mod,
            lite=False,
        )
    static_warnings: list[str] = []
    if not eff_exclude_private:
        priv_stream_count = sum(
            1
            for s in (snapshot.get("streams") or [])
            if isinstance(s, dict)
            and (
                _meta_flag_truthy(s.get("private"))
                or str(s.get("visibility") or "").strip().lower() in ("private", "local_private", "repo_private", "tracked")
            )
        )
        priv_item_count = sum(
            1
            for it in (snapshot.get("items") or [])
            if isinstance(it, dict)
            and (
                _meta_flag_truthy(it.get("private"))
                or str(it.get("visibility") or "").strip().lower() in ("private", "local_private", "repo_private", "tracked")
            )
        )
        if priv_stream_count or priv_item_count:
            warn_msg = (
                f"build_site(exclude_private=False) wrote {priv_stream_count} private/repo_private stream(s) "
                f"and {priv_item_count} private/repo_private item(s) to static site output {out.name}; "
                "use exclude_private=True or export_public_progress() before publishing."
            )
            static_warnings.append(warn_msg)
            logging.getLogger("cns_site").warning(warn_msg)
            warnings.warn(warn_msg, UserWarning, stacklevel=2)
    html_doc = render_site_html(snapshot, live_api_url=None, writable=False, csrf_token=None)
    index_path = atomic_write_text(out / "index.html", html_doc, encoding="utf-8")
    snapshot_path = atomic_write_json(out / "snapshot.json", snapshot, indent=2, ensure_ascii=False)
    return {
        "index_path": index_path,
        "snapshot_path": snapshot_path,
        "snapshot": snapshot,
        "warnings": static_warnings,
    }


class PublicExportHygieneError(ValueError):
    """Raised when a public progress export payload fails secret, PII, or local-path hygiene."""


_PUBLIC_HYGIENE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Email address / PII", cns_secret_patterns._EMAIL_RE),
    *cns_secret_patterns.SECRET_PATTERNS,
    ("Local macOS/Linux user home path", cns_secret_patterns.LOCAL_HOME_PATH_PATTERN),
    ("Local Windows user home path", re.compile(r"[A-Za-z]:\\\\Users\\\\[A-Za-z0-9._-]+\\\\")),
)

_FORBIDDEN_PUBLIC_KEYS: frozenset[str] = frozenset(
    {
        "repo_root",
        "board",
        "owner_inbox",
        "messages",
        "moderation_queue",
        "applications",
        "invites",
        "ops",
        "email",
        "git_emails",
        "contact",
        "phone",
        "ssh_pub_key",
        "token_hash",
        "source_visibility",
        "sender_email",
        "reply_to",
        "support_ticket_ref",
        "email_message_id",
        "private_policies",
        "policy_proposals",
        "mandate_audit",
        "shadow_audit",
        "flight_recorder",
        "decision_lineage",
        "crm_rules",
        "vip_list",
        "outreach_playbook",
        "crisis_playbook",
        "chains",
        "chain_runs",
        "followons",
        "followon_ledger",
        "strategy_digest",
    }
)


VALID_PUBLIC_STREAM_VISIBILITIES: tuple[str, ...] = ("public", "repo_private", "private", "ops")
_EXTENDED_PUBLIC_STRIP_VISIBILITIES: frozenset[str] = frozenset({"repo_private", "tracked", "local_private"})
VALID_PUBLIC_FIELD_CLASSES: tuple[str, ...] = (
    "public_summary",
    "ops_pii",
    "repo_root",
    "board",
    "owner_inbox",
    "module_artifact",
)
VALID_PUBLIC_MODULE_TYPES: tuple[str, ...] = (
    "core",
    "lean",
    "experiments",
    "ops",
    "releases",
    "theory",
)
VALID_PUBLIC_REPO_VISIBILITIES: tuple[str, ...] = ("public", "private")
VALID_PUBLIC_EXPORT_DECISIONS: tuple[str, ...] = ("include", "strip")


def evaluate_public_export_filter(
    stream_visibility: str,
    field_class: str,
    module_type: str,
    repo_visibility: str,
) -> str:
    """Pure finite decision function for ``export_public_progress`` field/stream filtering.

    Exported directly by ``scripts/export_cns_tables_to_lean.py`` into
    ``formal/lean/CnsFormal/PublicExportFilterMatrix.lean``.

    Invariants (unconditional strip regardless of visibility or module):
      - Private streams (``"private"``, ``"local_private"``, ``"repo_private"``, ``"tracked"``)
        and ops streams (``"ops"``).
      - Forbidden sensitive field classes: ``ops_pii``, ``repo_root``, ``board``, ``owner_inbox``.
      - ``ops`` module artifacts (``module_type == "ops"``).
    """
    if stream_visibility not in VALID_PUBLIC_STREAM_VISIBILITIES and stream_visibility not in _EXTENDED_PUBLIC_STRIP_VISIBILITIES:
        raise ValueError(f"Invalid stream_visibility: {stream_visibility!r}")
    if field_class not in VALID_PUBLIC_FIELD_CLASSES:
        raise ValueError(f"Invalid field_class: {field_class!r}")
    if module_type not in VALID_PUBLIC_MODULE_TYPES:
        raise ValueError(f"Invalid module_type: {module_type!r}")
    if repo_visibility not in VALID_PUBLIC_REPO_VISIBILITIES:
        raise ValueError(f"Invalid repo_visibility: {repo_visibility!r}")

    if stream_visibility in ("private", "ops", "repo_private", "tracked", "local_private"):
        return "strip"
    if field_class in ("ops_pii", "repo_root", "board", "owner_inbox"):
        return "strip"
    if module_type == "ops":
        return "strip"
    return "include"


VALID_PORTFOLIO_REPO_TRUST: tuple[str, ...] = ("trusted", "untrusted")
VALID_PORTFOLIO_HTTP_METHODS: tuple[str, ...] = ("get_head", "post", "other")
VALID_PORTFOLIO_ENDPOINT_CLASSES: tuple[str, ...] = ("read_query", "read_post", "mutating")
VALID_PORTFOLIO_GATE_DECISIONS: tuple[str, ...] = ("allow", "deny_403", "deny_405")


def evaluate_portfolio_http_gate(
    repo_trust: str,
    repo_writable: bool,
    http_method: str,
    endpoint_class: str,
    csrf_scope_match: bool,
    host_origin_valid: bool,
) -> str:
    """Pure finite decision function for Portfolio HTTP Host/Origin, Trust, Writable & CSRF gating.

    Exported directly by ``scripts/export_cns_tables_to_lean.py`` into
    ``formal/lean/CnsFormal/PortfolioHttpGateMatrix.lean``.

    Precedence (fail-closed):
      1. Invalid loopback ``Host`` or cross-origin ``Origin`` / ``Sec-Fetch-Site`` -> ``"deny_403"``.
      2. Disallowed HTTP methods (``other`` such as PUT/DELETE, or method/endpoint mismatch) -> ``"deny_405"``.
      3. ``get_head`` on ``read_query`` -> ``"allow"``.
      4. ``post`` on ``read_post`` (e.g. ``/api/rules-check``) -> ``"allow"`` iff ``csrf_scope_match``.
      5. ``post`` on ``mutating`` -> ``"deny_405"`` if untrusted or read-only;
         ``"deny_403"`` if CSRF token mismatches repo scope; else ``"allow"``.
    """
    if repo_trust not in VALID_PORTFOLIO_REPO_TRUST:
        raise ValueError(f"Invalid repo_trust: {repo_trust!r}")
    if http_method not in VALID_PORTFOLIO_HTTP_METHODS:
        raise ValueError(f"Invalid http_method: {http_method!r}")
    if endpoint_class not in VALID_PORTFOLIO_ENDPOINT_CLASSES:
        raise ValueError(f"Invalid endpoint_class: {endpoint_class!r}")

    if not host_origin_valid:
        return "deny_403"
    if http_method == "other":
        return "deny_405"
    if http_method == "get_head":
        return "allow" if endpoint_class == "read_query" else "deny_405"
    # http_method == "post"
    if endpoint_class == "read_query":
        return "deny_405"
    if endpoint_class == "read_post":
        return "allow" if csrf_scope_match else "deny_403"
    # endpoint_class == "mutating"
    if repo_trust == "untrusted" or not repo_writable:
        return "deny_405"
    if not csrf_scope_match:
        return "deny_403"
    return "allow"


def _find_forbidden_public_keys(obj: Any, *, prefix: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_s = str(k)
            path_s = f"{prefix}.{key_s}" if prefix else key_s
            if key_s in _FORBIDDEN_PUBLIC_KEYS:
                hits.append(f"Forbidden private/internal field {path_s!r}")
            hits.extend(_find_forbidden_public_keys(v, prefix=path_s))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(_find_forbidden_public_keys(item, prefix=f"{prefix}[{idx}]"))
    return hits


def check_public_secret_hygiene(
    payload: Any,
    *,
    repo_root: Path | str | None = None,
) -> list[str]:
    """Fail-closed scanner checking serialized public export JSON for secrets, PII, local paths, and private keys."""
    violations: list[str] = []
    if not isinstance(payload, str):
        violations.extend(_find_forbidden_public_keys(payload))
        serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    else:
        serialized = payload

    for label, pat in _PUBLIC_HYGIENE_PATTERNS:
        if pat.search(serialized):
            msg = f"Public export hygiene violation ({label})"
            if msg not in violations:
                violations.append(msg)

    for sh in cns_secret_patterns.scan_secrets(serialized):
        msg = f"Public export hygiene violation ({sh['label']})"
        if msg not in violations:
            violations.append(msg)

    if cns_secret_patterns.has_raw_credential(serialized):
        for pii_lbl, pii_pat in cns_secret_patterns.HARD_NEVER_COMMIT_PII_PATTERNS:
            if pii_pat.search(serialized):
                msg = f"Public export hygiene violation ({pii_lbl})"
                if msg not in violations:
                    violations.append(msg)

    if repo_root is not None:
        resolved = str(Path(repo_root).expanduser().resolve())
        if len(resolved) > 3 and resolved in serialized:
            violations.append("Public export hygiene violation (local repo_root path leaked)")
    return violations


def _sanitize_public_actor(raw_actor: Any) -> str:
    s = str(raw_actor or "").strip()
    if not s:
        return ""
    # Never leak email domains or filesystem paths in actor coloring slot
    if "@" in s:
        local_part = s.split("@", 1)[0].strip()
        return local_part if local_part and "/" not in local_part and "\\" not in local_part else ""
    if "/" in s or "\\" in s:
        return ""
    return s


def _extract_public_lean_burndown(modules_snap: dict[str, Any]) -> dict[str, Any]:
    lean_raw = modules_snap.get("lean")
    if not isinstance(lean_raw, dict):
        return {
            "available": False,
            "total_sorrys": 0,
            "proved_count": 0,
            "theorems_total": 0,
            "modules": [],
        }
    summary = lean_raw.get("summary") if isinstance(lean_raw.get("summary"), dict) else {}
    raw_mods = lean_raw.get("modules")
    if not isinstance(raw_mods, list):
        raw_mods = lean_raw.get("sorry_burndown") if isinstance(lean_raw.get("sorry_burndown"), list) else []
    mods_out: list[dict[str, Any]] = []
    for m in raw_mods:
        if not isinstance(m, dict):
            continue
        mods_out.append(
            {
                "name": str(m.get("name") or m.get("module") or m.get("file") or ""),
                "sorry_count": int(m.get("sorry_count") or m.get("sorrys") or 0),
                "proved_count": int(m.get("proved_count") or m.get("proved_decls") or 0),
                "total_decls": int(m.get("total_decls") or 0),
            }
        )
    total_sorrys = int(
        summary.get("sorry_count")
        if "sorry_count" in summary
        else (lean_raw.get("total_sorrys") or lean_raw.get("sorry_count") or 0)
    )
    proved_count = int(
        summary.get("proved_decls")
        if "proved_decls" in summary
        else (lean_raw.get("proved_count") or lean_raw.get("theorems_proved") or 0)
    )
    theorems_total = int(
        summary.get("total_decls")
        if "total_decls" in summary
        else (lean_raw.get("theorems_total") or lean_raw.get("total_theorems") or 0)
    )
    return {
        "available": True,
        "total_sorrys": total_sorrys,
        "proved_count": proved_count,
        "theorems_total": theorems_total,
        "modules": mods_out,
    }


def _extract_public_experiment_leaderboard(
    modules_snap: dict[str, Any],
    *,
    public_uids: set[str] | None = None,
    excluded_epic_ids: set[str] | None = None,
) -> dict[str, Any]:
    exp_raw = modules_snap.get("experiments")
    if not isinstance(exp_raw, dict):
        return {
            "available": False,
            "metric_name": "",
            "metric_direction": "",
            "entries": [],
        }
    raw_entries = exp_raw.get("leaderboard")
    if not isinstance(raw_entries, list):
        raw_entries = exp_raw.get("entries") if isinstance(exp_raw.get("entries"), list) else []
    entries_out: list[dict[str, Any]] = []
    first_metric_name = str(exp_raw.get("metric_name") or "").strip()
    first_metric_dir = str(exp_raw.get("metric_direction") or "").strip()
    for row in raw_entries:
        if not isinstance(row, dict):
            continue
        row_epic = str(row.get("epic") or row.get("epic_id") or "").strip()
        row_cid = str(row.get("card_id") or row.get("id") or "").strip()
        row_uid = str(row.get("uid") or (f"{row_epic}/{row_cid}" if row_epic and row_cid else "")).strip()
        if excluded_epic_ids and row_epic and row_epic in excluded_epic_ids:
            continue
        if public_uids is not None and row_uid and row_uid not in public_uids:
            continue
        m_name = str(row.get("metric_name") or first_metric_name or "").strip()
        m_dir = str(row.get("metric_direction") or first_metric_dir or "").strip()
        if m_name and not first_metric_name:
            first_metric_name = m_name
        if m_dir and not first_metric_dir:
            first_metric_dir = m_dir
        entries_out.append(
            {
                "card_id": row_cid,
                "epic_id": row_epic,
                "title": str(row.get("title") or ""),
                "metric_name": m_name,
                "metric_direction": m_dir,
                "baseline_value": row.get("baseline_value"),
                "candidate_value": row.get("candidate_value"),
                "keep_decision": str(row.get("keep_decision") or ""),
                "wave": row.get("wave"),
            }
        )
    return {
        "available": True,
        "metric_name": first_metric_name,
        "metric_direction": first_metric_dir,
        "entries": entries_out,
    }


def export_public_progress(
    repo_root: Path | str,
    out_dir: Path | str,
    *,
    with_embed: bool = False,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    epic_mod: Any | None = None,
    viewer: Any = None,
    scopes: Any = None,
) -> dict[str, Any]:
    """Export an allowlist-only, zero-PII ``public-status.json`` (+ optional embed bundle) atomically."""
    resolved_root = Path(repo_root).expanduser().resolve()
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    eff_viewer = streams._resolve_viewer_context(
        viewer=viewer,
        exclude_private=True,
        is_static_export=True,
        requested_scopes=scopes,
        default_exclude_private=True,
    )

    snapshot = streams.collect_repo_snapshot(
        resolved_root,
        config_path=config_path,
        extra_streams_path=extra_streams_path,
        exclude_private=True,
        viewer=eff_viewer,
        is_static_export=True,
        epic_mod=epic_mod,
        lite=True,
        include_post_upgrade_notice=False,
    )
    snapshot = _sanitize_module_snapshots_for_privacy(snapshot, exclude_private=True)

    raw_streams = snapshot.get("streams") if isinstance(snapshot.get("streams"), list) else []
    repo_vis = "private" if _meta_flag_truthy((snapshot.get("meta") or {}).get("private")) else "public"
    excluded_stream_ids: set[str] = set()
    for s in raw_streams:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "").strip()
        cat = str(s.get("category") or "").strip().lower()
        s_raw_vis = str(s.get("visibility") or "").strip().lower()
        if _meta_flag_truthy(s.get("private")) or s_raw_vis in ("private", "local_private"):
            s_vis = "private"
        elif s_raw_vis in ("repo_private", "tracked"):
            s_vis = "repo_private"
        elif cat == "ops" or sid.lower() == "ops":
            s_vis = "ops"
        else:
            s_vis = "public"
        mod_t = "ops" if (cat == "ops" or sid.lower() == "ops") else "core"
        if evaluate_public_export_filter(s_vis, "public_summary", mod_t, repo_vis) == "strip":
            if sid:
                excluded_stream_ids.add(sid)

    raw_epics = snapshot.get("epics") if isinstance(snapshot.get("epics"), list) else []
    excluded_epic_ids: set[str] = set()
    public_epics_by_id: dict[str, dict[str, Any]] = {}
    for ep in raw_epics:
        if not isinstance(ep, dict):
            continue
        ep_id = str(ep.get("id") or "").strip()
        sid = str(ep.get("stream_id") or "").strip()
        cat = str(ep.get("category") or "").strip().lower()
        ep_raw_vis = str(ep.get("visibility") or "").strip().lower()
        if _meta_flag_truthy(ep.get("private")) or sid in excluded_stream_ids or ep_raw_vis in ("private", "local_private"):
            ep_vis = "private"
        elif ep_raw_vis in ("repo_private", "tracked"):
            ep_vis = "repo_private"
        elif cat == "ops":
            ep_vis = "ops"
        else:
            ep_vis = "public"
        ep_mod_t = "ops" if cat == "ops" else "core"
        if evaluate_public_export_filter(ep_vis, "public_summary", ep_mod_t, repo_vis) == "strip":
            if ep_id:
                excluded_epic_ids.add(ep_id)
            continue
        if not ep_id:
            continue
        public_epics_by_id[ep_id] = ep

    raw_items = snapshot.get("items") if isinstance(snapshot.get("items"), list) else []
    public_cards: list[dict[str, Any]] = []
    public_uids: set[str] = set()
    epic_stage_counts: dict[str, dict[str, int]] = {eid: {} for eid in public_epics_by_id}
    epic_status_counts: dict[str, dict[str, int]] = {
        eid: {"todo": 0, "in_progress": 0, "blocked": 0, "done": 0, "deferred": 0, "ready": 0, "total": 0}
        for eid in public_epics_by_id
    }

    for item in raw_items:
        if not isinstance(item, dict) or item.get("item_kind") != "card":
            continue
        ep_id = str(item.get("epic_id") or "").strip()
        sid = str(item.get("stream_id") or "").strip()
        cat = str(item.get("category") or "").strip().lower()
        stage = str(item.get("stage") or "").strip()
        raw_vis = str(item.get("visibility") or "").strip().lower()
        item_disk_private = False
        raw_item_path = str(item.get("path") or "").strip()
        if raw_item_path:
            item_disk_private = _is_private_visibility_card_file(Path(raw_item_path), include_repo_private=True)
        is_item_private = _meta_flag_truthy(item.get("private")) or raw_vis in ("private", "local_private") or item_disk_private
        is_repo_private = raw_vis in ("repo_private", "tracked")
        if is_item_private or ep_id in excluded_epic_ids or sid in excluded_stream_ids:
            item_vis = "private"
        elif is_repo_private:
            item_vis = "repo_private"
        elif cat == "ops" or stage.upper() == "CRM":
            item_vis = "ops"
        else:
            item_vis = "public"
        item_mod_t = "ops" if (cat == "ops" or stage.upper() == "CRM") else "core"
        if evaluate_public_export_filter(item_vis, "public_summary", item_mod_t, repo_vis) == "strip":
            continue
        uid = str(item.get("uid") or "").strip()
        cid = str(item.get("id") or "").strip()
        if not uid or not cid:
            continue
        public_uids.add(uid)
        status_val = str(item.get("status") or "todo").strip().lower()
        eff_val = str(item.get("effective_status") or status_val).strip().lower()
        actor_val = _sanitize_public_actor(item.get("claimed_by") or item.get("agent") or "")
        public_cards.append(
            {
                "uid": uid,
                "id": cid,
                "epic_id": ep_id,
                "title": str(item.get("title") or cid),
                "status": status_val,
                "effective_status": eff_val,
                "stage": stage,
                "priority": int(item.get("priority") or 0),
                "card_kind": str(item.get("card_kind") or "task"),
                "is_bug": bool(item.get("is_bug", False)),
                "actor": actor_val,
                "depends_on": [str(d) for d in (item.get("depends_on") or []) if str(d)],
            }
        )
        if ep_id in epic_stage_counts and stage:
            epic_stage_counts[ep_id][stage] = epic_stage_counts[ep_id].get(stage, 0) + 1
        if ep_id in epic_status_counts:
            ec = epic_status_counts[ep_id]
            ec["total"] += 1
            if status_val in ec:
                ec[status_val] += 1
            if eff_val == "ready":
                ec["ready"] += 1

    # Filter card depends_on strictly to public card UIDs
    for card in public_cards:
        card["depends_on"] = [d for d in card["depends_on"] if d in public_uids]

    public_epics: list[dict[str, Any]] = []
    for ep_id, ep in public_epics_by_id.items():
        ec = epic_status_counts[ep_id]
        ep_total = ec["total"]
        ep_done = ec["done"]
        ep_pct = round((ep_done / ep_total) * 100.0, 1) if ep_total > 0 else 0.0
        ep_status = (
            "blocked" if ec["blocked"] > 0 else
            "in_progress" if ec["in_progress"] > 0 else
            "todo" if ec["todo"] > 0 else
            "done" if ep_done > 0 and ec["deferred"] == 0 else
            "deferred" if ec["deferred"] > 0 else "empty"
        )
        public_epics.append(
            {
                "id": ep_id,
                "title": str(ep.get("title") or ep_id),
                "epic_num": int(ep.get("epic_num") or 0),
                "stream_id": str(ep.get("stream_id") or ""),
                "status": ep_status,
                "execution_state": str(
                    ep.get("execution_state")
                    or (
                        "complete"
                        if ep_status == "done"
                        else (
                            "running"
                            if ec["in_progress"] > 0
                            else ("blocked" if ec["blocked"] > 0 else ("planned" if ec["done"] == 0 else "idle"))
                        )
                    )
                ),
                "counts": ec,
                "stage_counts": epic_stage_counts[ep_id],
                "completion_pct": ep_pct,
            }
        )

    raw_dag = snapshot.get("dag") if isinstance(snapshot.get("dag"), dict) else {}
    raw_nodes = raw_dag.get("nodes") if isinstance(raw_dag.get("nodes"), list) else []
    raw_edges = raw_dag.get("edges") if isinstance(raw_dag.get("edges"), list) else []

    public_nodes: list[dict[str, Any]] = []
    for node in raw_nodes:
        if not isinstance(node, dict):
            continue
        uid = str(node.get("uid") or "").strip()
        if uid not in public_uids:
            continue
        public_nodes.append(
            {
                "uid": uid,
                "id": str(node.get("id") or ""),
                "epic_id": str(node.get("epic_id") or ""),
                "epic_num": int(node.get("epic_num") or 0),
                "epic_title": str(node.get("epic_title") or ""),
                "title": str(node.get("title") or ""),
                "status": str(node.get("status") or "todo"),
                "effective_status": str(node.get("effective_status") or node.get("status") or "todo"),
                "stage": str(node.get("stage") or ""),
                "priority": int(node.get("priority") or 0),
                "is_bug": bool(node.get("is_bug", False)),
                "depth": int(node.get("depth") or 0),
                "in_degree": int(node.get("in_degree") or 0),
                "out_degree": int(node.get("out_degree") or 0),
                "critical_path": bool(node.get("critical_path", False)),
                "actor": _sanitize_public_actor(node.get("claimed_by") or ""),
            }
        )

    public_edges: list[dict[str, Any]] = []
    for edge in raw_edges:
        if not isinstance(edge, dict):
            continue
        src_u = str(edge.get("from") or "").strip()
        dst_u = str(edge.get("to") or "").strip()
        if src_u in public_uids and dst_u in public_uids:
            public_edges.append(
                {
                    "from": src_u,
                    "to": dst_u,
                    "rel": str(edge.get("rel") or "depends_on"),
                    "cross_epic": bool(edge.get("cross_epic", False)),
                }
            )

    total_cards = len(public_cards)
    done_cards = sum(1 for c in public_cards if c["status"] == "done")
    in_progress_cards = sum(1 for c in public_cards if c["status"] == "in_progress")
    blocked_cards = sum(1 for c in public_cards if c["status"] == "blocked")
    todo_cards = sum(1 for c in public_cards if c["status"] == "todo")
    deferred_cards = sum(1 for c in public_cards if c["status"] == "deferred")
    ready_cards = sum(1 for c in public_cards if c["effective_status"] == "ready")
    claimed_cards = sum(1 for c in public_cards if c["effective_status"] == "claimed")
    open_bugs = sum(1 for c in public_cards if c["is_bug"] and c["status"] not in ("done", "moved", "dropped"))

    meta = snapshot.get("meta") if isinstance(snapshot.get("meta"), dict) else {}
    modules_snap = snapshot.get("modules") if isinstance(snapshot.get("modules"), dict) else {}

    public_repo_id = str(meta.get("repo_id") or resolved_root.name)
    public_payload: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_id": cns_config.format_source_id(
            resolved_root,
            "public-export",
            repo_id=public_repo_id,
        ),
        "project": {
            "repo_id": public_repo_id,
            "title": str(meta.get("repo_name") or meta.get("repo_id") or resolved_root.name),
            "cns_version": str(meta.get("cns_version") or ""),
        },
        "velocity": {
            "total_cards": total_cards,
            "done": done_cards,
            "in_progress": in_progress_cards,
            "ready": ready_cards,
            "blocked": blocked_cards,
            "todo": todo_cards,
            "deferred": deferred_cards,
            "claimed": claimed_cards,
            "open_bugs": open_bugs,
            "completion_pct": round((done_cards / total_cards) * 100.0, 1) if total_cards > 0 else 0.0,
            "epics_total": len(public_epics),
            "epics_done": sum(1 for e in public_epics if e["status"] == "done"),
        },
        "epics": public_epics,
        "cards": public_cards,
        "progress_map": {
            "nodes": public_nodes,
            "edges": public_edges,
        },
        "lean_sorry_burndown": _extract_public_lean_burndown(modules_snap),
        "experiment_leaderboard": _extract_public_experiment_leaderboard(
            modules_snap,
            public_uids=public_uids,
            excluded_epic_ids=excluded_epic_ids,
        ),
    }

    hygiene_violations = check_public_secret_hygiene(public_payload, repo_root=resolved_root)
    if hygiene_violations:
        raise PublicExportHygieneError(
            "Refusing to write public-status.json: " + "; ".join(hygiene_violations)
        )

    status_path = atomic_write_json(out / "public-status.json", public_payload, indent=2, ensure_ascii=False)
    widget_path: Path | None = None
    embed_path: Path | None = None
    if with_embed:
        widget_src = (ASSETS_DIR / "cns-widget.js").read_text(encoding="utf-8")
        embed_src = (ASSETS_DIR / "embed.html").read_text(encoding="utf-8")
        widget_path = atomic_write_text(out / "cns-widget.js", widget_src, encoding="utf-8")
        embed_path = atomic_write_text(out / "embed.html", embed_src, encoding="utf-8")

    return {
        "status_path": status_path,
        "widget_path": widget_path,
        "embed_path": embed_path,
        "payload": public_payload,
    }


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _canonical_repo_slug(raw_name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", str(raw_name or "").strip().lower()).strip("-.")
    return cleaned or "repo"


def _evaluate_repo_trust(repo_root: Path, *, is_multi_repo: bool) -> tuple[bool, str, list[str]]:
    """Run startup ``cns_trust.verify_repo_security`` and determine forced read-only isolation."""
    if cns_trust is None:
        return (False, "unavailable", [])
    try:
        report = cns_trust.verify_repo_security(repo_root)
    except Exception as exc:  # noqa: BLE001
        return (True, "critical_failed", [f"Repository security check failed: {exc}"])
    trust_status = str(report.get("status") or "unknown")
    critical = [str(x) for x in (report.get("critical_findings") or []) if str(x).strip()]
    warnings = [str(x) for x in (report.get("warnings") or []) if str(x).strip()]
    trust_warnings = [*critical, *warnings]
    trust_pol = cns_trust.load_local_trust_policy(repo_root)
    has_vendored_eos_code = (
        (repo_root / "cns" / "epic.py").is_file()
        or (repo_root / "eos" / "epic.py").is_file()
    )
    trusted_runtime = cns_config.get_env("CNS_TRUSTED_RUNTIME", "EOS_TRUSTED_RUNTIME") == "1"
    is_mu = False
    try:
        is_mu = cns_config.is_multi_user_mode(cns_config.load_repo_config(repo_root=repo_root))
    except Exception:  # noqa: BLE001
        is_mu = False

    # In single-repo solo local mode (outside CNS_TRUSTED_RUNTIME=1), a digest difference
    # solely against the user's global ~/.eos/trusted/OFFICIAL_MANIFEST.json (e.g. during
    # local EOS development ahead of a version bump) surfaces as a warning without locking
    # out `site serve --writable`, whereas ANY local trap, manifest corruption, self-hash
    # tamper, multi-repo portfolio entry, multi-user repo, or trusted-runtime run still
    # enforces fail-closed read-only isolation.
    def _is_only_local_ref_manifest_skew(findings: list[str]) -> bool:
        return bool(findings) and all(
            "official local reference manifest" in f.lower() for f in findings
        )

    forced_ro = False
    if not report.get("ok", True) or trust_status == "critical_failed" or critical:
        if (
            not is_multi_repo
            and not is_mu
            and not trusted_runtime
            and not bool(trust_pol.get("untrusted"))
            and _is_only_local_ref_manifest_skew(critical)
        ):
            forced_ro = False
        else:
            forced_ro = True
    elif is_multi_repo:
        if bool(trust_pol.get("untrusted")):
            forced_ro = True
        elif has_vendored_eos_code and not bool(report.get("manifest_verified")):
            forced_ro = True
        elif (
            trusted_runtime
            and (is_mu or bool(trust_pol.get("joined_multi_user")))
            and not bool(trust_pol.get("repo_verified_ok"))
        ):
            forced_ro = True
    return (forced_ro, trust_status, trust_warnings)


def _matches_writable_selector(
    repo_id: str,
    raw_repo_id: str,
    repo_root: Path,
    selectors: list[str] | set[str],
) -> bool:
    norm_id = repo_id.lower()
    norm_raw = raw_repo_id.strip().lower()
    norm_dir = repo_root.name.strip().lower()
    resolved_str = str(repo_root)
    for item in selectors:
        tok = str(item or "").strip()
        if not tok:
            continue
        low = tok.lower()
        if low in (norm_id, norm_raw, norm_dir) or _canonical_repo_slug(tok) == norm_id:
            return True
        if tok == resolved_str:
            return True
        try:
            if Path(tok).expanduser().resolve() == repo_root:
                return True
        except OSError:
            pass
    return False


def _collect_orchestrator_payload(
    repo_root: Path,
    *,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
) -> dict[str, Any]:
    default_payload: dict[str, Any] = {
        "ok": False,
        "enabled": False,
        "mode": "off",
        "zero_overhead": True,
        "effective_policy": {},
        "circuit_breaker": {},
        "recent_adjudications": [],
        "recent_skeptic_audits": [],
        "pending_escalations": [],
    }
    if cns_orchestrator is None:
        return default_payload
    try:
        raw_orch = cns_orchestrator.orchestrator_status(repo_root)
        if isinstance(raw_orch, dict):
            out = dict(raw_orch)
            pol_obj = out.get("policy") if isinstance(out.get("policy"), dict) else {}
            out.setdefault("effective_policy", pol_obj)
            out.setdefault(
                "circuit_breaker",
                pol_obj.get("circuit_breaker") if isinstance(pol_obj.get("circuit_breaker"), dict) else {},
            )
            out.setdefault("recent_adjudications", [])
            out.setdefault("recent_skeptic_audits", [])
            out.setdefault("pending_escalations", [])
            return streams.filter_orchestrator_for_private(
                repo_root,
                out,
                exclude_private=exclude_private,
                viewer=viewer,
                scopes=scopes,
            )
    except Exception:  # noqa: BLE001
        pass
    return default_payload


def _sanitize_kill_switch_payload(raw_ks: dict[str, Any] | None) -> dict[str, Any]:
    ks = dict(raw_ks or {})
    ks.pop("path", None)
    reason_txt = str(ks.get("reason") or "")
    clear_reason_txt = str(ks.get("clear_reason") or "")
    if cns_rewind is not None:
        reason_txt = cns_rewind.strip_host_paths(reason_txt)
        clear_reason_txt = cns_rewind.strip_host_paths(clear_reason_txt)
    ks["reason"] = reason_txt
    ks["clear_reason"] = clear_reason_txt
    return {
        "schema_version": int(ks.get("schema_version") or 1),
        "active": bool(ks.get("active", False)),
        "exists": bool(ks.get("exists", False)),
        "corrupted": bool(ks.get("corrupted", False)),
        "is_symlink": bool(ks.get("is_symlink", False)),
        "actor": str(ks.get("actor") or ""),
        "reason": str(ks.get("reason") or ""),
        "triggered_at": ks.get("triggered_at"),
        "grace_seconds": float(ks.get("grace_seconds") or 5.0),
        "cleared_by": str(ks.get("cleared_by") or ""),
        "cleared_at": ks.get("cleared_at"),
        "clear_reason": str(ks.get("clear_reason") or ""),
        "terminated": list(ks.get("terminated") or []),
        "escalated_sigkill": list(ks.get("escalated_sigkill") or []),
        "skipped_unmanaged": list(ks.get("skipped_unmanaged") or []),
        "elapsed_ms": float(ks.get("elapsed_ms") or 0.0),
        "updated_at": ks.get("updated_at"),
    }


_SCOPE_CONFLICT = "__cns_scope_conflict__"


def _viewer_can_see_scope(viewer: Any, scope_id: str | None) -> bool:
    """Return False for ``None`` or ``_SCOPE_CONFLICT``; never expose boundary conflicts."""
    if not scope_id or scope_id == _SCOPE_CONFLICT:
        return False
    return bool(viewer.can_see(scope_id))


def _meta_flag_truthy(val: Any) -> bool:
    """Return True for explicit truthy metadata flags (``True``, ``"true"``, ``"yes"``, ``"1"``)."""
    if isinstance(val, bool):
        return val
    return isinstance(val, str) and val.strip().lower() in ("true", "yes", "1")


def _clamp_meta_explicit_scope(
    meta: Mapping[str, Any] | None,
    *,
    extra_scope: str | None = None,
    explicit_private: bool = False,
    include_private_key: bool = True,
) -> str:
    """Strictly clamp all explicit scope, visibility, and private flags on ``meta``.

    Preserves ``_SCOPE_CONFLICT`` for incomparable cross-boundary pairs (e.g.
    ``scope_id: mount:vault`` + ``private: true`` or ``scope_id: mount:alpha`` +
    ``visibility: mount:beta``) instead of collapsing them to ``local_private``.
    """
    import cns_storage_git as _cs_git_m  # noqa: PLC0415

    eff = "public"
    if extra_scope:
        ex_raw = str(extra_scope).strip()
        if ex_raw:
            ex_val = (
                _SCOPE_CONFLICT
                if ex_raw == _SCOPE_CONFLICT
                else _cs_git_m.normalize_scope_id(ex_raw.lower())
            )
            eff = _cs_git_m._clamp_boundary_scope(eff, ex_val)
    if isinstance(meta, Mapping):
        raw_scope = meta.get("scope_id")
        if raw_scope is not None:
            sc_raw = str(raw_scope).strip()
            if sc_raw:
                sc_val = (
                    _SCOPE_CONFLICT
                    if sc_raw == _SCOPE_CONFLICT
                    else _cs_git_m.normalize_scope_id(sc_raw.lower())
                )
                eff = _cs_git_m._clamp_boundary_scope(eff, sc_val)
        raw_vis = meta.get("_normalized_visibility")
        if raw_vis is None:
            raw_vis = meta.get("visibility")
        vis_str = "private" if raw_vis is True else str(raw_vis or "").strip().lower()
        if vis_str:
            if vis_str == "public":
                vis_scope = "public"
            elif vis_str in ("repo_private", "tracked"):
                vis_scope = "repo_private"
            elif vis_str.startswith(("mount:", "tenant:", "stream:")):
                vis_scope = vis_str
            elif vis_str in ("local_private", "private", "true", "yes", "1"):
                vis_scope = "local_private"
            else:
                vis_scope = "local_private"
            eff = _cs_git_m._clamp_boundary_scope(eff, vis_scope)
        stream_raw = str(meta.get("stream") or "").strip().lower()
        if (
            (include_private_key and _meta_flag_truthy(meta.get("private")))
            or _meta_flag_truthy(meta.get("is_private"))
            or _meta_flag_truthy(meta.get("local_private"))
            or stream_raw == "private"
        ):
            eff = _cs_git_m._clamp_boundary_scope(eff, "local_private")
    if explicit_private:
        eff = _cs_git_m._clamp_boundary_scope(eff, "local_private")
    return eff


def _effective_stream_entry_scope(entry: Mapping[str, Any]) -> str:
    """Compute cross-boundary stream scope without collapsing isolated conflicts to ``local_private``."""
    return _clamp_meta_explicit_scope(entry)


def _load_merged_sidecar_scope_map(repo_root: Path) -> tuple[bool, dict[str, str]]:
    """Monotonically merge ``.eos-local/`` and ``.cns-local/`` ``storage_scopes_default.json``.

    Returns ``(True, merged_map)`` when all present sidecars are regular non-symlink valid JSON
    objects, or ``(False, {})`` on symlinked directory/file, read failure, or corrupt JSON so
    callers fail closed.
    """
    import cns_storage_git as _cs_git  # noqa: PLC0415

    merged: dict[str, str] = {}
    try:
        repo_res = repo_root.resolve()
    except OSError:
        return False, {}
    for dname in (".eos-local", ".cns-local"):
        ldir = repo_res / dname
        if os.path.islink(str(ldir)):
            return False, {}
        if not ldir.is_dir():
            continue
        sc_p = ldir / "storage_scopes_default.json"
        if os.path.islink(str(sc_p)):
            return False, {}
        if not sc_p.exists():
            continue
        if not sc_p.is_file():
            return False, {}
        try:
            raw_bytes, _st = _cs_git._read_regular_nofollow(
                sc_p,
                max_bytes=16 * 1024 * 1024,
                ref_uri=f"cns://git_plain/default/{dname}/storage_scopes_default.json",
            )
            decoded = json.loads(raw_bytes.decode("utf-8"))
        except Exception:  # noqa: BLE001 — fail closed on unreadable/corrupt/symlinked sidecar
            return False, {}
        if not isinstance(decoded, dict):
            return False, {}
        raw_entries = (
            decoded["scopes"]
            if (
                "scopes" in decoded
                and isinstance(decoded.get("scopes"), dict)
                and set(decoded.keys()) <= {"version", "scopes"}
            )
            else decoded
        )
        for k, v in raw_entries.items():
            if not isinstance(k, str) or not k.strip() or "\x00" in k:
                return False, {}
            norm_k = k.replace("\\", "/").strip("/")
            if not norm_k or any(seg in ("", ".", "..") for seg in norm_k.split("/")):
                return False, {}
            if not isinstance(v, str) or not v.strip():
                return False, {}
            v_low = v.strip().lower()
            if not _cs_git.is_valid_scope_id(v_low):
                return False, {}
            prev = merged.get(norm_k)
            merged[norm_k] = _cs_git._clamp_boundary_scope(prev, v_low) if prev is not None else v_low
    return True, merged


def _sidecar_scope_lookup(sidecar_map: Mapping[str, str], rel_posix: str) -> str | None:
    """Look up ``rel_posix`` (and ``_cns/`` <-> ``_eos/`` alternate) monotonically in ``sidecar_map``."""
    if not sidecar_map or not rel_posix:
        return None
    import cns_storage_git as _cs_git  # noqa: PLC0415

    norm = rel_posix.replace("\\", "/").strip("/")
    hit = sidecar_map.get(norm)
    alt: str | None = None
    if "/_cns/" in norm:
        alt = sidecar_map.get(norm.replace("/_cns/", "/_eos/", 1))
    elif "/_eos/" in norm:
        alt = sidecar_map.get(norm.replace("/_eos/", "/_cns/", 1))
    if hit and alt:
        if hit == _SCOPE_CONFLICT or alt == _SCOPE_CONFLICT:
            return _SCOPE_CONFLICT
        return _cs_git._clamp_boundary_scope(
            _cs_git.normalize_scope_id(hit), _cs_git.normalize_scope_id(alt)
        )
    raw = hit or alt
    if not raw:
        return None
    return _SCOPE_CONFLICT if raw == _SCOPE_CONFLICT else _cs_git.normalize_scope_id(raw)


def _narrow_epic_scope_with_sidecar(
    repo_res: Path,
    ep_root: Path,
    ep_scope: str,
    sidecar_map: Mapping[str, str] | None,
    *,
    ep_md: Path | None = None,
    meta_dir: Path | None = None,
    cs_git_mod: Any = None,
) -> str:
    """Monotonically narrow ``ep_scope`` using epic-level entries in ``sidecar_map``."""
    if not sidecar_map:
        return ep_scope
    _cs_git = cs_git_mod
    if _cs_git is None:
        import cns_storage_git as _cs_git  # noqa: PLC0415
    eff_scope = ep_scope
    rel_cands: list[str] = []
    seen_rels: set[str] = set()

    def _add_rel_cand(rel_posix: str) -> None:
        norm = rel_posix.replace("\\", "/").strip("/")
        if norm and norm not in seen_rels:
            seen_rels.add(norm)
            rel_cands.append(norm)

    try:
        ep_res = ep_root.resolve()
        if ep_res.is_relative_to(repo_res):
            ep_rel = ep_res.relative_to(repo_res).as_posix()
            _add_rel_cand(ep_rel)
            _add_rel_cand(f"{ep_rel}/_cns/EPIC.md")
            _add_rel_cand(f"{ep_rel}/_eos/EPIC.md")
            _add_rel_cand(f"{ep_rel}/EPIC.md")
        for p_cand in (ep_md, (meta_dir / "EPIC.md") if meta_dir is not None else None):
            if p_cand is None:
                continue
            cand_res = p_cand.resolve()
            if cand_res.is_relative_to(repo_res):
                _add_rel_cand(cand_res.relative_to(repo_res).as_posix())
    except OSError:
        return _SCOPE_CONFLICT
    for rel_posix in rel_cands:
        try:
            sc_val = _sidecar_scope_lookup(sidecar_map, rel_posix)
        except Exception:  # noqa: BLE001 — fail closed on invalid sidecar scope token
            return _SCOPE_CONFLICT
        if sc_val:
            eff_scope = _cs_git._clamp_boundary_scope(eff_scope, sc_val)
    return eff_scope


def _is_truthy_priv_flag(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in ("true", "yes", "1")
    return bool(val)


def _text_mentions_blocked_scope(
    text: Any,
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
    private_card_uids: set[str],
    private_only_card_ids: set[str],
) -> bool:
    s = str(text or "")
    if not s:
        return False
    if _is_autopilot_ref_private(s, private_epic_names, private_rel_prefixes, block_local_dotdirs=False):
        return True
    for uid in private_card_uids:
        if uid and uid in s:
            return True
    for cid in private_only_card_ids:
        if cid and re.search(rf"(?<![A-Za-z0-9_-]){re.escape(cid)}(?![A-Za-z0-9_-])", s):
            return True
    return False


def _blocked_chat_message_ids(
    messages: Any,
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
    private_card_uids: set[str],
    private_only_card_ids: set[str],
) -> set[str]:
    """Identify blocked chat message IDs, including the paired assistant reply for a blocked user turn."""
    blocked_ids: set[str] = set()
    drop_next_assistant = False
    for m in messages or ():
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "")
        role = str(m.get("role") or "").lower()
        txt = str(m.get("text") or "")
        props_txt = json.dumps(m.get("proposals") or [], ensure_ascii=False) if m.get("proposals") else ""
        hit = _text_mentions_blocked_scope(
            txt, private_epic_names, private_rel_prefixes, private_card_uids, private_only_card_ids
        ) or (
            bool(props_txt)
            and _text_mentions_blocked_scope(
                props_txt, private_epic_names, private_rel_prefixes, private_card_uids, private_only_card_ids
            )
        )
        if role == "assistant" and drop_next_assistant:
            if mid:
                blocked_ids.add(mid)
            drop_next_assistant = False
            continue
        drop_next_assistant = False
        if hit:
            if mid:
                blocked_ids.add(mid)
            if role == "user":
                drop_next_assistant = True
    return blocked_ids


def _scrub_blocked_scope_text(
    text: Any,
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
    private_card_uids: set[str] | None = None,
    private_only_card_ids: set[str] | None = None,
) -> str:
    s = str(text or "")
    if not s:
        return ""
    for prefix in sorted({p for p in private_rel_prefixes if p}, key=len, reverse=True):
        s = s.replace(prefix, "[redacted]")
    for uid in sorted({u for u in (private_card_uids or ()) if u}, key=len, reverse=True):
        s = s.replace(uid, "[redacted]")
    for ep_name in sorted({n for n in private_epic_names if n}, key=len, reverse=True):
        s = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(ep_name)}(?![A-Za-z0-9_])", "[redacted]", s)
    for cid in sorted({c for c in (private_only_card_ids or ()) if c}, key=len, reverse=True):
        s = re.sub(rf"(?<![A-Za-z0-9_-]){re.escape(cid)}(?![A-Za-z0-9_-])", "[redacted]", s)
    return s


def _scrub_blocked_refs_in_payload(
    payload: Any,
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
    private_card_uids: set[str] | None = None,
    private_only_card_ids: set[str] | None = None,
) -> Any:
    if not (private_epic_names or private_rel_prefixes or private_card_uids or private_only_card_ids):
        return payload
    if isinstance(payload, str):
        return _scrub_blocked_scope_text(
            payload, private_epic_names, private_rel_prefixes, private_card_uids, private_only_card_ids
        )
    if isinstance(payload, list):
        return [
            _scrub_blocked_refs_in_payload(
                x, private_epic_names, private_rel_prefixes, private_card_uids, private_only_card_ids
            )
            for x in payload
        ]
    if isinstance(payload, dict):
        return {
            k: _scrub_blocked_refs_in_payload(
                v, private_epic_names, private_rel_prefixes, private_card_uids, private_only_card_ids
            )
            for k, v in payload.items()
        }
    return payload


def _collect_autopilot_private_scope(
    repo_root: Path,
    epic_mod: Any | None = None,
    *,
    viewer: Any = None,
) -> tuple[set[str], list[str], set[str], set[str]]:
    """Return ``(blocked_epic_names, blocked_rel_prefixes, blocked_card_uids, blocked_only_card_ids)``.

    When ``viewer`` is provided, only epics/cards/paths blocked for ``viewer`` (consulting both
    ``.eos-local/`` and ``.cns-local/`` ``storage_scopes_default.json``, failing closed on
    symlinked or corrupt sidecars) are returned.
    """
    priv_epics, priv_rels, private_card_uids, priv_only_cids, _iso = _collect_autopilot_scope_index(
        repo_root, epic_mod=epic_mod, viewer=viewer
    )
    return priv_epics, priv_rels, private_card_uids, priv_only_cids


def _has_symlink_epic_meta_dir(cand: Path) -> bool:
    """Return True when ``cand/_cns`` or ``cand/_eos`` is a symlink (including dangling)."""
    for m in ("_cns", "_eos"):
        try:
            if (cand / m).is_symlink():
                return True
        except OSError:
            return True
    return False


def _is_discoverable_epic_dir(cand: Path) -> bool:
    """Return True when ``cand`` has a ``_cns``/``_eos`` dir (incl. symlinks) with EPIC.md, work/, or STATE.md."""
    try:
        if cand.is_symlink() or not cand.is_dir():
            return False
    except OSError:
        return False
    for m in ("_cns", "_eos"):
        meta = cand / m
        try:
            if meta.is_symlink():
                return True
            if not meta.is_dir():
                continue
            ep_md = meta / "EPIC.md"
            st_md = meta / "STATE.md"
            if (
                ep_md.is_file()
                or ep_md.is_symlink()
                or (meta / "work").is_dir()
                or st_md.is_file()
                or st_md.is_symlink()
            ):
                return True
        except OSError:
            continue
    return False


def _discover_extra_epics_for_scope(
    resolved_root: Path,
    eff_epic_mod: Any,
    *,
    seen_roots: set[Path],
    cfg_streams: list[dict[str, Any]] | None = None,
    mount_scope_roots: list[tuple[Path, str]] | None = None,
    mount_scope_ok: bool = True,
    extra_rel_paths: list[str] | None = None,
    out_symlink_epics: list[Path] | None = None,
) -> list[Any]:
    """Discover work-only, absent-EPIC.md, and symlinked-meta/EPIC.md epics in streams/mounts/private roots."""
    extras: list[Any] = []
    skip_base = set(cns_board._SCAN_SKIP_DIRS)
    if out_symlink_epics is not None and _has_symlink_epic_meta_dir(resolved_root):
        if resolved_root not in out_symlink_epics:
            out_symlink_epics.append(resolved_root)

    def _add_ep(cand: Path) -> None:
        try:
            res_c = cand.resolve()
        except OSError:
            return
        if not res_c.is_relative_to(resolved_root):
            return
        if not _is_discoverable_epic_dir(res_c):
            return
        if out_symlink_epics is not None and _has_symlink_epic_meta_dir(res_c):
            if res_c not in out_symlink_epics:
                out_symlink_epics.append(res_c)
        if res_c in seen_roots:
            return
        try:
            extras.append(eff_epic_mod.load_epic(res_c))
            seen_roots.add(res_c)
        except Exception:  # noqa: BLE001
            pass

    def _walk_epics(
        base_dir: Path,
        *,
        max_depth: int = 4,
        skip_examples: bool = True,
        skip_local_dotdirs: bool = False,
    ) -> None:
        try:
            if base_dir.is_symlink() or not base_dir.is_dir():
                return
            res_base = base_dir.resolve()
            if not res_base.is_relative_to(resolved_root):
                return
        except OSError:
            return
        skip_dirs = set(skip_base)
        if skip_examples:
            skip_dirs.add("examples")
        if skip_local_dotdirs:
            skip_dirs.update((".cns-local", ".eos-local"))
        base_depth = len(res_base.parts)
        for dirpath, dirnames, _filenames in os.walk(res_base, followlinks=False):
            cur = Path(dirpath)
            try:
                res_cur = cur.resolve()
            except OSError:
                dirnames[:] = []
                continue
            if not res_cur.is_relative_to(resolved_root):
                dirnames[:] = []
                continue
            if res_cur != resolved_root and (res_cur / ".git").exists():
                dirnames[:] = []
                continue
            if res_cur != resolved_root and _is_discoverable_epic_dir(res_cur):
                _add_ep(res_cur)
                dirnames[:] = [
                    d
                    for d in sorted(dirnames)
                    if d not in skip_dirs and d not in ("_cns", "_eos") and not (cur / d).is_symlink()
                ]
                continue
            if len(res_cur.parts) - base_depth >= max_depth:
                dirnames[:] = []
                continue
            dirnames[:] = [
                d
                for d in sorted(dirnames)
                if d not in skip_dirs and not (cur / d).is_symlink()
            ]

    for base in cns_board._active_card_search_roots(resolved_root):
        if base != resolved_root and _is_discoverable_epic_dir(base):
            _add_ep(base)
        elif base.is_dir() and base.is_relative_to(resolved_root):
            _walk_epics(
                base,
                max_depth=4,
                skip_examples=True,
                skip_local_dotdirs=(base == resolved_root),
            )

    for rel_p in extra_rel_paths or ():
        raw_base = resolved_root / rel_p
        try:
            if raw_base.is_symlink() or not raw_base.is_dir():
                continue
            base_dir = raw_base.resolve()
        except OSError:
            continue
        if not base_dir.is_relative_to(resolved_root):
            continue
        if base_dir != resolved_root and _is_discoverable_epic_dir(base_dir):
            _add_ep(base_dir)
        else:
            _walk_epics(
                base_dir,
                max_depth=6,
                skip_examples=("examples" not in Path(rel_p).parts),
                skip_local_dotdirs=(base_dir == resolved_root),
            )

    for st in cfg_streams or ():
        if not isinstance(st, dict):
            continue
        kind = str(st.get("kind") or "epics_dir")
        try:
            max_depth = int(st.get("max_depth", 4) or 4)
        except (TypeError, ValueError):
            max_depth = 4
        for rel_p in cns_privacy._stream_paths(st, resolved_root):
            raw_cand = resolved_root / str(rel_p)
            try:
                if raw_cand.is_symlink():
                    continue
                cand = raw_cand.resolve()
            except OSError:
                continue
            if not cand.is_relative_to(resolved_root):
                continue
            if cand != resolved_root and _is_discoverable_epic_dir(cand):
                _add_ep(cand)
            elif cand.is_dir() and kind in ("epics_dir", "cns_epics", "epics_list"):
                _walk_epics(
                    cand,
                    max_depth=max_depth,
                    skip_examples=("examples" not in Path(str(rel_p)).parts),
                    skip_local_dotdirs=(cand == resolved_root),
                )

    if mount_scope_ok and mount_scope_roots:
        for mr, _m_sc in mount_scope_roots:
            try:
                mr_res = mr.resolve()
            except OSError:
                continue
            if not mr_res.is_relative_to(resolved_root):
                continue
            if mr_res != resolved_root and _is_discoverable_epic_dir(mr_res):
                _add_ep(mr_res)
            elif mr_res.is_dir():
                _walk_epics(
                    mr_res,
                    max_depth=4,
                    skip_examples=True,
                    skip_local_dotdirs=(mr_res == resolved_root),
                )

    return extras


def _collect_autopilot_scope_index(
    repo_root: Path,
    epic_mod: Any | None = None,
    *,
    viewer: Any = None,
) -> tuple[
    set[str],
    list[str],
    set[str],
    set[str],
    tuple[set[str], list[str], set[str], set[str]],
]:
    """Return blocked scope sets plus visible isolated-scope (non-core) anchor sets for ``viewer``."""
    import cns_storage_git as _cs_git  # noqa: PLC0415

    cs = streams._storage_spi()
    resolved_root = repo_root.expanduser().resolve()
    viewer_is_static = bool(getattr(viewer, "is_static_export", False)) if viewer is not None else False
    viewer_sees_lp = bool(viewer is not None and not viewer_is_static and viewer.can_see("local_private"))
    restrict_local_dotdirs = viewer is None or not viewer_sees_lp
    track_iso_anchors = bool(
        viewer is not None
        and not viewer_is_static
        and not viewer_sees_lp
        and _viewer_has_isolated_scope(viewer)
    )

    sc_ok, sidecar_map = _load_merged_sidecar_scope_map(resolved_root)
    mnt_ok, mount_scope_roots = _load_mount_scope_roots(resolved_root)
    fail_closed = (not sc_ok) or (not mnt_ok)

    def _is_scope_blocked(eff_scope: str) -> bool:
        if not eff_scope or eff_scope == _SCOPE_CONFLICT:
            return True
        norm = _cs_git.normalize_scope_id(eff_scope)
        if viewer is None:
            return norm != "public"
        if viewer_is_static and norm != "public":
            return True
        return not _viewer_can_see_scope(viewer, norm)

    def _is_visible_isolated_scope(eff_scope: str) -> bool:
        if not track_iso_anchors or not eff_scope or eff_scope == _SCOPE_CONFLICT:
            return False
        norm = _cs_git.normalize_scope_id(eff_scope)
        return norm not in cs.CORE_SCOPE_TIERS and _viewer_can_see_scope(viewer, norm)

    priv_epics: set[str] = set()
    priv_rels: list[str] = []
    seen_rels: set[str] = set()

    def _add_rel(raw: str) -> None:
        norm = cns_board.normalize_owned_path(raw)
        if norm and norm not in seen_rels:
            seen_rels.add(norm)
            priv_rels.append(norm)

    private_card_uids: set[str] = set()
    priv_cids: set[str] = set()
    pub_cids: set[str] = set()

    iso_epics: set[str] = set()
    iso_rels: list[str] = []
    seen_iso_rels: set[str] = set()

    def _add_iso_rel(raw: str) -> None:
        norm = cns_board.normalize_owned_path(raw)
        if norm and norm not in seen_iso_rels:
            seen_iso_rels.add(norm)
            iso_rels.append(norm)

    iso_card_uids: set[str] = set()
    iso_cids: set[str] = set()
    non_iso_vis_cids: set[str] = set()

    if viewer is not None:
        try:
            bscope = streams.collect_private_board_scope(resolved_root, viewer=viewer)
        except Exception:  # noqa: BLE001 — fail closed on scope collection error
            bscope = {}
        priv_epics.update(str(e).strip() for e in (bscope.get("priv_epic_names") or ()) if str(e).strip())
        for rp in bscope.get("priv_rel_paths") or ():
            _add_rel(str(rp))
        private_card_uids.update(str(u).strip() for u in (bscope.get("priv_card_uids") or ()) if str(u).strip())
        priv_cids.update(str(c).strip() for c in (bscope.get("priv_card_ids") or ()) if str(c).strip())

    cfg_streams = cns_privacy._load_all_configured_streams(resolved_root)
    try:
        policy = cns_privacy.load_privacy_policy(resolved_root)
        priv_root = str(policy.get("private_storage_root") or cns_privacy.DEFAULT_PRIVATE_STORAGE_ROOT)
    except Exception:  # noqa: BLE001
        policy = {}
        priv_root = cns_privacy.DEFAULT_PRIVATE_STORAGE_ROOT

    if restrict_local_dotdirs:
        priv_epics.update(cns_control._find_configured_private_epic_names(resolved_root))
        for st in cfg_streams:
            if not _meta_flag_truthy(st.get("private", False)):
                continue
            for rp in cns_privacy._stream_paths(st, resolved_root):
                _add_rel(str(rp))
                cand = (resolved_root / str(rp)).resolve()
                if (
                    cns_config.has_epic_meta_dir(cand)
                    or str(st.get("kind") or "") == "epic_stream"
                    or cand.name.upper().startswith("EPIC_")
                ):
                    if cand.name:
                        priv_epics.add(cand.name)
        for s in cns_privacy.list_private_streams(resolved_root):
            for sp in s.get("paths") or []:
                _add_rel(str(sp))
            if s.get("epic_dir"):
                _add_rel(str(s["epic_dir"]))
                cand_ep = (resolved_root / str(s["epic_dir"])).resolve()
                if cand_ep.name:
                    priv_epics.add(cand_ep.name)
        for extra in (priv_root, ".cns-local/streams", ".eos-local/streams", "internal/founder-private"):
            _add_rel(extra)

    eff_epic_mod = epic_mod
    if eff_epic_mod is None:
        try:
            import epic as _epic_mod
            eff_epic_mod = _epic_mod
        except ImportError:
            eff_epic_mod = None

    if eff_epic_mod is not None:
        epics: list[Any] = []
        seen_roots: set[Path] = set()
        if (resolved_root / "_cns" / "work").is_dir() or (resolved_root / "_eos" / "work").is_dir():
            try:
                root_ep = eff_epic_mod.load_epic(resolved_root)
                epics.append(root_ep)
                seen_roots.add(root_ep.root.resolve())
            except Exception:  # noqa: BLE001
                pass
        try:
            for ep in eff_epic_mod._iter_repo_epics_for_board(resolved_root):
                res_ep = ep.root.resolve()
                if res_ep not in seen_roots:
                    seen_roots.add(res_ep)
                    epics.append(ep)
        except Exception:  # noqa: BLE001
            pass
        scan_rels = list(priv_rels)
        if restrict_local_dotdirs:
            for extra in (priv_root, ".cns-local/streams", ".eos-local/streams", "internal/founder-private"):
                norm_e = cns_board.normalize_owned_path(extra)
                if norm_e and norm_e not in scan_rels:
                    scan_rels.append(norm_e)
        symlink_meta_epics: list[Path] = []
        epics.extend(
            _discover_extra_epics_for_scope(
                resolved_root,
                eff_epic_mod,
                seen_roots=seen_roots,
                cfg_streams=cfg_streams,
                mount_scope_roots=mount_scope_roots,
                mount_scope_ok=mnt_ok,
                extra_rel_paths=scan_rels,
                out_symlink_epics=symlink_meta_epics,
            )
        )
        for sdir in symlink_meta_epics:
            if sdir.name:
                priv_epics.add(sdir.name)
            try:
                _add_rel(sdir.resolve().relative_to(resolved_root).as_posix())
            except (OSError, ValueError):
                pass
        for ep in epics:
            ep_res = ep.root.resolve()
            meta_dir = getattr(ep, "meta_dir", ep.root)
            ep_md_cands = (
                meta_dir / "EPIC.md",
                ep.root / "_cns" / "EPIC.md",
                ep.root / "_eos" / "EPIC.md",
                ep.root / "EPIC.md",
            )
            ep_md_symlink = _has_symlink_epic_meta_dir(ep.root) or any(cand.is_symlink() for cand in ep_md_cands)
            ep_md = next(
                (cand for cand in ep_md_cands if cand.exists() or cand.is_symlink()),
                None,
            )
            ep_meta: dict[str, Any] = {}
            ep_md_failed = ep_md_symlink
            if ep_md is not None and not ep_md_failed:
                try:
                    parsed_ep, _ = cns_privacy._split_card_front_matter(ep_md)
                    if isinstance(parsed_ep, dict):
                        ep_meta = parsed_ep
                    else:
                        ep_md_failed = True
                except Exception:  # noqa: BLE001
                    ep_md_failed = True
            ep_is_lp, ep_scope = _resolve_epic_stream_scope(
                resolved_root,
                ep.root,
                ep_meta,
                configured_streams=cfg_streams,
                mount_scope_roots=mount_scope_roots,
                mount_scope_ok=mnt_ok,
            )
            if ep_md_failed:
                ep_is_lp = True
                ep_scope = _cs_git._clamp_boundary_scope(ep_scope, "local_private")
            if not sc_ok:
                ep_scope = _SCOPE_CONFLICT
            elif sidecar_map:
                ep_scope = _narrow_epic_scope_with_sidecar(
                    resolved_root,
                    ep.root,
                    ep_scope,
                    sidecar_map,
                    ep_md=ep_md,
                    meta_dir=meta_dir,
                    cs_git_mod=_cs_git,
                )
            if fail_closed or ep_md_failed:
                ep_blocked = True
            elif viewer is None:
                ep_blocked = (
                    cns_privacy.is_epic_in_private_stream(resolved_root, ep.root)
                    or (ep.name in priv_epics)
                    or ep_scope != "public"
                )
            else:
                ep_blocked = (ep.name in priv_epics) or _is_scope_blocked(ep_scope)
            if ep_blocked:
                priv_epics.add(ep.name)
                ep_id_attr = str(getattr(ep, "epic_id", "") or getattr(ep, "id", "") or "").strip()
                if ep_id_attr:
                    priv_epics.add(ep_id_attr)
                try:
                    _add_rel(ep_res.relative_to(resolved_root).as_posix())
                except ValueError:
                    pass
            elif _is_visible_isolated_scope(ep_scope):
                iso_epics.add(ep.name)
                ep_id_attr = str(getattr(ep, "epic_id", "") or getattr(ep, "id", "") or "").strip()
                if ep_id_attr:
                    iso_epics.add(ep_id_attr)
                try:
                    _add_iso_rel(ep_res.relative_to(resolved_root).as_posix())
                except ValueError:
                    pass
            load_viewer = (
                viewer
                if (viewer is not None and not viewer_is_static)
                else cs.ViewerContext.public_only()
            )
            try:
                cards, _ = eff_epic_mod.load_cards(ep, viewer=load_viewer)
            except TypeError:
                try:
                    cards, _ = eff_epic_mod.load_cards(ep)
                except Exception:  # noqa: BLE001
                    continue
            except Exception:  # noqa: BLE001
                continue
            for cid, card in cards.items():
                uid = f"{ep.name}/{cid}"
                c_read_state = str(getattr(card, "read_state", "readable") or "readable").strip().lower()
                if c_read_state in ("locked", "redacted"):
                    private_card_uids.add(uid)
                    priv_cids.add(cid)
                    continue
                c_meta = card.meta if isinstance(getattr(card, "meta", None), dict) else {}
                c_opt_fn = getattr(card, "opt", None)
                c_opt_stream = str((c_opt_fn("stream") if callable(c_opt_fn) else "") or "").strip().lower()
                c_explicit_lp = bool(
                    _meta_flag_truthy(c_meta.get("private"))
                    or _meta_flag_truthy(c_meta.get("is_private"))
                    or _meta_flag_truthy(c_meta.get("local_private"))
                    or c_opt_stream == "private"
                )
                c_policy_lp = bool(
                    cns_privacy.card_has_local_private_policy(
                        c_meta, resolved_root, epic_root=ep.root, policy=policy
                    )
                )
                c_matches_pol = bool(
                    cns_privacy.card_matches_private_policy(
                        card_meta=c_meta, repo_root=resolved_root, policy=policy
                    )
                )
                c_attr_scope = getattr(card, "scope_id", None)
                c_scope = _clamp_meta_explicit_scope(
                    c_meta,
                    extra_scope=c_attr_scope,
                    explicit_private=c_explicit_lp,
                )
                if not sc_ok or not mnt_ok:
                    c_scope = _SCOPE_CONFLICT
                else:
                    c_path = getattr(card, "path", None)
                    if c_path is not None:
                        try:
                            cp_res = Path(c_path).resolve()
                            if sidecar_map and cp_res.is_relative_to(resolved_root):
                                sc_val = _sidecar_scope_lookup(
                                    sidecar_map, cp_res.relative_to(resolved_root).as_posix()
                                )
                                if sc_val:
                                    c_scope = _cs_git._clamp_boundary_scope(c_scope, sc_val)
                            for mr, m_scope in mount_scope_roots:
                                if _mount_root_applies(resolved_root, cp_res, mr, _cs_git):
                                    c_scope = _cs_git._clamp_boundary_scope(c_scope, m_scope)
                        except OSError:
                            c_scope = _SCOPE_CONFLICT
                c_scope = _cs_git._clamp_boundary_scope(ep_scope, c_scope)
                if c_scope in ("public", "repo_private") and c_policy_lp:
                    c_scope = "local_private"
                elif c_matches_pol and c_scope == "public":
                    c_scope = "repo_private"
                if fail_closed or ep_md_failed:
                    is_blocked = True
                elif viewer is None:
                    is_blocked = ep_blocked or c_matches_pol or c_scope != "public"
                else:
                    is_blocked = ep_blocked or _is_scope_blocked(c_scope)
                if is_blocked:
                    private_card_uids.add(uid)
                    priv_cids.add(cid)
                else:
                    pub_cids.add(cid)
                    if _is_visible_isolated_scope(c_scope):
                        iso_card_uids.add(uid)
                        iso_cids.add(cid)
                        c_path_iso = getattr(card, "path", None)
                        if c_path_iso is not None:
                            try:
                                cp_iso = Path(c_path_iso).resolve()
                                if cp_iso.is_relative_to(resolved_root):
                                    _add_iso_rel(cp_iso.relative_to(resolved_root).as_posix())
                            except OSError:
                                pass
                    else:
                        non_iso_vis_cids.add(cid)
    iso_anchors = (
        (set(), [], set(), set())
        if fail_closed
        else (iso_epics, iso_rels, iso_card_uids, (iso_cids - non_iso_vis_cids))
    )
    return priv_epics, priv_rels, private_card_uids, (priv_cids - pub_cids), iso_anchors


def _is_autopilot_ref_private(
    value: Any,
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
    *,
    block_local_dotdirs: bool = True,
) -> bool:
    s = str(value or "").strip()
    if not s:
        return False
    norm = cns_board.normalize_owned_path(s)
    parts = [p for p in norm.split("/") if p]
    if block_local_dotdirs and (".cns-local" in parts or ".eos-local" in parts):
        return True
    if any(
        norm == p or norm.startswith(p.rstrip("/") + "/") or p.rstrip("/") in norm
        for p in private_rel_prefixes
        if p
    ):
        return True
    if private_epic_names:
        priv_low = {n.lower() for n in private_epic_names if n}
        if s.lower() in priv_low or Path(norm).name.lower() in priv_low:
            return True
        if any(seg.lower() in priv_low for seg in parts):
            return True
        for name in private_epic_names:
            if name and re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", s):
                return True
    return False


def _viewer_has_isolated_scope(eff_viewer: Any) -> bool:
    """Return True when ``eff_viewer`` holds any scope outside core tiers (e.g. ``mount:*``)."""
    if eff_viewer is None:
        return False
    cs = streams._storage_spi()
    vis = getattr(eff_viewer, "visible", None) or ()
    return any(s not in cs.CORE_SCOPE_TIERS for s in vis)


def _scrub_kill_switch_text(
    text: Any,
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
    private_card_uids: set[str],
    private_only_card_ids: set[str],
    *,
    block_local_dotdirs: bool,
    repo_root: Path,
    excl_priv: bool,
) -> str:
    """Redact any clause/line referencing blocked scopes so adjacent reason text never leaks."""
    s = str(text or "")
    if not s:
        return ""

    def _clause_has_blocked(clause: str) -> bool:
        if not clause.strip():
            return False
        if block_local_dotdirs and (
            ".cns-local" in clause or ".eos-local" in clause or "/private/" in clause.lower()
        ):
            return True
        if any(p and p in clause for p in private_rel_prefixes):
            return True
        if any(uid and uid in clause for uid in private_card_uids):
            return True
        for ep_name in private_epic_names:
            if ep_name and re.search(rf"(?<![A-Za-z0-9_]){re.escape(ep_name)}(?![A-Za-z0-9_])", clause):
                return True
        for cid in private_only_card_ids:
            if cid and len(cid) >= 2 and re.search(
                rf"(?<![A-Za-z0-9_-]){re.escape(cid)}(?![A-Za-z0-9_-])", clause
            ):
                return True
        return False

    def _split_top_level_clauses(raw: str) -> list[tuple[str, str]]:
        # Returns list of (clause_text, trailing_separator) preserving original delimiters.
        parts: list[tuple[str, str]] = []
        buf: list[str] = []
        depth = 0
        i = 0
        n = len(raw)
        while i < n:
            ch = raw[i]
            if ch in "([{":
                depth += 1
                buf.append(ch)
                i += 1
                continue
            if ch in ")]}" and depth > 0:
                depth -= 1
                buf.append(ch)
                i += 1
                continue
            if ch in "\n;|":
                sep_end = i + 1
                while sep_end < n and raw[sep_end] in " \t":
                    sep_end += 1
                parts.append(("".join(buf), raw[i:sep_end]))
                buf = []
                i = sep_end
                continue
            if depth == 0:
                m_and = re.match(r"(\s+and\s+)", raw[i:], re.IGNORECASE)
                if m_and:
                    parts.append(("".join(buf), m_and.group(1)))
                    buf = []
                    i += len(m_and.group(1))
                    continue
            buf.append(ch)
            i += 1
        parts.append(("".join(buf), ""))
        return parts

    out_chunks: list[str] = []
    for clause, sep in _split_top_level_clauses(s):
        if _clause_has_blocked(clause):
            out_chunks.append("[redacted]")
        else:
            clean = cns_proof.sanitize_public_text(clause, repo_root=repo_root) if excl_priv else clause
            out_chunks.append(clean)
        if sep:
            out_chunks.append(sep)
    result = "".join(out_chunks)
    result = re.sub(r"\[redacted\](\s+and\s+\[redacted\])+", "[redacted]", result, flags=re.IGNORECASE)
    return result


def _is_reflex_token_blocked(
    token: Any,
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
    private_card_uids: set[str],
    private_only_card_ids: set[str],
    *,
    block_local_dotdirs: bool,
) -> bool:
    """Return True if a reflex key/target/hop identifier references any viewer-blocked scope."""
    raw = str(token or "").strip()
    if not raw:
        return False
    if block_local_dotdirs and (".cns-local" in raw or ".eos-local" in raw or "/private/" in raw.lower()):
        return True
    candidates = [raw]
    if "::" in raw:
        candidates.extend(seg.strip() for seg in raw.split("::") if seg.strip())
    for cand in candidates:
        cur = cand
        changed = True
        while changed:
            changed = False
            for pfx in ("wake_on:", "board:", "card:"):
                if cur.startswith(pfx):
                    cur = cur[len(pfx) :]
                    changed = True
        if not cur:
            continue
        for uid in private_card_uids:
            if uid and (cur == uid or cur.startswith(uid + "/") or cur.endswith("/" + uid)):
                return True
        if _is_autopilot_ref_private(
            cur, private_epic_names, private_rel_prefixes, block_local_dotdirs=block_local_dotdirs
        ):
            return True
        segs = [seg for seg in re.split(r"[:/\s]+", cur) if seg]
        if any(seg in private_only_card_ids for seg in segs):
            return True
    return False


def _filter_reflex_status_for_viewer(
    reflex: dict[str, Any],
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
    private_card_uids: set[str],
    private_only_card_ids: set[str],
    *,
    viewer: Any = None,
    check_is_private_flag: bool = True,
    isolated_anchors: tuple[set[str], list[str], set[str], set[str]] | None = None,
) -> dict[str, Any]:
    """Defensively filter reflex status maps/events/rules against viewer-blocked scopes."""
    if not isinstance(reflex, dict):
        return reflex
    viewer_is_static = bool(getattr(viewer, "is_static_export", False)) if viewer is not None else False
    viewer_sees_lp = bool(viewer is not None and not viewer_is_static and viewer.can_see("local_private"))
    block_local_dotdirs = viewer is None or not viewer_sees_lp

    def _tok_blocked(val: Any) -> bool:
        return _is_reflex_token_blocked(
            val,
            private_epic_names,
            private_rel_prefixes,
            private_card_uids,
            private_only_card_ids,
            block_local_dotdirs=block_local_dotdirs,
        )

    def _strip_reflex_prefixes(val: str) -> str:
        cur = str(val or "").strip()
        changed = True
        while changed:
            changed = False
            for pfx in ("wake_on:", "board:", "card:"):
                if cur.startswith(pfx):
                    cur = cur[len(pfx) :]
                    changed = True
        return cur

    def _record_blocked_key(target_set: set[str], raw_val: Any) -> None:
        rv = str(raw_val or "").strip()
        if not rv:
            return
        target_set.add(rv)
        stripped = _strip_reflex_prefixes(rv)
        if stripped:
            target_set.add(stripped)
        if "::" in rv:
            suffix = rv.split("::", 1)[1].strip()
            if suffix:
                target_set.add(suffix)
                ss = _strip_reflex_prefixes(suffix)
                if ss:
                    target_set.add(ss)

    out = dict(reflex)
    blocked_hop_keys: set[str] = set()
    blocked_targets: set[str] = set()
    raw_events = out.get("recent_events")
    if isinstance(raw_events, list):
        clean_events: list[Any] = []
        dropped_events = 0
        for ev in raw_events:
            if not isinstance(ev, dict):
                clean_events.append(ev)
                continue
            tk = str(ev.get("target_key") or "")
            hk = str(ev.get("hop_key") or "")
            chk = str(ev.get("card_hop_key") or "")
            if (
                _is_autopilot_record_private(
                    ev,
                    private_epic_names,
                    private_rel_prefixes,
                    private_card_uids,
                    private_only_card_ids,
                    viewer=viewer,
                    check_is_private_flag=check_is_private_flag,
                    isolated_anchors=isolated_anchors,
                    include_private_key=False,
                )
                or _tok_blocked(tk)
                or _tok_blocked(hk)
                or _tok_blocked(chk)
                or any(
                    _tok_blocked(ev.get(k))
                    for k in ("summary", "reason", "note", "message", "card_uid", "epic_id", "epic", "card")
                )
            ):
                _record_blocked_key(blocked_hop_keys, hk)
                _record_blocked_key(blocked_hop_keys, chk)
                for tk_name in ("target_key", "dedup_key", "chain_id", "card_uid"):
                    _record_blocked_key(blocked_targets, ev.get(tk_name))
                dropped_events += 1
                continue
            clean_events.append(
                _scrub_blocked_refs_in_payload(
                    ev, private_epic_names, private_rel_prefixes, private_card_uids, private_only_card_ids
                )
            )
        out["recent_events"] = clean_events
        if dropped_events and isinstance(out.get("dedup_history_count"), int):
            out["dedup_history_count"] = max(len(clean_events), out["dedup_history_count"] - dropped_events)
            if out["dedup_history_count"] > len(clean_events):
                out["dedup_history_count"] = len(clean_events)

    all_blocked_keys = blocked_hop_keys | blocked_targets

    def _is_key_in_blocked(key_val: Any) -> bool:
        ks = str(key_val or "").strip()
        if not ks:
            return False
        if ks in all_blocked_keys:
            return True
        sk = _strip_reflex_prefixes(ks)
        if sk and sk in all_blocked_keys:
            return True
        if "::" in ks:
            for part in ks.split("::"):
                ps = part.strip()
                if not ps:
                    continue
                if ps in all_blocked_keys:
                    return True
                sp = _strip_reflex_prefixes(ps)
                if sp and sp in all_blocked_keys:
                    return True
        return False

    for hop_k in ("card_hops", "hop_counts"):
        raw_map = out.get(hop_k)
        if isinstance(raw_map, dict):
            out[hop_k] = {
                k: v
                for k, v in raw_map.items()
                if not _is_key_in_blocked(k) and not _tok_blocked(k)
            }
    raw_cd = out.get("last_fired_at")
    if isinstance(raw_cd, dict):
        out["last_fired_at"] = {
            k: v
            for k, v in raw_cd.items()
            if not _is_key_in_blocked(k) and not _tok_blocked(k)
        }
    raw_rules = out.get("rules")
    if isinstance(raw_rules, list):
        clean_rules = [
            _scrub_blocked_refs_in_payload(
                r, private_epic_names, private_rel_prefixes, private_card_uids, private_only_card_ids
            )
            for r in raw_rules
            if not isinstance(r, dict)
            or not _is_autopilot_record_private(
                r,
                private_epic_names,
                private_rel_prefixes,
                private_card_uids,
                private_only_card_ids,
                viewer=viewer,
                check_is_private_flag=check_is_private_flag,
                isolated_anchors=isolated_anchors,
                include_private_key=False,
            )
        ]
        if len(clean_rules) != len(raw_rules) and isinstance(out.get("config"), dict):
            cfg_copy = dict(out["config"])
            cfg_copy["rules_count"] = len(clean_rules)
            cfg_copy["enabled_rules_count"] = sum(
                1 for r in clean_rules if isinstance(r, dict) and r.get("enabled", True)
            )
            out["config"] = cfg_copy
        out["rules"] = clean_rules
    if isinstance(out.get("config_warnings"), list):
        out["config_warnings"] = [
            _scrub_blocked_scope_text(
                w, private_epic_names, private_rel_prefixes, private_card_uids, private_only_card_ids
            )
            for w in out["config_warnings"]
        ]
    if isinstance(out.get("error"), str) and out["error"]:
        out["error"] = _scrub_blocked_scope_text(
            out["error"], private_epic_names, private_rel_prefixes, private_card_uids, private_only_card_ids
        )
    return out


def _record_has_isolated_visible_anchor(
    rec: Mapping[str, Any],
    *,
    viewer: Any,
    norm_rec_scope: str | None,
    isolated_anchors: tuple[set[str], list[str], set[str], set[str]] | None,
) -> bool:
    """Return True only when ``rec`` anchors to a non-core (isolated) scope visible to ``viewer``."""
    if viewer is None or bool(getattr(viewer, "is_static_export", False)):
        return False
    cs = streams._storage_spi()
    if norm_rec_scope == _SCOPE_CONFLICT:
        return False
    if norm_rec_scope and norm_rec_scope not in cs.CORE_SCOPE_TIERS and viewer.can_see(norm_rec_scope):
        return True
    if isolated_anchors is None:
        return False
    iso_epics, iso_rels, iso_card_uids, iso_only_cids = isolated_anchors
    if not (iso_epics or iso_rels or iso_card_uids or iso_only_cids):
        return False
    iso_epics_low = {n.lower() for n in iso_epics if n}

    def _path_in_iso(val: Any) -> bool:
        s = str(val or "").strip()
        if not s:
            return False
        norm = cns_board.normalize_owned_path(s)
        if not norm:
            return False
        return any(
            norm == p or norm.startswith(p.rstrip("/") + "/")
            for p in iso_rels
            if p
        )

    ep_val = str(rec.get("epic_id") or rec.get("epic") or "").strip()
    if ep_val and (ep_val.lower() in iso_epics_low or _path_in_iso(ep_val)):
        return True

    def _card_tok_in_iso(token: Any) -> bool:
        tok = str(token or "").strip()
        if not tok:
            return False
        if tok in iso_card_uids:
            return True
        if "/" in tok:
            u_ep, _ = tok.split("/", 1)
            if u_ep.lower() in iso_epics_low:
                return True
        elif ep_val and f"{ep_val}/{tok}" in iso_card_uids:
            return True
        elif not ep_val and tok in iso_only_cids:
            return True
        return False

    for uid_field in ("card_uid", "source_card_uid", "uid", "card_id", "card"):
        if _card_tok_in_iso(rec.get(uid_field)):
            return True
    for list_field in ("blocked_cards", "affected_cards", "cards", "wave_card_ids"):
        vals = rec.get(list_field)
        if isinstance(vals, (list, tuple, set)):
            if any(_card_tok_in_iso(cv) for cv in vals):
                return True
    for path_field in ("target_paths", "owns_paths"):
        p_vals = rec.get(path_field)
        if isinstance(p_vals, (list, tuple, set)):
            if any(_path_in_iso(tp) for tp in p_vals):
                return True
    for key_field in ("target_key", "hop_key", "card_hop_key"):
        raw_k = str(rec.get(key_field) or "").strip()
        if not raw_k:
            continue
        cur = raw_k
        changed = True
        while changed:
            changed = False
            for pfx in ("wake_on:", "card:"):
                if cur.startswith(pfx):
                    cur = cur[len(pfx) :]
                    changed = True
        if cur and cur in iso_card_uids:
            return True
    return False


def _is_autopilot_record_private(
    rec: Mapping[str, Any],
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
    private_card_uids: set[str],
    private_only_card_ids: set[str],
    *,
    viewer: Any = None,
    check_is_private_flag: bool | None = None,
    isolated_anchors: tuple[set[str], list[str], set[str], set[str]] | None = None,
    include_private_key: bool = True,
) -> bool:
    import cns_storage_git as _cs_git  # noqa: PLC0415

    viewer_is_static = bool(getattr(viewer, "is_static_export", False)) if viewer is not None else False
    viewer_sees_lp = bool(viewer is not None and not viewer_is_static and viewer.can_see("local_private"))
    block_local_dotdirs = viewer is None or not viewer_sees_lp
    viewer_has_isolated = _viewer_has_isolated_scope(viewer) and not viewer_is_static
    eff_check_priv = (
        (block_local_dotdirs and not viewer_has_isolated)
        if check_is_private_flag is None
        else bool(check_is_private_flag)
    )

    raw_rec_scope = rec.get("scope_id")
    rec_scope = str(raw_rec_scope or "").strip()
    raw_rec_vis = rec.get("visibility")
    rec_vis_present = (
        (raw_rec_vis is True)
        or (isinstance(raw_rec_vis, str) and bool(raw_rec_vis.strip()))
        or (raw_rec_vis is not None and raw_rec_vis is not False and not isinstance(raw_rec_vis, str))
    )
    has_explicit_lp = _meta_flag_truthy(rec.get("local_private"))
    norm_rs: str | None = None
    if rec_scope or rec_vis_present:
        if rec_scope == _SCOPE_CONFLICT:
            return True
        if rec_scope and not _cs_git.is_valid_scope_id(rec_scope.lower()):
            return True
        if isinstance(raw_rec_vis, str) and raw_rec_vis.strip():
            rv_low = raw_rec_vis.strip().lower()
            if rv_low == _SCOPE_CONFLICT:
                return True
            if rv_low.startswith(("mount:", "tenant:", "stream:")) and not _cs_git.is_valid_scope_id(rv_low):
                return True
        elif raw_rec_vis is not None and not isinstance(raw_rec_vis, (bool, str)):
            return True
        norm_rs = _clamp_meta_explicit_scope(rec, include_private_key=include_private_key)
        if norm_rs == _SCOPE_CONFLICT:
            return True
        if norm_rs == "local_private" and _record_has_isolated_visible_anchor(
            rec,
            viewer=viewer,
            norm_rec_scope=None,
            isolated_anchors=isolated_anchors,
        ):
            return True
        if viewer is None:
            if norm_rs != "public":
                return True
        elif (viewer_is_static and norm_rs != "public") or not viewer.can_see(norm_rs):
            return True
    elif has_explicit_lp:
        if _record_has_isolated_visible_anchor(
            rec,
            viewer=viewer,
            norm_rec_scope=None,
            isolated_anchors=isolated_anchors,
        ):
            return True
        norm_rs = "local_private"
        if viewer is None or viewer_is_static or not viewer.can_see("local_private"):
            return True

    parent_has_iso_anchor = False
    is_rec_priv = (
        _meta_flag_truthy(rec.get("is_private"))
        or _meta_flag_truthy(rec.get("private"))
        or has_explicit_lp
        or (raw_rec_vis is True)
        or (isinstance(raw_rec_vis, str) and raw_rec_vis.strip().lower() in ("private", "local_private"))
    )
    if block_local_dotdirs and not eff_check_priv:
        parent_has_iso_anchor = _record_has_isolated_visible_anchor(
            rec,
            viewer=viewer,
            norm_rec_scope=norm_rs,
            isolated_anchors=isolated_anchors,
        )
    if is_rec_priv:
        if eff_check_priv:
            return True
        if block_local_dotdirs and not parent_has_iso_anchor:
            return True

    def _ref_blocked(val: Any) -> bool:
        return _is_autopilot_ref_private(
            val,
            private_epic_names,
            private_rel_prefixes,
            block_local_dotdirs=block_local_dotdirs,
        )

    def _card_token_blocked(token: Any, ep_hint: str = "") -> bool:
        tok = str(token or "").strip()
        if not tok:
            return False
        if tok in private_card_uids:
            return True
        if "/" in tok:
            u_ep, _ = tok.split("/", 1)
            if _ref_blocked(u_ep):
                return True
        elif ep_hint and f"{ep_hint}/{tok}" in private_card_uids:
            return True
        elif tok in private_only_card_ids:
            return True
        if _ref_blocked(tok):
            return True
        return False

    ep_val = str(rec.get("epic_id") or rec.get("epic") or "").strip()
    if ep_val and _ref_blocked(ep_val):
        return True
    for uid_field in ("card_uid", "source_card_uid", "uid", "card_id", "card"):
        if _card_token_blocked(rec.get(uid_field), ep_val):
            return True
    for list_field in ("blocked_cards", "affected_cards", "cards", "wave_card_ids"):
        vals = rec.get(list_field)
        if isinstance(vals, (list, tuple, set)):
            for cv in vals:
                if _card_token_blocked(cv, ep_val):
                    return True
    for path_field in ("target_paths", "owns_paths"):
        p_vals = rec.get(path_field)
        if isinstance(p_vals, (list, tuple, set)):
            for tp in p_vals:
                if _ref_blocked(tp):
                    return True
    meta = rec.get("metadata")
    if isinstance(meta, Mapping):
        meta_to_check = dict(meta)
        if parent_has_iso_anchor and not eff_check_priv:
            meta_has_scope = bool(str(meta_to_check.get("scope_id") or "").strip())
            meta_has_lp = _meta_flag_truthy(meta_to_check.get("local_private"))
            if not meta_has_scope and not meta_has_lp:
                meta_to_check.pop("is_private", None)
                meta_to_check.pop("private", None)
        if _is_autopilot_record_private(
            meta_to_check,
            private_epic_names,
            private_rel_prefixes,
            private_card_uids,
            private_only_card_ids,
            viewer=viewer,
            check_is_private_flag=eff_check_priv,
            isolated_anchors=isolated_anchors,
            include_private_key=include_private_key,
        ):
            return True
    return False


def _scrub_autopilot_private_text(
    text: Any,
    repo_root: Path,
    private_epic_names: set[str],
    private_rel_prefixes: list[str],
) -> str:
    s = str(text or "")
    if not s:
        return ""
    s = re.sub(r"\.(?:cns|eos)-local(?:/[^\s`'\"\)\],>]+)?", "[redacted]", s)
    for prefix in sorted({p for p in private_rel_prefixes if p}, key=len, reverse=True):
        s = s.replace(prefix, "[redacted]")
    for ep_name in sorted({n for n in private_epic_names if n}, key=len, reverse=True):
        s = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(ep_name)}(?![A-Za-z0-9_])", "[redacted]", s)
    return cns_proof.sanitize_public_text(s, repo_root=repo_root)


def _load_cns_autopilot_module(repo_root: Path) -> Any | None:
    try:
        folder = cns_config.module_dir("autopilot", repo_root=repo_root)
    except Exception:  # noqa: BLE001
        folder = None
    if folder is None or not (folder / "hooks.py").is_file():
        return None
    for cfg in (None, {"modules": ["autopilot"]}):
        try:
            for mod_name, mod_obj in cns_config.module_hooks_by_name(repo_root=repo_root, config=cfg):
                if mod_name == "autopilot":
                    return mod_obj
        except Exception:  # noqa: BLE001
            continue
    return None


def _is_human_seat_token(token: str) -> bool:
    clean = str(token or "").strip()
    low = clean.lower()
    return low == "human" or (low.startswith("human:") and bool(clean.split(":", 1)[1].strip()))


def _extract_panel_notes_excerpt(card: Any) -> str:
    body = str(getattr(card, "body", "") or "")
    for heading in ("Panel Notes", "Consensus", "Findings", "Notes", "Summary", "Scope"):
        m = re.search(rf"##\s+{re.escape(heading)}\s*\n+(.+?)(?:\n##\s+|\Z)", body, re.S | re.I)
        if m:
            txt = re.sub(r"\s+", " ", m.group(1)).strip()
            if txt:
                return txt[:240]
    return ""


def _discover_epics_for_site(repo_root: Path, epic_mod: Any) -> list[Any]:
    """Discover all Epic objects under ``repo_root`` via board + stream scanners."""
    if epic_mod is None or not hasattr(epic_mod, "load_epic"):
        return []
    found: list[Any] = []
    seen_roots: set[Path] = set()
    if hasattr(epic_mod, "_iter_repo_epics_for_board"):
        try:
            for ep in epic_mod._iter_repo_epics_for_board(repo_root):
                res_r = ep.root.resolve()
                if res_r not in seen_roots:
                    seen_roots.add(res_r)
                    found.append(ep)
        except Exception:  # noqa: BLE001
            pass
    if streams is not None and hasattr(streams, "_discover_epic_dirs"):
        try:
            for ep_dir in streams._discover_epic_dirs(repo_root, max_depth=5, prune_nested_projects=False):
                res_d = ep_dir.resolve()
                if res_d not in seen_roots:
                    seen_roots.add(res_d)
                    found.append(epic_mod.load_epic(res_d))
        except Exception:  # noqa: BLE001
            pass
    return found


def _load_mount_scope_roots(repo_root: Path) -> tuple[bool, list[tuple[Path, str]]]:
    """Return ``(ok, [(resolved_mount_root, default_scope), ...])`` for non-public configured mounts."""
    cs = streams._storage_spi()
    try:
        cfg_doc = cns_config.load_repo_config(repo_root=repo_root)
    except Exception:  # noqa: BLE001 — fail closed on unreadable/corrupt repo config
        return False, []
    if not isinstance(cfg_doc, dict):
        return True, []
    rr_res = repo_root.resolve()
    out: list[tuple[Path, str]] = []
    storage_cfg = cfg_doc.get("storage")
    if not isinstance(storage_cfg, dict):
        return True, []
    raw_def_sc = str(storage_cfg.get("default_scope") or "").strip()
    if raw_def_sc:
        try:
            norm_def_sc = cs.validate_scope_id(raw_def_sc)
        except Exception:  # noqa: BLE001
            return False, []
        if norm_def_sc != cs.SCOPE_PUBLIC:
            out.append((rr_res, norm_def_sc))
    if not storage_cfg.get("mounts"):
        return True, out
    try:
        mounts_cfg = cns_config.load_storage_mounts_config(cfg_doc, repo_root=rr_res)
    except Exception:  # noqa: BLE001 — fail closed on invalid storage.mounts config
        return False, []
    for mspec in mounts_cfg.values():
        if not isinstance(mspec, dict):
            continue
        raw_ms = str(mspec.get("default_scope") or "").strip()
        if not raw_ms:
            continue
        try:
            norm_ms = cs.validate_scope_id(raw_ms)
        except Exception:  # noqa: BLE001
            return False, []
        if norm_ms == cs.SCOPE_PUBLIC:
            continue
        raw_p = mspec.get("path") or mspec.get("root")
        if not isinstance(raw_p, str) or not raw_p.strip():
            continue
        mp = Path(raw_p.strip()).expanduser()
        if not mp.is_absolute():
            mp = rr_res / mp
        try:
            out.append((mp.resolve(), norm_ms))
        except OSError:
            return False, []
    return True, out


def _mount_root_applies(
    repo_res: Path,
    target_res: Path,
    mr: Path,
    cs_git_mod: Any,
) -> bool:
    """Return True when a configured mount floor ``mr`` applies to ``target_res``.

    Mirrors ``GitPlainStore._default_scope_for_rel``: root ``storage.default_scope``
    (``mr == repo_res``) does not override ``_LOCAL_PRIVATE_PREFIXES``.
    """
    if target_res != mr and not target_res.is_relative_to(mr):
        return False
    if mr == repo_res and target_res.is_relative_to(repo_res):
        rel_posix = target_res.relative_to(repo_res).as_posix()
        if cs_git_mod._is_local_private_rel(rel_posix):
            return False
    return True


def _resolve_epic_stream_scope(
    repo_root: Path,
    epic_root: Path,
    ep_meta: dict[str, Any],
    *,
    configured_streams: list[dict[str, Any]] | None = None,
    mount_scope_roots: list[tuple[Path, str]] | None = None,
    mount_scope_ok: bool | None = None,
) -> tuple[bool, str]:
    """Return ``(ep_is_local_private, ep_scope_id)`` including owning stream visibility and mount default_scope."""
    import cns_storage_git as _cs_git_ms  # noqa: PLC0415

    eff_streams = (
        configured_streams
        if configured_streams is not None
        else cns_privacy._load_all_configured_streams(repo_root)
    )
    owning_st = cns_privacy._resolve_stream_for_epic(epic_root, repo_root, eff_streams)
    st_scope = _effective_stream_entry_scope(owning_st) if isinstance(owning_st, Mapping) else "public"
    ep_meta_scope = _clamp_meta_explicit_scope(ep_meta)
    ep_in_priv_stream = bool(
        cns_privacy.is_epic_in_private_stream(repo_root, epic_root, configured_streams=eff_streams)
    )
    ep_scope = _cs_git_ms._clamp_boundary_scope(st_scope, ep_meta_scope)
    if ep_in_priv_stream:
        ep_scope = _cs_git_ms._clamp_boundary_scope(ep_scope, "local_private")
    if mount_scope_roots is None or mount_scope_ok is None:
        m_ok, m_roots = _load_mount_scope_roots(repo_root)
        eff_m_ok = m_ok if mount_scope_ok is None else bool(mount_scope_ok)
        eff_m_roots = m_roots if mount_scope_roots is None else mount_scope_roots
    else:
        eff_m_ok = bool(mount_scope_ok)
        eff_m_roots = mount_scope_roots
    if not eff_m_ok:
        return True, _SCOPE_CONFLICT
    try:
        rr_res = repo_root.resolve()
        ep_res = epic_root.resolve()
        for mr, m_scope in eff_m_roots:
            if _mount_root_applies(rr_res, ep_res, mr, _cs_git_ms):
                ep_scope = _cs_git_ms._clamp_boundary_scope(ep_scope, m_scope)
    except Exception:  # noqa: BLE001 — fail closed on invalid mount path/scope
        return True, _SCOPE_CONFLICT
    if ep_scope in ("public", "repo_private") and ep_meta:
        if cns_privacy.card_has_local_private_policy(ep_meta, repo_root, epic_root=epic_root):
            ep_scope = "local_private"
    ep_is_priv = bool(
        ep_in_priv_stream
        or st_scope == "local_private"
        or ep_meta_scope == "local_private"
        or ep_scope in ("local_private", _SCOPE_CONFLICT)
    )
    return ep_is_priv, ep_scope


def _collect_orchestration_snapshot(
    repo_root: Path | str,
    *,
    snapshot: dict[str, Any] | None = None,
    epic_mod: Any | None = None,
    config_path: Path | None = None,
    exclude_private: bool = False,
    viewer: Any = None,
) -> dict[str, Any]:
    """Collect Zero-Tax read-only orchestration metadata (personas, teams, panels, workflows, loops)."""
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = streams._resolve_viewer_context(
        viewer=viewer,
        exclude_private=True if exclude_private else None,
        default_exclude_private=bool(exclude_private),
    )
    eff_exclude_private = bool(
        exclude_private
        or eff_viewer.is_static_export
        or not (eff_viewer.can_see("local_private") and eff_viewer.can_see("repo_private"))
    )
    empty: dict[str, Any] = {
        "opted_in": False,
        "personas": [],
        "teams": [],
        "panels": [],
        "workflows": [],
        "loop_cards": [],
    }
    if not root.is_dir():
        return empty

    eff_epic_mod = epic_mod
    if eff_epic_mod is None:
        try:
            import epic as eff_epic_mod  # type: ignore[no-redef]
        except ImportError:
            eff_epic_mod = None

    try:
        repo_cfg = cns_config.load_repo_config(path=config_path, repo_root=root)
    except Exception:  # noqa: BLE001
        repo_cfg = {}

    personas_map: dict[str, dict[str, Any]] = {}
    persona_cards: dict[str, list[str]] = {}
    teams_map: dict[str, dict[str, Any]] = {}
    team_epics: dict[str, list[str]] = {}
    team_cards: dict[str, list[str]] = {}
    panels_out: list[dict[str, Any]] = []
    workflows_map: dict[str, dict[str, Any]] = {}
    loop_cards_out: list[dict[str, Any]] = []
    card_orch_meta: dict[str, dict[str, Any]] = {}

    # 1. Configured personas in cns_repo_config.yaml
    raw_personas = repo_cfg.get("personas") if isinstance(repo_cfg, dict) else None
    if isinstance(raw_personas, Mapping):
        for slug_raw, pcfg in sorted(raw_personas.items()):
            slug = str(slug_raw or "").strip()
            if not slug or not isinstance(pcfg, Mapping):
                continue
            if eff_exclude_private and _meta_flag_truthy(pcfg.get("private")):
                continue
            personas_map[slug] = {
                "name": slug,
                "role": str(pcfg.get("role") or slug).strip(),
                "can_edit_code": bool(pcfg.get("can_edit_code", False)),
                "allowed_write_paths": [str(p) for p in (pcfg.get("allowed_write_paths") or []) if isinstance(p, str)],
                "recommended_model_tier": str(pcfg.get("recommended_model_tier") or pcfg.get("model_profile") or "standard").strip(),
                "source": "config",
                "cards": [],
            }

    # 2. Configured named teams in cns_repo_config.yaml
    raw_teams = repo_cfg.get("teams") if isinstance(repo_cfg, dict) else None
    if isinstance(raw_teams, Mapping):
        for tslug_raw, tcfg in sorted(raw_teams.items()):
            tslug = str(tslug_raw or "").strip()
            if not tslug or not isinstance(tcfg, Mapping):
                continue
            members = [str(m).strip() for m in (tcfg.get("members") or []) if str(m).strip()]
            teams_map[tslug] = {
                "name": tslug,
                "title": str(tcfg.get("title") or tslug),
                "lead": str(tcfg.get("lead") or ""),
                "members": members,
                "human_seats": [m for m in members if _is_human_seat_token(m)],
                "default_workflow": str(tcfg.get("default_workflow") or ""),
                "epics": [],
                "cards": [],
                "source": "config",
            }
    raw_team_block = repo_cfg.get("team") if isinstance(repo_cfg, dict) else None
    if isinstance(raw_team_block, Mapping):
        t_members_raw = raw_team_block.get("members") or []
        t_members: list[str] = []
        for tm in t_members_raw:
            if isinstance(tm, str) and tm.strip():
                t_members.append(tm.strip())
            elif isinstance(tm, Mapping) and str(tm.get("handle") or "").strip():
                t_members.append(f"human:{str(tm.get('handle')).strip()}")
        t_slug = str(raw_team_block.get("name") or raw_team_block.get("slug") or "").strip()
        if t_members or t_slug:
            key = t_slug or "repo_team"
            teams_map.setdefault(
                key,
                {
                    "name": key,
                    "title": str(raw_team_block.get("title") or raw_team_block.get("mode") or key),
                    "lead": str(raw_team_block.get("leader") or raw_team_block.get("lead") or ""),
                    "members": t_members,
                    "human_seats": [m for m in t_members if _is_human_seat_token(m)],
                    "default_workflow": str(raw_team_block.get("default_workflow") or ""),
                    "epics": [],
                    "cards": [],
                    "source": "repo_config",
                },
            )

    # 3. Scan non-private epics & cards for active persona, team, panel, workflow, and loop_contract usage
    if eff_epic_mod is not None and hasattr(eff_epic_mod, "load_cards"):
        import cns_storage_git as _cs_git_orch  # noqa: PLC0415

        orch_cfg_streams = cns_privacy._load_all_configured_streams(root)
        orch_sc_ok, orch_sidecar_map = _load_merged_sidecar_scope_map(root)
        orch_mnt_ok, orch_mount_roots = _load_mount_scope_roots(root)
        epics = _discover_epics_for_site(root, eff_epic_mod)
        for ep in epics:
            if eff_exclude_private and cns_privacy.is_epic_in_private_stream(root, ep.root, configured_streams=orch_cfg_streams):
                continue
            ep_meta: dict[str, Any] = {}
            ep_md_failed = False
            epic_md: Path | None = None
            for cand in (getattr(ep, "meta_dir", ep.root) / "EPIC.md", ep.root / "EPIC.md"):
                if os.path.islink(str(cand)):
                    ep_md_failed = True
                    epic_md = None
                    break
                if cand.is_file():
                    epic_md = cand
                    break
            if ep_md_failed:
                continue
            if epic_md is not None:
                try:
                    ep_meta, _ = cns_privacy._split_card_front_matter(epic_md)
                    if not isinstance(ep_meta, dict):
                        ep_meta = {}
                        ep_md_failed = True
                except Exception:  # noqa: BLE001 — fail closed on unreadable EPIC.md
                    ep_meta = {}
                    ep_md_failed = True
            if ep_md_failed:
                continue
            ep_is_priv, ep_scope = _resolve_epic_stream_scope(
                root,
                ep.root,
                ep_meta,
                configured_streams=orch_cfg_streams,
                mount_scope_roots=orch_mount_roots,
                mount_scope_ok=orch_mnt_ok,
            )
            if not orch_sc_ok:
                ep_scope = _SCOPE_CONFLICT
            elif orch_sidecar_map:
                ep_scope = _narrow_epic_scope_with_sidecar(
                    root,
                    ep.root,
                    ep_scope,
                    orch_sidecar_map,
                    ep_md=epic_md,
                    meta_dir=getattr(ep, "meta_dir", ep.root),
                    cs_git_mod=_cs_git_orch,
                )
            if ep_scope in ("local_private", _SCOPE_CONFLICT):
                ep_is_priv = True
            if eff_exclude_private and ep_is_priv:
                continue
            if not _viewer_can_see_scope(eff_viewer, ep_scope):
                continue
            ep_team = str(ep_meta.get("team") or "").strip()
            if ep_team:
                team_epics.setdefault(ep_team, []).append(ep.name)

            try:
                cards, _ = eff_epic_mod.load_cards(ep, viewer=eff_viewer)
            except Exception:  # noqa: BLE001
                continue
            for cid, card in cards.items():
                if str(getattr(card, "read_state", "readable") or "readable") in ("locked", "redacted"):
                    continue
                if getattr(card, "error", None):
                    continue
                uid = f"{ep.name}/{cid}"
                vis = str(card.opt("visibility") or "").strip().lower()
                c_meta = getattr(card, "meta", None) if isinstance(getattr(card, "meta", None), dict) else {}
                c_matches_pol = bool(cns_privacy.card_matches_private_policy(card_meta=c_meta, repo_root=root))
                c_is_priv = bool(
                    ep_is_priv
                    or vis in ("private", "local_private", "repo_private")
                    or c_meta.get("private") is True
                    or c_meta.get("is_private") is True
                    or str(card.opt("stream") or "").strip().lower() == "private"
                    or c_matches_pol
                )
                c_opt_stream = str(card.opt("stream") or "").strip().lower()
                c_explicit_lp = bool(
                    _meta_flag_truthy(c_meta.get("private"))
                    or _meta_flag_truthy(c_meta.get("is_private"))
                    or _meta_flag_truthy(c_meta.get("local_private"))
                    or c_opt_stream == "private"
                )
                c_policy_lp = bool(
                    cns_privacy.card_has_local_private_policy(
                        c_meta, root, epic_root=ep.root
                    )
                )

                c_scope = _clamp_meta_explicit_scope(
                    c_meta,
                    extra_scope=getattr(card, "scope_id", None),
                    explicit_private=c_explicit_lp,
                )
                if vis and str(c_meta.get("visibility") or "").strip().lower() != vis:
                    c_scope = _cs_git_orch._clamp_boundary_scope(
                        c_scope,
                        _clamp_meta_explicit_scope({"visibility": vis}),
                    )
                if not orch_sc_ok or not orch_mnt_ok:
                    c_scope = _SCOPE_CONFLICT
                else:
                    c_path = getattr(card, "path", None)
                    if c_path is not None:
                        try:
                            if os.path.islink(str(c_path)):
                                c_scope = _SCOPE_CONFLICT
                            else:
                                cp_res = Path(c_path).resolve()
                                if orch_sidecar_map and cp_res.is_relative_to(root):
                                    c_sc_val = _sidecar_scope_lookup(
                                        orch_sidecar_map, cp_res.relative_to(root).as_posix()
                                    )
                                    if c_sc_val:
                                        c_scope = _cs_git_orch._clamp_boundary_scope(c_scope, c_sc_val)
                                for mr, m_scope in orch_mount_roots:
                                    if _mount_root_applies(root, cp_res, mr, _cs_git_orch):
                                        c_scope = _cs_git_orch._clamp_boundary_scope(c_scope, m_scope)
                        except OSError:
                            c_scope = _SCOPE_CONFLICT
                c_scope = _cs_git_orch._clamp_boundary_scope(ep_scope, c_scope)
                if c_scope in ("public", "repo_private") and c_policy_lp:
                    c_scope = "local_private"
                elif c_matches_pol and c_scope == "public":
                    c_scope = "repo_private"
                c_is_lp = bool(ep_is_priv or c_explicit_lp or c_scope == "local_private")
                if not _viewer_can_see_scope(eff_viewer, c_scope):
                    continue
                if (bool(exclude_private) and c_is_priv) or (eff_exclude_private and c_is_lp):
                    continue
                c_persona = str(card.opt("persona") or "").strip()
                c_team = str(card.opt("team") or "").strip()
                c_method = str(card.opt("methodology") or "").strip()
                c_workflow = str(card.opt("workflow") or card.opt("blueprint") or "").strip()
                c_tags = [str(tg).strip().lower() for tg in card.lst("tags")]
                c_panel_type = str(card.opt("panel_type") or "").strip()
                c_panel_fmt = str(card.opt("panel_format") or "").strip()
                c_human_role = str(card.opt("human_role") or "").strip()
                c_turn_mode = str(card.opt("turn_mode") or "").strip()
                raw_lc = card.meta.get("loop_contract") if isinstance(card.meta.get("loop_contract"), Mapping) else None

                if c_persona:
                    persona_cards.setdefault(c_persona, []).append(uid)
                    if c_persona not in personas_map:
                        loaded_p = None
                        if cns_blueprints is not None:
                            try:
                                cand_p = cns_blueprints.load_persona_template(c_persona, repo_root=root)
                                if not (eff_exclude_private and str(cand_p.get("_source") or "") == "repo"):
                                    loaded_p = cand_p
                            except Exception:  # noqa: BLE001
                                loaded_p = None
                        personas_map[c_persona] = {
                            "name": c_persona,
                            "role": str((loaded_p or {}).get("role") or c_persona),
                            "can_edit_code": bool((loaded_p or {}).get("can_edit_code", False)),
                            "allowed_write_paths": [
                                str(p) for p in ((loaded_p or {}).get("allowed_write_paths") or []) if isinstance(p, str)
                            ],
                            "recommended_model_tier": str((loaded_p or {}).get("recommended_model_tier") or "standard"),
                            "source": str((loaded_p or {}).get("_source") or "card_ref"),
                            "cards": [],
                        }

                if c_team:
                    team_cards.setdefault(c_team, []).append(uid)

                is_panel = bool(
                    c_method.lower() == "dialectical-panel"
                    or c_workflow.lower() == "dialectical-panel"
                    or c_panel_type
                    or c_panel_fmt
                    or "panel" in c_tags
                    or "dialectical" in c_tags
                )
                if is_panel:
                    notes_ex = _extract_panel_notes_excerpt(card)
                    if exclude_private and notes_ex:
                        notes_ex = cns_proof.sanitize_public_text(notes_ex, repo_root=root)
                    panels_out.append({
                        "uid": uid,
                        "id": cid,
                        "epic_id": ep.name,
                        "title": cns_proof.sanitize_public_text(card.title, repo_root=root) if exclude_private else card.title,
                        "status": card.status,
                        "panel_type": c_panel_type or "genius_team",
                        "panel_format": c_panel_fmt or "open_dialectic",
                        "human_role": c_human_role or "observer",
                        "turn_mode": c_turn_mode or "interactive",
                        "awaiting": str(card.opt("awaiting") or ""),
                        "question": (
                            cns_proof.sanitize_public_text(str(card.opt("question") or ""), repo_root=root)
                            if exclude_private
                            else str(card.opt("question") or "")
                        ),
                        "notes_excerpt": notes_ex,
                    })

                if raw_lc is not None:
                    loop_cards_out.append({
                        "uid": uid,
                        "id": cid,
                        "epic_id": ep.name,
                        "title": cns_proof.sanitize_public_text(card.title, repo_root=root) if exclude_private else card.title,
                        "status": card.status,
                        "iteration": int(raw_lc.get("iteration", 0) or 0),
                        "max_iterations": int(raw_lc.get("max_iterations", 0) or 0),
                        "exit_condition": str(raw_lc.get("exit_condition") or ""),
                        "on_stall": str(raw_lc.get("on_stall") or ""),
                        "evaluator_mode": str(raw_lc.get("evaluator_mode") or ""),
                        "loop_status": str(raw_lc.get("status") or card.status),
                    })

                wf_slug = c_workflow or (c_method if c_method and c_method.lower() != "dialectical-panel" else "")
                if wf_slug:
                    wf_entry = workflows_map.setdefault(
                        wf_slug,
                        {"name": wf_slug, "title": wf_slug, "cards": [], "source": "card_ref"},
                    )
                    if uid not in wf_entry["cards"]:
                        wf_entry["cards"].append(uid)

                if c_persona or c_team or raw_lc is not None or is_panel or wf_slug:
                    card_orch_meta[uid] = {
                        "persona": c_persona,
                        "can_edit_code": personas_map[c_persona]["can_edit_code"] if c_persona in personas_map else None,
                        "team": c_team,
                        "is_panel": is_panel,
                        "workflow": wf_slug,
                        "loop_contract": {
                            "iteration": int(raw_lc.get("iteration", 0) or 0),
                            "max_iterations": int(raw_lc.get("max_iterations", 0) or 0),
                            "status": str(raw_lc.get("status") or card.status),
                        }
                        if raw_lc is not None
                        else None,
                    }

    # Resolve named team slugs referenced by epics/cards
    for tslug in sorted(set(team_epics.keys()) | set(team_cards.keys())):
        if tslug not in teams_map:
            loaded_t = None
            if cns_blueprints is not None:
                try:
                    cand_t = cns_blueprints.load_team(tslug, repo_root=root)
                    if not (eff_exclude_private and str(cand_t.get("_source") or "") == "repo"):
                        loaded_t = cand_t
                except Exception:  # noqa: BLE001
                    loaded_t = None
            t_members = [str(m).strip() for m in ((loaded_t or {}).get("members") or []) if str(m).strip()]
            teams_map[tslug] = {
                "name": tslug,
                "title": str((loaded_t or {}).get("title") or tslug),
                "lead": str((loaded_t or {}).get("lead") or ""),
                "members": t_members,
                "human_seats": [m for m in t_members if _is_human_seat_token(m)],
                "default_workflow": str((loaded_t or {}).get("default_workflow") or ""),
                "epics": [],
                "cards": [],
                "source": str((loaded_t or {}).get("_source") or "ref"),
            }

    for slug, info in personas_map.items():
        info["cards"] = sorted(set(persona_cards.get(slug, [])))
    for tslug, tinfo in teams_map.items():
        tinfo["epics"] = sorted(set(team_epics.get(tslug, [])))
        tinfo["cards"] = sorted(set(team_cards.get(tslug, [])))

    # Repo-local custom workflows (cns/workflows/*.yaml) when not eff_exclude_private
    if not eff_exclude_private:
        try:
            wf_dir = cns_config.resolve_runtime_dir(root) / "workflows"
            if wf_dir.is_dir() and not wf_dir.is_symlink():
                for wf_file in sorted(wf_dir.glob("*.yaml")):
                    if wf_file.is_file() and not wf_file.is_symlink():
                        wf_name = wf_file.stem
                        workflows_map.setdefault(
                            wf_name,
                            {"name": wf_name, "title": wf_name, "cards": [], "source": "repo"},
                        )
        except Exception:  # noqa: BLE001
            pass

    # Enrich snapshot items in-place only when card carries orchestration metadata
    if isinstance(snapshot, dict) and isinstance(snapshot.get("items"), list) and card_orch_meta:
        for item in snapshot["items"]:
            if not isinstance(item, dict):
                continue
            om = card_orch_meta.get(str(item.get("uid") or "").strip())
            if not om:
                continue
            if om["persona"]:
                item["persona"] = om["persona"]
                item["persona_can_edit_code"] = om["can_edit_code"]
            if om["team"]:
                item["team"] = om["team"]
            if om["is_panel"]:
                item["is_panel"] = True
            if om["workflow"]:
                item["workflow"] = om["workflow"]
            if om["loop_contract"] is not None:
                item["loop_contract"] = om["loop_contract"]

    personas_out = [personas_map[k] for k in sorted(personas_map)]
    teams_out = [teams_map[k] for k in sorted(teams_map)]
    workflows_out = [workflows_map[k] for k in sorted(workflows_map)]
    opted_in = bool(personas_out or teams_out or panels_out or workflows_out or loop_cards_out)
    return {
        "opted_in": opted_in,
        "personas": personas_out,
        "teams": teams_out,
        "panels": panels_out,
        "workflows": workflows_out,
        "loop_cards": loop_cards_out,
    }


def _redact_reporting_payload_for_privacy(rep: dict[str, Any]) -> dict[str, Any]:
    out = dict(rep)
    if isinstance(out.get("budget"), dict):
        bud = dict(out["budget"])
        bud["spent_usd_24h"] = None
        bud["session_cost_usd"] = None
        bud["redacted"] = True
        out["budget"] = bud
    clean_hist: list[Any] = []
    for row in out.get("history") or ():
        if isinstance(row, dict):
            rcopy = dict(row)
            if isinstance(rcopy.get("budget"), dict):
                rbud = dict(rcopy["budget"])
                rbud["spent_usd_24h"] = None
                rbud["session_cost_usd"] = None
                rbud["redacted"] = True
                rcopy["budget"] = rbud
            clean_hist.append(rcopy)
        else:
            clean_hist.append(row)
    out["history"] = clean_hist
    out["status_md_path"] = "<local-only>"
    out["log_path"] = "<local-only>"
    out["redacted"] = True
    return out


def _filter_quarantined_cards_for_viewer(
    repo_root: Path,
    card_uids: Any,
    *,
    viewer: Any = None,
    exclude_private: bool = False,
    epic_mod: Any = None,
) -> list[str]:
    """Filter quarantined card UIDs against per-card scope and ``viewer`` clearance."""
    raw_list = [str(q).strip() for q in (card_uids or ()) if str(q or "").strip()]
    if not raw_list:
        return []
    if viewer is None and not exclude_private:
        return raw_list
    eff_viewer = streams._resolve_viewer_context(
        viewer=viewer,
        exclude_private=True if (exclude_private and viewer is None) else None,
        default_exclude_private=bool(exclude_private),
        repo_root=repo_root,
    )
    need_strict = bool(
        exclude_private
        or eff_viewer.is_static_export
        or not eff_viewer.can_see("local_private")
        or not eff_viewer.can_see("repo_private")
    )
    try:
        import epic as _ep_mod_q  # noqa: PLC0415

        em = epic_mod if epic_mod is not None else _ep_mod_q
        import cns_storage_git as _cs_git_q  # noqa: PLC0415

        policy = cns_privacy.load_privacy_policy(repo_root)
        cfg_streams = cns_privacy._load_all_configured_streams(repo_root)
        epics = list(em._iter_repo_epics_for_board(repo_root))
        repo_res = repo_root.resolve()
        sc_ok, sidecar_map = _load_merged_sidecar_scope_map(repo_res)
        if not sc_ok:
            return []
        mnt_ok, mount_scope_roots = _load_mount_scope_roots(repo_res)
        if not mnt_ok:
            return []
        seen_ep_roots = {ep.root.resolve() for ep in epics}
        symlink_meta_epics: list[Path] = []
        epics.extend(
            _discover_extra_epics_for_scope(
                repo_res,
                em,
                seen_roots=seen_ep_roots,
                cfg_streams=cfg_streams,
                mount_scope_roots=mount_scope_roots,
                mount_scope_ok=mnt_ok,
                out_symlink_epics=symlink_meta_epics,
            )
        )
        symlink_blocked_names = {p.name for p in symlink_meta_epics if p.name}
        ep_by_name = {ep.name: ep for ep in epics}
    except Exception:  # noqa: BLE001 — fail closed on scope resolution error
        return []

    viewer_key = str(getattr(eff_viewer, "viewer_clearance_hash", "") or "")
    ep_scopes_by_viewer: dict[tuple[str, str], tuple[bool, str]] = {}
    blocked_ep_cks: set[tuple[str, str]] = set()
    cards_by_viewer_ep: dict[tuple[str, str], dict[str, Any] | None] = {}
    kept: list[str] = []
    for uid in raw_list:
        if "/" in uid:
            ep_name, cid = uid.split("/", 1)
        else:
            ep_name, cid = "", uid
        if ep_name and ep_name in symlink_blocked_names:
            continue
        ep = ep_by_name.get(ep_name) if ep_name else None
        scan_failed = False
        if ep is None:
            for cand_ep in epics:
                v_ck = (viewer_key, cand_ep.name)
                if v_ck not in cards_by_viewer_ep:
                    try:
                        c_map, _ = em.load_cards(cand_ep, viewer=eff_viewer)
                        cards_by_viewer_ep[v_ck] = c_map
                    except Exception:  # noqa: BLE001 — fail closed on StorageError/read error
                        cards_by_viewer_ep[v_ck] = None
                cached_map = cards_by_viewer_ep[v_ck]
                if cached_map is None:
                    scan_failed = True
                    continue
                if cid in cached_map:
                    ep = cand_ep
                    break
        if ep is None:
            if not need_strict and not scan_failed:
                kept.append(uid)
            continue
        ep_ck = (viewer_key, ep.name)
        if ep_ck in blocked_ep_cks:
            continue
        if ep_ck not in ep_scopes_by_viewer:
            ep_meta: dict[str, Any] = {}
            meta_dir = getattr(ep, "meta_dir", ep.root)
            ep_md_cands = (
                meta_dir / "EPIC.md",
                ep.root / "_cns" / "EPIC.md",
                ep.root / "_eos" / "EPIC.md",
                ep.root / "EPIC.md",
            )
            if _has_symlink_epic_meta_dir(ep.root) or any(cand.is_symlink() for cand in ep_md_cands):
                blocked_ep_cks.add(ep_ck)
                continue
            ep_md_cand = next((cand for cand in ep_md_cands if cand.is_file()), None)
            ep_md: Path | None = None
            if ep_md_cand is not None:
                ep_md = ep_md_cand
                try:
                    parsed, _ = cns_privacy._split_card_front_matter(ep_md)
                    if isinstance(parsed, dict):
                        ep_meta = parsed
                    else:
                        blocked_ep_cks.add(ep_ck)
                        continue
                except Exception:  # noqa: BLE001
                    blocked_ep_cks.add(ep_ck)
                    continue
            ep_is_lp_e, ep_scope_e = _resolve_epic_stream_scope(
                repo_root,
                ep.root,
                ep_meta,
                configured_streams=cfg_streams,
                mount_scope_roots=mount_scope_roots,
                mount_scope_ok=mnt_ok,
            )
            if sidecar_map:
                ep_scope_e = _narrow_epic_scope_with_sidecar(
                    repo_res,
                    ep.root,
                    ep_scope_e,
                    sidecar_map,
                    ep_md=ep_md,
                    meta_dir=meta_dir,
                    cs_git_mod=_cs_git_q,
                )
            ep_is_lp_e = bool(ep_is_lp_e or ep_scope_e in ("local_private", _SCOPE_CONFLICT))
            ep_scopes_by_viewer[ep_ck] = (ep_is_lp_e, ep_scope_e)
        ep_is_lp, ep_scope = ep_scopes_by_viewer[ep_ck]
        if not _viewer_can_see_scope(eff_viewer, ep_scope):
            continue
        if ep_ck not in cards_by_viewer_ep:
            try:
                c_map, _ = em.load_cards(ep, viewer=eff_viewer)
                cards_by_viewer_ep[ep_ck] = c_map
            except Exception:  # noqa: BLE001 — fail closed on StorageError/read error
                cards_by_viewer_ep[ep_ck] = None
        ep_cards = cards_by_viewer_ep[ep_ck]
        if ep_cards is None:
            continue
        card = ep_cards.get(cid)
        if card is None:
            if not need_strict:
                kept.append(uid)
            continue
        if str(getattr(card, "read_state", "readable") or "readable") in ("locked", "redacted"):
            continue
        c_meta = card.meta if isinstance(getattr(card, "meta", None), dict) else {}
        c_opt_fn = getattr(card, "opt", None)
        c_opt_stream = str((c_opt_fn("stream") if callable(c_opt_fn) else "") or "").strip().lower()
        c_explicit_lp = bool(
            _meta_flag_truthy(c_meta.get("private"))
            or _meta_flag_truthy(c_meta.get("is_private"))
            or _meta_flag_truthy(c_meta.get("local_private"))
            or c_opt_stream == "private"
        )
        c_policy_lp = bool(
            cns_privacy.card_has_local_private_policy(
                c_meta, repo_root, epic_root=ep.root, policy=policy
            )
        )
        c_matches_pol = bool(
            cns_privacy.card_matches_private_policy(
                card_meta=c_meta, policy=policy, repo_root=repo_root
            )
        )
        c_attr_scope = getattr(card, "scope_id", None)
        c_scope = _clamp_meta_explicit_scope(
            c_meta,
            extra_scope=c_attr_scope,
            explicit_private=c_explicit_lp,
        )
        c_path = getattr(card, "path", None)
        if not sc_ok or not mnt_ok:
            c_scope = _SCOPE_CONFLICT
        elif c_path is not None:
            try:
                cp_res = Path(c_path).resolve()
                if sidecar_map and cp_res.is_relative_to(repo_res):
                    sc_val = _sidecar_scope_lookup(
                        sidecar_map, cp_res.relative_to(repo_res).as_posix()
                    )
                    if sc_val:
                        c_scope = _cs_git_q._clamp_boundary_scope(c_scope, sc_val)
                for mr, m_scope in mount_scope_roots:
                    if _mount_root_applies(repo_res, cp_res, mr, _cs_git_q):
                        c_scope = _cs_git_q._clamp_boundary_scope(c_scope, m_scope)
            except Exception:  # noqa: BLE001
                continue
        c_scope = _cs_git_q._clamp_boundary_scope(ep_scope, c_scope)
        if c_scope in ("public", "repo_private") and c_policy_lp:
            c_scope = "local_private"
        elif c_matches_pol and c_scope == "public":
            c_scope = "repo_private"
        if not _viewer_can_see_scope(eff_viewer, c_scope):
            continue
        kept.append(uid)
    return kept


def _collect_autopilot_report_payload(
    ctx: _RepoContext,
    *,
    since: str = "24h",
    history: int = 10,
    epic_id: str | None = None,
    include_markdown: bool = False,
    site_repo_cfg: dict[str, Any] | None = None,
    live_state: Mapping[str, Any] | None = None,
    exclude_private: bool | None = None,
    viewer: Any = None,
) -> dict[str, Any]:
    cns_kern_mod = _load_eos_autopilot_kernel()
    eff_v, eff_bin_excl = ctx._resolve_eff_viewer(viewer)
    excl_priv = bool(
        eff_bin_excl
        or eff_v.is_static_export
        or not eff_v.can_see("local_private")
        if exclude_private is None
        else (exclude_private or eff_bin_excl or eff_v.is_static_export or not eff_v.can_see("local_private"))
    )
    if cns_kern_mod is None or not hasattr(cns_kern_mod, "build_autopilot_status_report"):
        return {
            "ok": False,
            "error": "autopilot_kernel_unavailable",
            "repo_id": ctx.repo_id,
            "exclude_private": excl_priv,
            "state": "idle",
            "escalation_tier": 0,
            "history": [],
        }
    if site_repo_cfg is None:
        try:
            site_repo_cfg = (
                cns_config.load_repo_config(path=ctx.config_path, repo_root=ctx.repo_root)
                if getattr(ctx, "config_path", None) is not None
                else cns_config.load_repo_config(repo_root=ctx.repo_root)
            )
        except Exception:  # noqa: BLE001
            site_repo_cfg = {}
    rep_cfg = cns_config.load_autopilot_reporting_config(site_repo_cfg)
    sc_ok_rep, _ = _load_merged_sidecar_scope_map(ctx.repo_root)
    mnt_ok_rep, _ = _load_mount_scope_roots(ctx.repo_root)
    rep_scope_warnings: list[str] = []
    if not sc_ok_rep:
        rep_scope_warnings.append("storage_scopes_sidecar_invalid_fail_closed")
    if not mnt_ok_rep:
        rep_scope_warnings.append("storage_mounts_config_invalid_fail_closed")
    if rep_scope_warnings:
        fail_msg = "; ".join(rep_scope_warnings)
        out_fc: dict[str, Any] = {
            "ok": False,
            "fail_closed": True,
            "scope_warnings": list(rep_scope_warnings),
            "repo_id": ctx.repo_id,
            "exclude_private": excl_priv,
            "config": rep_cfg,
            "state": "fail_closed",
            "escalation_tier": 3,
            "summary_one_liner": fail_msg,
            "active_run": None,
            "progress_since_last_report": None,
            "budget": {},
            "breakers": {"quarantined_cards": [], "consecutive_failures": 0},
            "blockers": [],
            "why_stopped": {"code": "scope_config_fail_closed", "summary": fail_msg},
            "what_succeeded": [],
            "question_for_human": None,
            "resume_command": None,
            "history": [],
            "latest": None,
            "status_markdown": "" if include_markdown else None,
            "error": fail_msg,
        }
        if excl_priv:
            out_fc = _redact_reporting_payload_for_privacy(out_fc)
        return out_fc
    rep = cns_kern_mod.build_autopilot_status_report(
        ctx.repo_root,
        since=since,
        history=history,
        epic=epic_id,
        include_markdown=include_markdown,
        exclude_private=bool(exclude_private is True),
        viewer=eff_v,
        repo_config=site_repo_cfg,
        live_state=live_state,
    )
    rep_copy = dict(rep)
    if rep_copy.get("fail_closed"):
        rep_fc_warns = list(rep_copy.get("scope_warnings") or ["scope_config_fail_closed"])
        rep_fc_msg = "; ".join(str(w) for w in rep_fc_warns)
        out_kfc: dict[str, Any] = {
            "ok": False,
            "fail_closed": True,
            "scope_warnings": rep_fc_warns,
            "repo_id": ctx.repo_id,
            "exclude_private": excl_priv,
            "config": rep_cfg,
            "state": "fail_closed",
            "escalation_tier": 3,
            "summary_one_liner": rep_fc_msg,
            "active_run": None,
            "progress_since_last_report": None,
            "budget": {},
            "breakers": {"quarantined_cards": [], "consecutive_failures": 0},
            "blockers": [],
            "why_stopped": {"code": "scope_config_fail_closed", "summary": rep_fc_msg},
            "what_succeeded": [],
            "question_for_human": None,
            "resume_command": None,
            "history": [],
            "latest": None,
            "status_markdown": "" if include_markdown else None,
            "error": rep_fc_msg,
        }
        if excl_priv:
            out_kfc = _redact_reporting_payload_for_privacy(out_kfc)
        return out_kfc
    blocked_scope = dict(
        streams.collect_private_board_scope(
            ctx.repo_root,
            config_path=ctx.config_path,
            extra_streams_path=ctx.extra_streams_path,
            viewer=eff_v,
        )
    )
    priv_epics, priv_rels, priv_card_uids, priv_only_cids, iso_anchors = _collect_autopilot_scope_index(
        ctx.repo_root,
        ctx.epic_mod,
        viewer=eff_v,
    )
    if priv_epics or priv_rels or priv_card_uids or priv_only_cids:
        b_ep = {str(x).strip() for x in (blocked_scope.get("priv_epic_names") or ()) if str(x or "").strip()}
        b_rel = {str(x).strip() for x in (blocked_scope.get("priv_rel_paths") or ()) if str(x or "").strip()}
        b_uids = {str(x).strip() for x in (blocked_scope.get("priv_card_uids") or ()) if str(x or "").strip()}
        b_cids = {str(x).strip() for x in (blocked_scope.get("unique_priv_cids") or ()) if str(x or "").strip()}
        b_ep.update(priv_epics)
        b_rel.update(priv_rels)
        b_uids.update(priv_card_uids)
        b_cids.update(priv_only_cids)
        blocked_scope["priv_epic_names"] = b_ep
        blocked_scope["priv_rel_paths"] = b_rel
        blocked_scope["priv_card_uids"] = b_uids
        blocked_scope["unique_priv_cids"] = b_cids
        tok_alts = sorted({t for t in (b_ep | b_uids | b_cids) if t}, key=len, reverse=True)
        blocked_scope["token_re"] = (
            re.compile(r"(?<![A-Za-z0-9_/-])(?:" + "|".join(re.escape(t) for t in tok_alts) + r")(?![A-Za-z0-9_/-])")
            if tok_alts
            else None
        )
    eff_filter_excl = bool(excl_priv and eff_v is None)
    if isinstance(rep_copy.get("breakers"), Mapping):
        brk_c = dict(rep_copy["breakers"])
        brk_c["quarantined_cards"] = _filter_quarantined_cards_for_viewer(
            ctx.repo_root,
            brk_c.get("quarantined_cards"),
            viewer=eff_v,
            exclude_private=eff_filter_excl,
            epic_mod=ctx.epic_mod,
        )
        rep_copy["breakers"] = brk_c
    if "blockers" in rep_copy and hasattr(cns_kern_mod, "_filter_status_blockers_for_viewer"):
        rep_copy["blockers"] = cns_kern_mod._filter_status_blockers_for_viewer(
            ctx.repo_root,
            rep_copy.get("blockers"),
            viewer=eff_v,
            exclude_private=eff_filter_excl,
            blocked_scope=blocked_scope,
            streams_mod=streams,
        )
    if "what_succeeded" in rep_copy:
        rep_copy["what_succeeded"] = _filter_quarantined_cards_for_viewer(
            ctx.repo_root,
            rep_copy.get("what_succeeded"),
            viewer=eff_v,
            exclude_private=eff_filter_excl,
            epic_mod=ctx.epic_mod,
        )
    top_hist_dropped = False
    if isinstance(rep_copy.get("history"), list):
        hist_c: list[Any] = []
        for h_idx, hrow in enumerate(rep_copy["history"]):
            if isinstance(hrow, Mapping):
                if _is_autopilot_record_private(
                    hrow,
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                    viewer=eff_v,
                    check_is_private_flag=eff_filter_excl,
                    isolated_anchors=iso_anchors,
                ):
                    if h_idx == 0:
                        top_hist_dropped = True
                    continue
                if hasattr(cns_kern_mod, "_scrub_status_history_row_for_viewer"):
                    hr = cns_kern_mod._scrub_status_history_row_for_viewer(
                        hrow,
                        repo_root=ctx.repo_root,
                        viewer=eff_v,
                        exclude_private=eff_filter_excl,
                        blocked_scope=blocked_scope,
                        streams_mod=streams,
                    )
                else:
                    hr = dict(hrow)
                if isinstance(hr.get("breakers"), Mapping):
                    hb = dict(hr["breakers"])
                    hb["quarantined_cards"] = _filter_quarantined_cards_for_viewer(
                        ctx.repo_root,
                        hb.get("quarantined_cards"),
                        viewer=eff_v,
                        exclude_private=eff_filter_excl,
                        epic_mod=ctx.epic_mod,
                    )
                    hr["breakers"] = hb
                hist_c.append(hr)
            else:
                hist_c.append(hrow)
        rep_copy["history"] = hist_c
    if top_hist_dropped:
        new_top = rep_copy["history"][0] if rep_copy.get("history") and isinstance(rep_copy["history"][0], Mapping) else {}
        rep_copy["why_stopped"] = new_top.get("why_stopped")
        rep_copy["question_for_human"] = new_top.get("question_for_human")
    if hasattr(cns_kern_mod, "_scrub_text_for_blocked_scope"):
        if isinstance(rep_copy.get("why_stopped"), Mapping):
            ws_c = dict(rep_copy["why_stopped"])
            if ws_c.get("summary"):
                ws_c["summary"] = cns_kern_mod._scrub_text_for_blocked_scope(
                    str(ws_c["summary"]),
                    blocked_scope,
                )
            if ws_c.get("code"):
                ws_c["code"] = cns_kern_mod._scrub_text_for_blocked_scope(
                    str(ws_c["code"]),
                    blocked_scope,
                )
            rep_copy["why_stopped"] = ws_c
        if rep_copy.get("question_for_human"):
            rep_copy["question_for_human"] = cns_kern_mod._scrub_text_for_blocked_scope(
                str(rep_copy["question_for_human"]),
                blocked_scope,
            )
        if rep_copy.get("status_markdown"):
            rep_copy["status_markdown"] = cns_kern_mod._scrub_text_for_blocked_scope(
                str(rep_copy["status_markdown"]),
                blocked_scope,
            )
    out: dict[str, Any] = {
        "ok": True,
        "repo_id": ctx.repo_id,
        "exclude_private": excl_priv,
        "config": rep_cfg,
        **rep_copy,
        "latest": rep_copy["history"][0] if rep_copy.get("history") else None,
    }
    if excl_priv:
        out = _redact_reporting_payload_for_privacy(out)
    return out


def _collect_autopilot_dry_run_payload(
    ctx: _RepoContext,
    *,
    epic_id: str | None = None,
    profile_name: str = "basic",
    max_workers: int | None = None,
    exclude_private: bool | None = None,
    viewer: Any = None,
) -> dict[str, Any]:
    _eff_v, eff_bin_excl = ctx._resolve_eff_viewer(viewer)
    excl_priv = bool(eff_bin_excl if exclude_private is None else (exclude_private or eff_bin_excl))
    ap_mod = _load_cns_autopilot_module(ctx.repo_root)
    if ap_mod is not None and hasattr(ap_mod, "dispatch_epic"):
        res = ap_mod.dispatch_epic(
            ctx.repo_root,
            epic_path=epic_id,
            dry_run=True,
            once=True,
            profile_name=profile_name or "basic",
            max_workers=max_workers,
            exclude_private=bool(exclude_private is True),
            viewer=_eff_v,
        )
        out = dict(res)
        out["repo_id"] = ctx.repo_id
        out["module_installed"] = True
        if excl_priv and isinstance(out.get("budget"), dict):
            bud = dict(out["budget"])
            bud["spent_usd"] = None
            bud["cap_usd"] = None
            bud["redacted"] = True
            out["budget"] = bud
        return out

    # Fallback when modules/autopilot/ is not installed in the repo: $0 read-only ready check
    ready_items: list[dict[str, Any]] = []
    if ctx.epic_mod is not None:
        try:
            import cns_storage_git as _cs_git_dr  # noqa: PLC0415

            dr_repo_res = ctx.repo_root.resolve()
            dr_sc_ok, dr_sidecar_map = _load_merged_sidecar_scope_map(dr_repo_res)
            dr_mnt_ok, dr_mount_roots = _load_mount_scope_roots(dr_repo_res)
            dr_cfg_streams = cns_privacy._load_all_configured_streams(ctx.repo_root)
            for ep in _discover_epics_for_site(ctx.repo_root, ctx.epic_mod):
                if epic_id and ep.name != epic_id:
                    continue
                ep_meta_dr: dict[str, Any] = {}
                ep_md = next(
                    (
                        cand
                        for cand in (getattr(ep, "meta_dir", ep.root) / "EPIC.md", ep.root / "EPIC.md")
                        if cand.is_file() and not cand.is_symlink()
                    ),
                    None,
                )
                if ep_md is not None:
                    try:
                        ep_meta_dr, _ = cns_privacy._split_card_front_matter(ep_md)
                        if not isinstance(ep_meta_dr, dict):
                            ep_meta_dr = {}
                    except Exception:  # noqa: BLE001
                        ep_meta_dr = {}
                ep_is_priv, ep_scope = _resolve_epic_stream_scope(
                    ctx.repo_root,
                    ep.root,
                    ep_meta_dr,
                    configured_streams=dr_cfg_streams,
                    mount_scope_roots=dr_mount_roots,
                    mount_scope_ok=dr_mnt_ok,
                )
                if not dr_sc_ok:
                    ep_scope = _SCOPE_CONFLICT
                elif dr_sidecar_map:
                    ep_scope = _narrow_epic_scope_with_sidecar(
                        dr_repo_res,
                        ep.root,
                        ep_scope,
                        dr_sidecar_map,
                        ep_md=ep_md,
                        meta_dir=getattr(ep, "meta_dir", ep.root),
                        cs_git_mod=_cs_git_dr,
                    )
                if excl_priv and ep_is_priv:
                    continue
                if not _viewer_can_see_scope(_eff_v, ep_scope):
                    continue
                cards, _ = ctx.epic_mod.load_cards(ep, viewer=_eff_v)
                for rc in ctx.epic_mod.ready_cards(cards, repo_root=ctx.repo_root):
                    if str(getattr(rc, "read_state", "readable") or "readable") in ("locked", "redacted"):
                        continue
                    rc_meta = getattr(rc, "meta", None) if isinstance(getattr(rc, "meta", None), dict) else {}
                    rc_vis = str(rc.opt("visibility") or "").strip().lower()
                    rc_matches_pol = bool(
                        cns_privacy.card_matches_private_policy(card_meta=rc_meta, repo_root=ctx.repo_root)
                    )
                    rc_vis_is_priv = rc_vis in ("private", "local_private", "repo_private")
                    rc_is_priv = bool(
                        ep_is_priv
                        or rc_vis_is_priv
                        or rc_meta.get("private") is True
                        or rc_meta.get("is_private") is True
                        or rc_matches_pol
                    )
                    rc_opt_stream = str(rc.opt("stream") or "").strip().lower()
                    rc_explicit_lp = bool(
                        _meta_flag_truthy(rc_meta.get("private"))
                        or _meta_flag_truthy(rc_meta.get("is_private"))
                        or _meta_flag_truthy(rc_meta.get("local_private"))
                        or rc_opt_stream == "private"
                    )
                    rc_policy_lp = bool(
                        cns_privacy.card_has_local_private_policy(
                            rc_meta, ctx.repo_root, epic_root=ep.root
                        )
                    )
                    rc_scope = _clamp_meta_explicit_scope(
                        rc_meta,
                        extra_scope=getattr(rc, "scope_id", None),
                        explicit_private=rc_explicit_lp,
                    )
                    if rc_vis and str(rc_meta.get("visibility") or "").strip().lower() != rc_vis:
                        rc_scope = _cs_git_dr._clamp_boundary_scope(
                            rc_scope,
                            _clamp_meta_explicit_scope({"visibility": rc_vis}),
                        )
                    if not dr_sc_ok or not dr_mnt_ok:
                        rc_scope = _SCOPE_CONFLICT
                    else:
                        rc_path = getattr(rc, "path", None)
                        if rc_path is not None:
                            try:
                                rcp_res = Path(rc_path).resolve()
                                if dr_sidecar_map and rcp_res.is_relative_to(dr_repo_res):
                                    rc_sc_val = _sidecar_scope_lookup(
                                        dr_sidecar_map, rcp_res.relative_to(dr_repo_res).as_posix()
                                    )
                                    if rc_sc_val:
                                        rc_scope = _cs_git_dr._clamp_boundary_scope(rc_scope, rc_sc_val)
                                for mr, m_scope in dr_mount_roots:
                                    if _mount_root_applies(dr_repo_res, rcp_res, mr, _cs_git_dr):
                                        rc_scope = _cs_git_dr._clamp_boundary_scope(rc_scope, m_scope)
                            except OSError:
                                rc_scope = _SCOPE_CONFLICT
                    rc_scope = _cs_git_dr._clamp_boundary_scope(ep_scope, rc_scope)
                    if rc_scope in ("public", "repo_private") and rc_policy_lp:
                        rc_scope = "local_private"
                    elif rc_matches_pol and rc_scope == "public":
                        rc_scope = "repo_private"
                    rc_is_lp = bool(ep_is_priv or rc_explicit_lp or rc_scope == "local_private")
                    if not _viewer_can_see_scope(_eff_v, rc_scope):
                        continue
                    if (exclude_private is True and rc_is_priv) or (excl_priv and rc_is_lp):
                        continue
                    ready_items.append({"card_uid": f"{ep.name}/{rc.id}", "outcome": "ready_preview", "reason": "autopilot_module_not_installed"})
        except Exception:  # noqa: BLE001
            pass
    return {
        "ok": True,
        "dry_run": True,
        "module_installed": False,
        "repo_id": ctx.repo_id,
        "gate_reason": "autopilot_module_not_installed",
        "dispatched": ready_items[:10],
        "ready_count": len(ready_items),
        "install_hint": "python3 scripts/install.py --destination . --upgrade --with-module autopilot",
    }


def _collect_autopilot_status_payload(
    ctx: _RepoContext,
    *,
    exclude_private: bool | None = None,
    viewer: Any = None,
) -> dict[str, Any]:
    repo_root = ctx.repo_root
    _eff_v, eff_bin_excl = ctx._resolve_eff_viewer(viewer)
    excl_priv = bool(eff_bin_excl if exclude_private is None else (exclude_private or eff_bin_excl))
    ap_has_isolated = _viewer_has_isolated_scope(_eff_v) and not bool(getattr(_eff_v, "is_static_export", False))
    use_binary_priv_sets = bool(excl_priv and not ap_has_isolated)
    block_local_dotdirs = _eff_v is None or bool(getattr(_eff_v, "is_static_export", False)) or not _eff_v.can_see("local_private")
    sc_ok_ap, _ = _load_merged_sidecar_scope_map(repo_root)
    mnt_ok_ap, _ = _load_mount_scope_roots(repo_root)
    ap_scope_warnings: list[str] = []
    if not sc_ok_ap:
        ap_scope_warnings.append("storage_scopes_sidecar_invalid_fail_closed")
    if not mnt_ok_ap:
        ap_scope_warnings.append("storage_mounts_config_invalid_fail_closed")
    ap_fail_closed = (not sc_ok_ap) or (not mnt_ok_ap)
    priv_epics, priv_rels, priv_card_uids, priv_only_cids, iso_anchors = _collect_autopilot_scope_index(
        repo_root,
        ctx.epic_mod,
        viewer=_eff_v,
    )
    has_blocked_scope = bool(ap_fail_closed or excl_priv or priv_epics or priv_rels or priv_card_uids or priv_only_cids)

    # 1. Kill-switch state
    try:
        ks_raw = cns_board.get_kill_switch_state(repo_root)
        kill_switch = _sanitize_kill_switch_payload(ks_raw)
    except Exception as exc:  # noqa: BLE001
        kill_switch = {
            "active": True,
            "corrupted": True,
            "reason": str(exc)[:240],
            "terminated": [],
            "escalated_sigkill": [],
            "skipped_unmanaged": [],
        }
    if ap_fail_closed:
        for ks_txt_k in ("reason", "clear_reason"):
            if isinstance(kill_switch.get(ks_txt_k), str) and kill_switch[ks_txt_k]:
                kill_switch[ks_txt_k] = "[redacted_fail_closed]"
        for ks_list_k in ("terminated", "escalated_sigkill", "skipped_unmanaged"):
            if isinstance(kill_switch.get(ks_list_k), list):
                kill_switch[ks_list_k] = []
    elif has_blocked_scope:
        for ks_txt_k in ("reason", "clear_reason"):
            if isinstance(kill_switch.get(ks_txt_k), str) and kill_switch[ks_txt_k]:
                kill_switch[ks_txt_k] = _scrub_kill_switch_text(
                    kill_switch[ks_txt_k],
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                    block_local_dotdirs=block_local_dotdirs,
                    repo_root=repo_root,
                    excl_priv=use_binary_priv_sets,
                )
        for ks_list_k in ("terminated", "escalated_sigkill", "skipped_unmanaged"):
            if isinstance(kill_switch.get(ks_list_k), list) and kill_switch[ks_list_k]:
                kill_switch[ks_list_k] = _scrub_blocked_refs_in_payload(
                    kill_switch[ks_list_k],
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                )

    # 2. Budget pacing state
    cns_dev_mod = _load_eos_device()
    budget: dict[str, Any] = {
        "spent_usd": 0.0,
        "cap_usd": None,
        "ratio": 0.0,
        "pct": 0.0,
        "spend_band": "red" if kill_switch.get("active") else "green",
        "action": "hard_halt" if kill_switch.get("active") else "allow_full",
        "reason": "",
        "kill_switch_active": bool(kill_switch.get("active", False)),
        "hard_cap_breached": False,
    }
    if cns_dev_mod is not None:
        try:
            site_repo_cfg = (
                cns_config.load_repo_config(path=ctx.config_path, repo_root=repo_root)
                if getattr(ctx, "config_path", None) is not None
                else None
            )
            raw_budget = cns_dev_mod.get_current_budget_band(repo_root, repo_config=site_repo_cfg)
            ratio_val = float(raw_budget.get("ratio") or 0.0)
            budget = {
                **raw_budget,
                "pct": round(max(0.0, min(100.0, ratio_val * 100.0)), 1),
            }
        except Exception as exc:  # noqa: BLE001
            budget["error"] = str(exc)[:240]

    # 3. Active Agent Registry
    agents: list[dict[str, Any]] = []
    if not ap_fail_closed:
        try:
            raw_agents = cns_board.list_agent_registry(
                repo_root,
                include_inactive=False,
                exclude_private=use_binary_priv_sets,
            )
            for rec in raw_agents:
                if not isinstance(rec, dict):
                    continue
                if has_blocked_scope and _is_autopilot_record_private(
                    rec,
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                    viewer=_eff_v,
                    check_is_private_flag=use_binary_priv_sets,
                    isolated_anchors=iso_anchors,
                ):
                    continue
                item = dict(rec)
                if has_blocked_scope and isinstance(item.get("note"), str) and item["note"]:
                    item["note"] = _scrub_blocked_scope_text(
                        item["note"], priv_epics, priv_rels, priv_card_uids, priv_only_cids
                    )
                if excl_priv:
                    item.pop("worktree", None)
                    item.pop("host", None)
                    item.pop("user", None)
                agents.append(item)
        except Exception:  # noqa: BLE001
            agents = []

    # 4. Zero-Token Reflex status
    cns_ref_mod = _load_eos_reflex()
    reflex: dict[str, Any] = {
        "ok": False,
        "config": {"rules_count": 0, "enabled_rules_count": 0},
        "rules": [],
        "hop_counts": {},
        "last_fired_at": {},
        "recent_events": [],
        "counters": {},
    }
    if ap_fail_closed:
        reflex["error"] = "; ".join(ap_scope_warnings)
    elif cns_ref_mod is not None:
        try:
            reflex = cns_ref_mod.get_reflex_status(
                repo_root,
                exclude_private=use_binary_priv_sets,
                viewer=_eff_v,
            )
            if has_blocked_scope:
                reflex = _filter_reflex_status_for_viewer(
                    reflex,
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                    viewer=_eff_v,
                    check_is_private_flag=use_binary_priv_sets,
                    isolated_anchors=iso_anchors,
                )
        except Exception as exc:  # noqa: BLE001
            reflex["error"] = str(exc)[:240]
            if has_blocked_scope:
                reflex["error"] = _scrub_blocked_scope_text(
                    reflex["error"], priv_epics, priv_rels, priv_card_uids, priv_only_cids
                )

    # 5. Admitted Skills & Observations
    cns_sk_mod = _load_eos_skills()
    skills: dict[str, Any] = {
        "ok": False,
        "observations_count": 0,
        "quarantined_count": 0,
        "admitted_count": 0,
        "verified_count": 0,
        "revoked_count": 0,
        "tampered_count": 0,
        "tampered": [],
        "errors": [],
        "verified_ids": [],
        "observations": [],
        "admitted_skills": [],
    }
    if ap_fail_closed:
        skills["errors"] = list(ap_scope_warnings)
    elif cns_sk_mod is not None:
        try:
            skills = cns_sk_mod.get_skills_status(repo_root, exclude_private=use_binary_priv_sets, limit=20)
            try:
                all_obs = cns_sk_mod.list_observations(
                    repo_root, exclude_private=use_binary_priv_sets, include_fenced=True, limit=0
                )
            except Exception:  # noqa: BLE001
                all_obs = list(skills.get("observations") or [])
            filtered_obs = [
                o
                for o in all_obs
                if isinstance(o, dict)
                and not _is_autopilot_record_private(
                    o,
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                    viewer=_eff_v,
                    check_is_private_flag=use_binary_priv_sets,
                    isolated_anchors=iso_anchors,
                )
            ]
            excluded_obs_ids = {
                str(o.get("observation_id") or "").strip()
                for o in all_obs
                if isinstance(o, dict)
                and _is_autopilot_record_private(
                    o,
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                    viewer=_eff_v,
                    check_is_private_flag=use_binary_priv_sets,
                    isolated_anchors=iso_anchors,
                )
                and str(o.get("observation_id") or "").strip()
            }
            skills["observations"] = filtered_obs[:20]
            skills["observations_count"] = len(filtered_obs)
            skills["quarantined_count"] = sum(
                1 for o in filtered_obs if str(o.get("status") or "").lower() == "quarantined"
            )

            try:
                all_sk = cns_sk_mod.list_admitted_skills(
                    repo_root,
                    include_revoked=False,
                    exclude_private=use_binary_priv_sets,
                    include_fenced=True,
                    limit=0,
                )
            except Exception:  # noqa: BLE001
                all_sk = list(skills.get("admitted_skills") or [])
            filtered_sk = [
                s
                for s in all_sk
                if isinstance(s, dict)
                and not _is_autopilot_record_private(
                    s,
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                    viewer=_eff_v,
                    check_is_private_flag=use_binary_priv_sets,
                    isolated_anchors=iso_anchors,
                )
            ]
            excluded_skill_ids = {
                str(s.get("skill_id") or "").strip()
                for s in all_sk
                if isinstance(s, dict)
                and _is_autopilot_record_private(
                    s,
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                    viewer=_eff_v,
                    check_is_private_flag=use_binary_priv_sets,
                    isolated_anchors=iso_anchors,
                )
                and str(s.get("skill_id") or "").strip()
            }
            for s in all_sk:
                if isinstance(s, dict):
                    sid_v = str(s.get("skill_id") or "").strip()
                    oid_v = str(s.get("observation_id") or "").strip()
                    if sid_v in excluded_skill_ids and oid_v:
                        excluded_obs_ids.add(oid_v)
            skills["admitted_skills"] = filtered_sk[:20]
            skills["admitted_count"] = len(filtered_sk)
            if excluded_skill_ids or excluded_obs_ids or has_blocked_scope:
                clean_vids = [
                    vid for vid in (skills.get("verified_ids") or []) if vid not in excluded_skill_ids
                ]
                skills["verified_ids"] = clean_vids
                skills["verified_count"] = len(clean_vids)
                tamp_list = skills.get("tampered")
                if isinstance(tamp_list, list):
                    for t_item in tamp_list:
                        if not isinstance(t_item, dict):
                            continue
                        if (
                            str(t_item.get("skill_id") or "") in excluded_skill_ids
                            or str(t_item.get("observation_id") or "") in excluded_obs_ids
                            or _is_autopilot_record_private(
                                t_item,
                                priv_epics,
                                priv_rels,
                                priv_card_uids,
                                priv_only_cids,
                                viewer=_eff_v,
                                check_is_private_flag=use_binary_priv_sets,
                                isolated_anchors=iso_anchors,
                            )
                        ):
                            t_item["skill_id"] = "[redacted_private]"
                            t_item["observation_id"] = "[redacted_private]"
                err_list = skills.get("errors")
                if isinstance(err_list, list) and err_list:
                    scrub_terms = sorted(
                        {t for t in (*excluded_skill_ids, *excluded_obs_ids) if t},
                        key=len,
                        reverse=True,
                    )
                    clean_errs: list[str] = []
                    for raw_e_msg in err_list:
                        e_msg = str(raw_e_msg or "")
                        for st in scrub_terms:
                            e_msg = re.sub(
                                rf"(?<![A-Za-z0-9_-]){re.escape(st)}(?![A-Za-z0-9_-])",
                                "[redacted_private]",
                                e_msg,
                            )
                        if has_blocked_scope:
                            e_msg = _scrub_blocked_scope_text(
                                e_msg, priv_epics, priv_rels, priv_card_uids, priv_only_cids
                            )
                        clean_errs.append(e_msg)
                    skills["errors"] = clean_errs
            if has_blocked_scope:
                skills["observations"] = [
                    _scrub_blocked_refs_in_payload(
                        o, priv_epics, priv_rels, priv_card_uids, priv_only_cids
                    )
                    for o in (skills.get("observations") or [])
                ]
                skills["admitted_skills"] = [
                    _scrub_blocked_refs_in_payload(
                        s, priv_epics, priv_rels, priv_card_uids, priv_only_cids
                    )
                    for s in (skills.get("admitted_skills") or [])
                ]
        except Exception as exc:  # noqa: BLE001
            err_txt = str(exc)[:240]
            if has_blocked_scope:
                err_txt = _scrub_blocked_scope_text(
                    err_txt, priv_epics, priv_rels, priv_card_uids, priv_only_cids
                )
            skills["errors"] = [err_txt]

    # 6. ResultsLedger & Capability Profiles
    cns_kern_mod = _load_eos_autopilot_kernel()
    ledger: dict[str, Any] = {
        "total_wins": 0,
        "total_losses": 0,
        "total_outcomes": 0,
        "win_rate": 0.0,
        "retained_count": 0,
        "recent": [],
        "exclude_private": excl_priv,
    }
    profiles: list[dict[str, Any]] = []
    if ap_fail_closed:
        ledger["error"] = "; ".join(ap_scope_warnings)
    elif cns_kern_mod is not None:
        try:
            ledger_obj = cns_kern_mod.ResultsLedger(repo_root)
            ledger = ledger_obj.summarize(
                exclude_private=use_binary_priv_sets,
                limit=15,
            )
            all_ledger = ledger_obj.list_entries(limit=0, exclude_private=use_binary_priv_sets)
            visible_ledger = []
            for raw_e in all_ledger:
                if not isinstance(raw_e, dict):
                    continue
                if _is_autopilot_record_private(
                    raw_e,
                    priv_epics,
                    priv_rels,
                    priv_card_uids,
                    priv_only_cids,
                    viewer=_eff_v,
                    check_is_private_flag=use_binary_priv_sets,
                    isolated_anchors=iso_anchors,
                ):
                    continue
                e_out = dict(raw_e)
                for txt_k in ("summary", "reason"):
                    if isinstance(e_out.get(txt_k), str) and e_out[txt_k]:
                        if use_binary_priv_sets:
                            e_out[txt_k] = _scrub_autopilot_private_text(
                                e_out[txt_k], repo_root, priv_epics, priv_rels
                            )
                        elif has_blocked_scope:
                            e_out[txt_k] = _scrub_blocked_scope_text(
                                e_out[txt_k], priv_epics, priv_rels, priv_card_uids, priv_only_cids
                            )
                visible_ledger.append(e_out)
            wins = sum(1 for e in visible_ledger if e.get("outcome") == "win")
            losses = sum(1 for e in visible_ledger if e.get("outcome") == "loss")
            total = wins + losses
            ledger["total_wins"] = wins
            ledger["total_losses"] = losses
            ledger["total_outcomes"] = total
            ledger["win_rate"] = round(wins / total, 4) if total > 0 else 0.0
            ledger["retained_count"] = len(visible_ledger)
            ledger["recent"] = visible_ledger[:15]
        except Exception as exc:  # noqa: BLE001
            ledger["error"] = str(exc)[:240]

        profile_names: set[str] = set(getattr(cns_kern_mod, "BUILTIN_CAPABILITY_PROFILES", {}).keys())
        if not excl_priv:
            try:
                repo_prof_dir, _ = cns_kern_mod.profile_search_dirs(repo_root)
                if repo_prof_dir is not None and repo_prof_dir.is_dir() and not repo_prof_dir.is_symlink():
                    for pfile in sorted(repo_prof_dir.glob("*.yaml")):
                        if pfile.is_file() and not pfile.is_symlink():
                            profile_names.add(pfile.stem)
            except Exception:  # noqa: BLE001
                pass
        for pname in sorted(profile_names):
            try:
                prof_obj = cns_kern_mod.load_capability_profile(
                    pname,
                    repo_root=repo_root,
                    strict_permissions=False,
                )
                profiles.append({
                    "name": prof_obj.name,
                    "source": prof_obj.source,
                    "description": prof_obj.description,
                    "enabled": bool(prof_obj.enabled),
                    "valid": bool(prof_obj.valid),
                    "max_workers": int(prof_obj.max_workers),
                    "require_worktree_isolation": bool(prof_obj.require_worktree_isolation),
                    "allow_count": len(prof_obj.allow),
                    "deny_count": len(prof_obj.deny),
                    "allow": sorted(prof_obj.allow),
                    "deny": sorted(prof_obj.deny),
                })
            except Exception as exc:  # noqa: BLE001
                profiles.append({
                    "name": pname,
                    "valid": False,
                    "enabled": False,
                    "error": str(exc)[:200],
                })

    router_mod = _load_eos_llm_router()
    model_routing: dict[str, Any] = {
        "ok": False,
        "active_preset": "local_only",
        "source": "default",
        "selected_profile": "local_default",
        "profiles_count": 1,
        "paid_profiles_count": 0,
        "active_paid_surfaces": [],
        "all_zero_cost": True,
        "surfaces": {},
        "caps": {},
        "budget": {},
        "allow_fallback_cost_escalation": False,
    }
    if router_mod is not None:
        try:
            ms = router_mod.summarize_models_status(repo_root)
            profs = ms.get("profiles") or {}
            surfs = ms.get("surfaces") or {}
            paid_count = sum(
                1
                for p in profs.values()
                if isinstance(p, dict) and str(p.get("cost_tier") or "zero") != "zero" and p.get("enabled", True)
            )
            active_paid_surfaces = [
                sname
                for sname, scfg in surfs.items()
                if isinstance(scfg, dict)
                and str((profs.get(scfg.get("profile") or "") or {}).get("cost_tier") or "zero") != "zero"
            ]
            budget_info = dict(ms.get("budget") or {})
            if excl_priv:
                budget_info.pop("ledger_path", None)
                budget_info.pop("repo_root", None)
            model_routing = {
                "ok": True,
                "active_preset": ms.get("active_preset", "local_only"),
                "source": ms.get("source", "default"),
                "selected_profile": ms.get("selected_profile", "local_default"),
                "profiles_count": len(profs),
                "paid_profiles_count": paid_count,
                "active_paid_surfaces": active_paid_surfaces,
                "all_zero_cost": len(active_paid_surfaces) == 0,
                "surfaces": surfs,
                "caps": ms.get("caps") or {},
                "budget": budget_info,
                "allow_fallback_cost_escalation": bool(ms.get("allow_fallback_cost_escalation", False)),
            }
        except Exception as exc:  # noqa: BLE001
            model_routing["error"] = cns_secret_patterns.redact_secrets(str(exc))[:240]

    mand_mod = _load_eos_mandates()
    autopilot_frozen = False
    canary_active = False
    cooloff_active = False
    if mand_mod is not None:
        try:
            autopilot_frozen = bool(mand_mod.is_autopilot_frozen(repo_root))
            canary_active = bool(mand_mod.is_canary_active(repo_root))
            cooloff_active = bool(mand_mod.get_cooloff_state(repo_root).get("cooloff_active", False))
        except Exception:  # noqa: BLE001
            pass
    board_paused = False
    try:
        board_paused = bool(cns_board.get_control_state(repo_root).get("paused", False))
    except Exception:  # noqa: BLE001
        board_paused = False

    site_repo_cfg_for_rep: dict[str, Any] = {}
    try:
        site_repo_cfg_for_rep = (
            cns_config.load_repo_config(path=ctx.config_path, repo_root=repo_root)
            if getattr(ctx, "config_path", None) is not None
            else cns_config.load_repo_config(repo_root=repo_root)
        )
    except Exception:  # noqa: BLE001
        site_repo_cfg_for_rep = {}

    reporting: dict[str, Any] = {
        "ok": False,
        "state": "kill_switch_active" if kill_switch.get("active") else ("frozen" if autopilot_frozen else "idle"),
        "escalation_tier": 3 if kill_switch.get("active") else 0,
        "history": [],
        "config": cns_config.load_autopilot_reporting_config(site_repo_cfg_for_rep),
    }
    if ap_fail_closed:
        reporting = {
            "ok": False,
            "fail_closed": True,
            "scope_warnings": list(ap_scope_warnings),
            "state": "fail_closed",
            "escalation_tier": 3,
            "history": [],
            "blockers": [],
            "what_succeeded": [],
            "breakers": {"quarantined_cards": [], "consecutive_failures": 0},
            "config": cns_config.load_autopilot_reporting_config(site_repo_cfg_for_rep),
            "error": "; ".join(ap_scope_warnings),
        }
    else:
        try:
            reporting = _collect_autopilot_report_payload(
                ctx,
                since="24h",
                history=10,
                include_markdown=False,
                site_repo_cfg=site_repo_cfg_for_rep,
                exclude_private=bool(exclude_private is True),
                viewer=_eff_v,
                live_state={
                    "kill_switch_active": bool(kill_switch.get("active", False)),
                    "board_paused": board_paused,
                    "autopilot_frozen": autopilot_frozen,
                    "canary_active": canary_active,
                    "cooloff_active": cooloff_active,
                    "budget": budget,
                },
            )
        except Exception as exc:  # noqa: BLE001
            reporting["error"] = cns_secret_patterns.redact_secrets(str(exc))[:240]

    wave_history_out: list[dict[str, Any]] = []
    if not ap_fail_closed and cns_kern_mod is not None and hasattr(cns_kern_mod, "load_wave_history"):
        try:
            wh_doc = cns_kern_mod.load_wave_history(repo_root)
            raw_waves = wh_doc.get("waves") if isinstance(wh_doc, Mapping) else []
            if isinstance(raw_waves, list):
                for w in raw_waves[-10:]:
                    if not isinstance(w, Mapping):
                        continue
                    if _is_autopilot_record_private(
                        w,
                        priv_epics,
                        priv_rels,
                        priv_card_uids,
                        priv_only_cids,
                        viewer=_eff_v,
                        isolated_anchors=iso_anchors,
                    ):
                        continue
                    w_copy = dict(w)
                    if excl_priv and "cost_usd" in w_copy:
                        w_copy["cost_usd"] = None
                    if has_blocked_scope:
                        w_copy = _scrub_blocked_refs_in_payload(
                            w_copy, priv_epics, priv_rels, priv_card_uids, priv_only_cids
                        )
                    wave_history_out.append(w_copy)
        except Exception:  # noqa: BLE001
            wave_history_out = []

    rep_breakers = reporting.get("breakers") if isinstance(reporting.get("breakers"), Mapping) else {}
    out_payload: dict[str, Any] = {
        "ok": True,
        "repo_id": ctx.repo_id,
        "writable": ctx.writable,
        "exclude_private": excl_priv,
        "status": str(reporting.get("state") or "idle"),
        "escalation_tier": int(reporting.get("escalation_tier") or 0),
        "autopilot_frozen": autopilot_frozen,
        "canary_active": canary_active,
        "cooloff_active": cooloff_active,
        "board_paused": board_paused,
        "quarantined_cards": [] if ap_fail_closed else list(rep_breakers.get("quarantined_cards") or []),
        "consecutive_failures": 0 if ap_fail_closed else int(rep_breakers.get("consecutive_failures") or 0),
        "why_stopped": reporting.get("why_stopped"),
        "what_succeeded": [] if ap_fail_closed else list(reporting.get("what_succeeded") or []),
        "question_for_human": reporting.get("question_for_human"),
        "resume_command": reporting.get("resume_command"),
        "reporting": reporting,
        "cadence_options": list(cns_config.VALID_AUTOPILOT_REPORTING_SCHEDULES),
        "wave_history": wave_history_out,
        "kill_switch": kill_switch,
        "budget": budget,
        "agents": agents,
        "reflex": reflex,
        "skills": skills,
        "ledger": ledger,
        "profiles": profiles,
        "model_routing": model_routing,
    }
    rep_fail_closed = bool(ap_fail_closed or reporting.get("fail_closed"))
    eff_ap_warns = list(ap_scope_warnings or reporting.get("scope_warnings") or [])
    if rep_fail_closed:
        out_payload["fail_closed"] = True
        out_payload["scope_warnings"] = eff_ap_warns
        out_payload["quarantined_cards"] = []
        out_payload["consecutive_failures"] = 0
        out_payload["what_succeeded"] = []
        out_payload["status"] = "fail_closed"
        out_payload["escalation_tier"] = 3
        if reporting.get("fail_closed"):
            out_payload["why_stopped"] = reporting.get("why_stopped")
            out_payload["question_for_human"] = None
            out_payload["resume_command"] = None
    return out_payload


def _sanitize_governance_payload_for_privacy(
    payload: Any,
    repo_root: Path,
    *,
    exclude_private: bool,
) -> Any:
    if not exclude_private:
        return payload
    if isinstance(payload, str):
        s = cns_proof.sanitize_public_text(payload, repo_root=repo_root)
        return cns_rewind.strip_host_paths(s) if cns_rewind is not None else s
    if isinstance(payload, list):
        return [_sanitize_governance_payload_for_privacy(x, repo_root, exclude_private=True) for x in payload]
    if isinstance(payload, dict):
        out: dict[str, Any] = {}
        for k, v in payload.items():
            ks = str(k)
            if ks in ("yaml_path", "markdown_path", "_path", "private_policies", "repo_root"):
                continue
            out[ks] = _sanitize_governance_payload_for_privacy(v, repo_root, exclude_private=True)
        return out
    return payload


def _collect_chains_status_payload(
    ctx: _RepoContext,
    *,
    chain_id: str | None = None,
    exclude_private: bool = False,
    viewer: Any = None,
) -> dict[str, Any]:
    if cns_chain is None:
        return {"ok": False, "error": "chains_unavailable", "chains": [], "summary": {}}
    eff_viewer, _eff_bin_excl = ctx._resolve_eff_viewer(viewer)
    if viewer is None and exclude_private:
        eff_viewer = eff_viewer.restrict(frozenset({"public"}))
    base = cns_chain.get_chain_status(
        ctx.repo_root,
        chain_id=chain_id,
        exclude_private=bool(exclude_private or eff_viewer.is_static_export),
        viewer=eff_viewer,
    )
    chains_list: list[dict[str, Any]] = [
        dict(c) for c in (base.get("chains") or []) if isinstance(c, dict)
    ]
    by_id: dict[str, dict[str, Any]] = {
        str(c.get("chain_id") or ""): c for c in chains_list if c.get("chain_id")
    }

    primary = cns_worktree.resolve_primary_repo_root(ctx.repo_root) if cns_worktree is not None else ctx.repo_root
    try:
        import cns_storage as _cs_chain  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        _cs_chain = None  # type: ignore[assignment]
    try:
        dirs = cns_chain._resolve_chain_dirs(primary)
        draft_dir = dirs["draft_chains"]
        store_chain = _cs_chain.StoreRegistry.for_repo(primary).get_provider() if _cs_chain is not None else None
        if draft_dir.is_dir() and not draft_dir.is_symlink():
            for mfile in sorted(draft_dir.glob("*.json")):
                if mfile.is_symlink() or not mfile.is_file():
                    continue
                if chain_id and mfile.stem != chain_id:
                    continue
                try:
                    draft_bytes: bytes | None = None
                    if store_chain is not None and _cs_chain is not None:
                        try:
                            ref_draft = _cs_chain.StoreRegistry.to_ref(mfile, repo_root=primary)
                            read_viewer = (
                                _cs_chain.ViewerContext.local_cli()
                                if getattr(ref_draft, "backend", "") == _cs_chain.DEFAULT_BACKEND
                                else eff_viewer
                            )
                            read_res = store_chain.read(ref_draft, viewer=read_viewer)
                            if isinstance(read_res, (_cs_chain.Locked, _cs_chain.Redacted)):
                                continue
                            draft_bytes = read_res.as_bytes()
                        except (_cs_chain.ArtifactLockedError, _cs_chain.ArtifactRedactedError):
                            continue
                        except (ValueError, _cs_chain.StorageError):
                            draft_bytes = None
                    if draft_bytes is None:
                        draft_bytes = cns_chain._read_bytes_nofollow(
                            mfile, boundary_root=primary, label="draft_manifest"
                        )
                    raw_sha = cns_chain.compute_sha256_hex(draft_bytes)
                    parsed = json.loads(draft_bytes.decode("utf-8"))
                    normalized, _topo, _warns = cns_chain.validate_and_normalize_manifest(primary, parsed)
                    canon_sha = cns_chain.compute_sha256_hex(
                        cns_chain.canonical_manifest_bytes(normalized)
                    )
                except (cns_chain.ChainError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
                    continue
                cid = str(normalized.get("chain_id") or "")
                if not cid or (chain_id and cid != chain_id):
                    continue
                vis = str(normalized.get("visibility") or "public").strip()
                draft_scope = "local_private" if vis in ("private", "local_private") else ("repo_private" if vis == "repo_private" else vis)
                if not eff_viewer.can_see(draft_scope):
                    continue
                if cid in by_id:
                    existing = by_id[cid]
                    existing["draft_sha256"] = raw_sha
                    approved_sha = str(existing.get("manifest_sha256") or "")
                    if approved_sha and hmac.compare_digest(raw_sha, approved_sha):
                        existing["approval_digest_status"] = "approved"
                    else:
                        existing["approval_digest_status"] = "drifted"
                else:
                    planned_streams: dict[str, dict[str, Any]] = {}
                    for st in normalized.get("streams") or []:
                        if not isinstance(st, dict) or not st.get("id"):
                            continue
                        planned_streams[str(st["id"])] = {
                            "id": str(st["id"]),
                            "title": str(st.get("title") or st["id"]),
                            "status": "planned",
                            "adapter": str(st.get("adapter") or ""),
                            "depends_on": list(st.get("depends_on") or ()),
                            "owns_paths": list(st.get("owns_paths") or ()),
                        }
                    planned_rec: dict[str, Any] = {
                        "schema_version": 1,
                        "chain_id": cid,
                        "title": str(normalized.get("title") or cid),
                        "status": "planned",
                        "approval_digest_status": "unapproved",
                        "draft_sha256": raw_sha,
                        "canonical_sha256": canon_sha,
                        "mode": str(normalized.get("mode") or "background"),
                        "visibility": vis,
                        "max_streams": int(normalized.get("max_streams") or 8),
                        "max_concurrent": int(normalized.get("max_concurrent") or 2),
                        "worktree_mode": str(normalized.get("worktree_mode") or "isolated"),
                        "streams": planned_streams,
                    }
                    chains_list.append(planned_rec)
                    by_id[cid] = planned_rec
    except Exception:  # noqa: BLE001
        pass

    sanitized_chains: list[dict[str, Any]] = []
    for ch in chains_list:
        item = dict(ch)
        if "approval_digest_status" not in item:
            item["approval_digest_status"] = "approved" if item.get("manifest_sha256") else "unapproved"
        if exclude_private:
            for k in ("repo_root", "approved_path", "state_path", "draft_path"):
                item.pop(k, None)
            if isinstance(item.get("streams"), dict):
                clean_streams: dict[str, Any] = {}
                for sid, srec in item["streams"].items():
                    if isinstance(srec, dict):
                        sc = dict(srec)
                        for sk in (
                            "pidlock_path",
                            "worktree_path",
                            "host",
                            "pid",
                            "pgid",
                            "stdout_log",
                            "stderr_log",
                            "followons_receipt_path",
                        ):
                            sc.pop(sk, None)
                        clean_streams[sid] = sc
                    else:
                        clean_streams[sid] = srec
                item["streams"] = clean_streams
        sanitized_chains.append(item)

    active_count = sum(1 for c in sanitized_chains if str(c.get("status") or "").lower() in ("approved", "running"))
    halted_count = sum(1 for c in sanitized_chains if str(c.get("status") or "").lower() == "halted_blocked")
    awaiting_count = sum(1 for c in sanitized_chains if str(c.get("status") or "").lower() == "awaiting_decision")
    planned_count = sum(1 for c in sanitized_chains if str(c.get("status") or "").lower() == "planned")

    active_pids: list[dict[str, Any]] = []
    if not exclude_private:
        try:
            active_pids = cns_chain.collect_active_chain_pgids(ctx.repo_root)
        except Exception:  # noqa: BLE001
            active_pids = []

    sidecar_health: dict[str, Any] | None = None
    if cns_service is not None:
        try:
            svc_res = cns_service.service_status(ctx.repo_root, services=("chain",))
            svcs = svc_res.get("services") or []
            if svcs and isinstance(svcs[0], dict):
                s0 = svcs[0]
                sidecar_health = {
                    "service": s0.get("service"),
                    "id": s0.get("id"),
                    "installed": bool(s0.get("installed")),
                    "runtime_active": s0.get("runtime_active"),
                }
                if not exclude_private:
                    sidecar_health["dest_path"] = s0.get("dest_path")
                    sidecar_health["log_paths"] = s0.get("log_paths")
        except Exception:  # noqa: BLE001
            sidecar_health = None

    return {
        "ok": True,
        "repo_id": ctx.repo_id,
        "exclude_private": bool(exclude_private),
        "chains": sanitized_chains,
        "count": len(sanitized_chains),
        "summary": {
            "total": len(sanitized_chains),
            "active": active_count,
            "halted_blocked": halted_count,
            "awaiting_decision": awaiting_count,
            "planned": planned_count,
        },
        "active_count": active_count,
        "halted_count": halted_count,
        "awaiting_decision_count": awaiting_count,
        "planned_count": planned_count,
        "active_pids": active_pids,
        "sidecar_health": sidecar_health,
    }


def _collect_followons_payload(
    ctx: _RepoContext,
    *,
    status: str = "open",
    kind: str = "all",
    epic: str | None = None,
    chain: str | None = None,
    exclude_private: bool = False,
    limit: int | None = None,
    viewer: Any = None,
) -> dict[str, Any]:
    if cns_followon is None:
        return {"ok": False, "error": "followons_unavailable", "items": [], "counts": {}}
    eff_excl_call = False if viewer is not None else bool(exclude_private)
    eff_excl_out = (
        bool(viewer.is_static_export or not viewer.can_see("local_private"))
        if viewer is not None
        else bool(exclude_private)
    )
    summary = cns_followon.summarize_followons(
        ctx.repo_root,
        chain=chain,
        epic=epic,
        exclude_private=eff_excl_call,
        fence_untrusted=False,
        viewer=viewer,
    )
    if status == "open" and kind in ("", "all") and limit is None:
        items = list(summary.get("items") or [])
    else:
        items = cns_followon.list_followons(
            ctx.repo_root,
            status=None if status == "all" else status,
            kind=None if kind in ("", "all") else kind,
            epic=epic,
            chain=chain,
            exclude_private=eff_excl_call,
            fence_untrusted=False,
            limit=limit,
            viewer=viewer,
        )
    return {
        "ok": True,
        "repo_id": ctx.repo_id,
        "exclude_private": eff_excl_out,
        "status_filter": status,
        "kind_filter": kind,
        "items": items,
        "counts": dict(summary.get("counts") or {}),
        "open_count": int(summary.get("open_count") or 0),
        "open_decisions_count": int(summary.get("open_decisions_count") or 0),
        "unblocked_chains": list(summary.get("unblocked_chains") or []),
        "overflow_alert": summary.get("overflow_alert"),
    }


def _collect_privacy_posture_payload(ctx: _RepoContext) -> dict[str, Any]:
    root = ctx.repo_root
    try:
        policy = cns_privacy.load_privacy_policy(root)
    except cns_privacy.PrivacyPolicyError as exc:
        return {
            "ok": False,
            "error": exc.decision,
            "message": str(exc),
            "repo_id": ctx.repo_id,
            "repo_posture": "private_may_publish",
            "source": "error",
            "has_remote": False,
            "oss_signals": [],
            "pin": {"ok": False, "valid": False, "reason": exc.decision, "message": str(exc)},
            "banner": f"SwarmCNS Privacy Posture Error: {exc}",
            "valid_postures": list(cns_privacy.VALID_REPO_POSTURES),
            "exceptions": [],
        }

    posture_info = cns_privacy.resolve_repo_posture(root, policy=policy)
    pin_info = dict(cns_privacy.verify_repo_privacy_pin(root, policy))
    if ctx.exclude_private:
        banner_txt = f"SwarmCNS Privacy Posture: {posture_info['posture']}"
        pin_info.pop("ledger_path", None)
        exceptions_out: list[dict[str, Any]] = []
    else:
        banner_txt = cns_privacy.format_posture_banner(root, policy)
        try:
            exceptions_out = cns_privacy.list_privacy_exceptions(root)
        except cns_privacy.PrivacyPolicyError:
            exceptions_out = []

    return {
        "ok": True,
        "repo_id": ctx.repo_id,
        "repo_posture": posture_info["posture"],
        "source": posture_info["source"],
        "has_remote": posture_info["has_remote"],
        "oss_signals": posture_info["oss_signals"],
        "pin": pin_info,
        "banner": banner_txt,
        "valid_postures": list(cns_privacy.VALID_REPO_POSTURES),
        "exceptions": exceptions_out,
    }


def _collect_external_skill_proposals_section(
    ctx: _RepoContext,
    *,
    exclude_private: bool | None = None,
    viewer: Any = None,
    blocked_scope: tuple[set[str], list[str], set[str], set[str]] | None = None,
) -> tuple[list[dict[str, Any]], int, int]:
    """Load quarantined external skill proposals and trusted catalog count with privacy scrubbing."""
    repo_root = ctx.repo_root
    eff_v, eff_bin_excl = ctx._resolve_eff_viewer(viewer)
    excl_priv = bool(eff_bin_excl if exclude_private is None else (exclude_private or eff_bin_excl))
    trusted_catalogs_count = 0
    try:
        eff_cfg = cns_config.load_repo_config(path=ctx.config_path, repo_root=repo_root)
        skills_cfg = cns_config.load_skills_catalog_config(eff_cfg)
        trusted_catalogs_count = len(skills_cfg.get("trusted_catalogs") or [])
    except Exception:  # noqa: BLE001
        trusted_catalogs_count = 0

    priv_epics, priv_rels, priv_card_uids, priv_only_cids = (
        blocked_scope
        if blocked_scope is not None
        else _collect_autopilot_private_scope(repo_root, ctx.epic_mod, viewer=eff_v)
    )
    cns_sk_mod = _load_eos_skills()
    proposals_out: list[dict[str, Any]] = []
    sc_ok_ext, _ = _load_merged_sidecar_scope_map(repo_root)
    mnt_ok_ext, _ = _load_mount_scope_roots(repo_root)
    if sc_ok_ext and mnt_ok_ext and cns_sk_mod is not None:
        try:
            raw_ext = cns_sk_mod.list_external_skill_proposals(
                repo_root,
                exclude_private=excl_priv,
                include_fenced=False,
                limit=100,
            )
        except Exception:  # noqa: BLE001
            raw_ext = []
        for entry in raw_ext:
            if not isinstance(entry, dict):
                continue
            if _is_autopilot_record_private(
                entry, priv_epics, priv_rels, priv_card_uids, priv_only_cids, viewer=eff_v
            ):
                continue
            item = dict(entry)
            if excl_priv:
                item = _sanitize_governance_payload_for_privacy(item, repo_root, exclude_private=True)
            elif priv_epics or priv_rels or priv_card_uids or priv_only_cids:
                item = _scrub_blocked_refs_in_payload(
                    item, priv_epics, priv_rels, priv_card_uids, priv_only_cids
                )
            proposals_out.append(item)
    pending_count = sum(1 for p in proposals_out if str(p.get("status") or "").strip().lower() == "pending")
    return proposals_out, trusted_catalogs_count, pending_count


def _collect_governance_state_payload(
    ctx: _RepoContext,
    *,
    viewer: Any = None,
) -> dict[str, Any]:
    mand_mod = _load_eos_mandates()
    repo_root = ctx.repo_root
    eff_v, eff_bin_excl = ctx._resolve_eff_viewer(viewer)
    excl_priv = bool(eff_bin_excl)
    priv_scope = _collect_autopilot_private_scope(repo_root, ctx.epic_mod, viewer=eff_v)
    priv_epics, priv_rels, priv_card_uids, priv_only_cids = priv_scope
    has_blocked = bool(excl_priv or priv_epics or priv_rels or priv_card_uids or priv_only_cids)
    gov_flags = _compute_governance_runtime_flags(repo_root, config_path=ctx.config_path)
    ext_skill_proposals, trusted_catalogs_count, pending_ext_skill_cnt = (
        _collect_external_skill_proposals_section(
            ctx,
            exclude_private=excl_priv,
            viewer=eff_v,
            blocked_scope=priv_scope,
        )
    )

    if mand_mod is None:
        return {
            "ok": False,
            "error": "mandates_module_unavailable",
            "configured": False,
            "autopilot_enabled": gov_flags["autopilot_enabled"],
            "pending_human_decisions": gov_flags["pending_human_decisions"],
            "external_skill_proposals": ext_skill_proposals,
            "trusted_catalogs_count": trusted_catalogs_count,
            "pending_external_skill_proposals": pending_ext_skill_cnt,
        }

    configured = bool(mand_mod.is_governance_configured(repo_root))
    eff_gov = mand_mod.load_effective_governance(repo_root)
    mandate_epoch = int(eff_gov.get("mandate_epoch") or mand_mod.get_mandate_epoch(repo_root))

    templates: list[dict[str, Any]] = []
    constitution: dict[str, Any] = {}
    if cns_blueprints is not None:
        try:
            templates = cns_blueprints.list_mandate_templates(repo_root=repo_root)
        except Exception:  # noqa: BLE001
            templates = []
        try:
            const_raw = cns_blueprints.load_default_constitution()
            constitution = {
                "yaml": const_raw.get("yaml") or {},
                "markdown": const_raw.get("markdown") or "",
                "sha256": const_raw.get("sha256") or "",
            }
        except Exception:  # noqa: BLE001
            constitution = {}

    if excl_priv:
        templates = [
            t for t in templates
            if not bool(t.get("private_department")) and str(t.get("visibility") or "").lower() != "private"
        ]

    try:
        freeze_info = {
            "frozen": bool(mand_mod.is_autopilot_frozen(repo_root)),
            "canary_active": bool(mand_mod.is_canary_active(repo_root)),
            "cooloff": mand_mod.get_cooloff_state(repo_root),
        }
    except Exception:  # noqa: BLE001
        freeze_info = {"frozen": False, "canary_active": False, "cooloff": {"cooloff_active": False}}

    try:
        shadow_info = mand_mod.check_shadow_promotion_coverage(repo_root)
    except Exception:  # noqa: BLE001
        shadow_info = {"ok": False, "exercised_rules": 0, "total_new_rules": 0, "warnings": []}

    try:
        raw_proposals = mand_mod.list_policy_proposals(repo_root)
    except Exception:  # noqa: BLE001
        raw_proposals = []
    proposals: list[dict[str, Any]] = []
    for prop in raw_proposals:
        if not isinstance(prop, dict):
            continue
        if (excl_priv and str(prop.get("target_layer") or "") == "private") or _is_autopilot_record_private(
            prop, priv_epics, priv_rels, priv_card_uids, priv_only_cids, viewer=eff_v
        ):
            continue
        item_prop = _sanitize_governance_payload_for_privacy(prop, repo_root, exclude_private=excl_priv)
        if has_blocked:
            item_prop = _scrub_blocked_refs_in_payload(
                item_prop, priv_epics, priv_rels, priv_card_uids, priv_only_cids
            )
        proposals.append(item_prop)

    try:
        raw_decisions = mand_mod.list_decisions(repo_root)
    except Exception:  # noqa: BLE001
        raw_decisions = []
    decisions: list[dict[str, Any]] = []
    for dec in raw_decisions:
        if not isinstance(dec, dict):
            continue
        if _is_autopilot_record_private(
            dec, priv_epics, priv_rels, priv_card_uids, priv_only_cids, viewer=eff_v
        ):
            continue
        item_dec = _sanitize_governance_payload_for_privacy(dec, repo_root, exclude_private=excl_priv)
        if has_blocked:
            item_dec = _scrub_blocked_refs_in_payload(
                item_dec, priv_epics, priv_rels, priv_card_uids, priv_only_cids
            )
        decisions.append(item_dec)

    pending_cnt = sum(1 for d in decisions if str(d.get("status") or "").lower() in ("pending", "open"))

    try:
        lint_info = mand_mod.lint_policy(eff_gov, repo_root=repo_root)
    except Exception as exc:  # noqa: BLE001
        lint_info = {"ok": False, "errors": [str(exc)[:200]], "warnings": [], "conflicts": []}

    # Strip private department details when exclude_private=True
    safe_gov = dict(eff_gov)
    if excl_priv:
        safe_gov.pop("private_policies", None)
        safe_gov.pop("private_departments", None)
        safe_gov = _sanitize_governance_payload_for_privacy(safe_gov, repo_root, exclude_private=True)
    if has_blocked:
        safe_gov = _scrub_blocked_refs_in_payload(
            safe_gov, priv_epics, priv_rels, priv_card_uids, priv_only_cids
        )
        shadow_info = _scrub_blocked_refs_in_payload(
            shadow_info, priv_epics, priv_rels, priv_card_uids, priv_only_cids
        )
        lint_info = _scrub_blocked_refs_in_payload(
            lint_info, priv_epics, priv_rels, priv_card_uids, priv_only_cids
        )

    return {
        "ok": True,
        "repo_id": ctx.repo_id,
        "writable": ctx.writable,
        "exclude_private": excl_priv,
        "configured": configured,
        "autopilot_enabled": gov_flags["autopilot_enabled"],
        "mandate_epoch": mandate_epoch,
        "policy_version_label": f"Policy v{mandate_epoch} · synced",
        "effective_governance": safe_gov,
        "constitution": constitution,
        "templates": templates,
        "freeze": freeze_info,
        "shadow": shadow_info,
        "lint": lint_info,
        "proposals": proposals,
        "decisions": decisions,
        "pending_human_decisions": pending_cnt,
        "external_skill_proposals": ext_skill_proposals,
        "trusted_catalogs_count": trusted_catalogs_count,
        "pending_external_skill_proposals": pending_ext_skill_cnt,
    }


def _collect_flight_recorder_payload(
    ctx: _RepoContext,
    *,
    limit: int = 100,
    viewer: Any = None,
) -> dict[str, Any]:
    mand_mod = _load_eos_mandates()
    repo_root = ctx.repo_root
    eff_v, eff_bin_excl = ctx._resolve_eff_viewer(viewer)
    excl_priv = bool(eff_bin_excl)
    if mand_mod is None:
        return {"ok": False, "error": "mandates_module_unavailable", "events": [], "mandate_epoch": 0}

    mandate_epoch = int(mand_mod.get_mandate_epoch(repo_root))
    raw_rows = mand_mod.read_flight_recorder(repo_root, limit=max(1, min(500, int(limit))))
    priv_epics, priv_rels, priv_card_uids, priv_only_cids = _collect_autopilot_private_scope(
        repo_root, ctx.epic_mod, viewer=eff_v
    )
    has_blocked = bool(excl_priv or priv_epics or priv_rels or priv_card_uids or priv_only_cids)

    excluded_decision_ids: set[str] = set()
    excluded_decision_keys: set[tuple[str, str]] = set()
    excluded_bare_dids: set[str] = set()
    visible_bare_dids: set[str] = set()
    decisions_load_failed = False
    try:
        for dec in mand_mod.list_decisions(repo_root):
            if not isinstance(dec, dict):
                continue
            did = str(dec.get("id") or dec.get("decision_id") or "").strip()
            d_ep = str(dec.get("epic") or "").strip()
            if _is_autopilot_record_private(
                dec, priv_epics, priv_rels, priv_card_uids, priv_only_cids, viewer=eff_v
            ):
                if did:
                    excluded_bare_dids.add(did)
                    if d_ep:
                        excluded_decision_keys.add((d_ep, did))
                        excluded_decision_ids.add(f"{d_ep}/{did}")
            elif did:
                visible_bare_dids.add(did)
    except Exception:  # noqa: BLE001 — fail closed on decision-linked events when ledger unreadable
        decisions_load_failed = True
    excluded_only_dids = excluded_bare_dids - visible_bare_dids

    events: list[dict[str, Any]] = []
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        row_did = str(row.get("decision_id") or "").strip()
        row_meta = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
        row_ep = str(row.get("epic") or row_meta.get("epic") or "").strip()
        if row_did:
            if decisions_load_failed and has_blocked:
                continue
            if row_did in excluded_decision_ids:
                continue
            if (row_ep, row_did) in excluded_decision_keys:
                continue
            if row_did in excluded_only_dids:
                continue
        if _is_autopilot_record_private(
            row, priv_epics, priv_rels, priv_card_uids, priv_only_cids, viewer=eff_v
        ):
            continue
        item = dict(row)
        ep_num = int(item.get("mandate_epoch") or mandate_epoch or 0)
        item["policy_version_label"] = f"Policy v{ep_num} · synced"
        if excl_priv:
            if item.get("summary"):
                item["summary"] = _scrub_autopilot_private_text(item["summary"], repo_root, priv_epics, priv_rels)
            item = _sanitize_governance_payload_for_privacy(item, repo_root, exclude_private=True)
        if has_blocked:
            item = _scrub_blocked_refs_in_payload(
                item, priv_epics, priv_rels, priv_card_uids, priv_only_cids
            )
            if excluded_only_dids and isinstance(item.get("summary"), str) and item["summary"]:
                for edid in sorted(excluded_only_dids, key=len, reverse=True):
                    item["summary"] = re.sub(
                        rf"(?<![A-Za-z0-9_-]){re.escape(edid)}(?![A-Za-z0-9_-])",
                        "[redacted]",
                        item["summary"],
                    )
        events.append(item)

    return {
        "ok": True,
        "repo_id": ctx.repo_id,
        "exclude_private": excl_priv,
        "mandate_epoch": mandate_epoch,
        "policy_version_label": f"Policy v{mandate_epoch} · synced",
        "count": len(events),
        "events": list(reversed(events)),
    }


def _normalize_mandate_template_slug(raw_id: Any) -> str:
    s = str(raw_id or "solo-builder").strip().lower().replace("_", "-")
    aliases = {
        "full-team": "full-team-engineering",
        "oss-maintainer": "oss-maintainer-community",
        "solo": "solo-builder",
    }
    return aliases.get(s, s) or "solo-builder"


def _apply_governance_setup(ctx: _RepoContext, body: dict[str, Any], *, actor: str) -> dict[str, Any]:
    mand_mod = _load_eos_mandates()
    if mand_mod is None or cns_blueprints is None:
        raise ValueError("Governance modules are unavailable")

    template_id = _normalize_mandate_template_slug(body.get("template_id") or body.get("preset") or "solo-builder")
    if "/" in template_id or "\\" in template_id or ".." in template_id:
        raise ValueError("Invalid template_id")

    safety_mode = str(body.get("safety_mode") or "shadow").strip().lower()
    if safety_mode in ("observe", "shadow"):
        enforcement_mode = "shadow"
    elif safety_mode in ("enforce", "enforced", "guarded"):
        enforcement_mode = "enforced"
    else:
        raise ValueError("safety_mode must be 'shadow' or 'enforced'")

    tier = str(body.get("self_improvement_tier") or "L1").strip().upper()
    if tier not in ("L1", "L2", "L3", "L4"):
        raise ValueError("self_improvement_tier must be L1, L2, or L3")

    raw_cap = body.get("daily_cap_usd")
    daily_cap_usd: float | None = None
    if raw_cap not in (None, ""):
        if isinstance(raw_cap, bool):
            raise ValueError("daily_cap_usd must be a positive number")
        daily_cap_usd = float(raw_cap)
        if not (daily_cap_usd > 0.0 and daily_cap_usd < 1_000_000.0):
            raise ValueError("daily_cap_usd must be positive and finite")

    exp_epoch_raw = body.get("expected_mandate_epoch")
    exp_epoch: int | None = None
    if exp_epoch_raw not in (None, ""):
        if isinstance(exp_epoch_raw, bool):
            raise ValueError("expected_mandate_epoch must be an integer")
        exp_epoch = int(exp_epoch_raw)

    base_tpl = cns_blueprints.load_mandate_template(template_id, repo_root=ctx.repo_root)
    policy_data: dict[str, Any] = {
        k: v for k, v in base_tpl.items()
        if not str(k).startswith("_")
    }
    policy_data["schema_version"] = int(policy_data.get("schema_version") or 1)
    policy_data["preset"] = template_id
    policy_data["enforcement_mode"] = enforcement_mode
    policy_data["self_improvement_tier"] = tier
    policy_data["constitution_enabled"] = True
    policy_data["constitution_immutable"] = True
    dials = dict(policy_data.get("dials") or {})
    if daily_cap_usd is not None:
        rounded_cap = round(daily_cap_usd, 4)
        policy_data["daily_cap_usd"] = rounded_cap
        dials["daily_cap_usd"] = rounded_cap
    if dials:
        policy_data["dials"] = dials

    advanced = body.get("advanced")
    if isinstance(advanced, dict):
        dials = dict(policy_data.get("dials") or {})
        if isinstance(advanced.get("dials"), dict):
            dials.update(advanced["dials"])
            policy_data["dials"] = dials
        if isinstance(advanced.get("rules"), list):
            policy_data["rules"] = advanced["rules"]
        if isinstance(advanced.get("artifact_permissions"), dict):
            policy_data["artifact_permissions"] = advanced["artifact_permissions"]
        if isinstance(advanced.get("dispute_knobs"), dict):
            policy_data["dispute_knobs"] = advanced["dispute_knobs"]
        if isinstance(advanced.get("constitution_guidelines"), (dict, list)):
            policy_data["constitution_guidelines"] = advanced["constitution_guidelines"]
        for int_k in ("max_open_agent_decisions_per_epic", "arbiter_cascade_limit", "default_override_ttl_seconds"):
            if int_k in advanced and advanced[int_k] not in (None, "") and not isinstance(advanced[int_k], bool):
                policy_data[int_k] = int(advanced[int_k])
        if isinstance(advanced.get("shadow_require_coverage"), bool):
            policy_data["shadow_require_coverage"] = bool(advanced["shadow_require_coverage"])

    reason = str(body.get("reason") or f"Dashboard Guided Setup by {actor} ({template_id}, {enforcement_mode}, {tier})").strip()
    act_res = mand_mod.activate_policy(
        ctx.repo_root,
        policy_data,
        actor="human",
        expected_mandate_epoch=exp_epoch,
        reason=reason,
    )
    ctx.invalidate_cache()
    return {
        "ok": True,
        "activation": act_res,
        "state": _collect_governance_state_payload(ctx),
    }


def _is_global_settings_blocked(ctx: _RepoContext) -> bool:
    """Return True when global ~/.eos/settings.json writes must be refused."""
    eff_cfg = cns_config.load_repo_config(ctx.config_path, repo_root=ctx.repo_root)
    team_cfg = cns_config.load_team_config(eff_cfg)
    local_ident = cns_config.resolve_local_identity(ctx.repo_root, eff_cfg)
    trust_pol = (
        cns_trust.load_local_trust_policy(ctx.repo_root)
        if cns_trust is not None
        else {}
    )
    is_joined = bool(trust_pol.get("joined_multi_user"))
    is_non_leader_mu = (
        team_cfg.get("mode") == "multi_user"
        and str(local_ident.get("role") or "").strip().lower() != "leader"
    )
    unverified_trusted_rt = (
        cns_config.get_env("CNS_TRUSTED_RUNTIME", "EOS_TRUSTED_RUNTIME") == "1"
        and not bool(trust_pol.get("repo_verified_ok"))
    )
    return bool(is_joined or is_non_leader_mu or unverified_trusted_rt or ctx.forced_readonly)


def _prevalidate_chat_settings(
    repo_root: Path,
    body_for_chat: dict[str, Any],
    *,
    scope: str,
) -> None:
    """Validate chat settings before writing repo config so 400 leaves no partial writes."""
    raw_in = {k: v for k, v in body_for_chat.items() if k != "scope"}
    if scope == "clear_repo":
        merged_in = raw_in
    else:
        if scope == "repo":
            existing = cns_chat_store._read_json_file(cns_chat_store._repo_settings_path(repo_root))
        else:
            existing = cns_chat_store._read_json_file(cns_chat_store._global_settings_path())
        if "provider" in raw_in:
            merged_in = dict(raw_in)
            if (
                "registration_banner_dismissed" not in merged_in
                and "registration_banner_dismissed" in existing
            ):
                merged_in["registration_banner_dismissed"] = existing["registration_banner_dismissed"]
        else:
            merged_in = {**existing, **raw_in}
    cns_chat_store._sanitize_settings(merged_in)


def _reject_raw_secret_fields(obj: Any, router_mod: Any) -> None:
    """Fail closed if a request payload contains raw API keys or secret values."""
    if not isinstance(obj, dict):
        return
    for fk in ("api_key", "secret", "token", "password", "raw_key"):
        val = obj.get(fk)
        if val is not None and str(val).strip():
            raise router_mod.LlmRouterConfigError(
                f"Raw secret field {fk!r} is forbidden; pass an environment variable name in api_key_env.",
                code="raw_secret_forbidden",
            )
    if "api_key_env" in obj and obj.get("api_key_env") is not None:
        router_mod._validate_api_key_env(obj.get("api_key_env"))


def _save_global_models_config(ctx: _RepoContext, body: dict[str, Any], router_mod: Any) -> None:
    """Validate and persist global models routing under ~/.eos/settings.json['models'] (0o600)."""
    global_path = router_mod._global_settings_path()
    global_raw = router_mod._read_json_mapping_safe(global_path) if global_path.exists() else {}
    existing_models = global_raw.get("models")
    merge = bool(body.get("merge", True))
    if merge and isinstance(existing_models, dict):
        current = dict(existing_models)
    else:
        current = router_mod._default_models_doc()

    doc: dict[str, Any] = {
        "version": 1,
        "active_preset": str(current.get("active_preset") or "local_only"),
        "allow_fallback_cost_escalation": bool(current.get("allow_fallback_cost_escalation", False)),
        "profiles": dict(current.get("profiles") or router_mod._default_models_doc()["profiles"]),
        "surfaces": dict(current.get("surfaces") or router_mod._default_models_doc()["surfaces"]),
        "caps": dict(current.get("caps") or router_mod._default_models_doc()["caps"]),
    }

    if body.get("preset"):
        doc = router_mod.apply_preset_config(str(body["preset"]), doc)
    if "allow_fallback_cost_escalation" in body:
        doc["allow_fallback_cost_escalation"] = bool(body["allow_fallback_cost_escalation"])
    if "active_preset" in body and body["active_preset"]:
        doc["active_preset"] = str(body["active_preset"]).strip()[:64]

    if "profiles" in body:
        raw_profiles = body["profiles"]
        if not isinstance(raw_profiles, dict):
            raise router_mod.LlmRouterConfigError("'profiles' must be an object", code="invalid_profiles")
        new_profiles = (
            dict(doc["profiles"])
            if merge
            else {"local_default": router_mod._default_models_doc()["profiles"]["local_default"]}
        )
        for pname, pcfg in raw_profiles.items():
            if pcfg is None:
                if str(pname) != "local_default":
                    new_profiles.pop(str(pname), None)
                continue
            sanitized = router_mod.sanitize_profile(str(pname), pcfg)
            stored: dict[str, Any] = {
                "provider": sanitized["provider"],
                "model": sanitized["model"],
                "base_url": sanitized["base_url"],
                "api_key_env": sanitized["api_key_env"],
                "cost_tier": sanitized["cost_tier"],
                "allow_card_override": sanitized["allow_card_override"],
                "data_collection": sanitized["data_collection"],
                "timeout_seconds": sanitized["timeout_seconds"],
                "enabled": sanitized["enabled"],
            }
            if "max_tokens" in sanitized:
                stored["max_tokens"] = sanitized["max_tokens"]
            new_profiles[sanitized["name"]] = stored
        doc["profiles"] = new_profiles

    if "surfaces" in body:
        raw_surfaces = body["surfaces"]
        if not isinstance(raw_surfaces, dict):
            raise router_mod.LlmRouterConfigError("'surfaces' must be an object", code="invalid_surfaces")
        for sname, scfg in raw_surfaces.items():
            if sname not in router_mod.TASK_SURFACES:
                if sname in router_mod.RESERVED_TASK_SURFACES:
                    raise router_mod.LlmRouterConfigError(
                        f"Surface {sname!r} is reserved for v1.10.0 Companion Node",
                        code="reserved_surface",
                    )
                raise router_mod.LlmRouterConfigError(f"Unknown task surface {sname!r}", code="invalid_surface")
            if not isinstance(scfg, dict):
                raise router_mod.LlmRouterConfigError(f"Surface {sname!r} config must be an object", code="invalid_surface")
            prof_ref = str(scfg.get("profile") or "local_default").strip()
            if prof_ref not in doc["profiles"]:
                raise router_mod.LlmRouterConfigError(
                    f"Surface {sname!r} references unknown profile {prof_ref!r}",
                    code="unknown_profile",
                )
            raw_fbs = scfg.get("fallbacks") or []
            if not isinstance(raw_fbs, (list, tuple)):
                raise router_mod.LlmRouterConfigError(f"Surface {sname!r} fallbacks must be a list", code="invalid_fallbacks")
            clean_fbs: list[str] = []
            for fb in raw_fbs:
                fb_name = str(fb or "").strip()
                if not fb_name or fb_name == prof_ref:
                    continue
                if fb_name not in doc["profiles"]:
                    raise router_mod.LlmRouterConfigError(
                        f"Surface {sname!r} fallback references unknown profile {fb_name!r}",
                        code="unknown_profile",
                    )
                if fb_name not in clean_fbs:
                    clean_fbs.append(fb_name)
            if len(clean_fbs) > router_mod.MAX_FALLBACK_HOPS - 1:
                raise router_mod.LlmRouterConfigError(
                    f"Surface {sname!r} allows at most {router_mod.MAX_FALLBACK_HOPS - 1} fallbacks",
                    code="too_many_fallbacks",
                )
            doc["surfaces"][sname] = {"profile": prof_ref, "fallbacks": clean_fbs}

    if "caps" in body:
        doc["caps"] = router_mod._normalize_caps(body["caps"])

    for sname in router_mod.TASK_SURFACES:
        scfg = doc["surfaces"].get(sname) or {"profile": "local_default", "fallbacks": []}
        if scfg.get("profile") not in doc["profiles"]:
            scfg["profile"] = "local_default"
        scfg["fallbacks"] = [
            fb for fb in (scfg.get("fallbacks") or []) if fb in doc["profiles"]
        ][: router_mod.MAX_FALLBACK_HOPS - 1]
        doc["surfaces"][sname] = scfg

    global_raw["models"] = doc
    router_mod._write_json_0600(global_path, global_raw)


def _collect_models_config_payload(ctx: _RepoContext, *, surface: str | None = None) -> dict[str, Any]:
    """Return effective model-routing profiles, surfaces, caps, and env presence without raw secrets."""
    router_mod = _load_eos_llm_router()
    if router_mod is None:
        return {"ok": False, "error": "llm_router_unavailable"}
    status = router_mod.summarize_models_status(ctx.repo_root, surface=surface)
    env_names: set[str] = set()
    for spec in router_mod.PROVIDER_CATALOG:
        ev = str(spec.get("default_api_key_env") or "").strip()
        if ev and router_mod.SAFE_ENV_VAR_RE.match(ev):
            env_names.add(ev)
    for prof in (status.get("profiles") or {}).values():
        if isinstance(prof, dict):
            ev = str(prof.get("api_key_env") or "").strip()
            if ev and router_mod.SAFE_ENV_VAR_RE.match(ev):
                env_names.add(ev)
    has_repo_override = False
    try:
        mpath = router_mod.models_config_path(ctx.repo_root)
        has_repo_override = bool(router_mod._read_json_mapping_safe(mpath)) if mpath.exists() else False
    except Exception:  # noqa: BLE001
        has_repo_override = False

    out = dict(status)
    out["providers"] = list(router_mod.PROVIDER_CATALOG)
    out["env_presence"] = {name: bool(os.environ.get(name, "").strip()) for name in sorted(env_names)}
    out["writable"] = bool(ctx.writable)
    out["global_scope_allowed"] = not _is_global_settings_blocked(ctx)
    out["has_repo_models_override"] = has_repo_override
    out["exclude_private"] = bool(ctx.exclude_private)
    if ctx.exclude_private:
        out.pop("repo_root", None)
        out.pop("models_config_path", None)
        if isinstance(out.get("budget"), dict):
            b = dict(out["budget"])
            b.pop("ledger_path", None)
            b.pop("repo_root", None)
            out["budget"] = b
    return out


def _json_safe_value(val: Any) -> Any:
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, Path):
        return str(val)
    if isinstance(val, Mapping):
        return {str(k): _json_safe_value(v) for k, v in val.items() if not callable(v)}
    if isinstance(val, (list, tuple)):
        return [_json_safe_value(v) for v in val if not callable(v)]
    return str(val)


def _sanitize_extension_tabs(raw_tabs: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None) -> list[dict[str, Any]]:
    tabs_out: list[dict[str, Any]] = []
    for item in raw_tabs or ():
        if not isinstance(item, Mapping):
            continue
        cleaned = _json_safe_value(dict(item))
        if isinstance(cleaned, dict) and cleaned.get("id") and cleaned.get("label"):
            tabs_out.append(cleaned)
    return tabs_out


def _collect_extension_tabs_for_repo(repo_root: Path | str | None) -> list[dict[str, Any]]:
    ext_mod = _load_cns_extensions()
    if ext_mod is None or not ext_mod.has_installed_extensions():
        return []
    try:
        raw_tabs = ext_mod.collect_dashboard_tabs(repo_root=repo_root)
    except Exception:  # noqa: BLE001
        return []
    return _sanitize_extension_tabs(raw_tabs)


def _is_private_routing_source(src_str: str, repo_root: Path) -> bool:
    clean = str(src_str or "").strip()
    if not clean or clean == "builtin_defaults":
        return False
    try:
        rel = Path(clean).resolve().relative_to(repo_root.resolve()).as_posix()
    except (OSError, ValueError):
        return True
    parts = Path(rel).parts
    if any(part in (".cns-local", ".eos-local") for part in parts):
        return True
    if parts and parts[-1] == "inbox_bridge.yaml":
        return True
    return False


def _rel_routing_source(src_str: str, repo_root: Path) -> str:
    clean = str(src_str or "").strip()
    if not clean:
        return ""
    try:
        return Path(clean).resolve().relative_to(repo_root.resolve()).as_posix()
    except (OSError, ValueError):
        if clean.endswith("inbox_bridge.yaml"):
            return "~/.cns/inbox_bridge.yaml"
        return Path(clean).name


def _collect_intake_routes_payload(
    ctx: "_RepoContext",
    *,
    exclude_private: bool | None = None,
    viewer: Any = None,
) -> tuple[int, dict[str, Any]]:
    routing_mod = _load_cns_routing()
    if routing_mod is None:
        return 503, {"ok": False, "error": "routing_module_unavailable"}
    intake_err_cls = getattr(cns_intake, "IntakeConfigError", ()) if cns_intake is not None else ()
    try:
        cfg = routing_mod.load_routing_config(ctx.repo_root, require_0600_bridge=False)
    except (routing_mod.RoutingError, ValueError, OSError) as exc:
        msg = cns_secret_patterns.redact_secrets(str(exc))
        if cns_rewind is not None:
            msg = cns_rewind.strip_host_paths(msg)
        return 400, {"ok": False, "error": "invalid_routing_config", "message": msg}
    except Exception as exc:  # noqa: BLE001
        if intake_err_cls and isinstance(exc, intake_err_cls):
            msg = cns_secret_patterns.redact_secrets(str(exc))
            if cns_rewind is not None:
                msg = cns_rewind.strip_host_paths(msg)
            return 400, {"ok": False, "error": "invalid_routing_config", "message": msg}
        raise

    private_stream_ids: set[str] = set()
    try:
        all_streams = cns_config.load_all_stream_settings(
            repo_root=ctx.repo_root,
            base_config_path=ctx.config_path,
            extra_config_path=ctx.extra_streams_path,
        )
        for sid, sdata in (all_streams or {}).items():
            if isinstance(sdata, Mapping) and (
                _meta_flag_truthy(sdata.get("private")) or str(sdata.get("source_scope") or "").strip() == "local_private"
            ):
                private_stream_ids.add(str(sid).strip().lower())
    except Exception:  # noqa: BLE001
        private_stream_ids = set()

    _eff_v_ir, eff_bin_excl_ir = ctx._resolve_eff_viewer(viewer)
    excl_priv = bool(eff_bin_excl_ir if exclude_private is None else (exclude_private or eff_bin_excl_ir))
    sources_out: list[str] = []
    for raw_src in cfg.get("sources") or ():
        src_str = str(raw_src or "")
        if excl_priv and _is_private_routing_source(src_str, ctx.repo_root):
            continue
        rel_src = _rel_routing_source(src_str, ctx.repo_root)
        if rel_src and rel_src not in sources_out:
            sources_out.append(rel_src)

    routes_out: list[dict[str, Any]] = []
    for r in cfg.get("routes") or ():
        if not isinstance(r, Mapping):
            continue
        src_str = str(r.get("source") or "")
        is_priv_src = _is_private_routing_source(src_str, ctx.repo_root)
        target_stream = str(r.get("target_stream") or "")
        is_priv_stream = target_stream.strip().lower() in private_stream_ids
        is_priv_route = bool(is_priv_src or is_priv_stream)
        if excl_priv and is_priv_route:
            continue
        desc = cns_secret_patterns.redact_secrets(str(r.get("description") or ""))
        if cns_rewind is not None and desc:
            desc = cns_rewind.strip_host_paths(desc)
        routes_out.append(
            {
                "id": str(r.get("id") or ""),
                "target_stream": target_stream,
                "target_stream_kind": str(r.get("target_stream_kind") or "unknown"),
                "addresses": [str(a) for a in (r.get("addresses") or ())],
                "aliases": [str(a) for a in (r.get("aliases") or ())],
                "mcp_routes": [str(m) for m in (r.get("mcp_routes") or ())],
                "mcp_token_count": len(r.get("mcp_tokens") or ()),
                "catch_all": bool(r.get("catch_all", False)),
                "allow_public_senders": bool(r.get("allow_public_senders", False)),
                "priority": int(r.get("priority", 100)),
                "tags": [str(t) for t in (r.get("tags") or ())],
                "description": desc,
                "private": is_priv_route,
            }
        )

    cls_cfg = cfg.get("classifier") if isinstance(cfg.get("classifier"), Mapping) else {}
    cf_cfg = cfg.get("cloudflare") if isinstance(cfg.get("cloudflare"), Mapping) else {}
    raw_llm_profile = str(cls_cfg.get("llm_profile") or "").strip() or None
    payload: dict[str, Any] = {
        "ok": True,
        "repo_id": ctx.repo_id,
        "exclude_private": excl_priv,
        "default_stream": str(cfg.get("default_stream") or "inbox"),
        "sources": sources_out,
        "routes": routes_out,
        "mcp_binding_count": 0 if excl_priv else len(cfg.get("mcp_bindings") or {}),
        "classifier": {
            "mode": str(cls_cfg.get("mode") or "reflex"),
            "confidence_threshold": float(cls_cfg.get("confidence_threshold", 0.70)),
            "allow_llm_router": bool(cls_cfg.get("allow_llm_router", False)),
            "llm_profile": None if excl_priv else raw_llm_profile,
            "use_default_rules": bool(cls_cfg.get("use_default_rules", True)),
            "reflex_rule_count": len(cls_cfg.get("reflex_rules") or ()),
        },
        "quarantine_fallback": {
            "default_stream": str(cfg.get("default_stream") or "inbox"),
            "unmatched_target": "inbox",
            "low_confidence_target": "inbox",
            "executable_requires_human_promotion": True,
        },
        "cloudflare": {
            "worker_name": str(cf_cfg.get("worker_name") or "cns-email-to-inbox-bridge"),
            "delivery_mode": str(cf_cfg.get("delivery_mode") or "github_dispatch"),
            "support_mode": str(cf_cfg.get("support_mode") or "support_public_quarantined"),
        },
    }
    return 200, payload


def _sanitize_gc_report(
    report: Mapping[str, Any],
    *,
    repo_id: str,
    exclude_private: bool,
) -> dict[str, Any]:
    sanitized_items: list[dict[str, Any]] = []
    for raw_it in report.get("items") or ():
        if not isinstance(raw_it, Mapping):
            continue
        is_priv = bool(raw_it.get("is_private", False))
        if exclude_private and is_priv:
            continue
        reason = cns_secret_patterns.redact_secrets(str(raw_it.get("reason") or ""))
        if cns_rewind is not None and reason:
            reason = cns_rewind.strip_host_paths(reason)
        sanitized_items.append(
            {
                "kind": str(raw_it.get("kind") or ""),
                "epic_id": str(raw_it.get("epic_id") or ""),
                "epic_rel": str(raw_it.get("epic_rel") or ""),
                "card_id": raw_it.get("card_id"),
                "card_rel": raw_it.get("card_rel"),
                "current_status": str(raw_it.get("current_status") or ""),
                "target_status": str(raw_it.get("target_status") or ""),
                "matched_ref": str(raw_it.get("matched_ref") or ""),
                "reason": reason,
                "is_private": is_priv,
            }
        )
    raw_counts = dict(report.get("counts") or {})
    out: dict[str, Any] = {
        "ok": bool(report.get("ok", True)),
        "clean": bool(report.get("clean", len(sanitized_items) == 0)),
        "repo_id": repo_id,
        "exclude_private": bool(exclude_private),
        "epics_scanned": int(report.get("epics_scanned", 0)),
        "cards_scanned": int(report.get("cards_scanned", 0)),
        "git_tags_count": int(report.get("git_tags_count", 0)),
        "counts": {
            "completed_epics_still_active": int(raw_counts.get("completed_epics_still_active", 0)),
            "release_gate_cards_open": int(raw_counts.get("release_gate_cards_open", 0)),
            "linked_shipped_cards_open": int(raw_counts.get("linked_shipped_cards_open", 0)),
            "total": int(raw_counts.get("total", len(sanitized_items))),
        },
        "items": sanitized_items,
        "deleted_files": [],
    }
    if "mode" in report:
        out["mode"] = str(report.get("mode") or "dry_run")
    if "initial_drift_count" in report:
        out["initial_drift_count"] = int(report.get("initial_drift_count") or 0)
    if "applied_count" in report:
        out["applied_count"] = int(report.get("applied_count") or 0)
    if "applied" in report:
        out["applied"] = _json_safe_value(list(report.get("applied") or ()))
    if "checkpointed_epics" in report:
        out["checkpointed_epics"] = _json_safe_value(list(report.get("checkpointed_epics") or ()))
    return out


_VALID_FINOPS_BILLING_MODES: tuple[str, ...] = ("api", "subscription")


def _normalize_billing_mode(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    norm = raw.strip().lower()
    return norm if norm in _VALID_FINOPS_BILLING_MODES else None


def _resolve_repo_finops_billing_mode(
    repo_root: Path | str | None,
    *,
    cfg_dict: dict[str, Any] | None = None,
) -> str:
    """Resolve repo-configured ``finops.billing_mode`` (``'api'`` default or ``'subscription'``)."""
    raw_cfg: dict[str, Any] = {}
    if isinstance(cfg_dict, dict):
        raw_cfg = cfg_dict
    elif repo_root is not None:
        try:
            loaded = cns_config.load_repo_config(repo_root=Path(repo_root).expanduser().resolve())
            if isinstance(loaded, dict):
                raw_cfg = loaded
        except Exception:  # noqa: BLE001
            raw_cfg = {}
    fn_raw = raw_cfg.get("finops")
    if isinstance(fn_raw, dict):
        bm = _normalize_billing_mode(fn_raw.get("billing_mode"))
        if bm is not None:
            return bm
    try:
        fn_loaded = cns_config.load_finops_config(raw_cfg)
        bm2 = _normalize_billing_mode(fn_loaded.get("billing_mode"))
        if bm2 is not None:
            return bm2
    except Exception:  # noqa: BLE001
        pass
    return "api"


def _enrich_settings_payload(payload: dict[str, Any], *, repo_root: Path | str | None = None) -> dict[str, Any]:
    """Attach boolean-only ``env_presence`` flags for known provider env vars without exposing secrets."""
    out = dict(payload or {})
    env_names: set[str] = set()
    cur_env = str(out.get("api_key_env") or "").strip()
    if cur_env and cns_chat_store.SAFE_ENV_VAR_RE.match(cur_env):
        env_names.add(cur_env)
    for spec in out.get("providers") or []:
        if isinstance(spec, dict):
            ev = str(spec.get("default_api_key_env") or "").strip()
            if ev and cns_chat_store.SAFE_ENV_VAR_RE.match(ev):
                env_names.add(ev)
    out["env_presence"] = {
        name: bool(os.environ.get(name, "").strip())
        for name in sorted(env_names)
    }
    out["extension_tabs"] = _collect_extension_tabs_for_repo(repo_root)
    pf_cfg: dict[str, Any] = {"mode": "light", "block_on": "hard_only"}
    finops_cfg: dict[str, Any] = {
        "auto_ingest_enabled": cns_config.DEFAULT_FINOPS_AUTO_INGEST_ENABLED,
        "auto_ingest_cooldown_minutes": cns_config.DEFAULT_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES,
        "billing_mode": "api",
    }
    if repo_root is not None:
        try:
            rr = Path(repo_root).expanduser().resolve()
            cfg_p = cns_config.resolve_repo_config_file(rr)
            loaded_c = (
                cns_config.yaml_safe_load(cfg_p.read_text(encoding="utf-8"))
                if (cfg_p is not None and cfg_p.is_file() and not cfg_p.is_symlink())
                else {}
            )
            cfg_dict = loaded_c if isinstance(loaded_c, dict) else {}
            pf_cfg = cns_config.load_preflight_config(cfg_dict)
            finops_cfg = dict(cns_config.load_finops_config(cfg_dict))
            finops_cfg["billing_mode"] = _resolve_repo_finops_billing_mode(rr, cfg_dict=cfg_dict)
        except Exception:  # noqa: BLE001
            pf_cfg = {"mode": "light", "block_on": "hard_only"}
            finops_cfg = {
                "auto_ingest_enabled": cns_config.DEFAULT_FINOPS_AUTO_INGEST_ENABLED,
                "auto_ingest_cooldown_minutes": cns_config.DEFAULT_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES,
                "billing_mode": "api",
            }
    eff_bm = _normalize_billing_mode(finops_cfg.get("billing_mode")) or "api"
    finops_cfg["billing_mode"] = eff_bm
    out["preflight"] = pf_cfg
    out["finops"] = finops_cfg
    out["finops_auto_ingest_enabled"] = bool(finops_cfg.get("auto_ingest_enabled", False))
    out["finops_auto_ingest_cooldown_minutes"] = int(
        finops_cfg.get("auto_ingest_cooldown_minutes", cns_config.DEFAULT_FINOPS_AUTO_INGEST_COOLDOWN_MINUTES)
    )
    out["finops_billing_mode"] = eff_bm
    return out


def _apply_policy_wizard_prompt(
    ctx: _RepoContext,
    tpl: dict[str, Any],
    prompt: str,
    *,
    team_choice: str,
) -> tuple[dict[str, Any], list[str], str, str]:
    """Deterministically apply natural-language Policy Studio wizard requests to ``tpl``."""
    clean = str(prompt or "").strip()
    if not clean:
        return tpl, [], "", "deterministic_zero_cost"

    low = clean.lower()
    changes: list[str] = []

    if low in ("/help", "help", "?"):
        return (
            tpl,
            [],
            "Supported Policy Studio commands: set preset (`solo-builder`, `oss-maintainer-community`, `full-team-engineering`, `security-appsec`, `sre-operations`), set safety mode (`shadow` / `enforced`), set tier (`L1` / `L2` / `L3`), set daily cap (`daily cap $10`), or adjust dials (`max open decisions 5`, `cascade limit 2`, `override ttl 1800`).",
            "deterministic_zero_cost",
        )

    preset_aliases: tuple[tuple[tuple[str, ...], str], ...] = (
        (("solo-builder", "solo builder", "solo"), "solo-builder"),
        (("oss-maintainer-community", "oss maintainer", "open source", "oss"), "oss-maintainer-community"),
        (("full-team-engineering", "full team", "full-team", "team engineering"), "full-team-engineering"),
        (("security-appsec", "appsec", "security"), "security-appsec"),
        (("sre-operations", "sre"), "sre-operations"),
        (("research-formal-methods", "formal methods", "research"), "research-formal-methods"),
        (("docs-knowledge-factory", "knowledge factory", "docs"), "docs-knowledge-factory"),
        (("executive-private-backoffice", "executive", "backoffice"), "executive-private-backoffice"),
        (("community-support", "community support"), "community-support"),
    )
    matched_preset: str | None = None
    for terms, slug in preset_aliases:
        if any(re.search(rf"(?<![a-z0-9_-]){re.escape(t)}(?![a-z0-9_-])", low) for t in terms):
            matched_preset = slug
            break
    if matched_preset and matched_preset != team_choice and cns_blueprints is not None:
        try:
            reloaded = {
                k: v for k, v in cns_blueprints.load_mandate_template(matched_preset, repo_root=ctx.repo_root).items()
                if not str(k).startswith("_")
            }
            reloaded["enforcement_mode"] = tpl.get("enforcement_mode", "shadow")
            reloaded["self_improvement_tier"] = tpl.get("self_improvement_tier", "L1")
            if "daily_cap_usd" in tpl:
                reloaded["daily_cap_usd"] = tpl["daily_cap_usd"]
            tpl = reloaded
            changes.append(f"preset -> {matched_preset}")
        except Exception:  # noqa: BLE001
            pass

    if re.search(r"\b(enforced|enforce|strict|blocking)\b", low):
        tpl["enforcement_mode"] = "enforced"
        changes.append("enforcement_mode -> enforced")
    elif re.search(r"\b(shadow|observe|observational|dry[- ]?run)\b", low):
        tpl["enforcement_mode"] = "shadow"
        changes.append("enforcement_mode -> shadow")

    tier_m = re.search(r"\b(l1|l2|l3)\b", low)
    if tier_m:
        new_tier = tier_m.group(1).upper()
        tpl["self_improvement_tier"] = new_tier
        changes.append(f"self_improvement_tier -> {new_tier}")

    cap_m = re.search(
        r"(?:daily\s*(?:budget|cap|limit)|budget|cap)\s*(?:to|=|:|\s+at|\s+of)?\s*\$?\s*(\d+(?:\.\d+)?)"
        r"|\$\s*(\d+(?:\.\d+)?)",
        low,
    )
    if cap_m:
        raw_cap = cap_m.group(1) or cap_m.group(2)
        if raw_cap is not None:
            cap_val = round(max(0.01, float(raw_cap)), 4)
            tpl["daily_cap_usd"] = cap_val
            dials = tpl.get("dials") if isinstance(tpl.get("dials"), dict) else {}
            dials["daily_cap_usd"] = cap_val
            tpl["dials"] = dials
            changes.append(f"daily_cap_usd -> ${cap_val:g}")

    max_dec_m = re.search(r"(?:max\s*(?:open\s*)?decisions?)\s*(?:to|=|:)?\s*(\d+)", low)
    if max_dec_m:
        val = max(1, min(100, int(max_dec_m.group(1))))
        dials = tpl.get("dials") if isinstance(tpl.get("dials"), dict) else {}
        dials["max_open_agent_decisions_per_epic"] = val
        tpl["dials"] = dials
        changes.append(f"max_open_agent_decisions_per_epic -> {val}")

    casc_m = re.search(r"(?:cascade(?:\s*limit)?|chain\s*depth)\s*(?:to|=|:)?\s*(\d+)", low)
    if casc_m:
        val = max(0, min(10, int(casc_m.group(1))))
        dials = tpl.get("dials") if isinstance(tpl.get("dials"), dict) else {}
        dials["arbiter_cascade_limit"] = val
        tpl["dials"] = dials
        changes.append(f"arbiter_cascade_limit -> {val}")

    ttl_m = re.search(r"(?:override\s*ttl|ttl)\s*(?:to|=|:)?\s*(\d+)", low)
    if ttl_m:
        val = max(60, min(86400, int(ttl_m.group(1))))
        dials = tpl.get("dials") if isinstance(tpl.get("dials"), dict) else {}
        dials["default_override_ttl_seconds"] = val
        tpl["dials"] = dials
        changes.append(f"default_override_ttl_seconds -> {val}s")

    if changes:
        explanation = f"Applied from prompt ({', '.join(changes)})."
        return tpl, changes, explanation, "deterministic_zero_cost"

    # Optional non-local LLM fallback for open-ended policy wizard prompts (never auto-activates)
    try:
        chat_settings = cns_chat_store.load_settings(ctx.repo_root)
    except Exception:  # noqa: BLE001
        chat_settings = {"provider": "local"}
    prov = str(chat_settings.get("provider") or "local").strip().lower()
    if prov != "local" and cns_config.get_env("CNS_CHAT_ENABLED", "EOS_CHAT_ENABLED", "1") != "0":
        env_var = str(chat_settings.get("api_key_env") or "").strip()
        has_cred = (not chat_settings.get("requires_key")) or bool(env_var and os.environ.get(env_var, "").strip())
        if has_cred:
            kind = str(chat_settings.get("provider_kind") or "openai_compat")
            wiz_prompt = (
                "Update this EOS policy template JSON according to the user request. "
                "Return strict JSON with optional keys: enforcement_mode ('shadow'|'enforced'), "
                "self_improvement_tier ('L1'|'L2'|'L3'), daily_cap_usd (number), "
                "dials (object), and explanation (string).\n\n"
                f"CURRENT_POLICY:\n{json.dumps(tpl, ensure_ascii=False)}\n\nREQUEST: {clean}"
            )
            if kind == "gemini":
                raw_txt, _err = cns_control._call_gemini_provider(chat_settings, "", wiz_prompt, [])
            elif kind == "anthropic":
                raw_txt, _err = cns_control._call_anthropic_provider(chat_settings, "", wiz_prompt, [])
            else:
                raw_txt, _err = cns_control._call_openai_compat_provider(chat_settings, "", wiz_prompt, [])
            parsed = cns_control._extract_json_object(raw_txt) if raw_txt else None
            if isinstance(parsed, dict):
                if parsed.get("enforcement_mode") in ("shadow", "enforced"):
                    tpl["enforcement_mode"] = parsed["enforcement_mode"]
                    changes.append(f"enforcement_mode -> {parsed['enforcement_mode']}")
                if parsed.get("self_improvement_tier") in ("L1", "L2", "L3"):
                    tpl["self_improvement_tier"] = parsed["self_improvement_tier"]
                    changes.append(f"self_improvement_tier -> {parsed['self_improvement_tier']}")
                if isinstance(parsed.get("daily_cap_usd"), (int, float)) and not isinstance(parsed.get("daily_cap_usd"), bool):
                    cap_v = round(max(0.01, float(parsed["daily_cap_usd"])), 4)
                    tpl["daily_cap_usd"] = cap_v
                    dials = tpl.get("dials") if isinstance(tpl.get("dials"), dict) else {}
                    dials["daily_cap_usd"] = cap_v
                    tpl["dials"] = dials
                    changes.append(f"daily_cap_usd -> ${cap_v:g}")
                if isinstance(parsed.get("dials"), dict):
                    dials = tpl.get("dials") if isinstance(tpl.get("dials"), dict) else {}
                    for dk in ("max_open_agent_decisions_per_epic", "arbiter_cascade_limit", "default_override_ttl_seconds", "shadow_require_coverage"):
                        if dk in parsed["dials"]:
                            dials[dk] = parsed["dials"][dk]
                            changes.append(f"{dk} -> {parsed['dials'][dk]}")
                    tpl["dials"] = dials
                expl = str(parsed.get("explanation") or "").strip() or (
                    f"Updated via {prov} ({', '.join(changes)})." if changes else "Reviewed policy with configured model."
                )
                return tpl, changes, expl, f"llm:{prov}"

    return (
        tpl,
        [],
        "No matching parameter override found in prompt. Try `daily cap $10`, `enforced`, `shadow`, `L1`/`L2`/`L3`, `max open decisions 5`, or a preset name like `security-appsec`.",
        "deterministic_zero_cost",
    )


def _run_policy_studio_action(ctx: _RepoContext, body: dict[str, Any], *, actor: str) -> dict[str, Any]:
    mand_mod = _load_eos_mandates()
    if mand_mod is None:
        raise ValueError("cns_mandates module is unavailable")

    mode = str(body.get("mode") or "lint").strip().lower()
    if mode not in ("lint", "simulate", "propose", "wizard"):
        raise ValueError("mode must be lint, simulate, propose, or wizard")

    if mode == "wizard":
        answers = body.get("answers") if isinstance(body.get("answers"), dict) else {}
        team_choice = _normalize_mandate_template_slug(answers.get("team") or body.get("preset") or "solo-builder")
        safety_choice = str(answers.get("safety_mode") or body.get("safety_mode") or "shadow").strip().lower()
        tier_choice = str(answers.get("self_improvement_tier") or body.get("self_improvement_tier") or "L1").strip().upper()
        if cns_blueprints is not None:
            tpl = {
                k: v for k, v in cns_blueprints.load_mandate_template(team_choice, repo_root=ctx.repo_root).items()
                if not str(k).startswith("_")
            }
        else:
            tpl = {"schema_version": 1, "preset": team_choice, "rules": []}
        tpl["enforcement_mode"] = "enforced" if safety_choice in ("enforced", "enforce", "guarded") else "shadow"
        tpl["self_improvement_tier"] = tier_choice if tier_choice in ("L1", "L2", "L3") else "L1"
        if body.get("daily_cap_usd") not in (None, "") and not isinstance(body.get("daily_cap_usd"), bool):
            cap_val = round(float(body["daily_cap_usd"]), 4)
            tpl["daily_cap_usd"] = cap_val
            dials = tpl.get("dials") if isinstance(tpl.get("dials"), dict) else {}
            dials["daily_cap_usd"] = cap_val
            tpl["dials"] = dials
        prompt_text = str(body.get("prompt") or "").strip()
        tpl, applied_changes, explanation, wiz_source = _apply_policy_wizard_prompt(
            ctx,
            tpl,
            prompt_text,
            team_choice=team_choice,
        )
        lint_res = mand_mod.lint_policy(tpl, repo_root=ctx.repo_root)
        return {
            "ok": True,
            "mode": "wizard",
            "source": wiz_source,
            "prompt": prompt_text,
            "applied_changes": applied_changes,
            "explanation": explanation,
            "policy": tpl,
            "policy_yaml": yaml.safe_dump(tpl, sort_keys=False, allow_unicode=True),
            "lint": lint_res,
        }

    raw_policy = body.get("policy")
    if isinstance(raw_policy, str):
        parsed_pol = cns_config.yaml_safe_load(raw_policy)
        if not isinstance(parsed_pol, dict):
            raise ValueError("Policy YAML must decode to a mapping")
        pol_dict = parsed_pol
    elif isinstance(raw_policy, dict):
        pol_dict = dict(raw_policy)
    else:
        eff = mand_mod.load_effective_governance(ctx.repo_root)
        pol_dict = {
            "schema_version": int(eff.get("schema_version") or 1),
            "enforcement_mode": str(eff.get("enforcement_mode") or "shadow"),
            "self_improvement_tier": str(eff.get("self_improvement_tier") or "L1"),
            "dials": dict(eff.get("dials") or {}),
            "rules": list(eff.get("rules") or []),
        }

    lint_res = mand_mod.lint_policy(pol_dict, repo_root=ctx.repo_root)
    if mode == "lint":
        return {"ok": True, "mode": "lint", "lint": lint_res, "policy": pol_dict}

    if mode == "simulate":
        scenarios = body.get("scenarios") if isinstance(body.get("scenarios"), list) else [
            {"id": "read-only-status", "action": "read", "mutating": False, "path": "README.md"},
            {"id": "constitution-edit", "action": "edit", "mutating": True, "path": "eos/constitution.yaml"},
            {"id": "code-edit", "action": "edit", "mutating": True, "path": "src/app.py"},
        ]
        sim_res = mand_mod.simulate_policy(pol_dict, scenarios, repo_root=ctx.repo_root)
        return {"ok": True, "mode": "simulate", "lint": lint_res, "simulation": sim_res}

    # mode == "propose": stage a pending amendment (NEVER auto-activates)
    title = str(body.get("title") or "Policy Studio Proposed Amendment").strip()
    rationale = str(body.get("rationale") or "Proposed from Dashboard Policy Studio").strip()
    target_layer = str(body.get("target_layer") or "L2").strip()
    if target_layer.lower() in ("repo", "mandates"):
        target_layer = "L2"
    is_widening = bool(body.get("is_widening", False))
    prop_res = mand_mod.propose_amendment(
        ctx.repo_root,
        title=title,
        target_layer=target_layer,
        patch_payload=pol_dict,
        rationale=rationale,
        proposer=actor,
        actor_tier=str(body.get("actor_tier") or "L2"),
        is_widening=is_widening,
    )
    ctx.invalidate_cache()
    return {"ok": True, "mode": "propose", "lint": lint_res, **prop_res}


_STREAM_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
_STREAM_ID_SHAPE_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_STREAM_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_RESERVED_LEDGER_EPIC_TAGS = frozenset({"CRM", "IDE", "WCH", "NOT", "MKT", "TIM", "PAP"})
_EPIC_BACKED_STREAM_KINDS = frozenset({"epic_stream", "epics_dir", "epics_list", "cns_epics"})
_SCAFFOLD_EOS_FILES = frozenset({"EPIC.md", "DECISIONS.md", "PLAN.md", "STATE.md", "README.md"})
_SCAFFOLD_GENERATED_FILES = frozenset({"LEDGER.md", "DAG.md", "CHECKLIST.md"})
_SCAFFOLD_LOG_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.md$")


class StreamCrudError(Exception):
    """Structured error raised by custom stream CRUD operations."""

    def __init__(
        self,
        message: str,
        *,
        status: int = 400,
        code: str = "invalid_request",
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.extra = extra or {}


def _ensure_contained_path(path: Path, repo_root: Path, *, label: str = "path") -> Path:
    root = repo_root.resolve()
    if ".." in path.parts:
        raise StreamCrudError(f"{label} escapes repository root", status=400, code="path_escape")
    if _has_symlink_component(path, stop_at=root):
        raise StreamCrudError(f"Symlink detected in {label}", status=400, code="path_escape")
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise StreamCrudError(f"Invalid {label}: {exc}", status=400, code="path_escape") from exc
    if not resolved.is_relative_to(root) or resolved == root:
        raise StreamCrudError(f"{label} escapes repository root", status=400, code="path_escape")
    return resolved


def _slugify_stream_id(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(title or "").lower()).strip("-")
    if not slug or not slug[0].isalpha():
        slug = f"s-{slug}" if slug else "stream"
    slug = slug[:32].rstrip("-_")
    if len(slug) < 2:
        slug = (slug + "-stream")[:32]
    return slug


def _default_stream_color(existing_streams: list[dict[str, Any]]) -> str:
    palette = [v for k, v in streams.STREAM_PALETTE.items() if k != "other" and _STREAM_HEX_COLOR_RE.fullmatch(v)]
    if not palette:
        return "#2563eb"
    return palette[len(existing_streams) % len(palette)]


def _derive_unique_stream_epic_id(
    slug: str,
    existing_epic_ids: set[str],
    stream_base: Path,
) -> str:
    alnum = re.sub(r"[^A-Z0-9]", "", slug.upper())
    base_tag = (alnum + "XXX")[:3]
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    candidates: list[str] = [base_tag]
    for ch in alphabet:
        candidates.append(base_tag[:2] + ch)
    for idx in range(64):
        digest = hashlib.sha256(f"{slug}:{idx}".encode("utf-8")).digest()
        candidates.append("".join(alphabet[b % len(alphabet)] for b in digest[:3]))
    for tag in candidates:
        if tag in _RESERVED_LEDGER_EPIC_TAGS:
            continue
        cand_id = f"EPIC_001_{tag}"
        if cand_id not in existing_epic_ids and not (stream_base / cand_id).exists():
            return cand_id
    raise StreamCrudError("Could not allocate unique epic ID for custom stream", status=500, code="epic_id_exhausted")


def _load_yaml_mapping_for_write(path: Path, repo_root: Path, *, label: str) -> dict[str, Any]:
    _ensure_contained_path(path, repo_root, label=label)
    if not path.is_file():
        return {}
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise StreamCrudError(f"Failed to read {label}: {exc}", status=500, code="config_read_error") from exc
    if not raw.strip():
        return {}
    try:
        loaded = cns_config.yaml_safe_load(raw) or {}
    except Exception as exc:
        raise StreamCrudError(f"Malformed YAML in {label}: {exc}", status=400, code="invalid_yaml") from exc
    if not isinstance(loaded, dict):
        raise StreamCrudError(f"{label} must be a YAML mapping", status=400, code="invalid_yaml")
    return dict(loaded)


def _write_yaml_mapping_atomic(path: Path, data: dict[str, Any], repo_root: Path, *, mode: int | None = None) -> None:
    resolved = _ensure_contained_path(path, repo_root, label="stream config")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    rendered = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    atomic_write_text(resolved, rendered, encoding="utf-8", mode=mode)


def _is_clean_empty_epic_scaffold(ep_dir: Path, repo_root: Path, *, after_reassign: bool = False) -> bool:
    try:
        resolved = _ensure_contained_path(ep_dir, repo_root, label="epic directory")
    except StreamCrudError:
        return False
    if not resolved.is_dir():
        return False
    cns_dir = cns_config.resolve_epic_meta_dir(resolved)
    if not cns_dir.is_dir() or cns_dir.is_symlink():
        return False
    try:
        top_names = {p.name for p in resolved.iterdir()}
    except OSError:
        return False
    if top_names not in ({"_cns"}, {"_eos"}):
        return False

    allowed_eos_files = set(_SCAFFOLD_EOS_FILES) | {".cns.lock", ".eos.lock"}
    if after_reassign:
        allowed_eos_files.add("OWNER_INBOX.md")

    try:
        cns_entries = list(cns_dir.iterdir())
    except OSError:
        return False
    for entry in cns_entries:
        if entry.is_symlink():
            return False
        if entry.is_file():
            if entry.name not in allowed_eos_files:
                return False
            if entry.name == "DECISIONS.md":
                try:
                    if re.search(r"^##\s+D-\d{8}-\d+", entry.read_text(encoding="utf-8", errors="replace"), re.M):
                        return False
                except OSError:
                    return False
        elif entry.is_dir():
            if entry.name == "work":
                work_entries = list(entry.iterdir())
                for we in work_entries:
                    if we.is_symlink() or not we.is_file() or we.name != ".gitkeep":
                        return False
            elif entry.name == "generated":
                for ge in entry.iterdir():
                    if ge.is_symlink() or not ge.is_file() or ge.name not in _SCAFFOLD_GENERATED_FILES:
                        return False
            elif entry.name == "LOG":
                log_entries = list(entry.iterdir())
                if not after_reassign:
                    if len(log_entries) > 1:
                        return False
                    for le in log_entries:
                        if le.is_symlink() or not le.is_file() or not _SCAFFOLD_LOG_NAME_RE.fullmatch(le.name):
                            return False
                        try:
                            ltxt = le.read_text(encoding="utf-8", errors="replace")
                            non_empty = [ln for ln in ltxt.splitlines() if ln.strip()]
                            if ("_cns/` created (orchestrator)" not in ltxt and "_eos/` created (orchestrator)" not in ltxt) or len(non_empty) > 4:
                                return False
                        except OSError:
                            return False
                else:
                    for le in log_entries:
                        if le.is_symlink() or not le.is_file() or not _SCAFFOLD_LOG_NAME_RE.fullmatch(le.name):
                            return False
            else:
                return False
        else:
            return False
    return True


def _replace_fm_list_field(
    fm_block: list[str],
    key: str,
    new_vals: list[str],
    epic_mod: Any,
) -> list[str]:
    rendered = f"{key}: {epic_mod.yaml_list(new_vals)}"
    out: list[str] = []
    i = 0
    replaced = False
    pat = re.compile(rf"^{re.escape(key)}:")
    while i < len(fm_block):
        line = fm_block[i]
        if pat.match(line):
            out.append(rendered)
            replaced = True
            i += 1
            # Consume YAML block list items if present
            while i < len(fm_block) and (fm_block[i].startswith("  -") or fm_block[i].startswith("\t-") or fm_block[i].startswith("    ")):
                i += 1
            continue
        out.append(line)
        i += 1
    if not replaced:
        out.append(rendered)
    return out


def _rewrite_reassigned_card_text(
    raw_text: str,
    *,
    old_id: str,
    new_id: str,
    src_epic_id: str,
    target_epic_id: str,
    src_stream_id: str,
    id_map_by_epic: dict[tuple[str, str], str],
    local_id_map: dict[str, str],
    stamp: datetime,
    epic_mod: Any,
) -> str:
    fm_str, _body_str, fm_line_count = epic_mod.split_front_matter(raw_text)
    if fm_str is None:
        raise StreamCrudError(f"Card {old_id} is missing YAML front matter", status=400, code="card_parse_error")
    lines = raw_text.split("\n")
    fm_block = list(lines[1 : fm_line_count - 1])
    body_lines = list(lines[fm_line_count:])

    fm_dict = cns_config.yaml_safe_load(fm_str) or {}
    if not isinstance(fm_dict, dict):
        fm_dict = {}

    def _remap_ref(ref: str) -> str:
        s = str(ref or "").strip()
        if "/" in s:
            ep_part, cid_part = s.split("/", 1)
            if (ep_part, cid_part) in id_map_by_epic:
                return id_map_by_epic[(ep_part, cid_part)]
            if ep_part == target_epic_id:
                return cid_part
            return s
        return id_map_by_epic.get((src_epic_id, s)) or local_id_map.get(s) or s

    # Update id and updated front-matter keys
    id_idx = next((i for i, ln in enumerate(fm_block) if re.match(r"^id:", ln)), None)
    if id_idx is not None:
        fm_block[id_idx] = f"id: {new_id}"
    else:
        fm_block.insert(0, f"id: {new_id}")

    upd_line = f"updated: {epic_mod.yaml_scalar(stamp.strftime('%Y-%m-%d %H:%M'))}"
    upd_idx = next((i for i, ln in enumerate(fm_block) if re.match(r"^updated:", ln)), None)
    if upd_idx is not None:
        fm_block[upd_idx] = upd_line
    else:
        fm_block.append(upd_line)

    for list_key in ("depends_on", "related"):
        raw_list = fm_dict.get(list_key)
        if isinstance(raw_list, list) and raw_list:
            new_list = [_remap_ref(str(x)) for x in raw_list]
            if new_list != [str(x) for x in raw_list]:
                fm_block = _replace_fm_list_field(fm_block, list_key, new_list, epic_mod)

    # Update H1 heading if it starts with the old card ID
    if new_id != old_id:
        h1_pat = re.compile(rf"^(#\s+){re.escape(old_id)}(?=$|\s|—|-|:)(.*)$")
        for idx, ln in enumerate(body_lines):
            m = h1_pat.match(ln)
            if m:
                body_lines[idx] = f"{m.group(1)}{new_id}{m.group(2)}"
                break

    # Append History note
    hist_entry = (
        f"- {stamp.strftime('%Y-%m-%d %H:%M ET')} — "
        f"Reassigned from stream {src_stream_id} ({old_id}) (from {src_epic_id})."
    )
    hist_idx = next((i for i, ln in enumerate(body_lines) if re.match(r"^##\s+History\s*$", ln, re.IGNORECASE)), None)
    if hist_idx is None:
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()
        body_lines.extend(["", "## History", "", hist_entry, ""])
    else:
        end = next((i for i in range(hist_idx + 1, len(body_lines)) if re.match(r"^#{1,2}\s", body_lines[i])), len(body_lines))
        last = end - 1
        while last > hist_idx and not body_lines[last].strip():
            last -= 1
        insert_at = last + 1
        body_lines[insert_at:insert_at] = [hist_entry] if last > hist_idx else ["", hist_entry]

    return "\n".join(["---", *fm_block, "---", *body_lines])


def _remove_empty_stream_scaffold(
    src_epics: list[Any],
    repo_root: Path,
    slug: str,
    *,
    after_reassign: bool = False,
) -> tuple[bool, list[str]]:
    removed_paths: list[str] = []
    files_preserved = False
    for ep_obj in src_epics:
        ep_dir = Path(ep_obj.root).resolve()
        if not _is_clean_empty_epic_scaffold(ep_dir, repo_root, after_reassign=after_reassign):
            files_preserved = True
            continue
        parent = ep_dir.parent.resolve()
        streams_shared = (repo_root / "specs" / "STREAMS" / slug).resolve()
        streams_priv = (cns_config.resolve_repo_state_dir(repo_root, ".cns-local", ".eos-local") / "streams" / slug).resolve()
        if parent in (streams_shared, streams_priv):
            siblings = [p for p in parent.iterdir() if p.resolve() != ep_dir]
            if siblings:
                files_preserved = True
                continue
        _ensure_contained_path(ep_dir, repo_root, label="empty stream directory")
        shutil.rmtree(ep_dir)
        removed_paths.append(streams._rel_display(ep_dir, repo_root))
        if parent in (streams_shared, streams_priv) and parent.is_dir() and not any(parent.iterdir()):
            _ensure_contained_path(parent, repo_root, label="empty stream slug directory")
            parent.rmdir()
    return files_preserved, removed_paths


def _create_custom_stream(
    ctx: "_RepoContext",
    body: dict[str, Any],
    *,
    epic_mod: Any,
) -> dict[str, Any]:
    title = " ".join(str(body.get("title") or "").splitlines()).strip()
    if not title:
        raise StreamCrudError("Stream title is required.", status=400, code="missing_title")
    if len(title) > 120:
        raise StreamCrudError("Stream title must be 120 characters or fewer.", status=400, code="invalid_title")

    raw_id = body.get("id")
    if raw_id is not None and str(raw_id).strip() != "":
        slug = str(raw_id).strip()
        if not _STREAM_SLUG_RE.fullmatch(slug):
            raise StreamCrudError(
                f"Invalid stream id {slug!r}: must match {_STREAM_SLUG_RE.pattern}",
                status=400,
                code="invalid_stream_id",
            )
    else:
        slug = _slugify_stream_id(title)
        if not _STREAM_SLUG_RE.fullmatch(slug):
            raise StreamCrudError(
                f"Derived stream id {slug!r} is invalid; provide an explicit slug id.",
                status=400,
                code="invalid_stream_id",
            )

    if slug in cns_config.BUILTIN_STREAM_IDS:
        raise StreamCrudError(
            f"Stream id {slug!r} is reserved for a built-in stream.",
            status=409,
            code="stream_id_conflict",
        )

    raw_color = str(body.get("color") or "").strip()
    if raw_color:
        if not _STREAM_HEX_COLOR_RE.fullmatch(raw_color):
            raise StreamCrudError(
                f"Invalid color {raw_color!r}: must be a 6-digit hex color (#RRGGBB).",
                status=400,
                code="invalid_color",
            )
        color = raw_color.lower()
    else:
        color = ""

    description = " ".join(str(body.get("description") or "").splitlines()).strip()
    raw_priv = body.get("private", False)
    is_private = raw_priv if isinstance(raw_priv, bool) else str(raw_priv or "").strip().lower() in ("true", "1", "yes")
    raw_prefix = body.get("card_id_prefix")
    card_id_prefix: str | None = None
    if raw_prefix is not None and str(raw_prefix).strip() != "":
        try:
            card_id_prefix = cns_config.validate_custom_card_id_prefix(str(raw_prefix))
        except ValueError as exc:
            raise StreamCrudError(str(exc), status=400, code="invalid_card_id_prefix") from exc
    repo_root = ctx.repo_root.resolve()

    with ctx.stream_mutation_lock:
        streams.clear_caches()
        ctx.invalidate_cache()
        snap_before = ctx.get_snapshot(force=True, lite=True)
        existing_streams = list(snap_before.get("streams") or [])
        existing_ids = {str(s.get("id") or "").strip() for s in existing_streams if s.get("id")}
        # Also include configured streams in case exclude_private hid a private stream from snapshot
        scfg = cns_config.load_streams_config(
            base_config_path=ctx.config_path,
            extra_config_path=ctx.extra_streams_path,
            repo_root=repo_root,
        )
        for s in scfg.get("streams") or []:
            if s.get("id"):
                existing_ids.add(str(s["id"]).strip())

        if slug in existing_ids:
            raise StreamCrudError(
                f"Stream {slug!r} already exists.",
                status=409,
                code="stream_id_conflict",
            )

        if not color:
            color = _default_stream_color(existing_streams)

        stream_base = (
            cns_config.resolve_repo_state_dir(repo_root, ".cns-local", ".eos-local") / "streams" / slug
            if is_private
            else repo_root / "specs" / "STREAMS" / slug
        )
        _ensure_contained_path(stream_base, repo_root, label="stream directory")

        existing_epic_ids: set[str] = {
            str(e.get("id") or "").strip()
            for e in (snap_before.get("epics") or [])
            if e.get("id")
        }
        for scan_root in (repo_root / "specs", cns_config.resolve_repo_state_dir(repo_root, ".cns-local", ".eos-local") / "streams"):
            if scan_root.is_dir():
                for ep_d in streams._discover_epic_dirs(scan_root, max_depth=5, prune_nested_projects=False):
                    existing_epic_ids.add(ep_d.name)

        epic_id = _derive_unique_stream_epic_id(slug, existing_epic_ids, stream_base)
        epic_dir = stream_base / epic_id
        resolved_epic_dir = _ensure_contained_path(epic_dir, repo_root, label="epic directory")

        shared_cfg_file, local_streams_file = cns_config.resolve_streams_target_files(
            base_config_path=ctx.config_path,
            repo_root=repo_root,
        )
        target_cfg = local_streams_file if is_private else shared_cfg_file
        cfg_data = _load_yaml_mapping_for_write(target_cfg, repo_root, label="stream config")
        if not is_private and not target_cfg.is_file():
            cfg_data.setdefault("repo_id", repo_root.name)

        try:
            epic_mod.init_epic(
                resolved_epic_dir,
                epic_id,
                title,
                light=False,
                scope=description or title,
            )
            if card_id_prefix:
                epic_md = cns_config.resolve_epic_meta_dir(resolved_epic_dir) / "EPIC.md"
                if epic_md.is_file():
                    epic_text = epic_md.read_text(encoding="utf-8")
                    _fm, _body, fm_lines = epic_mod.split_front_matter(epic_text)
                    lines = epic_text.split("\n")
                    epic_mod.set_front_matter(lines, fm_lines, {"card_id_prefix": card_id_prefix}, epic_md.name)
                    epic_mod.atomic_write_text(epic_md, "\n".join(lines), encoding="utf-8")
        except epic_mod.CnsError as exc:
            raise StreamCrudError(f"Failed to scaffold epic for stream {slug!r}: {exc}", status=400, code="epic_init_failed") from exc

        rel_epic_path = resolved_epic_dir.relative_to(repo_root).as_posix()
        stream_entry: dict[str, Any] = {
            "id": slug,
            "title": title,
            "kind": "epic_stream",
            "category": slug,
            "path": rel_epic_path,
            "color": color,
            "description": description,
            "custom": True,
            "private": is_private,
        }
        if card_id_prefix:
            stream_entry["card_id_prefix"] = card_id_prefix
        raw_list = cfg_data.get("streams")
        pin_before = cns_privacy.verify_repo_privacy_pin(repo_root) if not is_private else {}
        streams_list = list(raw_list) if isinstance(raw_list, list) else []
        streams_list.append(stream_entry)
        cfg_data["streams"] = streams_list
        _write_yaml_mapping_atomic(
            target_cfg,
            cfg_data,
            repo_root,
            mode=0o600 if is_private else None,
        )
        if not is_private and pin_before.get("pinned") and pin_before.get("valid"):
            cns_privacy.pin_repo_privacy_posture(
                repo_root,
                str(pin_before.get("repo_posture") or "private_may_publish"),
                by="dashboard_human",
                update_config=False,
            )

        streams.clear_caches()
        ctx.invalidate_cache()
        clear_streams_settings_cache(repo_root=repo_root)
        fresh = ctx.get_snapshot(force=True, lite=True)
        created_rec = next(
            (s for s in (fresh.get("streams") or []) if s.get("id") == slug),
            {**stream_entry, "deletable": True, "item_count": 0, "source_missing": False},
        )
        return {
            "ok": True,
            "stream": created_rec,
            "epic_id": epic_id,
            "snapshot_hash": str((fresh.get("meta") or {}).get("snapshot_hash") or ""),
            "snapshot": fresh,
        }


def _resolve_stream_epics_for_delete(
    raw_stream: dict[str, Any],
    repo_root: Path,
    epic_mod: Any,
) -> tuple[list[Any], bool]:
    """Return ``(epics_list, is_epic_backed)`` for a stream entry."""
    kind = str(raw_stream.get("kind") or "epics_dir")
    if kind not in _EPIC_BACKED_STREAM_KINDS:
        return [], False
    epics_found: list[Any] = []
    seen: set[Path] = set()
    rel_path_str = str(raw_stream.get("path") or "").strip()

    if kind == "epics_list":
        for ep_rel in raw_stream.get("paths") or []:
            cand = _ensure_contained_path(repo_root / str(ep_rel), repo_root, label="stream epic path")
            if (cns_config.resolve_epic_meta_dir(cand) / "EPIC.md").is_file() and cand not in seen:
                seen.add(cand)
                epics_found.append(epic_mod.load_epic(cand))
        return epics_found, True

    if kind == "epics_dir":
        base_paths = raw_stream.get("paths") or ([rel_path_str] if rel_path_str else [])
        for bp in base_paths:
            cand = _ensure_contained_path(repo_root / str(bp), repo_root, label="stream path")
            if cand.is_dir():
                for ep_dir in streams._discover_epic_dirs(
                    cand,
                    max_depth=int(raw_stream.get("max_depth", 4)),
                    prune_nested_projects=False,
                ):
                    r_ep = _ensure_contained_path(ep_dir, repo_root, label="stream epic path")
                    if r_ep not in seen:
                        seen.add(r_ep)
                        epics_found.append(epic_mod.load_epic(r_ep))
        return epics_found, True

    # epic_stream / cns_epics
    if rel_path_str:
        cand = _ensure_contained_path(repo_root / rel_path_str, repo_root, label="stream path")
        if (cns_config.resolve_epic_meta_dir(cand) / "EPIC.md").is_file():
            epics_found.append(epic_mod.load_epic(cand))
        elif kind == "cns_epics" and cand.is_dir():
            for ep_dir in streams._discover_epic_dirs(
                cand,
                max_depth=int(raw_stream.get("max_depth", 4)),
                prune_nested_projects=False,
            ):
                r_ep = _ensure_contained_path(ep_dir, repo_root, label="stream epic path")
                if r_ep not in seen:
                    seen.add(r_ep)
                    epics_found.append(epic_mod.load_epic(r_ep))
    return epics_found, True


def _mutable_stream_config_paths(
    *,
    ctx: "_RepoContext",
    repo_root: Path,
) -> tuple[Path, list[Path]]:
    shared_cfg_file, local_streams_file = cns_config.resolve_streams_target_files(
        base_config_path=ctx.config_path,
        repo_root=repo_root,
    )
    shared_resolved = _ensure_contained_path(shared_cfg_file, repo_root, label="stream config")
    candidates = [shared_cfg_file, local_streams_file, cns_config.local_streams_path(shared_cfg_file)]
    dedup_candidates: list[Path] = []
    seen_c: set[Path] = set()
    for c in candidates:
        rc = _ensure_contained_path(c, repo_root, label="stream config")
        if rc not in seen_c:
            seen_c.add(rc)
            dedup_candidates.append(rc)
    return shared_resolved, dedup_candidates


def _is_stream_in_mutable_configs(
    stream_id: str,
    *,
    ctx: "_RepoContext",
    repo_root: Path,
) -> bool:
    _shared_resolved, dedup_candidates = _mutable_stream_config_paths(ctx=ctx, repo_root=repo_root)
    for cfg_path in dedup_candidates:
        if not cfg_path.is_file():
            continue
        data = _load_yaml_mapping_for_write(cfg_path, repo_root, label="stream config")
        raw_list = data.get("streams")
        if not isinstance(raw_list, list):
            continue
        if any(isinstance(entry, dict) and str(entry.get("id") or "").strip() == stream_id for entry in raw_list):
            return True
    return False


def _remove_stream_from_configs(
    stream_id: str,
    *,
    ctx: "_RepoContext",
    repo_root: Path,
) -> bool:
    shared_resolved, dedup_candidates = _mutable_stream_config_paths(ctx=ctx, repo_root=repo_root)
    removed_any = False
    for cfg_path in dedup_candidates:
        if not cfg_path.is_file():
            continue
        data = _load_yaml_mapping_for_write(cfg_path, repo_root, label="stream config")
        raw_list = data.get("streams")
        if not isinstance(raw_list, list):
            continue
        filtered = [
            entry for entry in raw_list
            if not (isinstance(entry, dict) and str(entry.get("id") or "").strip() == stream_id)
        ]
        if len(filtered) != len(raw_list):
            is_priv_file = cfg_path != shared_resolved
            pin_before = cns_privacy.verify_repo_privacy_pin(repo_root) if not is_priv_file else {}
            data["streams"] = filtered
            _write_yaml_mapping_atomic(
                cfg_path,
                data,
                repo_root,
                mode=0o600 if is_priv_file else None,
            )
            if not is_priv_file and pin_before.get("pinned") and pin_before.get("valid"):
                cns_privacy.pin_repo_privacy_posture(
                    repo_root,
                    str(pin_before.get("repo_posture") or "private_may_publish"),
                    by="dashboard_human",
                    update_config=False,
                )
            removed_any = True
    return removed_any


def _delete_custom_stream(
    ctx: "_RepoContext",
    body: dict[str, Any],
    *,
    epic_mod: Any,
) -> dict[str, Any]:
    stream_id = str(body.get("stream_id") or "").strip()
    if not stream_id:
        raise StreamCrudError("stream_id is required.", status=400, code="missing_stream_id")
    if not _STREAM_ID_SHAPE_RE.fullmatch(stream_id):
        raise StreamCrudError(f"Invalid stream_id {stream_id!r}.", status=400, code="invalid_stream_id")

    if stream_id in cns_config.BUILTIN_STREAM_IDS:
        raise StreamCrudError(
            f"Built-in stream {stream_id!r} cannot be deleted; hide it in Columns instead.",
            status=403,
            code="builtin_stream_protected",
        )

    repo_root = ctx.repo_root.resolve()
    with ctx.stream_mutation_lock:
        streams.clear_caches()
        ctx.invalidate_cache()
        snap_before = ctx.get_snapshot(force=True, lite=True)
        scfg = cns_config.load_streams_config(
            base_config_path=ctx.config_path,
            extra_config_path=ctx.extra_streams_path,
            repo_root=repo_root,
        )
        raw_by_id = {
            str(s.get("id") or "").strip(): s
            for s in (scfg.get("streams") or [])
            if isinstance(s, dict) and s.get("id")
        }
        snap_by_id = {
            str(s.get("id") or "").strip(): s
            for s in (snap_before.get("streams") or [])
            if isinstance(s, dict) and s.get("id")
        }

        stream_rec = snap_by_id.get(stream_id)
        raw_stream = raw_by_id.get(stream_id)
        if stream_rec is None and raw_stream is None:
            raise StreamCrudError(f"Unknown stream {stream_id!r}.", status=404, code="stream_not_found")

        is_deletable = (
            bool(stream_rec.get("deletable"))
            if stream_rec is not None
            else (bool((raw_stream or {}).get("custom")) and stream_id not in cns_config.BUILTIN_STREAM_IDS)
        )
        if not is_deletable:
            raise StreamCrudError(
                f"Stream {stream_id!r} is protected and cannot be deleted; hide it instead.",
                status=403,
                code="builtin_stream_protected",
            )

        if body.get("confirm") is not True:
            raise StreamCrudError(
                "Stream deletion requires explicit confirmation (`confirm: true`).",
                status=400,
                code="confirmation_required",
            )

        src_entry = raw_stream or stream_rec or {}
        src_epics, is_epic_backed = _resolve_stream_epics_for_delete(src_entry, repo_root, epic_mod)

        # Phase A: sequentially inspect source epics (single lock at a time, never nested)
        source_cards: list[tuple[Any, Any, str, bool]] = []
        if is_epic_backed:
            for src_ep in src_epics:
                with epic_mod.epic_lock(src_ep):
                    cards, card_errs = epic_mod.load_cards(src_ep)
                    if card_errs:
                        raise StreamCrudError(
                            f"Cannot inspect source epic {src_ep.name}: {'; '.join(card_errs)}",
                            status=400,
                            code="card_parse_error",
                        )
                    reserved_src = cns_control._reserved_card_ids_unlocked(repo_root, src_ep.name)
                    for cid, card in cards.items():
                        if card.error:
                            raise StreamCrudError(
                                f"Card {cid} in {src_ep.name} has parse error: {card.error}",
                                status=400,
                                code="card_parse_error",
                            )
                        _ensure_contained_path(card.path, repo_root, label=f"card {cid}")
                        raw_text = card.path.read_text(encoding="utf-8")
                        source_cards.append((src_ep, card, raw_text, cid in reserved_src))
            card_count = len(source_cards)
        else:
            card_count = int((stream_rec or {}).get("item_count") or 0)

        card_action = str(body.get("card_action") or "").strip()

        if card_count == 0:
            if card_action and card_action not in ("archive_config_only", "reassign"):
                raise StreamCrudError(
                    f"Unsupported card_action {card_action!r}.",
                    status=400,
                    code="invalid_card_action",
                )
            removed_cfg = _remove_stream_from_configs(stream_id, ctx=ctx, repo_root=repo_root)
            if not removed_cfg:
                raise StreamCrudError(
                    f"Stream {stream_id!r} is not defined in mutable repository stream configs.",
                    status=403,
                    code="external_stream_protected",
                )
            if card_action == "archive_config_only" or not is_epic_backed:
                files_preserved = True
                removed_paths: list[str] = []
            else:
                files_preserved, removed_paths = _remove_empty_stream_scaffold(src_epics, repo_root, stream_id)
            streams.clear_caches()
            ctx.invalidate_cache()
            clear_streams_settings_cache(repo_root=repo_root)
            fresh = ctx.get_snapshot(force=True, lite=True)
            return {
                "ok": True,
                "deleted_stream_id": stream_id,
                "card_count": 0,
                "files_preserved": files_preserved,
                "removed_paths": removed_paths,
                "snapshot_hash": str((fresh.get("meta") or {}).get("snapshot_hash") or ""),
                "snapshot": fresh,
            }

        # Non-empty stream (card_count > 0)
        if card_action not in ("reassign", "archive_config_only"):
            raise StreamCrudError(
                f"Stream {stream_id!r} contains {card_count} card(s); specify card_action='reassign' or 'archive_config_only'.",
                status=400,
                code="card_action_required",
                extra={"card_count": card_count},
            )

        if card_action == "archive_config_only":
            removed_cfg = _remove_stream_from_configs(stream_id, ctx=ctx, repo_root=repo_root)
            if not removed_cfg:
                raise StreamCrudError(
                    f"Stream {stream_id!r} is not defined in mutable repository stream configs.",
                    status=403,
                    code="external_stream_protected",
                )
            streams.clear_caches()
            ctx.invalidate_cache()
            clear_streams_settings_cache(repo_root=repo_root)
            fresh = ctx.get_snapshot(force=True, lite=True)
            return {
                "ok": True,
                "deleted_stream_id": stream_id,
                "card_count": card_count,
                "files_preserved": True,
                "snapshot_hash": str((fresh.get("meta") or {}).get("snapshot_hash") or ""),
                "snapshot": fresh,
            }

        # card_action == "reassign"
        if not is_epic_backed:
            raise StreamCrudError(
                f"Stream {stream_id!r} is not an EOS-epic-backed stream and cannot reassign cards.",
                status=400,
                code="reassign_unsupported_stream_kind",
            )

        target_stream_id = str(body.get("target_stream_id") or "").strip()
        if not target_stream_id:
            raise StreamCrudError(
                "target_stream_id is required when card_action='reassign'.",
                status=400,
                code="missing_target_stream_id",
            )
        if target_stream_id == stream_id:
            raise StreamCrudError(
                "target_stream_id must be different from stream_id.",
                status=400,
                code="invalid_target_stream_id",
            )
        target_stream_rec = snap_by_id.get(target_stream_id)
        if target_stream_rec is None:
            raise StreamCrudError(
                f"Target stream {target_stream_id!r} not found.",
                status=404,
                code="target_stream_not_found",
            )
        if str(target_stream_rec.get("kind") or "") not in _EPIC_BACKED_STREAM_KINDS:
            raise StreamCrudError(
                f"Target stream {target_stream_id!r} is not an EOS-epic-backed stream.",
                status=400,
                code="invalid_target_stream",
            )

        target_epic_id_req = str(body.get("target_epic_id") or "").strip()
        candidate_epics = [
            e for e in (snap_before.get("epics") or [])
            if str(e.get("stream_id") or "") == target_stream_id
        ]
        if target_epic_id_req:
            target_ep_rec = next((e for e in candidate_epics if e.get("id") == target_epic_id_req), None)
        else:
            # Prefer active/newest non-complete epic, else newest epic in target stream
            def _target_sort_key(e: dict[str, Any]) -> tuple[int, int, str]:
                h = str(e.get("health") or "")
                active_rank = 1 if h != "complete" else 0
                return (active_rank, int(e.get("epic_num") or 0), str(e.get("updated_at") or ""))

            candidate_epics.sort(key=_target_sort_key, reverse=True)
            target_ep_rec = candidate_epics[0] if candidate_epics else None

        if target_ep_rec is None or not target_ep_rec.get("path"):
            raise StreamCrudError(
                f"Target stream {target_stream_id!r} has no writable target epic.",
                status=400,
                code="target_epic_unavailable",
            )

        target_ep_path = _ensure_contained_path(Path(str(target_ep_rec["path"])), repo_root, label="target epic")
        src_epic_roots = {Path(se.root).resolve() for se in src_epics}
        if target_ep_path in src_epic_roots:
            raise StreamCrudError(
                "Target epic cannot belong to the stream being deleted.",
                status=400,
                code="invalid_target_stream",
            )
        target_meta = cns_config.resolve_epic_meta_dir(target_ep_path)
        if not (target_meta / "work").is_dir():
            raise StreamCrudError(
                f"Target epic {target_ep_rec.get('id')} has no writable {target_meta.name}/work directory.",
                status=400,
                code="target_epic_unavailable",
            )
        target_ep = epic_mod.load_epic(target_ep_path)

        # Enforce 409 if any source card is actively in_progress or claimed/reserved
        for src_ep, card, _raw_text, is_reserved in source_cards:
            if (
                card.status == "in_progress"
                or epic_mod.is_card_claimed(card)
                or bool(card.opt("claimed_by"))
                or is_reserved
            ):
                holder = epic_mod.claimed_by(card) or card.opt("claimed_by") or "active worker"
                raise StreamCrudError(
                    f"Cannot reassign cards from stream {stream_id!r}: card {card.id} is actively in_progress or claimed by {holder}.",
                    status=409,
                    code="stream_has_active_cards",
                    extra={"card_id": card.id, "claimed_by": holder},
                )

        # Fail closed BEFORE any disk mutation if stream is not owned by mutable repo configs
        if not _is_stream_in_mutable_configs(stream_id, ctx=ctx, repo_root=repo_root):
            raise StreamCrudError(
                f"Stream {stream_id!r} is defined outside mutable repository stream configs and cannot be deleted via API.",
                status=403,
                code="external_stream_protected",
            )

        # Phase B: single epic_lock on target_ep (never nested with source locks)
        _ensure_contained_path(target_ep.work, repo_root, label="target epic work dir")
        moved_cards: list[dict[str, Any]] = []
        with epic_mod.epic_lock(target_ep):
            target_cards, _t_errs = epic_mod.load_cards(target_ep)
            reserved_target = cns_control._reserved_card_ids_unlocked(repo_root, target_ep.name)
            used_ids: set[str] = set(target_cards.keys()) | reserved_target
            eff_stages = (
                epic_mod._effective_stages(repo_root)
                if hasattr(epic_mod, "_effective_stages")
                else epic_mod.STAGES
            )

            id_map_by_epic: dict[tuple[str, str], str] = {}
            local_id_map: dict[str, str] = {}
            ambiguous_short: set[str] = set()
            planned: list[tuple[Any, Any, str, str]] = []

            for src_ep, card, raw_text, _res in source_cards:
                if card.id not in used_ids:
                    new_id = card.id
                else:
                    prefix = (card.stage or card.id.split("-", 1)[0] or "S1").strip().upper()
                    if prefix not in eff_stages:
                        prefix = "S1"
                    pat = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
                    max_num = 0
                    for uid_cand in used_ids:
                        m = pat.match(uid_cand)
                        if m:
                            max_num = max(max_num, int(m.group(1)))
                    num = max_num + 1
                    while f"{prefix}-{num:02d}" in used_ids:
                        num += 1
                    new_id = f"{prefix}-{num:02d}"
                used_ids.add(new_id)
                id_map_by_epic[(src_ep.name, card.id)] = new_id
                if card.id in local_id_map:
                    ambiguous_short.add(card.id)
                else:
                    local_id_map[card.id] = new_id
                planned.append((src_ep, card, raw_text, new_id))

            clean_local_map = {k: v for k, v in local_id_map.items() if k not in ambiguous_short}
            stamp = epic_mod.now_et()
            for src_ep, card, raw_text, new_id in planned:
                rewritten = _rewrite_reassigned_card_text(
                    raw_text,
                    old_id=card.id,
                    new_id=new_id,
                    src_epic_id=src_ep.name,
                    target_epic_id=target_ep.name,
                    src_stream_id=stream_id,
                    id_map_by_epic=id_map_by_epic,
                    local_id_map=clean_local_map,
                    stamp=stamp,
                    epic_mod=epic_mod,
                )
                dst_path = target_ep.work / f"{new_id}.md"
                resolved_dst = _ensure_contained_path(dst_path, repo_root, label=f"target card {new_id}")
                atomic_write_text(resolved_dst, rewritten, encoding="utf-8")
                moved_cards.append({
                    "old_id": card.id,
                    "new_id": new_id,
                    "source_epic_id": src_ep.name,
                    "target_epic_id": target_ep.name,
                    "renamed": new_id != card.id,
                    "path": streams._rel_display(resolved_dst, repo_root),
                })

            epic_mod.render_epic(target_ep)
            try:
                epic_mod.stamp_state_checkpoint(target_ep, stamp)
            except Exception:  # noqa: BLE001
                pass

        # Phase C: sequentially remove moved card files from source epic(s) and update config
        for src_ep in src_epics:
            moved_ids = sorted(m["old_id"] for m in moved_cards if m["source_epic_id"] == src_ep.name)
            if not moved_ids:
                continue
            with epic_mod.epic_lock(src_ep):
                for old_cid in moved_ids:
                    src_card_path = src_ep.work / f"{old_cid}.md"
                    if src_card_path.is_file():
                        resolved_src_card = _ensure_contained_path(src_card_path, repo_root, label=f"source card {old_cid}")
                        resolved_src_card.unlink()

        removed_cfg = _remove_stream_from_configs(stream_id, ctx=ctx, repo_root=repo_root)
        if not removed_cfg:
            raise StreamCrudError(
                f"Stream {stream_id!r} is defined outside mutable repository stream configs and cannot be deleted via API.",
                status=403,
                code="external_stream_protected",
            )
        files_preserved, removed_paths = _remove_empty_stream_scaffold(
            src_epics,
            repo_root,
            stream_id,
            after_reassign=True,
        )

        streams.clear_caches()
        ctx.invalidate_cache()
        clear_streams_settings_cache(repo_root=repo_root)
        fresh = ctx.get_snapshot(force=True, lite=True)
        return {
            "ok": True,
            "deleted_stream_id": stream_id,
            "target_stream_id": target_stream_id,
            "target_epic_id": target_ep.name,
            "moved_cards": moved_cards,
            "files_preserved": files_preserved,
            "removed_paths": removed_paths,
            "snapshot_hash": str((fresh.get("meta") or {}).get("snapshot_hash") or ""),
            "snapshot": fresh,
        }


def _resolve_stream_storage_rel_path(
    repo_root: Path,
    stream_id: str,
    *,
    is_priv: bool,
    shared_rel: str,
    default_local_rel: str,
    base_config_path: Path | None = None,
) -> str:
    if not is_priv:
        return shared_rel
    for lf in cns_config._iter_local_stream_files(repo_root=repo_root, base_config_path=base_config_path):
        if not lf.is_file() or lf.is_symlink():
            continue
        doc = cns_config._read_yaml_mapping_no_symlink(lf)
        in_streams = any(
            isinstance(s, dict) and str(s.get("id") or "").strip() == stream_id
            for s in (doc.get("streams") or [])
        )
        in_ss = isinstance(doc.get("stream_settings"), dict) and stream_id in doc["stream_settings"]
        if in_streams or in_ss:
            try:
                return lf.resolve().relative_to(repo_root.resolve()).as_posix()
            except ValueError:
                return lf.as_posix()
    return default_local_rel


def _read_master_skeptic_lock_state(repo_root: Path) -> dict[str, Any]:
    if cns_orchestrator is None:
        return {
            "scope": "delivery_epics",
            "global_auto_on_done": False,
            "upstream_locked": False,
            "lock_even_for_human": False,
            "locked_keys": [],
        }
    try:
        pol = cns_orchestrator.effective_policy(repo_root)
    except Exception:
        return {
            "scope": "delivery_epics",
            "global_auto_on_done": False,
            "upstream_locked": False,
            "lock_even_for_human": False,
            "locked_keys": [],
        }
    sk_cfg = dict(pol.get("skeptic") or {})
    upstream_locked_set = set(pol.get("upstream_locked_true") or ())
    locked_keys = [
        k for k in ("skeptic.auto_on_done", "skeptic.require_different_model_family") if k in upstream_locked_set
    ]
    global_auto = bool(sk_cfg.get("auto_on_done", False)) or bool(sk_cfg.get("require_different_model_family", False))
    scope = str(sk_cfg.get("scope") or "delivery_epics").strip().lower()
    if scope not in ("delivery_epics", "all", "code_cards"):
        scope = "delivery_epics"
    return {
        "scope": scope,
        "global_auto_on_done": global_auto,
        "upstream_locked": bool(locked_keys),
        "lock_even_for_human": bool(sk_cfg.get("lock_even_for_human", False)),
        "locked_keys": locked_keys,
    }


_STREAMS_SETTINGS_CACHE_LOCK = threading.Lock()
_STREAMS_SETTINGS_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_MAX_STREAMS_SETTINGS_CACHE_ENTRIES = 128

_PARENT_REPO_CONFIG_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("cns", "cns_repo_config.yaml"),
    ("eos", "cns_repo_config.yaml"),
    ("eos", "eos_repo_config.yaml"),
    ("framework", "cns_repo_config.yaml"),
)
_MAX_PARENT_REPO_CHAIN_DEPTH = 8
_MAX_PARENT_REPO_HINTS_PER_CTX = 64


def clear_streams_settings_cache(*, repo_root: Path | None = None) -> None:
    """Clear cached ``_collect_streams_settings_payload`` entries (optionally scoped to one repo)."""
    if repo_root is None:
        with _STREAMS_SETTINGS_CACHE_LOCK:
            _STREAMS_SETTINGS_CACHE.clear()
        return
    target_root = str(repo_root.resolve())
    with _STREAMS_SETTINGS_CACHE_LOCK:
        stale_keys = [k for k in _STREAMS_SETTINGS_CACHE if k and k[0] == target_root]
        for k in stale_keys:
            _STREAMS_SETTINGS_CACHE.pop(k, None)


def _path_lstat_sig(path: Path | None) -> tuple[Any, ...]:
    if path is None:
        return ("none",)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return (str(path), "missing")
    except OSError as exc:
        return (str(path), "error", type(exc).__name__)
    return (str(path), st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode)


def _is_contained_non_symlink_config(base_root: Path, cfg_path: Path) -> bool:
    """Return True only when ``cfg_path`` and every parent up to ``base_root`` are non-symlink and contained."""
    try:
        base_res = base_root.resolve()
        if cfg_path.is_symlink():
            return False
        cur = cfg_path.parent
        while cur != base_res:
            if cur == cur.parent:
                return False
            if cur.is_symlink():
                return False
            cur = cur.parent
        resolved = cfg_path.resolve()
        return resolved.is_relative_to(base_res) and resolved.is_file()
    except OSError:
        return False


def _read_parent_repo_hint_cached(
    base_root: Path,
    cfg_path: Path,
    lstat_sig: tuple[Any, ...],
    *,
    hint_store: dict[tuple[str, tuple[Any, ...]], str | None] | None = None,
) -> str | None:
    """Return ``orchestrator.parent_repo`` from ``cfg_path`` using a per-repo ``lstat``-keyed hint map (stat-only on hit)."""
    cache_key = (str(cfg_path), lstat_sig)
    if hint_store is not None and cache_key in hint_store:
        return hint_store[cache_key]
    parent_raw: str | None = None
    if _is_contained_non_symlink_config(base_root, cfg_path):
        try:
            doc = cns_config._read_yaml_mapping_no_symlink(cfg_path)
            orch = doc.get("orchestrator") if isinstance(doc, dict) else None
            if isinstance(orch, dict):
                raw_val = str(orch.get("parent_repo") or "").strip()
                if raw_val:
                    parent_raw = raw_val
        except Exception:  # noqa: BLE001
            parent_raw = None
    if hint_store is not None:
        if len(hint_store) >= _MAX_PARENT_REPO_HINTS_PER_CTX:
            hint_store.pop(next(iter(hint_store)), None)
        hint_store[cache_key] = parent_raw
    return parent_raw


def _parent_repo_configs_lstat_sig(
    repo_root: Path,
    initial_cfg_paths: Sequence[Path],
    *,
    hint_store: dict[tuple[str, tuple[Any, ...]], str | None] | None = None,
) -> tuple[Any, ...]:
    """Build containment-safe, symlink-safe ``lstat`` signature for external ``orchestrator.parent_repo`` configs."""
    sigs: list[tuple[Any, ...]] = []
    cur_root_res = repo_root.resolve()
    visited_roots: set[Path] = {cur_root_res}
    pending_parents: list[tuple[Path, str]] = []
    for cfg_p in initial_cfg_paths:
        try:
            if not cfg_p.resolve().is_relative_to(cur_root_res):
                continue
        except OSError:
            continue
        p_sig = _path_lstat_sig(cfg_p)
        if len(p_sig) >= 5 and stat.S_ISREG(p_sig[4]):
            hint = _read_parent_repo_hint_cached(cur_root_res, cfg_p, p_sig, hint_store=hint_store)
            if hint:
                pending_parents.append((cur_root_res, hint))
                break

    depth = 0
    while pending_parents and depth < _MAX_PARENT_REPO_CHAIN_DEPTH:
        owner_root, raw_parent = pending_parents.pop(0)
        depth += 1
        try:
            cand_dir = Path(raw_parent).expanduser()
            resolved_parent = (
                cand_dir.resolve()
                if cand_dir.is_absolute()
                else (owner_root / cand_dir).resolve()
            )
        except OSError:
            sigs.append(("parent_error", raw_parent))
            continue
        if resolved_parent in visited_roots:
            sigs.append(("parent_cycle", str(resolved_parent)))
            continue
        visited_roots.add(resolved_parent)
        next_hint: str | None = None
        for rel_parts in _PARENT_REPO_CONFIG_CANDIDATES:
            cand_cfg = resolved_parent.joinpath(*rel_parts)
            # Detect symlinked intermediate dirs or config file without following symlinks.
            unsafe = False
            cur_chk = resolved_parent
            for part in rel_parts:
                cur_chk = cur_chk / part
                try:
                    if cur_chk.is_symlink():
                        unsafe = True
                        break
                except OSError:
                    unsafe = True
                    break
            c_sig = _path_lstat_sig(cand_cfg)
            if unsafe:
                sigs.append(("unsafe_symlink", str(cand_cfg), c_sig))
                continue
            sigs.append(c_sig)
            if (
                next_hint is None
                and len(c_sig) >= 5
                and stat.S_ISREG(c_sig[4])
            ):
                hint = _read_parent_repo_hint_cached(
                    resolved_parent,
                    cand_cfg,
                    c_sig,
                    hint_store=hint_store,
                )
                if hint:
                    next_hint = hint
        if next_hint:
            pending_parents.append((resolved_parent, next_hint))
    return tuple(sigs)


def _streams_settings_snap_cache_sig(ctx: "_RepoContext", eff_viewer: Any) -> tuple[Any, ...] | None:
    viewer_cache_key = ctx._snapshot_viewer_cache_key(True, eff_viewer)
    now = time.monotonic()
    with ctx.lock:
        entry = ctx.cache.get(viewer_cache_key)
        if (
            entry is not None
            and entry.get("snapshot") is not None
            and (now - entry.get("ts", 0.0)) < ctx.cache_ttl_seconds
        ):
            return (
                viewer_cache_key,
                str(entry.get("etag") or ""),
                entry.get("ts"),
            )
    return None


def _streams_settings_lstat_sigs(
    ctx: "_RepoContext",
    repo_root: Path,
    shared_cfg: Path,
    local_cfg: Path,
) -> tuple[tuple[Any, ...], tuple[Any, ...], tuple[Any, ...], tuple[Any, ...]]:
    cfg_paths: list[Path] = []
    seen_cfg: set[str] = set()
    for cand in (
        shared_cfg,
        ctx.config_path,
        ctx.extra_streams_path,
        cns_config.resolve_repo_config_file(repo_root),
        cns_config.config_path(),
    ):
        if cand is None:
            continue
        key_s = str(cand)
        if key_s not in seen_cfg:
            seen_cfg.add(key_s)
            cfg_paths.append(cand)
    config_lstat_sig = tuple(_path_lstat_sig(p) for p in cfg_paths)
    with ctx.lock:
        hint_store = getattr(ctx, "_parent_repo_cfg_hints", None)
        if hint_store is None:
            hint_store = {}
            setattr(ctx, "_parent_repo_cfg_hints", hint_store)
        parent_config_lstat_sig = _parent_repo_configs_lstat_sig(
            repo_root,
            cfg_paths,
            hint_store=hint_store,
        )

    local_paths: list[Path] = []
    seen_loc: set[str] = set()
    for cand in (
        local_cfg,
        *cns_config._iter_local_stream_files(repo_root=repo_root, base_config_path=ctx.config_path),
    ):
        key_s = str(cand)
        if key_s not in seen_loc:
            seen_loc.add(key_s)
            local_paths.append(cand)
    local_streams_lstat_sig = tuple(_path_lstat_sig(p) for p in local_paths)

    try:
        mp_path = cns_config.master_policy_path()
        master_policy_lstat_sig = _path_lstat_sig(mp_path)
    except Exception as exc:  # noqa: BLE001
        master_policy_lstat_sig = ("master_policy", "error", type(exc).__name__)

    return config_lstat_sig, local_streams_lstat_sig, master_policy_lstat_sig, parent_config_lstat_sig


def _collect_streams_settings_payload(ctx: "_RepoContext", *, viewer: Any = None) -> dict[str, Any]:
    repo_root = ctx.repo_root.resolve()
    eff_viewer, _eff_bin_excl = ctx._resolve_eff_viewer(viewer)
    eff_excl_lp = bool(eff_viewer.is_static_export or not eff_viewer.can_see("local_private"))
    viewer_key = (
        tuple(sorted(str(s) for s in (eff_viewer.visible or ()))),
        bool(eff_viewer.is_static_export),
        eff_excl_lp,
        str(getattr(eff_viewer, "viewer_clearance_hash", "")),
    )
    shared_cfg, local_cfg = cns_config.resolve_streams_target_files(
        base_config_path=ctx.config_path,
        repo_root=repo_root,
    )
    (
        config_lstat_sig,
        local_streams_lstat_sig,
        master_policy_lstat_sig,
        parent_config_lstat_sig,
    ) = _streams_settings_lstat_sigs(
        ctx,
        repo_root,
        shared_cfg,
        local_cfg,
    )
    snap_cache_sig = _streams_settings_snap_cache_sig(ctx, eff_viewer)
    if snap_cache_sig is not None:
        viewer_cache_key: tuple[Any, ...] = (
            str(repo_root),
            viewer_key,
            config_lstat_sig,
            local_streams_lstat_sig,
            master_policy_lstat_sig,
            parent_config_lstat_sig,
            snap_cache_sig,
        )
        with _STREAMS_SETTINGS_CACHE_LOCK:
            cached_payload = _STREAMS_SETTINGS_CACHE.get(viewer_cache_key)
        if cached_payload is not None:
            return copy.deepcopy(cached_payload)

    snap = ctx.get_snapshot(force=False, lite=True, viewer=eff_viewer)
    snap_streams = [s for s in (snap.get("streams") or []) if isinstance(s, dict) and s.get("id")]
    snap_by_id = {str(s["id"]).strip(): s for s in snap_streams}
    scfg = cns_config.load_streams_config(
        base_config_path=ctx.config_path,
        extra_config_path=ctx.extra_streams_path,
        repo_root=repo_root,
    )
    raw_by_id = {
        str(s.get("id") or "").strip(): s
        for s in (scfg.get("streams") or [])
        if isinstance(s, dict) and s.get("id")
    }
    all_settings = cns_config.load_all_stream_settings(
        repo_root=repo_root,
        base_config_path=ctx.config_path,
        extra_config_path=ctx.extra_streams_path,
    )
    try:
        shared_rel = shared_cfg.resolve().relative_to(repo_root).as_posix()
    except ValueError:
        shared_rel = "cns/cns_repo_config.yaml"
    default_local_rel = ".eos-local/cns_local_streams.yaml"

    lock_info = _read_master_skeptic_lock_state(repo_root)
    scope = lock_info["scope"]
    global_auto = lock_info["global_auto_on_done"]
    upstream_locked = lock_info["upstream_locked"]
    lock_even_for_human = lock_info["lock_even_for_human"]

    ordered_ids: list[str] = []
    seen_sids: set[str] = set()
    for s in snap_streams:
        sid = str(s.get("id") or "").strip()
        if sid and sid not in seen_sids:
            seen_sids.add(sid)
            ordered_ids.append(sid)
    for sid in all_settings:
        if sid and sid not in seen_sids:
            seen_sids.add(sid)
            ordered_ids.append(sid)

    streams_out: list[dict[str, Any]] = []
    for sid in ordered_ids:
        snap_rec = snap_by_id.get(sid) or {}
        raw_rec = raw_by_id.get(sid) or {}
        sdata = all_settings.get(sid) or cns_config.resolve_stream_settings(
            raw_rec or snap_rec or sid,
            repo_root=repo_root,
            base_config_path=ctx.config_path,
            extra_config_path=ctx.extra_streams_path,
        )
        raw_s_scope = str(
            raw_rec.get("scope_id") or snap_rec.get("scope_id") or sdata.get("scope_id") or ""
        ).strip()
        raw_s_vis = (
            raw_rec.get("visibility")
            if raw_rec.get("visibility") is not None
            else (
                snap_rec.get("visibility")
                if snap_rec.get("visibility") is not None
                else sdata.get("visibility")
            )
        )
        is_priv = bool(
            _meta_flag_truthy(sdata.get("private", snap_rec.get("private", False)))
            or _meta_flag_truthy(raw_rec.get("private", False))
            or sdata.get("source_scope") == "local_private"
            or str(raw_s_vis or "").strip().lower() in ("private", "local_private")
        )
        stream_scope = _effective_stream_entry_scope(
            {
                "visibility": raw_s_vis,
                "scope_id": raw_s_scope,
                "private": is_priv,
            }
        )
        if not _viewer_can_see_scope(eff_viewer, stream_scope):
            continue
        if eff_excl_lp and is_priv:
            continue
        stream_kind = str(sdata.get("stream_kind") or snap_rec.get("stream_kind") or "delivery_epic").strip().lower()
        raw_kind = str(raw_rec.get("kind") or snap_rec.get("kind") or "").strip().lower()
        is_inbox = (sid.lower() == "inbox" or raw_kind == "triage_inbox")
        if sid in cns_config.BUILTIN_STREAM_IDS or is_inbox or sid == "bugs":
            origin = "built_in"
        elif bool(raw_rec.get("custom") or snap_rec.get("custom")):
            origin = "custom"
        elif bool(raw_rec.get("module") or snap_rec.get("module")) or str(raw_rec.get("source") or "").lower() == "module":
            origin = "module"
        else:
            origin = "configured"
        locked_by_master = bool(upstream_locked and global_auto and (scope == "all" or stream_kind == "delivery_epic"))
        storage_path = _resolve_stream_storage_rel_path(
            repo_root,
            sid,
            is_priv=is_priv,
            shared_rel=shared_rel,
            default_local_rel=default_local_rel,
            base_config_path=ctx.config_path,
        )
        streams_out.append({
            "id": sid,
            "title": str(snap_rec.get("title") or raw_rec.get("title") or sid.title()),
            "color": str(snap_rec.get("color") or raw_rec.get("color") or "#64748b"),
            "description": str(snap_rec.get("description") or raw_rec.get("description") or ""),
            "kind": raw_kind or stream_kind,
            "stream_kind": stream_kind,
            "origin": origin,
            "deletable": bool(snap_rec.get("deletable", bool(raw_rec.get("custom") and sid not in cns_config.BUILTIN_STREAM_IDS))),
            "private": is_priv,
            "source_scope": str(sdata.get("source_scope") or ("local_private" if is_priv else "tracked")),
            "storage_path": storage_path,
            "card_id_prefix": sdata.get("card_id_prefix"),
            "skeptic_policy": str(sdata.get("skeptic_policy") or "inherit"),
            "human_fast_trash": bool(sdata.get("human_fast_trash", False)),
            "auto_dispatch": False if is_inbox else bool(sdata.get("auto_dispatch", True)),
            "auto_dispatch_locked": is_inbox,
            "locked_by_master_policy": locked_by_master,
            "lock_even_for_human": lock_even_for_human,
            "path": str(raw_rec.get("path") or snap_rec.get("path") or ""),
        })

    payload = {
        "ok": True,
        "exclude_private": eff_excl_lp,
        "skeptic_scope": scope,
        "global_auto_on_done": global_auto,
        "upstream_locked": upstream_locked,
        "lock_even_for_human": lock_even_for_human,
        "streams": streams_out,
    }
    post_snap_cache_sig = _streams_settings_snap_cache_sig(ctx, eff_viewer)
    if post_snap_cache_sig is not None:
        post_viewer_cache_key: tuple[Any, ...] = (
            str(repo_root),
            viewer_key,
            config_lstat_sig,
            local_streams_lstat_sig,
            master_policy_lstat_sig,
            parent_config_lstat_sig,
            post_snap_cache_sig,
        )
        with _STREAMS_SETTINGS_CACHE_LOCK:
            if len(_STREAMS_SETTINGS_CACHE) >= _MAX_STREAMS_SETTINGS_CACHE_ENTRIES:
                oldest_key = next(iter(_STREAMS_SETTINGS_CACHE))
                _STREAMS_SETTINGS_CACHE.pop(oldest_key, None)
            _STREAMS_SETTINGS_CACHE[post_viewer_cache_key] = copy.deepcopy(payload)
    return payload


def _save_streams_settings_request(ctx: "_RepoContext", body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    stream_id = str(body.get("stream_id") or body.get("id") or "").strip()
    if not stream_id:
        return 400, {"ok": False, "error": "missing_stream_id", "message": "stream_id is required."}

    allowed_keys = ("card_id_prefix", "skeptic_policy", "skeptic", "human_fast_trash", "auto_dispatch")
    if isinstance(body.get("updates"), dict):
        updates = {k: v for k, v in body["updates"].items() if k in allowed_keys}
    else:
        updates = {k: body[k] for k in allowed_keys if k in body}
    if not updates:
        return 400, {"ok": False, "error": "missing_updates", "message": "At least one stream setting update is required."}

    repo_root = ctx.repo_root.resolve()
    with ctx.stream_mutation_lock:
        streams.clear_caches()
        ctx.invalidate_cache()
        snap_before = ctx.get_snapshot(force=True, lite=True)
        snap_by_id = {
            str(s.get("id") or "").strip(): s
            for s in (snap_before.get("streams") or [])
            if isinstance(s, dict) and s.get("id")
        }
        all_settings = cns_config.load_all_stream_settings(
            repo_root=repo_root,
            base_config_path=ctx.config_path,
            extra_config_path=ctx.extra_streams_path,
        )
        known_ids = set(snap_by_id.keys()) | set(all_settings.keys()) | set(cns_config.BUILTIN_STREAM_IDS) | {"bugs"}
        if stream_id not in known_ids:
            return 404, {"ok": False, "error": "stream_not_found", "message": f"Unknown stream {stream_id!r}."}

        existing_meta = all_settings.get(stream_id) or snap_by_id.get(stream_id) or {}
        is_priv = bool(
            _meta_flag_truthy(existing_meta.get("private", False))
            or existing_meta.get("source_scope") == "local_private"
            or stream_id.lower() == "inbox"
        )
        if ctx.exclude_private and is_priv:
            return 403, {
                "ok": False,
                "error": "forbidden_path",
                "message": "Private stream settings are disabled when exclude_private is active.",
            }

        lock_info = _read_master_skeptic_lock_state(repo_root)
        stream_kind = str(existing_meta.get("stream_kind") or ("standing_stream" if stream_id in cns_config.BUILTIN_STREAM_IDS and stream_id != "epics" else "delivery_epic")).strip().lower()
        locked_by_master = bool(
            lock_info["upstream_locked"]
            and lock_info["global_auto_on_done"]
            and (lock_info["scope"] == "all" or stream_kind == "delivery_epic")
        )
        raw_sk = updates.get("skeptic_policy", updates.get("skeptic"))
        if locked_by_master and raw_sk is not None and str(raw_sk).strip().lower() in ("skip", "skip_non_code"):
            return 403, {
                "ok": False,
                "error": "locked_by_master_policy",
                "code": "locked_by_master_policy",
                "message": f"Quality Check policy for stream {stream_id!r} is locked by Master Policy.",
            }

        pin_before = cns_privacy.verify_repo_privacy_pin(repo_root) if not is_priv else {}
        try:
            updated = cns_config.save_stream_settings(
                repo_root,
                stream_id,
                updates,
                base_config_path=ctx.config_path,
                extra_config_path=ctx.extra_streams_path,
                is_private=is_priv,
            )
        except (ValueError, cns_config.SwarmCNSConfigError) as exc:
            return 400, {"ok": False, "error": "invalid_stream_settings", "message": str(exc)}
        except cns_privacy.PrivacyPolicyError as exc:
            return 400, {"ok": False, "error": exc.decision or "privacy_policy_error", "message": str(exc)}

        if updated.get("source_scope") == "tracked" and pin_before.get("pinned") and pin_before.get("valid"):
            cns_privacy.pin_repo_privacy_posture(
                repo_root,
                str(pin_before.get("repo_posture") or "private_may_publish"),
                by="dashboard_human",
                update_config=False,
            )

        streams.clear_caches()
        ctx.invalidate_cache()
        clear_streams_settings_cache(repo_root=repo_root)
        fresh_snap = ctx.get_snapshot(force=True, lite=True)
        return 200, {
            "ok": True,
            "stream_id": stream_id,
            "settings": updated,
            "streams_settings": _collect_streams_settings_payload(ctx),
            "snapshot": fresh_snap,
        }


def _update_card_status_request(
    ctx: "_RepoContext",
    body: dict[str, Any],
    *,
    epic_mod: Any,
    card_forbidden_fn: Any = None,
    path_private_fn: Any = None,
) -> tuple[int, dict[str, Any]]:
    epic_id = str(body.get("epic_id") or body.get("epic") or "").strip()
    card_id = str(body.get("card_id") or body.get("card") or "").strip()
    if not epic_id or not card_id:
        return 400, {"ok": False, "error": "missing_card_ref", "message": "epic_id and card_id are required."}
    if (
        any(ch in card_id for ch in ("/", "\\", "..", "\x00"))
        or not cns_config.is_safe_existing_card_id(card_id, require_on_disk=False)
    ):
        return 400, {"ok": False, "error": "invalid_card_id", "message": f"Invalid card_id {card_id!r}."}

    if callable(card_forbidden_fn):
        priv_reason = card_forbidden_fn(ctx, epic_id, card_id)
        if priv_reason:
            return 403, {"ok": False, "error": "forbidden_path", "message": priv_reason}

    snap = ctx.get_snapshot(force=False, lite=True)
    try:
        ep = cns_control._resolve_epic(ctx.repo_root, epic_id, epic_mod, snapshot=snap)
    except cns_control.ControlError as exc:
        return exc.status, {"ok": False, "error": exc.code, "message": str(exc), **exc.extra}

    if ctx.exclude_private and (
        cns_privacy.is_epic_in_private_stream(ctx.repo_root, ep.root)
        or (callable(path_private_fn) and path_private_fn(ctx, ep.root.resolve()))
    ):
        return 403, {"ok": False, "error": "forbidden_path", "message": "Access to private stream card refused."}

    target_status = str(body.get("status") or "done").strip().lower()
    valid_statuses = tuple(getattr(epic_mod, "STATUSES", ("todo", "in_progress", "blocked", "done", "deferred", "dropped", "moved")))
    if target_status not in valid_statuses:
        return 400, {
            "ok": False,
            "error": "invalid_status",
            "message": f"Invalid status {target_status!r}; expected one of {', '.join(valid_statuses)}.",
        }

    cpath = ep.work / f"{card_id}.md"
    if (
        ep.work.is_symlink()
        or cpath.is_symlink()
        or not cns_config.is_safe_existing_card_id(card_id, work_dir=ep.work, require_on_disk=False)
    ):
        return 400, {"ok": False, "error": "invalid_card_id", "message": f"Unsafe card_id {card_id!r}."}
    if not cns_config.is_safe_existing_card_id(card_id, work_dir=ep.work, require_on_disk=True):
        return 404, {"ok": False, "error": "card_not_found", "message": f"Card {card_id!r} not found in {ep.name}."}
    card_obj = epic_mod.parse_card(cpath)
    if card_obj.error:
        return 400, {"ok": False, "error": "invalid_card", "message": f"{cpath.name}: {card_obj.error}"}
    if epic_mod.is_card_claimed(card_obj):
        holder = epic_mod.claimed_by(card_obj) or card_obj.opt("agent") or "active agent"
        return 409, {
            "ok": False,
            "error": "card_claimed_by_agent",
            "code": "card_claimed_by_agent",
            "message": f"Card {card_id} is currently claimed by {holder}.",
            "claimed_by": holder,
        }

    raw_override = bool(body.get("override_skeptic"))
    has_confirm_key = "confirm_override" in body
    confirm_override = body.get("confirm_override") is True
    if raw_override and has_confirm_key and not confirm_override:
        return 400, {
            "ok": False,
            "error": "override_confirmation_required",
            "code": "override_confirmation_required",
            "message": "confirm_override must be true to override Quality Check.",
        }
    do_override = bool(raw_override or confirm_override)
    override_reason = str(body.get("override_reason") or "").strip()
    if do_override and not override_reason:
        return 400, {
            "ok": False,
            "error": "override_reason_required",
            "code": "deny_override_missing_reason",
            "message": "A non-empty override_reason is required to override Quality Check.",
        }

    _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "actor"))
    note = str(body.get("note") or body.get("reason") or f"Marked {target_status} from EOS Dashboard").strip()

    try:
        epic_mod.set_status(
            ep,
            card_id,
            target_status,
            note,
            override_skeptic=do_override,
            override_reason=override_reason if do_override else None,
            override_by=actor_handle or "human",
            actor_kind="human",
        )
    except epic_mod.SkepticQaError as exc:
        if cns_orchestrator is not None:
            try:
                eff_sk = cns_orchestrator.effective_skeptic_policy(ctx.repo_root, epic=ep, card=card_obj)
            except Exception:
                eff_sk = _read_master_skeptic_lock_state(ctx.repo_root)
        else:
            eff_sk = _read_master_skeptic_lock_state(ctx.repo_root)
        lock_even = bool(eff_sk.get("lock_even_for_human", False))
        upstream_locked = bool(eff_sk.get("upstream_locked", False))
        reasons = [
            str(d.get("message") or d.get("code") or "").strip()
            for d in (exc.defects or [])
            if str(d.get("message") or d.get("code") or "").strip()
        ]
        ctx.invalidate_cache()
        return 409, {
            "ok": False,
            "error": "skeptic_qa_blocked",
            "code": "skeptic_qa_blocked",
            "message": reasons[0] if len(reasons) == 1 else ("; ".join(reasons) or str(exc)),
            "epic_id": ep.name,
            "card_id": card_id,
            "defects": list(exc.defects or []),
            "reasons": reasons,
            "can_human_override": not lock_even,
            "locked_by_master_policy": lock_even,
            "upstream_locked": upstream_locked,
            "locked_keys": list(eff_sk.get("locked_keys") or []),
            "snapshot": ctx.get_snapshot(force=True, lite=True),
        }
    except epic_mod.CnsError as exc:
        return 400, {"ok": False, "error": "card_status_error", "message": str(exc)}

    ctx.invalidate_cache()
    fresh_snap = ctx.get_snapshot(force=True, lite=True)
    return 200, {
        "ok": True,
        "epic_id": ep.name,
        "card_id": card_id,
        "status": target_status,
        "override_applied": do_override,
        "snapshot": fresh_snap,
    }


class _RepoContext:
    """Isolated per-repository runtime state, cache, CSRF token, and helpers."""

    def __init__(
        self,
        *,
        repo_id: str,
        raw_repo_id: str,
        repo_name: str,
        repo_root: Path,
        config_path: Path | None,
        extra_streams_path: Path | None,
        exclude_private: bool,
        requested_writable: bool,
        forced_readonly: bool,
        trust_status: str,
        trust_warnings: list[str],
        csrf_token: str,
        cache_ttl_seconds: float,
        epic_mod: Any,
        is_multi_repo: bool,
        viewer: Any = None,
    ) -> None:
        self.repo_id = repo_id
        self.raw_repo_id = raw_repo_id
        self.repo_name = repo_name
        self.repo_root = repo_root
        self.config_path = config_path
        self.extra_streams_path = extra_streams_path
        self.viewer = streams._resolve_viewer_context(
            viewer=viewer,
            exclude_private=True if exclude_private else None,
            default_exclude_private=bool(exclude_private),
        )
        self.exclude_private = bool(self.viewer.is_static_export or self.viewer.visible.issubset({"public"}))
        self.requested_writable = bool(requested_writable)
        self.forced_readonly = bool(forced_readonly)
        self.writable = bool(requested_writable and not forced_readonly)
        self.trust_status = trust_status
        self.trust_warnings = list(trust_warnings)
        self.csrf_token = csrf_token
        self.cache_ttl_seconds = cache_ttl_seconds
        self.epic_mod = epic_mod
        self.is_multi_repo = is_multi_repo
        self.lock = threading.Lock()
        self.build_lock = threading.Lock()
        self._notice_lock = threading.Lock()
        self._notice_entry: dict[str, Any] | None = None
        self.stream_mutation_lock = threading.Lock()
        self._sig_memo_lock = threading.Lock()
        self._sig_memo: dict[str, tuple[float, str]] = {}
        self._rules_sig_memo: tuple[float, str] | None = None
        self._worktrees_sig_memo: dict[str, tuple[float, str]] = {}
        self._skip_disk_load_all = False
        self._skip_disk_load_keys: set[tuple[str, str]] = set()
        self._disk_cache_generation: int = 0
        self._disk_cache_fresh_keys: set[tuple[str, str]] = set()
        self._disk_cache_invalidated_at_ns: int = 0
        self._endpoint_cache_lock = threading.Lock()
        self._endpoint_cache: dict[tuple[str, str, tuple[Any, ...]], dict[str, Any]] = {}
        self._board_cache_lock = threading.Lock()
        self._board_cache: dict[tuple[str, str, str, str], tuple[bytes, str]] = {}
        self._bg_refresh_lock = threading.Lock()
        self._bg_refresh_inflight: set[tuple[str, str]] = set()
        self._disk_cache_enabled = os.environ.get("CNS_DASHBOARD_DISK_CACHE", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
        self.cache: dict[tuple[str, str], dict[str, Any]] = {}
        self._html_cache: dict[tuple[tuple[str, str], bool, str], tuple[bytes, bytes | None]] = {}
        try:
            _scfg = cns_config.load_streams_config(
                base_config_path=config_path,
                extra_config_path=extra_streams_path,
                repo_root=repo_root,
            )
            self.board_seed_file = (_scfg.get("board") or {}).get("seed_file")
        except Exception:  # noqa: BLE001
            self.board_seed_file = None

    _NOTICE_TTL_SECONDS = 300.0
    _REPO_SIG_MEMO_SECONDS = 0.75
    _ENDPOINT_SIG_MEMO_SECONDS = 0.75
    _DISK_CACHE_REL = Path(".cns-local") / "dashboard_snapshot_cache.json"
    _DISK_CACHE_SCHEMA_VERSION = 1
    _DISK_CACHE_MAX_BYTES = 64 * 1024 * 1024
    _DISK_CACHE_MAX_ENTRIES = 8
    _SIG_SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", "site", "dist", "build", "target"})
    _SIG_SKIP_LOCAL_NAMES = frozenset({
        "dashboard_snapshot_cache.json",
        "dashboard_snapshot_cache.json.tmp",
        "dashboard_snapshot_cache.json.lock",
    })
    _SIG_SHARED_LOCAL_FILES = frozenset({
        "cns_repo_config.yaml",
        "eos_repo_config.yaml",
        "cns_local_streams.yaml",
        "eos_local_streams.yaml",
        "privacy_policy.yaml",
        "device_profile.json",
        "worktree_lineage.json",
        "verify_receipts.jsonl",
        "acceptance_pins.json",
        "decision_ledger.json",
        "rollback_fence.json",
        "autopilot_freeze.json",
        "canary_state.json",
        "trust_cooloff.json",
        "kill_switch.json",
        "guard_freeze.json",
        "followons_archive.jsonl",
        "otlp_ingest.jsonl",
        "usage_ledger.json",
        "finops_rollup.json",
        "ingest_state.json",
        "pricing.json",
        "storage_scopes_default.json",
    })
    _SIG_SQLITE_DB_NAMES = ("state.sqlite", "leases.sqlite", "board.sqlite")
    _SIG_SQLITE_SUFFIXES = ("", "-wal", "-shm")

    def _compute_repo_snapshot_sig(
        self,
        *,
        viewer: Any = None,
        bypass_memo: bool = False,
    ) -> str | None:
        """Compute a fast viewer-isolated ``stat()``/mtime SHA-256 signature over repo state."""
        eff_viewer, _eff_excl = self._resolve_eff_viewer(viewer)
        v_hash = str(eff_viewer.viewer_clearance_hash)
        can_local_priv = bool(
            not eff_viewer.is_static_export and eff_viewer.can_see("local_private")
        )
        memo_ttl = (
            0.0
            if (bypass_memo or self.cache_ttl_seconds <= 0.0)
            else min(self._REPO_SIG_MEMO_SECONDS, self.cache_ttl_seconds)
        )
        now = time.monotonic()
        if memo_ttl > 0.0:
            with self._sig_memo_lock:
                memo = self._sig_memo.get(v_hash)
                if memo is not None and (now - memo[0]) < memo_ttl:
                    return memo[1]
        try:
            root = self.repo_root.expanduser().resolve()
            if not root.is_dir():
                return None
            parts: list[str] = [
                f"v:{v_hash}",
                f"lp:{int(can_local_priv)}",
                f"fr:{int(bool(self.forced_readonly))}",
            ]
            seen_dirs: set[tuple[int, int]] = set()

            def _record_path_lstat(label: str, path: Path) -> None:
                try:
                    st = os.lstat(str(path))
                    if stat.S_ISLNK(st.st_mode):
                        try:
                            tgt = os.readlink(str(path))
                        except OSError:
                            tgt = "?"
                        parts.append(f"L|{label}|{st.st_mtime_ns}|{st.st_ino}|{tgt}")
                    else:
                        parts.append(f"F|{label}|{st.st_mtime_ns}|{st.st_size}|{st.st_ino}")
                except FileNotFoundError:
                    parts.append(f"M|{label}")
                except OSError:
                    parts.append(f"E|{label}")

            def _scan_tree(base: Path, label_prefix: str, *, max_depth: int, skip_local_cache: bool = False, only_shared_local: bool = False) -> None:
                stack: list[tuple[Path, str, int]] = [(base, label_prefix, 0)]
                while stack:
                    cur, pref, depth = stack.pop()
                    if depth > max_depth:
                        continue
                    try:
                        dst = os.lstat(str(cur))
                    except OSError:
                        continue
                    if stat.S_ISLNK(dst.st_mode) or not stat.S_ISDIR(dst.st_mode):
                        continue
                    dkey = (dst.st_dev, dst.st_ino)
                    if dkey in seen_dirs:
                        continue
                    seen_dirs.add(dkey)
                    if not (skip_local_cache and depth == 0) and cur.name not in ("_cns", "_eos"):
                        parts.append(f"D|{pref}|{dst.st_mtime_ns}|{dst.st_ino}")
                    try:
                        with os.scandir(str(cur)) as it:
                            entries = sorted(it, key=lambda e: e.name)
                    except OSError:
                        parts.append(f"ED|{pref}")
                        continue
                    for ent in entries:
                        name = ent.name
                        if name in self._SIG_SKIP_DIRS:
                            continue
                        if name.endswith(".lock") or ".tmp." in name:
                            continue
                        if skip_local_cache:
                            if name in self._SIG_SKIP_LOCAL_NAMES or name.startswith("dashboard_snapshot_cache.json."):
                                continue
                        rel = f"{pref}/{name}" if pref else name
                        if only_shared_local and depth == 0:
                            if (
                                name not in ("board", "chains")
                                and name not in self._SIG_SHARED_LOCAL_FILES
                                and not name.startswith("storage_scopes_")
                            ):
                                continue
                        try:
                            st = ent.stat(follow_symlinks=False)
                        except OSError:
                            parts.append(f"EE|{rel}")
                            continue
                        if stat.S_ISLNK(st.st_mode):
                            try:
                                tgt = os.readlink(ent.path)
                            except OSError:
                                tgt = "?"
                            parts.append(f"L|{rel}|{st.st_mtime_ns}|{st.st_ino}|{tgt}")
                        elif stat.S_ISDIR(st.st_mode):
                            if depth < max_depth:
                                stack.append((Path(ent.path), rel, depth + 1))
                            else:
                                parts.append(f"D|{rel}|{st.st_mtime_ns}|{st.st_ino}")
                        elif stat.S_ISREG(st.st_mode):
                            parts.append(f"F|{rel}|{st.st_mtime_ns}|{st.st_size}|{st.st_ino}")

            if self.config_path is not None:
                _record_path_lstat("cfg", Path(self.config_path))
            if self.extra_streams_path is not None:
                _record_path_lstat("extra_streams", Path(self.extra_streams_path))
            if self.board_seed_file:
                seed_p = Path(self.board_seed_file)
                _record_path_lstat("board_seed", seed_p if seed_p.is_absolute() else (root / seed_p))

            # User-global pricing overrides (metadata only; zero contents read).
            if cns_finops is not None and hasattr(cns_finops, "global_pricing_path"):
                try:
                    _gp_path = Path(cns_finops.global_pricing_path())
                    _record_path_lstat(f"global_pricing:{_gp_path}", _gp_path)
                except OSError:
                    parts.append("E|global_pricing")
            else:
                for _gp_cand in (
                    Path.home() / ".cns" / "pricing.json",
                    Path.home() / ".eos" / "pricing.json",
                ):
                    _record_path_lstat(f"global_pricing:{_gp_cand.parent.name}", _gp_cand)

            # Global master policy signatures (metadata only; invalidates all viewers on policy change).
            if hasattr(streams, "_global_master_policy_sigs"):
                try:
                    for _mp_item in streams._global_master_policy_sigs():
                        parts.append(f"MP|{_mp_item!r}")
                except Exception:  # noqa: BLE001
                    parts.append("E|master_policy")

            for cfg_dir in ("cns", "eos"):
                cp = root / cfg_dir
                if cp.exists() or os.path.islink(str(cp)):
                    _scan_tree(cp, cfg_dir, max_depth=1)

            for ldir in (".cns-local", ".eos-local"):
                lp = root / ldir
                if lp.exists() or os.path.islink(str(lp)):
                    _scan_tree(
                        lp,
                        ldir,
                        max_depth=3,
                        skip_local_cache=True,
                        only_shared_local=not can_local_priv,
                    )

            try:
                bdir = cns_board.board_dir(root)
                bdir_res = bdir.resolve()
                if bdir_res != (root / ".cns-local" / "board").resolve() and bdir_res != (root / ".eos-local" / "board").resolve():
                    if bdir.exists() or os.path.islink(str(bdir)):
                        _scan_tree(bdir, "board_dir", max_depth=3, skip_local_cache=True)
            except Exception:  # noqa: BLE001
                parts.append("E|board_dir")

            scan_roots: list[tuple[Path, str]] = [
                (root / "specs", "specs"),
                (root / "epics", "epics"),
                (root / "streams", "streams"),
            ]
            if can_local_priv:
                scan_roots.append((root / "private", "private"))
                scan_roots.append((root / "internal" / "private", "internal/private"))

            allowed_external_roots: list[Path] = []
            try:
                repo_cfg = cns_config.load_repo_config(self.config_path, repo_root=root)
                storage_cfg = repo_cfg.get("storage") if isinstance(repo_cfg, Mapping) else None
                if isinstance(storage_cfg, Mapping):
                    mount_specs: list[tuple[str, str, Mapping[str, Any]]] = []
                    default_backend_val = str(
                        storage_cfg.get("default_backend") or storage_cfg.get("backend") or ""
                    ).strip()
                    if default_backend_val in ("companion_git", "sqlite_local"):
                        raw_def_mount = storage_cfg.get("default_mount")
                        def_spec = raw_def_mount if isinstance(raw_def_mount, Mapping) else storage_cfg
                        mount_specs.append(("default", default_backend_val, def_spec))
                    raw_mounts = storage_cfg.get("mounts")
                    if isinstance(raw_mounts, Mapping):
                        for mid, mspec in sorted(raw_mounts.items()):
                            if isinstance(mspec, Mapping):
                                backend_val = str(mspec.get("backend") or "companion_git").strip()
                                mount_specs.append((str(mid), backend_val, mspec))
                    elif isinstance(raw_mounts, (list, tuple)):
                        for mspec in raw_mounts:
                            if isinstance(mspec, Mapping):
                                mid = str(mspec.get("mount_id") or mspec.get("id") or "").strip()
                                if mid:
                                    backend_val = str(mspec.get("backend") or "companion_git").strip()
                                    mount_specs.append((mid, backend_val, mspec))
                    for mid, backend_val, mspec in mount_specs:
                        raw_mscope = str(mspec.get("default_scope") or "").strip()
                        if not raw_mscope and mid == "default":
                            raw_mscope = str(storage_cfg.get("default_scope") or "").strip()
                        eff_mscope = raw_mscope or ("public" if backend_val == "git_plain" else "repo_private")
                        if not _viewer_can_see_scope(eff_viewer, eff_mscope):
                            continue
                        if backend_val in ("companion_git", "git_plain"):
                            raw_mpath = mspec.get("path")
                            if not (isinstance(raw_mpath, str) and raw_mpath.strip()):
                                raw_mpath = mspec.get("root")
                            if isinstance(raw_mpath, str) and raw_mpath.strip():
                                mp_obj = Path(raw_mpath.strip()).expanduser()
                                mp_cand = mp_obj if mp_obj.is_absolute() else (root / mp_obj)
                                try:
                                    mp_res = mp_cand.resolve()
                                except OSError:
                                    continue
                                allowed_external_roots.append(mp_res)
                                scan_roots.append((mp_res, f"mount:{mid}"))
                        elif backend_val == "sqlite_local":
                            if bool(mspec.get("in_memory", False)):
                                continue
                            raw_db_dir = mspec.get("db_dir")
                            if raw_db_dir is None:
                                raw_db_dir = mspec.get("path")
                            if isinstance(raw_db_dir, str) and raw_db_dir.strip():
                                if raw_db_dir.strip() == ":memory:":
                                    continue
                                db_obj = Path(raw_db_dir.strip()).expanduser()
                                db_dir = db_obj if db_obj.is_absolute() else (root / db_obj)
                            else:
                                db_dir = root / ".cns-local" / "mounts" / mid
                            for db_name in self._SIG_SQLITE_DB_NAMES:
                                for db_sfx in self._SIG_SQLITE_SUFFIXES:
                                    _record_path_lstat(f"sqlite:{mid}/{db_name}{db_sfx}", db_dir / f"{db_name}{db_sfx}")
                scfg = cns_config.load_streams_config(
                    base_config_path=self.config_path,
                    extra_config_path=self.extra_streams_path,
                    repo_root=root,
                )
                raw_entries = list(scfg.get("streams") or [])
                if can_local_priv:
                    raw_entries.extend(cns_privacy.list_private_streams(root))
                for entry in raw_entries:
                    if not isinstance(entry, dict):
                        continue
                    if not _viewer_can_see_scope(eff_viewer, _effective_stream_entry_scope(entry)):
                        continue
                    for pval in list(entry.get("paths") or []) + ([entry["path"]] if entry.get("path") else []) + ([entry["epic_dir"]] if entry.get("epic_dir") else []):
                        ps = str(pval or "").strip()
                        if not ps:
                            continue
                        pobj = Path(ps)
                        cand = pobj if pobj.is_absolute() else (root / pobj)
                        try:
                            cand_res = cand.resolve()
                            if not cand_res.is_relative_to(root) and not any(
                                cand_res.is_relative_to(ext_r) for ext_r in allowed_external_roots
                            ):
                                continue
                        except OSError:
                            continue
                        scan_roots.append((cand_res, f"stream:{ps}"))
            except Exception:  # noqa: BLE001 — fail closed on config read failure
                return None

            for sp, slabel in scan_roots:
                if sp.exists() or os.path.islink(str(sp)):
                    _scan_tree(sp, slabel, max_depth=6)

            digest = hashlib.sha256("\n".join(parts).encode("utf-8", errors="replace")).hexdigest()[:32]
        except Exception:  # noqa: BLE001 — fail closed: never serve stale snapshot on sig error
            return None
        if self.cache_ttl_seconds > 0.0:
            with self._sig_memo_lock:
                self._sig_memo[v_hash] = (time.monotonic(), digest)
        return digest

    def _disk_cache_allowed(self, eff_viewer: Any) -> bool:
        return bool(
            self._disk_cache_enabled
            and not self.forced_readonly
            and not getattr(eff_viewer, "is_static_export", False)
        )

    def _disk_cache_path(self) -> Path | None:
        try:
            root_res = self.repo_root.expanduser().resolve()
            if not root_res.is_dir():
                return None
            ldir = self.repo_root / ".cns-local"
            if os.path.islink(str(ldir)):
                return None
            if ldir.exists() and not ldir.is_dir():
                return None
            target = ldir / "dashboard_snapshot_cache.json"
            if os.path.islink(str(target)):
                return None
            if ldir.exists() and not ldir.resolve().is_relative_to(root_res):
                return None
            if not target.resolve().is_relative_to(root_res):
                return None
            return target
        except OSError:
            return None

    def _load_disk_snapshot_cache(
        self,
        *,
        eff_viewer: Any,
        lite: bool,
        cur_sig: str | None,
    ) -> dict[str, Any] | None:
        if not cur_sig or not self._disk_cache_allowed(eff_viewer):
            return None
        cache_path = self._disk_cache_path()
        if cache_path is None:
            return None
        try:
            st = os.lstat(str(cache_path))
        except OSError:
            return None
        if not stat.S_ISREG(st.st_mode) or (st.st_mode & 0o077) != 0:
            return None
        if st.st_size <= 0 or st.st_size > self._DISK_CACHE_MAX_BYTES:
            return None
        try:
            import cns_storage as _cs_cache
            root_res = self.repo_root.expanduser().resolve()
            gp = _cs_cache.StoreRegistry.for_repo(root_res, config={}).get_provider(_cs_cache.DEFAULT_MOUNT)
            raw_bytes, truncated = gp.read_local_path_bounded(
                self._DISK_CACHE_REL,
                viewer=_cs_cache.ViewerContext.local_cli(),
                max_bytes=self._DISK_CACHE_MAX_BYTES,
            )
            if truncated or not raw_bytes:
                return None
            doc = json.loads(raw_bytes.decode("utf-8"))
        except Exception:  # noqa: BLE001 — fail closed on corrupt/symlink/confined cache read
            return None
        if not isinstance(doc, dict):
            return None
        if doc.get("schema_version") != self._DISK_CACHE_SCHEMA_VERSION:
            return None
        if str(doc.get("cns_version") or "") != CNS_VERSION:
            return None
        if str(doc.get("repo_id") or "") != self.repo_id:
            return None
        entries = doc.get("entries")
        if not isinstance(entries, dict):
            return None
        v_hash = str(eff_viewer.viewer_clearance_hash)
        mode_key = "lite" if lite else "full"
        entry_key = f"{v_hash}:{mode_key}"
        ent = entries.get(entry_key)
        if not isinstance(ent, dict):
            return None
        if str(ent.get("viewer_clearance_hash") or "") != v_hash:
            return None
        if ent.get("visible_scopes") != sorted(eff_viewer.visible):
            return None
        if str(ent.get("repo_sig") or "") != cur_sig:
            return None
        if str(ent.get("cns_version") or "") != CNS_VERSION:
            return None
        if ent.get("lite") is not bool(lite):
            return None
        if str(ent.get("repo_id") or "") != self.repo_id:
            return None
        if ent.get("untrusted_forced_readonly") is not bool(self.forced_readonly):
            return None
        with self.lock:
            min_saved_ns = self._disk_cache_invalidated_at_ns
        if min_saved_ns > 0:
            ent_saved_ns = int(ent.get("saved_at_ns") or 0)
            if ent_saved_ns < min_saved_ns:
                return None
        snap = ent.get("snapshot")
        etag = ent.get("etag")
        if not isinstance(snap, dict) or not isinstance(etag, str) or not etag:
            return None
        try:
            json_bytes = json.dumps(snap, ensure_ascii=False).encode("utf-8")
        except Exception:  # noqa: BLE001
            return None
        now = time.monotonic()
        return {
            "ts": now,
            "sig_checked_ts": now,
            "repo_sig": cur_sig,
            "snapshot": snap,
            "json_bytes": json_bytes,
            "etag": etag,
            "viewer_clearance_hash": v_hash,
            "warm_start": True,
        }

    def _save_disk_snapshot_cache(
        self,
        *,
        eff_viewer: Any,
        lite: bool,
        cur_sig: str | None,
        entry: dict[str, Any],
    ) -> None:
        if not cur_sig or not self._disk_cache_allowed(eff_viewer):
            return
        cache_path = self._disk_cache_path()
        if cache_path is None:
            return
        try:
            ldir = cache_path.parent
            if not ldir.exists():
                ldir.mkdir(mode=0o700, parents=False, exist_ok=True)
            if os.path.islink(str(ldir)) or not ldir.is_dir() or os.path.islink(str(cache_path)):
                return
            root_res = self.repo_root.expanduser().resolve()
            if not ldir.resolve().is_relative_to(root_res) or not cache_path.resolve().is_relative_to(root_res):
                return
            entries: dict[str, Any] = {}
            if cache_path.exists():
                try:
                    st = os.lstat(str(cache_path))
                    if stat.S_ISREG(st.st_mode) and (st.st_mode & 0o077) == 0 and st.st_size <= self._DISK_CACHE_MAX_BYTES:
                        import cns_storage as _cs_cache
                        gp = _cs_cache.StoreRegistry.for_repo(root_res, config={}).get_provider(_cs_cache.DEFAULT_MOUNT)
                        existing_bytes, trunc = gp.read_local_path_bounded(
                            self._DISK_CACHE_REL,
                            viewer=_cs_cache.ViewerContext.local_cli(),
                            max_bytes=self._DISK_CACHE_MAX_BYTES,
                        )
                        if not trunc and existing_bytes:
                            existing_doc = json.loads(existing_bytes.decode("utf-8"))
                            if (
                                isinstance(existing_doc, dict)
                                and existing_doc.get("schema_version") == self._DISK_CACHE_SCHEMA_VERSION
                                and str(existing_doc.get("cns_version") or "") == CNS_VERSION
                                and str(existing_doc.get("repo_id") or "") == self.repo_id
                                and isinstance(existing_doc.get("entries"), dict)
                            ):
                                entries = dict(existing_doc["entries"])
                                with self.lock:
                                    min_saved_ns = self._disk_cache_invalidated_at_ns
                                if min_saved_ns > 0:
                                    entries = {
                                        k: v
                                        for k, v in entries.items()
                                        if isinstance(v, dict) and int(v.get("saved_at_ns") or 0) >= min_saved_ns
                                    }
                except Exception:  # noqa: BLE001
                    entries = {}
            v_hash = str(eff_viewer.viewer_clearance_hash)
            mode_key = "lite" if lite else "full"
            entry_key = f"{v_hash}:{mode_key}"
            entries.pop(entry_key, None)
            while len(entries) >= self._DISK_CACHE_MAX_ENTRIES:
                entries.pop(next(iter(entries)), None)
            now_wall_ns = time.time_ns()
            entries[entry_key] = {
                "repo_id": self.repo_id,
                "cns_version": CNS_VERSION,
                "lite": bool(lite),
                "viewer_clearance_hash": v_hash,
                "visible_scopes": sorted(eff_viewer.visible),
                "untrusted_forced_readonly": bool(self.forced_readonly),
                "repo_sig": cur_sig,
                "etag": str(entry.get("etag") or ""),
                "saved_at": now_wall_ns / 1_000_000_000.0,
                "saved_at_ns": now_wall_ns,
                "snapshot": entry["snapshot"],
            }
            payload_bytes = json.dumps(
                {
                    "schema_version": self._DISK_CACHE_SCHEMA_VERSION,
                    "repo_id": self.repo_id,
                    "cns_version": CNS_VERSION,
                    "entries": entries,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            if len(payload_bytes) > self._DISK_CACHE_MAX_BYTES:
                return
            import cns_storage as _cs_cache
            _reg_w = _cs_cache.StoreRegistry.for_repo(root_res, config={})
            _gp_w = _reg_w.get_provider(_cs_cache.DEFAULT_MOUNT)
            _caps_w = _gp_w.capabilities()
            if len(payload_bytes) > int(_caps_w.max_artifact_bytes):
                return
            _ref_w = _cs_cache.ObjRef(
                backend=_caps_w.backend_id,
                mount=_gp_w.mount_id,
                logical_key=self._DISK_CACHE_REL.as_posix(),
            )
            _gp_w.write_cas(
                _ref_w,
                payload_bytes,
                expected_version=_cs_cache.UNCONDITIONAL,
                scope_id=_cs_cache.SCOPE_LOCAL_PRIVATE,
                mode=0o600,
            )
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).debug("Dashboard disk cache write skipped: %s", exc)

    def _compute_worktrees_sig(self, *, viewer: Any = None, bypass_memo: bool = False) -> str | None:
        base_sig = self._compute_repo_snapshot_sig(viewer=viewer, bypass_memo=bypass_memo)
        if base_sig is None:
            return None
        eff_viewer, _ = self._resolve_eff_viewer(viewer)
        v_hash = str(eff_viewer.viewer_clearance_hash)
        memo_ttl = (
            0.0
            if (bypass_memo or self.cache_ttl_seconds <= 0.0)
            else min(self._ENDPOINT_SIG_MEMO_SECONDS, self.cache_ttl_seconds)
        )
        now = time.monotonic()
        if memo_ttl > 0.0:
            with self._sig_memo_lock:
                memo = self._worktrees_sig_memo.get(v_hash)
                if memo is not None and (now - memo[0]) < memo_ttl:
                    return memo[1]
        parts: list[str] = [f"base:{base_sig}"]
        try:
            def _stat_git_file(label: str, path: Path) -> None:
                try:
                    st = os.lstat(str(path))
                    parts.append(f"g|{label}|{st.st_mtime_ns}|{st.st_size}|{st.st_ino}")
                except OSError:
                    parts.append(f"gm|{label}")

            def _scan_refs_heads(heads_dir: Path) -> None:
                stack: list[tuple[Path, str]] = [(heads_dir, "refs/heads")]
                seen: set[tuple[int, int]] = set()
                while stack:
                    cur, pref = stack.pop()
                    try:
                        dst = os.lstat(str(cur))
                    except OSError:
                        continue
                    if stat.S_ISLNK(dst.st_mode) or not stat.S_ISDIR(dst.st_mode):
                        continue
                    dkey = (dst.st_dev, dst.st_ino)
                    if dkey in seen:
                        continue
                    seen.add(dkey)
                    parts.append(f"gd|{pref}|{dst.st_mtime_ns}|{dst.st_ino}")
                    try:
                        with os.scandir(str(cur)) as it:
                            entries = sorted(it, key=lambda e: e.name)
                    except OSError:
                        parts.append(f"ge_err|{pref}")
                        continue
                    for ent in entries:
                        rel = f"{pref}/{ent.name}"
                        try:
                            est = ent.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISDIR(est.st_mode) and not stat.S_ISLNK(est.st_mode):
                            stack.append((Path(ent.path), rel))
                        else:
                            parts.append(f"ge|{rel}|{est.st_mtime_ns}|{est.st_size}|{est.st_ino}")

            dot_git = self.repo_root / ".git"
            git_dir: Path | None = None
            common_dir: Path | None = None
            if cns_worktree is not None and hasattr(cns_worktree, "resolve_git_common_dir"):
                try:
                    common_dir = cns_worktree.resolve_git_common_dir(self.repo_root)
                except Exception:  # noqa: BLE001
                    common_dir = None
            if dot_git.is_dir() and not os.path.islink(str(dot_git)):
                git_dir = dot_git
            elif dot_git.is_file() and not os.path.islink(str(dot_git)):
                _stat_git_file("dot_git", dot_git)
                try:
                    dg_txt = dot_git.read_text(encoding="utf-8", errors="replace").strip()
                    if dg_txt.startswith("gitdir:"):
                        gd_raw = Path(dg_txt[len("gitdir:"):].strip())
                        git_dir = gd_raw if gd_raw.is_absolute() else (self.repo_root / gd_raw)
                except OSError:
                    pass
            if common_dir is None:
                common_dir = git_dir
            if git_dir is not None and git_dir != common_dir:
                for wf in ("HEAD", "index", "gitdir", "locked"):
                    _stat_git_file(f"wt_self/{wf}", git_dir / wf)
            if common_dir is not None:
                for name in ("HEAD", "packed-refs", "index"):
                    _stat_git_file(name, common_dir / name)
                refs_heads = common_dir / "refs" / "heads"
                if refs_heads.is_dir() and not os.path.islink(str(refs_heads)):
                    _scan_refs_heads(refs_heads)
                wt_root = common_dir / "worktrees"
                if wt_root.is_dir() and not os.path.islink(str(wt_root)):
                    try:
                        dst = os.lstat(str(wt_root))
                        parts.append(f"gd|worktrees|{dst.st_mtime_ns}|{dst.st_ino}")
                        with os.scandir(str(wt_root)) as it:
                            for ent in sorted(it, key=lambda e: e.name):
                                try:
                                    est = ent.stat(follow_symlinks=False)
                                    parts.append(f"ge|worktrees/{ent.name}|{est.st_mtime_ns}|{est.st_size}|{est.st_ino}")
                                    if stat.S_ISDIR(est.st_mode) and not stat.S_ISLNK(est.st_mode):
                                        for wf in ("HEAD", "gitdir", "locked", "index", "commondir"):
                                            wfp = Path(ent.path) / wf
                                            try:
                                                wst = os.lstat(str(wfp))
                                                parts.append(f"gw|{ent.name}/{wf}|{wst.st_mtime_ns}|{wst.st_size}|{wst.st_ino}")
                                            except OSError:
                                                pass
                                except OSError:
                                    pass
                    except OSError:
                        parts.append("ge_err|worktrees")
            digest = hashlib.sha256("\n".join(parts).encode("utf-8", errors="replace")).hexdigest()[:32]
        except Exception:  # noqa: BLE001
            return None
        if self.cache_ttl_seconds > 0.0:
            with self._sig_memo_lock:
                self._worktrees_sig_memo[v_hash] = (time.monotonic(), digest)
        return digest

    def _compute_rules_check_sig(self, *, bypass_memo: bool = False) -> str | None:
        memo_ttl = (
            0.0
            if (bypass_memo or self.cache_ttl_seconds <= 0.0)
            else min(self._ENDPOINT_SIG_MEMO_SECONDS, self.cache_ttl_seconds)
        )
        now = time.monotonic()
        if memo_ttl > 0.0:
            with self._sig_memo_lock:
                if self._rules_sig_memo is not None and (now - self._rules_sig_memo[0]) < memo_ttl:
                    return self._rules_sig_memo[1]
        base_sig = self._compute_repo_snapshot_sig(bypass_memo=bypass_memo)
        if base_sig is None:
            return None
        parts: list[str] = [f"v:{CNS_VERSION}", f"base:{base_sig}"]
        try:
            root = self.repo_root.expanduser().resolve()
            single_targets = (
                "AGENTS.md",
                "CLAUDE.md",
                "GEMINI.md",
                ".cursorrules",
                ".clinerules",
                "opencode.md",
                ".github/copilot-instructions.md",
                ".gitignore",
                "cns_repo_config.yaml",
                "cns/epic.py",
                "eos/epic.py",
                "cns/cns_repo_config.yaml",
                "eos/cns_repo_config.yaml",
                "eos/eos_repo_config.yaml",
                ".cns-local/cns_repo_config.yaml",
                ".eos-local/cns_repo_config.yaml",
            )
            if self.config_path is not None:
                _cp_abs = Path(self.config_path)
                try:
                    st = os.lstat(str(_cp_abs))
                    parts.append(f"F|cfg_path|{st.st_mtime_ns}|{st.st_size}|{st.st_ino}")
                except FileNotFoundError:
                    parts.append("M|cfg_path")
                except OSError:
                    parts.append("E|cfg_path")
            for rel in single_targets:
                p = root / rel
                try:
                    st = os.lstat(str(p))
                    parts.append(f"F|{rel}|{st.st_mtime_ns}|{st.st_size}|{st.st_ino}")
                except FileNotFoundError:
                    parts.append(f"M|{rel}")
                except OSError:
                    parts.append(f"E|{rel}")

            # Match cns_rules_lint._discover_repo_rule_files() docs/000*.md coverage.
            docs_dir = root / "docs"
            if docs_dir.is_dir() and not os.path.islink(str(docs_dir)):
                try:
                    dst = os.lstat(str(docs_dir))
                    parts.append(f"D|docs|{dst.st_mtime_ns}|{dst.st_ino}")
                    with os.scandir(str(docs_dir)) as it:
                        for ent in sorted(it, key=lambda e: e.name):
                            if ent.name.startswith("000") and ent.name.endswith(".md"):
                                try:
                                    est = ent.stat(follow_symlinks=False)
                                    parts.append(f"DF|docs/{ent.name}|{est.st_mtime_ns}|{est.st_size}|{est.st_ino}")
                                except OSError:
                                    pass
                except OSError:
                    parts.append("DE|docs")
            else:
                parts.append("DM|docs")

            def _scan_rules_tree(base: Path, label: str) -> None:
                stack: list[tuple[Path, str]] = [(base, label)]
                seen: set[tuple[int, int]] = set()
                while stack:
                    cur, pref = stack.pop()
                    try:
                        dst = os.lstat(str(cur))
                    except OSError:
                        parts.append(f"DE|{pref}")
                        continue
                    if stat.S_ISLNK(dst.st_mode) or not stat.S_ISDIR(dst.st_mode):
                        continue
                    dkey = (dst.st_dev, dst.st_ino)
                    if dkey in seen:
                        continue
                    seen.add(dkey)
                    parts.append(f"D|{pref}|{dst.st_mtime_ns}|{dst.st_ino}")
                    try:
                        with os.scandir(str(cur)) as it:
                            entries = sorted(it, key=lambda e: e.name)
                    except OSError:
                        parts.append(f"DE|{pref}")
                        continue
                    for ent in entries:
                        rel_e = f"{pref}/{ent.name}"
                        try:
                            est = ent.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISDIR(est.st_mode) and not stat.S_ISLNK(est.st_mode):
                            stack.append((Path(ent.path), rel_e))
                        else:
                            parts.append(f"DF|{rel_e}|{est.st_mtime_ns}|{est.st_size}|{est.st_ino}")

            for drel in (".cursor/rules", ".roo/rules", ".claude/rules", ".gemini/config/rules", ".agents"):
                dp = root / drel
                if dp.is_dir() and not os.path.islink(str(dp)):
                    _scan_rules_tree(dp, drel)
                else:
                    parts.append(f"DM|{drel}")
            home = Path.home()
            for gp in (
                home / ".claude" / "CLAUDE.md",
                home / ".codex" / "AGENTS.md",
                home / ".gemini" / "GEMINI.md",
            ):
                try:
                    st = os.lstat(str(gp))
                    parts.append(f"G|{gp.name}|{st.st_mtime_ns}|{st.st_size}|{st.st_ino}")
                except OSError:
                    parts.append(f"GM|{gp.name}")
            for gdir in (home / ".gemini" / "config" / "rules", home / ".cursor" / "rules"):
                if gdir.is_dir() and not os.path.islink(str(gdir)):
                    _scan_rules_tree(gdir, f"G:{gdir.parent.name}/{gdir.name}")
                else:
                    parts.append(f"GDM|{gdir.parent.name}/{gdir.name}")
            digest = hashlib.sha256("\n".join(parts).encode("utf-8", errors="replace")).hexdigest()[:32]
        except Exception:  # noqa: BLE001
            return None
        if self.cache_ttl_seconds > 0.0:
            with self._sig_memo_lock:
                self._rules_sig_memo = (time.monotonic(), digest)
        return digest

    def get_or_compute_endpoint_cache(
        self,
        endpoint_name: str,
        params_key: tuple[Any, ...],
        *,
        viewer_hash: str,
        sig: str | None,
        compute_fn: Any,
        post_sig_fn: Any = None,
        max_entries: int = 32,
        bypass_cache: bool = False,
        max_age_seconds: float | None = None,
    ) -> tuple[bytes, str]:
        """Cache viewer-isolated secondary endpoint JSON payloads and strong ETags keyed by disk ``sig``."""
        cache_key = (str(endpoint_name), str(viewer_hash), params_key)
        can_store = (sig is not None or post_sig_fn is not None) and (self.cache_ttl_seconds > 0.0)
        use_cache = (not bypass_cache) and (sig is not None) and (self.cache_ttl_seconds > 0.0)
        if use_cache:
            now = time.monotonic()
            with self._endpoint_cache_lock:
                hit = self._endpoint_cache.get(cache_key)
                if hit is not None and hit.get("sig") == sig:
                    if max_age_seconds is None or (now - float(hit.get("ts", 0.0))) < max_age_seconds:
                        return hit["json_bytes"], hit["etag"]
        payload = compute_fn()
        raw_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        etag = f'"{hashlib.sha256(raw_bytes).hexdigest()[:16]}-{viewer_hash}"'
        store_sig = post_sig_fn() if post_sig_fn is not None else sig
        if can_store and store_sig is not None:
            with self._endpoint_cache_lock:
                self._endpoint_cache.pop(cache_key, None)
                while len(self._endpoint_cache) >= max_entries:
                    self._endpoint_cache.pop(next(iter(self._endpoint_cache)), None)
                self._endpoint_cache[cache_key] = {
                    "sig": store_sig,
                    "ts": time.monotonic(),
                    "json_bytes": raw_bytes,
                    "etag": etag,
                }
        return raw_bytes, etag

    def post_upgrade_notice_state(self) -> dict[str, Any]:
        """Return the post-upgrade notice without ever running the doctor scan inline.

        Cheap watermark comparison answers immediately when no upgrade is pending;
        otherwise the hygiene scan runs once in a daemon thread and the endpoint
        reports ``status: "pending"`` until it completes (never blocks a request).
        """
        import cns_doctor as _eos_doctor

        try:
            installed = _eos_doctor.detect_installed_eos_version(self.repo_root)
            seen = str(_eos_doctor.load_seen_version(self.repo_root).get("seen_version") or "").strip()
            has_runtime = (
                (self.repo_root / "cns" / "epic.py").is_file()
                or (self.repo_root / "eos" / "epic.py").is_file()
                or cns_config.get_repo_runtime_mode(self.repo_root) == "cli"
            )
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "notice": None, "error": f"{type(exc).__name__}: {exc}"}
        if not has_runtime or seen == installed:
            return {"status": "ready", "notice": None, "installed_version": installed}
        key = (installed, seen)
        now = time.monotonic()
        with self._notice_lock:
            entry = self._notice_entry
            fresh = (
                entry is not None
                and entry["key"] == key
                and (entry["done"] is False or (now - entry["ts"]) < self._NOTICE_TTL_SECONDS)
            )
            if not fresh:
                entry = {"key": key, "done": False, "notice": None, "error": None, "ts": now}
                self._notice_entry = entry
                threading.Thread(
                    target=self._compute_post_upgrade_notice,
                    args=(entry,),
                    name="eos-post-upgrade-notice",
                    daemon=True,
                ).start()
            if not entry["done"]:
                return {"status": "pending", "notice": None, "installed_version": installed}
            if entry["error"]:
                return {"status": "error", "notice": None, "error": entry["error"], "installed_version": installed}
            return {"status": "ready", "notice": entry["notice"], "installed_version": installed}

    def _compute_post_upgrade_notice(self, entry: dict[str, Any]) -> None:
        notice: Any = None
        error: str | None = None
        try:
            import cns_doctor as _eos_doctor

            notice = _eos_doctor.check_post_upgrade_notice(self.repo_root, auto_ack_if_clean=False)
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"
        with self._notice_lock:
            entry["notice"] = notice
            entry["error"] = error
            entry["ts"] = time.monotonic()
            entry["done"] = True

    def _resolve_eff_viewer(self, viewer: Any = None) -> tuple[Any, bool]:
        """Strictly intersect an optional per-request viewer with ``self.viewer`` (never widens)."""
        if viewer is None:
            return self.viewer, bool(self.exclude_private)
        eff_viewer = streams._resolve_viewer_context(
            viewer=self.viewer,
            requested_scopes=viewer.visible,
            is_static_export=bool(getattr(viewer, "is_static_export", False)),
            multi_user=bool(getattr(viewer, "multi_user", False)),
        )
        eff_excl = bool(
            eff_viewer.is_static_export
            or not (eff_viewer.can_see("local_private") and eff_viewer.can_see("repo_private"))
        )
        return eff_viewer, eff_excl

    def _snapshot_viewer_cache_key(self, lite: bool, viewer: Any = None) -> tuple[str, str]:
        eff_viewer, _ = self._resolve_eff_viewer(viewer)
        mode_key = "lite" if lite else "full"
        return (mode_key, str(eff_viewer.viewer_clearance_hash))

    _BOARD_CACHE_MAX_ENTRIES = 16

    def _compute_board_dir_sig(self, *, viewer: Any = None) -> str | None:
        """Compute fast ``os.lstat``/``os.scandir`` signature for ``/api/board`` inputs."""
        eff_viewer, eff_excl = self._resolve_eff_viewer(viewer)
        v_hash = str(eff_viewer.viewer_clearance_hash)
        try:
            root = self.repo_root.expanduser().resolve()
            parts: list[str] = [
                f"r:{self.repo_id}",
                f"v:{v_hash}",
                f"ep:{int(eff_excl)}",
                f"fr:{int(bool(self.forced_readonly))}",
            ]

            def _rec_file(label: str, path: Path) -> None:
                try:
                    st = os.lstat(str(path))
                    if stat.S_ISLNK(st.st_mode):
                        try:
                            tgt = os.readlink(str(path))
                        except OSError:
                            tgt = "?"
                        parts.append(f"L:{label}:{st.st_mtime_ns}:{st.st_ino}:{tgt}")
                    else:
                        parts.append(f"F:{label}:{st.st_mtime_ns}:{st.st_size}:{st.st_ino}")
                except FileNotFoundError:
                    parts.append(f"M:{label}")
                except OSError:
                    parts.append(f"E:{label}")

            if self.board_seed_file is not None:
                seed_p = Path(self.board_seed_file)
                _rec_file("seed", seed_p if seed_p.is_absolute() else (root / seed_p))
            if self.config_path is not None:
                _rec_file("cfg", Path(self.config_path))
            if self.extra_streams_path is not None:
                _rec_file("extra_streams", Path(self.extra_streams_path))

            for rel in (
                "cns/cns_repo_config.yaml",
                "eos/eos_repo_config.yaml",
                "cns/cns_local_streams.yaml",
                "eos/cns_local_streams.yaml",
                "cns/privacy_policy.yaml",
                "eos/privacy_policy.yaml",
                ".cns-local/cns_local_streams.yaml",
                ".eos-local/cns_local_streams.yaml",
                ".cns-local/privacy_policy.yaml",
                ".eos-local/privacy_policy.yaml",
                ".cns-local/device_profile.json",
                ".eos-local/device_profile.json",
                ".cns-local/trust_cooloff.json",
                ".eos-local/trust_cooloff.json",
                ".cns-local/kill_switch.json",
                ".eos-local/kill_switch.json",
                ".cns-local/guard_freeze.json",
                ".eos-local/guard_freeze.json",
                ".cns-local/autopilot_freeze.json",
                ".eos-local/autopilot_freeze.json",
                ".cns-local/local_identity.json",
                ".eos-local/local_identity.json",
            ):
                _rec_file(rel, root / rel)

            bdir = cns_board.board_dir(root)
            try:
                dst = os.lstat(str(bdir))
                if stat.S_ISDIR(dst.st_mode):
                    parts.append(f"BD:{dst.st_mtime_ns}:{dst.st_ino}")
                    with os.scandir(str(bdir)) as it:
                        for ent in sorted(it, key=lambda e: e.name):
                            if ent.name.endswith(".lock") or ".tmp." in ent.name:
                                continue
                            try:
                                est = ent.stat(follow_symlinks=False)
                                parts.append(f"BF:{ent.name}:{est.st_mtime_ns}:{est.st_size}:{est.st_ino}")
                            except OSError:
                                parts.append(f"BE:{ent.name}")
            except FileNotFoundError:
                parts.append("BD:missing")
            except OSError:
                return None

            # Track epic work/archive/trash dirs for human_waits & card_lifecycle_counts
            iter_fn = getattr(self.epic_mod, "_iter_repo_epics_for_board", None)
            if callable(iter_fn):
                with cns_privacy.repo_scan_scope():
                    for ep in iter_fn(root):
                        ep_eos = Path(ep.eos)
                        _rec_file(f"ep:{ep.name}:EPIC", ep_eos / "EPIC.md")
                        for sub in ("work", "archive", "trash"):
                            sdir = ep_eos / sub
                            try:
                                sst = os.lstat(str(sdir))
                                if not stat.S_ISDIR(sst.st_mode):
                                    continue
                                parts.append(f"ED:{ep.name}/{sub}:{sst.st_mtime_ns}:{sst.st_ino}")
                                with os.scandir(str(sdir)) as it:
                                    for ent in sorted(it, key=lambda e: e.name):
                                        if ent.name.endswith(".md"):
                                            try:
                                                est = ent.stat(follow_symlinks=False)
                                                parts.append(f"EF:{ep.name}/{sub}/{ent.name}:{est.st_mtime_ns}:{est.st_size}")
                                            except OSError:
                                                pass
                            except FileNotFoundError:
                                continue
                            except OSError:
                                continue

            return hashlib.sha256("\n".join(parts).encode("utf-8", errors="replace")).hexdigest()[:24]
        except Exception:  # noqa: BLE001 — fail closed on sig error
            return None

    def _compute_finops_sig(self, *, viewer: Any = None) -> str | None:
        """Compute fast ``os.lstat`` signature for FinOps ledger, rollup, pricing, and 60s bucket."""
        eff_viewer, _eff_excl = self._resolve_eff_viewer(viewer)
        v_hash = str(eff_viewer.viewer_clearance_hash)
        try:
            root = self.repo_root.expanduser().resolve()
            parts: list[str] = [
                f"v:{v_hash}",
                f"t:{int(time.time() // 60)}",
            ]
            paths: list[tuple[str, Path]] = [
                ("cns_cfg", root / "cns" / "cns_repo_config.yaml"),
                ("eos_cfg", root / "eos" / "eos_repo_config.yaml"),
                ("c_ledger", root / ".cns-local" / "usage_ledger.json"),
                ("e_ledger", root / ".eos-local" / "usage_ledger.json"),
                ("c_rollup", root / ".cns-local" / "finops_rollup.json"),
                ("e_rollup", root / ".eos-local" / "finops_rollup.json"),
                ("c_pricing", root / ".cns-local" / "pricing.json"),
                ("e_pricing", root / ".eos-local" / "pricing.json"),
                ("c_ingest", root / ".cns-local" / "ingest_state.json"),
                ("e_ingest", root / ".eos-local" / "ingest_state.json"),
                ("c_otlp", root / ".cns-local" / "otlp_ingest.jsonl"),
                ("e_otlp", root / ".eos-local" / "otlp_ingest.jsonl"),
            ]
            if cns_finops is not None and callable(getattr(cns_finops, "global_pricing_path", None)):
                try:
                    paths.append(("g_pricing", Path(cns_finops.global_pricing_path())))
                except Exception:  # noqa: BLE001
                    pass
            for label, p in paths:
                try:
                    st = os.lstat(str(p))
                    parts.append(f"F:{label}:{st.st_mtime_ns}:{st.st_size}:{st.st_ino}")
                except FileNotFoundError:
                    parts.append(f"M:{label}")
                except OSError:
                    parts.append(f"E:{label}")
            return hashlib.sha256("\n".join(parts).encode("utf-8", errors="replace")).hexdigest()[:24]
        except Exception:  # noqa: BLE001 — fail closed on sig error
            return None

    def get_cached_board_response(
        self,
        *,
        viewer: Any = None,
        bypass_cache: bool = False,
    ) -> tuple[bytes, str]:
        """Return cached ``(raw_bytes, etag)`` for ``/api/board`` keyed by repo, viewer hash, board sig, and finops sig."""
        eff_viewer, _eff_excl = self._resolve_eff_viewer(viewer)
        req_clearance_hash = str(eff_viewer.viewer_clearance_hash)
        use_cache = (not bypass_cache) and (self.cache_ttl_seconds > 0.0)
        board_sig = self._compute_board_dir_sig(viewer=eff_viewer) if use_cache else None
        finops_sig = self._compute_finops_sig(viewer=eff_viewer) if use_cache else None
        cache_key: tuple[str, str, str, str] | None = None
        if use_cache and board_sig is not None and finops_sig is not None:
            cache_key = (self.repo_id, req_clearance_hash, board_sig, finops_sig)
            with self._board_cache_lock:
                hit = self._board_cache.get(cache_key)
                if hit is not None:
                    return hit

        payload = self.collect_enriched_board(viewer=eff_viewer)
        raw_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        sem_attn = [
            (str(a.get("id") or ""), bool(a.get("unread")))
            for a in (payload.get("human_attention_items") or [])
            if isinstance(a, dict)
        ]
        sem_ident = payload.get("local_identity") or {}
        sem_board_key = json.dumps(
            {
                "repo_id": self.repo_id,
                "visible_scopes": sorted(eff_viewer.visible),
                "viewer_clearance_hash": req_clearance_hash,
                "board_hash": str(payload.get("board_hash") or ""),
                "human_attention_items": sem_attn,
                "local_identity": {
                    "uid": sem_ident.get("uid"),
                    "handle": sem_ident.get("handle"),
                    "display_name": sem_ident.get("display_name"),
                    "role": sem_ident.get("role"),
                },
                "team_config": payload.get("team_config") or {},
                "reclaim_config": payload.get("reclaim_config") or {},
                "device_profile": payload.get("device_profile") or {},
                "device_profile_overridden": bool(payload.get("device_profile_overridden", False)),
                "trust_summary": payload.get("trust_summary") or {},
                "usage_24h": payload.get("usage_24h") or {},
                "finops_summary": payload.get("finops_summary") or {},
                "human_waits": payload.get("human_waits") or [],
                "card_lifecycle_counts": payload.get("card_lifecycle_counts") or {},
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
        etag = f'"{hashlib.sha256(sem_board_key).hexdigest()[:16]}-{req_clearance_hash}"'
        if cache_key is not None:
            with self._board_cache_lock:
                self._board_cache.pop(cache_key, None)
                while len(self._board_cache) >= self._BOARD_CACHE_MAX_ENTRIES:
                    self._board_cache.pop(next(iter(self._board_cache)), None)
                self._board_cache[cache_key] = (raw_bytes, etag)
        return raw_bytes, etag

    def _schedule_bg_snapshot_refresh(self, *, lite: bool, viewer: Any) -> None:
        """Kick off a deduplicated daemon snapshot refresh without blocking the caller."""
        refresh_key = self._snapshot_viewer_cache_key(lite, viewer)
        with self._bg_refresh_lock:
            if refresh_key in self._bg_refresh_inflight:
                return
            self._bg_refresh_inflight.add(refresh_key)

        def _worker() -> None:
            try:
                self.get_snapshot_entry(
                    force=False,
                    lite=lite,
                    viewer=viewer,
                    allow_stale_when_busy=False,
                )
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).debug("Background snapshot refresh failed: %s", exc)
            finally:
                with self._bg_refresh_lock:
                    self._bg_refresh_inflight.discard(refresh_key)

        threading.Thread(
            target=_worker,
            name="cns-snapshot-bg-refresh",
            daemon=True,
        ).start()

    def enrich_board_payload(self, payload: dict[str, Any], *, viewer: Any = None) -> dict[str, Any]:
        with cns_privacy.repo_scan_scope():
            return self._enrich_board_payload_scoped(payload, viewer=viewer)

    def _enrich_board_payload_scoped(self, payload: dict[str, Any], *, viewer: Any = None) -> dict[str, Any]:
        _eff_viewer, eff_exclude_private = self._resolve_eff_viewer(viewer)
        enriched = dict(payload)
        control = enriched.get("control") if isinstance(enriched.get("control"), dict) else {}
        if "checkins" not in enriched:
            raw_checkins = control.get("checkins")
            if raw_checkins is None and self.board_seed_file is None and not eff_exclude_private:
                try:
                    ctrl_path = cns_board.board_dir(self.repo_root) / "control.json"
                    if ctrl_path.is_file():
                        ctrl_disk = json.loads(ctrl_path.read_text(encoding="utf-8", errors="replace"))
                        if isinstance(ctrl_disk, dict) and isinstance(ctrl_disk.get("checkins"), dict):
                            raw_checkins = ctrl_disk["checkins"]
                except Exception:
                    raw_checkins = None
            enriched["checkins"] = dict(raw_checkins) if isinstance(raw_checkins, dict) else {}
        if "invites_count" not in enriched:
            inv_count = 0
            raw_inv = enriched.get("invites")
            if isinstance(raw_inv, list):
                inv_count = sum(1 for it in raw_inv if isinstance(it, dict) and str(it.get("status") or "pending") == "pending")
            elif isinstance(raw_inv, dict):
                inv_count = sum(1 for it in raw_inv.values() if isinstance(it, dict) and str(it.get("status") or "pending") == "pending")
            elif callable(getattr(cns_board, "list_invites", None)):
                try:
                    inv_items = cns_board.list_invites(self.repo_root, status="pending")
                    inv_count = len(inv_items)
                except TypeError:
                    try:
                        inv_items = cns_board.list_invites(self.repo_root)
                        inv_count = sum(1 for it in inv_items if isinstance(it, dict) and str(it.get("status") or "pending") == "pending")
                    except Exception:
                        inv_count = 0
                except Exception:
                    inv_count = 0
            else:
                try:
                    inv_path = cns_board.board_dir(self.repo_root) / "invites.json"
                    if inv_path.is_file():
                        inv_raw = json.loads(inv_path.read_text(encoding="utf-8", errors="replace"))
                        raw_list = inv_raw.get("invites") if isinstance(inv_raw, dict) else inv_raw
                        if isinstance(raw_list, dict):
                            inv_count = sum(1 for it in raw_list.values() if isinstance(it, dict) and str(it.get("status") or "pending") == "pending")
                        elif isinstance(raw_list, list):
                            inv_count = sum(1 for it in raw_list if isinstance(it, dict) and str(it.get("status") or "pending") == "pending")
                except Exception:
                    inv_count = 0
            enriched["invites_count"] = inv_count
        if "moderation_queue_count" not in enriched:
            mod_count = 0
            raw_mod = enriched.get("moderation_queue")
            if isinstance(raw_mod, list):
                mod_count = sum(
                    1
                    for it in raw_mod
                    if isinstance(it, dict) and str(it.get("approval_state") or "").strip().lower() == "pending_moderation"
                )
            elif callable(getattr(cns_board, "list_moderation_queue", None)):
                try:
                    mod_count = len(cns_board.list_moderation_queue(self.repo_root, status="pending_moderation"))
                except Exception:
                    mod_count = 0
            enriched["moderation_queue_count"] = mod_count
        if "usage_24h" not in enriched:
            usage_24h: dict[str, Any] = {
                "claims_24h": 0,
                "tokens_24h": 0,
                "cost_usd_24h": 0.0,
                "events_24h": 0,
            }
            if cns_finops is not None and callable(getattr(cns_finops, "get_cached_usage_24h", None)):
                try:
                    usage_res = cns_finops.get_cached_usage_24h(
                        self.repo_root,
                        viewer_clearance_hash=str(_eff_viewer.viewer_clearance_hash),
                    )
                    if isinstance(usage_res, dict):
                        usage_24h = usage_res
                except Exception:
                    pass
            else:
                dev_mod = getattr(cns_board, "cns_device", None)
                summarize_fn = (
                    getattr(dev_mod, "summarize_rolling_24h_usage", None)
                    if dev_mod is not None
                    else None
                )
                if callable(summarize_fn):
                    try:
                        usage_res = summarize_fn(self.repo_root)
                        if isinstance(usage_res, dict):
                            usage_24h = usage_res
                    except Exception:
                        pass
            enriched["usage_24h"] = usage_24h
        if "finops_summary" not in enriched and cns_finops is not None:
            try:
                _lb_kwargs: dict[str, Any] = {"include_private": not eff_exclude_private}
                try:
                    _lb_params = inspect.signature(cns_finops.compute_finops_leaderboard).parameters
                    if "viewer_clearance_hash" in _lb_params or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in _lb_params.values()
                    ):
                        _lb_kwargs["viewer_clearance_hash"] = str(_eff_viewer.viewer_clearance_hash)
                except (TypeError, ValueError):
                    pass
                lb = cns_finops.compute_finops_leaderboard(
                    self.repo_root,
                    **_lb_kwargs,
                )
                lb_sum = lb.get("summary") if isinstance(lb, dict) else {}
                p_st = lb.get("pricing_status") if isinstance(lb, dict) else {}
                has_finops_tel = bool((lb_sum or {}).get("has_cost_telemetry", True))
                def _opt_usd(val: Any) -> float | None:
                    if not has_finops_tel or val is None:
                        return None
                    return float(val)
                enriched["finops_summary"] = {
                    "total_verified_cards": int((lb_sum or {}).get("total_verified_cards") or 0),
                    "has_cost_telemetry": has_finops_tel,
                    "verified_cost_usd": _opt_usd((lb_sum or {}).get("verified_cost_usd")),
                    "rework_cost_usd": _opt_usd((lb_sum or {}).get("rework_cost_usd")),
                    "unattributed_cost_usd": _opt_usd((lb_sum or {}).get("unattributed_cost_usd")),
                    "total_cost_usd": _opt_usd((lb_sum or {}).get("total_cost_usd")),
                    "unpriced_events": int((lb_sum or {}).get("unpriced_events") or 0),
                    "unpriced_tokens": int((lb_sum or {}).get("unpriced_tokens") or 0),
                    "total_tokens": int((lb_sum or {}).get("total_tokens") or 0),
                    "first_pass_verify_rate": (lb_sum or {}).get("first_pass_verify_rate"),
                    "retry_loop_rate": (lb_sum or {}).get("retry_loop_rate"),
                    "median_cycle_seconds": (lb_sum or {}).get("median_cycle_seconds"),
                    "cache_read_tokens": int((lb_sum or {}).get("cache_read_tokens") or 0),
                    "cache_write_tokens": int((lb_sum or {}).get("cache_write_tokens") or 0),
                    "cache_denom_tokens": int((lb_sum or {}).get("cache_denom_tokens") or 0),
                    "cache_hit_ratio": (lb_sum or {}).get("cache_hit_ratio"),
                    "cache_hit_pct": (lb_sum or {}).get("cache_hit_pct"),
                    "pricing_cost_source": str((p_st or {}).get("cost_source") or "estimated_fallback"),
                    "pricing_is_stale": bool((p_st or {}).get("is_stale", False)),
                    "row_count": len(lb.get("rows") or []) if isinstance(lb, dict) else 0,
                }
            except Exception:  # noqa: BLE001
                pass
        if "human_waits" not in enriched and cns_human_wait is not None:
            waits_list: list[dict[str, Any]] = []
            try:
                raw_waits = cns_human_wait.list_active_human_waits(self.repo_root, viewer=_eff_viewer)
                if eff_exclude_private:
                    try:
                        priv_scope = streams.collect_private_board_scope(self.repo_root)
                        priv_epics_cf = {str(e).strip().casefold() for e in (priv_scope.get("priv_epic_names") or ()) if str(e).strip()}
                        priv_uids_cf = {str(u).strip().casefold() for u in (priv_scope.get("priv_card_uids") or ()) if str(u).strip()}
                        priv_cids_cf = {str(c).strip().casefold() for c in (priv_scope.get("priv_card_ids") or ()) if str(c).strip()}
                    except Exception:  # noqa: BLE001 — fail closed on privacy scope errors
                        raw_waits = []
                        priv_epics_cf = set()
                        priv_uids_cf = set()
                        priv_cids_cf = set()
                else:
                    priv_epics_cf = set()
                    priv_uids_cf = set()
                    priv_cids_cf = set()
                for row in raw_waits:
                    if not isinstance(row, dict):
                        continue
                    w_epic = str(row.get("epic_id") or "").strip()
                    w_card = str(row.get("card_id") or "").strip()
                    if eff_exclude_private:
                        if (
                            w_epic.casefold() in priv_epics_cf
                            or f"{w_epic}/{w_card}".casefold() in priv_uids_cf
                            or w_card.casefold() in priv_cids_cf
                        ):
                            continue
                    waits_list.append(row)
            except Exception:  # noqa: BLE001
                waits_list = []
            enriched["human_waits"] = waits_list
        if "card_lifecycle_counts" not in enriched and cns_card_lifecycle is not None:
            arc_n = 0
            tr_n = 0
            try:
                iter_fn = getattr(self.epic_mod, "_iter_repo_epics_for_board", None)
                epics_iter = iter_fn(self.repo_root) if callable(iter_fn) else []
                priv_epics_lc: set[str] = set()
                priv_uids_lc: set[str] = set()
                priv_cids_lc: set[str] = set()
                if eff_exclude_private:
                    try:
                        priv_scope_lc = streams.collect_private_board_scope(self.repo_root)
                        priv_epics_lc = {str(e).strip().casefold() for e in (priv_scope_lc.get("priv_epic_names") or ()) if str(e).strip()}
                        priv_uids_lc = {str(u).strip().casefold() for u in (priv_scope_lc.get("priv_card_uids") or ()) if str(u).strip()}
                        priv_cids_lc = {str(c).strip().casefold() for c in (priv_scope_lc.get("priv_card_ids") or ()) if str(c).strip()}
                    except Exception:  # noqa: BLE001 — fail closed on privacy scope errors
                        epics_iter = []
                for ep in epics_iter:
                    if eff_exclude_private:
                        try:
                            if cns_privacy.is_epic_in_private_stream(self.repo_root, ep.root) or ep.name.strip().casefold() in priv_epics_lc:
                                continue
                        except Exception:  # noqa: BLE001 — fail closed
                            continue
                    for row in cns_card_lifecycle.list_archived_cards(self.repo_root, ep.root):
                        if not isinstance(row, dict):
                            continue
                        cid = str(row.get("id") or "").strip()
                        if eff_exclude_private and (
                            bool(row.get("is_private"))
                            or f"{ep.name}/{cid}".casefold() in priv_uids_lc
                            or cid.casefold() in priv_cids_lc
                        ):
                            continue
                        arc_n += 1
                    for row in cns_card_lifecycle.list_trashed_cards(self.repo_root, ep.root):
                        if not isinstance(row, dict):
                            continue
                        cid = str(row.get("id") or "").strip()
                        if eff_exclude_private and (
                            bool(row.get("is_private"))
                            or f"{ep.name}/{cid}".casefold() in priv_uids_lc
                            or cid.casefold() in priv_cids_lc
                        ):
                            continue
                        tr_n += 1
            except Exception:  # noqa: BLE001
                arc_n = 0
                tr_n = 0
            enriched["card_lifecycle_counts"] = {"archived": arc_n, "trashed": tr_n, "total": arc_n + tr_n}
        return enriched

    def collect_enriched_board(self, *, viewer: Any = None) -> dict[str, Any]:
        eff_viewer, _eff_exclude_private = self._resolve_eff_viewer(viewer)
        payload = cns_board.collect_board_snapshot(self.repo_root, seed_file=self.board_seed_file)
        payload = streams.redact_board_snapshot_for_private(
            self.repo_root,
            payload,
            config_path=self.config_path,
            extra_streams_path=self.extra_streams_path,
            viewer=eff_viewer,
        )
        return self.enrich_board_payload(payload, viewer=eff_viewer)

    def get_snapshot_entry(
        self,
        *,
        force: bool = False,
        lite: bool = True,
        viewer: Any = None,
        allow_stale_when_busy: bool = False,
    ) -> dict[str, Any]:
        with cns_config.bind_repo_root(self.repo_root):
            return self._get_snapshot_entry_bound(
                force=force,
                lite=lite,
                viewer=viewer,
                allow_stale_when_busy=allow_stale_when_busy,
            )

    def _get_snapshot_entry_bound(
        self,
        *,
        force: bool = False,
        lite: bool = True,
        viewer: Any = None,
        allow_stale_when_busy: bool = False,
    ) -> dict[str, Any]:
        eff_viewer, eff_exclude_private = self._resolve_eff_viewer(viewer)
        mode_key = "lite" if lite else "full"
        viewer_cache_key = self._snapshot_viewer_cache_key(lite, eff_viewer)
        use_cache = (not force) and (self.cache_ttl_seconds > 0.0)
        fast_memo_ttl = min(self._REPO_SIG_MEMO_SECONDS, self.cache_ttl_seconds) if use_cache else 0.0
        now = time.monotonic()
        cached_stale: dict[str, Any] | None = None
        if use_cache:
            with self.lock:
                entry = self.cache.get(viewer_cache_key)
                if entry is not None and entry["snapshot"] is not None:
                    if (now - float(entry.get("sig_checked_ts", 0.0))) < fast_memo_ttl:
                        return dict(entry)
                    if allow_stale_when_busy:
                        cached_stale = dict(entry)
        if allow_stale_when_busy and cached_stale is not None:
            acquired = self.build_lock.acquire(blocking=False)
            if not acquired:
                self._schedule_bg_snapshot_refresh(lite=lite, viewer=eff_viewer)
                return cached_stale
        else:
            self.build_lock.acquire()
        try:
            cur_sig = self._compute_repo_snapshot_sig(viewer=eff_viewer, bypass_memo=bool(force))
            if use_cache:
                now2 = time.monotonic()
                skip_disk = False
                req_gen = 0
                with self.lock:
                    req_gen = self._disk_cache_generation
                    entry = self.cache.get(viewer_cache_key)
                    if entry is not None and entry["snapshot"] is not None:
                        if cur_sig is not None and entry.get("repo_sig") == cur_sig:
                            entry["sig_checked_ts"] = now2
                            entry["ts"] = now2
                            return dict(entry)
                        if cur_sig is None and (now2 - entry["ts"]) < self.cache_ttl_seconds:
                            return dict(entry)
                    skip_disk = (
                        (self._skip_disk_load_all and viewer_cache_key not in self._disk_cache_fresh_keys)
                        or (viewer_cache_key in self._skip_disk_load_keys)
                    )
                if not skip_disk:
                    disk_entry = self._load_disk_snapshot_cache(
                        eff_viewer=eff_viewer,
                        lite=lite,
                        cur_sig=cur_sig,
                    )
                    if disk_entry is not None:
                        with self.lock:
                            if self._disk_cache_generation == req_gen:
                                self.cache[viewer_cache_key] = disk_entry
                                return dict(disk_entry)
            else:
                with self.lock:
                    req_gen = self._disk_cache_generation
            snap = site_snapshot(
                self.repo_root,
                config_path=self.config_path,
                extra_streams_path=self.extra_streams_path,
                exclude_private=None,
                viewer=eff_viewer,
                epic_mod=self.epic_mod,
                lite=lite,
                include_worktree_paths=True,
                include_post_upgrade_notice=False,
            )
            snap_meta = snap.setdefault("meta", {})
            if self.is_multi_repo:
                snap_meta["repo_id"] = self.repo_id
            else:
                snap_meta.setdefault("repo_id", self.repo_id)
            snap_meta["untrusted_forced_readonly"] = self.forced_readonly
            snap_meta["trust_warnings"] = list(self.trust_warnings)
            snap_meta["trust_status"] = self.trust_status
            if isinstance(snap.get("board"), dict):
                snap["board"] = self.enrich_board_payload(snap["board"], viewer=eff_viewer)
                snap["human_waits"] = list(snap["board"].get("human_waits") or [])
            raw_bytes = json.dumps(snap, ensure_ascii=False).encode("utf-8")
            sem_snap_hash = str(snap_meta.get("snapshot_hash") or "")
            sem_board = snap.get("board") or {}
            sem_board_hash = str(sem_board.get("board_hash") or "")
            sem_attn = [
                (str(a.get("id") or ""), bool(a.get("unread")))
                for a in (sem_board.get("human_attention_items") or [])
                if isinstance(a, dict)
            ]
            sem_waits = [
                (
                    str(w.get("epic_id") or ""),
                    str(w.get("card_id") or ""),
                    str(w.get("awaiting_kind") or ""),
                    float(w.get("started_at_ts") or 0.0),
                )
                for w in (sem_board.get("human_waits") or [])
                if isinstance(w, dict)
            ]
            sem_ident = sem_board.get("local_identity") or {}
            sem_key = json.dumps(
                {
                    "repo_id": self.repo_id,
                    "mode": mode_key,
                    "visible_scopes": sorted(eff_viewer.visible),
                    "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                    "snapshot_hash": sem_snap_hash,
                    "board_hash": sem_board_hash,
                    "untrusted_forced_readonly": self.forced_readonly,
                    "human_attention_items": sem_attn,
                    "human_waits": sem_waits,
                    "card_lifecycle_counts": sem_board.get("card_lifecycle_counts") or {},
                    "local_identity": {
                        "uid": sem_ident.get("uid"),
                        "handle": sem_ident.get("handle"),
                        "display_name": sem_ident.get("display_name"),
                        "role": sem_ident.get("role"),
                    },
                    "team_config": sem_board.get("team_config") or {},
                    "reclaim_config": sem_board.get("reclaim_config") or {},
                    "device_profile": sem_board.get("device_profile") or {},
                    "device_profile_overridden": bool(sem_board.get("device_profile_overridden", False)),
                    "trust_summary": sem_board.get("trust_summary") or {},
                    "usage_24h": sem_board.get("usage_24h") or {},
                    "proof_readiness": snap.get("proof_readiness") or {},
                    "upstream_watch": snap.get("upstream_watch") or {},
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
            etag = f'"{hashlib.sha256(sem_key).hexdigest()[:16]}-{eff_viewer.viewer_clearance_hash}"'
            built_ts = time.monotonic()
            built = {
                "ts": built_ts,
                "sig_checked_ts": built_ts,
                "repo_sig": cur_sig,
                "snapshot": snap,
                "json_bytes": raw_bytes,
                "etag": etag,
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            }
            save_disk = False
            with self.lock:
                if self._disk_cache_generation == req_gen:
                    self.cache[viewer_cache_key] = built
                    self._skip_disk_load_keys.discard(viewer_cache_key)
                    self._disk_cache_fresh_keys.add(viewer_cache_key)
                    save_disk = True
            if save_disk:
                self._save_disk_snapshot_cache(
                    eff_viewer=eff_viewer,
                    lite=lite,
                    cur_sig=cur_sig,
                    entry=built,
                )
            return dict(built)
        finally:
            self.build_lock.release()

    def get_snapshot(
        self,
        *,
        force: bool = False,
        lite: bool = True,
        viewer: Any = None,
        allow_stale_when_busy: bool = False,
    ) -> dict[str, Any]:
        return self.get_snapshot_entry(
            force=force,
            lite=lite,
            viewer=viewer,
            allow_stale_when_busy=allow_stale_when_busy,
        )["snapshot"]

    def _clear_disk_snapshot_cache_entries(self) -> None:
        if not self._disk_cache_enabled or self.forced_readonly:
            return
        cache_path = self._disk_cache_path()
        if cache_path is None or not cache_path.exists():
            return
        try:
            st = os.lstat(str(cache_path))
            if not stat.S_ISREG(st.st_mode) or (st.st_mode & 0o077) != 0:
                return
            root_res = self.repo_root.expanduser().resolve()
            if not cache_path.resolve().is_relative_to(root_res):
                return
            payload_bytes = json.dumps(
                {
                    "schema_version": self._DISK_CACHE_SCHEMA_VERSION,
                    "repo_id": self.repo_id,
                    "cns_version": CNS_VERSION,
                    "entries": {},
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            import cns_storage as _cs_cache
            _reg_w = _cs_cache.StoreRegistry.for_repo(root_res, config={})
            _gp_w = _reg_w.get_provider(_cs_cache.DEFAULT_MOUNT)
            _caps_w = _gp_w.capabilities()
            _ref_w = _cs_cache.ObjRef(
                backend=_caps_w.backend_id,
                mount=_gp_w.mount_id,
                logical_key=self._DISK_CACHE_REL.as_posix(),
            )
            _gp_w.write_cas(
                _ref_w,
                payload_bytes,
                expected_version=_cs_cache.UNCONDITIONAL,
                scope_id=_cs_cache.SCOPE_LOCAL_PRIVATE,
                mode=0o600,
            )
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).debug("Dashboard disk cache clear skipped: %s", exc)

    def invalidate_cache(self) -> None:
        with self.lock:
            self._disk_cache_generation += 1
            self._disk_cache_invalidated_at_ns = time.time_ns()
            self._disk_cache_fresh_keys.clear()
            self._skip_disk_load_keys.clear()
            self._skip_disk_load_all = True
            self.cache.clear()
            self._html_cache.clear()
        self._clear_disk_snapshot_cache_entries()
        with self._sig_memo_lock:
            self._sig_memo.clear()
            self._rules_sig_memo = None
            self._worktrees_sig_memo.clear()
        with self._endpoint_cache_lock:
            self._endpoint_cache.clear()
        with self._board_cache_lock:
            self._board_cache.clear()
        clear_proof_readiness_cache(self.repo_root)
        if cns_finops is not None and callable(getattr(cns_finops, "clear_finops_caches", None)):
            cns_finops.clear_finops_caches()
        clear_streams_settings_cache(repo_root=self.repo_root)

    def resolve_local_actor(
        self,
        body: dict[str, Any] | None = None,
        *,
        keys: tuple[str, ...] = ("by", "by_handle", "from_agent", "author"),
    ) -> tuple[dict[str, Any], str]:
        eff_cfg = cns_config.load_repo_config(self.config_path, repo_root=self.repo_root)
        if not eff_cfg:
            try:
                eff_cfg = cns_config.load_config()
            except Exception:
                eff_cfg = {}
        multi_user = cns_config.is_multi_user_mode(eff_cfg)
        ident = cns_config.resolve_local_identity(self.repo_root, eff_cfg)
        local_handle = str(ident.get("handle") or "").strip()
        if multi_user:
            if not local_handle:
                raise LocalActorError(
                    "Local identity handle is not configured in multi_user mode; cannot execute control action."
                )
            if isinstance(body, dict):
                for k in keys:
                    val = str(body.get(k) or "").strip()
                    if not val or val.lower() == "owner":
                        continue
                    if val.lower() != local_handle.lower():
                        raise LocalActorError(
                            f"Actor {val!r} does not match local identity {local_handle!r} in multi_user mode."
                        )
            return ident, local_handle
        default_handle = local_handle or "owner"
        if isinstance(body, dict):
            for k in keys:
                val = str(body.get(k) or "").strip()
                if val:
                    return ident, val
        return ident, default_handle

    def portfolio_runtime_item(self) -> dict[str, Any]:
        return {
            "repo_id": self.repo_id,
            "repo_name": self.repo_name,
            "writable": self.writable,
            "forced_readonly": self.forced_readonly,
            "untrusted_forced_readonly": self.forced_readonly,
            "trust_status": self.trust_status,
            "trust_warnings": list(self.trust_warnings),
        }

    def portfolio_summary(self) -> dict[str, Any]:
        snap = self.get_snapshot(force=False, lite=True)
        meta = snap.get("meta") if isinstance(snap.get("meta"), dict) else {}
        counts = meta.get("counts") if isinstance(meta.get("counts"), dict) else {}
        board = snap.get("board") if isinstance(snap.get("board"), dict) else {}
        attn = board.get("human_attention_items") if isinstance(board.get("human_attention_items"), list) else []
        unread_attn = sum(1 for a in attn if isinstance(a, dict) and a.get("unread"))
        return {
            "repo_id": self.repo_id,
            "repo_name": str(meta.get("repo_name") or self.repo_name),
            "writable": self.writable,
            "forced_readonly": self.forced_readonly,
            "untrusted_forced_readonly": self.forced_readonly,
            "trust_status": self.trust_status,
            "trust_warnings": list(self.trust_warnings),
            "counts": counts,
            "active_swarms": int(board.get("active_count") or 0),
            "open_bugs": int(counts.get("open_bugs") or 0),
            "unread_attention": unread_attn,
            "sentinels": list(snap.get("sentinels") or []),
            "snapshot_hash": str(meta.get("snapshot_hash") or ""),
        }


def create_live_server(
    repo_root: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    exclude_private: bool = False,
    writable: bool = False,
    repos: list[Path | str] | None = None,
    writable_repos: list[str] | set[str] | None = None,
    cache_ttl_seconds: float = 2.0,
    epic_mod: Any | None = None,
    viewer: Any = None,
) -> _ThreadedHTTPServer:
    """Create a strictly loopback HTTP server serving the live EOS dashboard (single-repo or multi-repo portfolio)."""
    if host not in LOOPBACK_HOSTS:
        raise ValueError(
            f"Refusing to bind unauthenticated EOS site server to non-loopback host {host!r}; "
            f"use 127.0.0.1 or localhost."
        )

    if epic_mod is None:
        import epic as epic_mod

    boot_secret = secrets.token_bytes(32)
    server_boot_id = secrets.token_hex(8)
    boot_eos_version = _read_disk_eos_version()
    boot_assets_sig = _compute_assets_sig()
    resolved_primary = Path(repo_root).expanduser().resolve()

    raw_repo_roots: list[Path] = []
    seen_paths: set[Path] = set()
    if repos:
        for r_item in repos:
            rr = Path(r_item).expanduser().resolve()
            if rr not in seen_paths:
                seen_paths.add(rr)
                raw_repo_roots.append(rr)
        if resolved_primary not in seen_paths:
            raw_repo_roots.insert(0, resolved_primary)
            seen_paths.add(resolved_primary)
    else:
        raw_repo_roots.append(resolved_primary)

    is_multi_repo = len(raw_repo_roots) > 1
    contexts_map: dict[str, _RepoContext] = {}
    used_slugs: set[str] = set()
    default_repo_id = ""

    for idx, r_root in enumerate(raw_repo_roots):
        is_primary_root = r_root == resolved_primary or (idx == 0 and resolved_primary not in raw_repo_roots)
        eff_cfg_path = config_path if (is_primary_root and config_path is not None) else None
        if eff_cfg_path is None:
            cand_cfg = cns_config.resolve_repo_config_file(r_root)
            if cand_cfg is not None and cand_cfg.is_file():
                eff_cfg_path = cand_cfg
        eff_extra_streams = extra_streams_path if is_primary_root else None
        r_cfg = cns_config.load_repo_config(eff_cfg_path, repo_root=r_root)
        raw_rid = str(r_cfg.get("repo_id") or r_root.name).strip()
        effective_rid = (
            r_root.name
            if raw_rid.lower() in {"example-project", "your-repo", "my-repo"} and r_root.name
            else raw_rid
        )
        r_name = str((r_cfg.get("site") or {}).get("title") or effective_rid or r_root.name)
        base_slug = _canonical_repo_slug(effective_rid)
        slug = base_slug
        suffix_num = 2
        while slug in used_slugs:
            slug = f"{base_slug}-{suffix_num}"
            suffix_num += 1
        used_slugs.add(slug)
        if not default_repo_id:
            default_repo_id = slug

        if writable_repos is not None:
            req_writable = _matches_writable_selector(slug, raw_rid, r_root, writable_repos)
        else:
            req_writable = bool(writable)

        forced_ro, trust_status, trust_warnings = _evaluate_repo_trust(
            r_root,
            is_multi_repo=is_multi_repo,
        )
        repo_csrf = hmac.new(boot_secret, slug.encode("utf-8"), hashlib.sha256).hexdigest()

        contexts_map[slug] = _RepoContext(
            repo_id=slug,
            raw_repo_id=raw_rid,
            repo_name=r_name,
            repo_root=r_root,
            config_path=eff_cfg_path,
            extra_streams_path=eff_extra_streams,
            exclude_private=exclude_private,
            requested_writable=req_writable,
            forced_readonly=forced_ro,
            trust_status=trust_status,
            trust_warnings=trust_warnings,
            csrf_token=repo_csrf,
            cache_ttl_seconds=cache_ttl_seconds,
            epic_mod=epic_mod,
            is_multi_repo=is_multi_repo,
            viewer=viewer,
        )

    repo_registry: MappingProxyType[str, _RepoContext] = MappingProxyType(contexts_map)
    primary_ctx = repo_registry[default_repo_id]
    portfolio_runtime = [ctx.portfolio_runtime_item() for ctx in repo_registry.values()]

    _SCOPE_VARY_HEADERS = ("Authorization", "X-CNS-Scopes")

    def _merge_vary_headers(*parts: str | tuple[str, ...] | None) -> str:
        out: list[str] = []
        seen: set[str] = set()
        for part in parts:
            if not part:
                continue
            items = part.split(",") if isinstance(part, str) else part
            for item in items:
                clean = str(item or "").strip()
                if not clean:
                    continue
                low = clean.lower()
                if low not in seen:
                    seen.add(low)
                    out.append(clean)
        return ", ".join(out)

    def _recall_graph_cache_sig(
        target_ctx: Any,
        cns_recall_mod: Any,
        *,
        viewer: Any = None,
        bypass_memo: bool = True,
    ) -> str | None:
        """Compute a stat-only cache signature for ``/api/recall/graph`` covering live disk privacy, mounts, sidecars, and recall DBs."""
        repo_root = target_ctx.repo_root
        repo_sig = target_ctx._compute_repo_snapshot_sig(viewer=viewer, bypass_memo=bypass_memo)
        if repo_sig is None:
            return None
        parts: list[str] = [f"repo:{repo_sig}"]
        try:
            db_path = cns_recall_mod.recall_index_path(repo_root)
            db_candidates = [db_path, db_path.parent / f"{db_path.name}-wal"]
        except Exception:  # noqa: BLE001
            return None
        for p in db_candidates:
            try:
                st = p.stat()
                parts.append(f"{p.name}:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                parts.append(f"{p.name}:0:0")
        for local_name in (".cns-local", ".eos-local"):
            ldir = repo_root / local_name
            m_file = ldir / "mounts.json"
            try:
                st = m_file.stat()
                parts.append(f"{local_name}/mounts.json:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                parts.append(f"{local_name}/mounts.json:0:0")
            try:
                if ldir.is_dir():
                    for entry in sorted(ldir.iterdir()):
                        if entry.name.startswith("storage_scopes_") and entry.name.endswith(".json"):
                            st = entry.stat()
                            parts.append(f"{local_name}/{entry.name}:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                pass
            sdir = ldir / "recall_shards"
            try:
                if sdir.is_dir():
                    for entry in sorted(sdir.iterdir()):
                        if entry.name.endswith(".sqlite") or entry.name.endswith(".sqlite-wal"):
                            st = entry.stat()
                            parts.append(f"{local_name}/recall_shards/{entry.name}:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                pass
        return "|".join(parts)

    def _etag_matches(
        if_none_match: str | None,
        etag: str,
        *,
        viewer_clearance_hash: str | None = None,
    ) -> bool:
        raw_hdr = str(if_none_match or "").strip()
        if not raw_hdr or not etag:
            return False
        norm_etag = etag.strip()
        if norm_etag.startswith("W/"):
            norm_etag = norm_etag[2:].strip()
        norm_bare = norm_etag.strip('"')
        req_suffix = f"-{viewer_clearance_hash}" if viewer_clearance_hash else ""
        if req_suffix and not norm_bare.endswith(req_suffix):
            return False
        for tok in raw_hdr.split(","):
            cand = tok.strip()
            if cand == "*":
                if req_suffix:
                    continue
                return True
            if cand.startswith("W/"):
                cand = cand[2:].strip()
            cand_bare = cand.strip('"')
            if req_suffix and not cand_bare.endswith(req_suffix):
                continue
            if cand == norm_etag or cand_bare == norm_bare:
                return True
        return False

    def _client_accepts_gzip(accept_encoding: str | None) -> bool:
        raw = str(accept_encoding or "").strip().lower()
        if not raw:
            return False
        for part in raw.split(","):
            tok = part.strip()
            if not tok:
                continue
            enc, _, params = tok.partition(";")
            if enc.strip() == "gzip":
                if "q=0" in params.replace(" ", "") and "q=0." not in params.replace(" ", ""):
                    return False
                if "q=0.0" in params.replace(" ", ""):
                    return False
                return True
        return False

    def _invoke_control_endpoint(
        ctx: _RepoContext,
        handler: Any,
        fn_name: str,
        candidate_kwargs: dict[str, Any],
        fallback_action: str,
        fallback_payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Invoke a standalone ``cns_control`` helper if present, else ``execute_action``, handling errors."""
        fn = getattr(cns_control, fn_name, None)
        try:
            snap = ctx.get_snapshot(force=True)
            if callable(fn):
                sig = inspect.signature(fn)
                params = sig.parameters
                has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                call_kw = dict(candidate_kwargs)
                if has_varkw or "repo_root" in params:
                    call_kw["repo_root"] = ctx.repo_root
                if "epic_mod" in params or has_varkw:
                    call_kw["epic_mod"] = epic_mod
                if "snapshot" in params:
                    call_kw["snapshot"] = snap
                if not has_varkw:
                    call_kw = {k: v for k, v in call_kw.items() if k in params}
                if any(p.kind == inspect.Parameter.POSITIONAL_ONLY for p in params.values()) or (
                    "repo_root" not in params and not has_varkw
                ):
                    result = fn(ctx.repo_root, **{k: v for k, v in call_kw.items() if k != "repo_root"})
                else:
                    result = fn(**call_kw)
            else:
                result = cns_control.execute_action(
                    ctx.repo_root,
                    snap,
                    fallback_action,
                    fallback_payload,
                    epic_mod=epic_mod,
                )
        except cns_control.ControlError as exc:
            err_body: dict[str, Any] = {"error": exc.code, "message": str(exc), **exc.extra}
            if exc.code == "queue_rev_conflict":
                ctx.invalidate_cache()
                err_body["snapshot"] = ctx.get_snapshot(force=True)
            handler._send_json(exc.status, err_body)
            return None
        except epic_mod.CardClaimedError as exc:
            handler._send_json(
                409,
                {
                    "error": "card_claimed_by_agent",
                    "message": str(exc),
                    "card_id": exc.card_id,
                    "claimed_by": exc.agent,
                },
            )
            return None
        except cns_privacy.PrivacyPolicyError as exc:
            handler._send_json(
                400,
                {
                    "error": exc.decision,
                    "message": str(exc),
                    "details": exc.details,
                },
            )
            return None
        except epic_mod.CnsError as exc:
            handler._send_json(400, {"error": "cns_error", "message": str(exc)})
            return None
        ctx.invalidate_cache()
        fresh = ctx.get_snapshot(force=True)
        handler._send_json(200, {"ok": True, "result": result, "snapshot": fresh})
        return result

    def _call_with_accepted_kwargs(fn: Any, candidate_kwargs: dict[str, Any]) -> Any:
        sig = inspect.signature(fn)
        params = sig.parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if has_varkw:
            return fn(**candidate_kwargs)
        filtered = {k: v for k, v in candidate_kwargs.items() if k in params}
        return fn(**filtered)

    def _repo_applications_access(ctx: _RepoContext) -> tuple[bool, bool]:
        cfg = cns_config.load_repo_config(ctx.config_path, repo_root=ctx.repo_root)
        team_cfg = cns_config.load_team_config(cfg)
        ident = cns_config.resolve_local_identity(ctx.repo_root, cfg)
        actor_role = str(ident.get("role") or ("leader" if team_cfg.get("mode") != "multi_user" else "unknown")).strip().lower()
        is_leader = (team_cfg.get("mode") != "multi_user") or bool(cns_config.can_manage_team(actor_role))
        apps_enabled = False
        if cns_community is not None:
            try:
                apps_enabled = bool(cns_community.load_community_config(ctx.repo_root).get("applications_enabled", False))
            except Exception:  # noqa: BLE001
                apps_enabled = False
        return (apps_enabled, is_leader)

    def _collect_templates_payload(ctx: _RepoContext) -> dict[str, Any]:
        if cns_blueprints is None:
            return {"ok": True, "templates": [], "blueprints": []}
        templates_out: list[dict[str, Any]] = []
        for summary in cns_blueprints.list_card_templates(repo_root=ctx.repo_root):
            item = dict(summary)
            try:
                full_tpl = cns_blueprints.load_card_template(item["name"], repo_root=ctx.repo_root)
                item.update({
                    "status": str(full_tpl.get("status") or "todo"),
                    "severity": full_tpl.get("severity"),
                    "awaiting": full_tpl.get("awaiting"),
                    "question": full_tpl.get("question"),
                    "vars": dict(full_tpl.get("vars") or {}) if isinstance(full_tpl.get("vars"), dict) else {},
                    "scope": str(full_tpl.get("scope") or "").strip(),
                    "acceptance": str(full_tpl.get("acceptance") or "").strip(),
                    "key_facts": str(full_tpl.get("key_facts") or "").strip(),
                    "extra_meta": dict(full_tpl.get("extra_meta") or {}) if isinstance(full_tpl.get("extra_meta"), dict) else {},
                })
            except Exception:  # noqa: BLE001
                pass
            templates_out.append(item)
        blueprints_out = cns_blueprints.list_blueprints(repo_root=ctx.repo_root)
        return {"ok": True, "templates": templates_out, "blueprints": blueprints_out}

    def _is_path_in_private_scope(
        target_ctx: _RepoContext,
        resolved_doc: Path,
        *,
        viewer: Any = None,
    ) -> bool:
        """Fail-closed check whether ``resolved_doc`` is outside ``viewer``'s scope (or non-public when ``viewer is None``)."""
        try:
            res_doc = resolved_doc.resolve()
        except OSError:
            return True
        try:
            import cns_storage_git as _site_storage_git  # noqa: PLC0415

            eff_viewer: Any = None
            if viewer is not None:
                eff_viewer, _ = target_ctx._resolve_eff_viewer(viewer)
                doc_eff_scope = "public"
            policy = cns_privacy.load_privacy_policy(target_ctx.repo_root)
            if cns_privacy._is_under_private_storage(res_doc, target_ctx.repo_root, policy):
                if eff_viewer is None:
                    return True
                doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, "local_private")
                if not _viewer_can_see_scope(eff_viewer, doc_eff_scope):
                    return True
            scfg = cns_config.load_streams_config(
                base_config_path=target_ctx.config_path,
                extra_config_path=target_ctx.extra_streams_path,
                repo_root=target_ctx.repo_root,
            )
            cfg_streams = list(cns_privacy._load_all_configured_streams(target_ctx.repo_root))
            all_streams = (
                list(scfg.get("streams") or [])
                + cfg_streams
                + list(cns_privacy.list_private_streams(target_ctx.repo_root))
            )
            for st_entry in all_streams:
                if not isinstance(st_entry, dict):
                    continue
                st_vis_raw = st_entry.get("_normalized_visibility")
                if st_vis_raw is None:
                    st_vis_raw = st_entry.get("visibility")
                st_vis = str(st_vis_raw or "").strip().lower() if st_vis_raw is not True else "private"
                st_scope_raw = str(st_entry.get("scope_id") or "").strip().lower()
                st_is_iso = cns_privacy._is_isolated_visibility(st_vis)
                is_non_public_st = bool(
                    _meta_flag_truthy(st_entry.get("private"))
                    or _meta_flag_truthy(st_entry.get("is_private"))
                    or _meta_flag_truthy(st_entry.get("local_private"))
                    or (st_vis and st_vis != "public")
                    or (st_scope_raw and st_scope_raw != "public")
                )
                if not is_non_public_st:
                    continue
                cand_paths: list[str] = []
                if st_entry.get("path"):
                    cand_paths.append(str(st_entry["path"]))
                if isinstance(st_entry.get("paths"), list):
                    cand_paths.extend(str(x) for x in st_entry["paths"] if str(x or "").strip())
                if st_entry.get("epic_dir"):
                    cand_paths.append(str(st_entry["epic_dir"]))
                for raw_sp in cand_paths:
                    raw_sp = raw_sp.strip()
                    if not raw_sp:
                        continue
                    priv_p = Path(raw_sp).expanduser()
                    if not priv_p.is_absolute():
                        priv_p = target_ctx.repo_root / priv_p
                    try:
                        priv_res = priv_p.resolve()
                    except OSError:
                        return True
                    if res_doc == priv_res or res_doc.is_relative_to(priv_res):
                        if eff_viewer is None:
                            return True
                        st_scope = _effective_stream_entry_scope(st_entry)
                        doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, st_scope)
                        if not _viewer_can_see_scope(eff_viewer, doc_eff_scope):
                            return True

            # Always fold configured mount default_scope floors directly onto res_doc
            # (even when EPIC.md is absent or the requested file does not exist).
            repo_res = target_ctx.repo_root.resolve()
            mnt_ok_doc, mount_roots_doc = _load_mount_scope_roots(target_ctx.repo_root)
            if not mnt_ok_doc:
                return True
            else:
                for mr_doc, m_scope_doc in mount_roots_doc:
                    if _mount_root_applies(repo_res, res_doc, mr_doc, _site_storage_git):
                        if eff_viewer is None:
                            return True
                        doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, m_scope_doc)
                        if not _viewer_can_see_scope(eff_viewer, doc_eff_scope):
                            return True

            # Check sidecar scope map (exact path + ancestor epic sidecars) up to repo_root.
            sc_ok_doc = True
            sidecar_map_doc: dict[str, str] = {}
            if res_doc.is_relative_to(repo_res):
                sc_ok_doc, sidecar_map_doc = _load_merged_sidecar_scope_map(repo_res)
                if not sc_ok_doc:
                    return True

            # Check owning epic directories and ancestor epic sidecars up to repo_root
            cur = res_doc if res_doc.is_dir() else res_doc.parent
            checked_nearest_epic_md = False
            while cur.is_relative_to(repo_res):
                if sidecar_map_doc:
                    if cur == repo_res:
                        anc_sidecar_keys: tuple[str, ...] = ("EPIC.md", "_cns/EPIC.md", "_eos/EPIC.md")
                    else:
                        cur_rel = cur.relative_to(repo_res).as_posix()
                        anc_sidecar_keys = (
                            cur_rel,
                            f"{cur_rel}/EPIC.md",
                            f"{cur_rel}/_cns/EPIC.md",
                            f"{cur_rel}/_eos/EPIC.md",
                        )
                    for sc_key in anc_sidecar_keys:
                        sc_anc = _sidecar_scope_lookup(sidecar_map_doc, sc_key)
                        if sc_anc and sc_anc != "public":
                            if eff_viewer is None:
                                return True
                            doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, sc_anc)
                            if not _viewer_can_see_scope(eff_viewer, doc_eff_scope):
                                return True
                ep_md_cands = (
                    (
                        cns_config.resolve_epic_meta_dir(cur) / "EPIC.md",
                        cur / "_cns" / "EPIC.md",
                        cur / "_eos" / "EPIC.md",
                    )
                    if cur == repo_res
                    else (
                        cns_config.resolve_epic_meta_dir(cur) / "EPIC.md",
                        cur / "_cns" / "EPIC.md",
                        cur / "_eos" / "EPIC.md",
                        cur / "EPIC.md",
                    )
                )
                has_symlink_ep_md = _has_symlink_epic_meta_dir(cur) or any(cand.is_symlink() for cand in ep_md_cands)
                epic_md = next((cand for cand in ep_md_cands if cand.is_file()), None)
                is_cur_epic = has_symlink_ep_md or (epic_md is not None) or (
                    cur != repo_res and _is_discoverable_epic_dir(cur)
                )
                if is_cur_epic and not checked_nearest_epic_md:
                    if has_symlink_ep_md:
                        return True
                    ep_is_priv_dir = (
                        cns_privacy.is_epic_in_private_stream(target_ctx.repo_root, cur)
                        or cns_control._is_private_epic_dir(target_ctx.repo_root, cur)
                    )
                    if epic_md is not None:
                        ep_fm, _ = cns_privacy._split_card_front_matter(epic_md)
                        if not isinstance(ep_fm, dict):
                            return True
                        ep_is_priv_doc, ep_scope = _resolve_epic_stream_scope(
                            target_ctx.repo_root,
                            cur,
                            ep_fm,
                            configured_streams=cfg_streams,
                            mount_scope_roots=mount_roots_doc,
                            mount_scope_ok=mnt_ok_doc,
                        )
                        if ep_is_priv_dir:
                            ep_scope = _site_storage_git._clamp_boundary_scope(ep_scope, "local_private")
                            ep_is_priv_doc = True
                        if ep_is_priv_doc or ep_scope != "public":
                            if eff_viewer is None:
                                return True
                            if ep_scope == _SCOPE_CONFLICT:
                                return True
                            if ep_is_priv_doc and ep_scope in ("public", "repo_private"):
                                ep_scope = "local_private"
                            doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, ep_scope)
                            if not _viewer_can_see_scope(eff_viewer, doc_eff_scope):
                                return True
                    elif ep_is_priv_dir:
                        if eff_viewer is None:
                            return True
                        doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, "local_private")
                        if not _viewer_can_see_scope(eff_viewer, doc_eff_scope):
                            return True
                    if has_symlink_ep_md or epic_md is not None:
                        checked_nearest_epic_md = True
                if cur == repo_res:
                    break
                cur = cur.parent

            if (res_doc.is_file() or res_doc.is_symlink()) and res_doc.suffix.lower() in (".md", ".markdown"):
                if res_doc.is_symlink():
                    return True
                if eff_viewer is None:
                    if _is_private_visibility_card_file(res_doc, include_repo_private=True):
                        return True
                    fm, _ = cns_privacy._split_card_front_matter(res_doc)
                    doc_scope = _clamp_meta_explicit_scope(fm)
                    if doc_scope != "public":
                        return True
                    if streams._is_epic_meta_private(fm) or cns_privacy.card_matches_private_policy(
                        card_meta=fm,
                        policy=policy,
                        repo_root=target_ctx.repo_root,
                    ):
                        return True
                else:
                    fm, _ = cns_privacy._split_card_front_matter(res_doc)
                    if not isinstance(fm, dict):
                        return True
                    file_policy_lp = bool(
                        cns_privacy.card_has_local_private_policy(fm, target_ctx.repo_root, policy=policy)
                    )
                    file_matches_pol = bool(
                        cns_privacy.card_matches_private_policy(
                            card_meta=fm,
                            policy=policy,
                            repo_root=target_ctx.repo_root,
                        )
                    )
                    file_scope = _clamp_meta_explicit_scope(fm)
                    if _is_private_visibility_card_file(res_doc, include_repo_private=False) and file_scope in ("public", "repo_private"):
                        file_scope = "local_private"
                    doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, file_scope)
                    if res_doc.is_relative_to(repo_res) and sidecar_map_doc:
                        rel_posix_fm = res_doc.relative_to(repo_res).as_posix()
                        sc_rec_fm = _sidecar_scope_lookup(sidecar_map_doc, rel_posix_fm)
                        if sc_rec_fm and sc_rec_fm != "public":
                            doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, sc_rec_fm)
                    if doc_eff_scope in ("public", "repo_private") and file_policy_lp:
                        doc_eff_scope = "local_private"
                    elif file_matches_pol and doc_eff_scope == "public":
                        doc_eff_scope = "repo_private"
                    if not _viewer_can_see_scope(eff_viewer, doc_eff_scope):
                        return True

            if res_doc.is_relative_to(repo_res) and sidecar_map_doc:
                rel_posix = res_doc.relative_to(repo_res).as_posix()
                sc_rec = _sidecar_scope_lookup(sidecar_map_doc, rel_posix)
                if sc_rec and sc_rec != "public":
                    if eff_viewer is None:
                        return True
                    doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, sc_rec)
            if eff_viewer is not None:
                return not _viewer_can_see_scope(eff_viewer, doc_eff_scope)
        except Exception:  # noqa: BLE001 — fail closed on privacy config/parse errors
            return True
        return False

    def _card_access_forbidden_reason(
        target_ctx: _RepoContext,
        epic_id: str,
        card_id: str,
        *,
        exclude_private: bool | None = None,
        viewer: Any = None,
    ) -> str | None:
        eff_viewer: Any = None
        if viewer is not None:
            eff_viewer, eff_bin_excl = target_ctx._resolve_eff_viewer(viewer)
            eff_excl = bool(eff_bin_excl if exclude_private is None else (exclude_private or eff_bin_excl))
        else:
            eff_excl = target_ctx.exclude_private if exclude_private is None else bool(exclude_private)
        if not eff_excl and eff_viewer is None:
            return None
        clean_epic = str(epic_id or "").strip()
        clean_card = str(card_id or "").strip()
        if any(ch in clean_card for ch in ("\\", "..", "\x00")) or any(ch in clean_epic for ch in ("\\", "..", "\x00")):
            return "Access to private card refused."
        if "/" in clean_card:
            if clean_card.count("/") != 1 or clean_card.startswith("/") or clean_card.endswith("/"):
                return "Access to private card refused."
            ep_part, card_part = clean_card.split("/", 1)
            ep_part = ep_part.strip()
            card_part = card_part.strip()
            if not ep_part or not card_part:
                return "Access to private card refused."
            card_reason = _card_access_forbidden_reason(
                target_ctx, ep_part, card_part, exclude_private=exclude_private, viewer=eff_viewer
            )
            if card_reason:
                return card_reason
            if not clean_epic:
                return None
        tok_epic = cns_board._normalize_epic_token(clean_epic) if clean_epic else ""
        norm_ep = clean_epic.replace("\\", "/").lstrip("/") if clean_epic else ""
        while norm_ep.startswith("./"):
            norm_ep = norm_ep[2:]
        norm_ep = norm_ep.rstrip("/")
        clean_epic_cf = clean_epic.casefold()
        tok_epic_cf = tok_epic.casefold()
        norm_ep_cf = norm_ep.casefold()
        clean_card_cf = clean_card.casefold()

        def _check_binary_priv_scope() -> str | None:
            try:
                priv_scope = streams.collect_private_board_scope(target_ctx.repo_root)
                priv_epics_cf = {
                    str(e).strip().casefold()
                    for e in (priv_scope.get("priv_epic_names") or ())
                    if str(e).strip()
                }
                priv_rels_cf = set()
                for _p in (priv_scope.get("priv_rel_paths") or ()):
                    _s = str(_p).strip().replace("\\", "/").lstrip("/")
                    while _s.startswith("./"):
                        _s = _s[2:]
                    _s = _s.rstrip("/").casefold()
                    if _s:
                        priv_rels_cf.add(_s)
                priv_uids_cf = {
                    str(u).strip().casefold()
                    for u in (priv_scope.get("priv_card_uids") or ())
                    if str(u).strip()
                }
                priv_cids_cf = {
                    str(c).strip().casefold()
                    for c in (priv_scope.get("priv_card_ids") or ())
                    if str(c).strip()
                }
                if clean_epic:
                    if (
                        clean_epic_cf in priv_epics_cf
                        or (tok_epic_cf and tok_epic_cf in priv_epics_cf)
                        or (
                            norm_ep_cf
                            and any(
                                norm_ep_cf == rel_p or norm_ep_cf.startswith(rel_p + "/")
                                for rel_p in priv_rels_cf
                            )
                        )
                    ):
                        return "Access to private stream card refused."
                if clean_card:
                    if clean_card_cf in priv_uids_cf:
                        return "Access to private card refused."
                    if tok_epic_cf and f"{tok_epic_cf}/{clean_card_cf}" in priv_uids_cf:
                        return "Access to private card refused."
                    if clean_epic_cf and f"{clean_epic_cf}/{clean_card_cf}" in priv_uids_cf:
                        return "Access to private card refused."
                    if not clean_epic and clean_card_cf in priv_cids_cf:
                        return "Access to private card refused."
            except Exception:  # noqa: BLE001 — fail closed on privacy scope errors
                return "Access to private card refused."
            return None

        if eff_viewer is None:
            bin_reason = _check_binary_priv_scope()
            if bin_reason:
                return bin_reason
        if not clean_epic:
            if eff_viewer is not None and eff_excl:
                return _check_binary_priv_scope()
            return None
        ep_obj = None
        try:
            ep_obj = cns_control._resolve_epic_including_private(
                target_ctx.repo_root, tok_epic or clean_epic, epic_mod, snapshot=None
            )
        except cns_control.ControlError:
            ep_obj = None
        if ep_obj is None:
            try:
                snap_hint = target_ctx.get_snapshot(force=False, lite=True, viewer=eff_viewer) if eff_viewer is not None else target_ctx.get_snapshot(force=False, lite=True)
                ep_obj = cns_control._resolve_epic_including_private(
                    target_ctx.repo_root, tok_epic or clean_epic, epic_mod, snapshot=snap_hint
                )
            except cns_control.ControlError:
                ep_obj = None
        if ep_obj is None:
            try:
                all_streams = cns_privacy._load_all_configured_streams(target_ctx.repo_root)
                policy = cns_privacy.load_privacy_policy(target_ctx.repo_root)
                for cand_ep in cns_privacy._discover_epic_dirs_for_privacy(
                    target_ctx.repo_root, all_streams, policy
                ):
                    cand_cf = cand_ep.name.casefold()
                    if (clean_epic_cf and cand_cf == clean_epic_cf) or (tok_epic_cf and cand_cf == tok_epic_cf):
                        ep_obj = epic_mod.load_epic(cand_ep)
                        break
            except Exception:  # noqa: BLE001
                ep_obj = None
        if ep_obj is None:
            if eff_viewer is not None and eff_excl:
                return _check_binary_priv_scope()
            return None
        ep_res = ep_obj.root.resolve()
        if eff_viewer is not None:
            if _is_path_in_private_scope(target_ctx, ep_res, viewer=eff_viewer):
                return "Access to private stream card refused."
            if clean_card:
                if any(ch in clean_card for ch in ("/", "\\", "..", "\x00")):
                    return "Access to private card refused."
                meta_dir = cns_config.resolve_epic_meta_dir(ep_obj.root)
                for sub_dir in (ep_obj.work, meta_dir / "archive", meta_dir / "trash"):
                    card_file = (sub_dir / f"{clean_card}.md").resolve()
                    if not card_file.is_relative_to(ep_res) or _is_path_in_private_scope(
                        target_ctx, card_file, viewer=eff_viewer
                    ):
                        return "Access to private card refused."
            return None
        if _is_path_in_private_scope(target_ctx, ep_res) or cns_privacy.is_epic_in_private_stream(target_ctx.repo_root, ep_res):
            return "Access to private stream card refused."
        if clean_card:
            if any(ch in clean_card for ch in ("/", "\\", "..", "\x00")):
                return "Access to private card refused."
            meta_dir = cns_config.resolve_epic_meta_dir(ep_obj.root)
            for sub_dir in (ep_obj.work, meta_dir / "archive", meta_dir / "trash"):
                card_file = (sub_dir / f"{clean_card}.md").resolve()
                if not card_file.is_relative_to(ep_res) or _is_path_in_private_scope(target_ctx, card_file):
                    return "Access to private card refused."
        return None

    def _collect_cards_lifecycle_payload(
        target_ctx: _RepoContext,
        *,
        exclude_private: bool | None = None,
        viewer: Any = None,
    ) -> dict[str, Any]:
        if cns_card_lifecycle is None:
            return {"ok": False, "archived": [], "trashed": [], "archived_count": 0, "trashed_count": 0}
        _eff_v_cl, eff_bin_excl_cl = target_ctx._resolve_eff_viewer(viewer)
        eff_excl = bool(eff_bin_excl_cl if exclude_private is None else (exclude_private or eff_bin_excl_cl))
        archived_all: list[dict[str, Any]] = []
        trashed_all: list[dict[str, Any]] = []
        em = target_ctx.epic_mod
        iter_fn = getattr(em, "_iter_repo_epics_for_board", None)
        epics = iter_fn(target_ctx.repo_root) if callable(iter_fn) else []
        for ep in epics:
            try:
                if (
                    (eff_excl and not _eff_v_cl.can_see("local_private") and cns_privacy.is_epic_in_private_stream(target_ctx.repo_root, ep.root))
                    or _is_path_in_private_scope(target_ctx, ep.root.resolve(), viewer=_eff_v_cl)
                ):
                    continue
            except Exception:  # noqa: BLE001 — fail closed on privacy checks
                continue
            try:
                arch_rows = cns_card_lifecycle.list_archived_cards(target_ctx.repo_root, ep.root)
            except Exception:  # noqa: BLE001
                arch_rows = []
            for row in arch_rows:
                if not isinstance(row, dict):
                    continue
                cid = str(row.get("id") or "").strip()
                if (
                    (bool(row.get("is_private")) and not _eff_v_cl.can_see("local_private"))
                    or _card_access_forbidden_reason(target_ctx, ep.name, cid, exclude_private=eff_excl, viewer=_eff_v_cl)
                ):
                    continue
                item = dict(row)
                item["epic_id"] = ep.name
                item["uid"] = f"{ep.name}/{cid}"
                archived_all.append(item)
            try:
                trash_rows = cns_card_lifecycle.list_trashed_cards(target_ctx.repo_root, ep.root)
            except Exception:  # noqa: BLE001
                trash_rows = []
            for row in trash_rows:
                if not isinstance(row, dict):
                    continue
                cid = str(row.get("id") or "").strip()
                if (
                    (bool(row.get("is_private")) and not _eff_v_cl.can_see("local_private"))
                    or _card_access_forbidden_reason(target_ctx, ep.name, cid, exclude_private=eff_excl, viewer=_eff_v_cl)
                ):
                    continue
                item = dict(row)
                item["epic_id"] = ep.name
                item["uid"] = f"{ep.name}/{cid}"
                trashed_all.append(item)
        return {
            "ok": True,
            "archived": archived_all,
            "trashed": trashed_all,
            "archived_count": len(archived_all),
            "trashed_count": len(trashed_all),
        }

    def _collect_worktree_bindings(
        target_ctx: _RepoContext,
    ) -> dict[str, Any]:
        pub_snap = target_ctx.get_snapshot(force=False, lite=True)
        pub_items = [it for it in (pub_snap.get("items") or []) if isinstance(it, dict) and it.get("item_kind") == "card"]
        public_cards_by_uid: dict[str, dict[str, Any]] = {}
        public_cards_by_id: dict[str, list[dict[str, Any]]] = {}
        cards_by_wt: dict[str, dict[str, Any]] = {}
        cards_by_branch: dict[str, dict[str, Any]] = {}
        all_card_statuses: dict[str, str] = {}
        all_card_worktrees: dict[str, str] = {}
        private_wt_paths: set[str] = set()
        private_branches: set[str] = set()
        private_card_ids: set[str] = set()
        private_epic_ids: set[str] = set()

        def _scan_items(items_list: list[dict[str, Any]], *, is_public: bool) -> None:
            for it in items_list:
                uid = str(it.get("uid") or "").strip()
                cid = str(it.get("id") or "").strip()
                eid = str(it.get("epic_id") or "").strip()
                status = str(it.get("status") or "").strip().lower()
                if uid:
                    all_card_statuses[uid] = status
                if cid and cid not in all_card_statuses:
                    all_card_statuses[cid] = status
                wt_raw = ""
                br_raw = ""
                p_str = str(it.get("path") or "").strip()
                if p_str:
                    p_obj = Path(p_str)
                    if p_obj.is_file():
                        try:
                            c_obj = epic_mod.parse_card(p_obj)
                            wt_raw = str(c_obj.opt("worktree") or "").strip()
                            br_raw = str(c_obj.opt("branch") or "").strip()
                        except Exception:  # noqa: BLE001
                            pass
                if wt_raw:
                    try:
                        wt_norm = str(Path(wt_raw).expanduser().resolve())
                    except OSError:
                        wt_norm = wt_raw
                    if uid:
                        all_card_worktrees[uid] = wt_norm
                else:
                    wt_norm = ""
                if not is_public:
                    if wt_norm:
                        private_wt_paths.add(wt_norm)
                    if br_raw:
                        private_branches.add(br_raw)
                    if cid:
                        private_card_ids.add(cid)
                    if uid:
                        private_card_ids.add(uid)
                    if eid:
                        private_epic_ids.add(eid)
                if is_public:
                    info = {
                        "uid": uid,
                        "epic_id": eid,
                        "id": cid,
                        "title": str(it.get("title") or cid),
                        "status": status,
                        "claimed": bool(it.get("claimed", False)),
                        "claimed_by": str(it.get("claimed_by") or ""),
                    }
                    if uid:
                        public_cards_by_uid[uid] = info
                    if cid:
                        public_cards_by_id.setdefault(cid, []).append(info)
                    if wt_norm and wt_norm not in cards_by_wt:
                        cards_by_wt[wt_norm] = info
                    if br_raw and br_raw not in cards_by_branch:
                        cards_by_branch[br_raw] = info

        _scan_items(pub_items, is_public=True)
        public_epic_ids: set[str] = {
            str(e.get("id") or "").strip()
            for e in (pub_snap.get("epics") or [])
            if isinstance(e, dict) and str(e.get("id") or "").strip()
        } | {
            info["epic_id"]
            for info in public_cards_by_uid.values()
            if info.get("epic_id")
        }
        if target_ctx.exclude_private:
            try:
                full_snap = streams.collect_repo_snapshot(
                    target_ctx.repo_root,
                    config_path=target_ctx.config_path,
                    extra_streams_path=target_ctx.extra_streams_path,
                    exclude_private=False,
                    epic_mod=epic_mod,
                    lite=True,
                    include_post_upgrade_notice=False,
                )
                priv_items = [
                    it for it in (full_snap.get("items") or [])
                    if isinstance(it, dict) and it.get("item_kind") == "card" and str(it.get("uid") or "") not in public_cards_by_uid
                ]
                _scan_items(priv_items, is_public=False)
                private_epic_ids.difference_update(public_epic_ids)
            except Exception:  # noqa: BLE001
                pass

        active_presence_wts: list[str] = []
        try:
            for prow in cns_board.list_presence(target_ctx.repo_root, include_inactive=False):
                if not isinstance(prow, dict):
                    continue
                p_wt = str(prow.get("worktree") or "").strip()
                if p_wt:
                    active_presence_wts.append(p_wt)
                p_ep = str(prow.get("epic") or "").strip()
                p_cid = str(prow.get("card") or "").strip()
                if p_wt and p_cid:
                    p_uid = f"{p_ep}/{p_cid}" if p_ep else p_cid
                    if p_uid in public_cards_by_uid:
                        try:
                            norm_pwt = str(Path(p_wt).expanduser().resolve())
                        except OSError:
                            norm_pwt = p_wt
                        cards_by_wt.setdefault(norm_pwt, public_cards_by_uid[p_uid])
        except Exception:  # noqa: BLE001
            pass

        return {
            "public_cards_by_uid": public_cards_by_uid,
            "public_cards_by_id": public_cards_by_id,
            "cards_by_wt": cards_by_wt,
            "cards_by_branch": cards_by_branch,
            "all_card_statuses": all_card_statuses,
            "all_card_worktrees": all_card_worktrees,
            "active_presence_wts": active_presence_wts,
            "private_wt_paths": private_wt_paths,
            "private_branches": private_branches,
            "private_card_ids": private_card_ids,
            "private_epic_ids": private_epic_ids,
        }

    def _sanitize_attempt_record(rec: dict[str, Any]) -> dict[str, Any]:
        def _clean_str(val: Any, limit: int | None = None) -> str:
            txt = str(val or "").strip()
            if not txt:
                return ""
            if cns_rewind is not None:
                txt = cns_rewind.strip_host_paths(txt)
                txt, _ = cns_rewind.redact_secret_text(txt)
            txt = re.sub(r"\.(?:cns|eos)-local/[^\s)'\"]+", "[local-archive]", txt)
            if limit is not None and len(txt) > limit:
                txt = txt[: limit - 1] + "…"
            return txt

        raw_ds = rec.get("diffstat") if isinstance(rec.get("diffstat"), dict) else {}
        diffstat = {
            "files_changed": int(raw_ds.get("files_changed") or 0),
            "insertions": int(raw_ds.get("insertions") or 0),
            "deletions": int(raw_ds.get("deletions") or 0),
            "untracked_files": int(raw_ds.get("untracked_files") or 0),
            "one_line": _clean_str(raw_ds.get("one_line") or "", limit=120),
        }
        files_out: list[str] = []
        raw_files = rec.get("files_touched") if isinstance(rec.get("files_touched"), list) else []
        for f_item in raw_files[:10]:
            f_str = _clean_str(f_item, limit=180)
            if f_str and ".cns-local" not in f_str and ".eos-local" not in f_str and "[local-archive]" not in f_str:
                files_out.append(f_str)
        rli = rec.get("retry_loop_info") if isinstance(rec.get("retry_loop_info"), dict) else {}
        return {
            "claim_epoch": int(rec.get("claim_epoch") or 0),
            "ts": str(rec.get("ts") or rec.get("archived_at") or ""),
            "branch": _clean_str(rec.get("branch") or "", limit=160),
            "base_ref": _clean_str(rec.get("base_ref") or rec.get("pre_claim_ref") or "", limit=120),
            "failure_category": str(rec.get("failure_category") or "manual_rewind"),
            "reason": _clean_str(rec.get("reason") or "", limit=280),
            "diffstat": diffstat,
            "files_touched": files_out,
            "negative_memory": _clean_str(rec.get("negative_memory_entry") or rec.get("negative_memory") or "", limit=600),
            "retry_loop_detected": bool(rli.get("detected", False) or rli.get("retry_loop_detected", False)),
        }

    def _validate_safe_git_ref(ref_val: str | None) -> str | None:
        if ref_val is None:
            return None
        s = str(ref_val).strip()
        if not s:
            return None
        if s.startswith("-") or ".." in s or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in s):
            raise ValueError("Invalid target_branch reference")
        return s

    def _collect_worktrees_payload(
        target_ctx: _RepoContext,
        *,
        target_branch: str | None = None,
    ) -> dict[str, Any]:
        if cns_worktree is None:
            return {
                "ok": True,
                "worktrees": [],
                "summary": {"total": 0, "linked": 0, "dirty": 0, "unmerged": 0, "split_brain": 0, "gc_eligible": 0},
                "target_branch": target_branch or "",
                "writable": target_ctx.writable,
            }
        bindings = _collect_worktree_bindings(target_ctx)
        raw_wts = cns_worktree.discover_worktrees(target_ctx.repo_root, target_branch=target_branch)
        gc_preview = cns_worktree.gc_worktrees(
            target_ctx.repo_root,
            card_statuses=bindings["all_card_statuses"],
            active_presence_worktrees=bindings["active_presence_wts"],
            target_branch=target_branch,
            confirm=False,
            card_worktrees=bindings["all_card_worktrees"],
        )
        eligible_paths = {str(e.get("path") or "") for e in (gc_preview.get("eligible") or []) if isinstance(e, dict)}
        skip_reasons = {
            str(s.get("path") or ""): str(s.get("reason") or "")
            for s in (gc_preview.get("skipped") or [])
            if isinstance(s, dict)
        }

        out_wts: list[dict[str, Any]] = []
        linked_cnt = 0
        dirty_cnt = 0
        unmerged_cnt = 0
        split_brain_cnt = 0
        gc_eligible_cnt = 0
        eff_target_branch = target_branch or ""

        for wt in raw_wts:
            if not isinstance(wt, dict):
                continue
            wt_path = str(wt.get("path") or "")
            is_primary = bool(wt.get("is_primary"))
            is_linked = bool(wt.get("is_linked"))
            is_bare = bool(wt.get("bare"))
            is_dirty = bool(wt.get("is_dirty"))
            is_prunable = bool(wt.get("prunable"))
            split_brain = bool(wt.get("split_brain_eos_diff"))
            if wt.get("target_branch") and not eff_target_branch:
                eff_target_branch = str(wt["target_branch"])

            if is_primary or is_bare:
                merge_res = {"merged": True, "method": "primary" if is_primary else "bare"}
                merge_status = "primary" if is_primary else "bare"
            elif is_prunable and not wt.get("exists"):
                merge_res = {"merged": True, "method": "prunable"}
                merge_status = "prunable"
            else:
                merge_res = cns_worktree.verify_branch_merged(
                    target_ctx.repo_root,
                    wt_path,
                    branch=wt.get("branch"),
                    head_sha=wt.get("head_sha"),
                    target_branch=target_branch,
                )
                if is_dirty:
                    merge_status = "dirty"
                elif merge_res.get("merged"):
                    merge_status = "clean_merged"
                else:
                    merge_status = "unmerged"

            if is_linked:
                linked_cnt += 1
                if is_dirty:
                    dirty_cnt += 1
                elif not merge_res.get("merged"):
                    unmerged_cnt += 1
                if split_brain:
                    split_brain_cnt += 1

            gc_ok = wt_path in eligible_paths
            if gc_ok:
                gc_eligible_cnt += 1

            bound_card = bindings["cards_by_wt"].get(wt_path)
            if bound_card is None and wt.get("branch"):
                br_str = str(wt["branch"])
                bound_card = bindings["cards_by_branch"].get(br_str)
                if bound_card is None and "/" in br_str:
                    parts = [p for p in br_str.split("/") if p]
                    if len(parts) >= 2:
                        cand_uid = f"{parts[-2]}/{parts[-1]}"
                        bound_card = bindings["public_cards_by_uid"].get(cand_uid)
                    if bound_card is None:
                        cands = bindings["public_cards_by_id"].get(parts[-1]) or []
                        if len(cands) == 1:
                            bound_card = cands[0]

            try:
                wt_p = Path(wt_path)
                display_path = (
                    "."
                    if wt_p == target_ctx.repo_root
                    else (
                        str(wt_p.relative_to(target_ctx.repo_root))
                        if wt_p.is_relative_to(target_ctx.repo_root)
                        else wt_p.name
                    )
                )
            except Exception:  # noqa: BLE001
                display_path = Path(wt_path).name or wt_path

            head_sha = str(wt.get("head_sha") or "")
            raw_branch = str(wt.get("branch") or "")
            try:
                wt_path_norm = str(Path(wt_path).expanduser().resolve()) if wt_path else ""
            except OSError:
                wt_path_norm = wt_path
            raw_skip_reason = "" if gc_ok else skip_reasons.get(wt_path, "")
            is_private_wt = bool(
                target_ctx.exclude_private
                and (
                    wt_path in bindings["private_wt_paths"]
                    or (wt_path_norm and wt_path_norm in bindings["private_wt_paths"])
                    or (raw_branch and raw_branch in bindings["private_branches"])
                    or any(
                        priv_cid and (priv_cid in raw_branch or priv_cid in display_path)
                        for priv_cid in bindings["private_card_ids"]
                    )
                    or any(
                        tok and re.search(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])", raw_skip_reason)
                        for tok in (bindings["private_card_ids"] | bindings.get("private_epic_ids", set()))
                    )
                )
            )
            dirty_eos_out = (
                []
                if target_ctx.exclude_private
                else [str(x) for x in (wt.get("dirty_eos_files") or [])[:15]]
            )
            skip_reason_out = raw_skip_reason
            if is_private_wt:
                wt_path_out = "[private-worktree]"
                display_path_out = "[private-worktree]"
                branch_out = "[private-branch]"
                bound_card_out = None
                lock_reason_out = ""
                if skip_reason_out:
                    skip_reason_out = skip_reason_out.split(":", 1)[0]
            else:
                wt_path_out = wt_path
                display_path_out = display_path
                branch_out = raw_branch
                bound_card_out = bound_card
                lock_reason_out = str(wt.get("lock_reason") or "")
            out_wts.append({
                "path": wt_path_out,
                "display_path": display_path_out,
                "exists": bool(wt.get("exists", True)),
                "is_primary": is_primary,
                "is_linked": is_linked,
                "provider": str(wt.get("provider") or "manual"),
                "branch": branch_out,
                "head_sha": head_sha,
                "head_short": head_sha[:10] if head_sha else "",
                "detached": bool(wt.get("detached", False)),
                "locked": bool(wt.get("locked", False)),
                "lock_reason": lock_reason_out,
                "prunable": is_prunable,
                "dirty_files": int(wt.get("dirty_files") or 0),
                "is_dirty": is_dirty,
                "ahead_commits": int(wt.get("ahead_commits") or 0),
                "target_branch": str(wt.get("target_branch") or eff_target_branch),
                "split_brain_eos_diff": split_brain,
                "dirty_eos_files": dirty_eos_out,
                "active_git_op": wt.get("active_git_op"),
                "merge_status": merge_status,
                "merge_method": str(merge_res.get("method") or ""),
                "merged": bool(merge_res.get("merged", False)),
                "gc_eligible": gc_ok,
                "gc_skip_reason": skip_reason_out,
                "bound_card": bound_card_out,
            })

        return {
            "ok": True,
            "worktrees": out_wts,
            "summary": {
                "total": len(out_wts),
                "linked": linked_cnt,
                "dirty": dirty_cnt,
                "unmerged": unmerged_cnt,
                "split_brain": split_brain_cnt,
                "gc_eligible": gc_eligible_cnt,
            },
            "target_branch": eff_target_branch,
            "writable": target_ctx.writable,
        }

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # pragma: no cover
            return

        def _resolve_request_viewer(
            self,
            ctx: _RepoContext,
            qs: dict[str, list[str]] | None = None,
        ) -> tuple[Any, bool]:
            """Intersect optional ``X-CNS-Scopes``, ``?scopes=``, and ``?exclude_private=`` strictly with ``ctx.viewer`` (never widens).

            Raises ``ValueError`` when any scope token in ``X-CNS-Scopes`` or ``?scopes=`` is invalid.
            """
            has_hdr = hasattr(self, "headers") and self.headers is not None and "X-CNS-Scopes" in self.headers
            raw_hdr = (
                str(self.headers.get("X-CNS-Scopes") or "").strip()
                if has_hdr
                else ""
            )
            raw_ep = (qs.get("exclude_private") or [""])[0].strip().lower() if qs is not None else ""
            has_qs_scopes = qs is not None and "scopes" in qs
            raw_qs_scopes_list = [s for s in (qs.get("scopes") or []) if str(s or "").strip()] if qs is not None else []
            qs_scopes_arg: str | None = ",".join(raw_qs_scopes_list) if raw_qs_scopes_list else None

            eff_viewer = streams._resolve_viewer_context(
                viewer=ctx.viewer,
                exclude_private=True if (ctx.exclude_private or raw_ep in ("1", "true", "yes", "on")) else None,
                requested_scopes=raw_hdr or None,
            )
            if has_hdr and not [tok.strip() for tok in raw_hdr.split(",") if tok.strip()]:
                eff_viewer = eff_viewer.intersect_scopes(frozenset())
            if qs_scopes_arg is not None:
                eff_viewer = streams._resolve_viewer_context(
                    viewer=eff_viewer,
                    requested_scopes=qs_scopes_arg,
                )
            elif has_qs_scopes:
                eff_viewer = eff_viewer.intersect_scopes(frozenset())
            eff_excl = bool(
                eff_viewer.is_static_export
                or not (eff_viewer.can_see("local_private") and eff_viewer.can_see("repo_private"))
            )
            return eff_viewer, eff_excl

        def _resolve_request_viewer_or_400(
            self,
            ctx: _RepoContext,
            qs: dict[str, list[str]] | None = None,
            *,
            head_only: bool = False,
        ) -> tuple[Any, bool] | None:
            try:
                return self._resolve_request_viewer(ctx, qs)
            except ValueError as exc:
                self._send_json(
                    400,
                    {"ok": False, "error": "invalid_scopes", "message": str(exc)},
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return None

        def _send(
            self,
            status: int,
            content_type: str,
            body: bytes,
            *,
            head_only: bool = False,
            etag: str | None = None,
            cache_control: str = "no-store",
            content_disposition: str | None = None,
            vary: tuple[str, ...] | str | None = None,
            precompressed_gzip: bytes | None = None,
        ) -> None:
            payload = body
            compressed = False
            if (
                status not in (204, 304)
                and len(payload) > GZIP_MIN_BYTES
                and _client_accepts_gzip(self.headers.get("Accept-Encoding"))
            ):
                payload = (
                    precompressed_gzip
                    if precompressed_gzip is not None
                    else gzip.compress(payload, compresslevel=5)
                )
                compressed = True

            self.send_response(status)
            if content_type:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-EOS-Boot-Id", server_boot_id)
            if content_disposition:
                self.send_header("Content-Disposition", content_disposition)
            if etag:
                self.send_header("ETag", etag)
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            vary_val = _merge_vary_headers(
                vary,
                "Accept-Encoding" if (status not in (204, 304) and len(body) > GZIP_MIN_BYTES) else None,
            )
            if vary_val:
                self.send_header("Vary", vary_val)
            self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            if not head_only and status != 304 and payload:
                self.wfile.write(payload)

        def _send_304(
            self,
            etag: str,
            *,
            cache_control: str = "no-cache",
            vary: tuple[str, ...] | str | None = None,
        ) -> None:
            self.send_response(304)
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-EOS-Boot-Id", server_boot_id)
            if etag:
                self.send_header("ETag", etag)
            vary_val = _merge_vary_headers(vary)
            if vary_val:
                self.send_header("Vary", vary_val)
            self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()

        def _check_host(self, *, head_only: bool = False) -> bool:
            host_header = self.headers.get("Host") or ""
            command = str(getattr(self, "command", "") or "").upper()
            is_get_head = command in ("GET", "HEAD")
            http_method = "get_head" if is_get_head else ("post" if command == "POST" else "other")
            endpoint_cls = "read_query" if is_get_head else "mutating"
            if not is_allowed_loopback_host(host_header):
                gate = evaluate_portfolio_http_gate("trusted", False, http_method, endpoint_cls, True, False)
                status_code = 403 if gate == "deny_403" else 405
                self._send_json(
                    status_code,
                    {
                        "error": "invalid_host",
                        "message": "Non-loopback Host header refused (DNS rebinding defense).",
                    },
                    head_only=head_only,
                )
                return False
            parsed = urllib.parse.urlsplit(getattr(self, "path", "") or "/")
            req_path = parsed.path or "/"
            is_api_path = (
                req_path == "/api"
                or req_path.startswith("/api/")
                or (req_path.startswith("/r/") and "/api/" in req_path)
            )
            sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
                if (not is_get_head) or is_api_path:
                    gate = evaluate_portfolio_http_gate("trusted", False, http_method, endpoint_cls, True, False)
                    self._send_json(
                        403 if gate == "deny_403" else 405,
                        {
                            "error": "invalid_origin",
                            "message": f"Cross-origin Sec-Fetch-Site ({sec_fetch_site!r}) refused.",
                        },
                        head_only=head_only,
                    )
                    return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                host_port = _extract_host_port(host_header)
                expected_port = host_port if host_port is not None else int(self.server.server_address[1])
                if not is_allowed_loopback_origin(origin, expected_port=expected_port):
                    gate = evaluate_portfolio_http_gate("trusted", False, http_method, endpoint_cls, True, False)
                    self._send_json(
                        403 if gate == "deny_403" else 405,
                        {
                            "error": "invalid_origin",
                            "message": "Cross-origin requests are refused.",
                        },
                        head_only=head_only,
                    )
                    return False
            return True

        def _send_json(
            self,
            status: int,
            payload: dict[str, Any],
            *,
            head_only: bool = False,
            etag: str | None = None,
            vary: tuple[str, ...] | str | None = None,
        ) -> None:
            self._send(
                status,
                "application/json; charset=utf-8",
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                head_only=head_only,
                etag=etag,
                vary=vary,
            )

        def _send_readonly_error(self, ctx: _RepoContext, action_label: str) -> None:
            gate = evaluate_portfolio_http_gate(
                "untrusted" if ctx.forced_readonly else "trusted",
                bool(ctx.writable),
                "post",
                "mutating",
                True,
                True,
            )
            status_code = 403 if gate == "deny_403" else 405
            msg = (
                f"Repository {ctx.repo_id!r} was forced into read-only isolation due to failed security verification."
                if ctx.forced_readonly
                else f"Server is running read-only. Restart with `epic.py site serve --writable` to {action_label}."
            )
            self._send_json(
                status_code,
                {
                    "error": "read_only_server",
                    "forced_readonly": ctx.forced_readonly,
                    "repo_id": ctx.repo_id,
                    "message": msg,
                },
            )

        def _read_json_body(self) -> dict[str, Any] | None:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json(400, {"error": "invalid_content_length"})
                return None
            if length <= 0:
                self._send_json(400, {"error": "invalid_body_size"})
                return None
            if length > MAX_POST_BYTES:
                self._send_json(413, {"error": "payload_too_large", "max_bytes": MAX_POST_BYTES})
                return None
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"error": "invalid_json"})
                return None
            if not isinstance(parsed, dict):
                self._send_json(400, {"error": "json_object_required"})
                return None
            return parsed

        def _check_csrf(self, ctx: _RepoContext, *, endpoint_class: str = "mutating") -> bool:
            trust_s = "untrusted" if ctx.forced_readonly else "trusted"
            header_tok = (self.headers.get("X-SwarmCNS-CSRF") or self.headers.get("X-EOS-CSRF") or "").strip()
            if not secrets.compare_digest(header_tok, ctx.csrf_token):
                gate = evaluate_portfolio_http_gate(
                    trust_s, bool(ctx.writable), "post", endpoint_class, False, True
                )
                self._send_json(
                    403 if gate == "deny_403" else 405,
                    {
                        "error": "invalid_csrf",
                        "message": "Missing or invalid X-SwarmCNS-CSRF token.",
                        "server_boot_id": server_boot_id,
                        "repo_id": ctx.repo_id,
                    },
                )
                return False
            sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
                gate = evaluate_portfolio_http_gate(
                    trust_s, bool(ctx.writable), "post", endpoint_class, True, False
                )
                self._send_json(
                    403 if gate == "deny_403" else 405,
                    {
                        "error": "invalid_origin",
                        "message": f"Cross-origin Sec-Fetch-Site ({sec_fetch_site!r}) refused.",
                    },
                )
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                parsed_o = urllib.parse.urlsplit(origin)
                if parsed_o.scheme not in ("http", "https") or parsed_o.hostname not in LOOPBACK_HOSTS:
                    gate = evaluate_portfolio_http_gate(
                        trust_s, bool(ctx.writable), "post", endpoint_class, True, False
                    )
                    self._send_json(
                        403 if gate == "deny_403" else 405,
                        {"error": "invalid_origin", "message": "Cross-origin requests are refused."},
                    )
                    return False
                host_port = _extract_host_port(self.headers.get("Host") or "")
                expected_port = host_port if host_port is not None else int(self.server.server_address[1])
                origin_port = parsed_o.port or (443 if parsed_o.scheme == "https" else 80)
                if origin_port != expected_port:
                    gate = evaluate_portfolio_http_gate(
                        trust_s, bool(ctx.writable), "post", endpoint_class, True, False
                    )
                    self._send_json(
                        403 if gate == "deny_403" else 405,
                        {
                            "error": "invalid_origin",
                            "message": f"Cross-port loopback Origin (port {origin_port} != {expected_port}) refused.",
                        },
                    )
                    return False
            return True

        def _render_repo_page(
            self,
            ctx: _RepoContext,
            *,
            qs: dict[str, list[str]] | None = None,
            force: bool,
            full_mode: bool,
            head_only: bool,
        ) -> None:
            with cns_config.bind_repo_root(ctx.repo_root):
                self._render_repo_page_bound(
                    ctx,
                    qs=qs,
                    force=force,
                    full_mode=full_mode,
                    head_only=head_only,
                )

        def _compute_html_runtime_sig(self, ctx: _RepoContext, snap: dict[str, Any], req_gen: int) -> str:
            h = hashlib.sha256()
            h.update(f"gen={req_gen};".encode("utf-8"))
            # Include UI asset mtimes/sizes so live asset edits bust HTML cache immediately
            for asset_rel in ("index.html", "styles.css", "app.js", "i18n/en.json", "i18n/locales.json"):
                ap = ASSETS_DIR / asset_rel
                try:
                    st = ap.stat()
                    h.update(f"a:{asset_rel}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
                except OSError:
                    h.update(f"a:{asset_rel}:0;".encode("utf-8"))
            # Include repo config + chat/global settings mtimes/sizes (e.g. registration_banner_dismissed, finops_billing_mode)
            cfg_file = cns_config.resolve_repo_config_file(ctx.repo_root)
            stat_candidates = [
                cfg_file,
                ctx.repo_root / ".cns-local" / "chat_settings.json",
                ctx.repo_root / ".eos-local" / "chat_settings.json",
                Path.home() / ".cns" / "settings.json",
                Path.home() / ".eos" / "settings.json",
            ]
            for sp in stat_candidates:
                if sp is None:
                    continue
                try:
                    st = sp.stat()
                    h.update(f"s:{sp.name}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
                except OSError:
                    h.update(f"s:{sp.name}:0;".encode("utf-8"))
            # Include non-sem_key runtime metadata embedded by render_site_html()
            meta = snap.get("meta") if isinstance(snap, dict) else {}
            if isinstance(meta, dict):
                rt_fields = {
                    k: meta.get(k)
                    for k in (
                        "finops_billing_mode",
                        "finops_auto_ingest_enabled",
                        "finops_auto_ingest_cooldown_minutes",
                        "registration_banner_dismissed",
                        "autopilot_enabled",
                        "governance_configured",
                        "pending_human_decisions",
                        "extension_tabs",
                        "repo_name",
                    )
                }
                h.update(json.dumps(rt_fields, sort_keys=True, default=str).encode("utf-8"))
            return h.hexdigest()[:16]

        def _render_repo_page_bound(
            self,
            ctx: _RepoContext,
            *,
            qs: dict[str, list[str]] | None = None,
            force: bool,
            full_mode: bool,
            head_only: bool,
        ) -> None:
            resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
            if resolved is None:
                return
            req_viewer, _req_excl = resolved
            with ctx.lock:
                req_gen = ctx._disk_cache_generation
            entry = ctx.get_snapshot_entry(
                force=force,
                lite=not full_mode,
                viewer=req_viewer,
                allow_stale_when_busy=not force,
            )
            snap = entry["snapshot"]
            snap_etag = str(entry.get("etag") or "").strip('"')
            eff_viewer, _ = ctx._resolve_eff_viewer(req_viewer)
            v_key = ctx._snapshot_viewer_cache_key(not full_mode, eff_viewer)
            mode_tag = "full" if full_mode else "lite"
            wr_tag = "rw" if ctx.writable else ("fro" if ctx.forced_readonly else "ro")
            rt_sig = self._compute_html_runtime_sig(ctx, snap, req_gen)
            page_etag = f'W/"html-{server_boot_id[:8]}-{wr_tag}-{mode_tag}-{snap_etag}-{rt_sig}"'
            html_vary = (*_SCOPE_VARY_HEADERS, "Accept-Encoding")
            inm = (self.headers.get("If-None-Match") or "").strip()
            if not force and inm and (inm == page_etag or page_etag in [t.strip() for t in inm.split(",")]):
                self._send_304(page_etag, cache_control="no-cache", vary=html_vary)
                return
            h_key = (v_key, bool(full_mode), page_etag)
            cached_html: tuple[bytes, bytes | None] | None = None
            if not force and ctx.cache_ttl_seconds > 0.0:
                with ctx.lock:
                    cached_html = ctx._html_cache.get(h_key)
            if cached_html is not None:
                doc, gz_doc = cached_html
            else:
                api_base = f"/api/repos/{ctx.repo_id}" if is_multi_repo else ""
                live_url = f"{api_base}/snapshot.json" if api_base else "/api/snapshot.json"
                doc = render_site_html(
                    snap,
                    live_api_url=live_url,
                    writable=ctx.writable,
                    csrf_token=ctx.csrf_token,
                    server_boot_id=server_boot_id,
                    repo_id=ctx.repo_id,
                    is_multi_repo=is_multi_repo,
                    portfolio=portfolio_runtime,
                    api_base=api_base,
                    untrusted_forced_readonly=ctx.forced_readonly,
                    trust_warnings=ctx.trust_warnings,
                    cns_version=boot_eos_version,
                ).encode("utf-8")
                gz_doc = gzip.compress(doc, compresslevel=5) if len(doc) > GZIP_MIN_BYTES else None
                if ctx.cache_ttl_seconds > 0.0:
                    with ctx.lock:
                        if ctx._disk_cache_generation == req_gen:
                            if len(ctx._html_cache) >= 8:
                                ctx._html_cache.clear()
                            ctx._html_cache[h_key] = (doc, gz_doc)
            self._send(
                200,
                "text/html; charset=utf-8",
                doc,
                head_only=head_only,
                etag=page_etag,
                cache_control="no-cache",
                vary=html_vary,
                precompressed_gzip=gz_doc,
            )

        def _dispatch(self, *, head_only: bool) -> None:
            if not self._check_host(head_only=head_only):
                return
            parsed = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            force = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
            full_mode = qs.get("full", ["0"])[0] in ("1", "true", "yes")

            if parsed.path == "/api/portfolio":
                repos_summary = [c.portfolio_summary() for c in repo_registry.values()]
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "active_repo": default_repo_id,
                        "is_multi_repo": is_multi_repo,
                        "repos": repos_summary,
                    },
                    head_only=head_only,
                )
                return

            if parsed.path.startswith("/r/"):
                rest = parsed.path[len("/r/"):]
                if "/api/i18n/" in rest:
                    cand_id, _, api_sub = rest.partition("/api/")
                    ctx = repo_registry.get(cand_id)
                    if not cand_id or "/" in cand_id or ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": cand_id}, head_only=head_only)
                        return
                    self._dispatch_repo_get(
                        ctx,
                        "/api/" + api_sub,
                        qs,
                        force=force,
                        full_mode=full_mode,
                        head_only=head_only,
                        repo_scoped=True,
                    )
                    return
                if rest.endswith("/index.html"):
                    cand_id = rest[: -len("/index.html")]
                else:
                    cand_id = rest.rstrip("/")
                if not cand_id or "/" in cand_id:
                    self._send_json(404, {"error": "unknown_repo", "repo_id": cand_id}, head_only=head_only)
                    return
                ctx = repo_registry.get(cand_id)
                if ctx is None:
                    self._send_json(404, {"error": "unknown_repo", "repo_id": cand_id}, head_only=head_only)
                    return
                self._render_repo_page(ctx, qs=qs, force=force, full_mode=full_mode, head_only=head_only)
                return

            if parsed.path in ("/", "/index.html"):
                req_repo = (qs.get("repo") or [""])[0].strip()
                if req_repo:
                    ctx = repo_registry.get(req_repo)
                    if ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                else:
                    ctx = primary_ctx
                self._render_repo_page(ctx, qs=qs, force=force, full_mode=full_mode, head_only=head_only)
                return

            if parsed.path.startswith("/api/repos/"):
                rest = parsed.path[len("/api/repos/"):]
                req_repo, sep, subpath = rest.partition("/")
                ctx = repo_registry.get(req_repo)
                if ctx is None:
                    self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                    return
                if not sep or not subpath:
                    self._send_json(404, {"error": "not_found"}, head_only=head_only)
                    return
                route_path = "/api/" + subpath
                repo_scoped = True
            else:
                ctx = primary_ctx
                route_path = parsed.path
                repo_scoped = False
                if route_path.startswith("/api/"):
                    req_repo = (qs.get("repo") or [""])[0].strip()
                    if req_repo:
                        found_ctx = repo_registry.get(req_repo)
                        if found_ctx is None:
                            self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                            return
                        ctx = found_ctx
                        repo_scoped = True

            self._dispatch_repo_get(
                ctx,
                route_path,
                qs,
                force=force,
                full_mode=full_mode,
                head_only=head_only,
                repo_scoped=repo_scoped,
            )

        def _dispatch_repo_get(
            self,
            ctx: _RepoContext,
            route_path: str,
            qs: dict[str, list[str]],
            *,
            force: bool,
            full_mode: bool,
            head_only: bool,
            repo_scoped: bool = False,
        ) -> None:
            with cns_config.bind_repo_root(ctx.repo_root):
                self._dispatch_repo_get_bound(
                    ctx,
                    route_path,
                    qs,
                    force=force,
                    full_mode=full_mode,
                    head_only=head_only,
                    repo_scoped=repo_scoped,
                )

        def _dispatch_repo_get_bound(
            self,
            ctx: _RepoContext,
            route_path: str,
            qs: dict[str, list[str]],
            *,
            force: bool,
            full_mode: bool,
            head_only: bool,
            repo_scoped: bool = False,
        ) -> None:
            if route_path.startswith("/api/i18n/"):
                suffix = route_path[len("/api/i18n/"):]
                if not suffix.endswith(".json"):
                    self._send_json(404, {"error": "locale_not_found"}, head_only=head_only)
                    return
                locale_code = suffix[: -len(".json")]
                loaded = _load_i18n_catalog_bytes(locale_code)
                if loaded is None:
                    self._send_json(
                        404,
                        {"error": "locale_not_found", "locale": locale_code},
                        head_only=head_only,
                    )
                    return
                raw_bytes, etag = loaded
                if _etag_matches(self.headers.get("If-None-Match"), etag):
                    self._send_304(etag, cache_control="no-cache")
                    return
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    raw_bytes,
                    head_only=head_only,
                    etag=etag,
                    cache_control="no-cache",
                )
                return
            if route_path == "/api/snapshot.json":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                req_clearance_hash = str(req_viewer.viewer_clearance_hash)
                snap_entry = ctx.get_snapshot_entry(
                    force=force,
                    lite=not full_mode,
                    viewer=req_viewer,
                    allow_stale_when_busy=not force,
                )
                srv_port = int(self.server.server_address[1]) if hasattr(self, "server") and getattr(self.server, "server_address", None) else None
                svs = _compute_server_version_status(
                    boot_eos_version,
                    boot_assets_sig,
                    restart_command=_build_live_restart_command(ctx, port=srv_port),
                )
                etag = snap_entry["etag"]
                if svs["server_restart_required"] or svs["assets_changed"]:
                    etag_suffix = hashlib.sha256(json.dumps(svs, sort_keys=True).encode("utf-8")).hexdigest()[:8]
                    base_digest = etag.strip('"').rsplit("-", 1)[0]
                    etag = f'"{base_digest}-{etag_suffix}-{req_clearance_hash}"'
                if _etag_matches(
                    self.headers.get("If-None-Match"),
                    etag,
                    viewer_clearance_hash=req_clearance_hash,
                ):
                    self._send_304(etag, vary=_SCOPE_VARY_HEADERS)
                    return
                qs_inm = (qs.get("if_none_match") or [""])[0].strip()
                if qs_inm and _etag_matches(
                    qs_inm,
                    etag,
                    viewer_clearance_hash=req_clearance_hash,
                ):
                    unchanged_bytes = json.dumps({"unchanged": True, "etag": etag}, ensure_ascii=False).encode("utf-8")
                    self._send(
                        200,
                        "application/json; charset=utf-8",
                        unchanged_bytes,
                        head_only=head_only,
                        etag=etag,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                snap_payload = {
                    **snap_entry["snapshot"],
                    "cns_version": boot_eos_version,
                    "server_version_status": svs,
                }
                ext_tabs = _collect_extension_tabs_for_repo(ctx.repo_root)
                if ext_tabs:
                    snap_meta = dict(snap_payload.get("meta") or {})
                    snap_meta["extension_tabs"] = ext_tabs
                    snap_payload["meta"] = snap_meta
                live_bytes = json.dumps(snap_payload, ensure_ascii=False).encode("utf-8")
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    live_bytes,
                    head_only=head_only,
                    etag=etag,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/state":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                snap = ctx.get_snapshot(force=force, lite=not full_mode, viewer=req_viewer)
                srv_port = int(self.server.server_address[1]) if hasattr(self, "server") and getattr(self.server, "server_address", None) else None
                svs = _compute_server_version_status(
                    boot_eos_version,
                    boot_assets_sig,
                    restart_command=_build_live_restart_command(ctx, port=srv_port),
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "cns_version": boot_eos_version,
                        "server_boot_id": server_boot_id,
                        "server_version_status": svs,
                        **snap,
                    },
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/board":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                req_clearance_hash = str(req_viewer.viewer_clearance_hash)
                raw_bytes, etag = ctx.get_cached_board_response(viewer=req_viewer, bypass_cache=force)
                if _etag_matches(
                    self.headers.get("If-None-Match"),
                    etag,
                    viewer_clearance_hash=req_clearance_hash,
                ):
                    self._send_304(etag, vary=_SCOPE_VARY_HEADERS)
                    return
                qs_inm = (qs.get("if_none_match") or [""])[0].strip()
                if qs_inm and _etag_matches(
                    qs_inm,
                    etag,
                    viewer_clearance_hash=req_clearance_hash,
                ):
                    unchanged_bytes = json.dumps({"unchanged": True, "etag": etag}, ensure_ascii=False).encode("utf-8")
                    self._send(
                        200,
                        "application/json; charset=utf-8",
                        unchanged_bytes,
                        head_only=head_only,
                        etag=etag,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    raw_bytes,
                    head_only=head_only,
                    etag=etag,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/doc":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_exclude_private = resolved
                req_uid = (qs.get("uid") or [""])[0].strip()
                req_path = (qs.get("path") or [""])[0].strip()
                if not req_uid and not req_path:
                    self._send_json(400, {"error": "missing_doc_selector", "message": "Provide ?uid=... or ?path=..."}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                    return
                doc_title = ""
                target_path: Path | None = None
                if req_uid:
                    snap = ctx.get_snapshot(force=False, lite=True, viewer=req_viewer)
                    for it in snap.get("items") or []:
                        if it.get("uid") == req_uid and it.get("path"):
                            target_path = Path(str(it["path"]))
                            doc_title = str(it.get("title") or req_uid)
                            break
                    if target_path is None:
                        for ep_rec in snap.get("epics") or []:
                            ep_id = str(ep_rec.get("id") or "")
                            cand_docs = ([ep_rec.get("master_doc")] if ep_rec.get("master_doc") else []) + list(ep_rec.get("specs") or [])
                            for sp in cand_docs:
                                if not isinstance(sp, dict) or not sp.get("path"):
                                    continue
                                sp_id = str(sp.get("id") or "")
                                if req_uid in (f"spec/{ep_id}/{sp_id}", f"{ep_id}/{sp_id}", sp_id, sp.get("rel_path")):
                                    target_path = Path(str(sp["path"]))
                                    doc_title = str(sp.get("title") or sp_id)
                                    break
                            if target_path is not None:
                                break
                    if target_path is None:
                        for dec in snap.get("decisions") or []:
                            if dec.get("uid") == req_uid:
                                if not head_only:
                                    try:
                                        _rec_mod = _load_eos_recall()
                                        if _rec_mod is not None:
                                            _dec_vis = str(dec.get("visibility") or "").strip().lower()
                                            _is_priv_dec = (
                                                _meta_flag_truthy(dec.get("private"))
                                                or _meta_flag_truthy(dec.get("is_private"))
                                                or _dec_vis in (
                                                    "private",
                                                    "local_private",
                                                    "repo_private",
                                                    "tracked",
                                                )
                                            )
                                            _rec_mod.confirm_hebbian_followup(
                                                ctx.repo_root,
                                                epic_id=str(dec.get("epic_id") or "") or None,
                                                decision_ids=[str(dec.get("id") or req_uid)],
                                                signal_kind="followup_open",
                                                exclude_private=req_exclude_private,
                                                caller_is_private=_is_priv_dec,
                                                is_static_export=False,
                                            )
                                    except Exception:  # noqa: BLE001
                                        pass
                                self._send_json(
                                    200,
                                    {
                                        "ok": True,
                                        "uid": req_uid,
                                        "title": str(dec.get("title") or req_uid),
                                        "rel_path": str(dec.get("rel_path") or ""),
                                        "markdown": str(dec.get("markdown") or ""),
                                        "truncated": False,
                                    },
                                    head_only=head_only,
                                    vary=_SCOPE_VARY_HEADERS,
                                )
                                return
                if target_path is None and req_path:
                    if "\x00" in req_path:
                        self._send_json(400, {"error": "path_escape", "message": "Invalid document path."}, head_only=head_only)
                        return
                    cand = Path(req_path).expanduser()
                    if not cand.is_absolute():
                        cand = ctx.repo_root / cand
                    target_path = cand
                if target_path is None:
                    self._send_json(404, {"error": "doc_not_found", "message": f"Document {req_uid or req_path!r} not found."}, head_only=head_only)
                    return
                try:
                    resolved_doc = target_path.resolve()
                except OSError:
                    self._send_json(400, {"error": "path_escape", "message": "Invalid document path."}, head_only=head_only)
                    return
                if not resolved_doc.is_relative_to(ctx.repo_root) or resolved_doc == ctx.repo_root:
                    self._send_json(
                        400,
                        {"error": "path_escape", "message": "Document path escapes repository root."},
                        head_only=head_only,
                    )
                    return
                if _has_symlink_component(target_path, stop_at=ctx.repo_root):
                    self._send_json(
                        403,
                        {"error": "forbidden_path", "message": "Symlink access is refused."},
                        head_only=head_only,
                    )
                    return
                try:
                    rel_parts = resolved_doc.relative_to(ctx.repo_root).parts
                except ValueError:
                    rel_parts = ()
                if _is_forbidden_doc_path(rel_parts, allow_private_stream_md=not req_exclude_private):
                    self._send_json(
                        403,
                        {"error": "forbidden_path", "message": "Access to internal or sensitive path refused."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if _is_path_in_private_scope(ctx, resolved_doc, viewer=req_viewer):
                    self._send_json(
                        403,
                        {"error": "forbidden_path", "message": "Access to private stream or card document refused."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if not resolved_doc.is_file():
                    self._send_json(404, {"error": "doc_not_found", "message": "Document file not found."}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                    return
                import cns_storage as _doc_cns_storage  # noqa: PLC0415

                try:
                    text, truncated = streams._safe_read_text(resolved_doc, viewer=req_viewer, repo_root=ctx.repo_root)
                except (_doc_cns_storage.ArtifactLockedError, _doc_cns_storage.ArtifactRedactedError):
                    self._send_json(
                        403,
                        {"error": "forbidden_path", "message": "Access to locked or restricted document refused."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                rel_disp = streams._rel_display(resolved_doc, ctx.repo_root)
                if not head_only:
                    try:
                        _rec_mod = _load_eos_recall()
                        if _rec_mod is not None:
                            _uid_cards = [req_uid] if (req_uid and "/" in req_uid and not req_uid.startswith("spec/")) else []
                            _is_priv_doc = _is_path_in_private_scope(ctx, resolved_doc)
                            _rec_mod.confirm_hebbian_followup(
                                ctx.repo_root,
                                card_ids=_uid_cards,
                                spec_paths=[rel_disp],
                                signal_kind="followup_open",
                                exclude_private=req_exclude_private,
                                caller_is_private=_is_priv_doc,
                                is_static_export=False,
                            )
                    except Exception:  # noqa: BLE001
                        pass
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "uid": req_uid or "",
                        "title": doc_title or resolved_doc.stem,
                        "path": str(resolved_doc),
                        "rel_path": rel_disp,
                        "markdown": text,
                        "truncated": truncated,
                    },
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/chronology":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                raw_ep = (qs.get("exclude_private") or [""])[0].strip().lower()
                explicit_excl = bool(ctx.exclude_private or raw_ep in ("1", "true", "yes", "on"))
                f_epic = (qs.get("epic") or [""])[0].strip()
                f_group = (qs.get("group") or [""])[0].strip().lower()
                f_kind = (qs.get("kind") or [""])[0].strip().lower()
                raw_off = (qs.get("offset") or ["0"])[0]
                raw_lim = (qs.get("limit") or [""])[0].strip()
                try:
                    off = max(0, int(raw_off))
                except ValueError:
                    off = 0
                lim: int | None = None
                if raw_lim:
                    try:
                        lim = max(1, min(int(raw_lim), 5000))
                    except ValueError:
                        lim = 150
                chron_sig = ctx._compute_repo_snapshot_sig(viewer=req_viewer, bypass_memo=force)

                def _compute_chron() -> dict[str, Any]:
                    chron = streams.collect_chronology(
                        ctx.repo_root,
                        config_path=ctx.config_path,
                        extra_streams_path=ctx.extra_streams_path,
                        exclude_private=explicit_excl,
                        viewer=req_viewer,
                        epic_mod=epic_mod,
                        include_board=True,
                    )
                    events = list(chron.get("events") or [])
                    if f_epic:
                        events = [e for e in events if e.get("epic_id") == f_epic]
                    if f_group:
                        events = [e for e in events if str(e.get("group") or "").lower() == f_group]
                    if f_kind:
                        events = [e for e in events if str(e.get("kind") or "").lower() == f_kind]
                    total_filtered = len(events)
                    if lim is not None:
                        events = events[off : off + lim]
                    elif off > 0:
                        events = events[off:]
                    return {
                        "ok": True,
                        "events": events,
                        "total": total_filtered,
                        "static_count": chron.get("static_count", 0),
                        "board_count": chron.get("board_count", 0),
                        "visible_scopes": sorted(req_viewer.visible),
                        "viewer_clearance_hash": req_viewer.viewer_clearance_hash,
                    }

                raw_bytes, etag = ctx.get_or_compute_endpoint_cache(
                    "chronology",
                    (explicit_excl, f_epic, f_group, f_kind, off, lim),
                    viewer_hash=str(req_viewer.viewer_clearance_hash),
                    sig=chron_sig,
                    compute_fn=_compute_chron,
                    bypass_cache=force,
                )
                if _etag_matches(
                    self.headers.get("If-None-Match"),
                    etag,
                    viewer_clearance_hash=str(req_viewer.viewer_clearance_hash),
                ):
                    self._send_304(etag, vary=_SCOPE_VARY_HEADERS)
                    return
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    raw_bytes,
                    head_only=head_only,
                    etag=etag,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/board/search":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                eff_bin_excl = bool(req_viewer.is_static_export or not req_viewer.can_see("local_private"))
                q = (qs.get("q") or [""])[0]
                kind_f = (qs.get("kind") or [""])[0].strip() or None
                inc_arc = (qs.get("include_archive") or ["1"])[0].lower() not in ("0", "false", "no")
                raw_lim = (qs.get("limit") or ["40"])[0]
                try:
                    lim = max(1, min(int(raw_lim), 100))
                except ValueError:
                    lim = 40
                if not req_viewer.visible:
                    self._send_json(
                        200,
                        {
                            "query": q,
                            "include_archive": inc_arc,
                            "count": 0,
                            "hits": [],
                            "visible_scopes": [],
                            "viewer_clearance_hash": req_viewer.viewer_clearance_hash,
                        },
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                search_scope = streams.collect_private_board_scope(
                    ctx.repo_root,
                    config_path=ctx.config_path,
                    extra_streams_path=ctx.extra_streams_path,
                    viewer=req_viewer,
                )
                has_search_blocked = bool(
                    search_scope.get("priv_epic_names")
                    or search_scope.get("priv_card_uids")
                    or search_scope.get("priv_card_ids")
                    or search_scope.get("priv_rel_paths")
                    or search_scope.get("token_re") is not None
                )
                try:
                    search_lim = min(200, lim * 4) if (eff_bin_excl or has_search_blocked) else lim
                    hits = cns_board.search_messages(
                        ctx.repo_root,
                        q,
                        include_archive=inc_arc,
                        kind=kind_f,
                        limit=search_lim,
                    )
                except ValueError as exc:
                    self._send_json(
                        400,
                        {"error": "invalid_board_search", "message": str(exc)},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if eff_bin_excl or has_search_blocked:
                    hits = streams.filter_board_records_for_private(
                        ctx.repo_root,
                        hits,
                        config_path=ctx.config_path,
                        extra_streams_path=ctx.extra_streams_path,
                        scope=search_scope,
                    )[:lim]
                self._send_json(
                    200,
                    {
                        "query": q,
                        "include_archive": inc_arc,
                        "count": len(hits),
                        "hits": hits,
                        "visible_scopes": sorted(req_viewer.visible),
                        "viewer_clearance_hash": req_viewer.viewer_clearance_hash,
                    },
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/board/archive":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                eff_bin_excl = bool(req_viewer.is_static_export or not req_viewer.can_see("local_private"))
                arc_id = (qs.get("id") or [""])[0].strip()
                if not arc_id:
                    if not req_viewer.visible:
                        self._send_json(
                            200,
                            {
                                "archives": [],
                                "visible_scopes": [],
                                "viewer_clearance_hash": req_viewer.viewer_clearance_hash,
                            },
                            head_only=head_only,
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                    archives = cns_board.list_archives(ctx.repo_root)
                    scope = streams.collect_private_board_scope(
                        ctx.repo_root,
                        config_path=ctx.config_path,
                        extra_streams_path=ctx.extra_streams_path,
                        viewer=req_viewer,
                    )
                    has_arc_blocked = bool(
                        scope.get("priv_epic_names")
                        or scope.get("priv_card_uids")
                        or scope.get("priv_card_ids")
                        or scope.get("priv_rel_paths")
                        or scope.get("token_re") is not None
                    )
                    if eff_bin_excl or has_arc_blocked:
                        filtered_arcs = []
                        for arc_row in archives:
                            clean_arc = streams.sanitize_archive_entry_for_private(ctx.repo_root, arc_row, scope)
                            if clean_arc is not None:
                                filtered_arcs.append(clean_arc)
                        archives = filtered_arcs
                    self._send_json(
                        200,
                        {
                            "archives": archives,
                            "visible_scopes": sorted(req_viewer.visible),
                            "viewer_clearance_hash": req_viewer.viewer_clearance_hash,
                        },
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if not req_viewer.visible:
                    self._send_json(
                        403,
                        {"error": "forbidden_path", "message": "Access to private archive refused."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                try:
                    lim = max(1, min(int((qs.get("limit") or ["100"])[0]), 250))
                except ValueError:
                    lim = 100
                try:
                    off = max(0, int((qs.get("offset") or ["0"])[0]))
                except ValueError:
                    off = 0
                scope = streams.collect_private_board_scope(
                    ctx.repo_root,
                    config_path=ctx.config_path,
                    extra_streams_path=ctx.extra_streams_path,
                    viewer=req_viewer,
                )
                has_arc_blocked = bool(
                    scope.get("priv_epic_names")
                    or scope.get("priv_card_uids")
                    or scope.get("priv_card_ids")
                    or scope.get("priv_rel_paths")
                    or scope.get("token_re") is not None
                )
                try:
                    if eff_bin_excl or has_arc_blocked:
                        data = cns_board.read_archive(ctx.repo_root, arc_id, limit=100_000, offset=0)
                    else:
                        data = cns_board.read_archive(ctx.repo_root, arc_id, limit=lim, offset=off)
                except ValueError as exc:
                    self._send_json(
                        404,
                        {"error": "archive_not_found", "message": str(exc)},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if (eff_bin_excl or has_arc_blocked) and isinstance(data, dict):
                    sanitized_arc = streams.sanitize_archive_entry_for_private(
                        ctx.repo_root, data.get("archive"), scope
                    )
                    if sanitized_arc is None:
                        self._send_json(
                            403,
                            {"error": "forbidden_path", "message": "Access to private archive refused."},
                            head_only=head_only,
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                    data = dict(data)
                    data["archive"] = sanitized_arc
                    raw_msgs = data.get("messages")
                    if isinstance(raw_msgs, list):
                        kept_all = [m for m in raw_msgs if not streams.is_board_record_private(m, scope)]
                        total_pub = len(kept_all)
                        start = max(0, total_pub - off - lim)
                        end = max(0, total_pub - off)
                        data["messages"] = kept_all[start:end]
                        data["total"] = total_pub
                        data["offset"] = off
                        data["limit"] = lim
                        data["has_more"] = start > 0
                if isinstance(data, dict):
                    data = dict(data)
                    data["visible_scopes"] = sorted(req_viewer.visible)
                    data["viewer_clearance_hash"] = req_viewer.viewer_clearance_hash
                self._send_json(200, data, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/board/applications":
                apps_enabled, is_leader = _repo_applications_access(ctx)
                apps: list[dict[str, Any]] = []
                if apps_enabled and is_leader and cns_community is not None:
                    try:
                        apps = cns_community.list_applications(ctx.repo_root, status=None)
                    except Exception:  # noqa: BLE001
                        apps = []
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "enabled": apps_enabled,
                        "is_leader": is_leader,
                        "applications": apps,
                    },
                    head_only=head_only,
                )
                return

            if route_path == "/api/rules-check":
                if cns_rules_lint is None:
                    self._send_json(503, {"error": "rules_lint_unavailable"}, head_only=head_only)
                    return
                rules_sig = ctx._compute_rules_check_sig(bypass_memo=force)
                raw_bytes, etag = ctx.get_or_compute_endpoint_cache(
                    "rules_check",
                    (),
                    viewer_hash="repo",
                    sig=rules_sig,
                    compute_fn=lambda: {"ok": True, "report": cns_rules_lint.lint_repo_rules(ctx.repo_root)},
                    bypass_cache=force,
                )
                if _etag_matches(self.headers.get("If-None-Match"), etag):
                    self._send_304(etag)
                    return
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    raw_bytes,
                    head_only=head_only,
                    etag=etag,
                )
                return
            if route_path == "/api/sentinels":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                sents = (
                    cns_sentinel.list_sentinels(ctx.repo_root, viewer=req_viewer)
                    if cns_sentinel is not None
                    else []
                )
                sents = streams.filter_sentinels_for_private(ctx.repo_root, sents, viewer=req_viewer)
                self._send_json(
                    200,
                    {"ok": True, "sentinels": sents},
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/orchestrator":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                orch = _collect_orchestrator_payload(
                    ctx.repo_root,
                    exclude_private=req_excl,
                    viewer=req_viewer,
                )
                self._send_json(
                    200,
                    {"ok": True, "orchestrator": orch},
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/templates":
                self._send_json(200, _collect_templates_payload(ctx), head_only=head_only)
                return
            if route_path == "/api/transcript":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                uid = (qs.get("uid") or [""])[0]
                raw_lim = (qs.get("limit") or ["15"])[0]
                try:
                    limit = max(1, min(int(raw_lim), 40))
                except ValueError:
                    limit = 15
                snap = ctx.get_snapshot(force=False, viewer=req_viewer)
                try:
                    payload = cns_control.read_session_transcript(snap, uid, limit=limit)
                except cns_control.ControlError as exc:
                    self._send_json(
                        exc.status,
                        {"error": exc.code, "message": str(exc)},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                self._send_json(200, payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/chat/state":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                phase_id = (qs.get("phase") or [""])[0].strip() or None
                settings = cns_chat_store.load_settings(ctx.repo_root)
                settings_summary = {
                    "provider": settings["provider"],
                    "provider_label": settings["provider_label"],
                    "model": settings["model"],
                    "api_key_present": settings["api_key_present"],
                    "requires_key": settings["requires_key"],
                    "api_key_env": settings["api_key_env"],
                    "local_slash_fast_path": bool(settings.get("local_slash_fast_path", True)),
                }
                if req_excl or req_viewer.is_static_export or not req_viewer.can_see("local_private"):
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "redacted": True,
                            "exclude_private": True,
                            "active_phase": None,
                            "selected_phase": None,
                            "is_viewing_archive": False,
                            "messages": [],
                            "selected_summary": "",
                            "phases": [],
                            "token_meter": {
                                "message_tokens": 0,
                                "effective_tokens": 0,
                                "budget_tokens": settings["context_budget_tokens"],
                                "rollover_at_tokens": int(
                                    settings["context_budget_tokens"] * settings["auto_rollover_ratio"]
                                ),
                                "percent": 0,
                            },
                            "archive_dir": "<redacted>",
                            "settings": settings_summary,
                        },
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                archive = cns_chat_store.ChatArchive(ctx.repo_root)
                state_payload = archive.get_state(
                    phase_id=phase_id,
                    budget_tokens=settings["context_budget_tokens"],
                    rollover_ratio=settings["auto_rollover_ratio"],
                )
                priv_epics, priv_rels, priv_card_uids, priv_only_cids = _collect_autopilot_private_scope(
                    ctx.repo_root, ctx.epic_mod, viewer=req_viewer
                )
                if priv_epics or priv_rels or priv_card_uids or priv_only_cids:
                    raw_msgs = list(state_payload.get("messages") or [])
                    blocked_mids = _blocked_chat_message_ids(
                        raw_msgs, priv_epics, priv_rels, priv_card_uids, priv_only_cids
                    )
                    drop_next_asst = False
                    kept_msgs: list[dict[str, Any]] = []
                    for m in raw_msgs:
                        if not isinstance(m, dict):
                            continue
                        mid = str(m.get("id") or "")
                        role = str(m.get("role") or "").lower()
                        if role == "assistant" and drop_next_asst:
                            drop_next_asst = False
                            continue
                        drop_next_asst = False
                        if mid and mid in blocked_mids:
                            if role == "user":
                                drop_next_asst = True
                            continue
                        if _text_mentions_blocked_scope(
                            str(m.get("text") or ""),
                            priv_epics,
                            priv_rels,
                            priv_card_uids,
                            priv_only_cids,
                        ):
                            if role == "user":
                                drop_next_asst = True
                            continue
                        kept_msgs.append(m)
                    state_payload["messages"] = kept_msgs
                    if state_payload.get("selected_summary"):
                        state_payload["selected_summary"] = _scrub_blocked_scope_text(
                            state_payload["selected_summary"],
                            priv_epics,
                            priv_rels,
                            priv_card_uids,
                            priv_only_cids,
                        )
                    scrubbed_phases = []
                    for ph in state_payload.get("phases") or []:
                        if isinstance(ph, dict):
                            ph_c = dict(ph)
                            if ph_c.get("summary_preview"):
                                ph_c["summary_preview"] = _scrub_blocked_scope_text(
                                    ph_c["summary_preview"],
                                    priv_epics,
                                    priv_rels,
                                    priv_card_uids,
                                    priv_only_cids,
                                )
                            if ph_c.get("title"):
                                ph_c["title"] = _scrub_blocked_scope_text(
                                    ph_c["title"],
                                    priv_epics,
                                    priv_rels,
                                    priv_card_uids,
                                    priv_only_cids,
                                )
                            scrubbed_phases.append(ph_c)
                    state_payload["phases"] = scrubbed_phases
                state_payload["settings"] = settings_summary
                self._send_json(200, state_payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/chat/search":
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                q = (qs.get("q") or [""])[0]
                if req_excl or req_viewer.is_static_export or not req_viewer.can_see("local_private"):
                    self._send_json(
                        200,
                        {"query": q, "hits": [], "redacted": True, "exclude_private": True},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                archive = cns_chat_store.ChatArchive(ctx.repo_root)
                hits = archive.search_history(q, limit=20)
                priv_epics, priv_rels, priv_card_uids, priv_only_cids = _collect_autopilot_private_scope(
                    ctx.repo_root, ctx.epic_mod, viewer=req_viewer
                )
                if priv_epics or priv_rels or priv_card_uids or priv_only_cids:
                    blocked_by_phase: dict[str, set[str]] = {}
                    filtered_hits: list[dict[str, Any]] = []
                    for h in hits:
                        if not isinstance(h, dict):
                            continue
                        pid = str(h.get("phase_id") or "")
                        if pid and pid not in blocked_by_phase:
                            blocked_by_phase[pid] = _blocked_chat_message_ids(
                                archive.read_phase_messages(pid),
                                priv_epics,
                                priv_rels,
                                priv_card_uids,
                                priv_only_cids,
                            )
                        mid = str(h.get("message_id") or "")
                        if pid and mid and mid in blocked_by_phase.get(pid, set()):
                            continue
                        if _text_mentions_blocked_scope(
                            str(h.get("excerpt") or ""),
                            priv_epics,
                            priv_rels,
                            priv_card_uids,
                            priv_only_cids,
                        ):
                            continue
                        h_c = dict(h)
                        if h_c.get("phase_title"):
                            h_c["phase_title"] = _scrub_blocked_scope_text(
                                h_c["phase_title"],
                                priv_epics,
                                priv_rels,
                                priv_card_uids,
                                priv_only_cids,
                            )
                        filtered_hits.append(h_c)
                    hits = filtered_hits
                self._send_json(200, {"query": q, "hits": hits}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/settings":
                self._send_json(
                    200,
                    _enrich_settings_payload(cns_chat_store.load_settings(ctx.repo_root), repo_root=ctx.repo_root),
                    head_only=head_only,
                )
                return
            if route_path == "/api/models/config":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                surface_arg = (qs.get("surface") or [""])[0].strip() or None
                try:
                    payload = _collect_models_config_payload(target_ctx, surface=surface_arg)
                except Exception as exc:  # noqa: BLE001
                    self._send_json(
                        400,
                        {"ok": False, "error": "models_config_error", "message": cns_secret_patterns.redact_secrets(str(exc))},
                        head_only=head_only,
                    )
                    return
                self._send_json(200 if payload.get("ok") else 503, payload, head_only=head_only)
                return
            if route_path == "/api/settings/detect-models":
                base_url = (qs.get("base_url") or [""])[0]
                try:
                    res = cns_chat_store.detect_local_models(base_url)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc), "models": []}, head_only=head_only)
                    return
                self._send_json(200, res, head_only=head_only)
                return
            if route_path == "/api/card/dirty-diff":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                qs_v = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs_v, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                epic_id = (qs.get("epic") or qs.get("epic_id") or [""])[0].strip()
                card_id = (qs.get("card") or qs.get("card_id") or [""])[0].strip()
                if not epic_id or not card_id:
                    self._send_json(
                        400,
                        {"error": "missing_card_selector", "message": "Provide ?epic=<EPIC>&card=<ID>."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                priv_reason = _card_access_forbidden_reason(target_ctx, epic_id, card_id, exclude_private=req_excl, viewer=req_viewer)
                if priv_reason:
                    self._send_json(
                        403,
                        {"error": "forbidden_path", "message": priv_reason},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                snap = target_ctx.get_snapshot(force=False, lite=True, viewer=req_viewer)
                try:
                    payload = cns_control.get_card_dirty_diff(
                        target_ctx.repo_root,
                        epic_id,
                        card_id,
                        epic_mod=epic_mod,
                        snapshot=snap,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(
                        exc.status,
                        {"error": exc.code, "message": str(exc), **exc.extra},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                self._send_json(200, payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/streams/settings":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                self._send_json(
                    200,
                    _collect_streams_settings_payload(target_ctx, viewer=req_viewer),
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/privacy/streams":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                _req_viewer, req_excl = resolved
                if req_excl:
                    self._send_json(
                        200,
                        {"ok": True, "private_streams": [], "count": 0, "exclude_private": True},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                self._send_json(
                    200,
                    cns_control.list_private_streams(target_ctx.repo_root),
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/privacy/posture":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                self._send_json(200, _collect_privacy_posture_payload(target_ctx), head_only=head_only)
                return
            if route_path == "/api/ambient/status":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                if cns_ambient is None:
                    self._send_json(503, {"ok": False, "error": "ambient_unavailable"}, head_only=head_only)
                    return
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                eff_viewer, _eff_excl = resolved
                eff_exclude_private = bool(eff_viewer.is_static_export or not eff_viewer.can_see("local_private"))
                sid = (qs.get("session_id") or [""])[0].strip() or None
                payload = cns_ambient.get_ambient_status(
                    target_ctx.repo_root,
                    session_id=sid,
                    exclude_private=eff_exclude_private,
                )
                payload["ok"] = True
                payload["exclude_private"] = eff_exclude_private
                payload["visible_scopes"] = sorted(eff_viewer.visible)
                payload["viewer_clearance_hash"] = eff_viewer.viewer_clearance_hash
                self._send_json(200, payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/chains/status":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                if cns_chain is None:
                    self._send_json(503, {"ok": False, "error": "chains_unavailable"}, head_only=head_only)
                    return
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                eff_viewer, _eff_excl = resolved
                chain_id_arg = (qs.get("chain_id") or [""])[0].strip() or None
                chain_sig = target_ctx._compute_repo_snapshot_sig(viewer=eff_viewer, bypass_memo=force)

                def _compute_chains() -> dict[str, Any]:
                    out = _collect_chains_status_payload(
                        target_ctx,
                        chain_id=chain_id_arg,
                        exclude_private=bool(_eff_excl),
                        viewer=eff_viewer,
                    )
                    out["visible_scopes"] = sorted(eff_viewer.visible)
                    out["viewer_clearance_hash"] = eff_viewer.viewer_clearance_hash
                    return out

                try:
                    raw_bytes, etag = target_ctx.get_or_compute_endpoint_cache(
                        "chains_status",
                        (chain_id_arg or "", bool(_eff_excl)),
                        viewer_hash=str(eff_viewer.viewer_clearance_hash),
                        sig=chain_sig,
                        compute_fn=_compute_chains,
                        bypass_cache=force,
                    )
                except cns_chain.ChainError as exc:
                    self._send_json(
                        400,
                        {"ok": False, "error": "invalid_chain_query", "message": str(exc)},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if _etag_matches(
                    self.headers.get("If-None-Match"),
                    etag,
                    viewer_clearance_hash=str(eff_viewer.viewer_clearance_hash),
                ):
                    self._send_304(etag, vary=_SCOPE_VARY_HEADERS)
                    return
                qs_inm = (qs.get("if_none_match") or [""])[0].strip()
                if qs_inm and _etag_matches(
                    qs_inm,
                    etag,
                    viewer_clearance_hash=str(eff_viewer.viewer_clearance_hash),
                ):
                    unchanged_bytes = json.dumps({"unchanged": True, "etag": etag}, ensure_ascii=False).encode("utf-8")
                    self._send(
                        200,
                        "application/json; charset=utf-8",
                        unchanged_bytes,
                        head_only=head_only,
                        etag=etag,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    raw_bytes,
                    head_only=head_only,
                    etag=etag,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/followons":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                if cns_followon is None:
                    self._send_json(503, {"ok": False, "error": "followons_unavailable"}, head_only=head_only)
                    return
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                eff_viewer, _eff_excl = resolved
                eff_exclude_private = bool(eff_viewer.is_static_export or not eff_viewer.can_see("local_private"))
                status_arg = (qs.get("status") or ["open"])[0].strip().lower() or "open"
                kind_arg = (qs.get("kind") or ["all"])[0].strip().lower() or "all"
                epic_arg = (qs.get("epic") or [""])[0].strip() or None
                chain_arg = (qs.get("chain") or [""])[0].strip() or None
                raw_lim = (qs.get("limit") or [""])[0].strip()
                limit_val: int | None = None
                if raw_lim:
                    try:
                        limit_val = max(1, min(500, int(raw_lim)))
                    except ValueError:
                        self._send_json(
                            400,
                            {"ok": False, "error": "invalid_limit", "message": "limit must be an integer 1..500"},
                            head_only=head_only,
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                fo_sig = target_ctx._compute_repo_snapshot_sig(viewer=eff_viewer, bypass_memo=force)

                def _compute_followons() -> dict[str, Any]:
                    out = _collect_followons_payload(
                        target_ctx,
                        status=status_arg,
                        kind=kind_arg,
                        epic=epic_arg,
                        chain=chain_arg,
                        exclude_private=eff_exclude_private,
                        limit=limit_val,
                        viewer=eff_viewer,
                    )
                    out["visible_scopes"] = sorted(eff_viewer.visible)
                    out["viewer_clearance_hash"] = eff_viewer.viewer_clearance_hash
                    return out

                try:
                    raw_bytes, etag = target_ctx.get_or_compute_endpoint_cache(
                        "followons",
                        (status_arg, kind_arg, epic_arg or "", chain_arg or "", eff_exclude_private, limit_val),
                        viewer_hash=str(eff_viewer.viewer_clearance_hash),
                        sig=fo_sig,
                        compute_fn=_compute_followons,
                        bypass_cache=force,
                    )
                except cns_followon.FollowOnError as exc:
                    self._send_json(
                        400,
                        {"ok": False, "error": "invalid_followon_query", "message": str(exc)},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if _etag_matches(
                    self.headers.get("If-None-Match"),
                    etag,
                    viewer_clearance_hash=str(eff_viewer.viewer_clearance_hash),
                ):
                    self._send_304(etag, vary=_SCOPE_VARY_HEADERS)
                    return
                qs_inm = (qs.get("if_none_match") or [""])[0].strip()
                if qs_inm and _etag_matches(
                    qs_inm,
                    etag,
                    viewer_clearance_hash=str(eff_viewer.viewer_clearance_hash),
                ):
                    unchanged_bytes = json.dumps({"unchanged": True, "etag": etag}, ensure_ascii=False).encode("utf-8")
                    self._send(
                        200,
                        "application/json; charset=utf-8",
                        unchanged_bytes,
                        head_only=head_only,
                        etag=etag,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    raw_bytes,
                    head_only=head_only,
                    etag=etag,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/openapi/specs":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                if cns_openapi is None:
                    self._send_json(503, {"ok": False, "error": "openapi_unavailable"}, head_only=head_only)
                    return
                specs = cns_openapi.list_openapi_specs(target_ctx.repo_root)
                self._send_json(200, {"ok": True, "count": len(specs), "specs": specs}, head_only=head_only)
                return
            if route_path == "/api/replay/download":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                fmt = (qs.get("format") or ["html"])[0].strip().lower()
                epic_param = (qs.get("epic") or qs.get("epic_id") or [""])[0].strip() or None
                theme = (qs.get("theme") or ["auto"])[0].strip().lower()
                raw_cost = (qs.get("include_cost") or ["0"])[0].strip().lower()
                if raw_cost in ("1", "true", "yes", "on"):
                    inc_cost = True
                elif raw_cost in ("0", "false", "no", "off", ""):
                    inc_cost = False
                else:
                    self._send_json(
                        400,
                        {"error": "invalid_include_cost", "message": "include_cost must be 0 or 1."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                try:
                    artifact = cns_control.build_replay_artifact(
                        target_ctx.repo_root,
                        fmt=fmt,
                        epic_id=epic_param,
                        theme=theme,
                        include_cost=inc_cost,
                        exclude_private=req_excl,
                        viewer=req_viewer,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(
                        exc.status,
                        {"error": exc.code, "message": str(exc), **exc.extra},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                want_dl = (qs.get("download") or ["0"])[0].strip().lower() in ("1", "true", "yes")
                disp = f'attachment; filename="{artifact["filename"]}"' if want_dl else None
                self._send(
                    200,
                    artifact["content_type"],
                    artifact["bytes_data"],
                    head_only=head_only,
                    content_disposition=disp,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/worktrees":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                _req_viewer, req_excl = resolved
                try:
                    t_branch = _validate_safe_git_ref((qs.get("target_branch") or [""])[0])
                except ValueError as exc:
                    self._send_json(
                        400,
                        {"error": "invalid_target_branch", "message": str(exc)},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                wt_sig = target_ctx._compute_worktrees_sig(viewer=_req_viewer, bypass_memo=force)

                def _compute_worktrees() -> dict[str, Any]:
                    payload = _collect_worktrees_payload(target_ctx, target_branch=t_branch)
                    payload = dict(payload)
                    if req_excl:
                        payload["exclude_private"] = True
                    safe_wts: list[dict[str, Any]] = []
                    for w in payload.get("worktrees") or []:
                        if not isinstance(w, dict):
                            continue
                        bc = w.get("bound_card") if isinstance(w.get("bound_card"), dict) else {}
                        w_ep = str(w.get("epic_id") or bc.get("epic_id") or "")
                        w_cid = str(w.get("card_id") or bc.get("id") or bc.get("card_id") or "")
                        if (not w_ep or not w_cid) and "/" in str(bc.get("uid") or ""):
                            _bu_ep, _bu_cid = str(bc.get("uid") or "").split("/", 1)
                            w_ep = w_ep or _bu_ep
                            w_cid = w_cid or _bu_cid
                        if (w_ep or w_cid) and _card_access_forbidden_reason(
                            target_ctx, w_ep, w_cid, exclude_private=req_excl, viewer=_req_viewer
                        ):
                            continue
                        safe_wts.append(w)
                    payload["worktrees"] = safe_wts
                    return payload

                wt_max_age = min(max(target_ctx.cache_ttl_seconds, 0.0), 2.0)
                raw_bytes, etag = target_ctx.get_or_compute_endpoint_cache(
                    "worktrees",
                    (t_branch or "", bool(req_excl)),
                    viewer_hash=str(_req_viewer.viewer_clearance_hash),
                    sig=wt_sig,
                    compute_fn=_compute_worktrees,
                    bypass_cache=force,
                    max_age_seconds=wt_max_age,
                )
                if _etag_matches(
                    self.headers.get("If-None-Match"),
                    etag,
                    viewer_clearance_hash=str(_req_viewer.viewer_clearance_hash),
                ):
                    self._send_304(etag, vary=_SCOPE_VARY_HEADERS)
                    return
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    raw_bytes,
                    head_only=head_only,
                    etag=etag,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/card/attempts":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                qs_v = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs_v, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                epic_id = (qs.get("epic") or qs.get("epic_id") or [""])[0].strip()
                card_id = (qs.get("card") or qs.get("card_id") or [""])[0].strip()
                if not epic_id or not card_id:
                    self._send_json(
                        400,
                        {"error": "missing_card_selector", "message": "Provide ?epic=<EPIC>&card=<ID>."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if any(ch in card_id for ch in ("/", "\\", "..", "\x00")) or any(ch in epic_id for ch in ("/", "\\", "..", "\x00")):
                    self._send_json(
                        400,
                        {"error": "invalid_card_selector", "message": "Invalid epic or card selector."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                priv_reason = _card_access_forbidden_reason(target_ctx, epic_id, card_id, exclude_private=req_excl, viewer=req_viewer)
                if priv_reason:
                    self._send_json(
                        403,
                        {"error": "forbidden_path", "message": priv_reason},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if cns_rewind is None:
                    self._send_json(503, {"error": "rewind_module_unavailable"}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                    return
                try:
                    ep_obj = (
                        cns_control._resolve_epic(target_ctx.repo_root, epic_id, epic_mod)
                        if req_excl
                        else cns_control._resolve_epic_including_private(target_ctx.repo_root, epic_id, epic_mod)
                    )
                except cns_control.ControlError as exc:
                    self._send_json(
                        exc.status,
                        {"error": exc.code, "message": str(exc), **exc.extra},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                raw_attempts = cns_rewind.load_card_attempts(
                    target_ctx.repo_root,
                    ep_obj.name,
                    card_id,
                    include_patch=False,
                )
                sanitized_attempts = [_sanitize_attempt_record(rec) for rec in raw_attempts if isinstance(rec, dict)]
                has_pre_ref = False
                if cns_worktree is not None and cns_worktree.resolve_git_common_dir(target_ctx.repo_root) is not None:
                    has_pre_ref = bool(cns_rewind.resolve_pre_claim_ref(target_ctx.repo_root, ep_obj.name, card_id))
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "epic_id": ep_obj.name,
                        "card_id": card_id,
                        "attempts": sanitized_attempts,
                        "count": len(sanitized_attempts),
                        "has_pre_claim_ref": has_pre_ref,
                    },
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/finops/leaderboard":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                _req_viewer, req_excl = resolved
                if cns_finops is None:
                    self._send_json(503, {"error": "finops_module_unavailable"}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                    return
                epic_param = (qs.get("epic") or qs.get("epic_id") or [""])[0].strip() or None
                card_param = (qs.get("card") or qs.get("card_id") or [""])[0].strip() or None
                want_share = (qs.get("share_card") or ["0"])[0].strip().lower() in ("1", "true", "yes")
                anonymize = (qs.get("anonymize") or ["1"])[0].strip().lower() not in ("0", "false", "no")
                raw_since_days = (qs.get("since_days") or [""])[0].strip().lower()
                since_days_val: int | None = None
                if raw_since_days and raw_since_days not in ("all", "0"):
                    try:
                        parsed_sd = int(raw_since_days)
                    except ValueError:
                        self._send_json(
                            400,
                            {"ok": False, "error": "invalid_since_days", "message": "since_days must be a positive integer or 'all'"},
                            head_only=head_only,
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                    if parsed_sd < 0:
                        self._send_json(
                            400,
                            {"ok": False, "error": "invalid_since_days", "message": "since_days must be non-negative or 'all'"},
                            head_only=head_only,
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                    since_days_val = parsed_sd if parsed_sd > 0 else None
                raw_billing_mode = (qs.get("billing_mode") or [""])[0].strip()
                billing_mode_param: str | None = None
                if raw_billing_mode:
                    billing_mode_param = _normalize_billing_mode(raw_billing_mode)
                    if billing_mode_param is None:
                        self._send_json(
                            400,
                            {
                                "ok": False,
                                "error": "invalid_billing_mode",
                                "message": "billing_mode must be 'api' or 'subscription'",
                            },
                            head_only=head_only,
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                eff_billing_mode = (
                    billing_mode_param
                    if billing_mode_param is not None
                    else _resolve_repo_finops_billing_mode(target_ctx.repo_root)
                )
                fo_lb_sig = target_ctx._compute_repo_snapshot_sig(viewer=_req_viewer, bypass_memo=force)

                def _compute_finops_lb() -> dict[str, Any]:
                    lb_kwargs: dict[str, Any] = {
                        "epic_filter": epic_param,
                        "card_filter": card_param,
                        "include_private": not req_excl,
                    }
                    _lb_params: dict[str, Any] = {}
                    try:
                        _lb_sig = inspect.signature(cns_finops.compute_finops_leaderboard)
                        _lb_params = dict(_lb_sig.parameters)
                        if "since_days" in _lb_params:
                            lb_kwargs["since_days"] = since_days_val
                        if "billing_mode" in _lb_params:
                            lb_kwargs["billing_mode"] = eff_billing_mode
                    except (TypeError, ValueError):
                        pass
                    lb = cns_finops.compute_finops_leaderboard(
                        target_ctx.repo_root,
                        **lb_kwargs,
                    )
                    summary_out = dict(lb.get("summary") or {})
                    resolved_bm = _normalize_billing_mode(summary_out.get("billing_mode")) or eff_billing_mode
                    summary_out["billing_mode"] = resolved_bm
                    summary_out["is_subscription_mode"] = resolved_bm == "subscription"
                    summary_out["cost_basis"] = (
                        "api_equivalent_estimate"
                        if resolved_bm == "subscription"
                        else "api_billed_or_estimated"
                    )
                    p_status = dict(lb.get("pricing_status") or {})
                    p_status.pop("pricing_path", None)
                    warnings_out = [
                        cns_rewind.strip_host_paths(str(w)) if cns_rewind is not None else str(w)
                        for w in (lb.get("pricing_warnings") or [])
                    ]
                    payload_out: dict[str, Any] = {
                        "ok": True,
                        "version": lb.get("version", 1),
                        "generated_at": lb.get("generated_at", ""),
                        "exclude_private": req_excl,
                        "billing_mode": resolved_bm,
                        "filters": lb.get("filters") or {},
                        "rows": lb.get("rows") or [],
                        "by_stage": lb.get("by_stage") or [],
                        "summary": summary_out,
                        "pricing_status": p_status,
                        "pricing_warnings": warnings_out,
                    }
                    if want_share:
                        payload_out["share_card_markdown"] = cns_finops.format_share_card(
                            lb,
                            repo_root=target_ctx.repo_root,
                            anonymize=anonymize,
                            include_repo_name=False,
                        )
                    return payload_out

                raw_bytes, etag = target_ctx.get_or_compute_endpoint_cache(
                    "finops_leaderboard",
                    (
                        epic_param or "",
                        card_param or "",
                        bool(req_excl),
                        want_share,
                        anonymize,
                        since_days_val,
                        eff_billing_mode,
                    ),
                    viewer_hash=str(_req_viewer.viewer_clearance_hash),
                    sig=fo_lb_sig,
                    compute_fn=_compute_finops_lb,
                    bypass_cache=force,
                )
                if _etag_matches(
                    self.headers.get("If-None-Match"),
                    etag,
                    viewer_clearance_hash=str(_req_viewer.viewer_clearance_hash),
                ):
                    self._send_304(etag, vary=_SCOPE_VARY_HEADERS)
                    return
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    raw_bytes,
                    head_only=head_only,
                    etag=etag,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/recall":
                cns_recall_mod = _load_eos_recall()
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                if cns_recall_mod is None:
                    self._send_json(503, {"error": "recall_module_unavailable"}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                    return
                q_param = (qs.get("q") or [""])[0]
                epic_param = (qs.get("epic") or qs.get("epic_id") or [""])[0].strip() or None
                no_decay = (qs.get("no_decay") or ["0"])[0].strip().lower() in ("1", "true", "yes")
                reinforce_raw = (qs.get("reinforce") or [""])[0].strip().lower()
                reinforce_flag = False if reinforce_raw in ("0", "false", "no") else True
                raw_limit = (qs.get("limit") or ["12"])[0].strip()
                try:
                    limit_val = max(1, min(100, int(raw_limit)))
                except ValueError:
                    self._send_json(
                        400,
                        {"error": "invalid_limit", "message": "limit must be an integer."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                try:
                    recall_res = cns_recall_mod.query_recall(
                        target_ctx.repo_root,
                        q_param,
                        epic=epic_param,
                        no_decay=no_decay,
                        limit=limit_val,
                        reinforce=reinforce_flag,
                        exclude_private=bool(req_viewer.is_static_export or req_viewer.visible.issubset({"public"})),
                        viewer=req_viewer,
                        is_static_export=bool(req_viewer.is_static_export),
                    )
                except (cns_recall_mod.RecallError, ValueError) as exc:
                    self._send_json(
                        400,
                        {"error": "recall_failed", "message": str(exc)},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "repo_id": target_ctx.repo_id,
                        "exclude_private": req_excl,
                        "visible_scopes": sorted(req_viewer.visible),
                        **recall_res,
                    },
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/recall/graph":
                cns_recall_mod = _load_eos_recall()
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                if cns_recall_mod is None or not hasattr(cns_recall_mod, "export_recall_graph"):
                    self._send_json(503, {"error": "recall_module_unavailable"}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                    return
                force_refresh = (qs.get("refresh") or ["0"])[0].strip().lower() in ("1", "true", "yes")
                viewer_clearance_hash = str(req_viewer.viewer_clearance_hash)
                recall_cache_sig = None if force_refresh else _recall_graph_cache_sig(
                    target_ctx,
                    cns_recall_mod,
                    viewer=req_viewer,
                    bypass_memo=True,
                )

                def _compute_recall_graph() -> dict[str, Any]:
                    graph_res = cns_recall_mod.export_recall_graph(
                        target_ctx.repo_root,
                        exclude_private=bool(req_viewer.is_static_export or req_viewer.visible.issubset({"public"})),
                        viewer=req_viewer,
                        is_static_export=bool(req_viewer.is_static_export),
                        refresh=force_refresh,
                    )
                    return {
                        "ok": True,
                        "repo_id": target_ctx.repo_id,
                        "exclude_private": req_excl,
                        "visible_scopes": sorted(req_viewer.visible),
                        **graph_res,
                    }

                def _post_recall_graph_sig() -> str | None:
                    return _recall_graph_cache_sig(
                        target_ctx,
                        cns_recall_mod,
                        viewer=req_viewer,
                        bypass_memo=True,
                    )

                try:
                    raw_bytes, etag = target_ctx.get_or_compute_endpoint_cache(
                        "recall_graph",
                        (target_ctx.repo_id, viewer_clearance_hash, bool(req_excl)),
                        viewer_hash=viewer_clearance_hash,
                        sig=recall_cache_sig,
                        compute_fn=_compute_recall_graph,
                        post_sig_fn=_post_recall_graph_sig,
                        bypass_cache=force_refresh,
                        max_age_seconds=60.0,
                    )
                except (cns_recall_mod.RecallError, ValueError) as exc:
                    self._send_json(
                        400,
                        {"error": "recall_graph_failed", "message": str(exc)},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if not force_refresh and _etag_matches(
                    self.headers.get("If-None-Match"),
                    etag,
                    viewer_clearance_hash=viewer_clearance_hash,
                ):
                    self._send_304(etag, vary=_SCOPE_VARY_HEADERS)
                    return
                self._send(
                    200,
                    "application/json; charset=utf-8",
                    raw_bytes,
                    head_only=head_only,
                    etag=etag,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/wake-triggers":
                cns_triggers_mod = _load_eos_triggers()
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                if cns_triggers_mod is None:
                    self._send_json(503, {"error": "triggers_module_unavailable"}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                    return
                epic_param = (qs.get("epic") or qs.get("epic_id") or [""])[0].strip() or None
                trig_res = cns_triggers_mod.scan_repo_wake_triggers(
                    target_ctx.repo_root,
                    epic_filter=epic_param,
                    exclude_private=req_excl,
                    viewer=req_viewer,
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "repo_id": target_ctx.repo_id,
                        "writable": target_ctx.writable,
                        "exclude_private": req_excl,
                        **trig_res,
                    },
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/bakeoffs":
                cns_bakeoff_mod = _load_eos_bakeoff()
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                _req_viewer, req_excl = resolved
                if cns_bakeoff_mod is None:
                    self._send_json(503, {"error": "bakeoff_module_unavailable"}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                    return
                raw_limit = (qs.get("limit") or ["20"])[0].strip()
                try:
                    limit_val = max(1, min(50, int(raw_limit)))
                except ValueError:
                    self._send_json(
                        400,
                        {"error": "invalid_limit", "message": "limit must be an integer."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                raw_reports = cns_bakeoff_mod.list_bakeoff_reports(target_ctx.repo_root, limit=limit_val)
                safe_reports: list[dict[str, Any]] = []
                for rep in raw_reports:
                    if not isinstance(rep, dict):
                        continue
                    c_uid = str(rep.get("card_uid") or "").strip()
                    if req_excl and rep.get("card_is_private"):
                        continue
                    if "/" in c_uid:
                        c_ep, c_id = c_uid.split("/", 1)
                        if _card_access_forbidden_reason(target_ctx, c_ep, c_id, exclude_private=req_excl, viewer=_req_viewer):
                            continue
                    clean_rep = dict(rep)
                    clean_rep.pop("report_path", None)
                    for st_k in ("stack_a", "stack_b"):
                        st_obj = clean_rep.get(st_k)
                        if isinstance(st_obj, dict):
                            st_copy = dict(st_obj)
                            st_copy.pop("worktree_path", None)
                            st_copy.pop("worktree", None)
                            clean_rep[st_k] = st_copy
                    clean_rep["scorecard_svg"] = cns_bakeoff_mod.render_bakeoff_scorecard_svg(
                        clean_rep, repo_root=target_ctx.repo_root
                    )
                    safe_reports.append(clean_rep)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "repo_id": target_ctx.repo_id,
                        "exclude_private": req_excl,
                        "count": len(safe_reports),
                        "reports": safe_reports,
                    },
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/autopilot/status":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                raw_ep = (qs.get("exclude_private") or [""])[0].strip().lower()
                explicit_excl = bool(target_ctx.exclude_private or raw_ep in ("1", "true", "yes", "on"))
                ap_payload = _collect_autopilot_status_payload(
                    target_ctx, exclude_private=explicit_excl, viewer=req_viewer
                )
                self._send_json(200, ap_payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/autopilot/report":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                raw_ep = (qs.get("exclude_private") or [""])[0].strip().lower()
                explicit_excl = bool(target_ctx.exclude_private or raw_ep in ("1", "true", "yes", "on"))
                since_arg = (qs.get("since") or ["24h"])[0].strip() or "24h"
                raw_hist = (qs.get("history") or ["10"])[0].strip()
                try:
                    hist_val = max(1, min(100, int(raw_hist)))
                except (TypeError, ValueError):
                    self._send_json(
                        400,
                        {"error": "invalid_history", "message": "history must be an integer 1..100"},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                epic_arg = (qs.get("epic") or [""])[0].strip() or None
                inc_md = (qs.get("include_markdown") or ["0"])[0].strip().lower() in ("1", "true", "yes")
                try:
                    rep_payload = _collect_autopilot_report_payload(
                        target_ctx,
                        since=since_arg,
                        history=hist_val,
                        epic_id=epic_arg,
                        include_markdown=inc_md,
                        exclude_private=explicit_excl,
                        viewer=req_viewer,
                    )
                except ValueError as exc:
                    self._send_json(
                        400,
                        {"error": "invalid_report_query", "message": str(exc)},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                self._send_json(200, rep_payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/autopilot/dry-run":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                epic_arg = (qs.get("epic") or [""])[0].strip() or None
                profile_arg = (qs.get("profile") or ["basic"])[0].strip() or "basic"
                raw_mw = (qs.get("max_workers") or [""])[0].strip()
                mw_val: int | None = None
                if raw_mw:
                    try:
                        mw_val = max(1, int(raw_mw))
                    except (TypeError, ValueError):
                        self._send_json(
                            400,
                            {"error": "invalid_max_workers", "message": "max_workers must be >= 1"},
                            head_only=head_only,
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                raw_ep_dr = (qs.get("exclude_private") or [""])[0].strip().lower()
                explicit_ep_dr = True if (target_ctx.exclude_private or raw_ep_dr in ("1", "true", "yes", "on")) else None
                try:
                    dr_payload = _collect_autopilot_dry_run_payload(
                        target_ctx,
                        epic_id=epic_arg,
                        profile_name=profile_arg,
                        max_workers=mw_val,
                        exclude_private=explicit_ep_dr,
                        viewer=req_viewer,
                    )
                except Exception as exc:  # noqa: BLE001
                    self._send_json(
                        400,
                        {"error": "dry_run_failed", "message": cns_secret_patterns.redact_secrets(str(exc))[:240]},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                self._send_json(200, dr_payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/governance/state":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                self._send_json(
                    200,
                    _collect_governance_state_payload(target_ctx, viewer=req_viewer),
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/flight-recorder":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                raw_lim = (qs.get("limit") or ["100"])[0]
                try:
                    lim_val = max(1, min(500, int(raw_lim)))
                except (TypeError, ValueError):
                    lim_val = 100
                self._send_json(
                    200,
                    _collect_flight_recorder_payload(target_ctx, limit=lim_val, viewer=req_viewer),
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/health":
                snap = ctx.get_snapshot(force=False, allow_stale_when_busy=True)
                srv_port = int(self.server.server_address[1]) if hasattr(self, "server") and getattr(self.server, "server_address", None) else None
                svs = _compute_server_version_status(
                    boot_eos_version,
                    boot_assets_sig,
                    restart_command=_build_live_restart_command(ctx, port=srv_port),
                )
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "read_only": not ctx.writable,
                        "writable": ctx.writable,
                        "forced_readonly": ctx.forced_readonly,
                        "untrusted_forced_readonly": ctx.forced_readonly,
                        "trust_status": ctx.trust_status,
                        "trust_warnings": list(ctx.trust_warnings),
                        "repo_id": (snap.get("meta") or {}).get("repo_id") or ctx.repo_id,
                        "snapshot_hash": (snap.get("meta") or {}).get("snapshot_hash"),
                        "cns_version": boot_eos_version,
                        "server_version_status": svs,
                    },
                    head_only=head_only,
                )
                return
            if route_path == "/api/doctor/notice":
                self._send_json(200, ctx.post_upgrade_notice_state(), head_only=head_only)
                return
            if route_path == "/api/cards/lifecycle":
                if cns_card_lifecycle is None:
                    self._send_json(503, {"error": "card_lifecycle_unavailable"}, head_only=head_only)
                    return
                resolved = self._resolve_request_viewer_or_400(ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                self._send_json(
                    200,
                    _collect_cards_lifecycle_payload(ctx, exclude_private=req_excl, viewer=req_viewer),
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/intake/routes":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                st_code, payload = _collect_intake_routes_payload(
                    target_ctx, exclude_private=req_excl, viewer=req_viewer
                )
                self._send_json(st_code, payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/gc/shipped":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                gc_mod = _load_cns_gc()
                if gc_mod is None:
                    self._send_json(503, {"error": "gc_module_unavailable"}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                    return
                report = gc_mod.scan_shipped_drift(
                    target_ctx.repo_root,
                    include_private=not req_excl,
                    epic_mod=epic_mod,
                    viewer=req_viewer,
                )
                self._send_json(
                    200,
                    _sanitize_gc_report(
                        report,
                        repo_id=target_ctx.repo_id,
                        exclude_private=req_excl,
                    ),
                    head_only=head_only,
                    vary=_SCOPE_VARY_HEADERS,
                )
                return
            if route_path == "/api/upstream/status":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo}, head_only=head_only)
                        return
                    target_ctx = found_ctx
                if _load_cns_upstream() is None:
                    self._send_json(503, {"ok": False, "error": "upstream_module_unavailable"}, head_only=head_only)
                    return
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs, head_only=head_only)
                if resolved is None:
                    return
                eff_viewer, _eff_excl = resolved
                eff_exclude_private = bool(eff_viewer.is_static_export or not eff_viewer.can_see("local_private"))
                payload = _collect_upstream_watch_summary(
                    target_ctx.repo_root,
                    exclude_private=eff_exclude_private,
                )
                payload["repo_id"] = target_ctx.repo_id
                payload["exclude_private"] = eff_exclude_private
                payload["visible_scopes"] = sorted(eff_viewer.visible)
                payload["viewer_clearance_hash"] = eff_viewer.viewer_clearance_hash
                self._send_json(200, payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/card/cloud-brief":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"ok": False, "error": "unknown_repo", "repo_id": req_repo}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                        return
                    target_ctx = found_ctx
                qs_v = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs_v, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, req_excl = resolved
                epic_id = (qs.get("epic") or qs.get("epic_id") or [""])[0].strip()
                card_id = (qs.get("card") or qs.get("card_id") or [""])[0].strip()
                provider = (qs.get("provider") or ["generic"])[0].strip().lower() or "generic"
                if not epic_id or not card_id:
                    self._send_json(
                        400,
                        {"ok": False, "error": "missing_card_selector", "message": "Provide ?epic=<EPIC>&card=<ID>."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if any(ch in card_id for ch in ("/", "\\", "..", "\x00")) or any(ch in epic_id for ch in ("/", "\\", "..", "\x00")):
                    self._send_json(
                        400,
                        {"ok": False, "error": "invalid_card_selector", "message": "Invalid epic or card selector."},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                priv_reason = _card_access_forbidden_reason(
                    target_ctx, epic_id, card_id, exclude_private=req_excl, viewer=req_viewer
                )
                if priv_reason:
                    self._send_json(
                        403,
                        {
                            "ok": False,
                            "error": "cloud_brief_private_card_blocked",
                            "gate_decision": "deny_local_private_card",
                            "message": priv_reason,
                        },
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if cns_cloud_brief is None:
                    self._send_json(
                        503,
                        {"ok": False, "error": "cloud_brief_module_unavailable"},
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                # Unconditionally refuse local_private cards even to a local owner tab (D-20261220-06).
                uncond_priv_reason = _card_access_forbidden_reason(
                    target_ctx, epic_id, card_id, exclude_private=True, viewer=None
                )
                gate_decision = cns_cloud_brief.evaluate_cloud_dispatch_gate(
                    cloud_runner_opted_in=True,
                    kill_or_pause_active=False,
                    card_is_local_private=bool(uncond_priv_reason),
                    scope_allowed_for_posture=True,
                    priv06_and_secrets_clean=True,
                    quarantine_and_approval_clear=True,
                    budget_and_lease_ok=True,
                )
                if gate_decision != "allow_cloud_dispatch":
                    self._send_json(
                        403,
                        {
                            "ok": False,
                            "error": "cloud_brief_private_card_blocked",
                            "gate_decision": gate_decision,
                            "message": uncond_priv_reason or "Private cards stay on your machine and cannot be sent to external cloud agents.",
                        },
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                try:
                    brief = cns_cloud_brief.build_cloud_brief(
                        target_ctx.repo_root,
                        card_id,
                        epic=epic_id,
                        provider=provider,
                        acquire_lease=False,
                    )
                except cns_cloud_brief.CloudBriefPrivacyError as exc:
                    self._send_json(
                        403,
                        {
                            "ok": False,
                            "error": "cloud_brief_private_card_blocked",
                            "gate_decision": "deny_local_private_card",
                            "message": cns_secret_patterns.redact_secrets(str(exc)),
                        },
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                except cns_cloud_brief.CloudBriefError as exc:
                    err_txt = str(exc)
                    st = 404 if ("not found" in err_txt.lower() or "not readable" in err_txt.lower()) else 400
                    self._send_json(
                        st,
                        {
                            "ok": False,
                            "error": "cloud_brief_unavailable",
                            "message": cns_secret_patterns.redact_secrets(err_txt),
                        },
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                except Exception as exc:  # noqa: BLE001
                    self._send_json(
                        500,
                        {
                            "ok": False,
                            "error": "cloud_brief_error",
                            "message": cns_secret_patterns.redact_secrets(str(exc)),
                        },
                        head_only=head_only,
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                brief_out = dict(brief)
                brief_out["gate_decision"] = gate_decision
                self._send_json(200, brief_out, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path == "/api/cloud/status":
                req_repo = (qs.get("repo") or [""])[0].strip()
                target_ctx = ctx
                if req_repo and not repo_scoped:
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"ok": False, "error": "unknown_repo", "repo_id": req_repo}, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                        return
                    target_ctx = found_ctx
                qs_v = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
                resolved = self._resolve_request_viewer_or_400(target_ctx, qs_v, head_only=head_only)
                if resolved is None:
                    return
                req_viewer, _req_excl = resolved
                payload = _collect_cloud_status_payload(
                    target_ctx.repo_root,
                    repo_id=target_ctx.repo_id,
                    viewer=req_viewer,
                )
                self._send_json(200, payload, head_only=head_only, vary=_SCOPE_VARY_HEADERS)
                return
            if route_path.startswith("/api/ext/"):
                if self._try_dispatch_extension_route(ctx, "GET", route_path, qs=qs, head_only=head_only):
                    return
            self._send_json(404, {"error": "not_found"}, head_only=head_only)

        def _invoke_extension_handler(
            self,
            ctx: _RepoContext,
            route_spec: Mapping[str, Any],
            *,
            method: str,
            route_path: str,
            qs: dict[str, list[str]] | None = None,
            body: dict[str, Any] | None = None,
        ) -> tuple[int, dict[str, Any]]:
            handler = route_spec.get("handler")
            if not callable(handler):
                return 404, {"ok": False, "error": "extension_handler_missing"}
            context_obj: dict[str, Any] = {
                "repo_root": str(ctx.repo_root),
                "repo_id": ctx.repo_id,
                "exclude_private": bool(ctx.exclude_private),
                "writable": bool(ctx.writable),
                "method": method,
                "path": route_path,
                "query": {k: list(v) for k, v in (qs or {}).items()},
                "body": dict(body) if isinstance(body, dict) else {},
            }
            try:
                sig = inspect.signature(handler)
                params = list(sig.parameters.values())
                has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
                pos_params = [
                    p
                    for p in params
                    if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
                if has_var_kw:
                    raw_res = handler(**context_obj)
                elif not pos_params and not has_var_pos:
                    kw_subset = {
                        p.name: context_obj[p.name]
                        for p in params
                        if p.kind == inspect.Parameter.KEYWORD_ONLY and p.name in context_obj
                    }
                    raw_res = handler(**kw_subset)
                elif len(pos_params) == 1:
                    p0 = pos_params[0]
                    if p0.name in context_obj and p0.name not in ("context", "ctx", "req", "request", "payload"):
                        raw_res = handler(context_obj[p0.name])
                    else:
                        raw_res = handler(context_obj)
                else:
                    kw_args = {p.name: context_obj[p.name] for p in pos_params if p.name in context_obj}
                    raw_res = handler(**kw_args) if len(kw_args) == len(pos_params) else handler(context_obj)
            except Exception as exc:  # noqa: BLE001
                err_msg = cns_secret_patterns.redact_secrets(str(exc))
                if cns_rewind is not None:
                    err_msg = cns_rewind.strip_host_paths(err_msg)
                return 500, {"ok": False, "error": "extension_handler_error", "message": err_msg}

            status_code = 200
            payload_obj: Any = raw_res
            if (
                isinstance(raw_res, tuple)
                and len(raw_res) == 2
                and isinstance(raw_res[0], int)
                and 200 <= raw_res[0] <= 599
            ):
                status_code = int(raw_res[0])
                payload_obj = raw_res[1]
            if isinstance(payload_obj, Mapping):
                out = _json_safe_value(dict(payload_obj))
                out.setdefault("extension", str(route_spec.get("extension") or ""))
                return status_code, out
            return status_code, {
                "ok": True,
                "extension": str(route_spec.get("extension") or ""),
                "result": _json_safe_value(payload_obj),
            }

        def _try_dispatch_extension_route(
            self,
            ctx: _RepoContext,
            method: str,
            route_path: str,
            *,
            qs: dict[str, list[str]] | None = None,
            head_only: bool = False,
        ) -> bool:
            ext_mod = _load_cns_extensions()
            if ext_mod is None or not ext_mod.has_installed_extensions():
                return False
            try:
                routes = ext_mod.collect_dashboard_routes(repo_root=ctx.repo_root)
            except Exception as exc:  # noqa: BLE001
                err_msg = cns_secret_patterns.redact_secrets(str(exc))
                self._send_json(500, {"ok": False, "error": "extension_discovery_error", "message": err_msg}, head_only=head_only)
                return True
            matched = next(
                (r for r in routes if r.get("method") == method and r.get("path") == route_path),
                None,
            )
            if matched is None:
                return False
            if method == "POST":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "execute extension action")
                    return True
                if not self._check_csrf(ctx):
                    return True
                try:
                    raw_len = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    raw_len = -1
                if raw_len == 0:
                    body: dict[str, Any] | None = {}
                else:
                    body = self._read_json_body()
                    if body is None:
                        return True
                st_code, out_payload = self._invoke_extension_handler(
                    ctx, matched, method="POST", route_path=route_path, qs=qs, body=body
                )
                self._send_json(st_code, out_payload, head_only=head_only)
                return True
            st_code, out_payload = self._invoke_extension_handler(
                ctx, matched, method=method, route_path=route_path, qs=qs, body=None
            )
            self._send_json(st_code, out_payload, head_only=head_only)
            return True

        def _handle_post_fallback(self, ctx: _RepoContext, route_path: str, qs: dict[str, list[str]] | None = None) -> None:
            if route_path.startswith("/api/ext/"):
                if self._try_dispatch_extension_route(ctx, "POST", route_path, qs=qs, head_only=False):
                    return
            self._send_json(405, {"error": "read_only_server" if not ctx.writable else "method_not_allowed"})

        def _try_send_storage_error(self, exc: Exception, *, head_only: bool = False) -> bool:
            try:
                se = cns_control._storage_error_to_control_error(exc)
            except Exception:  # noqa: BLE001
                return False
            if se is None:
                return False
            redacted_msg = re.sub(
                r"cns://[^\s'\"`\)\]},;]+",
                "cns://<redacted>",
                str(se),
                flags=re.IGNORECASE,
            )
            self._send_json(
                se.status,
                {"ok": False, "error": se.code, "message": redacted_msg},
                head_only=head_only,
                vary=_SCOPE_VARY_HEADERS,
            )
            return True

        def do_GET(self) -> None:
            try:
                self._dispatch(head_only=False)
            except Exception as exc:  # noqa: BLE001
                if not self._try_send_storage_error(exc, head_only=False):
                    raise

        def do_HEAD(self) -> None:
            try:
                self._dispatch(head_only=True)
            except Exception as exc:  # noqa: BLE001
                if not self._try_send_storage_error(exc, head_only=True):
                    raise

        def _resolve_post_ctx_for_bind(self) -> _RepoContext:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path.startswith("/api/repos/"):
                rest = parsed.path[len("/api/repos/"):]
                req_repo, sep, subpath = rest.partition("/")
                found = repo_registry.get(req_repo)
                if found is not None and sep and subpath:
                    return found
            elif parsed.path.startswith("/api/"):
                qs_post = urllib.parse.parse_qs(parsed.query)
                req_repo = (qs_post.get("repo") or [""])[0].strip()
                if req_repo:
                    found = repo_registry.get(req_repo)
                    if found is not None:
                        return found
            return primary_ctx

        def do_POST(self) -> None:
            try:
                with cns_config.bind_repo_root(self._resolve_post_ctx_for_bind().repo_root):
                    self._handle_post()
            except LocalActorError as exc:
                self._send_json(403, {"error": "forbidden", "reason": "actor_mismatch", "message": str(exc)})
            except Exception as exc:  # noqa: BLE001
                if not self._try_send_storage_error(exc, head_only=False):
                    raise

        def _handle_post(self) -> None:
            if not self._check_host():
                return
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path.startswith("/api/repos/"):
                rest = parsed.path[len("/api/repos/"):]
                req_repo, sep, subpath = rest.partition("/")
                ctx = repo_registry.get(req_repo)
                if ctx is None:
                    self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo})
                    return
                if not sep or not subpath:
                    self._send_json(404, {"error": "not_found"})
                    return
                route_path = "/api/" + subpath
            else:
                ctx = primary_ctx
                route_path = parsed.path
                if route_path.startswith("/api/"):
                    qs_post = urllib.parse.parse_qs(parsed.query)
                    req_repo = (qs_post.get("repo") or [""])[0].strip()
                    if req_repo:
                        found_ctx = repo_registry.get(req_repo)
                        if found_ctx is None:
                            self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo})
                            return
                        ctx = found_ctx
            if ctx.writable:
                _ver_res = cns_config.check_min_cns_version(ctx.repo_root, mutating=True)
                if not _ver_res.get("ok", True):
                    self._send_json(
                        409,
                        {
                            "ok": False,
                            "error": "cns_version_mismatch",
                            "message": str(_ver_res.get("message") or "SwarmCNS version mismatch"),
                            "required": _ver_res.get("required"),
                            "current": _ver_res.get("current"),
                            "upgrade_hint": _ver_res.get("upgrade_hint"),
                        },
                    )
                    return

            if route_path == "/api/privacy/posture":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "change repository privacy posture")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                posture = str(body.get("repo_posture") or body.get("posture") or "").strip().lower()
                if posture not in cns_privacy.VALID_REPO_POSTURES:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "invalid_repo_posture",
                            "message": (
                                f"Invalid repo_posture {posture!r}; expected one of "
                                f"{', '.join(cns_privacy.VALID_REPO_POSTURES)}."
                            ),
                            "valid_postures": list(cns_privacy.VALID_REPO_POSTURES),
                        },
                    )
                    return
                try:
                    pin_res = cns_privacy.pin_repo_privacy_posture(
                        ctx.repo_root,
                        posture,
                        by="dashboard_human",
                        update_config=True,
                    )
                except cns_privacy.PrivacyPolicyError as exc:
                    self._send_json(400, {"ok": False, "error": exc.decision, "message": str(exc)})
                    return
                ctx.invalidate_cache()
                out_payload = _collect_privacy_posture_payload(ctx)
                out_payload["pin_result"] = pin_res
                self._send_json(200, out_payload)
                return

            if route_path == "/api/privacy/exception":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "grant privacy exception")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                rel_path = str(body.get("rel_path") or "").strip()
                rule_code = str(body.get("rule_code") or "").strip()
                reason = str(body.get("reason") or "").strip()
                raw_exp = body.get("expires_at")
                expires_at = str(raw_exp).strip() or None if raw_exp is not None else None
                if not rel_path or not rule_code or not reason:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "missing_exception_fields",
                            "message": "Provide rel_path, rule_code, and non-empty reason.",
                        },
                    )
                    return
                if rule_code.strip().lower() == "priv-08":
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "deny_hard_never_commit",
                            "message": f"Layer-0 rule {rule_code!r} cannot be bypassed by human exceptions.",
                        },
                    )
                    return
                try:
                    clean_rel = cns_privacy._normalize_rel_for_policy(ctx.repo_root, rel_path)
                    target_file = ctx.repo_root / clean_rel
                    if (
                        target_file.is_file()
                        and not target_file.is_symlink()
                        and target_file.resolve().is_relative_to(ctx.repo_root.resolve())
                        and not cns_secret_patterns.is_synthetic_fixture_path(clean_rel)
                    ):
                        raw_txt = target_file.read_text(encoding="utf-8", errors="replace")
                        if cns_secret_patterns.has_raw_credential(raw_txt):
                            self._send_json(
                                400,
                                {
                                    "ok": False,
                                    "error": "deny_hard_never_commit",
                                    "message": "Target file contains a Layer-0 raw credential, SSN, or payment PAN and cannot receive a privacy exception.",
                                },
                            )
                            return
                    exc_rec = cns_privacy.add_privacy_exception(
                        ctx.repo_root,
                        rel_path,
                        rule_code,
                        reason,
                        expires_at=expires_at,
                        granted_by="dashboard_human",
                        caller_surface="dashboard_human",
                    )
                except cns_privacy.PrivacyPolicyError as exc:
                    self._send_json(400, {"ok": False, "error": exc.decision, "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, "exception": exc_rec})
                return

            if route_path == "/api/privacy/exception-revoke":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "revoke privacy exception")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                exception_id = str(body.get("exception_id") or body.get("id") or "").strip()
                if not exception_id:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "missing_exception_id",
                            "message": "Provide exception_id.",
                        },
                    )
                    return
                try:
                    revoked = cns_privacy.revoke_privacy_exception(ctx.repo_root, exception_id)
                except cns_privacy.PrivacyPolicyError as exc:
                    self._send_json(400, {"ok": False, "error": exc.decision, "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, "revoked": bool(revoked)})
                return

            if route_path == "/api/ambient/resolve":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "resolve ambient conflict")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_ambient is None:
                    self._send_json(503, {"ok": False, "error": "ambient_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                conflict_id = str(body.get("conflict_id") or "").strip()
                answer = str(body.get("answer") or "").strip()
                if not conflict_id or not answer:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "missing_ambient_resolve_fields",
                            "message": "Provide non-empty conflict_id and answer.",
                        },
                    )
                    return
                answered_by = str(body.get("answered_by") or "owner").strip() or "owner"
                session_id = str(body.get("session_id") or "").strip()
                create_decision = bool(body.get("create_decision", False))
                try:
                    res = cns_ambient.resolve_ambient_conflict(
                        ctx.repo_root,
                        conflict_id=conflict_id,
                        answer=answer,
                        answered_by=answered_by,
                        answered_in_session=session_id,
                        create_decision=create_decision,
                    )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": "invalid_ambient_resolve", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, res)
                return

            if route_path == "/api/chains/control":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "control swarm chains")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_chain is None:
                    self._send_json(503, {"ok": False, "error": "chains_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                action = str(body.get("action") or "").strip().lower()
                chain_id = str(body.get("chain_id") or "").strip()
                actor = str(body.get("actor") or "owner").strip() or "owner"
                if action not in ("cancel", "tick", "approve"):
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "invalid_chain_action",
                            "message": "Provide action as 'cancel', 'tick', or 'approve'.",
                        },
                    )
                    return
                if action in ("cancel", "approve") and not chain_id:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "missing_chain_id",
                            "message": f"chain_id is required for action {action!r}.",
                        },
                    )
                    return
                try:
                    if action == "approve":
                        expected_sha = str(body.get("expected_sha256") or "").strip().lower()
                        if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
                            self._send_json(
                                400,
                                {
                                    "ok": False,
                                    "error": "invalid_expected_sha256",
                                    "message": "Chain approval requires a full 64-character hex expected_sha256.",
                                },
                            )
                            return
                        res = cns_chain.approve_chain(
                            ctx.repo_root,
                            chain_id,
                            confirm_sha=expected_sha,
                            actor=actor,
                        )
                    elif action == "cancel":
                        reason = str(body.get("reason") or "Cancelled via Dashboard").strip() or "Cancelled via Dashboard"
                        res = cns_chain.cancel_chain(
                            ctx.repo_root,
                            chain_id,
                            reason=reason,
                            actor=actor,
                        )
                    else:
                        if chain_id:
                            res = cns_chain.tick_chain(ctx.repo_root, chain_id=chain_id)
                        else:
                            res = cns_chain.tick_chain(ctx.repo_root, all_chains=True)
                except cns_chain.ChainError as exc:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "chain_control_failed",
                            "message": str(exc),
                        },
                    )
                    return
                ctx.invalidate_cache()
                self._send_json(200, res)
                return

            if route_path == "/api/followons/add":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "add follow-on")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_followon is None:
                    self._send_json(503, {"ok": False, "error": "followons_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                raw_opts = body.get("options")
                if isinstance(raw_opts, str):
                    opts_seq: list[str] = [o.strip() for o in re.split(r"[\n,]+", raw_opts) if o.strip()]
                elif isinstance(raw_opts, (list, tuple)):
                    opts_seq = [str(o).strip() for o in raw_opts if str(o).strip()]
                else:
                    opts_seq = []
                raw_owns = body.get("owns_paths")
                if isinstance(raw_owns, str):
                    owns_seq: list[str] = [p.strip() for p in re.split(r"[\n,]+", raw_owns) if p.strip()]
                elif isinstance(raw_owns, (list, tuple)):
                    owns_seq = [str(p).strip() for p in raw_owns if str(p).strip()]
                else:
                    owns_seq = []
                raw_tags = body.get("tags")
                if isinstance(raw_tags, str):
                    tags_seq: list[str] = [tg.strip() for tg in re.split(r"[\n,]+", raw_tags) if tg.strip()]
                elif isinstance(raw_tags, (list, tuple)):
                    tags_seq = [str(tg).strip() for tg in raw_tags if str(tg).strip()]
                else:
                    tags_seq = []
                resolved_post = self._resolve_request_viewer_or_400(ctx, urllib.parse.parse_qs(parsed.query))
                if resolved_post is None:
                    return
                req_viewer, _req_excl = resolved_post
                req_vis_raw = str(body.get("visibility")).strip() if body.get("visibility") is not None else None
                raw_scope_post = str(body.get("scope_id") or "").strip() or None
                req_scope_post: str | None = None
                if raw_scope_post is not None:
                    import cns_storage as _post_cs  # noqa: PLC0415

                    try:
                        req_scope_post = _post_cs.validate_scope_id(raw_scope_post)
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": "invalid_scope", "message": str(exc)})
                        return
                    if not req_viewer.can_see(req_scope_post):
                        self._send_json(
                            403,
                            {"ok": False, "error": "scope_forbidden", "message": f"Scope {req_scope_post!r} is outside viewer clearance."},
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                elif req_vis_raw and req_vis_raw.lower() in ("repo_private", "local_private") and not req_viewer.can_see(req_vis_raw.lower()):
                    self._send_json(
                        403,
                        {"ok": False, "error": "scope_forbidden", "message": f"Visibility {req_vis_raw!r} is outside viewer clearance."},
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                try:
                    res = cns_followon.add_followon(
                        ctx.repo_root,
                        kind=str(body.get("kind") or "explicit").strip().lower(),
                        title=str(body.get("title") or "").strip(),
                        summary=str(body.get("summary") or "").strip(),
                        severity=str(body.get("severity") or "P2").strip().upper(),
                        recommendation=str(body.get("recommendation") or "").strip(),
                        options=opts_seq,
                        source_epic=str(body.get("source_epic") or "").strip(),
                        source_card=str(body.get("source_card") or "").strip(),
                        source_stream=str(body.get("source_stream") or "").strip(),
                        source_swarm=str(body.get("source_swarm") or "").strip(),
                        source_chain=str(body.get("source_chain") or "").strip(),
                        created_by="owner",
                        visibility=req_vis_raw,
                        owns_paths=owns_seq,
                        tags=tags_seq,
                        unblocks_chain=str(body.get("unblocks_chain") or "").strip(),
                        unblocks_stream=str(body.get("unblocks_stream") or "").strip(),
                        scope_id=req_scope_post,
                    )
                except cns_privacy.PrivacyPolicyError as exc:
                    self._send_json(403, {"ok": False, "error": exc.decision, "message": str(exc)})
                    return
                except (cns_followon.FollowOnError, epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"ok": False, "error": "followon_add_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, res)
                return

            if route_path == "/api/followons/resolve":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "resolve follow-on")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_followon is None:
                    self._send_json(503, {"ok": False, "error": "followons_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                followon_id = str(body.get("followon_id") or body.get("id") or "").strip()
                if not followon_id:
                    self._send_json(400, {"ok": False, "error": "missing_followon_id", "message": "Provide followon_id."})
                    return
                action = str(body.get("action") or "answer").strip().lower()
                answer = str(body.get("answer") or "").strip()
                resolution = str(body.get("resolution") or "").strip()
                reason = str(body.get("reason") or "").strip()
                actor = str(body.get("actor") or body.get("by") or "owner").strip() or "owner"
                record_decision = bool(body.get("record_decision", False))
                epic_arg = str(body.get("epic") or "").strip() or None
                resolved_post = self._resolve_request_viewer_or_400(ctx, urllib.parse.parse_qs(parsed.query))
                if resolved_post is None:
                    return
                req_viewer, _req_excl = resolved_post
                try:
                    res = cns_followon.resolve_followon(
                        ctx.repo_root,
                        followon_id,
                        action=action,
                        resolution=resolution,
                        answer=answer,
                        reason=reason,
                        by=actor,
                        via="dashboard",
                        record_decision=record_decision,
                        epic=epic_arg,
                        viewer=req_viewer,
                    )
                except cns_privacy.PrivacyPolicyError as exc:
                    self._send_json(403, {"ok": False, "error": exc.decision, "message": str(exc)})
                    return
                except (cns_followon.FollowOnError, epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"ok": False, "error": "followon_resolve_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, res)
                return

            if route_path == "/api/followons/promote":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "promote follow-on")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_followon is None:
                    self._send_json(503, {"ok": False, "error": "followons_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                followon_id = str(body.get("followon_id") or body.get("id") or "").strip()
                if not followon_id:
                    self._send_json(400, {"ok": False, "error": "missing_followon_id", "message": "Provide followon_id."})
                    return
                epic_arg = str(body.get("epic") or "").strip() or None
                stage_arg = str(body.get("stage") or "").strip() or None
                priv_arg = body.get("private")
                priv_bool: bool | None = _meta_flag_truthy(priv_arg) if priv_arg is not None else None
                actor = str(body.get("actor") or body.get("created_by") or "owner").strip() or "owner"
                resolved_post = self._resolve_request_viewer_or_400(ctx, urllib.parse.parse_qs(parsed.query))
                if resolved_post is None:
                    return
                req_viewer, _req_excl = resolved_post
                try:
                    res = cns_followon.promote_followon(
                        ctx.repo_root,
                        followon_id,
                        epic=epic_arg,
                        stage=stage_arg,
                        private=priv_bool,
                        created_by=actor,
                        via="dashboard",
                        post_to_board=True,
                        viewer=req_viewer,
                    )
                except cns_privacy.PrivacyPolicyError as exc:
                    self._send_json(403, {"ok": False, "error": exc.decision, "message": str(exc)})
                    return
                except (cns_followon.FollowOnError, epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"ok": False, "error": "followon_promote_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, res)
                return

            if route_path == "/api/check-updates":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "check for upstream updates")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                force_check = bool(body.get("force", False))
                res = check_upstream_latest_release(ctx.repo_root, force=force_check)
                self._send_json(200, res)
                return

            if route_path == "/api/rules-check":
                if not self._check_csrf(ctx, endpoint_class="read_post"):
                    return
                if cns_rules_lint is None:
                    self._send_json(503, {"error": "rules_lint_unavailable"})
                    return
                report = cns_rules_lint.lint_repo_rules(ctx.repo_root)
                self._send_json(200, {"ok": True, "report": report})
                return

            if route_path == "/api/sentinels":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "manage sentinels")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_sentinel is None:
                    self._send_json(503, {"error": "sentinel_module_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                qs_sn = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                resolved_sn = self._resolve_request_viewer_or_400(ctx, qs_sn)
                if resolved_sn is None:
                    return
                req_viewer_sn, _ = resolved_sn
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by_agent", "by", "by_handle"))
                s_action = str(body.get("action") or "").strip().lower()
                slug = str(body.get("slug") or "").strip()
                req_scope_id = str(body.get("scope_id") or "").strip() or None
                try:
                    import cns_storage as _sn_storage  # type: ignore[import-not-found]
                except ImportError:  # pragma: no cover
                    from . import cns_storage as _sn_storage  # type: ignore[no-redef]
                try:
                    if req_scope_id is not None:
                        req_scope_id = _sn_storage.validate_scope_id(req_scope_id)
                        if not req_viewer_sn.can_see(req_scope_id):
                            raise _sn_storage.ScopeViolationError(
                                f"Viewer is not cleared for sentinel scope {req_scope_id!r}"
                            )
                    if s_action == "set":
                        comp_ep = (
                            [str(x).strip() for x in body.get("completed_epics") if str(x).strip()]
                            if isinstance(body.get("completed_epics"), list)
                            else None
                        )
                        gates_p = (
                            [str(x).strip() for x in body.get("gates_passed") if str(x).strip()]
                            if isinstance(body.get("gates_passed"), list)
                            else None
                        )
                        if not req_viewer_sn.can_see("local_private"):
                            probe_rec = [{"slug": slug, "completed_epics": comp_ep or []}]
                            if not streams.filter_sentinels_for_private(ctx.repo_root, probe_rec, viewer=req_viewer_sn):
                                raise _sn_storage.ScopeViolationError(
                                    f"Viewer is not cleared to modify private sentinel {slug!r}"
                                )
                        res = cns_sentinel.set_sentinel(
                            ctx.repo_root,
                            slug,
                            status=str(body.get("status") or ""),
                            head_sha=str(body.get("head_sha") or "").strip() or None,
                            ci_verified_green=bool(body.get("ci_verified_green", False)),
                            completed_epics=comp_ep,
                            gates_passed=gates_p,
                            next_series=str(body.get("next_series") or ""),
                            by_agent=actor_handle,
                            error_summary=str(body.get("error_summary") or ""),
                            notes=str(body.get("notes") or ""),
                            broadcast=bool(body.get("broadcast", False)),
                            scope_id=req_scope_id,
                        )
                    elif s_action == "clear":
                        if not req_viewer_sn.can_see("local_private"):
                            all_unfiltered = cns_sentinel.list_sentinels(ctx.repo_root, viewer=None)
                            matching_recs = [
                                r for r in all_unfiltered
                                if str(r.get("slug") or "").strip().lower() == slug.lower()
                            ]
                            if matching_recs and not streams.filter_sentinels_for_private(
                                ctx.repo_root, matching_recs, viewer=req_viewer_sn
                            ):
                                raise _sn_storage.ScopeViolationError(
                                    f"Viewer is not cleared to clear private sentinel {slug!r}"
                                )
                            probe_rec = [{"slug": slug, "completed_epics": []}]
                            if not streams.filter_sentinels_for_private(ctx.repo_root, probe_rec, viewer=req_viewer_sn):
                                raise _sn_storage.ScopeViolationError(
                                    f"Viewer is not cleared to clear private sentinel {slug!r}"
                                )
                        res = cns_sentinel.clear_sentinel(
                            ctx.repo_root,
                            slug,
                            scope_id=req_scope_id,
                            viewer=req_viewer_sn,
                        )
                    elif s_action == "sweep_completed":
                        res = cns_sentinel.sweep_completed_auto_sentinels(
                            ctx.repo_root,
                            dry_run=False,
                            viewer=req_viewer_sn,
                            sentinel_filter=lambda rows: streams.filter_sentinels_for_private(
                                ctx.repo_root, rows, viewer=req_viewer_sn
                            ),
                        )
                    else:
                        self._send_json(
                            400,
                            {"error": "invalid_sentinel_action", "message": "action must be 'set', 'clear', or 'sweep_completed'"},
                        )
                        return
                except _sn_storage.ScopeViolationError as exc:
                    self._send_json(403, {"error": "scope_violation", "message": str(exc)})
                    return
                except (cns_sentinel.SentinelError, ValueError) as exc:
                    self._send_json(400, {"error": "invalid_sentinel", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                sents = cns_sentinel.list_sentinels(ctx.repo_root, viewer=req_viewer_sn)
                sents = streams.filter_sentinels_for_private(ctx.repo_root, sents, viewer=req_viewer_sn)
                self._send_json(
                    200,
                    {"ok": True, "result": res, "sentinels": sents},
                    vary=_SCOPE_VARY_HEADERS,
                )
                return

            if route_path == "/api/board/applications":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "review community applications")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_community is None:
                    self._send_json(503, {"error": "community_module_unavailable"})
                    return
                apps_enabled, is_leader = _repo_applications_access(ctx)
                if not (apps_enabled and is_leader):
                    self._send_json(
                        403,
                        {
                            "error": "forbidden",
                            "message": "Community applications must be enabled and only the team leader may review applications.",
                        },
                    )
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle"))
                app_action = str(body.get("action") or "").strip().lower()
                app_id = str(body.get("application_id") or body.get("id") or "").strip()
                try:
                    if app_action == "accept":
                        raw_ttl = body.get("ttl_seconds")
                        ttl_val = int(raw_ttl) if raw_ttl is not None else None
                        res = cns_community.accept_application(
                            ctx.repo_root,
                            app_id,
                            role=str(body.get("role") or "").strip() or None,
                            handle=str(body.get("handle") or "").strip() or None,
                            ttl_seconds=ttl_val,
                            by_handle=actor_handle,
                        )
                    elif app_action == "decline":
                        res = cns_community.decline_application(
                            ctx.repo_root,
                            app_id,
                            reason=str(body.get("reason") or "Application not accepted at this time"),
                            by_handle=actor_handle,
                        )
                    else:
                        self._send_json(
                            400,
                            {"error": "invalid_application_action", "message": "action must be 'accept' or 'decline'"},
                        )
                        return
                except (cns_community.CommunityPolicyError, cns_board.BoardPolicyError) as exc:
                    self._send_json(403, {"error": "forbidden", "message": str(exc)})
                    return
                except (cns_community.CommunityError, ValueError) as exc:
                    self._send_json(400, {"error": "invalid_application", "message": str(exc)})
                    return
                if isinstance(res, dict) and "welcome_message" in res and "reply_markdown" not in res:
                    res = {**res, "reply_markdown": res["welcome_message"]}
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "result": res,
                        "applications": cns_community.list_applications(ctx.repo_root, status=None),
                        "snapshot": fresh,
                    },
                )
                return

            if route_path == "/api/templates/apply-blueprint":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "apply blueprints")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_blueprints is None:
                    self._send_json(503, {"error": "blueprints_module_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                epic_id = str(body.get("epic_id") or body.get("epic") or "").strip()
                blueprint_name = str(body.get("blueprint") or body.get("blueprint_name") or body.get("name") or "").strip()
                raw_vars = (
                    body.get("variables")
                    if isinstance(body.get("variables"), dict)
                    else (body.get("vars") if isinstance(body.get("vars"), dict) else {})
                )
                variables = {str(k): str(v) for k, v in raw_vars.items()}
                dry_run = bool(body.get("dry_run", False))
                try:
                    snap = ctx.get_snapshot(force=True, lite=True)
                    ep = cns_control._resolve_epic(ctx.repo_root, epic_id, epic_mod, snapshot=snap)
                    res = cns_blueprints.apply_blueprint(
                        ep,
                        blueprint_name,
                        epic_mod=epic_mod,
                        variables=variables,
                        dry_run=dry_run,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except (cns_blueprints.BlueprintError, epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"error": "blueprint_error", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                self._send_json(200, {"ok": True, "result": res, "snapshot": fresh})
                return

            if route_path == "/api/chat":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "use chat")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                snap = ctx.get_snapshot(force=False, allow_stale_when_busy=True)
                try:
                    result = cns_control.handle_chat_message(
                        ctx.repo_root,
                        snap,
                        str(body.get("message") or ""),
                        history=body.get("history") if isinstance(body.get("history"), list) else None,
                        writable=ctx.writable,
                    )
                except cns_control.ControlError as exc:
                    err_body = {"error": exc.code, "message": str(exc), **exc.extra}
                    if exc.code == "queue_rev_conflict":
                        ctx.invalidate_cache()
                        err_body["snapshot"] = ctx.get_snapshot(force=True)
                    self._send_json(exc.status, err_body)
                    return
                self._send_json(200, result)
                return

            if route_path == "/api/chat/new-phase":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "start a new chat phase")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                reason = str(body.get("reason") or "Started fresh chat phase from EOS Dashboard").strip()[:160]
                settings = cns_chat_store.load_settings(ctx.repo_root)
                archive = cns_chat_store.ChatArchive(ctx.repo_root)
                res = archive.start_new_phase(reason=reason)
                state_payload = archive.get_state(
                    budget_tokens=settings["context_budget_tokens"],
                    rollover_ratio=settings["auto_rollover_ratio"],
                )
                self._send_json(200, {"ok": True, **res, "state": state_payload})
                return

            if route_path == "/api/settings":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "update settings")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                scope = str(body.get("scope") or "global").strip().lower()
                if scope == "global":
                    if _is_global_settings_blocked(ctx):
                        self._send_json(
                            403,
                            {
                                "error": "global_settings_blocked",
                                "message": "Global ~/.eos/settings.json writes are blocked from joined or untrusted repository contexts; use scope='repo'.",
                            },
                        )
                        return
                pf_in: dict[str, Any] | None = None
                if "preflight" in body and body.get("preflight") is not None:
                    if not isinstance(body.get("preflight"), dict):
                        self._send_json(400, {"error": "invalid_preflight_settings", "message": "preflight must be a mapping"})
                        return
                    pf_in = dict(body["preflight"])
                    pf_errs = cns_config.validate_preflight_config({"preflight": pf_in})
                    if pf_errs:
                        self._send_json(400, {"error": "invalid_preflight_settings", "message": "; ".join(pf_errs)})
                        return

                finops_keys_present = (
                    "finops" in body
                    or "finops_auto_ingest_enabled" in body
                    or "finops_auto_ingest_cooldown_minutes" in body
                    or "finops_billing_mode" in body
                )
                finops_in: dict[str, Any] | None = None
                finops_bm_override: str | None = None
                finops_config_supports_bm = "billing_mode" in cns_config.load_finops_config({})
                if finops_keys_present:
                    raw_fn = body.get("finops")
                    if "finops" in body and raw_fn is not None and not isinstance(raw_fn, dict):
                        self._send_json(400, {"error": "invalid_finops_settings", "message": "finops must be a mapping"})
                        return
                    finops_in = dict(raw_fn) if isinstance(raw_fn, dict) else {}
                    if "finops_auto_ingest_enabled" in body and "auto_ingest_enabled" not in finops_in:
                        finops_in["auto_ingest_enabled"] = body.get("finops_auto_ingest_enabled")
                    if "finops_auto_ingest_cooldown_minutes" in body and "auto_ingest_cooldown_minutes" not in finops_in:
                        finops_in["auto_ingest_cooldown_minutes"] = body.get("finops_auto_ingest_cooldown_minutes")
                    if "finops_billing_mode" in body and "billing_mode" not in finops_in:
                        finops_in["billing_mode"] = body.get("finops_billing_mode")
                    if "billing_mode" in finops_in and finops_in["billing_mode"] is not None:
                        norm_bm = _normalize_billing_mode(finops_in["billing_mode"])
                        if norm_bm is None:
                            self._send_json(
                                400,
                                {
                                    "error": "invalid_finops_settings",
                                    "message": "finops.billing_mode must be 'api' or 'subscription'",
                                },
                            )
                            return
                        finops_in["billing_mode"] = norm_bm
                        finops_bm_override = norm_bm
                    fn_validate_in = (
                        finops_in
                        if finops_config_supports_bm
                        else {k: v for k, v in finops_in.items() if k != "billing_mode"}
                    )
                    fn_errs = cns_config.validate_finops_config({"finops": fn_validate_in})
                    if fn_errs:
                        self._send_json(400, {"error": "invalid_finops_settings", "message": "; ".join(fn_errs)})
                        return

                _repo_cfg_post_keys = {
                    "preflight",
                    "finops",
                    "finops_auto_ingest_enabled",
                    "finops_auto_ingest_cooldown_minutes",
                    "finops_billing_mode",
                }
                body_for_chat = {k: v for k, v in body.items() if k not in _repo_cfg_post_keys}
                has_chat_updates = any(k not in ("scope",) for k in body_for_chat)

                # Pre-validate repo config target and chat settings BEFORE writing either file
                # so a 400/403 error never leaves a partial write to cns/cns_repo_config.yaml.
                cfg_p: Path | None = None
                cur_cfg_to_write: dict[str, Any] | None = None
                if pf_in is not None or finops_in is not None:
                    cfg_p = cns_config.resolve_repo_config_file(ctx.repo_root)
                    if cfg_p is None:
                        cfg_p = ctx.repo_root / "cns" / "cns_repo_config.yaml"
                    if cfg_p.is_symlink():
                        self._send_json(403, {"error": "symlink_config", "message": "Refusing symlinked repo config"})
                        return
                    cur_cfg = (
                        cns_config.yaml_safe_load(cfg_p.read_text(encoding="utf-8"))
                        if cfg_p.is_file()
                        else {}
                    )
                    if not isinstance(cur_cfg, dict):
                        cur_cfg = {}
                    if pf_in is not None:
                        cur_cfg["preflight"] = cns_config.load_preflight_config({"preflight": pf_in})
                    if finops_in is not None:
                        merged_finops = dict(cur_cfg.get("finops")) if isinstance(cur_cfg.get("finops"), dict) else {}
                        prev_bm = _normalize_billing_mode(merged_finops.get("billing_mode"))
                        merged_finops.update(finops_in)
                        normalized_finops = dict(cns_config.load_finops_config({"finops": merged_finops}))
                        if not finops_config_supports_bm:
                            if finops_bm_override is not None:
                                normalized_finops["billing_mode"] = finops_bm_override
                            elif prev_bm is not None:
                                normalized_finops["billing_mode"] = prev_bm
                        cur_cfg["finops"] = normalized_finops
                    cur_cfg_to_write = cur_cfg

                if has_chat_updates:
                    try:
                        _prevalidate_chat_settings(ctx.repo_root, body_for_chat, scope=scope)
                    except ValueError as exc:
                        self._send_json(400, {"error": "invalid_settings", "message": str(exc)})
                        return

                try:
                    if has_chat_updates:
                        updated = cns_chat_store.save_settings(ctx.repo_root, body_for_chat, scope=scope)
                    else:
                        updated = cns_chat_store.load_settings(ctx.repo_root)
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_settings", "message": str(exc)})
                    return

                if cfg_p is not None and cur_cfg_to_write is not None:
                    cfg_p.parent.mkdir(parents=True, exist_ok=True)
                    import yaml as _yaml_pf  # noqa: PLC0415
                    from _atomic import atomic_write_text as _awt_pf  # noqa: PLC0415

                    _awt_pf(cfg_p, _yaml_pf.safe_dump(cur_cfg_to_write, sort_keys=False, allow_unicode=True), encoding="utf-8")
                    ctx.invalidate_cache()
                    clear_streams_settings_cache(repo_root=ctx.repo_root)
                elif has_chat_updates:
                    ctx.invalidate_cache()

                self._send_json(200, {"ok": True, "settings": _enrich_settings_payload(updated, repo_root=ctx.repo_root)})
                return

            if route_path == "/api/models/config":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "update model routing configuration")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                router_mod = _load_eos_llm_router()
                if router_mod is None:
                    self._send_json(503, {"ok": False, "error": "llm_router_unavailable"})
                    return
                scope = str(body.get("scope") or "repo").strip().lower()
                if scope == "global" and _is_global_settings_blocked(ctx):
                    self._send_json(
                        403,
                        {
                            "ok": False,
                            "error": "global_settings_blocked",
                            "message": "Global ~/.eos/settings.json writes are blocked from joined or untrusted repository contexts; use scope='repo'.",
                        },
                    )
                    return
                try:
                    _reject_raw_secret_fields(body, router_mod)
                    if isinstance(body.get("profiles"), dict):
                        for pcfg in body["profiles"].values():
                            if isinstance(pcfg, dict):
                                _reject_raw_secret_fields(pcfg, router_mod)
                    if scope == "global":
                        _save_global_models_config(ctx, body, router_mod)
                    elif scope == "clear_repo":
                        primary_root = router_mod._resolve_primary_repo_root(ctx.repo_root)
                        with router_mod.models_lock(primary_root):
                            mpath = router_mod.models_config_path(primary_root)
                            if mpath.exists() or mpath.parent.exists():
                                router_mod._write_json_0600(mpath, {})
                    else:
                        router_mod.save_models_config(
                            ctx.repo_root,
                            body,
                            merge=bool(body.get("merge", True)),
                        )
                    payload = _collect_models_config_payload(ctx)
                except router_mod.LlmRouterError as exc:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": exc.code,
                            "message": cns_secret_patterns.redact_secrets(str(exc)),
                        },
                    )
                    return
                except ValueError as exc:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "invalid_models_config",
                            "message": cns_secret_patterns.redact_secrets(str(exc)),
                        },
                    )
                    return
                ctx.invalidate_cache()
                self._send_json(200, payload)
                return

            if route_path == "/api/settings/test-connection":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "test model connection")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                router_mod = _load_eos_llm_router()
                if router_mod is None:
                    self._send_json(503, {"ok": False, "error": "llm_router_unavailable"})
                    return
                try:
                    _reject_raw_secret_fields(body, router_mod)
                    raw_pcfg = body.get("profile_config")
                    if isinstance(raw_pcfg, dict):
                        _reject_raw_secret_fields(raw_pcfg, router_mod)
                        prof_cfg: dict[str, Any] | None = dict(raw_pcfg)
                    elif any(k in body for k in ("provider", "model", "base_url", "api_key_env")):
                        prof_cfg = {
                            k: body[k]
                            for k in ("provider", "model", "base_url", "api_key_env", "cost_tier", "data_collection", "timeout_seconds")
                            if k in body
                        }
                    else:
                        prof_cfg = None
                    prof_name = str(body.get("profile_name") or body.get("profile") or "").strip() or None
                    surface_arg = str(body.get("surface") or "").strip() or None
                    raw_timeout = body.get("timeout_seconds", 12)
                    timeout_val = max(3, min(30, int(raw_timeout))) if not isinstance(raw_timeout, bool) else 12
                    if prof_cfg is not None:
                        router_mod.sanitize_profile(prof_name or "preview", prof_cfg, resolve_dns=False)
                    res = router_mod.test_model_connection(
                        ctx.repo_root,
                        profile_name=prof_name,
                        profile_config=prof_cfg,
                        surface=surface_arg,
                        timeout_seconds=timeout_val,
                    )
                except router_mod.LlmRouterError as exc:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": exc.code,
                            "status": exc.code,
                            "message": cns_secret_patterns.redact_secrets(str(exc)),
                        },
                    )
                    return
                except (TypeError, ValueError) as exc:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "invalid_test_connection_request",
                            "status": "invalid_request",
                            "message": cns_secret_patterns.redact_secrets(str(exc)),
                        },
                    )
                    return
                safe_res = {
                    "ok": bool(res.get("ok")),
                    "profile": str(res.get("profile") or ""),
                    "provider": str(res.get("provider") or ""),
                    "model": str(res.get("model") or ""),
                    "cost_tier": str(res.get("cost_tier") or "zero"),
                    "model_family": str(res.get("model_family") or "unknown"),
                    "api_key_env": str(res.get("api_key_env") or ""),
                    "api_key_present": bool(res.get("api_key_present", False)),
                    "status": str(res.get("status") or ("ok" if res.get("ok") else "error")),
                    "error": cns_secret_patterns.redact_secrets(str(res.get("error") or ""))[:320],
                    "latency_ms": int(res.get("latency_ms") or 0),
                }
                if ctx.exclude_private and safe_res["error"]:
                    safe_res["error"] = _sanitize_governance_payload_for_privacy(
                        safe_res["error"], ctx.repo_root, exclude_private=True
                    )
                self._send_json(200, safe_res)
                return

            if route_path == "/api/board/post":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "post to the board")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                local_ident, actor_handle = ctx.resolve_local_actor(body, keys=("from_agent", "by", "by_handle", "user"))
                eff_post_cfg = cns_config.load_repo_config(ctx.config_path, repo_root=ctx.repo_root)
                is_mu_post = cns_config.is_multi_user_mode(eff_post_cfg)
                local_role = str(local_ident.get("role") or ("leader" if not is_mu_post else "unknown")).strip().lower()
                local_uid_str = str(local_ident.get("uid") or "").strip()
                default_sender_type = "human_owner" if local_role == "leader" else "human_collaborator"
                if is_mu_post:
                    req_uid = str(body.get("uid") or "").strip()
                    if req_uid and local_uid_str and req_uid.lower() != local_uid_str.lower():
                        raise LocalActorError(
                            f"UID {req_uid!r} does not match local identity UID {local_uid_str!r} in multi_user mode."
                        )
                    req_sender_type = str(body.get("sender_type") or "").strip()
                    if req_sender_type and local_role != "leader" and req_sender_type == "human_owner":
                        raise LocalActorError(
                            f"Non-leader role {local_role!r} cannot forge sender_type='human_owner' in multi_user mode."
                        )
                    eff_user = actor_handle
                    eff_uid = local_uid_str or None
                    eff_sender_type = req_sender_type or default_sender_type
                else:
                    eff_user = str(body.get("user") or local_ident.get("handle") or actor_handle).strip() or actor_handle
                    eff_uid = str(body.get("uid") or local_uid_str).strip() or None
                    eff_sender_type = str(body.get("sender_type") or default_sender_type).strip() or default_sender_type
                raw_epic = str(body.get("epic") or "").strip()
                raw_to_epic = str(body.get("to_epic") or "").strip()
                post_card = str(body.get("card") or "").strip()
                if ctx.exclude_private:
                    epic_candidates: list[str] = []
                    for ep_cand in (raw_epic, raw_to_epic):
                        if ep_cand and ep_cand not in epic_candidates:
                            epic_candidates.append(ep_cand)
                    if epic_candidates:
                        for ep_cand in epic_candidates:
                            priv_reason = _card_access_forbidden_reason(ctx, ep_cand, post_card)
                            if priv_reason:
                                self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                                return
                    elif post_card:
                        priv_reason = _card_access_forbidden_reason(ctx, "", post_card)
                        if priv_reason:
                            self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                            return
                    try:
                        priv_scope = streams.collect_private_board_scope(ctx.repo_root)
                        norm_epic_tok = cns_board._normalize_epic_token(raw_epic) or raw_epic
                        norm_to_epic_tok = cns_board._normalize_epic_token(raw_to_epic) or raw_to_epic
                        synth_rec = {
                            "epic": norm_epic_tok,
                            "to_epic": norm_to_epic_tok,
                            "card": post_card,
                        }
                        if streams.is_board_record_private(synth_rec, priv_scope):
                            self._send_json(
                                403,
                                {
                                    "error": "forbidden_path",
                                    "message": "Access to private stream card refused.",
                                },
                            )
                            return
                    except Exception:  # noqa: BLE001 — fail closed on privacy scope errors
                        self._send_json(
                            403,
                            {
                                "error": "forbidden_path",
                                "message": "Access to private card refused.",
                            },
                        )
                        return
                post_kwargs: dict[str, Any] = {
                    "from_agent": actor_handle,
                    "user": eff_user,
                    "uid": eff_uid,
                    "to": str(body.get("to") or "@all").strip() or "@all",
                    "message": str(body.get("message") or ""),
                    "kind": str(body.get("kind") or "note"),
                    "reply_to": str(body.get("reply_to") or "").strip() or None,
                    "thread_id": str(body.get("thread_id") or "").strip() or None,
                    "role": str(body.get("role") or "").strip() or None,
                    "tool": "dashboard",
                    "epic": str(body.get("epic") or "").strip() or None,
                    "card": post_card or None,
                    "sender_type": eff_sender_type,
                }
                raw_to_epic = str(body.get("to_epic") or "").strip() or None
                if raw_to_epic and post_kwargs["to"] == "@all":
                    post_kwargs["to_epic"] = raw_to_epic
                    post_kwargs["allow_offline"] = bool(body.get("allow_offline", True))
                    if not post_kwargs.get("epic"):
                        post_kwargs["epic"] = raw_to_epic
                if body.get("priority") not in (None, ""):
                    post_kwargs["priority"] = str(body.get("priority")).strip()
                if "needs_human" in body:
                    post_kwargs["needs_human"] = bool(body.get("needs_human"))
                try:
                    post_sig = inspect.signature(cns_board.post_message)
                    post_params = post_sig.parameters
                    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in post_params.values())
                    if not has_varkw:
                        post_kwargs = {k: v for k, v in post_kwargs.items() if k in post_params}
                    entry = cns_board.post_message(ctx.repo_root, **post_kwargs)
                except (ValueError, cns_board.BoardPolicyError) as exc:
                    status_code = 403 if isinstance(exc, cns_board.BoardPolicyError) else 400
                    err_code = "forbidden" if status_code == 403 else "invalid_board_message"
                    self._send_json(status_code, {"error": err_code, "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(
                    200,
                    {"ok": True, "entry": entry, "board": ctx.collect_enriched_board()},
                )
                return

            if route_path == "/api/board/ack":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "acknowledge board messages")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                local_ident, actor_handle = ctx.resolve_local_actor(body, keys=("handle", "by", "by_handle"))
                eff_ack_cfg = cns_config.load_repo_config(ctx.config_path, repo_root=ctx.repo_root)
                local_ack_uid = str(local_ident.get("uid") or "").strip()
                req_ack_uid = str(body.get("uid") or "").strip()
                if cns_config.is_multi_user_mode(eff_ack_cfg):
                    if req_ack_uid and local_ack_uid and req_ack_uid.lower() != local_ack_uid.lower():
                        raise LocalActorError(
                            f"UID {req_ack_uid!r} does not match local identity UID {local_ack_uid!r} in multi_user mode."
                        )
                    ack_uid = local_ack_uid
                else:
                    ack_uid = req_ack_uid or local_ack_uid
                up_to_id = str(body.get("up_to_id") or "").strip() or None
                try:
                    ack_res = cns_board.ack_human_attention(
                        ctx.repo_root,
                        actor_handle,
                        uid=ack_uid,
                        up_to_id=up_to_id,
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_ack", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, "ack": ack_res, "board": ctx.collect_enriched_board()})
                return

            if route_path == "/api/board/moderate":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "moderate messages")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle"))
                mod_action = str(body.get("action") or "").strip().lower()
                item_id = str(body.get("item_id") or body.get("id") or "").strip()
                try:
                    if mod_action == "approve":
                        item_res = cns_board.approve_moderation_item(ctx.repo_root, item_id, by_handle=actor_handle)
                    elif mod_action == "edit_approve":
                        edited_msg = str(body.get("message") or body.get("edited_message") or "").strip()
                        item_res = cns_board.approve_moderation_item(
                            ctx.repo_root,
                            item_id,
                            by_handle=actor_handle,
                            edited_message=edited_msg,
                        )
                    elif mod_action == "reject":
                        reason = str(body.get("reason") or "").strip()
                        item_res = cns_board.reject_moderation_item(
                            ctx.repo_root,
                            item_id,
                            by_handle=actor_handle,
                            reason=reason,
                        )
                    else:
                        self._send_json(400, {"error": "invalid_moderation_action", "message": f"Unsupported moderation action {mod_action!r}"})
                        return
                except cns_board.BoardPolicyError as exc:
                    self._send_json(403, {"error": "forbidden", "message": str(exc)})
                    return
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_moderation", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, "item": item_res, "board": ctx.collect_enriched_board()})
                return

            if route_path == "/api/board/identity":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "update identity")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                new_handle_raw = str(body.get("handle") or body.get("new_handle") or "").strip()
                try:
                    valid_new = cns_config.validate_handle(new_handle_raw)
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_handle", "message": str(exc)})
                    return

                repo_cfg = cns_config.load_repo_config(ctx.config_path, repo_root=ctx.repo_root)
                team_cfg = cns_config.load_team_config(repo_cfg)
                local_ident = cns_config.resolve_local_identity(ctx.repo_root, repo_cfg)
                is_mu_ident = team_cfg.get("mode") == "multi_user"
                local_uid_id = str(local_ident.get("uid") or "").strip()
                local_role_id = str(local_ident.get("role") or "member").strip().lower()
                raw_req_uid = str(body.get("uid") or "").strip()
                if is_mu_ident and raw_req_uid and local_uid_id and raw_req_uid.lower() != local_uid_id.lower():
                    raise LocalActorError(
                        f"Cannot modify another user's identity UID {raw_req_uid!r} (local UID is {local_uid_id!r}) in multi_user mode."
                    )
                req_uid = local_uid_id if (is_mu_ident and local_uid_id) else (raw_req_uid or local_uid_id)
                cur_handle = str(local_ident.get("handle") or "").strip()
                display_name = str(body.get("display_name") or local_ident.get("display_name") or valid_new).strip() or valid_new
                role_val = str(body.get("role") or local_ident.get("role") or "member").strip().lower()
                if role_val not in cns_config.VALID_TEAM_ROLES:
                    role_val = "member"
                if is_mu_ident and role_val == "leader" and local_role_id != "leader":
                    raise LocalActorError(
                        f"Non-leader identity {cur_handle or local_uid_id!r} cannot self-register as role='leader' in multi_user mode."
                    )

                reg = cns_board.load_user_registry(ctx.repo_root)
                users_map = reg.get("users") if isinstance(reg.get("users"), dict) else {}
                existing_rec = None
                if req_uid and req_uid in users_map:
                    existing_rec = users_map[req_uid]
                elif cur_handle:
                    existing_rec = cns_board._find_registry_user(reg, uid=req_uid, handle=cur_handle)
                existing_uid = str((existing_rec or {}).get("uid") or "").strip()
                existing_handle = str((existing_rec or {}).get("handle") or cur_handle).strip()
                is_live_rename = bool(existing_uid) or bool(
                    team_cfg.get("members") and cns_config.find_team_member(team_cfg, uid=req_uid, handle=cur_handle)
                )

                if team_cfg.get("require_signed_board") and is_live_rename and valid_new.lower() != existing_handle.lower():
                    try:
                        signers_path = cns_board._resolve_allowed_signers_path(ctx.repo_root, team_cfg)
                    except cns_board.BoardPolicyError as exc:
                        self._send_json(403, {"error": "signed_board_rename_blocked", "message": str(exc)})
                        return
                    principals: set[str] = set()
                    if signers_path is not None and signers_path.is_file():
                        for line in signers_path.read_text(encoding="utf-8", errors="replace").splitlines():
                            stripped = line.strip()
                            if stripped and not stripped.startswith("#"):
                                first_col = stripped.split(None, 1)[0]
                                for principal in first_col.split(","):
                                    clean_p = principal.strip().lower()
                                    if clean_p:
                                        principals.add(clean_p)
                    if valid_new.lower() not in principals:
                        self._send_json(
                            403,
                            {
                                "error": "signed_board_rename_blocked",
                                "message": (
                                    f"Live handle rename to {valid_new!r} is refused while require_signed_board is enabled "
                                    "unless the new handle is mapped in allowed_signers."
                                ),
                            },
                        )
                        return

                try:
                    if existing_uid:
                        user_rec = cns_board.rename_user_handle(
                            ctx.repo_root,
                            existing_uid,
                            valid_new,
                            display_name=display_name or None,
                        )
                    else:
                        user_rec = cns_board.register_user_handle(
                            ctx.repo_root,
                            valid_new,
                            uid=req_uid or valid_new,
                            display_name=display_name,
                            role=role_val,
                        )
                except cns_board.HandleConflictError as exc:
                    self._send_json(409, {"error": "handle_conflict", "message": str(exc)})
                    return
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_handle", "message": str(exc)})
                    return

                local_id_path = cns_config.resolve_repo_state_dir(ctx.repo_root, ".cns-local", ".eos-local") / "identity.json"
                if (
                    not local_id_path.exists()
                    and local_id_path.parent.name == ".cns-local"
                    and (ctx.repo_root / ".eos-local" / "identity.json").is_file()
                ):
                    local_id_path = ctx.repo_root / ".eos-local" / "identity.json"
                existing_local: dict[str, Any] = {}
                if local_id_path.is_file():
                    try:
                        loaded_id = json.loads(local_id_path.read_text(encoding="utf-8", errors="replace"))
                        if isinstance(loaded_id, dict):
                            existing_local = loaded_id
                    except Exception:  # noqa: BLE001
                        existing_local = {}
                updated_local = {
                    **existing_local,
                    "uid": str(user_rec.get("uid") or req_uid or valid_new),
                    "handle": valid_new,
                    "display_name": display_name or str(user_rec.get("display_name") or valid_new),
                    "role": str(user_rec.get("role") or role_val),
                }
                atomic_write_json(local_id_path, updated_local, indent=2, ensure_ascii=False, mode=0o600)

                ctx.invalidate_cache()
                eff_ident = cns_board._resolve_effective_local_identity(
                    ctx.repo_root,
                    cns_board.board_dir(ctx.repo_root),
                    repo_cfg,
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "user": user_rec,
                        "local_identity": eff_ident,
                        "board": ctx.collect_enriched_board(),
                    },
                )
                return

            if route_path == "/api/board/governance":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "update team governance")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle"))
                try:
                    gov_res = cns_board.update_team_governance(
                        ctx.repo_root,
                        messaging_policy=body.get("messaging_policy"),
                        transfer_leader_to=body.get("transfer_leader_to"),
                        reclaim_policy=body.get("reclaim_policy"),
                        by_handle=actor_handle,
                    )
                except cns_board.BoardPolicyError as exc:
                    self._send_json(403, {"error": "forbidden", "message": str(exc)})
                    return
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_governance", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, **gov_res, "board": ctx.collect_enriched_board()})
                return

            if route_path == "/api/board/device":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "configure local device capacity")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                if getattr(cns_board, "cns_device", None) is None:
                    self._send_json(503, {"error": "device_module_unavailable", "message": "Device capacity module is unavailable."})
                    return
                try:
                    saved_overrides = cns_board.cns_device.save_local_device_overrides(
                        ctx.repo_root,
                        body,
                        reset=bool(body.get("reset")),
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_device_capacity", "message": str(exc)})
                    return
                with cns_board._BOARD_FILE_CACHE_LOCK:
                    cns_board._DEVICE_PROFILE_CACHE.clear()
                ctx.invalidate_cache()
                enriched_board = ctx.collect_enriched_board()
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "overrides": saved_overrides,
                        "device_profile": enriched_board.get("device_profile") or {},
                        "device_profile_detected": enriched_board.get("device_profile_detected") or {},
                        "device_profile_overridden": bool(enriched_board.get("device_profile_overridden", False)),
                        "usage_24h": enriched_board.get("usage_24h") or {},
                        "board": enriched_board,
                    },
                )
                return

            if route_path == "/api/board/invite":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "manage invites")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle"))
                inv_action = str(body.get("action") or "create").strip().lower()
                try:
                    if inv_action == "accept_join" or (body.get("invite_id") and not body.get("github_username")):
                        inv_id = str(body.get("invite_id") or "").strip()
                        inv_res = cns_board.accept_invite_join(ctx.repo_root, inv_id, by_handle=actor_handle)
                    else:
                        gh_user = str(body.get("github_username") or "").strip()
                        inv_role = str(body.get("role") or "member").strip().lower()
                        inv_handle = str(body.get("handle") or "").strip() or None
                        ttl_raw = body.get("ttl_seconds", 600)
                        inv_res = cns_board.create_invite(
                            ctx.repo_root,
                            github_username=gh_user,
                            role=inv_role,
                            handle=inv_handle,
                            ttl_seconds=int(ttl_raw),
                            by_handle=actor_handle,
                        )
                except cns_board.BoardPolicyError as exc:
                    self._send_json(403, {"error": "forbidden", "message": str(exc)})
                    return
                except (ValueError, cns_board.InviteError) as exc:
                    self._send_json(400, {"error": "invalid_invite", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, "invite": inv_res, "board": ctx.collect_enriched_board()})
                return

            if route_path == "/api/board/kick":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "revoke members")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle"))
                target_handle = str(body.get("handle") or body.get("target_handle") or "").strip()
                reason = str(body.get("reason") or f"Revoked by {actor_handle}").strip()
                if not target_handle:
                    self._send_json(400, {"error": "missing_handle", "message": "handle is required"})
                    return

                kick_tokens = {target_handle.lstrip("@").lower()}
                reg = cns_board.load_user_registry(ctx.repo_root)
                reg_rec = cns_board._find_registry_user(reg, handle=target_handle) or cns_board._find_registry_user(reg, uid=target_handle)
                if reg_rec:
                    for val in (reg_rec.get("uid"), reg_rec.get("handle"), *(reg_rec.get("aliases") or []), *(reg_rec.get("previous_handles") or [])):
                        s = str(val or "").strip().lower()
                        if s:
                            kick_tokens.add(s)
                team_cfg = cns_config.load_team_config(cns_config.load_repo_config(ctx.config_path, repo_root=ctx.repo_root))
                t_rec = cns_config.find_team_member(team_cfg, handle=target_handle) or cns_config.find_team_member(team_cfg, uid=target_handle)
                if t_rec:
                    for val in (t_rec.get("uid"), t_rec.get("handle"), *(t_rec.get("aliases") or [])):
                        s = str(val or "").strip().lower()
                        if s:
                            kick_tokens.add(s)

                pres_cards: dict[tuple[str, str], str] = {}
                for prow in cns_board.list_presence(ctx.repo_root, include_inactive=True):
                    pu = str(prow.get("user") or "").strip().lower()
                    puid = str(prow.get("uid") or "").strip().lower()
                    pa = str(prow.get("agent") or "").strip().lower()
                    if (pu in kick_tokens or puid in kick_tokens or pa in kick_tokens) and prow.get("card"):
                        pres_cards[(str(prow.get("epic") or ""), str(prow.get("card") or ""))] = str(prow.get("agent") or "")

                try:
                    kick_res = cns_board.revoke_member(
                        ctx.repo_root,
                        target_handle,
                        by_handle=actor_handle,
                        reason=reason,
                    )
                except cns_board.BoardPolicyError as exc:
                    self._send_json(403, {"error": "forbidden", "message": str(exc)})
                    return
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_kick", "message": str(exc)})
                    return

                for rk in (kick_res.get("handle"), kick_res.get("uid")):
                    if str(rk or "").strip():
                        kick_tokens.add(str(rk).strip().lower())

                iter_epics_fn = getattr(epic_mod, "_iter_repo_epics_for_board", None)
                if callable(iter_epics_fn):
                    ep_objs = list(iter_epics_fn(ctx.repo_root))
                else:
                    snap_cur = ctx.get_snapshot(force=True, lite=True)
                    ep_objs = [epic_mod.load_epic(Path(e["path"])) for e in (snap_cur.get("epics") or []) if e.get("path")]

                reclaimed_cards: list[dict[str, Any]] = []
                for ep_obj in ep_objs:
                    ep_cards, _ = epic_mod.load_cards(ep_obj)
                    for cid, card in sorted(ep_cards.items()):
                        if card.error or not epic_mod.is_card_claimed(card):
                            continue
                        holder = (epic_mod.claimed_by(card) or "").strip()
                        h_low = holder.lower()
                        matched = (
                            (ep_obj.name, cid) in pres_cards
                            or ("", cid) in pres_cards
                            or h_low in kick_tokens
                            or any(
                                h_low.startswith(f"{tok}/") or h_low.startswith(f"{tok}-") or h_low.startswith(f"{tok}@")
                                for tok in kick_tokens
                            )
                        )
                        if not matched:
                            continue
                        rec_res = epic_mod.reclaim_card(
                            ep_obj,
                            cid,
                            by_handle=actor_handle,
                            reason=f"Member {kick_res.get('handle') or target_handle} revoked/kicked: {reason}",
                            force=True,
                            to_status="todo",
                            repo_root=ctx.repo_root,
                        )
                        reclaimed_cards.append({
                            "epic": ep_obj.name,
                            "card_id": cid,
                            "previous_holder": holder,
                            "new_status": rec_res.get("new_status"),
                            "claim_epoch": rec_res.get("claim_epoch"),
                            "priority": rec_res.get("priority"),
                            "boosted": rec_res.get("boosted"),
                        })

                kick_res["reclaimed_cards"] = reclaimed_cards
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                self._send_json(200, {"ok": True, **kick_res, "board": fresh.get("board"), "snapshot": fresh})
                return

            if route_path == "/api/board/pause":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "pause swarms")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle"))
                try:
                    res = cns_board.pause_board(
                        ctx.repo_root,
                        message=str(body.get("message") or ""),
                        by=actor_handle,
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_pause", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(
                    200,
                    {"ok": True, **res, "board": ctx.collect_enriched_board()},
                )
                return

            if route_path == "/api/board/resume":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "resume swarms")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle"))
                try:
                    res = cns_board.resume_board(
                        ctx.repo_root,
                        message=str(body.get("message") or ""),
                        by=actor_handle,
                    )
                except cns_board.BoardPolicyError as exc:
                    self._send_json(403, {"error": "forbidden", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(
                    200,
                    {"ok": True, **res, "board": ctx.collect_enriched_board()},
                )
                return

            if route_path == "/api/autopilot/kill-switch":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "control the Autopilot kill-switch")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                body_repo = str(body.get("repo") or "").strip()
                qs_ks = urllib.parse.parse_qs(parsed.query)
                if body_repo and not parsed.path.startswith("/api/repos/") and not (qs_ks.get("repo") or [""])[0].strip():
                    found_ctx = repo_registry.get(body_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": body_repo})
                        return
                    if found_ctx is not ctx:
                        ctx = found_ctx
                        if not ctx.writable:
                            self._send_readonly_error(ctx, "control the Autopilot kill-switch")
                            return
                        if not self._check_csrf(ctx):
                            return
                ks_action = str(body.get("action") or "").strip().lower()
                if ks_action not in ("trigger", "clear"):
                    self._send_json(
                        400,
                        {"error": "invalid_action", "message": "action must be 'trigger' or 'clear'."},
                    )
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                raw_reason = str(body.get("reason") or "").strip()
                if ks_action == "trigger":
                    raw_grace = body.get("grace_seconds", 5.0)
                    if isinstance(raw_grace, bool):
                        self._send_json(400, {"error": "invalid_grace_seconds", "message": "grace_seconds must be a finite number."})
                        return
                    try:
                        grace_val = float(raw_grace) if raw_grace not in (None, "") else 5.0
                    except (TypeError, ValueError):
                        self._send_json(400, {"error": "invalid_grace_seconds", "message": "grace_seconds must be a finite number."})
                        return
                    eff_reason = raw_reason or "Emergency stop triggered from EOS Dashboard"
                    try:
                        ks_res = cns_board.trigger_kill_switch(
                            ctx.repo_root,
                            actor=actor_handle,
                            reason=eff_reason,
                            grace_seconds=grace_val,
                            terminate_processes=True,
                        )
                    except (cns_board.BoardPolicyError, ValueError) as exc:
                        self._send_json(400, {"error": "kill_switch_failed", "message": str(exc)})
                        return
                else:
                    eff_reason = raw_reason or "Kill-switch cleared from EOS Dashboard"
                    try:
                        ks_res = cns_board.clear_kill_switch(
                            ctx.repo_root,
                            actor=actor_handle,
                            reason=eff_reason,
                        )
                    except (cns_board.BoardPolicyError, ValueError) as exc:
                        self._send_json(400, {"error": "kill_switch_failed", "message": str(exc)})
                        return
                ctx.invalidate_cache()
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "action": ks_action,
                        "repo_id": ctx.repo_id,
                        "kill_switch": _sanitize_kill_switch_payload(ks_res),
                        "status": _collect_autopilot_status_payload(ctx),
                    },
                )
                return

            if route_path == "/api/autopilot/reporting-cadence":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "configure Autopilot reporting cadence")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                repo_cfg = cns_config.load_repo_config(ctx.config_path, repo_root=ctx.repo_root)
                team_cfg = cns_config.load_team_config(repo_cfg)
                local_ident, actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                if team_cfg.get("mode") == "multi_user" and str(local_ident.get("role") or "").lower() != "leader":
                    self._send_json(
                        403,
                        {"error": "leader_required", "message": f"Leader role required to update reporting cadence (actor={actor_handle})."},
                    )
                    return
                schedule_val = str(body.get("schedule") or "").strip().lower()
                if schedule_val not in cns_config.VALID_AUTOPILOT_REPORTING_SCHEDULES:
                    self._send_json(
                        400,
                        {
                            "error": "invalid_schedule",
                            "message": f"schedule must be one of {', '.join(cns_config.VALID_AUTOPILOT_REPORTING_SCHEDULES)}.",
                        },
                    )
                    return
                new_rep: dict[str, Any] = dict((repo_cfg.get("autopilot") or {}).get("reporting") or {}) if isinstance(repo_cfg.get("autopilot"), Mapping) else {}
                new_rep["schedule"] = schedule_val
                if "custom_minutes" in body and body.get("custom_minutes") is not None:
                    new_rep["custom_minutes"] = body.get("custom_minutes")
                elif schedule_val == "custom_minutes" and not new_rep.get("custom_minutes"):
                    new_rep["custom_minutes"] = 60
                for bkey in ("on_blocker_or_question", "on_goal_complete", "on_task_complete"):
                    if bkey in body and isinstance(body.get(bkey), bool):
                        new_rep[bkey] = bool(body[bkey])

                updated_cfg = dict(repo_cfg)
                ap_sec = dict(updated_cfg.get("autopilot") or {}) if isinstance(updated_cfg.get("autopilot"), Mapping) else {}
                ap_sec["reporting"] = new_rep
                updated_cfg["autopilot"] = ap_sec
                val_errs = cns_config.validate_autopilot_reporting_config(updated_cfg)
                if val_errs:
                    self._send_json(400, {"error": "invalid_reporting_config", "message": "; ".join(val_errs)})
                    return

                cfg_path = ctx.config_path or cns_config.resolve_repo_config_file(ctx.repo_root)
                if cfg_path is None:
                    cfg_dir = cns_config.resolve_runtime_dir(ctx.repo_root)
                    cfg_dir.mkdir(parents=True, exist_ok=True)
                    cfg_path = cfg_dir / "cns_repo_config.yaml"
                if cfg_path.is_symlink():
                    self._send_json(400, {"error": "symlink_refused", "message": "Refusing symlinked repo config."})
                    return
                cns_config._atomic_write_yaml_mapping(cfg_path, updated_cfg)
                cns_config._CONFIG = None
                ctx.invalidate_cache()
                clamped_rep = cns_config.load_autopilot_reporting_config(updated_cfg)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "repo_id": ctx.repo_id,
                        "config": clamped_rep,
                        "status": _collect_autopilot_status_payload(ctx),
                    },
                )
                return

            if route_path == "/api/board/archive":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "archive the board")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                if not body.get("confirm"):
                    self._send_json(400, {"error": "confirmation_required", "message": "Archiving requires explicit confirmation (`confirm: true`)."})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("archived_by", "by", "by_handle"))
                try:
                    res = _call_with_accepted_kwargs(
                        cns_board.archive_board,
                        {
                            "repo_root": ctx.repo_root,
                            "reason": str(body.get("reason") or "Archived from EOS Dashboard"),
                            "archived_by": actor_handle,
                            "epic": str(body.get("epic") or "").strip() or None,
                            "clear_released_presence": bool(body.get("clear_released_presence", True)),
                            "force": bool(body.get("force", False)),
                        },
                    )
                except cns_board.BoardPolicyError as exc:
                    self._send_json(409, {"error": "archive_blocked", "message": str(exc)})
                    return
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_archive", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(
                    200,
                    {"ok": True, **res, "board": ctx.collect_enriched_board()},
                )
                return

            if route_path == "/api/finops/ingest":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "import local IDE FinOps usage telemetry")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_finops is None:
                    self._send_json(503, {"error": "finops_module_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                try:
                    import cns_finops_parsers as _eos_finops_parsers  # noqa: PLC0415
                except ImportError:
                    try:
                        from . import cns_finops_parsers as _eos_finops_parsers  # type: ignore[no-redef] # noqa: PLC0415
                    except ImportError:
                        self._send_json(503, {"error": "finops_parsers_unavailable"})
                        return
                raw_since = body.get("since_hours")
                since_hours: float | None = None
                if raw_since is not None and str(raw_since).strip() != "":
                    try:
                        if isinstance(raw_since, bool):
                            raise ValueError("since_hours must be a positive finite number.")
                        since_hours = float(raw_since)
                        if not math.isfinite(since_hours) or since_hours <= 0.0:
                            raise ValueError("since_hours must be a positive finite number.")
                    except (TypeError, ValueError) as exc:
                        self._send_json(400, {"error": "invalid_since_hours", "message": str(exc)})
                        return
                all_repos = bool(body.get("all_repos", False))
                epic_param = str(body.get("epic") or body.get("epic_id") or "").strip() or None
                try:
                    ing_res = _eos_finops_parsers.ingest_local_sessions(
                        ctx.repo_root,
                        tools=_eos_finops_parsers.SUPPORTED_INGEST_TOOLS,
                        since_hours=since_hours,
                        dry_run=False,
                        repo_scoped=not all_repos,
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_ingest_request", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                lb = cns_finops.compute_finops_leaderboard(
                    ctx.repo_root,
                    epic_filter=epic_param,
                    include_private=not ctx.exclude_private,
                )
                p_status = dict(lb.get("pricing_status") or {})
                p_status.pop("pricing_path", None)
                warnings_out = [
                    cns_rewind.strip_host_paths(str(w)) if cns_rewind is not None else str(w)
                    for w in (lb.get("pricing_warnings") or [])
                ]
                lb_payload: dict[str, Any] = {
                    "ok": True,
                    "version": lb.get("version", 1),
                    "generated_at": lb.get("generated_at", ""),
                    "filters": lb.get("filters") or {},
                    "rows": lb.get("rows") or [],
                    "by_stage": lb.get("by_stage") or [],
                    "summary": lb.get("summary") or {},
                    "pricing_status": p_status,
                    "pricing_warnings": warnings_out,
                }
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "ingested_events": int(ing_res.get("ingested_events") or 0),
                        "files_scanned": int(ing_res.get("files_scanned") or 0),
                        "skipped_duplicates": int(ing_res.get("skipped_duplicates") or 0),
                        "by_tool": ing_res.get("by_tool") or {},
                        "leaderboard": lb_payload,
                    },
                )
                return

            if route_path == "/api/card/reclaim":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "reclaim cards")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle"))
                epic_id = str(body.get("epic_id") or "").strip()
                card_id = str(body.get("card_id") or "").strip()
                priv_reason = _card_access_forbidden_reason(ctx, epic_id, card_id)
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                reason = str(body.get("reason") or "Reclaimed from EOS Dashboard").strip()
                force_flag = bool(body.get("force", False))
                to_status = str(body.get("to_status") or "").strip() or None
                snap = ctx.get_snapshot(force=True, lite=True)
                try:
                    ep = cns_control._resolve_epic(ctx.repo_root, epic_id, epic_mod, snapshot=snap)
                    rec_res = epic_mod.reclaim_card(
                        ep,
                        card_id,
                        by_handle=actor_handle,
                        reason=reason,
                        force=force_flag,
                        to_status=to_status,
                        repo_root=ctx.repo_root,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except epic_mod.CnsError as exc:
                    msg = str(exc)
                    low = msg.lower()
                    if "only the team leader" in low:
                        self._send_json(403, {"error": "forbidden", "message": msg})
                    elif "appears healthy" in low:
                        self._send_json(409, {"error": "card_healthy", "message": msg})
                    else:
                        self._send_json(400, {"error": "cns_error", "message": msg})
                    return
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                self._send_json(200, {"ok": True, "result": rec_res, "snapshot": fresh})
                return

            if route_path == "/api/card/dirty-diff/triage":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "triage dirty reclaim snapshots")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "actor"))
                epic_id = str(body.get("epic_id") or body.get("epic") or "").strip()
                card_id = str(body.get("card_id") or body.get("card") or "").strip()
                status_val = str(body.get("status") or "").strip().lower()
                snap_id = body.get("snapshot_id") or "latest"
                note_val = str(body.get("note") or "").strip()
                if not epic_id or not card_id or status_val not in ("pending", "kept", "discarded"):
                    self._send_json(
                        400,
                        {"error": "invalid_triage_request", "message": "Provide epic_id, card_id, and status (pending|kept|discarded)."},
                    )
                    return
                priv_reason = _card_access_forbidden_reason(ctx, epic_id, card_id)
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                try:
                    import cns_diff as _cns_diff_tr  # noqa: PLC0415

                    tr_res = _cns_diff_tr.set_reclaim_diff_triage(
                        ctx.repo_root,
                        epic_id,
                        card_id,
                        snap_id,
                        status=status_val,
                        actor=actor_handle,
                        note=note_val,
                    )
                except (ValueError, FileNotFoundError, OSError) as exc:
                    self._send_json(400, {"error": "triage_error", "message": str(exc)})
                    return
                self._send_json(200, {"ok": True, **tr_res})
                return

            if route_path == "/api/card/move-to-private":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "move cards to a private stream")
                    return
                if not self._check_csrf(ctx):
                    return
                if ctx.exclude_private:
                    self._send_json(
                        403,
                        {
                            "error": "forbidden_path",
                            "message": "Moving cards to private streams is disabled when exclude_private is active.",
                        },
                    )
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "author"))
                if body.get("confirm") is not True:
                    self._send_json(
                        400,
                        {
                            "error": "confirmation_required",
                            "message": "Explicit confirmation is required to physically move a card into a private stream.",
                        },
                    )
                    return
                epic_id = str(body.get("epic_id") or body.get("epic") or "").strip()
                card_id = str(body.get("card_id") or body.get("card") or "").strip()
                target_stream_id = str(body.get("target_stream_id") or body.get("stream_id") or "").strip()
                snap = ctx.get_snapshot(force=True, lite=True)
                try:
                    move_res = cns_control.move_card_to_private(
                        ctx.repo_root,
                        epic_id,
                        card_id,
                        target_stream_id,
                        by_handle=actor_handle,
                        epic_mod=epic_mod,
                        snapshot=snap,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except epic_mod.CnsError as exc:
                    self._send_json(400, {"error": "cns_error", "message": str(exc)})
                    return
                streams.clear_caches()
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True)
                self._send_json(200, {"ok": True, "result": move_res, "snapshot": fresh})
                return

            if route_path == "/api/card/wake":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "wake cards")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                body_repo = str(body.get("repo") or "").strip()
                qs_wake = urllib.parse.parse_qs(parsed.query)
                if body_repo and not parsed.path.startswith("/api/repos/") and not (qs_wake.get("repo") or [""])[0].strip():
                    found_ctx = repo_registry.get(body_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": body_repo})
                        return
                    if found_ctx is not ctx:
                        ctx = found_ctx
                        if not ctx.writable:
                            self._send_readonly_error(ctx, "wake cards")
                            return
                        if not self._check_csrf(ctx):
                            return
                epic_id = str(body.get("epic_id") or body.get("epic") or "").strip()
                card_id = str(body.get("card_id") or body.get("card") or "").strip()
                if not epic_id or not card_id:
                    self._send_json(400, {"error": "missing_card_selector", "message": "epic_id and card_id are required."})
                    return
                if any(ch in card_id for ch in ("/", "\\", "..", "\x00")) or any(ch in epic_id for ch in ("/", "\\", "..", "\x00")):
                    self._send_json(400, {"error": "invalid_card_selector", "message": "Invalid epic or card selector."})
                    return
                priv_reason = _card_access_forbidden_reason(ctx, epic_id, card_id)
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "actor"))
                try:
                    snap_hint = ctx.get_snapshot(force=False, lite=True)
                    wake_res = cns_control.wake_card(
                        ctx.repo_root,
                        epic_id,
                        card_id,
                        confirm=bool(body.get("confirm", True)),
                        clear_wake_on=bool(body.get("clear_wake_on", True)),
                        by_handle=actor_handle,
                        note=str(body.get("note") or ""),
                        epic_mod=epic_mod,
                        snapshot=snap_hint,
                        exclude_private=ctx.exclude_private,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except (epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"error": "wake_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                self._send_json(200, {"ok": True, "result": wake_res, "snapshot": fresh})
                return

            if route_path == "/api/card/snooze":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "snooze cards")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                body_repo = str(body.get("repo") or "").strip()
                qs_snz = urllib.parse.parse_qs(parsed.query)
                if body_repo and not parsed.path.startswith("/api/repos/") and not (qs_snz.get("repo") or [""])[0].strip():
                    found_ctx = repo_registry.get(body_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": body_repo})
                        return
                    if found_ctx is not ctx:
                        ctx = found_ctx
                        if not ctx.writable:
                            self._send_readonly_error(ctx, "snooze cards")
                            return
                        if not self._check_csrf(ctx):
                            return
                epic_id = str(body.get("epic_id") or body.get("epic") or "").strip()
                card_id = str(body.get("card_id") or body.get("card") or "").strip()
                if not epic_id or not card_id:
                    self._send_json(400, {"error": "missing_card_selector", "message": "epic_id and card_id are required."})
                    return
                if any(ch in card_id for ch in ("/", "\\", "..", "\x00")) or any(ch in epic_id for ch in ("/", "\\", "..", "\x00")):
                    self._send_json(400, {"error": "invalid_card_selector", "message": "Invalid epic or card selector."})
                    return
                priv_reason = _card_access_forbidden_reason(ctx, epic_id, card_id)
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                clear_flag = bool(body.get("clear", False))
                raw_days = body.get("days", 7)
                if isinstance(raw_days, bool):
                    self._send_json(400, {"error": "invalid_snooze_days", "message": "days must be an integer."})
                    return
                try:
                    days_val = int(raw_days) if raw_days not in (None, "") else 7
                except (TypeError, ValueError):
                    self._send_json(400, {"error": "invalid_snooze_days", "message": "days must be an integer."})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "actor"))
                try:
                    snap_hint = ctx.get_snapshot(force=False, lite=True)
                    snooze_res = cns_control.snooze_card(
                        ctx.repo_root,
                        epic_id,
                        card_id,
                        days=days_val,
                        clear=clear_flag,
                        by_handle=actor_handle,
                        note=str(body.get("note") or ""),
                        epic_mod=epic_mod,
                        snapshot=snap_hint,
                        exclude_private=ctx.exclude_private,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except (epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"error": "snooze_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                self._send_json(200, {"ok": True, "result": snooze_res, "snapshot": fresh})
                return

            if route_path == "/api/inbox/promote":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "promote inbox drops")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                body_repo = str(body.get("repo") or "").strip()
                qs_inb = urllib.parse.parse_qs(parsed.query)
                if body_repo and not parsed.path.startswith("/api/repos/") and not (qs_inb.get("repo") or [""])[0].strip():
                    found_ctx = repo_registry.get(body_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": body_repo})
                        return
                    if found_ctx is not ctx:
                        ctx = found_ctx
                        if not ctx.writable:
                            self._send_readonly_error(ctx, "promote inbox drops")
                            return
                        if not self._check_csrf(ctx):
                            return
                if ctx.exclude_private:
                    self._send_json(
                        403,
                        {
                            "error": "forbidden_path",
                            "message": "Inbox triage mutations are disabled when exclude_private is active.",
                        },
                    )
                    return
                card_id = str(body.get("card_id") or body.get("card") or "").strip()
                to_epic = str(body.get("to_epic") or body.get("epic_id") or body.get("epic") or "").strip()
                if not card_id or not to_epic:
                    self._send_json(
                        400,
                        {"error": "missing_inbox_promote_params", "message": "card_id and to_epic are required."},
                    )
                    return
                if any(ch in card_id for ch in ("/", "\\", "..", "\x00")) or any(ch in to_epic for ch in ("\\", "..", "\x00")):
                    self._send_json(400, {"error": "invalid_selector", "message": "Invalid card_id or to_epic selector."})
                    return
                raw_new_id = body.get("new_id")
                clean_new_id: str | None = None
                if raw_new_id is not None:
                    if not isinstance(raw_new_id, str):
                        self._send_json(400, {"error": "invalid_selector", "message": "Invalid new_id selector."})
                        return
                    clean_new_id = raw_new_id.strip() or None
                    if clean_new_id is not None:
                        dest_ep_obj = None
                        try:
                            dest_ep_obj = cns_control._resolve_epic_including_private(
                                ctx.repo_root, to_epic, epic_mod, snapshot=ctx.get_snapshot(force=False, lite=True)
                            )
                        except cns_control.ControlError:
                            dest_ep_obj = None
                        dest_include_local = (
                            bool(epic_mod._is_private_epic_context(dest_ep_obj, ctx.repo_root))
                            if dest_ep_obj is not None
                            else False
                        )
                        dest_epic_root = dest_ep_obj.root if dest_ep_obj is not None else None
                        if (
                            any(ch in clean_new_id for ch in ("/", "\\", "..", "\x00"))
                            or not epic_mod._effective_card_id_re(
                                ctx.repo_root, include_local=dest_include_local, epic_root=dest_epic_root
                            ).match(clean_new_id)
                            or epic_mod.D_ID_RE.match(clean_new_id)
                        ):
                            self._send_json(400, {"error": "invalid_selector", "message": "Invalid new_id selector."})
                            return
                raw_confirm = body.get("confirm", False)
                if not isinstance(raw_confirm, bool):
                    self._send_json(400, {"error": "invalid_confirm", "message": "confirm must be a boolean."})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "actor"))
                try:
                    promote_res = cns_control.promote_inbox_card(
                        ctx.repo_root,
                        card_id=card_id,
                        to_epic=to_epic,
                        stage=str(body.get("stage") or "S1").strip() or "S1",
                        new_id=clean_new_id,
                        lane=str(body.get("lane") or "").strip() or None,
                        gate=str(body.get("gate") or "").strip() or None,
                        visibility=str(body.get("visibility") or "").strip() or None,
                        confirm=raw_confirm,
                        note=str(body.get("note") or ""),
                        by_handle=actor_handle,
                        epic_mod=epic_mod,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except (epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"error": "inbox_promote_failed", "message": str(exc)})
                    return
                streams.clear_caches()
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                self._send_json(200, {"ok": True, "result": promote_res, "snapshot": fresh})
                return

            if route_path == "/api/inbox/route":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "route inbox drops")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                body_repo = str(body.get("repo") or "").strip()
                qs_inb_r = urllib.parse.parse_qs(parsed.query)
                if body_repo and not parsed.path.startswith("/api/repos/") and not (qs_inb_r.get("repo") or [""])[0].strip():
                    found_ctx = repo_registry.get(body_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": body_repo})
                        return
                    if found_ctx is not ctx:
                        ctx = found_ctx
                        if not ctx.writable:
                            self._send_readonly_error(ctx, "route inbox drops")
                            return
                        if not self._check_csrf(ctx):
                            return
                if ctx.exclude_private:
                    self._send_json(
                        403,
                        {
                            "error": "forbidden_path",
                            "message": "Inbox triage mutations are disabled when exclude_private is active.",
                        },
                    )
                    return
                card_id = str(body.get("card_id") or body.get("card") or "").strip()
                to_stream = str(body.get("to_stream") or body.get("target_stream_id") or body.get("stream_id") or "").strip()
                if not card_id or not to_stream:
                    self._send_json(
                        400,
                        {"error": "missing_inbox_route_params", "message": "card_id and to_stream are required."},
                    )
                    return
                if any(ch in card_id for ch in ("/", "\\", "..", "\x00")) or any(ch in to_stream for ch in ("/", "\\", "..", "\x00")):
                    self._send_json(400, {"error": "invalid_selector", "message": "Invalid card_id or to_stream selector."})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "actor"))
                try:
                    route_res = cns_control.route_inbox_card(
                        ctx.repo_root,
                        card_id=card_id,
                        to_stream=to_stream,
                        visibility=str(body.get("visibility") or "").strip() or None,
                        note=str(body.get("note") or ""),
                        by_handle=actor_handle,
                        epic_mod=epic_mod,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except (epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"error": "inbox_route_failed", "message": str(exc)})
                    return
                streams.clear_caches()
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                self._send_json(200, {"ok": True, "result": route_res, "snapshot": fresh})
                return

            if route_path == "/api/inbox/drop":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "drop inbox drops")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                body_repo = str(body.get("repo") or "").strip()
                qs_inb_d = urllib.parse.parse_qs(parsed.query)
                if body_repo and not parsed.path.startswith("/api/repos/") and not (qs_inb_d.get("repo") or [""])[0].strip():
                    found_ctx = repo_registry.get(body_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": body_repo})
                        return
                    if found_ctx is not ctx:
                        ctx = found_ctx
                        if not ctx.writable:
                            self._send_readonly_error(ctx, "drop inbox drops")
                            return
                        if not self._check_csrf(ctx):
                            return
                if ctx.exclude_private:
                    self._send_json(
                        403,
                        {
                            "error": "forbidden_path",
                            "message": "Inbox triage mutations are disabled when exclude_private is active.",
                        },
                    )
                    return
                card_id = str(body.get("card_id") or body.get("card") or "").strip()
                rationale = str(body.get("rationale") or body.get("reason") or "").strip()
                if not card_id or not rationale:
                    self._send_json(
                        400,
                        {"error": "missing_inbox_drop_params", "message": "card_id and rationale are required."},
                    )
                    return
                if any(ch in card_id for ch in ("/", "\\", "..", "\x00")):
                    self._send_json(400, {"error": "invalid_selector", "message": "Invalid card_id selector."})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "actor"))
                try:
                    drop_res = cns_control.drop_inbox_card(
                        ctx.repo_root,
                        card_id=card_id,
                        rationale=rationale,
                        by_handle=actor_handle,
                        epic_mod=epic_mod,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except (epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"error": "inbox_drop_failed", "message": str(exc)})
                    return
                streams.clear_caches()
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                self._send_json(200, {"ok": True, "result": drop_res, "snapshot": fresh})
                return

            if route_path == "/api/card/edit":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "edit cards")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle"))
                edit_kwargs: dict[str, Any] = {
                    "epic_id": str(body.get("epic_id") or "").strip(),
                    "card_id": str(body.get("card_id") or "").strip(),
                    "by_handle": actor_handle,
                }
                priv_reason = _card_access_forbidden_reason(ctx, edit_kwargs["epic_id"], edit_kwargs["card_id"])
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                for key in ("title", "scope", "priority", "stage", "tags", "depends_on", "owns_paths", "hold", "hold_reason", "visibility"):
                    if key in body:
                        edit_kwargs[key] = body[key]
                _invoke_control_endpoint(
                    ctx,
                    self,
                    "edit_card",
                    edit_kwargs,
                    "edit_card",
                    body,
                )
                return

            if route_path == "/api/card/comment":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "comment on cards")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("author", "by", "by_handle"))
                c_epic_id = str(body.get("epic_id") or "").strip()
                c_card_id = str(body.get("card_id") or "").strip()
                priv_reason = _card_access_forbidden_reason(ctx, c_epic_id, c_card_id)
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                _invoke_control_endpoint(
                    ctx,
                    self,
                    "add_card_comment",
                    {
                        "epic_id": c_epic_id,
                        "card_id": c_card_id,
                        "author": actor_handle,
                        "message": str(body.get("message") or ""),
                    },
                    "add_card_comment",
                    body,
                )
                return

            if route_path == "/api/card/reorder":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "reorder cards")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                epic_id = str(body.get("epic_id") or "").strip()
                ordered_card_ids = body.get("ordered_card_ids")
                dragged_card_id = str(body.get("dragged_card_id") or "").strip() or None
                expected_queue_rev = str(body.get("expected_queue_rev") or "").strip() or None
                reorder_check_cids = [dragged_card_id] if dragged_card_id else []
                if isinstance(ordered_card_ids, list):
                    reorder_check_cids.extend(str(x).strip() for x in ordered_card_ids if str(x or "").strip())
                if not reorder_check_cids:
                    reorder_check_cids = [""]
                for chk_cid in reorder_check_cids:
                    priv_reason = _card_access_forbidden_reason(ctx, epic_id, chk_cid)
                    if priv_reason:
                        self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                        return
                _invoke_control_endpoint(
                    ctx,
                    self,
                    "reorder_cards",
                    {
                        "epic_id": epic_id,
                        "ordered_card_ids": ordered_card_ids,
                        "dragged_card_id": dragged_card_id,
                        "expected_queue_rev": expected_queue_rev,
                    },
                    "reorder_cards",
                    body,
                )
                return

            if route_path == "/api/card/quick-add":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "add cards")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                payload = dict(body)
                tpl_name = str(payload.pop("template", "") or "").strip()
                raw_vars = payload.pop("variables", None)
                if raw_vars is None:
                    raw_vars = payload.pop("vars", None)
                else:
                    payload.pop("vars", None)
                if tpl_name:
                    if cns_blueprints is None:
                        self._send_json(503, {"error": "blueprints_module_unavailable"})
                        return
                    tpl_vars = {str(k): str(v) for k, v in raw_vars.items()} if isinstance(raw_vars, dict) else {}
                    try:
                        rendered_tpl = cns_blueprints.render_card_from_template(
                            tpl_name,
                            repo_root=ctx.repo_root,
                            variables=tpl_vars,
                        )
                    except cns_blueprints.BlueprintError as exc:
                        self._send_json(400, {"error": "invalid_template", "message": str(exc)})
                        return
                    if not str(payload.get("title") or "").strip():
                        payload["title"] = rendered_tpl.get("title") or tpl_name
                    if not str(payload.get("stage") or "").strip() and rendered_tpl.get("stage"):
                        payload["stage"] = rendered_tpl["stage"]
                    if not str(payload.get("status") or "").strip() and rendered_tpl.get("status"):
                        payload["status"] = rendered_tpl["status"]
                    if payload.get("kind") is None and rendered_tpl.get("kind") is not None:
                        payload["kind"] = rendered_tpl["kind"]
                    if payload.get("severity") is None and rendered_tpl.get("severity") is not None:
                        payload["severity"] = rendered_tpl["severity"]
                    if not str(payload.get("scope") or "").strip() and rendered_tpl.get("scope"):
                        payload["scope"] = rendered_tpl["scope"]
                    if not str(payload.get("awaiting") or "").strip() and rendered_tpl.get("awaiting"):
                        payload["awaiting"] = rendered_tpl["awaiting"]
                    if not str(payload.get("question") or "").strip() and rendered_tpl.get("question"):
                        payload["question"] = rendered_tpl["question"]
                    if not str(payload.get("acceptance") or "").strip() and rendered_tpl.get("acceptance"):
                        payload["acceptance"] = rendered_tpl["acceptance"]
                    if not str(payload.get("key_facts") or "").strip() and rendered_tpl.get("key_facts"):
                        payload["key_facts"] = rendered_tpl["key_facts"]
                    tpl_extra = rendered_tpl.get("extra_meta")
                    user_extra = payload.get("extra_meta")
                    if isinstance(tpl_extra, dict) or isinstance(user_extra, dict):
                        merged_extra: dict[str, Any] = {}
                        if isinstance(tpl_extra, dict):
                            merged_extra.update(tpl_extra)
                        if isinstance(user_extra, dict):
                            merged_extra.update(user_extra)
                        payload["extra_meta"] = merged_extra
                    tpl_tags = [str(t).strip() for t in (rendered_tpl.get("tags") or []) if str(t).strip()]
                    raw_user_tags = payload.get("tags")
                    if isinstance(raw_user_tags, str):
                        user_tags = [t.strip() for t in re.split(r"[,;\s]+", raw_user_tags) if t.strip()]
                    elif isinstance(raw_user_tags, list):
                        user_tags = [str(t).strip() for t in raw_user_tags if str(t).strip()]
                    else:
                        user_tags = []
                    if tpl_tags or user_tags:
                        payload["tags"] = list(dict.fromkeys([*tpl_tags, *user_tags]))
                _, qc_actor = ctx.resolve_local_actor(payload, keys=("by", "by_handle", "created_by", "author"))
                if cns_config.is_multi_user_mode(cns_config.load_repo_config(ctx.config_path, repo_root=ctx.repo_root)):
                    payload["by"] = qc_actor
                    payload["created_by"] = qc_actor
                if "priority" in body:
                    payload["priority"] = body.get("priority")
                if "insert_position" in body:
                    payload["insert_position"] = body.get("insert_position")
                qc_fn = getattr(cns_control, "quick_capture_card", None)
                qc_kwargs: dict[str, Any]
                if callable(qc_fn) and "payload" in inspect.signature(qc_fn).parameters:
                    qc_kwargs = {"payload": payload}
                else:
                    qc_kwargs = dict(payload)
                _invoke_control_endpoint(
                    ctx,
                    self,
                    "quick_capture_card",
                    qc_kwargs,
                    "quick_capture_card",
                    payload,
                )
                return

            if route_path == "/api/streams/settings":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "update stream settings")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                st_code, payload = _save_streams_settings_request(ctx, body)
                self._send_json(st_code, payload)
                return

            if route_path == "/api/card/status":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "update card status")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                st_code, payload = _update_card_status_request(
                    ctx,
                    body,
                    epic_mod=epic_mod,
                    card_forbidden_fn=_card_access_forbidden_reason,
                    path_private_fn=_is_path_in_private_scope,
                )
                self._send_json(st_code, payload)
                return

            if route_path == "/api/stream/create":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "create custom streams")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, _actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "created_by", "author"))
                try:
                    res = _create_custom_stream(ctx, body, epic_mod=epic_mod)
                except StreamCrudError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except cns_privacy.PrivacyPolicyError as exc:
                    self._send_json(400, {"error": exc.decision or "privacy_policy_error", "message": str(exc)})
                    return
                self._send_json(200, res)
                return

            if route_path == "/api/stream/delete":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "delete custom streams")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, _actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "author"))
                try:
                    res = _delete_custom_stream(ctx, body, epic_mod=epic_mod)
                except StreamCrudError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except cns_privacy.PrivacyPolicyError as exc:
                    self._send_json(400, {"error": exc.decision or "privacy_policy_error", "message": str(exc)})
                    return
                self._send_json(200, res)
                return

            if route_path == "/api/action":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "apply changes")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                action_payload = dict(body.get("payload")) if isinstance(body.get("payload"), dict) else {}
                if ctx.exclude_private:
                    act_epic = str(action_payload.get("epic_id") or action_payload.get("epic") or "").strip()
                    if act_epic:
                        act_cids: list[str] = []
                        for k_cid in ("card_id", "card", "after_card_id", "dragged_card_id"):
                            cv = str(action_payload.get(k_cid) or "").strip()
                            if cv:
                                act_cids.append(cv)
                        if isinstance(action_payload.get("ordered_card_ids"), list):
                            act_cids.extend(
                                str(x).strip() for x in action_payload["ordered_card_ids"] if str(x or "").strip()
                            )
                        if not act_cids:
                            act_cids = [""]
                        for chk_cid in act_cids:
                            priv_reason = _card_access_forbidden_reason(ctx, act_epic, chk_cid)
                            if priv_reason:
                                self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                                return
                _, act_actor = ctx.resolve_local_actor(action_payload, keys=("by", "by_handle", "from_agent", "author", "created_by"))
                if cns_config.is_multi_user_mode(cns_config.load_repo_config(ctx.config_path, repo_root=ctx.repo_root)):
                    if "by" in action_payload or "by_handle" in action_payload:
                        action_payload["by"] = act_actor
                    if "by_handle" in action_payload:
                        action_payload["by_handle"] = act_actor
                    if "from_agent" in action_payload:
                        action_payload["from_agent"] = act_actor
                    if "author" in action_payload:
                        action_payload["author"] = act_actor
                snap = ctx.get_snapshot(force=True)
                try:
                    result = cns_control.execute_action(
                        ctx.repo_root,
                        snap,
                        str(body.get("action") or ""),
                        action_payload,
                        epic_mod=epic_mod,
                    )
                except cns_control.ControlError as exc:
                    err_body = {"error": exc.code, "message": str(exc), **exc.extra}
                    if exc.code == "queue_rev_conflict":
                        ctx.invalidate_cache()
                        err_body["snapshot"] = ctx.get_snapshot(force=True)
                    self._send_json(exc.status, err_body)
                    return
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True)
                self._send_json(200, {"ok": True, "result": result, "snapshot": fresh})
                return

            if route_path == "/api/replay/export":
                qs_post = urllib.parse.parse_qs(parsed.query)
                req_repo = (qs_post.get("repo") or [""])[0].strip()
                if req_repo and not parsed.path.startswith("/api/repos/"):
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo})
                        return
                    ctx = found_ctx
                if not ctx.writable:
                    self._send_readonly_error(ctx, "export replay artifacts")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                target_ctx = ctx
                fmt = str(body.get("format") or "html").strip().lower()
                epic_param = str(body.get("epic") or body.get("epic_id") or "").strip() or None
                theme = str(body.get("theme") or "auto").strip().lower()
                raw_cost = body.get("include_cost", False)
                if isinstance(raw_cost, bool):
                    inc_cost = raw_cost
                elif isinstance(raw_cost, (int, float)) and raw_cost in (0, 1):
                    inc_cost = bool(raw_cost)
                elif isinstance(raw_cost, str) and raw_cost.strip().lower() in ("1", "true", "yes", "on", "0", "false", "no", "off", ""):
                    inc_cost = raw_cost.strip().lower() in ("1", "true", "yes", "on")
                else:
                    self._send_json(400, {"error": "invalid_include_cost", "message": "include_cost must be a boolean."})
                    return
                out_param = body.get("out_path")
                if out_param is None:
                    out_param = body.get("path")
                if out_param is None:
                    out_param = body.get("out")
                if out_param is not None and not isinstance(out_param, str):
                    self._send_json(400, {"error": "invalid_out_path", "message": "out_path must be a string."})
                    return
                try:
                    res = cns_control.export_replay_artifact(
                        target_ctx.repo_root,
                        fmt=fmt,
                        epic_id=epic_param,
                        theme=theme,
                        include_cost=inc_cost,
                        out_path=out_param,
                        exclude_private=target_ctx.exclude_private,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                self._send_json(200, res)
                return

            if route_path == "/api/card/rewind":
                qs_post = urllib.parse.parse_qs(parsed.query)
                req_repo = (qs_post.get("repo") or [""])[0].strip()
                if req_repo and not parsed.path.startswith("/api/repos/"):
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo})
                        return
                    ctx = found_ctx
                if not ctx.writable:
                    self._send_readonly_error(ctx, "rewind cards")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                if body.get("allow_primary_reset"):
                    self._send_json(
                        400,
                        {"error": "forbidden_parameter", "message": "allow_primary_reset is not permitted over HTTP."},
                    )
                    return
                epic_id = str(body.get("epic") or body.get("epic_id") or "").strip()
                card_id = str(body.get("card_id") or body.get("card") or "").strip()
                if not epic_id or not card_id:
                    self._send_json(400, {"error": "missing_card_selector", "message": "epic and card_id are required."})
                    return
                if any(ch in card_id for ch in ("/", "\\", "..", "\x00")) or any(ch in epic_id for ch in ("/", "\\", "..", "\x00")):
                    self._send_json(400, {"error": "invalid_card_selector", "message": "Invalid epic or card selector."})
                    return
                priv_reason = _card_access_forbidden_reason(ctx, epic_id, card_id)
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                if cns_rewind is None:
                    self._send_json(503, {"error": "rewind_module_unavailable"})
                    return
                reason = str(body.get("reason") or "").strip() or "manual rewind via Dashboard"
                failure_category = str(body.get("failure_category") or "manual_rewind").strip()
                valid_cats = getattr(cns_rewind, "VALID_FAILURE_CATEGORIES", ("verify_fail", "retry_loop", "stalled_dirty", "manual_rewind"))
                if failure_category not in valid_cats:
                    self._send_json(
                        400,
                        {"error": "invalid_failure_category", "message": f"failure_category must be one of {list(valid_cats)}."},
                    )
                    return
                keep_worktree = bool(body.get("keep_worktree", False))
                raw_epoch = body.get("expected_claim_epoch")
                expected_claim_epoch: int | None = None
                if raw_epoch is not None and str(raw_epoch).strip() != "":
                    try:
                        expected_claim_epoch = int(raw_epoch)
                    except (TypeError, ValueError):
                        self._send_json(400, {"error": "invalid_claim_epoch", "message": "expected_claim_epoch must be an integer."})
                        return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("by", "by_handle", "actor"))
                try:
                    ep_obj = (
                        cns_control._resolve_epic(ctx.repo_root, epic_id, epic_mod)
                        if ctx.exclude_private
                        else cns_control._resolve_epic_including_private(ctx.repo_root, epic_id, epic_mod)
                    )
                    rewind_fn = getattr(epic_mod, "rewind_card", None)
                    if not callable(rewind_fn):
                        self._send_json(503, {"error": "rewind_unavailable", "message": "epic.rewind_card is unavailable."})
                        return
                    rw_res = rewind_fn(
                        ep_obj,
                        card_id,
                        reason=reason,
                        failure_category=failure_category,
                        keep_worktree=keep_worktree,
                        allow_primary_reset=False,
                        actor=actor_handle,
                        expected_claim_epoch=expected_claim_epoch,
                    )
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except epic_mod.StaleClaimEpochError as exc:
                    self._send_json(409, {"error": "stale_claim_epoch", "message": str(exc)})
                    return
                except (epic_mod.CnsError, ValueError) as exc:
                    self._send_json(400, {"error": "rewind_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                fresh = ctx.get_snapshot(force=True, lite=True)
                diffstat_clean = cns_rewind.strip_host_paths(str(rw_res.get("diffstat") or ""))
                diffstat_clean, _ = cns_rewind.redact_secret_text(diffstat_clean)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "epic_id": ep_obj.name,
                        "card_id": card_id,
                        "decision": str(rw_res.get("decision") or ""),
                        "old_status": rw_res.get("previous_status"),
                        "new_status": rw_res.get("new_status"),
                        "old_epoch": rw_res.get("rewound_from_epoch"),
                        "new_epoch": rw_res.get("claim_epoch"),
                        "reset_performed": bool(rw_res.get("reset", False)),
                        "diffstat": diffstat_clean,
                        "receipt_invalidated": bool(rw_res.get("verify_receipt_invalidated", False)),
                        "snapshot": fresh,
                    },
                )
                return

            if route_path == "/api/worktrees/gc":
                qs_post = urllib.parse.parse_qs(parsed.query)
                req_repo = (qs_post.get("repo") or [""])[0].strip()
                if req_repo and not parsed.path.startswith("/api/repos/"):
                    found_ctx = repo_registry.get(req_repo)
                    if found_ctx is None:
                        self._send_json(404, {"error": "unknown_repo", "repo_id": req_repo})
                        return
                    ctx = found_ctx
                if not ctx.writable:
                    self._send_readonly_error(ctx, "garbage-collect worktrees")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                if cns_worktree is None:
                    self._send_json(503, {"error": "worktree_module_unavailable"})
                    return
                confirm = body.get("confirm") is True
                try:
                    t_branch = _validate_safe_git_ref(body.get("target_branch"))
                except ValueError as exc:
                    self._send_json(400, {"error": "invalid_target_branch", "message": str(exc)})
                    return
                bindings = _collect_worktree_bindings(ctx)
                gc_res = cns_worktree.gc_worktrees(
                    ctx.repo_root,
                    card_statuses=bindings["all_card_statuses"],
                    active_presence_worktrees=bindings["active_presence_wts"],
                    target_branch=t_branch,
                    confirm=confirm,
                    card_worktrees=bindings["all_card_worktrees"],
                )
                pub_uids = set(bindings["public_cards_by_uid"].keys()) | set(bindings["public_cards_by_id"].keys())
                priv_ids = bindings["private_card_ids"] | bindings.get("private_epic_ids", set())
                wt_branch_by_path: dict[str, str] = {}
                if ctx.exclude_private:
                    wt_branch_by_path = {
                        str(w.get("path") or ""): str(w.get("branch") or "")
                        for w in cns_worktree.discover_worktrees(ctx.repo_root, target_branch=t_branch)
                        if isinstance(w, dict)
                    }

                def _sanitize_gc_entries(entries: list[Any]) -> list[dict[str, Any]]:
                    out_list: list[dict[str, Any]] = []
                    for item in entries:
                        if not isinstance(item, dict):
                            continue
                        rec = dict(item)
                        if ctx.exclude_private:
                            rec_path = str(rec.get("path") or "")
                            try:
                                rec_path_norm = str(Path(rec_path).expanduser().resolve()) if rec_path else ""
                            except OSError:
                                rec_path_norm = rec_path
                            rec_branch = str(
                                rec.get("branch")
                                or wt_branch_by_path.get(rec_path)
                                or wt_branch_by_path.get(rec_path_norm)
                                or ""
                            )
                            rec_bc = str(rec.get("bound_card") or "")
                            rec_reason = str(rec.get("reason") or "")
                            reason_bc = ""
                            if rec_reason.startswith("active_card:"):
                                rest = rec_reason[len("active_card:"):]
                                reason_bc = rest.rsplit(":", 1)[0] if ":" in rest else rest
                            branch_tail = rec_branch.rsplit("/", 1)[-1] if "/" in rec_branch else rec_branch
                            is_priv_rec = (
                                rec_path in bindings["private_wt_paths"]
                                or rec_path_norm in bindings["private_wt_paths"]
                                or (rec_branch and rec_branch in bindings["private_branches"])
                                or (branch_tail and branch_tail in bindings["private_card_ids"])
                                or (rec_bc and rec_bc not in pub_uids)
                                or (reason_bc and (reason_bc in bindings["private_card_ids"] or reason_bc not in pub_uids))
                                or any(
                                    tok and re.search(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])", rec_reason)
                                    for tok in priv_ids
                                )
                                or any(
                                    tok and re.search(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])", rec_path)
                                    for tok in bindings.get("private_epic_ids", set())
                                )
                            )
                            if is_priv_rec:
                                rec["path"] = "[private-worktree]"
                                if "branch" in rec:
                                    rec["branch"] = "[private-branch]"
                                if "bound_card" in rec:
                                    rec["bound_card"] = None
                                if rec.get("reason"):
                                    prefix = str(rec["reason"]).split(":", 1)[0]
                                    if any(
                                        tok and re.search(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])", prefix)
                                        for tok in priv_ids
                                    ):
                                        rec["reason"] = "[private-reason]"
                                    else:
                                        rec["reason"] = prefix
                        out_list.append(rec)
                    return out_list

                if confirm and gc_res.get("removed"):
                    ctx.invalidate_cache()
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "dry_run": not confirm,
                        "confirm": confirm,
                        "target_branch": t_branch,
                        "eligible": _sanitize_gc_entries(gc_res.get("eligible") or []),
                        "removed": _sanitize_gc_entries(gc_res.get("removed") or []),
                        "skipped": _sanitize_gc_entries(gc_res.get("skipped") or []),
                    },
                )
                return

            if route_path == "/api/governance/setup":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "configure EOS governance")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                mand_mod = _load_eos_mandates()
                if mand_mod is None:
                    self._send_json(503, {"error": "mandates_module_unavailable"})
                    return
                try:
                    setup_res = _apply_governance_setup(ctx, body, actor=actor_handle)
                except mand_mod.MandateConflictError as exc:
                    self._send_json(409, {"error": "mandate_epoch_conflict", "message": str(exc)})
                    return
                except (mand_mod.MandateError, ValueError, cns_blueprints.BlueprintError if cns_blueprints is not None else Exception) as exc:
                    self._send_json(400, {"error": "governance_setup_failed", "message": str(exc)})
                    return
                self._send_json(200, setup_res)
                return

            if route_path == "/api/governance/freeze":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "freeze or unfreeze Autopilot")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                mand_mod = _load_eos_mandates()
                if mand_mod is None:
                    self._send_json(503, {"error": "mandates_module_unavailable"})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                fr_action = str(body.get("action") or "").strip().lower()
                if not fr_action and "frozen" in body:
                    fr_action = "freeze" if bool(body.get("frozen")) else "unfreeze"
                if fr_action not in ("freeze", "unfreeze"):
                    self._send_json(400, {"error": "invalid_action", "message": "action must be 'freeze' or 'unfreeze'."})
                    return
                reason = str(body.get("reason") or ("Soft freeze from Dashboard" if fr_action == "freeze" else "Unfrozen from Dashboard")).strip()
                note_reason = reason if actor_handle.lower() in ("human", "owner") else f"{reason} [actor={actor_handle}]"
                try:
                    if fr_action == "freeze":
                        fr_res = mand_mod.freeze_autopilot(ctx.repo_root, reason=note_reason, actor="human")
                    else:
                        fr_res = mand_mod.unfreeze_autopilot(ctx.repo_root, reason=note_reason, actor="human")
                except mand_mod.MandateError as exc:
                    self._send_json(400, {"error": "governance_freeze_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, "action": fr_action, "freeze": fr_res, "state": _collect_governance_state_payload(ctx)})
                return

            if route_path == "/api/governance/canary-unlock":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "unlock canary gate")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                mand_mod = _load_eos_mandates()
                if mand_mod is None:
                    self._send_json(503, {"error": "mandates_module_unavailable"})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                reason = str(body.get("reason") or "Human Canary Unlock from Dashboard").strip()
                note_reason = reason if actor_handle.lower() in ("human", "owner") else f"{reason} [actor={actor_handle}]"
                try:
                    cu_res = mand_mod.unlock_canary(ctx.repo_root, actor="human", reason=note_reason)
                except mand_mod.MandateError as exc:
                    self._send_json(400, {"error": "canary_unlock_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, "canary": cu_res, "state": _collect_governance_state_payload(ctx)})
                return

            if route_path == "/api/governance/policy-studio":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "run Policy Studio")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                mand_mod = _load_eos_mandates()
                if mand_mod is None:
                    self._send_json(503, {"error": "mandates_module_unavailable"})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                try:
                    studio_res = _run_policy_studio_action(ctx, body, actor=actor_handle)
                except (mand_mod.MandateError, ValueError, yaml.YAMLError) as exc:
                    self._send_json(400, {"error": "policy_studio_failed", "message": str(exc)})
                    return
                self._send_json(200, studio_res)
                return

            if route_path == "/api/governance/proposals/decide":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "decide policy proposal")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                mand_mod = _load_eos_mandates()
                if mand_mod is None:
                    self._send_json(503, {"error": "mandates_module_unavailable"})
                    return
                ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                prop_id = str(body.get("proposal_id") or "").strip()
                prop_action = str(body.get("action") or "").strip()
                exp_sha = str(body.get("expected_sha256") or body.get("proposal_sha256") or "").strip()
                raw_ttl = body.get("ttl_seconds", 3600)
                if isinstance(raw_ttl, bool):
                    self._send_json(400, {"error": "invalid_ttl_seconds", "message": "ttl_seconds must be an integer."})
                    return
                try:
                    ttl_val = int(raw_ttl) if raw_ttl not in (None, "") else 3600
                except (TypeError, ValueError):
                    self._send_json(400, {"error": "invalid_ttl_seconds", "message": "ttl_seconds must be an integer."})
                    return
                if not prop_id or not exp_sha:
                    self._send_json(400, {"error": "missing_proposal_fields", "message": "proposal_id and expected_sha256 are required."})
                    return
                try:
                    dec_res = mand_mod.decide_policy_proposal(
                        ctx.repo_root,
                        prop_id,
                        action=prop_action,
                        actor="human",
                        expected_sha256=exp_sha,
                        ttl_seconds=ttl_val,
                    )
                except mand_mod.MandateConflictError as exc:
                    self._send_json(409, {"error": "proposal_conflict", "message": str(exc)})
                    return
                except (mand_mod.MandateError, ValueError) as exc:
                    self._send_json(400, {"error": "proposal_decide_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, "decision": dec_res, "state": _collect_governance_state_payload(ctx)})
                return

            if route_path == "/api/governance/external-skills/decide":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "decide external skill proposal")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                cns_sk_mod = _load_eos_skills()
                if cns_sk_mod is None:
                    self._send_json(503, {"ok": False, "error": "skills_module_unavailable"})
                    return
                ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                prop_id = str(body.get("proposal_id") or "").strip()
                decision_val = str(body.get("decision") or body.get("action") or "").strip()
                exp_sha = str(body.get("expected_sha256") or body.get("bundle_sha256") or "").strip()
                reason_val = str(body.get("reason") or "").strip()
                if not prop_id or not exp_sha:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "missing_proposal_fields",
                            "message": "proposal_id and expected_sha256 are required.",
                        },
                    )
                    return
                if ctx.exclude_private:
                    try:
                        all_ext = cns_sk_mod.list_external_skill_proposals(
                            ctx.repo_root, exclude_private=False, include_fenced=False, limit=0
                        )
                        pub_ext = cns_sk_mod.list_external_skill_proposals(
                            ctx.repo_root, exclude_private=True, include_fenced=False, limit=0
                        )
                    except Exception:  # noqa: BLE001 — fail closed on privacy checks
                        self._send_json(
                            403,
                            {
                                "ok": False,
                                "error": "forbidden_path",
                                "message": "Access to private external skill proposal refused.",
                            },
                        )
                        return
                    all_prop_ids = {str(p.get("proposal_id") or "") for p in all_ext}
                    pub_prop_ids = {str(p.get("proposal_id") or "") for p in pub_ext}
                    if prop_id in all_prop_ids and prop_id not in pub_prop_ids:
                        self._send_json(
                            403,
                            {
                                "ok": False,
                                "error": "forbidden_path",
                                "message": "Access to private external skill proposal refused.",
                            },
                        )
                        return
                try:
                    dec_res = cns_sk_mod.decide_external_skill_proposal(
                        ctx.repo_root,
                        prop_id,
                        decision=decision_val,
                        actor="human",
                        actor_kind="human",
                        expected_sha256=exp_sha,
                        reason=reason_val,
                    )
                except cns_sk_mod.SkillsNotFoundError as exc:
                    self._send_json(404, {"ok": False, "error": "proposal_not_found", "message": str(exc)})
                    return
                except cns_sk_mod.SkillsGateDeniedError as exc:
                    status_code = (
                        409
                        if exc.reason in ("toctou_sha256_mismatch", "proposal_already_decided")
                        else 403
                    )
                    scan_rep = (
                        _sanitize_governance_payload_for_privacy(
                            exc.scan_report, ctx.repo_root, exclude_private=True
                        )
                        if (ctx.exclude_private and exc.scan_report is not None)
                        else exc.scan_report
                    )
                    self._send_json(
                        status_code,
                        {
                            "ok": False,
                            "error": exc.reason or "external_skill_denied",
                            "message": str(exc),
                            "scan_report": scan_rep,
                        },
                    )
                    return
                except (cns_sk_mod.SkillsError, ValueError) as exc:
                    self._send_json(400, {"ok": False, "error": "external_skill_decide_failed", "message": str(exc)})
                    return
                if ctx.exclude_private:
                    dec_res = _sanitize_governance_payload_for_privacy(
                        dec_res, ctx.repo_root, exclude_private=True
                    )
                ctx.invalidate_cache()
                self._send_json(200, {"ok": True, "decision": dec_res, "state": _collect_governance_state_payload(ctx)})
                return

            if route_path == "/api/decisions/rollback-preview":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "preview decision rollback")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                mand_mod = _load_eos_mandates()
                em = ctx.epic_mod
                if mand_mod is None or em is None:
                    self._send_json(503, {"error": "rollback_unavailable"})
                    return
                dec_id = str(body.get("decision_id") or "").strip()
                if not dec_id:
                    self._send_json(400, {"error": "missing_decision_id", "message": "decision_id is required."})
                    return
                kept = [str(x).strip() for x in (body.get("kept_decisions") or []) if str(x).strip()]
                try:
                    preview = em.execute_decision_rollback(
                        ctx.repo_root,
                        dec_id,
                        dry_run=True,
                        kept_decisions=kept,
                    )
                except (em.CnsError, mand_mod.MandateError, ValueError) as exc:
                    self._send_json(400, {"error": "rollback_preview_failed", "message": str(exc)})
                    return
                ext_effects = list(preview.get("external_effects") or preview.get("irreversible_external_effects") or [])
                cur_epoch = int(mand_mod.get_mandate_epoch(ctx.repo_root))
                out_preview = _sanitize_governance_payload_for_privacy(preview, ctx.repo_root, exclude_private=ctx.exclude_private)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "decision_id": dec_id,
                        "mandate_epoch": cur_epoch,
                        "policy_version_label": f"Policy v{cur_epoch} · synced",
                        "preview_sha256": str(preview.get("preview_sha256") or ""),
                        "irreversible_external_warning": bool(ext_effects),
                        "external_effects": _sanitize_governance_payload_for_privacy(ext_effects, ctx.repo_root, exclude_private=ctx.exclude_private),
                        "preview": out_preview,
                    },
                )
                return

            if route_path == "/api/decisions/rollback":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "execute decision rollback")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                mand_mod = _load_eos_mandates()
                em = ctx.epic_mod
                if mand_mod is None or em is None:
                    self._send_json(503, {"error": "rollback_unavailable"})
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                dec_id = str(body.get("decision_id") or "").strip()
                preview_sha = str(body.get("preview_sha256") or body.get("confirm_sha") or "").strip()
                exp_epoch_raw = body.get("expected_mandate_epoch")
                if not dec_id:
                    self._send_json(400, {"error": "missing_decision_id", "message": "decision_id is required."})
                    return
                if not preview_sha:
                    self._send_json(400, {"error": "missing_preview_sha256", "message": "preview_sha256 from rollback-preview is required."})
                    return
                if exp_epoch_raw in (None, "") or isinstance(exp_epoch_raw, bool):
                    self._send_json(400, {"error": "missing_expected_mandate_epoch", "message": "expected_mandate_epoch is required."})
                    return
                try:
                    exp_epoch = int(exp_epoch_raw)
                except (TypeError, ValueError):
                    self._send_json(400, {"error": "invalid_expected_mandate_epoch", "message": "expected_mandate_epoch must be an integer."})
                    return
                cur_epoch = int(mand_mod.get_mandate_epoch(ctx.repo_root))
                if exp_epoch != cur_epoch:
                    self._send_json(
                        409,
                        {
                            "error": "mandate_epoch_conflict",
                            "message": f"Policy changed in the meantime (expected epoch {exp_epoch}, current {cur_epoch}). Refresh preview and retry.",
                            "current_mandate_epoch": cur_epoch,
                        },
                    )
                    return
                reason = str(body.get("reason") or f"Human disagreed & rolled back {dec_id} from Dashboard").strip()
                note_reason = reason if actor_handle.lower() in ("human", "owner") else f"{reason} [actor={actor_handle}]"
                narrow_rule = bool(body.get("narrow_rule", False))
                kept = [str(x).strip() for x in (body.get("kept_decisions") or []) if str(x).strip()]
                try:
                    rb_res = em.execute_decision_rollback(
                        ctx.repo_root,
                        dec_id,
                        dry_run=False,
                        reason=note_reason,
                        confirm_sha=preview_sha,
                        narrow_rule=narrow_rule,
                        actor="human",
                        kept_decisions=kept,
                    )
                except (em.CnsError, mand_mod.MandateError, ValueError) as exc:
                    msg_s = str(exc)
                    status_c = 409 if "confirm-sha mismatch" in msg_s.lower() or "toctou" in msg_s.lower() else 400
                    self._send_json(status_c, {"error": "rollback_failed", "message": msg_s})
                    return
                ctx.invalidate_cache()
                new_epoch = int(mand_mod.get_mandate_epoch(ctx.repo_root))
                fresh_snap = ctx.get_snapshot(force=True, lite=True)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "decision_id": dec_id,
                        "mandate_epoch": new_epoch,
                        "policy_version_label": f"Policy v{new_epoch} · synced",
                        "rollback": _sanitize_governance_payload_for_privacy(rb_res, ctx.repo_root, exclude_private=ctx.exclude_private),
                        "snapshot": fresh_snap,
                    },
                )
                return

            if route_path == "/api/streams/stall-remediate":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "remediate stalled card")
                    return
                if not self._check_csrf(ctx):
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                sr_epic = str(body.get("epic_id") or "").strip()
                sr_card = str(body.get("card_id") or "").strip()
                sr_action = str(body.get("action") or "inspect").strip().lower()
                if not sr_epic or not sr_card:
                    self._send_json(400, {"error": "missing_card_ref", "message": "epic_id and card_id are required."})
                    return
                priv_reason = _card_access_forbidden_reason(ctx, sr_epic, sr_card)
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                if sr_action == "clear_hold":
                    _invoke_control_endpoint(
                        ctx,
                        self,
                        "set_hold",
                        {"epic_id": sr_epic, "card_id": sr_card, "hold": False},
                        "set_hold",
                        body,
                    )
                    return
                if sr_action == "link_decision":
                    dec_id = str(body.get("decision_id") or "").strip()
                    if not dec_id:
                        self._send_json(400, {"error": "missing_decision_id", "message": "decision_id is required for link_decision."})
                        return
                    em = ctx.epic_mod
                    snap = ctx.get_snapshot(force=False, lite=True)
                    ep = cns_control._resolve_epic(ctx.repo_root, sr_epic, em, snapshot=snap)
                    try:
                        with em.epic_lock(ep):
                            cns_control._mutate_unclaimed_card_front_matter_unlocked(
                                ep,
                                sr_card,
                                {"awaiting_decision": dec_id},
                                f"linked decision {dec_id} via stall remediation",
                                epic_mod=em,
                            )
                    except cns_control.ControlError as exc:
                        self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                        return
                    except em.CardClaimedError as exc:
                        self._send_json(409, {"error": "card_claimed_by_agent", "message": str(exc), "claimed_by": exc.agent})
                        return
                    except em.CnsError as exc:
                        self._send_json(400, {"error": "stall_remediate_failed", "message": str(exc)})
                        return
                    ctx.invalidate_cache()
                    fresh_snap = ctx.get_snapshot(force=True, lite=True)
                    self._send_json(200, {"ok": True, "action": "link_decision", "epic_id": ep.name, "card_id": sr_card, "decision_id": dec_id, "snapshot": fresh_snap})
                    return
                if sr_action == "inspect":
                    snap = ctx.get_snapshot(force=False, lite=True)
                    match = next(
                        (it for it in (snap.get("items") or []) if it.get("epic_id") == sr_epic and it.get("id") == sr_card),
                        None,
                    )
                    if match is None:
                        self._send_json(404, {"error": "card_not_found", "epic_id": sr_epic, "card_id": sr_card})
                        return
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "action": "inspect",
                            "card": {
                                "uid": match.get("uid"),
                                "epic_id": match.get("epic_id"),
                                "id": match.get("id"),
                                "title": match.get("title"),
                                "status": match.get("status"),
                                "effective_status": match.get("effective_status"),
                                "stalled": bool(match.get("stalled")),
                                "stall_exempt": bool(match.get("stall_exempt")),
                                "stall_exempt_reasons": list(match.get("stall_exempt_reasons") or []),
                                "hold": bool(match.get("hold")),
                                "hold_reason": match.get("hold_reason") or "",
                                "decision_blocked": bool(match.get("decision_blocked")),
                                "blocking_decisions": list(match.get("blocking_decisions") or []),
                                "awaiting_decision": match.get("awaiting_decision") or "",
                                "claimed": bool(match.get("claimed")),
                                "claimed_by": match.get("claimed_by") or "",
                            },
                        },
                    )
                    return
                self._send_json(400, {"error": "invalid_action", "message": "action must be inspect, clear_hold, or link_decision."})
                return

            if route_path in ("/api/cards/resume-human", "/api/card/resume-human"):
                if not ctx.writable:
                    self._send_readonly_error(ctx, "resume human-wait card")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_human_wait is None:
                    self._send_json(503, {"error": "human_wait_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, _actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                rh_epic = str(body.get("epic_id") or "").strip()
                rh_card = str(body.get("card_id") or "").strip()
                rh_note = str(body.get("note") or body.get("reason") or "").strip()
                eff_actor = str(body.get("actor") or "").strip() or "human"
                if not rh_epic or not rh_card:
                    self._send_json(400, {"error": "missing_card_ref", "message": "epic_id and card_id are required."})
                    return
                priv_reason = _card_access_forbidden_reason(ctx, rh_epic, rh_card)
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                em = ctx.epic_mod
                snap = ctx.get_snapshot(force=False, lite=True)
                try:
                    ep = cns_control._resolve_epic(ctx.repo_root, rh_epic, em, snapshot=snap)
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                if ctx.exclude_private and (
                    cns_privacy.is_epic_in_private_stream(ctx.repo_root, ep.root)
                    or _is_path_in_private_scope(ctx, ep.root.resolve())
                ):
                    self._send_json(403, {"error": "forbidden_path", "message": "Access to private stream card refused."})
                    return
                try:
                    resume_fn = getattr(em, "resume_human_card", None)
                    if callable(resume_fn):
                        res = resume_fn(ep, rh_card, actor=eff_actor, note=rh_note)
                    else:
                        res = cns_human_wait.resume_human_wait(
                            ctx.repo_root,
                            ep.name,
                            rh_card,
                            actor=eff_actor,
                            note=rh_note,
                        )
                except cns_human_wait.HumanWaitPermissionError as exc:
                    self._send_json(403, {"error": getattr(exc, "decision", "deny_human_only"), "message": str(exc)})
                    return
                except cns_human_wait.HumanWaitStateError as exc:
                    self._send_json(409, {"error": getattr(exc, "decision", "invalid_wait_state"), "message": str(exc)})
                    return
                except cns_human_wait.HumanWaitError as exc:
                    self._send_json(400, {"error": getattr(exc, "decision", "human_wait_error"), "message": str(exc)})
                    return
                except em.CnsError as exc:
                    self._send_json(400, {"error": "resume_human_failed", "message": str(exc)})
                    return
                ctx.invalidate_cache()
                fresh_snap = ctx.get_snapshot(force=True, lite=True)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "result": res,
                        "snapshot": fresh_snap,
                        "board": fresh_snap.get("board") or ctx.collect_enriched_board(),
                    },
                )
                return

            if route_path in ("/api/cards/archive", "/api/cards/unarchive", "/api/cards/trash", "/api/cards/restore"):
                if not ctx.writable:
                    self._send_readonly_error(ctx, f"card lifecycle ({route_path})")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_card_lifecycle is None:
                    self._send_json(503, {"error": "card_lifecycle_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, _actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                lc_epic = str(body.get("epic_id") or "").strip()
                lc_card = str(body.get("card_id") or "").strip()
                lc_reason = str(body.get("reason") or body.get("note") or "").strip()
                eff_actor = str(body.get("actor") or "").strip() or "human"
                if not lc_epic or not lc_card:
                    self._send_json(400, {"error": "missing_card_ref", "message": "epic_id and card_id are required."})
                    return
                priv_reason = _card_access_forbidden_reason(ctx, lc_epic, lc_card)
                if priv_reason:
                    self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                    return
                em = ctx.epic_mod
                snap = ctx.get_snapshot(force=False, lite=True)
                try:
                    ep = cns_control._resolve_epic(ctx.repo_root, lc_epic, em, snapshot=snap)
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                if ctx.exclude_private and (
                    cns_privacy.is_epic_in_private_stream(ctx.repo_root, ep.root)
                    or _is_path_in_private_scope(ctx, ep.root.resolve())
                ):
                    self._send_json(403, {"error": "forbidden_path", "message": "Access to private stream card refused."})
                    return
                fn_map = {
                    "/api/cards/archive": cns_card_lifecycle.archive_card,
                    "/api/cards/unarchive": cns_card_lifecycle.unarchive_card,
                    "/api/cards/trash": cns_card_lifecycle.trash_card,
                    "/api/cards/restore": cns_card_lifecycle.restore_card,
                }
                lc_fn = fn_map[route_path]
                extra_kwargs: dict[str, Any] = {}
                if route_path == "/api/cards/trash":
                    extra_kwargs["confirm_verified_delete"] = bool(body.get("confirm_verified_delete"))
                try:
                    res = lc_fn(
                        ctx.repo_root,
                        ep.root,
                        lc_card,
                        actor=eff_actor,
                        reason=lc_reason,
                        **extra_kwargs,
                    )
                except cns_card_lifecycle.CardLifecycleNotFoundError as exc:
                    self._send_json(404, {"error": getattr(exc, "decision", "card_not_found"), "message": str(exc)})
                    return
                except cns_card_lifecycle.CardLifecycleError as exc:
                    dec = str(getattr(exc, "decision", "card_lifecycle_error") or "card_lifecycle_error")
                    status = (
                        409
                        if dec in ("deny_card_claimed", "deny_verified_delete_requires_confirm")
                        else (403 if dec.startswith("deny_private") or dec == "deny_purge_human_only" else 400)
                    )
                    err_extra = dict(getattr(exc, "details", {}) or {})
                    if dec == "deny_verified_delete_requires_confirm":
                        err_extra["requires_verified_delete_confirm"] = True
                    self._send_json(status, {"error": dec, "code": dec, "message": str(exc), **err_extra})
                    return
                ctx.invalidate_cache()
                fresh_snap = ctx.get_snapshot(force=True, lite=True)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "result": res,
                        "lifecycle": _collect_cards_lifecycle_payload(ctx),
                        "snapshot": fresh_snap,
                    },
                )
                return

            if route_path == "/api/cards/purge":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "purge trashed cards")
                    return
                if not self._check_csrf(ctx):
                    return
                if cns_card_lifecycle is None:
                    self._send_json(503, {"error": "card_lifecycle_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                _, _actor_handle = ctx.resolve_local_actor(body, keys=("actor", "by", "by_handle"))
                eff_actor = str(body.get("actor") or "").strip() or "human"
                confirm_purge = body.get("confirm_purge") is True
                select_all = bool(body.get("select_all", False))
                pg_epic = str(body.get("epic_id") or "").strip()
                raw_ids = body.get("card_ids")
                single_cid = str(body.get("card_id") or "").strip()
                card_ids: list[str] = [str(c).strip() for c in raw_ids if str(c).strip()] if isinstance(raw_ids, list) else []
                if single_cid and single_cid not in card_ids:
                    card_ids.append(single_cid)
                raw_items = body.get("items")
                em = ctx.epic_mod
                snap = ctx.get_snapshot(force=False, lite=True)
                purged_all: list[str] = []
                results_all: list[dict[str, Any]] = []
                try:
                    if isinstance(raw_items, list) and raw_items:
                        grouped: dict[str, list[str]] = {}
                        for row in raw_items:
                            if not isinstance(row, dict):
                                continue
                            r_ep = str(row.get("epic_id") or "").strip()
                            r_cid = str(row.get("card_id") or "").strip()
                            if not r_ep or not r_cid:
                                continue
                            priv_reason = _card_access_forbidden_reason(ctx, r_ep, r_cid)
                            if priv_reason:
                                self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                                return
                            grouped.setdefault(r_ep, []).append(r_cid)
                        if not grouped:
                            self._send_json(400, {"error": "missing_card_ref", "message": "items must include epic_id and card_id."})
                            return
                        for r_ep, r_cids in grouped.items():
                            ep = cns_control._resolve_epic(ctx.repo_root, r_ep, em, snapshot=snap)
                            if ctx.exclude_private and (
                                cns_privacy.is_epic_in_private_stream(ctx.repo_root, ep.root)
                                or _is_path_in_private_scope(ctx, ep.root.resolve())
                            ):
                                self._send_json(403, {"error": "forbidden_path", "message": "Access to private stream card refused."})
                                return
                            res = cns_card_lifecycle.purge_trashed_cards(
                                ctx.repo_root,
                                ep.root,
                                r_cids,
                                actor=eff_actor,
                                confirm_purge=confirm_purge,
                                select_all=False,
                            )
                            results_all.append(res)
                            purged_all.extend([f"{ep.name}/{cid}" for cid in (res.get("purged_ids") or [])])
                    elif pg_epic:
                        priv_reason = _card_access_forbidden_reason(ctx, pg_epic, card_ids[0] if len(card_ids) == 1 else "")
                        if priv_reason:
                            self._send_json(403, {"error": "forbidden_path", "message": priv_reason})
                            return
                        for cid in card_ids:
                            cid_priv = _card_access_forbidden_reason(ctx, pg_epic, cid)
                            if cid_priv:
                                self._send_json(403, {"error": "forbidden_path", "message": cid_priv})
                                return
                        ep = cns_control._resolve_epic(ctx.repo_root, pg_epic, em, snapshot=snap)
                        if ctx.exclude_private and (
                            cns_privacy.is_epic_in_private_stream(ctx.repo_root, ep.root)
                            or _is_path_in_private_scope(ctx, ep.root.resolve())
                        ):
                            self._send_json(403, {"error": "forbidden_path", "message": "Access to private stream card refused."})
                            return
                        res = cns_card_lifecycle.purge_trashed_cards(
                            ctx.repo_root,
                            ep.root,
                            card_ids or None,
                            actor=eff_actor,
                            confirm_purge=confirm_purge,
                            select_all=select_all,
                        )
                        results_all.append(res)
                        purged_all.extend(list(res.get("purged_ids") or []))
                    elif select_all:
                        iter_fn = getattr(em, "_iter_repo_epics_for_board", None)
                        epics = iter_fn(ctx.repo_root) if callable(iter_fn) else []
                        allowed_epics = []
                        for ep in epics:
                            if ctx.exclude_private:
                                try:
                                    if cns_privacy.is_epic_in_private_stream(ctx.repo_root, ep.root) or _is_path_in_private_scope(ctx, ep.root.resolve()):
                                        continue
                                except Exception:  # noqa: BLE001
                                    continue
                            allowed_epics.append(ep)
                        if not allowed_epics:
                            # Enforce human-only + confirm_purge gates even if no epics are present
                            pre_dec = cns_card_lifecycle.evaluate_card_archive_trash_gate(
                                action="purge",
                                actor_is_human=cns_card_lifecycle._is_human_actor(eff_actor),
                                card_is_claimed=False,
                                card_in_trash=True,
                                confirm_purge=confirm_purge,
                                preserves_private_boundary=True,
                            )
                            if pre_dec != "allow_human_permanent_purge":
                                raise cns_card_lifecycle.CardLifecycleError(
                                    f"Permanent purge refused by gate ({pre_dec}): requires human actor and confirm_purge=True",
                                    decision=pre_dec,
                                    details={"actor": eff_actor, "confirm_purge": bool(confirm_purge)},
                                )
                        for ep in allowed_epics:
                            trashed_here = cns_card_lifecycle.list_trashed_cards(ctx.repo_root, ep.root)
                            if not trashed_here and len(allowed_epics) > 1 and confirm_purge and cns_card_lifecycle._is_human_actor(eff_actor):
                                continue
                            res = cns_card_lifecycle.purge_trashed_cards(
                                ctx.repo_root,
                                ep.root,
                                actor=eff_actor,
                                confirm_purge=confirm_purge,
                                select_all=True,
                            )
                            results_all.append(res)
                            purged_all.extend([f"{ep.name}/{cid}" for cid in (res.get("purged_ids") or [])])
                    else:
                        self._send_json(400, {"error": "missing_card_ref", "message": "epic_id, items, or select_all=true is required."})
                        return
                except cns_control.ControlError as exc:
                    self._send_json(exc.status, {"error": exc.code, "message": str(exc), **exc.extra})
                    return
                except cns_card_lifecycle.CardLifecycleNotFoundError as exc:
                    self._send_json(404, {"error": getattr(exc, "decision", "card_not_found"), "message": str(exc)})
                    return
                except cns_card_lifecycle.CardLifecycleError as exc:
                    dec = str(getattr(exc, "decision", "purge_blocked") or "purge_blocked")
                    status = 403 if dec in ("deny_purge_human_only", "deny_private_boundary_violation") else (409 if dec == "deny_card_claimed" else 400)
                    self._send_json(status, {"error": dec, "message": str(exc), **dict(getattr(exc, "details", {}) or {})})
                    return
                ctx.invalidate_cache()
                fresh_snap = ctx.get_snapshot(force=True, lite=True)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "purged_ids": purged_all,
                        "count": len(purged_all),
                        "results": results_all,
                        "lifecycle": _collect_cards_lifecycle_payload(ctx),
                        "snapshot": fresh_snap,
                    },
                )
                return

            if route_path == "/api/gc/shipped":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "close shipped SwarmCNS items")
                    return
                if not self._check_csrf(ctx):
                    return
                gc_mod = _load_cns_gc()
                if gc_mod is None:
                    self._send_json(503, {"error": "gc_module_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                apply_flag = bool(body.get("apply", False))
                report = gc_mod.run_shipped_gc(
                    ctx.repo_root,
                    apply=apply_flag,
                    include_private=not ctx.exclude_private,
                    epic_mod=epic_mod,
                )
                if apply_flag and report.get("applied"):
                    ctx.invalidate_cache()
                fresh_snap = ctx.get_snapshot(force=bool(apply_flag and report.get("applied")), lite=True)
                out = _sanitize_gc_report(
                    report,
                    repo_id=ctx.repo_id,
                    exclude_private=ctx.exclude_private,
                )
                out["snapshot"] = fresh_snap
                self._send_json(200, out)
                return

            if route_path == "/api/upstream/check":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "run upstream drift check")
                    return
                if not self._check_csrf(ctx):
                    return
                up_mod = _load_cns_upstream()
                if up_mod is None:
                    self._send_json(503, {"ok": False, "error": "upstream_module_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                offline_flag = bool(body.get("offline", False))
                card_flag = bool(body.get("card", False))
                raw_entry_ids = body.get("entry_ids")
                watch_ids: list[str] | None = None
                if raw_entry_ids is not None:
                    if not isinstance(raw_entry_ids, list):
                        self._send_json(400, {"ok": False, "error": "invalid_entry_ids", "message": "entry_ids must be a list of strings."})
                        return
                    watch_ids = []
                    for eid in raw_entry_ids:
                        if not isinstance(eid, str) or not eid.strip():
                            self._send_json(400, {"ok": False, "error": "invalid_entry_ids", "message": "entry_ids must contain non-empty strings."})
                            return
                        watch_ids.append(eid.strip())
                try:
                    res = up_mod.check_upstreams(
                        ctx.repo_root,
                        offline=offline_flag,
                        watch_ids=watch_ids or None,
                        dry_run=not card_flag,
                        create_cards=card_flag,
                        write_state=card_flag and not offline_flag,
                        exclude_private=ctx.exclude_private,
                    )
                except (up_mod.UpstreamError, ValueError) as exc:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "upstream_check_failed",
                            "message": _strip_upstream_host_text(exc, ctx.repo_root),
                        },
                    )
                    return

                clean_results: list[dict[str, Any]] = []
                for item in res.get("results") or ():
                    if not isinstance(item, dict):
                        continue
                    rec = dict(item)
                    if rec.get("error"):
                        rec["error"] = _strip_upstream_host_text(rec["error"], ctx.repo_root)
                    if ctx.exclude_private and rec.get("last_card_id"):
                        rec["last_card_id"] = None
                    if ctx.exclude_private and rec.get("card_id"):
                        rec["card_id"] = None
                    clean_results.append(rec)

                clean_cards_created: list[dict[str, Any]] = []
                for c_item in res.get("cards_created") or ():
                    if isinstance(c_item, dict):
                        cc = dict(c_item)
                        cc.pop("card_path", None)
                        if ctx.exclude_private and cc.get("card_id"):
                            cc["card_id"] = None
                        clean_cards_created.append(cc)

                clean_cards_dedup: list[dict[str, Any]] = []
                for d_item in res.get("cards_deduplicated") or ():
                    if isinstance(d_item, dict):
                        dc = dict(d_item)
                        dc.pop("card_path", None)
                        if ctx.exclude_private and dc.get("card_id"):
                            dc["card_id"] = None
                        clean_cards_dedup.append(dc)

                state_changed = bool(res.get("enabled") and card_flag and not offline_flag)
                if state_changed:
                    ctx.invalidate_cache()
                summary = _collect_upstream_watch_summary(
                    ctx.repo_root,
                    exclude_private=ctx.exclude_private,
                )
                if res.get("enabled") and not offline_flag and not card_flag:
                    by_id = {str(r.get("id") or ""): r for r in clean_results if r.get("id")}
                    merged_items: list[dict[str, Any]] = []
                    seen_ids: set[str] = set()
                    for existing_it in summary.get("items") or []:
                        wid = str(existing_it.get("id") or "")
                        seen_ids.add(wid)
                        if wid in by_id:
                            r = by_id[wid]
                            merged_items.append(
                                {
                                    **existing_it,
                                    "status": str(r.get("status") or existing_it.get("status") or ""),
                                    "actionable": bool(r.get("actionable")),
                                    "severity": str(r.get("severity") or existing_it.get("severity") or "P2"),
                                    "current_version": r.get("last_audited_version") or existing_it.get("current_version"),
                                    "last_audited_version": r.get("last_audited_version") or existing_it.get("last_audited_version"),
                                    "latest_version": r.get("latest_version") or existing_it.get("latest_version"),
                                    "bump_kind": str(r.get("bump_kind") or "none"),
                                    "reason": str(r.get("reason") or ""),
                                    "matched_signals": list(r.get("matched_signals") or ()),
                                    "owned_adapters": list(r.get("owned_adapters") or existing_it.get("owned_adapters") or ()),
                                    "error": r.get("error"),
                                }
                            )
                        else:
                            merged_items.append(existing_it)
                    for wid, r in by_id.items():
                        if wid not in seen_ids:
                            merged_items.append(
                                {
                                    "id": wid,
                                    "display_name": str(r.get("display_name") or wid),
                                    "source_type": str(r.get("source_type") or ""),
                                    "status": str(r.get("status") or "checked_clean"),
                                    "actionable": bool(r.get("actionable")),
                                    "severity": str(r.get("severity") or "P2"),
                                    "current_version": r.get("last_audited_version"),
                                    "last_audited_version": r.get("last_audited_version"),
                                    "latest_version": r.get("latest_version"),
                                    "bump_kind": str(r.get("bump_kind") or "none"),
                                    "reason": str(r.get("reason") or ""),
                                    "matched_signals": list(r.get("matched_signals") or ()),
                                    "owned_adapters": list(r.get("owned_adapters") or ()),
                                    "error": r.get("error"),
                                }
                            )
                    act_n = sum(
                        1
                        for it in merged_items
                        if it.get("status") == "actionable_drift" or bool(it.get("actionable"))
                    )
                    err_n = sum(1 for it in merged_items if it.get("status") == "error")
                    cln_n = sum(1 for it in merged_items if it.get("status") == "checked_clean")
                    summary["items"] = merged_items
                    summary["counts"] = {
                        "total": max(int(summary["counts"].get("total") or 0), len(merged_items)),
                        "clean": cln_n,
                        "actionable": act_n,
                        "error": err_n,
                    }
                    summary["status"] = "drift" if act_n > 0 else ("error" if err_n > 0 else "clean")
                    summary["last_checked_at"] = _format_utc_iso_or_none(time.time())

                out_payload: dict[str, Any] = {
                    **res,
                    "results": clean_results,
                    "cards_created": clean_cards_created,
                    "cards_deduplicated": clean_cards_dedup,
                    "repo_id": ctx.repo_id,
                    "summary": summary,
                }
                if state_changed:
                    out_payload["snapshot"] = ctx.get_snapshot(force=True, lite=True)
                self._send_json(200, out_payload)
                return

            if route_path == "/api/upstream/ack":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "acknowledge upstream version")
                    return
                if not self._check_csrf(ctx):
                    return
                up_mod = _load_cns_upstream()
                if up_mod is None:
                    self._send_json(503, {"ok": False, "error": "upstream_module_unavailable"})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                entry_id = body.get("entry_id")
                version = body.get("version")
                if (
                    not isinstance(entry_id, str)
                    or not entry_id.strip()
                    or not isinstance(version, str)
                    or not version.strip()
                ):
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "invalid_ack_params",
                            "message": "Provide non-empty string 'entry_id' and 'version'.",
                        },
                    )
                    return
                clean_entry_id = entry_id.strip()
                if ctx.exclude_private:
                    try:
                        manifest = up_mod.load_upstream_watch_manifest(ctx.repo_root, strict_boundaries=False)
                        priv_pol = cns_privacy.load_privacy_policy(ctx.repo_root)
                        watches = list(manifest.get("watches") or [])
                        matching = [
                            w for w in watches
                            if isinstance(w, dict) and str(w.get("id") or "").strip() == clean_entry_id
                        ]
                        if not matching or any(
                            up_mod._is_watch_private(ctx.repo_root, w, policy=priv_pol) for w in matching
                        ):
                            self._send_json(
                                404,
                                {
                                    "ok": False,
                                    "error": "upstream_watch_not_found",
                                    "message": "Upstream watch entry not found.",
                                },
                            )
                            return
                    except up_mod.UpstreamConfigError as exc:
                        self._send_json(
                            400,
                            {
                                "ok": False,
                                "error": "upstream_ack_failed",
                                "message": _strip_upstream_host_text(exc, ctx.repo_root),
                            },
                        )
                        return
                note = str(body.get("note") or "").strip()
                try:
                    ack_res = up_mod.ack_upstream_version(
                        ctx.repo_root,
                        clean_entry_id,
                        version.strip(),
                        acked_by="dashboard",
                        note=note,
                    )
                except (up_mod.UpstreamError, ValueError) as exc:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "upstream_ack_failed",
                            "message": _strip_upstream_host_text(exc, ctx.repo_root),
                        },
                    )
                    return
                ctx.invalidate_cache()
                fresh_snap = ctx.get_snapshot(force=True, lite=True)
                summary = _collect_upstream_watch_summary(
                    ctx.repo_root,
                    exclude_private=ctx.exclude_private,
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "repo_id": ctx.repo_id,
                        "watch_id": ack_res.get("watch_id"),
                        "acked_version": ack_res.get("acked_version"),
                        "acked_at": ack_res.get("acked_at"),
                        "acked_by": ack_res.get("acked_by"),
                        "note": ack_res.get("note") or "",
                        "manifest_updated": bool(ack_res.get("manifest_updated")),
                        "summary": summary,
                        "snapshot": fresh_snap,
                    },
                )
                return
            if route_path == "/api/cloud/tokens/revoke":
                if not ctx.writable:
                    self._send_readonly_error(ctx, "revoke cloud worker tokens")
                    return
                if not self._check_csrf(ctx):
                    return
                mcp_http_mod = _get_cns_mcp_http()
                if mcp_http_mod is None:
                    self._send_json(503, {"ok": False, "error": "mcp_http_module_unavailable"}, vary=_SCOPE_VARY_HEADERS)
                    return
                body = self._read_json_body()
                if body is None:
                    return
                raw_label = str(body.get("label") or "").strip()
                raw_fp = str(body.get("fingerprint") or "").strip()
                if not raw_label and not raw_fp:
                    self._send_json(
                        400,
                        {"ok": False, "error": "missing_token_selector", "message": "Provide 'label' or 'fingerprint'."},
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                req_qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                resolved_v = self._resolve_request_viewer_or_400(ctx, req_qs)
                if resolved_v is None:
                    return
                req_viewer_rev, _req_excl_rev = resolved_v
                _store_valid, existing_rows_all, _store_reason = _list_cloud_worker_token_rows(ctx.repo_root)
                existing_rows = [r for r in existing_rows_all if _token_row_visible_to_viewer(r, req_viewer_rev)]
                target_label = raw_label
                if not target_label and raw_fp:
                    matched = [r for r in existing_rows if r.get("fingerprint") == raw_fp]
                    if not matched:
                        self._send_json(
                            404,
                            {"ok": False, "error": "token_not_found", "fingerprint": raw_fp},
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                    target_label = str(matched[0]["label"])
                else:
                    # Enforce cloud_worker scope so Dashboard Cloud Agents cannot revoke non-cloud tokens.
                    listing = mcp_http_mod.list_mcp_http_tokens(ctx.repo_root)
                    all_rows = listing.get("tokens") if isinstance(listing, Mapping) else []
                    found_any = next(
                        (r for r in (all_rows or []) if isinstance(r, Mapping) and str(r.get("label") or "") == target_label),
                        None,
                    )
                    if found_any is None:
                        self._send_json(
                            404,
                            {"ok": False, "error": "token_not_found", "label": target_label},
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                    if str(found_any.get("profile") or "") != "cloud_worker":
                        self._send_json(
                            403,
                            {
                                "ok": False,
                                "error": "not_cloud_worker_token",
                                "message": "Only cloud_worker tokens may be revoked from Cloud Agents settings.",
                            },
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                    if not _token_row_visible_to_viewer(found_any, req_viewer_rev):
                        self._send_json(
                            404,
                            {"ok": False, "error": "token_not_found", "label": target_label},
                            vary=_SCOPE_VARY_HEADERS,
                        )
                        return
                try:
                    rev_res = mcp_http_mod.revoke_mcp_http_token(ctx.repo_root, label=target_label)
                except ValueError as exc:
                    self._send_json(
                        400,
                        {"ok": False, "error": "invalid_token_label", "message": str(exc)},
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                except PermissionError as exc:
                    self._send_json(
                        500,
                        {"ok": False, "error": "token_store_error", "message": cns_secret_patterns.redact_secrets(str(exc))},
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                if not rev_res.get("ok"):
                    self._send_json(
                        404,
                        {"ok": False, "error": str(rev_res.get("reason") or "token_not_found"), "label": target_label},
                        vary=_SCOPE_VARY_HEADERS,
                    )
                    return
                _sv_after, updated_rows_all, _sr_after = _list_cloud_worker_token_rows(ctx.repo_root)
                updated_rows = [r for r in updated_rows_all if _token_row_visible_to_viewer(r, req_viewer_rev)]
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "revoked": True,
                        "label": str(rev_res.get("label") or target_label),
                        "fingerprint": str(rev_res.get("fingerprint") or ""),
                        "tokens": updated_rows,
                    },
                    vary=_SCOPE_VARY_HEADERS,
                )
                return

            self._handle_post_fallback(ctx, route_path, qs=urllib.parse.parse_qs(parsed.query))

        def do_PUT(self) -> None:
            if not self._check_host():
                return
            gate = evaluate_portfolio_http_gate("trusted", False, "other", "mutating", True, True)
            self._send_json(403 if gate == "deny_403" else 405, {"error": "method_not_allowed"})

        def do_DELETE(self) -> None:
            if not self._check_host():
                return
            gate = evaluate_portfolio_http_gate("trusted", False, "other", "mutating", True, True)
            self._send_json(403 if gate == "deny_403" else 405, {"error": "method_not_allowed"})

        def do_PATCH(self) -> None:
            if not self._check_host():
                return
            gate = evaluate_portfolio_http_gate("trusted", False, "other", "mutating", True, True)
            self._send_json(403 if gate == "deny_403" else 405, {"error": "method_not_allowed"})

    server = _ThreadedHTTPServer((host, port), _Handler)
    # Expose token, per-repo tokens, registry, & boot_id on server object for local verification tests
    server.cns_csrf_token = primary_ctx.csrf_token  # type: ignore[attr-defined]
    server.cns_repo_csrf_tokens = {rid: c.csrf_token for rid, c in repo_registry.items()}  # type: ignore[attr-defined]
    server.cns_repo_registry = repo_registry  # type: ignore[attr-defined]
    server.cns_boot_id = server_boot_id  # type: ignore[attr-defined]
    return server


def serve_site(
    repo_root: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    exclude_private: bool = False,
    writable: bool = False,
    repos: list[Path | str] | None = None,
    writable_repos: list[str] | set[str] | None = None,
    open_browser: bool = True,
    epic_mod: Any | None = None,
) -> None:
    """Start the localhost EOS site server until interrupted."""
    server = create_live_server(
        repo_root,
        host=host,
        port=port,
        config_path=config_path,
        extra_streams_path=extra_streams_path,
        exclude_private=exclude_private,
        writable=writable,
        repos=repos,
        writable_repos=writable_repos,
        epic_mod=epic_mod,
    )
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}/"
    registry = getattr(server, "cns_repo_registry", {})
    if len(registry) > 1:
        writable_ids = [rid for rid, ctx in registry.items() if ctx.writable]
        mode_lbl = f"Portfolio ({len(registry)} repos; writable={writable_ids or 'none'})"
    else:
        primary = next(iter(registry.values()), None)
        eff_write = bool(primary.writable) if primary is not None else bool(writable)
        mode_lbl = "WRITABLE control plane (claimed cards locked)" if eff_write else "read-only"
    print(f"SwarmCNS Dashboard ({mode_lbl}) serving {Path(repo_root).resolve()} at {url}")
    print("Press Ctrl+C to stop.")
    primary_prewarm = next(iter(registry.values()), None)
    if primary_prewarm is not None:
        def _prewarm_primary() -> None:
            try:
                primary_prewarm.get_snapshot_entry()
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).debug("Dashboard pre-warm skipped: %s", exc)

        threading.Thread(
            target=_prewarm_primary,
            name="cns-dashboard-prewarm",
            daemon=True,
        ).start()
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping SwarmCNS Dashboard server.")
    finally:
        server.server_close()
