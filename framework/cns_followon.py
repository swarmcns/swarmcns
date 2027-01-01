"""Durable Structured Follow-On Ledger & Chat/Dashboard/Autopilot Parity (SwarmCNS v2.3.0).

Pure Python 3.9+ stdlib + PyYAML (via ``cns_config``) + sibling ``framework/`` modules only.
ZERO ``urllib``/``http``/``socket``/``requests`` imports, ZERO ``shell=True``, ZERO
``framework/ -> modules/`` imports, ZERO nested locks, and ZERO silent guard failures.

Provides:
  - Pure 512-state finite gate ``evaluate_followon_triage_gate(...)``
  - Durable ``0o600`` ledger at ``<primary_root>/.cns-board/followons.json`` (with
    dual-read fallback ``.eos-board/followons.json``) guarded by dedicated
    ``followon_lock`` (``.cns-board/.followons.lock``)
  - Bounded open/closed rings (``max_open_entries=500``, ``max_closed_entries=500``
    FIFO-archived to ``0o600`` ``.cns-local/followons_archive.jsonl``)
  - SHA-256 ``dedup_fingerprint`` deduplication + secret & host-home path scrubbing
  - Strict untrusted runner harvester (``extract_followons_from_stdout`` and
    ``ingest_untrusted_runner_followons``) with field allowlisting, ``<= 20`` item
    caps, kernel-authoritative metadata overwrite, monotonic ``PRIV-06`` visibility,
    and protected-path blast-radius union
  - Lock-free board sync (``kind="answer"``), optional ``DECISIONS.md`` + ``cns_human_wait``
    resumption, idempotent card promotion with ``PRIV-06`` walls, and Autopilot triage.
"""

from __future__ import annotations

import contextlib
import copy
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import warnings
from typing import Any, Iterable, Iterator, Mapping, Sequence

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows fallback
    _fcntl = None  # type: ignore[assignment]

try:
    import cns_decisions
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_decisions  # type: ignore[no-redef]

try:
    from _atomic import atomic_write_json, atomic_write_text
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import atomic_write_json, atomic_write_text  # type: ignore[no-redef]

try:
    import cns_autopilot_kernel
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_autopilot_kernel  # type: ignore[no-redef]

try:
    import cns_board
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_board  # type: ignore[no-redef]

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]

try:
    import cns_human_wait
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_human_wait  # type: ignore[no-redef]

try:
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_privacy  # type: ignore[no-redef]

try:
    import cns_secret_patterns
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_secret_patterns  # type: ignore[no-redef]

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security  # type: ignore[no-redef]

try:
    import epic as epic_mod
except ImportError:  # pragma: no cover - package-relative fallback
    from . import epic as epic_mod  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Canonical Enums, Constants & Exceptions
# ---------------------------------------------------------------------------

SCHEMA_VERSION = 1

FOLLOWON_KINDS: tuple[str, ...] = (
    "explicit",
    "implied",
    "bug",
    "decision",
)

FOLLOWON_SEVERITIES: tuple[str, ...] = (
    "P0",
    "P1",
    "P2",
    "P3",
)

FOLLOWON_STATUSES: tuple[str, ...] = (
    "open",
    "answered",
    "carded",
    "done",
    "deferred",
    "dropped",
)

CLOSED_FOLLOWON_STATUSES: frozenset[str] = frozenset(
    {"answered", "carded", "done", "deferred", "dropped"}
)

FOLLOWON_VISIBILITIES: tuple[str, ...] = (
    "public",
    "repo_private",
    "local_private",
)

FOLLOWON_TRUST_TIERS: tuple[str, ...] = (
    "local_self",
    "untrusted_runner_stdout",
    "untrusted_external",
)

FOLLOWON_AUTOPILOT_TIERS: tuple[str, ...] = (
    "tier_1_auto",
    "tier_2_card",
    "tier_3_human",
)

FOLLOWON_RESOLVED_VIA: tuple[str, ...] = (
    "chat",
    "cli",
    "dashboard",
    "mcp",
    "autopilot",
)

FOLLOWON_TRIAGE_DECISIONS: tuple[str, ...] = (
    "halt_kill_switch",
    "escalate_human_decision",
    "escalate_human_untrusted",
    "escalate_human_protected",
    "queue_orchestrator_review",
    "defer_budget_guard",
    "escalate_human_policy",
    "autopilot_card_private",
    "autopilot_card_and_queue",
)

UNTRUSTED_ALLOWLIST_FIELDS: frozenset[str] = frozenset(
    {
        "kind",
        "severity",
        "title",
        "summary",
        "recommendation",
        "options",
        "tags",
        "owns_paths",
    }
)

MAX_OPEN_ENTRIES = 500
MAX_CLOSED_ENTRIES = 500
MAX_UNTRUSTED_ITEMS_PER_RUN = 20
MAX_TITLE_CHARS = 200
MAX_TEXT_CHARS = 1200
MAX_OPTIONS = 6
MAX_OPTION_CHARS = 200
DEFAULT_EXTRACT_MAX_BYTES = 65536

_VISIBILITY_RANK: dict[str, int] = {
    "public": 0,
    "repo_private": 1,
    "local_private": 2,
}

_SEVERITY_RANK: dict[str, int] = {
    "P0": 0,
    "P1": 1,
    "P2": 2,
    "P3": 3,
}

_FENCE_BLOCK_RE = re.compile(
    r"(?:```|~~~)[ \t]*cns-followons[ \t]*\r?\n(.*?)\r?\n[ \t]*(?:```|~~~)",
    re.DOTALL | re.IGNORECASE,
)
_FENCE_LINE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_HEADING_LINE_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*$")
_FOLLOWON_SECTION_HEADING_RE = re.compile(
    r"^follow-?on\s+tasks(?:\s*\([^)]*\))?(?:\s*[:\u2014\u2013-].*)?$",
    re.IGNORECASE,
)
_BULLET_LINE_RE = re.compile(r"^([ \t]*)(?:[-*+]|\d+[.)])[ \t]+(.*)$")
_FILED_ID_TOKEN = r"(?:FO-\d{8}-\d+|INB-\d+|BUG-\d+|RDM-\d+|S\d+-\d+(?:-\d+)?)"
_LEADING_FO_ID_RE = re.compile(
    r"^(?:[\[(]|\*\*|`|_|\([a-z0-9]+\)\s*)*\s*FO-\d{8}-\d+\b",
    re.IGNORECASE,
)
_FO_SUMMARY_BULLET_RE = re.compile(
    r"^(?:\*\*|`|\[|\s)*"
    r"(?:already[- ]+(?:tracked|filed|carded|logged|open)"
    r"|previously[- ]+(?:tracked|filed|carded|logged)"
    r"|existing(?:\s+open)?(?:\s+follow-?ons?|\s+items?|\s+ledger\s+items?)?"
    r"|open\s+follow-?ons?(?:\s+items?)?"
    r"|still\s+open"
    r"|carried[- ]+forward"
    r"|remaining\s+tracked"
    r"|see(?:\s+also)?"
    r"|ref(?:erence)?"
    r"|summary\s+of\s+(?:already[- ]+tracked|open|existing|previously[- ]+filed)\s+(?:follow-?ons?|items?)"
    r"|tracked(?:\s+(?:as|in|under|via))?"
    r"|pre-?existing(?:\s+follow-?on)?)"
    r"(?:\*\*|`|\])*\s*(?:[:\u2014\u2013-]\s*|\s+)(?:\*\*|`|\[)*FO-\d{8}-\d+\b",
    re.IGNORECASE,
)
_LEADING_CARD_ID_RE = re.compile(
    r"^(?:\*\*|\[|`)?(?:[A-Z][A-Z0-9_-]*\/)?(?:INB-\d+|BUG-\d+|RDM-\d+|S\d+-\d+(?:-\d+)?)(?:`|\]|\*\*)?"
    r"(?:\s*[,/&]\s*(?:\*\*|\[|`)?(?:[A-Z][A-Z0-9_-]*\/)?(?:INB-\d+|BUG-\d+|RDM-\d+|S\d+-\d+(?:-\d+)?)(?:`|\]|\*\*)?)*"
    r"\s*(?:[:\u2014\u2013-]|\(\s*(?:todo|in_progress|blocked|review|open|ready|done)\s*\))",
    re.IGNORECASE,
)
_FILED_REF_RE = re.compile(
    rf"(?:\([^)]*\b(?:filed|carded|logged|tracked|promoted|already\s+carded|already\s+tracked)\b[^)]*\b{_FILED_ID_TOKEN}\b[^)]*\)"
    rf"|\b(?:filed|carded|logged|tracked)\s+(?:as|in|under)\s+(?:[A-Za-z0-9_-]+/)?{_FILED_ID_TOKEN}\b"
    rf"|\bpromoted\s+to\s+(?:[A-Za-z0-9_-]+/)?{_FILED_ID_TOKEN}\b"
    rf"|\(\s*(?:already\s+carded|already\s+tracked)\s*\)"
    rf"|\(\s*`?FO-\d{{8}}-\d+`?(?:\s*[,/&;]\s*(?:`?FO-\d{{8}}-\d+`?|P[0-3]|open|todo|tracked|already\s+tracked|filed|carded|existing))*\s*\))",
    re.IGNORECASE,
)
_OTHER_REPO_REPORT_ONLY_RE = re.compile(
    r"(?:\breport[- ]only\b(?:\s+note)?\b"
    r"|\b(?:other|external|sibling)\s+repo(?:sitory)?\b[^.]*\b(?:report[- ]only|not\s+edited|note\s+only|do\s+not\s+edit)\b"
    r"|^(?:\*\*|\[)?(?:other|external|sibling)\s+repo(?:sitory)?(?:\]|\*\*)?\s*[:\u2014\u2013-])",
    re.IGNORECASE,
)
_CARD_ID_MENTION_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:([A-Za-z][A-Za-z0-9_-]*)/)?(S\d+-\d+(?:-\d+)?|BUG-\d+|INB-\d+|RDM-\d+)(?![A-Za-z0-9_-])"
)
_CLOSED_CARD_STATUSES: frozenset[str] = frozenset(
    {"done", "complete", "completed", "closed", "cancelled", "canceled", "archived", "trashed", "moved", "superseded"}
)
_CARD_FRONTMATTER_STATUS_RE = re.compile(r"^[ \t]*status[ \t]*:[ \t]*['\"]?([A-Za-z0-9_-]+)['\"]?", re.MULTILINE)
_BOLD_COLON_OUTSIDE_RE = re.compile(r"^\*\*([^*]{1,64}?)\*\*\s*:\s*(.+)$")
_BOLD_COLON_INSIDE_RE = re.compile(r"^\*\*([^*]{1,64}?):\*\*\s*(.+)$")
_LABEL_PREFIX_RE = re.compile(
    r"^(?:optional(?:\b.*)?|explicit(?:\b.*)?|implied(?:\b.*)?|bugs?(?:\b.*)?|"
    r"pre-existing(?:\s+bug)?(?:\b.*)?|decisions?(?:\b.*)?|open\s+decisions?(?:\b.*)?|"
    r"follow-?ons?(?:\b.*)?|follow-?ups?(?:\b.*)?|actions?(?:\b.*)?|ripples?(?:\b.*)?|"
    r"notes?(?:\b.*)?|next(?:\b.*)?|recommended(?:\b.*)?|tier\s*\d(?:\b.*)?|"
    r"p[0-3]|[a-z]|\([a-z0-9]+\))$",
    re.IGNORECASE,
)
_BRACKET_KIND_RE = re.compile(r"^\[(explicit|implied|bug|decision|p[0-3])\]\s*(.+)$", re.IGNORECASE)
_PLAIN_KIND_COLON_RE = re.compile(
    r"^(explicit|implied|bug|pre-existing\s+bug|decision|optional(?:\s+follow-?up)?)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_SEVERITY_TAG_RE = re.compile(r"^[\[(](P[0-3])[\])]\s*(.+)$", re.IGNORECASE)
_NOOP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^none(?:\s*[\u2014\u2013.,:(]|\s+-\s+|\s+(?:checked|found|needed|identified|required|applicable|at this time|yet|so far|new|additional|further|remaining|pending|open|left|extra|other|outside|beyond)\b|$)",
        re.IGNORECASE,
    ),
    re.compile(r"^n/?a(?:\s*[\u2014\u2013.,:(]|\s+-\s+|$)", re.IGNORECASE),
    re.compile(
        r"^(?:no|zero|0)\s+(?:explicit\s+|implied\s+|further\s+|remaining\s+|additional\s+|new\s+)?follow-?ons?"
        r"(?:\s+(?:tasks?|items?|actions?))?(?:\s+(?:found|needed|required|identified|to report|to file|to card))?"
        r"(?:\s*[\u2014\u2013.,:(]|\s+-\s+|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:no|zero|0)\s+(?:further\s+|remaining\s+|additional\s+|new\s+)?(?:tasks?|items?|actions?)"
        r"(?:\s+(?:found|needed|required|to report|to file|to card))?(?:\s*[\u2014\u2013.,:(]|\s+-\s+|$)",
        re.IGNORECASE,
    ),
    re.compile(r"^nothing(?:\s+(?:further|remaining|left(?:\s+to\b.*)?|to\s+follow\s+up))?\.?$", re.IGNORECASE),
    re.compile(
        r"^no\s+(?:workspace\s+|local\s+|uncommitted\s+)?git\s+changes\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^no\s+(?:workspace\s+|local\s+|uncommitted\s+|code\s+)?changes\s+"
        r"(?:detected|found|made|needed|required|to\s+commit)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:(?:git\s+)?working\s+tree(?:\s+is)?\s+clean|workspace(?:\s+is)?\s+clean|git\s+status(?:\s+is)?\s+clean)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:pending|awaiting|waiting\s+(?:for|on))\s+(?:your|the\s+user'?s?|owner'?s?|human'?s?)\s+"
        r"(?:choice|decision|approval|input|reply|response)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:pending|awaiting|waiting\s+(?:for|on))\s+(?:choice|decision)\s+(?:above|below)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:see|refer\s+to)\s+(?:the\s+)?(?:decisions?\s+for\s+you|open\s+decisions?)\s+(?:section\s+)?above\b",
        re.IGNORECASE,
    ),
)
_HOME_TAIL_RE = re.compile(r"(?:/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+)(?=/|\b|$)")
_INPROC_LOCKS_GUARD = threading.Lock()
_INPROC_LOCKS: dict[str, threading.Lock] = {}


class FollowOnError(RuntimeError):
    """Base error for SwarmCNS follow-on ledger operations."""


class FollowOnValidationError(FollowOnError, ValueError):
    """Raised on invalid follow-on parameters, state, or corrupt ledger payloads."""


class FollowOnOverflowError(FollowOnError):
    """Raised when the open follow-on ledger reaches ``MAX_OPEN_ENTRIES``."""


class FollowOnPrivacyError(FollowOnError, cns_privacy.PrivacyPolicyError):
    """Raised when an operation violates PRIV-06 visibility boundaries."""

    def __init__(
        self,
        message: str,
        *,
        decision: str = "block_private_in_tracked_path",
        details: dict[str, Any] | None = None,
    ) -> None:
        cns_privacy.PrivacyPolicyError.__init__(
            self,
            message,
            decision=decision,
            details=details,
        )


# ---------------------------------------------------------------------------
# 1. Pure Finite Deterministic Gate (512 states -> FollowOnTriageGateMatrix.lean)
# ---------------------------------------------------------------------------


def evaluate_followon_triage_gate(
    kind: str,
    visibility_private: bool,
    untrusted_source: bool,
    touches_protected_path: bool,
    autopilot_enabled: bool,
    kill_switch_active: bool,
    policy_allows_tier2: bool,
    budget_ok: bool,
) -> str:
    """Evaluate the 512-state pure finite follow-on triage gate (4 x 2^7 = 512).

    Deterministic fail-closed priority order:
      1. ``kill_switch_active`` -> ``"halt_kill_switch"``
      2. ``kind == "decision"`` -> ``"escalate_human_decision"``
      3. ``untrusted_source`` -> ``"escalate_human_untrusted"``
      4. ``touches_protected_path`` -> ``"escalate_human_protected"``
      5. Unknown ``kind`` -> ``"escalate_human_policy"`` (fail closed)
      6. ``not autopilot_enabled`` -> ``"queue_orchestrator_review"``
      7. ``not budget_ok`` -> ``"defer_budget_guard"``
      8. ``not policy_allows_tier2`` -> ``"escalate_human_policy"``
      9. ``visibility_private`` -> ``"autopilot_card_private"``
     10. Otherwise -> ``"autopilot_card_and_queue"``
    """
    if bool(kill_switch_active):
        return "halt_kill_switch"

    norm_kind = str(kind or "").strip().lower()
    if norm_kind == "decision":
        return "escalate_human_decision"

    if bool(untrusted_source):
        return "escalate_human_untrusted"

    if bool(touches_protected_path):
        return "escalate_human_protected"

    if norm_kind not in FOLLOWON_KINDS:
        return "escalate_human_policy"

    if not bool(autopilot_enabled):
        return "queue_orchestrator_review"

    if not bool(budget_ok):
        return "defer_budget_guard"

    if not bool(policy_allows_tier2):
        return "escalate_human_policy"

    if bool(visibility_private):
        return "autopilot_card_private"

    return "autopilot_card_and_queue"


