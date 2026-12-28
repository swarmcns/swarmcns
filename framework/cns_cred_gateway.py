"""Loopback Credential-Isolated Tool & OpenAPI Gateway for SwarmCNS.

Pure Python 3.9+ standard library module with zero new dependencies and zero raw
file IO debt (all vault and audit persistence flows through ``cns_storage`` /
``cns_storage_git.GitPlainStore``).

Security & governance invariants:
1. Pure finite-domain gate evaluator (``evaluate_credential_gateway_gate``)
   mirroring ``formal/lean/CnsFormal/CredentialGatewayGateMatrix.lean`` (#104):
   - Hard-refuses non-loopback bind addresses (only ``127.0.0.1`` and ``::1``).
   - Enforces frozen SSRF host allowlist (blocks private, link-local, metadata,
     scoped IPv6, and unallowlisted hosts) and safe URL schemes.
   - Re-validates every HTTP redirect hop against the frozen SSRF allowlist.
   - Evaluates ``cns/action_policy.yaml`` + single-use approval tokens BEFORE
     resolving or injecting credentials.
   - Resolves credentials strictly from ``0o600`` ``.cns-local/vault/`` or
     trusted ``swarmcns.plugins`` ``register_credential_custody_hooks``
     providers outside worker ``--network=none`` sandboxes.
   - Gates plugin-custodied credential injection through
     ``cns_action_policy.authorize_plugin_action``.
   - Scrubs all reflected raw, URL-encoded, and base64-encoded token values
     from upstream responses, headers, error strings, and audit receipts so
     zero raw secrets ever enter worker environments, stdout, or responses.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
from datetime import datetime, timezone
import hashlib
import hmac
import http.server
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import Any, Callable, Iterable, Iterator, Mapping
import urllib.parse

try:
    from _atomic import acquire_pidlock  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import acquire_pidlock  # type: ignore[no-redef]

try:
    import cns_action_policy  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_action_policy  # type: ignore[no-redef]

try:
    import cns_config  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_config  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        cns_config = None  # type: ignore[assignment]

_cns_extensions_cache: Any = False


def _get_cns_extensions() -> Any:
    """Lazily import ``cns_extensions`` so CLI startup stays zero-extension."""
    global _cns_extensions_cache
    if _cns_extensions_cache is not False:
        return _cns_extensions_cache
    try:
        import cns_extensions as _ext_mod  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover - package-relative fallback
        try:
            from . import cns_extensions as _ext_mod  # type: ignore[no-redef]
        except ImportError:  # pragma: no cover
            _ext_mod = None  # type: ignore[assignment]
    _cns_extensions_cache = _ext_mod
    return _ext_mod

try:
    import cns_llm_router  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_llm_router  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        cns_llm_router = None  # type: ignore[assignment]

try:
    import cns_privacy  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_privacy  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        cns_privacy = None  # type: ignore[assignment]

try:
    import cns_remote_transport  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_remote_transport  # type: ignore[no-redef]

try:
    import cns_secret_patterns  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_secret_patterns  # type: ignore[no-redef]

try:
    import cns_storage  # type: ignore[import-not-found]
    import cns_storage_git  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage  # type: ignore[no-redef]
    from . import cns_storage_git  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Constants & Exceptions
# ---------------------------------------------------------------------------

CRED_GATEWAY_VERDICTS: tuple[str, ...] = (
    "deny_non_loopback_bind",
    "deny_ssrf_host",
    "deny_unsafe_scheme",
    "deny_unsafe_redirect",
    "deny_action_policy",
    "deny_approval_required",
    "deny_credential_custody",
    "deny_unscrubbed_response",
    "allow_inject_and_forward",
)

_LOGGER = logging.getLogger(__name__)

LOOPBACK_BIND_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1"})
LOOPBACK_CLIENT_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
DEFAULT_GATEWAY_HOST: str = "127.0.0.1"
DEFAULT_GATEWAY_PORT_FALLBACK: int = 8787
DEFAULT_GATEWAY_PORT: int = DEFAULT_GATEWAY_PORT_FALLBACK
GATEWAY_URL_ENV: str = "CNS_CRED_GATEWAY_URL"
GATEWAY_SESSION_TOKEN_HEADER: str = "X-CNS-Gateway-Session"

VAULT_DIRNAME: str = "vault"
AUDIT_FILENAME: str = "cred_gateway_audit.jsonl"
AUDIT_LOCK_FILENAME: str = ".cred_gateway_audit.lock"
_AUDIT_LOCK_TIMEOUT_SECONDS: float = 10.0
_AUDIT_LOCK_RETRY_SECONDS: float = 0.02
_AUDIT_CAS_MAX_RETRIES: int = 8
_AUDIT_PROCESS_LOCK = threading.RLock()
MAX_AUDIT_ENTRIES: int = 500
MAX_REDIRECTS: int = 3
MAX_PROXY_REQUEST_BYTES: int = 1024 * 1024  # 1 MiB
DEFAULT_MAX_RESPONSE_BYTES_FALLBACK: int = 256 * 1024  # 256 KiB
DEFAULT_MAX_RESPONSE_BYTES: int = DEFAULT_MAX_RESPONSE_BYTES_FALLBACK
DEFAULT_TIMEOUT_SECONDS_FALLBACK: float = 15.0
DEFAULT_TIMEOUT_SECONDS: float = DEFAULT_TIMEOUT_SECONDS_FALLBACK

_SUPPORTED_METHODS: frozenset[str] = frozenset(
    {"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"}
)
_REDIRECT_STATUSES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
_AUTH_SCHEMES: frozenset[str] = frozenset({"none", "bearer", "api_key", "header", "basic"})
_SAFE_CRED_REF_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,63}$")
_SENSITIVE_RESPONSE_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "x-auth-token",
        "x-access-token",
        "www-authenticate",
        "proxy-authenticate",
        "set-cookie",
        "cookie",
    }
)
_SENSITIVE_ENV_SUFFIXES: tuple[str, ...] = (
    "_TOKEN",
    "_SECRET",
    "_API_KEY",
    "_APIKEY",
    "_PASSWORD",
    "_PASSWD",
    "_PRIVATE_KEY",
    "_ACCESS_KEY",
    "_CLIENT_SECRET",
    "_AUTH_KEY",
    "_CREDENTIALS",
)
_SENSITIVE_ENV_EXACT: frozenset[str] = frozenset(
    {
        "AUTHORIZATION",
        "BEARER_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    }
)


class CredentialGatewayError(RuntimeError):
    """Base error for SwarmCNS loopback credential gateway failures."""

    def __init__(self, message: str, *, verdict: str = "deny_action_policy") -> None:
        super().__init__(message)
        self.verdict = str(verdict)


class CredentialGatewayBindError(CredentialGatewayError, ValueError):
    """Raised when attempting to bind or connect to a non-loopback address."""

    def __init__(self, message: str) -> None:
        super().__init__(message, verdict="deny_non_loopback_bind")


class CredentialGatewaySecurityError(CredentialGatewayError, ValueError):
    """Raised on SSRF host, unsafe scheme, redirect, or header override violations."""


class CredentialGatewayPolicyError(CredentialGatewayError, PermissionError):
    """Raised when action policy denies a proxied credentialed call."""


class CredentialGatewayApprovalRequiredError(CredentialGatewayPolicyError):
    """Raised when action policy requires a single-use human approval token."""

    def __init__(
        self,
        message: str,
        *,
        request_id: str = "",
        args_sha256: str = "",
        approval_verdict: str | None = None,
    ) -> None:
        super().__init__(message, verdict="deny_approval_required")
        self.request_id = str(request_id)
        self.args_sha256 = str(args_sha256)
        self.approval_verdict = approval_verdict


class CredentialGatewayCustodyError(CredentialGatewayError):
    """Raised on vault permission/symlink violations or missing custody credentials."""

    def __init__(self, message: str) -> None:
        super().__init__(message, verdict="deny_credential_custody")


# ---------------------------------------------------------------------------
# 1. Pure Finite-Domain Gate Evaluator (Lean 4 #104 Parity)
# ---------------------------------------------------------------------------


def evaluate_credential_gateway_gate(
    bind_is_loopback: bool,
    host_allowlisted: bool,
    scheme_safe: bool,
    redirect_safe: bool,
    policy_allowed: bool,
    approval_valid: bool,
    credential_in_custody: bool,
    response_scrubbed: bool,
) -> str:
    """Pure 256-state (2^8) decision function for the Loopback Credential Gateway.

    Mirrors ``formal/lean/CnsFormal/CredentialGatewayGateMatrix.lean`` (#104) exactly.

    Returns ``"allow_inject_and_forward"`` iff ALL 8 security invariants hold.
    """
    if not bool(bind_is_loopback):
        return "deny_non_loopback_bind"
    if not bool(host_allowlisted):
        return "deny_ssrf_host"
    if not bool(scheme_safe):
        return "deny_unsafe_scheme"
    if not bool(redirect_safe):
        return "deny_unsafe_redirect"
    if not bool(policy_allowed):
        return "deny_action_policy"
    if not bool(approval_valid):
        return "deny_approval_required"
    if not bool(credential_in_custody):
        return "deny_credential_custody"
    if not bool(response_scrubbed):
        return "deny_unscrubbed_response"
    return "allow_inject_and_forward"


# ---------------------------------------------------------------------------
# 2. Loopback Bind & Frozen SSRF URL/Redirect Validators
# ---------------------------------------------------------------------------


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _utc_iso() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_loopback_bind_host(host: str) -> bool:
    """Return True strictly for literal loopback bind addresses ``127.0.0.1`` or ``::1``.

    Explicitly rejects ``0.0.0.0``, ``::``, empty strings, LAN/public IPs,
    scoped IPv6 literals, and DNS hostnames (including ``localhost`` to avoid
    ambiguous dual-stack / hosts-file remapping on bind).
    """
    raw_input = str(host or "")
    if not raw_input or _has_control_chars(raw_input) or "%" in raw_input:
        return False
    raw = raw_input.strip()
    if raw != raw_input:
        return False
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    if raw not in LOOPBACK_BIND_HOSTS:
        return False
    try:
        ip_obj = ipaddress.ip_address(raw)
    except ValueError:
        return False
    return bool(ip_obj.is_loopback and not ip_obj.is_unspecified)


def validate_loopback_bind_address(host: str, port: int = 0) -> tuple[str, int]:
    """Validate gateway listener address, hard-refusing non-loopback binds."""
    raw_input = str(host or "")
    if _has_control_chars(raw_input):
        raise CredentialGatewayBindError(
            f"Refusing gateway bind host with control characters {host!r}; only 127.0.0.1 and ::1 are permitted."
        )
    raw_host = raw_input.strip()
    if raw_host != raw_input:
        raise CredentialGatewayBindError(
            f"Refusing gateway bind host with surrounding whitespace {host!r}; only 127.0.0.1 and ::1 are permitted."
        )
    if raw_host.startswith("[") and raw_host.endswith("]"):
        raw_host = raw_host[1:-1]
    if not is_loopback_bind_host(raw_host):
        raise CredentialGatewayBindError(
            f"Refusing non-loopback gateway bind host {host!r}; only 127.0.0.1 and ::1 are permitted."
        )
    if isinstance(port, bool) or not isinstance(port, int) or port < 0 or port > 65535:
        raise CredentialGatewayBindError(f"Invalid gateway port {port!r}; expected integer 0..65535.")
    return (raw_host, port)


def validate_gateway_url(url: str) -> str:
    """Validate client-side ``gateway_url`` points strictly to loopback ``http://``."""
    raw = str(url or "").strip()
    if not raw or _has_control_chars(raw) or any(ch.isspace() for ch in raw):
        raise CredentialGatewayBindError(f"Invalid gateway_url {url!r}.")
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError as exc:
        raise CredentialGatewayBindError(f"Malformed gateway_url {url!r}: {exc}") from exc
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise CredentialGatewayBindError("gateway_url must not contain embedded credentials.")
    scheme = parsed.scheme.lower()
    if scheme != "http":
        raise CredentialGatewayBindError(
            f"Loopback gateway_url must use http:// (got {scheme or 'none'}://)."
        )
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if hostname not in LOOPBACK_CLIENT_HOSTS or "%" in hostname:
        raise CredentialGatewayBindError(
            f"Refusing non-loopback gateway_url host {hostname!r}; only 127.0.0.1, ::1, or localhost permitted."
        )
    try:
        _ = parsed.port
    except ValueError as exc:
        raise CredentialGatewayBindError(f"Invalid port in gateway_url {url!r}: {exc}") from exc
    return raw.rstrip("/")


def normalize_allowed_hosts(allowed_hosts: Iterable[str]) -> frozenset[str]:
    """Normalize and freeze a strict host allowlist, rejecting invalid/wildcards/IPs."""
    out: set[str] = set()
    for raw in allowed_hosts:
        clean = str(raw or "").strip().lower().rstrip(".")
        if not clean:
            continue
        if "*" in clean or "://" in clean or "/" in clean or "@" in clean or _has_control_chars(clean):
            raise CredentialGatewaySecurityError(
                f"Invalid allowlist host entry {raw!r}; wildcards and URLs are forbidden.",
                verdict="deny_ssrf_host",
            )
        if clean.startswith("[") and clean.endswith("]"):
            clean = clean[1:-1].strip()
        out.add(clean)
    return frozenset(out)


def validate_target_url(
    url: str,
    *,
    allowed_hosts: Iterable[str],
    allow_loopback_http: bool = False,
    resolve_dns: bool = False,
) -> tuple[str, bool, bool]:
    """Validate outbound URL against frozen SSRF allowlist and scheme policy.

    Returns ``(cleaned_url, host_allowlisted, scheme_safe)``.
    """
    if not isinstance(url, str) or not url.strip() or _has_control_chars(url) or any(ch.isspace() for ch in url.strip()):
        return ("", False, False)
    cleaned = url.strip()
    try:
        parsed = urllib.parse.urlsplit(cleaned)
    except ValueError:
        return ("", False, False)

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return (cleaned, False, False)
    try:
        _ = parsed.port
    except ValueError:
        return (cleaned, False, False)

    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return (cleaned, True, False)
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname or "%" in hostname:
        return (cleaned, False, False)

    allowed_set = {str(h).strip().lower().rstrip(".") for h in allowed_hosts if str(h or "").strip()}
    # Check direct IP / SSRF / metadata blocks BEFORE allowlist acceptance
    parsed_ip = cns_remote_transport._parse_ip_with_optional_scope(urllib.parse.unquote(hostname))
    if parsed_ip is not None:
        ip_obj, scope = parsed_ip
        if scope:
            return (cleaned, False, False)
        if ip_obj.is_loopback:
            if not allow_loopback_http:
                return (cleaned, False, False)
            host_allowlisted = hostname in allowed_set
            scheme_safe = scheme in ("http", "https")
            return (cleaned, host_allowlisted, scheme_safe)
        # Any non-loopback private/link-local/metadata/public raw IP literal is blocked
        if cns_remote_transport._is_blocked_ip(ip_obj) is not None:
            return (cleaned, False, False)
        return (cleaned, False, False)

    blocked_hosts = getattr(cns_remote_transport, "_BLOCKED_HOSTNAMES", frozenset())
    if hostname in blocked_hosts or hostname.endswith((".localhost", ".local", ".internal")):
        return (cleaned, False, False)

    if hostname in LOOPBACK_CLIENT_HOSTS:
        if not allow_loopback_http:
            return (cleaned, False, False)
        return (cleaned, hostname in allowed_set, scheme in ("http", "https"))

    host_allowlisted = hostname in allowed_set
    if scheme != "https":
        return (cleaned, host_allowlisted, False)

    try:
        cns_remote_transport.validate_outbound_url(
            cleaned,
            allowed_hosts=allowed_set if host_allowlisted else (hostname,),
            resolve_dns=resolve_dns,
        )
    except cns_remote_transport.RemoteTransportError:
        return (cleaned, False, False)

    return (cleaned, host_allowlisted, True)


def validate_redirect_url(
    redirect_location: str,
    *,
    base_url: str,
    allowed_hosts: Iterable[str],
    allow_loopback_http: bool = False,
    resolve_dns: bool = False,
) -> tuple[str, bool, bool]:
    """Resolve and strictly validate a redirect ``Location`` against frozen SSRF rules."""
    loc = str(redirect_location or "").strip()
    if not loc or _has_control_chars(loc):
        return ("", False, False)
    resolved = urllib.parse.urljoin(base_url, loc)
    cleaned, host_ok, scheme_ok = validate_target_url(
        resolved,
        allowed_hosts=allowed_hosts,
        allow_loopback_http=allow_loopback_http,
        resolve_dns=resolve_dns,
    )
    # Disallow scheme downgrade (https -> http) even for allowlisted hosts
    base_scheme = urllib.parse.urlsplit(base_url).scheme.lower()
    next_scheme = urllib.parse.urlsplit(cleaned).scheme.lower() if cleaned else ""
    if base_scheme == "https" and next_scheme != "https":
        return (cleaned, host_ok, False)
    return (cleaned, host_ok, scheme_ok)


def _same_origin(url_a: str, url_b: str) -> bool:
    pa = urllib.parse.urlsplit(url_a)
    pb = urllib.parse.urlsplit(url_b)
    def _norm_port(p: urllib.parse.SplitResult) -> int:
        if p.port is not None:
            return p.port
        return 443 if p.scheme.lower() == "https" else 80
    return (
        pa.scheme.lower() == pb.scheme.lower()
        and (pa.hostname or "").lower().rstrip(".") == (pb.hostname or "").lower().rstrip(".")
        and _norm_port(pa) == _norm_port(pb)
    )


# ---------------------------------------------------------------------------
# 3. Secret Scrubbing & Worker Environment Stripping
# ---------------------------------------------------------------------------


def _expand_secret_variants(secrets: Iterable[str]) -> tuple[str, ...]:
    variants: list[str] = []
    seen: set[str] = set()
    for raw in secrets:
        sec = str(raw or "")
        if not sec:
            continue
        candidates = [sec, urllib.parse.quote(sec, safe=""), urllib.parse.quote_plus(sec)]
        if len(sec) >= 6:
            try:
                b64 = base64.b64encode(sec.encode("utf-8")).decode("ascii")
                candidates.append(b64)
            except Exception:
                pass
        for cand in candidates:
            if cand and cand not in seen:
                seen.add(cand)
                variants.append(cand)
    variants.sort(key=len, reverse=True)
    return tuple(variants)


def scrub_sensitive_text(text: str, *, secrets: Iterable[str] = ()) -> str:
    """Scrub reflected raw, URL-encoded, base64-encoded tokens and secret patterns."""
    if not text:
        return ""
    variants = _expand_secret_variants(secrets)
    cleaned = str(text)
    for sec in variants:
        if sec in cleaned:
            cleaned = cleaned.replace(sec, "[REDACTED]")
    cleaned = cns_secret_patterns.redact_secrets(cleaned)
    cleaned = cns_remote_transport.scrub_tokens(cleaned, extra_secrets=variants)
    for sec in variants:
        if sec in cleaned:
            cleaned = cleaned.replace(sec, "[REDACTED]")
    return cleaned


def scrub_sensitive_obj(obj: Any, *, secrets: Iterable[str] = ()) -> Any:
    """Recursively scrub secrets across JSON-compatible structures."""
    if obj is None:
        return None
    if isinstance(obj, str):
        return scrub_sensitive_text(obj, secrets=secrets)
    if isinstance(obj, list):
        return [scrub_sensitive_obj(item, secrets=secrets) for item in obj]
    if isinstance(obj, tuple):
        return [scrub_sensitive_obj(item, secrets=secrets) for item in obj]
    if isinstance(obj, Mapping):
        return {
            scrub_sensitive_text(str(k), secrets=secrets): scrub_sensitive_obj(v, secrets=secrets)
            for k, v in obj.items()
        }
    return obj


def sanitize_headers_for_worker(
    headers: Mapping[str, Any] | None,
    *,
    secrets: Iterable[str] = (),
) -> dict[str, str]:
    """Redact auth/cookie-bearing headers and scrub reflected secret values."""
    if not isinstance(headers, Mapping):
        return {}
    out: dict[str, str] = {}
    for raw_k, raw_v in headers.items():
        ks = scrub_sensitive_text(str(raw_k), secrets=secrets)
        if raw_k.strip().lower() in _SENSITIVE_RESPONSE_HEADERS:
            out[ks] = "[REDACTED]"
        else:
            out[ks] = scrub_sensitive_text(str(raw_v), secrets=secrets)
    return out


def strip_secret_env_vars(
    env: Mapping[str, str],
    *,
    extra_names: Iterable[str] = (),
) -> dict[str, str]:
    """Return a copy of ``env`` with credential/token variables removed for worker sandboxes."""
    extra_upper = {str(n).strip().upper() for n in extra_names if str(n or "").strip()}
    cleaned: dict[str, str] = {}
    for k, v in env.items():
        ku = str(k).strip().upper()
        if ku in _SENSITIVE_ENV_EXACT or ku in extra_upper or ku.endswith(_SENSITIVE_ENV_SUFFIXES):
            continue
        cleaned[str(k)] = str(v)
    return cleaned


def _sanitize_url_for_log(url: str, *, secrets: Iterable[str] = ()) -> str:
    if not isinstance(url, str) or not url.strip():
        return "<redacted>"
    redacted = cns_remote_transport.redact_url(url)
    return scrub_sensitive_text(redacted, secrets=secrets)


# ---------------------------------------------------------------------------
# 4. Storage SPI-Compliant 0o600 Vault & Audit Ledger (Zero Raw IO)
# ---------------------------------------------------------------------------


def _resolve_repo_root(repo_root: Path | str) -> Path:
    raw = Path(repo_root).expanduser()
    if raw.is_symlink():
        raise CredentialGatewayCustodyError(f"Refusing symlinked repo_root: {raw}")
    return raw.resolve()


def _resolve_state_root(repo_root: Path | str) -> Path:
    """Resolve primary Git checkout root for shared ``.cns-local/`` vault & audit state."""
    resolved = _resolve_repo_root(repo_root)
    try:
        if __package__:
            from . import cns_board as _board_mod
        else:  # pragma: no cover
            import cns_board as _board_mod  # type: ignore[no-redef]
        primary = Path(_board_mod.resolve_primary_repo_root(resolved)).expanduser()
        if primary.is_symlink():
            raise CredentialGatewayCustodyError(f"Refusing symlinked primary repo_root: {primary}")
        return primary.resolve()
    except CredentialGatewayCustodyError:
        raise
    except Exception:  # noqa: BLE001
        return resolved


def _resolve_local_state_dir(repo_root: Path) -> Path:
    primary = _resolve_state_root(repo_root)
    if cns_config is not None and hasattr(cns_config, "resolve_repo_state_dir"):
        return Path(cns_config.resolve_repo_state_dir(primary, ".cns-local", ".cns-local", for_write=True))
    return primary / ".cns-local"


def resolve_vault_dir(repo_root: Path | str) -> Path:
    """Return ``<primary_repo_root>/.cns-local/vault`` path."""
    root = _resolve_state_root(repo_root)
    return _resolve_local_state_dir(root) / VAULT_DIRNAME


def resolve_audit_log_path(repo_root: Path | str) -> Path:
    """Return ``<primary_repo_root>/.cns-local/cred_gateway_audit.jsonl`` path."""
    root = _resolve_state_root(repo_root)
    return _resolve_local_state_dir(root) / AUDIT_FILENAME


def _validate_credential_ref(cred_ref: str) -> str:
    clean = str(cred_ref or "").strip()
    if not _SAFE_CRED_REF_RE.fullmatch(clean) or ".." in clean:
        raise CredentialGatewayCustodyError(
            f"Invalid credential_ref {cred_ref!r}; expected ^[A-Za-z][A-Za-z0-9._-]{{0,63}}$."
        )
    return clean


def _storage_store(repo_root: Path) -> Any:
    return cns_storage_git.GitPlainStore(_resolve_state_root(repo_root))


def _storage_ref(repo_root: Path, target: Path) -> Any:
    primary = _resolve_state_root(repo_root)
    rel = target.relative_to(primary).as_posix()
    return cns_storage.ObjRef(
        backend=cns_storage.DEFAULT_BACKEND,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=rel,
    )


def _assert_not_symlink_chain(path: Path, *, repo_root: Path, label: str) -> None:
    cur = path
    while True:
        try:
            st = os.lstat(str(cur))
            if stat.S_ISLNK(st.st_mode):
                raise CredentialGatewayCustodyError(f"Refusing symlinked {label}: {cur}")
        except FileNotFoundError:
            pass
        except CredentialGatewayCustodyError:
            raise
        except OSError as exc:
            raise CredentialGatewayCustodyError(f"Unable to inspect {label}: {exc}") from exc
        if cur == repo_root or cur.parent == cur:
            break
        cur = cur.parent


def store_vault_credential(
    repo_root: Path | str,
    credential_ref: str,
    secret_value: str,
    *,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Store a credential inside ``0o600`` ``.cns-local/vault/<ref>.json`` via Storage SPI.

    Never returns the raw secret value.
    """
    root = _resolve_state_root(repo_root)
    clean_ref = _validate_credential_ref(credential_ref)
    if not isinstance(secret_value, str) or not secret_value:
        raise CredentialGatewayCustodyError("Credential value must be a non-empty string.")
    vault_dir = resolve_vault_dir(root)
    _assert_not_symlink_chain(vault_dir, repo_root=root, label="vault directory")
    vault_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(str(vault_dir), 0o700)
        except OSError as exc:
            raise CredentialGatewayCustodyError(f"Failed to set 0o700 mode on vault directory: {exc}") from exc

    cred_path = vault_dir / f"{clean_ref}.json"
    _assert_not_symlink_chain(cred_path, repo_root=root, label=f"vault entry {clean_ref}")
    record = {
        "schema_version": 1,
        "credential_ref": clean_ref,
        "value": secret_value,
        "metadata": dict(metadata or {}),
        "updated_at": _utc_iso(),
    }
    payload = (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    store = _storage_store(root)
    ref = _storage_ref(root, cred_path)
    store.write_cas(
        ref,
        payload,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
        mode=0o600,
    )
    if os.name != "nt":
        try:
            os.chmod(str(cred_path), 0o600)
        except OSError as exc:
            raise CredentialGatewayCustodyError(f"Failed to set 0o600 mode on vault entry: {exc}") from exc
    return {
        "ok": True,
        "credential_ref": clean_ref,
        "vault_path": str(cred_path),
        "updated_at": record["updated_at"],
    }


def read_vault_credential(repo_root: Path | str, credential_ref: str) -> dict[str, Any] | None:
    """Read a credential strictly from ``0o600`` ``.cns-local/vault/<ref>.json`` via Storage SPI.

    Returns ``None`` if absent; raises :class:`CredentialGatewayCustodyError` on
    symlinks or permissive POSIX modes (group/world access bits set).
    """
    root = _resolve_state_root(repo_root)
    clean_ref = _validate_credential_ref(credential_ref)
    cred_path = resolve_vault_dir(root) / f"{clean_ref}.json"
    _assert_not_symlink_chain(cred_path, repo_root=root, label=f"vault entry {clean_ref}")
    if not cred_path.exists():
        return None
    if os.name != "nt":
        st = os.lstat(str(cred_path))
        if stat.S_ISLNK(st.st_mode):
            raise CredentialGatewayCustodyError(f"Refusing symlinked vault entry {clean_ref!r}.")
        if not stat.S_ISREG(st.st_mode):
            raise CredentialGatewayCustodyError(f"Vault entry {clean_ref!r} is not a regular file.")
        if (st.st_mode & 0o077) != 0:
            raise CredentialGatewayCustodyError(
                f"Vault entry {clean_ref!r} has insecure permissions "
                f"({oct(stat.S_IMODE(st.st_mode))}); expected 0o600."
            )

    store = _storage_store(root)
    ref = _storage_ref(root, cred_path)
    res = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
    if not isinstance(res, cns_storage.Readable):
        raise CredentialGatewayCustodyError(f"Vault entry {clean_ref!r} is not readable through Storage SPI.")
    raw = res.content.decode("utf-8") if isinstance(res.content, bytes) else str(res.content)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CredentialGatewayCustodyError(f"Vault entry {clean_ref!r} contains invalid JSON.") from exc
    if not isinstance(data, Mapping):
        raise CredentialGatewayCustodyError(f"Vault entry {clean_ref!r} must be a JSON object.")
    val = data.get("value")
    if not isinstance(val, str) or not val:
        raise CredentialGatewayCustodyError(f"Vault entry {clean_ref!r} is missing a non-empty 'value'.")
    return {
        "credential_ref": clean_ref,
        "value": val,
        "metadata": dict(data.get("metadata") or {}) if isinstance(data.get("metadata"), Mapping) else {},
        "source": "vault",
        "provider_id": "vault",
    }


def list_vault_credentials(repo_root: Path | str) -> list[str]:
    """List vault credential ref names only (zero secret values)."""
    root = _resolve_state_root(repo_root)
    vault_dir = resolve_vault_dir(root)
    if not vault_dir.exists() or not vault_dir.is_dir():
        return []
    _assert_not_symlink_chain(vault_dir, repo_root=root, label="vault directory")
    names: list[str] = []
    for child in sorted(vault_dir.iterdir()):
        if child.suffix == ".json" and _SAFE_CRED_REF_RE.fullmatch(child.stem):
            names.append(child.stem)
    return names


def resolve_credential(
    repo_root: Path | str,
    credential_ref: str,
    *,
    context: Mapping[str, Any] | None = None,
    actor_handle: str | None = None,
    repo_posture: str | None = None,
    trust_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve a credential from ``0o600`` vault or ``swarmcns.plugins`` custody hooks.

    Never reads credentials from worker process environment variables.
    """
    root = _resolve_repo_root(repo_root)
    clean_ref = _validate_credential_ref(credential_ref)
    vault_hit = read_vault_credential(root, clean_ref)
    if vault_hit is not None:
        return {
            "found": True,
            "source": "vault",
            "provider_id": "vault",
            "extension": "vault",
            "value": vault_hit["value"],
            "metadata": vault_hit["metadata"],
            "errors": [],
            "rejections": [],
        }

    ext_mod = _get_cns_extensions()
    if ext_mod is not None and hasattr(ext_mod, "resolve_credential_via_custody_hooks"):
        plugin_hit = ext_mod.resolve_credential_via_custody_hooks(
            clean_ref,
            context=dict(context or {}),
            repo_root=root,
            actor_handle=actor_handle,
            repo_posture=repo_posture,
            trust_policy=trust_policy,
        )
        if plugin_hit.get("found") and plugin_hit.get("value"):
            return {
                "found": True,
                "source": "plugin",
                "provider_id": str(plugin_hit.get("provider_id") or ""),
                "extension": str(plugin_hit.get("extension") or ""),
                "value": str(plugin_hit["value"]),
                "metadata": dict(plugin_hit.get("metadata") or {}),
                "errors": list(plugin_hit.get("errors") or ()),
                "rejections": list(plugin_hit.get("rejections") or ()),
            }
        return {
            "found": False,
            "source": "",
            "provider_id": "",
            "extension": "",
            "value": None,
            "metadata": {},
            "errors": list(plugin_hit.get("errors") or ()),
            "rejections": list(plugin_hit.get("rejections") or ()),
        }

    return {
        "found": False,
        "source": "",
        "provider_id": "",
        "extension": "",
        "value": None,
        "metadata": {},
        "errors": [],
        "rejections": [],
    }


@contextlib.contextmanager
def _audit_flock(repo_root: Path) -> Iterator[bool]:
    """Acquire process + exclusive POSIX ``flock`` over the gateway audit ledger."""
    lock_path = _resolve_local_state_dir(repo_root) / AUDIT_LOCK_FILENAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    _assert_not_symlink_chain(lock_path, repo_root=_resolve_state_root(repo_root), label=AUDIT_LOCK_FILENAME)
    with _AUDIT_PROCESS_LOCK:
        deadline = time.monotonic() + _AUDIT_LOCK_TIMEOUT_SECONDS
        while True:
            try:
                with acquire_pidlock(lock_path, mode=0o600):
                    yield True
                    return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(_AUDIT_LOCK_RETRY_SECONDS)


def load_gateway_config(repo_root: Path | str) -> dict[str, Any]:
    """Load optional ``credential_gateway:`` tunables from ``cns_repo_config.yaml`` with ``*_FALLBACK`` defaults."""
    cfg: dict[str, Any] = {
        "port": DEFAULT_GATEWAY_PORT_FALLBACK,
        "timeout_seconds": DEFAULT_TIMEOUT_SECONDS_FALLBACK,
        "max_response_bytes": DEFAULT_MAX_RESPONSE_BYTES_FALLBACK,
        "allowed_hosts": (),
    }
    if cns_config is None:
        return cfg
    try:
        root = _resolve_repo_root(repo_root)
        repo_cfg = cns_config.load_repo_config(repo_root=root)
        sec = repo_cfg.get("credential_gateway") if isinstance(repo_cfg, Mapping) else None
        if not isinstance(sec, Mapping):
            return cfg
        raw_port = sec.get("port")
        if isinstance(raw_port, int) and not isinstance(raw_port, bool) and 1 <= raw_port <= 65535:
            cfg["port"] = int(raw_port)
        raw_to = sec.get("timeout_seconds")
        if isinstance(raw_to, (int, float)) and not isinstance(raw_to, bool) and raw_to > 0:
            cfg["timeout_seconds"] = float(raw_to)
        raw_max_resp = sec.get("max_response_bytes")
        if isinstance(raw_max_resp, int) and not isinstance(raw_max_resp, bool) and raw_max_resp > 0:
            cfg["max_response_bytes"] = int(raw_max_resp)
        raw_hosts = sec.get("allowed_hosts")
        if isinstance(raw_hosts, (list, tuple)):
            cfg["allowed_hosts"] = tuple(str(h).strip() for h in raw_hosts if str(h).strip())
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("Using credential_gateway *_FALLBACK defaults: %s", exc)
    return cfg


def _posture_scope_floor(repo_root: Path) -> str:
    """Derive fail-closed minimum scope floor from repo privacy posture."""
    posture = "unknown"
    if cns_privacy is not None:
        try:
            pol = cns_privacy.load_privacy_policy(repo_root)
            posture = str(pol.get("repo_posture") or "unknown").strip().lower()
        except Exception:  # noqa: BLE001
            return cns_storage.SCOPE_REPO_PRIVATE
    if posture == "public":
        return cns_storage.SCOPE_PUBLIC
    if posture == "local_only":
        return cns_storage.SCOPE_LOCAL_PRIVATE
    if posture in ("private_team", "private_may_publish"):
        return cns_storage.SCOPE_REPO_PRIVATE
    return cns_storage.SCOPE_REPO_PRIVATE


def _clamp_scope_to_floor(caller_scope: str, floor_scope: str) -> str:
    """Clamp ``caller_scope`` upward so callers can only narrow scope, never broaden it."""
    lattice = cns_storage.DEFAULT_SCOPE_LATTICE
    try:
        eff_caller = cns_storage.validate_scope_id(caller_scope)
    except Exception:  # noqa: BLE001
        return cns_storage.SCOPE_LOCAL_PRIVATE
    try:
        eff_floor = cns_storage.validate_scope_id(floor_scope)
    except Exception:  # noqa: BLE001
        eff_floor = cns_storage.SCOPE_LOCAL_PRIVATE
    lub = lattice.least_upper_bound(eff_caller, eff_floor)
    if lub is None:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    return str(lub)


def _append_gateway_audit(
    repo_root: Path,
    entry: Mapping[str, Any],
    *,
    secrets: Iterable[str] = (),
) -> Path:
    audit_path = resolve_audit_log_path(repo_root)
    state_root = _resolve_state_root(repo_root)
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    _assert_not_symlink_chain(audit_path, repo_root=state_root, label="cred_gateway_audit.jsonl")

    scrubbed = scrub_sensitive_obj(dict(entry), secrets=secrets)
    raw_line = scrub_sensitive_text(
        json.dumps(scrubbed, ensure_ascii=False, separators=(",", ":")),
        secrets=secrets,
    )
    if cns_secret_patterns.has_raw_credential(raw_line):
        raise CredentialGatewaySecurityError(
            "Refusing to write gateway audit receipt containing unredacted credential pattern.",
            verdict="deny_unscrubbed_response",
        )

    store = _storage_store(repo_root)
    ref = _storage_ref(repo_root, audit_path)
    with _audit_flock(repo_root) as locked:
        if not locked:
            raise CredentialGatewayError("Timed out acquiring gateway audit lock.", verdict="deny_action_policy")
        last_exc: Exception | None = None
        for attempt in range(_AUDIT_CAS_MAX_RETRIES):
            existing_lines: list[str] = []
            expected_ver: Any = cns_storage.CREATE_IF_ABSENT
            if audit_path.exists():
                res = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
                if isinstance(res, cns_storage.Readable):
                    text = res.content.decode("utf-8") if isinstance(res.content, bytes) else str(res.content)
                    existing_lines = [ln for ln in text.splitlines() if ln.strip()]
                    expected_ver = res.version_token
                else:
                    expected_ver = cns_storage.UNCONDITIONAL
            existing_lines.append(raw_line)
            if len(existing_lines) > MAX_AUDIT_ENTRIES:
                existing_lines = existing_lines[-MAX_AUDIT_ENTRIES:]
            payload = ("\n".join(existing_lines) + "\n").encode("utf-8")
            try:
                store.write_cas(
                    ref,
                    payload,
                    expected_version=expected_ver,
                    scope_id="local_private",
                    mode=0o600,
                )
                last_exc = None
                break
            except cns_storage.VersionConflictError as exc:
                last_exc = exc
                time.sleep(0.01 * (attempt + 1))
        if last_exc is not None:
            raise CredentialGatewayError(
                f"Gateway audit ledger CAS contention after {_AUDIT_CAS_MAX_RETRIES} retries: {last_exc}",
                verdict="deny_action_policy",
            ) from last_exc
    if os.name != "nt":
        try:
            os.chmod(str(audit_path), 0o600)
        except OSError:
            pass
    return audit_path


# ---------------------------------------------------------------------------
# 5. Outbound Dispatch (Redirects Disabled at Opener; Manual SSRF Validation)
# ---------------------------------------------------------------------------


def _normalize_transport_response(
    raw_resp: Mapping[str, Any],
    *,
    max_response_bytes: int,
    url: str,
    secrets: Iterable[str],
) -> dict[str, Any]:
    status_code = int(raw_resp.get("status", 200))
    headers = cns_remote_transport._normalize_headers_map(raw_resp.get("headers"))
    raw_body = raw_resp.get("body")
    if isinstance(raw_body, str):
        body_bytes = raw_body.encode("utf-8")
        text_val = raw_body
    elif isinstance(raw_body, (bytes, bytearray)) and (
        len(raw_body) > 0 or (raw_resp.get("json") is None and not raw_resp.get("text"))
    ):
        body_bytes = bytes(raw_body)
        text_val = body_bytes.decode("utf-8", errors="replace")
    elif raw_resp.get("json") is not None:
        text_val = json.dumps(raw_resp.get("json"), ensure_ascii=False)
        body_bytes = text_val.encode("utf-8")
    else:
        text_val = str(raw_resp.get("text") or "")
        body_bytes = text_val.encode("utf-8")
    if len(body_bytes) > max_response_bytes:
        raise CredentialGatewaySecurityError(
            f"Upstream response from {_sanitize_url_for_log(url, secrets=secrets)} exceeded {max_response_bytes} bytes.",
            verdict="deny_unscrubbed_response",
        )
    return {
        "status": status_code,
        "headers": headers,
        "body": body_bytes,
        "text": text_val,
    }


def _dispatch_single_hop_real(
    url: str,
    *,
    method: str,
    headers: Mapping[str, str],
    body_bytes: bytes | None,
    timeout_seconds: float,
    max_response_bytes: int,
    allowed_hosts: Iterable[str],
    allow_loopback_http: bool,
    resolve_dns: bool,
    secrets: Iterable[str],
) -> dict[str, Any]:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    req_mod = cns_remote_transport.urllib.request
    err_mod = cns_remote_transport.urllib.error
    clamped_timeout = cns_remote_transport._clamp_timeout(timeout_seconds)

    if host in LOOPBACK_CLIENT_HOSTS and allow_loopback_http:
        if cns_llm_router is None or not hasattr(cns_llm_router, "_build_llm_opener"):
            raise CredentialGatewayError("Loopback HTTP opener unavailable.", verdict="deny_unsafe_scheme")
        opener = cns_llm_router._build_llm_opener(is_loopback=True)
    else:
        allowed_tuple = tuple(allowed_hosts)
        validated_url, resolved_ips = cns_remote_transport.resolve_and_validate_outbound_url(
            url,
            allowed_hosts=allowed_tuple,
            resolve_dns=resolve_dns,
        )
        validated_host = (urllib.parse.urlsplit(validated_url).hostname or "").strip().lower().rstrip(".")
        pinned_map = {validated_host: resolved_ips[0]} if (validated_host and resolved_ips) else None
        opener = cns_remote_transport._build_ssrf_safe_opener(
            allowed_hosts=allowed_tuple,
            resolve_dns=resolve_dns,
            pinned_ips=pinned_map,
        )
        url = validated_url

    req = req_mod.Request(url, data=body_bytes, headers=dict(headers), method=method)
    try:
        with opener.open(req, timeout=clamped_timeout) as resp:
            status_code = int(getattr(resp, "status", None) or resp.getcode() or 200)
            resp_headers = cns_remote_transport._normalize_headers_map(getattr(resp, "headers", None))
            raw_bytes = resp.read(max_response_bytes + 1)
            if len(raw_bytes) > max_response_bytes:
                raise CredentialGatewaySecurityError(
                    f"Upstream response exceeded {max_response_bytes} bytes.",
                    verdict="deny_unscrubbed_response",
                )
            return {
                "status": status_code,
                "headers": resp_headers,
                "body": raw_bytes,
                "text": raw_bytes.decode("utf-8", errors="replace"),
            }
    except err_mod.HTTPError as exc:
        err_code = int(getattr(exc, "code", 0) or 0)
        resp_headers = cns_remote_transport._normalize_headers_map(getattr(exc, "headers", None))
        try:
            raw_err = b""
            try:
                raw_err = exc.read(min(max_response_bytes, 64 * 1024)) or b""
            except Exception:
                raw_err = b""
            return {
                "status": err_code,
                "headers": resp_headers,
                "body": raw_err,
                "text": raw_err.decode("utf-8", errors="replace"),
            }
        finally:
            try:
                exc.close()
            except Exception:
                pass
    except CredentialGatewayError:
        raise
    except Exception as exc:
        safe_msg = scrub_sensitive_text(
            f"Upstream transport failed for {_sanitize_url_for_log(url, secrets=secrets)}: {type(exc).__name__}",
            secrets=secrets,
        )
        raise CredentialGatewayError(safe_msg, verdict="deny_ssrf_host") from None


# ---------------------------------------------------------------------------
# 6. Loopback Credential Gateway Core Class
# ---------------------------------------------------------------------------


class CredentialGateway:
    """Loopback-only credential-injecting gateway/proxy outside worker sandboxes."""

    def __init__(
        self,
        repo_root: Path | str,
        *,
        bind_host: str = DEFAULT_GATEWAY_HOST,
        bind_port: int | None = None,
        allowed_hosts: Iterable[str] | None = None,
        allow_loopback_http: bool = False,
        resolve_dns: bool = True,
        timeout_seconds: float | None = None,
        max_response_bytes: int | None = None,
        max_redirects: int = MAX_REDIRECTS,
        session_token: str | None = None,
        transport_fn: Callable[..., Mapping[str, Any]] | None = None,
        create_approval_requests: bool = True,
    ) -> None:
        self.repo_root = _resolve_repo_root(repo_root)
        gw_cfg = load_gateway_config(self.repo_root)
        eff_port = gw_cfg["port"] if bind_port is None else bind_port
        eff_hosts = gw_cfg["allowed_hosts"] if allowed_hosts is None else allowed_hosts
        eff_timeout = gw_cfg["timeout_seconds"] if timeout_seconds is None else timeout_seconds
        eff_max_resp = gw_cfg["max_response_bytes"] if max_response_bytes is None else max_response_bytes
        # Hard-refuse non-loopback bind addresses on construction!
        self.bind_host, self.bind_port = validate_loopback_bind_address(bind_host, eff_port)
        self.allowed_hosts: frozenset[str] = normalize_allowed_hosts(eff_hosts)
        self.allow_loopback_http = bool(allow_loopback_http)
        self.resolve_dns = bool(resolve_dns)
        self.timeout_seconds = float(eff_timeout)
        self.max_response_bytes = int(eff_max_resp)
        self.max_redirects = max(0, min(int(max_redirects), 5))
        self._session_token = str(session_token).strip() if session_token else None
        self._transport_fn = transport_fn
        self._create_approval_requests = bool(create_approval_requests)
        self._lock = threading.RLock()

    def _build_deny_response(
        self,
        *,
        verdict: str,
        reason: str,
        status_code: int = 403,
        url: str = "",
        method: str = "",
        actor: str = "",
        tool: str = "",
        effect_class: str = "write",
        outcome_state: str = "denied",
        approval_request_id: str = "",
        approval_verdict: str | None = None,
        args_sha256: str = "",
        secrets: Iterable[str] = (),
    ) -> dict[str, Any]:
        safe_url = _sanitize_url_for_log(url, secrets=secrets)
        safe_reason = scrub_sensitive_text(reason, secrets=secrets)
        audit_path = _append_gateway_audit(
            self.repo_root,
            {
                "ts": _utc_iso(),
                "verdict": verdict,
                "allowed": False,
                "status_code": status_code,
                "method": method,
                "url": safe_url,
                "actor": actor,
                "tool": tool,
                "effect_class": effect_class,
                "outcome_state": outcome_state,
                "approval_request_id": approval_request_id,
                "reason": safe_reason,
            },
            secrets=secrets,
        )
        out: dict[str, Any] = {
            "ok": False,
            "allowed": False,
            "verdict": verdict,
            "status_code": status_code,
            "outcome_state": outcome_state,
            "reason": safe_reason,
            "url": safe_url,
            "audit_path": str(audit_path),
        }
        if approval_request_id:
            out["approval_request_id"] = approval_request_id
        if approval_verdict:
            out["approval_verdict"] = approval_verdict
        if args_sha256:
            out["args_sha256"] = args_sha256
        return out

    def handle_request(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Validate, gate, inject credentials, forward, and scrub a single proxied request."""
        if not isinstance(payload, Mapping):
            return self._build_deny_response(
                verdict="deny_action_policy",
                reason="Request payload must be a JSON object.",
                status_code=400,
            )

        bind_ok = is_loopback_bind_host(self.bind_host)
        if not bind_ok:
            verdict = evaluate_credential_gateway_gate(False, False, False, False, False, False, False, True)
            return self._build_deny_response(
                verdict=verdict,
                reason=f"Gateway bind host {self.bind_host!r} is not loopback.",
                status_code=403,
            )

        method = str(payload.get("method") or "GET").strip().upper()
        if method not in _SUPPORTED_METHODS:
            return self._build_deny_response(
                verdict="deny_action_policy",
                reason=f"Unsupported HTTP method {method!r}.",
                status_code=400,
                method=method,
            )

        raw_url = str(payload.get("url") or "").strip()
        actor = str(payload.get("actor") or "worker").strip()
        profile = str(payload.get("profile") or "worker").strip()
        tool = str(payload.get("tool") or "openapi:call").strip()
        raw_effect = str(payload.get("effect_class") or ("read" if method in ("GET", "HEAD", "OPTIONS") else "write"))
        try:
            effect_class = cns_action_policy.normalize_effect_class(raw_effect)
        except cns_action_policy.ActionPolicyError as exc:
            return self._build_deny_response(
                verdict="deny_action_policy",
                reason=str(exc),
                status_code=400,
                url=raw_url,
                method=method,
                actor=actor,
                tool=tool,
            )
        caller_scope_id = str(payload.get("scope_id") or "repo_private").strip() or "repo_private"
        scope_floor = _posture_scope_floor(self.repo_root)
        raw_cred_peek = str(payload.get("credential_ref") or "").strip()
        vault_allowed_scopes: tuple[str, ...] | None = None
        if raw_cred_peek and _SAFE_CRED_REF_RE.fullmatch(raw_cred_peek):
            try:
                peek = read_vault_credential(self.repo_root, raw_cred_peek)
                if isinstance(peek, Mapping) and isinstance(peek.get("metadata"), Mapping):
                    meta = peek["metadata"]
                    raw_min_scope = meta.get("min_scope")
                    if isinstance(raw_min_scope, str) and raw_min_scope.strip():
                        scope_floor = _clamp_scope_to_floor(scope_floor, raw_min_scope.strip())
                    raw_allowed = meta.get("allowed_scopes")
                    if isinstance(raw_allowed, (list, tuple)):
                        cleaned_allowed = tuple(
                            str(s).strip() for s in raw_allowed if isinstance(s, str) and s.strip()
                        )
                        if cleaned_allowed:
                            vault_allowed_scopes = cleaned_allowed
            except CredentialGatewayCustodyError:
                pass
        scope_id = _clamp_scope_to_floor(caller_scope_id, scope_floor)
        if vault_allowed_scopes is not None and scope_id not in vault_allowed_scopes:
            return self._build_deny_response(
                verdict="deny_action_policy",
                reason=f"Effective scope {scope_id!r} is not permitted for credential {raw_cred_peek!r}.",
                status_code=403,
                url=raw_url,
                method=method,
                actor=actor,
                tool=tool,
                effect_class=effect_class,
            )

        auth_scheme = str(payload.get("auth_scheme") or "none").strip().lower()
        if auth_scheme not in _AUTH_SCHEMES:
            return self._build_deny_response(
                verdict="deny_credential_custody",
                reason=f"Unsupported auth_scheme {auth_scheme!r}.",
                status_code=400,
                url=raw_url,
                method=method,
                actor=actor,
                tool=tool,
                effect_class=effect_class,
            )
        auth_header = str(payload.get("auth_header") or "Authorization").strip()
        raw_prefix = payload.get("auth_prefix")
        if raw_prefix is None:
            auth_prefix = "Bearer " if auth_scheme == "bearer" else ""
        else:
            auth_prefix = str(raw_prefix)
        raw_cred_ref = payload.get("credential_ref")
        cred_ref = str(raw_cred_ref).strip() if raw_cred_ref is not None else ""
        if auth_scheme != "none" and not cred_ref:
            verdict = evaluate_credential_gateway_gate(True, True, True, True, True, True, False, True)
            return self._build_deny_response(
                verdict=verdict,
                reason=f"auth_scheme={auth_scheme!r} requires a credential_ref resolved from custody.",
                status_code=403,
                url=raw_url,
                method=method,
                actor=actor,
                tool=tool,
                effect_class=effect_class,
            )

        # Reject caller attempts to inject auth/cookie/host headers directly
        raw_headers = payload.get("headers") or {}
        if not isinstance(raw_headers, Mapping):
            return self._build_deny_response(
                verdict="deny_action_policy",
                reason="Request 'headers' must be a mapping.",
                status_code=400,
                url=raw_url,
                method=method,
                actor=actor,
                tool=tool,
                effect_class=effect_class,
            )
        caller_headers: dict[str, str] = {}
        reserved_lower = {auth_header.lower(), "authorization", "proxy-authorization", "host", "cookie"}
        for hk, hv in raw_headers.items():
            hks = str(hk).strip()
            hvs = str(hv)
            if not hks or _has_control_chars(hks) or _has_control_chars(hvs) or ":" in hks:
                return self._build_deny_response(
                    verdict="deny_ssrf_host",
                    reason=f"Unsafe request header {hks!r}.",
                    status_code=400,
                    url=raw_url,
                    method=method,
                    actor=actor,
                    tool=tool,
                    effect_class=effect_class,
                )
            if hks.lower() in reserved_lower and auth_scheme != "none":
                return self._build_deny_response(
                    verdict="deny_credential_custody",
                    reason=f"Worker cannot supply reserved/auth header {hks!r} when gateway manages credentials.",
                    status_code=403,
                    url=raw_url,
                    method=method,
                    actor=actor,
                    tool=tool,
                    effect_class=effect_class,
                )
            caller_headers[hks] = hvs

        # 1. Validate target URL against FROZEN gateway host allowlist & SSRF checks
        eff_resolve_dns = bool(self.resolve_dns and self._transport_fn is None)
        cleaned_url, host_ok, scheme_ok = validate_target_url(
            raw_url,
            allowed_hosts=self.allowed_hosts,
            allow_loopback_http=self.allow_loopback_http,
            resolve_dns=eff_resolve_dns,
        )
        if not host_ok or not scheme_ok:
            verdict = evaluate_credential_gateway_gate(
                bind_is_loopback=True,
                host_allowlisted=host_ok,
                scheme_safe=scheme_ok,
                redirect_safe=True,
                policy_allowed=True,
                approval_valid=True,
                credential_in_custody=True,
                response_scrubbed=True,
            )
            reason = (
                f"Target host is not in the frozen gateway SSRF allowlist or is blocked: "
                f"{_sanitize_url_for_log(raw_url)}"
                if verdict == "deny_ssrf_host"
                else f"Unsafe URL scheme or embedded credentials blocked: {_sanitize_url_for_log(raw_url)}"
            )
            return self._build_deny_response(
                verdict=verdict,
                reason=reason,
                status_code=403,
                url=raw_url,
                method=method,
                actor=actor,
                tool=tool,
                effect_class=effect_class,
            )

        # Build canonical body bytes & args envelope for action policy + approval hash binding
        json_body = payload.get("json_body")
        raw_body = payload.get("body")
        body_bytes: bytes | None = None
        body_sha = hashlib.sha256(b"").hexdigest()
        if raw_body is not None:
            if isinstance(raw_body, bytes):
                body_bytes = raw_body
            else:
                body_bytes = str(raw_body).encode("utf-8")
            body_sha = hashlib.sha256(body_bytes).hexdigest()
        elif json_body is not None:
            body_bytes = json.dumps(json_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            body_sha = hashlib.sha256(body_bytes).hexdigest()

        policy_args: dict[str, Any] = {
            "method": method,
            "url": cleaned_url,
            "credential_ref": cred_ref,
            "auth_scheme": auth_scheme,
            "body_sha256": body_sha,
        }
        approval_token_raw = payload.get("approval_token")
        approval_token = str(approval_token_raw).strip() if approval_token_raw is not None else None

        # 2. Pre-evaluate cns/action_policy.yaml + single-use approval BEFORE resolving/injecting secret
        # (consume atomically right after custody check succeeds so missing vault refs never burn tokens)
        try:
            pol_res = cns_action_policy.evaluate_action_policy(
                self.repo_root,
                actor=actor,
                profile=profile,
                tool=tool,
                effect_class=effect_class,
                target_resource=cleaned_url,
                scope_id=scope_id,
                args=policy_args,
                approval_token=approval_token,
                consume_approval=False,
            )
        except cns_action_policy.ActionPolicyError as exc:
            verdict = evaluate_credential_gateway_gate(True, True, True, True, False, True, True, True)
            return self._build_deny_response(
                verdict=verdict,
                reason=f"Action policy evaluation error: {exc}",
                status_code=403,
                url=cleaned_url,
                method=method,
                actor=actor,
                tool=tool,
                effect_class=effect_class,
            )

        pol_verdict = str(pol_res.get("verdict") or "")
        if not pol_res.get("allowed"):
            if pol_verdict == "ask_human":
                req_id = str(pol_res.get("approval_request_id") or "")
                if not req_id and self._create_approval_requests and approval_token is None:
                    req = cns_action_policy.request_action_approval(
                        self.repo_root,
                        actor=actor,
                        profile=profile,
                        tool=tool,
                        effect_class=effect_class,
                        target_resource=cleaned_url,
                        scope_id=scope_id,
                        args=policy_args,
                        reason="; ".join(pol_res.get("reasons") or ()),
                        rule_ids=(pol_res.get("matched_rules") or {}).get("ask") or (),
                    )
                    req_id = str(req.get("request_id") or "")
                verdict = evaluate_credential_gateway_gate(True, True, True, True, True, False, True, True)
                return self._build_deny_response(
                    verdict=verdict,
                    reason="; ".join(pol_res.get("reasons") or ()) or "Single-use human approval required.",
                    status_code=403,
                    url=cleaned_url,
                    method=method,
                    actor=actor,
                    tool=tool,
                    effect_class=effect_class,
                    outcome_state="needs_human",
                    approval_request_id=req_id,
                    approval_verdict=pol_res.get("approval_verdict"),
                    args_sha256=str(pol_res.get("args_sha256") or ""),
                )

            verdict = evaluate_credential_gateway_gate(True, True, True, True, False, True, True, True)
            return self._build_deny_response(
                verdict=verdict,
                reason="; ".join(pol_res.get("reasons") or ()) or f"Denied by action policy ({pol_verdict}).",
                status_code=403,
                url=cleaned_url,
                method=method,
                actor=actor,
                tool=tool,
                effect_class=effect_class,
            )

        # 3. Resolve credential strictly from 0o600 vault or trusted plugin custody hook
        secret_val = ""
        custody_source = "none"
        custody_provider_id = ""
        if auth_scheme != "none":
            if _has_control_chars(auth_header) or ":" in auth_header or any(ch.isspace() for ch in auth_header):
                return self._build_deny_response(
                    verdict="deny_credential_custody",
                    reason=f"Invalid auth_header {auth_header!r}.",
                    status_code=400,
                    url=cleaned_url,
                    method=method,
                    actor=actor,
                    tool=tool,
                    effect_class=effect_class,
                )
            try:
                custody_res = resolve_credential(
                    self.repo_root,
                    cred_ref,
                    context={
                        "url": cleaned_url,
                        "method": method,
                        "tool": tool,
                        "actor": actor,
                        "effect_class": effect_class,
                        "scope_id": scope_id,
                    },
                    actor_handle=actor or None,
                )
            except CredentialGatewayCustodyError as exc:
                verdict = evaluate_credential_gateway_gate(True, True, True, True, True, True, False, True)
                return self._build_deny_response(
                    verdict=verdict,
                    reason=str(exc),
                    status_code=403,
                    url=cleaned_url,
                    method=method,
                    actor=actor,
                    tool=tool,
                    effect_class=effect_class,
                )
            if not custody_res.get("found") or not custody_res.get("value"):
                verdict = evaluate_credential_gateway_gate(True, True, True, True, True, True, False, True)
                return self._build_deny_response(
                    verdict=verdict,
                    reason=f"Credential {cred_ref!r} not found in 0o600 vault or custody plugins.",
                    status_code=403,
                    url=cleaned_url,
                    method=method,
                    actor=actor,
                    tool=tool,
                    effect_class=effect_class,
                )
            secret_val = str(custody_res["value"])
            custody_source = str(custody_res.get("source") or "vault")
            custody_provider_id = str(custody_res.get("provider_id") or "")

            # Gate privileged plugin custody injection through cns_action_policy.authorize_plugin_action
            if custody_source == "plugin" and cns_action_policy.action_policy_exists(self.repo_root):
                plug_pol = cns_action_policy.authorize_plugin_action(
                    self.repo_root,
                    plugin_id=custody_provider_id or "unknown",
                    action="custody_inject",
                    effect_class=effect_class,
                    target_resource=cleaned_url,
                    scope_id=scope_id,
                    actor=actor,
                    profile=profile,
                    args=policy_args,
                    approval_token=approval_token,
                    consume_approval=False,
                    create_request_if_ask=self._create_approval_requests,
                )
                if not plug_pol.get("allowed"):
                    p_verdict = str(plug_pol.get("verdict") or "")
                    if p_verdict == "ask_human":
                        gate_v = evaluate_credential_gateway_gate(True, True, True, True, True, False, True, True)
                        return self._build_deny_response(
                            verdict=gate_v,
                            reason="; ".join(plug_pol.get("reasons") or ()) or "Plugin custody approval required.",
                            status_code=403,
                            url=cleaned_url,
                            method=method,
                            actor=actor,
                            tool=tool,
                            effect_class=effect_class,
                            outcome_state="needs_human",
                            approval_request_id=str(plug_pol.get("approval_request_id") or ""),
                            args_sha256=str(plug_pol.get("args_sha256") or ""),
                            secrets=(secret_val,),
                        )
                    gate_v = evaluate_credential_gateway_gate(True, True, True, True, False, True, True, True)
                    return self._build_deny_response(
                        verdict=gate_v,
                        reason="; ".join(plug_pol.get("reasons") or ()) or "Plugin custody denied by action policy.",
                        status_code=403,
                        url=cleaned_url,
                        method=method,
                        actor=actor,
                        tool=tool,
                        effect_class=effect_class,
                        secrets=(secret_val,),
                    )

        secrets_tuple: tuple[str, ...] = (secret_val,) if secret_val else ()

        # 3b. Atomically consume single-use approval token now that custody succeeded (prevents replay + avoids burning on missing vault ref)
        if pol_verdict == "allow_with_approval" and approval_token is not None:
            consume_res = cns_action_policy.evaluate_action_policy(
                self.repo_root,
                actor=actor,
                profile=profile,
                tool=tool,
                effect_class=effect_class,
                target_resource=cleaned_url,
                scope_id=scope_id,
                args=policy_args,
                approval_token=approval_token,
                consume_approval=True,
            )
            if not consume_res.get("allowed"):
                gate_v = evaluate_credential_gateway_gate(True, True, True, True, True, False, True, True)
                return self._build_deny_response(
                    verdict=gate_v,
                    reason="; ".join(consume_res.get("reasons") or ()) or "Single-use approval token rejected on consume.",
                    status_code=403,
                    url=cleaned_url,
                    method=method,
                    actor=actor,
                    tool=tool,
                    effect_class=effect_class,
                    outcome_state="needs_human",
                    approval_verdict=consume_res.get("approval_verdict"),
                    args_sha256=str(consume_res.get("args_sha256") or ""),
                    secrets=secrets_tuple,
                )

        # 4. Final gate evaluation (Lean 4 #104 parity) BEFORE injecting header & forwarding
        gate_verdict = evaluate_credential_gateway_gate(
            bind_is_loopback=True,
            host_allowlisted=True,
            scheme_safe=True,
            redirect_safe=True,
            policy_allowed=True,
            approval_valid=True,
            credential_in_custody=True,
            response_scrubbed=True,
        )
        if gate_verdict != "allow_inject_and_forward":
            return self._build_deny_response(
                verdict=gate_verdict,
                reason=f"Gateway gate denied request ({gate_verdict}).",
                status_code=403,
                url=cleaned_url,
                method=method,
                actor=actor,
                tool=tool,
                effect_class=effect_class,
                secrets=secrets_tuple,
            )

        outbound_headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": "SwarmCNS-CredGateway/1.0",
            **caller_headers,
        }
        if body_bytes is not None:
            outbound_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        if auth_scheme != "none" and secret_val:
            outbound_headers[auth_header] = f"{auth_prefix}{secret_val}" if auth_prefix else secret_val

        # 5. Forward with strict manual redirect validation (zero credential leak on redirect)
        # Stateless outbound HTTP hops run without holding self._lock so slow upstreams
        # do not stall concurrent ThreadingHTTPServer workers.
        cur_url = cleaned_url
        cur_method = method
        cur_body = body_bytes
        cur_headers = dict(outbound_headers)
        t0 = time.monotonic()

        resp: dict[str, Any] = {}
        for hop in range(self.max_redirects + 1):
            try:
                if self._transport_fn is not None:
                    raw_resp = self._transport_fn(
                        url=cur_url,
                        method=cur_method,
                        headers=dict(cur_headers),
                        body=cur_body,
                        json_body=json_body if hop == 0 else None,
                        timeout=cns_remote_transport._clamp_timeout(self.timeout_seconds),
                    )
                    if not isinstance(raw_resp, Mapping):
                        raise CredentialGatewayError("transport_fn returned non-mapping.", verdict="deny_ssrf_host")
                    resp = _normalize_transport_response(
                        raw_resp,
                        max_response_bytes=self.max_response_bytes,
                        url=cur_url,
                        secrets=secrets_tuple,
                    )
                else:
                    resp = _dispatch_single_hop_real(
                        cur_url,
                        method=cur_method,
                        headers=cur_headers,
                        body_bytes=cur_body,
                        timeout_seconds=self.timeout_seconds,
                        max_response_bytes=self.max_response_bytes,
                        allowed_hosts=self.allowed_hosts,
                        allow_loopback_http=self.allow_loopback_http,
                        resolve_dns=self.resolve_dns,
                        secrets=secrets_tuple,
                    )
            except CredentialGatewayError as exc:
                return self._build_deny_response(
                    verdict=exc.verdict,
                    reason=str(exc),
                    status_code=502,
                    url=cur_url,
                    method=cur_method,
                    actor=actor,
                    tool=tool,
                    effect_class=effect_class,
                    secrets=secrets_tuple,
                )

            status_code = int(resp.get("status", 200))
            if status_code not in _REDIRECT_STATUSES:
                break

            location = str((resp.get("headers") or {}).get("location") or "").strip()
            next_url, r_host_ok, r_scheme_ok = validate_redirect_url(
                location,
                base_url=cur_url,
                allowed_hosts=self.allowed_hosts,
                allow_loopback_http=self.allow_loopback_http,
                resolve_dns=eff_resolve_dns,
            )
            if not location or not r_host_ok or not r_scheme_ok or hop >= self.max_redirects:
                rd_verdict = evaluate_credential_gateway_gate(True, True, True, False, True, True, True, True)
                return self._build_deny_response(
                    verdict=rd_verdict,
                    reason=(
                        f"Blocked unsafe or excessive redirect ({status_code}) to "
                        f"{_sanitize_url_for_log(next_url or location, secrets=secrets_tuple)}"
                    ),
                    status_code=403,
                    url=cur_url,
                    method=cur_method,
                    actor=actor,
                    tool=tool,
                    effect_class=effect_class,
                    secrets=secrets_tuple,
                )

            # Never forward injected credentials across a cross-origin redirect
            if not _same_origin(cur_url, next_url):
                cur_headers.pop(auth_header, None)
                cur_headers.pop("Authorization", None)
                cur_headers.pop("authorization", None)
            if status_code == 303 or (status_code in (301, 302) and cur_method == "POST"):
                cur_method = "GET"
                cur_body = None
            cur_url = next_url

        # 6. Scrub upstream response body, headers, and URL of all secret variants
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
        status_code = int(resp.get("status", 200))
        scrubbed_text = scrub_sensitive_text(str(resp.get("text") or ""), secrets=secrets_tuple)
        scrubbed_headers = sanitize_headers_for_worker(resp.get("headers"), secrets=secrets_tuple)
        safe_url = _sanitize_url_for_log(cur_url, secrets=secrets_tuple)
        response_sha256 = hashlib.sha256(scrubbed_text.encode("utf-8")).hexdigest()

        parsed_json: Any = None
        ctype = str(scrubbed_headers.get("content-type") or "").lower()
        if scrubbed_text.strip() and ("json" in ctype or scrubbed_text.lstrip().startswith(("{", "["))):
            try:
                parsed_json = scrub_sensitive_obj(json.loads(scrubbed_text), secrets=secrets_tuple)
            except json.JSONDecodeError:
                parsed_json = None

        audit_path = _append_gateway_audit(
            self.repo_root,
            {
                "ts": _utc_iso(),
                "verdict": gate_verdict,
                "allowed": True,
                "status_code": status_code,
                "method": cur_method,
                "url": safe_url,
                "actor": actor,
                "tool": tool,
                "effect_class": effect_class,
                "custody_source": custody_source,
                "custody_provider_id": custody_provider_id,
                "elapsed_ms": elapsed_ms,
                "response_sha256": response_sha256,
            },
            secrets=secrets_tuple,
        )

        return {
            "ok": status_code < 400,
            "allowed": True,
            "verdict": gate_verdict,
            "status_code": status_code,
            "headers": scrubbed_headers,
            "text": scrubbed_text,
            "body": scrubbed_text,
            "json": parsed_json,
            "url": safe_url,
            "custody_source": custody_source,
            "custody_provider_id": custody_provider_id,
            "elapsed_ms": elapsed_ms,
            "response_sha256": response_sha256,
            "audit_path": str(audit_path),
        }


# ---------------------------------------------------------------------------
# 7. Client Helper (Used by cns_openapi.py) & Loopback HTTP Server
# ---------------------------------------------------------------------------


def gateway_request_via_client(
    gateway_url: str,
    payload: Mapping[str, Any],
    *,
    session_token: str | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    transport_fn: Callable[..., Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Send a secret-free proxy request to a local loopback CredentialGateway."""
    base = validate_gateway_url(gateway_url)
    endpoint = f"{base}/v1/proxy"
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
    }
    if session_token:
        headers[GATEWAY_SESSION_TOKEN_HEADER] = str(session_token).strip()
    body_bytes = json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    if transport_fn is not None:
        raw_resp = transport_fn(
            url=endpoint,
            method="POST",
            headers=headers,
            body=body_bytes,
            json_body=dict(payload),
            timeout=cns_remote_transport._clamp_timeout(timeout_seconds),
        )
        if not isinstance(raw_resp, Mapping):
            raise CredentialGatewayError("gateway transport_fn returned non-mapping.", verdict="deny_non_loopback_bind")
        data = raw_resp.get("json")
        if isinstance(data, Mapping):
            return dict(data)
        raw_text = str(raw_resp.get("body") or raw_resp.get("text") or "")
        return json.loads(raw_text) if raw_text.strip() else {"ok": False, "verdict": "deny_action_policy"}

    if cns_llm_router is None or not hasattr(cns_llm_router, "_build_llm_opener"):
        raise CredentialGatewayError("Loopback HTTP opener unavailable.", verdict="deny_non_loopback_bind")
    opener = cns_llm_router._build_llm_opener(is_loopback=True)
    req_mod = cns_remote_transport.urllib.request
    err_mod = cns_remote_transport.urllib.error
    req = req_mod.Request(endpoint, data=body_bytes, headers=headers, method="POST")
    clamped_timeout = cns_remote_transport._clamp_timeout(timeout_seconds)
    try:
        with opener.open(req, timeout=clamped_timeout) as resp:
            raw_text = resp.read(DEFAULT_MAX_RESPONSE_BYTES + 1).decode("utf-8", errors="replace")
            return dict(json.loads(raw_text))
    except err_mod.HTTPError as exc:
        try:
            raw_err = exc.read(64 * 1024).decode("utf-8", errors="replace")
            parsed = json.loads(raw_err)
            if isinstance(parsed, Mapping):
                return dict(parsed)
        except Exception:
            pass
        finally:
            try:
                exc.close()
            except Exception:
                pass
        raise CredentialGatewayError(
            f"Loopback gateway returned HTTP {getattr(exc, 'code', 0)}.",
            verdict="deny_action_policy",
        ) from None


def validate_http_request_headers(
    headers: Mapping[str, Any],
    *,
    require_json_content_type: bool = False,
) -> tuple[int, str, str] | None:
    """Validate loopback ``Host``, reject browser cross-origin headers, and enforce JSON ``Content-Type``.

    Returns ``None`` if valid, or ``(http_status, verdict, reason)`` if rejected.
    """
    norm: dict[str, str] = {}
    for k, v in headers.items():
        if v is not None:
            norm[str(k).strip().lower()] = str(v).strip()

    host_raw = norm.get("host", "")
    if host_raw:
        if any(ord(c) < 32 or ord(c) == 127 or c.isspace() for c in host_raw):
            return (403, "deny_non_loopback_bind", "Invalid Host header.")
        if host_raw.startswith("["):
            end_br = host_raw.find("]")
            if end_br < 0:
                return (403, "deny_non_loopback_bind", "Malformed IPv6 Host header.")
            hostname = host_raw[1:end_br].lower()
        else:
            hostname = host_raw.split(":", 1)[0].lower()
        if hostname not in LOOPBACK_CLIENT_HOSTS:
            return (403, "deny_non_loopback_bind", f"Non-loopback Host header rejected: {hostname!r}.")

    if norm.get("origin"):
        return (403, "deny_non_loopback_bind", "Cross-origin browser Origin header rejected.")

    sec_fetch_site = norm.get("sec-fetch-site", "").lower()
    if sec_fetch_site and sec_fetch_site not in ("none", "same-origin"):
        return (403, "deny_non_loopback_bind", f"Cross-site Sec-Fetch-Site header rejected: {sec_fetch_site!r}.")

    if require_json_content_type:
        ct_raw = norm.get("content-type", "")
        media_type = ct_raw.split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            return (415, "deny_action_policy", "Content-Type must be application/json.")

    return None


def _make_gateway_handler(gateway: CredentialGateway) -> type[http.server.BaseHTTPRequestHandler]:
    class _GatewayHTTPHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Suppress default request logging to avoid leaking URLs/headers.
            return

        def _send_json(self, code: int, body: Mapping[str, Any]) -> None:
            raw = (json.dumps(dict(body), ensure_ascii=False) + "\n").encode("utf-8")
            self.send_response(int(code))
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            client_ip = str(self.client_address[0] if self.client_address else "")
            if not is_loopback_bind_host(client_ip):
                self._send_json(403, {"ok": False, "verdict": "deny_non_loopback_bind"})
                return
            hdr_err = validate_http_request_headers(self.headers, require_json_content_type=False)
            if hdr_err is not None:
                code, verdict, reason = hdr_err
                self._send_json(code, {"ok": False, "verdict": verdict, "reason": reason})
                return
            if self.path == "/healthz":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": "cns-cred-gateway",
                        "bind_host": gateway.bind_host,
                        "allowed_hosts_count": len(gateway.allowed_hosts),
                    },
                )
                return
            self._send_json(404, {"ok": False, "reason": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            client_ip = str(self.client_address[0] if self.client_address else "")
            if not is_loopback_bind_host(client_ip):
                self._send_json(403, {"ok": False, "verdict": "deny_non_loopback_bind"})
                return
            hdr_err = validate_http_request_headers(self.headers, require_json_content_type=True)
            if hdr_err is not None:
                code, verdict, reason = hdr_err
                self._send_json(code, {"ok": False, "verdict": verdict, "reason": reason})
                return
            if self.path != "/v1/proxy":
                self._send_json(404, {"ok": False, "reason": "not_found"})
                return
            if gateway._session_token:
                supplied = str(self.headers.get(GATEWAY_SESSION_TOKEN_HEADER) or "").strip()
                if not hmac.compare_digest(supplied, gateway._session_token):
                    self._send_json(403, {"ok": False, "verdict": "deny_action_policy", "reason": "invalid_session_token"})
                    return
            raw_len = self.headers.get("Content-Length") or "0"
            try:
                content_len = int(raw_len)
            except ValueError:
                self._send_json(400, {"ok": False, "reason": "invalid_content_length"})
                return
            if content_len < 0 or content_len > MAX_PROXY_REQUEST_BYTES:
                self._send_json(413, {"ok": False, "reason": "request_too_large"})
                return
            raw_body = self.rfile.read(content_len) if content_len else b"{}"
            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "reason": "invalid_json"})
                return
            result = gateway.handle_request(payload)
            code = int(result.get("status_code") or (200 if result.get("ok") else 403))
            if not result.get("allowed") and code < 400:
                code = 403
            self._send_json(code, result)

    return _GatewayHTTPHandler


