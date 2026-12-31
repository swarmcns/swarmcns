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
import re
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
    {"completed", "done", "offline", "stopped", "exited", "archived", "expired", "inactive"}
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

_PRESENCE_DEFAULT_MAX_AGE_SECONDS: float = 86400.0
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
    return {
        "enabled": enabled,
        "concurrent_agents_threshold": concurrent_thr,
        "peer_to_peer_groups_threshold": p2p_thr,
        "backlog_queue_threshold": backlog_thr,
        "local_endpoints_threshold": endpoints_thr,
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
    else:
        if ip_obj in ipaddress.ip_network("fe80::/10") or ip_obj in ipaddress.ip_network("fd00:ec2::/64"):
            return True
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
        }

    data: dict[str, Any] | None = None
    for rel_key in (".cns-local/models.json", ".eos-local/models.json"):
        loaded = _spi_read_json_safe(root, store, rel_key, viewer)
        if isinstance(loaded, dict):
            data = loaded
            break
    if data is None:
        return {
            "privacy_scope_allowed": True,
            "endpoint_count": 0,
            "pool_configured": False,
        }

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
            host, port = _parse_url_host_port(base_url)
            if host:
                clean_host = host.strip().lower().rstrip(".")
                if clean_host in ("metadata.google.internal", "metadata.goog"):
                    continue
                try:
                    ip_obj = ipaddress.ip_address(clean_host.split("%", 1)[0])
                except ValueError:
                    ip_obj = None
                if ip_obj is not None and _is_blocked_metadata_ip(ip_obj):
                    continue
            is_local = (provider in LOCAL_INFERENCE_PROVIDERS) or _is_local_or_lan_host(host)
            if not is_local:
                continue
            if host:
                dedup_key = f"{host}:{port or 'default'}"
            else:
                dedup_key = f"{provider or 'local'}:{item_key.strip().lower()}"
            seen_endpoints.add(dedup_key)

    return {
        "privacy_scope_allowed": True,
        "endpoint_count": len(seen_endpoints),
        "pool_configured": pool_configured,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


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
    "DEFAULT_BACKLOG_QUEUE_THRESHOLD",
    "DEFAULT_CONCURRENT_AGENTS_THRESHOLD",
    "DEFAULT_LOCAL_ENDPOINTS_THRESHOLD",
    "DEFAULT_PEER_TO_PEER_GROUPS_THRESHOLD",
    "HINT_ID_MICRO_SWARM",
    "HINT_ID_REPLICA_POOL",
    "HINT_ID_TOPOLOGY",
    "LOCAL_INFERENCE_PROVIDERS",
    "SCALE_ADVISOR_HINT_IDS",
    "VALID_SCALE_ADVISOR_DECISIONS",
    "evaluate_scale_advisories",
    "evaluate_scale_advisor_gate",
    "format_scale_advisories_text",
]
