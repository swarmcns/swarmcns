# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Zero-Dependency A2A Protocol Server for SwarmCNS.

Pure Python 3.9+ stdlib module with zero new dependencies, zero bare
``urlopen()`` calls, and zero raw file IO debt (all token, task, and audit
persistence flows through ``cns_storage`` / ``cns_storage_git.GitPlainStore``).

Security & governance invariants:
1. Loopback-first binding: defaults strictly to ``127.0.0.1`` / ``::1`` /
   ``localhost`` and refuses non-loopback hosts unless explicit opt-in
   (``allow_non_loopback=True``) is passed.
2. Bearer tokens stored strictly as SHA-256 digests + 12-char fingerprints in
   ``0o600`` ``.cns-local/a2a_tokens.json`` with symlink-free ancestor checks
   and constant-time ``hmac.compare_digest`` verification.
3. Mandatory TTL (``60s..24h``) for ``cloud_worker`` tokens, monotonic ceiling
   clamping (``cloud_worker <= core <= full`` and ``readonly <= core <= full``;
   ``readonly`` strictly read-only), and unconditional denial of
   ``HUMAN_ONLY_ESCAPE_TOOLS``.
4. Multi-Scope Substrate SPI enforcement: every bearer token is bound strictly
   to ``allowed_scopes`` (defaulting to ``["public"]``), intersecting with
   ``ScopeLattice`` / ``ViewerContext`` on every A2A response and artifact.
   ``GET /.well-known/agent.json`` emits strictly static public capability
   metadata with zero non-public or custom-mount scope names or counts.
