# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Stable Agent-to-Replica Prefix-Cache Affinity Router for SwarmCNS.

Pure Python 3.9+ standard library + sibling SwarmCNS modules (zero direct
network imports, zero raw file I/O). All local config reads route strictly
through ``cns_storage`` / ``cns_storage_git.GitPlainStore``.

Note on naming: ``cns_replica.py`` handles encrypted S3/R2 off-host repository
backups. This module handles inference-pool KV prefix-cache affinity routing
across self-hosted / remote LLM replicas (surfaced under ``cns models pool``).

Security invariants:
- Default egress allows loopback (``127.0.0.0/8``, ``::1``) and public HTTPS only.
- Operator-pinned private-LAN GPU pods (RFC1918 ``10.x``/``172.16.x``/``192.168.x``
  and IPv6 ULA ``fc00::/7``) are permitted ONLY when explicitly pinned in local,
  gitignored, non-symlink ``0o600`` ``.cns-local/models.json``.
- Private-LAN pin keys are unconditionally rejected from tracked YAML, cards,
  and MCP arguments.
- Cloud metadata IPs (``169.254.0.0/16``, ``100.100.100.200/32``, ``fe80::/10``,
  ``fd00:ec2::254/128``) and metadata hostnames remain blocked forever.
- Failover never relaxes egress or private-LAN pin checks.
- Pure 128-state ``evaluate_replica_affinity_route_gate()`` matches
  ``formal/lean/CnsFormal/ReplicaAffinityRouteGateMatrix.lean``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import Any
import urllib.parse

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]

try:
    import cns_secret_patterns
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_secret_patterns  # type: ignore[no-redef]

try:
    import cns_storage
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage  # type: ignore[no-redef]

try:
    import cns_storage_git
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage_git  # type: ignore[no-redef]


MAX_REPLICAS: int = 64
DEFAULT_MAX_SLOTS_FALLBACK: int = 4
MIN_SLOTS: int = 1
MAX_SLOTS: int = 256
CIRCUIT_BREAKER_THRESHOLD_FALLBACK: int = 3
CIRCUIT_BREAKER_COOLDOWN_SECONDS_FALLBACK: float = 60.0
LOCAL_MODELS_REL_KEYS: tuple[str, ...] = (
    ".cns-local/models.json",
    ".eos-local/models.json",
)

LOOPBACK_HOSTNAMES: frozenset[str] = frozenset({
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
})

CLOUD_METADATA_HOSTNAMES: frozenset[str] = frozenset({
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
})

CLOUD_METADATA_CIDRS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)

PRIVATE_LAN_CIDRS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
)

CGNAT_CIDR = ipaddress.ip_network("100.64.0.0/10")

HEALTH_STATES: tuple[str, ...] = ("healthy", "degraded", "circuit_open")

REPLICA_AFFINITY_ROUTE_GATE_DECISIONS: tuple[str, ...] = (
    "route_primary_sticky",
    "failover_secondary_healthy",
    "deny_empty_pool",
    "deny_egress_noncompliant",
    "deny_unpinned_private_lan",
    "deny_no_healthy_capacity",
)

FORBIDDEN_UNTRUSTED_LAN_PIN_KEYS: frozenset[str] = frozenset({
    "allow_private_lan_replicas",
    "allowed_lan_cidrs",
    "allowed_lan_hosts",
    "allow_insecure_lan_http",
    "lan_pin",
    "private_lan_replicas",
})

SAFE_REPLICA_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_ENV_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
LOCAL_ONLY_PROVIDERS: frozenset[str] = frozenset({
    "local",
    "ollama",
    "lmstudio",
    "vllm",
    "sglang",
    "llamacpp",
})


class ReplicaRouterError(ValueError):
    """Raised when replica pool configuration or routing violates invariants."""

    def __init__(self, message: str, *, code: str = "replica_router_error") -> None:
        super().__init__(message)
        self.code = code


class ReplicaSecurityError(ReplicaRouterError, PermissionError):
    """Raised when a replica endpoint or pin source violates egress/LAN/metadata policy."""


def evaluate_replica_affinity_route_gate(
    pool_nonempty: bool,
    primary_healthy: bool,
    primary_circuit_closed: bool,
    primary_slots_free: bool,
    fallback_healthy_available: bool,
    egress_compliant: bool,
    lan_pin_authorized: bool,
) -> str:
    """Pure 128-state (7-boolean) decision gate for replica prefix-cache affinity routing.

    Matches ``formal/lean/CnsFormal/ReplicaAffinityRouteGateMatrix.lean`` (128 states).

    Invariants:
    - Empty pool always returns ``deny_empty_pool``.
    - Egress violation always returns ``deny_egress_noncompliant`` (never relaxed on failover).
    - Unpinned private LAN always returns ``deny_unpinned_private_lan``.
    - Primary is selected stickily iff valid + healthy + circuit closed + slots free.
    - Failover selects a healthy secondary only when egress and LAN pin checks pass.
    """
    if not pool_nonempty:
        return "deny_empty_pool"
    if not egress_compliant:
        return "deny_egress_noncompliant"
    if not lan_pin_authorized:
        return "deny_unpinned_private_lan"
    if primary_healthy and primary_circuit_closed and primary_slots_free:
        return "route_primary_sticky"
    if fallback_healthy_available:
        return "failover_secondary_healthy"
    return "deny_no_healthy_capacity"


