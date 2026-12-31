"""Declarative Per-Role Communication Topologies & Hard Budget Gates (SwarmCNS v2.17.0).

Pure Python stdlib + PyYAML (via ``cns_config.yaml_safe_load``) module.
100% offline (zero direct network imports) and zero raw file IO (all disk
reads/writes route through ``cns_storage`` / ``ArtifactStoreProvider``).

Precedence for loading a repository topology:
  1. Explicit ``topology_file`` (``--topology-file``)
  2. ``cns/topology.yaml``
  3. Inline ``topology:`` block inside ``cns/cns_repo_config.yaml``

When none of those sources exist, :func:`load_topology` returns ``None`` so
Tier-0 solo repositories incur zero overhead and bypass enforcement entirely.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
from typing import Any, Mapping, Sequence

try:
    import cns_config  # type: ignore[import-not-found]
    import cns_storage  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]
    from . import cns_storage  # type: ignore[no-redef]


TOPOLOGY_SCHEMA_VERSION: int = 1
MAX_TOPOLOGY_FILE_BYTES: int = 64 * 1024
MAX_TOPOLOGY_FILE_LINES: int = 500
MAX_MESSAGE_BYTES: int = 2048

MIN_GROUP_SIZE: int = 2
MAX_GROUP_SIZE: int = 32
MIN_NUM_GROUPS: int = 1
MAX_NUM_GROUPS: int = 64
MIN_EXPANDER_DEGREE: int = 1
MAX_EXPANDER_DEGREE: int = 4
MIN_ROUNDS: int = 1
MAX_ROUNDS: int = 64

MAX_ROLE_NAME_LEN: int = 64
MAX_CHANNEL_NAME_LEN: int = 64
MAX_AGENT_ID_LEN: int = 128
MAX_DENIAL_DETAIL_LEN: int = 160
MAX_DENIAL_AUDIT_ROWS_READ: int = 500

VALID_PRESETS: tuple[str, ...] = (
    "peer_to_peer_groups",
    "hierarchical",
    "debate",
    "relay",
    "custom",
)
VALID_COST_TIERS: tuple[str, ...] = ("zero", "low", "standard", "frontier")
COST_TIER_RANK: dict[str, int] = {
    "zero": 0,
    "low": 1,
    "standard": 2,
    "frontier": 3,
}
SCOPE_RANK: dict[str, int] = {
    "public": 0,
    "repo_private": 1,
    "local_private": 2,
}
VALID_ACTION_KINDS: tuple[str, ...] = ("post", "read", "model_call")
VALID_DENIAL_REASONS: tuple[str, ...] = (
    "channel_disallowed",
    "send_budget_exhausted",
    "char_limit_exceeded",
    "model_disallowed",
    "scope_widening",
    "spoofed_sender",
)
VALID_GATE_DECISIONS: tuple[str, ...] = (
    "allow",
    "allow_owner_override",
    "deny_scope_widening",
    "deny_spoofed_sender",
    "deny_channel_disallowed",
    "deny_budget_exhausted",
    "deny_model_disallowed",
)

PANEL_FORMAT_TO_TOPOLOGY_PRESET: dict[str, str] = {
    "formal_debate": "debate",
    "roundtable": "peer_to_peer_groups",
    "open_dialectic": "hierarchical",
    "advisory_review": "relay",
}

OWNER_ROLE_NAME: str = "owner"
TOPOLOGY_RELATIVE_PATH: str = "cns/topology.yaml"
DEFAULT_BINDINGS_FILENAME: str = "topology_bindings.json"
DEFAULT_DENIALS_FILENAME: str = "topology_denials.jsonl"

_ALLOWED_TOP_KEYS: frozenset[str] = frozenset({
    "schema_version",
    "preset",
    "epoch",
    "group_size",
    "num_groups",
    "expander_degree",
    "max_rounds",
    "enforce_sender_binding",
    "roles",
    "channels",
})
_ALLOWED_ROLE_KEYS: frozenset[str] = frozenset({
    "direct",
    "read",
    "post",
    "model",
    "max_cost_tier",
    "max_sends",
    "max_chars",
    "max_read",
    "max_read_chars",
})
_ALLOWED_CHANNEL_KEYS: frozenset[str] = frozenset({
    "max_scope",
    "allowed_roles",
})

FORBIDDEN_EXECUTABLE_SUFFIXES: tuple[str, ...] = (
    ".py",
    ".pyw",
    ".sh",
    ".bash",
    ".zsh",
    ".fish",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".rb",
    ".pl",
    ".php",
    ".exe",
    ".bat",
    ".cmd",
    ".ps1",
    ".bin",
    ".so",
    ".dylib",
    ".dll",
)
FORBIDDEN_EXECUTABLE_KEYS: frozenset[str] = frozenset({
    "command",
    "cmd",
    "exec",
    "execute",
    "script",
    "scripts",
    "hook",
    "hooks",
    "shell",
    "eval",
    "python",
    "run",
    "entrypoint",
    "subprocess",
    "args",
    "handler",
    "plugin",
    "module",
    "import",
    "imports",
    "code",
    "bash",
    "sh",
})

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_GROUP_ID_RE = re.compile(r"^g([0-9]|[1-5][0-9]|6[0-3])$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SECRET_LIKELY_RE = re.compile(
    r"(?i)(sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{10,}|Bearer\s+\S+|api[_-]?key\s*[:=]\s*\S+)"
)


class TopologyError(ValueError):
    """Base error for declarative topology operations."""


class TopologyValidationError(TopologyError):
    """Raised when a topology schema, file, or preset fails strict validation."""


class TopologyAccessDeniedError(PermissionError, TopologyError):
    """Raised when a topology gate denies an action."""

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        decision: str,
        audit_row: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = sanitize_denial_reason(reason)
        self.decision = decision
        self.audit_row = dict(audit_row) if audit_row is not None else None


@dataclass(frozen=True)
class RoleAccess:
    """Declarative per-role communication, channel, model, and budget policy."""

    direct: tuple[str, ...] = ()
    read: tuple[str, ...] = ()
    post: tuple[str, ...] = ()
    model: str | None = None
    max_cost_tier: str = "standard"
    max_sends: int = 16
    max_chars: int = MAX_MESSAGE_BYTES
    max_read: int = 32
    max_read_chars: int = 16384

    def to_dict(self) -> dict[str, Any]:
        return {
            "direct": list(self.direct),
            "read": list(self.read),
            "post": list(self.post),
            "model": self.model,
            "max_cost_tier": self.max_cost_tier,
            "max_sends": self.max_sends,
            "max_chars": self.max_chars,
            "max_read": self.max_read,
            "max_read_chars": self.max_read_chars,
        }


@dataclass(frozen=True)
class ChannelSpec:
    """Declarative channel scope ceiling and optional role allowlist."""

    name: str
    max_scope: str = "local_private"
    allowed_roles: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "max_scope": self.max_scope,
            "allowed_roles": list(self.allowed_roles),
        }


@dataclass(frozen=True)
class TopologySpec:
    """Validated immutable topology specification."""

    schema_version: int
    preset: str
    epoch: int
    group_size: int
    num_groups: int
    expander_degree: int
    max_rounds: int
    enforce_sender_binding: bool
    roles: dict[str, RoleAccess]
    channels: dict[str, ChannelSpec]
    source: str
    chord_edges: tuple[tuple[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "preset": self.preset,
            "epoch": self.epoch,
            "group_size": self.group_size,
            "num_groups": self.num_groups,
            "expander_degree": self.expander_degree,
            "max_rounds": self.max_rounds,
            "enforce_sender_binding": self.enforce_sender_binding,
            "source": self.source,
            "chord_edges": [list(edge) for edge in self.chord_edges],
            "roles": {name: role.to_dict() for name, role in sorted(self.roles.items())},
            "channels": {name: spec.to_dict() for name, spec in sorted(self.channels.items())},
        }


@dataclass(frozen=True)
class HostSenderBinding:
    """Host-bound sender identity tuple (S4 defense against role spoofing)."""

    agent_id: str
    role: str
    group_id: str | None = None
    topology_epoch: int = 1
    source: str = "host"

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "role": self.role,
            "group_id": self.group_id,
            "topology_epoch": self.topology_epoch,
            "source": self.source,
        }


# ---------------------------------------------------------------------------
# Pure Finite Gate (Lean #118 — 3 * 2^6 = 192 states)
# ---------------------------------------------------------------------------


def is_owner_role_binding(role_name: str | None) -> bool:
    """Return True iff ``role_name`` matches the reserved ``owner`` role."""
    return str(role_name or "").strip().lower() == OWNER_ROLE_NAME


def evaluate_topology_access_gate(
    action_kind: str,
    is_human_owner_or_leader: bool,
    sender_identity_host_bound: bool,
    edge_permitted: bool,
    within_send_and_char_budget: bool,
    model_tier_allowed: bool,
    scope_monotonic_priv06_ok: bool,
) -> str:
    """Pure finite topology access decision table matching ``TopologyAccessGateMatrix.lean``.

    State space: ``3 * 2^6 = 192`` states.
    """
    kind = str(action_kind or "").strip().lower()
    if kind not in VALID_ACTION_KINDS:
        raise TopologyValidationError(
            f"action_kind must be one of {', '.join(VALID_ACTION_KINDS)}; got {action_kind!r}"
        )
    if not bool(scope_monotonic_priv06_ok):
        return "deny_scope_widening"
    if bool(is_human_owner_or_leader):
        return "allow_owner_override"
    if not bool(sender_identity_host_bound):
        return "deny_spoofed_sender"
    if not bool(edge_permitted):
        return "deny_channel_disallowed"
    if not bool(within_send_and_char_budget):
        return "deny_budget_exhausted"
    if kind == "model_call" and not bool(model_tier_allowed):
        return "deny_model_disallowed"
    return "allow"


# ---------------------------------------------------------------------------
# Pure Helpers: Scope, Cost Tier, Graph, Cycles, Sanitization
# ---------------------------------------------------------------------------


def scope_rank(scope_id: str | None, *, default_for_unknown: int = 2) -> int:
    """Return monotonic numeric rank for a privacy scope (``public=0 < repo_private=1 < local_private=2``)."""
    clean = str(scope_id or "").strip().lower()
    if not clean:
        return default_for_unknown
    if clean in ("local_private", "private", "internal"):
        return 2
    if clean in ("repo_private", "tracked"):
        return 1
    if clean == "public":
        return 0
    return default_for_unknown


def check_scope_monotonic(src_scope: str | None, dst_max_scope: str | None) -> bool:
    """Return True iff ``src_scope`` does not widen beyond ``dst_max_scope`` (fail-closed)."""
    src_r = scope_rank(src_scope, default_for_unknown=2)
    dst_r = scope_rank(dst_max_scope, default_for_unknown=0)
    return src_r <= dst_r


def cost_tier_allowed(requested_tier: str | None, role_max_tier: str) -> bool:
    """Return True iff ``requested_tier`` does not exceed ``role_max_tier``."""
    max_clean = str(role_max_tier or "").strip().lower()
    if max_clean not in COST_TIER_RANK:
        return False
    if requested_tier is None or not str(requested_tier).strip():
        return True
    req_clean = str(requested_tier).strip().lower()
    if req_clean not in COST_TIER_RANK:
        return False
    return COST_TIER_RANK[req_clean] <= COST_TIER_RANK[max_clean]


def infer_cost_tier_for_model(model: str | None) -> str:
    """Conservative heuristic cost-tier classification when callers pass only a model name."""
    low = str(model or "").strip().lower()
    if not low:
        return "zero"
    if any(tok in low for tok in ("ollama", "vllm", "sglang", "llamacpp", "llama.cpp", "local", "localhost")):
        return "zero"
    if any(tok in low for tok in ("opus", "ultra", "frontier", "o1-pro", "o3-pro", "gpt-5-pro")):
        return "frontier"
    if any(tok in low for tok in ("flash-lite", "mini", "nano", "haiku", "micro", "small", "lite")):
        return "low"
    return "standard"


def compute_chord_expander_edges(num_groups: int, expander_degree: int = 2) -> tuple[tuple[str, str], ...]:
    """Compute deterministic O(1)-degree chord expander bridges ``g_i -> g_{(i + 2^k) mod G}``."""
    g_count = _require_int_in_range(num_groups, "num_groups", MIN_NUM_GROUPS, MAX_NUM_GROUPS)
    degree = _require_int_in_range(expander_degree, "expander_degree", MIN_EXPANDER_DEGREE, MAX_EXPANDER_DEGREE)
    if g_count <= 1:
        return ()
    edges: set[tuple[str, str]] = set()
    for i in range(g_count):
        src = f"g{i}"
        for k in range(degree):
            step = 1 << k
            dst_idx = (i + step) % g_count
            if dst_idx != i:
                edges.add((src, f"g{dst_idx}"))
    return tuple(sorted(edges))


def detect_role_cycles(roles: Mapping[str, RoleAccess]) -> list[list[str]]:
    """Detect directed cycles in ``RoleAccess.direct`` edges (including self-loops)."""
    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []
    cycles: list[list[str]] = []

    def _dfs(node: str) -> None:
        color[node] = 1
        stack.append(node)
        spec = roles.get(node)
        targets = spec.direct if spec is not None else ()
        for nxt in targets:
            if nxt not in roles:
                continue
            state = color.get(nxt, 0)
            if state == 1:
                idx = stack.index(nxt)
                cycles.append(stack[idx:] + [nxt])
            elif state == 0:
                _dfs(nxt)
        stack.pop()
        color[node] = 2

    for role_name in sorted(roles):
        if color.get(role_name, 0) == 0:
            _dfs(role_name)
    return cycles


def resolve_panel_topology_preset(panel_format: str) -> str:
    """Map ``/cns-panel`` formats to built-in topology presets."""
    clean = str(panel_format or "").strip().lower()
    if clean in PANEL_FORMAT_TO_TOPOLOGY_PRESET:
        return PANEL_FORMAT_TO_TOPOLOGY_PRESET[clean]
    raise TopologyValidationError(
        f"Unsupported panel_format {panel_format!r} for topology mapping; "
        f"expected one of {', '.join(sorted(PANEL_FORMAT_TO_TOPOLOGY_PRESET))}"
    )


def sanitize_denial_reason(reason: str) -> str:
    clean = str(reason or "").strip().lower()
    if clean in VALID_DENIAL_REASONS:
        return clean
    return "channel_disallowed"


def _sanitize_token(raw: Any, *, max_len: int = MAX_DENIAL_DETAIL_LEN) -> str:
    s = str(raw or "")
    s = _CTRL_RE.sub(" ", s)
    s = _SECRET_LIKELY_RE.sub("[REDACTED]", s)
    s = " ".join(s.split()).strip()
    if len(s) > max_len:
        return s[: max_len - 3].rstrip() + "..."
    return s


def build_denial_audit_row(
    *,
    reason: str,
    decision: str,
    agent_id: str,
    role: str | None = None,
    action_kind: str = "post",
    target: str | None = None,
    channel: str | None = None,
    topology_epoch: int = 1,
    detail: str = "",
) -> dict[str, Any]:
    """Build a compact, sanitized metadata-only denial audit row (never includes raw message body)."""
    return {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "reason": sanitize_denial_reason(reason),
        "decision": _sanitize_token(decision, max_len=48),
        "action": _sanitize_token(action_kind, max_len=24),
        "agent_id": _sanitize_token(agent_id, max_len=MAX_AGENT_ID_LEN),
        "role": _sanitize_token(role or "", max_len=MAX_ROLE_NAME_LEN) or None,
        "target": _sanitize_token(target or "", max_len=MAX_CHANNEL_NAME_LEN) or None,
        "channel": _sanitize_token(channel or "", max_len=MAX_CHANNEL_NAME_LEN) or None,
        "topology_epoch": int(topology_epoch),
        "detail": _sanitize_token(detail, max_len=MAX_DENIAL_DETAIL_LEN),
    }


def check_group_edge_allowed(
    topology: TopologySpec,
    src_group: str | None,
    dst_group: str | None,
    *,
    src_role: str | None = None,
    dst_role: str | None = None,
) -> bool:
    """Enforce chord-expander bridge reachability in ``peer_to_peer_groups`` topologies.

    Fails closed when ``preset == 'peer_to_peer_groups'`` and ``num_groups > 1``
    if either endpoint lacks a group_id and is not a coordinator / all-channel role.
    """
    if topology.preset != "peer_to_peer_groups" or topology.num_groups <= 1:
        return True

    def _is_all_channel_or_coordinator(role_name: str | None) -> bool:
        if not role_name:
            return False
        clean_r = str(role_name).strip()
        if clean_r == "coordinator":
            return True
        racc = topology.roles.get(clean_r)
        return bool(racc is not None and "all" in racc.read and "all" in racc.post)

    if _is_all_channel_or_coordinator(src_role) or _is_all_channel_or_coordinator(dst_role):
        return True
    if not src_group or not dst_group:
        return False
    sg = str(src_group).strip().lower()
    dg = str(dst_group).strip().lower()
    if sg == dg:
        return True
    return (sg, dg) in set(topology.chord_edges)


# ---------------------------------------------------------------------------
# Strict Validation Helpers
# ---------------------------------------------------------------------------


def _require_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise TopologyValidationError(f"{field} must be a boolean; got {type(val).__name__}")
    return val


def _require_int_in_range(val: Any, field: str, lo: int, hi: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise TopologyValidationError(f"{field} must be an integer; got {type(val).__name__}")
    if val < lo or val > hi:
        raise TopologyValidationError(f"{field} must be between {lo} and {hi}; got {val}")
    return val


def _require_non_negative_int(val: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise TopologyValidationError(f"{field} must be an integer; got {type(val).__name__}")
    if val < 0:
        raise TopologyValidationError(f"{field} must be non-negative; got {val}")
    if maximum is not None and val > maximum:
        raise TopologyValidationError(f"{field} must be <= {maximum}; got {val}")
    return val


def _require_name(val: Any, field: str, *, max_len: int = MAX_ROLE_NAME_LEN) -> str:
    if not isinstance(val, str):
        raise TopologyValidationError(f"{field} must be a string; got {type(val).__name__}")
    clean = val.strip()
    if not clean or len(clean) > max_len or not _NAME_RE.fullmatch(clean):
        raise TopologyValidationError(f"Invalid {field} name {val!r}")
    return clean


def _require_str_tuple(val: Any, field: str) -> tuple[str, ...]:
    if val is None:
        return ()
    if not isinstance(val, (list, tuple)):
        raise TopologyValidationError(f"{field} must be a list of strings; got {type(val).__name__}")
    out: list[str] = []
    seen: set[str] = set()
    for item in val:
        clean = _require_name(item, f"{field}[]")
        if clean not in seen:
            seen.add(clean)
            out.append(clean)
    return tuple(out)


def _scan_forbidden_executable_keys(obj: Any, *, path: str = "topology") -> None:
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            key_str = str(k).strip().lower()
            if key_str in FORBIDDEN_EXECUTABLE_KEYS:
                raise TopologyValidationError(
                    f"Forbidden executable key {k!r} at {path}; topologies must be strictly declarative."
                )
            _scan_forbidden_executable_keys(v, path=f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _scan_forbidden_executable_keys(item, path=f"{path}[{idx}]")


def _validate_role_access(role_name: str, raw: Any) -> RoleAccess:
    if not isinstance(raw, Mapping):
        raise TopologyValidationError(f"roles.{role_name} must be a mapping")
    _scan_forbidden_executable_keys(raw, path=f"roles.{role_name}")
    extra = sorted(set(str(k) for k in raw.keys()) - _ALLOWED_ROLE_KEYS)
    if extra:
        raise TopologyValidationError(
            f"Unknown keys in roles.{role_name} (additionalProperties: false): {', '.join(extra)}"
        )
    direct = _require_str_tuple(raw.get("direct", ()), f"roles.{role_name}.direct")
    read = _require_str_tuple(raw.get("read", ()), f"roles.{role_name}.read")
    post = _require_str_tuple(raw.get("post", ()), f"roles.{role_name}.post")

    raw_model = raw.get("model")
    model: str | None = None
    if raw_model is not None:
        if not isinstance(raw_model, str) or not raw_model.strip():
            raise TopologyValidationError(f"roles.{role_name}.model must be a non-empty string or null")
        model = raw_model.strip()

    raw_tier = raw.get("max_cost_tier", "standard")
    if not isinstance(raw_tier, str):
        raise TopologyValidationError(f"roles.{role_name}.max_cost_tier must be a string")
    tier = raw_tier.strip().lower()
    if tier not in VALID_COST_TIERS:
        raise TopologyValidationError(
            f"roles.{role_name}.max_cost_tier must be one of {', '.join(VALID_COST_TIERS)}; got {raw_tier!r}"
        )

    max_sends = _require_non_negative_int(raw.get("max_sends", 16), f"roles.{role_name}.max_sends")
    max_chars = _require_non_negative_int(
        raw.get("max_chars", MAX_MESSAGE_BYTES),
        f"roles.{role_name}.max_chars",
        maximum=MAX_MESSAGE_BYTES,
    )
    max_read = _require_non_negative_int(raw.get("max_read", 32), f"roles.{role_name}.max_read")
    max_read_chars = _require_non_negative_int(raw.get("max_read_chars", 16384), f"roles.{role_name}.max_read_chars")

    return RoleAccess(
        direct=direct,
        read=read,
        post=post,
        model=model,
        max_cost_tier=tier,
        max_sends=max_sends,
        max_chars=max_chars,
        max_read=max_read,
        max_read_chars=max_read_chars,
    )


def _validate_channel_spec(ch_name: str, raw: Any, *, known_roles: frozenset[str]) -> ChannelSpec:
    clean_name = _require_name(ch_name, "channels key", max_len=MAX_CHANNEL_NAME_LEN)
    if not isinstance(raw, Mapping):
        raise TopologyValidationError(f"channels.{clean_name} must be a mapping")
    _scan_forbidden_executable_keys(raw, path=f"channels.{clean_name}")
    extra = sorted(set(str(k) for k in raw.keys()) - _ALLOWED_CHANNEL_KEYS)
    if extra:
        raise TopologyValidationError(
            f"Unknown keys in channels.{clean_name} (additionalProperties: false): {', '.join(extra)}"
        )
    raw_scope = raw.get("max_scope", "local_private")
    if not isinstance(raw_scope, str) or raw_scope.strip().lower() not in SCOPE_RANK:
        raise TopologyValidationError(
            f"channels.{clean_name}.max_scope must be one of {', '.join(SCOPE_RANK)}; got {raw_scope!r}"
        )
    max_scope = raw_scope.strip().lower()
    allowed_roles = _require_str_tuple(raw.get("allowed_roles", ()), f"channels.{clean_name}.allowed_roles")
    unknown_roles = [r for r in allowed_roles if r not in known_roles]
    if unknown_roles:
        raise TopologyValidationError(
            f"channels.{clean_name}.allowed_roles references unknown role(s): {', '.join(unknown_roles)}"
        )
    return ChannelSpec(name=clean_name, max_scope=max_scope, allowed_roles=allowed_roles)


# ---------------------------------------------------------------------------
# Built-In Presets
# ---------------------------------------------------------------------------


def _preset_roles(preset: str) -> dict[str, RoleAccess]:
    if preset == "peer_to_peer_groups":
        return {
            "coordinator": RoleAccess(
                direct=("facilitator", "member", "verifier"),
                read=("all", "group", "bridge", "status", "review", "audit"),
                post=("all", "group", "bridge", "status", "review"),
                max_cost_tier="frontier",
                max_sends=64,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=100,
                max_read_chars=65536,
            ),
            "facilitator": RoleAccess(
                direct=("coordinator", "member", "verifier"),
                read=("group", "bridge", "status", "review"),
                post=("group", "bridge", "status", "review"),
                max_cost_tier="standard",
                max_sends=32,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=64,
                max_read_chars=32768,
            ),
            "member": RoleAccess(
                direct=("member", "facilitator", "verifier"),
                read=("group", "bridge", "status"),
                post=("group", "bridge", "status"),
                max_cost_tier="low",
                max_sends=16,
                max_chars=1024,
                max_read=32,
                max_read_chars=16384,
            ),
            "verifier": RoleAccess(
                direct=("coordinator", "facilitator", "member"),
                read=("group", "bridge", "status", "review", "audit"),
                post=("review", "status", "audit"),
                max_cost_tier="standard",
                max_sends=16,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=64,
                max_read_chars=32768,
            ),
        }
    if preset == "hierarchical":
        return {
            "director": RoleAccess(
                direct=("manager", "verifier"),
                read=("all", "directives", "reports", "review", "audit"),
                post=("all", "directives", "reports", "review"),
                max_cost_tier="frontier",
                max_sends=64,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=100,
                max_read_chars=65536,
            ),
            "manager": RoleAccess(
                direct=("worker",),
                read=("directives", "team", "reports", "review"),
                post=("team", "reports", "escalations"),
                max_cost_tier="standard",
                max_sends=32,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=64,
                max_read_chars=32768,
            ),
            "worker": RoleAccess(
                direct=(),
                read=("team", "directives"),
                post=("reports", "escalations"),
                max_cost_tier="low",
                max_sends=16,
                max_chars=1024,
                max_read=32,
                max_read_chars=16384,
            ),
            "verifier": RoleAccess(
                direct=(),
                read=("directives", "team", "reports", "review", "audit"),
                post=("review", "reports", "audit"),
                max_cost_tier="standard",
                max_sends=16,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=64,
                max_read_chars=32768,
            ),
        }
    if preset == "debate":
        return {
            "moderator": RoleAccess(
                direct=("proponent", "opponent", "judge"),
                read=("all", "debate", "evidence", "verdict"),
                post=("all", "debate", "evidence"),
                max_cost_tier="standard",
                max_sends=32,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=64,
                max_read_chars=32768,
            ),
            "proponent": RoleAccess(
                direct=("moderator", "opponent", "judge"),
                read=("debate", "evidence", "verdict"),
                post=("debate", "evidence"),
                max_cost_tier="standard",
                max_sends=12,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=32,
                max_read_chars=16384,
            ),
            "opponent": RoleAccess(
                direct=("moderator", "proponent", "judge"),
                read=("debate", "evidence", "verdict"),
                post=("debate", "evidence"),
                max_cost_tier="standard",
                max_sends=12,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=32,
                max_read_chars=16384,
            ),
            "judge": RoleAccess(
                direct=("moderator",),
                read=("debate", "evidence", "verdict"),
                post=("verdict", "debate"),
                max_cost_tier="frontier",
                max_sends=8,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=64,
                max_read_chars=32768,
            ),
        }
    if preset == "relay":
        return {
            "intake": RoleAccess(
                direct=("processor",),
                read=("ingress", "relay_status"),
                post=("stage_1", "relay_status"),
                max_cost_tier="zero",
                max_sends=16,
                max_chars=1024,
                max_read=32,
                max_read_chars=16384,
            ),
            "processor": RoleAccess(
                direct=("reviewer",),
                read=("stage_1", "relay_status"),
                post=("stage_2", "relay_status"),
                max_cost_tier="low",
                max_sends=16,
                max_chars=1536,
                max_read=32,
                max_read_chars=16384,
            ),
            "reviewer": RoleAccess(
                direct=("sink",),
                read=("stage_2", "relay_status"),
                post=("stage_3", "relay_status"),
                max_cost_tier="standard",
                max_sends=16,
                max_chars=MAX_MESSAGE_BYTES,
                max_read=32,
                max_read_chars=16384,
            ),
            "sink": RoleAccess(
                direct=(),
                read=("stage_3", "relay_status"),
                post=("outbox", "relay_status"),
                max_cost_tier="zero",
                max_sends=16,
                max_chars=1024,
                max_read=32,
                max_read_chars=16384,
            ),
        }
    raise TopologyValidationError(
        f"No built-in roles exist for preset {preset!r}; provide explicit roles for 'custom'."
    )


def build_preset_topology(
    preset: str,
    *,
    epoch: int = 1,
    group_size: int = 8,
    num_groups: int = 1,
    expander_degree: int = 2,
    max_rounds: int = 6,
    enforce_sender_binding: bool = True,
    role_overrides: Mapping[str, Mapping[str, Any]] | None = None,
    channels: Mapping[str, ChannelSpec] | None = None,
    source: str = "preset",
) -> TopologySpec:
    """Construct and validate a built-in topology preset."""
    clean_preset = str(preset or "").strip().lower()
    if clean_preset not in VALID_PRESETS or clean_preset == "custom":
        raise TopologyValidationError(
            f"preset must be one of peer_to_peer_groups, hierarchical, debate, relay; got {preset!r}"
        )
    roles = _preset_roles(clean_preset)
    if role_overrides:
        for rname, rcfg in role_overrides.items():
            clean_r = _require_name(rname, "roles key")
            base = roles[clean_r].to_dict() if clean_r in roles else {}
            if not isinstance(rcfg, Mapping):
                raise TopologyValidationError(f"roles.{clean_r} must be a mapping")
            merged = dict(base)
            merged.update(rcfg)
            roles[clean_r] = _validate_role_access(clean_r, merged)

    _validate_role_graph(clean_preset, roles)
    eff_num_groups = _require_int_in_range(num_groups, "num_groups", MIN_NUM_GROUPS, MAX_NUM_GROUPS)
    eff_degree = _require_int_in_range(expander_degree, "expander_degree", MIN_EXPANDER_DEGREE, MAX_EXPANDER_DEGREE)
    chord_edges = (
        compute_chord_expander_edges(eff_num_groups, eff_degree)
        if clean_preset == "peer_to_peer_groups"
        else ()
    )
    return TopologySpec(
        schema_version=TOPOLOGY_SCHEMA_VERSION,
        preset=clean_preset,
        epoch=_require_int_in_range(epoch, "epoch", 1, 1_000_000),
        group_size=_require_int_in_range(group_size, "group_size", MIN_GROUP_SIZE, MAX_GROUP_SIZE),
        num_groups=eff_num_groups,
        expander_degree=eff_degree,
        max_rounds=_require_int_in_range(max_rounds, "max_rounds", MIN_ROUNDS, MAX_ROUNDS),
        enforce_sender_binding=_require_bool(enforce_sender_binding, "enforce_sender_binding"),
        roles=roles,
        channels=dict(channels or {}),
        source=source,
        chord_edges=chord_edges,
    )


def build_panel_topology(panel_format: str, **kwargs: Any) -> TopologySpec:
    """Build a validated topology preset for a ``/cns-panel`` format."""
    preset = resolve_panel_topology_preset(panel_format)
    kwargs.setdefault("source", f"panel:{str(panel_format).strip().lower()}")
    return build_preset_topology(preset, **kwargs)


def _validate_role_graph(preset: str, roles: Mapping[str, RoleAccess]) -> None:
    if not roles:
        raise TopologyValidationError("topology.roles must define at least one role")
    known = frozenset(roles.keys())
    for rname, racc in sorted(roles.items()):
        unknown_targets = [t for t in racc.direct if t not in known]
        if unknown_targets:
            raise TopologyValidationError(
                f"roles.{rname}.direct references unknown role(s): {', '.join(unknown_targets)}"
            )
    if preset in ("hierarchical", "relay"):
        cycles = detect_role_cycles(roles)
        if cycles:
            rendered = " -> ".join(cycles[0])
            raise TopologyValidationError(
                f"Cycle detected in {preset} topology direct edges: {rendered}"
            )


def validate_topology_dict(raw: Any, *, source: str = "inline") -> TopologySpec:
    """Strictly validate a parsed topology mapping (``schema_version: 1``, ``additionalProperties: false``)."""
    if not isinstance(raw, Mapping):
        raise TopologyValidationError(f"Topology at {source} must be a YAML/dict mapping")
    _scan_forbidden_executable_keys(raw, path="topology")
    extra = sorted(set(str(k) for k in raw.keys()) - _ALLOWED_TOP_KEYS)
    if extra:
        raise TopologyValidationError(
            f"Unknown top-level topology key(s) at {source} (additionalProperties: false): {', '.join(extra)}"
        )

    schema_ver = raw.get("schema_version")
    if isinstance(schema_ver, bool) or schema_ver != TOPOLOGY_SCHEMA_VERSION:
        raise TopologyValidationError(
            f"topology.schema_version must be {TOPOLOGY_SCHEMA_VERSION}; got {schema_ver!r}"
        )

    raw_preset = raw.get("preset")
    if raw_preset is None:
        preset = "custom" if raw.get("roles") is not None else "peer_to_peer_groups"
    elif isinstance(raw_preset, str):
        preset = raw_preset.strip().lower()
    else:
        raise TopologyValidationError(f"topology.preset must be a string; got {type(raw_preset).__name__}")
    if preset not in VALID_PRESETS:
        raise TopologyValidationError(
            f"topology.preset must be one of {', '.join(VALID_PRESETS)}; got {raw_preset!r}"
        )

    epoch = _require_int_in_range(raw.get("epoch", 1), "topology.epoch", 1, 1_000_000)
    group_size = _require_int_in_range(raw.get("group_size", 8), "topology.group_size", MIN_GROUP_SIZE, MAX_GROUP_SIZE)
    num_groups = _require_int_in_range(raw.get("num_groups", 1), "topology.num_groups", MIN_NUM_GROUPS, MAX_NUM_GROUPS)
    expander_degree = _require_int_in_range(
        raw.get("expander_degree", 2), "topology.expander_degree", MIN_EXPANDER_DEGREE, MAX_EXPANDER_DEGREE
    )
    max_rounds = _require_int_in_range(raw.get("max_rounds", 6), "topology.max_rounds", MIN_ROUNDS, MAX_ROUNDS)
    enforce_sender_binding = _require_bool(raw.get("enforce_sender_binding", True), "topology.enforce_sender_binding")

    raw_roles = raw.get("roles")
    roles: dict[str, RoleAccess]
    if preset == "custom":
        if not isinstance(raw_roles, Mapping) or not raw_roles:
            raise TopologyValidationError("topology.roles must be a non-empty mapping when preset='custom'")
        roles = {
            _require_name(k, "roles key"): _validate_role_access(str(k).strip(), v)
            for k, v in raw_roles.items()
        }
    else:
        roles = _preset_roles(preset)
        if raw_roles is not None:
            if not isinstance(raw_roles, Mapping):
                raise TopologyValidationError("topology.roles must be a mapping when provided")
            for k, v in raw_roles.items():
                clean_k = _require_name(k, "roles key")
                if not isinstance(v, Mapping):
                    raise TopologyValidationError(f"roles.{clean_k} must be a mapping")
                merged = dict(roles[clean_k].to_dict()) if clean_k in roles else {}
                merged.update(v)
                roles[clean_k] = _validate_role_access(clean_k, merged)

    _validate_role_graph(preset, roles)

    known_roles = frozenset(roles.keys())
    channels: dict[str, ChannelSpec] = {}
    raw_channels = raw.get("channels")
    if raw_channels is not None:
        if not isinstance(raw_channels, Mapping):
            raise TopologyValidationError("topology.channels must be a mapping")
        for ck, cv in raw_channels.items():
            spec = _validate_channel_spec(str(ck), cv, known_roles=known_roles)
            channels[spec.name] = spec

    chord_edges = (
        compute_chord_expander_edges(num_groups, expander_degree)
        if preset == "peer_to_peer_groups"
        else ()
    )
    return TopologySpec(
        schema_version=TOPOLOGY_SCHEMA_VERSION,
        preset=preset,
        epoch=epoch,
        group_size=group_size,
        num_groups=num_groups,
        expander_degree=expander_degree,
        max_rounds=max_rounds,
        enforce_sender_binding=enforce_sender_binding,
        roles=roles,
        channels=channels,
        source=source,
        chord_edges=chord_edges,
    )


# ---------------------------------------------------------------------------
# Safe Thin-Repo File Loading (Zero Raw IO, Symlink/Exec/Size/Line Checks)
# ---------------------------------------------------------------------------


def _assert_no_symlink_components(path: Path, *, stop_at: Path | None = None) -> None:
    """Reject symlinks on ``path`` and every parent up to ``stop_at`` (inclusive check of target)."""
    if path.is_symlink():
        raise TopologyValidationError(f"Symlink topology path rejected: {path}")
    stop_res = stop_at.resolve() if stop_at is not None else None
    cur = path
    for parent in cur.parents:
        if stop_res is not None and parent.resolve() == stop_res:
            break
        if parent.is_symlink():
            raise TopologyValidationError(f"Symlink parent in topology path rejected: {parent}")


def _assert_declarative_topology_path(path: Path) -> None:
    suffix = path.suffix.lower()
    if suffix in FORBIDDEN_EXECUTABLE_SUFFIXES:
        raise TopologyValidationError(
            f"Executable topology file suffix rejected ({suffix!r}): {path.name}"
        )


def _read_yaml_file_via_spi(
    path: Path,
    *,
    confine_root: Path,
    label: str,
) -> dict[str, Any]:
    _assert_declarative_topology_path(path)
    _assert_no_symlink_components(path, stop_at=confine_root)
    resolved_root = confine_root.resolve()
    resolved_path = path.resolve()
    if resolved_path != resolved_root and not str(resolved_path).startswith(str(resolved_root) + "/"):
        raise TopologyValidationError(f"Topology path escapes root {resolved_root}: {path}")
    if not path.is_file():
        raise TopologyValidationError(f"Topology file not found: {label}")

    reg = cns_storage.StoreRegistry.for_repo(resolved_root)
    prov = reg.get_provider(cns_storage.DEFAULT_MOUNT)
    raw_bytes, truncated = prov.read_local_path_bounded(
        resolved_path,
        viewer=cns_storage.ViewerContext.local_cli(),
        max_bytes=MAX_TOPOLOGY_FILE_BYTES,
    )
    if truncated or len(raw_bytes) > MAX_TOPOLOGY_FILE_BYTES:
        raise TopologyValidationError(
            f"Topology file {label} exceeds max size ({MAX_TOPOLOGY_FILE_BYTES} bytes)"
        )
    text = raw_bytes.decode("utf-8", errors="replace")
    line_count = len(text.splitlines())
    if line_count > MAX_TOPOLOGY_FILE_LINES:
        raise TopologyValidationError(
            f"Topology file {label} exceeds max lines ({line_count} > {MAX_TOPOLOGY_FILE_LINES})"
        )
    try:
        parsed = cns_config.yaml_safe_load(text)
    except Exception as exc:  # noqa: BLE001
        raise TopologyValidationError(f"Invalid YAML in topology file {label}: {exc}") from exc
    if not isinstance(parsed, Mapping):
        raise TopologyValidationError(f"Topology file {label} must contain a top-level YAML mapping")
    return dict(parsed)


def load_topology(
    repo_root: Path | str,
    *,
    topology_file: Path | str | None = None,
    cfg_data: Mapping[str, Any] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    include_ephemeral_overlay: bool = True,
) -> TopologySpec | None:
    """Resolve and validate the active topology with Thin-Repo precedence.

    Precedence:
      1. Explicit ``topology_file``
      2. ``cns/topology.yaml``
      3. Inline ``topology:`` block in ``cns/cns_repo_config.yaml`` (or ``cfg_data``)
      4. Ephemeral runtime auto-adapt overlay (``.cns-local/scale_runtime.json``)
         when ``include_ephemeral_overlay`` is enabled and no explicit topology exists

    Returns ``None`` when no topology is configured (Tier-0 zero-overhead bypass).
    """
    root = Path(repo_root).expanduser().resolve()

    # 1. Explicit --topology-file
    if topology_file is not None and str(topology_file).strip():
        raw_path = Path(topology_file).expanduser()
        if raw_path.is_absolute():
            # Reject symlinks anywhere along explicit absolute path before confining to its parent.
            _assert_no_symlink_components(raw_path)
            _assert_declarative_topology_path(raw_path)
            data = _read_yaml_file_via_spi(raw_path, confine_root=raw_path.parent, label=str(raw_path))
            return validate_topology_dict(data, source=str(raw_path))
        cand = root / raw_path
        data = _read_yaml_file_via_spi(cand, confine_root=root, label=raw_path.as_posix())
        return validate_topology_dict(data, source=raw_path.as_posix())

    # 2. Repo-local cns/topology.yaml
    repo_topo = root / TOPOLOGY_RELATIVE_PATH
    if repo_topo.is_symlink():
        raise TopologyValidationError(f"Symlink topology file rejected: {TOPOLOGY_RELATIVE_PATH}")
    if repo_topo.is_file():
        data = _read_yaml_file_via_spi(repo_topo, confine_root=root, label=TOPOLOGY_RELATIVE_PATH)
        return validate_topology_dict(data, source=TOPOLOGY_RELATIVE_PATH)

    # 3. Inline topology block in cns/cns_repo_config.yaml
    cfg: Mapping[str, Any] | None = cfg_data
    if cfg is None:
        # Check standard repo config locations up front so symlinked or broken-symlink
        # config files (including symlinked parent dirs like cns/) fail closed.
        for rel_parts in (
            ("cns", "cns_repo_config.yaml"),
            ("eos", "cns_repo_config.yaml"),
            ("eos", "eos_repo_config.yaml"),
            ("framework", "cns_repo_config.yaml"),
            ("framework", "eos_repo_config.yaml"),
        ):
            cand = root.joinpath(*rel_parts)
            if cand.is_symlink() or cand.exists():
                _assert_no_symlink_components(cand, stop_at=root)
                break
        cfg_file = cns_config.resolve_repo_config_file(root)
        if cfg_file is None:
            cfg = {}
        else:
            _assert_no_symlink_components(cfg_file, stop_at=root)
            if not cfg_file.is_file():
                cfg = {}
            else:
                resolved_cfg = cfg_file.resolve()
                if resolved_cfg != root and not str(resolved_cfg).startswith(str(root) + "/"):
                    raise TopologyValidationError(
                        f"Repo config path escapes root {root}: {cfg_file}"
                    )
                reg = cns_storage.StoreRegistry.for_repo(root)
                prov = reg.get_provider(cns_storage.DEFAULT_MOUNT)
                raw_bytes, truncated = prov.read_local_path_bounded(
                    resolved_cfg,
                    viewer=cns_storage.ViewerContext.local_cli(),
                    max_bytes=MAX_TOPOLOGY_FILE_BYTES * 4,
                )
                if truncated:
                    raise TopologyValidationError(
                        f"Repo config file {cfg_file.name} exceeds max size "
                        f"({MAX_TOPOLOGY_FILE_BYTES * 4} bytes) while loading topology"
                    )
                raw_text = raw_bytes.decode("utf-8", errors="replace")
                has_inline_topo_marker = bool(re.search(r"(?m)^\s*topology\s*:", raw_text))
                try:
                    loaded = cns_config.yaml_safe_load(raw_text)
                except Exception as exc:  # noqa: BLE001
                    if has_inline_topo_marker:
                        raise TopologyValidationError(
                            f"Malformed YAML in {cfg_file.name} with inline topology block: {exc}"
                        ) from exc
                    loaded = {}
                if loaded is None:
                    cfg = {}
                elif not isinstance(loaded, Mapping):
                    if has_inline_topo_marker:
                        raise TopologyValidationError(
                            f"Repo config file {cfg_file.name} must contain a top-level YAML mapping"
                        )
                    cfg = {}
                else:
                    cfg = loaded

    inline_topo = cfg.get("topology") if isinstance(cfg, Mapping) else None
    if inline_topo is not None:
        return validate_topology_dict(inline_topo, source="cns_repo_config.yaml:topology")

    # 4. Ephemeral runtime auto-adapt overlay (strictly local_private, fail-closed)
    if include_ephemeral_overlay:
        try:
            try:
                import cns_scale_advisor  # type: ignore[import-not-found]
            except ImportError:  # pragma: no cover
                from . import cns_scale_advisor  # type: ignore[no-redef]
            overlay = cns_scale_advisor.load_ephemeral_topology_overlay(root, viewer=viewer)
            if isinstance(overlay, Mapping) and overlay.get("active") and overlay.get("preset"):
                return build_preset_topology(
                    str(overlay["preset"]),
                    enforce_sender_binding=False,
                    source="auto_adapt:.cns-local/scale_runtime.json",
                )
        except Exception:  # noqa: BLE001
            return None
    return None


# ---------------------------------------------------------------------------
# Host-Bound Sender Identity & Sanitized Denial Audit Persistence (Zero Raw IO)
# ---------------------------------------------------------------------------

_BINDINGS_LOCK = threading.Lock()
_BINDINGS_CAS_MAX_RETRIES: int = 16


def _resolve_board_dir_for_topology(repo_root: Path, *, for_write: bool = False) -> Path:
    return cns_config.resolve_repo_state_dir(repo_root, ".cns-board", for_write=for_write)


def _spi_provider(repo_root: Path) -> tuple[Any, Any]:
    reg = cns_storage.StoreRegistry.for_repo(repo_root.resolve())
    prov = reg.get_provider(cns_storage.DEFAULT_MOUNT)
    return cns_storage, prov


def _spi_ref(prov: Any, repo_root: Path, target: Path) -> cns_storage.ObjRef:
    rel = target.resolve().relative_to(repo_root.resolve()).as_posix()
    return cns_storage.ObjRef(
        backend=prov.capabilities().backend_id,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=rel,
    )


def register_sender_binding(
    repo_root: Path | str,
    *,
    agent_id: str,
    role: str,
    group_id: str | None = None,
    topology_epoch: int | None = None,
    source: str = "host",
) -> HostSenderBinding:
    """Bind an ``(agent_id, role, group_id, topology_epoch)`` tuple in host-owned state (S4)."""
    root = Path(repo_root).expanduser().resolve()
    clean_agent = str(agent_id or "").strip()
    if not clean_agent or len(clean_agent) > MAX_AGENT_ID_LEN:
        raise TopologyValidationError(f"Invalid agent_id {agent_id!r}")
    clean_role = _require_name(role, "role")
    clean_group: str | None = None
    if group_id is not None and str(group_id).strip():
        g = str(group_id).strip().lower()
        if not _GROUP_ID_RE.fullmatch(g):
            raise TopologyValidationError(f"Invalid group_id {group_id!r}; expected g0..g63")
        clean_group = g

    topo = load_topology(root)
    if topo is not None and clean_role not in topo.roles:
        raise TopologyValidationError(
            f"Cannot bind agent {clean_agent!r} to unknown role {clean_role!r} "
            f"(known: {', '.join(sorted(topo.roles))})"
        )
    eff_epoch = (
        int(topology_epoch)
        if topology_epoch is not None
        else (topo.epoch if topo is not None else 1)
    )
    if eff_epoch < 1:
        raise TopologyValidationError(f"topology_epoch must be >= 1; got {eff_epoch}")

    binding = HostSenderBinding(
        agent_id=clean_agent,
        role=clean_role,
        group_id=clean_group,
        topology_epoch=eff_epoch,
        source=_sanitize_token(source or "host", max_len=32) or "host",
    )
    bdir = _resolve_board_dir_for_topology(root, for_write=True)
    path = bdir / DEFAULT_BINDINGS_FILENAME
    _mod, prov = _spi_provider(root)
    ref = _spi_ref(prov, root, path)
    viewer = cns_storage.ViewerContext.local_cli()
    with _BINDINGS_LOCK:
        for _attempt in range(_BINDINGS_CAS_MAX_RETRIES):
            try:
                read_res = prov.read(ref, viewer=viewer, max_bytes=256 * 1024)
            except cns_storage.ArtifactNotFoundError:
                expected_ver: Any = cns_storage.CREATE_IF_ABSENT
                existing: dict[str, Any] = {}
            else:
                if isinstance(read_res, cns_storage.Readable):
                    expected_ver = read_res.version_token
                    raw_txt = (
                        read_res.content
                        if isinstance(read_res.content, str)
                        else read_res.content.decode("utf-8", errors="replace")
                    )
                    try:
                        parsed = json.loads(raw_txt)
                        raw_b = parsed.get("bindings") if isinstance(parsed, dict) else None
                        existing = dict(raw_b) if isinstance(raw_b, dict) else {}
                    except Exception:  # noqa: BLE001
                        existing = {}
                else:
                    raise TopologyError("Cannot read host sender bindings under current viewer scope")
            existing[clean_agent] = binding.to_dict()
            payload = (
                json.dumps({"schema_version": 1, "bindings": existing}, indent=2, sort_keys=True)
                + "\n"
            )
            try:
                prov.write_cas(
                    ref,
                    payload,
                    expected_version=expected_ver,
                    scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                    mode=0o600,
                )
                return binding
            except cns_storage.VersionConflictError:
                continue
    raise TopologyError("Concurrent sender binding update contention; retry register_sender_binding")


def _load_bindings_raw(repo_root: Path, bdir: Path) -> dict[str, dict[str, Any]]:
    path = bdir / DEFAULT_BINDINGS_FILENAME
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        _mod, prov = _spi_provider(repo_root)
        raw, _trunc = prov.read_local_path_bounded(
            path.resolve(),
            viewer=cns_storage.ViewerContext.local_cli(),
            max_bytes=256 * 1024,
        )
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
        bindings = parsed.get("bindings") if isinstance(parsed, dict) else None
        return dict(bindings) if isinstance(bindings, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def load_sender_bindings(repo_root: Path | str, *, bdir: Path | None = None) -> dict[str, HostSenderBinding]:
    """Load host-bound sender identities (returns empty dict when none are registered)."""
    root = Path(repo_root).expanduser().resolve()
    eff_bdir = bdir if bdir is not None else _resolve_board_dir_for_topology(root, for_write=False)
    raw_map = _load_bindings_raw(root, eff_bdir)
    out: dict[str, HostSenderBinding] = {}
    for aid, rec in raw_map.items():
        if not isinstance(rec, Mapping):
            continue
        rec_agent = str(rec.get("agent_id") or aid).strip()
        rec_role = str(rec.get("role") or "").strip()
        if not rec_agent or not rec_role:
            continue
        try:
            rec_epoch = int(rec.get("topology_epoch") or 0)
        except (TypeError, ValueError):
            continue
        out[rec_agent] = HostSenderBinding(
            agent_id=rec_agent,
            role=rec_role,
            group_id=(str(rec["group_id"]).strip().lower() if rec.get("group_id") else None),
            topology_epoch=rec_epoch,
            source=str(rec.get("source") or "host"),
        )
    return out


def verify_sender_binding(
    binding: HostSenderBinding | None,
    *,
    agent_id: str,
    claimed_role: str | None = None,
    expected_epoch: int = 1,
    topology: TopologySpec | None = None,
) -> tuple[bool, str]:
    """Verify host-bound identity tuple matches ``agent_id``, ``claimed_role``, and ``expected_epoch``."""
    if binding is None or not isinstance(binding, HostSenderBinding):
        return False, "unbound_sender"
    clean_agent = str(agent_id or "").strip()
    if binding.agent_id != clean_agent:
        return False, f"binding_agent_mismatch:{binding.agent_id}!={clean_agent}"
    if int(binding.topology_epoch) != int(expected_epoch):
        return False, f"binding_epoch_stale:{binding.topology_epoch}!={expected_epoch}"
    if claimed_role is not None and str(claimed_role).strip():
        if str(claimed_role).strip() != binding.role:
            return False, f"role_spoof:{claimed_role}!={binding.role}"
    if topology is not None and binding.role not in topology.roles:
        return False, f"unknown_bound_role:{binding.role}"
    return True, "ok"


def record_denial_audit(
    repo_root: Path | str,
    row: Mapping[str, Any],
    *,
    bdir: Path | None = None,
) -> dict[str, Any]:
    """Persist a compact sanitized denial audit row via ``cns_storage`` (never acquires ``board_lock``)."""
    root = Path(repo_root).expanduser().resolve()
    eff_bdir = bdir if bdir is not None else _resolve_board_dir_for_topology(root, for_write=True)
    path = eff_bdir / DEFAULT_DENIALS_FILENAME
    sanitized = {
        "ts": _sanitize_token(row.get("ts") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), max_len=32),
        "reason": sanitize_denial_reason(str(row.get("reason") or "")),
        "decision": _sanitize_token(row.get("decision") or "", max_len=48),
        "action": _sanitize_token(row.get("action") or "post", max_len=24),
        "agent_id": _sanitize_token(row.get("agent_id") or "", max_len=MAX_AGENT_ID_LEN),
        "role": (_sanitize_token(row.get("role"), max_len=MAX_ROLE_NAME_LEN) if row.get("role") else None),
        "target": (_sanitize_token(row.get("target"), max_len=MAX_CHANNEL_NAME_LEN) if row.get("target") else None),
        "channel": (_sanitize_token(row.get("channel"), max_len=MAX_CHANNEL_NAME_LEN) if row.get("channel") else None),
        "topology_epoch": int(row.get("topology_epoch") or 1),
        "detail": _sanitize_token(row.get("detail") or "", max_len=MAX_DENIAL_DETAIL_LEN),
    }
    try:
        _mod, prov = _spi_provider(root)
        ref = _spi_ref(prov, root, path)
        line = json.dumps(sanitized, ensure_ascii=False, separators=(",", ":")) + "\n"
        prov.append_record(ref, line, scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)
    except Exception:  # noqa: BLE001
        pass
    return sanitized


def read_denial_audit(
    repo_root: Path | str,
    *,
    limit: int = 50,
    bdir: Path | None = None,
) -> list[dict[str, Any]]:
    """Read recent sanitized denial audit rows (empty list when unconfigured or absent)."""
    root = Path(repo_root).expanduser().resolve()
    eff_bdir = bdir if bdir is not None else _resolve_board_dir_for_topology(root, for_write=False)
    path = eff_bdir / DEFAULT_DENIALS_FILENAME
    if not path.is_file() or path.is_symlink():
        return []
    try:
        _mod, prov = _spi_provider(root)
        raw, _trunc = prov.read_local_path_bounded(
            path.resolve(),
            viewer=cns_storage.ViewerContext.local_cli(),
            max_bytes=512 * 1024,
        )
    except Exception:  # noqa: BLE001
        return []
    rows: list[dict[str, Any]] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("reason"):
            rows.append(obj)
    lim = max(1, min(int(limit), MAX_DENIAL_AUDIT_ROWS_READ))
    return rows[-lim:]


def describe_topology_status(
    repo_root: Path | str,
    *,
    topology_file: Path | str | None = None,
    denial_limit: int = 20,
) -> dict[str, Any]:
    """Read-only summary payload for CLI, MCP, and Dashboard topology panels."""
    topo = load_topology(repo_root, topology_file=topology_file)
    if topo is None:
        return {
            "configured": False,
            "preset": None,
            "epoch": 0,
            "source": None,
            "roles": {},
            "channels": {},
            "chord_edges": [],
            "denials": [],
            "denial_count": 0,
        }
    denials = read_denial_audit(repo_root, limit=denial_limit)
    return {
        "configured": True,
        **topo.to_dict(),
        "denials": denials,
        "denial_count": len(denials),
    }


__all__ = [
    "ChannelSpec",
    "COST_TIER_RANK",
    "HostSenderBinding",
    "MAX_EXPANDER_DEGREE",
    "MAX_GROUP_SIZE",
    "MAX_MESSAGE_BYTES",
    "MAX_NUM_GROUPS",
    "MAX_ROUNDS",
    "MAX_TOPOLOGY_FILE_BYTES",
    "MAX_TOPOLOGY_FILE_LINES",
    "OWNER_ROLE_NAME",
    "PANEL_FORMAT_TO_TOPOLOGY_PRESET",
    "RoleAccess",
    "SCOPE_RANK",
    "TOPOLOGY_RELATIVE_PATH",
    "TOPOLOGY_SCHEMA_VERSION",
    "TopologyAccessDeniedError",
    "TopologyError",
    "TopologySpec",
    "TopologyValidationError",
    "VALID_ACTION_KINDS",
    "VALID_COST_TIERS",
    "VALID_DENIAL_REASONS",
    "VALID_GATE_DECISIONS",
    "VALID_PRESETS",
    "build_denial_audit_row",
    "build_panel_topology",
    "build_preset_topology",
    "check_group_edge_allowed",
    "check_scope_monotonic",
    "compute_chord_expander_edges",
    "cost_tier_allowed",
    "describe_topology_status",
    "detect_role_cycles",
    "evaluate_topology_access_gate",
    "infer_cost_tier_for_model",
    "is_owner_role_binding",
    "load_sender_bindings",
    "load_topology",
    "read_denial_audit",
    "record_denial_audit",
    "register_sender_binding",
    "resolve_panel_topology_preset",
    "sanitize_denial_reason",
    "scope_rank",
    "validate_topology_dict",
    "verify_sender_binding",
]
