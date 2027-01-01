"""Multi-stream EOS discovery, snapshot aggregation, DAG layering, and knowledge graph builder.

Reads Git-native EOS epics, cards, specs, decisions, notes, Markdown tables
(watchlists/catalogs), CRM/Ideas/Advisory streams, and optional ``knowledge.py``
inventories into a single deterministic JSON-serializable snapshot for the EOS
Dashboard & Site generator.

Stdlib + PyYAML only; never mutates repository files.
"""

from __future__ import annotations

import collections
import contextlib
import copy
import hashlib
import json
import math
import os
import re
import stat
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping
from zoneinfo import ZoneInfo

import yaml

try:
    import cns_tree_index as _cns_tree_index
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_tree_index as _cns_tree_index  # type: ignore[no-redef]


def _resolve_viewer_context(
    *,
    viewer: Any = None,
    exclude_private: bool | None = None,
    is_static_export: bool = False,
    multi_user: bool = False,
    requested_scopes: Any = None,
    default_exclude_private: bool = False,
    repo_root: Path | str | None = None,
) -> Any:
    """Resolve effective ViewerContext strictly by intersection; never widens clearance.

    On solo local CLI calls (``viewer is None``, ``exclude_private=False``,
    ``is_static_export=False``, ``multi_user=False``), configured
    ``storage.mounts`` ``default_scope`` entries (when ``repo_root`` is given)
    and explicit operator-requested isolated scopes (``mount:*``, ``tenant:*``,
    ``stream:*``) are included in the local operator ceiling so isolated mounts
    are reachable. Empty/whitespace string ``requested_scopes`` fails closed by
    raising ``ScopeViolationError``.
    """
    cs = _storage_spi()
    parsed_scopes: tuple[str, ...] | None = None
    if requested_scopes is not None:
        if isinstance(requested_scopes, str):
            stripped = requested_scopes.strip()
            if not stripped:
                raise cs.ScopeViolationError("requested_scopes must not be empty or whitespace")
            parsed_scopes = tuple(
                dict.fromkeys(cs.validate_scope_id(tok.strip()) for tok in stripped.split(",") if tok.strip())
            )
            if not parsed_scopes:
                raise cs.ScopeViolationError("requested_scopes must contain at least one valid scope")
        else:
            parsed_seq: list[str] = []
            for item in requested_scopes:
                for tok in str(item).split(","):
                    clean = tok.strip()
                    if clean:
                        parsed_seq.append(cs.validate_scope_id(clean))
            parsed_scopes = tuple(dict.fromkeys(parsed_seq))

    if viewer is None:
        eff_excl = bool(default_exclude_private) if exclude_private is None else bool(exclude_private)
        eff = cs.ViewerContext.from_exclude_private(
            eff_excl,
            is_static_export=bool(is_static_export),
            multi_user=bool(multi_user),
        )
        if not eff_excl and not is_static_export and not multi_user:
            extra_scopes: set[str] = set()
            if repo_root is not None:
                try:
                    import cns_config as _cfg_mod

                    rr = Path(repo_root).expanduser().resolve()
                    cfg_path = _cfg_mod.resolve_repo_config_file(rr)
                    if cfg_path is not None and cfg_path.is_file() and not cfg_path.is_symlink():
                        raw_cfg = _cfg_mod.load_repo_config(cfg_path, repo_root=rr)
                        storage_cfg = raw_cfg.get("storage") if isinstance(raw_cfg, dict) else None
                        if isinstance(storage_cfg, dict) and storage_cfg.get("mounts"):
                            mounts_cfg = _cfg_mod.load_storage_mounts_config(raw_cfg, repo_root=rr)
                            for m_spec in mounts_cfg.values():
                                d_scope = str((m_spec or {}).get("default_scope") or "").strip()
                                if d_scope:
                                    extra_scopes.add(cs.validate_scope_id(d_scope))
                except Exception:  # noqa: BLE001
                    pass
            if parsed_scopes:
                for tok in parsed_scopes:
                    if tok.startswith(("mount:", "tenant:", "stream:")):
                        extra_scopes.add(tok)
            if extra_scopes:
                eff = cs.ViewerContext.create(
                    eff.viewer_id,
                    visible=frozenset(eff.visible) | frozenset(extra_scopes),
                    is_static_export=False,
                    multi_user=False,
                )
    else:
        eff = viewer
        if exclude_private is True:
            eff = eff.restrict(
                frozenset({cs.SCOPE_PUBLIC}),
                is_static_export=bool(is_static_export),
                multi_user=bool(multi_user),
            )
        elif is_static_export or multi_user:
            eff = eff.restrict(
                is_static_export=bool(is_static_export),
                multi_user=bool(multi_user),
            )
    if parsed_scopes is not None:
        eff = eff.intersect_scopes(parsed_scopes)
    return eff


def _derive_item_scope_id(
    *,
    explicit_scope: Any = None,
    visibility: Any = None,
    is_private: bool = False,
) -> str:
    cs = _storage_spi()
    if __package__:
        from . import cns_storage_git as _cs_git_sc
    else:
        import cns_storage_git as _cs_git_sc

    vis_is_true = visibility is True
    vis = "private" if vis_is_true else str(visibility or "").strip().lower()
    vis_scope: str | None = None
    if vis:
        if vis.startswith(("mount:", "tenant:", "stream:")):
            vis_scope = cs.normalize_scope_id(vis)
        elif vis in ("repo_private", "tracked"):
            vis_scope = cs.SCOPE_REPO_PRIVATE
        elif vis in ("local_private", "private", "true", "yes", "1"):
            vis_scope = cs.SCOPE_LOCAL_PRIVATE
        elif vis == "public":
            vis_scope = cs.SCOPE_PUBLIC
        else:
            vis_scope = cs.SCOPE_LOCAL_PRIVATE

    raw = str(explicit_scope or "").strip()
    if raw:
        raw_low = raw if raw == _cs_git_sc._SCOPE_CONFLICT else raw.lower()
        if raw_low == _cs_git_sc._SCOPE_CONFLICT:
            return _cs_git_sc._SCOPE_CONFLICT
        exp_scope = cs.normalize_scope_id(raw_low)
        if exp_scope == cs.SCOPE_PUBLIC:
            clamped = _cs_git_sc._more_restrictive_scope(exp_scope, vis_scope) if vis_scope is not None else exp_scope
            return cs.SCOPE_LOCAL_PRIVATE if (clamped == cs.SCOPE_PUBLIC and is_private) else clamped
        if exp_scope == cs.SCOPE_REPO_PRIVATE:
            clamped = _cs_git_sc._more_restrictive_scope(exp_scope, vis_scope) if vis_scope is not None else exp_scope
            return cs.SCOPE_LOCAL_PRIVATE if (clamped == cs.SCOPE_REPO_PRIVATE and is_private) else clamped
        if exp_scope == cs.SCOPE_LOCAL_PRIVATE:
            return cs.SCOPE_LOCAL_PRIVATE
        # Isolated exp_scope (mount:*/tenant:*/stream:*): fail closed on conflicting isolated or invalid visibility.
        if vis_scope is not None and (
            (vis.startswith(("mount:", "tenant:", "stream:")) and vis_scope != exp_scope)
            or (vis_scope == cs.SCOPE_LOCAL_PRIVATE and vis not in ("local_private", "private", "true", "yes", "1"))
        ):
            return cs.SCOPE_LOCAL_PRIVATE
        return exp_scope

    if vis_scope is not None:
        if vis_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE) and is_private:
            return cs.SCOPE_LOCAL_PRIVATE
        return vis_scope
    return cs.SCOPE_LOCAL_PRIVATE if is_private else cs.SCOPE_PUBLIC


def _clamp_explicit_meta_scope(
    meta: Mapping[str, Any] | None,
    *,
    extra_scope: Any = None,
    explicit_private: bool = False,
    cs_git_mod: Any = None,
) -> str:
    """Monotonically clamp all explicit scope/visibility/private fields on an item, preserving ``_SCOPE_CONFLICT``.

    Clamps ``extra_scope``, ``meta["scope_id"]``, ``meta["visibility"]``, and explicit
    private flags (``private``, ``is_private``, ``local_private``, ``stream == "private"``,
    ``explicit_private``) via ``_clamp_boundary_scope``. Policy-only privacy rules such as
    ``force_private_tags`` / ``card_has_local_private_policy`` are intentionally excluded
    so callers defer them until after parent/mount/sidecar scopes are clamped.
    """
    cs = _storage_spi()
    if cs_git_mod is None:
        if __package__:
            from . import cns_storage_git as cs_git_mod
        else:
            import cns_storage_git as cs_git_mod

    eff: str = cs.SCOPE_PUBLIC

    def _fold(cand: str) -> None:
        nonlocal eff
        eff = cs_git_mod._clamp_boundary_scope(eff, cand)

    def _fold_scope_val(raw_val: Any) -> None:
        if raw_val is None:
            return
        if raw_val == cs_git_mod._SCOPE_CONFLICT:
            _fold(cs_git_mod._SCOPE_CONFLICT)
            return
        raw_s = str(raw_val).strip()
        if not raw_s:
            return
        try:
            norm_s = _norm_scope_preserving_conflict(raw_s.lower(), cs_git_mod)
        except Exception:  # noqa: BLE001 — invalid scope string fails closed to _SCOPE_CONFLICT
            norm_s = cs_git_mod._SCOPE_CONFLICT
        _fold(norm_s)

    def _fold_vis_val(raw_vis: Any) -> None:
        if raw_vis is None:
            return
        if raw_vis is True:
            _fold(cs.SCOPE_LOCAL_PRIVATE)
            return
        if raw_vis is False:
            return
        if raw_vis == cs_git_mod._SCOPE_CONFLICT:
            _fold(cs_git_mod._SCOPE_CONFLICT)
            return
        vis_s = str(raw_vis).strip().lower()
        if not vis_s:
            return
        if vis_s == cs_git_mod._SCOPE_CONFLICT:
            _fold(cs_git_mod._SCOPE_CONFLICT)
        elif vis_s == "public":
            _fold(cs.SCOPE_PUBLIC)
        elif vis_s in ("repo_private", "tracked"):
            _fold(cs.SCOPE_REPO_PRIVATE)
        elif vis_s.startswith(("mount:", "tenant:", "stream:")):
            try:
                norm_v = cs.normalize_scope_id(vis_s)
            except Exception:  # noqa: BLE001 — malformed isolated visibility fails closed
                norm_v = cs_git_mod._SCOPE_CONFLICT
            _fold(norm_v)
        elif vis_s in ("local_private", "private", "true", "yes", "1", "internal"):
            _fold(cs.SCOPE_LOCAL_PRIVATE)
        else:
            _fold(cs.SCOPE_LOCAL_PRIVATE)

    _fold_scope_val(extra_scope)

    m = meta if isinstance(meta, Mapping) else {}
    _fold_scope_val(m.get("scope_id"))
    _fold_vis_val(m.get("visibility"))

    if (
        explicit_private
        or _claim_truthy(m.get("private"))
        or _claim_truthy(m.get("is_private"))
        or _claim_truthy(m.get("local_private"))
        or str(m.get("stream") or "").strip().lower() == "private"
    ):
        _fold(cs.SCOPE_LOCAL_PRIVATE)

    return eff


def _claim_truthy(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("true", "yes", "1")


_DEC_FIELD_LINE_RE = re.compile(r"^\s*[-*]\s+\*\*(?P<k>[^*]+?):\*\*\s*(?P<v>.*)$")
_DEC_BULLET_LINE_RE = re.compile(r"^\s*[-*]\s+(.+)$")
_DEC_BULLET_PREFIX_RE = re.compile(r"^\s*[-*]\s+")


def _strip_md_scalar(raw: Any) -> str:
    return str(raw or "").strip().strip("*_`\"'")


def _split_decision_tags(raw: str) -> list[str]:
    out: list[str] = []
    for tok in re.split(r"[,\s]+", _strip_md_scalar(raw).strip("[]")):
        clean = _strip_md_scalar(tok)
        if clean:
            out.append(clean)
    return out


def _is_md_fence(line: str) -> bool:
    return line.lstrip().startswith(("```", "~~~"))


def _norm_scope_preserving_conflict(raw_val: Any, cs_git_mod: Any) -> str:
    """Normalize a scope string while preserving ``_SCOPE_CONFLICT`` verbatim."""
    if raw_val == cs_git_mod._SCOPE_CONFLICT:
        return cs_git_mod._SCOPE_CONFLICT
    return cs_git_mod.normalize_scope_id(raw_val)


def _more_restrictive_decision_scope(a: str, b: str) -> str:
    """Monotonically combine two raw decision ``scope_id`` values, preserving conflicts."""
    a_clean = str(a or "").strip()
    b_clean = str(b or "").strip()
    if not a_clean:
        return b_clean
    if not b_clean or a_clean == b_clean:
        return a_clean
    import cns_storage_git as _cs_git_dec_m

    return _cs_git_dec_m._clamp_boundary_scope(
        _norm_scope_preserving_conflict(a_clean.lower(), _cs_git_dec_m),
        _norm_scope_preserving_conflict(b_clean.lower(), _cs_git_dec_m),
    )


def _more_restrictive_decision_visibility(a: str, b: str) -> str:
    """Monotonically combine two raw decision ``visibility`` values, preserving conflicts."""
    a_low = str(a or "").strip().lower()
    b_low = str(b or "").strip().lower()
    if not a_low:
        return b_low
    if not b_low or a_low == b_low:
        return a_low

    import cns_storage_git as _cs_git_vis_m

    if a_low == _cs_git_vis_m._SCOPE_CONFLICT or b_low == _cs_git_vis_m._SCOPE_CONFLICT:
        return _cs_git_vis_m._SCOPE_CONFLICT

    def _vis_bucket(v: str) -> str:
        if v == "public":
            return "public"
        if v in ("repo_private", "tracked"):
            return "repo_private"
        if v.startswith(("mount:", "tenant:", "stream:")):
            return v
        return "local_private"

    ba = _vis_bucket(a_low)
    bb = _vis_bucket(b_low)
    merged = _cs_git_vis_m._clamp_boundary_scope(
        _cs_git_vis_m.normalize_scope_id(ba),
        _cs_git_vis_m.normalize_scope_id(bb),
    )
    if merged == ba:
        return a_low
    if merged == bb:
        return b_low
    return merged


def _extract_decision_meta(dec: Any) -> dict[str, Any]:
    """Extract monotonic scalar privacy/scope metadata and bullet-stopping ``tags`` from a Decision.

    Parses ``dec.text`` directly so blank lines, fences, headings, and indentation
    terminate multiline continuations before trailing prose. Falls back to
    ``dec.fields`` / ``dec.full`` when ``dec.text`` is unavailable.
    """
    scalars: dict[str, str] = {}
    streams_seen: list[str] = []
    depts_seen: list[str] = []
    scope_ids_seen: list[str] = []
    vis_seen: list[str] = []
    tags: list[str] = []

    def _record_scalar(key_norm: str, clean_val: str) -> None:
        if not clean_val:
            return
        if key_norm in ("private", "is_private", "local_private"):
            prev = scalars.get(key_norm, "")
            if not prev or _claim_truthy(clean_val):
                scalars[key_norm] = clean_val
        elif key_norm == "stream":
            if clean_val not in streams_seen:
                streams_seen.append(clean_val)
            scalars.setdefault("stream", clean_val)
        elif key_norm == "department":
            if clean_val not in depts_seen:
                depts_seen.append(clean_val)
            scalars.setdefault("department", clean_val)
        elif key_norm == "scope_id":
            if clean_val not in scope_ids_seen:
                scope_ids_seen.append(clean_val)
            scalars["scope_id"] = _more_restrictive_decision_scope(scalars.get("scope_id", ""), clean_val)
        elif key_norm == "visibility":
            vis_low = clean_val.lower()
            if vis_low not in vis_seen:
                vis_seen.append(vis_low)
            scalars["visibility"] = _more_restrictive_decision_visibility(scalars.get("visibility", ""), vis_low)

    raw_text = str(getattr(dec, "text", "") or "")
    lines = raw_text.splitlines() if raw_text else []
    parsed_from_text = False
    if lines:
        in_fence = False
        pending_key: str | None = None
        reading_tag_bullets = False
        start_idx = 1 if lines[0].lstrip().startswith("#") else 0
        for raw_ln in lines[start_idx:]:
            if _is_md_fence(raw_ln):
                in_fence = not in_fence
                pending_key = None
                reading_tag_bullets = False
                continue
            if in_fence:
                continue
            if not raw_ln.strip() or raw_ln.lstrip().startswith("#"):
                pending_key = None
                reading_tag_bullets = False
                continue
            fm = _DEC_FIELD_LINE_RE.match(raw_ln)
            if fm:
                parsed_from_text = True
                reading_tag_bullets = False
                key_norm = fm.group("k").strip().lower().replace(" ", "_")
                val_raw = fm.group("v").strip()
                if key_norm == "tags":
                    if val_raw:
                        tags.extend(_split_decision_tags(val_raw))
                        pending_key = None
                    else:
                        pending_key = "tags"
                elif key_norm in ("visibility", "stream", "department", "scope_id", "private", "is_private", "local_private"):
                    if val_raw:
                        _record_scalar(key_norm, _strip_md_scalar(val_raw))
                        pending_key = None
                    else:
                        pending_key = key_norm
                else:
                    pending_key = None
                continue
            if reading_tag_bullets:
                bm = _DEC_BULLET_LINE_RE.match(raw_ln)
                if bm:
                    tags.extend(_split_decision_tags(bm.group(1)))
                    continue
                reading_tag_bullets = False
                pending_key = None
                continue
            if pending_key is not None:
                if pending_key == "tags":
                    bm = _DEC_BULLET_LINE_RE.match(raw_ln)
                    if bm:
                        tags.extend(_split_decision_tags(bm.group(1)))
                        reading_tag_bullets = True
                        pending_key = None
                    elif raw_ln[:1].isspace():
                        tags.extend(_split_decision_tags(raw_ln))
                        pending_key = None
                    else:
                        pending_key = None
                else:
                    if raw_ln[:1].isspace():
                        cand_raw = _DEC_BULLET_PREFIX_RE.sub("", raw_ln)
                        _record_scalar(pending_key, _strip_md_scalar(cand_raw))
                    pending_key = None

    if not parsed_from_text:
        full_map = getattr(dec, "full", None) or {}
        fields_map = getattr(dec, "fields", None) or {}

        def _fallback_first_lines(name: str) -> list[str]:
            want = name.lower().replace(" ", "_")
            out_lines: list[str] = []
            for src in (fields_map, full_map):
                for fk, fv in src.items():
                    if str(fk).lower().replace(" ", "_") == want:
                        lns = [ln for ln in str(fv or "").splitlines() if ln.strip()]
                        if lns:
                            out_lines.append(lns[0])
            return out_lines

        for sk in ("visibility", "stream", "department", "scope_id", "private", "is_private", "local_private"):
            for fl in _fallback_first_lines(sk):
                cand_raw = _DEC_BULLET_PREFIX_RE.sub("", fl)
                _record_scalar(sk, _strip_md_scalar(cand_raw))
        f_tags = ""
        for fk, fv in fields_map.items():
            if str(fk).lower().replace(" ", "_") == "tags":
                f_tags = str(fv or "").strip()
                break
        if f_tags:
            tags.extend(_split_decision_tags(f_tags))
        else:
            for fk, fv in full_map.items():
                if str(fk).lower().replace(" ", "_") == "tags":
                    for ln in str(fv or "").splitlines():
                        bm = _DEC_BULLET_LINE_RE.match(ln)
                        if bm:
                            tags.extend(_split_decision_tags(bm.group(1)))
                        else:
                            break
                    break
    return {
        "visibility": scalars.get("visibility", "").lower(),
        "stream": streams_seen[0] if streams_seen else None,
        "streams": streams_seen,
        "department": depts_seen[0] if depts_seen else None,
        "departments": depts_seen,
        "scope_id": scalars.get("scope_id", "") or None,
        "scope_ids": scope_ids_seen,
        "visibilities": vis_seen,
        "private": scalars.get("private", ""),
        "is_private": scalars.get("is_private", ""),
        "local_private": scalars.get("local_private", ""),
        "tags": tags,
    }


def _extract_privacy_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, (list, tuple, set)):
        return [tok for t in raw_tags for tok in [_strip_md_scalar(t)] if tok]
    if isinstance(raw_tags, str):
        return _split_decision_tags(raw_tags)
    return []


def _derive_claim_scope_and_privacy(
    raw_c: dict[str, Any],
    *,
    ep_root: Path,
    ep_scope_id: str,
    ep_is_private: bool,
    policy: dict[str, Any] | None,
    repo_root: Path,
    cns_priv_mod: Any,
    cs_mod: Any,
    cs_git_mod: Any,
) -> tuple[str, bool, bool, str]:
    """Return ``(cl_vis, cl_priv, cl_is_lp, cl_scope)`` using raw explicit claim visibility.

    Mirrors ``knowledge.py:995-1037`` so non-private claims inside authorized
    ``mount:*`` or ``repo_private`` epics keep their parent scope while explicit
    ``visibility: private`` / ``private: true`` / ``is_private: true`` claims
    narrow to ``local_private``.
    """
    c_vis_raw = str(raw_c.get("visibility") or "").strip().lower()
    c_vis = c_vis_raw or ("private" if ep_is_private else "public")
    c_tags = _extract_privacy_tags(raw_c.get("tags"))
    c_matches_priv = bool(
        ep_is_private
        or c_vis in ("private", "local_private", "repo_private", "tracked")
        or _claim_truthy(raw_c.get("private"))
        or _claim_truthy(raw_c.get("is_private"))
        or _claim_truthy(raw_c.get("local_private"))
        or cns_priv_mod.card_matches_private_policy(
            visibility=c_vis_raw,
            stream_id=str(raw_c.get("stream") or "") or None,
            tags=c_tags,
            card_meta=raw_c,
            policy=policy,
            repo_root=repo_root,
        )
    )
    c_explicit_lp = bool(
        ep_is_private
        or ep_scope_id == cs_mod.SCOPE_LOCAL_PRIVATE
        or _claim_truthy(raw_c.get("private"))
        or _claim_truthy(raw_c.get("is_private"))
        or _claim_truthy(raw_c.get("local_private"))
        or _claim_truthy(raw_c.get("local_private"))
        or c_vis_raw in ("private", "local_private", "internal")
        or str(raw_c.get("stream") or "").strip().lower() == "private"
    )
    cl_scope = _clamp_explicit_meta_scope(
        raw_c,
        explicit_private=bool(ep_is_private or ep_scope_id == cs_mod.SCOPE_LOCAL_PRIVATE),
        cs_git_mod=cs_git_mod,
    )
    if ep_scope_id and ep_scope_id != cs_mod.SCOPE_PUBLIC:
        cl_scope = cs_git_mod._clamp_boundary_scope(ep_scope_id, cl_scope)
    cl_is_lp = c_explicit_lp
    if cl_scope in (cs_mod.SCOPE_PUBLIC, cs_mod.SCOPE_REPO_PRIVATE):
        if cns_priv_mod.card_has_local_private_policy(
            raw_c,
            repo_root,
            epic_root=ep_root,
            tags=c_tags,
            policy=policy,
        ):
            cl_is_lp = True
            cl_scope = cs_mod.SCOPE_LOCAL_PRIVATE
        elif c_matches_priv and cl_scope == cs_mod.SCOPE_PUBLIC:
            cl_scope = cs_mod.SCOPE_REPO_PRIVATE
    cl_priv = bool(c_matches_priv or cl_scope != cs_mod.SCOPE_PUBLIC)
    return c_vis, cl_priv, cl_is_lp, cl_scope


def _compute_knowledge_coverage(
    root: Path,
    *,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
    epic_mod: Any = None,
) -> dict[str, Any]:
    cs = _storage_spi()
    eff_viewer = _resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_exclude_private = bool(
        eff_viewer.is_static_export or not eff_viewer.can_see(cs.SCOPE_LOCAL_PRIVATE)
    )
    try:
        import knowledge as _kg_mod
    except ImportError:
        from . import knowledge as _kg_mod
    load_cards_fn = None
    load_decs_fn = None
    if epic_mod is not None:
        def _reuse_cards(ep_obj: Any, *, viewer: Any = None) -> tuple[dict[str, Any], list[str]]:
            sc = getattr(_SNAPSHOT_TLS, "cache", None)
            if sc is not None:
                hit = sc.get(("load_cards", _snapshot_epic_key(ep_obj), _snapshot_viewer_key(viewer)))
                if hit is not None:
                    return dict(hit[0]), list(hit[1])
            cards_map, errs, _extras = _load_cards_cached(ep_obj, epic_mod, viewer=viewer)
            return cards_map, errs

        def _reuse_decs(ep_obj: Any, *, viewer: Any = None) -> tuple[list[Any], list[str]]:
            return _load_decisions_cached(ep_obj, epic_mod, viewer=viewer)

        load_cards_fn = _reuse_cards
        load_decs_fn = _reuse_decs
    return _kg_mod.compute_provenance_coverage(
        root,
        exclude_private=bool(exclude_private is True and viewer is None),
        viewer=eff_viewer,
        limit=20,
        _load_cards_fn=load_cards_fn,
        _load_decisions_fn=load_decs_fn,
    )


def _module_hooks_by_name_or_empty(repo_root: Path | None = None) -> list[tuple[str, Any]]:
    """``[(name, hooks_mod), ...]`` of enabled optional modules; [] when none is enabled or unreadable."""
    try:
        import cns_config as _cfg
        return _cfg.module_hooks_by_name(repo_root=repo_root)
    except Exception:  # noqa: BLE001 — the dashboard must still build; `validate` reports module problems
        return []


def _module_hooks_or_empty(repo_root: Path | None = None) -> list[Any]:
    """Hooks of optional modules enabled in the repo config; [] when none is enabled or the config is unreadable."""
    return [mod for _name, mod in _module_hooks_by_name_or_empty(repo_root=repo_root)]


def card_id_ref_re(
    repo_root: Path | None = None,
    *,
    include_local: bool = False,
    epic_root: Path | None = None,
) -> re.Pattern[str]:
    """Return CARD_ID_REF_RE dynamically unioned with enabled modules' EXTRA_STAGES and custom prefixes."""
    try:
        return cns_config.card_id_ref_re(
            repo_root=repo_root,
            include_modules=True,
            include_local=include_local,
            epic_root=epic_root,
        )
    except Exception:
        return CARD_ID_REF_RE

import cns_config
from cns_version import CNS_VERSION

try:
    import audit_state as _audit_state
except Exception:  # pragma: no cover - optional sibling module
    _audit_state = None

try:
    import cns_device as _eos_device
except Exception:  # pragma: no cover - optional sibling module
    _eos_device = None

try:
    import cns_sentinel as _eos_sentinel
except Exception:  # pragma: no cover - optional sibling module
    _eos_sentinel = None

try:
    import cns_orchestrator as _eos_orchestrator
except Exception:  # pragma: no cover - optional sibling module
    _eos_orchestrator = None

try:
    import cns_community as _eos_community
except Exception:  # pragma: no cover - optional sibling module
    _eos_community = None

try:
    import cns_mandates as _eos_mandates
except Exception:  # pragma: no cover - optional sibling module
    _eos_mandates = None

_STANDING_STREAM_KINDS: frozenset[str] = frozenset({
    "triage_inbox",
    "markdown_table",
    "markdown_dir",
    "knowledge_index",
})
_STANDING_STREAM_CATEGORIES: frozenset[str] = frozenset({
    "inbox",
    "ideas",
    "crm",
    "watchlist",
    "notes",
    "advisory",
    "marketing",
    "knowledge",
    "support",
    "community",
})


def classify_stream_kind(raw_stream: dict[str, Any]) -> str:
    """Classify a stream entry as ``delivery_epic`` vs ``standing_stream`` for Dashboard filtering."""
    explicit = str(raw_stream.get("stream_kind") or "").strip().lower()
    if explicit in ("delivery_epic", "standing_stream"):
        return explicit
    kind = str(raw_stream.get("kind") or "epics_dir").strip().lower()
    sid = str(raw_stream.get("id") or "").strip().lower()
    cat = str(raw_stream.get("category") or "").strip().lower()
    if kind in _STANDING_STREAM_KINDS:
        return "standing_stream"
    if cat in _STANDING_STREAM_CATEGORIES or sid in _STANDING_STREAM_CATEGORIES or sid == "bugs":
        return "standing_stream"
    return "delivery_epic"


def is_card_stall_exempt(
    card_or_record: Any,
    *,
    blocking_decisions: list[Any] | tuple[Any, ...] = (),
) -> tuple[bool, list[str]]:
    """Return ``(exempt, reasons)`` for cards on hold, awaiting:* human input, or DEC-* blocked."""
    reasons: list[str] = []
    if isinstance(card_or_record, dict):
        is_held = bool(card_or_record.get("hold"))
        awaiting_val = str(card_or_record.get("awaiting") or "").strip()
        aw_dec = str(card_or_record.get("awaiting_decision") or "").strip()
        dep_decs = card_or_record.get("depends_on_decision") or []
        dec_blocked = bool(blocking_decisions) or bool(card_or_record.get("decision_blocked")) or bool(aw_dec) or bool(dep_decs)
    else:
        meta = getattr(card_or_record, "meta", {}) or {}
        is_held = bool(meta.get("hold"))
        opt_fn = getattr(card_or_record, "opt", None)
        awaiting_val = str((opt_fn("awaiting") if callable(opt_fn) else meta.get("awaiting")) or "").strip()
        aw_dec = str((opt_fn("awaiting_decision") if callable(opt_fn) else meta.get("awaiting_decision")) or "").strip()
        dec_blocked = bool(blocking_decisions) or bool(aw_dec)

    if is_held:
        reasons.append("hold")
    if awaiting_val:
        reasons.append(f"awaiting:{awaiting_val}")
    if dec_blocked:
        reasons.append("decision_blocked")
    return (bool(reasons), reasons)


def classify_card_stalled(
    card_or_record: Any,
    *,
    raw_stalled: bool = False,
    blocking_decisions: list[Any] | tuple[Any, ...] = (),
) -> tuple[bool, list[str]]:
    """Classify card stalled state while exempting hold, awaiting:*, and DEC-*-blocked cards."""
    exempt, reasons = is_card_stall_exempt(card_or_record, blocking_decisions=blocking_decisions)
    if exempt:
        return (False, reasons)
    return (bool(raw_stalled), [])

SKIP_DIRS = frozenset(_cns_tree_index.COMMON_SCAN_SKIP_DIRS) | frozenset({
    ".hg",
    ".svn",
    ".cns-site",
    ".cns-local",
    ".cns-board",
    ".cns-chat",
    ".eos-site",
    ".eos-local",
    ".eos-board",
    ".eos-chat",
    ".private-provenance",
    "_build",
    "backups",
    "screenshots",
    "logs",
})

BUILTIN_STREAM_IDS: frozenset[str] = cns_config.BUILTIN_STREAM_IDS | frozenset({"inbox"})
EPIC_BACKED_REASSIGN_STREAM_KINDS: frozenset[str] = frozenset({
    "epics_dir",
    "epics_list",
    "epic_stream",
    "cns_epics",
})

STREAM_PALETTE: dict[str, str] = {
    "inbox": "#0284c7",
    "epics": "#2563eb",
    "ideas": "#9333ea",
    "crm": "#0d9488",
    "watchlist": "#d97706",
    "notes": "#4f46e5",
    "advisory": "#0891b2",
    "marketing": "#db2777",
    "knowledge": "#059669",
    "other": "#64748b",
}

CARD_ID_REF_RE = re.compile(
    r"\b(?:(EPIC_\d+_[A-Z0-9]{3})/)?((?:S[1-9][0-9]*|X|Z|D|COND|BUG|PAP|CRM|IDE|WCH|NOT|INB)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\b"
)
DECISION_REF_RE = re.compile(r"\bD-\d{8}-\d{2,}\b")
URL_RE = re.compile(r"https?://[^\s)\]>\"'`]+")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
MAX_EMBEDDED_MD_BYTES = 180_000
ET_ZONE = ZoneInfo("America/New_York")

_STREAM_CACHE_LOCK = threading.Lock()
_TEXT_CACHE: dict[tuple[Any, ...], tuple[tuple[int, int, int], str, bool]] = {}
_SPEC_CACHE: dict[tuple[Any, ...], tuple[tuple[int, int, int], dict[str, Any]]] = {}
_CARD_CACHE: dict[tuple[Any, ...], tuple[tuple[int, int, int], Any, list[dict[str, Any]], list[dict[str, str]], str]] = {}
_DECISIONS_CACHE: dict[tuple[Any, ...], tuple[tuple[int, int, int], list[Any], list[str]]] = {}
_EPIC_INGEST_CACHE: dict[tuple[Any, ...], tuple[Any, ...]] = {}
_MAX_STREAM_CACHE = 4096


def _viewer_cache_scope_key(
    repo_root: Path | str | None,
    viewer: Any,
    *,
    mount_id: str | None = None,
    backend_id: str | None = None,
    ref: Any = None,
) -> tuple[str, str, str, frozenset[str], str]:
    """Return canonical ``(repo_root, mount_id, backend_id, visible, clearance_hash)`` cache key prefix."""
    cs = _storage_spi()
    eff_root = str(Path(repo_root).expanduser().resolve()) if repo_root is not None else ""
    eff_backend = str(backend_id or (getattr(ref, "backend", None) if ref is not None else None) or cs.DEFAULT_BACKEND)
    eff_mount = str(mount_id or (getattr(ref, "mount", None) if ref is not None else None) or cs.DEFAULT_MOUNT)
    return (
        eff_root,
        eff_mount,
        eff_backend,
        frozenset(viewer.visible),
        str(viewer.viewer_clearance_hash),
    )

_SNAPSHOT_TLS = threading.local()
_SNAPSHOT_PATCH_LOCK = threading.RLock()
_SNAPSHOT_PATCH_DEPTH = 0
_SNAPSHOT_PATCH_ORIGS: dict[tuple[Any, str], Any] = {}


def _global_master_policy_sigs() -> tuple[Any, ...]:
    """Lightweight lstat signatures for global ``master_policy.yaml`` candidates and their parent dirs."""
    cands: list[Path] = []
    try:
        allow_env = bool(getattr(cns_config, "_master_policy_env_override_allowed", lambda: False)())
    except Exception:  # noqa: BLE001
        allow_env = False
    if allow_env:
        for env_key in ("CNS_MASTER_POLICY_PATH", "EOS_MASTER_POLICY_PATH"):
            raw = os.environ.get(env_key, "").strip()
            if raw:
                p = Path(raw).expanduser()
                cands.append(p.parent)
                cands.append(p)
    for env_home in ("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME"):
        raw = os.environ.get(env_home, "").strip()
        if raw:
            h = Path(raw).expanduser()
            cands.append(h)
            cands.append(h / "master_policy.yaml")
    try:
        home_p = Path.home()
        for dname in (".cns", ".eos"):
            hd = home_p / dname
            cands.append(hd)
            cands.append(hd / "master_policy.yaml")
    except Exception:  # noqa: BLE001
        pass
    seen: set[str] = set()
    out: list[Any] = []
    for p in cands:
        ps = str(p)
        if ps in seen:
            continue
        seen.add(ps)
        out.append((ps, _lstat_sig(p)))
    return tuple(out)


def _ancestor_epic_md_sigs(target_path: Path, stop_root: Path | None) -> tuple[Any, ...]:
    """Walk from ``target_path.parent`` up to ``stop_root`` recording enclosing ``EPIC.md`` lstat sigs."""
    scoped_memo = getattr(_SNAPSHOT_TLS, "cache", None)
    cur = target_path.parent
    memo_key = ("ancestor_epic_md_sigs", str(cur), str(stop_root) if stop_root is not None else "")
    if scoped_memo is not None and memo_key in scoped_memo:
        return scoped_memo[memo_key]
    stop_real = os.path.realpath(str(stop_root)) if stop_root is not None else ""
    sigs: list[Any] = []
    for _ in range(12):
        sigs.append((
            _lstat_sig(cur / "_cns" / "EPIC.md"),
            _lstat_sig(cur / "_eos" / "EPIC.md"),
            _lstat_sig(cur / "EPIC.md"),
        ))
        cur_real = os.path.realpath(str(cur))
        if stop_real and cur_real == stop_real:
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    out = tuple(sigs)
    if scoped_memo is not None:
        scoped_memo[memo_key] = out
    return out


def _repo_config_stat_sig(
    path: Path | None = None,
    repo_root: Path | None = None,
) -> Any:
    global_sig = _global_master_policy_sigs()
    if path is not None:
        p = Path(path)
        return (
            "path",
            _lstat_sig(p),
            _lstat_sig(p.parent / "cns_local_streams.yaml"),
            _lstat_sig(p.parent / "eos_local_streams.yaml"),
            _lstat_sig(p.parent.parent / ".cns-local" / "cns_local_streams.yaml"),
            _lstat_sig(p.parent.parent / ".cns-local" / "eos_local_streams.yaml"),
            _lstat_sig(p.parent.parent / ".eos-local" / "cns_local_streams.yaml"),
            _lstat_sig(p.parent.parent / ".eos-local" / "eos_local_streams.yaml"),
            _lstat_sig(p.parent.parent / ".cns-local" / "privacy_policy.yaml"),
            _lstat_sig(p.parent.parent / ".eos-local" / "privacy_policy.yaml"),
            global_sig,
        )
    if repo_root is not None:
        rr = Path(repo_root)
        return (
            "root",
            _lstat_sig(rr / "cns" / "cns_repo_config.yaml"),
            _lstat_sig(rr / "eos" / "cns_repo_config.yaml"),
            _lstat_sig(rr / "eos" / "eos_repo_config.yaml"),
            _lstat_sig(rr / "framework" / "cns_repo_config.yaml"),
            _lstat_sig(rr / "framework" / "eos_repo_config.yaml"),
            _lstat_sig(rr / "cns_repo_config.yaml"),
            _lstat_sig(rr / "cns" / "cns_local_streams.yaml"),
            _lstat_sig(rr / "eos" / "cns_local_streams.yaml"),
            _lstat_sig(rr / "eos" / "eos_local_streams.yaml"),
            _lstat_sig(rr / ".cns-local" / "cns_local_streams.yaml"),
            _lstat_sig(rr / ".cns-local" / "eos_local_streams.yaml"),
            _lstat_sig(rr / ".eos-local" / "cns_local_streams.yaml"),
            _lstat_sig(rr / ".eos-local" / "eos_local_streams.yaml"),
            _lstat_sig(rr / ".cns-local" / "privacy_policy.yaml"),
            _lstat_sig(rr / ".eos-local" / "privacy_policy.yaml"),
            global_sig,
        )
    return ("none", global_sig)


def _snapshot_viewer_key(viewer: Any) -> tuple[Any, ...]:
    cs = _storage_spi()
    eff = viewer if viewer is not None else cs.ViewerContext.local_cli()
    return (
        str(getattr(eff, "viewer_clearance_hash", "")),
        tuple(sorted(str(s) for s in (getattr(eff, "visible", ()) or ()))),
        bool(getattr(eff, "is_static_export", False)),
    )


def _snapshot_epic_key(ep: Any) -> tuple[str, str, str, str]:
    return (
        str(getattr(ep, "root", "")),
        str(getattr(ep, "work", "")),
        str(getattr(ep, "eos", "")),
        str(getattr(ep, "repo_root", "") or ""),
    )


def _snapshot_record_loaded_cards(
    local_cache: dict[Any, Any],
    ep: Any,
    viewer_key: tuple[Any, ...],
    cards: dict[str, Any],
    errors: list[str],
) -> None:
    ep_key = ("load_cards", _snapshot_epic_key(ep), viewer_key)
    local_cache[ep_key] = (dict(cards), list(errors))
    for card in cards.values():
        c_path = getattr(card, "path", None)
        if c_path is None:
            continue
        p_raw = str(c_path)
        local_cache[("parse_card", p_raw, viewer_key)] = card
        p_abs = os.path.abspath(p_raw)
        if p_abs != p_raw:
            local_cache[("parse_card", p_abs, viewer_key)] = card


@contextlib.contextmanager
def _snapshot_scoped_caches(
    epic_mod: Any,
) -> Iterator[None]:
    """Memoize repeated read-only config/module/root/mandate/epic/card lookups within one snapshot pass.

    Thread-safe via ``threading.local()``: concurrent threads keep isolated
    caches, disk-backed config lookups validate ``_stat_sig`` on every hit, and zero
    cross-call state survives after exiting the context manager.
    """
    global _SNAPSHOT_PATCH_DEPTH
    prev_cache = getattr(_SNAPSHOT_TLS, "cache", None)
    local_cache: dict[Any, Any] = {} if prev_cache is None else prev_cache
    _SNAPSHOT_TLS.cache = local_cache

    with _SNAPSHOT_PATCH_LOCK:
        if _SNAPSHOT_PATCH_DEPTH == 0:
            orig_load_repo_config = cns_config.load_repo_config
            orig_enabled_modules = cns_config.enabled_modules
            orig_module_hooks_by_name = cns_config.module_hooks_by_name
            orig_all_stages = cns_config.all_stages
            orig_all_ledger_stages = cns_config.all_ledger_stages
            _SNAPSHOT_PATCH_ORIGS[(cns_config, "load_repo_config")] = orig_load_repo_config
            _SNAPSHOT_PATCH_ORIGS[(cns_config, "enabled_modules")] = orig_enabled_modules
            _SNAPSHOT_PATCH_ORIGS[(cns_config, "module_hooks_by_name")] = orig_module_hooks_by_name
            _SNAPSHOT_PATCH_ORIGS[(cns_config, "all_stages")] = orig_all_stages
            _SNAPSHOT_PATCH_ORIGS[(cns_config, "all_ledger_stages")] = orig_all_ledger_stages

            def _cached_load_repo_config(
                path: Path | None = None,
                *,
                repo_root: Path | None = None,
            ) -> dict[str, Any]:
                c = getattr(_SNAPSHOT_TLS, "cache", None)
                if c is None:
                    return orig_load_repo_config(path, repo_root=repo_root)
                sig = _repo_config_stat_sig(path, repo_root)
                key = ("load_repo_config", str(path) if path is not None else "", str(repo_root) if repo_root is not None else "")
                hit = c.get(key)
                if hit is not None and hit[0] == sig:
                    return dict(hit[1])
                res = orig_load_repo_config(path, repo_root=repo_root)
                c[key] = (sig, res)
                return dict(res) if isinstance(res, dict) else res

            def _cached_enabled_modules(
                *,
                repo_root: Path | None = None,
                config: dict[str, Any] | None = None,
            ) -> list[str]:
                c = getattr(_SNAPSHOT_TLS, "cache", None)
                if c is None or config is not None:
                    return orig_enabled_modules(repo_root=repo_root, config=config)
                sig = _repo_config_stat_sig(None, repo_root)
                key = ("enabled_modules", str(repo_root) if repo_root is not None else "")
                hit = c.get(key)
                if hit is not None and hit[0] == sig:
                    return list(hit[1])
                res = orig_enabled_modules(repo_root=repo_root, config=config)
                c[key] = (sig, tuple(res))
                return list(res)

            def _cached_module_hooks_by_name(
                *,
                repo_root: Path | None = None,
                config: dict[str, Any] | None = None,
            ) -> list[tuple[str, Any]]:
                c = getattr(_SNAPSHOT_TLS, "cache", None)
                if c is None or config is not None:
                    return orig_module_hooks_by_name(repo_root=repo_root, config=config)
                sig = _repo_config_stat_sig(None, repo_root)
                key = ("module_hooks_by_name", str(repo_root) if repo_root is not None else "")
                hit = c.get(key)
                if hit is not None and hit[0] == sig:
                    return list(hit[1])
                res = orig_module_hooks_by_name(repo_root=repo_root, config=config)
                c[key] = (sig, tuple(res))
                return list(res)

            def _cached_all_stages(
                *,
                repo_root: Path | None = None,
                config: dict[str, Any] | None = None,
                include_local: bool = False,
                epic_root: Path | None = None,
            ) -> tuple[str, ...]:
                c = getattr(_SNAPSHOT_TLS, "cache", None)
                if c is None or config is not None or epic_root is not None:
                    return orig_all_stages(
                        repo_root=repo_root,
                        config=config,
                        include_local=include_local,
                        epic_root=epic_root,
                    )
                sig = _repo_config_stat_sig(None, repo_root)
                key = ("all_stages", str(repo_root) if repo_root is not None else "", bool(include_local))
                hit = c.get(key)
                if hit is not None and hit[0] == sig:
                    return hit[1]
                res = orig_all_stages(
                    repo_root=repo_root,
                    config=config,
                    include_local=include_local,
                    epic_root=epic_root,
                )
                c[key] = (sig, res)
                return res

            def _cached_all_ledger_stages(
                *,
                repo_root: Path | None = None,
                config: dict[str, Any] | None = None,
            ) -> frozenset[str]:
                c = getattr(_SNAPSHOT_TLS, "cache", None)
                if c is None or config is not None:
                    return orig_all_ledger_stages(repo_root=repo_root, config=config)
                sig = _repo_config_stat_sig(None, repo_root)
                key = ("all_ledger_stages", str(repo_root) if repo_root is not None else "")
                hit = c.get(key)
                if hit is not None and hit[0] == sig:
                    return hit[1]
                res = orig_all_ledger_stages(repo_root=repo_root, config=config)
                c[key] = (sig, res)
                return res

            cns_config.load_repo_config = _cached_load_repo_config  # type: ignore[assignment]
            cns_config.enabled_modules = _cached_enabled_modules  # type: ignore[assignment]
            cns_config.module_hooks_by_name = _cached_module_hooks_by_name  # type: ignore[assignment]
            cns_config.all_stages = _cached_all_stages  # type: ignore[assignment]
            cns_config.all_ledger_stages = _cached_all_ledger_stages  # type: ignore[assignment]

            if getattr(getattr(epic_mod, "find_repo_root", None), "__module__", "") in ("epic", "framework.epic"):
                orig_find_repo_root = epic_mod.find_repo_root
                _SNAPSHOT_PATCH_ORIGS[(epic_mod, "find_repo_root")] = orig_find_repo_root

                def _cached_find_repo_root(start: Path) -> Path | None:
                    c = getattr(_SNAPSHOT_TLS, "cache", None)
                    if c is None:
                        return orig_find_repo_root(start)
                    lookup = start.parent if (isinstance(start, Path) and start.suffix == ".md") else start
                    key = ("find_repo_root", str(lookup))
                    if key in c:
                        return c[key]
                    res = orig_find_repo_root(start)
                    c[key] = res
                    return res

                epic_mod.find_repo_root = _cached_find_repo_root

            if getattr(getattr(epic_mod, "parse_card", None), "__module__", "") in ("epic", "framework.epic"):
                orig_parse_card = epic_mod.parse_card
                _SNAPSHOT_PATCH_ORIGS[(epic_mod, "parse_card")] = orig_parse_card

                def _cached_parse_card(
                    path: Path,
                    *,
                    store: Any = None,
                    viewer: Any = None,
                    ref: Any = None,
                ) -> Any:
                    c = getattr(_SNAPSHOT_TLS, "cache", None)
                    if c is None or store is not None or ref is not None:
                        return orig_parse_card(path, store=store, viewer=viewer, ref=ref)
                    vkey = _snapshot_viewer_key(viewer)
                    p_raw = str(path)
                    k_raw = ("parse_card", p_raw, vkey)
                    if k_raw in c:
                        return c[k_raw]
                    p_abs = os.path.abspath(p_raw)
                    k_abs = ("parse_card", p_abs, vkey)
                    if p_abs != p_raw and k_abs in c:
                        return c[k_abs]
                    res = orig_parse_card(path, store=store, viewer=viewer, ref=ref)
                    c[k_raw] = res
                    if p_abs != p_raw:
                        c[k_abs] = res
                    return res

                epic_mod.parse_card = _cached_parse_card

            if getattr(getattr(epic_mod, "load_cards", None), "__module__", "") in ("epic", "framework.epic"):
                orig_load_cards = epic_mod.load_cards
                _SNAPSHOT_PATCH_ORIGS[(epic_mod, "load_cards")] = orig_load_cards

                def _cached_load_cards(
                    ep: Any,
                    *,
                    store: Any = None,
                    viewer: Any = None,
                    prefix: str | None = None,
                ) -> tuple[dict[str, Any], list[str]]:
                    c = getattr(_SNAPSHOT_TLS, "cache", None)
                    if c is None or store is not None or prefix is not None:
                        return orig_load_cards(ep, store=store, viewer=viewer, prefix=prefix)
                    vkey = _snapshot_viewer_key(viewer)
                    ep_key = ("load_cards", _snapshot_epic_key(ep), vkey)
                    hit = c.get(ep_key)
                    if hit is not None:
                        return dict(hit[0]), list(hit[1])
                    cards_res, errs_res = orig_load_cards(ep, store=store, viewer=viewer, prefix=prefix)
                    _snapshot_record_loaded_cards(c, ep, vkey, cards_res, errs_res)
                    return dict(cards_res), list(errs_res)

                epic_mod.load_cards = _cached_load_cards

            if _eos_mandates is not None:
                if getattr(getattr(_eos_mandates, "_resolve_primary_root", None), "__module__", "") == "cns_mandates":
                    orig_resolve_primary_root = _eos_mandates._resolve_primary_root
                    _SNAPSHOT_PATCH_ORIGS[(_eos_mandates, "_resolve_primary_root")] = orig_resolve_primary_root

                    def _cached_resolve_primary_root(repo_root: Path | str) -> Path:
                        c = getattr(_SNAPSHOT_TLS, "cache", None)
                        if c is None:
                            return orig_resolve_primary_root(repo_root)
                        key = ("resolve_primary_root", str(repo_root))
                        if key in c:
                            return c[key]
                        res = orig_resolve_primary_root(repo_root)
                        c[key] = res
                        return res

                    _eos_mandates._resolve_primary_root = _cached_resolve_primary_root  # type: ignore[assignment]

                if getattr(getattr(_eos_mandates, "_load_private_json_doc", None), "__module__", "") == "cns_mandates":
                    orig_load_priv_json = _eos_mandates._load_private_json_doc
                    _SNAPSHOT_PATCH_ORIGS[(_eos_mandates, "_load_private_json_doc")] = orig_load_priv_json

                    def _cached_load_priv_json(
                        r_root: Path,
                        rel_path: str,
                        default: dict[str, Any],
                    ) -> dict[str, Any]:
                        c = getattr(_SNAPSHOT_TLS, "cache", None)
                        if c is None:
                            return orig_load_priv_json(r_root, rel_path, default)
                        target = Path(r_root) / rel_path
                        sig = _stat_sig(target)
                        key = ("mandate_json", str(r_root), rel_path)
                        hit = c.get(key)
                        if hit is not None and hit[0] == sig:
                            return copy.deepcopy(hit[1])
                        res = orig_load_priv_json(r_root, rel_path, default)
                        c[key] = (sig, copy.deepcopy(res))
                        return copy.deepcopy(res)

                    _eos_mandates._load_private_json_doc = _cached_load_priv_json  # type: ignore[assignment]

        _SNAPSHOT_PATCH_DEPTH += 1
    try:
        yield
    finally:
        if prev_cache is None:
            _SNAPSHOT_TLS.cache = None
        else:
            _SNAPSHOT_TLS.cache = prev_cache
        with _SNAPSHOT_PATCH_LOCK:
            _SNAPSHOT_PATCH_DEPTH -= 1
            if _SNAPSHOT_PATCH_DEPTH == 0:
                for (mod_obj, attr_name), orig_fn in list(_SNAPSHOT_PATCH_ORIGS.items()):
                    setattr(mod_obj, attr_name, orig_fn)
                _SNAPSHOT_PATCH_ORIGS.clear()


def clear_caches() -> None:
    """Clear per-file in-memory stream caches (used in tests or forced rebuilds)."""
    with _STREAM_CACHE_LOCK:
        _TEXT_CACHE.clear()
        _SPEC_CACHE.clear()
        _CARD_CACHE.clear()
        _DECISIONS_CACHE.clear()
        _EPIC_INGEST_CACHE.clear()


def _stat_sig(path: Path) -> tuple[int, int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return None


def _lstat_sig(path: Path) -> tuple[int, int, int, int] | None:
    try:
        st = os.lstat(path)
        return (st.st_mode, st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def _root_sidecar_and_cfg_sig(root_path: Path, mount_id: str = "default") -> tuple[Any, ...]:
    sc_files = ["storage_scopes_default.json"]
    if mount_id and mount_id != "default":
        sc_files.append(f"storage_scopes_{mount_id}.json")
    sc_sigs: list[Any] = []
    for ldir in (".cns-local", ".eos-local"):
        ld_path = root_path / ldir
        sc_sigs.append(_lstat_sig(ld_path))
        for sc_name in sc_files:
            sc_sigs.append(_lstat_sig(ld_path / sc_name))
    return (_repo_config_stat_sig(None, root_path), tuple(sc_sigs))


def _epic_scope_env_sig(
    repo_root: Path | None,
    ep: Any = None,
    *,
    mount_id: str = "default",
    mount_root: Path | None = None,
    include_all_mounts: bool = False,
) -> tuple[Any, ...]:
    """Lightweight lstat signature covering sidecars (repo + mount roots), enclosing EPIC.md, and repo config."""
    scoped_memo = getattr(_SNAPSHOT_TLS, "cache", None)
    ep_eos = getattr(ep, "eos", None) if ep is not None else None
    tls_key = (
        "epic_scope_env_sig",
        str(repo_root) if repo_root is not None else "",
        str(ep_eos) if ep_eos is not None else "",
        str(mount_id or "default"),
        str(mount_root) if mount_root is not None else "",
        bool(include_all_mounts),
    )
    if scoped_memo is not None and tls_key in scoped_memo:
        return scoped_memo[tls_key]
    epic_md_sig = _lstat_sig(ep_eos / "EPIC.md") if ep_eos is not None else None
    if repo_root is None and mount_root is None:
        sig_out: tuple[Any, ...] = (epic_md_sig,)
    else:
        parts: list[Any] = [epic_md_sig]
        seen_roots: set[tuple[str, str]] = set()
        if repo_root is not None:
            rr = Path(repo_root)
            r_key = (str(rr), str(mount_id or "default"))
            seen_roots.add(r_key)
            parts.append(_root_sidecar_and_cfg_sig(rr, mount_id=mount_id))
        if mount_root is not None:
            mr = Path(mount_root)
            m_key = (str(mr), str(mount_id or "default"))
            if m_key not in seen_roots:
                seen_roots.add(m_key)
                parts.append(_root_sidecar_and_cfg_sig(mr, mount_id=mount_id))
        if include_all_mounts and repo_root is not None:
            try:
                cs = _storage_spi()
                reg = cs.StoreRegistry.for_repo(Path(repo_root))
                for mid in sorted(reg.list_mounts()):
                    if mid == cs.DEFAULT_MOUNT:
                        continue
                    prov = reg.get_provider(mid)
                    if not prov.capabilities().posix_path_backed:
                        continue
                    m_root = getattr(prov, "mount_root", None) or getattr(prov, "repo_root", None)
                    if m_root is not None:
                        mk = (str(m_root), str(mid))
                        if mk not in seen_roots:
                            seen_roots.add(mk)
                            parts.append((mid, _root_sidecar_and_cfg_sig(Path(m_root), mount_id=mid)))
            except Exception:  # noqa: BLE001 — fail closed by marking unreadable mount config in sig
                parts.append(("mount_probe_err", True))
        sig_out = tuple(parts)
    if scoped_memo is not None:
        scoped_memo[tls_key] = sig_out
    return sig_out


def _trim_cache(cache: dict[Any, Any]) -> None:
    while len(cache) >= _MAX_STREAM_CACHE:
        cache.pop(next(iter(cache)), None)


def normalize_et_to_utc(raw: Any, *, assume_et: bool = True) -> str:
    """Normalize an ET or ISO-8601 timestamp into ISO-8601 UTC (``YYYY-MM-DDTHH:MM:SSZ``)."""
    s = str(raw or "").strip()
    if not s:
        return ""

    # Already ISO-8601 with explicit Z or numeric offset
    iso_match = re.match(
        r"^(\d{4}-\d{2}-\d{2})[T\s](\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?)(Z|[+-]\d{2}:?\d{2})$",
        s,
        re.IGNORECASE,
    )
    if iso_match:
        iso_cand = f"{iso_match.group(1)}T{iso_match.group(2)}{'+00:00' if iso_match.group(3).upper() == 'Z' else iso_match.group(3)}"
        try:
            dt = datetime.fromisoformat(iso_cand)
            return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        except ValueError:
            pass

    # Explicit ET / EST / EDT or naive YYYY-MM-DD HH:MM[:SS]
    et_match = re.match(
        r"^(\d{4}-\d{2}-\d{2})[T\s](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*(ET|EST|EDT|UTC))?$",
        s,
        re.IGNORECASE,
    )
    if et_match:
        day_s = et_match.group(1)
        hh = int(et_match.group(2))
        mm = int(et_match.group(3))
        ss = int(et_match.group(4) or 0)
        tz_tok = (et_match.group(5) or "").upper()
        try:
            naive = datetime.strptime(f"{day_s} {hh:02d}:{mm:02d}:{ss:02d}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return ""
        if tz_tok == "UTC":
            dt = naive.replace(tzinfo=timezone.utc)
        elif tz_tok == "EST":
            dt = naive.replace(tzinfo=timezone(timedelta(hours=-5)))
        elif tz_tok == "EDT":
            dt = naive.replace(tzinfo=timezone(timedelta(hours=-4)))
        elif tz_tok == "ET" or assume_et:
            dt = naive.replace(tzinfo=ET_ZONE)
        else:
            dt = naive.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    # Date only YYYY-MM-DD
    d_match = re.match(r"^(\d{4}-\d{2}-\d{2})$", s)
    if d_match:
        try:
            naive = datetime.strptime(d_match.group(1), "%Y-%m-%d")
        except ValueError:
            return ""
        tz = ET_ZONE if assume_et else timezone.utc
        dt = naive.replace(tzinfo=tz)
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    # Owner Inbox ID OI-YYYYMMDD-HHMMSS-NNN
    oi_match = re.match(r"^OI-(\d{8})-(\d{6})-\d+$", s)
    if oi_match:
        try:
            naive = datetime.strptime(f"{oi_match.group(1)}-{oi_match.group(2)}", "%Y%m%d-%H%M%S")
            return naive.replace(tzinfo=ET_ZONE).astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        except ValueError:
            pass

    # Decision ID D-YYYYMMDD-NN
    dec_match = re.match(r"^D-(\d{4})(\d{2})(\d{2})-\d+$", s)
    if dec_match:
        try:
            naive = datetime.strptime(f"{dec_match.group(1)}-{dec_match.group(2)}-{dec_match.group(3)}", "%Y-%m-%d")
            return naive.replace(tzinfo=ET_ZONE).astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        except ValueError:
            pass

    return ""


_COMMENT_LINE_RE = re.compile(
    r"^\s*[-*]\s+(\d{4}-\d{2}-\d{2}[T\s]\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:ET|EST|EDT|UTC|Z))?)\s+\(@?([^)]+)\)\s*:\s*(.+?)\s*$"
)
_HISTORY_LINE_RE = re.compile(
    r"^\s*[-*]\s+(\d{4}-\d{2}-\d{2}[T\s]\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:ET|EST|EDT|UTC|Z))?)\s*(?:—|--|-|:)\s*(.+?)\s*$"
)
_HISTORY_ACTOR_RE = re.compile(
    r"(?:claimed|released|edited|reclaimed|approved|rejected|acked)\s+by\s+@?([A-Za-z0-9_.:/@-]+)",
    re.IGNORECASE,
)


def _extract_section_lines(body: str, heading: str) -> list[str]:
    lines = str(body or "").splitlines()
    pat = re.compile(rf"^##\s+{re.escape(heading)}\s*$", re.IGNORECASE)
    start = next((i for i, ln in enumerate(lines) if pat.match(ln.strip())), None)
    if start is None:
        return []
    out: list[str] = []
    for ln in lines[start + 1 :]:
        if re.match(r"^#{1,2}\s", ln):
            break
        out.append(ln)
    return out


def parse_card_comments(body: str) -> list[dict[str, Any]]:
    """Parse ``## Comments`` entries (``- YYYY-MM-DD HH:MM ET (@author): ...``) into structured dicts."""
    comments: list[dict[str, Any]] = []
    for ln in _extract_section_lines(body, "Comments"):
        m = _COMMENT_LINE_RE.match(ln)
        if not m:
            continue
        ts_raw = m.group(1).strip()
        author = m.group(2).strip().lstrip("@")
        text = m.group(3).strip()
        comments.append({
            "ts": ts_raw,
            "ts_utc": normalize_et_to_utc(ts_raw),
            "author": author,
            "text": text,
        })
    return comments


def _parse_card_history(body: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for ln in _extract_section_lines(body, "History"):
        m = _HISTORY_LINE_RE.match(ln)
        if not m:
            continue
        ts_raw = m.group(1).strip()
        note = m.group(2).strip()
        actor_m = _HISTORY_ACTOR_RE.search(note)
        actor = actor_m.group(1).strip().rstrip(".,;]") if actor_m else ""
        entries.append({
            "ts": ts_raw,
            "ts_utc": normalize_et_to_utc(ts_raw),
            "actor": actor,
            "text": note,
        })
    return entries


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "stream"


def _nonneg_int(val: Any) -> int:
    if isinstance(val, bool) or val is None:
        return 0
    try:
        num = int(val)
    except (TypeError, ValueError):
        return 0
    return num if num > 0 else 0


def _nonneg_float(val: Any) -> float:
    if isinstance(val, bool) or val is None:
        return 0.0
    try:
        num = float(val)
    except (TypeError, ValueError):
        return 0.0
    return num if (math.isfinite(num) and num > 0.0) else 0.0


def _parse_utc_epoch(ts_utc: str) -> float | None:
    s = str(ts_utc or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _rel_display(path: Path, repo_root: Path) -> str:
    # Fast zero-syscall string-prefix path when both paths share resolved repo_root
    p_str = str(path)
    r_str = str(repo_root)
    if p_str == r_str:
        return "."
    prefix = r_str if r_str.endswith(os.sep) else r_str + os.sep
    if p_str.startswith(prefix):
        rel = p_str[len(prefix):]
        return rel.replace("\\", "/") if os.sep == "\\" else rel
    try:
        return path.relative_to(repo_root).as_posix()
    except ValueError:
        pass
    try:
        return path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _dir_entries_sig(directory: Path, *, suffix: str = ".md") -> tuple[tuple[str, int, int, int], ...]:
    try:
        entries: list[tuple[str, int, int, int]] = []
        with os.scandir(directory) as it:
            for e in it:
                if suffix and not e.name.endswith(suffix):
                    continue
                try:
                    st = e.stat(follow_symlinks=False)
                    entries.append((e.name, st.st_mtime_ns, st.st_size, st.st_ino))
                except OSError:
                    continue
        entries.sort()
        return tuple(entries)
    except OSError:
        return ()


def _recursive_md_sig(directory: Path) -> tuple[tuple[str, int, int, int], ...]:
    if not directory.is_dir():
        return ()
    entries: list[tuple[str, int, int, int]] = []
    base_str = str(directory)
    for dirpath, dirnames, filenames in os.walk(directory, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fn in filenames:
            if not fn.endswith(".md"):
                continue
            full = os.path.join(dirpath, fn)
            try:
                st = os.lstat(full)
                rel = full[len(base_str) + 1:] if full.startswith(base_str + os.sep) else fn
                entries.append((rel, st.st_mtime_ns, st.st_size, st.st_ino))
            except OSError:
                continue
    entries.sort()
    return tuple(entries)


def _epic_fingerprint(ep_dir: Path, root: Path, today_str: str) -> tuple[Any, ...]:
    cns_dir = cns_config.resolve_epic_meta_dir(ep_dir)
    local_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")
    return (
        today_str,
        _dir_entries_sig(ep_dir),
        _dir_entries_sig(cns_dir / "work"),
        _recursive_md_sig(ep_dir / "specs"),
        _recursive_md_sig(ep_dir / "evidence"),
        _dir_entries_sig(cns_dir / "audit", suffix=""),
        _stat_sig(cns_dir / "EPIC.md"),
        _stat_sig(cns_dir / "DECISIONS.md"),
        _stat_sig(cns_dir / "STATE.md"),
        _stat_sig(cns_dir / "OWNER_INBOX.md"),
        _stat_sig(cns_dir / "INVENTORY.json"),
        _stat_sig(local_dir / "owner_inbox.md"),
        _stat_sig(local_dir / "decision_ledger.json"),
        _stat_sig(local_dir / "rollback_fence.json"),
    )


def _storage_spi() -> Any:
    """Lazy-load pure-stdlib ``cns_storage`` (+ default ``git_plain`` factory)."""
    try:
        import cns_storage as _cs
        import cns_storage_git as _csg  # noqa: F401
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs  # type: ignore[no-redef]
        from . import cns_storage_git as _csg  # type: ignore[no-redef,F401]
    return _cs


def _resolve_store_and_ref(
    path_or_ref: Path | Any,
    *,
    store: Any = None,
    repo_root: Path | None = None,
) -> tuple[Any, Any]:
    cs = _storage_spi()
    if isinstance(path_or_ref, cs.ObjRef):
        if store is not None:
            return store, path_or_ref
        eff_root = Path(repo_root).expanduser().resolve() if repo_root is not None else Path.cwd().resolve()
        reg = cs.StoreRegistry.for_repo(eff_root)
        return reg.provider_for(path_or_ref), path_or_ref

    path = Path(path_or_ref)
    if store is not None:
        caps = store.capabilities()
        mount_id = str(getattr(store, "mount_id", None) or cs.DEFAULT_MOUNT)
        backend_id = caps.backend_id
        base_root = (
            getattr(store, "mount_root", None)
            or getattr(store, "repo_root", None)
            or repo_root
        )
        if base_root is not None and path.is_absolute():
            try:
                rel_posix = path.resolve().relative_to(Path(base_root).resolve()).as_posix()
            except ValueError:
                rel_posix = path.as_posix().lstrip("/")
        else:
            rel_posix = path.as_posix().lstrip("/")
        return store, cs.ObjRef(backend=backend_id, mount=mount_id, logical_key=rel_posix)

    eff_root = _effective_root_for_path(path, repo_root)
    reg = cs.StoreRegistry.for_repo(eff_root)
    ref = reg.to_ref(path, repo_root=eff_root, for_write=False)
    return reg.get_provider(ref.mount), ref


def _effective_root_for_path(path: Path, repo_root: Path | None) -> Path:
    if repo_root is not None:
        eff_root = Path(repo_root).expanduser().resolve()
        try:
            if not path.expanduser().resolve().is_relative_to(eff_root):
                eff_root = path.parent.resolve()
        except OSError:
            eff_root = path.parent.resolve()
        return eff_root
    return path.parent.resolve()


def _safe_read_text_impl(
    path: Path | Any,
    max_bytes: int = MAX_EMBEDDED_MD_BYTES,
    *,
    store: Any = None,
    viewer: Any = None,
    repo_root: Path | None = None,
    strict_utf8: bool = False,
    skip_cache: bool = False,
) -> tuple[str, bool, str | None]:
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    is_ref = isinstance(path, cs.ObjRef)
    sig = _lstat_sig(Path(path)) if (not is_ref and store is None) else None
    viewer_cache_key: tuple[Any, ...] | None = None
    if sig is not None and not skip_cache:
        eff_cache_root = _effective_root_for_path(Path(path), repo_root)
        viewer_scope_key = _viewer_cache_scope_key(eff_cache_root, eff_viewer)
        env_sig = _epic_scope_env_sig(eff_cache_root, include_all_mounts=True)
        anc_sig = _ancestor_epic_md_sigs(Path(path), eff_cache_root)
        viewer_cache_key = (
            viewer_scope_key,
            str(Path(path).resolve()),
            max_bytes,
            strict_utf8,
            sig,
            env_sig,
            anc_sig,
        )
        with _STREAM_CACHE_LOCK:
            hit = _TEXT_CACHE.get(viewer_cache_key)
            if hit is not None and hit[0] == sig:
                return hit[1], hit[2], None

    raw: bytes
    truncated: bool
    read_scope_id: str | None = None
    try:
        provider, ref = _resolve_store_and_ref(path, store=store, repo_root=repo_root)
        # Read within the provider's max_artifact_bytes cap and slice locally for
        # bounded previews so truncated reads still return ``truncated=True``.
        res = provider.read(ref, viewer=eff_viewer, max_bytes=None)
        readable = cs.unwrap_readable(res)
        raw_sc = getattr(readable, "scope_id", None)
        if isinstance(raw_sc, str) and raw_sc.strip():
            read_scope_id = raw_sc.strip()
        raw = readable.as_bytes()
        truncated = len(raw) > max_bytes
        if truncated:
            raw = raw[:max_bytes]
    except cs.InvalidObjRefError:
        if is_ref or store is not None:
            raise
        eff_root = _effective_root_for_path(Path(path), repo_root)
        gp = cs.StoreRegistry.for_repo(eff_root).get_provider(cs.DEFAULT_MOUNT)
        if not hasattr(gp, "read_local_path_bounded"):
            raise
        raw, truncated = gp.read_local_path_bounded(path, viewer=eff_viewer, max_bytes=max_bytes)
    except cs.StorageError as exc:
        if isinstance(
            exc,
            (
                cs.ArtifactLockedError,
                cs.ArtifactRedactedError,
                cs.PathEscapeError,
                cs.ArtifactNotFoundError,
            ),
        ):
            raise
        if is_ref or store is not None or "exceeds max_bytes=" not in str(exc):
            raise
        eff_root = _effective_root_for_path(Path(path), repo_root)
        gp = cs.StoreRegistry.for_repo(eff_root).get_provider(cs.DEFAULT_MOUNT)
        if not hasattr(gp, "read_local_path_bounded"):
            raise
        raw, truncated = gp.read_local_path_bounded(path, viewer=eff_viewer, max_bytes=max_bytes)
    text = raw.decode("utf-8", errors="strict" if strict_utf8 else "replace")
    if truncated:
        text += "\n\n_(Truncated for site preview; open source file for full content.)_"
    if sig is not None and viewer_cache_key is not None and not skip_cache:
        with _STREAM_CACHE_LOCK:
            _trim_cache(_TEXT_CACHE)
            _TEXT_CACHE[viewer_cache_key] = (sig, text, truncated)
    return text, truncated, read_scope_id


def _safe_read_text(
    path: Path | Any,
    max_bytes: int = MAX_EMBEDDED_MD_BYTES,
    *,
    store: Any = None,
    viewer: Any = None,
    repo_root: Path | None = None,
    strict_utf8: bool = False,
) -> tuple[str, bool]:
    text, truncated, _scope_id = _safe_read_text_impl(
        path,
        max_bytes=max_bytes,
        store=store,
        viewer=viewer,
        repo_root=repo_root,
        strict_utf8=strict_utf8,
    )
    return text, truncated


def _safe_read_text_with_scope(
    path: Path | Any,
    max_bytes: int = MAX_EMBEDDED_MD_BYTES,
    *,
    store: Any = None,
    viewer: Any = None,
    repo_root: Path | None = None,
    strict_utf8: bool = False,
    skip_cache: bool = False,
) -> tuple[str, bool, str | None]:
    return _safe_read_text_impl(
        path,
        max_bytes=max_bytes,
        store=store,
        viewer=viewer,
        repo_root=repo_root,
        strict_utf8=strict_utf8,
        skip_cache=skip_cache,
    )


def _strip_md_inline(text: str) -> str:
    s = MD_LINK_RE.sub(r"\1", text)
    s = re.sub(r"[`*~]+", "", s)
    # Strip Markdown italic _word_ only at non-identifier boundaries, preserving snake_case / IDs like EPIC_001_P0V
    s = re.sub(r"(?<![A-Za-z0-9])_([^_\n]+)_(?![A-Za-z0-9])", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def _extract_title_and_headings(text: str, fallback: str) -> tuple[str, list[dict[str, Any]], str]:
    lines = text.splitlines()
    idx = 0
    if lines and lines[0].strip() == "---":
        idx = 1
        while idx < len(lines) and lines[idx].strip() != "---":
            idx += 1
        idx += 1
    title = fallback
    headings: list[dict[str, Any]] = []
    excerpt_lines: list[str] = []
    in_fence = False
    for line_no, raw in enumerate(lines[idx:], start=idx + 1):
        stripped = raw.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^(#{1,4})\s+(.+?)\s*$", raw)
        if m:
            level = len(m.group(1))
            clean = _strip_md_inline(m.group(2))
            if level == 1 and title == fallback:
                title = clean
            headings.append({"level": level, "text": clean, "line": line_no})
            continue
        if stripped and not stripped.startswith(("|", "---", "<!--")) and len(excerpt_lines) < 3:
            excerpt_lines.append(_strip_md_inline(stripped))
    excerpt = " ".join(excerpt_lines)[:260]
    return title, headings, excerpt


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            raw_fm = "\n".join(lines[1:i])
            body = "\n".join(lines[i + 1 :]).lstrip("\n")
            try:
                parsed = cns_config.yaml_safe_load(raw_fm) or {}
                if isinstance(parsed, dict):
                    return {str(k): v for k, v in parsed.items()}, body
            except yaml.YAMLError:
                return {}, body
            return {}, body
    return {}, text


def _split_table_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]
    cells: list[str] = []
    buf: list[str] = []
    escaped = False
    for ch in s:
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == "|":
            cells.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if escaped:
        buf.append("\\")
    cells.append("".join(buf).strip())
    return cells


def parse_markdown_tables(text: str) -> list[dict[str, Any]]:
    """Extract all GFM Markdown tables (with nearest section heading) from ``text``."""
    lines = text.splitlines()
    tables: list[dict[str, Any]] = []
    current_section = ""
    in_fence = False
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            i += 1
            continue
        if in_fence:
            i += 1
            continue
        hm = re.match(r"^#{1,4}\s+(.+?)\s*$", raw)
        if hm:
            current_section = _strip_md_inline(hm.group(1))
            i += 1
            continue
        if "|" in raw and i + 1 < len(lines) and TABLE_SEP_RE.match(lines[i + 1]):
            headers = [_strip_md_inline(h) for h in _split_table_row(raw)]
            i += 2
            rows: list[dict[str, str]] = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                if TABLE_SEP_RE.match(lines[i]):
                    i += 1
                    continue
                vals = _split_table_row(lines[i])
                row: dict[str, str] = {}
                for idx, h in enumerate(headers):
                    key = h or f"Col {idx + 1}"
                    row[key] = vals[idx] if idx < len(vals) else ""
                if any(v.strip() for v in row.values()):
                    rows.append(row)
                i += 1
            if headers and rows:
                tables.append({"section": current_section, "headers": headers, "rows": rows})
            continue
        i += 1
    return tables


def _infer_epic_category(epic_id: str, rel_path: str) -> str:
    upper_id = epic_id.upper()
    upper_path = rel_path.upper()
    if "_CRM" in upper_id or "/CRM/" in upper_path:
        return "crm"
    if "_IDE" in upper_id:
        return "ideas"
    if "_WCH" in upper_id:
        return "watchlist"
    if "_NOT" in upper_id:
        return "notes"
    if "_MKT" in upper_id:
        return "marketing"
    if "_TIM" in upper_id or "ADVISORY" in upper_path:
        return "advisory"
    return "epics"


AUTO_DISCOVER_PRUNE_DIRS = frozenset({"examples", "fixtures", "test_fixtures"})


def _is_nested_eos_or_git_project(directory: Path) -> bool:
    """Return True when ``directory`` is an independent nested Git or EOS project root."""
    try:
        git_entry = directory / ".git"
        if git_entry.is_symlink() or git_entry.exists():
            return True
    except OSError:
        return True
    return (
        (directory / "cns" / "cns_repo_config.yaml").is_file()
        or (directory / "eos" / "cns_repo_config.yaml").is_file()
        or (directory / "eos" / "eos_repo_config.yaml").is_file()
        or (directory / "framework" / "cns_repo_config.yaml").is_file()
    )


def _discover_epic_dirs(
    base_dir: Path,
    *,
    max_depth: int = 5,
    prune_nested_projects: bool = True,
) -> list[Path]:
    """Find all directories under ``base_dir`` containing ``_cns/EPIC.md`` or ``_eos/EPIC.md``."""
    found: list[Path] = []
    if not base_dir.is_dir():
        return found
    base_depth = len(base_dir.resolve().parts)
    for dirpath, dirnames, _filenames in os.walk(base_dir, followlinks=False):
        current = Path(dirpath)
        depth = len(current.resolve().parts) - base_depth
        is_epic_dir = (current / "_cns" / "EPIC.md").is_file() or (current / "_eos" / "EPIC.md").is_file()
        if is_epic_dir:
            found.append(current)
        if not is_epic_dir and depth >= max_depth:
            dirnames[:] = []
            continue
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in SKIP_DIRS:
                continue
            if is_epic_dir and (d in ("_cns", "_eos") or d in _cns_tree_index.OPERATIONAL_PRUNE_SUBTREES):
                continue
            child = current / d
            if child.is_symlink():
                continue
            if prune_nested_projects and (
                d in AUTO_DISCOVER_PRUNE_DIRS or _is_nested_eos_or_git_project(child)
            ):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
    return sorted(found, key=lambda p: p.as_posix())


def _is_custom_stream_storage_path(
    ep_dir: Path,
    repo_root: Path,
    *,
    resolved_bases: tuple[Path, ...] | None = None,
) -> bool:
    """Return True when ``ep_dir`` lives under dedicated custom-stream storage (``specs/STREAMS/`` or ``.eos-local/streams/``)."""
    try:
        resolved = ep_dir if ep_dir.is_absolute() else ep_dir.resolve()
        if resolved_bases is None:
            root = repo_root if repo_root.is_absolute() else repo_root.resolve()
            bases = (
                (root / "specs" / "STREAMS").resolve(),
                (root / ".cns-local" / "streams").resolve(),
                (root / ".eos-local" / "streams").resolve(),
            )
        else:
            bases = resolved_bases
    except OSError:
        return False
    for base in bases:
        try:
            if resolved.is_relative_to(base):
                return True
        except OSError:
            continue
    return False


def _collect_claimed_epic_dirs(configured_streams: list[dict[str, Any]], root: Path) -> set[Path]:
    """Return resolved epic directories explicitly claimed by single-epic or custom streams."""
    claimed: set[Path] = set()
    for s in configured_streams:
        kind = str(s.get("kind") or "")
        raw_path = str(s.get("path") or "").strip()
        if not raw_path:
            continue
        if kind in ("epic_stream", "cns_epics") or bool(s.get("custom")):
            try:
                target = (root / raw_path).resolve()
            except OSError:
                continue
            if not target.is_relative_to(root):
                continue
            if (target / "_cns" / "EPIC.md").is_file() or (target / "_eos" / "EPIC.md").is_file():
                claimed.add(target)
            elif target.is_dir():
                for ep_dir in _discover_epic_dirs(target, max_depth=4, prune_nested_projects=False):
                    claimed.add(ep_dir.resolve())
    return claimed


def _auto_discover_streams(
    repo_root: Path,
    *,
    exclude_dirs: set[Path] | None = None,
) -> list[dict[str, Any]]:
    """Zero-config stream discovery when ``cns_repo_config.yaml`` defines no streams."""
    streams: list[dict[str, Any]] = []
    epics = _discover_epic_dirs(repo_root, max_depth=5)
    excluded = {p.resolve() for p in (exclude_dirs or set())}

    grouped: dict[str, list[Path]] = collections.defaultdict(list)
    custom_bases = (
        (repo_root / "specs" / "STREAMS").resolve(),
        (repo_root / ".cns-local" / "streams").resolve(),
        (repo_root / ".eos-local" / "streams").resolve(),
    )
    try:
        import epic as _ep_bound_mod
        if hasattr(_ep_bound_mod, "_discover_bound_mount_epics"):
            seen_ep_set = {p.resolve() for p in epics}
            for _b_dir, _b_mid in _ep_bound_mod._discover_bound_mount_epics(repo_root):
                if _b_dir.resolve() not in seen_ep_set:
                    seen_ep_set.add(_b_dir.resolve())
                    epics.append(_b_dir.resolve())
    except Exception:  # noqa: BLE001
        pass
    for ep_dir in epics:
        resolved_ep = ep_dir.resolve()
        if resolved_ep in excluded or _is_custom_stream_storage_path(resolved_ep, repo_root, resolved_bases=custom_bases):
            continue
        rel = _rel_display(ep_dir, repo_root)
        cat = _infer_epic_category(ep_dir.name, rel)
        grouped[cat].append(ep_dir)

    if grouped["epics"]:
        streams.append({
            "id": "epics",
            "title": "Epics",
            "kind": "epics_list",
            "category": "epics",
            "paths": [_rel_display(p, repo_root) for p in grouped["epics"]],
            "private": False,
            "description": "Auto-discovered SwarmCNS build and research epics.",
        })

    cat_meta = [
        ("ideas", "Ideas Backlog", "Deferred ideas and future evaluations."),
        ("crm", "CRM", "Contacts, partners, investors, and outreach ledger."),
        ("watchlist", "Watchlist", "External tools, protocols, and standards watchlist."),
        ("notes", "Notes", "Living notes and structured registries."),
        ("advisory", "Advisory", "Advisory and strategic partner streams."),
        ("marketing", "Marketing", "Narrative, launch copy, and positioning streams."),
    ]
    for cat_key, title, desc in cat_meta:
        for idx, ep_dir in enumerate(grouped.get(cat_key, [])):
            rel = _rel_display(ep_dir, repo_root)
            is_priv = "founder-private" in rel.lower() or "private" in rel.lower()
            sid = cat_key if idx == 0 else f"{cat_key}-{idx + 1}"
            streams.append({
                "id": sid,
                "title": title if idx == 0 else f"{title} ({ep_dir.name})",
                "kind": "epic_stream",
                "category": cat_key,
                "path": rel,
                "private": is_priv,
                "description": desc,
            })

    # Discover common watchlist & notes Markdown files if not already captured
    watchlist_candidates = [
        "internal/notes/STANDARDS_AND_TECH_WATCHLIST.md",
        "notes/WATCHLIST.md",
        "WATCHLIST.md",
    ]
    for rel_w in watchlist_candidates:
        if (repo_root / rel_w).is_file():
            streams.append({
                "id": "tech-watchlist",
                "title": "Watchlist",
                "kind": "markdown_table",
                "category": "watchlist",
                "path": rel_w,
                "private": False,
                "description": "Tracked standards, tools, and protocols watchlist.",
            })
            break

    for rel_n in ("internal/notes", "notes"):
        note_dir = repo_root / rel_n
        if note_dir.is_dir() and any(note_dir.glob("*.md")):
            streams.append({
                "id": "repo-notes",
                "title": "Notes",
                "kind": "markdown_dir",
                "category": "notes",
                "path": rel_n,
                "private": False,
                "description": "Repository notes and reference ledgers.",
            })
            break

    return streams


def _build_spec_doc_cached(
    p: Path | Any,
    repo_root: Path,
    *,
    folder: str | None = None,
    is_master: bool = False,
    lite: bool = False,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any]:
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    is_ref = isinstance(p, cs.ObjRef)
    sig = _lstat_sig(Path(p)) if (not is_ref and store is None) else None
    key_base = p.uri if is_ref else str(Path(p).resolve())
    eff_spec_root = repo_root if is_ref else _effective_root_for_path(Path(p), repo_root)
    viewer_scope_key = _viewer_cache_scope_key(eff_spec_root, eff_viewer, ref=p if is_ref else None)
    spec_env_sig = (
        (
            _epic_scope_env_sig(eff_spec_root, include_all_mounts=True),
            _ancestor_epic_md_sigs(Path(p), eff_spec_root),
        )
        if sig is not None
        else None
    )
    viewer_cache_key = (viewer_scope_key, key_base, sig, spec_env_sig)
    cached_doc: dict[str, Any] | None = None
    if sig is not None:
        with _STREAM_CACHE_LOCK:
            hit = _SPEC_CACHE.get(viewer_cache_key)
            if hit is not None and hit[0] == sig:
                cached_doc = hit[1]
    if cached_doc is None:
        text, truncated = _safe_read_text(p, store=store, viewer=eff_viewer, repo_root=repo_root)
        stem = Path(p.logical_key).stem if is_ref else Path(p).stem
        rel_disp = p.logical_key if is_ref else _rel_display(Path(p), repo_root)
        title, headings, excerpt = _extract_title_and_headings(text, stem)
        cached_doc = {
            "id": stem,
            "title": title,
            "path": key_base,
            "rel_path": rel_disp,
            "headings": headings,
            "excerpt": excerpt,
            "markdown": text,
            "truncated": truncated,
            "is_master": is_master,
        }
        if folder:
            cached_doc["folder"] = folder
        if sig is not None:
            with _STREAM_CACHE_LOCK:
                _trim_cache(_SPEC_CACHE)
                _SPEC_CACHE[viewer_cache_key] = (sig, cached_doc)
    doc = dict(cached_doc)
    doc["is_master"] = is_master
    if folder:
        doc["folder"] = folder
    if lite:
        doc.pop("markdown", None)
    return doc


def _find_epic_specs(
    epic_root: Path,
    repo_root: Path,
    *,
    lite: bool = False,
    viewer: Any = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    master_doc: dict[str, Any] | None = None
    specs: list[dict[str, Any]] = []

    top_mds = sorted(
        p for p in epic_root.glob("*.md")
        if p.is_file() and not p.is_symlink()
    )
    for p in top_mds:
        upper = p.name.upper()
        is_master = ("MASTER_ORCHESTRATION" in upper or "INDEX" in upper or len(top_mds) == 1)
        try:
            doc = _build_spec_doc_cached(p, repo_root, is_master=is_master, lite=lite, viewer=eff_viewer)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            continue
        if master_doc is None and doc["is_master"]:
            master_doc = doc
        else:
            specs.append(doc)

    spec_subdirs = ("specs",) if lite else ("specs", "evidence")
    for subdir_name in spec_subdirs:
        sub = epic_root / subdir_name
        if not sub.is_dir() or sub.is_symlink():
            continue
        _md_files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(sub, topdown=True, followlinks=False):
            cur = Path(dirpath)
            if cur.is_symlink():
                dirnames[:] = []
                continue
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in SKIP_DIRS
                and (not lite or d not in _cns_tree_index.OPERATIONAL_PRUNE_SUBTREES)
                and not (cur / d).is_symlink()
            ]
            for fn in sorted(filenames):
                if fn.endswith(".md"):
                    _md_files.append(cur / fn)
        for p in sorted(_md_files):
            if not p.is_file() or p.is_symlink():
                continue
            try:
                specs.append(
                    _build_spec_doc_cached(
                        p, repo_root, folder=subdir_name, is_master=False, lite=lite, viewer=eff_viewer
                    )
                )
            except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
                continue

    return master_doc, specs


def _extract_last_checkpoint(
    state_path: Path,
    *,
    repo_root: Path | None = None,
    viewer: Any = None,
) -> str | None:
    if not state_path.is_file():
        return None
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    try:
        text, _ = _safe_read_text(state_path, viewer=eff_viewer, repo_root=repo_root)
    except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
        return None
    m = re.search(r"Last checkpoint:\s*\*\*([^*]+)\*\*", text)
    return m.group(1).strip() if m else None


def _card_rel_display(card: Any, repo_root: Path) -> str:
    """Return repo-relative POSIX display path for a card, falling back to ``card.ref.logical_key``."""
    c_path = getattr(card, "path", None)
    if c_path is not None:
        return _rel_display(c_path, repo_root)
    c_ref = getattr(card, "ref", None)
    lkey = getattr(c_ref, "logical_key", None) if c_ref is not None else None
    if lkey:
        return str(lkey).lstrip("/")
    return ""


def _load_cards_cached(
    ep: Any,
    epic_mod: Any,
    *,
    store: Any = None,
    viewer: Any = None,
) -> tuple[dict[str, Any], list[str], dict[str, tuple[list[dict[str, Any]], list[dict[str, str]], str]]]:
    """Load epic cards using per-file ``(mtime_ns, size, ino)`` + viewer cache when standard ``epic`` parser is used."""
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    eff_store = store
    ep_repo_root = getattr(ep, "repo_root", None)
    eff_rr_res: Path | None = None
    pre_reg: Any = None
    pre_mounts: list[str] = []
    pre_store: Any = None
    pre_caps: Any = None
    cand_ref_prefix: str | None = None
    if eff_store is None and hasattr(epic_mod, "_card_from_read_result"):
        try:
            eff_rr = ep_repo_root
            if eff_rr is None and hasattr(epic_mod, "find_repo_root"):
                eff_rr = epic_mod.find_repo_root(ep.root)
            if eff_rr is not None:
                eff_rr_res = Path(eff_rr).expanduser().resolve()
                _sc_reg = getattr(_SNAPSHOT_TLS, "cache", None)
                _reg_key = ("store_registry", str(eff_rr_res))
                if _sc_reg is not None and _reg_key in _sc_reg:
                    pre_reg = _sc_reg[_reg_key]
                else:
                    pre_reg = cs.StoreRegistry.for_repo(eff_rr_res)
                    if _sc_reg is not None:
                        _sc_reg[_reg_key] = pre_reg
                pre_mounts = list(pre_reg.list_mounts())
                if len(pre_mounts) == 1 and pre_mounts[0] == cs.DEFAULT_MOUNT:
                    pre_store = pre_reg.get_provider(cs.DEFAULT_MOUNT)
                else:
                    cand_ref = pre_reg.to_ref(ep.work, repo_root=eff_rr_res, for_write=False)
                    pre_store = pre_reg.get_provider(cand_ref.mount)
                    cand_lk = str(getattr(cand_ref, "logical_key", "") or "").strip("/")
                    if cand_lk:
                        cand_ref_prefix = cand_lk
                    m_reg_c = pre_reg.get_mount(cand_ref.mount)
                    _in_place_posix_c = (
                        pre_store.capabilities().posix_path_backed
                        and m_reg_c.root_path is not None
                        and ep.work.is_dir()
                        and ep.work.expanduser().resolve().is_relative_to(m_reg_c.root_path.expanduser().resolve())
                    )
                    if cand_ref.mount != cs.DEFAULT_MOUNT and not _in_place_posix_c:
                        eff_store = pre_store
                        if viewer is None:
                            eff_viewer = cs.ViewerContext.create(
                                eff_viewer.viewer_id,
                                visible=frozenset(eff_viewer.visible) | {m_reg_c.default_scope},
                            )
                pre_caps = pre_store.capabilities()
                if not pre_caps.posix_path_backed:
                    eff_store = pre_store
        except Exception:  # noqa: BLE001 — fall back to per-card resolution on non-standard roots
            pre_store = None
            pre_caps = None
    _lc_fn = _SNAPSHOT_PATCH_ORIGS.get((epic_mod, "load_cards"), getattr(epic_mod, "load_cards", None))
    _pc_fn = _SNAPSHOT_PATCH_ORIGS.get((epic_mod, "parse_card"), getattr(epic_mod, "parse_card", None))
    can_cache = (
        eff_store is None
        and getattr(_lc_fn, "__module__", "") in ("epic", "framework.epic")
        and getattr(_pc_fn, "__module__", "") in ("epic", "framework.epic")
    )
    extras: dict[str, tuple[list[dict[str, Any]], list[dict[str, str]], str]] = {}
    if not can_cache:
        if eff_store is not None:
            pref_candidates: list[str] = []
            if cand_ref_prefix:
                pref_candidates.append(cand_ref_prefix)
                if cand_ref_prefix.endswith("/_cns/work"):
                    pref_candidates.append(cand_ref_prefix[: -len("/_cns/work")] + "/_eos/work")
                elif cand_ref_prefix == "_cns/work":
                    pref_candidates.append("_eos/work")
            if not pref_candidates and eff_rr_res is not None:
                try:
                    ep_rel = ep.root.resolve().relative_to(eff_rr_res).as_posix().rstrip("/")
                    if ep_rel:
                        pref_candidates.extend([f"{ep_rel}/_cns/work", f"{ep_rel}/_eos/work"])
                except ValueError:
                    pass
            if pref_candidates:
                cards = {}
                errs = []
                for pref in pref_candidates:
                    c_try, e_try = epic_mod.load_cards(ep, store=eff_store, viewer=eff_viewer, prefix=pref)
                    if c_try or e_try:
                        cards, errs = c_try, e_try
                        break
            else:
                cards, errs = epic_mod.load_cards(ep, store=eff_store, viewer=eff_viewer)
        else:
            try:
                cards, errs = epic_mod.load_cards(ep, viewer=eff_viewer)
            except TypeError:
                cards, errs = epic_mod.load_cards(ep)
        for cid, card in cards.items():
            if not card.error and getattr(card, "read_state", "readable") == "readable":
                comments = parse_card_comments(card.body)
                history = _parse_card_history(card.body)
                read_target = card.ref if (eff_store is not None and card.ref is not None) else card.path
                if read_target is not None:
                    full_md, _ = _safe_read_text(
                        read_target,
                        store=eff_store,
                        viewer=eff_viewer,
                        repo_root=ep_repo_root,
                    )
                else:
                    full_md = ""
                extras[cid] = (comments, history, full_md)
        return cards, errs, extras

    errors: list[str] = []
    cards = {}
    if not ep.work.is_dir():
        return cards, errors, extras

    viewer_scope_key = _viewer_cache_scope_key(ep_repo_root, eff_viewer)
    eff_mount_id = str(getattr(pre_store, "mount_id", None) or cs.DEFAULT_MOUNT)
    eff_mount_root = (
        getattr(pre_store, "mount_root", None) or getattr(pre_store, "repo_root", None)
        if pre_store is not None
        else None
    )
    env_sig = _epic_scope_env_sig(
        eff_rr_res or ep_repo_root,
        ep,
        mount_id=eff_mount_id,
        mount_root=eff_mount_root,
    )
    fast_store: Any = None
    fast_backend: str = ""
    fast_mount: str = ""
    fast_work_prefix: str = ""
    if (
        pre_store is not None
        and pre_caps is not None
        and pre_caps.posix_path_backed
        and eff_rr_res is not None
        and len(pre_mounts) == 1
        and pre_mounts[0] == cs.DEFAULT_MOUNT
        and getattr(epic_mod, "_storage_spi", lambda: None)() is cs
    ):
        try:
            ep_work_res = ep.work.resolve()
            if (
                not ep.work.is_symlink()
                and not ep.eos.is_symlink()
                and not ep.root.is_symlink()
                and ep_work_res.is_relative_to(eff_rr_res)
            ):
                fast_store = pre_store
                fast_backend = pre_caps.backend_id
                fast_mount = pre_store.mount_id
                fast_work_prefix = ep_work_res.relative_to(eff_rr_res).as_posix().rstrip("/")
        except Exception:  # noqa: BLE001 — fall back to per-card resolution on non-standard roots
            fast_store = None
    for path in sorted(ep.work.glob("*.md"), key=lambda p: epic_mod.natural_key(p.stem)):
        sig = _lstat_sig(path)
        path_key = str(path) if path.is_absolute() else str(path.resolve())
        viewer_card_key = (viewer_scope_key, path_key, sig, env_sig)
        cached_entry = None
        if sig is not None:
            with _STREAM_CACHE_LOCK:
                hit = _CARD_CACHE.get(viewer_card_key)
                if hit is not None and hit[0] == sig:
                    cached_entry = hit
        if cached_entry is not None:
            _, card, comments, history, full_md = cached_entry
        else:
            card = None
            full_md = ""
            if fast_store is not None and not path.is_symlink():
                rel_key = f"{fast_work_prefix}/{path.name}" if fast_work_prefix else path.name
                try:
                    card_ref = cs.ObjRef(backend=fast_backend, mount=fast_mount, logical_key=rel_key)
                    read_res = fast_store.read(card_ref, viewer=eff_viewer, max_bytes=None)
                    card = epic_mod._card_from_read_result(read_res, path=path)
                    if (
                        not card.error
                        and getattr(card, "read_state", "readable") == "readable"
                        and isinstance(read_res, cs.Readable)
                    ):
                        comments = parse_card_comments(card.body)
                        history = _parse_card_history(card.body)
                        raw_bytes = read_res.as_bytes()
                        if len(raw_bytes) > MAX_EMBEDDED_MD_BYTES:
                            raw_bytes = raw_bytes[:MAX_EMBEDDED_MD_BYTES]
                        full_md = raw_bytes.decode("utf-8", errors="replace")
                    else:
                        comments = []
                        history = []
                        full_md = ""
                except (cs.InvalidObjRefError, cs.PathEscapeError, cs.StorageError):
                    card = None
            if card is None:
                card = epic_mod.parse_card(path, viewer=eff_viewer)
                if not card.error and getattr(card, "read_state", "readable") == "readable":
                    comments = parse_card_comments(card.body)
                    history = _parse_card_history(card.body)
                    full_md, _ = _safe_read_text(path, viewer=eff_viewer, repo_root=ep_repo_root)
                else:
                    comments = []
                    history = []
                    full_md = ""
            if sig is not None and getattr(card, "read_state", "readable") == "readable":
                with _STREAM_CACHE_LOCK:
                    _trim_cache(_CARD_CACHE)
                    _CARD_CACHE[viewer_card_key] = (sig, card, comments, history, full_md)
        if card.id in cards:
            errors.append(f"duplicate card id {card.id}: {path.name} and {cards[card.id].path.name}")
            continue
        cards[card.id] = card
        if not card.error and getattr(card, "read_state", "readable") == "readable":
            extras[card.id] = (comments, history, full_md)
    if getattr(getattr(epic_mod, "card_sort_key", None), "__module__", "") in ("epic", "framework.epic"):
        eff_stages = epic_mod._effective_stages(None)
        stage_rank = {st: idx for idx, st in enumerate(eff_stages)}
        n_stages = len(eff_stages)
        sorted_cards = dict(
            sorted(
                cards.items(),
                key=lambda kv: (
                    stage_rank.get(
                        kv[1].stage if kv[1].stage in stage_rank else kv[0].split("-", 1)[0],
                        n_stages,
                    ),
                    epic_mod.natural_key(kv[0]),
                ),
            )
        )
    else:
        sorted_cards = dict(sorted(cards.items(), key=lambda kv: epic_mod.card_sort_key(kv[0], kv[1].stage)))
    snap_cache = getattr(_SNAPSHOT_TLS, "cache", None)
    if snap_cache is not None and eff_store is None:
        _snapshot_record_loaded_cards(
            snap_cache,
            ep,
            _snapshot_viewer_key(eff_viewer),
            sorted_cards,
            errors,
        )
    return sorted_cards, errors, extras


def _load_decisions_cached(
    ep: Any,
    epic_mod: Any,
    *,
    store: Any = None,
    viewer: Any = None,
) -> tuple[list[Any], list[str]]:
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    eff_store = store
    ep_repo_root = getattr(ep, "repo_root", None)
    eff_rr_res: Path | None = None
    eff_mount_id = cs.DEFAULT_MOUNT
    eff_mount_root: Path | None = None
    if eff_store is None:
        try:
            eff_rr = ep_repo_root
            if eff_rr is None and hasattr(epic_mod, "find_repo_root"):
                eff_rr = epic_mod.find_repo_root(ep.root)
            if eff_rr is not None:
                eff_rr_res = Path(eff_rr).expanduser().resolve()
                _sc_reg = getattr(_SNAPSHOT_TLS, "cache", None)
                _reg_key = ("store_registry", str(eff_rr_res))
                if _sc_reg is not None and _reg_key in _sc_reg:
                    pre_reg = _sc_reg[_reg_key]
                else:
                    pre_reg = cs.StoreRegistry.for_repo(eff_rr_res)
                    if _sc_reg is not None:
                        _sc_reg[_reg_key] = pre_reg
                pre_mounts = list(pre_reg.list_mounts())
                if len(pre_mounts) == 1 and pre_mounts[0] == cs.DEFAULT_MOUNT:
                    pre_store = pre_reg.get_provider(cs.DEFAULT_MOUNT)
                else:
                    cand_ref = pre_reg.to_ref(ep.eos / "DECISIONS.md", repo_root=eff_rr_res, for_write=False)
                    pre_store = pre_reg.get_provider(cand_ref.mount)
                eff_mount_id = str(getattr(pre_store, "mount_id", None) or cs.DEFAULT_MOUNT)
                eff_mount_root = getattr(pre_store, "mount_root", None) or getattr(pre_store, "repo_root", None)
                if not pre_store.capabilities().posix_path_backed:
                    eff_store = pre_store
        except Exception:  # noqa: BLE001 — fall back to standard load_decisions on non-standard roots
            eff_store = None
    if eff_store is not None:
        return epic_mod.load_decisions(ep, store=eff_store, viewer=eff_viewer)
    can_cache = getattr(getattr(epic_mod, "load_decisions", None), "__module__", "") in (
        "epic",
        "framework.epic",
    )
    dec_path = ep.eos / "DECISIONS.md"
    if not can_cache:
        try:
            return epic_mod.load_decisions(ep, viewer=eff_viewer)
        except TypeError:
            return epic_mod.load_decisions(ep)
    sig = _lstat_sig(dec_path)
    viewer_scope_key = _viewer_cache_scope_key(ep_repo_root, eff_viewer)
    env_sig = _epic_scope_env_sig(
        eff_rr_res or ep_repo_root,
        ep,
        mount_id=eff_mount_id,
        mount_root=eff_mount_root,
    )
    viewer_dec_key = (viewer_scope_key, str(dec_path.resolve()), sig, env_sig)
    if sig is not None:
        with _STREAM_CACHE_LOCK:
            hit = _DECISIONS_CACHE.get(viewer_dec_key)
            if hit is not None and hit[0] == sig:
                return list(hit[1]), list(hit[2])
    decisions, dec_errs = epic_mod.load_decisions(ep, viewer=eff_viewer)
    if sig is not None:
        with _STREAM_CACHE_LOCK:
            _trim_cache(_DECISIONS_CACHE)
            _DECISIONS_CACHE[viewer_dec_key] = (sig, list(decisions), list(dec_errs))
    return decisions, dec_errs


_EVIDENCE_LABEL_RE = re.compile(
    r"^(?:rule|findings|spec|doc|report|test|file|deck|migration|log|artifact|proof|commit|pr|issue|url):",
    re.IGNORECASE,
)


def _is_gitignored(repo_root: Path, rel_path: str) -> bool:
    """Return True if ``rel_path`` is matched by ``.gitignore`` inside ``repo_root``."""
    import subprocess

    try:
        try:
            import cns_worktree as _cns_wt
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
    except ImportError:
        _cns_wt = None
    if _cns_wt is not None:
        try:
            if _cns_wt.resolve_git_common_dir(repo_root) is None:
                return False
        except Exception:
            return False

    try:
        res = subprocess.run(
            ["git", "-C", str(repo_root), "check-ignore", "-q", "--", rel_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def _batch_gitignored(repo_root: Path, rel_paths: list[str]) -> set[str]:
    """Return the subset of ``rel_paths`` matched by ``.gitignore`` in a single git invocation."""
    import subprocess

    unique = list(dict.fromkeys(p for p in rel_paths if p))
    if not unique:
        return set()
    try:
        try:
            import cns_worktree as _cns_wt
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
    except ImportError:
        _cns_wt = None
    if _cns_wt is not None:
        try:
            if _cns_wt.resolve_git_common_dir(repo_root) is None:
                return set()
        except Exception:
            return set()
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_root), "check-ignore", "--stdin", "-z"],
            input=b"\0".join(p.encode("utf-8") for p in unique) + b"\0",
            capture_output=True,
            timeout=10,
            check=False,
        )
        if res.returncode not in (0, 1):
            return set()
        return {tok.decode("utf-8", errors="replace") for tok in res.stdout.split(b"\0") if tok}
    except Exception:
        return set()


def _is_epic_closed(epic_obj: Any) -> bool:
    """Return True when ``EPIC.md`` explicitly marks the epic ``complete`` or ``superseded``."""
    try:
        epic_md = epic_obj.eos / "EPIC.md"
        if not epic_md.is_file():
            return False
        head, _ = _safe_read_text(epic_md, max_bytes=2048, repo_root=getattr(epic_obj, "repo_root", None))
        return re.search(r"(?m)^status\s*:\s*['\"]?(complete|superseded)['\"]?\s*$", head) is not None
    except Exception:  # noqa: BLE001
        return False


_VERIFY_RECEIPT_NAME_RE = re.compile(r"^verify-.+\.log$", re.IGNORECASE)


def _evidence_candidate_token(raw_ref: Any) -> str | None:
    """Extract normalized repo/epic-relative file token from an evidence entry, or None."""
    raw = str(raw_ref or "").strip()
    if not raw or raw.startswith(("http://", "https://")):
        return None
    token = raw.split(" ", 1)[0].split("#", 1)[0].strip("`[]()")
    if _EVIDENCE_LABEL_RE.match(token):
        prefix, rest = token.split(":", 1)
        if prefix.lower() in ("commit", "pr", "issue", "url"):
            return None
        token = rest.strip()
    if not token or (
        "/" not in token
        and not token.endswith((".md", ".json", ".py", ".txt", ".html", ".csv", ".yaml", ".yml", ".log"))
    ):
        return None
    return token


def _is_epic_meta_private(epic_meta: Any) -> bool:
    """Return True if EPIC.md front matter declares ``private``/``is_private``/``local_private`` truthy or local-private visibility."""
    if not isinstance(epic_meta, dict):
        return False
    for key in ("private", "is_private", "local_private"):
        raw_priv = epic_meta.get(key)
        if raw_priv is True or (
            not isinstance(raw_priv, bool)
            and str(raw_priv or "").strip().lower() in ("true", "yes", "1")
        ):
            return True
    raw_vis = epic_meta.get("visibility")
    if raw_vis is True:
        return True
    return str(raw_vis or "").strip().lower() in ("private", "local_private", "true", "yes", "1")


def _card_matches_private_policy(
    card: Any,
    policy: dict[str, Any] | None,
    repo_root: Path,
    *,
    cns_priv_mod: Any = None,
) -> bool:
    """Route card-level privacy checks through ``cns_privacy.card_matches_private_policy``."""
    if cns_priv_mod is None:
        import cns_privacy as cns_priv_mod
    return bool(
        cns_priv_mod.card_matches_private_policy(
            visibility=card.opt("visibility"),
            stream_id=card.opt("stream"),
            tags=card.lst("tags"),
            card_meta=getattr(card, "meta", None),
            policy=policy,
            repo_root=repo_root,
        )
    )


def _normalize_sidecar_key(raw_key: Any) -> str | None:
    """Normalize a sidecar relative path key, returning ``None`` for empty or ``..`` traversal keys."""
    if not isinstance(raw_key, str):
        return None
    norm = raw_key.replace("\\", "/").strip("/")
    if not norm or norm == ".":
        return None
    parts = norm.split("/")
    if any(p == ".." for p in parts):
        return None
    clean_parts = [p for p in parts if p and p != "."]
    if not clean_parts:
        return None
    return "/".join(clean_parts)


def _normalize_sidecar_scope_map(
    raw_map: Mapping[str, Any] | None,
    cs_git_mod: Any,
) -> dict[str, str]:
    """Normalize sidecar keys via ``replace('\\\\', '/').strip('/')``, skip invalid/traversal keys, and merge duplicates preserving ``_SCOPE_CONFLICT``."""
    if not raw_map:
        return {}
    out: dict[str, str] = {}
    for raw_k, raw_v in raw_map.items():
        norm_k = _normalize_sidecar_key(raw_k)
        if not norm_k:
            continue
        try:
            norm_v = _norm_scope_preserving_conflict(raw_v, cs_git_mod)
        except Exception:  # noqa: BLE001 — invalid sidecar scope value fails closed
            norm_v = cs_git_mod._SCOPE_CONFLICT
        prev = out.get(norm_k)
        out[norm_k] = cs_git_mod._clamp_boundary_scope(prev, norm_v) if prev is not None else norm_v
    return out


def _load_sidecar_scope_map(repo_root: Path) -> dict[str, str]:
    """Load and monotonically merge default + configured POSIX sub-mount sidecar scope maps.

    Detects symlinked/non-directory state dirs and symlinked/non-regular/corrupt
    sidecar files via ``os.lstat`` and raises ``StorageError`` / ``PathEscapeError``
    rather than failing open to ``{}``. Normalizes sidecar keys via ``replace('\\\\', '/').strip('/')``,
    skips empty/``..`` traversal keys, and merges duplicate normalized keys via
    ``_clamp_boundary_scope`` preserving ``_SCOPE_CONFLICT``.
    """
    import cns_storage_git as _cs_git

    cs = _storage_spi()
    repo_real = Path(os.path.realpath(str(repo_root)))
    targets: list[tuple[Path, str, str]] = [(repo_root, "", cs.DEFAULT_MOUNT)]
    try:
        reg = cs.StoreRegistry.for_repo(repo_root)
        for mid in sorted(reg.list_mounts()):
            if mid == cs.DEFAULT_MOUNT:
                continue
            prov = reg.get_provider(mid)
            if not prov.capabilities().posix_path_backed:
                continue
            m_root = getattr(prov, "mount_root", None) or getattr(prov, "repo_root", None)
            if m_root is None:
                continue
            m_real = Path(os.path.realpath(str(m_root)))
            if m_real == repo_real:
                targets.append((Path(m_root), "", mid))
            elif m_real.is_relative_to(repo_real):
                m_rel = m_real.relative_to(repo_real).as_posix().strip("/")
                targets.append((Path(m_root), m_rel, mid))
    except Exception:  # noqa: BLE001 — fail closed on unreadable mount config
        raise _cs_git.StorageError(f"Failed to resolve storage mounts for sidecar scan in {repo_root}")

    merged: dict[str, str] = {}
    for base_root, prefix, mount_id in targets:
        sc_names = (
            ("storage_scopes_default.json",)
            if mount_id == cs.DEFAULT_MOUNT
            else ("storage_scopes_default.json", f"storage_scopes_{mount_id}.json")
        )
        has_any = False
        for dir_name in (".cns-local", ".eos-local"):
            d_path = base_root / dir_name
            try:
                st_d = os.lstat(str(d_path))
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise _cs_git.StorageError(f"Failed to stat {dir_name}: {exc}") from exc
            if stat.S_ISLNK(st_d.st_mode):
                raise _cs_git.PathEscapeError(f"Symlink scope sidecar directory rejected: {d_path}")
            if not stat.S_ISDIR(st_d.st_mode):
                raise _cs_git.StorageError(f"Scope sidecar parent {d_path} is not a directory")
            for sc_name in sc_names:
                sc_p = d_path / sc_name
                try:
                    st_f = os.lstat(str(sc_p))
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise _cs_git.StorageError(f"Failed to stat scope sidecar {sc_p}: {exc}") from exc
                if stat.S_ISLNK(st_f.st_mode):
                    raise _cs_git.PathEscapeError(f"Symlink scope sidecar rejected: {sc_p}")
                if not stat.S_ISREG(st_f.st_mode):
                    raise _cs_git.StorageError(f"Scope sidecar {sc_p} is not a regular file")
                has_any = True
        if not has_any:
            continue
        for mid_load in (
            (cs.DEFAULT_MOUNT,)
            if mount_id == cs.DEFAULT_MOUNT
            else (cs.DEFAULT_MOUNT, mount_id)
        ):
            sc_store = _cs_git.GitPlainStore(base_root, mount_id=mid_load)
            with sc_store._lock:
                raw_map = dict(sc_store._load_scope_map_locked())
            norm_map = _normalize_sidecar_scope_map(raw_map, _cs_git)
            for nk, nv in norm_map.items():
                full_k = f"{prefix}/{nk}" if prefix else nk
                prev = merged.get(full_k)
                merged[full_k] = _cs_git._clamp_boundary_scope(prev, nv) if prev is not None else nv
    return merged


def _load_mount_scope_roots(
    root: Path,
    *,
    cfg_doc: Mapping[str, Any] | None = None,
) -> tuple[bool, list[tuple[Path, str]]]:
    """Return ``(ok, [(resolved_mount_root, default_scope), ...])`` for non-public configured mounts.

    Skips implicit unconfigured default-mount ``repo_private`` so unconfigured repos
    incur near-zero overhead. Fails closed ``(False, [])`` on invalid mount/scope config.
    """
    cs = _storage_spi()
    if cfg_doc is None:
        try:
            cfg_doc = cns_config.load_repo_config(repo_root=root)
        except Exception:  # noqa: BLE001 — fail closed on unreadable/corrupt repo config
            return False, []
    if not isinstance(cfg_doc, Mapping):
        return True, []
    storage_cfg = cfg_doc.get("storage")
    if not isinstance(storage_cfg, Mapping):
        return True, []
    out: list[tuple[Path, str]] = []
    raw_def_sc = str(storage_cfg.get("default_scope") or "").strip()
    if raw_def_sc:
        try:
            norm_def_sc = cs.validate_scope_id(raw_def_sc)
        except Exception:  # noqa: BLE001
            return False, []
        if norm_def_sc != cs.SCOPE_PUBLIC:
            out.append((root, norm_def_sc))
    if not storage_cfg.get("mounts"):
        return True, out
    try:
        mounts_cfg = cns_config.load_storage_mounts_config(cfg_doc, repo_root=root)
    except Exception:  # noqa: BLE001 — fail closed on invalid storage.mounts config
        return False, []
    for mspec in mounts_cfg.values():
        if not isinstance(mspec, Mapping):
            continue
        raw_ms = str(mspec.get("default_scope") or "").strip()
        if not raw_ms:
            continue
        try:
            norm_ms = cs.validate_scope_id(raw_ms)
        except Exception:  # noqa: BLE001
            return False, []
        if norm_ms == cs.SCOPE_PUBLIC:
            continue
        raw_p = mspec.get("path") or mspec.get("root")
        if not isinstance(raw_p, str) or not raw_p.strip():
            continue
        mp = Path(raw_p.strip()).expanduser()
        if not mp.is_absolute():
            mp = root / mp
        try:
            out.append((mp.resolve(), norm_ms))
        except OSError:
            return False, []
    return True, out


def _mount_default_scope_for_path(
    ep_root: Path,
    mount_roots: list[tuple[Path, str]],
    *,
    repo_root: Path | None = None,
) -> str | None:
    """Return the monotonic meet of configured mount ``default_scope`` floors covering ``ep_root``.

    When ``repo_root`` is provided, root ``storage.default_scope`` entries (``mr == repo_root``)
    are skipped for ``_is_local_private_rel`` paths (``.cns-local/*``, ``internal/private/*``, etc.),
    matching ``GitPlainStore._default_scope_for_rel``.
    """
    if not mount_roots:
        return None
    try:
        ep_res = ep_root.resolve()
    except OSError:
        return _storage_spi().SCOPE_LOCAL_PRIVATE
    import cns_storage_git as _cs_git_mnt

    repo_res: Path | None = None
    if repo_root is not None:
        try:
            repo_res = repo_root.resolve()
        except OSError:
            repo_res = None

    eff: str | None = None
    for mr, m_scope in mount_roots:
        if ep_res == mr or ep_res.is_relative_to(mr):
            if repo_res is not None and mr == repo_res and ep_res.is_relative_to(repo_res):
                rel_posix = ep_res.relative_to(repo_res).as_posix()
                if _cs_git_mnt._is_local_private_rel(rel_posix):
                    continue
            eff = (
                _cs_git_mnt._clamp_boundary_scope(m_scope, m_scope)
                if eff is None
                else _cs_git_mnt._clamp_boundary_scope(eff, m_scope)
            )
    return eff


def _sidecar_epic_scope_floor(
    sidecar_map: Mapping[str, str],
    ep_rel: str,
    cs_git_mod: Any,
) -> str | None:
    """Monotonically fold epic-level sidecar entries for ``<ep_rel>``."""
    if not sidecar_map:
        return None
    raw_ep = ep_rel.replace("\\", "/").strip("/")
    if not raw_ep or raw_ep == ".":
        norm = ""
    else:
        norm = _normalize_sidecar_key(raw_ep)
        if norm is None:
            return None
    eff_map = (
        sidecar_map
        if all(_normalize_sidecar_key(k) == k for k in sidecar_map)
        else _normalize_sidecar_scope_map(sidecar_map, cs_git_mod)
    )
    cands = (
        (norm, f"{norm}/_cns/EPIC.md", f"{norm}/_eos/EPIC.md", f"{norm}/EPIC.md")
        if norm
        else ("_cns/EPIC.md", "_eos/EPIC.md", "EPIC.md")
    )
    eff: str | None = None
    for cand in cands:
        raw_val = eff_map.get(cand)
        if not raw_val:
            continue
        norm_val = _norm_scope_preserving_conflict(raw_val, cs_git_mod)
        eff = norm_val if eff is None else cs_git_mod._clamp_boundary_scope(eff, norm_val)
    return eff


def _sidecar_card_scope_floor(
    sidecar_map: Mapping[str, str],
    card_rel: str,
    cs_git_mod: Any,
) -> str | None:
    """Monotonically fold card-level sidecar entries across ``_cns``/``_eos`` aliases."""
    if not sidecar_map:
        return None
    norm = _normalize_sidecar_key(card_rel)
    if not norm:
        return None
    eff_map = (
        sidecar_map
        if all(_normalize_sidecar_key(k) == k for k in sidecar_map)
        else _normalize_sidecar_scope_map(sidecar_map, cs_git_mod)
    )
    cands = [norm]
    if "/_cns/" in norm:
        cands.append(norm.replace("/_cns/", "/_eos/", 1))
    elif "/_eos/" in norm:
        cands.append(norm.replace("/_eos/", "/_cns/", 1))
    eff: str | None = None
    for cand in cands:
        raw_val = eff_map.get(cand)
        if not raw_val:
            continue
        norm_val = _norm_scope_preserving_conflict(raw_val, cs_git_mod)
        eff = norm_val if eff is None else cs_git_mod._clamp_boundary_scope(eff, norm_val)
    return eff


def _private_epic_matchers(
    repo_root: Path | str,
    *,
    viewer: Any = None,
) -> tuple[set[str], set[str], set[str], list[re.Pattern[str]]]:
    scope = collect_private_board_scope(repo_root, viewer=viewer)
    priv_epics = {str(e).strip().casefold() for e in (scope.get("priv_epic_names") or ()) if str(e).strip()}
    priv_uids = {str(u).strip().casefold() for u in (scope.get("priv_card_uids") or ()) if str(u).strip()}
    priv_cids = {str(c).strip().casefold() for c in (scope.get("priv_card_ids") or ()) if str(c).strip()}
    pats: list[re.Pattern[str]] = []
    for ep in sorted(priv_epics):
        pats.append(re.compile(rf"(?<![A-Za-z0-9_]){re.escape(ep)}(?![A-Za-z0-9_])", re.IGNORECASE))
    tok_re = scope.get("token_re")
    if tok_re is not None:
        pats.append(tok_re)
    return priv_epics, priv_uids, priv_cids, pats


def filter_sentinels_for_private(
    repo_root: Path | str,
    sentinels: list[dict[str, Any]] | None,
    *,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
) -> list[dict[str, Any]]:
    """Drop or sanitize sentinel entries referencing scopes invisible to ``viewer`` (or private when ``exclude_private=True``)."""
    cs = _storage_spi()
    eff_viewer = _resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        requested_scopes=scopes,
        default_exclude_private=True,
    )
    rows = [dict(s) for s in (sentinels or ()) if isinstance(s, dict)]
    if not rows:
        return []
    # Always enforce exact ViewerContext scope clearance first, even when
    # ``priv_epics`` is empty or ``viewer`` holds a non-public subset.
    scoped_rows: list[dict[str, Any]] = []
    for item in rows:
        raw_scope = item.get("scope_id")
        item_scope = str(raw_scope).strip() if isinstance(raw_scope, str) and raw_scope.strip() else cs.SCOPE_PUBLIC
        if not eff_viewer.can_see(item_scope):
            continue
        scoped_rows.append(item)
    if not scoped_rows:
        return []
    needs_priv_scrub = eff_viewer.is_static_export or not eff_viewer.can_see(cs.SCOPE_LOCAL_PRIVATE)
    if not needs_priv_scrub:
        return scoped_rows
    try:
        priv_epics, _priv_uids, _priv_cids, pats = _private_epic_matchers(repo_root)
    except Exception:  # noqa: BLE001 — fail closed on privacy scope errors
        return []
    if not priv_epics:
        return scoped_rows

    def _mentions_private(val: Any) -> bool:
        if val is None:
            return False
        s = str(val).strip()
        if not s:
            return False
        if s.casefold() in priv_epics:
            return True
        return any(p.search(s) for p in pats)

    filtered: list[dict[str, Any]] = []
    for item in scoped_rows:
        comp_eps = item.get("completed_epics") or []
        hwm = item.get("high_water_marks") or {}
        if any(_mentions_private(ep) for ep in comp_eps):
            continue
        if isinstance(hwm, dict) and any(_mentions_private(k) for k in hwm.keys()):
            continue
        if _mentions_private(item.get("slug")) or _mentions_private(item.get("next_series")):
            continue
        cleaned = dict(item)
        if _mentions_private(cleaned.get("notes")):
            cleaned["notes"] = "[redacted]"
        if _mentions_private(cleaned.get("error_summary")):
            cleaned["error_summary"] = "[redacted]"
        filtered.append(cleaned)
    return filtered


def filter_orchestrator_for_private(
    repo_root: Path | str,
    orchestrator: dict[str, Any] | None,
    *,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
) -> dict[str, Any]:
    """Filter epic/card references outside ``viewer`` clearance (or private when ``exclude_private=True``) from orchestrator status."""
    cs = _storage_spi()
    eff_viewer = _resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        requested_scopes=scopes,
        default_exclude_private=True,
    )
    out = dict(orchestrator or {})
    if not out:
        return out
    try:
        priv_epics, priv_uids, priv_cids, pats = _private_epic_matchers(repo_root, viewer=eff_viewer)
    except Exception:  # noqa: BLE001 — fail closed on privacy scope errors
        return {
            "ok": False,
            "enabled": bool(out.get("enabled", False)),
            "mode": str(out.get("mode") or "off"),
            "zero_overhead": bool(out.get("zero_overhead", True)),
            "effective_policy": {},
            "circuit_breaker": {},
            "recent_adjudications": [],
            "recent_skeptic_audits": [],
            "pending_escalations": [],
        }
    if not priv_epics and not priv_uids and not priv_cids and not pats:
        return out

    def _item_is_private(entry: Any) -> bool:
        if isinstance(entry, dict):
            ep_v = str(entry.get("epic") or entry.get("epic_id") or "").strip().casefold()
            uid_v = str(entry.get("uid") or "").strip().casefold()
            cid_v = str(entry.get("card") or entry.get("card_id") or "").strip().casefold()
            if ep_v and ep_v in priv_epics:
                return True
            if uid_v and uid_v in priv_uids:
                return True
            if ep_v and cid_v and f"{ep_v}/{cid_v}" in priv_uids:
                return True
            if not ep_v and cid_v and cid_v in priv_cids:
                return True
            blob = json.dumps(entry, ensure_ascii=False, default=str)
        else:
            blob = str(entry or "")
        return any(p.search(blob) for p in pats)

    for list_key in ("recent_adjudications", "recent_skeptic_audits", "pending_escalations", "collisions"):
        vals = out.get(list_key)
        if isinstance(vals, list):
            out[list_key] = [v for v in vals if not _item_is_private(v)]

    pr = str(out.get("pause_reason") or "")
    if pr and any(p.search(pr) for p in pats):
        out["pause_reason"] = "[redacted]"
    if "epics_count" in out and isinstance(out.get("epics_count"), int) and priv_epics:
        out["epics_count"] = max(0, int(out["epics_count"]) - len(priv_epics))
    return out


def collect_private_board_scope(
    repo_root: Path | str,
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    viewer: Any = None,
) -> dict[str, Any]:
    """Collect out-of-scope epic names, card UIDs/IDs, and rel-paths for board/chat/orchestrator redaction.

    Always consults ``.cns-local/storage_scopes_default.json`` (and legacy ``.eos-local/``)
    so sidecar-scoped ``local_private`` and isolated ``mount:*`` / ``tenant:*`` / ``stream:*``
    cards and epics are classified with their true effective scopes.
    When ``viewer`` is supplied, only epics/cards where ``not viewer.can_see(eff_scope)``
    (or non-public on static export) are marked out of scope.
    """
    import cns_privacy as _eos_priv
    import cns_storage_git as _cs_git

    cs = _storage_spi()
    root = Path(repo_root).expanduser().resolve()
    _sc = getattr(_SNAPSHOT_TLS, "cache", None)
    _sc_key = (
        "private_board_scope",
        str(root),
        str(config_path) if config_path is not None else "",
        str(extra_streams_path) if extra_streams_path is not None else "",
        None if viewer is None else _snapshot_viewer_key(viewer),
    )
    if _sc is not None and _sc_key in _sc:
        _hit = _sc[_sc_key]
        return {k: (set(v) if isinstance(v, set) else v) for k, v in _hit.items()}
    viewer_is_static = bool(getattr(viewer, "is_static_export", False)) if viewer is not None else False
    viewer_sees_core = bool(
        viewer is not None
        and not viewer_is_static
        and viewer.can_see(cs.SCOPE_PUBLIC)
        and viewer.can_see(cs.SCOPE_REPO_PRIVATE)
        and viewer.can_see(cs.SCOPE_LOCAL_PRIVATE)
    )

    def _is_scope_blocked(eff_scope: str) -> bool:
        if eff_scope == _cs_git._SCOPE_CONFLICT:
            return True
        norm = _cs_git.normalize_scope_id(eff_scope)
        if viewer is None:
            return norm != cs.SCOPE_PUBLIC
        if viewer_is_static and norm != cs.SCOPE_PUBLIC:
            return True
        return not viewer.can_see(norm)

    sidecar_failed = False
    try:
        sidecar_map = _load_sidecar_scope_map(root)
    except Exception:  # noqa: BLE001 — fail closed on symlink/corrupt sidecar
        sidecar_map = {}
        sidecar_failed = True
    mount_ok = True
    mount_scope_roots: list[tuple[Path, str]] = []
    mount_cfg_doc: dict[str, Any] | None = None
    policy = _eos_priv.load_privacy_policy(root)
    all_cfg_streams: list[dict[str, Any]] = list(_eos_priv._load_all_configured_streams(root))
    if config_path is not None:
        cfg_p = Path(config_path)
        if cfg_p.is_file() and not cfg_p.is_symlink():
            try:
                cfg_doc = _eos_priv._load_yaml_mapping(cfg_p, label=cfg_p.name)
            except Exception:  # noqa: BLE001 — fail closed on unreadable/corrupt config
                cfg_doc = None
                mount_ok = False
            if isinstance(cfg_doc, dict):
                mount_cfg_doc = cfg_doc
                for raw_st in cfg_doc.get("streams") or []:
                    if isinstance(raw_st, dict):
                        all_cfg_streams.append(dict(raw_st))
    if mount_ok:
        if isinstance(mount_cfg_doc, dict) and "storage" in mount_cfg_doc:
            mount_ok, mount_scope_roots = _load_mount_scope_roots(root, cfg_doc=mount_cfg_doc)
        else:
            mount_ok, mount_scope_roots = _load_mount_scope_roots(root)
    fail_closed = sidecar_failed or not mount_ok
    if extra_streams_path is not None:
        extra_p = Path(extra_streams_path)
        if extra_p.is_file() and not extra_p.is_symlink():
            extra_doc = _eos_priv._load_yaml_mapping(extra_p, label=extra_p.name)
            for raw_st in extra_doc.get("streams") or []:
                if isinstance(raw_st, dict):
                    item = dict(raw_st)
                    item.setdefault("private", True)
                    all_cfg_streams.append(item)

    def _looks_like_epic_dir(cand: Path) -> bool:
        for _m in ("_cns", "_eos"):
            _md = cand / _m
            if _md.is_symlink():
                return True
            if not _md.is_dir():
                continue
            _em = _md / "EPIC.md"
            _sm = _md / "STATE.md"
            _dm = _md / "DECISIONS.md"
            if (
                _em.is_file()
                or _em.is_symlink()
                or _sm.is_file()
                or _sm.is_symlink()
                or _dm.is_file()
                or _dm.is_symlink()
                or (_md / "work").is_dir()
            ):
                return True
        return False

    priv_epic_names: set[str] = set()
    priv_epic_dirs: set[Path] = set()
    priv_rel_paths: set[str] = set()
    priv_card_uids: set[str] = set()
    priv_card_ids: set[str] = set()
    pub_card_ids: set[str] = set()

    def _register_priv_epic_dir(ep_path: Path) -> None:
        try:
            res_ep = ep_path.resolve()
        except OSError:
            return
        if not res_ep.is_relative_to(root):
            return
        priv_epic_dirs.add(res_ep)
        priv_epic_names.add(res_ep.name)
        rel_ep = _rel_display(res_ep, root)
        if rel_ep:
            priv_rel_paths.add(rel_ep)

    for s_def in all_cfg_streams:
        s_vis_raw = s_def.get("_normalized_visibility")
        if s_vis_raw is None:
            s_vis_raw = s_def.get("visibility")
        s_vis = str(s_vis_raw or "").strip().lower() if s_vis_raw is not True else "private"
        s_scope = str(s_def.get("scope_id") or "").strip().lower()
        s_is_lp = (
            _eos_priv._has_explicit_local_private_flag(s_def)
            or s_vis in ("private", "local_private")
        )
        s_eff_scope = _clamp_explicit_meta_scope(
            s_def,
            extra_scope=s_scope or None,
            explicit_private=s_is_lp,
            cs_git_mod=_cs_git,
        )
        if s_vis_raw is not None:
            s_eff_scope = _cs_git._clamp_boundary_scope(
                s_eff_scope,
                _clamp_explicit_meta_scope({"visibility": s_vis_raw}, cs_git_mod=_cs_git),
            )
        if not _is_scope_blocked(s_eff_scope):
            continue
        raw_cands = list(_eos_priv._stream_paths(s_def, root))
        if s_def.get("epic_dir"):
            raw_cands.append(str(s_def["epic_dir"]))
        for rel_s in raw_cands:
            sp = (root / str(rel_s)).resolve()
            if not sp.is_relative_to(root) or sp.is_symlink():
                continue
            rel_sp = _rel_display(sp, root)
            if rel_sp:
                priv_rel_paths.add(rel_sp)
            if _looks_like_epic_dir(sp):
                _register_priv_epic_dir(sp)
            elif sp.is_dir():
                try:
                    for child in sp.iterdir():
                        if child.is_dir() and not child.is_symlink() and _looks_like_epic_dir(child):
                            _register_priv_epic_dir(child)
                except OSError:
                    pass

    for ps in _eos_priv.list_private_streams(root):
        ps_vis_raw = ps.get("_normalized_visibility")
        if ps_vis_raw is None:
            ps_vis_raw = ps.get("visibility")
        ps_vis = str(ps_vis_raw or "").strip().lower() if ps_vis_raw is not True else "private"
        ps_scope = str(ps.get("scope_id") or "").strip().lower()
        ps_is_lp = (
            _eos_priv._is_truthy_private_flag(ps.get("private", True))
            or _eos_priv._has_explicit_local_private_flag(ps)
            or ps_vis in ("private", "local_private")
        )
        ps_eff_scope = _clamp_explicit_meta_scope(
            ps,
            extra_scope=ps_scope or None,
            explicit_private=ps_is_lp,
            cs_git_mod=_cs_git,
        )
        if ps_vis_raw is not None:
            ps_eff_scope = _cs_git._clamp_boundary_scope(
                ps_eff_scope,
                _clamp_explicit_meta_scope({"visibility": ps_vis_raw}, cs_git_mod=_cs_git),
            )
        if not _is_scope_blocked(ps_eff_scope):
            continue
        for rel_p in list(ps.get("paths") or []) + ([ps["epic_dir"]] if ps.get("epic_dir") else []):
            rp = str(rel_p or "").strip()
            if not rp:
                continue
            sp = (root / rp).resolve()
            if not sp.is_relative_to(root) or sp.is_symlink():
                continue
            rel_sp = _rel_display(sp, root)
            if rel_sp:
                priv_rel_paths.add(rel_sp)
            if _looks_like_epic_dir(sp):
                _register_priv_epic_dir(sp)

    seen_epics: set[Path] = set()
    discovered_epics: list[Path] = []
    for _ep in _eos_priv._discover_epic_dirs_for_privacy(root, all_cfg_streams, policy):
        try:
            _ep_res = _ep.resolve()
        except OSError:
            continue
        if _ep_res not in seen_epics and _ep_res.is_relative_to(root):
            seen_epics.add(_ep_res)
            discovered_epics.append(_ep_res)

    def _add_epic_cand(cand: Path) -> None:
        if cand.is_symlink() or not cand.is_dir():
            return
        try:
            res_c = cand.resolve()
        except OSError:
            return
        if res_c in seen_epics or not res_c.is_relative_to(root):
            return
        if _looks_like_epic_dir(res_c):
            seen_epics.add(res_c)
            discovered_epics.append(res_c)

    def _walk_epic_cands(base: Path, *, max_depth: int = 4) -> None:
        if base.is_symlink() or not base.is_dir():
            return
        try:
            base_res = base.resolve()
        except OSError:
            return
        if not base_res.is_relative_to(root):
            return
        if _looks_like_epic_dir(base_res):
            _add_epic_cand(base_res)
            return
        base_depth = len(base_res.parts)
        for dirpath, dirnames, _filenames in os.walk(base_res, followlinks=False):
            cur = Path(dirpath)
            if cur != base_res and (cur / ".git").exists():
                dirnames[:] = []
                continue
            if _looks_like_epic_dir(cur):
                _add_epic_cand(cur)
                dirnames[:] = [
                    d for d in sorted(dirnames)
                    if d not in SKIP_DIRS
                    and d not in ("_cns", "_eos")
                    and d not in _cns_tree_index.OPERATIONAL_PRUNE_SUBTREES
                ]
                continue
            try:
                depth = len(cur.resolve().parts) - base_depth
            except OSError:
                dirnames[:] = []
                continue
            if depth >= max_depth:
                dirnames[:] = []
                continue
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in SKIP_DIRS and not (cur / d).is_symlink()
            ]

    def _norm_rel_root(raw: Any) -> str:
        s = str(raw or "").strip().replace("\\", "/")
        if s:
            sp = Path(s)
            if sp.is_absolute():
                try:
                    s = _rel_display(sp, root).replace("\\", "/")
                except Exception:  # noqa: BLE001 — ignore out-of-root absolute roots
                    return ""
        while s.startswith("./"):
            s = s[2:]
        s = s.strip("/")
        if not s or s == ".":
            return ""
        return s

    configured_parent_roots: set[str] = set()
    configured_exact_epics: set[str] = set()

    # Discover absent-EPIC.md (work-only or dangling-symlink EPIC.md) epics under configured streams and mounts.
    for s_def in all_cfg_streams:
        s_kind = str(s_def.get("kind") or "epics_dir").strip()
        try:
            s_max_depth = int(s_def.get("max_depth", 4))
        except (TypeError, ValueError):
            s_max_depth = 4
        if s_def.get("epic_dir"):
            _ed_rel = _norm_rel_root(s_def["epic_dir"])
            if _ed_rel:
                configured_exact_epics.add(_ed_rel)
        if s_kind == "epics_list":
            for rel_s in s_def.get("paths") or []:
                rp = str(rel_s or "").strip()
                if rp:
                    _rp_rel = _norm_rel_root(rp)
                    if _rp_rel:
                        configured_exact_epics.add(_rp_rel)
                    _add_epic_cand(root / rp)
        elif s_kind in ("epics_dir", "cns_epics", "epic_stream", "triage_inbox"):
            for rel_s in _eos_priv._stream_paths(s_def, root):
                rp = str(rel_s or "").strip()
                if rp:
                    _rp_rel = _norm_rel_root(rp)
                    if _rp_rel:
                        configured_parent_roots.add(_rp_rel)
                    _walk_epic_cands(root / rp, max_depth=s_max_depth)
    for mr, m_scope in mount_scope_roots:
        if _is_scope_blocked(m_scope) and mr.is_relative_to(root):
            rel_mr = _rel_display(mr, root)
            if rel_mr:
                priv_rel_paths.add(rel_mr)
        if mr != root:
            if mr.is_relative_to(root):
                _mr_rel = _norm_rel_root(_rel_display(mr, root))
                if _mr_rel:
                    configured_parent_roots.add(_mr_rel)
            _walk_epic_cands(mr, max_depth=4)

    for ep_dir in discovered_epics:
        ep_res = ep_dir.resolve()
        if not ep_res.is_relative_to(root):
            continue
        ep_meta_dir = cns_config.resolve_epic_meta_dir(ep_res)
        epic_md = ep_meta_dir / "EPIC.md"
        ep_fm: dict[str, Any] = {}
        ep_fm_failed = False
        if (
            (ep_res / "_cns").is_symlink()
            or (ep_res / "_eos").is_symlink()
            or (ep_res / "_cns" / "EPIC.md").is_symlink()
            or (ep_res / "_eos" / "EPIC.md").is_symlink()
            or (ep_res / "_cns" / "STATE.md").is_symlink()
            or (ep_res / "_eos" / "STATE.md").is_symlink()
            or (ep_res / "_cns" / "DECISIONS.md").is_symlink()
            or (ep_res / "_eos" / "DECISIONS.md").is_symlink()
            or epic_md.is_symlink()
        ):
            ep_fm_failed = True
        elif epic_md.is_file():
            try:
                parsed_ep, _ = _eos_priv._split_card_front_matter(epic_md)
                if isinstance(parsed_ep, dict):
                    ep_fm = parsed_ep
                else:
                    ep_fm_failed = True
            except Exception:  # noqa: BLE001 — fail closed
                ep_fm_failed = True
        ep_owning = _eos_priv._resolve_stream_for_epic(ep_res, root, all_cfg_streams)
        ep_st_vis_raw = (ep_owning or {}).get("_normalized_visibility")
        if ep_st_vis_raw is None:
            ep_st_vis_raw = (ep_owning or {}).get("visibility")
        ep_st_vis = str(ep_st_vis_raw or "").strip().lower() if ep_st_vis_raw is not True else "private"
        ep_st_scope = str((ep_owning or {}).get("scope_id") or "").strip().lower()
        ep_st_is_lp = (
            _eos_priv._has_explicit_local_private_flag(ep_owning)
            or ep_st_vis in ("private", "local_private")
        )
        ep_st_eff = _clamp_explicit_meta_scope(
            ep_owning,
            extra_scope=ep_st_scope or None,
            explicit_private=ep_st_is_lp,
            cs_git_mod=_cs_git,
        )
        if ep_st_vis_raw is not None:
            ep_st_eff = _cs_git._clamp_boundary_scope(
                ep_st_eff,
                _clamp_explicit_meta_scope({"visibility": ep_st_vis_raw}, cs_git_mod=_cs_git),
            )
        ep_vis_raw = str(ep_fm.get("visibility") or "").strip().lower() if ep_fm.get("visibility") is not True else "private"
        ep_is_lp = bool(
            ep_fm_failed
            or _eos_priv.is_epic_in_private_stream(root, ep_res, policy=policy, configured_streams=all_cfg_streams)
            or _is_epic_meta_private(ep_fm)
            or ep_vis_raw in ("private", "local_private")
        )
        ep_eff_scope = _clamp_explicit_meta_scope(
            ep_fm,
            explicit_private=ep_is_lp,
            cs_git_mod=_cs_git,
        )
        ep_eff_scope = _cs_git._clamp_boundary_scope(ep_eff_scope, ep_st_eff)
        if mount_scope_roots:
            ep_mnt_floor = _mount_default_scope_for_path(ep_res, mount_scope_roots, repo_root=root)
            if ep_mnt_floor is not None:
                ep_eff_scope = _cs_git._clamp_boundary_scope(ep_eff_scope, ep_mnt_floor)
        if sidecar_map:
            ep_rel_sc = _rel_display(ep_res, root).replace("\\", "/").strip("/")
            ep_sc_floor = _sidecar_epic_scope_floor(sidecar_map, ep_rel_sc, _cs_git)
            if ep_sc_floor is not None:
                ep_eff_scope = _cs_git._clamp_boundary_scope(ep_eff_scope, ep_sc_floor)
        if ep_eff_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE) and ep_fm:
            if _eos_priv.card_has_local_private_policy(
                ep_fm,
                root,
                epic_root=ep_res,
                policy=policy,
            ):
                ep_eff_scope = cs.SCOPE_LOCAL_PRIVATE
        if fail_closed:
            ep_eff_scope = _cs_git._clamp_boundary_scope(ep_eff_scope, cs.SCOPE_LOCAL_PRIVATE)
        ep_private = fail_closed or ep_fm_failed or (ep_res in priv_epic_dirs) or _is_scope_blocked(ep_eff_scope)
        if ep_private:
            _register_priv_epic_dir(ep_res)
        work_dir = ep_meta_dir / "work"
        if not work_dir.is_dir():
            continue
        try:
            card_files = sorted(work_dir.glob("*.md"))
        except OSError:
            card_files = []
        for cf in card_files:
            if not cf.is_file() or cf.is_symlink():
                continue
            cid = cf.stem
            uid = f"{ep_res.name}/{cid}"
            rel_cf = _rel_display(cf, root)
            if ep_private:
                priv_card_uids.add(uid)
                priv_card_ids.add(cid)
                if rel_cf:
                    priv_rel_paths.add(rel_cf)
                continue
            sc_scope: str | None = None
            if sidecar_map and rel_cf:
                sc_scope = _sidecar_card_scope_floor(sidecar_map, rel_cf, _cs_git)
            c_sc_norm = (
                _norm_scope_preserving_conflict(sc_scope, _cs_git)
                if sc_scope
                else cs.SCOPE_PUBLIC
            )
            c_base_scope = _cs_git._clamp_boundary_scope(ep_eff_scope, c_sc_norm)
            if (
                viewer_sees_core
                and c_base_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE, cs.SCOPE_LOCAL_PRIVATE)
                and not _is_scope_blocked(c_base_scope)
            ):
                try:
                    raw_card, _st = _cs_git._read_regular_nofollow(
                        cf,
                        max_bytes=1024 * 1024,
                        ref_uri=f"cns://git_plain/default/{rel_cf or cf.name}",
                    )
                except _cs_git.StorageError:
                    raw_card = b"scope_id"
                except OSError:
                    priv_card_uids.add(uid)
                    priv_card_ids.add(cid)
                    if rel_cf:
                        priv_rel_paths.add(rel_cf)
                    continue
                low_head = raw_card.lower()
                if (
                    b"scope_id" not in low_head
                    and b"mount:" not in low_head
                    and b"tenant:" not in low_head
                    and b"stream:" not in low_head
                ):
                    pub_card_ids.add(cid)
                    continue
            cfm, _ = _eos_priv._split_card_front_matter(cf)
            c_scope_val = _clamp_explicit_meta_scope(cfm, cs_git_mod=_cs_git)
            if sc_scope:
                c_scope_val = _cs_git._clamp_boundary_scope(c_scope_val, c_sc_norm)
            c_eff_scope = _cs_git._clamp_boundary_scope(ep_eff_scope, c_scope_val)
            if c_eff_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                c_matches_pol = _eos_priv.card_matches_private_policy(
                    card_meta=cfm,
                    policy=policy,
                    repo_root=root,
                )
                if c_matches_pol:
                    c_is_lp = _eos_priv.card_has_local_private_policy(
                        cfm, root, epic_root=ep_res, policy=policy
                    )
                    if c_is_lp:
                        c_eff_scope = cs.SCOPE_LOCAL_PRIVATE
                    elif c_eff_scope == cs.SCOPE_PUBLIC:
                        c_eff_scope = cs.SCOPE_REPO_PRIVATE
            if _is_scope_blocked(c_eff_scope):
                priv_card_uids.add(uid)
                priv_card_ids.add(cid)
                if rel_cf:
                    priv_rel_paths.add(rel_cf)
            else:
                pub_card_ids.add(cid)

    if sidecar_map:
        _non_epic_dir_names = {
            "_cns", "_eos", "work", "specs", "docs", "src", "tests",
            "INCOMPLETE", "COMPLETE", "DEFERRED", "IN-PROCESS",
        }
        for rel_k, sc_val in sidecar_map.items():
            if not _is_scope_blocked(_norm_scope_preserving_conflict(sc_val, _cs_git)):
                continue
            rk_norm = _norm_rel_root(rel_k)
            if not rk_norm:
                continue
            priv_rel_paths.add(rk_norm)
            parts = rk_norm.split("/")
            if len(parts) >= 4 and parts[-2] == "work" and parts[-3] in ("_cns", "_eos") and parts[-1].endswith(".md"):
                ep_tok = parts[-4]
                cid_tok = parts[-1][:-3]
                if ep_tok and cid_tok:
                    priv_card_uids.add(f"{ep_tok}/{cid_tok}")
                    priv_card_ids.add(cid_tok)
            elif len(parts) >= 3 and parts[-1] in ("EPIC.md", "STATE.md", "DECISIONS.md") and parts[-2] in ("_cns", "_eos"):
                ep_tok = parts[-3]
                if ep_tok:
                    priv_epic_names.add(ep_tok)
                    priv_rel_paths.add("/".join(parts[:-2]))
            elif len(parts) >= 2 and parts[-1] in ("EPIC.md", "STATE.md", "DECISIONS.md") and parts[-2] not in ("_cns", "_eos"):
                ep_tok = parts[-2]
                if ep_tok:
                    priv_epic_names.add(ep_tok)
                    priv_rel_paths.add("/".join(parts[:-1]))
            elif len(parts) >= 2 and parts[-1] in ("_cns", "_eos"):
                ep_tok = parts[-2]
                if ep_tok:
                    priv_epic_names.add(ep_tok)
                    priv_rel_paths.add("/".join(parts[:-1]))
            elif len(parts) >= 1 and parts[-1] and "." not in parts[-1] and parts[-1] not in _non_epic_dir_names:
                _under_specs = len(parts) >= 2 and parts[0] == "specs"
                _under_cfg_root = (
                    rk_norm in configured_exact_epics
                    or any(rk_norm.startswith(_sr + "/") for _sr in configured_parent_roots)
                )
                if parts[-1].startswith("EPIC_") or _under_specs or _under_cfg_root:
                    priv_epic_names.add(parts[-1])

    unique_priv_cids = priv_card_ids - pub_card_ids
    token_alts = sorted(
        {t for t in (priv_epic_names | priv_card_uids | unique_priv_cids) if t},
        key=len,
        reverse=True,
    )
    token_re = (
        re.compile(r"(?<![A-Za-z0-9_/-])(?:" + "|".join(re.escape(t) for t in token_alts) + r")(?![A-Za-z0-9_/-])")
        if token_alts
        else None
    )
    _res_scope = {
        "priv_epic_names": priv_epic_names,
        "priv_card_uids": priv_card_uids,
        "priv_card_ids": priv_card_ids,
        "unique_priv_cids": unique_priv_cids,
        "priv_rel_paths": priv_rel_paths,
        "token_re": token_re,
        "fail_closed": fail_closed,
        "viewer": viewer,
    }
    if _sc is not None:
        _sc[_sc_key] = {k: (set(v) if isinstance(v, set) else v) for k, v in _res_scope.items()}
    return _res_scope


def _path_matches_private_scope(raw_path: Any, scope: dict[str, Any]) -> bool:
    p_str = str(raw_path or "").strip().replace("\\", "/")
    if not p_str:
        return False
    p_norm = p_str.lstrip("/")
    while p_norm.startswith("./"):
        p_norm = p_norm[2:]
    p_norm = p_norm.rstrip("/")
    for rel_p in scope.get("priv_rel_paths") or ():
        rel_norm = str(rel_p).strip().replace("\\", "/").lstrip("/")
        while rel_norm.startswith("./"):
            rel_norm = rel_norm[2:]
        rel_norm = rel_norm.rstrip("/")
        if rel_norm and (p_norm == rel_norm or p_norm.startswith(rel_norm + "/")):
            return True
    parts = {seg for seg in p_norm.split("/") if seg}
    if parts & (scope.get("priv_epic_names") or set()):
        return True
    tok_re = scope.get("token_re")
    if tok_re is not None and tok_re.search(p_str):
        return True
    return False


def _is_explicit_record_scope_hidden(row: Any, *, viewer: Any = None) -> bool:
    """Return True when a board record carries an explicit scope_id/private flag hidden from ``viewer``."""
    if not isinstance(row, dict):
        return False
    raw_scope = str(row.get("scope_id") or "").strip().lower()
    if not raw_scope and row.get("private") is True:
        raw_scope = "local_private"
    if not raw_scope:
        return False
    if viewer is not None:
        return not viewer.can_see(raw_scope)
    return raw_scope != "public"


_CONTROL_HEADER_SPLIT_RE = re.compile(
    r"^(\s*\[(?:ATC|CONTROL)\s*->\s*)([^\]\r\n]{1,64})(\])(.*)$",
    re.DOTALL | re.IGNORECASE,
)
_PRIVATE_LOCAL_DIR_PATH_RE = re.compile(r"\.(?:cns|eos)-local(?:[\\/][^\s`'\"\)\],>]+)?")
_CONTROL_FENCE_SPLIT_RE = re.compile(
    r"^(\s*<untrusted_[A-Za-z0-9_]+\b[^>]*>\r?\n?)(.*?)(\r?\n?</untrusted_[A-Za-z0-9_]+>\s*)$",
    re.DOTALL | re.IGNORECASE,
)
_CONTROL_PEER_BANNER_RE = re.compile(
    r"^(\[NON-AUTHORITATIVE PEER MESSAGE[^\r\n\]]*\]\r?\n)",
    re.IGNORECASE,
)
_DIRECTIVE_REDACT_TEXT_KEYS = (
    "message",
    "raw_message",
    "formatted_message",
    "note",
    "reason",
    "resume_message",
    "summary",
    "title",
    "preview",
    "text",
    "body",
)


def _is_broadcast_control_directive_row(row: Any) -> bool:
    """Return True when ``row`` is an unscoped broadcast ATC/control directive."""
    if not isinstance(row, dict):
        return False
    try:
        import cns_board as _cb_mod
    except ImportError:
        from . import cns_board as _cb_mod  # type: ignore[no-redef]
    return bool(_cb_mod.is_broadcast_control_directive(row))


def _scrub_private_tokens_preserving_control_header(
    text: str,
    *,
    rel_paths: Any = (),
    token_re: re.Pattern[str] | None = None,
    extra_token_re: re.Pattern[str] | None = None,
    repl: str = "[redacted]",
) -> str:
    """Scrub private paths/tokens from directive prose while keeping fence and control header intact."""
    if not text:
        return text
    fence_open = ""
    fence_close = ""
    inner = text
    fm = _CONTROL_FENCE_SPLIT_RE.match(text)
    if fm:
        fence_open, inner, fence_close = fm.group(1), fm.group(2), fm.group(3)
        bm = _CONTROL_PEER_BANNER_RE.match(inner)
        if bm:
            fence_open = fence_open + bm.group(1)
            inner = inner[bm.end():]
    header_open = ""
    header_target = ""
    header_close = ""
    body = inner
    hm = _CONTROL_HEADER_SPLIT_RE.match(inner)
    if hm:
        header_open, header_target, header_close, body = (
            hm.group(1),
            hm.group(2),
            hm.group(3),
            hm.group(4),
        )
    rel_alts: list[str] = []
    seen_rel: set[str] = set()
    for raw_p in sorted(
        {str(p or "").strip() for p in (rel_paths or ()) if str(p or "").strip()},
        key=len,
        reverse=True,
    ):
        norm_p = raw_p.replace("\\", "/").strip("/")
        if not norm_p or norm_p in seen_rel:
            continue
        seen_rel.add(norm_p)
        segs = [re.escape(seg) for seg in norm_p.split("/") if seg]
        if segs:
            rel_alts.append(r"(?<![A-Za-z0-9_])" + r"[\\/]".join(segs) + r"(?:[\\/][A-Za-z0-9._-]*[A-Za-z0-9_-])*")
    rel_re = re.compile("|".join(rel_alts)) if rel_alts else None

    def _scrub_segment(seg: str) -> str:
        out = _PRIVATE_LOCAL_DIR_PATH_RE.sub(repl, seg)
        if rel_re is not None:
            out = rel_re.sub(repl, out)
        if token_re is not None:
            out = token_re.sub(repl, out)
        if extra_token_re is not None:
            out = extra_token_re.sub(repl, out)
        return out

    scrubbed_target = _scrub_segment(header_target) if header_target else header_target
    scrubbed_body = _scrub_segment(body) if body else body
    if scrubbed_target == header_target and scrubbed_body == body:
        return text
    return f"{fence_open}{header_open}{scrubbed_target}{header_close}{scrubbed_body}{fence_close}"


def redact_broadcast_directive_for_private(
    row: dict[str, Any],
    scope: dict[str, Any],
    *,
    extra_token_re: re.Pattern[str] | None = None,
) -> dict[str, Any]:
    """Return a copy of a broadcast control directive with private tokens/paths scrubbed to ``[redacted]``."""
    if not isinstance(row, dict):
        return row
    rel_paths = scope.get("priv_rel_paths") or ()
    tok_re = scope.get("token_re")
    updated: dict[str, Any] | None = None
    for tk in _DIRECTIVE_REDACT_TEXT_KEYS:
        raw_val = row.get(tk)
        if not isinstance(raw_val, str) or not raw_val:
            continue
        scrubbed = _scrub_private_tokens_preserving_control_header(
            raw_val,
            rel_paths=rel_paths,
            token_re=tok_re,
            extra_token_re=extra_token_re,
        )
        if scrubbed != raw_val:
            if updated is None:
                updated = dict(row)
            updated[tk] = scrubbed
    return updated if updated is not None else row


def is_board_record_private(row: Any, scope: dict[str, Any], *, viewer: Any = None) -> bool:
    """Return True if a board presence/message/reservation/archive record touches private scope."""
    if not isinstance(row, dict):
        return False
    if scope.get("fail_closed"):
        return True
    eff_viewer = viewer if viewer is not None else (scope.get("viewer") if isinstance(scope, dict) else None)
    if _is_explicit_record_scope_hidden(row, viewer=eff_viewer):
        return True
    if _is_broadcast_control_directive_row(row):
        return False
    priv_epics: set[str] = scope.get("priv_epic_names") or set()
    priv_uids: set[str] = scope.get("priv_card_uids") or set()
    priv_cids: set[str] = scope.get("priv_card_ids") or set()
    tok_re = scope.get("token_re")

    epic_vals = [
        str(row.get(k) or "").strip()
        for k in ("epic", "from_epic", "to_epic", "epic_id")
    ]
    raw_to = row.get("to")
    if isinstance(raw_to, str):
        to_candidates = [raw_to]
    elif isinstance(raw_to, (list, tuple)):
        to_candidates = [str(item or "") for item in raw_to]
    else:
        to_candidates = []
    for to_val in to_candidates:
        t_clean = to_val.strip()
        if t_clean.lower().startswith("epic:"):
            to_ep = t_clean[5:].strip()
            if to_ep:
                epic_vals.append(to_ep)
                if ("/" in to_ep or "\\" in to_ep) and _path_matches_private_scope(to_ep, scope):
                    return True
    non_empty_epics = [ev for ev in epic_vals if ev]
    if priv_epics and non_empty_epics:
        priv_epics_cf = {pe.casefold() for pe in priv_epics if pe}
        if any(ev in priv_epics or ev.casefold() in priv_epics_cf for ev in non_empty_epics):
            return True

    for ck in ("card", "last_card", "card_id"):
        cv = str(row.get(ck) or "").strip()
        if not cv:
            continue
        if cv in priv_uids:
            return True
        if "/" in cv:
            c_ep, _ = cv.split("/", 1)
            if c_ep in priv_epics:
                return True
        elif non_empty_epics:
            if any(f"{ev}/{cv}" in priv_uids for ev in non_empty_epics):
                return True
        elif cv in priv_cids:
            return True

    for pk in ("owns_paths", "paths"):
        pval = row.get(pk)
        if isinstance(pval, (list, tuple)):
            if any(_path_matches_private_scope(p, scope) for p in pval):
                return True
        elif isinstance(pval, str) and _path_matches_private_scope(pval, scope):
            return True
    for spk in ("path", "resource", "file", "key"):
        if _path_matches_private_scope(row.get(spk), scope):
            return True

    for tk in ("message", "formatted_message", "note", "reason", "resume_message", "summary", "title", "preview"):
        tv = str(row.get(tk) or "")
        if not tv:
            continue
        if _PRIVATE_LOCAL_DIR_PATH_RE.search(tv):
            return True
        if tok_re is not None and tok_re.search(tv):
            return True
        for rel_p in scope.get("priv_rel_paths") or ():
            if rel_p and rel_p in tv:
                return True
    return False


def sanitize_archive_entry_for_private(
    repo_root: Path | str,
    arc: Any,
    scope: dict[str, Any],
    *,
    public_total: int | None = None,
    latest_public_msg: dict[str, Any] | None = None,
    skip_chunk_scan: bool = False,
) -> dict[str, Any] | None:
    """Return a sanitized archive metadata dict for ``exclude_private``, or ``None`` if purely private.

    Purely-private archives (private ``epic`` bucket, all-private ``epics`` list, or zero public
    messages in the underlying archive chunk) are dropped (returns ``None``). Mixed archives keep
    public visibility while stripping private epic names, redacting private reasons, and replacing
    any private preview with the last public message preview (or empty string).

    When callers already streamed the archive page, pass ``public_total`` and ``latest_public_msg``
    so this helper never loads the full JSONL chunk into memory. Pass ``skip_chunk_scan=True`` for
    a fast metadata-only pre-check before opening the archive file.
    """
    if not isinstance(arc, dict):
        return None
    if scope.get("fail_closed"):
        return None
    priv_epics: set[str] = scope.get("priv_epic_names") or set()
    priv_epics_cf = {pe.casefold() for pe in priv_epics if pe}
    priv_uids: set[str] = scope.get("priv_card_uids") or set()
    priv_cids: set[str] = scope.get("priv_card_ids") or set()
    priv_rel_paths: set[str] = scope.get("priv_rel_paths") or set()
    has_private_scope = bool(
        priv_epics or priv_uids or priv_cids or priv_rel_paths or scope.get("token_re") is not None
    )

    bucket = str(arc.get("epic") or "").strip()
    if bucket and (bucket in priv_epics or bucket.casefold() in priv_epics_cf):
        return None

    raw_epics = arc.get("epics")
    epics_list = [str(e or "").strip() for e in raw_epics if str(e or "").strip()] if isinstance(raw_epics, (list, tuple)) else []
    if epics_list and all(e in priv_epics or e.casefold() in priv_epics_cf for e in epics_list):
        return None

    # Inspect the archive chunk file only when neither streaming stats nor metadata-only mode was requested.
    public_msgs: list[dict[str, Any]] | None = None
    total_chunk_msgs = 0
    if public_total is not None:
        raw_cnt = arc.get("count")
        orig_count: int | None = None
        if raw_cnt is not None and not isinstance(raw_cnt, bool):
            try:
                orig_count = int(raw_cnt)
            except (TypeError, ValueError):
                orig_count = None
        eff_pub_total = max(0, int(public_total))
        if has_private_scope and eff_pub_total == 0 and (orig_count is None or orig_count > 0):
            return None
    elif not skip_chunk_scan and has_private_scope:
        rel_file = str(arc.get("file") or "").strip()
        if rel_file:
            try:
                import cns_board as _eos_board

                bdir = _eos_board.board_dir(Path(repo_root).expanduser().resolve()).resolve()
                apath = (bdir / rel_file).resolve()
                if apath.is_relative_to(bdir) and not apath.is_symlink() and apath.is_file():
                    raw_msgs = _eos_board._read_messages_readonly(apath)
                    total_chunk_msgs = len(raw_msgs)
                    public_msgs = [m for m in raw_msgs if not is_board_record_private(m, scope)]
                    if total_chunk_msgs > 0 and not public_msgs:
                        return None
            except Exception:  # noqa: BLE001
                public_msgs = None

    cleaned = dict(arc)
    if isinstance(raw_epics, (list, tuple)):
        cleaned["epics"] = [e for e in epics_list if e not in priv_epics and e.casefold() not in priv_epics_cf]
    if cleaned.get("reason") and is_board_record_private({"message": cleaned.get("reason")}, scope):
        cleaned["reason"] = "[redacted private archive reason]"
    if cleaned.get("archived_by") and is_board_record_private({"message": cleaned.get("archived_by")}, scope):
        cleaned["archived_by"] = "[redacted]"

    # Determine whether preview is private via explicit preview_epic/preview_card, text match, or chunk check
    preview_epic_val = cleaned.get("preview_epic") or (bucket if bucket != "general" else "")
    preview_card_val = cleaned.get("preview_card") or ""
    preview_text = str(cleaned.get("preview") or "")
    preview_probe = {
        "epic": preview_epic_val,
        "card": preview_card_val,
        "preview": preview_text,
    }
    preview_is_private = is_board_record_private(preview_probe, scope)
    preview_dir_probe = {
        "kind": "directive",
        "to": "@all",
        "epic": preview_epic_val,
        "card": preview_card_val,
        "message": preview_text,
    }
    preview_is_broadcast_dir = bool(preview_text) and _is_broadcast_control_directive_row(preview_dir_probe)

    def _scrub_preview_text() -> None:
        scrubbed_dir = redact_broadcast_directive_for_private(preview_dir_probe, scope)
        cleaned["preview"] = str(scrubbed_dir.get("message") or "")[:140]

    if public_total is not None:
        raw_cnt = arc.get("count")
        orig_count = None
        if raw_cnt is not None and not isinstance(raw_cnt, bool):
            try:
                orig_count = int(raw_cnt)
            except (TypeError, ValueError):
                orig_count = None
        eff_pub_total = max(0, int(public_total))
        if orig_count is None or eff_pub_total != orig_count:
            cleaned["count"] = eff_pub_total
            if isinstance(latest_public_msg, dict):
                preview_src = (
                    redact_broadcast_directive_for_private(latest_public_msg, scope)
                    if _is_broadcast_control_directive_row(latest_public_msg)
                    else latest_public_msg
                )
                cleaned["preview"] = str(preview_src.get("message") or "")[:140]
                cleaned["preview_epic"] = str(preview_src.get("epic") or "")
                cleaned["preview_card"] = str(preview_src.get("card") or "")
                pub_agent = str(preview_src.get("from_agent") or "").strip()
                cleaned["agents"] = [pub_agent] if pub_agent else []
                cleaned["first_ts"] = ""
                cleaned["last_ts"] = str(preview_src.get("ts") or "")
            else:
                cleaned["preview"] = ""
                cleaned["preview_epic"] = ""
                cleaned["preview_card"] = ""
                cleaned["agents"] = []
                cleaned["first_ts"] = ""
                cleaned["last_ts"] = ""
        elif isinstance(latest_public_msg, dict) and _is_broadcast_control_directive_row(latest_public_msg):
            preview_src = redact_broadcast_directive_for_private(latest_public_msg, scope)
            cleaned["preview"] = str(preview_src.get("message") or "")[:140]
        elif preview_is_broadcast_dir:
            _scrub_preview_text()
        elif preview_is_private:
            cleaned["preview"] = ""
            cleaned["preview_epic"] = ""
            cleaned["preview_card"] = ""
    elif public_msgs is not None:
        if len(public_msgs) != total_chunk_msgs:
            cleaned["count"] = len(public_msgs)
            if public_msgs:
                last_pub = public_msgs[-1]
                preview_src = (
                    redact_broadcast_directive_for_private(last_pub, scope)
                    if _is_broadcast_control_directive_row(last_pub)
                    else last_pub
                )
                cleaned["preview"] = str(preview_src.get("message") or "")[:140]
                cleaned["preview_epic"] = str(preview_src.get("epic") or "")
                cleaned["preview_card"] = str(preview_src.get("card") or "")
                cleaned["agents"] = sorted(
                    {str(m.get("from_agent") or "").strip() for m in public_msgs if m.get("from_agent")}
                )[:12]
                cleaned["first_ts"] = str(public_msgs[0].get("ts") or "")
                cleaned["last_ts"] = str(preview_src.get("ts") or "")
            else:
                cleaned["preview"] = ""
                cleaned["preview_epic"] = ""
                cleaned["preview_card"] = ""
                cleaned["agents"] = []
                cleaned["first_ts"] = ""
                cleaned["last_ts"] = ""
        elif public_msgs and _is_broadcast_control_directive_row(public_msgs[-1]):
            preview_src = redact_broadcast_directive_for_private(public_msgs[-1], scope)
            cleaned["preview"] = str(preview_src.get("message") or "")[:140]
        elif preview_is_broadcast_dir:
            _scrub_preview_text()
        elif preview_is_private:
            cleaned["preview"] = ""
            cleaned["preview_epic"] = ""
            cleaned["preview_card"] = ""
    elif preview_is_broadcast_dir:
        _scrub_preview_text()
    elif preview_is_private:
        cleaned["preview"] = ""
        cleaned["preview_epic"] = ""
        cleaned["preview_card"] = ""
    return cleaned


def filter_board_records_for_private(
    repo_root: Path | str,
    records: list[dict[str, Any]],
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    scope: dict[str, Any] | None = None,
    viewer: Any = None,
) -> list[dict[str, Any]]:
    """Filter a list of board messages, search hits, or archive metadata dicts for ``viewer`` / ``exclude_private``."""
    if not records:
        return []
    eff_scope = scope if scope is not None else collect_private_board_scope(
        repo_root,
        config_path=config_path,
        extra_streams_path=extra_streams_path,
        viewer=viewer,
    )
    if eff_scope.get("fail_closed"):
        return []
    eff_viewer = viewer if viewer is not None else (eff_scope.get("viewer") if isinstance(eff_scope, dict) else None)
    if not (
        eff_scope.get("priv_epic_names")
        or eff_scope.get("priv_card_uids")
        or eff_scope.get("priv_card_ids")
        or eff_scope.get("priv_rel_paths")
        or eff_scope.get("token_re") is not None
    ):
        fast_out: list[dict[str, Any]] = []
        for r in records:
            if _is_explicit_record_scope_hidden(r, viewer=eff_viewer):
                continue
            if _is_broadcast_control_directive_row(r):
                fast_out.append(redact_broadcast_directive_for_private(r, eff_scope))
                continue
            fast_out.append(r)
        return fast_out
    out_records: list[dict[str, Any]] = []
    for r in records:
        if _is_broadcast_control_directive_row(r):
            out_records.append(redact_broadcast_directive_for_private(r, eff_scope))
            continue
        if not is_board_record_private(r, eff_scope, viewer=eff_viewer):
            out_records.append(r)
    return out_records


def redact_board_snapshot_for_private(
    repo_root: Path | str,
    board_snap: dict[str, Any],
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    viewer: Any = None,
    scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Redact out-of-scope epic and card activity from a board snapshot for ``viewer`` / ``exclude_private``."""
    if not isinstance(board_snap, dict):
        return board_snap
    has_records = any(
        bool(board_snap.get(bkey))
        for bkey in (
            "presence",
            "recently_completed",
            "reservations",
            "human_attention_items",
            "moderation_queue",
            "messages",
            "archives",
            "checkins",
        )
    )
    ctrl_raw = board_snap.get("control")
    if not has_records and isinstance(ctrl_raw, dict):
        has_records = any(
            bool(ctrl_raw.get(ck))
            for ck in ("reason", "resume_message", "paused_by", "resumed_by", "checkins")
        )
    if not has_records:
        return board_snap
    eff_scope = scope if scope is not None else collect_private_board_scope(
        repo_root,
        config_path=config_path,
        extra_streams_path=extra_streams_path,
        viewer=viewer,
    )
    eff_viewer = viewer if viewer is not None else (eff_scope.get("viewer") if isinstance(eff_scope, dict) else None)
    has_explicit_hidden_scope = any(
        _is_explicit_record_scope_hidden(row, viewer=eff_viewer)
        for bkey in ("presence", "recently_completed", "reservations", "human_attention_items", "moderation_queue", "messages", "archives")
        for row in (board_snap.get(bkey) if isinstance(board_snap.get(bkey), list) else ())
    )
    if not (
        has_explicit_hidden_scope
        or eff_scope.get("fail_closed")
        or eff_scope.get("priv_epic_names")
        or eff_scope.get("priv_card_uids")
        or eff_scope.get("priv_card_ids")
        or eff_scope.get("priv_rel_paths")
        or eff_scope.get("token_re") is not None
    ):
        fast_redacted: dict[str, Any] | None = None
        for bkey in (
            "presence",
            "recently_completed",
            "reservations",
            "human_attention_items",
            "moderation_queue",
            "messages",
        ):
            rows_fast = board_snap.get(bkey)
            if not isinstance(rows_fast, list) or not rows_fast:
                continue
            changed = False
            new_rows_fast: list[Any] = []
            for row in rows_fast:
                if _is_broadcast_control_directive_row(row):
                    scrubbed = redact_broadcast_directive_for_private(row, eff_scope)
                    if scrubbed is not row:
                        changed = True
                    new_rows_fast.append(scrubbed)
                else:
                    new_rows_fast.append(row)
            if changed:
                if fast_redacted is None:
                    fast_redacted = dict(board_snap)
                fast_redacted[bkey] = new_rows_fast
        arcs_fast = board_snap.get("archives")
        if isinstance(arcs_fast, list) and arcs_fast:
            changed_arc = False
            new_arcs_fast: list[Any] = []
            for row in arcs_fast:
                san = sanitize_archive_entry_for_private(repo_root, row, eff_scope, skip_chunk_scan=True)
                if san is None:
                    changed_arc = True
                    continue
                if san != row:
                    changed_arc = True
                new_arcs_fast.append(san)
            if changed_arc:
                if fast_redacted is None:
                    fast_redacted = dict(board_snap)
                fast_redacted["archives"] = new_arcs_fast
        return fast_redacted if fast_redacted is not None else board_snap
    scope = dict(eff_scope)
    if eff_viewer is not None:
        scope["viewer"] = eff_viewer
    redacted = dict(board_snap)
    is_fail_closed = bool(scope.get("fail_closed"))
    for bkey in ("presence", "recently_completed", "reservations", "human_attention_items", "moderation_queue"):
        rows_b = redacted.get(bkey)
        if isinstance(rows_b, list):
            kept_rows_b: list[Any] = []
            for row in rows_b:
                if not is_fail_closed and _is_broadcast_control_directive_row(row):
                    kept_rows_b.append(redact_broadcast_directive_for_private(row, scope))
                    continue
                if not is_board_record_private(row, scope, viewer=eff_viewer):
                    kept_rows_b.append(row)
            redacted[bkey] = kept_rows_b
    if isinstance(redacted.get("moderation_queue"), list):
        redacted["moderation_queue_count"] = sum(
            1 for row in redacted["moderation_queue"]
            if isinstance(row, dict)
            and str(row.get("approval_state") or "pending_moderation").strip().lower() == "pending_moderation"
        )
    if isinstance(redacted.get("human_attention_items"), list):
        redacted["unread_human_count"] = sum(
            1 for row in redacted["human_attention_items"]
            if isinstance(row, dict)
            and (bool(row.get("unread")) if "unread" in row else not bool(row.get("read", False)))
        )
    if isinstance(redacted.get("presence"), list):
        redacted["active_count"] = sum(
            1 for row in redacted["presence"]
            if isinstance(row, dict)
            and bool(row.get("is_active", row.get("status") in ("active", "paused")))
        )
    ctrl_b = redacted.get("control")
    if isinstance(ctrl_b, dict):
        ctrl_copy = dict(ctrl_b)
        if ctrl_copy.get("reason") and is_board_record_private({"message": ctrl_copy.get("reason")}, scope):
            ctrl_copy["reason"] = "[redacted private pause reason]"
        if ctrl_copy.get("resume_message") and is_board_record_private({"message": ctrl_copy.get("resume_message")}, scope):
            ctrl_copy["resume_message"] = "[redacted private resume message]"
        if ctrl_copy.get("paused_by") and is_board_record_private({"message": ctrl_copy.get("paused_by")}, scope):
            ctrl_copy["paused_by"] = "[redacted]"
        if ctrl_copy.get("resumed_by") and is_board_record_private({"message": ctrl_copy.get("resumed_by")}, scope):
            ctrl_copy["resumed_by"] = "[redacted]"
        raw_ck = ctrl_copy.get("checkins")
        if isinstance(raw_ck, dict):
            ctrl_copy["checkins"] = {
                k: v for k, v in raw_ck.items()
                if isinstance(v, dict)
                and not is_board_record_private(v, scope)
                and not is_board_record_private({"message": str(k)}, scope)
            }
        redacted["control"] = ctrl_copy
    top_ck = redacted.get("checkins")
    if isinstance(top_ck, dict):
        redacted["checkins"] = {
            k: v for k, v in top_ck.items()
            if isinstance(v, dict)
            and not is_board_record_private(v, scope)
            and not is_board_record_private({"message": str(k)}, scope)
        }
    msgs_b = redacted.get("messages")
    if isinstance(msgs_b, list):
        kept_msgs: list[Any] = []
        for row in msgs_b:
            if not is_fail_closed and _is_broadcast_control_directive_row(row):
                kept_msgs.append(redact_broadcast_directive_for_private(row, scope))
                continue
            if not is_board_record_private(row, scope):
                kept_msgs.append(row)
        removed_msgs = len(msgs_b) - len(kept_msgs)
        redacted["messages"] = kept_msgs
        if removed_msgs > 0 and isinstance(redacted.get("total_messages"), int):
            redacted["total_messages"] = max(len(kept_msgs), redacted["total_messages"] - removed_msgs)
        kept_ids = {
            str(m.get("id") or "")
            for m in kept_msgs
            if isinstance(m, dict) and m.get("id")
        }
        if isinstance(redacted.get("pinned_message_ids"), list):
            filtered_pids = [
                str(pid)
                for pid in redacted["pinned_message_ids"]
                if pid and str(pid) in kept_ids
            ]
            redacted["pinned_message_ids"] = filtered_pids
            redacted["pinned_critical_count"] = len(filtered_pids)
        if "last_msg_id" in redacted:
            redacted["last_msg_id"] = (
                str(kept_msgs[-1].get("id") or "")
                if kept_msgs and isinstance(kept_msgs[-1], dict)
                else ""
            )
    arcs_b = redacted.get("archives")
    if isinstance(arcs_b, list):
        kept_arcs: list[Any] = []
        removed_arc_msgs = 0
        for row in arcs_b:
            orig_cnt = int(row.get("count") or 0) if isinstance(row, dict) else 0
            sanitized_arc = sanitize_archive_entry_for_private(repo_root, row, scope)
            if sanitized_arc is None:
                removed_arc_msgs += orig_cnt
                continue
            new_cnt = int(sanitized_arc.get("count") or 0)
            if orig_cnt > new_cnt:
                removed_arc_msgs += (orig_cnt - new_cnt)
            kept_arcs.append(sanitized_arc)
        redacted["archives"] = kept_arcs
        if removed_arc_msgs > 0 and isinstance(redacted.get("archived_messages_count"), int):
            redacted["archived_messages_count"] = max(0, redacted["archived_messages_count"] - removed_arc_msgs)
    return redacted


def _repo_rel_evidence_candidate(epic_obj: Any, repo_root: Path | None, candidate: str) -> str | None:
    if repo_root is None:
        return None
    try:
        cand_ep = (epic_obj.root / candidate).resolve()
        if cand_ep.is_relative_to(repo_root.resolve()):
            return cand_ep.relative_to(repo_root.resolve()).as_posix()
    except Exception:  # noqa: BLE001
        pass
    return None


def _is_git_untracked_or_ignored(repo_root: Path, rel_paths: list[str]) -> bool:
    """Return True if none of ``rel_paths`` is tracked in git index (or any is gitignored)."""
    import subprocess

    cands = [p for p in rel_paths if p]
    if not cands:
        return False
    try:
        try:
            import cns_worktree as _cns_wt
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
    except ImportError:
        _cns_wt = None
    if _cns_wt is not None:
        try:
            if _cns_wt.resolve_git_common_dir(repo_root) is None:
                return False
        except Exception:
            return False
    if any(_is_gitignored(repo_root, p) for p in cands):
        return True
    try:
        git_dir_chk = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if git_dir_chk.returncode != 0 or git_dir_chk.stdout.strip().lower() != "true":
            return False
        for rel_p in cands:
            ls_proc = subprocess.run(
                ["git", "-C", str(repo_root), "ls-files", "--error-unmatch", "--", rel_p],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            if ls_proc.returncode == 0:
                return False
        return True
    except Exception:  # noqa: BLE001
        return False


def _legacy_evidence_path_aliases(candidate: str) -> list[str]:
    """Return canonical SwarmCNS path aliases for legacy EOS evidence references in historical epics."""
    norm = candidate.replace("\\", "/")
    aliases: list[str] = []

    def _add(val: str) -> None:
        if val and val != norm and val not in aliases:
            aliases.append(val)

    # Exact historical top-level renames
    exact_map = {
        "specs/EOS_HOME.md": "specs/CNS_HOME.md",
        "framework/EOS_ASSISTANT_KNOWLEDGE.md": "framework/CNS_ASSISTANT_KNOWLEDGE.md",
        "framework/site_assets/eos-widget.js": "framework/site_assets/cns-widget.js",
        "scripts/check_eos_invariants.py": "scripts/check_cns_invariants.py",
        "scripts/export_eos_tables_to_lean.py": "scripts/export_cns_tables_to_lean.py",
        "formal/lean/EOSFormal.lean": "formal/lean/CnsFormal.lean",
        "eos/eos_repo_config.yaml": "cns/cns_repo_config.yaml",
        "eos/cns_repo_config.yaml": "cns/cns_repo_config.yaml",
    }
    if norm in exact_map:
        _add(exact_map[norm])

    # Prefix/pattern renames across framework/, instructions/, formal/, tests/, examples/, plugins/, actions/
    replacements = [
        (r"^framework/eos_templates/constitution/EOS_AI_CONSTITUTION\.md$", "framework/cns_templates/constitution/CNS_AI_CONSTITUTION.md"),
        (r"^framework/eos_templates/constitution/eos_ai_constitution\.yaml$", "framework/cns_templates/constitution/cns_ai_constitution.yaml"),
        (r"^framework/eos_templates/", "framework/cns_templates/"),
        (r"^framework/eos_([a-z0-9_]+\.py)$", r"framework/cns_\1"),
        (r"^instructions/EOS_([A-Z0-9_]+\.md)$", r"instructions/CNS_\1"),
        (r"^examples/ci/eos-([a-z0-9_.-]+)$", r"examples/ci/cns-\1"),
        (r"^tests/test_eos_([a-z0-9_]+\.py)$", r"tests/test_cns_\1"),
        (r"^formal/lean/EOSFormal/", "formal/lean/CnsFormal/"),
        (r"^formal/tla/EOS([A-Za-z0-9_.-]+)$", r"formal/tla/Cns\1"),
        (r"^eos_pkg/", "swarmcns_pkg/"),
        (r"^actions/eos-proof-check/", "actions/cns-proof-check/"),
        (r"^plugins/antigravity-eos/", "plugins/antigravity-swarmcns/"),
        (r"^plugins/claude-eos/", "plugins/claude-swarmcns/"),
        (r"^plugins/hermes-eos/", "plugins/hermes-swarmcns/"),
        (r"^_eos/", "_cns/"),
        (r"^_cns/", "_eos/"),
    ]
    for pat, repl in replacements:
        cand = re.sub(pat, repl, norm)
        _add(cand)
    return aliases


def _check_card_evidence(
    epic_mod: Any,
    epic_obj: Any,
    card: Any,
    *,
    tracked_only: bool = False,
    repo_root: Path | None = None,
    ignored_paths: set[str] | None = None,
    require_hashes: bool = False,
    require_committed_receipts: bool = False,
    unhashed_out: list[str] | None = None,
    epic_closed: bool | None = None,
) -> tuple[bool, list[str]]:
    evidence_refs = card.lst("evidence")
    if not evidence_refs:
        return (False, [])
    reasons: list[str] = []
    recorded_map = card.meta.get("evidence_hashes") if isinstance(getattr(card, "meta", None), dict) else None
    recorded_hashes: dict[str, str] = (
        {str(k): str(v) for k, v in recorded_map.items() if k is not None and v is not None}
        if isinstance(recorded_map, dict)
        else {}
    )
    is_done_card = getattr(card, "status", "") == "done"
    closed_flag = _is_epic_closed(epic_obj) if epic_closed is None else bool(epic_closed)
    epic_root_resolved = epic_obj.root.resolve()
    verify_receipt_refs: list[str] = []
    present_verify_receipts: list[str] = []
    ignored_verify_receipts: list[str] = []
    untracked_verify_receipts: list[str] = []

    def _verify_hash(raw_ref: str, cand_token: str, resolved_path: Path) -> None:
        if not is_done_card:
            return
        # On explicitly closed/complete epics, epic-local artifacts (evidence/, snapshots/, specs/)
        # stay hash-locked forever, while shared living repo files outside the epic (e.g. README.md,
        # CHANGELOG.md, src/) are allowed to evolve in later epics without breaking CI.
        try:
            is_epic_local = resolved_path.resolve().is_relative_to(epic_root_resolved)
        except Exception:  # noqa: BLE001
            is_epic_local = False
        if closed_flag and not is_epic_local:
            return
        expected_raw = recorded_hashes.get(cand_token) or recorded_hashes.get(raw_ref)
        if expected_raw is None:
            msg = f"unhashed legacy evidence path: {cand_token}"
            if unhashed_out is not None:
                unhashed_out.append(cand_token)
            if require_hashes:
                reasons.append(msg)
            return
        try:
            actual_raw = epic_mod.hash_evidence_target(resolved_path, repo_root=repo_root)
            norm_expected = epic_mod.normalize_evidence_digest(expected_raw)
            norm_actual = epic_mod.normalize_evidence_digest(actual_raw)
        except Exception as exc:  # noqa: BLE001
            reasons.append(f"unreadable evidence path: {cand_token} ({exc})")
            return
        if norm_actual != norm_expected:
            reasons.append(
                f"modified evidence file (hash mismatch): {cand_token} "
                f"(recorded {norm_expected[:12]}, current {norm_actual[:12]})"
            )

    for ref in evidence_refs:
        raw = ref.strip()
        candidate = _evidence_candidate_token(raw)
        if candidate is None:
            continue
        is_verify_log = bool(_VERIFY_RECEIPT_NAME_RE.match(Path(candidate).name))
        if is_verify_log:
            verify_receipt_refs.append(candidate)
        # External user-config paths (e.g. ~/.gemini/...) are outside the repo; skip in CI tracked-only mode.
        cand_path = Path(candidate).expanduser()
        if cand_path.is_absolute():
            if tracked_only:
                continue
            if not cand_path.exists():
                reasons.append(f"missing evidence path: {candidate}")
            else:
                _verify_hash(raw, candidate, cand_path)
            continue
        checks = [
            epic_obj.root / candidate,
            epic_obj.root / "specs" / candidate,
            epic_obj.root / "evidence" / candidate,
        ]
        if repo_root is not None:
            checks.append(repo_root / candidate)
        else:
            checks.append(epic_obj.resolve_stored(candidate))
        found_path: Path | None = next((p for p in checks if p.exists()), None)
        if found_path is None and repo_root is not None:
            fallback_p = epic_obj.resolve_stored(candidate)
            if fallback_p.exists():
                found_path = fallback_p
        if found_path is None:
            for alias_cand in _legacy_evidence_path_aliases(candidate):
                alias_checks = [
                    epic_obj.root / alias_cand,
                    epic_obj.root / "specs" / alias_cand,
                    epic_obj.root / "evidence" / alias_cand,
                ]
                if repo_root is not None:
                    alias_checks.append(repo_root / alias_cand)
                else:
                    alias_checks.append(epic_obj.resolve_stored(alias_cand))
                alias_found = next((p for p in alias_checks if p.exists()), None)
                if alias_found is not None:
                    found_path = alias_found
                    break
        if found_path is None:
            found_path = epic_mod.resolve_evidence_path(epic_obj, candidate, repo_root=repo_root)
        if found_path is None:
            if tracked_only and repo_root is not None:
                repo_rel_cand = _repo_rel_evidence_candidate(epic_obj, repo_root, candidate)
                if ignored_paths is not None:
                    is_ignored = candidate in ignored_paths or (repo_rel_cand is not None and repo_rel_cand in ignored_paths)
                else:
                    is_ignored = _is_gitignored(repo_root, candidate) or (
                        repo_rel_cand is not None and _is_gitignored(repo_root, repo_rel_cand)
                    )
                if is_ignored:
                    if is_verify_log:
                        ignored_verify_receipts.append(candidate)
                    continue
            hint = ""
            if candidate.endswith(".py"):
                pkg_init = candidate[:-3] + "/__init__.py"
                if any((base / pkg_init).exists() for base in (epic_obj.root, epic_obj.resolve_stored("."))):
                    hint = f" (package split? found {pkg_init})"
            reasons.append(f"missing evidence path: {candidate}{hint}")
        else:
            if is_verify_log:
                present_verify_receipts.append(candidate)
                if require_committed_receipts and repo_root is not None:
                    rel_cands: list[str] = []
                    try:
                        res_f = found_path.resolve()
                        res_r = repo_root.resolve()
                        if res_f.is_relative_to(res_r):
                            rel_cands.append(res_f.relative_to(res_r).as_posix())
                    except Exception:  # noqa: BLE001
                        pass
                    if candidate not in rel_cands:
                        rel_cands.append(candidate)
                    if _is_git_untracked_or_ignored(repo_root, rel_cands):
                        untracked_verify_receipts.append(candidate)
            _verify_hash(raw, candidate, found_path)

    if is_done_card and (require_hashes or require_committed_receipts) and verify_receipt_refs:
        if tracked_only and ignored_verify_receipts and not present_verify_receipts:
            reasons.append(
                f"gitignored/untracked verification receipt(s) absent in tracked-only mode: "
                f"{', '.join(ignored_verify_receipts)}"
            )
        elif (
            require_committed_receipts
            and untracked_verify_receipts
            and len(untracked_verify_receipts) == len(present_verify_receipts)
            and not ignored_verify_receipts
        ):
            reasons.append(
                f"uncommitted/gitignored verification receipt(s) require committed proof: "
                f"{', '.join(untracked_verify_receipts)}"
            )
    return bool(reasons), reasons


def _compute_dag_layout(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> None:
    """Annotate DAG nodes in place with topological ``depth`` and ``critical_path``."""
    by_uid = {n["uid"]: n for n in nodes}
    dep_edges = [
        e for e in edges
        if e["rel"] in ("depends_on", "moved_to")
        and e["from"] in by_uid
        and e["to"] in by_uid
        and e["from"] != e["to"]
    ]

    # Edge convention in EOS: card A depends_on B -> B must finish before A.
    # For left-to-right flow, prereq (to) -> dependent (from).
    prereqs: dict[str, list[str]] = collections.defaultdict(list)
    dependents: dict[str, list[str]] = collections.defaultdict(list)
    for e in dep_edges:
        prereq = e["to"]
        dep = e["from"]
        prereqs[dep].append(prereq)
        dependents[prereq].append(dep)

    for n in nodes:
        uid = n["uid"]
        n["in_degree"] = len(prereqs.get(uid, []))
        n["out_degree"] = len(dependents.get(uid, []))
        n["depth"] = 0
        n["critical_path"] = False

    # Kahn topological order (cycle-safe)
    indeg = {uid: len(prereqs.get(uid, [])) for uid in by_uid}
    q: collections.deque[str] = collections.deque(sorted(uid for uid, d in indeg.items() if d == 0))
    order: list[str] = []
    while q:
        u = q.popleft()
        order.append(u)
        for v in dependents.get(u, []):
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    for u in order:
        p_list = prereqs.get(u, [])
        if p_list:
            by_uid[u]["depth"] = max(by_uid[p]["depth"] + 1 for p in p_list)

    # Longest open path per epic -> critical_path
    open_set = {
        uid for uid, n in by_uid.items()
        if n.get("status") in ("todo", "in_progress", "blocked")
    }
    by_epic: dict[str, list[str]] = collections.defaultdict(list)
    for uid in order:
        if uid in open_set:
            by_epic[by_uid[uid]["epic_id"]].append(uid)

    for _epic_id, epic_uids in by_epic.items():
        if not epic_uids:
            continue
        epic_set = set(epic_uids)
        best_len: dict[str, int] = {}
        best_prev: dict[str, str | None] = {}
        for uid in epic_uids:
            open_ps = [p for p in prereqs.get(uid, []) if p in epic_set]
            if not open_ps:
                best_len[uid] = 1
                best_prev[uid] = None
            else:
                winner = max(open_ps, key=lambda p: best_len.get(p, 0))
                best_len[uid] = best_len[winner] + 1
                best_prev[uid] = winner
        end_uid = max(epic_uids, key=lambda u: best_len[u])
        if best_len[end_uid] >= 2 or len(epic_uids) == 1:
            cur: str | None = end_uid
            while cur is not None:
                by_uid[cur]["critical_path"] = True
                cur = best_prev.get(cur)


def _load_knowledge_index(
    stream_cfg: dict[str, Any],
    repo_root: Path,
    stream_id: str,
    is_private: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Read optional ``knowledge.py`` sharded inventory (``CURRENT.json``)."""
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    errors: list[str] = []

    raw_path = str(stream_cfg.get("path") or "").strip()
    if not raw_path:
        return nodes, edges, stale, errors
    base = (repo_root / raw_path).resolve()
    manifest_path = base / "CURRENT.json" if base.is_dir() else base
    if not manifest_path.is_file():
        return nodes, edges, stale, errors

    try:
        manifest_txt, _ = _safe_read_text(
            manifest_path,
            max_bytes=_storage_spi().DEFAULT_MAX_ARTIFACT_BYTES,
            repo_root=repo_root,
            strict_utf8=True,
        )
        manifest = json.loads(manifest_txt)
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"knowledge index {manifest_path}: {exc}")
        return nodes, edges, stale, errors

    inv_dir = manifest_path.parent
    max_nodes = int(stream_cfg.get("max_nodes", 400))
    for shard in manifest.get("shards", []):
        shard_rel = shard.get("path", "")
        shard_file = (inv_dir / shard_rel).resolve()
        if not shard_file.is_file():
            errors.append(f"knowledge shard missing: {shard_rel}")
            continue
        if "/nodes-" in shard_rel or shard_file.name.startswith("nodes-"):
            shard_txt, _ = _safe_read_text(
                shard_file,
                max_bytes=_storage_spi().DEFAULT_MAX_ARTIFACT_BYTES,
                repo_root=repo_root,
            )
            for line in shard_txt.splitlines():
                if not line.strip() or len(nodes) >= max_nodes:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                nid = f"kg/{stream_id}/{row.get('id', '')}"
                label = row.get("name") or row.get("path") or row.get("id") or nid
                nodes.append({
                    "id": nid,
                    "label": str(label),
                    "kind": str(row.get("kind") or "knowledge"),
                    "stream_id": stream_id,
                    "status": str(row.get("coverage") or "indexed"),
                    "tags": [str(row.get("declaration_kind"))] if row.get("declaration_kind") else [],
                    "path": str((repo_root / row["path"]).resolve()) if row.get("path") else "",
                    "rel_path": str(row.get("path") or ""),
                    "stale": False,
                    "summary": f"{row.get('kind', 'node')} ({row.get('coverage', 'indexed')})",
                    "private": is_private,
                })
        elif "/edges-" in shard_rel or shard_file.name.startswith("edges-"):
            shard_txt, _ = _safe_read_text(
                shard_file,
                max_bytes=_storage_spi().DEFAULT_MAX_ARTIFACT_BYTES,
                repo_root=repo_root,
            )
            for line in shard_txt.splitlines():
                if not line.strip() or len(edges) >= max_nodes * 2:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                edges.append({
                    "from": f"kg/{stream_id}/{row.get('from', '')}",
                    "to": f"kg/{stream_id}/ref/{row.get('target_text', '')}",
                    "rel": str(row.get("rel") or "reference"),
                })
    return nodes, edges, stale, errors


def is_reassign_target_stream(stream: dict[str, Any] | Any) -> bool:
    """Return True iff ``stream`` is eligible as a custom-stream deletion reassign target.

    Built-in ``inbox`` and any ``triage_inbox`` stream are strictly excluded so
    custom-stream card deletion can never move coding cards into quarantine.
    """
    if not isinstance(stream, dict):
        return False
    sid = str(stream.get("id") or "").strip().lower()
    kind = str(stream.get("kind") or "").strip().lower()
    if sid == "inbox" or kind == "triage_inbox":
        return False
    return kind in EPIC_BACKED_REASSIGN_STREAM_KINDS


def eligible_reassign_target_streams(
    streams_list: list[dict[str, Any]],
    *,
    source_stream_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return epic-backed streams eligible as reassign targets, excluding ``inbox``/``triage_inbox``."""
    src_id = str(source_stream_id or "").strip()
    targets = [
        s for s in streams_list
        if isinstance(s, dict)
        and str(s.get("id") or "").strip() != src_id
        and is_reassign_target_stream(s)
    ]
    targets.sort(key=lambda s: (0 if str(s.get("id") or "") == "epics" else 1))
    return targets


def _resolve_triage_inbox_rel_path(root: Path) -> str:
    """Resolve relative repository path for the built-in ``triage_inbox`` stream."""
    try:
        import cns_intake as _eos_intake
        inbox_dir = _eos_intake.resolve_triage_inbox_epic_dir(root)
        return _rel_display(inbox_dir, root)
    except Exception:
        return ".eos-local/streams/inbox"


def _ensure_builtin_inbox_stream_first(
    configured_streams: list[dict[str, Any]],
    root: Path,
) -> list[dict[str, Any]]:
    """Pin built-in quarantined ``inbox`` (``kind: triage_inbox``) at index 0 (Stream #1)."""
    inbox_entry: dict[str, Any] | None = None
    others: list[dict[str, Any]] = []
    for item in configured_streams:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("id") or "").strip().lower()
        kind = str(item.get("kind") or "").strip().lower()
        if (sid == "inbox" or kind == "triage_inbox") and inbox_entry is None:
            norm = dict(item)
            norm["id"] = sid or "inbox"
            norm["title"] = str(item.get("title") or item.get("name") or "Inbox")
            norm["name"] = norm["title"]
            norm["kind"] = "triage_inbox"
            norm["category"] = "inbox"
            norm["color"] = str(item.get("color") or STREAM_PALETTE["inbox"])
            import cns_privacy as _eos_priv
            norm["path"] = str(item.get("path") or _resolve_triage_inbox_rel_path(root))
            norm["private"] = _eos_priv._is_truthy_private_flag(item.get("private", True))
            norm["custom"] = False
            norm["deletable"] = False
            norm["auto_dispatch"] = False
            inbox_entry = norm
        else:
            others.append(item)

    if inbox_entry is None:
        inbox_entry = {
            "id": "inbox",
            "title": "Inbox",
            "name": "Inbox",
            "kind": "triage_inbox",
            "category": "inbox",
            "color": STREAM_PALETTE["inbox"],
            "path": _resolve_triage_inbox_rel_path(root),
            "private": True,
            "custom": False,
            "deletable": False,
            "auto_dispatch": False,
            "description": "Quarantined untrusted intake drops awaiting human triage.",
            "_builtin_synthetic": True,
        }
    return [inbox_entry, *others]


def _resolve_configured_streams(
    root: Path,
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load streams config and merge auto-discovered streams when enabled."""
    cfg = cns_config.load_streams_config(
        base_config_path=config_path,
        extra_config_path=extra_streams_path,
        repo_root=root,
    )
    configured_streams: list[dict[str, Any]] = list(cfg.get("streams") or [])
    configured_streams = _ensure_builtin_inbox_stream_first(configured_streams, root.resolve())
    auto_discover = cfg.get("auto_discover")
    has_primary = bool(cfg.get("has_primary_streams", any(not s.get("_builtin_synthetic") for s in configured_streams)))
    if auto_discover is True or (auto_discover is not False and not has_primary):
        claimed = _collect_claimed_epic_dirs(configured_streams, root.resolve())
        discovered = _auto_discover_streams(root, exclude_dirs=claimed)
        existing_paths = {str(s.get("path") or "").strip("/") for s in configured_streams if s.get("path")}
        existing_ids = {str(s.get("id") or "").strip() for s in configured_streams}
        for ds in discovered:
            dpath = str(ds.get("path") or "").strip("/")
            if ds["id"] in existing_ids or (dpath and dpath in existing_paths):
                continue
            configured_streams.append(ds)
    return cfg, configured_streams


def collect_repo_snapshot(
    repo_root: Path | str,
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
    is_static_export: bool = False,
    tracked_only: bool = False,
    epic_mod: Any | None = None,
    today: date | None = None,
    lite: bool = False,
    include_post_upgrade_notice: bool = True,
) -> dict[str, Any]:
    """Scan all configured or auto-discovered SwarmCNS streams and return a unified snapshot.

    ``include_post_upgrade_notice=False`` skips the (potentially slow) synchronous
    post-upgrade hygiene scan; long-lived servers such as ``site serve`` compute it
    off the request path and expose it via ``GET /api/doctor/notice``.
    """
    if epic_mod is None:
        import epic as epic_mod  # local import avoids circular startup import

    cs = _storage_spi()
    eff_viewer = _resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    import cns_privacy as _cns_priv  # local import avoids circular startup import

    with _snapshot_scoped_caches(epic_mod), _cns_priv.repo_scan_scope():
        return _collect_repo_snapshot_impl(
            repo_root,
            config_path=config_path,
            extra_streams_path=extra_streams_path,
            exclude_private=False,
            viewer=eff_viewer,
            tracked_only=tracked_only,
            epic_mod=epic_mod,
            today=today,
            lite=lite,
            include_post_upgrade_notice=include_post_upgrade_notice,
        )


def _collect_repo_snapshot_impl(
    repo_root: Path | str,
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    exclude_private: bool = False,
    viewer: Any = None,
    tracked_only: bool = False,
    epic_mod: Any,
    today: date | None = None,
    lite: bool = False,
    include_post_upgrade_notice: bool = True,
) -> dict[str, Any]:
    cs = _storage_spi()
    eff_viewer = _resolve_viewer_context(
        viewer=viewer,
        exclude_private=True if (exclude_private and viewer is None) else (True if exclude_private else None),
        default_exclude_private=bool(exclude_private),
    )
    explicit_exclude_private = bool(exclude_private)
    exclude_private = bool(
        eff_viewer.is_static_export or not eff_viewer.can_see(cs.SCOPE_LOCAL_PRIVATE)
    )

    root = Path(repo_root).expanduser().resolve()
    today_date = today or date.today()
    cfg, configured_streams = _resolve_configured_streams(
        root,
        config_path=config_path,
        extra_streams_path=extra_streams_path,
    )
    import cns_security as _eos_security
    import cns_privacy as _eos_priv

    repo_full_cfg = cns_config.load_repo_config(config_path, repo_root=root)
    snap_mount_id = str(getattr(cs, "DEFAULT_MOUNT", "default"))
    snap_backend_id = str(getattr(cs, "DEFAULT_BACKEND", "git_plain"))
    snap_mount_count = 1
    snap_is_posix = True
    try:
        _snap_reg = cs.StoreRegistry.for_repo(root, config=repo_full_cfg)
        _snap_mounts = list(_snap_reg.list_mounts())
        if _snap_mounts:
            snap_mount_count = len(_snap_mounts)
        _default_prov = _snap_reg.get_provider(snap_mount_id)
        if _default_prov is not None:
            snap_mount_id = str(getattr(_default_prov, "mount_id", None) or snap_mount_id)
            _default_caps = _default_prov.capabilities()
            snap_backend_id = str(_default_caps.backend_id)
            snap_is_posix = bool(_default_caps.posix_path_backed)
    except Exception:  # noqa: BLE001
        snap_is_posix = True
    privacy_policy = _eos_priv.load_privacy_policy(root)
    snapshot_mount_ok, snapshot_mount_roots = _load_mount_scope_roots(root, cfg_doc=repo_full_cfg)
    snapshot_sidecar_map: dict[str, str] = {}
    snapshot_sidecar_failed = False
    try:
        snapshot_sidecar_map = _load_sidecar_scope_map(root)
    except Exception:  # noqa: BLE001 — fail closed on symlink/corrupt sidecar
        snapshot_sidecar_failed = True
    sidecar_sig = (
        snapshot_sidecar_failed,
        _epic_scope_env_sig(root, include_all_mounts=True),
    )
    team_cfg = cns_config.load_team_config(repo_full_cfg)
    local_identity = cns_config.resolve_local_identity(root, repo_full_cfg)
    local_handle = str(local_identity.get("handle") or "").strip()

    today_str = today_date.isoformat()
    cfg_sig = json.dumps(
        {
            "local_handle": local_handle,
            "team": repo_full_cfg.get("team") if isinstance(repo_full_cfg, dict) else None,
            "privacy_policy": privacy_policy,
            "mount_scope_roots": [[str(p), s] for p, s in snapshot_mount_roots],
            "mount_scope_failed": not snapshot_mount_ok,
        },
        sort_keys=True,
        default=str,
    )
    cfg_for_mods = repo_full_cfg if repo_full_cfg else None
    try:
        snapshot_card_ref_re = cns_config.card_id_ref_re(
            repo_root=root,
            config=cfg_for_mods,
            include_modules=True,
            include_local=not exclude_private,
        )
    except Exception:
        snapshot_card_ref_re = CARD_ID_REF_RE
    try:
        snapshot_mod_hooks = cns_config.module_hooks(repo_root=root, config=cfg_for_mods)
    except Exception:  # noqa: BLE001
        snapshot_mod_hooks = []

    custom_storage_bases = (
        (root / "specs" / "STREAMS").resolve(),
        (root / ".cns-local" / "streams").resolve(),
        (root / ".eos-local" / "streams").resolve(),
    )
    priv_stream_fast_path = (
        getattr(getattr(_eos_priv, "is_epic_in_private_stream", None), "__module__", "") == "cns_privacy"
        and hasattr(_eos_priv, "_load_all_configured_streams")
        and hasattr(_eos_priv, "_stream_paths")
        and hasattr(_eos_priv, "DEFAULT_PRIVATE_STORAGE_ROOT")
    )
    priv_stream_targets: list[tuple[Path, tuple[int, int], bool]] = []
    priv_storage_bases: tuple[Path, ...] = ()
    if priv_stream_fast_path:
        for ps in _eos_priv._load_all_configured_streams(root):
            ps_priv = (
                _claim_truthy(ps.get("private"))
                or _claim_truthy(ps.get("is_private"))
                or _claim_truthy(ps.get("local_private"))
            )
            for rel_p in _eos_priv._stream_paths(ps, root):
                try:
                    t_res = (root / rel_p).resolve()
                except OSError:
                    continue
                priv_stream_targets.append((t_res, (len(t_res.parts), 1 if ps_priv else 0), ps_priv))
        priv_root_rel = str(privacy_policy.get("private_storage_root") or _eos_priv.DEFAULT_PRIVATE_STORAGE_ROOT)
        priv_storage_bases = tuple(
            b.resolve()
            for b in (
                root / ".cns-local" / "streams",
                root / ".eos-local" / "streams",
                root / priv_root_rel,
                root / "internal" / "founder-private",
            )
        )

    streams_out: list[dict[str, Any]] = []
    epics_out: list[dict[str, Any]] = []
    items_out: list[dict[str, Any]] = []
    decisions_out: list[dict[str, Any]] = []
    dag_nodes: list[dict[str, Any]] = []
    dag_edges: list[dict[str, Any]] = []
    kg_nodes: dict[str, dict[str, Any]] = {}
    kg_edges: list[dict[str, Any]] = []
    stale_evidence_out: list[dict[str, Any]] = []
    awaiting_owner_out: list[dict[str, Any]] = []
    overdue_ledger_out: list[dict[str, Any]] = []
    owner_inbox_out: list[dict[str, Any]] = []
    chronology_static_out: list[dict[str, Any]] = []
    parse_errors: list[str] = []

    seen_epic_dirs: set[Path] = set()
    claimed_epic_dirs: set[Path] = _collect_claimed_epic_dirs(configured_streams, root)
    private_streams_omitted = 0

    def _file_iso_date(path_val: Any) -> str:
        if not path_val:
            return ""
        try:
            st = Path(str(path_val)).stat()
            return datetime.fromtimestamp(st.st_mtime).astimezone().strftime("%Y-%m-%d %H:%M")
        except OSError:
            return ""

    def _norm_sort_date(raw: Any) -> str:
        s = str(raw or "").strip()
        if not s:
            return ""
        m = re.search(r"(\d{4}-\d{2}-\d{2})(?:[T\s]+(\d{1,2}:\d{2}))?", s)
        if m:
            day = m.group(1)
            tm = m.group(2)
            if tm:
                hh, mm = tm.split(":")
                return f"{day} {int(hh):02d}:{mm}"
            return f"{day} 00:00"
        m_dec = re.match(r"^D-(\d{4})(\d{2})(\d{2})-", s)
        if m_dec:
            return f"{m_dec.group(1)}-{m_dec.group(2)}-{m_dec.group(3)} 00:00"
        return ""

    def _fuse_date_and_mtime(declared_raw: Any, path_val: Any) -> str:
        """Prefer declared semantic date, fusing local HH:MM from mtime when on the same day.

        Prevents git-checkout mtimes from making old untouched cards look brand-new, while
        still preserving exact minute ordering for cards/files updated today.
        """
        declared = _norm_sort_date(declared_raw)
        mtime = _file_iso_date(path_val)
        if declared:
            if not declared.endswith(" 00:00"):
                return declared
            if mtime and mtime[:10] == declared[:10]:
                return mtime
            return declared
        return mtime

    def _epic_num(epic_id: str) -> int:
        m = re.search(r"EPIC_(\d+)", str(epic_id or ""), re.IGNORECASE)
        return int(m.group(1)) if m else 0

    def _add_kg_node(node: dict[str, Any]) -> None:
        if not node.get("updated_at"):
            node["updated_at"] = _file_iso_date(node.get("path"))
        kg_nodes.setdefault(node["id"], node)

    def _ingest_epic(
        ep_dir: Path,
        *,
        stream_id: str,
        stream_title: str,
        category: str,
        is_private: bool,
        stream_kind: str = "delivery_epic",
        stream_visibility: str = "public",
    ) -> int:
        resolved = ep_dir if ep_dir.is_absolute() else ep_dir.resolve()
        if resolved in seen_epic_dirs:
            return 0
        seen_epic_dirs.add(resolved)

        ep_meta_dir = cns_config.resolve_epic_meta_dir(resolved)
        has_audit_claims = any(
            ((resolved / m / "audit" / "claims.yaml").is_file() or (resolved / m / "audit" / "AUTHORITY.json").is_file())
            for m in ("_cns", "_eos")
        )
        ep_fp = _epic_fingerprint(resolved, root, today_str)
        viewer_scope_key = _viewer_cache_scope_key(root, eff_viewer)
        viewer_ingest_key = (
            viewer_scope_key,
            str(resolved),
            stream_id,
            stream_title,
            category,
            stream_kind,
            is_private,
            bool(exclude_private),
            lite,
            tracked_only,
            cfg_sig,
            sidecar_sig,
            ep_fp,
        )
        cached_ing = None
        _is_bound_non_default = bool(
            snapshot_mount_ok
            and hasattr(epic_mod, "_resolve_epic_store_binding")
            and epic_mod._resolve_epic_store_binding(epic_mod.Epic(resolved), repo_root=root) is not None
        )
        if not has_audit_claims and snap_is_posix and not _is_bound_non_default and not snapshot_sidecar_failed and snapshot_mount_ok:
            with _STREAM_CACHE_LOCK:
                cached_ing = _EPIC_INGEST_CACHE.get(viewer_ingest_key)
        if cached_ing is not None and cached_ing[0] == ep_fp:
            ev_sigs: tuple[tuple[str, tuple[int, int, int] | None], ...] = cached_ing[1]
            if all(_stat_sig(Path(p)) == sig for p, sig in ev_sigs):
                (
                    _fp,
                    _ev,
                    c_count,
                    c_epics,
                    c_items,
                    c_decs,
                    c_dnodes,
                    c_dedges,
                    c_kgnodes,
                    c_kgedges,
                    c_stale,
                    c_await,
                    c_overdue,
                    c_errs,
                    c_inbox,
                    c_chron,
                ) = cached_ing
                epics_out.extend(dict(e) for e in c_epics)
                items_out.extend(dict(it) for it in c_items)
                decisions_out.extend(dict(d) for d in c_decs)
                dag_nodes.extend(dict(dn) for dn in c_dnodes)
                dag_edges.extend(dict(de) for de in c_dedges)
                for kn_id, kn_val in c_kgnodes:
                    kg_nodes.setdefault(kn_id, dict(kn_val))
                kg_edges.extend(dict(ke) for ke in c_kgedges)
                stale_evidence_out.extend(dict(se) for se in c_stale)
                awaiting_owner_out.extend(dict(aw) for aw in c_await)
                overdue_ledger_out.extend(dict(ov) for ov in c_overdue)
                parse_errors.extend(c_errs)
                owner_inbox_out.extend(dict(oi) for oi in c_inbox)
                chronology_static_out.extend(dict(ch) for ch in c_chron)
                return c_count

        snap_idx = (
            len(epics_out),
            len(items_out),
            len(decisions_out),
            len(dag_nodes),
            len(dag_edges),
            len(kg_edges),
            len(stale_evidence_out),
            len(awaiting_owner_out),
            len(overdue_ledger_out),
            len(parse_errors),
            len(owner_inbox_out),
            len(chronology_static_out),
        )
        kg_keys_before = set(kg_nodes.keys())

        try:
            ep = epic_mod.load_epic(resolved)
        except Exception as exc:
            parse_errors.append(f"{_rel_display(resolved, root)}: {exc}")
            return 0

        if snapshot_sidecar_failed or not snapshot_mount_ok:
            return 0
        ep_sc_floor: str | None = None
        _cs_git_sc_ing: Any = None
        if snapshot_mount_roots:
            ep_mnt_floor = _mount_default_scope_for_path(resolved, snapshot_mount_roots, repo_root=root)
            if ep_mnt_floor is not None:
                ep_sc_floor = ep_mnt_floor
        if snapshot_sidecar_map:
            import cns_storage_git as _cs_git_sc_ing

            ep_rel_sc = _rel_display(resolved, root).replace("\\", "/").strip("/")
            ep_sc_sc_floor = _sidecar_epic_scope_floor(snapshot_sidecar_map, ep_rel_sc, _cs_git_sc_ing)
            if ep_sc_sc_floor is not None:
                ep_sc_floor = (
                    ep_sc_sc_floor
                    if ep_sc_floor is None
                    else _cs_git_sc_ing._clamp_boundary_scope(ep_sc_floor, ep_sc_sc_floor)
                )
        if ep_sc_floor is not None and not eff_viewer.can_see(ep_sc_floor):
            return 0

        epic_md = ep.eos / "EPIC.md"
        epic_meta: dict[str, Any] = {}
        epic_title = ep.name
        epic_scope = ""
        epic_closed_flag = False
        epic_read_scope_id: str | None = None
        raw_epic_loaded: str | None = None
        if epic_md.is_file():
            try:
                raw_epic_loaded, _trunc_ep, epic_read_scope_id = _safe_read_text_with_scope(
                    epic_md, repo_root=root, viewer=eff_viewer, skip_cache=True
                )
            except (cs.ArtifactLockedError, cs.ArtifactRedactedError, cs.PathEscapeError):
                return 0
        elif hasattr(epic_mod, "_epic_meta_read_text"):
            raw_epic_loaded = epic_mod._epic_meta_read_text(ep, "EPIC.md", viewer=eff_viewer, repo_root=root)
        if raw_epic_loaded is not None:
            epic_meta, epic_body = _split_front_matter(raw_epic_loaded)
            t_fallback, _h, exc_txt = _extract_title_and_headings(epic_body, ep.name)
            epic_title = str(epic_meta.get("title") or t_fallback or ep.name)
            epic_scope = str(epic_meta.get("scope") or exc_txt or "")
            epic_closed_flag = re.search(
                r"(?m)^status\s*:\s*['\"]?(complete|superseded)['\"]?\s*$",
                raw_epic_loaded[:2048],
            ) is not None

        if priv_stream_fast_path:
            best_key = (-1, -1)
            owning_private = False
            for t_res, cand_key, ps_priv in priv_stream_targets:
                if resolved == t_res or resolved.is_relative_to(t_res):
                    if cand_key > best_key:
                        best_key = cand_key
                        owning_private = ps_priv
            under_priv_storage = any(resolved.is_relative_to(b) for b in priv_storage_bases)
            eff_is_private = (
                bool(is_private)
                or _is_epic_meta_private(epic_meta)
                or owning_private
                or under_priv_storage
            )
        else:
            eff_is_private = (
                bool(is_private)
                or _is_epic_meta_private(epic_meta)
                or _eos_priv.is_epic_in_private_stream(root, resolved, policy=privacy_policy)
            )
        if _cs_git_sc_ing is None:
            import cns_storage_git as _cs_git_sc_ing
        ep_scope_id = _clamp_explicit_meta_scope(
            epic_meta,
            explicit_private=bool(eff_is_private),
            cs_git_mod=_cs_git_sc_ing,
        )
        if stream_visibility:
            ep_scope_id = _cs_git_sc_ing._clamp_boundary_scope(
                ep_scope_id,
                _clamp_explicit_meta_scope({"visibility": stream_visibility}, cs_git_mod=_cs_git_sc_ing),
            )
        if epic_read_scope_id:
            ep_scope_id = _cs_git_sc_ing._clamp_boundary_scope(
                ep_scope_id, _norm_scope_preserving_conflict(epic_read_scope_id, _cs_git_sc_ing)
            )
        if ep_sc_floor is not None:
            ep_scope_id = _cs_git_sc_ing._clamp_boundary_scope(ep_scope_id, ep_sc_floor)
        if ep_scope_id in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE) and epic_meta:
            sanitized_ep_meta = dict(epic_meta)
            raw_ep_vis = sanitized_ep_meta.get("visibility")
            if isinstance(raw_ep_vis, str):
                ev_low = raw_ep_vis.strip().lower()
                if ev_low.startswith(("mount:", "tenant:", "stream:")) and cs.is_valid_scope_id(ev_low):
                    sanitized_ep_meta.pop("visibility", None)
            if _eos_priv.card_has_local_private_policy(
                sanitized_ep_meta,
                root,
                epic_root=resolved,
                policy=privacy_policy,
            ):
                ep_scope_id = cs.SCOPE_LOCAL_PRIVATE
                eff_is_private = True
        if not eff_viewer.can_see(ep_scope_id):
            return 0
        ep_output_private = bool(eff_is_private) or (
            ep_scope_id != cs.SCOPE_PUBLIC and ep_scope_id != cs.SCOPE_REPO_PRIVATE
        )

        cards, card_errs, card_extras = _load_cards_cached(ep, epic_mod, viewer=eff_viewer)
        for err in card_errs:
            parse_errors.append(f"{ep.name}: {err}")

        valid_cards = {
            cid: c
            for cid, c in cards.items()
            if not c.error and getattr(c, "read_state", "readable") == "readable"
        }
        excluded_private_cids: set[str] = set()
        card_scopes_by_cid: dict[str, str] = {}
        ep_in_priv_stream = bool(eff_is_private) or _eos_priv.is_epic_in_private_stream(
            root, resolved, policy=privacy_policy
        )
        for cid, c in list(valid_cards.items()):
            c_meta = getattr(c, "meta", None) or {}
            c_attr_scope = getattr(c, "scope_id", None)
            if _cs_git_sc_ing is None:
                import cns_storage_git as _cs_git_sc_ing
            c_scope_id = _clamp_explicit_meta_scope(
                c_meta,
                extra_scope=c_attr_scope,
                explicit_private=bool(ep_in_priv_stream or ep_scope_id == cs.SCOPE_LOCAL_PRIVATE),
                cs_git_mod=_cs_git_sc_ing,
            )
            if snapshot_sidecar_map:
                c_rel_sc = _card_rel_display(c, root)
                if c_rel_sc:
                    c_sc_floor = _sidecar_card_scope_floor(snapshot_sidecar_map, c_rel_sc, _cs_git_sc_ing)
                    if c_sc_floor is not None:
                        c_scope_id = _cs_git_sc_ing._clamp_boundary_scope(c_scope_id, c_sc_floor)
            if ep_scope_id and ep_scope_id != cs.SCOPE_PUBLIC:
                c_scope_id = _cs_git_sc_ing._clamp_boundary_scope(c_scope_id, ep_scope_id)
            if c_scope_id in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                if _eos_priv.card_has_local_private_policy(
                    c_meta,
                    root,
                    epic_root=None,
                    policy=privacy_policy,
                ):
                    c_scope_id = cs.SCOPE_LOCAL_PRIVATE
            card_scopes_by_cid[cid] = c_scope_id
            if not eff_viewer.can_see(c_scope_id):
                excluded_private_cids.add(cid)
        if excluded_private_cids:
            valid_cards = {
                cid: c for cid, c in valid_cards.items() if cid not in excluded_private_cids
            }
        for cid, c in cards.items():
            if getattr(c, "read_state", "readable") in ("locked", "redacted"):
                continue
            if c.error:
                if exclude_private and (
                    bool(eff_is_private) or _card_matches_private_policy(
                        c, privacy_policy, root, cns_priv_mod=_eos_priv
                    )
                ):
                    continue
                parse_errors.append(f"{ep.name}/{cid}: {c.error}")

        try:
            moved_map = epic_mod.moved_follow(ep, valid_cards)
        except Exception:
            moved_map = {}

        ready_list = epic_mod.ready_cards(valid_cards, None, None, moved_map)
        ready_ids = {c.id for c in ready_list}

        try:
            decisions, dec_errs = _load_decisions_cached(ep, epic_mod, viewer=eff_viewer)
        except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
            decisions, dec_errs = [], []
        for err in dec_errs:
            parse_errors.append(f"{ep.name}: {err}")

        master_doc, specs = _find_epic_specs(resolved, root, lite=lite, viewer=eff_viewer)
        last_cp = _extract_last_checkpoint(ep.eos / "STATE.md", repo_root=root, viewer=eff_viewer)
        epic_num_val = _epic_num(ep.name)
        if last_cp:
            cp_utc = normalize_et_to_utc(last_cp)
            if cp_utc:
                chronology_static_out.append({
                    "id": f"checkpoint:{ep.name}:{cp_utc}",
                    "ts_raw": last_cp,
                    "ts_utc": cp_utc,
                    "kind": "checkpoint",
                    "group": "checkpoints",
                    "epic_id": ep.name,
                    "epic_title": epic_title,
                    "stream_id": stream_id,
                    "card_id": "",
                    "uid": f"checkpoint/{ep.name}",
                    "actor": "",
                    "title": f"{ep.name} Checkpoint",
                    "summary": f"Last checkpoint: {last_cp}",
                    "status": "checkpoint",
                    "rel_path": _rel_display(ep.eos / "STATE.md", root),
                    "private": ep_output_private,
                    "scope_id": ep_scope_id,
                })

        # Audit claims (if _cns/audit or _eos/audit registry exists)
        epic_stale_claims = 0
        audit_dir = (
            _audit_state._resolve_audit_dir(ep.root)
            if _audit_state is not None
            else (ep.eos / "audit")
        )
        has_audit_registry = (audit_dir / "claims.yaml").is_file() or (audit_dir / "AUTHORITY.json").is_file()
        if _audit_state is not None and has_audit_registry:
            try:
                import cns_storage_git as _cs_git_cl

                claims_eval = _audit_state.evaluate_epic(ep.root, cards=valid_cards)
                kept_claims_eval: list[tuple[dict[str, Any], str, bool, str]] = []
                excluded_claim_ids: set[str] = set()
                claims_file_sc = audit_dir / "claims.yaml"
                auth_file_sc = audit_dir / "AUTHORITY.json"
                aud_target_sc = claims_file_sc if claims_file_sc.is_file() else auth_file_sc
                try:
                    aud_rel_sc = aud_target_sc.resolve().relative_to(root).as_posix()
                except ValueError:
                    aud_rel_sc = ""
                aud_sc_floor = (
                    _sidecar_card_scope_floor(snapshot_sidecar_map, aud_rel_sc, _cs_git_cl)
                    if (snapshot_sidecar_map and aud_rel_sc)
                    else None
                )
                for claim in claims_eval:
                    cid_str = str(claim.get("id") or "")
                    cl_vis, cl_priv, _cl_is_lp, cl_scope_id = _derive_claim_scope_and_privacy(
                        claim,
                        ep_root=ep.root,
                        ep_scope_id=ep_scope_id,
                        ep_is_private=bool(eff_is_private),
                        policy=privacy_policy,
                        repo_root=root,
                        cns_priv_mod=_eos_priv,
                        cs_mod=cs,
                        cs_git_mod=_cs_git_cl,
                    )
                    if aud_sc_floor:
                        cl_scope_id = _cs_git_cl._clamp_boundary_scope(cl_scope_id, aud_sc_floor)
                        if cl_scope_id != cs.SCOPE_PUBLIC:
                            cl_priv = True
                    if (explicit_exclude_private and cl_priv) or not eff_viewer.can_see(cl_scope_id):
                        if cid_str:
                            excluded_claim_ids.add(cid_str)
                        continue
                    kept_claims_eval.append((claim, cl_vis, cl_priv, cl_scope_id))
                for claim, cl_vis, cl_priv, cl_scope_id in kept_claims_eval:
                    cid_str = str(claim.get("id") or "")
                    c_stale = str(claim.get("binding_status") or "") == "NEEDS_REVIEW"
                    c_problems = list(claim.get("binding_problems") or claim.get("problems") or [])
                    if c_stale:
                        epic_stale_claims += 1
                        stale_evidence_out.append({
                            "uid": f"{ep.name}/claim/{cid_str}",
                            "kind": "claim",
                            "epic_id": ep.name,
                            "stream_id": stream_id,
                            "title": str(claim.get("title") or cid_str),
                            "reasons": c_problems or ["stale claim hash"],
                            "rel_path": _rel_display(audit_dir, root),
                            "private": cl_priv,
                            "scope_id": cl_scope_id,
                        })
                    claim_node_id = f"claim/{ep.name}/{cid_str}"
                    _add_kg_node({
                        "id": claim_node_id,
                        "label": f"{cid_str}: {claim.get('title', '')}",
                        "kind": "claim",
                        "epic_num": epic_num_val,
                        "stream_id": stream_id,
                        "status": str(claim.get("current_verdict") or claim.get("verdict") or "NEEDS_REVIEW"),
                        "tags": [ep.name, "claim"],
                        "path": str(audit_dir),
                        "rel_path": _rel_display(audit_dir, root),
                        "stale": c_stale,
                        "summary": str(claim.get("summary") or ""),
                        "visibility": cl_vis,
                        "private": cl_priv,
                        "scope_id": cl_scope_id,
                    })
                    kg_edges.append({"from": claim_node_id, "to": f"epic/{ep.name}", "rel": "belongs_to"})
                    for owner_cid in claim.get("owners") or []:
                        if owner_cid in excluded_private_cids:
                            continue
                        kg_edges.append({"from": claim_node_id, "to": f"card/{ep.name}/{owner_cid}", "rel": "owned_by"})
                    for dep_claim in claim.get("depends_on") or []:
                        if dep_claim in excluded_claim_ids:
                            continue
                        kg_edges.append({"from": claim_node_id, "to": f"claim/{ep.name}/{dep_claim}", "rel": "depends_on"})
                    for _hooks in snapshot_mod_hooks:
                        if hasattr(_hooks, "claim_kg_edges"):
                            kg_edges.extend(_hooks.claim_kg_edges(ep.name, claim))
            except Exception as exc:
                parse_errors.append(f"{ep.name} audit: {exc}")

        # Status counts
        counts = {s: 0 for s in epic_mod.STATUSES}
        for c in valid_cards.values():
            if c.status in counts:
                counts[c.status] += 1
        counts["total"] = len(valid_cards)
        counts["ready"] = len(ready_ids)
        counts["open_bugs"] = sum(
            1 for c in valid_cards.values()
            if epic_mod.is_bug_card(c) and c.status in epic_mod.OPEN_STATUSES
        )
        counts["total_bugs"] = sum(1 for c in valid_cards.values() if epic_mod.is_bug_card(c))

        # Compute epic recency timestamp on a single consistent local clock from checkpoint, cards, and decisions
        card_updated_map: dict[str, str] = {}
        cand_dates = [_fuse_date_and_mtime(last_cp, ep.eos / "STATE.md")]
        for _cid, _c in valid_cards.items():
            _cu = _fuse_date_and_mtime(_c.opt("updated") or _c.opt("created"), getattr(_c, "path", None))
            card_updated_map[_cid] = _cu
            cand_dates.append(_cu)
        for _d in decisions:
            cand_dates.append(_norm_sort_date(_d.fields.get("date/time (et)") or _d.fields.get("date") or _d.id))
        epic_updated_at = max((d for d in cand_dates if d), default="")

        # Epic KG node + spec KG nodes
        epic_node_id = f"epic/{ep.name}"
        _add_kg_node({
            "id": epic_node_id,
            "label": f"{ep.name} — {epic_title}",
            "kind": "epic",
            "epic_num": epic_num_val,
            "stream_id": stream_id,
            "status": (
                "blocked" if counts["blocked"] > 0 else
                "in_progress" if counts["in_progress"] > 0 else
                "todo" if counts["todo"] > 0 else
                "done" if counts["done"] > 0 and counts["deferred"] == 0 else
                "deferred" if counts["deferred"] > 0 else "empty"
            ),
            "tags": [category, stream_id],
            "path": str(resolved),
            "rel_path": _rel_display(resolved, root),
            "updated_at": epic_updated_at,
            "stale": epic_stale_claims > 0,
            "summary": epic_scope,
            "private": ep_output_private,
            "scope_id": ep_scope_id,
        })

        all_epic_specs = ([master_doc] if master_doc else []) + specs
        for sp in all_epic_specs:
            sp_node_id = f"spec/{ep.name}/{sp['id']}"
            _add_kg_node({
                "id": sp_node_id,
                "label": sp["title"],
                "kind": "spec",
                "epic_num": epic_num_val,
                "stream_id": stream_id,
                "status": "master" if sp.get("is_master") else "spec",
                "tags": [ep.name, category],
                "path": sp["path"],
                "rel_path": sp["rel_path"],
                "stale": False,
                "summary": sp.get("excerpt", ""),
                "private": ep_output_private,
                "scope_id": ep_scope_id,
            })
            kg_edges.append({"from": sp_node_id, "to": epic_node_id, "rel": "spec_of"})

        # Track decision citations from cards
        dec_cited_by: dict[str, list[str]] = collections.defaultdict(list)
        epic_stale_cards = 0

        for cid, card in valid_cards.items():
            uid = f"{ep.name}/{cid}"
            card_visibility = str(card.opt("visibility") or "").strip().lower()
            c_eff_scope_out = card_scopes_by_cid.get(cid, ep_scope_id)
            item_private = (
                bool(eff_is_private)
                or (c_eff_scope_out != cs.SCOPE_PUBLIC and c_eff_scope_out != cs.SCOPE_REPO_PRIVATE)
                or _card_matches_private_policy(
                    card, privacy_policy, root, cns_priv_mod=_eos_priv
                )
            )
            is_claimed = bool(epic_mod.is_card_claimed(card))
            if is_claimed and getattr(getattr(epic_mod, "claimed_by", None), "__module__", "") in ("epic", "framework.epic"):
                claimer = card.opt("agent") or card.opt("owner") or "active worker"
            else:
                claimer = (epic_mod.claimed_by(card) or "") if is_claimed else ""
            prio = epic_mod.card_priority(card)
            is_held = bool(epic_mod.is_card_held(card))
            hold_reason = card.opt("hold_reason") or ""
            awaiting_who = card.opt("awaiting")
            blocking_decs: list[dict[str, Any]] = []
            if _eos_mandates is not None:
                try:
                    blocking_decs = _eos_mandates.resolve_blocking_decisions(
                        root,
                        ep.root,
                        card,
                        all_cards=valid_cards,
                    )
                except Exception:  # noqa: BLE001
                    blocking_decs = []
            blocking_dec_ids = [
                str(b.get("decision_id") or "").strip()
                for b in blocking_decs
                if isinstance(b, dict) and str(b.get("decision_id") or "").strip()
            ]
            is_dec_blocked = bool(blocking_dec_ids)
            stall_exempt, stall_exempt_reasons = is_card_stall_exempt(
                card,
                blocking_decisions=blocking_decs,
            )
            if is_claimed:
                effective_status = "claimed"
            elif card.status == "todo" and is_held:
                effective_status = "held"
            elif card.status == "todo":
                effective_status = "ready" if (cid in ready_ids and not is_dec_blocked) else "waiting_deps"
            else:
                effective_status = card.status

            is_stale, stale_reasons = _check_card_evidence(
                epic_mod,
                ep,
                card,
                tracked_only=tracked_only,
                repo_root=root,
                epic_closed=epic_closed_flag,
            )
            if is_stale:
                epic_stale_cards += 1
                stale_evidence_out.append({
                    "uid": uid,
                    "kind": "card",
                    "epic_id": ep.name,
                    "stream_id": stream_id,
                    "title": card.title,
                    "reasons": stale_reasons,
                    "rel_path": _card_rel_display(card, root),
                    "private": item_private,
                    "scope_id": c_eff_scope_out,
                })

            awaiting_who = card.opt("awaiting")
            question_txt = card.opt("question")
            if awaiting_who:
                awaiting_owner_out.append({
                    "uid": uid,
                    "id": cid,
                    "epic_id": ep.name,
                    "stream_id": stream_id,
                    "title": card.title,
                    "awaiting": awaiting_who,
                    "question": question_txt or "",
                    "rel_path": _card_rel_display(card, root),
                })

            next_due = card.opt("next_due")
            if next_due and card.status in ("todo", "in_progress", "blocked", "deferred"):
                m_due = re.match(r"^(\d{4}-\d{2}-\d{2})", next_due)
                if m_due:
                    try:
                        due_d = date.fromisoformat(m_due.group(1))
                        if due_d <= today_date + timedelta(days=7):
                            overdue_ledger_out.append({
                                "uid": uid,
                                "id": cid,
                                "epic_id": ep.name,
                                "stream_id": stream_id,
                                "title": card.title,
                                "next_due": next_due,
                                "overdue": due_d < today_date,
                                "pipeline_stage": card.opt("pipeline_stage") or "",
                                "org": card.opt("org") or "",
                                "contact": card.opt("contact") or "",
                                "rel_path": _card_rel_display(card, root),
                            })
                    except ValueError:
                        pass

            # Extract Scope excerpt
            scope_excerpt = ""
            m_scope = re.search(r"##\s+Scope\s*\n+(.+?)(?:\n##\s+|\Z)", card.body, re.S)
            if m_scope:
                scope_excerpt = _strip_md_inline(m_scope.group(1))[:260]
            else:
                scope_excerpt = _strip_md_inline(card.body)[:220]

            raw_deps = card.deps
            resolved_deps: list[str] = []
            for d in raw_deps:
                target_uid = d if "/" in d else f"{ep.name}/{d}"
                resolved_deps.append(target_uid)
                dag_edges.append({
                    "from": uid,
                    "to": target_uid,
                    "rel": "depends_on",
                    "cross_epic": target_uid.split("/", 1)[0] != ep.name,
                })
                kg_edges.append({"from": f"card/{uid}", "to": f"card/{target_uid}", "rel": "depends_on"})

            moved_to = card.opt("moved_to")
            if moved_to:
                dag_edges.append({
                    "from": uid,
                    "to": moved_to,
                    "rel": "moved_to",
                    "cross_epic": True,
                })
                kg_edges.append({"from": f"card/{uid}", "to": f"card/{moved_to}", "rel": "moved_to"})

            related_links = card.lst("related")
            for rel_ref in related_links:
                for m_ref in snapshot_card_ref_re.finditer(rel_ref):
                    r_ep = m_ref.group(1) or ep.name
                    r_cid = m_ref.group(2)
                    r_uid = f"{r_ep}/{r_cid}"
                    if r_uid != uid:
                        dag_edges.append({
                            "from": uid,
                            "to": r_uid,
                            "rel": "related",
                            "cross_epic": r_ep != ep.name,
                        })
                        kg_edges.append({"from": f"card/{uid}", "to": f"card/{r_uid}", "rel": "related"})

            for _hooks in snapshot_mod_hooks:
                if hasattr(_hooks, "card_kg_edges"):
                    kg_edges.extend(_hooks.card_kg_edges(ep.name, card.id, card.meta))

            card_decisions = card.lst("decisions")
            for did in card_decisions:
                dec_cited_by[did].append(uid)
                kg_edges.append({"from": f"card/{uid}", "to": f"decision/{ep.name}/{did}", "rel": "cites_decision"})

            card_specs = card.lst("spec")
            for sp_ref in card_specs:
                for sp in all_epic_specs:
                    if sp["id"] in sp_ref or sp["rel_path"].endswith(sp_ref.split(" ", 1)[0]):
                        kg_edges.append({"from": f"card/{uid}", "to": f"spec/{ep.name}/{sp['id']}", "rel": "implements_spec"})

            card_comments, card_history, full_card_md = card_extras.get(cid) or ([], [], "")
            if cid not in card_extras:
                card_comments = parse_card_comments(card.body)
                card_history = _parse_card_history(card.body)
                if not lite:
                    _read_t = card.path if card.path is not None else getattr(card, "ref", None)
                    if _read_t is not None:
                        full_card_md, _ = _safe_read_text(_read_t, repo_root=root, viewer=eff_viewer)
                    else:
                        full_card_md = ""
            for h_idx, h_entry in enumerate(card_history):
                if not h_entry.get("ts_utc"):
                    continue
                chronology_static_out.append({
                    "id": f"hist:{uid}:{h_idx}",
                    "ts_raw": h_entry.get("ts", ""),
                    "ts_utc": h_entry["ts_utc"],
                    "kind": "card_history",
                    "group": "cards",
                    "epic_id": ep.name,
                    "epic_title": epic_title,
                    "stream_id": stream_id,
                    "card_id": cid,
                    "uid": uid,
                    "actor": h_entry.get("actor") or claimer or card.opt("created_by") or "",
                    "title": f"{cid}: {card.title}",
                    "summary": h_entry.get("text", ""),
                    "status": card.status,
                    "rel_path": _card_rel_display(card, root),
                    "private": item_private,
                })
            card_is_bug = bool(epic_mod.is_bug_card(card))
            card_kind = (card.opt("kind") or ("bug" if card_is_bug else "task")).strip().lower()
            card_severity = epic_mod.bug_severity(card) or ""
            card_created_by = (card.opt("created_by") or "").strip()
            card_created_at = normalize_et_to_utc(card.opt("created_at") or card.opt("created"))
            card_claimed_at = normalize_et_to_utc(card.opt("claimed_at"))
            card_declared_updated_at = normalize_et_to_utc(card.opt("updated_at") or card.opt("updated"))
            card_started_at = normalize_et_to_utc(card.opt("started_at") or card.opt("started"))
            raw_completed = card.opt("completed_at") or card.opt("completed") or card.opt("done_at")
            card_completed_at = normalize_et_to_utc(raw_completed) if raw_completed else ""
            if not card_completed_at and card.status == "done":
                for h_entry in reversed(card_history):
                    h_txt = str(h_entry.get("text") or "")
                    if re.search(r"(?:→|->)\s*done\b", h_txt, re.IGNORECASE) and h_entry.get("ts_utc"):
                        card_completed_at = str(h_entry["ts_utc"])
                        break
            raw_tel = card.meta.get("telemetry") if isinstance(card.meta.get("telemetry"), dict) else {}
            yaml_tokens = _nonneg_int(raw_tel.get("tokens") if "tokens" in raw_tel else card.meta.get("tokens"))
            yaml_cost = _nonneg_float(raw_tel.get("cost_usd") if "cost_usd" in raw_tel else card.meta.get("cost_usd"))
            yaml_wall = _nonneg_float(
                raw_tel.get("wall_clock_seconds")
                if "wall_clock_seconds" in raw_tel
                else card.meta.get("wall_clock_seconds")
            )
            if yaml_wall <= 0.0:
                start_ts = card_claimed_at or card_started_at or (card_created_at if card_completed_at else "")
                end_ts = card_completed_at or (card_declared_updated_at if card.status in ("done", "moved") else "")
                start_ep = _parse_utc_epoch(start_ts)
                end_ep = _parse_utc_epoch(end_ts)
                if start_ep is not None and end_ep is not None and end_ep > start_ep:
                    yaml_wall = round(end_ep - start_ep, 2)
            explicit_tier = str(card.opt("trust_tier") or "").strip().lower()
            is_intake_or_quarantined = (
                stream_id == "inbox"
                or cid.upper().startswith("INB-")
                or card.stage.upper() == "INB"
                or bool(card.meta.get("quarantine") is True)
                or bool(card.opt("source_channel"))
            )
            if is_intake_or_quarantined:
                if explicit_tier in ("local_self", "verified_peer", "untrusted_external", "unverified_peer") and not (
                    stream_id == "inbox" or cid.upper().startswith("INB-") or bool(card.meta.get("quarantine") is True)
                ):
                    card_trust_tier = explicit_tier
                else:
                    card_trust_tier = "untrusted_external"
            elif explicit_tier:
                card_trust_tier = explicit_tier
            else:
                card_trust_tier = _eos_security.compute_trust_tier(
                    card_created_by or None,
                    local_handle or None,
                    team_cfg,
                )
            card_quarantined = bool(
                stream_id == "inbox"
                or cid.upper().startswith("INB-")
                or card.meta.get("quarantine") is True
            )
            card_auto_dispatch = False if (stream_id == "inbox" or card_quarantined) else bool(card.meta.get("auto_dispatch", True))
            _c_path_obj = getattr(card, "path", None)
            if _c_path_obj is not None:
                card_path_str = str(_c_path_obj) if _c_path_obj.is_absolute() else str(_c_path_obj.resolve())
                card_rel_path = _rel_display(_c_path_obj, root)
            else:
                card_rel_path = _card_rel_display(card, root)
                card_path_str = str(root / card_rel_path) if card_rel_path else ""
            item_record = {
                "uid": uid,
                "id": cid,
                "item_kind": "card",
                "card_kind": card_kind,
                "is_bug": card_is_bug,
                "severity": card_severity,
                "created_by": card_created_by,
                "trust_tier": card_trust_tier,
                "quarantine": card_quarantined,
                "auto_dispatch": card_auto_dispatch,
                "source_channel": card.opt("source_channel") or "",
                "suggested_stream": card.opt("suggested_stream") or "",
                "fast_filed": card.meta.get("fast_filed") is True,
                "source_repo": card.opt("source_repo") or "",
                "epic_id": ep.name,
                "epic_title": epic_title,
                "stream_id": stream_id,
                "stream_title": stream_title,
                "stream_kind": stream_kind,
                "category": category,
                "visibility": card_visibility,
                "private": item_private,
                "scope_id": card_scopes_by_cid.get(cid, ep_scope_id),
                "title": card.title,
                "status": card.status,
                "effective_status": effective_status,
                "claimed": is_claimed,
                "claimed_by": claimer,
                "priority": prio,
                "hold": is_held,
                "hold_reason": hold_reason,
                "stalled": False,
                "stall_exempt": stall_exempt,
                "stall_exempt_reasons": stall_exempt_reasons,
                "decision_blocked": is_dec_blocked,
                "blocking_decisions": blocking_dec_ids,
                "depends_on_decision": card.lst("depends_on_decision"),
                "awaiting_decision": card.opt("awaiting_decision") or "",
                "stage": card.stage,
                "lane": card.opt("lane") or "",
                "substream": card.opt("stream") or "",
                "gate": card.opt("gate") or "",
                "owner": card.opt("owner") or "",
                "agent": card.opt("agent") or "",
                "session_tool": card.opt("session_tool") or "",
                "session_id": card.opt("session_id") or "",
                "chat_title": card.opt("chat_title") or "",
                "awaiting": awaiting_who or "",
                "question": question_txt or "",
                "tags": card.lst("tags"),
                "depends_on": resolved_deps,
                "depends_on_raw": raw_deps,
                "moved_to": moved_to or "",
                "related": related_links,
                "decisions": card_decisions,
                "specs": card_specs,
                "evidence": card.lst("evidence"),
                "stale_evidence": is_stale,
                "stale_reasons": stale_reasons,
                "entity_type": card.opt("entity_type") or "",
                "contact": card.opt("contact") or "",
                "org": card.opt("org") or "",
                "account": card.opt("account") or "",
                "pipeline_stage": card.opt("pipeline_stage") or "",
                "last_touch": card.opt("last_touch") or "",
                "next_due": next_due or "",
                "external_refs": card.lst("external_refs"),
                "epic_num": epic_num_val,
                "updated_at": card_updated_map.get(cid) or _fuse_date_and_mtime(card.opt("updated") or card.opt("created"), getattr(card, "path", None)),
                "created_at": card_created_at,
                "claimed_at": card_claimed_at,
                "declared_updated_at": card_declared_updated_at,
                "started_at": card_started_at,
                "completed_at": card_completed_at,
                "telemetry": {
                    "tokens": yaml_tokens,
                    "cost_usd": round(yaml_cost, 6),
                    "wall_clock_seconds": round(yaml_wall, 2),
                },
                "budget": dict(card.budget) if isinstance(card.budget, dict) else None,
                "path": card_path_str,
                "rel_path": card_rel_path,
                "excerpt": scope_excerpt,
                "comments": [dict(c) for c in card_comments],
                "comment_count": len(card_comments),
            }
            if not lite:
                item_record["markdown"] = full_card_md
            items_out.append(item_record)

            dag_nodes.append({
                "uid": uid,
                "id": cid,
                "epic_id": ep.name,
                "epic_num": epic_num_val,
                "epic_title": epic_title,
                "stream_id": stream_id,
                "category": category,
                "title": card.title,
                "card_kind": card_kind,
                "is_bug": card_is_bug,
                "severity": card_severity,
                "status": card.status,
                "effective_status": effective_status,
                "claimed": is_claimed,
                "claimed_by": claimer,
                "priority": prio,
                "hold": is_held,
                "hold_reason": hold_reason,
                "stalled": False,
                "stall_exempt": stall_exempt,
                "stall_exempt_reasons": stall_exempt_reasons,
                "decision_blocked": is_dec_blocked,
                "blocking_decisions": blocking_dec_ids,
                "depends_on_decision": card.lst("depends_on_decision"),
                "awaiting_decision": card.opt("awaiting_decision") or "",
                "stage": card.stage,
                "owner": card.opt("owner") or "",
                "awaiting": awaiting_who or "",
                "stall_exempt": stall_exempt,
                "stall_exempt_reasons": stall_exempt_reasons,
                "decision_blocked": is_dec_blocked,
                "blocking_decisions": blocking_dec_ids,
                "stale_evidence": is_stale,
                "visibility": card_visibility,
                "private": item_private,
                "scope_id": c_eff_scope_out,
            })

            card_updated_at = item_record["updated_at"]
            _add_kg_node({
                "id": f"card/{uid}",
                "label": f"{cid}: {card.title}",
                "kind": "card",
                "epic_num": epic_num_val,
                "stream_id": stream_id,
                "status": effective_status,
                "tags": list(dict.fromkeys([ep.name, category, card.stage, *card.lst("tags")])),
                "path": card_path_str,
                "rel_path": card_rel_path,
                "updated_at": card_updated_at,
                "stale": is_stale,
                "summary": scope_excerpt,
                "private": item_private,
                "scope_id": c_eff_scope_out,
                "item_uid": uid,
            })
            kg_edges.append({"from": f"card/{uid}", "to": epic_node_id, "rel": "card_of"})

        # Effective Owner Inbox entries (merges .eos-local/owner_inbox.md + _eos/OWNER_INBOX.md in multi_user mode)
        load_eff_inbox = getattr(epic_mod, "load_effective_owner_inbox", None)
        inbox_entries = (
            load_eff_inbox(ep, repo_root=root, cfg=repo_full_cfg)
            if callable(load_eff_inbox)
            else epic_mod.load_owner_inbox(ep)
        )
        for ib in inbox_entries:
            ib_card = str(ib.get("card") or "").strip()
            if exclude_private and ib_card and ib_card in excluded_private_cids:
                continue
            ib_src = ib.get("source") or "shared"
            ib_path = (
                epic_mod.local_owner_inbox_path(root)
                if ib_src == "local" and hasattr(epic_mod, "local_owner_inbox_path")
                else epic_mod.owner_inbox_path(ep)
            )
            ib_rel = _rel_display(ib_path, root)
            ib_ts_raw = str(ib.get("created") or ib.get("id") or "")
            ib_ts_utc = normalize_et_to_utc(ib_ts_raw)
            owner_inbox_out.append({
                **ib,
                "ts_utc": ib_ts_utc,
                "epic_id": ep.name,
                "epic_title": epic_title,
                "stream_id": stream_id,
                "private": ep_output_private,
                "rel_path": ib_rel,
            })
            if ib_ts_utc:
                chronology_static_out.append({
                    "id": f"inbox:{ep.name}:{ib.get('id', '')}",
                    "ts_raw": ib.get("created") or "",
                    "ts_utc": ib_ts_utc,
                    "kind": "owner_inbox",
                    "group": "owner_inbox",
                    "epic_id": ep.name,
                    "epic_title": epic_title,
                    "stream_id": stream_id,
                    "card_id": str(ib.get("card") or ""),
                    "uid": f"{ep.name}/{ib.get('card')}" if ib.get("card") else "",
                    "actor": str(ib.get("author") or ""),
                    "title": f"{ib.get('id', '')} ({ib.get('kind', 'directive')})",
                    "summary": str(ib.get("message") or ""),
                    "status": str(ib.get("status") or "pending"),
                    "rel_path": ib_rel,
                    "private": ep_output_private,
                })

        dec_path = ep.eos / "DECISIONS.md"
        dec_path_resolved = str(dec_path.resolve()) if decisions else ""
        kept_dec_rows: list[tuple[Any, str, str, bool, str]] = []
        excluded_dec_ids: set[str] = set()
        if decisions:
            import cns_storage_git as _cs_git_dec

            for dec in decisions:
                dec_meta = _extract_decision_meta(dec)
                dec_vis_raw = dec_meta["visibility"]
                dec_vis_str = str(dec_vis_raw or "").strip().lower()
                dec_vis_conflict = dec_vis_str == _cs_git_dec._SCOPE_CONFLICT
                if dec_vis_raw:
                    if dec_vis_conflict:
                        dec_vis_norm = "local_private"
                    elif _eos_priv._is_isolated_visibility(dec_vis_str):
                        dec_vis_norm = dec_vis_str
                    else:
                        try:
                            dec_vis_norm = _eos_priv.normalize_visibility(dec_vis_raw)
                        except ValueError:
                            dec_vis_norm = "local_private"
                else:
                    dec_vis_norm = "local_private" if eff_is_private else (stream_visibility or "public")
                dec_priv_flag = _claim_truthy(dec_meta["private"])
                dec_is_lp_flag = _claim_truthy(dec_meta["is_private"])
                dec_local_priv_flag = _claim_truthy(dec_meta.get("local_private"))
                dec_any_priv_flag = dec_priv_flag or dec_is_lp_flag or dec_local_priv_flag
                dec_tags = dec_meta["tags"]
                dec_stream = dec_meta["stream"]
                dec_streams = dec_meta.get("streams") or ([dec_stream] if dec_stream else [])
                dec_dept = dec_meta["department"]
                dec_depts = dec_meta.get("departments") or ([dec_dept] if dec_dept else [])
                dec_meta_dict: dict[str, Any] = {
                    "visibility": "" if dec_vis_conflict else dec_vis_raw,
                    "tags": dec_tags,
                    "stream": dec_stream,
                    "department": dec_dept,
                    "private": dec_priv_flag,
                    "is_private": dec_is_lp_flag,
                    "local_private": dec_local_priv_flag,
                    "scope_id": dec_meta["scope_id"],
                }
                _st_dp_pairs: list[tuple[str | None, str | None]] = [(dec_stream, dec_dept)]
                for _extra_st in dec_streams[1:]:
                    _st_dp_pairs.append((_extra_st, dec_dept))
                for _extra_dp in dec_depts[1:]:
                    _st_dp_pairs.append((dec_stream, _extra_dp))
                dec_matches_priv = bool(
                    eff_is_private
                    or dec_vis_conflict
                    or dec_vis_norm in ("private", "local_private", "repo_private", "tracked")
                    or dec_any_priv_flag
                    or any(
                        _eos_priv.card_matches_private_policy(
                            visibility="" if dec_vis_conflict else dec_vis_raw,
                            stream_id=_st,
                            department=_dp,
                            tags=dec_tags,
                            card_meta={**dec_meta_dict, "stream": _st, "department": _dp},
                            policy=privacy_policy,
                            repo_root=root,
                        )
                        for _st, _dp in _st_dp_pairs
                    )
                )
                dec_explicit_lp = bool(
                    eff_is_private
                    or ep_scope_id == cs.SCOPE_LOCAL_PRIVATE
                    or dec_any_priv_flag
                    or dec_vis_str in ("private", "local_private", "internal")
                )
                raw_dec_scope = dec_meta_dict["scope_id"]
                if dec_vis_conflict or raw_dec_scope == _cs_git_dec._SCOPE_CONFLICT:
                    dec_scope_id = _cs_git_dec._SCOPE_CONFLICT
                else:
                    dec_scope_id = _clamp_explicit_meta_scope(
                        {**dec_meta_dict, "visibility": dec_vis_raw},
                        explicit_private=bool(eff_is_private or ep_scope_id == cs.SCOPE_LOCAL_PRIVATE),
                        cs_git_mod=_cs_git_dec,
                    )
                if ep_scope_id and ep_scope_id != cs.SCOPE_PUBLIC:
                    dec_scope_id = _cs_git_dec._clamp_boundary_scope(ep_scope_id, dec_scope_id)
                if snapshot_sidecar_map:
                    try:
                        dec_rel_sc = dec_path.resolve().relative_to(root).as_posix()
                    except ValueError:
                        dec_rel_sc = ""
                    if dec_rel_sc:
                        dec_sc_floor = _sidecar_card_scope_floor(snapshot_sidecar_map, dec_rel_sc, _cs_git_dec)
                        if dec_sc_floor:
                            dec_scope_id = _cs_git_dec._clamp_boundary_scope(dec_scope_id, dec_sc_floor)
                dec_is_lp = dec_explicit_lp
                if dec_scope_id in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                    if any(
                        _eos_priv.card_has_local_private_policy(
                            {**dec_meta_dict, "stream": _st, "department": _dp},
                            root,
                            epic_root=ep.root,
                            stream_id=_st,
                            department=_dp,
                            tags=dec_tags,
                            policy=privacy_policy,
                        )
                        for _st, _dp in _st_dp_pairs
                    ):
                        dec_is_lp = True
                        dec_scope_id = cs.SCOPE_LOCAL_PRIVATE
                    elif dec_matches_priv and dec_scope_id == cs.SCOPE_PUBLIC:
                        dec_scope_id = cs.SCOPE_REPO_PRIVATE
                dec_is_private = bool(
                    eff_is_private
                    or dec_any_priv_flag
                    or dec_vis_norm == "local_private"
                    or dec_scope_id == cs.SCOPE_LOCAL_PRIVATE
                    or (dec_scope_id != cs.SCOPE_PUBLIC and dec_scope_id != cs.SCOPE_REPO_PRIVATE)
                    or (dec_matches_priv and dec_scope_id != cs.SCOPE_REPO_PRIVATE)
                )
                if (explicit_exclude_private and (dec_is_private or dec_matches_priv)) or not eff_viewer.can_see(dec_scope_id):
                    excluded_dec_ids.add(dec.id)
                    continue
                kept_dec_rows.append((dec, dec_vis_raw, dec_vis_norm, dec_is_private, dec_scope_id))
        for dec, _dec_vis_raw, dec_vis_norm, dec_is_private, dec_scope_id in kept_dec_rows:
            d_uid = f"{ep.name}/{dec.id}"
            d_date_m = re.match(r"^D-(\d{4})(\d{2})(\d{2})-", dec.id)
            d_date = f"{d_date_m.group(1)}-{d_date_m.group(2)}-{d_date_m.group(3)}" if d_date_m else ""
            d_raw_ts = dec.fields.get("date/time (et)") or dec.fields.get("date") or d_date or dec.id
            d_sort_date = _norm_sort_date(d_raw_ts)
            d_ts_utc = normalize_et_to_utc(d_raw_ts)
            d_by = dec.fields.get("by", "")
            supersedes = dec.supersedes()
            amends = dec.amends()
            clean_dec_title = _strip_md_inline(dec.title)
            summary = dec.fields.get("decision") or dec.fields.get("ruling") or dec.fields.get("summary") or clean_dec_title
            clean_summary = _strip_md_inline(summary)[:320]
            decisions_out.append({
                "uid": d_uid,
                "id": dec.id,
                "epic_id": ep.name,
                "epic_num": epic_num_val,
                "epic_title": epic_title,
                "stream_id": stream_id,
                "visibility": dec_vis_norm,
                "private": dec_is_private,
                "scope_id": dec_scope_id,
                "title": clean_dec_title,
                "by": d_by,
                "date": d_date,
                "sort_date": d_sort_date,
                "ts_utc": d_ts_utc,
                "status": dec.fields.get("status", "active"),
                "standing": dec.flag("standing"),
                "reviewed_by_owner": dec.flag("reviewed_by_owner"),
                "supersedes": supersedes,
                "amends": amends,
                "summary": clean_summary,
                "markdown": dec.text,
                "cited_by": dec_cited_by.get(dec.id, []),
                "path": dec_path_resolved,
                "rel_path": _rel_display(dec_path, root),
            })
            if d_ts_utc:
                chronology_static_out.append({
                    "id": f"decision:{d_uid}",
                    "ts_raw": str(dec.fields.get("date/time (et)") or dec.fields.get("date") or d_date),
                    "ts_utc": d_ts_utc,
                    "kind": "decision",
                    "group": "decisions",
                    "epic_id": ep.name,
                    "epic_title": epic_title,
                    "stream_id": stream_id,
                    "card_id": "",
                    "uid": d_uid,
                    "actor": d_by,
                    "title": f"{dec.id}: {clean_dec_title}",
                    "summary": clean_summary,
                    "status": dec.fields.get("status", "active"),
                    "rel_path": _rel_display(dec_path, root),
                    "private": dec_is_private,
                    "scope_id": dec_scope_id,
                })
            d_node = f"decision/{d_uid}"
            _add_kg_node({
                "id": d_node,
                "label": f"{dec.id}: {clean_dec_title}",
                "kind": "decision",
                "epic_num": epic_num_val,
                "stream_id": stream_id,
                "status": "standing" if dec.flag("standing") else dec.fields.get("status", "active"),
                "tags": [ep.name, "decision"],
                "path": dec_path_resolved,
                "rel_path": _rel_display(dec_path, root),
                "updated_at": d_sort_date,
                "stale": False,
                "summary": _strip_md_inline(summary)[:260],
                "private": dec_is_private,
                "scope_id": dec_scope_id,
            })
            kg_edges.append({"from": d_node, "to": epic_node_id, "rel": "decision_of"})
            for sup in supersedes:
                if sup in excluded_dec_ids:
                    continue
                kg_edges.append({"from": d_node, "to": f"decision/{ep.name}/{sup}", "rel": "supersedes"})

        health = (
            "attention" if (epic_stale_cards + epic_stale_claims > 0 or counts["blocked"] > 0) else
            "active" if (counts["in_progress"] > 0 or counts["ready"] > 0) else
            "complete" if (counts["total"] > 0 and counts["done"] + counts["moved"] + counts["dropped"] == counts["total"]) else
            "deferred" if counts["deferred"] > 0 else
            "todo"
        )

        compute_qrev_fn = getattr(epic_mod, "compute_queue_rev", None)
        queue_rev = (
            compute_qrev_fn(ep, valid_cards, repo_root=root)
            if callable(compute_qrev_fn)
            else ""
        )

        raw_ep_vis = str(epic_meta.get("visibility") or "").strip().lower()
        if raw_ep_vis:
            if _eos_priv._is_isolated_visibility(raw_ep_vis):
                epic_visibility = raw_ep_vis
            else:
                try:
                    epic_visibility = _eos_priv.normalize_visibility(raw_ep_vis)
                except ValueError:
                    epic_visibility = "local_private"
        else:
            epic_visibility = "local_private" if eff_is_private else (stream_visibility or "public")

        ep_dict: dict[str, Any] = {
            "id": ep.name,
            "epic_num": _epic_num(ep.name),
            "folder_name": resolved.name,
            "title": epic_title,
            "scope": epic_scope,
            "stream_id": stream_id,
            "stream_title": stream_title,
            "stream_kind": stream_kind,
            "category": category,
            "visibility": epic_visibility,
            "private": ep_output_private,
            "scope_id": ep_scope_id,
            "path": str(resolved),
            "rel_path": _rel_display(resolved, root),
            "last_checkpoint": last_cp,
            "updated_at": epic_updated_at,
            "queue_rev": queue_rev,
            "status_summary": counts,
            "master_doc": master_doc,
            "specs": specs,
            "decisions_count": len(kept_dec_rows),
            "cards_count": len(valid_cards),
            "stale_evidence_count": epic_stale_cards + epic_stale_claims,
            "health": health,
        }
        ep_dict["_epic_window_budgets_checked"] = True
        if epic_meta.get("window_budgets") is not None:
            ep_dict["_epic_window_budgets_raw"] = epic_meta.get("window_budgets")
        epics_out.append(ep_dict)
        if not has_audit_claims and not moved_map:
            ev_paths_seen: set[str] = set()
            for c in valid_cards.values():
                for ev_ref in c.lst("evidence"):
                    cand_tok = _evidence_candidate_token(ev_ref)
                    if not cand_tok:
                        continue
                    cands_for_ref = [cand_tok]
                    if "@" in cand_tok:
                        cands_for_ref.append(cand_tok.split("@", 1)[0].strip())
                    for raw_ev in cands_for_ref:
                        if not raw_ev:
                            continue
                        cand_p = Path(raw_ev).expanduser()
                        if cand_p.is_absolute():
                            ev_paths_seen.add(str(cand_p))
                        else:
                            ev_paths_seen.add(str(resolved / raw_ev))
                            ev_paths_seen.add(str(resolved / "specs" / raw_ev))
                            ev_paths_seen.add(str(resolved / "evidence" / raw_ev))
                            ev_paths_seen.add(str(root / raw_ev))
            ev_sigs_tuple = tuple((p, _stat_sig(Path(p))) for p in sorted(ev_paths_seen))
            new_kg_nodes = [(k, kg_nodes[k]) for k in kg_nodes if k not in kg_keys_before]
            with _STREAM_CACHE_LOCK:
                _trim_cache(_EPIC_INGEST_CACHE)
                _EPIC_INGEST_CACHE[viewer_ingest_key] = (
                    ep_fp,
                    ev_sigs_tuple,
                    len(valid_cards),
                    list(epics_out[snap_idx[0]:]),
                    list(items_out[snap_idx[1]:]),
                    list(decisions_out[snap_idx[2]:]),
                    list(dag_nodes[snap_idx[3]:]),
                    list(dag_edges[snap_idx[4]:]),
                    new_kg_nodes,
                    list(kg_edges[snap_idx[5]:]),
                    list(stale_evidence_out[snap_idx[6]:]),
                    list(awaiting_owner_out[snap_idx[7]:]),
                    list(overdue_ledger_out[snap_idx[8]:]),
                    list(parse_errors[snap_idx[9]:]),
                    list(owner_inbox_out[snap_idx[10]:]),
                    list(chronology_static_out[snap_idx[11]:]),
                )
        return len(valid_cards)

    # Process each configured/discovered stream
    import cns_storage_git as _cs_git_st

    for raw_stream in configured_streams:
        raw_s_scope = str(raw_stream.get("scope_id") or "").strip()
        raw_s_vis = raw_stream.get("visibility")
        if raw_s_vis is None or not str(raw_s_vis).strip():
            raw_s_vis = raw_stream.get("_normalized_visibility")
        raw_s_priv = _eos_priv._has_explicit_local_private_flag(raw_stream)
        if raw_s_vis is not None and str(raw_s_vis).strip():
            raw_sv_str = str(raw_s_vis).strip().lower()
            if _eos_priv._is_isolated_visibility(raw_sv_str):
                stream_visibility = raw_sv_str
            else:
                try:
                    stream_visibility = _eos_priv.normalize_visibility(raw_s_vis)
                except ValueError:
                    stream_visibility = "local_private"
        else:
            stream_visibility = "local_private" if raw_s_priv else "public"
        is_private = raw_s_priv or stream_visibility == "local_private"
        stream_scope = _clamp_explicit_meta_scope(
            raw_stream,
            extra_scope=raw_s_scope or None,
            explicit_private=is_private,
            cs_git_mod=_cs_git_st,
        )
        if stream_visibility:
            stream_scope = _cs_git_st._clamp_boundary_scope(
                stream_scope,
                _clamp_explicit_meta_scope({"visibility": stream_visibility}, cs_git_mod=_cs_git_st),
            )
        if stream_scope == _cs_git_st._SCOPE_CONFLICT:
            is_private = True
        if not eff_viewer.can_see(stream_scope) or (exclude_private and is_private):
            if raw_stream.get("_builtin_synthetic"):
                syn_rel = str(raw_stream.get("path") or "").strip()
                syn_target = (root / syn_rel).resolve() if syn_rel else None
                if syn_target is not None and (syn_target / "_eos" / "EPIC.md").is_file():
                    private_streams_omitted += 1
            else:
                private_streams_omitted += 1
            continue

        title = str(raw_stream.get("title") or raw_stream.get("name") or raw_stream.get("id") or "Stream")
        sid = str(raw_stream.get("id") or _slugify(title))
        kind = str(raw_stream.get("kind") or "epics_dir")
        stream_kind_val = classify_stream_kind(raw_stream)
        category = str(raw_stream.get("category") or (sid if sid in STREAM_PALETTE else "other"))
        color = str(raw_stream.get("color") or STREAM_PALETTE.get(category, STREAM_PALETTE["other"]))
        desc = str(raw_stream.get("description") or "")
        rel_path_str = str(raw_stream.get("path") or "")
        item_count = 0
        source_missing = False

        if kind == "triage_inbox":
            target = (root / rel_path_str).resolve() if rel_path_str else (root / ".eos-local" / "streams" / "inbox").resolve()
            if (target / "_cns" / "EPIC.md").is_file() or (target / "_eos" / "EPIC.md").is_file():
                item_count += _ingest_epic(
                    target, stream_id=sid, stream_title=title, category=category, is_private=is_private, stream_kind=stream_kind_val, stream_visibility=stream_visibility
                )
            source_missing = False
        elif kind == "epics_list":
            for ep_rel in raw_stream.get("paths") or []:
                ep_dir = (root / str(ep_rel)).resolve()
                is_bound_ep = bool(
                    hasattr(epic_mod, "_resolve_epic_store_binding")
                    and epic_mod._resolve_epic_store_binding(epic_mod.Epic(ep_dir), repo_root=root) is not None
                )
                if ep_dir.is_dir() or is_bound_ep:
                    item_count += _ingest_epic(
                        ep_dir, stream_id=sid, stream_title=title, category=category, is_private=is_private, stream_kind=stream_kind_val, stream_visibility=stream_visibility
                    )
        elif kind == "epics_dir":
            base_paths = raw_stream.get("paths") or ([rel_path_str] if rel_path_str else [])
            any_exists = False
            is_custom_stream = bool(raw_stream.get("custom", False))
            for bp in base_paths:
                target = (root / str(bp)).resolve()
                if not target.is_dir():
                    continue
                any_exists = True
                target_in_custom_storage = _is_custom_stream_storage_path(target, root, resolved_bases=custom_storage_bases)
                seen_ep_dirs_bp: set[Path] = set()
                for ep_dir in _discover_epic_dirs(
                    target,
                    max_depth=int(raw_stream.get("max_depth", 4)),
                    prune_nested_projects=False,
                ):
                    resolved_ep = ep_dir.resolve()
                    seen_ep_dirs_bp.add(resolved_ep)
                    if resolved_ep in claimed_epic_dirs:
                        continue
                    if not is_custom_stream and not target_in_custom_storage and _is_custom_stream_storage_path(resolved_ep, root, resolved_bases=custom_storage_bases):
                        continue
                    item_count += _ingest_epic(
                        ep_dir, stream_id=sid, stream_title=title, category=category, is_private=is_private, stream_kind=stream_kind_val, stream_visibility=stream_visibility
                    )
                if hasattr(epic_mod, "_discover_bound_mount_epics"):
                    for bound_ep_dir, _bound_mid in epic_mod._discover_bound_mount_epics(root):
                        resolved_b = bound_ep_dir.resolve()
                        if resolved_b in seen_ep_dirs_bp or resolved_b in claimed_epic_dirs:
                            continue
                        if not resolved_b.is_relative_to(target):
                            continue
                        if not is_custom_stream and not target_in_custom_storage and _is_custom_stream_storage_path(resolved_b, root, resolved_bases=custom_storage_bases):
                            continue
                        item_count += _ingest_epic(
                            resolved_b, stream_id=sid, stream_title=title, category=category, is_private=is_private, stream_kind=stream_kind_val, stream_visibility=stream_visibility
                        )
            source_missing = not any_exists
        elif kind in ("epic_stream", "cns_epics"):
            target = (root / rel_path_str).resolve() if rel_path_str else root
            if (target / "_cns" / "EPIC.md").is_file() or (target / "_eos" / "EPIC.md").is_file():
                item_count += _ingest_epic(
                    target, stream_id=sid, stream_title=title, category=category, is_private=is_private, stream_kind=stream_kind_val, stream_visibility=stream_visibility
                )
            elif kind == "cns_epics" and target.is_dir():
                for ep_dir in _discover_epic_dirs(
                    target,
                    max_depth=int(raw_stream.get("max_depth", 4)),
                    prune_nested_projects=False,
                ):
                    item_count += _ingest_epic(
                        ep_dir, stream_id=sid, stream_title=title, category=category, is_private=is_private, stream_kind=stream_kind_val, stream_visibility=stream_visibility
                    )
            else:
                source_missing = True
        elif kind == "markdown_table":
            target = (root / rel_path_str).resolve() if rel_path_str else None
            if target is None or not target.is_file():
                source_missing = True
            else:
                try:
                    text, _trunc_tbl, tbl_read_scope = _safe_read_text_with_scope(
                        target, repo_root=root, viewer=eff_viewer, skip_cache=True
                    )
                except (cs.ArtifactLockedError, cs.ArtifactRedactedError, cs.PathEscapeError):
                    continue
                if tbl_read_scope and not eff_viewer.can_see(
                    _cs_git_st._clamp_boundary_scope(
                        stream_scope, _norm_scope_preserving_conflict(tbl_read_scope, _cs_git_st)
                    )
                ):
                    continue
                tables = parse_markdown_tables(text)
                row_idx = 0
                for tbl in tables:
                    for row in tbl["rows"]:
                        row_idx += 1
                        values = list(row.values())
                        headers = list(row.keys())
                        first_val = _strip_md_inline(values[0]) if values else f"Row {row_idx}"
                        status_val = ""
                        tags_val: list[str] = [category]
                        url_val = ""
                        linked_cards: list[str] = []
                        for h, v in row.items():
                            hl = h.lower()
                            if not status_val and any(k in hl for k in ("status", "verdict", "stage", "state")):
                                status_val = _strip_md_inline(v)
                            if any(k in hl for k in ("tag", "category")):
                                for tok in re.split(r"[,;/]+", _strip_md_inline(v)):
                                    t_clean = tok.strip()
                                    if t_clean:
                                        tags_val.append(t_clean)
                            if not url_val:
                                um = URL_RE.search(v)
                                if um:
                                    url_val = um.group(0).rstrip(".,;)")
                            for cm in snapshot_card_ref_re.finditer(v):
                                linked_cards.append(cm.group(0))
                        row_id = f"{sid.upper()}-{row_idx:02d}"
                        uid = f"{sid}/{row_id}"
                        md_lines = [f"# {first_val}", ""]
                        if tbl["section"]:
                            md_lines.append(f"**Section:** {tbl['section']}")
                        for h, v in row.items():
                            if v.strip():
                                md_lines.append(f"- **{h}:** {v}")
                        md_body = "\n".join(md_lines)
                        summary = _strip_md_inline(values[1]) if len(values) > 1 else ""
                        if not summary and len(values) > 2:
                            summary = _strip_md_inline(values[2])
                        table_rec: dict[str, Any] = {
                            "uid": uid,
                            "id": row_id,
                            "item_kind": "table_row",
                            "epic_id": "",
                            "epic_title": tbl["section"] or title,
                            "stream_id": sid,
                            "stream_title": title,
                            "category": category,
                            "private": is_private,
                            "title": first_val,
                            "status": status_val or "active",
                            "effective_status": "deferred" if "defer" in status_val.lower() else "active",
                            "stage": tbl["section"] or "",
                            "lane": "",
                            "substream": "",
                            "gate": "",
                            "owner": "",
                            "agent": "",
                            "awaiting": "",
                            "question": "",
                            "tags": list(dict.fromkeys(tags_val)),
                            "depends_on": [],
                            "depends_on_raw": [],
                            "moved_to": "",
                            "related": list(dict.fromkeys(linked_cards)),
                            "decisions": DECISION_REF_RE.findall(md_body),
                            "specs": [],
                            "evidence": [],
                            "stale_evidence": False,
                            "stale_reasons": [],
                            "entity_type": "",
                            "contact": "",
                            "org": "",
                            "account": "",
                            "pipeline_stage": status_val,
                            "last_touch": "",
                            "next_due": "",
                            "external_refs": [url_val] if url_val else [],
                            "columns": row,
                            "path": str(target),
                            "rel_path": _rel_display(target, root),
                            "excerpt": summary[:240],
                        }
                        if not lite:
                            table_rec["markdown"] = md_body
                        items_out.append(table_rec)
                        _add_kg_node({
                            "id": f"item/{uid}",
                            "label": first_val,
                            "kind": category,
                            "stream_id": sid,
                            "status": status_val or "active",
                            "tags": list(dict.fromkeys(tags_val)),
                            "path": str(target),
                            "rel_path": _rel_display(target, root),
                            "stale": False,
                            "summary": summary[:240],
                            "private": is_private,
                            "item_uid": uid,
                        })
                        item_count += 1
        elif kind == "markdown_dir":
            target = (root / rel_path_str).resolve() if rel_path_str else None
            if target is None or not target.is_dir():
                source_missing = True
            else:
                glob_pat = str(raw_stream.get("glob") or "*.md")
                md_files = sorted(
                    p for p in target.glob(glob_pat)
                    if p.is_file() and not p.is_symlink()
                )
                for idx, md_file in enumerate(md_files, start=1):
                    try:
                        text, _trunc_n, note_read_scope = _safe_read_text_with_scope(
                            md_file, repo_root=root, viewer=eff_viewer, skip_cache=True
                        )
                    except (cs.ArtifactLockedError, cs.ArtifactRedactedError, cs.PathEscapeError):
                        continue
                    fm, body = _split_front_matter(text)
                    note_vis_raw = fm.get("visibility")
                    note_vis = "private" if note_vis_raw is True else str(note_vis_raw or "").strip().lower()
                    note_scope = _clamp_explicit_meta_scope(
                        fm,
                        explicit_private=bool(is_private),
                        cs_git_mod=_cs_git_st,
                    )
                    if note_read_scope:
                        note_scope = _cs_git_st._clamp_boundary_scope(
                            note_scope, _norm_scope_preserving_conflict(note_read_scope, _cs_git_st)
                        )
                    if stream_scope and stream_scope != cs.SCOPE_PUBLIC:
                        note_scope = _cs_git_st._clamp_boundary_scope(note_scope, stream_scope)
                    note_is_lp = bool(is_private) or note_scope == cs.SCOPE_LOCAL_PRIVATE
                    note_matches_pol = False
                    if note_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                        note_matches_pol = bool(
                            _eos_priv.card_matches_private_policy(
                                card_meta=fm,
                                policy=privacy_policy,
                                repo_root=root,
                            )
                        )
                        if _eos_priv.card_has_local_private_policy(
                            fm,
                            root,
                            tags=fm.get("tags") if isinstance(fm.get("tags"), list) else None,
                            policy=privacy_policy,
                        ):
                            note_is_lp = True
                            note_scope = cs.SCOPE_LOCAL_PRIVATE
                        elif note_matches_pol and note_scope == cs.SCOPE_PUBLIC:
                            note_scope = cs.SCOPE_REPO_PRIVATE
                    note_private = bool(
                        is_private
                        or note_is_lp
                        or note_matches_pol
                        or (note_scope != cs.SCOPE_PUBLIC and note_scope != cs.SCOPE_REPO_PRIVATE)
                    )
                    if not eff_viewer.can_see(note_scope) or (exclude_private and note_is_lp):
                        continue
                    doc_title, headings, excerpt = _extract_title_and_headings(body, md_file.stem)
                    doc_title = str(fm.get("title") or doc_title)
                    raw_tags = fm.get("tags")
                    tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else []
                    tags = list(dict.fromkeys([category, *tags]))
                    status_val = str(fm.get("status") or "active")
                    row_id = md_file.stem
                    uid = f"{sid}/{row_id}"
                    note_rec: dict[str, Any] = {
                        "uid": uid,
                        "id": row_id,
                        "item_kind": "note",
                        "epic_id": "",
                        "epic_title": title,
                        "stream_id": sid,
                        "stream_title": title,
                        "category": category,
                        "visibility": note_vis,
                        "private": note_private,
                        "title": doc_title,
                        "status": status_val,
                        "effective_status": status_val,
                        "stage": "",
                        "lane": "",
                        "substream": "",
                        "gate": "",
                        "owner": str(fm.get("owner") or ""),
                        "agent": "",
                        "awaiting": "",
                        "question": "",
                        "tags": tags,
                        "depends_on": [],
                        "depends_on_raw": [],
                        "moved_to": "",
                        "related": list(dict.fromkeys(m.group(0) for m in snapshot_card_ref_re.finditer(text)))[:20],
                        "decisions": list(dict.fromkeys(DECISION_REF_RE.findall(text)))[:20],
                        "specs": [],
                        "evidence": [],
                        "stale_evidence": False,
                        "stale_reasons": [],
                        "entity_type": "",
                        "contact": "",
                        "org": "",
                        "account": "",
                        "pipeline_stage": "",
                        "last_touch": "",
                        "next_due": "",
                        "external_refs": [],
                        "headings": headings,
                        "path": (md_resolved_str := str(md_file.resolve())),
                        "rel_path": _rel_display(md_file, root),
                        "excerpt": excerpt,
                    }
                    if not lite:
                        note_rec["markdown"] = text
                    items_out.append(note_rec)
                    _add_kg_node({
                        "id": f"note/{uid}",
                        "label": doc_title,
                        "kind": "note",
                        "stream_id": sid,
                        "status": status_val,
                        "tags": tags,
                        "path": md_resolved_str,
                        "rel_path": _rel_display(md_file, root),
                        "stale": False,
                        "summary": excerpt,
                        "private": note_private,
                        "item_uid": uid,
                    })
                    item_count += 1
        elif kind == "knowledge_index":
            kn, ke, ks, kerr = _load_knowledge_index(raw_stream, root, sid, is_private)
            if not kn and not kerr:
                source_missing = True
            for node in kn:
                _add_kg_node(node)
            kg_edges.extend(ke)
            stale_evidence_out.extend(ks)
            parse_errors.extend(kerr)
            item_count = len(kn)
        else:
            parse_errors.append(f"unknown stream kind {kind!r} for stream {sid!r}")

        is_custom = bool(raw_stream.get("custom", False))
        is_triage_inbox = (kind == "triage_inbox" or sid == "inbox")
        is_deletable = False if is_triage_inbox else bool(is_custom and sid not in BUILTIN_STREAM_IDS)
        resolved_settings = cns_config.resolve_stream_settings(
            raw_stream,
            repo_root=root,
            base_config_path=config_path,
            extra_config_path=extra_streams_path,
        )
        auto_dispatch_val = False if is_triage_inbox else bool(resolved_settings.get("auto_dispatch", True))
        stream_out_rec = {
            "id": sid,
            "name": title,
            "title": title,
            "kind": kind,
            "stream_kind": stream_kind_val,
            "category": category,
            "color": color,
            "visibility": stream_visibility,
            "private": is_private,
            "custom": is_custom,
            "deletable": is_deletable,
            "auto_dispatch": auto_dispatch_val,
            "card_id_prefix": resolved_settings.get("card_id_prefix"),
            "skeptic_policy": resolved_settings.get("skeptic_policy"),
            "human_fast_trash": bool(resolved_settings.get("human_fast_trash", False)),
            "settings": resolved_settings,
            "reassign_target": False if is_triage_inbox else (kind in EPIC_BACKED_REASSIGN_STREAM_KINDS),
            "path": rel_path_str,
            "description": desc,
            "item_count": item_count,
            "source_missing": source_missing,
        }
        streams_out.append(stream_out_rec)

    # Compute DAG topological layers and critical paths
    _compute_dag_layout(dag_nodes, dag_edges)

    # Deduplicate KG edges and keep only edges with valid endpoints (or resolve short IDs)
    dedup_kg_edges: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()
    for e in kg_edges:
        key = (e["from"], e["to"], e["rel"])
        if key not in seen_edges and e["from"] in kg_nodes and e["to"] in kg_nodes:
            seen_edges.add(key)
            dedup_kg_edges.append(e)

    # Sort decisions newest first
    decisions_out.sort(key=lambda d: (d.get("date", ""), d.get("id", "")), reverse=True)
    overdue_ledger_out.sort(key=lambda r: r.get("next_due", ""))
    chronology_static_out.sort(key=lambda e: (e.get("ts_utc", ""), e.get("id", "")), reverse=True)

    card_items = [it for it in items_out if it["item_kind"] == "card"]
    card_by_uid = {it["uid"]: it for it in card_items}

    # Build progress_map matching export_public_progress schema + non-fabricated timestamps
    progress_nodes: list[dict[str, Any]] = []
    for dn in dag_nodes:
        uid = str(dn.get("uid") or "")
        card_it = card_by_uid.get(uid) or {}
        actor_val = str(dn.get("claimed_by") or card_it.get("agent") or "").strip()
        progress_nodes.append({
            "uid": uid,
            "id": str(dn.get("id") or ""),
            "epic_id": str(dn.get("epic_id") or ""),
            "epic_num": int(dn.get("epic_num") or 0),
            "epic_title": str(dn.get("epic_title") or ""),
            "title": str(dn.get("title") or ""),
            "status": str(dn.get("status") or "todo"),
            "effective_status": str(dn.get("effective_status") or dn.get("status") or "todo"),
            "stage": str(dn.get("stage") or ""),
            "priority": int(dn.get("priority") or 0),
            "is_bug": bool(dn.get("is_bug", False)),
            "depth": int(dn.get("depth") or 0),
            "in_degree": int(dn.get("in_degree") or 0),
            "out_degree": int(dn.get("out_degree") or 0),
            "critical_path": bool(dn.get("critical_path", False)),
            "actor": actor_val,
            "created_at": str(card_it.get("created_at") or ""),
            "claimed_at": str(card_it.get("claimed_at") or ""),
            "updated_at": str(card_it.get("declared_updated_at") or ""),
            "started_at": str(card_it.get("started_at") or ""),
            "completed_at": str(card_it.get("completed_at") or ""),
        })
    progress_edges = [
        {
            "from": str(e.get("from") or ""),
            "to": str(e.get("to") or ""),
            "rel": str(e.get("rel") or "depends_on"),
            "cross_epic": bool(e.get("cross_epic", False)),
        }
        for e in dag_edges
        if isinstance(e, dict)
    ]

    # Aggregate cost, tokens, and wall-clock telemetry from .eos-local/usage_ledger.json + card YAML
    ledger_by_card: dict[str, dict[str, Any]] = {}
    ledger_total_tokens = 0
    ledger_total_cost = 0.0
    usage_24h: dict[str, Any] = {"tokens_24h": 0, "cost_usd_24h": 0.0}
    if _eos_device is not None:
        try:
            ledger_data = _eos_device.load_usage_ledger(root)
            for ev in ledger_data.get("events") or []:
                if not isinstance(ev, dict):
                    continue
                ev_tok = _nonneg_int(ev.get("tokens"))
                ev_cost = _nonneg_float(ev.get("cost_usd"))
                ledger_total_tokens += ev_tok
                ledger_total_cost += ev_cost
                ev_uid = str(ev.get("card_uid") or "").strip()
                if ev_uid:
                    slot = ledger_by_card.setdefault(ev_uid, {"tokens": 0, "cost_usd": 0.0})
                    slot["tokens"] += ev_tok
                    slot["cost_usd"] += ev_cost
        except Exception:  # noqa: BLE001
            pass
        try:
            u24 = _eos_device.summarize_rolling_24h_usage(root)
            if isinstance(u24, dict):
                usage_24h = u24
        except Exception:  # noqa: BLE001
            pass

    telemetry_by_card: dict[str, dict[str, Any]] = {}
    telemetry_by_epic: dict[str, dict[str, Any]] = {}
    yaml_total_tokens = 0
    yaml_total_cost = 0.0
    total_wall_clock = 0.0
    cards_with_telemetry = 0
    budget_dev_profile: dict[str, Any] | None = None
    budget_repo_quotas: dict[str, Any] | None = (
        repo_full_cfg.get("quotas") if isinstance(repo_full_cfg.get("quotas"), dict) else None
    )
    if _eos_device is not None:
        try:
            budget_dev_profile = _eos_device.load_effective_device_profile(root, allow_detect=False)
        except Exception:  # noqa: BLE001
            budget_dev_profile = None
    has_global_card_cap = bool(
        budget_repo_quotas
        or (
            isinstance(budget_dev_profile, dict)
            and any(
                budget_dev_profile.get(k) is not None
                for k in ("max_tokens_per_card", "max_cost_usd_per_card", "max_wall_minutes_per_card")
            )
        )
    )
    for card_it in card_items:
        uid = str(card_it.get("uid") or "")
        ep_id = str(card_it.get("epic_id") or "")
        base_tel = card_it.get("telemetry") if isinstance(card_it.get("telemetry"), dict) else {}
        y_tok = _nonneg_int(base_tel.get("tokens"))
        y_cost = _nonneg_float(base_tel.get("cost_usd"))
        c_wall = round(_nonneg_float(base_tel.get("wall_clock_seconds")), 2)
        yaml_total_tokens += y_tok
        yaml_total_cost += y_cost
        total_wall_clock += c_wall

        led_slot = ledger_by_card.get(uid) or {}
        c_tok = y_tok + _nonneg_int(led_slot.get("tokens"))
        c_cost = round(y_cost + _nonneg_float(led_slot.get("cost_usd")), 6)
        card_it["telemetry"] = {
            "tokens": c_tok,
            "cost_usd": c_cost,
            "wall_clock_seconds": c_wall,
        }
        c_budget_raw = card_it.get("budget") if isinstance(card_it.get("budget"), dict) else None
        if _eos_device is not None and (c_budget_raw or has_global_card_cap):
            try:
                b_eval = _eos_device.evaluate_card_budget(
                    root,
                    uid,
                    card_budget=c_budget_raw,
                    profile=budget_dev_profile,
                    repo_quotas=budget_repo_quotas,
                    card_id=str(card_it.get("id") or ""),
                    claimed_at=str(card_it.get("claimed_at") or "") or None,
                    wall_clock_seconds=c_wall if c_wall > 0.0 else None,
                    yaml_tokens=y_tok,
                    yaml_cost_usd=y_cost,
                )
                card_it["budget_status"] = b_eval if b_eval.get("has_budget") else None
            except Exception:  # noqa: BLE001
                card_it["budget_status"] = None
        else:
            card_it["budget_status"] = None
        has_tel = bool(c_tok > 0 or c_cost > 0.0 or c_wall > 0.0)
        if has_tel:
            cards_with_telemetry += 1
        telemetry_by_card[uid] = {
            "tokens": c_tok,
            "cost_usd": c_cost,
            "wall_clock_seconds": c_wall,
            "created_at": str(card_it.get("created_at") or ""),
            "claimed_at": str(card_it.get("claimed_at") or ""),
            "updated_at": str(card_it.get("declared_updated_at") or ""),
        }
        if ep_id:
            ep_slot = telemetry_by_epic.setdefault(
                ep_id,
                {"tokens": 0, "cost_usd": 0.0, "wall_clock_seconds": 0.0, "cards_counted": 0},
            )
            ep_slot["tokens"] += c_tok
            ep_slot["cost_usd"] += c_cost
            ep_slot["wall_clock_seconds"] += c_wall
            if has_tel:
                ep_slot["cards_counted"] += 1

    for ep_rec in epics_out:
        ep_id = str(ep_rec.get("id") or "")
        ep_slot = telemetry_by_epic.setdefault(
            ep_id,
            {"tokens": 0, "cost_usd": 0.0, "wall_clock_seconds": 0.0, "cards_counted": 0},
        )
        ep_slot["cost_usd"] = round(float(ep_slot["cost_usd"]), 6)
        ep_slot["wall_clock_seconds"] = round(float(ep_slot["wall_clock_seconds"]), 2)
        ep_rec["telemetry"] = {
            "tokens": int(ep_slot["tokens"]),
            "cost_usd": ep_slot["cost_usd"],
            "wall_clock_seconds": ep_slot["wall_clock_seconds"],
        }

    telemetry_out: dict[str, Any] = {
        "total_tokens": ledger_total_tokens + yaml_total_tokens,
        "total_cost_usd": round(ledger_total_cost + yaml_total_cost, 6),
        "wall_clock_seconds": round(total_wall_clock, 2),
        "cards_with_telemetry": cards_with_telemetry,
        "tokens_24h": _nonneg_int(usage_24h.get("tokens_24h")),
        "cost_usd_24h": round(_nonneg_float(usage_24h.get("cost_usd_24h")), 6),
        "by_epic": telemetry_by_epic,
        "by_card": telemetry_by_card,
    }

    # Enabled optional modules
    try:
        enabled_mods = sorted({
            str(m).strip()
            for m in cns_config.enabled_modules(
                repo_root=root,
                config=repo_full_cfg if repo_full_cfg else None,
            )
            if str(m).strip()
        })
    except Exception:  # noqa: BLE001
        enabled_mods = sorted({
            str(n).strip()
            for n, _ in _module_hooks_by_name_or_empty(root)
            if str(n).strip()
        })

    # Sentinels, Orchestrator, and Community counts (zero PII)
    sentinels_out: list[dict[str, Any]] = []
    if _eos_sentinel is not None and not snapshot_sidecar_failed and snapshot_mount_ok:
        try:
            raw_sents = _eos_sentinel.list_sentinels(root, viewer=eff_viewer)
            sentinels_out = filter_sentinels_for_private(root, raw_sents, viewer=eff_viewer)
        except Exception:  # noqa: BLE001
            sentinels_out = []

    orchestrator_out: dict[str, Any] = {
        "ok": False,
        "enabled": False,
        "mode": "off",
        "zero_overhead": True,
        "effective_policy": {},
        "circuit_breaker": {},
        "recent_adjudications": [],
        "recent_skeptic_audits": [],
        "pending_escalations": [],
    }
    if _eos_orchestrator is not None and not snapshot_sidecar_failed and snapshot_mount_ok:
        try:
            raw_orch = _eos_orchestrator.orchestrator_status(root)
            if isinstance(raw_orch, dict):
                orchestrator_out = dict(raw_orch)
                pol_obj = orchestrator_out.get("policy") if isinstance(orchestrator_out.get("policy"), dict) else {}
                orchestrator_out.setdefault("effective_policy", pol_obj)
                orchestrator_out.setdefault("circuit_breaker", pol_obj.get("circuit_breaker") if isinstance(pol_obj.get("circuit_breaker"), dict) else {})
                orchestrator_out.setdefault("recent_adjudications", [])
                orchestrator_out.setdefault("recent_skeptic_audits", [])
                orchestrator_out.setdefault("pending_escalations", [])
                orchestrator_out = filter_orchestrator_for_private(
                    root,
                    orchestrator_out,
                    viewer=eff_viewer,
                )
        except Exception:  # noqa: BLE001
            pass

    community_out: dict[str, Any] = {
        "applications_enabled": False,
        "pending_applications": 0,
        "total_applications": 0,
    }
    if _eos_community is not None:
        try:
            comm_cfg = _eos_community.load_community_config(root)
            apps_enabled = bool(comm_cfg.get("applications_enabled", False))
            community_out["applications_enabled"] = apps_enabled
            if apps_enabled:
                all_apps = _eos_community.list_applications(root, status=None)
                community_out["total_applications"] = len(all_apps)
                community_out["pending_applications"] = sum(
                    1
                    for a in all_apps
                    if str(a.get("status") or "pending").strip().lower() == "pending"
                )
        except Exception:  # noqa: BLE001
            pass

    specs_count = sum(
        (1 if e.get("master_doc") else 0) + len(e.get("specs") or [])
        for e in epics_out
    )

    counts_summary = {
        "streams": len(streams_out),
        "epics": len(epics_out),
        "items": len(items_out),
        "cards": len(card_items),
        "specs": specs_count,
        "decisions": len(decisions_out),
        "chronology": len(chronology_static_out),
        "ready_now": sum(1 for c in card_items if c["effective_status"] == "ready"),
        "claimed": sum(1 for c in card_items if c.get("claimed")),
        "held": sum(1 for c in card_items if c.get("hold")),
        "in_progress": sum(1 for c in card_items if c["status"] == "in_progress"),
        "blocked": sum(1 for c in card_items if c["status"] == "blocked"),
        "done": sum(1 for c in card_items if c["status"] == "done"),
        "deferred": sum(1 for c in card_items if c["status"] == "deferred"),
        "open_bugs": sum(1 for c in card_items if c.get("is_bug") and c["status"] not in ("done", "moved", "dropped")),
        "total_bugs": sum(1 for c in card_items if c.get("is_bug")),
        "awaiting_owner": len(awaiting_owner_out),
        "owner_inbox_pending": sum(1 for e in owner_inbox_out if e.get("status") == "pending"),
        "stale_evidence": len(stale_evidence_out),
        "overdue_ledger": len(overdue_ledger_out),
        "knowledge_nodes": len(kg_nodes),
        "knowledge_edges": len(dedup_kg_edges),
        "parse_errors": len(parse_errors),
    }

    try:
        import cns_board as _eos_board

        board_seed = (cfg.get("board") or {}).get("seed_file")
        board_snap = _eos_board.collect_board_snapshot(root, seed_file=board_seed)
        if isinstance(board_snap, dict):
            board_snap = redact_board_snapshot_for_private(
                root,
                board_snap,
                config_path=config_path,
                extra_streams_path=extra_streams_path,
                viewer=eff_viewer,
            )
    except Exception:  # noqa: BLE001
        board_snap = {
            "active_count": 0,
            "presence": [],
            "recently_completed": [],
            "messages": [],
            "total_messages": 0,
            "has_more_active": False,
            "reservations": [],
            "control": {"paused": False, "reason": ""},
            "archives": [],
            "archived_messages_count": 0,
            "archive_index_path": ".eos-board/archive/index.json",
            "board_hash": "",
        }

    # Compute stalled flag on claimed cards while strictly exempting hold:true, awaiting:*, and DEC-*-blocked cards.
    _pres_list = [p for p in (board_snap.get("presence") or []) if isinstance(p, dict)]
    _reclaim_cfg = board_snap.get("reclaim_config") if isinstance(board_snap.get("reclaim_config"), dict) else {}
    _idle_min = float(_reclaim_cfg.get("idle_timeout_minutes") or 60)
    _local_stall_min = float(_reclaim_cfg.get("local_stall_minutes") or 20)
    _now_epoch = datetime.now(timezone.utc).timestamp()
    for _cit in card_items:
        if not _cit.get("claimed"):
            _cit["stalled"] = False
            continue
        _exempt, _ = is_card_stall_exempt(_cit)
        if _exempt:
            _cit["stalled"] = False
            continue
        _cid = str(_cit.get("id") or "")
        _eid = str(_cit.get("epic_id") or "")
        _agent = str(_cit.get("claimed_by") or _cit.get("agent") or "")
        _pres = next(
            (
                p for p in _pres_list
                if (p.get("card") == _cid and (not p.get("epic") or p.get("epic") == _eid))
                or (p.get("agent") and _agent and p.get("agent") == _agent and (not p.get("card") or p.get("card") == _cid))
            ),
            None,
        )
        _raw_stalled = False
        if _pres is not None and isinstance(_pres.get("age_seconds"), (int, float)):
            _raw_stalled = (float(_pres["age_seconds"]) / 60.0) >= _local_stall_min
        elif _pres is None:
            _claimed_ep = _parse_utc_epoch(str(_cit.get("claimed_at") or ""))
            if _claimed_ep is not None:
                _raw_stalled = ((_now_epoch - _claimed_ep) / 60.0) >= _idle_min
        _stalled_val, _ = classify_card_stalled(_cit, raw_stalled=_raw_stalled)
        _cit["stalled"] = _stalled_val

    owner_inbox_out.sort(key=lambda e: (e.get("status") != "pending", e.get("id", "")), reverse=False)
    digest_payload = json.dumps(
        {
            "mount_id": snap_mount_id,
            "backend_id": snap_backend_id,
            "visible_scopes": sorted(eff_viewer.visible),
            "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            "counts": counts_summary,
            "epics": [e["id"] for e in epics_out],
            "items": [
                (
                    i["uid"],
                    i.get("status"),
                    i.get("priority"),
                    i.get("hold"),
                    i.get("claimed"),
                    i.get("title"),
                    i.get("comment_count", 0),
                    i.get("updated_at", ""),
                )
                for i in items_out
            ],
            "inbox": [(e["id"], e["status"]) for e in owner_inbox_out],
        },
        sort_keys=True,
    ).encode("utf-8")
    snapshot_hash = hashlib.sha256(digest_payload).hexdigest()[:12]

    post_upgrade_notice = None
    if include_post_upgrade_notice:
        try:
            import cns_doctor as _eos_doctor

            post_upgrade_notice = _eos_doctor.check_post_upgrade_notice(root, auto_ack_if_clean=False)
        except Exception:  # noqa: BLE001
            post_upgrade_notice = None

    _placeholder_rids = {"example-project", "your-repo", "my-repo"}
    _cfg_rid = str(cfg.get("repo_id") or "").strip()
    _effective_rid = (
        root.name
        if (not _cfg_rid or _cfg_rid.lower() in _placeholder_rids) and root.name
        else (_cfg_rid or root.name)
    )
    _repo_posture_val = str(privacy_policy.get("repo_posture") or "private_may_publish").strip().lower()
    try:
        _pin_res = _eos_priv.verify_repo_privacy_pin(root, privacy_policy)
        _pin_valid = bool(_pin_res.get("valid", True))
    except Exception:  # noqa: BLE001
        _pin_valid = False
    if exclude_private:
        _priv_banner = f"SwarmCNS Privacy Posture: {_repo_posture_val}"
    else:
        try:
            _priv_banner = _eos_priv.format_posture_banner(root, privacy_policy)
        except Exception:  # noqa: BLE001
            _priv_banner = f"SwarmCNS Privacy Posture: {_repo_posture_val}"

    _hub_manifest_present = False
    _hub_opt_in = False
    _hub_manifest_path = root / "cns" / "hub.yaml"
    try:
        if not _hub_manifest_path.is_symlink() and _hub_manifest_path.is_file():
            _hub_manifest_present = True
            import cns_hub as _cns_hub

            _hub_res = _cns_hub.load_and_validate_hub_manifest(root, cns_version=CNS_VERSION)
            _hub_manifest_obj = _hub_res.get("manifest") if isinstance(_hub_res, dict) else None
            if (
                isinstance(_hub_manifest_obj, dict)
                and _hub_manifest_obj.get("hub_opt_in") is True
                and bool(_hub_res.get("ok"))
            ):
                _hub_opt_in = True
    except (OSError, ValueError, ImportError):
        _hub_opt_in = False

    snapshot_out: dict[str, Any] = {
        "schema_version": 1,
        "meta": {
            "cns_version": CNS_VERSION,
            "repo_id": _effective_rid,
            "repo_name": str((cfg.get("site") or {}).get("title") or _effective_rid or root.name),
            "approval_authority": cfg.get("approval_authority") or "Project Owner",
            "repo_root": str(root),
            "post_upgrade_notice": post_upgrade_notice,
            "post_upgrade_notice_deferred": not include_post_upgrade_notice,
            "generated_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
            "exclude_private": exclude_private,
            "visible_scopes": sorted(eff_viewer.visible),
            "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
            "storage": {
                "backend_id": snap_backend_id,
                "mount_id": snap_mount_id,
                "mount_count": snap_mount_count,
            },
            "private_streams_omitted": private_streams_omitted,
            "repo_posture": _repo_posture_val,
            "privacy_pin_valid": _pin_valid,
            "privacy_banner": _priv_banner,
            "private": _repo_posture_val != "public",
            "hub_manifest_present": _hub_manifest_present,
            "hub_opt_in": _hub_opt_in,
            "lite": bool(lite),
            "snapshot_hash": snapshot_hash,
            "enabled_modules": enabled_mods,
            "untrusted_forced_readonly": False,
            "trust_warnings": [],
            "counts": counts_summary,
        },
        "streams": streams_out,
        "epics": epics_out,
        "items": items_out,
        "decisions": decisions_out,
        "owner_inbox": owner_inbox_out,
        "chronology_count": len(chronology_static_out),
        "board": board_snap,
        "progress_map": {
            "nodes": progress_nodes,
            "edges": progress_edges,
        },
        "telemetry": telemetry_out,
        "sentinels": sentinels_out,
        "orchestrator": orchestrator_out,
        "community": community_out,
        "dag": {
            "nodes": dag_nodes,
            "edges": dag_edges,
        },
        "knowledge": {
            "nodes": list(kg_nodes.values()),
            "edges": dedup_kg_edges,
            "coverage": _compute_knowledge_coverage(root, viewer=eff_viewer, epic_mod=epic_mod),
        },
        "audit": {
            "stale_evidence": stale_evidence_out,
            "awaiting_owner": awaiting_owner_out,
            "overdue_ledger": overdue_ledger_out,
            "parse_errors": parse_errors,
        },
    }
    if not lite:
        snapshot_out["chronology_static"] = chronology_static_out
    # Optional modules project under snapshot["modules"][name] (with legacy "reasoning" alias for theory).
    module_snapshots: dict[str, Any] = {}
    for _mod_name, _hooks in _module_hooks_by_name_or_empty(root):
        if hasattr(_hooks, "site_snapshot"):
            try:
                import inspect as _inspect

                _sig = _inspect.signature(_hooks.site_snapshot)
                _mod_kwargs: dict[str, Any] = {}
                if "exclude_private" in _sig.parameters:
                    _mod_kwargs["exclude_private"] = (
                        explicit_exclude_private if "viewer" in _sig.parameters else exclude_private
                    )
                if "viewer" in _sig.parameters:
                    _mod_kwargs["viewer"] = eff_viewer
                proj = _hooks.site_snapshot(root, **_mod_kwargs)
                module_snapshots[_mod_name] = proj
                if _mod_name == "theory":
                    snapshot_out["reasoning"] = proj
            except Exception as exc:  # noqa: BLE001 — keep the dashboard building; validate reports the cause
                parse_errors.append(f"{_mod_name} view: {exc}")
    if module_snapshots:
        snapshot_out["modules"] = module_snapshots
    return snapshot_out


def collect_chronology(
    repo_root: Path | str,
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
    is_static_export: bool = False,
    epic_mod: Any | None = None,
    include_board: bool = True,
) -> dict[str, Any]:
    """Return merged newest-first UTC chronology combining static repo events and live board/pause events."""
    cs = _storage_spi()
    eff_viewer = _resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        is_static_export=bool(is_static_export),
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    eff_exclude_private = eff_viewer.is_static_export or not eff_viewer.can_see(cs.SCOPE_LOCAL_PRIVATE)
    snap = collect_repo_snapshot(
        repo_root,
        config_path=config_path,
        extra_streams_path=extra_streams_path,
        exclude_private=None,
        viewer=eff_viewer,
        epic_mod=epic_mod,
        lite=False,
    )
    static_events = list(snap.get("chronology_static") or [])
    board_events: list[dict[str, Any]] = []

    if include_board:
        root = Path(repo_root).expanduser().resolve()
        board = snap.get("board") if isinstance(snap.get("board"), dict) else {}
        msgs: list[dict[str, Any]] = []
        try:
            import cns_board as _eos_board

            bdir = _eos_board.board_dir(root)
            mpath = bdir / "messages.jsonl"
            if mpath.is_file():
                msgs = _eos_board._read_messages_readonly(mpath)
            else:
                msgs = list(board.get("messages") or [])
        except Exception:  # noqa: BLE001
            msgs = list(board.get("messages") or [])
        msgs = filter_board_records_for_private(
            root,
            msgs,
            config_path=config_path,
            extra_streams_path=extra_streams_path,
            viewer=eff_viewer,
        )

        for msg in msgs:
            ts_raw = str(msg.get("ts") or "")
            ts_utc = normalize_et_to_utc(ts_raw, assume_et=False)
            if not ts_utc:
                continue
            kind = str(msg.get("kind") or "note").strip().lower()
            board_events.append({
                "id": f"board:{msg.get('id', '')}",
                "ts_raw": ts_raw,
                "ts_utc": ts_utc,
                "kind": f"board_{kind}",
                "group": "pause" if kind == "checkin" else "board",
                "epic_id": str(msg.get("epic") or ""),
                "epic_title": "",
                "stream_id": "",
                "card_id": str(msg.get("card") or ""),
                "uid": f"{msg.get('epic')}/{msg.get('card')}" if msg.get("epic") and msg.get("card") else "",
                "actor": str(msg.get("from_user") or msg.get("from_agent") or ""),
                "title": f"[{kind}] {msg.get('from_agent', '')} -> {msg.get('to', '@all')}",
                "summary": str(msg.get("message") or ""),
                "status": str(msg.get("approval_state") or "approved"),
                "rel_path": ".eos-board/messages.jsonl",
                "private": False,
            })

        ctrl = board.get("control") if isinstance(board.get("control"), dict) else {}
        if ctrl.get("paused_at"):
            p_utc = normalize_et_to_utc(ctrl.get("paused_at"), assume_et=False)
            if p_utc:
                board_events.append({
                    "id": f"control:pause:{ctrl.get('control_id') or p_utc}",
                    "ts_raw": str(ctrl.get("paused_at")),
                    "ts_utc": p_utc,
                    "kind": "pause",
                    "group": "pause",
                    "epic_id": "",
                    "epic_title": "",
                    "stream_id": "",
                    "card_id": "",
                    "uid": "",
                    "actor": str(ctrl.get("paused_by") or ""),
                    "title": f"Swarms Paused (epoch {ctrl.get('pause_epoch', 0)})",
                    "summary": str(ctrl.get("reason") or ""),
                    "status": "paused",
                    "rel_path": ".eos-board/control.json",
                    "private": False,
                })
        if ctrl.get("resumed_at"):
            r_utc = normalize_et_to_utc(ctrl.get("resumed_at"), assume_et=False)
            if r_utc:
                board_events.append({
                    "id": f"control:resume:{ctrl.get('control_id') or r_utc}",
                    "ts_raw": str(ctrl.get("resumed_at")),
                    "ts_utc": r_utc,
                    "kind": "resume",
                    "group": "pause",
                    "epic_id": "",
                    "epic_title": "",
                    "stream_id": "",
                    "card_id": "",
                    "uid": "",
                    "actor": str(ctrl.get("resumed_by") or ""),
                    "title": f"Swarms Resumed (epoch {ctrl.get('pause_epoch', 0)})",
                    "summary": str(ctrl.get("resume_message") or ""),
                    "status": "resumed",
                    "rel_path": ".eos-board/control.json",
                    "private": False,
                })

        for arc in (board.get("archives") or []):
            if not isinstance(arc, dict):
                continue
            a_raw = str(arc.get("created_at") or arc.get("last_ts") or "")
            a_utc = normalize_et_to_utc(a_raw, assume_et=False)
            if a_utc:
                board_events.append({
                    "id": f"archive:{arc.get('id', '')}",
                    "ts_raw": a_raw,
                    "ts_utc": a_utc,
                    "kind": "board_archive",
                    "group": "checkpoints",
                    "epic_id": str(arc.get("epic") or ""),
                    "epic_title": "",
                    "stream_id": "",
                    "card_id": "",
                    "uid": "",
                    "actor": str(arc.get("archived_by") or ""),
                    "title": f"Board Archive {arc.get('id', '')} ({arc.get('count', 0)} messages)",
                    "summary": str(arc.get("reason") or ""),
                    "status": "archived",
                    "rel_path": f".eos-board/{arc.get('file') or 'archive/index.json'}",
                    "private": False,
                })

    merged = static_events + board_events
    merged.sort(key=lambda e: (e.get("ts_utc", ""), e.get("id", "")), reverse=True)
    return {
        "events": merged,
        "total": len(merged),
        "static_count": len(static_events),
        "board_count": len(board_events),
    }


def scan_repo_stale_evidence(
    repo_root: Path,
    *,
    config_path: Path | None = None,
    extra_streams_path: Path | None = None,
    exclude_private: bool = False,
    tracked_only: bool = False,
    require_hashes: bool = False,
    require_committed_receipts: bool = False,
    require_git_head_fresh: bool = False,
    strict: bool = False,
    base_ref: str | None = None,
    head_ref: str | None = None,
    check_mirror: bool = False,
    warnings_out: list[dict[str, Any]] | None = None,
    epic_mod: Any = None,
    viewer: Any = None,
) -> list[dict[str, Any]]:
    """Fast repo-wide cross-epic scan returning all stale evidence & claim entries.

    Reads only each epic's ``_eos/work/*.md`` card ``evidence:`` fields and optional
    ``_eos/audit/`` claims, skipping specs, decisions, Knowledge Graph, DAG, owner
    inbox, and board snapshots.
    """
    if epic_mod is None:
        import epic as epic_mod
    import cns_privacy as _eos_priv

    cs = _storage_spi()
    explicit_exclude_private = bool(exclude_private)
    if viewer is not None:
        eff_viewer = _resolve_viewer_context(
            viewer=viewer,
            exclude_private=True if explicit_exclude_private else None,
            default_exclude_private=explicit_exclude_private,
        )
    else:
        eff_viewer = cs.ViewerContext.public_only() if explicit_exclude_private else cs.ViewerContext.local_cli()
    root = Path(repo_root).expanduser().resolve()
    privacy_policy = _eos_priv.load_privacy_policy(root)
    _cfg, configured_streams = _resolve_configured_streams(
        root,
        config_path=config_path,
        extra_streams_path=extra_streams_path,
    )

    claimed_epic_dirs: set[Path] = _collect_claimed_epic_dirs(configured_streams, root)
    seen_epic_dirs: set[Path] = set()
    epic_targets: list[tuple[str, Path]] = []
    epic_stream_scope_map: dict[Path, str] = {}
    scan_mount_ok, scan_mount_roots = _load_mount_scope_roots(root)
    if not scan_mount_ok:
        return []
    scan_sidecar_map: dict[str, str] = {}
    try:
        scan_sidecar_map = _load_sidecar_scope_map(root)
    except Exception:  # noqa: BLE001 — fail closed on symlink/corrupt sidecar
        return []

    import cns_storage_git as _cs_git_sc_disc

    def _record_stream_scope(ep_path: Path, st_scope: str) -> None:
        prev_sc = epic_stream_scope_map.get(ep_path)
        epic_stream_scope_map[ep_path] = (
            st_scope if prev_sc is None else _cs_git_sc_disc._clamp_boundary_scope(prev_sc, st_scope)
        )

    for raw_stream in configured_streams:
        raw_s_priv = _eos_priv._has_explicit_local_private_flag(raw_stream)
        raw_sv_val = raw_stream.get("_normalized_visibility")
        if raw_sv_val is None:
            raw_sv_val = raw_stream.get("visibility")
        stream_eff_scope = _clamp_explicit_meta_scope(
            raw_stream,
            explicit_private=raw_s_priv,
            cs_git_mod=_cs_git_sc_disc,
        )
        if raw_sv_val is not None:
            stream_eff_scope = _cs_git_sc_disc._clamp_boundary_scope(
                stream_eff_scope,
                _clamp_explicit_meta_scope({"visibility": raw_sv_val}, cs_git_mod=_cs_git_sc_disc),
            )
        title = str(raw_stream.get("title") or raw_stream.get("id") or "Stream")
        sid = str(raw_stream.get("id") or _slugify(title))
        kind = str(raw_stream.get("kind") or "epics_dir")
        rel_path_str = str(raw_stream.get("path") or "")
        is_custom_stream = bool(raw_stream.get("custom", False))

        if kind == "epics_list":
            for ep_rel in raw_stream.get("paths") or []:
                ep_dir = (root / str(ep_rel)).resolve()
                if ep_dir.is_dir():
                    _record_stream_scope(ep_dir, stream_eff_scope)
                    if ep_dir not in seen_epic_dirs:
                        seen_epic_dirs.add(ep_dir)
                        epic_targets.append((sid, ep_dir))
        elif kind == "epics_dir":
            base_paths = raw_stream.get("paths") or ([rel_path_str] if rel_path_str else [])
            for bp in base_paths:
                target = (root / str(bp)).resolve()
                if not target.is_dir():
                    continue
                target_in_custom_storage = _is_custom_stream_storage_path(target, root)
                for ep_dir in _discover_epic_dirs(
                    target,
                    max_depth=int(raw_stream.get("max_depth", 4)),
                    prune_nested_projects=False,
                ):
                    resolved = ep_dir.resolve()
                    if resolved in claimed_epic_dirs:
                        continue
                    if not is_custom_stream and not target_in_custom_storage and _is_custom_stream_storage_path(resolved, root):
                        continue
                    _record_stream_scope(resolved, stream_eff_scope)
                    if resolved not in seen_epic_dirs:
                        seen_epic_dirs.add(resolved)
                        epic_targets.append((sid, resolved))
        elif kind in ("epic_stream", "cns_epics"):
            target = (root / rel_path_str).resolve() if rel_path_str else root
            if (cns_config.resolve_epic_meta_dir(target) / "EPIC.md").is_file():
                _record_stream_scope(target, stream_eff_scope)
                if target not in seen_epic_dirs:
                    seen_epic_dirs.add(target)
                    epic_targets.append((sid, target))
            elif kind == "cns_epics" and target.is_dir():
                for ep_dir in _discover_epic_dirs(
                    target,
                    max_depth=int(raw_stream.get("max_depth", 4)),
                    prune_nested_projects=False,
                ):
                    resolved = ep_dir.resolve()
                    _record_stream_scope(resolved, stream_eff_scope)
                    if resolved not in seen_epic_dirs:
                        seen_epic_dirs.add(resolved)
                        epic_targets.append((sid, resolved))

    # First pass checks card evidence without spawning per-file git subprocesses.
    # If tracked_only=True, batch any missing relative candidates through a single git check-ignore --stdin,
    # preserving exact epic-by-epic claim/card ordering.
    stale_evidence_out: list[dict[str, Any]] = []
    ordered_entries: list[tuple[str, Any]] = []
    missing_rel_candidates: list[str] = []
    loaded_epics: list[tuple[str, Any, dict[str, Any], dict[str, str], dict[str, bool]]] = []

    for stream_id, ep_dir in epic_targets:
        import cns_storage_git as _cs_git_sc

        ep_md = cns_config.resolve_epic_meta_dir(ep_dir) / "EPIC.md"
        ep_is_priv_scan = False
        ep_scope_id_scan = cs.SCOPE_PUBLIC
        ep_st_floor_scan = epic_stream_scope_map.get(ep_dir)
        ep_floor_scan: str | None = None
        if ep_st_floor_scan is not None and ep_st_floor_scan != cs.SCOPE_PUBLIC:
            ep_floor_scan = ep_st_floor_scan
        if scan_mount_roots:
            ep_mnt_floor_scan = _mount_default_scope_for_path(ep_dir, scan_mount_roots, repo_root=root)
            if ep_mnt_floor_scan is not None:
                ep_floor_scan = (
                    ep_mnt_floor_scan
                    if ep_floor_scan is None
                    else _cs_git_sc._clamp_boundary_scope(ep_floor_scan, ep_mnt_floor_scan)
                )
        if scan_sidecar_map:
            ep_rel_scan = _rel_display(ep_dir, root).replace("\\", "/").strip("/")
            ep_sc_floor = _sidecar_epic_scope_floor(scan_sidecar_map, ep_rel_scan, _cs_git_sc)
            if ep_sc_floor is not None:
                ep_floor_scan = (
                    ep_sc_floor
                    if ep_floor_scan is None
                    else _cs_git_sc._clamp_boundary_scope(ep_floor_scan, ep_sc_floor)
                )
        if ep_floor_scan is not None:
            if (explicit_exclude_private and ep_floor_scan != cs.SCOPE_PUBLIC) or not eff_viewer.can_see(ep_floor_scan):
                continue
        if ep_md.is_symlink():
            ep_is_priv_scan = True
            ep_scope_id_scan = cs.SCOPE_LOCAL_PRIVATE
        else:
            ep_fm: dict[str, Any] = {}
            ep_read_scope_scan: str | None = None
            if ep_md.is_file():
                try:
                    raw_ep_scan, _trunc_ep_scan, ep_read_scope_scan = _safe_read_text_with_scope(
                        ep_md, repo_root=root, viewer=eff_viewer, skip_cache=True
                    )
                except (cs.ArtifactLockedError, cs.ArtifactRedactedError, cs.PathEscapeError):
                    continue
                ep_fm, _ = _split_front_matter(raw_ep_scan)
            ep_is_priv_scan = _is_epic_meta_private(ep_fm) or _eos_priv.is_epic_in_private_stream(
                root, ep_dir, policy=privacy_policy, configured_streams=configured_streams
            )
            ep_scope_id_scan = _clamp_explicit_meta_scope(
                ep_fm,
                explicit_private=ep_is_priv_scan,
                cs_git_mod=_cs_git_sc,
            )
            if ep_st_floor_scan is not None and ep_st_floor_scan != cs.SCOPE_PUBLIC:
                ep_scope_id_scan = _cs_git_sc._clamp_boundary_scope(
                    ep_scope_id_scan, ep_st_floor_scan
                )
            if ep_read_scope_scan:
                ep_scope_id_scan = _cs_git_sc._clamp_boundary_scope(
                    ep_scope_id_scan, _norm_scope_preserving_conflict(ep_read_scope_scan, _cs_git_sc)
                )
        if ep_floor_scan is not None:
            ep_scope_id_scan = _cs_git_sc._clamp_boundary_scope(ep_scope_id_scan, ep_floor_scan)
        if ep_scope_id_scan in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE) and isinstance(ep_fm, dict) and ep_fm:
            if _eos_priv.card_has_local_private_policy(
                ep_fm,
                root,
                epic_root=ep_dir,
                policy=privacy_policy,
            ):
                ep_scope_id_scan = cs.SCOPE_LOCAL_PRIVATE
                ep_is_priv_scan = True
        if (
            explicit_exclude_private
            and (ep_is_priv_scan or ep_scope_id_scan != cs.SCOPE_PUBLIC)
        ) or not eff_viewer.can_see(ep_scope_id_scan):
            continue
        try:
            ep = epic_mod.load_epic(ep_dir)
        except Exception:
            continue

        cards, _card_errs = epic_mod.load_cards(ep, viewer=eff_viewer)
        valid_cards: dict[str, Any] = {}
        card_scopes_scan: dict[str, str] = {}
        card_priv_scan: dict[str, bool] = {}
        for cid, card in cards.items():
            if card.error or getattr(card, "read_state", "readable") != "readable":
                continue
            c_meta = getattr(card, "meta", None) or {}
            c_matches_priv = _card_matches_private_policy(
                card, privacy_policy, root, cns_priv_mod=_eos_priv
            )
            c_attr_scope = getattr(card, "scope_id", None)
            c_scope_id = _clamp_explicit_meta_scope(
                c_meta,
                extra_scope=c_attr_scope,
                explicit_private=bool(ep_is_priv_scan or ep_scope_id_scan == cs.SCOPE_LOCAL_PRIVATE),
                cs_git_mod=_cs_git_sc,
            )
            if scan_sidecar_map:
                c_rel_scan = _card_rel_display(card, root)
                if c_rel_scan:
                    c_sc_floor = _sidecar_card_scope_floor(scan_sidecar_map, c_rel_scan, _cs_git_sc)
                    if c_sc_floor is not None:
                        c_scope_id = _cs_git_sc._clamp_boundary_scope(c_scope_id, c_sc_floor)
            if ep_scope_id_scan and ep_scope_id_scan != cs.SCOPE_PUBLIC:
                c_scope_id = _cs_git_sc._clamp_boundary_scope(c_scope_id, ep_scope_id_scan)
            if c_scope_id in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                if _eos_priv.card_has_local_private_policy(
                    c_meta,
                    root,
                    epic_root=ep.root,
                    policy=privacy_policy,
                ):
                    c_scope_id = cs.SCOPE_LOCAL_PRIVATE
                elif c_matches_priv and c_scope_id == cs.SCOPE_PUBLIC:
                    c_scope_id = cs.SCOPE_REPO_PRIVATE
            c_is_priv_out = bool(
                ep_is_priv_scan
                or c_matches_priv
                or (c_scope_id != cs.SCOPE_PUBLIC and c_scope_id != cs.SCOPE_REPO_PRIVATE)
            )
            if (explicit_exclude_private and (c_is_priv_out or c_matches_priv)) or not eff_viewer.can_see(c_scope_id):
                continue
            valid_cards[cid] = card
            card_scopes_scan[cid] = c_scope_id
            card_priv_scan[cid] = c_is_priv_out
        loaded_epics.append((stream_id, ep, valid_cards, card_scopes_scan, card_priv_scan))

        audit_dir = (
            _audit_state._resolve_audit_dir(ep.root)
            if _audit_state is not None
            else (ep.eos / "audit")
        )
        has_audit_registry = (audit_dir / "claims.yaml").is_file() or (audit_dir / "AUTHORITY.json").is_file()
        if _audit_state is not None and has_audit_registry:
            try:
                import cns_storage_git as _cs_git_sc

                claims_eval = _audit_state.evaluate_epic(ep.root, cards=valid_cards)
                for claim in claims_eval:
                    _cl_vis, cl_priv, _cl_is_lp, cl_scope_id = _derive_claim_scope_and_privacy(
                        claim,
                        ep_root=ep.root,
                        ep_scope_id=ep_scope_id_scan,
                        ep_is_private=ep_is_priv_scan,
                        policy=privacy_policy,
                        repo_root=root,
                        cns_priv_mod=_eos_priv,
                        cs_mod=cs,
                        cs_git_mod=_cs_git_sc,
                    )
                    if (explicit_exclude_private and cl_priv) or not eff_viewer.can_see(cl_scope_id):
                        continue
                    cid_str = str(claim.get("id") or "")
                    c_stale = str(claim.get("binding_status") or "") == "NEEDS_REVIEW"
                    c_problems = list(claim.get("binding_problems") or claim.get("problems") or [])
                    if c_stale:
                        entry = {
                            "uid": f"{ep.name}/claim/{cid_str}",
                            "kind": "claim",
                            "epic_id": ep.name,
                            "stream_id": stream_id,
                            "title": str(claim.get("title") or cid_str),
                            "reasons": c_problems or ["stale claim hash"],
                            "rel_path": _rel_display(audit_dir, root),
                            "private": cl_priv,
                            "scope_id": cl_scope_id,
                        }
                        if tracked_only:
                            ordered_entries.append(("claim", entry))
                        else:
                            stale_evidence_out.append(entry)
            except Exception:
                pass

        for cid, card in valid_cards.items():
            if exclude_private and _card_matches_private_policy(
                card, privacy_policy, root, cns_priv_mod=_eos_priv
            ):
                continue
            if not card.lst("evidence"):
                continue
            if not tracked_only:
                unhashed_refs: list[str] = []
                is_stale, stale_reasons = _check_card_evidence(
                    epic_mod,
                    ep,
                    card,
                    tracked_only=False,
                    repo_root=root,
                    require_hashes=require_hashes,
                    require_committed_receipts=require_committed_receipts,
                    unhashed_out=unhashed_refs,
                )
                if unhashed_refs and warnings_out is not None:
                    warnings_out.append({
                        "uid": f"{ep.name}/{cid}",
                        "kind": "unhashed_evidence",
                        "epic_id": ep.name,
                        "stream_id": stream_id,
                        "title": card.title,
                        "paths": unhashed_refs,
                        "rel_path": _rel_display(card.path, root),
                    })
                if is_stale:
                    ep_all_done_info = (
                        epic_mod._detect_all_cards_done_active_epic(ep, valid_cards)
                        if hasattr(epic_mod, "_detect_all_cards_done_active_epic")
                        else None
                    )
                    downstream_chains = (
                        epic_mod._find_done_downstream_dependents(cid, valid_cards)
                        if str(card.status or "").strip().lower() == "done"
                        and hasattr(epic_mod, "_find_done_downstream_dependents")
                        else []
                    )
                    stale_rec: dict[str, Any] = {
                        "uid": f"{ep.name}/{cid}",
                        "kind": "card",
                        "epic_id": ep.name,
                        "stream_id": stream_id,
                        "title": card.title,
                        "reasons": stale_reasons,
                        "rel_path": _rel_display(card.path, root),
                        "private": card_priv_scan.get(cid, False),
                        "scope_id": card_scopes_scan.get(cid, cs.SCOPE_PUBLIC),
                    }
                    if ep_all_done_info is not None:
                        stale_rec["epic_all_cards_done"] = True
                    if downstream_chains:
                        stale_rec["downstream_done_chains"] = downstream_chains
                    stale_evidence_out.append(stale_rec)
            else:
                unhashed_raw: list[str] = []
                is_stale_raw, stale_reasons_raw = _check_card_evidence(
                    epic_mod,
                    ep,
                    card,
                    tracked_only=True,
                    repo_root=root,
                    ignored_paths=set(),
                    require_hashes=require_hashes,
                    require_committed_receipts=require_committed_receipts,
                    unhashed_out=unhashed_raw,
                )
                if is_stale_raw or unhashed_raw:
                    for reason in stale_reasons_raw:
                        if reason.startswith("missing evidence path: "):
                            cand = reason[len("missing evidence path: "):].split(" (package split?", 1)[0]
                            missing_rel_candidates.append(cand)
                            repo_rel = _repo_rel_evidence_candidate(ep, root, cand)
                            if repo_rel:
                                missing_rel_candidates.append(repo_rel)
                    ordered_entries.append((
                        "card",
                        (
                            stream_id,
                            ep,
                            card,
                            card_priv_scan.get(cid, False),
                            card_scopes_scan.get(cid, cs.SCOPE_PUBLIC),
                        ),
                    ))

    ignored: set[str] = set()
    if tracked_only:
        ignored = _batch_gitignored(root, missing_rel_candidates) if missing_rel_candidates else set()
        for kind_tag, payload in ordered_entries:
            if kind_tag == "claim":
                stale_evidence_out.append(payload)
            else:
                stream_id, ep, card, card_priv_t, card_scope_t = payload
                unhashed_refs_t: list[str] = []
                is_stale, stale_reasons = _check_card_evidence(
                    epic_mod,
                    ep,
                    card,
                    tracked_only=True,
                    repo_root=root,
                    ignored_paths=ignored,
                    require_hashes=require_hashes,
                    require_committed_receipts=require_committed_receipts,
                    unhashed_out=unhashed_refs_t,
                )
                if unhashed_refs_t and warnings_out is not None:
                    warnings_out.append({
                        "uid": f"{ep.name}/{card.id}",
                        "kind": "unhashed_evidence",
                        "epic_id": ep.name,
                        "stream_id": stream_id,
                        "title": card.title,
                        "paths": unhashed_refs_t,
                        "rel_path": _rel_display(card.path, root),
                    })
                if is_stale:
                    stale_evidence_out.append({
                        "uid": f"{ep.name}/{card.id}",
                        "kind": "card",
                        "epic_id": ep.name,
                        "stream_id": stream_id,
                        "title": card.title,
                        "reasons": stale_reasons,
                        "rel_path": _rel_display(card.path, root),
                        "private": card_priv_t,
                        "scope_id": card_scope_t,
                    })

    # Unified verify-receipt integrity check (cns_proof.check_receipt_integrity):
    # validates receipt headers/binding/PASS/0/SHA-256, optional Git HEAD & owned_files_sha256,
    # optional mirror cross-check, and optional base-branch forged/mutated receipt detection.
    import cns_proof as _cns_proof

    by_uid = {item["uid"]: item for item in stale_evidence_out if isinstance(item, dict) and item.get("uid")}
    for stream_id, ep, valid_cards, card_scopes_scan, card_priv_scan in loaded_epics:
        for cid, card in valid_cards.items():
            if card.status != "done":
                continue
            if exclude_private and _card_matches_private_policy(
                card, privacy_policy, root, cns_priv_mod=_eos_priv
            ):
                continue
            ev_list = card.lst("evidence")
            if not ev_list:
                continue
            has_verify_ref = any(
                bool(_VERIFY_RECEIPT_NAME_RE.match(Path(cand).name))
                for raw_r in ev_list
                for cand in (_evidence_candidate_token(raw_r.strip()),)
                if cand is not None
            )
            if not has_verify_ref:
                continue
            integrity = _cns_proof.check_receipt_integrity(
                root,
                ep,
                card,
                base_ref=base_ref,
                head_ref=head_ref,
                strict=bool(strict or require_git_head_fresh or base_ref),
                require_hashes=require_hashes,
                require_committed_receipts=require_committed_receipts,
                require_head_match=bool(require_git_head_fresh),
                check_mirror=check_mirror,
                tracked_only=tracked_only,
                ignored_paths=ignored,
                epic_mod=epic_mod,
            )
            # In tracked_only mode without require_hashes/require_committed_receipts, gitignored
            # receipts are intentionally ignored by _check_card_evidence above.
            if tracked_only and not require_hashes and not require_committed_receipts:
                if integrity.get("missing_evidence") and not integrity.get("receipts"):
                    continue
            receipt_reasons = [
                r
                for r in (integrity.get("reasons") or [])
                if r and not (
                    tracked_only
                    and not require_hashes
                    and not require_committed_receipts
                    and "references missing evidence file(s)" in r
                )
            ]
            if not integrity.get("ok") and receipt_reasons:
                uid = f"{ep.name}/{cid}"
                if uid in by_uid:
                    existing_reasons = list(by_uid[uid].get("reasons") or [])
                    for r in receipt_reasons:
                        if r not in existing_reasons:
                            existing_reasons.append(r)
                    by_uid[uid]["reasons"] = existing_reasons
                else:
                    entry = {
                        "uid": uid,
                        "kind": "card",
                        "epic_id": ep.name,
                        "stream_id": stream_id,
                        "title": card.title,
                        "reasons": receipt_reasons,
                        "rel_path": _rel_display(card.path, root),
                        "private": card_priv_scan.get(cid, False),
                        "scope_id": card_scopes_scan.get(cid, cs.SCOPE_PUBLIC),
                    }
                    stale_evidence_out.append(entry)
                    by_uid[uid] = entry

    return stale_evidence_out