5. Formal gate evaluator ``evaluate_a2a_profile_gate(...)`` mirrors
   ``formal/lean/CnsFormal/A2aProfileGateMatrix.lean`` (#105) exactly.
6. Human-in-the-loop mapping: when a task hits ``cns_action_policy``
   ``ask_human`` or a ``DEC-*`` / approval gate, returns A2A task state
   ``"input-required"`` with the exact ``approval_request_id`` / ``decision_id``.
"""

from __future__ import annotations

import argparse
import collections
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import http.server
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
from typing import Any, Callable, Mapping, Sequence
import urllib.parse

try:
    import cns_action_policy  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_action_policy  # type: ignore[no-redef]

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

try:
    from cns_version import CNS_VERSION  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from .cns_version import CNS_VERSION  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

A2A_PROTOCOL_VERSION: str = "0.2.5"
DEFAULT_A2A_HOST: str = "127.0.0.1"
DEFAULT_A2A_PORT: int = 8768
LOOPBACK_BIND_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})

VALID_A2A_PROFILES: tuple[str, ...] = (
    "readonly",
    "cloud_worker",
    "core",
    "full",
)

VALID_A2A_SKILL_TIERS: tuple[str, ...] = (
    "read",
    "cos_write",
    "execution_claim",
    "human_only_escape",
)

A2A_GATE_DECISIONS: tuple[str, ...] = (
    "deny_non_loopback_bind",
    "deny_invalid_token_or_ttl",
    "deny_human_only_escape",
    "deny_scope_noninterference",
    "deny_profile_ceiling",
    "deny_skill_tier",
    "deny_action_policy",
    "return_input_required",
    "allow_dispatch",
)

A2A_TOKENS_FILENAME: str = "a2a_tokens.json"
A2A_AUDIT_FILENAME: str = "a2a_audit.jsonl"
A2A_TASKS_FILENAME: str = "a2a_tasks.json"
A2A_TOKENS_REL_PATH: str = f".cns-local/{A2A_TOKENS_FILENAME}"
A2A_AUDIT_REL_PATH: str = f".cns-local/{A2A_AUDIT_FILENAME}"
A2A_TASKS_REL_PATH: str = f".cns-local/{A2A_TASKS_FILENAME}"

CLOUD_WORKER_MIN_TTL_SECONDS: int = 60
CLOUD_WORKER_MAX_TTL_SECONDS: int = 86400
CLOUD_WORKER_DEFAULT_TTL_SECONDS: int = 14400
DEFAULT_RATE_LIMIT_PER_MIN: int = 60
CLOUD_WORKER_RATE_LIMIT_PER_MIN: int = 30
MAX_A2A_BODY_BYTES: int = 1024 * 1024  # 1 MiB
MAX_A2A_TASKS: int = 256
MAX_A2A_AUDIT_ENTRIES: int = 500
A2A_TOKEN_PREFIX: str = "cns_a2a_"

ALLOWED_A2A_JSONRPC_METHODS: frozenset[str] = frozenset(
    {
        "tasks/send",
        "tasks/get",
        "tasks/cancel",
    }
)

A2A_TERMINAL_STATES: frozenset[str] = frozenset({"completed", "failed", "canceled"})

_SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SAFE_TASK_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_SAFE_FINGERPRINT_RE = re.compile(r"^[a-f0-9]{1,32}$")
_DEC_ID_RE = re.compile(r"\bDEC-[A-Za-z0-9_-]{2,48}\b")
_APR_ID_RE = re.compile(r"\bapr_[a-f0-9]{8,32}\b")

_PROFILE_LEQ_PAIRS: frozenset[tuple[str, str]] = frozenset(
    {
        ("readonly", "readonly"),
        ("readonly", "core"),
        ("readonly", "full"),
        ("cloud_worker", "cloud_worker"),
        ("cloud_worker", "core"),
        ("cloud_worker", "full"),
        ("core", "core"),
        ("core", "full"),
        ("full", "full"),
    }
)

_TOKEN_STORE_LOCKS_GUARD = threading.Lock()
_TOKEN_STORE_LOCKS: dict[str, threading.Lock] = {}
_TASK_STORE_LOCKS_GUARD = threading.Lock()
_TASK_STORE_LOCKS: dict[str, threading.Lock] = {}
_AUDIT_LOCKS_GUARD = threading.Lock()
_AUDIT_LOCKS: dict[str, threading.Lock] = {}

_SECRET_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bcns_a2a_[A-Za-z0-9_-]{8,}\b"), "<redacted-bearer>"),
    (re.compile(r"\bcns_mcp_[A-Za-z0-9_-]{8,}\b"), "<redacted-bearer>"),
    (re.compile(r"\bcnsapr_[A-Za-z0-9_-]{8,}\b"), "<redacted-approval>"),
    (re.compile(r"(?i)\b(?:bearer|token|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer <redacted-bearer>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "<redacted-key>"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})\b"), "<redacted-gh-token>"),
)

# Public-only skill catalog for GET /.well-known/agent.json.
# Contains ZERO non-public scope names, mount IDs, token metadata, or repo counts.
A2A_SKILL_SPECS: dict[str, dict[str, Any]] = {
    "triage_ready_cards": {
        "id": "triage_ready_cards",
        "name": "Triage Ready Cards",
        "description": "List unblocked, unclaimed work cards ordered by priority within caller scope.",
        "tags": ["planning", "triage", "read"],
        "tier": "read",
        "effect_class": "read",
        "mcp_tool": "cns_ready",
        "inputSchema": {
            "type": "object",
            "properties": {
                "epic": {"type": "string", "description": "Optional epic identifier."},
                "lane": {"type": "string", "description": "Optional lane filter."},
                "stream": {"type": "string", "description": "Optional stream filter."},
                "fit_local": {"type": "boolean", "description": "Filter by local device capacity."},
                "exclude_private": {"type": "boolean", "description": "Exclude non-public records (always enforced for public-scoped tokens)."},
            },
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "ok": {"type": "boolean"},
                "cards": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["ok"],
            "additionalProperties": True,
        },
    },
    "read_frontier": {
        "id": "read_frontier",
        "name": "Read Solution Frontier",
        "description": "Inspect the Solution Frontier summary, Mission Lens nodes, and Gap Ledger within caller scope.",
        "tags": ["frontier", "epistemic", "read"],
        "tier": "read",
        "effect_class": "read",
        "mcp_tool": "cns_frontier_status",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lens_id": {"type": "string", "description": "Optional Mission Lens identifier."},
                "gaps_only": {"type": "boolean", "description": "Return only stuck Gap Ledger nodes."},
                "include_nodes": {"type": "boolean", "description": "Include paginated nodes and edges."},
                "state": {
                    "type": "string",
                    "enum": ["solved", "testing", "ready", "backtracked", "stuck", "blocked"],
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "ok": {"type": "boolean"},
                "frontier": {"type": "object"},
            },
            "required": ["ok"],
            "additionalProperties": True,
        },
    },
    "claim_and_verify_card": {
        "id": "claim_and_verify_card",
        "name": "Claim and Verify Card",
        "description": "Atomically claim a card (enforcing owns_paths, claim_epoch, and action policy) and optionally run repository verification.",
        "tags": ["execution", "claim", "verify"],
        "tier": "execution_claim",
        "effect_class": "write",
        "mcp_tool": "cns_claim",
        "inputSchema": {
            "type": "object",
            "properties": {
                "card_id": {"type": "string", "description": "Card identifier (e.g. S1-01)."},
                "epic": {"type": "string", "description": "Optional epic identifier."},
                "agent": {"type": "string", "description": "Claiming agent handle."},
                "note": {"type": "string", "description": "Short history note."},
                "owns_paths": {"type": "array", "items": {"type": "string"}},
                "expected_claim_epoch": {"type": "integer"},
                "expected_queue_rev": {"type": "string"},
                "strict_paths": {"type": "boolean"},
                "verify": {"type": "boolean", "description": "Run cns_verify_repo after claiming."},
                "verify_strict": {"type": "boolean"},
                "_approval_token": {"type": "string", "description": "Optional single-use approval token."},
            },
            "required": ["card_id"],
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "ok": {"type": "boolean"},
                "claim": {"type": "object"},
                "verification": {"type": "object"},
            },
            "required": ["ok"],
            "additionalProperties": True,
        },
    },
    "blind_audit_card": {
        "id": "blind_audit_card",
        "name": "Blind Audit Card",
        "description": "Run Skeptic QA audit on done cards for fresh evidence, acceptance criteria, and recorded checks.",
        "tags": ["qa", "audit", "skeptic"],
        "tier": "cos_write",
        "effect_class": "write",
        "mcp_tool": "cns_skeptic_audit",
        "inputSchema": {
            "type": "object",
            "properties": {
                "epic": {"type": "string", "description": "Optional epic identifier."},
                "card_id": {"type": "string", "description": "Optional card identifier for audit context."},
                "apply": {"type": "boolean", "description": "Apply policy-permitted reopen or bug actions."},
                "allow_solo": {"type": "boolean"},
                "_approval_token": {"type": "string", "description": "Optional single-use approval token."},
            },
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "ok": {"type": "boolean"},
                "audit": {"type": "object"},
            },
            "required": ["ok"],
            "additionalProperties": True,
        },
    },
    "recall_memory": {
        "id": "recall_memory",
        "name": "Recall Memory",
        "description": "Query hybrid memory recall for grouped shipped work, decisions, and negative memory within caller scope.",
        "tags": ["memory", "recall", "read"],
        "tier": "read",
        "effect_class": "read",
        "mcp_tool": "cns_recall_related",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query text."},
                "epic": {"type": "string", "description": "Optional epic filter."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "reviewed_only": {"type": "boolean"},
                "no_decay": {"type": "boolean"},
                "exclude_private": {"type": "boolean", "description": "Exclude non-public records (always enforced for public-scoped tokens)."},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "ok": {"type": "boolean"},
                "recall": {"type": "object"},
            },
            "required": ["ok"],
            "additionalProperties": True,
        },
    },
}


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class A2aError(Exception):
    """Base error for SwarmCNS A2A protocol operations."""


class A2aBindError(A2aError):
    """Raised when attempting to bind A2A HTTP server to a non-loopback host without opt-in."""


class A2aTokenError(A2aError):
    """Raised on invalid or insecure A2A token store operations."""


# ---------------------------------------------------------------------------
# Formal Finite-Domain Gate (mirrors A2aProfileGateMatrix.lean #105)
# ---------------------------------------------------------------------------


def profile_leq(token_profile: str, server_profile: str) -> bool:
    """Monotonic ceiling lattice: ``cloud_worker <= core <= full`` and ``readonly <= core <= full``."""
    return (str(token_profile or ""), str(server_profile or "")) in _PROFILE_LEQ_PAIRS


def skill_tier_allowed(profile: str, skill_tier: str) -> bool:
    """Return True iff ``skill_tier`` is permitted at effective ``profile``."""
    prof = str(profile or "")
    tier = str(skill_tier or "")
    if prof not in VALID_A2A_PROFILES or tier not in VALID_A2A_SKILL_TIERS:
        return False
    if tier == "human_only_escape":
        return False
    if prof == "readonly":
        return tier == "read"
    if prof == "cloud_worker":
        return tier in ("read", "cos_write")
    return True


def evaluate_a2a_profile_gate(
    token_profile: str,
    server_profile: str,
    skill_tier: str,
    is_loopback_or_opt_in: bool,
    token_valid_and_live: bool,
    is_human_only_escape: bool,
    scope_allowed: bool,
    requests_local_private: bool,
    policy_allowed: bool,
    needs_human_input: bool,
) -> str:
    """Pure 8,192-state finite decision gate matching ``A2aProfileGateMatrix.lean`` (#105).

    Domain:
      ``token_profile`` (4) x ``server_profile`` (4) x ``skill_tier`` (4) x 7 booleans = 8,192 states.
    """
    if token_profile not in VALID_A2A_PROFILES:
        raise ValueError(f"Invalid token_profile: {token_profile!r}")
    if server_profile not in VALID_A2A_PROFILES:
        raise ValueError(f"Invalid server_profile: {server_profile!r}")
    if skill_tier not in VALID_A2A_SKILL_TIERS:
        raise ValueError(f"Invalid skill_tier: {skill_tier!r}")

    if not bool(is_loopback_or_opt_in):
        return "deny_non_loopback_bind"
    if not bool(token_valid_and_live):
        return "deny_invalid_token_or_ttl"
    if bool(is_human_only_escape) or skill_tier == "human_only_escape":
        return "deny_human_only_escape"
    if not bool(scope_allowed) or (token_profile == "cloud_worker" and bool(requests_local_private)):
        return "deny_scope_noninterference"
    if not profile_leq(token_profile, server_profile):
        return "deny_profile_ceiling"
    if not skill_tier_allowed(token_profile, skill_tier):
        return "deny_skill_tier"
    if not bool(policy_allowed):
        return "deny_action_policy"
    if bool(needs_human_input):
        return "return_input_required"
    return "allow_dispatch"


# ---------------------------------------------------------------------------
# Internal Helpers (Storage SPI only — zero raw file IO)
# ---------------------------------------------------------------------------


def _lock_for(table: dict[str, threading.Lock], guard: threading.Lock, key: str) -> threading.Lock:
    with guard:
        lk = table.get(key)
        if lk is None:
            lk = threading.Lock()
            table[key] = lk
        return lk


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().isoformat().replace("+00:00", "Z")


def _parse_utc_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    clean = raw.strip()
    if not clean:
        return None
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(clean)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _repo_root_resolved(repo_root: Path | str) -> Path:
    raw = Path(repo_root).expanduser()
    try:
        if raw.is_symlink():
            raise A2aTokenError(f"Refusing symlinked repository root: {raw}")
    except OSError as exc:
        raise A2aTokenError(f"Unable to inspect repository root {raw}: {exc}") from exc
    resolved = raw.resolve()
    if not resolved.is_dir():
        raise FileNotFoundError(f"Repository root is not a directory: {resolved}")
    return resolved


def _state_root_resolved(repo_root: Path | str) -> Path:
    """Resolve primary Git checkout root for shared ``.cns-local/`` A2A state (refusing symlinks)."""
    resolved = _repo_root_resolved(repo_root)
    try:
        if __package__:
            from . import cns_board as _board_mod
        else:  # pragma: no cover
            import cns_board as _board_mod  # type: ignore[no-redef]
        primary = Path(_board_mod.resolve_primary_repo_root(resolved)).expanduser()
        if primary.is_symlink():
            raise A2aTokenError(f"Refusing symlinked primary repository root: {primary}")
        return primary.resolve()
    except A2aTokenError:
        raise
    except Exception:  # noqa: BLE001
        return resolved


def _repo_root_sha256(repo_root: Path | str) -> str:
    return hashlib.sha256(str(_state_root_resolved(repo_root)).encode("utf-8")).hexdigest()


def _store_for(repo_root: Path) -> Any:
    return cns_storage_git.GitPlainStore(_state_root_resolved(repo_root))


def _local_state_path(repo_root: Path, filename: str, *, create_dir: bool = False) -> Path:
    state_root = _state_root_resolved(repo_root)
    cns_local = state_root / ".cns-local"
    try:
        if os.path.islink(str(cns_local)) or cns_local.is_symlink():
            raise A2aTokenError(f"Refusing symlinked .cns-local directory: {cns_local}")
    except OSError as exc:
        raise A2aTokenError(f"Unable to inspect .cns-local directory: {exc}") from exc

    if not cns_local.exists():
        if create_dir:
            cns_local.mkdir(mode=0o700, parents=True, exist_ok=True)
            if os.name != "nt":
                try:
                    os.chmod(str(cns_local), 0o700)
                except OSError as exc:
                    raise A2aTokenError(f"Failed to set 0o700 on {cns_local}: {exc}") from exc
    elif not cns_local.is_dir():
        raise A2aTokenError(f"Expected directory at {cns_local}")

    target = cns_local / filename
    try:
        if os.path.islink(str(target)) or target.is_symlink():
            raise A2aTokenError(f"Refusing symlinked file: {target}")
    except OSError as exc:
        raise A2aTokenError(f"Unable to inspect target file {target}: {exc}") from exc

    if target.exists():
        if not target.is_file():
            raise A2aTokenError(f"Expected regular file at {target}")
        if not target.resolve().is_relative_to(state_root):
            raise A2aTokenError(f"Target path escapes repo_root: {target}")
    return target


def _obj_ref_for(repo_root: Path, target: Path) -> Any:
    state_root = _state_root_resolved(repo_root)
    rel = target.relative_to(state_root).as_posix()
    return cns_storage.ObjRef(
        backend=cns_storage.DEFAULT_BACKEND,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=rel,
    )


def _check_mode_0600(path: Path) -> tuple[bool, str]:
    try:
        st = os.lstat(str(path))
    except FileNotFoundError:
        return (False, "file_missing")
    except OSError as exc:
        return (False, f"stat_error: {exc}")
    if stat.S_ISLNK(st.st_mode):
        return (False, "symlink_rejected")
    if not stat.S_ISREG(st.st_mode):
        return (False, "not_regular_file")
    if os.name != "nt":
        mode = stat.S_IMODE(st.st_mode)
        if mode & 0o077:
            return (False, f"insecure_mode_0o{mode:03o}")
    return (True, "ok")


def _read_0600_json_spi(repo_root: Path, target: Path) -> tuple[bool, dict[str, Any] | None, str]:
    if not target.exists():
        return (False, None, "file_missing")
    ok_mode, mode_reason = _check_mode_0600(target)
    if not ok_mode:
        return (False, None, mode_reason)
    store = _store_for(repo_root)
    ref = _obj_ref_for(repo_root, target)
    try:
        res = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
    except Exception as exc:  # noqa: BLE001
        return (False, None, f"spi_read_error: {exc}")
    if not isinstance(res, cns_storage.Readable):
        return (False, None, "spi_locked_or_unreadable")
    raw = res.content.decode("utf-8", errors="replace") if isinstance(res.content, bytes) else str(res.content)
    if not raw.strip():
        return (False, None, "empty_json")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return (False, None, "corrupt_json")
    if not isinstance(parsed, dict):
        return (False, None, "invalid_schema")
    return (True, parsed, "ok")


def _write_0600_json_spi(repo_root: Path, target: Path, payload: Mapping[str, Any]) -> None:
    _local_state_path(repo_root, target.name, create_dir=True)
    data = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    store = _store_for(repo_root)
    ref = _obj_ref_for(repo_root, target)
    store.write_cas(
        ref,
        data,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
        mode=0o600,
    )
    if os.name != "nt":
        os.chmod(str(target), 0o600)


def _scrub_secret_text(text: str, extra_secret: str = "") -> str:
    out = str(text or "")
    if extra_secret:
        out = out.replace(extra_secret, "<redacted-bearer>")
    for pat, repl in _SECRET_REDACTION_PATTERNS:
        out = pat.sub(repl, out)
    return out


def _validate_label(label: str) -> str:
    clean = str(label or "").strip()
    if not _SAFE_LABEL_RE.match(clean):
        raise ValueError(f"Invalid token label {label!r}; expected 1-64 chars matching [A-Za-z0-9._-].")
    return clean


def _token_sha256_and_fingerprint(raw_token: str) -> tuple[str, str]:
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    return (digest, digest[:12])


def _validate_allowed_scopes(raw_scopes: Any, *, profile: str) -> list[str]:
    if isinstance(raw_scopes, (str, bytes)) or not hasattr(raw_scopes, "__iter__"):
        raise ValueError("allowed_scopes must be an iterable of valid ScopeId strings")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_scopes:
        if not isinstance(item, str) or not cns_storage.is_valid_scope_id(item):
            raise ValueError(f"Invalid ScopeId in allowed_scopes: {item!r}")
        if item not in seen:
            seen.add(item)
            cleaned.append(item)
    if not cleaned:
        raise ValueError("allowed_scopes must be non-empty")
    if profile == "cloud_worker" and "local_private" in cleaned:
        raise ValueError("local_private scope is unconditionally forbidden for cloud_worker tokens")
    return sorted(cleaned)


def _load_token_scopes(record: Mapping[str, Any], profile: str) -> tuple[bool, list[str], str]:
    if "allowed_scopes" not in record or record.get("allowed_scopes") is None:
        return (True, ["public"], "default_public")
    try:
        scopes = _validate_allowed_scopes(record.get("allowed_scopes"), profile=profile)
        return (True, scopes, "ok")
    except ValueError as exc:
        return (False, [], str(exc))


def _validate_ttl(profile: str, ttl_seconds: int | None) -> int | None:
    if profile == "cloud_worker":
        eff = CLOUD_WORKER_DEFAULT_TTL_SECONDS if ttl_seconds is None else ttl_seconds
        if isinstance(eff, bool) or not isinstance(eff, int):
            raise ValueError(
                f"cloud_worker ttl_seconds must be an integer in [{CLOUD_WORKER_MIN_TTL_SECONDS}, {CLOUD_WORKER_MAX_TTL_SECONDS}]"
            )
        if eff < CLOUD_WORKER_MIN_TTL_SECONDS or eff > CLOUD_WORKER_MAX_TTL_SECONDS:
            raise ValueError(
                f"cloud_worker ttl_seconds={eff} out of range [{CLOUD_WORKER_MIN_TTL_SECONDS}, {CLOUD_WORKER_MAX_TTL_SECONDS}]"
            )
        return int(eff)
    if ttl_seconds is None:
        return None
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds < 60:
        raise ValueError("ttl_seconds must be an integer >= 60")
    return int(ttl_seconds)


def _is_human_only_escape_name(name: str) -> bool:
    clean = str(name or "").strip()
    if not clean:
        return False
    norm = re.sub(r"[\s-]+", "_", clean.lower())
    try:
        import cns_mcp as _mcp_mod  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_mcp as _mcp_mod  # type: ignore[no-redef]
    return clean in _mcp_mod.HUMAN_ONLY_ESCAPE_TOOLS or norm in _mcp_mod.HUMAN_ONLY_ESCAPE_TOOLS


def _normalize_scope_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        clean = raw.strip()
        return [clean] if clean else []
    if isinstance(raw, (list, tuple, set, frozenset)):
        return [str(x).strip() for x in raw if str(x).strip()]
    return []


def _scope_lattice_for_repo(repo_root: Path) -> Any:
    try:
        reg = cns_storage.StoreRegistry.for_repo(repo_root)
        lattice = getattr(reg, "scope_lattice", None)
        if lattice is not None:
            return lattice
    except Exception:  # noqa: BLE001 — fail closed to default lattice
        pass
    return cns_storage.DEFAULT_SCOPE_LATTICE


def _resolve_scope_intersection(
    repo_root: Path,
    token_scopes: Sequence[str],
    requested_scopes: Sequence[str],
    *,
    profile: str,
) -> tuple[bool, list[str], bool, str]:
    """Intersect token ``allowed_scopes`` with caller-requested scopes using ``ScopeLattice``.

    Returns ``(scope_allowed, effective_scopes, requests_local_private, reason)``.
    """
    lattice = _scope_lattice_for_repo(repo_root)
    tok_set = frozenset(token_scopes)
    req_list = [s for s in requested_scopes if s]
    requests_local_private = "local_private" in req_list

    if profile == "cloud_worker" and requests_local_private:
        return (False, [], True, "deny_local_private_scope_for_cloud_worker")

    if not req_list:
        effective = sorted(s for s in tok_set if not (profile == "cloud_worker" and s == "local_private"))
        if not effective:
            return (False, [], False, "empty_effective_scopes")
        return (True, effective, False, "ok")

    effective_set: set[str] = set()
    for req_scope in req_list:
        if not cns_storage.is_valid_scope_id(req_scope):
            return (False, [], requests_local_private, f"invalid_requested_scope:{req_scope}")
        if req_scope in tok_set or any(lattice.leq(req_scope, allowed) for allowed in tok_set):
            effective_set.add(req_scope)
        else:
            return (False, [], requests_local_private, f"scope_not_cleared:{req_scope}")

    if profile == "cloud_worker" and "local_private" in effective_set:
        return (False, [], True, "deny_local_private_scope_for_cloud_worker")
    return (True, sorted(effective_set), requests_local_private, "ok")


def _build_viewer_context(
    repo_root: Path,
    viewer_id: str,
    effective_scopes: Sequence[str],
) -> Any:
    is_mu = False
    try:
        cfg = cns_config.load_repo_config(repo_root=repo_root)
        is_mu = bool(cns_config.is_multi_user_mode(cfg))
    except Exception:  # noqa: BLE001 — fail closed
        is_mu = True
    eff_set = frozenset(effective_scopes)
    if is_mu:
        eff_set = eff_set & frozenset({"public"})
    if not eff_set:
        eff_set = frozenset({"public"})
    return cns_storage.ViewerContext.create(
        viewer_id=viewer_id,
        visible=eff_set,
        is_static_export=False,
        multi_user=is_mu,
    )


def _extract_host_without_port(host_header: str) -> str | None:
    raw = str(host_header or "").strip()
    if not raw or any(ch.isspace() for ch in raw) or "@" in raw or "/" in raw:
        return None
    if raw.startswith("["):
        end_idx = raw.find("]")
        if end_idx == -1:
            return None
        hostname = raw[1:end_idx]
        rest = raw[end_idx + 1 :]
        if rest:
            if not rest.startswith(":"):
                return None
            port_s = rest[1:]
            if not port_s.isdigit() or not (1 <= int(port_s) <= 65535):
                return None
        return hostname.lower()
    if raw == "::1":
        return "::1"
    if raw.count(":") > 1:
        return None
    if ":" in raw:
        hostname, port_s = raw.split(":", 1)
        if not port_s.isdigit() or not (1 <= int(port_s) <= 65535):
            return None
        return hostname.lower()
    return raw.lower()


def is_loopback_bind_host(host: str) -> bool:
    """Return True iff ``host`` is strictly ``127.0.0.1``, ``::1``, or ``localhost``."""
    if not isinstance(host, str):
        return False
    raw = host.strip()
    if not raw or raw != host or any(ch.isspace() for ch in raw):
        return False
    return raw.lower() in LOOPBACK_BIND_HOSTS


def validate_a2a_bind_host(host: str, *, allow_non_loopback: bool = False) -> str:
    """Enforce loopback-first bind host unless ``allow_non_loopback=True``."""
    clean = str(host or "").strip()
    if not clean:
        raise A2aBindError("A2A bind host must not be empty.")
    if is_loopback_bind_host(clean):
        return clean
    if allow_non_loopback:
        return clean
    raise A2aBindError(
        f"Refusing non-loopback A2A bind host {host!r}; default is 127.0.0.1/::1/localhost "
        "(pass --allow-non-loopback explicitly to opt in)."
    )


def _extract_bearer_token(headers: Mapping[str, Any]) -> str:
    for key, val in headers.items():
        if str(key).lower() == "authorization":
            parts = str(val or "").strip().split()
            if len(parts) == 2 and parts[0].lower() == "bearer":
                return parts[1]
            return ""
    return ""


# ---------------------------------------------------------------------------
# Token Management (0o600 .cns-local/a2a_tokens.json via GitPlainStore)
# ---------------------------------------------------------------------------


def create_a2a_token(
    repo_root: Path | str,
    *,
    label: str = "default",
    profile: str = "readonly",
    allowed_scopes: Sequence[str] | frozenset[str] | set[str] | None = None,
    ttl_seconds: int | None = None,
    rotate: bool = False,
) -> dict[str, Any]:
    """Create or rotate a SHA-256 hashed A2A bearer token in ``0o600`` ``.cns-local/a2a_tokens.json``.

    Defaults ``allowed_scopes`` strictly to ``["public"]``.
    Requires ``60 <= ttl_seconds <= 86400`` for ``cloud_worker`` and forbids
    ``local_private`` scope for ``cloud_worker``.
    """
    root = _repo_root_resolved(repo_root)
    clean_label = _validate_label(label)
    if profile not in VALID_A2A_PROFILES:
        raise ValueError(f"Invalid A2A profile {profile!r}; expected one of {', '.join(VALID_A2A_PROFILES)}")
    eff_ttl = _validate_ttl(profile, ttl_seconds)
    eff_scopes = (
        ["public"]
        if allowed_scopes is None
        else _validate_allowed_scopes(allowed_scopes, profile=profile)
    )

    target = _local_state_path(root, A2A_TOKENS_FILENAME, create_dir=True)
    lock = _lock_for(_TOKEN_STORE_LOCKS, _TOKEN_STORE_LOCKS_GUARD, str(target))
    with lock:
        tokens_map: dict[str, Any] = {}
        if target.exists():
            ok, parsed, reason = _read_0600_json_spi(root, target)
            if not ok or parsed is None or not isinstance(parsed.get("tokens"), dict):
                raise A2aTokenError(f"Refusing invalid/insecure A2A token store ({reason}): {target}")
            tokens_map = dict(parsed["tokens"])

        existing = tokens_map.get(clean_label)
        if isinstance(existing, dict) and not bool(existing.get("revoked", False)) and not rotate:
            exp_dt = _parse_utc_iso(existing.get("expires_at"))
            expired = exp_dt is not None and _utc_now() >= exp_dt
            if not expired:
                _sc_ok, ex_scopes, _ = _load_token_scopes(existing, str(existing.get("profile") or profile))
                return {
                    "ok": True,
                    "created": False,
                    "rotated": False,
                    "label": clean_label,
                    "profile": str(existing.get("profile") or profile),
                    "allowed_scopes": ex_scopes if _sc_ok else ["public"],
                    "fingerprint": str(existing.get("fingerprint") or ""),
                    "token": None,
                    "token_path": str(target),
                    "ttl_seconds": existing.get("ttl_seconds"),
                    "expires_at": existing.get("expires_at"),
                }

        raw_token = f"{A2A_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
        digest, fingerprint = _token_sha256_and_fingerprint(raw_token)
        now_dt = _utc_now()
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        expires_at_iso = (
            (now_dt + timedelta(seconds=eff_ttl)).isoformat().replace("+00:00", "Z")
            if eff_ttl is not None
            else None
        )
        is_rotation = isinstance(existing, dict)
        record: dict[str, Any] = {
            "label": clean_label,
            "profile": profile,
            "allowed_scopes": list(eff_scopes),
            "token_sha256": digest,
            "fingerprint": fingerprint,
            "created_at": str(existing.get("created_at") or now_iso) if is_rotation else now_iso,
            "rotated_at": now_iso if is_rotation else None,
            "revoked": False,
            "revoked_at": None,
            "ttl_seconds": eff_ttl,
            "expires_at": expires_at_iso,
            "repo_root_sha256": _repo_root_sha256(root),
        }
        tokens_map[clean_label] = record
        _write_0600_json_spi(
            root,
            target,
            {"schema_version": 1, "updated_at": now_iso, "tokens": tokens_map},
        )
        return {
            "ok": True,
            "created": not is_rotation,
            "rotated": is_rotation,
            "label": clean_label,
            "profile": profile,
            "allowed_scopes": list(eff_scopes),
            "fingerprint": fingerprint,
            "token": raw_token,
            "token_path": str(target),
            "ttl_seconds": eff_ttl,
            "expires_at": expires_at_iso,
        }


def list_a2a_tokens(repo_root: Path | str) -> dict[str, Any]:
    """Return metadata-only listing of A2A tokens (ZERO plaintext token or SHA-256 digest)."""
    root = _repo_root_resolved(repo_root)
    target = _local_state_path(root, A2A_TOKENS_FILENAME, create_dir=False)
    if not target.exists():
        return {"ok": True, "token_store_valid": False, "token_path": str(target), "tokens": []}
    lock = _lock_for(_TOKEN_STORE_LOCKS, _TOKEN_STORE_LOCKS_GUARD, str(target))
    with lock:
        ok, parsed, reason = _read_0600_json_spi(root, target)
    if not ok or parsed is None or not isinstance(parsed.get("tokens"), dict):
        return {
            "ok": False,
            "token_store_valid": False,
            "token_path": str(target),
            "reason": reason,
            "tokens": [],
        }
    now_dt = _utc_now()
    rows: list[dict[str, Any]] = []
    for lbl, rec in sorted(parsed["tokens"].items()):
        if not isinstance(rec, dict):
            continue
        prof = str(rec.get("profile") or "")
        sc_ok, scopes, _ = _load_token_scopes(rec, prof)
        exp_raw = rec.get("expires_at")
        exp_dt = _parse_utc_iso(exp_raw) if exp_raw is not None else None
        expired = (exp_raw is not None) and (exp_dt is None or now_dt >= exp_dt)
        rows.append(
            {
                "label": str(rec.get("label") or lbl),
                "profile": prof,
                "fingerprint": str(rec.get("fingerprint") or ""),
                "allowed_scopes": list(scopes) if sc_ok else [],
                "created_at": rec.get("created_at"),
                "rotated_at": rec.get("rotated_at"),
                "revoked": bool(rec.get("revoked", False)),
                "revoked_at": rec.get("revoked_at"),
                "ttl_seconds": rec.get("ttl_seconds"),
                "expires_at": exp_raw,
                "expired": bool(expired),
            }
        )
    return {"ok": True, "token_store_valid": True, "token_path": str(target), "tokens": rows}


def revoke_a2a_token(repo_root: Path | str, *, label: str) -> dict[str, Any]:
    """Revoke a named A2A bearer token in ``0o600`` ``.cns-local/a2a_tokens.json``."""
    root = _repo_root_resolved(repo_root)
    clean_label = _validate_label(label)
    target = _local_state_path(root, A2A_TOKENS_FILENAME, create_dir=False)
    if not target.exists():
        return {"ok": False, "revoked": False, "label": clean_label, "reason": "token_store_missing"}
    lock = _lock_for(_TOKEN_STORE_LOCKS, _TOKEN_STORE_LOCKS_GUARD, str(target))
    with lock:
        ok, parsed, reason = _read_0600_json_spi(root, target)
        if not ok or parsed is None or not isinstance(parsed.get("tokens"), dict):
            raise A2aTokenError(f"Refusing invalid/insecure A2A token store ({reason}): {target}")
        tokens_map = dict(parsed["tokens"])
        existing = tokens_map.get(clean_label)
        if not isinstance(existing, dict):
            return {"ok": False, "revoked": False, "label": clean_label, "reason": "label_not_found"}
        updated = dict(existing)
        updated["revoked"] = True
        updated["revoked_at"] = _utc_now_iso()
        tokens_map[clean_label] = updated
        _write_0600_json_spi(
            root,
            target,
            {"schema_version": 1, "updated_at": _utc_now_iso(), "tokens": tokens_map},
        )
        return {
            "ok": True,
            "revoked": True,
            "label": clean_label,
            "fingerprint": str(updated.get("fingerprint") or ""),
        }


def verify_a2a_bearer(
    repo_root: Path | str,
    raw_token: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify a presented A2A bearer token in constant time against ``0o600`` store."""
    try:
        root = _repo_root_resolved(repo_root)
        target = _local_state_path(root, A2A_TOKENS_FILENAME, create_dir=False)
    except (A2aTokenError, FileNotFoundError, OSError) as exc:
        return {"ok": False, "valid": False, "reason": f"token_store_unsafe: {exc}", "profile": "", "fingerprint": ""}

    if not target.exists():
        return {"ok": False, "valid": False, "reason": "token_store_missing", "profile": "", "fingerprint": ""}

    lock = _lock_for(_TOKEN_STORE_LOCKS, _TOKEN_STORE_LOCKS_GUARD, str(target))
    with lock:
        ok, parsed, reason = _read_0600_json_spi(root, target)
    if not ok or parsed is None or not isinstance(parsed.get("tokens"), dict):
        return {"ok": False, "valid": False, "reason": reason, "profile": "", "fingerprint": ""}

    tokens_map = parsed["tokens"]
    if not tokens_map:
        return {"ok": False, "valid": False, "reason": "token_store_empty", "profile": "", "fingerprint": ""}

    token = raw_token if isinstance(raw_token, str) else ""
    if not token or any(ch.isspace() for ch in token):
        return {"ok": False, "valid": False, "reason": "missing_or_malformed_bearer", "profile": "", "fingerprint": ""}

    presented_digest, _ = _token_sha256_and_fingerprint(token)
    matched_entry: dict[str, Any] | None = None
    matched_label = ""
    # Constant-time scan over every record without short-circuiting.
    for lbl, rec in tokens_map.items():
        if not isinstance(rec, dict):
            continue
        stored_digest = str(rec.get("token_sha256") or "")
        if len(stored_digest) != 64:
            continue
        eq = hmac.compare_digest(presented_digest, stored_digest)
        if eq and not bool(rec.get("revoked", False)) and matched_entry is None:
            matched_entry = rec
            matched_label = str(rec.get("label") or lbl)

    if matched_entry is None:
        return {"ok": False, "valid": False, "reason": "unauthorized_bearer", "profile": "", "fingerprint": ""}

    profile = str(matched_entry.get("profile") or "")
    fingerprint = str(matched_entry.get("fingerprint") or "")
    if profile not in VALID_A2A_PROFILES:
        return {"ok": False, "valid": False, "reason": "invalid_token_profile", "profile": profile, "fingerprint": fingerprint}

    stored_repo_hash = matched_entry.get("repo_root_sha256")
    if isinstance(stored_repo_hash, str) and len(stored_repo_hash) == 64:
        if not hmac.compare_digest(stored_repo_hash, _repo_root_sha256(root)):
            return {"ok": False, "valid": False, "reason": "repo_binding_mismatch", "profile": profile, "fingerprint": fingerprint}

    now_dt = now if now is not None else _utc_now()
    ttl_val = matched_entry.get("ttl_seconds")
    exp_raw = matched_entry.get("expires_at")
    if profile == "cloud_worker":
        ttl_ok = (
            isinstance(ttl_val, int)
            and not isinstance(ttl_val, bool)
            and CLOUD_WORKER_MIN_TTL_SECONDS <= ttl_val <= CLOUD_WORKER_MAX_TTL_SECONDS
        )
        exp_dt = _parse_utc_iso(exp_raw)
        if not ttl_ok or exp_dt is None:
            return {"ok": False, "valid": False, "reason": "ttl_missing_or_exceeds_max", "profile": profile, "fingerprint": fingerprint}
        if now_dt >= exp_dt:
            return {"ok": False, "valid": False, "reason": "token_expired", "profile": profile, "fingerprint": fingerprint}
    elif exp_raw is not None:
        exp_dt = _parse_utc_iso(exp_raw)
        if exp_dt is None or now_dt >= exp_dt:
            return {"ok": False, "valid": False, "reason": "token_expired", "profile": profile, "fingerprint": fingerprint}

    sc_ok, scopes, sc_reason = _load_token_scopes(matched_entry, profile)
    if not sc_ok:
        return {"ok": False, "valid": False, "reason": f"invalid_allowed_scopes:{sc_reason}", "profile": profile, "fingerprint": fingerprint}

    return {
        "ok": True,
        "valid": True,
        "reason": "ok",
        "label": matched_label,
        "profile": profile,
        "fingerprint": fingerprint,
        "allowed_scopes": scopes,
        "ttl_seconds": ttl_val,
        "expires_at": exp_raw,
    }


# ---------------------------------------------------------------------------
# Rate Limiter & Audit Logging
# ---------------------------------------------------------------------------


class A2aRateLimiter:
    """Thread-safe per-token rolling-window rate limiter."""

    def __init__(
        self,
        max_requests: int = DEFAULT_RATE_LIMIT_PER_MIN,
        window_seconds: float = 60.0,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_requests = int(max_requests)
        self.window_seconds = max(1.0, float(window_seconds))
        self._clock = clock if clock is not None else time.monotonic
        self._lock = threading.Lock()
        self._buckets: dict[str, collections.deque[float]] = {}

    def consume(self, token_key: str, *, max_requests_override: int | None = None) -> tuple[bool, int, int]:
        eff_max = self.max_requests if max_requests_override is None else min(self.max_requests, int(max_requests_override))
        if eff_max <= 0:
            return (False, 0, max(1, int(math.ceil(self.window_seconds))))
        now = float(self._clock())
        cutoff = now - self.window_seconds
        key = str(token_key or "anonymous")
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                dq = collections.deque()
                self._buckets[key] = dq
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= eff_max:
                wait_s = max(1, int(math.ceil((dq[0] + self.window_seconds) - now)))
                return (False, 0, wait_s)
            dq.append(now)
            return (True, max(0, eff_max - len(dq)), 0)


def _append_audit_record(
    repo_root: Path,
    *,
    token_fingerprint: str,
    profile: str,
    method: str,
    skill: str,
    status_code: int,
    decision: str,
    latency_ms: float,
    extra_secret: str = "",
) -> None:
    target = _local_state_path(repo_root, A2A_AUDIT_FILENAME, create_dir=True)
    fp = str(token_fingerprint or "").strip().lower()
    if not _SAFE_FINGERPRINT_RE.match(fp):
        fp = "anonymous"
    record = {
        "timestamp": _utc_now_iso(),
        "token_fingerprint": fp,
        "profile": _scrub_secret_text(profile, extra_secret)[:64],
        "method": _scrub_secret_text(method, extra_secret)[:64],
        "skill": _scrub_secret_text(skill, extra_secret)[:64],
        "status_code": int(status_code),
        "decision": _scrub_secret_text(decision, extra_secret)[:64],
        "latency_ms": round(max(0.0, float(latency_ms)), 3),
    }
    line = json.dumps(record, ensure_ascii=False)
    lock = _lock_for(_AUDIT_LOCKS, _AUDIT_LOCKS_GUARD, str(target))
    with lock:
        store = _store_for(repo_root)
        ref = _obj_ref_for(repo_root, target)
        existing_lines: list[str] = []
        if target.exists():
            try:
                res = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
                if isinstance(res, cns_storage.Readable):
                    txt = res.content.decode("utf-8", errors="replace") if isinstance(res.content, bytes) else str(res.content)
                    existing_lines = [ln for ln in txt.splitlines() if ln.strip()]
            except Exception:  # noqa: BLE001
                existing_lines = []
        existing_lines.append(line)
        if len(existing_lines) > MAX_A2A_AUDIT_ENTRIES:
            existing_lines = existing_lines[-MAX_A2A_AUDIT_ENTRIES:]
        payload = ("\n".join(existing_lines) + "\n").encode("utf-8")
        store.write_cas(
            ref,
            payload,
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id="local_private",
            mode=0o600,
        )
        if os.name != "nt":
            os.chmod(str(target), 0o600)


# ---------------------------------------------------------------------------
# Agent Card Builder (STRICTLY public static metadata — zero scope enumeration)
# ---------------------------------------------------------------------------


def build_agent_card(
    *,
    base_url: str = f"http://{DEFAULT_A2A_HOST}:{DEFAULT_A2A_PORT}",
    profile: str = "readonly",
) -> dict[str, Any]:
    """Build A2A ``/.well-known/agent.json`` Agent Card.

    Emits ZERO non-public or custom-mount scope names or counts.
    """
    eff_profile = profile if profile in VALID_A2A_PROFILES else "readonly"
    skills: list[dict[str, Any]] = []
    for spec in A2A_SKILL_SPECS.values():
        skills.append(
            {
                "id": spec["id"],
                "name": spec["name"],
                "description": spec["description"],
                "tags": list(spec["tags"]),
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
                "inputSchema": spec["inputSchema"],
                "outputSchema": spec["outputSchema"],
            }
        )
    return {
        "name": "SwarmCNS A2A Bridge",
        "description": "Zero-dependency, loopback-first A2A bridge for SwarmCNS governance, triage, frontier inspection, and memory recall.",
        "url": f"{base_url.rstrip('/')}/a2a",
        "version": str(CNS_VERSION),
        "protocolVersion": A2A_PROTOCOL_VERSION,
        "provider": {
            "organization": "SwarmCNS",
            "url": "https://swarmcns.ai",
        },
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": True,
            "inputRequired": True,
        },
        "authentication": {
            "schemes": ["bearer"],
            "credentials": "Loopback-issued bearer token stored as SHA-256 hash in 0o600 local store.",
        },
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "supportedProfileCeiling": eff_profile,
        "skills": skills,
    }


# ---------------------------------------------------------------------------
# Response Parsing & Human-Gate Detection Helpers
# ---------------------------------------------------------------------------


def _extract_mcp_tool_payload(mcp_result: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Parse ``CnsMcpServer._handle_tools_call`` response into ``(is_error, payload_dict)``."""
    is_err = bool(mcp_result.get("isError", False))
    content = mcp_result.get("content") or []
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, Mapping) and isinstance(first.get("text"), str):
            try:
                parsed = json.loads(first["text"])
                if isinstance(parsed, dict):
                    return (is_err, parsed)
                return (is_err, {"value": parsed})
            except json.JSONDecodeError:
                return (is_err, {"message": first["text"]})
    return (is_err, dict(mcp_result))


def _detect_human_gate(payload: Mapping[str, Any]) -> dict[str, str] | None:
    """Detect ``ask_human`` / ``DEC-*`` / approval request gates inside a policy or tool payload."""
    verdict = str(payload.get("verdict") or "")
    gate_decision = str(payload.get("gate_decision") or "")
    status = str(payload.get("status") or "")
    err = str(payload.get("error") or "")
    err_type = str(payload.get("error_type") or "")
    needs_human = (
        bool(payload.get("needs_human"))
        or verdict == "ask_human"
        or gate_decision == "ask_human"
        or status in ("waiting_human", "input-required", "pending_approval", "approval_required")
        or err in ("ApprovalRequired", "ActionApprovalRequired", "HumanDecisionRequired", "DecisionBlockedError")
        or err_type in ("ActionApprovalRequired", "ApprovalRequired", "HumanDecisionRequired")
    )
    decision_id = str(payload.get("decision_id") or "").strip()
    approval_request_id = str(payload.get("approval_request_id") or payload.get("request_id") or "").strip()
    if not decision_id or not approval_request_id:
        blob = json.dumps(payload, ensure_ascii=False, default=str)
        if not decision_id:
            m_dec = _DEC_ID_RE.search(blob)
            if m_dec:
                decision_id = m_dec.group(0)
        if not approval_request_id:
            m_apr = _APR_ID_RE.search(blob)
            if m_apr:
                approval_request_id = m_apr.group(0)
    if needs_human or decision_id or (approval_request_id and verdict == "ask_human"):
        return {
            "approval_request_id": approval_request_id,
            "decision_id": decision_id,
            "reason": str(payload.get("message") or payload.get("reason") or "Human approval or decision required."),
        }
    return None


def _jsonrpc_error(req_id: Any, code: int, message: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": int(code), "message": str(message)}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _extract_skill_and_args(params: Mapping[str, Any]) -> tuple[str, dict[str, Any], str | None]:
    """Extract ``(skill_or_tool_name, args_dict, explicit_task_id)`` from A2A ``tasks/send`` params."""
    task_id_raw = params.get("id")
    task_id = str(task_id_raw).strip() if task_id_raw is not None and str(task_id_raw).strip() else None

    if isinstance(params.get("skill"), str) and params["skill"].strip():
        raw_args = params.get("input")
        if raw_args is None:
            raw_args = params.get("arguments")
        args_dict = dict(raw_args) if isinstance(raw_args, Mapping) else {}
        return (params["skill"].strip(), args_dict, task_id)

    if isinstance(params.get("tool"), str) and params["tool"].strip():
        raw_args = params.get("arguments")
        if raw_args is None:
            raw_args = params.get("input")
        args_dict = dict(raw_args) if isinstance(raw_args, Mapping) else {}
        return (params["tool"].strip(), args_dict, task_id)

    message = params.get("message")
    if isinstance(message, Mapping):
        parts = message.get("parts") or []
        if isinstance(parts, list):
            for part in parts:
                if not isinstance(part, Mapping):
                    continue
                if part.get("type") == "data" and isinstance(part.get("data"), Mapping):
                    data_obj = part["data"]
                    s_name = str(data_obj.get("skill") or data_obj.get("tool") or "").strip()
                    if s_name:
                        raw_args = data_obj.get("input")
                        if raw_args is None:
                            raw_args = data_obj.get("arguments")
                        args_dict = dict(raw_args) if isinstance(raw_args, Mapping) else {
                            k: v for k, v in data_obj.items() if k not in ("skill", "tool")
                        }
                        return (s_name, args_dict, task_id)
                if part.get("type") == "text" and isinstance(part.get("text"), str):
                    txt = part["text"].strip()
                    if txt.startswith("{"):
                        try:
                            parsed = json.loads(txt)
                            if isinstance(parsed, Mapping):
                                s_name = str(parsed.get("skill") or parsed.get("tool") or "").strip()
                                if s_name:
                                    raw_args = parsed.get("input") or parsed.get("arguments")
                                    args_dict = dict(raw_args) if isinstance(raw_args, Mapping) else {}
                                    return (s_name, args_dict, task_id)
                        except json.JSONDecodeError:
                            pass
    return ("", {}, task_id)


def _strip_private_keys_if_public_only(obj: Any, effective_scopes: Sequence[str]) -> Any:
    """Defense-in-depth scrub ensuring non-public metadata fields never leak to public-only tokens."""
    if "local_private" in effective_scopes and "repo_private" in effective_scopes:
        return obj
    allow_repo_private = "repo_private" in effective_scopes
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if ks in ("local_private", "private_stream_names", "private_paths", "token_sha256"):
                continue
            if not allow_repo_private and ks in ("repo_private", "private_streams", "custom_mounts"):
                continue
            if ks == "scope_id" and isinstance(v, str) and v not in effective_scopes:
                continue
            out[ks] = _strip_private_keys_if_public_only(v, effective_scopes)
        return out
    if isinstance(obj, list):
        return [_strip_private_keys_if_public_only(item, effective_scopes) for item in obj]
    return obj


# ---------------------------------------------------------------------------
# A2A Server (in-process handle_request + loopback ThreadingHTTPServer)
# ---------------------------------------------------------------------------


class A2aServer:
    """Loopback-first, zero-dependency A2A protocol server for SwarmCNS."""

    def __init__(
        self,
        repo_root: Path | str,
        *,
        host: str = DEFAULT_A2A_HOST,
        port: int = DEFAULT_A2A_PORT,
        profile: str = "readonly",
        allow_non_loopback: bool = False,
        allowed_hosts: Sequence[str] | None = None,
        rate_limit_per_min: int = DEFAULT_RATE_LIMIT_PER_MIN,
        clock: Callable[[], datetime] | None = None,
        rate_clock: Callable[[], float] | None = None,
    ) -> None:
        self.repo_root = _repo_root_resolved(repo_root)
        self.host = validate_a2a_bind_host(host, allow_non_loopback=allow_non_loopback)
        self.port = int(port)
        if not (0 <= self.port <= 65535):
            raise A2aBindError(f"Invalid TCP port: {self.port}")
        if profile not in VALID_A2A_PROFILES:
            raise ValueError(f"Invalid A2A server profile {profile!r}; expected one of {', '.join(VALID_A2A_PROFILES)}")
        self.profile = profile
        self.allow_non_loopback = bool(allow_non_loopback)
        self.is_loopback_or_opt_in = is_loopback_bind_host(self.host) or self.allow_non_loopback
        self.allowed_hosts = tuple(str(h).strip().lower() for h in (allowed_hosts or ()) if str(h).strip())
        self.rate_limiter = A2aRateLimiter(max_requests=rate_limit_per_min, clock=rate_clock)
        self._clock = clock if clock is not None else _utc_now
        self._tasks_guard = threading.Lock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load_tasks_best_effort()

    @property
    def base_url(self) -> str:
        host_fmt = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"http://{host_fmt}:{self.port}"

    def _is_host_header_allowed(self, headers: Mapping[str, Any], *, require_host: bool = False) -> bool:
        raw_host = ""
        for k, v in headers.items():
            if str(k).lower() == "host":
                raw_host = str(v or "")
                break
        if not raw_host:
            return not require_host  # Require Host on live HTTP sockets; allow omission in direct in-process tests.
        hostname = _extract_host_without_port(raw_host)
        if not hostname:
            return False
        if hostname in LOOPBACK_BIND_HOSTS:
            return True
        if self.allow_non_loopback and hostname == self.host.lower():
            return True
        return hostname in self.allowed_hosts

    def _check_browser_and_content_headers(
        self,
        headers: Mapping[str, Any],
        *,
        http_method: str,
        require_json_ct: bool = False,
    ) -> tuple[int, dict[str, Any]] | None:
        norm = {str(k).strip().lower(): str(v or "").strip() for k, v in headers.items() if v is not None}
        if "origin" in norm:
            return (403, {"ok": False, "error": "forbidden_cross_origin", "reason": "Browser Origin header rejected."})
        sfs = norm.get("sec-fetch-site", "").lower()
        if sfs and sfs not in ("none", "same-origin"):
            return (403, {"ok": False, "error": "forbidden_cross_site", "reason": f"Cross-site Sec-Fetch-Site rejected: {sfs!r}."})
        if http_method == "POST":
            raw_ct = norm.get("content-type", "")
            if require_json_ct or raw_ct:
                media_type = raw_ct.split(";", 1)[0].strip().lower()
                if media_type != "application/json":
                    return (
                        415,
                        _jsonrpc_error(None, -32600, "Unsupported Media Type: Content-Type must be application/json"),
                    )
        return None

    def _load_tasks_best_effort(self) -> None:
        target = _local_state_path(self.repo_root, A2A_TASKS_FILENAME, create_dir=False)
        if not target.exists():
            return
        lock = _lock_for(_TASK_STORE_LOCKS, _TASK_STORE_LOCKS_GUARD, str(target))
        with lock:
            ok, parsed, _ = _read_0600_json_spi(self.repo_root, target)
        if ok and isinstance(parsed, dict) and isinstance(parsed.get("tasks"), dict):
            with self._tasks_guard:
                self._tasks = {
                    str(k): dict(v)
                    for k, v in parsed["tasks"].items()
                    if isinstance(v, Mapping)
                }

    def _save_tasks(self) -> None:
        target = _local_state_path(self.repo_root, A2A_TASKS_FILENAME, create_dir=True)
        with self._tasks_guard:
            if len(self._tasks) > MAX_A2A_TASKS:
                ordered = sorted(
                    self._tasks.items(),
                    key=lambda kv: str(kv[1].get("updated_at") or ""),
                )
                self._tasks = dict(ordered[-MAX_A2A_TASKS:])
            snapshot = {"schema_version": 1, "updated_at": _utc_now_iso(), "tasks": dict(self._tasks)}
        lock = _lock_for(_TASK_STORE_LOCKS, _TASK_STORE_LOCKS_GUARD, str(target))
        with lock:
            _write_0600_json_spi(self.repo_root, target, snapshot)

    def _make_task_view(self, record: Mapping[str, Any]) -> dict[str, Any]:
        """Return public A2A task JSON without internal ownership metadata."""
        return {
            "id": record["id"],
            "sessionId": record.get("sessionId"),
            "skill": record.get("skill"),
            "status": dict(record["status"]),
            "artifacts": list(record.get("artifacts") or []),
            "history": list(record.get("history") or []),
        }

    def handle_request(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, Any] | None = None,
        body: bytes | str | None = None,
        from_http_socket: bool = False,
        client_ip: str | None = None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """In-process HTTP request handler (sandbox-safe; requires zero socket binds).

        Returns ``(status_code, response_headers, json_body)``.
        """
        started = time.monotonic()
        req_headers = dict(headers or {})
        http_method = str(method or "").strip().upper()
        parsed_url = urllib.parse.urlsplit(str(path or "/"))
        route = parsed_url.path or "/"
        base_resp_headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }

        if from_http_socket and not self.allow_non_loopback and client_ip is not None:
            if not is_loopback_bind_host(client_ip):
                return (403, base_resp_headers, {"ok": False, "error": "forbidden_non_loopback_peer"})

        if not self._is_host_header_allowed(req_headers, require_host=from_http_socket):
            return (403, base_resp_headers, {"ok": False, "error": "forbidden_host_header"})

        hdr_err = self._check_browser_and_content_headers(
            req_headers,
            http_method=http_method,
            require_json_ct=from_http_socket and route == "/a2a",
        )
        if hdr_err is not None:
            return (hdr_err[0], base_resp_headers, hdr_err[1])

        # Public Agent Card endpoint: ZERO non-public/custom-mount scope names or counts.
        if route == "/.well-known/agent.json":
            if http_method != "GET":
                return (405, base_resp_headers, {"ok": False, "error": "method_not_allowed"})
            card = build_agent_card(base_url=self.base_url, profile=self.profile)
            return (200, base_resp_headers, card)

        if route != "/a2a":
            return (404, base_resp_headers, {"ok": False, "error": "not_found"})

        if http_method != "POST":
            return (405, base_resp_headers, {"ok": False, "error": "method_not_allowed"})

        raw_token = _extract_bearer_token(req_headers)
        auth = verify_a2a_bearer(self.repo_root, raw_token, now=self._clock())
        token_fp = str(auth.get("fingerprint") or "")
        token_prof = str(auth.get("profile") or "")

        if not auth.get("ok"):
            status_code = 401
            _append_audit_record(
                self.repo_root,
                token_fingerprint=token_fp,
                profile=token_prof,
                method=http_method,
                skill="",
                status_code=status_code,
                decision=f"deny_invalid_token_or_ttl:{auth.get('reason')}",
                latency_ms=(time.monotonic() - started) * 1000.0,
                extra_secret=raw_token,
            )
            return (
                status_code,
                base_resp_headers,
                _jsonrpc_error(None, -32001, "Unauthorized", {"reason": str(auth.get("reason") or "unauthorized")}),
            )

        rl_cap = CLOUD_WORKER_RATE_LIMIT_PER_MIN if token_prof == "cloud_worker" else None
        rl_ok, rl_rem, retry_after = self.rate_limiter.consume(
            token_fp or str(auth.get("label") or "token"),
            max_requests_override=rl_cap,
        )
        base_resp_headers["X-RateLimit-Remaining"] = str(rl_rem)
        if not rl_ok:
            base_resp_headers["Retry-After"] = str(retry_after)
            _append_audit_record(
                self.repo_root,
                token_fingerprint=token_fp,
                profile=token_prof,
                method=http_method,
                skill="",
                status_code=429,
                decision="deny_rate_limited_429",
                latency_ms=(time.monotonic() - started) * 1000.0,
                extra_secret=raw_token,
            )
            return (
                429,
                base_resp_headers,
                _jsonrpc_error(None, -32029, "Rate limit exceeded", {"retry_after_seconds": retry_after}),
            )

        if body is None:
            raw_bytes = b""
        elif isinstance(body, bytes):
            raw_bytes = body
        else:
            raw_bytes = str(body).encode("utf-8")

        if len(raw_bytes) > MAX_A2A_BODY_BYTES:
            return (413, base_resp_headers, _jsonrpc_error(None, -32600, "Request body exceeds maximum size"))

        try:
            rpc = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return (400, base_resp_headers, _jsonrpc_error(None, -32700, "Parse error"))

        if not isinstance(rpc, Mapping) or rpc.get("jsonrpc") != "2.0":
            return (400, base_resp_headers, _jsonrpc_error(rpc.get("id") if isinstance(rpc, Mapping) else None, -32600, "Invalid JSON-RPC 2.0 request"))

        req_id = rpc.get("id")
        rpc_method = str(rpc.get("method") or "").strip()
        params = rpc.get("params")
        if params is None:
            params = {}
        if not isinstance(params, Mapping):
            return (400, base_resp_headers, _jsonrpc_error(req_id, -32602, "params must be an object"))

        if rpc_method not in ALLOWED_A2A_JSONRPC_METHODS:
            return (404, base_resp_headers, _jsonrpc_error(req_id, -32601, f"Method not found: {rpc_method!r}"))

        if rpc_method == "tasks/send":
            code, resp, skill_name, decision = self._handle_tasks_send(req_id, params, auth, raw_token)
        elif rpc_method == "tasks/get":
            code, resp, skill_name, decision = self._handle_tasks_get(req_id, params, auth)
        else:
            code, resp, skill_name, decision = self._handle_tasks_cancel(req_id, params, auth)

        _append_audit_record(
            self.repo_root,
            token_fingerprint=token_fp,
            profile=token_prof,
            method=rpc_method,
            skill=skill_name,
            status_code=code,
            decision=decision,
            latency_ms=(time.monotonic() - started) * 1000.0,
            extra_secret=raw_token,
        )
        return (code, base_resp_headers, resp)

    def _handle_tasks_send(
        self,
        req_id: Any,
        params: Mapping[str, Any],
        auth: Mapping[str, Any],
        raw_token: str,
    ) -> tuple[int, dict[str, Any], str, str]:
        token_profile = str(auth["profile"])
        token_fp = str(auth["fingerprint"])
        token_label = str(auth.get("label") or token_fp)
        token_scopes = list(auth["allowed_scopes"])

        skill_name, skill_args, explicit_task_id = _extract_skill_and_args(params)
        if not skill_name:
            return (400, _jsonrpc_error(req_id, -32602, "tasks/send requires a 'skill' name"), "", "invalid_params")

        task_id = explicit_task_id or f"task_{secrets.token_hex(8)}"
        if not _SAFE_TASK_ID_RE.match(task_id):
            return (400, _jsonrpc_error(req_id, -32602, "Invalid task id format"), skill_name, "invalid_task_id")

        # 1. Check unconditional HUMAN_ONLY_ESCAPE_TOOLS denial BEFORE skill lookup.
        nested_tool = str(skill_args.get("tool") or "").strip() if isinstance(skill_args, Mapping) else ""
        is_escape = _is_human_only_escape_name(skill_name) or _is_human_only_escape_name(nested_tool)
        if is_escape:
            decision = evaluate_a2a_profile_gate(
                token_profile=token_profile,
                server_profile=self.profile,
                skill_tier="human_only_escape",
                is_loopback_or_opt_in=self.is_loopback_or_opt_in,
                token_valid_and_live=True,
                is_human_only_escape=True,
                scope_allowed=True,
                requests_local_private=False,
                policy_allowed=True,
                needs_human_input=False,
            )
            return (
                403,
                _jsonrpc_error(
                    req_id,
                    -32003,
                    f"Human-only escape tool {skill_name!r} is unconditionally denied across all A2A profiles.",
                    {"decision": decision},
                ),
                skill_name,
                decision,
            )

        spec = A2A_SKILL_SPECS.get(skill_name)
        if spec is None:
            return (404, _jsonrpc_error(req_id, -32602, f"Unknown A2A skill: {skill_name!r}"), skill_name, "unknown_skill")

        # 2. Scope intersection (token allowed_scopes ∩ requested scopes via ScopeLattice).
        req_scopes = _normalize_scope_list(params.get("requested_scopes")) + _normalize_scope_list(params.get("scope_id"))
        req_scopes += _normalize_scope_list(skill_args.get("scope_id"))
        scope_allowed, effective_scopes, requests_local_private, scope_reason = _resolve_scope_intersection(
            self.repo_root,
            token_scopes,
            req_scopes,
            profile=token_profile,
        )
        viewer = _build_viewer_context(
            self.repo_root,
            viewer_id=f"a2a:{token_label}",
            effective_scopes=effective_scopes if effective_scopes else ["public"],
        )

        # 3. Pre-check profile ceiling & skill tier via formal gate.
        pre_decision = evaluate_a2a_profile_gate(
            token_profile=token_profile,
            server_profile=self.profile,
            skill_tier=str(spec["tier"]),
            is_loopback_or_opt_in=self.is_loopback_or_opt_in,
            token_valid_and_live=True,
            is_human_only_escape=False,
            scope_allowed=scope_allowed,
            requests_local_private=requests_local_private,
            policy_allowed=True,
            needs_human_input=False,
        )
        if pre_decision != "allow_dispatch":
            msg_map = {
                "deny_scope_noninterference": f"Scope denied ({scope_reason}).",
                "deny_profile_ceiling": f"Token profile {token_profile!r} exceeds server ceiling {self.profile!r}.",
                "deny_skill_tier": f"Skill {skill_name!r} (tier={spec['tier']}) is not permitted for profile {token_profile!r}.",
            }
            return (
                403,
                _jsonrpc_error(
                    req_id,
                    -32003,
                    msg_map.get(pre_decision, f"A2A gate denied request: {pre_decision}"),
                    {"decision": pre_decision},
                ),
                skill_name,
                pre_decision,
            )

        # 4. Prepare final MCP arguments FIRST so policy pre-check and CnsMcpServer bind identical canonical args.
        approval_token = skill_args.get("_approval_token")
        clean_args = {k: v for k, v in skill_args.items() if k not in ("_approval_token", "scope_id")}
        exclude_priv = not ("local_private" in viewer.visible or "repo_private" in viewer.visible)
        run_verify = bool(clean_args.pop("verify", False)) if skill_name == "claim_and_verify_card" else False
        verify_strict = bool(clean_args.pop("verify_strict", False)) if skill_name == "claim_and_verify_card" else False

        call_args = dict(clean_args)
        if spec["mcp_tool"] == "cns_skeptic_audit":
            call_args.pop("card_id", None)
        if spec["mcp_tool"] in ("cns_ready", "cns_recall_related", "cns_verify_repo") and exclude_priv:
            call_args["exclude_private"] = True

        actor_id = f"a2a:{token_label}"
        target_resource = cns_action_policy.infer_target_resource(call_args)
        policy_scope_id = cns_action_policy.resolve_target_scope_id(
            self.repo_root,
            skill_args,
            tool=str(spec["mcp_tool"]),
            default="repo_private",
        )

        # Pre-check declarative cns/action_policy.yaml WITHOUT consuming the single-use token here;
        # CnsMcpServer._handle_tools_call performs the single atomic consume_approval=True on dispatch.
        pol_res = cns_action_policy.evaluate_action_policy(
            self.repo_root,
            actor=actor_id,
            profile=token_profile,
            tool=str(spec["mcp_tool"]),
            effect_class=str(spec["effect_class"]),
            target_resource=target_resource,
            scope_id=policy_scope_id,
            args=call_args,
            approval_token=str(approval_token) if approval_token is not None else None,
            consume_approval=False,
            is_human_only_escape=False,
        )
        pol_verdict = str(pol_res.get("verdict") or "")
        if pol_verdict == "ask_human" and approval_token is None:
            apr_id = str(pol_res.get("approval_request_id") or "")
            if not apr_id:
                try:
                    req_rec = cns_action_policy.request_action_approval(
                        self.repo_root,
                        actor=actor_id,
                        profile=token_profile,
                        tool=str(spec["mcp_tool"]),
                        effect_class=str(spec["effect_class"]),
                        target_resource=target_resource,
                        scope_id=policy_scope_id,
                        args=call_args,
                        reason="; ".join(str(r) for r in (pol_res.get("reasons") or ["Action requires human approval."])),
                        rule_ids=list((pol_res.get("matched_rules") or {}).get("ask") or []),
                    )
                    apr_id = str(req_rec.get("request_id") or "")
                except Exception:  # noqa: BLE001
                    apr_id = ""
            gate_dec = evaluate_a2a_profile_gate(
                token_profile=token_profile,
                server_profile=self.profile,
                skill_tier=str(spec["tier"]),
                is_loopback_or_opt_in=self.is_loopback_or_opt_in,
                token_valid_and_live=True,
                is_human_only_escape=False,
                scope_allowed=True,
                requests_local_private=False,
                policy_allowed=True,
                needs_human_input=True,
            )
            now_iso = _utc_now_iso()
            record = {
                "id": task_id,
                "sessionId": params.get("sessionId"),
                "skill": skill_name,
                "owner_fingerprint": token_fp,
                "clearance_hash": viewer.viewer_clearance_hash,
                "updated_at": now_iso,
                "status": {
                    "state": "input-required",
                    "timestamp": now_iso,
                    "message": "Action requires human approval before execution.",
                    "approval_request_id": apr_id,
                    "decision_id": "",
                },
                "artifacts": [],
                "history": [{"state": "submitted", "timestamp": now_iso}, {"state": "input-required", "timestamp": now_iso}],
            }
            with self._tasks_guard:
                self._tasks[task_id] = record
            self._save_tasks()
            return (200, _jsonrpc_result(req_id, self._make_task_view(record)), skill_name, gate_dec)

        if not bool(pol_res.get("allowed", False)):
            gate_dec = evaluate_a2a_profile_gate(
                token_profile=token_profile,
                server_profile=self.profile,
                skill_tier=str(spec["tier"]),
                is_loopback_or_opt_in=self.is_loopback_or_opt_in,
                token_valid_and_live=True,
                is_human_only_escape=False,
                scope_allowed=True,
                requests_local_private=False,
                policy_allowed=False,
                needs_human_input=False,
            )
            return (
                403,
                _jsonrpc_error(
                    req_id,
                    -32003,
                    f"Action policy denied skill {skill_name!r} ({pol_verdict}).",
                    {"decision": gate_dec, "policy_verdict": pol_verdict, "approval_verdict": pol_res.get("approval_verdict"), "reasons": list(pol_res.get("reasons") or [])},
                ),
                skill_name,
                gate_dec,
            )

        # 5. Dispatch through CnsMcpServer preserving owns_paths, claim_epoch, ViewerContext,
        # and forwarding _approval_token for single atomic consume_approval=True.
        try:
            import cns_mcp as _mcp_mod  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_mcp as _mcp_mod  # type: ignore[no-redef]
        mcp_srv = _mcp_mod.CnsMcpServer(
            self.repo_root,
            profile=token_profile,
            agent=f"a2a-{token_label}",
            allowed_scopes=viewer.visible,
            viewer=viewer,
            caller_identity=actor_id,
            caller_label=token_label,
            is_http=True,
        )
        dispatch_args = dict(call_args)
        if approval_token is not None:
            dispatch_args["_approval_token"] = str(approval_token)

        mcp_res = mcp_srv._handle_tools_call({"name": spec["mcp_tool"], "arguments": dispatch_args})
        is_err, tool_payload = _extract_mcp_tool_payload(mcp_res)
        tool_payload = _strip_private_keys_if_public_only(tool_payload, sorted(viewer.visible))

        # Check if the delegated tool surfaced a human gate (DEC-* / approval_request_id / waiting_human).
        human_gate = _detect_human_gate(tool_payload)
        now_iso = _utc_now_iso()
        if human_gate is not None:
            record = {
                "id": task_id,
                "sessionId": params.get("sessionId"),
                "skill": skill_name,
                "owner_fingerprint": token_fp,
                "clearance_hash": viewer.viewer_clearance_hash,
                "updated_at": now_iso,
                "status": {
                    "state": "input-required",
                    "timestamp": now_iso,
                    "message": _scrub_secret_text(human_gate["reason"], raw_token),
                    "approval_request_id": human_gate["approval_request_id"],
                    "decision_id": human_gate["decision_id"],
                },
                "artifacts": [],
                "history": [{"state": "submitted", "timestamp": now_iso}, {"state": "input-required", "timestamp": now_iso}],
            }
            with self._tasks_guard:
                self._tasks[task_id] = record
            self._save_tasks()
            return (200, _jsonrpc_result(req_id, self._make_task_view(record)), skill_name, "return_input_required")

        output_obj: dict[str, Any] = {"ok": not is_err, "result": tool_payload}
        if skill_name == "claim_and_verify_card" and run_verify and not is_err:
            v_args: dict[str, Any] = {"strict": verify_strict}
            if exclude_priv:
                v_args["exclude_private"] = True
            v_res = mcp_srv._handle_tools_call({"name": "cns_verify_repo", "arguments": v_args})
            v_err, v_payload = _extract_mcp_tool_payload(v_res)
            v_payload = _strip_private_keys_if_public_only(v_payload, sorted(viewer.visible))
            output_obj["verification"] = {"ok": not v_err, "result": v_payload}
            output_obj["ok"] = not v_err

        final_state = "failed" if not output_obj["ok"] else "completed"
        scrubbed_json = _scrub_secret_text(json.dumps(output_obj, ensure_ascii=False, default=str), raw_token)
        scrubbed_data = json.loads(scrubbed_json)
        record = {
            "id": task_id,
            "sessionId": params.get("sessionId"),
            "skill": skill_name,
            "owner_fingerprint": token_fp,
            "clearance_hash": viewer.viewer_clearance_hash,
            "updated_at": now_iso,
            "status": {
                "state": final_state,
                "timestamp": now_iso,
                "message": "Skill completed." if final_state == "completed" else str(tool_payload.get("message") or tool_payload.get("error") or "Skill failed."),
            },
            "artifacts": [
                {
                    "name": f"{skill_name}-result",
                    "parts": [{"type": "data", "data": scrubbed_data}],
                }
            ],
            "history": [
                {"state": "submitted", "timestamp": now_iso},
                {"state": final_state, "timestamp": now_iso},
            ],
        }
        with self._tasks_guard:
            self._tasks[task_id] = record
        self._save_tasks()
        return (200, _jsonrpc_result(req_id, self._make_task_view(record)), skill_name, "allow_dispatch" if final_state == "completed" else "tool_error")

    def _lookup_owned_task(self, task_id: str, auth: Mapping[str, Any]) -> dict[str, Any] | None:
        token_fp = str(auth["fingerprint"])
        viewer = _build_viewer_context(
            self.repo_root,
            viewer_id=f"a2a:{auth.get('label') or token_fp}",
            effective_scopes=list(auth["allowed_scopes"]),
        )
        with self._tasks_guard:
            rec = self._tasks.get(task_id)
            if rec is None:
                return None
            if not hmac.compare_digest(str(rec.get("owner_fingerprint") or ""), token_fp):
                return None
            if str(rec.get("clearance_hash") or "") != viewer.viewer_clearance_hash:
                return None
            return dict(rec)

    def _handle_tasks_get(
        self,
        req_id: Any,
        params: Mapping[str, Any],
        auth: Mapping[str, Any],
    ) -> tuple[int, dict[str, Any], str, str]:
        task_id = str(params.get("id") or "").strip()
        if not task_id or not _SAFE_TASK_ID_RE.match(task_id):
            return (400, _jsonrpc_error(req_id, -32602, "tasks/get requires a valid 'id'"), "", "invalid_params")
        rec = self._lookup_owned_task(task_id, auth)
        if rec is None:
            return (404, _jsonrpc_error(req_id, -32004, "Task not found"), "", "task_not_found")
        return (200, _jsonrpc_result(req_id, self._make_task_view(rec)), str(rec.get("skill") or ""), "allow_task_get")

    def _handle_tasks_cancel(
        self,
        req_id: Any,
        params: Mapping[str, Any],
        auth: Mapping[str, Any],
    ) -> tuple[int, dict[str, Any], str, str]:
        task_id = str(params.get("id") or "").strip()
        if not task_id or not _SAFE_TASK_ID_RE.match(task_id):
            return (400, _jsonrpc_error(req_id, -32602, "tasks/cancel requires a valid 'id'"), "", "invalid_params")
        rec = self._lookup_owned_task(task_id, auth)
        if rec is None:
            return (404, _jsonrpc_error(req_id, -32004, "Task not found"), "", "task_not_found")
        cur_state = str((rec.get("status") or {}).get("state") or "")
        if cur_state not in A2A_TERMINAL_STATES:
            now_iso = _utc_now_iso()
            rec["status"] = {"state": "canceled", "timestamp": now_iso, "message": "Task canceled by caller."}
            rec["updated_at"] = now_iso
            hist = list(rec.get("history") or [])
            hist.append({"state": "canceled", "timestamp": now_iso})
            rec["history"] = hist
            with self._tasks_guard:
                self._tasks[task_id] = rec
            self._save_tasks()
        return (200, _jsonrpc_result(req_id, self._make_task_view(rec)), str(rec.get("skill") or ""), "allow_task_cancel")


# ---------------------------------------------------------------------------
# Loopback ThreadingHTTPServer Wrapper
# ---------------------------------------------------------------------------


def _make_a2a_handler(a2a_server: A2aServer) -> type[http.server.BaseHTTPRequestHandler]:
    class _A2aHTTPHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _dispatch(self, method: str, body: bytes | None) -> None:
            hdrs = {k: v for k, v in self.headers.items()}
            peer_ip = str(self.client_address[0] if self.client_address else "")
            code, resp_headers, payload = a2a_server.handle_request(
                method,
                self.path,
                headers=hdrs,
                body=body,
                from_http_socket=True,
                client_ip=peer_ip,
            )
            encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            self.send_response(code)
            for k, v in resp_headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET", None)

        def do_POST(self) -> None:  # noqa: N802
            raw_len = self.headers.get("Content-Length") or "0"
            try:
                content_len = int(raw_len)
            except ValueError:
                self._dispatch("POST", b"{not-json")
                return
            if content_len < 0 or content_len > MAX_A2A_BODY_BYTES:
                encoded = (json.dumps(_jsonrpc_error(None, -32600, "Request body exceeds maximum size")) + "\n").encode("utf-8")
                self.send_response(413)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                return
            raw_body = self.rfile.read(content_len) if content_len else b""
            self._dispatch("POST", raw_body)

    return _A2aHTTPHandler


def create_http_server(a2a_server: A2aServer) -> http.server.ThreadingHTTPServer:
    """Create a ``ThreadingHTTPServer`` wrapping ``a2a_server`` (loopback-enforced)."""
    host = validate_a2a_bind_host(a2a_server.host, allow_non_loopback=a2a_server.allow_non_loopback)
    handler_cls = _make_a2a_handler(a2a_server)
    return http.server.ThreadingHTTPServer((host, a2a_server.port), handler_cls)


def serve_a2a(a2a_server: A2aServer) -> None:
    """Serve ``a2a_server`` until interrupted."""
    httpd = create_http_server(a2a_server)
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()


# ---------------------------------------------------------------------------
# CLI Registration & Handler (for framework/epic.py wiring)
# ---------------------------------------------------------------------------


def register_cli_subparsers(
    sub: argparse._SubParsersAction[Any],
    common: argparse.ArgumentParser | None = None,
) -> argparse.ArgumentParser:
    """Register ``cns a2a serve | token create|list|revoke | card`` subparsers."""
    parents = [common] if common is not None else []
    a2a_parser = sub.add_parser(
        "a2a",
        parents=parents,
        help="zero-dependency loopback-first A2A protocol bridge",
    )
    a2a_sub = a2a_parser.add_subparsers(dest="a2a_cmd")

    p_serve = a2a_sub.add_parser("serve", parents=parents, help="run the loopback A2A HTTP/JSON-RPC server")
    p_serve.add_argument("--repo", type=Path, default=None, help="repository root path")
    p_serve.add_argument("--profile", choices=VALID_A2A_PROFILES, default="readonly", help="server profile ceiling")
    p_serve.add_argument("--host", default=DEFAULT_A2A_HOST, help=f"bind address (default: {DEFAULT_A2A_HOST})")
    p_serve.add_argument("--port", type=int, default=DEFAULT_A2A_PORT, help=f"TCP port (default: {DEFAULT_A2A_PORT})")
    p_serve.add_argument("--allow-non-loopback", action="store_true", help="explicitly opt in to non-loopback bind host")
    p_serve.add_argument("--check-only", action="store_true", help="validate configuration without binding a socket")

    p_card = a2a_sub.add_parser("card", parents=parents, help="print public /.well-known/agent.json Agent Card")
    p_card.add_argument("--profile", choices=VALID_A2A_PROFILES, default="readonly", help="profile ceiling advertised")
    p_card.add_argument("--host", default=DEFAULT_A2A_HOST)
    p_card.add_argument("--port", type=int, default=DEFAULT_A2A_PORT)

    p_tok = a2a_sub.add_parser("token", parents=parents, help="manage 0o600 A2A bearer tokens")
    tok_sub = p_tok.add_subparsers(dest="a2a_token_cmd")

    p_tok_create = tok_sub.add_parser("create", parents=parents, help="create or rotate an A2A bearer token")
    p_tok_create.add_argument("--repo", type=Path, default=None)
    p_tok_create.add_argument("--label", default="default")
    p_tok_create.add_argument("--profile", choices=VALID_A2A_PROFILES, default="readonly")
    p_tok_create.add_argument("--scope", dest="scopes", action="append", default=None, help="allowed scope (repeatable; defaults to public)")
    p_tok_create.add_argument("--ttl-seconds", type=int, default=None)
    p_tok_create.add_argument("--rotate", action="store_true")

    p_tok_list = tok_sub.add_parser("list", parents=parents, help="list A2A bearer token metadata")
    p_tok_list.add_argument("--repo", type=Path, default=None)

    p_tok_revoke = tok_sub.add_parser("revoke", parents=parents, help="revoke an A2A bearer token by label")
    p_tok_revoke.add_argument("--repo", type=Path, default=None)
    p_tok_revoke.add_argument("--label", required=True)

    return a2a_parser


def cmd_a2a(args: argparse.Namespace, *, repo_root: Path | None = None) -> int:
    """CLI handler for ``cns a2a serve | card | token create|list|revoke``."""
    eff_root = Path(getattr(args, "repo", None) or repo_root or Path.cwd())
    subcmd = str(getattr(args, "a2a_cmd", "") or "").strip()

    if subcmd == "card":
        host = str(getattr(args, "host", DEFAULT_A2A_HOST))
        port = int(getattr(args, "port", DEFAULT_A2A_PORT))
        host_fmt = f"[{host}]" if ":" in host and not host.startswith("[") else host
        card = build_agent_card(
            base_url=f"http://{host_fmt}:{port}",
            profile=str(getattr(args, "profile", "readonly")),
        )
        print(json.dumps(card, indent=2))
        return 0

    if subcmd == "serve":
        srv = A2aServer(
            eff_root,
            host=str(getattr(args, "host", DEFAULT_A2A_HOST)),
            port=int(getattr(args, "port", DEFAULT_A2A_PORT)),
            profile=str(getattr(args, "profile", "readonly")),
            allow_non_loopback=bool(getattr(args, "allow_non_loopback", False)),
        )
        if bool(getattr(args, "check_only", False)):
            print(
                json.dumps(
                    {
                        "ok": True,
                        "host": srv.host,
                        "port": srv.port,
                        "profile": srv.profile,
                        "base_url": srv.base_url,
                    },
                    indent=2,
                )
            )
            return 0
        serve_a2a(srv)
        return 0

    if subcmd == "token":
        tcmd = str(getattr(args, "a2a_token_cmd", "") or "").strip()
        if tcmd == "create":
            scopes = getattr(args, "scopes", None)
            res = create_a2a_token(
                eff_root,
                label=str(getattr(args, "label", "default")),
                profile=str(getattr(args, "profile", "readonly")),
                allowed_scopes=scopes,
                ttl_seconds=getattr(args, "ttl_seconds", None),
                rotate=bool(getattr(args, "rotate", False)),
            )
            print(json.dumps(res, indent=2))
            return 0
        if tcmd == "list":
            print(json.dumps(list_a2a_tokens(eff_root), indent=2))
            return 0
        if tcmd == "revoke":
            res = revoke_a2a_token(eff_root, label=str(getattr(args, "label", "")))
            print(json.dumps(res, indent=2))
            return 0 if res.get("ok") else 1
        print(json.dumps({"ok": False, "error": f"Unknown a2a token subcommand: {tcmd!r}"}))
        return 2

    print(json.dumps({"ok": False, "error": f"Unknown a2a subcommand: {subcmd!r}"}))
    return 2


__all__ = [
    "A2A_AUDIT_FILENAME",
    "A2A_AUDIT_REL_PATH",
    "A2A_GATE_DECISIONS",
    "A2A_PROTOCOL_VERSION",
    "A2A_SKILL_SPECS",
    "A2A_TASKS_FILENAME",
    "A2A_TASKS_REL_PATH",
    "A2A_TERMINAL_STATES",
    "A2A_TOKENS_FILENAME",
    "A2A_TOKENS_REL_PATH",
    "A2A_TOKEN_PREFIX",
    "ALLOWED_A2A_JSONRPC_METHODS",
    "CLOUD_WORKER_DEFAULT_TTL_SECONDS",
    "CLOUD_WORKER_MAX_TTL_SECONDS",
    "CLOUD_WORKER_MIN_TTL_SECONDS",
    "CLOUD_WORKER_RATE_LIMIT_PER_MIN",
    "DEFAULT_A2A_HOST",
    "DEFAULT_A2A_PORT",
    "DEFAULT_RATE_LIMIT_PER_MIN",
    "LOOPBACK_BIND_HOSTS",
    "MAX_A2A_AUDIT_ENTRIES",
    "MAX_A2A_BODY_BYTES",
    "MAX_A2A_TASKS",
    "VALID_A2A_PROFILES",
    "VALID_A2A_SKILL_TIERS",
    "A2aBindError",
    "A2aError",
    "A2aRateLimiter",
    "A2aServer",
    "A2aTokenError",
    "build_agent_card",
    "cmd_a2a",
    "create_a2a_token",
    "create_http_server",
    "evaluate_a2a_profile_gate",
    "is_loopback_bind_host",
    "list_a2a_tokens",
    "profile_leq",
    "register_cli_subparsers",
    "revoke_a2a_token",
    "serve_a2a",
    "skill_tier_allowed",
    "validate_a2a_bind_host",
    "verify_a2a_bearer",
]
