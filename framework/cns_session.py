"""Universal ``cns session title`` IDE adapter and scope-expansion refresh runtime.

Pure Python 3.9+ stdlib plus sibling ``framework/`` modules — zero third-party
dependencies, zero hardcoded machine/home paths, zero external network calls.
All HTTP adapters are strictly loopback-pinned (``127.0.0.1`` / ``::1`` /
``localhost`` only, ``localhost`` pinned directly to ``127.0.0.1`` to block DNS
rebinding) with hard ``<= 2.0s`` timeouts, zero proxy usage, zero redirects, and
fail-closed SSRF validation.
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Mapping
import urllib.parse

try:
    import cns_board
    import cns_clients
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_board  # type: ignore[no-redef]
    from . import cns_clients  # type: ignore[no-redef]

DEFAULT_MAX_SESSION_TITLE_LEN: int = 120
MAX_LOOPBACK_TIMEOUT_SECONDS: float = 2.0
MAX_LOOPBACK_RESPONSE_BYTES: int = 65536
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})

OSC7501_PREFIX: str = "\x1b]7501;"
OSC7501_ST: str = "\x1b\\"
OSC7501_STATES: frozenset[str] = frozenset({"idle", "working", "done", "blocked", "error", "clear"})

# Terminal escape stripping aligned with framework/cns_top.py.
_OSC_RE = re.compile(r"\x1b\][^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c|$)")
_C1_OSC_RE = re.compile(r"\x9d[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c|$)")
_ESC_DCS_PM_APC_SOS_RE = re.compile(r"\x1b[PX^_][^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c|$)")
_C1_DCS_PM_APC_SOS_RE = re.compile(
    r"[\x90\x98\x9e\x9f][^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c|$)"
)
_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_C1_CSI_RE = re.compile(r"\x9b[0-?]*[ -/]*[@-~]")
_OTHER_ESC_RE = re.compile(r"\x1b(?:[ -/]+[@-~]|[@-Z\\-_]|.)?")

_WHITESPACE_CTRL_RE = re.compile(r"(?:\r\n|[\r\n\t])+")
_CONTROL_AND_C1_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_BIDI_AND_TAG_CHARS_RE = re.compile(
    r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]"
)
_MULTI_SPACE_RE = re.compile(r"\s{2,}")

_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_TERMINAL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SAFE_APP_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SAFE_PREFIX_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,23}$")
_RAW_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clamp_timeout(timeout_seconds: float | int | None) -> float:
    if timeout_seconds is None:
        return MAX_LOOPBACK_TIMEOUT_SECONDS
    try:
        val = float(timeout_seconds)
    except (TypeError, ValueError):
        return MAX_LOOPBACK_TIMEOUT_SECONDS
    if val != val:  # NaN
        return MAX_LOOPBACK_TIMEOUT_SECONDS
    return max(0.1, min(MAX_LOOPBACK_TIMEOUT_SECONDS, val))


def sanitize_session_title(
    title: str | None,
    *,
    max_len: int = DEFAULT_MAX_SESSION_TITLE_LEN,
) -> str:
    """Sanitize a session title for terminal OSC sequences, RPC payloads, and presence records.

    Strips ANSI/VT100/OSC/DCS/APC/PM/SOS escape sequences (including their payloads),
    C0/C1/DEL control characters (including ``\\x1b``, ``\\x07``, ``\\r``, ``\\n``),
    BiDi override controls, and Unicode tag characters. Collapses whitespace and bounds
    length cleanly to ``max_len``.
    """
    if title is None:
        return ""
    s = str(title)
    if not s:
        return ""

    s = _OSC_RE.sub("", s)
    s = _C1_OSC_RE.sub("", s)
    s = _ESC_DCS_PM_APC_SOS_RE.sub("", s)
    s = _C1_DCS_PM_APC_SOS_RE.sub("", s)
    s = _CSI_RE.sub("", s)
    s = _C1_CSI_RE.sub("", s)
    s = _OTHER_ESC_RE.sub("", s)

    s = _WHITESPACE_CTRL_RE.sub(" ", s)
    s = _CONTROL_AND_C1_RE.sub("", s)
    s = _BIDI_AND_TAG_CHARS_RE.sub("", s)
    s = _MULTI_SPACE_RE.sub(" ", s).strip()

    limit = int(max_len)
    if limit <= 0:
        return ""
    if len(s) > limit:
        if limit >= 4:
            s = s[: limit - 3].rstrip() + "..."
        else:
            s = s[:limit]
    return s


def _parse_loopback_endpoint(raw_url: str) -> tuple[str, str, str, int, str]:
    """Validate and decompose a strictly loopback ``http(s)`` URL.

    Returns ``(scheme, host_header_host, connect_ip, port, path)``.
    Raises ``ValueError`` (fail-closed) on any non-loopback host, non-http(s) scheme,
    userinfo, fragment, query string, control character, or invalid port.
    """
    if not isinstance(raw_url, str):
        raise ValueError("Loopback URL must be a string.")
    url = raw_url.strip()
    if not url:
        raise ValueError("Loopback URL must not be empty.")
    if _RAW_CTRL_RE.search(url) or any(ch.isspace() for ch in url):
        raise ValueError("Loopback URL must not contain whitespace or control characters.")

    parsed = urllib.parse.urlsplit(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme {parsed.scheme!r}; only http and https are allowed.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("Loopback URL must not contain embedded userinfo credentials.")
    if parsed.fragment:
        raise ValueError("Loopback URL must not contain a fragment.")
    if parsed.query:
        raise ValueError("Loopback URL must not contain a query string.")

    raw_host = parsed.hostname
    if not raw_host:
        raise ValueError("Loopback URL is missing a hostname.")
    host_norm = raw_host.lower()
    if host_norm not in LOOPBACK_HOSTS:
        raise ValueError(
            f"SSRF guard rejected non-loopback host {raw_host!r}; only 127.0.0.1, ::1, and localhost are allowed."
        )

    # Reject non-canonical IP literals that might sneak past naive checks.
    if host_norm == "localhost":
        connect_ip = "127.0.0.1"
        host_header_host = "localhost"
    else:
        try:
            ip_obj = ipaddress.ip_address(host_norm)
        except ValueError as exc:
            raise ValueError(f"Invalid loopback IP literal: {raw_host!r}") from exc
        if not ip_obj.is_loopback:
            raise ValueError(f"SSRF guard rejected non-loopback IP: {raw_host!r}")
        if ip_obj.version == 4 and str(ip_obj) == "127.0.0.1":
            connect_ip = "127.0.0.1"
            host_header_host = "127.0.0.1"
        elif ip_obj.version == 6 and ip_obj == ipaddress.IPv6Address("::1"):
            connect_ip = "::1"
            host_header_host = "[::1]"
        else:
            raise ValueError(f"SSRF guard rejected non-canonical loopback address: {raw_host!r}")

    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid port in loopback URL: {raw_url!r}") from exc

    if explicit_port is None:
        port = 443 if scheme == "https" else 80
    elif 1 <= explicit_port <= 65535:
        port = explicit_port
    else:
        raise ValueError(f"Loopback URL port out of range: {explicit_port}")

    path = parsed.path or ""
    if ".." in path.split("/"):
        raise ValueError("Loopback URL path must not contain traversal segments.")
    return scheme, host_header_host, connect_ip, port, path.rstrip("/")


def _validate_loopback_url(raw_url: str) -> str:
    """Validate that ``raw_url`` targets ONLY ``127.0.0.1``, ``::1``, or ``localhost`` over http(s).

    Fails closed by raising ``ValueError`` on any remote host, non-http(s) scheme,
    embedded credentials, or malformed URL.
    """
    scheme, host_header_host, _connect_ip, port, path = _parse_loopback_endpoint(raw_url)
    default_port = 443 if scheme == "https" else 80
    netloc = host_header_host if port == default_port else f"{host_header_host}:{port}"
    return f"{scheme}://{netloc}{path}"


def _redact_error_text(text: str, secrets: tuple[str, ...] = ()) -> str:
    out = sanitize_session_title(text, max_len=200)
    for sec in secrets:
        if sec and len(sec) >= 4:
            out = out.replace(sec, "[REDACTED]")
    return out


def _loopback_http_json(
    method: str,
    url: str,
    payload: Mapping[str, Any],
    *,
    headers: Mapping[str, str] | None = None,
    timeout_seconds: float = MAX_LOOPBACK_TIMEOUT_SECONDS,
    secret_values: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Send a loopback-only JSON request via ``http.client`` (zero proxies, zero redirects)."""
    clean_method = str(method or "").strip().upper()
    if clean_method not in ("POST", "PATCH", "PUT"):
        raise ValueError(f"Unsupported loopback HTTP method: {method!r}")

    scheme, host_header_host, connect_ip, port, path = _parse_loopback_endpoint(url)
    req_path = path or "/"
    eff_timeout = _clamp_timeout(timeout_seconds)
    body = json.dumps(dict(payload)).encode("utf-8")

    default_port = 443 if scheme == "https" else 80
    host_hdr = host_header_host if port == default_port else f"{host_header_host}:{port}"
    req_headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Host": host_hdr,
    }
    if headers:
        for k, v in headers.items():
            clean_k = str(k).strip()
            clean_v = str(v)
            if not clean_k or _RAW_CTRL_RE.search(clean_k) or _RAW_CTRL_RE.search(clean_v):
                raise ValueError("Invalid control character in HTTP header.")
            req_headers[clean_k] = clean_v

    conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    conn: http.client.HTTPConnection | None = None
    try:
        conn = conn_cls(connect_ip, port=port, timeout=eff_timeout)
        conn.request(clean_method, req_path, body=body, headers=req_headers)
        resp = conn.getresponse()
        raw_body = resp.read(MAX_LOOPBACK_RESPONSE_BYTES + 1)
        if len(raw_body) > MAX_LOOPBACK_RESPONSE_BYTES:
            return {
                "ok": False,
                "http_status": int(resp.status),
                "error_code": "response_too_large",
                "error": "Loopback RPC response exceeded size cap.",
                "data": None,
            }
        data: Any = None
        if raw_body:
            try:
                data = json.loads(raw_body.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                data = None
        status_int = int(resp.status)
        ok = 200 <= status_int < 300
        return {
            "ok": ok,
            "http_status": status_int,
            "error_code": "" if ok else f"http_{status_int}",
            "error": "" if ok else f"Loopback RPC returned HTTP {status_int}.",
            "data": data,
        }
    except (OSError, http.client.HTTPException, TimeoutError) as exc:
        return {
            "ok": False,
            "http_status": None,
            "error_code": "transport_error",
            "error": _redact_error_text(str(exc), secrets=secret_values),
            "data": None,
        }
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def format_osc_title_sequence(title: str | None, *, osc_code: int = 2) -> str:
    """Build a strictly sanitized ``OSC 0`` or ``OSC 2`` terminal title escape sequence."""
    code = int(osc_code)
    if code not in (0, 2):
        raise ValueError(f"osc_code must be 0 or 2 (got {osc_code!r})")
    clean = sanitize_session_title(title)
    if not clean:
        return ""
    return f"\x1b]{code};{clean}\x07"


def format_osc7501_title_sequence(
    title: str | None,
    *,
    state: str = "working",
    app: str = "swarmcns",
) -> str:
    """Build a strictly sanitized Herdr ``OSC 7501`` program status sequence."""
    clean_state = str(state or "").strip().lower()
    if clean_state not in OSC7501_STATES:
        raise ValueError(f"Invalid OSC 7501 state {state!r}; expected one of {sorted(OSC7501_STATES)}")
    clean_app = str(app or "").strip()
    if not _SAFE_APP_TOKEN_RE.fullmatch(clean_app):
        raise ValueError(f"Invalid OSC 7501 app token: {app!r}")
    clean_title = sanitize_session_title(title)
    parts = [f"state={clean_state}", f"app={clean_app}"]
    if clean_title:
        encoded = base64.b64encode(clean_title.encode("utf-8")).decode("ascii")
        parts.append(f"title={encoded}")
    return f"{OSC7501_PREFIX}{':'.join(parts)}{OSC7501_ST}"


def _emit_escape_sequence(seq: str, *, stream: Any | None = None, require_tty: bool = True) -> bool:
    """Write a pre-sanitized OSC sequence when a suitable stream/TTY is available."""
    if not seq:
        return False
    target = sys.stdout if stream is None else stream
    if target is None:
        return False
    if require_tty:
        isatty = getattr(target, "isatty", None)
        if not callable(isatty):
            return False
        try:
            if not isatty():
                return False
        except (OSError, ValueError):
            return False
    try:
        target.write(seq)
        flush = getattr(target, "flush", None)
        if callable(flush):
            flush()
        return True
    except (OSError, ValueError):
        return False


def _is_cns_repo_root(path: Path) -> bool:
    """Return True iff ``path`` looks like a SwarmCNS-initialized repository (no symlinks)."""
    markers = (
        "cns",
        "eos",
        ".cns-board",
        ".eos-board",
        "specs/CNS_HOME.md",
        "specs/EOS_HOME.md",
    )
    for rel in markers:
        cand = path.joinpath(*Path(rel).parts)
        try:
            if not cand.is_symlink() and cand.exists():
                return True
        except OSError:
            continue
    return False


def _resolve_repo_prefix(repo_root: Path | None, explicit_prefix: str | None) -> str:
    if explicit_prefix is not None:
        cleaned = sanitize_session_title(explicit_prefix, max_len=24)
        if cleaned and _SAFE_PREFIX_RE.fullmatch(cleaned):
            return cleaned
        return cleaned
    if repo_root is None:
        return ""
    try:
        eff_root = cns_board.resolve_primary_repo_root(repo_root)
    except Exception:  # noqa: BLE001
        eff_root = repo_root
    try:
        import cns_config  # noqa: PLC0415
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_config  # type: ignore[no-redef]  # noqa: PLC0415
    try:
        cfg = cns_config.load_repo_config(repo_root=eff_root)
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(cfg, dict):
        return ""
    sess_cfg = cfg.get("session")
    raw_prefix = ""
    if isinstance(sess_cfg, dict):
        raw_prefix = str(sess_cfg.get("title_prefix") or "").strip()
    if not raw_prefix:
        raw_prefix = str(cfg.get("title_prefix") or "").strip()
    return sanitize_session_title(raw_prefix, max_len=24) if raw_prefix else ""


def apply_title_prefix(
    title: str,
    *,
    repo_root: Path | str | None = None,
    repo_prefix: str | None = None,
    no_prefix: bool = False,
    max_len: int = DEFAULT_MAX_SESSION_TITLE_LEN,
) -> str:
    """Apply an optional repo prefix (unless ``no_prefix=True`` or already prefixed) and sanitize."""
    clean_title = sanitize_session_title(title, max_len=max_len)
    if no_prefix or not clean_title:
        return clean_title
    eff_root = Path(repo_root).expanduser() if repo_root is not None else None
    prefix = _resolve_repo_prefix(eff_root, repo_prefix)
    if not prefix:
        return clean_title
    lower_t = clean_title.lower()
    lower_p = prefix.lower()
    if lower_t.startswith(f"{lower_p} - ") or lower_t.startswith(f"{lower_p}:"):
        return clean_title
    return sanitize_session_title(f"{prefix} - {clean_title}", max_len=max_len)


def _match_existing_presence_key(
    sessions: dict[str, dict[str, Any]],
    *,
    clean_agent: str,
    eff_host: str,
    eff_sid: str,
) -> str | None:
    """Find the matching presence record key without collapsing distinct non-empty session IDs."""
    key = cns_board._session_key(clean_agent, eff_host, eff_sid or None)
    existing = sessions.get(key)
    if existing is not None:
        ex_sid = str(existing.get("session_id") or "").strip()
        if not eff_sid or not ex_sid or ex_sid == eff_sid:
            return key
    for k, rec in sessions.items():
        if not isinstance(rec, dict):
            continue
        rec_sid = str(rec.get("session_id") or "").strip()
        sid_matches = (rec_sid == "") if not eff_sid else (rec_sid == eff_sid or not rec_sid)
        if rec.get("agent") == clean_agent and rec.get("host") == eff_host and sid_matches:
            return k
    return None


def _read_existing_session_title(
    repo_root: Path | str | None,
    *,
    agent: str | None = None,
    session_id: str | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Read the current ``session_title`` from ``.cns-board/presence.json`` if available."""
    if repo_root is None:
        return ""
    try:
        raw_root = Path(repo_root).expanduser()
        if raw_root.is_symlink() or not raw_root.is_dir():
            return ""
        primary = cns_board.resolve_primary_repo_root(raw_root)
    except (OSError, ValueError):
        return ""
    if not _is_cns_repo_root(primary):
        return ""
    bdir = cns_board.board_dir(primary)
    if not cns_board._presence_path(bdir).is_file():
        return ""
    sessions = cns_board._load_presence_unlocked(bdir)
    if not sessions:
        return ""
    src_env = os.environ if env is None else env
    clean_agent = str(agent or src_env.get("CNS_AGENT") or "owner").strip() or "owner"
    eff_sid = str(session_id if session_id is not None else cns_board._detect_env_session_id()).strip()
    eff_host = cns_board._current_host()
    k = _match_existing_presence_key(
        sessions,
        clean_agent=clean_agent,
        eff_host=eff_host,
        eff_sid=eff_sid,
    )
    if k is None:
        return ""
    return sanitize_session_title(sessions[k].get("session_title") or "")


def _update_presence_session_title(
    repo_root: Path | str | None,
    *,
    title: str,
    client_id: str,
    agent: str | None = None,
    session_id: str | None = None,
    scope_expand: bool = False,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Update ``session_title`` in ``.cns-board/presence.json`` atomically under ``board_lock``."""
    if repo_root is None:
        return {"updated": False, "path": None, "key": None, "reason": "no_repo_root"}
    try:
        raw_root = Path(repo_root).expanduser()
        if raw_root.is_symlink() or not raw_root.is_dir():
            return {"updated": False, "path": None, "key": None, "reason": "repo_root_missing"}
        primary = cns_board.resolve_primary_repo_root(raw_root)
    except (OSError, ValueError) as exc:
        return {"updated": False, "path": None, "key": None, "reason": f"invalid_repo_root: {exc}"}

    if not _is_cns_repo_root(primary):
        return {"updated": False, "path": None, "key": None, "reason": "not_a_cns_repo"}

    src_env = os.environ if env is None else env
    clean_agent = str(agent or src_env.get("CNS_AGENT") or "owner").strip() or "owner"
    eff_sid = str(
        session_id if session_id is not None else cns_board._detect_env_session_id()
    ).strip()
    eff_host = cns_board._current_host()
    now_str = _utc_iso()

    with cns_board.board_lock(primary) as bdir:
        sessions = cns_board._load_presence_unlocked(bdir)
        matched_key = _match_existing_presence_key(
            sessions,
            clean_agent=clean_agent,
            eff_host=eff_host,
            eff_sid=eff_sid,
        )
        if matched_key is not None:
            key = matched_key
            rec = dict(sessions[key])
        else:
            key = cns_board._session_key(clean_agent, eff_host, eff_sid or None)
            if key in sessions:
                # Never overwrite a distinct session record sharing the key prefix.
                if eff_sid:
                    import hashlib  # noqa: PLC0415

                    suffix = hashlib.sha256(eff_sid.encode("utf-8")).hexdigest()[:6]
                    key = f"{key}-{suffix}"
                else:
                    key = f"{key}:nosid"
            rec = {
                "key": key,
                "agent": clean_agent,
                "role": "standalone",
                "tool": client_id or None,
                "user": "",
                "host": eff_host,
                "session_id": eff_sid or None,
                "epic": None,
                "card": None,
                "last_card": None,
                "owns_paths": [],
                "status": "active",
                "started_at": now_str,
            }

        rec["session_title"] = title
        rec["session_title_client"] = client_id or "auto"
        rec["session_title_updated_at"] = now_str
        if scope_expand:
            rec["session_title_scope_expanded"] = True
        if not rec.get("tool") and client_id and client_id != "unknown":
            rec["tool"] = client_id
        if eff_sid and not rec.get("session_id"):
            rec["session_id"] = eff_sid
        rec["last_seen"] = now_str
        sessions[key] = rec
        cns_board._save_presence_unlocked(bdir, sessions)
        pres_path = cns_board._presence_path(bdir)

    return {"updated": True, "path": str(pres_path), "key": key, "reason": "ok"}


# ---------------------------------------------------------------------------
# Client-Specific Adapters
# ---------------------------------------------------------------------------


def _apply_antigravity_title(
    title: str,
    *,
    env: Mapping[str, str],
    session_id: str | None,
    timeout_seconds: float,
) -> dict[str, Any]:
    raw_addr = str(
        env.get("ANTIGRAVITY_LS_ADDRESS") or env.get("ANTIGRAVITY_SERVER_URL") or ""
    ).strip()
    raw_csrf = str(env.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    raw_cid = str(session_id or env.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()

    if not raw_addr or not raw_csrf or not raw_cid:
        return {
            "ok": True,
            "applied": False,
            "transport": "loopback_rpc",
            "status": "unavailable",
            "reason": "antigravity_env_unavailable",
            "error": "",
        }

    candidate_url = raw_addr if "://" in raw_addr else f"http://{raw_addr}"
    try:
        safe_base = _validate_loopback_url(candidate_url)
    except ValueError as exc:
        return {
            "ok": False,
            "applied": False,
            "transport": "loopback_rpc",
            "status": "rejected",
            "reason": "non_loopback_rejected",
            "error": str(exc),
        }

    endpoint = f"{safe_base}/product.v1.ConversationService/UpdateConversation"
    res = _loopback_http_json(
        "POST",
        endpoint,
        {"conversationId": raw_cid, "title": title},
        headers={
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": raw_csrf,
        },
        timeout_seconds=timeout_seconds,
        secret_values=(raw_csrf,),
    )
    if res["ok"]:
        return {
            "ok": True,
            "applied": True,
            "transport": "loopback_rpc",
            "status": "applied",
            "reason": "ok",
            "http_status": res["http_status"],
            "endpoint": endpoint,
            "error": "",
        }
    return {
        "ok": True,
        "applied": False,
        "transport": "loopback_rpc",
        "status": "fallback_presence",
        "reason": res["error_code"] or "rpc_failed",
        "http_status": res["http_status"],
        "endpoint": endpoint,
        "error": res["error"],
    }


def _apply_herdr_title(
    title: str,
    *,
    env: Mapping[str, str],
    emit_osc: bool,
    stream: Any | None,
    timeout_seconds: float,
) -> dict[str, Any]:
    hc_bin = shutil.which("hc")
    term_id = str(env.get("HC_TERMINAL_ID") or env.get("HERDR_TERMINAL_ID") or "").strip()
    hc_applied = False
    hc_reason = "hc_unavailable"
    hc_error = ""

    if hc_bin and term_id:
        if not _SAFE_TERMINAL_ID_RE.fullmatch(term_id):
            hc_reason = "invalid_terminal_id"
            hc_error = "Rejected unsafe HC terminal identifier."
        else:
            try:
                proc = subprocess.run(
                    [hc_bin, "label", term_id, f"cns.title={title}"],
                    shell=False,
                    capture_output=True,
                    text=True,
                    timeout=_clamp_timeout(timeout_seconds),
                    check=False,
                )
                if proc.returncode == 0:
                    hc_applied = True
                    hc_reason = "ok"
                else:
                    hc_reason = f"hc_exit_{proc.returncode}"
                    hc_error = sanitize_session_title(proc.stderr or proc.stdout, max_len=200)
            except (OSError, subprocess.TimeoutExpired) as exc:
                hc_reason = "hc_exec_error"
                hc_error = sanitize_session_title(str(exc), max_len=200)
    elif hc_bin and not term_id:
        hc_reason = "hc_terminal_id_missing"

    osc_seq = format_osc7501_title_sequence(title, state="working", app="swarmcns") if emit_osc else ""
    osc_emitted = _emit_escape_sequence(osc_seq, stream=stream, require_tty=True) if emit_osc else False
    applied = hc_applied or osc_emitted
    if applied:
        status = "applied"
        reason = "hc_and_osc7501" if (hc_applied and osc_emitted) else ("hc_label" if hc_applied else "osc7501")
    else:
        status = "fallback_presence"
        reason = hc_reason
    return {
        "ok": True,
        "applied": applied,
        "transport": "herdr_hc_osc",
        "status": status,
        "reason": reason,
        "hc_applied": hc_applied,
        "osc_emitted": osc_emitted,
        "osc_sequence": osc_seq if emit_osc else "",
        "error": hc_error,
    }


def _apply_opencode_title(
    title: str,
    *,
    env: Mapping[str, str],
    session_id: str | None,
    timeout_seconds: float,
) -> dict[str, Any]:
    raw_url = str(env.get("OPENCODE_SERVER_URL") or "").strip()
    raw_sid = str(session_id or env.get("OPENCODE_SESSION_ID") or "").strip()
    if not raw_url or not raw_sid:
        return {
            "ok": True,
            "applied": False,
            "transport": "loopback_rpc",
            "status": "unavailable",
            "reason": "opencode_env_unavailable",
            "error": "",
        }

    try:
        safe_base = _validate_loopback_url(raw_url)
    except ValueError as exc:
        return {
            "ok": False,
            "applied": False,
            "transport": "loopback_rpc",
            "status": "rejected",
            "reason": "non_loopback_rejected",
            "error": str(exc),
        }

    if not _SAFE_SESSION_ID_RE.fullmatch(raw_sid):
        return {
            "ok": False,
            "applied": False,
            "transport": "loopback_rpc",
            "status": "rejected",
            "reason": "invalid_session_id",
            "error": f"Rejected unsafe OpenCode session ID: {sanitize_session_title(raw_sid, max_len=40)!r}",
        }

    endpoint = f"{safe_base}/session/{urllib.parse.quote(raw_sid, safe='')}"
    res = _loopback_http_json(
        "PATCH",
        endpoint,
        {"title": title},
        timeout_seconds=timeout_seconds,
    )
    if res["ok"]:
        return {
            "ok": True,
            "applied": True,
            "transport": "loopback_rpc",
            "status": "applied",
            "reason": "ok",
            "http_status": res["http_status"],
            "endpoint": endpoint,
            "error": "",
        }
    return {
        "ok": True,
        "applied": False,
        "transport": "loopback_rpc",
        "status": "fallback_presence",
        "reason": res["error_code"] or "rpc_failed",
        "http_status": res["http_status"],
        "endpoint": endpoint,
        "error": res["error"],
    }


def _apply_osc_terminal_title(
    title: str,
    *,
    client_id: str,
    emit_osc: bool,
    osc_code: int,
    stream: Any | None,
) -> dict[str, Any]:
    osc_seq = format_osc_title_sequence(title, osc_code=osc_code) if emit_osc else ""
    osc_emitted = _emit_escape_sequence(osc_seq, stream=stream, require_tty=True) if emit_osc else False
    return {
        "ok": True,
        "applied": osc_emitted,
        "transport": "osc_terminal",
        "status": "applied" if osc_emitted else "fallback_presence",
        "reason": f"osc_{osc_code}" if osc_emitted else ("osc_disabled" if not emit_osc else "no_tty"),
        "client_id": client_id,
        "osc_emitted": osc_emitted,
        "osc_sequence": osc_seq if emit_osc else "",
        "error": "",
    }


def _apply_noop_presence_title(client_id: str) -> dict[str, Any]:
    return {
        "ok": True,
        "applied": False,
        "transport": "noop_presence",
        "status": "presence_only",
        "reason": "client_chat_rename_unsupported",
        "client_id": client_id,
        "error": "",
    }


# ---------------------------------------------------------------------------
# Public API & CLI Entrypoint
# ---------------------------------------------------------------------------


def set_session_title(
    title: str,
    *,
    repo_root: Path | str | None = None,
    client: str = "auto",
    scope_expand: bool = False,
    no_prefix: bool = False,
    agent: str | None = None,
    session_id: str | None = None,
    emit_osc: bool = True,
    osc_code: int = 2,
    env: Mapping[str, str] | None = None,
    stream: Any | None = None,
    timeout_seconds: float = MAX_LOOPBACK_TIMEOUT_SECONDS,
    repo_prefix: str | None = None,
) -> dict[str, Any]:
    """Sanitize and apply a live session title across the target client and ``presence.json``."""
    src_env = os.environ if env is None else env
    raw_client = str(client or "auto").strip().lower()

    if raw_client == "auto":
        resolved_client = cns_clients.detect_active_session_client(src_env) or "auto"
    else:
        norm = cns_clients.normalize_title_client_id(raw_client)
        if norm not in cns_clients.CLIENT_TITLE_CAPABILITIES_BY_ID:
            raise ValueError(
                f"Unsupported session-title client {client!r}; expected 'auto' or one of "
                f"{', '.join(cns_clients.VALID_TITLE_CLIENTS)}."
            )
        resolved_client = norm

    final_title = apply_title_prefix(
        title,
        repo_root=repo_root,
        repo_prefix=repo_prefix,
        no_prefix=no_prefix,
    )
    if not final_title:
        raise ValueError("Session title must not be empty after sanitization.")

    eff_timeout = _clamp_timeout(timeout_seconds)

    if resolved_client == "antigravity":
        adapter = _apply_antigravity_title(
            final_title,
            env=src_env,
            session_id=session_id,
            timeout_seconds=eff_timeout,
        )
    elif resolved_client == "herdr":
        adapter = _apply_herdr_title(
            final_title,
            env=src_env,
            emit_osc=emit_osc,
            stream=stream,
            timeout_seconds=eff_timeout,
        )
    elif resolved_client == "opencode":
        adapter = _apply_opencode_title(
            final_title,
            env=src_env,
            session_id=session_id,
            timeout_seconds=eff_timeout,
        )
    elif resolved_client in ("claude", "codex", "gemini-cli", "hermes"):
        adapter = _apply_osc_terminal_title(
            final_title,
            client_id=resolved_client,
            emit_osc=emit_osc,
            osc_code=osc_code,
            stream=stream,
        )
    elif resolved_client in ("cursor", "windsurf", "zed", "cline", "roo", "vscode"):
        adapter = _apply_noop_presence_title(resolved_client)
    else:
        adapter = _apply_osc_terminal_title(
            final_title,
            client_id="auto",
            emit_osc=emit_osc,
            osc_code=osc_code,
            stream=stream,
        )

    env_ro = (
        str(src_env.get("CNS_READ_ONLY", "")).strip() == "1"
        or str(src_env.get("CNS_FORCED_READONLY", "")).strip() == "1"
    )
    if adapter.get("ok") is False or env_ro:
        presence_res = {
            "updated": False,
            "reason": "adapter_failed" if adapter.get("ok") is False else "read_only_env",
        }
    else:
        presence_res = _update_presence_session_title(
            repo_root,
            title=final_title,
            client_id=resolved_client,
            agent=agent,
            session_id=session_id,
            scope_expand=scope_expand,
            env=src_env,
        )

    overall_ok = bool(adapter.get("ok", True))
    return {
        "ok": overall_ok,
        "title": final_title,
        "client_requested": raw_client,
        "client": resolved_client,
        "scope_expand": bool(scope_expand),
        "no_prefix": bool(no_prefix),
        "adapter_applied": bool(adapter.get("applied", False)),
        "adapter": adapter,
        "presence_updated": bool(presence_res.get("updated", False)),
        "presence": presence_res,
    }


def refresh_session_title_on_scope_expand(
    new_scope: str,
    *,
    base_title: str | None = None,
    repo_root: Path | str | None = None,
    client: str = "auto",
    no_prefix: bool = False,
    agent: str | None = None,
    session_id: str | None = None,
    emit_osc: bool = True,
    osc_code: int = 2,
    env: Mapping[str, str] | None = None,
    stream: Any | None = None,
    timeout_seconds: float = MAX_LOOPBACK_TIMEOUT_SECONDS,
    repo_prefix: str | None = None,
) -> dict[str, Any]:
    """Refresh the live session title when a session's scope expands (e.g., ``EXECUTE_HERE``)."""
    clean_scope = sanitize_session_title(new_scope, max_len=DEFAULT_MAX_SESSION_TITLE_LEN)
    if not clean_scope:
        raise ValueError("new_scope must not be empty after sanitization.")

    if base_title is not None:
        prev_title = sanitize_session_title(base_title, max_len=DEFAULT_MAX_SESSION_TITLE_LEN)
    else:
        prev_title = _read_existing_session_title(
            repo_root,
            agent=agent,
            session_id=session_id,
            env=env,
        )

    if not prev_title:
        combined = clean_scope
    elif clean_scope.lower() in prev_title.lower():
        combined = prev_title
    else:
        combined = sanitize_session_title(
            f"{prev_title} + {clean_scope}",
            max_len=DEFAULT_MAX_SESSION_TITLE_LEN,
        )

    res = set_session_title(
        combined,
        repo_root=repo_root,
        client=client,
        scope_expand=True,
        no_prefix=no_prefix,
        agent=agent,
        session_id=session_id,
        emit_osc=emit_osc,
        osc_code=osc_code,
        env=env,
        stream=stream,
        timeout_seconds=timeout_seconds,
        repo_prefix=repo_prefix,
    )
    res["previous_title"] = prev_title or None
    res["scope_added"] = clean_scope
    res["changed"] = res["title"] != prev_title
    return res


def cmd_session_title(args: argparse.Namespace) -> int:
    """CLI handler for ``cns session title``."""
    raw_title = str(getattr(args, "title", "") or "")
    repo_root = getattr(args, "repo", None)
    if repo_root is None:
        repo_root = Path.cwd()
    client = str(getattr(args, "client", "auto") or "auto")
    scope_expand = bool(getattr(args, "scope_expand", False))
    no_prefix = bool(getattr(args, "no_prefix", False))
    agent = getattr(args, "agent", None)
    session_id = getattr(args, "session_id", None)
    emit_osc = not bool(getattr(args, "no_osc", False))
    repo_prefix = getattr(args, "prefix", None)
    as_json = bool(getattr(args, "json", False))

    try:
        if scope_expand:
            res = refresh_session_title_on_scope_expand(
                raw_title,
                base_title=getattr(args, "base_title", None),
                repo_root=repo_root,
                client=client,
                no_prefix=no_prefix,
                agent=agent,
                session_id=session_id,
                emit_osc=emit_osc,
                repo_prefix=repo_prefix,
            )
        else:
            res = set_session_title(
                raw_title,
                repo_root=repo_root,
                client=client,
                scope_expand=False,
                no_prefix=no_prefix,
                agent=agent,
                session_id=session_id,
                emit_osc=emit_osc,
                repo_prefix=repo_prefix,
            )
    except ValueError as exc:
        err_payload = {"ok": False, "error": str(exc)}
        if as_json:
            print(json.dumps(err_payload, indent=2))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2

    if as_json:
        print(json.dumps(res, indent=2))
    else:
        adapter_status = res["adapter"].get("status", "unknown")
        pres_label = "updated" if res["presence_updated"] else res["presence"].get("reason", "skipped")
        print(
            f'session title: "{res["title"]}" '
            f"[client={res['client']}, adapter={adapter_status}, presence={pres_label}]"
        )
    return 0 if res["ok"] else 2


__all__ = [
    "DEFAULT_MAX_SESSION_TITLE_LEN",
    "LOOPBACK_HOSTS",
    "MAX_LOOPBACK_RESPONSE_BYTES",
    "MAX_LOOPBACK_TIMEOUT_SECONDS",
    "OSC7501_STATES",
    "_validate_loopback_url",
    "apply_title_prefix",
    "cmd_session_title",
    "format_osc7501_title_sequence",
    "format_osc_title_sequence",
    "refresh_session_title_on_scope_expand",
    "sanitize_session_title",
    "set_session_title",
]
