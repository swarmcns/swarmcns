# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Reasoning-Stripped Blind Review Packets & Cross-Vendor Round-Trip Verification.

Pure Python standard-library module (zero new dependencies, zero ``sqlite3``
imports, zero raw file I/O calls outside the Storage SPI) implementing:

  1. :func:`build_blind_review_packet` (``cns review-packet <CARD> --epic <EPIC> --blind``):
     Produces a deterministic, reasoning-stripped review packet containing ONLY:
       - Card identifier, epic name, resolved ``scope_id``, ``owns_paths``, and ``spec_refs``
       - ``## Acceptance`` criteria text (known identity/model tokens scrubbed)
       - Exact unified ``git diff`` scoped strictly to ``owns_paths`` (no commit
         messages, authors, or rationales; optional ``outside_conflict`` annotations)
       - Read-only SHA-256 verification receipt summaries (stripping ``agent``,
         ``claim_epoch``, model handles, and worker narrative prose)
       - Sanitized Holdout test outputs (bounded and deterministic)
     Computes a canonical content-addressed ``packet_sha256`` with zero
     wall-clock timestamps inside the hashed payload.

  2. Mandatory Multi-Scope Substrate SPI invariants:
       - Enforces scope-matched :class:`cns_storage.ViewerContext` clearance
         (and locked-mount refusal) before reading diffs or receipts, failing
         closed without leaking card title, scope, paths, or content.
       - Keeps packets strictly in RAM (refusing ``output_path`` / ``--output``
         and never writing plaintext packets or temp files to disk) whenever
         the card's mount declares ``allow_plaintext_disk_index=False`` or
         storage configuration fails to load.

  3. :func:`verify_roundtrip` (``cns verify-roundtrip``):
     Deterministic blind cross-vendor formal<->natural equivalence checker
     emitting ``cns.epistemic.roundtrip.v1`` receipts validated through
     :func:`cns_frontier.validate_roundtrip_receipt`, rejecting same-vendor-family
     self-roundtrips, unknown vendor families, non-blind checks, and mismatches.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable, Iterable, Mapping, Sequence

if __package__:
    from . import cns_board
    from . import cns_config
    from . import cns_frontier
    from . import cns_storage
else:  # pragma: no cover - direct framework/ import path
    import cns_board  # type: ignore[no-redef]
    import cns_config  # type: ignore[no-redef]
    import cns_frontier  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]


BLIND_PACKET_SCHEMA: str = "cns.blind_review.packet.v1"
MAX_DIFF_BYTES: int = 256 * 1024
MAX_HOLDOUT_OUTPUT_BYTES: int = 64 * 1024
MAX_RECEIPT_FILE_BYTES: int = 1024 * 1024
MAX_ROUNDTRIP_TEXT_BYTES: int = 512 * 1024
DEFAULT_DETERMINISTIC_VERIFIER: str = "canonical-text-sha256"

STRIPPED_FIELD_CATEGORIES: tuple[str, ...] = (
    "agent_identity",
    "comments",
    "commit_messages",
    "history",
    "key_facts",
    "model_identity",
    "remaining",
    "worker_prose",
)

_IDENTITY_META_KEYS: tuple[str, ...] = (
    "agent",
    "completed_by",
    "skeptic_by",
    "reviewer_model",
    "writer_model",
    "writer_model_family",
    "writer_tool",
    "auditor_model",
    "auditor_model_family",
    "auditor_tool",
    "owner",
    "created_by",
    "session_id",
    "claimed_session_id",
    "session_tool",
    "chat_title",
    "skeptic_override_by",
)

_GENERIC_IDENTITY_EXCLUSIONS: frozenset[str] = frozenset({
    "all",
    "any",
    "api",
    "bot",
    "cli",
    "code",
    "core",
    "data",
    "dev",
    "docs",
    "done",
    "fail",
    "false",
    "git",
    "human",
    "local",
    "main",
    "mcp",
    "none",
    "null",
    "pass",
    "prod",
    "public",
    "root",
    "self",
    "src",
    "test",
    "tests",
    "todo",
    "true",
    "user",
    "work",
})

_MODEL_NAME_RE = re.compile(
    r"\b(?:"
    r"openrouter[:/][A-Za-z0-9._:/-]+"
    r"|claude-[A-Za-z0-9._-]+"
    r"|gemini-[A-Za-z0-9._-]+"
    r"|gpt-[0-9][A-Za-z0-9._-]*"
    r"|grok-[A-Za-z0-9._-]+"
    r"|o[134]-(?:mini|preview|pro|high|low)?[A-Za-z0-9._-]*"
    r"|anthropic_claude"
    r"|google_gemini"
    r"|xai_grok"
    r")\b",
    re.IGNORECASE,
)

_VALID_GIT_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/~^-]{0,199}$")
_HOLDOUT_SECTION_RE = re.compile(
    r"(?:^|\n)---\s*HOLDOUT(?:\s+OUTPUT)?\s*---\s*\n(.*?)(?=\n---\s*[A-Z]|\Z)",
    re.DOTALL | re.IGNORECASE,
)
_STDOUT_SPLIT_MARKER = "\n--- STDOUT ---\n"
_RECEIPT_AGENT_HEADER_RE = re.compile(r"^Agent:\s*(.+?)\s*$", re.MULTILINE)


class BlindReviewError(RuntimeError):
    """Base error for blind review packet and round-trip operations."""


class BlindReviewAccessDeniedError(BlindReviewError, cns_storage.ScopeViolationError):
    """Raised when a ViewerContext lacks clearance or a card's mount is locked."""


class BlindReviewDiskWriteRefusedError(BlindReviewError, PermissionError):
    """Raised when persisting a packet/receipt to disk is forbidden by RAM-only mount policy."""


class RoundtripVerificationError(BlindReviewError, ValueError):
    """Raised when a blind cross-vendor round-trip check fails validation."""


