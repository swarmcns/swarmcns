# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Unified Solution Frontier Engine, Source Adapters & Automatic Gap Ledger.

Projects fine-grained problem-solving state (lemmas, hypotheses, experiment
mutations, dead-ends, backtracks, races) lazily from existing repository
outputs without imposing 1-card-per-lemma overhead or Tier-0 startup cost:

  1. Lean adapter (via lazy ``cns_config.module_hooks_by_name`` ``lean`` hook)
  2. Experiments adapter (via lazy ``experiments`` hook)
  3. Theory & dialectic adapter (via lazy ``theory`` hook)
  4. Optional append-only custom stream (``.cns-board/frontier/<lens>.jsonl``
     plus scope-partitioned ``.cns-board/frontier/scopes/<hash>/<lens>.jsonl``)
  5. Shared Cortex enrichment (``PROVED``, ``LANDED``, ``DEAD_END``,
     ``NEEDED_LEMMA``, ``STRATEGY_PIVOT``, and active ``race:<K>`` leases)
  6. Rewind Negative Memory enrichment (``cns_rewind.load_card_attempts``)

Security & privacy guarantees:
  - Zero ``framework/ -> modules/`` static imports and zero ``sqlite3`` imports.
  - Strict ``PRIV-06`` / ``ViewerContext`` filtering BEFORE every aggregation
    (counts, Gap Ledger, sparkline, active races, dead-ends, control arms).
  - Locked or uncleared custom scopes are completely excluded with zero
    hidden-scope count leakage.
  - ``viewer_has_no_disk_index_mount()`` detects any visible mount with
    ``allow_plaintext_disk_index=False`` so HTTP handlers emit
    ``Cache-Control: no-store`` and bypass in-memory endpoint caches.
"""

from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

if __package__:
    from . import cns_board
    from . import cns_config
    from . import cns_security
    from . import cns_storage
else:  # pragma: no cover - direct framework/ import path
    import cns_board  # type: ignore[no-redef]
    import cns_config  # type: ignore[no-redef]
    import cns_security  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]


FRONTIER_SCHEMA_VERSION: int = 1
FRONTIER_DIR_NAME: str = "frontier"

BUILTIN_LENS_IDS: tuple[str, ...] = (
    "lean-proof",
    "experiments-search",
    "reasoning-dialectic",
    "delivery",
)

SPECIALIZED_LENS_IDS: frozenset[str] = frozenset(
    {
        "lean-proof",
        "experiments-search",
        "reasoning-dialectic",
    }
)

FRONTIER_DOMAINS: tuple[str, ...] = (
    "lean",
    "experiments",
    "theory",
    "dialectic",
    "delivery",
    "custom",
)

FRONTIER_STATES: tuple[str, ...] = (
    "solved",
    "testing",
    "ready",
    "backtracked",
    "stuck",
    "blocked",
)

EPISTEMIC_MARKS: tuple[str, ...] = (
    "claim",
    "agreement",
    "roundtrip",
    "kernel",
)

EPISTEMIC_RANK: dict[str, int] = {
    "claim": 0,
    "agreement": 1,
    "roundtrip": 2,
    "kernel": 3,
}

EPISTEMIC_GLYPHS: dict[str, str] = {
    "kernel": "\u26d3",     # ⛓
    "roundtrip": "\u2713",  # ✓
    "agreement": "\u2248",  # ≈
    "claim": "",
}

EPISTEMIC_LATTICE_ORDER: tuple[str, ...] = (
    "kernel",
    "roundtrip",
    "agreement",
    "claim",
)

ROUNDTRIP_RECEIPT_SCHEMA: str = "cns.epistemic.roundtrip.v1"
ROUNDTRIP_DIRECTIONS: tuple[str, ...] = (
    "formal_to_natural_to_formal",
    "natural_to_formal_to_natural",
    "both",
)
MAX_ROUNDTRIP_RECEIPT_BYTES: int = 1_048_576
_SHA256_PREFIXED_RE = re.compile(r"^(?:sha256:)?([0-9a-f]{64})$", re.IGNORECASE)
_VERIFY_RECEIPT_PASS_STATUSES: frozenset[str] = frozenset({"PASS"})

RELATION_TYPES: tuple[str, ...] = (
    "imports",
    "depends_on",
    "supports",
    "refutes",
    "contradicts",
    "supersedes",
    "retried_as",
    "governs",
    "derives_from",
    "uses_decl",
)

VALID_CONTROL_ARMS: tuple[str, ...] = ("board", "no_board", "random")

DEFAULT_GAP_THRESHOLD: int = 3
DEFAULT_GAP_MIN_MODELS: int = 2
DEFAULT_SPARKLINE_BUCKETS: int = 12
DEFAULT_MAX_NODES_PER_LENS: int = 2000
HYPERSCALE_NODE_THRESHOLD: int = 500
DEFAULT_MAX_CLUSTERS: int = 100
DEFAULT_MAX_TRAJECTORY_ENVELOPE: int = 120
DEFAULT_MAX_SPARKLINE_POINTS: int = 120
DEFAULT_GAP_LEDGER_LIMIT: int = 50
MAX_FOCUS_NODE_HOPS: int = 3
DEFAULT_FOCUS_NODE_HOPS: int = 2
VALID_FOCUS_MODES: tuple[str, ...] = ("frontier", "gaps", "clusters", "all")
VALID_FEED_SORTS: tuple[str, ...] = ("newest", "most_cited")
MAX_ERROR_SIGNATURE_CHARS: int = 280
MAX_NEGATIVE_MEMORY_ITEMS: int = 8

_LENS_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SAFE_NODE_ID_MAX_CHARS: int = 240
_SAFE_CARD_PART_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# Hub Tier-1 Declarative Mission Lens Export contract (cns.hub.lens.v1)
HUB_LENS_SCHEMA_VERSION: str = "cns.hub.lens.v1"
HUB_LENS_MAX_BYTES: int = 512 * 1024
HUB_LENS_MIN_BYTES: int = 512
HUB_LENS_KINDS: tuple[str, ...] = (
    "lean-proof",
    "experiments-search",
    "reasoning-dialectic",
    "frontier",
    "custom-declarative",
)
HUB_LENS_BLOCK_TYPES: tuple[str, ...] = (
    "kpi_strip",
    "frontier_sparkline",
    "depth_histogram",
    "solution_tree",
    "trajectory_plot",
    "epistemic_feed",
    "gap_ledger",
    "key_value_table",
)
HUB_LENS_HEADLINE_METRICS: tuple[str, ...] = (
    "lemmas_proved",
    "best_metric",
    "resolved_questions",
    "solved_count",
    "cards_done",
    "acceptance_rate",
)
HUB_LENS_FRONTIER_MODES: tuple[str, ...] = ("problem_solving", "delivery")
HUB_LENS_TRAJECTORY_STATUSES: tuple[str, ...] = (
    "keep",
    "beam_keep",
    "discard",
    "backtracked",
    "solved",
    "testing",
    "ready",
    "stuck",
    "blocked",
)
HUB_LENS_FEED_ACTS: tuple[str, ...] = (
    "question",
    "finding",
    "lemma",
    "refutation",
    "synthesis",
    "stuck",
    "plan",
    "answer",
    "decision",
    "claim",
)
HUB_LENS_FEED_STANCES: tuple[str, ...] = ("supports", "disputes")
HUB_LENS_DEFAULT_MAX_NODES: int = 240
HUB_LENS_DEFAULT_MAX_EDGES: int = 600
HUB_LENS_DEFAULT_MAX_GAPS: int = 50
HUB_LENS_DEFAULT_MAX_FEED: int = 80
HUB_LENS_DEFAULT_MAX_TRAJECTORY: int = 200
HUB_LENS_MAX_URL_CHARS: int = 512
HUB_LENS_MANIFEST_MAX_BYTES: int = 16 * 1024

_HTML_SCRIPT_STYLE_RE = re.compile(
    r"<\s*(script|style)\b[^>]*>.*?</\s*\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_RE = re.compile(r"<[^>]*>")
_HTML_UNCLOSED_TAG_RE = re.compile(
    r"<\s*/?\s*(?:script|style|iframe|object|embed|svg|img|link|meta|base|form|input|button|a|div|span|body|html)\b[^>\n]*",
    re.IGNORECASE,
)
_DANGEROUS_SCHEME_RE = re.compile(r"\b(?:javascript|vbscript|data)\s*:", re.IGNORECASE)
_INLINE_HANDLER_RE = re.compile(r"\bon[a-z]{2,24}\s*=", re.IGNORECASE)
_FORBIDDEN_HUB_MARKUP_RE = re.compile(
    r"(<\s*/?\s*(?:script|style|iframe|object|embed|svg|img)\b|\b(?:javascript|vbscript)\s*:|\bon[a-z]{2,24}\s*=)",
    re.IGNORECASE,
)
_BIDI_CONTROL_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
_FORBIDDEN_HUB_EXPORT_KEYS: frozenset[str] = frozenset(
    {"scope_id", "visible_scopes", "viewer_clearance_hash", "control_arms"}
)


class FrontierError(RuntimeError):
    """Base error for Solution Frontier operations."""

    status_code: int = 400


class InvalidLensIdError(FrontierError, ValueError):
    """Raised when a lens identifier fails strict validation."""

    status_code: int = 400


class LensNotFoundError(FrontierError, KeyError):
    """Raised when a requested lens does not exist or has no visible nodes."""

    status_code: int = 404


# ---------------------------------------------------------------------------
# Validation & lattice helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _resolve_root(repo_root: Path | str) -> Path:
    return cns_board.resolve_primary_repo_root(repo_root)


def _effective_viewer(
    viewer: cns_storage.ViewerContext | None,
) -> cns_storage.ViewerContext:
    return viewer if viewer is not None else cns_storage.ViewerContext.local_cli()


def validate_lens_id(lens_id: Any) -> str:
    """Validate canonical lens slug (no path traversal, slashes, or upper case)."""
    raw = str(lens_id or "").strip()
    if not raw or ".." in raw or not _LENS_ID_RE.fullmatch(raw):
        raise InvalidLensIdError(
            f"Invalid lens_id {lens_id!r}; expected lowercase slug matching {_LENS_ID_RE.pattern}"
        )
    return raw


def normalize_state(raw: Any, *, default: str = "ready") -> str:
    clean = str(raw or "").strip().lower()
    return clean if clean in FRONTIER_STATES else default


def normalize_domain(raw: Any, *, default: str = "custom") -> str:
    clean = str(raw or "").strip().lower()
    return clean if clean in FRONTIER_DOMAINS else default


def normalize_epistemic_mark(raw: Any, *, default: str = "claim") -> str:
    clean = str(raw or "").strip().lower()
    return clean if clean in EPISTEMIC_RANK else default


def epistemic_rank(mark: Any) -> int:
    """Return integer rank on the 4-tier epistemic lattice (claim=0 .. kernel=3)."""
    return EPISTEMIC_RANK[normalize_epistemic_mark(mark)]


def epistemic_glyph(mark: Any) -> str:
    """Return canonical visual glyph for a 4-tier epistemic mark."""
    return EPISTEMIC_GLYPHS[normalize_epistemic_mark(mark)]


def epistemic_at_least(mark: Any, minimum_mark: Any) -> bool:
    """Return True iff ``mark >= minimum_mark`` on the epistemic lattice."""
    return epistemic_rank(mark) >= epistemic_rank(minimum_mark)


def strongest_epistemic_mark(mark_a: Any, mark_b: Any) -> str:
    """Monotone join on the 4-tier epistemic lattice (kernel > roundtrip > agreement > claim)."""
    a = normalize_epistemic_mark(mark_a)
    b = normalize_epistemic_mark(mark_b)
    return a if EPISTEMIC_RANK[a] >= EPISTEMIC_RANK[b] else b


def weakest_epistemic_mark(mark_a: Any, mark_b: Any) -> str:
    """Monotone meet on the 4-tier epistemic lattice (weakest link governs composite claims)."""
    a = normalize_epistemic_mark(mark_a)
    b = normalize_epistemic_mark(mark_b)
    return a if EPISTEMIC_RANK[a] <= EPISTEMIC_RANK[b] else b


def fold_strongest_epistemic_mark(marks: Iterable[Any]) -> str:
    """Fold monotone join over ``marks`` (identity is ``claim``)."""
    acc = "claim"
    for m in marks:
        acc = strongest_epistemic_mark(acc, m)
    return acc


def fold_weakest_epistemic_mark(marks: Iterable[Any]) -> str:
    """Fold monotone meet over ``marks`` (empty iterable fails closed to ``claim``)."""
    it = iter(marks)
    try:
        acc = normalize_epistemic_mark(next(it))
    except StopIteration:
        return "claim"
    for m in it:
        acc = weakest_epistemic_mark(acc, m)
    return acc


def can_promote_epistemic_mark(
    current_mark: Any,
    candidate_mark: Any,
    *,
    allow_downgrade: bool = False,
) -> bool:
    """Return True if moving ``current_mark -> candidate_mark`` respects lattice monotonicity."""
    if allow_downgrade:
        return True
    return epistemic_rank(candidate_mark) >= epistemic_rank(current_mark)


# ---------------------------------------------------------------------------
# Epistemic receipt contracts: read-only kernel + blind cross-vendor round-trip
# ---------------------------------------------------------------------------


def _normalize_sha256_hex(raw: Any) -> str | None:
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip()
    if not s:
        return None
    m = _SHA256_PREFIXED_RE.fullmatch(s)
    if not m:
        return None
    return m.group(1).lower()


def normalize_vendor_family(raw: Any) -> str:
    """Normalize a model name or vendor slug to a canonical family (``""`` if unknown).

    Lazily delegates to ``cns_llm_router.resolve_model_family`` so SwarmCNS
    cross-model vendor attribution stays consistent with zero ``sqlite3`` import.
    """
    if raw is None or isinstance(raw, bool):
        return ""
    clean = str(raw).strip()
    if not clean:
        return ""
    try:
        if __package__:
            from . import cns_llm_router
        else:  # pragma: no cover
            import cns_llm_router  # type: ignore[no-redef]
        fam = str(cns_llm_router.resolve_model_family(clean) or "").strip().lower()
        return "" if fam in ("", "unknown") else fam
    except Exception:  # noqa: BLE001 - safe fallback without hard import coupling
        low = clean.lower()
        for prefixes, fam in (
            (("claude", "anthropic"), "anthropic_claude"),
            (("gemini", "google", "neon", "hydrogen", "carbon", "helium"), "google_gemini"),
            (("gpt", "openai", "codex", "o1", "o3", "o4"), "openai"),
            (("grok", "xai"), "xai_grok"),
        ):
            if any(p in low for p in prefixes):
                return fam
        return ""


def validate_roundtrip_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a blind cross-vendor round-trip receipt (``cns.epistemic.roundtrip.v1``).

    Fail-closed contract:
      - Grants ``roundtrip`` (``✓``) ONLY when schema matches, receipt is not
        invalidated, ``blind is True``, both vendor families are known and
        distinct, a deterministic verifier is named, equivalence is explicitly
        verified, and any supplied SHA-256 digests are valid and consistent.
      - Downgrades honestly to ``agreement`` (``≈``) when valid cross-vendor
        models agree without meeting blind/deterministic round-trip requirements
        (unless invalidated, hash-mismatched, or explicitly not equivalent).
      - Otherwise returns ``claim``.
    """
    reasons: list[str] = []
    if not isinstance(receipt, Mapping):
        return {
            "valid": False,
            "epistemic_mark": "claim",
            "epistemic_glyph": EPISTEMIC_GLYPHS["claim"],
            "schema": "",
            "direction": "",
            "subject_id": "",
            "translator_family": "",
            "checker_family": "",
            "blind": False,
            "cross_vendor": False,
            "deterministic_verifier": "",
            "equivalence_verified": False,
            "source_sha256": None,
            "backtranslated_sha256": None,
            "content_sha256": None,
            "reasons": ["invalid_receipt_type"],
        }

    invalidated = receipt.get("invalidated") is True
    if invalidated:
        reasons.append("receipt_invalidated")

    schema = str(receipt.get("schema") or "").strip()
    if schema != ROUNDTRIP_RECEIPT_SCHEMA:
        reasons.append("invalid_schema")

    direction = str(receipt.get("direction") or "").strip().lower()
    if direction not in ROUNDTRIP_DIRECTIONS:
        reasons.append("invalid_direction")

    subject_id = _sanitize_text(receipt.get("subject_id") or receipt.get("node_id") or "", max_chars=_SAFE_NODE_ID_MAX_CHARS)

    raw_translator = receipt.get("translator_family") or receipt.get("translator_model") or ""
    raw_checker = receipt.get("checker_family") or receipt.get("checker_model") or ""
    translator_family = normalize_vendor_family(raw_translator)
    checker_family = normalize_vendor_family(raw_checker)
    if not translator_family:
        reasons.append("unknown_translator_family")
    if not checker_family:
        reasons.append("unknown_checker_family")

    cross_vendor = bool(translator_family and checker_family and translator_family != checker_family)
    if translator_family and checker_family and translator_family == checker_family:
        reasons.append("same_vendor_family")

    blind = receipt.get("blind") is True
    if not blind:
        reasons.append("checker_not_blind")

    det_verifier = _sanitize_text(receipt.get("deterministic_verifier") or "", max_chars=120)
    if not det_verifier:
        reasons.append("missing_deterministic_verifier")

    raw_verdict = receipt.get("equivalence_verdict")
    verdict_norm = str(raw_verdict).strip().lower() if raw_verdict is not None else ""
    eq_flag = receipt.get("equivalence_verified")
    explicit_fail = (verdict_norm in ("not_equivalent", "mismatch", "fail", "failed", "false", "rejected")) or (eq_flag is False)
    equivalence_verified = (not explicit_fail) and (verdict_norm == "equivalent" or eq_flag is True)
    if not equivalence_verified:
        reasons.append("equivalence_not_equivalent" if explicit_fail else "equivalence_not_verified")

    hash_mismatch = False
    raw_src_sha = receipt.get("source_sha256")
    raw_back_sha = receipt.get("backtranslated_sha256")
    raw_content_sha = receipt.get("content_sha256")

    source_sha256: str | None = None
    if raw_src_sha is not None and str(raw_src_sha).strip() != "":
        source_sha256 = _normalize_sha256_hex(raw_src_sha)
        if source_sha256 is None:
            reasons.append("invalid_source_sha256")

    back_sha256: str | None = None
    if raw_back_sha is not None and str(raw_back_sha).strip() != "":
        back_sha256 = _normalize_sha256_hex(raw_back_sha)
        if back_sha256 is None:
            reasons.append("invalid_backtranslated_sha256")

    if source_sha256 is not None and back_sha256 is not None and source_sha256 != back_sha256:
        hash_mismatch = True
        reasons.append("roundtrip_hash_mismatch")

    content_sha256: str | None = None
    if raw_content_sha is not None and str(raw_content_sha).strip() != "":
        content_sha256 = _normalize_sha256_hex(raw_content_sha)
        if content_sha256 is None:
            reasons.append("invalid_content_sha256")
    if content_sha256 is None:
        content_sha256 = source_sha256

    valid = len(reasons) == 0
    if valid:
        mark = "roundtrip"
    elif (
        not invalidated
        and cross_vendor
        and not explicit_fail
        and not hash_mismatch
        and "invalid_source_sha256" not in reasons
        and "invalid_backtranslated_sha256" not in reasons
        and "invalid_content_sha256" not in reasons
        and "invalid_schema" not in reasons
        and equivalence_verified
    ):
        # Cross-vendor models reached verified agreement, but lacked blind or deterministic round-trip proof.
        mark = "agreement"
    else:
        mark = "claim"

    return {
        "valid": valid,
        "epistemic_mark": mark,
        "epistemic_glyph": EPISTEMIC_GLYPHS[mark],
        "schema": schema,
        "direction": direction,
        "subject_id": subject_id,
        "translator_family": translator_family,
        "checker_family": checker_family,
        "blind": blind,
        "cross_vendor": cross_vendor,
        "deterministic_verifier": det_verifier,
        "equivalence_verified": equivalence_verified,
        "source_sha256": source_sha256,
        "backtranslated_sha256": back_sha256,
        "content_sha256": content_sha256,
        "reasons": reasons,
    }


def parse_roundtrip_receipt(source: Mapping[str, Any] | str | Path) -> dict[str, Any]:
    """Parse and validate a round-trip receipt from a mapping, JSON string, or file path.

    Refuses symlinks and files exceeding ``MAX_ROUNDTRIP_RECEIPT_BYTES``.
    """
    if isinstance(source, Mapping):
        return validate_roundtrip_receipt(source)

    if isinstance(source, Path):
        if source.is_symlink():
            out = validate_roundtrip_receipt({})
            out["reasons"] = ["symlink_refused"]
            return out
        if not source.is_file():
            out = validate_roundtrip_receipt({})
            out["reasons"] = ["receipt_not_found"]
            return out
        try:
            st = source.stat()
            if st.st_size > MAX_ROUNDTRIP_RECEIPT_BYTES:
                out = validate_roundtrip_receipt({})
                out["reasons"] = ["receipt_too_large"]
                return out
            raw_text = cns_board._spi_read_text(
                source.parent,
                source,
                max_bytes=MAX_ROUNDTRIP_RECEIPT_BYTES,
            )
        except OSError:
            out = validate_roundtrip_receipt({})
            out["reasons"] = ["receipt_read_error"]
            return out
        if raw_text is None:
            out = validate_roundtrip_receipt({})
            out["reasons"] = ["receipt_read_error"]
            return out
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError:
            out = validate_roundtrip_receipt({})
            out["reasons"] = ["invalid_json"]
            return out
        return validate_roundtrip_receipt(parsed)

    if isinstance(source, str):
        try:
            parsed = json.loads(source)
        except json.JSONDecodeError:
            out = validate_roundtrip_receipt({})
            out["reasons"] = ["invalid_json"]
            return out
        return validate_roundtrip_receipt(parsed)

    out = validate_roundtrip_receipt({})
    out["reasons"] = ["invalid_receipt_type"]
    return out


