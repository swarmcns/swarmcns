"""Pure-stdlib DMZ Inbound Webhook SPI Primitives for SwarmCNS (SPI v1.3).

Strictly separate from loopback ``cns_mcp_http.py`` and outbound ``cns_webhooks.py``.
Contains ZERO network imports (no ``urllib``, ``http``, ``socket``, ``ssl``,
``requests``, ``httpx``, or ``aiohttp``) and ZERO raw filesystem deletions.

Core guarantees:
  1. Constant-time HMAC-SHA256 verification (``hmac.compare_digest``) bound to a
     timestamp skew/replay window, bounded body size cap, and event-ID replay
     deduplication (in-memory thread-safe TTL cache + optional ``StoreRegistry``
     append-only ledger persistence).
  2. Mandatory ``<untrusted_external source="..." event_id="...">...</untrusted_external>``
     fencing on all external payload text (escaping closing tags, BiDi overrides,
     invisible Unicode tag chars, ANSI/OSC escapes, and C0/C1 control chars).
  3. Pure finite deterministic 64-state security gate
     (:func:`evaluate_inbound_webhook_gate`) matching
     ``formal/lean/CnsFormal/InboundWebhookGateMatrix.lean``.
  4. Batched CAS card-transition dispatcher (:class:`InboundWebhookDispatcher`)
     applying verified deterministic transitions under a single ``epic_lock`` per
     epic batch using ``StoreRegistry.write_cas`` without consuming
     ``cns_reflex``'s 5/min LLM wake bucket.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence, runtime_checkable

DEFAULT_MAX_BODY_BYTES: int = 262_144  # 256 KiB
HARD_MAX_BODY_BYTES: int = 1_048_576  # 1 MiB ceiling
DEFAULT_MAX_TIMESTAMP_SKEW_SECONDS: int = 300  # 5 minutes
DEFAULT_REPLAY_TTL_SECONDS: int = 86_400  # 24 hours
DEFAULT_MAX_REPLAY_ENTRIES: int = 10_000
DEFAULT_MAX_FENCED_CHARS: int = 8_192
DEFAULT_SIGNATURE_HEADER: str = "X-CNS-Signature-256"
DEFAULT_TIMESTAMP_HEADER: str = "X-CNS-Timestamp"
DEFAULT_EVENT_ID_HEADER: str = "X-CNS-Event-Id"
DEFAULT_REPLAY_LEDGER_REL_PATH: str = ".cns-board/inbound_replay_ledger.jsonl"

# Mirrors epic.STATUSES exactly — zero new card status enums introduced.
VALID_CARD_STATUSES: tuple[str, ...] = (
    "todo",
    "in_progress",
    "blocked",
    "done",
    "deferred",
    "dropped",
    "moved",
)
VALID_CARD_STATUS_SET: frozenset[str] = frozenset(VALID_CARD_STATUSES)
TERMINAL_CARD_STATUSES: frozenset[str] = frozenset({"done", "dropped", "moved"})

# Default fail-closed deterministic inbound transition matrix.
# Terminal cards (done, dropped, moved) can never be reopened by an inbound webhook.
DEFAULT_ALLOWED_INBOUND_TRANSITIONS: dict[str, frozenset[str]] = {
    "todo": frozenset({"todo", "in_progress", "blocked", "deferred", "done", "dropped"}),
    "in_progress": frozenset({"in_progress", "todo", "blocked", "deferred", "done", "dropped"}),
    "blocked": frozenset({"blocked", "todo", "in_progress", "deferred", "done", "dropped"}),
    "deferred": frozenset({"deferred", "todo", "blocked", "dropped"}),
    "done": frozenset(),
    "dropped": frozenset(),
    "moved": frozenset(),
}

INBOUND_WEBHOOK_GATE_VERDICTS: tuple[str, ...] = (
    "deny_board_paused",
    "deny_oversized_body",
    "deny_invalid_signature",
    "deny_replay_event",
    "deny_untrusted_handler",
    "deny_invalid_transition",
    "allow_dispatch",
)

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,127}$")
_SAFE_SOURCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_SAFE_TAG_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}\Z")
_SAFE_EXT_EVENT_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,127}\Z")

# Local fallback sanitization regexes (always enforced alongside cns_security if available).
_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_DCS_PM_APC_RE = re.compile(r"\x1b[PX^_][^\x1b]*(?:\x1b\\)")
_C1_CSI_RE = re.compile(r"\x9b[0-?]*[ -/]*[@-~]")
_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_OTHER_ESC_RE = re.compile(r"\x1b[@-Z\\-_]")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_BIDI_AND_TAG_CHARS_RE = re.compile(
    r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]"
)
_UNTRUSTED_CLOSE_FLEX_RE = re.compile(r"<\s*/\s*(untrusted_[A-Za-z0-9_-]*)", re.IGNORECASE)
_UNTRUSTED_OPEN_FLEX_RE = re.compile(r"<\s*(untrusted_external)\b", re.IGNORECASE)
_FRONTMATTER_STATUS_LINE_RE = re.compile(r"(?m)^(\s*status\s*:\s*)([^\r\n#]+)(.*)$")
_FRONTMATTER_UPDATED_LINE_RE = re.compile(r"(?m)^(\s*updated\s*:\s*)([^\r\n#]+)(.*)$")


def _import_cns_security() -> Any | None:
    try:
        import cns_security  # type: ignore[import-not-found]

        return cns_security
    except ImportError:
        try:
            from . import cns_security  # type: ignore[no-redef]

            return cns_security
        except ImportError:
            return None


def _import_cns_storage() -> Any:
    try:
        import cns_storage  # type: ignore[import-not-found]

        return cns_storage
    except ImportError:
        from . import cns_storage  # type: ignore[no-redef]

        return cns_storage


def _import_cns_extensions() -> Any:
    try:
        import cns_extensions  # type: ignore[import-not-found]

        return cns_extensions
    except ImportError:
        from . import cns_extensions  # type: ignore[no-redef]

        return cns_extensions


def _import_epic_mod() -> Any:
    try:
        import epic  # type: ignore[import-not-found]

        return epic
    except ImportError:
        from . import epic  # type: ignore[no-redef]

        return epic


def _import_cns_reflex() -> Any | None:
    try:
        import cns_reflex  # type: ignore[import-not-found]

        return cns_reflex
    except ImportError:
        try:
            from . import cns_reflex  # type: ignore[no-redef]

            return cns_reflex
        except ImportError:
            return None


def _utc_iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_date(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.strftime("%Y-%m-%d")


def _effective_body_cap(max_body_bytes: int | None) -> int:
    if max_body_bytes is None:
        return DEFAULT_MAX_BODY_BYTES
    if isinstance(max_body_bytes, bool) or not isinstance(max_body_bytes, int) or max_body_bytes <= 0:
        return 0
    return min(max_body_bytes, HARD_MAX_BODY_BYTES)


INBOUND_WEBHOOK_GATE_DECISIONS: tuple[str, ...] = (
    "deny_board_paused",
    "deny_oversized_body",
    "deny_invalid_signature",
    "deny_replay_event",
    "deny_untrusted_handler",
    "deny_invalid_transition",
    "allow_dispatch",
)


def evaluate_inbound_webhook_gate(
    board_paused: bool,
    body_within_cap: bool,
    signature_and_window_ok: bool,
    event_is_fresh: bool,
    handler_trusted: bool,
    target_transition_valid: bool,
) -> str:
    """Pure 64-state (2^6) finite decision gate for DMZ inbound webhook dispatch.

    Designed for direct export to ``formal/lean/CnsFormal/InboundWebhookGateMatrix.lean``.

    Exact positional boolean inputs (all ``bool``):
      1. ``board_paused``: True iff the board is paused or kill-switch is active.
      2. ``body_within_cap``: True iff raw request body byte length is within the bounded cap.
      3. ``signature_and_window_ok``: True iff HMAC-SHA256 verified in constant time within skew window.
      4. ``event_is_fresh``: True iff ``(source, event_id)`` has not been seen inside the replay TTL.
      5. ``handler_trusted``: True iff a registered, trust-verified handler matched ``handler_id``.
      6. ``target_transition_valid``: True iff every planned target/card transition is valid and allowed.

    Fail-closed precedence (strictly monotonic):
      1. ``deny_board_paused``
      2. ``deny_oversized_body``
      3. ``deny_invalid_signature``
      4. ``deny_replay_event``
      5. ``deny_untrusted_handler``
      6. ``deny_invalid_transition``
      7. ``allow_dispatch``
    """
    if bool(board_paused):
        return "deny_board_paused"
    if not bool(body_within_cap):
        return "deny_oversized_body"
    if not bool(signature_and_window_ok):
        return "deny_invalid_signature"
    if not bool(event_is_fresh):
        return "deny_replay_event"
    if not bool(handler_trusted):
        return "deny_untrusted_handler"
    if not bool(target_transition_valid):
        return "deny_invalid_transition"
    return "allow_dispatch"


def is_inbound_webhook_allowed(verdict: str) -> bool:
    """Return True iff ``verdict`` is ``"allow_dispatch"``."""
    return verdict == "allow_dispatch"


def sanitize_inbound_payload_text(text: str | None, *, max_chars: int = DEFAULT_MAX_FENCED_CHARS) -> str:
    """Strip ANSI/control/BiDi/tag chars and escape ``untrusted_*`` closing/nested tags."""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return ""

    sec = _import_cns_security()
    if sec is not None and callable(getattr(sec, "sanitize_untrusted_text", None)):
        s = sec.sanitize_untrusted_text(s)

    # Always apply strict local passes (handles optional fallback and flex tag breakouts).
    s = _OSC_RE.sub("", s)
    s = _DCS_PM_APC_RE.sub("", s)
    s = _C1_CSI_RE.sub("", s)
    s = _CSI_RE.sub("", s)
    s = _OTHER_ESC_RE.sub("", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = _CONTROL_CHARS_RE.sub("", s)
    s = _BIDI_AND_TAG_CHARS_RE.sub("", s)
    s = _UNTRUSTED_CLOSE_FLEX_RE.sub(r"<\/\1", s)
    s = _UNTRUSTED_OPEN_FLEX_RE.sub(r"&lt;\1", s)

    cap = max(0, int(max_chars))
    if cap and len(s) > cap:
        s = s[:cap]
    return s


def _sanitize_fence_attr(value: str | None, *, default: str, max_len: int = 128) -> str:
    raw = sanitize_inbound_payload_text(value or "", max_chars=max_len)
    raw = raw.replace('"', "").replace("'", "").replace("<", "").replace(">", "").replace("\\", "")
    raw = " ".join(raw.split())
    cleaned = re.sub(r"[^A-Za-z0-9._:@/-]", "_", raw).strip("_")
    return (cleaned or default)[:max_len]


def fence_untrusted_external(
    text: str | None,
    *,
    source: str,
    event_id: str,
    max_chars: int = DEFAULT_MAX_FENCED_CHARS,
) -> str:
    """Wrap external payload text in mandatory ``<untrusted_external>`` XML fencing.

    Never bypasses fencing — even for empty text or verified HMAC requests.
    """
    safe_source = _sanitize_fence_attr(source, default="external", max_len=64)
    safe_event_id = _sanitize_fence_attr(event_id, default="unknown", max_len=128)
    sanitized = sanitize_inbound_payload_text(text, max_chars=max_chars)
    return (
        f'<untrusted_external source="{safe_source}" event_id="{safe_event_id}">\n'
        f"{sanitized}\n"
        f"</untrusted_external>"
    )


def validate_event_id(event_id: str | None) -> tuple[bool, str]:
    """Validate an inbound event identifier (non-empty, <=128 chars, safe token chars)."""
    if not isinstance(event_id, str):
        return (False, "event_id must be a string")
    if event_id != event_id.strip():
        return (False, "event_id must not have leading or trailing whitespace")
    if not event_id:
        return (False, "event_id must be non-empty")
    if ".." in event_id:
        return (False, "event_id must not contain '..'")
    if not _SAFE_TOKEN_RE.match(event_id):
        return (False, "event_id contains disallowed characters or exceeds 128 chars")
    return (True, "")


def _validate_safe_rel_id(value: str | None, *, label: str) -> tuple[bool, str]:
    if not isinstance(value, str) or not value or ".." in value or "/" in value or "\\" in value:
        return (False, f"invalid {label}")
    if not _SAFE_ID_RE.match(value):
        return (False, f"invalid {label} syntax")
    return (True, "")


def _parse_signature_digest(signature: str | None) -> tuple[bool, str]:
    if not isinstance(signature, str):
        return (False, "")
    raw = signature.strip()
    if raw.lower().startswith("sha256="):
        digest = raw[7:].strip().lower()
    else:
        digest = raw.lower()
    if not _HEX64_RE.match(digest):
        return (False, "")
    return (True, digest)


def _parse_unix_timestamp(timestamp: int | str | None) -> tuple[bool, int]:
    if timestamp is None or isinstance(timestamp, bool):
        return (False, 0)
    if isinstance(timestamp, int):
        ts = timestamp
    elif isinstance(timestamp, str):
        stripped = timestamp.strip()
        if not stripped or not re.match(r"^\d{1,16}$", stripped):
            return (False, 0)
        ts = int(stripped)
    else:
        return (False, 0)
    if ts <= 0:
        return (False, 0)
    return (True, ts)


def compute_inbound_hmac_sha256(
    secret: bytes | str,
    body: bytes,
    *,
    timestamp: int | str | None = None,
) -> str:
    """Compute ``sha256=<hex>`` HMAC-SHA256 signature over ``body`` (bound to ``timestamp`` if given)."""
    key = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    if not key:
        raise ValueError("signing secret must be non-empty")
    if not isinstance(body, (bytes, bytearray)):
        raise TypeError("body must be bytes")
    if timestamp is not None:
        ok_ts, ts_int = _parse_unix_timestamp(timestamp)
        if not ok_ts:
            raise ValueError(f"invalid Unix timestamp: {timestamp!r}")
        signed_payload = f"{ts_int}.".encode("ascii") + bytes(body)
    else:
        signed_payload = bytes(body)
    digest = hmac.new(key, signed_payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_hmac_sha256_signature(
    secret: bytes | str | None,
    body: bytes,
    signature: str | None,
    *,
    timestamp: int | str | None = None,
    now_ts: float | None = None,
    max_skew_seconds: int = DEFAULT_MAX_TIMESTAMP_SKEW_SECONDS,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
    require_timestamp: bool = True,
) -> tuple[bool, str]:
    """Verify body cap, timestamp replay window, and constant-time HMAC-SHA256 signature."""
    if not isinstance(body, (bytes, bytearray)):
        return (False, "body_must_be_bytes")
    cap = _effective_body_cap(max_body_bytes)
    if cap <= 0:
        return (False, "invalid_body_cap")
    if len(body) > cap:
        return (False, "body_exceeds_max_bytes")

    if secret is None:
        return (False, "missing_secret")
    key = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    if not key:
        return (False, "empty_secret")

    ok_sig, provided_hex = _parse_signature_digest(signature)
    if not ok_sig:
        return (False, "malformed_signature")

    if isinstance(max_skew_seconds, bool) or not isinstance(max_skew_seconds, int) or max_skew_seconds < 0:
        return (False, "invalid_skew_window")

    ts_int: int | None = None
    if timestamp is not None or require_timestamp:
        ok_ts, parsed_ts = _parse_unix_timestamp(timestamp)
        if not ok_ts:
            return (False, "invalid_or_missing_timestamp")
        ref_now = float(time.time() if now_ts is None else now_ts)
        if abs(ref_now - float(parsed_ts)) > float(max_skew_seconds):
            return (False, "timestamp_outside_skew_window")
        ts_int = parsed_ts

    expected = compute_inbound_hmac_sha256(key, bytes(body), timestamp=ts_int)
    _, expected_hex = _parse_signature_digest(expected)
    if not hmac.compare_digest(expected_hex, provided_hex):
        return (False, "signature_mismatch")
    return (True, "ok")


class ReplayDedupStore:
    """Thread-safe bounded TTL replay deduplication ledger with optional Storage SPI persistence."""

    def __init__(
        self,
        *,
        ttl_seconds: int = DEFAULT_REPLAY_TTL_SECONDS,
        max_entries: int = DEFAULT_MAX_REPLAY_ENTRIES,
        repo_root: Path | str | None = None,
        store: Any = None,
        ledger_rel_path: str = DEFAULT_REPLAY_LEDGER_REL_PATH,
    ) -> None:
        if isinstance(ttl_seconds, bool) or ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be a positive integer")
        if isinstance(max_entries, bool) or max_entries <= 0:
            raise ValueError("max_entries must be a positive integer")
        self._ttl_seconds = int(ttl_seconds)
        self._max_entries = int(max_entries)
        self._repo_root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
        self._store = store
        self._ledger_rel_path = str(ledger_rel_path or DEFAULT_REPLAY_LEDGER_REL_PATH).lstrip("/")
        self._lock = threading.RLock()
        self._seen: dict[str, float] = {}
        self._loaded_from_store = False

    def _make_key(self, source: str, event_id: str) -> str:
        safe_source = _sanitize_fence_attr(source, default="external", max_len=64)
        return f"{safe_source}:{event_id}"

    def _prune_locked(self, now_ts: float) -> None:
        cutoff = now_ts - float(self._ttl_seconds)
        expired = [k for k, recorded_at in self._seen.items() if recorded_at <= cutoff]
        for k in expired:
            del self._seen[k]
        if len(self._seen) > self._max_entries:
            overflow = len(self._seen) - self._max_entries
            oldest_keys = sorted(self._seen.items(), key=lambda kv: kv[1])[:overflow]
            for k, _ in oldest_keys:
                del self._seen[k]

    def _resolve_store_and_ref(self) -> tuple[Any, Any, Any] | None:
        if self._store is None and self._repo_root is None:
            return None
        cs = _import_cns_storage()
        if self._store is not None:
            provider = self._store
            caps = provider.capabilities()
            mount_id = str(getattr(provider, "mount_id", None) or cs.DEFAULT_MOUNT)
            ref = cs.ObjRef(backend=caps.backend_id, mount=mount_id, logical_key=self._ledger_rel_path)
            return (cs, provider, ref)
        reg = cs.StoreRegistry.for_repo(self._repo_root)
        ref = reg.to_ref(self._repo_root / self._ledger_rel_path, repo_root=self._repo_root, for_write=True)
        return (cs, reg.get_provider(ref.mount), ref)

    def load_from_storage(self, *, now_ts: float | None = None) -> int:
        """Load unexpired replay keys from the Storage SPI append-only JSONL ledger."""
        resolved = self._resolve_store_and_ref()
        if resolved is None:
            return 0
        cs, provider, ref = resolved
        ref_now = float(time.time() if now_ts is None else now_ts)
        viewer = cs.ViewerContext.local_cli()
        try:
            res = provider.read(ref, viewer=viewer)
        except cs.ArtifactNotFoundError:
            with self._lock:
                self._loaded_from_store = True
            return 0
        if res is None:
            with self._lock:
                self._loaded_from_store = True
            return 0
        if getattr(res, "read_state", None) != "readable":
            raise RuntimeError(f"Inbound replay ledger is not readable (state={getattr(res, 'read_state', None)!r})")
        loaded = 0
        with self._lock:
            self._prune_locked(ref_now)
            for raw_line in res.as_text().splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if not isinstance(rec, Mapping):
                    continue
                key = str(rec.get("key") or "").strip()
                ts_val = rec.get("recorded_at")
                if not key or isinstance(ts_val, bool) or not isinstance(ts_val, (int, float)):
                    continue
                if float(ts_val) > ref_now - float(self._ttl_seconds):
                    prev = self._seen.get(key)
                    if prev is None or float(ts_val) > prev:
                        self._seen[key] = float(ts_val)
                        loaded += 1
            self._prune_locked(ref_now)
            self._loaded_from_store = True
        return loaded

    def _ensure_loaded_locked(self, now_ts: float) -> None:
        if not self._loaded_from_store and (self._store is not None or self._repo_root is not None):
            self.load_from_storage(now_ts=now_ts)

    def _persist_key(self, key: str, source: str, event_id: str, recorded_at: float) -> None:
        resolved = self._resolve_store_and_ref()
        if resolved is None:
            return
        cs, provider, ref = resolved
        entry = {
            "key": key,
            "source": _sanitize_fence_attr(source, default="external", max_len=64),
            "event_id": event_id,
            "recorded_at": float(recorded_at),
            "recorded_at_utc": _utc_iso(recorded_at),
        }
        provider.append_record(
            ref,
            entry,
            idempotency_key=f"inbound_replay:{key}:{int(recorded_at)}",
            scope_id=cs.SCOPE_LOCAL_PRIVATE,
        )

    def is_fresh(self, source: str, event_id: str, *, now_ts: float | None = None) -> bool:
        """Return True iff ``(source, event_id)`` is valid and unseen within the replay TTL."""
        ok_id, _ = validate_event_id(event_id)
        if not ok_id:
            return False
        ref_now = float(time.time() if now_ts is None else now_ts)
        key = self._make_key(source, event_id)
        with self._lock:
            self._ensure_loaded_locked(ref_now)
            self._prune_locked(ref_now)
            return key not in self._seen

    def record(self, source: str, event_id: str, *, now_ts: float | None = None) -> bool:
        """Atomically record ``(source, event_id)``. Returns True if newly recorded, False if replay/invalid."""
        ok_id, _ = validate_event_id(event_id)
        if not ok_id:
            return False
        ref_now = float(time.time() if now_ts is None else now_ts)
        key = self._make_key(source, event_id)
        with self._lock:
            self._ensure_loaded_locked(ref_now)
            self._prune_locked(ref_now)
            if key in self._seen:
                return False
            self._persist_key(key, source, event_id, ref_now)
            self._seen[key] = ref_now
            self._prune_locked(ref_now)
            return True

    def check_and_record(self, source: str, event_id: str, *, now_ts: float | None = None) -> bool:
        """Alias for atomic check-and-insert :meth:`record`."""
        return self.record(source, event_id, now_ts=now_ts)

    def __len__(self) -> int:
        with self._lock:
            return len(self._seen)


@dataclass(frozen=True)
class InboundWebhookRequest:
    """Normalized incoming webhook envelope handed to a verified handler."""

    handler_id: str
    source: str
    event_id: str
    raw_body: bytes
    signature: str
    timestamp: int | str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    received_at: float | None = None


@dataclass(frozen=True)
class PlannedCardTransition:
    """Declarative deterministic card state transition returned by an inbound handler."""

    epic_id: str
    card_id: str
    new_status: str
    note: str = ""
    expected_status: str | None = None
    external_event: str | None = None
    add_tags: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class InboundWebhookResult:
    """Structured fail-closed outcome of dispatching one inbound webhook request."""

    ok: bool
    verdict: str
    reason: str
    handler_id: str
    source: str
    event_id: str
    fenced_summary: str = ""
    applied: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    consumed_llm_wake_budget: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "verdict": self.verdict,
            "reason": self.reason,
            "handler_id": self.handler_id,
            "source": self.source,
            "event_id": self.event_id,
            "fenced_summary": self.fenced_summary,
            "applied": list(self.applied),
            "skipped": list(self.skipped),
            "errors": list(self.errors),
            "consumed_llm_wake_budget": self.consumed_llm_wake_budget,
        }


@runtime_checkable
class InboundWebhookHandler(Protocol):
    """Domain-neutral SPI contract for DMZ inbound webhook handlers (SPI v1.3)."""

    handler_id: str
    source: str

    def plan_transitions(
        self,
        request: InboundWebhookRequest,
        payload: Mapping[str, Any],
        *,
        fenced_body: str,
    ) -> Sequence[PlannedCardTransition]:
        ...


def _normalize_transition_matrix(
    raw: Mapping[str, Any] | None,
) -> dict[str, frozenset[str]]:
    if raw is None:
        return dict(DEFAULT_ALLOWED_INBOUND_TRANSITIONS)
    matrix: dict[str, frozenset[str]] = {}
    for src_st, dst_vals in raw.items():
        s = str(src_st)
        allowed = DEFAULT_ALLOWED_INBOUND_TRANSITIONS.get(s, frozenset())
        # Monotonic tightening: handlers may only narrow, never reopen terminal statuses.
        requested = frozenset(str(d) for d in dst_vals if str(d) in VALID_CARD_STATUS_SET)
        matrix[s] = allowed & requested
    for st in VALID_CARD_STATUSES:
        matrix.setdefault(st, frozenset())
    return matrix


def _validate_transition_plan_item(item: PlannedCardTransition) -> tuple[bool, str]:
    ok_epic, err_epic = _validate_safe_rel_id(item.epic_id, label="epic_id")
    if not ok_epic:
        return (False, err_epic)
    ok_card, err_card = _validate_safe_rel_id(item.card_id, label="card_id")
    if not ok_card:
        return (False, err_card)
    if item.new_status not in VALID_CARD_STATUS_SET:
        return (False, f"invalid target status {item.new_status!r}")
    if item.expected_status is not None and item.expected_status not in VALID_CARD_STATUS_SET:
        return (False, f"invalid expected_status {item.expected_status!r}")
    if item.external_event is not None:
        if (
            not isinstance(item.external_event, str)
            or not _SAFE_EXT_EVENT_RE.match(item.external_event)
            or ".." in item.external_event
            or "//" in item.external_event
            or "\\" in item.external_event
        ):
            return (False, f"invalid external_event token {item.external_event!r}")
    for tag in item.add_tags:
        if not isinstance(tag, str) or not _SAFE_TAG_RE.match(tag):
            return (False, f"invalid tag {tag!r}")
    return (True, "")


def _is_transition_allowed(
    current_status: str,
    target_status: str,
    matrix: Mapping[str, frozenset[str]],
) -> bool:
    if current_status not in VALID_CARD_STATUS_SET or target_status not in VALID_CARD_STATUS_SET:
        return False
    if current_status in TERMINAL_CARD_STATUSES:
        return False
    allowed = matrix.get(current_status, frozenset())
    return target_status in allowed


def _split_card_frontmatter_and_body(text: str) -> tuple[str, str, str] | None:
    """Return ``(frontmatter_text, body_text, newline)`` or ``None`` if frontmatter missing."""
    nl = "\r\n" if "\r\n" in text else "\n"
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return None
    end_idx = normalized.find("\n---", 4)
    if end_idx == -1:
        return None
    after_delim = end_idx + 4
    if after_delim < len(normalized) and normalized[after_delim] == "\n":
        body_start = after_delim + 1
    elif after_delim == len(normalized):
        body_start = after_delim
    else:
        return None
    fm_text = normalized[4:end_idx]
    body_text = normalized[body_start:]
    return (fm_text, body_text, nl)


def _extract_card_status(fm_text: str) -> str | None:
    m = _FRONTMATTER_STATUS_LINE_RE.search(fm_text)
    if not m:
        return None
    val = m.group(2).strip().strip('"').strip("'").lower()
    return val if val in VALID_CARD_STATUS_SET else None


def _update_card_document_for_inbound(
    text: str,
    *,
    new_status: str,
    updated_date: str,
    history_line: str,
    add_tags: tuple[str, ...] = (),
) -> tuple[bool, str, str]:
    """Update frontmatter status/updated/tags and append a fenced history entry."""
    parts = _split_card_frontmatter_and_body(text)
    if parts is None:
        return (False, "", "missing_frontmatter")
    fm_text, body_text, _nl = parts

    if _FRONTMATTER_STATUS_LINE_RE.search(fm_text):
        fm_text = _FRONTMATTER_STATUS_LINE_RE.sub(
            lambda m: f"{m.group(1)}{new_status}{m.group(3)}",
            fm_text,
            count=1,
        )
    else:
        fm_text = fm_text.rstrip("\n") + f"\nstatus: {new_status}"

    if _FRONTMATTER_UPDATED_LINE_RE.search(fm_text):
        fm_text = _FRONTMATTER_UPDATED_LINE_RE.sub(
            lambda m: f'{m.group(1)}"{updated_date}"{m.group(3)}',
            fm_text,
            count=1,
        )
    else:
        fm_text = fm_text.rstrip("\n") + f'\nupdated: "{updated_date}"'

    if new_status in TERMINAL_CARD_STATUSES:
        # Strip wake_on / hold blocks and clear active agent claim so closed cards pass validate --strict.
        cleaned_lines: list[str] = []
        skip_indent: int | None = None
        for ln in fm_text.splitlines():
            if skip_indent is not None:
                if ln.strip() == "" or (len(ln) - len(ln.lstrip(" ")) > skip_indent):
                    continue
                skip_indent = None
            m_blk = re.match(r"^(\s*)(wake_on|hold)\s*:", ln)
            if m_blk:
                skip_indent = len(m_blk.group(1))
                continue
            if re.match(r"^\s*agent\s*:", ln):
                cleaned_lines.append(re.sub(r"^(\s*agent\s*:\s*).*$", r"\1null", ln))
                continue
            cleaned_lines.append(ln)
        fm_text = "\n".join(cleaned_lines)

    if add_tags:
        tag_list_match = re.search(r"(?m)^(\s*tags\s*:\s*\[)([^\]]*)(\].*)$", fm_text)
        if tag_list_match:
            existing = [
                t.strip().strip('"').strip("'")
                for t in tag_list_match.group(2).split(",")
                if t.strip()
            ]
            for t in add_tags:
                if t not in existing:
                    existing.append(t)
            rendered = ", ".join(json.dumps(t) for t in existing)
            fm_text = (
                fm_text[: tag_list_match.start()]
                + f"{tag_list_match.group(1)}{rendered}{tag_list_match.group(3)}"
                + fm_text[tag_list_match.end() :]
            )
        else:
            fm_lines = fm_text.splitlines()
            replaced_tags = False
            out_lines: list[str] = []
            i = 0
            while i < len(fm_lines):
                ln = fm_lines[i]
                m_th = re.match(r"^(\s*)tags\s*:\s*(.*)$", ln)
                if m_th and not replaced_tags:
                    indent_str = m_th.group(1)
                    rest_val = m_th.group(2).strip()
                    existing_blk: list[str] = []
                    if rest_val and rest_val.lower() not in ("null", "~", "[]"):
                        existing_blk.append(rest_val.strip('"').strip("'"))
                    j = i + 1
                    while j < len(fm_lines):
                        nxt = fm_lines[j]
                        m_item = re.match(r"^\s*-\s+(.+?)\s*$", nxt)
                        if m_item and (len(nxt) - len(nxt.lstrip(" ")) >= len(indent_str)):
                            val_it = m_item.group(1).strip().strip('"').strip("'")
                            if val_it:
                                existing_blk.append(val_it)
                            j += 1
                        else:
                            break
                    for t in add_tags:
                        if t not in existing_blk:
                            existing_blk.append(t)
                    rendered = ", ".join(json.dumps(t) for t in existing_blk)
                    out_lines.append(f"{indent_str}tags: [{rendered}]")
                    replaced_tags = True
                    i = j
                    continue
                out_lines.append(ln)
                i += 1
            if replaced_tags:
                fm_text = "\n".join(out_lines)
            else:
                rendered = ", ".join(json.dumps(t) for t in dict.fromkeys(add_tags))
                fm_text = fm_text.rstrip("\n") + f"\ntags: [{rendered}]"

    # Append fenced history entry inside ## History if present, else create section.
    hist_marker = "## History"
    idx = body_text.find(hist_marker)
    if idx != -1:
        next_sec = re.search(r"\n##\s+", body_text[idx + len(hist_marker) :])
        if next_sec:
            insert_at = idx + len(hist_marker) + next_sec.start()
            prefix = body_text[:insert_at].rstrip("\n")
            suffix = body_text[insert_at:]
            new_body = f"{prefix}\n{history_line}\n{suffix}"
        else:
            new_body = body_text.rstrip("\n") + f"\n{history_line}\n"
    else:
        sep = "\n\n" if body_text.strip() else ""
        new_body = f"{body_text.rstrip()}{sep}## History\n\n{history_line}\n"

    return (True, f"---\n{fm_text}\n---\n{new_body}", "")


def _invoke_handler_plan(
    handler_obj: Any,
    request: InboundWebhookRequest,
    payload: Mapping[str, Any],
    *,
    fenced_body: str,
) -> list[PlannedCardTransition]:
    plan_fn = getattr(handler_obj, "plan_transitions", None)
    if callable(plan_fn):
        raw = plan_fn(request, payload, fenced_body=fenced_body)
    elif callable(getattr(handler_obj, "handle", None)):
        raw = handler_obj.handle(request, payload, fenced_body=fenced_body)
    elif callable(handler_obj):
        raw = handler_obj(request, payload, fenced_body=fenced_body)
    else:
        raise TypeError("Handler does not expose plan_transitions(), handle(), or __call__()")

    if raw is None:
        return []
    result: list[PlannedCardTransition] = []
    for entry in raw:
        if isinstance(entry, PlannedCardTransition):
            result.append(entry)
        elif isinstance(entry, Mapping):
            raw_tags = entry.get("add_tags") or ()
            tags = tuple(str(t) for t in raw_tags) if not isinstance(raw_tags, (str, bytes)) else (str(raw_tags),)
            result.append(
                PlannedCardTransition(
                    epic_id=str(entry.get("epic_id") or "").strip(),
                    card_id=str(entry.get("card_id") or "").strip(),
                    new_status=str(entry.get("new_status") or "").strip().lower(),
                    note=str(entry.get("note") or ""),
                    expected_status=(
                        str(entry["expected_status"]).strip().lower()
                        if entry.get("expected_status") is not None
                        else None
                    ),
                    external_event=(
                        str(entry["external_event"]).strip()
                        if entry.get("external_event") is not None
                        else None
                    ),
                    add_tags=tags,
                    metadata=dict(entry.get("metadata") or {}),
                )
            )
        else:
            raise TypeError(f"Unsupported transition entry type: {type(entry).__name__}")
    return result


class InboundWebhookDispatcher:
    """Fail-closed batched CAS dispatcher for DMZ inbound webhook SPI handlers.

    Applies all planned transitions for a given epic inside a single ``epic_lock``
    acquisition using ``StoreRegistry.write_cas`` without touching ``cns_reflex``'s
    5/min LLM wake bucket.
    """

    def __init__(
        self,
        repo_root: Path | str,
        *,
        secret_resolver: Callable[[str], bytes | str | None],
        replay_store: ReplayDedupStore | None = None,
        handlers: Sequence[Mapping[str, Any]] | None = None,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        max_timestamp_skew_seconds: int = DEFAULT_MAX_TIMESTAMP_SKEW_SECONDS,
        max_fenced_chars: int = DEFAULT_MAX_FENCED_CHARS,
        require_timestamp: bool = True,
        is_paused: Callable[[], bool] | None = None,
        on_external_event: Callable[[str, Mapping[str, Any]], Any] | None = None,
        store: Any = None,
        persist_replay_ledger: bool = False,
    ) -> None:
        self._repo_root = Path(repo_root).expanduser().resolve()
        self._secret_resolver = secret_resolver
        self._store = store
        self._replay_store = replay_store or ReplayDedupStore(
            repo_root=self._repo_root if persist_replay_ledger else None,
            store=store if persist_replay_ledger else None,
        )
        self._explicit_handlers = list(handlers) if handlers is not None else None
        self._max_body_bytes = _effective_body_cap(max_body_bytes)
        self._max_skew_seconds = int(max_timestamp_skew_seconds)
        self._max_fenced_chars = int(max_fenced_chars)
        self._require_timestamp = bool(require_timestamp)
        self._is_paused_cb = is_paused
        self._on_external_event = on_external_event

    def _check_board_paused(self, *, override_paused: bool | None = None) -> bool:
        if override_paused is not None:
            return bool(override_paused)
        if self._is_paused_cb is not None:
            try:
                return bool(self._is_paused_cb())
            except Exception:  # noqa: BLE001 - fail closed on pause check error
                return True
        reflex = _import_cns_reflex()
        if reflex is None:
            return False
        try:
            ks_fn = getattr(reflex, "_is_kill_switch_active_on_disk", None)
            if callable(ks_fn) and bool(ks_fn(self._repo_root, store=self._store)):
                return True
            bp_fn = getattr(reflex, "_is_board_paused_on_disk", None)
            if callable(bp_fn) and bool(bp_fn(self._repo_root)):
                return True
        except Exception:  # noqa: BLE001 - fail closed on pause/kill-switch read error
            return True
        return False

    def _resolve_handlers(self) -> dict[str, Mapping[str, Any]]:
        if self._explicit_handlers is not None:
            entries = self._explicit_handlers
        else:
            ext = _import_cns_extensions()
            entries, _rejections = ext.load_inbound_webhook_handlers(repo_root=self._repo_root)
        by_id: dict[str, Mapping[str, Any]] = {}
        for entry in entries:
            hid = str(entry.get("handler_id") or "").strip()
            if hid and bool(entry.get("trusted", False)) and entry.get("handler") is not None:
                by_id[hid] = entry
        return by_id

    def _resolve_epic_map(self, epic_mod: Any) -> dict[str, Any]:
        epics: dict[str, Any] = {}
        iter_fn = getattr(epic_mod, "_iter_repo_epics_for_board", None)
        if callable(iter_fn):
            for ep in iter_fn(self._repo_root):
                ep_name = str(getattr(ep, "name", "") or getattr(ep, "id", "") or "").strip()
                if ep_name:
                    epics[ep_name] = ep
                ep_dir = getattr(getattr(ep, "root", None), "name", "")
                if ep_dir and ep_dir not in epics:
                    epics[ep_dir] = ep
        if epics:
            return epics
        # Fallback: direct specs/EPIC_* lookup when _iter_repo_epics_for_board returns empty.
        specs_dir = self._repo_root / "specs"
        if specs_dir.is_dir():
            for child in sorted(specs_dir.iterdir()):
                if child.is_dir() and ((child / "_cns").is_dir() or (child / "_eos").is_dir()):
                    try:
                        ep = epic_mod.load_epic(child, repo_root=self._repo_root)
                        ep_name = str(getattr(ep, "name", "") or getattr(ep, "id", "") or child.name).strip()
                        epics[ep_name] = ep
                        epics.setdefault(child.name, ep)
                    except Exception:  # noqa: BLE001
                        continue
        return epics

    def dispatch(
        self,
        request: InboundWebhookRequest,
        *,
        board_paused: bool | None = None,
        now_ts: float | None = None,
    ) -> InboundWebhookResult:
        """Validate, fence, gate-check, and apply a verified webhook transition batch under ``epic_lock``."""
        ref_now = float(time.time() if now_ts is None else now_ts)
        safe_source = _sanitize_fence_attr(request.source, default="external", max_len=64)
        safe_event_id = _sanitize_fence_attr(request.event_id, default="unknown", max_len=128)

        # 1. Board pause / kill-switch check (fail-closed highest precedence)
        eff_paused = self._check_board_paused(override_paused=board_paused)
        if eff_paused:
            verdict = evaluate_inbound_webhook_gate(
                board_paused=True,
                body_within_cap=False,
                signature_and_window_ok=False,
                event_is_fresh=False,
                handler_trusted=False,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason="board paused or kill switch active",
                handler_id=request.handler_id,
                source=safe_source,
                event_id=safe_event_id,
                consumed_llm_wake_budget=False,
            )

        # 2. Bounded body size cap (checked BEFORE parsing JSON or computing HMAC)
        raw_body = request.raw_body if isinstance(request.raw_body, (bytes, bytearray)) else b""
        body_ok = (
            isinstance(request.raw_body, (bytes, bytearray))
            and self._max_body_bytes > 0
            and len(raw_body) <= self._max_body_bytes
        )
        if not body_ok:
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=False,
                signature_and_window_ok=False,
                event_is_fresh=False,
                handler_trusted=False,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason=f"payload body exceeds max_body_bytes={self._max_body_bytes}",
                handler_id=request.handler_id,
                source=safe_source,
                event_id=safe_event_id,
                consumed_llm_wake_budget=False,
            )

        # 3. Constant-time HMAC-SHA256 verification + timestamp skew window
        secret = self._secret_resolver(request.handler_id)
        sig_ok, sig_reason = verify_hmac_sha256_signature(
            secret,
            bytes(raw_body),
            request.signature,
            timestamp=request.timestamp,
            now_ts=ref_now,
            max_skew_seconds=self._max_skew_seconds,
            max_body_bytes=self._max_body_bytes,
            require_timestamp=self._require_timestamp,
        )
        if not sig_ok:
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=True,
                signature_and_window_ok=False,
                event_is_fresh=False,
                handler_trusted=False,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason=sig_reason,
                handler_id=request.handler_id,
                source=safe_source,
                event_id=safe_event_id,
                consumed_llm_wake_budget=False,
            )

        # 4. Event-ID validity & replay freshness (checked BEFORE handler execution;
        #    unauthenticated requests above never poison the replay cache)
        # 4. Event-ID validation & replay freshness (bound to trusted handler_id + trusted source, never unsigned request.source)
        clean_hid = str(request.handler_id or "").strip()
        handler_map = self._resolve_handlers()
        handler_entry = handler_map.get(clean_hid)
        trusted_source_for_replay = (
            _sanitize_fence_attr(str(handler_entry.get("source") or clean_hid), default="external", max_len=64)
            if handler_entry is not None
            else safe_source
        )
        replay_scope = f"{clean_hid}:{trusted_source_for_replay}" if clean_hid else safe_source

        ok_eid, eid_err = validate_event_id(request.event_id)
        event_fresh = ok_eid and self._replay_store.is_fresh(replay_scope, request.event_id, now_ts=ref_now)
        if not event_fresh:
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=True,
                signature_and_window_ok=True,
                event_is_fresh=False,
                handler_trusted=False,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason=eid_err if not ok_eid else "replayed event_id",
                handler_id=request.handler_id,
                source=trusted_source_for_replay,
                event_id=safe_event_id,
                consumed_llm_wake_budget=False,
            )

        # 5. Trusted handler lookup
        if handler_entry is None:
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=True,
                signature_and_window_ok=True,
                event_is_fresh=True,
                handler_trusted=False,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason=f"missing or untrusted handler {request.handler_id!r}",
                handler_id=request.handler_id,
                source=safe_source,
                event_id=safe_event_id,
                consumed_llm_wake_budget=False,
            )

        handler_obj = handler_entry["handler"]
        eff_source = _sanitize_fence_attr(
            str(handler_entry.get("source") or request.source or safe_source),
            default="external",
            max_len=64,
        )

        # 6. Strict UTF-8 JSON parse + mandatory <untrusted_external> fencing
        try:
            decoded_body = bytes(raw_body).decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=True,
                signature_and_window_ok=True,
                event_is_fresh=True,
                handler_trusted=True,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason="invalid_utf8_body",
                handler_id=request.handler_id,
                source=eff_source,
                event_id=safe_event_id,
                consumed_llm_wake_budget=False,
            )

        fenced_body = fence_untrusted_external(
            decoded_body,
            source=eff_source,
            event_id=request.event_id,
            max_chars=self._max_fenced_chars,
        )
        try:
            payload = json.loads(decoded_body)
        except json.JSONDecodeError as exc:
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=True,
                signature_and_window_ok=True,
                event_is_fresh=True,
                handler_trusted=True,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason=f"invalid_json_body: {exc.msg}",
                handler_id=request.handler_id,
                source=eff_source,
                event_id=safe_event_id,
                fenced_summary=fenced_body,
                consumed_llm_wake_budget=False,
            )
        if not isinstance(payload, Mapping):
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=True,
                signature_and_window_ok=True,
                event_is_fresh=True,
                handler_trusted=True,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason="payload_must_be_json_object",
                handler_id=request.handler_id,
                source=eff_source,
                event_id=safe_event_id,
                fenced_summary=fenced_body,
                consumed_llm_wake_budget=False,
            )

        # 7. Atomically record event_id in replay ledger now that auth + handler trust passed.
        if not self._replay_store.check_and_record(replay_scope, request.event_id, now_ts=ref_now):
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=True,
                signature_and_window_ok=True,
                event_is_fresh=False,
                handler_trusted=True,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason="replayed event_id (concurrent delivery)",
                handler_id=request.handler_id,
                source=eff_source,
                event_id=safe_event_id,
                fenced_summary=fenced_body,
                consumed_llm_wake_budget=False,
            )

        # 8. Plan transitions via verified handler
        try:
            planned = _invoke_handler_plan(handler_obj, request, payload, fenced_body=fenced_body)
        except Exception as exc:  # noqa: BLE001
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=True,
                signature_and_window_ok=True,
                event_is_fresh=True,
                handler_trusted=True,
                target_transition_valid=False,
            )
            return InboundWebhookResult(
                ok=False,
                verdict=verdict,
                reason=f"handler_plan_failed: {type(exc).__name__}: {exc}",
                handler_id=request.handler_id,
                source=eff_source,
                event_id=safe_event_id,
                fenced_summary=fenced_body,
                errors=[{"error": type(exc).__name__, "reason": str(exc)}],
                consumed_llm_wake_budget=False,
            )

        # Static plan validation before acquiring any lock.
        for item in planned:
            ok_item, item_err = _validate_transition_plan_item(item)
            if not ok_item:
                verdict = evaluate_inbound_webhook_gate(
                    board_paused=False,
                    body_within_cap=True,
                    signature_and_window_ok=True,
                    event_is_fresh=True,
                    handler_trusted=True,
                    target_transition_valid=False,
                )
                return InboundWebhookResult(
                    ok=False,
                    verdict=verdict,
                    reason=item_err,
                    handler_id=request.handler_id,
                    source=eff_source,
                    event_id=safe_event_id,
                    fenced_summary=fenced_body,
                    consumed_llm_wake_budget=False,
                )

        if not planned:
            verdict = evaluate_inbound_webhook_gate(
                board_paused=False,
                body_within_cap=True,
                signature_and_window_ok=True,
                event_is_fresh=True,
                handler_trusted=True,
                target_transition_valid=True,
            )
            return InboundWebhookResult(
                ok=True,
                verdict=verdict,
                reason="ok_noop",
                handler_id=request.handler_id,
                source=eff_source,
                event_id=safe_event_id,
                fenced_summary=fenced_body,
                consumed_llm_wake_budget=False,
            )

        # 9. Apply transitions batched under a SINGLE epic_lock per epic using StoreRegistry CAS.
        epic_mod = _import_epic_mod()
        cs = _import_cns_storage()
        reg = cs.StoreRegistry.for_repo(self._repo_root)
        viewer = cs.ViewerContext.local_cli()
        epic_map = self._resolve_epic_map(epic_mod)
        matrix = _normalize_transition_matrix(getattr(handler_obj, "allowed_transitions", None))

        grouped: dict[str, list[PlannedCardTransition]] = {}
        for item in planned:
            grouped.setdefault(item.epic_id, []).append(item)

        applied: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        utc_stamp = _utc_iso(ref_now)
        date_stamp = _utc_date(ref_now)

        for epic_id, batch in grouped.items():
            ep = epic_map.get(epic_id)
            if ep is None:
                for item in batch:
                    errors.append(
                        {
                            "epic_id": epic_id,
                            "card_id": item.card_id,
                            "error": "epic_not_found",
                            "reason": f"Epic {epic_id!r} not found",
                        }
                    )
                continue

            with epic_mod.epic_lock(ep):
                for item in batch:
                    card_rel_path = ep.eos / "work" / f"{item.card_id}.md"
                    if self._store is not None:
                        provider = self._store
                        caps = provider.capabilities()
                        mount_id = str(getattr(provider, "mount_id", None) or cs.DEFAULT_MOUNT)
                        try:
                            rel_key = card_rel_path.resolve().relative_to(self._repo_root).as_posix()
                        except ValueError:
                            rel_key = card_rel_path.as_posix().lstrip("/")
                        ref = cs.ObjRef(backend=caps.backend_id, mount=mount_id, logical_key=rel_key)
                    else:
                        ref = reg.to_ref(card_rel_path, repo_root=self._repo_root, for_write=False)
                        provider = reg.get_provider(ref.mount)

                    try:
                        read_res = provider.read(ref, viewer=viewer)
                    except cs.ArtifactNotFoundError:
                        read_res = None
                    except Exception as exc:  # noqa: BLE001
                        errors.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "error": "read_failed",
                                "reason": str(exc),
                            }
                        )
                        continue

                    if read_res is None:
                        errors.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "error": "card_not_found",
                                "reason": f"Card {item.card_id!r} not found in epic {epic_id!r}",
                            }
                        )
                        continue
                    if getattr(read_res, "read_state", None) != "readable":
                        errors.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "error": f"card_{getattr(read_res, 'read_state', 'locked')}",
                                "reason": f"Card {item.card_id!r} is not readable",
                            }
                        )
                        continue

                    raw_card_text = read_res.as_text()
                    parts = _split_card_frontmatter_and_body(raw_card_text)
                    if parts is None:
                        errors.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "error": "invalid_card_frontmatter",
                                "reason": f"Card {item.card_id!r} lacks valid YAML frontmatter",
                            }
                        )
                        continue

                    current_status = _extract_card_status(parts[0])
                    if current_status is None:
                        errors.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "error": "invalid_current_status",
                                "reason": f"Card {item.card_id!r} has missing or unknown status",
                            }
                        )
                        continue

                    if item.expected_status is not None and current_status != item.expected_status:
                        skipped.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "reason": "cas_status_mismatch",
                                "expected_status": item.expected_status,
                                "actual_status": current_status,
                            }
                        )
                        continue

                    if not _is_transition_allowed(current_status, item.new_status, matrix):
                        skipped.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "reason": "transition_denied",
                                "from_status": current_status,
                                "to_status": item.new_status,
                            }
                        )
                        continue

                    fenced_note = fence_untrusted_external(
                        item.note or f"status {current_status} -> {item.new_status}",
                        source=eff_source,
                        event_id=request.event_id,
                        max_chars=min(self._max_fenced_chars, 2048),
                    )
                    compact_fenced = fenced_note.replace("\n", " ")
                    history_line = (
                        f"- {utc_stamp} [inbound:{eff_source}:{safe_event_id}] "
                        f"{current_status} -> {item.new_status}: {compact_fenced}"
                    )

                    ok_upd, updated_text, upd_err = _update_card_document_for_inbound(
                        raw_card_text,
                        new_status=item.new_status,
                        updated_date=date_stamp,
                        history_line=history_line,
                        add_tags=item.add_tags,
                    )
                    if not ok_upd:
                        errors.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "error": upd_err,
                                "reason": f"Failed updating card {item.card_id!r}",
                            }
                        )
                        continue

                    try:
                        write_res = provider.write_cas(
                            ref,
                            updated_text,
                            expected_version=read_res.version_token,
                            scope_id=read_res.scope_id,
                            actor=f"inbound:{eff_source}",
                        )
                    except cs.VersionConflictError:
                        skipped.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "reason": "cas_version_conflict",
                            }
                        )
                        continue
                    except Exception as exc:  # noqa: BLE001
                        errors.append(
                            {
                                "epic_id": epic_id,
                                "card_id": item.card_id,
                                "error": "write_cas_failed",
                                "reason": str(exc),
                            }
                        )
                        continue

                    applied.append(
                        {
                            "epic_id": epic_id,
                            "card_id": item.card_id,
                            "from_status": current_status,
                            "to_status": item.new_status,
                            "version_token": getattr(write_res, "version_token", ""),
                            "external_event": item.external_event,
                        }
                    )

        # Invoke external-event wake callbacks strictly OUTSIDE epic_lock with fail-safe error isolation.
        if self._on_external_event is not None:
            for app_rec in applied:
                ext_tok = app_rec.get("external_event")
                if not ext_tok:
                    continue
                try:
                    self._on_external_event(
                        str(ext_tok),
                        {
                            "source": eff_source,
                            "event_id": safe_event_id,
                            "epic_id": app_rec["epic_id"],
                            "card_id": app_rec["card_id"],
                            "to_status": app_rec["to_status"],
                        },
                    )
                except Exception as exc:  # noqa: BLE001
                    errors.append(
                        {
                            "epic_id": app_rec["epic_id"],
                            "card_id": app_rec["card_id"],
                            "error": "external_event_callback_failed",
                            "reason": str(exc),
                        }
                    )

        all_failed = len(applied) == 0 and (len(errors) > 0 or len(skipped) > 0)
        verdict = evaluate_inbound_webhook_gate(
            board_paused=False,
            body_within_cap=True,
            signature_and_window_ok=True,
            event_is_fresh=True,
            handler_trusted=True,
            target_transition_valid=not all_failed,
        )
        ok = verdict == "allow_dispatch" and len(errors) == 0
        reason = "ok" if ok else ("partial_or_conflict" if applied else "all_transitions_rejected")
        return InboundWebhookResult(
            ok=ok,
            verdict=verdict,
            reason=reason,
            handler_id=request.handler_id,
            source=eff_source,
            event_id=safe_event_id,
            fenced_summary=fenced_body,
            applied=applied,
            skipped=skipped,
            errors=errors,
            consumed_llm_wake_budget=False,
        )


__all__ = [
    "DEFAULT_ALLOWED_INBOUND_TRANSITIONS",
    "DEFAULT_EVENT_ID_HEADER",
    "DEFAULT_MAX_BODY_BYTES",
    "DEFAULT_MAX_FENCED_CHARS",
    "DEFAULT_MAX_REPLAY_ENTRIES",
    "DEFAULT_MAX_TIMESTAMP_SKEW_SECONDS",
    "DEFAULT_REPLAY_LEDGER_REL_PATH",
    "DEFAULT_REPLAY_TTL_SECONDS",
    "DEFAULT_SIGNATURE_HEADER",
    "DEFAULT_TIMESTAMP_HEADER",
    "HARD_MAX_BODY_BYTES",
    "INBOUND_WEBHOOK_GATE_VERDICTS",
    "TERMINAL_CARD_STATUSES",
    "VALID_CARD_STATUSES",
    "VALID_CARD_STATUS_SET",
    "InboundWebhookDispatcher",
    "InboundWebhookHandler",
    "InboundWebhookRequest",
    "InboundWebhookResult",
    "PlannedCardTransition",
    "ReplayDedupStore",
    "compute_inbound_hmac_sha256",
    "evaluate_inbound_webhook_gate",
    "fence_untrusted_external",
    "is_inbound_webhook_allowed",
    "sanitize_inbound_payload_text",
    "validate_event_id",
    "verify_hmac_sha256_signature",
]
