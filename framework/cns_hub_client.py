# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Opt-in SSRF-pinned HTTPS client for SwarmCNS Hub (``https://hub.swarmcns.ai``).

Pure Python 3.9+ stdlib + PyYAML fallback + sibling ``cns_config``, ``cns_hub``,
``cns_join``, and ``cns_webhooks``.

Security invariants:
  - Zero network calls at module import or client construction time.
  - All HTTPS requests route exclusively through
    ``cns_webhooks.validate_webhook_url`` / ``cns_webhooks.resolve_and_validate_webhook_url``
    and ``cns_webhooks._PinnedSSRFHTTPSHandler`` (IP-pinned DNS-rebinding defense).
  - Default base URL: ``https://hub.swarmcns.ai/api/v1``.
  - Precedence: explicit ``--hub-url`` > ``CNS_HUB_URL`` env > ``~/.cns/hub.yaml`` > default.
  - Loopback Hub URLs (``127.0.0.1``, ``::1``, ``localhost``) are refused unless
    explicit ``--allow-local-hub`` is enabled; even then, non-loopback private/link-local
    cloud metadata addresses (e.g. ``169.254.169.254``, RFC1918) remain strictly blocked.
  - Read-only response cache lives exclusively in ``~/.cns/hub_cache/`` (``0o700``,
    symlink-safe, ``0o600`` entries, never inside a repository tree).
  - Every remote Hub string is sanitized and fenced in ``<untrusted_hub_manifest>``
    or ``<untrusted_hub_entry>`` matching ``framework/cns_join.py``.
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

try:
    import cns_config
    import cns_hub
    import cns_join
    import cns_storage
    import cns_storage_git  # noqa: F401 - registers default git_plain backend
    import cns_webhooks
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config, cns_hub, cns_join, cns_storage, cns_webhooks
    from . import cns_storage_git  # type: ignore[no-redef,F401]

try:
    from cns_version import CNS_VERSION
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from .cns_version import CNS_VERSION
    except ImportError:
        CNS_VERSION = "0.0.0-unknown"


DEFAULT_HUB_ORIGIN: str = "https://hub.swarmcns.ai"
DEFAULT_HUB_API_URL: str = f"{DEFAULT_HUB_ORIGIN}/api/v1"
HUB_URL_ENV_VAR: str = "CNS_HUB_URL"
HUB_STAGING_KEY_ENV_VAR: str = "CNS_HUB_STAGING_KEY"
HUB_STAGING_KEY_HEADER: str = "X-Hub-Staging-Key"
HUB_USER_CONFIG_FILENAME: str = "hub.yaml"
HUB_CACHE_DIRNAME: str = "hub_cache"
DEFAULT_TIMEOUT_SECONDS_FALLBACK: float = 10.0
DEFAULT_TIMEOUT_SECONDS: float = DEFAULT_TIMEOUT_SECONDS_FALLBACK
MIN_TIMEOUT_SECONDS: float = 0.5
MAX_TIMEOUT_SECONDS: float = 30.0
MAX_RESPONSE_BYTES_FALLBACK: int = 1024 * 1024  # 1 MiB hard cap
MAX_RESPONSE_BYTES: int = MAX_RESPONSE_BYTES_FALLBACK
DEFAULT_CACHE_TTL_SECONDS_FALLBACK: int = 300
DEFAULT_CACHE_TTL_SECONDS: int = DEFAULT_CACHE_TTL_SECONDS_FALLBACK
DEFAULT_CACHE_MAX_BYTES_FALLBACK: int = 50 * 1024 * 1024  # 50 MiB LRU cap for ~/.cns/hub_cache/
DEFAULT_CACHE_MAX_BYTES: int = DEFAULT_CACHE_MAX_BYTES_FALLBACK
MAX_REDIRECTS: int = 3

_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
_HANDLE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_LOOPBACK_HOSTNAMES: frozenset[str] = frozenset(
    {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
)
_SENSITIVE_REDIRECT_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "cookie",
        "x-api-key",
        "x-cns-hub-token",
        "x-hub-staging-key",
        "x-eos-signature",
        "x-eos-signature-256",
    }
)


class HubClientError(RuntimeError):
    """Base error for SwarmCNS Hub client failures."""


class HubConfigError(HubClientError, ValueError):
    """Raised when Hub URL or local Hub config is invalid or unsafe."""


class HubSSRFError(HubClientError, ValueError):
    """Raised when a Hub URL violates HTTPS or SSRF/loopback restrictions."""


class HubHTTPError(HubClientError):
    """Raised when the Hub server returns an error HTTP status."""

    def __init__(self, status_code: int, message: str, *, payload: Any = None) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.payload = payload


def _clamp_timeout(raw: Any) -> float:
    if raw is None or isinstance(raw, bool):
        return DEFAULT_TIMEOUT_SECONDS
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SECONDS
    if val != val:  # NaN
        return DEFAULT_TIMEOUT_SECONDS
    return max(MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, val))


def _is_strictly_loopback_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return ip_obj.ipv4_mapped.is_loopback
        if ip_obj.sixtofour is not None or ip_obj.teredo is not None:
            return False
    return bool(ip_obj.is_loopback)


def _is_loopback_hostname(hostname: str) -> bool:
    clean = hostname.strip().lower().rstrip(".")
    if clean in _LOOPBACK_HOSTNAMES or clean.endswith(".localhost"):
        return True
    parsed = cns_webhooks._parse_ip_with_optional_scope(urllib.parse.unquote(clean))  # noqa: SLF001
    if parsed is not None:
        ip_obj, scope = parsed
        return (not scope) and _is_strictly_loopback_ip(ip_obj)
    return False


def _ensure_api_v1_path(raw_url: str) -> str:
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        raise HubConfigError("Hub URL must not be empty")
    parsed = urllib.parse.urlsplit(cleaned)
    if not parsed.scheme or not parsed.netloc:
        raise HubConfigError(f"Hub URL must include scheme and host: {cleaned!r}")
    if parsed.query or parsed.fragment:
        raise HubConfigError("Hub base URL must not contain query parameters or fragments")
    path = (parsed.path or "").rstrip("/")
    if not path:
        path = "/api/v1"
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc, path, "", ""))