def inspect_proof_verify_receipt(
    receipt_path: Path | str,
    *,
    raw_ref: str | None = None,
    recorded_hash: str | None = None,
    expected_card_id: str | None = None,
    expected_epic_name: str | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Read-only inspection of a constitutional ``cns_proof`` verification receipt.

    Delegates strictly read-only to ``cns_proof.parse_verify_receipt`` without
    mutating ``cns_proof.py`` or repository state.
    """
    p = Path(receipt_path)
    if p.is_symlink():
        return {
            "valid": False,
            "epistemic_mark": "claim",
            "epistemic_glyph": EPISTEMIC_GLYPHS["claim"],
            "status": "INVALID",
            "exit_code": None,
            "hash_matches": False,
            "receipt_schema": "",
            "card_id": None,
            "epic_name": None,
            "sha256": None,
            "owned_files_sha256": None,
            "reasons": ["symlink_refused"],
        }
    try:
        if __package__:
            from . import cns_proof
        else:  # pragma: no cover
            import cns_proof  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return {
            "valid": False,
            "epistemic_mark": "claim",
            "epistemic_glyph": EPISTEMIC_GLYPHS["claim"],
            "status": "UNAVAILABLE",
            "exit_code": None,
            "hash_matches": False,
            "receipt_schema": "",
            "card_id": None,
            "epic_name": None,
            "sha256": None,
            "owned_files_sha256": None,
            "reasons": ["cns_proof_unavailable"],
        }

    parsed = cns_proof.parse_verify_receipt(
        p,
        raw_ref or p.name,
        recorded_hash,
        expected_card_id=expected_card_id,
        expected_epic_name=expected_epic_name,
        repo_root=repo_root,
    )
    if not isinstance(parsed, Mapping):
        return {
            "valid": False,
            "epistemic_mark": "claim",
            "epistemic_glyph": EPISTEMIC_GLYPHS["claim"],
            "status": "INVALID",
            "exit_code": None,
            "hash_matches": False,
            "receipt_schema": "",
            "card_id": None,
            "epic_name": None,
            "sha256": None,
            "owned_files_sha256": None,
            "reasons": ["unparseable_verify_receipt"],
        }

    reasons: list[str] = []
    if str(parsed.get("status") or "").upper() not in _VERIFY_RECEIPT_PASS_STATUSES:
        reasons.append("status_not_pass")
    if parsed.get("exit_code") != 0:
        reasons.append("nonzero_exit_code")
    if not parsed.get("hash_matches"):
        reasons.append("hash_mismatch")
    if parsed.get("card_matches") is False:
        reasons.append("card_mismatch")
    if parsed.get("epic_matches") is False:
        reasons.append("epic_mismatch")
    if str(parsed.get("holdout_gate") or "").upper() == "FAIL":
        reasons.append("holdout_gate_failed")
    if parsed.get("duration_invalid"):
        reasons.append("duration_invalid")

    is_valid = bool(parsed.get("valid")) and not reasons
    mark = "kernel" if is_valid else "claim"
    return {
        "valid": is_valid,
        "epistemic_mark": mark,
        "epistemic_glyph": EPISTEMIC_GLYPHS[mark],
        "status": str(parsed.get("status") or "UNKNOWN"),
        "exit_code": parsed.get("exit_code"),
        "hash_matches": bool(parsed.get("hash_matches")),
        "receipt_schema": str(parsed.get("receipt_schema") or ""),
        "card_id": parsed.get("card_id"),
        "epic_name": parsed.get("epic_name"),
        "sha256": parsed.get("sha256"),
        "owned_files_sha256": parsed.get("owned_files_sha256"),
        "reasons": reasons,
    }


def classify_epistemic_evidence(
    *,
    kernel_receipt: Mapping[str, Any] | Path | str | None = None,
    verify_receipt: Mapping[str, Any] | Path | str | None = None,
    roundtrip_receipt: Mapping[str, Any] | Path | str | None = None,
    independent_models: Sequence[Any] | None = None,
    peer_reviewed: bool = False,
    invalidate_mark: bool = False,
) -> dict[str, Any]:
    """Compute the honest strongest epistemic mark backed by concrete evidence."""
    if invalidate_mark:
        return {
            "epistemic_mark": "claim",
            "epistemic_glyph": EPISTEMIC_GLYPHS["claim"],
            "rank": 0,
            "evidence_sources": [],
            "reasons": ["mark_invalidated"],
            "roundtrip_validation": None,
            "kernel_validation": None,
        }

    mark = "claim"
    sources: list[str] = []
    reasons: list[str] = []
    rt_val: dict[str, Any] | None = None
    kv_val: dict[str, Any] | None = None

    for label, cand in (("kernel_receipt", kernel_receipt), ("verify_receipt", verify_receipt)):
        if cand is None:
            continue
        if isinstance(cand, (Path, str)):
            res = inspect_proof_verify_receipt(cand)
            kv_val = res
            if res["valid"]:
                mark = strongest_epistemic_mark(mark, "kernel")
                sources.append(label)
            else:
                reasons.extend(res["reasons"])
        elif isinstance(cand, Mapping):
            kv_valid = bool(cand.get("valid"))
            st_raw = cand.get("status")
            st_ok = st_raw is None or str(st_raw).strip().upper() in _VERIFY_RECEIPT_PASS_STATUSES
            ec_raw = cand.get("exit_code")
            ec_ok = ec_raw is None or ec_raw == 0
            hm_raw = cand.get("hash_matches")
            hm_ok = hm_raw is None or hm_raw is True
            if kv_valid and st_ok and ec_ok and hm_ok:
                mark = strongest_epistemic_mark(mark, "kernel")
                sources.append(label)
                kv_val = {"valid": True, "epistemic_mark": "kernel", "reasons": []}
            else:
                k_reasons: list[str] = []
                if not kv_valid:
                    k_reasons.append("kernel_receipt_invalid")
                if not st_ok:
                    k_reasons.append("status_not_pass")
                if not ec_ok:
                    k_reasons.append("nonzero_exit_code")
                if not hm_ok:
                    k_reasons.append("hash_mismatch")
                reasons.extend(k_reasons)
                kv_val = {"valid": False, "epistemic_mark": "claim", "reasons": k_reasons}

    if roundtrip_receipt is not None:
        rt_val = parse_roundtrip_receipt(roundtrip_receipt)
        if rt_val["epistemic_mark"] != "claim":
            mark = strongest_epistemic_mark(mark, rt_val["epistemic_mark"])
            sources.append("roundtrip_receipt" if rt_val["valid"] else "roundtrip_agreement")
        if rt_val["reasons"]:
            reasons.extend(rt_val["reasons"])

    distinct_models = list(
        dict.fromkeys(
            _sanitize_text(m, 80).lower()
            for m in (independent_models or ())
            if str(m or "").strip()
        )
    )
    if len(distinct_models) >= 2:
        mark = strongest_epistemic_mark(mark, "agreement")
        sources.append("independent_models")

    if peer_reviewed:
        mark = strongest_epistemic_mark(mark, "agreement")
        sources.append("peer_reviewed")

    return {
        "epistemic_mark": mark,
        "epistemic_glyph": EPISTEMIC_GLYPHS[mark],
        "rank": EPISTEMIC_RANK[mark],
        "evidence_sources": sources,
        "reasons": reasons,
        "roundtrip_validation": rt_val,
        "kernel_validation": kv_val,
    }


def normalize_control_arm(raw: Any) -> str | None:
    if raw is None:
        return None
    clean = str(raw).strip().lower()
    if not clean:
        return None
    if clean in VALID_CONTROL_ARMS:
        return clean
    return None


def _sanitize_text(raw: Any, max_chars: int = MAX_ERROR_SIGNATURE_CHARS) -> str:
    if raw is None:
        return ""
    text = str(raw)
    try:
        text = cns_security.sanitize_untrusted_text(text)
    except Exception:  # noqa: BLE001
        text = "".join(ch for ch in text if ch >= " " or ch in "\n\t")
    text = " ".join(text.split())
    if len(text) > max_chars:
        return text[: max(0, max_chars - 1)].rstrip() + "\u2026"
    return text


def _normalize_scope_fail_closed(raw_scope: Any, *, default: str = cns_storage.SCOPE_LOCAL_PRIVATE) -> str:
    if raw_scope is None:
        return default
    clean = str(raw_scope).strip()
    if not clean:
        return default
    try:
        return cns_storage.validate_scope_id(clean)
    except Exception:  # noqa: BLE001
        return cns_storage.SCOPE_LOCAL_PRIVATE


def _scope_hash(scope_id: str) -> str:
    return hashlib.sha256(scope_id.encode("utf-8")).hexdigest()[:16]


def _positive_int(raw: Any, default: int, *, minimum: int = 1, maximum: int = 100_000) -> int:
    if isinstance(raw, bool) or raw is None:
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    if val < minimum:
        return minimum
    if val > maximum:
        return maximum
    return val


def load_frontier_config(
    repo_root: Path | str,
    *,
    config_path: Path | None = None,
) -> dict[str, int]:
    """Load optional ``frontier:`` settings from repo config with safe defaults."""
    defaults = {
        "gap_threshold": DEFAULT_GAP_THRESHOLD,
        "gap_min_models": DEFAULT_GAP_MIN_MODELS,
        "sparkline_buckets": DEFAULT_SPARKLINE_BUCKETS,
        "max_nodes_per_lens": DEFAULT_MAX_NODES_PER_LENS,
    }
    try:
        root = _resolve_root(repo_root)
        cfg = cns_config.load_repo_config(config_path, repo_root=root)
    except Exception:  # noqa: BLE001
        return defaults
    raw = cfg.get("frontier") if isinstance(cfg, Mapping) else None
    if not isinstance(raw, Mapping):
        return defaults
    return {
        "gap_threshold": _positive_int(raw.get("gap_threshold"), DEFAULT_GAP_THRESHOLD, minimum=1, maximum=100),
        "gap_min_models": _positive_int(raw.get("gap_min_models"), DEFAULT_GAP_MIN_MODELS, minimum=1, maximum=20),
        "sparkline_buckets": _positive_int(raw.get("sparkline_buckets"), DEFAULT_SPARKLINE_BUCKETS, minimum=2, maximum=64),
        "max_nodes_per_lens": _positive_int(
            raw.get("max_nodes_per_lens"), DEFAULT_MAX_NODES_PER_LENS, minimum=10, maximum=20_000
        ),
    }


# ---------------------------------------------------------------------------
# Multi-Scope Substrate SPI checks (zero hidden-scope leakage)
# ---------------------------------------------------------------------------


def _get_registry_safe(
    repo_root: Path,
    registry: cns_storage.StoreRegistry | None = None,
) -> cns_storage.StoreRegistry | None:
    if registry is not None:
        return registry
    try:
        return cns_storage.StoreRegistry.for_repo(repo_root)
    except Exception:  # noqa: BLE001
        return None


def _mount_is_locked(mount_reg: Any, viewer: cns_storage.ViewerContext) -> bool:
    """Return True if a mount's scope is locked or uncleared for ``viewer``."""
    try:
        m_scope = _normalize_scope_fail_closed(getattr(mount_reg, "default_scope", None))
        if not viewer.can_see(m_scope):
            return True
        if viewer.is_static_export and m_scope != cns_storage.SCOPE_PUBLIC:
            return True
        prov = mount_reg.provider
        if getattr(prov, "locked", False) or getattr(prov, "is_locked", False):
            return True
    except Exception:  # noqa: BLE001 - fail closed
        return True
    return False


def locked_mount_scopes(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    registry: cns_storage.StoreRegistry | None = None,
) -> set[str]:
    """Return scope IDs belonging to mounts that are locked or uncleared for ``viewer``."""
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    reg = _get_registry_safe(root, registry)
    if reg is None:
        return set()
    locked: set[str] = set()
    for mid in reg.list_mounts():
        try:
            mreg = reg.get_mount(mid)
            m_scope = _normalize_scope_fail_closed(getattr(mreg, "default_scope", None))
            if _mount_is_locked(mreg, eff_viewer):
                locked.add(m_scope)
                locked.add(f"mount:{mid}")
        except Exception:  # noqa: BLE001
            locked.add(f"mount:{mid}")
    return locked


def viewer_has_no_disk_index_mount(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    registry: cns_storage.StoreRegistry | None = None,
) -> bool:
    """Return True if any mount visible to ``viewer`` sets ``allow_plaintext_disk_index=False``.

    Fails closed (returns True) if a mount exposes ``allow_plaintext_disk_index=False``
    and its ``default_scope`` cannot be determined safely.
    """
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    reg = _get_registry_safe(root, registry)
    if reg is None:
        # Invalid storage configuration: fail closed with no-store.
        return True
    for mid in reg.list_mounts():
        try:
            mreg = reg.get_mount(mid)
            caps = mreg.provider.capabilities()
            if getattr(caps, "allow_plaintext_disk_index", True):
                continue
            raw_scope = getattr(mreg, "default_scope", None)
            if not raw_scope:
                return True
            m_scope = _normalize_scope_fail_closed(raw_scope)
            if eff_viewer.can_see(m_scope) and not (
                eff_viewer.is_static_export and m_scope != cns_storage.SCOPE_PUBLIC
            ):
                return True
        except Exception:  # noqa: BLE001 - fail closed
            return True
    return False


def _scope_allowed(
    scope_id: Any,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
    *,
    default: str = cns_storage.SCOPE_LOCAL_PRIVATE,
) -> bool:
    norm = _normalize_scope_fail_closed(scope_id, default=default)
    if viewer.is_static_export and norm != cns_storage.SCOPE_PUBLIC:
        return False
    if norm in locked_scopes:
        return False
    return bool(viewer.can_see(norm))


# ---------------------------------------------------------------------------
# Node construction & attempt-honesty accounting
# ---------------------------------------------------------------------------


def _empty_attempts() -> dict[str, int]:
    return {
        "total": 0,
        "passed": 0,
        "failed": 0,
        "discarded": 0,
        "active_races": 0,
    }


def _normalize_attempts(raw: Any) -> dict[str, int]:
    out = _empty_attempts()
    if isinstance(raw, Mapping):
        for k in ("total", "passed", "failed", "discarded", "active_races"):
            val = raw.get(k, 0)
            if not isinstance(val, bool):
                try:
                    out[k] = max(0, int(val))
                except (TypeError, ValueError):
                    pass
    floor_total = out["passed"] + out["failed"] + out["discarded"]
    if out["total"] < floor_total:
        out["total"] = floor_total
    return out


def _make_node(
    *,
    node_id: str,
    lens_id: str,
    domain: str,
    state: str,
    epistemic_mark: str = "claim",
    depth: int = 0,
    title: str = "",
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    source: str = "custom",
    parents: Sequence[str] | None = None,
    children: Sequence[str] | None = None,
    relations: Sequence[Mapping[str, Any]] | None = None,
    attempts: Mapping[str, Any] | None = None,
    models_tried: Sequence[str] | None = None,
    control_arm: str | None = None,
    error_signature: str = "",
    negative_memory: Sequence[str] | None = None,
    locked: bool = False,
    metric: Mapping[str, Any] | None = None,
    updated_at: str = "",
    seq: int = 0,
    epic: str = "",
    card_id: str = "",
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    norm_mark = normalize_epistemic_mark(epistemic_mark)
    norm_node: dict[str, Any] = {
        "node_id": str(node_id)[:_SAFE_NODE_ID_MAX_CHARS],
        "lens_id": lens_id,
        "domain": normalize_domain(domain),
        "state": normalize_state(state),
        "epistemic_mark": norm_mark,
        "epistemic_glyph": EPISTEMIC_GLYPHS[norm_mark],
        "depth": max(0, int(depth or 0)),
        "title": _sanitize_text(title or node_id, max_chars=200),
        "scope_id": _normalize_scope_fail_closed(scope_id, default=cns_storage.SCOPE_LOCAL_PRIVATE),
        "source": str(source or "custom"),
        "parents": list(dict.fromkeys(str(p) for p in (parents or ()) if p)),
        "children": list(dict.fromkeys(str(c) for c in (children or ()) if c)),
        "relations": _dedupe_relations(relations or ()),
        "attempts": _normalize_attempts(attempts),
        "models_tried": list(
            dict.fromkeys(_sanitize_text(m, 80) for m in (models_tried or ()) if str(m or "").strip())
        ),
        "control_arm": normalize_control_arm(control_arm),
        "error_signature": _sanitize_text(error_signature),
        "negative_memory": [
            s for s in (_sanitize_text(x) for x in (negative_memory or ())) if s
        ][-MAX_NEGATIVE_MEMORY_ITEMS:],
        "locked": bool(locked),
        "updated_at": str(updated_at or ""),
        "seq": int(seq or 0),
    }
    if metric:
        norm_node["metric"] = dict(metric)
    if epic:
        norm_node["epic"] = str(epic)
    if card_id:
        norm_node["card_id"] = str(card_id)
    if extra:
        norm_node["meta"] = {str(k): v for k, v in extra.items()}
    return norm_node


def _dedupe_relations(raw_rels: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, str]] = []
    for r in raw_rels:
        if not isinstance(r, Mapping):
            continue
        rtype = str(r.get("type") or r.get("rel") or "").strip().lower()
        target = str(r.get("target") or r.get("to") or "").strip()
        if not rtype or not target:
            continue
        if rtype not in RELATION_TYPES:
            rtype = "depends_on"
        key = (rtype, target)
        if key in seen:
            continue
        seen.add(key)
        out.append({"type": rtype, "target": target})
    return out


def _sync_parent_children_edges(nodes_by_id: dict[str, dict[str, Any]]) -> None:
    """Populate inverse ``children`` links cleanly from ``parents``."""
    for nid, node in nodes_by_id.items():
        for pid in node["parents"]:
            parent = nodes_by_id.get(pid)
            if parent is not None and nid not in parent["children"]:
                parent["children"].append(nid)


def _compute_topological_depths(
    nodes_by_id: dict[str, dict[str, Any]],
    *,
    dep_rel_types: frozenset[str] = frozenset({"imports", "depends_on", "uses_decl", "derives_from", "supports"}),
) -> None:
    """Assign topological depth (0 = leaves, max = root/goal) safely even on cyclic graphs."""
    if not nodes_by_id:
        return
    deps: dict[str, set[str]] = {nid: set() for nid in nodes_by_id}
    rdeps: dict[str, set[str]] = {nid: set() for nid in nodes_by_id}
    for nid, node in nodes_by_id.items():
        for pid in node["parents"]:
            if pid in nodes_by_id and pid != nid:
                deps[nid].add(pid)
                rdeps[pid].add(nid)
        for rel in node["relations"]:
            if rel["type"] in dep_rel_types:
                tgt = rel["target"]
                if tgt in nodes_by_id and tgt != nid:
                    deps[nid].add(tgt)
                    rdeps[tgt].add(nid)

    indeg: dict[str, int] = {nid: len(ds) for nid, ds in deps.items()}
    q: deque[str] = deque(sorted(nid for nid, d in indeg.items() if d == 0))
    depth: dict[str, int] = {}
    while q:
        cur = q.popleft()
        cur_d = depth.get(cur, 0)
        depth[cur] = cur_d
        for nxt in sorted(rdeps[cur]):
            cand = cur_d + 1
            if cand > depth.get(nxt, 0):
                depth[nxt] = cand
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                q.append(nxt)

    for nid, node in nodes_by_id.items():
        if nid in depth and node["depth"] == 0:
            node["depth"] = depth[nid]
        elif nid in depth and depth[nid] > node["depth"]:
            node["depth"] = depth[nid]


# ---------------------------------------------------------------------------
# Filesystem paths for optional custom append-only streams
# ---------------------------------------------------------------------------


def _frontier_dir(root: Path) -> Path:
    return cns_board.board_dir(root) / FRONTIER_DIR_NAME


def _stream_path(root: Path, lens_id: str, scope_id: str) -> Path:
    safe_lens = validate_lens_id(lens_id)
    norm_scope = _normalize_scope_fail_closed(scope_id, default=cns_storage.SCOPE_LOCAL_PRIVATE)
    fdir = _frontier_dir(root)
    if norm_scope == cns_storage.SCOPE_PUBLIC:
        return fdir / f"{safe_lens}.jsonl"
    return fdir / "scopes" / _scope_hash(norm_scope) / f"{safe_lens}.jsonl"


def _discover_stream_files(root: Path, lens_id: str | None = None) -> list[tuple[str, Path]]:
    """Return ``(lens_id, path)`` for public and scope-partitioned custom frontier JSONL streams."""
    fdir = _frontier_dir(root)
    if not fdir.is_dir() or fdir.is_symlink():
        return []
    wanted = validate_lens_id(lens_id) if lens_id is not None else None
    found: list[tuple[str, Path]] = []

    def _scan_dir(d: Path) -> None:
        if not d.is_dir() or d.is_symlink():
            return
        for child in sorted(d.iterdir()):
            if not child.is_file() or child.is_symlink() or child.suffix != ".jsonl":
                continue
            stem = child.stem
            if not _LENS_ID_RE.fullmatch(stem):
                continue
            if wanted is not None and stem != wanted:
                continue
            found.append((stem, child))

    _scan_dir(fdir)
    scopes_dir = fdir / "scopes"
    if scopes_dir.is_dir() and not scopes_dir.is_symlink():
        for sc_dir in sorted(scopes_dir.iterdir()):
            _scan_dir(sc_dir)
    return found


def _load_jsonl_safe(root: Path, path: Path) -> list[dict[str, Any]]:
    raw = cns_board._spi_read_text(root, path)
    if not raw:
        return []
    out: list[dict[str, Any]] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


# ---------------------------------------------------------------------------
# Public write API: emit_frontier_event
# ---------------------------------------------------------------------------


def _next_stream_seq(root: Path) -> int:
    meta_path = _frontier_dir(root) / "meta.json"
    raw = cns_board._spi_read_text(root, meta_path)
    next_seq = 1
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                next_seq = max(1, int(parsed.get("next_seq") or 1))
        except (json.JSONDecodeError, TypeError, ValueError):
            next_seq = 1
    cns_board._spi_write_json(
        root,
        meta_path,
        {"version": FRONTIER_SCHEMA_VERSION, "next_seq": next_seq + 1, "updated_at": _utc_now_iso()},
        scope_id=cns_storage.SCOPE_PUBLIC,
        indent=None,
    )
    return next_seq


def emit_frontier_event(
    repo_root: Path | str,
    *,
    lens_id: str,
    node_id: str,
    state: str,
    domain: str = "custom",
    epistemic_mark: str = "claim",
    title: str = "",
    depth: int = 0,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    parents: Sequence[str] | None = None,
    relations: Sequence[Mapping[str, Any]] | None = None,
    outcome: str | None = None,
    model: str = "",
    control_arm: str | None = None,
    error_signature: str = "",
    negative_memory: str = "",
    active_races: int = 0,
    invalidate_mark: bool = False,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a structured node event to ``.cns-board/frontier/<lens>.jsonl`` (scope-partitioned)."""
    root = _resolve_root(repo_root)
    safe_lens = validate_lens_id(lens_id)
    clean_node = str(node_id or "").strip()
    if not clean_node or len(clean_node) > _SAFE_NODE_ID_MAX_CHARS:
        raise FrontierError(f"Invalid node_id {node_id!r}")
    clean_state = str(state or "").strip().lower()
    if clean_state not in FRONTIER_STATES:
        raise FrontierError(
            f"Invalid state {state!r}; expected one of {', '.join(FRONTIER_STATES)}"
        )
    clean_domain = str(domain or "custom").strip().lower()
    if clean_domain not in FRONTIER_DOMAINS:
        raise FrontierError(
            f"Invalid domain {domain!r}; expected one of {', '.join(FRONTIER_DOMAINS)}"
        )
    clean_mark = str(epistemic_mark or "claim").strip().lower()
    if clean_mark not in EPISTEMIC_RANK:
        raise FrontierError(
            f"Invalid epistemic_mark {epistemic_mark!r}; expected one of {', '.join(EPISTEMIC_MARKS)}"
        )
    norm_scope = cns_storage.validate_scope_id(str(scope_id or cns_storage.SCOPE_PUBLIC).strip())
    norm_arm: str | None = None
    if control_arm is not None and str(control_arm).strip():
        norm_arm = normalize_control_arm(control_arm)
        if norm_arm is None:
            raise FrontierError(
                f"Invalid control_arm {control_arm!r}; expected one of {', '.join(VALID_CONTROL_ARMS)}"
            )
    norm_outcome = str(outcome or "").strip().lower() or None
    if norm_outcome is not None and norm_outcome not in ("pass", "fail", "discard", "race"):
        raise FrontierError(
            f"Invalid outcome {outcome!r}; expected pass, fail, discard, or race"
        )

    target = _stream_path(root, safe_lens, norm_scope)
    if target.is_symlink() or target.parent.is_symlink():
        raise FrontierError(f"Refusing symlinked frontier stream path: {target}")
    fdir = _frontier_dir(root)
    if fdir.is_symlink():
        raise FrontierError(f"Refusing symlinked frontier directory: {fdir}")

    seq = _next_stream_seq(root)
    event: dict[str, Any] = {
        "schema_version": FRONTIER_SCHEMA_VERSION,
        "seq": seq,
        "ts": _utc_now_iso(),
        "lens_id": safe_lens,
        "node_id": clean_node,
        "domain": clean_domain,
        "state": clean_state,
        "epistemic_mark": clean_mark,
        "depth": max(0, int(depth or 0)),
        "title": _sanitize_text(title or clean_node, max_chars=200),
        "scope_id": norm_scope,
        "parents": [str(p).strip() for p in (parents or ()) if str(p).strip()],
        "relations": _dedupe_relations(relations or ()),
        "outcome": norm_outcome,
        "model": _sanitize_text(model, max_chars=80),
        "control_arm": norm_arm,
        "error_signature": _sanitize_text(error_signature),
        "negative_memory": _sanitize_text(negative_memory),
        "active_races": max(0, int(active_races or 0)),
        "invalidate_mark": bool(invalidate_mark),
    }
    if meta:
        event["meta"] = dict(meta)
    cns_board._spi_append_jsonl(root, target, event, scope_id=norm_scope)
    return event


# ---------------------------------------------------------------------------
# Adapters: Lean, Experiments, Theory/Dialectic, Custom Stream, Cortex, Rewind
# ---------------------------------------------------------------------------


def _load_module_hooks_map(
    root: Path,
    *,
    config_path: Path | None = None,
    extra_module_hooks: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        cfg = cns_config.load_repo_config(config_path, repo_root=root)
        for name, mod in cns_config.module_hooks_by_name(repo_root=root, config=cfg):
            out[name] = mod
    except Exception:  # noqa: BLE001 - optional modules degrade cleanly
        pass
    if extra_module_hooks:
        for name, mod in extra_module_hooks.items():
            out[str(name)] = mod
    return out


_CORE_SCOPE_RANK: dict[str, int] = {
    cns_storage.SCOPE_PUBLIC: 0,
    cns_storage.SCOPE_REPO_PRIVATE: 1,
    cns_storage.SCOPE_LOCAL_PRIVATE: 2,
}


def _stricter_scope(scope_a: Any, scope_b: Any) -> str:
    """Fail-closed scope join: returns the stricter scope (or ``local_private`` on conflict)."""
    a = _normalize_scope_fail_closed(scope_a, default=cns_storage.SCOPE_LOCAL_PRIVATE)
    b = _normalize_scope_fail_closed(scope_b, default=cns_storage.SCOPE_LOCAL_PRIVATE)
    if a == b:
        return a
    if a == cns_storage.SCOPE_LOCAL_PRIVATE or b == cns_storage.SCOPE_LOCAL_PRIVATE:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    a_core = a in _CORE_SCOPE_RANK
    b_core = b in _CORE_SCOPE_RANK
    if a_core and b_core:
        return a if _CORE_SCOPE_RANK[a] >= _CORE_SCOPE_RANK[b] else b
    if a_core and not b_core:
        return b
    if b_core and not a_core:
        return a
    # Two distinct isolated namespaces (e.g., tenant:a vs mount:b) fail closed.
    return cns_storage.SCOPE_LOCAL_PRIVATE


def _resolve_epic_mount_scope(
    root: Path,
    ep: Any,
    *,
    registry: cns_storage.StoreRegistry | None,
) -> str | None:
    """Return a non-default mount's ``default_scope`` if ``ep`` lives on or binds to that mount."""
    if registry is None:
        return None
    ep_candidates: list[str] = []
    ep_name = str(getattr(ep, "name", "") or "").strip()
    if ep_name:
        ep_candidates.append(ep_name)
    ep_root_raw = getattr(ep, "root", None)
    if ep_root_raw is not None:
        ep_dir_name = Path(ep_root_raw).name.strip()
        if ep_dir_name and ep_dir_name not in ep_candidates:
            ep_candidates.append(ep_dir_name)
    for cand_id in ep_candidates:
        mount_id = registry.mount_for_epic(cand_id)
        if mount_id and mount_id != cns_storage.DEFAULT_MOUNT and registry.has_mount(mount_id):
            mreg = registry.get_mount(mount_id)
            return _normalize_scope_fail_closed(
                getattr(mreg, "default_scope", None),
                default=cns_storage.SCOPE_LOCAL_PRIVATE,
            )
    if ep_root_raw is None:
        return None
    try:
        ep_root_res = Path(ep_root_raw).expanduser().resolve()
    except OSError:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    matched_scope: str | None = None
    for mid in registry.list_mounts():
        if mid == cns_storage.DEFAULT_MOUNT:
            continue
        try:
            mreg = registry.get_mount(mid)
            m_root = getattr(mreg, "root_path", None)
            if m_root is None:
                continue
            m_root_res = Path(m_root).expanduser().resolve()
            if ep_root_res == m_root_res or m_root_res in ep_root_res.parents:
                ms = _normalize_scope_fail_closed(
                    getattr(mreg, "default_scope", None),
                    default=cns_storage.SCOPE_LOCAL_PRIVATE,
                )
                matched_scope = ms if matched_scope is None else _stricter_scope(matched_scope, ms)
        except Exception:  # noqa: BLE001
            return cns_storage.SCOPE_LOCAL_PRIVATE
    return matched_scope


def _resolve_authoritative_epic_scope(
    root: Path,
    ep: Any,
    *,
    epic_mod: Any,
    registry: cns_storage.StoreRegistry | None,
    ep_is_priv: bool,
) -> str:
    """Resolve epic scope from ``EPIC.md``, private-stream root, and mount ``default_scope``."""
    ep_scope = cns_storage.SCOPE_LOCAL_PRIVATE if ep_is_priv else cns_storage.SCOPE_PUBLIC
    if registry is None:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    try:
        raw_ep_scope = epic_mod._resolve_epic_scope_from_disk(root, ep, is_priv=ep_is_priv)
        ep_scope = _normalize_scope_fail_closed(
            raw_ep_scope, default=cns_storage.SCOPE_LOCAL_PRIVATE
        )
    except Exception:  # noqa: BLE001
        return cns_storage.SCOPE_LOCAL_PRIVATE
    mount_scope = _resolve_epic_mount_scope(root, ep, registry=registry)
    if mount_scope is not None:
        ep_scope = _stricter_scope(ep_scope, mount_scope)
    if ep_is_priv:
        ep_scope = _stricter_scope(ep_scope, cns_storage.SCOPE_LOCAL_PRIVATE)
    return ep_scope


def _build_epic_scope_map(
    root: Path,
    *,
    registry: cns_storage.StoreRegistry | None = None,
) -> dict[str, str]:
    """Return ``{epic_name: authoritative_scope_id}`` across all board epics."""
    try:
        if __package__:
            from . import cns_privacy
            from . import epic as epic_mod
        else:  # pragma: no cover
            import cns_privacy  # type: ignore[no-redef]
            import epic as epic_mod  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return {}
    eff_reg = registry if registry is not None else _get_registry_safe(root, None)
    policy = cns_privacy.load_privacy_policy(root)
    configured_streams = cns_privacy._load_all_configured_streams(root)
    out: dict[str, str] = {}
    try:
        epics = epic_mod._iter_repo_epics_for_board(root)
    except Exception:  # noqa: BLE001
        return out
    for ep in epics:
        ep_keys: list[str] = []
        ep_name = str(getattr(ep, "name", "") or "").strip()
        if ep_name:
            ep_keys.append(ep_name)
        ep_root_raw = getattr(ep, "root", None)
        if ep_root_raw is not None:
            ep_dir_name = Path(ep_root_raw).name.strip()
            if ep_dir_name and ep_dir_name not in ep_keys:
                ep_keys.append(ep_dir_name)
        if not ep_keys:
            continue
        try:
            ep_is_priv = bool(cns_config._is_private_epic_root(ep.root, repo_root=root))
            in_priv_stream = bool(
                cns_privacy.is_epic_in_private_stream(
                    root, ep.root, policy=policy, configured_streams=configured_streams
                )
            )
            ep_scope = _resolve_authoritative_epic_scope(
                root,
                ep,
                epic_mod=epic_mod,
                registry=eff_reg,
                ep_is_priv=(ep_is_priv or in_priv_stream),
            )
        except Exception:  # noqa: BLE001
            ep_scope = cns_storage.SCOPE_LOCAL_PRIVATE
        for key in ep_keys:
            if key in out:
                out[key] = _stricter_scope(out[key], ep_scope)
            else:
                out[key] = ep_scope
    return out


def _project_lean_adapter(
    root: Path,
    hooks_map: Mapping[str, Any],
    *,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
) -> dict[str, dict[str, Any]]:
    lean_hook = hooks_map.get("lean")
    if lean_hook is None or not hasattr(lean_hook, "site_snapshot"):
        return {}
    excl_priv = bool(viewer.is_static_export or not viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE))
    if excl_priv and not _scope_allowed(cns_storage.SCOPE_PUBLIC, viewer, locked_scopes):
        return {}
    try:
        snap = lean_hook.site_snapshot(root, exclude_private=excl_priv)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(snap, Mapping):
        return {}

    # Optional deeper DAG metadata (module import edges, locked files) if exposed on hook module.
    dag_file_locked: dict[str, bool] = {}
    dag_mod_imports: dict[str, list[str]] = {}
    lean_dag_mod = getattr(lean_hook, "lean_dag", None)
    if lean_dag_mod is not None and hasattr(lean_dag_mod, "build_lean_dag"):
        try:
            dag = lean_dag_mod.build_lean_dag(root)
            for rel_p, finfo in getattr(dag, "files", {}).items():
                dag_file_locked[str(rel_p)] = bool(getattr(finfo, "locked", False))
            for mod_name, imps in getattr(dag, "module_imports", {}).items():
                dag_mod_imports[str(mod_name)] = [str(i) for i in imps]
        except Exception:  # noqa: BLE001
            pass

    epic_scopes = _build_epic_scope_map(root)
    cards_by_file: dict[str, dict[str, Any]] = {}
    hidden_files: set[str] = set()
    card_scopes_by_file: dict[str, str] = {}
    for card in snap.get("cards") or ():
        if not isinstance(card, Mapping):
            continue
        card_scope = _normalize_scope_fail_closed(
            card.get("scope_id"),
            default=cns_storage.SCOPE_PUBLIC,
        )
        card_epic = str(card.get("epic") or "").strip()
        if card_epic and card_epic in epic_scopes:
            card_scope = _stricter_scope(card_scope, epic_scopes[card_epic])
        owned = card.get("owns_paths") or ()
        if isinstance(owned, str):
            owned = [owned]
        if not _scope_allowed(card_scope, viewer, locked_scopes):
            for p in owned:
                ps = str(p).strip()
                if ps:
                    hidden_files.add(ps)
            if card.get("file"):
                hidden_files.add(str(card["file"]).strip())
            continue
        for p in owned:
            ps = str(p).strip()
            if ps:
                cards_by_file[ps] = dict(card)
                card_scopes_by_file[ps] = (
                    _stricter_scope(card_scopes_by_file[ps], card_scope)
                    if ps in card_scopes_by_file
                    else card_scope
                )
        if card.get("file"):
            fs = str(card["file"]).strip()
            cards_by_file[fs] = dict(card)
            card_scopes_by_file[fs] = (
                _stricter_scope(card_scopes_by_file[fs], card_scope)
                if fs in card_scopes_by_file
                else card_scope
            )

    file_to_mod: dict[str, str] = {}
    for sb in snap.get("sorry_burndown") or ():
        if isinstance(sb, Mapping) and sb.get("file"):
            file_to_mod[str(sb["file"])] = str(sb.get("module") or "")

    lg = snap.get("load_bearing_graph") or {}
    raw_nodes = lg.get("nodes") if isinstance(lg, Mapping) else ()
    raw_edges = lg.get("edges") if isinstance(lg, Mapping) else ()

    deps_by_qn: dict[str, list[str]] = defaultdict(list)
    for edge in raw_edges or ():
        if isinstance(edge, Mapping) and edge.get("from") and edge.get("to"):
            deps_by_qn[str(edge["from"])].append(str(edge["to"]))

    nodes_by_id: dict[str, dict[str, Any]] = {}
    for rn in raw_nodes or ():
        if not isinstance(rn, Mapping):
            continue
        qn = str(rn.get("id") or rn.get("name") or "").strip()
        if not qn:
            continue
        f_rel = str(rn.get("file") or "")
        if f_rel and f_rel in hidden_files:
            continue
        mod_name = file_to_mod.get(f_rel, "")
        card = cards_by_file.get(f_rel) or {}
        node_scope = _normalize_scope_fail_closed(
            card.get("scope_id") or rn.get("scope_id"),
            default=cns_storage.SCOPE_PUBLIC,
        )
        if f_rel in card_scopes_by_file:
            node_scope = _stricter_scope(node_scope, card_scopes_by_file[f_rel])
        rn_epic = str(card.get("epic") or rn.get("epic") or "").strip()
        if rn_epic and rn_epic in epic_scopes:
            node_scope = _stricter_scope(node_scope, epic_scopes[rn_epic])
        if not _scope_allowed(node_scope, viewer, locked_scopes):
            continue

        has_sorry = bool(rn.get("has_sorry"))
        axioms_checked = bool(card.get("axioms_checked"))
        card_status = str(card.get("status") or "").strip().lower()
        dead_branch = bool(card.get("dead_branch"))
        nid = f"lean:{qn}"

        if dead_branch:
            state = "backtracked"
            mark = "claim"
        elif not has_sorry:
            state = "solved"
            # Honest epistemic grading: kernel badge requires kernel/axioms check receipt.
            mark = "kernel" if axioms_checked else "claim"
        elif card_status in ("in_progress", "testing", "review"):
            state = "testing"
            mark = "claim"
        elif card_status == "blocked":
            state = "blocked"
            mark = "claim"
        else:
            state = "ready"
            mark = "claim"

        parents = [f"lean:{d}" for d in deps_by_qn.get(qn, ())]
        relations = [{"type": "uses_decl", "target": f"lean:{d}"} for d in deps_by_qn.get(qn, ())]
        if mod_name and mod_name in dag_mod_imports:
            for imp_mod in dag_mod_imports[mod_name]:
                relations.append({"type": "imports", "target": f"lean:{imp_mod}"})

        attempts = _empty_attempts()
        if not has_sorry:
            attempts["total"] = 1
            attempts["passed"] = 1
        elif card_status == "in_progress":
            attempts["total"] = 1

        nodes_by_id[nid] = _make_node(
            node_id=nid,
            lens_id="lean-proof",
            domain="lean",
            state=state,
            epistemic_mark=mark,
            depth=0,
            title=str(rn.get("name") or qn),
            scope_id=node_scope,
            source="lean_dag",
            parents=parents,
            relations=relations,
            attempts=attempts,
            locked=bool(dag_file_locked.get(f_rel, False)),
            epic=str(card.get("epic") or ""),
            card_id=str(card.get("id") or ""),
            extra={
                "kind": str(rn.get("kind") or "theorem"),
                "file": f_rel,
                "module": mod_name,
                "has_sorry": has_sorry,
                "load_bearing": bool(rn.get("load_bearing")),
                "is_goal": bool(rn.get("is_goal")),
                "axioms_checked": axioms_checked,
            },
        )

    _compute_topological_depths(nodes_by_id)
    _sync_parent_children_edges(nodes_by_id)
    return nodes_by_id


def _project_experiments_adapter(
    root: Path,
    hooks_map: Mapping[str, Any],
    *,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
) -> dict[str, dict[str, Any]]:
    exp_hook = hooks_map.get("experiments")
    if exp_hook is None or not hasattr(exp_hook, "site_snapshot"):
        return {}
    excl_priv = bool(viewer.is_static_export or not viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE))
    if excl_priv and not _scope_allowed(cns_storage.SCOPE_PUBLIC, viewer, locked_scopes):
        return {}
    try:
        snap = exp_hook.site_snapshot(root, exclude_private=excl_priv)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(snap, Mapping):
        return {}

    epic_scopes = _build_epic_scope_map(root)
    nodes_by_id: dict[str, dict[str, Any]] = {}
    card_to_nid: dict[tuple[str, str], str] = {}

    for row in snap.get("leaderboard") or ():
        if not isinstance(row, Mapping):
            continue
        ep_name = str(row.get("epic") or "").strip()
        row_scope = _normalize_scope_fail_closed(row.get("scope_id"), default=cns_storage.SCOPE_PUBLIC)
        if ep_name and ep_name in epic_scopes:
            row_scope = _stricter_scope(row_scope, epic_scopes[ep_name])
        if not _scope_allowed(row_scope, viewer, locked_scopes):
            continue
        cid = str(row.get("id") or row.get("card_id") or "").strip()
        if not cid:
            continue
        nid = f"exp:{ep_name}/{cid}" if ep_name else f"exp:{cid}"
        kd = str(row.get("keep_decision") or "pending").strip().lower()
        oracle_type = str(row.get("oracle_type") or "").strip().lower()
        has_verified_oracle = oracle_type in ("mechanical", "proof_kernel", "benchmark") or bool(
            row.get("eval_script_sha256")
        )

        attempts = _empty_attempts()
        if kd in ("keep", "beam_keep"):
            state = "solved"
            mark = "kernel" if has_verified_oracle else "claim"
            attempts["total"] = 1
            attempts["passed"] = 1
        elif kd == "discard":
            state = "backtracked"
            mark = "claim"
            attempts["total"] = 1
            attempts["failed"] = 1
            attempts["discarded"] = 1
        else:
            st_raw = str(row.get("status") or "").strip().lower()
            state = "testing" if st_raw in ("in_progress", "testing", "review") else "ready"
            mark = "claim"

        parent_raw = str(row.get("parent_exp") or "").strip()
        parents: list[str] = []
        relations: list[dict[str, str]] = []
        if parent_raw:
            p_nid = parent_raw if parent_raw.startswith("exp:") else (
                f"exp:{ep_name}/{parent_raw}" if ep_name and "/" not in parent_raw else f"exp:{parent_raw}"
            )
            parents.append(p_nid)
            relations.append({"type": "depends_on", "target": p_nid})

        wave_raw = row.get("wave")
        depth = max(0, int(wave_raw)) if isinstance(wave_raw, int) and not isinstance(wave_raw, bool) else 0
        metric = {
            "metric_name": row.get("metric_name"),
            "metric_direction": row.get("metric_direction") or "min",
            "baseline_value": row.get("baseline_value"),
            "candidate_value": row.get("candidate_value"),
            "delta": row.get("delta"),
            "keep_decision": kd,
            "wave": wave_raw,
            "platform": row.get("platform"),
        }
        models_tried: list[str] = []
        if row.get("model"):
            models_tried.append(str(row["model"]))

        node = _make_node(
            node_id=nid,
            lens_id="experiments-search",
            domain="experiments",
            state=state,
            epistemic_mark=mark,
            depth=depth,
            title=str(row.get("title") or cid),
            scope_id=row_scope,
            source="experiments",
            parents=parents,
            relations=relations,
            attempts=attempts,
            models_tried=models_tried,
            control_arm=row.get("control_arm"),
            metric=metric,
            epic=ep_name,
            card_id=cid,
        )
        nodes_by_id[nid] = node
        if ep_name:
            card_to_nid[(ep_name, cid)] = nid
        card_to_nid[("", cid)] = nid

    # Fold append-only ledger runs into honest attempt counters (counting every discard/fail).
    for lrow in snap.get("recent_ledger") or ():
        if not isinstance(lrow, Mapping):
            continue
        ep_name = str(lrow.get("epic") or "").strip()
        l_scope = _normalize_scope_fail_closed(lrow.get("scope_id"), default=cns_storage.SCOPE_PUBLIC)
        if ep_name and ep_name in epic_scopes:
            l_scope = _stricter_scope(l_scope, epic_scopes[ep_name])
        if not _scope_allowed(l_scope, viewer, locked_scopes):
            continue
        cid = str(lrow.get("card_id") or lrow.get("id") or "").strip()
        if not cid:
            continue
        nid = card_to_nid.get((ep_name, cid)) or card_to_nid.get(("", cid))
        kd = str(lrow.get("keep_decision") or lrow.get("decision") or "").strip().lower()
        model_tag = _sanitize_text(lrow.get("model") or "", 80)
        arm = normalize_control_arm(lrow.get("control_arm"))
        err_sig = _sanitize_text(lrow.get("error") or lrow.get("error_signature") or "")

        if nid is None:
            nid = f"exp:{ep_name}/{cid}" if ep_name else f"exp:{cid}"
            wave_raw = lrow.get("wave")
            depth = max(0, int(wave_raw)) if isinstance(wave_raw, int) and not isinstance(wave_raw, bool) else 0
            nodes_by_id[nid] = _make_node(
                node_id=nid,
                lens_id="experiments-search",
                domain="experiments",
                state="solved" if kd in ("keep", "beam_keep") else ("backtracked" if kd == "discard" else "testing"),
                epistemic_mark="kernel" if kd in ("keep", "beam_keep") and lrow.get("eval_script_sha256") else "claim",
                depth=depth,
                title=str(lrow.get("title") or cid),
                scope_id=l_scope,
                source="experiments_ledger",
                control_arm=arm,
                metric={
                    "metric_name": lrow.get("metric_name"),
                    "baseline_value": lrow.get("baseline_value"),
                    "candidate_value": lrow.get("candidate_value"),
                    "keep_decision": kd,
                    "wave": wave_raw,
                },
                epic=ep_name,
                card_id=cid,
            )
            if ep_name:
                card_to_nid[(ep_name, cid)] = nid
            card_to_nid[("", cid)] = nid

        node = nodes_by_id[nid]
        att = node["attempts"]
        att["total"] += 1
        if kd in ("keep", "beam_keep"):
            att["passed"] += 1
            if lrow.get("eval_script_sha256"):
                node["epistemic_mark"] = strongest_epistemic_mark(node["epistemic_mark"], "kernel")
                node["epistemic_glyph"] = EPISTEMIC_GLYPHS[node["epistemic_mark"]]
        elif kd == "discard":
            att["failed"] += 1
            att["discarded"] += 1
            if err_sig:
                node["error_signature"] = err_sig
        elif kd in ("error", "fail", "failed", "timeout"):
            att["failed"] += 1
            if err_sig:
                node["error_signature"] = err_sig
        if model_tag and model_tag not in node["models_tried"]:
            node["models_tried"].append(model_tag)
        if arm and not node["control_arm"]:
            node["control_arm"] = arm
        if lrow.get("ts") or lrow.get("timestamp"):
            node["updated_at"] = str(lrow.get("ts") or lrow.get("timestamp"))

    _compute_topological_depths(nodes_by_id)
    _sync_parent_children_edges(nodes_by_id)
    return nodes_by_id