# ---------------------------------------------------------------------------
# Canonical JSON, hashing & sanitization helpers
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _sha256_hex(data: str | bytes) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _canonicalize_formal_text(text: str) -> str:
    """Normalize line endings and outer blank lines without altering tokens or indentation."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in normalized.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _normalize_scope_fail_closed(raw: Any) -> str:
    if isinstance(raw, str) and cns_storage.is_valid_scope_id(raw.strip()):
        return raw.strip()
    return cns_storage.SCOPE_LOCAL_PRIVATE


def _resolve_repo_root(repo_root: Path | str) -> Path:
    return cns_board.resolve_primary_repo_root(repo_root)


def _effective_viewer(
    viewer: cns_storage.ViewerContext | None,
) -> cns_storage.ViewerContext:
    return viewer if viewer is not None else cns_storage.ViewerContext.local_cli()


def is_blind_mode_configured(repo_cfg: Mapping[str, Any] | None) -> bool:
    """Return True iff repo config explicitly opts into ``review.blind_mode: true``."""
    if not isinstance(repo_cfg, Mapping):
        return False
    review_cfg = repo_cfg.get("review")
    if isinstance(review_cfg, Mapping) and review_cfg.get("blind_mode") is True:
        return True
    return False


def _collect_identity_tokens(
    card_meta: Mapping[str, Any] | None,
    extra_identities: Iterable[str] = (),
) -> list[str]:
    """Collect non-generic identity/model strings to scrub from blind packet prose."""
    raw_vals: list[str] = []
    if isinstance(card_meta, Mapping):
        for key in _IDENTITY_META_KEYS:
            val = card_meta.get(key)
            if isinstance(val, str) and val.strip():
                raw_vals.append(val.strip())
    for item in extra_identities:
        if isinstance(item, str) and item.strip():
            raw_vals.append(item.strip())

    tokens: set[str] = set()
    for val in raw_vals:
        if len(val) < 3:
            continue
        if val.lower() in _GENERIC_IDENTITY_EXCLUSIONS:
            continue
        tokens.add(val)
    # Longest first so compound names redact cleanly before substrings.
    return sorted(tokens, key=lambda s: (-len(s), s.lower()))


def _scrub_identities(text: str, identity_tokens: Sequence[str]) -> str:
    """Replace known agent handles, session IDs, and model identifiers with fixed markers."""
    if not text:
        return ""
    out = _MODEL_NAME_RE.sub("[REDACTED_MODEL]", text)
    for tok in identity_tokens:
        escaped = re.escape(tok)
        pat = re.compile(rf"(?<![A-Za-z0-9_-]){escaped}(?![A-Za-z0-9_-])", re.IGNORECASE)
        out = pat.sub("[REDACTED_IDENTITY]", out)
    return out


def _truncate_utf8_bytes(text: str, max_bytes: int) -> tuple[str, bool]:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text, False
    sliced = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return sliced, True


# ---------------------------------------------------------------------------
# Multi-Scope Substrate SPI clearance & RAM-only mount checks
# ---------------------------------------------------------------------------


def _get_registry_safe(
    repo_root: Path,
    registry: cns_storage.StoreRegistry | None = None,
) -> cns_storage.StoreRegistry | None:
    if registry is not None:
        return registry
    try:
        return cns_storage.StoreRegistry.for_repo(repo_root)
    except Exception:  # noqa: BLE001 - callers fail closed on None
        return None


def _resolve_card_scope(
    epic_obj: Any,
    card_meta: Mapping[str, Any] | None,
    *,
    repo_root: Path,
    epic_mod: Any | None = None,
) -> str:
    """Resolve canonical ScopeId for a card, failing closed to ``local_private``."""
    ep_is_priv = False
    try:
        ep_is_priv = bool(cns_config._is_private_epic_root(epic_obj.root, repo_root=repo_root))
    except Exception:  # noqa: BLE001
        ep_is_priv = True

    ep_scope = cns_storage.SCOPE_LOCAL_PRIVATE if ep_is_priv else cns_storage.SCOPE_PUBLIC
    if epic_mod is not None and hasattr(epic_mod, "_resolve_epic_scope_from_disk"):
        try:
            raw_ep_scope = epic_mod._resolve_epic_scope_from_disk(repo_root, epic_obj, is_priv=ep_is_priv)
            ep_scope = _normalize_scope_fail_closed(raw_ep_scope)
        except Exception:  # noqa: BLE001
            ep_scope = cns_storage.SCOPE_LOCAL_PRIVATE

    m = card_meta if isinstance(card_meta, Mapping) else {}
    if epic_mod is not None and hasattr(epic_mod, "_resolve_scope_from_front_matter"):
        try:
            raw_card_scope = epic_mod._resolve_scope_from_front_matter(
                m,
                fallback_scope=ep_scope,
                is_priv=ep_is_priv,
            )
            return _normalize_scope_fail_closed(raw_card_scope)
        except Exception:  # noqa: BLE001
            return cns_storage.SCOPE_LOCAL_PRIVATE

    raw_sc = str(m.get("scope_id") or "").strip()
    if raw_sc and raw_sc.lower() not in ("null", "none", "~"):
        return _normalize_scope_fail_closed(raw_sc)
    if bool(m.get("local_private")) or bool(m.get("private")) or bool(m.get("is_private")):
        return cns_storage.SCOPE_LOCAL_PRIVATE
    raw_vis = m.get("visibility")
    if isinstance(raw_vis, str) and raw_vis.strip():
        vis = raw_vis.strip().lower()
        if vis == "public":
            return ep_scope if ep_scope != cns_storage.SCOPE_PUBLIC else cns_storage.SCOPE_PUBLIC
        if vis == "repo_private":
            return cns_storage.SCOPE_LOCAL_PRIVATE if ep_is_priv else cns_storage.SCOPE_REPO_PRIVATE
        if vis.startswith(("mount:", "tenant:", "stream:")):
            return _normalize_scope_fail_closed(vis)
        return cns_storage.SCOPE_LOCAL_PRIVATE
    return ep_scope


def _resolve_card_mount(card_meta: Mapping[str, Any] | None) -> str | None:
    if not isinstance(card_meta, Mapping):
        return None
    for key in ("authoritative_mount", "claim_intent_mount"):
        raw = card_meta.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


def _mount_is_locked(mreg: Any) -> bool:
    try:
        prov = mreg.provider
        return bool(getattr(prov, "locked", False) or getattr(prov, "is_locked", False))
    except Exception:  # noqa: BLE001 - fail closed
        return True


def _check_viewer_clearance(
    repo_root: Path,
    *,
    card_scope: str,
    card_mount: str | None,
    viewer: cns_storage.ViewerContext,
    registry: cns_storage.StoreRegistry | None = None,
) -> None:
    """Enforce scope-matched ViewerContext clearance and locked-mount denial (non-leaking)."""
    if not cns_storage.is_valid_scope_id(card_scope):
        raise BlindReviewAccessDeniedError(
            "Access denied: viewer lacks clearance for the requested blind review packet."
        )
    if viewer.is_static_export and card_scope != cns_storage.SCOPE_PUBLIC:
        raise BlindReviewAccessDeniedError(
            "Access denied: static export viewer cannot inspect non-public blind review packets."
        )
    if not viewer.can_see(card_scope):
        raise BlindReviewAccessDeniedError(
            "Access denied: viewer lacks clearance for the requested blind review packet."
        )

    reg = _get_registry_safe(repo_root, registry)
    if reg is None:
        raise BlindReviewAccessDeniedError(
            "Access denied: storage registry unavailable for clearance verification."
        )

    if card_mount:
        try:
            mreg = reg.get_mount(card_mount)
        except Exception as exc:  # noqa: BLE001 - fail closed
            raise BlindReviewAccessDeniedError(
                "Access denied: card mount unavailable for clearance verification."
            ) from exc
        m_scope = _normalize_scope_fail_closed(getattr(mreg, "default_scope", None))
        if not viewer.can_see(m_scope) or _mount_is_locked(mreg):
            raise BlindReviewAccessDeniedError(
                "Access denied: card mount is locked or uncleared for this viewer."
            )

    for mid in reg.list_mounts():
        try:
            mreg = reg.get_mount(mid)
            m_scope = _normalize_scope_fail_closed(getattr(mreg, "default_scope", None))
            if (m_scope == card_scope or card_scope == f"mount:{mid}") and _mount_is_locked(mreg):
                raise BlindReviewAccessDeniedError(
                    "Access denied: storage mount for this card scope is locked."
                )
        except BlindReviewAccessDeniedError:
            raise
        except Exception as exc:  # noqa: BLE001 - fail closed
            raise BlindReviewAccessDeniedError(
                "Access denied: storage mount state could not be verified."
            ) from exc


def mount_disallows_plaintext_disk(
    repo_root: Path | str,
    *,
    card_scope: str | None = None,
    card_mount: str | None = None,
    registry: cns_storage.StoreRegistry | None = None,
) -> bool:
    """Return True iff the card's mount (or default mount) sets ``allow_plaintext_disk_index=False``.

    Fails closed (returns True) if the storage registry cannot be resolved or a
    relevant mount's capability/scope metadata cannot be inspected safely.
    """
    root = _resolve_repo_root(repo_root)
    reg = _get_registry_safe(root, registry)
    if reg is None:
        return True

    if card_mount:
        try:
            mreg = reg.get_mount(card_mount)
            caps = mreg.provider.capabilities()
            if not getattr(caps, "allow_plaintext_disk_index", True):
                return True
        except Exception:  # noqa: BLE001 - fail closed
            return True

    norm_scope = _normalize_scope_fail_closed(card_scope) if card_scope is not None else None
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
            if norm_scope is None:
                return True
            if mid == cns_storage.DEFAULT_MOUNT:
                return True
            if mid == card_mount or norm_scope == m_scope or norm_scope == f"mount:{mid}":
                return True
        except Exception:  # noqa: BLE001 - fail closed
            return True
    return False


# ---------------------------------------------------------------------------
# SPI-compliant read & write helpers (zero raw IO calls)
# ---------------------------------------------------------------------------


def _spi_read_file_text(
    repo_root: Path,
    file_path: Path | str,
    *,
    max_bytes: int = MAX_ROUNDTRIP_TEXT_BYTES,
    viewer: cns_storage.ViewerContext | None = None,
) -> str:
    """Read UTF-8 text via Storage SPI with symlink refusal and byte cap."""
    p = Path(file_path).expanduser()
    if p.is_symlink():
        raise BlindReviewError(f"Refusing symlinked input file: {p.name}")
    resolved_root = repo_root.resolve()
    resolved_p = p.resolve()
    eff_viewer = _effective_viewer(viewer)

    try:
        rel_key = resolved_p.relative_to(resolved_root).as_posix()
    except ValueError:
        rel_key = ""

    if rel_key:
        reg = cns_storage.StoreRegistry.for_repo(resolved_root)
        prov = reg.get_provider(cns_storage.DEFAULT_MOUNT)
        raw, _trunc = prov.read_local_path_bounded(p, viewer=eff_viewer, max_bytes=max_bytes)
        return raw.decode("utf-8", errors="replace")

    if __package__:
        from . import cns_storage_git
    else:  # pragma: no cover
        import cns_storage_git  # type: ignore[no-redef]
    if resolved_p.parent.is_symlink():
        raise BlindReviewError(f"Refusing symlinked input directory: {resolved_p.parent.name}")
    prov = cns_storage_git.GitPlainStore(resolved_p.parent)
    raw, _trunc = prov.read_local_path_bounded(resolved_p, viewer=eff_viewer, max_bytes=max_bytes)
    return raw.decode("utf-8", errors="replace")


def _spi_write_json_file(
    repo_root: Path,
    output_path: Path | str,
    payload: Mapping[str, Any],
    *,
    scope_id: str,
    mode: int = 0o600,
) -> Path:
    """Atomically write deterministic JSON output via Storage SPI (symlink-safe)."""
    out_path = Path(output_path).expanduser()
    if out_path.is_symlink():
        raise BlindReviewError(f"Refusing symlinked output path: {out_path}")
    resolved_out = out_path.resolve()
    resolved_root = repo_root.resolve()
    body = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"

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
            raise BlindReviewError(f"Refusing symlinked output directory: {resolved_out.parent}")
        resolved_out.parent.mkdir(parents=True, exist_ok=True)
        prov = cns_storage_git.GitPlainStore(resolved_out.parent)
        ref = cns_storage.ObjRef(
            backend=prov.capabilities().backend_id,
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key=resolved_out.name,
        )

    eff_scope = _normalize_scope_fail_closed(scope_id)
    prov.write_cas(
        ref,
        body,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=eff_scope,
        mode=mode,
    )
    return resolved_out


# ---------------------------------------------------------------------------
# Git diff collection (strictly scoped to owns_paths, zero commit messages)
# ---------------------------------------------------------------------------


def _validate_git_ref(ref: str, *, label: str) -> str:
    clean = str(ref or "").strip()
    if not clean or clean.startswith("-") or ".." in clean or not _VALID_GIT_REF_RE.fullmatch(clean):
        raise BlindReviewError(f"Invalid git {label} ref: {ref!r}")
    return clean


def _normalize_owned_paths(raw_paths: Sequence[str] | None) -> list[str]:
    out: set[str] = set()
    for raw in raw_paths or ():
        s = str(raw or "").strip().replace("\\", "/")
        while s.startswith("./"):
            s = s[2:]
        s = re.sub(r"/+", "/", s)
        if not s or s.startswith("/") or ".." in s.split("/"):
            continue
        out.add(s)
    return sorted(out)


def _collect_scoped_git_diff(
    repo_root: Path,
    owns_paths: Sequence[str],
    *,
    base_ref: str | None = None,
    head_ref: str | None = None,
    outside_conflict: Sequence[str] = (),
    identity_tokens: Sequence[str] = (),
    max_bytes: int = MAX_DIFF_BYTES,
) -> dict[str, Any]:
    """Collect unified ``git diff`` scoped strictly to ``owns_paths`` with zero commit prose."""
    clean_paths = _normalize_owned_paths(owns_paths)
    clean_conflicts = _normalize_owned_paths(outside_conflict)

    base_clean = _validate_git_ref(base_ref, label="base") if base_ref else None
    head_clean = _validate_git_ref(head_ref, label="head") if head_ref else None

    if not clean_paths:
        return {
            "base_ref": base_clean,
            "head_ref": head_clean,
            "paths": [],
            "available": True,
            "error": None,
            "diff": "",
            "truncated": False,
            "outside_conflict": clean_conflicts,
        }

    argv = ["git", "-C", str(repo_root), "diff", "--no-color", "--no-ext-diff", "--unified=3"]
    if base_clean and head_clean:
        argv.append(f"{base_clean}..{head_clean}")
    elif base_clean:
        argv.append(base_clean)
    elif head_clean:
        argv.append(head_clean)
    argv.append("--")
    argv.extend(clean_paths)

    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "base_ref": base_clean,
            "head_ref": head_clean,
            "paths": clean_paths,
            "available": False,
            "error": f"git_diff_failed:{type(exc).__name__}",
            "diff": "",
            "truncated": False,
            "outside_conflict": clean_conflicts,
        }

    if proc.returncode != 0:
        err_line = (proc.stderr or "").strip().splitlines()
        return {
            "base_ref": base_clean,
            "head_ref": head_clean,
            "paths": clean_paths,
            "available": False,
            "error": _scrub_identities(err_line[0][:200] if err_line else f"exit_{proc.returncode}", identity_tokens),
            "diff": "",
            "truncated": False,
            "outside_conflict": clean_conflicts,
        }

    diff_text, truncated = _truncate_utf8_bytes(proc.stdout or "", max_bytes)
    return {
        "base_ref": base_clean,
        "head_ref": head_clean,
        "paths": clean_paths,
        "available": True,
        "error": None,
        "diff": diff_text,
        "truncated": truncated,
        "outside_conflict": clean_conflicts,
    }


# ---------------------------------------------------------------------------
# Verification receipt & holdout extraction (strictly read-only on cns_proof)
# ---------------------------------------------------------------------------


def _resolve_evidence_path(repo_root: Path, epic_obj: Any, raw_ref: str) -> Path | None:
    ref = str(raw_ref or "").strip()
    if not ref or ref.startswith(("http://", "https://")):
        return None
    clean_ref = ref.split("#", 1)[0].strip()
    if not clean_ref or ".." in Path(clean_ref).parts:
        return None
    resolved_root = repo_root.resolve()
    # Check bound non-default POSIX mount first so receipts written on pod/companion mounts resolve.
    try:
        reg = cns_storage.StoreRegistry.for_repo(resolved_root)
        ep_name = str(getattr(epic_obj, "name", "") or Path(getattr(epic_obj, "root", "")).name)
        bound_mid = reg.mount_for_epic(ep_name) if ep_name else None
        if bound_mid and bound_mid != cns_storage.DEFAULT_MOUNT and reg.has_mount(bound_mid):
            mreg = reg.get_mount(bound_mid)
            m_root = getattr(mreg, "root_path", None)
            if m_root is not None:
                m_res = Path(m_root).expanduser().resolve()
                try:
                    ep_rel = Path(epic_obj.root).resolve().relative_to(resolved_root)
                except ValueError:
                    ep_rel = Path("specs") / ep_name
                m_ep = m_res / ep_rel
                for cand in (
                    m_ep / "_cns" / clean_ref,
                    m_ep / "_cns" / "evidence" / clean_ref,
                    m_ep / "_eos" / clean_ref,
                    m_ep / "_eos" / "evidence" / clean_ref,
                    m_ep / clean_ref,
                    m_ep / "evidence" / clean_ref,
                    m_res / clean_ref,
                ):
                    if cand.is_symlink():
                        return None
                    try:
                        cand.resolve().relative_to(m_res)
                    except ValueError:
                        continue
                    if cand.is_file():
                        return cand
    except Exception:  # noqa: BLE001
        pass
    candidates = [
        Path(epic_obj.eos) / clean_ref,
        Path(epic_obj.root) / clean_ref,
        Path(epic_obj.eos) / "evidence" / clean_ref,
        repo_root / clean_ref,
    ]
    for cand in candidates:
        if cand.is_symlink():
            return None
        try:
            cand.resolve().relative_to(resolved_root)
        except ValueError:
            continue
        if cand.is_file():
            return cand
    return None


def _extract_receipt_summaries_and_holdouts(
    repo_root: Path,
    epic_obj: Any,
    card: Any,
    *,
    viewer: cns_storage.ViewerContext,
    identity_tokens: list[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Inspect verification receipts read-only via ``cns_proof`` and strip identities/prose."""
    try:
        if __package__:
            from . import cns_proof
        else:  # pragma: no cover
            import cns_proof  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return [], []

    ev_refs = sorted(set(card.lst("evidence")))
    ev_hashes = card.evidence_hashes if hasattr(card, "evidence_hashes") else {}
    summaries: list[dict[str, Any]] = []
    holdouts: list[str] = []
    extra_agents: list[str] = []

    parsed_pairs: list[tuple[str, dict[str, Any], str | None]] = []
    for raw_ref in ev_refs:
        epath = _resolve_evidence_path(repo_root, epic_obj, raw_ref)
        if epath is None:
            continue
        recorded_hash = ev_hashes.get(raw_ref)
        parsed = cns_proof.parse_verify_receipt(
            epath,
            raw_ref,
            recorded_hash,
            expected_card_id=card.id,
            expected_epic_name=epic_obj.name,
            repo_root=repo_root,
        )
        if not isinstance(parsed, Mapping):
            continue
        raw_text = None
        try:
            raw_text = _spi_read_file_text(
                repo_root,
                epath,
                max_bytes=MAX_RECEIPT_FILE_BYTES,
                viewer=viewer,
            )
        except Exception:  # noqa: BLE001
            raw_text = None
        agent_hdr = parsed.get("agent")
        if isinstance(agent_hdr, str) and agent_hdr.strip():
            extra_agents.append(agent_hdr.strip())
        if raw_text:
            header_part = raw_text.split(_STDOUT_SPLIT_MARKER, 1)[0]
            for m in _RECEIPT_AGENT_HEADER_RE.finditer(header_part):
                if m.group(1).strip():
                    extra_agents.append(m.group(1).strip())
        parsed_pairs.append((raw_ref, dict(parsed), raw_text))

    all_tokens = _collect_identity_tokens(card.meta, extra_identities=[*identity_tokens, *extra_agents])
    identity_tokens[:] = all_tokens

    for raw_ref, parsed, raw_text in parsed_pairs:
        cmd_raw = str(parsed.get("command") or "")
        sum_raw = str(parsed.get("parsed_test_summary") or "")
        summaries.append({
            "ref": _scrub_identities(raw_ref, all_tokens),
            "receipt_schema": str(parsed.get("receipt_schema") or "v1"),
            "status": str(parsed.get("status") or "UNKNOWN"),
            "exit_code": parsed.get("exit_code"),
            "valid": bool(parsed.get("valid")),
            "hash_matches": bool(parsed.get("hash_matches")),
            "sha256": parsed.get("sha256"),
            "owned_files_sha256": parsed.get("owned_files_sha256"),
            "reads_files_sha256": parsed.get("reads_files_sha256"),
            "command": _scrub_identities(cmd_raw, all_tokens) if cmd_raw else None,
            "parsed_test_summary": _scrub_identities(sum_raw, all_tokens) if sum_raw else None,
            "duration_s": parsed.get("duration_s"),
            "git_head": parsed.get("git_head"),
            "holdout_gate": parsed.get("holdout_gate"),
        })
        if raw_text and _STDOUT_SPLIT_MARKER in raw_text:
            stdout_part = raw_text.split(_STDOUT_SPLIT_MARKER, 1)[1]
            for hm in _HOLDOUT_SECTION_RE.finditer(stdout_part):
                cleaned = _scrub_identities(hm.group(1).strip(), all_tokens)
                cleaned, _trunc = _truncate_utf8_bytes(cleaned, MAX_HOLDOUT_OUTPUT_BYTES)
                if cleaned:
                    holdouts.append(cleaned)

    return summaries, holdouts