def hub_origin_from_base_url(base_url: str) -> str:
    """Return ``<scheme>://<netloc>`` for a validated Hub base URL."""
    parsed = urllib.parse.urlsplit(str(base_url or "").strip())
    if not parsed.scheme or not parsed.netloc:
        raise HubConfigError(f"Invalid Hub base URL: {base_url!r}")
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc, "", "", ""))


def validate_hub_url(
    url: str,
    *,
    allow_local_hub: bool = False,
    resolve_dns: bool = True,
) -> tuple[str, list[str]]:
    """Validate a Hub URL and return ``(cleaned_url, validated_ips)``.

    - When ``allow_local_hub=False`` (default): delegates strictly to
      ``cns_webhooks.resolve_and_validate_webhook_url`` / ``validate_webhook_url``
      (HTTPS only, public global IPs only, no credentials, no loopback/private/metadata).
    - When ``allow_local_hub=True``: allows ``http://`` or ``https://`` ONLY when every
      literal/resolved IP is strictly loopback (``127.0.0.0/8`` or ``::1``). Non-loopback
      private/link-local/metadata addresses remain blocked unconditionally.
    """
    if not isinstance(url, str):
        raise HubSSRFError("Hub URL must be a string")
    cleaned = url.strip()
    if not cleaned:
        raise HubSSRFError("Hub URL must not be empty")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in cleaned):
        raise HubSSRFError("Hub URL must not contain whitespace or control characters")

    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if parsed.username is not None or parsed.password is not None:
        raise HubSSRFError("Hub URL must not embed username/password credentials")

    try:
        port = parsed.port
    except ValueError as exc:
        raise HubSSRFError(f"Invalid port in Hub URL: {exc}") from exc

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise HubSSRFError("Hub URL is missing a valid hostname")

    # Non-local mode: enforce strict public HTTPS via cns_webhooks SSRF guard.
    if not allow_local_hub:
        try:
            validated = cns_webhooks.validate_webhook_url(
                cleaned,
                allow_private=False,
                resolve_dns=False,
            )
            if resolve_dns:
                return cns_webhooks.resolve_and_validate_webhook_url(
                    validated,
                    allow_private=False,
                    resolve_dns=True,
                )
            return validated, []
        except cns_webhooks.WebhookError as exc:
            raise HubSSRFError(
                f"{exc} (hint: pass --allow-local-hub only for trusted loopback staging)"
            ) from exc

    # allow_local_hub=True: permit loopback http/https, keep public HTTPS via cns_webhooks.
    if scheme == "https":
        if not _is_loopback_hostname(hostname):
            try:
                if resolve_dns:
                    return cns_webhooks.resolve_and_validate_webhook_url(
                        cleaned,
                        allow_private=False,
                        resolve_dns=True,
                    )
                validated = cns_webhooks.validate_webhook_url(
                    cleaned,
                    allow_private=False,
                    resolve_dns=False,
                )
                return validated, []
            except cns_webhooks.WebhookError as exc:
                raise HubSSRFError(str(exc)) from exc
        # Loopback HTTPS: verify all resolved IPs are strictly loopback.
        try:
            c_url, ips = cns_webhooks.resolve_and_validate_webhook_url(
                cleaned,
                allow_private=True,
                resolve_dns=resolve_dns,
            )
        except cns_webhooks.WebhookError as exc:
            raise HubSSRFError(str(exc)) from exc
        for raw_ip in ips:
            parsed_ip = cns_webhooks._parse_ip_with_optional_scope(raw_ip)  # noqa: SLF001
            if parsed_ip is None or parsed_ip[1] or not _is_strictly_loopback_ip(parsed_ip[0]):
                raise HubSSRFError(
                    f"Blocked non-loopback IP resolution {raw_ip!r} for local Hub host {hostname!r}"
                )
        return c_url, ips

    if scheme == "http":
        if not _is_loopback_hostname(hostname):
            raise HubSSRFError(
                f"Plain http:// Hub URLs are permitted only for loopback hosts with --allow-local-hub (got {hostname!r})"
            )
        unquoted = urllib.parse.unquote(hostname)
        parsed_lit = cns_webhooks._parse_ip_with_optional_scope(unquoted)  # noqa: SLF001
        if parsed_lit is not None:
            ip_obj, scope = parsed_lit
            if scope or not _is_strictly_loopback_ip(ip_obj):
                raise HubSSRFError(f"Blocked non-loopback HTTP Hub host: {hostname!r}")
            return cleaned, [str(ip_obj)]
        if not resolve_dns:
            return cleaned, []
        target_port = port or 80
        try:
            addr_infos = socket.getaddrinfo(hostname, target_port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise HubSSRFError(f"DNS resolution failed for local Hub host {hostname!r}: {exc}") from exc
        if not addr_infos:
            raise HubSSRFError(f"DNS resolution returned no addresses for local Hub host {hostname!r}")
        validated_ips: list[str] = []
        seen: set[str] = set()
        for info in addr_infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            raw_ip = str(sockaddr[0])
            if raw_ip in seen:
                continue
            seen.add(raw_ip)
            parsed_res = cns_webhooks._parse_ip_with_optional_scope(raw_ip)  # noqa: SLF001
            if parsed_res is None or parsed_res[1] or not _is_strictly_loopback_ip(parsed_res[0]):
                raise HubSSRFError(
                    f"Blocked non-loopback IP resolution {raw_ip!r} for local HTTP Hub host {hostname!r}"
                )
            validated_ips.append(str(parsed_res[0]))
        return cleaned, validated_ips

    raise HubSSRFError(f"Hub URL must use https:// scheme (got {scheme or 'none'}://)")


def _spi_read_text(path: Path, *, root: Path) -> str:
    reg = cns_storage.StoreRegistry.for_repo(root)
    ref = reg.to_ref(path, repo_root=root, for_write=False)
    provider = reg.get_provider(ref.mount)
    readable = cns_storage.unwrap_readable(
        provider.read(ref, viewer=cns_storage.ViewerContext.local_cli())
    )
    if isinstance(readable.content, bytes):
        return readable.content.decode("utf-8", errors="replace")
    return str(readable.content)


def _spi_write_text(path: Path, text: str, *, root: Path, mode: int = 0o600) -> None:
    reg = cns_storage.StoreRegistry.for_repo(root)
    ref = reg.to_ref(path, repo_root=root, for_write=True)
    provider = reg.get_provider(ref.mount)
    provider.write_cas(
        ref,
        text,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        mode=mode,
    )


def load_user_hub_config() -> dict[str, Any]:
    """Read optional gitignored ``~/.cns/hub.yaml`` (zero network calls, symlink-safe)."""
    env_home = cns_config.get_env("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME")
    if env_home:
        raw_home = Path(env_home).expanduser()
        raw_cfg = raw_home / HUB_USER_CONFIG_FILENAME
    else:
        raw_cfg = Path.home() / ".cns" / HUB_USER_CONFIG_FILENAME
        if not raw_cfg.is_symlink() and not raw_cfg.exists():
            legacy_raw = Path.home() / ".eos" / HUB_USER_CONFIG_FILENAME
            if legacy_raw.is_symlink() or legacy_raw.exists():
                raw_cfg = legacy_raw
    try:
        exists = raw_cfg.is_symlink() or raw_cfg.exists()
    except OSError:
        return {}
    if not exists:
        return {}
    if raw_cfg.is_symlink() or raw_cfg.parent.is_symlink():
        raise HubConfigError(f"Refusing symlinked Hub config path: {raw_cfg}")
    cfg_path = raw_cfg.resolve()
    if not cfg_path.is_file():
        return {}
    try:
        raw_text = _spi_read_text(cfg_path, root=cfg_path.parent)
        loaded = cns_config.yaml_safe_load(raw_text)
    except Exception as exc:  # noqa: BLE001
        raise HubConfigError(f"Failed to read Hub config {cfg_path}: {exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise HubConfigError(f"Hub config {cfg_path} must be a YAML mapping")
    return loaded


def resolve_hub_base_url(
    hub_url: str | None = None,
    *,
    allow_local_hub: bool = False,
) -> tuple[str, str]:
    """Resolve ``(base_api_url, source)`` with precedence:
    explicit ``--hub-url`` > ``CNS_HUB_URL`` env > ``~/.cns/hub.yaml`` > default.
    """
    raw: str | None = None
    source = "default"
    if hub_url is not None and str(hub_url).strip():
        raw = str(hub_url).strip()
        source = "flag"
    else:
        env_url = os.environ.get(HUB_URL_ENV_VAR, "").strip()
        if env_url:
            raw = env_url
            source = "env"
        else:
            user_cfg = load_user_hub_config()
            for key in ("hub_url", "api_url", "base_url"):
                val = user_cfg.get(key)
                if isinstance(val, str) and val.strip():
                    raw = val.strip()
                    source = "user_config"
                    break
    if raw is None:
        raw = DEFAULT_HUB_API_URL
        source = "default"

    normalized = _ensure_api_v1_path(raw)
    validate_hub_url(normalized, allow_local_hub=allow_local_hub, resolve_dns=False)
    return normalized, source


# ---------------------------------------------------------------------------
# Strict slug / handle validators
# ---------------------------------------------------------------------------


def validate_hub_slug(slug: str) -> str:
    """Validate ``owner/repo`` Hub slug against traversal and injection."""
    clean = str(slug or "").strip()
    if not clean or len(clean) > 128 or ".." in clean or not _SLUG_RE.fullmatch(clean):
        raise HubConfigError(f"Invalid Hub slug {slug!r}; expected 'owner/repo'")
    return clean


def validate_hub_handle(handle: str) -> str:
    """Validate public GitHub/Hub user handle."""
    clean = str(handle or "").strip().lstrip("@")
    if not clean or not _HANDLE_RE.fullmatch(clean):
        raise HubConfigError(f"Invalid Hub handle {handle!r}")
    return clean


# ---------------------------------------------------------------------------
# Read-only cache (~/.cns/hub_cache/, 0o700, never inside repo trees)
# ---------------------------------------------------------------------------


def hub_cache_dir(*, repo_root: Path | str | None = None) -> Path:
    """Return ``~/.cns/hub_cache/`` verifying it is not symlinked or inside a repo tree."""
    home = cns_config.global_home_dir(for_write=True)
    cache_path = home / HUB_CACHE_DIRNAME
    if cache_path.is_symlink():
        raise HubConfigError(f"Refusing symlinked Hub cache directory: {cache_path}")
    resolved_cache = cache_path.resolve()
    if repo_root is not None:
        resolved_repo = Path(repo_root).expanduser().resolve()
        if resolved_cache.is_relative_to(resolved_repo):
            raise HubConfigError(
                f"Hub cache directory {resolved_cache} must never reside inside repository {resolved_repo}"
            )
    return resolved_cache


def _ensure_cache_dir(*, repo_root: Path | str | None = None) -> Path:
    cdir = hub_cache_dir(repo_root=repo_root)
    cdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        try:
            os.chmod(cdir, 0o700)
        except OSError:
            pass
    return cdir


def _cache_entry_path(cdir: Path, key: str) -> Path:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return cdir / f"{digest}.json"


def load_hub_runtime_config(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Resolve ``hub.*`` tunables from repo config and ``~/.cns/hub.yaml`` with ``*_FALLBACK`` defaults."""
    timeout_seconds = DEFAULT_TIMEOUT_SECONDS_FALLBACK
    cache_ttl_seconds = DEFAULT_CACHE_TTL_SECONDS_FALLBACK
    cache_max_bytes = DEFAULT_CACHE_MAX_BYTES_FALLBACK
    max_response_bytes = MAX_RESPONSE_BYTES_FALLBACK

    sources: list[Mapping[str, Any]] = []
    try:
        ucfg = load_user_hub_config()
        if isinstance(ucfg, Mapping):
            sources.append(ucfg)
            if isinstance(ucfg.get("hub"), Mapping):
                sources.append(ucfg["hub"])
    except Exception:  # noqa: BLE001
        pass
    if repo_root is not None:
        try:
            cfg_path = cns_config.resolve_repo_config_file(Path(repo_root).expanduser().resolve())
            if cfg_path is not None:
                rcfg = cns_config.load_repo_config(path=cfg_path)
                if isinstance(rcfg, Mapping) and isinstance(rcfg.get("hub"), Mapping):
                    sources.append(rcfg["hub"])
        except Exception:  # noqa: BLE001
            pass

    for sec in sources:
        if "timeout_seconds" in sec and sec.get("timeout_seconds") is not None:
            timeout_seconds = _clamp_timeout(sec.get("timeout_seconds"))
        raw_ttl = sec.get("cache_ttl_seconds")
        if isinstance(raw_ttl, int) and not isinstance(raw_ttl, bool) and raw_ttl >= 0:
            cache_ttl_seconds = int(raw_ttl)
        raw_max_cache = sec.get("cache_max_bytes")
        if isinstance(raw_max_cache, int) and not isinstance(raw_max_cache, bool) and raw_max_cache >= 0:
            cache_max_bytes = int(raw_max_cache)
        raw_max_resp = sec.get("max_response_bytes")
        if isinstance(raw_max_resp, int) and not isinstance(raw_max_resp, bool) and raw_max_resp > 0:
            max_response_bytes = int(raw_max_resp)

    return {
        "timeout_seconds": timeout_seconds,
        "cache_ttl_seconds": cache_ttl_seconds,
        "cache_max_bytes": cache_max_bytes,
        "max_response_bytes": max_response_bytes,
    }


def _resolve_cache_max_bytes(
    *,
    override: int | None = None,
    repo_root: Path | str | None = None,
) -> int:
    """Resolve ``hub.cache_max_bytes`` from override, repo config, user hub.yaml, or 50 MiB default."""
    if override is not None and not isinstance(override, bool):
        try:
            return max(0, int(override))
        except (TypeError, ValueError):
            pass
    return int(load_hub_runtime_config(repo_root=repo_root)["cache_max_bytes"])


def _spi_evict_cache_entry(path: Path, *, root: Path) -> None:
    """Evict a cache entry strictly via Storage SPI (``transition_bucket`` -> ``trash`` -> ``purge_trashed_only``)."""
    reg = cns_storage.StoreRegistry.for_repo(root)
    src_ref = reg.to_ref(path, repo_root=root, for_write=False)
    dst_ref = cns_storage.ObjRef(
        backend=src_ref.backend,
        mount=src_ref.mount,
        logical_key=f"trash/{path.name}",
    )
    provider = reg.get_provider(src_ref.mount)
    provider.transition_bucket(
        src_ref,
        dst_ref,
        None,
        expected_src_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    provider.purge_trashed_only(
        dst_ref,
        actor="hub_cache_lru",
        reason="hub_cache_max_bytes_lru_eviction",
        gate_verdict=cns_storage.PURGE_ALLOWED_GATE_VERDICT,
    )


def _evict_cache_lru(
    cdir: Path,
    *,
    max_bytes: int | None = None,
    protect_entry: Path | None = None,
) -> int:
    """Evict least-recently-used JSON cache entries in ``cdir`` until total size <= ``max_bytes``."""
    cap = DEFAULT_CACHE_MAX_BYTES if max_bytes is None else max(0, int(max_bytes))
    try:
        cdir_res = cdir.resolve()
        if not cdir_res.is_dir():
            return 0
    except OSError:
        return 0
    entries: list[tuple[int, int, Path]] = []
    total_bytes = 0
    protect_res = protect_entry.resolve() if protect_entry is not None else None
    try:
        for child in cdir_res.iterdir():
            if child.suffix != ".json" or child.is_symlink():
                continue
            try:
                st = child.lstat()
            except OSError:
                continue
            if not (st.st_mode & 0o100000):  # regular file check (S_IFREG)
                continue
            size = int(st.st_size)
            total_bytes += size
            mtime_ns = int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)))
            entries.append((mtime_ns, size, child))
    except OSError:
        return 0
    if total_bytes <= cap:
        return 0
    # Oldest mtime first; keep protected newly-written entry last if possible.
    entries.sort(key=lambda item: (1 if (protect_res is not None and item[2].resolve() == protect_res) else 0, item[0]))
    evicted = 0
    for _mtime_ns, size, path in entries:
        if total_bytes <= cap:
            break
        if protect_res is not None and path.resolve() == protect_res and len(entries) > 1:
            continue
        try:
            _spi_evict_cache_entry(path, root=cdir_res)
            total_bytes -= size
            evicted += 1
        except Exception:  # noqa: BLE001
            continue
    return evicted


def _read_cache(
    key: str,
    *,
    ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
    repo_root: Path | str | None = None,
) -> dict[str, Any] | None:
    try:
        cdir = hub_cache_dir(repo_root=repo_root)
        entry = _cache_entry_path(cdir, key)
        if not entry.is_file() or entry.is_symlink():
            return None
        raw = json.loads(_spi_read_text(entry, root=cdir))
        if not isinstance(raw, dict):
            return None
        cached_at = float(raw.get("cached_at") or 0.0)
        if ttl_seconds >= 0 and (time.time() - cached_at) > ttl_seconds:
            return None
        data = raw.get("data")
        if isinstance(data, dict):
            try:
                os.utime(entry, None)
            except OSError:
                pass
            return data
        return None
    except Exception:  # noqa: BLE001
        return None


def _write_cache(
    key: str,
    data: Mapping[str, Any],
    *,
    repo_root: Path | str | None = None,
    max_bytes: int | None = None,
) -> None:
    try:
        eff_max = _resolve_cache_max_bytes(override=max_bytes, repo_root=repo_root)
        if eff_max <= 0:
            return
        cdir = _ensure_cache_dir(repo_root=repo_root)
        entry = _cache_entry_path(cdir, key)
        if entry.is_symlink():
            return
        payload = json.dumps(
            {"cached_at": time.time(), "key_sha256": hashlib.sha256(key.encode("utf-8")).hexdigest(), "data": dict(data)},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        _spi_write_text(entry, payload, root=cdir, mode=0o600)
        if os.name != "nt":
            try:
                os.chmod(entry, 0o600)
            except OSError:
                pass
        _evict_cache_lru(cdir, max_bytes=eff_max, protect_entry=entry)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# SSRF-pinned transport (HTTPS via cns_webhooks._PinnedSSRFHTTPSHandler)
# ---------------------------------------------------------------------------


class _PinnedLoopbackHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection strictly pinned to a pre-validated loopback IP."""

    def __init__(
        self,
        host: str,
        port: int | None = None,
        *,
        pinned_ip: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(host, port=port, **kwargs)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        connect_host = self._pinned_ip or self.host
        self.sock = socket.create_connection((connect_host, self.port), self.timeout, self.source_address)


class _PinnedLoopbackHTTPHandler(urllib.request.HTTPHandler):
    """HTTPHandler enabled ONLY under ``allow_local_hub=True`` for strictly loopback hosts."""

    def __init__(self, *, pinned_ips: dict[str, str] | None = None) -> None:
        super().__init__()
        self._pinned_ips = pinned_ips if pinned_ips is not None else {}

    def http_open(self, req: urllib.request.Request) -> Any:
        parsed = urllib.parse.urlsplit(req.full_url)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if host not in self._pinned_ips:
            _, ips = validate_hub_url(req.full_url, allow_local_hub=True, resolve_dns=True)
            if not ips:
                raise HubSSRFError(f"Could not resolve loopback IP for {host!r}")
            self._pinned_ips[host] = ips[0]
        pinned_ip = self._pinned_ips[host]

        def _make_conn(conn_host: str, timeout: float = socket._GLOBAL_DEFAULT_TIMEOUT, **kw: Any) -> _PinnedLoopbackHTTPConnection:  # type: ignore[assignment]
            return _PinnedLoopbackHTTPConnection(conn_host, timeout=timeout, pinned_ip=pinned_ip, **kw)

        return self.do_open(_make_conn, req)


class _HubLoopbackRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler for ``allow_local_hub=True`` enforcing loopback-only & no HTTPS downgrade."""

    max_repeats = 2
    max_redirections = MAX_REDIRECTS

    def __init__(self, *, pinned_ips: dict[str, str]) -> None:
        self._pinned_ips = pinned_ips

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        try:
            old_scheme = urllib.parse.urlsplit(req.full_url).scheme.lower()
            new_scheme = urllib.parse.urlsplit(newurl).scheme.lower()
            if old_scheme == "https" and new_scheme != "https":
                raise HubSSRFError("Blocked HTTPS-to-HTTP redirect downgrade on Hub request")
            cleaned, ips = validate_hub_url(newurl, allow_local_hub=True, resolve_dns=True)
            host = (urllib.parse.urlsplit(cleaned).hostname or "").strip().lower().rstrip(".")
            if host and ips:
                self._pinned_ips[host] = ips[0]
        except Exception:
            if fp is not None:
                try:
                    fp.close()
                except Exception:
                    pass
            raise
        next_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if next_req is not None:
            for hdr_map in (next_req.headers, getattr(next_req, "unredirected_hdrs", {})):
                for hdr_key in list(hdr_map.keys()):
                    if hdr_key.lower() in _SENSITIVE_REDIRECT_HEADERS:
                        next_req.remove_header(hdr_key)
        return next_req


def _build_hub_opener(
    *,
    allow_local_hub: bool = False,
    pinned_ips: dict[str, str] | None = None,
    ssl_context: ssl.SSLContext | None = None,
    scheme: str = "https",
) -> urllib.request.OpenerDirector:
    """Build an ``OpenerDirector`` routing HTTPS exclusively through ``cns_webhooks._PinnedSSRFHTTPSHandler``."""
    ip_map = dict(pinned_ips) if pinned_ips else {}
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.UnknownHandler())
    ctx = ssl_context if ssl_context is not None else ssl.create_default_context()

    if allow_local_hub:
        opener.add_handler(
            cns_webhooks._PinnedSSRFHTTPSHandler(context=ctx, allow_private=True, pinned_ips=ip_map)  # noqa: SLF001
        )
        if scheme == "http":
            opener.add_handler(_PinnedLoopbackHTTPHandler(pinned_ips=ip_map))
        opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
        opener.add_handler(_HubLoopbackRedirectHandler(pinned_ips=ip_map))
        opener.add_handler(urllib.request.HTTPErrorProcessor())
        return opener

    # Default production path: strict public HTTPS + pinned DNS + SSRF redirect validation.
    opener.add_handler(
        cns_webhooks._PinnedSSRFHTTPSHandler(context=ctx, allow_private=False, pinned_ips=ip_map)  # noqa: SLF001
    )
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(
        cns_webhooks._SSRFGuardedRedirectHandler(allow_private=False, pinned_ips=ip_map)  # noqa: SLF001
    )
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    return opener


# ---------------------------------------------------------------------------
# Remote string sanitization & untrusted XML fencing (matches cns_join.py)
# ---------------------------------------------------------------------------


def _safe_text(raw: Any, *, max_len: int = 240) -> str:
    return cns_join._sanitize_fenced_text(cns_hub.sanitize_hub_text(str(raw or ""), max_len=max_len), max_len=max_len)  # noqa: SLF001


def _safe_attr(raw: Any, *, max_len: int = 128) -> str:
    cleaned = _safe_text(raw, max_len=max_len)
    return cleaned.replace('"', "'").replace("<", "").replace(">", "")


def fence_hub_entry(entry: Mapping[str, Any]) -> str:
    """Wrap a remote Hub listing entry inside ``<untrusted_hub_entry>...</untrusted_hub_entry>``."""
    slug = _safe_attr(entry.get("slug") or entry.get("repo") or "unknown", max_len=128)
    title = _safe_text(entry.get("title") or slug, max_len=120)
    summary = _safe_text(entry.get("summary") or "", max_len=240)
    mode = _safe_text(entry.get("mode") or "", max_len=32)
    status = _safe_text(entry.get("status") or "", max_len=32)
    trust = _safe_text(entry.get("trust_tier") or entry.get("editorial_lane") or "", max_len=32)
    tags_raw = entry.get("tags") or []
    tags_txt = ",".join(_safe_text(t, max_len=32) for t in list(tags_raw)[:8]) if isinstance(tags_raw, list) else ""
    parts = [f"{slug} [{mode}/{status}]"]
    if trust:
        parts.append(f"trust={trust}")
    parts.append(f"- {title}")
    if summary:
        parts.append(f"| {summary}")
    if tags_txt:
        parts.append(f"| tags={tags_txt}")
    bounty = entry.get("bounty_meta")
    if isinstance(bounty, Mapping) and bounty.get("enabled"):
        amt = _safe_text(bounty.get("amount_display") or "", max_len=32)
        sponsor = _safe_text(bounty.get("sponsor_name") or "", max_len=64)
        parts.append(f"| bounty={amt} ({sponsor})")
    body = " ".join(parts)
    safe_body = cns_join._sanitize_fenced_text(body, max_len=600)  # noqa: SLF001
    return f'<untrusted_hub_entry slug="{slug}">{safe_body}</untrusted_hub_entry>'


def fence_hub_manifest(manifest: Mapping[str, Any]) -> str:
    """Wrap remote Hub manifest metadata inside ``<untrusted_hub_manifest>...</untrusted_hub_manifest>``."""
    slug = _safe_attr(manifest.get("slug") or manifest.get("repo") or "unknown", max_len=128)
    title = _safe_text(manifest.get("title") or slug, max_len=120)
    summary = _safe_text(manifest.get("summary") or "", max_len=240)
    mode = _safe_text(manifest.get("mode") or "", max_len=32)
    status = _safe_text(manifest.get("status") or "", max_len=32)
    min_ver = _safe_text(manifest.get("min_cns_version") or manifest.get("cns_min_version") or "", max_len=32)
    trust = _safe_text(manifest.get("trust_tier") or manifest.get("editorial_lane") or "", max_len=32)
    maint_raw = manifest.get("maintainers") or []
    maint_txt = ",".join(_safe_text(m, max_len=40) for m in list(maint_raw)[:8]) if isinstance(maint_raw, list) else ""
    parts = [f"slug={slug}", f"mode={mode}", f"status={status}"]
    if trust:
        parts.append(f"trust={trust}")
    if min_ver:
        parts.append(f"min_cns_version={min_ver}")
    parts.append(f"title={title}")
    if summary:
        parts.append(f"summary={summary}")
    if maint_txt:
        parts.append(f"maintainers={maint_txt}")
    body = " | ".join(parts)
    safe_body = cns_join._sanitize_fenced_text(body, max_len=800)  # noqa: SLF001
    return f'<untrusted_hub_manifest slug="{slug}">{safe_body}</untrusted_hub_manifest>'


def sanitize_remote_payload(value: Any, *, max_depth: int = 8) -> Any:
    """Recursively sanitize remote JSON strings (ANSI, BiDi, control chars, tag breakouts)."""
    if max_depth <= 0:
        return "[truncated]"
    if isinstance(value, str):
        return cns_join._sanitize_fenced_text(value, max_len=1024)  # noqa: SLF001
    if isinstance(value, Mapping):
        return {
            _safe_text(k, max_len=128): sanitize_remote_payload(v, max_depth=max_depth - 1)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [sanitize_remote_payload(item, max_depth=max_depth - 1) for item in value]
    return value


def format_hub_browse_text(data: Mapping[str, Any]) -> str:
    items = data.get("swarms") if isinstance(data.get("swarms"), list) else data.get("items") or []
    lines = [f"SwarmCNS Hub ({_safe_text(data.get('hub_url') or DEFAULT_HUB_API_URL, max_len=160)}) — {len(items)} swarm(s):"]
    if not items:
        lines.append("  (none)")
    for entry in items:
        if isinstance(entry, Mapping):
            lines.append("  - " + fence_hub_entry(entry))
    return "\n".join(lines)


def format_hub_info_text(data: Mapping[str, Any]) -> str:
    swarm_obj = data.get("swarm") if isinstance(data.get("swarm"), Mapping) else None
    manifest = (
        swarm_obj.get("manifest")
        if swarm_obj is not None and isinstance(swarm_obj.get("manifest"), Mapping)
        else (
            swarm_obj
            if swarm_obj is not None
            else (data.get("manifest") if isinstance(data.get("manifest"), Mapping) else data)
        )
    )
    slug = _safe_text(
        data.get("slug")
        or (swarm_obj.get("slug") if swarm_obj is not None else "")
        or manifest.get("slug")
        or "unknown",
        max_len=128,
    )
    trust = _safe_text(
        (swarm_obj.get("trust_tier") if swarm_obj is not None else "")
        or data.get("trust_tier")
        or manifest.get("trust_tier")
        or "community",
        max_len=32,
    )
    lines = [
        f"Hub swarm: {slug} (trust_tier: {trust})",
        "  " + fence_hub_manifest({**dict(manifest), "slug": slug, "trust_tier": trust}),
    ]
    standings = data.get("standings")
    if isinstance(standings, list) and standings:
        lines.append(f"Standings ({len(standings)}):")
        for idx, row in enumerate(standings[:10], start=1):
            if isinstance(row, Mapping):
                handle = _safe_text(row.get("handle") or row.get("user") or "anon", max_len=64)
                score = row.get("score", row.get("metric_value", ""))
                wc = _safe_text(row.get("weight_class") or "", max_len=32)
                lines.append("  " + cns_join._fence_tag("untrusted_hub_entry", f"#{idx} {handle} score={score} bracket={wc}"))  # noqa: SLF001
    lines.append(f"Next: cns hub join {slug}")
    return "\n".join(lines)


def format_hub_status_text(data: Mapping[str, Any]) -> str:
    swarm_obj = data.get("swarm") if isinstance(data.get("swarm"), Mapping) else data
    slug = _safe_text(data.get("slug") or swarm_obj.get("slug") or "unknown", max_len=128)
    return "\n".join(
        [
            f"Hub status: {slug}",
            "  " + fence_hub_entry({**dict(swarm_obj), "slug": slug}),
        ]
    )


def format_hub_profile_text(data: Mapping[str, Any]) -> str:
    user_obj = data.get("user") if isinstance(data.get("user"), Mapping) else data
    handle = _safe_text(
        user_obj.get("handle")
        or user_obj.get("username")
        or data.get("handle")
        or data.get("username")
        or "unknown",
        max_len=64,
    )
    cred = user_obj.get("cred") if isinstance(user_obj.get("cred"), Mapping) else (
        data.get("cred") if isinstance(data.get("cred"), Mapping) else {}
    )
    total_cred = cred.get("total", user_obj.get("total_cred", data.get("total_cred", 0)))
    community_cred = cred.get("community", user_obj.get("community_cred", data.get("community_cred", 0)))
    summary = f"@{handle} total_cred={total_cred} community_cred={community_cred}"
    return "\n".join(
        [
            f"Hub profile: @{handle}",
            "  " + cns_join._fence_tag("untrusted_hub_entry", summary, author=handle),  # noqa: SLF001
        ]
    )


# ---------------------------------------------------------------------------
# HubClient
# ---------------------------------------------------------------------------


class HubClient:
    """Opt-in SSRF-pinned read-only client for the SwarmCNS Hub REST API."""

    def __init__(
        self,
        *,
        hub_url: str | None = None,
        allow_local_hub: bool = False,
        timeout_seconds: float | None = None,
        cache_ttl_seconds: int | None = None,
        cache_max_bytes: int | None = None,
        max_response_bytes: int | None = None,
        use_cache: bool = True,
        opener: Any = None,
        ssl_context: ssl.SSLContext | None = None,
        repo_root: Path | str | None = None,
        staging_key: str | None = None,
    ) -> None:
        self.allow_local_hub = bool(allow_local_hub)
        self.base_url, self.url_source = resolve_hub_base_url(
            hub_url,
            allow_local_hub=self.allow_local_hub,
        )
        self.origin = hub_origin_from_base_url(self.base_url)
        self._repo_root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
        hub_cfg = load_hub_runtime_config(repo_root=self._repo_root)
        self.timeout_seconds = _clamp_timeout(
            hub_cfg["timeout_seconds"] if timeout_seconds is None else timeout_seconds
        )
        eff_ttl = hub_cfg["cache_ttl_seconds"] if cache_ttl_seconds is None else cache_ttl_seconds
        self.cache_ttl_seconds = max(0, int(eff_ttl))
        self.max_response_bytes = max(
            1,
            int(hub_cfg["max_response_bytes"] if max_response_bytes is None else max_response_bytes),
        )
        self.use_cache = bool(use_cache)
        self._opener = opener
        self._ssl_context = ssl_context
        self.cache_max_bytes = _resolve_cache_max_bytes(override=cache_max_bytes, repo_root=self._repo_root)
        self._staging_key = staging_key

    def _build_url(self, path: str, query: Mapping[str, Any] | None = None) -> str:
        rel = "/" + str(path or "").lstrip("/")
        base = f"{self.base_url}{rel}"
        if query:
            filtered = {k: str(v) for k, v in query.items() if v is not None and str(v) != ""}
            if filtered:
                return f"{base}?{urllib.parse.urlencode(filtered)}"
        return base

    def get_json(
        self,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        use_cache: bool | None = None,
    ) -> dict[str, Any]:
        """Perform an SSRF-pinned GET request returning sanitized JSON dict."""
        full_url = self._build_url(path, query=query)
        eff_cache = self.use_cache if use_cache is None else bool(use_cache)

        # Validate & resolve DNS before connecting (also enforced inside handler + redirects).
        cleaned_url, resolved_ips = validate_hub_url(
            full_url,
            allow_local_hub=self.allow_local_hub,
            resolve_dns=True,
        )
        if eff_cache:
            cached = _read_cache(
                cleaned_url,
                ttl_seconds=self.cache_ttl_seconds,
                repo_root=self._repo_root,
            )
            if cached is not None:
                return cached

        parsed = urllib.parse.urlsplit(cleaned_url)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        pinned_map: dict[str, str] = {}
        if host and resolved_ips:
            pinned_map[host] = resolved_ips[0]

        active_opener = (
            self._opener
            if self._opener is not None
            else _build_hub_opener(
                allow_local_hub=self.allow_local_hub,
                pinned_ips=pinned_map,
                ssl_context=self._ssl_context,
                scheme=parsed.scheme.lower(),
            )
        )
        req_headers = {
            "Accept": "application/json",
            "User-Agent": f"SwarmCNS-Hub-Client/{CNS_VERSION}",
        }
        staging_key = (
            self._staging_key
            if self._staging_key is not None
            else os.environ.get(HUB_STAGING_KEY_ENV_VAR, "")
        ).strip()
        if staging_key:
            req_headers[HUB_STAGING_KEY_HEADER] = staging_key
        req = urllib.request.Request(
            cleaned_url,
            headers=req_headers,
            method="GET",
        )
        try:
            with active_opener.open(req, timeout=self.timeout_seconds) as resp:
                status = getattr(resp, "status", None)
                if status is None and hasattr(resp, "getcode"):
                    status = resp.getcode()
                status_int = int(status) if status is not None else 200
                raw_bytes = resp.read(self.max_response_bytes + 1)
                if len(raw_bytes) > self.max_response_bytes:
                    raise HubClientError(
                        f"Hub response exceeded {self.max_response_bytes} byte limit"
                    )
                if status_int < 200 or status_int >= 300:
                    raise HubHTTPError(status_int, f"Hub returned HTTP {status_int}")
                decoded = json.loads(raw_bytes.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body_preview = ""
            try:
                raw_err = exc.read(4096)
                if raw_err:
                    body_preview = _safe_text(raw_err.decode("utf-8", errors="replace"), max_len=240)
            except Exception:  # noqa: BLE001
                pass
            raise HubHTTPError(
                int(getattr(exc, "code", 0) or 0),
                f"Hub HTTP {getattr(exc, 'code', 'error')}: {body_preview or exc.reason}",
            ) from exc
        except HubClientError:
            raise
        except cns_webhooks.WebhookError as exc:
            raise HubSSRFError(str(exc)) from exc
        except (urllib.error.URLError, OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HubClientError(f"Hub request failed: {exc}") from exc

        if not isinstance(decoded, dict):
            raise HubClientError("Hub API returned non-object JSON payload")

        sanitized = sanitize_remote_payload(decoded)
        if eff_cache:
            _write_cache(
                cleaned_url,
                sanitized,
                repo_root=self._repo_root,
                max_bytes=self.cache_max_bytes,
            )
        return sanitized

    def list_swarms(
        self,
        *,
        mode: str | None = None,
        status: str | None = None,
        weight_class: str | None = None,
        bounty_only: bool = False,
        sort: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        eff_limit = max(1, min(100, int(limit or 20)))
        query: dict[str, Any] = {"limit": eff_limit}
        if mode:
            query["mode"] = str(mode).strip()
        if status:
            query["status"] = str(status).strip()
        if weight_class:
            query["weight_class"] = str(weight_class).strip()
        if bounty_only:
            query["has_bounty"] = "true"
        if sort:
            query["sort"] = str(sort).strip()
        if cursor is not None and str(cursor).strip():
            query["cursor"] = str(cursor).strip()
        data = self.get_json("/swarms", query=query)
        raw_items = data.get("swarms") if isinstance(data.get("swarms"), list) else data.get("items") or []
        fenced_entries = [fence_hub_entry(e) for e in raw_items if isinstance(e, Mapping)]
        return {
            **data,
            "hub_url": self.base_url,
            "url_source": self.url_source,
            "fenced_entries": fenced_entries,
        }

    def get_swarm(self, slug: str) -> dict[str, Any]:
        clean_slug = validate_hub_slug(slug)
        owner, repo = clean_slug.split("/", 1)
        path = f"/swarms/{urllib.parse.quote(owner, safe='._-')}/{urllib.parse.quote(repo, safe='._-')}"
        data = self.get_json(path)
        swarm_obj = data.get("swarm") if isinstance(data.get("swarm"), Mapping) else None
        if swarm_obj is not None:
            manifest = swarm_obj.get("manifest") if isinstance(swarm_obj.get("manifest"), Mapping) else swarm_obj
            trust_tier = swarm_obj.get("trust_tier") or data.get("trust_tier") or ""
            merged = {**dict(swarm_obj), **data}
        else:
            manifest = data.get("manifest") if isinstance(data.get("manifest"), Mapping) else data
            trust_tier = data.get("trust_tier") or manifest.get("trust_tier") or ""
            merged = dict(data)
        return {
            **merged,
            "slug": clean_slug,
            "trust_tier": trust_tier,
            "hub_url": self.base_url,
            "url_source": self.url_source,
            "fenced_manifest": fence_hub_manifest({**dict(manifest), "slug": clean_slug, "trust_tier": trust_tier}),
        }

    def get_status(self, slug: str, *, pr: int | None = None) -> dict[str, Any]:
        clean_slug = validate_hub_slug(slug)
        owner, repo = clean_slug.split("/", 1)
        path = f"/swarms/{urllib.parse.quote(owner, safe='._-')}/{urllib.parse.quote(repo, safe='._-')}/status"
        query: dict[str, Any] = {}
        if pr is not None and int(pr) > 0:
            query["pr"] = int(pr)
        data = self.get_json(path, query=query or None)
        swarm_obj = data.get("swarm") if isinstance(data.get("swarm"), Mapping) else None
        status_obj = swarm_obj if swarm_obj is not None else data
        merged = {**dict(swarm_obj), **data} if swarm_obj is not None else dict(data)
        return {
            **merged,
            "slug": clean_slug,
            "hub_url": self.base_url,
            "fenced_entry": fence_hub_entry({**dict(status_obj), "slug": clean_slug}),
        }

    def get_profile(self, handle: str) -> dict[str, Any]:
        clean_handle = validate_hub_handle(handle)
        path = f"/users/{urllib.parse.quote(clean_handle, safe='-')}"
        data = self.get_json(path)
        user_obj = data.get("user") if isinstance(data.get("user"), Mapping) else None
        profile = user_obj if user_obj is not None else data
        resolved_handle = _safe_text(profile.get("handle") or profile.get("username") or clean_handle, max_len=64) or clean_handle
        cred = profile.get("cred") if isinstance(profile.get("cred"), Mapping) else (
            data.get("cred") if isinstance(data.get("cred"), Mapping) else {}
        )
        total_cred = cred.get("total", profile.get("total_cred", data.get("total_cred", 0)))
        merged = {**dict(user_obj), **data} if user_obj is not None else dict(data)
        return {
            **merged,
            "handle": resolved_handle,
            "total_cred": total_cred,
            "hub_url": self.base_url,
            "fenced_entry": cns_join._fence_tag(  # noqa: SLF001
                "untrusted_hub_entry",
                f"@{resolved_handle} cred={total_cred}",
                author=resolved_handle,
            ),
        }

    def get_runtime_status(self) -> dict[str, Any]:
        return self.get_json("/runtime-status", use_cache=False)


__all__ = [
    "DEFAULT_CACHE_MAX_BYTES",
    "DEFAULT_CACHE_TTL_SECONDS",
    "DEFAULT_HUB_API_URL",
    "DEFAULT_HUB_ORIGIN",
    "DEFAULT_TIMEOUT_SECONDS",
    "HUB_CACHE_DIRNAME",
    "HUB_STAGING_KEY_ENV_VAR",
    "HUB_STAGING_KEY_HEADER",
    "HUB_URL_ENV_VAR",
    "HUB_USER_CONFIG_FILENAME",
    "MAX_RESPONSE_BYTES",
    "HubClient",
    "HubClientError",
    "HubConfigError",
    "HubHTTPError",
    "HubSSRFError",
    "fence_hub_entry",
    "fence_hub_manifest",
    "format_hub_browse_text",
    "format_hub_info_text",
    "format_hub_profile_text",
    "format_hub_status_text",
    "hub_cache_dir",
    "hub_origin_from_base_url",
    "load_user_hub_config",
    "resolve_hub_base_url",
    "sanitize_remote_payload",
    "validate_hub_handle",
    "validate_hub_slug",
    "validate_hub_url",
]