def _project_theory_adapter(
    root: Path,
    hooks_map: Mapping[str, Any],
    *,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
) -> dict[str, dict[str, Any]]:
    theory_hook = hooks_map.get("theory")
    if theory_hook is None or not hasattr(theory_hook, "site_snapshot"):
        return {}
    excl_priv = bool(viewer.is_static_export or not viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE))
    if excl_priv and not _scope_allowed(cns_storage.SCOPE_PUBLIC, viewer, locked_scopes):
        return {}
    try:
        snap = theory_hook.site_snapshot(root, exclude_private=excl_priv)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(snap, Mapping):
        return {}

    raw_edges = snap.get("edges") or ()
    rels_by_src: dict[str, list[dict[str, str]]] = defaultdict(list)
    parents_by_dst: dict[str, list[str]] = defaultdict(list)
    for edge in raw_edges:
        if not isinstance(edge, Mapping):
            continue
        src = str(edge.get("from") or "").strip()
        dst = str(edge.get("to") or "").strip()
        rel = str(edge.get("rel") or "").strip().lower()
        if not src or not dst or not rel:
            continue
        rels_by_src[src].append({"type": rel, "target": f"theory:{dst}"})
        if rel in ("supports", "derives_from", "supersedes"):
            parents_by_dst[dst].append(f"theory:{src}")

    epic_scopes = _build_epic_scope_map(root)
    nodes_by_id: dict[str, dict[str, Any]] = {}
    for rn in snap.get("nodes") or ():
        if not isinstance(rn, Mapping):
            continue
        key = str(rn.get("key") or "").strip()
        if not key:
            continue
        rn_epic = str(rn.get("epic") or "").strip()
        node_scope = _normalize_scope_fail_closed(rn.get("scope_id"), default=cns_storage.SCOPE_PUBLIC)
        if rn_epic and rn_epic in epic_scopes:
            node_scope = _stricter_scope(node_scope, epic_scopes[rn_epic])
        if not _scope_allowed(node_scope, viewer, locked_scopes):
            continue

        kind = str(rn.get("kind") or "claim").strip().lower()
        derived = str(rn.get("state") or "live").strip().lower()
        status = str(rn.get("status") or "").strip().lower()
        verdict = str(rn.get("verdict") or "").strip().lower()

        if derived in ("refuted", "superseded"):
            state = "backtracked"
        elif derived == "contested":
            state = "testing"
        elif derived in ("undermined", "stale_premise"):
            state = "blocked"
        elif status in ("done", "established", "verified", "proved") or verdict == "established":
            state = "solved"
        elif status in ("in_progress", "testing", "review") or verdict == "conditional":
            state = "testing"
        elif status in ("blocked", "awaiting", "waiting"):
            state = "blocked"
        else:
            state = "ready"

        mark = "claim"
        if verdict == "established" and bool(rn.get("verified_receipt")):
            mark = "kernel"
        elif rn.get("epistemic_mark"):
            mark = normalize_epistemic_mark(rn.get("epistemic_mark"))

        attempts = _empty_attempts()
        if state == "solved":
            attempts["total"] = 1
            attempts["passed"] = 1
        elif derived == "refuted":
            attempts["total"] = 1
            attempts["failed"] = 1
            attempts["discarded"] = 1

        nid = f"theory:{key}"
        domain = "dialectic" if kind == "decision" else "theory"
        nodes_by_id[nid] = _make_node(
            node_id=nid,
            lens_id="reasoning-dialectic",
            domain=domain,
            state=state,
            epistemic_mark=mark,
            depth=0,
            title=str(rn.get("title") or key),
            scope_id=node_scope,
            source="theory_relations",
            parents=parents_by_dst.get(key, ()),
            relations=rels_by_src.get(key, ()),
            attempts=attempts,
            epic=str(rn.get("epic") or ""),
            card_id=str(rn.get("id") or "") if kind == "card" else "",
            extra={
                "kind": kind,
                "derived_state": derived,
                "status": status,
                "verdict": verdict or None,
                "flags": dict(rn.get("flags") or {}),
            },
        )

    _compute_topological_depths(nodes_by_id)
    _sync_parent_children_edges(nodes_by_id)
    return nodes_by_id


def _project_custom_streams(
    root: Path,
    *,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
    lens_filter: str | None = None,
) -> dict[str, dict[str, dict[str, Any]]]:
    """Read custom append-only JSONL streams, strictly filtering every record before merging."""
    by_lens: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    files = _discover_stream_files(root, lens_filter)
    events: list[tuple[int, str, str, dict[str, Any]]] = []
    for lens_id, path in files:
        for idx, rec in enumerate(_load_jsonl_safe(root, path)):
            # Fail closed to local_private if scope_id is absent/malformed.
            rec_scope = _normalize_scope_fail_closed(
                rec.get("scope_id"),
                default=cns_storage.SCOPE_LOCAL_PRIVATE,
            )
            if not _scope_allowed(rec_scope, viewer, locked_scopes):
                continue
            nid = str(rec.get("node_id") or "").strip()
            if not nid:
                continue
            seq_val = int(rec.get("seq") or idx)
            ts_val = str(rec.get("ts") or "")
            rec_copy = dict(rec)
            rec_copy["scope_id"] = rec_scope
            events.append((seq_val, ts_val, lens_id, rec_copy))

    events.sort(key=lambda item: (item[0], item[1]))
    for seq_val, ts_val, lens_id, rec in events:
        nid = str(rec["node_id"]).strip()
        target_map = by_lens[lens_id]
        outcome = str(rec.get("outcome") or "").strip().lower()
        model_tag = _sanitize_text(rec.get("model") or "", 80)
        neg_note = _sanitize_text(rec.get("negative_memory") or "")
        err_sig = _sanitize_text(rec.get("error_signature") or "")
        arm = normalize_control_arm(rec.get("control_arm"))
        rec_races = max(0, int(rec.get("active_races") or 0)) if not isinstance(rec.get("active_races"), bool) else 0
        rec_mark = normalize_epistemic_mark(rec.get("epistemic_mark"))
        invalidate_mark = bool(rec.get("invalidate_mark"))
        rec_meta = rec.get("meta") if isinstance(rec.get("meta"), Mapping) else None
        if rec_meta is not None and not invalidate_mark:
            if rec_mark == "roundtrip" and "roundtrip_receipt" in rec_meta:
                rt_chk = parse_roundtrip_receipt(rec_meta["roundtrip_receipt"])
                rec_mark = rt_chk["epistemic_mark"]
            elif rec_mark == "kernel" and "verify_receipt" in rec_meta:
                vr_cand = rec_meta["verify_receipt"]
                if isinstance(vr_cand, Mapping) and vr_cand.get("valid") is False:
                    rec_mark = "claim"
                elif isinstance(vr_cand, Mapping):
                    kv_chk = classify_epistemic_evidence(verify_receipt=vr_cand)
                    rec_mark = kv_chk["epistemic_mark"]

        if nid not in target_map:
            att = _normalize_attempts(rec.get("attempts"))
            if outcome == "pass":
                att["passed"] += 1
                att["total"] = max(att["total"] + 1, att["passed"] + att["failed"] + att["discarded"])
            elif outcome == "fail":
                att["failed"] += 1
                att["total"] = max(att["total"] + 1, att["passed"] + att["failed"] + att["discarded"])
            elif outcome == "discard":
                att["failed"] += 1
                att["discarded"] += 1
                att["total"] = max(att["total"] + 1, att["passed"] + att["failed"] + att["discarded"])
            elif outcome == "race":
                att["total"] += 1
                att["active_races"] = max(att["active_races"], rec_races or 1)
            else:
                att["active_races"] = max(att["active_races"], rec_races)

            target_map[nid] = _make_node(
                node_id=nid,
                lens_id=lens_id,
                domain=str(rec.get("domain") or "custom"),
                state=str(rec.get("state") or "ready"),
                epistemic_mark=rec_mark,
                depth=int(rec.get("depth") or 0),
                title=str(rec.get("title") or nid),
                scope_id=str(rec["scope_id"]),
                source="custom_stream",
                parents=rec.get("parents") or (),
                relations=rec.get("relations") or (),
                attempts=att,
                models_tried=[model_tag] if model_tag else (),
                control_arm=arm,
                error_signature=err_sig,
                negative_memory=[neg_note] if neg_note else (),
                updated_at=ts_val,
                seq=seq_val,
                extra=rec.get("meta") if isinstance(rec.get("meta"), Mapping) else None,
            )
        else:
            node = target_map[nid]
            node["state"] = normalize_state(rec.get("state"), default=node["state"])
            if invalidate_mark:
                node["epistemic_mark"] = rec_mark
            else:
                node["epistemic_mark"] = strongest_epistemic_mark(node["epistemic_mark"], rec_mark)
            node["epistemic_glyph"] = EPISTEMIC_GLYPHS[node["epistemic_mark"]]
            if rec.get("title"):
                node["title"] = _sanitize_text(rec["title"], 200)
            if rec.get("depth"):
                node["depth"] = max(node["depth"], max(0, int(rec["depth"])))
            for p in rec.get("parents") or ():
                ps = str(p).strip()
                if ps and ps not in node["parents"]:
                    node["parents"].append(ps)
            node["relations"] = _dedupe_relations([*node["relations"], *(rec.get("relations") or ())])
            att = node["attempts"]
            if outcome == "pass":
                att["passed"] += 1
                att["total"] = max(att["total"] + 1, att["passed"] + att["failed"] + att["discarded"])
            elif outcome == "fail":
                att["failed"] += 1
                att["total"] = max(att["total"] + 1, att["passed"] + att["failed"] + att["discarded"])
            elif outcome == "discard":
                att["failed"] += 1
                att["discarded"] += 1
                att["total"] = max(att["total"] + 1, att["passed"] + att["failed"] + att["discarded"])
            elif outcome == "race":
                att["total"] += 1
                att["active_races"] = max(att["active_races"], rec_races or 1)
            elif rec_races:
                att["active_races"] = rec_races
            if node["state"] == "solved":
                att["active_races"] = 0
            if model_tag and model_tag not in node["models_tried"]:
                node["models_tried"].append(model_tag)
            if arm:
                node["control_arm"] = arm
            if err_sig:
                node["error_signature"] = err_sig
            if neg_note and neg_note not in node["negative_memory"]:
                node["negative_memory"].append(neg_note)
                node["negative_memory"] = node["negative_memory"][-MAX_NEGATIVE_MEMORY_ITEMS:]
            node["updated_at"] = ts_val or node["updated_at"]
            node["seq"] = max(node["seq"], seq_val)

    for target_map in by_lens.values():
        _compute_topological_depths(target_map)
        _sync_parent_children_edges(target_map)
    return dict(by_lens)