# ---------------------------------------------------------------------------
# 2. Safe Path, Locking & Storage Helpers
# ---------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _resolve_root(repo_root: Path | str) -> Path:
    return cns_board.resolve_primary_repo_root(Path(repo_root).expanduser().resolve())


def _inproc_lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _INPROC_LOCKS_GUARD:
        lock = _INPROC_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _INPROC_LOCKS[key] = lock
        return lock


def _assert_safe_dir_or_file(root: Path, path: Path, *, label: str) -> None:
    cur = path
    while True:
        if cur.is_symlink() or os.path.islink(str(cur)):
            raise FollowOnValidationError(f"Refusing symlinked {label}: {cur}")
        if cur == root or cur.parent == cur:
            break
        cur = cur.parent
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise FollowOnValidationError(f"Failed to resolve {label} path {path}: {exc}") from exc
    if not resolved.is_relative_to(root.resolve()):
        raise FollowOnValidationError(f"Refusing {label} path escaping repo root: {path}")


def _followons_write_path(root: Path) -> Path:
    bdir = root / ".cns-board"
    _assert_safe_dir_or_file(root, bdir, label=".cns-board directory")
    path = bdir / "followons.json"
    _assert_safe_dir_or_file(root, path, label="followons.json")
    return path


def _followons_read_path(root: Path) -> Path:
    primary = _followons_write_path(root)
    if primary.exists():
        if not primary.is_file():
            raise FollowOnValidationError(f"followons ledger is not a regular file: {primary}")
        return primary
    legacy_dir = root / ".eos-board"
    if legacy_dir.is_symlink() or os.path.islink(str(legacy_dir)):
        raise FollowOnValidationError(f"Refusing symlinked legacy board directory: {legacy_dir}")
    legacy = legacy_dir / "followons.json"
    if legacy.is_symlink() or os.path.islink(str(legacy)):
        raise FollowOnValidationError(f"Refusing symlinked legacy followons ledger: {legacy}")
    if legacy.exists():
        if not legacy.is_file():
            raise FollowOnValidationError(f"Legacy followons ledger is not a regular file: {legacy}")
        if not legacy.resolve().is_relative_to(root.resolve()):
            raise FollowOnValidationError(f"Legacy followons ledger escapes repo root: {legacy}")
        return legacy
    return primary


def _followons_archive_path(root: Path) -> Path:
    ldir = root / ".cns-local"
    _assert_safe_dir_or_file(root, ldir, label=".cns-local directory")
    path = ldir / "followons_archive.jsonl"
    _assert_safe_dir_or_file(root, path, label="followons_archive.jsonl")
    return path


@contextlib.contextmanager
def followon_lock(repo_root: Path | str) -> Iterator[Path]:
    """Acquire exclusive in-process + POSIX ``flock`` on ``.cns-board/.followons.lock``.

    Lock ordering invariant: NEVER hold ``followon_lock`` across ``board_lock``,
    ``epic_lock``, ``chain_lock``, ``decision_ledger_lock``, or ``worktree_lineage_lock``.
    """
    root = _resolve_root(repo_root)
    bdir = root / ".cns-board"
    _assert_safe_dir_or_file(root, bdir, label=".cns-board directory")
    bdir.mkdir(parents=True, exist_ok=True)
    lock_file = bdir / ".followons.lock"
    _assert_safe_dir_or_file(root, lock_file, label=".followons.lock")

    inproc = _inproc_lock_for(lock_file)
    with inproc:
        with lock_file.open("a+", encoding="utf-8") as fh:
            if os.name != "nt":
                try:
                    os.chmod(lock_file, 0o600)
                except OSError:
                    pass
            if _fcntl is not None:
                _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX)
            try:
                yield bdir
            finally:
                if _fcntl is not None:
                    _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)


def _empty_ledger() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "daily_counters": {},
        "overflow_alert": None,
        "items": [],
    }


def _read_ledger_readonly(root: Path) -> dict[str, Any]:
    """Read the follow-on ledger without creating ``.cns-board/`` on read-only calls.

    Preserves legacy ``.eos-board/`` resolution on repositories that have not migrated
    to ``.cns-board/`` yet; uses ``followon_lock`` when ``.cns-board/`` already exists.
    """
    path = _followons_read_path(root)
    if not path.exists():
        return _empty_ledger()
    cns_bdir = root / ".cns-board"
    if cns_bdir.is_dir() and not cns_bdir.is_symlink():
        with followon_lock(root):
            return _load_ledger_unlocked(root)
    return _load_ledger_unlocked(root)


def _load_ledger_unlocked(root: Path) -> dict[str, Any]:
    path = _followons_read_path(root)
    if not path.exists():
        return _empty_ledger()
    if os.name != "nt":
        try:
            mode_bits = stat.S_IMODE(path.stat().st_mode)
            if mode_bits & 0o077:
                os.chmod(path, 0o600)
        except OSError:
            pass
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FollowOnValidationError(f"Failed to read follow-on ledger {path}: {exc}") from exc
    if not raw_text.strip():
        return _empty_ledger()
    try:
        loaded = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise FollowOnValidationError(f"Corrupt JSON in follow-on ledger {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise FollowOnValidationError(
            f"Invalid follow-on ledger format in {path}: expected object, got {type(loaded).__name__}"
        )
    items = loaded.get("items")
    if items is None:
        items = []
    elif not isinstance(items, list):
        raise FollowOnValidationError(
            f"Invalid 'items' in follow-on ledger {path}: expected list, got {type(items).__name__}"
        )
    counters = loaded.get("daily_counters")
    if not isinstance(counters, dict):
        counters = {}
    return {
        "schema_version": int(loaded.get("schema_version") or SCHEMA_VERSION),
        "daily_counters": dict(counters),
        "overflow_alert": loaded.get("overflow_alert"),
        "items": [copy.deepcopy(it) for it in items if isinstance(it, dict)],
    }


def _append_archive_unlocked(root: Path, archived_items: Sequence[dict[str, Any]]) -> None:
    if not archived_items:
        return
    arch_path = _followons_archive_path(root)
    arch_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n"
        for item in archived_items
    ]
    payload = "".join(lines)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(arch_path), flags, 0o600)
    try:
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
    finally:
        if os.name != "nt":
            try:
                os.chmod(arch_path, 0o600)
            except OSError:
                pass


def _prune_closed_ring_unlocked(
    root: Path,
    ledger: dict[str, Any],
    *,
    max_closed_entries: int = MAX_CLOSED_ENTRIES,
) -> list[dict[str, Any]]:
    items = list(ledger.get("items") or [])
    open_items = [it for it in items if str(it.get("status") or "open") == "open"]
    closed_items = [it for it in items if str(it.get("status") or "open") != "open"]
    cap = max(0, int(max_closed_entries))
    if len(closed_items) <= cap:
        return []
    closed_items.sort(
        key=lambda it: (
            str(it.get("resolved_at") or it.get("updated_at") or it.get("created_at") or ""),
            str(it.get("id") or ""),
        )
    )
    overflow_count = len(closed_items) - cap
    to_archive = closed_items[:overflow_count]
    kept_closed = closed_items[overflow_count:]
    _append_archive_unlocked(root, to_archive)
    ledger["items"] = open_items + kept_closed
    return to_archive


def _save_ledger_unlocked(
    root: Path,
    ledger: dict[str, Any],
    *,
    max_closed_entries: int = MAX_CLOSED_ENTRIES,
) -> tuple[Path, list[dict[str, Any]]]:
    archived = _prune_closed_ring_unlocked(root, ledger, max_closed_entries=max_closed_entries)
    out_path = _followons_write_path(root)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "daily_counters": dict(ledger.get("daily_counters") or {}),
        "overflow_alert": ledger.get("overflow_alert"),
        "items": list(ledger.get("items") or []),
    }
    written = atomic_write_json(
        out_path,
        payload,
        indent=2,
        ensure_ascii=False,
        encoding="utf-8",
        mode=0o600,
    )
    if os.name != "nt":
        try:
            os.chmod(written, 0o600)
        except OSError:
            pass
    return written, archived


# ---------------------------------------------------------------------------
# 3. Scrubbing, Normalization, Visibility & Protected-Path Helpers
# ---------------------------------------------------------------------------


def _scrub_text(raw: Any, *, max_chars: int = MAX_TEXT_CHARS, single_line: bool = False) -> str:
    if raw is None:
        return ""
    text = cns_security.sanitize_untrusted_text(str(raw))
    text = cns_secret_patterns.redact_secrets(text)
    text = _HOME_TAIL_RE.sub("[REDACTED]", text)
    try:
        home_str = str(Path.home())
    except Exception:
        home_str = ""
    if home_str and len(home_str) > 1:
        text = text.replace(home_str, "[REDACTED]")
    if single_line:
        text = " ".join(text.splitlines())
    text = text.strip()
    if max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars].rstrip()
    return text


def _normalize_followon_kind(kind: Any) -> str:
    clean = str(kind or "").strip().lower()
    if clean not in FOLLOWON_KINDS:
        raise FollowOnValidationError(
            f"Invalid follow-on kind {kind!r}; expected one of {', '.join(FOLLOWON_KINDS)}"
        )
    return clean


def _normalize_severity(severity: Any, *, default: str = "P2") -> str:
    if severity is None or not str(severity).strip():
        return default
    clean = str(severity).strip().upper()
    if clean not in FOLLOWON_SEVERITIES:
        raise FollowOnValidationError(
            f"Invalid follow-on severity {severity!r}; expected one of {', '.join(FOLLOWON_SEVERITIES)}"
        )
    return clean


def _normalize_visibility(vis: Any, *, default: str = "public") -> str:
    if vis is None or (isinstance(vis, str) and not vis.strip()):
        return default
    norm = cns_privacy.normalize_visibility(vis)
    if norm not in FOLLOWON_VISIBILITIES:
        raise FollowOnValidationError(
            f"Invalid follow-on visibility {vis!r}; expected one of {', '.join(FOLLOWON_VISIBILITIES)}"
        )
    return norm


_LOG = logging.getLogger(__name__)

FAIL_CLOSED_VISIBILITY = "local_private"


def _clamp_visibility_fail_closed(vis: Any, *, context: str, default: str = "public") -> str:
    """Normalize ``vis``; an unrecognized value clamps to ``local_private`` (never ``None``/``public``)."""
    try:
        return _normalize_visibility(vis, default=default)
    except ValueError:
        _LOG.warning(
            "Unrecognized follow-on visibility %r (%s); clamping fail-closed to %r",
            vis,
            context,
            FAIL_CLOSED_VISIBILITY,
        )
        return FAIL_CLOSED_VISIBILITY


def _max_visibility(*values: str | None) -> str:
    best = "public"
    best_rank = 0
    for val in values:
        if not val:
            continue
        norm = _clamp_visibility_fail_closed(val, context="max_visibility")
        rank = _VISIBILITY_RANK.get(norm, 0)
        if rank > best_rank:
            best = norm
            best_rank = rank
    return best


def _min_severity(*values: str | None) -> str:
    best = "P3"
    best_rank = 3
    for val in values:
        if not val:
            continue
        norm = _normalize_severity(val)
        rank = _SEVERITY_RANK.get(norm, 3)
        if rank < best_rank:
            best = norm
            best_rank = rank
    return best


def _normalize_str_seq(raw: Any, *, max_items: int | None = None, max_chars: int = 120) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for it in items:
        clean = _scrub_text(it, max_chars=max_chars, single_line=True)
        if not clean or clean in seen:
            continue
        seen.add(clean)
        out.append(clean)
        if max_items is not None and len(out) >= max_items:
            break
    return out