# ---------------------------------------------------------------------------
# Public API: Blind Review Packet Builder
# ---------------------------------------------------------------------------


def build_blind_review_packet(
    epic_obj: Any,
    card_id: str,
    *,
    card: Any | None = None,
    repo_root: Path | str | None = None,
    base_ref: str | None = None,
    head_ref: str | None = None,
    holdout_outputs: Sequence[str] | None = None,
    outside_conflict: Sequence[str] = (),
    viewer: cns_storage.ViewerContext | None = None,
    registry: cns_storage.StoreRegistry | None = None,
    output_path: Path | str | None = None,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Build a deterministic reasoning-stripped blind review packet for ``card_id``.

    Enforces:
      1. Scope-matched :class:`ViewerContext` clearance and locked-mount checks.
      2. RAM-only policy: if the card's mount declares
         ``allow_plaintext_disk_index=False``, refuses ``output_path`` with
         :class:`BlindReviewDiskWriteRefusedError` and performs zero disk writes.
      3. Strict allowlist output stripping worker narrative, ``History``,
         ``Comments``, ``Key facts``, ``Remaining``, ``Scope``, commit prose,
         agent handles, and model names.
    """
    if epic_mod is None:
        if __package__:
            from . import epic as epic_mod  # type: ignore[no-redef]
        else:  # pragma: no cover
            import epic as epic_mod  # type: ignore[no-redef]

    target_epic = epic_mod.resolve_shared_epic_for_claim(epic_obj)
    eff_root = _resolve_repo_root(repo_root or target_epic.repo_root or target_epic.root)
    eff_viewer = _effective_viewer(viewer)

    if card is None:
        cpath = epic_mod._confined_card_path(target_epic, card_id, require_on_disk=True)
        if cpath is None:
            raise BlindReviewError(f"Card {card_id!r} not found in {target_epic.name}")
        card = epic_mod.parse_card(cpath, viewer=eff_viewer)
    if getattr(card, "error", None) or getattr(card, "read_state", "readable") != "readable":
        raise BlindReviewAccessDeniedError(
            "Access denied: card is locked, redacted, or unreadable for this viewer."
        )

    card_scope = _resolve_card_scope(target_epic, card.meta, repo_root=eff_root, epic_mod=epic_mod)
    card_mount = _resolve_card_mount(card.meta)

    # 1. Fail-closed ViewerContext clearance check before reading diffs or receipts.
    _check_viewer_clearance(
        eff_root,
        card_scope=card_scope,
        card_mount=card_mount,
        viewer=eff_viewer,
        registry=registry,
    )

    # 2. Mandatory RAM-only refusal when mount declares allow_plaintext_disk_index=False.
    ram_only = mount_disallows_plaintext_disk(
        eff_root,
        card_scope=card_scope,
        card_mount=card_mount,
        registry=registry,
    )
    if ram_only and output_path is not None:
        raise BlindReviewDiskWriteRefusedError(
            "Refusing to write blind review packet to disk: card mount declares "
            "allow_plaintext_disk_index=False (RAM-only enforcement)."
        )

    identity_tokens = _collect_identity_tokens(card.meta)
    receipts, extracted_holdouts = _extract_receipt_summaries_and_holdouts(
        eff_root,
        target_epic,
        card,
        viewer=eff_viewer,
        identity_tokens=identity_tokens,
    )

    # Only the Acceptance section is admitted from the card body.
    # All narrative sections (Scope, Key facts, History, Remaining, Comments, etc.) are dropped.
    raw_ac = epic_mod.section_text(card.body or "", "Acceptance") or ""
    acceptance_text = _scrub_identities(raw_ac.strip(), identity_tokens)

    owns_paths = _normalize_owned_paths(card.lst("owns_paths"))
    spec_refs = sorted({str(s).strip() for s in card.lst("spec") if str(s).strip()})

    scoped_diff = _collect_scoped_git_diff(
        eff_root,
        owns_paths,
        base_ref=base_ref,
        head_ref=head_ref,
        outside_conflict=outside_conflict,
        identity_tokens=identity_tokens,
    )

    sanitized_holdouts: list[str] = list(extracted_holdouts)
    for item in holdout_outputs or ():
        if isinstance(item, str) and item.strip():
            cleaned = _scrub_identities(item.strip(), identity_tokens)
            cleaned, _trunc = _truncate_utf8_bytes(cleaned, MAX_HOLDOUT_OUTPUT_BYTES)
            if cleaned:
                sanitized_holdouts.append(cleaned)

    packet_body: dict[str, Any] = {
        "schema": BLIND_PACKET_SCHEMA,
        "blind_review": True,
        "card_id": str(card.id),
        "epic": str(target_epic.name),
        "scope_id": card_scope,
        "owns_paths": owns_paths,
        "spec_refs": spec_refs,
        "acceptance_criteria": acceptance_text,
        "scoped_diff": scoped_diff,
        "verification_receipts": receipts,
        "holdout_outputs": sanitized_holdouts,
        "stripped_fields": list(STRIPPED_FIELD_CATEGORIES),
    }
    packet_sha256 = _sha256_hex(_canonical_json(packet_body))

    packet = dict(packet_body)
    packet["packet_sha256"] = packet_sha256
    packet["ram_only"] = ram_only

    if output_path is not None:
        file_mode = 0o644 if card_scope == cns_storage.SCOPE_PUBLIC else 0o600
        written_path = _spi_write_json_file(
            eff_root,
            output_path,
            packet,
            scope_id=card_scope,
            mode=file_mode,
        )
        packet["output_path"] = str(written_path)

    return packet


# ---------------------------------------------------------------------------
# Public API: Blind Cross-Vendor Round-Trip Verification
# ---------------------------------------------------------------------------


def verify_roundtrip(
    *,
    subject_id: str,
    source_text: str,
    intermediate_text: str,
    backtranslated_text: str,
    translator_model: str,
    checker_model: str,
    direction: str = "formal_to_natural_to_formal",
    blind: bool = True,
    deterministic_verifier: str = DEFAULT_DETERMINISTIC_VERIFIER,
    equivalence_checker: Callable[[str, str], bool] | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Run a blind cross-vendor round-trip check emitting ``cns.epistemic.roundtrip.v1``.

    Model Family A translates ``source_text -> intermediate_text`` and a distinct
    Model Family B (blind to ``source_text``) translates
    ``intermediate_text -> backtranslated_text``. Same-vendor-family self-roundtrips,
    unknown families, non-blind checks, and inequivalent translations are rejected
    fail-closed via :func:`cns_frontier.validate_roundtrip_receipt`.
    """
    clean_subject = str(subject_id or "").strip()
    if not clean_subject:
        raise RoundtripVerificationError("subject_id must be a non-empty string")

    clean_direction = str(direction or "").strip().lower()
    if clean_direction not in cns_frontier.ROUNDTRIP_DIRECTIONS:
        raise RoundtripVerificationError(
            f"direction must be one of {', '.join(cns_frontier.ROUNDTRIP_DIRECTIONS)} (got {direction!r})"
        )

    clean_verifier = str(deterministic_verifier or "").strip()
    if not clean_verifier:
        raise RoundtripVerificationError("deterministic_verifier must be a non-empty string")

    if not isinstance(source_text, str) or not source_text.strip():
        raise RoundtripVerificationError("source_text must be non-empty")
    if not isinstance(intermediate_text, str) or not intermediate_text.strip():
        raise RoundtripVerificationError("intermediate_text must be non-empty")
    if not isinstance(backtranslated_text, str) or not backtranslated_text.strip():
        raise RoundtripVerificationError("backtranslated_text must be non-empty")

    canon_source = _canonicalize_formal_text(source_text)
    canon_inter = _canonicalize_formal_text(intermediate_text)
    canon_back = _canonicalize_formal_text(backtranslated_text)

    source_sha256 = _sha256_hex(canon_source)
    intermediate_sha256 = _sha256_hex(canon_inter)
    backtranslated_sha256 = _sha256_hex(canon_back)

    translator_family = cns_frontier.normalize_vendor_family(translator_model)
    checker_family = cns_frontier.normalize_vendor_family(checker_model)

    if equivalence_checker is not None:
        eq_ok = bool(equivalence_checker(canon_source, canon_back))
        if eq_ok and source_sha256 != backtranslated_sha256:
            # Preserve exact source digest when a custom AST verifier proves equivalence.
            eff_back_sha = source_sha256
            raw_back_sha = backtranslated_sha256
        else:
            eff_back_sha = backtranslated_sha256
            raw_back_sha = backtranslated_sha256
    else:
        eq_ok = source_sha256 == backtranslated_sha256
        eff_back_sha = backtranslated_sha256
        raw_back_sha = backtranslated_sha256

    receipt_body: dict[str, Any] = {
        "schema": cns_frontier.ROUNDTRIP_RECEIPT_SCHEMA,
        "subject_id": clean_subject,
        "direction": clean_direction,
        "translator_family": translator_family,
        "checker_family": checker_family,
        "blind": bool(blind),
        "deterministic_verifier": clean_verifier,
        "equivalence_verdict": "equivalent" if eq_ok else "not_equivalent",
        "equivalence_verified": eq_ok,
        "source_sha256": source_sha256,
        "intermediate_sha256": intermediate_sha256,
        "backtranslated_sha256": eff_back_sha,
        "raw_backtranslated_sha256": raw_back_sha,
        "content_sha256": source_sha256,
    }
    receipt_sha256 = _sha256_hex(_canonical_json(receipt_body))
    receipt = dict(receipt_body)
    receipt["receipt_sha256"] = receipt_sha256

    validation = cns_frontier.validate_roundtrip_receipt(receipt)
    if strict and not validation["valid"]:
        raise RoundtripVerificationError(
            f"Blind round-trip rejected ({', '.join(validation['reasons'])})"
        )

    return {
        "ok": bool(validation["valid"]),
        "receipt": receipt,
        "validation": validation,
    }


# ---------------------------------------------------------------------------
# CLI registration & dispatch
# ---------------------------------------------------------------------------


def _parse_viewer_from_args(args: argparse.Namespace) -> cns_storage.ViewerContext:
    if getattr(args, "public_only", False):
        return cns_storage.ViewerContext.public_only(viewer_id="cli_public")
    raw_scopes = getattr(args, "viewer_scopes", None)
    if raw_scopes:
        scopes = [s.strip() for s in str(raw_scopes).split(",") if s.strip()]
        if not scopes:
            raise BlindReviewError("--viewer-scopes must list at least one canonical scope ID")
        return cns_storage.ViewerContext.create(viewer_id="cli_scoped", visible=scopes)
    return cns_storage.ViewerContext.local_cli()


def _format_packet_text(packet: Mapping[str, Any]) -> str:
    lines = [
        f"Blind Review Packet ({packet['schema']})",
        f"Card: {packet['card_id']} ({packet['epic']})",
        f"Scope: {packet['scope_id']}  RAM-only: {packet.get('ram_only', False)}",
        f"Packet SHA-256: {packet['packet_sha256']}",
        f"Owns Paths: {', '.join(packet['owns_paths']) or '(none)'}",
        f"Spec Refs: {', '.join(packet['spec_refs']) or '(none)'}",
        "",
        "## Acceptance",
        packet["acceptance_criteria"] or "(none)",
        "",
        "## Scoped Diff",
        packet["scoped_diff"]["diff"] if packet["scoped_diff"]["diff"] else "(no diff)",
        "",
        "## Verification Receipts",
    ]
    if packet["verification_receipts"]:
        for rc in packet["verification_receipts"]:
            lines.append(
                f"- {rc['ref']}: status={rc['status']} exit={rc['exit_code']} "
                f"valid={rc['valid']} hash_matches={rc['hash_matches']} "
                f"owned_sha256={rc['owned_files_sha256'] or 'none'}"
            )
    else:
        lines.append("(none)")
    lines.append("")
    lines.append("## Holdout Outputs")
    if packet["holdout_outputs"]:
        lines.extend(packet["holdout_outputs"])
    else:
        lines.append("(none)")
    return "\n".join(lines)


def register_cli_subparsers(
    sub: argparse._SubParsersAction[Any],
    common: argparse.ArgumentParser,
) -> None:
    """Register ``review-packet`` and ``verify-roundtrip`` subcommands on ``epic.py``."""
    rp = sub.add_parser(
        "review-packet",
        parents=[common],
        help="build a deterministic reasoning-stripped blind review packet",
    )
    rp.add_argument("id", help="card ID to generate a blind review packet for")
    rp.add_argument("--blind", action="store_true", help="emit a reasoning-stripped blind packet (strips narrative, history, comments, and agent/model IDs)")
    rp.add_argument("--base", dest="base_ref", default=None, help="optional git base ref for scoped diff")
    rp.add_argument("--head", dest="head_ref", default=None, help="optional git head ref for scoped diff")
    rp.add_argument("--outside-conflict", dest="outside_conflicts", action="append", default=[], help="annotate merge-resolved conflict path outside owns_paths (repeatable)")
    rp.add_argument("--holdout-output", dest="holdout_outputs", action="append", default=[], help="attach sanitized holdout test output summary (repeatable)")
    rp.add_argument("--viewer-scopes", dest="viewer_scopes", default=None, help="comma-separated ViewerContext scopes (default: local_cli core tiers)")
    rp.add_argument("--public-only", dest="public_only", action="store_true", help="evaluate packet access with public-only ViewerContext")
    rp.add_argument("--output", dest="output_path", type=Path, default=None, help="optional output path (refused on allow_plaintext_disk_index=False mounts)")
    rp.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")

    vr = sub.add_parser(
        "verify-roundtrip",
        help="verify a blind cross-vendor formal<->natural round-trip and emit cns.epistemic.roundtrip.v1 receipt",
    )
    vr.add_argument("--receipt", dest="receipt_path", type=Path, default=None, help="validate an existing cns.epistemic.roundtrip.v1 receipt JSON file")
    vr.add_argument("--subject-id", dest="subject_id", default=None, help="formal/spec subject identifier (e.g. lean:Main.theorem)")
    vr.add_argument("--direction", default="formal_to_natural_to_formal", choices=cns_frontier.ROUNDTRIP_DIRECTIONS, help="round-trip translation direction")
    vr.add_argument("--source-file", dest="source_file", type=Path, default=None, help="path to source formal/natural statement")
    vr.add_argument("--intermediate-file", dest="intermediate_file", type=Path, default=None, help="path to intermediate statement produced by Model Family A")
    vr.add_argument("--backtranslated-file", dest="backtranslated_file", type=Path, default=None, help="path to backtranslated statement produced blind by Model Family B")
    vr.add_argument("--translator-model", dest="translator_model", default=None, help="Model Family A identifier")
    vr.add_argument("--checker-model", dest="checker_model", default=None, help="Model Family B identifier (must be a distinct vendor family)")
    vr.add_argument("--no-blind", dest="no_blind", action="store_true", help="mark checker as NOT blind to source (will be rejected for roundtrip ✓)")
    vr.add_argument("--deterministic-verifier", dest="deterministic_verifier", default=DEFAULT_DETERMINISTIC_VERIFIER, help="deterministic equivalence verifier identifier")
    vr.add_argument("--repo", type=Path, default=None, help="repository root (for Storage SPI & RAM-only mount enforcement)")
    vr.add_argument("--output", dest="output_path", type=Path, default=None, help="optional output path for receipt JSON (refused on allow_plaintext_disk_index=False mounts)")
    vr.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")


def cmd_review_packet(args: argparse.Namespace, *, epic_obj: Any, epic_mod: Any) -> int:
    """Handle ``cns review-packet <CARD> --epic <EPIC> --blind``."""
    if not getattr(args, "blind", False):
        raise BlindReviewError("Pass --blind to generate a reasoning-stripped blind review packet.")
    viewer = _parse_viewer_from_args(args)
    packet = build_blind_review_packet(
        epic_obj,
        args.id,
        repo_root=epic_obj.repo_root or epic_obj.root,
        base_ref=getattr(args, "base_ref", None),
        head_ref=getattr(args, "head_ref", None),
        holdout_outputs=list(getattr(args, "holdout_outputs", None) or []),
        outside_conflict=list(getattr(args, "outside_conflicts", None) or []),
        viewer=viewer,
        output_path=getattr(args, "output_path", None),
        epic_mod=epic_mod,
    )
    if getattr(args, "as_json", False):
        print(json.dumps(packet, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(_format_packet_text(packet))
    return 0


def cmd_verify_roundtrip(args: argparse.Namespace, *, repo_root: Path) -> int:
    """Handle ``cns verify-roundtrip``."""
    eff_root = _resolve_repo_root(repo_root)
    receipt_path = getattr(args, "receipt_path", None)
    output_path = getattr(args, "output_path", None)

    if receipt_path is not None:
        raw_text = _spi_read_file_text(eff_root, receipt_path, max_bytes=cns_frontier.MAX_ROUNDTRIP_RECEIPT_BYTES)
        val = cns_frontier.parse_roundtrip_receipt(raw_text)
        res = {"ok": bool(val["valid"]), "validation": val}
        if getattr(args, "as_json", False):
            print(json.dumps(res, indent=2, sort_keys=True, ensure_ascii=False))
        else:
            status = "PASS" if val["valid"] else "FAIL"
            reasons = f" ({', '.join(val['reasons'])})" if val["reasons"] else ""
            print(f"roundtrip {status}: mark={val['epistemic_mark']} {val['epistemic_glyph']}{reasons}")
        return 0 if val["valid"] else 1

    required = ("subject_id", "source_file", "intermediate_file", "backtranslated_file", "translator_model", "checker_model")
    missing = [f"--{k.replace('_', '-')}" for k in required if not getattr(args, k, None)]
    if missing:
        raise RoundtripVerificationError(f"Missing required arguments: {', '.join(missing)}")

    if output_path is not None and mount_disallows_plaintext_disk(eff_root, card_scope=cns_storage.SCOPE_LOCAL_PRIVATE):
        raise BlindReviewDiskWriteRefusedError(
            "Refusing to write round-trip receipt to disk: mount declares "
            "allow_plaintext_disk_index=False (RAM-only enforcement)."
        )

    src_text = _spi_read_file_text(eff_root, args.source_file)
    int_text = _spi_read_file_text(eff_root, args.intermediate_file)
    back_text = _spi_read_file_text(eff_root, args.backtranslated_file)

    res = verify_roundtrip(
        subject_id=str(args.subject_id),
        direction=str(args.direction),
        source_text=src_text,
        intermediate_text=int_text,
        backtranslated_text=back_text,
        translator_model=str(args.translator_model),
        checker_model=str(args.checker_model),
        blind=not bool(getattr(args, "no_blind", False)),
        deterministic_verifier=str(args.deterministic_verifier),
        strict=False,
    )

    if output_path is not None and res["ok"]:
        _spi_write_json_file(
            eff_root,
            output_path,
            res["receipt"],
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
            mode=0o600,
        )
        res["output_path"] = str(Path(output_path).expanduser().resolve())

    if getattr(args, "as_json", False):
        print(json.dumps(res, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        val = res["validation"]
        if res["ok"]:
            print(
                f"roundtrip PASS: {val['subject_id']} "
                f"({val['translator_family']} -> {val['checker_family']}) "
                f"mark={val['epistemic_mark']} {val['epistemic_glyph']} "
                f"receipt_sha256={res['receipt']['receipt_sha256']}"
            )
        else:
            print(
                f"roundtrip FAIL: {', '.join(val['reasons'])}",
                file=sys.stderr,
            )
    return 0 if res["ok"] else 1


__all__ = [
    "BLIND_PACKET_SCHEMA",
    "BlindReviewAccessDeniedError",
    "BlindReviewDiskWriteRefusedError",
    "BlindReviewError",
    "DEFAULT_DETERMINISTIC_VERIFIER",
    "RoundtripVerificationError",
    "STRIPPED_FIELD_CATEGORIES",
    "build_blind_review_packet",
    "cmd_review_packet",
    "cmd_verify_roundtrip",
    "is_blind_mode_configured",
    "mount_disallows_plaintext_disk",
    "register_cli_subparsers",
    "verify_roundtrip",
]