@dataclass(frozen=True)
class LocalLanPinConfig:
    """Operator-pinned private-LAN opt-in loaded strictly from ``0o600`` ``.cns-local/models.json``."""

    allow_private_lan_replicas: bool = False
    allowed_lan_cidrs: tuple[str, ...] = ()
    allowed_lan_hosts: tuple[str, ...] = ()
    source_path: str = ""
    mode_ok: bool = False
    reason: str = ""

    def parsed_networks(self) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for raw in self.allowed_lan_cidrs:
            try:
                net = ipaddress.ip_network(raw, strict=False)
            except ValueError:
                continue
            if _network_overlaps_metadata(net):
                continue
            nets.append(net)
        return tuple(nets)

    def allows_ip_or_host(
        self,
        hostname: str,
        ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None,
    ) -> bool:
        if not self.allow_private_lan_replicas or not self.mode_ok:
            return False
        norm_host = str(hostname or "").strip().lower().rstrip(".")
        if ip_obj is not None:
            if is_cloud_metadata_ip(ip_obj):
                return False
            if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
                ip_obj = ip_obj.ipv4_mapped
                if is_cloud_metadata_ip(ip_obj):
                    return False
            if not is_private_lan_ip(ip_obj):
                return False
            for net in self.parsed_networks():
                if ip_obj.version == net.version and ip_obj in net:
                    return True
        if norm_host and norm_host in {h.strip().lower().rstrip(".") for h in self.allowed_lan_hosts}:
            return True
        return False


@dataclass(frozen=True)
class ReplicaSpec:
    """Immutable descriptor for one allowlisted inference replica."""

    replica_id: str
    provider: str = "vllm"
    model: str = ""
    base_url: str = "http://127.0.0.1:8000/v1"
    api_key_env: str = ""
    max_slots: int = DEFAULT_MAX_SLOTS_FALLBACK
    allow_insecure_lan_http: bool = False
    cost_tier: str = "zero"
    enabled: bool = True
    pin_source: str = "loopback"
    weight: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)

    def sanitized_dict(self) -> dict[str, Any]:
        return {
            "replica_id": self.replica_id,
            "provider": self.provider,
            "model": self.model,
            "base_url": cns_secret_patterns.redact_url_query_string(self.base_url),
            "api_key_env": self.api_key_env,
            "max_slots": self.max_slots,
            "allow_insecure_lan_http": self.allow_insecure_lan_http,
            "cost_tier": self.cost_tier,
            "enabled": self.enabled,
            "pin_source": self.pin_source,
        }


@dataclass
class ReplicaHealthState:
    """Mutable per-replica health, circuit-breaker, slot, and affinity counters."""

    health: str = "healthy"
    consecutive_failures: int = 0
    circuit_open_until: float = 0.0
    active_slots: int = 0
    sticky_hits: int = 0
    failover_hits: int = 0
    total_routed: int = 0
    total_failures: int = 0


@dataclass(frozen=True)
class ReplicaRouteDecision:
    """Outcome of a single affinity routing call."""

    ok: bool
    decision: str
    replica_id: str = ""
    replica: ReplicaSpec | None = None
    primary_replica_id: str = ""
    affinity_hit: bool = False
    failover: bool = False
    affinity_key_hash: str = ""
    reason: str = ""
    slot_acquired: bool = False