def _normalize_owns_paths(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        s = str(item or "").strip().replace("\\", "/")
        if not s or "\x00" in s:
            continue
        norm = cns_board.normalize_owned_path(s)
        if not norm or norm.startswith("/") or norm.startswith("~") or ".." in Path(norm).parts:
            continue
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _load_repo_cfg_safe(root: Path) -> dict[str, Any]:
    try:
        cfg = cns_config.load_repo_config(repo_root=root)
        return cfg if isinstance(cfg, dict) else {}
    except cns_config.SwarmCNSConfigError:
        return {}


def _resolve_epic_dir_safe(root: Path, epic_ref: str | Path | None) -> Path | None:
    if not epic_ref or not str(epic_ref).strip():
        return None
    raw = str(epic_ref).strip()
    cand = Path(raw).expanduser()
    if not cand.is_absolute():
        cand = root / cand
    try:
        if (cand / "_cns").is_dir() or (cand / "_eos").is_dir():
            resolved = cand.resolve()
            if resolved.is_relative_to(root.resolve()):
                return resolved
    except OSError:
        pass
    try:
        matched = epic_mod.find_epic_folder(root, raw)
        if matched is not None:
            resolved = matched.resolve()
            if resolved.is_relative_to(root.resolve()):
                return resolved
    except Exception:
        return None
    return None


def _compute_monotonic_visibility(
    root: Path,
    *,
    requested_visibility: str | None = None,
    source_epic: str = "",
    source_stream: str = "",
    owns_paths: Sequence[str] = (),
    tags: Sequence[str] = (),
) -> str:
    vis = _normalize_visibility(requested_visibility, default="public")

    ep_dir = _resolve_epic_dir_safe(root, source_epic)
    if ep_dir is not None:
        if cns_privacy.is_epic_in_private_stream(root, ep_dir):
            vis = _max_visibility(vis, "local_private")

    if source_stream:
        streams = cns_privacy._load_all_configured_streams(root)
        s_low = str(source_stream).strip().lower()
        for st in streams:
            st_id = str(st.get("id") or st.get("name") or "").strip().lower()
            if st_id == s_low:
                if bool(st.get("private", False)):
                    vis = _max_visibility(vis, "local_private")
                elif st.get("visibility") is not None:
                    vis = _max_visibility(
                        vis,
                        _clamp_visibility_fail_closed(st.get("visibility"), context=f"stream {st_id!r}"),
                    )
                break

    policy = cns_privacy.load_privacy_policy(root)
    if cns_privacy.card_matches_private_policy(
        card_meta={"tags": list(tags), "stream": source_stream},
        policy=policy,
        repo_root=root,
        stream_id=source_stream or None,
        tags=list(tags),
    ):
        vis = _max_visibility(vis, "local_private")

    for p in owns_paths:
        norm = p.lstrip("./").lower()
        if norm.startswith((".cns-local/", ".eos-local/", "internal/private/", "internal/founder-private/")):
            vis = _max_visibility(vis, "local_private")
            break
    return vis


def _paths_touch_protected(
    root: Path,
    paths: Sequence[str],
    repo_config: dict[str, Any] | None = None,
) -> bool:
    if not paths:
        return False
    cfg = repo_config if isinstance(repo_config, dict) else _load_repo_cfg_safe(root)
    prot_paths = cns_config.get_protected_paths(cfg)
    holdout_paths = cns_security.get_holdout_paths(cfg)
    for raw_p in paths:
        s = str(raw_p or "").strip()
        if not s:
            continue
        if cns_autopilot_kernel.path_touches_protected_or_holdout(
            s,
            repo_config=cfg,
            protected_paths=prot_paths,
            holdout_paths=holdout_paths,
        ):
            return True
    return False


def _compute_dedup_fingerprint(
    *,
    kind: str,
    title: str,
    source_epic: str,
    source_card: str,
    source_stream: str,
    source_chain: str,
    unblocks_chain: str,
    unblocks_stream: str,
    owns_paths: Sequence[str],
) -> str:
    payload = {
        "kind": str(kind).strip().lower(),
        "title": " ".join(str(title).lower().split()),
        "source_epic": str(source_epic).strip().casefold(),
        "source_card": str(source_card).strip().casefold(),
        "source_stream": str(source_stream).strip().casefold(),
        "source_chain": str(source_chain).strip().casefold(),
        "unblocks_chain": str(unblocks_chain).strip().casefold(),
        "unblocks_stream": str(unblocks_stream).strip().casefold(),
        "owns_paths": sorted(str(p).strip() for p in owns_paths if str(p).strip()),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return f"sha256:{digest}"


def _next_followon_id_unlocked(ledger: dict[str, Any], now_dt: datetime) -> str:
    day = now_dt.strftime("%Y%m%d")
    prefix = f"FO-{day}-"
    counters = ledger.setdefault("daily_counters", {})
    seq = int(counters.get(day) or 0) + 1
    existing_ids = {str(it.get("id") or "") for it in (ledger.get("items") or ())}
    for eid in existing_ids:
        if eid.startswith(prefix):
            tail = eid[len(prefix) :]
            if tail.isdigit():
                seq = max(seq, int(tail, 10) + 1)
    while f"{prefix}{seq:03d}" in existing_ids:
        seq += 1
    counters[day] = seq
    return f"{prefix}{seq:03d}"


def _compute_autopilot_tier(
    *,
    kind: str,
    trust_tier: str,
    touches_protected_path: bool,
) -> str:
    if kind == "decision" or trust_tier != "local_self" or touches_protected_path:
        return "tier_3_human"
    return "tier_2_card"


def _fence_followon_record(item: Mapping[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(dict(item))
    trust = str(out.get("trust_tier") or "local_self")
    if trust == "local_self":
        return out
    author = str(out.get("created_by") or out.get("source_stream") or "runner")
    for field in ("title", "summary", "recommendation"):
        val = out.get(field)
        if isinstance(val, str) and val:
            out[field] = cns_security.fence_untrusted(
                val,
                kind="followon",
                author=author,
                trust_tier=trust,
            )
    opts = out.get("options")
    if isinstance(opts, list) and opts:
        out["options"] = [
            cns_security.fence_untrusted(str(o), kind="followon", author=author, trust_tier=trust)
            for o in opts
            if str(o).strip()
        ]
    out["fenced_untrusted"] = True
    return out


# ---------------------------------------------------------------------------
# 4. Core Ledger CRUD, Extraction & Untrusted Harvester
# ---------------------------------------------------------------------------


def _scope_dir_hash(scope_id: str) -> str:
    return hashlib.sha256(str(scope_id).encode("utf-8")).hexdigest()[:16]


def _scoped_followons_logical_key(scope_id: str) -> str:
    return f".cns-board/scopes/{_scope_dir_hash(scope_id)}/followons.json"


def _followon_effective_scope(item: Mapping[str, Any]) -> str:
    raw = item.get("scope_id")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    vis = str(item.get("visibility") or "public").strip().lower()
    return vis if vis in ("public", "repo_private", "local_private") else "local_private"


def _resolve_followon_registry(root: Path, registry: Any = None) -> Any:
    if registry is not None:
        return registry
    try:
        import cns_storage  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage  # type: ignore[no-redef]
    return cns_storage.StoreRegistry.for_repo(root)


def _load_scoped_ledger_via_provider(
    root: Path,
    scope_id: str,
    *,
    registry: Any = None,
    mount_id: str | None = None,
) -> tuple[Any, Any, dict[str, Any], Any]:
    """Return ``(provider, ref, ledger, expected_version)`` for a non-public scope."""
    try:
        import cns_storage  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage  # type: ignore[no-redef]
    reg = _resolve_followon_registry(root, registry)
    eff_mount = str(mount_id).strip() if mount_id else cns_storage.DEFAULT_MOUNT
    provider = reg.get_provider(eff_mount)
    caps = provider.capabilities()
    ref = cns_storage.ObjRef(
        backend=caps.backend_id,
        mount=eff_mount,
        logical_key=_scoped_followons_logical_key(scope_id),
    )
    writer_viewer = cns_storage.ViewerContext.create(
        viewer_id="followon-writer",
        visible=frozenset({scope_id}),
    )
    try:
        cur = provider.read(ref, viewer=writer_viewer)
    except cns_storage.ArtifactNotFoundError:
        return provider, ref, _empty_ledger(), cns_storage.CREATE_IF_ABSENT
    if not isinstance(cur, cns_storage.Readable):
        raise cns_storage.ArtifactLockedError(
            f"Scoped follow-on ledger {ref.uri} is not readable for writer",
            ref=ref,
            scope_id=scope_id,
            reason="writer_clearance_mismatch",
        )
    raw_text = cur.as_text()
    if not raw_text.strip():
        return provider, ref, _empty_ledger(), cur.version_token
    try:
        loaded = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise FollowOnValidationError(f"Corrupt JSON in scoped follow-on ledger {ref.uri}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise FollowOnValidationError(f"Invalid scoped follow-on ledger format in {ref.uri}")
    items = loaded.get("items")
    counters = loaded.get("daily_counters")
    ledger = {
        "schema_version": int(loaded.get("schema_version") or SCHEMA_VERSION),
        "daily_counters": dict(counters) if isinstance(counters, dict) else {},
        "overflow_alert": loaded.get("overflow_alert"),
        "items": [copy.deepcopy(it) for it in (items if isinstance(items, list) else []) if isinstance(it, dict)],
    }
    return provider, ref, ledger, cur.version_token


def _save_scoped_ledger_via_provider(
    provider: Any,
    ref: Any,
    scope_id: str,
    ledger: dict[str, Any],
    *,
    expected_version: Any,
    max_closed_entries: int = MAX_CLOSED_ENTRIES,
) -> None:
    items = list(ledger.get("items") or [])
    open_items = [it for it in items if str(it.get("status") or "open") == "open"]
    closed_items = [it for it in items if str(it.get("status") or "open") != "open"]
    cap = max(0, int(max_closed_entries))
    if len(closed_items) > cap:
        closed_items.sort(
            key=lambda it: (
                str(it.get("resolved_at") or it.get("updated_at") or it.get("created_at") or ""),
                str(it.get("id") or ""),
            )
        )
        closed_items = closed_items[len(closed_items) - cap :]
    payload = {
        "schema_version": SCHEMA_VERSION,
        "scope_id": scope_id,
        "daily_counters": dict(ledger.get("daily_counters") or {}),
        "overflow_alert": ledger.get("overflow_alert"),
        "items": open_items + closed_items,
    }
    provider.write_cas(
        ref,
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        expected_version=expected_version,
        scope_id=scope_id,
        mode=0o600,
    )


def _read_scoped_followon_entries(
    root: Path,
    *,
    viewer: Any,
    registry: Any = None,
) -> list[tuple[Any, Any, str, dict[str, Any], str]]:
    """Return ``[(provider, ref, scope_id, ledger, version_token), ...]`` visible to ``viewer``."""
    try:
        import cns_storage  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage  # type: ignore[no-redef]
    non_public = [s for s in viewer.visible if s != cns_storage.SCOPE_PUBLIC]
    if not non_public:
        return []
    if registry is None and not cns_board._has_configured_storage_mounts(root):
        scopes_dir = cns_board.board_dir(root) / "scopes"
        if not scopes_dir.exists() or scopes_dir.is_symlink():
            return []
    reg = _resolve_followon_registry(root, registry)
    out: list[tuple[Any, Any, str, dict[str, Any], str]] = []
    for mid in reg.list_mounts():
        provider = reg.get_provider(mid)
        try:
            refs = provider.list_refs(".cns-board/scopes", viewer=viewer, recursive=True)
        except Exception:
            continue
        for ent in refs:
            if not ent.ref.logical_key.endswith("/followons.json"):
                continue
            if not viewer.can_see(ent.scope_id):
                continue
            try:
                res = provider.read(ent.ref, viewer=viewer)
            except Exception:
                continue
            if not isinstance(res, cns_storage.Readable):
                continue
            try:
                loaded = json.loads(res.as_text())
            except json.JSONDecodeError:
                continue
            if not isinstance(loaded, dict):
                continue
            items = loaded.get("items")
            counters = loaded.get("daily_counters")
            ledger = {
                "schema_version": int(loaded.get("schema_version") or SCHEMA_VERSION),
                "daily_counters": dict(counters) if isinstance(counters, dict) else {},
                "overflow_alert": loaded.get("overflow_alert"),
                "items": [copy.deepcopy(it) for it in (items if isinstance(items, list) else []) if isinstance(it, dict)],
            }
            rec_scope = str(loaded.get("scope_id") or ent.scope_id).strip() or ent.scope_id
            if not viewer.can_see(rec_scope):
                continue
            out.append((provider, ent.ref, rec_scope, ledger, res.version_token))
    return out


def _effective_followon_viewer(
    *,
    viewer: Any = None,
    exclude_private: bool = False,
) -> Any:
    try:
        import cns_storage  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage  # type: ignore[no-redef]
    if viewer is not None:
        return viewer.restrict(["public"]) if exclude_private else viewer
    if exclude_private:
        return cns_storage.ViewerContext.public_only()
    return cns_storage.ViewerContext.local_cli()


def add_followon(
    repo_root: Path | str,
    *,
    kind: str,
    title: str,
    summary: str = "",
    severity: str = "P2",
    recommendation: str = "",
    options: Sequence[str] = (),
    source_epic: str = "",
    source_card: str = "",
    source_stream: str = "",
    source_swarm: str = "",
    source_chain: str = "",
    source_run_id: str = "",
    created_by: str = "",
    visibility: str | None = None,
    trust_tier: str = "local_self",
    owns_paths: Sequence[str] = (),
    tags: Sequence[str] = (),
    unblocks_chain: str = "",
    unblocks_stream: str = "",
    stream_owns_paths: Sequence[str] = (),
    worktree_diff_paths: Sequence[str] = (),
    max_open_entries: int = MAX_OPEN_ENTRIES,
    max_closed_entries: int = MAX_CLOSED_ENTRIES,
    scope_id: str | None = None,
    registry: Any = None,
    mount_id: str | None = None,
) -> dict[str, Any]:
    """Create or deduplicate a structured follow-on in ``0o600 .cns-board/followons.json``."""
    root = _resolve_root(repo_root)
    norm_kind = _normalize_followon_kind(kind)
    norm_sev = _normalize_severity(severity, default="P2")
    norm_trust = str(trust_tier or "local_self").strip().lower()
    if norm_trust not in FOLLOWON_TRUST_TIERS:
        raise FollowOnValidationError(
            f"Invalid trust_tier {trust_tier!r}; expected one of {', '.join(FOLLOWON_TRUST_TIERS)}"
        )

    clean_title = _scrub_text(title, max_chars=MAX_TITLE_CHARS, single_line=True)
    if not clean_title:
        raise FollowOnValidationError("Follow-on title must not be empty")
    clean_summary = _scrub_text(summary, max_chars=MAX_TEXT_CHARS, single_line=False)
    clean_rec = _scrub_text(recommendation, max_chars=MAX_TEXT_CHARS, single_line=False)
    clean_opts = _normalize_str_seq(options, max_items=MAX_OPTIONS, max_chars=MAX_OPTION_CHARS)
    clean_tags = _normalize_str_seq(tags, max_items=24, max_chars=64)
    clean_owns = _normalize_owns_paths(owns_paths)
    clean_stream_owns = _normalize_owns_paths(stream_owns_paths)
    clean_diff_paths = _normalize_owns_paths(worktree_diff_paths)

    clean_src_epic = _scrub_text(source_epic, max_chars=128, single_line=True)
    clean_src_card = _scrub_text(source_card, max_chars=64, single_line=True)
    clean_src_stream = _scrub_text(source_stream, max_chars=128, single_line=True)
    clean_src_swarm = _scrub_text(source_swarm, max_chars=128, single_line=True)
    clean_src_chain = _scrub_text(source_chain, max_chars=128, single_line=True)
    clean_src_run_id = _scrub_text(source_run_id, max_chars=128, single_line=True)
    clean_created_by = _scrub_text(created_by or "agent", max_chars=128, single_line=True) or "agent"
    clean_unblocks_chain = _scrub_text(unblocks_chain, max_chars=128, single_line=True)
    clean_unblocks_stream = _scrub_text(unblocks_stream, max_chars=128, single_line=True)

    eff_vis = _compute_monotonic_visibility(
        root,
        requested_visibility=visibility,
        source_epic=clean_src_epic,
        source_stream=clean_src_stream,
        owns_paths=clean_owns,
        tags=clean_tags,
    )

    cfg = _load_repo_cfg_safe(root)
    blast_paths = list(dict.fromkeys([*clean_owns, *clean_stream_owns, *clean_diff_paths]))
    touches_protected = _paths_touch_protected(root, blast_paths, cfg)
    autopilot_tier = _compute_autopilot_tier(
        kind=norm_kind,
        trust_tier=norm_trust,
        touches_protected_path=touches_protected,
    )

    fingerprint = _compute_dedup_fingerprint(
        kind=norm_kind,
        title=clean_title,
        source_epic=clean_src_epic,
        source_card=clean_src_card,
        source_stream=clean_src_stream,
        source_chain=clean_src_chain,
        unblocks_chain=clean_unblocks_chain,
        unblocks_stream=clean_unblocks_stream,
        owns_paths=clean_owns,
    )

    now_dt = _utc_now()
    now_iso = _utc_iso(now_dt)
    open_cap = max(1, int(max_open_entries))

    eff_scope = eff_vis
    if scope_id is not None:
        try:
            import cns_storage  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover
            from . import cns_storage  # type: ignore[no-redef]
        req_scope = cns_storage.validate_scope_id(str(scope_id).strip())
        # Monotonic clamp: never allow scope_id to downgrade visibility/scope ceiling.
        if eff_vis == "local_private" and req_scope in ("public", "repo_private"):
            eff_scope = "local_private"
        elif eff_vis == "repo_private" and req_scope == "public":
            eff_scope = "repo_private"
        else:
            eff_scope = req_scope
            if eff_scope != "public" and eff_vis == "public":
                eff_vis = "local_private"

    def _apply_to_ledger(ledger: dict[str, Any]) -> tuple[dict[str, Any], bool, str | None]:
        items = ledger["items"]
        for existing in items:
            if (
                str(existing.get("status") or "open") == "open"
                and str(existing.get("dedup_fingerprint") or "") == fingerprint
            ):
                existing["seen_count"] = int(existing.get("seen_count") or 1) + 1
                existing["updated_at"] = now_iso
                existing["severity"] = _min_severity(existing.get("severity"), norm_sev)
                existing["visibility"] = _max_visibility(existing.get("visibility"), eff_vis)
                if eff_scope != "public":
                    existing["scope_id"] = eff_scope
                existing["owns_paths"] = list(
                    dict.fromkeys([*(existing.get("owns_paths") or ()), *clean_owns])
                )
                existing["tags"] = list(
                    dict.fromkeys([*(existing.get("tags") or ()), *clean_tags])
                )
                if touches_protected:
                    existing["touches_protected_path"] = True
                if existing.get("trust_tier") != "local_self" or norm_trust != "local_self":
                    if norm_trust != "local_self" and existing.get("trust_tier") == "local_self":
                        existing["trust_tier"] = norm_trust
                existing["autopilot_tier"] = _compute_autopilot_tier(
                    kind=str(existing.get("kind") or norm_kind),
                    trust_tier=str(existing.get("trust_tier") or norm_trust),
                    touches_protected_path=bool(existing.get("touches_protected_path")),
                )
                if clean_summary and not existing.get("summary"):
                    existing["summary"] = clean_summary
                if clean_rec and not existing.get("recommendation"):
                    existing["recommendation"] = clean_rec
                if clean_opts and not existing.get("options"):
                    existing["options"] = clean_opts
                if clean_src_run_id:
                    existing["last_seen_run_id"] = clean_src_run_id
                return (
                    {"ok": True, "deduplicated": True, "followon": copy.deepcopy(existing)},
                    False,
                    None,
                )

        open_count = sum(1 for it in items if str(it.get("status") or "open") == "open")
        if open_count >= open_cap:
            alert_msg = (
                f"Follow-on ledger open entry cap ({open_cap}) reached; "
                "resolve, promote, defer, or drop open items before adding new entries."
            )
            ledger["overflow_alert"] = {
                "code": "max_open_entries_reached",
                "cap": open_cap,
                "open_count": open_count,
                "at": now_iso,
                "message": alert_msg,
            }
            return ({}, True, alert_msg)

        if eff_scope != "public":
            day = now_dt.strftime("%Y%m%d")
            existing_ids = {str(it.get("id") or "") for it in items}
            fid = f"FO-{day}-{100000 + secrets.randbelow(900000):06d}"
            while fid in existing_ids:
                fid = f"FO-{day}-{100000 + secrets.randbelow(900000):06d}"
        else:
            fid = _next_followon_id_unlocked(ledger, now_dt)
        record: dict[str, Any] = {
            "id": fid,
            "schema_version": SCHEMA_VERSION,
            "kind": norm_kind,
            "severity": norm_sev,
            "status": "open",
            "title": clean_title,
            "summary": clean_summary,
            "recommendation": clean_rec,
            "options": clean_opts,
            "source_epic": clean_src_epic,
            "source_card": clean_src_card,
            "source_stream": clean_src_stream,
            "source_swarm": clean_src_swarm,
            "source_chain": clean_src_chain,
            "source_run_id": clean_src_run_id,
            "created_by": clean_created_by,
            "created_at": now_iso,
            "updated_at": now_iso,
            "seen_count": 1,
            "visibility": eff_vis,
            "trust_tier": norm_trust,
            "owns_paths": clean_owns,
            "touches_protected_path": bool(touches_protected),
            "tags": clean_tags,
            "autopilot_tier": autopilot_tier,
            "unblocks_chain": clean_unblocks_chain,
            "unblocks_stream": clean_unblocks_stream,
            "resolution": None,
            "resolved_by": None,
            "resolved_via": None,
            "resolved_at": None,
            "promoted_card_ref": None,
            "decision_id": None,
            "dedup_fingerprint": fingerprint,
        }
        if eff_scope != "public":
            record["scope_id"] = eff_scope
        items.append(record)
        ledger["overflow_alert"] = None
        return (
            {"ok": True, "deduplicated": False, "followon": copy.deepcopy(record)},
            False,
            None,
        )

    if eff_scope != "public":
        try:
            import cns_storage  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover
            from . import cns_storage  # type: ignore[no-redef]
        for _attempt in range(8):
            provider, ref, ledger, expected_ver = _load_scoped_ledger_via_provider(
                root, eff_scope, registry=registry, mount_id=mount_id
            )
            result, overflowed, alert_msg = _apply_to_ledger(ledger)
            try:
                _save_scoped_ledger_via_provider(
                    provider,
                    ref,
                    eff_scope,
                    ledger,
                    expected_version=expected_ver,
                    max_closed_entries=max_closed_entries,
                )
            except cns_storage.VersionConflictError:
                continue
            if overflowed and alert_msg is not None:
                warnings.warn(alert_msg, RuntimeWarning, stacklevel=2)
                raise FollowOnOverflowError(alert_msg)
            return result
        raise FollowOnValidationError(
            f"Failed to persist scoped follow-on after CAS retries (scope={eff_scope!r})"
        )

    with followon_lock(root):
        ledger = _load_ledger_unlocked(root)
        result, overflowed, alert_msg = _apply_to_ledger(ledger)
        _save_ledger_unlocked(root, ledger, max_closed_entries=max_closed_entries)
        if overflowed and alert_msg is not None:
            warnings.warn(alert_msg, RuntimeWarning, stacklevel=2)
            raise FollowOnOverflowError(alert_msg)
        return result


def _extract_fenced_followons(raw_str: str) -> list[dict[str, Any]]:
    extracted: list[dict[str, Any]] = []
    for match in _FENCE_BLOCK_RE.finditer(raw_str):
        block = match.group(1).strip()
        if not block:
            continue
        try:
            parsed = json.loads(block)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, list):
            for entry in parsed:
                if isinstance(entry, dict):
                    extracted.append(dict(entry))
        elif isinstance(parsed, dict):
            nested = parsed.get("followons")
            if isinstance(nested, list):
                for entry in nested:
                    if isinstance(entry, dict):
                        extracted.append(dict(entry))
            else:
                extracted.append(dict(parsed))
    return extracted


def extract_followons_from_stdout(
    text: str,
    max_bytes: int = DEFAULT_EXTRACT_MAX_BYTES,
) -> list[dict[str, Any]]:
    """Extract structured follow-on objects from fenced ``cns-followons`` blocks in bounded stdout tail."""
    if not text:
        return []
    raw_str = str(text)
    cap_bytes = max(1, int(max_bytes))
    encoded = raw_str.encode("utf-8", errors="ignore")
    if len(encoded) > cap_bytes:
        raw_str = encoded[-cap_bytes:].decode("utf-8", errors="ignore")
    out: list[dict[str, Any]] = []
    for entry in _extract_fenced_followons(raw_str):
        raw_title = str(entry.get("title") or entry.get("text") or "").strip()
        if raw_title and (_is_noop_followon_text(raw_title) or _is_already_filed_bullet(raw_title)):
            continue
        out.append(entry)
    return out


def _infer_kind_from_label(label: str) -> str | None:
    low = label.strip().lower()
    if not low:
        return None
    if any(tok in low for tok in ("bug", "defect", "regression")):
        return "bug"
    if "decision" in low:
        return "decision"
    if "explicit" in low:
        return "explicit"
    if "implied" in low:
        return "implied"
    return None


def _is_noop_followon_text(text: str) -> bool:
    clean = " ".join(str(text or "").strip().split())
    if not clean:
        return True
    if any(pat.match(clean) for pat in _NOOP_PATTERNS):
        return True
    stripped_status = re.sub(r"^(?:git\s+status|status)\s*:\s*", "", clean, flags=re.IGNORECASE).strip()
    if stripped_status and stripped_status != clean:
        return any(pat.match(stripped_status) for pat in _NOOP_PATTERNS)
    return False


def _is_already_filed_bullet(raw: str) -> bool:
    s = str(raw or "").strip()
    if not s:
        return True
    if _LEADING_FO_ID_RE.match(s) or _LEADING_CARD_ID_RE.match(s):
        return True
    if _FO_SUMMARY_BULLET_RE.match(s):
        return True
    if _OTHER_REPO_REPORT_ONLY_RE.search(s):
        return True
    return bool(_FILED_REF_RE.search(s))


def _collect_open_card_ids(repo_root: Path) -> set[str]:
    """Collect uppercase open card IDs (``CARD`` and ``EPIC/CARD``) via the active Storage SPI provider."""
    open_ids: set[str] = set()
    try:
        import cns_storage as _cs  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage as _cs  # type: ignore[no-redef]
    try:
        provider = _cs.StoreRegistry.for_repo(repo_root).get_provider()
        viewer = _cs.ViewerContext.from_exclude_private(False)
        refs = []
        for pfx in ("specs", "internal/private", ".cns-local", ".eos-local", "_cns/work", "_eos/work"):
            try:
                refs.extend(provider.list_refs(pfx, viewer=viewer, recursive=True))
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001 — best-effort harvest dedup filter
        return open_ids
    for entry in refs:
        obj_ref = getattr(entry, "ref", entry)
        rel = str(getattr(obj_ref, "logical_key", obj_ref) or "").replace("\\", "/")
        if not rel.lower().endswith(".md"):
            continue
        parts = rel.split("/")
        if len(parts) < 3 or parts[-2] != "work" or parts[-3] not in ("_cns", "_eos"):
            continue
        cid_upper = Path(parts[-1]).stem.upper()
        epic_upper = parts[-4].upper() if len(parts) >= 4 else repo_root.name.upper()
        try:
            raw_res = provider.read(obj_ref, viewer=viewer)
            unwrapped = _cs.unwrap_readable(raw_res)
            head = unwrapped.as_text()[:1024]
        except Exception:  # noqa: BLE001 — locked/unreadable card stays safe
            continue
        m = _CARD_FRONTMATTER_STATUS_RE.search(head)
        status = m.group(1).strip().lower() if m else "todo"
        if status not in _CLOSED_CARD_STATUSES:
            open_ids.add(cid_upper)
            if epic_upper:
                open_ids.add(f"{epic_upper}/{cid_upper}")
    return open_ids


def _title_references_open_card(title: str, open_card_ids: set[str]) -> bool:
    if not open_card_ids or not title:
        return False
    for m in _CARD_ID_MENTION_RE.finditer(title):
        ep_prefix = (m.group(1) or "").upper()
        cid = m.group(2).upper()
        if ep_prefix:
            if f"{ep_prefix}/{cid}" in open_card_ids:
                return True
        elif cid in open_card_ids:
            return True
    return False


def _parse_markdown_followon_bullet(
    raw_text: str,
    extra_lines: Sequence[str] = (),
    *,
    section_kind_hint: str | None = None,
) -> dict[str, Any] | None:
    text = str(raw_text or "").strip()
    if not text:
        return None
    if re.match(r"^\[[xX]\]\s+", text):
        return None
    text = re.sub(r"^\[ \]\s+", "", text).strip()
    if _is_already_filed_bullet(text):
        return None

    # Strip leading sub-item markers like (a), (b), (1).
    text = re.sub(r"^\([a-z0-9]{1,3}\)\s+", "", text, flags=re.IGNORECASE).strip()

    inferred_kind: str | None = section_kind_hint
    inferred_sev = "P2"

    for _ in range(4):
        if not text:
            break
        m_sub = re.match(r"^\*\*\([a-z0-9]{1,3}\)\*\*\s*(.+)$", text, flags=re.IGNORECASE)
        if m_sub:
            text = m_sub.group(1).strip()
            continue

        m_sev = _SEVERITY_TAG_RE.match(text)
        if m_sev:
            inferred_sev = m_sev.group(1).upper()
            text = m_sev.group(2).strip()
            continue

        m_brk = _BRACKET_KIND_RE.match(text)
        if m_brk:
            tok = m_brk.group(1).lower()
            if tok.startswith("p"):
                inferred_sev = tok.upper()
            else:
                inferred_kind = tok
            text = m_brk.group(2).strip()
            continue

        m_bold = _BOLD_COLON_INSIDE_RE.match(text) or _BOLD_COLON_OUTSIDE_RE.match(text)
        if m_bold:
            label = m_bold.group(1).strip()
            rest = m_bold.group(2).strip()
            lbl_kind = _infer_kind_from_label(label)
            if lbl_kind is not None and inferred_kind is None:
                inferred_kind = lbl_kind
            if _LABEL_PREFIX_RE.match(label):
                text = rest
                continue
            text = f"{label}: {rest}"
            break

        m_plain = _PLAIN_KIND_COLON_RE.match(text)
        if m_plain:
            lbl_kind = _infer_kind_from_label(m_plain.group(1))
            if lbl_kind is not None and inferred_kind is None:
                inferred_kind = lbl_kind
            text = m_plain.group(2).strip()
            continue

        break

    # Unwrap pure outer **bold** if entire title was bolded.
    if text.startswith("**") and text.endswith("**") and text.count("**") == 2:
        text = text[2:-2].strip()

    if text.endswith(":") and "://" not in text[-6:]:
        text = text[:-1].strip()

    if _is_already_filed_bullet(text) or _is_noop_followon_text(text):
        return None

    if inferred_kind is None:
        low_title = text.lower()
        if re.search(r"\b(?:pre-existing\s+bug|bug\s+fix)\b", low_title) or re.match(
            r"^(?:fix\s+bug|bug\b|regression\s*:)", low_title
        ):
            inferred_kind = "bug"
        elif re.match(r"^(?:decide|decision|choose\s+whether)\b", low_title):
            inferred_kind = "decision"
        else:
            inferred_kind = "implied"

    summary_lines = [ln.strip() for ln in extra_lines if ln and ln.strip() and not _is_already_filed_bullet(ln)]
    summary = "\n".join(summary_lines).strip()
    return {
        "kind": inferred_kind,
        "severity": inferred_sev,
        "title": text,
        "summary": summary,
    }


def extract_followons_from_text(text: str) -> list[dict[str, Any]]:
    """Extract follow-ons from fenced ``cns-followons`` blocks and markdown ``## Follow-on tasks`` sections."""
    if not text:
        return []
    raw_str = str(text)
    items: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    for entry in _extract_fenced_followons(raw_str):
        raw_title = str(entry.get("title") or entry.get("text") or "").strip()
        if not raw_title or _is_noop_followon_text(raw_title) or _is_already_filed_bullet(raw_title):
            continue
        raw_kind = str(entry.get("kind") or "implied").strip().lower()
        norm_kind = raw_kind if raw_kind in FOLLOWON_KINDS else "implied"
        raw_sev = str(entry.get("severity") or "P2").strip().upper()
        norm_sev = raw_sev if raw_sev in FOLLOWON_SEVERITIES else "P2"
        clean_entry = dict(entry)
        clean_entry["kind"] = norm_kind
        clean_entry["severity"] = norm_sev
        clean_entry["title"] = raw_title
        clean_entry["_from_fence"] = True
        norm_key = " ".join(raw_title.lower().split())
        if norm_key not in seen_titles:
            seen_titles.add(norm_key)
            items.append(clean_entry)

    in_fence = False
    fence_char = ""
    fence_len = 0
    in_section = False
    section_level = 0
    section_kind_hint: str | None = None
    base_indent: int | None = None
    current_bullet: dict[str, Any] | None = None

    def _flush_bullet() -> None:
        nonlocal current_bullet
        if current_bullet is None:
            return
        parsed = _parse_markdown_followon_bullet(
            current_bullet["raw"],
            current_bullet["extra"],
            section_kind_hint=current_bullet["hint"],
        )
        current_bullet = None
        if parsed is None:
            return
        norm_key = " ".join(parsed["title"].lower().split())
        if norm_key and norm_key not in seen_titles:
            seen_titles.add(norm_key)
            items.append(parsed)

    for line in raw_str.splitlines():
        fm = _FENCE_LINE_RE.match(line)
        if fm:
            marker = fm.group(1)
            trailing = fm.group(2).strip()
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not trailing:
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
        if in_fence:
            continue

        hm = _HEADING_LINE_RE.match(line)
        if hm:
            level = len(hm.group(1))
            htext = hm.group(2).strip()
            if _FOLLOWON_SECTION_HEADING_RE.match(htext):
                _flush_bullet()
                in_section = True
                section_level = level
                section_kind_hint = None
                base_indent = None
                continue
            if in_section:
                _flush_bullet()
                if level <= section_level:
                    in_section = False
                    section_level = 0
                    section_kind_hint = None
                    base_indent = None
                else:
                    section_kind_hint = _infer_kind_from_label(htext)
                    base_indent = None
            continue

        if not in_section:
            continue

        bm = _BULLET_LINE_RE.match(line)
        if bm:
            indent = len(bm.group(1).expandtabs(2))
            body = bm.group(2)
            if base_indent is None:
                base_indent = indent
            if indent <= base_indent + 1:
                _flush_bullet()
                current_bullet = {
                    "raw": body,
                    "extra": [],
                    "hint": section_kind_hint,
                }
            elif current_bullet is not None:
                sub_clean = body.strip()
                if sub_clean:
                    current_bullet["extra"].append(sub_clean)
            continue

        stripped = line.strip()
        if not stripped:
            continue

        if current_bullet is not None:
            if line.startswith((" ", "\t")):
                current_bullet["extra"].append(stripped)
            else:
                _flush_bullet()

    _flush_bullet()
    return items


_SEVERITY_RANK: dict[str, int] = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def classify_and_dedup_followons_with_decisions(
    candidates: Sequence[Mapping[str, Any]],
    open_followons: Sequence[Mapping[str, Any]] = (),
    *,
    scope_id: str = "public",
    engine: Any | None = None,
    repo_root: Path | str | None = None,
    policy_ctx: Mapping[str, Any] | None = None,
    shadow_mode: bool = True,
    max_egress_rank: str = "any",
    dup_threshold: float = 0.75,
    min_confidence: float = 0.65,
    kill_switch_clear: bool = True,
    budget_ok: bool = True,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Shadow-first batched semantic dedup + ``kind``/``severity`` tagger (``escalate_or_tag_only``).

    Never suppresses, drops, archives, or downgrades any candidate severity, and
    leaves ``evaluate_followon_triage_gate`` 100% deterministic NEVER-AI.
    """
    cand_list = [dict(c) for c in (candidates or ()) if isinstance(c, Mapping)]
    open_list = [dict(o) for o in (open_followons or ()) if isinstance(o, Mapping)]
    norm_scope = str(scope_id or "local_private").strip().lower()

    if not cand_list:
        return {
            "ok": True,
            "action_mode": "escalate_or_tag_only",
            "shadow_mode": bool(shadow_mode),
            "advisory_only": True,
            "trust_tier": cns_decisions.DECISION_TRUST_TIER,
            "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
            "gate_verdict": "shadow_log_only" if shadow_mode else "allow_advisory_pass",
            "provider": "deterministic_fallback",
            "model": "offline-fallback",
            "items": [],
            "cost_usd": 0.0,
            "output_tokens": 0,
            "skipped_reason": "no_candidates",
        }

    eff_engine = engine if engine is not None else cns_decisions.DeterministicFallbackEngine()
    is_loopback = cns_decisions.is_loopback_engine(eff_engine)
    ctx = dict(policy_ctx) if isinstance(policy_ctx, Mapping) else {}
    egress_ok, eff_rank, egress_reason = cns_decisions.check_privacy_egress(
        norm_scope,
        ctx,
        max_egress_rank=max_egress_rank,
        contains_free_text_external=False,
        provider_is_loopback=is_loopback,
    )

    if not egress_ok or not kill_switch_clear or not budget_ok:
        gate_v = cns_decisions.evaluate_decision_gate(
            det_verdict="allow",
            kill_switch_clear=kill_switch_clear,
            privacy_egress_ok=egress_ok,
            budget_ok=budget_ok,
            engine_ok=False,
            calibrated_ok=False,
            shadow_mode=shadow_mode,
            band="abstain",
            confidence_ok=False,
            action_is_autonomous=False,
        )
        reason = (
            "kill_switch_blocked"
            if not kill_switch_clear
            else (egress_reason if not egress_ok else "budget_exhausted")
        )
        return {
            "ok": bool(shadow_mode) and not gate_v.startswith("deny_"),
            "action_mode": "escalate_or_tag_only",
            "shadow_mode": bool(shadow_mode),
            "advisory_only": True,
            "trust_tier": cns_decisions.DECISION_TRUST_TIER,
            "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
            "egress_rank": eff_rank,
            "gate_verdict": gate_v,
            "provider": str(getattr(eff_engine, "provider", "unknown")),
            "model": str(getattr(eff_engine, "model", "unknown")),
            "items": [
                {
                    **c,
                    "suppressed": False,
                    "advisory_tags": {},
                }
                for c in cand_list
            ],
            "cost_usd": 0.0,
            "output_tokens": 0,
            "skipped_reason": reason,
        }

    # Build at most 3 questions per candidate (kind, severity, optional dedup) within 1,000-Q cap.
    q_per_item = 3 if open_list else 2
    max_items = max(1, cns_decisions.DECISION_MAX_QUESTIONS // q_per_item)
    batch = cand_list[:max_items]

    kind_criteria = {k: f"Follow-on category: {k}" for k in FOLLOWON_KINDS}
    sev_criteria = {s: f"Priority severity: {s}" for s in FOLLOWON_SEVERITIES}

    context_lines: list[str] = ["CANDIDATES:"]
    questions: list[cns_decisions.DecisionQuestion] = []
    for idx, cand in enumerate(batch):
        title = str(cand.get("title") or "").strip()
        summary = str(cand.get("summary") or "").strip()
        context_lines.append(f"[C{idx}] {title}" + (f" :: {summary}" if summary else ""))
        questions.append(
            cns_decisions.ChoiceQuestion(
                id=f"kind_{idx}",
                instructions=f"Classify the follow-on kind for candidate [C{idx}].",
                criteria=kind_criteria,
            )
        )
        questions.append(
            cns_decisions.ChoiceQuestion(
                id=f"sev_{idx}",
                instructions=f"Classify the severity for candidate [C{idx}].",
                criteria=sev_criteria,
            )
        )
        if open_list:
            questions.append(
                cns_decisions.NoulQuestion(
                    id=f"dup_{idx}",
                    instructions=(
                        f"Is candidate [C{idx}] semantically a duplicate of any item in OPEN_FOLLOWONS?"
                    ),
                )
            )

    if open_list:
        context_lines.append("OPEN_FOLLOWONS:")
        for oidx, item in enumerate(open_list[:200]):
            oid = str(item.get("id") or f"open_{oidx}").strip()
            otitle = str(item.get("title") or "").strip()
            context_lines.append(f"[O{oidx}] {oid}: {otitle}")

    eff_timeout = (
        float(timeout_s)
        if timeout_s is not None
        else cns_decisions.DECISION_BATCH_TIMEOUT_S
    )
    res = cns_decisions.dispatch_decision_safely(
        eff_engine,
        "\n".join(context_lines),
        questions,
        scope_id=norm_scope,
        policy_ctx=ctx,
        max_egress_rank=eff_rank,
        contains_free_text_external=False,
        timeout_s=eff_timeout,
        kind="followon_harvest",
    )

    tagged_items: list[dict[str, Any]] = []
    any_dup = False
    all_conf_ok = bool(res.ok and res.answers)
    for idx, cand in enumerate(cand_list):
        existing_sev = str(cand.get("severity") or "P2").strip().upper()
        if existing_sev not in _SEVERITY_RANK:
            existing_sev = "P2"
        existing_kind = str(cand.get("kind") or "implied").strip().lower()
        if existing_kind not in FOLLOWON_KINDS:
            existing_kind = "implied"

        tags: dict[str, Any] = {}
        if idx < len(batch) and res.ok:
            kind_ans = res.answers.get(f"kind_{idx}")
            if isinstance(kind_ans, cns_decisions.ChoiceAnswer):
                if kind_ans.confidence < float(min_confidence):
                    all_conf_ok = False
                elif kind_ans.choice in FOLLOWON_KINDS:
                    tags["suggested_kind"] = kind_ans.choice
                    tags["kind_confidence"] = round(kind_ans.confidence, 6)
            sev_ans = res.answers.get(f"sev_{idx}")
            if isinstance(sev_ans, cns_decisions.ChoiceAnswer):
                if sev_ans.confidence < float(min_confidence):
                    all_conf_ok = False
                elif sev_ans.choice in _SEVERITY_RANK:
                    # Strictly monotonic: never suggest downgrading an explicit higher severity.
                    tags["suggested_severity"] = sev_ans.choice
                    tags["severity_confidence"] = round(sev_ans.confidence, 6)
                    if _SEVERITY_RANK[sev_ans.choice] < _SEVERITY_RANK[existing_sev]:
                        tags["escalated_severity"] = sev_ans.choice
            if open_list:
                dup_ans = res.answers.get(f"dup_{idx}")
                if isinstance(dup_ans, cns_decisions.NoulAnswer):
                    if dup_ans.confidence < float(min_confidence):
                        all_conf_ok = False
                    tags["semantic_dup_probability"] = round(dup_ans.noul, 6)
                    tags["dup_confidence"] = round(dup_ans.confidence, 6)
                    if res.calibrated and dup_ans.confidence >= float(min_confidence) and dup_ans.noul >= float(dup_threshold):
                        tags["is_duplicate_candidate"] = True
                        any_dup = True

        # Strictly escalate_or_tag_only: preserve every item unsuppressed with original fields intact.
        tagged_items.append(
            {
                **cand,
                "kind": existing_kind,
                "severity": existing_sev,
                "suppressed": False,
                "advisory_tags": tags,
                "trust_tier": cns_decisions.DECISION_TRUST_TIER,
                "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
            }
        )

    band = "abstain" if not res.ok else ("hold" if any_dup else "pass")
    gate_v = cns_decisions.evaluate_decision_gate(
        det_verdict="allow",
        kill_switch_clear=kill_switch_clear,
        privacy_egress_ok=egress_ok,
        budget_ok=budget_ok,
        engine_ok=res.ok,
        calibrated_ok=res.calibrated,
        shadow_mode=shadow_mode,
        band=band,
        confidence_ok=all_conf_ok,
        action_is_autonomous=False,
    )

    if shadow_mode and repo_root is not None:
        cns_decisions.write_shadow_record(
            repo_root,
            res,
            seam="followon_harvest",
            gate_verdict=gate_v,
        )

    return {
        "ok": (not gate_v.startswith("deny_")) if shadow_mode else bool(res.ok),
        "action_mode": "escalate_or_tag_only",
        "shadow_mode": bool(shadow_mode),
        "advisory_only": True,
        "trust_tier": cns_decisions.DECISION_TRUST_TIER,
        "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
        "egress_rank": eff_rank,
        "gate_verdict": gate_v,
        "provider": res.provider,
        "model": res.model,
        "calibrated": bool(res.calibrated),
        "status": res.status,
        "items": tagged_items,
        "duplicate_candidates_flagged": sum(
            1 for it in tagged_items if it.get("advisory_tags", {}).get("is_duplicate_candidate")
        ),
        "cost_usd": float(res.cost_usd),
        "input_tokens": int(res.input_tokens),
        "output_tokens": 0,
        "input_sha256": res.input_sha256,
        "questions_sha256": res.questions_sha256,
    }


def compute_harvest_key(source_session: str, title: str) -> str:
    """Return deterministic 24-hex SHA-256 harvest fingerprint for ``(source_session, normalized_title)``."""
    clean_session = str(source_session or "").strip()
    norm_title = " ".join(str(title or "").lower().split())
    return hashlib.sha256(f"{clean_session}|{norm_title}".encode("utf-8")).hexdigest()[:24]


def harvest_followons_from_text(
    repo_root: Path | str,
    text: str,
    *,
    source_session: str = "",
    source_agent: str = "",
    source_epic: str | None = None,
    source_card: str | None = None,
    source_stream: str | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Extract and idempotently ingest follow-on tasks from interactive chat/transcript text."""
    extracted = extract_followons_from_text(text)
    if not extracted:
        return {"ok": True, "added": 0, "skipped_duplicate": 0, "items": []}

    root = _resolve_root(repo_root)
    clean_session = _scrub_text(source_session, max_chars=128, single_line=True)
    clean_agent = _scrub_text(source_agent or "harvester", max_chars=128, single_line=True) or "harvester"
    clean_src_epic = _scrub_text(source_epic or "", max_chars=128, single_line=True)
    clean_src_card = _scrub_text(source_card or "", max_chars=64, single_line=True)
    clean_src_stream = _scrub_text(source_stream or "", max_chars=128, single_line=True)

    now_dt = (
        datetime.fromtimestamp(float(now_ts), tz=timezone.utc)
        if now_ts is not None
        else _utc_now()
    )
    now_iso = _utc_iso(now_dt)
    cfg = _load_repo_cfg_safe(root)

    added_items: list[dict[str, Any]] = []
    skipped_duplicate = 0
    skipped_existing_card = 0
    overflow_alert: str | None = None
    open_card_ids = _collect_open_card_ids(root)

    with followon_lock(root):
        ledger = _load_ledger_unlocked(root)
        items = ledger["items"]
        existing_harvest_keys = {
            str(it.get("harvest_key") or "").strip()
            for it in items
            if str(it.get("harvest_key") or "").strip()
        }
        existing_open_fps = {
            str(it.get("dedup_fingerprint") or "").strip()
            for it in items
            if str(it.get("status") or "open") == "open"
            and str(it.get("dedup_fingerprint") or "").strip()
        }
        existing_open_titles = {
            " ".join(str(it.get("title") or "").lower().split())
            for it in items
            if str(it.get("status") or "open") == "open"
            and str(it.get("title") or "").strip()
        }
        open_count = sum(1 for it in items if str(it.get("status") or "open") == "open")
        dirty = False

        for raw in extracted:
            raw_kind = str(raw.get("kind") or "implied").strip().lower()
            norm_kind = raw_kind if raw_kind in FOLLOWON_KINDS else "implied"
            raw_sev = str(raw.get("severity") or "P2").strip().upper()
            norm_sev = raw_sev if raw_sev in FOLLOWON_SEVERITIES else "P2"

            clean_title = _scrub_text(raw.get("title"), max_chars=MAX_TITLE_CHARS, single_line=True)
            if not clean_title:
                continue

            if not bool(raw.get("_from_fence")) and _title_references_open_card(clean_title, open_card_ids):
                skipped_duplicate += 1
                skipped_existing_card += 1
                continue

            harvest_key = compute_harvest_key(clean_session, clean_title)
            norm_title = " ".join(clean_title.lower().split())
            if harvest_key in existing_harvest_keys or norm_title in existing_open_titles:
                skipped_duplicate += 1
                continue

            clean_summary = _scrub_text(raw.get("summary"), max_chars=MAX_TEXT_CHARS, single_line=False)
            clean_rec = _scrub_text(raw.get("recommendation"), max_chars=MAX_TEXT_CHARS, single_line=False)
            clean_opts = _normalize_str_seq(raw.get("options"), max_items=MAX_OPTIONS, max_chars=MAX_OPTION_CHARS)
            clean_tags = _normalize_str_seq(raw.get("tags"), max_items=24, max_chars=64)
            clean_owns = _normalize_owns_paths(raw.get("owns_paths"))

            fingerprint = _compute_dedup_fingerprint(
                kind=norm_kind,
                title=clean_title,
                source_epic=clean_src_epic,
                source_card=clean_src_card,
                source_stream=clean_src_stream,
                source_chain="",
                unblocks_chain="",
                unblocks_stream="",
                owns_paths=clean_owns,
            )
            if fingerprint in existing_open_fps:
                skipped_duplicate += 1
                continue

            if open_count >= MAX_OPEN_ENTRIES:
                overflow_alert = (
                    f"Follow-on ledger open entry cap ({MAX_OPEN_ENTRIES}) reached; "
                    "resolve, promote, defer, or drop open items before adding new entries."
                )
                ledger["overflow_alert"] = {
                    "code": "max_open_entries_reached",
                    "cap": MAX_OPEN_ENTRIES,
                    "open_count": open_count,
                    "at": now_iso,
                    "message": overflow_alert,
                }
                dirty = True
                break

            raw_vis = raw.get("visibility")
            vis_hint: str | None = None
            if raw_vis is not None:
                vis_hint = _clamp_visibility_fail_closed(raw_vis, context="add_followon item")

            eff_vis = _compute_monotonic_visibility(
                root,
                requested_visibility=vis_hint,
                source_epic=clean_src_epic,
                source_stream=clean_src_stream,
                owns_paths=clean_owns,
                tags=clean_tags,
            )
            touches_protected = _paths_touch_protected(root, clean_owns, cfg)
            autopilot_tier = _compute_autopilot_tier(
                kind=norm_kind,
                trust_tier="local_self",
                touches_protected_path=touches_protected,
            )
            fid = _next_followon_id_unlocked(ledger, now_dt)
            record: dict[str, Any] = {
                "id": fid,
                "schema_version": SCHEMA_VERSION,
                "kind": norm_kind,
                "severity": norm_sev,
                "status": "open",
                "title": clean_title,
                "summary": clean_summary,
                "recommendation": clean_rec,
                "options": clean_opts,
                "source_epic": clean_src_epic,
                "source_card": clean_src_card,
                "source_stream": clean_src_stream,
                "source_swarm": "",
                "source_chain": "",
                "source_run_id": clean_session,
                "source_session": clean_session,
                "created_by": clean_agent,
                "created_at": now_iso,
                "updated_at": now_iso,
                "seen_count": 1,
                "visibility": eff_vis,
                "trust_tier": "local_self",
                "owns_paths": clean_owns,
                "touches_protected_path": bool(touches_protected),
                "tags": clean_tags,
                "autopilot_tier": autopilot_tier,
                "unblocks_chain": "",
                "unblocks_stream": "",
                "resolution": None,
                "resolved_by": None,
                "resolved_via": None,
                "resolved_at": None,
                "promoted_card_ref": None,
                "decision_id": None,
                "dedup_fingerprint": fingerprint,
                "harvest_key": harvest_key,
            }
            items.append(record)
            existing_harvest_keys.add(harvest_key)
            existing_open_fps.add(fingerprint)
            existing_open_titles.add(norm_title)
            open_count += 1
            added_items.append(copy.deepcopy(record))
            ledger["overflow_alert"] = None
            dirty = True

        if dirty:
            _save_ledger_unlocked(root, ledger)

    return {
        "ok": overflow_alert is None,
        "added": len(added_items),
        "skipped_duplicate": skipped_duplicate,
        "skipped_existing_card": skipped_existing_card,
        "overflow_alert": overflow_alert,
        "items": added_items,
    }


def ingest_release_followons(
    repo_root: Path | str,
    raw_followons: str | Sequence[str | Mapping[str, Any]] | None,
    *,
    source_epic: str,
    source_card: str,
    source_agent: str,
    source_session: str = "",
) -> list[dict[str, Any]]:
    """Ingest follow-on items passed via ``cns release --followon`` CLI or ``cns_release`` MCP."""
    if raw_followons is None:
        return []
    if isinstance(raw_followons, (str, Mapping)):
        entries: list[Any] = [raw_followons]
    elif isinstance(raw_followons, Sequence):
        entries = list(raw_followons)
    else:
        raise FollowOnValidationError(
            f"Invalid followons payload type {type(raw_followons).__name__}; expected list of strings or objects"
        )

    root = _resolve_root(repo_root)
    ingested: list[dict[str, Any]] = []
    for raw in entries:
        if isinstance(raw, str):
            text = raw.strip()
            if not text or _is_noop_followon_text(text):
                continue
            kind = "implied"
            m_kind = re.match(r"^(explicit|implied|bug|decision)\s*:\s*(.+)$", text, flags=re.IGNORECASE)
            if m_kind:
                kind = m_kind.group(1).lower()
                text = m_kind.group(2).strip()
            if not text:
                continue
            res = add_followon(
                root,
                kind=kind,
                title=text,
                source_epic=source_epic,
                source_card=source_card,
                source_run_id=source_session,
                created_by=source_agent,
            )
            ingested.append(res["followon"])
        elif isinstance(raw, Mapping):
            raw_title = str(raw.get("title") or raw.get("text") or "").strip()
            if not raw_title or _is_noop_followon_text(raw_title):
                continue
            raw_kind = str(raw.get("kind") or "implied").strip().lower()
            norm_kind = raw_kind if raw_kind in FOLLOWON_KINDS else "implied"
            raw_sev = str(raw.get("severity") or "P2").strip().upper()
            norm_sev = raw_sev if raw_sev in FOLLOWON_SEVERITIES else "P2"
            res = add_followon(
                root,
                kind=norm_kind,
                title=raw_title,
                summary=str(raw.get("summary") or ""),
                severity=norm_sev,
                recommendation=str(raw.get("recommendation") or ""),
                options=raw.get("options") or (),
                source_epic=source_epic,
                source_card=source_card,
                source_stream=str(raw.get("source_stream") or ""),
                source_run_id=source_session,
                created_by=source_agent,
                visibility=raw.get("visibility"),
                owns_paths=raw.get("owns_paths") or (),
                tags=raw.get("tags") or (),
                unblocks_chain=str(raw.get("unblocks_chain") or ""),
                unblocks_stream=str(raw.get("unblocks_stream") or ""),
            )
            ingested.append(res["followon"])
        else:
            raise FollowOnValidationError(
                f"Invalid follow-on item type {type(raw).__name__}; expected string or object"
            )
    return ingested


def ingest_untrusted_runner_followons(
    repo_root: Path | str,
    items: Sequence[Mapping[str, Any]] | str | None = None,
    *,
    stdout_text: str | None = None,
    source_epic: str = "",
    source_card: str = "",
    source_stream: str = "",
    source_swarm: str = "",
    source_chain: str = "",
    source_run_id: str = "",
    created_by: str = "",
    stream_visibility: str = "public",
    stream_owns_paths: Sequence[str] = (),
    worktree_diff_paths: Sequence[str] = (),
    unblocks_chain: str = "",
    unblocks_stream: str = "",
    max_items: int = MAX_UNTRUSTED_ITEMS_PER_RUN,
    max_bytes: int = DEFAULT_EXTRACT_MAX_BYTES,
) -> dict[str, Any]:
    """Strictly validate, allowlist, cap, and ingest follow-ons from untrusted runner output.

    Enforces:
      - Strict field allowlist: ONLY ``{kind, severity, title, summary, recommendation,
        options, tags, owns_paths}`` (plus optional monotonic-restrictive ``visibility`` check
        which can only tighten ``public -> repo_private -> local_private``).
      - Hard cap ``<= 20`` items per stream run.
      - Kernel-authoritative overwrite of ``id``, ``status="open"``, ``resolution/resolved_*=None``,
        ``trust_tier="untrusted_runner_stdout"``, ``autopilot_tier="tier_3_human"``,
        ``source_*``, ``created_by``, and ``unblocks_*``.
      - Blast-radius protected-path union across ``followon.owns_paths``, ``stream_owns_paths``,
        and ``worktree_diff_paths``.
    """
    root = _resolve_root(repo_root)
    raw_items: list[Mapping[str, Any]] = []
    if isinstance(items, str):
        raw_items.extend(extract_followons_from_stdout(items, max_bytes=max_bytes))
    elif items is not None:
        for it in items:
            if isinstance(it, Mapping):
                raw_items.append(it)
    if stdout_text:
        raw_items.extend(extract_followons_from_stdout(stdout_text, max_bytes=max_bytes))

    eff_cap = min(max(1, int(max_items)), MAX_UNTRUSTED_ITEMS_PER_RUN)
    truncated_count = max(0, len(raw_items) - eff_cap)
    bounded_items = raw_items[:eff_cap]

    base_stream_vis = _clamp_visibility_fail_closed(stream_visibility, context="stream_visibility")
    eff_actor = _scrub_text(created_by or source_stream or "runner", max_chars=128, single_line=True) or "runner"

    ingested: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    ignored_forged_keys: set[str] = set()
    overflow_alert: str | None = None

    for idx, raw in enumerate(bounded_items):
        for k in raw.keys():
            ks = str(k)
            if ks not in UNTRUSTED_ALLOWLIST_FIELDS and ks != "visibility":
                ignored_forged_keys.add(ks)

        raw_kind = str(raw.get("kind") or "implied").strip().lower()
        norm_kind = raw_kind if raw_kind in FOLLOWON_KINDS else "implied"

        raw_sev = str(raw.get("severity") or "P2").strip().upper()
        norm_sev = raw_sev if raw_sev in FOLLOWON_SEVERITIES else "P2"

        raw_title = _scrub_text(raw.get("title"), max_chars=MAX_TITLE_CHARS, single_line=True)
        if not raw_title:
            skipped.append({"index": idx, "reason": "empty_title"})
            continue

        raw_summary = _scrub_text(raw.get("summary"), max_chars=MAX_TEXT_CHARS, single_line=False)
        raw_rec = _scrub_text(raw.get("recommendation"), max_chars=MAX_TEXT_CHARS, single_line=False)
        raw_opts = _normalize_str_seq(raw.get("options"), max_items=MAX_OPTIONS, max_chars=MAX_OPTION_CHARS)
        raw_tags = _normalize_str_seq(raw.get("tags"), max_items=24, max_chars=64)
        raw_owns = _normalize_owns_paths(raw.get("owns_paths"))

        # Monotonic visibility: runner may only restrict visibility, never downgrade.
        item_vis_hint: str | None = None
        if raw.get("visibility") is not None:
            item_vis_hint = _clamp_visibility_fail_closed(raw.get("visibility"), context="untrusted item")
        eff_vis = _max_visibility(base_stream_vis, item_vis_hint)

        try:
            res = add_followon(
                root,
                kind=norm_kind,
                title=raw_title,
                summary=raw_summary,
                severity=norm_sev,
                recommendation=raw_rec,
                options=raw_opts,
                source_epic=source_epic,
                source_card=source_card,
                source_stream=source_stream,
                source_swarm=source_swarm,
                source_chain=source_chain,
                source_run_id=source_run_id,
                created_by=eff_actor,
                visibility=eff_vis,
                trust_tier="untrusted_runner_stdout",
                owns_paths=raw_owns,
                tags=raw_tags,
                unblocks_chain=unblocks_chain,
                unblocks_stream=unblocks_stream,
                stream_owns_paths=stream_owns_paths,
                worktree_diff_paths=worktree_diff_paths,
            )
            ingested.append(res)
        except FollowOnOverflowError as exc:
            overflow_alert = str(exc)
            skipped.append({"index": idx, "reason": "overflow_alert", "detail": overflow_alert})
            break

    return {
        "ok": overflow_alert is None,
        "ingested_count": len(ingested),
        "deduplicated_count": sum(1 for r in ingested if r.get("deduplicated")),
        "truncated_count": truncated_count,
        "skipped": skipped,
        "ignored_forged_keys": sorted(ignored_forged_keys),
        "overflow_alert": overflow_alert,
        "items": [r["followon"] for r in ingested],
    }


def _matches_filters(
    item: Mapping[str, Any],
    *,
    statuses: set[str] | None = None,
    kinds: set[str] | None = None,
    severities: set[str] | None = None,
    epic: str | None = None,
    chain: str | None = None,
    stream: str | None = None,
    exclude_private: bool = False,
) -> bool:
    if exclude_private and str(item.get("visibility") or "public") != "public":
        return False
    if statuses is not None and str(item.get("status") or "open").lower() not in statuses:
        return False
    if kinds is not None and str(item.get("kind") or "").lower() not in kinds:
        return False
    if severities is not None and str(item.get("severity") or "").upper() not in severities:
        return False
    if epic is not None and str(epic).strip():
        want_ep = str(epic).strip().casefold()
        got_ep = str(item.get("source_epic") or "").strip().casefold()
        if got_ep != want_ep and not got_ep.endswith(f"/{want_ep}"):
            return False
    if chain is not None and str(chain).strip():
        want_ch = str(chain).strip().casefold()
        src_ch = str(item.get("source_chain") or "").strip().casefold()
        unb_ch = str(item.get("unblocks_chain") or "").strip().casefold()
        if src_ch != want_ch and unb_ch != want_ch:
            return False
    if stream is not None and str(stream).strip():
        want_st = str(stream).strip().casefold()
        src_st = str(item.get("source_stream") or "").strip().casefold()
        unb_st = str(item.get("unblocks_stream") or "").strip().casefold()
        if src_st != want_st and unb_st != want_st:
            return False
    return True


def _followon_sort_key(item: Mapping[str, Any]) -> tuple[int, int, int, str, str]:
    status_rank = 0 if str(item.get("status") or "open") == "open" else 1
    sev_rank = _SEVERITY_RANK.get(str(item.get("severity") or "P2").upper(), 2)
    kind_rank = 0 if str(item.get("kind") or "") == "decision" else 1
    return (
        status_rank,
        sev_rank,
        kind_rank,
        str(item.get("created_at") or ""),
        str(item.get("id") or ""),
    )


def list_followons(
    repo_root: Path | str,
    *,
    status: str | Sequence[str] | None = None,
    kind: str | Sequence[str] | None = None,
    severity: str | Sequence[str] | None = None,
    epic: str | None = None,
    chain: str | None = None,
    stream: str | None = None,
    exclude_private: bool = False,
    fence_untrusted: bool = False,
    limit: int | None = None,
    viewer: Any = None,
    registry: Any = None,
) -> list[dict[str, Any]]:
    """Return sorted follow-ons matching filters, honoring ``ViewerContext``, ``exclude_private``, and ``fence_untrusted``."""
    root = _resolve_root(repo_root)
    eff_viewer = _effective_followon_viewer(viewer=viewer, exclude_private=exclude_private)

    def _to_set(val: str | Sequence[str] | None, *, upper: bool = False) -> set[str] | None:
        if val is None:
            return None
        if isinstance(val, str):
            clean = val.strip()
            if not clean or clean.lower() == "all":
                return None
            return {clean.upper() if upper else clean.lower()}
        out = {
            (str(v).strip().upper() if upper else str(v).strip().lower())
            for v in val
            if str(v).strip()
        }
        if not out or "all" in {x.lower() for x in out}:
            return None
        return out

    statuses = _to_set(status)
    kinds = _to_set(kind)
    severities = _to_set(severity, upper=True)

    items: list[dict[str, Any]] = []
    if eff_viewer.can_see("public"):
        ledger = _read_ledger_readonly(root)
        for it in ledger.get("items") or []:
            if eff_viewer.can_see(_followon_effective_scope(it)):
                items.append(it)
    if any(s != "public" for s in eff_viewer.visible):
        for _prov, _ref, rec_scope, scoped_ledger, _ver in _read_scoped_followon_entries(
            root, viewer=eff_viewer, registry=registry
        ):
            for it in scoped_ledger.get("items") or []:
                it_scope = _followon_effective_scope(it) if it.get("scope_id") else rec_scope
                if eff_viewer.can_see(it_scope):
                    it.setdefault("scope_id", it_scope)
                    items.append(it)

    matched = [
        copy.deepcopy(it)
        for it in items
        if _matches_filters(
            it,
            statuses=statuses,
            kinds=kinds,
            severities=severities,
            epic=epic,
            chain=chain,
            stream=stream,
            exclude_private=exclude_private,
        )
    ]
    matched.sort(key=_followon_sort_key)
    if limit is not None and int(limit) >= 0:
        matched = matched[: int(limit)]
    if fence_untrusted:
        matched = [_fence_followon_record(it) for it in matched]
    return matched


def get_followon(
    repo_root: Path | str,
    followon_id: str,
    *,
    exclude_private: bool = False,
    fence_untrusted: bool = False,
    viewer: Any = None,
    registry: Any = None,
) -> dict[str, Any] | None:
    """Return a single follow-on record by ID (or ``None`` if missing or excluded by privacy/clearance)."""
    root = _resolve_root(repo_root)
    clean_id = str(followon_id or "").strip()
    if not clean_id:
        return None
    eff_viewer = _effective_followon_viewer(viewer=viewer, exclude_private=exclude_private)
    found: dict[str, Any] | None = None
    if eff_viewer.can_see("public"):
        ledger = _read_ledger_readonly(root)
        found = next(
            (copy.deepcopy(it) for it in (ledger.get("items") or []) if str(it.get("id") or "") == clean_id),
            None,
        )
        if found is not None and not eff_viewer.can_see(_followon_effective_scope(found)):
            found = None
    if found is None and any(s != "public" for s in eff_viewer.visible):
        for _prov, _ref, rec_scope, scoped_ledger, _ver in _read_scoped_followon_entries(
            root, viewer=eff_viewer, registry=registry
        ):
            cand = next(
                (copy.deepcopy(it) for it in (scoped_ledger.get("items") or []) if str(it.get("id") or "") == clean_id),
                None,
            )
            if cand is not None:
                cand_scope = _followon_effective_scope(cand) if cand.get("scope_id") else rec_scope
                if eff_viewer.can_see(cand_scope):
                    cand.setdefault("scope_id", cand_scope)
                    found = cand
                    break
    if found is None:
        return None
    if exclude_private and str(found.get("visibility") or "public") != "public":
        return None
    if fence_untrusted:
        found = _fence_followon_record(found)
    return found


def count_open_followons(
    repo_root: Path | str,
    *,
    epic: str | None = None,
    chain: str | None = None,
    exclude_private: bool = False,
    viewer: Any = None,
    registry: Any = None,
) -> dict[str, Any]:
    """Return counts of open follow-ons broken down by kind, severity, and chain-blocking decisions."""
    open_items = list_followons(
        repo_root,
        status="open",
        epic=epic,
        chain=chain,
        exclude_private=exclude_private,
        fence_untrusted=False,
        viewer=viewer,
        registry=registry,
    )
    by_kind: dict[str, int] = {k: 0 for k in FOLLOWON_KINDS}
    by_severity: dict[str, int] = {s: 0 for s in FOLLOWON_SEVERITIES}
    blocking_decisions = 0
    for it in open_items:
        k = str(it.get("kind") or "implied").lower()
        if k in by_kind:
            by_kind[k] += 1
        s = str(it.get("severity") or "P2").upper()
        if s in by_severity:
            by_severity[s] += 1
        if k == "decision" and (it.get("unblocks_chain") or it.get("unblocks_stream")):
            blocking_decisions += 1
    total = len(open_items)
    return {
        "total": total,
        "open": total,
        "decisions": by_kind["decision"],
        "decision": by_kind["decision"],
        "bugs": by_kind["bug"],
        "bug": by_kind["bug"],
        "explicit": by_kind["explicit"],
        "implied": by_kind["implied"],
        "blocking_decisions": blocking_decisions,
        "by_kind": by_kind,
        "by_severity": by_severity,
    }


def has_open_blocking_decision(
    repo_root: Path | str,
    *,
    chain_id: str | None = None,
    stream_id: str | None = None,
    epic: str | None = None,
) -> bool:
    """Return True iff an open ``kind=='decision'`` follow-on blocks the given chain/stream/epic.

    Lock discipline: acquires only ``followon_lock`` briefly (NEVER called under ``chain_lock``).
    """
    root = _resolve_root(repo_root)
    ledger = _read_ledger_readonly(root)
    items = [copy.deepcopy(it) for it in (ledger.get("items") or [])]

    want_chain = str(chain_id or "").strip().casefold()
    want_stream = str(stream_id or "").strip().casefold()
    want_epic = str(epic or "").strip().casefold()

    for it in items:
        if str(it.get("status") or "open").lower() != "open":
            continue
        if str(it.get("kind") or "").lower() != "decision":
            continue
        if want_epic:
            src_ep = str(it.get("source_epic") or "").strip().casefold()
            if src_ep != want_epic and not src_ep.endswith(f"/{want_epic}"):
                continue

        unb_chain = str(it.get("unblocks_chain") or "").strip().casefold()
        unb_stream = str(it.get("unblocks_stream") or "").strip().casefold()
        if want_chain or want_stream:
            if want_chain and unb_chain and unb_chain != want_chain:
                continue
            if want_stream and unb_stream and unb_stream != want_stream:
                continue
            if want_chain and want_stream:
                if unb_chain == want_chain or unb_stream == want_stream:
                    return True
            elif want_chain:
                if unb_chain == want_chain:
                    return True
            elif want_stream:
                if unb_stream == want_stream:
                    return True
        else:
            if unb_chain or unb_stream:
                return True
    return False


# ---------------------------------------------------------------------------
# 5. Resolution, Decision Recording, Board Sync & Card Promotion
# ---------------------------------------------------------------------------


def _next_decisions_md_id(dec_text: str, day_str: str) -> str:
    prefix = f"D-{day_str}-"
    max_num = 0
    for m in re.finditer(rf"^##\s+{re.escape(prefix)}(\d{{2,}})\b", dec_text, re.MULTILINE):
        max_num = max(max_num, int(m.group(1), 10))
    return f"{prefix}{max_num + 1:02d}"


def _append_followon_decision_to_epic(
    root: Path,
    *,
    epic_ref: str | Path,
    followon: Mapping[str, Any],
    resolution: str,
    actor: str,
    via: str,
) -> tuple[str, str]:
    ep_dir = _resolve_epic_dir_safe(root, epic_ref)
    if ep_dir is None:
        raise FollowOnValidationError(
            f"Cannot record decision in DECISIONS.md: unknown epic {epic_ref!r}"
        )
    ep = epic_mod.load_epic(ep_dir, repo_root=root)
    is_priv = str(followon.get("visibility") or "public").strip().lower() != "public"
    if is_priv:
        target_is_priv = cns_privacy.is_epic_in_private_stream(root, ep.root)
        if not target_is_priv:
            raise FollowOnPrivacyError(
                f"PRIV-06 blocked recording private follow-on decision into tracked public epic {ep.name!r}; "
                "use record_decision=False or target a verified .gitignored private stream epic.",
                decision="block_private_in_tracked_path",
                details={"epic": ep.name, "epic_root": str(ep.root), "followon_id": str(followon.get("id") or "")},
            )
        epic_mod._verify_gitignored_private_epic(root, ep.root)
    dec_path = ep.eos / "DECISIONS.md"
    if not ep.eos.is_dir():
        raise FollowOnValidationError(f"Epic metadata directory missing for {ep.name}: {ep.eos}")

    fid = str(followon.get("id") or "")
    title_clean = " ".join(str(followon.get("title") or fid).splitlines()).strip()
    if epic_mod.is_date_only(title_clean):
        title_clean = f"Follow-on {fid}: {title_clean}".strip()
    res_clean = " ".join(str(resolution or "").splitlines()).strip()
    if epic_mod.is_date_only(res_clean):
        res_clean = f"Resolved {fid}: {res_clean}"

    now_et_dt = epic_mod.now_et()
    day_str = now_et_dt.strftime("%Y%m%d")
    ts_et = now_et_dt.strftime("%Y-%m-%d %H:%M ET")

    with epic_mod.epic_lock(ep):
        existing = dec_path.read_text(encoding="utf-8") if dec_path.is_file() else "# Decisions\n\n"
        dec_id = _next_decisions_md_id(existing, day_str)
        rationale_raw = str(followon.get("recommendation") or followon.get("summary") or res_clean)
        rationale_clean = " ".join(rationale_raw.splitlines()).strip() or res_clean
        block = "\n".join(
            [
                "",
                f"## {dec_id} — {title_clean}",
                "",
                f"- **Date/Time (ET):** {ts_et}",
                f"- **By:** {actor}",
                f"- **Decision:** {res_clean}",
                f"- **Verbatim:** Resolved follow-on {fid} via {via}: {res_clean}",
                f"- **Rationale:** {rationale_clean}",
                "- **Supersedes:** none",
                f"- **Source:** cns followon resolve {fid}",
                "",
            ]
        )
        updated = existing.rstrip() + "\n" + block
        atomic_write_text(dec_path, updated, encoding="utf-8")
    return dec_id, ep.name


def resolve_followon(
    repo_root: Path | str,
    followon_id: str,
    *,
    action: str = "answer",
    resolution: str = "",
    answer: str = "",
    reason: str = "",
    actor: str = "owner",
    by: str | None = None,
    via: str = "cli",
    record_decision: bool = False,
    epic: str | Path | None = None,
    link_card_id: str | None = None,
    post_to_board: bool = True,
    viewer: Any = None,
    registry: Any = None,
) -> dict[str, Any]:
    """Resolve, complete, defer, or drop a follow-on, syncing board ``kind='answer'`` outside locks."""
    root = _resolve_root(repo_root)
    clean_id = str(followon_id or "").strip()
    if not clean_id:
        raise FollowOnValidationError("followon_id is required")

    action_norm = str(action or "answer").strip().lower()
    action_to_status = {
        "answer": "answered",
        "answered": "answered",
        "resolve": "answered",
        "done": "done",
        "defer": "deferred",
        "deferred": "deferred",
        "drop": "dropped",
        "dropped": "dropped",
    }
    if action_norm not in action_to_status:
        raise FollowOnValidationError(
            f"Invalid resolve action {action!r}; expected answer, done, defer, or drop"
        )
    target_status = action_to_status[action_norm]

    eff_via = str(via or "cli").strip().lower()
    if eff_via not in FOLLOWON_RESOLVED_VIA:
        raise FollowOnValidationError(
            f"Invalid resolved_via {via!r}; expected one of {', '.join(FOLLOWON_RESOLVED_VIA)}"
        )

    raw_res = resolution or answer or reason
    if not raw_res and target_status == "done":
        raw_res = "Marked done"
    clean_res = _scrub_text(raw_res, max_chars=MAX_TEXT_CHARS, single_line=False)
    if not clean_res:
        raise FollowOnValidationError(f"Resolution/reason is required for action {action_norm!r}")

    eff_actor = _scrub_text(by or actor or "owner", max_chars=128, single_line=True) or "owner"
    now_iso = _utc_iso()

    # Pre-validate PRIV-06 before mutating ledger if record_decision=True on a private follow-on.
    scoped_target_ctx: tuple[Any, Any, str] | None = None
    eff_res_viewer = _effective_followon_viewer(viewer=viewer)
    if record_decision:
        pre_target: dict[str, Any] | None = None
        if eff_res_viewer.can_see("public"):
            pre_ledger = _read_ledger_readonly(root)
            pre_cand = next(
                (it for it in pre_ledger.get("items", ()) if str(it.get("id") or "") == clean_id),
                None,
            )
            if pre_cand is not None and eff_res_viewer.can_see(_followon_effective_scope(pre_cand)):
                pre_target = pre_cand
        if pre_target is None and any(s != "public" for s in eff_res_viewer.visible):
            for _prov, _ref, _sc, _sld, _ver in _read_scoped_followon_entries(
                root, viewer=eff_res_viewer, registry=registry
            ):
                cand = next(
                    (it for it in _sld.get("items", ()) if str(it.get("id") or "") == clean_id),
                    None,
                )
                if cand is not None:
                    cand_scope = _followon_effective_scope(cand) if cand.get("scope_id") else _sc
                    if eff_res_viewer.can_see(cand_scope):
                        pre_target = cand
                        scoped_target_ctx = (_prov, _ref, _sc)
                        break
        if pre_target is None:
            raise FollowOnValidationError(f"Unknown follow-on {clean_id!r}")
        pre_priv = str(pre_target.get("visibility") or "public").strip().lower() != "public"
        pre_epic_ref = epic or pre_target.get("source_epic") or ""
        if pre_priv and pre_epic_ref:
            pre_ep_dir = _resolve_epic_dir_safe(root, pre_epic_ref)
            if pre_ep_dir is not None:
                pre_ep = epic_mod.load_epic(pre_ep_dir, repo_root=root)
                if not cns_privacy.is_epic_in_private_stream(root, pre_ep.root):
                    raise FollowOnPrivacyError(
                        f"PRIV-06 blocked recording private follow-on decision into tracked public epic {pre_ep.name!r}; "
                        "use record_decision=False or target a verified .gitignored private stream epic.",
                        decision="block_private_in_tracked_path",
                        details={"epic": pre_ep.name, "epic_root": str(pre_ep.root), "followon_id": clean_id},
                    )
                epic_mod._verify_gitignored_private_epic(root, pre_ep.root)

    snapshot: dict[str, Any] | None = None
    if scoped_target_ctx is None and eff_res_viewer.can_see("public"):
        with followon_lock(root):
            ledger = _load_ledger_unlocked(root)
            target: dict[str, Any] | None = None
            for it in ledger["items"]:
                if str(it.get("id") or "") == clean_id:
                    target = it
                    break
            if target is not None and eff_res_viewer.can_see(_followon_effective_scope(target)):
                target["status"] = target_status
                target["resolution"] = clean_res
                target["resolved_by"] = eff_actor
                target["resolved_via"] = eff_via
                target["resolved_at"] = now_iso
                target["updated_at"] = now_iso
                _save_ledger_unlocked(root, ledger)
                snapshot = copy.deepcopy(target)
    if snapshot is None and any(s != "public" for s in eff_res_viewer.visible):
        for _prov, _ref, _sc, _sld, _ver in _read_scoped_followon_entries(
            root, viewer=eff_res_viewer, registry=registry
        ):
            target = next(
                (it for it in _sld.get("items", ()) if str(it.get("id") or "") == clean_id),
                None,
            )
            if target is not None:
                cand_scope = _followon_effective_scope(target) if target.get("scope_id") else _sc
                if not eff_res_viewer.can_see(cand_scope):
                    continue
                target["status"] = target_status
                target["resolution"] = clean_res
                target["resolved_by"] = eff_actor
                target["resolved_via"] = eff_via
                target["resolved_at"] = now_iso
                target["updated_at"] = now_iso
                _save_scoped_ledger_via_provider(_prov, _ref, _sc, _sld, expected_version=_ver)
                scoped_target_ctx = (_prov, _ref, _sc)
                snapshot = copy.deepcopy(target)
                break
    if snapshot is None:
        raise FollowOnValidationError(f"Unknown follow-on {clean_id!r}")

    # All cross-lock operations run strictly OUTSIDE followon_lock.
    is_private = str(snapshot.get("visibility") or "public") != "public"
    board_message_id: str | None = None
    board_warning: str | None = None
    if post_to_board:
        if is_private:
            board_msg = (
                f"[followon-resolved:{clean_id}] Private follow-on resolved ({target_status}) "
                f"by {eff_actor} via {eff_via}."
            )
        else:
            preview = " ".join(clean_res.splitlines()).strip()[:240]
            board_msg = (
                f"[followon-resolved:{clean_id}] {target_status} by {eff_actor} ({eff_via}): {preview}"
            )
        sender_type = (
            "human_owner"
            if eff_actor.lower() in ("owner", "human", "leader", "human_owner")
            else "agent"
        )
        try:
            posted = cns_board.post_message(
                root,
                from_agent=eff_actor,
                message=board_msg,
                kind="answer",
                epic=None if is_private else (str(snapshot.get("source_epic") or "") or None),
                card=None if is_private else (str(snapshot.get("source_card") or "") or None),
                sender_type=sender_type,
                tool="dashboard" if eff_via == "dashboard" else None,
                update_presence=False,
            )
            if isinstance(posted, dict):
                board_message_id = posted.get("id")
        except Exception as exc:  # noqa: BLE001
            board_warning = f"Board notification failed: {exc}"

    decision_id: str | None = None
    decision_warning: str | None = None
    eff_epic_ref = epic or snapshot.get("source_epic") or ""
    if record_decision:
        if not eff_epic_ref:
            decision_warning = "record_decision requested but no epic or source_epic was available"
        else:
            dec_id, _resolved_ep_name = _append_followon_decision_to_epic(
                root,
                epic_ref=eff_epic_ref,
                followon=snapshot,
                resolution=clean_res,
                actor=eff_actor,
                via=eff_via,
            )
            decision_id = dec_id
            if scoped_target_ctx is not None:
                _sc_prov, _sc_ref, _sc_id = scoped_target_ctx
                _p2, _r2, ledger2, ver2 = _load_scoped_ledger_via_provider(root, _sc_id)
                for it in ledger2["items"]:
                    if str(it.get("id") or "") == clean_id:
                        it["decision_id"] = dec_id
                        it["updated_at"] = _utc_iso()
                        snapshot = copy.deepcopy(it)
                        break
                _save_scoped_ledger_via_provider(_p2, _r2, _sc_id, ledger2, expected_version=ver2)
            else:
                with followon_lock(root):
                    ledger2 = _load_ledger_unlocked(root)
                    for it in ledger2["items"]:
                        if str(it.get("id") or "") == clean_id:
                            it["decision_id"] = dec_id
                            it["updated_at"] = _utc_iso()
                            snapshot = copy.deepcopy(it)
                            break
                    _save_ledger_unlocked(root, ledger2)

    human_wait_resumed = False
    human_wait_warning: str | None = None
    linked_card = str(link_card_id or snapshot.get("source_card") or "").strip()
    if linked_card and eff_epic_ref and (record_decision or target_status == "answered"):
        ep_dir = _resolve_epic_dir_safe(root, eff_epic_ref)
        ep_id_for_wait = ep_dir.name if ep_dir is not None else str(eff_epic_ref).strip()
        try:
            hw_rec = cns_human_wait.get_human_wait_record(root, ep_id_for_wait, linked_card)
        except Exception as exc:  # noqa: BLE001
            hw_rec = None
            human_wait_warning = f"human_wait lookup failed: {exc}"
        if isinstance(hw_rec, dict) and bool(hw_rec.get("active")):
            wait_actor = "human" if eff_actor.lower() in ("owner", "human", "leader", "human_owner") else eff_actor
            try:
                wait_note = (
                    f"Follow-on {clean_id} resolved (private details omitted)"
                    if is_private
                    else f"Follow-on {clean_id} resolved: {clean_res[:240]}"
                )
                cns_human_wait.resume_human_wait(
                    root,
                    ep_id_for_wait,
                    linked_card,
                    actor=wait_actor,
                    note=wait_note,
                )
                human_wait_resumed = True
            except cns_human_wait.HumanWaitError as exc:
                human_wait_warning = str(exc)

    return {
        "ok": True,
        "followon": snapshot,
        "board_message_id": board_message_id,
        "board_warning": board_warning,
        "decision_id": decision_id,
        "decision_warning": decision_warning,
        "human_wait_resumed": human_wait_resumed,
        "human_wait_warning": human_wait_warning,
    }


def _resolve_promotion_target_epic(
    root: Path,
    *,
    explicit_epic: str | Path | None,
    source_epic: str,
    is_private: bool,
) -> tuple[epic_mod.Epic, str | None]:
    if explicit_epic is not None and str(explicit_epic).strip():
        ep_dir = epic_mod._resolve_epic_dir_for_new(root, explicit_epic)
        ep = epic_mod.load_epic(ep_dir, repo_root=root)
        target_is_priv = cns_privacy.is_epic_in_private_stream(root, ep.root)
        if is_private and not target_is_priv:
            raise FollowOnPrivacyError(
                f"PRIV-06 blocked promoting private follow-on into public tracked epic {ep.name!r}; "
                "use a verified .gitignored private stream epic instead.",
                decision="block_private_in_tracked_path",
                details={"epic": ep.name, "epic_root": str(ep.root)},
            )
        if target_is_priv:
            epic_mod._verify_gitignored_private_epic(root, ep.root)
        streams = cns_privacy._load_all_configured_streams(root)
        stream_obj = cns_privacy._resolve_stream_for_epic(ep.root, root, streams)
        return ep, (str(stream_obj.get("id") or "").strip() or None if stream_obj else None)

    if source_epic:
        cand_dir = _resolve_epic_dir_safe(root, source_epic)
        if cand_dir is not None:
            cand_ep = epic_mod.load_epic(cand_dir, repo_root=root)
            cand_status = epic_mod._epic_declared_status(cand_ep)
            cand_priv = cns_privacy.is_epic_in_private_stream(root, cand_ep.root)
            if cand_status == "active" and (not is_private or cand_priv):
                if cand_priv:
                    epic_mod._verify_gitignored_private_epic(root, cand_ep.root)
                streams = cns_privacy._load_all_configured_streams(root)
                stream_obj = cns_privacy._resolve_stream_for_epic(cand_ep.root, root, streams)
                return cand_ep, (str(stream_obj.get("id") or "").strip() or None if stream_obj else None)

    if is_private:
        return epic_mod._resolve_default_private_epic(root)

    routed_ep, routed_stream, _routed_priv = epic_mod._resolve_auto_routed_epic(root)
    return routed_ep, routed_stream


def promote_followon(
    repo_root: Path | str,
    followon_id: str,
    *,
    epic: str | Path | None = None,
    stage: str | None = None,
    private: bool | None = None,
    created_by: str = "owner",
    via: str = "cli",
    post_to_board: bool = False,
    viewer: Any = None,
    registry: Any = None,
) -> dict[str, Any]:
    """Promote an open follow-on into a CNS card cleanly with idempotency and PRIV-06 enforcement.

    Lock discipline: reads follow-on under ``followon_lock``, releases ``followon_lock`` before
    acquiring ``epic_lock`` for card creation, then re-acquires ``followon_lock`` with a
    double-checked idempotency guard to record ``status='carded'`` and ``promoted_card_ref``.
    """
    root = _resolve_root(repo_root)
    clean_id = str(followon_id or "").strip()
    if not clean_id:
        raise FollowOnValidationError("followon_id is required")

    eff_via = str(via or "cli").strip().lower()
    if eff_via not in FOLLOWON_RESOLVED_VIA:
        raise FollowOnValidationError(
            f"Invalid via {via!r}; expected one of {', '.join(FOLLOWON_RESOLVED_VIA)}"
        )
    eff_actor = _scrub_text(created_by or "owner", max_chars=128, single_line=True) or "owner"

    scoped_promote_ctx: str | None = None
    snapshot: dict[str, Any] | None = None
    eff_prom_viewer = _effective_followon_viewer(viewer=viewer)
    if eff_prom_viewer.can_see("public"):
        with followon_lock(root):
            ledger = _load_ledger_unlocked(root)
            target = next((it for it in ledger["items"] if str(it.get("id") or "") == clean_id), None)
            if target is not None and eff_prom_viewer.can_see(_followon_effective_scope(target)):
                if str(target.get("status") or "") == "carded" and target.get("promoted_card_ref"):
                    return {
                        "ok": True,
                        "already_promoted": True,
                        "card_ref": str(target["promoted_card_ref"]),
                        "followon": copy.deepcopy(target),
                    }
                if str(target.get("status") or "") in ("done", "dropped"):
                    raise FollowOnValidationError(
                        f"Cannot promote follow-on {clean_id!r} with closed status {target.get('status')!r}"
                    )
                snapshot = copy.deepcopy(target)
    if snapshot is None and any(s != "public" for s in eff_prom_viewer.visible):
        for _prov, _ref, _sc, _sld, _ver in _read_scoped_followon_entries(
            root, viewer=eff_prom_viewer, registry=registry
        ):
            cand = next((it for it in _sld.get("items", ()) if str(it.get("id") or "") == clean_id), None)
            if cand is not None:
                cand_scope = _followon_effective_scope(cand) if cand.get("scope_id") else _sc
                if not eff_prom_viewer.can_see(cand_scope):
                    continue
                if str(cand.get("status") or "") == "carded" and cand.get("promoted_card_ref"):
                    return {
                        "ok": True,
                        "already_promoted": True,
                        "card_ref": str(cand["promoted_card_ref"]),
                        "followon": copy.deepcopy(cand),
                    }
                if str(cand.get("status") or "") in ("done", "dropped"):
                    raise FollowOnValidationError(
                        f"Cannot promote follow-on {clean_id!r} with closed status {cand.get('status')!r}"
                    )
                scoped_promote_ctx = _sc
                snapshot = copy.deepcopy(cand)
                break
    if snapshot is None:
        raise FollowOnValidationError(f"Unknown follow-on {clean_id!r}")

    is_priv_fo = (str(snapshot.get("visibility") or "public") != "public") or bool(private)
    target_epic, target_stream = _resolve_promotion_target_epic(
        root,
        explicit_epic=epic,
        source_epic=str(snapshot.get("source_epic") or ""),
        is_private=is_priv_fo,
    )
    target_epic_priv = cns_privacy.is_epic_in_private_stream(root, target_epic.root)
    eff_card_priv = is_priv_fo or target_epic_priv

    scope_parts: list[str] = []
    if snapshot.get("summary"):
        scope_parts.append(str(snapshot["summary"]))
    if snapshot.get("recommendation"):
        scope_parts.append(f"Recommendation: {snapshot['recommendation']}")
    if snapshot.get("options"):
        scope_parts.append("Options: " + "; ".join(str(o) for o in snapshot["options"]))
    origin_bits = [
        f"followon={clean_id}",
        f"kind={snapshot.get('kind')}",
        f"severity={snapshot.get('severity')}",
    ]
    if snapshot.get("source_epic") and not eff_card_priv:
        origin_bits.append(f"source_epic={snapshot['source_epic']}")
    if snapshot.get("source_card") and not eff_card_priv:
        origin_bits.append(f"source_card={snapshot['source_card']}")
    if snapshot.get("source_chain"):
        origin_bits.append(f"source_chain={snapshot['source_chain']}")
    scope_parts.append("Origin: " + ", ".join(origin_bits))
    card_scope = "\n\n".join(scope_parts)

    req_stage = str(stage).strip().upper() if stage and str(stage).strip() else None
    if req_stage is None and str(snapshot.get("kind") or "") == "bug":
        eff_stages = epic_mod._effective_stages(root, include_local=eff_card_priv, epic_root=target_epic.root)
        if "BUG" in eff_stages:
            req_stage = "BUG"

    card_tags = list(dict.fromkeys([*(snapshot.get("tags") or ()), "followon"]))
    card_kind = "bug" if str(snapshot.get("kind") or "") == "bug" else None
    card_vis = "local_private" if eff_card_priv else None

    existing_card_id: str | None = None
    existing_card_path: Path | None = None
    origin_marker_re = re.compile(rf"\bfollowon={re.escape(clean_id)}\b")
    with epic_mod.epic_lock(target_epic):
        work_dir = target_epic.eos / "work"
        if work_dir.is_dir():
            for existing_path in sorted(work_dir.glob("*.md")):
                if existing_path.is_symlink() or not existing_path.is_file():
                    continue
                try:
                    existing_text = existing_path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if origin_marker_re.search(existing_text):
                    existing_card_id = existing_path.stem
                    existing_card_path = existing_path
                    break
        if existing_card_id is not None and existing_card_path is not None:
            card_id = existing_card_id
            card_path = existing_card_path
        else:
            card_id, eff_stage = epic_mod._next_auto_card_id(
                target_epic,
                stage=req_stage,
                prefer_inbox=eff_card_priv,
                repo_root=root,
            )
            card_path = epic_mod.new_card(
                target_epic,
                card_id,
                str(snapshot.get("title") or clean_id),
                eff_stage,
                target_stream,
                scope=card_scope,
                status="todo",
                tags=card_tags,
                kind=card_kind,
                severity=str(snapshot.get("severity") or "P2"),
                owns_paths=list(snapshot.get("owns_paths") or ()),
                created_by=eff_actor,
                visibility=card_vis,
                allow_redirect=False,
                _locked=True,
            )

    card_ref = f"{target_epic.name}/{card_id}"
    now_iso = _utc_iso()
    if scoped_promote_ctx is not None:
        _p2, _r2, ledger2, ver2 = _load_scoped_ledger_via_provider(root, scoped_promote_ctx)
        target2 = next((it for it in ledger2["items"] if str(it.get("id") or "") == clean_id), None)
        if target2 is None:
            raise FollowOnValidationError(f"Follow-on {clean_id!r} disappeared during promotion")
        if str(target2.get("status") or "") == "carded" and target2.get("promoted_card_ref"):
            return {
                "ok": True,
                "already_promoted": True,
                "card_ref": str(target2["promoted_card_ref"]),
                "followon": copy.deepcopy(target2),
            }
        target2["status"] = "carded"
        target2["promoted_card_ref"] = card_ref
        target2["resolved_by"] = eff_actor
        target2["resolved_via"] = eff_via
        target2["resolved_at"] = now_iso
        target2["updated_at"] = now_iso
        _save_scoped_ledger_via_provider(_p2, _r2, scoped_promote_ctx, ledger2, expected_version=ver2)
        updated_rec = copy.deepcopy(target2)
    else:
        with followon_lock(root):
            ledger2 = _load_ledger_unlocked(root)
            target2 = next((it for it in ledger2["items"] if str(it.get("id") or "") == clean_id), None)
            if target2 is None:
                raise FollowOnValidationError(f"Follow-on {clean_id!r} disappeared during promotion")
            if str(target2.get("status") or "") == "carded" and target2.get("promoted_card_ref"):
                return {
                    "ok": True,
                    "already_promoted": True,
                    "card_ref": str(target2["promoted_card_ref"]),
                    "followon": copy.deepcopy(target2),
                }
            target2["status"] = "carded"
            target2["promoted_card_ref"] = card_ref
            target2["resolved_by"] = eff_actor
            target2["resolved_via"] = eff_via
            target2["resolved_at"] = now_iso
            target2["updated_at"] = now_iso
            _save_ledger_unlocked(root, ledger2)
            updated_rec = copy.deepcopy(target2)

    board_warning: str | None = None
    if post_to_board:
        msg = (
            f"[followon-promoted:{clean_id}] Private follow-on promoted to card."
            if eff_card_priv
            else f"[followon-promoted:{clean_id}] Promoted to {card_ref}."
        )
        try:
            cns_board.post_message(
                root,
                from_agent=eff_actor,
                message=msg,
                kind="answer",
                epic=None if eff_card_priv else target_epic.name,
                card=None if eff_card_priv else card_id,
                update_presence=False,
            )
        except Exception as exc:  # noqa: BLE001
            board_warning = f"Board notification failed: {exc}"

    return {
        "ok": True,
        "already_promoted": False,
        "card_ref": card_ref,
        "card_id": card_id,
        "epic": target_epic.name,
        "card_path": str(card_path),
        "private": eff_card_priv,
        "followon": updated_rec,
        "board_warning": board_warning,
    }


def summarize_followons(
    repo_root: Path | str,
    *,
    chain: str | None = None,
    epic: str | None = None,
    exclude_private: bool = False,
    fence_untrusted: bool = True,
    viewer: Any = None,
    registry: Any = None,
) -> dict[str, Any]:
    """Build a consolidated, privacy-filtered, fenced summary of follow-ons and open decisions."""
    root = _resolve_root(repo_root)
    ledger = _read_ledger_readonly(root)
    overflow_alert = ledger.get("overflow_alert")

    open_items = list_followons(
        root,
        status="open",
        epic=epic,
        chain=chain,
        exclude_private=exclude_private,
        fence_untrusted=fence_untrusted,
        viewer=viewer,
        registry=registry,
    )
    counts = count_open_followons(
        root,
        epic=epic,
        chain=chain,
        exclude_private=exclude_private,
        viewer=viewer,
        registry=registry,
    )
    decisions = [it for it in open_items if str(it.get("kind") or "") == "decision"]
    bugs = [it for it in open_items if str(it.get("kind") or "") == "bug"]
    other = [it for it in open_items if str(it.get("kind") or "") not in ("decision", "bug")]

    unblocked_chains = sorted(
        {
            str(it.get("unblocks_chain") or "")
            for it in decisions
            if str(it.get("unblocks_chain") or "").strip()
        }
    )

    lines = [
        f"Open follow-ons: {counts['total']} "
        f"(decisions={counts['decisions']}, bugs={counts['bugs']}, "
        f"explicit={counts['explicit']}, implied={counts['implied']})"
    ]
    if overflow_alert:
        lines.append(f"ALERT: {overflow_alert.get('message') or 'open cap reached'}")
    for dec in decisions[:10]:
        lines.append(f"- [DECISION {dec['id']} {dec['severity']}] {dec['title']}")
    for bug in bugs[:10]:
        lines.append(f"- [BUG {bug['id']} {bug['severity']}] {bug['title']}")
    for item in other[:10]:
        lines.append(f"- [{item['kind'].upper()} {item['id']} {item['severity']}] {item['title']}")

    return {
        "ok": True,
        "counts": counts,
        "open_count": counts["total"],
        "open_decisions_count": counts["decisions"],
        "open_decisions": decisions,
        "open_bugs": bugs,
        "open_other": other,
        "unblocked_chains": unblocked_chains,
        "overflow_alert": overflow_alert,
        "items": open_items,
        "summary_text": "\n".join(lines),
    }


# ---------------------------------------------------------------------------
# 6. Autopilot v2 Bounded Triage Consumer
# ---------------------------------------------------------------------------


def triage_open_followons_for_autopilot(
    repo_root: Path | str,
    *,
    autopilot_enabled: bool = True,
    kill_switch_active: bool | None = None,
    policy_allows_tier2: bool = True,
    budget_ok: bool = True,
    max_auto_promoted: int = 3,
    exclude_private: bool = False,
    epic: str | Path | None = None,
    stream_owns_paths: Sequence[str] = (),
    worktree_diff_paths: Sequence[str] = (),
    dry_run: bool = False,
    viewer: Any = None,
) -> dict[str, Any]:
    """Evaluate open follow-ons through ``evaluate_followon_triage_gate`` for Autopilot v2.

    Promotes up to ``max_auto_promoted`` policy-allowed Tier-1/Tier-2 items and leaves
    all Tier-3 human decisions, untrusted items, and protected-path items ``open``.
    """
    root = _resolve_root(repo_root)
    cfg = _load_repo_cfg_safe(root)
    if kill_switch_active is None:
        ks_state = cns_board.get_kill_switch_state(root)
        ctrl = cns_board.get_control_state(root)
        ks_active = bool(ks_state.get("active", False)) or bool(ctrl.get("paused", False))
    else:
        ks_active = bool(kill_switch_active)

    epic_filter = epic.name if isinstance(epic, Path) else (Path(str(epic)).name if epic and "/" in str(epic) else (str(epic) if epic else None))
    open_items = list_followons(
        root,
        status="open",
        epic=epic_filter,
        exclude_private=exclude_private,
        fence_untrusted=False,
        viewer=viewer,
    )

    cap = max(0, int(max_auto_promoted))
    promoted: list[dict[str, Any]] = []
    escalated: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    deferred_cap: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for item in open_items:
        vis_priv = str(item.get("visibility") or "public") in ("repo_private", "local_private")
        untrusted = str(item.get("trust_tier") or "local_self") != "local_self"
        blast_paths = [
            *(item.get("owns_paths") or ()),
            *stream_owns_paths,
            *worktree_diff_paths,
        ]
        touches_prot = bool(item.get("touches_protected_path")) or _paths_touch_protected(root, blast_paths, cfg)

        decision = evaluate_followon_triage_gate(
            kind=str(item.get("kind") or "implied"),
            visibility_private=vis_priv,
            untrusted_source=untrusted,
            touches_protected_path=touches_prot,
            autopilot_enabled=autopilot_enabled,
            kill_switch_active=ks_active,
            policy_allows_tier2=policy_allows_tier2,
            budget_ok=budget_ok,
        )

        entry_summary = {
            "id": item["id"],
            "kind": item["kind"],
            "severity": item["severity"],
            "title": item["title"],
            "visibility": item["visibility"],
            "trust_tier": item["trust_tier"],
            "touches_protected_path": touches_prot,
            "gate_decision": decision,
        }

        if decision in ("autopilot_card_and_queue", "autopilot_card_private"):
            if len(promoted) >= cap:
                deferred_cap.append(entry_summary)
                continue
            if dry_run:
                promoted.append({**entry_summary, "dry_run": True, "card_ref": None})
                continue
            try:
                promo = promote_followon(
                    root,
                    item["id"],
                    epic=epic,
                    private=(decision == "autopilot_card_private"),
                    created_by="autopilot",
                    via="autopilot",
                    post_to_board=False,
                )
                promoted.append(
                    {
                        **entry_summary,
                        "card_ref": promo.get("card_ref"),
                        "already_promoted": bool(promo.get("already_promoted")),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                errors.append({**entry_summary, "error": str(exc)})
        elif decision.startswith("escalate_human_"):
            escalated.append(entry_summary)
        else:
            held.append(entry_summary)

    return {
        "ok": len(errors) == 0,
        "dry_run": bool(dry_run),
        "kill_switch_active": ks_active,
        "evaluated_count": len(open_items),
        "promoted_count": len(promoted),
        "promoted": promoted,
        "escalated_count": len(escalated),
        "escalated": escalated,
        "held": held,
        "deferred_cap": deferred_cap,
        "errors": errors,
    }


__all__ = [
    "CLOSED_FOLLOWON_STATUSES",
    "DEFAULT_EXTRACT_MAX_BYTES",
    "FOLLOWON_AUTOPILOT_TIERS",
    "FOLLOWON_KINDS",
    "FOLLOWON_RESOLVED_VIA",
    "FOLLOWON_SEVERITIES",
    "FOLLOWON_STATUSES",
    "FOLLOWON_TRIAGE_DECISIONS",
    "FOLLOWON_TRUST_TIERS",
    "FOLLOWON_VISIBILITIES",
    "FollowOnError",
    "FollowOnOverflowError",
    "FollowOnPrivacyError",
    "FollowOnValidationError",
    "MAX_CLOSED_ENTRIES",
    "MAX_OPEN_ENTRIES",
    "MAX_OPTIONS",
    "MAX_TEXT_CHARS",
    "MAX_TITLE_CHARS",
    "MAX_UNTRUSTED_ITEMS_PER_RUN",
    "SCHEMA_VERSION",
    "UNTRUSTED_ALLOWLIST_FIELDS",
    "add_followon",
    "classify_and_dedup_followons_with_decisions",
    "compute_harvest_key",
    "count_open_followons",
    "evaluate_followon_triage_gate",
    "extract_followons_from_stdout",
    "extract_followons_from_text",
    "followon_lock",
    "get_followon",
    "harvest_followons_from_text",
    "has_open_blocking_decision",
    "ingest_release_followons",
    "ingest_untrusted_runner_followons",
    "list_followons",
    "promote_followon",
    "resolve_followon",
    "summarize_followons",
    "triage_open_followons_for_autopilot",
]
