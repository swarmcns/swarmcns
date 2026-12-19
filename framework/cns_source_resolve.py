"""Backend-Agnostic Provenance ``source_id`` Freshness Resolver.

Pure Python standard-library module resolving exported ``source_id`` stamps
(``<repo_id>@<rev>:<artifact_kind>[/<artifact_ref>]``) across ``git_plain``,
``companion_git``, ``sqlite_local``, and custom :class:`ArtifactStoreProvider` /
:class:`ChangeSetProvider` backends.

Guarantees:
  - Zero third-party imports, zero ``sqlite3``, zero ``importlib.metadata``,
    and zero raw filesystem IO at module or runtime level (all reads and
    listings flow strictly through :class:`ArtifactStoreProvider` and
    :class:`ChangeSetProvider`).
  - Oracle-resistant fail-closed verdicts: nonexistent artifacts and artifacts
    in scopes outside :class:`ViewerContext` return the **exact same**
    ``verdict="unknown"`` payload (zero existence, scope, revision, or content
    side-channel). ``verdict="locked"`` is emitted only when a non-default
    named mount itself is locked by an isolated ``mount:`` / ``tenant:`` /
    ``stream:`` scope outside caller clearance—never per-artifact.
  - Count-only staleness deltas (``changed_count``, ``changed_lines``) computed
    strictly over visible refs; zero raw diff content or hidden-scope counts
    ever leak.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Iterable, Mapping

if __package__:
    from .cns_storage import (
        ArtifactEntry,
        ArtifactMeta,
        ArtifactNotFoundError,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        InvalidObjRefError,
        Locked,
        ObjRef,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        StoreRegistry,
        ViewerContext,
        normalize_scope_id,
        validate_mount_id,
    )
    from .cns_storage_leases import ChangeSetProvider, ScopedRefPattern
else:  # pragma: no cover - direct framework/ import path
    from cns_storage import (  # type: ignore[no-redef]
        ArtifactEntry,
        ArtifactMeta,
        ArtifactNotFoundError,
        DEFAULT_BACKEND,
        DEFAULT_MOUNT,
        InvalidObjRefError,
        Locked,
        ObjRef,
        SCOPE_LOCAL_PRIVATE,
        SCOPE_PUBLIC,
        SCOPE_REPO_PRIVATE,
        ScopeId,
        StoreRegistry,
        ViewerContext,
        normalize_scope_id,
        validate_mount_id,
    )
    from cns_storage_leases import ChangeSetProvider, ScopedRefPattern  # type: ignore[no-redef]


MAX_SOURCE_ID_LEN: int = 256
MAX_ARTIFACT_REF_LEN: int = 128

_REPO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
_SOURCE_ID_REPO_SANITIZE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SOURCE_ID_MULTI_DASH_RE = re.compile(r"-{2,}")
_REV_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_REF_SEG_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_DEC_ID_RE = re.compile(r"^(?:D-\d{8}-\d{2,}|DEC-[A-Za-z0-9-]+)$", re.IGNORECASE)
_DEC_HEADING_RE = re.compile(
    r"^#{2,4}\s+(D-\d{8}-\d{2,}|DEC-[A-Za-z0-9-]+)\b(.*)$",
    re.IGNORECASE,
)
_DEC_TOKEN_FIND_RE = re.compile(r"\b(D-\d{8}-\d{2,}|DEC-[A-Za-z0-9-]+)\b", re.IGNORECASE)
_DEC_SUPERSEDES_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:\*{1,2})?supersedes(?:\*{1,2})?\s*[:=]\s*(?:\*{1,2})?\s*(.+?)\s*$",
    re.IGNORECASE,
)

_SUPERSEDED_STATUSES: frozenset[str] = frozenset(
    {"moved", "archived", "trashed", "superseded", "replaced", "rolled_back"}
)
_SUPERSEDED_BUCKETS: frozenset[str] = frozenset(
    {"archive", "archived", "trash", "trashed"}
)
_LOCAL_PRIVATE_PREFIXES: tuple[str, ...] = (
    ".cns-local/",
    ".eos-local/",  # legacy dual-read compatibility shim
    "internal/private/",
    ".private-provenance/",
)
_ISOLATED_SCOPE_PREFIXES: tuple[str, ...] = ("mount:", "tenant:", "stream:")
_AGGREGATE_KINDS: frozenset[str] = frozenset(
    {"digest", "strategy-digest", "recall", "check-pr", "replay", "site-export", "brief", "export"}
)


def _is_xml10_safe(text: str) -> bool:
    for ch in text:
        cp = ord(ch)
        if cp in (0x09, 0x0A, 0x0D):
            continue
        if 0x20 <= cp <= 0xD7FF:
            continue
        if 0xE000 <= cp <= 0xFFFD:
            continue
        if 0x10000 <= cp <= 0x10FFFF:
            continue
        return False
    return True


@dataclass(frozen=True)
class ParsedSourceId:
    """Strictly validated components of an exported ``source_id`` stamp."""

    raw: str
    repo_id: str
    revision: str
    artifact_kind: str
    artifact_ref: str | None = None

    @property
    def is_git_sha(self) -> bool:
        return bool(_HEX_SHA_RE.fullmatch(self.revision))

    @property
    def is_nogit(self) -> bool:
        return self.revision == "nogit"

    @property
    def artifact_path(self) -> str:
        if self.artifact_ref:
            return f"{self.artifact_kind}/{self.artifact_ref}"
        return self.artifact_kind


def parse_source_id(source_id: str) -> ParsedSourceId:
    """Strictly parse ``<repo_id>@<rev>:<artifact_kind>[/<artifact_ref>]``.

    Rejects empty strings, whitespace, control characters, non-XML-1.0 code
    points, traversal segments (``..`` / ``.``), backslashes, colons inside
    ``<rev>`` or ``<artifact>``, and malformed identifiers.
    """
    if not isinstance(source_id, str):
        raise ValueError(f"source_id must be a string, got {type(source_id).__name__}")
    raw = source_id
    if not raw or len(raw) > MAX_SOURCE_ID_LEN:
        raise ValueError(f"source_id length must be between 1 and {MAX_SOURCE_ID_LEN}")
    if not _is_xml10_safe(raw):
        raise ValueError("source_id contains characters invalid in XML 1.0")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError("source_id must not contain whitespace or control characters")
    if "\\" in raw or ".." in raw or "\x00" in raw:
        raise ValueError("source_id contains forbidden path or escape characters")
    if "?" in raw or "#" in raw or "%" in raw:
        raise ValueError("source_id must not contain query, fragment, or percent-escape characters")

    if raw.count("@") != 1:
        raise ValueError(f"Malformed source_id {raw!r}: expected exactly one '@' delimiter")
    repo_part, rest = raw.split("@", 1)
    if not _REPO_ID_RE.fullmatch(repo_part) or ".." in repo_part:
        raise ValueError(f"Invalid repo_id {repo_part!r} in source_id")

    if rest.count(":") != 1:
        raise ValueError(
            f"Malformed source_id {raw!r}: expected exactly one ':' delimiter separating revision and artifact"
        )
    rev_part, artifact_part = rest.split(":", 1)
    if not _REV_TOKEN_RE.fullmatch(rev_part) or ".." in rev_part:
        raise ValueError(f"Invalid revision token {rev_part!r} in source_id")
    if not artifact_part:
        raise ValueError(f"Malformed source_id {raw!r}: missing artifact kind after ':'")

    if "/" in artifact_part:
        kind_part, ref_part = artifact_part.split("/", 1)
    else:
        kind_part, ref_part = artifact_part, ""

    if not _KIND_RE.fullmatch(kind_part):
        raise ValueError(f"Invalid artifact_kind {kind_part!r} in source_id")

    clean_ref: str | None = None
    if "/" in artifact_part:
        if not ref_part or len(ref_part) > MAX_ARTIFACT_REF_LEN:
            raise ValueError(f"Invalid artifact_ref {ref_part!r} in source_id")
        if ref_part.startswith("/") or ref_part.endswith("/"):
            raise ValueError(f"Invalid artifact_ref {ref_part!r}: leading/trailing '/' forbidden")
        segments = ref_part.split("/")
        for seg in segments:
            if not seg or seg in (".", "..") or not _REF_SEG_RE.fullmatch(seg):
                raise ValueError(f"Invalid artifact_ref segment {seg!r} in source_id")
        clean_ref = ref_part

    return ParsedSourceId(
        raw=raw,
        repo_id=repo_part,
        revision=rev_part,
        artifact_kind=kind_part,
        artifact_ref=clean_ref,
    )


def _format_rev_short(rev: str | None) -> str | None:
    if not rev:
        return None
    clean = str(rev).strip()
    if _HEX_SHA_RE.fullmatch(clean):
        return clean[:7].lower()
    return clean


def _revisions_match(stamped_rev: str, head_rev: str) -> bool:
    s = str(stamped_rev or "").strip()
    h = str(head_rev or "").strip()
    if not s or not h:
        return False
    if _HEX_SHA_RE.fullmatch(s) and _HEX_SHA_RE.fullmatch(h):
        sl = s.lower()
        hl = h.lower()
        return sl == hl or hl.startswith(sl) or sl.startswith(hl)
    return s == h


def _parse_frontmatter_kv(text: str) -> dict[str, str]:
    """Parse bounded top-level scalar YAML front-matter pairs without PyYAML."""
    if not text:
        return {}
    sample = text.lstrip("\ufeff")
    lines = sample.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out: dict[str, str] = {}
    for line in lines[1:200]:
        stripped = line.strip()
        if stripped == "---":
            break
        if not stripped or stripped.startswith("#") or line[0].isspace():
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        clean_k = key.strip().lower()
        clean_v = val.strip()
        # Strip matching quotes without mangling inner characters.
        if len(clean_v) >= 2 and clean_v[0] == clean_v[-1] and clean_v[0] in ("'", '"'):
            clean_v = clean_v[1:-1].strip()
        if clean_k:
            out[clean_k] = clean_v
    return out


def _normalize_repo_id(raw: str) -> str:
    return (
        _SOURCE_ID_MULTI_DASH_RE.sub("-", _SOURCE_ID_REPO_SANITIZE_RE.sub("-", str(raw or "").strip()))
        .strip("-.")[:48]
        .strip("-")
        or "repo"
    )


def _load_configured_repo_id(root: Path, repo_cfg: Mapping[str, Any] | None = None) -> str | None:
    """Return the normalized explicitly configured ``repo_id`` for ``root``, or ``None``."""
    try:
        if __package__:
            from . import cns_config as _cfg_mod
        else:  # pragma: no cover - direct framework/ import path
            import cns_config as _cfg_mod  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return None
    try:
        cfg_file = _cfg_mod.resolve_repo_config_file(root)
    except Exception:  # noqa: BLE001
        cfg_file = None
    cfg: Mapping[str, Any] = {}
    if repo_cfg is not None:
        cfg = repo_cfg
    else:
        try:
            loaded = _cfg_mod.load_repo_config(repo_root=root)
            if isinstance(loaded, Mapping):
                cfg = loaded
        except Exception:  # noqa: BLE001
            return None
    raw_repo = str(cfg.get("repo_id") or "").strip()
    if not raw_repo:
        return None
    # Ignore the uncustomized template config shipped under framework/ in the SwarmCNS repo itself.
    if (
        cfg_file is not None
        and cfg_file.parent.name == "framework"
        and raw_repo == "example-project"
        and root.name != "example-project"
    ):
        return None
    return _normalize_repo_id(raw_repo)


def _frontmatter_scope_hint(text: str) -> ScopeId | None:
    fm = _parse_frontmatter_kv(text)
    if not fm:
        return None
    raw_scope = fm.get("scope_id", "").strip()
    if raw_scope and raw_scope.lower() not in ("null", "none", "~"):
        return normalize_scope_id(raw_scope)
    vis = fm.get("visibility", "").strip().lower()
    if vis in ("private", "local_private"):
        return SCOPE_LOCAL_PRIVATE
    for flag_key in ("is_private", "local_private", "private"):
        if fm.get(flag_key, "").strip().lower() == "true":
            return SCOPE_LOCAL_PRIVATE
    if vis == "repo_private":
        return SCOPE_REPO_PRIVATE
    if vis == "public":
        return SCOPE_PUBLIC
    return None


def _is_local_private_path(logical_key: str) -> bool:
    norm = str(logical_key or "").replace("\\", "/").lstrip("/")
    return any(norm.startswith(prefix) or norm == prefix.rstrip("/") for prefix in _LOCAL_PRIVATE_PREFIXES)


def _is_safe_target_ref(raw_ref: str) -> bool:
    if not raw_ref or len(raw_ref) > MAX_ARTIFACT_REF_LEN:
        return False
    if not _is_xml10_safe(raw_ref):
        return False
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_ref):
        return False
    if "\\" in raw_ref or ".." in raw_ref or "\x00" in raw_ref:
        return False
    if "?" in raw_ref or "#" in raw_ref or "%" in raw_ref or ":" in raw_ref or "@" in raw_ref:
        return False
    if raw_ref.startswith("/") or raw_ref.endswith("/"):
        return False
    for seg in raw_ref.split("/"):
        if not seg or seg in (".", "..") or not _REF_SEG_RE.fullmatch(seg):
            return False
    return True


def _sanitize_superseded_target(
    raw_target: str | None,
    viewer: ViewerContext,
    *,
    store: Any = None,
    backend_id: str = DEFAULT_BACKEND,
    mount_id: str = DEFAULT_MOUNT,
) -> str:
    if not raw_target:
        return "superseded"
    clean = str(raw_target).strip()
    if not clean or clean.lower() in ("null", "none", "~"):
        return "superseded"
    if _is_local_private_path(clean) and not viewer.can_see(SCOPE_LOCAL_PRIVATE):
        return "redacted"
    if not _is_safe_target_ref(clean):
        return "redacted"
    if store is None:
        return "redacted"
    # Resolve target strictly through the viewer-scoped store; emit ONLY if visible to viewer.
    # Pass _resolve_targets=False to prevent recursive loops on cyclic supersession chains.
    for cand_kind in ("card", "epic"):
        probe = ParsedSourceId(
            raw=f"probe@0:{cand_kind}/{clean}",
            repo_id="probe",
            revision="0",
            artifact_kind=cand_kind,
            artifact_ref=clean,
        )
        t_status, _t_refs, _t_sup = _locate_artifact(
            store,
            backend_id,
            mount_id,
            probe,
            viewer,
            _resolve_targets=False,
        )
        if t_status in ("found", "superseded"):
            return clean[:MAX_ARTIFACT_REF_LEN]
        if "/" in clean:
            break
    return "redacted"


def _check_card_superseded(
    text: str,
    bucket: str,
    viewer: ViewerContext,
    *,
    store: Any = None,
    backend_id: str = DEFAULT_BACKEND,
    mount_id: str = DEFAULT_MOUNT,
    resolve_targets: bool = True,
) -> tuple[bool, str | None]:
    fm = _parse_frontmatter_kv(text)
    status = fm.get("status", "").strip().lower()
    moved_to = fm.get("moved_to", "").strip()
    superseded_by = fm.get("superseded_by", "").strip()
    norm_bucket = str(bucket or "active").strip().lower()

    if superseded_by and superseded_by.lower() not in ("null", "none", "~"):
        if not resolve_targets:
            return True, "superseded"
        return True, _sanitize_superseded_target(
            superseded_by, viewer, store=store, backend_id=backend_id, mount_id=mount_id
        )
    if moved_to and moved_to.lower() not in ("null", "none", "~"):
        if not resolve_targets:
            return True, "superseded"
        return True, _sanitize_superseded_target(
            moved_to, viewer, store=store, backend_id=backend_id, mount_id=mount_id
        )
    if status in _SUPERSEDED_STATUSES:
        return True, status
    if norm_bucket in _SUPERSEDED_BUCKETS:
        return True, norm_bucket
    return False, None


def _check_decision_in_text(
    text: str,
    dec_id: str,
    viewer: ViewerContext,
    *,
    store: Any = None,
    backend_id: str = DEFAULT_BACKEND,
    mount_id: str = DEFAULT_MOUNT,
    resolve_targets: bool = True,
) -> tuple[bool, bool, str | None]:
    """Inspect ``DECISIONS.md`` text for ``dec_id``.

    Returns ``(found, is_superseded, superseded_by)``.
    """
    target_upper = dec_id.strip().upper()
    lines = text.splitlines()
    found_idx: int | None = None
    found_heading_rest = ""
    for idx, line in enumerate(lines):
        m = _DEC_HEADING_RE.match(line.strip())
        if m and m.group(1).upper() == target_upper:
            found_idx = idx
            found_heading_rest = m.group(2) or ""
            break
    if found_idx is None:
        return False, False, None

    section_lines = [found_heading_rest]
    section_end = len(lines)
    for offset, line in enumerate(lines[found_idx + 1 :], start=found_idx + 1):
        if re.match(r"^#{1,4}\s+", line):
            section_end = offset
            break
        section_lines.append(line)
    section_text = "\n".join(section_lines)
    low_section = section_text.lower()

    sup_match = re.search(r"superseded[_\s-]*by\s*[:=]\s*[`'\"]?([A-Za-z0-9._/-]+)", section_text, re.IGNORECASE)
    if sup_match:
        target = sup_match.group(1).strip()
        if target.lower() not in ("null", "none", "~"):
            if not resolve_targets:
                return True, True, "superseded"
            return True, True, _sanitize_superseded_target(
                target, viewer, store=store, backend_id=backend_id, mount_id=mount_id
            )
    if re.search(r"\bstatus\s*[:=]\s*[`'\"]?(superseded|rolled_back|replaced|archived)\b", low_section):
        m_st = re.search(
            r"\bstatus\s*[:=]\s*[`'\"]?(superseded|rolled_back|replaced|archived)\b",
            low_section,
        )
        return True, True, m_st.group(1) if m_st else "superseded"
    if re.search(r"\(\s*(superseded|rolled[_\s-]back)\b", found_heading_rest.lower()):
        return True, True, "superseded"

    # Append-only DECISIONS.md scan: check subsequent decision entries for `supersedes:` referencing dec_id.
    current_dec_id: str | None = None
    for line in lines[section_end:]:
        stripped = line.strip()
        h_match = _DEC_HEADING_RE.match(stripped)
        if h_match:
            current_dec_id = h_match.group(1).strip()
            continue
        if re.match(r"^#{1,4}\s+", stripped):
            current_dec_id = None
            continue
        if not current_dec_id or current_dec_id.upper() == target_upper:
            continue
        sup_line = _DEC_SUPERSEDES_LINE_RE.match(line)
        if not sup_line:
            continue
        rhs = sup_line.group(1).strip()
        for tok in _DEC_TOKEN_FIND_RE.findall(rhs):
            if tok.upper() == target_upper:
                if not resolve_targets:
                    return True, True, "superseded"
                return True, True, _sanitize_superseded_target(
                    current_dec_id,
                    viewer,
                    store=store,
                    backend_id=backend_id,
                    mount_id=mount_id,
                )
    return True, False, None


def _compute_line_delta_count(old_bytes: bytes | None, new_bytes: bytes | None) -> int:
    """Compute a strictly count-only line delta with zero raw diff text."""
    old_lines = old_bytes.decode("utf-8", errors="replace").splitlines() if old_bytes is not None else []
    new_lines = new_bytes.decode("utf-8", errors="replace").splitlines() if new_bytes is not None else []
    prefix_len = 0
    min_len = min(len(old_lines), len(new_lines))
    while prefix_len < min_len and old_lines[prefix_len] == new_lines[prefix_len]:
        prefix_len += 1
    suffix_len = 0
    while (
        suffix_len < (min_len - prefix_len)
        and old_lines[len(old_lines) - 1 - suffix_len] == new_lines[len(new_lines) - 1 - suffix_len]
    ):
        suffix_len += 1
    return (len(old_lines) - prefix_len - suffix_len) + (len(new_lines) - prefix_len - suffix_len)


def _unknown_result(parsed: ParsedSourceId, mount_id: str) -> dict[str, Any]:
    """Uniform oracle-resistant fail-closed response for nonexistent or uncleared artifacts."""
    return {
        "ok": True,
        "source_id": parsed.raw,
        "repo_id": parsed.repo_id,
        "revision": parsed.revision,
        "artifact_kind": parsed.artifact_kind,
        "artifact_ref": parsed.artifact_ref,
        "mount": mount_id,
        "verdict": "unknown",
        "fresh": False,
        "current_revision": None,
        "changed_count": None,
        "changed_lines": None,
        "superseded_by": None,
        "reason": "unavailable_or_unauthorized",
    }


def _locked_mount_result(parsed: ParsedSourceId, mount_id: str) -> dict[str, Any]:
    """Fail-closed response strictly when a dedicated non-default mount itself is locked."""
    return {
        "ok": True,
        "source_id": parsed.raw,
        "repo_id": parsed.repo_id,
        "revision": parsed.revision,
        "artifact_kind": parsed.artifact_kind,
        "artifact_ref": parsed.artifact_ref,
        "mount": mount_id,
        "verdict": "locked",
        "fresh": False,
        "current_revision": None,
        "changed_count": None,
        "changed_lines": None,
        "superseded_by": None,
        "reason": "mount_locked",
    }


def _effective_viewer(
    viewer: ViewerContext | None,
    scopes: Iterable[ScopeId] | None,
) -> ViewerContext:
    if viewer is None:
        base = ViewerContext.local_cli()
        if scopes is not None:
            req_list = [normalize_scope_id(s) for s in scopes if str(s or "").strip()]
            # Allow explicit solo-CLI operator isolated scopes (mount:/tenant:/stream:)
            # in the local CLI ceiling before intersecting.
            isolated_req = [s for s in req_list if s.startswith(_ISOLATED_SCOPE_PREFIXES)]
            if isolated_req:
                base = ViewerContext.create(
                    base.viewer_id,
                    visible=base.visible | frozenset(isolated_req),
                    is_static_export=base.is_static_export,
                    multi_user=base.multi_user,
                )
            return base.intersect_scopes(frozenset(req_list))
        return base
    eff = viewer
    if scopes is not None:
        eff = eff.restrict(scopes)
    return eff


def _auto_changeset_provider(
    repo_root: Path,
    mount_id: str,
    store: Any,
    registry: StoreRegistry | None,
    viewer: ViewerContext,
) -> ChangeSetProvider:
    caps = store.capabilities()
    backend_id = caps.backend_id
    cs_factory = getattr(store, "changeset_provider", None)
    if callable(cs_factory):
        return cs_factory()
    if backend_id == "companion_git":
        if __package__:
            from .cns_storage_companion_git import CompanionGitChangeSetProvider
        else:  # pragma: no cover - direct framework/ import path
            from cns_storage_companion_git import CompanionGitChangeSetProvider  # type: ignore[no-redef]
        mount_root = getattr(store, "mount_root", None)
        if mount_root is None and registry is not None:
            mount_root = registry.get_mount_root(mount_id)
        return CompanionGitChangeSetProvider(
            mount_root or repo_root,
            mount_id=mount_id,
            primary_repo_root=getattr(store, "primary_repo_root", None),
        )
    if backend_id == "git_plain":
        if __package__:
            from .cns_storage_leases import GitChangeSetProvider
        else:  # pragma: no cover - direct framework/ import path
            from cns_storage_leases import GitChangeSetProvider  # type: ignore[no-redef]
        mount_root = repo_root
        if registry is not None and registry.has_mount(mount_id):
            reg_root = registry.get_mount_root(mount_id)
            if reg_root is not None:
                mount_root = reg_root
        return GitChangeSetProvider(mount_root, backend_id=backend_id, mount_id=mount_id)
    if __package__:
        from .cns_storage_leases import StoreBackedChangeSetProvider
    else:  # pragma: no cover - direct framework/ import path
        from cns_storage_leases import StoreBackedChangeSetProvider  # type: ignore[no-redef]
    return StoreBackedChangeSetProvider(store, mount_id=mount_id, viewer=viewer)


def _safe_read_text(store: Any, ref: ObjRef, viewer: ViewerContext) -> tuple[str, ArtifactMeta | None] | None:
    """Return ``(text, meta)`` iff readable by ``viewer``, else ``None`` (never leaks Locked/Redacted)."""
    try:
        res = store.read(ref, viewer=viewer)
    except (ArtifactNotFoundError, FileNotFoundError, OSError):
        return None
    except Exception:  # noqa: BLE001
        return None
    if getattr(res, "read_state", None) != "readable":
        return None
    meta = getattr(res, "meta", None)
    scope_id = getattr(res, "scope_id", None) or (meta.scope_id if meta is not None else SCOPE_LOCAL_PRIVATE)
    if not viewer.can_see(scope_id):
        return None
    try:
        return res.as_text(), meta
    except Exception:  # noqa: BLE001
        return None


def _is_changed_ref_visible(
    store: Any,
    backend_id: str,
    mount_id: str,
    item: ObjRef | ScopedRefPattern,
    base_rev: str,
    changeset_provider: ChangeSetProvider,
    viewer: ViewerContext,
) -> bool:
    """Strictly verify whether a changed ref is visible to ``viewer`` (fail-closed)."""
    lkey = item.logical_key
    if _is_local_private_path(lkey) and not viewer.can_see(SCOPE_LOCAL_PRIVATE):
        return False
    try:
        obj_ref = item if isinstance(item, ObjRef) else ObjRef(
            backend=backend_id,
            mount=mount_id,
            logical_key=lkey,
        )
    except InvalidObjRefError:
        return viewer.can_see(SCOPE_LOCAL_PRIVATE)

    try:
        st = store.stat(obj_ref, viewer=viewer)
    except Exception:  # noqa: BLE001
        return False
    if isinstance(st, ArtifactMeta):
        return viewer.can_see(st.scope_id)
    if st is not None:
        # Locked or Redacted -> strictly hidden.
        return False

    # Artifact no longer exists at HEAD (moved/removed). Inspect base revision scope fail-closed.
    try:
        old_blob = changeset_provider.read_blob(base_rev, obj_ref)
    except Exception:  # noqa: BLE001
        return False
    if old_blob is None:
        return False
    try:
        old_text = old_blob.decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        return False
    hint = _frontmatter_scope_hint(old_text)
    if hint is not None:
        return viewer.can_see(hint)
    # Check owning epic's EPIC.md/STATE.md scope (both at HEAD and base_rev) so a
    # deleted file inside a local_private epic never falls back to repo_private.
    parts = lkey.split("/")
    epic_dir_prefix: str | None = None
    for idx, seg in enumerate(parts):
        if seg in ("_cns", "_eos") and idx > 0:
            epic_dir_prefix = "/".join(parts[:idx])
            break
    if epic_dir_prefix is None and len(parts) >= 2 and parts[0] in ("specs", "epics"):
        epic_dir_prefix = "/".join(parts[:2])
    if epic_dir_prefix is not None:
        for marker_name in ("EPIC.md", "STATE.md"):
            for sub in ("_cns", "_eos"):
                marker_key = f"{epic_dir_prefix}/{sub}/{marker_name}"
                try:
                    marker_ref = ObjRef(backend=backend_id, mount=mount_id, logical_key=marker_key)
                except InvalidObjRefError:
                    continue
                marker_scope: ScopeId | None = None
                try:
                    mst = store.stat(marker_ref, viewer=ViewerContext.local_cli())
                    if isinstance(mst, ArtifactMeta):
                        marker_scope = mst.scope_id
                except Exception:  # noqa: BLE001
                    marker_scope = None
                if marker_scope is None:
                    try:
                        mblob = changeset_provider.read_blob(base_rev, marker_ref)
                        if mblob is not None:
                            marker_scope = _frontmatter_scope_hint(mblob.decode("utf-8", errors="ignore"))
                    except Exception:  # noqa: BLE001
                        marker_scope = None
                if marker_scope is not None:
                    if not viewer.can_see(marker_scope):
                        return False
    # Without an explicit public scope marker, require repo_private clearance.
    return viewer.can_see(SCOPE_REPO_PRIVATE)


def _list_visible_entries(store: Any, viewer: ViewerContext, prefix: str) -> list[ArtifactEntry]:
    try:
        raw_entries = store.list_refs(prefix, viewer=viewer, recursive=True)
    except Exception:  # noqa: BLE001
        return []
    out: list[ArtifactEntry] = []
    for entry in raw_entries:
        if viewer.can_see(entry.scope_id):
            out.append(entry)
    return out


def _matches_card_filename(logical_key: str, card_id: str) -> bool:
    name = logical_key.rsplit("/", 1)[-1]
    return name.lower() == f"{card_id.lower()}.md" or name.lower() == card_id.lower()


def _bucket_from_key(logical_key: str, meta_bucket: str) -> str:
    norm_b = str(meta_bucket or "active").strip().lower()
    if norm_b in _SUPERSEDED_BUCKETS:
        return norm_b
    parts = [p.lower() for p in logical_key.replace("\\", "/").split("/")]
    if "trash" in parts:
        return "trash"
    if "archive" in parts:
        return "archive"
    return "active"


def _locate_artifact(
    store: Any,
    backend_id: str,
    mount_id: str,
    parsed: ParsedSourceId,
    viewer: ViewerContext,
    *,
    _resolve_targets: bool = True,
) -> tuple[str, list[ObjRef], str | None]:
    """Locate visible artifact target(s) matching ``parsed``.

    Returns ``(status, matched_refs, superseded_by)`` where ``status`` is one of:
      - ``"aggregate"`` — repo-level stamp with no specific ``artifact_ref``
      - ``"found"`` — visible active artifact(s) located
      - ``"superseded"`` — visible moved/archived/trashed/superseded artifact located
      - ``"missing"`` — nonexistent OR invisible (caller MUST emit identical ``unknown``)
    """
    ref_str = parsed.artifact_ref
    if not ref_str:
        if parsed.artifact_kind in _AGGREGATE_KINDS:
            return "aggregate", [], None
        return "missing", [], None

    # 1. Exact logical key lookup (works for full repo-relative paths on Git & sqlite_local).
    try:
        exact_ref = ObjRef(backend=backend_id, mount=mount_id, logical_key=ref_str)
    except InvalidObjRefError:
        exact_ref = None

    if exact_ref is not None:
        loaded = _safe_read_text(store, exact_ref, viewer)
        if loaded is not None:
            text, meta = loaded
            bucket = _bucket_from_key(exact_ref.logical_key, meta.bucket if meta else "active")
            is_sup, sup_by = _check_card_superseded(
                text,
                bucket,
                viewer,
                store=store,
                backend_id=backend_id,
                mount_id=mount_id,
                resolve_targets=_resolve_targets,
            )
            if is_sup:
                return "superseded", [exact_ref], sup_by
            return "found", [exact_ref], None
        # Check whether the exact path was moved to archive/ or trash/ sibling.
        parent, _, fname = ref_str.rpartition("/")
        for bucket_dir in ("archive", "trash"):
            sib_key = f"{parent}/{bucket_dir}/{fname}" if parent else f"{bucket_dir}/{fname}"
            try:
                sib_ref = ObjRef(backend=backend_id, mount=mount_id, logical_key=sib_key)
            except InvalidObjRefError:
                continue
            sib_loaded = _safe_read_text(store, sib_ref, viewer)
            if sib_loaded is not None:
                sib_text, sib_meta = sib_loaded
                sib_bucket = _bucket_from_key(sib_key, sib_meta.bucket if sib_meta else bucket_dir)
                _sup, sup_by = _check_card_superseded(
                    sib_text,
                    sib_bucket,
                    viewer,
                    store=store,
                    backend_id=backend_id,
                    mount_id=mount_id,
                    resolve_targets=_resolve_targets,
                )
                return "superseded", [sib_ref], sup_by or bucket_dir

    # 2. Structured lookup for EPIC/CARD, CARD, EPIC, and DEC-*/D-* references.
    parts = ref_str.split("/")
    epic_filter: str | None = None
    item_id: str
    if len(parts) == 2:
        epic_filter, item_id = parts[0], parts[1]
    elif len(parts) == 1:
        item_id = parts[0]
    else:
        return "missing", [], None

    # Decision lookup (DEC-* / D-YYYYMMDD-NN).
    if _DEC_ID_RE.fullmatch(item_id):
        dec_entries: list[ArtifactEntry] = []
        for root_prefix in ("specs", "epics", ""):
            for entry in _list_visible_entries(store, viewer, root_prefix):
                key = entry.ref.logical_key
                if not key.endswith("/DECISIONS.md") and key != "DECISIONS.md":
                    continue
                if epic_filter and f"/{epic_filter}" not in f"/{key}":
                    continue
                dec_entries.append(entry)
            if dec_entries:
                break
        seen_keys: set[str] = set()
        for entry in dec_entries:
            if entry.ref.logical_key in seen_keys:
                continue
            seen_keys.add(entry.ref.logical_key)
            loaded = _safe_read_text(store, entry.ref, viewer)
            if loaded is None:
                continue
            text, _meta = loaded
            found, is_sup, sup_by = _check_decision_in_text(
                text,
                item_id,
                viewer,
                store=store,
                backend_id=backend_id,
                mount_id=mount_id,
                resolve_targets=_resolve_targets,
            )
            if found:
                if is_sup:
                    return "superseded", [entry.ref], sup_by or "superseded"
                return "found", [entry.ref], None
        return "missing", [], None

    # Card / epic lookup across specs/, cards/, and epics/ (active + archive/trash).
    search_prefixes = ("specs", "cards", "epics")
    card_hits: list[ArtifactEntry] = []
    epic_hits: list[ArtifactEntry] = []
    def _matches_exact_segment(logical_key: str, target_seg: str) -> bool:
        tl = target_seg.lower()
        return any(seg.lower() == tl for seg in logical_key.split("/"))

    for prefix in search_prefixes:
        for entry in _list_visible_entries(store, viewer, prefix):
            key = entry.ref.logical_key
            if epic_filter and not _matches_exact_segment(key, epic_filter):
                continue
            if _matches_card_filename(key, item_id):
                card_hits.append(entry)
            elif (
                parsed.artifact_kind in ("epic", "brief", "digest")
                and len(parts) == 1
                and _matches_exact_segment(key, item_id)
                and (
                    key.endswith(("/EPIC.md", "/STATE.md"))
                    or (
                        parsed.artifact_kind == "epic"
                        and ("/_cns/work/" in key or "/_eos/work/" in key or "/cards/" in key)
                        and key.lower().endswith(".md")
                    )
                )
            ):
                epic_hits.append(entry)

    # Prefer active exact hits; fall back to archived/trashed superseded hits.
    if card_hits:
        active_hits: list[tuple[ObjRef, str, ArtifactMeta | None]] = []
        sup_hits: list[tuple[ObjRef, str | None]] = []
        for entry in card_hits:
            loaded = _safe_read_text(store, entry.ref, viewer)
            if loaded is None:
                continue
            text, meta = loaded
            bucket = _bucket_from_key(entry.ref.logical_key, meta.bucket if meta else entry.bucket)
            is_sup, sup_by = _check_card_superseded(
                text,
                bucket,
                viewer,
                store=store,
                backend_id=backend_id,
                mount_id=mount_id,
                resolve_targets=_resolve_targets,
            )
            if is_sup:
                sup_hits.append((entry.ref, sup_by))
            else:
                active_hits.append((entry.ref, text, meta))
        if active_hits:
            return "found", [active_hits[0][0]], None
        if sup_hits:
            return "superseded", [sup_hits[0][0]], sup_hits[0][1]

    if epic_hits:
        matched_refs = sorted({e.ref for e in epic_hits}, key=lambda r: r.logical_key)
        for ref in matched_refs:
            loaded = _safe_read_text(store, ref, viewer)
            if loaded is None:
                continue
            text, meta = loaded
            bucket = _bucket_from_key(ref.logical_key, meta.bucket if meta else "active")
            is_sup, sup_by = _check_card_superseded(
                text,
                bucket,
                viewer,
                store=store,
                backend_id=backend_id,
                mount_id=mount_id,
                resolve_targets=_resolve_targets,
            )
            if is_sup:
                return "superseded", matched_refs, sup_by
        return "found", matched_refs, None

    # Allow aggregate kinds carrying a non-path slug like replay/all.
    if parsed.artifact_kind == "replay" and ref_str == "all":
        return "aggregate", [], None

    return "missing", [], None


def resolve_source_id(
    repo_root: Path | str,
    source_id: str,
    *,
    viewer: ViewerContext | None = None,
    scopes: Iterable[ScopeId] | None = None,
    mount_id: str = DEFAULT_MOUNT,
    store: Any = None,
    changeset_provider: ChangeSetProvider | None = None,
    registry: StoreRegistry | None = None,
) -> dict[str, Any]:
    """Resolve an exported ``source_id`` stamp to a fail-closed freshness verdict.

    Verdicts:
      - ``current``: visible artifact/scope exists, is not superseded, and has
        zero mutations between the stamped revision and ``HEAD``.
      - ``stale``: visible artifact/scope mutated since the stamped revision
        (returns ``current_revision`` + count-only ``changed_count`` and
        ``changed_lines``; zero raw diff content).
      - ``superseded``: visible artifact/card/decision was moved, archived,
        trashed, or superseded.
      - ``locked``: dedicated non-default mount itself is outside caller
        clearance (never returned per-artifact, preventing existence oracles).
      - ``unknown``: artifact does not exist, is outside caller clearance, or
        the revision cannot be verified (identical response in all three cases).
    """
    parsed = parse_source_id(source_id)
    eff_mount = validate_mount_id(mount_id)
    resolved_root = Path(repo_root).expanduser().resolve()
    eff_viewer = _effective_viewer(viewer, scopes)

    eff_registry = registry
    eff_store = store
    loaded_repo_cfg: Mapping[str, Any] | None = None
    if eff_store is None:
        if eff_registry is None:
            repo_cfg: dict[str, Any] = {}
            try:
                if __package__:
                    from . import cns_config as _cfg_mod
                else:  # pragma: no cover - direct framework/ import path
                    import cns_config as _cfg_mod  # type: ignore[no-redef]
                loaded_cfg = _cfg_mod.load_repo_config(repo_root=resolved_root)
                if isinstance(loaded_cfg, Mapping):
                    repo_cfg = dict(loaded_cfg)
            except Exception:  # noqa: BLE001
                repo_cfg = {}
            loaded_repo_cfg = repo_cfg
            eff_registry = StoreRegistry.for_repo(resolved_root, config=repo_cfg)
        if not eff_registry.has_mount(eff_mount):
            return _unknown_result(parsed, eff_mount)
        mount_reg = eff_registry.get_mount(eff_mount)
        if (
            viewer is None
            and scopes is None
            and eff_mount != DEFAULT_MOUNT
            and mount_reg.default_scope.startswith(_ISOLATED_SCOPE_PREFIXES)
        ):
            eff_viewer = ViewerContext.create(
                eff_viewer.viewer_id,
                visible=eff_viewer.visible | frozenset({mount_reg.default_scope}),
                is_static_export=eff_viewer.is_static_export,
                multi_user=eff_viewer.multi_user,
            )
        if (
            eff_mount != DEFAULT_MOUNT
            and mount_reg.default_scope.startswith(_ISOLATED_SCOPE_PREFIXES)
            and not eff_viewer.can_see(mount_reg.default_scope)
        ):
            return _locked_mount_result(parsed, eff_mount)
        eff_store = mount_reg.provider

    # Validate parsed.repo_id against the target repo/mount's configured repo_id (fail-closed).
    repo_id_root: Path | None
    if eff_mount == DEFAULT_MOUNT:
        repo_id_root = resolved_root
    else:
        repo_id_root = None
        if eff_registry is not None and eff_registry.has_mount(eff_mount):
            repo_id_root = eff_registry.get_mount_root(eff_mount)
        if repo_id_root is None:
            cand_root = getattr(eff_store, "mount_root", None)
            if isinstance(cand_root, (str, Path)):
                repo_id_root = Path(cand_root)
    expected_repo_id: str | None = None
    if repo_id_root is not None:
        expected_repo_id = _load_configured_repo_id(
            repo_id_root,
            repo_cfg=loaded_repo_cfg if eff_mount == DEFAULT_MOUNT else None,
        )
    elif eff_store is not None:
        # Non-POSIX mount (e.g. sqlite_local): read repo config directly from store if present.
        store_caps = eff_store.capabilities()
        for cfg_key in ("cns/cns_repo_config.yaml", "cns_repo_config.yaml", "eos/cns_repo_config.yaml", "framework/cns_repo_config.yaml"):
            try:
                cfg_ref = ObjRef(backend=store_caps.backend_id, mount=eff_mount, logical_key=cfg_key)
                loaded_cfg_txt = _safe_read_text(eff_store, cfg_ref, ViewerContext.local_cli())
                if loaded_cfg_txt is None:
                    continue
                cfg_text, _ = loaded_cfg_txt
                import yaml  # type: ignore[import-untyped]
                parsed_cfg = yaml.safe_load(cfg_text)
                if isinstance(parsed_cfg, Mapping):
                    raw_rid = parsed_cfg.get("repo_id") or (
                        parsed_cfg.get("repo", {}).get("id")
                        if isinstance(parsed_cfg.get("repo"), Mapping)
                        else None
                    )
                    if isinstance(raw_rid, str) and raw_rid.strip():
                        expected_repo_id = raw_rid.strip()
                        break
            except Exception:  # noqa: BLE001
                continue
        if expected_repo_id is None:
            expected_repo_id = _load_configured_repo_id(resolved_root, repo_cfg=loaded_repo_cfg)
    if expected_repo_id is not None and parsed.repo_id != expected_repo_id:
        return _unknown_result(parsed, eff_mount)

    caps = eff_store.capabilities()
    backend_id = caps.backend_id

    if changeset_provider is None:
        eff_cs = _auto_changeset_provider(resolved_root, eff_mount, eff_store, eff_registry, eff_viewer)
    else:
        eff_cs = changeset_provider

    # Check artifact existence, visibility, and superseded status first.
    loc_status, target_refs, sup_by = _locate_artifact(
        eff_store,
        backend_id,
        eff_mount,
        parsed,
        eff_viewer,
    )
    if loc_status == "missing":
        return _unknown_result(parsed, eff_mount)

    # Resolve HEAD revision cleanly from the backend ChangeSetProvider and verify ancestry
    # BEFORE emitting superseded verdicts so forged/invalid revisions never leak metadata.
    head_rev: str | None = None
    try:
        if eff_cs.is_available():
            head_rev = eff_cs.resolve_base_revision("HEAD", "HEAD")
    except Exception:  # noqa: BLE001
        head_rev = None
    head_short = _format_rev_short(head_rev)

    if parsed.is_nogit or not head_rev:
        return _unknown_result(parsed, eff_mount)

    try:
        resolved_base = eff_cs.resolve_base_revision(parsed.revision, head_rev)
    except Exception:  # noqa: BLE001
        return _unknown_result(parsed, eff_mount)

    try:
        is_anc = bool(eff_cs.is_ancestor(parsed.revision, head_rev)) and bool(
            eff_cs.is_ancestor(resolved_base, head_rev)
        )
    except Exception:  # noqa: BLE001
        is_anc = False

    if not is_anc:
        return _unknown_result(parsed, eff_mount)

    if loc_status == "superseded":
        return {
            "ok": True,
            "source_id": parsed.raw,
            "repo_id": parsed.repo_id,
            "revision": parsed.revision,
            "artifact_kind": parsed.artifact_kind,
            "artifact_ref": parsed.artifact_ref,
            "mount": eff_mount,
            "verdict": "superseded",
            "fresh": False,
            "current_revision": head_short,
            "changed_count": None,
            "changed_lines": None,
            "superseded_by": sup_by,
            "reason": "artifact_superseded",
        }

    if _revisions_match(parsed.revision, head_rev):
        return {
            "ok": True,
            "source_id": parsed.raw,
            "repo_id": parsed.repo_id,
            "revision": parsed.revision,
            "artifact_kind": parsed.artifact_kind,
            "artifact_ref": parsed.artifact_ref,
            "mount": eff_mount,
            "verdict": "current",
            "fresh": True,
            "current_revision": head_short,
            "changed_count": 0,
            "changed_lines": 0,
            "superseded_by": None,
            "reason": "at_head_revision",
        }

    # Compute strictly visible changed refs between stamped revision and HEAD.
    try:
        raw_changed = eff_cs.changed_refs(resolved_base, head_rev)
    except Exception:  # noqa: BLE001
        return _unknown_result(parsed, eff_mount)

    if loc_status == "found":
        target_keys = {r.logical_key for r in target_refs}
        epic_dir_prefixes: tuple[str, ...] = ()
        if parsed.artifact_kind == "epic":
            ep_dirs: set[str] = set()
            for r in target_refs:
                rk_parts = r.logical_key.split("/")
                for idx, seg in enumerate(rk_parts):
                    if seg in ("_cns", "_eos") and idx > 0:
                        ep_dirs.add("/".join(rk_parts[:idx]) + "/")
                        break
            epic_dir_prefixes = tuple(sorted(ep_dirs))
        relevant_items = [
            item
            for item in raw_changed
            if item.logical_key in target_keys
            or (epic_dir_prefixes and item.logical_key.startswith(epic_dir_prefixes))
        ]
    else:
        relevant_items = list(raw_changed)

    visible_changed: list[ObjRef] = []
    for item in relevant_items:
        if not _is_changed_ref_visible(
            eff_store,
            backend_id,
            eff_mount,
            item,
            resolved_base,
            eff_cs,
            eff_viewer,
        ):
            continue
        try:
            obj_ref = item if isinstance(item, ObjRef) else ObjRef(
                backend=backend_id,
                mount=eff_mount,
                logical_key=item.logical_key,
            )
            visible_changed.append(obj_ref)
        except InvalidObjRefError:
            continue

    if not visible_changed:
        return {
            "ok": True,
            "source_id": parsed.raw,
            "repo_id": parsed.repo_id,
            "revision": parsed.revision,
            "artifact_kind": parsed.artifact_kind,
            "artifact_ref": parsed.artifact_ref,
            "mount": eff_mount,
            "verdict": "current",
            "fresh": True,
            "current_revision": head_short,
            "changed_count": 0,
            "changed_lines": 0,
            "superseded_by": None,
            "reason": "no_visible_mutations",
        }

    # Count-only line delta across visible changed refs ONLY (zero raw diff leaks).
    changed_lines = 0
    for ch_ref in visible_changed:
        try:
            old_blob = eff_cs.read_blob(resolved_base, ch_ref)
            new_blob = eff_cs.read_blob(head_rev, ch_ref)
            changed_lines += _compute_line_delta_count(old_blob, new_blob)
        except Exception:  # noqa: BLE001
            continue

    return {
        "ok": True,
        "source_id": parsed.raw,
        "repo_id": parsed.repo_id,
        "revision": parsed.revision,
        "artifact_kind": parsed.artifact_kind,
        "artifact_ref": parsed.artifact_ref,
        "mount": eff_mount,
        "verdict": "stale",
        "fresh": False,
        "current_revision": head_short,
        "changed_count": len(visible_changed),
        "changed_lines": changed_lines,
        "superseded_by": None,
        "reason": "artifact_modified",
    }


def format_resolve_text(result: Mapping[str, Any]) -> str:
    """Format a ``resolve_source_id()`` payload for concise CLI output."""
    sid = str(result.get("source_id") or "")
    verdict = str(result.get("verdict") or "unknown").upper()
    cur_rev = result.get("current_revision")
    if verdict == "CURRENT":
        return f"CURRENT  {sid} (head={cur_rev})"
    if verdict == "STALE":
        c_cnt = result.get("changed_count")
        l_cnt = result.get("changed_lines")
        return f"STALE    {sid} (head={cur_rev}, changed={c_cnt}, lines={l_cnt})"
    if verdict == "SUPERSEDED":
        sup = result.get("superseded_by") or "superseded"
        return f"SUPERSEDED  {sid} -> {sup} (head={cur_rev})"
    if verdict == "LOCKED":
        return f"LOCKED   {sid} (mount={result.get('mount')})"
    return f"UNKNOWN  {sid}"


__all__ = [
    "MAX_ARTIFACT_REF_LEN",
    "MAX_SOURCE_ID_LEN",
    "ParsedSourceId",
    "format_resolve_text",
    "parse_source_id",
    "resolve_source_id",
]