def _unwrap_ip(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return ip_obj.ipv4_mapped
    return ip_obj


_LEGACY_IPV4_PART_RE = re.compile(r"^(?:0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)$")


def _parse_legacy_ipv4_literal(raw: str) -> ipaddress.IPv4Address | None:
    """Pure-stdlib POSIX ``inet_aton`` parser for hex/octal/decimal/short-form IPv4 literals."""
    if not raw or raw.startswith(".") or raw.endswith(".") or ".." in raw:
        return None
    parts = raw.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    vals: list[int] = []
    for part in parts:
        if not _LEGACY_IPV4_PART_RE.fullmatch(part):
            return None
        try:
            if part.startswith(("0x", "0X")):
                val = int(part, 16)
            elif part.startswith("0") and len(part) > 1:
                val = int(part, 8)
            else:
                val = int(part, 10)
        except ValueError:
            return None
        vals.append(val)
    if len(vals) == 1:
        if vals[0] > 0xFFFFFFFF:
            return None
        ip_int = vals[0]
    elif len(vals) == 2:
        if vals[0] > 0xFF or vals[1] > 0xFFFFFF:
            return None
        ip_int = (vals[0] << 24) | vals[1]
    elif len(vals) == 3:
        if vals[0] > 0xFF or vals[1] > 0xFF or vals[2] > 0xFFFF:
            return None
        ip_int = (vals[0] << 24) | (vals[1] << 16) | vals[2]
    else:
        if any(v > 0xFF for v in vals):
            return None
        ip_int = (vals[0] << 24) | (vals[1] << 16) | (vals[2] << 8) | vals[3]
    try:
        return ipaddress.IPv4Address(ip_int)
    except ValueError:
        return None


def _parse_ip(raw_host: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, str] | None:
    clean = str(raw_host or "").strip()
    if clean.startswith("[") and clean.endswith("]"):
        clean = clean[1:-1]
    if not clean:
        return None
    scope = ""
    if "%" in clean:
        clean, scope = clean.split("%", 1)
    try:
        return ipaddress.ip_address(clean), scope
    except ValueError:
        if not scope:
            legacy_v4 = _parse_legacy_ipv4_literal(clean)
            if legacy_v4 is not None:
                return legacy_v4, ""
        return None


def _network_overlaps_metadata(net: ipaddress.IPv4Network | ipaddress.IPv6Network) -> bool:
    for meta_net in CLOUD_METADATA_CIDRS:
        if net.version == meta_net.version and net.overlaps(meta_net):
            return True
    return False


def is_cloud_metadata_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if ``ip_obj`` (or embedded IPv4-mapped IP) is a cloud metadata / link-local address."""
    unwrapped = _unwrap_ip(ip_obj)
    if unwrapped.is_link_local:
        return True
    for meta_net in CLOUD_METADATA_CIDRS:
        if unwrapped.version == meta_net.version and unwrapped in meta_net:
            return True
    return False


def is_strictly_loopback_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True strictly for loopback addresses (``127.0.0.0/8``, ``::1``, or mapped loopback)."""
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.sixtofour is not None or ip_obj.teredo is not None:
            return False
    return bool(_unwrap_ip(ip_obj).is_loopback)


def is_private_lan_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True for RFC1918 / IPv6 ULA private-LAN addresses (excluding metadata/link-local/loopback)."""
    unwrapped = _unwrap_ip(ip_obj)
    if is_cloud_metadata_ip(unwrapped) or unwrapped.is_loopback:
        return False
    for lan_net in PRIVATE_LAN_CIDRS:
        if unwrapped.version == lan_net.version and unwrapped in lan_net:
            return True
    return False


def reject_untrusted_lan_pin_fields(
    raw_mapping: Mapping[str, Any] | None,
    *,
    source: str = "tracked_config",
) -> None:
    """Fail closed if private-LAN replica opt-in keys appear outside local ``.cns-local/models.json``."""
    if not isinstance(raw_mapping, Mapping):
        return
    clean_source = str(source or "tracked_config").strip()
    if clean_source in ("local_models_json", ".cns-local/models.json", ".eos-local/models.json"):
        return

    def _walk(obj: Any, path: str) -> None:
        if isinstance(obj, Mapping):
            for key, val in obj.items():
                key_s = str(key or "").strip()
                if key_s in FORBIDDEN_UNTRUSTED_LAN_PIN_KEYS:
                    raise ReplicaSecurityError(
                        f"Private-LAN replica pin key {key_s!r} at {path or key_s} is forbidden in {clean_source}; "
                        "configure it strictly in local gitignored 0o600 .cns-local/models.json",
                        code="untrusted_lan_pin_source",
                    )
                _walk(val, f"{path}.{key_s}" if path else key_s)
        elif isinstance(obj, (list, tuple)):
            for idx, item in enumerate(obj):
                _walk(item, f"{path}[{idx}]")

    _walk(raw_mapping, "")


def _check_local_file_mode_0600(path: Path) -> tuple[bool, str]:
    """Verify ``path`` is a regular non-symlink file readable/writable only by its owner."""
    try:
        if path.is_symlink() or path.parent.is_symlink():
            return False, "symlink_refused"
        st = os.lstat(path)
    except OSError:
        return False, "missing"
    if not stat.S_ISREG(st.st_mode):
        return False, "not_regular_file"
    if stat.S_IMODE(st.st_mode) & 0o077:
        return False, f"insecure_permissions_{oct(stat.S_IMODE(st.st_mode))}"
    return True, "ok"


def _read_local_json_via_store(
    repo_root: Path,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> tuple[dict[str, Any], str, bool, str]:
    """Read local ``.cns-local/models.json`` via ``cns_storage`` / ``GitPlainStore`` (zero raw IO)."""
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    if not eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        return {}, "", False, "missing"
    root = Path(repo_root).expanduser().resolve()
    store = cns_storage_git.GitPlainStore(root)
    for rel_key in LOCAL_MODELS_REL_KEYS:
        candidate = root / rel_key
        try:
            exists = candidate.is_symlink() or candidate.exists()
        except OSError:
            exists = False
        if not exists:
            continue
        mode_ok, mode_reason = _check_local_file_mode_0600(candidate)
        if not mode_ok:
            return {}, str(candidate), False, mode_reason
        ref = cns_storage.ObjRef(
            backend=cns_storage.DEFAULT_BACKEND,
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key=rel_key,
        )
        try:
            res = store.read(ref, viewer=eff_viewer)
        except cns_storage.ArtifactNotFoundError:
            continue
        except Exception as exc:  # noqa: BLE001
            return {}, str(candidate), False, f"read_error:{type(exc).__name__}"
        if isinstance(res, cns_storage.Locked):
            return {}, "", False, "missing"
        if not isinstance(res, cns_storage.Readable):
            return {}, str(candidate), False, "unreadable_artifact"
        raw_text = res.content.decode("utf-8", errors="replace") if isinstance(res.content, (bytes, bytearray)) else str(res.content)
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError:
            return {}, str(candidate), False, "invalid_json"
        if not isinstance(parsed, dict):
            return {}, str(candidate), False, "not_json_object"
        return parsed, str(candidate), True, "ok"
    return {}, "", False, "missing"


def load_local_lan_pin_config(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> LocalLanPinConfig:
    """Load private-LAN opt-in policy strictly from gitignored ``0o600`` ``.cns-local/models.json``."""
    data, src_path, mode_ok, reason = _read_local_json_via_store(Path(repo_root), viewer=viewer)
    if not mode_ok or not data:
        return LocalLanPinConfig(
            allow_private_lan_replicas=False,
            allowed_lan_cidrs=(),
            allowed_lan_hosts=(),
            source_path=src_path,
            mode_ok=mode_ok,
            reason=reason,
        )

    pool_section = data.get("replica_pool") if isinstance(data.get("replica_pool"), Mapping) else {}
    allow_lan = bool(
        data.get("allow_private_lan_replicas", pool_section.get("allow_private_lan_replicas", False))
    )
    raw_cidrs = data.get("allowed_lan_cidrs") or pool_section.get("allowed_lan_cidrs") or []
    raw_hosts = data.get("allowed_lan_hosts") or pool_section.get("allowed_lan_hosts") or []

    safe_cidrs: list[str] = []
    if isinstance(raw_cidrs, (list, tuple)):
        for item in raw_cidrs:
            text = str(item or "").strip()
            if not text:
                continue
            try:
                net = ipaddress.ip_network(text, strict=False)
            except ValueError:
                continue
            if _network_overlaps_metadata(net):
                raise ReplicaSecurityError(
                    f"allowed_lan_cidrs entry {text!r} overlaps blocked cloud metadata/link-local space",
                    code="metadata_cidr_blocked",
                )
            safe_cidrs.append(str(net))

    safe_hosts: list[str] = []
    if isinstance(raw_hosts, (list, tuple)):
        for item in raw_hosts:
            host = str(item or "").strip().lower().rstrip(".")
            if not host:
                continue
            if host in CLOUD_METADATA_HOSTNAMES or host.endswith(".internal"):
                raise ReplicaSecurityError(
                    f"allowed_lan_hosts entry {host!r} is a blocked metadata/internal hostname",
                    code="metadata_host_blocked",
                )
            parsed_lit = _parse_ip(host)
            if parsed_lit is not None and is_cloud_metadata_ip(parsed_lit[0]):
                raise ReplicaSecurityError(
                    f"allowed_lan_hosts entry {host!r} is a blocked cloud metadata IP",
                    code="metadata_ip_blocked",
                )
            safe_hosts.append(host)

    return LocalLanPinConfig(
        allow_private_lan_replicas=allow_lan,
        allowed_lan_cidrs=tuple(dict.fromkeys(safe_cidrs)),
        allowed_lan_hosts=tuple(dict.fromkeys(safe_hosts)),
        source_path=src_path,
        mode_ok=True,
        reason="ok",
    )


def validate_replica_endpoint_offline(
    replica: ReplicaSpec,
    *,
    local_lan_pin: LocalLanPinConfig | None = None,
    egress_policy: str = "standard",
    resolved_ips: Sequence[str] = (),
) -> tuple[bool, bool, str]:
    """Validate one replica endpoint offline without performing any network or DNS I/O.

    Returns ``(egress_compliant, lan_pin_authorized, reason)``.
    """
    eff_egress = str(egress_policy or "standard").strip().lower()
    raw_url = str(replica.base_url or "").strip()
    safe_url_for_err = cns_secret_patterns.redact_url_query_string(raw_url)
    if not raw_url:
        if replica.provider == "local":
            return True, True, "builtin_local"
        return False, True, "empty_base_url"
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in raw_url):
        return False, True, "control_chars_in_url"

    try:
        parsed = urllib.parse.urlsplit(raw_url)
    except ValueError:
        return False, True, "malformed_url"

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return False, True, f"credentials_in_url({safe_url_for_err})"

    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return False, True, f"unsupported_scheme({scheme})"

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return False, True, "missing_hostname"

    if hostname in CLOUD_METADATA_HOSTNAMES or hostname.endswith(".internal"):
        return False, False, f"cloud_metadata_host_blocked({hostname})"

    # Inspect resolved IPs if provided by caller (zero DNS inside this module).
    ip_candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    parsed_lit = _parse_ip(urllib.parse.unquote(hostname))
    if parsed_lit is not None:
        if parsed_lit[1]:
            return False, False, "scoped_ipv6_blocked"
        ip_candidates.append(parsed_lit[0])
    for raw_ip in resolved_ips:
        parsed_res = _parse_ip(raw_ip)
        if parsed_res is None or parsed_res[1]:
            return False, False, "invalid_resolved_ip"
        ip_candidates.append(parsed_res[0])

    # Cloud metadata / link-local / CGNAT metadata IPs are blocked unconditionally forever.
    for ip_obj in ip_candidates:
        if is_cloud_metadata_ip(ip_obj):
            return False, False, f"cloud_metadata_ip_blocked({ip_obj})"
        unwrapped = _unwrap_ip(ip_obj)
        if isinstance(unwrapped, ipaddress.IPv4Address) and unwrapped in CGNAT_CIDR:
            return False, False, f"cgnat_ip_blocked({unwrapped})"
        if unwrapped.is_unspecified or unwrapped.is_multicast or unwrapped.is_reserved:
            return False, False, f"reserved_ip_blocked({unwrapped})"

    is_loopback_name = hostname in LOOPBACK_HOSTNAMES or hostname.endswith(".localhost")
    if is_loopback_name or (parsed_lit is not None and is_strictly_loopback_ip(parsed_lit[0])):
        if ip_candidates and not all(is_strictly_loopback_ip(ip) for ip in ip_candidates):
            return False, False, "non_loopback_resolution_for_loopback_host"
        return True, True, "loopback_ok"

    # Check private-LAN case (RFC1918 / IPv6 ULA literal, resolved IP, or pinned LAN hostname).
    has_private_ip = any(is_private_lan_ip(ip) for ip in ip_candidates)
    lan_pin = local_lan_pin if local_lan_pin is not None else LocalLanPinConfig()
    pinned_match = False
    if has_private_ip:
        pinned_match = all(
            (not is_private_lan_ip(ip)) or lan_pin.allows_ip_or_host(hostname, ip)
            for ip in ip_candidates
        )
    elif lan_pin.allows_ip_or_host(hostname, None):
        pinned_match = True

    if has_private_ip:
        if replica.pin_source == "untrusted":
            return True, False, "untrusted_lan_pin_source"
        if not pinned_match:
            return True, False, "unpinned_private_lan_denied"
        if scheme == "http" and not replica.allow_insecure_lan_http:
            return False, True, "insecure_lan_http_not_opted_in"
        return True, True, "private_lan_pinned_ok"

    # Public remote endpoint
    if scheme != "https":
        return False, True, "remote_requires_https"
    if eff_egress == "local_only":
        return False, True, "egress_local_only_blocks_public_remote"
    return True, True, "public_https_ok"


def _jump_consistent_hash(key: int, num_buckets: int) -> int:
    """Lamping & Veach (2014) Jump Consistent Hash: deterministic, uniform, O(ln N)."""
    if num_buckets <= 1:
        return 0
    b = -1
    j = 0
    state = key & 0xFFFFFFFFFFFFFFFF
    while j < num_buckets:
        b = j
        state = (state * 2862933555777941757 + 1) & 0xFFFFFFFFFFFFFFFF
        denom = float((state >> 33) + 1)
        j = int((b + 1) * (2147483648.0 / denom))
    return b


def compute_affinity_key_hash(
    scope_id: str,
    repo_id: str,
    affinity_key: str,
    model_id: str,
) -> tuple[str, int]:
    """Compute canonical SHA-256 hex prefix and 64-bit jump-hash key for ``(scope_id, repo_id, affinity_key, model_id)``."""
    canonical = "\x1f".join(
        (
            str(scope_id or "").strip(),
            str(repo_id or "").strip(),
            str(affinity_key or "").strip(),
            str(model_id or "").strip(),
        )
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).digest()
    key_int = int.from_bytes(digest[:8], "big", signed=False)
    return digest.hex()[:16], key_int


def _secondary_order(primary_idx: int, count: int, key_int: int) -> list[int]:
    """Deterministic permutation of fallback replica indices excluding ``primary_idx``."""
    if count <= 1:
        return []
    scored: list[tuple[bytes, int]] = []
    for idx in range(count):
        if idx == primary_idx:
            continue
        h = hashlib.sha256(f"{key_int}:{idx}".encode("ascii")).digest()
        scored.append((h, idx))
    scored.sort(key=lambda pair: (pair[0], pair[1]))
    return [idx for _h, idx in scored]


class ReplicaPoolRouter:
    """Thread-safe deterministic KV prefix-cache affinity router over ``<= 64`` allowlisted replicas."""

    def __init__(
        self,
        replicas: Sequence[ReplicaSpec],
        *,
        local_lan_pin: LocalLanPinConfig | None = None,
        circuit_breaker_threshold: int = CIRCUIT_BREAKER_THRESHOLD_FALLBACK,
        circuit_breaker_cooldown_seconds: float = CIRCUIT_BREAKER_COOLDOWN_SECONDS_FALLBACK,
    ) -> None:
        if len(replicas) > MAX_REPLICAS:
            raise ReplicaRouterError(
                f"Replica pool size {len(replicas)} exceeds MAX_REPLICAS={MAX_REPLICAS}",
                code="too_many_replicas",
            )
        seen_ids: set[str] = set()
        normalized: list[ReplicaSpec] = []
        for rep in replicas:
            rid = str(rep.replica_id or "").strip()
            if not SAFE_REPLICA_ID_RE.fullmatch(rid):
                raise ReplicaRouterError(f"Invalid replica_id {rid!r}", code="invalid_replica_id")
            if rid in seen_ids:
                raise ReplicaRouterError(f"Duplicate replica_id {rid!r}", code="duplicate_replica_id")
            seen_ids.add(rid)
            if rep.api_key_env and not SAFE_ENV_VAR_RE.fullmatch(rep.api_key_env):
                raise ReplicaRouterError(
                    f"Invalid api_key_env {rep.api_key_env!r} on replica {rid!r}",
                    code="invalid_api_key_env",
                )
            clamped_slots = max(MIN_SLOTS, min(MAX_SLOTS, int(rep.max_slots or DEFAULT_MAX_SLOTS_FALLBACK)))
            normalized.append(
                ReplicaSpec(
                    replica_id=rid,
                    provider=str(rep.provider or "vllm").strip().lower(),
                    model=str(rep.model or "").strip(),
                    base_url=str(rep.base_url or "").strip(),
                    api_key_env=str(rep.api_key_env or "").strip(),
                    max_slots=clamped_slots,
                    allow_insecure_lan_http=bool(rep.allow_insecure_lan_http),
                    cost_tier=str(rep.cost_tier or "zero").strip().lower(),
                    enabled=bool(rep.enabled),
                    pin_source=str(rep.pin_source or "loopback").strip().lower(),
                    weight=max(1, int(rep.weight or 1)),
                    metadata=dict(rep.metadata) if isinstance(rep.metadata, Mapping) else {},
                )
            )
        normalized.sort(key=lambda r: r.replica_id)
        self._replicas: tuple[ReplicaSpec, ...] = tuple(normalized)
        self._by_id: dict[str, ReplicaSpec] = {r.replica_id: r for r in self._replicas}
        self._state: dict[str, ReplicaHealthState] = {r.replica_id: ReplicaHealthState() for r in self._replicas}
        self._local_lan_pin = local_lan_pin if local_lan_pin is not None else LocalLanPinConfig()
        self._cb_threshold = max(1, int(circuit_breaker_threshold or CIRCUIT_BREAKER_THRESHOLD_FALLBACK))
        self._cb_cooldown = max(1.0, float(circuit_breaker_cooldown_seconds or CIRCUIT_BREAKER_COOLDOWN_SECONDS_FALLBACK))
        self._lock = threading.Lock()

    @property
    def replicas(self) -> tuple[ReplicaSpec, ...]:
        return self._replicas

    def _effective_health(self, replica_id: str, now_ts: float) -> tuple[str, bool]:
        st = self._state[replica_id]
        if st.health == "circuit_open":
            if now_ts >= st.circuit_open_until:
                st.health = "degraded"
                st.consecutive_failures = max(0, st.consecutive_failures - 1)
                return "degraded", True
            return "circuit_open", False
        return st.health, True

    def _matching_replicas(self, model_id: str) -> list[ReplicaSpec]:
        want = str(model_id or "").strip()
        enabled = [r for r in self._replicas if r.enabled]
        if not want:
            return enabled
        exact = [r for r in enabled if r.model == want]
        if exact:
            return exact
        return [r for r in enabled if not r.model]

    def route(
        self,
        *,
        scope_id: str = "public",
        repo_id: str = "",
        affinity_key: str = "",
        model_id: str = "",
        egress_policy: str = "standard",
        resolved_ips_by_replica: Mapping[str, Sequence[str]] | None = None,
        acquire_slot: bool = True,
        now_ts: float | None = None,
    ) -> ReplicaRouteDecision:
        """Select a sticky primary replica or deterministic healthy failover preserving egress policy."""
        eff_now = float(now_ts) if now_ts is not None else time.time()
        key_hash, key_int = compute_affinity_key_hash(scope_id, repo_id, affinity_key, model_id)
        pool = self._matching_replicas(model_id)
        if not pool:
            gate = evaluate_replica_affinity_route_gate(
                pool_nonempty=False,
                primary_healthy=False,
                primary_circuit_closed=False,
                primary_slots_free=False,
                fallback_healthy_available=False,
                egress_compliant=True,
                lan_pin_authorized=True,
            )
            return ReplicaRouteDecision(
                ok=False,
                decision=gate,
                affinity_key_hash=key_hash,
                reason="no_enabled_replicas_for_model",
            )

        primary_idx = _jump_consistent_hash(key_int, len(pool))
        primary = pool[primary_idx]
        sec_indices = _secondary_order(primary_idx, len(pool), key_int)

        with self._lock:
            p_ips = tuple((resolved_ips_by_replica or {}).get(primary.replica_id) or ())
            p_egress_ok, p_lan_ok, p_reason = validate_replica_endpoint_offline(
                primary,
                local_lan_pin=self._local_lan_pin,
                egress_policy=egress_policy,
                resolved_ips=p_ips,
            )
            p_health, p_circuit_closed = self._effective_health(primary.replica_id, eff_now)
            p_state = self._state[primary.replica_id]
            p_healthy = p_health == "healthy"
            p_slots_free = p_state.active_slots < primary.max_slots

            # Find best deterministic healthy & policy-compliant fallback (NEVER relax egress or LAN pin!).
            chosen_fb: ReplicaSpec | None = None
            for idx in sec_indices:
                cand = pool[idx]
                c_ips = tuple((resolved_ips_by_replica or {}).get(cand.replica_id) or ())
                c_egress_ok, c_lan_ok, _c_reason = validate_replica_endpoint_offline(
                    cand,
                    local_lan_pin=self._local_lan_pin,
                    egress_policy=egress_policy,
                    resolved_ips=c_ips,
                )
                if not c_egress_ok or not c_lan_ok:
                    continue
                c_health, c_circuit_closed = self._effective_health(cand.replica_id, eff_now)
                c_state = self._state[cand.replica_id]
                if c_health == "healthy" and c_circuit_closed and c_state.active_slots < cand.max_slots:
                    chosen_fb = cand
                    break

            gate = evaluate_replica_affinity_route_gate(
                pool_nonempty=True,
                primary_healthy=p_healthy,
                primary_circuit_closed=p_circuit_closed,
                primary_slots_free=p_slots_free,
                fallback_healthy_available=(chosen_fb is not None),
                egress_compliant=p_egress_ok,
                lan_pin_authorized=p_lan_ok,
            )

            if gate == "route_primary_sticky":
                if acquire_slot:
                    p_state.active_slots += 1
                p_state.sticky_hits += 1
                p_state.total_routed += 1
                return ReplicaRouteDecision(
                    ok=True,
                    decision=gate,
                    replica_id=primary.replica_id,
                    replica=primary,
                    primary_replica_id=primary.replica_id,
                    affinity_hit=True,
                    failover=False,
                    affinity_key_hash=key_hash,
                    reason=p_reason,
                    slot_acquired=acquire_slot,
                )

            if gate == "failover_secondary_healthy" and chosen_fb is not None:
                fb_state = self._state[chosen_fb.replica_id]
                if acquire_slot:
                    fb_state.active_slots += 1
                fb_state.failover_hits += 1
                fb_state.total_routed += 1
                why = f"primary_{p_health}" if p_health != "healthy" else "primary_slots_saturated"
                return ReplicaRouteDecision(
                    ok=True,
                    decision=gate,
                    replica_id=chosen_fb.replica_id,
                    replica=chosen_fb,
                    primary_replica_id=primary.replica_id,
                    affinity_hit=False,
                    failover=True,
                    affinity_key_hash=key_hash,
                    reason=why,
                    slot_acquired=acquire_slot,
                )

            # Denied path
            if gate == "deny_no_healthy_capacity":
                if not p_circuit_closed:
                    why = f"primary_circuit_open"
                elif not p_slots_free:
                    why = "all_healthy_slots_saturated"
                else:
                    why = f"primary_{p_health}_no_healthy_fallback"
            else:
                why = p_reason
            return ReplicaRouteDecision(
                ok=False,
                decision=gate,
                replica_id="",
                replica=None,
                primary_replica_id=primary.replica_id,
                affinity_hit=False,
                failover=False,
                affinity_key_hash=key_hash,
                reason=why,
                slot_acquired=False,
            )

    def release_slot(self, replica_id: str) -> None:
        with self._lock:
            st = self._state.get(replica_id)
            if st is not None and st.active_slots > 0:
                st.active_slots -= 1

    def record_success(self, replica_id: str) -> None:
        with self._lock:
            st = self._state.get(replica_id)
            if st is None:
                return
            st.consecutive_failures = 0
            st.circuit_open_until = 0.0
            st.health = "healthy"

    def record_failure(self, replica_id: str, *, now_ts: float | None = None) -> str:
        eff_now = float(now_ts) if now_ts is not None else time.time()
        with self._lock:
            st = self._state.get(replica_id)
            if st is None:
                return "unknown"
            st.consecutive_failures += 1
            st.total_failures += 1
            if st.consecutive_failures >= self._cb_threshold:
                st.health = "circuit_open"
                st.circuit_open_until = eff_now + self._cb_cooldown
            else:
                st.health = "degraded"
            return st.health

    def status_snapshot(self, *, now_ts: float | None = None) -> dict[str, Any]:
        eff_now = float(now_ts) if now_ts is not None else time.time()
        rows: list[dict[str, Any]] = []
        with self._lock:
            for rep in self._replicas:
                health, cb_closed = self._effective_health(rep.replica_id, eff_now)
                st = self._state[rep.replica_id]
                rows.append(
                    {
                        **rep.sanitized_dict(),
                        "health": health,
                        "circuit_closed": cb_closed,
                        "active_slots": st.active_slots,
                        "sticky_hits": st.sticky_hits,
                        "failover_hits": st.failover_hits,
                        "total_routed": st.total_routed,
                        "total_failures": st.total_failures,
                    }
                )
        return {
            "replica_count": len(rows),
            "max_replicas": MAX_REPLICAS,
            "allow_private_lan_replicas": self._local_lan_pin.allow_private_lan_replicas and self._local_lan_pin.mode_ok,
            "allowed_lan_cidrs": list(self._local_lan_pin.allowed_lan_cidrs),
            "replicas": rows,
        }


def _synthesize_auto_local_replica_specs(
    root: Path,
    data: Mapping[str, Any],
    lan_pin: LocalLanPinConfig,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> list[ReplicaSpec]:
    """Automatically synthesize in-memory loopback/LAN-pinned ReplicaSpecs when no explicit pool exists.

    Enforces:
      - ``scale_advisor.enabled`` is True and ``auto_adapt_mode in ("safe_local", "full")``
      - Kill-switch is clear (fail-closed)
      - Zero remote egress: every candidate passes ``validate_replica_endpoint_offline(..., egress_policy="local_only")``
        with reason in ``("loopback_ok", "private_lan_pinned_ok")`` (cloud metadata / public / unpinned LAN hard-blocked)
      - Returns ``[]`` if fewer than ``local_endpoints_threshold`` (default 2) unique eligible endpoints exist
    """
    try:
        try:
            import cns_scale_advisor  # type: ignore[import-not-found]
        except ImportError:
            from . import cns_scale_advisor  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001 - fail closed if advisor module unavailable
        return []

    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    if not eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        return []
    store = cns_storage_git.GitPlainStore(root)
    if cns_scale_advisor._is_kill_switch_active_safe(root, store, eff_viewer):
        return []
    repo_cfg = cns_scale_advisor._load_repo_config_safe(root, store, eff_viewer)
    sa_cfg = cns_scale_advisor._load_scale_advisor_config(repo_cfg)
    if not sa_cfg.get("enabled", True) or sa_cfg.get("auto_adapt_mode") not in ("safe_local", "full"):
        return []
    min_endpoints = max(2, int(sa_cfg.get("local_endpoints_threshold") or 2))

    # Avoid overriding if user configured plural replica_pools either.
    raw_pools = data.get("replica_pools")
    if (isinstance(raw_pools, Mapping) and len(raw_pools) > 0) or (
        isinstance(raw_pools, list) and len(raw_pools) > 0
    ):
        return []

    seen_endpoints: set[str] = set()
    seen_ids: set[str] = set()
    candidates: list[ReplicaSpec] = []
    for section_key in ("profiles", "endpoints", "local_endpoints", "providers"):
        sec = data.get(section_key)
        if isinstance(sec, Mapping):
            items = [(str(k), v) for k, v in sec.items() if isinstance(v, Mapping)]
        elif isinstance(sec, list):
            items = [(str(i), v) for i, v in enumerate(sec) if isinstance(v, Mapping)]
        else:
            continue
        for item_key, rec in items:
            if rec.get("enabled") is False:
                continue
            base_url = str(rec.get("base_url") or rec.get("endpoint") or rec.get("url") or "").strip()
            if not base_url:
                continue
            try:
                parsed = urllib.parse.urlsplit(base_url)
            except ValueError:
                continue
            parsed_host = (parsed.hostname or "").strip().lower().rstrip(".")
            if not parsed_host:
                continue
            parsed_lit = _parse_ip(urllib.parse.unquote(parsed_host))
            if parsed_host in LOOPBACK_HOSTNAMES or parsed_host.endswith(".localhost") or (
                parsed_lit is not None and is_strictly_loopback_ip(parsed_lit[0])
            ):
                pin_src = "loopback"
            elif (parsed_lit is not None and is_private_lan_ip(parsed_lit[0])) or (
                lan_pin.allow_private_lan_replicas and lan_pin.mode_ok and lan_pin.allows_ip_or_host(parsed_host, None)
            ):
                pin_src = "local_lan_pin" if (lan_pin.allow_private_lan_replicas and lan_pin.mode_ok) else "untrusted"
            else:
                pin_src = "untrusted"

            raw_rid = str(rec.get("replica_id") or rec.get("id") or item_key).strip()
            safe_rid = re.sub(r"[^A-Za-z0-9._-]+", "-", raw_rid).strip("._-")[:64]
            if not safe_rid or not SAFE_REPLICA_ID_RE.fullmatch(safe_rid):
                safe_rid = f"local-{len(candidates) + 1}"
            if safe_rid in seen_ids:
                safe_rid = f"{safe_rid[:56]}-{len(candidates) + 1}"

            api_key_env = str(rec.get("api_key_env") or "").strip()
            if api_key_env and not SAFE_ENV_VAR_RE.fullmatch(api_key_env):
                api_key_env = ""
            spec = ReplicaSpec(
                replica_id=safe_rid,
                provider=str(rec.get("provider") or "vllm").strip().lower(),
                model=str(rec.get("model") or "").strip(),
                base_url=base_url,
                api_key_env=api_key_env,
                max_slots=int(rec.get("max_slots") or DEFAULT_MAX_SLOTS_FALLBACK),
                allow_insecure_lan_http=bool(rec.get("allow_insecure_lan_http", False)),
                cost_tier="zero",
                enabled=True,
                pin_source=pin_src,
                metadata={"source": "auto_adapt_local_affinity"},
            )
            egress_ok, lan_ok, reason = validate_replica_endpoint_offline(
                spec,
                local_lan_pin=lan_pin,
                egress_policy="local_only",
            )
            if not (egress_ok and lan_ok and reason in ("loopback_ok", "private_lan_pinned_ok")):
                continue
            dedup_key = f"{parsed_host}:{parsed.port or ('443' if parsed.scheme.lower() == 'https' else '80')}:{parsed.path.rstrip('/')}"
            if dedup_key in seen_endpoints:
                continue
            seen_endpoints.add(dedup_key)
            seen_ids.add(safe_rid)
            candidates.append(spec)
            if len(candidates) >= MAX_REPLICAS:
                break
        if len(candidates) >= MAX_REPLICAS:
            break

    return candidates if len(candidates) >= min_endpoints else []


def load_replica_pool_from_local_config(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> ReplicaPoolRouter:
    """Build a ``ReplicaPoolRouter`` from local ``0o600`` ``.cns-local/models.json`` via ``GitPlainStore``."""
    root = Path(repo_root).expanduser().resolve()
    data, _src, mode_ok, _reason = _read_local_json_via_store(root, viewer=viewer)
    lan_pin = load_local_lan_pin_config(root, viewer=viewer)
    if not mode_ok or not data:
        return ReplicaPoolRouter([], local_lan_pin=lan_pin)

    raw_pool = data.get("replica_pool")
    raw_replicas: Sequence[Any] = ()
    if isinstance(raw_pool, Mapping) and isinstance(raw_pool.get("replicas"), list):
        raw_replicas = raw_pool["replicas"]
    elif isinstance(data.get("replicas"), list):
        raw_replicas = data["replicas"]

    specs: list[ReplicaSpec] = []
    for item in raw_replicas:
        if not isinstance(item, Mapping):
            continue
        rid = str(item.get("replica_id") or item.get("id") or "").strip()
        if not rid:
            continue
        base_url = str(item.get("base_url") or "").strip()
        parsed_host = (urllib.parse.urlsplit(base_url).hostname or "").strip().lower().rstrip(".") if base_url else ""
        parsed_lit = _parse_ip(parsed_host) if parsed_host else None
        if parsed_host in LOOPBACK_HOSTNAMES or (parsed_lit is not None and is_strictly_loopback_ip(parsed_lit[0])):
            pin_src = "loopback"
        elif parsed_lit is not None and is_private_lan_ip(parsed_lit[0]):
            pin_src = "local_lan_pin" if (lan_pin.allow_private_lan_replicas and lan_pin.mode_ok) else "untrusted"
        elif lan_pin.allow_private_lan_replicas and lan_pin.mode_ok and lan_pin.allows_ip_or_host(parsed_host, None):
            pin_src = "local_lan_pin"
        elif base_url.lower().startswith("https://"):
            pin_src = "public_https"
        else:
            pin_src = "untrusted"
        specs.append(
            ReplicaSpec(
                replica_id=rid,
                provider=str(item.get("provider") or "vllm").strip().lower(),
                model=str(item.get("model") or "").strip(),
                base_url=base_url,
                api_key_env=str(item.get("api_key_env") or "").strip(),
                max_slots=int(item.get("max_slots") or DEFAULT_MAX_SLOTS_FALLBACK),
                allow_insecure_lan_http=bool(item.get("allow_insecure_lan_http", False)),
                cost_tier=str(item.get("cost_tier") or "zero").strip().lower(),
                enabled=bool(item.get("enabled", True)),
                pin_source=pin_src,
            )
        )
    if not specs:
        specs = _synthesize_auto_local_replica_specs(root, data, lan_pin, viewer=viewer)
    return ReplicaPoolRouter(specs, local_lan_pin=lan_pin)


__all__ = [
    "CIRCUIT_BREAKER_COOLDOWN_SECONDS_FALLBACK",
    "CIRCUIT_BREAKER_THRESHOLD_FALLBACK",
    "CLOUD_METADATA_CIDRS",
    "CLOUD_METADATA_HOSTNAMES",
    "DEFAULT_MAX_SLOTS_FALLBACK",
    "FORBIDDEN_UNTRUSTED_LAN_PIN_KEYS",
    "HEALTH_STATES",
    "LocalLanPinConfig",
    "MAX_REPLICAS",
    "PRIVATE_LAN_CIDRS",
    "REPLICA_AFFINITY_ROUTE_GATE_DECISIONS",
    "ReplicaHealthState",
    "ReplicaPoolRouter",
    "ReplicaRouteDecision",
    "ReplicaRouterError",
    "ReplicaSecurityError",
    "ReplicaSpec",
    "compute_affinity_key_hash",
    "evaluate_replica_affinity_route_gate",
    "is_cloud_metadata_ip",
    "is_private_lan_ip",
    "is_strictly_loopback_ip",
    "load_local_lan_pin_config",
    "load_replica_pool_from_local_config",
    "reject_untrusted_lan_pin_fields",
    "validate_replica_endpoint_offline",
]