def create_http_server(gateway: CredentialGateway) -> http.server.ThreadingHTTPServer:
    """Create a strictly loopback ``ThreadingHTTPServer`` wrapping ``gateway``."""
    host, port = validate_loopback_bind_address(gateway.bind_host, gateway.bind_port)
    handler_cls = _make_gateway_handler(gateway)
    return http.server.ThreadingHTTPServer((host, port), handler_cls)


def serve_gateway(gateway: CredentialGateway) -> None:
    """Serve ``gateway`` strictly on loopback until interrupted."""
    server = create_http_server(gateway)
    try:
        server.serve_forever()
    finally:
        server.server_close()


# ---------------------------------------------------------------------------
# 8. CLI Registration Helper (for epic.py wiring)
# ---------------------------------------------------------------------------


def register_cli_subparsers(
    sub: argparse._SubParsersAction[Any],
    common: argparse.ArgumentParser | None = None,
) -> argparse.ArgumentParser:
    """Register ``proxy`` subcommand under ``cns openapi`` (wired in ``epic.py``)."""
    parents = [common] if common is not None else []
    parser = sub.add_parser(
        "proxy",
        parents=parents,
        help="run the loopback-only credential-isolated OpenAPI/tool gateway",
    )
    parser.add_argument(
        "--bind",
        default=DEFAULT_GATEWAY_HOST,
        help="loopback bind address (127.0.0.1 or ::1 ONLY)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_GATEWAY_PORT,
        help=f"loopback TCP port (default: {DEFAULT_GATEWAY_PORT})",
    )
    parser.add_argument(
        "--allow-host",
        dest="allowed_hosts",
        action="append",
        default=[],
        help="allowlisted outbound host (repeatable, frozen for gateway lifetime)",
    )
    parser.add_argument(
        "--allow-loopback-http",
        action="store_true",
        help="permit http:// targets on loopback hosts for local dev testing",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="repository root containing .cns-local/vault/ and cns/action_policy.yaml",
    )
    parser.add_argument(
        "--no-dns",
        dest="resolve_dns",
        action="store_false",
        default=True,
        help="skip DNS pre-resolution (for offline environments)",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="validate bind address and allowlist configuration without binding a socket",
    )
    return parser


