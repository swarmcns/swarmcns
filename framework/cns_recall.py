"""O(N) Large-Graph Weighted Semantic GraphRAG & Hybrid Local Recall Engine (v1.9.0).

Pure Python 3.9+/3.10+ stdlib + PyYAML + sibling EOS modules (zero third-party
vector/HTTP dependencies, zero ``modules/*`` imports, zero ``shell=True``, zero
nested ``epic_lock``, ``board_lock``, or ``results_ledger_lock``).

Security & privacy invariants:
- Index lives strictly in gitignored ``.eos-local/recall_index.sqlite`` (``0o600``)
  guarded by a dedicated ``.eos-local/recall_index.lock`` (``fcntl.flock``).
- Pre-open symlink and containment validation on ``.eos-local/``, DB, ``-wal``,
  ``-shm``, ``-journal``, and ``results_ledger.json*`` files; opened via
  ``os.open(..., O_NOFOLLOW, 0o600)`` with ``enable_load_extension(False)``.
- Dual-table FTS5 partitioning (``fts_public``/``doc_chunks`` vs
  ``fts_private``/``doc_chunks_private``) eliminates BM25 IDF and ``snippet()``
  leakage when ``exclude_private=True``.
- Live privacy policy re-evaluation at query time enforces newly added
  ``privacy_policy.yaml`` rules and ``visibility: private`` edits immediately.
- Pre-redirection ``is_private = 0`` vertex and edge stripping removes all
  private nodes and incident edges BEFORE chunk FTS, BEFORE weighted bounded PPR,
  BEFORE ``supersedes`` live terminal-head redirection, and BEFORE 2-hop BFS
  bridges so ``A(pub) -> B(priv) -> C(pub)`` never emits ``B``, never jumps
  through ``B`` to ``C``, and never redirects a public card onto a private head.
- Optional Tier-2 local embeddings are OFF by default, configured strictly in
  ``.cns-local/recall.yaml`` (or ``.eos-local/recall.yaml`` fallback), and gated to loopback-only direct-IP connections
  with zero HTTP redirects, ``timeout <= 5.0s``, and ``<= 2 MiB`` body cap.
"""

from __future__ import annotations

from array import array
from collections import deque
from contextlib import contextmanager, nullcontext
from dataclasses import replace as _dc_replace
from datetime import datetime, timezone
import hashlib
import http.client
import json
import logging
import math
import os
from pathlib import Path
import re
import socket
import sqlite3
import stat
import sys
import time
from typing import Any, Callable, Iterator, Mapping, Sequence
import urllib.parse
from zoneinfo import ZoneInfo

import yaml

try:
    from _atomic import open_nofollow_read
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import open_nofollow_read  # type: ignore[no-redef]

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

try:
    import cns_board
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_board

try:
    import cns_decisions
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_decisions  # type: ignore[no-redef]

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config

try:
    import cns_mcp
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_mcp

try:
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_privacy

try:
    import cns_review
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_review

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security

try:
    import cns_site
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_site

try:
    import cns_storage
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage

try:
    import cns_webhooks
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_webhooks

_LOGGER = logging.getLogger(__name__)

try:
    import epic as epic_mod
except ImportError:  # pragma: no cover - package-relative fallback
    from . import epic as epic_mod

try:
    import streams as streams_mod
except ImportError:  # pragma: no cover - package-relative fallback
    from . import streams as streams_mod

try:
    import cns_worktree
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_worktree  # type: ignore[no-redef]
    except ImportError:
        cns_worktree = None  # type: ignore[assignment]


_ET_TZ = ZoneInfo("America/New_York")
SCHEMA_VERSION = 2
RECALL_SCHEMA_VERSION = SCHEMA_VERSION
CONTEXTUAL_CHUNK_HEADER_VERSION = "1"
REVIEW_STATUS_SCHEMA_MARKER = "1"
PROVENANCE_TIER_SCHEMA_MARKER = "1"
HEBBIAN_BACKFILL_MARKER = "1"
PROVENANCE_TIERS: tuple[str, ...] = (
    "verified_by_receipt",
    "human_reviewed",
    "unverified_claim",
    "draft_note",
)
PROVENANCE_TIER_MULTIPLIERS: dict[str, float] = {
    "verified_by_receipt": 1.25,
    "verified_by_receipt_reviewed": 1.30,
    "human_reviewed": 1.15,
    "unverified_claim": 1.0,
    "draft_note": 0.75,
}
_SHA256_HEX_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")
_VERIFY_RECEIPT_NAME_RE = re.compile(r"(?:^|/)verify-[^/]+\.log$", re.IGNORECASE)
_SINCE_REL_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhdw])\s*$", re.IGNORECASE)
DEFAULT_HALF_LIFE_DAYS = 45.0
DEFAULT_DECAY_FLOOR: float = 0.20
DEFAULT_HEBBIAN_HALF_LIFE_DAYS: float = 90.0
DEFAULT_HEBBIAN_GAIN: float = 0.25
DEFAULT_HEBBIAN_MAX_BOOST: float = 2.0
DEFAULT_HEBBIAN_FOLLOWUP_TTL_SECONDS: float = 900.0
MAX_HEBBIAN_EXPOSURE_ROWS: int = 256
DEFAULT_BRIDGE_MAX_HOPS = 2
DEFAULT_BRIDGE_MAX_FANOUT = 24
DEFAULT_BRIDGE_MAX_RESULTS = 12
DEFAULT_ANCHOR_TOP_K = 6
DEFAULT_RRF_K = 60
DEFAULT_GRAPH_WEIGHT = 0.35
DEFAULT_PPR_ALPHA = 0.85
DEFAULT_PPR_MAX_ITERS = 15
MAX_PATH_BUCKET_DEGREE = 16
MAX_DOC_CHUNKS = 64
CHUNK_TARGET_CHARS = 900
MAX_QUERY_TOKENS = 32
MAX_EMBED_TIMEOUT_SECONDS = 5.0
MAX_EMBED_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_EMBED_BATCH_INPUTS = 32
TARGET_EMBED_BATCH_RESPONSE_BYTES = 512 * 1024
EMBED_CHUNK_WINDOW_CHARS = 4000
EMBED_CHUNK_OVERLAP_CHARS = 256
EMBED_CHUNK_MAX_WINDOWS = 16
ESTIMATED_BYTES_PER_EMBED_FLOAT = 20
DEFAULT_ESTIMATED_EMBED_DIM = 1024
BRIEF_FOOTER_MAX_ANCHORS = 3
BRIEF_FOOTER_MAX_BRIDGES = 1
BRIEF_FOOTER_MAX_CHARS = 600
BRIEF_FOOTER_MAX_LINES = 8
BRIEF_FOOTER_HEADER = "## Related Memory (Top 3 · via cns recall)"

CARD_RELATION_FIELDS: tuple[str, ...] = (
    "supersedes",
    "supports",
    "derives_from",
    "refutes",
    "contradicts",
    "governs",
    "depends_on",
    "superseded_by",
)

# Explicit structural citation relations eligible for direct Hebbian reinforcement on verified
# card completion (`cns release --status done`). Deliberately excludes automatic `owns_paths`
# code-overlap edges and `refutes`/`contradicts` tension edges to prevent echo-chamber inflation.
VERIFIED_CITATION_RELATIONS: tuple[str, ...] = (
    "decisions",
    "spec",
    "depends_on",
    "promoted_from",
    "supports",
    "derives_from",
    "governs",
    "supersedes",
)
MAX_DIRECT_CITATION_EDGES_PER_RELEASE: int = 16

RELATION_WEIGHTS: dict[str, float] = {
    "supersedes": 1.0,
    "governs": 1.0,
    "supports": 0.85,
    "derives_from": 0.85,
    "depends_on": 0.85,
    "promoted_from": 0.85,
    "decisions": 0.85,
    "amends": 0.80,
    "spec": 0.75,
    "refutes": 0.55,
    "contradicts": 0.55,
    "owns_paths": 0.45,
}

_RECALL_RELATION_KEYS_NOT_IN_PRIVACY_REGISTRY: frozenset[str] = frozenset(
    (set(CARD_RELATION_FIELDS) | set(RELATION_WEIGHTS) | {"moved_to"})
    - {"owns_paths"}
    - set(cns_config.CARD_RELATION_METADATA_KEYS)
)
if _RECALL_RELATION_KEYS_NOT_IN_PRIVACY_REGISTRY:
    raise RuntimeError(
        "cns_recall relation keys missing from cns_config.CARD_RELATION_METADATA_KEYS "
        f"(PRIV-06 would not scan them): {sorted(_RECALL_RELATION_KEYS_NOT_IN_PRIVACY_REGISTRY)}"
    )

_DIRECTED_RELATIONS: frozenset[str] = frozenset({
    "supersedes",
    "governs",
    "supports",
    "derives_from",
    "depends_on",
    "promoted_from",
    "decisions",
    "amends",
    "spec",
    "refutes",
})
_SYMMETRIC_RELATIONS: frozenset[str] = frozenset({
    "owns_paths",
    "contradicts",
})

_EXEMPT_ACTIVE_CARD_STATUSES: frozenset[str] = frozenset({"todo", "in_progress", "blocked"})
_SHIPPED_STATUSES: frozenset[str] = frozenset({"done", "complete", "shipped", "adopted", "moved"})
_WAITING_STATUSES: frozenset[str] = frozenset({"blocked", "deferred", "waiting", "hold"})
_REJECTED_STATUSES: frozenset[str] = frozenset({"dropped", "rejected", "superseded", "failed", "deprecated", "withdrawn"})
_GROUP_KEYS: tuple[str, ...] = (
    "shipped",
    "active",
    "waiting",
    "standing_decisions",
    "rejected_negative_memory",
)
_GROUP_LABELS: dict[str, str] = {
    "shipped": "Shipped",
    "active": "Active",
    "waiting": "Waiting",
    "standing_decisions": "Standing Decisions",
    "rejected_negative_memory": "Rejected / Negative Memory",
}

_FORBIDDEN_EOS_LOCAL_SUBDIRS: frozenset[str] = frozenset({
    "attempts",
    "bakeoffs",
    "reclaim-diffs",
    "otlp",
})

_SIDECAR_SUFFIXES: tuple[str, ...] = ("", "-wal", "-shm", "-journal")

RECALL_VISIBILITY_DECISIONS: tuple[str, ...] = (
    "allow_public",
    "allow_private_local",
    "deny_static_export",
    "deny_private_doc",
    "deny_private_bridge_hop",
)

RECALL_EMBEDDING_SSRF_DECISIONS: tuple[str, ...] = (
    "allow_loopback_embed",
    "deny_invalid_scheme",
    "deny_embedded_credentials",
    "deny_non_loopback_host",
    "deny_redirects_enabled",
    "deny_private_doc_non_loopback",
)

HEBBIAN_REINFORCEMENT_DECISIONS: tuple[str, ...] = (
    "deny_static_export",
    "deny_disabled",
    "deny_readonly_db",
    "deny_private_under_public_query",
    "write_private_table",
    "write_public_table",
)

HEBBIAN_SIGNAL_KINDS: tuple[str, ...] = (
    "anchor_coactivation",
    "neighbor_exposure",
    "followup_open",
    "verified_citation",
)

HEBBIAN_SIGNAL_DECISIONS: tuple[str, ...] = (
    "deny_internal_caller",
    "deny_unconfirmed_neighbor",
    "deny_outside_recall_window",
    "deny_private_under_public_context",
    "reinforce_private",
    "reinforce_public",
)


class RecallError(RuntimeError):
    """Base error for EOS Recall operations."""


class RecallSecurityError(ValueError, RecallError):
    """Raised when symlink, path-escape, or SSRF policy validation fails."""


def parse_scopes_arg(scopes: Sequence[str] | str | None) -> tuple[str, ...] | None:
    """Parse a comma-separated string or sequence of ScopeId tokens; ``None`` means no restriction."""
    if scopes is None:
        return None
    if isinstance(scopes, str):
        stripped = scopes.strip()
        if not stripped:
            return None
        parts = [tok.strip() for tok in stripped.split(",") if tok.strip()]
        return tuple(dict.fromkeys(cns_storage.validate_scope_id(p) for p in parts))
    out: list[str] = []
    for item in scopes:
        for tok in str(item).split(","):
            clean = tok.strip()
            if clean:
                out.append(cns_storage.validate_scope_id(clean))
    return tuple(dict.fromkeys(out))


def resolve_viewer_context(
    *,
    viewer: cns_storage.ViewerContext | None = None,
    exclude_private: bool | None = None,
    is_static_export: bool = False,
    multi_user: bool = False,
    requested_scopes: Sequence[str] | str | None = None,
    viewer_id: str = "local",
    default_exclude_private: bool = True,
) -> cns_storage.ViewerContext:
    """Resolve effective :class:`ViewerContext` strictly by intersection; never widens clearance.

    Rules:
      - ``is_static_export=True`` ALWAYS clamps via intersection with ``{'public'}``.
      - ``exclude_private=True`` maps deterministically to ``{'public'}``.
      - ``exclude_private=False`` with ``viewer=None`` maps to ``{'public', 'repo_private', 'local_private'}``.
      - Explicit ``requested_scopes`` ALWAYS intersects with caller clearance (never widens).
    """
    if viewer is None:
        eff_excl = bool(default_exclude_private) if exclude_private is None else bool(exclude_private)
        eff = cns_storage.ViewerContext.from_exclude_private(
            eff_excl,
            is_static_export=bool(is_static_export),
            multi_user=bool(multi_user),
            viewer_id=viewer_id,
        )
    else:
        eff = viewer
        if exclude_private is True:
            eff = eff.restrict(
                frozenset({cns_storage.SCOPE_PUBLIC}),
                is_static_export=bool(is_static_export),
                multi_user=bool(multi_user),
            )
        elif is_static_export or multi_user:
            eff = eff.restrict(
                is_static_export=bool(is_static_export),
                multi_user=bool(multi_user),
            )
    parsed_req = parse_scopes_arg(requested_scopes)
    if (
        viewer is None
        and not is_static_export
        and not multi_user
        and not (exclude_private is True or (exclude_private is None and default_exclude_private))
        and parsed_req is not None
    ):
        # Solo local CLI: permit explicit operator-requested isolated scopes
        # (mount:/tenant:/stream:) in the local base ceiling before intersecting.
        isolated_req = frozenset(
            s for s in parsed_req if s.startswith(("mount:", "tenant:", "stream:"))
        )
        if isolated_req:
            eff = cns_storage.ViewerContext.create(
                eff.viewer_id,
                visible=eff.visible | isolated_req,
                is_static_export=eff.is_static_export,
                multi_user=eff.multi_user,
            )
    if parsed_req is not None:
        eff = eff.intersect_scopes(parsed_req)
    return eff


def _is_valid_isolated_scope(val: Any) -> bool:
    """Return True iff ``val`` is a syntactically valid isolated scope (``mount:*``, ``tenant:*``, ``stream:*``)."""
    text = str(val or "").strip().lower()
    return text.startswith(("mount:", "tenant:", "stream:")) and cns_storage.is_valid_scope_id(text)


_MD_POLICY_FM_TOKENS: tuple[str, ...] = (
    "tags",
    "stream",
    "department",
    "visibility",
    "scope_id",
    "source_visibility",
    "private",
    "category",
    "categories",
)


def _frontmatter_text_triggers_policy(
    raw_text: str,
    repo_root: Path,
    *,
    policy: Mapping[str, Any] | None = None,
) -> bool:
    """Return True when YAML frontmatter in ``raw_text`` triggers a ``local_private`` privacy policy."""
    if not raw_text.lstrip("\ufeff").startswith("---"):
        return False
    fm_text, _b, _n = epic_mod.split_front_matter(raw_text[:65536])
    if not fm_text:
        return False
    fm_low = fm_text.lower()
    if not any(tok in fm_low for tok in _MD_POLICY_FM_TOKENS):
        return False
    loaded_md = cns_config.yaml_safe_load(fm_text)
    if not isinstance(loaded_md, dict):
        return False
    raw_tags = loaded_md.get("tags")
    if isinstance(raw_tags, list):
        md_tags = [str(t) for t in raw_tags]
    elif isinstance(raw_tags, str) and raw_tags.strip():
        md_tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    else:
        md_tags = []
    return _meta_has_local_private_policy(
        loaded_md,
        repo_root,
        tags=md_tags or None,
        stream_id=str(loaded_md.get("stream") or "") or None,
        department=str(loaded_md.get("department") or "") or None,
        policy=policy,
    )


def _meta_has_local_private_policy(
    meta: Any,
    root: Path,
    *,
    tags: Any = None,
    stream_id: Any = None,
    department: Any = None,
    policy: Mapping[str, Any] | None = None,
) -> bool:
    """Return True when frontmatter/tags/stream/department trigger a ``local_private`` privacy policy.

    Valid isolated scopes (``mount:*``, ``tenant:*``, ``stream:*``) in ``visibility`` are stripped
    before delegating to :func:`cns_privacy.card_has_local_private_policy` so isolated mounts are
    never collapsed to ``local_private``.
    """
    sanitized: dict[str, Any] | None = None
    if isinstance(meta, dict):
        sanitized = dict(meta)
        raw_vis = sanitized.get("visibility")
        if _is_valid_isolated_scope(raw_vis):
            sanitized.pop("visibility", None)
    return bool(
        cns_privacy.card_has_local_private_policy(
            sanitized,
            root,
            tags=tags,
            stream_id=stream_id,
            department=department,
            policy=policy,
        )
    )


def _derive_scope_id(
    *,
    explicit_scope: Any = None,
    visibility: Any = None,
    is_private: bool = False,
) -> str:
    """Derive canonical :data:`ScopeId`, failing closed to ``'local_private'`` for unknown values."""
    vis_is_true = visibility is True
    vis = "private" if vis_is_true else str(visibility or "").strip().lower()
    vis_scope: str | None = None
    if vis:
        if vis.startswith(("mount:", "tenant:", "stream:")):
            vis_scope = cns_storage.normalize_scope_id(vis)
        elif vis in ("repo_private", "tracked"):
            vis_scope = cns_storage.SCOPE_REPO_PRIVATE
        elif vis in ("local_private", "private"):
            vis_scope = cns_storage.SCOPE_LOCAL_PRIVATE
        elif vis == "public":
            vis_scope = cns_storage.SCOPE_PUBLIC
        else:
            vis_scope = cns_storage.SCOPE_LOCAL_PRIVATE

    raw_scope = str(explicit_scope or "").strip()
    if raw_scope:
        exp_scope = cns_storage.normalize_scope_id(raw_scope)
        if exp_scope == cns_storage.SCOPE_PUBLIC:
            if vis_scope is not None:
                clamped = _clamp_monotonic_scope(exp_scope, vis_scope)
                if clamped == cns_storage.SCOPE_PUBLIC and is_private:
                    return cns_storage.SCOPE_LOCAL_PRIVATE
                return clamped
            if is_private:
                return cns_storage.SCOPE_LOCAL_PRIVATE
            return exp_scope
        if exp_scope == cns_storage.SCOPE_REPO_PRIVATE and vis_scope is not None:
            return _clamp_monotonic_scope(exp_scope, vis_scope)
        if (
            exp_scope.startswith(("mount:", "tenant:", "stream:"))
            and vis.startswith(("mount:", "tenant:", "stream:"))
            and vis_scope != exp_scope
        ):
            return cns_storage.SCOPE_LOCAL_PRIVATE
        return exp_scope

    if vis_scope is not None:
        if vis_scope == cns_storage.SCOPE_PUBLIC and is_private:
            return cns_storage.SCOPE_LOCAL_PRIVATE
        return vis_scope
    if is_private:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    return cns_storage.SCOPE_PUBLIC


def _clamp_monotonic_scope(*candidates: Any) -> str:
    """Clamp scope candidates monotonically: local_private > isolated > repo_private > public."""
    eff = cns_storage.SCOPE_PUBLIC
    iso_prefixes = ("mount:", "tenant:", "stream:")
    for raw in candidates:
        if raw is None:
            continue
        text = str(raw).strip()
        if not text:
            continue
        sc = cns_storage.normalize_scope_id(text)
        if sc == eff:
            continue
        if eff == cns_storage.SCOPE_LOCAL_PRIVATE or sc == cns_storage.SCOPE_LOCAL_PRIVATE:
            eff = cns_storage.SCOPE_LOCAL_PRIVATE
            break
        eff_iso = eff.startswith(iso_prefixes)
        sc_iso = sc.startswith(iso_prefixes)
        if eff_iso and sc_iso:
            eff = cns_storage.SCOPE_LOCAL_PRIVATE
            break
        if sc_iso:
            eff = sc
        elif eff_iso:
            continue
        elif eff == cns_storage.SCOPE_REPO_PRIVATE or sc == cns_storage.SCOPE_REPO_PRIVATE:
            eff = cns_storage.SCOPE_REPO_PRIVATE
    return eff


def _clamp_scope_with_floor_or_none(
    scope_id: Any,
    scope_floor: Any,
    lattice: cns_storage.ScopeLattice | None = None,
) -> str | None:
    """Enforce a non-downgradable scope floor; return ``None`` on incomparable conflicts.

    Matches ``cns_recall_shards._clamp_scope_with_floor``: preserves
    ``public``/``repo_private`` -> isolated (``mount:*``/``tenant:*``/``stream:*``)
    narrowing, clamps core ``public``/``repo_private`` up to an isolated floor,
    uses ``lattice.leq`` when comparable, and returns ``None`` on incomparable
    conflicts (such as ``mount:vault`` vs ``local_private`` or ``mount:vault`` vs
    ``mount:other``) instead of cross-routing into ``local_private``.
    """
    if not cns_storage.is_valid_scope_id(scope_id):
        return None
    valid = str(scope_id)
    if scope_floor is None or str(scope_floor).strip() == "":
        return valid
    if not cns_storage.is_valid_scope_id(scope_floor):
        return None
    floor_valid = str(scope_floor)
    if floor_valid == cns_storage.SCOPE_PUBLIC:
        return valid
    core_tiers = (
        cns_storage.SCOPE_PUBLIC,
        cns_storage.SCOPE_REPO_PRIVATE,
        cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    valid_isolated = valid not in core_tiers
    floor_isolated = floor_valid not in core_tiers
    if floor_valid in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE) and valid_isolated:
        return valid
    if floor_isolated and valid in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE):
        return floor_valid
    eff_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
    if eff_lattice.leq(floor_valid, valid):
        return valid
    if eff_lattice.leq(valid, floor_valid):
        return floor_valid
    return None


_SCOPE_CONFLICT = "__cns_scope_conflict__"


def _clamp_many_scopes_or_none(
    *candidates: Any,
    lattice: cns_storage.ScopeLattice | None = None,
) -> str | None:
    """Fold non-empty scope candidates with ``_clamp_scope_with_floor_or_none``.

    Returns ``None`` when all candidates are ``None`` or blank (no constraint),
    ``_SCOPE_CONFLICT`` when any candidate is invalid or incomparable with
    another (never collapsing isolated conflicts into ``local_private``), and
    otherwise the single effective canonical :data:`ScopeId`.
    """
    eff: str | None = None
    for raw in candidates:
        if raw is None:
            continue
        text = str(raw).strip()
        if not text:
            continue
        if text == _SCOPE_CONFLICT or not cns_storage.is_valid_scope_id(text):
            return _SCOPE_CONFLICT
        if eff is None:
            eff = text
            continue
        merged = _clamp_scope_with_floor_or_none(eff, text, lattice)
        if merged is None:
            return _SCOPE_CONFLICT
        eff = merged
    return eff


def _stream_entry_scope_floor(stream_entry: Mapping[str, Any] | None) -> str | None:
    """Return the fail-closed canonical ScopeId floor for one stream config entry.

    Preserves isolated ``mount:*``/``tenant:*``/``stream:*`` visibility even when
    ``private`` is ``False``, and returns ``_SCOPE_CONFLICT`` on incomparable
    declarations (e.g. ``visibility: mount:vault`` + ``scope_id: mount:other``
    or ``private: true``) or invalid ``scope_id``.
    """
    if not isinstance(stream_entry, Mapping) or not stream_entry:
        return None
    raw_vis = stream_entry.get("_normalized_visibility")
    if raw_vis is None:
        raw_vis = stream_entry.get("visibility")
    vis_is_true = raw_vis is True
    vis_str = "private" if vis_is_true else str(raw_vis or "").strip().lower()
    is_priv = bool(
        _truthy_flag(stream_entry.get("private"))
        or _truthy_flag(stream_entry.get("is_private"))
        or _truthy_flag(stream_entry.get("local_private"))
    )
    cands: list[Any] = []
    if stream_entry.get("_visibility_invalid"):
        cands.append(cns_storage.SCOPE_LOCAL_PRIVATE)
    elif vis_str:
        if vis_str in ("private", "local_private"):
            cands.append(cns_storage.SCOPE_LOCAL_PRIVATE)
        elif vis_str in ("repo_private", "tracked"):
            cands.append(cns_storage.SCOPE_REPO_PRIVATE)
        elif vis_str == "public":
            cands.append(cns_storage.SCOPE_PUBLIC)
        elif _is_valid_isolated_scope(vis_str):
            cands.append(vis_str)
        else:
            cands.append(cns_storage.SCOPE_LOCAL_PRIVATE)
    if is_priv:
        cands.append(cns_storage.SCOPE_LOCAL_PRIVATE)
    raw_scope = stream_entry.get("scope_id")
    if raw_scope is not None:
        scope_str = str(raw_scope).strip()
        if scope_str and scope_str.lower() not in ("null", "none", "~"):
            scope_norm = scope_str.lower()
            if not cns_storage.is_valid_scope_id(scope_norm):
                return _SCOPE_CONFLICT
            cands.append(scope_norm)
    if not cands:
        return None
    return _clamp_many_scopes_or_none(*cands)


def _compile_non_public_stream_floors(
    root: Path,
    all_streams: Sequence[Mapping[str, Any]] | None,
) -> list[tuple[Path, str]]:
    """Precompute ``(resolved_stream_path, scope_floor)`` for non-public/conflicting streams."""
    if not all_streams:
        return []
    root_res = Path(os.path.realpath(str(root)))
    out: list[tuple[Path, str]] = []
    for st in all_streams:
        if not isinstance(st, Mapping):
            continue
        sf = _stream_entry_scope_floor(st)
        if sf is None or sf == cns_storage.SCOPE_PUBLIC:
            continue
        try:
            rels = cns_privacy._stream_paths(dict(st), root_res)
        except Exception:  # noqa: BLE001 — fail closed on malformed stream path entry
            out.append((root_res, _SCOPE_CONFLICT))
            continue
        for rel_p in rels:
            if not rel_p:
                continue
            out.append((Path(os.path.realpath(str(root_res / rel_p))), sf))
    return out


def _stream_floor_for_targets(
    target_path: Path,
    stream_floors: Sequence[tuple[Path, str]],
) -> str | None:
    """Fold all compiled stream floors covering ``target_path`` (returns ``_SCOPE_CONFLICT`` on conflict)."""
    if not stream_floors:
        return None
    try:
        target_res = Path(os.path.realpath(str(target_path)))
    except OSError:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    matched: list[str] = []
    for st_res, sf in stream_floors:
        if target_res == st_res or target_res.is_relative_to(st_res):
            if sf == _SCOPE_CONFLICT:
                return _SCOPE_CONFLICT
            matched.append(sf)
    if not matched:
        return None
    return _clamp_many_scopes_or_none(*matched)


def _has_non_public_stream_floor(all_streams: Sequence[Mapping[str, Any]] | None) -> bool:
    if not all_streams:
        return False
    for st in all_streams:
        sf = _stream_entry_scope_floor(st)
        if sf is not None and sf != cns_storage.SCOPE_PUBLIC:
            return True
    return False


def _load_live_streams_fail_closed(root: Path) -> tuple[list[dict[str, Any]], bool]:
    try:
        return list(cns_privacy._load_all_configured_streams(root)), True
    except Exception:  # noqa: BLE001 — fail closed on corrupt stream config
        return [], False


def _load_sidecar_scope_map_fail_closed(root: Path) -> tuple[dict[str, str], bool]:
    """Monotonically merge ``.eos-local`` and ``.cns-local`` default-mount scope sidecars.

    Returns ``(scope_map, ok)``. Returns ``({}, False)`` on any symlink,
    non-directory/non-regular file, corrupt JSON, invalid entry, or IO error
    so callers fail closed to ``local_private``.
    """
    try:
        import cns_storage_git as _cs_git  # noqa: PLC0415

        repo_res = Path(root).expanduser().resolve()
        max_bytes = int(getattr(cns_storage, "DEFAULT_MAX_ARTIFACT_BYTES", 8 * 1024 * 1024))
        merged: dict[str, str] = {}
        for dname in (".eos-local", ".cns-local"):
            d_cand = repo_res / dname
            try:
                dst = os.lstat(d_cand)
            except FileNotFoundError:
                continue
            except OSError:
                return {}, False
            if stat.S_ISLNK(dst.st_mode) or not stat.S_ISDIR(dst.st_mode):
                return {}, False
            sc_cand = d_cand / "storage_scopes_default.json"
            try:
                st = os.lstat(sc_cand)
            except FileNotFoundError:
                continue
            except OSError:
                return {}, False
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                return {}, False
            raw_bytes, _st_r = _cs_git._read_regular_nofollow(
                sc_cand,
                max_bytes=max_bytes,
                ref_uri=f"cns://git_plain/{cns_storage.DEFAULT_MOUNT}/{dname}/storage_scopes_default.json",
            )
            decoded = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(decoded, dict):
                return {}, False
            if (
                "scopes" in decoded
                and isinstance(decoded.get("scopes"), dict)
                and set(decoded.keys()) <= {"version", "scopes"}
            ):
                raw_map = dict(decoded["scopes"])
            else:
                raw_map = decoded
            for k, v in raw_map.items():
                if not isinstance(k, str) or not k.strip() or "\x00" in k:
                    return {}, False
                clean_k = k.replace("\\", "/").strip("/")
                if not clean_k or any(seg in ("", ".", "..") for seg in clean_k.split("/")):
                    return {}, False
                if not isinstance(v, str) or not v.strip():
                    return {}, False
                v_low = v.strip().lower()
                if not cns_storage.is_valid_scope_id(v_low):
                    return {}, False
                norm_v = v_low
                prev = merged.get(clean_k)
                if prev is None:
                    merged[clean_k] = norm_v
                elif prev == _SCOPE_CONFLICT:
                    continue
                else:
                    clamped = _clamp_scope_with_floor_or_none(prev, norm_v)
                    merged[clean_k] = _SCOPE_CONFLICT if clamped is None else clamped
        return merged, True
    except Exception:
        return {}, False


def _sidecar_scope_for_epic(
    ep_rel: str,
    scope_map: dict[str, str],
    *,
    ep_meta_dir_name: str | None = None,
) -> str | None:
    """Return monotonically narrowed sidecar scope matching an epic (``EPIC.md`` or root)."""
    if not scope_map:
        return None
    clean_rel = str(ep_rel or "").replace("\\", "/").strip("/")
    if not clean_rel or clean_rel == ".":
        cands = ["_cns/EPIC.md", "_eos/EPIC.md", "EPIC.md"]
        if ep_meta_dir_name:
            cands.append(f"{ep_meta_dir_name}/EPIC.md")
    else:
        cands = [
            f"{clean_rel}/_cns/EPIC.md",
            f"{clean_rel}/_eos/EPIC.md",
            f"{clean_rel}/EPIC.md",
            clean_rel,
        ]
        if ep_meta_dir_name:
            cands.append(f"{clean_rel}/{ep_meta_dir_name}/EPIC.md")
    found: list[str] = []
    seen: set[str] = set()
    for key in cands:
        norm_k = key.replace("\\", "/").lstrip("/")
        if not norm_k or norm_k in seen:
            continue
        seen.add(norm_k)
        sc = scope_map.get(norm_k)
        if sc:
            found.append(sc)
    if not found:
        return None
    return _clamp_many_scopes_or_none(*found)


def _sidecar_scope_for_rel(rel_path: str, scope_map: dict[str, str]) -> str | None:
    """Return monotonically narrowed sidecar scope matching a relative file path or its owning epic."""
    if not scope_map or not rel_path:
        return None
    clean_rel = str(rel_path).replace("\\", "/").lstrip("/")
    if not clean_rel:
        return None
    found: list[str] = []
    direct = scope_map.get(clean_rel)
    if direct:
        found.append(direct)
    parts = clean_rel.split("/")
    # Walk every enclosing directory prefix via _sidecar_scope_for_epic so
    # epic-root markdown specs (e.g. specs/EPIC_006_MNT/006_000_MNT_*.md) and
    # nested artifacts inherit epic-level sidecar narrowing monotonically
    # across _cns/EPIC.md, _eos/EPIC.md, and <ep_rel>.
    seen_anc: set[str] = set()
    for idx in range(len(parts) - 1, 0, -1):
        anc_rel = "/".join(parts[:idx])
        if not anc_rel or anc_rel in seen_anc:
            continue
        seen_anc.add(anc_rel)
        ep_meta = parts[idx] if parts[idx] in ("_cns", "_eos") else None
        ep_sc = _sidecar_scope_for_epic(anc_rel, scope_map, ep_meta_dir_name=ep_meta)
        if ep_sc == _SCOPE_CONFLICT:
            return _SCOPE_CONFLICT
        if ep_sc:
            found.append(ep_sc)
    for marker in ("_cns", "_eos"):
        if marker in parts:
            if parts.index(marker) == 0:
                ep_sc = _sidecar_scope_for_epic("", scope_map, ep_meta_dir_name=marker)
                if ep_sc == _SCOPE_CONFLICT:
                    return _SCOPE_CONFLICT
                if ep_sc:
                    found.append(ep_sc)
            break
    if not found:
        return None
    return _clamp_many_scopes_or_none(*found)


def _sidecar_scope_for_mount_key(
    repo_root_res: Path,
    mount_root_path: Path | None,
    logical_key: str,
    scope_map: Mapping[str, str],
) -> str | None:
    """Resolve a mount-relative logical key to repo-relative path and return narrowed sidecar scope."""
    if not scope_map:
        return None
    clean_key = str(logical_key or "").replace("\\", "/").lstrip("/")
    if not clean_key:
        return None
    if mount_root_path is not None:
        try:
            abs_key = Path(os.path.realpath(str(mount_root_path / clean_key)))
            rel_repo = abs_key.relative_to(repo_root_res).as_posix()
        except (OSError, ValueError):
            return None
        return _sidecar_scope_for_rel(rel_repo, scope_map) if rel_repo else None
    return _sidecar_scope_for_rel(clean_key, scope_map)


def _parse_ref_doc_mount_key(doc_id: str) -> tuple[str, str] | None:
    """Extract ``(mount_id, logical_key)`` from ``ref:cns://<backend>/<mount>/<key>``."""
    if not doc_id.startswith("ref:cns://"):
        return None
    rest = doc_id[len("ref:cns://") :]
    parts = rest.split("/", 2)
    if len(parts) < 3 or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


def _sidecar_scope_for_shard_doc(
    dd: Mapping[str, Any],
    meta_dict: Mapping[str, Any] | None,
    *,
    repo_root_res: Path,
    mount_roots: Mapping[str, Path],
    scope_map: Mapping[str, str],
) -> str | None:
    """Return monotonically narrowed sidecar scope for a shard doc row."""
    if not scope_map:
        return None
    did = str(dd.get("doc_id") or "")
    rel_path = str(dd.get("rel_path") or "").replace("\\", "/").lstrip("/")
    mount_id = str((meta_dict or {}).get("mount") or "").strip()
    logical_key = str((meta_dict or {}).get("logical_key") or "").replace("\\", "/").lstrip("/")
    if not mount_id or not logical_key:
        parsed = _parse_ref_doc_mount_key(did)
        if parsed is not None:
            if not mount_id:
                mount_id = parsed[0]
            if not logical_key:
                logical_key = parsed[1]

    found: list[str] = []
    is_non_default_mount = bool(mount_id and mount_id != cns_storage.DEFAULT_MOUNT)
    if is_non_default_mount:
        m_root = mount_roots.get(mount_id)
        if m_root is not None:
            ov_m = _sidecar_scope_for_mount_key(repo_root_res, m_root, logical_key or rel_path, scope_map)
            if ov_m is not None:
                found.append(ov_m)
        elif logical_key:
            ov_k = _sidecar_scope_for_rel(logical_key, scope_map)
            if ov_k is not None:
                found.append(ov_k)
        if rel_path and rel_path != logical_key:
            ov_r = _sidecar_scope_for_rel(rel_path, scope_map)
            if ov_r is not None:
                found.append(ov_r)
    else:
        if rel_path:
            ov_r = _sidecar_scope_for_rel(rel_path, scope_map)
            if ov_r is not None:
                found.append(ov_r)
        if logical_key and logical_key != rel_path:
            ov_k = _sidecar_scope_for_rel(logical_key, scope_map)
            if ov_k is not None:
                found.append(ov_k)
    if not found:
        return None
    return _clamp_many_scopes_or_none(*found)


def _dec_strip_md_scalar(raw: str) -> str:
    """Strip surrounding whitespace and inline Markdown emphasis/code/quote delimiters."""
    return raw.strip().strip("*_`\"'").strip()


def _parse_decision_tags_value(raw_val: str) -> list[str]:
    """Split an inline or bulleted decision ``Tags:`` value into clean tag tokens."""
    cleaned = raw_val.strip().strip("*_`\"'").strip("[]").strip()
    return [
        tok
        for tok in (t.strip().strip("*_`\"'") for t in re.split(r"[,\s]+", cleaned))
        if tok
    ]


def _dec_scalar_values(dec: Any, *keys: str) -> list[str]:
    """Extract all single-line/multiline scalar values for ``keys`` from a Decision.

    Collects every occurrence in order (never letting a later weaker duplicate line
    mask an earlier stricter one) and stops immediately on unindented prose,
    headings, or fences so body text never leaks into metadata.
    """
    wants = {k.strip().lower().replace(" ", "_") for k in keys if k and k.strip()}
    if not wants:
        return []
    raw_text = str(getattr(dec, "text", "") or "")
    if raw_text:
        vals: list[str] = []
        in_fence = False
        pending = False
        for raw in raw_text.splitlines():
            if epic_mod.is_fence(raw):
                in_fence = not in_fence
                pending = False
                continue
            if in_fence:
                continue
            fm = epic_mod.DECISION_FIELD_RE.match(raw)
            if fm:
                key_norm = fm.group("k").strip().lower().replace(" ", "_")
                if key_norm in wants:
                    val = _dec_strip_md_scalar(fm.group("v"))
                    if val:
                        vals.append(val)
                        pending = False
                    else:
                        pending = True
                    continue
                pending = False
                continue
            if pending:
                if not raw.strip() or re.match(r"^#{1,6}\s", raw):
                    pending = False
                    continue
                if raw[:1].isspace():
                    cand_raw = re.sub(r"^\s*[-*]\s+", "", raw)
                    val = _dec_strip_md_scalar(cand_raw)
                    if val:
                        vals.append(val)
                pending = False
        return vals
    vals_fb: list[str] = []
    for name in keys:
        fval = _dec_strip_md_scalar(str(dec.field_norm(name) or ""))
        if fval:
            vals_fb.append(fval)
    if vals_fb:
        return vals_fb
    full_map = getattr(dec, "full", None) or {}
    for fk, fv in full_map.items():
        if str(fk).strip().lower().replace(" ", "_") in wants:
            first_lines = [ln for ln in str(fv or "").splitlines() if ln.strip()]
            if first_lines:
                first_raw = re.sub(r"^\s*[-*]\s+", "", first_lines[0])
                val = _dec_strip_md_scalar(first_raw)
                if val:
                    vals_fb.append(val)
    return vals_fb


def _dec_scalar_value(dec: Any, *keys: str) -> str:
    """Extract the first single-line/multiline scalar value for ``keys`` from a Decision."""
    vals = _dec_scalar_values(dec, *keys)
    return vals[0] if vals else ""


def _dec_tags_list(dec: Any) -> list[str]:
    """Extract inline or bulleted ``Tags:`` values from a Decision without trailing prose."""
    raw_text = str(getattr(dec, "text", "") or "")
    tags: list[str] = []
    if raw_text:
        in_fence = False
        pending_tags = False
        saw_bullet = False
        for raw in raw_text.splitlines():
            if epic_mod.is_fence(raw):
                in_fence = not in_fence
                pending_tags = False
                saw_bullet = False
                continue
            if in_fence:
                continue
            fm = epic_mod.DECISION_FIELD_RE.match(raw)
            if fm:
                key_norm = fm.group("k").strip().lower().replace(" ", "_")
                if key_norm == "tags":
                    inline = fm.group("v").strip()
                    if inline:
                        tags.extend(_parse_decision_tags_value(inline))
                        pending_tags = False
                        saw_bullet = False
                    else:
                        pending_tags = True
                        saw_bullet = False
                else:
                    pending_tags = False
                    saw_bullet = False
                continue
            if pending_tags:
                if not raw.strip() or re.match(r"^#{1,6}\s", raw):
                    pending_tags = False
                    saw_bullet = False
                    continue
                bullet_m = re.match(r"^\s*[-*]\s+(.+)$", raw)
                if bullet_m:
                    saw_bullet = True
                    tags.extend(_parse_decision_tags_value(bullet_m.group(1)))
                    continue
                if not saw_bullet and raw[:1].isspace():
                    tags.extend(_parse_decision_tags_value(raw.strip()))
                    pending_tags = False
                    continue
                pending_tags = False
                saw_bullet = False
        return tags
    inline = str(dec.field_norm("tags") or "").strip()
    if inline:
        return _parse_decision_tags_value(inline)
    full_map = getattr(dec, "full", None) or {}
    for fk, fv in full_map.items():
        if str(fk).strip().lower().replace(" ", "_") == "tags":
            for ln in str(fv or "").splitlines():
                if not ln.strip():
                    break
                bullet_m = re.match(r"^\s*[-*]\s+(.+)$", ln)
                if bullet_m:
                    tags.extend(_parse_decision_tags_value(bullet_m.group(1)))
                    continue
                break
            break
    return tags


class _SidecarNarrowingStoreWrapper:
    """Monotonically narrow ``list_refs``/``read`` scopes against live repo sidecars."""

    def __init__(
        self,
        inner: Any,
        *,
        repo_root: Path,
        mount_root_path: Path | None,
        scope_map: Mapping[str, str],
        sidecar_ok: bool,
        scope_floor: str | None = None,
        lattice: cns_storage.ScopeLattice | None = None,
        policy: Mapping[str, Any] | None = None,
        configured_streams: Sequence[Mapping[str, Any]] | None = None,
        indexed_state: Mapping[tuple[str, str], tuple[str, str]] | None = None,
        enable_single_pass_read_cache: bool = False,
    ) -> None:
        self._inner = inner
        self._repo_root_res = Path(os.path.realpath(str(repo_root)))
        self._mount_root_res = (
            Path(os.path.realpath(str(mount_root_path))) if mount_root_path is not None else None
        )
        self._scope_map = scope_map
        self._sidecar_ok = bool(sidecar_ok)
        self._scope_floor = scope_floor
        self._lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
        self._policy: dict[str, Any] | None = dict(policy) if policy is not None else None
        self._policy_loaded = policy is not None
        self._stream_floors: list[tuple[Path, str]] | None = (
            _compile_non_public_stream_floors(self._repo_root_res, configured_streams)
            if configured_streams is not None
            else None
        )
        self._streams_loaded = configured_streams is not None
        self._streams_ok = True
        self._epic_policy_cache: dict[str, str | None] = {}
        self._cs_git_mod: Any = False
        self._indexed_state: Mapping[tuple[str, str], tuple[str, str]] | None = indexed_state
        self._enable_single_pass_read_cache = bool(enable_single_pass_read_cache)
        self._single_pass_reads: dict[tuple[str, frozenset[str]], Any] = {}
        self.mount_id = getattr(inner, "mount_id", None)
        self._mount_id = getattr(inner, "_mount_id", None)

    def _get_stream_floors(self) -> tuple[list[tuple[Path, str]], bool]:
        if not self._streams_loaded:
            streams_live, streams_ok = _load_live_streams_fail_closed(self._repo_root_res)
            self._streams_ok = streams_ok
            self._stream_floors = (
                _compile_non_public_stream_floors(self._repo_root_res, streams_live)
                if streams_ok
                else []
            )
            self._streams_loaded = True
        return (self._stream_floors if self._stream_floors is not None else []), self._streams_ok

    def _stream_floor_for_key(self, clean_k: str) -> str | None:
        if self._mount_root_res is None:
            return None
        s_floors, s_ok = self._get_stream_floors()
        if not s_ok:
            return cns_storage.SCOPE_LOCAL_PRIVATE
        if not s_floors:
            return None
        target = self._mount_root_res / clean_k if clean_k else self._mount_root_res
        return _stream_floor_for_targets(target, s_floors)

    def _get_cs_git(self) -> Any:
        if self._cs_git_mod is False:
            try:
                import cns_storage_git as _cs_git_mod  # noqa: PLC0415

                self._cs_git_mod = _cs_git_mod
            except Exception:  # noqa: BLE001
                self._cs_git_mod = None
        return self._cs_git_mod

    def _is_repo_root_local_private_key(self, clean_k: str) -> bool:
        if self._mount_root_res is None or self._mount_root_res != self._repo_root_res:
            return False
        if not clean_k:
            return False
        return _is_local_private_rel_posix(clean_k)

    def _epic_policy_scope_for_key(self, clean_k: str) -> str | None:
        if self._mount_root_res is None:
            return None
        parts = [p for p in clean_k.split("/") if p]
        if not parts:
            return None
        anc_rels = [""]
        prefix: list[str] = []
        for seg in parts[:-1]:
            if seg in ("_cns", "_eos"):
                break
            prefix.append(seg)
            anc_rels.append("/".join(prefix))
        cands: list[str] = []
        key_is_root_lp = self._is_repo_root_local_private_key(clean_k)
        for anc_rel in anc_rels:
            anc_is_lp = self._is_repo_root_local_private_key(anc_rel)
            exempt_anc_floor = anc_is_lp or key_is_root_lp
            cache_key = f"__lp_anc__:{anc_rel}" if (key_is_root_lp and not anc_is_lp) else anc_rel
            if cache_key not in self._epic_policy_cache:
                anc_dir = self._mount_root_res if not anc_rel else (self._mount_root_res / anc_rel)
                try:
                    cns_storage._check_confined_lexical_path(self._mount_root_res, anc_dir)
                    st_anc_sc = self._stream_floor_for_key(anc_rel)
                    sc_anc_side: str | None = None
                    if self._sidecar_ok and anc_rel:
                        try:
                            anc_repo_rel = anc_dir.relative_to(self._repo_root_res).as_posix()
                        except ValueError:
                            anc_repo_rel = anc_rel
                        sc_anc_side = _sidecar_scope_for_epic(anc_repo_rel, self._scope_map)
                    eff_anc_mount_floor = None if exempt_anc_floor else self._scope_floor
                    sc_val = _epic_frontmatter_and_mount_scope(
                        self._repo_root_res,
                        anc_dir,
                        ep_meta_dir_name=None,
                        registry=None,
                        policy=self._get_policy(),
                        mount_scope_floor=eff_anc_mount_floor,
                        stream_scope_floor=st_anc_sc,
                        sidecar_scope_floor=sc_anc_side,
                        lattice=self._lattice,
                    )
                    if st_anc_sc == _SCOPE_CONFLICT:
                        sc_val = _SCOPE_CONFLICT
                    elif st_anc_sc is not None:
                        sc_val = (
                            _clamp_many_scopes_or_none(sc_val, st_anc_sc, lattice=self._lattice)
                            if sc_val is not None
                            else st_anc_sc
                        )
                except Exception:  # noqa: BLE001
                    sc_val = cns_storage.SCOPE_LOCAL_PRIVATE
                self._epic_policy_cache[cache_key] = sc_val
            cached_sc = self._epic_policy_cache[cache_key]
            if cached_sc is not None:
                cands.append(cached_sc)
        if not cands:
            return None
        return _clamp_many_scopes_or_none(*cands, lattice=self._lattice)

    def _read_frontmatter_text_for_key(
        self,
        clean_k: str,
        *,
        entry_ref: cns_storage.ObjRef | None = None,
        viewer: cns_storage.ViewerContext | None = None,
    ) -> str | None:
        cs_git = self._get_cs_git()
        if self._mount_root_res is not None and cs_git is not None and hasattr(cs_git, "_read_regular_nofollow"):
            resolved_k = cns_storage._dual_read_meta_key(
                clean_k, self._mount_root_res, for_write=False
            )
            rel_candidates = [resolved_k]
            if clean_k != resolved_k:
                rel_candidates.append(clean_k)
            max_bytes = int(getattr(cns_storage, "DEFAULT_MAX_ARTIFACT_BYTES", 8 * 1024 * 1024))
            for rel_c in rel_candidates:
                cand = self._mount_root_res / rel_c
                cns_storage._check_confined_lexical_path(self._mount_root_res, cand)
                try:
                    raw_bytes, _st_r = cs_git._read_regular_nofollow(
                        cand,
                        max_bytes=max_bytes,
                        ref_uri=f"cns://git_plain/{self.mount_id or cns_storage.DEFAULT_MOUNT}/{rel_c}",
                    )
                except cns_storage.ArtifactNotFoundError:
                    continue
                return raw_bytes[:65536].decode("utf-8", errors="replace")
        if entry_ref is not None and viewer is not None:
            inner_res = self._inner.read(entry_ref, viewer=viewer)
            if isinstance(inner_res, cns_storage.Readable):
                if self._enable_single_pass_read_cache:
                    self._single_pass_reads[(entry_ref.uri, viewer.visible)] = inner_res
                try:
                    return inner_res.as_text()[:65536]
                except UnicodeDecodeError:
                    return inner_res.content[:65536].decode(inner_res.encoding or "utf-8", errors="replace")
            if isinstance(inner_res, cns_storage.Locked):
                raise cns_storage.ArtifactLockedError(
                    f"Artifact locked while inspecting frontmatter policy: {clean_k}",
                    ref=entry_ref,
                    scope_id=inner_res.scope_id,
                    reason=getattr(inner_res, "reason", ""),
                )
        return None

    def _narrow_policy_scope(
        self,
        clean_k: str,
        eff_sc: str,
        *,
        raw_text: str | None = None,
        entry_ref: cns_storage.ObjRef | None = None,
        viewer: cns_storage.ViewerContext | None = None,
        entry_content_hash: str = "",
        entry_version_token: str = "",
    ) -> str:
        # Always check epic-floor and explicit frontmatter conflicts even when
        # eff_sc is already local_private or isolated, because GitPlainStore
        # collapses incomparable (default_scope/epic, fm) pairs to local_private.
        ep_sc = self._epic_policy_scope_for_key(clean_k)
        if ep_sc is not None:
            if ep_sc == _SCOPE_CONFLICT:
                return _SCOPE_CONFLICT
            clamped_ep = _clamp_scope_with_floor_or_none(eff_sc, ep_sc, self._lattice)
            if clamped_ep is None:
                return _SCOPE_CONFLICT
            eff_sc = clamped_ep
        key_st_sc = self._stream_floor_for_key(clean_k)
        if key_st_sc is not None:
            if key_st_sc == _SCOPE_CONFLICT:
                return _SCOPE_CONFLICT
            clamped_st = _clamp_scope_with_floor_or_none(eff_sc, key_st_sc, self._lattice)
            if clamped_st is None:
                return _SCOPE_CONFLICT
            eff_sc = clamped_st
        clean_k_low = clean_k.lower()
        is_decisions = clean_k_low == "decisions.md" or clean_k_low.endswith("/decisions.md")
        is_md = is_decisions or clean_k_low.endswith((".md", ".markdown"))
        if not is_md:
            return eff_sc
        # Skip redundant inner.read() on non-POSIX mounts for unchanged, already-indexed
        # local_private/isolated entries (public/repo_private always re-check live policy).
        if (
            raw_text is None
            and self._mount_root_res is None
            and self._indexed_state is not None
            and entry_ref is not None
            and entry_content_hash
            and entry_version_token
            and eff_sc not in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE)
            and self._indexed_state.get((entry_ref.uri, eff_sc))
            == (entry_content_hash, entry_version_token)
        ):
            return eff_sc
        try:
            text_for_fm = raw_text
            if text_for_fm is None:
                text_for_fm = self._read_frontmatter_text_for_key(
                    clean_k, entry_ref=entry_ref, viewer=viewer
                )
            if text_for_fm and text_for_fm.lstrip("\ufeff").startswith("---"):
                cs_git = self._get_cs_git()
                if cs_git is not None and hasattr(cs_git, "_infer_front_matter_scope"):
                    fm_sc = cs_git._infer_front_matter_scope(
                        clean_k,
                        text_for_fm.encode("utf-8", errors="ignore"),
                    )
                    if fm_sc:
                        clamped_fm = _clamp_scope_with_floor_or_none(eff_sc, fm_sc, self._lattice)
                        if clamped_fm is None:
                            return _SCOPE_CONFLICT
                        eff_sc = clamped_fm
                if eff_sc in (
                    cns_storage.SCOPE_PUBLIC,
                    cns_storage.SCOPE_REPO_PRIVATE,
                ) and _frontmatter_text_triggers_policy(
                    text_for_fm,
                    self._repo_root_res,
                    policy=self._get_policy(),
                ):
                    eff_sc = cns_storage.SCOPE_LOCAL_PRIVATE
        except cns_storage.ArtifactLockedError as exc:
            if getattr(exc, "reason", None) == "scope_conflict":
                return _SCOPE_CONFLICT
            clamped_exc = _clamp_scope_with_floor_or_none(
                eff_sc,
                getattr(exc, "scope_id", cns_storage.SCOPE_LOCAL_PRIVATE),
                self._lattice,
            )
            eff_sc = clamped_exc if clamped_exc is not None else _SCOPE_CONFLICT
        except Exception:  # noqa: BLE001
            eff_sc = (
                cns_storage.SCOPE_LOCAL_PRIVATE
                if eff_sc in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE)
                else _SCOPE_CONFLICT
            )
        return eff_sc

    def _get_policy(self) -> dict[str, Any]:
        if not self._policy_loaded:
            self._policy = cns_privacy.load_privacy_policy(self._repo_root_res)
            self._policy_loaded = True
        return self._policy if self._policy is not None else {}

    def _narrow_scope(self, logical_key: str, raw_scope: str) -> str | None:
        if not self._sidecar_ok:
            return cns_storage.SCOPE_LOCAL_PRIVATE
        clean_k = str(logical_key or "").replace("\\", "/").lstrip("/")
        eff_floor = None if self._is_repo_root_local_private_key(clean_k) else self._scope_floor
        sc = _clamp_scope_with_floor_or_none(raw_scope, eff_floor, self._lattice)
        if sc is None:
            return None
        if self._scope_map:
            ov = _sidecar_scope_for_mount_key(
                self._repo_root_res,
                self._mount_root_res,
                logical_key,
                self._scope_map,
            )
            if ov == _SCOPE_CONFLICT:
                return None
            if ov is not None:
                sc = _clamp_scope_with_floor_or_none(sc, ov, self._lattice)
                if sc is None:
                    return None
        return sc

    def capabilities(self) -> Any:
        return self._inner.capabilities()

    def list_refs(
        self,
        prefix: str = "",
        *,
        viewer: cns_storage.ViewerContext,
        recursive: bool = True,
    ) -> list[Any]:
        if not self._sidecar_ok:
            return []
        raw_entries = self._inner.list_refs(prefix, viewer=viewer, recursive=recursive)
        out: list[Any] = []
        for entry in raw_entries:
            clean_k = str(entry.ref.logical_key or "").replace("\\", "/").lstrip("/")
            eff_sc = self._narrow_scope(entry.ref.logical_key, entry.scope_id)
            if eff_sc is None:
                continue
            eff_sc = self._narrow_policy_scope(
                clean_k,
                eff_sc,
                entry_ref=entry.ref,
                viewer=viewer,
                entry_content_hash=str(getattr(entry, "content_hash", "") or ""),
                entry_version_token=str(getattr(entry, "version_token", "") or ""),
            )
            if eff_sc == _SCOPE_CONFLICT or not viewer.can_see(eff_sc):
                if self._enable_single_pass_read_cache:
                    self._single_pass_reads.pop((entry.ref.uri, viewer.visible), None)
                continue
            out.append(entry if eff_sc == entry.scope_id else _dc_replace(entry, scope_id=eff_sc))
        return out

    def stat(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> Any:
        if not self._sidecar_ok:
            return cns_storage.Locked(
                ref=ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                reason="sidecar_scope_corrupt",
            )
        res = self._inner.stat(ref, viewer=viewer)
        if isinstance(res, (cns_storage.ArtifactEntry, cns_storage.ArtifactMeta)):
            clean_k = str(res.ref.logical_key or "").replace("\\", "/").lstrip("/")
            eff_sc = self._narrow_scope(res.ref.logical_key, res.scope_id)
            if eff_sc is None:
                return cns_storage.Locked(
                    ref=res.ref,
                    scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                    reason="sidecar_scope_narrowed",
                )
            eff_sc = self._narrow_policy_scope(clean_k, eff_sc, entry_ref=res.ref, viewer=viewer)
            if eff_sc == _SCOPE_CONFLICT:
                return cns_storage.Locked(
                    ref=res.ref,
                    scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                    reason="sidecar_scope_narrowed",
                )
            if not viewer.can_see(eff_sc):
                return cns_storage.Locked(
                    ref=res.ref,
                    scope_id=eff_sc,
                    reason="sidecar_scope_narrowed",
                )
            return res if eff_sc == res.scope_id else _dc_replace(res, scope_id=eff_sc)
        return res

    def _decision_section_effective_scope(self, section_lines: list[str], doc_sc: str) -> str:
        cands: list[str] = []
        in_fence = False
        pending_key: str | None = None
        saw_tag_bullet = False
        dec_tags: list[str] = []
        dec_streams: list[str] = []
        dec_depts: list[str] = []
        dec_vis_vals: list[str] = []

        def _apply_field(k_norm: str, val_clean: str) -> None:
            if k_norm == "scope_id":
                cands.append(val_clean)
            elif k_norm == "visibility":
                vl = val_clean.lower()
                dec_vis_vals.append(vl)
                cands.append(
                    _derive_scope_id(
                        explicit_scope=None,
                        visibility=vl,
                        is_private=False,
                    )
                )
            elif k_norm in ("private", "is_private") and val_clean.lower().startswith(("true", "yes", "1")):
                cands.append(cns_storage.SCOPE_LOCAL_PRIVATE)
            elif k_norm == "tags":
                dec_tags.extend(_parse_decision_tags_value(val_clean))
            elif k_norm == "stream":
                dec_streams.append(val_clean)
            elif k_norm == "department":
                dec_depts.append(val_clean)

        tracked_keys = ("scope_id", "visibility", "private", "is_private", "tags", "stream", "department")
        for raw in section_lines[1:]:
            if epic_mod.is_fence(raw):
                in_fence = not in_fence
                pending_key = None
                saw_tag_bullet = False
                continue
            if in_fence:
                continue
            fm = epic_mod.DECISION_FIELD_RE.match(raw)
            if fm:
                key_norm = fm.group("k").strip().lower().replace(" ", "_")
                raw_v = fm.group("v").strip()
                if key_norm in tracked_keys:
                    if key_norm == "tags":
                        if not raw_v:
                            pending_key = key_norm
                            saw_tag_bullet = False
                            continue
                        pending_key = None
                        saw_tag_bullet = False
                        _apply_field(key_norm, raw_v)
                    else:
                        val_clean = _dec_strip_md_scalar(raw_v)
                        if not val_clean:
                            pending_key = key_norm
                            saw_tag_bullet = False
                            continue
                        pending_key = None
                        saw_tag_bullet = False
                        _apply_field(key_norm, val_clean)
                else:
                    pending_key = None
                    saw_tag_bullet = False
                continue
            if pending_key is not None:
                if not raw.strip() or re.match(r"^#{1,6}\s", raw):
                    pending_key = None
                    saw_tag_bullet = False
                    continue
                if pending_key == "tags":
                    bullet_m = re.match(r"^\s*[-*]\s+(.+)$", raw)
                    if bullet_m:
                        saw_tag_bullet = True
                        dec_tags.extend(_parse_decision_tags_value(bullet_m.group(1)))
                        continue
                    if not saw_tag_bullet and raw[:1].isspace():
                        dec_tags.extend(_parse_decision_tags_value(raw.strip()))
                    pending_key = None
                    saw_tag_bullet = False
                    continue
                if raw[:1].isspace():
                    cand_raw = re.sub(r"^\s*[-*]\s+", "", raw)
                    val_clean = _dec_strip_md_scalar(cand_raw)
                    if val_clean:
                        _apply_field(pending_key, val_clean)
                pending_key = None
                saw_tag_bullet = False

        # Evaluate policy tags/streams/departments on the section's OWN intrinsic
        # scope first so explicit section scope_id: mount:vault + Tags: crm stays
        # mount:vault while unmarked policy-tagged/local-stream sections inside a
        # mount:vault file clamp to local_private and then conflict with doc_sc.
        sec_sc = _clamp_many_scopes_or_none(*cands, lattice=self._lattice) if cands else None
        if sec_sc == _SCOPE_CONFLICT:
            return _SCOPE_CONFLICT
        sec_eff: str | None = sec_sc
        if (
            sec_sc is None
            or sec_sc in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE)
        ) and (dec_tags or dec_streams or dec_depts or dec_vis_vals):
            try:
                policy = self._get_policy()
                # Evaluate every seen stream/department/visibility value monotonically so
                # duplicate weaker lines never overwrite earlier stricter ones.
                has_lp = False
                if dec_tags and cns_privacy.card_has_local_private_policy(
                    None, self._repo_root_res, tags=dec_tags, policy=policy
                ):
                    has_lp = True
                if not has_lp:
                    for st_val in dec_streams:
                        if cns_privacy.card_has_local_private_policy(
                            None, self._repo_root_res, stream_id=st_val, policy=policy
                        ):
                            has_lp = True
                            break
                if not has_lp:
                    for dp_val in dec_depts:
                        if cns_privacy.card_has_local_private_policy(
                            None, self._repo_root_res, department=dp_val, policy=policy
                        ):
                            has_lp = True
                            break
                if not has_lp:
                    for vis_val in dec_vis_vals:
                        if _is_valid_isolated_scope(vis_val):
                            continue
                        if cns_privacy.card_has_local_private_policy(
                            {"visibility": vis_val}, self._repo_root_res, policy=policy
                        ):
                            has_lp = True
                            break
                if has_lp:
                    sec_eff = cns_storage.SCOPE_LOCAL_PRIVATE
                else:
                    has_rp = bool(
                        dec_tags
                        and cns_privacy.card_matches_private_policy(
                            tags=dec_tags,
                            policy=policy,
                            repo_root=self._repo_root_res,
                        )
                    )
                    if not has_rp:
                        for st_val in dec_streams:
                            if cns_privacy.card_matches_private_policy(
                                stream_id=st_val,
                                policy=policy,
                                repo_root=self._repo_root_res,
                            ):
                                has_rp = True
                                break
                    if not has_rp:
                        for dp_val in dec_depts:
                            if cns_privacy.card_matches_private_policy(
                                department=dp_val,
                                policy=policy,
                                repo_root=self._repo_root_res,
                            ):
                                has_rp = True
                                break
                    if not has_rp:
                        for vis_val in dec_vis_vals:
                            if _is_valid_isolated_scope(vis_val):
                                continue
                            if cns_privacy.card_matches_private_policy(
                                visibility=vis_val,
                                policy=policy,
                                repo_root=self._repo_root_res,
                            ):
                                has_rp = True
                                break
                    if has_rp:
                        clamped_rp = _clamp_scope_with_floor_or_none(
                            sec_sc or cns_storage.SCOPE_PUBLIC,
                            cns_storage.SCOPE_REPO_PRIVATE,
                            self._lattice,
                        )
                        if clamped_rp is None:
                            return _SCOPE_CONFLICT
                        sec_eff = clamped_rp
            except Exception:  # noqa: BLE001 — fail closed on privacy policy errors
                return (
                    cns_storage.SCOPE_LOCAL_PRIVATE
                    if doc_sc in (
                        cns_storage.SCOPE_PUBLIC,
                        cns_storage.SCOPE_REPO_PRIVATE,
                        cns_storage.SCOPE_LOCAL_PRIVATE,
                    )
                    else _SCOPE_CONFLICT
                )
        eff_sc = _clamp_many_scopes_or_none(doc_sc, sec_eff, lattice=self._lattice)
        if eff_sc is None:
            return cns_storage.SCOPE_LOCAL_PRIVATE
        return eff_sc

    def _strip_narrower_decision_sections(self, raw_text: str, doc_sc: str) -> str:
        lines = raw_text.split("\n")
        _fm, _b, fm_lines = epic_mod.split_front_matter(raw_text)
        kept_lines: list[str] = list(lines[:fm_lines])
        cur_heading: str | None = None
        cur_lines: list[str] = []
        in_fence = False
        any_stripped = False

        def _flush_section() -> None:
            nonlocal cur_heading, cur_lines, any_stripped
            if not cur_lines:
                cur_heading = None
                return
            if cur_heading is None:
                kept_lines.extend(cur_lines)
            else:
                is_dec_heading = bool(
                    epic_mod.DECISION_HEADING_RE.match(cur_heading)
                    or re.match(r"^##\s+D-", cur_heading, re.IGNORECASE)
                )
                if not is_dec_heading:
                    kept_lines.extend(cur_lines)
                else:
                    dec_sc = self._decision_section_effective_scope(cur_lines, doc_sc)
                    if dec_sc != _SCOPE_CONFLICT and self._lattice.allows_downward_ref(doc_sc, dec_sc):
                        kept_lines.extend(cur_lines)
                    else:
                        any_stripped = True
            cur_heading = None
            cur_lines = []

        for raw in lines[fm_lines:]:
            if epic_mod.is_fence(raw):
                in_fence = not in_fence
            if not in_fence and re.match(r"^#{1,2}\s", raw):
                _flush_section()
                cur_heading = raw
                cur_lines = [raw]
                continue
            cur_lines.append(raw)
        _flush_section()
        if not any_stripped:
            return raw_text
        return "\n".join(kept_lines)

    def _narrow_decisions_content(
        self,
        clean_k: str,
        raw_text: str,
        doc_sc: str,
    ) -> tuple[str, str | None]:
        """Clamp file frontmatter scope and strip ``## D-*`` sections narrower than ``doc_sc``."""
        eff_doc_sc = doc_sc
        if raw_text.lstrip("\ufeff").startswith("---"):
            try:
                _cs_git_dec = self._get_cs_git()
                if _cs_git_dec is not None:
                    fm_sc = _cs_git_dec._infer_front_matter_scope(
                        clean_k,
                        raw_text.encode("utf-8", errors="ignore"),
                    )
                    if fm_sc:
                        clamped_fm = _clamp_scope_with_floor_or_none(eff_doc_sc, fm_sc, self._lattice)
                        if clamped_fm is None:
                            return _SCOPE_CONFLICT, None
                        eff_doc_sc = clamped_fm
                if eff_doc_sc in (
                    cns_storage.SCOPE_PUBLIC,
                    cns_storage.SCOPE_REPO_PRIVATE,
                ) and _frontmatter_text_triggers_policy(
                    raw_text,
                    self._repo_root_res,
                    policy=self._get_policy(),
                ):
                    eff_doc_sc = cns_storage.SCOPE_LOCAL_PRIVATE
            except Exception:  # noqa: BLE001
                return cns_storage.SCOPE_LOCAL_PRIVATE, None
        try:
            filtered = self._strip_narrower_decision_sections(raw_text, eff_doc_sc)
        except Exception:  # noqa: BLE001
            return cns_storage.SCOPE_LOCAL_PRIVATE, None
        return eff_doc_sc, filtered

    def read(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> Any:
        if not self._sidecar_ok:
            return cns_storage.Locked(
                ref=ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                reason="sidecar_scope_corrupt",
            )
        if self._enable_single_pass_read_cache:
            res = self._single_pass_reads.pop((ref.uri, viewer.visible), None)
            if res is None:
                res = self._inner.read(ref, viewer=viewer)
        else:
            res = self._inner.read(ref, viewer=viewer)
        if isinstance(res, cns_storage.Readable):
            eff_sc = self._narrow_scope(res.ref.logical_key, res.scope_id)
            if eff_sc is None:
                return cns_storage.Locked(
                    ref=res.ref,
                    scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                    reason="sidecar_scope_narrowed",
                )
            clean_k = str(res.ref.logical_key or "").replace("\\", "/").lstrip("/")
            clean_k_low = clean_k.lower()
            is_decisions = clean_k_low == "decisions.md" or clean_k_low.endswith("/decisions.md")
            is_md = is_decisions or clean_k_low.endswith((".md", ".markdown"))
            filtered_text: str | None = None
            raw_txt: str | None = None
            if is_decisions:
                try:
                    try:
                        raw_txt = res.as_text()
                    except UnicodeDecodeError:
                        raw_txt = res.content.decode(res.encoding or "utf-8", errors="replace")
                    eff_sc = self._narrow_policy_scope(clean_k, eff_sc, raw_text=raw_txt)
                    if eff_sc == _SCOPE_CONFLICT:
                        return cns_storage.Locked(
                            ref=res.ref,
                            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                            reason="sidecar_scope_narrowed",
                        )
                    eff_sc, filtered_text = self._narrow_decisions_content(clean_k, raw_txt, eff_sc)
                except Exception:  # noqa: BLE001
                    return cns_storage.Locked(
                        ref=res.ref,
                        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                        reason="sidecar_scope_narrowed",
                    )
                if eff_sc == _SCOPE_CONFLICT or filtered_text is None:
                    return cns_storage.Locked(
                        ref=res.ref,
                        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                        reason="sidecar_scope_narrowed",
                    )
            elif is_md:
                try:
                    raw_md_txt = (
                        res.content.decode(res.encoding or "utf-8", errors="replace")
                        if isinstance(res.content, bytes)
                        else str(res.content)
                    )
                except Exception:  # noqa: BLE001
                    raw_md_txt = ""
                eff_sc = self._narrow_policy_scope(clean_k, eff_sc, raw_text=raw_md_txt)
            else:
                eff_sc = self._narrow_policy_scope(clean_k, eff_sc)
            if eff_sc == _SCOPE_CONFLICT:
                return cns_storage.Locked(
                    ref=res.ref,
                    scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                    reason="sidecar_scope_narrowed",
                )
            if not viewer.can_see(eff_sc):
                return cns_storage.Locked(
                    ref=res.ref,
                    scope_id=eff_sc,
                    reason="sidecar_scope_narrowed",
                )
            updates: dict[str, Any] = {}
            if eff_sc != res.scope_id:
                updates["scope_id"] = eff_sc
            if filtered_text is not None and raw_txt is not None and filtered_text != raw_txt:
                if isinstance(res.content, bytes):
                    updates["content"] = filtered_text.encode(res.encoding or "utf-8")
                else:
                    updates["content"] = filtered_text
            if updates:
                return _dc_replace(res, **updates)
        return res

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _effective_default_repo_scope_floor(registry: Any) -> str | None:
    """Return the non-public repo-wide default scope floor for ``registry``, if any."""
    if registry is None:
        return None
    explicit = getattr(registry, "_cns_default_repo_scope_floor", None)
    if explicit:
        norm = cns_storage.normalize_scope_id(explicit)
        if norm != cns_storage.SCOPE_PUBLIC:
            return norm
    try:
        m_reg = registry.get_mount(cns_storage.DEFAULT_MOUNT)
        prov_sc = getattr(m_reg.provider, "_default_scope", None) or getattr(
            m_reg.provider, "default_scope", None
        )
        if prov_sc:
            norm = cns_storage.normalize_scope_id(prov_sc)
            if norm != cns_storage.SCOPE_PUBLIC:
                return norm
        else:
            caps = m_reg.provider.capabilities()
            if getattr(caps, "backend_id", None) != cns_storage.DEFAULT_BACKEND:
                norm = cns_storage.normalize_scope_id(m_reg.default_scope)
                if norm != cns_storage.SCOPE_PUBLIC:
                    return norm
    except Exception:  # noqa: BLE001 — fail closed elsewhere when registry invalid
        return None
    return None


def _load_validated_repo_storage_registry(root: Path) -> tuple[Any, bool]:
    """Validate ``storage:`` YAML directly and return ``(registry, mounts_ok)``.

    Uses ``GitPlainStore`` to read config (no raw IO) and validates
    ``storage.default_scope`` and ``storage.mounts`` because
    ``cns_config.load_repo_config`` returns ``{}`` on YAML errors.
    """
    live_reg: Any = None
    live_mounts_ok = True
    default_repo_scope: str | None = None
    default_backend_name = ""
    cfg_candidates = (
        "cns/cns_repo_config.yaml",
        "eos/cns_repo_config.yaml",
        "eos/eos_repo_config.yaml",
        "framework/cns_repo_config.yaml",
        "framework/eos_repo_config.yaml",
        "cns_repo_config.yaml",
    )
    parsed_cfg: dict[str, Any] | None = None
    for rel in cfg_candidates:
        cand = root / rel
        if cand.is_symlink():
            live_mounts_ok = False
            break
        try:
            if not cand.is_file():
                continue
            import cns_storage_git as _cs_git_cfg  # noqa: PLC0415

            _gp_cfg = _cs_git_cfg.get_git_plain_store(root)
            _cfg_ref = cns_storage.ObjRef(
                backend=cns_storage.DEFAULT_BACKEND,
                mount=cns_storage.DEFAULT_MOUNT,
                logical_key=rel,
            )
            _cfg_rd = _gp_cfg.read(_cfg_ref, viewer=cns_storage.ViewerContext.local_cli())
            if not isinstance(_cfg_rd, cns_storage.Readable):
                live_mounts_ok = False
                break
            raw_text = _cfg_rd.as_text()
        except Exception:  # noqa: BLE001 — fail closed on unreadable storage config
            live_mounts_ok = False
            break
        if re.search(r"^(?:storage|extensions)\s*:", raw_text, re.MULTILINE):
            try:
                loaded = yaml.safe_load(raw_text)
            except Exception:  # noqa: BLE001 — fail closed on corrupt storage YAML
                live_mounts_ok = False
                break
            if not isinstance(loaded, dict):
                live_mounts_ok = False
                break
            st_cfg = loaded.get("storage")
            if st_cfg is not None and not isinstance(st_cfg, dict):
                live_mounts_ok = False
                break
            if isinstance(st_cfg, dict):
                default_backend_name = str(
                    st_cfg.get("default_backend") or st_cfg.get("backend") or ""
                ).strip()
                raw_def_sc = st_cfg.get("default_scope")
                if raw_def_sc is not None:
                    if not isinstance(raw_def_sc, str):
                        live_mounts_ok = False
                        break
                    clean_def_sc = raw_def_sc.strip()
                    if clean_def_sc:
                        try:
                            norm_def_sc = cns_storage.validate_scope_id(clean_def_sc)
                        except Exception:  # noqa: BLE001 — fail closed on invalid storage.default_scope
                            live_mounts_ok = False
                            break
                        if norm_def_sc != cns_storage.SCOPE_PUBLIC:
                            default_repo_scope = norm_def_sc
                if st_cfg.get("mounts") is not None:
                    m_cfg = st_cfg.get("mounts")
                    if not isinstance(m_cfg, (dict, list)):
                        live_mounts_ok = False
                        break
                    if isinstance(m_cfg, dict) and not all(isinstance(v, dict) for v in m_cfg.values()):
                        live_mounts_ok = False
                        break
                    if isinstance(m_cfg, list) and not all(isinstance(v, dict) for v in m_cfg):
                        live_mounts_ok = False
                        break
            parsed_cfg = loaded
        break
    if live_mounts_ok:
        try:
            default_prov_override: Any = None
            if default_repo_scope and (
                not default_backend_name or default_backend_name == cns_storage.DEFAULT_BACKEND
            ):
                import cns_storage_git as _cs_git_def  # noqa: PLC0415

                default_prov_override = _cs_git_def.GitPlainStore(
                    root,
                    mount_id=cns_storage.DEFAULT_MOUNT,
                    default_scope=default_repo_scope,
                )
            live_reg = cns_storage.StoreRegistry.for_repo(
                root,
                default_provider=default_prov_override,
                config=parsed_cfg,
            )
            if default_repo_scope:
                live_reg._cns_default_repo_scope_floor = default_repo_scope  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 — fail closed on invalid mount config
            live_reg = None
            live_mounts_ok = False
    return live_reg, live_mounts_ok


def _open_local_scope_lookup_for_indexer(root: Path) -> tuple[Any, Any, dict[str, str], bool, bool]:
    """Load the repo's ``StoreRegistry``, default provider, and ``git_plain`` scope sidecar once per scan.

    Returns ``(reg, prov, scope_map, is_gp, sidecar_ok)``. Fails closed
    (``sidecar_ok = False``) on corrupt or symlinked sidecars or invalid storage config.
    """
    smap, sidecar_ok = _load_sidecar_scope_map_fail_closed(root)
    try:
        reg, mounts_ok = _load_validated_repo_storage_registry(root)
        if not mounts_ok or reg is None:
            return None, None, {}, False, False
        prov = reg.get_provider(cns_storage.DEFAULT_MOUNT)
        is_gp = prov.capabilities().backend_id == cns_storage.DEFAULT_BACKEND
        if is_gp and sidecar_ok and hasattr(prov, "_load_scope_map_locked"):
            try:
                lock = getattr(prov, "_lock", None)
                if lock is not None:
                    with lock:
                        raw_map = dict(prov._load_scope_map_locked())
                else:
                    raw_map = dict(prov._load_scope_map_locked())
                for k, v in raw_map.items():
                    ck = str(k).replace("\\", "/").strip("/")
                    if ck:
                        nv = cns_storage.normalize_scope_id(v)
                        if not cns_storage.is_valid_scope_id(nv):
                            return reg, prov, {}, is_gp, False
                        prev = smap.get(ck)
                        if prev is None:
                            smap[ck] = nv
                        elif prev == _SCOPE_CONFLICT:
                            continue
                        else:
                            clamped = _clamp_scope_with_floor_or_none(prev, nv)
                            smap[ck] = _SCOPE_CONFLICT if clamped is None else clamped
            except Exception:
                return reg, prov, {}, is_gp, False
        return reg, prov, smap, is_gp, sidecar_ok
    except Exception:
        return None, None, smap if sidecar_ok else {}, False, sidecar_ok


def _extract_locked_local_scope_for_indexer(
    root: Path,
    card_path: Path,
    *,
    registry: Any = None,
) -> str | None:
    """Return the effective ``scope_id`` of a local ``git_plain`` card locked from ``public_only()``.

    Used strictly by the local-disk recall/card indexer so cards declaring explicit
    ``scope_id: mount:*`` / ``tenant:*`` / ``stream:*`` or sidecar-pinned
    ``local_private`` / ``repo_private`` scopes inside the local checkout are
    indexed strictly under their own ``scope_id`` column (never leaked into other scopes
    and always filtered by ``ViewerContext`` at query time).
    """
    try:
        reg = registry if registry is not None else cns_storage.StoreRegistry.for_repo(root)
        ref = reg.to_ref(card_path, repo_root=root, for_write=False)
        prov = reg.get_provider(ref.mount)
        if prov.capabilities().backend_id != cns_storage.DEFAULT_BACKEND:
            return None
        res = prov.stat(ref, viewer=cns_storage.ViewerContext.public_only())
        if isinstance(res, cns_storage.Locked):
            if getattr(res, "reason", None) == "scope_conflict":
                return None
            return cns_storage.normalize_scope_id(res.scope_id)
    except Exception:
        return None
    return None


def _registry_has_non_public_posix_mount(registry: Any) -> bool:
    """Return True if ``registry`` defines any non-public POSIX-backed mount scope floor."""
    if registry is None:
        return False
    if getattr(registry, "_cns_default_repo_scope_floor", None):
        return True
    try:
        for mid in registry.list_mounts():
            m_reg = registry.get_mount(mid)
            caps = m_reg.provider.capabilities()
            if not getattr(caps, "posix_path_backed", False) or m_reg.root_path is None:
                continue
            if mid == cns_storage.DEFAULT_MOUNT:
                prov_sc = getattr(m_reg.provider, "_default_scope", None) or getattr(
                    m_reg.provider, "default_scope", None
                )
                if prov_sc:
                    if cns_storage.normalize_scope_id(prov_sc) != cns_storage.SCOPE_PUBLIC:
                        return True
                elif (
                    getattr(caps, "backend_id", None) != cns_storage.DEFAULT_BACKEND
                    and cns_storage.normalize_scope_id(m_reg.default_scope) != cns_storage.SCOPE_PUBLIC
                ):
                    return True
                continue
            if cns_storage.normalize_scope_id(m_reg.default_scope) != cns_storage.SCOPE_PUBLIC:
                return True
    except Exception:  # noqa: BLE001 — fail closed by enforcing mount lookups
        return True
    return False


def _load_live_card_index_scope_guards(root: Path) -> tuple[dict[str, str], bool, Any, bool, bool]:
    """Load live sidecar scope map and mount registry for fail-closed index reads.

    Returns ``(sidecar_map, sidecar_ok, registry, mounts_ok, has_non_public_mount)``.
    Validates ``storage:`` config directly because ``cns_config.load_repo_config``
    returns ``{}`` on YAML errors.
    """
    live_smap, live_sok = _load_sidecar_scope_map_fail_closed(root)
    live_reg, live_mounts_ok = _load_validated_repo_storage_registry(root)
    has_non_public_mount = _registry_has_non_public_posix_mount(live_reg) if live_mounts_ok else False
    return live_smap, live_sok, live_reg, live_mounts_ok, has_non_public_mount


def _make_live_index_scope_resolvers(
    root: Path,
    live_smap: Mapping[str, str],
    live_reg: Any,
    has_non_public_mount: bool,
    configured_streams: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[Callable[[str, str], str | None], Callable[[str, str, str], str | None]]:
    """Build memoized ``(epic_scope_fn, card_scope_fn)`` for live sidecar, mount, and stream narrowing.

    Returns ``None`` on incomparable or invalid scope conflicts instead of
    collapsing isolated scopes into ``local_private``.
    """
    smap_dict = dict(live_smap) if live_smap else {}
    ep_sc_cache: dict[str, str | None] = {}
    mount_dir_cache: dict[str, str | None] = {}
    stream_rel_cache: dict[str, str | None] = {}
    if configured_streams is None:
        _eff_streams, _streams_ok = _load_live_streams_fail_closed(root)
    else:
        _eff_streams, _streams_ok = list(configured_streams), True
    _stream_floors = _compile_non_public_stream_floors(root, _eff_streams) if _streams_ok else []

    def _stream_floor_for_rel(rel_path: str) -> str | None:
        if not _streams_ok:
            return _SCOPE_CONFLICT
        if not _stream_floors or not rel_path:
            return None
        clean = str(rel_path).replace("\\", "/").lstrip("/")
        if not clean or os.path.isabs(clean):
            return None
        if clean in stream_rel_cache:
            return stream_rel_cache[clean]
        s_sc = _stream_floor_for_targets(root / clean, _stream_floors)
        stream_rel_cache[clean] = s_sc
        return s_sc

    def _mount_floor_for_rel(rel_path: str) -> str | None:
        if not has_non_public_mount or live_reg is None or not rel_path:
            return None
        clean = str(rel_path).replace("\\", "/").lstrip("/")
        if not clean or os.path.isabs(clean):
            return None
        if clean in mount_dir_cache:
            return mount_dir_cache[clean]
        m_sc = _mount_default_scope_for_path(live_reg, root / clean)
        mount_dir_cache[clean] = m_sc
        return m_sc

    def _epic_floor(epic_dir: str) -> str | None:
        clean_ed = str(epic_dir or "").replace("\\", "/").strip("/")
        if not clean_ed:
            return None
        if clean_ed in ep_sc_cache:
            return ep_sc_cache[clean_ed]
        cands: list[Any] = []
        if smap_dict:
            ov = _sidecar_scope_for_epic(clean_ed, smap_dict)
            if ov is not None:
                cands.append(ov)
        if has_non_public_mount:
            m_ov = _mount_floor_for_rel(clean_ed)
            if m_ov is not None:
                cands.append(m_ov)
        s_ov = _stream_floor_for_rel(clean_ed)
        if s_ov is not None:
            cands.append(s_ov)
        res = _clamp_many_scopes_or_none(*cands) if cands else None
        ep_sc_cache[clean_ed] = res
        return res

    def _eff_epic_scope(epic_dir: str, raw_scope: str) -> str | None:
        if not _streams_ok:
            return None
        base_sc = raw_scope or cns_storage.SCOPE_LOCAL_PRIVATE
        ep_ov = _epic_floor(epic_dir)
        if ep_ov == _SCOPE_CONFLICT:
            return None
        return _clamp_scope_with_floor_or_none(base_sc, ep_ov) if ep_ov is not None else base_sc

    def _eff_card_scope(card_path: str, epic_dir: str, raw_scope: str) -> str | None:
        if not _streams_ok:
            return None
        cands: list[Any] = [raw_scope or cns_storage.SCOPE_LOCAL_PRIVATE]
        ep_ov = _epic_floor(epic_dir)
        if ep_ov == _SCOPE_CONFLICT:
            return None
        if ep_ov is not None:
            cands.append(ep_ov)
        clean_p = str(card_path or "").replace("\\", "/").lstrip("/")
        if clean_p:
            if smap_dict:
                ov_p = _sidecar_scope_for_rel(clean_p, smap_dict)
                if ov_p is not None:
                    cands.append(ov_p)
            if has_non_public_mount:
                parent_rel = clean_p.rsplit("/", 1)[0] if "/" in clean_p else ""
                m_key = parent_rel if parent_rel else clean_p
                m_ov = _mount_floor_for_rel(m_key)
                if m_ov == _SCOPE_CONFLICT:
                    return None
                if m_ov is not None:
                    cands.append(m_ov)
            s_ov_p = _stream_floor_for_rel(clean_p)
            if s_ov_p == _SCOPE_CONFLICT:
                return None
            if s_ov_p is not None:
                cands.append(s_ov_p)
        res = _clamp_many_scopes_or_none(*cands)
        if res is None or res == _SCOPE_CONFLICT:
            return None
        return res

    return _eff_epic_scope, _eff_card_scope


def _is_local_private_rel_posix(rel_posix: str) -> bool:
    """Return True when a repo-relative POSIX path falls under ``GitPlainStore`` local-private prefixes."""
    clean = str(rel_posix or "").replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    clean = clean.lstrip("/")
    if not clean:
        return False
    try:
        import cns_storage_git as _cs_git_lp  # noqa: PLC0415

        return bool(_cs_git_lp._is_local_private_rel(clean))
    except Exception:  # noqa: BLE001 — fail closed (do not exempt on import error)
        return False


def _is_local_private_target(anchor_root: Path | None, target_res: Path) -> bool:
    """Return True when ``target_res`` lies under a local-private prefix relative to ``anchor_root``."""
    if anchor_root is None:
        return False
    anchors: list[Path] = []
    try:
        exp = Path(anchor_root).expanduser()
        anchors.append(exp)
        anchors.append(exp.resolve())
    except OSError:
        return False
    for anchor in anchors:
        try:
            rel_posix = target_res.relative_to(anchor).as_posix()
        except ValueError:
            continue
        if rel_posix and _is_local_private_rel_posix(rel_posix):
            return True
    return False


def _mount_default_scope_for_path(registry: Any, target_path: Path) -> str | None:
    """Return the effective POSIX mount ``default_scope`` covering ``target_path`` (if non-public).

    Matching ``GitPlainStore._default_scope_for_rel``, root ``storage.default_scope``
    (and ``DEFAULT_MOUNT``'s default scope) does not apply to ``_LOCAL_PRIVATE_PREFIXES``
    (``.cns-local/*``, ``.eos-local/*``, ``.cns-board/*``, ``.eos-board/*``,
    ``.cns-chat/*``, ``.eos-chat/*``, ``internal/private/*``).
    """
    if registry is None:
        return None
    try:
        target_res = target_path.expanduser().resolve()
    except OSError:
        return None
    try:
        mount_ids = list(registry.list_mounts())
    except Exception:  # noqa: BLE001
        return None
    candidates: list[tuple[int, str, str]] = []
    default_mount_scope: str | None = None
    is_default_mount_local_private = False
    for mid in mount_ids:
        try:
            m_reg = registry.get_mount(mid)
            caps = m_reg.provider.capabilities()
        except Exception:  # noqa: BLE001
            continue
        if not getattr(caps, "posix_path_backed", False) or m_reg.root_path is None:
            continue
        try:
            m_root_res = m_reg.root_path.expanduser().resolve()
        except OSError:
            continue
        matched = False
        matched_rel_posix = ""
        for anchor in (m_reg.root_path.expanduser(), m_root_res):
            try:
                matched_rel_posix = target_res.relative_to(anchor).as_posix()
                matched = True
                break
            except ValueError:
                continue
        if not matched:
            continue
        if mid == cns_storage.DEFAULT_MOUNT:
            if matched_rel_posix and _is_local_private_rel_posix(matched_rel_posix):
                is_default_mount_local_private = True
                default_mount_scope = None
                continue
            # StoreRegistry.register_mount defaults DEFAULT_MOUNT's metadata to
            # SCOPE_REPO_PRIVATE even when GitPlainStore itself defaults to SCOPE_PUBLIC.
            prov_sc = getattr(m_reg.provider, "_default_scope", None) or getattr(
                m_reg.provider, "default_scope", None
            )
            if prov_sc:
                default_mount_scope = cns_storage.normalize_scope_id(prov_sc)
            elif getattr(caps, "backend_id", None) != cns_storage.DEFAULT_BACKEND:
                default_mount_scope = cns_storage.normalize_scope_id(m_reg.default_scope)
            else:
                default_mount_scope = cns_storage.SCOPE_PUBLIC
            continue
        m_sc = cns_storage.normalize_scope_id(m_reg.default_scope)
        candidates.append((-len(m_root_res.parts), mid, m_sc))
    matched_scopes: list[str] = []
    repo_floor = getattr(registry, "_cns_default_repo_scope_floor", None)
    skip_repo_floor = is_default_mount_local_private or _is_local_private_target(
        getattr(registry, "repo_root", None), target_res
    )
    if repo_floor and not skip_repo_floor:
        matched_scopes.append(cns_storage.normalize_scope_id(repo_floor))
    if default_mount_scope and default_mount_scope != cns_storage.SCOPE_PUBLIC:
        matched_scopes.append(default_mount_scope)
    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1]))
        top_depth = candidates[0][0]
        for depth, _mid, m_sc in candidates:
            if depth == top_depth:
                matched_scopes.append(m_sc)
            else:
                break
    if not matched_scopes:
        return None
    return _clamp_many_scopes_or_none(*matched_scopes)


def _epic_frontmatter_and_mount_scope(
    root: Path,
    ep_root: Path,
    *,
    ep_meta_dir_name: str | None = None,
    registry: Any = None,
    policy: Mapping[str, Any] | None = None,
    mount_scope_floor: str | None = None,
    stream_scope_floor: str | None = None,
    sidecar_scope_floor: str | None = None,
    lattice: cns_storage.ScopeLattice | None = None,
) -> str | None:
    """Return epic scope floor from ``EPIC.md`` frontmatter and mount ``default_scope``.

    Fails closed to ``local_private`` if ``EPIC.md`` (or its meta dir) is a
    symlink, non-regular file, or unreadable.
    """
    candidates: list[str] = []
    mount_sc = _mount_default_scope_for_path(registry, ep_root)
    if mount_sc == _SCOPE_CONFLICT:
        return _SCOPE_CONFLICT
    for _extra_floor in (mount_scope_floor, stream_scope_floor, sidecar_scope_floor):
        if _extra_floor == _SCOPE_CONFLICT:
            return _SCOPE_CONFLICT
        if _extra_floor:
            mount_sc = _clamp_many_scopes_or_none(mount_sc, _extra_floor, lattice=lattice)
            if mount_sc == _SCOPE_CONFLICT:
                return _SCOPE_CONFLICT
    if mount_sc:
        candidates.append(mount_sc)

    meta_names: list[str] = []
    if ep_meta_dir_name:
        meta_names.append(ep_meta_dir_name)
    for fallback_meta in ("_cns", "_eos"):
        if fallback_meta not in meta_names:
            meta_names.append(fallback_meta)

    try:
        import cns_storage_git as _cs_git  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        _cs_git = None  # type: ignore[assignment]

    for mname in meta_names:
        meta_dir = ep_root / mname
        try:
            d_st = os.lstat(str(meta_dir))
        except FileNotFoundError:
            continue
        except OSError:
            return cns_storage.SCOPE_LOCAL_PRIVATE
        if stat.S_ISLNK(d_st.st_mode) or not stat.S_ISDIR(d_st.st_mode):
            return cns_storage.SCOPE_LOCAL_PRIVATE
        md_path = meta_dir / "EPIC.md"
        try:
            st_l = os.lstat(str(md_path))
        except FileNotFoundError:
            continue
        except OSError:
            return cns_storage.SCOPE_LOCAL_PRIVATE
        if stat.S_ISLNK(st_l.st_mode) or not stat.S_ISREG(st_l.st_mode):
            return cns_storage.SCOPE_LOCAL_PRIVATE
        try:
            if _cs_git is None or not hasattr(_cs_git, "_read_regular_nofollow"):
                return cns_storage.SCOPE_LOCAL_PRIVATE
            max_bytes = int(getattr(cns_storage, "DEFAULT_MAX_ARTIFACT_BYTES", 8 * 1024 * 1024))
            raw_epic, _st_f = _cs_git._read_regular_nofollow(
                md_path,
                max_bytes=max_bytes,
                ref_uri=f"cns://git_plain/{cns_storage.DEFAULT_MOUNT}/{mname}/EPIC.md",
            )
            raw_epic = raw_epic[:65536]
        except Exception:  # noqa: BLE001
            return cns_storage.SCOPE_LOCAL_PRIVATE

        fm_sc: str | None = None
        if _cs_git is not None and hasattr(_cs_git, "_infer_front_matter_scope"):
            fm_sc = _cs_git._infer_front_matter_scope(f"{mname}/EPIC.md", raw_epic)
        if fm_sc:
            candidates.append(fm_sc)
        if fm_sc in (None, cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE) and (
            fm_sc is None
            or any(
                tok in raw_epic.lower()
                for tok in (
                    b"mount:",
                    b"tenant:",
                    b"stream:",
                    b"visibility:",
                    b"scope_id:",
                    b"tags",
                    b"department",
                    b"category",
                    b"categories",
                    b"private",
                )
            )
        ):
            try:
                txt = raw_epic.decode("utf-8", errors="replace")
                fm_text, _body, _n = epic_mod.split_front_matter(txt)
                if fm_text:
                    loaded = cns_config.yaml_safe_load(fm_text)
                    if isinstance(loaded, dict):
                        fm_meta = {str(k): epic_mod.norm_value(v) for k, v in loaded.items()}
                        fm_exp = fm_meta.get("scope_id")
                        fm_vis = str(fm_meta.get("visibility") or "").strip().lower()
                        fm_priv = (
                            _truthy_flag(fm_meta.get("private"))
                            or _truthy_flag(fm_meta.get("is_private"))
                            or _truthy_flag(fm_meta.get("local_private"))
                        )
                        extra_sc: str | None = None
                        if fm_exp is not None and str(fm_exp).strip():
                            extra_sc = _derive_scope_id(
                                explicit_scope=fm_exp,
                                visibility=fm_vis or None,
                                is_private=fm_priv,
                            )
                        elif fm_vis or fm_priv:
                            extra_sc = _derive_scope_id(
                                explicit_scope=None,
                                visibility=fm_vis or None,
                                is_private=fm_priv,
                            )
                        if extra_sc:
                            candidates.append(extra_sc)
                        if (
                            mount_sc is None
                            or mount_sc in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE)
                        ) and (
                            extra_sc is None
                            or extra_sc in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE)
                        ) and (
                            fm_sc is None
                            or fm_sc in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE)
                        ):
                            raw_tags = loaded.get("tags")
                            if isinstance(raw_tags, list):
                                ep_tags = [str(t) for t in raw_tags]
                            elif isinstance(raw_tags, str) and raw_tags.strip():
                                ep_tags = [raw_tags.strip()]
                            else:
                                ep_tags = []
                            if _meta_has_local_private_policy(
                                fm_meta,
                                root,
                                tags=ep_tags or None,
                                stream_id=str(fm_meta.get("stream") or "") or None,
                                department=str(fm_meta.get("department") or "") or None,
                                policy=policy,
                            ):
                                candidates.append(cns_storage.SCOPE_LOCAL_PRIVATE)
            except Exception:  # noqa: BLE001
                return cns_storage.SCOPE_LOCAL_PRIVATE
    if not candidates:
        return None
    return _clamp_many_scopes_or_none(*candidates)


def _doc_row_scope_id(drow: sqlite3.Row | dict[str, Any], mdict: dict[str, Any] | None = None) -> str:
    """Extract canonical ``scope_id`` from a ``docs``/``card_index`` row and optional metadata dict."""
    meta = mdict or {}
    explicit_meta = meta.get("scope_id")
    if explicit_meta:
        return cns_storage.normalize_scope_id(str(explicit_meta).strip())
    keys = set(drow.keys()) if hasattr(drow, "keys") else set()
    raw_col = str(drow["scope_id"] or "").strip() if "scope_id" in keys else ""
    vis_col = str(drow["visibility"] or "").strip() if "visibility" in keys else ""
    is_priv_col = bool(int(drow["is_private"])) if "is_private" in keys else False
    if raw_col:
        # Honor non-default column scopes (e.g. mount:*, tenant:*, repo_private) directly
        norm_col = cns_storage.normalize_scope_id(raw_col)
        if norm_col != cns_storage.SCOPE_PUBLIC or not is_priv_col:
            return norm_col
    return _derive_scope_id(
        explicit_scope=None,
        visibility=vis_col or meta.get("visibility"),
        is_private=is_priv_col,
    )


def _derive_ledger_entry_scope(entry: dict[str, Any]) -> str:
    """Derive canonical ``scope_id`` for a ``results_ledger`` entry (fail-closed on unknown scope)."""
    return _derive_scope_id(
        explicit_scope=entry.get("scope_id"),
        visibility=entry.get("visibility"),
        is_private=bool(entry.get("is_private", False)),
    )


def _scope_in_sql(col: str, visible: frozenset[str]) -> tuple[str, list[str]]:
    """Return parameterized ``(sql_clause, params)`` restricting ``col`` to ``visible`` scopes."""
    if not visible:
        return "1 = 0", []
    sorted_scopes = sorted(cns_storage.validate_scope_id(s) for s in visible)
    placeholders = ", ".join("?" for _ in sorted_scopes)
    return f"{col} IN ({placeholders})", sorted_scopes


def evaluate_recall_visibility_gate(
    *,
    is_static_export: bool,
    exclude_private: bool,
    doc_is_private: bool,
    bridge_has_private_hop: bool,
    viewer: cns_storage.ViewerContext | None = None,
    doc_scope: str | None = None,
    bridge_scopes: Sequence[str] | None = None,
) -> str:
    """Pure finite visibility gate for recall hits and bridge paths (16 legacy states + multi-scope mode)."""
    if is_static_export or (viewer is not None and viewer.is_static_export):
        return "deny_static_export"
    if viewer is None and doc_scope is None and bridge_scopes is None:
        if exclude_private and doc_is_private:
            return "deny_private_doc"
        if exclude_private and bridge_has_private_hop:
            return "deny_private_bridge_hop"
        if doc_is_private:
            return "allow_private_local"
        return "allow_public"
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=True if (exclude_private and viewer is None) else (True if exclude_private else None),
        is_static_export=is_static_export,
        default_exclude_private=bool(exclude_private),
    )
    eff_doc_scope = _derive_scope_id(explicit_scope=doc_scope, is_private=bool(doc_is_private))
    if not eff_viewer.can_see(eff_doc_scope):
        return "deny_private_doc"
    if bridge_scopes is not None:
        if any(not eff_viewer.can_see(cns_storage.normalize_scope_id(bs)) for bs in bridge_scopes):
            return "deny_private_bridge_hop"
    elif bridge_has_private_hop and not eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE):
        return "deny_private_bridge_hop"
    if eff_doc_scope != cns_storage.SCOPE_PUBLIC or doc_is_private:
        return "allow_private_local"
    return "allow_public"


def evaluate_recall_embedding_endpoint_gate(
    *,
    scheme_http_or_https: bool,
    has_credentials: bool,
    resolves_loopback_only: bool,
    redirects_disabled: bool,
    doc_is_private: bool,
) -> str:
    """Pure finite SSRF gate for optional Tier-2 local embedding endpoints (32 states -> 6 decisions)."""
    if not scheme_http_or_https:
        return "deny_invalid_scheme"
    if has_credentials:
        return "deny_embedded_credentials"
    if doc_is_private and not resolves_loopback_only:
        return "deny_private_doc_non_loopback"
    if not resolves_loopback_only:
        return "deny_non_loopback_host"
    if not redirects_disabled:
        return "deny_redirects_enabled"
    return "allow_loopback_embed"


def evaluate_hebbian_reinforcement_gate(
    is_static_export: bool,
    reinforce_enabled: bool,
    exclude_private: bool,
    edge_touches_private: bool,
    db_writable: bool,
) -> str:
    """Pure finite gate for privacy-partitioned Hebbian edge updates (32 states -> 6 decisions)."""
    if is_static_export:
        return "deny_static_export"
    if not reinforce_enabled:
        return "deny_disabled"
    if not db_writable:
        return "deny_readonly_db"
    if exclude_private and edge_touches_private:
        return "deny_private_under_public_query"
    if edge_touches_private:
        return "write_private_table"
    return "write_public_table"


def evaluate_hebbian_signal_gate(
    signal_kind: str,
    is_internal_anchor_only: bool,
    within_recall_window: bool,
    touches_private: bool,
    exclude_private: bool,
) -> str:
    """Pure finite gate for utility-confirmed Hebbian traversal signals (64 states -> 6 decisions).

    - Internal anchor-only callers (which discard bridges) NEVER reinforce.
    - Unconfirmed neighbor exposures at query time NEVER self-reinforce (they are only recorded
      in the bounded privacy-partitioned exposure window until confirmed by a follow-up open or
      verified citation within the recall TTL).
    - Follow-up opens and verified citations outside the active recall window NEVER reinforce.
    - Private signals under public context are denied; private signals NEVER write public weights.
    """
    if is_internal_anchor_only:
        return "deny_internal_caller"
    kind = str(signal_kind or "").strip().lower()
    if kind == "neighbor_exposure":
        return "deny_unconfirmed_neighbor"
    if kind in ("followup_open", "verified_citation"):
        if not within_recall_window:
            return "deny_outside_recall_window"
    elif kind != "anchor_coactivation":
        return "deny_unconfirmed_neighbor"
    if exclude_private and touches_private:
        return "deny_private_under_public_context"
    if touches_private:
        return "reinforce_private"
    return "reinforce_public"


def compute_hebbian_edge_boost(
    hits: float,
    *,
    last_traversed_epoch: float,
    now_epoch: float,
    half_life_days: float = DEFAULT_HEBBIAN_HALF_LIFE_DAYS,
    gain: float = DEFAULT_HEBBIAN_GAIN,
    max_boost: float = DEFAULT_HEBBIAN_MAX_BOOST,
) -> tuple[float, float]:
    """Compute time-relaxed traversal hits and bounded logarithmic boost in [1.0, max_boost]."""
    dt_days = max(0.0, (float(now_epoch) - float(last_traversed_epoch)) / 86400.0)
    eff_hits = max(0.0, float(hits))
    if float(half_life_days) > 0.0:
        decayed_hits = eff_hits * math.exp(-math.log(2.0) * dt_days / float(half_life_days))
    else:
        decayed_hits = eff_hits
    boost = min(float(max_boost), 1.0 + float(gain) * math.log1p(decayed_hits))
    return decayed_hits, boost


def _resolve_repo_root(repo_root: Path | str) -> Path:
    return Path(repo_root).expanduser().resolve()


def recall_local_dir(repo_root: Path | str) -> Path:
    root = _resolve_repo_root(repo_root)
    return cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")


def recall_index_path(repo_root: Path | str) -> Path:
    return recall_local_dir(repo_root) / "recall_index.sqlite"


def recall_lock_path(repo_root: Path | str) -> Path:
    return recall_local_dir(repo_root) / "recall_index.lock"


def recall_config_path(repo_root: Path | str) -> Path:
    return recall_local_dir(repo_root) / "recall.yaml"


def _assert_no_symlink_or_escape(candidate: Path, *, boundary_root: Path, label: str) -> Path:
    """Verify ``candidate`` and all ancestors up to ``boundary_root`` are non-symlinks contained in ``boundary_root``."""
    try:
        real_boundary = Path(os.path.realpath(str(boundary_root)))
    except OSError as exc:
        raise RecallSecurityError(f"Failed to resolve boundary root for {label}: {exc}") from exc

    cur = candidate
    for _ in range(64):
        try:
            if os.path.islink(str(cur)) or cur.is_symlink():
                raise RecallSecurityError(f"Refusing symlinked {label} path: {cur}")
        except OSError as exc:
            raise RecallSecurityError(f"Failed to stat {label} path {cur}: {exc}") from exc
        if cur == boundary_root:
            break
        try:
            real_cur = Path(os.path.realpath(str(cur)))
        except OSError as exc:
            raise RecallSecurityError(f"Failed to resolve {label} path {cur}: {exc}") from exc
        if not (real_cur == real_boundary or real_cur.is_relative_to(real_boundary)):
            raise RecallSecurityError(f"Refusing {label} path escaping repository boundary: {candidate}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent

    try:
        real_cand = Path(os.path.realpath(str(candidate)))
    except OSError as exc:
        raise RecallSecurityError(f"Failed to resolve {label} path {candidate}: {exc}") from exc
    if not (real_cand == real_boundary or real_cand.is_relative_to(real_boundary)):
        raise RecallSecurityError(f"Refusing {label} path escaping repository boundary: {candidate}")
    return real_cand


def _ensure_safe_local_dir(repo_root: Path, *, create: bool = True) -> Path:
    root = _resolve_repo_root(repo_root)
    for cand_name in (".cns-local", ".eos-local"):
        cand = root / cand_name
        if os.path.islink(str(cand)) or cand.is_symlink():
            raise RecallSecurityError(f"Refusing symlinked {cand_name} directory: {cand}")
    local_dir = recall_local_dir(root)
    if local_dir.exists():
        if not local_dir.is_dir():
            raise RecallSecurityError(f"Expected directory at {local_dir}, found non-directory")
    elif create:
        local_dir.mkdir(parents=True, exist_ok=True)
    _assert_no_symlink_or_escape(local_dir, boundary_root=root, label=local_dir.name)
    return local_dir


def _validate_recall_db_paths(repo_root: Path, *, create_dir: bool = True) -> tuple[Path, Path, tuple[Path, ...]]:
    """Validate ``.eos-local/`` and all SQLite DB/WAL/SHM/journal paths prior to opening."""
    local_dir = _ensure_safe_local_dir(repo_root, create=create_dir)
    real_local = Path(os.path.realpath(str(local_dir)))
    db_path = local_dir / "recall_index.sqlite"
    sidecars = tuple(local_dir / f"recall_index.sqlite{suffix}" for suffix in _SIDECAR_SUFFIXES)
    for target in sidecars:
        if os.path.islink(str(target)) or target.is_symlink():
            raise RecallSecurityError(f"Refusing symlinked recall index file: {target}")
        if target.exists() and target.is_dir():
            raise RecallSecurityError(f"Refusing directory at recall index path: {target}")
        _assert_no_symlink_or_escape(target, boundary_root=local_dir, label=target.name)
        real_target = Path(os.path.realpath(str(target)))
        if not real_target.is_relative_to(real_local):
            raise RecallSecurityError(f"Recall index path escapes .eos-local: {target}")
    return local_dir, db_path, sidecars


def _chmod_0600_safe(path: Path) -> None:
    if not path.exists() or os.path.islink(str(path)) or path.is_symlink():
        return
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


@contextmanager
def recall_index_lock(repo_root: Path | str) -> Iterator[None]:
    """Acquire dedicated ``.eos-local/recall_index.lock`` via ``fcntl.flock`` (never nested with epic/board locks)."""
    root = _resolve_repo_root(repo_root)
    local_dir = _ensure_safe_local_dir(root, create=True)
    lock_path = local_dir / "recall_index.lock"
    if os.path.islink(str(lock_path)) or lock_path.is_symlink():
        raise RecallSecurityError(f"Refusing symlinked recall lock file: {lock_path}")
    if lock_path.exists() and lock_path.is_dir():
        raise RecallSecurityError(f"Refusing directory at recall lock path: {lock_path}")
    _assert_no_symlink_or_escape(lock_path, boundary_root=local_dir, label="recall_index.lock")

    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(lock_path), flags, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RecallSecurityError(f"Recall lock target is not a regular file: {lock_path}")
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _get_existing_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')").fetchall()
    }


def _get_db_schema_version(conn: sqlite3.Connection, existing_objects: set[str] | None = None) -> int | None:
    objs = existing_objects if existing_objects is not None else _get_existing_tables(conn)
    if "recall_meta" not in objs:
        return 1 if "docs" in objs else None
    row = conn.execute("SELECT value FROM recall_meta WHERE key = 'schema_version'").fetchone()
    if row is None:
        return 1 if "docs" in objs else None
    try:
        return int(str(row[0]).strip())
    except (TypeError, ValueError):
        return 1


def _docs_has_review_columns(conn: sqlite3.Connection) -> bool:
    cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(docs)").fetchall()}
    return {"review_status", "reviewed_by", "reviewed_at"}.issubset(cols)


def _docs_has_provenance_columns(conn: sqlite3.Connection) -> bool:
    cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(docs)").fetchall()}
    return {"author", "provenance_tier", "has_receipt", "receipt_sha_valid"}.issubset(cols)


def _ensure_docs_review_columns(conn: sqlite3.Connection) -> bool:
    """Add review_status provenance columns to existing ``docs`` tables via ``ALTER TABLE``."""
    cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(docs)").fetchall()}
    added = False
    for col_name, col_ddl in (
        ("review_status", "TEXT NOT NULL DEFAULT 'unreviewed'"),
        ("reviewed_by", "TEXT NOT NULL DEFAULT ''"),
        ("reviewed_at", "TEXT NOT NULL DEFAULT ''"),
    ):
        if col_name not in cols:
            conn.execute(f"ALTER TABLE docs ADD COLUMN {col_name} {col_ddl}")
            added = True
    return added


def _ensure_docs_provenance_columns(conn: sqlite3.Connection) -> bool:
    """Add v2.4.0 author and provenance_tier columns to existing ``docs`` tables via ``ALTER TABLE``."""
    cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(docs)").fetchall()}
    added = False
    for col_name, col_ddl in (
        ("author", "TEXT NOT NULL DEFAULT ''"),
        ("provenance_tier", "TEXT NOT NULL DEFAULT 'unverified_claim'"),
        ("has_receipt", "INTEGER NOT NULL DEFAULT 0"),
        ("receipt_sha_valid", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if col_name not in cols:
            conn.execute(f"ALTER TABLE docs ADD COLUMN {col_name} {col_ddl}")
            added = True
    return added


def _docs_has_scope_column(conn: sqlite3.Connection) -> bool:
    cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(docs)").fetchall()}
    return "scope_id" in cols


def _ensure_docs_scope_column(conn: sqlite3.Connection) -> bool:
    """Add normalized ``scope_id`` column to existing ``docs`` tables via ``ALTER TABLE``."""
    cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(docs)").fetchall()}
    if "scope_id" in cols:
        return False
    conn.execute("ALTER TABLE docs ADD COLUMN scope_id TEXT NOT NULL DEFAULT 'local_private'")
    conn.execute(
        """
        UPDATE docs SET scope_id = CASE
            WHEN is_private = 0 THEN 'public'
            WHEN lower(visibility) IN ('repo_private', 'tracked') THEN 'repo_private'
            ELSE 'local_private'
        END
        """
    )
    return True


def _ensure_card_index_scope_columns(conn: sqlite3.Connection) -> bool:
    """Add normalized ``scope_id`` column to existing card/epic index tables via ``ALTER TABLE``."""
    added = False
    for tbl, backfill_sql in (
        (
            "card_index",
            """
            UPDATE card_index SET scope_id = CASE
                WHEN is_private = 0 THEN 'public'
                WHEN lower(visibility) IN ('repo_private', 'tracked') THEN 'repo_private'
                ELSE 'local_private'
            END
            """,
        ),
        (
            "epic_index",
            """
            UPDATE epic_index SET scope_id = CASE
                WHEN is_private = 0 THEN 'public'
                ELSE 'local_private'
            END
            """,
        ),
        (
            "card_index_skipped",
            """
            UPDATE card_index_skipped SET scope_id = CASE
                WHEN is_private = 0 THEN 'public'
                ELSE 'local_private'
            END
            """,
        ),
    ):
        cols = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if not cols:
            continue
        if "scope_id" not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN scope_id TEXT NOT NULL DEFAULT 'local_private'")
            conn.execute(backfill_sql)
            added = True
    if added:
        try:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_card_index_scope ON card_index(scope_id)")
        except sqlite3.OperationalError:
            pass
    return added


def _recall_db_is_stale_readonly(root: Path, conn: sqlite3.Connection) -> bool:
    """Return True when an on-disk recall index is stale relative to live repo artifacts.

    Strictly read-only (zero disk writes, zero locks). Compares the stored
    ``corpus_stat_sig`` against ``_compute_corpus_stat_signature(root)``.
    If only ``st_ctime_ns`` changed (for example after ``chmod 0o555``), compares
    the ``ctime``-free ``corpus_mtime_size_sig`` so an untouched read-only repo
    stays fresh while any added, deleted, resized, or retouched doc or policy
    file immediately falls back to live ``:memory:``.
    """
    try:
        rows = conn.execute(
            "SELECT key, value FROM recall_meta WHERE key IN ('corpus_stat_sig', 'corpus_mtime_size_sig')"
        ).fetchall()
    except sqlite3.Error:
        return True
    meta_map = {str(r[0]): str(r[1] or "").strip() for r in rows}
    stored_sig = meta_map.get("corpus_stat_sig", "")
    stored_ms_sig = meta_map.get("corpus_mtime_size_sig", "")
    if not stored_sig:
        return True
    try:
        live_sig, live_ms_sig, _live_mtimes, _has_non_file = _compute_corpus_stat_signature_and_mtimes(root)
    except Exception:  # noqa: BLE001 — fail fresh to in-memory index on stat error
        return True
    if stored_sig == live_sig:
        return False
    if stored_ms_sig and stored_ms_sig == live_ms_sig:
        return False
    return True


def _db_needs_migration(conn: sqlite3.Connection) -> bool:
    objs = _get_existing_tables(conn)
    if not objs or "docs" not in objs:
        return True
    ver = _get_db_schema_version(conn, objs)
    if ver != SCHEMA_VERSION:
        return True
    required = {"doc_chunks", "doc_chunks_private", "idx_edges_src", "idx_edges_dst"}
    if not required.issubset(objs):
        return True
    if not _docs_has_review_columns(conn) or not _docs_has_provenance_columns(conn) or not _docs_has_scope_column(conn):
        return True
    if "recall_meta" not in objs:
        return True
    prov_row = conn.execute(
        "SELECT value FROM recall_meta WHERE key = 'provenance_tier_v'"
    ).fetchone()
    return prov_row is None or str(prov_row[0]) != PROVENANCE_TIER_SCHEMA_MARKER


def _drop_recall_tables_for_migration(conn: sqlite3.Connection) -> None:
    for tbl in (
        "doc_chunks",
        "doc_chunks_private",
        "fts_public",
        "fts_private",
        "doc_meta",
        "edges",
        "docs",
        "recall_meta",
    ):
        conn.execute(f"DROP TABLE IF EXISTS {tbl}")


def _create_chunk_tables(conn: sqlite3.Connection) -> str:
    try:
        conn.executescript(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS doc_chunks USING fts5(
                doc_id UNINDEXED,
                chunk_idx UNINDEXED,
                title,
                body,
                tokens_meta,
                tokenize='porter unicode61'
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS doc_chunks_private USING fts5(
                doc_id UNINDEXED,
                chunk_idx UNINDEXED,
                title,
                body,
                tokens_meta,
                tokenize='porter unicode61'
            );
            """
        )
        return "fts5"
    except sqlite3.OperationalError:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS doc_chunks (
                doc_id TEXT NOT NULL,
                chunk_idx INTEGER NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                tokens_meta TEXT NOT NULL,
                PRIMARY KEY (doc_id, chunk_idx)
            );

            CREATE TABLE IF NOT EXISTS doc_chunks_private (
                doc_id TEXT NOT NULL,
                chunk_idx INTEGER NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                tokens_meta TEXT NOT NULL,
                PRIMARY KEY (doc_id, chunk_idx)
            );
            """
        )
        return "table"


def _init_recall_schema(conn: sqlite3.Connection) -> None:
    objs = _get_existing_tables(conn)
    if "docs" in objs:
        cur_ver = _get_db_schema_version(conn, objs)
        if cur_ver != SCHEMA_VERSION or not {"doc_chunks", "doc_chunks_private", "idx_edges_src"}.issubset(objs):
            _drop_recall_tables_for_migration(conn)

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS docs (
            doc_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            epic_id TEXT NOT NULL,
            card_id TEXT NOT NULL,
            status TEXT NOT NULL,
            visibility TEXT NOT NULL,
            is_private INTEGER NOT NULL,
            standing INTEGER NOT NULL,
            updated_epoch REAL NOT NULL,
            rel_path TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            tokens_meta TEXT NOT NULL,
            review_status TEXT NOT NULL DEFAULT 'unreviewed',
            reviewed_by TEXT NOT NULL DEFAULT '',
            reviewed_at TEXT NOT NULL DEFAULT '',
            author TEXT NOT NULL DEFAULT '',
            provenance_tier TEXT NOT NULL DEFAULT 'unverified_claim',
            has_receipt INTEGER NOT NULL DEFAULT 0,
            receipt_sha_valid INTEGER NOT NULL DEFAULT 0,
            scope_id TEXT NOT NULL DEFAULT 'local_private'
        );

        CREATE TABLE IF NOT EXISTS doc_meta (
            doc_id TEXT PRIMARY KEY,
            meta_json TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS fts_public USING fts5(
            doc_id UNINDEXED,
            title,
            body,
            tokens_meta,
            tokenize='porter unicode61'
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS fts_private USING fts5(
            doc_id UNINDEXED,
            title,
            body,
            tokens_meta,
            tokenize='porter unicode61'
        );

        CREATE TABLE IF NOT EXISTS edges (
            src_id TEXT NOT NULL,
            dst_id TEXT NOT NULL,
            rel TEXT NOT NULL,
            weight REAL NOT NULL,
            PRIMARY KEY (src_id, dst_id, rel)
        );

        CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_id, dst_id);
        CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst_id, src_id);
        CREATE INDEX IF NOT EXISTS idx_edges_rel ON edges(rel, src_id, dst_id);

        CREATE TABLE IF NOT EXISTS doc_vectors (
            doc_id TEXT NOT NULL,
            model TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            vec BLOB NOT NULL,
            PRIMARY KEY (doc_id, model)
        );

        CREATE TABLE IF NOT EXISTS doc_chunk_vectors (
            doc_id TEXT NOT NULL,
            chunk_idx INTEGER NOT NULL,
            model TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            vec BLOB NOT NULL,
            PRIMARY KEY (doc_id, chunk_idx, model)
        );

        CREATE TABLE IF NOT EXISTS recall_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS edge_reinforcement_public (
            src_id TEXT NOT NULL,
            dst_id TEXT NOT NULL,
            rel TEXT NOT NULL,
            hits REAL NOT NULL,
            weight_boost REAL NOT NULL,
            last_traversed_epoch REAL NOT NULL,
            source TEXT NOT NULL DEFAULT 'organic',
            organic_hits REAL NOT NULL DEFAULT 0.0,
            PRIMARY KEY (src_id, dst_id, rel)
        );

        CREATE TABLE IF NOT EXISTS edge_reinforcement_private (
            src_id TEXT NOT NULL,
            dst_id TEXT NOT NULL,
            rel TEXT NOT NULL,
            hits REAL NOT NULL,
            weight_boost REAL NOT NULL,
            last_traversed_epoch REAL NOT NULL,
            source TEXT NOT NULL DEFAULT 'organic',
            organic_hits REAL NOT NULL DEFAULT 0.0,
            PRIMARY KEY (src_id, dst_id, rel)
        );

        CREATE TABLE IF NOT EXISTS recall_recent_exposures_public (
            target_doc_id TEXT NOT NULL,
            src_id TEXT NOT NULL,
            dst_id TEXT NOT NULL,
            rel TEXT NOT NULL,
            exposed_epoch REAL NOT NULL,
            PRIMARY KEY (target_doc_id, src_id, dst_id, rel)
        );

        CREATE TABLE IF NOT EXISTS recall_recent_exposures_private (
            target_doc_id TEXT NOT NULL,
            src_id TEXT NOT NULL,
            dst_id TEXT NOT NULL,
            rel TEXT NOT NULL,
            exposed_epoch REAL NOT NULL,
            PRIMARY KEY (target_doc_id, src_id, dst_id, rel)
        );
        """
    )
    _ensure_docs_review_columns(conn)
    _ensure_docs_provenance_columns(conn)
    _ensure_docs_scope_column(conn)
    _ensure_hebbian_source_columns(conn)
    chunk_mode = _create_chunk_tables(conn)
    conn.execute(
        "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
        ("schema_version", str(SCHEMA_VERSION)),
    )
    conn.execute(
        "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
        ("doc_chunks_mode", chunk_mode),
    )


def _is_recall_storage_writable(repo_root: Path) -> bool:
    """Return True only when the recall local storage directory (or repo root) is writable."""
    try:
        local_dir = recall_local_dir(repo_root)
        target = local_dir if local_dir.exists() else repo_root
        return bool(os.access(str(target), os.W_OK | os.X_OK))
    except OSError:
        return False


def _open_recall_db(
    repo_root: Path,
    *,
    create: bool = True,
    init_schema: bool = True,
    read_only: bool = False,
) -> sqlite3.Connection | None:
    """Safely open ``.eos-local/recall_index.sqlite`` with ``O_NOFOLLOW``, ``0o600``, WAL, and no extensions.

    ``init_schema=False`` skips the recall-corpus schema init/migration (the card index owns its own tables).
    ``read_only=True`` strictly avoids creating files/directories, acquiring write flags, chmod, WAL, or schema init.
    """
    eff_create = False if read_only else bool(create)
    root = _resolve_repo_root(repo_root)
    local_dir = recall_local_dir(root)
    if not eff_create and not local_dir.exists() and not any(os.path.islink(str(root / c)) or (root / c).is_symlink() for c in (".cns-local", ".eos-local")):
        return None
    _local_dir, db_path, sidecars = _validate_recall_db_paths(root, create_dir=eff_create)
    if not eff_create and not db_path.exists() and not os.path.islink(str(db_path)) and not db_path.is_symlink():
        return None

    opened_readonly = bool(read_only)
    ro_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    if opened_readonly:
        open_attempts: list[tuple[int, bool]] = [(ro_flags, True)]
    else:
        rw_flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        if eff_create:
            rw_flags |= os.O_CREAT
        open_attempts = [(rw_flags, False)]
        if not eff_create:
            open_attempts.append((ro_flags, True))

    fd = -1
    for attempt_idx, (attempt_flags, is_ro_attempt) in enumerate(open_attempts):
        try:
            fd = os.open(str(db_path), attempt_flags, 0o600)
            opened_readonly = is_ro_attempt
            break
        except PermissionError:
            if attempt_idx + 1 < len(open_attempts):
                continue
            if opened_readonly:
                return None
            raise
        except OSError:
            if opened_readonly:
                return None
            raise
    if fd < 0:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RecallSecurityError(f"Recall DB path is not a regular file: {db_path}")
        if not opened_readonly:
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
    finally:
        os.close(fd)

    if os.path.islink(str(db_path)) or db_path.is_symlink():
        raise RecallSecurityError(f"Refusing symlinked recall DB path: {db_path}")

    if opened_readonly:
        wal_path = db_path.parent / f"{db_path.name}-wal"
        shm_path = db_path.parent / f"{db_path.name}-shm"
        has_active_wal = wal_path.exists() and wal_path.stat().st_size > 0
        encoded = urllib.parse.quote(str(db_path))
        if has_active_wal:
            if not shm_path.exists():
                # Opening a WAL-mode DB with ?mode=ro creates a -shm file on disk;
                # return None so read-only callers stay strictly zero-write and use :memory:.
                return None
            try:
                conn = sqlite3.connect(f"file:{encoded}?mode=ro", uri=True, timeout=5.0)
            except sqlite3.OperationalError:
                return None
        else:
            try:
                conn = sqlite3.connect(f"file:{encoded}?mode=ro&immutable=1", uri=True, timeout=5.0)
            except sqlite3.OperationalError:
                return None
    else:
        conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    if hasattr(conn, "enable_load_extension"):
        conn.enable_load_extension(False)

    if opened_readonly:
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA query_only=ON;")
    else:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")

    for sc in sidecars:
        if os.path.islink(str(sc)) or sc.is_symlink():
            conn.close()
            raise RecallSecurityError(f"Refusing symlinked recall sidecar file: {sc}")
        if not opened_readonly:
            _chmod_0600_safe(sc)

    if eff_create and init_schema and not opened_readonly:
        _init_recall_schema(conn)
        conn.commit()
    return conn


def _build_in_memory_recall_conn(repo_root: Path) -> sqlite3.Connection:
    """Build a strictly read-only, zero-disk-write ``:memory:`` recall DB from live repo artifacts."""
    root = _resolve_repo_root(repo_root)
    docs_list, edge_list = _collect_repo_corpus(root)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    if hasattr(conn, "enable_load_extension"):
        conn.enable_load_extension(False)
    _init_recall_schema(conn)

    docs_rows: list[tuple[Any, ...]] = []
    meta_rows: list[tuple[str, str]] = []
    fts_pub_rows: list[tuple[str, str, str, str]] = []
    fts_priv_rows: list[tuple[str, str, str, str]] = []
    chunk_pub_rows: list[tuple[str, int, str, str, str]] = []
    chunk_priv_rows: list[tuple[str, int, str, str, str]] = []

    for doc in docs_list:
        did = doc["doc_id"]
        doc_meta_dict = doc.get("meta_dict") or {}
        doc_scope = _derive_scope_id(
            explicit_scope=doc.get("scope_id") or doc_meta_dict.get("scope_id"),
            visibility=doc["visibility"],
            is_private=bool(int(doc["is_private"])),
        )
        is_non_pub = int(doc["is_private"]) == 1 or doc_scope != cns_storage.SCOPE_PUBLIC
        docs_rows.append(
            (
                did,
                doc["kind"],
                doc["epic_id"],
                doc["card_id"],
                doc["status"],
                doc["visibility"],
                int(doc["is_private"]),
                int(doc["standing"]),
                float(doc["updated_epoch"]),
                doc["rel_path"],
                int(doc["mtime_ns"]),
                doc["sha256"],
                doc["title"],
                doc["body"],
                doc["tokens_meta"],
                str(doc.get("review_status") or "unreviewed"),
                str(doc.get("reviewed_by") or ""),
                str(doc.get("reviewed_at") or ""),
                str(doc.get("author") or ""),
                str(doc.get("provenance_tier") or "unverified_claim"),
                int(doc.get("has_receipt") or 0),
                int(doc.get("receipt_sha_valid") or 0),
                doc_scope,
            )
        )
        meta_rows.append(
            (did, json.dumps(doc_meta_dict, sort_keys=True, ensure_ascii=False))
        )
        if is_non_pub:
            fts_priv_rows.append((did, doc["title"], doc["body"], doc["tokens_meta"]))
        else:
            fts_pub_rows.append((did, doc["title"], doc["body"], doc["tokens_meta"]))
        chunks = _chunk_document_text(doc["title"], doc["body"])
        target_chunk_list = chunk_priv_rows if is_non_pub else chunk_pub_rows
        for c_idx, (c_title, c_body) in enumerate(chunks):
            ctx_header = format_chunk_contextual_header(doc, chunk_title=c_title)
            contextual_body = f"{ctx_header}\n{c_body}" if c_body else ctx_header
            target_chunk_list.append((did, c_idx, c_title, contextual_body, doc["tokens_meta"]))

    if docs_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO docs (
                doc_id, kind, epic_id, card_id, status, visibility,
                is_private, standing, updated_epoch, rel_path,
                mtime_ns, sha256, title, body, tokens_meta,
                review_status, reviewed_by, reviewed_at,
                author, provenance_tier, has_receipt, receipt_sha_valid, scope_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            docs_rows,
        )
    if meta_rows:
        conn.executemany("INSERT OR REPLACE INTO doc_meta(doc_id, meta_json) VALUES (?, ?)", meta_rows)
    if fts_pub_rows:
        conn.executemany(
            "INSERT INTO fts_public(doc_id, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
            fts_pub_rows,
        )
    if fts_priv_rows:
        conn.executemany(
            "INSERT INTO fts_private(doc_id, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
            fts_priv_rows,
        )
    if chunk_pub_rows:
        conn.executemany(
            "INSERT INTO doc_chunks(doc_id, chunk_idx, title, body, tokens_meta) VALUES (?, ?, ?, ?, ?)",
            chunk_pub_rows,
        )
    if chunk_priv_rows:
        conn.executemany(
            "INSERT INTO doc_chunks_private(doc_id, chunk_idx, title, body, tokens_meta) VALUES (?, ?, ?, ?, ?)",
            chunk_priv_rows,
        )
    if edge_list:
        conn.executemany(
            "INSERT OR REPLACE INTO edges(src_id, dst_id, rel, weight) VALUES (?, ?, ?, ?)",
            edge_list,
        )
    conn.execute(
        "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
        ("schema_version", str(SCHEMA_VERSION)),
    )
    conn.execute(
        "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
        ("contextual_chunk_headers_v", CONTEXTUAL_CHUNK_HEADER_VERSION),
    )
    conn.execute(
        "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
        ("review_status_v", REVIEW_STATUS_SCHEMA_MARKER),
    )
    conn.execute(
        "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
        ("provenance_tier_v", PROVENANCE_TIER_SCHEMA_MARKER),
    )
    conn.commit()
    conn.execute("PRAGMA query_only=ON;")
    return conn


def _parse_epoch(raw: Any, *, fallback_epoch: float) -> float:
    if raw is None:
        return fallback_epoch
    s = str(raw).strip().strip("*_`")
    if not s:
        return fallback_epoch
    # Handle trailing TZ markers like "2026-12-09 08:39 ET" or ISO Z
    s_norm = re.sub(r"\s+(?:ET|EST|EDT|UTC)$", "", s, flags=re.IGNORECASE).strip()
    if s_norm.endswith("Z"):
        s_norm = s_norm[:-1] + "+00:00"
    for candidate in (s_norm, s_norm[:19], s_norm[:16], s_norm[:10]):
        if not candidate:
            continue
        try:
            dt = datetime.fromisoformat(candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s_norm[:19], fmt).replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            continue
    return fallback_epoch


def midnight_et_epoch(*, now_epoch: float | None = None) -> float:
    """Return the Unix epoch of midnight (00:00:00) today in ``America/New_York``."""
    now_ts = time.time() if now_epoch is None else float(now_epoch)
    dt_et = datetime.fromtimestamp(now_ts, tz=_ET_TZ)
    return datetime(dt_et.year, dt_et.month, dt_et.day, 0, 0, 0, tzinfo=_ET_TZ).timestamp()


def parse_since_cutoff_epoch(since: str, *, now_epoch: float | None = None) -> float:
    """Parse ``<N><s|m|h|d|w>``, ``YYYY-MM-DD``, or ``ISO8601`` into a Unix cutoff epoch."""
    raw = str(since or "").strip()
    if not raw:
        raise ValueError("since filter cannot be empty")
    now_ts = time.time() if now_epoch is None else float(now_epoch)
    m_rel = _SINCE_REL_RE.fullmatch(raw)
    if m_rel:
        amount = float(m_rel.group(1))
        unit = m_rel.group(2).lower()
        mult = {"s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0}[unit]
        return now_ts - amount * mult

    tz_match = re.search(r"\s+(ET|EST|EDT|UTC)$", raw, flags=re.IGNORECASE)
    tz_tag = tz_match.group(1).upper() if tz_match else ""
    s_norm = raw[: tz_match.start()].strip() if tz_match else raw
    if s_norm.endswith("Z"):
        s_norm = s_norm[:-1] + "+00:00"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s_norm):
        try:
            d = datetime.strptime(s_norm, "%Y-%m-%d")
            return datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=_ET_TZ).timestamp()
        except ValueError as exc:
            raise ValueError(f"invalid since date {since!r}") from exc
    try:
        dt = datetime.fromisoformat(s_norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc if tz_tag == "UTC" else _ET_TZ)
        return dt.timestamp()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(s_norm, fmt)
            dt = dt.replace(tzinfo=timezone.utc if tz_tag == "UTC" else _ET_TZ)
            return dt.timestamp()
        except ValueError:
            continue
    raise ValueError(
        f"invalid since filter {since!r}; use <N><m|h|d|w>, YYYY-MM-DD, or ISO8601"
    )


def _parse_card_updated_epoch(card: Any) -> float:
    """Parse card frontmatter timestamp (0.0 when absent so SQLite falls back to mtime)."""
    upd_raw = str(card.opt("updated") or "").strip()
    upd_ep = _parse_epoch_et_aware(upd_raw, fallback=0.0) if upd_raw else 0.0
    if upd_ep > 0.0 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", upd_raw):
        upd_date = datetime.fromtimestamp(upd_ep, tz=_ET_TZ).date()
        for alt_key in ("completed", "claimed_at", "started"):
            alt_raw = str(card.opt(alt_key) or "").strip()
            if not alt_raw:
                continue
            alt_ep = _parse_epoch_et_aware(alt_raw, fallback=0.0)
            if alt_ep > upd_ep and datetime.fromtimestamp(alt_ep, tz=_ET_TZ).date() == upd_date:
                upd_ep = alt_ep
        return upd_ep
    if upd_ep > 0.0:
        return upd_ep
    for key in ("completed", "claimed_at", "started", "created"):
        raw_val = str(card.opt(key) or "").strip()
        if raw_val:
            ep = _parse_epoch_et_aware(raw_val, fallback=0.0)
            if ep > 0.0:
                return ep
    return 0.0


def _parse_epoch_et_aware(raw: Any, *, fallback: float = 0.0) -> float:
    s = str(raw or "").strip().strip("*_`")
    if not s:
        return fallback
    tz_match = re.search(r"\s+(ET|EST|EDT|UTC)$", s, flags=re.IGNORECASE)
    tz_tag = tz_match.group(1).upper() if tz_match else ""
    s_norm = s[: tz_match.start()].strip() if tz_match else s
    if s_norm.endswith("Z"):
        s_norm = s_norm[:-1] + "+00:00"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s_norm):
        try:
            d = datetime.strptime(s_norm, "%Y-%m-%d")
            return datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=_ET_TZ).timestamp()
        except ValueError:
            return fallback
    for candidate in (s_norm, s_norm[:19], s_norm[:16]):
        if not candidate:
            continue
        try:
            dt = datetime.fromisoformat(candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc if tz_tag == "UTC" else _ET_TZ)
            return dt.timestamp()
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(s_norm[:19], fmt)
            dt = dt.replace(tzinfo=timezone.utc if tz_tag == "UTC" else _ET_TZ)
            return dt.timestamp()
        except ValueError:
            continue
    return fallback


def _norm_sha256_prefixed(raw: Any) -> str:
    s = str(raw or "").strip()
    m = _SHA256_HEX_RE.fullmatch(s)
    return f"sha256:{m.group(1).lower()}" if m else ""


def _hash_regular_file_sha256_prefixed(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def _load_verify_receipts_mirror_for_recall(
    repo_root: Path,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Safely load ``.cns-local/verify_receipts.jsonl`` (or ``.eos-local/...``) without following symlinks."""
    by_sha: dict[str, list[dict[str, Any]]] = {}
    by_uid: dict[str, list[dict[str, Any]]] = {}
    roots: list[Path] = [repo_root]
    if cns_worktree is not None:
        try:
            prim = Path(cns_worktree.resolve_primary_repo_root(repo_root))
            if prim != repo_root:
                roots.append(prim)
        except Exception:  # noqa: BLE001
            pass

    seen_files: set[Path] = set()
    for base_root in roots:
        for dir_name in (".cns-local", ".eos-local"):
            ldir = base_root / dir_name
            if not ldir.exists() or os.path.islink(str(ldir)) or ldir.is_symlink() or not ldir.is_dir():
                continue
            mirror_path = ldir / "verify_receipts.jsonl"
            if not mirror_path.exists() or os.path.islink(str(mirror_path)) or mirror_path.is_symlink() or not mirror_path.is_file():
                continue
            try:
                _assert_no_symlink_or_escape(mirror_path, boundary_root=base_root, label="verify_receipts.jsonl")
                res_m = Path(os.path.realpath(str(mirror_path)))
            except (OSError, RecallSecurityError):
                continue
            if res_m in seen_files:
                continue
            seen_files.add(res_m)
            try:
                raw_lines = res_m.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for ln in raw_lines:
                s = ln.strip()
                if not s:
                    continue
                try:
                    row = json.loads(s)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                sha = _norm_sha256_prefixed(row.get("receipt_sha256"))
                if not sha:
                    continue
                norm_row = dict(row)
                norm_row["receipt_sha256"] = sha
                by_sha.setdefault(sha, []).append(norm_row)
                uid = str(norm_row.get("card_uid") or "").strip()
                if uid:
                    by_uid.setdefault(uid, []).append(norm_row)
    return by_sha, by_uid


def provenance_tier_multiplier(provenance_tier: Any, review_status: Any = "unreviewed") -> float:
    """Return deterministic recall ranking multiplier for ``provenance_tier`` + ``review_status``."""
    tier = str(provenance_tier or "").strip().lower()
    rs = str(review_status or "").strip().lower()
    if tier == "verified_by_receipt":
        return 1.30 if rs == "reviewed" else 1.25
    if tier == "human_reviewed":
        return 1.15
    if tier == "draft_note":
        return 0.75
    if tier == "unverified_claim":
        return 1.0
    return cns_review.provenance_ranking_multiplier(rs)


def _resolve_receipt_file_safe(root: Path, ep_root: Path | None, raw_ref: str) -> Path | None:
    clean = cns_board.normalize_owned_path(str(raw_ref or "").strip())
    if not clean or ".." in clean.split("/") or clean.startswith("/"):
        return None
    real_root = Path(os.path.realpath(str(root)))
    cands: list[Path] = []
    if ep_root is not None:
        cands.extend([ep_root / clean, ep_root / "evidence" / clean])
    cands.append(root / clean)
    for cand in cands:
        try:
            if not cand.exists() or os.path.islink(str(cand)) or cand.is_symlink() or not cand.is_file():
                continue
            _assert_no_symlink_or_escape(cand, boundary_root=root, label=cand.name)
            res = Path(os.path.realpath(str(cand)))
            if res.is_relative_to(real_root):
                return res
        except (OSError, RecallSecurityError):
            continue
    return None


def derive_provenance_tier(
    *,
    meta: dict[str, Any] | None,
    review_status: str,
    mirror_by_sha: dict[str, Any],
    mirror_by_uid: dict[str, list[dict[str, Any]]],
    uid: str,
    epic_id: str,
    card_id: str,
    root: Path,
    ep_root: Path | None = None,
) -> dict[str, Any]:
    """Derive ``provenance_tier`` strictly from structured ``evidence_hashes`` + ``verify_receipts.jsonl`` + ``review_status``."""
    m = meta if isinstance(meta, dict) else {}
    rs = str(review_status or "unreviewed").strip().lower()
    if rs not in cns_review.VALID_REVIEW_STATUSES:
        rs = "unreviewed"

    ev_hashes_raw = m.get("evidence_hashes")
    ev_hashes: dict[str, str] = {}
    if isinstance(ev_hashes_raw, dict):
        for k, v in ev_hashes_raw.items():
            norm_sha = _norm_sha256_prefixed(v)
            if k is not None and norm_sha:
                ev_hashes[cns_board.normalize_owned_path(str(k).strip())] = norm_sha

    raw_ev = m.get("evidence")
    ev_list = [str(x).strip() for x in raw_ev] if isinstance(raw_ev, list) else []

    has_receipt = bool(
        any(_VERIFY_RECEIPT_NAME_RE.search(k) for k in ev_hashes)
        or any(_VERIFY_RECEIPT_NAME_RE.search(e) for e in ev_list)
        or bool(mirror_by_uid.get(uid))
    )
    receipt_sha_valid = False

    for ref_key, expected_sha in ev_hashes.items():
        raw_entry = mirror_by_sha.get(expected_sha)
        if raw_entry is None:
            continue
        cand_rows = raw_entry if isinstance(raw_entry, list) else [raw_entry]
        for mrow in cand_rows:
            if not isinstance(mrow, dict):
                continue
            m_uid = str(mrow.get("card_uid") or "").strip()
            m_cid = str(mrow.get("card_id") or "").strip()
            m_epic = str(mrow.get("epic") or "").strip()
            uid_ok = (m_uid == uid) if m_uid else (m_cid == card_id and (not m_epic or m_epic == epic_id))
            if not uid_ok:
                continue
            m_status = str(mrow.get("status") or "").strip().upper()
            if m_status != "PASS":
                continue
            if mrow.get("exit_code") is not None:
                try:
                    if int(mrow["exit_code"]) != 0:
                        continue
                except (TypeError, ValueError):
                    continue
            # Verify on-disk receipt file digest if the receipt file is present on disk
            disk_path = _resolve_receipt_file_safe(root, ep_root, ref_key)
            if disk_path is None and mrow.get("receipt_path"):
                disk_path = _resolve_receipt_file_safe(root, ep_root, str(mrow["receipt_path"]))
            if disk_path is not None:
                try:
                    if _hash_regular_file_sha256_prefixed(disk_path) != expected_sha:
                        continue
                except OSError:
                    continue
            receipt_sha_valid = True
            has_receipt = True
            break
        if receipt_sha_valid:
            break

    if rs == "draft":
        tier = "draft_note"
    elif receipt_sha_valid:
        tier = "verified_by_receipt"
    elif rs == "reviewed":
        tier = "human_reviewed"
    else:
        tier = "unverified_claim"

    mult = provenance_tier_multiplier(tier, rs)
    return {
        "provenance_tier": tier,
        "provenance_tag": tier,
        "provenance_multiplier": mult,
        "has_receipt": has_receipt,
        "receipt_sha_valid": receipt_sha_valid,
    }


def _card_acceptance_present(card: Any) -> bool:
    """Return True when the card has a non-empty, non-placeholder ``## Acceptance`` section."""
    acc_raw = epic_mod.section_text(card.body or "", "Acceptance") or ""
    ph = getattr(epic_mod, "PLACEHOLDER_ACCEPTANCE", "<What 'done' means for this card, checkably.>")
    acc_clean = acc_raw.replace(ph, "").strip()
    for ln in acc_clean.splitlines():
        item = ln.lstrip("-* ").strip()
        if item and not (item.startswith("<") and item.endswith(">")):
            return True
    return False


def _is_forbidden_recall_rel(rel_path: str, *, allow_private_stream_md: bool = True) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("/")
    if not norm:
        return True
    parts = tuple(p for p in norm.split("/") if p)
    if not parts:
        return True
    if cns_site._is_forbidden_doc_path(parts, allow_private_stream_md=allow_private_stream_md):
        return True
    if parts[0] in (".cns-local", ".eos-local"):
        if len(parts) < 3 or parts[1] not in ("streams", "private"):
            return True
        if len(parts) >= 3 and parts[1] in _FORBIDDEN_EOS_LOCAL_SUBDIRS:
            return True
        if parts[-1].startswith(("recall", "usage_ledger", "finops_", "otlp", "verify_receipts")):
            return True
    for meta_name in ("_cns", "_eos"):
        if meta_name in parts:
            cns_idx = parts.index(meta_name)
            if cns_idx + 1 < len(parts) and parts[cns_idx + 1] == "generated":
                return True
    return False


def _safe_rel_posix(
    path: Path,
    repo_root: Path,
    *,
    real_root: Path | None = None,
) -> str | None:
    try:
        rr = real_root if real_root is not None else Path(os.path.realpath(str(repo_root)))
        real_p = Path(os.path.realpath(str(path)))
        return real_p.relative_to(rr).as_posix()
    except (OSError, ValueError):
        return None


def _is_safe_indexable_file(
    path: Path,
    repo_root: Path,
    *,
    real_root: Path | None = None,
    verified_dirs: set[Path] | None = None,
) -> tuple[bool, str]:
    if os.path.islink(str(path)) or path.is_symlink() or not path.is_file():
        return False, ""
    parent = path.parent
    try:
        if verified_dirs is not None and parent in verified_dirs:
            rr = real_root if real_root is not None else Path(os.path.realpath(str(repo_root)))
            real_p = Path(os.path.realpath(str(path)))
            if not (real_p == rr or real_p.is_relative_to(rr)):
                return False, ""
            rel = real_p.relative_to(rr).as_posix()
        else:
            _assert_no_symlink_or_escape(path, boundary_root=repo_root, label=path.name)
            if verified_dirs is not None:
                verified_dirs.add(parent)
            rel = _safe_rel_posix(path, repo_root, real_root=real_root)
    except (RecallSecurityError, OSError, ValueError):
        return False, ""
    if not rel:
        return False, ""
    if _is_forbidden_recall_rel(rel, allow_private_stream_md=True):
        return False, ""
    return True, rel


def format_chunk_contextual_header(
    doc: dict[str, Any] | Any,
    *,
    chunk_title: str = "",
) -> str:
    """Build a deterministic `$0` contextual header ``[kind · epic/card · status · section]``.

    Strictly reads fields from ``doc`` alone (within its existing public/private
    partition) so private identifiers can never leak into public ``doc_chunks``.
    """
    if isinstance(doc, dict):
        kind_raw = str(doc.get("kind") or "doc").strip() or "doc"
        epic_id = str(doc.get("epic_id") or "").strip()
        card_id = str(doc.get("card_id") or "").strip()
        status_raw = str(doc.get("status") or "active").strip() or "active"
        doc_title = str(doc.get("title") or "").strip()
        rel_path = str(doc.get("rel_path") or doc.get("doc_id") or "").strip()
    else:
        kind_raw = str(getattr(doc, "kind", None) or "doc").strip() or "doc"
        epic_id = str(getattr(doc, "epic_id", None) or "").strip()
        card_id = str(getattr(doc, "card_id", None) or "").strip()
        status_raw = str(getattr(doc, "status", None) or "active").strip() or "active"
        doc_title = str(getattr(doc, "title", None) or "").strip()
        rel_path = str(getattr(doc, "rel_path", None) or getattr(doc, "doc_id", None) or "").strip()

    if epic_id and card_id:
        ref_part = f"{epic_id}/{card_id}"
    elif card_id:
        ref_part = card_id
    elif epic_id:
        ref_part = epic_id
    else:
        ref_part = rel_path or "doc"

    clean_chunk_title = str(chunk_title or "").strip()
    if " · " in clean_chunk_title:
        section_part = clean_chunk_title.split(" · ", 1)[1].strip() or clean_chunk_title
    elif clean_chunk_title and clean_chunk_title != doc_title:
        section_part = clean_chunk_title
    elif doc_title:
        section_part = doc_title
    else:
        section_part = "body"

    def _clean_part(val: str) -> str:
        return " ".join(val.replace("[", "(").replace("]", ")").split())[:120]

    return (
        f"[{_clean_part(kind_raw)} · {_clean_part(ref_part)} "
        f"· {_clean_part(status_raw)} · {_clean_part(section_part)}]"
    )


def _chunk_document_text(
    title: str,
    body: str,
    *,
    target_chars: int = CHUNK_TARGET_CHARS,
    max_chunks: int = MAX_DOC_CHUNKS,
) -> list[tuple[str, str]]:
    """Split markdown document body into bounded semantic chunks ``(chunk_title, chunk_body)``."""
    clean_title = str(title or "").strip()
    clean_body = str(body or "").strip()
    if not clean_body:
        return [(clean_title, clean_title)]

    sections: list[tuple[str, str]] = []
    cur_heading = clean_title
    cur_lines: list[str] = []
    for line in clean_body.splitlines():
        stripped = line.strip()
        if re.match(r"^#{1,6}\s+\S", stripped):
            if cur_lines:
                txt = "\n".join(cur_lines).strip()
                if txt:
                    sections.append((cur_heading, txt))
                cur_lines = []
            heading_txt = re.sub(r"^#{1,6}\s+", "", stripped).strip()
            cur_heading = f"{clean_title} · {heading_txt}" if clean_title and heading_txt != clean_title else (heading_txt or clean_title)
        else:
            cur_lines.append(line)
    if cur_lines:
        txt = "\n".join(cur_lines).strip()
        if txt:
            sections.append((cur_heading, txt))
    if not sections:
        sections = [(clean_title, clean_body)]

    chunks: list[tuple[str, str]] = []
    for sec_title, sec_text in sections:
        if len(sec_text) <= target_chars:
            chunks.append((sec_title, sec_text))
            if len(chunks) >= max_chunks:
                break
            continue
        paras = [p.strip() for p in re.split(r"\n\s*\n", sec_text) if p.strip()]
        buf = ""
        for para in paras:
            if len(para) > target_chars:
                if buf:
                    chunks.append((sec_title, buf))
                    buf = ""
                    if len(chunks) >= max_chunks:
                        break
                for start in range(0, len(para), target_chars):
                    chunks.append((sec_title, para[start : start + target_chars]))
                    if len(chunks) >= max_chunks:
                        break
                if len(chunks) >= max_chunks:
                    break
            elif not buf:
                buf = para
            elif len(buf) + 2 + len(para) <= target_chars:
                buf = f"{buf}\n\n{para}"
            else:
                chunks.append((sec_title, buf))
                buf = para
                if len(chunks) >= max_chunks:
                    break
        if buf and len(chunks) < max_chunks:
            chunks.append((sec_title, buf))
        if len(chunks) >= max_chunks:
            break

    return chunks or [(clean_title, clean_body[:target_chars])]


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _discover_all_epics(repo_root: Path) -> list[epic_mod.Epic]:
    root = _resolve_repo_root(repo_root)
    epics: list[epic_mod.Epic] = []
    seen: set[Path] = set()

    def _try_add(ep_dir: Path) -> None:
        if os.path.islink(str(ep_dir)) or ep_dir.is_symlink() or not ep_dir.is_dir():
            return
        try:
            _assert_no_symlink_or_escape(ep_dir, boundary_root=root, label=ep_dir.name)
            res = Path(os.path.realpath(str(ep_dir)))
        except (OSError, RecallSecurityError):
            return
        if res in seen:
            return
        if not any((res / m / "work").is_dir() for m in ("_cns", "_eos")):
            return
        try:
            ep = epic_mod.load_epic(res)
            seen.add(res)
            epics.append(ep)
        except Exception:  # noqa: BLE001
            return

    if any((root / m / "work").is_dir() for m in ("_cns", "_eos")):
        _try_add(root)

    try:
        for ep in epic_mod._iter_repo_epics_for_board(root):
            _try_add(ep.root)
    except Exception:  # noqa: BLE001
        pass

    try:
        _priv_names, _priv_rels, priv_dirs = cns_mcp._collect_private_epic_scope(root)
        for pdir in priv_dirs:
            _try_add(pdir)
    except Exception:  # noqa: BLE001
        pass

    try:
        for bound_ep_dir, _bound_mid in epic_mod._discover_bound_mount_epics(root):
            res_b = bound_ep_dir.resolve()
            if res_b in seen:
                continue
            try:
                ep_b = epic_mod.load_epic(res_b, repo_root=root)
                seen.add(res_b)
                epics.append(ep_b)
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass

    return epics


def _is_private_or_repo_private_visibility(vis_raw: Any) -> bool:
    """Return True for ``private``, ``local_private``, ``repo_private``, or ``tracked``."""
    return str(vis_raw or "").strip().lower() in ("private", "local_private", "repo_private", "tracked")


def _is_private_companion_ref(
    raw_ref: Any,
    *,
    priv_epics: set[str],
    priv_uids: set[str],
    priv_prefixes: list[str],
) -> bool:
    """Return True if ``raw_ref`` names a private epic, private card UID, or private path."""
    s = str(raw_ref or "").strip()
    if not s:
        return False
    norm = s.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    low = norm.lower()
    if (
        ".cns-local/" in low
        or low.startswith(".cns-local")
        or ".eos-local/" in low
        or low.startswith(".eos-local")
        or "internal/private/" in low
        or low.startswith("internal/private")
        or "internal/founder-private/" in low
        or low.startswith("internal/founder-private")
    ):
        return True
    for pfx in priv_prefixes:
        p = str(pfx or "").strip().replace("\\", "/").strip("/")
        if not p:
            continue
        if norm == p or norm.startswith(p + "/") or f"/{p}/" in f"/{norm}/":
            return True
    if s in priv_uids or s in priv_epics:
        return True
    if "/" in s:
        ep_part = s.split("/", 1)[0].strip()
        if ep_part in priv_epics:
            return True
    return False


def _collect_private_scope(repo_root: Path) -> tuple[dict[str, Any], set[str], list[str], set[Path], list[dict[str, Any]]]:
    root = _resolve_repo_root(repo_root)
    policy = cns_privacy.load_privacy_policy(root)
    all_streams = list(cns_privacy._load_all_configured_streams(root))
    try:
        priv_names, priv_rels, priv_dirs_list = cns_mcp._collect_private_epic_scope(root)
    except Exception:  # noqa: BLE001
        priv_names, priv_rels, priv_dirs_list = set(), [], []
    priv_dirs = {Path(os.path.realpath(str(p))) for p in priv_dirs_list}
    # cns_mcp._collect_private_epic_scope does not account for storage.default_scope /
    # mount-inherited isolated scopes when classifying tags:[crm] epics, which can add
    # an isolated repo_private epic into priv_names/priv_rels/priv_dirs and falsely
    # collide into _SCOPE_CONFLICT. Exclude only epics whose mount/EPIC.md/sidecar
    # scope is unambiguously isolated and that are not under a local_private path or
    # local_private stream.
    out_names = set(priv_names)
    out_rels = list(priv_rels)
    out_dirs = set(priv_dirs)
    if out_dirs:
        try:
            _sc_reg, _sc_prov, _sc_map, _is_gp, _sc_ok = _open_local_scope_lookup_for_indexer(root)
            if _sc_ok and _sc_reg is not None:
                _core = (
                    cns_storage.SCOPE_PUBLIC,
                    cns_storage.SCOPE_REPO_PRIVATE,
                    cns_storage.SCOPE_LOCAL_PRIVATE,
                )
                _priv_root_norm = cns_board.normalize_owned_path(
                    str(policy.get("private_storage_root") or cns_privacy.DEFAULT_PRIVATE_STORAGE_ROOT)
                )
                _lp_prefixes = [
                    p
                    for p in (
                        _priv_root_norm,
                        ".cns-local/streams",
                        ".cns-local/private",
                        ".eos-local/streams",
                        ".eos-local/private",
                        "internal/founder-private",
                    )
                    if p
                ]
                _real_root = Path(os.path.realpath(str(root)))
                _priv_stream_floors = _compile_non_public_stream_floors(_real_root, all_streams)
                _iso_rels: set[str] = set()
                _iso_names: set[str] = set()
                _iso_dirs: set[Path] = set()
                for _ep_d in list(out_dirs):
                    try:
                        _ep_rel = _ep_d.relative_to(_real_root).as_posix()
                    except ValueError:
                        continue
                    _ep_rel_norm = cns_board.normalize_owned_path(_ep_rel)
                    if _is_local_private_rel_posix(_ep_rel_norm) or any(
                        _ep_rel_norm == p or _ep_rel_norm.startswith(p + "/") for p in _lp_prefixes
                    ):
                        continue
                    _owning_st = cns_privacy._resolve_stream_for_epic(_ep_d, _real_root, all_streams)
                    _st_vis = str(
                        (_owning_st or {}).get("_normalized_visibility")
                        or (_owning_st or {}).get("visibility")
                        or ""
                    ).strip().lower()
                    if cns_privacy._is_truthy_private_flag((_owning_st or {}).get("private")) or _st_vis in ("private", "local_private"):
                        continue
                    if cns_privacy.is_epic_in_private_stream(
                        _real_root, _ep_d, policy=policy, configured_streams=all_streams
                    ):
                        continue
                    _ep_side_sc = _sidecar_scope_for_epic(_ep_rel, _sc_map) if _is_gp else None
                    _ep_st_sc = _stream_floor_for_targets(_ep_d, _priv_stream_floors)
                    _ep_fm_sc = _epic_frontmatter_and_mount_scope(
                        _real_root,
                        _ep_d,
                        registry=_sc_reg,
                        policy=policy,
                        stream_scope_floor=_ep_st_sc,
                        sidecar_scope_floor=_ep_side_sc,
                    )
                    _eff_ep_sc = _clamp_many_scopes_or_none(_ep_st_sc, _ep_fm_sc, _ep_side_sc)
                    if (
                        _eff_ep_sc
                        and _eff_ep_sc != _SCOPE_CONFLICT
                        and _eff_ep_sc not in _core
                        and cns_storage.is_valid_scope_id(_eff_ep_sc)
                    ):
                        _iso_dirs.add(_ep_d)
                        _iso_rels.add(_ep_rel_norm)
                        _iso_names.add(_ep_d.name)
                        _iso_names.add(cns_config.epic_display_name(_ep_d))
                if _iso_dirs:
                    out_dirs -= _iso_dirs
                    out_names -= _iso_names
                    out_rels = [
                        r for r in out_rels if cns_board.normalize_owned_path(str(r)) not in _iso_rels
                    ]
        except Exception:  # noqa: BLE001 — fail closed: retain original private scope sets
            pass
    return policy, out_names, out_rels, out_dirs, all_streams


def _rel_matches_private_prefixes(rel_path: str, priv_prefixes: list[str], policy: dict[str, Any]) -> bool:
    norm = cns_board.normalize_owned_path(rel_path)
    if not norm:
        return False
    priv_storage = cns_board.normalize_owned_path(
        str(policy.get("private_storage_root") or cns_privacy.DEFAULT_PRIVATE_STORAGE_ROOT)
    )
    all_prefixes = list(priv_prefixes) + [priv_storage, ".cns-local/streams", ".cns-local/private", ".eos-local/streams", ".eos-local/private", "internal/founder-private"]
    for pref in all_prefixes:
        p = cns_board.normalize_owned_path(pref)
        if not p:
            continue
        if norm == p or norm.startswith(p + "/"):
            return True
    return False


def _extract_md_frontmatter_and_heading(path: Path) -> tuple[dict[str, Any], str, str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}, "", ""
    fm_text, body, _n = epic_mod.split_front_matter(text)
    meta: dict[str, Any] = {}
    if fm_text:
        try:
            loaded = cns_config.yaml_safe_load(fm_text)
            if isinstance(loaded, dict):
                meta = {str(k): epic_mod.norm_value(v) for k, v in loaded.items()}
        except Exception:  # noqa: BLE001
            meta = {}
    title = str(meta.get("title") or "").strip()
    if not title:
        for line in body.splitlines():
            s = line.strip()
            if s.startswith("# "):
                title = s[2:].strip()
                break
    return meta, title or path.stem, text


def _extract_rel_list(meta: dict[str, Any], key: str) -> list[str]:
    """Extract a list of non-empty string references from card/doc frontmatter."""
    val = meta.get(key)
    if isinstance(val, list):
        return [str(x).strip() for x in val if x is not None and str(x).strip()]
    if isinstance(val, str):
        clean = val.strip()
        if not clean:
            return []
        return [clean]
    return []


def _normalize_mount_ns(
    raw: Any,
    default: tuple[str, str] = (cns_storage.DEFAULT_BACKEND, cns_storage.DEFAULT_MOUNT),
) -> tuple[str, str]:
    """Normalize a mount namespace descriptor into a canonical ``(backend, mount)`` pair."""
    if isinstance(raw, tuple) and len(raw) == 2:
        return (str(raw[0] or default[0]), str(raw[1] or default[1]))
    if isinstance(raw, cns_storage.ObjRef):
        return (raw.backend, raw.mount)
    if isinstance(raw, str) and raw.strip():
        s = raw.strip()
        if "://" in s:
            try:
                ref = cns_storage.ObjRef.from_uri(s)
                return (ref.backend, ref.mount)
            except cns_storage.InvalidObjRefError:
                return (default[0], s)
        if "/" in s:
            b, m = s.split("/", 1)
            return (b or default[0], m or default[1])
        if ":" in s:
            b, m = s.split(":", 1)
            return (b or default[0], m or default[1])
        return (default[0], s)
    return default


def _build_owns_paths_edges_bucketed(
    filtered_owns: Sequence[tuple[str, list[str]] | tuple[str, list[str], Any]],
    add_edge: Any,
    *,
    max_bucket_degree: int = MAX_PATH_BUCKET_DEGREE,
    mount_namespaces: Mapping[str, Any] | None = None,
    default_mount_ns: tuple[str, str] = (cns_storage.DEFAULT_BACKEND, cns_storage.DEFAULT_MOUNT),
) -> None:
    """Build mount-namespaced ``owns_paths`` edges in O(N) time using inverted path buckets.

    Buckets are keyed strictly by ``((backend, mount), path_key)`` so identical
    relative paths (e.g. ``src/app.py``) on separate mounts NEVER create false
    cross-silo edges.
    """
    if len(filtered_owns) < 2:
        return
    exact_buckets: dict[tuple[tuple[str, str], str], list[str]] = {}
    dir_owner_buckets: dict[tuple[tuple[str, str], str], list[tuple[str, str]]] = {}
    parent_dir_buckets: dict[tuple[tuple[str, str], str], list[str]] = {}
    doc_concrete_paths: list[tuple[tuple[str, str], str, str]] = []

    def _has_glob(pat: str) -> bool:
        return any(ch in pat for ch in ("*", "?", "[", "]"))

    def _static_prefix(pat: str) -> str:
        parts: list[str] = []
        for seg in pat.split("/"):
            if _has_glob(seg):
                break
            if seg:
                parts.append(seg)
        return "/".join(parts)

    ci = sys.platform == "darwin"
    for entry in filtered_owns:
        if len(entry) >= 3:
            doc_id, opaths, raw_ns = entry[0], entry[1], entry[2]
            mount_ns = _normalize_mount_ns(raw_ns, default=default_mount_ns)
        else:
            doc_id, opaths = entry[0], entry[1]
            if mount_namespaces and doc_id in mount_namespaces:
                mount_ns = _normalize_mount_ns(mount_namespaces[doc_id], default=default_mount_ns)
            else:
                mount_ns = _normalize_mount_ns(default_mount_ns, default=default_mount_ns)
        for raw_p in opaths:
            p = raw_p.lower() if ci else raw_p
            if not p or p in (".", "*", "**"):
                continue
            exact_buckets.setdefault((mount_ns, p), []).append(doc_id)
            is_glob = _has_glob(p)
            base_seg = p.rsplit("/", 1)[-1]
            is_dir_owner = is_glob or ("." not in base_seg)
            if is_dir_owner:
                pref = _static_prefix(p[:-3] if p.endswith("/**") else p)
                if pref:
                    dir_owner_buckets.setdefault((mount_ns, pref), []).append((doc_id, raw_p))
                target_for_parent = pref or p
                if "/" in target_for_parent:
                    parent = target_for_parent.rsplit("/", 1)[0]
                    if parent:
                        parent_dir_buckets.setdefault((mount_ns, parent), []).append(doc_id)
            else:
                doc_concrete_paths.append((mount_ns, doc_id, raw_p))
                if "/" in p:
                    parent = p.rsplit("/", 1)[0]
                    if parent:
                        parent_dir_buckets.setdefault((mount_ns, parent), []).append(doc_id)

    def _connect_bucket(doc_ids: list[str], weight: float) -> None:
        uniq = list(dict.fromkeys(doc_ids))
        n = len(uniq)
        if n < 2:
            return
        if n <= max_bucket_degree:
            for i in range(n):
                u = uniq[i]
                for j in range(i + 1, n):
                    add_edge(u, uniq[j], "owns_paths", weight)
            return
        # Cap large bucket degree so shared directories like tests/ remain strictly O(N).
        half_deg = max(1, min(max_bucket_degree // 2, 4))
        for i in range(n):
            u = uniq[i]
            for step in range(1, half_deg + 1):
                v = uniq[(i + step) % n]
                if u != v:
                    a, b = (u, v) if u < v else (v, u)
                    add_edge(a, b, "owns_paths", weight)

    exact_weight = RELATION_WEIGHTS["owns_paths"]
    parent_weight = round(exact_weight * 0.75, 4)
    for docs_in_bucket in exact_buckets.values():
        _connect_bucket(docs_in_bucket, exact_weight)

    owner_fanout: dict[str, int] = {}
    if dir_owner_buckets:
        for mount_ns, doc_id, raw_p in doc_concrete_paths:
            p = raw_p.lower() if ci else raw_p
            parts = p.split("/")
            for depth in range(len(parts) - 1, 0, -1):
                anc = "/".join(parts[:depth])
                owners = dir_owner_buckets.get((mount_ns, anc))
                if not owners:
                    continue
                for owner_doc, owner_pat in owners[:max_bucket_degree]:
                    if owner_doc == doc_id:
                        continue
                    cnt = owner_fanout.get(owner_doc, 0)
                    if cnt >= max_bucket_degree:
                        continue
                    if cns_board.paths_overlap(owner_pat, raw_p):
                        a, b = (owner_doc, doc_id) if owner_doc < doc_id else (doc_id, owner_doc)
                        add_edge(a, b, "owns_paths", exact_weight)
                        owner_fanout[owner_doc] = cnt + 1

    for docs_in_parent in parent_dir_buckets.values():
        _connect_bucket(docs_in_parent, parent_weight)


def _epic_private_flag(
    root: Path,
    ep_root: Path,
    epic_id: str,
    *,
    policy: dict[str, Any],
    all_streams: list[dict[str, Any]],
    priv_names: set[str],
    priv_dirs: set[Path],
) -> tuple[bool, dict[str, Any] | None]:
    """Return ``(is_private, owning_stream)`` for one epic (single source of truth for recall + card index)."""
    ep_real = Path(os.path.realpath(str(ep_root)))
    owning_stream = cns_privacy._resolve_stream_for_epic(ep_root, root, all_streams)
    owning_stream_vis = str(
        (owning_stream or {}).get("_normalized_visibility") or (owning_stream or {}).get("visibility") or ""
    ).strip().lower()
    is_private = bool(
        ep_real in priv_dirs
        or epic_id in priv_names
        or _is_private_or_repo_private_visibility(owning_stream_vis)
        or cns_privacy.is_epic_in_private_stream(
            root,
            ep_root,
            policy=policy,
            configured_streams=all_streams,
        )
    )
    return is_private, owning_stream


def _epic_base_scope(
    root: Path,
    ep_root: Path,
    epic_id: str,
    *,
    ep_is_private: bool,
    owning_stream: Mapping[str, Any] | None,
    policy: dict[str, Any],
    all_streams: list[dict[str, Any]],
    priv_names: set[str],
    priv_dirs: set[Path],
) -> str:
    """Return the fail-closed base :data:`ScopeId` for an epic before floor clamping.

    Preserves ``repo_private`` when an epic's only privacy marker is an owning
    stream declared with ``visibility: repo_private`` (or ``tracked``) without
    any ``local_private`` directory, name, flag, or storage-root marker. All
    other private or unknown-private epics fail closed to ``local_private``.
    """
    if not ep_is_private:
        return cns_storage.SCOPE_PUBLIC
    ep_real = Path(os.path.realpath(str(ep_root)))
    if ep_real in priv_dirs or epic_id in priv_names:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    if cns_privacy.is_epic_in_private_stream(
        root,
        ep_root,
        policy=policy,
        configured_streams=all_streams,
    ):
        return cns_storage.SCOPE_LOCAL_PRIVATE
    if isinstance(owning_stream, Mapping) and not cns_privacy._has_explicit_local_private_flag(owning_stream):
        st_vis = str(
            owning_stream.get("_normalized_visibility") or owning_stream.get("visibility") or ""
        ).strip().lower()
        if st_vis in ("repo_private", "tracked") and not owning_stream.get("_visibility_invalid"):
            return cns_storage.SCOPE_REPO_PRIVATE
    return cns_storage.SCOPE_LOCAL_PRIVATE


def _card_private_flag(
    root: Path,
    card: Any,
    rel_path: str,
    *,
    ep_is_private: bool,
    policy: dict[str, Any],
    priv_rels: list[str],
    explicit_scope: Any = None,
) -> tuple[bool, str]:
    """Return ``(is_private, visibility)`` for one card (single source of truth for recall + card index)."""
    raw_vis = str(card.opt("visibility") or "").strip().lower()
    base_vis = raw_vis or ("private" if ep_is_private else "public")
    card_intrinsic = _clamp_monotonic_scope(
        getattr(card, "scope_id", None),
        card.meta.get("scope_id") if isinstance(getattr(card, "meta", None), dict) else None,
    )
    if explicit_scope is not None:
        card_scope_opt = _clamp_many_scopes_or_none(card_intrinsic, explicit_scope)
        if card_scope_opt is None or card_scope_opt == _SCOPE_CONFLICT:
            return True, _SCOPE_CONFLICT
        card_scope = card_scope_opt
    else:
        card_scope = card_intrinsic
    if card_scope != cns_storage.SCOPE_PUBLIC:
        if raw_vis:
            base_scope = _derive_scope_id(visibility=raw_vis, is_private=False)
            if explicit_scope is not None and _clamp_scope_with_floor_or_none(base_scope, explicit_scope) is None:
                return True, _SCOPE_CONFLICT
            eff_vis = _clamp_monotonic_scope(base_scope, card_scope)
        else:
            eff_vis = card_scope
        if eff_vis == cns_storage.SCOPE_LOCAL_PRIVATE and raw_vis in ("", "private"):
            vis_raw = "private"
        else:
            vis_raw = eff_vis
    else:
        vis_raw = base_vis
    _raw_card_vis = card.opt("visibility")
    _card_vis_iso = _is_valid_isolated_scope(_raw_card_vis)
    _card_meta_for_pol = (
        {k: v for k, v in card.meta.items() if k != "visibility"}
        if (_card_vis_iso and isinstance(getattr(card, "meta", None), dict))
        else card.meta
    )
    is_priv = bool(
        ep_is_private
        or card_scope != cns_storage.SCOPE_PUBLIC
        or _is_private_or_repo_private_visibility(vis_raw)
        or _rel_matches_private_prefixes(rel_path, priv_rels, policy)
        or cns_privacy.card_matches_private_policy(
            visibility=None if _card_vis_iso else _raw_card_vis,
            stream_id=card.opt("stream"),
            tags=card.lst("tags"),
            card_meta=_card_meta_for_pol,
            policy=policy,
            repo_root=root,
        )
    )
    return is_priv, vis_raw


def _collect_repo_corpus(repo_root: Path) -> tuple[list[dict[str, Any]], list[tuple[str, str, str, float]]]:
    """Read cards, decisions, specs, watchlists, and ledgers outside any lock."""
    root = _resolve_repo_root(repo_root)
    real_root = Path(os.path.realpath(str(root)))
    verified_dirs: set[Path] = set()
    policy, priv_names, priv_rels, priv_dirs, all_streams = _collect_private_scope(root)
    epics = _discover_all_epics(root)
    mirror_by_sha, mirror_by_uid = _load_verify_receipts_mirror_for_recall(root)

    docs_by_id: dict[str, dict[str, Any]] = {}
    card_lookup: dict[tuple[str, str], str] = {}
    card_id_global: dict[str, list[str]] = {}
    decision_lookup: dict[tuple[str, str], str] = {}
    decision_id_global: dict[str, list[str]] = {}
    spec_lookup: dict[str, str] = {}
    card_edges_pending: list[tuple[str, str, dict[str, Any]]] = []
    decision_edges_pending: list[tuple[str, str, list[str], list[str]]] = []
    card_owns_paths: list[tuple[str, list[str]]] = []
    edges: dict[tuple[str, str, str], float] = {}

    def _add_edge(src: str, dst: str, rel: str, weight: float) -> None:
        if not src or not dst or src == dst:
            return
        key = (src, dst, rel)
        prev = edges.get(key)
        if prev is None or weight > prev:
            edges[key] = weight

    epic_by_rel: list[tuple[str, str, bool, str | None, str]] = []
    _scope_reg, _scope_prov, _scope_map, _is_gp_scope, _sidecar_ok = _open_local_scope_lookup_for_indexer(root)
    _corpus_stream_floors = _compile_non_public_stream_floors(root, all_streams)

    for ep in epics:
        ep_real = Path(os.path.realpath(str(ep.root)))
        epic_id = ep.name
        ep_is_private, _owning_stream = _epic_private_flag(
            root,
            ep.root,
            epic_id,
            policy=policy,
            all_streams=all_streams,
            priv_names=priv_names,
            priv_dirs=priv_dirs,
        )
        ep_rel = _safe_rel_posix(ep_real, root, real_root=real_root) or epic_id
        _ep_meta_name = ep.eos.name if hasattr(ep, "eos") else None
        _ep_sidecar_scope: str | None = (
            cns_storage.SCOPE_LOCAL_PRIVATE
            if not _sidecar_ok
            else _sidecar_scope_for_epic(ep_rel, _scope_map, ep_meta_dir_name=_ep_meta_name)
        )
        _ep_stream_floor = _stream_floor_for_targets(ep.root, _corpus_stream_floors)
        if _ep_stream_floor == _SCOPE_CONFLICT:
            epic_by_rel.append((ep_rel, epic_id, True, _ep_sidecar_scope, _SCOPE_CONFLICT))
            continue
        _ep_fm_mount_scope = _epic_frontmatter_and_mount_scope(
            root,
            ep.root,
            ep_meta_dir_name=_ep_meta_name,
            registry=_scope_reg,
            policy=policy,
            stream_scope_floor=_ep_stream_floor,
            sidecar_scope_floor=_ep_sidecar_scope,
        )
        _ep_base_scope = _epic_base_scope(
            root,
            ep.root,
            epic_id,
            ep_is_private=ep_is_private,
            owning_stream=_owning_stream,
            policy=policy,
            all_streams=all_streams,
            priv_names=priv_names,
            priv_dirs=priv_dirs,
        )
        _ep_scope_id = _clamp_many_scopes_or_none(
            _ep_base_scope,
            _ep_stream_floor,
            _ep_fm_mount_scope,
            _ep_sidecar_scope,
        )
        _ep_is_local_private = bool(
            _ep_base_scope == cns_storage.SCOPE_LOCAL_PRIVATE
            or _ep_scope_id == cns_storage.SCOPE_LOCAL_PRIVATE
        )
        if _ep_scope_id is None or _ep_scope_id == _SCOPE_CONFLICT:
            epic_by_rel.append((ep_rel, epic_id, ep_is_private, _ep_sidecar_scope, _SCOPE_CONFLICT))
            continue
        epic_by_rel.append((ep_rel, epic_id, ep_is_private, _ep_sidecar_scope, _ep_scope_id))

        cards, _errs, extras = streams_mod._load_cards_cached(ep, epic_mod)
        for cid, card in cards.items():
            _locked_scope: str | None = None
            _orig_card_scope: str | None = getattr(card, "scope_id", None)
            if getattr(card, "read_state", "readable") == "locked" and getattr(card, "path", None) is not None:
                _locked_scope = _extract_locked_local_scope_for_indexer(root, card.path, registry=_scope_reg)
                if _locked_scope is not None:
                    _idx_viewer = cns_storage.ViewerContext.create(
                        visible=frozenset({_locked_scope}),
                        viewer_id="local_indexer",
                    )
                    card = epic_mod.parse_card(card.path, viewer=_idx_viewer)
                    try:
                        _ltxt, _ = streams_mod._safe_read_text(card.path, viewer=_idx_viewer, repo_root=root)
                        extras[cid] = (0, 0, _ltxt)
                    except Exception:
                        pass
            if getattr(card, "error", None):
                continue
            _card_ref = getattr(card, "ref", None)
            _is_non_default_mount_card = bool(
                _card_ref is not None
                and getattr(_card_ref, "mount", cns_storage.DEFAULT_MOUNT) != cns_storage.DEFAULT_MOUNT
            )
            if _is_non_default_mount_card:
                rel_path = str(_card_ref.logical_key).replace("\\", "/").lstrip("/")
                if card.path is not None and card.path.is_file():
                    ok_p, safe_rel = _is_safe_indexable_file(
                        card.path,
                        root,
                        real_root=real_root,
                        verified_dirs=verified_dirs,
                    )
                    if ok_p and safe_rel:
                        rel_path = safe_rel
                    try:
                        st = card.path.stat()
                        mtime_ns = int(st.st_mtime_ns)
                        fallback_epoch = st.st_mtime
                    except OSError:
                        mtime_ns = 0
                        fallback_epoch = 0.0
                else:
                    mtime_ns = 0
                    fallback_epoch = 0.0
                raw_text = ""
                if cid in extras and isinstance(extras[cid], tuple) and len(extras[cid]) >= 3:
                    raw_text = str(extras[cid][2] or "")
                if not raw_text and _scope_reg is not None and _scope_reg.has_mount(_card_ref.mount):
                    try:
                        _m_reg_rc = _scope_reg.get_mount(_card_ref.mount)
                        _rc_v = cns_storage.ViewerContext.create(
                            "local_indexer",
                            visible=frozenset(cns_storage.CORE_SCOPE_TIERS) | {_m_reg_rc.default_scope},
                        )
                        _rc_read = _m_reg_rc.provider.read(_card_ref, viewer=_rc_v)
                        if isinstance(_rc_read, cns_storage.Readable):
                            raw_text = _rc_read.as_text()
                    except Exception:  # noqa: BLE001
                        raw_text = ""
                if not raw_text:
                    continue
                _sidecar_scope = (
                    cns_storage.SCOPE_LOCAL_PRIVATE
                    if not _sidecar_ok
                    else (_scope_map.get(rel_path) if _is_gp_scope else None)
                )
                _card_mount_scope = (
                    _scope_reg.get_mount(_card_ref.mount).default_scope
                    if (_scope_reg is not None and _scope_reg.has_mount(_card_ref.mount))
                    else None
                )
            else:
                if card.path is None:
                    continue
                ok, rel_path = _is_safe_indexable_file(
                    card.path,
                    root,
                    real_root=real_root,
                    verified_dirs=verified_dirs,
                )
                if not ok:
                    continue
                try:
                    st = card.path.stat()
                    mtime_ns = int(st.st_mtime_ns)
                    fallback_epoch = st.st_mtime
                except OSError:
                    continue
                raw_text = ""
                if cid in extras and isinstance(extras[cid], tuple) and len(extras[cid]) >= 3:
                    raw_text = str(extras[cid][2] or "")
                if not raw_text:
                    try:
                        raw_text = card.path.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue

                _sidecar_scope = (
                    cns_storage.SCOPE_LOCAL_PRIVATE
                    if not _sidecar_ok
                    else (_scope_map.get(rel_path) if _is_gp_scope else None)
                )
                _card_mount_scope = _mount_default_scope_for_path(_scope_reg, card.path)
            _card_intrinsic_scope = _clamp_monotonic_scope(
                _orig_card_scope,
                getattr(card, "scope_id", None),
                _locked_scope,
                card.meta.get("scope_id") if isinstance(getattr(card, "meta", None), dict) else None,
            )
            _card_floor_scope = _clamp_many_scopes_or_none(
                _ep_scope_id,
                _ep_sidecar_scope,
                _sidecar_scope,
                _card_mount_scope,
            )
            if _card_floor_scope == _SCOPE_CONFLICT:
                continue
            _card_eff_scope = (
                _clamp_scope_with_floor_or_none(_card_intrinsic_scope, _card_floor_scope)
                if _card_floor_scope is not None
                else _card_intrinsic_scope
            )
            if _card_eff_scope is None:
                continue

            is_ledger = epic_mod.is_ledger_card(card, repo_root=root)
            kind = "ledger" if is_ledger else "card"
            doc_id = f"{kind}:{epic_id}/{card.id}"
            is_priv, vis_raw = _card_private_flag(
                root,
                card,
                rel_path,
                ep_is_private=ep_is_private,
                policy=policy,
                priv_rels=priv_rels,
                explicit_scope=_card_eff_scope,
            )
            if vis_raw == _SCOPE_CONFLICT:
                continue
            standing_val = 1 if str(card.meta.get("standing") or "").strip().lower() in ("true", "yes", "1") else 0
            updated_raw = (
                card.opt("updated")
                or card.opt("completed")
                or card.opt("started")
                or card.opt("created")
            )
            updated_epoch = _parse_epoch(updated_raw, fallback_epoch=fallback_epoch)
            tags = card.lst("tags")
            owns_paths = cns_board.normalize_owned_paths(card.lst("owns_paths"))
            deps = _extract_rel_list(card.meta, "depends_on")
            dec_refs = _extract_rel_list(card.meta, "decisions")
            spec_refs = _extract_rel_list(card.meta, "spec")
            supersedes_refs = _extract_rel_list(card.meta, "supersedes")
            superseded_by_refs = _extract_rel_list(card.meta, "superseded_by")
            supports_refs = _extract_rel_list(card.meta, "supports")
            derives_from_refs = _extract_rel_list(card.meta, "derives_from")
            refutes_refs = _extract_rel_list(card.meta, "refutes")
            contradicts_refs = _extract_rel_list(card.meta, "contradicts")
            governs_refs = _extract_rel_list(card.meta, "governs")

            promoted_raw = card.meta.get("promoted_from")
            promoted_refs = (
                [str(x) for x in promoted_raw if x]
                if isinstance(promoted_raw, list)
                else ([str(promoted_raw)] if promoted_raw else [])
            )
            if card.opt("moved_to"):
                promoted_refs.append(str(card.opt("moved_to")))

            meta_tokens = " ".join(
                str(x)
                for x in [
                    epic_id,
                    card.id,
                    card.status,
                    card.stage,
                    card.opt("lane") or "",
                    card.opt("stream") or "",
                    card.opt("owner") or "",
                    card.opt("created_by") or "",
                    " ".join(tags),
                    " ".join(owns_paths),
                    " ".join(deps),
                    " ".join(dec_refs),
                    " ".join(spec_refs),
                    " ".join(promoted_refs),
                    " ".join(supersedes_refs),
                    " ".join(superseded_by_refs),
                    " ".join(supports_refs),
                    " ".join(derives_from_refs),
                    " ".join(refutes_refs),
                    " ".join(contradicts_refs),
                    " ".join(governs_refs),
                ]
                if x
            )
            card_norm_meta = dict(card.meta)
            card_norm_meta["status"] = card.status or card_norm_meta.get("status")
            card_review_status = cns_review.normalize_review_status(card_norm_meta)
            card_reviewed_by = (
                str(card.opt("reviewed_by") or "").strip() if card_review_status == "reviewed" else ""
            )
            card_reviewed_at = (
                str(card.opt("reviewed_at") or "").strip() if card_review_status == "reviewed" else ""
            )
            card_author = str(card.opt("author") or card.opt("created_by") or card.opt("owner") or "").strip()
            card_prov = derive_provenance_tier(
                meta=card.meta,
                review_status=card_review_status,
                mirror_by_sha=mirror_by_sha,
                mirror_by_uid=mirror_by_uid,
                uid=f"{epic_id}/{card.id}",
                epic_id=epic_id,
                card_id=card.id,
                root=root,
                ep_root=ep.root,
            )
            _card_raw_fm_scope: str | None = None
            if raw_text.lstrip("\ufeff").startswith("---"):
                try:
                    import cns_storage_git as _cs_git_card  # noqa: PLC0415

                    _card_raw_fm_scope = _cs_git_card._infer_front_matter_scope(
                        rel_path,
                        raw_text.encode("utf-8", errors="ignore"),
                    )
                except Exception:  # noqa: BLE001
                    _card_raw_fm_scope = cns_storage.SCOPE_LOCAL_PRIVATE
            _card_final_intrinsic = _clamp_monotonic_scope(
                _derive_scope_id(
                    explicit_scope=card.meta.get("scope_id"),
                    visibility=vis_raw or "public",
                    is_private=bool(is_priv),
                ),
                _card_raw_fm_scope,
            )
            _card_final_scope = (
                _clamp_scope_with_floor_or_none(_card_final_intrinsic, _card_floor_scope)
                if _card_floor_scope is not None
                else _card_final_intrinsic
            )
            if _card_final_scope is None:
                continue
            if _card_final_scope in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE) and _meta_has_local_private_policy(
                card.meta,
                root,
                tags=tags,
                stream_id=card.opt("stream") or None,
                department=card.opt("department") or None,
                policy=policy,
            ):
                _card_final_scope = cns_storage.SCOPE_LOCAL_PRIVATE
                is_priv = True
                if vis_raw in ("", "public", "repo_private"):
                    vis_raw = cns_storage.SCOPE_LOCAL_PRIVATE
            meta_dict = {
                "author": card_author,
                "stream": str(card.opt("stream") or "").strip(),
                "tags": tags,
                "stage": card.stage,
                "owns_paths": owns_paths,
                "depends_on": deps,
                "decisions": dec_refs,
                "specs": spec_refs,
                "promoted_from": promoted_refs,
                "supersedes": supersedes_refs,
                "superseded_by": superseded_by_refs,
                "supports": supports_refs,
                "derives_from": derives_from_refs,
                "refutes": refutes_refs,
                "contradicts": contradicts_refs,
                "governs": governs_refs,
                "short_label": card.id,
                "review_status": card_review_status,
                "reviewed_by": card_reviewed_by,
                "reviewed_at": card_reviewed_at,
                "provenance_tier": card_prov["provenance_tier"],
                "has_receipt": card_prov["has_receipt"],
                "receipt_sha_valid": card_prov["receipt_sha_valid"],
                "scope_id": _card_final_scope,
            }
            docs_by_id[doc_id] = {
                "doc_id": doc_id,
                "kind": kind,
                "epic_id": epic_id,
                "card_id": card.id,
                "status": card.status or "todo",
                "visibility": vis_raw or "public",
                "is_private": 1 if is_priv else 0,
                "scope_id": meta_dict["scope_id"],
                "standing": standing_val,
                "updated_epoch": float(updated_epoch),
                "rel_path": rel_path,
                "mtime_ns": mtime_ns,
                "sha256": _sha256_text(raw_text),
                "title": card.title or card.id,
                "body": card.body or "",
                "tokens_meta": meta_tokens,
                "review_status": card_review_status,
                "reviewed_by": card_reviewed_by,
                "reviewed_at": card_reviewed_at,
                "author": card_author,
                "provenance_tier": card_prov["provenance_tier"],
                "has_receipt": 1 if card_prov["has_receipt"] else 0,
                "receipt_sha_valid": 1 if card_prov["receipt_sha_valid"] else 0,
                "meta_dict": meta_dict,
            }
            card_lookup[(epic_id, card.id)] = doc_id
            card_id_global.setdefault(card.id, []).append(doc_id)
            card_edges_pending.append((doc_id, epic_id, meta_dict))
            if owns_paths:
                card_owns_paths.append((doc_id, owns_paths))

        # Decisions in DECISIONS.md
        dec_path = ep.eos / "DECISIONS.md"
        ok_dec, dec_rel = _is_safe_indexable_file(dec_path, root, real_root=real_root, verified_dirs=verified_dirs)
        if ok_dec:
            try:
                dec_stat = dec_path.stat()
                dec_mtime_ns = int(dec_stat.st_mtime_ns)
                dec_fallback_epoch = dec_stat.st_mtime
                dec_file_text = dec_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                dec_mtime_ns = 0
                dec_fallback_epoch = 0.0
                dec_file_text = ""
            _dec_locked_sc: str | None = None
            _dec_file_fm_scope: str | None = None
            if dec_file_text.lstrip("\ufeff").startswith("---"):
                try:
                    import cns_storage_git as _cs_git_dec  # noqa: PLC0415

                    _dec_file_fm_scope = _cs_git_dec._infer_front_matter_scope(
                        dec_rel,
                        dec_file_text.encode("utf-8", errors="ignore"),
                    )
                    if _dec_file_fm_scope in (
                        None,
                        cns_storage.SCOPE_PUBLIC,
                        cns_storage.SCOPE_REPO_PRIVATE,
                    ) and _frontmatter_text_triggers_policy(
                        dec_file_text,
                        root,
                        policy=policy,
                    ):
                        _dec_file_fm_scope = cns_storage.SCOPE_LOCAL_PRIVATE
                except Exception:  # noqa: BLE001
                    _dec_file_fm_scope = cns_storage.SCOPE_LOCAL_PRIVATE
            _dec_mount_scope = _mount_default_scope_for_path(_scope_reg, dec_path)
            if _dec_mount_scope == _SCOPE_CONFLICT:
                continue
            _dec_load_sidecar = (
                cns_storage.SCOPE_LOCAL_PRIVATE
                if not _sidecar_ok
                else _clamp_many_scopes_or_none(
                    _ep_sidecar_scope,
                    _scope_map.get(dec_rel) if _is_gp_scope else None,
                )
            )
            if _dec_load_sidecar == _SCOPE_CONFLICT:
                continue
            _dec_idx_scopes = set(cns_storage.ViewerContext.local_cli().visible)
            if _ep_scope_id and _ep_scope_id != cns_storage.SCOPE_PUBLIC:
                _dec_idx_scopes.add(_ep_scope_id)
            if _dec_file_fm_scope and _dec_file_fm_scope != cns_storage.SCOPE_PUBLIC:
                _dec_idx_scopes.add(_dec_file_fm_scope)
            if _dec_load_sidecar and _dec_load_sidecar != cns_storage.SCOPE_PUBLIC:
                _dec_idx_scopes.add(_dec_load_sidecar)
            _dec_idx_viewer = cns_storage.ViewerContext.create(
                visible=frozenset(_dec_idx_scopes),
                viewer_id="local_indexer",
            )
            try:
                decisions, _dec_errs = streams_mod._load_decisions_cached(
                    ep, epic_mod, viewer=_dec_idx_viewer
                )
            except cns_storage.ArtifactLockedError as _dec_exc:
                if getattr(_dec_exc, "reason", None) == "scope_conflict":
                    decisions, _dec_errs = [], []
                else:
                    _dec_locked_sc = _extract_locked_local_scope_for_indexer(
                        root, dec_path, registry=_scope_reg
                    )
                    if _dec_locked_sc is not None:
                        _dec_idx_scopes.add(_dec_locked_sc)
                        _dec_retry_viewer = cns_storage.ViewerContext.create(
                            visible=frozenset(_dec_idx_scopes),
                            viewer_id="local_indexer",
                        )
                        try:
                            decisions, _dec_errs = streams_mod._load_decisions_cached(
                                ep, epic_mod, viewer=_dec_retry_viewer
                            )
                        except cns_storage.ArtifactLockedError:
                            decisions, _dec_errs = [], []
                    else:
                        decisions, _dec_errs = [], []
            superseded_ids: set[str] = set()
            for dec in decisions:
                for sid in dec.supersedes():
                    superseded_ids.add(sid)

            for dec in decisions:
                doc_id = f"decision:{epic_id}/{dec.id}"
                raw_status = dec.field_norm("status").strip().lower()
                if raw_status in _REJECTED_STATUSES:
                    status = raw_status
                elif dec.id in superseded_ids:
                    status = "superseded"
                elif dec.flag("standing"):
                    status = "standing"
                else:
                    status = "active"
                standing_val = 1 if dec.flag("standing") else 0
                _dec_priv_flag = any(
                    v.lower().startswith(("true", "yes", "1"))
                    for k in ("private", "is_private", "is private")
                    for v in _dec_scalar_values(dec, k)
                )
                _dec_vis_fields = [v.lower() for v in _dec_scalar_values(dec, "visibility")]
                _dec_vis_field_scopes = [
                    _derive_scope_id(explicit_scope=None, visibility=vv, is_private=False)
                    for vv in _dec_vis_fields
                ]
                _dec_vis_monotonic = (
                    _clamp_many_scopes_or_none(*_dec_vis_field_scopes)
                    if _dec_vis_field_scopes
                    else ""
                )
                if _dec_vis_monotonic == _SCOPE_CONFLICT:
                    continue
                _dec_inherited_vis = (
                    "private"
                    if (_dec_priv_flag or _ep_is_local_private)
                    else (_ep_scope_id if _ep_scope_id != cns_storage.SCOPE_PUBLIC else "public")
                )
                vis_raw = _dec_vis_monotonic or _dec_inherited_vis
                dec_tags = _dec_tags_list(dec)
                dec_streams = _dec_scalar_values(dec, "stream")
                dec_depts = _dec_scalar_values(dec, "department")
                dec_stream = dec_streams[0] if dec_streams else ""
                dec_dept = dec_depts[0] if dec_depts else ""
                dec_has_lp_policy = bool(
                    (
                        dec_tags
                        and cns_privacy.card_has_local_private_policy(
                            None, root, tags=dec_tags, policy=policy
                        )
                    )
                    or any(
                        cns_privacy.card_has_local_private_policy(
                            None, root, stream_id=st_v, policy=policy
                        )
                        for st_v in dec_streams
                    )
                    or any(
                        cns_privacy.card_has_local_private_policy(
                            None, root, department=dp_v, policy=policy
                        )
                        for dp_v in dec_depts
                    )
                    or any(
                        cns_privacy.card_has_local_private_policy(
                            {"visibility": vv}, root, policy=policy
                        )
                        for vv in _dec_vis_fields
                        if not _is_valid_isolated_scope(vv)
                    )
                )
                dec_matches_priv_policy = bool(
                    (
                        dec_tags
                        and cns_privacy.card_matches_private_policy(
                            tags=dec_tags, policy=policy, repo_root=root
                        )
                    )
                    or any(
                        cns_privacy.card_matches_private_policy(
                            stream_id=st_v, policy=policy, repo_root=root
                        )
                        for st_v in dec_streams
                    )
                    or any(
                        cns_privacy.card_matches_private_policy(
                            department=dp_v, policy=policy, repo_root=root
                        )
                        for dp_v in dec_depts
                    )
                    or any(
                        cns_privacy.card_matches_private_policy(
                            visibility=vv, policy=policy, repo_root=root
                        )
                        for vv in (_dec_vis_fields or [vis_raw])
                        if not _is_valid_isolated_scope(vv)
                    )
                )
                _dec_rel_in_priv = _rel_matches_private_prefixes(dec_rel, priv_rels, policy)
                is_priv_non_policy = bool(
                    _dec_priv_flag
                    or _ep_is_local_private
                    or vis_raw == "private"
                    or _dec_rel_in_priv
                )
                is_priv = bool(
                    is_priv_non_policy
                    or dec_has_lp_policy
                    or dec_matches_priv_policy
                )
                date_raw = (
                    dec.field_norm("date/time (ET)")
                    or dec.field_norm("date/time")
                    or dec.field_norm("date")
                    or dec.field_norm("updated")
                    or dec.field_norm("created")
                )
                updated_epoch = _parse_epoch(date_raw, fallback_epoch=dec_fallback_epoch)
                author = dec.field_norm("by").strip()
                meta_tokens = " ".join(
                    str(x)
                    for x in [
                        epic_id,
                        dec.id,
                        status,
                        author,
                        dec.field_norm("scope"),
                        dec.field_norm("source"),
                        " ".join(dec_tags),
                        " ".join(dec.supersedes()),
                        " ".join(dec.amends()),
                    ]
                    if x
                )
                dec_rs_raw = dec.field_norm("review_status").strip().strip("*_`")
                dec_rev_by_raw = dec.field_norm("reviewed_by").strip().strip("*_`")
                dec_rev_at_raw = dec.field_norm("reviewed_at").strip().strip("*_`")
                if not dec_rs_raw and dec.flag("reviewed_by_owner"):
                    dec_rs_raw = "reviewed"
                    if not dec_rev_by_raw:
                        dec_rev_by_raw = "owner"
                dec_review_status = cns_review.normalize_review_status(
                    {
                        "review_status": dec_rs_raw or None,
                        "status": status,
                        "evidence": dec.field_norm("evidence").strip(),
                    }
                )
                dec_reviewed_by = dec_rev_by_raw if dec_review_status == "reviewed" else ""
                dec_reviewed_at = dec_rev_at_raw if dec_review_status == "reviewed" else ""
                dec_prov_tier = (
                    "draft_note"
                    if dec_review_status == "draft"
                    else ("human_reviewed" if dec_review_status == "reviewed" else "unverified_claim")
                )
                _dec_sidecar_scope = (
                    cns_storage.SCOPE_LOCAL_PRIVATE
                    if not _sidecar_ok
                    else _clamp_many_scopes_or_none(
                        _ep_sidecar_scope,
                        _scope_map.get(dec_rel) if _is_gp_scope else None,
                    )
                )
                if _dec_sidecar_scope == _SCOPE_CONFLICT:
                    continue
                _dec_scope_fields = _dec_scalar_values(dec, "scope_id")
                _dec_base_scope = _derive_scope_id(
                    explicit_scope=None,
                    visibility=vis_raw,
                    is_private=bool(is_priv_non_policy),
                )
                _dec_self_scope = _clamp_many_scopes_or_none(
                    *_dec_scope_fields,
                    *_dec_vis_field_scopes,
                    cns_storage.SCOPE_LOCAL_PRIVATE if (_dec_priv_flag or _dec_rel_in_priv) else None,
                )
                if _dec_self_scope == _SCOPE_CONFLICT:
                    continue
                if (
                    _dec_self_scope is None
                    or _dec_self_scope in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE)
                ) and (dec_has_lp_policy or dec_matches_priv_policy):
                    _dec_self_scope = cns_storage.SCOPE_LOCAL_PRIVATE
                _dec_eff_scope = _clamp_many_scopes_or_none(
                    _ep_scope_id,
                    _dec_locked_sc,
                    _dec_file_fm_scope,
                    _dec_self_scope,
                    _dec_base_scope,
                    _dec_sidecar_scope,
                    _dec_mount_scope,
                )
                if _dec_eff_scope is None or _dec_eff_scope == _SCOPE_CONFLICT:
                    continue
                if _dec_eff_scope != cns_storage.SCOPE_PUBLIC:
                    is_priv = True
                    if vis_raw == "public" or _dec_eff_scope == cns_storage.SCOPE_LOCAL_PRIVATE:
                        vis_raw = _dec_eff_scope
                meta_dict = {
                    "author": author,
                    "stream": dec_stream,
                    "tags": dec_tags,
                    "visibility": vis_raw,
                    "short_label": dec.id,
                    "review_status": dec_review_status,
                    "reviewed_by": dec_reviewed_by,
                    "reviewed_at": dec_reviewed_at,
                    "provenance_tier": dec_prov_tier,
                    "has_receipt": False,
                    "receipt_sha_valid": False,
                    "scope_id": _dec_eff_scope,
                }
                docs_by_id[doc_id] = {
                    "doc_id": doc_id,
                    "kind": "decision",
                    "epic_id": epic_id,
                    "card_id": dec.id,
                    "status": status,
                    "visibility": vis_raw,
                    "is_private": 1 if is_priv else 0,
                    "scope_id": meta_dict["scope_id"],
                    "standing": standing_val,
                    "updated_epoch": float(updated_epoch),
                    "rel_path": dec_rel,
                    "mtime_ns": dec_mtime_ns,
                    "sha256": _sha256_text(dec.text or dec_file_text),
                    "title": dec.title or dec.id,
                    "body": dec.text or "",
                    "tokens_meta": meta_tokens,
                    "review_status": dec_review_status,
                    "reviewed_by": dec_reviewed_by,
                    "reviewed_at": dec_reviewed_at,
                    "author": author,
                    "provenance_tier": dec_prov_tier,
                    "has_receipt": 0,
                    "receipt_sha_valid": 0,
                    "meta_dict": meta_dict,
                }
                decision_lookup[(epic_id, dec.id)] = doc_id
                decision_id_global.setdefault(dec.id, []).append(doc_id)
                decision_edges_pending.append((doc_id, epic_id, dec.supersedes(), dec.amends()))

    # Watchlists & non-epic markdown_dir ledgers
    watchlist_rels: set[str] = set()
    ledger_md_rels: set[str] = set()
    stream_privacy_by_rel: dict[str, bool] = {}
    stream_scope_by_rel: dict[str, str] = {}

    def _record_stream_floor(norm_rel: str, s_floor: str | None) -> None:
        if s_floor is None:
            return
        prev_sf = stream_scope_by_rel.get(norm_rel)
        merged_sf = (
            _clamp_many_scopes_or_none(prev_sf, s_floor) if prev_sf is not None else s_floor
        )
        if merged_sf is not None:
            stream_scope_by_rel[norm_rel] = merged_sf

    for rel_w in (
        "specs/WATCHLIST.md",
        "notes/WATCHLIST.md",
        "WATCHLIST.md",
        "internal/notes/STANDARDS_AND_TECH_WATCHLIST.md",
    ):
        cand_w = root / rel_w
        ok_w, norm_w = _is_safe_indexable_file(cand_w, root, real_root=real_root, verified_dirs=verified_dirs)
        if ok_w:
            watchlist_rels.add(norm_w)

    for st_def in all_streams:
        s_kind = str(st_def.get("kind") or "").strip().lower()
        s_cat = str(st_def.get("category") or "").strip().lower()
        s_priv = cns_privacy._is_truthy_private_flag(st_def.get("private", False))
        s_floor = _stream_entry_scope_floor(st_def)
        for rel_s in cns_privacy._stream_paths(st_def, root):
            sp = root / rel_s
            if os.path.islink(str(sp)) or sp.is_symlink():
                continue
            if s_kind == "markdown_table" or s_cat == "watchlist" or Path(rel_s).name.upper() == "WATCHLIST.MD":
                if sp.is_file():
                    ok_s, norm_s = _is_safe_indexable_file(sp, root, real_root=real_root, verified_dirs=verified_dirs)
                    if ok_s:
                        watchlist_rels.add(norm_s)
                        stream_privacy_by_rel[norm_s] = stream_privacy_by_rel.get(norm_s, False) or s_priv
                        _record_stream_floor(norm_s, s_floor)
            elif s_kind == "markdown_dir" and sp.is_dir():
                for dirpath, dirnames, filenames in os.walk(sp, followlinks=False):
                    cur = Path(dirpath)
                    dirnames[:] = [
                        d for d in sorted(dirnames)
                        if d not in (".git", "__pycache__", "_cns", "_eos") and not (cur / d).is_symlink()
                    ]
                    for fn in sorted(filenames):
                        if not fn.lower().endswith(".md"):
                            continue
                        fp = cur / fn
                        ok_f, norm_f = _is_safe_indexable_file(fp, root, real_root=real_root, verified_dirs=verified_dirs)
                        if ok_f:
                            if fn.upper() == "WATCHLIST.MD":
                                watchlist_rels.add(norm_f)
                            else:
                                ledger_md_rels.add(norm_f)
                            stream_privacy_by_rel[norm_f] = stream_privacy_by_rel.get(norm_f, False) or s_priv
                            _record_stream_floor(norm_f, s_floor)

    def _index_markdown_doc(path: Path, rel_path: str, *, kind: str) -> None:
        doc_id = f"{kind}:{rel_path}"
        if doc_id in docs_by_id:
            return
        try:
            st = path.stat()
            mtime_ns = int(st.st_mtime_ns)
            fallback_epoch = st.st_mtime
        except OSError:
            return
        fm_meta, title, full_text = _extract_md_frontmatter_and_heading(path)
        if not full_text and not title:
            return
        owning_epic = ""
        owning_ep_rel_len = -1
        ep_priv_owner = False
        ep_sidecar_owners: list[str] = []
        ep_scope_owners: list[str] = []
        for ep_rel, ep_id, ep_priv, ep_sc, ep_scope in epic_by_rel:
            if rel_path == ep_rel or rel_path.startswith(ep_rel + "/"):
                if len(ep_rel) > owning_ep_rel_len:
                    owning_ep_rel_len = len(ep_rel)
                    owning_epic = ep_id
                if ep_priv:
                    ep_priv_owner = True
                if ep_sc:
                    ep_sidecar_owners.append(ep_sc)
                if ep_scope:
                    ep_scope_owners.append(ep_scope)
        ep_sidecar_owner: str | None = (
            _clamp_many_scopes_or_none(*ep_sidecar_owners) if ep_sidecar_owners else None
        )
        ep_scope_owner: str | None = (
            _clamp_many_scopes_or_none(*ep_scope_owners) if ep_scope_owners else None
        )
        if ep_sidecar_owner == _SCOPE_CONFLICT or ep_scope_owner == _SCOPE_CONFLICT:
            return
        vis_raw = str(fm_meta.get("visibility") or "").strip().lower()
        if not vis_raw and (fm_meta.get("private") is True or str(fm_meta.get("private") or "").lower() in ("true", "yes", "1")):
            vis_raw = "private"
        if not vis_raw:
            if stream_privacy_by_rel.get(rel_path, False) or ep_scope_owner == cns_storage.SCOPE_LOCAL_PRIVATE:
                vis_raw = "private"
            elif ep_scope_owner and ep_scope_owner != cns_storage.SCOPE_PUBLIC:
                vis_raw = ep_scope_owner
            elif ep_priv_owner:
                vis_raw = "private"
            else:
                vis_raw = "public"
        raw_tags = fm_meta.get("tags")
        tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else []
        _md_vis_iso = _is_valid_isolated_scope(vis_raw)
        _md_meta_for_pol = (
            {k: v for k, v in fm_meta.items() if k != "visibility"}
            if _md_vis_iso
            else fm_meta
        )
        _md_ep_is_lp = bool(
            ep_scope_owner == cns_storage.SCOPE_LOCAL_PRIVATE
            or (ep_priv_owner and (not ep_scope_owner or ep_scope_owner == cns_storage.SCOPE_PUBLIC))
        )
        _md_rel_in_priv = _rel_matches_private_prefixes(rel_path, priv_rels, policy)
        is_priv_non_policy = bool(
            _md_ep_is_lp
            or stream_privacy_by_rel.get(rel_path, False)
            or _is_private_or_repo_private_visibility(vis_raw)
            or _md_rel_in_priv
        )
        _md_pol_priv = bool(
            cns_privacy.card_matches_private_policy(
                visibility=None if _md_vis_iso else vis_raw,
                stream_id=str(fm_meta.get("stream") or "") or None,
                tags=tags,
                card_meta=_md_meta_for_pol,
                policy=policy,
                repo_root=root,
            )
        )
        is_priv = bool(is_priv_non_policy or _md_pol_priv)
        raw_status = str(fm_meta.get("status") or "").strip().lower()
        rel_parts = Path(rel_path).parts
        if not raw_status:
            if "COMPLETE" in rel_parts:
                raw_status = "done"
            elif "DEFERRED" in rel_parts:
                raw_status = "deferred"
            elif kind == "watchlist":
                raw_status = "waiting"
            else:
                raw_status = "active"
        updated_epoch = _parse_epoch(
            fm_meta.get("updated") or fm_meta.get("date") or fm_meta.get("created"),
            fallback_epoch=fallback_epoch,
        )
        standing_val = 1 if str(fm_meta.get("standing") or "").strip().lower() in ("true", "yes", "1") else 0
        author = str(fm_meta.get("created_by") or fm_meta.get("author") or fm_meta.get("owner") or "").strip()
        md_rels: dict[str, list[str]] = {
            rel_key: _extract_rel_list(fm_meta, rel_key)
            for rel_key in CARD_RELATION_FIELDS
        }
        md_owns = cns_board.normalize_owned_paths(_extract_rel_list(fm_meta, "owns_paths"))
        md_norm_meta = dict(fm_meta)
        md_norm_meta["status"] = raw_status
        md_review_status = cns_review.normalize_review_status(md_norm_meta)
        md_reviewed_by = (
            str(fm_meta.get("reviewed_by") or "").strip() if md_review_status == "reviewed" else ""
        )
        md_reviewed_at = (
            str(fm_meta.get("reviewed_at") or "").strip() if md_review_status == "reviewed" else ""
        )
        md_prov = derive_provenance_tier(
            meta=fm_meta,
            review_status=md_review_status,
            mirror_by_sha=mirror_by_sha,
            mirror_by_uid=mirror_by_uid,
            uid=f"{owning_epic}/{path.stem}" if owning_epic else path.stem,
            epic_id=owning_epic,
            card_id=path.stem,
            root=root,
        )
        _md_sidecar_scope = (
            cns_storage.SCOPE_LOCAL_PRIVATE
            if not _sidecar_ok
            else _clamp_many_scopes_or_none(
                ep_sidecar_owner,
                _sidecar_scope_for_rel(rel_path, _scope_map) if _is_gp_scope else None,
            )
        )
        if _md_sidecar_scope == _SCOPE_CONFLICT:
            return
        _md_mount_scope = _mount_default_scope_for_path(_scope_reg, path)
        if _md_mount_scope == _SCOPE_CONFLICT:
            return
        _md_raw_fm_scope: str | None = None
        if full_text.lstrip("\ufeff").startswith("---"):
            try:
                import cns_storage_git as _cs_git_md  # noqa: PLC0415

                _md_raw_fm_scope = _cs_git_md._infer_front_matter_scope(
                    rel_path,
                    full_text.encode("utf-8", errors="ignore"),
                )
            except Exception:  # noqa: BLE001
                _md_raw_fm_scope = cns_storage.SCOPE_LOCAL_PRIVATE
        _md_doc_scope = _clamp_monotonic_scope(
            _derive_scope_id(
                explicit_scope=fm_meta.get("scope_id"),
                visibility=vis_raw,
                is_private=bool(is_priv_non_policy),
            ),
            _md_raw_fm_scope,
        )
        _md_stream_floor = _clamp_many_scopes_or_none(
            stream_scope_by_rel.get(rel_path),
            _stream_floor_for_targets(path, _corpus_stream_floors),
        )
        if _md_stream_floor == _SCOPE_CONFLICT:
            return
        _md_floor_scope = _clamp_many_scopes_or_none(
            ep_scope_owner,
            _md_sidecar_scope,
            _md_mount_scope,
            _md_stream_floor,
            cns_storage.SCOPE_LOCAL_PRIVATE if _md_rel_in_priv else None,
        )
        if _md_floor_scope == _SCOPE_CONFLICT:
            return
        _md_eff_scope = _clamp_scope_with_floor_or_none(_md_doc_scope, _md_floor_scope)
        if _md_eff_scope is None:
            return
        if _md_eff_scope in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE) and (
            _md_pol_priv
            or _meta_has_local_private_policy(
                fm_meta,
                root,
                tags=tags,
                stream_id=str(fm_meta.get("stream") or "") or None,
                department=str(fm_meta.get("department") or "") or None,
                policy=policy,
            )
        ):
            _md_eff_scope = cns_storage.SCOPE_LOCAL_PRIVATE
        if _md_eff_scope != cns_storage.SCOPE_PUBLIC:
            is_priv = True
            if vis_raw == "public" or _md_eff_scope == cns_storage.SCOPE_LOCAL_PRIVATE:
                vis_raw = _md_eff_scope
        meta_dict = {
            "author": author,
            "stream": str(fm_meta.get("stream") or "").strip(),
            "tags": tags,
            "visibility": vis_raw,
            "owns_paths": md_owns,
            "short_label": path.stem,
            "review_status": md_review_status,
            "reviewed_by": md_reviewed_by,
            "reviewed_at": md_reviewed_at,
            "provenance_tier": md_prov["provenance_tier"],
            "has_receipt": md_prov["has_receipt"],
            "receipt_sha_valid": md_prov["receipt_sha_valid"],
            "scope_id": _md_eff_scope,
            **md_rels,
        }
        meta_tokens = " ".join(
            str(x) for x in [owning_epic, path.stem, rel_path, raw_status, author, " ".join(tags)] if x
        )
        docs_by_id[doc_id] = {
            "doc_id": doc_id,
            "kind": kind,
            "epic_id": owning_epic,
            "card_id": path.stem,
            "status": raw_status,
            "visibility": vis_raw,
            "is_private": 1 if is_priv else 0,
            "scope_id": meta_dict["scope_id"],
            "standing": standing_val,
            "updated_epoch": float(updated_epoch),
            "rel_path": rel_path,
            "mtime_ns": mtime_ns,
            "sha256": _sha256_text(full_text),
            "title": title or path.stem,
            "body": full_text,
            "tokens_meta": meta_tokens,
            "review_status": md_review_status,
            "reviewed_by": md_reviewed_by,
            "reviewed_at": md_reviewed_at,
            "author": author,
            "provenance_tier": md_prov["provenance_tier"],
            "has_receipt": 1 if md_prov["has_receipt"] else 0,
            "receipt_sha_valid": 1 if md_prov["receipt_sha_valid"] else 0,
            "meta_dict": meta_dict,
        }
        if kind == "spec":
            spec_lookup[rel_path] = doc_id
            spec_lookup.setdefault(path.stem, doc_id)
        if any(md_rels.values()):
            card_edges_pending.append((doc_id, owning_epic, meta_dict))
        if md_owns:
            card_owns_paths.append((doc_id, md_owns))

    for rel_w in sorted(watchlist_rels):
        _index_markdown_doc(root / rel_w, rel_w, kind="watchlist")
    for rel_l in sorted(ledger_md_rels - watchlist_rels):
        _index_markdown_doc(root / rel_l, rel_l, kind="ledger")

    # Specs: scan specs/**/*.md (excluding _eos and watchlist) and epic-local spec markdowns
    spec_dirs: list[Path] = []
    if (root / "specs").is_dir() and not (root / "specs").is_symlink():
        spec_dirs.append(root / "specs")
    for ep in epics:
        for cand_dir in (ep.root, ep.root / "specs"):
            if cand_dir.is_dir() and not cand_dir.is_symlink():
                spec_dirs.append(cand_dir)

    seen_spec_rels: set[str] = set()
    for base_dir in spec_dirs:
        if base_dir == root:
            for fp in sorted(base_dir.glob("*.md")):
                ok_f, rel_f = _is_safe_indexable_file(fp, root, real_root=real_root, verified_dirs=verified_dirs)
                if ok_f and rel_f not in watchlist_rels and rel_f not in ledger_md_rels and rel_f not in seen_spec_rels:
                    seen_spec_rels.add(rel_f)
                    _index_markdown_doc(fp, rel_f, kind="spec")
            continue
        for dirpath, dirnames, filenames in os.walk(base_dir, followlinks=False):
            cur = Path(dirpath)
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in (".git", "__pycache__", "_cns", "_eos", "evidence") and not (cur / d).is_symlink()
            ]
            for fn in sorted(filenames):
                if not fn.lower().endswith(".md"):
                    continue
                fp = cur / fn
                ok_f, rel_f = _is_safe_indexable_file(fp, root, real_root=real_root, verified_dirs=verified_dirs)
                if not ok_f or rel_f in watchlist_rels or rel_f in ledger_md_rels or rel_f in seen_spec_rels:
                    continue
                seen_spec_rels.add(rel_f)
                _index_markdown_doc(fp, rel_f, kind="spec")

    def _resolve_spec_ref(raw_ref: str, src_epic: str) -> str | None:
        doc_part, _sec = epic_mod.parse_spec_ref(str(raw_ref or "").strip())
        if not doc_part:
            return None
        norm_rel = cns_board.normalize_owned_path(doc_part)
        if norm_rel in spec_lookup:
            return spec_lookup[norm_rel]
        stem = Path(norm_rel).stem
        if stem in spec_lookup:
            return spec_lookup[stem]
        for k_rel, k_id in spec_lookup.items():
            if "/" in k_rel and (k_rel.endswith("/" + norm_rel) or Path(k_rel).stem.startswith(stem + "_")):
                if src_epic and src_epic in k_rel:
                    return k_id
        for k_rel, k_id in spec_lookup.items():
            if Path(k_rel).stem.startswith(stem + "_"):
                return k_id
        return None

    def _resolve_card_ref(ref: str, src_epic: str) -> str | None:
        clean = str(ref or "").strip()
        if not clean:
            return None
        ep_part = src_epic
        kind_part = ""
        if "/" in clean and not clean.lower().endswith(".md"):
            maybe_ep, rest = clean.split("/", 1)
            if (maybe_ep.strip(), rest.strip()) in card_lookup or ":" in rest or maybe_ep.strip().startswith("EPIC"):
                ep_part = maybe_ep.strip()
                clean = rest.strip()
        if ":" in clean:
            k_cand, id_cand = clean.split(":", 1)
            if k_cand.strip() in ("card", "claim", "decision", "spec", "ledger"):
                kind_part = k_cand.strip()
                clean = id_cand.strip()
        if kind_part == "decision" or re.match(r"^D-\d{8}-\d+$", clean):
            hit_dec = decision_lookup.get((ep_part, clean)) or decision_lookup.get((src_epic, clean))
            if hit_dec:
                return hit_dec
            dec_cands = decision_id_global.get(clean) or []
            if len(dec_cands) == 1:
                return dec_cands[0]
        if kind_part == "spec" or clean.lower().endswith(".md"):
            hit_spec = _resolve_spec_ref(clean, src_epic)
            if hit_spec:
                return hit_spec
        hit = card_lookup.get((ep_part, clean))
        if hit:
            return hit
        if ep_part != src_epic:
            hit = card_lookup.get((src_epic, clean))
            if hit:
                return hit
        cands = card_id_global.get(clean) or []
        return cands[0] if len(cands) == 1 else None

    # Strip private-companion metadata and references from public documents before FTS/edge indexing (PRIV-06).
    all_priv_epics: set[str] = set(priv_names)
    all_priv_uids: set[str] = set()
    for d in docs_by_id.values():
        if int(d.get("is_private", 0)) == 1:
            ep_v = str(d.get("epic_id") or "").strip()
            cid_v = str(d.get("card_id") or "").strip()
            if ep_v:
                all_priv_epics.add(ep_v)
            if ep_v and cid_v:
                all_priv_uids.add(f"{ep_v}/{cid_v}")

    _rel_list_keys = (
        "owns_paths",
        "depends_on",
        "decisions",
        "specs",
        "promoted_from",
        "supersedes",
        "superseded_by",
        "supports",
        "derives_from",
        "refutes",
        "contradicts",
        "governs",
    )
    for d in docs_by_id.values():
        if int(d.get("is_private", 0)) == 1:
            continue
        md = d.get("meta_dict")
        if not isinstance(md, dict):
            continue
        md.pop("public_ref", None)
        md.pop("has_private_companion", None)
        for rk in _rel_list_keys:
            vals = md.get(rk)
            if isinstance(vals, list):
                md[rk] = [
                    v
                    for v in vals
                    if not _is_private_companion_ref(
                        v,
                        priv_epics=all_priv_epics,
                        priv_uids=all_priv_uids,
                        priv_prefixes=priv_rels,
                    )
                ]
        if d.get("kind") in ("card", "ledger"):
            rebuilt_parts = [
                str(d.get("epic_id") or ""),
                str(d.get("card_id") or ""),
                str(d.get("status") or ""),
                str(md.get("stage") or ""),
                str(md.get("stream") or ""),
                str(md.get("author") or ""),
                " ".join(str(x) for x in (md.get("tags") or []) if x),
            ]
            for rk in _rel_list_keys:
                rebuilt_parts.append(" ".join(str(x) for x in (md.get(rk) or []) if x))
            d["tokens_meta"] = " ".join(p for p in rebuilt_parts if p)

    for src_doc_id, src_epic, mdict in card_edges_pending:
        for dep in mdict.get("depends_on") or []:
            dst = _resolve_card_ref(dep, src_epic)
            if dst:
                _add_edge(src_doc_id, dst, "depends_on", RELATION_WEIGHTS["depends_on"])
        for prom in mdict.get("promoted_from") or []:
            dst = _resolve_card_ref(prom, src_epic)
            if dst:
                _add_edge(src_doc_id, dst, "promoted_from", RELATION_WEIGHTS["promoted_from"])
        for did in mdict.get("decisions") or []:
            dst = decision_lookup.get((src_epic, str(did).strip()))
            if not dst:
                dec_cands = decision_id_global.get(str(did).strip()) or []
                dst = dec_cands[0] if len(dec_cands) == 1 else None
            if dst:
                _add_edge(src_doc_id, dst, "decisions", RELATION_WEIGHTS["decisions"])
        for sref in mdict.get("specs") or []:
            dst = _resolve_spec_ref(sref, src_epic)
            if dst:
                _add_edge(src_doc_id, dst, "spec", RELATION_WEIGHTS["spec"])
        for rel_name in ("supersedes", "supports", "derives_from", "refutes", "contradicts", "governs"):
            wt = RELATION_WEIGHTS[rel_name]
            for target_ref in mdict.get(rel_name) or []:
                dst = _resolve_card_ref(target_ref, src_epic)
                if dst:
                    _add_edge(src_doc_id, dst, rel_name, wt)
        for sup_by_ref in mdict.get("superseded_by") or []:
            superseder = _resolve_card_ref(sup_by_ref, src_epic)
            if superseder:
                _add_edge(superseder, src_doc_id, "supersedes", RELATION_WEIGHTS["supersedes"])

    for src_dec_id, src_epic, sup_ids, amend_ids in decision_edges_pending:
        for sid in sup_ids:
            dst = decision_lookup.get((src_epic, sid))
            if dst:
                _add_edge(src_dec_id, dst, "supersedes", RELATION_WEIGHTS["supersedes"])
        for aid in amend_ids:
            dst = decision_lookup.get((src_epic, aid))
            if dst:
                _add_edge(src_dec_id, dst, "amends", RELATION_WEIGHTS["amends"])

    # O(N) inverted path & directory-prefix bucket index for owns_paths
    filtered_owns: list[tuple[str, list[str]]] = []
    for doc_id, opaths in card_owns_paths:
        clean_paths = [p for p in opaths if p not in (".", "*", "**")]
        if clean_paths:
            filtered_owns.append((doc_id, clean_paths))
    _build_owns_paths_edges_bucketed(filtered_owns, _add_edge)

    docs_list = [docs_by_id[k] for k in sorted(docs_by_id)]
    edge_list = [(s, d, r, w) for (s, d, r), w in sorted(edges.items())]
    return docs_list, edge_list


_CORPUS_CONFIG_RELS: tuple[str, ...] = (
    "cns/cns_repo_config.yaml",
    "eos/cns_repo_config.yaml",
    "framework/cns_repo_config.yaml",
    "cns_repo_config.yaml",
    ".cns-local/cns_repo_config.yaml",
    ".eos-local/cns_repo_config.yaml",
    # Dual-read legacy v1.x config paths
    "cns/eos_repo_config.yaml",
    "eos/eos_repo_config.yaml",
    "framework/eos_repo_config.yaml",
    "eos_repo_config.yaml",
    ".cns-local/eos_repo_config.yaml",
    ".eos-local/eos_repo_config.yaml",
    "streams.yaml",
    "cns/cns_local_streams.yaml",
    "eos/cns_local_streams.yaml",
    ".cns-local/cns_local_streams.yaml",
    ".eos-local/cns_local_streams.yaml",
    # Dual-read legacy v1.x local stream paths
    "cns/eos_local_streams.yaml",
    "eos/eos_local_streams.yaml",
    ".cns-local/eos_local_streams.yaml",
    ".eos-local/eos_local_streams.yaml",
    ".cns-local/privacy_policy.yaml",
    ".eos-local/privacy_policy.yaml",
)

_CORPUS_WELL_KNOWN_FILES: tuple[str, ...] = (
    "DECISIONS.md",
    "README.md",
    "PROVENANCE.md",
    "specs/WATCHLIST.md",
    "notes/WATCHLIST.md",
    "WATCHLIST.md",
    "internal/notes/STANDARDS_AND_TECH_WATCHLIST.md",
)


def _compute_corpus_stat_signature(repo_root: Path) -> str:
    """Compute a fast stat-only SHA-256 signature of all SwarmCNS corpus/policy files without reading contents."""
    sig, _ms_sig, _mtimes, _has_non_file = _compute_corpus_stat_signature_and_mtimes(repo_root)
    return sig


def _compute_corpus_stat_signature_and_mtimes(
    repo_root: Path,
) -> tuple[str, str, dict[str, int], bool]:
    """Compute corpus stat SHA-256 signatures (full and ctime-free) alongside ``{rel_path: mtime_ns}`` in one pass."""
    root = _resolve_repo_root(repo_root)
    real_root = Path(os.path.realpath(str(root)))
    real_root_str = str(real_root)
    entries: list[str] = []
    ms_entries: list[str] = []
    file_mtimes: dict[str, int] = {}
    has_non_file = False
    seen_paths: set[str] = set()
    seen_dirs: set[tuple[int, int]] = set()
    skip_dirs = {".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".venv", "venv", "dist", "build"}
    doc_suffixes = (".md", ".yaml", ".yml", ".json", ".jsonl")

    def _record_file(fp: Path) -> None:
        try:
            st = os.lstat(str(fp))
        except OSError:
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return
        rel = _safe_rel_posix(fp, root, real_root=real_root)
        if not rel or rel in seen_paths:
            return
        seen_paths.add(rel)
        mt_ns = int(st.st_mtime_ns)
        sz = int(st.st_size)
        file_mtimes[rel] = mt_ns
        entries.append(f"{rel}:{mt_ns}:{int(st.st_ctime_ns)}:{sz}")
        ms_entries.append(f"{rel}:{mt_ns}:{sz}")

    def _walk_dir(base: Path) -> None:
        try:
            base_st = os.lstat(str(base))
        except OSError:
            return
        if stat.S_ISLNK(base_st.st_mode) or not stat.S_ISDIR(base_st.st_mode):
            return
        base_key = (int(base_st.st_dev), int(base_st.st_ino))
        if base_key in seen_dirs:
            return
        try:
            _assert_no_symlink_or_escape(base, boundary_root=root, label=base.name)
            real_base = Path(os.path.realpath(str(base)))
            if str(real_base) == real_root_str:
                return
            base_rel = real_base.relative_to(real_root).as_posix()
        except (OSError, ValueError, RecallSecurityError):
            return
        seen_dirs.add(base_key)
        stack: list[tuple[str, str]] = [(str(real_base), "" if base_rel == "." else base_rel)]
        while stack:
            cur_dir, cur_rel = stack.pop()
            try:
                with os.scandir(cur_dir) as it:
                    for ent in it:
                        name = ent.name
                        try:
                            st = ent.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        mode = st.st_mode
                        if stat.S_ISLNK(mode):
                            continue
                        if stat.S_ISDIR(mode):
                            if name in skip_dirs:
                                continue
                            dkey = (int(st.st_dev), int(st.st_ino))
                            if dkey in seen_dirs:
                                continue
                            seen_dirs.add(dkey)
                            sub_rel = f"{cur_rel}/{name}" if cur_rel else name
                            stack.append((ent.path, sub_rel))
                        elif stat.S_ISREG(mode) and name.lower().endswith(doc_suffixes):
                            rel = f"{cur_rel}/{name}" if cur_rel else name
                            if rel not in seen_paths:
                                seen_paths.add(rel)
                                mt_ns = int(st.st_mtime_ns)
                                sz = int(st.st_size)
                                file_mtimes[rel] = mt_ns
                                entries.append(
                                    f"{rel}:{mt_ns}:{int(st.st_ctime_ns)}:{sz}"
                                )
                                ms_entries.append(f"{rel}:{mt_ns}:{sz}")
            except OSError:
                continue

    for fn in (*_CORPUS_CONFIG_RELS, *_CORPUS_WELL_KNOWN_FILES):
        _record_file(root / fn)

    root_epic_dirs: list[Path] = []
    try:
        with os.scandir(root) as it:
            for de in it:
                name = de.name
                try:
                    st = de.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    continue
                if stat.S_ISREG(st.st_mode) and name.lower().endswith(".md"):
                    if name not in seen_paths:
                        seen_paths.add(name)
                        mt_ns = int(st.st_mtime_ns)
                        sz = int(st.st_size)
                        file_mtimes[name] = mt_ns
                        entries.append(
                            f"{name}:{mt_ns}:{int(st.st_ctime_ns)}:{sz}"
                        )
                        ms_entries.append(f"{name}:{mt_ns}:{sz}")
                elif stat.S_ISDIR(st.st_mode) and cns_board._EPIC_DIR_NUM_RE.match(name):
                    root_epic_dirs.append(Path(de.path))
    except OSError:
        pass

    seen_local_dirs: set[Path] = set()
    for local_dir in (recall_local_dir(root), root / ".cns-local", root / ".eos-local"):
        if local_dir in seen_local_dirs:
            continue
        try:
            ld_st = os.lstat(str(local_dir))
        except OSError:
            continue
        if stat.S_ISLNK(ld_st.st_mode):
            has_non_file = True
            entries.append(f"{local_dir.name}:symlink")
            ms_entries.append(f"{local_dir.name}:symlink")
            continue
        if not stat.S_ISDIR(ld_st.st_mode):
            has_non_file = True
            entries.append(f"{local_dir.name}:notdir")
            ms_entries.append(f"{local_dir.name}:notdir")
            continue
        seen_local_dirs.add(local_dir)
        seen_dirs.add((int(ld_st.st_dev), int(ld_st.st_ino)))
        try:
            with os.scandir(local_dir) as it:
                for de in it:
                    name_low = de.name.lower()
                    if name_low == "storage_scopes_default.json":
                        try:
                            sc_st = os.lstat(de.path)
                            if stat.S_ISLNK(sc_st.st_mode):
                                has_non_file = True
                                entries.append(f"{local_dir.name}/{de.name}:symlink")
                                ms_entries.append(f"{local_dir.name}/{de.name}:symlink")
                                continue
                            if not stat.S_ISREG(sc_st.st_mode):
                                has_non_file = True
                                entries.append(f"{local_dir.name}/{de.name}:notreg")
                                ms_entries.append(f"{local_dir.name}/{de.name}:notreg")
                                continue
                        except OSError:
                            has_non_file = True
                            entries.append(f"{local_dir.name}/{de.name}:err")
                            ms_entries.append(f"{local_dir.name}/{de.name}:err")
                            continue
                        _record_file(Path(de.path))
                        continue
                    if name_low == "verify_receipts.jsonl" and not de.is_symlink():
                        _record_file(Path(de.path))
                        continue
                    if (
                        name_low.startswith(("recall_index", "usage_ledger", "finops_", "otlp", "verify_receipts", "housekeep_state"))
                        or name_low.endswith((".sqlite", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal", ".lock"))
                    ):
                        continue
                    p = Path(de.path)
                    if de.is_dir(follow_symlinks=False) and not de.is_symlink():
                        _walk_dir(p)
                    elif name_low.endswith(doc_suffixes):
                        _record_file(p)
        except OSError:
            pass

    _walk_dir(root / "specs")
    _walk_dir(root / "internal" / "specs")
    _walk_dir(root / "epics")
    _walk_dir(root / "streams")
    try:
        root_res_sig = root.resolve()
        for sr in cns_board._active_card_search_roots(root):
            try:
                sr_res = sr.resolve()
            except OSError:
                continue
            if sr_res == root_res_sig:
                # Fallback when specs/ is absent: scan non-skipped subtrees that contain _cns/_eos epics.
                stack_fb: list[tuple[Path, int]] = [(root, 0)]
                seen_fb: set[tuple[int, int]] = set()
                while stack_fb:
                    cur_fb, dep_fb = stack_fb.pop()
                    if dep_fb > 5:
                        continue
                    try:
                        st_fb = os.lstat(str(cur_fb))
                    except OSError:
                        continue
                    if stat.S_ISLNK(st_fb.st_mode) or not stat.S_ISDIR(st_fb.st_mode):
                        continue
                    fk = (int(st_fb.st_dev), int(st_fb.st_ino))
                    if fk in seen_fb:
                        continue
                    seen_fb.add(fk)
                    if dep_fb > 0 and (
                        (cur_fb / "_cns").is_dir() or (cur_fb / "_eos").is_dir()
                    ):
                        _walk_dir(cur_fb)
                        continue
                    try:
                        with os.scandir(cur_fb) as it_fb:
                            for de_fb in it_fb:
                                if de_fb.name in skip_dirs or de_fb.name in ("specs", "epics", "streams", "examples", ".cns-local", ".eos-local", ".cns-board", ".eos-board"):
                                    continue
                                if de_fb.is_dir(follow_symlinks=False) and not de_fb.is_symlink():
                                    stack_fb.append((Path(de_fb.path), dep_fb + 1))
                    except OSError:
                        continue
            elif sr_res.is_dir():
                _walk_dir(sr_res)
    except Exception:  # noqa: BLE001
        pass
    for meta_name in ("_cns", "_eos"):
        meta_dir = root / meta_name
        try:
            if (meta_dir / "work").is_dir() and not meta_dir.is_symlink():
                _walk_dir(meta_dir)
        except OSError:
            continue
    for ep_dir in root_epic_dirs:
        _walk_dir(ep_dir)
    try:
        pol = cns_privacy.load_privacy_policy(root)
        priv_root_rel = str(pol.get("private_storage_root") or cns_privacy.DEFAULT_PRIVATE_STORAGE_ROOT).strip()
    except Exception:  # noqa: BLE001
        priv_root_rel = cns_privacy.DEFAULT_PRIVATE_STORAGE_ROOT
    for extra_rel in (priv_root_rel, "internal/private", "internal/founder-private"):
        norm_extra = extra_rel.replace("\\", "/").strip("/")
        if not norm_extra or norm_extra == "." or extra_rel.startswith("/") or ".." in norm_extra.split("/"):
            continue
        _walk_dir(root / norm_extra)
    try:
        bound_epics_fp = epic_mod._discover_bound_mount_epics(root)
        if bound_epics_fp:
            fp_reg = cns_storage.StoreRegistry.for_repo(root)
            for bound_ep_dir, bound_mid in bound_epics_fp:
                _walk_dir(bound_ep_dir)
                if not fp_reg.has_mount(bound_mid):
                    continue
                m_reg_fp = fp_reg.get_mount(bound_mid)
                v_fp = cns_storage.ViewerContext.create(
                    "local_indexer",
                    visible=frozenset(cns_storage.CORE_SCOPE_TIERS) | {m_reg_fp.default_scope},
                )
                try:
                    b_rel = bound_ep_dir.resolve().relative_to(root.resolve()).as_posix().strip("/")
                except ValueError:
                    b_rel = bound_ep_dir.name
                for ent in m_reg_fp.provider.list_refs(b_rel, viewer=v_fp, recursive=True):
                    has_non_file = True
                    m_line = f"mount:{bound_mid}:{ent.ref.logical_key}:{ent.version_token or ''}:{ent.size_bytes}"
                    entries.append(m_line)
                    ms_entries.append(m_line)
    except Exception:  # noqa: BLE001
        pass
    try:
        for st_def in cns_privacy._load_all_configured_streams(root):
            for rel_s in cns_privacy._stream_paths(st_def, root):
                cand = root / rel_s
                try:
                    st_c = os.lstat(str(cand))
                except OSError:
                    continue
                if stat.S_ISLNK(st_c.st_mode):
                    continue
                if stat.S_ISDIR(st_c.st_mode):
                    _walk_dir(cand)
                elif stat.S_ISREG(st_c.st_mode):
                    _record_file(cand)
    except Exception:
        pass

    entries.sort()
    h = hashlib.sha256()
    for line in entries:
        h.update(line.encode("utf-8", errors="replace"))
        h.update(b"\n")
    ms_entries.sort()
    h_ms = hashlib.sha256()
    for line in ms_entries:
        h_ms.update(line.encode("utf-8", errors="replace"))
        h_ms.update(b"\n")
    return h.hexdigest(), h_ms.hexdigest(), file_mtimes, has_non_file


def _seed_historical_verified_citations_in_conn(
    conn: sqlite3.Connection,
    *,
    is_doc_live_private: Callable[..., bool],
    live_sidecar_map: Mapping[str, str],
    repo_scope_floor: str | None,
    eff_lattice: cns_storage.ScopeLattice,
    eff_viewer: cns_storage.ViewerContext | None,
    eff_exclude_private: bool,
    epic: str | None = None,
    max_edges_per_card: int = MAX_DIRECT_CITATION_EDGES_PER_RELEASE,
    now_epoch: float | None = None,
) -> dict[str, Any]:
    """Idempotently seed historical ``status='done'`` cards' verified structural citations.

    Uses ``INSERT OR IGNORE`` with each card's real ``updated_epoch`` (clamped ``<= now_epoch``)
    so existing live reinforcements are never overwritten or double-counted, older epics decay
    truthfully on the 90-day Hebbian half-life, and non-binary isolated scopes (``tenant:*``,
    ``mount:*``, ``stream:*``) are never pooled into binary monolithic tables.
    """
    counts: dict[str, Any] = {
        "completed": False,
        "done_cards_scanned": 0,
        "public_edges_seeded": 0,
        "private_edges_seeded": 0,
        "edges_skipped_existing": 0,
        "total_edges_seeded": 0,
    }
    eff_cap = max(0, int(max_edges_per_card))
    if eff_cap <= 0:
        return counts
    existing_tables = _get_existing_tables(conn)
    if "docs" not in existing_tables or "edges" not in existing_tables:
        return counts
    if not _is_sqlite_writable(conn):
        return counts
    if not {"edge_reinforcement_public", "edge_reinforcement_private"}.issubset(existing_tables):
        if not _ensure_hebbian_tables(conn):
            return counts
    else:
        _ensure_hebbian_source_columns(conn)
    counts["completed"] = True

    eff_now = time.time() if now_epoch is None else float(now_epoch)
    has_scope_col = _docs_has_scope_column(conn)
    sel_cols = (
        "doc_id, epic_id, card_id, status, visibility, is_private, rel_path, mtime_ns, updated_epoch, scope_id"
        if has_scope_col
        else "doc_id, epic_id, card_id, status, visibility, is_private, rel_path, mtime_ns, updated_epoch"
    )
    ep_filter_vals: list[str] = []
    if epic is not None and str(epic).strip():
        ep_raw = str(epic).strip()
        ep_filter_vals.append(ep_raw)
        try:
            disp_ep = str(cns_config.epic_display_name(Path(ep_raw)) or "").strip()
            if disp_ep and disp_ep not in ep_filter_vals:
                ep_filter_vals.append(disp_ep)
        except Exception:  # noqa: BLE001
            pass

    if ep_filter_vals:
        ep_ph = ",".join("?" for _ in ep_filter_vals)
        done_rows = conn.execute(
            f"SELECT {sel_cols} FROM docs "
            f"WHERE kind IN ('card', 'ledger') AND status = 'done' AND epic_id IN ({ep_ph}) "
            f"ORDER BY doc_id ASC",
            tuple(ep_filter_vals),
        ).fetchall()
    else:
        done_rows = conn.execute(
            f"SELECT {sel_cols} FROM docs "
            f"WHERE kind IN ('card', 'ledger') AND status = 'done' "
            f"ORDER BY doc_id ASC"
        ).fetchall()

    counts["done_cards_scanned"] = len(done_rows)
    if not done_rows:
        return counts

    done_by_id: dict[str, sqlite3.Row] = {str(r["doc_id"]): r for r in done_rows}
    done_ids = sorted(done_by_id.keys())
    rel_ph = ",".join("?" for _ in VERIFIED_CITATION_RELATIONS)

    # Chunk IN(...) queries cleanly for repos with >900 done cards (SQLite param limit)
    edges_by_src: dict[str, list[tuple[str, str]]] = {}
    all_dst_ids: set[str] = set()
    chunk_sz = 400
    for i in range(0, len(done_ids), chunk_sz):
        batch = done_ids[i : i + chunk_sz]
        src_ph = ",".join("?" for _ in batch)
        for erow in conn.execute(
            f"SELECT src_id, dst_id, rel FROM edges "
            f"WHERE src_id IN ({src_ph}) AND rel IN ({rel_ph}) "
            f"ORDER BY src_id ASC, dst_id ASC, rel ASC",
            tuple(batch) + tuple(VERIFIED_CITATION_RELATIONS),
        ).fetchall():
            s_id = str(erow["src_id"])
            d_id = str(erow["dst_id"])
            r_name = str(erow["rel"])
            if not s_id or not d_id or s_id == d_id:
                continue
            edges_by_src.setdefault(s_id, []).append((d_id, r_name))
            all_dst_ids.add(d_id)

    if not edges_by_src:
        return counts

    involved_ids = sorted(set(edges_by_src.keys()) | all_dst_ids)
    doc_lookup: dict[str, sqlite3.Row] = dict(done_by_id)
    missing_docs = [did for did in involved_ids if did not in doc_lookup]
    for i in range(0, len(missing_docs), chunk_sz):
        batch = missing_docs[i : i + chunk_sz]
        d_ph = ",".join("?" for _ in batch)
        for drow in conn.execute(
            f"SELECT {sel_cols} FROM docs WHERE doc_id IN ({d_ph})",
            tuple(batch),
        ).fetchall():
            doc_lookup[str(drow["doc_id"])] = drow

    meta_lookup: dict[str, dict[str, Any]] = {}
    if "doc_meta" in existing_tables:
        for i in range(0, len(involved_ids), chunk_sz):
            batch = involved_ids[i : i + chunk_sz]
            m_ph = ",".join("?" for _ in batch)
            for mrow in conn.execute(
                f"SELECT doc_id, meta_json FROM doc_meta WHERE doc_id IN ({m_ph})",
                tuple(batch),
            ).fetchall():
                try:
                    parsed_m = json.loads(str(mrow["meta_json"] or "{}"))
                    if isinstance(parsed_m, dict):
                        meta_lookup[str(mrow["doc_id"])] = parsed_m
                except ValueError:
                    pass

    binary_scopes = frozenset(
        {cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE, cns_storage.SCOPE_LOCAL_PRIVATE}
    )
    live_priv_map: dict[str, bool] = {}
    live_scope_map: dict[str, str] = {}
    for did_s in involved_ids:
        drow = doc_lookup.get(did_s)
        if drow is None:
            continue
        md_s = meta_lookup.get(did_s) or {}
        lpriv = bool(is_doc_live_private(drow, md_s, force_disk_check=True))
        lscope_raw = _clamp_scope_with_floor_or_none(
            _doc_row_scope_id(drow, md_s),
            repo_scope_floor,
            eff_lattice,
        )
        if lscope_raw is None:
            continue
        lscope = lscope_raw
        if live_sidecar_map:
            sc_ov = _sidecar_scope_for_rel(str(drow["rel_path"] or ""), live_sidecar_map)
            if sc_ov == _SCOPE_CONFLICT:
                continue
            if sc_ov is not None:
                narrowed_sc = _clamp_scope_with_floor_or_none(lscope, sc_ov, eff_lattice)
                if narrowed_sc is None:
                    continue
                lscope = narrowed_sc
        if lscope != cns_storage.SCOPE_PUBLIC:
            lpriv = True
        if lpriv and lscope == cns_storage.SCOPE_PUBLIC:
            lscope = _derive_scope_id(
                visibility=md_s.get("visibility") or drow["visibility"],
                is_private=True,
            )
        # Never pool non-binary isolated scopes (tenant:*, mount:*, stream:*) into monolithic tables
        if lscope not in binary_scopes:
            continue
        live_priv_map[did_s] = lpriv
        live_scope_map[did_s] = lscope

    for src_id in sorted(edges_by_src.keys()):
        if src_id not in live_scope_map:
            continue
        src_sc = live_scope_map[src_id]
        if eff_viewer is not None and not eff_viewer.can_see(src_sc):
            continue
        src_row = done_by_id[src_id]
        raw_up = float(src_row["updated_epoch"] or 0.0)
        edge_epoch = min(raw_up, eff_now) if raw_up > 0.0 else eff_now
        _dec_unused, seed_boost = compute_hebbian_edge_boost(
            1.0,
            last_traversed_epoch=edge_epoch,
            now_epoch=edge_epoch,
        )

        eligible: list[tuple[str, str, str, str]] = []
        lub_scopes: list[str] = [src_sc]
        for dst_id, rel in edges_by_src[src_id]:
            if dst_id not in live_scope_map:
                continue
            dst_sc = live_scope_map[dst_id]
            if eff_viewer is not None and not eff_viewer.can_see(dst_sc):
                continue
            edge_priv = (
                live_priv_map.get(src_id, False)
                or live_priv_map.get(dst_id, False)
                or src_sc != cns_storage.SCOPE_PUBLIC
                or dst_sc != cns_storage.SCOPE_PUBLIC
            )
            sig_dec = evaluate_hebbian_signal_gate(
                "verified_citation",
                False,
                True,
                edge_priv,
                eff_exclude_private,
            )
            if sig_dec not in ("reinforce_public", "reinforce_private"):
                continue
            gate_dec = evaluate_hebbian_reinforcement_gate(
                is_static_export=False,
                reinforce_enabled=True,
                exclude_private=eff_exclude_private,
                edge_touches_private=edge_priv,
                db_writable=True,
            )
            if gate_dec == "write_private_table" and sig_dec == "reinforce_private":
                target_tbl = "edge_reinforcement_private"
            elif gate_dec == "write_public_table" and sig_dec == "reinforce_public":
                target_tbl = "edge_reinforcement_public"
            else:
                continue
            lub_scopes.append(dst_sc)
            eligible.append((src_id, dst_id, rel, target_tbl))

        if not eligible:
            continue
        if eff_lattice.least_upper_bound(*tuple(dict.fromkeys(lub_scopes))) is None:
            continue

        for s_id, d_id, rel, target_tbl in eligible[:eff_cap]:
            cur = conn.execute(
                f"INSERT OR IGNORE INTO {target_tbl}"
                "(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch, source, organic_hits) "
                "VALUES (?, ?, ?, 1.0, ?, ?, 'backfill', 0.0)",
                (s_id, d_id, rel, seed_boost, edge_epoch),
            )
            if cur.rowcount == 1:
                if target_tbl == "edge_reinforcement_public":
                    counts["public_edges_seeded"] += 1
                else:
                    counts["private_edges_seeded"] += 1
                counts["total_edges_seeded"] += 1
            else:
                counts["edges_skipped_existing"] += 1

    return counts


def build_or_refresh_recall_index(
    repo_root: Path | str,
    *,
    force: bool = False,
    backfill_hebbian: bool = True,
) -> dict[str, Any]:
    """Incrementally build or refresh ``.eos-local/recall_index.sqlite`` from live EOS repo artifacts."""
    root = _resolve_repo_root(repo_root)
    stat_sig, mtime_size_sig, _mtimes_bld, _has_nf_bld = _compute_corpus_stat_signature_and_mtimes(root)
    bf_sidecar_map: dict[str, str] = {}
    bf_sidecar_ok = False
    bf_repo_scope_floor: str | None = None
    bf_has_non_default_mounts = False
    bf_guards_ok = False
    bf_live_priv_checker: Callable[..., bool] | None = None
    bf_guards_loaded = False

    def _load_backfill_guards() -> None:
        nonlocal bf_sidecar_map, bf_sidecar_ok, bf_repo_scope_floor
        nonlocal bf_has_non_default_mounts, bf_guards_ok, bf_live_priv_checker, bf_guards_loaded
        if bf_guards_loaded or not backfill_hebbian:
            return
        bf_guards_loaded = True
        try:
            bf_sidecar_map, bf_sidecar_ok, bf_reg_in, bf_mounts_ok, _ = (
                _load_live_card_index_scope_guards(root)
            )
            if bf_sidecar_ok and bf_mounts_ok:
                _allow_d, _mode_d, bf_eff_reg = _resolve_repo_shard_disk_policy(
                    root, registry=bf_reg_in
                )
                if bf_eff_reg is not None:
                    bf_repo_scope_floor = _effective_default_repo_scope_floor(bf_eff_reg)
                    bf_has_non_default_mounts = bool(
                        [m for m in bf_eff_reg.list_mounts() if m != cns_storage.DEFAULT_MOUNT]
                    )
                    bf_live_priv_checker = _build_live_privacy_checker(root)
                    bf_guards_ok = True
        except Exception:  # noqa: BLE001 — fail closed on backfill guard errors
            bf_guards_ok = False

    def _warm_hit_stats(conn: sqlite3.Connection) -> dict[str, Any]:
        total_docs = int(conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0])
        public_docs = int(conn.execute("SELECT COUNT(*) FROM fts_public").fetchone()[0])
        private_docs = int(conn.execute("SELECT COUNT(*) FROM fts_private").fetchone()[0])
        public_chunks = int(conn.execute("SELECT COUNT(*) FROM doc_chunks").fetchone()[0])
        private_chunks = int(conn.execute("SELECT COUNT(*) FROM doc_chunks_private").fetchone()[0])
        edge_count = int(conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0])
        return {
            "db_path": str(recall_index_path(root)),
            "schema_version": SCHEMA_VERSION,
            "indexed": 0,
            "updated": 0,
            "removed": 0,
            "total_docs": total_docs,
            "public_docs": public_docs,
            "private_docs": private_docs,
            "chunk_count": public_chunks + private_chunks,
            "public_chunks": public_chunks,
            "private_chunks": private_chunks,
            "edge_count": edge_count,
        }

    def _meta_is_fresh(conn: sqlite3.Connection, meta_rows: dict[str, str]) -> bool:
        return (
            meta_rows.get("schema_version") == str(SCHEMA_VERSION)
            and meta_rows.get("corpus_stat_sig") == stat_sig
            and meta_rows.get("contextual_chunk_headers_v") == CONTEXTUAL_CHUNK_HEADER_VERSION
            and meta_rows.get("review_status_v") == REVIEW_STATUS_SCHEMA_MARKER
            and meta_rows.get("provenance_tier_v") == PROVENANCE_TIER_SCHEMA_MARKER
            and _docs_has_review_columns(conn)
            and _docs_has_provenance_columns(conn)
            and _docs_has_scope_column(conn)
        )

    def _chmod_recall_sidecars() -> None:
        for sc in (
            recall_index_path(root),
            recall_local_dir(root) / "recall_index.sqlite-wal",
            recall_local_dir(root) / "recall_index.sqlite-shm",
            recall_local_dir(root) / "recall_index.sqlite-journal",
        ):
            _chmod_0600_safe(sc)

    if not force:
        need_backfill = False
        with recall_index_lock(root):
            conn = _open_recall_db(root, create=False)
            if conn is not None:
                try:
                    meta_rows = {
                        str(r[0]): str(r[1])
                        for r in conn.execute(
                            "SELECT key, value FROM recall_meta WHERE key IN ('schema_version', 'corpus_stat_sig', 'contextual_chunk_headers_v', 'review_status_v', 'provenance_tier_v', 'hebbian_backfill_v')"
                        ).fetchall()
                    }
                    if _meta_is_fresh(conn, meta_rows):
                        if _is_sqlite_writable(conn):
                            try:
                                if _ensure_hebbian_source_columns(conn):
                                    conn.commit()
                            except sqlite3.OperationalError:
                                try:
                                    conn.rollback()
                                except sqlite3.Error:
                                    pass
                        if (
                            backfill_hebbian
                            and meta_rows.get("hebbian_backfill_v") != HEBBIAN_BACKFILL_MARKER
                            and _is_sqlite_writable(conn)
                        ):
                            need_backfill = True
                        else:
                            if _is_sqlite_writable(conn):
                                if _refresh_sessions_if_stale(root, conn, include_private=True):
                                    conn.commit()
                            return _warm_hit_stats(conn)
                except sqlite3.Error:
                    # DB may contain only card_index tables or be corrupted prior to recall schema rebuild.
                    pass
                finally:
                    conn.close()
                    _chmod_recall_sidecars()

        if need_backfill:
            # Load live privacy & scope guards strictly OUTSIDE recall_index_lock (zero nested locks).
            _load_backfill_guards()
            with recall_index_lock(root):
                conn = _open_recall_db(root, create=False)
                if conn is not None:
                    try:
                        meta_rows = {
                            str(r[0]): str(r[1])
                            for r in conn.execute(
                                "SELECT key, value FROM recall_meta WHERE key IN ('schema_version', 'corpus_stat_sig', 'contextual_chunk_headers_v', 'review_status_v', 'provenance_tier_v', 'hebbian_backfill_v')"
                            ).fetchall()
                        }
                        if _meta_is_fresh(conn, meta_rows):
                            if (
                                bf_guards_ok
                                and bf_live_priv_checker is not None
                                and meta_rows.get("hebbian_backfill_v") != HEBBIAN_BACKFILL_MARKER
                                and _is_sqlite_writable(conn)
                            ):
                                try:
                                    bf_db_scopes = (
                                        _collect_distinct_table_scopes(conn, "docs")
                                        if "docs" in _get_existing_tables(conn)
                                        else set()
                                    )
                                    bf_requires_shards = (
                                        bf_has_non_default_mounts
                                        or bool(bf_repo_scope_floor)
                                        or _scopes_require_shard_isolation(
                                            bf_db_scopes, cns_storage.ViewerContext.local_cli()
                                        )
                                    )
                                    if not bf_requires_shards:
                                        bf_res = _seed_historical_verified_citations_in_conn(
                                            conn,
                                            is_doc_live_private=bf_live_priv_checker,
                                            live_sidecar_map=bf_sidecar_map,
                                            repo_scope_floor=bf_repo_scope_floor,
                                            eff_lattice=cns_storage.DEFAULT_SCOPE_LATTICE,
                                            eff_viewer=None,
                                            eff_exclude_private=False,
                                        )
                                        if bf_res.get("completed"):
                                            conn.execute(
                                                "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
                                                ("hebbian_backfill_v", HEBBIAN_BACKFILL_MARKER),
                                            )
                                            conn.commit()
                                except sqlite3.Error:
                                    try:
                                        conn.rollback()
                                    except sqlite3.Error:
                                        pass
                            return _warm_hit_stats(conn)
                    except sqlite3.Error:
                        pass
                    finally:
                        conn.close()
                        _chmod_recall_sidecars()

    # Load live privacy & scope guards and read corpus strictly OUTSIDE recall_index_lock
    _load_backfill_guards()
    docs_list, edge_list = _collect_repo_corpus(root)

    indexed = 0
    updated = 0
    removed = 0

    with recall_index_lock(root):
        conn = _open_recall_db(root, create=True)
        assert conn is not None
        try:
            if not force:
                hdr_row = conn.execute(
                    "SELECT value FROM recall_meta WHERE key = 'contextual_chunk_headers_v'"
                ).fetchone()
                rev_row = conn.execute(
                    "SELECT value FROM recall_meta WHERE key = 'review_status_v'"
                ).fetchone()
                prov_row = conn.execute(
                    "SELECT value FROM recall_meta WHERE key = 'provenance_tier_v'"
                ).fetchone()
                if (
                    hdr_row is None
                    or str(hdr_row[0]) != CONTEXTUAL_CHUNK_HEADER_VERSION
                    or rev_row is None
                    or str(rev_row[0]) != REVIEW_STATUS_SCHEMA_MARKER
                    or prov_row is None
                    or str(prov_row[0]) != PROVENANCE_TIER_SCHEMA_MARKER
                ):
                    force = True
            existing_rows = {
                str(row["doc_id"]): (
                    int(row["mtime_ns"]),
                    str(row["sha256"]),
                    int(row["is_private"]),
                    str(row["status"]),
                    int(row["standing"]),
                    str(row["rel_path"]),
                    float(row["updated_epoch"]),
                    str(row["review_status"]),
                    str(row["reviewed_by"]),
                    str(row["reviewed_at"]),
                    str(row["author"]),
                    str(row["provenance_tier"]),
                    int(row["has_receipt"]),
                    int(row["receipt_sha_valid"]),
                    str(row["scope_id"]),
                )
                for row in conn.execute(
                    "SELECT doc_id, mtime_ns, sha256, is_private, status, standing, rel_path, updated_epoch, "
                    "review_status, reviewed_by, reviewed_at, author, provenance_tier, has_receipt, receipt_sha_valid, scope_id FROM docs"
                ).fetchall()
            }
            desired_ids = {d["doc_id"] for d in docs_list}
            removed_ids = sorted(set(existing_rows) - desired_ids)

            if force:
                conn.execute("DELETE FROM docs")
                conn.execute("DELETE FROM doc_meta")
                conn.execute("DELETE FROM fts_public")
                conn.execute("DELETE FROM fts_private")
                conn.execute("DELETE FROM doc_chunks")
                conn.execute("DELETE FROM doc_chunks_private")
                existing_rows.clear()
                removed = 0
            elif removed_ids:
                rem_params = [(rid,) for rid in removed_ids]
                conn.executemany("DELETE FROM docs WHERE doc_id = ?", rem_params)
                conn.executemany("DELETE FROM doc_meta WHERE doc_id = ?", rem_params)
                conn.executemany("DELETE FROM fts_public WHERE doc_id = ?", rem_params)
                conn.executemany("DELETE FROM fts_private WHERE doc_id = ?", rem_params)
                conn.executemany("DELETE FROM doc_chunks WHERE doc_id = ?", rem_params)
                conn.executemany("DELETE FROM doc_chunks_private WHERE doc_id = ?", rem_params)
                conn.executemany("DELETE FROM doc_vectors WHERE doc_id = ?", rem_params)
                if "doc_chunk_vectors" in _get_existing_tables(conn):
                    conn.executemany("DELETE FROM doc_chunk_vectors WHERE doc_id = ?", rem_params)
                removed = len(removed_ids)

            changed_any = bool(force or removed > 0)
            docs_rows: list[tuple[Any, ...]] = []
            meta_rows: list[tuple[str, str]] = []
            fts_pub_rows: list[tuple[str, str, str, str]] = []
            fts_priv_rows: list[tuple[str, str, str, str]] = []
            chunk_pub_rows: list[tuple[str, int, str, str, str]] = []
            chunk_priv_rows: list[tuple[str, int, str, str, str]] = []
            updated_ids: list[tuple[str]] = []
            vec_invalidate_ids: list[tuple[str]] = []

            for doc in docs_list:
                did = doc["doc_id"]
                doc_meta_dict = doc.get("meta_dict") or {}
                doc_scope = _derive_scope_id(
                    explicit_scope=doc.get("scope_id") or doc_meta_dict.get("scope_id"),
                    visibility=doc["visibility"],
                    is_private=bool(int(doc["is_private"])),
                )
                sig = (
                    int(doc["mtime_ns"]),
                    str(doc["sha256"]),
                    int(doc["is_private"]),
                    str(doc["status"]),
                    int(doc["standing"]),
                    str(doc["rel_path"]),
                    float(doc["updated_epoch"]),
                    str(doc.get("review_status") or "unreviewed"),
                    str(doc.get("reviewed_by") or ""),
                    str(doc.get("reviewed_at") or ""),
                    str(doc.get("author") or ""),
                    str(doc.get("provenance_tier") or "unverified_claim"),
                    int(doc.get("has_receipt") or 0),
                    int(doc.get("receipt_sha_valid") or 0),
                    doc_scope,
                )
                prev = existing_rows.get(did)
                if prev == sig:
                    continue
                changed_any = True
                if prev is None:
                    indexed += 1
                else:
                    updated += 1
                    updated_ids.append((did,))
                    if prev[1] != sig[1]:
                        vec_invalidate_ids.append((did,))

                docs_rows.append(
                    (
                        did,
                        doc["kind"],
                        doc["epic_id"],
                        doc["card_id"],
                        doc["status"],
                        doc["visibility"],
                        int(doc["is_private"]),
                        int(doc["standing"]),
                        float(doc["updated_epoch"]),
                        doc["rel_path"],
                        int(doc["mtime_ns"]),
                        doc["sha256"],
                        doc["title"],
                        doc["body"],
                        doc["tokens_meta"],
                        str(doc.get("review_status") or "unreviewed"),
                        str(doc.get("reviewed_by") or ""),
                        str(doc.get("reviewed_at") or ""),
                        str(doc.get("author") or ""),
                        str(doc.get("provenance_tier") or "unverified_claim"),
                        int(doc.get("has_receipt") or 0),
                        int(doc.get("receipt_sha_valid") or 0),
                        doc_scope,
                    )
                )
                meta_rows.append(
                    (did, json.dumps(doc.get("meta_dict") or {}, sort_keys=True, ensure_ascii=False))
                )
                if int(doc["is_private"]) == 1 or doc_scope != cns_storage.SCOPE_PUBLIC:
                    fts_priv_rows.append((did, doc["title"], doc["body"], doc["tokens_meta"]))
                else:
                    fts_pub_rows.append((did, doc["title"], doc["body"], doc["tokens_meta"]))

                chunks = _chunk_document_text(doc["title"], doc["body"])
                target_chunk_list = chunk_priv_rows if (int(doc["is_private"]) == 1 or doc_scope != cns_storage.SCOPE_PUBLIC) else chunk_pub_rows
                for c_idx, (c_title, c_body) in enumerate(chunks):
                    ctx_header = format_chunk_contextual_header(doc, chunk_title=c_title)
                    contextual_body = f"{ctx_header}\n{c_body}" if c_body else ctx_header
                    target_chunk_list.append((did, c_idx, c_title, contextual_body, doc["tokens_meta"]))

            if updated_ids:
                conn.executemany("DELETE FROM fts_public WHERE doc_id = ?", updated_ids)
                conn.executemany("DELETE FROM fts_private WHERE doc_id = ?", updated_ids)
                conn.executemany("DELETE FROM doc_chunks WHERE doc_id = ?", updated_ids)
                conn.executemany("DELETE FROM doc_chunks_private WHERE doc_id = ?", updated_ids)
            if vec_invalidate_ids:
                conn.executemany("DELETE FROM doc_vectors WHERE doc_id = ?", vec_invalidate_ids)
                if "doc_chunk_vectors" in _get_existing_tables(conn):
                    conn.executemany("DELETE FROM doc_chunk_vectors WHERE doc_id = ?", vec_invalidate_ids)

            if docs_rows:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO docs (
                        doc_id, kind, epic_id, card_id, status, visibility,
                        is_private, standing, updated_epoch, rel_path,
                        mtime_ns, sha256, title, body, tokens_meta,
                        review_status, reviewed_by, reviewed_at,
                        author, provenance_tier, has_receipt, receipt_sha_valid, scope_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    docs_rows,
                )
            if meta_rows:
                conn.executemany("INSERT OR REPLACE INTO doc_meta(doc_id, meta_json) VALUES (?, ?)", meta_rows)
            if fts_pub_rows:
                conn.executemany(
                    "INSERT INTO fts_public(doc_id, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
                    fts_pub_rows,
                )
            if fts_priv_rows:
                conn.executemany(
                    "INSERT INTO fts_private(doc_id, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
                    fts_priv_rows,
                )
            if chunk_pub_rows:
                conn.executemany(
                    "INSERT INTO doc_chunks(doc_id, chunk_idx, title, body, tokens_meta) VALUES (?, ?, ?, ?, ?)",
                    chunk_pub_rows,
                )
            if chunk_priv_rows:
                conn.executemany(
                    "INSERT INTO doc_chunks_private(doc_id, chunk_idx, title, body, tokens_meta) VALUES (?, ?, ?, ?, ?)",
                    chunk_priv_rows,
                )

            existing_edge_count = int(conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0])
            if changed_any or existing_edge_count != len(edge_list):
                conn.execute("DELETE FROM edges")
                if edge_list:
                    conn.executemany(
                        "INSERT OR REPLACE INTO edges(src_id, dst_id, rel, weight) VALUES (?, ?, ?, ?)",
                        edge_list,
                    )

            conn.execute(
                "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
                ("corpus_stat_sig", stat_sig),
            )
            conn.execute(
                "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
                ("corpus_mtime_size_sig", mtime_size_sig),
            )
            conn.execute(
                "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
                ("contextual_chunk_headers_v", CONTEXTUAL_CHUNK_HEADER_VERSION),
            )
            conn.execute(
                "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
                ("review_status_v", REVIEW_STATUS_SCHEMA_MARKER),
            )
            conn.execute(
                "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
                ("provenance_tier_v", PROVENANCE_TIER_SCHEMA_MARKER),
            )
            if backfill_hebbian and bf_guards_ok and bf_live_priv_checker is not None:
                bf_row = conn.execute(
                    "SELECT value FROM recall_meta WHERE key = 'hebbian_backfill_v'"
                ).fetchone()
                if bf_row is None or str(bf_row[0]) != HEBBIAN_BACKFILL_MARKER:
                    bf_db_scopes = (
                        _collect_distinct_table_scopes(conn, "docs")
                        if "docs" in _get_existing_tables(conn)
                        else set()
                    )
                    bf_requires_shards = (
                        bf_has_non_default_mounts
                        or bool(bf_repo_scope_floor)
                        or _scopes_require_shard_isolation(
                            bf_db_scopes, cns_storage.ViewerContext.local_cli()
                        )
                    )
                    if not bf_requires_shards:
                        bf_res = _seed_historical_verified_citations_in_conn(
                            conn,
                            is_doc_live_private=bf_live_priv_checker,
                            live_sidecar_map=bf_sidecar_map,
                            repo_scope_floor=bf_repo_scope_floor,
                            eff_lattice=cns_storage.DEFAULT_SCOPE_LATTICE,
                            eff_viewer=None,
                            eff_exclude_private=False,
                        )
                        if bf_res.get("completed"):
                            conn.execute(
                                "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
                                ("hebbian_backfill_v", HEBBIAN_BACKFILL_MARKER),
                            )
            if (root / ".cns-hebbian").is_dir():
                _import_hebbian_crdt_logs_in_conn(conn, root)
            _refresh_sessions_if_stale(root, conn, include_private=True)
            conn.commit()
            total_docs = int(conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0])
            public_docs = int(conn.execute("SELECT COUNT(*) FROM fts_public").fetchone()[0])
            private_docs = int(conn.execute("SELECT COUNT(*) FROM fts_private").fetchone()[0])
            public_chunks = int(conn.execute("SELECT COUNT(*) FROM doc_chunks").fetchone()[0])
            private_chunks = int(conn.execute("SELECT COUNT(*) FROM doc_chunks_private").fetchone()[0])
            edge_count = int(conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0])
        finally:
            conn.close()
            for sc in (
                recall_index_path(root),
                recall_local_dir(root) / "recall_index.sqlite-wal",
                recall_local_dir(root) / "recall_index.sqlite-shm",
                recall_local_dir(root) / "recall_index.sqlite-journal",
            ):
                _chmod_0600_safe(sc)

    return {
        "db_path": str(recall_index_path(root)),
        "schema_version": SCHEMA_VERSION,
        "indexed": indexed,
        "updated": updated,
        "removed": removed,
        "total_docs": total_docs,
        "public_docs": public_docs,
        "private_docs": private_docs,
        "chunk_count": public_chunks + private_chunks,
        "public_chunks": public_chunks,
        "private_chunks": private_chunks,
        "edge_count": edge_count,
    }


def _tokenize_fts5_query(query: str) -> str:
    """Escape hostile FTS5 syntax into safe quoted OR terms (never raises OperationalError)."""
    raw = str(query or "").strip()
    if not raw:
        return ""
    tokens: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"\s+", raw):
        cleaned = part.strip("\"'()[]{}*^+:")
        if not cleaned or not re.search(r"\w", cleaned, re.UNICODE):
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        escaped = cleaned.replace('"', '""')
        tokens.append(f'"{escaped}"')
        if len(tokens) >= MAX_QUERY_TOKENS:
            break
    return " OR ".join(tokens)


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    """Return column names for an allowlisted SQLite table via PRAGMA table_info."""
    try:
        return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
    except sqlite3.OperationalError:
        return set()


def _ensure_hebbian_source_columns(conn: sqlite3.Connection) -> bool:
    """Idempotently add ``source`` and ``organic_hits`` columns to Hebbian tables.

    Returns ``True`` when at least one column was added, ``False`` otherwise
    (including read-only databases where ``ALTER TABLE`` fails safely).
    """
    added = False
    for tbl in ("edge_reinforcement_public", "edge_reinforcement_private"):
        cols = _table_columns(conn, tbl)
        if not cols:
            continue
        try:
            if "source" not in cols:
                conn.execute(
                    f"ALTER TABLE {tbl} ADD COLUMN source TEXT NOT NULL DEFAULT 'organic'"
                )
                added = True
            if "organic_hits" not in cols:
                conn.execute(
                    f"ALTER TABLE {tbl} ADD COLUMN organic_hits REAL NOT NULL DEFAULT 0.0"
                )
                added = True
        except sqlite3.OperationalError as exc:
            _LOGGER.warning("Unable to migrate %s source columns (read-only DB?): %s", tbl, exc)
            return False
    return added


def _ensure_hebbian_tables(conn: sqlite3.Connection) -> bool:
    """Create additive Hebbian reinforcement tables if absent; return False if DB is read-only."""
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS edge_reinforcement_public (
                src_id TEXT NOT NULL,
                dst_id TEXT NOT NULL,
                rel TEXT NOT NULL,
                hits REAL NOT NULL,
                weight_boost REAL NOT NULL,
                last_traversed_epoch REAL NOT NULL,
                source TEXT NOT NULL DEFAULT 'organic',
                organic_hits REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (src_id, dst_id, rel)
            );

            CREATE TABLE IF NOT EXISTS edge_reinforcement_private (
                src_id TEXT NOT NULL,
                dst_id TEXT NOT NULL,
                rel TEXT NOT NULL,
                hits REAL NOT NULL,
                weight_boost REAL NOT NULL,
                last_traversed_epoch REAL NOT NULL,
                source TEXT NOT NULL DEFAULT 'organic',
                organic_hits REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (src_id, dst_id, rel)
            );

            CREATE TABLE IF NOT EXISTS recall_recent_exposures_public (
                target_doc_id TEXT NOT NULL,
                src_id TEXT NOT NULL,
                dst_id TEXT NOT NULL,
                rel TEXT NOT NULL,
                exposed_epoch REAL NOT NULL,
                PRIMARY KEY (target_doc_id, src_id, dst_id, rel)
            );

            CREATE TABLE IF NOT EXISTS recall_recent_exposures_private (
                target_doc_id TEXT NOT NULL,
                src_id TEXT NOT NULL,
                dst_id TEXT NOT NULL,
                rel TEXT NOT NULL,
                exposed_epoch REAL NOT NULL,
                PRIMARY KEY (target_doc_id, src_id, dst_id, rel)
            );
            """
        )
        _ensure_hebbian_source_columns(conn)
        return True
    except sqlite3.OperationalError as exc:
        _LOGGER.warning("Unable to initialize Hebbian reinforcement tables: %s", exc)
        return False


def _is_sqlite_writable(conn: sqlite3.Connection) -> bool:
    try:
        qo_row = conn.execute("PRAGMA query_only").fetchone()
        if qo_row is not None and int(qo_row[0]) == 1:
            return False
        return True
    except sqlite3.OperationalError:
        return False


def _upsert_hebbian_edges(
    conn: sqlite3.Connection,
    edge_privacy_map: dict[tuple[str, str, str], bool],
    *,
    signal_kind: str,
    is_internal_anchor_only: bool,
    within_recall_window: bool,
    is_static_export: bool,
    reinforce_enabled: bool,
    exclude_private: bool,
    db_writable: bool,
    now_epoch: float,
) -> int:
    """Apply bounded logarithmic Hebbian reinforcement for gated edges."""
    if db_writable:
        _ensure_hebbian_source_columns(conn)
    tbl_cols_cache: dict[str, set[str]] = {}
    wrote_count = 0
    for (canon_src, canon_dst, rel), edge_priv in edge_privacy_map.items():
        sig_dec = evaluate_hebbian_signal_gate(
            signal_kind,
            is_internal_anchor_only,
            within_recall_window,
            edge_priv,
            exclude_private,
        )
        if sig_dec not in ("reinforce_public", "reinforce_private"):
            continue
        gate_dec = evaluate_hebbian_reinforcement_gate(
            is_static_export=is_static_export,
            reinforce_enabled=reinforce_enabled,
            exclude_private=exclude_private,
            edge_touches_private=edge_priv,
            db_writable=db_writable,
        )
        if gate_dec == "write_private_table" and sig_dec == "reinforce_private":
            target_tbl = "edge_reinforcement_private"
        elif gate_dec == "write_public_table" and sig_dec == "reinforce_public":
            target_tbl = "edge_reinforcement_public"
        else:
            continue

        if target_tbl not in tbl_cols_cache:
            tbl_cols_cache[target_tbl] = _table_columns(conn, target_tbl)
        tcols = tbl_cols_cache[target_tbl]
        has_src_cols = "source" in tcols and "organic_hits" in tcols

        if has_src_cols:
            prev_row = conn.execute(
                f"SELECT hits, last_traversed_epoch, source, organic_hits FROM {target_tbl} "
                "WHERE src_id = ? AND dst_id = ? AND rel = ?",
                (canon_src, canon_dst, rel),
            ).fetchone()
        else:
            prev_row = conn.execute(
                f"SELECT hits, last_traversed_epoch FROM {target_tbl} "
                "WHERE src_id = ? AND dst_id = ? AND rel = ?",
                (canon_src, canon_dst, rel),
            ).fetchone()
        if prev_row is not None:
            decayed_hits, _ = compute_hebbian_edge_boost(
                float(prev_row["hits"]),
                last_traversed_epoch=float(prev_row["last_traversed_epoch"]),
                now_epoch=now_epoch,
            )
            if has_src_cols:
                prev_org = float(prev_row["organic_hits"] or 0.0)
                if prev_org > 0.0:
                    decayed_organic, _ = compute_hebbian_edge_boost(
                        prev_org,
                        last_traversed_epoch=float(prev_row["last_traversed_epoch"]),
                        now_epoch=now_epoch,
                    )
                else:
                    decayed_organic = 0.0
                prev_src = str(prev_row["source"] or "organic")
            else:
                decayed_organic = 0.0
                prev_src = "organic"
        else:
            decayed_hits = 0.0
            decayed_organic = 0.0
            prev_src = ""
        new_hits = decayed_hits + 1.0
        new_organic = decayed_organic + 1.0
        eff_source = str(signal_kind or "organic")
        if eff_source == "backfill" and prev_src and prev_src != "backfill":
            eff_source = prev_src
        elif eff_source == "backfill":
            eff_source = "organic"
        _dec_after, new_boost = compute_hebbian_edge_boost(
            new_hits,
            last_traversed_epoch=now_epoch,
            now_epoch=now_epoch,
        )
        if has_src_cols:
            conn.execute(
                f"INSERT OR REPLACE INTO {target_tbl}"
                "(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch, source, organic_hits) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (canon_src, canon_dst, rel, new_hits, new_boost, now_epoch, eff_source, new_organic),
            )
        else:
            conn.execute(
                f"INSERT OR REPLACE INTO {target_tbl}"
                "(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (canon_src, canon_dst, rel, new_hits, new_boost, now_epoch),
            )
        wrote_count += 1
    return wrote_count


def _prune_exposure_table(
    conn: sqlite3.Connection,
    table_name: str,
    *,
    now_epoch: float,
    ttl_seconds: float,
    max_rows: int = MAX_HEBBIAN_EXPOSURE_ROWS,
) -> None:
    if table_name not in ("recall_recent_exposures_public", "recall_recent_exposures_private"):
        return
    cutoff = float(now_epoch) - max(0.0, float(ttl_seconds))
    conn.execute(f"DELETE FROM {table_name} WHERE exposed_epoch < ?", (cutoff,))
    cap = max(1, int(max_rows))
    conn.execute(
        f"DELETE FROM {table_name} WHERE rowid NOT IN ("
        f"SELECT rowid FROM {table_name} ORDER BY exposed_epoch DESC, rowid DESC LIMIT ?)",
        (cap,),
    )


def _compute_decay(
    *,
    kind: str,
    status: str,
    standing: int,
    updated_epoch: float,
    now_epoch: float,
    half_life_days: float,
    no_decay: bool,
    decay_floor: float = DEFAULT_DECAY_FLOOR,
) -> float:
    if no_decay:
        return 1.0
    if int(standing) == 1:
        return 1.0
    if kind in ("card", "ledger") and status in _EXEMPT_ACTIVE_CARD_STATUSES:
        return 1.0
    if half_life_days <= 0.0:
        return 1.0
    eff_floor = max(0.0, min(1.0, float(decay_floor)))
    age_days = max(0.0, (now_epoch - float(updated_epoch)) / 86400.0)
    return max(eff_floor, math.exp(-math.log(2.0) * age_days / float(half_life_days)))


def _classify_doc_group(*, kind: str, status: str, standing: int) -> str:
    low = str(status or "").strip().lower()
    if low in _REJECTED_STATUSES:
        return "rejected_negative_memory"
    if kind == "decision" or int(standing) == 1:
        return "standing_decisions"
    if low in _SHIPPED_STATUSES:
        return "shipped"
    if low in _WAITING_STATUSES:
        return "waiting"
    return "active"


def _build_live_privacy_checker(repo_root: Path):
    """Build a query-time live privacy evaluator from current repo files outside recall_index_lock."""
    root = _resolve_repo_root(repo_root)
    policy, priv_names, priv_rels, priv_dirs, all_streams = _collect_private_scope(root)
    epic_meta_private_cache: dict[str, bool] = {}

    def _is_epic_dir_currently_private(epic_id: str, rel_path: str) -> bool:
        if not epic_id:
            return False
        if epic_id in epic_meta_private_cache:
            return epic_meta_private_cache[epic_id]
        is_priv = epic_id in priv_names
        if not is_priv and rel_path:
            # Infer epic root from rel_path (e.g., specs/EPIC_FOO/_eos/work/C1.md -> specs/EPIC_FOO)
            parts = Path(rel_path).parts
            meta_hit = next((m for m in ("_cns", "_eos") if m in parts), None)
            if meta_hit is not None:
                idx = parts.index(meta_hit)
                cand = root.joinpath(*parts[:idx]) if idx > 0 else root
                if not cand.is_symlink() and cand.is_dir():
                    is_priv = cns_privacy.is_epic_in_private_stream(
                        root,
                        cand,
                        policy=policy,
                        configured_streams=all_streams,
                    )
            elif len(parts) >= 2 and parts[1] == epic_id:
                cand = root / parts[0] / parts[1]
                if not cand.is_symlink() and cand.is_dir():
                    is_priv = cns_privacy.is_epic_in_private_stream(
                        root,
                        cand,
                        policy=policy,
                        configured_streams=all_streams,
                    )
        epic_meta_private_cache[epic_id] = is_priv
        return is_priv

    def _is_doc_live_private(
        doc_row: sqlite3.Row | dict[str, Any],
        meta_dict: dict[str, Any],
        *,
        force_disk_check: bool = False,
    ) -> bool:
        if int(doc_row["is_private"]) == 1:
            return True
        if _is_private_or_repo_private_visibility(doc_row["visibility"]):
            return True
        epic_id = str(doc_row["epic_id"] or "")
        rel_path = str(doc_row["rel_path"] or "")
        if _is_epic_dir_currently_private(epic_id, rel_path):
            return True
        if rel_path and _rel_matches_private_prefixes(rel_path, priv_rels, policy):
            return True
        if cns_privacy.card_matches_private_policy(
            visibility=str(meta_dict.get("visibility") or doc_row["visibility"] or ""),
            stream_id=str(meta_dict.get("stream") or "") or None,
            tags=list(meta_dict.get("tags") or []),
            card_meta=None,
            policy=policy,
            repo_root=root,
        ):
            return True
        # Live disk frontmatter check when visibility: private was edited without reindexing
        if rel_path and rel_path.lower().endswith(".md"):
            disk_path = root / rel_path
            try:
                if disk_path.is_file() and not disk_path.is_symlink():
                    if not force_disk_check:
                        st = disk_path.stat()
                        if int(st.st_mtime_ns) == int(doc_row["mtime_ns"]):
                            return False
                    real_d = Path(os.path.realpath(str(disk_path)))
                    if real_d.is_relative_to(root):
                        if cns_site._is_private_visibility_card_file(disk_path, include_repo_private=True):
                            return True
                        fm, _title, _txt = _extract_md_frontmatter_and_heading(disk_path)
                        _fm_vis_iso = bool(fm and _is_valid_isolated_scope(fm.get("visibility")))
                        _fm_for_pol = (
                            {k: v for k, v in fm.items() if k != "visibility"}
                            if (_fm_vis_iso and isinstance(fm, dict))
                            else fm
                        )
                        if fm and cns_privacy.card_matches_private_policy(
                            visibility=None if _fm_vis_iso else (str(fm.get("visibility") or "") or None),
                            stream_id=str(fm.get("stream") or "") or None,
                            tags=[str(t) for t in (fm.get("tags") or [])] if isinstance(fm.get("tags"), list) else [],
                            card_meta=_fm_for_pol,
                            policy=policy,
                            repo_root=root,
                        ):
                            return True
            except OSError:
                pass
        return False

    return _is_doc_live_private


def _load_results_ledger_entries_safe(repo_root: Path) -> list[dict[str, Any]]:
    """Safely read ``.cns-local/results_ledger.json`` (or ``.eos-local/...``) and ``results_ledger.jsonl`` lock-free."""
    root = _resolve_repo_root(repo_root)
    local_dir = recall_local_dir(root)
    if not local_dir.exists():
        return []
    if os.path.islink(str(local_dir)) or local_dir.is_symlink():
        raise RecallSecurityError(f"Refusing symlinked {local_dir.name} directory: {local_dir}")
    _assert_no_symlink_or_escape(local_dir, boundary_root=root, label=local_dir.name)

    entries: list[dict[str, Any]] = []
    json_path = local_dir / "results_ledger.json"
    if os.path.islink(str(json_path)) or json_path.is_symlink():
        raise RecallSecurityError(f"Refusing symlinked results_ledger.json: {json_path}")
    if json_path.is_file():
        _assert_no_symlink_or_escape(json_path, boundary_root=local_dir, label="results_ledger.json")
        try:
            raw = json_path.read_text(encoding="utf-8", errors="replace").strip()
            if raw:
                loaded = json.loads(raw)
                if isinstance(loaded, dict) and isinstance(loaded.get("entries"), list):
                    entries.extend(dict(e) for e in loaded["entries"] if isinstance(e, dict))
                elif isinstance(loaded, list):
                    entries.extend(dict(e) for e in loaded if isinstance(e, dict))
        except (OSError, json.JSONDecodeError):
            pass

    jsonl_path = local_dir / "results_ledger.jsonl"
    if os.path.islink(str(jsonl_path)) or jsonl_path.is_symlink():
        raise RecallSecurityError(f"Refusing symlinked results_ledger.jsonl: {jsonl_path}")
    if jsonl_path.is_file():
        _assert_no_symlink_or_escape(jsonl_path, boundary_root=local_dir, label="results_ledger.jsonl")
        try:
            for line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    entries.append(obj)
        except OSError:
            pass

    return entries


def _compute_doc_salience(
    *,
    ledger_entries: list[dict[str, Any]],
    doc_records: dict[str, sqlite3.Row],
    allowed_nodes: set[str],
    exclude_private: bool,
    viewer: cns_storage.ViewerContext | None = None,
    doc_scopes: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Aggregate positive/negative/rollback-tombstone salience per allowed ``doc_id``.

    Strictly scope-partitioned: an entry whose resolved ``scope_id`` is not visible to
    ``viewer``, or is not ``<= doc_scope`` in ``DEFAULT_SCOPE_LATTICE``, never boosts
    or penalizes that document's salience score.
    """
    if not ledger_entries:
        return {}

    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=True if (exclude_private and viewer is None) else (True if exclude_private else None),
        default_exclude_private=bool(exclude_private),
    )
    if not eff_viewer.visible:
        return {}

    uid_to_docs: dict[str, list[str]] = {}
    card_to_docs: dict[str, list[str]] = {}
    resolved_doc_scopes: dict[str, str] = {}
    for did, row in doc_records.items():
        if did not in allowed_nodes:
            continue
        d_scope = (
            cns_storage.normalize_scope_id(doc_scopes[did])
            if (doc_scopes is not None and did in doc_scopes)
            else _doc_row_scope_id(row)
        )
        if not eff_viewer.can_see(d_scope):
            continue
        resolved_doc_scopes[did] = d_scope
        eid = str(row["epic_id"] or "").strip()
        cid = str(row["card_id"] or "").strip()
        if eid and cid:
            uid_to_docs.setdefault(f"{eid}/{cid}", []).append(did)
        if cid:
            card_to_docs.setdefault(cid, []).append(did)

    stats: dict[str, dict[str, Any]] = {}
    for entry in ledger_entries:
        entry_scope = _derive_ledger_entry_scope(entry)
        if not eff_viewer.can_see(entry_scope):
            continue
        matched_docs: list[str] = []
        raw_doc_id = str(entry.get("doc_id") or "").strip()
        raw_uid = str(entry.get("card_uid") or "").strip()
        raw_epic = str(entry.get("epic_id") or "").strip()
        raw_card = str(entry.get("card_id") or "").strip()
        if raw_doc_id and raw_doc_id in resolved_doc_scopes:
            matched_docs = [raw_doc_id]
        elif raw_uid and raw_uid in uid_to_docs:
            matched_docs = uid_to_docs[raw_uid]
        elif raw_epic and raw_card and f"{raw_epic}/{raw_card}" in uid_to_docs:
            matched_docs = uid_to_docs[f"{raw_epic}/{raw_card}"]
        elif raw_card and not raw_epic:
            cands = card_to_docs.get(raw_card) or []
            if len(cands) == 1:
                matched_docs = cands
        # Lattice partition guard: never let a more-private or incomparable scope bleed into doc_scope
        matched_docs = [
            did
            for did in matched_docs
            if did in resolved_doc_scopes
            and (
                entry_scope == resolved_doc_scopes[did]
                or cns_storage.DEFAULT_SCOPE_LATTICE.leq(entry_scope, resolved_doc_scopes[did])
            )
        ]
        if not matched_docs:
            continue

        status = str(entry.get("status") or "").strip().lower()
        outcome = str(entry.get("outcome") or "").strip().lower()
        tags = {str(t).strip().lower() for t in (entry.get("tags") or []) if t}
        is_tombstone = status == "tombstoned_by_rollback" or "tombstoned_by_rollback" in tags

        for did in matched_docs:
            st = stats.setdefault(did, {"wins": 0, "losses": 0, "tombstones": 0, "raw": 0.0})
            if is_tombstone:
                st["tombstones"] += 1
                st["raw"] -= 1.0
            elif outcome in ("loss", "fail", "failed", "rewound", "error", "rolled_back") or status in (
                "failed",
                "rewound",
                "rolled_back",
                "rejected",
            ):
                st["losses"] += 1
                st["raw"] -= 0.45
            elif outcome in ("win", "pass", "passed", "success", "verified") or status in (
                "verified",
                "done",
                "complete",
                "completed",
            ):
                st["wins"] += 1
                st["raw"] += 0.35

    out: dict[str, dict[str, Any]] = {}
    for did, st in stats.items():
        mult = max(0.15, min(1.50, 1.0 + float(st["raw"])))
        out[did] = {
            "wins": st["wins"],
            "losses": st["losses"],
            "tombstones": st["tombstones"],
            "tombstoned": st["tombstones"] > 0,
            "raw": float(st["raw"]),
            "multiplier": mult,
        }
    return out


def _run_weighted_ppr(
    *,
    seeds: dict[str, float],
    allowed_edges: list[tuple[str, str, str, float]],
    alpha: float = DEFAULT_PPR_ALPHA,
    max_iters: int = DEFAULT_PPR_MAX_ITERS,
    tol: float = 1e-6,
) -> tuple[dict[str, float], int]:
    """Run pure-stdlib sparse bounded power-iteration Personalized PageRank over allowed edges."""
    total_seed = sum(max(0.0, float(v)) for v in seeds.values())
    if total_seed <= 0.0:
        return {}, 0
    personalization = {k: max(0.0, float(v)) / total_seed for k, v in seeds.items() if float(v) > 0.0}
    if not allowed_edges:
        return personalization, 0

    eff_alpha = max(0.0, min(0.99, float(alpha)))
    eff_iters = max(1, min(DEFAULT_PPR_MAX_ITERS, int(max_iters)))

    raw_adj: dict[str, dict[str, float]] = {}
    for src, dst, rel, weight in allowed_edges:
        w = max(0.0, float(weight))
        if w <= 0.0 or src == dst:
            continue
        fwd = raw_adj.setdefault(src, {})
        if w > fwd.get(dst, 0.0):
            fwd[dst] = w
        rev = raw_adj.setdefault(dst, {})
        rev_w = w if rel in _SYMMETRIC_RELATIONS else (w * 0.75)
        if rev_w > rev.get(src, 0.0):
            rev[src] = rev_w

    out_adj: dict[str, list[tuple[str, float]]] = {}
    for u, nbrs in raw_adj.items():
        tot = sum(nbrs.values())
        if tot > 0.0:
            out_adj[u] = sorted(((v, w / tot) for v, w in nbrs.items()), key=lambda item: item[0])

    rank = dict(personalization)
    iters_run = 0
    for it in range(1, eff_iters + 1):
        iters_run = it
        next_rank: dict[str, float] = {u: (1.0 - eff_alpha) * p_u for u, p_u in personalization.items()}
        dangling = 0.0
        for u, r_u in rank.items():
            if r_u <= 1e-12:
                continue
            nbrs = out_adj.get(u)
            if not nbrs:
                dangling += r_u
                continue
            push = eff_alpha * r_u
            for v, prob in nbrs:
                next_rank[v] = next_rank.get(v, 0.0) + push * prob
        if dangling > 0.0:
            d_push = eff_alpha * dangling
            for u, p_u in personalization.items():
                next_rank[u] = next_rank.get(u, 0.0) + d_push * p_u
        diff = 0.0
        for k in set(rank) | set(next_rank):
            diff += abs(next_rank.get(k, 0.0) - rank.get(k, 0.0))
        rank = next_rank
        if diff < tol:
            break

    return rank, iters_run


def _resolve_live_terminal_head(
    doc_id: str,
    *,
    superseded_by_map: dict[str, list[str]],
    doc_records: dict[str, sqlite3.Row],
    allowed_nodes: set[str],
    max_hops: int = 64,
) -> tuple[str, list[str], bool]:
    """Follow ``supersedes`` edges within ``allowed_nodes`` to the live terminal head (cycle-safe)."""
    if doc_id not in allowed_nodes:
        return doc_id, [doc_id], False
    cur = doc_id
    path = [cur]
    visited = {cur}
    for _ in range(max_hops):
        cands = [
            nxt
            for nxt in superseded_by_map.get(cur, ())
            if nxt in allowed_nodes and nxt not in visited
        ]
        if not cands:
            has_cycle = any(nxt in visited for nxt in superseded_by_map.get(cur, ()) if nxt in allowed_nodes)
            return cur, path, has_cycle
        cands.sort(
            key=lambda nid: (
                1 if str(doc_records[nid]["status"] or "").strip().lower() in _REJECTED_STATUSES else 0,
                -float(doc_records[nid]["updated_epoch"]),
                nid,
            )
        )
        nxt = cands[0]
        visited.add(nxt)
        path.append(nxt)
        cur = nxt
    return cur, path, False


def _load_recall_yaml_config(repo_root: Path) -> dict[str, Any]:
    """Read optional Tier-2 config strictly from ``.cns-local/recall.yaml`` (or ``.eos-local/...``)."""
    root = _resolve_repo_root(repo_root)
    local_dir = recall_local_dir(root)
    cfg_path = local_dir / "recall.yaml"
    if (
        not cfg_path.exists()
        and not cfg_path.is_symlink()
        and local_dir.name == ".cns-local"
    ):
        legacy_dir = root / ".eos-local"
        legacy_cfg = legacy_dir / "recall.yaml"
        if legacy_cfg.exists() or legacy_cfg.is_symlink():
            local_dir = legacy_dir
            cfg_path = legacy_cfg
    if not local_dir.exists() or os.path.islink(str(local_dir)) or local_dir.is_symlink():
        return {}
    if os.path.islink(str(cfg_path)) or cfg_path.is_symlink():
        raise RecallSecurityError(f"Refusing symlinked recall config: {cfg_path}")
    if not cfg_path.is_file():
        return {}
    _assert_no_symlink_or_escape(cfg_path, boundary_root=local_dir, label="recall.yaml")
    try:
        raw = cfg_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RecallError(f"Failed to read {cfg_path}: {exc}") from exc
    if not raw.strip():
        return {}
    try:
        loaded = cns_config.yaml_safe_load(raw)
    except yaml.YAMLError as exc:
        raise RecallError(f"Invalid YAML in {cfg_path}: {exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise RecallError(f"{cfg_path} must be a YAML mapping")
    return dict(loaded)


def _validate_embedding_endpoint(
    raw_url: str,
    *,
    doc_is_private: bool = False,
) -> tuple[str, str, int, str, str]:
    """Validate Tier-2 embedding URL via ``evaluate_recall_embedding_endpoint_gate`` + DNS/IP check.

    Returns ``(scheme, resolved_ip, port, host_header, path_and_query)``.
    """
    if not isinstance(raw_url, str) or not raw_url.strip():
        decision = evaluate_recall_embedding_endpoint_gate(
            scheme_http_or_https=False,
            has_credentials=False,
            resolves_loopback_only=False,
            redirects_disabled=True,
            doc_is_private=doc_is_private,
        )
        raise RecallSecurityError(f"Blocked empty embedding endpoint ({decision})")

    cleaned = raw_url.strip()
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in cleaned):
        raise RecallSecurityError("Embedding endpoint URL must not contain whitespace or control characters")

    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    scheme_ok = scheme in ("http", "https")
    has_creds = parsed.username is not None or parsed.password is not None

    if not scheme_ok or has_creds:
        decision = evaluate_recall_embedding_endpoint_gate(
            scheme_http_or_https=scheme_ok,
            has_credentials=has_creds,
            resolves_loopback_only=False,
            redirects_disabled=True,
            doc_is_private=doc_is_private,
        )
        raise RecallSecurityError(f"Blocked embedding endpoint ({decision})")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise RecallSecurityError("Embedding endpoint URL is missing a valid host")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise RecallSecurityError(f"Invalid port in embedding endpoint URL: {exc}") from exc

    unquoted_host = urllib.parse.unquote(hostname)
    resolved_ips: list[str] = []
    resolves_loopback_only = True

    parsed_lit = cns_webhooks._parse_ip_with_optional_scope(unquoted_host)
    if parsed_lit is not None:
        ip_obj, scope = parsed_lit
        if scope or cns_webhooks._classify_ip_class(ip_obj) != "loopback":
            resolves_loopback_only = False
        else:
            resolved_ips.append(str(ip_obj))
    else:
        try:
            addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except OSError:
            addr_infos = []
        if not addr_infos:
            resolves_loopback_only = False
        else:
            for info in addr_infos:
                sockaddr = info[4]
                if not sockaddr:
                    continue
                raw_ip = str(sockaddr[0])
                parsed_res = cns_webhooks._parse_ip_with_optional_scope(raw_ip)
                if parsed_res is None:
                    resolves_loopback_only = False
                    break
                ip_obj, scope = parsed_res
                if scope or cns_webhooks._classify_ip_class(ip_obj) != "loopback":
                    resolves_loopback_only = False
                    break
                if str(ip_obj) not in resolved_ips:
                    resolved_ips.append(str(ip_obj))
            if not resolved_ips:
                resolves_loopback_only = False

    decision = evaluate_recall_embedding_endpoint_gate(
        scheme_http_or_https=scheme_ok,
        has_credentials=has_creds,
        resolves_loopback_only=resolves_loopback_only,
        redirects_disabled=True,
        doc_is_private=doc_is_private,
    )
    if decision != "allow_loopback_embed":
        raise RecallSecurityError(f"Blocked embedding endpoint ({decision})")

    host_part = f"[{hostname}]" if ":" in hostname else hostname
    host_header = f"{host_part}:{port}" if parsed.port is not None else host_part
    path_and_query = parsed.path or "/v1/embeddings"
    if parsed.query:
        path_and_query = f"{path_and_query}?{parsed.query}"
    return scheme, resolved_ips[0], int(port), host_header, path_and_query


def _request_loopback_embeddings(
    *,
    scheme: str,
    resolved_ip: str,
    port: int,
    host_header: str,
    path_and_query: str,
    model: str,
    texts: list[str],
    timeout_seconds: float,
) -> list[list[float]]:
    """POST texts directly to a validated loopback IP via ``http.client`` (zero redirects, bounded body)."""
    eff_timeout = max(0.2, min(float(timeout_seconds), MAX_EMBED_TIMEOUT_SECONDS))
    payload = json.dumps({"model": model, "input": texts}).encode("utf-8")
    conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    http_conn = conn_cls(resolved_ip, port=port, timeout=eff_timeout)
    try:
        http_conn.request(
            "POST",
            path_and_query,
            body=payload,
            headers={
                "Host": host_header,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "eos-recall/1.6.0",
            },
        )
        resp = http_conn.getresponse()
        if 300 <= resp.status < 400:
            raise RecallSecurityError(f"Blocked HTTP {resp.status} redirect from local embedding endpoint")
        raw = resp.read(MAX_EMBED_RESPONSE_BYTES + 1)
        if len(raw) > MAX_EMBED_RESPONSE_BYTES:
            raise RecallError("Embedding endpoint response exceeded 2 MiB safety limit")
        if resp.status < 200 or resp.status >= 300:
            raise RecallError(f"Embedding endpoint returned HTTP {resp.status}")
    finally:
        http_conn.close()

    data = json.loads(raw.decode("utf-8"))
    vectors: list[list[float]] = []
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        for item in data["data"]:
            if isinstance(item, dict) and isinstance(item.get("embedding"), list):
                vectors.append([float(x) for x in item["embedding"]])
    elif isinstance(data, dict) and isinstance(data.get("embeddings"), list):
        for item in data["embeddings"]:
            if isinstance(item, list):
                vectors.append([float(x) for x in item])
    elif isinstance(data, dict) and isinstance(data.get("embedding"), list) and len(texts) == 1:
        vectors.append([float(x) for x in data["embedding"]])

    if len(vectors) != len(texts):
        raise RecallError(f"Embedding count mismatch: expected {len(texts)}, got {len(vectors)}")
    return vectors


def _window_text_for_embedding(
    title: str,
    body: str,
    *,
    window_chars: int = EMBED_CHUNK_WINDOW_CHARS,
    overlap_chars: int = EMBED_CHUNK_OVERLAP_CHARS,
    max_windows: int = EMBED_CHUNK_MAX_WINDOWS,
) -> list[str]:
    """Split long document text into overlapping windows so matches past char 4,000 are indexed."""
    clean_title = str(title or "").strip()
    clean_body = str(body or "")
    eff_win = max(256, int(window_chars))
    eff_overlap = max(0, min(int(overlap_chars), eff_win // 2))
    eff_max = max(1, int(max_windows))
    if len(clean_body) <= eff_win:
        return [f"{clean_title}\n{clean_body}" if clean_title else clean_body]
    stride = max(1, eff_win - eff_overlap)
    chunks: list[str] = []
    pos = 0
    while pos < len(clean_body) and len(chunks) < eff_max:
        slice_txt = clean_body[pos : pos + eff_win]
        chunks.append(f"{clean_title}\n{slice_txt}" if clean_title else slice_txt)
        if pos + eff_win >= len(clean_body):
            break
        pos += stride
    return chunks


def _estimate_embed_batch_limit(embed_dim: int, max_inputs: int = MAX_EMBED_BATCH_INPUTS) -> int:
    """Compute bounded micro-batch size keeping estimated JSON response <= 512 KiB."""
    eff_dim = max(16, int(embed_dim))
    bytes_per_vec = eff_dim * ESTIMATED_BYTES_PER_EMBED_FLOAT + 64
    by_bytes = max(1, TARGET_EMBED_BATCH_RESPONSE_BYTES // max(1, bytes_per_vec))
    return max(1, min(int(max_inputs), by_bytes))


def _is_oversize_or_timeout_embed_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError,)):
        return True
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in ("2 mib", "oversize", "too large", "http 413", "timeout", "timed out")
    )


def _embed_items_batched_resumable(
    *,
    conn: sqlite3.Connection,
    db_writable: bool,
    scheme: str,
    resolved_ip: str,
    port: int,
    host_header: str,
    path_and_query: str,
    model_name: str,
    timeout_seconds: float,
    pending_items: list[tuple[str, str, int, str]],
    embed_dim_hint: int,
    doc_chunk_vecs: dict[str, list[array[float]]],
    doc_vecs: dict[str, array[float]],
) -> dict[str, Any]:
    """Embed ``(doc_id, sha256, chunk_idx, text)`` in bounded micro-batches with auto-halving and immediate commits."""
    if db_writable:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS doc_chunk_vectors (
                doc_id TEXT NOT NULL,
                chunk_idx INTEGER NOT NULL,
                model TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                vec BLOB NOT NULL,
                PRIMARY KEY (doc_id, chunk_idx, model)
            )
            """
        )
    idx = 0
    total = len(pending_items)
    cur_dim = max(16, int(embed_dim_hint))
    batch_size = _estimate_embed_batch_limit(cur_dim, MAX_EMBED_BATCH_INPUTS)
    batches_run = 0
    halvings = 0
    last_error: str | None = None
    embedded_items = 0

    while idx < total:
        take = min(batch_size, total - idx)
        slice_items = pending_items[idx : idx + take]
        slice_texts = [item[3] for item in slice_items]
        try:
            embs = _request_loopback_embeddings(
                scheme=scheme,
                resolved_ip=resolved_ip,
                port=port,
                host_header=host_header,
                path_and_query=path_and_query,
                model=model_name,
                texts=slice_texts,
                timeout_seconds=timeout_seconds,
            )
        except RecallSecurityError:
            raise
        except Exception as exc:  # noqa: BLE001
            if _is_oversize_or_timeout_embed_error(exc) and take > 1:
                batch_size = max(1, take // 2)
                halvings += 1
                continue
            last_error = str(exc)
            break

        batches_run += 1
        if embs and embs[0]:
            observed_dim = len(embs[0])
            if observed_dim > cur_dim:
                cur_dim = observed_dim
                batch_size = min(batch_size, _estimate_embed_batch_limit(cur_dim, MAX_EMBED_BATCH_INPUTS))

        for (did, sha_val, chunk_idx, _txt), vec_list in zip(slice_items, embs):
            arr = array("f", vec_list)
            chunk_list = doc_chunk_vecs.setdefault(did, [])
            chunk_list.append(arr)
            if chunk_idx == 0 or did not in doc_vecs:
                doc_vecs[did] = arr
            if db_writable:
                conn.execute(
                    "INSERT OR REPLACE INTO doc_chunk_vectors(doc_id, chunk_idx, model, sha256, vec) VALUES (?, ?, ?, ?, ?)",
                    (did, int(chunk_idx), model_name, sha_val, arr.tobytes()),
                )
                if chunk_idx == 0:
                    conn.execute(
                        "INSERT OR REPLACE INTO doc_vectors(doc_id, model, sha256, vec) VALUES (?, ?, ?, ?)",
                        (did, model_name, sha_val, arr.tobytes()),
                    )
            embedded_items += 1

        if db_writable:
            conn.commit()
        idx += take

    return {
        "batches_run": batches_run,
        "batch_halvings": halvings,
        "embedded_items": embedded_items,
        "error": last_error,
        "complete": idx >= total,
    }


def _cosine_similarity(vec_a: array[float], vec_b: array[float]) -> float:
    if len(vec_a) != len(vec_b) or not vec_a:
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    denom = math.sqrt(norm_a) * math.sqrt(norm_b)
    if denom <= 0.0:
        return 0.0
    return dot / denom


def _build_fenced_hit(
    *,
    doc: dict[str, Any],
    author: str,
    local_handle: str,
    team_cfg: dict[str, Any] | None,
) -> dict[str, Any]:
    trust_tier = cns_security.compute_trust_tier(
        author or None,
        local_handle or None,
        team_cfg,
    )
    raw_summary = f"[{doc['kind']}:{doc['card_id']}] {doc['title']} — {doc['snippet']}".strip()
    single_line = " ".join(raw_summary.splitlines())
    fenced = cns_security.fence_untrusted(
        single_line,
        kind="recall_hit",
        author=author,
        trust_tier=trust_tier,
    )
    return {
        "doc_id": doc["doc_id"],
        "card_id": doc["card_id"],
        "epic_id": doc["epic_id"],
        "trust_tier": trust_tier,
        "author": author,
        "review_status": str(doc.get("review_status") or "unreviewed"),
        "reviewed_by": str(doc.get("reviewed_by") or ""),
        "reviewed_at": str(doc.get("reviewed_at") or ""),
        "provenance_tier": str(doc.get("provenance_tier") or "unverified_claim"),
        "provenance_tag": str(doc.get("provenance_tag") or doc.get("provenance_tier") or "unverified_claim"),
        "provenance_multiplier": float(doc.get("provenance_multiplier") or 1.0),
        "fenced_text": fenced,
    }


def _extract_semantic_cfg(raw_cfg: dict[str, Any]) -> tuple[bool, str, str, float]:
    sem = raw_cfg.get("semantic") if isinstance(raw_cfg.get("semantic"), dict) else raw_cfg
    if not isinstance(sem, dict):
        return False, "", "", MAX_EMBED_TIMEOUT_SECONDS
    endpoint = str(sem.get("endpoint") or sem.get("url") or "").strip()
    model = str(sem.get("model") or "nomic-embed-text").strip()
    timeout = float(sem.get("timeout_seconds") or sem.get("timeout") or 3.0)
    explicit_enabled = sem.get("enabled")
    if explicit_enabled is False:
        return False, endpoint, model, timeout
    return bool(endpoint), endpoint, model, timeout


def _search_bridges_pre_bfs_stripped(
    *,
    conn: sqlite3.Connection,
    anchor_ids: list[str],
    doc_records: dict[str, sqlite3.Row],
    meta_by_id: dict[str, dict[str, Any]],
    is_doc_live_private: Any,
    exclude_private: bool,
    is_static_export: bool,
    max_hops: int = DEFAULT_BRIDGE_MAX_HOPS,
    max_fanout: int = DEFAULT_BRIDGE_MAX_FANOUT,
    max_bridges: int = DEFAULT_BRIDGE_MAX_RESULTS,
    precomputed_allowed: set[str] | None = None,
    precomputed_private: dict[str, bool] | None = None,
    precomputed_edges: list[tuple[str, str, str, float]] | None = None,
) -> list[dict[str, Any]]:
    """Run bounded bidirectional BFS after stripping ALL private vertices and edges upfront."""
    if not anchor_ids or is_static_export:
        return []

    eff_max_hops = max(1, min(int(max_hops), DEFAULT_BRIDGE_MAX_HOPS))
    eff_max_fanout = max(1, int(max_fanout))
    eff_max_bridges = max(1, int(max_bridges))

    # Pre-BFS private vertex & edge stripping
    if precomputed_allowed is not None and precomputed_private is not None:
        allowed_nodes = precomputed_allowed
        private_flags = precomputed_private
    else:
        allowed_nodes = set()
        private_flags = {}
        for did, row in doc_records.items():
            priv = bool(is_doc_live_private(row, meta_by_id.get(did) or {}))
            private_flags[did] = priv
            if not (exclude_private and priv):
                allowed_nodes.add(did)

    adj: dict[str, list[tuple[str, str, str, float]]] = {}
    if precomputed_edges is not None:
        for src, dst, rel, wt in precomputed_edges:
            if src not in allowed_nodes or dst not in allowed_nodes:
                continue
            adj.setdefault(src, []).append((dst, rel, "out", wt))
            adj.setdefault(dst, []).append((src, rel, "in", wt))
    else:
        for edge_row in conn.execute("SELECT src_id, dst_id, rel, weight FROM edges").fetchall():
            src = str(edge_row["src_id"])
            dst = str(edge_row["dst_id"])
            rel = str(edge_row["rel"])
            wt = float(edge_row["weight"])
            if src not in allowed_nodes or dst not in allowed_nodes:
                continue
            adj.setdefault(src, []).append((dst, rel, "out", wt))
            adj.setdefault(dst, []).append((src, rel, "in", wt))

    for nid, nbrs in adj.items():
        nbrs.sort(key=lambda item: (-item[3], item[1], item[2], item[0]))
        if len(nbrs) > eff_max_fanout:
            adj[nid] = nbrs[:eff_max_fanout]

    def _short_label(did: str) -> str:
        row = doc_records.get(did)
        if row is not None and row["card_id"]:
            return str(row["card_id"])
        return did.split("/")[-1]

    def _render_path(nodes: list[str], steps: list[tuple[str, str, str, str]]) -> str:
        parts = [_short_label(nodes[0])]
        for _u, v, rel, direction in steps:
            arrow = f"--[{rel}]-->" if direction == "out" else f"<--[{rel}]--"
            parts.append(arrow)
            parts.append(_short_label(v))
        return " ".join(parts)

    anchor_set = [aid for aid in anchor_ids[:DEFAULT_ANCHOR_TOP_K] if aid in allowed_nodes]
    anchor_lookup = set(anchor_set)
    anchor_paths: list[dict[str, Any]] = []
    neighbor_paths: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, ...]] = set()

    for idx, start in enumerate(anchor_set):
        queue: deque[tuple[str, list[str], list[tuple[str, str, str, str]]]] = deque([(start, [start], [])])
        visited_at_depth: dict[str, int] = {start: 0}
        while queue:
            cur, nodes, steps = queue.popleft()
            if len(steps) >= eff_max_hops:
                continue
            for nxt, rel, direction, _wt in adj.get(cur, ()):
                if nxt in nodes:
                    continue
                next_depth = len(steps) + 1
                prev_depth = visited_at_depth.get(nxt)
                if prev_depth is not None and prev_depth < next_depth:
                    continue
                visited_at_depth[nxt] = next_depth
                new_nodes = nodes + [nxt]
                new_steps = steps + [(cur, nxt, rel, direction)]
                if next_depth < eff_max_hops:
                    queue.append((nxt, new_nodes, new_steps))

                # Deduplicate symmetric 1-hop or identical node-pair bridges
                if next_depth == 1:
                    canon_key: tuple[Any, ...] = ("1", tuple(sorted((start, nxt))), rel)
                else:
                    canon_key = ("2", tuple(sorted((start, nxt))), new_nodes[1])
                if canon_key in seen_keys:
                    continue

                any_priv_node = any(private_flags.get(n, False) for n in new_nodes)
                any_priv_hop = any(private_flags.get(n, False) for n in new_nodes[1:-1]) or any_priv_node
                gate_dec = evaluate_recall_visibility_gate(
                    is_static_export=is_static_export,
                    exclude_private=exclude_private,
                    doc_is_private=any_priv_node,
                    bridge_has_private_hop=any_priv_hop,
                )
                if gate_dec not in ("allow_public", "allow_private_local"):
                    continue

                seen_keys.add(canon_key)
                bridge_obj = {
                    "src_id": start,
                    "dst_id": nxt,
                    "src_label": _short_label(start),
                    "dst_label": _short_label(nxt),
                    "hops": next_depth,
                    "nodes": new_nodes,
                    "edges": [
                        {"src_id": u, "dst_id": v, "rel": r, "direction": d}
                        for u, v, r, d in new_steps
                    ],
                    "path_text": _render_path(new_nodes, new_steps),
                    "visibility_decision": gate_dec,
                    "connects_anchors": nxt in anchor_lookup and nxt != start,
                    "anchor_rank": idx,
                }
                if bridge_obj["connects_anchors"]:
                    anchor_paths.append(bridge_obj)
                else:
                    neighbor_paths.append(bridge_obj)

    anchor_paths.sort(key=lambda b: (b["hops"], b["anchor_rank"], b["path_text"]))
    neighbor_paths.sort(key=lambda b: (b["hops"], b["anchor_rank"], b["path_text"]))
    combined = (anchor_paths + neighbor_paths)[:eff_max_bridges]
    return combined


def _row_review_metadata(drow: sqlite3.Row, mdict: dict[str, Any]) -> tuple[str, str, str]:
    """Read ``(review_status, reviewed_by, reviewed_at)`` safely from ``docs`` row or ``meta_json``."""
    try:
        keys = set(drow.keys())
    except Exception:  # noqa: BLE001
        keys = set()
    raw_rs = str(drow["review_status"]).strip().lower() if "review_status" in keys else ""
    if not raw_rs:
        raw_rs = str(mdict.get("review_status") or "").strip().lower()
    if raw_rs in cns_review.VALID_REVIEW_STATUSES:
        rs = raw_rs
    else:
        rs = cns_review.normalize_review_status(
            {
                "review_status": raw_rs or None,
                "status": str(drow["status"]) if "status" in keys else "",
                "evidence": mdict.get("evidence"),
                "evidence_hashes": mdict.get("evidence_hashes"),
            }
        )
    rev_by = (
        str(drow["reviewed_by"] or "").strip()
        if "reviewed_by" in keys
        else str(mdict.get("reviewed_by") or "").strip()
    )
    rev_at = (
        str(drow["reviewed_at"] or "").strip()
        if "reviewed_at" in keys
        else str(mdict.get("reviewed_at") or "").strip()
    )
    if rs != "reviewed":
        return rs, "", ""
    return rs, rev_by, rev_at


def _row_provenance_metadata(
    drow: sqlite3.Row, mdict: dict[str, Any], rev_status: str
) -> tuple[str, str, bool, bool]:
    """Read ``(author, provenance_tier, has_receipt, receipt_sha_valid)`` from ``docs`` or ``meta_json``."""
    try:
        keys = set(drow.keys())
    except Exception:  # noqa: BLE001
        keys = set()
    author = (
        str(drow["author"] or "").strip()
        if "author" in keys and str(drow["author"] or "").strip()
        else str(mdict.get("author") or "").strip()
    )
    raw_tier = (
        str(drow["provenance_tier"] or "").strip().lower()
        if "provenance_tier" in keys
        else str(mdict.get("provenance_tier") or "").strip().lower()
    )
    has_receipt = (
        bool(int(drow["has_receipt"]))
        if "has_receipt" in keys
        else bool(mdict.get("has_receipt", False))
    )
    receipt_sha_valid = (
        bool(int(drow["receipt_sha_valid"]))
        if "receipt_sha_valid" in keys
        else bool(mdict.get("receipt_sha_valid", False))
    )
    if rev_status == "draft":
        tier = "draft_note"
    elif raw_tier in PROVENANCE_TIERS:
        tier = raw_tier
    elif receipt_sha_valid:
        tier = "verified_by_receipt"
    elif rev_status == "reviewed":
        tier = "human_reviewed"
    else:
        tier = "unverified_claim"
    return author, tier, has_receipt, receipt_sha_valid


def _scopes_require_shard_isolation(
    db_scopes: Iterable[str],
    viewer: cns_storage.ViewerContext,
) -> bool:
    """Return True when pooled ``fts_private`` / Hebbian tables cannot preserve noninterference.

    Classic binary repos (only ``public`` + ``local_private``) with binary
    viewers (``public_only`` or full ``local_cli``) keep the fast dual-table
    path. Any corpus with multiple distinct non-public scopes (e.g.
    ``repo_private`` + ``local_private`` or ``mount:client_a`` +
    ``mount:client_b``), any namespaced scope (``mount:*``/``tenant:*``/
    ``stream:*``), or any viewer with non-binary clearance (e.g.
    ``{"public", "repo_private"}`` excluding ``"local_private"``) MUST route
    through per-scope isolated ``SqliteRecallShardProvider`` shards.
    """
    non_public_db = {str(s) for s in db_scopes if s and str(s) != cns_storage.SCOPE_PUBLIC}
    if len(non_public_db) > 1:
        return True
    if any(":" in s for s in non_public_db):
        return True
    non_public_viewer = {str(s) for s in viewer.visible if s and str(s) != cns_storage.SCOPE_PUBLIC}
    if any(":" in s for s in non_public_viewer):
        return True
    if (
        cns_storage.SCOPE_REPO_PRIVATE in non_public_viewer
        and cns_storage.SCOPE_LOCAL_PRIVATE not in non_public_viewer
    ):
        return True
    return False


def _collect_distinct_table_scopes(conn: sqlite3.Connection, table_name: str) -> set[str]:
    """Return distinct ``scope_id`` values present in ``table_name`` if column exists."""
    existing = _get_existing_tables(conn)
    if table_name not in existing:
        return set()
    cols = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
    if "scope_id" not in cols:
        return set()
    out: set[str] = set()
    for row in conn.execute(f"SELECT DISTINCT scope_id FROM {table_name}").fetchall():
        raw = str(row[0] or "").strip()
        if raw:
            out.add(raw)
    return out


def _sync_visible_doc_scopes_to_shard_provider(
    conn: sqlite3.Connection,
    provider: Any,
    visible_scopes: Sequence[str],
    *,
    lattice: cns_storage.ScopeLattice,
    sidecar_map: Mapping[str, str] | None = None,
    sidecar_ok: bool = True,
    scope_floor: str | None = None,
    repo_root: Path | None = None,
    mount_registry: Any = None,
) -> list[str]:
    """Lazily mirror ONLY ``visible_scopes`` doc rows/chunks/edges into per-scope shards.

    Never reads rows from scopes outside ``visible_scopes`` so hidden-scope
    mutations leave visible shard signatures and bytes 100% untouched.
    Preserves Hebbian tables (``edge_reinforcement``, ``recall_recent_exposures``,
    ``consumed_exposures``) across corpus refreshes.
    """
    if not sidecar_ok:
        return []
    existing = _get_existing_tables(conn)
    if "docs" not in existing:
        return []
    visible_set = set(visible_scopes)
    has_scope_col = _docs_has_scope_column(conn)
    if not has_scope_col:
        return []

    eff_has_non_public_mount = (
        _registry_has_non_public_posix_mount(mount_registry)
        if mount_registry is not None and repo_root is not None
        else False
    )
    doc_mount_cache: dict[str, str | None] = {}
    sc_sql, sc_params = _scope_in_sql("scope_id", visible_scopes)
    all_visible_doc_scopes: dict[str, str] = {}
    orig_is_pub_by_id: dict[str, bool] = {}
    docs_by_scope: dict[str, list[dict[str, Any]]] = {sc: [] for sc in visible_scopes}
    for drow in conn.execute(f"SELECT * FROM docs WHERE {sc_sql} ORDER BY doc_id ASC", sc_params).fetchall():
        dd = dict(drow)
        did = str(dd["doc_id"])
        orig_sc = str(dd.get("scope_id") or cns_storage.SCOPE_PUBLIC)
        rel_p = str(dd.get("rel_path") or "").replace("\\", "/").lstrip("/")
        eff_doc_floor = None if (rel_p and _is_local_private_rel_posix(rel_p)) else scope_floor
        sc = _clamp_scope_with_floor_or_none(orig_sc, eff_doc_floor, lattice)
        if sc is None:
            continue
        if eff_has_non_public_mount and repo_root is not None and mount_registry is not None:
            if rel_p and not os.path.isabs(rel_p):
                if rel_p not in doc_mount_cache:
                    doc_mount_cache[rel_p] = _mount_default_scope_for_path(mount_registry, repo_root / rel_p)
                m_ov = doc_mount_cache[rel_p]
                if m_ov == _SCOPE_CONFLICT:
                    continue
                if m_ov is not None:
                    sc = _clamp_scope_with_floor_or_none(sc, m_ov, lattice)
                    if sc is None:
                        continue
        if sidecar_map:
            sc_ov = _sidecar_scope_for_rel(str(dd.get("rel_path") or ""), sidecar_map)
            if sc_ov == _SCOPE_CONFLICT:
                continue
            if sc_ov is not None:
                sc = _clamp_scope_with_floor_or_none(sc, sc_ov, lattice)
                if sc is None:
                    continue
        if sc != orig_sc:
            dd["scope_id"] = sc
            if sc != cns_storage.SCOPE_PUBLIC:
                dd["is_private"] = 1
        if sc not in visible_set:
            continue
        orig_is_pub_by_id[did] = orig_sc == cns_storage.SCOPE_PUBLIC
        all_visible_doc_scopes[did] = sc
        docs_by_scope.setdefault(sc, []).append(dd)

    meta_by_id: dict[str, dict[str, Any]] = {}
    if "doc_meta" in existing and all_visible_doc_scopes:
        doc_ids_all = sorted(all_visible_doc_scopes.keys())
        for chunk_start in range(0, len(doc_ids_all), 400):
            batch = doc_ids_all[chunk_start : chunk_start + 400]
            ph = ",".join("?" for _ in batch)
            for mrow in conn.execute(
                f"SELECT doc_id, meta_json FROM doc_meta WHERE doc_id IN ({ph})",
                batch,
            ).fetchall():
                try:
                    meta_by_id[str(mrow["doc_id"])] = json.loads(str(mrow["meta_json"] or "{}"))
                except ValueError:
                    meta_by_id[str(mrow["doc_id"])] = {}

    chunks_by_id: dict[str, list[tuple[int, str, str, str]]] = {}
    if all_visible_doc_scopes:
        for ctbl, wanted_pub in (("doc_chunks", True), ("doc_chunks_private", False)):
            if ctbl not in existing:
                continue
            target_ids = sorted(
                did
                for did in all_visible_doc_scopes
                if orig_is_pub_by_id.get(did, True) == wanted_pub
            )
            for chunk_start in range(0, len(target_ids), 400):
                batch = target_ids[chunk_start : chunk_start + 400]
                ph = ",".join("?" for _ in batch)
                for crow in conn.execute(
                    f"SELECT doc_id, chunk_idx, title, body, tokens_meta FROM {ctbl} "
                    f"WHERE doc_id IN ({ph}) ORDER BY doc_id ASC, chunk_idx ASC",
                    batch,
                ).fetchall():
                    chunks_by_id.setdefault(str(crow["doc_id"]), []).append(
                        (
                            int(crow["chunk_idx"]),
                            str(crow["title"] or ""),
                            str(crow["body"] or ""),
                            str(crow["tokens_meta"] or ""),
                        )
                    )

    edges_by_scope: dict[str, list[tuple[str, str, str, float, str]]] = {sc: [] for sc in visible_scopes}
    if "edges" in existing and all_visible_doc_scopes:
        doc_ids_all = sorted(all_visible_doc_scopes.keys())
        for chunk_start in range(0, len(doc_ids_all), 400):
            batch = doc_ids_all[chunk_start : chunk_start + 400]
            ph = ",".join("?" for _ in batch)
            for erow in conn.execute(
                f"SELECT src_id, dst_id, rel, weight FROM edges "
                f"WHERE src_id IN ({ph}) ORDER BY src_id ASC, dst_id ASC, rel ASC",
                batch,
            ).fetchall():
                src_id = str(erow["src_id"])
                dst_id = str(erow["dst_id"])
                src_sc = all_visible_doc_scopes.get(src_id)
                dst_sc = all_visible_doc_scopes.get(dst_id)
                if src_sc is None or dst_sc is None:
                    continue
                if not lattice.allows_downward_ref(src_sc, dst_sc):
                    continue
                edges_by_scope.setdefault(src_sc, []).append(
                    (src_id, dst_id, str(erow["rel"]), float(erow["weight"]), dst_sc)
                )

    synced: list[str] = []
    for sc in sorted(visible_set):
        sc_docs = docs_by_scope.get(sc, [])
        sc_edges = edges_by_scope.get(sc, [])
        h = hashlib.sha256()
        h.update(f"scope:{sc}\n".encode("utf-8"))
        for dd in sc_docs:
            did = str(dd["doc_id"])
            h.update(
                json.dumps(
                    [
                        did,
                        dd.get("sha256"),
                        dd.get("mtime_ns"),
                        dd.get("status"),
                        dd.get("visibility"),
                        dd.get("is_private"),
                        dd.get("standing"),
                        dd.get("updated_epoch"),
                        dd.get("rel_path"),
                        dd.get("title"),
                        dd.get("body"),
                        dd.get("tokens_meta"),
                        dd.get("review_status"),
                        dd.get("reviewed_by"),
                        dd.get("reviewed_at"),
                        dd.get("author"),
                        dd.get("provenance_tier"),
                        dd.get("has_receipt"),
                        dd.get("receipt_sha_valid"),
                        meta_by_id.get(did) or {},
                        chunks_by_id.get(did) or [],
                    ],
                    sort_keys=True,
                    ensure_ascii=False,
                    default=str,
                ).encode("utf-8")
            )
            h.update(b"\n")
        for edge_tup in sc_edges:
            h.update(json.dumps(list(edge_tup), ensure_ascii=False).encode("utf-8"))
            h.update(b"\n")
        sig = h.hexdigest()

        sconn = provider.open_shard(sc)
        prev_row = sconn.execute(
            "SELECT value FROM shard_meta WHERE key = 'source_doc_sync_sig'"
        ).fetchone()
        if prev_row is not None and str(prev_row[0]) == sig:
            continue

        # Evict Hebbian exposures/reinforcements for doc_ids removed or narrowed out of this scope.
        prior_doc_ids = {str(r[0]) for r in sconn.execute("SELECT doc_id FROM docs").fetchall()}
        curr_doc_ids = {str(dd["doc_id"]) for dd in sc_docs}
        for stale_did in sorted(prior_doc_ids - curr_doc_ids):
            live_sc = all_visible_doc_scopes.get(stale_did)
            if live_sc is not None and lattice.allows_downward_ref(sc, live_sc):
                continue
            sconn.execute(
                "DELETE FROM recall_recent_exposures "
                "WHERE target_doc_id = ? OR src_id = ? OR dst_id = ?",
                (stale_did, stale_did, stale_did),
            )
            sconn.execute(
                "DELETE FROM edge_reinforcement WHERE src_id = ? OR dst_id = ?",
                (stale_did, stale_did),
            )

        # Wipe only document/edge projection tables in this scope; preserve admissible Hebbian state.
        sconn.execute("DELETE FROM docs")
        sconn.execute("DELETE FROM doc_meta")
        sconn.execute("DELETE FROM doc_chunks")
        sconn.execute("DELETE FROM fts_docs")
        sconn.execute("DELETE FROM shard_edges")
        sconn.commit()

        for dd in sc_docs:
            did = str(dd["doc_id"])
            dd["scope_id"] = sc
            ch_list = [
                {
                    "chunk_idx": c_idx,
                    "title": c_t,
                    "body": c_b,
                    "tokens_meta": c_m,
                }
                for c_idx, c_t, c_b, c_m in chunks_by_id.get(did, ())
            ]
            provider.upsert_doc(sc, dd, meta=meta_by_id.get(did) or {}, chunks=ch_list or None)
        for src_id, dst_id, rel, wt, dst_sc in sc_edges:
            provider.upsert_edge(sc, src_id, dst_id, rel, wt, target_scope=dst_sc)
        sconn.execute(
            "INSERT OR REPLACE INTO shard_meta(key, value) VALUES ('source_doc_sync_sig', ?)",
            (sig,),
        )
        sconn.commit()
        provider.flush(sc)
        synced.append(sc)
    return synced


def _sync_visible_card_scopes_to_shard_provider(
    conn: sqlite3.Connection,
    provider: Any,
    visible_scopes: Sequence[str],
    *,
    card_scope_fn: Callable[[str, str, str], str | None] | None = None,
    epic_scope_fn: Callable[[str, str], str | None] | None = None,
) -> list[str]:
    """Lazily mirror ONLY ``visible_scopes`` card/epic rows (+ FTS bodies) into per-scope shards."""
    existing = _get_existing_tables(conn)
    if "card_index" not in existing:
        return []
    visible_set = set(visible_scopes)
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(card_index)").fetchall()}
    if "scope_id" not in cols:
        return []

    sc_sql, sc_params = _scope_in_sql("scope_id", visible_scopes)
    cards_by_scope: dict[str, list[dict[str, Any]]] = {sc: [] for sc in visible_scopes}
    rids_by_pub: dict[bool, list[int]] = {True: [], False: []}
    for crow in conn.execute(
        f"SELECT * FROM card_index WHERE {sc_sql} ORDER BY path ASC",
        sc_params,
    ).fetchall():
        cd = dict(crow)
        orig_sc = str(cd.get("scope_id") or cns_storage.SCOPE_PUBLIC)
        if orig_sc not in visible_set:
            continue
        eff_sc = (
            card_scope_fn(str(cd.get("path") or ""), str(cd.get("epic_dir") or ""), orig_sc)
            if card_scope_fn is not None
            else orig_sc
        )
        if eff_sc is None or eff_sc not in visible_set:
            continue
        cd["scope_id"] = eff_sc
        if eff_sc != cns_storage.SCOPE_PUBLIC:
            cd["is_private"] = 1
        cards_by_scope.setdefault(eff_sc, []).append(cd)
        rids_by_pub[orig_sc == cns_storage.SCOPE_PUBLIC].append(int(cd["rid"]))

    fts_text_by_rid: dict[int, tuple[str, str]] = {}
    for is_pub, ctbl in ((True, "card_fts_public"), (False, "card_fts_private")):
        if ctbl not in existing:
            continue
        rids = sorted(set(rids_by_pub[is_pub]))
        for chunk_start in range(0, len(rids), 400):
            batch = rids[chunk_start : chunk_start + 400]
            ph = ",".join("?" for _ in batch)
            for frow in conn.execute(
                f"SELECT rowid, body, tokens_meta FROM {ctbl} WHERE rowid IN ({ph})",
                batch,
            ).fetchall():
                fts_text_by_rid[int(frow[0])] = (str(frow[1] or ""), str(frow[2] or ""))

    epics_by_scope: dict[str, list[dict[str, Any]]] = {sc: [] for sc in visible_scopes}
    if "epic_index" in existing:
        ep_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(epic_index)").fetchall()}
        if "scope_id" in ep_cols:
            for erow in conn.execute(
                f"SELECT * FROM epic_index WHERE {sc_sql} ORDER BY epic_dir ASC",
                sc_params,
            ).fetchall():
                ed = dict(erow)
                orig_sc = str(ed.get("scope_id") or cns_storage.SCOPE_PUBLIC)
                if orig_sc not in visible_set:
                    continue
                eff_sc = (
                    epic_scope_fn(str(ed.get("epic_dir") or ""), orig_sc)
                    if epic_scope_fn is not None
                    else orig_sc
                )
                if eff_sc is None or eff_sc not in visible_set:
                    continue
                ed["scope_id"] = eff_sc
                if eff_sc != cns_storage.SCOPE_PUBLIC:
                    ed["is_private"] = 1
                epics_by_scope.setdefault(eff_sc, []).append(ed)

    synced: list[str] = []
    for sc in sorted(visible_set):
        sc_cards = cards_by_scope.get(sc, [])
        sc_epics = epics_by_scope.get(sc, [])
        h = hashlib.sha256()
        h.update(f"cards_scope:{sc}\n".encode("utf-8"))
        for cd in sc_cards:
            b_txt, t_txt = fts_text_by_rid.get(int(cd["rid"]), ("", ""))
            h.update(
                json.dumps(
                    [
                        cd.get("path"),
                        cd.get("uid"),
                        cd.get("epic_id"),
                        cd.get("card_id"),
                        cd.get("title"),
                        cd.get("status"),
                        cd.get("stage"),
                        cd.get("kind"),
                        cd.get("severity"),
                        cd.get("stream"),
                        cd.get("stream_aliases_json"),
                        cd.get("owner"),
                        cd.get("agent"),
                        cd.get("visibility"),
                        cd.get("fast_filed"),
                        cd.get("tags_json"),
                        cd.get("updated"),
                        cd.get("updated_epoch"),
                        cd.get("provenance_tier"),
                        cd.get("ord"),
                        cd.get("mtime"),
                        cd.get("size"),
                        b_txt,
                        t_txt,
                    ],
                    ensure_ascii=False,
                    default=str,
                ).encode("utf-8")
            )
            h.update(b"\n")
        for ed in sc_epics:
            h.update(
                json.dumps(
                    [ed.get("epic_dir"), ed.get("epic_id"), ed.get("title"), ed.get("status"), ed.get("mtime"), ed.get("size")],
                    ensure_ascii=False,
                    default=str,
                ).encode("utf-8")
            )
            h.update(b"\n")
        sig = h.hexdigest()

        sconn = provider.open_shard(sc)
        prev_row = sconn.execute(
            "SELECT value FROM shard_meta WHERE key = 'source_card_sync_sig'"
        ).fetchone()
        if prev_row is not None and str(prev_row[0]) == sig:
            continue

        sconn.execute("DELETE FROM card_index")
        sconn.execute("DELETE FROM card_fts")
        sconn.execute("DELETE FROM epic_index")
        sconn.commit()

        for ed in sc_epics:
            ed["scope_id"] = sc
            provider.upsert_epic(sc, ed)
        for cd in sc_cards:
            b_txt, t_txt = fts_text_by_rid.get(int(cd["rid"]), ("", ""))
            cd["scope_id"] = sc
            provider.upsert_card(sc, cd, body=b_txt, tokens_meta=t_txt)
        sconn.execute(
            "INSERT OR REPLACE INTO shard_meta(key, value) VALUES ('source_card_sync_sig', ?)",
            (sig,),
        )
        sconn.commit()
        provider.flush(sc)
        synced.append(sc)
    return synced


def _build_sharded_bridges(
    *,
    anchor_ids: Sequence[str],
    doc_records: Mapping[str, Mapping[str, Any]],
    doc_scopes: Mapping[str, str],
    allowed_nodes: set[str],
    allowed_edges: Sequence[tuple[str, str, str, float]],
    lattice: cns_storage.ScopeLattice,
    viewer: cns_storage.ViewerContext,
    exclude_private: bool,
    is_static_export: bool,
    max_hops: int = DEFAULT_BRIDGE_MAX_HOPS,
    max_fanout: int = DEFAULT_BRIDGE_MAX_FANOUT,
    max_bridges: int = DEFAULT_BRIDGE_MAX_RESULTS,
) -> list[dict[str, Any]]:
    """Build downward-admissible 1-hop/2-hop bridges across visible shard edges."""
    eff_max_hops = max(1, min(2, int(max_hops)))
    eff_max_fanout = max(1, int(max_fanout))
    eff_max_bridges = max(0, int(max_bridges))
    if eff_max_bridges == 0 or not anchor_ids:
        return []

    adj: dict[str, list[tuple[str, str, str, float]]] = {}
    for src, dst, rel, wt in allowed_edges:
        if src not in allowed_nodes or dst not in allowed_nodes:
            continue
        src_sc = doc_scopes.get(src)
        dst_sc = doc_scopes.get(dst)
        if src_sc is None or dst_sc is None:
            continue
        if not lattice.allows_downward_ref(src_sc, dst_sc):
            continue
        adj.setdefault(src, []).append((dst, rel, "out", wt))
        adj.setdefault(dst, []).append((src, rel, "in", wt))

    for nid, nbrs in adj.items():
        nbrs.sort(key=lambda item: (-item[3], item[1], item[2], item[0]))
        if len(nbrs) > eff_max_fanout:
            adj[nid] = nbrs[:eff_max_fanout]

    def _short_label(did: str) -> str:
        row = doc_records.get(did)
        if row is not None and row.get("card_id"):
            return str(row["card_id"])
        return did.split("/")[-1]

    def _render_path(nodes: list[str], steps: list[tuple[str, str, str, str]]) -> str:
        parts = [_short_label(nodes[0])]
        for _u, v, rel, direction in steps:
            arrow = f"--[{rel}]-->" if direction == "out" else f"<--[{rel}]--"
            parts.append(arrow)
            parts.append(_short_label(v))
        return " ".join(parts)

    anchor_set = [aid for aid in anchor_ids[:DEFAULT_ANCHOR_TOP_K] if aid in allowed_nodes]
    anchor_lookup = set(anchor_set)
    anchor_paths: list[dict[str, Any]] = []
    neighbor_paths: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, ...]] = set()

    for idx, start in enumerate(anchor_set):
        queue: deque[tuple[str, list[str], list[tuple[str, str, str, str]]]] = deque([(start, [start], [])])
        visited_at_depth: dict[str, int] = {start: 0}
        while queue:
            cur, nodes, steps = queue.popleft()
            if len(steps) >= eff_max_hops:
                continue
            for nxt, rel, direction, _wt in adj.get(cur, ()):
                if nxt in nodes:
                    continue
                next_depth = len(steps) + 1
                prev_depth = visited_at_depth.get(nxt)
                if prev_depth is not None and prev_depth < next_depth:
                    continue
                visited_at_depth[nxt] = next_depth
                new_nodes = nodes + [nxt]
                new_steps = steps + [(cur, nxt, rel, direction)]
                if next_depth < eff_max_hops:
                    queue.append((nxt, new_nodes, new_steps))

                if next_depth == 1:
                    canon_key: tuple[Any, ...] = ("1", tuple(sorted((start, nxt))), rel)
                else:
                    canon_key = ("2", tuple(sorted((start, nxt))), new_nodes[1])
                if canon_key in seen_keys:
                    continue

                node_scopes = [doc_scopes[n] for n in new_nodes if n in doc_scopes]
                bridge_lub = (
                    lattice.least_upper_bound(*tuple(dict.fromkeys(node_scopes)))
                    if node_scopes
                    else cns_storage.SCOPE_PUBLIC
                )
                if node_scopes and bridge_lub is None:
                    continue
                any_priv_node = any(doc_scopes.get(n) != cns_storage.SCOPE_PUBLIC for n in new_nodes)
                any_priv_hop = any(doc_scopes.get(n) != cns_storage.SCOPE_PUBLIC for n in new_nodes[1:-1]) or any_priv_node
                gate_dec = evaluate_recall_visibility_gate(
                    is_static_export=is_static_export,
                    exclude_private=exclude_private,
                    doc_is_private=any_priv_node,
                    bridge_has_private_hop=any_priv_hop,
                    viewer=viewer,
                    doc_scope=bridge_lub or cns_storage.SCOPE_PUBLIC,
                    bridge_scopes=node_scopes,
                )
                if gate_dec not in ("allow_public", "allow_private_local"):
                    continue

                seen_keys.add(canon_key)
                bridge_obj = {
                    "src_id": start,
                    "dst_id": nxt,
                    "src_label": _short_label(start),
                    "dst_label": _short_label(nxt),
                    "hops": next_depth,
                    "nodes": new_nodes,
                    "edges": [
                        {"src_id": u, "dst_id": v, "rel": r, "direction": d}
                        for u, v, r, d in new_steps
                    ],
                    "path_text": _render_path(new_nodes, new_steps),
                    "visibility_decision": gate_dec,
                    "connects_anchors": nxt in anchor_lookup and nxt != start,
                    "anchor_rank": idx,
                }
                if bridge_obj["connects_anchors"]:
                    anchor_paths.append(bridge_obj)
                else:
                    neighbor_paths.append(bridge_obj)

    anchor_paths.sort(key=lambda b: (b["hops"], b["anchor_rank"], b["path_text"]))
    neighbor_paths.sort(key=lambda b: (b["hops"], b["anchor_rank"], b["path_text"]))
    return (anchor_paths + neighbor_paths)[:eff_max_bridges]


def _query_recall_via_shard_provider(
    *,
    root: Path,
    shard_provider: Any,
    eff_viewer: cns_storage.ViewerContext,
    query: str,
    limit: int,
    epic: str | None,
    reviewed_only: bool,
    no_decay: bool,
    half_life_days: float,
    eff_decay_floor: float,
    eff_graph_weight: float,
    eff_ppr_alpha: float,
    eff_reinforce: bool,
    eff_exclude_private: bool,
    eff_static: bool,
    gate_base: str,
    caller_scope: str | None,
    lattice: cns_storage.ScopeLattice | None,
    live_sidecar_map: Mapping[str, str] | None = None,
    live_sidecar_ok: bool | None = None,
    mount_registry: Any = None,
) -> dict[str, Any]:
    """Execute full ``query_recall`` semantics over per-scope isolated shards.

    Computes pre-truncation BM25 candidates strictly inside each visible shard,
    fuses via scope-invariant RRF, resolves downward-admissible
    ``superseded_redirects`` and ``bridges`` from ``shard_edges``, records
    Hebbian reinforcement/exposures under the 7-input LUB noninterference rule,
    and returns the full standard ``query_recall`` schema including
    ``fenced_hits`` and ``meta["source_id"]``.
    """
    shards_mod = _load_recall_shards_module()
    eff_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
    eff_caller_scope = (
        cns_storage.normalize_scope_id(caller_scope)
        if caller_scope is not None and str(caller_scope).strip()
        else None
    )
    eff_limit = max(1, int(limit))
    eff_rrf_k = DEFAULT_RRF_K
    now_epoch = datetime.now(timezone.utc).timestamp()

    try:
        eff_cfg = cns_config.load_repo_config(repo_root=root)
        multi_user = cns_config.is_multi_user_mode(eff_cfg)
        team_cfg = cns_config.load_team_config(eff_cfg) if multi_user else None
        local_id = cns_config.resolve_local_identity(root, eff_cfg) if multi_user else {}
        local_handle = str(local_id.get("handle") or "").strip()
    except Exception:  # noqa: BLE001
        team_cfg = None
        local_handle = ""

    if live_sidecar_map is None or live_sidecar_ok is None or mount_registry is None:
        loaded_smap, loaded_sok, loaded_reg, loaded_mounts_ok, _loaded_non_pub = (
            _load_live_card_index_scope_guards(root)
        )
        eff_sidecar_map: Mapping[str, str] = live_sidecar_map if live_sidecar_map is not None else loaded_smap
        eff_sidecar_ok = bool(live_sidecar_ok) if live_sidecar_ok is not None else loaded_sok
        eff_mreg_loaded = mount_registry if mount_registry is not None else loaded_reg
        eff_mounts_ok = True if mount_registry is not None else loaded_mounts_ok
    else:
        eff_sidecar_map = live_sidecar_map
        eff_sidecar_ok = bool(live_sidecar_ok)
        eff_mreg_loaded = mount_registry
        eff_mounts_ok = True

    if not eff_sidecar_ok or not eff_mounts_ok:
        return {
            "query": query,
            "groups": {k: [] for k in _GROUP_KEYS},
            "anchors": [],
            "bridges": [],
            "fenced_hits": [],
            "meta": {
                "schema_version": SCHEMA_VERSION,
                "source_id": cns_config.format_source_id(root, "recall"),
                "total_hits": 0,
                "bridge_count": 0,
                "exclude_private": bool(eff_exclude_private),
                "reviewed_only": bool(reviewed_only),
                "is_static_export": bool(eff_static),
                "no_decay": bool(no_decay),
                "semantic_used": False,
                "semantic_error": None,
                "half_life_days": float(half_life_days),
                "decay_floor": eff_decay_floor,
                "graph_weight": eff_graph_weight,
                "ppr_iters": 0,
                "ppr_alpha": eff_ppr_alpha,
                "reinforce_enabled": eff_reinforce,
                "hebbian_edges_boosted": 0,
                "hebbian_edges_reinforced": 0,
                "hebbian_neighbor_exposures_recorded": 0,
                "salience_applied": False,
                "contradictions": [],
                "refutations": [],
                "superseded_redirects": [],
                "visibility_decision": "deny_private_doc",
            },
        }

    repo_scope_floor = _effective_default_repo_scope_floor(eff_mreg_loaded)
    eff_has_non_public_mount = (
        _registry_has_non_public_posix_mount(eff_mreg_loaded)
        if eff_mreg_loaded is not None
        else False
    )
    shard_doc_mount_cache: dict[str, str | None] = {}
    repo_root_res = Path(os.path.realpath(str(root)))
    mount_roots: dict[str, Path] = {}
    if eff_sidecar_map and eff_mreg_loaded is not None:
        try:
            for mid in eff_mreg_loaded.list_mounts():
                mreg = eff_mreg_loaded.get_mount(mid)
                m_rp = getattr(mreg, "root_path", None)
                if m_rp is not None:
                    mount_roots[str(mid)] = Path(os.path.realpath(str(m_rp)))
        except Exception:  # noqa: BLE001
            mount_roots = {}

    visible_shards = shards_mod._visible_unlocked_shards(shard_provider, eff_viewer)
    fts_query = shards_mod.tokenize_fts5_query(query)

    doc_records: dict[str, dict[str, Any]] = {}
    doc_scopes: dict[str, str] = {}
    allowed_nodes: set[str] = set()
    fused_pre_trunc: dict[str, dict[str, Any]] = {}
    raw_shard_edges: list[tuple[str, str, str, float, str, str]] = []
    hebbian_rows: dict[tuple[str, str, str], tuple[float, float]] = {}

    if visible_shards:
        per_shard_limit = max(eff_limit * 6, 60)
        for sc in visible_shards:
            sconn = shard_provider.open_shard(sc)
            shard_meta_by_id: dict[str, dict[str, Any]] = {}
            if eff_sidecar_map:
                for mrow in sconn.execute("SELECT doc_id, meta_json FROM doc_meta").fetchall():
                    try:
                        parsed_m = json.loads(str(mrow["meta_json"] or "{}"))
                    except Exception:  # noqa: BLE001
                        parsed_m = {}
                    shard_meta_by_id[str(mrow["doc_id"])] = parsed_m if isinstance(parsed_m, dict) else {}
            for drow in sconn.execute("SELECT * FROM docs WHERE scope_id = ?", (sc,)).fetchall():
                dd = dict(drow)
                did = str(dd["doc_id"])
                if str(dd.get("scope_id")) != sc:
                    continue
                if not eff_sidecar_ok:
                    continue
                rel_p_sh = str(dd.get("rel_path") or "").replace("\\", "/").lstrip("/")
                doc_mount_id = str(dd.get("mount_id") or "")
                eff_sh_floor = (
                    None
                    if (
                        rel_p_sh
                        and doc_mount_id in ("", cns_storage.DEFAULT_MOUNT)
                        and _is_local_private_rel_posix(rel_p_sh)
                    )
                    else repo_scope_floor
                )
                eff_doc_sc = _clamp_scope_with_floor_or_none(sc, eff_sh_floor, eff_lattice)
                if eff_doc_sc is None:
                    continue
                if eff_has_non_public_mount and eff_mreg_loaded is not None:
                    if rel_p_sh and not os.path.isabs(rel_p_sh):
                        if rel_p_sh not in shard_doc_mount_cache:
                            shard_doc_mount_cache[rel_p_sh] = _mount_default_scope_for_path(
                                eff_mreg_loaded, root / rel_p_sh
                            )
                        m_ov_sh = shard_doc_mount_cache[rel_p_sh]
                        if m_ov_sh == _SCOPE_CONFLICT:
                            continue
                        if m_ov_sh is not None:
                            eff_doc_sc = _clamp_scope_with_floor_or_none(eff_doc_sc, m_ov_sh, eff_lattice)
                            if eff_doc_sc is None:
                                continue
                if eff_sidecar_map:
                    sc_ov = _sidecar_scope_for_shard_doc(
                        dd,
                        shard_meta_by_id.get(did),
                        repo_root_res=repo_root_res,
                        mount_roots=mount_roots,
                        scope_map=eff_sidecar_map,
                    )
                    if sc_ov == _SCOPE_CONFLICT:
                        continue
                    if sc_ov is not None:
                        eff_doc_sc = _clamp_scope_with_floor_or_none(eff_doc_sc, sc_ov, eff_lattice)
                        if eff_doc_sc is None:
                            continue
                if eff_doc_sc != sc:
                    dd["scope_id"] = eff_doc_sc
                    if eff_doc_sc != cns_storage.SCOPE_PUBLIC:
                        dd["is_private"] = 1
                doc_records[did] = dd
                doc_scopes[did] = eff_doc_sc
                if not eff_viewer.can_see(eff_doc_sc):
                    continue
                if reviewed_only and str(dd.get("review_status") or "") != "reviewed":
                    continue
                allowed_nodes.add(did)

            if fts_query:
                shard_hits = shards_mod._query_single_shard_docs(
                    sconn,
                    sc,
                    fts_query=fts_query,
                    epic=epic,
                    reviewed_only=bool(reviewed_only),
                    per_shard_limit=per_shard_limit,
                )
                allowed_hits = [item for item in shard_hits if str(item["doc_id"]) in allowed_nodes]
                for rank_idx, item in enumerate(allowed_hits, start=1):
                    rrf_contrib = 1.0 / float(eff_rrf_k + rank_idx)
                    did = str(item["doc_id"])
                    eff_hit_sc = doc_scopes.get(did, sc)
                    existing_h = fused_pre_trunc.get(did)
                    if existing_h is None:
                        entry = dict(item)
                        entry["scope_id"] = eff_hit_sc
                        entry["is_private"] = bool(eff_hit_sc != cns_storage.SCOPE_PUBLIC) or bool(
                            item.get("is_private")
                        )
                        entry["shard_rank"] = rank_idx
                        entry["score"] = rrf_contrib
                        entry["rrf_score"] = rrf_contrib
                        entry["lexical_score"] = rrf_contrib
                        entry["group"] = _classify_doc_group(
                            kind=str(item.get("kind") or "doc"),
                            status=str(item.get("status") or ""),
                            standing=int(bool(item.get("standing", False))),
                        )
                        entry["visibility_decision"] = (
                            "allow_public" if eff_hit_sc == cns_storage.SCOPE_PUBLIC else "allow_private_local"
                        )
                        fused_pre_trunc[did] = entry
                    else:
                        existing_h["score"] = float(existing_h["score"]) + rrf_contrib
                        existing_h["rrf_score"] = float(existing_h["rrf_score"]) + rrf_contrib
                        existing_h["lexical_score"] = float(existing_h["lexical_score"]) + rrf_contrib

            for erow in sconn.execute(
                "SELECT src_id, dst_id, rel, weight, target_scope FROM shard_edges"
            ).fetchall():
                raw_shard_edges.append(
                    (
                        str(erow["src_id"]),
                        str(erow["dst_id"]),
                        str(erow["rel"]),
                        float(erow["weight"]),
                        sc,
                        str(erow["target_scope"] or sc),
                    )
                )

            for hrow in sconn.execute(
                "SELECT src_id, dst_id, rel, hits, last_traversed_epoch FROM edge_reinforcement"
            ).fetchall():
                hkey = (str(hrow["src_id"]), str(hrow["dst_id"]), str(hrow["rel"]))
                h_hits = float(hrow["hits"])
                h_ep = float(hrow["last_traversed_epoch"])
                prev_h = hebbian_rows.get(hkey)
                if prev_h is None or h_ep > prev_h[1]:
                    hebbian_rows[hkey] = (h_hits, h_ep)

    # Pre-truncation BM25 candidate scopes (ALL candidates before [:eff_limit]!)
    bm25_cand_scopes = tuple(
        doc_scopes[did] for did in fused_pre_trunc if did in doc_scopes
    )

    # Filter edges strictly to allowed_nodes AND PRIV-06 downward admissibility
    allowed_edges: list[tuple[str, str, str, float]] = []
    hebbian_edges_boosted = 0
    superseded_by_map: dict[str, list[str]] = {}
    contradicts_map: dict[str, set[str]] = {}
    refutes_map: dict[str, set[str]] = {}
    refuted_by_map: dict[str, set[str]] = {}
    for src, dst, rel, wt, shard_sc, _tgt_sc in raw_shard_edges:
        if src not in allowed_nodes or dst not in allowed_nodes:
            continue
        src_sc = doc_scopes.get(src)
        dst_sc = doc_scopes.get(dst)
        if src_sc is None or dst_sc is None or src_sc != shard_sc:
            continue
        if not eff_lattice.allows_downward_ref(src_sc, dst_sc):
            continue
        h_rec = hebbian_rows.get((src, dst, rel))
        eff_wt = wt
        if h_rec is not None:
            _dh, boost = compute_hebbian_edge_boost(h_rec[0], last_traversed_epoch=h_rec[1], now_epoch=now_epoch)
            eff_wt = wt * boost
            hebbian_edges_boosted += 1
        allowed_edges.append((src, dst, rel, eff_wt))
        if rel == "superseded_by":
            superseded_by_map.setdefault(src, []).append(dst)
        elif rel == "contradicts":
            contradicts_map.setdefault(src, set()).add(dst)
            contradicts_map.setdefault(dst, set()).add(src)
        elif rel == "refutes":
            refutes_map.setdefault(src, set()).add(dst)
            refuted_by_map.setdefault(dst, set()).add(src)

    # Superseded terminal-head redirects strictly within allowed_nodes
    epic_filter = str(epic or "").strip()

    def _matches_epic_dict(drow: Mapping[str, Any]) -> bool:
        if not epic_filter:
            return True
        return str(drow.get("epic_id") or "") == epic_filter or epic_filter in str(drow.get("rel_path") or "")

    redirected_from_map: dict[str, list[str]] = {}
    superseded_redirects: list[dict[str, str]] = []
    for did in list(fused_pre_trunc.keys()):
        if did not in superseded_by_map:
            continue
        head_did, _path, _cyc = _resolve_live_terminal_head(
            did,
            superseded_by_map=superseded_by_map,
            doc_records=doc_records,  # type: ignore[arg-type]
            allowed_nodes=allowed_nodes,
        )
        if head_did == did or head_did not in allowed_nodes or head_did not in doc_records:
            continue
        if not _matches_epic_dict(doc_records[head_did]):
            continue
        old_item = fused_pre_trunc.pop(did)
        redirected_from_map.setdefault(head_did, []).append(did)
        superseded_redirects.append(
            {
                "from_doc_id": did,
                "to_doc_id": head_did,
                "from_card_id": str(doc_records[did].get("card_id") or ""),
                "to_card_id": str(doc_records[head_did].get("card_id") or ""),
            }
        )
        inherited_score = float(old_item["score"]) * 0.95
        if head_did not in fused_pre_trunc:
            hd = doc_records[head_did]
            h_sc = doc_scopes[head_did]
            fused_pre_trunc[head_did] = {
                "doc_id": head_did,
                "kind": str(hd.get("kind") or "doc"),
                "epic_id": str(hd.get("epic_id") or ""),
                "card_id": str(hd.get("card_id") or ""),
                "status": str(hd.get("status") or ""),
                "visibility": str(hd.get("visibility") or h_sc),
                "scope_id": h_sc,
                "is_private": bool(hd.get("is_private")),
                "standing": bool(hd.get("standing")),
                "updated_epoch": float(hd.get("updated_epoch") or 0.0),
                "rel_path": str(hd.get("rel_path") or ""),
                "title": str(hd.get("title") or ""),
                "snippet": str(hd.get("title") or ""),
                "review_status": str(hd.get("review_status") or "unreviewed"),
                "provenance_tier": str(hd.get("provenance_tier") or "unverified_claim"),
                "author": str(hd.get("author") or ""),
                "raw_bm25": float(old_item.get("raw_bm25") or 0.0),
                "score": inherited_score,
                "rrf_score": inherited_score,
                "lexical_score": inherited_score,
                "group": _classify_doc_group(
                    kind=str(hd.get("kind") or "doc"),
                    status=str(hd.get("status") or ""),
                    standing=int(bool(hd.get("standing", False))),
                ),
                "visibility_decision": (
                    "allow_public" if h_sc == cns_storage.SCOPE_PUBLIC else "allow_private_local"
                ),
            }
        elif inherited_score > float(fused_pre_trunc[head_did]["score"]):
            fused_pre_trunc[head_did]["score"] = inherited_score
            fused_pre_trunc[head_did]["rrf_score"] = inherited_score

    # Stage 5: ResultsLedger salience strictly scope-partitioned
    ledger_entries = _load_results_ledger_entries_safe(root)
    salience_by_doc = _compute_doc_salience(
        ledger_entries=ledger_entries,
        doc_records=doc_records,  # type: ignore[arg-type]
        allowed_nodes=allowed_nodes,
        exclude_private=eff_exclude_private,
        viewer=eff_viewer,
        doc_scopes=doc_scopes,
    )

    for did, item in fused_pre_trunc.items():
        sal_info = salience_by_doc.get(did)
        sal_mult = float(sal_info["multiplier"]) if sal_info is not None else 1.0
        item["salience"] = round(sal_mult, 4)
        item["tombstoned_by_rollback"] = bool(sal_info and sal_info["tombstoned"])
        item["score"] = max(0.0, float(item["score"]) * sal_mult)
        item["redirected_from"] = sorted(set(redirected_from_map.get(did, ())))
        item["superseded_by"] = sorted(set(superseded_by_map.get(did, ())))
        item["contradicts"] = sorted(contradicts_map.get(did, ()))
        item["refutes"] = sorted(refutes_map.get(did, ()))
        item["refuted_by"] = sorted(refuted_by_map.get(did, ()))
        item["is_contested"] = bool(item["contradicts"])
        item["is_refuted"] = bool(item["refuted_by"]) or str(item.get("status") or "").lower() == "refuted"

    anchors_out = sorted(
        fused_pre_trunc.values(),
        key=lambda item: (-float(item["score"]), -float(item["updated_epoch"]), str(item["doc_id"])),
    )[:eff_limit]

    groups_out: dict[str, list[dict[str, Any]]] = {k: [] for k in _GROUP_KEYS}
    for item in anchors_out:
        groups_out.setdefault(str(item["group"]), []).append(item)

    bridges = _build_sharded_bridges(
        anchor_ids=[str(a["doc_id"]) for a in anchors_out],
        doc_records=doc_records,
        doc_scopes=doc_scopes,
        allowed_nodes=allowed_nodes,
        allowed_edges=allowed_edges,
        lattice=eff_lattice,
        viewer=eff_viewer,
        exclude_private=eff_exclude_private,
        is_static_export=eff_static,
    )

    # 7-input LUB Hebbian reinforcement & exposure recording (D-20261218-06)
    hebbian_edges_reinforced = 0
    hebbian_neighbor_exposures_recorded = 0
    hebbian_decision: str | None = None
    redir_scopes = tuple(
        doc_scopes[d_id]
        for r in superseded_redirects
        for d_id in (r.get("from_doc_id", ""), r.get("to_doc_id", ""))
        if d_id and d_id in doc_scopes
    )
    touched_anchor_scopes = tuple(
        doc_scopes[str(a["doc_id"])]
        for a in anchors_out
        if str(a["doc_id"]) in doc_scopes
    )

    if eff_reinforce and not eff_static:
        direct_matched_anchor_ids = {str(a["doc_id"]) for a in anchors_out}
        sharded_anchor_edges: list[tuple[str, str, str, str, str]] = []
        sharded_neighbor_exposures: list[tuple[str, str, str, str, str, str, str]] = []
        for br in bridges:
            br_src_id = str(br.get("src_id") or "")
            target_doc_id = str(br.get("dst_id") or "")
            br_src_direct = br_src_id in direct_matched_anchor_ids
            br_dst_direct = target_doc_id in direct_matched_anchor_ids
            is_anchor_bridge = bool(br.get("connects_anchors")) and br_src_direct and br_dst_direct
            if not is_anchor_bridge and not (br_src_direct or br_dst_direct):
                continue
            if not is_anchor_bridge and not br_src_direct and br_dst_direct:
                target_doc_id = br_src_id
            for edge_obj in br.get("edges") or ():
                u = str(edge_obj.get("src_id") or "")
                v = str(edge_obj.get("dst_id") or "")
                rel = str(edge_obj.get("rel") or "")
                direction = str(edge_obj.get("direction") or "out")
                if not u or not v or not rel:
                    continue
                canon_src, canon_dst = (v, u) if direction == "in" else (u, v)
                u_sc = doc_scopes.get(canon_src)
                v_sc = doc_scopes.get(canon_dst)
                t_sc = doc_scopes.get(target_doc_id)
                if u_sc is None or v_sc is None:
                    continue
                if is_anchor_bridge:
                    sharded_anchor_edges.append((canon_src, canon_dst, rel, u_sc, v_sc))
                elif target_doc_id and t_sc is not None:
                    sharded_neighbor_exposures.append(
                        (target_doc_id, canon_src, canon_dst, rel, t_sc, u_sc, v_sc)
                    )

        if sharded_anchor_edges or sharded_neighbor_exposures:
            sh_out = shards_mod.record_sharded_hebbian_query_outcome(
                shard_provider,
                eff_viewer,
                anchor_edges=sharded_anchor_edges,
                neighbor_exposures=sharded_neighbor_exposures,
                caller_scope=eff_caller_scope,
                bm25_candidate_scopes=bm25_cand_scopes,
                superseded_redirect_scopes=redir_scopes,
                touched_anchor_scopes=touched_anchor_scopes,
                now_epoch=now_epoch,
                lattice=eff_lattice,
            )
            hebbian_decision = str(sh_out.get("decision") or "allow")
            hebbian_edges_reinforced = int(sh_out.get("edges_reinforced") or 0)
            hebbian_neighbor_exposures_recorded = int(sh_out.get("exposures_recorded") or 0)
        else:
            check_scopes: list[str] = []
            if eff_caller_scope is not None:
                check_scopes.append(eff_caller_scope)
            check_scopes.extend(bm25_cand_scopes)
            check_scopes.extend(redir_scopes)
            check_scopes.extend(touched_anchor_scopes)
            if check_scopes:
                sh_lub = eff_lattice.least_upper_bound(*tuple(dict.fromkeys(check_scopes)))
                if sh_lub is None:
                    hebbian_decision = "deny_cross_scope_incomparable"
                elif not eff_viewer.can_see(sh_lub):
                    hebbian_decision = "deny_invisible_locked"
                else:
                    hebbian_decision = "allow"

    fenced_hits = [
        _build_fenced_hit(
            doc=a,
            author=str(a.get("author") or ""),
            local_handle=local_handle,
            team_cfg=team_cfg,
        )
        for a in anchors_out
    ]

    anchor_id_set = {str(a["doc_id"]) for a in anchors_out}
    meta_contradictions: list[dict[str, str]] = []
    seen_c_pairs: set[tuple[str, str]] = set()
    for u in sorted(anchor_id_set):
        for v in sorted(contradicts_map.get(u, ())):
            pair = (u, v) if u < v else (v, u)
            if pair in seen_c_pairs:
                continue
            seen_c_pairs.add(pair)
            meta_contradictions.append(
                {
                    "src_id": pair[0],
                    "dst_id": pair[1],
                    "src_card_id": str(doc_records[pair[0]].get("card_id") or ""),
                    "dst_card_id": str(doc_records[pair[1]].get("card_id") or ""),
                }
            )
    meta_refutations: list[dict[str, str]] = []
    seen_r_pairs: set[tuple[str, str]] = set()
    for did in sorted(anchor_id_set):
        for dst in sorted(refutes_map.get(did, ())):
            if (did, dst) not in seen_r_pairs:
                seen_r_pairs.add((did, dst))
                meta_refutations.append(
                    {
                        "src_id": did,
                        "dst_id": dst,
                        "src_card_id": str(doc_records[did].get("card_id") or ""),
                        "dst_card_id": str(doc_records[dst].get("card_id") or ""),
                    }
                )
        for src in sorted(refuted_by_map.get(did, ())):
            if (src, did) not in seen_r_pairs:
                seen_r_pairs.add((src, did))
                meta_refutations.append(
                    {
                        "src_id": src,
                        "dst_id": did,
                        "src_card_id": str(doc_records[src].get("card_id") or ""),
                        "dst_card_id": str(doc_records[did].get("card_id") or ""),
                    }
                )

    return {
        "query": query,
        "groups": groups_out,
        "anchors": anchors_out,
        "bridges": bridges,
        "fenced_hits": fenced_hits,
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "source_id": cns_config.format_source_id(root, "recall"),
            "total_hits": len(anchors_out),
            "bridge_count": len(bridges),
            "exclude_private": bool(eff_exclude_private),
            "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            "visible_scopes": list(visible_shards),
            "shards_queried": len(visible_shards) if fts_query else 0,
            "rrf_k": eff_rrf_k,
            "fusion": "scope_invariant_rrf",
            "reviewed_only": bool(reviewed_only),
            "is_static_export": bool(eff_static),
            "no_decay": bool(no_decay),
            "semantic_used": False,
            "semantic_error": None,
            "half_life_days": float(half_life_days),
            "decay_floor": eff_decay_floor,
            "graph_weight": eff_graph_weight,
            "ppr_iters": 0,
            "ppr_alpha": eff_ppr_alpha,
            "reinforce_enabled": eff_reinforce,
            "hebbian_edges_boosted": hebbian_edges_boosted,
            "hebbian_edges_reinforced": hebbian_edges_reinforced,
            "hebbian_neighbor_exposures_recorded": hebbian_neighbor_exposures_recorded,
            "hebbian_decision": hebbian_decision,
            "salience_applied": bool(salience_by_doc),
            "contradictions": meta_contradictions,
            "refutations": meta_refutations,
            "superseded_redirects": superseded_redirects,
            "visibility_decision": gate_base,
        },
    }


def query_recall(
    repo_root: Path | str,
    query: str,
    *,
    epic: str | None = None,
    no_decay: bool = False,
    semantic: bool = False,
    limit: int = 12,
    exclude_private: bool | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    scopes: Sequence[str] | str | None = None,
    reviewed_only: bool = False,
    is_static_export: bool = False,
    refresh: bool = True,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
    decay_floor: float = DEFAULT_DECAY_FLOOR,
    graph_weight: float = DEFAULT_GRAPH_WEIGHT,
    ppr_max_iters: int = DEFAULT_PPR_MAX_ITERS,
    ppr_alpha: float = DEFAULT_PPR_ALPHA,
    reinforce: bool = True,
    read_only: bool = False,
    caller_scope: str | None = None,
    lattice: cns_storage.ScopeLattice | None = None,
    shard_provider: Any = None,
    federated: bool = False,
) -> dict[str, Any]:
    """Query local SwarmCNS recall index with scope-filtered chunk/doc FTS5, pre-redirection privacy, weighted PPR, Hebbian boost, and salience."""
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=True,
    )
    eff_static = eff_viewer.is_static_export
    eff_exclude_private = eff_static or eff_viewer.visible.issubset({cns_storage.SCOPE_PUBLIC})
    eff_decay_floor = (
        DEFAULT_DECAY_FLOOR if decay_floor is None else max(0.0, min(1.0, float(decay_floor)))
    )
    eff_graph_weight = (
        DEFAULT_GRAPH_WEIGHT if graph_weight is None else max(0.0, min(1.0, float(graph_weight)))
    )
    eff_ppr_iters = max(1, min(DEFAULT_PPR_MAX_ITERS, int(ppr_max_iters)))
    eff_ppr_alpha = max(0.0, min(0.99, float(ppr_alpha)))
    eff_reinforce = bool(reinforce)
    empty_groups: dict[str, list[dict[str, Any]]] = {k: [] for k in _GROUP_KEYS}
    gate_base = evaluate_recall_visibility_gate(
        is_static_export=eff_static,
        exclude_private=eff_exclude_private,
        doc_is_private=False,
        bridge_has_private_hop=False,
        viewer=eff_viewer,
    )
    if gate_base == "deny_static_export":
        deny_root = _resolve_repo_root(repo_root)
        return {
            "query": query,
            "groups": empty_groups,
            "anchors": [],
            "bridges": [],
            "fenced_hits": [],
            "meta": {
                "schema_version": SCHEMA_VERSION,
                "source_id": cns_config.format_source_id(deny_root, "recall"),
                "total_hits": 0,
                "bridge_count": 0,
                "exclude_private": eff_exclude_private,
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                "visible_scopes": sorted(eff_viewer.visible),
                "reviewed_only": bool(reviewed_only),
                "is_static_export": True,
                "no_decay": bool(no_decay),
                "semantic_used": False,
                "semantic_error": None,
                "half_life_days": float(half_life_days),
                "decay_floor": eff_decay_floor,
                "graph_weight": eff_graph_weight,
                "ppr_iters": 0,
                "ppr_alpha": eff_ppr_alpha,
                "reinforce_enabled": eff_reinforce,
                "hebbian_edges_boosted": 0,
                "hebbian_edges_reinforced": 0,
                "hebbian_neighbor_exposures_recorded": 0,
                "salience_applied": False,
                "contradictions": [],
                "refutations": [],
                "superseded_redirects": [],
                "visibility_decision": gate_base,
            },
        }

    # Short-circuit fail-closed when intersection leaves zero visible scopes
    if not eff_viewer.visible:
        empty_root = _resolve_repo_root(repo_root)
        return {
            "query": query,
            "groups": empty_groups,
            "anchors": [],
            "bridges": [],
            "fenced_hits": [],
            "meta": {
                "schema_version": SCHEMA_VERSION,
                "source_id": cns_config.format_source_id(empty_root, "recall"),
                "total_hits": 0,
                "bridge_count": 0,
                "exclude_private": True,
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                "visible_scopes": [],
                "reviewed_only": bool(reviewed_only),
                "is_static_export": False,
                "no_decay": bool(no_decay),
                "semantic_used": False,
                "semantic_error": None,
                "half_life_days": float(half_life_days),
                "decay_floor": eff_decay_floor,
                "graph_weight": eff_graph_weight,
                "ppr_iters": 0,
                "ppr_alpha": eff_ppr_alpha,
                "reinforce_enabled": eff_reinforce,
                "hebbian_edges_boosted": 0,
                "hebbian_edges_reinforced": 0,
                "hebbian_neighbor_exposures_recorded": 0,
                "salience_applied": False,
                "contradictions": [],
                "refutations": [],
                "superseded_redirects": [],
                "visibility_decision": "deny_private_doc",
            },
        }

    # Keep local names aligned with resolved ViewerContext for downstream blocks
    exclude_private = eff_exclude_private
    is_static_export = eff_static

    root = _resolve_repo_root(repo_root)
    eff_read_only = bool(read_only) or not _is_recall_storage_writable(root)
    if eff_read_only:
        eff_reinforce = False

    if shard_provider is not None:
        sp_res = _query_recall_via_shard_provider(
            root=root,
            shard_provider=shard_provider,
            eff_viewer=eff_viewer,
            query=query,
            limit=limit,
            epic=epic,
            reviewed_only=bool(reviewed_only),
            no_decay=bool(no_decay),
            half_life_days=half_life_days,
            eff_decay_floor=eff_decay_floor,
            eff_graph_weight=eff_graph_weight,
            eff_ppr_alpha=eff_ppr_alpha,
            eff_reinforce=eff_reinforce,
            eff_exclude_private=eff_exclude_private,
            eff_static=eff_static,
            gate_base=gate_base,
            caller_scope=caller_scope,
            lattice=lattice,
        )
        if isinstance(sp_res.get("meta"), dict):
            sp_res["meta"]["read_only"] = eff_read_only
            sp_res["meta"]["in_memory_fallback"] = False
            sp_res["meta"]["index_stale"] = False
        return _merge_extension_enclave_recall(
            sp_res,
            root=root,
            query=query,
            limit=max(1, int(limit)),
            exclude_private=bool(eff_exclude_private),
            is_static_export=bool(eff_static),
            viewer=eff_viewer,
            epic=epic,
            reviewed_only=bool(reviewed_only),
            no_decay=bool(no_decay),
            half_life_days=float(half_life_days),
            decay_floor=eff_decay_floor,
            graph_weight=eff_graph_weight,
            reinforce=eff_reinforce,
            semantic=bool(semantic),
            local_handle="",
            team_cfg=None,
            federated=bool(federated),
        )

    live_sidecar_map, live_sidecar_ok, live_reg, live_mounts_ok, _live_non_pub = (
        _load_live_card_index_scope_guards(root)
    )
    if not live_sidecar_ok or not live_mounts_ok:
        return {
            "query": query,
            "groups": empty_groups,
            "anchors": [],
            "bridges": [],
            "fenced_hits": [],
            "meta": {
                "schema_version": SCHEMA_VERSION,
                "source_id": cns_config.format_source_id(root, "recall"),
                "total_hits": 0,
                "bridge_count": 0,
                "exclude_private": bool(exclude_private),
                "reviewed_only": bool(reviewed_only),
                "is_static_export": False,
                "no_decay": bool(no_decay),
                "semantic_used": False,
                "semantic_error": None,
                "half_life_days": float(half_life_days),
                "decay_floor": eff_decay_floor,
                "graph_weight": eff_graph_weight,
                "ppr_iters": 0,
                "ppr_alpha": eff_ppr_alpha,
                "reinforce_enabled": eff_reinforce,
                "hebbian_edges_boosted": 0,
                "hebbian_edges_reinforced": 0,
                "hebbian_neighbor_exposures_recorded": 0,
                "salience_applied": False,
                "contradictions": [],
                "refutations": [],
                "superseded_redirects": [],
                "visibility_decision": "deny_private_doc",
            },
        }

    allow_auto_backfill = bool(
        eff_reinforce and not eff_exclude_private and not eff_static and not eff_read_only
    )
    ro_needs_mem_fallback = False
    ro_index_stale = False
    if eff_read_only:
        ro_db_path = recall_index_path(root)
        ro_wal_path = ro_db_path.parent / f"{ro_db_path.name}-wal"
        ro_shm_path = ro_db_path.parent / f"{ro_db_path.name}-shm"
        try:
            has_unreadable_wal = (
                ro_db_path.exists()
                and not os.path.islink(str(ro_db_path))
                and ro_wal_path.exists()
                and ro_wal_path.stat().st_size > 0
                and not ro_shm_path.exists()
            )
        except OSError:
            has_unreadable_wal = False
        if has_unreadable_wal:
            ro_needs_mem_fallback = True
            ro_index_stale = True
        else:
            chk_conn = _open_recall_db(root, create=False, read_only=True)
            if chk_conn is None:
                ro_needs_mem_fallback = True
            else:
                try:
                    ro_needs_mem_fallback = _db_needs_migration(chk_conn)
                    if not ro_needs_mem_fallback:
                        ro_index_stale = _recall_db_is_stale_readonly(root, chk_conn)
                        if ro_index_stale:
                            ro_needs_mem_fallback = True
                except sqlite3.Error:
                    ro_needs_mem_fallback = True
                finally:
                    chk_conn.close()
    elif refresh:
        build_or_refresh_recall_index(root, backfill_hebbian=allow_auto_backfill)
    else:
        needs_migration = False
        with recall_index_lock(root):
            chk_conn = _open_recall_db(root, create=False)
            if chk_conn is not None:
                try:
                    needs_migration = _db_needs_migration(chk_conn)
                finally:
                    chk_conn.close()
        if needs_migration:
            build_or_refresh_recall_index(root, force=True, backfill_hebbian=allow_auto_backfill)

    # Auto-route through per-scope isolated SqliteRecallShardProvider whenever
    # non-binary scopes exist (e.g. repo_private + local_private, mount:a + mount:b)
    # or viewer has non-binary clearance so BM25 IDF, LIMIT windows, and Hebbian
    # tables NEVER bleed across scopes.
    use_auto_shards = False
    eff_auto_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
    auto_provider: Any = None
    allow_disk_idx, eff_shard_mode, eff_reg = _resolve_repo_shard_disk_policy(
        root, registry=live_reg
    )
    if eff_reg is None:
        return {
            "query": query,
            "groups": empty_groups,
            "anchors": [],
            "bridges": [],
            "fenced_hits": [],
            "meta": {
                "schema_version": SCHEMA_VERSION,
                "source_id": cns_config.format_source_id(root, "recall"),
                "total_hits": 0,
                "bridge_count": 0,
                "exclude_private": bool(exclude_private),
                "reviewed_only": bool(reviewed_only),
                "is_static_export": False,
                "no_decay": bool(no_decay),
                "semantic_used": False,
                "semantic_error": None,
                "half_life_days": float(half_life_days),
                "decay_floor": eff_decay_floor,
                "graph_weight": eff_graph_weight,
                "ppr_iters": 0,
                "ppr_alpha": eff_ppr_alpha,
                "reinforce_enabled": eff_reinforce,
                "hebbian_edges_boosted": 0,
                "hebbian_edges_reinforced": 0,
                "hebbian_neighbor_exposures_recorded": 0,
                "salience_applied": False,
                "contradictions": [],
                "refutations": [],
                "superseded_redirects": [],
                "visibility_decision": "deny_private_doc",
            },
        }
    if eff_read_only:
        allow_disk_idx = False
        eff_shard_mode = "memory"
    repo_scope_floor = _effective_default_repo_scope_floor(eff_reg)
    non_default_mounts = [m for m in eff_reg.list_mounts() if m != cns_storage.DEFAULT_MOUNT]
    has_non_default_mounts = bool(non_default_mounts)
    probe_guard = nullcontext() if eff_read_only else recall_index_lock(root)
    reusable_mem_conn: sqlite3.Connection | None = None
    with probe_guard:
        if eff_read_only and ro_needs_mem_fallback:
            probe_conn = _build_in_memory_recall_conn(root)
            probe_is_mem = True
        else:
            probe_conn = _open_recall_db(root, create=False, read_only=eff_read_only)
            probe_is_mem = False
        if probe_conn is not None or has_non_default_mounts:
            try:
                db_doc_scopes = (
                    _collect_distinct_table_scopes(probe_conn, "docs")
                    if probe_conn is not None
                    else set()
                )
                if (
                    has_non_default_mounts
                    or bool(repo_scope_floor)
                    or _scopes_require_shard_isolation(db_doc_scopes, eff_viewer)
                ):
                    use_auto_shards = True
                    auto_provider = open_recall_shard_provider(
                        root,
                        allow_plaintext_disk_index=allow_disk_idx,
                        default_mode=eff_shard_mode,
                        unlocked_scopes=sorted(eff_viewer.visible),
                    )
                    if probe_conn is not None:
                        _sync_visible_doc_scopes_to_shard_provider(
                            probe_conn,
                            auto_provider,
                            sorted(eff_viewer.visible),
                            lattice=eff_auto_lattice,
                            sidecar_map=live_sidecar_map,
                            sidecar_ok=live_sidecar_ok,
                            scope_floor=repo_scope_floor,
                            repo_root=root,
                            mount_registry=eff_reg,
                        )
            finally:
                if probe_conn is not None:
                    if probe_is_mem and not use_auto_shards:
                        reusable_mem_conn = probe_conn
                    else:
                        probe_conn.close()
    if use_auto_shards and auto_provider is not None and has_non_default_mounts:
        sub_reg = cns_storage.StoreRegistry(repo_root=root)
        for mid in non_default_mounts:
            mreg = eff_reg.get_mount(mid)
            eff_m_scope = (
                _clamp_scope_with_floor_or_none(mreg.default_scope, repo_scope_floor, eff_auto_lattice)
                if repo_scope_floor
                else mreg.default_scope
            )
            if eff_m_scope is None:
                continue
            sub_reg.register_mount(
                mid,
                mreg.provider,
                root_path=mreg.root_path,
                default_scope=eff_m_scope,
            )
        sync_mounts_to_recall_shards(
            sub_reg,
            auto_provider,
            viewer=eff_viewer,
            lattice=eff_auto_lattice,
            mode=eff_shard_mode,
            sidecar_map=live_sidecar_map,
            sidecar_ok=live_sidecar_ok,
        )
    if use_auto_shards and auto_provider is not None:
        try:
            auto_res = _query_recall_via_shard_provider(
                root=root,
                shard_provider=auto_provider,
                eff_viewer=eff_viewer,
                query=query,
                limit=limit,
                epic=epic,
                reviewed_only=bool(reviewed_only),
                no_decay=bool(no_decay),
                half_life_days=half_life_days,
                eff_decay_floor=eff_decay_floor,
                eff_graph_weight=eff_graph_weight,
                eff_ppr_alpha=eff_ppr_alpha,
                eff_reinforce=eff_reinforce,
                eff_exclude_private=eff_exclude_private,
                eff_static=eff_static,
                gate_base=gate_base,
                caller_scope=caller_scope,
                lattice=eff_auto_lattice,
                live_sidecar_map=live_sidecar_map,
                live_sidecar_ok=live_sidecar_ok,
                mount_registry=eff_reg,
            )
        finally:
            auto_provider.close_all()
        if isinstance(auto_res.get("meta"), dict):
            auto_res["meta"]["read_only"] = eff_read_only
            auto_res["meta"]["in_memory_fallback"] = bool(eff_read_only and ro_needs_mem_fallback)
            auto_res["meta"]["index_stale"] = bool(ro_index_stale)
        if (
            not eff_read_only
            and int((auto_res.get("meta") or {}).get("hebbian_edges_reinforced") or 0) > 0
            and not eff_static
            and _hebbian_sync_enabled_in_config(root)
        ):
            try:
                sync_hebbian_crdt(
                    root,
                    exclude_private=bool(eff_exclude_private),
                    import_only=False,
                    refresh=False,
                )
            except Exception:  # noqa: BLE001
                pass
        return _merge_extension_enclave_recall(
            auto_res,
            root=root,
            query=query,
            limit=max(1, int(limit)),
            exclude_private=bool(eff_exclude_private),
            is_static_export=bool(eff_static),
            viewer=eff_viewer,
            epic=epic,
            reviewed_only=bool(reviewed_only),
            no_decay=bool(no_decay),
            half_life_days=float(half_life_days),
            decay_floor=eff_decay_floor,
            graph_weight=eff_graph_weight,
            reinforce=eff_reinforce,
            semantic=bool(semantic),
            local_handle="",
            team_cfg=None,
            federated=bool(federated),
        )

    # Load live privacy, security, and ResultsLedger context OUTSIDE recall_index_lock
    is_doc_live_private = _build_live_privacy_checker(root)
    ledger_entries = _load_results_ledger_entries_safe(root)
    eff_cfg = cns_config.load_repo_config(repo_root=root)
    multi_user = cns_config.is_multi_user_mode(eff_cfg)
    team_cfg = cns_config.load_team_config(eff_cfg) if multi_user else None
    local_id = cns_config.resolve_local_identity(root, eff_cfg) if multi_user else {}
    local_handle = str(local_id.get("handle") or "").strip()

    sem_cfg_raw: dict[str, Any] = {}
    if semantic:
        sem_cfg_raw = _load_recall_yaml_config(root)

    fts_query = _tokenize_fts5_query(query)
    eff_limit = max(1, int(limit))
    now_epoch = datetime.now(timezone.utc).timestamp()

    semantic_used = False
    semantic_error: str | None = None

    class _EmptyRecallConn(Exception):
        pass

    empty_conn_res: dict[str, Any] | None = None
    used_in_memory_fallback = False
    query_guard = nullcontext() if eff_read_only else recall_index_lock(root)
    with query_guard:
        if eff_read_only and ro_needs_mem_fallback:
            conn = reusable_mem_conn if reusable_mem_conn is not None else _build_in_memory_recall_conn(root)
            reusable_mem_conn = None
            used_in_memory_fallback = True
        else:
            if reusable_mem_conn is not None:
                reusable_mem_conn.close()
                reusable_mem_conn = None
            conn = _open_recall_db(root, create=False, read_only=eff_read_only)
            if conn is None and eff_read_only:
                conn = _build_in_memory_recall_conn(root)
                used_in_memory_fallback = True
        if conn is None:
            empty_conn_res = {
                "query": query,
                "groups": empty_groups,
                "anchors": [],
                "bridges": [],
                "fenced_hits": [],
                "meta": {
                    "schema_version": SCHEMA_VERSION,
                    "source_id": cns_config.format_source_id(root, "recall"),
                    "total_hits": 0,
                    "bridge_count": 0,
                    "exclude_private": bool(exclude_private),
                    "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                    "visible_scopes": sorted(eff_viewer.visible),
                    "reviewed_only": bool(reviewed_only),
                    "is_static_export": False,
                    "no_decay": bool(no_decay),
                    "semantic_used": False,
                    "semantic_error": None,
                    "half_life_days": float(half_life_days),
                    "decay_floor": eff_decay_floor,
                    "graph_weight": eff_graph_weight,
                    "ppr_iters": 0,
                    "ppr_alpha": eff_ppr_alpha,
                    "reinforce_enabled": eff_reinforce,
                    "read_only": eff_read_only,
                    "in_memory_fallback": used_in_memory_fallback,
                    "index_stale": bool(ro_index_stale),
                    "hebbian_edges_boosted": 0,
                    "hebbian_edges_reinforced": 0,
                    "hebbian_neighbor_exposures_recorded": 0,
                    "salience_applied": False,
                    "contradictions": [],
                    "refutations": [],
                    "superseded_redirects": [],
                    "visibility_decision": gate_base,
                },
            }
        try:
            if conn is None:
                raise _EmptyRecallConn()
            doc_records: dict[str, sqlite3.Row] = {
                str(r["doc_id"]): r
                for r in conn.execute("SELECT * FROM docs").fetchall()
            }
            meta_by_id: dict[str, dict[str, Any]] = {}
            for mr in conn.execute("SELECT doc_id, meta_json FROM doc_meta").fetchall():
                try:
                    meta_by_id[str(mr["doc_id"])] = json.loads(str(mr["meta_json"]))
                except Exception:  # noqa: BLE001
                    meta_by_id[str(mr["doc_id"])] = {}

            # Strict pre-redirection scope_id stripping BEFORE chunk FTS, PPR, and supersedes
            private_flags: dict[str, bool] = {}
            doc_scopes: dict[str, str] = {}
            review_meta_by_id: dict[str, tuple[str, str, str]] = {}
            allowed_nodes: set[str] = set()
            for did, drow in doc_records.items():
                mdict_cur = meta_by_id.get(did) or {}
                priv = bool(is_doc_live_private(drow, mdict_cur, force_disk_check=False))
                if not live_sidecar_ok:
                    continue
                d_scope = _clamp_scope_with_floor_or_none(
                    _doc_row_scope_id(drow, mdict_cur),
                    repo_scope_floor,
                    eff_auto_lattice,
                )
                if d_scope is None:
                    continue
                if live_sidecar_map:
                    sc_ov = _sidecar_scope_for_rel(str(drow["rel_path"] or ""), live_sidecar_map)
                    if sc_ov == _SCOPE_CONFLICT:
                        continue
                    if sc_ov is not None:
                        d_scope = _clamp_scope_with_floor_or_none(d_scope, sc_ov, eff_auto_lattice)
                        if d_scope is None:
                            continue
                if d_scope != cns_storage.SCOPE_PUBLIC:
                    priv = True
                if priv and d_scope == cns_storage.SCOPE_PUBLIC:
                    d_scope = _derive_scope_id(
                        visibility=mdict_cur.get("visibility") or drow["visibility"],
                        is_private=True,
                    )
                private_flags[did] = priv
                doc_scopes[did] = d_scope
                rev_tuple = _row_review_metadata(drow, mdict_cur)
                review_meta_by_id[did] = rev_tuple
                if not eff_viewer.can_see(d_scope):
                    continue
                if reviewed_only and rev_tuple[0] != "reviewed":
                    continue
                allowed_nodes.add(did)

            chunk_mode_row = conn.execute(
                "SELECT value FROM recall_meta WHERE key = 'doc_chunks_mode'"
            ).fetchone()
            chunk_mode = str(chunk_mode_row[0]) if chunk_mode_row is not None else "fts5"

            # Stage 1A: Dual-table Doc + Chunk FTS5 MATCH (never touch non-public tables when viewer lacks non-public scopes)
            fts_candidates: dict[str, tuple[float, str]] = {}
            if fts_query:
                can_see_pub = eff_viewer.can_see(cns_storage.SCOPE_PUBLIC)
                can_see_non_pub = any(s != cns_storage.SCOPE_PUBLIC for s in eff_viewer.visible)
                doc_tables = tuple(t for t, ok in (("fts_public", can_see_pub), ("fts_private", can_see_non_pub)) if ok)
                for tbl in doc_tables:
                    sql = (
                        f"SELECT doc_id, bm25({tbl}, 0.0, 2.0, 1.0, 1.5) AS raw_bm25, "
                        f"snippet({tbl}, 2, '[', ']', '...', 14) AS snip "
                        f"FROM {tbl} WHERE {tbl} MATCH ? "
                        f"ORDER BY raw_bm25 ASC LIMIT ?"
                    )
                    for row in conn.execute(sql, (fts_query, max(eff_limit * 6, 60))).fetchall():
                        did = str(row["doc_id"])
                        if did not in allowed_nodes:
                            continue
                        raw_bm25 = float(row["raw_bm25"])
                        snip = str(row["snip"] or "")
                        prev = fts_candidates.get(did)
                        if prev is None or raw_bm25 < prev[0]:
                            fts_candidates[did] = (raw_bm25, snip)

                chunk_tables = tuple(t for t, ok in (("doc_chunks", can_see_pub), ("doc_chunks_private", can_see_non_pub)) if ok)
                if chunk_mode == "fts5":
                    for ctbl in chunk_tables:
                        csql = (
                            f"SELECT doc_id, bm25({ctbl}, 0.0, 0.0, 2.0, 1.0, 1.5) AS raw_bm25, "
                            f"snippet({ctbl}, 3, '[', ']', '...', 14) AS snip "
                            f"FROM {ctbl} WHERE {ctbl} MATCH ? "
                            f"ORDER BY raw_bm25 ASC LIMIT ?"
                        )
                        for row in conn.execute(csql, (fts_query, max(eff_limit * 12, 120))).fetchall():
                            did = str(row["doc_id"])
                            if did not in allowed_nodes:
                                continue
                            raw_bm25 = float(row["raw_bm25"])
                            snip = str(row["snip"] or "")
                            prev = fts_candidates.get(did)
                            if prev is None or raw_bm25 < prev[0]:
                                fts_candidates[did] = (raw_bm25, snip)
                else:
                    plain_tokens = [
                        tok.strip('"').replace('""', '"').lower()
                        for tok in fts_query.split(" OR ")
                        if tok.strip('"')
                    ][:8]
                    if plain_tokens:
                        like_clauses = " OR ".join(
                            "(LOWER(title) LIKE ? OR LOWER(body) LIKE ? OR LOWER(tokens_meta) LIKE ?)"
                            for _ in plain_tokens
                        )
                        params: list[Any] = []
                        for tok in plain_tokens:
                            pat = f"%{tok}%"
                            params.extend([pat, pat, pat])
                        for ctbl in chunk_tables:
                            csql = (
                                f"SELECT doc_id, title, body FROM {ctbl} "
                                f"WHERE {like_clauses} LIMIT ?"
                            )
                            for row in conn.execute(csql, (*params, max(eff_limit * 12, 120))).fetchall():
                                did = str(row["doc_id"])
                                if did not in allowed_nodes:
                                    continue
                                hay = f"{row['title']} {row['body']}".lower()
                                hits = sum(1 for tok in plain_tokens if tok in hay)
                                raw_bm25 = -float(max(1, hits))
                                snip = str(row["body"] or row["title"] or "")[:160]
                                prev = fts_candidates.get(did)
                                if prev is None or raw_bm25 < prev[0]:
                                    fts_candidates[did] = (raw_bm25, snip)

            # Live privacy (forced disk check on FTS candidates) & epic filter before normalization
            filtered_fts: list[tuple[str, float, str, dict[str, Any], bool]] = []
            epic_filter = str(epic or "").strip()

            def _matches_epic(drow: sqlite3.Row) -> bool:
                if not epic_filter:
                    return True
                return str(drow["epic_id"]) == epic_filter or epic_filter in str(drow["rel_path"])

            for did, (raw_bm25, snip) in fts_candidates.items():
                drow = doc_records.get(did)
                if drow is None:
                    continue
                mdict = meta_by_id.get(did) or {}
                doc_priv = is_doc_live_private(drow, mdict, force_disk_check=True)
                if not live_sidecar_ok:
                    allowed_nodes.discard(did)
                    continue
                d_scope = _clamp_scope_with_floor_or_none(
                    _doc_row_scope_id(drow, mdict),
                    repo_scope_floor,
                    eff_auto_lattice,
                )
                if d_scope is None:
                    allowed_nodes.discard(did)
                    continue
                if live_sidecar_map:
                    sc_ov = _sidecar_scope_for_rel(str(drow["rel_path"] or ""), live_sidecar_map)
                    if sc_ov == _SCOPE_CONFLICT:
                        allowed_nodes.discard(did)
                        continue
                    if sc_ov is not None:
                        d_scope = _clamp_scope_with_floor_or_none(d_scope, sc_ov, eff_auto_lattice)
                        if d_scope is None:
                            allowed_nodes.discard(did)
                            continue
                if d_scope != cns_storage.SCOPE_PUBLIC:
                    doc_priv = True
                if doc_priv and d_scope == cns_storage.SCOPE_PUBLIC:
                    d_scope = _derive_scope_id(
                        visibility=mdict.get("visibility") or drow["visibility"],
                        is_private=True,
                    )
                private_flags[did] = doc_priv
                doc_scopes[did] = d_scope
                if not eff_viewer.can_see(d_scope):
                    allowed_nodes.discard(did)
                    continue
                if reviewed_only and review_meta_by_id.get(did, ("unreviewed", "", ""))[0] != "reviewed":
                    allowed_nodes.discard(did)
                    continue
                if not _matches_epic(drow):
                    continue
                vgate = evaluate_recall_visibility_gate(
                    is_static_export=is_static_export,
                    exclude_private=exclude_private,
                    doc_is_private=doc_priv,
                    bridge_has_private_hop=False,
                    viewer=eff_viewer,
                    doc_scope=d_scope,
                )
                if vgate not in ("allow_public", "allow_private_local"):
                    continue
                filtered_fts.append((did, raw_bm25, snip, mdict, doc_priv))

            max_pos_bm25 = max((max(0.0, -raw) for _d, raw, _s, _m, _p in filtered_fts), default=0.0)

            def _make_item(
                did: str,
                *,
                raw_bm25: float,
                bm25_norm: float,
                lex_score: float,
                snip: str,
                sem_sim: float | None = None,
            ) -> dict[str, Any]:
                drow = doc_records[did]
                mdict = meta_by_id.get(did) or {}
                doc_priv = bool(private_flags.get(did, False))
                rev_status, rev_by, rev_at = review_meta_by_id.get(
                    did, _row_review_metadata(drow, mdict)
                )
                author, prov_tier, has_receipt, receipt_sha_valid = _row_provenance_metadata(
                    drow, mdict, rev_status
                )
                prov_mult = provenance_tier_multiplier(prov_tier, rev_status)
                decay = _compute_decay(
                    kind=str(drow["kind"]),
                    status=str(drow["status"]),
                    standing=int(drow["standing"]),
                    updated_epoch=float(drow["updated_epoch"]),
                    now_epoch=now_epoch,
                    half_life_days=float(half_life_days),
                    no_decay=bool(no_decay),
                    decay_floor=eff_decay_floor,
                )
                group_key = _classify_doc_group(
                    kind=str(drow["kind"]),
                    status=str(drow["status"]),
                    standing=int(drow["standing"]),
                )
                return {
                    "doc_id": did,
                    "kind": str(drow["kind"]),
                    "epic_id": str(drow["epic_id"]),
                    "card_id": str(drow["card_id"]),
                    "status": str(drow["status"]),
                    "visibility": "private" if doc_priv else "public",
                    "scope_id": doc_scopes.get(did, _derive_scope_id(is_private=doc_priv)),
                    "is_private": doc_priv,
                    "standing": bool(int(drow["standing"])),
                    "updated_epoch": float(drow["updated_epoch"]),
                    "rel_path": str(drow["rel_path"]),
                    "title": str(drow["title"]),
                    "snippet": snip or str(drow["title"]),
                    "raw_bm25": raw_bm25,
                    "bm25_norm": bm25_norm,
                    "lexical_score": lex_score,
                    "ppr_score": 0.0,
                    "salience": 1.0,
                    "tombstoned_by_rollback": False,
                    "decay": decay,
                    "review_status": rev_status,
                    "reviewed_by": rev_by,
                    "reviewed_at": rev_at,
                    "review_multiplier": prov_mult,
                    "provenance_tier": prov_tier,
                    "provenance_tag": prov_tier,
                    "provenance_multiplier": prov_mult,
                    "has_receipt": has_receipt,
                    "receipt_sha_valid": receipt_sha_valid,
                    "score": lex_score * decay * prov_mult,
                    "semantic_similarity": sem_sim,
                    "group": group_key,
                    "author": author,
                    "visibility_decision": evaluate_recall_visibility_gate(
                        is_static_export=is_static_export,
                        exclude_private=exclude_private,
                        doc_is_private=doc_priv,
                        bridge_has_private_hop=False,
                        viewer=eff_viewer,
                        doc_scope=doc_scopes.get(did),
                    ),
                }

            bm25_scored: dict[str, dict[str, Any]] = {}
            for did, raw_bm25, snip, _mdict, _doc_priv in filtered_fts:
                raw_pos = max(0.0, -raw_bm25)
                bm25_norm = (0.25 + 0.75 * (raw_pos / max_pos_bm25)) if max_pos_bm25 > 0.0 else 1.0
                bm25_scored[did] = _make_item(
                    did,
                    raw_bm25=raw_bm25,
                    bm25_norm=bm25_norm,
                    lex_score=bm25_norm,
                    snip=snip,
                )

            # Stage 1B: Optional Tier-2 local embeddings (OFF by default, batched + resumable + chunked)
            vector_coverage_pct = 0.0
            embedded_doc_count = 0
            eligible_doc_count = 0
            lexical_fallback = False
            embed_batches_run = 0
            embed_batch_halvings = 0
            if semantic and str(query or "").strip():
                sem_enabled, endpoint_url, model_name, timeout_s = _extract_semantic_cfg(sem_cfg_raw)
                if not (sem_enabled and endpoint_url):
                    lexical_fallback = True
                else:
                    eligible_ids: list[str] = []
                    for did, drow in doc_records.items():
                        if did not in allowed_nodes or not _matches_epic(drow):
                            continue
                        eligible_ids.append(did)
                    eligible_doc_count = len(eligible_ids)

                    any_priv_eligible = any(bool(private_flags.get(did, False)) for did in eligible_ids)
                    scheme, res_ip, port, host_hdr, path_q = _validate_embedding_endpoint(
                        endpoint_url,
                        doc_is_private=any_priv_eligible,
                    )
                    try:
                        db_writable_sem = _is_sqlite_writable(conn)
                        existing_tbls_sem = _get_existing_tables(conn)
                        existing_vecs = {
                            str(vr["doc_id"]): (str(vr["sha256"]), bytes(vr["vec"]))
                            for vr in conn.execute(
                                "SELECT doc_id, sha256, vec FROM doc_vectors WHERE model = ?",
                                (model_name,),
                            ).fetchall()
                        }
                        existing_chunk_vecs: dict[str, list[tuple[int, str, bytes]]] = {}
                        if "doc_chunk_vectors" in existing_tbls_sem:
                            for cr in conn.execute(
                                "SELECT doc_id, chunk_idx, sha256, vec FROM doc_chunk_vectors WHERE model = ? ORDER BY doc_id, chunk_idx",
                                (model_name,),
                            ).fetchall():
                                existing_chunk_vecs.setdefault(str(cr["doc_id"]), []).append(
                                    (int(cr["chunk_idx"]), str(cr["sha256"]), bytes(cr["vec"]))
                                )

                        doc_vecs: dict[str, array[float]] = {}
                        doc_chunk_vecs: dict[str, list[array[float]]] = {}
                        pending_chunk_items: list[tuple[str, str, int, str]] = []
                        embed_dim_hint = DEFAULT_ESTIMATED_EMBED_DIM

                        for did in eligible_ids:
                            drow = doc_records[did]
                            doc_sha = str(drow["sha256"])
                            expected_chunks = _window_text_for_embedding(
                                str(drow["title"]), str(drow["body"])
                            )
                            cached_chunks = existing_chunk_vecs.get(did)
                            if (
                                cached_chunks
                                and len(cached_chunks) == len(expected_chunks)
                                and all(c_sha == doc_sha for _c_idx, c_sha, _cb in cached_chunks)
                            ):
                                arrs: list[array[float]] = []
                                for _c_idx, _c_sha, cb in cached_chunks:
                                    arr = array("f")
                                    arr.frombytes(cb)
                                    arrs.append(arr)
                                    if arr:
                                        embed_dim_hint = max(embed_dim_hint, len(arr))
                                doc_chunk_vecs[did] = arrs
                                doc_vecs[did] = arrs[0]
                                continue
                            if len(expected_chunks) == 1:
                                cached = existing_vecs.get(did)
                                if cached is not None and cached[0] == doc_sha:
                                    arr = array("f")
                                    arr.frombytes(cached[1])
                                    if arr:
                                        embed_dim_hint = max(embed_dim_hint, len(arr))
                                    doc_vecs[did] = arr
                                    doc_chunk_vecs[did] = [arr]
                                    continue
                            for c_idx, c_text in enumerate(expected_chunks):
                                pending_chunk_items.append((did, doc_sha, c_idx, c_text))

                        # Embed query first in a single bounded call so embed_dim is known before batching docs
                        q_embs = _request_loopback_embeddings(
                            scheme=scheme,
                            resolved_ip=res_ip,
                            port=port,
                            host_header=host_hdr,
                            path_and_query=path_q,
                            model=model_name,
                            texts=[str(query)],
                            timeout_seconds=timeout_s,
                        )
                        embed_batches_run += 1
                        q_vec = array("f", q_embs[0])
                        if q_vec:
                            embed_dim_hint = max(embed_dim_hint, len(q_vec))

                        batch_res = {"batches_run": 0, "batch_halvings": 0, "error": None, "complete": True}
                        if pending_chunk_items:
                            batch_res = _embed_items_batched_resumable(
                                conn=conn,
                                db_writable=db_writable_sem,
                                scheme=scheme,
                                resolved_ip=res_ip,
                                port=port,
                                host_header=host_hdr,
                                path_and_query=path_q,
                                model_name=model_name,
                                timeout_seconds=timeout_s,
                                pending_items=pending_chunk_items,
                                embed_dim_hint=embed_dim_hint,
                                doc_chunk_vecs=doc_chunk_vecs,
                                doc_vecs=doc_vecs,
                            )
                            embed_batches_run += int(batch_res["batches_run"])
                            embed_batch_halvings += int(batch_res["batch_halvings"])
                            if batch_res["error"]:
                                semantic_error = str(batch_res["error"])

                        embedded_doc_count = sum(1 for did in eligible_ids if did in doc_chunk_vecs or did in doc_vecs)
                        if eligible_doc_count > 0:
                            vector_coverage_pct = round(100.0 * embedded_doc_count / eligible_doc_count, 1)
                        lexical_fallback = bool(batch_res["error"]) or (
                            eligible_doc_count > 0 and embedded_doc_count < eligible_doc_count
                        )

                        sem_scored: list[tuple[str, float]] = []
                        for did in eligible_ids:
                            chunk_list = doc_chunk_vecs.get(did)
                            if chunk_list:
                                sim = max(_cosine_similarity(q_vec, cv) for cv in chunk_list)
                            elif did in doc_vecs:
                                sim = _cosine_similarity(q_vec, doc_vecs[did])
                            else:
                                continue
                            if sim > 0.0:
                                sem_scored.append((did, sim))
                        sem_scored.sort(key=lambda item: (-item[1], item[0]))

                        bm25_ranked = sorted(
                            bm25_scored.values(),
                            key=lambda item: (-item["score"], -item["updated_epoch"], item["doc_id"]),
                        )
                        bm25_rank_map = {item["doc_id"]: rank for rank, item in enumerate(bm25_ranked, 1)}
                        sem_rank_map = {did: rank for rank, (did, _sim) in enumerate(sem_scored, 1)}
                        sem_sim_map = dict(sem_scored)

                        merged_ids = set(bm25_rank_map) | set(sem_rank_map)
                        rrf_raw_map: dict[str, float] = {}
                        for did in merged_ids:
                            rrf = 0.0
                            if did in bm25_rank_map:
                                rrf += 1.0 / (DEFAULT_RRF_K + bm25_rank_map[did])
                            if did in sem_rank_map:
                                rrf += 1.0 / (DEFAULT_RRF_K + sem_rank_map[did])
                            rrf_raw_map[did] = rrf
                        max_rrf = max(rrf_raw_map.values(), default=0.0)
                        for did, rrf in rrf_raw_map.items():
                            lex_rrf = (rrf / max_rrf) if max_rrf > 0.0 else 0.0
                            if did not in bm25_scored:
                                bm25_scored[did] = _make_item(
                                    did,
                                    raw_bm25=0.0,
                                    bm25_norm=0.0,
                                    lex_score=lex_rrf,
                                    snip=str(doc_records[did]["title"]),
                                    sem_sim=sem_sim_map.get(did),
                                )
                            else:
                                bm25_scored[did]["semantic_similarity"] = sem_sim_map.get(did)
                                bm25_scored[did]["lexical_score"] = lex_rrf
                                bm25_scored[did]["score"] = rrf * bm25_scored[did]["decay"]
                        semantic_used = embedded_doc_count > 0 or eligible_doc_count == 0
                    except RecallSecurityError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        semantic_error = str(exc)
                        lexical_fallback = True

            # Stage 2: Load & strip edges strictly to allowed_nodes BEFORE PPR and BEFORE supersedes
            # PRIV-06 strict read partitioning: public queries read ONLY edge_reinforcement_public.
            existing_tables = _get_existing_tables(conn)
            hebbian_read_tables = (
                ("edge_reinforcement_public",)
                if (exclude_private or is_static_export)
                else ("edge_reinforcement_public", "edge_reinforcement_private")
            )
            hebbian_rows: dict[tuple[str, str, str], tuple[float, float]] = {}
            for rtbl in hebbian_read_tables:
                if rtbl not in existing_tables:
                    continue
                for hrow in conn.execute(
                    f"SELECT src_id, dst_id, rel, hits, last_traversed_epoch FROM {rtbl}"
                ).fetchall():
                    hkey = (str(hrow["src_id"]), str(hrow["dst_id"]), str(hrow["rel"]))
                    h_hits = float(hrow["hits"])
                    h_epoch = float(hrow["last_traversed_epoch"])
                    prev_h = hebbian_rows.get(hkey)
                    if prev_h is None or h_epoch > prev_h[1]:
                        hebbian_rows[hkey] = (h_hits, h_epoch)

            allowed_edges: list[tuple[str, str, str, float]] = []
            hebbian_edges_boosted = 0
            superseded_by_map: dict[str, list[str]] = {}
            supersedes_map: dict[str, list[str]] = {}
            contradicts_map: dict[str, set[str]] = {}
            refutes_map: dict[str, set[str]] = {}
            refuted_by_map: dict[str, set[str]] = {}

            for erow in conn.execute("SELECT src_id, dst_id, rel, weight FROM edges").fetchall():
                src = str(erow["src_id"])
                dst = str(erow["dst_id"])
                if src not in allowed_nodes or dst not in allowed_nodes:
                    continue
                rel = str(erow["rel"])
                wt = float(erow["weight"])
                h_rec = hebbian_rows.get((src, dst, rel))
                if h_rec is not None:
                    _dec_hits, boost = compute_hebbian_edge_boost(
                        h_rec[0],
                        last_traversed_epoch=h_rec[1],
                        now_epoch=now_epoch,
                    )
                    if boost > 1.0:
                        wt = wt * boost
                        hebbian_edges_boosted += 1
                allowed_edges.append((src, dst, rel, wt))
                if rel == "supersedes":
                    superseded_by_map.setdefault(dst, []).append(src)
                    supersedes_map.setdefault(src, []).append(dst)
                elif rel == "contradicts":
                    contradicts_map.setdefault(src, set()).add(dst)
                    contradicts_map.setdefault(dst, set()).add(src)
                elif rel == "refutes":
                    refutes_map.setdefault(src, set()).add(dst)
                    refuted_by_map.setdefault(dst, set()).add(src)

            # Stage 3: Weighted Bounded PPR over allowed_edges
            ppr_raw: dict[str, float] = {}
            ppr_iters_run = 0
            seed_weights = {
                did: float(item["lexical_score"])
                for did, item in bm25_scored.items()
                if float(item["lexical_score"]) > 0.0
            }
            if seed_weights and eff_graph_weight > 0.0:
                ppr_raw, ppr_iters_run = _run_weighted_ppr(
                    seeds=seed_weights,
                    allowed_edges=allowed_edges,
                    alpha=eff_ppr_alpha,
                    max_iters=eff_ppr_iters,
                )
            elif seed_weights:
                tot_s = sum(seed_weights.values())
                if tot_s > 0.0:
                    ppr_raw = {k: v / tot_s for k, v in seed_weights.items()}

            max_ppr = max(ppr_raw.values(), default=0.0)
            ppr_norm: dict[str, float] = (
                {k: (v / max_ppr) for k, v in ppr_raw.items()}
                if max_ppr > 0.0
                else {}
            )

            # Surface top PPR-reached allowed neighbors when graph_weight > 0
            if eff_graph_weight > 0.0 and ppr_norm:
                expansion_cands = [
                    (score_v, did)
                    for did, score_v in ppr_norm.items()
                    if did not in bm25_scored
                    and did in allowed_nodes
                    and score_v > 0.02
                    and did in doc_records
                    and _matches_epic(doc_records[did])
                ]
                expansion_cands.sort(key=lambda x: (-x[0], x[1]))
                for _ppr_v, did in expansion_cands[: max(eff_limit * 3, 36)]:
                    bm25_scored[did] = _make_item(
                        did,
                        raw_bm25=0.0,
                        bm25_norm=0.0,
                        lex_score=0.0,
                        snip=str(doc_records[did]["title"]),
                    )

            # Stage 4: Live terminal-head redirection for superseded nodes (strictly within allowed_nodes)
            redirected_from_map: dict[str, list[str]] = {}
            superseded_redirects: list[dict[str, str]] = []
            for did in list(bm25_scored.keys()):
                if did not in superseded_by_map:
                    continue
                head_did, _path, _cyc = _resolve_live_terminal_head(
                    did,
                    superseded_by_map=superseded_by_map,
                    doc_records=doc_records,
                    allowed_nodes=allowed_nodes,
                )
                if head_did == did or head_did not in allowed_nodes or head_did not in doc_records:
                    continue
                if not _matches_epic(doc_records[head_did]):
                    continue
                old_item = bm25_scored.pop(did)
                redirected_from_map.setdefault(head_did, []).append(did)
                superseded_redirects.append(
                    {
                        "from_doc_id": did,
                        "to_doc_id": head_did,
                        "from_card_id": str(doc_records[did]["card_id"]),
                        "to_card_id": str(doc_records[head_did]["card_id"]),
                    }
                )
                inherited_lex = float(old_item["lexical_score"]) * 0.95
                if head_did not in bm25_scored:
                    bm25_scored[head_did] = _make_item(
                        head_did,
                        raw_bm25=float(old_item["raw_bm25"]),
                        bm25_norm=float(old_item["bm25_norm"]),
                        lex_score=inherited_lex,
                        snip=str(doc_records[head_did]["title"]),
                        sem_sim=old_item.get("semantic_similarity"),
                    )
                else:
                    if inherited_lex > float(bm25_scored[head_did]["lexical_score"]):
                        bm25_scored[head_did]["lexical_score"] = inherited_lex

            # Stage 5: ResultsLedger salience + graph_weight blend + relation metadata
            salience_by_doc = _compute_doc_salience(
                ledger_entries=ledger_entries,
                doc_records=doc_records,
                allowed_nodes=allowed_nodes,
                exclude_private=exclude_private,
                viewer=eff_viewer,
                doc_scopes=doc_scopes,
            )

            for did, item in bm25_scored.items():
                lex_val = float(item["lexical_score"])
                ppr_val = float(ppr_norm.get(did, 0.0))
                if eff_graph_weight <= 0.0:
                    blended = lex_val
                else:
                    blended = (1.0 - eff_graph_weight) * lex_val + eff_graph_weight * ppr_val
                sal_info = salience_by_doc.get(did)
                sal_mult = float(sal_info["multiplier"]) if sal_info is not None else 1.0
                decay = float(item["decay"])
                if semantic_used and eff_graph_weight <= 0.0:
                    # Preserve RRF scale when semantic_used & graph_weight == 0
                    pass
                prov_mult = float(
                    item.get("provenance_multiplier")
                    or provenance_tier_multiplier(item.get("provenance_tier"), item.get("review_status"))
                )
                item["ppr_score"] = round(ppr_val, 6)
                item["salience"] = round(sal_mult, 4)
                item["provenance_multiplier"] = round(prov_mult, 4)
                item["review_multiplier"] = round(prov_mult, 4)
                item["tombstoned_by_rollback"] = bool(sal_info and sal_info["tombstoned"])
                item["score"] = max(0.0, blended * decay * sal_mult * prov_mult)

                contra_list = sorted(contradicts_map.get(did, ()))
                refutes_list = sorted(refutes_map.get(did, ()))
                refuted_by_list = sorted(refuted_by_map.get(did, ()))
                sup_by_list = sorted(set(superseded_by_map.get(did, ())))
                item["contradicts"] = contra_list
                item["refutes"] = refutes_list
                item["refuted_by"] = refuted_by_list
                item["is_contested"] = bool(contra_list)
                item["is_refuted"] = bool(refuted_by_list) or str(item.get("status") or "").lower() == "refuted"
                item["superseded_by"] = sup_by_list
                item["redirected_from"] = sorted(set(redirected_from_map.get(did, ())))

            if reviewed_only:
                bm25_scored = {
                    did: item
                    for did, item in bm25_scored.items()
                    if str(item.get("review_status") or "").strip().lower() == "reviewed"
                }

            anchors = sorted(
                bm25_scored.values(),
                key=lambda item: (-float(item["score"]), -float(item["updated_epoch"]), str(item["doc_id"])),
            )[:eff_limit]

            groups: dict[str, list[dict[str, Any]]] = {k: [] for k in _GROUP_KEYS}
            for item in anchors:
                groups[item["group"]].append(item)

            bridges = _search_bridges_pre_bfs_stripped(
                conn=conn,
                anchor_ids=[a["doc_id"] for a in anchors],
                doc_records=doc_records,
                meta_by_id=meta_by_id,
                is_doc_live_private=is_doc_live_private,
                exclude_private=exclude_private,
                is_static_export=is_static_export,
                precomputed_allowed=allowed_nodes,
                precomputed_private=private_flags,
                precomputed_edges=allowed_edges,
            )

            # Utility-confirmed, privacy-partitioned Hebbian path strengthening:
            # - Anchor-to-anchor bridges (connects_anchors=True) represent genuine co-activation
            #   of two matched nodes and reinforce immediately.
            # - Unvisited neighbor bridges (connects_anchors=False) do NOT self-reinforce at
            #   query time; instead they are recorded in a bounded, privacy-partitioned 15-minute
            #   exposure window until confirmed by a follow-up open or verified citation.
            hebbian_edges_reinforced = 0
            hebbian_neighbor_exposures_recorded = 0
            hebbian_decision: str | None = None
            eff_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
            eff_caller_scope = (
                cns_storage.normalize_scope_id(caller_scope)
                if caller_scope is not None and str(caller_scope).strip()
                else None
            )
            if bridges and eff_reinforce and not is_static_export:
                query_touched_private = (not exclude_private) and (
                    any(bool(private_flags.get(did, False)) for did in bm25_scored)
                    or any(bool(private_flags.get(a["doc_id"], False)) for a in anchors)
                    or any(
                        bool(private_flags.get(r.get("from_doc_id", ""), False))
                        or bool(private_flags.get(r.get("to_doc_id", ""), False))
                        for r in superseded_redirects
                    )
                    or any(str(br.get("visibility_decision") or "") == "allow_private_local" for br in bridges)
                )
                direct_matched_anchor_ids = {
                    str(a["doc_id"])
                    for a in anchors
                    if float(a.get("lexical_score") or 0.0) > 0.0
                    or a.get("semantic_similarity") is not None
                }
                anchor_bridge_edge_privacy: dict[tuple[str, str, str], bool] = {}
                neighbor_exposure_privacy: dict[tuple[str, str, str, str], bool] = {}
                sharded_anchor_edges: list[tuple[str, str, str, str, str]] = []
                sharded_neighbor_exposures: list[tuple[str, str, str, str, str, str, str]] = []
                for br in bridges:
                    br_is_priv = str(br.get("visibility_decision") or "") == "allow_private_local"
                    br_src_id = str(br.get("src_id") or "")
                    target_doc_id = str(br.get("dst_id") or "")
                    br_src_direct = br_src_id in direct_matched_anchor_ids
                    br_dst_direct = target_doc_id in direct_matched_anchor_ids
                    is_anchor_bridge = bool(br.get("connects_anchors")) and br_src_direct and br_dst_direct
                    # Ignore bystander bridges where NEITHER endpoint directly matched the query
                    if not is_anchor_bridge and not (br_src_direct or br_dst_direct):
                        continue
                    if not is_anchor_bridge and not br_src_direct and br_dst_direct:
                        target_doc_id = br_src_id
                    for edge_obj in br.get("edges") or ():
                        u = str(edge_obj.get("src_id") or "")
                        v = str(edge_obj.get("dst_id") or "")
                        rel = str(edge_obj.get("rel") or "")
                        direction = str(edge_obj.get("direction") or "out")
                        if not u or not v or not rel:
                            continue
                        canon_src, canon_dst = (v, u) if direction == "in" else (u, v)
                        ekey = (canon_src, canon_dst, rel)
                        endpoint_priv = bool(
                            private_flags.get(canon_src, False) or private_flags.get(canon_dst, False)
                        )
                        target_priv = bool(private_flags.get(target_doc_id, False))
                        edge_priv = endpoint_priv or target_priv or br_is_priv or query_touched_private
                        u_sc = doc_scopes.get(canon_src, cns_storage.SCOPE_LOCAL_PRIVATE if endpoint_priv else cns_storage.SCOPE_PUBLIC)
                        v_sc = doc_scopes.get(canon_dst, cns_storage.SCOPE_LOCAL_PRIVATE if endpoint_priv else cns_storage.SCOPE_PUBLIC)
                        t_sc = doc_scopes.get(target_doc_id, cns_storage.SCOPE_LOCAL_PRIVATE if target_priv else cns_storage.SCOPE_PUBLIC)
                        # Monotonic-restrictive privacy aggregation: once any bridge/endpoint/context
                        # marks an edge private, a second bridge can never downgrade it to public.
                        if is_anchor_bridge:
                            anchor_bridge_edge_privacy[ekey] = (
                                anchor_bridge_edge_privacy.get(ekey, False) or edge_priv
                            )
                            sharded_anchor_edges.append((canon_src, canon_dst, rel, u_sc, v_sc))
                        elif target_doc_id:
                            nkey = (target_doc_id, canon_src, canon_dst, rel)
                            neighbor_exposure_privacy[nkey] = (
                                neighbor_exposure_privacy.get(nkey, False) or edge_priv
                            )
                            sharded_neighbor_exposures.append(
                                (target_doc_id, canon_src, canon_dst, rel, t_sc, u_sc, v_sc)
                            )

                if anchor_bridge_edge_privacy or neighbor_exposure_privacy:
                    # Collect ALL 7 Hebbian noninterference scope inputs (D-20261218-06),
                    # including pre-truncation bm25_scored and superseded_redirects.
                    bm25_cand_scopes = tuple(
                        doc_scopes.get(did, cns_storage.SCOPE_LOCAL_PRIVATE if private_flags.get(did, False) else cns_storage.SCOPE_PUBLIC)
                        for did in bm25_scored
                    )
                    redir_scopes = tuple(
                        doc_scopes.get(
                            d_id,
                            cns_storage.SCOPE_LOCAL_PRIVATE if private_flags.get(d_id, False) else cns_storage.SCOPE_PUBLIC,
                        )
                        for r in superseded_redirects
                        for d_id in (r.get("from_doc_id", ""), r.get("to_doc_id", ""))
                        if d_id
                    )
                    touched_anchor_scopes = tuple(
                        doc_scopes.get(
                            a["doc_id"],
                            cns_storage.SCOPE_LOCAL_PRIVATE if private_flags.get(a["doc_id"], False) else cns_storage.SCOPE_PUBLIC,
                        )
                        for a in anchors
                    )
                    all_lub_scopes: list[str] = []
                    if eff_caller_scope is not None:
                        all_lub_scopes.append(eff_caller_scope)
                    all_lub_scopes.extend(bm25_cand_scopes)
                    all_lub_scopes.extend(redir_scopes)
                    all_lub_scopes.extend(touched_anchor_scopes)
                    for _u, _v, _r, u_sc, v_sc in sharded_anchor_edges:
                        all_lub_scopes.extend((u_sc, v_sc))
                    for _t, _u, _v, _r, t_sc, u_sc, v_sc in sharded_neighbor_exposures:
                        all_lub_scopes.extend((t_sc, u_sc, v_sc))
                    lub_target = (
                        eff_lattice.least_upper_bound(*tuple(dict.fromkeys(all_lub_scopes)))
                        if all_lub_scopes
                        else None
                    )
                    if all_lub_scopes and lub_target is None:
                        hebbian_decision = "deny_cross_scope_incomparable"
                        hebbian_edges_reinforced = 0
                        hebbian_neighbor_exposures_recorded = 0
                    else:
                        db_writable = _is_sqlite_writable(conn)
                        required_hebbian_tables = {
                            "edge_reinforcement_public",
                            "edge_reinforcement_private",
                            "recall_recent_exposures_public",
                            "recall_recent_exposures_private",
                        }
                        if db_writable and not required_hebbian_tables.issubset(existing_tables):
                            db_writable = _ensure_hebbian_tables(conn)

                        if db_writable:
                            try:
                                wrote_count = 0
                                if anchor_bridge_edge_privacy:
                                    wrote_count = _upsert_hebbian_edges(
                                        conn,
                                        anchor_bridge_edge_privacy,
                                        signal_kind="anchor_coactivation",
                                        is_internal_anchor_only=False,
                                        within_recall_window=True,
                                        is_static_export=is_static_export,
                                        reinforce_enabled=eff_reinforce,
                                        exclude_private=exclude_private,
                                        db_writable=db_writable,
                                        now_epoch=now_epoch,
                                    )

                                exp_count = 0
                                touched_exp_tables: set[str] = set()
                                for (target_did, canon_src, canon_dst, rel), edge_priv in neighbor_exposure_privacy.items():
                                    # Neighbor exposures NEVER write directly to edge_reinforcement_*
                                    # (enforced by evaluate_hebbian_signal_gate == deny_unconfirmed_neighbor).
                                    if evaluate_hebbian_signal_gate(
                                        "neighbor_exposure",
                                        False,
                                        True,
                                        edge_priv,
                                        exclude_private,
                                    ) != "deny_unconfirmed_neighbor":
                                        continue
                                    gate_dec = evaluate_hebbian_reinforcement_gate(
                                        is_static_export=is_static_export,
                                        reinforce_enabled=eff_reinforce,
                                        exclude_private=exclude_private,
                                        edge_touches_private=edge_priv,
                                        db_writable=db_writable,
                                    )
                                    if gate_dec == "write_private_table":
                                        exp_tbl = "recall_recent_exposures_private"
                                    elif gate_dec == "write_public_table":
                                        exp_tbl = "recall_recent_exposures_public"
                                    else:
                                        continue
                                    conn.execute(
                                        f"INSERT OR REPLACE INTO {exp_tbl}"
                                        "(target_doc_id, src_id, dst_id, rel, exposed_epoch) "
                                        "VALUES (?, ?, ?, ?, ?)",
                                        (target_did, canon_src, canon_dst, rel, now_epoch),
                                    )
                                    touched_exp_tables.add(exp_tbl)
                                    exp_count += 1

                                for exp_tbl in sorted(touched_exp_tables):
                                    _prune_exposure_table(
                                        conn,
                                        exp_tbl,
                                        now_epoch=now_epoch,
                                        ttl_seconds=DEFAULT_HEBBIAN_FOLLOWUP_TTL_SECONDS,
                                    )

                                if wrote_count > 0 or exp_count > 0:
                                    conn.commit()
                                hebbian_edges_reinforced = wrote_count
                                hebbian_neighbor_exposures_recorded = exp_count
                            except sqlite3.OperationalError as exc:
                                _LOGGER.warning("Hebbian reinforcement skipped on read-only recall DB: %s", exc)
                                try:
                                    conn.rollback()
                                except sqlite3.Error:
                                    pass
                                hebbian_edges_reinforced = 0
                                hebbian_neighbor_exposures_recorded = 0

            fenced_hits = [
                _build_fenced_hit(
                    doc=a,
                    author=str(a.get("author") or ""),
                    local_handle=local_handle,
                    team_cfg=team_cfg,
                )
                for a in anchors
            ]

            anchor_id_set = {a["doc_id"] for a in anchors}
            meta_contradictions: list[dict[str, str]] = []
            seen_c_pairs: set[tuple[str, str]] = set()
            for u in sorted(anchor_id_set):
                for v in sorted(contradicts_map.get(u, ())):
                    pair = (u, v) if u < v else (v, u)
                    if pair in seen_c_pairs:
                        continue
                    seen_c_pairs.add(pair)
                    meta_contradictions.append(
                        {
                            "src_id": pair[0],
                            "dst_id": pair[1],
                            "src_card_id": str(doc_records[pair[0]]["card_id"]),
                            "dst_card_id": str(doc_records[pair[1]]["card_id"]),
                        }
                    )
            meta_refutations: list[dict[str, str]] = []
            seen_r_pairs: set[tuple[str, str]] = set()
            for did in sorted(anchor_id_set):
                for dst in sorted(refutes_map.get(did, ())):
                    if (did, dst) not in seen_r_pairs:
                        seen_r_pairs.add((did, dst))
                        meta_refutations.append(
                            {
                                "src_id": did,
                                "dst_id": dst,
                                "src_card_id": str(doc_records[did]["card_id"]),
                                "dst_card_id": str(doc_records[dst]["card_id"]),
                            }
                        )
                for src in sorted(refuted_by_map.get(did, ())):
                    if (src, did) not in seen_r_pairs:
                        seen_r_pairs.add((src, did))
                        meta_refutations.append(
                            {
                                "src_id": src,
                                "dst_id": did,
                                "src_card_id": str(doc_records[src]["card_id"]),
                                "dst_card_id": str(doc_records[did]["card_id"]),
                            }
                        )
        except _EmptyRecallConn:
            pass
        finally:
            if conn is not None:
                conn.close()

    if empty_conn_res is not None:
        return _merge_extension_enclave_recall(
            empty_conn_res,
            root=root,
            query=query,
            limit=eff_limit,
            exclude_private=bool(exclude_private),
            is_static_export=bool(is_static_export),
            viewer=eff_viewer,
            epic=epic,
            reviewed_only=bool(reviewed_only),
            no_decay=bool(no_decay),
            half_life_days=float(half_life_days),
            decay_floor=eff_decay_floor,
            graph_weight=eff_graph_weight,
            reinforce=eff_reinforce,
            semantic=bool(semantic),
            local_handle=local_handle,
            team_cfg=team_cfg,
        )

    if (
        not eff_read_only
        and hebbian_edges_reinforced > 0
        and not is_static_export
        and _hebbian_sync_enabled_in_config(root)
    ):
        try:
            sync_hebbian_crdt(
                root,
                exclude_private=bool(exclude_private),
                import_only=False,
                refresh=False,
            )
        except Exception:  # noqa: BLE001 — never fail a recall query on optional CRDT export
            pass

    result = {
        "query": query,
        "groups": groups,
        "anchors": anchors,
        "bridges": bridges,
        "fenced_hits": fenced_hits,
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "total_hits": len(anchors),
            "bridge_count": len(bridges),
            "exclude_private": bool(exclude_private),
            "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            "visible_scopes": sorted(eff_viewer.visible),
            "reviewed_only": bool(reviewed_only),
            "is_static_export": bool(is_static_export),
            "no_decay": bool(no_decay),
            "semantic_used": semantic_used,
            "semantic_error": semantic_error,
            "vector_coverage_pct": vector_coverage_pct,
            "embedded_doc_count": embedded_doc_count,
            "eligible_doc_count": eligible_doc_count,
            "lexical_fallback": lexical_fallback,
            "embed_batches_run": embed_batches_run,
            "embed_batch_halvings": embed_batch_halvings,
            "half_life_days": float(half_life_days),
            "decay_floor": eff_decay_floor,
            "graph_weight": eff_graph_weight,
            "ppr_iters": ppr_iters_run,
            "ppr_alpha": eff_ppr_alpha,
            "reinforce_enabled": eff_reinforce,
            "read_only": eff_read_only,
            "in_memory_fallback": used_in_memory_fallback,
            "index_stale": bool(ro_index_stale),
            "hebbian_edges_boosted": hebbian_edges_boosted,
            "hebbian_edges_reinforced": hebbian_edges_reinforced,
            "hebbian_neighbor_exposures_recorded": hebbian_neighbor_exposures_recorded,
            "hebbian_decision": hebbian_decision,
            "salience_applied": bool(salience_by_doc),
            "contradictions": meta_contradictions,
            "refutations": meta_refutations,
            "superseded_redirects": superseded_redirects,
            "visibility_decision": gate_base,
            "source_id": cns_config.format_source_id(root, "recall"),
        },
    }
    return _merge_extension_enclave_recall(
        result,
        root=root,
        query=query,
        limit=eff_limit,
        exclude_private=bool(exclude_private),
        is_static_export=bool(is_static_export),
        viewer=eff_viewer,
        epic=epic,
        reviewed_only=bool(reviewed_only),
        no_decay=bool(no_decay),
        half_life_days=float(half_life_days),
        decay_floor=eff_decay_floor,
        graph_weight=eff_graph_weight,
        reinforce=eff_reinforce,
        semantic=bool(semantic),
        local_handle=local_handle,
        team_cfg=team_cfg,
        federated=bool(federated),
    )


def _safe_finite_float(val: Any, default: float = 0.0, *, lo: float | None = None, hi: float | None = None) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    if lo is not None and num < lo:
        num = lo
    if hi is not None and num > hi:
        num = hi
    return num


def _merge_extension_enclave_recall(
    result: dict[str, Any],
    *,
    root: Path,
    query: str,
    limit: int,
    exclude_private: bool,
    is_static_export: bool,
    viewer: cns_storage.ViewerContext,
    epic: str | None = None,
    reviewed_only: bool = False,
    no_decay: bool,
    half_life_days: float,
    decay_floor: float,
    graph_weight: float,
    reinforce: bool,
    semantic: bool,
    local_handle: str,
    team_cfg: Any,
    federated: bool = False,
) -> dict[str, Any]:
    """Optionally merge authorized federated recall hits from trusted ``register_recall_shard_providers`` extensions.

    Fail-closed invariants:
    - Never runs when ``is_static_export=True``, ``exclude_private=True``, or ``viewer`` lacks
      enclave clearance (neither ``local_private`` nor any ``mount:*`` scope).
    - Rejects symlinked ``.cns-enclaves`` directories; zero overhead when absent unless ``federated=True``
      is explicitly requested with an installed extension.
    - Never lets extension errors or malformed payloads break plaintext recall.
    - Force-overwrites ``is_private=True``, ``visibility="private"``, ``visibility_decision``,
      and an isolated non-public ``scope_id`` on every merged hit (anti-spoofing).
    """
    if is_static_export or exclude_private:
        return result
    viewer_has_local_priv = cns_storage.SCOPE_LOCAL_PRIVATE in viewer.visible
    viewer_mount_scopes = {s for s in viewer.visible if s.startswith("mount:")}
    if not viewer_has_local_priv and not viewer_mount_scopes:
        return result
    enc_dir = root / ".cns-enclaves"
    has_local_enc = enc_dir.is_dir() and not (os.path.islink(str(enc_dir)) or enc_dir.is_symlink())
    if enc_dir.exists() or os.path.islink(str(enc_dir)):
        if os.path.islink(str(enc_dir)) or enc_dir.is_symlink():
            return result
        try:
            _assert_no_symlink_or_escape(enc_dir, boundary_root=root, label=".cns-enclaves")
        except (OSError, RecallSecurityError):
            return result
    if not has_local_enc and not federated:
        return result
    try:
        try:
            import cns_extensions as _cns_ext  # noqa: PLC0415
        except ImportError:
            from . import cns_extensions as _cns_ext  # type: ignore[no-redef] # noqa: PLC0415
        if not _cns_ext.has_installed_extensions():
            return result
        accepted, _rejections = _cns_ext.invoke_recall_shard_hooks(
            {"repo_root": str(root), "federated": bool(federated)},
            repo_root=root,
        )
    except Exception:  # noqa: BLE001 — fail-closed on extension discovery error
        return result

    if not accepted:
        return result

    enclaves_queried: list[str] = []
    enclaves_locked: list[str] = []
    enclave_errors: list[str] = []
    merged_anchors: list[dict[str, Any]] = list(result.get("anchors") or [])
    seen_doc_ids: set[str] = {str(a.get("doc_id") or "") for a in merged_anchors}
    enclave_doc_ids: set[str] = set()
    extra_hebbian_reinforced = 0
    epic_filter_norm = str(epic or "").strip().lower()

    for _pid, entry in sorted(accepted.items()):
        provider = entry.get("provider") if isinstance(entry, Mapping) else None
        query_fn = getattr(provider, "query_enclave_recall", None)
        if not callable(query_fn):
            continue
        try:
            call_kwargs: dict[str, Any] = {
                "repo_root": root,
                "query": query,
                "limit": limit,
                "exclude_private": False,
                "viewer": viewer,
                "no_decay": no_decay,
                "half_life_days": half_life_days,
                "decay_floor": decay_floor,
                "graph_weight": graph_weight,
                "reinforce": reinforce,
                "semantic": semantic,
            }
            try:
                import inspect as _inspect  # noqa: PLC0415

                sig = _inspect.signature(query_fn)
                if "federated" in sig.parameters or any(
                    p.kind == _inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    call_kwargs["federated"] = bool(federated)
            except (TypeError, ValueError):
                pass
            ext_res = query_fn(**call_kwargs)
        except Exception as exc:  # noqa: BLE001 — fail-closed per provider
            enclave_errors.append(f"{_pid}:{type(exc).__name__}")
            continue
        if not isinstance(ext_res, Mapping):
            continue
        for h in ext_res.get("enclaves_queried") or ():
            hs = str(h).strip()
            if hs and hs not in enclaves_queried:
                enclaves_queried.append(hs)
        for h in ext_res.get("enclaves_locked") or ():
            hs = str(h).strip()
            if hs and hs not in enclaves_locked:
                enclaves_locked.append(hs)
        for err_s in ext_res.get("errors") or ():
            es = str(err_s).strip()
            if es:
                enclave_errors.append(es)
        try:
            extra_hebbian_reinforced += max(0, int(ext_res.get("hebbian_edges_reinforced") or 0))
        except (TypeError, ValueError):
            pass
        for raw_hit in ext_res.get("anchors") or ():
            if not isinstance(raw_hit, Mapping):
                continue
            try:
                did = str(raw_hit.get("doc_id") or "").strip()
                if not did or did in seen_doc_ids:
                    continue
                # Defense-in-depth: never accept bulk hits claiming to originate from a non-indexed enclave.
                if str(raw_hit.get("index_mode") or "").strip().lower() == "none":
                    continue
                enc_handle = str(raw_hit.get("enclave_handle") or "").strip()
                if not enc_handle or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", enc_handle):
                    continue
                if epic_filter_norm and enc_handle.lower() != epic_filter_norm:
                    continue
                if reviewed_only and str(raw_hit.get("review_status") or "").strip().lower() != "reviewed":
                    continue
                forced_scope = f"mount:{enc_handle}"
                if not viewer_has_local_priv and forced_scope not in viewer_mount_scopes:
                    continue
                hit = dict(raw_hit)
                grp = str(hit.get("group") or "active")
                if grp not in _GROUP_KEYS:
                    grp = "active"
                hit["group"] = grp
                # Force-overwrite security-critical fields (never trust extension-supplied visibility/scope).
                hit["is_private"] = True
                hit["visibility"] = "private"
                hit["visibility_decision"] = "allow_enclave_decrypted"
                hit["scope_id"] = forced_scope
                hit["enclave_handle"] = enc_handle
                hit["score"] = _safe_finite_float(hit.get("score"), default=0.0, lo=0.0)
                hit["updated_epoch"] = _safe_finite_float(hit.get("updated_epoch"), default=0.0, lo=0.0)
                hit["title"] = str(hit.get("title") or did)
                hit["snippet"] = str(hit.get("snippet") or hit["title"])
                hit["rel_path"] = str(hit.get("rel_path") or f"enclave://{enc_handle}/{hit.get('logical_key') or did}")
                hit["kind"] = str(hit.get("kind") or "enclave_card")
                hit["epic_id"] = enc_handle
                hit["card_id"] = str(hit.get("logical_key") or did)
                hit["status"] = str(hit.get("status") or "active")
                hit.setdefault("contradicts", [])
                hit.setdefault("refutes", [])
                hit.setdefault("refuted_by", [])
                hit.setdefault("is_contested", False)
                hit.setdefault("is_refuted", False)
                hit.setdefault("superseded_by", [])
                hit.setdefault("redirected_from", [])
                merged_anchors.append(hit)
                seen_doc_ids.add(did)
                enclave_doc_ids.add(did)
            except Exception as exc:  # noqa: BLE001 — isolate malformed hit
                enclave_errors.append(f"{_pid}:hit:{type(exc).__name__}")
                continue

    meta = result.get("meta")
    if enclave_doc_ids:
        try:
            merged_anchors.sort(
                key=lambda item: (
                    -_safe_finite_float(item.get("score"), default=0.0),
                    -_safe_finite_float(item.get("updated_epoch"), default=0.0),
                    str(item.get("doc_id") or ""),
                )
            )
            final_anchors = merged_anchors[:limit]
            final_groups: dict[str, list[dict[str, Any]]] = {k: [] for k in _GROUP_KEYS}
            for item in final_anchors:
                g_key = str(item.get("group") or "active")
                final_groups[g_key if g_key in final_groups else "active"].append(item)
            final_fenced = [
                _build_fenced_hit(
                    doc=a,
                    author=str(a.get("author") or ""),
                    local_handle=local_handle,
                    team_cfg=team_cfg,
                )
                for a in final_anchors
            ]
            result["anchors"] = final_anchors
            result["groups"] = final_groups
            result["fenced_hits"] = final_fenced
            retained_enclave_hits = sum(1 for a in final_anchors if str(a.get("doc_id") or "") in enclave_doc_ids)
            if isinstance(meta, dict):
                meta["total_hits"] = len(final_anchors)
        except Exception as exc:  # noqa: BLE001 — preserve plaintext recall result on unexpected merge error
            enclave_errors.append(f"merge:{type(exc).__name__}")
            retained_enclave_hits = 0
    else:
        retained_enclave_hits = 0

    if isinstance(meta, dict):
        meta["enclaves_queried"] = sorted(enclaves_queried)
        meta["enclaves_locked"] = sorted(enclaves_locked)
        meta["enclave_hits_merged"] = retained_enclave_hits
        if extra_hebbian_reinforced:
            meta["hebbian_edges_reinforced"] = int(meta.get("hebbian_edges_reinforced") or 0) + extra_hebbian_reinforced
        if enclave_errors:
            meta["enclave_recall_errors"] = enclave_errors

    return result


# ---------------------------------------------------------------------------
# Git-Synced CRDT Hebbian Memory (.cns-hebbian/{public,shared}/<device>.jsonl)
# ---------------------------------------------------------------------------

HEBBIAN_CRDT_DIR_NAME = ".cns-hebbian"
MAX_HEBBIAN_CRDT_FILE_BYTES = 4 * 1024 * 1024
MAX_HEBBIAN_CRDT_HITS = 1_000_000.0
_HEBBIAN_DEVICE_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _resolve_hebbian_device_id(repo_root: Path, actor_id: str | None = None) -> str:
    raw = str(actor_id or "").strip()
    if not raw:
        try:
            cfg = cns_config.load_repo_config(repo_root=repo_root)
            loc = cns_config.resolve_local_identity(repo_root, cfg) if isinstance(cfg, dict) else {}
            raw = str((loc or {}).get("handle") or "").strip()
        except Exception:  # noqa: BLE001
            raw = ""
    if not raw:
        # Never embed raw local hostname (may contain personal name) into Git-tracked filenames.
        host = socket.gethostname() or "local"
        digest = hashlib.sha256(f"hebbian-dev\x00{host}\x00{repo_root.name}".encode("utf-8")).hexdigest()[:12]
        raw = f"dev-{digest}"
    clean = _HEBBIAN_DEVICE_RE.sub("-", raw).strip("-._")[:48]
    return clean or "dev-local"


def _repo_allows_shared_hebbian_log(repo_root: Path) -> bool:
    """Only ``private_team`` / ``local_only`` repos may track ``repo_private`` Hebbian edges."""
    try:
        policy = cns_privacy.load_privacy_policy(repo_root)
        posture = str(policy.get("repo_posture") or "").strip().lower()
        return posture in ("private_team", "local_only")
    except Exception:  # noqa: BLE001 — fail closed
        return False


def _hebbian_sync_enabled_in_config(repo_root: Path) -> bool:
    """Return True iff repo config opts into Git-synced CRDT Hebbian export (``recall.hebbian_sync: true``)."""
    try:
        cfg = cns_config.load_repo_config(repo_root=repo_root)
        rec = cfg.get("recall") if isinstance(cfg, dict) else None
        if isinstance(rec, dict):
            return bool(rec.get("hebbian_sync", False))
    except Exception:  # noqa: BLE001
        pass
    return False


def _is_forbidden_crdt_identifier(raw_id_or_rel: str, *, extra_private_roots: Sequence[str] = ()) -> bool:
    s = str(raw_id_or_rel or "").strip().replace("\\", "/")
    if not s:
        return True
    low = s.lower()
    if (
        low.startswith("enclave:")
        or "enclave://" in low
        or "cns+enc://" in low
        or "cns://git_enclave/" in low
        or ":enclave:" in low
        or _is_local_private_rel_posix(low)
    ):
        return True
    for needle in (
        ".cns-local/",
        ".eos-local/",
        ".cns-board/",
        ".cns-chat/",
        ".cns-enclaves/",
        "internal/private/",
        "internal/founder-private/",
    ):
        if needle in low or low.startswith(needle.rstrip("/")):
            return True
    for pfx in extra_private_roots:
        p = str(pfx or "").strip().replace("\\", "/").strip("/").lower()
        if p and (low == p or low.startswith(p + "/") or f"/{p}/" in f"/{low}/"):
            return True
    return False


def _read_crdt_partition_per_device(
    root: Path,
    part_dir: Path,
    *,
    expected_scope: str | None = None,
) -> dict[tuple[str, str, str], dict[str, tuple[float, float, float]]]:
    """Read per-device G-Counter CRDT Hebbian slots from ``part_dir/*.jsonl`` via ``ArtifactStoreProvider``."""
    if not part_dir.is_dir() or os.path.islink(str(part_dir)) or part_dir.is_symlink():
        return {}
    try:
        _assert_no_symlink_or_escape(part_dir, boundary_root=root, label=part_dir.name)
    except (OSError, RecallSecurityError):
        return {}

    per_edge_device: dict[tuple[str, str, str], dict[str, tuple[float, float, float]]] = {}
    try:
        reg = cns_storage.StoreRegistry.for_repo(root)
        store = reg.get_provider(cns_storage.DEFAULT_MOUNT)
        backend_id = store.capabilities().backend_id
        rel_prefix = part_dir.relative_to(root).as_posix()
        viewer = cns_storage.ViewerContext.local_cli()
        entries = sorted(part_dir.iterdir(), key=lambda p: p.name)
    except (OSError, ValueError, cns_storage.StorageError):
        return {}

    for fp in entries:
        if not fp.name.endswith(".jsonl") or os.path.islink(str(fp)) or fp.is_symlink() or not fp.is_file():
            continue
        try:
            _assert_no_symlink_or_escape(fp, boundary_root=part_dir, label=fp.name)
            st = fp.stat()
            if st.st_size <= 0 or st.st_size > MAX_HEBBIAN_CRDT_FILE_BYTES:
                continue
            ref = cns_storage.ObjRef(
                backend=backend_id,
                mount=cns_storage.DEFAULT_MOUNT,
                logical_key=f"{rel_prefix}/{fp.name}",
            )
            res = store.read(ref, viewer=viewer, max_bytes=MAX_HEBBIAN_CRDT_FILE_BYTES)
            if not isinstance(res, cns_storage.Readable):
                continue
            raw_text = res.as_text()
        except (OSError, ValueError, RecallSecurityError, cns_storage.StorageError):
            continue
        default_dev = fp.stem
        for line in raw_text.splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                rec = json.loads(s)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            src = str(rec.get("src") or "").strip()
            dst = str(rec.get("dst") or "").strip()
            rel = str(rec.get("rel") or "").strip()
            if not src or not dst or not rel or src == dst:
                continue
            if _is_forbidden_crdt_identifier(src) or _is_forbidden_crdt_identifier(dst):
                continue
            if expected_scope is not None:
                rec_scope = str(rec.get("scope") or "").strip().lower()
                if rec_scope and rec_scope != expected_scope:
                    continue
            try:
                hits = float(rec.get("hits") or 0.0)
                org_hits = float(rec.get("organic_hits") if rec.get("organic_hits") is not None else hits)
                last_ep = float(rec.get("last_epoch") or 0.0)
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(hits) and math.isfinite(org_hits) and math.isfinite(last_ep)):
                continue
            if hits <= 0.0:
                continue
            hits = min(MAX_HEBBIAN_CRDT_HITS, hits)
            org_hits = max(0.0, min(MAX_HEBBIAN_CRDT_HITS, org_hits))
            last_ep = max(0.0, last_ep)
            dev = str(rec.get("device") or default_dev).strip() or default_dev
            ekey = (src, dst, rel)
            dev_map = per_edge_device.setdefault(ekey, {})
            prev = dev_map.get(dev)
            if prev is None:
                dev_map[dev] = (hits, org_hits, last_ep)
            else:
                dev_map[dev] = (max(prev[0], hits), max(prev[1], org_hits), max(prev[2], last_ep))
    return per_edge_device


def _aggregate_crdt_per_device(
    per_edge_device: Mapping[tuple[str, str, str], Mapping[str, tuple[float, float, float]]],
) -> dict[tuple[str, str, str], tuple[float, float, float]]:
    merged: dict[tuple[str, str, str], tuple[float, float, float]] = {}
    for ekey, dev_map in per_edge_device.items():
        tot_hits = min(MAX_HEBBIAN_CRDT_HITS, sum(v[0] for v in dev_map.values()))
        tot_org = min(MAX_HEBBIAN_CRDT_HITS, sum(v[1] for v in dev_map.values()))
        max_ep = max(v[2] for v in dev_map.values())
        merged[ekey] = (tot_hits, tot_org, max_ep)
    return merged


def _read_crdt_partition_dir(
    root: Path,
    part_dir: Path,
    *,
    expected_scope: str | None = None,
) -> dict[tuple[str, str, str], tuple[float, float, float]]:
    return _aggregate_crdt_per_device(
        _read_crdt_partition_per_device(root, part_dir, expected_scope=expected_scope)
    )


def _import_hebbian_crdt_logs_in_conn(
    conn: sqlite3.Connection,
    repo_root: Path,
    *,
    exclude_private: bool = False,
) -> dict[str, int]:
    """Merge tracked ``.cns-hebbian/`` CRDT logs monotonically into local ``recall_index.sqlite``."""
    base_dir = repo_root / HEBBIAN_CRDT_DIR_NAME
    if not base_dir.is_dir() or os.path.islink(str(base_dir)) or base_dir.is_symlink():
        return {"public_merged": 0, "shared_merged": 0}
    try:
        _assert_no_symlink_or_escape(base_dir, boundary_root=repo_root, label=HEBBIAN_CRDT_DIR_NAME)
    except (OSError, RecallSecurityError):
        return {"public_merged": 0, "shared_merged": 0}

    _ensure_hebbian_tables(conn)
    _ensure_hebbian_source_columns(conn)
    now_ep = datetime.now(timezone.utc).timestamp()

    def _merge_into_table(table_name: str, aggregated: dict[tuple[str, str, str], tuple[float, float, float]]) -> int:
        if not aggregated:
            return 0
        tcols = _table_columns(conn, table_name)
        has_src = "source" in tcols and "organic_hits" in tcols
        count = 0
        for (src, dst, rel), (crdt_hits, crdt_org, crdt_ep) in aggregated.items():
            row = conn.execute(
                f"SELECT hits, last_traversed_epoch{', organic_hits' if has_src else ''} "
                f"FROM {table_name} WHERE src_id = ? AND dst_id = ? AND rel = ?",
                (src, dst, rel),
            ).fetchone()
            cur_hits = float(row["hits"]) if row is not None else 0.0
            cur_ep = float(row["last_traversed_epoch"]) if row is not None else 0.0
            cur_org = float(row["organic_hits"]) if (row is not None and has_src) else 0.0
            new_hits = max(cur_hits, crdt_hits)
            new_org = max(cur_org, crdt_org)
            new_ep = max(cur_ep, crdt_ep)
            if row is None or new_hits > cur_hits + 1e-9 or new_ep > cur_ep + 1e-9 or new_org > cur_org + 1e-9:
                _, boost = compute_hebbian_edge_boost(new_hits, last_traversed_epoch=new_ep, now_epoch=now_ep)
                if has_src:
                    conn.execute(
                        f"INSERT OR REPLACE INTO {table_name}"
                        "(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch, source, organic_hits) "
                        "VALUES (?, ?, ?, ?, ?, ?, 'crdt_sync', ?)",
                        (src, dst, rel, new_hits, boost, new_ep, new_org),
                    )
                else:
                    conn.execute(
                        f"INSERT OR REPLACE INTO {table_name}"
                        "(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (src, dst, rel, new_hits, boost, new_ep),
                    )
                count += 1
        return count

    pub_agg = _read_crdt_partition_dir(repo_root, base_dir / "public", expected_scope="public")
    pub_merged = _merge_into_table("edge_reinforcement_public", pub_agg)

    shared_merged = 0
    if (not exclude_private) and _repo_allows_shared_hebbian_log(repo_root):
        shared_agg = _read_crdt_partition_dir(repo_root, base_dir / "shared", expected_scope="repo_private")
        shared_merged = _merge_into_table("edge_reinforcement_private", shared_agg)

    return {"public_merged": pub_merged, "shared_merged": shared_merged}


def prune_hebbian_edges(
    repo_root: Path | str,
    *,
    card_ids: Sequence[str] = (),
    epic_ids: Sequence[str] = (),
    actor_id: str | None = None,
    prune_own_crdt: bool = True,
    check_peer_crdt: bool = True,
) -> dict[str, Any]:
    """Explicitly prune transferred/severed Hebbian edges from SQLite and own ``.cns-hebbian/`` CRDT log.

    Must run *before* ``build_or_refresh_recall_index`` because CRDT import merges monotonically.
    Never modifies another device's ``<other-device>.jsonl`` file (preserving single-writer CRDT
    ownership); instead returns ``peer_residual_files`` so ``--shred-source`` callers can fail closed.
    """
    root = _resolve_repo_root(repo_root)
    norm_cards = {str(c).strip() for c in card_ids if str(c).strip()}
    norm_epics = {str(e).strip() for e in epic_ids if str(e).strip()}

    def _strip_doc_prefix(raw_id: str) -> str:
        s0 = str(raw_id or "").strip()
        for pfx in ("card:", "decision:", "spec:", "ref:"):
            if s0.startswith(pfx):
                return s0[len(pfx):]
        return s0

    norm_qual_cards: set[str] = set()
    norm_bare_cards: set[str] = set()
    for c_raw in norm_cards:
        c_body = _strip_doc_prefix(c_raw)
        if "/" in c_body:
            norm_qual_cards.add(c_body)
        else:
            norm_bare_cards.add(c_body)

    def _matches_target(node_id: str) -> bool:
        s = str(node_id or "").strip()
        if not s:
            return False
        body = _strip_doc_prefix(s)
        if s in norm_cards or s in norm_epics or body in norm_epics or body in norm_qual_cards:
            return True
        if "/" in body:
            head, tail = body.rsplit("/", 1)
            head_ep = head.rsplit("/", 1)[-1]
            for ep in norm_epics:
                if ep and (
                    body == ep
                    or body.startswith(ep + "/")
                    or head == ep
                    or head_ep == ep
                    or f"/{ep}/" in f"/{body}/"
                ):
                    return True
            if f"{head_ep}/{tail}" in norm_qual_cards:
                return True
            if tail in norm_bare_cards:
                if not norm_epics or head_ep in norm_epics:
                    return True
        else:
            if body in norm_bare_cards:
                return True
        return False

    db_pruned_public = 0
    db_pruned_private = 0
    crdt_pruned_own = 0
    peer_residual_files: list[str] = []

    if not norm_cards and not norm_epics:
        return {
            "ok": True,
            "db_pruned_public": 0,
            "db_pruned_private": 0,
            "crdt_pruned_own": 0,
            "peer_residual_files": [],
        }

    # 1. Prune local SQLite reinforcement and recent-exposure tables if index exists.
    cand_dbs: list[Path] = []
    for cand in (
        recall_index_path(root),
        root / ".cns-local" / "recall_index.sqlite",
        root / ".eos-local" / "recall_index.sqlite",
    ):
        if cand.is_file() and not cand.is_symlink() and cand not in cand_dbs:
            cand_dbs.append(cand)
    if cand_dbs:
        with recall_index_lock(root):
            for db_path in cand_dbs:
                conn = sqlite3.connect(str(db_path))
                conn.row_factory = sqlite3.Row
                try:
                    existing_tables = {
                        r[0]
                        for r in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                    for tbl_name, is_pub in (
                        ("edge_reinforcement_public", True),
                        ("edge_reinforcement_private", False),
                    ):
                        if tbl_name not in existing_tables:
                            continue
                        rows = conn.execute(
                            f"SELECT rowid, src_id, dst_id FROM {tbl_name}"
                        ).fetchall()
                        to_del = [
                            (r["rowid"],)
                            for r in rows
                            if _matches_target(r["src_id"]) or _matches_target(r["dst_id"])
                        ]
                        if to_del:
                            conn.executemany(
                                f"DELETE FROM {tbl_name} WHERE rowid = ?",
                                to_del,
                            )
                            if is_pub:
                                db_pruned_public += len(to_del)
                            else:
                                db_pruned_private += len(to_del)
                    for exp_tbl in (
                        "recall_recent_exposures_public",
                        "recall_recent_exposures_private",
                    ):
                        if exp_tbl not in existing_tables:
                            continue
                        exp_rows = conn.execute(
                            f"SELECT rowid, target_doc_id, src_id, dst_id FROM {exp_tbl}"
                        ).fetchall()
                        exp_del = [
                            (r["rowid"],)
                            for r in exp_rows
                            if _matches_target(r["target_doc_id"])
                            or _matches_target(r["src_id"])
                            or _matches_target(r["dst_id"])
                        ]
                        if exp_del:
                            conn.executemany(
                                f"DELETE FROM {exp_tbl} WHERE rowid = ?",
                                exp_del,
                            )
                    conn.commit()
                finally:
                    conn.close()

    # 2. Prune own device's .cns-hebbian JSONL via ArtifactStoreProvider and detect peer residuals.
    base_dir = root / HEBBIAN_CRDT_DIR_NAME
    if base_dir.is_dir() and not base_dir.is_symlink():
        _assert_no_symlink_or_escape(base_dir, boundary_root=root, label=HEBBIAN_CRDT_DIR_NAME)
        own_device = _resolve_hebbian_device_id(root, actor_id=actor_id)
        own_fname = f"{own_device}.jsonl"
        try:
            reg = cns_storage.StoreRegistry.for_repo(root)
            store = reg.get_provider(cns_storage.DEFAULT_MOUNT)
            backend_id = store.capabilities().backend_id
            cli_viewer = cns_storage.ViewerContext.local_cli()
        except cns_storage.StorageError:
            store = None
            backend_id = ""
            cli_viewer = None
        if store is not None and cli_viewer is not None:
            for part in ("public", "shared"):
                part_dir = base_dir / part
                if not part_dir.is_dir() or part_dir.is_symlink():
                    continue
                scope_id = cns_storage.SCOPE_PUBLIC if part == "public" else cns_storage.SCOPE_REPO_PRIVATE
                for jf in sorted(part_dir.glob("*.jsonl")):
                    if jf.is_symlink() or not jf.is_file():
                        continue
                    rel_p = jf.relative_to(root).as_posix()
                    ref = cns_storage.ObjRef(
                        backend=backend_id,
                        mount=cns_storage.DEFAULT_MOUNT,
                        logical_key=rel_p,
                    )
                    res_obj = store.read(ref, viewer=cli_viewer, max_bytes=MAX_HEBBIAN_CRDT_FILE_BYTES)
                    if not isinstance(res_obj, cns_storage.Readable):
                        continue
                    raw_lines = res_obj.as_text().splitlines()
                    kept: list[str] = []
                    matched_here = 0
                    for line in raw_lines:
                        stripped = line.strip()
                        if not stripped:
                            continue
                        try:
                            rec = json.loads(stripped)
                        except json.JSONDecodeError:
                            kept.append(line)
                            continue
                        src_id = str(rec.get("src") or rec.get("src_id") or "")
                        dst_id = str(rec.get("dst") or rec.get("dst_id") or "")
                        if _matches_target(src_id) or _matches_target(dst_id):
                            matched_here += 1
                        else:
                            kept.append(line)
                    if matched_here > 0:
                        if jf.name == own_fname and prune_own_crdt:
                            new_body = ("\n".join(kept) + "\n") if kept else ""
                            store.write_cas(
                                ref,
                                new_body,
                                expected_version=getattr(res_obj, "version_token", cns_storage.UNCONDITIONAL),
                                scope_id=scope_id,
                            )
                            crdt_pruned_own += matched_here
                        elif check_peer_crdt and jf.name != own_fname:
                            if rel_p not in peer_residual_files:
                                peer_residual_files.append(rel_p)

    return {
        "ok": True,
        "db_pruned_public": db_pruned_public,
        "db_pruned_private": db_pruned_private,
        "crdt_pruned_own": crdt_pruned_own,
        "peer_residual_files": sorted(peer_residual_files),
    }


def _collect_non_local_shard_hebbian_rows(
    root: Path,
    *,
    allow_shared: bool,
) -> tuple[dict[tuple[str, str, str], tuple[float, float, float]], dict[tuple[str, str, str], tuple[float, float, float]]]:
    """Read reinforced edges strictly from ``public`` and (if allowed) ``repo_private`` recall shards.

    Never opens or reads ``local_private`` or isolated (``mount:*``/``tenant:*``/``stream:*``) shards,
    preserving D-20261218-06 noninterference during CRDT Hebbian export.
    """
    pub_rows: dict[tuple[str, str, str], tuple[float, float, float]] = {}
    shared_rows: dict[tuple[str, str, str], tuple[float, float, float]] = {}
    shard_dirs: list[Path] = []
    for base_name in (".cns-local", ".eos-local"):
        base_d = root / base_name
        if not base_d.is_dir() or base_d.is_symlink():
            continue
        sd = base_d / "recall_shards"
        if sd.is_dir() and not sd.is_symlink():
            shard_dirs.append(sd)
    if not shard_dirs:
        return pub_rows, shared_rows
    allowed_scopes = {cns_storage.SCOPE_PUBLIC}
    if allow_shared:
        allowed_scopes.add(cns_storage.SCOPE_REPO_PRIVATE)
    for sd in shard_dirs:
        for sf in sorted(sd.glob("*.sqlite")):
            if sf.is_symlink() or not sf.is_file():
                continue
            try:
                sconn = sqlite3.connect(f"{sf.resolve().as_uri()}?mode=ro", uri=True)
                sconn.row_factory = sqlite3.Row
            except (sqlite3.Error, ValueError, OSError):
                continue
            try:
                tbls = {
                    str(r[0])
                    for r in sconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "shard_meta" not in tbls or "edge_reinforcement" not in tbls:
                    continue
                meta_row = sconn.execute(
                    "SELECT value FROM shard_meta WHERE key = 'scope_id'"
                ).fetchone()
                sc = str(meta_row[0] or "").strip().lower() if meta_row is not None else ""
                if sc not in allowed_scopes:
                    continue
                target = pub_rows if sc == cns_storage.SCOPE_PUBLIC else shared_rows
                for r in sconn.execute(
                    "SELECT src_id, dst_id, rel, hits, last_traversed_epoch, organic_hits "
                    "FROM edge_reinforcement ORDER BY src_id, dst_id, rel"
                ).fetchall():
                    ekey = (str(r["src_id"]), str(r["dst_id"]), str(r["rel"]))
                    h_val = float(r["hits"])
                    o_val = float(r["organic_hits"])
                    ep_val = float(r["last_traversed_epoch"])
                    prev = target.get(ekey)
                    if prev is None:
                        target[ekey] = (h_val, o_val, ep_val)
                    else:
                        target[ekey] = (max(prev[0], h_val), max(prev[1], o_val), max(prev[2], ep_val))
            except sqlite3.Error:
                continue
            finally:
                sconn.close()
    return pub_rows, shared_rows


def sync_hebbian_crdt(
    repo_root: Path | str,
    *,
    actor_id: str | None = None,
    exclude_private: bool = False,
    import_only: bool = False,
    refresh: bool = True,
) -> dict[str, Any]:
    """Two-way idempotent, privacy-partitioned Git CRDT sync for Hebbian reinforcement weights."""
    root = _resolve_repo_root(repo_root)
    if refresh:
        build_or_refresh_recall_index(root)
    device_id = _resolve_hebbian_device_id(root, actor_id=actor_id)
    allow_shared = (not exclude_private) and _repo_allows_shared_hebbian_log(root)

    # Load live privacy context and peer per-device CRDT slots OUTSIDE recall_index_lock
    # so this device exports ONLY its own monotonic G-Counter slot (preventing Fibonacci double-counting).
    policy = cns_privacy.load_privacy_policy(root)
    priv_root_str = str(policy.get("private_storage_root") or cns_privacy.DEFAULT_PRIVATE_STORAGE_ROOT)
    extra_priv_roots = (priv_root_str,) if priv_root_str else ()
    is_doc_live_private = _build_live_privacy_checker(root)

    base_dir = root / HEBBIAN_CRDT_DIR_NAME
    pub_peer_map = _read_crdt_partition_per_device(root, base_dir / "public", expected_scope="public")
    shared_peer_map = (
        _read_crdt_partition_per_device(root, base_dir / "shared", expected_scope="repo_private")
        if allow_shared
        else {}
    )

    pub_rows_out: list[dict[str, Any]] = []
    shared_rows_out: list[dict[str, Any]] = []
    skipped_local_private = 0
    candidate_shared_rows: list[tuple[str, str, str, float, float, float, dict[str, Any], dict[str, Any]]] = []

    with recall_index_lock(root):
        conn = _open_recall_db(root, create=True)
        assert conn is not None
        try:
            merged_stats = _import_hebbian_crdt_logs_in_conn(conn, root, exclude_private=exclude_private)
            conn.commit()
            if not import_only:
                doc_info: dict[str, dict[str, Any]] = {}
                existing_tbls = _get_existing_tables(conn)
                meta_by_id: dict[str, dict[str, Any]] = {}
                if "doc_meta" in existing_tbls:
                    for mrow in conn.execute("SELECT doc_id, meta_json FROM doc_meta").fetchall():
                        try:
                            meta_by_id[str(mrow["doc_id"])] = json.loads(str(mrow["meta_json"] or "{}"))
                        except ValueError:
                            meta_by_id[str(mrow["doc_id"])] = {}
                if "docs" in existing_tbls:
                    for drow in conn.execute(
                        "SELECT doc_id, epic_id, scope_id, rel_path, visibility, is_private FROM docs"
                    ).fetchall():
                        did_s = str(drow["doc_id"])
                        doc_info[did_s] = {
                            "doc_id": did_s,
                            "epic_id": str(drow["epic_id"] or ""),
                            "scope_id": str(drow["scope_id"] or ""),
                            "rel_path": str(drow["rel_path"] or ""),
                            "visibility": str(drow["visibility"] or "").strip().lower(),
                            "is_private": int(drow["is_private"] or 0),
                            "meta": meta_by_id.get(did_s) or {},
                        }

                def _endpoint_allowed_for_public(did: str) -> bool:
                    # Fail-closed allowlist: endpoint MUST exist in live docs, be non-private, and public scope.
                    info = doc_info.get(did)
                    if info is None:
                        return False
                    if _is_forbidden_crdt_identifier(did, extra_private_roots=extra_priv_roots):
                        return False
                    if _is_forbidden_crdt_identifier(info["rel_path"], extra_private_roots=extra_priv_roots):
                        return False
                    if info["is_private"] or info["scope_id"] != cns_storage.SCOPE_PUBLIC:
                        return False
                    if info["visibility"] not in ("", "public"):
                        return False
                    try:
                        if is_doc_live_private(info, info["meta"], force_disk_check=True):
                            return False
                    except Exception:  # noqa: BLE001 — fail closed
                        return False
                    return True

                def _endpoint_precheck_for_shared(did: str) -> dict[str, Any] | None:
                    info = doc_info.get(did)
                    if info is None:
                        return None
                    if _is_forbidden_crdt_identifier(did, extra_private_roots=extra_priv_roots):
                        return None
                    if _is_forbidden_crdt_identifier(info["rel_path"], extra_private_roots=extra_priv_roots):
                        return None
                    if ":" in info["scope_id"]:
                        return None
                    meta_sc = str(info["meta"].get("scope_id") or "").strip().lower()
                    if ":" in meta_sc:
                        return None
                    return info

                def _compute_self_slot(
                    ekey: tuple[str, str, str],
                    db_hits: float,
                    db_org: float,
                    peer_map: Mapping[tuple[str, str, str], Mapping[str, tuple[float, float, float]]],
                ) -> tuple[float, float]:
                    dev_slots = peer_map.get(ekey) or {}
                    prev_self = dev_slots.get(device_id)
                    prev_self_hits = prev_self[0] if prev_self is not None else 0.0
                    prev_self_org = prev_self[1] if prev_self is not None else 0.0
                    others_hits = sum(v[0] for d, v in dev_slots.items() if d != device_id)
                    others_org = sum(v[1] for d, v in dev_slots.items() if d != device_id)
                    self_hits = max(prev_self_hits, max(0.0, db_hits - others_hits))
                    self_org = max(prev_self_org, max(0.0, db_org - others_org))
                    return (
                        min(MAX_HEBBIAN_CRDT_HITS, self_hits),
                        min(MAX_HEBBIAN_CRDT_HITS, self_org),
                    )

                shard_pub_map, shard_shared_map = _collect_non_local_shard_hebbian_rows(
                    root, allow_shared=allow_shared
                )
                merged_pub_rows: dict[tuple[str, str, str], tuple[float, float, float]] = dict(shard_pub_map)
                for r in conn.execute(
                    "SELECT src_id, dst_id, rel, hits, last_traversed_epoch, organic_hits "
                    "FROM edge_reinforcement_public ORDER BY src_id, dst_id, rel"
                ).fetchall():
                    ekey = (str(r["src_id"]), str(r["dst_id"]), str(r["rel"]))
                    h_val = float(r["hits"])
                    o_val = float(r["organic_hits"])
                    ep_val = float(r["last_traversed_epoch"])
                    prev = merged_pub_rows.get(ekey)
                    merged_pub_rows[ekey] = (
                        (h_val, o_val, ep_val)
                        if prev is None
                        else (max(prev[0], h_val), max(prev[1], o_val), max(prev[2], ep_val))
                    )
                for (src_s, dst_s, rel_s), (h_val, o_val, ep_val) in sorted(merged_pub_rows.items()):
                    if not (_endpoint_allowed_for_public(src_s) and _endpoint_allowed_for_public(dst_s)):
                        skipped_local_private += 1
                        continue
                    self_h, self_o = _compute_self_slot(
                        (src_s, dst_s, rel_s),
                        h_val,
                        o_val,
                        pub_peer_map,
                    )
                    if self_h <= 0.0:
                        continue
                    pub_rows_out.append(
                        {
                            "device": device_id,
                            "dst": dst_s,
                            "hits": round(self_h, 6),
                            "last_epoch": round(ep_val, 3),
                            "organic_hits": round(self_o, 6),
                            "rel": rel_s,
                            "scope": "public",
                            "src": src_s,
                        }
                    )
                if allow_shared:
                    merged_shared_rows: dict[tuple[str, str, str], tuple[float, float, float]] = dict(shard_shared_map)
                    for r in conn.execute(
                        "SELECT src_id, dst_id, rel, hits, last_traversed_epoch, organic_hits "
                        "FROM edge_reinforcement_private ORDER BY src_id, dst_id, rel"
                    ).fetchall():
                        ekey = (str(r["src_id"]), str(r["dst_id"]), str(r["rel"]))
                        h_val = float(r["hits"])
                        o_val = float(r["organic_hits"])
                        ep_val = float(r["last_traversed_epoch"])
                        prev = merged_shared_rows.get(ekey)
                        merged_shared_rows[ekey] = (
                            (h_val, o_val, ep_val)
                            if prev is None
                            else (max(prev[0], h_val), max(prev[1], o_val), max(prev[2], ep_val))
                        )
                    for (src_s, dst_s, rel_s), (h_val, o_val, ep_val) in sorted(merged_shared_rows.items()):
                        src_info = _endpoint_precheck_for_shared(src_s)
                        dst_info = _endpoint_precheck_for_shared(dst_s)
                        if src_info is None or dst_info is None:
                            skipped_local_private += 1
                            continue
                        self_h, self_o = _compute_self_slot(
                            (src_s, dst_s, rel_s),
                            h_val,
                            o_val,
                            shared_peer_map,
                        )
                        if self_h <= 0.0:
                            continue
                        candidate_shared_rows.append(
                            (src_s, dst_s, rel_s, self_h, self_o, ep_val, src_info, dst_info)
                        )
        finally:
            conn.close()

    # Verify live frontmatter visibility/scope_id OUTSIDE recall_index_lock via ArtifactStoreProvider
    # so explicit `visibility: local_private` / isolated-scope cards under tracked dirs NEVER export.
    if allow_shared and candidate_shared_rows:
        reg_chk = cns_storage.StoreRegistry.for_repo(root)
        store_chk = reg_chk.get_provider(cns_storage.DEFAULT_MOUNT)
        backend_chk = store_chk.capabilities().backend_id
        viewer_chk = cns_storage.ViewerContext.local_cli()
        fm_allowed_cache: dict[str, bool] = {}

        def _live_frontmatter_allows_shared(rel_path: str) -> bool:
            norm_rel = rel_path.replace("\\", "/").lstrip("/")
            if norm_rel in fm_allowed_cache:
                return fm_allowed_cache[norm_rel]
            allowed_flag = False
            try:
                ref = cns_storage.ObjRef(
                    backend=backend_chk,
                    mount=cns_storage.DEFAULT_MOUNT,
                    logical_key=norm_rel,
                )
                rd = store_chk.read(ref, viewer=viewer_chk, max_bytes=32768)
                if isinstance(rd, cns_storage.Readable) and rd.scope_id in (
                    cns_storage.SCOPE_PUBLIC,
                    cns_storage.SCOPE_REPO_PRIVATE,
                ):
                    txt = rd.as_text()
                    fm_dict: dict[str, Any] = {}
                    if txt.startswith("---"):
                        parts = txt.split("---", 2)
                        if len(parts) >= 3:
                            parsed_fm = cns_config.yaml_safe_load(parts[1])
                            if isinstance(parsed_fm, dict):
                                fm_dict = parsed_fm
                    fm_vis = str(fm_dict.get("visibility") or "").strip().lower()
                    fm_scope = str(fm_dict.get("scope_id") or "").strip().lower()
                    fm_lp_flag = bool(fm_dict.get("local_private", False))
                    raw_tags = fm_dict.get("tags") or []
                    tags_norm = (
                        {str(t).strip().lower() for t in raw_tags if str(t).strip()}
                        if isinstance(raw_tags, (list, tuple, set))
                        else {str(raw_tags).strip().lower()}
                    )
                    fm_dept = str(fm_dict.get("department") or "").strip().lower()
                    priv_depts = {
                        str(d).strip().lower()
                        for d in (policy.get("scoped_private_departments") or ())
                        if str(d).strip()
                    }
                    forbidden_tags = {
                        "local_private",
                        "local-private",
                        "founder_private",
                        "founder-private",
                        "personal_private",
                        "phi",
                        "hr",
                    }
                    if (
                        (not fm_lp_flag)
                        and fm_vis in ("", "public", "repo_private", "tracked")
                        and fm_scope in ("", "public", "repo_private")
                        and not (tags_norm & forbidden_tags)
                        and (not fm_dept or fm_dept not in priv_depts)
                    ):
                        allowed_flag = True
            except Exception:  # noqa: BLE001 — fail closed on unreadable/missing/invalid artifact
                allowed_flag = False
            fm_allowed_cache[norm_rel] = allowed_flag
            return allowed_flag

        for src_s, dst_s, rel_s, self_h, self_o, last_ep, src_info, dst_info in candidate_shared_rows:
            if not (
                _live_frontmatter_allows_shared(src_info["rel_path"])
                and _live_frontmatter_allows_shared(dst_info["rel_path"])
            ):
                skipped_local_private += 1
                continue
            shared_rows_out.append(
                {
                    "device": device_id,
                    "dst": dst_s,
                    "hits": round(self_h, 6),
                    "last_epoch": round(last_ep, 3),
                    "organic_hits": round(self_o, 6),
                    "rel": rel_s,
                    "scope": "repo_private",
                    "src": src_s,
                }
            )

    written_files: list[str] = []
    if not import_only and (pub_rows_out or (allow_shared and shared_rows_out)):
        reg = cns_storage.StoreRegistry.for_repo(root)
        store = reg.get_provider(cns_storage.DEFAULT_MOUNT)
        backend_id = store.capabilities().backend_id
        if pub_rows_out:
            pub_rel = f"{HEBBIAN_CRDT_DIR_NAME}/public/{device_id}.jsonl"
            pub_ref = cns_storage.ObjRef(
                backend=backend_id,
                mount=cns_storage.DEFAULT_MOUNT,
                logical_key=pub_rel,
            )
            payload = "".join(json.dumps(item, sort_keys=True, separators=(",", ":")) + "\n" for item in pub_rows_out)
            store.write_cas(
                pub_ref,
                payload,
                expected_version=cns_storage.UNCONDITIONAL,
                scope_id=cns_storage.SCOPE_PUBLIC,
                actor=device_id,
            )
            written_files.append(pub_rel)
        if allow_shared and shared_rows_out:
            shared_rel = f"{HEBBIAN_CRDT_DIR_NAME}/shared/{device_id}.jsonl"
            shared_ref = cns_storage.ObjRef(
                backend=backend_id,
                mount=cns_storage.DEFAULT_MOUNT,
                logical_key=shared_rel,
            )
            payload = "".join(json.dumps(item, sort_keys=True, separators=(",", ":")) + "\n" for item in shared_rows_out)
            store.write_cas(
                shared_ref,
                payload,
                expected_version=cns_storage.UNCONDITIONAL,
                scope_id=cns_storage.SCOPE_REPO_PRIVATE,
                actor=device_id,
            )
            written_files.append(shared_rel)

    return {
        "ok": True,
        "device_id": device_id,
        "allow_shared_partition": allow_shared,
        "public_merged": merged_stats["public_merged"],
        "shared_merged": merged_stats["shared_merged"],
        "public_exported": len(pub_rows_out),
        "shared_exported": len(shared_rows_out),
        "skipped_local_private": skipped_local_private,
        "written_files": written_files,
    }


def _normalize_spec_ref_token(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    for sep in (" §", "#", " "):
        if sep in text:
            text = text.split(sep, 1)[0].strip()
    text = text.replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.strip()


def confirm_hebbian_followup(
    repo_root: Path | str,
    *,
    doc_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    epic_id: str | None = None,
    card_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    decision_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    spec_paths: list[str] | tuple[str, ...] | set[str] | None = None,
    signal_kind: str = "followup_open",
    exclude_private: bool | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    scopes: Sequence[str] | str | None = None,
    caller_is_private: bool = False,
    caller_scope: str | None = None,
    is_static_export: bool = False,
    reinforce: bool = True,
    ttl_seconds: float = DEFAULT_HEBBIAN_FOLLOWUP_TTL_SECONDS,
    now_epoch: float | None = None,
    shard_provider: Any = None,
    lattice: cns_storage.ScopeLattice | None = None,
    bm25_candidate_scopes: Sequence[str] = (),
    superseded_redirect_scopes: Sequence[str] = (),
    touched_anchor_scopes: Sequence[str] = (),
    involved_doc_scopes: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Confirm pending recall neighbor-bridge exposures on real follow-up use (`followup_open` or `verified_citation`).

    Fail-safe and fast: returns immediately if no recall SQLite index exists, if static/disabled,
    or if the DB is read-only. Strictly enforces ``ViewerContext`` / ``PRIV-06`` partitioning
    (including ``caller_is_private`` / ``caller_scope`` non-interference and live on-disk
    retroactive privacy checks) and single-use consumption of confirmed exposures so repeated
    opens of the same card cannot inflate Hebbian hits. When ``shard_provider`` is supplied,
    delegates to per-scope shard confirmation with lower-shard immutability and
    ``deny_cross_scope_incomparable`` on incomparable scopes (``D-20261218-06``).
    """
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_static = eff_viewer.is_static_export
    eff_exclude_private = eff_static or eff_viewer.visible.issubset({cns_storage.SCOPE_PUBLIC})
    eff_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
    eff_caller_scope = (
        cns_storage.normalize_scope_id(caller_scope)
        if caller_scope is not None and str(caller_scope).strip()
        else (cns_storage.SCOPE_LOCAL_PRIVATE if caller_is_private else None)
    )
    if caller_is_private and eff_caller_scope == cns_storage.SCOPE_PUBLIC:
        eff_caller_scope = cns_storage.SCOPE_LOCAL_PRIVATE
    eff_signal = str(signal_kind or "").strip().lower()
    empty_res: dict[str, Any] = {
        "ok": True,
        "signal_kind": eff_signal,
        "confirmed_targets": [],
        "hebbian_edges_reinforced": 0,
    }
    if (
        eff_static
        or not eff_viewer.visible
        or not reinforce
        or eff_signal not in ("followup_open", "verified_citation")
        or (caller_is_private and eff_exclude_private)
        or (eff_caller_scope is not None and not eff_viewer.can_see(eff_caller_scope))
    ):
        return empty_res
    exclude_private = eff_exclude_private
    is_static_export = eff_static

    eff_now = time.time() if now_epoch is None else float(now_epoch)
    eff_ttl = max(0.0, float(ttl_seconds))

    # Upfront 7-input LUB comparability check (D-20261218-06)
    ctx_scopes: list[str] = []
    if eff_caller_scope is not None:
        ctx_scopes.append(eff_caller_scope)
    for seq_sc in (bm25_candidate_scopes, superseded_redirect_scopes, touched_anchor_scopes):
        for raw_sc in seq_sc:
            if raw_sc is not None and str(raw_sc).strip():
                ctx_scopes.append(cns_storage.validate_scope_id(raw_sc))
    if ctx_scopes and eff_lattice.least_upper_bound(*tuple(dict.fromkeys(ctx_scopes))) is None:
        return {
            "ok": False,
            "decision": "deny_cross_scope_incomparable",
            "target_scope": None,
            "signal_kind": eff_signal,
            "confirmed_targets": [],
            "hebbian_edges_reinforced": 0,
            "tombstones_recorded": 0,
            "lower_shards_mutated": 0,
        }

    # Load live sidecar & mount scope guards strictly OUTSIDE recall_index_lock (zero nested locks).
    live_sidecar_map_cf: dict[str, Any] = {}
    repo_scope_floor_cf = ""
    if shard_provider is None:
        try:
            root = _resolve_repo_root(repo_root)
            db_path_chk = recall_index_path(root)
            if not db_path_chk.is_file() or not _is_recall_storage_writable(root):
                return empty_res
        except (OSError, RecallError, ValueError):
            return empty_res
        live_sidecar_map_cf, live_sok_cf, live_reg_cf, live_mounts_ok_cf, _ = (
            _load_live_card_index_scope_guards(root)
        )
        if not live_sok_cf or not live_mounts_ok_cf:
            return empty_res
        allow_disk_c, mode_c, eff_reg_cf = _resolve_repo_shard_disk_policy(
            root, registry=live_reg_cf
        )
        if eff_reg_cf is None:
            return empty_res
        repo_scope_floor_cf = _effective_default_repo_scope_floor(eff_reg_cf)
        has_non_default_mounts_cf = bool(
            [m for m in eff_reg_cf.list_mounts() if m != cns_storage.DEFAULT_MOUNT]
        )
        auto_confirm_provider: Any = None
        auto_doc_scopes: dict[str, str] = {}
        monolithic_no_live_exposures = False
        with recall_index_lock(root):
            p_conn = _open_recall_db(root, create=False, init_schema=False)
            if p_conn is None:
                monolithic_no_live_exposures = True
            else:
                try:
                    db_doc_scopes = _collect_distinct_table_scopes(p_conn, "docs")
                    if (
                        has_non_default_mounts_cf
                        or bool(repo_scope_floor_cf)
                        or _scopes_require_shard_isolation(db_doc_scopes, eff_viewer)
                    ):
                        auto_confirm_provider = open_recall_shard_provider(
                            root,
                            allow_plaintext_disk_index=allow_disk_c,
                            default_mode=mode_c,
                            unlocked_scopes=sorted(eff_viewer.visible),
                        )
                        _sync_visible_doc_scopes_to_shard_provider(
                            p_conn,
                            auto_confirm_provider,
                            sorted(eff_viewer.visible),
                            lattice=eff_lattice,
                            sidecar_map=live_sidecar_map_cf,
                            sidecar_ok=live_sok_cf,
                            scope_floor=repo_scope_floor_cf,
                            repo_root=root,
                            mount_registry=eff_reg_cf,
                        )
                        if eff_viewer.visible and _docs_has_scope_column(p_conn):
                            sc_sql_c, sc_params_c = _scope_in_sql("scope_id", eff_viewer.visible)
                            for drow in p_conn.execute(
                                f"SELECT doc_id, scope_id FROM docs WHERE {sc_sql_c}",
                                sc_params_c,
                            ).fetchall():
                                auto_doc_scopes[str(drow[0])] = str(drow[1])
                    else:
                        # Fast empty-exposure pre-check on monolithic path before calling
                        # _build_live_privacy_checker(root) strictly outside the lock.
                        p_existing_tables = _get_existing_tables(p_conn)
                        if caller_is_private:
                            p_exp_tables: tuple[str, ...] = ("recall_recent_exposures_private",)
                        elif exclude_private:
                            p_exp_tables = ("recall_recent_exposures_public",)
                        else:
                            p_exp_tables = (
                                "recall_recent_exposures_public",
                                "recall_recent_exposures_private",
                            )
                        p_present = [t for t in p_exp_tables if t in p_existing_tables]
                        if not p_present:
                            monolithic_no_live_exposures = True
                        else:
                            min_exp_epoch = (eff_now - eff_ttl) if eff_ttl > 0.0 else eff_now
                            max_exp_epoch = eff_now + 5.0
                            has_live = False
                            for p_tbl in p_present:
                                if (
                                    p_conn.execute(
                                        f"SELECT 1 FROM {p_tbl} WHERE exposed_epoch >= ? AND exposed_epoch <= ? LIMIT 1",
                                        (min_exp_epoch, max_exp_epoch),
                                    ).fetchone()
                                    is not None
                                ):
                                    has_live = True
                                    break
                            if not has_live:
                                monolithic_no_live_exposures = True
                except sqlite3.Error:
                    # Fall through to full monolithic confirmation handler on SQLite errors.
                    monolithic_no_live_exposures = False
                finally:
                    p_conn.close()
        if auto_confirm_provider is None and monolithic_no_live_exposures:
            return empty_res
        if auto_confirm_provider is not None:
            try:
                merged_inv = dict(auto_doc_scopes)
                if involved_doc_scopes:
                    merged_inv.update({str(k): str(v) for k, v in involved_doc_scopes.items()})
                direct_t: list[str] = [str(d).strip() for d in (doc_ids or ()) if str(d).strip()]
                ep_tag = str(epic_id or "").strip()
                for raw_cid in card_ids or ():
                    s = str(raw_cid or "").strip()
                    if not s:
                        continue
                    if ":" in s:
                        direct_t.append(s)
                    elif "/" in s:
                        direct_t.append(f"card:{s}")
                    elif ep_tag:
                        direct_t.append(f"card:{ep_tag}/{s}")
                    else:
                        direct_t.append(s)
                for raw_dec in decision_ids or ():
                    s = str(raw_dec or "").strip()
                    if not s:
                        continue
                    if s.startswith("decision:"):
                        direct_t.append(s)
                    elif "/" in s:
                        direct_t.append(f"decision:{s}")
                    elif ep_tag:
                        direct_t.append(f"decision:{ep_tag}/{s}")
                    else:
                        direct_t.append(s)
                for raw_sp in spec_paths or ():
                    norm = _normalize_spec_ref_token(raw_sp)
                    if norm:
                        direct_t.append(norm if norm.startswith("spec:") else f"spec:{norm}")
                shards_mod = _load_recall_shards_module()
                return shards_mod.confirm_sharded_hebbian_followup(
                    auto_confirm_provider,
                    eff_viewer,
                    target_doc_ids=direct_t,
                    signal_kind=eff_signal,
                    caller_scope=eff_caller_scope,
                    involved_doc_scopes=merged_inv or None,
                    bm25_candidate_scopes=bm25_candidate_scopes,
                    superseded_redirect_scopes=superseded_redirect_scopes,
                    touched_anchor_scopes=touched_anchor_scopes,
                    ttl_seconds=eff_ttl,
                    now_epoch=eff_now,
                    lattice=eff_lattice,
                )
            finally:
                auto_confirm_provider.close_all()

    # Sharded confirmation fast path (lower-shard immutability + consumed_exposures tombstones)
    if shard_provider is not None:
        direct_targets: list[str] = [str(d).strip() for d in (doc_ids or ()) if str(d).strip()]
        ep_tag = str(epic_id or "").strip()
        for raw_cid in card_ids or ():
            s = str(raw_cid or "").strip()
            if not s:
                continue
            if ":" in s:
                direct_targets.append(s)
            elif "/" in s:
                direct_targets.append(f"card:{s}")
            elif ep_tag:
                direct_targets.append(f"card:{ep_tag}/{s}")
            else:
                direct_targets.append(s)
        for raw_dec in decision_ids or ():
            s = str(raw_dec or "").strip()
            if not s:
                continue
            if s.startswith("decision:"):
                direct_targets.append(s)
            elif "/" in s:
                direct_targets.append(f"decision:{s}")
            elif ep_tag:
                direct_targets.append(f"decision:{ep_tag}/{s}")
            else:
                direct_targets.append(s)
        for raw_sp in spec_paths or ():
            norm = _normalize_spec_ref_token(raw_sp)
            if norm:
                direct_targets.append(norm if norm.startswith("spec:") else f"spec:{norm}")
        shards_mod = _load_recall_shards_module()
        return shards_mod.confirm_sharded_hebbian_followup(
            shard_provider,
            eff_viewer,
            target_doc_ids=direct_targets,
            signal_kind=eff_signal,
            caller_scope=eff_caller_scope,
            involved_doc_scopes=involved_doc_scopes,
            bm25_candidate_scopes=bm25_candidate_scopes,
            superseded_redirect_scopes=superseded_redirect_scopes,
            touched_anchor_scopes=touched_anchor_scopes,
            ttl_seconds=eff_ttl,
            now_epoch=eff_now,
            lattice=eff_lattice,
        )

    try:
        root = _resolve_repo_root(repo_root)
        db_path = recall_index_path(root)
        if not db_path.is_file():
            return empty_res
    except (OSError, RecallError, ValueError):
        return empty_res

    ep_clean = str(epic_id or "").strip()
    ep_aliases: set[str] = set()
    if ep_clean:
        ep_aliases.add(ep_clean)
        try:
            disp_ep = str(cns_config.epic_display_name(Path(ep_clean)) or "").strip()
            if disp_ep:
                ep_aliases.add(disp_ep)
        except Exception:  # noqa: BLE001
            pass

    candidate_doc_ids: set[str] = set()
    bare_card_ids: set[str] = set()
    bare_decision_ids: set[str] = set()
    norm_specs: set[str] = set()

    for raw_did in doc_ids or ():
        s = str(raw_did or "").strip()
        if s:
            candidate_doc_ids.add(s)

    for raw_cid in card_ids or ():
        s = str(raw_cid or "").strip()
        if not s:
            continue
        if ":" in s and s.split(":", 1)[0] in ("card", "ledger", "decision", "spec"):
            candidate_doc_ids.add(s)
        elif "/" in s:
            candidate_doc_ids.add(f"card:{s}")
            candidate_doc_ids.add(f"ledger:{s}")
            p_ep, p_cid = s.split("/", 1)
            try:
                disp_p = str(cns_config.epic_display_name(Path(p_ep)) or "").strip()
                if disp_p and disp_p != p_ep:
                    candidate_doc_ids.add(f"card:{disp_p}/{p_cid}")
                    candidate_doc_ids.add(f"ledger:{disp_p}/{p_cid}")
            except Exception:  # noqa: BLE001
                pass
        else:
            for ep_a in ep_aliases:
                candidate_doc_ids.add(f"card:{ep_a}/{s}")
                candidate_doc_ids.add(f"ledger:{ep_a}/{s}")
            bare_card_ids.add(s)

    for raw_dec in decision_ids or ():
        s = str(raw_dec or "").strip()
        if not s:
            continue
        if s.startswith("decision:"):
            candidate_doc_ids.add(s)
        elif "/" in s:
            candidate_doc_ids.add(f"decision:{s}")
        else:
            for ep_a in ep_aliases:
                candidate_doc_ids.add(f"decision:{ep_a}/{s}")
            bare_decision_ids.add(s)

    for raw_sp in spec_paths or ():
        norm = _normalize_spec_ref_token(raw_sp)
        if not norm:
            continue
        if norm.startswith("spec:"):
            candidate_doc_ids.add(norm)
            norm = norm[5:]
        else:
            candidate_doc_ids.add(f"spec:{norm}")
        if norm:
            norm_specs.add(norm)

    if not (candidate_doc_ids or bare_card_ids or bare_decision_ids or norm_specs):
        return empty_res

    try:
        # Build live on-disk privacy checker strictly OUTSIDE recall_index_lock (zero nested locks).
        is_doc_live_private = _build_live_privacy_checker(root)
        with recall_index_lock(root):
            conn = _open_recall_db(root, create=False, init_schema=False)
            if conn is None:
                return empty_res
            try:
                existing_tables = _get_existing_tables(conn)
                if caller_is_private:
                    # PRIV-06 non-interference: private callers NEVER read or consume public exposures.
                    exp_tables: tuple[str, ...] = ("recall_recent_exposures_private",)
                elif exclude_private:
                    exp_tables = ("recall_recent_exposures_public",)
                else:
                    exp_tables = ("recall_recent_exposures_public", "recall_recent_exposures_private")
                present_exp_tables = [t for t in exp_tables if t in existing_tables]
                if not present_exp_tables:
                    return empty_res

                # Resolve bare IDs / specs against docs table (strictly honoring ViewerContext scope_id)
                if "docs" in existing_tables:
                    has_scope_col = _docs_has_scope_column(conn)
                    if has_scope_col:
                        sc_clause, sc_params = _scope_in_sql("scope_id", eff_viewer.visible)
                        priv_clause = f" AND {sc_clause}"
                    else:
                        sc_params = []
                        priv_clause = " AND is_private = 0" if exclude_private else ""
                    if bare_card_ids and not ep_clean:
                        placeholders = ",".join("?" for _ in bare_card_ids)
                        for row in conn.execute(
                            f"SELECT doc_id FROM docs WHERE kind IN ('card', 'ledger') AND card_id IN ({placeholders}){priv_clause}",
                            tuple(sorted(bare_card_ids)) + tuple(sc_params),
                        ).fetchall():
                            candidate_doc_ids.add(str(row["doc_id"]))
                    if bare_decision_ids:
                        placeholders = ",".join("?" for _ in bare_decision_ids)
                        for row in conn.execute(
                            f"SELECT doc_id FROM docs WHERE kind = 'decision' AND card_id IN ({placeholders}){priv_clause}",
                            tuple(sorted(bare_decision_ids)) + tuple(sc_params),
                        ).fetchall():
                            candidate_doc_ids.add(str(row["doc_id"]))
                    if norm_specs:
                        placeholders = ",".join("?" for _ in norm_specs)
                        sorted_specs = tuple(sorted(norm_specs))
                        for row in conn.execute(
                            f"SELECT doc_id FROM docs WHERE (rel_path IN ({placeholders}) OR (kind = 'spec' AND card_id IN ({placeholders}))){priv_clause}",
                            sorted_specs + sorted_specs + tuple(sc_params),
                        ).fetchall():
                            candidate_doc_ids.add(str(row["doc_id"]))

                if not candidate_doc_ids:
                    return empty_res

                sorted_targets = tuple(sorted(candidate_doc_ids))
                placeholders = ",".join("?" for _ in sorted_targets)

                matched_rows: list[tuple[str, str, str, str, str, float]] = []
                for tbl in present_exp_tables:
                    for erow in conn.execute(
                        f"SELECT target_doc_id, src_id, dst_id, rel, exposed_epoch FROM {tbl} "
                        f"WHERE target_doc_id IN ({placeholders})",
                        sorted_targets,
                    ).fetchall():
                        matched_rows.append(
                            (
                                tbl,
                                str(erow["target_doc_id"]),
                                str(erow["src_id"]),
                                str(erow["dst_id"]),
                                str(erow["rel"]),
                                float(erow["exposed_epoch"]),
                            )
                        )

                if not matched_rows:
                    return empty_res

                # Check live on-disk privacy & scope visibility (catches retroactive flips without reindex)
                live_priv_map: dict[str, bool] = {}
                live_scope_map: dict[str, str] = {}
                if "docs" in existing_tables:
                    has_scope_col = _docs_has_scope_column(conn)
                    involved_dids = sorted(
                        {did for _t, tdid, s, d, _r, _e in matched_rows for did in (tdid, s, d) if did}
                    )
                    if involved_dids:
                        p2 = ",".join("?" for _ in involved_dids)
                        meta_lookup: dict[str, dict[str, Any]] = {}
                        if "doc_meta" in existing_tables:
                            for mrow in conn.execute(
                                f"SELECT doc_id, meta_json FROM doc_meta WHERE doc_id IN ({p2})",
                                tuple(involved_dids),
                            ).fetchall():
                                try:
                                    parsed_m = json.loads(str(mrow["meta_json"] or "{}"))
                                    if isinstance(parsed_m, dict):
                                        meta_lookup[str(mrow["doc_id"])] = parsed_m
                                except ValueError:
                                    pass
                        sel_cols = (
                            "doc_id, epic_id, visibility, is_private, rel_path, mtime_ns, scope_id"
                            if has_scope_col
                            else "doc_id, epic_id, visibility, is_private, rel_path, mtime_ns"
                        )
                        for drow in conn.execute(
                            f"SELECT {sel_cols} FROM docs WHERE doc_id IN ({p2})",
                            tuple(involved_dids),
                        ).fetchall():
                            did_s = str(drow["doc_id"])
                            md_s = meta_lookup.get(did_s) or {}
                            lpriv = bool(
                                is_doc_live_private(drow, md_s, force_disk_check=True)
                            )
                            lscope_raw = _clamp_scope_with_floor_or_none(
                                _doc_row_scope_id(drow, md_s),
                                repo_scope_floor_cf,
                                eff_lattice,
                            )
                            if lscope_raw is None:
                                live_priv_map[did_s] = True
                                live_scope_map[did_s] = _SCOPE_CONFLICT
                                continue
                            lscope = lscope_raw
                            if live_sidecar_map_cf:
                                sc_ov_cf = _sidecar_scope_for_rel(
                                    str(drow["rel_path"] or ""), live_sidecar_map_cf
                                )
                                if sc_ov_cf == _SCOPE_CONFLICT:
                                    live_priv_map[did_s] = True
                                    live_scope_map[did_s] = _SCOPE_CONFLICT
                                    continue
                                if sc_ov_cf is not None:
                                    narrowed_cf = _clamp_scope_with_floor_or_none(
                                        lscope, sc_ov_cf, eff_lattice
                                    )
                                    if narrowed_cf is None:
                                        live_priv_map[did_s] = True
                                        live_scope_map[did_s] = _SCOPE_CONFLICT
                                        continue
                                    lscope = narrowed_cf
                            if lscope != cns_storage.SCOPE_PUBLIC:
                                lpriv = True
                            if lpriv and lscope == cns_storage.SCOPE_PUBLIC:
                                lscope = _derive_scope_id(
                                    visibility=md_s.get("visibility") or drow["visibility"],
                                    is_private=True,
                                )
                            live_priv_map[did_s] = lpriv
                            live_scope_map[did_s] = lscope

                confirmed_edges: dict[tuple[str, str, str], bool] = {}
                to_consume: list[tuple[str, str, str, str, str]] = []
                confirmed_targets: set[str] = set()
                for tbl, tdid, src, dst, rel, exp_epoch in matched_rows:
                    age = eff_now - exp_epoch
                    within_window = (0.0 <= age <= eff_ttl) if eff_ttl > 0.0 else (age == 0.0)
                    # Allow tiny clock skew (-5s) while rejecting stale/expired rows
                    if not within_window and -5.0 <= age < 0.0:
                        within_window = True
                    if not within_window:
                        continue
                    # Strict ViewerContext check: never confirm exposures touching invisible scopes
                    if any(
                        did in live_scope_map and not eff_viewer.can_see(live_scope_map[did])
                        for did in (tdid, src, dst)
                    ):
                        continue
                    edge_priv = (
                        bool(caller_is_private)
                        or (eff_caller_scope is not None and eff_caller_scope != cns_storage.SCOPE_PUBLIC)
                        or tbl == "recall_recent_exposures_private"
                        or live_priv_map.get(tdid, False)
                        or live_priv_map.get(src, False)
                        or live_priv_map.get(dst, False)
                        or any(live_scope_map.get(did, cns_storage.SCOPE_PUBLIC) != cns_storage.SCOPE_PUBLIC for did in (tdid, src, dst))
                    )
                    sig_dec = evaluate_hebbian_signal_gate(
                        eff_signal,
                        False,
                        True,
                        edge_priv,
                        exclude_private,
                    )
                    if sig_dec not in ("reinforce_public", "reinforce_private"):
                        continue
                    ekey = (src, dst, rel)
                    confirmed_edges[ekey] = confirmed_edges.get(ekey, False) or edge_priv
                    to_consume.append((tbl, tdid, src, dst, rel))
                    confirmed_targets.add(tdid)

                if not confirmed_edges:
                    return empty_res

                # Verify 7-input LUB comparability on matched rows (legacy single-DB guard)
                legacy_lub_scopes: list[str] = list(ctx_scopes)
                for _tbl, tdid, src, dst, _rel in to_consume:
                    for d_id in (tdid, src, dst):
                        if d_id in live_scope_map:
                            legacy_lub_scopes.append(live_scope_map[d_id])
                        elif involved_doc_scopes and d_id in involved_doc_scopes:
                            legacy_lub_scopes.append(cns_storage.validate_scope_id(involved_doc_scopes[d_id]))
                if legacy_lub_scopes and eff_lattice.least_upper_bound(*tuple(dict.fromkeys(legacy_lub_scopes))) is None:
                    return {
                        "ok": False,
                        "decision": "deny_cross_scope_incomparable",
                        "target_scope": None,
                        "signal_kind": eff_signal,
                        "confirmed_targets": [],
                        "hebbian_edges_reinforced": 0,
                        "tombstones_recorded": 0,
                        "lower_shards_mutated": 0,
                    }

                db_writable = _is_sqlite_writable(conn)
                if db_writable and not {
                    "edge_reinforcement_public",
                    "edge_reinforcement_private",
                }.issubset(existing_tables):
                    db_writable = _ensure_hebbian_tables(conn)

                if not db_writable:
                    return empty_res

                try:
                    wrote_count = _upsert_hebbian_edges(
                        conn,
                        confirmed_edges,
                        signal_kind=eff_signal,
                        is_internal_anchor_only=False,
                        within_recall_window=True,
                        is_static_export=is_static_export,
                        reinforce_enabled=reinforce,
                        exclude_private=exclude_private,
                        db_writable=db_writable,
                        now_epoch=eff_now,
                    )
                    if wrote_count > 0:
                        for tbl, tdid, src, dst, rel in to_consume:
                            conn.execute(
                                f"DELETE FROM {tbl} WHERE target_doc_id = ? AND src_id = ? AND dst_id = ? AND rel = ?",
                                (tdid, src, dst, rel),
                            )
                        for tbl in present_exp_tables:
                            _prune_exposure_table(
                                conn,
                                tbl,
                                now_epoch=eff_now,
                                ttl_seconds=eff_ttl,
                            )
                        conn.commit()
                    return {
                        "ok": True,
                        "signal_kind": eff_signal,
                        "confirmed_targets": sorted(confirmed_targets) if wrote_count > 0 else [],
                        "confirmed_edges": (
                            [[s, d, r] for (s, d, r) in sorted(confirmed_edges.keys())]
                            if wrote_count > 0
                            else []
                        ),
                        "hebbian_edges_reinforced": wrote_count,
                    }
                except sqlite3.OperationalError as exc:
                    _LOGGER.warning("Hebbian follow-up confirmation skipped on read-only recall DB: %s", exc)
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
                    return empty_res
            finally:
                conn.close()
    except (OSError, sqlite3.Error, RecallError, ValueError) as exc:
        _LOGGER.debug("Hebbian follow-up confirmation skipped: %s", exc)
        return empty_res


def reinforce_verified_card_citations(
    repo_root: Path | str,
    *,
    epic_id: str,
    card_id: str,
    exclude_private: bool | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    scopes: Sequence[str] | str | None = None,
    caller_is_private: bool = False,
    caller_scope: str | None = None,
    is_static_export: bool = False,
    reinforce: bool = True,
    now_epoch: float | None = None,
    max_edges: int = MAX_DIRECT_CITATION_EDGES_PER_RELEASE,
    cooldown_seconds: float = DEFAULT_HEBBIAN_FOLLOWUP_TTL_SECONDS,
    skip_edges: Iterable[tuple[str, str, str]] = (),
    expected_has_citations: bool = False,
    refresh_if_missing_card: bool = True,
    shard_provider: Any = None,
    lattice: cns_storage.ScopeLattice | None = None,
) -> dict[str, Any]:
    """Directly reinforce a completed card's verified structural citation edges on ``cns release --status done``.

    Reinforces only explicit structural relations in ``VERIFIED_CITATION_RELATIONS``
    (``decisions``, ``spec``, ``depends_on``, ``promoted_from``, ``supports``,
    ``derives_from``, ``governs``, ``supersedes``) — never ``owns_paths`` code-overlap
    edges or tension edges — so Hebbian trails grow naturally during everyday engineering
    workflows even without a prior 15-minute ``cns recall`` exposure.

    Enforces:
      - Fail-closed ``ViewerContext`` / ``PRIV-06`` / live on-disk privacy checks and
        ``caller_is_private`` noninterference (private completions NEVER write to
        ``edge_reinforcement_public`` or lower shards).
      - Formal ``evaluate_hebbian_signal_gate("verified_citation", ...)`` and
        ``evaluate_hebbian_reinforcement_gate(...)`` checks plus 7-input LUB comparability.
      - Anti-echo-chamber bounds: hard ``max_edges`` cap per release, ``skip_edges``
        deduplication against same-release ``confirm_hebbian_followup``, and per-edge
        ``cooldown_seconds`` deduplication via ``last_traversed_epoch``.
      - Fast no-op when no recall SQLite index exists or the DB is read-only.
    """
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_static = eff_viewer.is_static_export
    eff_exclude_private = eff_static or eff_viewer.visible.issubset({cns_storage.SCOPE_PUBLIC})
    eff_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
    eff_caller_scope = (
        cns_storage.normalize_scope_id(caller_scope)
        if caller_scope is not None and str(caller_scope).strip()
        else (cns_storage.SCOPE_LOCAL_PRIVATE if caller_is_private else None)
    )
    if caller_is_private and eff_caller_scope == cns_storage.SCOPE_PUBLIC:
        eff_caller_scope = cns_storage.SCOPE_LOCAL_PRIVATE
    eff_cap = max(0, int(max_edges))
    eff_cooldown = max(0.0, float(cooldown_seconds))
    ep_clean = str(epic_id or "").strip()
    cid_clean = str(card_id or "").strip()
    empty_res: dict[str, Any] = {
        "ok": True,
        "signal_kind": "verified_citation",
        "source_doc_id": None,
        "reinforced_edges": [],
        "hebbian_edges_reinforced": 0,
    }
    if (
        eff_static
        or not eff_viewer.visible
        or not reinforce
        or eff_cap <= 0
        or not ep_clean
        or not cid_clean
        or (caller_is_private and eff_exclude_private)
        or (eff_caller_scope is not None and not eff_viewer.can_see(eff_caller_scope))
    ):
        return empty_res
    exclude_private = eff_exclude_private
    is_static_export = eff_static
    eff_now = time.time() if now_epoch is None else float(now_epoch)
    skip_set: set[tuple[str, str, str]] = {
        (str(s), str(d), str(r)) for s, d, r in (skip_edges or ())
    }

    ep_aliases: list[str] = [ep_clean]
    try:
        disp_ep = str(cns_config.epic_display_name(Path(ep_clean)) or "").strip()
        if disp_ep and disp_ep not in ep_aliases:
            ep_aliases.append(disp_ep)
    except Exception:  # noqa: BLE001
        pass

    candidate_src_ids: list[str] = []
    if ":" in cid_clean and cid_clean.split(":", 1)[0] in ("card", "ledger"):
        candidate_src_ids.append(cid_clean)
    else:
        for ep_a in ep_aliases:
            for prefix in ("card", "ledger"):
                did = f"{prefix}:{ep_a}/{cid_clean}"
                if did not in candidate_src_ids:
                    candidate_src_ids.append(did)

    if shard_provider is not None:
        shards_mod = _load_recall_shards_module()
        return shards_mod.reinforce_sharded_verified_citations(
            shard_provider,
            eff_viewer,
            source_doc_ids=candidate_src_ids,
            allowed_relations=VERIFIED_CITATION_RELATIONS,
            caller_scope=eff_caller_scope,
            skip_edges=skip_set,
            max_edges=eff_cap,
            cooldown_seconds=eff_cooldown,
            now_epoch=eff_now,
            lattice=eff_lattice,
        )

    try:
        root = _resolve_repo_root(repo_root)
        db_path = recall_index_path(root)
        if not db_path.is_file():
            return empty_res
    except (OSError, RecallError, ValueError):
        return empty_res

    # Load live sidecar & mount scope guards strictly OUTSIDE recall_index_lock (zero nested locks).
    live_sidecar_map, live_sidecar_ok, live_reg, live_mounts_ok, _ = (
        _load_live_card_index_scope_guards(root)
    )
    if not live_sidecar_ok or not live_mounts_ok:
        return empty_res

    allow_disk_c, mode_c, eff_reg = _resolve_repo_shard_disk_policy(root, registry=live_reg)
    if eff_reg is None:
        return empty_res

    repo_scope_floor = _effective_default_repo_scope_floor(eff_reg)
    has_non_default_mounts = bool(
        [m for m in eff_reg.list_mounts() if m != cns_storage.DEFAULT_MOUNT]
    )

    # Incremental refresh for newly added cards (covers BOTH auto-sharded and monolithic paths)
    # strictly when the existing recall DB is writable and the card (or its citation edges) is missing.
    if refresh_if_missing_card:
        needs_pre_refresh = False
        try:
            with recall_index_lock(root):
                chk_conn = _open_recall_db(root, create=False, init_schema=False)
                if chk_conn is not None:
                    try:
                        chk_tables = _get_existing_tables(chk_conn)
                        if (
                            "docs" in chk_tables
                            and "edges" in chk_tables
                            and _is_sqlite_writable(chk_conn)
                        ):
                            src_ph_pre = ",".join("?" for _ in candidate_src_ids)
                            found_pre = [
                                str(r["doc_id"])
                                for r in chk_conn.execute(
                                    f"SELECT doc_id FROM docs WHERE doc_id IN ({src_ph_pre})",
                                    tuple(candidate_src_ids),
                                ).fetchall()
                            ]
                            if not found_pre:
                                needs_pre_refresh = True
                            elif expected_has_citations:
                                rel_ph_pre = ",".join("?" for _ in VERIFIED_CITATION_RELATIONS)
                                msrc_ph_pre = ",".join("?" for _ in found_pre)
                                ecnt = int(
                                    chk_conn.execute(
                                        f"SELECT COUNT(*) FROM edges "
                                        f"WHERE src_id IN ({msrc_ph_pre}) AND rel IN ({rel_ph_pre})",
                                        tuple(found_pre) + tuple(VERIFIED_CITATION_RELATIONS),
                                    ).fetchone()[0]
                                )
                                if ecnt == 0:
                                    needs_pre_refresh = True
                    finally:
                        chk_conn.close()
            if needs_pre_refresh:
                build_or_refresh_recall_index(root, force=False, backfill_hebbian=False)
        except (OSError, sqlite3.Error, RecallError, ValueError) as exc:
            _LOGGER.debug("Pre-reinforcement incremental recall refresh skipped: %s", exc)

    # Auto-route through per-scope isolated shards when non-binary scopes, repo scope floor,
    # or non-default mounts are active (never fail open into monolithic pooled tables).
    auto_provider: Any = None
    auto_doc_scopes: dict[str, str] = {}
    try:
        with recall_index_lock(root):
            p_conn = _open_recall_db(root, create=False, init_schema=False)
            if p_conn is not None:
                try:
                    db_doc_scopes = _collect_distinct_table_scopes(p_conn, "docs")
                    if (
                        has_non_default_mounts
                        or bool(repo_scope_floor)
                        or _scopes_require_shard_isolation(db_doc_scopes, eff_viewer)
                    ):
                        auto_provider = open_recall_shard_provider(
                            root,
                            allow_plaintext_disk_index=allow_disk_c,
                            default_mode=mode_c,
                            unlocked_scopes=sorted(eff_viewer.visible),
                        )
                        _sync_visible_doc_scopes_to_shard_provider(
                            p_conn,
                            auto_provider,
                            sorted(eff_viewer.visible),
                            lattice=eff_lattice,
                            sidecar_map=live_sidecar_map,
                            sidecar_ok=live_sidecar_ok,
                            scope_floor=repo_scope_floor,
                            repo_root=root,
                            mount_registry=eff_reg,
                        )
                        if eff_viewer.visible and _docs_has_scope_column(p_conn):
                            sc_sql_c, sc_params_c = _scope_in_sql("scope_id", eff_viewer.visible)
                            for drow in p_conn.execute(
                                f"SELECT doc_id, scope_id FROM docs WHERE {sc_sql_c}",
                                sc_params_c,
                            ).fetchall():
                                auto_doc_scopes[str(drow[0])] = str(drow[1])
                finally:
                    p_conn.close()
        if auto_provider is not None:
            try:
                shards_mod = _load_recall_shards_module()
                return shards_mod.reinforce_sharded_verified_citations(
                    auto_provider,
                    eff_viewer,
                    source_doc_ids=candidate_src_ids,
                    allowed_relations=VERIFIED_CITATION_RELATIONS,
                    caller_scope=eff_caller_scope,
                    involved_doc_scopes=auto_doc_scopes or None,
                    skip_edges=skip_set,
                    max_edges=eff_cap,
                    cooldown_seconds=eff_cooldown,
                    now_epoch=eff_now,
                    lattice=eff_lattice,
                )
            finally:
                auto_provider.close_all()
    except (OSError, sqlite3.Error, RecallError, ValueError) as exc:
        _LOGGER.debug("Sharded verified-citation reinforcement check skipped: %s", exc)
        return empty_res

    try:
        # Build live on-disk privacy checker strictly OUTSIDE recall_index_lock (zero nested locks).
        is_doc_live_private = _build_live_privacy_checker(root)
        with recall_index_lock(root):
            conn = _open_recall_db(root, create=False, init_schema=False)
            if conn is None:
                return empty_res
            try:
                existing_tables = _get_existing_tables(conn)
                if "docs" not in existing_tables or "edges" not in existing_tables:
                    return empty_res

                db_writable = _is_sqlite_writable(conn)
                if not db_writable:
                    return empty_res

                src_ph = ",".join("?" for _ in candidate_src_ids)
                found_src_rows = conn.execute(
                    f"SELECT doc_id FROM docs WHERE doc_id IN ({src_ph})",
                    tuple(candidate_src_ids),
                ).fetchall()
                matched_src_ids = [str(r["doc_id"]) for r in found_src_rows]
                if not matched_src_ids:
                    return empty_res

                rel_ph = ",".join("?" for _ in VERIFIED_CITATION_RELATIONS)
                msrc_ph = ",".join("?" for _ in matched_src_ids)
                edge_rows = conn.execute(
                    f"SELECT src_id, dst_id, rel FROM edges "
                    f"WHERE src_id IN ({msrc_ph}) AND rel IN ({rel_ph}) "
                    f"ORDER BY src_id ASC, dst_id ASC, rel ASC",
                    tuple(matched_src_ids) + tuple(VERIFIED_CITATION_RELATIONS),
                ).fetchall()
                if not edge_rows:
                    return empty_res

                involved_dids = sorted(
                    {
                        did
                        for r in edge_rows
                        for did in (str(r["src_id"]), str(r["dst_id"]))
                        if did
                    }
                )
                if not involved_dids:
                    return empty_res

                p2 = ",".join("?" for _ in involved_dids)
                meta_lookup: dict[str, dict[str, Any]] = {}
                if "doc_meta" in existing_tables:
                    for mrow in conn.execute(
                        f"SELECT doc_id, meta_json FROM doc_meta WHERE doc_id IN ({p2})",
                        tuple(involved_dids),
                    ).fetchall():
                        try:
                            parsed_m = json.loads(str(mrow["meta_json"] or "{}"))
                            if isinstance(parsed_m, dict):
                                meta_lookup[str(mrow["doc_id"])] = parsed_m
                        except ValueError:
                            pass

                has_scope_col = _docs_has_scope_column(conn)
                sel_cols = (
                    "doc_id, epic_id, visibility, is_private, rel_path, mtime_ns, scope_id"
                    if has_scope_col
                    else "doc_id, epic_id, visibility, is_private, rel_path, mtime_ns"
                )
                live_priv_map: dict[str, bool] = {}
                live_scope_map: dict[str, str] = {}
                for drow in conn.execute(
                    f"SELECT {sel_cols} FROM docs WHERE doc_id IN ({p2})",
                    tuple(involved_dids),
                ).fetchall():
                    did_s = str(drow["doc_id"])
                    md_s = meta_lookup.get(did_s) or {}
                    lpriv = bool(is_doc_live_private(drow, md_s, force_disk_check=True))
                    lscope_raw = _clamp_scope_with_floor_or_none(
                        _doc_row_scope_id(drow, md_s),
                        repo_scope_floor,
                        eff_lattice,
                    )
                    if lscope_raw is None:
                        continue
                    lscope = lscope_raw
                    if live_sidecar_map:
                        sc_ov = _sidecar_scope_for_rel(
                            str(drow["rel_path"] or ""), live_sidecar_map
                        )
                        if sc_ov == _SCOPE_CONFLICT:
                            continue
                        if sc_ov is not None:
                            narrowed_sc = _clamp_scope_with_floor_or_none(
                                lscope, sc_ov, eff_lattice
                            )
                            if narrowed_sc is None:
                                continue
                            lscope = narrowed_sc
                    if lscope != cns_storage.SCOPE_PUBLIC:
                        lpriv = True
                    if lpriv and lscope == cns_storage.SCOPE_PUBLIC:
                        lscope = _derive_scope_id(
                            visibility=md_s.get("visibility") or drow["visibility"],
                            is_private=True,
                        )
                    live_priv_map[did_s] = lpriv
                    live_scope_map[did_s] = lscope

                if not {
                    "edge_reinforcement_public",
                    "edge_reinforcement_private",
                }.issubset(existing_tables):
                    if not _ensure_hebbian_tables(conn):
                        return empty_res

                # Collect ALL eligible edges and observed LUB scopes BEFORE applying eff_cap
                # (full parity with sharded comparability check).
                eligible_edges: list[tuple[tuple[str, str, str], bool]] = []
                lub_scopes: list[str] = [eff_caller_scope] if eff_caller_scope is not None else []
                for erow in edge_rows:
                    src = str(erow["src_id"])
                    dst = str(erow["dst_id"])
                    rel = str(erow["rel"])
                    if not src or not dst or src == dst or (src, dst, rel) in skip_set:
                        continue
                    if src not in live_scope_map or dst not in live_scope_map:
                        continue
                    src_sc = live_scope_map[src]
                    dst_sc = live_scope_map[dst]
                    if not (eff_viewer.can_see(src_sc) and eff_viewer.can_see(dst_sc)):
                        continue
                    edge_priv = (
                        bool(caller_is_private)
                        or (eff_caller_scope is not None and eff_caller_scope != cns_storage.SCOPE_PUBLIC)
                        or live_priv_map.get(src, False)
                        or live_priv_map.get(dst, False)
                        or src_sc != cns_storage.SCOPE_PUBLIC
                        or dst_sc != cns_storage.SCOPE_PUBLIC
                    )
                    sig_dec = evaluate_hebbian_signal_gate(
                        "verified_citation",
                        False,
                        True,
                        edge_priv,
                        exclude_private,
                    )
                    if sig_dec not in ("reinforce_public", "reinforce_private"):
                        continue
                    target_tbl = (
                        "edge_reinforcement_private"
                        if sig_dec == "reinforce_private"
                        else "edge_reinforcement_public"
                    )
                    if eff_cooldown > 0.0:
                        prev_r = conn.execute(
                            f"SELECT last_traversed_epoch FROM {target_tbl} "
                            "WHERE src_id = ? AND dst_id = ? AND rel = ?",
                            (src, dst, rel),
                        ).fetchone()
                        if prev_r is not None and abs(eff_now - float(prev_r["last_traversed_epoch"])) < eff_cooldown:
                            continue
                    lub_scopes.extend((src_sc, dst_sc))
                    eligible_edges.append(((src, dst, rel), edge_priv))

                if not eligible_edges:
                    return empty_res

                if lub_scopes and eff_lattice.least_upper_bound(*tuple(dict.fromkeys(lub_scopes))) is None:
                    return {
                        "ok": False,
                        "decision": "deny_cross_scope_incomparable",
                        "target_scope": None,
                        "signal_kind": "verified_citation",
                        "source_doc_id": matched_src_ids[0],
                        "reinforced_edges": [],
                        "hebbian_edges_reinforced": 0,
                    }

                candidate_edges: dict[tuple[str, str, str], bool] = {
                    ekey: epriv for ekey, epriv in eligible_edges[:eff_cap]
                }

                try:
                    wrote_count = _upsert_hebbian_edges(
                        conn,
                        candidate_edges,
                        signal_kind="verified_citation",
                        is_internal_anchor_only=False,
                        within_recall_window=True,
                        is_static_export=is_static_export,
                        reinforce_enabled=reinforce,
                        exclude_private=exclude_private,
                        db_writable=db_writable,
                        now_epoch=eff_now,
                    )
                    if wrote_count > 0:
                        conn.commit()
                    return {
                        "ok": True,
                        "signal_kind": "verified_citation",
                        "source_doc_id": matched_src_ids[0],
                        "reinforced_edges": (
                            [[s, d, r] for (s, d, r) in sorted(candidate_edges.keys())]
                            if wrote_count > 0
                            else []
                        ),
                        "hebbian_edges_reinforced": wrote_count,
                    }
                except sqlite3.OperationalError as exc:
                    _LOGGER.warning("Verified-citation reinforcement skipped on read-only recall DB: %s", exc)
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
                    return empty_res
            finally:
                conn.close()
    except (OSError, sqlite3.Error, RecallError, ValueError) as exc:
        _LOGGER.debug("Verified-citation reinforcement skipped: %s", exc)
        return empty_res


def backfill_verified_card_citations(
    repo_root: Path | str,
    *,
    epic: str | None = None,
    exclude_private: bool | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    scopes: Sequence[str] | str | None = None,
    is_static_export: bool = False,
    max_edges_per_card: int = MAX_DIRECT_CITATION_EDGES_PER_RELEASE,
    now_epoch: float | None = None,
    refresh: bool = True,
    shard_provider: Any = None,
    lattice: cns_storage.ScopeLattice | None = None,
) -> dict[str, Any]:
    """Idempotently seed historical Hebbian reinforcement for already-completed (``status: done``) cards.

    For every visible ``done`` card, seeds its explicit verified structural citations
    (``VERIFIED_CITATION_RELATIONS``) once at ``hits = 1.0`` using the card's actual
    ``updated_epoch`` completion timestamp (clamped ``<= now_epoch``) so older epics
    decay truthfully on the 90-day half-life while recent epics glow warmer. Existing
    live reinforcements are never overwritten or double-counted (``INSERT OR IGNORE``).
    """
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_static = eff_viewer.is_static_export
    eff_exclude_private = eff_static or eff_viewer.visible.issubset({cns_storage.SCOPE_PUBLIC})
    eff_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
    eff_now = time.time() if now_epoch is None else float(now_epoch)
    eff_cap = max(0, int(max_edges_per_card))
    empty_res: dict[str, Any] = {
        "ok": True,
        "done_cards_scanned": 0,
        "public_edges_seeded": 0,
        "private_edges_seeded": 0,
        "sharded_edges_seeded": 0,
        "edges_skipped_existing": 0,
        "total_edges_seeded": 0,
    }
    if eff_static or not eff_viewer.visible or eff_cap <= 0:
        return empty_res

    # Explicit sharded backfill when caller provides a shard_provider directly
    if shard_provider is not None:
        shards_mod = _load_recall_shards_module()
        visible_unlocked = shards_mod._visible_unlocked_shards(shard_provider, eff_viewer)
        if not visible_unlocked:
            return empty_res
        ep_filters: set[str] = set()
        if epic is not None and str(epic).strip():
            ep_filters.add(str(epic).strip())
            try:
                disp_e = str(cns_config.epic_display_name(Path(str(epic).strip())) or "").strip()
                if disp_e:
                    ep_filters.add(disp_e)
            except Exception:  # noqa: BLE001
                pass
        done_by_shard: list[tuple[str, str, float]] = []
        for sc in visible_unlocked:
            sconn = shard_provider.open_shard(sc)
            rows = sconn.execute(
                "SELECT doc_id, epic_id, updated_epoch FROM docs "
                "WHERE kind IN ('card', 'ledger') AND status = 'done' ORDER BY doc_id ASC"
            ).fetchall()
            for r in rows:
                if ep_filters and str(r["epic_id"] or "") not in ep_filters:
                    continue
                raw_up = float(r["updated_epoch"] or 0.0)
                c_ep = min(raw_up, eff_now) if raw_up > 0.0 else eff_now
                done_by_shard.append((sc, str(r["doc_id"]), c_ep))
        sharded_seeded = 0
        sharded_skipped = 0
        for sc, did, c_ep in done_by_shard:
            sres = shards_mod.reinforce_sharded_verified_citations(
                shard_provider,
                eff_viewer,
                source_doc_ids=[did],
                allowed_relations=VERIFIED_CITATION_RELATIONS,
                caller_scope=sc,
                max_edges=eff_cap,
                cooldown_seconds=1e12,
                now_epoch=c_ep,
                lattice=eff_lattice,
                cap_includes_existing=True,
                source="backfill",
                organic_delta=0.0,
                insert_only=True,
            )
            sharded_seeded += int(sres.get("hebbian_edges_reinforced") or 0)
            sharded_skipped += int(sres.get("edges_skipped_existing") or 0)
        return {
            "ok": True,
            "done_cards_scanned": len(done_by_shard),
            "public_edges_seeded": 0,
            "private_edges_seeded": 0,
            "sharded_edges_seeded": sharded_seeded,
            "edges_skipped_existing": sharded_skipped,
            "total_edges_seeded": sharded_seeded,
        }

    try:
        root = _resolve_repo_root(repo_root)
    except (OSError, RecallError, ValueError):
        return empty_res

    # Load live privacy & scope guards strictly OUTSIDE recall_index_lock (zero nested locks).
    live_sidecar_map, live_sidecar_ok, live_reg, live_mounts_ok, _ = (
        _load_live_card_index_scope_guards(root)
    )
    if not live_sidecar_ok or not live_mounts_ok:
        return empty_res
    allow_disk_c, mode_c, eff_reg = _resolve_repo_shard_disk_policy(root, registry=live_reg)
    if eff_reg is None:
        return empty_res
    repo_scope_floor = _effective_default_repo_scope_floor(eff_reg)
    has_non_default_mounts = bool(
        [m for m in eff_reg.list_mounts() if m != cns_storage.DEFAULT_MOUNT]
    )

    if refresh:
        try:
            build_or_refresh_recall_index(root, force=False, backfill_hebbian=False)
        except (OSError, sqlite3.Error, RecallError, ValueError) as exc:
            _LOGGER.debug("Skipping recall refresh prior to Hebbian backfill: %s", exc)

    db_path = recall_index_path(root)
    if not db_path.is_file():
        return empty_res

    is_doc_live_private = _build_live_privacy_checker(root)
    try:
        with recall_index_lock(root):
            conn = _open_recall_db(root, create=False, init_schema=False)
            if conn is None:
                return empty_res
            try:
                if not _is_sqlite_writable(conn):
                    return empty_res
                db_doc_scopes = (
                    _collect_distinct_table_scopes(conn, "docs")
                    if "docs" in _get_existing_tables(conn)
                    else set()
                )
                use_auto_shards = (
                    has_non_default_mounts
                    or bool(repo_scope_floor)
                    or _scopes_require_shard_isolation(db_doc_scopes, eff_viewer)
                )
                res_counts = {
                    "done_cards_scanned": 0,
                    "public_edges_seeded": 0,
                    "private_edges_seeded": 0,
                    "edges_skipped_existing": 0,
                    "total_edges_seeded": 0,
                }
                if not use_auto_shards:
                    res_counts = _seed_historical_verified_citations_in_conn(
                        conn,
                        is_doc_live_private=is_doc_live_private,
                        live_sidecar_map=live_sidecar_map,
                        repo_scope_floor=repo_scope_floor,
                        eff_lattice=eff_lattice,
                        eff_viewer=eff_viewer,
                        eff_exclude_private=eff_exclude_private,
                        epic=epic,
                        max_edges_per_card=eff_cap,
                        now_epoch=eff_now,
                    )
                    if (
                        not eff_exclude_private
                        and epic is None
                        and eff_viewer.can_see(cns_storage.SCOPE_PUBLIC)
                        and eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE)
                        and eff_cap >= MAX_DIRECT_CITATION_EDGES_PER_RELEASE
                        and res_counts.get("completed")
                    ):
                        conn.execute(
                            "INSERT OR REPLACE INTO recall_meta(key, value) VALUES (?, ?)",
                            ("hebbian_backfill_v", HEBBIAN_BACKFILL_MARKER),
                        )
                    conn.commit()
                sharded_seeded = 0
                sharded_skipped = 0
                sharded_cards = 0
                if use_auto_shards:
                    auto_provider = open_recall_shard_provider(
                        root,
                        allow_plaintext_disk_index=allow_disk_c,
                        default_mode=mode_c,
                        unlocked_scopes=sorted(eff_viewer.visible),
                    )
                    try:
                        _sync_visible_doc_scopes_to_shard_provider(
                            conn,
                            auto_provider,
                            sorted(eff_viewer.visible),
                            lattice=eff_lattice,
                            sidecar_map=live_sidecar_map,
                            sidecar_ok=live_sidecar_ok,
                            scope_floor=repo_scope_floor,
                            repo_root=root,
                            mount_registry=eff_reg,
                        )
                        shards_mod = _load_recall_shards_module()
                        vis_un = shards_mod._visible_unlocked_shards(auto_provider, eff_viewer)
                        ep_filters_s: set[str] = set()
                        if epic is not None and str(epic).strip():
                            ep_filters_s.add(str(epic).strip())
                            try:
                                de = str(cns_config.epic_display_name(Path(str(epic).strip())) or "").strip()
                                if de:
                                    ep_filters_s.add(de)
                            except Exception:  # noqa: BLE001
                                pass
                        for sc in vis_un:
                            sconn = auto_provider.open_shard(sc)
                            for r in sconn.execute(
                                "SELECT doc_id, epic_id, updated_epoch FROM docs "
                                "WHERE kind IN ('card', 'ledger') AND status = 'done' ORDER BY doc_id ASC"
                            ).fetchall():
                                if ep_filters_s and str(r["epic_id"] or "") not in ep_filters_s:
                                    continue
                                sharded_cards += 1
                                raw_up = float(r["updated_epoch"] or 0.0)
                                c_ep = min(raw_up, eff_now) if raw_up > 0.0 else eff_now
                                sres = shards_mod.reinforce_sharded_verified_citations(
                                    auto_provider,
                                    eff_viewer,
                                    source_doc_ids=[str(r["doc_id"])],
                                    allowed_relations=VERIFIED_CITATION_RELATIONS,
                                    caller_scope=sc,
                                    max_edges=eff_cap,
                                    cooldown_seconds=1e12,
                                    now_epoch=c_ep,
                                    lattice=eff_lattice,
                                    cap_includes_existing=True,
                                    source="backfill",
                                    organic_delta=0.0,
                                    insert_only=True,
                                )
                                sharded_seeded += int(sres.get("hebbian_edges_reinforced") or 0)
                                sharded_skipped += int(sres.get("edges_skipped_existing") or 0)
                    finally:
                        auto_provider.close_all()
                return {
                    "ok": True,
                    "done_cards_scanned": sharded_cards if use_auto_shards else res_counts["done_cards_scanned"],
                    "public_edges_seeded": res_counts["public_edges_seeded"],
                    "private_edges_seeded": res_counts["private_edges_seeded"],
                    "sharded_edges_seeded": sharded_seeded,
                    "edges_skipped_existing": sharded_skipped if use_auto_shards else res_counts["edges_skipped_existing"],
                    "total_edges_seeded": res_counts["total_edges_seeded"] + sharded_seeded,
                }
            except sqlite3.OperationalError as exc:
                _LOGGER.warning("Hebbian historical backfill skipped on read-only recall DB: %s", exc)
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                return empty_res
            finally:
                conn.close()
    except (OSError, sqlite3.Error, RecallError, ValueError) as exc:
        _LOGGER.debug("Hebbian historical backfill skipped: %s", exc)
        return empty_res


def format_recall_text(result: dict[str, Any]) -> str:
    """Format recall query results into 5 grouped status sections + 1-line bridge paths."""
    groups = result.get("groups") or {}
    bridges = result.get("bridges") or []
    lines: list[str] = []

    for gkey in _GROUP_KEYS:
        label = _GROUP_LABELS[gkey]
        items = list(groups.get(gkey) or [])
        lines.append(f"## {label}")
        if not items:
            lines.append("- (none)")
        else:
            for item in items:
                cid = cns_security.sanitize_untrusted_text(str(item.get("card_id") or item.get("doc_id") or ""))
                title = cns_security.sanitize_untrusted_text(str(item.get("title") or ""))
                status = cns_security.sanitize_untrusted_text(str(item.get("status") or ""))
                score = float(item.get("score") or 0.0)
                badges: list[str] = []
                if item.get("is_refuted"):
                    badges.append("refuted")
                if item.get("is_contested"):
                    badges.append("contested")
                if item.get("tombstoned_by_rollback"):
                    badges.append("rolled_back")
                badge_txt = f" [{' '.join(badges)}]" if badges else ""
                rev_status = str(item.get("review_status") or "").strip().lower()
                prov_tier = str(item.get("provenance_tier") or "").strip().lower()
                rev_badge = ""
                if prov_tier == "verified_by_receipt" and rev_status == "reviewed":
                    rev_badge = " [VERIFIED] [REVIEWED]"
                elif prov_tier == "verified_by_receipt":
                    rev_badge = " [VERIFIED]"
                elif rev_status == "reviewed":
                    rev_badge = " [REVIEWED]"
                elif rev_status == "draft":
                    rev_badge = " [DRAFT — unreviewed]"
                lines.append(f"- {cid} ({status}, {score:.3f}){rev_badge}{badge_txt}: {title}")
        lines.append("")

    lines.append("## Bridges")
    if not bridges:
        lines.append("- (none)")
    else:
        for b in bridges:
            ptext = cns_security.sanitize_untrusted_text(str(b.get("path_text") or ""))
            if ptext:
                lines.append(f"- {ptext}")

    meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
    src_id = str(meta.get("source_id") or "").strip()
    if src_id:
        lines.extend(["", f"Source ID: {cns_security.sanitize_untrusted_text(src_id)}"])

    return "\n".join(lines).rstrip()


def format_brief_recall_footer(
    repo_root: Path | str,
    *,
    epic_id: str,
    card_id: str,
    card_title: str,
    owns_paths: list[str],
    depends_on: list[str],
    exclude_private: bool | None = True,
    no_recall: bool = False,
    min_score: float = 0.05,
    graph_weight: float = DEFAULT_GRAPH_WEIGHT,
    viewer: cns_storage.ViewerContext | None = None,
) -> str:
    """Render a compact ``## Related Memory (Top 3 · via cns recall)`` footer for ``cns brief`` / ``cns claim --recall``.

    Enforces ``<= 3`` anchors, ``<= 1`` bridge line, ``<= 600`` chars, and ``<= 8`` lines,
    excluding self and direct ``depends_on`` cards, and fencing non-``local_self`` hits
    via ``sanitize_untrusted_text()`` + ``fence_untrusted(..., kind="recall_hit")``.
    """
    if no_recall:
        return ""

    query_parts = [str(card_title or "").strip(), *(cns_board.normalize_owned_paths(owns_paths) or [])]
    query_str = " ".join(p for p in query_parts if p).strip()
    if not query_str:
        return ""

    res = query_recall(
        repo_root,
        query_str,
        no_decay=False,
        semantic=False,
        limit=12,
        exclude_private=exclude_private,
        viewer=viewer,
        is_static_export=False,
        refresh=True,
        graph_weight=graph_weight,
    )

    root = _resolve_repo_root(repo_root)
    eff_cfg = cns_config.load_repo_config(repo_root=root)
    multi_user = cns_config.is_multi_user_mode(eff_cfg)
    team_cfg = cns_config.load_team_config(eff_cfg) if multi_user else None
    local_id = cns_config.resolve_local_identity(root, eff_cfg) if multi_user else {}
    local_handle = str(local_id.get("handle") or "").strip()

    excluded_cards = {str(card_id or "").strip()}
    for dep in depends_on or []:
        clean_dep = str(dep or "").strip()
        if clean_dep:
            excluded_cards.add(clean_dep)
            if "/" in clean_dep:
                excluded_cards.add(clean_dep.split("/", 1)[1].strip())

    def _is_excluded_doc(item: dict[str, Any]) -> bool:
        cid = str(item.get("card_id") or "").strip()
        ep = str(item.get("epic_id") or "").strip()
        if cid in excluded_cards:
            return True
        if ep == str(epic_id or "").strip() and cid == str(card_id or "").strip():
            return True
        return False

    qualifying: list[dict[str, Any]] = []
    for item in res.get("anchors") or []:
        if _is_excluded_doc(item):
            continue
        item_score = float(item.get("score") or 0.0)
        eff_min_score = (
            float(min_score) / float(DEFAULT_RRF_K + 1)
            if item.get("rrf_score") is not None
            else float(min_score)
        )
        if item_score < eff_min_score:
            continue
        qualifying.append(item)
        if len(qualifying) >= BRIEF_FOOTER_MAX_ANCHORS:
            break

    if not qualifying:
        return ""

    # Pick at most 1 bridge line excluding self and direct depends_on cards
    chosen_bridge = ""
    for br in res.get("bridges") or []:
        src_lbl = str(br.get("src_label") or "").strip()
        dst_lbl = str(br.get("dst_label") or "").strip()
        node_cids = {str(n).split("/")[-1].strip() for n in (br.get("nodes") or [])}
        if src_lbl in excluded_cards or dst_lbl in excluded_cards or (node_cids & excluded_cards):
            continue
        cand_text = cns_security.sanitize_untrusted_text(str(br.get("path_text") or "").strip())
        cand_text = " ".join(cand_text.splitlines())
        if cand_text:
            chosen_bridge = f"- Bridge: {cand_text}"
            break

    def _render_anchor_block(item: dict[str, Any], *, max_title_chars: int = 72) -> str:
        cid = cns_security.sanitize_untrusted_text(str(item.get("card_id") or "")).strip()
        st = cns_security.sanitize_untrusted_text(str(item.get("status") or "")).strip()
        raw_title = " ".join(cns_security.sanitize_untrusted_text(str(item.get("title") or "")).splitlines()).strip()
        if len(raw_title) > max_title_chars:
            raw_title = raw_title[: max(8, max_title_chars - 3)].rstrip() + "..."
        line = f"- {cid} ({st}): {raw_title}"
        author = str(item.get("author") or "").strip()
        trust_tier = cns_security.compute_trust_tier(author or None, local_handle or None, team_cfg)
        if trust_tier != "local_self":
            return cns_security.fence_untrusted(
                line,
                kind="recall_hit",
                author=author,
                trust_tier=trust_tier,
            )
        return line

    # Assemble progressively while strictly honoring <= 8 lines and <= 600 chars
    rendered_blocks: list[str] = [BRIEF_FOOTER_HEADER]
    current_text = BRIEF_FOOTER_HEADER

    for item in qualifying:
        for title_cap in (72, 44, 24):
            block = _render_anchor_block(item, max_title_chars=title_cap)
            cand = f"{current_text}\n{block}"
            if len(cand) <= BRIEF_FOOTER_MAX_CHARS and len(cand.splitlines()) <= BRIEF_FOOTER_MAX_LINES:
                rendered_blocks.append(block)
                current_text = cand
                break
        else:
            break

    if len(rendered_blocks) <= 1:
        return ""

    if chosen_bridge:
        cand = f"{current_text}\n{chosen_bridge}"
        if len(cand) <= BRIEF_FOOTER_MAX_CHARS and len(cand.splitlines()) <= BRIEF_FOOTER_MAX_LINES:
            rendered_blocks.append(chosen_bridge)
            current_text = cand
        else:
            # Trim bridge line if only slightly over char cap and lines still fit
            if len(cand.splitlines()) <= BRIEF_FOOTER_MAX_LINES:
                avail = BRIEF_FOOTER_MAX_CHARS - len(current_text) - 1
                if avail >= 20:
                    trimmed_bridge = chosen_bridge[: avail - 3].rstrip() + "..."
                    rendered_blocks.append(trimmed_bridge)
                    current_text = f"{current_text}\n{trimmed_bridge}"

    # Surface Shared Cortex blackboard items (DEAD_END traps, PROVED neighbors,
    # active semantic claims) strictly bounded to <=4k tokens and PRIV-06 partitioned.
    cortex_block = ""
    try:
        cortex_dir = cns_board.board_dir(root) / "cortex"
        if cortex_dir.is_dir():
            if __package__:
                from . import cns_cortex
            else:  # pragma: no cover
                import cns_cortex  # type: ignore[no-redef]
            eff_viewer = resolve_viewer_context(
                viewer=viewer,
                exclude_private=exclude_private,
                is_static_export=False,
            )
            cx_res = cns_cortex.query_cortex_for_recall(
                root,
                query_str,
                viewer=eff_viewer,
                max_tokens=4000,
                limit=6,
            )
            cortex_block = cns_cortex.format_cortex_recall_markdown(
                cx_res,
                max_chars=max(0, BRIEF_FOOTER_MAX_CHARS - len(current_text) - 2),
            )
    except Exception:  # noqa: BLE001
        cortex_block = ""

    if cortex_block:
        cand = f"{current_text}\n{cortex_block}"
        if len(cand) <= BRIEF_FOOTER_MAX_CHARS and len(cand.splitlines()) <= BRIEF_FOOTER_MAX_LINES:
            current_text = cand

    return current_text


def query_cortex_sync(
    repo_root: Path | str,
    query_text: str,
    *,
    target_keys: Sequence[str] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    exclude_private: bool | None = True,
    max_tokens: int = 4000,
    limit: int = 12,
) -> dict[str, Any]:
    """Sub-10ms local Shared Cortex recall sync (strictly ``<= 4k`` tokens, PRIV-06 partitioned)."""
    if __package__:
        from . import cns_cortex
    else:  # pragma: no cover
        import cns_cortex  # type: ignore[no-redef]
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=False,
    )
    return cns_cortex.query_cortex_for_recall(
        repo_root,
        query_text,
        target_keys=target_keys,
        viewer=eff_viewer,
        max_tokens=min(4000, max(64, int(max_tokens))),
        limit=limit,
    )


# ---------------------------------------------------------------------------
# Structured card & epic search index (``epic.py find`` / ``search`` / ``cards``)
#
# Lives in the same ``.eos-local/recall_index.sqlite`` file as the recall corpus but owns
# independent tables (``card_index``, ``epic_index``, ``card_fts_public``/``card_fts_private``,
# ``card_index_meta``) with their own schema version, so recall schema migrations never touch
# it and existing databases upgrade in place. Refresh is stat-only (mtime_ns + size) per card
# file; only changed cards are parsed. Privacy flags reuse the recall PRIV-06 helpers and are
# recomputed whenever the privacy/stream configuration signature or an epic's EPIC.md changes.
# ---------------------------------------------------------------------------

CARD_INDEX_SCHEMA_VERSION = "4"
CARD_INDEX_DEFAULT_LIMIT = 30
CARD_INDEX_MAX_BODY_CHARS = 200_000
CARD_STATUS_VALUES: tuple[str, ...] = (
    "todo",
    "in_progress",
    "blocked",
    "done",
    "deferred",
    "dropped",
    "moved",
)
CARD_STATUS_ALIASES: dict[str, tuple[str, ...]] = {"open": ("todo", "in_progress", "blocked")}
CARD_SEVERITY_VALUES: tuple[str, ...] = ("P0", "P1", "P2", "P3")
EPIC_CLOSED_STATUSES: frozenset[str] = frozenset(
    {"complete", "completed", "superseded", "closed", "archived", "investigation-record"}
)

_CARD_INDEX_TABLES: tuple[str, ...] = (
    "card_fts_private",
    "card_fts_public",
    "card_index_skipped",
    "card_index",
    "epic_index",
    "card_index_meta",
)
_CARD_INDEX_CFG_RELS: tuple[str, ...] = _CORPUS_CONFIG_RELS
_EPIC_DIR_NAME_RE = re.compile(r"^EPIC_\d+(?:_|$)", re.IGNORECASE)
_CARD_INDEX_SKIP_DIRS: frozenset[str] = frozenset(cns_board._SCAN_SKIP_DIRS) | {"examples", "_cns", "_eos"}

_CARD_INDEX_DDL = """
CREATE TABLE IF NOT EXISTS card_index_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS card_index (
    rid INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    uid TEXT NOT NULL,
    epic_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    epic_dir TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    stage TEXT NOT NULL,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL,
    stream TEXT NOT NULL,
    stream_aliases_json TEXT NOT NULL DEFAULT '[]',
    owner TEXT NOT NULL,
    agent TEXT NOT NULL,
    visibility TEXT NOT NULL,
    is_private INTEGER NOT NULL,
    scope_id TEXT NOT NULL DEFAULT 'local_private',
    fast_filed INTEGER NOT NULL,
    source_repo TEXT NOT NULL,
    tags_json TEXT NOT NULL,
    owns_paths_json TEXT NOT NULL,
    depends_on_json TEXT NOT NULL,
    priority TEXT NOT NULL,
    updated TEXT NOT NULL,
    updated_epoch REAL NOT NULL DEFAULT 0.0,
    author TEXT NOT NULL DEFAULT '',
    provenance_tier TEXT NOT NULL DEFAULT 'unverified_claim',
    has_receipt INTEGER NOT NULL DEFAULT 0,
    receipt_sha_valid INTEGER NOT NULL DEFAULT 0,
    claimed_by TEXT NOT NULL DEFAULT '',
    held INTEGER NOT NULL DEFAULT 0,
    awaiting TEXT NOT NULL DEFAULT '',
    reads_paths_json TEXT NOT NULL DEFAULT '[]',
    acceptance_present INTEGER NOT NULL DEFAULT 0,
    ord INTEGER NOT NULL DEFAULT 0,
    mtime INTEGER NOT NULL,
    size INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_card_index_uid ON card_index(uid);
CREATE INDEX IF NOT EXISTS idx_card_index_epic ON card_index(epic_dir, ord);
CREATE INDEX IF NOT EXISTS idx_card_index_status ON card_index(status, severity);
CREATE INDEX IF NOT EXISTS idx_card_index_updated ON card_index(updated_epoch, mtime);
CREATE INDEX IF NOT EXISTS idx_card_index_scope ON card_index(scope_id);

CREATE TABLE IF NOT EXISTS card_index_skipped (
    path TEXT PRIMARY KEY,
    is_private INTEGER NOT NULL DEFAULT 0,
    scope_id TEXT NOT NULL DEFAULT 'local_private',
    mtime INTEGER NOT NULL,
    size INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS epic_index (
    epic_dir TEXT PRIMARY KEY,
    epic_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    is_private INTEGER NOT NULL,
    scope_id TEXT NOT NULL DEFAULT 'local_private',
    stream_kind TEXT NOT NULL,
    stream_id TEXT NOT NULL,
    stream_aliases_json TEXT NOT NULL DEFAULT '[]',
    todo_count INTEGER NOT NULL DEFAULT 0,
    in_progress_count INTEGER NOT NULL DEFAULT 0,
    blocked_count INTEGER NOT NULL DEFAULT 0,
    done_count INTEGER NOT NULL DEFAULT 0,
    total_count INTEGER NOT NULL DEFAULT 0,
    mtime INTEGER NOT NULL,
    size INTEGER NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS card_fts_public USING fts5(
    title,
    body,
    tokens_meta,
    tokenize='porter unicode61'
);

CREATE VIRTUAL TABLE IF NOT EXISTS card_fts_private USING fts5(
    title,
    body,
    tokens_meta,
    tokenize='porter unicode61'
);
"""


def _init_card_index_schema(conn: sqlite3.Connection) -> None:
    """Create (or rebuild on version mismatch) the card index tables without touching recall tables."""
    try:
        row = conn.execute("SELECT value FROM card_index_meta WHERE key = 'schema_version'").fetchone()
    except sqlite3.OperationalError:
        row = None
    if row is not None and str(row[0]) == CARD_INDEX_SCHEMA_VERSION:
        if _ensure_card_index_scope_columns(conn):
            conn.commit()
        return
    if row is not None:
        for tbl in _CARD_INDEX_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {tbl}")
    conn.executescript(_CARD_INDEX_DDL)
    conn.execute(
        "INSERT OR REPLACE INTO card_index_meta(key, value) VALUES ('schema_version', ?)",
        (CARD_INDEX_SCHEMA_VERSION,),
    )
    conn.commit()


def _card_index_cfg_sig(root: Path) -> str:
    """Stat-only signature of every file that can change privacy/stream/stage/receipt semantics."""
    parts = [CARD_INDEX_SCHEMA_VERSION]
    for rel in (*_CARD_INDEX_CFG_RELS, ".cns-local/verify_receipts.jsonl", ".eos-local/verify_receipts.jsonl"):
        try:
            st = os.stat(str(root / rel))
            parts.append(f"{rel}:{int(st.st_mtime_ns)}:{int(st.st_size)}")
        except OSError:
            parts.append(f"{rel}:-")
    for local_rel in (".cns-local", ".eos-local"):
        ldir = root / local_rel
        try:
            ld_st = os.lstat(str(ldir))
            if stat.S_ISLNK(ld_st.st_mode):
                parts.append(f"{local_rel}:symlink")
            elif stat.S_ISDIR(ld_st.st_mode):
                for fn in sorted(os.listdir(ldir)):
                    if fn.startswith("storage_scopes_") and fn.endswith(".json"):
                        p = ldir / fn
                        try:
                            st = os.lstat(str(p))
                            kind_tag = "sym" if stat.S_ISLNK(st.st_mode) else ("reg" if stat.S_ISREG(st.st_mode) else "oth")
                            parts.append(f"{local_rel}/{fn}:{kind_tag}:{int(st.st_mtime_ns)}:{int(st.st_size)}")
                        except OSError:
                            parts.append(f"{local_rel}/{fn}:-")
            else:
                parts.append(f"{local_rel}:notdir")
        except OSError:
            pass
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _card_index_scope_snapshot(
    root: Path,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Compute the (slow, git-touching) PRIV-06 scope once; persisted in ``card_index_meta``."""
    policy, priv_names, priv_rels, priv_dirs, all_streams = _collect_private_scope(root)
    stream_rels: list[str] = []
    seen_srels: set[str] = set()
    for st in all_streams:
        if not isinstance(st, dict):
            continue
        raw_paths = st.get("paths")
        cands: list[Any] = []
        if isinstance(raw_paths, list):
            cands.extend(raw_paths)
        for key in ("path", "root", "dir"):
            if st.get(key):
                cands.append(st.get(key))
        for raw in cands:
            norm = str(raw or "").replace("\\", "/").strip().strip("/")
            if not norm or norm.startswith("/") or ".." in norm.split("/"):
                continue
            if norm not in seen_srels:
                seen_srels.add(norm)
                stream_rels.append(norm)
    snapshot = {
        "priv_names": sorted(priv_names),
        "priv_rels": [str(r) for r in priv_rels],
        "priv_dirs": sorted(str(p) for p in priv_dirs),
        "stream_rels": sorted(stream_rels),
    }
    return snapshot, policy, all_streams


def _discover_card_index_epic_roots(
    root: Path,
    *,
    extra_rels: list[str],
    extra_dirs: list[str],
) -> list[Path]:
    """Stat-cheap epic discovery: ``specs/``, ``internal/specs/``, root ``EPIC_*``, private-scope roots."""
    found: list[Path] = []
    seen: set[Path] = set()

    def _add(cand: Path, *, trusted: bool = False) -> None:
        """Register an epic dir; ``trusted`` = found by a non-following walk under a verified base."""
        try:
            if not any((cand / m / "work").is_dir() for m in ("_cns", "_eos")):
                return
            if trusted:
                res = cand
            else:
                if os.path.islink(str(cand)):
                    return
                _assert_no_symlink_or_escape(cand, boundary_root=root, label=cand.name or "epic")
                res = Path(os.path.realpath(str(cand)))
        except (OSError, RecallSecurityError):
            return
        if res in seen:
            return
        seen.add(res)
        found.append(res)

    _add(root)
    for raw_dir in extra_dirs:
        _add(Path(raw_dir))

    bases: list[Path] = []
    rels: list[str] = ["specs", "internal/specs"]
    for rel in extra_rels:
        norm = str(rel or "").replace("\\", "/").strip("/")
        if norm and ".." not in norm.split("/") and norm not in rels:
            rels.append(norm)
    try:
        with os.scandir(str(root)) as it:
            root_children = sorted(
                de.name
                for de in it
                if de.is_dir(follow_symlinks=False) and _EPIC_DIR_NAME_RE.match(de.name)
            )
    except OSError:
        root_children = []
    for rel in (*rels, *root_children):
        base = root / rel
        if os.path.islink(str(base)) or not base.is_dir():
            continue
        if any(base == b or b in base.parents for b in bases):
            continue
        bases.append(base)

    for base in bases:
        try:
            _assert_no_symlink_or_escape(base, boundary_root=root, label=base.name or "specs")
        except (OSError, RecallSecurityError):
            continue
        for dirpath, dirnames, _files in os.walk(str(base), followlinks=False):
            cur = Path(dirpath)
            is_epic = any((cur / m / "work").is_dir() for m in ("_cns", "_eos"))
            if is_epic:
                _add(cur, trusted=True)
            dirnames[:] = [
                d
                for d in sorted(dirnames)
                if d not in _CARD_INDEX_SKIP_DIRS and (not is_epic or _EPIC_DIR_NAME_RE.match(d) or d == "specs")
            ]
    try:
        for bound_ep_dir, _bound_mid in epic_mod._discover_bound_mount_epics(root):
            res_b = bound_ep_dir.resolve()
            if res_b not in seen:
                seen.add(res_b)
                found.append(res_b)
    except Exception:  # noqa: BLE001
        pass
    found.sort(key=lambda p: str(p))
    return found


def _stat_epic_md(ep_root: Path) -> tuple[int, int]:
    try:
        st = os.lstat(str(cns_config.resolve_epic_meta_dir(ep_root) / "EPIC.md"))
    except OSError:
        return (0, 0)
    return (int(st.st_mtime_ns), int(st.st_size) if stat.S_ISREG(st.st_mode) else -1)


def _scan_epic_card_files(ep_root: Path) -> list[tuple[str, int, int]]:
    """Return ``(filename, mtime_ns, size)`` for regular ``_cns/work/*.md`` or ``_eos/work/*.md`` files (stat-only)."""
    cns_dir = cns_config.resolve_epic_meta_dir(ep_root)
    work = cns_dir / "work"
    if os.path.islink(str(cns_dir)) or os.path.islink(str(work)):
        return []
    out: list[tuple[str, int, int]] = []
    try:
        with os.scandir(str(work)) as it:
            for de in it:
                if not de.name.endswith(".md"):
                    continue
                try:
                    st = de.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    out.append((de.name, int(st.st_mtime_ns), int(st.st_size)))
    except OSError:
        return []
    out.sort()
    return out


def _epic_index_descriptor(ep_root: Path, epic_id: str) -> tuple[str, str]:
    """Return ``(title, status)`` from ``EPIC.md`` front matter / H1 (never raises)."""
    md = cns_config.resolve_epic_meta_dir(ep_root) / "EPIC.md"
    if os.path.islink(str(md)) or not md.is_file():
        return epic_id, "active"
    meta, heading, _text = _extract_md_frontmatter_and_heading(md)
    title = str(meta.get("title") or "").strip()
    if not title and heading and heading != md.stem:
        title = heading
    status = str(meta.get("status") or "active").strip().lower() or "active"
    return (" ".join(title.split()) or epic_id), status


def _truthy_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("true", "yes", "1")


def _add_stream_alias_tokens(aliases: list[str], seen: set[str], raw: Any) -> None:
    clean = str(raw or "").strip().lower()
    if not clean:
        return
    for cand in (clean, clean.replace("-", "_"), clean.replace("_", "-")):
        if cand and cand not in seen:
            seen.add(cand)
            aliases.append(cand)


def _derive_epic_stream_info(
    root: Path,
    ep_root: Path,
    epic_id: str,
    *,
    owning_stream: dict[str, Any] | None,
    discovered_streams: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    """Derive ``(effective_stream_id, normalized_stream_aliases)`` for an epic."""
    resolved_root = root.resolve()
    resolved_ep = ep_root.resolve()
    ep_fm = cns_config._read_epic_front_matter(ep_root)
    ep_fm_stream = str(ep_fm.get("stream") or "").strip()

    matched_streams: list[dict[str, Any]] = []
    if isinstance(owning_stream, dict) and owning_stream:
        matched_streams.append(owning_stream)
    for st in discovered_streams:
        if not isinstance(st, dict) or st is owning_stream:
            continue
        for rel_p in cns_privacy._stream_paths(st, resolved_root):
            target = (resolved_root / rel_p).resolve()
            if resolved_ep == target or resolved_ep.is_relative_to(target):
                matched_streams.append(st)
                break

    specific_stream: dict[str, Any] | None = None
    for st in matched_streams:
        sid = str(st.get("id") or st.get("slug") or "").strip()
        if sid and sid.lower() != "epics":
            specific_stream = st
            break

    trailing_slug = ""
    if epic_id and ep_root.name.upper().startswith(epic_id.upper() + "_"):
        trailing_slug = ep_root.name[len(epic_id) + 1 :].strip("_")
    else:
        m_trail = re.match(r"^EPIC_\d+_[A-Z0-9]{3}_(.+)$", ep_root.name, re.IGNORECASE)
        if m_trail:
            trailing_slug = m_trail.group(1).strip("_")

    if specific_stream is not None:
        ep_stream_id = str(specific_stream.get("id") or specific_stream.get("slug") or "").strip()
    elif ep_fm_stream:
        ep_stream_id = ep_fm_stream
    elif trailing_slug:
        ep_stream_id = trailing_slug.lower()
    else:
        ep_stream_id = epic_id.lower()

    aliases: list[str] = []
    seen: set[str] = set()
    _add_stream_alias_tokens(aliases, seen, ep_stream_id)
    _add_stream_alias_tokens(aliases, seen, ep_fm_stream)
    _add_stream_alias_tokens(aliases, seen, ep_fm.get("epic_id"))
    _add_stream_alias_tokens(aliases, seen, ep_fm.get("id"))
    _add_stream_alias_tokens(aliases, seen, epic_id)
    _add_stream_alias_tokens(aliases, seen, ep_root.name)
    _add_stream_alias_tokens(aliases, seen, trailing_slug)

    try:
        rel_parts = resolved_ep.relative_to(resolved_root).parts
        for idx, part in enumerate(rel_parts):
            if part.lower() == "streams" and idx + 1 < len(rel_parts) and not _EPIC_DIR_NAME_RE.match(rel_parts[idx + 1]):
                _add_stream_alias_tokens(aliases, seen, rel_parts[idx + 1])
    except ValueError:
        pass

    for st in matched_streams:
        for k in ("id", "slug", "title", "label"):
            val = str(st.get(k) or "").strip()
            # Avoid polluting every epic with generic catch-all "Epics" title while still matching id="epics".
            if k in ("title", "label") and str(st.get("id") or "").strip().lower() == "epics":
                continue
            _add_stream_alias_tokens(aliases, seen, val)

    return ep_stream_id, aliases


def _build_card_index_record(
    card: Any,
    *,
    root: Path,
    epic_id: str,
    epic_dir: str,
    ep_root: Path | None = None,
    rel_path: str,
    mtime_ns: int,
    size: int,
    ep_is_private: bool,
    ep_stream_id: str,
    ep_stream_aliases: list[str],
    policy: dict[str, Any],
    priv_rels: list[str],
    mirror_by_sha: dict[str, Any] | None = None,
    mirror_by_uid: dict[str, list[dict[str, Any]]] | None = None,
    explicit_scope: Any = None,
) -> tuple[dict[str, Any], tuple[str, str, str]]:
    is_priv, vis_raw = _card_private_flag(
        root,
        card,
        rel_path,
        ep_is_private=ep_is_private,
        policy=policy,
        priv_rels=priv_rels,
        explicit_scope=explicit_scope,
    )
    if vis_raw == _SCOPE_CONFLICT:
        return None
    kind = (card.opt("kind") or "").strip().lower()
    if not kind and epic_mod.is_bug_card(card):
        kind = "bug"
    severity = (epic_mod.bug_severity(card) or "").strip().upper()
    tags = card.lst("tags")
    owns_paths = cns_board.normalize_owned_paths(card.lst("owns_paths"))
    reads_paths = cns_board.normalize_owned_paths(_extract_rel_list(card.meta, "reads_paths"))
    deps = _extract_rel_list(card.meta, "depends_on")
    owner = (card.opt("owner") or "").strip()
    agent = (card.opt("agent") or "").strip()
    author = str(card.opt("author") or card.opt("created_by") or owner or "").strip()
    claimed_by_val = str(epic_mod.claimed_by(card) or "").strip()
    held_val = 1 if epic_mod.is_card_held(card) else 0
    awaiting_val = str(card.opt("awaiting") or "").strip()
    acceptance_val = 1 if _card_acceptance_present(card) else 0
    updated_epoch = _parse_card_updated_epoch(card)

    card_norm_meta = dict(card.meta)
    card_norm_meta["status"] = (card.status or card_norm_meta.get("status") or "todo")
    rev_status = cns_review.normalize_review_status(card_norm_meta)
    prov = derive_provenance_tier(
        meta=card.meta,
        review_status=rev_status,
        mirror_by_sha=mirror_by_sha or {},
        mirror_by_uid=mirror_by_uid or {},
        uid=f"{epic_id}/{card.id}",
        epic_id=epic_id,
        card_id=card.id,
        root=root,
        ep_root=ep_root,
    )

    explicit_stream = (card.opt("stream") or "").strip()
    stream = explicit_stream or ep_stream_id
    card_aliases: list[str] = []
    seen_aliases: set[str] = set()
    _add_stream_alias_tokens(card_aliases, seen_aliases, explicit_stream)
    for alias in ep_stream_aliases:
        _add_stream_alias_tokens(card_aliases, seen_aliases, alias)
    title = " ".join((card.title or card.id).split())
    card_final_intrinsic = _clamp_monotonic_scope(
        _derive_scope_id(
            explicit_scope=card.meta.get("scope_id"),
            visibility=vis_raw or "public",
            is_private=bool(is_priv),
        ),
        getattr(card, "scope_id", None),
    )
    if explicit_scope is not None:
        card_final_scope = _clamp_scope_with_floor_or_none(card_final_intrinsic, explicit_scope)
        if card_final_scope is None:
            return None
    else:
        card_final_scope = card_final_intrinsic
    if card_final_scope in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE) and _meta_has_local_private_policy(
        card.meta,
        root,
        tags=tags,
        stream_id=explicit_stream or None,
        department=card.opt("department") or None,
        policy=policy,
    ):
        card_final_scope = cns_storage.SCOPE_LOCAL_PRIVATE
        is_priv = True
        if vis_raw in ("", "public", "repo_private"):
            vis_raw = cns_storage.SCOPE_LOCAL_PRIVATE
    record = {
        "path": rel_path,
        "uid": f"{epic_id}/{card.id}",
        "epic_id": epic_id,
        "card_id": card.id,
        "epic_dir": epic_dir,
        "title": title,
        "status": (card.status or "todo").strip().lower(),
        "stage": card.stage,
        "kind": kind,
        "severity": severity,
        "stream": stream,
        "stream_aliases_json": json.dumps(card_aliases, ensure_ascii=False),
        "owner": owner,
        "agent": agent,
        "author": author,
        "visibility": vis_raw or "public",
        "is_private": 1 if is_priv else 0,
        "scope_id": card_final_scope,
        "fast_filed": 1 if _truthy_flag(card.meta.get("fast_filed")) else 0,
        "source_repo": (card.opt("source_repo") or "").strip(),
        "tags_json": json.dumps(tags, ensure_ascii=False),
        "owns_paths_json": json.dumps(owns_paths, ensure_ascii=False),
        "reads_paths_json": json.dumps(reads_paths, ensure_ascii=False),
        "depends_on_json": json.dumps(deps, ensure_ascii=False),
        "priority": (card.opt("priority") or "").strip(),
        "updated": (card.opt("updated") or "").strip(),
        "updated_epoch": float(updated_epoch),
        "provenance_tier": prov["provenance_tier"],
        "has_receipt": 1 if prov["has_receipt"] else 0,
        "receipt_sha_valid": 1 if prov["receipt_sha_valid"] else 0,
        "claimed_by": claimed_by_val,
        "held": held_val,
        "awaiting": awaiting_val,
        "acceptance_present": acceptance_val,
        "mtime": int(mtime_ns),
        "size": int(size),
    }
    meta_tokens = " ".join(
        str(x)
        for x in (
            epic_id,
            card.id,
            record["status"],
            card.stage,
            kind,
            severity,
            stream,
            owner,
            agent,
            author,
            " ".join(tags),
            " ".join(owns_paths),
            " ".join(reads_paths),
            " ".join(deps),
        )
        if x
    )
    body = (card.body or "")[:CARD_INDEX_MAX_BODY_CHARS]
    return record, (title, body, meta_tokens)


def _plan_card_index_refresh(conn: sqlite3.Connection, root: Path, *, force: bool = False) -> dict[str, Any]:
    """Read-only diff of the live repo against the stored index (stat-only except changed cards)."""
    cfg_sig = _card_index_cfg_sig(root)
    meta = {str(r[0]): str(r[1]) for r in conn.execute("SELECT key, value FROM card_index_meta").fetchall()}
    scope: dict[str, Any] | None = None
    if not force and meta.get("cfg_sig") == cfg_sig and meta.get("scope_json"):
        try:
            loaded = json.loads(meta["scope_json"])
        except ValueError:
            loaded = None
        scope = loaded if isinstance(loaded, dict) else None
    cfg_changed = scope is None
    policy: dict[str, Any] | None = None
    all_streams: list[dict[str, Any]] | None = None
    if scope is None:
        scope, policy, all_streams = _card_index_scope_snapshot(root)
    priv_names = set(scope.get("priv_names") or [])
    priv_rels = [str(x) for x in (scope.get("priv_rels") or [])]
    priv_dir_strs = [str(x) for x in (scope.get("priv_dirs") or [])]
    priv_dirs = {Path(x) for x in priv_dir_strs}

    discovered_streams: list[dict[str, Any]] | None = None

    def _policy_ctx() -> tuple[dict[str, Any], list[dict[str, Any]]]:
        nonlocal policy, all_streams
        if policy is None or all_streams is None:
            policy = cns_privacy.load_privacy_policy(root)
            all_streams = list(cns_privacy._load_all_configured_streams(root))
        return policy, all_streams

    def _discovered_streams_ctx() -> list[dict[str, Any]]:
        nonlocal discovered_streams
        if discovered_streams is None:
            try:
                _cfg_s, merged_s = streams_mod._resolve_configured_streams(root)
                discovered_streams = list(merged_s or [])
            except Exception:
                discovered_streams = list(_policy_ctx()[1])
        return discovered_streams

    real_root = Path(os.path.realpath(str(root)))
    stream_rels = [str(x) for x in (scope.get("stream_rels") or [])]
    epic_roots = _discover_card_index_epic_roots(root, extra_rels=[*priv_rels, *stream_rels], extra_dirs=priv_dir_strs)
    old_epics = {
        str(r["epic_dir"]): (
            int(r["mtime"]),
            int(r["size"]),
            int(r["is_private"]),
            str(r["stream_id"]),
            str(r["epic_id"]),
            str(r["stream_aliases_json"]),
            (
                cns_storage.normalize_scope_id(r["scope_id"])
                if r["scope_id"]
                else (cns_storage.SCOPE_LOCAL_PRIVATE if int(r["is_private"]) else cns_storage.SCOPE_PUBLIC)
            ),
        )
        for r in conn.execute(
            "SELECT epic_dir, mtime, size, is_private, stream_id, epic_id, stream_aliases_json, scope_id FROM epic_index"
        ).fetchall()
    }
    old_cards: dict[str, tuple[int, int]] = {}
    old_card_epic: dict[str, str] = {}
    for r in conn.execute("SELECT path, mtime, size, epic_dir FROM card_index").fetchall():
        old_cards[str(r["path"])] = (int(r["mtime"]), int(r["size"]))
        old_card_epic[str(r["path"])] = str(r["epic_dir"])
    old_skipped = {
        str(r["path"]): (int(r["mtime"]), int(r["size"]))
        for r in conn.execute("SELECT path, mtime, size FROM card_index_skipped").fetchall()
    }

    upsert_epics: list[dict[str, Any]] = []
    upsert_cards: list[tuple[dict[str, Any], tuple[str, str, str]]] = []
    upsert_skipped: list[tuple[str, int, int, int]] = []
    kept_cards: set[str] = set()
    kept_skipped: set[str] = set()
    seen_epics: set[str] = set()
    touched_epics: set[str] = set()
    parsed = 0
    cards_seen = 0
    mirror_cache: tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]] | None = None

    def _mirror_ctx() -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
        nonlocal mirror_cache
        if mirror_cache is None:
            mirror_cache = _load_verify_receipts_mirror_for_recall(root)
        return mirror_cache

    _scope_reg, _scope_prov, _scope_map, _is_gp_scope, _sidecar_ok = _open_local_scope_lookup_for_indexer(root)
    _idx_stream_floors = _compile_non_public_stream_floors(root, _policy_ctx()[1])
    for ep_root in epic_roots:
        try:
            ep_rel = ep_root.relative_to(real_root).as_posix()
        except ValueError:
            continue
        seen_epics.add(ep_rel)
        epic_id = cns_config.epic_display_name(ep_root)
        md_mtime, md_size = _stat_epic_md(ep_root)
        meta_dir_name = cns_config.resolve_epic_meta_dir(ep_root).name
        _ep_sidecar_scope: str | None = (
            cns_storage.SCOPE_LOCAL_PRIVATE
            if not _sidecar_ok
            else _sidecar_scope_for_epic(ep_rel, _scope_map, ep_meta_dir_name=meta_dir_name)
        )
        _ep_stream_floor = _stream_floor_for_targets(ep_root, _idx_stream_floors)
        if _ep_stream_floor == _SCOPE_CONFLICT:
            seen_epics.discard(ep_rel)
            continue
        _ep_fm_mount_scope = _epic_frontmatter_and_mount_scope(
            root,
            ep_root,
            ep_meta_dir_name=meta_dir_name,
            registry=_scope_reg,
            policy=_policy_ctx()[0],
            stream_scope_floor=_ep_stream_floor,
            sidecar_scope_floor=_ep_sidecar_scope,
        )
        _ep_floor_scope = _clamp_many_scopes_or_none(
            _ep_stream_floor, _ep_fm_mount_scope, _ep_sidecar_scope
        )
        if _ep_floor_scope == _SCOPE_CONFLICT:
            seen_epics.discard(ep_rel)
            continue
        prev_epic = old_epics.get(ep_rel)
        prev_epic_scope = prev_epic[6] if prev_epic is not None else None
        _prev_clamped_floor = (
            _clamp_scope_with_floor_or_none(prev_epic_scope, _ep_floor_scope)
            if (prev_epic_scope is not None and _ep_floor_scope is not None)
            else prev_epic_scope
        )
        epic_sidecar_changed = bool(
            prev_epic_scope is not None
            and _ep_floor_scope is not None
            and _ep_floor_scope != cns_storage.SCOPE_PUBLIC
            and _prev_clamped_floor != prev_epic_scope
        )
        epic_changed = bool(
            force
            or cfg_changed
            or not _sidecar_ok
            or prev_epic is None
            or prev_epic[0] != md_mtime
            or prev_epic[1] != md_size
            or epic_sidecar_changed
        )
        if epic_changed:
            pol, streams = _policy_ctx()
            ep_is_private, owning_stream = _epic_private_flag(
                root, ep_root, epic_id, policy=pol, all_streams=streams, priv_names=priv_names, priv_dirs=priv_dirs
            )
            stream_id, ep_stream_aliases = _derive_epic_stream_info(
                root,
                ep_root,
                epic_id,
                owning_stream=owning_stream,
                discovered_streams=_discovered_streams_ctx(),
            )
            stream_kind = str((owning_stream or {}).get("kind") or "").strip()
            title, ep_status = _epic_index_descriptor(ep_root, epic_id)
            new_aliases_json = json.dumps(ep_stream_aliases, ensure_ascii=False)
            _ep_base_scope = _epic_base_scope(
                root,
                ep_root,
                epic_id,
                ep_is_private=ep_is_private,
                owning_stream=owning_stream,
                policy=pol,
                all_streams=streams,
                priv_names=priv_names,
                priv_dirs=priv_dirs,
            )
            ep_scope_id = _clamp_many_scopes_or_none(
                _ep_base_scope,
                _ep_stream_floor,
                _ep_fm_mount_scope,
                _ep_sidecar_scope,
            )
            if ep_scope_id is None or ep_scope_id == _SCOPE_CONFLICT:
                seen_epics.discard(ep_rel)
                continue
            if ep_scope_id != cns_storage.SCOPE_PUBLIC:
                ep_is_private = True
            upsert_epics.append(
                {
                    "epic_dir": ep_rel,
                    "epic_id": epic_id,
                    "title": title,
                    "status": ep_status,
                    "is_private": 1 if ep_is_private else 0,
                    "scope_id": ep_scope_id,
                    "stream_kind": stream_kind,
                    "stream_id": stream_id,
                    "stream_aliases_json": new_aliases_json,
                    "mtime": md_mtime,
                    "size": md_size,
                }
            )
            privacy_changed = (
                prev_epic is None
                or not _sidecar_ok
                or bool(prev_epic[2]) != ep_is_private
                or prev_epic_scope != ep_scope_id
            )
            stream_changed = prev_epic is None or prev_epic[3] != stream_id or prev_epic[5] != new_aliases_json
            if prev_epic is None:
                touched_epics.add(ep_rel)
        else:
            assert prev_epic is not None
            ep_is_private = bool(prev_epic[2])
            _ep_merged = (
                _clamp_scope_with_floor_or_none(prev_epic_scope, _ep_floor_scope)
                if _ep_floor_scope is not None
                else prev_epic_scope
            )
            if _ep_merged is None or _ep_merged == _SCOPE_CONFLICT:
                seen_epics.discard(ep_rel)
                continue
            ep_scope_id = _ep_merged
            if ep_scope_id != cns_storage.SCOPE_PUBLIC:
                ep_is_private = True
            stream_id = prev_epic[3]
            try:
                loaded_aliases = json.loads(prev_epic[5] or "[]")
                ep_stream_aliases = [str(a) for a in loaded_aliases] if isinstance(loaded_aliases, list) else []
            except ValueError:
                ep_stream_aliases = []
            privacy_changed = False
            stream_changed = False

        _bound_mid_ci: str | None = None
        _bound_store_ci: Any = None
        _bound_viewer_ci: Any = None
        _bound_mount_scope_ci: str | None = None
        if _scope_reg is not None and _scope_reg.epic_bindings():
            _cand_bm = _scope_reg.mount_for_epic(epic_id) or _scope_reg.mount_for_logical_key(ep_rel)
            if _cand_bm and _cand_bm != cns_storage.DEFAULT_MOUNT and _scope_reg.has_mount(_cand_bm):
                _bound_mid_ci = _cand_bm
                _bm_reg = _scope_reg.get_mount(_cand_bm)
                _bound_store_ci = _bm_reg.provider
                _bound_mount_scope_ci = _bm_reg.default_scope
                _bound_viewer_ci = cns_storage.ViewerContext.create(
                    "local_indexer",
                    visible=frozenset(cns_storage.CORE_SCOPE_TIERS) | {_bm_reg.default_scope},
                )

        if _bound_store_ci is not None and _bound_viewer_ci is not None:
            _bound_entries_ci: list[Any] = []
            _bound_meta_ci = "_cns"
            for _m_cand in ("_cns", "_eos"):
                _w_pref = f"{ep_rel}/{_m_cand}/work" if ep_rel != "." else f"{_m_cand}/work"
                try:
                    _found_e = _bound_store_ci.list_refs(_w_pref, viewer=_bound_viewer_ci, recursive=False)
                except Exception:  # noqa: BLE001
                    _found_e = []
                _md_e = [e for e in _found_e if str(e.ref.logical_key).endswith(".md")]
                if _md_e:
                    _bound_entries_ci = _md_e
                    _bound_meta_ci = _m_cand
                    break
            for _ent in sorted(_bound_entries_ci, key=lambda e: str(e.ref.logical_key)):
                cards_seen += 1
                rel_path = str(_ent.ref.logical_key).replace("\\", "/").lstrip("/")
                if _is_forbidden_recall_rel(rel_path, allow_private_stream_md=True):
                    continue
                mtime_ns = int(hashlib.sha256(str(_ent.version_token or "").encode("utf-8")).hexdigest()[:12], 16)
                size = int(_ent.size_bytes or 0)
                sig = (mtime_ns, size)
                if not (force or cfg_changed or not _sidecar_ok or privacy_changed or stream_changed):
                    if old_cards.get(rel_path) == sig:
                        kept_cards.add(rel_path)
                        continue
                    if old_skipped.get(rel_path) == sig:
                        kept_skipped.add(rel_path)
                        continue
                try:
                    card = epic_mod.parse_card_from_store(
                        _ent.ref,
                        store=_bound_store_ci,
                        viewer=_bound_viewer_ci,
                        local_path=None,
                    )
                except Exception:  # noqa: BLE001
                    card = None
                parsed += 1
                touched_epics.add(ep_rel)
                if card is None or getattr(card, "error", None):
                    upsert_skipped.append((rel_path, 1 if ep_is_private else 0, mtime_ns, size))
                    kept_skipped.add(rel_path)
                    continue
                _orig_card_scope = getattr(card, "scope_id", None)
                _card_eff_scope = _clamp_many_scopes_or_none(
                    _orig_card_scope,
                    ep_scope_id,
                    _ep_sidecar_scope,
                    _bound_mount_scope_ci,
                    card.meta.get("scope_id") if isinstance(getattr(card, "meta", None), dict) else None,
                )
                if _card_eff_scope is None or _card_eff_scope == _SCOPE_CONFLICT:
                    continue
                pol, _streams = _policy_ctx()
                m_by_sha, m_by_uid = _mirror_ctx()
                record = _build_card_index_record(
                    card,
                    root=root,
                    epic_id=epic_id,
                    epic_dir=ep_rel,
                    ep_root=ep_root,
                    rel_path=rel_path,
                    mtime_ns=mtime_ns,
                    size=size,
                    ep_is_private=ep_is_private,
                    ep_stream_id=stream_id,
                    ep_stream_aliases=ep_stream_aliases,
                    policy=pol,
                    priv_rels=priv_rels,
                    mirror_by_sha=m_by_sha,
                    mirror_by_uid=m_by_uid,
                    explicit_scope=_card_eff_scope,
                )
                if record is None:
                    continue
                upsert_cards.append(record)
                kept_cards.add(rel_path)
            continue

        for name, mtime_ns, size in _scan_epic_card_files(ep_root):
            cards_seen += 1
            rel_path = f"{ep_rel}/{meta_dir_name}/work/{name}" if ep_rel != "." else f"{meta_dir_name}/work/{name}"
            if _is_forbidden_recall_rel(rel_path, allow_private_stream_md=True):
                continue
            sig = (mtime_ns, size)
            if not (force or cfg_changed or not _sidecar_ok or privacy_changed or stream_changed):
                if old_cards.get(rel_path) == sig:
                    kept_cards.add(rel_path)
                    continue
                if old_skipped.get(rel_path) == sig:
                    kept_skipped.add(rel_path)
                    continue
            _locked_scope: str | None = None
            _orig_card_scope: str | None = None
            try:
                _card_path = cns_config.resolve_epic_meta_dir(ep_root) / "work" / name
                card = epic_mod.parse_card(_card_path)
                _orig_card_scope = getattr(card, "scope_id", None) if card is not None else None
                if card is not None and getattr(card, "read_state", "readable") == "locked":
                    _locked_scope = _extract_locked_local_scope_for_indexer(root, _card_path, registry=_scope_reg)
                    if _locked_scope is not None:
                        _idx_viewer = cns_storage.ViewerContext.create(
                            visible=frozenset({_locked_scope}),
                            viewer_id="local_indexer",
                        )
                        card = epic_mod.parse_card(_card_path, viewer=_idx_viewer)
            except (OSError, UnicodeDecodeError):
                card = None
            parsed += 1
            touched_epics.add(ep_rel)
            if card is None or getattr(card, "error", None):
                upsert_skipped.append((rel_path, 1 if ep_is_private else 0, mtime_ns, size))
                kept_skipped.add(rel_path)
                continue
            _sidecar_scope = (
                cns_storage.SCOPE_LOCAL_PRIVATE
                if not _sidecar_ok
                else (_scope_map.get(rel_path) if _is_gp_scope else None)
            )
            _card_mount_scope = _mount_default_scope_for_path(_scope_reg, _card_path)
            _card_eff_scope = _clamp_many_scopes_or_none(
                _orig_card_scope,
                getattr(card, "scope_id", None),
                _locked_scope,
                ep_scope_id,
                _ep_sidecar_scope,
                _sidecar_scope,
                _card_mount_scope,
                card.meta.get("scope_id") if isinstance(getattr(card, "meta", None), dict) else None,
            )
            if _card_eff_scope is None or _card_eff_scope == _SCOPE_CONFLICT:
                continue
            pol, _streams = _policy_ctx()
            m_by_sha, m_by_uid = _mirror_ctx()
            record = _build_card_index_record(
                card,
                root=root,
                epic_id=epic_id,
                epic_dir=ep_rel,
                ep_root=ep_root,
                rel_path=rel_path,
                mtime_ns=mtime_ns,
                size=size,
                ep_is_private=ep_is_private,
                ep_stream_id=stream_id,
                ep_stream_aliases=ep_stream_aliases,
                policy=pol,
                priv_rels=priv_rels,
                mirror_by_sha=m_by_sha,
                mirror_by_uid=m_by_uid,
                explicit_scope=_card_eff_scope,
            )
            if record is None:
                continue
            upsert_cards.append(record)
            kept_cards.add(rel_path)

    delete_cards = sorted(set(old_cards) - kept_cards)
    delete_skipped = sorted(set(old_skipped) - kept_skipped)
    delete_epics = sorted(set(old_epics) - seen_epics)
    for gone in delete_cards:
        if old_card_epic.get(gone) in seen_epics:
            touched_epics.add(old_card_epic[gone])
    dirty = bool(
        upsert_epics
        or upsert_cards
        or upsert_skipped
        or delete_cards
        or delete_skipped
        or delete_epics
        or cfg_changed
        or force
    )
    return {
        "dirty": dirty,
        "cfg_sig": cfg_sig,
        "scope": scope,
        "cfg_changed": cfg_changed,
        "force": force,
        "upsert_epics": upsert_epics,
        "upsert_cards": upsert_cards,
        "upsert_skipped": upsert_skipped,
        "delete_cards": delete_cards,
        "delete_skipped": delete_skipped,
        "delete_epics": delete_epics,
        "touched_epics": sorted(touched_epics | {e["epic_dir"] for e in upsert_epics}),
        "stats": {
            "epics_scanned": len(epic_roots),
            "cards_scanned": cards_seen,
            "cards_parsed": parsed,
            "cards_removed": len(delete_cards),
            "epics_removed": len(delete_epics),
            "privacy_config_changed": bool(cfg_changed),
        },
    }


def _apply_card_index_plan(conn: sqlite3.Connection, root: Path, plan: dict[str, Any]) -> None:
    card_columns = (
        "path", "uid", "epic_id", "card_id", "epic_dir", "title", "status", "stage", "kind", "severity",
        "stream", "stream_aliases_json", "owner", "agent", "author", "visibility", "is_private", "scope_id", "fast_filed",
        "source_repo", "tags_json", "owns_paths_json", "reads_paths_json", "depends_on_json", "priority",
        "updated", "updated_epoch", "provenance_tier", "has_receipt", "receipt_sha_valid",
        "claimed_by", "held", "awaiting", "acceptance_present", "mtime", "size",
    )
    insert_card_sql = (
        f"INSERT INTO card_index ({', '.join(card_columns)}) VALUES ({', '.join('?' for _ in card_columns)})"
    )

    def _drop_card(path: str) -> None:
        row = conn.execute("SELECT rid FROM card_index WHERE path = ?", (path,)).fetchone()
        if row is None:
            return
        rid = int(row[0])
        conn.execute("DELETE FROM card_fts_public WHERE rowid = ?", (rid,))
        conn.execute("DELETE FROM card_fts_private WHERE rowid = ?", (rid,))
        conn.execute("DELETE FROM card_index WHERE rid = ?", (rid,))

    with conn:
        if plan["force"]:
            conn.execute("DELETE FROM card_fts_public")
            conn.execute("DELETE FROM card_fts_private")
            conn.execute("DELETE FROM card_index")
            conn.execute("DELETE FROM card_index_skipped")
            conn.execute("DELETE FROM epic_index")
        for path in plan["delete_cards"]:
            _drop_card(path)
        for path in plan["delete_skipped"]:
            conn.execute("DELETE FROM card_index_skipped WHERE path = ?", (path,))
        for ep_dir in plan["delete_epics"]:
            conn.execute("DELETE FROM epic_index WHERE epic_dir = ?", (ep_dir,))
        for ep in plan["upsert_epics"]:
            conn.execute(
                """
                INSERT OR REPLACE INTO epic_index (
                    epic_dir, epic_id, title, status, is_private, scope_id, stream_kind, stream_id, stream_aliases_json, mtime, size
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ep["epic_dir"], ep["epic_id"], ep["title"], ep["status"], ep["is_private"], ep.get("scope_id") or ("local_private" if ep["is_private"] else "public"),
                    ep["stream_kind"], ep["stream_id"], ep["stream_aliases_json"], ep["mtime"], ep["size"],
                ),
            )
        for path, is_priv, mtime_ns, size in plan["upsert_skipped"]:
            _drop_card(path)
            conn.execute(
                "INSERT OR REPLACE INTO card_index_skipped(path, is_private, scope_id, mtime, size) VALUES (?, ?, ?, ?, ?)",
                (path, is_priv, "local_private" if is_priv else "public", mtime_ns, size),
            )
        for record, (title, body, tokens_meta) in plan["upsert_cards"]:
            _drop_card(record["path"])
            conn.execute("DELETE FROM card_index_skipped WHERE path = ?", (record["path"],))
            cur = conn.execute(insert_card_sql, tuple(record[c] for c in card_columns))
            fts_table = "card_fts_private" if (record["is_private"] or record.get("scope_id") != cns_storage.SCOPE_PUBLIC) else "card_fts_public"
            conn.execute(
                f"INSERT INTO {fts_table}(rowid, title, body, tokens_meta) VALUES (?, ?, ?, ?)",
                (cur.lastrowid, title, body, tokens_meta),
            )

        stages = epic_mod._effective_stages(root)
        for ep_dir in plan["touched_epics"]:
            rows = conn.execute("SELECT rid, card_id, stage FROM card_index WHERE epic_dir = ?", (ep_dir,)).fetchall()

            def _ord_key(row: sqlite3.Row) -> tuple[Any, ...]:
                st = str(row["stage"])
                prefix = st if st in stages else str(row["card_id"]).split("-", 1)[0]
                rank = stages.index(prefix) if prefix in stages else len(stages)
                return (rank, epic_mod.natural_key(str(row["card_id"])))

            ordered = sorted(rows, key=_ord_key)
            conn.executemany(
                "UPDATE card_index SET ord = ? WHERE rid = ?",
                [(idx, int(r["rid"])) for idx, r in enumerate(ordered)],
            )
            conn.execute(
                """
                UPDATE epic_index SET
                    todo_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir AND c.status = 'todo'),
                    in_progress_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir AND c.status = 'in_progress'),
                    blocked_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir AND c.status = 'blocked'),
                    done_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir AND c.status = 'done'),
                    total_count = (SELECT COUNT(*) FROM card_index c WHERE c.epic_dir = epic_index.epic_dir)
                WHERE epic_dir = ?
                """,
                (ep_dir,),
            )
        conn.execute(
            "INSERT OR REPLACE INTO card_index_meta(key, value) VALUES ('cfg_sig', ?)", (plan["cfg_sig"],)
        )
        conn.execute(
            "INSERT OR REPLACE INTO card_index_meta(key, value) VALUES ('scope_json', ?)",
            (json.dumps(plan["scope"], sort_keys=True),),
        )


class _CardIndexNeedsWrite(Exception):
    """Internal control signal raised when a fast ``mode=ro`` check detects stale/unmigrated index."""


def _refresh_card_index(conn: sqlite3.Connection, root: Path, *, mode: str, force: bool = False) -> dict[str, Any]:
    if mode == "disk_ro" and force:
        raise _CardIndexNeedsWrite()
    with cns_privacy.repo_scan_scope():
        plan = _plan_card_index_refresh(conn, root, force=force)
    if plan["dirty"]:
        if mode == "disk_ro":
            raise _CardIndexNeedsWrite()
        guard = recall_index_lock(root) if mode == "disk" else nullcontext()
        with guard:
            _apply_card_index_plan(conn, root, plan)
    return dict(plan["stats"])


def _with_card_index(root: Path, op: Any) -> tuple[Any, str, str]:
    """Run ``op(conn, mode)`` on the on-disk index; fall back to ``:memory:`` if ``.eos-local`` is read-only.

    Uses a fast ``mode=ro`` connection first when the on-disk index already exists and matches
    ``CARD_INDEX_SCHEMA_VERSION``, upgrading to RW only when a write/refresh is actually needed.
    Returns ``(result, mode, fallback_reason)``; ``mode`` is ``"disk"`` or ``"memory"``. The fallback is never
    silent: ``fallback_reason`` carries the storage error. Symlink/escape violations still raise.
    """
    # Fast mode=ro path when index already exists & is fresh (avoids RW locks on reads)
    ro_conn: sqlite3.Connection | None = None
    try:
        local_dir = recall_local_dir(root)
        if local_dir.exists():
            _ldir, db_path, sidecars = _validate_recall_db_paths(root, create_dir=False)
            if db_path.is_file() and not os.path.islink(str(db_path)) and not db_path.is_symlink():
                uri = f"file:{urllib.parse.quote(str(db_path))}?mode=ro"
                ro_conn = sqlite3.connect(uri, uri=True, timeout=5.0)
                ro_conn.row_factory = sqlite3.Row
                if hasattr(ro_conn, "enable_load_extension"):
                    ro_conn.enable_load_extension(False)
                ro_conn.execute("PRAGMA busy_timeout=5000;")
                ro_conn.execute("PRAGMA query_only=ON;")
                for sc in sidecars:
                    if os.path.islink(str(sc)) or sc.is_symlink():
                        raise RecallSecurityError(f"Refusing symlinked recall sidecar file: {sc}")
                ver_row = ro_conn.execute(
                    "SELECT value FROM card_index_meta WHERE key = 'schema_version'"
                ).fetchone()
                if ver_row is None or str(ver_row[0]) != CARD_INDEX_SCHEMA_VERSION:
                    raise _CardIndexNeedsWrite()
                card_cols = {str(r[1]) for r in ro_conn.execute("PRAGMA table_info(card_index)").fetchall()}
                epic_cols = {str(r[1]) for r in ro_conn.execute("PRAGMA table_info(epic_index)").fetchall()}
                skip_cols = {str(r[1]) for r in ro_conn.execute("PRAGMA table_info(card_index_skipped)").fetchall()}
                if "scope_id" not in card_cols or "scope_id" not in epic_cols or "scope_id" not in skip_cols:
                    raise _CardIndexNeedsWrite()
                return op(ro_conn, "disk_ro"), "disk", ""
    except (_CardIndexNeedsWrite, OSError, sqlite3.DatabaseError):
        pass
    finally:
        if ro_conn is not None:
            try:
                ro_conn.close()
            except sqlite3.Error:
                pass

    reason = ""
    conn: sqlite3.Connection | None = None
    try:
        conn = _open_recall_db(root, create=True, init_schema=False)
        if conn is None:  # pragma: no cover - create=True always returns a connection
            raise OSError("recall index could not be opened")
        _init_card_index_schema(conn)
        return op(conn, "disk"), "disk", ""
    except (OSError, sqlite3.DatabaseError) as exc:
        reason = f"{type(exc).__name__}: {exc}"
    finally:
        if conn is not None:
            conn.close()
            for sc in (
                recall_index_path(root),
                recall_local_dir(root) / "recall_index.sqlite-wal",
                recall_local_dir(root) / "recall_index.sqlite-shm",
                recall_local_dir(root) / "recall_index.sqlite-journal",
            ):
                _chmod_0600_safe(sc)
    mem = sqlite3.connect(":memory:")
    mem.row_factory = sqlite3.Row
    try:
        _init_card_index_schema(mem)
        return op(mem, "memory"), "memory", reason
    finally:
        mem.close()


def refresh_card_index(repo_root: Path | str, *, force: bool = False) -> dict[str, Any]:
    """Incrementally refresh the card/epic index; returns refresh stats plus ``mode``/``indexed_cards``."""
    root = _resolve_repo_root(repo_root)

    def _op(conn: sqlite3.Connection, mode: str) -> dict[str, Any]:
        stats = _refresh_card_index(conn, root, mode=mode, force=force)
        stats["indexed_cards"] = int(conn.execute("SELECT COUNT(*) FROM card_index").fetchone()[0])
        stats["indexed_epics"] = int(conn.execute("SELECT COUNT(*) FROM epic_index").fetchone()[0])
        return stats

    stats, mode, reason = _with_card_index(root, _op)
    stats["mode"] = mode
    stats["fallback_reason"] = reason
    return stats


def normalize_card_status_filter(status: Any) -> list[str] | None:
    """Expand ``open`` and comma-separated lists into exact statuses; raise ``ValueError`` on unknown values."""
    if status is None:
        return None
    raw_parts = [str(s) for s in status] if isinstance(status, (list, tuple, set)) else [str(status)]
    out: list[str] = []
    for chunk in raw_parts:
        for part in re.split(r"[,\s]+", chunk.strip().lower()):
            if not part:
                continue
            if part in CARD_STATUS_ALIASES:
                expanded: tuple[str, ...] = CARD_STATUS_ALIASES[part]
            elif part in CARD_STATUS_VALUES:
                expanded = (part,)
            else:
                allowed = ", ".join((*CARD_STATUS_ALIASES, *CARD_STATUS_VALUES))
                raise ValueError(f"unknown card status {part!r}; use one of: {allowed}")
            for s in expanded:
                if s not in out:
                    out.append(s)
    return out or None


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_CARD_EFF_EPOCH_SQL = "COALESCE(NULLIF(c.updated_epoch, 0.0), CAST(c.mtime AS REAL) / 1e9)"
_CARD_PROVENANCE_MULT_SQL = (
    "CASE c.provenance_tier "
    "WHEN 'verified_by_receipt' THEN 1.25 "
    "WHEN 'human_reviewed' THEN 1.15 "
    "WHEN 'draft_note' THEN 0.75 "
    "ELSE 1.0 END"
)


def _card_filter_sql(
    *,
    epic: str | None,
    stream: str | None,
    statuses: list[str] | None,
    kind: str | None,
    severity: str | None,
    tag: str | None,
    owner: str | None,
    fast_filed: bool,
    exclude_private: bool,
    viewer: cns_storage.ViewerContext | None = None,
    min_updated_epoch: float | None = None,
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if epic:
        ep = epic.strip().replace("\\", "/").rstrip("/")
        base = ep.rsplit("/", 1)[-1]
        esc = _like_escape(base)
        clauses.append(
            "(lower(c.epic_id) = lower(?) OR c.epic_dir = ? OR lower(c.epic_dir) LIKE lower(?) ESCAPE '\\' "
            "OR lower(c.epic_id) LIKE lower(?) ESCAPE '\\')"
        )
        params.extend([base, ep, "%/" + esc, esc + "\\_%"])
    if stream:
        st_clean = stream.strip().lower()
        st_under = st_clean.replace("-", "_")
        st_dash = st_clean.replace("_", "-")
        st_terms = list(dict.fromkeys([st_clean, st_under, st_dash]))
        or_parts = [
            "lower(c.stream) = ?",
            "lower(c.epic_id) = ?",
        ]
        params.extend([st_clean, st_clean])
        for term in st_terms:
            or_parts.append("c.stream_aliases_json LIKE ? ESCAPE '\\'")
            params.append("%" + _like_escape(json.dumps(term, ensure_ascii=False)) + "%")
        clauses.append("(" + " OR ".join(or_parts) + ")")
    if statuses:
        clauses.append(f"c.status IN ({', '.join('?' for _ in statuses)})")
        params.extend(statuses)
    if kind:
        clauses.append("c.kind = lower(?)")
        params.append(kind.strip())
    if severity:
        clauses.append("c.severity = ?")
        params.append(severity)
    if tag:
        clean = tag.strip().lstrip("#")
        clauses.append("c.tags_json LIKE ? ESCAPE '\\'")
        params.append("%" + _like_escape(json.dumps(clean, ensure_ascii=False)) + "%")
    if owner:
        clauses.append("(lower(c.owner) = lower(?) OR lower(c.agent) = lower(?))")
        params.extend([owner.strip(), owner.strip()])
    if fast_filed:
        clauses.append("c.fast_filed = 1")
    if viewer is not None:
        sc_sql, sc_params = _scope_in_sql("c.scope_id", viewer.visible)
        clauses.append(sc_sql)
        params.extend(sc_params)
    elif exclude_private:
        sc_sql, sc_params = _scope_in_sql("c.scope_id", frozenset({cns_storage.SCOPE_PUBLIC}))
        clauses.append(sc_sql)
        params.extend(sc_params)
    if min_updated_epoch is not None:
        clauses.append(f"{_CARD_EFF_EPOCH_SQL} >= ?")
        params.append(float(min_updated_epoch))
    return clauses, params


def _card_fts_match_expr(query: str) -> str:
    """AND-of-prefix-terms FTS5 expression; hostile syntax is quoted away (never raises)."""
    raw = str(query or "").strip()
    terms: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"\s+", raw):
        cleaned = part.strip("\"'()[]{}*^+:")
        if not cleaned or not re.search(r"\w", cleaned, re.UNICODE):
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        terms.append('"' + cleaned.replace('"', '""') + '"*')
        if len(terms) >= MAX_QUERY_TOKENS:
            break
    return " AND ".join(terms)


def _card_row_to_match(row: sqlite3.Row) -> dict[str, Any]:
    def _jl(raw: Any) -> list[str]:
        try:
            val = json.loads(str(raw or "[]"))
        except ValueError:
            return []
        return [str(x) for x in val] if isinstance(val, list) else []

    prov_tier = str(row["provenance_tier"] or "unverified_claim")
    upd_ep = float(row["updated_epoch"] or 0.0)
    eff_ep = upd_ep if upd_ep > 0.0 else float(row["mtime"]) / 1e9
    return {
        "uid": str(row["uid"]),
        "epic_id": str(row["epic_id"]),
        "card_id": str(row["card_id"]),
        "path": str(row["path"]),
        "title": str(row["title"]),
        "status": str(row["status"]),
        "stage": str(row["stage"]),
        "kind": str(row["kind"]),
        "severity": str(row["severity"]),
        "stream": str(row["stream"]),
        "owner": str(row["owner"]),
        "agent": str(row["agent"]),
        "author": str(row["author"]),
        "visibility": str(row["visibility"]),
        "scope_id": str(row["scope_id"]) if "scope_id" in set(row.keys()) else _derive_scope_id(visibility=row["visibility"], is_private=bool(row["is_private"])),
        "private": bool(row["is_private"]),
        "fast_filed": bool(row["fast_filed"]),
        "source_repo": str(row["source_repo"]),
        "tags": _jl(row["tags_json"]),
        "owns_paths": _jl(row["owns_paths_json"]),
        "reads_paths": _jl(row["reads_paths_json"]),
        "depends_on": _jl(row["depends_on_json"]),
        "priority": str(row["priority"]),
        "updated": str(row["updated"]),
        "updated_epoch": upd_ep,
        "effective_epoch": eff_ep,
        "provenance_tier": prov_tier,
        "provenance_tag": prov_tier,
        "has_receipt": bool(row["has_receipt"]),
        "receipt_sha_valid": bool(row["receipt_sha_valid"]),
        "claimed_by": str(row["claimed_by"]),
        "held": bool(row["held"]),
        "awaiting": str(row["awaiting"]),
        "acceptance_present": bool(row["acceptance_present"]),
    }


_CARD_SEVERITY_ORDER_SQL = "CASE c.severity WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 WHEN 'P3' THEN 3 ELSE 4 END"


def search_cards_index(
    repo_root: Path | str,
    *,
    query: str | None = None,
    epic: str | None = None,
    stream: str | None = None,
    status: Any = None,
    kind: str | None = None,
    severity: str | None = None,
    tag: str | None = None,
    owner: str | None = None,
    fast_filed: bool = False,
    exclude_private: bool | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    scopes: Sequence[str] | str | None = None,
    since: str | None = None,
    touched_today: bool = False,
    limit: int = CARD_INDEX_DEFAULT_LIMIT,
    refresh: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Structured + full-text card search over the incrementally refreshed local card index.

    ``status`` accepts ``open`` (todo/in_progress/blocked), exact statuses, or comma-separated lists.
    ``since`` accepts ``<24h|7d|30m|YYYY-MM-DD|ISO8601>``; ``touched_today`` filters from midnight
    ``America/New_York``. Filters strictly by ``ViewerContext`` / parameterized ``scope_id IN (...)``.
    """
    started = time.perf_counter()
    root = _resolve_repo_root(repo_root)
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_exclude_private = eff_viewer.is_static_export or eff_viewer.visible.issubset({cns_storage.SCOPE_PUBLIC})
    statuses = normalize_card_status_filter(status)
    sev = None
    if severity:
        sev = str(severity).strip().upper()
        if sev not in CARD_SEVERITY_VALUES:
            raise ValueError(f"unknown severity {severity!r}; use one of: {', '.join(CARD_SEVERITY_VALUES)}")
    eff_limit = max(1, int(limit))
    match_expr = _card_fts_match_expr(query) if query and str(query).strip() else ""
    if query and str(query).strip() and not match_expr:
        raise ValueError(f"query {query!r} contains no searchable terms")

    since_clean = str(since).strip() if since is not None and str(since).strip() else None
    since_cutoff = parse_since_cutoff_epoch(since_clean) if since_clean is not None else None
    today_cutoff = midnight_et_epoch() if touched_today else None
    if since_cutoff is not None and today_cutoff is not None:
        min_updated_epoch: float | None = max(since_cutoff, today_cutoff)
    elif since_cutoff is not None:
        min_updated_epoch = since_cutoff
    elif today_cutoff is not None:
        min_updated_epoch = today_cutoff
    else:
        min_updated_epoch = None

    clauses, params = _card_filter_sql(
        epic=epic,
        stream=stream,
        statuses=statuses,
        kind=kind,
        severity=sev,
        tag=tag,
        owner=owner,
        fast_filed=bool(fast_filed),
        exclude_private=eff_exclude_private,
        viewer=eff_viewer,
        min_updated_epoch=min_updated_epoch,
    )
    where_sql = (" AND " + " AND ".join(clauses)) if clauses else ""
    sev_rank_map = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    cnt_sc_sql, cnt_sc_params = _scope_in_sql("scope_id", eff_viewer.visible)

    def _op(conn: sqlite3.Connection, mode: str) -> dict[str, Any]:
        stats = _refresh_card_index(conn, root, mode=mode, force=force_refresh) if refresh else {}
        safe_stats = (
            {"privacy_config_changed": bool(stats.get("privacy_config_changed"))}
            if (eff_exclude_private and stats)
            else stats
        )
        live_smap, live_sok, live_reg, live_mounts_ok, has_non_public_mount = (
            _load_live_card_index_scope_guards(root)
        )
        live_streams, live_streams_ok = _load_live_streams_fail_closed(root)
        if not eff_viewer.visible or not live_sok or not live_mounts_ok or not live_streams_ok:
            return {
                "matches": [],
                "truncated": False,
                "indexed_cards": 0,
                "skipped_invalid": 0,
                "refresh": safe_stats,
            }
        check_live_guards = (
            bool(live_smap) or has_non_public_mount or _has_non_public_stream_floor(live_streams)
        )
        eff_epic_scope_fn, eff_card_scope_fn = _make_live_index_scope_resolvers(
            root, live_smap, live_reg, has_non_public_mount, configured_streams=live_streams
        )

        def _count_live_visible(table: str, *, include_epic: bool) -> int:
            if not check_live_guards:
                return int(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {cnt_sc_sql}", cnt_sc_params).fetchone()[0])
            sel_cols = "epic_dir, path, scope_id" if include_epic else "path, scope_id"
            cur_cnt = conn.execute(f"SELECT {sel_cols} FROM {table} WHERE {cnt_sc_sql}", cnt_sc_params)
            total = 0
            while True:
                batch = cur_cnt.fetchmany(512)
                if not batch:
                    break
                for crow in batch:
                    c_sc = eff_card_scope_fn(
                        str(crow["path"] or ""),
                        str(crow["epic_dir"] or "") if include_epic else "",
                        str(crow["scope_id"] or cns_storage.SCOPE_LOCAL_PRIVATE),
                    )
                    if c_sc is not None and eff_viewer.can_see(c_sc):
                        total += 1
            return total

        card_db_scopes = _collect_distinct_table_scopes(conn, "card_index")
        if eff_viewer.visible and _scopes_require_shard_isolation(card_db_scopes, eff_viewer):
            shards_mod = _load_recall_shards_module()
            allow_disk_s, mode_s, _reg_s = _resolve_repo_shard_disk_policy(root, registry=live_reg)
            auto_card_provider = open_recall_shard_provider(
                root,
                allow_plaintext_disk_index=allow_disk_s,
                default_mode=mode_s,
                unlocked_scopes=sorted(eff_viewer.visible),
            )
            try:
                vis_sorted = sorted(eff_viewer.visible)
                _sync_visible_card_scopes_to_shard_provider(
                    conn,
                    auto_card_provider,
                    vis_sorted,
                    card_scope_fn=eff_card_scope_fn if check_live_guards else None,
                    epic_scope_fn=eff_epic_scope_fn if check_live_guards else None,
                )
                sh_clauses, sh_params = _card_filter_sql(
                    epic=epic,
                    stream=stream,
                    statuses=statuses,
                    kind=kind,
                    severity=sev,
                    tag=tag,
                    owner=owner,
                    fast_filed=bool(fast_filed),
                    exclude_private=eff_exclude_private,
                    viewer=None,
                    min_updated_epoch=min_updated_epoch,
                )
                fused_cards: dict[str, tuple[float, float, int, str, int, str, dict[str, Any]]] = {}
                total_indexed = 0
                visible_unlocked = shards_mod._visible_unlocked_shards(auto_card_provider, eff_viewer)
                fetch_cap = max(eff_limit * 4, 100)
                for sc in visible_unlocked:
                    sconn = auto_card_provider.open_shard(sc)
                    if check_live_guards:
                        sc_cur_cnt = sconn.execute(
                            "SELECT epic_dir, path, scope_id FROM card_index WHERE scope_id = ?",
                            (sc,),
                        )
                        while True:
                            cbatch = sc_cur_cnt.fetchmany(512)
                            if not cbatch:
                                break
                            for cr_c in cbatch:
                                c_eff_sc = eff_card_scope_fn(
                                    str(cr_c["path"] or ""),
                                    str(cr_c["epic_dir"] or ""),
                                    sc,
                                )
                                if c_eff_sc is not None and eff_viewer.can_see(c_eff_sc):
                                    total_indexed += 1
                    else:
                        total_indexed += int(
                            sconn.execute("SELECT COUNT(*) FROM card_index WHERE scope_id = ?", (sc,)).fetchone()[0]
                        )
                    per_clauses = ["c.scope_id = ?", *sh_clauses]
                    per_params: list[Any] = [sc, *sh_params]
                    per_where = " AND ".join(per_clauses)
                    target_cap = fetch_cap if match_expr else (eff_limit + 1)
                    if match_expr:
                        shards_mod.ensure_card_fts_ready(sconn)
                        fts_mode = shards_mod._get_meta(sconn, "fts_mode", "fts5")
                        if fts_mode == "fts5":
                            sc_sql = (
                                f"SELECT c.*, bm25(card_fts) AS raw_bm25, "
                                f"{_CARD_EFF_EPOCH_SQL} AS eff_ts "
                                f"FROM card_fts JOIN card_index c ON c.rid = card_fts.rowid "
                                f"WHERE card_fts MATCH ? AND {per_where} "
                                f"ORDER BY (bm25(card_fts) * {_CARD_PROVENANCE_MULT_SQL}) ASC, "
                                f"{_CARD_SEVERITY_ORDER_SQL}, c.epic_dir, c.ord"
                                + ("" if check_live_guards else " LIMIT ?")
                            )
                            sc_exec_params: list[Any] = [match_expr, *per_params]
                            if not check_live_guards:
                                sc_exec_params.append(fetch_cap)
                        else:
                            plain_toks = [t.strip('"').rstrip("*").lower() for t in match_expr.split(" AND ") if t.strip()]
                            like_sql = " AND ".join(
                                "(LOWER(c.title) LIKE ? OR LOWER(c.body) LIKE ? OR LOWER(c.tokens_meta) LIKE ?)"
                                for _ in plain_toks
                            )
                            lparams: list[Any] = []
                            for tok in plain_toks:
                                pat = f"%{tok}%"
                                lparams.extend([pat, pat, pat])
                            sc_sql = (
                                f"SELECT c.*, -1.0 AS raw_bm25, {_CARD_EFF_EPOCH_SQL} AS eff_ts "
                                f"FROM card_index c WHERE {per_where} AND {like_sql} "
                                f"ORDER BY {_CARD_SEVERITY_ORDER_SQL}, c.epic_dir, c.ord"
                                + ("" if check_live_guards else " LIMIT ?")
                            )
                            sc_exec_params = [*per_params, *lparams]
                            if not check_live_guards:
                                sc_exec_params.append(fetch_cap)
                    else:
                        order_sql = (
                            f"{_CARD_EFF_EPOCH_SQL} DESC, {_CARD_SEVERITY_ORDER_SQL}, c.epic_dir, c.ord, c.card_id"
                            if min_updated_epoch is not None
                            else f"{_CARD_SEVERITY_ORDER_SQL}, c.epic_dir, c.ord, c.card_id"
                        )
                        sc_sql = (
                            f"SELECT c.*, 0.0 AS raw_bm25, {_CARD_EFF_EPOCH_SQL} AS eff_ts "
                            f"FROM card_index c WHERE {per_where} ORDER BY {order_sql}"
                            + ("" if check_live_guards else " LIMIT ?")
                        )
                        sc_exec_params = list(per_params)
                        if not check_live_guards:
                            sc_exec_params.append(eff_limit + 1)

                    sc_cur = sconn.execute(sc_sql, sc_exec_params)
                    kept_sc_rows: list[tuple[sqlite3.Row, str]] = []
                    while len(kept_sc_rows) < target_cap:
                        batch = sc_cur.fetchmany(256)
                        if not batch:
                            break
                        for r in batch:
                            eff_r_sc = (
                                eff_card_scope_fn(str(r["path"] or ""), str(r["epic_dir"] or ""), sc)
                                if check_live_guards
                                else sc
                            )
                            if eff_r_sc is None or not eff_viewer.can_see(eff_r_sc):
                                continue
                            kept_sc_rows.append((r, eff_r_sc))
                            if len(kept_sc_rows) >= target_cap:
                                break

                    for rank_idx, (r, eff_r_sc) in enumerate(kept_sc_rows, start=1):
                        item = _card_row_to_match(r)
                        item["scope_id"] = eff_r_sc
                        if eff_r_sc != cns_storage.SCOPE_PUBLIC:
                            item["private"] = True
                        uid_key = str(item["uid"] or item["path"])
                        prov_mult = provenance_tier_multiplier(r["provenance_tier"])
                        rrf_sc = (1.0 / float(DEFAULT_RRF_K + rank_idx)) * prov_mult if match_expr else 0.0
                        if match_expr:
                            item["score"] = round(rrf_sc, 6)
                        prev = fused_cards.get(uid_key)
                        sort_tuple = (
                            float(item.get("score") or 0.0) if match_expr else 0.0,
                            float(r["eff_ts"]),
                            sev_rank_map.get(str(r["severity"]), 4),
                            str(r["epic_dir"]),
                            int(r["ord"]),
                            str(r["card_id"]),
                            item,
                        )
                        if prev is None:
                            fused_cards[uid_key] = sort_tuple
                        elif match_expr:
                            combined = round(prev[0] + rrf_sc, 6)
                            prev[6]["score"] = combined
                            fused_cards[uid_key] = (combined, *prev[1:])

                ordered = sorted(
                    fused_cards.values(),
                    key=lambda t: (-t[0], -t[1], t[2], t[3], t[4], t[5]),
                )
                truncated = len(ordered) > eff_limit
                matches = [t[6] for t in ordered[:eff_limit]]
                skipped = _count_live_visible("card_index_skipped", include_epic=False)
                return {
                    "matches": matches,
                    "truncated": truncated,
                    "indexed_cards": total_indexed,
                    "skipped_invalid": skipped,
                    "refresh": safe_stats,
                }
            finally:
                auto_card_provider.close_all()

        rows: list[tuple[float, sqlite3.Row, str]] = []
        if not eff_viewer.visible:
            rows = []
        elif match_expr:
            can_see_pub = eff_viewer.can_see(cns_storage.SCOPE_PUBLIC)
            can_see_non_pub = any(s != cns_storage.SCOPE_PUBLIC for s in eff_viewer.visible)
            tables = [t for t, ok in (("card_fts_public", can_see_pub), ("card_fts_private", can_see_non_pub)) if ok]
            fetch_cap = max(eff_limit * 4, 100)
            for tbl in tables:
                sql = (
                    f"SELECT c.*, bm25({tbl}) AS raw_bm25, "
                    f"{_CARD_EFF_EPOCH_SQL} AS eff_ts "
                    f"FROM {tbl} "
                    f"JOIN card_index c ON c.rid = {tbl}.rowid "
                    f"WHERE {tbl} MATCH ?{where_sql} "
                    f"ORDER BY (bm25({tbl}) * {_CARD_PROVENANCE_MULT_SQL}) ASC, "
                    f"{_CARD_SEVERITY_ORDER_SQL}, c.epic_dir, c.ord"
                    + ("" if check_live_guards else " LIMIT ?")
                )
                exec_params: list[Any] = [match_expr, *params]
                if not check_live_guards:
                    exec_params.append(fetch_cap)
                cur = conn.execute(sql, exec_params)
                kept_tbl = 0
                while kept_tbl < fetch_cap:
                    batch = cur.fetchmany(256)
                    if not batch:
                        break
                    for r in batch:
                        raw_sc = str(r["scope_id"] or cns_storage.SCOPE_LOCAL_PRIVATE)
                        eff_r_sc = (
                            eff_card_scope_fn(str(r["path"] or ""), str(r["epic_dir"] or ""), raw_sc)
                            if check_live_guards
                            else raw_sc
                        )
                        if eff_r_sc is None or not eff_viewer.can_see(eff_r_sc):
                            continue
                        raw_bm25 = float(r["raw_bm25"])
                        prov_mult = provenance_tier_multiplier(r["provenance_tier"])
                        weighted = max(1e-4, -raw_bm25) * prov_mult
                        rows.append((weighted, r, eff_r_sc))
                        kept_tbl += 1
                        if kept_tbl >= fetch_cap:
                            break
            rows.sort(
                key=lambda item: (
                    -item[0],
                    -float(item[1]["eff_ts"]),
                    sev_rank_map.get(str(item[1]["severity"]), 4),
                    str(item[1]["epic_dir"]),
                    int(item[1]["ord"]),
                    str(item[1]["card_id"]),
                )
            )
        else:
            order_sql = (
                f"{_CARD_EFF_EPOCH_SQL} DESC, {_CARD_SEVERITY_ORDER_SQL}, c.epic_dir, c.ord, c.card_id"
                if min_updated_epoch is not None
                else f"{_CARD_SEVERITY_ORDER_SQL}, c.epic_dir, c.ord, c.card_id"
            )
            sql = (
                f"SELECT c.* FROM card_index c WHERE 1=1{where_sql} "
                f"ORDER BY {order_sql}"
                + ("" if check_live_guards else " LIMIT ?")
            )
            exec_params = list(params)
            if not check_live_guards:
                exec_params.append(eff_limit + 1)
            cur = conn.execute(sql, exec_params)
            while len(rows) <= eff_limit:
                batch = cur.fetchmany(256)
                if not batch:
                    break
                for r in batch:
                    raw_sc = str(r["scope_id"] or cns_storage.SCOPE_LOCAL_PRIVATE)
                    eff_r_sc = (
                        eff_card_scope_fn(str(r["path"] or ""), str(r["epic_dir"] or ""), raw_sc)
                        if check_live_guards
                        else raw_sc
                    )
                    if eff_r_sc is None or not eff_viewer.can_see(eff_r_sc):
                        continue
                    rows.append((0.0, r, eff_r_sc))
                    if len(rows) > eff_limit:
                        break
        truncated = len(rows) > eff_limit
        matches = []
        for score, r, eff_r_sc in rows[:eff_limit]:
            item = _card_row_to_match(r)
            item["scope_id"] = eff_r_sc
            if eff_r_sc != cns_storage.SCOPE_PUBLIC:
                item["private"] = True
            if match_expr:
                item["score"] = round(score, 6)
            matches.append(item)
        indexed_cards_n = _count_live_visible("card_index", include_epic=True)
        skipped = _count_live_visible("card_index_skipped", include_epic=False)
        return {
            "matches": matches,
            "truncated": truncated,
            "indexed_cards": indexed_cards_n,
            "skipped_invalid": skipped,
            "refresh": safe_stats,
        }

    out, mode, reason = _with_card_index(root, _op)
    out.update(
        {
            "repo": str(root),
            "query": str(query or ""),
            "filters": {
                "epic": epic,
                "stream": stream,
                "status": statuses,
                "kind": kind,
                "severity": sev,
                "tag": tag,
                "owner": owner,
                "fast_filed": bool(fast_filed),
                "exclude_private": bool(eff_exclude_private),
                "visible_scopes": sorted(eff_viewer.visible),
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                "since": since_clean,
                "touched_today": bool(touched_today),
            },
            "limit": eff_limit,
            "index_mode": mode,
            "fallback_reason": reason,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }
    )
    return out


def get_today_activity(
    repo_root: Path | str,
    *,
    since: str | None = None,
    epic: str | None = None,
    stream: str | None = None,
    exclude_private: bool | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    scopes: Sequence[str] | str | None = None,
    limit: int = 50,
    refresh: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Return fast grouped daily activity (``claimed_active``, ``completed_today``, ``updated_or_filed_today``).

    Defaults to midnight ``America/New_York`` ET when ``since`` is omitted, and enforces
    strict ``ViewerContext`` / ``PRIV-06`` parameterized ``scope_id`` filtering.
    """
    started = time.perf_counter()
    root = _resolve_repo_root(repo_root)
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_exclude_private = eff_viewer.is_static_export or eff_viewer.visible.issubset({cns_storage.SCOPE_PUBLIC})
    eff_limit = max(1, int(limit))
    since_clean = str(since).strip() if since is not None and str(since).strip() else None
    cutoff_epoch = parse_since_cutoff_epoch(since_clean) if since_clean is not None else midnight_et_epoch()

    clauses, params = _card_filter_sql(
        epic=epic,
        stream=stream,
        statuses=None,
        kind=None,
        severity=None,
        tag=None,
        owner=None,
        fast_filed=False,
        exclude_private=eff_exclude_private,
        viewer=eff_viewer,
        min_updated_epoch=cutoff_epoch,
    )
    where_sql = (" AND " + " AND ".join(clauses)) if clauses else ""
    cnt_sc_sql, cnt_sc_params = _scope_in_sql("scope_id", eff_viewer.visible)

    def _op(conn: sqlite3.Connection, mode: str) -> dict[str, Any]:
        stats = _refresh_card_index(conn, root, mode=mode, force=force_refresh) if refresh else {}
        safe_stats = (
            {"privacy_config_changed": bool(stats.get("privacy_config_changed"))}
            if (eff_exclude_private and stats)
            else stats
        )
        live_smap, live_sok, live_reg, live_mounts_ok, has_non_public_mount = (
            _load_live_card_index_scope_guards(root)
        )
        live_streams, live_streams_ok = _load_live_streams_fail_closed(root)
        if not eff_viewer.visible or not live_sok or not live_mounts_ok or not live_streams_ok:
            return {
                "items": [],
                "claimed_active": [],
                "completed_today": [],
                "updated_or_filed_today": [],
                "groups": {
                    "claimed_active": [],
                    "completed_today": [],
                    "updated_or_filed_today": [],
                },
                "counts": {
                    "claimed_active": 0,
                    "completed_today": 0,
                    "updated_or_filed_today": 0,
                    "total": 0,
                },
                "total_count": 0,
                "truncated": False,
                "indexed_cards": 0,
                "refresh": safe_stats,
            }
        check_live_guards = (
            bool(live_smap) or has_non_public_mount or _has_non_public_stream_floor(live_streams)
        )
        _eff_epic_scope_fn, eff_card_scope_fn = _make_live_index_scope_resolvers(
            root, live_smap, live_reg, has_non_public_mount, configured_streams=live_streams
        )
        sql = (
            f"SELECT c.* FROM card_index c WHERE 1=1{where_sql} "
            f"ORDER BY {_CARD_EFF_EPOCH_SQL} DESC, {_CARD_SEVERITY_ORDER_SQL}, c.epic_dir, c.ord, c.card_id"
            + ("" if check_live_guards else " LIMIT ?")
        )
        exec_params = list(params)
        if not check_live_guards:
            exec_params.append(eff_limit + 1)
        kept: list[tuple[sqlite3.Row, str]] = []
        cur = conn.execute(sql, exec_params)
        while len(kept) <= eff_limit:
            batch = cur.fetchmany(256)
            if not batch:
                break
            for r in batch:
                raw_sc = str(r["scope_id"] or cns_storage.SCOPE_LOCAL_PRIVATE)
                eff_r_sc = (
                    eff_card_scope_fn(str(r["path"] or ""), str(r["epic_dir"] or ""), raw_sc)
                    if check_live_guards
                    else raw_sc
                )
                if eff_r_sc is None or not eff_viewer.can_see(eff_r_sc):
                    continue
                kept.append((r, eff_r_sc))
                if len(kept) > eff_limit:
                    break
        truncated = len(kept) > eff_limit
        items: list[dict[str, Any]] = []
        for r, eff_r_sc in kept[:eff_limit]:
            item = _card_row_to_match(r)
            item["scope_id"] = eff_r_sc
            if eff_r_sc != cns_storage.SCOPE_PUBLIC:
                item["private"] = True
            items.append(item)
        claimed_active: list[dict[str, Any]] = []
        completed_today: list[dict[str, Any]] = []
        updated_or_filed_today: list[dict[str, Any]] = []
        for item in items:
            st = str(item.get("status") or "").strip().lower()
            if st in ("done", "complete", "shipped"):
                completed_today.append(item)
            elif st in ("in_progress", "todo", "blocked") and (
                bool(item.get("claimed_by")) or st == "in_progress"
            ):
                claimed_active.append(item)
            else:
                updated_or_filed_today.append(item)
        if check_live_guards:
            indexed_cards_n = 0
            cur_cnt = conn.execute(
                f"SELECT epic_dir, path, scope_id FROM card_index WHERE {cnt_sc_sql}",
                cnt_sc_params,
            )
            while True:
                batch = cur_cnt.fetchmany(512)
                if not batch:
                    break
                for crow in batch:
                    c_sc = eff_card_scope_fn(
                        str(crow["path"] or ""),
                        str(crow["epic_dir"] or ""),
                        str(crow["scope_id"] or cns_storage.SCOPE_LOCAL_PRIVATE),
                    )
                    if c_sc is not None and eff_viewer.can_see(c_sc):
                        indexed_cards_n += 1
        else:
            count_sql = f"SELECT COUNT(*) FROM card_index WHERE {cnt_sc_sql}"
            indexed_cards_n = int(conn.execute(count_sql, cnt_sc_params).fetchone()[0])
        return {
            "items": items,
            "claimed_active": claimed_active,
            "completed_today": completed_today,
            "updated_or_filed_today": updated_or_filed_today,
            "groups": {
                "claimed_active": claimed_active,
                "completed_today": completed_today,
                "updated_or_filed_today": updated_or_filed_today,
            },
            "counts": {
                "claimed_active": len(claimed_active),
                "completed_today": len(completed_today),
                "updated_or_filed_today": len(updated_or_filed_today),
                "total": len(items),
            },
            "total_count": len(items),
            "truncated": truncated,
            "indexed_cards": indexed_cards_n,
            "refresh": safe_stats,
        }

    out, mode, reason = _with_card_index(root, _op)
    out.update(
        {
            "ok": True,
            "repo": str(root),
            "since": since_clean,
            "cutoff_epoch": cutoff_epoch,
            "timezone": "America/New_York",
            "filters": {
                "since": since_clean,
                "epic": epic,
                "stream": stream,
                "exclude_private": bool(eff_exclude_private),
                "visible_scopes": sorted(eff_viewer.visible),
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            },
            "limit": eff_limit,
            "index_mode": mode,
            "fallback_reason": reason,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }
    )
    return out


def format_today_activity_text(result: dict[str, Any]) -> str:
    """Scannable CLI formatter for ``cns today`` / ``get_today_activity()``."""
    counts = result.get("counts") or {}
    since_lbl = f"since={result['since']}" if result.get("since") else "since=midnight ET"
    head = (
        f"cns today ({since_lbl}): {int(counts.get('total', 0))} card(s) "
        f"[claimed_active={int(counts.get('claimed_active', 0))}, "
        f"completed={int(counts.get('completed_today', 0))}, "
        f"updated_or_filed={int(counts.get('updated_or_filed_today', 0))}] "
        f"· {result.get('elapsed_ms', 0)} ms · index: {result.get('index_mode', 'disk')}"
    )
    lines = [head]
    sections = (
        ("Claimed / Active", result.get("claimed_active") or []),
        ("Completed Today", result.get("completed_today") or []),
        ("Updated / Filed Today", result.get("updated_or_filed_today") or []),
    )
    for label, rows in sections:
        lines.append("")
        lines.append(f"## {label}")
        if not rows:
            lines.append("- (none)")
            continue
        for m in rows:
            uid = _clip_cell(m.get("uid"), 34)
            st = _clip_cell(m.get("status"), 12)
            who = _clip_cell(m.get("claimed_by") or m.get("author") or m.get("agent") or m.get("owner") or "-", 14)
            tier = _clip_cell(m.get("provenance_tier") or "unverified_claim", 20)
            title = _clip_cell(m.get("title"), 60)
            lines.append(f"- {uid} ({st}, {who}, {tier}): {title}")
    lines.extend(_index_footer(result))
    return "\n".join(lines)


def list_epics_index(
    repo_root: Path | str,
    *,
    status: str | None = None,
    exclude_private: bool | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    scopes: Sequence[str] | str | None = None,
    include_complete: bool = False,
    refresh: bool = True,
    force_refresh: bool = False,
    shard_provider: Any = None,
) -> dict[str, Any]:
    """Compact repo map: every indexed epic with status, visible-scope open/total counts, and title.

    Complete/superseded epics are hidden unless ``include_complete=True``; ``status`` filters by exact epic
    status (comma-separated list allowed) and implies ``include_complete`` for the statuses it names.
    Counts include ONLY cards whose ``scope_id`` is visible to ``viewer`` (zero hidden-card cardinality leak).
    """
    started = time.perf_counter()
    root = _resolve_repo_root(repo_root)
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_exclude_private = eff_viewer.is_static_export or eff_viewer.visible.issubset({cns_storage.SCOPE_PUBLIC})
    wanted = [s for s in re.split(r"[,\s]+", str(status or "").strip().lower()) if s]

    if shard_provider is not None:
        shards_mod = _load_recall_shards_module()
        sh_ep = shards_mod.aggregate_epic_index(
            shard_provider,
            eff_viewer,
            status=status,
            include_complete=bool(include_complete),
        )
        return {
            "epics": sh_ep["epics"],
            "indexed_cards": sh_ep["indexed_cards"],
            "indexed_epics": sh_ep["indexed_epics"],
            "refresh": {},
            "repo": str(root),
            "filters": {
                "status": wanted or None,
                "exclude_private": bool(eff_exclude_private),
                "visible_scopes": list((sh_ep.get("meta") or {}).get("visible_scopes") or sorted(eff_viewer.visible)),
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                "include_complete": bool(include_complete),
            },
            "index_mode": getattr(shard_provider, "default_mode", "disk"),
            "fallback_reason": None,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "meta": sh_ep.get("meta") or {},
        }

    def _op(conn: sqlite3.Connection, mode: str) -> dict[str, Any]:
        stats = _refresh_card_index(conn, root, mode=mode, force=force_refresh) if refresh else {}
        sc_sql, sc_params = _scope_in_sql("scope_id", eff_viewer.visible)
        clauses: list[str] = [sc_sql]
        params: list[Any] = list(sc_params)
        if wanted:
            clauses.append(f"lower(status) IN ({', '.join('?' for _ in wanted)})")
            params.extend(wanted)
        elif not include_complete:
            closed = sorted(EPIC_CLOSED_STATUSES)
            clauses.append(f"lower(status) NOT IN ({', '.join('?' for _ in closed)})")
            params.extend(closed)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        live_smap, live_sok, live_reg, live_mounts_ok, has_non_public_mount = (
            _load_live_card_index_scope_guards(root)
        )
        live_streams, live_streams_ok = _load_live_streams_fail_closed(root)
        safe_stats = (
            {"privacy_config_changed": bool(stats.get("privacy_config_changed"))}
            if (eff_exclude_private and stats)
            else stats
        )
        if not eff_viewer.visible or not live_sok or not live_mounts_ok or not live_streams_ok:
            return {
                "epics": [],
                "indexed_cards": 0,
                "indexed_epics": 0,
                "refresh": safe_stats,
            }
        check_live_sidecar = (
            bool(live_smap) or has_non_public_mount or _has_non_public_stream_floor(live_streams)
        )
        eff_epic_scope_fn, eff_card_scope_fn = _make_live_index_scope_resolvers(
            root, live_smap, live_reg, has_non_public_mount, configured_streams=live_streams
        )
        vis_counts: dict[str, dict[str, int]] = {}
        indexed_cards_n = 0
        if check_live_sidecar:
            for cr in conn.execute(
                f"SELECT epic_dir, path, status, scope_id FROM card_index WHERE {sc_sql}",
                sc_params,
            ).fetchall():
                c_sc = eff_card_scope_fn(
                    str(cr["path"] or ""),
                    str(cr["epic_dir"] or ""),
                    str(cr["scope_id"] or cns_storage.SCOPE_LOCAL_PRIVATE),
                )
                if c_sc is None or not eff_viewer.can_see(c_sc):
                    continue
                indexed_cards_n += 1
                ed = str(cr["epic_dir"])
                st_key = str(cr["status"]).lower()
                bucket = vis_counts.setdefault(ed, {"todo": 0, "in_progress": 0, "blocked": 0, "done": 0, "total": 0})
                bucket["total"] += 1
                if st_key in bucket:
                    bucket[st_key] += 1
        else:
            for cr in conn.execute(
                f"SELECT epic_dir, status, COUNT(*) AS cnt FROM card_index WHERE {sc_sql} GROUP BY epic_dir, status",
                sc_params,
            ).fetchall():
                ed = str(cr["epic_dir"])
                st_key = str(cr["status"]).lower()
                cnt = int(cr["cnt"])
                indexed_cards_n += cnt
                bucket = vis_counts.setdefault(ed, {"todo": 0, "in_progress": 0, "blocked": 0, "done": 0, "total": 0})
                bucket["total"] += cnt
                if st_key in bucket:
                    bucket[st_key] += cnt
        epics = []
        for r in conn.execute(f"SELECT * FROM epic_index{where} ORDER BY epic_dir", params).fetchall():
            ed = str(r["epic_dir"])
            row_sc = (
                str(r["scope_id"])
                if "scope_id" in set(r.keys())
                else ("local_private" if bool(r["is_private"]) else "public")
            )
            eff_ep_sc = row_sc
            if check_live_sidecar:
                eff_ep_sc = eff_epic_scope_fn(ed, row_sc)
                if eff_ep_sc is None or not eff_viewer.can_see(eff_ep_sc):
                    continue
            b = vis_counts.get(ed, {"todo": 0, "in_progress": 0, "blocked": 0, "done": 0, "total": 0})
            todo_n = b["todo"]
            ip_n = b["in_progress"]
            blk_n = b["blocked"]
            done_n = b["done"]
            tot_n = b["total"]
            open_n = todo_n + ip_n + blk_n
            epics.append(
                {
                    "epic_id": str(r["epic_id"]),
                    "epic_dir": ed,
                    "title": str(r["title"]),
                    "status": str(r["status"]),
                    "private": bool(r["is_private"]) or (eff_ep_sc != cns_storage.SCOPE_PUBLIC),
                    "scope_id": eff_ep_sc,
                    "stream_kind": str(r["stream_kind"]),
                    "stream_id": str(r["stream_id"]),
                    "open": open_n,
                    "todo": todo_n,
                    "in_progress": ip_n,
                    "blocked": blk_n,
                    "done": done_n,
                    "total": tot_n,
                }
            )
        if check_live_sidecar:
            indexed_epics_n = 0
            for er in conn.execute(
                f"SELECT epic_dir, scope_id FROM epic_index WHERE {sc_sql}",
                sc_params,
            ).fetchall():
                eff_er_sc = eff_epic_scope_fn(
                    str(er["epic_dir"] or ""),
                    str(er["scope_id"] or cns_storage.SCOPE_LOCAL_PRIVATE),
                )
                if eff_er_sc is not None and eff_viewer.can_see(eff_er_sc):
                    indexed_epics_n += 1
        else:
            epic_count_sql = f"SELECT COUNT(*) FROM epic_index WHERE {sc_sql}"
            indexed_epics_n = int(conn.execute(epic_count_sql, sc_params).fetchone()[0])
        return {
            "epics": epics,
            "indexed_cards": indexed_cards_n,
            "indexed_epics": indexed_epics_n,
            "refresh": safe_stats,
        }

    out, mode, reason = _with_card_index(root, _op)
    out.update(
        {
            "repo": str(root),
            "filters": {
                "status": wanted or None,
                "exclude_private": bool(eff_exclude_private),
                "visible_scopes": sorted(eff_viewer.visible),
                "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
                "include_complete": bool(include_complete),
            },
            "index_mode": mode,
            "fallback_reason": reason,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }
    )
    return out


def _clip_cell(text: Any, width: int) -> str:
    clean = " ".join(cns_security.sanitize_untrusted_text(str(text or "")).split())
    return clean if len(clean) <= width else clean[: max(1, width - 3)].rstrip() + "..."


def _index_footer(result: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if result.get("fallback_reason"):
        lines.append(
            f"note: .cns-local not writable; used in-memory index ({_clip_cell(result['fallback_reason'], 120)})"
        )
    if result.get("skipped_invalid"):
        lines.append(f"note: {result['skipped_invalid']} card file(s) with invalid front matter were not indexed")
    return lines


def format_card_search_text(result: dict[str, Any]) -> str:
    """Scannable one-line-per-card table for ``epic.py find``."""
    matches = result.get("matches") or []
    head = (
        f"cns find: {len(matches)} match(es){' (truncated)' if result.get('truncated') else ''} "
        f"of {result.get('indexed_cards', 0)} indexed cards · {result.get('elapsed_ms', 0)} ms · "
        f"index: {result.get('index_mode', 'disk')}"
    )
    if not matches:
        return "\n".join([head, *_index_footer(result)])
    header = ("UID", "STATUS", "SEV", "KIND", "OWNER", "TITLE", "PATH")
    rows = []
    for m in matches:
        flags = (" [fast-filed]" if m.get("fast_filed") else "") + (" [private]" if m.get("private") else "")
        rows.append(
            (
                _clip_cell(m["uid"], 34),
                _clip_cell(m["status"], 11),
                _clip_cell(m["severity"] or "-", 3),
                _clip_cell(m["kind"] or "-", 7),
                _clip_cell(m["agent"] or m["owner"] or "-", 14),
                _clip_cell(m["title"], 56) + flags,
                _clip_cell(m["path"], 120),
            )
        )
    widths = [max(len(header[i]), *(len(r[i]) for r in rows)) for i in range(len(header) - 1)]

    def _fmt(cells: tuple[str, ...]) -> str:
        return "  ".join(cells[i].ljust(widths[i]) for i in range(len(widths))) + "  " + cells[-1]

    return "\n".join([head, _fmt(header), *(_fmt(r) for r in rows), *_index_footer(result)])


def format_epic_index_text(result: dict[str, Any]) -> str:
    """Scannable repo map for ``epic.py find --epics``."""
    epics = result.get("epics") or []
    head = (
        f"cns find --epics: {len(epics)} epic(s) · {result.get('indexed_cards', 0)} indexed cards · "
        f"{result.get('elapsed_ms', 0)} ms · index: {result.get('index_mode', 'disk')}"
    )
    if not epics:
        return "\n".join([head, *_index_footer(result)])
    header = ("EPIC", "STATUS", "OPEN/TOTAL", "DIR", "TITLE")
    rows = []
    for e in epics:
        flag = " [private]" if e.get("private") else ""
        rows.append(
            (
                _clip_cell(e["epic_id"], 24),
                _clip_cell(e["status"], 12),
                f"{e['open']}/{e['total']}",
                _clip_cell(e["epic_dir"], 60),
                _clip_cell(e["title"], 70) + flag,
            )
        )
    widths = [max(len(header[i]), *(len(r[i]) for r in rows)) for i in range(len(header) - 1)]

    def _fmt(cells: tuple[str, ...]) -> str:
        return "  ".join(cells[i].ljust(widths[i]) for i in range(len(widths))) + "  " + cells[-1]

    return "\n".join([head, _fmt(header), *(_fmt(r) for r in rows), *_index_footer(result)])


# ---------------------------------------------------------------------------
# Opt-In Observational Memory Consolidation (EPIC_069_A2A S2-02)
# ---------------------------------------------------------------------------

DEFAULT_CONSOLIDATE_ENABLED: bool = False
DEFAULT_CONSOLIDATE_AFTER_DAYS: float = 14.0
DEFAULT_CONSOLIDATION_MODE: str = "extractive"
DEFAULT_CONSOLIDATION_PRUNE_THRESHOLD: float = 0.35
DEFAULT_CONSOLIDATION_MAX_DIGEST_ITEMS: int = 64
CONSOLIDATION_MODES: tuple[str, ...] = ("extractive", "triage_model")
OBSERVATIONAL_DIGEST_PREFIX: str = ".cns-local/observational_memory"
_NEGATIVE_MEMORY_HEADING_RE = re.compile(
    r"^##\s+Prior Attempt Summary \(Do Not Repeat\)\s*$",
    re.IGNORECASE,
)
_H2_HEADING_RE = re.compile(r"^##(?!#)\s+")
_HIGH_UTILITY_BOARD_KINDS: frozenset[str] = frozenset({
    "escalation",
    "decision",
    "finding",
    "blocker",
    "handoff",
    "review",
    "bug",
    "alert",
})
_CONSOLIDATION_IDENTIFIER_RE = re.compile(
    r"(?:\bDEC-\d{4}-\d+|\bDEC-[A-Za-z0-9_-]+|\bEPIC_\d+[A-Za-z0-9_]*|`[^`\n]{2,}`)",
    re.IGNORECASE,
)
_EXCLUDED_CONSOLIDATION_FILENAMES: frozenset[str] = frozenset({
    "DECISIONS.md",
    "verify.log",
})


def _is_protected_consolidation_path(rel_or_name: str) -> bool:
    """Return True for immutable governance/verification paths never mutated or ingested as aged chaff."""
    norm = str(rel_or_name or "").replace("\\", "/")
    base = norm.rsplit("/", 1)[-1]
    if base in _EXCLUDED_CONSOLIDATION_FILENAMES:
        return True
    if _VERIFY_RECEIPT_NAME_RE.search(norm):
        return True
    parts = norm.split("/")
    if "evidence" in parts and base.lower().endswith((".log", ".json", ".txt", ".md")):
        return True
    return False


def _read_repo_text_via_store(store: Any, rel_posix: str) -> str | None:
    """Read a repo-relative UTF-8 text file through ``GitPlainStore`` (zero raw IO)."""
    try:
        caps = store.capabilities()
        ref = cns_storage.ObjRef(
            backend=caps.backend_id,
            mount=getattr(store, "mount_id", None) or cns_storage.DEFAULT_MOUNT,
            logical_key=rel_posix,
        )
        res = store.read(ref, viewer=cns_storage.ViewerContext.local_cli())
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(res, cns_storage.Readable):
        return None
    try:
        return res.as_text()
    except UnicodeDecodeError:
        return None


def load_consolidation_config(repo_root: Path | str) -> dict[str, Any]:
    """Load opt-in observational memory consolidation config (default OFF on Tier 0).

    Reads optional ``recall:`` settings from ``cns_repo_config.yaml`` (via
    ``GitPlainStore``) and overrides with ``.cns-local/recall.yaml`` when present.
    """
    root = _resolve_repo_root(repo_root)
    cfg: dict[str, Any] = {
        "enabled": DEFAULT_CONSOLIDATE_ENABLED,
        "after_days": DEFAULT_CONSOLIDATE_AFTER_DAYS,
        "mode": DEFAULT_CONSOLIDATION_MODE,
        "prune_decay_threshold": DEFAULT_CONSOLIDATION_PRUNE_THRESHOLD,
        "max_digest_items": DEFAULT_CONSOLIDATION_MAX_DIGEST_ITEMS,
        "triage_model": "",
    }

    def _apply_section(section: Any) -> None:
        if not isinstance(section, Mapping):
            return
        if "consolidate" in section:
            raw_c = section["consolidate"]
            if isinstance(raw_c, bool):
                cfg["enabled"] = raw_c
            elif isinstance(raw_c, Mapping):
                if "enabled" in raw_c and raw_c["enabled"] is not None:
                    cfg["enabled"] = bool(raw_c["enabled"])
                if raw_c.get("after_days") is not None:
                    cfg["after_days"] = max(0.0, float(raw_c["after_days"]))
                if raw_c.get("mode"):
                    m_val = str(raw_c["mode"]).strip().lower()
                    if m_val in CONSOLIDATION_MODES:
                        cfg["mode"] = m_val
                if raw_c.get("prune_decay_threshold") is not None:
                    cfg["prune_decay_threshold"] = max(0.0, min(1.0, float(raw_c["prune_decay_threshold"])))
                if raw_c.get("max_digest_items") is not None:
                    cfg["max_digest_items"] = max(1, int(raw_c["max_digest_items"]))
                if raw_c.get("triage_model") is not None:
                    cfg["triage_model"] = str(raw_c["triage_model"]).strip()
        if section.get("consolidate_after_days") is not None:
            cfg["after_days"] = max(0.0, float(section["consolidate_after_days"]))
        if section.get("consolidate_mode"):
            m_val = str(section["consolidate_mode"]).strip().lower()
            if m_val in CONSOLIDATION_MODES:
                cfg["mode"] = m_val
        if section.get("consolidate_prune_decay_threshold") is not None:
            cfg["prune_decay_threshold"] = max(0.0, min(1.0, float(section["consolidate_prune_decay_threshold"])))
        if section.get("consolidate_max_digest_items") is not None:
            cfg["max_digest_items"] = max(1, int(section["consolidate_max_digest_items"]))
        if section.get("triage_model") is not None:
            cfg["triage_model"] = str(section["triage_model"]).strip()

    try:
        import cns_storage_git as _cs_git  # noqa: PLC0415

        gp_store = _cs_git.get_git_plain_store(root)
        for rel in _CORPUS_CONFIG_RELS:
            cand = root / rel
            if cand.is_symlink() or not cand.is_file():
                continue
            raw_text = _read_repo_text_via_store(gp_store, rel)
            if not raw_text or "recall" not in raw_text:
                break
            try:
                loaded = cns_config.yaml_safe_load(raw_text)
            except Exception:  # noqa: BLE001
                break
            if isinstance(loaded, Mapping):
                _apply_section(loaded.get("recall"))
            break
    except Exception:  # noqa: BLE001
        pass

    try:
        local_cfg = _load_recall_yaml_config(root)
    except (RecallError, RecallSecurityError):
        local_cfg = {}
    if isinstance(local_cfg, Mapping):
        if "recall" in local_cfg:
            _apply_section(local_cfg.get("recall"))
        _apply_section(local_cfg)

    return cfg


def is_consolidation_enabled(repo_root: Path | str) -> bool:
    """Return True iff ``recall.consolidate`` is explicitly enabled for ``repo_root``."""
    return bool(load_consolidation_config(repo_root).get("enabled", False))


def _expand_consolidation_scope_arg(raw_scopes: Sequence[str] | str | None) -> tuple[str, ...] | None:
    """Parse ``scope_id``/``scopes`` allowing the ``private`` alias without weakening validation."""
    if raw_scopes is None:
        return None
    items: list[str] = []
    if isinstance(raw_scopes, str):
        parts = [tok.strip() for tok in raw_scopes.split(",") if tok.strip()]
    else:
        parts = []
        for elem in raw_scopes:
            parts.extend(tok.strip() for tok in str(elem).split(",") if tok.strip())
    if not parts:
        return None
    for tok in parts:
        if tok == "private":
            items.append(cns_storage.SCOPE_REPO_PRIVATE)
            items.append(cns_storage.SCOPE_LOCAL_PRIVATE)
        else:
            items.append(cns_storage.validate_scope_id(tok))
    return tuple(dict.fromkeys(items))


def _resolve_consolidation_scopes(
    *,
    viewer: cns_storage.ViewerContext | None,
    scope_id: str | None,
    scopes: Sequence[str] | str | None,
    exclude_private: bool | None,
    discovered_scopes: set[str],
) -> tuple[cns_storage.ViewerContext, tuple[str, ...]]:
    """Resolve effective viewer and exact per-scope consolidation passes (never widens clearance)."""
    req_raw: list[str] | None = None
    if scope_id is not None and str(scope_id).strip():
        req_raw = [str(scope_id).strip()]
    if scopes is not None:
        extra = _expand_consolidation_scope_arg(scopes)
        if extra is not None:
            req_raw = list(dict.fromkeys([*(req_raw or []), *extra]))
    expanded_req = _expand_consolidation_scope_arg(req_raw) if req_raw is not None else None

    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        requested_scopes=expanded_req,
        default_exclude_private=False,
    )
    if expanded_req is not None:
        target = tuple(sorted(s for s in expanded_req if eff_viewer.can_see(s)))
    else:
        target = tuple(sorted(s for s in discovered_scopes if eff_viewer.can_see(s)))
    return eff_viewer, target


def _resolve_consolidation_disk_policy(
    root: Path,
    *,
    registry: cns_storage.StoreRegistry | None,
    explicit_allow_disk: bool | None,
    target_scopes: Sequence[str],
) -> tuple[bool, cns_storage.StoreRegistry | None, str]:
    """Return ``(allow_plaintext_disk_index, registry, reason)`` failing closed on restricted mounts."""
    repo_allow, _default_mode, eff_reg = _resolve_repo_shard_disk_policy(root, registry=registry)
    allow_disk = bool(repo_allow)
    reason = "repo_policy" if not repo_allow else "tier0_default"
    if explicit_allow_disk is False:
        allow_disk = False
        reason = "caller_disallowed"
    if eff_reg is not None and allow_disk:
        target_set = set(target_scopes)
        for mid in eff_reg.list_mounts():
            try:
                mreg = eff_reg.get_mount(mid)
                caps = mreg.provider.capabilities()
                if mreg.default_scope in target_set and not getattr(caps, "allow_plaintext_disk_index", True):
                    allow_disk = False
                    reason = f"mount:{mid}:allow_plaintext_disk_index=false"
                    break
            except Exception:  # noqa: BLE001 — fail closed on mount capability error
                allow_disk = False
                reason = f"mount:{mid}:capability_error"
                break
    return allow_disk, eff_reg, reason


def _normalize_observation_text(text: str) -> str:
    collapsed = " ".join(str(text or "").split())
    return re.sub(r"[^a-z0-9]+", " ", collapsed.lower()).strip()


def _compact_excerpt(text: str, *, max_chars: int = 280) -> str:
    cleaned = " ".join(str(text or "").split()).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[: max_chars - 3].rstrip()
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0].rstrip(" ,;:-")
    return clipped + "..."


def _observation_base_utility(kind: str, *, msg_kind: str = "", text: str = "") -> float:
    if kind == "rewind_negative_memory":
        base = 0.95
    elif kind == "closed_epic":
        base = 0.85
    elif kind == "board_archive":
        base = 0.75 if msg_kind.lower() in _HIGH_UTILITY_BOARD_KINDS else 0.45
    else:
        base = 0.50
    if _CONSOLIDATION_IDENTIFIER_RE.search(text or ""):
        base = min(1.0, base + 0.08)
    if len(" ".join(str(text or "").split())) < 24:
        base = max(0.05, base - 0.15)
    return round(base, 4)


def _epic_scope_floor_for_id(
    root: Path,
    epic_id: str,
    *,
    priv_names: set[str],
    priv_dirs: set[Path],
    stream_floors: Sequence[tuple[Path, str]],
    sidecar_map: Mapping[str, str],
    registry: Any,
    policy: Mapping[str, Any],
    lattice: cns_storage.ScopeLattice,
) -> str | None:
    clean_ep = str(epic_id or "").strip()
    if not clean_ep:
        return None
    if clean_ep in priv_names:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    cand_dir = root / "specs" / clean_ep
    if cand_dir.is_dir() and not cand_dir.is_symlink():
        real_ep = Path(os.path.realpath(str(cand_dir)))
        ep_rel = f"specs/{clean_ep}"
        side_sc = _sidecar_scope_for_epic(ep_rel, sidecar_map)
        st_sc = _stream_floor_for_targets(real_ep, stream_floors)
        fm_sc = _epic_frontmatter_and_mount_scope(
            root,
            real_ep,
            registry=registry,
            policy=policy,
            stream_scope_floor=st_sc,
            sidecar_scope_floor=side_sc,
            lattice=lattice,
        )
        if real_ep in priv_dirs:
            return _clamp_many_scopes_or_none(fm_sc, cns_storage.SCOPE_LOCAL_PRIVATE, lattice=lattice)
        return fm_sc
    return None


def _resolve_observation_scope(
    *,
    explicit_scope: Any = None,
    visibility: Any = None,
    is_private: bool = False,
    default_scope: str = cns_storage.SCOPE_LOCAL_PRIVATE,
    floors: Sequence[str | None] = (),
    lattice: cns_storage.ScopeLattice,
) -> str:
    """Resolve observation scope fail-closed, returning ``_SCOPE_CONFLICT`` on incomparable conflict."""
    has_explicit = bool(str(explicit_scope or "").strip()) or visibility is not None
    if has_explicit:
        base_sc = _derive_scope_id(
            explicit_scope=explicit_scope,
            visibility=visibility,
            is_private=is_private,
        )
    else:
        base_sc = cns_storage.SCOPE_LOCAL_PRIVATE if is_private else default_scope
    merged = _clamp_many_scopes_or_none(base_sc, *floors, lattice=lattice)
    if merged is None:
        return base_sc
    return merged


def _collect_board_archive_observations(
    root: Path,
    *,
    cutoff_epoch: float,
    now_epoch: float,
    priv_names: set[str],
    priv_dirs: set[Path],
    stream_floors: Sequence[tuple[Path, str]],
    sidecar_map: Mapping[str, str],
    registry: Any,
    policy: Mapping[str, Any],
    repo_scope_floor: str | None,
    lattice: cns_storage.ScopeLattice,
) -> tuple[list[dict[str, Any]], int]:
    """Read aged archived board threads non-destructively via ``cns_board`` API."""
    observations: list[dict[str, Any]] = []
    conflicts = 0
    try:
        archives = cns_board.list_archives(root)
    except Exception:  # noqa: BLE001
        return [], 0

    for arc in archives:
        aid = str(arc.get("id") or "").strip()
        if not aid:
            continue
        arc_ts = _parse_epoch(
            arc.get("created_at") or arc.get("ended_at") or arc.get("started_at"),
            fallback_epoch=now_epoch,
        )
        arc_epic = str(arc.get("epic") or "").strip()
        arc_scope_hint = arc.get("scope_id")
        arc_vis_hint = arc.get("visibility")
        offset = 0
        page_size = 500
        seen_idx = 0
        while True:
            try:
                page = cns_board.read_archive(root, aid, limit=page_size, offset=offset)
            except Exception:  # noqa: BLE001
                break
            msgs = page.get("messages") or []
            if not msgs:
                break
            for msg in msgs:
                seen_idx += 1
                if not isinstance(msg, Mapping):
                    continue
                msg_ts = _parse_epoch(
                    msg.get("ts") or msg.get("created_at") or msg.get("timestamp"),
                    fallback_epoch=arc_ts,
                )
                if msg_ts > cutoff_epoch:
                    continue
                body = str(msg.get("message") or msg.get("body") or msg.get("text") or "").strip()
                if not body:
                    continue
                msg_epic = str(msg.get("epic") or arc_epic or "").strip()
                msg_kind = str(msg.get("kind") or "note").strip().lower()
                msg_id = str(msg.get("id") or f"idx-{seen_idx}").strip()
                explicit_sc = msg.get("scope_id") if msg.get("scope_id") is not None else arc_scope_hint
                explicit_vis = msg.get("visibility") if msg.get("visibility") is not None else arc_vis_hint
                msg_priv = bool(
                    _truthy_flag(msg.get("private"))
                    or _truthy_flag(msg.get("is_private"))
                    or _meta_has_local_private_policy(
                        dict(msg),
                        root,
                        tags=msg.get("tags"),
                        stream_id=msg.get("stream"),
                        policy=policy,
                    )
                )
                epic_floor = _epic_scope_floor_for_id(
                    root,
                    msg_epic,
                    priv_names=priv_names,
                    priv_dirs=priv_dirs,
                    stream_floors=stream_floors,
                    sidecar_map=sidecar_map,
                    registry=registry,
                    policy=policy,
                    lattice=lattice,
                )
                # Board archives live inside local gitignored .cns-board/: fail closed to
                # local_private whenever no explicit scope_id/visibility is declared.
                sc = _resolve_observation_scope(
                    explicit_scope=explicit_sc,
                    visibility=explicit_vis,
                    is_private=msg_priv,
                    default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
                    floors=(epic_floor, repo_scope_floor),
                    lattice=lattice,
                )
                if sc == _SCOPE_CONFLICT:
                    conflicts += 1
                    continue
                age_days = max(0.0, (now_epoch - msg_ts) / 86400.0)
                ts_iso = datetime.fromtimestamp(msg_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                title = f"{msg_kind}: {_compact_excerpt(body, max_chars=96)}"
                observations.append(
                    {
                        "source_id": f"board:{aid}:{msg_id}",
                        "kind": "board_archive",
                        "subkind": msg_kind,
                        "status": "archived",
                        "epic_id": msg_epic,
                        "card_id": str(msg.get("card") or ""),
                        "title": title,
                        "text": body,
                        "excerpt": _compact_excerpt(body),
                        "ts_epoch": msg_ts,
                        "ts_iso": ts_iso,
                        "age_days": round(age_days, 2),
                        "scope_id": sc,
                    }
                )
            if not page.get("has_more"):
                break
            offset += page_size
    return observations, conflicts


def _extract_negative_memory_bullets(card_text: str) -> list[str]:
    """Extract bullet lines from ``## Prior Attempt Summary (Do Not Repeat)`` read-only."""
    lines = card_text.splitlines()
    in_section = False
    entries: list[str] = []
    for raw in lines:
        if not in_section:
            if _NEGATIVE_MEMORY_HEADING_RE.match(raw):
                in_section = True
            continue
        if _H2_HEADING_RE.match(raw):
            break
        stripped = raw.strip()
        if stripped.startswith(("- ", "* ")):
            item = stripped[2:].strip()
            if item:
                entries.append(item)
    return entries


def _collect_closed_epic_and_card_nm_observations(
    root: Path,
    *,
    gp_store: Any,
    cutoff_epoch: float,
    now_epoch: float,
    priv_names: set[str],
    priv_dirs: set[Path],
    stream_floors: Sequence[tuple[Path, str]],
    sidecar_map: Mapping[str, str],
    registry: Any,
    policy: Mapping[str, Any],
    repo_scope_floor: str | None,
    lattice: cns_storage.ScopeLattice,
) -> tuple[list[dict[str, Any]], int]:
    """Scan closed epics (EPIC.md) and card Negative Memory read-only, never touching DECISIONS.md or receipts."""
    observations: list[dict[str, Any]] = []
    conflicts = 0
    specs_dir = root / "specs"
    if not specs_dir.is_dir() or specs_dir.is_symlink():
        return [], 0

    try:
        entries = sorted(specs_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return [], 0

    for ep_dir in entries:
        if not ep_dir.is_dir() or ep_dir.is_symlink():
            continue
        if not _EPIC_DIR_NAME_RE.match(ep_dir.name):
            continue
        real_ep = Path(os.path.realpath(str(ep_dir)))
        ep_rel = f"specs/{ep_dir.name}"
        meta_dir_name = "_cns" if (ep_dir / "_cns").is_dir() and not (ep_dir / "_cns").is_symlink() else (
            "_eos" if (ep_dir / "_eos").is_dir() and not (ep_dir / "_eos").is_symlink() else ""
        )
        if not meta_dir_name:
            continue
        ep_md_rel = f"{ep_rel}/{meta_dir_name}/EPIC.md"
        ep_md_path = ep_dir / meta_dir_name / "EPIC.md"
        ep_text = _read_repo_text_via_store(gp_store, ep_md_rel) if ep_md_path.is_file() and not ep_md_path.is_symlink() else None
        if not ep_text:
            continue
        fm_text, body_text, _ = epic_mod.split_front_matter(ep_text)
        fm: dict[str, Any] = {}
        if fm_text:
            try:
                loaded_fm = cns_config.yaml_safe_load(fm_text)
                if isinstance(loaded_fm, dict):
                    fm = loaded_fm
            except Exception:  # noqa: BLE001
                fm = {}
        epic_id = str(fm.get("id") or fm.get("epic_id") or ep_dir.name).strip()
        status = str(fm.get("status") or "").strip().lower()
        side_sc = _sidecar_scope_for_epic(ep_rel, sidecar_map)
        st_sc = _stream_floor_for_targets(real_ep, stream_floors)
        ep_floor = _epic_frontmatter_and_mount_scope(
            root,
            real_ep,
            ep_meta_dir_name=meta_dir_name,
            registry=registry,
            policy=policy,
            stream_scope_floor=st_sc,
            sidecar_scope_floor=side_sc,
            lattice=lattice,
        )
        if real_ep in priv_dirs or epic_id in priv_names:
            ep_floor = _clamp_many_scopes_or_none(ep_floor, cns_storage.SCOPE_LOCAL_PRIVATE, lattice=lattice)
        if ep_floor == _SCOPE_CONFLICT:
            conflicts += 1
            continue
        ep_priv = bool(
            _truthy_flag(fm.get("private"))
            or _truthy_flag(fm.get("is_private"))
            or _meta_has_local_private_policy(
                fm,
                root,
                tags=fm.get("tags"),
                stream_id=fm.get("stream"),
                department=fm.get("department"),
                policy=policy,
            )
        )
        ep_scope = _resolve_observation_scope(
            explicit_scope=fm.get("scope_id"),
            visibility=fm.get("visibility"),
            is_private=ep_priv,
            default_scope=cns_storage.SCOPE_PUBLIC,
            floors=(ep_floor, repo_scope_floor),
            lattice=lattice,
        )
        if ep_scope == _SCOPE_CONFLICT:
            conflicts += 1
            continue

        if status in EPIC_CLOSED_STATUSES:
            try:
                fallback_ts = float(ep_md_path.stat().st_mtime)
            except OSError:
                fallback_ts = now_epoch
            ep_ts = _parse_epoch(
                fm.get("completed") or fm.get("closed_at") or fm.get("updated_at") or fm.get("updated"),
                fallback_epoch=fallback_ts,
            )
            if ep_ts <= cutoff_epoch:
                title = str(fm.get("title") or epic_id).strip()
                summary_lines = [
                    ln.strip()
                    for ln in body_text.splitlines()
                    if ln.strip() and not ln.strip().startswith("#")
                ]
                summary_txt = " ".join(summary_lines[:4]) if summary_lines else title
                age_days = max(0.0, (now_epoch - ep_ts) / 86400.0)
                ts_iso = datetime.fromtimestamp(ep_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                observations.append(
                    {
                        "source_id": f"epic:{epic_id}",
                        "kind": "closed_epic",
                        "subkind": status,
                        "status": status,
                        "epic_id": epic_id,
                        "card_id": "",
                        "title": f"{epic_id}: {title}",
                        "text": f"{title} — {summary_txt}" if summary_txt != title else title,
                        "excerpt": _compact_excerpt(f"{title} — {summary_txt}" if summary_txt != title else title),
                        "ts_epoch": ep_ts,
                        "ts_iso": ts_iso,
                        "age_days": round(age_days, 2),
                        "scope_id": ep_scope,
                    }
                )

        # Read-only Negative Memory extraction from card markdown files inside work/
        work_dir = ep_dir / meta_dir_name / "work"
        if not work_dir.is_dir() or work_dir.is_symlink():
            continue
        try:
            card_files = sorted(work_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for cpath in card_files:
            if not cpath.is_file() or cpath.is_symlink() or cpath.suffix.lower() != ".md":
                continue
            card_rel = f"{ep_rel}/{meta_dir_name}/work/{cpath.name}"
            if _is_protected_consolidation_path(card_rel):
                continue
            ctext = _read_repo_text_via_store(gp_store, card_rel)
            if not ctext or "Prior Attempt Summary" not in ctext:
                continue
            bullets = _extract_negative_memory_bullets(ctext)
            if not bullets:
                continue
            cfm_text, _, _ = epic_mod.split_front_matter(ctext)
            cfm: dict[str, Any] = {}
            if cfm_text:
                try:
                    loaded_cfm = cns_config.yaml_safe_load(cfm_text)
                    if isinstance(loaded_cfm, dict):
                        cfm = loaded_cfm
                except Exception:  # noqa: BLE001
                    cfm = {}
            cid = str(cfm.get("id") or cpath.stem).strip()
            c_priv = bool(
                _truthy_flag(cfm.get("private"))
                or _truthy_flag(cfm.get("is_private"))
                or _meta_has_local_private_policy(
                    cfm,
                    root,
                    tags=cfm.get("tags"),
                    stream_id=cfm.get("stream"),
                    department=cfm.get("department"),
                    policy=policy,
                )
            )
            c_scope = _resolve_observation_scope(
                explicit_scope=cfm.get("scope_id"),
                visibility=cfm.get("visibility"),
                is_private=c_priv,
                default_scope=ep_scope,
                floors=(ep_floor, repo_scope_floor),
                lattice=lattice,
            )
            if c_scope == _SCOPE_CONFLICT:
                conflicts += 1
                continue
            try:
                c_mtime = float(cpath.stat().st_mtime)
            except OSError:
                c_mtime = now_epoch
            c_ts = _parse_epoch(cfm.get("updated_at") or cfm.get("updated"), fallback_epoch=c_mtime)
            if c_ts > cutoff_epoch:
                continue
            age_days = max(0.0, (now_epoch - c_ts) / 86400.0)
            ts_iso = datetime.fromtimestamp(c_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            for idx, entry in enumerate(bullets, start=1):
                observations.append(
                    {
                        "source_id": f"negative_memory:{epic_id}:{cid}:{idx}",
                        "kind": "rewind_negative_memory",
                        "subkind": "card_section",
                        "status": "negative_memory",
                        "epic_id": epic_id,
                        "card_id": cid,
                        "title": f"{epic_id}/{cid} prior attempt #{idx}",
                        "text": entry,
                        "excerpt": _compact_excerpt(entry),
                        "ts_epoch": c_ts,
                        "ts_iso": ts_iso,
                        "age_days": round(age_days, 2),
                        "scope_id": c_scope,
                    }
                )
    return observations, conflicts


def _collect_rewind_attempt_observations(
    root: Path,
    *,
    gp_store: Any,
    cutoff_epoch: float,
    now_epoch: float,
    priv_names: set[str],
    priv_dirs: set[Path],
    stream_floors: Sequence[tuple[Path, str]],
    sidecar_map: Mapping[str, str],
    registry: Any,
    policy: Mapping[str, Any],
    repo_scope_floor: str | None,
    lattice: cns_storage.ScopeLattice,
) -> tuple[list[dict[str, Any]], int]:
    """Read aged ``cns rewind`` attempt JSON records strictly read-only via ``GitPlainStore``."""
    observations: list[dict[str, Any]] = []
    conflicts = 0
    local_dirs: list[Path] = []
    primary_local = recall_local_dir(root)
    local_dirs.append(primary_local)
    alt_local = root / ".eos-local"
    if primary_local.name == ".cns-local" and alt_local.is_dir() and not alt_local.is_symlink():
        local_dirs.append(alt_local)

    seen_sources: set[str] = set()
    for ldir in local_dirs:
        attempts_root = ldir / "attempts"
        if not attempts_root.is_dir() or attempts_root.is_symlink():
            continue
        try:
            real_attempts = Path(os.path.realpath(str(attempts_root)))
            epic_dirs = sorted(real_attempts.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for ep_d in epic_dirs:
            if not ep_d.is_dir() or ep_d.is_symlink():
                continue
            try:
                card_dirs = sorted(ep_d.iterdir(), key=lambda p: p.name)
            except OSError:
                continue
            for card_d in card_dirs:
                if not card_d.is_dir() or card_d.is_symlink():
                    continue
                try:
                    files = sorted(card_d.iterdir(), key=lambda p: p.name)
                except OSError:
                    continue
                for fpath in files:
                    if not fpath.is_file() or fpath.is_symlink():
                        continue
                    m = re.fullmatch(r"epoch_(\d+)\.json", fpath.name)
                    if not m:
                        continue
                    try:
                        raw_bytes, _trunc = gp_store.read_local_path_bounded(
                            fpath,
                            viewer=cns_storage.ViewerContext.local_cli(),
                        )
                        rec = json.loads(raw_bytes.decode("utf-8", errors="replace"))
                    except Exception:  # noqa: BLE001
                        continue
                    if not isinstance(rec, Mapping):
                        continue
                    epic_id = str(rec.get("epic_id") or ep_d.name).strip()
                    card_id = str(rec.get("card_id") or card_d.name).strip()
                    epoch_num = int(rec.get("claim_epoch") if isinstance(rec.get("claim_epoch"), int) else m.group(1))
                    src_id = f"rewind:{epic_id}:{card_id}:epoch_{epoch_num}"
                    if src_id in seen_sources:
                        continue
                    seen_sources.add(src_id)
                    try:
                        fallback_ts = float(fpath.stat().st_mtime)
                    except OSError:
                        fallback_ts = now_epoch
                    ts = _parse_epoch(
                        rec.get("archived_at") or rec.get("rewound_at") or rec.get("created_at") or rec.get("ts"),
                        fallback_epoch=fallback_ts,
                    )
                    if ts > cutoff_epoch:
                        continue
                    neg_entry = str(rec.get("negative_memory_entry") or "").strip()
                    category = str(rec.get("failure_category") or "rewind").strip()
                    reason = str(rec.get("reason") or "").strip()
                    rejected = str(rec.get("rejected_approach") or "").strip()
                    if neg_entry:
                        text = neg_entry
                    else:
                        parts = [p for p in (f"{category}: {reason}" if reason else category, rejected) if p]
                        text = " | ".join(parts)
                    if not text.strip():
                        continue
                    ep_floor = _epic_scope_floor_for_id(
                        root,
                        epic_id,
                        priv_names=priv_names,
                        priv_dirs=priv_dirs,
                        stream_floors=stream_floors,
                        sidecar_map=sidecar_map,
                        registry=registry,
                        policy=policy,
                        lattice=lattice,
                    )
                    # .cns-local/attempts/ fails closed to local_private unless explicitly scoped.
                    sc = _resolve_observation_scope(
                        explicit_scope=rec.get("scope_id"),
                        visibility=rec.get("visibility"),
                        is_private=bool(_truthy_flag(rec.get("private")) or _truthy_flag(rec.get("is_private"))),
                        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
                        floors=(ep_floor, repo_scope_floor),
                        lattice=lattice,
                    )
                    if sc == _SCOPE_CONFLICT:
                        conflicts += 1
                        continue
                    age_days = max(0.0, (now_epoch - ts) / 86400.0)
                    ts_iso = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    observations.append(
                        {
                            "source_id": src_id,
                            "kind": "rewind_negative_memory",
                            "subkind": category,
                            "status": "negative_memory",
                            "epic_id": epic_id,
                            "card_id": card_id,
                            "title": f"{epic_id}/{card_id} epoch {epoch_num} ({category})",
                            "text": text,
                            "excerpt": _compact_excerpt(text),
                            "ts_epoch": ts,
                            "ts_iso": ts_iso,
                            "age_days": round(age_days, 2),
                            "scope_id": sc,
                        }
                    )
    return observations, conflicts


def _score_and_dedup_scope_observations(
    observations: Sequence[Mapping[str, Any]],
    *,
    scope_id: str,
    now_epoch: float,
    half_life_days: float,
    decay_floor: float,
    prune_decay_threshold: float,
    max_digest_items: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Score, deduplicate, and non-destructively prune observations strictly inside ONE scope."""
    scored: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in observations:
        if str(raw.get("scope_id")) != scope_id:
            raise cns_storage.ScopeViolationError(
                f"Cross-scope observation {raw.get('source_id')!r} (scope={raw.get('scope_id')!r}) "
                f"rejected in consolidation pass for {scope_id!r}"
            )
        src_id = str(raw.get("source_id") or "").strip()
        if not src_id or src_id in seen_ids:
            continue
        seen_ids.add(src_id)
        item = dict(raw)
        decay = _compute_decay(
            kind=str(item.get("kind") or "doc"),
            status=str(item.get("status") or "archived"),
            standing=0,
            updated_epoch=float(item.get("ts_epoch") or now_epoch),
            now_epoch=now_epoch,
            half_life_days=half_life_days,
            no_decay=False,
            decay_floor=decay_floor,
        )
        utility = _observation_base_utility(
            str(item.get("kind") or ""),
            msg_kind=str(item.get("subkind") or ""),
            text=str(item.get("text") or ""),
        )
        item["decay_score"] = round(float(decay), 4)
        item["utility_score"] = utility
        item["effective_score"] = round(float(utility) * float(decay), 4)
        fp_norm = _normalize_observation_text(str(item.get("text") or ""))
        item["_fingerprint"] = hashlib.sha256(f"{scope_id}|{fp_norm}".encode("utf-8")).hexdigest()[:24]
        item["merged_source_ids"] = []
        scored.append(item)

    scored.sort(
        key=lambda r: (
            -float(r["effective_score"]),
            -float(r.get("ts_epoch") or 0.0),
            str(r["source_id"]),
        )
    )

    canonical_by_fp: dict[str, dict[str, Any]] = {}
    pruned: list[dict[str, Any]] = []
    deduped: list[dict[str, Any]] = []
    for item in scored:
        fp = str(item.pop("_fingerprint"))
        existing = canonical_by_fp.get(fp)
        if existing is not None:
            existing["merged_source_ids"].append(str(item["source_id"]))
            pruned.append(
                {
                    "source_id": str(item["source_id"]),
                    "canonical_source_id": str(existing["source_id"]),
                    "reason": "duplicate",
                    "decay_score": float(item["decay_score"]),
                    "utility_score": float(item["utility_score"]),
                    "effective_score": float(item["effective_score"]),
                    "scope_id": scope_id,
                    "archived": True,
                }
            )
            continue
        canonical_by_fp[fp] = item
        deduped.append(item)

    retained: list[dict[str, Any]] = []
    for item in deduped:
        if float(item["effective_score"]) < float(prune_decay_threshold):
            pruned.append(
                {
                    "source_id": str(item["source_id"]),
                    "canonical_source_id": "",
                    "reason": "low_utility_decay",
                    "decay_score": float(item["decay_score"]),
                    "utility_score": float(item["utility_score"]),
                    "effective_score": float(item["effective_score"]),
                    "scope_id": scope_id,
                    "archived": True,
                }
            )
            continue
        if len(retained) >= max(1, int(max_digest_items)):
            pruned.append(
                {
                    "source_id": str(item["source_id"]),
                    "canonical_source_id": "",
                    "reason": "digest_cap_overflow",
                    "decay_score": float(item["decay_score"]),
                    "utility_score": float(item["utility_score"]),
                    "effective_score": float(item["effective_score"]),
                    "scope_id": scope_id,
                    "archived": True,
                }
            )
            continue
        retained.append(item)

    return retained, pruned


def _render_extractive_digest(
    scope_id: str,
    retained: Sequence[Mapping[str, Any]],
    pruned: Sequence[Mapping[str, Any]],
    *,
    after_days: float,
    mode: str,
) -> str:
    """Render a deterministic ``$0`` cited episodic memory Markdown digest for one scope."""
    lines = [
        f"# Episodic Memory Digest (scope: {scope_id})",
        "",
        f"- **Window:** older than {after_days:g} days | **Retained:** {len(retained)} | **Pruned (non-destructive):** {len(pruned)}",
        f"- **Mode:** {mode}",
        "",
    ]
    sections = (
        ("rewind_negative_memory", "## Negative Memory (Do Not Repeat)"),
        ("closed_epic", "## Closed Epics"),
        ("board_archive", "## Archived Board Threads"),
    )
    for kind_key, heading in sections:
        group = [r for r in retained if str(r.get("kind") or "") == kind_key]
        if not group:
            continue
        lines.append(heading)
        for item in group:
            src_id = str(item.get("source_id") or "")
            merged = list(item.get("merged_source_ids") or [])
            cite = f"[{src_id}]"
            if merged:
                cite += f" (also: {', '.join(str(m) for m in merged)})"
            excerpt = str(item.get("excerpt") or item.get("title") or "").strip()
            age_d = float(item.get("age_days") or 0.0)
            score = float(item.get("effective_score") or 0.0)
            lines.append(f"- {cite} {excerpt} (age {age_d:.1f}d, score {score:.2f})")
        lines.append("")
    if not retained:
        lines.append("_No aged observations met the retention threshold for this scope._")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _render_digest_for_scope(
    scope_id: str,
    retained: Sequence[Mapping[str, Any]],
    pruned: Sequence[Mapping[str, Any]],
    *,
    after_days: float,
    mode: str,
    summarizer: Callable[[Sequence[Mapping[str, Any]], str], str] | None,
) -> str:
    if mode == "extractive":
        return _render_extractive_digest(scope_id, retained, pruned, after_days=after_days, mode=mode)
    if mode not in CONSOLIDATION_MODES:
        raise RecallError(
            f"Unsupported consolidation mode {mode!r}; expected one of {', '.join(CONSOLIDATION_MODES)}"
        )
    if summarizer is None:
        raise RecallError(
            f"Consolidation mode {mode!r} requires a summarizer callback (triage_and_format model hook)"
        )
    if not retained:
        return _render_extractive_digest(scope_id, retained, pruned, after_days=after_days, mode=mode)
    safe_copy = [dict(r) for r in retained]
    raw_summary = summarizer(safe_copy, scope_id)
    if not isinstance(raw_summary, str) or not raw_summary.strip():
        raise RecallError(f"Consolidation summarizer callback returned empty/invalid output for scope {scope_id!r}")
    text = raw_summary.rstrip() + "\n"
    missing_cites = [str(r["source_id"]) for r in retained if str(r["source_id"]) not in text]
    if missing_cites:
        text += "\n## Citations\n" + "\n".join(f"- [{sid}]" for sid in missing_cites) + "\n"
    return text


def build_default_triage_model_summarizer(
    repo_root: Path | str,
    *,
    dry_run: bool = False,
) -> Callable[[Sequence[Mapping[str, Any]], str], str]:
    """Build the default per-scope ``triage_model`` summarizer hook for CLI ``--mode triage_model``.

    Enforces per-scope egress constraints (``local_only`` / ``zdr_only``) via
    ``cns_models.resolve_composition_plan(..., step_class='triage_and_format')``
    BEFORE any LLM call, and avoids live network calls when ``dry_run=True``.
    """
    root = _resolve_repo_root(repo_root)

    def _summarize(items: Sequence[Mapping[str, Any]], scope_id: str) -> str:
        import cns_models as _cns_models  # noqa: PLC0415

        try:
            plan = _cns_models.resolve_composition_plan(
                root,
                scope_id=scope_id,
                step_class="triage_and_format",
            )
        except Exception as exc:  # noqa: BLE001
            raise RecallError(
                f"triage_model consolidation denied for scope {scope_id!r}: {exc}"
            ) from exc

        step = (plan.get("steps") or {}).get("triage_and_format") or {}
        provider = str(step.get("provider") or "unknown")
        model = str(step.get("model") or "unknown")
        egress = str(plan.get("egress_policy") or "standard")

        if dry_run:
            lines = [
                f"# Episodic Memory Digest (scope: {scope_id}, dry-run triage_model preview)",
                f"- **Resolved triage_and_format model:** `{provider}/{model}` (egress: `{egress}`)",
                "",
            ]
            for it in items:
                sid = str(it.get("source_id") or "")
                title = str(it.get("title") or sid)
                lines.append(f"- [{sid}] {title}")
            return "\n".join(lines) + "\n"

        import cns_llm_router as _cns_llm_router  # noqa: PLC0415

        eff_surface = (
            "summarizer_and_digest"
            if "summarizer_and_digest" in getattr(_cns_llm_router, "TASK_SURFACES", ())
            else "dashboard_chat"
        )
        r_cfg = _cns_llm_router.load_effective_models_config(root, surface=eff_surface)
        profiles_map = r_cfg.get("profiles") if isinstance(r_cfg.get("profiles"), Mapping) else {}
        surfaces_map = r_cfg.get("surfaces") if isinstance(r_cfg.get("surfaces"), Mapping) else {}
        surf_entry = surfaces_map.get(eff_surface) if isinstance(surfaces_map.get(eff_surface), Mapping) else {}

        # Prefer an enabled router profile matching the resolved composition (provider, model),
        # otherwise fall back to the surface's selected profile.
        chosen_profile = str(r_cfg.get("selected_profile") or surf_entry.get("profile") or "").strip()
        for pname, pcfg in profiles_map.items():
            if not isinstance(pcfg, Mapping):
                continue
            if (
                str(pcfg.get("provider") or "").strip().lower() == provider.lower()
                and str(pcfg.get("model") or "").strip() == model
            ):
                chosen_profile = str(pname)
                break

        fallbacks_raw = surf_entry.get("fallbacks") if isinstance(surf_entry.get("fallbacks"), Sequence) else ()
        candidate_hops = [chosen_profile] + [str(fb).strip() for fb in fallbacks_raw if str(fb).strip() and str(fb).strip() != chosen_profile]
        zdr_providers = _cns_models.load_zdr_providers(root) if hasattr(_cns_models, "load_zdr_providers") else ()

        if not chosen_profile or chosen_profile not in profiles_map:
            raise RecallError(
                f"triage_model consolidation for scope {scope_id!r} could not find an enabled router profile for {provider}/{model}."
            )

        # Enforce per-scope egress policy across EVERY reachable router hop (primary + fallbacks) BEFORE calling route_llm_call.
        if egress in ("local_only", "zdr_only"):
            for hop_name in candidate_hops:
                hop_cfg = profiles_map.get(hop_name)
                if not isinstance(hop_cfg, Mapping):
                    raise RecallError(
                        f"triage_model consolidation for scope {scope_id!r} denied: unknown router hop {hop_name!r} under egress={egress!r}."
                    )
                if egress == "local_only" and not _cns_models.is_local_model_spec(hop_cfg):
                    raise RecallError(
                        f"triage_model consolidation for scope {scope_id!r} denied: router hop {hop_name!r} "
                        f"({hop_cfg.get('provider')}/{hop_cfg.get('model')}) violates egress='local_only'."
                    )
                if egress == "zdr_only" and not _cns_models.is_zdr_compliant_spec(hop_cfg, zdr_providers=zdr_providers):
                    raise RecallError(
                        f"triage_model consolidation for scope {scope_id!r} denied: router hop {hop_name!r} "
                        f"({hop_cfg.get('provider')}/{hop_cfg.get('model')}) violates egress='zdr_only'."
                    )

        bullets = "\n".join(
            f"- [{it.get('source_id', '')}] {it.get('title', '')}: {str(it.get('excerpt') or it.get('text') or '')[:240]}"
            for it in items
        )
        res = _cns_llm_router.route_llm_call(
            root,
            surface=eff_surface,
            profile_override=chosen_profile,
            min_response_tokens=2048,
            system_prompt=(
                f"Summarize these aged SwarmCNS observations for scope {scope_id} concisely in Markdown. "
                "Preserve every [source_id] citation verbatim."
            ),
            prompt=bullets,
            actor="cns-recall-consolidate",
            stage="triage_and_format",
        )
        if not res.ok or res.downgraded_to_zero_cost or not (res.text or "").strip():
            err_msg = res.error or res.status or "no_configured_triage_model_endpoint"
            raise RecallError(
                f"triage_model consolidation for scope {scope_id!r} ({provider}/{model}) failed: {err_msg}. "
                "Configure a local/API model profile via `cns models profile` or use `--mode extractive`."
            )
        return str(res.text)

    return _summarize


def consolidate_observational_memory(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    scope_id: str | None = None,
    scopes: Sequence[str] | str | None = None,
    exclude_private: bool | None = None,
    after_days: float | None = None,
    dry_run: bool = False,
    mode: str | None = None,
    summarizer: Callable[[Sequence[Mapping[str, Any]], str], str] | None = None,
    require_enabled: bool = False,
    now_epoch: float | None = None,
    max_digest_items: int | None = None,
    prune_decay_threshold: float | None = None,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
    decay_floor: float = DEFAULT_DECAY_FLOOR,
    provider: Any = None,
    opaque_store: Any = None,
    artifact_store: cns_storage.ArtifactStoreProvider | None = None,
    registry: cns_storage.StoreRegistry | None = None,
    allow_plaintext_disk_index: bool | None = None,
    lattice: cns_storage.ScopeLattice | None = None,
) -> dict[str, Any]:
    """Run opt-in, non-destructive observational memory consolidation strictly per ``ScopeId``.

    Scans aged archived board threads (``.cns-board/archive/``), closed epics,
    and ``cns rewind`` Negative Memory entries older than ``after_days`` (default
    14), producing compact cited episodic digests using deterministic ``$0``
    extractive mode by default (or an opt-in ``triage_model`` summarizer hook).

    Invariants:
      - ``recall.consolidate: false`` by default on Tier 0; when
        ``require_enabled=True`` and disabled, exits cleanly with zero writes.
      - NEVER modifies or deletes ``DECISIONS.md``, verification receipts, source
        archives, attempt logs, or tracked Git history.
      - Runs strictly per ``ScopeId`` (``ScopeLattice``) with zero cross-scope
        deduplication, summarization, digest mixing, or shard writes.
      - Honors ``allow_plaintext_disk_index=False``: never writes plaintext
        digests or SQLite index files to disk (routes strictly through
        ``OpaqueShardStore`` or fails closed when none is configured).
    """
    root = _resolve_repo_root(repo_root)
    cfg = load_consolidation_config(root)
    enabled_in_cfg = bool(cfg.get("enabled", False))
    eff_after_days = float(cfg["after_days"] if after_days is None else after_days)
    if eff_after_days < 0.0:
        raise RecallError(f"after_days must be non-negative, got {eff_after_days!r}")
    eff_mode = str(cfg["mode"] if mode is None else mode).strip().lower()
    if eff_mode not in CONSOLIDATION_MODES:
        raise RecallError(
            f"Unsupported consolidation mode {eff_mode!r}; expected one of {', '.join(CONSOLIDATION_MODES)}"
        )
    if eff_mode != "extractive" and summarizer is None:
        raise RecallError(
            f"Consolidation mode {eff_mode!r} requires a summarizer callback (triage_and_format model hook)"
        )
    eff_prune_threshold = max(
        0.0,
        min(1.0, float(cfg["prune_decay_threshold"] if prune_decay_threshold is None else prune_decay_threshold)),
    )
    eff_max_items = max(1, int(cfg["max_digest_items"] if max_digest_items is None else max_digest_items))
    eff_now = float(time.time() if now_epoch is None else now_epoch)
    cutoff_epoch = eff_now - eff_after_days * 86400.0
    eff_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE

    if require_enabled and not enabled_in_cfg:
        return {
            "ok": True,
            "skipped": True,
            "reason": "recall.consolidate_disabled",
            "enabled_in_config": False,
            "dry_run": bool(dry_run),
            "mode": eff_mode,
            "after_days": eff_after_days,
            "scopes_processed": [],
            "per_scope": {},
            "total_scanned": 0,
            "total_retained": 0,
            "total_pruned": 0,
            "total_scope_conflicts": 0,
            "allow_plaintext_disk_index": True,
            "persistence_mode": "none",
        }

    # Resolve preliminary viewer for non-public scanning gates (never widens clearance).
    prelim_viewer, prelim_targets = _resolve_consolidation_scopes(
        viewer=viewer,
        scope_id=scope_id,
        scopes=scopes,
        exclude_private=exclude_private,
        discovered_scopes=set(),
    )

    eff_allow_disk, eff_reg, disk_policy_reason = _resolve_consolidation_disk_policy(
        root,
        registry=registry,
        explicit_allow_disk=allow_plaintext_disk_index,
        target_scopes=prelim_targets,
    )

    # Validate persistence backend upfront before scanning/writing when not dry_run.
    shards_mod = _load_recall_shards_module()
    internal_provider: Any = None
    persistence_mode = "dry_run" if dry_run else ("disk" if eff_allow_disk else "opaque")
    if not dry_run:
        if not eff_allow_disk:
            if provider is not None:
                if getattr(provider, "allow_plaintext_disk_index", True) or getattr(provider, "default_mode", "disk") == "disk":
                    raise RecallSecurityError(
                        f"Refusing plaintext disk recall shard provider when allow_plaintext_disk_index=False ({disk_policy_reason})"
                    )
                eff_provider = provider
                persistence_mode = str(getattr(provider, "default_mode", "opaque"))
            elif opaque_store is not None:
                internal_provider = shards_mod.SqliteRecallShardProvider(
                    root,
                    opaque_store=opaque_store,
                    allow_plaintext_disk_index=False,
                    default_mode="opaque",
                    lattice=eff_lattice,
                )
                eff_provider = internal_provider
                persistence_mode = "opaque"
            elif artifact_store is not None and not artifact_store.capabilities().posix_path_backed:
                wrapped_opaque = shards_mod.StoreBackedOpaqueShardStore(
                    artifact_store,
                    viewer=prelim_viewer,
                )
                internal_provider = shards_mod.SqliteRecallShardProvider(
                    root,
                    opaque_store=wrapped_opaque,
                    allow_plaintext_disk_index=False,
                    default_mode="opaque",
                    lattice=eff_lattice,
                )
                eff_provider = internal_provider
                persistence_mode = "opaque_artifact_store"
            else:
                raise RecallSecurityError(
                    "Plaintext disk index is disabled for target scope "
                    f"({disk_policy_reason}) and no OpaqueShardStore or non-POSIX ArtifactStoreProvider was supplied"
                )
        else:
            if provider is not None:
                eff_provider = provider
            else:
                internal_provider = shards_mod.SqliteRecallShardProvider(
                    root,
                    opaque_store=opaque_store,
                    allow_plaintext_disk_index=True,
                    default_mode="opaque" if opaque_store is not None else "disk",
                    lattice=eff_lattice,
                )
                eff_provider = internal_provider
            persistence_mode = str(getattr(eff_provider, "default_mode", "disk"))
    else:
        eff_provider = None

    import cns_storage_git as _cs_git  # noqa: PLC0415

    gp_store = _cs_git.get_git_plain_store(root)
    policy, priv_names, _priv_rels, priv_dirs, all_streams = _collect_private_scope(root)
    stream_floors = _compile_non_public_stream_floors(root, all_streams)
    sidecar_map, sidecar_ok = _load_sidecar_scope_map_fail_closed(root)
    if not sidecar_ok:
        sidecar_map = {}
    repo_scope_floor = _effective_default_repo_scope_floor(eff_reg) if eff_reg is not None else None
    if not sidecar_ok:
        repo_scope_floor = cns_storage.SCOPE_LOCAL_PRIVATE

    # Collect aged observations read-only across the three sources.
    board_obs, board_conflicts = _collect_board_archive_observations(
        root,
        cutoff_epoch=cutoff_epoch,
        now_epoch=eff_now,
        priv_names=priv_names,
        priv_dirs=priv_dirs,
        stream_floors=stream_floors,
        sidecar_map=sidecar_map,
        registry=eff_reg,
        policy=policy,
        repo_scope_floor=repo_scope_floor,
        lattice=eff_lattice,
    )
    epic_obs, epic_conflicts = _collect_closed_epic_and_card_nm_observations(
        root,
        gp_store=gp_store,
        cutoff_epoch=cutoff_epoch,
        now_epoch=eff_now,
        priv_names=priv_names,
        priv_dirs=priv_dirs,
        stream_floors=stream_floors,
        sidecar_map=sidecar_map,
        registry=eff_reg,
        policy=policy,
        repo_scope_floor=repo_scope_floor,
        lattice=eff_lattice,
    )
    rewind_obs, rewind_conflicts = _collect_rewind_attempt_observations(
        root,
        gp_store=gp_store,
        cutoff_epoch=cutoff_epoch,
        now_epoch=eff_now,
        priv_names=priv_names,
        priv_dirs=priv_dirs,
        stream_floors=stream_floors,
        sidecar_map=sidecar_map,
        registry=eff_reg,
        policy=policy,
        repo_scope_floor=repo_scope_floor,
        lattice=eff_lattice,
    )

    all_obs = [*board_obs, *epic_obs, *rewind_obs]
    total_conflicts = board_conflicts + epic_conflicts + rewind_conflicts
    discovered_scopes = {str(o["scope_id"]) for o in all_obs if o.get("scope_id")}

    eff_viewer, target_scopes = _resolve_consolidation_scopes(
        viewer=viewer,
        scope_id=scope_id,
        scopes=scopes,
        exclude_private=exclude_private,
        discovered_scopes=discovered_scopes,
    )

    # Re-check mount disk policy if newly discovered scopes entered target_scopes.
    if target_scopes and set(target_scopes) != set(prelim_targets):
        re_allow_disk, _re_reg, re_reason = _resolve_consolidation_disk_policy(
            root,
            registry=eff_reg,
            explicit_allow_disk=allow_plaintext_disk_index,
            target_scopes=target_scopes,
        )
        if not re_allow_disk and eff_allow_disk:
            eff_allow_disk = False
            disk_policy_reason = re_reason
            if not dry_run:
                if internal_provider is not None:
                    internal_provider.close_all()
                raise RecallSecurityError(
                    f"Discovered restricted scope requires allow_plaintext_disk_index=False ({re_reason})"
                )

    # Partition strictly by exact ScopeId (zero cross-scope mixing).
    obs_by_scope: dict[str, list[dict[str, Any]]] = {sc: [] for sc in target_scopes}
    for obs in all_obs:
        osc = str(obs.get("scope_id") or "")
        if osc in obs_by_scope and eff_viewer.can_see(osc):
            obs_by_scope[osc].append(obs)

    consolidated_at = datetime.fromtimestamp(eff_now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    per_scope: dict[str, dict[str, Any]] = {}
    total_scanned = 0
    total_retained = 0
    total_pruned = 0

    try:
        for sc in target_scopes:
            sc_obs = obs_by_scope[sc]
            retained, pruned = _score_and_dedup_scope_observations(
                sc_obs,
                scope_id=sc,
                now_epoch=eff_now,
                half_life_days=half_life_days,
                decay_floor=decay_floor,
                prune_decay_threshold=eff_prune_threshold,
                max_digest_items=eff_max_items,
            )
            digest_md = _render_digest_for_scope(
                sc,
                retained,
                pruned,
                after_days=eff_after_days,
                mode=eff_mode,
                summarizer=summarizer,
            )
            sc_hash = shards_mod.scope_shard_hash(sc)
            digest_doc_id = f"episodic_digest:{sc_hash}"
            digest_sha = hashlib.sha256(digest_md.encode("utf-8")).hexdigest()
            cited_source_ids = [str(r["source_id"]) for r in retained]
            for r in retained:
                for ms in r.get("merged_source_ids") or []:
                    if str(ms) not in cited_source_ids:
                        cited_source_ids.append(str(ms))

            digest_record = {
                "doc_id": digest_doc_id,
                "kind": shards_mod.EPISODIC_DIGEST_KIND,
                "status": "consolidated",
                "visibility": sc,
                "is_private": 0 if sc == cns_storage.SCOPE_PUBLIC else 1,
                "scope_id": sc,
                "updated_epoch": eff_now,
                "rel_path": f"{OBSERVATIONAL_DIGEST_PREFIX}/{sc_hash}.json",
                "sha256": digest_sha,
                "title": f"Episodic Memory Digest ({sc})",
                "body": digest_md,
                "tokens_meta": " ".join([sc, "episodic_digest", eff_mode, *cited_source_ids[:48]]),
                "provenance_tier": "human_reviewed" if eff_mode == "triage_model" else "unverified_claim",
            }
            digest_meta = {
                "scope_id": sc,
                "mode": eff_mode,
                "after_days": eff_after_days,
                "consolidated_at": consolidated_at,
                "source_ids": cited_source_ids,
                "scanned_count": len(sc_obs),
                "retained_count": len(retained),
                "pruned_count": len(pruned),
                "non_destructive": True,
            }

            persisted_artifact_uri: str | None = None
            persisted_in_shard = False
            if not dry_run:
                assert eff_provider is not None
                eff_provider.upsert_episodic_digest(
                    sc,
                    digest_record,
                    pruned_records=pruned,
                    meta=digest_meta,
                    consolidated_at=consolidated_at,
                )
                eff_provider.flush(sc)
                persisted_in_shard = True
                if eff_allow_disk:
                    eff_store: cns_storage.ArtifactStoreProvider = (
                        artifact_store if artifact_store is not None else gp_store
                    )
                    store_caps = eff_store.capabilities()
                    if getattr(store_caps, "allow_plaintext_disk_index", True):
                        digest_obj = {
                            "format": "cns_episodic_memory_digest",
                            "version": 1,
                            "scope_id": sc,
                            "doc_id": digest_doc_id,
                            "mode": eff_mode,
                            "after_days": eff_after_days,
                            "consolidated_at": consolidated_at,
                            "sha256": digest_sha,
                            "digest_markdown": digest_md,
                            "retained": retained,
                            "pruned_observations": pruned,
                            "non_destructive": True,
                        }
                        payload_bytes = json.dumps(
                            digest_obj,
                            sort_keys=True,
                            indent=2,
                            ensure_ascii=False,
                        ).encode("utf-8") + b"\n"
                        logical_key = f"{OBSERVATIONAL_DIGEST_PREFIX}/{sc_hash}.json"
                        d_ref = cns_storage.ObjRef(
                            backend=store_caps.backend_id,
                            mount=getattr(eff_store, "mount_id", None) or cns_storage.DEFAULT_MOUNT,
                            logical_key=logical_key,
                        )
                        wr = eff_store.write_cas(
                            d_ref,
                            payload_bytes,
                            expected_version=cns_storage.UNCONDITIONAL,
                            scope_id=sc,
                            mode=0o600,
                        )
                        persisted_artifact_uri = wr.ref.uri

            total_scanned += len(sc_obs)
            total_retained += len(retained)
            total_pruned += len(pruned)
            per_scope[sc] = {
                "scope_id": sc,
                "digest_doc_id": digest_doc_id,
                "sha256": digest_sha,
                "mode": eff_mode,
                "scanned_count": len(sc_obs),
                "retained_count": len(retained),
                "pruned_count": len(pruned),
                "duplicate_pruned_count": sum(1 for p in pruned if p.get("reason") == "duplicate"),
                "low_utility_pruned_count": sum(1 for p in pruned if p.get("reason") == "low_utility_decay"),
                "source_ids": cited_source_ids,
                "digest_markdown": digest_md,
                "pruned_observations": pruned,
                "persisted_in_shard": persisted_in_shard,
                "persisted_artifact_uri": persisted_artifact_uri,
            }
    finally:
        if internal_provider is not None:
            internal_provider.close_all()

    return {
        "ok": True,
        "skipped": False,
        "enabled_in_config": enabled_in_cfg,
        "dry_run": bool(dry_run),
        "mode": eff_mode,
        "after_days": eff_after_days,
        "consolidated_at": consolidated_at,
        "scopes_processed": list(target_scopes),
        "per_scope": per_scope,
        "total_scanned": total_scanned,
        "total_retained": total_retained,
        "total_pruned": total_pruned,
        "total_scope_conflicts": total_conflicts,
        "allow_plaintext_disk_index": eff_allow_disk,
        "disk_policy_reason": disk_policy_reason,
        "persistence_mode": persistence_mode,
        "non_destructive": True,
    }


def format_consolidation_text(result: Mapping[str, Any]) -> str:
    """Format ``consolidate_observational_memory()`` output for human CLI inspection."""
    if result.get("skipped"):
        return (
            "Observational memory consolidation skipped "
            f"({result.get('reason', 'disabled')}; enable recall.consolidate: true or invoke explicitly)."
        )
    prefix = "[DRY RUN] " if result.get("dry_run") else ""
    lines = [
        f"{prefix}Observational Memory Consolidation (mode={result.get('mode')}, "
        f"after_days={result.get('after_days')}, persistence={result.get('persistence_mode')})",
        f"  Scanned: {result.get('total_scanned', 0)} | "
        f"Retained: {result.get('total_retained', 0)} | "
        f"Pruned (non-destructive): {result.get('total_pruned', 0)} | "
        f"Scope conflicts skipped: {result.get('total_scope_conflicts', 0)}",
    ]
    for sc in result.get("scopes_processed") or []:
        info = (result.get("per_scope") or {}).get(sc) or {}
        lines.append(
            f"  - scope={sc}: scanned={info.get('scanned_count', 0)} "
            f"retained={info.get('retained_count', 0)} "
            f"pruned={info.get('pruned_count', 0)} "
            f"doc_id={info.get('digest_doc_id', '')}"
        )
    return "\n".join(lines)


def _load_recall_shards_module() -> Any:
    """Lazy-import ``cns_recall_shards`` so default CLI paths pay zero overhead."""
    try:
        import cns_recall_shards as _shards_mod
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_recall_shards as _shards_mod  # type: ignore[no-redef]
    return _shards_mod


def _resolve_repo_shard_disk_policy(
    repo_root: Path,
    *,
    registry: cns_storage.StoreRegistry | None = None,
) -> tuple[bool, str, cns_storage.StoreRegistry | None]:
    """Return ``(allow_plaintext_disk_index, default_mode, registry)`` for ``repo_root``.

    Validates ``storage:`` YAML via :func:`_load_validated_repo_storage_registry` when
    ``registry`` is not supplied; fails closed (``allow_disk=False, mode='memory', reg=None``)
    on invalid storage configuration.
    """
    if registry is not None:
        reg: cns_storage.StoreRegistry | None = registry
    else:
        reg, mounts_ok = _load_validated_repo_storage_registry(repo_root)
        if not mounts_ok or reg is None:
            return False, "memory", None
    allow_disk = True
    for mid in reg.list_mounts():
        try:
            caps = reg.get_provider(mid).capabilities()
            if not getattr(caps, "allow_plaintext_disk_index", True):
                allow_disk = False
                break
        except Exception:
            continue
    return allow_disk, ("disk" if allow_disk else "memory"), reg


def open_recall_shard_provider(
    repo_root: Path | str,
    *,
    opaque_store: Any = None,
    allow_plaintext_disk_index: bool = True,
    default_mode: str | None = None,
    unlocked_scopes: Sequence[str] | None = None,
    force_codec: str = "auto",
) -> Any:
    """Instantiate a :class:`cns_recall_shards.SqliteRecallShardProvider` for ``repo_root``."""
    shards_mod = _load_recall_shards_module()
    root = _resolve_repo_root(repo_root)
    return shards_mod.SqliteRecallShardProvider(
        root,
        opaque_store=opaque_store,
        allow_plaintext_disk_index=bool(allow_plaintext_disk_index),
        default_mode=default_mode,
        unlocked_scopes=unlocked_scopes,
        force_codec=force_codec,
    )


def sync_recall_shards_from_index(
    repo_root: Path | str,
    *,
    provider: Any = None,
    allow_plaintext_disk_index: bool = True,
    force_codec: str = "auto",
    lattice: cns_storage.ScopeLattice | None = None,
) -> dict[str, Any]:
    """Project rows from ``recall_index.sqlite`` into strictly isolated per-``ScopeId`` shards."""
    root = _resolve_repo_root(repo_root)
    eff_provider = (
        provider
        if provider is not None
        else open_recall_shard_provider(
            root,
            allow_plaintext_disk_index=allow_plaintext_disk_index,
            force_codec=force_codec,
        )
    )
    docs_synced = 0
    cards_synced = 0
    epics_synced = 0
    edges_synced = 0
    touched_scopes: set[str] = set()
    doc_scope_map: dict[str, str] = {}
    live_doc_ids_by_scope: dict[str, set[str]] = {}
    live_epic_dirs_by_scope: dict[str, set[str]] = {}
    live_card_paths_by_scope: dict[str, set[str]] = {}
    live_edges_by_scope: dict[str, set[tuple[str, str, str]]] = {}
    has_docs_table = False
    has_epics_table = False
    has_cards_table = False
    has_edges_table = False
    eff_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE

    with recall_index_lock(root):
        conn = _open_recall_db(root, create=False)
        if conn is None:
            return {
                "scopes": [],
                "docs_synced": 0,
                "cards_synced": 0,
                "epics_synced": 0,
                "edges_synced": 0,
            }
        try:
            existing = _get_existing_tables(conn)
            has_docs_table = "docs" in existing
            has_epics_table = "epic_index" in existing
            has_cards_table = "card_index" in existing
            has_edges_table = "edges" in existing
            if has_docs_table:
                meta_map: dict[str, dict[str, Any]] = {}
                if "doc_meta" in existing:
                    for mrow in conn.execute("SELECT doc_id, meta_json FROM doc_meta").fetchall():
                        try:
                            meta_map[str(mrow["doc_id"])] = json.loads(str(mrow["meta_json"] or "{}"))
                        except ValueError:
                            meta_map[str(mrow["doc_id"])] = {}
                for drow in conn.execute("SELECT * FROM docs").fetchall():
                    did = str(drow["doc_id"])
                    mdict = meta_map.get(did) or {}
                    scope = _doc_row_scope_id(drow, mdict)
                    doc_scope_map[did] = scope
                    live_doc_ids_by_scope.setdefault(scope, set()).add(did)
                    doc_dict = dict(drow)
                    doc_dict["scope_id"] = scope
                    eff_provider.upsert_doc(scope, doc_dict, meta=mdict)
                    touched_scopes.add(scope)
                    docs_synced += 1
            if has_epics_table:
                epic_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(epic_index)").fetchall()}
                for erow in conn.execute("SELECT * FROM epic_index").fetchall():
                    raw_sc = str(erow["scope_id"]).strip() if "scope_id" in epic_cols and erow["scope_id"] else ""
                    scope = cns_storage.normalize_scope_id(raw_sc) if raw_sc else (
                        cns_storage.SCOPE_LOCAL_PRIVATE if bool(erow["is_private"]) else cns_storage.SCOPE_PUBLIC
                    )
                    ed = dict(erow)
                    ed["scope_id"] = scope
                    epic_dir_val = str(ed.get("epic_dir") or "").strip()
                    if epic_dir_val:
                        live_epic_dirs_by_scope.setdefault(scope, set()).add(epic_dir_val)
                    eff_provider.upsert_epic(scope, ed)
                    touched_scopes.add(scope)
                    epics_synced += 1
            if has_cards_table:
                card_fts_text: dict[tuple[bool, int], tuple[str, str]] = {}
                for is_pub, ctbl in ((True, "card_fts_public"), (False, "card_fts_private")):
                    if ctbl not in existing:
                        continue
                    for frow in conn.execute(f"SELECT rowid, body, tokens_meta FROM {ctbl}").fetchall():
                        card_fts_text[(is_pub, int(frow[0]))] = (str(frow[1] or ""), str(frow[2] or ""))
                for crow in conn.execute("SELECT * FROM card_index").fetchall():
                    cd = dict(crow)
                    scope = _doc_row_scope_id(crow)
                    cd["scope_id"] = scope
                    path_val = str(cd.get("path") or "").strip()
                    if path_val:
                        live_card_paths_by_scope.setdefault(scope, set()).add(path_val)
                    b_txt, t_txt = card_fts_text.get((scope == cns_storage.SCOPE_PUBLIC, int(cd["rid"])), ("", ""))
                    eff_provider.upsert_card(scope, cd, body=b_txt, tokens_meta=t_txt)
                    touched_scopes.add(scope)
                    cards_synced += 1
            if has_edges_table:
                for edr in conn.execute("SELECT src_id, dst_id, rel, weight FROM edges").fetchall():
                    src_id = str(edr["src_id"])
                    dst_id = str(edr["dst_id"])
                    rel = str(edr["rel"])
                    src_scope = doc_scope_map.get(src_id)
                    dst_scope = doc_scope_map.get(dst_id)
                    if src_scope is None or dst_scope is None:
                        continue
                    if not eff_lattice.allows_downward_ref(src_scope, dst_scope):
                        continue
                    live_edges_by_scope.setdefault(src_scope, set()).add((src_id, dst_id, rel))
                    eff_provider.upsert_edge(
                        src_scope,
                        src_id,
                        dst_id,
                        rel,
                        float(edr["weight"]),
                        target_scope=dst_scope,
                    )
                    edges_synced += 1
        finally:
            conn.close()

    shards_mod = _load_recall_shards_module()
    list_known_fn = getattr(eff_provider, "list_known_scopes", None)
    known_scopes: set[str] = set(list_known_fn()) if callable(list_known_fn) else set()
    evicted_scopes: set[str] = set()
    for sc in sorted(known_scopes | touched_scopes):
        if hasattr(eff_provider, "is_unlocked") and not eff_provider.is_unlocked(sc):
            continue
        sconn = eff_provider.open_shard(sc)
        shard_dirty = False
        if has_docs_table:
            live_dids = live_doc_ids_by_scope.get(sc, set())
            prior_dids = {str(r[0]) for r in sconn.execute("SELECT doc_id FROM docs").fetchall()}
            for stale_did in sorted(prior_dids - live_dids):
                eff_provider.evict_doc_all_tables(sc, stale_did)
                shard_dirty = True
            for aux_tbl in ("doc_meta", "doc_chunks", "doc_vectors"):
                aux_ids = {str(r[0]) for r in sconn.execute(f"SELECT DISTINCT doc_id FROM {aux_tbl}").fetchall()}
                stale_aux = aux_ids - live_dids
                if stale_aux:
                    for stale_did in sorted(stale_aux):
                        sconn.execute(f"DELETE FROM {aux_tbl} WHERE doc_id = ?", (stale_did,))
                    shard_dirty = True
            if not shards_mod.is_fts_docs_dirty(sconn):
                fts_ids = {str(r[0]) for r in sconn.execute("SELECT DISTINCT doc_id FROM fts_docs").fetchall()}
                stale_fts = fts_ids - live_dids
                if stale_fts:
                    for stale_did in sorted(stale_fts):
                        sconn.execute("DELETE FROM fts_docs WHERE doc_id = ?", (stale_did,))
                    shard_dirty = True

            def _ep_admissible(ep_id: str, _sc: str = sc) -> bool:
                ep_sc = doc_scope_map.get(ep_id)
                return ep_sc is not None and eff_lattice.allows_downward_ref(_sc, ep_sc)

            stale_exposures = [
                (str(r[0]), str(r[1]), str(r[2]), str(r[3]))
                for r in sconn.execute(
                    "SELECT target_doc_id, src_id, dst_id, rel FROM recall_recent_exposures"
                ).fetchall()
                if not (_ep_admissible(str(r[0])) and _ep_admissible(str(r[1])) and _ep_admissible(str(r[2])))
            ]
            if stale_exposures:
                for tdid, src_id, dst_id, rel in stale_exposures:
                    sconn.execute(
                        "DELETE FROM recall_recent_exposures "
                        "WHERE target_doc_id = ? AND src_id = ? AND dst_id = ? AND rel = ?",
                        (tdid, src_id, dst_id, rel),
                    )
                shard_dirty = True
            stale_reinf = [
                (str(r[0]), str(r[1]), str(r[2]))
                for r in sconn.execute("SELECT src_id, dst_id, rel FROM edge_reinforcement").fetchall()
                if not (_ep_admissible(str(r[0])) and _ep_admissible(str(r[1])))
            ]
            if stale_reinf:
                for src_id, dst_id, rel in stale_reinf:
                    sconn.execute(
                        "DELETE FROM edge_reinforcement WHERE src_id = ? AND dst_id = ? AND rel = ?",
                        (src_id, dst_id, rel),
                    )
                shard_dirty = True
            stale_consumed = [
                (str(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4]))
                for r in sconn.execute(
                    "SELECT target_doc_id, src_id, dst_id, rel, source_scope FROM consumed_exposures"
                ).fetchall()
                if not (_ep_admissible(str(r[0])) and _ep_admissible(str(r[1])) and _ep_admissible(str(r[2])))
            ]
            if stale_consumed:
                for tdid, src_id, dst_id, rel, source_sc in stale_consumed:
                    sconn.execute(
                        "DELETE FROM consumed_exposures "
                        "WHERE target_doc_id = ? AND src_id = ? AND dst_id = ? AND rel = ? AND source_scope = ?",
                        (tdid, src_id, dst_id, rel, source_sc),
                    )
                shard_dirty = True
        if has_cards_table:
            live_cpaths = live_card_paths_by_scope.get(sc, set())
            prior_cpaths = {str(r[0]) for r in sconn.execute("SELECT path FROM card_index").fetchall()}
            for stale_path in sorted(prior_cpaths - live_cpaths):
                eff_provider.delete_card(sc, stale_path)
                shard_dirty = True
        if has_epics_table:
            live_edirs = live_epic_dirs_by_scope.get(sc, set())
            prior_edirs = {str(r[0]) for r in sconn.execute("SELECT epic_dir FROM epic_index").fetchall()}
            stale_edirs = prior_edirs - live_edirs
            if stale_edirs:
                for stale_edir in sorted(stale_edirs):
                    sconn.execute("DELETE FROM epic_index WHERE epic_dir = ?", (stale_edir,))
                shard_dirty = True
        if has_edges_table or has_docs_table:
            live_es = live_edges_by_scope.get(sc, set())
            prior_es = {
                (str(r[0]), str(r[1]), str(r[2]))
                for r in sconn.execute("SELECT src_id, dst_id, rel FROM shard_edges").fetchall()
            }
            stale_es = prior_es - live_es
            if stale_es:
                for src_id, dst_id, rel in sorted(stale_es):
                    sconn.execute(
                        "DELETE FROM shard_edges WHERE src_id = ? AND dst_id = ? AND rel = ?",
                        (src_id, dst_id, rel),
                    )
                shard_dirty = True
        if shard_dirty:
            sconn.commit()
            evicted_scopes.add(sc)

    for sc in sorted(touched_scopes | evicted_scopes):
        eff_provider.flush(sc)

    return {
        "scopes": sorted(touched_scopes),
        "docs_synced": docs_synced,
        "cards_synced": cards_synced,
        "epics_synced": epics_synced,
        "edges_synced": edges_synced,
    }


def ingest_store_into_shards(
    store: cns_storage.ArtifactStoreProvider,
    provider: Any,
    *,
    viewer: cns_storage.ViewerContext,
    prefix: str = "",
    mount_id: str | None = None,
    backend_id: str | None = None,
    lattice: cns_storage.ScopeLattice | None = None,
    mode: str | None = None,
    force_full: bool = False,
    revoked_scopes: Sequence[str] = (),
    doc_builder: Any = None,
    scope_floor: str | None = None,
) -> dict[str, Any]:
    """Incrementally ingest one ``ArtifactStoreProvider`` into per-scope shards via content hashes."""
    shards_mod = _load_recall_shards_module()
    return shards_mod.ingest_store_into_shards(
        store,
        provider,
        viewer=viewer,
        prefix=prefix,
        mount_id=mount_id,
        backend_id=backend_id,
        lattice=lattice,
        mode=mode,
        force_full=force_full,
        revoked_scopes=revoked_scopes,
        doc_builder=doc_builder,
        scope_floor=scope_floor,
    )


def sync_mounts_to_recall_shards(
    registry: cns_storage.StoreRegistry,
    provider: Any,
    *,
    viewer: cns_storage.ViewerContext,
    prefixes_by_mount: Mapping[str, str] | None = None,
    revoked_scopes: Sequence[str] = (),
    lattice: cns_storage.ScopeLattice | None = None,
    mode: str | None = None,
    force_full: bool = False,
    doc_builder: Any = None,
    sidecar_map: Mapping[str, str] | None = None,
    sidecar_ok: bool | None = None,
) -> dict[str, Any]:
    """Sweep all mounts in ``registry`` in lexicographic ``mount_id`` order into per-scope shards.

    Replaces POSIX-only stat-signature invalidation across heterogeneous backends
    (``git_plain``, ``companion_git``, ``sqlite_local``, plugins) using
    ``list_refs()`` delta comparison on ``(ref.uri, content_hash, version_token)``,
    immediate full-table eviction on ``trash``/``Locked``/``Redacted`` transitions,
    and ``provider.purge(scope_id)`` for revoked scopes.
    """
    shards_mod = _load_recall_shards_module()
    purged: list[str] = []
    revoked_set: set[str] = set()
    for raw_rev in revoked_scopes:
        rev_sc = cns_storage.validate_scope_id(raw_rev)
        provider.purge(rev_sc)
        purged.append(rev_sc)
        revoked_set.add(rev_sc)
    eff_viewer = viewer.restrict(viewer.visible - revoked_set) if revoked_set else viewer

    per_mount: dict[str, dict[str, Any]] = {}
    synced_mounts: list[str] = []
    totals = {
        "ingested": 0,
        "updated": 0,
        "skipped_unchanged": 0,
        "evicted": 0,
        "locked_evicted": 0,
        "redacted_evicted": 0,
        "edges_materialized": 0,
        "edges_rejected_priv06": 0,
        "reads_performed": 0,
    }
    reg_root = getattr(registry, "repo_root", None)
    if sidecar_map is None or sidecar_ok is None:
        if reg_root is not None:
            loaded_smap, loaded_sok = _load_sidecar_scope_map_fail_closed(Path(reg_root))
        else:
            loaded_smap, loaded_sok = {}, True
        eff_sidecar_map: Mapping[str, str] = sidecar_map if sidecar_map is not None else loaded_smap
        eff_sidecar_ok = bool(sidecar_ok) if sidecar_ok is not None else loaded_sok
    else:
        eff_sidecar_map = sidecar_map
        eff_sidecar_ok = bool(sidecar_ok)
    wrap_sidecar = reg_root is not None
    if not eff_sidecar_ok:
        return {
            "mounts_synced": [],
            "per_mount": {},
            "purged_scopes": sorted(set(purged)),
            "fail_closed": True,
            **{f"total_{k}": v for k, v in totals.items()},
        }

    repo_scope_floor = _effective_default_repo_scope_floor(registry)
    ordered_mounts = registry.list_mounts()
    for mid in ordered_mounts:
        reg = registry.get_mount(mid)
        eff_mount_floor = (
            _clamp_scope_with_floor_or_none(reg.default_scope, repo_scope_floor, lattice)
            if repo_scope_floor
            else reg.default_scope
        )
        caps = reg.provider.capabilities()
        is_default_git_plain = (
            mid == cns_storage.DEFAULT_MOUNT
            and caps.backend_id == cns_storage.DEFAULT_BACKEND
        )
        can_see_mount = eff_mount_floor is not None and (
            eff_viewer.can_see(eff_mount_floor)
            or (is_default_git_plain and eff_viewer.can_see(cns_storage.SCOPE_LOCAL_PRIVATE))
        )
        if not can_see_mount:
            continue
        pfx = str((prefixes_by_mount or {}).get(mid, ""))
        if wrap_sidecar:
            mount_root_p = getattr(reg, "root_path", None)
            indexed_state: dict[tuple[str, str], tuple[str, str]] | None = None
            enable_read_cache = False
            if mount_root_p is None:
                enable_read_cache = True
                if not force_full:
                    indexed_state = {}
                    mount_uri_pfx = f"cns://{caps.backend_id}/{mid}/"
                    for sc_vis in sorted(eff_viewer.visible):
                        try:
                            st_map = provider.get_ingest_state(sc_vis, mode=mode)
                        except Exception:  # noqa: BLE001 — fail closed (re-read) on shard state error
                            st_map = {}
                        for u_key, u_info in st_map.items():
                            if u_key.startswith(mount_uri_pfx) and (
                                not pfx
                                or u_key[len(mount_uri_pfx) :] == pfx
                                or u_key[len(mount_uri_pfx) :].startswith(f"{pfx}/")
                            ):
                                ch = str(u_info.get("content_hash") or "")
                                vt = str(u_info.get("version_token") or "")
                                if ch and vt:
                                    indexed_state[(u_key, sc_vis)] = (ch, vt)
            store_for_ingest: Any = _SidecarNarrowingStoreWrapper(
                reg.provider,
                repo_root=Path(reg_root),
                mount_root_path=mount_root_p,
                scope_map=eff_sidecar_map,
                sidecar_ok=eff_sidecar_ok,
                scope_floor=eff_mount_floor,
                lattice=lattice,
                indexed_state=indexed_state,
                enable_single_pass_read_cache=enable_read_cache,
            )
            eff_ingest_floor: str | None = None if is_default_git_plain else eff_mount_floor
        else:
            store_for_ingest = reg.provider
            eff_ingest_floor = eff_mount_floor
        res = shards_mod.ingest_store_into_shards(
            store_for_ingest,
            provider,
            viewer=eff_viewer,
            prefix=pfx,
            mount_id=mid,
            backend_id=caps.backend_id,
            lattice=lattice,
            mode=mode,
            force_full=force_full,
            doc_builder=doc_builder,
            scope_floor=eff_ingest_floor,
        )
        synced_mounts.append(mid)
        per_mount[mid] = res
        for k in totals:
            totals[k] += int(res.get(k) or 0)

    return {
        "mounts_synced": synced_mounts,
        "per_mount": per_mount,
        "purged_scopes": sorted(set(purged)),
        **{f"total_{k}": v for k, v in totals.items()},
    }


def query_recall_sharded(
    repo_root: Path | str,
    query: str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    exclude_private: bool | None = None,
    scopes: Sequence[str] | str | None = None,
    is_static_export: bool = False,
    limit: int = 12,
    epic: str | None = None,
    reviewed_only: bool = False,
    rrf_k: int = DEFAULT_RRF_K,
    provider: Any = None,
) -> dict[str, Any]:
    """Query strictly per-scope isolated shards with scope-invariant RRF fusion."""
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=True,
    )
    shards_mod = _load_recall_shards_module()
    eff_provider = provider if provider is not None else open_recall_shard_provider(repo_root)
    return shards_mod.query_visible_shards(
        eff_provider,
        eff_viewer,
        query,
        top_k=max(1, int(limit)),
        epic=epic,
        reviewed_only=bool(reviewed_only),
        rrf_k=rrf_k,
    )


def aggregate_epic_index_sharded(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
    exclude_private: bool | None = None,
    scopes: Sequence[str] | str | None = None,
    is_static_export: bool = False,
    status: str | None = None,
    include_complete: bool = False,
    provider: Any = None,
) -> dict[str, Any]:
    """Aggregate ``epic_index`` counts strictly over visible, unlocked per-scope shards."""
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    shards_mod = _load_recall_shards_module()
    eff_provider = provider if provider is not None else open_recall_shard_provider(repo_root)
    return shards_mod.aggregate_epic_index(
        eff_provider,
        eff_viewer,
        status=status,
        include_complete=bool(include_complete),
    )


_GRAPH_DOC_COLUMNS: tuple[str, ...] = (
    "doc_id",
    "kind",
    "epic_id",
    "card_id",
    "title",
    "status",
    "provenance_tier",
    "review_status",
    "rel_path",
    "mtime_ns",
    "updated_epoch",
    "visibility",
    "is_private",
    "scope_id",
)


def _graph_doc_select_sql(conn: sqlite3.Connection, *, include_mount_id: bool = False) -> str:
    """Return explicit non-``body`` column list present on ``docs`` for graph export."""
    avail = _table_columns(conn, "docs")
    want = list(_GRAPH_DOC_COLUMNS)
    if include_mount_id:
        want.append("mount_id")
    cols = [c for c in want if c in avail]
    if not cols:
        return "doc_id"
    return ", ".join(cols)


def _read_hebbian_graph_rows(
    conn: sqlite3.Connection,
    table_name: str,
    dest: dict[tuple[str, str, str], tuple[float, float, str, float]],
) -> None:
    """Read Hebbian edge reinforcement rows safely on both pre-v2.8.1 and v2.8.1+ DBs."""
    cols = _table_columns(conn, table_name)
    if not cols:
        return
    has_source = "source" in cols
    has_organic = "organic_hits" in cols
    sel_parts = ["src_id", "dst_id", "rel", "hits", "last_traversed_epoch"]
    if has_source:
        sel_parts.append("source")
    if has_organic:
        sel_parts.append("organic_hits")
    for hrow in conn.execute(f"SELECT {', '.join(sel_parts)} FROM {table_name}").fetchall():
        hkey = (str(hrow["src_id"]), str(hrow["dst_id"]), str(hrow["rel"]))
        h_hits = float(hrow["hits"])
        h_ep = float(hrow["last_traversed_epoch"])
        h_src = str(hrow["source"] or "organic") if has_source else "organic"
        h_org = float(hrow["organic_hits"] or 0.0) if has_organic else 0.0
        prev_h = dest.get(hkey)
        if prev_h is None:
            dest[hkey] = (h_hits, h_ep, h_src, h_org)
        else:
            p_hits, p_ep, p_src, p_org = prev_h
            keep_live_src = (
                p_src if (h_src == "backfill" and p_src and p_src != "backfill" and p_org > 0.0) else h_src
            )
            if h_ep > p_ep or (h_ep == p_ep and (h_org > p_org or h_hits > p_hits)):
                dest[hkey] = (h_hits, h_ep, keep_live_src, max(h_org, p_org))
            elif h_org > p_org:
                dest[hkey] = (p_hits, p_ep, keep_live_src, h_org)


def _compute_top_shared_paths(
    *,
    allowed_nodes: set[str],
    doc_records: Mapping[str, Mapping[str, Any]],
    doc_meta_by_id: Mapping[str, Mapping[str, Any]] | None,
    private_flags: Mapping[str, bool],
    eff_exclude_private: bool,
    root: Path | None = None,
    mount_registry: Any = None,
    live_sidecar_map: Mapping[str, str] | None = None,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Compute privacy-filtered cross-epic ``owns_paths`` hotspots strictly over ``allowed_nodes``."""
    if not doc_meta_by_id or limit <= 0:
        return []
    path_epics: dict[str, set[str]] = {}
    path_cards: dict[str, set[str]] = {}
    priv_policy: dict[str, Any] = {}
    priv_prefixes: list[str] = []
    if eff_exclude_private and root is not None:
        try:
            priv_policy, _p_ids, priv_prefixes, _p_paths, _p_streams = _collect_private_scope(root)
        except Exception:  # noqa: BLE001
            priv_policy, priv_prefixes = {}, []
    has_non_public_mount = (
        _registry_has_non_public_posix_mount(mount_registry)
        if (eff_exclude_private and mount_registry is not None)
        else False
    )
    non_public_mount_ids: set[str] = set()
    if eff_exclude_private and mount_registry is not None:
        try:
            for mid in mount_registry.list_mounts():
                mreg = mount_registry.get_mount(mid)
                if str(getattr(mreg, "default_scope", "") or "") != cns_storage.SCOPE_PUBLIC:
                    non_public_mount_ids.add(str(mid))
        except Exception:  # noqa: BLE001
            pass
    mount_scope_cache: dict[str, bool] = {}
    sidecar_lookup = dict(live_sidecar_map) if (eff_exclude_private and live_sidecar_map) else {}

    for did in sorted(allowed_nodes):
        if eff_exclude_private and private_flags.get(did, False):
            continue
        md = doc_meta_by_id.get(did)
        if not isinstance(md, Mapping):
            continue
        raw_paths = md.get("owns_paths")
        if not isinstance(raw_paths, (list, tuple)):
            continue
        drow = doc_records.get(did) or {}
        ep_id = str(drow.get("epic_id") or "").strip()
        if not ep_id:
            continue
        seen_for_doc: set[str] = set()
        for raw_p in raw_paths:
            clean = str(raw_p or "").strip().replace("\\", "/")
            while clean.startswith("./"):
                clean = clean[2:]
            clean = clean.lstrip("/")
            if not clean or clean in seen_for_doc:
                continue
            if ".." in clean.split("/"):
                continue
            if eff_exclude_private:
                low_clean = clean.lower()
                if (
                    _is_local_private_rel_posix(clean)
                    or low_clean == "internal"
                    or low_clean.startswith("internal/")
                    or low_clean == ".private-provenance"
                    or low_clean.startswith(".private-provenance/")
                ):
                    continue
                if priv_prefixes and _rel_matches_private_prefixes(clean, priv_prefixes, priv_policy):
                    continue
                if sidecar_lookup:
                    sc_ov = _sidecar_scope_for_rel(clean, sidecar_lookup)
                    if sc_ov == _SCOPE_CONFLICT or (sc_ov is not None and sc_ov != cns_storage.SCOPE_PUBLIC):
                        continue
                if non_public_mount_ids and ":" in clean:
                    pfx = clean.split(":", 1)[0]
                    if pfx in non_public_mount_ids:
                        continue
                if has_non_public_mount and mount_registry is not None and root is not None:
                    is_priv_m = mount_scope_cache.get(clean)
                    if is_priv_m is None:
                        m_ov = _mount_default_scope_for_path(mount_registry, root / clean)
                        is_priv_m = bool(
                            m_ov == _SCOPE_CONFLICT
                            or (m_ov is not None and m_ov != cns_storage.SCOPE_PUBLIC)
                        )
                        mount_scope_cache[clean] = is_priv_m
                    if is_priv_m:
                        continue
            seen_for_doc.add(clean)
            path_epics.setdefault(clean, set()).add(ep_id)
            path_cards.setdefault(clean, set()).add(did)

    entries: list[dict[str, Any]] = []
    for path_str, epics_set in path_epics.items():
        if len(epics_set) < 2:
            continue
        cards_sorted = sorted(path_cards[path_str])
        epics_sorted = sorted(epics_set)
        entries.append(
            {
                "path": path_str,
                "epic_count": len(epics_sorted),
                "card_count": len(cards_sorted),
                "epics": epics_sorted,
                "sample_node_ids": cards_sorted[:6],
            }
        )
    entries.sort(key=lambda e: (-int(e["epic_count"]), -int(e["card_count"]), str(e["path"])))
    return entries[: int(limit)]


def _assemble_recall_graph_payload(
    *,
    root: Path,
    eff_viewer: cns_storage.ViewerContext,
    eff_exclude_private: bool,
    eff_static: bool,
    doc_records: Mapping[str, Mapping[str, Any]],
    allowed_nodes: set[str],
    doc_scopes: Mapping[str, str],
    private_flags: Mapping[str, bool],
    raw_edges: Sequence[tuple[str, str, str, float]],
    hebbian_rows: Mapping[tuple[str, str, str], tuple[Any, ...]],
    now_epoch: float,
    visibility_decision: str,
    doc_meta_by_id: Mapping[str, Mapping[str, Any]] | None = None,
    mount_registry: Any = None,
    live_sidecar_map: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build privacy-filtered Hebbian GraphRAG visualization payload from pre-filtered nodes & edges."""
    # Canonicalize undirected/symmetric edges (owns_paths, contradicts) so each pair is rendered once,
    # while preserving direction for directed semantic edges.
    merged_edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    for src, dst, rel, base_wt in raw_edges:
        if src not in allowed_nodes or dst not in allowed_nodes or src == dst:
            continue
        is_sym = rel in _SYMMETRIC_RELATIONS
        c_src, c_dst = (src, dst) if (not is_sym or src <= dst) else (dst, src)

        candidates: list[tuple[float, float, str, float]] = []
        for h_entry in (hebbian_rows.get((src, dst, rel)), hebbian_rows.get((dst, src, rel)) if is_sym else None):
            if h_entry is None:
                continue
            if len(h_entry) >= 4:
                candidates.append((float(h_entry[0]), float(h_entry[1]), str(h_entry[2] or "organic"), float(h_entry[3])))
            else:
                candidates.append((float(h_entry[0]), float(h_entry[1]), "organic", 0.0))

        decayed_hits = 0.0
        decayed_organic = 0.0
        edge_source = ""
        boost = 1.0
        last_ep: float | None = None
        for cand_hits, cand_ep, cand_src, cand_org in candidates:
            c_dec, c_boost = compute_hebbian_edge_boost(
                cand_hits,
                last_traversed_epoch=cand_ep,
                now_epoch=now_epoch,
            )
            if cand_org > 0.0:
                c_org_dec, _ = compute_hebbian_edge_boost(
                    cand_org,
                    last_traversed_epoch=cand_ep,
                    now_epoch=now_epoch,
                )
            else:
                c_org_dec = 0.0
            if (
                last_ep is None
                or c_boost > boost
                or (c_boost == boost and (c_dec > decayed_hits or (c_dec == decayed_hits and cand_ep > last_ep)))
            ):
                decayed_hits = c_dec
                boost = c_boost
                last_ep = float(cand_ep)
                if not (edge_source and edge_source != "backfill" and decayed_organic > 0.0 and cand_src == "backfill"):
                    edge_source = cand_src
            if c_org_dec > decayed_organic:
                decayed_organic = c_org_dec
                if cand_src and cand_src != "backfill":
                    edge_source = cand_src

        eff_wt = float(base_wt) * float(boost)
        is_reinforced = bool(boost > 1.0001)
        if not is_reinforced and last_ep is None:
            edge_source = ""
            decayed_organic = 0.0
        is_live_recall = bool(decayed_organic > 0.0)
        key = (c_src, c_dst, rel)
        prev = merged_edges.get(key)
        if prev is None:
            src_ep = str(doc_records[c_src].get("epic_id") or "")
            dst_ep = str(doc_records[c_dst].get("epic_id") or "")
            cross_epic = bool(src_ep and dst_ep and src_ep != dst_ep)
            merged_edges[key] = {
                "from": c_src,
                "to": c_dst,
                "rel": rel,
                "symmetric": is_sym,
                "base_weight": round(float(base_wt), 4),
                "hebbian_boost": round(float(boost), 4),
                "hebbian_hits": round(float(decayed_hits), 3),
                "organic_hits": round(float(decayed_organic), 3),
                "source": edge_source,
                "is_live_recall": is_live_recall,
                "effective_weight": round(float(eff_wt), 4),
                "last_traversed_epoch": round(last_ep, 2) if last_ep is not None else None,
                "reinforced": is_reinforced,
                "cross_epic": cross_epic,
            }
        else:
            if float(base_wt) > float(prev["base_weight"]):
                prev["base_weight"] = round(float(base_wt), 4)
            if float(boost) > float(prev["hebbian_boost"]):
                prev["hebbian_boost"] = round(float(boost), 4)
                prev["reinforced"] = is_reinforced
            if float(decayed_hits) > float(prev["hebbian_hits"]):
                prev["hebbian_hits"] = round(float(decayed_hits), 3)
            if float(decayed_organic) > float(prev["organic_hits"]):
                prev["organic_hits"] = round(float(decayed_organic), 3)
                prev["is_live_recall"] = bool(decayed_organic > 0.0)
            if edge_source and (
                not prev["source"]
                or (prev["source"] == "backfill" and edge_source != "backfill")
            ):
                prev["source"] = edge_source
            if float(eff_wt) > float(prev["effective_weight"]):
                prev["effective_weight"] = round(float(eff_wt), 4)
            if last_ep is not None and (
                prev["last_traversed_epoch"] is None or last_ep > float(prev["last_traversed_epoch"])
            ):
                prev["last_traversed_epoch"] = round(last_ep, 2)

    edges_out = sorted(
        merged_edges.values(),
        key=lambda e: (-float(e["hebbian_boost"]), -float(e["effective_weight"]), e["rel"], e["from"], e["to"]),
    )

    degree_map: dict[str, int] = {}
    reinf_deg_map: dict[str, int] = {}
    node_max_boost: dict[str, float] = {}
    by_rel: dict[str, int] = {}
    reinforced_edges = 0
    live_reinforced_edges = 0
    backfill_reinforced_edges = 0
    cross_epic_edges = 0
    max_global_boost = 1.0

    for edge in edges_out:
        u = str(edge["from"])
        v = str(edge["to"])
        rel = str(edge["rel"])
        b_val = float(edge["hebbian_boost"])
        degree_map[u] = degree_map.get(u, 0) + 1
        degree_map[v] = degree_map.get(v, 0) + 1
        by_rel[rel] = by_rel.get(rel, 0) + 1
        if edge["reinforced"]:
            reinforced_edges += 1
            if edge["is_live_recall"]:
                live_reinforced_edges += 1
            else:
                backfill_reinforced_edges += 1
            reinf_deg_map[u] = reinf_deg_map.get(u, 0) + 1
            reinf_deg_map[v] = reinf_deg_map.get(v, 0) + 1
        if edge["cross_epic"]:
            cross_epic_edges += 1
        if b_val > node_max_boost.get(u, 1.0):
            node_max_boost[u] = b_val
        if b_val > node_max_boost.get(v, 1.0):
            node_max_boost[v] = b_val
        if b_val > max_global_boost:
            max_global_boost = b_val

    nodes_out: list[dict[str, Any]] = []
    by_kind: dict[str, int] = {}
    by_provenance: dict[str, int] = {}
    epics_seen: set[str] = set()

    for did in sorted(allowed_nodes):
        drow = doc_records[did]
        kind = str(drow.get("kind") or "doc")
        epic_id = str(drow.get("epic_id") or "")
        card_id = str(drow.get("card_id") or "")
        prov = str(drow.get("provenance_tier") or "unverified_claim")
        rev = str(drow.get("review_status") or "unreviewed")
        deg = degree_map.get(did, 0)
        rdeg = reinf_deg_map.get(did, 0)
        mboost = round(node_max_boost.get(did, 1.0), 4)
        by_kind[kind] = by_kind.get(kind, 0) + 1
        by_provenance[prov] = by_provenance.get(prov, 0) + 1
        if epic_id:
            epics_seen.add(epic_id)
        item_uid = f"{epic_id}/{card_id}" if kind == "card" and epic_id and card_id else ""
        nodes_out.append(
            {
                "id": did,
                "kind": kind,
                "epic_id": epic_id,
                "card_id": card_id,
                "item_uid": item_uid,
                "title": str(drow.get("title") or card_id or did),
                "status": str(drow.get("status") or ""),
                "provenance_tier": prov,
                "review_status": rev,
                "rel_path": str(drow.get("rel_path") or ""),
                "updated_epoch": round(float(drow.get("updated_epoch") or 0.0), 2),
                "is_private": bool(private_flags.get(did, False)),
                "scope_id": str(doc_scopes.get(did) or cns_storage.SCOPE_PUBLIC),
                "degree": deg,
                "reinforced_degree": rdeg,
                "max_boost": mboost,
            }
        )

    top_shared_paths = _compute_top_shared_paths(
        allowed_nodes=allowed_nodes,
        doc_records=doc_records,
        doc_meta_by_id=doc_meta_by_id,
        private_flags=private_flags,
        eff_exclude_private=eff_exclude_private,
        root=root,
        mount_registry=mount_registry,
        live_sidecar_map=live_sidecar_map,
        limit=15,
    )
    connected_nodes = sum(1 for n in nodes_out if int(n["degree"]) > 0)
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "index_available": True,
        "nodes": nodes_out,
        "edges": edges_out,
        "stats": {
            "total_nodes": len(nodes_out),
            "connected_nodes": connected_nodes,
            "isolated_nodes": len(nodes_out) - connected_nodes,
            "total_edges": len(edges_out),
            "reinforced_edges": reinforced_edges,
            "live_reinforced_edges": live_reinforced_edges,
            "backfill_reinforced_edges": backfill_reinforced_edges,
            "cross_epic_edges": cross_epic_edges,
            "max_boost": round(max_global_boost, 4),
            "half_life_days": float(DEFAULT_HEBBIAN_HALF_LIFE_DAYS),
            "max_possible_boost": float(DEFAULT_HEBBIAN_MAX_BOOST),
            "epic_count": len(epics_seen),
            "epics": sorted(epics_seen),
            "by_kind": by_kind,
            "by_rel": by_rel,
            "by_provenance": by_provenance,
            "top_shared_paths": top_shared_paths,
        },
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "source_id": cns_config.format_source_id(root, "recall_graph"),
            "exclude_private": bool(eff_exclude_private),
            "is_static_export": bool(eff_static),
            "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            "visible_scopes": sorted(eff_viewer.visible),
            "visibility_decision": visibility_decision,
            "generated_epoch": round(float(now_epoch), 2),
        },
    }


def _empty_recall_graph_payload(
    *,
    root: Path,
    eff_viewer: cns_storage.ViewerContext,
    eff_exclude_private: bool,
    eff_static: bool,
    visibility_decision: str,
    now_epoch: float,
    index_available: bool = False,
) -> dict[str, Any]:
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "index_available": bool(index_available),
        "nodes": [],
        "edges": [],
        "stats": {
            "total_nodes": 0,
            "connected_nodes": 0,
            "isolated_nodes": 0,
            "total_edges": 0,
            "reinforced_edges": 0,
            "live_reinforced_edges": 0,
            "backfill_reinforced_edges": 0,
            "cross_epic_edges": 0,
            "max_boost": 1.0,
            "half_life_days": float(DEFAULT_HEBBIAN_HALF_LIFE_DAYS),
            "max_possible_boost": float(DEFAULT_HEBBIAN_MAX_BOOST),
            "epic_count": 0,
            "epics": [],
            "by_kind": {},
            "by_rel": {},
            "by_provenance": {},
            "top_shared_paths": [],
        },
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "source_id": cns_config.format_source_id(root, "recall_graph"),
            "exclude_private": bool(eff_exclude_private),
            "is_static_export": bool(eff_static),
            "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            "visible_scopes": sorted(eff_viewer.visible),
            "visibility_decision": visibility_decision,
            "generated_epoch": round(float(now_epoch), 2),
        },
    }


def _export_recall_graph_via_shard_provider(
    *,
    root: Path,
    shard_provider: Any,
    eff_viewer: cns_storage.ViewerContext,
    eff_exclude_private: bool,
    eff_static: bool,
    gate_base: str,
    now_epoch: float,
    lattice: cns_storage.ScopeLattice | None = None,
    live_sidecar_map: Mapping[str, str] | None = None,
    live_sidecar_ok: bool | None = None,
    mount_registry: Any = None,
) -> dict[str, Any]:
    """Read-only privacy-isolated Hebbian GraphRAG export over per-scope recall shards."""
    shards_mod = _load_recall_shards_module()
    eff_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
    if live_sidecar_map is None or live_sidecar_ok is None or mount_registry is None:
        loaded_map, loaded_ok, loaded_reg, loaded_mounts_ok, _loaded_non_pub = (
            _load_live_card_index_scope_guards(root)
        )
        eff_sidecar_map: Mapping[str, str] = live_sidecar_map if live_sidecar_map is not None else loaded_map
        eff_sidecar_ok = loaded_ok if live_sidecar_ok is None else bool(live_sidecar_ok)
        eff_mreg_loaded = mount_registry if mount_registry is not None else loaded_reg
        eff_mounts_ok = True if mount_registry is not None else loaded_mounts_ok
    else:
        eff_sidecar_map = live_sidecar_map
        eff_sidecar_ok = bool(live_sidecar_ok)
        eff_mreg_loaded = mount_registry
        eff_mounts_ok = True

    if not eff_sidecar_ok or not eff_mounts_ok:
        return _empty_recall_graph_payload(
            root=root,
            eff_viewer=eff_viewer,
            eff_exclude_private=eff_exclude_private,
            eff_static=eff_static,
            visibility_decision="deny_private_doc",
            now_epoch=now_epoch,
            index_available=False,
        )

    repo_scope_floor = _effective_default_repo_scope_floor(eff_mreg_loaded)
    eff_has_non_public_mount = (
        _registry_has_non_public_posix_mount(eff_mreg_loaded)
        if eff_mreg_loaded is not None
        else False
    )
    shard_doc_mount_cache: dict[str, str | None] = {}
    repo_root_res = Path(os.path.realpath(str(root)))
    mount_roots: dict[str, Path] = {}
    if eff_sidecar_map and eff_mreg_loaded is not None:
        try:
            for mid in eff_mreg_loaded.list_mounts():
                mreg = eff_mreg_loaded.get_mount(mid)
                m_rp = getattr(mreg, "root_path", None)
                if m_rp is not None:
                    mount_roots[str(mid)] = Path(os.path.realpath(str(m_rp)))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Ignoring mount root resolution error during sharded recall graph export: %s", exc)
            mount_roots = {}

    visible_shards = shards_mod._visible_unlocked_shards(shard_provider, eff_viewer)
    doc_records: dict[str, dict[str, Any]] = {}
    doc_meta_all: dict[str, dict[str, Any]] = {}
    doc_scopes: dict[str, str] = {}
    private_flags: dict[str, bool] = {}
    allowed_nodes: set[str] = set()
    raw_shard_edges: list[tuple[str, str, str, float, str]] = []
    hebbian_rows: dict[tuple[str, str, str], tuple[float, float, str, float]] = {}

    for sc in visible_shards:
        sconn = shard_provider.open_shard(sc)
        shard_tables = _get_existing_tables(sconn)
        shard_meta_by_id: dict[str, dict[str, Any]] = {}
        if "doc_meta" in shard_tables:
            for mrow in sconn.execute("SELECT doc_id, meta_json FROM doc_meta").fetchall():
                try:
                    parsed_m = json.loads(str(mrow["meta_json"] or "{}"))
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.debug("Ignoring invalid shard doc_meta JSON: %s", exc)
                    parsed_m = {}
                shard_meta_by_id[str(mrow["doc_id"])] = parsed_m if isinstance(parsed_m, dict) else {}
        doc_cols_sql = _graph_doc_select_sql(sconn, include_mount_id=True)
        for drow in sconn.execute(f"SELECT {doc_cols_sql} FROM docs WHERE scope_id = ?", (sc,)).fetchall():
            dd = dict(drow)
            did = str(dd["doc_id"])
            if str(dd.get("scope_id")) != sc:
                continue
            rel_p_sh = str(dd.get("rel_path") or "").replace("\\", "/").lstrip("/")
            doc_mount_id = str(dd.get("mount_id") or "")
            eff_sh_floor = (
                None
                if (
                    rel_p_sh
                    and doc_mount_id in ("", cns_storage.DEFAULT_MOUNT)
                    and _is_local_private_rel_posix(rel_p_sh)
                )
                else repo_scope_floor
            )
            eff_doc_sc = _clamp_scope_with_floor_or_none(sc, eff_sh_floor, eff_lattice)
            if eff_doc_sc is None:
                continue
            if eff_has_non_public_mount and eff_mreg_loaded is not None:
                if rel_p_sh and not os.path.isabs(rel_p_sh):
                    if rel_p_sh not in shard_doc_mount_cache:
                        shard_doc_mount_cache[rel_p_sh] = _mount_default_scope_for_path(
                            eff_mreg_loaded, root / rel_p_sh
                        )
                    m_ov_sh = shard_doc_mount_cache[rel_p_sh]
                    if m_ov_sh == _SCOPE_CONFLICT:
                        continue
                    if m_ov_sh is not None:
                        eff_doc_sc = _clamp_scope_with_floor_or_none(eff_doc_sc, m_ov_sh, eff_lattice)
                        if eff_doc_sc is None:
                            continue
            if eff_sidecar_map:
                sc_ov = _sidecar_scope_for_shard_doc(
                    dd,
                    shard_meta_by_id.get(did),
                    repo_root_res=repo_root_res,
                    mount_roots=mount_roots,
                    scope_map=eff_sidecar_map,
                )
                if sc_ov == _SCOPE_CONFLICT:
                    continue
                if sc_ov is not None:
                    eff_doc_sc = _clamp_scope_with_floor_or_none(eff_doc_sc, sc_ov, eff_lattice)
                    if eff_doc_sc is None:
                        continue
            if not eff_viewer.can_see(eff_doc_sc):
                continue
            doc_records[did] = dd
            if did in shard_meta_by_id:
                doc_meta_all[did] = shard_meta_by_id[did]
            doc_scopes[did] = eff_doc_sc
            private_flags[did] = bool(eff_doc_sc != cns_storage.SCOPE_PUBLIC or int(dd.get("is_private") or 0))
            allowed_nodes.add(did)

        if "shard_edges" in shard_tables:
            for erow in sconn.execute("SELECT src_id, dst_id, rel, weight FROM shard_edges").fetchall():
                raw_shard_edges.append(
                    (str(erow["src_id"]), str(erow["dst_id"]), str(erow["rel"]), float(erow["weight"]), sc)
                )
        if "edge_reinforcement" in shard_tables:
            _read_hebbian_graph_rows(sconn, "edge_reinforcement", hebbian_rows)

    filtered_edges: list[tuple[str, str, str, float]] = []
    for src, dst, rel, wt, shard_sc in raw_shard_edges:
        if src not in allowed_nodes or dst not in allowed_nodes:
            continue
        src_sc = doc_scopes.get(src)
        dst_sc = doc_scopes.get(dst)
        if src_sc is None or dst_sc is None or src_sc != shard_sc:
            continue
        if not eff_lattice.allows_downward_ref(src_sc, dst_sc):
            continue
        filtered_edges.append((src, dst, rel, wt))

    return _assemble_recall_graph_payload(
        root=root,
        eff_viewer=eff_viewer,
        eff_exclude_private=eff_exclude_private,
        eff_static=eff_static,
        doc_records=doc_records,
        allowed_nodes=allowed_nodes,
        doc_scopes=doc_scopes,
        private_flags=private_flags,
        raw_edges=filtered_edges,
        hebbian_rows=hebbian_rows,
        now_epoch=now_epoch,
        visibility_decision=gate_base,
        doc_meta_by_id=doc_meta_all,
        mount_registry=eff_mreg_loaded,
        live_sidecar_map=eff_sidecar_map,
    )


def collect_card_hebbian_boosts(
    repo_root: Path | str,
    *,
    exclude_private: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
    now_epoch: float | None = None,
) -> dict[str, float]:
    """Return PRIV-06 scope-filtered Hebbian boost multipliers ``{card_uid_or_id: boost}`` in ``[1.0, 2.0]``."""
    try:
        graph = export_recall_graph(
            repo_root,
            exclude_private=exclude_private,
            viewer=viewer,
            refresh=False,
            now_epoch=now_epoch,
        )
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(graph, Mapping) or not isinstance(graph.get("nodes"), list):
        return {}
    out: dict[str, float] = {}
    for node in graph["nodes"]:
        if not isinstance(node, Mapping) or str(node.get("kind") or "") != "card":
            continue
        raw_boost = node.get("max_boost")
        try:
            b_val = max(1.0, min(2.0, float(raw_boost if raw_boost is not None else 1.0)))
        except (TypeError, ValueError):
            continue
        if b_val <= 1.0:
            continue
        uid = str(node.get("item_uid") or "").strip()
        cid = str(node.get("card_id") or "").strip()
        if uid:
            out[uid] = max(out.get(uid, 1.0), b_val)
        if cid:
            out[cid] = max(out.get(cid, 1.0), b_val)
    return out


def export_recall_graph(
    repo_root: Path | str,
    *,
    exclude_private: bool | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    scopes: Sequence[str] | str | None = None,
    is_static_export: bool = False,
    refresh: bool = False,
    now_epoch: float | None = None,
    shard_provider: Any = None,
    lattice: cns_storage.ScopeLattice | None = None,
) -> dict[str, Any]:
    """Export the privacy-partitioned Hebbian GraphRAG network (nodes, weighted edges, and decayed boosts).

    Never reinforces traversed edges or records query exposures (``recall_recent_exposures_*``).
    When ``refresh=True`` for a full local viewer (not ``exclude_private`` or ``is_static_export``),
    the underlying index refresh may perform the one-time idempotent historical backfill of
    already-completed cards' verified citations.
    """
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_static = bool(is_static_export) or bool(eff_viewer.is_static_export)
    eff_exclude_private = eff_static or eff_viewer.visible.issubset({cns_storage.SCOPE_PUBLIC})
    eff_now = float(now_epoch) if now_epoch is not None else datetime.now(timezone.utc).timestamp()
    root = _resolve_repo_root(repo_root)

    gate_base = evaluate_recall_visibility_gate(
        is_static_export=eff_static,
        exclude_private=eff_exclude_private,
        doc_is_private=False,
        bridge_has_private_hop=False,
        viewer=eff_viewer,
    )
    if gate_base == "deny_static_export":
        return _empty_recall_graph_payload(
            root=root,
            eff_viewer=eff_viewer,
            eff_exclude_private=eff_exclude_private,
            eff_static=True,
            visibility_decision=gate_base,
            now_epoch=eff_now,
            index_available=False,
        )
    if not eff_viewer.visible:
        return _empty_recall_graph_payload(
            root=root,
            eff_viewer=eff_viewer,
            eff_exclude_private=True,
            eff_static=False,
            visibility_decision="deny_private_doc",
            now_epoch=eff_now,
            index_available=False,
        )

    if shard_provider is not None:
        return _export_recall_graph_via_shard_provider(
            root=root,
            shard_provider=shard_provider,
            eff_viewer=eff_viewer,
            eff_exclude_private=eff_exclude_private,
            eff_static=eff_static,
            gate_base=gate_base,
            now_epoch=eff_now,
            lattice=lattice,
        )

    live_sidecar_map, live_sidecar_ok, live_reg, live_mounts_ok, _live_non_pub = (
        _load_live_card_index_scope_guards(root)
    )
    if not live_sidecar_ok or not live_mounts_ok:
        return _empty_recall_graph_payload(
            root=root,
            eff_viewer=eff_viewer,
            eff_exclude_private=eff_exclude_private,
            eff_static=eff_static,
            visibility_decision="deny_private_doc",
            now_epoch=eff_now,
            index_available=False,
        )

    db_missing_or_needs_mig = False
    if not refresh:
        with recall_index_lock(root):
            chk_conn = _open_recall_db(root, create=False)
            if chk_conn is None:
                db_missing_or_needs_mig = True
            else:
                try:
                    db_missing_or_needs_mig = _db_needs_migration(chk_conn)
                finally:
                    chk_conn.close()
    if refresh or db_missing_or_needs_mig:
        try:
            build_or_refresh_recall_index(
                root,
                force=bool(db_missing_or_needs_mig and not refresh),
                backfill_hebbian=bool(not eff_exclude_private and not eff_static),
            )
        except (RecallError, OSError, sqlite3.OperationalError) as exc:
            _LOGGER.warning("Skipping recall index refresh for graph export: %s", exc)

    eff_auto_lattice = lattice if lattice is not None else cns_storage.DEFAULT_SCOPE_LATTICE
    allow_disk_idx, eff_shard_mode, eff_reg = _resolve_repo_shard_disk_policy(root, registry=live_reg)
    if eff_reg is None:
        return _empty_recall_graph_payload(
            root=root,
            eff_viewer=eff_viewer,
            eff_exclude_private=eff_exclude_private,
            eff_static=eff_static,
            visibility_decision="deny_private_doc",
            now_epoch=eff_now,
            index_available=False,
        )

    repo_scope_floor = _effective_default_repo_scope_floor(eff_reg)
    non_default_mounts = [m for m in eff_reg.list_mounts() if m != cns_storage.DEFAULT_MOUNT]
    has_non_default_mounts = bool(non_default_mounts)
    use_auto_shards = False
    auto_provider: Any = None
    with recall_index_lock(root):
        probe_conn = _open_recall_db(root, create=False)
        if probe_conn is not None or has_non_default_mounts:
            try:
                db_doc_scopes = (
                    _collect_distinct_table_scopes(probe_conn, "docs")
                    if probe_conn is not None
                    else set()
                )
                if (
                    has_non_default_mounts
                    or bool(repo_scope_floor)
                    or _scopes_require_shard_isolation(db_doc_scopes, eff_viewer)
                ):
                    use_auto_shards = True
                    auto_provider = open_recall_shard_provider(
                        root,
                        allow_plaintext_disk_index=allow_disk_idx,
                        default_mode=eff_shard_mode,
                        unlocked_scopes=sorted(eff_viewer.visible),
                    )
                    if probe_conn is not None:
                        _sync_visible_doc_scopes_to_shard_provider(
                            probe_conn,
                            auto_provider,
                            sorted(eff_viewer.visible),
                            lattice=eff_auto_lattice,
                            sidecar_map=live_sidecar_map,
                            sidecar_ok=live_sidecar_ok,
                            scope_floor=repo_scope_floor,
                            repo_root=root,
                            mount_registry=eff_reg,
                        )
            finally:
                if probe_conn is not None:
                    probe_conn.close()

    if use_auto_shards and auto_provider is not None and has_non_default_mounts:
        sub_reg = cns_storage.StoreRegistry(repo_root=root)
        for mid in non_default_mounts:
            mreg = eff_reg.get_mount(mid)
            eff_m_scope = (
                _clamp_scope_with_floor_or_none(mreg.default_scope, repo_scope_floor, eff_auto_lattice)
                if repo_scope_floor
                else mreg.default_scope
            )
            if eff_m_scope is None:
                continue
            sub_reg.register_mount(
                mid,
                mreg.provider,
                root_path=mreg.root_path,
                default_scope=eff_m_scope,
            )
        sync_mounts_to_recall_shards(
            sub_reg,
            auto_provider,
            viewer=eff_viewer,
            lattice=eff_auto_lattice,
            mode=eff_shard_mode,
            sidecar_map=live_sidecar_map,
            sidecar_ok=live_sidecar_ok,
        )

    if use_auto_shards and auto_provider is not None:
        try:
            return _export_recall_graph_via_shard_provider(
                root=root,
                shard_provider=auto_provider,
                eff_viewer=eff_viewer,
                eff_exclude_private=eff_exclude_private,
                eff_static=eff_static,
                gate_base=gate_base,
                now_epoch=eff_now,
                lattice=eff_auto_lattice,
                live_sidecar_map=live_sidecar_map,
                live_sidecar_ok=live_sidecar_ok,
                mount_registry=eff_reg,
            )
        finally:
            auto_provider.close_all()

    is_doc_live_private = _build_live_privacy_checker(root)

    with recall_index_lock(root):
        conn = _open_recall_db(root, create=False)
        if conn is None:
            return _empty_recall_graph_payload(
                root=root,
                eff_viewer=eff_viewer,
                eff_exclude_private=eff_exclude_private,
                eff_static=eff_static,
                visibility_decision=gate_base,
                now_epoch=eff_now,
                index_available=False,
            )
        try:
            existing_tables = _get_existing_tables(conn)
            if "docs" not in existing_tables:
                return _empty_recall_graph_payload(
                    root=root,
                    eff_viewer=eff_viewer,
                    eff_exclude_private=eff_exclude_private,
                    eff_static=eff_static,
                    visibility_decision=gate_base,
                    now_epoch=eff_now,
                    index_available=False,
                )
            doc_cols_sql = _graph_doc_select_sql(conn, include_mount_id=False)
            doc_records: dict[str, dict[str, Any]] = {
                str(r["doc_id"]): dict(r)
                for r in conn.execute(f"SELECT {doc_cols_sql} FROM docs").fetchall()
            }
            meta_by_id: dict[str, dict[str, Any]] = {}
            if "doc_meta" in existing_tables:
                for mr in conn.execute("SELECT doc_id, meta_json FROM doc_meta").fetchall():
                    try:
                        meta_by_id[str(mr["doc_id"])] = json.loads(str(mr["meta_json"]))
                    except Exception as exc:  # noqa: BLE001
                        _LOGGER.debug("Ignoring malformed doc_meta JSON for %s: %s", mr["doc_id"], exc)
                        meta_by_id[str(mr["doc_id"])] = {}

            private_flags: dict[str, bool] = {}
            doc_scopes: dict[str, str] = {}
            allowed_nodes: set[str] = set()
            for did, drow in doc_records.items():
                mdict_cur = meta_by_id.get(did) or {}
                priv = bool(is_doc_live_private(drow, mdict_cur, force_disk_check=False))
                d_scope = _clamp_scope_with_floor_or_none(
                    _doc_row_scope_id(drow, mdict_cur),
                    repo_scope_floor,
                    eff_auto_lattice,
                )
                if d_scope is None:
                    continue
                if live_sidecar_map:
                    sc_ov = _sidecar_scope_for_rel(str(drow.get("rel_path") or ""), live_sidecar_map)
                    if sc_ov == _SCOPE_CONFLICT:
                        continue
                    if sc_ov is not None:
                        d_scope = _clamp_scope_with_floor_or_none(d_scope, sc_ov, eff_auto_lattice)
                        if d_scope is None:
                            continue
                if d_scope != cns_storage.SCOPE_PUBLIC:
                    priv = True
                if priv and d_scope == cns_storage.SCOPE_PUBLIC:
                    d_scope = _derive_scope_id(
                        visibility=mdict_cur.get("visibility") or drow.get("visibility"),
                        is_private=True,
                    )
                private_flags[did] = priv
                doc_scopes[did] = d_scope
                if not eff_viewer.can_see(d_scope):
                    continue
                allowed_nodes.add(did)

            hebbian_read_tables = (
                ("edge_reinforcement_public",)
                if (eff_exclude_private or eff_static)
                else ("edge_reinforcement_public", "edge_reinforcement_private")
            )
            hebbian_rows: dict[tuple[str, str, str], tuple[float, float, str, float]] = {}
            for rtbl in hebbian_read_tables:
                if rtbl not in existing_tables:
                    continue
                _read_hebbian_graph_rows(conn, rtbl, hebbian_rows)

            raw_edges: list[tuple[str, str, str, float]] = (
                [
                    (str(erow["src_id"]), str(erow["dst_id"]), str(erow["rel"]), float(erow["weight"]))
                    for erow in conn.execute("SELECT src_id, dst_id, rel, weight FROM edges").fetchall()
                ]
                if "edges" in existing_tables
                else []
            )
        finally:
            conn.close()

    return _assemble_recall_graph_payload(
        root=root,
        eff_viewer=eff_viewer,
        eff_exclude_private=eff_exclude_private,
        eff_static=eff_static,
        doc_records=doc_records,
        allowed_nodes=allowed_nodes,
        doc_scopes=doc_scopes,
        private_flags=private_flags,
        raw_edges=raw_edges,
        hebbian_rows=hebbian_rows,
        now_epoch=eff_now,
        visibility_decision=gate_base,
        doc_meta_by_id=meta_by_id,
        mount_registry=eff_reg,
        live_sidecar_map=live_sidecar_map,
    )


# ---------------------------------------------------------------------------
# Cross-Session / Workstream Finder (EPIC_080_RCP S1-03)
#
# Lives in ``.cns-local/recall_index.sqlite`` alongside recall & card_index
# using independent tables (``session_records``, ``session_fts_public``,
# ``session_fts_private``, ``session_index_meta``) so ``SCHEMA_VERSION = 2``
# and ``CARD_INDEX_SCHEMA_VERSION = "4"`` remain untouched.
# ---------------------------------------------------------------------------

SESSION_INDEX_SCHEMA_VERSION = "1"
_SESSION_INDEX_TABLES: tuple[str, ...] = (
    "session_fts_public",
    "session_fts_private",
    "session_records",
    "session_index_meta",
)
_SESSION_PRIVATE_PATH_PREFIXES: tuple[str, ...] = (
    ".cns-local/",
    ".eos-local/",
    "internal/private/",
    ".private-provenance/",
    "private/",
)
_SESSION_STOPWORDS: frozenset[str] = frozenset({
    "which", "chat", "chats", "session", "sessions", "workstream", "workstreams",
    "did", "do", "does", "done", "i", "we", "you", "my", "our", "in", "on", "at",
    "the", "a", "an", "for", "to", "of", "with", "about", "where", "what", "when",
    "was", "were", "is", "are", "be", "been", "had", "has", "have", "that", "this",
    "it", "and", "or", "from", "into", "find", "search",
})
_SESSION_PEM_RE = re.compile(
    r"-----BEGIN (?:RSA |OPENSSH |EC |DSA |ENCRYPTED )?PRIVATE KEY-----"
    r"[\s\S]*?(?:-----END (?:RSA |OPENSSH |EC |DSA |ENCRYPTED )?PRIVATE KEY-----|$)"
)
_SESSION_SECRET_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bcns_mcp_[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
)
_SESSION_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)(?!\[REDACTED_SECRET\])([A-Za-z0-9._~+/=-]{10,})")
_SESSION_ASSIGN_RE = re.compile(
    r"(?i)(\b(?:password|passwd|pwd|secret|secret_key|api_key|apikey|access_key|"
    r"auth_token|access_token|refresh_token|client_secret|private_key|token)\b\s*[:=]\s*)"
    r"(?!\[REDACTED_SECRET\])"
    r"(?:\"([^\"]{2,})\"|'([^']{2,})'|([^\s\"',;}{)]{4,}))"
)
_SESSION_MAX_CARDS_PER_EPIC = 200
_SESSION_MAX_BODY_CHARS = 8000
_SESSION_MAX_SNIPPET_CHARS = 240
_SESSION_MAX_LOCAL_FILE_BYTES = 256 * 1024
_SESSION_MAX_BOARD_MESSAGES = 1000
_SESSION_SKIP_SCAN_DIRS: frozenset[str] = frozenset({
    ".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", "node_modules", ".venv", "venv", "dist", "build", "examples",
})


def _scrub_session_text(value: Any) -> str:
    """Sanitize control chars and redact inline secrets before indexing or returning snippets."""
    if value is None:
        return ""
    text = str(value)
    if not text:
        return ""
    try:
        text = cns_security.sanitize_untrusted_text(text)
    except Exception:  # noqa: BLE001 — keep scrubbing even if sanitizer raises
        pass
    try:
        try:
            import cns_diff as _cns_diff  # noqa: PLC0415
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_diff as _cns_diff  # type: ignore[no-redef] # noqa: PLC0415
        redacted, _count = _cns_diff.redact_diff_text(text)
        text = redacted
    except Exception:  # noqa: BLE001 — local regex scrubbers still run below
        pass
    text = _SESSION_PEM_RE.sub("[REDACTED_SECRET]", text)
    for pat in _SESSION_SECRET_TOKEN_PATTERNS:
        text = pat.sub("[REDACTED_SECRET]", text)
    text = _SESSION_BEARER_RE.sub(r"\1[REDACTED_SECRET]", text)

    def _mask_assign(match: re.Match[str]) -> str:
        prefix = match.group(1)
        val = match.group(2) or match.group(3) or match.group(4) or ""
        low_val = val.strip().lower()
        if low_val in ("none", "null", "true", "false", "redacted", "[redacted]") or val.startswith("$"):
            return match.group(0)
        if re.fullmatch(r"\d+", val) and prefix.strip().lower().startswith("token"):
            return match.group(0)
        return f"{prefix}[REDACTED_SECRET]"

    return _SESSION_ASSIGN_RE.sub(_mask_assign, text)


def _create_session_fts_tables(conn: sqlite3.Connection, *, force_like: bool = False) -> str:
    """Create privacy-partitioned ``session_fts_public`` / ``session_fts_private`` tables."""
    if not force_like:
        try:
            conn.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS session_fts_public USING fts5(
                    session_id UNINDEXED,
                    title,
                    body,
                    tokens_meta,
                    tokenize='porter unicode61'
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS session_fts_private USING fts5(
                    session_id UNINDEXED,
                    title,
                    body,
                    tokens_meta,
                    tokenize='porter unicode61'
                );
                """
            )
            return "fts5"
        except sqlite3.OperationalError:
            pass
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS session_fts_public (
            session_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            tokens_meta TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS session_fts_private (
            session_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            tokens_meta TEXT NOT NULL
        );
        """
    )
    return "like"


def _init_session_index_schema(conn: sqlite3.Connection, *, force_like: bool = False) -> str:
    """Create (or migrate on version/mode mismatch) session finder tables independently of recall v2."""
    target_mode = "like" if force_like else "fts5"
    cur_ver: str | None = None
    cur_mode: str | None = None
    try:
        rows = conn.execute(
            "SELECT key, value FROM session_index_meta WHERE key IN ('schema_version', 'fts_mode')"
        ).fetchall()
        meta = {str(r[0]): str(r[1]) for r in rows}
        cur_ver = meta.get("schema_version")
        cur_mode = meta.get("fts_mode")
    except sqlite3.OperationalError:
        cur_ver = None
        cur_mode = None

    objs = _get_existing_tables(conn)
    have_all = set(_SESSION_INDEX_TABLES).issubset(objs)
    mode_mismatch = (force_like and cur_mode != "like") or (not force_like and cur_mode == "like")
    if have_all and cur_ver == SESSION_INDEX_SCHEMA_VERSION and not mode_mismatch:
        return cur_mode or target_mode

    if not have_all or cur_ver != SESSION_INDEX_SCHEMA_VERSION or mode_mismatch:
        for tbl in _SESSION_INDEX_TABLES:
            if tbl in objs:
                conn.execute(f"DROP TABLE IF EXISTS {tbl}")

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS session_index_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS session_records (
            rid INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL DEFAULT '',
            agent TEXT NOT NULL DEFAULT '',
            tool TEXT NOT NULL DEFAULT '',
            epic_id TEXT NOT NULL DEFAULT '',
            workstream TEXT NOT NULL DEFAULT '',
            scope_id TEXT NOT NULL DEFAULT 'local_private',
            visibility TEXT NOT NULL DEFAULT 'private',
            is_private INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL DEFAULT '',
            updated_epoch REAL NOT NULL DEFAULT 0.0,
            touched_paths_json TEXT NOT NULL DEFAULT '[]',
            summary_snippet TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_session_records_scope ON session_records(scope_id);
        CREATE INDEX IF NOT EXISTS idx_session_records_updated ON session_records(updated_epoch DESC);
        CREATE INDEX IF NOT EXISTS idx_session_records_epic ON session_records(epic_id);
        """
    )
    fts_mode = _create_session_fts_tables(conn, force_like=force_like)
    conn.execute(
        "INSERT OR REPLACE INTO session_index_meta(key, value) VALUES ('schema_version', ?)",
        (SESSION_INDEX_SCHEMA_VERSION,),
    )
    conn.execute(
        "INSERT OR REPLACE INTO session_index_meta(key, value) VALUES ('fts_mode', ?)",
        (fts_mode,),
    )
    return fts_mode


def _has_cns_or_eos_dir(path: Path) -> bool:
    """Return True if ``path`` directly contains a non-symlink ``_cns`` or ``_eos`` dir."""
    for meta_name in ("_cns", "_eos"):
        cand = path / meta_name
        try:
            st = os.lstat(str(cand))
        except OSError:
            continue
        if not stat.S_ISLNK(st.st_mode) and stat.S_ISDIR(st.st_mode):
            return True
    return False


def _has_symlink_segment(boundary_root: Path, path: Path) -> bool:
    """Check every path segment from ``boundary_root`` to ``path`` for symlinks BEFORE ``.resolve()``."""
    try:
        root_norm = Path(os.path.abspath(str(boundary_root)))
        path_norm = Path(os.path.abspath(str(path)))
        rel = path_norm.relative_to(root_norm)
    except ValueError:
        return True
    if os.path.islink(str(root_norm)):
        return True
    cur = root_norm
    for part in rel.parts:
        cur = cur / part
        if os.path.islink(str(cur)):
            return True
    return False


def _is_private_epic_ref(ref: Any, private_epic_ids: set[str]) -> bool:
    """Case-insensitive check whether ``ref`` matches any known private epic ID or dir name."""
    norm = str(ref or "").strip().lower()
    return bool(norm and norm in private_epic_ids)


def _discover_epic_dirs_for_sessions(root: Path) -> list[tuple[Path, bool]]:
    """Return sorted ``(epic_dir, forced_private)`` pairs from specs, private stores, and streams.yaml."""
    found: dict[str, tuple[Path, bool]] = {}
    real_root = Path(os.path.realpath(str(root)))

    def _register(p: Path, forced_private: bool) -> None:
        if _has_symlink_segment(root, p):
            return
        key = os.path.realpath(str(p))
        if key in found:
            # Monotonic privacy upgrade if discovered again under a private root
            if forced_private and not found[key][1]:
                found[key] = (found[key][0], True)
            return
        found[key] = (p, forced_private)

    def _scan_base(base: Path, *, forced_private: bool, match_meta_dir: bool = False) -> None:
        if not base.exists() or _has_symlink_segment(root, base) or not base.is_dir():
            return
        try:
            _assert_no_symlink_or_escape(base, boundary_root=real_root, label=base.name)
        except RecallSecurityError:
            return
        if (match_meta_dir or _EPIC_DIR_NAME_RE.match(base.name)) and _has_cns_or_eos_dir(base):
            _register(base, forced_private)
            return
        stack: list[tuple[Path, int]] = [(base, 0)]
        while stack:
            cur, depth = stack.pop()
            if depth > 4:
                continue
            try:
                entries = sorted(os.scandir(cur), key=lambda e: e.name)
            except OSError:
                continue
            for ent in entries:
                try:
                    if ent.is_symlink() or not ent.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                name = ent.name
                if name in _SESSION_SKIP_SCAN_DIRS or name in ("_cns", "_eos"):
                    continue
                p = Path(ent.path)
                if _EPIC_DIR_NAME_RE.match(name) or (match_meta_dir and _has_cns_or_eos_dir(p)):
                    _register(p, forced_private)
                    continue
                stack.append((p, depth + 1))

    _scan_base(root / "specs", forced_private=False, match_meta_dir=False)
    _scan_base(root / "internal" / "private", forced_private=True, match_meta_dir=True)
    _scan_base(root / ".cns-local" / "private", forced_private=True, match_meta_dir=True)
    _scan_base(root / ".eos-local" / "private", forced_private=True, match_meta_dir=True)

    # Configured streams.yaml paths (including non-public / private stream roots)
    try:
        sc = cns_config.load_streams_config(repo_root=root)
        streams_list = sc.get("streams") if isinstance(sc, dict) else []
        for entry in streams_list or []:
            if not isinstance(entry, dict):
                continue
            sf = _stream_entry_scope_floor(entry)
            is_priv_stream = bool(sf is not None and sf != cns_storage.SCOPE_PUBLIC)
            raw_paths = entry.get("paths") or ([entry.get("path")] if entry.get("path") else [])
            if isinstance(raw_paths, str):
                raw_paths = [raw_paths]
            for rp in raw_paths:
                rp_s = str(rp or "").strip()
                if not rp_s:
                    continue
                rp_path = Path(rp_s)
                if rp_path.is_absolute() or ".." in rp_path.parts:
                    continue
                cand = root / rp_path
                _scan_base(cand, forced_private=is_priv_stream, match_meta_dir=is_priv_stream)
    except Exception:  # noqa: BLE001 — fail closed without aborting discovery
        pass

    def _sort_key(pair: tuple[Path, bool]) -> str:
        try:
            return pair[0].relative_to(root).as_posix()
        except ValueError:
            return pair[0].as_posix()

    return sorted(found.values(), key=_sort_key)


def _read_bounded_regular_text(
    path: Path,
    *,
    boundary_root: Path,
    max_bytes: int,
    provider: Any = None,
    real_boundary: Path | None = None,
    backend_id: str | None = None,
    mount_id: str | None = None,
) -> tuple[str, float]:
    """Read up to ``max_bytes`` from a non-symlink regular file contained inside ``boundary_root`` via Storage SPI."""
    if _has_symlink_segment(boundary_root, path):
        return "", 0.0
    try:
        st = os.lstat(str(path))
    except OSError:
        return "", 0.0
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return "", 0.0
    eff_boundary = real_boundary if real_boundary is not None else Path(os.path.realpath(str(boundary_root)))
    try:
        _assert_no_symlink_or_escape(path, boundary_root=eff_boundary, label=path.name)
    except RecallSecurityError:
        return "", 0.0
    try:
        rel_key = path.resolve().relative_to(eff_boundary).as_posix()
        prov = provider if provider is not None else cns_storage.StoreRegistry.for_repo(eff_boundary).get_provider()
        eff_backend = backend_id if backend_id is not None else prov.capabilities().backend_id
        eff_mount = mount_id if mount_id is not None else str(getattr(prov, "mount_id", None) or cns_storage.DEFAULT_MOUNT)
        ref = cns_storage.ObjRef(
            backend=eff_backend,
            mount=eff_mount,
            logical_key=rel_key,
        )
        res = prov.read(ref, viewer=cns_storage.ViewerContext.local_cli())
        if isinstance(res, cns_storage.Locked) and getattr(res, "scope_id", None):
            retry_viewer = cns_storage.ViewerContext.create(
                "local-session-indexer",
                visible={
                    cns_storage.SCOPE_PUBLIC,
                    cns_storage.SCOPE_REPO_PRIVATE,
                    cns_storage.SCOPE_LOCAL_PRIVATE,
                    str(res.scope_id),
                },
            )
            res = prov.read(ref, viewer=retry_viewer)
        if isinstance(res, cns_storage.Readable):
            raw = res.as_bytes()[: max(0, int(max_bytes))]
            return raw.decode("utf-8", errors="replace"), float(st.st_mtime)
        return "", 0.0
    except Exception:  # noqa: BLE001
        return "", 0.0


def _compute_session_stat_sig(
    root: Path,
    *,
    epic_dirs: Sequence[tuple[Path, bool]] | None = None,
) -> str:
    """Fast deterministic stat-only signature over session sources, board logs, epics, and privacy config."""
    parts: list[str] = [SESSION_INDEX_SCHEMA_VERSION]

    def _stat_one(rel: str) -> None:
        p = root / rel
        try:
            st = os.lstat(str(p))
            if stat.S_ISLNK(st.st_mode):
                parts.append(f"{rel}:sym")
            elif stat.S_ISREG(st.st_mode):
                parts.append(f"{rel}:{int(st.st_mtime_ns)}:{int(st.st_size)}")
            elif stat.S_ISDIR(st.st_mode):
                parts.append(f"{rel}:dir:{int(st.st_mtime_ns)}")
            else:
                parts.append(f"{rel}:oth")
        except OSError:
            parts.append(f"{rel}:-")

    for rel in (
        *_CORPUS_CONFIG_RELS,
        ".cns-board/presence.json",
        ".eos-board/presence.json",
        ".cns-board/ambient.json",
        ".eos-board/ambient.json",
        ".cns-board/messages.jsonl",
        ".eos-board/messages.jsonl",
    ):
        _stat_one(rel)

    for local_rel in (".cns-local", ".eos-local"):
        for sub in ("session_metadata.json", "sessions.json", "decision_ledger.json"):
            _stat_one(f"{local_rel}/{sub}")
        for dsub in ("sessions", "handoffs"):
            dp = root / local_rel / dsub
            try:
                dst = os.lstat(str(dp))
                if not stat.S_ISLNK(dst.st_mode) and stat.S_ISDIR(dst.st_mode):
                    parts.append(f"{local_rel}/{dsub}:dir:{int(dst.st_mtime_ns)}")
                    for fn in sorted(os.listdir(dp))[:128]:
                        _stat_one(f"{local_rel}/{dsub}/{fn}")
            except OSError:
                pass

    discovered = list(epic_dirs) if epic_dirs is not None else _discover_epic_dirs_for_sessions(root)
    for ep_dir, forced_priv in discovered:
        try:
            ep_rel = ep_dir.relative_to(root).as_posix()
        except ValueError:
            ep_rel = ep_dir.name
        parts.append(f"ep:{ep_rel}:{'p' if forced_priv else 'o'}")
        for rel_child in (
            "_cns/EPIC.md",
            "_eos/EPIC.md",
            "EPIC.md",
            "_cns/STATE.md",
            "_eos/STATE.md",
            "_cns/DECISIONS.md",
            "_eos/DECISIONS.md",
        ):
            _stat_one(f"{ep_rel}/{rel_child}")
        for wrel in ("_cns/work", "_eos/work"):
            wd = ep_dir / wrel
            try:
                wst = os.lstat(str(wd))
                if not stat.S_ISLNK(wst.st_mode) and stat.S_ISDIR(wst.st_mode):
                    max_mt = int(wst.st_mtime_ns)
                    cnt = 0
                    for ent in os.scandir(wd):
                        if not ent.name.endswith(".md"):
                            continue
                        cnt += 1
                        try:
                            est = ent.stat(follow_symlinks=False)
                            if int(est.st_mtime_ns) > max_mt:
                                max_mt = int(est.st_mtime_ns)
                        except OSError:
                            pass
                    parts.append(f"{ep_rel}/{wrel}:{cnt}:{max_mt}")
            except OSError:
                pass

    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _normalize_session_paths(raw_paths: Any) -> list[str]:
    items: list[str] = []
    if isinstance(raw_paths, str):
        stripped = raw_paths.strip()
        if stripped:
            items.append(stripped)
    elif isinstance(raw_paths, (list, tuple, set)):
        for x in raw_paths:
            if x is None:
                continue
            sx = str(x).strip()
            if sx:
                items.append(sx)
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        norm = _scrub_session_text(item).replace("\\", "/").strip()
        if norm.startswith("./"):
            norm = norm[2:]
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append(norm)
    return out


def _is_private_session_path(path_str: str, private_prefixes: Sequence[str]) -> bool:
    norm = str(path_str or "").replace("\\", "/").strip().lstrip("./").lower()
    if not norm:
        return False
    for pref in private_prefixes:
        pl = pref.replace("\\", "/").strip().lstrip("./").lower()
        if not pl:
            continue
        p_bare = pl.rstrip("/")
        if norm == p_bare or norm.startswith(p_bare + "/"):
            return True
    return False


def _format_iso_from_epoch(epoch: float, raw_ts: Any = "") -> str:
    s = str(raw_ts or "").strip()
    if s:
        return _scrub_session_text(s)[:64]
    if epoch > 0.0:
        try:
            return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OverflowError, OSError, ValueError):
            pass
    return ""


def _clip_session_snippet(text: str, *, max_chars: int = _SESSION_MAX_SNIPPET_CHARS) -> str:
    clean = re.sub(r"\s+", " ", _scrub_session_text(text)).strip()
    if len(clean) <= max_chars:
        return clean
    return clean[: max_chars - 3].rstrip() + "..."


def _text_mentions_private_ref(
    text: str,
    private_epic_ids: set[str],
    private_prefixes: Sequence[str],
) -> bool:
    if not text:
        return False
    low = text.lower()
    for epid in private_epic_ids:
        ep_low = epid.lower()
        if ep_low and re.search(rf"(?<![a-z0-9_]){re.escape(ep_low)}(?![a-z0-9_])", low):
            return True
    for pref in private_prefixes:
        p_norm = pref.replace("\\", "/").strip().lstrip("./").rstrip("/").lower()
        if not p_norm or p_norm in ("private",):
            continue
        if p_norm in low:
            return True
    return False


def _collect_epic_and_card_sessions(
    root: Path,
    *,
    policy: Mapping[str, Any] | None,
    stream_floors: Sequence[tuple[Path, str]],
    epic_dirs: Sequence[tuple[Path, bool]] | None = None,
    provider: Any = None,
    real_root: Path | None = None,
    backend_id: str | None = None,
    mount_id: str | None = None,
) -> tuple[list[dict[str, Any]], set[str], list[str]]:
    """Scan epics, decisions, state, and card frontmatter into session/workstream records."""
    entries: list[dict[str, Any]] = []
    private_epic_ids: set[str] = set()
    private_prefixes: list[str] = list(_SESSION_PRIVATE_PATH_PREFIXES)
    eff_root = real_root if real_root is not None else Path(os.path.realpath(str(root)))
    read_kw: dict[str, Any] = {
        "boundary_root": eff_root,
        "provider": provider,
        "real_boundary": eff_root,
        "backend_id": backend_id,
        "mount_id": mount_id,
    }

    for st_res, _sf in stream_floors:
        try:
            rel_s = st_res.relative_to(eff_root).as_posix().rstrip("/") + "/"
            if rel_s and rel_s not in private_prefixes:
                private_prefixes.append(rel_s)
        except ValueError:
            continue

    discovered = list(epic_dirs) if epic_dirs is not None else _discover_epic_dirs_for_sessions(root)
    for ep_dir, forced_private in discovered:
        try:
            ep_rel = ep_dir.relative_to(root).as_posix()
        except ValueError:
            ep_rel = ep_dir.name
        epic_id = ep_dir.name
        epic_title = epic_id
        epic_scope = cns_storage.SCOPE_LOCAL_PRIVATE if forced_private else cns_storage.SCOPE_PUBLIC
        epic_is_priv = bool(forced_private)
        epic_vis = "local_private" if forced_private else "public"
        epic_updated_at = ""
        epic_updated_epoch = 0.0
        epic_body_parts: list[str] = []
        epic_paths: list[str] = []
        epic_decisions: list[str] = []
        epic_agents: list[str] = []
        epic_tools: list[str] = []

        st_floor = _stream_floor_for_targets(ep_dir, stream_floors)
        if st_floor == _SCOPE_CONFLICT:
            epic_scope = cns_storage.SCOPE_LOCAL_PRIVATE
            epic_is_priv = True
            epic_vis = "local_private"
        elif st_floor and st_floor != cns_storage.SCOPE_PUBLIC:
            epic_scope = _clamp_monotonic_scope(epic_scope, st_floor)
            epic_is_priv = True
            epic_vis = epic_scope

        # P0 #1 (PRIV-06): Resolve _cns / _eos EPIC.md FIRST, fallback to ep_dir / EPIC.md.
        cns_state_dir = cns_config.resolve_repo_state_dir(ep_dir, "_cns", "_eos")
        epic_md_text, epic_mtime = _read_bounded_regular_text(
            cns_state_dir / "EPIC.md", max_bytes=16384, **read_kw
        )
        if not epic_md_text:
            epic_md_text, epic_mtime = _read_bounded_regular_text(
                ep_dir / "EPIC.md", max_bytes=16384, **read_kw
            )
        if epic_mtime > epic_updated_epoch:
            epic_updated_epoch = epic_mtime
        if epic_md_text:
            fm_text, body_text, _ = epic_mod.split_front_matter(epic_md_text)
            fm_dict: dict[str, Any] = {}
            if fm_text:
                loaded = cns_config.yaml_safe_load(fm_text)
                if isinstance(loaded, dict):
                    fm_dict = loaded
            epic_id = str(fm_dict.get("id") or fm_dict.get("epic_id") or epic_id).strip() or epic_id
            epic_title = str(fm_dict.get("title") or "").strip() or epic_title
            if not epic_title or epic_title == epic_id:
                for line in body_text.splitlines():
                    s = line.strip()
                    if s.startswith("#"):
                        epic_title = s.lstrip("#").strip() or epic_title
                        break
            raw_vis = fm_dict.get("visibility")
            raw_scope = fm_dict.get("scope_id")
            raw_priv = _truthy_flag(fm_dict.get("private")) or _truthy_flag(fm_dict.get("is_private"))
            pol_priv = _meta_has_local_private_policy(
                fm_dict,
                root,
                tags=fm_dict.get("tags"),
                stream_id=str(fm_dict.get("stream") or "") or None,
                department=str(fm_dict.get("department") or "") or None,
                policy=policy,
            )
            if pol_priv or raw_priv or forced_private:
                epic_is_priv = True
            derived_ep_scope = _derive_scope_id(
                explicit_scope=raw_scope,
                visibility=raw_vis,
                is_private=epic_is_priv,
            )
            epic_scope = _clamp_monotonic_scope(epic_scope, derived_ep_scope)
            if epic_scope != cns_storage.SCOPE_PUBLIC:
                epic_is_priv = True
                epic_vis = epic_scope
            else:
                epic_vis = "public"
            if fm_dict.get("updated"):
                epic_updated_at = str(fm_dict.get("updated")).strip()
                epic_updated_epoch = _parse_epoch(epic_updated_at, fallback_epoch=epic_updated_epoch)
            if fm_dict.get("owns_paths"):
                epic_paths.extend(_normalize_session_paths(fm_dict.get("owns_paths")))
            if body_text.strip():
                epic_body_parts.append(body_text.strip()[:2000])

        # Decisions & State files inside _cns/ or _eos/
        for fn, cap in (("STATE.md", 2500), ("DECISIONS.md", 4000)):
            txt, mt = _read_bounded_regular_text(cns_state_dir / fn, max_bytes=cap, **read_kw)
            if mt > epic_updated_epoch:
                epic_updated_epoch = mt
            if txt.strip():
                if fn == "DECISIONS.md" and _frontmatter_text_triggers_policy(txt, root, policy=policy):
                    epic_is_priv = True
                    epic_scope = _clamp_monotonic_scope(epic_scope, cns_storage.SCOPE_LOCAL_PRIVATE)
                    epic_vis = epic_scope
                epic_body_parts.append(txt.strip()[:cap])
                if fn == "DECISIONS.md":
                    epic_decisions.append(txt.strip()[:1200])

        if epic_is_priv or epic_scope != cns_storage.SCOPE_PUBLIC:
            private_epic_ids.add(epic_id.lower())
            private_epic_ids.add(ep_dir.name.lower())
            norm_ep_pref = ep_rel.rstrip("/") + "/"
            if norm_ep_pref not in private_prefixes:
                private_prefixes.append(norm_ep_pref)

        # Scan work cards (bounded by mtime desc for scale safety)
        work_dir = cns_state_dir / "work"
        card_files: list[tuple[float, Path]] = []
        if work_dir.exists() and not os.path.islink(str(work_dir)) and work_dir.is_dir():
            try:
                _assert_no_symlink_or_escape(work_dir, boundary_root=eff_root, label="work")
                for ent in os.scandir(work_dir):
                    if not ent.name.endswith(".md"):
                        continue
                    try:
                        if ent.is_symlink() or not ent.is_file(follow_symlinks=False):
                            continue
                        st = ent.stat(follow_symlinks=False)
                        card_files.append((float(st.st_mtime), Path(ent.path)))
                    except OSError:
                        continue
            except (OSError, RecallSecurityError):
                pass
        card_files.sort(key=lambda pair: -pair[0])
        card_files = card_files[:_SESSION_MAX_CARDS_PER_EPIC]

        for _cmtime, cpath in card_files:
            raw_card, cmt = _read_bounded_regular_text(cpath, max_bytes=8192, **read_kw)
            if not raw_card:
                continue
            if cmt > epic_updated_epoch:
                epic_updated_epoch = cmt
            cfm_text, cbody_text, _ = epic_mod.split_front_matter(raw_card)
            cfm: dict[str, Any] = {}
            if cfm_text:
                loaded_c = cns_config.yaml_safe_load(cfm_text)
                if isinstance(loaded_c, dict):
                    cfm = loaded_c
            cid = str(cfm.get("id") or cpath.stem).strip() or cpath.stem
            ctitle = str(cfm.get("title") or cid).strip() or cid
            cstatus = str(cfm.get("status") or "").strip()
            cagent = str(cfm.get("agent") or cfm.get("owner") or "").strip()
            ctool = str(cfm.get("session_tool") or cfm.get("writer_tool") or "").strip()
            c_owns = _normalize_session_paths(cfm.get("owns_paths"))
            c_decs = _normalize_session_paths(cfm.get("decisions"))
            c_updated_raw = str(cfm.get("updated") or cfm.get("claimed_at") or "").strip()
            c_updated_ep = _parse_epoch(c_updated_raw, fallback_epoch=cmt) if c_updated_raw else cmt
            if c_updated_ep > epic_updated_epoch:
                epic_updated_epoch = c_updated_ep
                if c_updated_raw:
                    epic_updated_at = c_updated_raw

            c_priv = (
                epic_is_priv
                or _truthy_flag(cfm.get("private"))
                or _truthy_flag(cfm.get("is_private"))
                or _meta_has_local_private_policy(
                    cfm,
                    root,
                    tags=cfm.get("tags"),
                    stream_id=str(cfm.get("stream") or "") or None,
                    department=str(cfm.get("department") or "") or None,
                    policy=policy,
                )
                or any(_is_private_session_path(p, private_prefixes) for p in c_owns)
            )
            c_scope = _clamp_monotonic_scope(
                epic_scope,
                _derive_scope_id(
                    explicit_scope=cfm.get("scope_id"),
                    visibility=cfm.get("visibility"),
                    is_private=c_priv,
                ),
            )
            if c_scope != cns_storage.SCOPE_PUBLIC:
                c_priv = True
                c_vis = c_scope
            else:
                c_vis = "public"

            if cagent and cagent not in epic_agents:
                epic_agents.append(cagent)
            if ctool and ctool not in epic_tools:
                epic_tools.append(ctool)

            # Only merge non-private card paths/titles into a public epic summary
            # (or promote the epic if a private card belongs to it? Keep public epic safe by excluding private card text!)
            if c_priv and not epic_is_priv:
                # Emit the private card strictly under its own private card/session entry so public epic never leaks it.
                priv_sid = str(cfm.get("claimed_session_id") or cfm.get("session_id") or f"card:{epic_id}:{cid}").strip()
                entries.append({
                    "session_id": priv_sid,
                    "title": ctitle,
                    "agent": cagent,
                    "tool": ctool,
                    "epic_id": epic_id,
                    "workstream": epic_id,
                    "scope_id": c_scope,
                    "visibility": c_vis,
                    "is_private": True,
                    "updated_at": _format_iso_from_epoch(c_updated_ep, c_updated_raw),
                    "updated_epoch": c_updated_ep,
                    "touched_paths": c_owns,
                    "body": f"{cid} {ctitle} {cstatus} {' '.join(c_decs)} {cbody_text[:1000]}",
                    "summary_snippet": _clip_session_snippet(f"{cid}: {ctitle} — {cbody_text[:200]}"),
                    "tokens_meta": " ".join([epic_id, cid, cstatus, cagent, ctool, *c_owns, *c_decs]),
                    "source": "card",
                })
                continue

            epic_paths.extend(c_owns)
            epic_decisions.extend(c_decs)
            epic_body_parts.append(f"{cid} ({cstatus}): {ctitle} {cbody_text[:400]}")

            card_sid = str(cfm.get("claimed_session_id") or cfm.get("session_id") or "").strip()
            if card_sid:
                entries.append({
                    "session_id": card_sid,
                    "title": f"{cid}: {ctitle}",
                    "agent": cagent,
                    "tool": ctool,
                    "epic_id": epic_id,
                    "workstream": epic_id,
                    "scope_id": c_scope,
                    "visibility": c_vis,
                    "is_private": c_priv,
                    "updated_at": _format_iso_from_epoch(c_updated_ep, c_updated_raw),
                    "updated_epoch": c_updated_ep,
                    "touched_paths": c_owns,
                    "body": f"{epic_id} {cid} {ctitle} {cstatus} {' '.join(c_decs)} {cbody_text[:1000]}",
                    "summary_snippet": _clip_session_snippet(f"{cid}: {ctitle} ({cstatus})"),
                    "tokens_meta": " ".join([epic_id, cid, cstatus, cagent, ctool, *c_owns, *c_decs]),
                    "source": "card",
                })

        epic_body = "\n".join(epic_body_parts)[:_SESSION_MAX_BODY_CHARS]
        epic_snippet = _clip_session_snippet(
            epic_decisions[0] if epic_decisions and len(epic_title) < 20 else f"{epic_title} — {epic_body[:220]}"
        )
        entries.append({
            "session_id": f"epic:{epic_id}",
            "title": epic_title,
            "agent": epic_agents[0] if epic_agents else "",
            "tool": epic_tools[0] if epic_tools else "",
            "epic_id": epic_id,
            "workstream": epic_id,
            "scope_id": epic_scope,
            "visibility": epic_vis,
            "is_private": epic_is_priv,
            "updated_at": _format_iso_from_epoch(epic_updated_epoch, epic_updated_at),
            "updated_epoch": epic_updated_epoch,
            "touched_paths": epic_paths,
            "body": epic_body,
            "summary_snippet": epic_snippet,
            "tokens_meta": " ".join([epic_id, ep_dir.name, *epic_agents, *epic_tools, *epic_paths[:32]]),
            "source": "epic",
        })

    return entries, private_epic_ids, private_prefixes


def _collect_board_presence_ambient_sessions(
    root: Path,
    *,
    private_epic_ids: set[str],
    private_prefixes: Sequence[str],
    provider: Any = None,
    real_root: Path | None = None,
    backend_id: str | None = None,
    mount_id: str | None = None,
) -> list[dict[str, Any]]:
    """Collect sessions/workstreams from presence.json, ambient.json, and messages.jsonl."""
    entries: list[dict[str, Any]] = []
    eff_root = real_root if real_root is not None else Path(os.path.realpath(str(root)))
    read_kw: dict[str, Any] = {
        "boundary_root": eff_root,
        "provider": provider,
        "real_boundary": eff_root,
        "backend_id": backend_id,
        "mount_id": mount_id,
    }
    bdir = cns_config.resolve_repo_state_dir(root, ".cns-board", ".eos-board")

    # 1. presence.json
    pres_text, pres_mt = _read_bounded_regular_text(
        bdir / "presence.json", max_bytes=512 * 1024, **read_kw
    )
    if pres_text:
        try:
            pres_obj = json.loads(pres_text)
        except json.JSONDecodeError:
            pres_obj = None
        sessions_map = pres_obj.get("sessions") if isinstance(pres_obj, dict) else None
        if isinstance(sessions_map, dict):
            for key, rec in sessions_map.items():
                if not isinstance(rec, dict):
                    continue
                sid = str(rec.get("session_id") or key).strip()
                if not sid:
                    continue
                agent = str(rec.get("agent") or rec.get("owner") or "").strip()
                tool = str(rec.get("tool") or rec.get("writer_tool") or "").strip()
                epic_id = str(rec.get("epic") or rec.get("epic_id") or "").strip()
                card_id = str(rec.get("card") or rec.get("card_id") or "").strip()
                branch = str(rec.get("branch") or "").strip()
                note = str(rec.get("note") or rec.get("summary") or rec.get("title") or "").strip()
                status = str(rec.get("status") or "").strip()
                paths = _normalize_session_paths(rec.get("owns_paths") or rec.get("paths") or [])
                ts_raw = str(rec.get("last_seen") or rec.get("updated_at") or "").strip()
                ep_ts = _parse_epoch(ts_raw, fallback_epoch=pres_mt) if ts_raw else pres_mt
                title = str(rec.get("title") or "").strip()
                if not title:
                    if epic_id and card_id:
                        title = f"{epic_id} {card_id}" + (f" — {note[:60]}" if note else "")
                    elif epic_id:
                        title = f"{epic_id}" + (f" — {note[:60]}" if note else f" ({agent or sid})")
                    elif note:
                        title = note[:90]
                    else:
                        title = f"Session {agent or sid}"
                is_priv = (
                    _truthy_flag(rec.get("private"))
                    or _truthy_flag(rec.get("is_private"))
                    or _is_private_epic_ref(epic_id, private_epic_ids)
                    or any(_is_private_session_path(p, private_prefixes) for p in paths)
                    or _text_mentions_private_ref(f"{title} {note} {branch}", private_epic_ids, private_prefixes)
                )
                scope_id = _derive_scope_id(
                    explicit_scope=rec.get("scope_id"),
                    visibility=rec.get("visibility"),
                    is_private=is_priv,
                )
                if scope_id != cns_storage.SCOPE_PUBLIC:
                    is_priv = True
                workstream = str(rec.get("workstream") or epic_id or branch or agent or sid).strip()
                body_text = " ".join(p for p in (title, epic_id, card_id, branch, note, status, agent, tool, " ".join(paths)) if p)
                entries.append({
                    "session_id": sid,
                    "title": title,
                    "agent": agent,
                    "tool": tool,
                    "epic_id": epic_id,
                    "workstream": workstream,
                    "scope_id": scope_id,
                    "visibility": scope_id if is_priv else "public",
                    "is_private": is_priv,
                    "updated_at": _format_iso_from_epoch(ep_ts, ts_raw),
                    "updated_epoch": ep_ts,
                    "touched_paths": paths,
                    "body": body_text,
                    "summary_snippet": _clip_session_snippet(note or title),
                    "tokens_meta": " ".join([sid, epic_id, card_id, branch, agent, tool, status, *paths]),
                    "source": "presence",
                })

    # 2. ambient.json
    amb_text, amb_mt = _read_bounded_regular_text(
        bdir / "ambient.json", max_bytes=512 * 1024, **read_kw
    )
    if amb_text:
        try:
            amb_obj = json.loads(amb_text)
        except json.JSONDecodeError:
            amb_obj = None
        if isinstance(amb_obj, dict):
            amb_sessions = amb_obj.get("sessions") if isinstance(amb_obj.get("sessions"), dict) else {}
            amb_leases = amb_obj.get("leases") if isinstance(amb_obj.get("leases"), dict) else {}
            all_sids = list(dict.fromkeys([*amb_sessions.keys(), *amb_leases.keys()]))
            for raw_sid in all_sids:
                srec = amb_sessions.get(raw_sid) if isinstance(amb_sessions.get(raw_sid), dict) else {}
                lrec = amb_leases.get(raw_sid) if isinstance(amb_leases.get(raw_sid), dict) else {}
                sid = str(srec.get("session_id") or lrec.get("session_id") or raw_sid).strip()
                if not sid:
                    continue
                agent = str(srec.get("agent") or lrec.get("agent") or "").strip()
                tool = str(srec.get("tool") or lrec.get("tool") or "").strip()
                intent = str(srec.get("intent") or lrec.get("intent") or srec.get("title") or "").strip()
                branch = str(srec.get("branch") or lrec.get("branch") or "").strip()
                epic_id = str(srec.get("epic") or srec.get("epic_id") or lrec.get("epic") or "").strip()
                paths = _normalize_session_paths(
                    list(srec.get("paths") or []) + list(lrec.get("paths") or [])
                )
                ts_raw = str(srec.get("last_seen") or lrec.get("last_seen") or srec.get("created_at") or "").strip()
                ts_num = srec.get("last_seen_ts") or lrec.get("last_seen_ts")
                try:
                    ep_ts = float(ts_num) if ts_num is not None else (_parse_epoch(ts_raw, fallback_epoch=amb_mt) if ts_raw else amb_mt)
                except (TypeError, ValueError):
                    ep_ts = amb_mt
                mount_id = str(srec.get("mount_id") or lrec.get("mount_id") or "default").strip()
                raw_scope = srec.get("scope_id") or lrec.get("scope_id")
                if not raw_scope and mount_id and mount_id != "default":
                    raw_scope = f"mount:{mount_id}"
                is_priv = (
                    _truthy_flag(srec.get("private"))
                    or _truthy_flag(lrec.get("private"))
                    or _is_private_epic_ref(epic_id, private_epic_ids)
                    or any(_is_private_session_path(p, private_prefixes) for p in paths)
                    or _text_mentions_private_ref(f"{intent} {branch}", private_epic_ids, private_prefixes)
                )
                scope_id = _derive_scope_id(
                    explicit_scope=raw_scope,
                    visibility=srec.get("visibility") or lrec.get("visibility"),
                    is_private=is_priv,
                )
                if scope_id != cns_storage.SCOPE_PUBLIC:
                    is_priv = True
                title = intent or (f"{epic_id} ({agent or sid})" if epic_id else f"Ambient {agent or sid}")
                workstream = str(srec.get("workstream") or epic_id or branch or agent or sid).strip()
                body_text = " ".join(p for p in (title, intent, epic_id, branch, agent, tool, " ".join(paths)) if p)
                entries.append({
                    "session_id": sid,
                    "title": title,
                    "agent": agent,
                    "tool": tool,
                    "epic_id": epic_id,
                    "workstream": workstream,
                    "scope_id": scope_id,
                    "visibility": scope_id if is_priv else "public",
                    "is_private": is_priv,
                    "updated_at": _format_iso_from_epoch(ep_ts, ts_raw),
                    "updated_epoch": ep_ts,
                    "touched_paths": paths,
                    "body": body_text,
                    "summary_snippet": _clip_session_snippet(intent or title),
                    "tokens_meta": " ".join([sid, epic_id, branch, agent, tool, *paths]),
                    "source": "ambient",
                })

    # 3. messages.jsonl (grouped by session_id -> thread_id -> epic -> sender/kind)
    msg_text, msg_mt = _read_bounded_regular_text(
        bdir / "messages.jsonl", max_bytes=1024 * 1024, **read_kw
    )
    if msg_text:
        grouped: dict[str, dict[str, Any]] = {}
        raw_lines = msg_text.splitlines()[-_SESSION_MAX_BOARD_MESSAGES:]
        for line in raw_lines:
            s = line.strip()
            if not s:
                continue
            try:
                msg = json.loads(s)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            explicit_sid = str(msg.get("session_id") or msg.get("from_session_id") or "").strip()
            thread_id = str(msg.get("thread_id") or msg.get("thread") or "").strip()
            epic_ref = str(msg.get("to_epic") or msg.get("from_epic") or msg.get("epic") or msg.get("epic_id") or "").strip()
            sender = str(msg.get("from") or msg.get("from_agent") or msg.get("agent") or msg.get("author") or "").strip()
            kind = str(msg.get("kind") or "note").strip()
            if explicit_sid:
                gid = explicit_sid
            elif thread_id:
                gid = f"thread:{thread_id}"
            elif epic_ref:
                gid = f"board:epic:{epic_ref}"
            else:
                gid = f"board:{sender or 'unknown'}:{kind}"

            subject = str(msg.get("subject") or msg.get("title") or "").strip()
            body = str(msg.get("body") or msg.get("message") or msg.get("summary") or "").strip()
            msg_paths = _normalize_session_paths(
                msg.get("paths") or msg.get("owns_paths") or msg.get("files") or msg.get("touched_paths") or []
            )
            msg_tags = _normalize_session_paths(msg.get("tags") or [])
            ts_raw = str(msg.get("ts") or msg.get("timestamp") or msg.get("created_at") or "").strip()
            ep_ts = _parse_epoch(ts_raw, fallback_epoch=msg_mt) if ts_raw else msg_mt
            msg_priv = (
                _truthy_flag(msg.get("private"))
                or _truthy_flag(msg.get("is_private"))
                or _is_private_epic_ref(epic_ref, private_epic_ids)
                or _is_private_epic_ref(msg.get("from_epic"), private_epic_ids)
                or _is_private_epic_ref(msg.get("to_epic"), private_epic_ids)
                or any(_is_private_session_path(p, private_prefixes) for p in msg_paths)
                or _text_mentions_private_ref(f"{subject} {body}", private_epic_ids, private_prefixes)
            )
            msg_scope = _derive_scope_id(
                explicit_scope=msg.get("scope_id"),
                visibility=msg.get("visibility"),
                is_private=msg_priv,
            )
            if msg_scope != cns_storage.SCOPE_PUBLIC:
                msg_priv = True

            slot = grouped.get(gid)
            if slot is None:
                title_seed = subject or (body[:80] if body else f"{epic_ref or gid} board thread")
                slot = {
                    "session_id": gid,
                    "title": title_seed,
                    "agent": sender,
                    "tool": str(msg.get("tool") or "").strip(),
                    "epic_id": epic_ref,
                    "workstream": epic_ref or thread_id or sender or gid,
                    "scope_id": msg_scope,
                    "visibility": msg_scope if msg_priv else "public",
                    "is_private": msg_priv,
                    "updated_at": _format_iso_from_epoch(ep_ts, ts_raw),
                    "updated_epoch": ep_ts,
                    "touched_paths": [],
                    "body_parts": [],
                    "meta_parts": [gid, epic_ref, thread_id, kind, sender, *msg_tags],
                    "summary_snippet": _clip_session_snippet(subject or body),
                    "source": "board",
                }
                grouped[gid] = slot
            else:
                slot["scope_id"] = _clamp_monotonic_scope(slot["scope_id"], msg_scope)
                slot["is_private"] = bool(slot["is_private"] or msg_priv or slot["scope_id"] != cns_storage.SCOPE_PUBLIC)
                slot["visibility"] = slot["scope_id"] if slot["is_private"] else "public"
                if ep_ts >= slot["updated_epoch"]:
                    slot["updated_epoch"] = ep_ts
                    slot["updated_at"] = _format_iso_from_epoch(ep_ts, ts_raw)
                    if subject or body:
                        slot["summary_snippet"] = _clip_session_snippet(subject or body)
                if not slot["epic_id"] and epic_ref:
                    slot["epic_id"] = epic_ref
                if not slot["agent"] and sender:
                    slot["agent"] = sender
            for p in msg_paths:
                if p not in slot["touched_paths"]:
                    slot["touched_paths"].append(p)
            slot["meta_parts"].extend(msg_paths)
            slot["meta_parts"].extend(msg_tags)
            piece = " — ".join(x for x in (subject, body[:500]) if x)
            if piece:
                slot["body_parts"].append(piece)

        for slot in grouped.values():
            entries.append({
                "session_id": slot["session_id"],
                "title": slot["title"],
                "agent": slot["agent"],
                "tool": slot["tool"],
                "epic_id": slot["epic_id"],
                "workstream": slot["workstream"],
                "scope_id": slot["scope_id"],
                "visibility": slot["visibility"],
                "is_private": slot["is_private"],
                "updated_at": slot["updated_at"],
                "updated_epoch": slot["updated_epoch"],
                "touched_paths": slot["touched_paths"],
                "body": "\n".join(slot["body_parts"])[:_SESSION_MAX_BODY_CHARS],
                "summary_snippet": slot["summary_snippet"],
                "tokens_meta": " ".join(str(x) for x in slot["meta_parts"] if x),
                "source": "board",
            })

    return entries


def _collect_local_private_sessions(
    root: Path,
    *,
    provider: Any = None,
    real_root: Path | None = None,
    backend_id: str | None = None,
    mount_id: str | None = None,
) -> list[dict[str, Any]]:
    """Collect optional session metadata from gitignored ``.cns-local/`` / ``.eos-local/`` (always local_private)."""
    entries: list[dict[str, Any]] = []
    eff_root = real_root if real_root is not None else Path(os.path.realpath(str(root)))
    read_kw: dict[str, Any] = {
        "boundary_root": eff_root,
        "provider": provider,
        "real_boundary": eff_root,
        "backend_id": backend_id,
        "mount_id": mount_id,
    }

    def _entry_from_dict(obj: dict[str, Any], fallback_id: str, mtime: float, source_tag: str) -> dict[str, Any]:
        sid = str(obj.get("session_id") or obj.get("id") or fallback_id).strip()
        title = str(obj.get("title") or obj.get("subject") or obj.get("summary") or sid).strip()
        agent = str(obj.get("agent") or obj.get("owner") or "").strip()
        tool = str(obj.get("tool") or obj.get("writer_tool") or "").strip()
        epic_id = str(obj.get("epic_id") or obj.get("epic") or "").strip()
        workstream = str(obj.get("workstream") or epic_id or sid).strip()
        paths = _normalize_session_paths(
            obj.get("touched_paths") or obj.get("owns_paths") or obj.get("paths") or obj.get("files") or []
        )
        notes = str(obj.get("summary") or obj.get("notes") or obj.get("body") or obj.get("decision") or "").strip()
        ts_raw = str(obj.get("updated_at") or obj.get("last_seen") or obj.get("ts") or obj.get("created_at") or "").strip()
        ep_ts = _parse_epoch(ts_raw, fallback_epoch=mtime) if ts_raw else mtime
        body = " ".join(p for p in (title, notes, epic_id, workstream, agent, tool, " ".join(paths)) if p)
        return {
            "session_id": sid,
            "title": title[:160],
            "agent": agent,
            "tool": tool,
            "epic_id": epic_id,
            "workstream": workstream,
            "scope_id": cns_storage.SCOPE_LOCAL_PRIVATE,
            "visibility": cns_storage.SCOPE_LOCAL_PRIVATE,
            "is_private": True,
            "updated_at": _format_iso_from_epoch(ep_ts, ts_raw),
            "updated_epoch": ep_ts,
            "touched_paths": paths,
            "body": body[:_SESSION_MAX_BODY_CHARS],
            "summary_snippet": _clip_session_snippet(notes or title),
            "tokens_meta": " ".join([sid, epic_id, workstream, agent, tool, *paths]),
            "source": source_tag,
        }

    for local_name in (".cns-local", ".eos-local"):
        ldir = root / local_name
        if not ldir.exists() or os.path.islink(str(ldir)) or not ldir.is_dir():
            continue
        try:
            _assert_no_symlink_or_escape(ldir, boundary_root=eff_root, label=local_name)
        except RecallSecurityError:
            continue

        # Single JSON files: session_metadata.json, sessions.json, decision_ledger.json
        for fn in ("session_metadata.json", "sessions.json"):
            txt, mt = _read_bounded_regular_text(
                ldir / fn, max_bytes=_SESSION_MAX_LOCAL_FILE_BYTES, **read_kw
            )
            if not txt:
                continue
            try:
                loaded = json.loads(txt)
            except json.JSONDecodeError:
                continue
            if isinstance(loaded, list):
                for idx, item in enumerate(loaded):
                    if isinstance(item, dict):
                        entries.append(_entry_from_dict(item, f"local:{fn}:{idx}", mt, "local_private"))
            elif isinstance(loaded, dict):
                nested = loaded.get("sessions")
                if isinstance(nested, dict):
                    for k, v in nested.items():
                        if isinstance(v, dict):
                            entries.append(_entry_from_dict(v, str(k), mt, "local_private"))
                elif isinstance(nested, list):
                    for idx, item in enumerate(nested):
                        if isinstance(item, dict):
                            entries.append(_entry_from_dict(item, f"local:{fn}:{idx}", mt, "local_private"))
                else:
                    entries.append(_entry_from_dict(loaded, f"local:{fn}", mt, "local_private"))

        dl_txt, dl_mt = _read_bounded_regular_text(
            ldir / "decision_ledger.json", max_bytes=_SESSION_MAX_LOCAL_FILE_BYTES, **read_kw
        )
        if dl_txt:
            try:
                dl_obj = json.loads(dl_txt)
            except json.JSONDecodeError:
                dl_obj = None
            raw_decs = dl_obj.get("decisions") if isinstance(dl_obj, dict) else (dl_obj if isinstance(dl_obj, list) else [])
            if isinstance(raw_decs, dict):
                decs: list[Any] = list(raw_decs.values())
            elif isinstance(raw_decs, list):
                decs = raw_decs
            else:
                decs = []
            if decs:
                snippets: list[str] = []
                for dec in decs[:64]:
                    if isinstance(dec, dict):
                        did = str(dec.get("id") or "").strip()
                        dt = str(dec.get("title") or dec.get("summary") or dec.get("decision") or "").strip()
                        if did or dt:
                            snippets.append(f"{did}: {dt}".strip(": "))
                if snippets:
                    entries.append({
                        "session_id": f"local:decision_ledger:{local_name}",
                        "title": "Private Decision Ledger",
                        "agent": "",
                        "tool": "",
                        "epic_id": "",
                        "workstream": "private_decisions",
                        "scope_id": cns_storage.SCOPE_LOCAL_PRIVATE,
                        "visibility": cns_storage.SCOPE_LOCAL_PRIVATE,
                        "is_private": True,
                        "updated_at": _format_iso_from_epoch(dl_mt),
                        "updated_epoch": dl_mt,
                        "touched_paths": [],
                        "body": "\n".join(snippets)[:_SESSION_MAX_BODY_CHARS],
                        "summary_snippet": _clip_session_snippet(" | ".join(snippets[:3])),
                        "tokens_meta": "decision_ledger private_decisions",
                        "source": "local_private",
                    })

        for dsub in ("sessions", "handoffs"):
            dp = ldir / dsub
            if not dp.exists() or os.path.islink(str(dp)) or not dp.is_dir():
                continue
            try:
                _assert_no_symlink_or_escape(dp, boundary_root=eff_root, label=dsub)
                file_list = sorted(os.scandir(dp), key=lambda e: e.name)[:128]
            except (OSError, RecallSecurityError):
                continue
            for ent in file_list:
                try:
                    if ent.is_symlink() or not ent.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                fp = Path(ent.path)
                if fp.suffix.lower() == ".json":
                    txt, mt = _read_bounded_regular_text(
                        fp, max_bytes=_SESSION_MAX_LOCAL_FILE_BYTES, **read_kw
                    )
                    if not txt:
                        continue
                    try:
                        loaded = json.loads(txt)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(loaded, dict):
                        entries.append(_entry_from_dict(loaded, f"local:{dsub}:{fp.stem}", mt, "local_private"))
                elif fp.suffix.lower() == ".md":
                    txt, mt = _read_bounded_regular_text(
                        fp, max_bytes=32768, **read_kw
                    )
                    if not txt.strip():
                        continue
                    first_line = next((ln.lstrip("#").strip() for ln in txt.splitlines() if ln.strip()), fp.stem)
                    entries.append({
                        "session_id": f"local:{dsub}:{fp.stem}",
                        "title": first_line[:140],
                        "agent": "",
                        "tool": "",
                        "epic_id": "",
                        "workstream": dsub,
                        "scope_id": cns_storage.SCOPE_LOCAL_PRIVATE,
                        "visibility": cns_storage.SCOPE_LOCAL_PRIVATE,
                        "is_private": True,
                        "updated_at": _format_iso_from_epoch(mt),
                        "updated_epoch": mt,
                        "touched_paths": [],
                        "body": txt[:_SESSION_MAX_BODY_CHARS],
                        "summary_snippet": _clip_session_snippet(txt),
                        "tokens_meta": f"local {dsub} {fp.stem}",
                        "source": "local_private",
                    })

    return entries


def _merge_session_entry(
    bucket: dict[str, dict[str, Any]],
    entry: dict[str, Any],
    *,
    private_prefixes: Sequence[str],
    private_epic_ids: set[str],
) -> None:
    """Merge a session record into ``bucket`` with monotonic privacy clamping and secret scrubbing."""
    sid = _scrub_session_text(entry.get("session_id") or "").strip()
    if not sid:
        return
    title = _scrub_session_text(entry.get("title") or sid).strip() or sid
    agent = _scrub_session_text(entry.get("agent") or "").strip()
    tool = _scrub_session_text(entry.get("tool") or "").strip()
    epic_id = _scrub_session_text(entry.get("epic_id") or "").strip()
    workstream = _scrub_session_text(entry.get("workstream") or epic_id or sid).strip()
    raw_paths = _normalize_session_paths(entry.get("touched_paths") or [])
    body = _scrub_session_text(entry.get("body") or "").strip()
    summary_snippet = _clip_session_snippet(entry.get("summary_snippet") or body or title)
    tokens_meta = _scrub_session_text(entry.get("tokens_meta") or "").strip()
    source = _scrub_session_text(entry.get("source") or "session").strip()
    try:
        updated_epoch = float(entry.get("updated_epoch") or 0.0)
    except (TypeError, ValueError):
        updated_epoch = 0.0
    updated_at = _format_iso_from_epoch(updated_epoch, entry.get("updated_at") or "")

    # Fail-closed privacy classification across paths, epic refs, and text refs
    hit_priv_ref = (
        bool(entry.get("is_private"))
        or _is_private_epic_ref(epic_id, private_epic_ids)
        or any(_is_private_session_path(p, private_prefixes) for p in raw_paths)
        or _text_mentions_private_ref(f"{title}\n{body}\n{summary_snippet}\n{tokens_meta}", private_epic_ids, private_prefixes)
    )
    eff_scope = _derive_scope_id(
        explicit_scope=entry.get("scope_id"),
        visibility=entry.get("visibility"),
        is_private=hit_priv_ref,
    )
    is_priv = bool(hit_priv_ref or eff_scope != cns_storage.SCOPE_PUBLIC)
    eff_vis = eff_scope if is_priv else "public"

    if not is_priv:
        # Defense-in-depth: strip any private path prefix from public rows
        raw_paths = [p for p in raw_paths if not _is_private_session_path(p, private_prefixes)]

    prev = bucket.get(sid)
    if prev is None:
        bucket[sid] = {
            "session_id": sid,
            "title": title,
            "agent": agent,
            "tool": tool,
            "epic_id": epic_id,
            "workstream": workstream,
            "scope_id": eff_scope,
            "visibility": eff_vis,
            "is_private": is_priv,
            "updated_at": updated_at,
            "updated_epoch": updated_epoch,
            "touched_paths": raw_paths,
            "body": body[:_SESSION_MAX_BODY_CHARS],
            "summary_snippet": summary_snippet,
            "tokens_meta": tokens_meta,
            "sources": [source] if source else [],
        }
        return

    # Monotonic privacy clamp: never downgrade a private session to public on merge
    merged_scope = _clamp_monotonic_scope(prev["scope_id"], eff_scope)
    merged_priv = bool(prev["is_private"] or is_priv or merged_scope != cns_storage.SCOPE_PUBLIC)
    prev["scope_id"] = merged_scope
    prev["is_private"] = merged_priv
    prev["visibility"] = merged_scope if merged_priv else "public"

    if updated_epoch >= prev["updated_epoch"]:
        prev["updated_epoch"] = updated_epoch
        if updated_at:
            prev["updated_at"] = updated_at
        if summary_snippet and len(summary_snippet) >= 8:
            prev["summary_snippet"] = summary_snippet
    if title and (prev["title"].startswith(("Session ", "Ambient ", "board:")) or len(prev["title"]) < 8):
        prev["title"] = title
    if agent and not prev["agent"]:
        prev["agent"] = agent
    if tool and not prev["tool"]:
        prev["tool"] = tool
    if epic_id and not prev["epic_id"]:
        prev["epic_id"] = epic_id
    if workstream and (not prev["workstream"] or prev["workstream"] == sid):
        prev["workstream"] = workstream

    for p in raw_paths:
        if p not in prev["touched_paths"]:
            prev["touched_paths"].append(p)
    if not merged_priv:
        prev["touched_paths"] = [p for p in prev["touched_paths"] if not _is_private_session_path(p, private_prefixes)]

    if body and body not in prev["body"]:
        prev["body"] = (prev["body"] + "\n" + body).strip()[:_SESSION_MAX_BODY_CHARS]
    if tokens_meta:
        merged_toks = list(dict.fromkeys((prev["tokens_meta"] + " " + tokens_meta).split()))
        prev["tokens_meta"] = " ".join(merged_toks)[:2000]
    if source and source not in prev["sources"]:
        prev["sources"].append(source)


def index_sessions_for_recall(
    repo_root: Path | str,
    conn: sqlite3.Connection,
    *,
    include_private: bool = True,
    force_like: bool = False,
) -> dict[str, Any]:
    """Index cross-session & workstream records into privacy-partitioned FTS5 tables.

    Public records go strictly into ``session_fts_public``; private/non-public records
    go strictly into ``session_fts_private``. Inline secrets are redacted before insert.
    """
    root = _resolve_repo_root(repo_root)
    real_root = Path(os.path.realpath(str(root)))
    fts_mode = _init_session_index_schema(conn, force_like=force_like)
    discovered_epics = _discover_epic_dirs_for_sessions(root)
    stat_sig = _compute_session_stat_sig(root, epic_dirs=discovered_epics)

    # Cache StoreRegistry provider ONCE per indexing pass (avoids per-file provider construction).
    cached_prov: Any = None
    cached_backend: str | None = None
    cached_mount: str | None = None
    try:
        cached_prov = cns_storage.StoreRegistry.for_repo(real_root).get_provider()
        cached_backend = str(cached_prov.capabilities().backend_id)
        cached_mount = str(getattr(cached_prov, "mount_id", None) or cns_storage.DEFAULT_MOUNT)
    except Exception:  # noqa: BLE001 — fail closed if store registry unavailable
        cached_prov = None

    try:
        policy = cns_privacy.load_privacy_policy(root)
    except Exception:  # noqa: BLE001 — fail closed if privacy policy fails to load
        policy = None
    all_streams, _streams_ok = _load_live_streams_fail_closed(root)
    stream_floors = _compile_non_public_stream_floors(root, all_streams)

    prov_kw: dict[str, Any] = {
        "provider": cached_prov,
        "real_root": real_root,
        "backend_id": cached_backend,
        "mount_id": cached_mount,
    }
    epic_entries, private_epic_ids, private_prefixes = _collect_epic_and_card_sessions(
        root, policy=policy, stream_floors=stream_floors, epic_dirs=discovered_epics, **prov_kw
    )
    board_entries = _collect_board_presence_ambient_sessions(
        root, private_epic_ids=private_epic_ids, private_prefixes=private_prefixes, **prov_kw
    )
    local_entries = _collect_local_private_sessions(root, **prov_kw) if include_private else []

    bucket: dict[str, dict[str, Any]] = {}
    for entry in (*epic_entries, *board_entries, *local_entries):
        _merge_session_entry(
            bucket,
            entry,
            private_prefixes=private_prefixes,
            private_epic_ids=private_epic_ids,
        )

    # Clear & repopulate atomically inside caller's transaction
    conn.execute("DELETE FROM session_fts_public")
    conn.execute("DELETE FROM session_fts_private")
    conn.execute("DELETE FROM session_records")

    pub_count = 0
    priv_count = 0
    for rec in sorted(bucket.values(), key=lambda r: (-float(r["updated_epoch"]), str(r["session_id"]))):
        is_priv = bool(rec["is_private"] or rec["scope_id"] != cns_storage.SCOPE_PUBLIC)
        if is_priv and not include_private:
            continue

        # Final non-leakage check before routing into session_fts_public
        scrubbed_paths = [
            _scrub_session_text(p)
            for p in rec["touched_paths"]
            if is_priv or not _is_private_session_path(p, private_prefixes)
        ]
        scrubbed_title = _scrub_session_text(rec["title"])
        scrubbed_body = _scrub_session_text(rec["body"])
        scrubbed_snippet = _clip_session_snippet(rec["summary_snippet"] or scrubbed_body or scrubbed_title)
        scrubbed_meta = _scrub_session_text(
            " ".join([
                rec["session_id"],
                rec["epic_id"],
                rec["workstream"],
                rec["agent"],
                rec["tool"],
                "+".join(rec["sources"]),
                " ".join(scrubbed_paths[:40]),
                rec["tokens_meta"],
            ])
        )
        if not is_priv and _text_mentions_private_ref(
            f"{scrubbed_title}\n{scrubbed_body}\n{scrubbed_snippet}\n{scrubbed_meta}",
            private_epic_ids,
            private_prefixes,
        ):
            is_priv = True
            rec["scope_id"] = cns_storage.SCOPE_LOCAL_PRIVATE
            rec["visibility"] = cns_storage.SCOPE_LOCAL_PRIVATE
            if not include_private:
                continue

        cur = conn.execute(
            """
            INSERT INTO session_records (
                session_id, title, agent, tool, epic_id, workstream,
                scope_id, visibility, is_private, updated_at, updated_epoch,
                touched_paths_json, summary_snippet, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec["session_id"],
                scrubbed_title,
                _scrub_session_text(rec["agent"]),
                _scrub_session_text(rec["tool"]),
                _scrub_session_text(rec["epic_id"]),
                _scrub_session_text(rec["workstream"]),
                str(rec["scope_id"]),
                str(rec["visibility"]),
                1 if is_priv else 0,
                str(rec["updated_at"]),
                float(rec["updated_epoch"]),
                json.dumps(scrubbed_paths, ensure_ascii=False),
                scrubbed_snippet,
                "+".join(rec["sources"]) or "session",
            ),
        )
        rid = int(cur.lastrowid)
        target_fts = "session_fts_private" if is_priv else "session_fts_public"
        conn.execute(
            f"INSERT INTO {target_fts}(rowid, session_id, title, body, tokens_meta) VALUES (?, ?, ?, ?, ?)",
            (rid, rec["session_id"], scrubbed_title, scrubbed_body, scrubbed_meta),
        )
        if is_priv:
            priv_count += 1
        else:
            pub_count += 1

    conn.execute(
        "INSERT OR REPLACE INTO session_index_meta(key, value) VALUES ('session_stat_sig', ?)",
        (stat_sig,),
    )
    conn.execute(
        "INSERT OR REPLACE INTO session_index_meta(key, value) VALUES ('fts_mode', ?)",
        (fts_mode,),
    )
    conn.execute(
        "INSERT OR REPLACE INTO session_index_meta(key, value) VALUES ('schema_version', ?)",
        (SESSION_INDEX_SCHEMA_VERSION,),
    )
    return {
        "indexed": pub_count + priv_count,
        "public_sessions": pub_count,
        "private_sessions": priv_count,
        "total_sessions": pub_count + priv_count,
        "mode": fts_mode,
        "stat_sig": stat_sig,
    }


def _refresh_sessions_if_stale(
    root: Path,
    conn: sqlite3.Connection,
    *,
    include_private: bool = True,
) -> bool:
    """Refresh session finder tables inside ``conn`` only when missing or stale."""
    try:
        rows = conn.execute(
            "SELECT key, value FROM session_index_meta WHERE key IN ('schema_version', 'session_stat_sig')"
        ).fetchall()
        meta = {str(r[0]): str(r[1]) for r in rows}
    except sqlite3.OperationalError:
        meta = {}
    sig = _compute_session_stat_sig(root)
    if meta.get("schema_version") == SESSION_INDEX_SCHEMA_VERSION and meta.get("session_stat_sig") == sig:
        return False
    index_sessions_for_recall(root, conn, include_private=include_private)
    return True


def _session_fts_match_exprs(query: str) -> tuple[str, str, list[str]]:
    """Build safe ``(and_expr, or_expr, like_tokens)`` for natural-language session queries."""
    raw = str(query or "").strip()
    if not raw:
        return "", "", []
    all_toks: list[str] = []
    seen_all: set[str] = set()
    for part in re.split(r"[\s,;]+", raw):
        cleaned = part.strip("\"'()[]{}*+^:?!")
        if not cleaned or not re.search(r"\w", cleaned, re.UNICODE):
            continue
        key = cleaned.lower()
        if key in seen_all:
            continue
        seen_all.add(key)
        all_toks.append(cleaned)
        if len(all_toks) >= MAX_QUERY_TOKENS:
            break
    if not all_toks:
        return "", "", []
    content_toks = [t for t in all_toks if t.lower() not in _SESSION_STOPWORDS]
    toks = content_toks if content_toks else all_toks
    quoted_prefix = ['"' + t.replace('"', '""') + '"*' for t in toks]
    and_expr = " AND ".join(quoted_prefix)
    or_expr = " OR ".join(quoted_prefix)
    return and_expr, or_expr, toks


def _format_session_match_row(
    row: sqlite3.Row,
    *,
    score: float,
    snippet: str = "",
) -> dict[str, Any]:
    try:
        paths = json.loads(str(row["touched_paths_json"] or "[]"))
        if not isinstance(paths, list):
            paths = []
    except ValueError:
        paths = []
    clean_paths = [_scrub_session_text(p) for p in paths if p]
    raw_snip = snippet or str(row["summary_snippet"] or "")
    return {
        "session_id": str(row["session_id"]),
        "title": _scrub_session_text(row["title"]),
        "epic_id": _scrub_session_text(row["epic_id"]),
        "workstream": _scrub_session_text(row["workstream"]),
        "agent": _scrub_session_text(row["agent"]),
        "tool": _scrub_session_text(row["tool"]),
        "updated_at": str(row["updated_at"]),
        "matched_snippet": _clip_session_snippet(raw_snip),
        "touched_paths": clean_paths,
        "scope_id": str(row["scope_id"]),
        "visibility": str(row["visibility"]),
        "source": str(row["source"]),
        "score": round(float(score), 6),
    }


def _query_session_tables(
    conn: sqlite3.Connection,
    *,
    query: str,
    limit: int,
    eff_viewer: cns_storage.ViewerContext,
    allow_private_fts: bool,
    fts_mode: str,
    epic_filter: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Execute privacy-partitioned session lookup over ``conn``; never touches ``session_fts_private`` unless authorized.

    Incomparable custom scopes (e.g. ``mount:*``, ``tenant:*``, ``stream:*``) are
    scored separately per-scope without FTS5 ``bm25()`` so term frequencies never
    leak BM25 IDF across custom scopes.
    """
    if not eff_viewer.visible:
        return [], 0

    standard_scopes = frozenset({
        cns_storage.SCOPE_PUBLIC,
        cns_storage.SCOPE_REPO_PRIVATE,
        cns_storage.SCOPE_LOCAL_PRIVATE,
    })
    vis_scopes = sorted(eff_viewer.visible)
    pub_allowed = eff_viewer.can_see(cns_storage.SCOPE_PUBLIC)
    non_pub_scopes = sorted(s for s in vis_scopes if s != cns_storage.SCOPE_PUBLIC)
    eff_allow_priv = bool(allow_private_fts and non_pub_scopes)
    if not pub_allowed and not eff_allow_priv:
        return [], 0

    std_priv_scopes = [s for s in non_pub_scopes if s in standard_scopes]
    custom_scopes = [s for s in non_pub_scopes if s not in standard_scopes]

    clean_epic = str(epic_filter or "").strip().upper()
    epic_sql = " AND UPPER(r.epic_id) = ?" if clean_epic else ""
    epic_params: list[Any] = [clean_epic] if clean_epic else []

    scope_ph = ",".join("?" for _ in vis_scopes)
    priv_gate_sql = "" if eff_allow_priv else " AND r.is_private = 0 AND r.scope_id = 'public'"

    # Visible count only (zero private-count oracle)
    cnt_row = conn.execute(
        f"SELECT COUNT(*) FROM session_records r WHERE r.scope_id IN ({scope_ph}){priv_gate_sql}{epic_sql}",
        [*vis_scopes, *epic_params],
    ).fetchone()
    visible_total = int(cnt_row[0]) if cnt_row else 0

    clean_query = str(query or "").strip()
    if not clean_query:
        rows = conn.execute(
            f"""
            SELECT r.*
            FROM session_records r
            WHERE r.scope_id IN ({scope_ph}){priv_gate_sql}{epic_sql}
            ORDER BY r.updated_epoch DESC, r.session_id ASC
            LIMIT ?
            """,
            [*vis_scopes, *epic_params, limit],
        ).fetchall()
        matches = [
            _format_session_match_row(r, score=1.0)
            for r in rows
            if eff_viewer.can_see(str(r["scope_id"])) and (eff_allow_priv or (not int(r["is_private"]) and str(r["scope_id"]) == cns_storage.SCOPE_PUBLIC))
        ]
        return matches[:limit], visible_total

    and_expr, or_expr, like_toks = _session_fts_match_exprs(clean_query)
    if not like_toks:
        return [], visible_total

    # Detect whether any incomparable custom-scope rows exist in session_records when private FTS is enabled
    has_custom_rows = False
    if eff_allow_priv and (custom_scopes or std_priv_scopes):
        cust_chk = conn.execute(
            "SELECT 1 FROM session_records WHERE scope_id NOT IN ('public', 'repo_private', 'local_private') LIMIT 1"
        ).fetchone()
        has_custom_rows = cust_chk is not None

    now_ep = time.time()
    best_by_sid: dict[str, tuple[float, sqlite3.Row, str]] = {}

    # Build partition query specs: (table_name, is_priv_table, allowed_scopes_list, force_like_no_idf)
    partitions: list[tuple[str, bool, list[str], bool]] = []
    if pub_allowed:
        partitions.append(("session_fts_public", False, [cns_storage.SCOPE_PUBLIC], fts_mode != "fts5"))
    if eff_allow_priv:
        if std_priv_scopes:
            # Avoid FTS5 bm25() over session_fts_private when custom-scope rows share the table (no IDF leak).
            partitions.append(("session_fts_private", True, std_priv_scopes, (fts_mode != "fts5") or has_custom_rows))
        # Each custom scope (mount:*, tenant:*, stream:*) is always queried and scored independently via LIKE.
        for c_scope in custom_scopes:
            partitions.append(("session_fts_private", True, [c_scope], True))

    def _accumulate(expr: str, *, mode_weight: float) -> None:
        fetch_cap = max(limit * 4, 40)
        for tbl, is_priv_tbl, part_scopes, use_like in partitions:
            if is_priv_tbl and not eff_allow_priv:
                continue
            p_ph = ",".join("?" for _ in part_scopes)
            p_gate = "" if is_priv_tbl else " AND r.is_private = 0 AND r.scope_id = 'public'"
            if not use_like:
                sql = (
                    f"SELECT r.*, bm25({tbl}, 0.0, 6.0, 1.5, 4.0) AS raw_bm25, "
                    f"snippet({tbl}, 2, '[', ']', '...', 18) AS hit_snip "
                    f"FROM {tbl} "
                    f"JOIN session_records r ON r.rid = {tbl}.rowid "
                    f"WHERE {tbl} MATCH ? AND r.scope_id IN ({p_ph}){p_gate}{epic_sql} "
                    f"ORDER BY bm25({tbl}, 0.0, 6.0, 1.5, 4.0) ASC, r.updated_epoch DESC "
                    f"LIMIT ?"
                )
                params: list[Any] = [expr, *part_scopes, *epic_params, fetch_cap]
                try:
                    cur_rows = conn.execute(sql, params).fetchall()
                except sqlite3.OperationalError:
                    continue
                for r in cur_rows:
                    sc = str(r["scope_id"])
                    if not eff_viewer.can_see(sc):
                        continue
                    if not eff_allow_priv and (int(r["is_private"]) or sc != cns_storage.SCOPE_PUBLIC):
                        continue
                    base = max(0.01, -float(r["raw_bm25"] or 0.0)) * mode_weight
                    age_days = max(0.0, (now_ep - float(r["updated_epoch"] or 0.0)) / 86400.0)
                    recency = 1.0 + 0.15 / (1.0 + age_days / 30.0)
                    score = base * recency
                    sid = str(r["session_id"])
                    prev = best_by_sid.get(sid)
                    if prev is None or score > prev[0]:
                        best_by_sid[sid] = (score, r, str(r["hit_snip"] or r["summary_snippet"] or ""))
            else:
                # Per-scope LIKE scoring (used when SQLite lacks FTS5 or for custom-scope IDF isolation)
                tok_clauses: list[str] = []
                tok_params: list[Any] = []
                for tok in like_toks:
                    pat = f"%{_like_escape(tok.lower())}%"
                    tok_clauses.append(
                        f"(LOWER({tbl}.title) LIKE ? ESCAPE '\\' OR LOWER({tbl}.body) LIKE ? ESCAPE '\\' OR LOWER({tbl}.tokens_meta) LIKE ? ESCAPE '\\')"
                    )
                    tok_params.extend([pat, pat, pat])
                joiner = " AND " if mode_weight >= 1.0 else " OR "
                join_cond = f"r.rid = {tbl}.rowid" if fts_mode == "fts5" else f"r.session_id = {tbl}.session_id"
                sql = (
                    f"SELECT r.*, {tbl}.title AS _t, {tbl}.body AS _b, {tbl}.tokens_meta AS _m "
                    f"FROM {tbl} "
                    f"JOIN session_records r ON {join_cond} "
                    f"WHERE ({joiner.join(tok_clauses)}) AND r.scope_id IN ({p_ph}){p_gate}{epic_sql} "
                    f"ORDER BY r.updated_epoch DESC "
                    f"LIMIT ?"
                )
                cur_rows = conn.execute(sql, [*tok_params, *part_scopes, *epic_params, fetch_cap]).fetchall()
                for r in cur_rows:
                    sc = str(r["scope_id"])
                    if not eff_viewer.can_see(sc):
                        continue
                    if not eff_allow_priv and (int(r["is_private"]) or sc != cns_storage.SCOPE_PUBLIC):
                        continue
                    hay_title = str(r["_t"] or "").lower()
                    hay_body = str(r["_b"] or "").lower()
                    hay_meta = str(r["_m"] or "").lower()
                    hits = 0.0
                    for tok in like_toks:
                        tl = tok.lower()
                        if tl in hay_title:
                            hits += 3.0
                        if tl in hay_meta:
                            hits += 2.0
                        if tl in hay_body:
                            hits += 1.0
                    score = max(0.01, hits) * mode_weight
                    sid = str(r["session_id"])
                    prev = best_by_sid.get(sid)
                    if prev is None or score > prev[0]:
                        best_by_sid[sid] = (score, r, str(r["summary_snippet"] or ""))

    _accumulate(and_expr, mode_weight=1.0)
    if len(best_by_sid) < min(limit, 3) and len(like_toks) > 1:
        _accumulate(or_expr, mode_weight=0.55)

    ranked = sorted(
        best_by_sid.values(),
        key=lambda item: (-item[0], -float(item[1]["updated_epoch"] or 0.0), str(item[1]["session_id"])),
    )
    matches = [_format_session_match_row(r, score=score, snippet=snip) for score, r, snip in ranked[:limit]]
    return matches, visible_total


def find_sessions(
    repo_root: Path | str,
    query: str = "",
    *,
    limit: int = 10,
    viewer: cns_storage.ViewerContext | None = None,
    exclude_private: bool = False,
    rebuild: bool = False,
    readonly: bool = False,
    epic_filter: str | None = None,
    scopes: Sequence[str] | str | None = None,
) -> dict[str, Any]:
    """Answer 'which chat/workstream did I do X in?' via privacy-partitioned local FTS5.

    Strict PRIV-06 / ViewerContext isolation: when ``exclude_private=True`` or ``viewer``
    has no non-public scopes, ``session_fts_private`` is NEVER queried and no private or
    out-of-scope rows or counts are returned. When ``readonly=True``, the on-disk SQLite
    index is never created or modified (stale/missing indexes query ephemeral ``:memory:``).
    """
    started = time.perf_counter()
    root = _resolve_repo_root(repo_root)
    eff_limit = max(1, min(int(limit), 100))
    eff_viewer = resolve_viewer_context(
        viewer=viewer,
        exclude_private=True if exclude_private else None,
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    non_public_scopes = frozenset(eff_viewer.visible) - {cns_storage.SCOPE_PUBLIC}
    allow_private_fts = (
        (not bool(exclude_private))
        and (not eff_viewer.is_static_export)
        and bool(non_public_scopes)
    )
    eff_excl = not allow_private_fts
    current_sig = _compute_session_stat_sig(root)

    # Fast read-only path when index already exists and is fresh
    if not rebuild:
        ro_conn: sqlite3.Connection | None = None
        try:
            local_dir = recall_local_dir(root)
            if local_dir.exists():
                _ldir, db_path, sidecars = _validate_recall_db_paths(root, create_dir=False)
                if db_path.is_file() and not os.path.islink(str(db_path)) and not db_path.is_symlink():
                    for sc in sidecars:
                        if os.path.islink(str(sc)) or sc.is_symlink():
                            raise RecallSecurityError(f"Refusing symlinked recall sidecar file: {sc}")
                    uri = f"file:{urllib.parse.quote(str(db_path))}?mode=ro"
                    ro_conn = sqlite3.connect(uri, uri=True, timeout=5.0)
                    ro_conn.row_factory = sqlite3.Row
                    if hasattr(ro_conn, "enable_load_extension"):
                        ro_conn.enable_load_extension(False)
                    ro_conn.execute("PRAGMA busy_timeout=5000;")
                    ro_conn.execute("PRAGMA query_only=ON;")
                    meta_rows = {
                        str(r[0]): str(r[1])
                        for r in ro_conn.execute(
                            "SELECT key, value FROM session_index_meta WHERE key IN ('schema_version', 'session_stat_sig', 'fts_mode')"
                        ).fetchall()
                    }
                    if (
                        meta_rows.get("schema_version") == SESSION_INDEX_SCHEMA_VERSION
                        and meta_rows.get("session_stat_sig") == current_sig
                    ):
                        fts_mode = meta_rows.get("fts_mode") or "fts5"
                        matches, visible_total = _query_session_tables(
                            ro_conn,
                            query=query,
                            limit=eff_limit,
                            eff_viewer=eff_viewer,
                            allow_private_fts=allow_private_fts,
                            fts_mode=fts_mode,
                            epic_filter=epic_filter,
                        )
                        return {
                            "ok": True,
                            "query": str(query or ""),
                            "matches": matches,
                            "total_matches": len(matches),
                            "indexed_sessions": visible_total,
                            "mode": fts_mode,
                            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
                            "exclude_private": eff_excl,
                            "readonly": bool(readonly),
                        }
        except RecallSecurityError:
            raise
        except (OSError, sqlite3.DatabaseError):
            pass
        finally:
            if ro_conn is not None:
                try:
                    ro_conn.close()
                except sqlite3.Error:
                    pass

    # Refresh path (ephemeral :memory: when readonly=True, else RW on disk with 0o600 permissions)
    fts_mode = "fts5"
    matches: list[dict[str, Any]] = []
    visible_total = 0

    def _run_ephemeral_memory() -> tuple[str, list[dict[str, Any]], int]:
        mem = sqlite3.connect(":memory:")
        mem.row_factory = sqlite3.Row
        try:
            stats_m = index_sessions_for_recall(root, mem, include_private=allow_private_fts)
            m_mode = str(stats_m["mode"])
            m_matches, m_total = _query_session_tables(
                mem,
                query=query,
                limit=eff_limit,
                eff_viewer=eff_viewer,
                allow_private_fts=allow_private_fts,
                fts_mode=m_mode,
                epic_filter=epic_filter,
            )
            return m_mode, m_matches, m_total
        finally:
            mem.close()

    if readonly:
        fts_mode, matches, visible_total = _run_ephemeral_memory()
    else:
        try:
            with recall_index_lock(root):
                conn = _open_recall_db(root, create=True, init_schema=False)
                assert conn is not None
                try:
                    if rebuild:
                        stats = index_sessions_for_recall(root, conn, include_private=True)
                        fts_mode = str(stats["mode"])
                        conn.commit()
                    else:
                        try:
                            meta_rows = {
                                str(r[0]): str(r[1])
                                for r in conn.execute(
                                    "SELECT key, value FROM session_index_meta WHERE key IN ('schema_version', 'session_stat_sig', 'fts_mode')"
                                ).fetchall()
                            }
                        except sqlite3.OperationalError:
                            meta_rows = {}
                        if (
                            meta_rows.get("schema_version") != SESSION_INDEX_SCHEMA_VERSION
                            or meta_rows.get("session_stat_sig") != current_sig
                        ):
                            stats = index_sessions_for_recall(root, conn, include_private=True)
                            fts_mode = str(stats["mode"])
                            conn.commit()
                        else:
                            fts_mode = meta_rows.get("fts_mode") or "fts5"
                    matches, visible_total = _query_session_tables(
                        conn,
                        query=query,
                        limit=eff_limit,
                        eff_viewer=eff_viewer,
                        allow_private_fts=allow_private_fts,
                        fts_mode=fts_mode,
                        epic_filter=epic_filter,
                    )
                finally:
                    conn.close()
                    for sc in (
                        recall_index_path(root),
                        recall_local_dir(root) / "recall_index.sqlite-wal",
                        recall_local_dir(root) / "recall_index.sqlite-shm",
                        recall_local_dir(root) / "recall_index.sqlite-journal",
                    ):
                        _chmod_0600_safe(sc)
        except RecallSecurityError:
            raise
        except (PermissionError, OSError, sqlite3.OperationalError):
            fts_mode, matches, visible_total = _run_ephemeral_memory()

    return {
        "ok": True,
        "query": str(query or ""),
        "matches": matches,
        "total_matches": len(matches),
        "indexed_sessions": visible_total,
        "mode": fts_mode,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
        "exclude_private": eff_excl,
        "readonly": bool(readonly),
    }


def format_session_finder_text(result: dict[str, Any]) -> str:
    """Format ``find_sessions()`` results into compact, human-scannable CLI output."""
    matches = result.get("matches") or []
    query = str(result.get("query") or "").strip()
    head = (
        f"cns find-session: {len(matches)} match(es) "
        f"of {result.get('indexed_sessions', 0)} indexed session(s) · "
        f"{result.get('elapsed_ms', 0)} ms · mode: {result.get('mode', 'fts5')}"
        + (f" · query: {query!r}" if query else "")
    )
    if not matches:
        return head + "\n  No matching sessions or workstreams found."
    lines = [head]
    for m in matches:
        meta_bits = [x for x in (m.get("epic_id"), m.get("agent"), m.get("tool"), m.get("updated_at")) if x]
        meta = " · ".join(meta_bits)
        lines.append(f"- [{m.get('session_id')}] {m.get('title')}" + (f" ({meta})" if meta else ""))
        snip = str(m.get("matched_snippet") or "").strip()
        if snip:
            lines.append(f"    {snip}")
        paths = m.get("touched_paths") or []
        if paths:
            shown = ", ".join(str(p) for p in paths[:4])
            extra = f" (+{len(paths) - 4} more)" if len(paths) > 4 else ""
            lines.append(f"    paths: {shown}{extra}")
    return "\n".join(lines)


def register_find_session_subparser(subparsers: Any) -> Any:
    """Register the ``cns find-session`` CLI subparser for wiring in ``epic.py``."""
    p = subparsers.add_parser(
        "find-session",
        help="find which chat or workstream touched a topic, decision, epic, or file path (local FTS5)",
    )
    p.add_argument("query", nargs="?", default="", help="search topic, path, epic ID, or decision keyword")
    p.add_argument("--limit", type=int, default=10, help="maximum sessions to return (default: 10)")
    p.add_argument("--scopes", default=None, help="comma-separated ScopeId filter (intersects with clearance)")
    p.add_argument("--epic", dest="epic_filter", default=None, help="filter matches to a specific epic ID")
    p.add_argument("--exclude-private", dest="exclude_private", action="store_true", help="exclude private sessions and local_private records")
    p.add_argument("--readonly", action="store_true", help="do not write or rebuild the on-disk SQLite index")
    p.add_argument("--rebuild", action="store_true", help="force rebuild of the local session index before searching")
    p.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    return p


def cmd_find_session(args: Any, *, epic_mod_override: Any | None = None) -> int:
    """Execute ``cns find-session`` CLI command."""
    em = epic_mod_override if epic_mod_override is not None else epic_mod
    raw_limit = getattr(args, "limit", 10)
    try:
        lim_val = int(10 if raw_limit is None else raw_limit)
    except (TypeError, ValueError):
        print("ERR: --limit must be a positive integer", file=sys.stderr)
        return 1
    if lim_val <= 0:
        print("ERR: --limit must be >= 1", file=sys.stderr)
        return 1

    raw_repo = getattr(args, "repo", None)
    if raw_repo is not None:
        repo_root = Path(raw_repo).expanduser().resolve()
    elif em is not None and hasattr(em, "_resolve_cli_repo_root"):
        repo_root = em._resolve_cli_repo_root(None)
    else:
        repo_root = Path.cwd().resolve()

    res = find_sessions(
        repo_root,
        str(getattr(args, "query", "") or ""),
        limit=lim_val,
        exclude_private=bool(getattr(args, "exclude_private", False)),
        rebuild=bool(getattr(args, "rebuild", False)),
        readonly=bool(getattr(args, "readonly", False)),
        epic_filter=getattr(args, "epic_filter", None),
        scopes=getattr(args, "scopes", None),
    )
    if bool(getattr(args, "as_json", False)):
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(format_session_finder_text(res))
    return 0


_VALID_DRIFT_PARTITIONS: frozenset[str] = frozenset({"fts_public", "fts_private"})


def _load_single_partition_docs_for_drift(
    repo_root: Path,
    partition: str,
    *,
    limit: int = 32,
    viewer: cns_storage.ViewerContext | None = None,
) -> list[dict[str, Any]]:
    """Read documents strictly from ONE FTS partition table joined with ``docs`` scopes."""
    if partition not in _VALID_DRIFT_PARTITIONS:
        raise RecallSecurityError(f"Invalid drift audit partition {partition!r}")
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    if partition == "fts_private" and (
        eff_viewer.is_static_export or not eff_viewer.can_see("repo_private")
    ):
        raise RecallSecurityError(
            "ViewerContext does not authorize auditing the 'fts_private' partition"
        )
    db_path = recall_index_path(repo_root)
    if not db_path.is_file() or db_path.is_symlink():
        return []
    try:
        with open_nofollow_read(db_path):
            pass
    except OSError:
        return []
    uri = f"file:{urllib.parse.quote(str(db_path))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    try:
        conn.row_factory = sqlite3.Row
        if hasattr(conn, "enable_load_extension"):
            conn.enable_load_extension(False)
        table_name = "fts_public" if partition == "fts_public" else "fts_private"
        where_clause = (
            "d.is_private = 0 AND LOWER(d.scope_id) = 'public'"
            if partition == "fts_public"
            else "LOWER(d.scope_id) = 'repo_private'"
        )
        rows = conn.execute(
            f"SELECT p.doc_id, p.title, substr(p.body, 1, 600) AS body_excerpt, "
            f"d.scope_id AS scope_id, d.is_private AS is_private "
            f"FROM {table_name} p INNER JOIN docs d ON d.doc_id = p.doc_id "
            f"WHERE {where_clause} LIMIT ?",
            (int(max(1, min(limit, 200))),),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            doc_scope = str(r["scope_id"] or "").strip().lower()
            doc_is_priv = bool(int(r["is_private"] or 0))
            if not eff_viewer.can_see(doc_scope):
                continue
            if partition == "fts_public" and (
                doc_is_priv or doc_scope != cns_storage.SCOPE_PUBLIC
            ):
                continue
            if partition == "fts_private" and (
                doc_scope != "repo_private"
                or doc_scope in ("local_private", "encrypted", "opaque")
            ):
                continue
            out.append(
                {
                    "doc_id": str(r["doc_id"]),
                    "title": str(r["title"] or ""),
                    "body": str(r["body_excerpt"] or ""),
                    "scope_id": doc_scope,
                    "is_private": partition == "fts_private",
                }
            )
        return out
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def audit_drift_with_decisions(
    repo_root: Path | str,
    *,
    partition: str = "fts_public",
    engine: Any | None = None,
    policy_ctx: Mapping[str, Any] | None = None,
    shadow_mode: bool = True,
    max_egress_rank: str = "any",
    max_pairs: int = 50,
    noul_threshold: float = 0.70,
    min_confidence: float = 0.65,
    kill_switch_clear: bool = True,
    budget_ok: bool = True,
    viewer: cns_storage.ViewerContext | None = None,
    timeout_s: float | None = None,
    documents: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Single-partition advisory drift/contradiction audit (never writes graph edges).

    Strictly enforces:
      - ``partition`` must be exactly ``"fts_public"`` OR ``"fts_private"`` (never mixed).
      - ``fts_private`` requires a non-public ``ViewerContext`` and ZDR attestation
        plus owner remote-private authorization before any remote call.
      - Emits advisory candidate flags only (``edges_written = 0``,
        ``mutation_authority = "none"``).
    """
    norm_part = str(partition or "").strip().lower()
    if norm_part not in _VALID_DRIFT_PARTITIONS:
        raise RecallSecurityError(
            f"Drift audit partition must be 'fts_public' or 'fts_private' (never mixed); got {partition!r}"
        )

    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    if norm_part == "fts_private":
        if eff_viewer.is_static_export or eff_viewer.visible.issubset({cns_storage.SCOPE_PUBLIC}):
            raise RecallSecurityError(
                "ViewerContext does not authorize auditing the 'fts_private' partition"
            )

    scope_id = cns_storage.SCOPE_PUBLIC if norm_part == "fts_public" else "repo_private"
    root = Path(repo_root).expanduser().resolve()

    if documents is not None:
        try:
            import cns_action_policy as _cns_ap
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_action_policy as _cns_ap  # type: ignore[no-redef]
        docs: list[dict[str, Any]] = []
        for idx, doc in enumerate(documents):
            if not isinstance(doc, Mapping):
                raise RecallSecurityError(f"documents[{idx}] must be a mapping")
            is_priv = bool(doc.get("is_private", False))
            vis_raw = str(doc.get("visibility") or "").strip().lower()
            raw_scope = str(doc.get("scope_id") or "").strip().lower()
            if vis_raw in ("encrypted", "opaque"):
                vis_scope = vis_raw
            elif vis_raw == "local_private":
                vis_scope = "local_private"
            elif vis_raw in ("private", "repo_private"):
                vis_scope = "repo_private"
            elif vis_raw == cns_storage.SCOPE_PUBLIC:
                vis_scope = cns_storage.SCOPE_PUBLIC
            elif vis_raw:
                vis_scope = "local_private"
            else:
                vis_scope = ""
            if raw_scope in ("encrypted", "opaque") or vis_scope in ("encrypted", "opaque"):
                doc_scope = raw_scope if raw_scope in ("encrypted", "opaque") else vis_scope
            elif raw_scope and vis_scope:
                doc_scope = _cns_ap.stricter_scope_id(raw_scope, vis_scope)
            elif raw_scope:
                doc_scope = raw_scope
            elif vis_scope:
                doc_scope = vis_scope
            else:
                doc_scope = "repo_private" if is_priv else cns_storage.SCOPE_PUBLIC
            if norm_part == "fts_public" and (is_priv or doc_scope != cns_storage.SCOPE_PUBLIC):
                raise RecallSecurityError(
                    f"Cross-partition document refused in 'fts_public' audit at index {idx}: scope_id={doc_scope!r}"
                )
            if norm_part == "fts_private":
                if not is_priv and doc_scope == cns_storage.SCOPE_PUBLIC:
                    raise RecallSecurityError(
                        f"Cross-partition document refused in 'fts_private' audit at index {idx}: scope_id={doc_scope!r}"
                    )
                if doc_scope in ("local_private", "encrypted", "opaque"):
                    raise RecallSecurityError(
                        f"Disallowed scope refused in 'fts_private' audit at index {idx}: scope_id={doc_scope!r}"
                    )
                if doc_scope != "repo_private" or not eff_viewer.can_see(doc_scope):
                    raise RecallSecurityError(
                        f"ViewerContext/partition refused document in 'fts_private' audit at index {idx}: scope_id={doc_scope!r}"
                    )
            docs.append(dict(doc))
    else:
        docs = _load_single_partition_docs_for_drift(
            root,
            norm_part,
            limit=max(2, min(max_pairs + 1, 64)),
            viewer=eff_viewer,
        )

    # Build bounded deterministic pairs strictly within this single partition.
    eff_max_pairs = max(1, min(int(max_pairs), cns_decisions.DECISION_MAX_QUESTIONS // 3))
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for i in range(len(docs)):
        for j in range(i + 1, len(docs)):
            pairs.append((docs[i], docs[j]))
            if len(pairs) >= eff_max_pairs:
                break
        if len(pairs) >= eff_max_pairs:
            break

    if not pairs:
        return {
            "ok": True,
            "partition": norm_part,
            "scope_id": scope_id,
            "shadow_mode": bool(shadow_mode),
            "advisory_only": True,
            "edges_written": 0,
            "trust_tier": cns_decisions.DECISION_TRUST_TIER,
            "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
            "gate_verdict": "shadow_log_only" if shadow_mode else "allow_advisory_pass",
            "pairs_evaluated": 0,
            "contradiction_candidates": [],
            "supersedes_candidates": [],
            "drift_candidates": [],
            "cost_usd": 0.0,
            "output_tokens": 0,
            "skipped_reason": "insufficient_documents_in_partition",
        }

    eff_engine = engine if engine is not None else cns_decisions.DeterministicFallbackEngine()
    is_loopback = cns_decisions.is_loopback_engine(eff_engine)
    ctx = dict(policy_ctx) if isinstance(policy_ctx, Mapping) else {}
    egress_ok, eff_rank, egress_reason = cns_decisions.check_privacy_egress(
        scope_id,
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
            "partition": norm_part,
            "scope_id": scope_id,
            "shadow_mode": bool(shadow_mode),
            "advisory_only": True,
            "edges_written": 0,
            "trust_tier": cns_decisions.DECISION_TRUST_TIER,
            "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
            "egress_rank": eff_rank,
            "gate_verdict": gate_v,
            "pairs_evaluated": 0,
            "contradiction_candidates": [],
            "supersedes_candidates": [],
            "drift_candidates": [],
            "cost_usd": 0.0,
            "output_tokens": 0,
            "skipped_reason": reason,
        }

    lines: list[str] = [f"PARTITION={norm_part}"]
    questions: list[cns_decisions.NoulQuestion] = []
    for idx, (doc_a, doc_b) in enumerate(pairs):
        a_id = str(doc_a.get("doc_id") or f"a_{idx}")
        b_id = str(doc_b.get("doc_id") or f"b_{idx}")
        a_title = str(doc_a.get("title") or "").strip()
        b_title = str(doc_b.get("title") or "").strip()
        a_body = str(doc_a.get("body") or "").strip()[:400]
        b_body = str(doc_b.get("body") or "").strip()[:400]
        lines.append(f"[P{idx}] A={a_id} ({a_title}): {a_body} || B={b_id} ({b_title}): {b_body}")
        questions.append(
            cns_decisions.NoulQuestion(
                id=f"contradicts_{idx}",
                instructions=f"For pair [P{idx}], does document A contradict document B?",
            )
        )
        questions.append(
            cns_decisions.NoulQuestion(
                id=f"supersedes_{idx}",
                instructions=f"For pair [P{idx}], does one document clearly supersede the other?",
            )
        )
        questions.append(
            cns_decisions.NoulQuestion(
                id=f"drifted_from_decision_{idx}",
                instructions=f"For pair [P{idx}], has either document drifted from an adopted decision?",
            )
        )

    eff_timeout = (
        float(timeout_s)
        if timeout_s is not None
        else cns_decisions.DECISION_BATCH_TIMEOUT_S
    )
    res = cns_decisions.dispatch_decision_safely(
        eff_engine,
        "\n".join(lines),
        questions,
        scope_id=scope_id,
        policy_ctx=ctx,
        max_egress_rank=eff_rank,
        contains_free_text_external=False,
        timeout_s=eff_timeout,
        kind="recall_drift_audit",
    )

    contradiction_cands: list[dict[str, Any]] = []
    supersedes_cands: list[dict[str, Any]] = []
    drift_cands: list[dict[str, Any]] = []
    all_conf_ok = bool(res.ok and res.answers)

    for idx, (doc_a, doc_b) in enumerate(pairs):
        a_id = str(doc_a.get("doc_id") or f"a_{idx}")
        b_id = str(doc_b.get("doc_id") or f"b_{idx}")
        for qprefix, bucket in (
            ("contradicts", contradiction_cands),
            ("supersedes", supersedes_cands),
            ("drifted_from_decision", drift_cands),
        ):
            ans = res.answers.get(f"{qprefix}_{idx}")
            if not isinstance(ans, cns_decisions.NoulAnswer):
                all_conf_ok = False
                continue
            if ans.confidence < float(min_confidence):
                all_conf_ok = False
                continue
            if res.calibrated and ans.noul >= float(noul_threshold):
                bucket.append(
                    {
                        "src_id": a_id,
                        "dst_id": b_id,
                        "partition": norm_part,
                        "relation_candidate": qprefix,
                        "noul": round(ans.noul, 6),
                        "confidence": round(ans.confidence, 6),
                        "advisory_only": True,
                        "edge_written": False,
                    }
                )

    any_flag = bool(contradiction_cands or supersedes_cands or drift_cands)
    band = "abstain" if not res.ok else ("hold" if any_flag else "pass")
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

    if shadow_mode:
        cns_decisions.write_shadow_record(
            root,
            res,
            seam=f"recall_audit_drift:{norm_part}",
            gate_verdict=gate_v,
        )

    return {
        "ok": (not gate_v.startswith("deny_")) if shadow_mode else bool(res.ok),
        "partition": norm_part,
        "scope_id": scope_id,
        "shadow_mode": bool(shadow_mode),
        "advisory_only": True,
        "edges_written": 0,
        "trust_tier": cns_decisions.DECISION_TRUST_TIER,
        "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
        "egress_rank": eff_rank,
        "gate_verdict": gate_v,
        "provider": res.provider,
        "model": res.model,
        "calibrated": bool(res.calibrated),
        "status": res.status,
        "pairs_evaluated": len(pairs),
        "contradiction_candidates": contradiction_cands,
        "supersedes_candidates": supersedes_cands,
        "drift_candidates": drift_cands,
        "cost_usd": float(res.cost_usd),
        "input_tokens": int(res.input_tokens),
        "output_tokens": 0,
        "input_sha256": res.input_sha256,
        "questions_sha256": res.questions_sha256,
    }


def register_audit_drift_subparser(subparsers: Any) -> Any:
    """Register the ``cns recall audit-drift`` advisory CLI subparser."""
    p = subparsers.add_parser(
        "audit-drift",
        help="run single-partition advisory contradiction/supersedes/drift audit (shadow-first)",
    )
    p.add_argument(
        "--partition",
        choices=("fts_public", "fts_private"),
        default="fts_public",
        help="single FTS visibility partition to audit (default: fts_public)",
    )
    p.add_argument("--max-pairs", type=int, default=50, help="maximum document pairs to evaluate")
    p.add_argument("--repo", type=Path, default=None, help="repository root")
    p.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    return p


def cmd_audit_drift(args: Any, *, epic_mod_override: Any | None = None) -> int:
    """Execute ``cns recall audit-drift`` advisory CLI command."""
    em = epic_mod_override if epic_mod_override is not None else epic_mod
    raw_repo = getattr(args, "repo", None)
    if raw_repo is not None:
        repo_root = Path(raw_repo).expanduser().resolve()
    elif em is not None and hasattr(em, "_resolve_cli_repo_root"):
        repo_root = em._resolve_cli_repo_root(None)
    else:
        repo_root = Path.cwd().resolve()
    res = audit_drift_with_decisions(
        repo_root,
        partition=str(getattr(args, "partition", "fts_public") or "fts_public"),
        max_pairs=int(getattr(args, "max_pairs", 50) or 50),
    )
    if bool(getattr(args, "as_json", False)):
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"Recall Drift Audit ({res['partition']}, shadow={res['shadow_mode']}): "
            f"pairs={res['pairs_evaluated']} contradictions={len(res['contradiction_candidates'])} "
            f"supersedes={len(res['supersedes_candidates'])} drift={len(res['drift_candidates'])} "
            f"edges_written=0"
        )
    return 0


__all__ = [
    "CARD_INDEX_SCHEMA_VERSION",
    "CARD_SEVERITY_VALUES",
    "CARD_STATUS_ALIASES",
    "CARD_STATUS_VALUES",
    "EPIC_CLOSED_STATUSES",
    "PROVENANCE_TIERS",
    "PROVENANCE_TIER_MULTIPLIERS",
    "PROVENANCE_TIER_SCHEMA_MARKER",
    "derive_provenance_tier",
    "format_card_search_text",
    "format_epic_index_text",
    "format_today_activity_text",
    "get_today_activity",
    "list_epics_index",
    "midnight_et_epoch",
    "normalize_card_status_filter",
    "parse_since_cutoff_epoch",
    "provenance_tier_multiplier",
    "refresh_card_index",
    "search_cards_index",
    "BRIEF_FOOTER_HEADER",
    "BRIEF_FOOTER_MAX_ANCHORS",
    "BRIEF_FOOTER_MAX_BRIDGES",
    "BRIEF_FOOTER_MAX_CHARS",
    "BRIEF_FOOTER_MAX_LINES",
    "CARD_RELATION_FIELDS",
    "CHUNK_TARGET_CHARS",
    "DEFAULT_ANCHOR_TOP_K",
    "DEFAULT_BRIDGE_MAX_FANOUT",
    "DEFAULT_BRIDGE_MAX_HOPS",
    "DEFAULT_BRIDGE_MAX_RESULTS",
    "DEFAULT_DECAY_FLOOR",
    "DEFAULT_GRAPH_WEIGHT",
    "DEFAULT_HALF_LIFE_DAYS",
    "DEFAULT_HEBBIAN_FOLLOWUP_TTL_SECONDS",
    "DEFAULT_HEBBIAN_GAIN",
    "DEFAULT_HEBBIAN_HALF_LIFE_DAYS",
    "DEFAULT_HEBBIAN_MAX_BOOST",
    "DEFAULT_PPR_ALPHA",
    "DEFAULT_PPR_MAX_ITERS",
    "DEFAULT_RRF_K",
    "HEBBIAN_BACKFILL_MARKER",
    "HEBBIAN_REINFORCEMENT_DECISIONS",
    "HEBBIAN_SIGNAL_DECISIONS",
    "HEBBIAN_SIGNAL_KINDS",
    "MAX_DIRECT_CITATION_EDGES_PER_RELEASE",
    "MAX_DOC_CHUNKS",
    "MAX_EMBED_RESPONSE_BYTES",
    "MAX_EMBED_TIMEOUT_SECONDS",
    "MAX_HEBBIAN_EXPOSURE_ROWS",
    "MAX_PATH_BUCKET_DEGREE",
    "RECALL_EMBEDDING_SSRF_DECISIONS",
    "RECALL_SCHEMA_VERSION",
    "RECALL_VISIBILITY_DECISIONS",
    "RELATION_WEIGHTS",
    "RecallError",
    "RecallSecurityError",
    "SCHEMA_VERSION",
    "VERIFIED_CITATION_RELATIONS",
    "backfill_verified_card_citations",
    "build_or_refresh_recall_index",
    "collect_card_hebbian_boosts",
    "compute_hebbian_edge_boost",
    "confirm_hebbian_followup",
    "reinforce_verified_card_citations",
    "evaluate_hebbian_reinforcement_gate",
    "evaluate_hebbian_signal_gate",
    "evaluate_recall_embedding_endpoint_gate",
    "evaluate_recall_visibility_gate",
    "export_recall_graph",
    "format_brief_recall_footer",
    "format_chunk_contextual_header",
    "format_recall_text",
    "parse_scopes_arg",
    "query_recall",
    "resolve_viewer_context",
    "recall_config_path",
    "recall_index_lock",
    "recall_index_path",
    "recall_local_dir",
    "recall_lock_path",
    "CONSOLIDATION_MODES",
    "DEFAULT_CONSOLIDATE_AFTER_DAYS",
    "DEFAULT_CONSOLIDATE_ENABLED",
    "DEFAULT_CONSOLIDATION_MAX_DIGEST_ITEMS",
    "DEFAULT_CONSOLIDATION_MODE",
    "DEFAULT_CONSOLIDATION_PRUNE_THRESHOLD",
    "OBSERVATIONAL_DIGEST_PREFIX",
    "consolidate_observational_memory",
    "format_consolidation_text",
    "is_consolidation_enabled",
    "load_consolidation_config",
    "aggregate_epic_index_sharded",
    "ingest_store_into_shards",
    "open_recall_shard_provider",
    "query_recall_sharded",
    "sync_hebbian_crdt",
    "sync_mounts_to_recall_shards",
    "sync_recall_shards_from_index",
    "SESSION_INDEX_SCHEMA_VERSION",
    "audit_drift_with_decisions",
    "cmd_audit_drift",
    "cmd_find_session",
    "find_sessions",
    "format_session_finder_text",
    "index_sessions_for_recall",
    "register_audit_drift_subparser",
    "register_find_session_subparser",
]
