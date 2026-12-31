"""Zero-Cost Scale & Workload Advisor for SwarmCNS (``cns_scale_advisor``).

Pure Python 3.9+ stdlib (+ sibling SwarmCNS modules). Strictly offline, read-only,
zero network imports (no ``urllib``, ``http``, ``socket``, ``ssl``, ``requests``),
and zero raw file IO/mutations. Every file read flows through ``cns_storage`` /
``GitPlainStore`` with explicit ``ViewerContext`` filtering so public/redacted
views never leak private counts or local endpoint configurations.

Recommends existing SwarmCNS capabilities strictly when observable local workload
signals cross configurable thresholds (zero noise below thresholds):
  1. ``scale_advisor_topology``: concurrent active sessions/agents >= 8 without
     ``cns/topology.yaml`` (or inline ``topology:``) -> recommend
     ``peer_to_peer_groups`` (>= 12 or multi-group) or ``hierarchical`` (8..11).
  2. ``scale_advisor_micro_swarm``: untriaged inbox + open ``todo``
     classification/rubric-scoring queue >= 20 -> recommend ``$0`` dry-run
     ``cns micro-swarm run --primitive triage|rubric_judge --items-file <file> --json``.
  3. ``scale_advisor_replica_pool``: >= 2 local/LAN inference endpoints in
     ``.cns-local/models.json`` without a configured replica pool -> recommend
     ``cns models pool status --json``.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import stat
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import cns_config  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]

try:
    import cns_storage  # type: ignore[import-not-found]
    import cns_storage_git  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage  # type: ignore[no-redef]
    from . import cns_storage_git  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Constants & Pure Gate Decisions (Lean 4 `decide` Ready)
# ---------------------------------------------------------------------------

VALID_SCALE_ADVISOR_DECISIONS: tuple[str, ...] = (
    "recommend",
    "skip_below_threshold",
    "skip_configured",
    "skip_dismissed",
    "deny_privacy_scope",
    "deny_write_mode",
)

DEFAULT_CONCURRENT_AGENTS_THRESHOLD: int = 8
DEFAULT_PEER_TO_PEER_GROUPS_THRESHOLD: int = 12
DEFAULT_BACKLOG_QUEUE_THRESHOLD: int = 20
DEFAULT_LOCAL_ENDPOINTS_THRESHOLD: int = 2

VALID_AUTO_ADAPT_MODES: tuple[str, ...] = ("off", "safe_local", "full")
DEFAULT_AUTO_ADAPT_MODE: str = "safe_local"
DEFAULT_HYSTERESIS_ENTER_TICKS: int = 2
DEFAULT_HYSTERESIS_EXIT_TICKS: int = 2
DEFAULT_TOPOLOGY_EXIT_AGENTS: int = 4

VALID_SCALE_AUTO_ADAPT_DECISIONS: tuple[str, ...] = (
    "deny_kill_switch",
    "skip_disabled",
    "deny_privacy_scope",
    "skip_explicit_config",
    "deny_spend_unapproved",
    "relax_below_threshold",
    "hold_hysteresis",
    "apply_adaptation",
)

SCALE_RUNTIME_REL_KEY: str = ".cns-local/scale_runtime.json"
KILL_SWITCH_REL_KEYS: tuple[str, ...] = (
    ".cns-local/kill_switch.json",
    ".eos-local/kill_switch.json",
)
_VALID_EPHEMERAL_PRESETS: frozenset[str] = frozenset(
    {"hierarchical", "peer_to_peer_groups", "debate", "relay"}
)
_CLOUD_METADATA_HOSTNAMES: frozenset[str] = frozenset(
    {"metadata", "metadata.google.internal", "metadata.goog", "instance-data"}
)
_PRIVATE_LAN_CIDRS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
)
_CGNAT_CIDR = ipaddress.ip_network("100.64.0.0/10")
_SAFE_REPLICA_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

HINT_ID_TOPOLOGY: str = "scale_advisor_topology"
HINT_ID_MICRO_SWARM: str = "scale_advisor_micro_swarm"
HINT_ID_REPLICA_POOL: str = "scale_advisor_replica_pool"

SCALE_ADVISOR_HINT_IDS: tuple[str, ...] = (
    HINT_ID_TOPOLOGY,
    HINT_ID_MICRO_SWARM,
    HINT_ID_REPLICA_POOL,
)

LOCAL_INFERENCE_PROVIDERS: frozenset[str] = frozenset(
    {
        "vllm",
        "sglang",
        "llamacpp",
        "llama_cpp",
        "llama.cpp",
        "ollama",
        "lmstudio",
        "lm_studio",
    }
)

_LOOPBACK_HOSTNAMES: frozenset[str] = frozenset(
    {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
)

_INACTIVE_PRESENCE_STATUSES: frozenset[str] = frozenset(
    {"completed", "done", "offline", "stopped", "exited", "archived", "expired", "inactive", "idle", "paused"}
)

_ACTIVE_CLAIM_STATUSES: frozenset[str] = frozenset(
    {"in_progress", "in-progress", "claimed", "active", "working"}
)

_OPEN_QUEUE_STATUSES: frozenset[str] = frozenset(
    {"todo", "open", "backlog", "pending", "queued", "ready", "untriaged", "inbox", "new"}
)

_UNTRIAGED_STATUSES: frozenset[str] = frozenset({"untriaged", "inbox", "new"})

_RUBRIC_KEYWORDS: frozenset[str] = frozenset(
    {"rubric", "judge", "score", "scoring", "eval", "evaluate", "grade", "criteria", "rank"}
)

_TRIAGE_KEYWORDS: frozenset[str] = frozenset(
    {"triage", "classify", "classification", "label", "categorize", "screen", "dedup", "duplicate", "review"}
)

_PRESENCE_DEFAULT_MAX_AGE_SECONDS: float = 1800.0
_MAX_SCAN_EPICS: int = 200
_MAX_SCAN_CARDS_PER_EPIC: int = 500
_MAX_SCAN_DEPTH: int = 4

_URL_HOST_PORT_RE = re.compile(
    r"^[a-zA-Z][a-zA-Z0-9+.-]*://(?:[^/@?#]+@)?(\[[^\]]+\]|[^:/?#]+)(?::([0-9]+))?"
)
_FRONTMATTER_KV_RE = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$")
_WORD_SPLIT_RE = re.compile(r"[^a-z0-9]+")

_PRIVATE_SCOPE_MARKERS: frozenset[str] = frozenset(
    {"local_private", "repo_private", "private", "founder_only", "internal_private"}
)


def evaluate_scale_advisor_gate(
    above_threshold: bool,
    feature_already_configured: bool,
    hint_dismissed: bool,
    privacy_scope_allowed: bool,
    read_only_mode: bool,
) -> str:
    """Pure 32-state finite gate for zero-cost Scale & Workload Advisor recommendations.

    Exact precedence (fail-closed, Lean 4 ``decide`` ready):
      1. ``not read_only_mode`` -> ``"deny_write_mode"``
      2. ``not privacy_scope_allowed`` -> ``"deny_privacy_scope"``
      3. ``not above_threshold`` -> ``"skip_below_threshold"``
      4. ``feature_already_configured`` -> ``"skip_configured"``
      5. ``hint_dismissed`` -> ``"skip_dismissed"``
      6. else -> ``"recommend"``
    """
    if not bool(read_only_mode):
        return "deny_write_mode"
    if not bool(privacy_scope_allowed):
        return "deny_privacy_scope"
    if not bool(above_threshold):
        return "skip_below_threshold"
    if bool(feature_already_configured):
        return "skip_configured"
    if bool(hint_dismissed):
        return "skip_dismissed"
    return "recommend"


def evaluate_scale_auto_adapt_gate(
    kill_switch_clear: bool,
    auto_adapt_enabled: bool,
    explicit_user_config_absent: bool,
    above_threshold: bool,
    hysteresis_satisfied: bool,
    privacy_scope_allowed: bool,
    zero_spend_or_approved: bool,
) -> str:
    """Pure 128-state finite gate for autonomous runtime scale adaptation.

    Exact precedence (fail-closed, Lean 4 ``decide`` ready):
      1. ``not kill_switch_clear`` -> ``"deny_kill_switch"``
      2. ``not auto_adapt_enabled`` -> ``"skip_disabled"``
      3. ``not privacy_scope_allowed`` -> ``"deny_privacy_scope"``
      4. ``not explicit_user_config_absent`` -> ``"skip_explicit_config"``
      5. ``not zero_spend_or_approved`` -> ``"deny_spend_unapproved"``
      6. ``not above_threshold`` -> ``"relax_below_threshold"``
      7. ``not hysteresis_satisfied`` -> ``"hold_hysteresis"``
      8. else -> ``"apply_adaptation"``
    """
    if not bool(kill_switch_clear):
        return "deny_kill_switch"
    if not bool(auto_adapt_enabled):
        return "skip_disabled"
    if not bool(privacy_scope_allowed):
        return "deny_privacy_scope"
    if not bool(explicit_user_config_absent):
        return "skip_explicit_config"
    if not bool(zero_spend_or_approved):
        return "deny_spend_unapproved"
    if not bool(above_threshold):
        return "relax_below_threshold"
    if not bool(hysteresis_satisfied):
        return "hold_hysteresis"
    return "apply_adaptation"


# ---------------------------------------------------------------------------
# Safe Storage-SPI Read Helpers (Zero Raw IO, Zero Symlink Following)
# ---------------------------------------------------------------------------


def _safe_rel_key(root: Path, path: Path) -> str | None:
    try:
        if path.is_symlink():
            return None
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            return None
        return resolved.relative_to(root).as_posix()
    except OSError:
        return None


def _is_non_symlink_file_inside(root: Path, path: Path) -> bool:
    try:
        if path.is_symlink() or not path.is_file():
            return False
        # Also refuse any symlinked parent directory between root and path.
        cur = path.parent
        while cur != root:
            if cur.is_symlink():
                return False
            parent = cur.parent
            if parent == cur:
                return False
            cur = parent
        return path.resolve().is_relative_to(root)
    except OSError:
        return False


def _spi_read_text_safe(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    rel_key: str,
    viewer: cns_storage.ViewerContext,
) -> str | None:
    """Read a non-symlink file inside ``root`` through ``GitPlainStore``."""
    target = root / rel_key
    if not _is_non_symlink_file_inside(root, target):
        return None
    ref = cns_storage.ObjRef(
        backend=cns_storage.DEFAULT_BACKEND,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=rel_key,
    )
    try:
        res = store.read(ref, viewer=viewer)
    except Exception:  # noqa: BLE001 - fail-quiet advisory read
        return None
    if not isinstance(res, cns_storage.Readable):
        return None
    try:
        return res.as_text()
    except Exception:  # noqa: BLE001
        raw = res.as_bytes()
        return raw.decode("utf-8", errors="replace")


def _spi_read_json_safe(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    rel_key: str,
    viewer: cns_storage.ViewerContext,
) -> dict[str, Any] | None:
    text = _spi_read_text_safe(root, store, rel_key, viewer)
    if text is None:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _coerce_positive_int(raw: Any, default: int, *, minimum: int = 1, maximum: int = 10000) -> int:
    if isinstance(raw, bool) or raw is None:
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    if val < minimum:
        return default
    return min(val, maximum)


def _load_repo_config_safe(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    viewer: cns_storage.ViewerContext,
) -> dict[str, Any]:
    for rel_key in (
        "cns/cns_repo_config.yaml",
        "cns/eos_repo_config.yaml",
        ".cns/cns_repo_config.yaml",
        "eos/eos_repo_config.yaml",
    ):
        raw = _spi_read_text_safe(root, store, rel_key, viewer)
        if raw is None:
            continue
        try:
            parsed = cns_config.yaml_safe_load(raw)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(parsed, dict):
            return parsed
    return {}


def _load_scale_advisor_config(repo_cfg: Mapping[str, Any]) -> dict[str, Any]:
    sec = repo_cfg.get("scale_advisor")
    sa = sec if isinstance(sec, Mapping) else {}
    enabled = True if "enabled" not in sa else bool(sa.get("enabled"))
    concurrent_thr = _coerce_positive_int(
        sa.get("concurrent_agents_threshold"),
        DEFAULT_CONCURRENT_AGENTS_THRESHOLD,
    )
    p2p_thr = max(
        concurrent_thr,
        _coerce_positive_int(
            sa.get("peer_to_peer_groups_threshold"),
            DEFAULT_PEER_TO_PEER_GROUPS_THRESHOLD,
        ),
    )
    backlog_thr = _coerce_positive_int(
        sa.get("backlog_queue_threshold"),
        DEFAULT_BACKLOG_QUEUE_THRESHOLD,
    )
    endpoints_thr = _coerce_positive_int(
        sa.get("local_endpoints_threshold"),
        DEFAULT_LOCAL_ENDPOINTS_THRESHOLD,
    )
    raw_mode_val = sa.get("auto_adapt_mode")
    # PyYAML (YAML 1.1) parses bare `off` / `no` as Python False.
    if raw_mode_val is False:
        auto_adapt_mode = "off"
    elif raw_mode_val is None:
        auto_adapt_mode = DEFAULT_AUTO_ADAPT_MODE
    else:
        raw_mode = str(raw_mode_val).strip().lower()
        auto_adapt_mode = raw_mode if raw_mode in VALID_AUTO_ADAPT_MODES else DEFAULT_AUTO_ADAPT_MODE
    hysteresis_enter_ticks = _coerce_positive_int(
        sa.get("hysteresis_enter_ticks"),
        DEFAULT_HYSTERESIS_ENTER_TICKS,
        minimum=1,
        maximum=100,
    )
    hysteresis_exit_ticks = _coerce_positive_int(
        sa.get("hysteresis_exit_ticks"),
        DEFAULT_HYSTERESIS_EXIT_TICKS,
        minimum=1,
        maximum=100,
    )
    max_exit_agents = max(0, concurrent_thr - 1)
    if "topology_exit_agents" in sa and sa.get("topology_exit_agents") is not None:
        topo_exit_agents = _coerce_positive_int(
            sa.get("topology_exit_agents"),
            min(DEFAULT_TOPOLOGY_EXIT_AGENTS, max_exit_agents),
            minimum=0,
            maximum=max_exit_agents,
        )
    else:
        topo_exit_agents = min(DEFAULT_TOPOLOGY_EXIT_AGENTS, max_exit_agents)
    return {
        "enabled": enabled,
        "concurrent_agents_threshold": concurrent_thr,
        "peer_to_peer_groups_threshold": p2p_thr,
        "backlog_queue_threshold": backlog_thr,
        "local_endpoints_threshold": endpoints_thr,
        "auto_adapt_mode": auto_adapt_mode,
        "hysteresis_enter_ticks": hysteresis_enter_ticks,
        "hysteresis_exit_ticks": hysteresis_exit_ticks,
        "topology_exit_agents": topo_exit_agents,
    }


def _load_dismissed_hint_ids(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    viewer: cns_storage.ViewerContext,
    *,
    exclude_private: bool = False,
) -> set[str]:
    """Read dismissed hint IDs from ``0o600`` ``.cns-local/hints_state.json`` without mutating."""
    if exclude_private or not viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        return set()
    dismissed: set[str] = set()
    for rel_key in (".cns-local/hints_state.json", ".eos-local/hints_state.json"):
        data = _spi_read_json_safe(root, store, rel_key, viewer)
        if not isinstance(data, dict):
            continue
        hints = data.get("hints")
        if not isinstance(hints, Mapping):
            continue
        for hid, entry in hints.items():
            if isinstance(entry, Mapping) and bool(entry.get("dismissed", False)):
                dismissed.add(str(hid).strip())
    return dismissed


# ---------------------------------------------------------------------------
# Timestamp, Scope & Frontmatter Helpers
# ---------------------------------------------------------------------------


def _parse_epoch(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if val > 0 else None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = float(text)
        return val if val > 0 else None
    except ValueError:
        pass
    norm = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _is_entry_active(entry: Mapping[str, Any], now_epoch: float) -> bool:
    status = str(entry.get("status") or "").strip().lower()
    if status in _INACTIVE_PRESENCE_STATUSES:
        return False
    exp = _parse_epoch(entry.get("expires_at") or entry.get("expiry"))
    if exp is not None:
        return exp > now_epoch
    for ts_key in ("last_heartbeat", "last_seen", "updated_at", "heartbeat_at", "started_at"):
        ts = _parse_epoch(entry.get(ts_key))
        if ts is not None:
            return (now_epoch - ts) <= _PRESENCE_DEFAULT_MAX_AGE_SECONDS
    # If an entry has no status or timestamp fields at all, treat it as active only if it has an agent/session id.
    return bool(entry.get("agent") or entry.get("session_id"))


def _is_private_meta(meta: Mapping[str, Any]) -> bool:
    if meta.get("local_private") is True or meta.get("private") is True:
        return True
    vis = str(meta.get("visibility") or "").strip().lower()
    if vis in _PRIVATE_SCOPE_MARKERS:
        return True
    scope = str(meta.get("scope_id") or meta.get("scope") or "").strip().lower()
    if scope in _PRIVATE_SCOPE_MARKERS:
        return True
    return False


def _extract_effective_scope(meta: Mapping[str, Any], default: str = "public") -> str:
    raw = str(meta.get("scope_id") or meta.get("scope") or "").strip().lower()
    if raw:
        return raw
    if meta.get("local_private") is True or meta.get("private") is True:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    vis = str(meta.get("visibility") or "").strip().lower()
    if vis in _PRIVATE_SCOPE_MARKERS:
        return vis if vis in (cns_storage.SCOPE_LOCAL_PRIVATE, cns_storage.SCOPE_REPO_PRIVATE) else cns_storage.SCOPE_LOCAL_PRIVATE
    return default


def _viewer_allows_scope(
    viewer: cns_storage.ViewerContext,
    scope_id: str,
    *,
    exclude_private: bool,
) -> bool:
    norm = str(scope_id or "public").strip().lower()
    if exclude_private and norm in _PRIVATE_SCOPE_MARKERS:
        return False
    return bool(viewer.can_see(norm))


def _parse_frontmatter_and_body(text: str) -> tuple[dict[str, Any], str]:
    """Parse YAML frontmatter safely (zero arbitrary tags), returning ``(meta, body)``."""
    stripped = text.lstrip("\ufeff")
    if not stripped.startswith("---"):
        return {}, stripped
    parts = stripped.split("---", 2)
    if len(parts) < 3:
        return {}, stripped
    fm_text, body = parts[1], parts[2]
    try:
        loaded = cns_config.yaml_safe_load(fm_text)
        if isinstance(loaded, dict):
            return dict(loaded), body
    except Exception:  # noqa: BLE001
        pass
    # Lightweight fallback for simple key: value frontmatter.
    meta: dict[str, Any] = {}
    for line in fm_text.splitlines():
        m = _FRONTMATTER_KV_RE.match(line.strip())
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip().strip('"').strip("'")
        low = v.lower()
        if low == "true":
            meta[k] = True
        elif low == "false":
            meta[k] = False
        else:
            meta[k] = v
    return meta, body


def _tokenize_text(value: str) -> set[str]:
    return {tok for tok in _WORD_SPLIT_RE.split(value.lower()) if tok}


def _collect_epic_dirs(root: Path) -> list[Path]:
    """Discover epic directories containing ``_cns/`` or ``_eos/`` without following symlinks."""
    found: list[Path] = []
    seen: set[Path] = set()
    specs_root = root / "specs"
    if not specs_root.is_dir() or specs_root.is_symlink():
        return found

    def _walk(cur: Path, depth: int) -> None:
        if depth > _MAX_SCAN_DEPTH or len(found) >= _MAX_SCAN_EPICS:
            return
        try:
            children = sorted(cur.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        has_meta = False
        for meta_name in ("_cns", "_eos"):
            meta_dir = cur / meta_name
            if meta_dir.is_dir() and not meta_dir.is_symlink():
                has_meta = True
                break
        if has_meta:
            try:
                res = cur.resolve()
            except OSError:
                return
            if res not in seen and res.is_relative_to(root):
                seen.add(res)
                found.append(cur)
        for child in children:
            if child.name.startswith(".") or child.name in ("_cns", "_eos", "node_modules", "__pycache__"):
                continue
            if child.is_symlink() or not child.is_dir():
                continue
            _walk(child, depth + 1)

    _walk(specs_root, 0)
    return found


def _parse_url_host_port(base_url: str) -> tuple[str, str]:
    raw = str(base_url or "").strip()
    if not raw:
        return "", ""
    m = _URL_HOST_PORT_RE.match(raw)
    if not m:
        return "", ""
    host = m.group(1).strip().strip("[]").lower().rstrip(".")
    port = str(m.group(2) or "").strip()
    return host, port


def _is_blocked_metadata_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if isinstance(ip_obj, ipaddress.IPv4Address):
        if ip_obj in ipaddress.ip_network("169.254.0.0/16"):
            return True
        if ip_obj in ipaddress.ip_network("100.100.100.200/32"):
            return True
        if ip_obj in _CGNAT_CIDR:
            return True
    else:
        if ip_obj in ipaddress.ip_network("fe80::/10") or ip_obj in ipaddress.ip_network("fd00:ec2::/64"):
            return True
    return bool(ip_obj.is_link_local)


def _is_private_lan_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if _is_blocked_metadata_ip(ip_obj) or ip_obj.is_loopback:
        return False
    return any(ip_obj.version == net.version and ip_obj in net for net in _PRIVATE_LAN_CIDRS)


def _is_strictly_loopback_host(host: str) -> bool:
    clean = str(host or "").strip().strip("[]").lower().rstrip(".")
    if not clean:
        return False
    if clean in ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback") or clean.endswith(".localhost"):
        return True
    try:
        ip_obj = ipaddress.ip_address(clean.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.sixtofour is not None or ip_obj.teredo is not None:
            return False
        if ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
    return bool(ip_obj.is_loopback)


def _has_mode_0600_safe(path: Path) -> bool:
    try:
        if path.is_symlink() or path.parent.is_symlink():
            return False
        st = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    return (stat.S_IMODE(st.st_mode) & 0o077) == 0


def _is_kill_switch_active_safe(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    viewer: cns_storage.ViewerContext,
) -> bool:
    """Fail-closed kill-switch check strictly via ``GitPlainStore`` (zero raw IO)."""
    for dir_name in (".cns-local", ".eos-local"):
        dpath = root / dir_name
        try:
            if dpath.is_symlink():
                return True
        except OSError:
            return True
    for rel_key in KILL_SWITCH_REL_KEYS:
        ks_path = root / rel_key
        try:
            if ks_path.is_symlink():
                return True
            if not ks_path.exists():
                continue
            if not ks_path.is_file() or not ks_path.resolve().is_relative_to(root):
                return True
        except OSError:
            return True
        raw = _spi_read_text_safe(root, store, rel_key, viewer)
        if raw is None:
            return True
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return True
        if not isinstance(parsed, dict):
            return True
        if any(bool(parsed.get(flag, False)) for flag in ("active", "enabled", "engaged", "halted")):
            return True
    return False


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_runtime_state_safe(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    viewer: cns_storage.ViewerContext,
) -> dict[str, Any]:
    """Read ``.cns-local/scale_runtime.json`` via ``GitPlainStore``, preserving all keys."""
    if not viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        return {}
    data = _spi_read_json_safe(root, store, SCALE_RUNTIME_REL_KEY, viewer)
    return dict(data) if isinstance(data, dict) else {}


def _save_runtime_state_safe(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    doc: Mapping[str, Any],
) -> bool:
    """Persist ``0o600`` ``.cns-local/scale_runtime.json`` via ``GitPlainStore.write_cas``."""
    local_dir = root / ".cns-local"
    target = root / SCALE_RUNTIME_REL_KEY
    try:
        if local_dir.is_symlink() or target.is_symlink():
            return False
        if local_dir.exists() and (not local_dir.is_dir() or not local_dir.resolve().is_relative_to(root)):
            return False
        if target.exists() and (not target.is_file() or not target.resolve().is_relative_to(root)):
            return False
    except OSError:
        return False
    ref = cns_storage.ObjRef(
        backend=cns_storage.DEFAULT_BACKEND,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=SCALE_RUNTIME_REL_KEY,
    )
    serialized = json.dumps(dict(doc), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    try:
        store.write_cas(
            ref,
            serialized,
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
            mode=0o600,
        )
        return True
    except Exception:  # noqa: BLE001 - fail-safe runtime overlay write
        return False


def _is_local_or_lan_host(host: str) -> bool:
    clean = str(host or "").strip().lower().rstrip(".")
    if not clean:
        return False
    if clean in _LOOPBACK_HOSTNAMES or clean.endswith(".localhost") or clean.endswith(".local"):
        return True
    try:
        ip_obj = ipaddress.ip_address(clean.split("%", 1)[0])
    except ValueError:
        return False
    if _is_blocked_metadata_ip(ip_obj):
        return False
    return bool(ip_obj.is_loopback or ip_obj.is_private)


# ---------------------------------------------------------------------------
# Signal Collectors (Strictly Read-Only)
# ---------------------------------------------------------------------------


def _scan_epics_and_cards(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    viewer: cns_storage.ViewerContext,
    *,
    exclude_private: bool,
    repo_cfg: Mapping[str, Any],
) -> dict[str, Any]:
    """Scan visible epics and work cards once for both active-claim and backlog-queue signals."""
    active_claim_agents: set[str] = set()
    active_claim_groups: set[str] = set()
    queue_items = 0
    inbox_items = 0
    rubric_items = 0
    triage_items = 0

    inbox_stream_ids: set[str] = {"inbox"}
    streams_raw = repo_cfg.get("streams")
    if isinstance(streams_raw, Sequence) and not isinstance(streams_raw, (str, bytes)):
        for st in streams_raw:
            if isinstance(st, Mapping) and str(st.get("kind") or "").strip().lower() == "triage_inbox":
                sid = str(st.get("id") or "").strip().lower()
                if sid:
                    inbox_stream_ids.add(sid)

    for epic_dir in _collect_epic_dirs(root):
        meta_dir = epic_dir / "_cns"
        if not meta_dir.is_dir() or meta_dir.is_symlink():
            meta_dir = epic_dir / "_eos"
        if not meta_dir.is_dir() or meta_dir.is_symlink():
            continue

        epic_meta: dict[str, Any] = {}
        ep_md = meta_dir / "EPIC.md"
        ep_md_rel = _safe_rel_key(root, ep_md)
        if ep_md_rel is not None:
            ep_text = _spi_read_text_safe(root, store, ep_md_rel, viewer)
            if ep_text is None:
                # Could be locked/private for this viewer; skip conservatively.
                continue
            epic_meta, _ = _parse_frontmatter_and_body(ep_text)

        ep_scope = _extract_effective_scope(epic_meta, default="public")
        if not _viewer_allows_scope(viewer, ep_scope, exclude_private=exclude_private):
            continue
        if exclude_private and _is_private_meta(epic_meta):
            continue

        ep_name = epic_dir.name.lower()
        ep_is_inbox = (
            str(epic_meta.get("kind") or "").strip().lower() == "triage_inbox"
            or str(epic_meta.get("stream") or epic_meta.get("stream_id") or "").strip().lower() in inbox_stream_ids
            or "inbox" in ep_name
        )

        work_dir = meta_dir / "work"
        if not work_dir.is_dir() or work_dir.is_symlink():
            continue
        try:
            card_paths = sorted(work_dir.iterdir(), key=lambda p: p.name)[:_MAX_SCAN_CARDS_PER_EPIC]
        except OSError:
            continue

        for card_path in card_paths:
            if not card_path.name.endswith(".md"):
                continue
            card_rel = _safe_rel_key(root, card_path)
            if card_rel is None:
                continue
            card_text = _spi_read_text_safe(root, store, card_rel, viewer)
            if card_text is None:
                continue
            card_meta, card_body = _parse_frontmatter_and_body(card_text)

            card_scope = _extract_effective_scope(card_meta, default=ep_scope)
            if not _viewer_allows_scope(viewer, card_scope, exclude_private=exclude_private):
                continue
            if exclude_private and _is_private_meta(card_meta):
                continue

            status = str(card_meta.get("status") or "").strip().lower()
            cid = str(card_meta.get("id") or card_path.stem).strip().upper()
            stage = str(card_meta.get("stage") or "").strip().upper()
            stream_id = str(card_meta.get("stream") or card_meta.get("stream_id") or "").strip().lower()

            # Active card claims contribute to concurrent agent count.
            owner = str(
                card_meta.get("owner")
                or card_meta.get("claimed_by")
                or card_meta.get("assignee")
                or ""
            ).strip()
            if status in _ACTIVE_CLAIM_STATUSES and owner:
                active_claim_agents.add(f"agent:{owner.lower()}")
                active_claim_groups.add(epic_dir.name)

            # Untriaged inbox or open todo classification/rubric queue counting.
            if status and status not in _OPEN_QUEUE_STATUSES:
                continue

            is_card_inbox = (
                ep_is_inbox
                or status in _UNTRIAGED_STATUSES
                or cid.startswith("INB-")
                or stage == "INB"
                or stream_id in inbox_stream_ids
                or card_meta.get("quarantine") is True
                or str(card_meta.get("kind") or "").strip().lower() == "triage_inbox"
            )

            tags_raw = card_meta.get("tags") or card_meta.get("labels") or ()
            tags_str = " ".join(str(t) for t in tags_raw) if isinstance(tags_raw, Sequence) and not isinstance(tags_raw, (str, bytes)) else str(tags_raw)
            search_blob = " ".join(
                [
                    str(card_meta.get("title") or ""),
                    str(card_meta.get("type") or card_meta.get("card_type") or ""),
                    str(card_meta.get("primitive") or card_meta.get("micro_swarm_primitive") or ""),
                    tags_str,
                    card_body[:400],
                ]
            )
            tokens = _tokenize_text(search_blob)
            has_rubric = bool(tokens & _RUBRIC_KEYWORDS)
            has_triage = bool(tokens & _TRIAGE_KEYWORDS)

            if is_card_inbox or has_rubric or has_triage:
                queue_items += 1
                if is_card_inbox:
                    inbox_items += 1
                if has_rubric:
                    rubric_items += 1
                if is_card_inbox or has_triage:
                    triage_items += 1

    return {
        "active_claim_agents": active_claim_agents,
        "active_claim_groups": active_claim_groups,
        "queue_items": queue_items,
        "inbox_items": inbox_items,
        "rubric_items": rubric_items,
        "triage_items": triage_items,
    }


def _collect_active_sessions(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    viewer: cns_storage.ViewerContext,
    *,
    exclude_private: bool,
    now_epoch: float,
) -> tuple[set[str], set[str]]:
    """Collect distinct active session/agent IDs and group/epic labels from presence + ambient files."""
    active_ids: set[str] = set()
    groups: set[str] = set()

    candidate_files = (
        ".cns-board/presence.json",
        ".eos-board/presence.json",
        ".cns-board/ambient.json",
        ".eos-board/ambient.json",
        ".cns-local/ambient.json",
        ".eos-local/ambient.json",
    )
    for rel_key in candidate_files:
        is_local_path = rel_key.startswith((".cns-local/", ".eos-local/"))
        if is_local_path and not _viewer_allows_scope(viewer, cns_storage.SCOPE_LOCAL_PRIVATE, exclude_private=exclude_private):
            continue
        data = _spi_read_json_safe(root, store, rel_key, viewer)
        if not isinstance(data, dict):
            continue
        raw_sessions = data.get("sessions")
        if isinstance(raw_sessions, Mapping):
            entries = list(raw_sessions.items())
        elif isinstance(raw_sessions, list):
            entries = [(str(i), item) for i, item in enumerate(raw_sessions) if isinstance(item, Mapping)]
        else:
            entries = []
        for skey, rec in entries:
            if not isinstance(rec, Mapping):
                continue
            if exclude_private and _is_private_meta(rec):
                continue
            rec_scope = _extract_effective_scope(rec, default="public")
            if not _viewer_allows_scope(viewer, rec_scope, exclude_private=exclude_private):
                continue
            if not _is_entry_active(rec, now_epoch):
                continue
            sid = str(rec.get("session_id") or "").strip()
            agent = str(rec.get("agent") or rec.get("agent_id") or "").strip()
            ident = sid or agent or str(skey).strip()
            if not ident:
                continue
            active_ids.add(f"{ident.lower()}")
            grp = str(rec.get("group") or rec.get("epic") or rec.get("swarm") or "").strip()
            if grp:
                groups.add(grp)

    return active_ids, groups


def _has_topology_configured(
    root: Path,
    repo_cfg: Mapping[str, Any],
) -> bool:
    for rel_topo in ("cns/topology.yaml", "cns/topology.yml"):
        if _is_non_symlink_file_inside(root, root / rel_topo):
            return True
    topo_inline = repo_cfg.get("topology")
    if isinstance(topo_inline, Mapping) and len(topo_inline) > 0:
        return True
    return False


def _inspect_local_endpoints(
    root: Path,
    store: cns_storage_git.GitPlainStore,
    viewer: cns_storage.ViewerContext,
    *,
    exclude_private: bool,
) -> dict[str, Any]:
    """Inspect ``.cns-local/models.json`` for unpooled local/LAN inference endpoints."""
    if not _viewer_allows_scope(viewer, cns_storage.SCOPE_LOCAL_PRIVATE, exclude_private=exclude_private):
        return {
            "privacy_scope_allowed": False,
            "endpoint_count": 0,
            "pool_configured": False,
            "eligible_replica_ids": [],
        }

    data: dict[str, Any] | None = None
    src_rel: str = ""
    for rel_key in (".cns-local/models.json", ".eos-local/models.json"):
        loaded = _spi_read_json_safe(root, store, rel_key, viewer)
        if isinstance(loaded, dict):
            data = loaded
            src_rel = rel_key
            break
    if data is None:
        return {
            "privacy_scope_allowed": True,
            "endpoint_count": 0,
            "pool_configured": False,
            "eligible_replica_ids": [],
        }

    models_mode_ok = _has_mode_0600_safe(root / src_rel) if src_rel else False
    pool_section = data.get("replica_pool") if isinstance(data.get("replica_pool"), Mapping) else {}
    allow_lan = bool(
        models_mode_ok
        and data.get("allow_private_lan_replicas", pool_section.get("allow_private_lan_replicas", False))
    )
    allowed_lan_nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    raw_cidrs = data.get("allowed_lan_cidrs") or pool_section.get("allowed_lan_cidrs") or []
    if allow_lan and isinstance(raw_cidrs, (list, tuple)):
        for raw_c in raw_cidrs:
            try:
                net = ipaddress.ip_network(str(raw_c or "").strip(), strict=False)
            except ValueError:
                continue
            if net.version == 4 and (
                net.overlaps(ipaddress.ip_network("169.254.0.0/16"))
                or net.overlaps(ipaddress.ip_network("100.100.100.200/32"))
            ):
                continue
            if net.version == 6 and (
                net.overlaps(ipaddress.ip_network("fe80::/10"))
                or net.overlaps(ipaddress.ip_network("fd00:ec2::254/128"))
            ):
                continue
            allowed_lan_nets.append(net)
    raw_hosts = data.get("allowed_lan_hosts") or pool_section.get("allowed_lan_hosts") or []
    allowed_lan_hosts: set[str] = set()
    if allow_lan and isinstance(raw_hosts, (list, tuple)):
        for raw_h in raw_hosts:
            hh = str(raw_h or "").strip().lower().rstrip(".")
            if hh and hh not in _CLOUD_METADATA_HOSTNAMES and not hh.endswith(".internal"):
                allowed_lan_hosts.add(hh)

    pool_configured = False
    raw_pool = data.get("replica_pool")
    if isinstance(raw_pool, Mapping):
        reps = raw_pool.get("replicas")
        if isinstance(reps, list) and len(reps) > 0:
            pool_configured = True
        elif raw_pool.get("enabled") is True and len(raw_pool) > 1:
            pool_configured = True
    raw_pools = data.get("replica_pools")
    if isinstance(raw_pools, Mapping) and len(raw_pools) > 0:
        pool_configured = True
    elif isinstance(raw_pools, list) and len(raw_pools) > 0:
        pool_configured = True
    top_reps = data.get("replicas")
    if isinstance(top_reps, list) and len(top_reps) > 0:
        pool_configured = True

    seen_endpoints: set[str] = set()
    eligible_ids_by_endpoint: dict[str, str] = {}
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
            provider = str(rec.get("provider") or "").strip().lower()
            base_url = str(rec.get("base_url") or rec.get("endpoint") or rec.get("url") or "").strip()
            if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in base_url):
                continue
            if "@" in base_url.split("/", 3)[2] if base_url.count("/") >= 2 and "://" in base_url else False:
                continue
            host, port = _parse_url_host_port(base_url)
            scheme = base_url.split("://", 1)[0].strip().lower() if "://" in base_url else ""
            ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
            if host:
                clean_host = host.strip().lower().rstrip(".")
                if clean_host in _CLOUD_METADATA_HOSTNAMES or clean_host.endswith(".internal"):
                    continue
                if "%" in clean_host:
                    continue
                try:
                    ip_obj = ipaddress.ip_address(clean_host)
                except ValueError:
                    ip_obj = None
                if ip_obj is not None and (
                    _is_blocked_metadata_ip(ip_obj)
                    or ip_obj.is_unspecified
                    or ip_obj.is_multicast
                    or ip_obj.is_reserved
                ):
                    continue
            is_local = (provider in LOCAL_INFERENCE_PROVIDERS) or _is_local_or_lan_host(host)
            if not is_local:
                continue
            if host:
                dedup_key = f"{host}:{port or 'default'}"
            else:
                dedup_key = f"{provider or 'local'}:{item_key.strip().lower()}"
            seen_endpoints.add(dedup_key)

            # Strict eligibility for autonomous local replica affinity synthesis:
            # loopback OR explicitly pinned private-LAN only (zero remote egress).
            if not base_url or scheme not in ("http", "https") or not host:
                continue
            clean_host = host.strip().lower().rstrip(".")
            is_eligible_local = _is_strictly_loopback_host(clean_host)
            if not is_eligible_local and allow_lan:
                if ip_obj is not None and _is_private_lan_ip(ip_obj):
                    in_cidr = any(ip_obj.version == net.version and ip_obj in net for net in allowed_lan_nets)
                    in_host = clean_host in allowed_lan_hosts
                    if (in_cidr or in_host) and (scheme == "https" or bool(rec.get("allow_insecure_lan_http", False))):
                        is_eligible_local = True
                elif ip_obj is None and clean_host in allowed_lan_hosts:
                    if scheme == "https" or bool(rec.get("allow_insecure_lan_http", False)):
                        is_eligible_local = True
            if is_eligible_local and dedup_key not in eligible_ids_by_endpoint:
                raw_rid = str(rec.get("replica_id") or rec.get("id") or item_key).strip()
                safe_rid = re.sub(r"[^A-Za-z0-9._-]+", "-", raw_rid).strip("._-")[:64]
                if not safe_rid or not _SAFE_REPLICA_ID_RE.fullmatch(safe_rid):
                    safe_rid = f"local-{len(eligible_ids_by_endpoint) + 1}"
                if safe_rid in eligible_ids_by_endpoint.values():
                    safe_rid = f"{safe_rid[:56]}-{len(eligible_ids_by_endpoint) + 1}"
                eligible_ids_by_endpoint[dedup_key] = safe_rid

    return {
        "privacy_scope_allowed": True,
        "endpoint_count": len(seen_endpoints),
        "pool_configured": pool_configured,
        "eligible_replica_ids": sorted(eligible_ids_by_endpoint.values()),
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _default_auto_adapt_entry() -> dict[str, Any]:
    return {
        "active": False,
        "activated_at": None,
        "reason": "",
        "enter_ticks": 0,
        "exit_ticks": 0,
        "gate_decision": "relax_below_threshold",
    }


def _step_hysteresis(
    prev: Mapping[str, Any] | None,
    *,
    kill_switch_clear: bool,
    auto_adapt_enabled: bool,
    explicit_user_config_absent: bool,
    privacy_scope_allowed: bool,
    zero_spend_or_approved: bool,
    above_enter: bool,
    below_exit: bool,
    enter_required: int,
    exit_required: int,
    iso_now: str,
    enter_reason: str,
    exit_reason: str,
    deadband_reason: str,
    explicit_reason: str,
) -> tuple[bool, int, int, str, str | None, str]:
    """Compute one anti-flapping hysteresis step backed by ``evaluate_scale_auto_adapt_gate``."""
    was_active = bool((prev or {}).get("active", False))
    prev_enter = int((prev or {}).get("enter_ticks", 0) or 0)
    prev_exit = int((prev or {}).get("exit_ticks", 0) or 0)
    prev_activated_at = (prev or {}).get("activated_at")

    if not kill_switch_clear:
        dec = evaluate_scale_auto_adapt_gate(
            False, auto_adapt_enabled, explicit_user_config_absent, above_enter, False, privacy_scope_allowed, zero_spend_or_approved
        )
        return False, 0, 0, dec, None, "kill_switch_active"
    if not auto_adapt_enabled:
        dec = evaluate_scale_auto_adapt_gate(
            True, False, explicit_user_config_absent, above_enter, False, privacy_scope_allowed, zero_spend_or_approved
        )
        return False, 0, 0, dec, None, "auto_adapt_disabled"
    if not privacy_scope_allowed:
        dec = evaluate_scale_auto_adapt_gate(
            True, True, explicit_user_config_absent, above_enter, False, False, zero_spend_or_approved
        )
        return False, 0, 0, dec, None, "privacy_scope_denied"
    if not explicit_user_config_absent:
        dec = evaluate_scale_auto_adapt_gate(
            True, True, False, above_enter, False, True, zero_spend_or_approved
        )
        return False, 0, 0, dec, None, explicit_reason
    if not zero_spend_or_approved:
        dec = evaluate_scale_auto_adapt_gate(
            True, True, True, above_enter, False, True, False
        )
        return False, 0, 0, dec, None, "spend_unapproved"

    if above_enter:
        enter_ticks = prev_enter + 1
        exit_ticks = 0
        hyst_ok = was_active or (enter_ticks >= enter_required)
        dec = evaluate_scale_auto_adapt_gate(True, True, True, True, hyst_ok, True, True)
        if hyst_ok:
            return True, enter_ticks, 0, dec, str(prev_activated_at or iso_now), f"{enter_reason} ({enter_ticks}/{enter_required})"
        return False, enter_ticks, 0, dec, None, f"hysteresis_enter ({enter_ticks}/{enter_required})"

    if was_active:
        if below_exit:
            exit_ticks = prev_exit + 1
            if exit_ticks >= exit_required:
                dec = evaluate_scale_auto_adapt_gate(True, True, True, False, True, True, True)
                return False, 0, 0, dec, None, f"{exit_reason} ({exit_ticks}/{exit_required})"
            dec = evaluate_scale_auto_adapt_gate(True, True, True, True, False, True, True)
            return True, 0, exit_ticks, dec, str(prev_activated_at or iso_now), f"hysteresis_exit ({exit_ticks}/{exit_required})"
        dec = evaluate_scale_auto_adapt_gate(True, True, True, True, False, True, True)
        return True, 0, 0, dec, str(prev_activated_at or iso_now), deadband_reason

    dec = evaluate_scale_auto_adapt_gate(True, True, True, False, False, True, True)
    return False, 0, 0, dec, None, "below_threshold"


def evaluate_and_apply_scale_auto_adapt(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    now_epoch: float | None = None,
    dry_run: bool = False,
    kill_switch_active: bool | None = None,
) -> dict[str, Any]:
    """Evaluate workload signals and safely apply ephemeral runtime adaptations in ``0o600`` ``.cns-local/scale_runtime.json``.

    Never mutates tracked Git files (never writes ``cns/topology.yaml``).
    Preserves all existing keys in ``.cns-local/scale_runtime.json`` (e.g., Tier 0/1/2 scale overlay).
    Zero network calls, zero raw file IO, strict kill-switch preemption, and PRIV-06 zero existence oracle.
    """
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    if not eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        # Zero existence oracle: return identical neutral shape regardless of repo state.
        return {
            "ok": True,
            "gate_decision": "deny_privacy_scope",
            "auto_adapt_mode": "off",
            "persisted": False,
            "ephemeral_topology": None,
            "auto_replica_pool": None,
            "micro_swarm_preview": None,
            "actions_taken": [],
        }

    root = Path(repo_root).expanduser().resolve()
    if not root.is_dir():
        return {
            "ok": True,
            "gate_decision": "skip_disabled",
            "auto_adapt_mode": "off",
            "persisted": False,
            "ephemeral_topology": None,
            "auto_replica_pool": None,
            "micro_swarm_preview": None,
            "actions_taken": [],
        }

    eff_now = float(now_epoch) if now_epoch is not None else time.time()
    iso_now = _utc_iso(eff_now)
    store = cns_storage_git.GitPlainStore(root)

    repo_cfg = _load_repo_config_safe(root, store, eff_viewer)
    sa_cfg = _load_scale_advisor_config(repo_cfg)
    mode = str(sa_cfg["auto_adapt_mode"])
    auto_adapt_enabled = bool(sa_cfg["enabled"]) and mode in ("safe_local", "full")

    ks_active = (
        bool(kill_switch_active)
        if kill_switch_active is not None
        else _is_kill_switch_active_safe(root, store, eff_viewer)
    )
    ks_clear = not ks_active

    runtime_exists = False
    try:
        rt_path = root / SCALE_RUNTIME_REL_KEY
        runtime_exists = rt_path.is_file() and not rt_path.is_symlink()
    except OSError:
        runtime_exists = False
    runtime_doc = _load_runtime_state_safe(root, store, eff_viewer) if runtime_exists else {}
    prev_auto = runtime_doc.get("auto_adapt") if isinstance(runtime_doc.get("auto_adapt"), Mapping) else {}
    prev_topo = prev_auto.get("ephemeral_topology") if isinstance(prev_auto.get("ephemeral_topology"), Mapping) else {}
    prev_pool = prev_auto.get("auto_replica_pool") if isinstance(prev_auto.get("auto_replica_pool"), Mapping) else {}
    prev_msw = prev_auto.get("micro_swarm_preview") if isinstance(prev_auto.get("micro_swarm_preview"), Mapping) else {}

    enter_req = int(sa_cfg["hysteresis_enter_ticks"])
    exit_req = int(sa_cfg["hysteresis_exit_ticks"])
    topo_enter_thr = int(sa_cfg["concurrent_agents_threshold"])
    topo_exit_thr = int(sa_cfg["topology_exit_agents"])
    p2p_thr = int(sa_cfg["peer_to_peer_groups_threshold"])
    backlog_thr = int(sa_cfg["backlog_queue_threshold"])
    ep_thr = int(sa_cfg["local_endpoints_threshold"])

    session_ids, session_groups = _collect_active_sessions(
        root,
        store,
        eff_viewer,
        exclude_private=False,
        now_epoch=eff_now,
    )
    scan = _scan_epics_and_cards(
        root,
        store,
        eff_viewer,
        exclude_private=False,
        repo_cfg=repo_cfg,
    )
    all_active_agents = set(session_ids) | set(scan["active_claim_agents"])
    all_groups = set(session_groups) | set(scan["active_claim_groups"])
    active_count = len(all_active_agents)
    explicit_topo = _has_topology_configured(root, repo_cfg)

    # (a) Ephemeral Runtime Topology Overlay
    computed_preset = (
        "peer_to_peer_groups"
        if (active_count >= p2p_thr or len(all_groups) >= 2)
        else "hierarchical"
    )
    t_active, t_enter, t_exit, t_dec, t_act_at, t_reason = _step_hysteresis(
        prev_topo,
        kill_switch_clear=ks_clear,
        auto_adapt_enabled=auto_adapt_enabled,
        explicit_user_config_absent=(not explicit_topo),
        privacy_scope_allowed=True,
        zero_spend_or_approved=True,
        above_enter=(active_count >= topo_enter_thr),
        below_exit=(active_count <= topo_exit_thr),
        enter_required=enter_req,
        exit_required=exit_req,
        iso_now=iso_now,
        enter_reason=f"active_agents={active_count}>={topo_enter_thr}",
        exit_reason=f"relaxed_active_agents={active_count}<={topo_exit_thr}",
        deadband_reason=f"hysteresis_deadband active_agents={active_count}",
        explicit_reason="explicit_user_topology_present",
    )
    topo_preset: str | None = None
    if t_active:
        if active_count >= topo_enter_thr:
            topo_preset = computed_preset
        else:
            prev_preset = str(prev_topo.get("preset") or "").strip()
            topo_preset = prev_preset if prev_preset in _VALID_EPHEMERAL_PRESETS else computed_preset
    new_topo = {
        "active": t_active,
        "preset": topo_preset,
        "activated_at": t_act_at,
        "reason": t_reason,
        "enter_ticks": t_enter,
        "exit_ticks": t_exit,
        "observed_agents": active_count,
        "gate_decision": t_dec,
    }

    # (b) Automatic Local Replica Prefix-Cache Affinity
    ep_info = _inspect_local_endpoints(root, store, eff_viewer, exclude_private=False)
    eligible_replica_ids = list(ep_info.get("eligible_replica_ids") or [])
    pool_configured = bool(ep_info.get("pool_configured", False))
    p_active, p_enter, p_exit, p_dec, p_act_at, p_reason = _step_hysteresis(
        prev_pool,
        kill_switch_clear=ks_clear,
        auto_adapt_enabled=auto_adapt_enabled,
        explicit_user_config_absent=(not pool_configured),
        privacy_scope_allowed=True,
        zero_spend_or_approved=True,
        above_enter=(len(eligible_replica_ids) >= ep_thr),
        below_exit=(len(eligible_replica_ids) < ep_thr),
        enter_required=enter_req,
        exit_required=exit_req,
        iso_now=iso_now,
        enter_reason=f"eligible_local_endpoints={len(eligible_replica_ids)}>={ep_thr}",
        exit_reason=f"relaxed_local_endpoints={len(eligible_replica_ids)}<{ep_thr}",
        deadband_reason="hysteresis_deadband_replicas",
        explicit_reason="explicit_replica_pool_present",
    )
    active_replica_ids = eligible_replica_ids if p_active else []
    new_pool = {
        "active": p_active,
        "replica_ids": active_replica_ids,
        "activated_at": p_act_at,
        "reason": p_reason,
        "enter_ticks": p_enter,
        "exit_ticks": p_exit,
        "observed_endpoints": len(eligible_replica_ids),
        "gate_decision": p_dec,
    }

    # (c) Automatic $0 Dry-Run Micro-Swarm Preview (opt-in "full" flag for autopilot execute)
    queue_count = int(scan["queue_items"])
    rubric_count = int(scan["rubric_items"])
    triage_count = int(scan["triage_items"])
    primitive = (
        "rubric_judge"
        if (rubric_count > 0 and (rubric_count * 2 > queue_count or rubric_count > triage_count))
        else "triage"
    )
    m_active, m_enter, m_exit, m_dec, m_act_at, m_reason = _step_hysteresis(
        prev_msw,
        kill_switch_clear=ks_clear,
        auto_adapt_enabled=auto_adapt_enabled,
        explicit_user_config_absent=True,
        privacy_scope_allowed=True,
        zero_spend_or_approved=True,
        above_enter=(queue_count >= backlog_thr),
        below_exit=(queue_count < backlog_thr),
        enter_required=enter_req,
        exit_required=exit_req,
        iso_now=iso_now,
        enter_reason=f"backlog_queue={queue_count}>={backlog_thr}",
        exit_reason=f"relaxed_backlog_queue={queue_count}<{backlog_thr}",
        deadband_reason="hysteresis_deadband_backlog",
        explicit_reason="explicit_micro_swarm_config",
    )
    est_tokens_per_item = 600 if primitive == "rubric_judge" else 350
    est_tokens = (queue_count * est_tokens_per_item) if m_active else 0
    new_msw = {
        "active": m_active,
        "primitive": primitive if m_active else None,
        "item_count": queue_count if m_active else 0,
        "estimated_tokens": est_tokens,
        "estimated_cost_usd": 0.0,
        "eligible_for_autopilot_execute": bool(m_active and mode == "full" and ks_clear),
        "activated_at": m_act_at,
        "reason": m_reason,
        "enter_ticks": m_enter,
        "exit_ticks": m_exit,
        "gate_decision": m_dec,
    }

    actions_taken: list[str] = []
    if new_topo["active"] and not bool(prev_topo.get("active", False)):
        actions_taken.append(f"activated_ephemeral_topology:{new_topo['preset']}")
    elif not new_topo["active"] and bool(prev_topo.get("active", False)):
        actions_taken.append("relaxed_ephemeral_topology")
    if new_pool["active"] and not bool(prev_pool.get("active", False)):
        actions_taken.append(f"activated_auto_replica_pool:{len(active_replica_ids)}")
    elif not new_pool["active"] and bool(prev_pool.get("active", False)):
        actions_taken.append("relaxed_auto_replica_pool")
    if new_msw["active"] and not bool(prev_msw.get("active", False)):
        actions_taken.append(f"activated_micro_swarm_preview:{primitive}")
    elif not new_msw["active"] and bool(prev_msw.get("active", False)):
        actions_taken.append("relaxed_micro_swarm_preview")

    new_auto_section = {
        "mode": mode,
        "ephemeral_topology": new_topo,
        "auto_replica_pool": new_pool,
        "micro_swarm_preview": new_msw,
        "updated_at": iso_now,
    }

    def _comparable(sec: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "mode": sec.get("mode"),
            "ephemeral_topology": sec.get("ephemeral_topology"),
            "auto_replica_pool": sec.get("auto_replica_pool"),
            "micro_swarm_preview": sec.get("micro_swarm_preview"),
        }

    is_all_idle = (
        not new_topo["active"]
        and new_topo["enter_ticks"] == 0
        and new_topo["exit_ticks"] == 0
        and not new_pool["active"]
        and new_pool["enter_ticks"] == 0
        and new_pool["exit_ticks"] == 0
        and not new_msw["active"]
        and new_msw["enter_ticks"] == 0
        and new_msw["exit_ticks"] == 0
    )
    changed = _comparable(prev_auto) != _comparable(new_auto_section)
    should_persist = (not dry_run) and changed and (runtime_exists or not is_all_idle)
    persisted = False
    if should_persist:
        updated_doc = dict(runtime_doc)
        updated_doc.setdefault("version", 1)
        updated_doc["auto_adapt"] = new_auto_section
        persisted = _save_runtime_state_safe(root, store, updated_doc)

    # Top-level representative gate decision (strictest preemption first).
    all_decs = (t_dec, p_dec, m_dec)
    if "deny_kill_switch" in all_decs:
        top_dec = "deny_kill_switch"
    elif "skip_disabled" in all_decs:
        top_dec = "skip_disabled"
    elif "apply_adaptation" in all_decs:
        top_dec = "apply_adaptation"
    elif "hold_hysteresis" in all_decs:
        top_dec = "hold_hysteresis"
    elif "skip_explicit_config" in all_decs:
        top_dec = "skip_explicit_config"
    else:
        top_dec = "relax_below_threshold"

    return {
        "ok": True,
        "gate_decision": top_dec,
        "auto_adapt_mode": mode,
        "kill_switch_clear": ks_clear,
        "persisted": persisted,
        "ephemeral_topology": new_topo,
        "auto_replica_pool": new_pool,
        "micro_swarm_preview": new_msw,
        "actions_taken": actions_taken,
    }


def load_ephemeral_topology_overlay(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any] | None:
    """Return active ephemeral topology overlay from ``.cns-local/scale_runtime.json``, or ``None``.

    Fails closed (returns ``None``) when:
      - viewer lacks ``local_private`` visibility (zero existence oracle)
      - kill-switch is active
      - ``auto_adapt_mode == "off"`` or ``scale_advisor.enabled == false``
      - explicit user ``cns/topology.yaml`` or inline ``topology:`` exists
      - overlay is inactive or preset is invalid
    """
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    if not eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        return None
    root = Path(repo_root).expanduser().resolve()
    if not root.is_dir():
        return None
    store = cns_storage_git.GitPlainStore(root)
    if _is_kill_switch_active_safe(root, store, eff_viewer):
        return None
    repo_cfg = _load_repo_config_safe(root, store, eff_viewer)
    sa_cfg = _load_scale_advisor_config(repo_cfg)
    if not sa_cfg["enabled"] or sa_cfg["auto_adapt_mode"] not in ("safe_local", "full"):
        return None
    if _has_topology_configured(root, repo_cfg):
        return None
    rt_doc = _load_runtime_state_safe(root, store, eff_viewer)
    auto_sec = rt_doc.get("auto_adapt")
    if not isinstance(auto_sec, Mapping):
        return None
    topo = auto_sec.get("ephemeral_topology")
    if not isinstance(topo, Mapping) or not bool(topo.get("active", False)):
        return None
    preset = str(topo.get("preset") or "").strip()
    if preset not in _VALID_EPHEMERAL_PRESETS:
        return None
    return {
        "active": True,
        "preset": preset,
        "activated_at": topo.get("activated_at"),
        "reason": str(topo.get("reason") or ""),
        "source": "auto_adapt",
    }


def describe_scale_auto_adapt_status(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    exclude_private: bool = False,
) -> dict[str, Any]:
    """Return read-only status of active autonomous scale adaptations (strict PRIV-06 zero oracle)."""
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    if exclude_private or not eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        return {
            "available": False,
            "auto_adapt_mode": "off",
            "active_adaptations": [],
            "ephemeral_topology": None,
            "auto_replica_pool": None,
            "micro_swarm_preview": None,
        }
    root = Path(repo_root).expanduser().resolve()
    if not root.is_dir():
        return {
            "available": False,
            "auto_adapt_mode": "off",
            "active_adaptations": [],
            "ephemeral_topology": None,
            "auto_replica_pool": None,
            "micro_swarm_preview": None,
        }
    store = cns_storage_git.GitPlainStore(root)
    repo_cfg = _load_repo_config_safe(root, store, eff_viewer)
    sa_cfg = _load_scale_advisor_config(repo_cfg)
    mode = str(sa_cfg["auto_adapt_mode"]) if sa_cfg["enabled"] else "off"
    ks_active = _is_kill_switch_active_safe(root, store, eff_viewer)
    rt_doc = _load_runtime_state_safe(root, store, eff_viewer)
    auto_sec = rt_doc.get("auto_adapt") if isinstance(rt_doc.get("auto_adapt"), Mapping) else {}
    topo = auto_sec.get("ephemeral_topology") if isinstance(auto_sec.get("ephemeral_topology"), Mapping) else None
    pool = auto_sec.get("auto_replica_pool") if isinstance(auto_sec.get("auto_replica_pool"), Mapping) else None
    msw = auto_sec.get("micro_swarm_preview") if isinstance(auto_sec.get("micro_swarm_preview"), Mapping) else None

    active_names: list[str] = []
    if not ks_active and mode in ("safe_local", "full"):
        if topo and bool(topo.get("active", False)) and not _has_topology_configured(root, repo_cfg):
            active_names.append("ephemeral_topology")
        if pool and bool(pool.get("active", False)):
            active_names.append("auto_replica_pool")
        if msw and bool(msw.get("active", False)):
            active_names.append("micro_swarm_preview")

    return {
        "available": True,
        "auto_adapt_mode": mode,
        "kill_switch_clear": not ks_active,
        "active_adaptations": active_names,
        "ephemeral_topology": dict(topo) if topo is not None else None,
        "auto_replica_pool": dict(pool) if pool is not None else None,
        "micro_swarm_preview": dict(msw) if msw is not None else None,
    }


def evaluate_scale_advisories(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    exclude_private: bool = False,
    include_dismissed: bool = False,
    read_only_mode: bool = True,
    now_epoch: float | None = None,
) -> list[dict[str, Any]]:
    """Evaluate zero-cost read-only Scale & Workload Advisories for ``repo_root``.

    Strictly read-only, zero network calls, zero noise below thresholds.
    """
    root = Path(repo_root).expanduser().resolve()
    if not read_only_mode:
        # Gate fails closed when called in non-read-only mode (returns empty advisory list).
        return []
    if not root.is_dir():
        return []

    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    eff_now = float(now_epoch) if now_epoch is not None else time.time()
    store = cns_storage_git.GitPlainStore(root)

    repo_cfg = _load_repo_config_safe(root, store, eff_viewer)
    sa_cfg = _load_scale_advisor_config(repo_cfg)
    if not sa_cfg["enabled"]:
        return []

    dismissed_ids = _load_dismissed_hint_ids(root, store, eff_viewer, exclude_private=exclude_private)
    auto_status = describe_scale_auto_adapt_status(root, viewer=eff_viewer, exclude_private=exclude_private)
    active_auto_set = set(auto_status.get("active_adaptations") or ())
    auto_mode = str(auto_status.get("auto_adapt_mode") or "off")
    session_ids, session_groups = _collect_active_sessions(
        root,
        store,
        eff_viewer,
        exclude_private=exclude_private,
        now_epoch=eff_now,
    )
    scan = _scan_epics_and_cards(
        root,
        store,
        eff_viewer,
        exclude_private=exclude_private,
        repo_cfg=repo_cfg,
    )

    advisories: list[dict[str, Any]] = []

    # (a) Multi-agent topology recommendation
    all_active_agents = set(session_ids) | set(scan["active_claim_agents"])
    all_groups = set(session_groups) | set(scan["active_claim_groups"])
    active_count = len(all_active_agents)
    topo_configured = _has_topology_configured(root, repo_cfg)
    topo_dismissed = HINT_ID_TOPOLOGY in dismissed_ids
    topo_decision = evaluate_scale_advisor_gate(
        above_threshold=active_count >= sa_cfg["concurrent_agents_threshold"],
        feature_already_configured=topo_configured,
        hint_dismissed=topo_dismissed,
        privacy_scope_allowed=True,
        read_only_mode=read_only_mode,
    )
    if topo_decision == "recommend" or (include_dismissed and topo_decision == "skip_dismissed"):
        preset = (
            "peer_to_peer_groups"
            if (active_count >= sa_cfg["peer_to_peer_groups_threshold"] or len(all_groups) >= 2)
            else "hierarchical"
        )
        cmd = f"cns topology plan --preset {preset} --json"
        advisories.append(
            {
                "hint_id": HINT_ID_TOPOLOGY,
                "category": "topology",
                "severity": "info",
                "gate_decision": topo_decision,
                "dismissed": topo_dismissed,
                "observed": active_count,
                "threshold": sa_cfg["concurrent_agents_threshold"],
                "recommended_preset": preset,
                "command": cmd,
                "dismiss_command": f"cns hints dismiss {HINT_ID_TOPOLOGY}",
                "title": "Multi-Agent Topology Recommendation",
                "auto_adapt_active": "ephemeral_topology" in active_auto_set,
                "auto_adapt_mode": auto_mode,
                "message": (
                    f"{active_count} active agents/sessions detected without cns/topology.yaml. "
                    f"Preview `{preset}` topology with `{cmd}`."
                ),
            }
        )

    # (b) Micro-swarm backlog / inbox triage recommendation
    queue_count = int(scan["queue_items"])
    rubric_count = int(scan["rubric_items"])
    triage_count = int(scan["triage_items"])
    msw_dismissed = HINT_ID_MICRO_SWARM in dismissed_ids
    msw_decision = evaluate_scale_advisor_gate(
        above_threshold=queue_count >= sa_cfg["backlog_queue_threshold"],
        feature_already_configured=False,
        hint_dismissed=msw_dismissed,
        privacy_scope_allowed=True,
        read_only_mode=read_only_mode,
    )
    if msw_decision == "recommend" or (include_dismissed and msw_decision == "skip_dismissed"):
        primitive = (
            "rubric_judge"
            if (rubric_count > 0 and (rubric_count * 2 > queue_count or rubric_count > triage_count))
            else "triage"
        )
        cmd = f"cns micro-swarm run --primitive {primitive} --items-file <file> --json"
        advisories.append(
            {
                "hint_id": HINT_ID_MICRO_SWARM,
                "category": "micro_swarm",
                "severity": "info",
                "gate_decision": msw_decision,
                "dismissed": msw_dismissed,
                "observed": queue_count,
                "threshold": sa_cfg["backlog_queue_threshold"],
                "recommended_primitive": primitive,
                "dry_run_only": True,
                "command": cmd,
                "dismiss_command": f"cns hints dismiss {HINT_ID_MICRO_SWARM}",
                "title": "Micro-Swarm Backlog Queue Recommendation",
                "auto_adapt_active": "micro_swarm_preview" in active_auto_set,
                "auto_adapt_mode": auto_mode,
                "message": (
                    f"{queue_count} untriaged inbox / open classification or rubric cards queued. "
                    f"Estimate a $0 dry-run with `{cmd}`."
                ),
            }
        )

    # (c) Local/LAN inference replica pool recommendation
    ep_info = _inspect_local_endpoints(
        root,
        store,
        eff_viewer,
        exclude_private=exclude_private,
    )
    ep_count = int(ep_info["endpoint_count"])
    pool_dismissed = HINT_ID_REPLICA_POOL in dismissed_ids
    pool_decision = evaluate_scale_advisor_gate(
        above_threshold=ep_count >= sa_cfg["local_endpoints_threshold"],
        feature_already_configured=bool(ep_info["pool_configured"]),
        hint_dismissed=pool_dismissed,
        privacy_scope_allowed=bool(ep_info["privacy_scope_allowed"]),
        read_only_mode=read_only_mode,
    )
    if pool_decision == "recommend" or (include_dismissed and pool_decision == "skip_dismissed"):
        cmd = "cns models pool status --json"
        advisories.append(
            {
                "hint_id": HINT_ID_REPLICA_POOL,
                "category": "replica_pool",
                "severity": "info",
                "gate_decision": pool_decision,
                "dismissed": pool_dismissed,
                "observed": ep_count,
                "threshold": sa_cfg["local_endpoints_threshold"],
                "command": cmd,
                "dismiss_command": f"cns hints dismiss {HINT_ID_REPLICA_POOL}",
                "title": "Local Replica Pool Recommendation",
                "auto_adapt_active": "auto_replica_pool" in active_auto_set,
                "auto_adapt_mode": auto_mode,
                "message": (
                    f"{ep_count} unpooled local/LAN inference endpoints configured in .cns-local/models.json. "
                    f"Check KV prefix-cache pooling with `{cmd}`."
                ),
            }
        )

    return advisories


def format_scale_advisories_text(advisories: Sequence[Mapping[str, Any]] | None) -> str:
    """Format active scale advisories as concise plain-English text (empty string when none)."""
    items = [a for a in (advisories or ()) if isinstance(a, Mapping)]
    if not items:
        return ""
    lines: list[str] = ["Scale & Workload Advisories (read-only):"]
    for item in items:
        title = str(item.get("title") or item.get("hint_id") or "Advisory").strip()
        msg = str(item.get("message") or "").strip()
        dismiss_cmd = str(item.get("dismiss_command") or "").strip()
        suffix = f" (Dismiss: `{dismiss_cmd}`)" if dismiss_cmd else ""
        lines.append(f"  - [{title}] {msg}{suffix}")
    return "\n".join(lines)


__all__ = [
    "DEFAULT_AUTO_ADAPT_MODE",
    "DEFAULT_BACKLOG_QUEUE_THRESHOLD",
    "DEFAULT_CONCURRENT_AGENTS_THRESHOLD",
    "DEFAULT_HYSTERESIS_ENTER_TICKS",
    "DEFAULT_HYSTERESIS_EXIT_TICKS",
    "DEFAULT_LOCAL_ENDPOINTS_THRESHOLD",
    "DEFAULT_PEER_TO_PEER_GROUPS_THRESHOLD",
    "DEFAULT_TOPOLOGY_EXIT_AGENTS",
    "HINT_ID_MICRO_SWARM",
    "HINT_ID_REPLICA_POOL",
    "HINT_ID_TOPOLOGY",
    "LOCAL_INFERENCE_PROVIDERS",
    "SCALE_ADVISOR_HINT_IDS",
    "SCALE_RUNTIME_REL_KEY",
    "VALID_AUTO_ADAPT_MODES",
    "VALID_SCALE_ADVISOR_DECISIONS",
    "VALID_SCALE_AUTO_ADAPT_DECISIONS",
    "describe_scale_auto_adapt_status",
    "evaluate_and_apply_scale_auto_adapt",
    "evaluate_scale_advisories",
    "evaluate_scale_advisor_gate",
    "evaluate_scale_auto_adapt_gate",
    "format_scale_advisories_text",
    "load_ephemeral_topology_overlay",
]