def cmd_openapi_proxy(args: argparse.Namespace, *, repo_root: Path | None = None) -> int:
    """CLI handler for ``cns openapi proxy``."""
    eff_root = Path(getattr(args, "repo", None) or repo_root or Path.cwd())
    gateway = CredentialGateway(
        eff_root,
        bind_host=str(getattr(args, "bind", DEFAULT_GATEWAY_HOST)),
        bind_port=int(getattr(args, "port", DEFAULT_GATEWAY_PORT)),
        allowed_hosts=list(getattr(args, "allowed_hosts", None) or ()),
        allow_loopback_http=bool(getattr(args, "allow_loopback_http", False)),
        resolve_dns=bool(getattr(args, "resolve_dns", True)),
    )
    if bool(getattr(args, "check_only", False)):
        print(
            json.dumps(
                {
                    "ok": True,
                    "bind_host": gateway.bind_host,
                    "bind_port": gateway.bind_port,
                    "allowed_hosts": sorted(gateway.allowed_hosts),
                    "vault_refs": list_vault_credentials(gateway.repo_root),
                },
                indent=2,
            )
        )
        return 0
    serve_gateway(gateway)
    return 0


__all__ = [
    "AUDIT_FILENAME",
    "CRED_GATEWAY_VERDICTS",
    "DEFAULT_GATEWAY_HOST",
    "DEFAULT_GATEWAY_PORT",
    "DEFAULT_MAX_RESPONSE_BYTES",
    "DEFAULT_TIMEOUT_SECONDS",
    "GATEWAY_SESSION_TOKEN_HEADER",
    "GATEWAY_URL_ENV",
    "LOOPBACK_BIND_HOSTS",
    "LOOPBACK_CLIENT_HOSTS",
    "MAX_REDIRECTS",
    "VAULT_DIRNAME",
    "CredentialGateway",
    "CredentialGatewayApprovalRequiredError",
    "CredentialGatewayBindError",
    "CredentialGatewayCustodyError",
    "CredentialGatewayError",
    "CredentialGatewayPolicyError",
    "CredentialGatewaySecurityError",
    "cmd_openapi_proxy",
    "create_http_server",
    "evaluate_credential_gateway_gate",
    "gateway_request_via_client",
    "is_loopback_bind_host",
    "list_vault_credentials",
    "normalize_allowed_hosts",
    "read_vault_credential",
    "register_cli_subparsers",
    "resolve_audit_log_path",
    "resolve_credential",
    "resolve_vault_dir",
    "sanitize_headers_for_worker",
    "scrub_sensitive_obj",
    "scrub_sensitive_text",
    "serve_gateway",
    "store_vault_credential",
    "strip_secret_env_vars",
    "validate_gateway_url",
    "validate_loopback_bind_address",
    "validate_redirect_url",
    "validate_target_url",
]