def _enrich_with_cortex(
    root: Path,
    nodes_by_lens: dict[str, dict[str, dict[str, Any]]],
    *,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Overlay Shared Cortex facts & active ``race:<K>`` leases (lazy, zero Tier-0 cost)."""
    cortex_dir = cns_board.board_dir(root) / "cortex"
    if not cortex_dir.is_dir():
        return [], []
    try:
        if __package__:
            from . import cns_cortex
        else:  # pragma: no cover
            import cns_cortex  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return [], []

    dead_ends: list[dict[str, Any]] = []
    active_races: list[dict[str, Any]] = []

    try:
        facts_res = cns_cortex.list_cortex_facts(root, viewer=viewer, limit=500)
        facts = facts_res.get("facts") or ()
    except Exception:  # noqa: BLE001
        facts = ()

    try:
        leases_res = cns_cortex.list_semantic_leases(root, viewer=viewer, limit=500)
        leases = leases_res.get("leases") or ()
    except Exception:  # noqa: BLE001
        leases = ()

    all_nodes_by_id: dict[str, dict[str, Any]] = {}
    for lmap in nodes_by_lens.values():
        all_nodes_by_id.update(lmap)

    for fact in facts:
        if not isinstance(fact, Mapping):
            continue
        if fact.get("invalidated"):
            continue
        f_scope = _normalize_scope_fail_closed(fact.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not _scope_allowed(f_scope, viewer, locked_scopes):
            continue
        ftype = str(fact.get("fact_type") or "").strip().upper()
        tkey = str(fact.get("target_key") or "").strip()
        if not ftype or not tkey:
            continue
        payload = fact.get("payload") if isinstance(fact.get("payload"), Mapping) else {}
        summary = _sanitize_text(payload.get("summary") or payload.get("reason") or ftype)
        receipt = str(fact.get("verify_receipt_sha") or "").strip()
        author = _sanitize_text(fact.get("author") or "", 80)

        target_node = (
            all_nodes_by_id.get(tkey)
            or all_nodes_by_id.get(f"lean:{tkey}")
            or all_nodes_by_id.get(f"cortex:{tkey}")
        )
        is_falsified_like = ftype in ("DEAD_END", "FALSIFIED")
        if target_node is None:
            lens_id = "lean-proof" if ftype in ("PROVED", "NEEDED_LEMMA") else "reasoning-dialectic"
            if is_falsified_like:
                lens_id = "lean-proof"
            cid = f"cortex:{tkey}"
            init_state = (
                "solved"
                if ftype in ("PROVED", "LANDED")
                else ("backtracked" if is_falsified_like else "ready")
            )
            raw_p_mark = payload.get("epistemic_mark") or payload.get("rank")
            if ftype in ("PROVED", "LANDED") and receipt:
                init_mark = "kernel"
            elif ftype == "FALSIFIED" and receipt:
                init_mark = "kernel"
            elif raw_p_mark in EPISTEMIC_RANK:
                init_mark = str(raw_p_mark)
            elif isinstance(raw_p_mark, int) and 0 <= raw_p_mark <= 3:
                init_mark = EPISTEMIC_MARKS[raw_p_mark]
            else:
                init_mark = "claim"
            att = _empty_attempts()
            if ftype in ("PROVED", "LANDED"):
                att["total"] = 1
                att["passed"] = 1
            elif is_falsified_like:
                att["total"] = 1
                att["failed"] = 1
                att["discarded"] = 1
            target_node = _make_node(
                node_id=cid,
                lens_id=lens_id,
                domain="lean" if lens_id == "lean-proof" else "custom",
                state=init_state,
                epistemic_mark=init_mark,
                title=tkey,
                scope_id=f_scope,
                source="shared_cortex",
                attempts=att,
                models_tried=[author] if author else (),
                error_signature=summary if is_falsified_like else "",
                negative_memory=[summary] if is_falsified_like else (),
                updated_at=str(fact.get("created_at") or ""),
                seq=int(fact.get("seq") or 0),
            )
            nodes_by_lens.setdefault(lens_id, {})[cid] = target_node
            all_nodes_by_id[cid] = target_node
        else:
            if ftype in ("PROVED", "LANDED"):
                target_node["state"] = "solved"
                if receipt:
                    target_node["epistemic_mark"] = strongest_epistemic_mark(
                        target_node["epistemic_mark"], "kernel"
                    )
                    target_node["epistemic_glyph"] = EPISTEMIC_GLYPHS[target_node["epistemic_mark"]]
                target_node["attempts"]["active_races"] = 0
            elif is_falsified_like:
                if target_node["state"] != "solved" or (ftype == "FALSIFIED" and receipt):
                    target_node["state"] = "backtracked"
                if ftype == "FALSIFIED" and receipt:
                    target_node["epistemic_mark"] = strongest_epistemic_mark(
                        target_node["epistemic_mark"], "kernel"
                    )
                    target_node["epistemic_glyph"] = EPISTEMIC_GLYPHS[target_node["epistemic_mark"]]
                target_node["attempts"]["failed"] += 1
                target_node["attempts"]["discarded"] += 1
                target_node["attempts"]["total"] = max(
                    target_node["attempts"]["total"] + 1,
                    target_node["attempts"]["passed"]
                    + target_node["attempts"]["failed"]
                    + target_node["attempts"]["discarded"],
                )
                if summary and summary not in target_node["negative_memory"]:
                    target_node["negative_memory"].append(summary)
                    target_node["negative_memory"] = target_node["negative_memory"][-MAX_NEGATIVE_MEMORY_ITEMS:]
                if summary:
                    target_node["error_signature"] = summary
            elif ftype == "CONTRACT_CHANGED":
                if summary and summary not in target_node["negative_memory"]:
                    target_node["negative_memory"].append(summary)
                    target_node["negative_memory"] = target_node["negative_memory"][-MAX_NEGATIVE_MEMORY_ITEMS:]
            elif ftype == "NEEDED_LEMMA" and target_node["state"] not in ("solved", "testing"):
                target_node["state"] = "ready"
            if author and author not in target_node["models_tried"]:
                target_node["models_tried"].append(author)

        if is_falsified_like:
            dead_ends.append(
                {
                    "node_id": target_node["node_id"],
                    "target_key": tkey,
                    "summary": summary,
                    "scope_id": f_scope,
                    "author": author,
                    "created_at": str(fact.get("created_at") or ""),
                }
            )

    for lease in leases:
        if not isinstance(lease, Mapping):
            continue
        status = str(lease.get("status") or "").strip().lower()
        if status != "active":
            continue
        l_scope = _normalize_scope_fail_closed(lease.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not _scope_allowed(l_scope, viewer, locked_scopes):
            continue
        lmode = str(lease.get("lease_mode") or "exclusive").strip().lower()
        lkey = str(lease.get("lease_key") or "").strip()
        if not lmode.startswith("race:"):
            continue
        active_races.append(
            {
                "lease_key": lkey,
                "lease_mode": lmode,
                "holder": str(lease.get("holder") or ""),
                "card_id": str(lease.get("card_id") or ""),
                "scope_id": l_scope,
            }
        )
        # Attach race count to matching node if present.
        bare = lkey.split(":", 1)[1] if ":" in lkey else lkey
        match = (
            all_nodes_by_id.get(lkey)
            or all_nodes_by_id.get(bare)
            or all_nodes_by_id.get(f"lean:{bare}")
            or all_nodes_by_id.get(f"cortex:{bare}")
        )
        if match is not None and match["state"] != "solved":
            match["state"] = "testing"
            match["attempts"]["active_races"] += 1

    return dead_ends, active_races


def _enrich_with_rewind_attempts(
    root: Path,
    nodes_by_lens: dict[str, dict[str, dict[str, Any]]],
    *,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
) -> None:
    """Enrich card-backed nodes with ``cns_rewind.load_card_attempts`` Negative Memory."""
    attempts_base = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local") / "attempts"
    if not attempts_base.is_dir():
        return
    try:
        if __package__:
            from . import cns_rewind
        else:  # pragma: no cover
            import cns_rewind  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return

    cache: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for lmap in nodes_by_lens.values():
        for node in lmap.values():
            ep = str(node.get("epic") or "").strip()
            cid = str(node.get("card_id") or "").strip()
            if not ep or not cid:
                continue
            if not (_SAFE_CARD_PART_RE.fullmatch(ep) and _SAFE_CARD_PART_RE.fullmatch(cid)):
                continue
            if not _scope_allowed(node["scope_id"], viewer, locked_scopes):
                continue
            ck = (ep, cid)
            if ck not in cache:
                try:
                    loaded = cns_rewind.load_card_attempts(root, ep, cid)
                    cache[ck] = loaded if isinstance(loaded, list) else []
                except Exception:  # noqa: BLE001
                    cache[ck] = []
            attempts_list = cache[ck]
            if not attempts_list:
                continue
            for item in attempts_list:
                if not isinstance(item, Mapping):
                    continue
                node["attempts"]["failed"] += 1
                node["attempts"]["total"] = max(
                    node["attempts"]["total"] + 1,
                    node["attempts"]["passed"]
                    + node["attempts"]["failed"]
                    + node["attempts"]["discarded"],
                )
                reason = _sanitize_text(item.get("reason") or item.get("summary") or item.get("failure_category") or "")
                if reason and reason not in node["negative_memory"]:
                    node["negative_memory"].append(reason)
                    node["negative_memory"] = node["negative_memory"][-MAX_NEGATIVE_MEMORY_ITEMS:]
                if reason and not node["error_signature"]:
                    node["error_signature"] = reason
                if node["state"] != "solved" and str(item.get("failure_category") or "") == "manual_rewind":
                    node["state"] = "backtracked"


# ---------------------------------------------------------------------------
# Gap Ledger, Attempt Honesty, Control Arms & Sparkline
# ---------------------------------------------------------------------------


def promote_gap_ledger(
    nodes: Sequence[dict[str, Any]],
    *,
    gap_threshold: int = DEFAULT_GAP_THRESHOLD,
    gap_min_models: int = DEFAULT_GAP_MIN_MODELS,
) -> list[dict[str, Any]]:
    """Automatically promote repeatedly failing unsolved nodes into the ranked Gap Ledger.

    Uses ``>= gap_min_models`` distinct models when model tags are present; if a node
    carries no model tags at all, ``failed >= gap_threshold`` alone promotes it.
    """
    thr = max(1, int(gap_threshold))
    min_models = max(1, int(gap_min_models))
    gaps: list[dict[str, Any]] = []
    for node in nodes:
        if node["state"] == "solved":
            continue
        failed = int(node["attempts"]["failed"])
        if failed < thr:
            continue
        models = list(node.get("models_tried") or ())
        if models and len(models) < min_models:
            continue
        node["state"] = "stuck"
        gaps.append(
            {
                "node_id": node["node_id"],
                "lens_id": node["lens_id"],
                "domain": node["domain"],
                "title": node["title"],
                "depth": node["depth"],
                "failed_attempts": failed,
                "total_attempts": int(node["attempts"]["total"]),
                "discarded_attempts": int(node["attempts"]["discarded"]),
                "models_tried": models,
                "distinct_models": len(models),
                "error_signature": node["error_signature"],
                "negative_memory": list(node["negative_memory"]),
                "scope_id": node["scope_id"],
                "promotable_to_card": True,
            }
        )
    gaps.sort(
        key=lambda g: (
            -int(g["failed_attempts"]),
            -int(g["distinct_models"]),
            -int(g["depth"]),
            str(g["node_id"]),
        )
    )
    return gaps


def compute_attempt_honesty(nodes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    total = sum(int(n["attempts"]["total"]) for n in nodes)
    passed = sum(int(n["attempts"]["passed"]) for n in nodes)
    failed = sum(int(n["attempts"]["failed"]) for n in nodes)
    discarded = sum(int(n["attempts"]["discarded"]) for n in nodes)
    active_races = sum(int(n["attempts"]["active_races"]) for n in nodes)
    return {
        "total_attempts": total,
        "passed_attempts": passed,
        "failed_attempts": failed,
        "discarded_attempts": discarded,
        "active_races": active_races,
        "acceptance_rate": round((passed / total), 4) if total else 0.0,
        "discard_rate": round((discarded / total), 4) if total else 0.0,
    }


def compute_control_arms(nodes: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    arms: dict[str, dict[str, Any]] = {}
    for n in nodes:
        arm = n.get("control_arm")
        if not arm:
            continue
        bucket = arms.setdefault(
            str(arm),
            {
                "nodes": 0,
                "solved": 0,
                "backtracked": 0,
                "stuck": 0,
                "total_attempts": 0,
                "passed_attempts": 0,
                "failed_attempts": 0,
                "discarded_attempts": 0,
            },
        )
        bucket["nodes"] += 1
        if n["state"] == "solved":
            bucket["solved"] += 1
        elif n["state"] == "backtracked":
            bucket["backtracked"] += 1
        elif n["state"] == "stuck":
            bucket["stuck"] += 1
        bucket["total_attempts"] += int(n["attempts"]["total"])
        bucket["passed_attempts"] += int(n["attempts"]["passed"])
        bucket["failed_attempts"] += int(n["attempts"]["failed"])
        bucket["discarded_attempts"] += int(n["attempts"]["discarded"])
    return dict(sorted(arms.items()))


def compute_sparkline(
    nodes: Sequence[dict[str, Any]],
    *,
    buckets: int = DEFAULT_SPARKLINE_BUCKETS,
) -> list[dict[str, Any]]:
    """Build deterministic depth/sequence buckets purely from visible nodes (zero hidden counts)."""
    if not nodes:
        return []
    n_buckets = max(2, min(int(buckets), len(nodes)))
    ordered = sorted(
        nodes,
        key=lambda n: (str(n.get("updated_at") or ""), int(n.get("seq") or 0), int(n.get("depth") or 0), str(n["node_id"])),
    )
    chunk_size = max(1, (len(ordered) + n_buckets - 1) // n_buckets)
    series: list[dict[str, Any]] = []
    for idx in range(0, len(ordered), chunk_size):
        chunk = ordered[idx : idx + chunk_size]
        series.append(
            {
                "bucket": len(series),
                "total": len(chunk),
                "solved": sum(1 for n in chunk if n["state"] == "solved"),
                "testing": sum(1 for n in chunk if n["state"] == "testing"),
                "backtracked": sum(1 for n in chunk if n["state"] == "backtracked"),
                "stuck": sum(1 for n in chunk if n["state"] == "stuck"),
                "blocked": sum(1 for n in chunk if n["state"] == "blocked"),
                "ready": sum(1 for n in chunk if n["state"] == "ready"),
            }
        )
    return series


def _state_counts(nodes: Sequence[dict[str, Any]]) -> dict[str, int]:
    counts = {st: 0 for st in FRONTIER_STATES}
    counts["total"] = len(nodes)
    for n in nodes:
        counts[n["state"]] = counts.get(n["state"], 0) + 1
    return counts


def _epistemic_counts(nodes: Sequence[dict[str, Any]]) -> dict[str, int]:
    counts = {m: 0 for m in EPISTEMIC_MARKS}
    for n in nodes:
        counts[n["epistemic_mark"]] = counts.get(n["epistemic_mark"], 0) + 1
    return counts


def epistemic_summary(nodes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compute a complete 4-tier epistemic verification summary over ``nodes``."""
    counts = {m: 0 for m in EPISTEMIC_MARKS}
    marks: list[str] = []
    solved_marks: list[str] = []
    for n in nodes:
        m = normalize_epistemic_mark(n.get("epistemic_mark"))
        counts[m] = counts.get(m, 0) + 1
        marks.append(m)
        if str(n.get("state") or "").strip().lower() == "solved":
            solved_marks.append(m)
    total = len(marks)
    verified = counts["roundtrip"] + counts["kernel"]
    agg_or_higher = counts["agreement"] + verified
    return {
        "counts": counts,
        "total": total,
        "verified_count": verified,
        "kernel_rate": round(counts["kernel"] / total, 4) if total else 0.0,
        "verified_rate": round(verified / total, 4) if total else 0.0,
        "agreement_or_higher_rate": round(agg_or_higher / total, 4) if total else 0.0,
        "highest_mark": fold_strongest_epistemic_mark(marks),
        "weakest_solved_mark": fold_weakest_epistemic_mark(solved_marks),
        "lattice_order": list(EPISTEMIC_LATTICE_ORDER),
        "glyphs": dict(EPISTEMIC_GLYPHS),
    }


# ---------------------------------------------------------------------------
# Internal collection & Public read APIs
# ---------------------------------------------------------------------------


def _card_has_verified_receipt(meta: Mapping[str, Any]) -> bool:
    """Return True if a card carries a verifiable SHA-256 receipt indicator."""
    for key in ("verify_receipt_sha", "verified_receipt_sha", "receipt_sha256", "verify_receipt"):
        val = meta.get(key)
        if isinstance(val, str) and len(val.strip()) >= 16:
            return True
    if bool(meta.get("receipt_verified")):
        return True
    v_recs = meta.get("verify_receipts")
    if isinstance(v_recs, Sequence) and not isinstance(v_recs, (str, bytes)):
        if any(bool(r) for r in v_recs):
            return True
    ev_list = meta.get("evidence")
    if isinstance(ev_list, Sequence) and not isinstance(ev_list, (str, bytes)):
        for item in ev_list:
            s = str(item or "").strip().lower()
            if "verify-" in s or "receipt" in s:
                return True
    ev_hashes = meta.get("evidence_hashes")
    if isinstance(ev_hashes, Mapping):
        for k, v in ev_hashes.items():
            kl = str(k or "").strip().lower()
            if ("verify-" in kl or "receipt" in kl) and isinstance(v, str) and len(v.strip()) >= 16:
                return True
    return False


def _card_has_peer_review(meta: Mapping[str, Any]) -> bool:
    """Return True if a card carries independent skeptic or peer-review metadata."""
    for key in ("skeptic_by", "reviewed_by", "auditor_model_family"):
        val = str(meta.get(key) or "").strip()
        if val:
            return True
    return bool(meta.get("peer_reviewed"))


def _active_worktree_race_cards(
    root: Path,
    *,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
) -> tuple[dict[tuple[str, str], int], list[dict[str, Any]]]:
    """Read active worktree races (lazy, zero overhead when none exist)."""
    state_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")
    has_race_dir = False
    for cand in (state_dir / "worktree_races", state_dir / "races", cns_board.board_dir(root) / "races"):
        if cand.is_dir():
            has_race_dir = True
            break
    if not has_race_dir:
        return {}, []
    try:
        if __package__:
            from . import cns_worktree_race
        else:  # pragma: no cover
            import cns_worktree_race  # type: ignore[no-redef]
        raw_races = cns_worktree_race.list_worktree_races(root, viewer=viewer)
    except Exception:  # noqa: BLE001
        return {}, []

    counts: dict[tuple[str, str], int] = defaultdict(int)
    races_out: list[dict[str, Any]] = []
    for race in raw_races or ():
        if not isinstance(race, Mapping):
            continue
        if str(race.get("status") or "").strip().lower() != "active":
            continue
        r_scope = _normalize_scope_fail_closed(race.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
        if not _scope_allowed(r_scope, viewer, locked_scopes):
            continue
        ep_name = str(race.get("epic") or "").strip()
        cid = str(race.get("card_id") or "").strip()
        if cid:
            counts[(ep_name, cid)] += 1
            counts[("", cid)] += 1
        races_out.append(
            {
                "race_id": str(race.get("race_id") or ""),
                "epic": ep_name,
                "card_id": cid,
                "status": "active",
                "scope_id": r_scope,
            }
        )
    return dict(counts), races_out


def _project_delivery_adapter(
    root: Path,
    *,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Fallback 5th adapter projecting epic cards, verify receipts, and active worktree races."""
    try:
        if __package__:
            from . import cns_privacy
            from . import epic as epic_mod
        else:  # pragma: no cover
            import cns_privacy  # type: ignore[no-redef]
            import epic as epic_mod  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return {}, []

    excl_priv = bool(viewer.is_static_export or not viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE))
    policy = cns_privacy.load_privacy_policy(root) if excl_priv else {}
    configured_streams = cns_privacy._load_all_configured_streams(root) if excl_priv else []
    race_counts, raw_active_races = _active_worktree_race_cards(
        root, viewer=viewer, locked_scopes=locked_scopes
    )

    try:
        epics = epic_mod._iter_repo_epics_for_board(root)
    except Exception:  # noqa: BLE001
        return {}, []

    registry = _get_registry_safe(root, None)
    nodes_by_id: dict[str, dict[str, Any]] = {}
    visible_card_keys: set[tuple[str, str]] = set()
    for ep in epics:
        try:
            in_priv_stream = bool(
                excl_priv
                and cns_privacy.is_epic_in_private_stream(
                    root, ep.root, policy=policy, configured_streams=configured_streams
                )
            )
            if in_priv_stream:
                continue
            ep_is_priv = bool(cns_config._is_private_epic_root(ep.root, repo_root=root))
            ep_scope = _resolve_authoritative_epic_scope(
                root,
                ep,
                epic_mod=epic_mod,
                registry=registry,
                ep_is_priv=ep_is_priv,
            )
            if not _scope_allowed(ep_scope, viewer, locked_scopes):
                continue
            cards, _errs = epic_mod.load_cards(ep)
        except Exception:  # noqa: BLE001
            continue

        # Build done set only from visible cards to prevent dependency state inference across hidden scopes.
        done_ids: set[str] = set()
        visible_cards: list[tuple[Any, str]] = []
        for card in cards.values():
            if getattr(card, "error", None):
                continue
            meta = card.meta if isinstance(getattr(card, "meta", None), Mapping) else {}
            if excl_priv and cns_privacy.card_matches_private_policy(
                card_meta=meta, policy=policy, repo_root=root
            ):
                continue
            raw_card_scope = epic_mod._resolve_scope_from_front_matter(
                meta,
                fallback_scope=ep_scope,
                is_priv=ep_is_priv,
            )
            c_scope = _stricter_scope(
                ep_scope,
                _normalize_scope_fail_closed(
                    raw_card_scope,
                    default=cns_storage.SCOPE_LOCAL_PRIVATE,
                ),
            )
            if not _scope_allowed(c_scope, viewer, locked_scopes):
                continue
            st_raw = str(getattr(card, "status", "") or meta.get("status") or "todo").strip().lower()
            if st_raw == "done":
                done_ids.add(str(card.id))
            visible_cards.append((card, c_scope))

        for card, c_scope in visible_cards:
            meta = card.meta if isinstance(getattr(card, "meta", None), Mapping) else {}
            cid = str(card.id)
            ep_name = str(ep.name)
            st_raw = str(getattr(card, "status", "") or meta.get("status") or "todo").strip().lower()
            deps_raw = meta.get("depends_on") or ()
            if isinstance(deps_raw, str):
                deps_raw = [deps_raw]
            dep_ids = [str(d).strip() for d in deps_raw if str(d).strip()]
            deps_met = all(d in done_ids for d in dep_ids)
            awaiting_owner = bool(meta.get("awaiting_owner")) or st_raw in ("awaiting", "waiting", "blocked")
            wt_races = race_counts.get((ep_name, cid), 0) or race_counts.get(("", cid), 0)

            attempts = _empty_attempts()
            attempts["active_races"] = wt_races
            if st_raw == "done":
                state = "solved"
                if _card_has_verified_receipt(meta):
                    mark = "kernel"
                elif isinstance(meta.get("roundtrip_receipt"), Mapping):
                    mark = validate_roundtrip_receipt(meta["roundtrip_receipt"])["epistemic_mark"]
                    if mark == "claim" and _card_has_peer_review(meta):
                        mark = "agreement"
                elif _card_has_peer_review(meta):
                    mark = "agreement"
                else:
                    mark = "claim"
                attempts["total"] = 1
                attempts["passed"] = 1
                attempts["active_races"] = 0
            elif awaiting_owner:
                state = "blocked"
                mark = "claim"
            elif st_raw in ("in_progress", "testing", "review") or wt_races > 0:
                state = "testing"
                mark = "claim"
                attempts["total"] = max(1, wt_races)
            elif st_raw in ("todo", "backlog", "ready") and deps_met:
                state = "ready"
                mark = "claim"
            elif not deps_met:
                state = "blocked"
                mark = "claim"
            else:
                state = "ready"
                mark = "claim"

            parents = [f"delivery:{ep_name}/{d}" for d in dep_ids]
            relations = [{"type": "depends_on", "target": f"delivery:{ep_name}/{d}"} for d in dep_ids]
            nid = f"delivery:{ep_name}/{cid}"
            nodes_by_id[nid] = _make_node(
                node_id=nid,
                lens_id="delivery",
                domain="delivery",
                state=state,
                epistemic_mark=mark,
                depth=0,
                title=str(getattr(card, "title", "") or cid),
                scope_id=c_scope,
                source="delivery_cards",
                parents=parents,
                relations=relations,
                attempts=attempts,
                epic=ep_name,
                card_id=cid,
                updated_at=str(meta.get("updated") or ""),
                extra={
                    "card_status": st_raw,
                    "stage": str(meta.get("stage") or ""),
                    "awaiting_owner": awaiting_owner,
                    "deps_met": deps_met,
                },
            )
            visible_card_keys.add((ep_name, cid))
            visible_card_keys.add(("", cid))

    visible_races = [
        r for r in raw_active_races
        if (r["epic"], r["card_id"]) in visible_card_keys or ("", r["card_id"]) in visible_card_keys
    ]
    _compute_topological_depths(nodes_by_id)
    _sync_parent_children_edges(nodes_by_id)
    return nodes_by_id, visible_races


def _enrich_with_percolation_state(
    root: Path,
    nodes_by_lens: dict[str, dict[str, dict[str, Any]]],
    dead_ends: list[dict[str, Any]],
    *,
    viewer: cns_storage.ViewerContext,
    locked_scopes: set[str],
    allow_synthesize: bool = True,
) -> None:
    """Overlay per-scope ``percolation_state.json`` onto visible frontier nodes under strict ``PRIV-06``."""
    scopes_dir = _frontier_dir(root) / "scopes"
    if not scopes_dir.is_dir() or scopes_dir.is_symlink():
        return
    try:
        sc_dirs = sorted(scopes_dir.iterdir())
    except OSError:
        return

    all_nodes_by_id: dict[str, dict[str, Any]] = {}
    nodes_by_target_hint: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for lmap in nodes_by_lens.values():
        for nid, node in lmap.items():
            all_nodes_by_id[nid] = node
            if ":" in nid:
                bare = nid.split(":", 1)[1]
                nodes_by_target_hint[bare].append(node)
                if bare.startswith("subgoal:"):
                    nodes_by_target_hint[bare.split(":", 1)[1]].append(node)

    existing_dead_end_ids = {str(d.get("node_id") or "") for d in dead_ends}

    for sc_dir in sc_dirs:
        if not sc_dir.is_dir() or sc_dir.is_symlink():
            continue
        pfile = sc_dir / "percolation_state.json"
        if not pfile.is_file() or pfile.is_symlink():
            continue
        raw = cns_board._spi_read_text(root, pfile)
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed, Mapping) or not isinstance(parsed.get("nodes"), Mapping):
            continue
        doc_scope = _normalize_scope_fail_closed(
            parsed.get("scope_id"),
            default=cns_storage.SCOPE_LOCAL_PRIVATE,
        )
        if _percolation_scope_hash(doc_scope) != sc_dir.name:
            continue
        if not _scope_allowed(doc_scope, viewer, locked_scopes):
            continue

        for raw_nid, pstate in parsed["nodes"].items():
            if not isinstance(pstate, Mapping):
                continue
            nid = str(raw_nid or "").strip()
            if not nid:
                continue
            is_contested = bool(pstate.get("contested"))
            is_suspect_hold = bool(pstate.get("suspect_hold"))
            is_quarantined = bool(pstate.get("quarantined"))
            is_falsified = bool(pstate.get("falsified"))
            has_absorbed = bool(pstate.get("absorbed_failures"))
            if not (is_contested or is_suspect_hold or is_quarantined or is_falsified or has_absorbed):
                continue

            matched = (
                all_nodes_by_id.get(nid)
                or all_nodes_by_id.get(f"lean:{nid}")
                or all_nodes_by_id.get(f"cortex:{nid}")
                or all_nodes_by_id.get(f"cortex:subgoal:{nid}")
                or all_nodes_by_id.get(f"theory:{nid}")
                or all_nodes_by_id.get(f"exp:{nid}")
                or all_nodes_by_id.get(f"delivery:{nid}")
            )
            if matched is None and nid in nodes_by_target_hint:
                matched = nodes_by_target_hint[nid][0]
            if matched is None:
                if not allow_synthesize:
                    continue
                synth_state = (
                    "backtracked"
                    if is_falsified
                    else ("stuck" if is_quarantined else ("blocked" if is_suspect_hold else "testing"))
                )
                synth_mark = normalize_epistemic_mark(
                    pstate.get("falsified_by_rank") or pstate.get("contested_by_rank") or "claim"
                )
                att = _empty_attempts()
                if is_falsified:
                    att["total"] = 1
                    att["failed"] = 1
                    att["discarded"] = 1
                matched = _make_node(
                    node_id=nid,
                    lens_id="reasoning-dialectic",
                    domain="theory",
                    state=synth_state,
                    epistemic_mark=synth_mark,
                    title=nid,
                    scope_id=doc_scope,
                    source="percolation_state",
                    attempts=att,
                    updated_at=str(pstate.get("updated_at") or parsed.get("updated_at") or ""),
                )
                nodes_by_lens.setdefault("reasoning-dialectic", {})[nid] = matched
                all_nodes_by_id[nid] = matched

            if not _scope_allowed(matched["scope_id"], viewer, locked_scopes):
                continue

            p_summary = {
                "status": str(pstate.get("status") or "active"),
                "contested": is_contested,
                "suspect_hold": is_suspect_hold,
                "quarantined": is_quarantined,
                "falsified": is_falsified,
                "pause_new_spawns": bool(pstate.get("pause_new_spawns")),
                "invalidation_epoch": int(pstate.get("invalidation_epoch") or 0),
                "flip_count_window": int(pstate.get("flip_count_window") or 0),
                "suspect_hold_until_epoch": float(pstate.get("suspect_hold_until_epoch") or 0.0),
            }
            if pstate.get("active_or_sibling"):
                p_summary["active_or_sibling"] = str(pstate["active_or_sibling"])
            meta_dict = matched.setdefault("meta", {})
            meta_dict["percolation"] = p_summary
            if is_contested:
                meta_dict["contested"] = True
            if is_suspect_hold:
                meta_dict["suspect_hold"] = True
            if is_quarantined:
                meta_dict["quarantined"] = True

            if is_falsified:
                matched["state"] = "backtracked"
                f_mark = normalize_epistemic_mark(pstate.get("falsified_by_rank") or matched["epistemic_mark"])
                matched["epistemic_mark"] = strongest_epistemic_mark(matched["epistemic_mark"], f_mark)
                matched["epistemic_glyph"] = EPISTEMIC_GLYPHS[matched["epistemic_mark"]]
                if matched["node_id"] not in existing_dead_end_ids:
                    existing_dead_end_ids.add(matched["node_id"])
                    dead_ends.append(
                        {
                            "node_id": matched["node_id"],
                            "target_key": nid,
                            "summary": f"falsified (epoch {p_summary['invalidation_epoch']})",
                            "scope_id": doc_scope,
                            "author": "percolation-engine",
                            "created_at": str(pstate.get("updated_at") or ""),
                        }
                    )
            elif is_quarantined:
                matched["state"] = "stuck"
            elif is_suspect_hold and matched["state"] != "solved":
                matched["state"] = "blocked"


def _collect_all_lenses(
    root: Path,
    *,
    viewer: cns_storage.ViewerContext,
    config_path: Path | None = None,
    registry: cns_storage.StoreRegistry | None = None,
    extra_module_hooks: Mapping[str, Any] | None = None,
    lens_filter: str | None = None,
) -> tuple[dict[str, dict[str, dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]], dict[str, int], str, bool]:
    cfg = load_frontier_config(root, config_path=config_path)
    locked_scopes = locked_mount_scopes(root, viewer=viewer, registry=registry)
    hooks_map = _load_module_hooks_map(root, config_path=config_path, extra_module_hooks=extra_module_hooks)

    nodes_by_lens: dict[str, dict[str, dict[str, Any]]] = {}
    if lens_filter in (None, "lean-proof"):
        lean_nodes = _project_lean_adapter(root, hooks_map, viewer=viewer, locked_scopes=locked_scopes)
        if lean_nodes:
            nodes_by_lens["lean-proof"] = lean_nodes
    if lens_filter in (None, "experiments-search"):
        exp_nodes = _project_experiments_adapter(root, hooks_map, viewer=viewer, locked_scopes=locked_scopes)
        if exp_nodes:
            nodes_by_lens["experiments-search"] = exp_nodes
    if lens_filter in (None, "reasoning-dialectic"):
        th_nodes = _project_theory_adapter(root, hooks_map, viewer=viewer, locked_scopes=locked_scopes)
        if th_nodes:
            nodes_by_lens["reasoning-dialectic"] = th_nodes

    custom_by_lens = _project_custom_streams(
        root, viewer=viewer, locked_scopes=locked_scopes, lens_filter=lens_filter
    )
    for lid, cmap in custom_by_lens.items():
        if not cmap or lid == "delivery":
            continue
        existing = nodes_by_lens.setdefault(lid, {})
        for nid, cnode in cmap.items():
            if nid not in existing:
                existing[nid] = cnode
            else:
                en = existing[nid]
                en["state"] = cnode["state"]
                en["epistemic_mark"] = strongest_epistemic_mark(en["epistemic_mark"], cnode["epistemic_mark"])
                en["epistemic_glyph"] = EPISTEMIC_GLYPHS[en["epistemic_mark"]]
                for k in ("total", "passed", "failed", "discarded"):
                    en["attempts"][k] += int(cnode["attempts"][k])
                en["attempts"]["active_races"] = max(
                    en["attempts"]["active_races"], int(cnode["attempts"]["active_races"])
                )
                for m in cnode["models_tried"]:
                    if m not in en["models_tried"]:
                        en["models_tried"].append(m)
                if cnode.get("control_arm"):
                    en["control_arm"] = cnode["control_arm"]
                if cnode.get("error_signature"):
                    en["error_signature"] = cnode["error_signature"]
                for nm in cnode["negative_memory"]:
                    if nm not in en["negative_memory"]:
                        en["negative_memory"].append(nm)
                en["negative_memory"] = en["negative_memory"][-MAX_NEGATIVE_MEMORY_ITEMS:]

    dead_ends, active_races = _enrich_with_cortex(
        root, nodes_by_lens, viewer=viewer, locked_scopes=locked_scopes
    )
    _enrich_with_percolation_state(
        root,
        nodes_by_lens,
        dead_ends,
        viewer=viewer,
        locked_scopes=locked_scopes,
        allow_synthesize=(lens_filter in (None, "reasoning-dialectic")),
    )

    has_specialized = any(
        bool(lmap) for lid, lmap in nodes_by_lens.items() if lid != "delivery"
    )
    if has_specialized:
        frontier_mode = "problem_solving"
        auto_show_mission_tab = True
    else:
        frontier_mode = "delivery"
        auto_show_mission_tab = False

    if lens_filter == "delivery" or (lens_filter is None and not has_specialized):
        delivery_nodes, wt_races = _project_delivery_adapter(
            root, viewer=viewer, locked_scopes=locked_scopes
        )
        if delivery_nodes:
            nodes_by_lens["delivery"] = delivery_nodes
            _enrich_with_percolation_state(
                root,
                nodes_by_lens,
                dead_ends,
                viewer=viewer,
                locked_scopes=locked_scopes,
                allow_synthesize=False,
            )
        active_races.extend(wt_races)

    _enrich_with_rewind_attempts(root, nodes_by_lens, viewer=viewer, locked_scopes=locked_scopes)

    # For delivery nodes with rewind attempts (and not solved), mark as backtracked.
    if "delivery" in nodes_by_lens:
        for dnode in nodes_by_lens["delivery"].values():
            if dnode["state"] != "solved" and dnode["attempts"]["failed"] > 0:
                dnode["state"] = "backtracked"

    # Final defense-in-depth scope filter prior to any aggregation.
    clean_by_lens: dict[str, dict[str, dict[str, Any]]] = {}
    for lid, lmap in nodes_by_lens.items():
        if lens_filter is not None and lid != lens_filter:
            continue
        kept = {
            nid: node
            for nid, node in lmap.items()
            if _scope_allowed(node["scope_id"], viewer, locked_scopes)
        }
        if kept:
            clean_by_lens[lid] = kept

    return clean_by_lens, dead_ends, active_races, cfg, frontier_mode, auto_show_mission_tab


def _extract_namespace_prefix(node: Mapping[str, Any]) -> str:
    """Derive a compact Macro namespace/module prefix for clustering."""
    meta = node.get("meta") if isinstance(node.get("meta"), Mapping) else None
    explicit = str((meta or {}).get("namespace") or node.get("namespace") or "").strip()
    if explicit:
        parts = [p for p in re.split(r"[./]+", explicit) if p]
        if parts:
            return ".".join(parts[:2])[:80]
    raw_id = str(node.get("node_id") or "").strip()
    if ":" in raw_id:
        raw_id = raw_id.split(":", 1)[1]
    parts = [p for p in re.split(r"[./]+", raw_id) if p]
    if len(parts) >= 2:
        return ".".join(parts[:2])[:80]
    if len(parts) == 1:
        return parts[0][:80]
    return str(node.get("domain") or "root")[:80]


def _build_namespace_clusters(
    nodes: Sequence[Mapping[str, Any]],
    *,
    max_clusters: int = DEFAULT_MAX_CLUSTERS,
) -> list[dict[str, Any]]:
    """Aggregate visible nodes into prioritized Macro namespace super-nodes."""
    clusters: dict[str, dict[str, Any]] = {}
    for n in nodes:
        cid = _extract_namespace_prefix(n)
        depth = max(0, int(n.get("depth") or 0))
        st = normalize_state(n.get("state"))
        mk = normalize_epistemic_mark(n.get("epistemic_mark"))
        c = clusters.get(cid)
        if c is None:
            c = {
                "cluster_id": cid,
                "label": cid,
                "depth_min": depth,
                "depth_max": depth,
                "total": 0,
                "solved": 0,
                "testing": 0,
                "ready": 0,
                "stuck": 0,
                "backtracked": 0,
                "blocked": 0,
                "epistemic_kernel": 0,
                "epistemic_roundtrip": 0,
                "epistemic_agreement": 0,
                "epistemic_claim": 0,
            }
            clusters[cid] = c
        else:
            if depth < c["depth_min"]:
                c["depth_min"] = depth
            if depth > c["depth_max"]:
                c["depth_max"] = depth
        c["total"] += 1
        c[st] += 1
        c[f"epistemic_{mk}"] += 1
    ranked = sorted(
        clusters.values(),
        key=lambda c: (-c["stuck"], -c["testing"], -c["backtracked"], -c["total"], c["cluster_id"]),
    )
    cap = max(1, int(max_clusters))
    return ranked[:cap]


def _downsample_sparkline(
    points: Sequence[Mapping[str, Any]],
    *,
    max_points: int = DEFAULT_MAX_SPARKLINE_POINTS,
) -> list[dict[str, Any]]:
    """Downsample sparkline buckets uniformly to at most ``max_points`` points."""
    cap = max(2, int(max_points))
    n = len(points)
    if n <= cap:
        return [dict(p) for p in points]
    out: list[dict[str, Any]] = []
    for i in range(cap):
        start = (i * n) // cap
        end = ((i + 1) * n) // cap
        if end <= start:
            end = min(n, start + 1)
        chunk = points[start:end]
        out.append(
            {
                "bucket": i,
                "total": sum(int(p.get("total") or 0) for p in chunk),
                "solved": sum(int(p.get("solved") or 0) for p in chunk),
                "testing": sum(int(p.get("testing") or 0) for p in chunk),
                "backtracked": sum(int(p.get("backtracked") or 0) for p in chunk),
                "stuck": sum(int(p.get("stuck") or 0) for p in chunk),
                "blocked": sum(int(p.get("blocked") or 0) for p in chunk),
                "ready": sum(int(p.get("ready") or 0) for p in chunk),
            }
        )
    return out


def _build_trajectory_envelope(
    nodes: Sequence[Mapping[str, Any]],
    *,
    max_points: int = DEFAULT_MAX_TRAJECTORY_ENVELOPE,
) -> dict[str, Any] | None:
    """Build a compact monotonic best-so-far + wave-bucketed envelope for 100K-trial runs."""
    scored: list[tuple[int, str, int, str, float, str, str, str, str]] = []
    baseline_val: float | None = None
    lower_is_better = True
    has_direction = False
    for n in nodes:
        metric = n.get("metric") if isinstance(n.get("metric"), Mapping) else None
        meta = n.get("meta") if isinstance(n.get("meta"), Mapping) else None
        cand_raw = None
        wave = int(n.get("depth") or 0)
        if metric is not None:
            cand_raw = metric.get("candidate_value")
            if cand_raw is None:
                cand_raw = metric.get("value")
            if baseline_val is None:
                baseline_val = _coerce_finite_float(metric.get("baseline_value"))
            if not has_direction and metric.get("metric_direction"):
                mdir = str(metric.get("metric_direction") or "").strip().lower()
                lower_is_better = mdir not in ("max", "higher", "up")
                has_direction = True
            w_raw = metric.get("wave")
            if isinstance(w_raw, int) and not isinstance(w_raw, bool):
                wave = max(0, w_raw)
        elif meta is not None:
            cand_raw = meta.get("metric_value")
            if baseline_val is None:
                baseline_val = _coerce_finite_float(meta.get("baseline_value"))
        val = _coerce_finite_float(cand_raw)
        if val is None:
            continue
        raw_kd = str((metric or {}).get("keep_decision") or "").strip().lower()
        if raw_kd in HUB_LENS_TRAJECTORY_STATUSES:
            status = raw_kd
        else:
            st = normalize_state(n.get("state"))
            status = st if st in HUB_LENS_TRAJECTORY_STATUSES else "keep"
        scored.append(
            (
                wave,
                str(n.get("updated_at") or ""),
                int(n.get("seq") or 0),
                str(n.get("node_id") or ""),
                val,
                status,
                _sanitize_text(n.get("title") or n.get("node_id") or "", max_chars=80),
                normalize_epistemic_mark(n.get("epistemic_mark")),
                str((metric or {}).get("platform") or ""),
            )
        )
    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], item[1], item[2], item[3]))

    def _is_better(a: float, b: float) -> bool:
        return (a < b) if lower_is_better else (a > b)

    # First aggregate by wave while tracking global monotonic new-best steps
    best_val: float | None = None
    best_node_id = ""
    wave_buckets: dict[int, dict[str, Any]] = {}
    wave_order: list[int] = []
    frontier_steps: list[dict[str, Any]] = []

    for wave, _ts, _seq, nid, val, status, title, mark, _plat in scored:
        is_new_best = False
        if best_val is None or _is_better(val, best_val):
            best_val = val
            best_node_id = nid
            is_new_best = True
            frontier_steps.append(
                {
                    "wave": wave,
                    "value": round(val, 6),
                    "best_so_far": round(best_val, 6),
                    "status": status,
                    "is_new_best": True,
                    "node_id": nid,
                    "title": title,
                    "epistemic_mark": mark,
                }
            )
        wb = wave_buckets.get(wave)
        if wb is None:
            wb = {
                "wave": wave,
                "value": round(val, 6),
                "best_so_far": round(best_val, 6),
                "count": 1,
                "kept": 1 if status in ("keep", "beam_keep", "solved") else 0,
                "discarded": 1 if status == "discard" else 0,
                "backtracked": 1 if status == "backtracked" else 0,
                "status": status,
                "is_new_best": is_new_best,
                "node_id": nid,
                "title": title,
                "epistemic_mark": mark,
                "_best_in_wave": val,
            }
            wave_buckets[wave] = wb
            wave_order.append(wave)
        else:
            wb["count"] += 1
            if status in ("keep", "beam_keep", "solved"):
                wb["kept"] += 1
            elif status == "discard":
                wb["discarded"] += 1
            elif status == "backtracked":
                wb["backtracked"] += 1
            if _is_better(val, wb["_best_in_wave"]):
                wb["_best_in_wave"] = val
                wb["value"] = round(val, 6)
                wb["status"] = status
                wb["node_id"] = nid
                wb["title"] = title
                wb["epistemic_mark"] = mark
            wb["best_so_far"] = round(best_val, 6)
            if is_new_best:
                wb["is_new_best"] = True

    cap = max(2, int(max_points))
    raw_waves = [wave_buckets[w] for w in wave_order]
    for wb in raw_waves:
        wb.pop("_best_in_wave", None)

    truncated = False
    if len(raw_waves) <= cap:
        points = raw_waves
    else:
        truncated = True
        # Downsample waves into cap buckets, always keeping the best wave in each bucket
        points = []
        n_waves = len(raw_waves)
        for i in range(cap):
            start = (i * n_waves) // cap
            end = ((i + 1) * n_waves) // cap
            if end <= start:
                end = min(n_waves, start + 1)
            chunk = raw_waves[start:end]
            pick = chunk[0]
            for cand in chunk[1:]:
                if _is_better(float(cand["value"]), float(pick["value"])):
                    pick = cand
            points.append(
                {
                    "wave": pick["wave"],
                    "value": pick["value"],
                    "best_so_far": chunk[-1]["best_so_far"],
                    "count": sum(int(c["count"]) for c in chunk),
                    "kept": sum(int(c["kept"]) for c in chunk),
                    "discarded": sum(int(c["discarded"]) for c in chunk),
                    "backtracked": sum(int(c["backtracked"]) for c in chunk),
                    "status": pick["status"],
                    "is_new_best": any(bool(c["is_new_best"]) for c in chunk),
                    "node_id": pick["node_id"],
                    "title": pick["title"],
                    "epistemic_mark": pick["epistemic_mark"],
                }
            )

    if len(frontier_steps) > cap:
        step_out = [frontier_steps[0]]
        inner_cap = cap - 2
        if inner_cap > 0:
            span = len(frontier_steps) - 2
            for i in range(inner_cap):
                idx = 1 + (i * span) // inner_cap
                step_out.append(frontier_steps[idx])
        step_out.append(frontier_steps[-1])
        frontier_steps = step_out

    result: dict[str, Any] = {
        "direction": "min" if lower_is_better else "max",
        "total_trials": len(scored),
        "total_waves": len(raw_waves),
        "best_value": round(best_val, 6) if best_val is not None else None,
        "best_node_id": best_node_id,
        "points": points[:cap],
        "frontier_points": frontier_steps[:cap],
        "truncated": truncated,
    }
    if baseline_val is not None:
        result["baseline"] = round(baseline_val, 6)
    return result


def _select_focus_node_cone(
    nodes_map: Mapping[str, dict[str, Any]],
    focus_node: str,
    *,
    hops: int = DEFAULT_FOCUS_NODE_HOPS,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Return the local N-hop dependency cone around ``focus_node`` (both upstream & downstream)."""
    if focus_node not in nodes_map:
        return []
    eff_hops = max(0, min(int(hops), MAX_FOCUS_NODE_HOPS))
    cap = max(1, int(limit))
    # Build reverse adjacency lazily only when BFS needs downstream neighbors
    rev_adj: dict[str, list[str]] = defaultdict(list)
    if eff_hops > 0:
        for nid, n in nodes_map.items():
            for p in n.get("parents") or ():
                if p in nodes_map:
                    rev_adj[p].append(nid)
            for rel in n.get("relations") or ():
                tgt = rel.get("target")
                if tgt and tgt in nodes_map:
                    rev_adj[tgt].append(nid)
    visited: set[str] = {focus_node}
    ordered: list[dict[str, Any]] = [nodes_map[focus_node]]
    queue: deque[tuple[str, int]] = deque([(focus_node, 0)])
    while queue and len(ordered) < cap:
        cur_id, dist = queue.popleft()
        if dist >= eff_hops:
            continue
        cur = nodes_map[cur_id]
        neighbors: list[str] = []
        neighbors.extend(cur.get("parents") or ())
        neighbors.extend(cur.get("children") or ())
        neighbors.extend(rel.get("target") or "" for rel in (cur.get("relations") or ()))
        neighbors.extend(rev_adj.get(cur_id) or ())
        for nb in neighbors:
            if nb and nb in nodes_map and nb not in visited:
                visited.add(nb)
                ordered.append(nodes_map[nb])
                queue.append((nb, dist + 1))
                if len(ordered) >= cap:
                    break
    return ordered


def _select_frontier_window(
    nodes_map: Mapping[str, dict[str, Any]],
    *,
    limit: int = 200,
    gap_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Select the high-signal active frontier window (gaps, races, dead-ends, 1-2 hop context)."""
    cap = max(1, int(limit))
    gids = gap_ids or set()
    stuck_seeds: list[dict[str, Any]] = []
    testing_seeds: list[dict[str, Any]] = []
    backtracked_seeds: list[dict[str, Any]] = []
    roots: list[dict[str, Any]] = []
    max_depth = 0
    for n in nodes_map.values():
        d = int(n.get("depth") or 0)
        if d > max_depth:
            max_depth = d
        st = n.get("state")
        if st == "stuck" or n["node_id"] in gids:
            stuck_seeds.append(n)
        elif st == "testing" or int(n["attempts"]["active_races"]) > 0:
            testing_seeds.append(n)
        elif st == "backtracked":
            backtracked_seeds.append(n)
    # Grab a handful of highest-depth root/main anchors
    for n in nodes_map.values():
        if int(n.get("depth") or 0) == max_depth:
            roots.append(n)
            if len(roots) >= 12:
                break

    stuck_seeds.sort(
        key=lambda n: (-int(n["attempts"]["failed"]), -int(n["depth"]), str(n["node_id"]))
    )
    testing_seeds.sort(
        key=lambda n: (-int(n["attempts"]["active_races"]), -int(n["depth"]), str(n["node_id"]))
    )
    backtracked_seeds.sort(
        key=lambda n: (str(n.get("updated_at") or ""), int(n.get("depth") or 0), str(n["node_id"])),
        reverse=True,
    )

    selected: dict[str, dict[str, Any]] = {}
    queue: deque[tuple[str, int]] = deque()
    # Reserve proportional budgets for each high-signal seed class
    for n in stuck_seeds[: max(1, cap // 3)]:
        nid = n["node_id"]
        if nid not in selected and len(selected) < cap:
            selected[nid] = n
            queue.append((nid, 0))
    for n in testing_seeds[: max(1, cap // 3)]:
        nid = n["node_id"]
        if nid not in selected and len(selected) < cap:
            selected[nid] = n
            queue.append((nid, 0))
    for n in backtracked_seeds[: max(1, cap // 6)]:
        nid = n["node_id"]
        if nid not in selected and len(selected) < cap:
            selected[nid] = n
            queue.append((nid, 0))
    for n in roots[:8]:
        nid = n["node_id"]
        if nid not in selected and len(selected) < cap:
            selected[nid] = n
            queue.append((nid, 0))

    # Expand 1-2 hops along parents/children/relations toward root/main
    while queue and len(selected) < cap:
        cur_id, dist = queue.popleft()
        if dist >= 2:
            continue
        cur = nodes_map[cur_id]
        neighbors: list[str] = []
        neighbors.extend(cur.get("parents") or ())
        neighbors.extend(cur.get("children") or ())
        neighbors.extend(rel.get("target") or "" for rel in (cur.get("relations") or ()))
        for nb in neighbors:
            if nb and nb in nodes_map and nb not in selected:
                selected[nb] = nodes_map[nb]
                queue.append((nb, dist + 1))
                if len(selected) >= cap:
                    break

    # If still under cap (e.g. calm repo with mostly solved/ready nodes), fill by depth desc
    if len(selected) < cap and len(selected) < len(nodes_map):
        for n in nodes_map.values():
            if len(selected) >= cap:
                break
            nid = n["node_id"]
            if nid not in selected:
                selected[nid] = n

    out = list(selected.values())
    out.sort(key=lambda n: (-int(n["depth"]), str(n["node_id"])))
    return out


def _paginate_epistemic_feed(
    nodes: Sequence[Mapping[str, Any]],
    *,
    act: str | None = None,
    sort: str = "newest",
    q: str | None = None,
    limit: int = HUB_LENS_DEFAULT_MAX_FEED,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Filter, sort, and paginate epistemic feed entries across all visible nodes."""
    inbound_counts: dict[str, int] = defaultdict(int)
    visible_ids = {str(n.get("node_id") or "") for n in nodes}
    for n in nodes:
        for rel in n.get("relations") or ():
            tgt = str(rel.get("target") or "")
            if tgt in visible_ids:
                inbound_counts[tgt] += 1

    act_filter = str(act or "").strip().lower() or None
    q_filter = str(q or "").strip().lower() or None
    sort_mode = sort if sort in VALID_FEED_SORTS else "newest"

    entries: list[dict[str, Any]] = []
    for n in nodes:
        nid = str(n.get("node_id") or "")
        meta = n.get("meta") if isinstance(n.get("meta"), Mapping) else {}
        raw_kind = str(meta.get("act") or meta.get("kind") or "").strip().lower()
        st = normalize_state(n.get("state"))
        if raw_kind in HUB_LENS_FEED_ACTS:
            entry_act = raw_kind
        elif st == "stuck":
            entry_act = "stuck"
        elif st == "backtracked":
            entry_act = "refutation"
        elif raw_kind == "theorem":
            entry_act = "lemma"
        else:
            entry_act = "finding"
        if act_filter and act_filter != "all" and entry_act != act_filter:
            continue
        title = str(n.get("title") or nid)
        summary_src = str(
            meta.get("summary")
            or n.get("error_signature")
            or ((n.get("negative_memory") or [""])[-1] if n.get("negative_memory") else "")
        )
        if q_filter and q_filter not in nid.lower() and q_filter not in title.lower() and q_filter not in summary_src.lower():
            continue
        rels = list(n.get("relations") or ())
        cites = list(dict.fromkeys(str(r.get("target") or "") for r in rels if r.get("target") in visible_ids))[:12]
        rel_types = {str(r.get("type") or "") for r in rels}
        stance = ""
        if "refutes" in rel_types or "contradicts" in rel_types or st == "backtracked":
            stance = "disputes"
        elif "supports" in rel_types:
            stance = "supports"
        entry: dict[str, Any] = {
            "id": nid,
            "act": entry_act,
            "epistemic_mark": normalize_epistemic_mark(n.get("epistemic_mark")),
            "title": title,
            "summary": summary_src,
            "cited_by_count": inbound_counts.get(nid, 0),
            "created_at": str(n.get("updated_at") or ""),
            "seq": int(n.get("seq") or 0),
            "epic": str(n.get("epic") or ""),
            "card_id": str(n.get("card_id") or ""),
        }
        if stance:
            entry["stance"] = stance
        if cites:
            entry["cites"] = cites
        entries.append(entry)

    if sort_mode == "most_cited":
        entries.sort(
            key=lambda e: (
                -int(e.get("cited_by_count") or 0),
                str(e.get("created_at") or ""),
                -int(e.get("seq") or 0),
                str(e.get("id") or ""),
            )
        )
    else:
        entries.sort(
            key=lambda e: (
                str(e.get("created_at") or ""),
                int(e.get("seq") or 0),
                str(e.get("id") or ""),
            ),
            reverse=True,
        )

    total_filtered = len(entries)
    eff_limit = max(1, min(int(limit or HUB_LENS_DEFAULT_MAX_FEED), 500))
    eff_offset = max(0, int(offset or 0))
    page = entries[eff_offset : eff_offset + eff_limit]
    has_more = (eff_offset + eff_limit) < total_filtered
    return page, total_filtered, has_more


def _build_depth_bins_with_totals(nodes: Sequence[Mapping[str, Any]]) -> list[dict[str, int]]:
    """Aggregate per-depth state counts including explicit ``total`` across all matching nodes."""
    by_depth: dict[int, dict[str, int]] = {}
    for node in nodes:
        d = max(0, int(node.get("depth") or 0))
        bucket = by_depth.get(d)
        if bucket is None:
            bucket = {"depth": d, "total": 0}
            for st in FRONTIER_STATES:
                bucket[st] = 0
            by_depth[d] = bucket
        st_key = normalize_state(node.get("state"))
        bucket[st_key] += 1
        bucket["total"] += 1
    return [by_depth[d] for d in sorted(by_depth)]


def build_frontier(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    lens_id: str | None = None,
    gaps_only: bool = False,
    gap_limit: int = DEFAULT_GAP_LEDGER_LIMIT,
    config_path: Path | None = None,
    registry: cns_storage.StoreRegistry | None = None,
    extra_module_hooks: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the ``ViewerContext``-filtered universal Solution Frontier summary."""
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    safe_lens = validate_lens_id(lens_id) if lens_id else None

    nodes_by_lens, dead_ends, active_races, cfg, frontier_mode, auto_show_mission_tab = _collect_all_lenses(
        root,
        viewer=eff_viewer,
        config_path=config_path,
        registry=registry,
        extra_module_hooks=extra_module_hooks,
        lens_filter=safe_lens,
    )

    all_nodes: list[dict[str, Any]] = []
    for lid in sorted(nodes_by_lens):
        all_nodes.extend(nodes_by_lens[lid].values())

    all_gaps = promote_gap_ledger(
        all_nodes,
        gap_threshold=cfg["gap_threshold"],
        gap_min_models=cfg["gap_min_models"],
    )
    eff_gap_limit = max(1, min(int(gap_limit or DEFAULT_GAP_LEDGER_LIMIT), 500))
    gap_total = len(all_gaps)
    gap_ledger = all_gaps[:eff_gap_limit]
    # Refresh per-lens counts after Gap Ledger marks failing nodes as "stuck".
    lenses_summary: list[dict[str, Any]] = []
    for lid in sorted(nodes_by_lens):
        lnodes = list(nodes_by_lens[lid].values())
        lenses_summary.append(
            {
                "lens_id": lid,
                "builtin": lid in BUILTIN_LENS_IDS,
                "counts": _state_counts(lnodes),
                "epistemic_counts": _epistemic_counts(lnodes),
            }
        )

    # Also reflect any backtracked nodes that came from streams/adapters in dead_ends summary.
    seen_dead = {d["node_id"] for d in dead_ends}
    for n in all_nodes:
        if n["state"] == "backtracked" and n["node_id"] not in seen_dead:
            seen_dead.add(n["node_id"])
            dead_ends.append(
                {
                    "node_id": n["node_id"],
                    "target_key": n["title"],
                    "summary": n["error_signature"] or (n["negative_memory"][-1] if n["negative_memory"] else "backtracked"),
                    "scope_id": n["scope_id"],
                    "created_at": n["updated_at"],
                }
            )

    raw_spark = compute_sparkline(all_nodes, buckets=min(cfg["sparkline_buckets"], DEFAULT_MAX_SPARKLINE_POINTS))
    sparkline = _downsample_sparkline(raw_spark, max_points=DEFAULT_MAX_SPARKLINE_POINTS)

    payload: dict[str, Any] = {
        "schema_version": FRONTIER_SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "frontier_mode": frontier_mode,
        "auto_show_mission_tab": auto_show_mission_tab,
        "lens_filter": safe_lens,
        "gap_threshold": cfg["gap_threshold"],
        "gap_min_models": cfg["gap_min_models"],
        "counts": _state_counts(all_nodes),
        "epistemic_counts": _epistemic_counts(all_nodes),
        "epistemic_summary": epistemic_summary(all_nodes),
        "attempt_honesty": compute_attempt_honesty(all_nodes),
        "control_arms": compute_control_arms(all_nodes),
        "sparkline": sparkline,
        "lenses": lenses_summary,
        "gap_ledger": gap_ledger,
        "gap_total": gap_total,
        "active_races": active_races,
        "dead_ends": dead_ends,
        "visible_scopes": sorted(eff_viewer.visible),
        "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
    }
    if gaps_only:
        payload["nodes"] = [n for n in all_nodes if n["state"] == "stuck"]
    return payload


def build_lens(
    repo_root: Path | str,
    lens_id: str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    limit: int = 200,
    offset: int = 0,
    state: str | None = None,
    focus: str | None = None,
    depth: int | None = None,
    namespace: str | None = None,
    q: str | None = None,
    focus_node: str | None = None,
    hops: int = DEFAULT_FOCUS_NODE_HOPS,
    wave_min: int | None = None,
    wave_max: int | None = None,
    act: str | None = None,
    sort: str = "newest",
    gap_limit: int = DEFAULT_GAP_LEDGER_LIMIT,
    config_path: Path | None = None,
    registry: cns_storage.StoreRegistry | None = None,
    extra_module_hooks: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a paginated, windowed, ``ViewerContext``-filtered Mission Lens payload."""
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    safe_lens = validate_lens_id(lens_id)
    nodes_by_lens, dead_ends, active_races, cfg, frontier_mode, auto_show_mission_tab = _collect_all_lenses(
        root,
        viewer=eff_viewer,
        config_path=config_path,
        registry=registry,
        extra_module_hooks=extra_module_hooks,
        lens_filter=safe_lens,
    )
    if safe_lens not in nodes_by_lens and safe_lens not in BUILTIN_LENS_IDS:
        raise LensNotFoundError(f"Lens {safe_lens!r} not found")

    lens_map = nodes_by_lens.get(safe_lens, {})
    lnodes = list(lens_map.values())
    all_gaps = promote_gap_ledger(
        lnodes,
        gap_threshold=cfg["gap_threshold"],
        gap_min_models=cfg["gap_min_models"],
    )
    eff_gap_limit = max(1, min(int(gap_limit or DEFAULT_GAP_LEDGER_LIMIT), 500))
    gap_total = len(all_gaps)
    gap_ledger = all_gaps[:eff_gap_limit]
    gap_ids = {str(g["node_id"]) for g in all_gaps}

    # Macro summaries computed over ALL visible lens nodes (namespace_clusters always lets UI switch clusters).
    namespace_clusters = _build_namespace_clusters(lnodes, max_clusters=DEFAULT_MAX_CLUSTERS)

    # Apply attribute filters before depth_bins & window selection.
    state_filter = str(state or "").strip().lower() or None
    ns_filter = str(namespace or "").strip() or None
    q_filter = str(q or "").strip().lower() or None
    focus_node_clean = str(focus_node or "").strip() or None
    eff_sort = str(sort or "newest").strip().lower()
    if eff_sort not in VALID_FEED_SORTS:
        eff_sort = "newest"
    act_clean = str(act or "").strip().lower() or None

    matching: list[dict[str, Any]] = lnodes
    if state_filter and state_filter in FRONTIER_STATES:
        matching = [n for n in matching if n["state"] == state_filter]
    if depth is not None:
        d_target = int(depth)
        matching = [n for n in matching if int(n.get("depth") or 0) == d_target]
    if ns_filter:
        ns_low = ns_filter.lower()
        matching = [
            n for n in matching
            if _extract_namespace_prefix(n).lower().startswith(ns_low)
            or str(n.get("node_id") or "").lower().startswith(ns_low)
            or str(n.get("node_id") or "").lower().startswith(f"{safe_lens}:{ns_low}".lower())
        ]
    if q_filter:
        matching = [
            n for n in matching
            if q_filter in str(n.get("node_id") or "").lower()
            or q_filter in str(n.get("title") or "").lower()
            or q_filter in str((n.get("meta") or {}).get("summary") or "").lower()
            or q_filter in str(n.get("error_signature") or "").lower()
        ]
    if wave_min is not None or wave_max is not None:
        w_min = int(wave_min) if wave_min is not None else None
        w_max = int(wave_max) if wave_max is not None else None
        wave_filtered: list[dict[str, Any]] = []
        for n in matching:
            m = n.get("metric") if isinstance(n.get("metric"), Mapping) else None
            w = m.get("wave") if (m and isinstance(m.get("wave"), int) and not isinstance(m.get("wave"), bool)) else int(n.get("depth") or 0)
            if w_min is not None and w < w_min:
                continue
            if w_max is not None and w > w_max:
                continue
            wave_filtered.append(n)
        matching = wave_filtered

    # Depth histogram bins across ALL matching nodes (pre-windowing, O(depth_layers), <15 KiB).
    depth_bins = _build_depth_bins_with_totals(matching)

    max_lim = cfg["max_nodes_per_lens"]
    eff_limit = max(1, min(int(limit or 200), max_lim))
    eff_offset = max(0, int(offset or 0))

    raw_focus = str(focus or "").strip().lower() or None
    if raw_focus in VALID_FOCUS_MODES:
        eff_focus = raw_focus
    else:
        eff_focus = "frontier" if len(matching) > HYPERSCALE_NODE_THRESHOLD else "all"

    if focus_node_clean:
        page = _select_focus_node_cone(
            lens_map,
            focus_node_clean,
            hops=hops,
            limit=eff_limit,
        )
        total_window_source = len(page)
        has_more = False
    elif eff_focus == "clusters":
        page = []
        total_window_source = len(matching)
        has_more = False
    elif eff_focus == "gaps":
        gap_nodes = [n for n in matching if n["state"] == "stuck" or n["node_id"] in gap_ids]
        gap_nodes.sort(key=lambda n: (-int(n["attempts"]["failed"]), -int(n["depth"]), str(n["node_id"])))
        total_window_source = len(gap_nodes)
        page = gap_nodes[eff_offset : eff_offset + eff_limit]
        has_more = (eff_offset + eff_limit) < total_window_source
    elif eff_focus == "frontier":
        matching_map = lens_map if len(matching) == len(lnodes) else {n["node_id"]: n for n in matching}
        page = _select_frontier_window(matching_map, limit=eff_limit, gap_ids=gap_ids)
        total_window_source = len(matching)
        has_more = len(page) < total_window_source
    else:
        matching_sorted = sorted(matching, key=lambda n: (-int(n["depth"]), str(n["node_id"])))
        total_window_source = len(matching_sorted)
        page = matching_sorted[eff_offset : eff_offset + eff_limit]
        has_more = (eff_offset + eff_limit) < total_window_source

    page_ids = {n["node_id"] for n in page}
    include_external_targets = len(lnodes) <= 2000
    edges: list[dict[str, str]] = []
    for n in page:
        for rel in n["relations"]:
            tgt = rel["target"]
            if tgt in page_ids or (include_external_targets and tgt in lens_map):
                edges.append({"from": n["node_id"], "to": tgt, "rel": rel["type"]})

    raw_spark = compute_sparkline(lnodes, buckets=min(cfg["sparkline_buckets"], DEFAULT_MAX_SPARKLINE_POINTS))
    sparkline = _downsample_sparkline(raw_spark, max_points=DEFAULT_MAX_SPARKLINE_POINTS)
    lnode_ids = set(lens_map.keys())

    payload: dict[str, Any] = {
        "schema_version": FRONTIER_SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "frontier_mode": frontier_mode,
        "auto_show_mission_tab": auto_show_mission_tab,
        "lens_id": safe_lens,
        "builtin": safe_lens in BUILTIN_LENS_IDS,
        "focus": eff_focus,
        "counts": _state_counts(lnodes),
        "epistemic_counts": _epistemic_counts(lnodes),
        "epistemic_summary": epistemic_summary(lnodes),
        "attempt_honesty": compute_attempt_honesty(lnodes),
        "control_arms": compute_control_arms(lnodes),
        "sparkline": sparkline,
        "depth_bins": depth_bins,
        "namespace_clusters": namespace_clusters,
        "gap_ledger": gap_ledger,
        "gap_total": gap_total,
        "active_races": active_races,
        "dead_ends": [d for d in dead_ends if d["node_id"] in lnode_ids],
        "nodes": page,
        "edges": edges,
        "pagination": {
            "total": total_window_source,
            "total_nodes": len(lnodes),
            "limit": eff_limit,
            "offset": eff_offset,
            "has_more": has_more,
        },
        "filters": {
            "state": state_filter,
            "focus": eff_focus,
            "depth": int(depth) if depth is not None else None,
            "namespace": ns_filter,
            "q": q_filter,
            "focus_node": focus_node_clean,
            "hops": max(0, min(int(hops), MAX_FOCUS_NODE_HOPS)),
            "wave_min": int(wave_min) if wave_min is not None else None,
            "wave_max": int(wave_max) if wave_max is not None else None,
            "act": act_clean,
            "sort": eff_sort,
        },
        "visible_scopes": sorted(eff_viewer.visible),
        "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
    }

    if safe_lens == "experiments-search":
        envelope = _build_trajectory_envelope(matching, max_points=DEFAULT_MAX_TRAJECTORY_ENVELOPE)
        if envelope is not None:
            payload["trajectory_envelope"] = envelope

    if safe_lens == "reasoning-dialectic":
        feed_page, feed_total, feed_has_more = _paginate_epistemic_feed(
            matching,
            act=act_clean,
            sort=eff_sort,
            q=q_filter,
            limit=eff_limit,
            offset=eff_offset,
        )
        payload["feed"] = feed_page
        payload["feed_pagination"] = {
            "total_filtered": feed_total,
            "limit": eff_limit,
            "offset": eff_offset,
            "has_more": feed_has_more,
            "act": act_clean or "all",
            "sort": eff_sort,
        }

    return payload


def frontier_disk_signature(repo_root: Path | str, *, lens_id: str | None = None) -> str:
    """Compute a fast stat-only signature over frontier, cortex, percolation, SQLite WAL, and attempts files for ETag caching."""
    root = _resolve_root(repo_root)
    fdir = _frontier_dir(root)
    cdir = cns_board.board_dir(root) / "cortex"
    local_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")
    parts: list[str] = []

    def _append_stat(label: str, target: Path, *, include_missing: bool = False) -> None:
        try:
            st = os.lstat(str(target))
            parts.append(f"{label}:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            if include_missing:
                parts.append(f"{label}:0:0")

    for label, target in (
        ("frontier", fdir),
        ("cortex", cdir),
        ("attempts", local_dir / "attempts"),
        ("specs", root / "specs"),
    ):
        _append_stat(label, target, include_missing=True)

    _append_stat("f/meta", fdir / "meta.json")
    for lid, fpath in _discover_stream_files(root, lens_id):
        _append_stat(f"s/{lid}/{fpath.parent.name}", fpath)

    f_scopes = fdir / "scopes"
    if f_scopes.is_dir() and not f_scopes.is_symlink():
        try:
            sc_dirs = sorted(f_scopes.iterdir())
        except OSError:
            sc_dirs = []
        for sc_dir in sc_dirs:
            if not sc_dir.is_dir() or sc_dir.is_symlink():
                continue
            for fname in ("percolation_state.json", "clean_room_probes.jsonl", "clean_room_probes.1.jsonl"):
                _append_stat(f"fp/{sc_dir.name}/{fname}", sc_dir / fname)

    for cname in (
        "meta.json",
        "facts.jsonl",
        "invalidations.jsonl",
        "semantic_leases.json",
        "subtasks.jsonl",
        "reverse_deps.json",
        "notify_deltas.jsonl",
    ):
        _append_stat(f"c/{cname}", cdir / cname)

    c_scopes = cdir / "scopes"
    if c_scopes.is_dir() and not c_scopes.is_symlink():
        try:
            csc_dirs = sorted(c_scopes.iterdir())
        except OSError:
            csc_dirs = []
        for csc_dir in csc_dirs:
            if not csc_dir.is_dir() or csc_dir.is_symlink():
                continue
            try:
                children = sorted(csc_dir.iterdir())
            except OSError:
                children = []
            for child in children:
                if child.is_symlink() or not child.is_file():
                    continue
                _append_stat(f"cs/{csc_dir.name}/{child.name}", child)

    tier1_dir = local_dir / "tier1"
    if tier1_dir.is_dir() and not tier1_dir.is_symlink():
        for tname in ("board.sqlite", "board.sqlite-wal", "board.sqlite-shm"):
            _append_stat(f"t1/{tname}", tier1_dir / tname)

    return "|".join(parts)


# ---------------------------------------------------------------------------
# Hub Tier-1 Declarative Mission Lens Export (cns.hub.lens.v1)
# ---------------------------------------------------------------------------


def _sanitize_hub_text(raw: Any, *, max_chars: int = MAX_ERROR_SIGNATURE_CHARS) -> str:
    """Sanitize untrusted text for public Hub JSON: strip ANSI, BiDi, control, HTML/scripts."""
    if raw is None or isinstance(raw, bool):
        return ""
    text = str(raw)
    try:
        text = cns_security.sanitize_untrusted_text(text)
    except Exception:  # noqa: BLE001
        text = "".join(ch for ch in text if ch >= " " or ch in "\n\t")
    text = _BIDI_CONTROL_RE.sub("", text)
    text = _HTML_SCRIPT_STYLE_RE.sub("", text)
    text = _HTML_TAG_RE.sub("", text)
    text = _HTML_UNCLOSED_TAG_RE.sub("", text)
    text = _DANGEROUS_SCHEME_RE.sub("", text)
    text = _INLINE_HANDLER_RE.sub("", text)
    text = " ".join(text.split())
    if max_chars > 0 and len(text) > max_chars:
        return text[: max(0, max_chars - 1)].rstrip() + "\u2026"
    return text


def _sanitize_hub_url(raw: Any) -> str:
    """Allow strictly safe URLs matching cns-lens-widget.js ``safeUrl()`` (no creds, no JS/data)."""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    if not s or len(s) > HUB_LENS_MAX_URL_CHARS:
        return ""
    if _BIDI_CONTROL_RE.search(s) or "\r" in s or "\n" in s or "\t" in s:
        return ""
    if s.startswith(("#", "/")):
        if s.startswith("//"):
            return ""
        return s
    if s.startswith(("./", "../")):
        return s
    parsed = urlsplit(s)
    if parsed.scheme.lower() not in ("http", "https"):
        return ""
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        return ""
    return s


def _safe_rel_path(raw: Any) -> str:
    """Return a clean repo-relative path or ``""`` if absolute or containing traversal."""
    s = _sanitize_hub_text(raw, max_chars=180).replace("\\", "/")
    if not s or s.startswith("/") or ":" in s.split("/", 1)[0]:
        return ""
    parts = [p for p in s.split("/") if p]
    if any(p == ".." for p in parts):
        return ""
    return "/".join(parts)


def _json_byte_size(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _load_hub_lens_manifest_hints(root: Path) -> dict[str, str]:
    """Read optional ``lens:`` hints from ``cns/hub.yaml`` (strictly read-only, fail-soft)."""
    manifest_path = root / "cns" / "hub.yaml"
    raw = cns_board._spi_read_text(root, manifest_path, max_bytes=HUB_LENS_MANIFEST_MAX_BYTES)
    if not raw:
        return {}
    try:
        if __package__:
            from . import cns_hub
        else:  # pragma: no cover
            import cns_hub  # type: ignore[no-redef]
        parsed, _schema_errs, _bidi_errs = cns_hub.parse_hub_manifest_text(raw)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(parsed, Mapping):
        return {}
    lens_cfg = parsed.get("lens")
    if not isinstance(lens_cfg, Mapping):
        return {}
    out: dict[str, str] = {}
    raw_default = str(lens_cfg.get("default") or "").strip().lower()
    if raw_default == "frontier":
        out["default"] = "delivery"
    elif raw_default and _LENS_ID_RE.fullmatch(raw_default) and ".." not in raw_default:
        out["default"] = raw_default
    raw_metric = str(lens_cfg.get("headline_metric") or "").strip().lower()
    if raw_metric in HUB_LENS_HEADLINE_METRICS:
        out["headline_metric"] = raw_metric
    raw_label = _sanitize_hub_text(lens_cfg.get("headline_label") or "", max_chars=80)
    if raw_label:
        out["headline_label"] = raw_label
    return out


def _hub_lens_kind_for(lens_id: str) -> str:
    if lens_id == "delivery":
        return "frontier"
    if lens_id in SPECIALIZED_LENS_IDS:
        return lens_id
    return "custom-declarative"


def _hub_headline_defaults(lens_kind: str) -> tuple[str, str]:
    if lens_kind == "lean-proof":
        return ("lemmas_proved", "Kernel-Verified Lemmas")
    if lens_kind == "experiments-search":
        return ("best_metric", "Best Frontier Metric")
    if lens_kind == "reasoning-dialectic":
        return ("resolved_questions", "Resolved Questions")
    if lens_kind == "frontier":
        return ("cards_done", "Verified Cards Done")
    return ("solved_count", "Solved Nodes")


def _extract_safe_node_href(node: Mapping[str, Any]) -> str:
    meta = node.get("meta")
    if isinstance(meta, Mapping):
        return _sanitize_hub_url(meta.get("href") or meta.get("url") or "")
    return ""


def _build_depth_histogram_bins(nodes: Sequence[Mapping[str, Any]]) -> list[dict[str, int]]:
    by_depth: dict[int, dict[str, int]] = {}
    for node in nodes:
        d = max(0, int(node.get("depth") or 0))
        bucket = by_depth.get(d)
        if bucket is None:
            bucket = {"depth": d}
            for st in FRONTIER_STATES:
                bucket[st] = 0
            by_depth[d] = bucket
        st_key = normalize_state(node.get("state"))
        bucket[st_key] += 1
    return [by_depth[d] for d in sorted(by_depth)]


def _build_cumulative_sparkline(buckets: Sequence[Mapping[str, Any]]) -> list[int]:
    if not buckets:
        return []
    out: list[int] = []
    running = 0
    for b in buckets:
        running += int(b.get("solved") or 0)
        out.append(running)
    return out


def _coerce_finite_float(raw: Any) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val != val or val in (float("inf"), float("-inf")):
        return None
    return val


def _build_trajectory_block(nodes: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    ordered = sorted(
        nodes,
        key=lambda n: (
            int((n.get("metric") or {}).get("wave") or n.get("depth") or 0)
            if isinstance(n.get("metric"), Mapping)
            and isinstance((n.get("metric") or {}).get("wave"), int)
            and not isinstance((n.get("metric") or {}).get("wave"), bool)
            else int(n.get("depth") or 0),
            str(n.get("updated_at") or ""),
            int(n.get("seq") or 0),
            str(n.get("node_id") or ""),
        ),
    )
    points: list[dict[str, Any]] = []
    baseline_val: float | None = None
    lower_is_better = True
    for n in ordered:
        metric = n.get("metric") if isinstance(n.get("metric"), Mapping) else None
        meta = n.get("meta") if isinstance(n.get("meta"), Mapping) else None
        cand_raw = None
        if metric is not None:
            cand_raw = metric.get("candidate_value")
            if baseline_val is None:
                baseline_val = _coerce_finite_float(metric.get("baseline_value"))
            mdir = str(metric.get("metric_direction") or "").strip().lower()
            if mdir in ("max", "higher", "up"):
                lower_is_better = False
        elif meta is not None:
            cand_raw = meta.get("metric_value")
            if baseline_val is None:
                baseline_val = _coerce_finite_float(meta.get("baseline_value"))
        val = _coerce_finite_float(cand_raw)
        if val is None:
            continue
        raw_kd = str((metric or {}).get("keep_decision") or "").strip().lower()
        if raw_kd in HUB_LENS_TRAJECTORY_STATUSES:
            status = raw_kd
        else:
            st = normalize_state(n.get("state"))
            status = st if st in HUB_LENS_TRAJECTORY_STATUSES else "keep"
        pt: dict[str, Any] = {
            "label": _sanitize_hub_text(n.get("title") or n.get("node_id"), max_chars=80),
            "value": round(val, 6),
            "status": status,
            "epistemic_mark": normalize_epistemic_mark(n.get("epistemic_mark")),
        }
        href = _extract_safe_node_href(n)
        if href:
            pt["href"] = href
        points.append(pt)
    if not points:
        return None
    block: dict[str, Any] = {
        "type": "trajectory_plot",
        "title": "Optimization Trajectory",
        "lower_is_better": lower_is_better,
        "points": points[:HUB_LENS_DEFAULT_MAX_TRAJECTORY],
    }
    if baseline_val is not None:
        block["baseline"] = round(baseline_val, 6)
    return block


def _build_epistemic_feed_block(
    nodes: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    inbound_counts: dict[str, int] = defaultdict(int)
    visible_ids = {str(n.get("node_id") or "") for n in nodes}
    for n in nodes:
        for rel in n.get("relations") or ():
            tgt = str(rel.get("target") or "")
            if tgt in visible_ids:
                inbound_counts[tgt] += 1

    entries: list[dict[str, Any]] = []
    for n in nodes:
        nid = str(n.get("node_id") or "")
        meta = n.get("meta") if isinstance(n.get("meta"), Mapping) else {}
        raw_kind = str(meta.get("act") or meta.get("kind") or "").strip().lower()
        st = normalize_state(n.get("state"))
        if raw_kind in HUB_LENS_FEED_ACTS:
            act = raw_kind
        elif st == "stuck":
            act = "stuck"
        elif st == "backtracked":
            act = "refutation"
        elif raw_kind == "theorem":
            act = "lemma"
        else:
            act = "finding"

        rels = list(n.get("relations") or ())
        cites = list(dict.fromkeys(str(r.get("target") or "") for r in rels if r.get("target") in visible_ids))[:12]
        rel_types = {str(r.get("type") or "") for r in rels}
        stance = ""
        if "refutes" in rel_types or "contradicts" in rel_types or st == "backtracked":
            stance = "disputes"
        elif "supports" in rel_types:
            stance = "supports"

        summary_src = (
            meta.get("summary")
            or n.get("error_signature")
            or ((n.get("negative_memory") or [""])[-1] if n.get("negative_memory") else "")
        )
        entry: dict[str, Any] = {
            "id": _sanitize_hub_text(nid, max_chars=_SAFE_NODE_ID_MAX_CHARS),
            "act": act,
            "epistemic_mark": normalize_epistemic_mark(n.get("epistemic_mark")),
            "title": _sanitize_hub_text(n.get("title") or nid, max_chars=160),
            "cited_by_count": inbound_counts.get(nid, 0),
        }
        summary = _sanitize_hub_text(summary_src, max_chars=240)
        if summary:
            entry["summary"] = summary
        if stance:
            entry["stance"] = stance
        if cites:
            entry["cites"] = [_sanitize_hub_text(c, max_chars=_SAFE_NODE_ID_MAX_CHARS) for c in cites]
        created_at = _sanitize_hub_text(n.get("updated_at") or "", max_chars=40)
        if created_at:
            entry["created_at"] = created_at
        href = _extract_safe_node_href(n)
        if href:
            entry["href"] = href
        entries.append(entry)

    if not entries:
        return None
    entries.sort(
        key=lambda e: (
            -int(e.get("cited_by_count") or 0),
            str(e.get("created_at") or ""),
            str(e.get("id") or ""),
        )
    )
    return {
        "type": "epistemic_feed",
        "title": "Epistemic Reasoning Feed",
        "entries": entries[:HUB_LENS_DEFAULT_MAX_FEED],
    }


def _node_export_priority(
    node: Mapping[str, Any],
    gap_ids: set[str],
) -> tuple[int, int, int, int, int, str]:
    nid = str(node.get("node_id") or "")
    st = normalize_state(node.get("state"))
    state_rank = {
        "stuck": 0,
        "backtracked": 1,
        "testing": 2,
        "blocked": 3,
        "ready": 4,
        "solved": 5,
    }.get(st, 4)
    meta = node.get("meta") if isinstance(node.get("meta"), Mapping) else {}
    is_gap = 0 if nid in gap_ids else 1
    is_goal = 0 if meta.get("is_goal") else 1
    depth = -max(0, int(node.get("depth") or 0))
    mark_rank = -epistemic_rank(node.get("epistemic_mark"))
    return (is_gap, is_goal, state_rank, depth, mark_rank, nid)


def _export_tree_node(node: Mapping[str, Any]) -> dict[str, Any]:
    nid = _sanitize_hub_text(node.get("node_id"), max_chars=_SAFE_NODE_ID_MAX_CHARS)
    att = node.get("attempts") if isinstance(node.get("attempts"), Mapping) else {}
    out: dict[str, Any] = {
        "node_id": nid,
        "title": _sanitize_hub_text(node.get("title") or nid, max_chars=120),
        "state": normalize_state(node.get("state")),
        "epistemic_mark": normalize_epistemic_mark(node.get("epistemic_mark")),
        "depth": max(0, int(node.get("depth") or 0)),
        "race_count": max(0, int(att.get("active_races") or 0)),
    }
    err_sig = _sanitize_hub_text(node.get("error_signature") or "", max_chars=160)
    if err_sig:
        out["error_signature"] = err_sig
    meta = node.get("meta") if isinstance(node.get("meta"), Mapping) else {}
    rel_file = _safe_rel_path(meta.get("file"))
    if rel_file:
        out["file"] = rel_file
    href = _extract_safe_node_href(node)
    if href:
        out["href"] = href
    return out


def _export_gap_item(gap: Mapping[str, Any], node_hrefs: Mapping[str, str]) -> dict[str, Any]:
    nid = _sanitize_hub_text(gap.get("node_id"), max_chars=_SAFE_NODE_ID_MAX_CHARS)
    item: dict[str, Any] = {
        "node_id": nid,
        "lens_id": _sanitize_hub_text(gap.get("lens_id"), max_chars=64),
        "title": _sanitize_hub_text(gap.get("title") or nid, max_chars=140),
        "epistemic_mark": "claim",
        "attempt_count": max(0, int(gap.get("failed_attempts") or gap.get("total_attempts") or 0)),
        "distinct_models": max(0, int(gap.get("distinct_models") or 0)),
    }
    err_sig = _sanitize_hub_text(gap.get("error_signature") or "", max_chars=200)
    if err_sig:
        item["error_signature"] = err_sig
    href = _sanitize_hub_url(node_hrefs.get(str(gap.get("node_id") or ""), ""))
    if href:
        item["href"] = href
    return item


def _truncate_hub_string_fields(blocks: list[dict[str, Any]], max_chars: int) -> None:
    """Shorten verbose text fields inside detail blocks without touching metadata invariants."""
    for block in blocks:
        btype = block.get("type")
        if btype == "solution_tree":
            for n in block.get("nodes") or ():
                if "title" in n and len(n["title"]) > max_chars:
                    n["title"] = n["title"][: max(1, max_chars - 1)].rstrip() + "\u2026"
                if "error_signature" in n:
                    if max_chars <= 32:
                        n.pop("error_signature", None)
                    elif len(n["error_signature"]) > max_chars:
                        n["error_signature"] = n["error_signature"][: max_chars - 1].rstrip() + "\u2026"
                if max_chars <= 24:
                    n.pop("file", None)
        elif btype == "epistemic_feed":
            for e in block.get("entries") or ():
                if "summary" in e:
                    if max_chars <= 32:
                        e.pop("summary", None)
                    elif len(e["summary"]) > max_chars:
                        e["summary"] = e["summary"][: max_chars - 1].rstrip() + "\u2026"
                if "title" in e and len(e["title"]) > max_chars:
                    e["title"] = e["title"][: max(1, max_chars - 1)].rstrip() + "\u2026"
        elif btype == "gap_ledger":
            for g in block.get("gaps") or ():
                if "error_signature" in g:
                    if max_chars <= 32:
                        g.pop("error_signature", None)
                    elif len(g["error_signature"]) > max_chars:
                        g["error_signature"] = g["error_signature"][: max_chars - 1].rstrip() + "\u2026"


def _subsample_trajectory_points(points: list[dict[str, Any]], target_len: int) -> list[dict[str, Any]]:
    if len(points) <= target_len or target_len <= 0:
        return points
    if target_len == 1:
        return [points[-1]]
    if target_len == 2:
        return [points[0], points[-1]]
    step = (len(points) - 1) / (target_len - 1)
    idxs = sorted({min(len(points) - 1, int(round(i * step))) for i in range(target_len)})
    return [points[i] for i in idxs]


def _enforce_hub_lens_size_budget(
    payload: dict[str, Any],
    *,
    max_bytes: int,
    dropped: dict[str, int],
) -> None:
    """Gracefully truncate lowest-priority non-gap details until UTF-8 JSON <= ``max_bytes``."""
    if _json_byte_size(payload) <= max_bytes:
        return

    payload["truncated"] = True
    payload["truncation"] = dropped
    blocks: list[dict[str, Any]] = payload["blocks"]

    def _find_block(btype: str) -> dict[str, Any] | None:
        for b in blocks:
            if b.get("type") == btype:
                return b
        return None

    # Stage 1: shrink solution_tree edges while keeping nodes
    tree = _find_block("solution_tree")
    while tree is not None and _json_byte_size(payload) > max_bytes and tree.get("edges"):
        edges = tree["edges"]
        keep = max(0, len(edges) // 2)
        dropped["edges_dropped"] += len(edges) - keep
        tree["edges"] = edges[:keep]

    # Stage 2: shrink solution_tree nodes (already sorted highest-priority first: gaps, goals, stuck...)
    while tree is not None and _json_byte_size(payload) > max_bytes and tree.get("nodes"):
        nodes = tree["nodes"]
        keep = 0 if len(nodes) <= 2 else max(1, len(nodes) // 2)
        dropped["nodes_dropped"] += len(nodes) - keep
        tree["nodes"] = nodes[:keep]
        kept_ids = {str(n.get("node_id") or "") for n in tree["nodes"]}
        if tree.get("edges"):
            before_e = len(tree["edges"])
            tree["edges"] = [
                e for e in tree["edges"] if e.get("from") in kept_ids and e.get("to") in kept_ids
            ]
            dropped["edges_dropped"] += before_e - len(tree["edges"])

    # Stage 3: shrink epistemic_feed entries & shorten verbose text
    feed = _find_block("epistemic_feed")
    while feed is not None and _json_byte_size(payload) > max_bytes and feed.get("entries"):
        entries = feed["entries"]
        keep = 0 if len(entries) <= 2 else max(1, len(entries) // 2)
        dropped["entries_dropped"] += len(entries) - keep
        feed["entries"] = entries[:keep]

    # Stage 4: subsample trajectory_plot points
    traj = _find_block("trajectory_plot")
    while traj is not None and _json_byte_size(payload) > max_bytes and len(traj.get("points") or ()) > 2:
        pts = traj["points"]
        keep = max(2, len(pts) // 2)
        dropped["points_dropped"] += len(pts) - keep
        traj["points"] = _subsample_trajectory_points(pts, keep)

    # Stage 5: tighten string lengths
    for cap in (80, 48, 24):
        if _json_byte_size(payload) <= max_bytes:
            return
        _truncate_hub_string_fields(blocks, cap)

    # Stage 6: trim gap_ledger detail rows if gaps alone exceed max_bytes (top-level gap_count stays exact)
    gap_blk = _find_block("gap_ledger")
    while gap_blk is not None and _json_byte_size(payload) > max_bytes and gap_blk.get("gaps"):
        gaps = gap_blk["gaps"]
        keep = 0 if len(gaps) <= 1 else max(1, len(gaps) // 2)
        dropped["gaps_dropped"] += len(gaps) - keep
        gap_blk["gaps"] = gaps[:keep]

    # Stage 7: trim non-essential detail blocks down to minimal kpi_strip + metadata
    for drop_type in ("key_value_table", "solution_tree", "epistemic_feed", "trajectory_plot", "depth_histogram", "frontier_sparkline", "gap_ledger"):
        if _json_byte_size(payload) <= max_bytes:
            return
        blocks[:] = [b for b in blocks if b.get("type") != drop_type]

    if _json_byte_size(payload) > max_bytes:
        raise FrontierError(
            f"Unable to fit hub-lens snapshot within max_bytes={max_bytes} "
            f"(minimum size is {_json_byte_size(payload)} bytes)"
        )


def validate_hub_lens_snapshot(
    payload: Mapping[str, Any],
    *,
    max_bytes: int = HUB_LENS_MAX_BYTES,
) -> list[str]:
    """Validate a ``cns.hub.lens.v1`` snapshot against schema, enum, privacy, URL, and size rules."""
    errors: list[str] = []
    if not isinstance(payload, Mapping):
        return ["Snapshot must be a JSON object"]

    if payload.get("schema_version") != HUB_LENS_SCHEMA_VERSION:
        errors.append(f"schema_version must be {HUB_LENS_SCHEMA_VERSION!r}")

    lens_id = str(payload.get("lens_id") or "")
    if not lens_id or ".." in lens_id or not _LENS_ID_RE.fullmatch(lens_id):
        errors.append(f"Invalid lens_id: {lens_id!r}")

    lens_kind = payload.get("lens_kind")
    if lens_kind not in HUB_LENS_KINDS:
        errors.append(f"Invalid lens_kind: {lens_kind!r}")

    frontier_mode = payload.get("frontier_mode")
    if frontier_mode not in HUB_LENS_FRONTIER_MODES:
        errors.append(f"Invalid frontier_mode: {frontier_mode!r}")

    if payload.get("headline_metric") not in HUB_LENS_HEADLINE_METRICS:
        errors.append(f"Invalid headline_metric: {payload.get('headline_metric')!r}")

    for req_str in ("headline_label", "headline_value", "generated_at"):
        if not isinstance(payload.get(req_str), str):
            errors.append(f"{req_str} must be a string")

    if not isinstance(payload.get("truncated"), bool):
        errors.append("truncated must be a boolean")

    if not isinstance(payload.get("gap_count"), int) or isinstance(payload.get("gap_count"), bool) or payload["gap_count"] < 0:
        errors.append("gap_count must be a non-negative integer")

    if not isinstance(payload.get("sparkline"), list):
        errors.append("sparkline must be a list")
    else:
        for i, v in enumerate(payload["sparkline"]):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                errors.append(f"sparkline[{i}] must be numeric")

    ep_counts = payload.get("epistemic_counts")
    if not isinstance(ep_counts, Mapping):
        errors.append("epistemic_counts must be an object")
    else:
        for mk in EPISTEMIC_MARKS:
            mv = ep_counts.get(mk)
            if isinstance(mv, bool) or not isinstance(mv, int) or mv < 0:
                errors.append(f"epistemic_counts.{mk} must be a non-negative integer")

    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        errors.append("blocks must be a list")
    else:
        for idx, block in enumerate(blocks):
            if not isinstance(block, Mapping):
                errors.append(f"blocks[{idx}] must be an object")
                continue
            btype = block.get("type")
            if btype not in HUB_LENS_BLOCK_TYPES:
                errors.append(f"blocks[{idx}].type {btype!r} not in allowed primitives")
                continue
            if btype == "solution_tree":
                for j, node in enumerate(block.get("nodes") or ()):
                    if node.get("state") not in FRONTIER_STATES:
                        errors.append(f"blocks[{idx}].nodes[{j}].state invalid: {node.get('state')!r}")
                    if node.get("epistemic_mark") not in EPISTEMIC_MARKS:
                        errors.append(
                            f"blocks[{idx}].nodes[{j}].epistemic_mark invalid: {node.get('epistemic_mark')!r}"
                        )
            elif btype == "trajectory_plot":
                for j, pt in enumerate(block.get("points") or ()):
                    if pt.get("status") not in HUB_LENS_TRAJECTORY_STATUSES:
                        errors.append(f"blocks[{idx}].points[{j}].status invalid: {pt.get('status')!r}")
                    if pt.get("epistemic_mark") not in EPISTEMIC_MARKS:
                        errors.append(
                            f"blocks[{idx}].points[{j}].epistemic_mark invalid: {pt.get('epistemic_mark')!r}"
                        )
            elif btype == "epistemic_feed":
                for j, ent in enumerate(block.get("entries") or ()):
                    if ent.get("act") not in HUB_LENS_FEED_ACTS:
                        errors.append(f"blocks[{idx}].entries[{j}].act invalid: {ent.get('act')!r}")
                    if ent.get("epistemic_mark") not in EPISTEMIC_MARKS:
                        errors.append(
                            f"blocks[{idx}].entries[{j}].epistemic_mark invalid: {ent.get('epistemic_mark')!r}"
                        )
                    if "stance" in ent and ent["stance"] not in HUB_LENS_FEED_STANCES:
                        errors.append(f"blocks[{idx}].entries[{j}].stance invalid: {ent.get('stance')!r}")
            elif btype == "gap_ledger":
                for j, gap in enumerate(block.get("gaps") or ()):
                    if gap.get("epistemic_mark") not in EPISTEMIC_MARKS:
                        errors.append(
                            f"blocks[{idx}].gaps[{j}].epistemic_mark invalid: {gap.get('epistemic_mark')!r}"
                        )

    def _walk(obj: Any, path: str) -> None:
        if isinstance(obj, Mapping):
            for k, v in obj.items():
                ks = str(k)
                if ks in _FORBIDDEN_HUB_EXPORT_KEYS:
                    errors.append(f"Forbidden key leaked at {path}.{ks}")
                if ks == "href" and isinstance(v, str) and v and _sanitize_hub_url(v) != v:
                    errors.append(f"Unsafe href URL at {path}.href: {v!r}")
                _walk(v, f"{path}.{ks}")
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                _walk(item, f"{path}[{i}]")
        elif isinstance(obj, str):
            if _BIDI_CONTROL_RE.search(obj):
                errors.append(f"Forbidden control/BiDi char at {path}")
            if _FORBIDDEN_HUB_MARKUP_RE.search(obj):
                errors.append(f"Forbidden HTML/script markup at {path}")

    _walk(payload, "$")

    raw_size = _json_byte_size(payload)
    if raw_size > max_bytes:
        errors.append(f"Snapshot size {raw_size} exceeds max_bytes={max_bytes}")
    return errors


def export_hub_lens_snapshot(
    repo_root: Path | str,
    *,
    lens_id: str | None = None,
    max_bytes: int = HUB_LENS_MAX_BYTES,
    config_path: Path | None = None,
    registry: cns_storage.StoreRegistry | None = None,
    extra_module_hooks: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export a ``public``-only, sanitized ``cns.hub.lens.v1`` snapshot for SwarmCNS Hub.

    Security guarantees:
      - Unconditionally clamps to ``ViewerContext.for_static_export()`` (zero
        ``local_private``, ``repo_private``, or custom ``mount:``/``tenant:`` data
        or counts may ever enter the snapshot).
      - Produces strictly Tier-1 Declarative JSON blocks compatible with
        ``framework/site_assets/cns-lens-widget.js``.
      - Enforces ``<= max_bytes`` (default ``512 KiB`` raw UTF-8 JSON) via
        graceful lowest-priority truncation with ``truncated: true``.
    """
    eff_max_bytes = int(max_bytes)
    if eff_max_bytes < HUB_LENS_MIN_BYTES or eff_max_bytes > HUB_LENS_MAX_BYTES:
        raise FrontierError(
            f"max_bytes must be between {HUB_LENS_MIN_BYTES} and {HUB_LENS_MAX_BYTES}, got {eff_max_bytes}"
        )

    root = _resolve_root(repo_root)
    static_viewer = cns_storage.ViewerContext.for_static_export("hub_lens_export")
    manifest_hints = _load_hub_lens_manifest_hints(root)

    requested_lens: str | None = None
    if lens_id is not None and str(lens_id).strip():
        raw_req = str(lens_id).strip()
        if raw_req.lower() == "frontier":
            requested_lens = "delivery"
        else:
            requested_lens = validate_lens_id(raw_req)

    nodes_by_lens, _dead_ends, _active_races, cfg, frontier_mode, _auto_show = _collect_all_lenses(
        root,
        viewer=static_viewer,
        config_path=config_path,
        registry=registry,
        extra_module_hooks=extra_module_hooks,
        lens_filter=requested_lens,
    )

    if requested_lens is not None:
        selected_lens = requested_lens
        if selected_lens not in nodes_by_lens and selected_lens not in BUILTIN_LENS_IDS:
            raise LensNotFoundError(f"Public lens {selected_lens!r} not found")
    else:
        hint_default = manifest_hints.get("default")
        if hint_default and (hint_default in nodes_by_lens or hint_default in BUILTIN_LENS_IDS):
            selected_lens = hint_default
        else:
            selected_lens = ""
            for cand in ("lean-proof", "experiments-search", "reasoning-dialectic"):
                if cand in nodes_by_lens:
                    selected_lens = cand
                    break
            if not selected_lens:
                custom_lenses = sorted(lid for lid in nodes_by_lens if lid != "delivery")
                selected_lens = custom_lenses[0] if custom_lenses else "delivery"

    lens_kind = _hub_lens_kind_for(selected_lens)
    if selected_lens == "delivery":
        frontier_mode = "delivery"
    elif lens_kind in ("lean-proof", "experiments-search", "reasoning-dialectic") or selected_lens in nodes_by_lens:
        if selected_lens != "delivery":
            frontier_mode = "problem_solving"

    lnodes = list(nodes_by_lens.get(selected_lens, {}).values())
    gap_ledger = promote_gap_ledger(
        lnodes,
        gap_threshold=cfg["gap_threshold"],
        gap_min_models=cfg["gap_min_models"],
    )
    counts = _state_counts(lnodes)
    ep_counts = _epistemic_counts(lnodes)
    honesty = compute_attempt_honesty(lnodes)
    raw_spark_buckets = compute_sparkline(lnodes, buckets=cfg["sparkline_buckets"])
    sparkline_vals: list[int | float] = _build_cumulative_sparkline(raw_spark_buckets)

    traj_block = _build_trajectory_block(lnodes) if lens_kind in ("experiments-search", "custom-declarative") else None
    if lens_kind == "experiments-search" and traj_block and traj_block.get("points"):
        pts = traj_block["points"]
        lower_better = bool(traj_block.get("lower_is_better", True))
        best_so_far = float(pts[0]["value"])
        best_series: list[int | float] = []
        for p in pts:
            v = float(p["value"])
            if (v < best_so_far) if lower_better else (v > best_so_far):
                best_so_far = v
            best_series.append(round(best_so_far, 4))
        sparkline_vals = _subsample_trajectory_points(
            [{"v": v} for v in best_series], cfg["sparkline_buckets"]
        )
        sparkline_vals = [d["v"] for d in sparkline_vals]  # type: ignore[index]

    default_metric, default_label = _hub_headline_defaults(lens_kind)
    headline_metric = manifest_hints.get("headline_metric") or default_metric
    headline_label = manifest_hints.get("headline_label") or default_label
    if headline_metric == "lemmas_proved":
        headline_value = f"{ep_counts['kernel']}/{counts['total']}"
    elif headline_metric == "best_metric" and traj_block and traj_block.get("points"):
        pts = traj_block["points"]
        lower_better = bool(traj_block.get("lower_is_better", True))
        best_val = min(p["value"] for p in pts) if lower_better else max(p["value"] for p in pts)
        headline_value = f"{best_val:g}"
    elif headline_metric == "acceptance_rate":
        headline_value = f"{honesty['acceptance_rate'] * 100:.1f}%"
    else:
        headline_value = f"{counts['solved']}/{counts['total']}"

    # Build sanitized blocks tailored to lens_kind using strictly Tier-1 widget primitives
    gap_ids = {str(g.get("node_id") or "") for g in gap_ledger}
    node_hrefs = {str(n.get("node_id") or ""): _extract_safe_node_href(n) for n in lnodes}
    ordered_nodes = sorted(lnodes, key=lambda n: _node_export_priority(n, gap_ids))
    dropped: dict[str, int] = {
        "nodes_dropped": 0,
        "edges_dropped": 0,
        "entries_dropped": 0,
        "points_dropped": 0,
        "gaps_dropped": 0,
    }

    capped_nodes = ordered_nodes[:HUB_LENS_DEFAULT_MAX_NODES]
    dropped["nodes_dropped"] += max(0, len(ordered_nodes) - len(capped_nodes))
    exported_nodes = [_export_tree_node(n) for n in capped_nodes]
    kept_ids = {str(n.get("node_id") or "") for n in capped_nodes}
    raw_kept_ids = {str(n.get("node_id") or "") for n in exported_nodes}
    raw_edges: list[dict[str, str]] = []
    seen_edges: set[tuple[str, str, str]] = set()
    for n in capped_nodes:
        src = _sanitize_hub_text(n.get("node_id"), max_chars=_SAFE_NODE_ID_MAX_CHARS)
        if src not in raw_kept_ids:
            continue
        for rel in n.get("relations") or ():
            raw_tgt = str(rel.get("target") or "")
            if raw_tgt not in kept_ids:
                continue
            tgt = _sanitize_hub_text(raw_tgt, max_chars=_SAFE_NODE_ID_MAX_CHARS)
            rtype = str(rel.get("type") or "depends_on")
            ekey = (src, tgt, rtype)
            if ekey in seen_edges:
                continue
            seen_edges.add(ekey)
            raw_edges.append({"from": src, "to": tgt, "rel": rtype})
    exported_edges = raw_edges[:HUB_LENS_DEFAULT_MAX_EDGES]
    dropped["edges_dropped"] += max(0, len(raw_edges) - len(exported_edges))

    exported_gaps = [_export_gap_item(g, node_hrefs) for g in gap_ledger[:HUB_LENS_DEFAULT_MAX_GAPS]]
    dropped["gaps_dropped"] += max(0, len(gap_ledger) - len(exported_gaps))

    honesty_str = f"{honesty['passed_attempts']} / {honesty['total_attempts']}"
    blocks: list[dict[str, Any]] = [
        {
            "type": "kpi_strip",
            "title": headline_label,
            "items": [
                {"label": "Solved", "value": counts["solved"], "tone": "solved"},
                {"label": "Testing / Racing", "value": counts["testing"], "tone": "testing"},
                {"label": "Stuck (Gap Ledger)", "value": len(gap_ledger), "tone": "stuck"},
                {"label": "Backtracked", "value": counts["backtracked"], "tone": "backtracked"},
                {"label": "Attempt Honesty", "value": honesty_str, "tone": "neutral"},
            ],
        },
        {
            "type": "frontier_sparkline",
            "title": "Frontier Trajectory",
            "tracks": [
                {
                    "label": selected_lens,
                    "headline": f"{headline_value} {headline_label}",
                    "points": sparkline_vals,
                    "epistemic_mark": fold_strongest_epistemic_mark(
                        n.get("epistemic_mark") for n in lnodes if n.get("state") == "solved"
                    ),
                }
            ],
        },
    ]

    if lens_kind in ("lean-proof", "frontier") or (lens_kind == "custom-declarative" and lnodes):
        blocks.append(
            {
                "type": "depth_histogram",
                "title": "Import-Depth Scrubber" if lens_kind == "lean-proof" else "Dependency Depth Distribution",
                "bins": _build_depth_histogram_bins(lnodes),
            }
        )

    if lens_kind in ("experiments-search", "custom-declarative") and traj_block is not None:
        blocks.append(traj_block)

    blocks.append(
        {
            "type": "solution_tree",
            "title": "Proof-Search & Dependency Tree" if lens_kind == "lean-proof" else "Solution Dependency Tree",
            "nodes": exported_nodes,
            "edges": exported_edges,
        }
    )

    if lens_kind in ("reasoning-dialectic", "custom-declarative"):
        feed_block = _build_epistemic_feed_block(lnodes)
        if feed_block is not None:
            if len(lnodes) > HUB_LENS_DEFAULT_MAX_FEED:
                dropped["entries_dropped"] += len(lnodes) - HUB_LENS_DEFAULT_MAX_FEED
            blocks.append(feed_block)

    blocks.append(
        {
            "type": "gap_ledger",
            "title": "Gap Ledger",
            "gaps": exported_gaps,
        }
    )

    blocks.append(
        {
            "type": "key_value_table",
            "title": "Snapshot Summary",
            "columns": ["Key", "Value"],
            "rows": [
                {"key": "lens_kind", "value": lens_kind},
                {"key": "frontier_mode", "value": frontier_mode},
                {"key": "headline", "value": f"{headline_value} ({headline_label})"},
                {"key": "kernel_verified", "value": str(ep_counts["kernel"])},
                {"key": "roundtrip_verified", "value": str(ep_counts["roundtrip"])},
                {"key": "cross_model_agreement", "value": str(ep_counts["agreement"])},
                {"key": "claims", "value": str(ep_counts["claim"])},
                {"key": "total_nodes", "value": str(counts["total"])},
            ],
        }
    )

    was_truncated = any(v > 0 for v in dropped.values())
    payload: dict[str, Any] = {
        "schema_version": HUB_LENS_SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "lens_id": selected_lens,
        "lens_kind": lens_kind,
        "frontier_mode": frontier_mode,
        "headline_metric": headline_metric,
        "headline_label": headline_label,
        "headline_value": _sanitize_hub_text(headline_value, max_chars=64),
        "sparkline": sparkline_vals,
        "gap_count": len(gap_ledger),
        "counts": counts,
        "epistemic_counts": ep_counts,
        "attempt_honesty": honesty,
        "truncated": was_truncated,
        "blocks": blocks,
    }
    if was_truncated:
        payload["truncation"] = dropped

    _enforce_hub_lens_size_budget(payload, max_bytes=eff_max_bytes, dropped=dropped)
    errs = validate_hub_lens_snapshot(payload, max_bytes=eff_max_bytes)
    if errs:
        raise FrontierError(f"Generated hub-lens snapshot failed validation: {'; '.join(errs)}")
    return payload


def write_hub_lens_snapshot_file(
    repo_root: Path | str,
    output_path: Path | str,
    snapshot: Mapping[str, Any],
    *,
    max_bytes: int = HUB_LENS_MAX_BYTES,
) -> tuple[Path, int]:
    """Validate and write a compact UTF-8 ``cns.hub.lens.v1`` snapshot via Storage SPI."""
    errs = validate_hub_lens_snapshot(snapshot, max_bytes=max_bytes)
    if errs:
        raise FrontierError(f"Cannot write invalid hub-lens snapshot: {'; '.join(errs)}")
    raw_bytes = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw_bytes) > max_bytes:
        raise FrontierError(f"Snapshot size {len(raw_bytes)} exceeds max_bytes={max_bytes}")

    out_path = Path(output_path).expanduser()
    if out_path.is_symlink():
        raise FrontierError(f"Refusing symlinked export output path: {out_path}")
    resolved_out = out_path.resolve()
    resolved_root = _resolve_root(repo_root).resolve()

    try:
        rel_key = resolved_out.relative_to(resolved_root).as_posix()
    except ValueError:
        rel_key = ""

    if rel_key:
        reg = cns_storage.StoreRegistry.for_repo(resolved_root)
        prov = reg.get_provider(cns_storage.DEFAULT_MOUNT)
        ref = cns_storage.ObjRef(
            backend=prov.capabilities().backend_id,
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key=rel_key,
        )
    else:
        if __package__:
            from . import cns_storage_git
        else:  # pragma: no cover
            import cns_storage_git  # type: ignore[no-redef]
        if resolved_out.parent.is_symlink():
            raise FrontierError(f"Refusing symlinked export output directory: {resolved_out.parent}")
        resolved_out.parent.mkdir(parents=True, exist_ok=True)
        prov = cns_storage_git.GitPlainStore(resolved_out.parent)
        ref = cns_storage.ObjRef(
            backend=prov.capabilities().backend_id,
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key=resolved_out.name,
        )

    prov.write_cas(
        ref,
        raw_bytes,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_PUBLIC,
        mode=0o644,
    )
    return out_path, len(raw_bytes)


# ---------------------------------------------------------------------------
# Epistemic AND-OR Falsification Percolation & 1,024-State Gate (#109)
# ---------------------------------------------------------------------------

_LOG = logging.getLogger(__name__)
_PERCOLATION_SCOPE_LATTICE = cns_storage.ScopeLattice()

PERCOLATION_NODE_KINDS: tuple[str, ...] = ("and_node", "or_node")
_NODE_KIND_ALIASES: dict[str, str] = {
    "and": "and_node",
    "and_node": "and_node",
    "e_and": "and_node",
    "or": "or_node",
    "or_node": "or_node",
    "e_or": "or_node",
    "race": "or_node",
}

FALSIFICATION_PERCOLATION_DECISIONS: tuple[str, ...] = (
    "halt_percolation_paused",
    "spawn_clean_room_public_probe",
    "deny_lower_epistemic_rank",
    "mark_contested_query_only",
    "quarantine_premise_oscillation",
    "enter_suspect_hold_dwell",
    "absorb_or_sibling",
    "percolate_falsified_and_notify",
)

DEFAULT_SUSPECT_HOLD_BASE_DWELL_S_FALLBACK: float = 60.0
DEFAULT_OSCILLATION_WINDOW_S_FALLBACK: float = 1800.0
DEFAULT_MAX_FLIPS_BEFORE_QUARANTINE_FALLBACK: int = 2
MAX_CLEAN_ROOM_PROBES_ENTRIES: int = 2_000
MAX_CLEAN_ROOM_PROBES_BYTES: int = 4 * 1024 * 1024
DEFAULT_PERCOLATION_CONFIG_FALLBACK: dict[str, Any] = {
    "base_dwell_seconds": DEFAULT_SUSPECT_HOLD_BASE_DWELL_S_FALLBACK,
    "oscillation_window_seconds": DEFAULT_OSCILLATION_WINDOW_S_FALLBACK,
    "max_flips_before_quarantine": DEFAULT_MAX_FLIPS_BEFORE_QUARANTINE_FALLBACK,
}
_WARNED_PERCOLATION_FALLBACK_ROOTS: set[str] = set()


def _coerce_strict_epistemic_mark(raw: Any) -> str:
    if isinstance(raw, bool):
        raise ValueError(f"Invalid epistemic rank {raw!r}; expected one of {EPISTEMIC_MARKS} or 0..3")
    if isinstance(raw, int):
        if 0 <= raw < len(EPISTEMIC_MARKS):
            return EPISTEMIC_MARKS[raw]
        raise ValueError(f"Invalid integer epistemic rank {raw!r}; expected 0..3")
    clean = str(raw or "").strip().lower()
    if clean in EPISTEMIC_RANK:
        return clean
    if clean in ("0", "1", "2", "3"):
        return EPISTEMIC_MARKS[int(clean)]
    raise ValueError(f"Invalid epistemic rank {raw!r}; expected one of {EPISTEMIC_MARKS} or 0..3")


def normalize_percolation_node_kind(node_kind: Any) -> str:
    """Normalize an AND-OR node kind into ``'and_node'`` or ``'or_node'``."""
    clean = str(node_kind or "").strip().lower()
    norm = _NODE_KIND_ALIASES.get(clean)
    if norm is None:
        raise ValueError(
            f"Invalid node_kind {node_kind!r}; expected 'and_node'/'AND' or 'or_node'/'OR'/'RACE'"
        )
    return norm


def evaluate_falsification_percolation_gate(
    refuter_rank: str | int,
    target_rank: str | int,
    node_kind: str,
    scope_flow_leq: bool,
    has_viable_or_sibling: bool,
    dwell_elapsed: bool,
    flip_fuse_tripped: bool,
    halt_active: bool,
) -> str:
    """Pure 1,024-state (4 x 4 x 2 x 2^5 -> 8 outcomes) finite gate mirroring ``FalsificationPercolationGateMatrix.lean`` (#109).

    Proves:
      1. ``reverse_scope_never_percolates``: ``scope_flow_leq=False`` (e.g. ``local_private -> public``)
         never percolates or cancels leases; spawns a Clean-Room Public Reproducer Probe instead.
      2. ``claim_or_agreement_never_cancels_lease``: ``claim`` (0) and ``agreement`` (1) refutations
         never cancel leases or percolate ``FALSIFIED``.
      3. ``viable_or_sibling_absorbs_percolation``: ``or_node`` with ``has_viable_or_sibling=True``
         halts upward percolation and retargets freed workers.
      4. ``oscillation_fuse_quarantines``: ``flip_fuse_tripped=True`` (``> 2`` flips in 30m)
         quarantines the oscillating premise instead of churning downstream trees.
    """
    r_mark = _coerce_strict_epistemic_mark(refuter_rank)
    t_mark = _coerce_strict_epistemic_mark(target_rank)
    n_kind = normalize_percolation_node_kind(node_kind)
    r_val = EPISTEMIC_RANK[r_mark]
    t_val = EPISTEMIC_RANK[t_mark]

    if bool(halt_active):
        return "halt_percolation_paused"
    if not bool(scope_flow_leq):
        return "spawn_clean_room_public_probe"
    if r_val < t_val:
        return "deny_lower_epistemic_rank"
    if r_val <= 1:
        return "mark_contested_query_only"
    if bool(flip_fuse_tripped):
        return "quarantine_premise_oscillation"
    if r_val == 2 and not bool(dwell_elapsed):
        return "enter_suspect_hold_dwell"
    if n_kind == "or_node" and bool(has_viable_or_sibling):
        return "absorb_or_sibling"
    return "percolate_falsified_and_notify"


def load_percolation_config(
    repo_root: Path | str,
    *,
    cfg: Mapping[str, Any] | None = None,
    warn_on_fallback: bool = True,
) -> dict[str, Any]:
    """Load declarative ``percolation:`` config from ``cns_repo_config.yaml``, logging ``WARNING`` on fallback."""
    root = _resolve_root(repo_root)
    eff_cfg: Mapping[str, Any] = cfg if isinstance(cfg, Mapping) else {}
    if not eff_cfg:
        cfg_file = cns_config.resolve_repo_config_file(root)
        if cfg_file is not None and cfg_file.is_file() and not cfg_file.is_symlink():
            try:
                loaded = cns_config.load_repo_config(cfg_file, repo_root=root)
                if isinstance(loaded, Mapping):
                    eff_cfg = loaded
            except Exception:  # noqa: BLE001
                eff_cfg = {}

    has_valid_repo_cfg = bool(eff_cfg)
    raw_perc = eff_cfg.get("percolation") if isinstance(eff_cfg, Mapping) else None
    used_fallback = not isinstance(raw_perc, Mapping)
    if used_fallback:
        if warn_on_fallback and not has_valid_repo_cfg:
            key = str(root)
            if key not in _WARNED_PERCOLATION_FALLBACK_ROOTS:
                _WARNED_PERCOLATION_FALLBACK_ROOTS.add(key)
                _LOG.warning(
                    "Using DEFAULT_PERCOLATION_CONFIG_FALLBACK for %s (configure 'percolation:' in cns_repo_config.yaml)",
                    root,
                )
        src: Mapping[str, Any] = DEFAULT_PERCOLATION_CONFIG_FALLBACK
    else:
        src = raw_perc  # type: ignore[assignment]

    base_dwell = max(
        0.001,
        float(src.get("base_dwell_seconds", DEFAULT_SUSPECT_HOLD_BASE_DWELL_S_FALLBACK)),
    )
    osc_win = max(
        1.0,
        float(src.get("oscillation_window_seconds", DEFAULT_OSCILLATION_WINDOW_S_FALLBACK)),
    )
    max_flips = max(
        1,
        int(src.get("max_flips_before_quarantine", DEFAULT_MAX_FLIPS_BEFORE_QUARANTINE_FALLBACK)),
    )
    return {
        "base_dwell_seconds": base_dwell,
        "oscillation_window_seconds": osc_win,
        "max_flips_before_quarantine": max_flips,
        "used_fallback": used_fallback,
    }


def compute_suspect_hold_dwell_seconds(
    flip_count: int,
    *,
    base_dwell_seconds: float = DEFAULT_SUSPECT_HOLD_BASE_DWELL_S_FALLBACK,
) -> float:
    """Compute exponential ``SUSPECT_HOLD`` dwell ``base_dwell_seconds * 2^(max(0, flips - 1))``."""
    eff_flips = max(1, int(flip_count))
    exponent = min(10, eff_flips - 1)
    return float(base_dwell_seconds) * float(2 ** exponent)


def _percolation_scope_hash(scope_id: str) -> str:
    norm = cns_storage.normalize_scope_id(scope_id)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _percolation_state_path(root: Path, scope_id: str) -> Path:
    norm = cns_storage.normalize_scope_id(scope_id)
    return (
        cns_board.board_dir(root)
        / FRONTIER_DIR_NAME
        / "scopes"
        / _percolation_scope_hash(norm)
        / "percolation_state.json"
    )


def _clean_room_probes_path(root: Path, scope_id: str) -> Path:
    norm = cns_storage.normalize_scope_id(scope_id)
    return (
        cns_board.board_dir(root)
        / FRONTIER_DIR_NAME
        / "scopes"
        / _percolation_scope_hash(norm)
        / "clean_room_probes.jsonl"
    )


def _percolation_lock_path(root: Path) -> Path:
    return cns_board.board_dir(root) / FRONTIER_DIR_NAME / "percolation.lock"


def _load_percolation_scope_doc_unlocked(root: Path, scope_id: str) -> dict[str, Any]:
    norm = cns_storage.normalize_scope_id(scope_id)
    raw = cns_board._spi_read_text(root, _percolation_state_path(root, norm))
    default: dict[str, Any] = {"version": 1, "scope_id": norm, "nodes": {}}
    if not raw:
        return default
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and isinstance(parsed.get("nodes"), dict):
            return {
                "version": 1,
                "scope_id": norm,
                "nodes": dict(parsed["nodes"]),
                "updated_at": str(parsed.get("updated_at") or ""),
            }
    except json.JSONDecodeError:
        pass
    return default


def _save_percolation_scope_doc_unlocked(root: Path, scope_id: str, doc: dict[str, Any]) -> None:
    norm = cns_storage.normalize_scope_id(scope_id)
    doc["scope_id"] = norm
    doc["updated_at"] = _utc_now_iso()
    kwargs: dict[str, Any] = {"scope_id": norm, "indent": 2}
    if norm != cns_storage.SCOPE_PUBLIC:
        kwargs["mode"] = 0o600
    cns_board._spi_write_json(root, _percolation_state_path(root, norm), doc, **kwargs)


def get_percolation_node_state(
    repo_root: Path | str,
    node_id: str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Read per-scope falsification percolation state for ``node_id`` strictly under ``PRIV-06``."""
    root = _resolve_root(repo_root)
    norm_scope = cns_storage.normalize_scope_id(scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        raise PermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance for scope {norm_scope!r}"
        )
    doc = _load_percolation_scope_doc_unlocked(root, norm_scope)
    rec = (doc.get("nodes") or {}).get(str(node_id).strip())
    if not isinstance(rec, dict):
        return {
            "node_id": str(node_id).strip(),
            "scope_id": norm_scope,
            "status": "active",
            "contested": False,
            "suspect_hold": False,
            "quarantined": False,
            "falsified": False,
            "invalidation_epoch": 0,
            "flip_count_window": 0,
        }
    return dict(rec)


def _spi_write_raw_text(root: Path, path: Path, text: str, *, scope_id: str) -> None:
    norm = cns_storage.normalize_scope_id(scope_id)
    _cs_mod, prov = cns_board._spi_provider(root)
    ref = cns_board._spi_obj_ref(_cs_mod, prov, root, path)
    mode = 0o644 if norm == cns_storage.SCOPE_PUBLIC else 0o600
    prov.write_cas(
        ref,
        text.encode("utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=norm,
        mode=mode,
    )


def _append_clean_room_probe_unlocked(
    root: Path,
    scope_id: str,
    record: Mapping[str, Any],
    *,
    max_entries: int = MAX_CLEAN_ROOM_PROBES_ENTRIES,
    max_bytes: int = MAX_CLEAN_ROOM_PROBES_BYTES,
) -> None:
    """Append a Clean-Room probe record with bounded ``.1.jsonl`` rotation via Storage SPI."""
    norm = cns_storage.normalize_scope_id(scope_id)
    target = _clean_room_probes_path(root, norm)
    if target.is_symlink() or target.parent.is_symlink():
        raise FrontierError(f"Refusing symlinked clean-room probes path: {target}")
    eff_max_entries = max(1, int(max_entries))
    eff_max_bytes = max(512, int(max_bytes))
    line = json.dumps(dict(record), ensure_ascii=False, separators=(",", ":")) + "\n"
    line_bytes = len(line.encode("utf-8"))

    raw_existing = cns_board._spi_read_text(root, target)
    if raw_existing:
        existing_bytes = len(raw_existing.encode("utf-8"))
        existing_lines = sum(1 for ln in raw_existing.splitlines() if ln.strip())
        if existing_lines >= eff_max_entries or (existing_bytes + line_bytes) > eff_max_bytes:
            backup = target.with_name("clean_room_probes.1.jsonl")
            if backup.is_symlink():
                raise FrontierError(f"Refusing symlinked clean-room probes rotation path: {backup}")
            _spi_write_raw_text(
                root,
                backup,
                raw_existing if raw_existing.endswith("\n") else (raw_existing + "\n"),
                scope_id=norm,
            )
            _spi_write_raw_text(root, target, line, scope_id=norm)
            return

    cns_board._spi_append_jsonl(root, target, dict(record), scope_id=norm)


def list_clean_room_public_probes(
    repo_root: Path | str,
    *,
    origin_scope_id: str = cns_storage.SCOPE_LOCAL_PRIVATE,
    viewer: cns_storage.ViewerContext | None = None,
    include_rotated: bool = False,
) -> list[dict[str, Any]]:
    """List Clean-Room Public Reproducer Probes queued inside ``origin_scope_id`` (invisible to ``public``)."""
    root = _resolve_root(repo_root)
    norm_scope = cns_storage.normalize_scope_id(origin_scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        return []
    active_path = _clean_room_probes_path(root, norm_scope)
    paths = [active_path.with_name("clean_room_probes.1.jsonl"), active_path] if include_rotated else [active_path]
    out: list[dict[str, Any]] = []
    for p in paths:
        raw = cns_board._spi_read_text(root, p)
        if not raw:
            continue
        for line in raw.splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError:
                continue
    return out


def affirm_or_clear_suspect_hold(
    repo_root: Path | str,
    node_id: str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    reason: str = "",
    author: str = "percolation-engine",
    now_epoch: float | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Affirm a node and clear ``suspect_hold`` / ``falsified`` / ``contested`` back to ``active`` under ``PRIV-06``.

    Preserves ``flip_timestamps`` within the active oscillation window and monotonic
    ``invalidation_epoch`` so repeated ``active -> refuted -> affirmed -> refuted``
    polarity oscillations still trip ``quarantine_premise_oscillation``.
    """
    root = _resolve_root(repo_root)
    norm_scope = cns_storage.normalize_scope_id(scope_id)
    eff_viewer = _effective_viewer(viewer)
    if not eff_viewer.can_see(norm_scope):
        raise PermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to affirm node in scope {norm_scope!r}"
        )
    clean_nid = str(node_id or "").strip()
    if not clean_nid:
        raise ValueError("node_id is required")
    perc_cfg = load_percolation_config(root, cfg=cfg)
    now_ts = float(now_epoch) if now_epoch is not None else float(time.time())
    win_s = float(perc_cfg["oscillation_window_seconds"])

    with cns_board._flock_path(_percolation_lock_path(root)):
        doc = _load_percolation_scope_doc_unlocked(root, norm_scope)
        prev = dict((doc.get("nodes") or {}).get(clean_nid) or {})
        raw_flips = [
            float(ts_val)
            for ts_val in (prev.get("flip_timestamps") or [])
            if (now_ts - float(ts_val)) <= win_s
        ]
        was_quarantined = bool(prev.get("quarantined"))
        updated: dict[str, Any] = {
            "node_id": clean_nid,
            "scope_id": norm_scope,
            "status": "premise_oscillation_quarantine" if was_quarantined else "active",
            "contested": False,
            "suspect_hold": False,
            "quarantined": was_quarantined,
            "falsified": False,
            "pause_new_spawns": was_quarantined,
            "invalidation_epoch": int(prev.get("invalidation_epoch") or 0),
            "flip_timestamps": raw_flips,
            "flip_count_window": len(raw_flips),
            "suspect_hold_until_epoch": 0.0,
            "dwell_seconds": 0.0,
            "affirmed_by": _sanitize_text(author, max_chars=80),
            "affirmed_reason": _sanitize_text(reason, max_chars=200),
            "updated_at": _utc_now_iso(),
        }
        doc.setdefault("nodes", {})[clean_nid] = updated
        _save_percolation_scope_doc_unlocked(root, norm_scope, doc)
    return dict(updated)


def percolate_epistemic_falsification(
    repo_root: Path | str,
    *,
    refuted_node_id: str,
    refuter_rank: str | int,
    refuter_scope_id: str = cns_storage.SCOPE_PUBLIC,
    graph_nodes: Mapping[str, Mapping[str, Any]] | None = None,
    verify_receipt_sha: str = "",
    reason: str = "",
    author: str = "percolation-engine",
    now_epoch: float | None = None,
    dwell_elapsed_override: bool | None = None,
    record_flip: bool = True,
    halt_active: bool = False,
    queue_human_dec_on_clean_room: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute 4-tier ``EPISTEMIC_RANK`` AND-OR falsification percolation across ``graph_nodes``.

    ``graph_nodes`` maps ``node_id -> {scope_id, epistemic_mark, node_kind ('AND'|'OR'), children/premises: [...]}``:
      - Reverse dependency edges are derived only within allowed ``ScopeLattice.leq`` flows
        (a ``public`` node never stores back-edges from ``local_private`` consumers).
      - ``local_private -> public`` refutations trigger ``spawn_clean_room_public_probe`` inside
        ``local_private`` only, writing **0 bytes** and leaking **0 bits** to ``public``.
      - ``claim``/``agreement`` refutations mark ``CONTESTED`` in query metadata only (0 lease cancels).
      - ``roundtrip`` refutations enter ``SUSPECT_HOLD`` with exponential dwell ``60s * 2^(flips-1)``
        (pausing new spawns while keeping worktrees) and trip ``premise_oscillation_quarantine`` if
        ``> max_flips_before_quarantine`` (``> 2``) flips occur within ``30m``.
      - ``OR``/``RACE`` nodes with ``>= 1`` viable sibling absorb percolation (``absorb_or_sibling``)
        and retarget freed workers onto a viable sibling.
      - ``AND`` or exhausted ``OR`` nodes transition to ``FALSIFIED``, increment monotonic
        ``invalidation_epoch``, cancel/retarget active semantic leases, and emit ``FALSIFIED`` +
        ``<= 240B`` ``Scoped Notify`` deltas strictly in their own scope.
    """
    root = _resolve_root(repo_root)
    eff_viewer = _effective_viewer(viewer)
    norm_ref_scope = cns_storage.normalize_scope_id(refuter_scope_id)
    if not eff_viewer.can_see(norm_ref_scope):
        raise PermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance to initiate refutation from scope {norm_ref_scope!r}"
        )
    r_mark = _coerce_strict_epistemic_mark(refuter_rank)
    perc_cfg = load_percolation_config(root, cfg=cfg)
    now_ts = float(now_epoch) if now_epoch is not None else float(time.time())
    clean_root_id = str(refuted_node_id or "").strip()
    if not clean_root_id:
        raise ValueError("refuted_node_id is required")

    if __package__:
        from . import cns_cortex
    else:  # pragma: no cover
        import cns_cortex  # type: ignore[no-redef]

    nodes_spec: dict[str, dict[str, Any]] = {}
    for nid, raw_spec in (graph_nodes or {}).items():
        if not isinstance(raw_spec, Mapping):
            continue
        clean_nid = str(nid).strip()
        if not clean_nid:
            continue
        n_sc = cns_storage.normalize_scope_id(
            str(raw_spec.get("scope_id") or cns_storage.SCOPE_PUBLIC)
        )
        if not eff_viewer.can_see(n_sc):
            continue
        n_mark = _coerce_strict_epistemic_mark(raw_spec.get("epistemic_mark", "claim"))
        n_kind = normalize_percolation_node_kind(raw_spec.get("node_kind", "AND"))
        raw_deps = raw_spec.get("premises")
        if raw_deps is None:
            raw_deps = raw_spec.get("children", raw_spec.get("depends_on", ()))
        deps = [str(d).strip() for d in (raw_deps or ()) if str(d).strip()]
        nodes_spec[clean_nid] = {
            "node_id": clean_nid,
            "scope_id": n_sc,
            "epistemic_mark": n_mark,
            "node_kind": n_kind,
            "deps": deps,
            "target_key": str(raw_spec.get("target_key") or clean_nid).strip(),
        }

    if clean_root_id not in nodes_spec:
        nodes_spec[clean_root_id] = {
            "node_id": clean_root_id,
            "scope_id": norm_ref_scope,
            "epistemic_mark": "claim",
            "node_kind": "and_node",
            "deps": [],
            "target_key": clean_root_id,
        }

    # Build consumer adjacency strictly from each consumer's own scope declaration.
    consumers_of: dict[str, list[str]] = defaultdict(list)
    for cid, cspec in nodes_spec.items():
        for dep_id in cspec["deps"]:
            if cid not in consumers_of[dep_id]:
                consumers_of[dep_id].append(cid)

    events: list[dict[str, Any]] = []
    falsified_nodes: list[str] = []
    absorbed_or_nodes: list[str] = []
    contested_nodes: list[str] = []
    suspect_hold_nodes: list[str] = []
    quarantined_nodes: list[str] = []
    clean_room_probes: list[dict[str, Any]] = []
    cancelled_leases: list[dict[str, Any]] = []
    retargeted_leases: list[dict[str, Any]] = []
    scoped_notifies: list[dict[str, Any]] = []

    with cns_board._flock_path(_percolation_lock_path(root)):
        scope_docs: dict[str, dict[str, Any]] = {}
        dirty_scopes: set[str] = set()

        def _get_scope_doc(sc: str) -> dict[str, Any]:
            if sc not in scope_docs:
                scope_docs[sc] = _load_percolation_scope_doc_unlocked(root, sc)
            return scope_docs[sc]

        def _node_is_viable(nid: str, viewer_scope: str) -> bool:
            spec = nodes_spec.get(nid)
            if spec is None:
                return False
            n_sc = spec["scope_id"]
            if n_sc != viewer_scope and not _PERCOLATION_SCOPE_LATTICE.leq(n_sc, viewer_scope):
                return False
            sdoc = _get_scope_doc(n_sc)
            st = (sdoc.get("nodes") or {}).get(nid) or {}
            return not bool(st.get("falsified") or st.get("quarantined"))

        def _find_retargetable_or_sibling_for_child(
            child_id: str,
            child_scope: str,
            active_rank_mark: str,
        ) -> str | None:
            """Return a viable OR sibling ``S`` safe for ``child_scope`` workers (``ScopeLattice.leq(scope(S), child_scope)``)."""
            if halt_active or EPISTEMIC_RANK[active_rank_mark] < 2:
                return None
            for or_cid in consumers_of.get(child_id, ()):
                or_spec = nodes_spec.get(or_cid)
                if or_spec is None or or_spec["node_kind"] != "or_node":
                    continue
                or_scope = or_spec["scope_id"]
                if child_scope != or_scope and not _PERCOLATION_SCOPE_LATTICE.leq(child_scope, or_scope):
                    continue
                if EPISTEMIC_RANK[active_rank_mark] < EPISTEMIC_RANK[or_spec["epistemic_mark"]]:
                    continue
                or_doc = _get_scope_doc(or_scope)
                or_st = (or_doc.get("nodes") or {}).get(or_cid) or {}
                if bool(or_st.get("falsified") or or_st.get("quarantined")):
                    continue
                for sib in or_spec["deps"]:
                    if sib == child_id or not _node_is_viable(sib, or_scope):
                        continue
                    sib_spec = nodes_spec.get(sib)
                    if sib_spec is None:
                        continue
                    sib_scope = sib_spec["scope_id"]
                    if sib_scope == child_scope or _PERCOLATION_SCOPE_LATTICE.leq(sib_scope, child_scope):
                        return sib
            return None

        retargeted_lease_keys: set[tuple[str, str]] = set()

        def _record_retargeted_leases(items: Sequence[Mapping[str, Any]]) -> None:
            for item in items:
                if not isinstance(item, Mapping):
                    continue
                dedup_k = (str(item.get("lease_id") or ""), str(item.get("scope_id") or ""))
                if dedup_k not in retargeted_lease_keys:
                    retargeted_lease_keys.add(dedup_k)
                    retargeted_leases.append(dict(item))

        # BFS percolation queue of (source_scope, active_rank_mark, target_node_id, source_child_id)
        queue: deque[tuple[str, str, str, str | None]] = deque(
            [(norm_ref_scope, r_mark, clean_root_id, None)]
        )
        visited_transitions: set[tuple[str, str]] = set()

        while queue:
            src_scope, cur_rank_mark, target_id, failed_child_id = queue.popleft()
            visit_key = (target_id, failed_child_id or "__root__")
            if visit_key in visited_transitions:
                continue
            visited_transitions.add(visit_key)

            tspec = nodes_spec[target_id]
            t_scope = tspec["scope_id"]
            t_mark = tspec["epistemic_mark"]
            t_kind = tspec["node_kind"]
            t_key = tspec["target_key"]

            scope_leq = (src_scope == t_scope) or _PERCOLATION_SCOPE_LATTICE.leq(src_scope, t_scope)

            # IMPORTANT PRIV-06 RULE: If scope_leq is False (e.g. local_private -> public),
            # NEVER load, touch, or mutate t_scope's document!
            viable_siblings: list[str] = []
            has_viable_or = False
            dwell_elapsed = True
            flip_tripped = False

            if scope_leq:
                tdoc = _get_scope_doc(t_scope)
                tstate = dict(
                    (tdoc["nodes"].get(target_id))
                    or {
                        "node_id": target_id,
                        "scope_id": t_scope,
                        "status": "active",
                        "contested": False,
                        "suspect_hold": False,
                        "quarantined": False,
                        "falsified": False,
                        "pause_new_spawns": False,
                        "invalidation_epoch": 0,
                        "flip_timestamps": [],
                        "suspect_hold_until_epoch": 0.0,
                    }
                )
                if t_kind == "or_node" and tspec["deps"]:
                    viable_siblings = [
                        sib
                        for sib in tspec["deps"]
                        if sib != failed_child_id and _node_is_viable(sib, t_scope)
                    ]
                    has_viable_or = len(viable_siblings) > 0

                win_s = float(perc_cfg["oscillation_window_seconds"])
                raw_flips = [
                    float(ts_val)
                    for ts_val in (tstate.get("flip_timestamps") or [])
                    if (now_ts - float(ts_val)) <= win_s
                ]
                prev_suspect_hold = bool(tstate.get("suspect_hold"))
                was_already_neg = bool(
                    prev_suspect_hold or tstate.get("falsified") or tstate.get("quarantined")
                )
                if (
                    record_flip
                    and EPISTEMIC_RANK[cur_rank_mark] >= 2
                    and failed_child_id is None
                    and not was_already_neg
                ):
                    raw_flips.append(now_ts)
                flip_count = len(raw_flips)
                flip_tripped = bool(tstate.get("quarantined")) or (
                    flip_count > int(perc_cfg["max_flips_before_quarantine"])
                )

                hold_until = float(tstate.get("suspect_hold_until_epoch") or 0.0)
                if dwell_elapsed_override is not None:
                    dwell_elapsed = bool(dwell_elapsed_override)
                elif EPISTEMIC_RANK[cur_rank_mark] == 2:
                    if not prev_suspect_hold:
                        dwell_elapsed = False
                    else:
                        dwell_elapsed = now_ts >= hold_until
                else:
                    dwell_elapsed = True
            else:
                tdoc = {}
                tstate = {}
                raw_flips = []
                flip_count = 0
                prev_suspect_hold = False
                hold_until = 0.0

            decision = evaluate_falsification_percolation_gate(
                cur_rank_mark,
                t_mark,
                t_kind,
                scope_leq,
                has_viable_or,
                dwell_elapsed,
                flip_tripped,
                halt_active,
            )

            if decision == "spawn_clean_room_public_probe":
                # Record strictly inside src_scope (e.g. local_private); zero writes to t_scope!
                probe_rec: dict[str, Any] = {
                    "event": "clean_room_public_reproducer_probe",
                    "origin_scope_id": src_scope,
                    "target_public_node_id": target_id,
                    "target_scope_id": t_scope,
                    "refuter_rank": cur_rank_mark,
                    "escalation": "DEC_REQUIRED" if queue_human_dec_on_clean_room else "CLEAN_ROOM_PROBE",
                    "created_at": _utc_now_iso(),
                }
                _append_clean_room_probe_unlocked(root, src_scope, probe_rec)
                clean_room_probes.append(probe_rec)
                events.append({"node_id": target_id, "decision": decision, "scope_id": src_scope})
                continue

            if decision in ("halt_percolation_paused", "deny_lower_epistemic_rank"):
                events.append({"node_id": target_id, "decision": decision, "scope_id": t_scope})
                continue

            if decision == "mark_contested_query_only":
                tstate["contested"] = True
                tstate["contested_by_rank"] = cur_rank_mark
                tstate["updated_at"] = _utc_now_iso()
                tdoc["nodes"][target_id] = tstate
                dirty_scopes.add(t_scope)
                contested_nodes.append(target_id)
                events.append({"node_id": target_id, "decision": decision, "scope_id": t_scope})
                continue

            if decision == "quarantine_premise_oscillation":
                tstate["quarantined"] = True
                tstate["status"] = "premise_oscillation_quarantine"
                tstate["pause_new_spawns"] = True
                tstate["flip_timestamps"] = raw_flips
                tstate["flip_count_window"] = flip_count
                tstate["updated_at"] = _utc_now_iso()
                tdoc["nodes"][target_id] = tstate
                dirty_scopes.add(t_scope)
                quarantined_nodes.append(target_id)
                events.append(
                    {
                        "node_id": target_id,
                        "decision": decision,
                        "scope_id": t_scope,
                        "flip_count_window": flip_count,
                    }
                )
                continue

            if decision == "enter_suspect_hold_dwell":
                if prev_suspect_hold and hold_until > now_ts:
                    dwell_s = float(
                        tstate.get("dwell_seconds")
                        or compute_suspect_hold_dwell_seconds(
                            max(1, flip_count),
                            base_dwell_seconds=float(perc_cfg["base_dwell_seconds"]),
                        )
                    )
                    eff_hold_until = hold_until
                else:
                    dwell_s = compute_suspect_hold_dwell_seconds(
                        max(1, flip_count),
                        base_dwell_seconds=float(perc_cfg["base_dwell_seconds"]),
                    )
                    eff_hold_until = now_ts + dwell_s
                tstate["suspect_hold"] = True
                tstate["status"] = "suspect_hold"
                tstate["pause_new_spawns"] = True
                tstate["keep_worktrees"] = True
                tstate["flip_timestamps"] = raw_flips
                tstate["flip_count_window"] = max(1, flip_count)
                tstate["dwell_seconds"] = dwell_s
                tstate["suspect_hold_until_epoch"] = eff_hold_until
                tstate["updated_at"] = _utc_now_iso()
                tdoc["nodes"][target_id] = tstate
                dirty_scopes.add(t_scope)
                suspect_hold_nodes.append(target_id)
                events.append(
                    {
                        "node_id": target_id,
                        "decision": decision,
                        "scope_id": t_scope,
                        "dwell_seconds": dwell_s,
                    }
                )
                continue

            if decision == "absorb_or_sibling":
                failed_spec = (nodes_spec.get(failed_child_id) or {}) if failed_child_id else {}
                failed_scope = str(failed_spec.get("scope_id") or t_scope)
                safe_retarget_sib: str | None = None
                for cand_sib in viable_siblings:
                    cand_sc = str((nodes_spec.get(cand_sib) or {}).get("scope_id") or or_scope if False else (nodes_spec.get(cand_sib) or {}).get("scope_id") or t_scope)
                    if cand_sc == failed_scope or _PERCOLATION_SCOPE_LATTICE.leq(cand_sc, failed_scope):
                        safe_retarget_sib = cand_sib
                        break
                retarget_to = safe_retarget_sib or viable_siblings[0]
                tstate["absorbed_failures"] = list(
                    dict.fromkeys([*(tstate.get("absorbed_failures") or []), *( [failed_child_id] if failed_child_id else [] )])
                )
                tstate["active_or_sibling"] = retarget_to
                tstate["updated_at"] = _utc_now_iso()
                tdoc["nodes"][target_id] = tstate
                dirty_scopes.add(t_scope)
                absorbed_or_nodes.append(target_id)
                if failed_child_id and safe_retarget_sib is not None:
                    retarget_spec = nodes_spec.get(safe_retarget_sib) or {}
                    rt_res = cns_cortex.retarget_or_cancel_leases_for_percolation(
                        root,
                        target_key=str(failed_spec.get("target_key") or failed_child_id),
                        scope_id=failed_scope,
                        retarget_to_key=str(retarget_spec.get("target_key") or safe_retarget_sib),
                        invalidation_epoch=int(tstate.get("invalidation_epoch") or 0) + 1,
                        viewer=eff_viewer,
                    )
                    _record_retargeted_leases(rt_res.get("affected_leases") or [])
                events.append(
                    {
                        "node_id": target_id,
                        "decision": decision,
                        "scope_id": t_scope,
                        "retargeted_to": retarget_to,
                    }
                )
                # OR-absorption halts upward percolation past target_id!
                continue

            # decision == "percolate_falsified_and_notify"
            new_inv_epoch = int(tstate.get("invalidation_epoch") or 0) + 1
            tstate["falsified"] = True
            tstate["suspect_hold"] = False
            tstate["status"] = "falsified"
            tstate["falsified_by_rank"] = cur_rank_mark
            tstate["invalidation_epoch"] = new_inv_epoch
            tstate["flip_timestamps"] = raw_flips
            tstate["flip_count_window"] = flip_count
            tstate["updated_at"] = _utc_now_iso()
            tdoc["nodes"][target_id] = tstate
            dirty_scopes.add(t_scope)
            falsified_nodes.append(target_id)

            retarget_sib_id = _find_retargetable_or_sibling_for_child(
                target_id, t_scope, cur_rank_mark
            )
            if retarget_sib_id is not None:
                retarget_sib_key = str((nodes_spec.get(retarget_sib_id) or {}).get("target_key") or retarget_sib_id)
                rt_leaf_res = cns_cortex.retarget_or_cancel_leases_for_percolation(
                    root,
                    target_key=t_key,
                    scope_id=t_scope,
                    retarget_to_key=retarget_sib_key,
                    invalidation_epoch=new_inv_epoch,
                    viewer=eff_viewer,
                )
                _record_retargeted_leases(rt_leaf_res.get("affected_leases") or [])
            else:
                cancel_res = cns_cortex.retarget_or_cancel_leases_for_percolation(
                    root,
                    target_key=t_key,
                    scope_id=t_scope,
                    retarget_to_key=None,
                    invalidation_epoch=new_inv_epoch,
                    viewer=eff_viewer,
                )
                cancelled_leases.extend(cancel_res.get("affected_leases") or [])

            pub_res = cns_cortex.publish_fact(
                root,
                fact_type="FALSIFIED",
                target_key=t_key,
                payload={
                    "node_id": target_id,
                    "epistemic_mark": cur_rank_mark,
                    "rank": EPISTEMIC_RANK[cur_rank_mark],
                    "invalidation_epoch": new_inv_epoch,
                    "reason": str(reason or "falsification_percolated")[:200],
                },
                scope_id=t_scope,
                verify_receipt_sha=verify_receipt_sha if EPISTEMIC_RANK[cur_rank_mark] == 3 else "",
                author=author,
                viewer=eff_viewer,
                post_board_message=False,
            )
            if pub_res.get("scoped_notify"):
                scoped_notifies.append(dict(pub_res["scoped_notify"]))

            events.append(
                {
                    "node_id": target_id,
                    "decision": decision,
                    "scope_id": t_scope,
                    "invalidation_epoch": new_inv_epoch,
                }
            )

            for consumer_id in consumers_of.get(target_id, ()):
                queue.append((t_scope, cur_rank_mark, consumer_id, target_id))

        for sc in sorted(dirty_scopes):
            _save_percolation_scope_doc_unlocked(root, sc, scope_docs[sc])

    return {
        "ok": True,
        "refuted_node_id": clean_root_id,
        "refuter_rank": r_mark,
        "refuter_scope_id": norm_ref_scope,
        "events": events,
        "falsified_nodes": falsified_nodes,
        "absorbed_or_nodes": absorbed_or_nodes,
        "contested_nodes": contested_nodes,
        "suspect_hold_nodes": suspect_hold_nodes,
        "quarantined_nodes": quarantined_nodes,
        "clean_room_probes": clean_room_probes,
        "cancelled_leases": cancelled_leases,
        "retargeted_leases": retargeted_leases,
        "scoped_notifies": scoped_notifies,
    }
