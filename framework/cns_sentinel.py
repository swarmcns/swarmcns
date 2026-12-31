"""Crash-safe Swarm Chaining Sentinels for EOS Metaswarms.

Provides atomic, gitignored JSON sentinel records stored under
``<primary_repo_root>/.eos-board/sentinels/<slug>.json`` (automatically shared
across separate chats, IDEs, and linked ``git worktree`` checkouts on the same
machine without polluting ``git status``).

Use Sentinels to sequence independent overnight or multi-epic swarm sessions
across external exit gates that individual cards do not capture:

- Post-card ``git push`` + confirmed green CI (``ci_verified_green: true``)
- Fail-closed ``BLOCKED`` signaling with ``error_summary``
- Exact ``head_sha`` verification and ``high_water_marks`` numbering offsets

Exit-code convention for ``epic.py sentinel check``:
- ``0``: ``READY`` (and ``ci_verified_green`` is True if ``--require-ci``)
- ``2``: ``PENDING`` or missing (or ``ci_verified_green`` false with ``--require-ci``)
- ``3``: ``BLOCKED`` (downstream watcher should cancel its timer and alert human)
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from _atomic import atomic_write_json
import cns_board

try:
    import cns_config  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_config  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        cns_config = None  # type: ignore[assignment]

SENTINELS_SUBDIR = "sentinels"
VALID_SENTINEL_STATUSES: tuple[str, ...] = ("PENDING", "READY", "BLOCKED")
SENTINEL_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_SENTINEL_BYTES = 128 * 1024
ORIGIN_AUTO = "auto"
ORIGIN_EXPLICIT = "explicit"
VALID_SENTINEL_ORIGINS: tuple[str, ...] = (ORIGIN_AUTO, ORIGIN_EXPLICIT)
# Standing / ledger / triage streams never terminate at ``done == total``; they
# must not mint auto-sentinel bookmarks. Extended at runtime with
# ``cns_config.NON_CODE_STANDING_STREAM_IDS`` and configured standing streams.
_STANDING_STREAM_ID_FALLBACK: frozenset[str] = frozenset({
    "crm", "ideas", "inbox", "roadmap", "watchlist", "advisory", "notes", "bugs",
})


class SentinelError(ValueError):
    """Raised on invalid sentinel slug, status, or corrupted sentinel payload."""


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_slug(slug: str) -> str:
    clean = str(slug or "").strip()
    if (
        not clean
        or "\x00" in clean
        or "/" in clean
        or "\\" in clean
        or ".." in clean
        or not SENTINEL_SLUG_RE.match(clean)
    ):
        raise SentinelError(
            f"Invalid sentinel slug {slug!r}; must match {SENTINEL_SLUG_RE.pattern}"
        )
    return clean


def validate_status(status: str) -> str:
    clean = str(status or "").strip().upper()
    if clean not in VALID_SENTINEL_STATUSES:
        raise SentinelError(
            f"Invalid sentinel status {status!r}; expected one of {', '.join(VALID_SENTINEL_STATUSES)}"
        )
    return clean


def sentinels_dir(repo_root: Path | str) -> Path:
    return cns_board.board_dir(repo_root) / SENTINELS_SUBDIR


def sentinel_path(repo_root: Path | str, slug: str) -> Path:
    clean = validate_slug(slug)
    sdir = sentinels_dir(repo_root)
    candidate = sdir / f"{clean}.json"
    # Containment guard (defends against symlink tricks even after regex validation)
    try:
        candidate.resolve().relative_to(sdir.resolve())
    except ValueError as exc:
        raise SentinelError(f"Sentinel path escapes sentinels directory: {clean!r}") from exc
    return candidate


def _detect_git_head(repo_root: Path | str, *, store: Any = None) -> str:
    if store is not None:
        try:
            if not bool(store.capabilities().supports_git_history):
                return ""
        except Exception:
            return ""
    resolved_root = Path(repo_root).expanduser().resolve()
    try:
        try:
            import cns_worktree as _cns_wt
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
    except ImportError:
        return ""
    try:
        if _cns_wt.resolve_git_common_dir(resolved_root) is None:
            return ""
    except Exception:
        return ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(resolved_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def parse_kv_pairs(pairs: list[str] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for raw in pairs or []:
        if "=" not in raw:
            raise SentinelError(f"Expected key=value pair, got {raw!r}")
        k, v = raw.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            raise SentinelError(f"Empty key in pair {raw!r}")
        # Preserve ints cleanly for numeric high_water_marks while keeping zero-padded strings (e.g. '0104') as strings
        if re.fullmatch(r"0|[1-9][0-9]*", v):
            out[k] = int(v)
        else:
            out[k] = v
    return out


def _scope_dir_hash(scope_id: str) -> str:
    return hashlib.sha256(str(scope_id).encode("utf-8")).hexdigest()[:16]


def _scoped_sentinel_logical_key(scope_id: str, slug: str) -> str:
    return f".cns-board/scopes/{_scope_dir_hash(scope_id)}/sentinels/{slug}.json"


def _resolve_sentinel_registry(repo_root: Path | str, registry: Any = None) -> Any:
    if registry is not None:
        return registry
    try:
        import cns_storage  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage  # type: ignore[no-redef]
    root = cns_board.resolve_primary_repo_root(repo_root)
    return cns_storage.StoreRegistry.for_repo(root)


def _read_scoped_sentinel(
    repo_root: Path | str,
    slug: str,
    scope_id: str,
    *,
    viewer: Any = None,
    registry: Any = None,
    store: Any = None,
    mount_id: str | None = None,
) -> dict[str, Any] | None:
    try:
        import cns_storage  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage  # type: ignore[no-redef]
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.create(
        viewer_id="sentinel-reader",
        visible=frozenset({scope_id}),
    )
    if not eff_viewer.can_see(scope_id):
        return None
    for provider in _sentinel_providers(repo_root, registry=registry, store=store, mount_id=mount_id):
        caps = provider.capabilities()
        prov_mount = str(
            getattr(provider, "mount_id", None)
            or (str(mount_id).strip() if mount_id else cns_storage.DEFAULT_MOUNT)
        )
        ref = cns_storage.ObjRef(
            backend=caps.backend_id,
            mount=prov_mount,
            logical_key=_scoped_sentinel_logical_key(scope_id, slug),
        )
        try:
            res = provider.read(ref, viewer=eff_viewer)
        except cns_storage.ArtifactNotFoundError:
            continue
        if not isinstance(res, cns_storage.Readable):
            continue
        try:
            raw = json.loads(res.as_text())
        except json.JSONDecodeError as exc:
            raise SentinelError(f"Corrupted scoped sentinel JSON at {ref.uri}: {exc}") from exc
        if not isinstance(raw, dict):
            raise SentinelError(f"Scoped sentinel payload must be a JSON object: {ref.uri}")
        return raw
    return None


def set_sentinel(
    repo_root: Path | str,
    slug: str,
    *,
    status: str,
    head_sha: str | None = None,
    ci_verified_green: bool = False,
    completed_epics: list[str] | None = None,
    gates_passed: list[str] | None = None,
    ci_runs: dict[str, str] | None = None,
    high_water_marks: dict[str, Any] | None = None,
    next_series: str = "",
    by_agent: str = "coordinator",
    error_summary: str = "",
    notes: str = "",
    broadcast: bool = False,
    origin: str = ORIGIN_EXPLICIT,
    scope_id: str | None = None,
    registry: Any = None,
    store: Any = None,
    mount_id: str | None = None,
) -> dict[str, Any]:
    """Atomically write a Swarm Chaining Sentinel JSON record.

    - ``"public"`` stays under ``.cns-board/sentinels/<slug>.json`` (zero-overhead compat).
    - Non-public scopes route through ``cns_storage.StoreRegistry`` / ``ArtifactStoreProvider``
      to ``.cns-board/scopes/<scope_hash>/sentinels/<slug>.json`` (``0o600``) and suppress
      plaintext broadcast to the public board.
    - ``origin`` is ``"explicit"`` for operator/agent-authored sentinels (``sentinel set``,
      chained ``next_series``) and ``"auto"`` for passive bookmarks maintained by
      :func:`sync_epic_auto_sentinel`.
    """
    clean_slug = validate_slug(slug)
    clean_status = validate_status(status)
    clean_origin = str(origin or ORIGIN_EXPLICIT).strip().lower()
    if clean_origin not in VALID_SENTINEL_ORIGINS:
        raise SentinelError(f"origin must be one of {VALID_SENTINEL_ORIGINS}, got {origin!r}")
    resolved_head = (
        str(head_sha).strip()
        if head_sha is not None and str(head_sha).strip()
        else _detect_git_head(repo_root, store=store)
    )

    if clean_status == "BLOCKED" and not str(error_summary or "").strip():
        raise SentinelError("status='BLOCKED' requires a non-empty error_summary")

    eff_scope = "public"
    if scope_id is not None:
        try:
            import cns_storage  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover
            from . import cns_storage  # type: ignore[no-redef]
        eff_scope = cns_storage.validate_scope_id(str(scope_id).strip())

    record: dict[str, Any] = {
        "schema_version": 1,
        "slug": clean_slug,
        "status": clean_status,
        "head_sha": resolved_head,
        "ci_verified_green": bool(ci_verified_green),
        "completed_epics": [str(x).strip() for x in (completed_epics or []) if str(x).strip()],
        "gates_passed": [str(x).strip() for x in (gates_passed or []) if str(x).strip()],
        "ci_runs": {str(k).strip(): str(v).strip() for k, v in (ci_runs or {}).items() if str(k).strip()},
        "high_water_marks": {str(k).strip(): v for k, v in (high_water_marks or {}).items() if str(k).strip()},
        "next_series": str(next_series or "").strip(),
        "by_agent": str(by_agent or "coordinator").strip() or "coordinator",
        "error_summary": str(error_summary or "").strip(),
        "notes": str(notes or "").strip(),
        "origin": clean_origin,
        "updated_at_utc": _utc_iso(),
    }

    if eff_scope != "public":
        try:
            import cns_storage  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover
            from . import cns_storage  # type: ignore[no-redef]
        record["scope_id"] = eff_scope
        providers = _sentinel_providers(repo_root, registry=registry, store=store, mount_id=mount_id)
        provider = providers[0]
        caps = provider.capabilities()
        prov_mount = str(
            getattr(provider, "mount_id", None)
            or (str(mount_id).strip() if mount_id else cns_storage.DEFAULT_MOUNT)
        )
        ref = cns_storage.ObjRef(
            backend=caps.backend_id,
            mount=prov_mount,
            logical_key=_scoped_sentinel_logical_key(eff_scope, clean_slug),
        )
        payload = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
        provider.write_cas(
            ref,
            payload,
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=eff_scope,
            mode=0o600,
        )
        return {
            "ok": True,
            "path": ref.uri,
            "ref": ref.uri,
            "scope_id": eff_scope,
            "sentinel": record,
        }

    path = sentinel_path(repo_root, clean_slug)
    atomic_write_json(path, record, indent=2, ensure_ascii=False)

    if broadcast:
        msg_bits = [f"[sentinel:{clean_slug}] status={clean_status}"]
        if resolved_head:
            msg_bits.append(f"head={resolved_head[:12]}")
        if ci_verified_green:
            msg_bits.append("ci=green")
        if record["completed_epics"]:
            msg_bits.append("epics=" + ",".join(record["completed_epics"]))
        if record["error_summary"]:
            msg_bits.append(f"error={record['error_summary']}")
        elif record["notes"]:
            msg_bits.append(record["notes"])
        try:
            cns_board.post_message(
                repo_root,
                from_agent=record["by_agent"],
                message=" | ".join(msg_bits)[:1800],
                kind="handoff",
                sender_type="agent",
            )
        except Exception:
            # Broadcast is best-effort visibility; atomic local sentinel remains authoritative
            pass

    return {
        "ok": True,
        "path": str(path),
        "sentinel": record,
    }


def _read_sentinel_file(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise SentinelError(f"Sentinel file missing or unsafe: {path}")
    if path.stat().st_size > MAX_SENTINEL_BYTES:
        raise SentinelError(f"Sentinel file exceeds {MAX_SENTINEL_BYTES} bytes: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SentinelError(f"Corrupted sentinel JSON at {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise SentinelError(f"Sentinel payload must be a JSON object: {path}")
    return raw


def _missing_sentinel_result(clean_slug: str, path_str: str) -> dict[str, Any]:
    return {
        "exists": False,
        "slug": clean_slug,
        "path": path_str,
        "status": "MISSING",
        "ready": False,
        "blocked": False,
        "exit_code": 2,
        "reason": "Sentinel does not exist yet; continue waiting.",
        "sentinel": None,
    }


def _evaluate_sentinel_record(
    repo_root: Path | str,
    clean_slug: str,
    path_str: str,
    rec: dict[str, Any],
    *,
    require_ci: bool = False,
    verify_head: bool = False,
    scope_id: str | None = None,
    store: Any = None,
) -> dict[str, Any]:
    st = str(rec.get("status") or "PENDING").strip().upper()
    ci_ok = bool(rec.get("ci_verified_green", False))
    sentinel_head = str(rec.get("head_sha") or "").strip()
    local_head = _detect_git_head(repo_root, store=store) if verify_head else ""
    head_matches = (not verify_head) or (bool(sentinel_head) and sentinel_head == local_head)

    extra_scope: dict[str, Any] = {}
    eff_scope = str(scope_id or rec.get("scope_id") or "").strip()
    if eff_scope:
        extra_scope["scope_id"] = eff_scope

    if st == "BLOCKED":
        return {
            "exists": True,
            "slug": clean_slug,
            "path": path_str,
            "status": "BLOCKED",
            "ready": False,
            "blocked": True,
            "ci_verified_green": ci_ok,
            "head_matches_local": head_matches,
            "exit_code": 3,
            "reason": str(rec.get("error_summary") or "Upstream reported BLOCKED."),
            "sentinel": rec,
            **extra_scope,
        }

    if st == "READY":
        if require_ci and not ci_ok:
            return {
                "exists": True,
                "slug": clean_slug,
                "path": path_str,
                "status": "READY",
                "ready": False,
                "blocked": False,
                "ci_verified_green": False,
                "head_matches_local": head_matches,
                "exit_code": 2,
                "reason": "Sentinel is READY but ci_verified_green is false (--require-ci).",
                "sentinel": rec,
                **extra_scope,
            }
        if verify_head and not head_matches:
            return {
                "exists": True,
                "slug": clean_slug,
                "path": path_str,
                "status": "READY",
                "ready": False,
                "blocked": False,
                "ci_verified_green": ci_ok,
                "head_matches_local": False,
                "local_head": local_head,
                "exit_code": 2,
                "reason": f"Local HEAD ({local_head[:12] or '?'}) does not match sentinel head_sha ({sentinel_head[:12] or '?'}); fetch/fast-forward first.",
                "sentinel": rec,
                **extra_scope,
            }
        return {
            "exists": True,
            "slug": clean_slug,
            "path": path_str,
            "status": "READY",
            "ready": True,
            "blocked": False,
            "ci_verified_green": ci_ok,
            "head_matches_local": head_matches,
            "exit_code": 0,
            "reason": "Sentinel is READY; safe to start downstream series.",
            "sentinel": rec,
            **extra_scope,
        }

    return {
        "exists": True,
        "slug": clean_slug,
        "path": path_str,
        "status": st,
        "ready": False,
        "blocked": False,
        "ci_verified_green": ci_ok,
        "head_matches_local": head_matches,
        "exit_code": 2,
        "reason": f"Sentinel status is {st}; continue waiting.",
        "sentinel": rec,
        **extra_scope,
    }


def _sentinel_providers(
    repo_root: Path | str,
    *,
    registry: Any = None,
    store: Any = None,
    mount_id: str | None = None,
) -> list[Any]:
    if store is not None:
        if hasattr(store, "list_mounts") and hasattr(store, "get_provider"):
            registry = store
        elif hasattr(store, "read") and hasattr(store, "capabilities"):
            return [store]
    reg = _resolve_sentinel_registry(repo_root, registry)
    if mount_id:
        return [reg.get_provider(str(mount_id).strip())]
    return [reg.get_provider(mid) for mid in reg.list_mounts()]


def check_sentinel(
    repo_root: Path | str,
    slug: str,
    *,
    require_ci: bool = False,
    verify_head: bool = False,
    viewer: Any = None,
    scope_id: str | None = None,
    registry: Any = None,
    store: Any = None,
    mount_id: str | None = None,
) -> dict[str, Any]:
    """Read and evaluate a sentinel without mutating any state.

    Resolves public sentinels under ``.cns-board/sentinels/<slug>.json`` and
    per-scope isolated sentinels via ``ArtifactStoreProvider`` strictly within
    ``viewer`` clearance (fail-closed: uncleared scopes return ``MISSING``).

    Returns a dictionary including ``exit_code``:
    - ``0`` when READY (and CI/HEAD checks pass if requested)
    - ``2`` when missing, PENDING, or waiting on CI/HEAD
    - ``3`` when BLOCKED
    """
    try:
        import cns_storage  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage  # type: ignore[no-redef]

    clean_slug = validate_slug(slug)
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    pub_path = sentinel_path(repo_root, clean_slug)

    if scope_id is not None:
        clean_scope = cns_storage.validate_scope_id(str(scope_id).strip())
        if not eff_viewer.can_see(clean_scope):
            return _missing_sentinel_result(clean_slug, str(pub_path))
        if clean_scope == "public":
            if not pub_path.exists():
                return _missing_sentinel_result(clean_slug, str(pub_path))
            rec = _read_sentinel_file(pub_path)
            rec_scope = str(rec.get("scope_id") or "public").strip() or "public"
            if not eff_viewer.can_see(rec_scope):
                return _missing_sentinel_result(clean_slug, str(pub_path))
            return _evaluate_sentinel_record(
                repo_root,
                clean_slug,
                str(pub_path),
                rec,
                require_ci=require_ci,
                verify_head=verify_head,
                store=store,
            )
        # Explicit non-public scope via ArtifactStoreProvider / StoreRegistry.
        for provider in _sentinel_providers(repo_root, registry=registry, store=store, mount_id=mount_id):
            caps = provider.capabilities()
            prov_mount = str(
                getattr(provider, "mount_id", None)
                or (str(mount_id).strip() if mount_id else cns_storage.DEFAULT_MOUNT)
            )
            ref = cns_storage.ObjRef(
                backend=caps.backend_id,
                mount=prov_mount,
                logical_key=_scoped_sentinel_logical_key(clean_scope, clean_slug),
            )
            try:
                res = provider.read(ref, viewer=eff_viewer)
            except cns_storage.ArtifactNotFoundError:
                continue
            if not isinstance(res, cns_storage.Readable):
                continue
            try:
                rec = json.loads(res.as_text())
            except json.JSONDecodeError as exc:
                raise SentinelError(f"Corrupted scoped sentinel JSON at {ref.uri}: {exc}") from exc
            if not isinstance(rec, dict):
                raise SentinelError(f"Scoped sentinel payload must be a JSON object: {ref.uri}")
            rec_scope = str(rec.get("scope_id") or clean_scope).strip() or clean_scope
            if not eff_viewer.can_see(rec_scope):
                continue
            rec.setdefault("scope_id", rec_scope)
            return _evaluate_sentinel_record(
                repo_root,
                clean_slug,
                ref.uri,
                rec,
                require_ci=require_ci,
                verify_head=verify_head,
                scope_id=rec_scope,
                store=store,
            )
        return _missing_sentinel_result(clean_slug, f"scope:{clean_scope}/sentinels/{clean_slug}.json")

    # Unscoped lookup: check public sentinel first if cleared, then visible scoped sentinels.
    if eff_viewer.can_see("public") and pub_path.exists():
        rec = _read_sentinel_file(pub_path)
        rec_scope = str(rec.get("scope_id") or "public").strip() or "public"
        if eff_viewer.can_see(rec_scope):
            return _evaluate_sentinel_record(
                repo_root,
                clean_slug,
                str(pub_path),
                rec,
                require_ci=require_ci,
                verify_head=verify_head,
                store=store,
            )

    if any(s != "public" for s in eff_viewer.visible):
        root = cns_board.resolve_primary_repo_root(repo_root)
        should_scan = (
            (registry is not None)
            or (store is not None)
            or cns_board._has_configured_storage_mounts(root)
        )
        if not should_scan:
            scopes_dir = cns_board.board_dir(root) / "scopes"
            should_scan = scopes_dir.exists() and not scopes_dir.is_symlink()
        if should_scan:
            target_suffix = f"/sentinels/{clean_slug}.json"
            for provider in _sentinel_providers(root, registry=registry, store=store, mount_id=mount_id):
                try:
                    refs = provider.list_refs(".cns-board/scopes", viewer=eff_viewer, recursive=True)
                except Exception:
                    continue
                for ent in refs:
                    lkey = ent.ref.logical_key
                    if not lkey.endswith(target_suffix) or "/sentinels/trash/" in lkey:
                        continue
                    if not eff_viewer.can_see(ent.scope_id):
                        continue
                    try:
                        res = provider.read(ent.ref, viewer=eff_viewer)
                    except Exception:
                        continue
                    if not isinstance(res, cns_storage.Readable):
                        continue
                    try:
                        rec = json.loads(res.as_text())
                    except json.JSONDecodeError as exc:
                        raise SentinelError(f"Corrupted scoped sentinel JSON at {ent.ref.uri}: {exc}") from exc
                    if not isinstance(rec, dict):
                        raise SentinelError(f"Scoped sentinel payload must be a JSON object: {ent.ref.uri}")
                    rec_scope = str(rec.get("scope_id") or ent.scope_id).strip() or ent.scope_id
                    if not eff_viewer.can_see(rec_scope):
                        continue
                    rec.setdefault("scope_id", rec_scope)
                    return _evaluate_sentinel_record(
                        root,
                        clean_slug,
                        ent.ref.uri,
                        rec,
                        require_ci=require_ci,
                        verify_head=verify_head,
                        scope_id=rec_scope,
                        store=store,
                    )

    return _missing_sentinel_result(clean_slug, str(pub_path))


def list_sentinels(
    repo_root: Path | str,
    *,
    viewer: Any = None,
    registry: Any = None,
) -> list[dict[str, Any]]:
    try:
        import cns_storage  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        from . import cns_storage  # type: ignore[no-redef]
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    out: list[dict[str, Any]] = []
    if eff_viewer.can_see("public"):
        sdir = sentinels_dir(repo_root)
        if sdir.is_dir() and not sdir.is_symlink():
            for p in sorted(sdir.glob("*.json")):
                if p.is_symlink() or not p.is_file():
                    continue
                try:
                    rec = _read_sentinel_file(p)
                except SentinelError:
                    continue
                rec_scope = str(rec.get("scope_id") or "public").strip() or "public"
                if eff_viewer.can_see(rec_scope):
                    out.append(rec)

    if any(s != "public" for s in eff_viewer.visible):
        root = cns_board.resolve_primary_repo_root(repo_root)
        should_scan = (registry is not None) or cns_board._has_configured_storage_mounts(root)
        if not should_scan:
            scopes_dir = cns_board.board_dir(root) / "scopes"
            should_scan = scopes_dir.exists() and not scopes_dir.is_symlink()
        if should_scan:
            reg = _resolve_sentinel_registry(root, registry)
            for mid in reg.list_mounts():
                provider = reg.get_provider(mid)
                try:
                    refs = provider.list_refs(".cns-board/scopes", viewer=eff_viewer, recursive=True)
                except Exception:
                    continue
                for ent in refs:
                    lkey = ent.ref.logical_key
                    if "/sentinels/" not in lkey or "/sentinels/trash/" in lkey or not lkey.endswith(".json"):
                        continue
                    if not eff_viewer.can_see(ent.scope_id):
                        continue
                    try:
                        res = provider.read(ent.ref, viewer=eff_viewer)
                    except Exception:
                        continue
                    if not isinstance(res, cns_storage.Readable):
                        continue
                    try:
                        rec = json.loads(res.as_text())
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(rec, dict):
                        continue
                    rec_scope = str(rec.get("scope_id") or ent.scope_id).strip() or ent.scope_id
                    if not eff_viewer.can_see(rec_scope):
                        continue
                    rec.setdefault("scope_id", rec_scope)
                    out.append(rec)
    return out


def clear_sentinel(
    repo_root: Path | str,
    slug: str,
    *,
    scope_id: str | None = None,
    viewer: Any = None,
    registry: Any = None,
    store: Any = None,
    mount_id: str | None = None,
) -> dict[str, Any]:
    clean_slug = validate_slug(slug)
    if scope_id is not None:
        try:
            import cns_storage  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover
            from . import cns_storage  # type: ignore[no-redef]
        clean_scope = cns_storage.validate_scope_id(str(scope_id).strip())
        eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
        if not eff_viewer.can_see(clean_scope):
            raise cns_storage.ScopeViolationError(
                f"Viewer is not cleared to clear sentinel in scope {clean_scope!r}"
            )
        if clean_scope != "public":
            root = cns_board.resolve_primary_repo_root(repo_root)
            trash_key = (
                f".cns-board/scopes/{_scope_dir_hash(clean_scope)}/sentinels/trash/"
                f"{clean_slug}.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
            )
            for provider in _sentinel_providers(root, registry=registry, store=store, mount_id=mount_id):
                caps = provider.capabilities()
                prov_mount = str(
                    getattr(provider, "mount_id", None)
                    or (str(mount_id).strip() if mount_id else cns_storage.DEFAULT_MOUNT)
                )
                src_ref = cns_storage.ObjRef(
                    backend=caps.backend_id,
                    mount=prov_mount,
                    logical_key=_scoped_sentinel_logical_key(clean_scope, clean_slug),
                )
                try:
                    res = provider.read(src_ref, viewer=eff_viewer)
                except cns_storage.ArtifactNotFoundError:
                    continue
                if not isinstance(res, cns_storage.Readable):
                    raise cns_storage.ArtifactLockedError(
                        f"Scoped sentinel {src_ref.uri} is not readable for clear",
                        ref=src_ref,
                        scope_id=clean_scope,
                        reason="viewer_clearance_mismatch",
                    )
                dst_ref = cns_storage.ObjRef(
                    backend=caps.backend_id,
                    mount=prov_mount,
                    logical_key=trash_key,
                )
                provider.transition_bucket(
                    src_ref,
                    dst_ref,
                    None,
                    expected_src_version=res.version_token,
                    scope_id=clean_scope,
                )
                return {
                    "ok": True,
                    "slug": clean_slug,
                    "scope_id": clean_scope,
                    "cleared": True,
                    "path": src_ref.uri,
                    "trash_ref": dst_ref.uri,
                }
            return {
                "ok": True,
                "slug": clean_slug,
                "scope_id": clean_scope,
                "cleared": False,
                "path": f"scope:{clean_scope}/sentinels/{clean_slug}.json",
            }
    elif viewer is not None and not viewer.can_see("public"):
        try:
            import cns_storage  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover
            from . import cns_storage  # type: ignore[no-redef]
        raise cns_storage.ScopeViolationError("Viewer is not cleared to clear public sentinels")
    path = sentinel_path(repo_root, clean_slug)
    existed = path.is_file() and not path.is_symlink()
    if existed:
        path.unlink()
    return {
        "ok": True,
        "slug": clean_slug,
        "cleared": existed,
        "path": str(path),
    }


_TERMINAL_EPIC_STATUSES: frozenset[str] = frozenset({
    "complete",
    "completed",
    "archived",
    "superseded",
    "dropped",
    "retired",
    "investigation-record",
})


def _read_yaml_frontmatter_file(md_path: Path) -> dict[str, Any]:
    if not md_path.is_file() or md_path.is_symlink():
        return {}
    try:
        return _split_frontmatter_yaml(md_path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}


def _collect_completed_epic_ids(repo_root: Path, *, include_private: bool = True) -> set[str]:
    """Return upper-cased epic IDs/folder names whose EPIC.md status or location is terminal."""
    import os

    completed: set[str] = set()
    skip_dirs = {".git", "node_modules", ".venv", "venv", "__pycache__", "examples", "evidence"}
    roots_to_scan: list[Path] = [repo_root / "specs", repo_root / "epics"]
    if include_private:
        roots_to_scan.extend(repo_root / name for name in ("internal", ".cns-local", ".eos-local"))

    # Include configured specs_root and stream roots from cns_repo_config.yaml / local streams
    try:
        if cns_config is not None:
            rcfg = cns_config.load_repo_config(repo_root=repo_root)
            if isinstance(rcfg, dict):
                sr = str(rcfg.get("specs_root") or "").strip()
                if sr:
                    sr_path = (repo_root / sr).resolve()
                    try:
                        sr_path.relative_to(repo_root.resolve())
                        roots_to_scan.append(sr_path)
                    except ValueError:
                        pass
    except Exception:  # noqa: BLE001
        pass

    priv_mod = None
    try:
        import cns_privacy as _cns_privacy  # type: ignore[import-not-found]
        priv_mod = _cns_privacy
    except ImportError:
        try:
            from . import cns_privacy as _cns_privacy  # type: ignore[no-redef]
            priv_mod = _cns_privacy
        except ImportError:
            priv_mod = None

    if priv_mod is not None:
        try:
            for st_cfg in priv_mod._load_all_configured_streams(repo_root):
                is_priv_stream = bool(st_cfg.get("private", False))
                if is_priv_stream and not include_private:
                    continue
                for key in ("root", "path", "epic_dir"):
                    raw_p = str(st_cfg.get(key) or "").strip()
                    if raw_p:
                        cand = (repo_root / raw_p).resolve()
                        try:
                            cand.relative_to(repo_root.resolve())
                            roots_to_scan.append(cand)
                        except ValueError:
                            pass
        except Exception:  # noqa: BLE001
            pass

    try:
        for child in repo_root.iterdir():
            if child.name.startswith("EPIC_") and child.is_dir() and not child.is_symlink():
                roots_to_scan.append(child)
    except OSError:
        pass

    resolved_repo = repo_root.resolve()
    seen: set[Path] = set()
    for base in roots_to_scan:
        if not base.is_dir() or base.is_symlink():
            continue
        for dirpath, dirnames, _ in os.walk(base, followlinks=False):
            cur = Path(dirpath)
            if cur.is_symlink():
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if d not in skip_dirs and d not in ("_cns", "_eos")]
            if not ((cur / "_cns").is_dir() or (cur / "_eos").is_dir()):
                continue
            resolved = cur.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            meta_dir = cns_config.resolve_epic_meta_dir(cur) if cns_config is not None else (
                cur / "_cns" if (cur / "_cns").is_dir() else cur / "_eos"
            )
            meta = _read_yaml_frontmatter_file(meta_dir / "EPIC.md")
            if not include_private:
                is_priv_ep = (
                    str(meta.get("visibility") or "").strip().lower() == "private"
                    or bool(meta.get("private"))
                )
                if not is_priv_ep and priv_mod is not None:
                    try:
                        is_priv_ep = bool(priv_mod.is_epic_in_private_stream(repo_root, cur))
                    except Exception:  # noqa: BLE001
                        is_priv_ep = False
                if is_priv_ep:
                    continue
            st = str(meta.get("status") or "").strip().lower()
            try:
                rel_parts = {p.lower() for p in resolved.relative_to(resolved_repo).parts[:-1]}
            except ValueError:
                rel_parts = set()
            is_terminal_dir = bool(rel_parts & {"complete", "archive", "archives"})
            if st in _TERMINAL_EPIC_STATUSES or is_terminal_dir:
                eid = str(meta.get("id") or cur.name).strip()
                if eid:
                    completed.add(eid.upper())
                completed.add(cur.name.upper())
    return completed


def sweep_completed_auto_sentinels(
    repo_root: Path | str,
    *,
    dry_run: bool = False,
    viewer: Any = None,
    completed_epic_ids: set[str] | None = None,
    sentinel_filter: Any = None,
) -> dict[str, Any]:
    """Clear ``origin == 'auto'`` sentinels whose owning epic(s) are all complete/terminal.

    Explicitly preserves all manual ``origin == 'explicit'`` overnight-chaining sentinels
    untouched so user-created chaining gates are never cleared automatically.
    Respects ``viewer`` privacy/scope clearance (fail-closed for restricted viewers).
    """
    root = cns_board.resolve_primary_repo_root(repo_root)
    include_private = True if viewer is None else bool(viewer.can_see("local_private"))
    done_ids = {str(x).strip().upper() for x in (completed_epic_ids or set()) if str(x).strip()}
    done_ids |= _collect_completed_epic_ids(root, include_private=include_private)

    sentinels = list_sentinels(root, viewer=viewer)
    all_deferred_ids: set[str] = set()
    try:
        roots_scan: list[Path] = []
        specs_root = root / "specs"
        if specs_root.is_dir() and not specs_root.is_symlink():
            roots_scan.append(specs_root)
        if include_private:
            for priv_rel in ("internal/private", ".cns-local", ".eos-local"):
                priv_base = root / priv_rel
                if priv_base.is_dir() and not priv_base.is_symlink():
                    roots_scan.append(priv_base)
            try:
                import cns_privacy as _sp_def  # type: ignore[import-not-found]
            except ImportError:
                try:
                    from . import cns_privacy as _sp_def  # type: ignore[no-redef]
                except ImportError:
                    _sp_def = None  # type: ignore[assignment]
            if _sp_def is not None:
                try:
                    for st_cfg in _sp_def._load_all_configured_streams(root):
                        for key in ("root", "path", "epic_dir"):
                            raw_p = str(st_cfg.get(key) or "").strip()
                            if raw_p:
                                cand = (root / raw_p).resolve()
                                try:
                                    cand.relative_to(root.resolve())
                                    if cand.is_dir() and not cand.is_symlink():
                                        roots_scan.append(cand)
                                except ValueError:
                                    pass
                except Exception:  # noqa: BLE001
                    pass
        for child in root.iterdir():
            if child.name.startswith("EPIC_") and child.is_dir() and not child.is_symlink():
                roots_scan.append(child)
        seen_d: set[Path] = set()
        for base in roots_scan:
            for dirpath, dirnames, _ in os.walk(base, followlinks=False):
                cur = Path(dirpath)
                if cur.is_symlink():
                    dirnames[:] = []
                    continue
                dirnames[:] = [d for d in dirnames if d not in ("_cns", "_eos", ".git", ".venv", "node_modules")]
                if not ((cur / "_cns").is_dir() or (cur / "_eos").is_dir()):
                    continue
                res_cur = cur.resolve()
                if res_cur in seen_d:
                    continue
                seen_d.add(res_cur)
                if _is_epic_all_deferred(root, res_cur):
                    ep_id_d, *_ = _scan_epic_card_progress(root, res_cur)
                    all_deferred_ids.add(ep_id_d.upper())
                    all_deferred_ids.add(res_cur.name.upper())
    except OSError:
        pass
    reconcile_ids = done_ids | all_deferred_ids
    if callable(sentinel_filter):
        sentinels = list(sentinel_filter(sentinels))
    elif not include_private:
        # Defense-in-depth: drop sentinels referencing any private epic/stream ID even without caller filter
        priv_ids: set[str] = set()
        try:
            import cns_privacy as _sp  # type: ignore[import-not-found]
        except ImportError:
            try:
                from . import cns_privacy as _sp  # type: ignore[no-redef]
            except ImportError:
                _sp = None  # type: ignore[assignment]
        if _sp is not None:
            try:
                for ps in _sp.list_private_streams(root):
                    for k in ("id", "epic_id"):
                        v = str(ps.get(k) or "").strip().upper()
                        if v:
                            priv_ids.add(v)
                    ep_rel = str(ps.get("epic_dir") or "").strip()
                    if ep_rel:
                        priv_ids.add(Path(ep_rel).name.upper())
            except Exception:  # noqa: BLE001
                pass
        if priv_ids:
            filtered_s: list[dict[str, Any]] = []
            for rec in sentinels:
                r_slug = str(rec.get("slug") or "").strip().upper()
                r_eps = {str(e).strip().upper() for e in (rec.get("completed_epics") or []) if str(e).strip()}
                if r_slug in priv_ids or (r_eps & priv_ids):
                    continue
                filtered_s.append(rec)
            sentinels = filtered_s

    cleared: list[dict[str, Any]] = []
    skipped_errors: list[dict[str, Any]] = []
    kept = 0

    for rec in sentinels:
        origin = str(rec.get("origin") or ORIGIN_EXPLICIT).strip().lower()
        if origin != ORIGIN_AUTO:
            kept += 1
            continue
        slug = str(rec.get("slug") or "").strip()
        raw_eps = [str(raw_ep).strip().upper() for raw_ep in (rec.get("completed_epics") or []) if str(raw_ep).strip()]
        if raw_eps:
            if not all(ep_id in reconcile_ids for ep_id in raw_eps):
                kept += 1
                continue
            matched = sorted(set(raw_eps))
        else:
            if not slug or slug.upper() not in reconcile_ids:
                kept += 1
                continue
            matched = [slug.upper()]
        is_deferred_only = all(m in all_deferred_ids and m not in done_ids for m in matched)
        if is_deferred_only and str(rec.get("status") or "").strip().upper() != "PENDING":
            kept += 1
            continue
        rec_scope = rec.get("scope_id")
        if not dry_run:
            try:
                clear_sentinel(
                    root,
                    slug,
                    scope_id=str(rec_scope).strip() if rec_scope else None,
                    viewer=viewer,
                )
            except SentinelError as exc:
                skipped_errors.append({"slug": slug, "error": str(exc)})
                kept += 1
                continue
        cleared.append({
            "slug": slug,
            "origin": origin,
            "status": str(rec.get("status") or ""),
            "matched_epics": matched,
            "action": "would_clear" if dry_run else "cleared",
        })

    out: dict[str, Any] = {
        "ok": True,
        "dry_run": bool(dry_run),
        "cleared_count": len(cleared),
        "cleared": cleared,
        "kept_count": kept,
    }
    if skipped_errors:
        out["skipped_errors"] = skipped_errors
    return out


def format_sentinel_check(res: dict[str, Any]) -> str:
    st = res["status"]
    slug = res["slug"]
    lines = [f"sentinel {slug}: {st} — {res['reason']}"]
    rec = res.get("sentinel")
    if isinstance(rec, dict):
        if rec.get("head_sha"):
            lines.append(f"  head_sha:          {rec['head_sha']}")
        lines.append(f"  ci_verified_green: {bool(rec.get('ci_verified_green', False))}")
        if rec.get("completed_epics"):
            lines.append(f"  completed_epics:   {', '.join(rec['completed_epics'])}")
        if rec.get("gates_passed"):
            lines.append(f"  gates_passed:      {', '.join(rec['gates_passed'])}")
        if rec.get("high_water_marks"):
            lines.append(f"  high_water_marks:  {json.dumps(rec['high_water_marks'])}")
        if rec.get("next_series"):
            lines.append(f"  next_series:       {rec['next_series']}")
        if rec.get("error_summary"):
            lines.append(f"  error_summary:     {rec['error_summary']}")
        if rec.get("notes"):
            lines.append(f"  notes:             {rec['notes']}")
        if rec.get("updated_at_utc"):
            lines.append(f"  updated_at_utc:    {rec['updated_at_utc']}")
    return "\n".join(lines)


def _split_frontmatter_yaml(raw_text: str) -> dict[str, Any]:
    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}
    fm_body = "\n".join(lines[1:end_idx])
    if cns_config is not None:
        try:
            loaded = cns_config.yaml_safe_load(fm_body)
            return dict(loaded) if isinstance(loaded, dict) else {}
        except Exception:
            return {}
    out: dict[str, Any] = {}
    for ln in fm_body.splitlines():
        if ":" in ln and not ln.lstrip().startswith(("-", "#")):
            k, v = ln.split(":", 1)
            out[k.strip()] = v.strip().strip("'\"")
    return out


def _scan_epic_card_progress(repo_root: Path, epic_path: Path) -> tuple[str, int, int, int, int]:
    """Return ``(epic_id, done_count, total_count, in_progress_count, blocked_count)``."""
    if cns_config is not None:
        cns_dir = cns_config.resolve_epic_meta_dir(epic_path)
    else:
        cns_dir = epic_path / "_cns" if (epic_path / "_cns").is_dir() else epic_path / "_eos"
    epic_id = epic_path.name
    emeta = _read_yaml_frontmatter_file(cns_dir / "EPIC.md")
    cand_id = str(emeta.get("id") or "").strip()
    if cand_id:
        epic_id = cand_id

    ledger_stages = {"PAP", "CRM", "IDE", "WCH", "NOT", "D"}
    if cns_config is not None:
        ledger_stages = {str(s).upper() for s in getattr(cns_config, "CORE_LEDGER_STAGES", ledger_stages)}
        eff_fn = getattr(cns_config, "effective_ledger_stages", None)
        if callable(eff_fn):
            try:
                ledger_stages |= {str(s).upper() for s in eff_fn(repo_root)}
            except Exception:
                pass

    done_count = 0
    total_count = 0
    in_progress_count = 0
    blocked_count = 0

    work_dir = cns_dir / "work"
    if work_dir.is_dir() and not work_dir.is_symlink():
        for md_file in sorted(work_dir.glob("*.md")):
            meta = _read_yaml_frontmatter_file(md_file)
            if not meta:
                continue
            if meta.get("archived") is True or meta.get("trashed") is True:
                continue
            cid = str(meta.get("id") or md_file.stem).strip()
            stage = str(meta.get("stage") or (cid.split("-", 1)[0] if "-" in cid else "")).strip().upper()
            if stage in ledger_stages:
                continue
            status = str(meta.get("status") or "todo").strip().lower()
            if status in ("dropped", "moved"):
                continue
            total_count += 1
            if status == "done":
                done_count += 1
            elif status == "in_progress":
                in_progress_count += 1
            elif status == "blocked":
                blocked_count += 1

    return epic_id, done_count, total_count, in_progress_count, blocked_count


def _is_epic_all_deferred(repo_root: Path, epic_path: Path) -> bool:
    """True when an epic has >=1 non-dropped delivery card and ALL non-done cards are deferred/on_hold (or EPIC.md is deferred)."""
    if cns_config is not None:
        cns_dir = cns_config.resolve_epic_meta_dir(epic_path)
    else:
        cns_dir = epic_path / "_cns" if (epic_path / "_cns").is_dir() else epic_path / "_eos"
    emeta = _read_yaml_frontmatter_file(cns_dir / "EPIC.md")
    ep_st = str(emeta.get("status") or "").strip().lower()
    if ep_st == "deferred":
        return True
    work_dir = cns_dir / "work"
    if not work_dir.is_dir() or work_dir.is_symlink():
        return False
    ledger_stages = {"PAP", "CRM", "IDE", "WCH", "NOT", "D"}
    if cns_config is not None:
        ledger_stages = {str(s).upper() for s in getattr(cns_config, "CORE_LEDGER_STAGES", ledger_stages)}
    saw_active_or_deferred = False
    saw_open_non_deferred = False
    for md_file in sorted(work_dir.glob("*.md")):
        if md_file.is_symlink():
            continue
        meta = _read_yaml_frontmatter_file(md_file)
        if not meta or meta.get("archived") is True or meta.get("trashed") is True:
            continue
        cid = str(meta.get("id") or md_file.stem).strip()
        stage = str(meta.get("stage") or (cid.split("-", 1)[0] if "-" in cid else "")).strip().upper()
        if stage in ledger_stages:
            continue
        st = str(meta.get("status") or "todo").strip().lower()
        if st in ("dropped", "moved", "done"):
            continue
        if st in ("deferred", "on_hold", "paused", "icebox"):
            saw_active_or_deferred = True
        else:
            saw_open_non_deferred = True
            break
    return saw_active_or_deferred and not saw_open_non_deferred


def _is_epic_terminal_status(repo_root: Path, epic_path: Path) -> bool:
    if cns_config is not None:
        cns_dir = cns_config.resolve_epic_meta_dir(epic_path)
    else:
        cns_dir = epic_path / "_cns" if (epic_path / "_cns").is_dir() else epic_path / "_eos"
    emeta = _read_yaml_frontmatter_file(cns_dir / "EPIC.md")
    if str(emeta.get("status") or "").strip().lower() in _TERMINAL_EPIC_STATUSES:
        return True
    try:
        rel_parts = {p.lower() for p in epic_path.resolve().relative_to(repo_root.resolve()).parts[:-1]}
    except ValueError:
        rel_parts = set()
    return bool(rel_parts & {"complete", "archive", "archives"})


def _standing_stream_ids() -> frozenset[str]:
    ids = set(_STANDING_STREAM_ID_FALLBACK)
    if cns_config is not None:
        ids |= {str(x).strip().lower() for x in getattr(cns_config, "NON_CODE_STANDING_STREAM_IDS", ()) if str(x).strip()}
    return frozenset(ids)


def _is_standing_stream_epic(repo_root: Path, epic_path: Path, epic_id: str) -> bool:
    """True when ``epic_path`` belongs to a standing / ledger / triage stream.

    Standing streams (CRM, Ideas, Inbox, Roadmap, Watchlist, Advisory, ...) are
    perpetual ledgers that never reach ``done == total``; auto-sentinels for them
    would sit ``PENDING`` forever. Detection order: explicit EPIC.md ``stream_kind``
    / ``stream`` / ``category`` frontmatter, configured standing streams whose path
    contains the epic, then well-known standing stream IDs in the epic id or in any
    repo-relative path segment.
    """
    standing_ids = _standing_stream_ids()
    meta: dict[str, Any] = {}
    meta_dir = (
        cns_config.resolve_epic_meta_dir(epic_path)
        if cns_config is not None
        else (epic_path / "_cns" if (epic_path / "_cns").is_dir() else epic_path / "_eos")
    )
    epic_md = meta_dir / "EPIC.md"
    if epic_md.is_file() and not epic_md.is_symlink():
        try:
            meta = _split_frontmatter_yaml(epic_md.read_text(encoding="utf-8"))
        except OSError:
            meta = {}
    explicit_kind = str(meta.get("stream_kind") or "").strip().lower()
    if explicit_kind == "standing_stream":
        return True
    if explicit_kind == "delivery_epic":
        return False
    for key in ("stream", "stream_id", "category"):
        if str(meta.get(key) or "").strip().lower() in standing_ids:
            return True

    try:
        rel_parts = [seg.lower() for seg in epic_path.relative_to(repo_root).parts]
    except ValueError:
        rel_parts = [epic_path.name.lower()]
    rel_posix = "/".join(rel_parts)

    if cns_config is not None:
        try:
            cfg = cns_config.load_streams_config(repo_root=repo_root)
            infer = getattr(cns_config, "_infer_stream_kind", None)
            norm_paths = getattr(cns_config, "_normalized_stream_rel_paths", None)
            if callable(infer) and callable(norm_paths):
                for stream in cfg.get("streams") or []:
                    if not isinstance(stream, dict) or infer(stream) != "standing_stream":
                        continue
                    for sp in norm_paths(stream):
                        sp_low = sp.lower()
                        if rel_posix == sp_low or rel_posix.startswith(sp_low + "/"):
                            return True
        except Exception:  # noqa: BLE001 - malformed stream config must not break checkpoints
            pass

    if str(epic_id or "").strip().lower() in standing_ids:
        return True
    return any(seg in standing_ids for seg in rel_parts)


def _resolve_auto_origin(
    existing: dict[str, Any] | None,
    *,
    existing_status: str,
    existing_ci_green: bool,
    existing_next: str,
    existing_notes: str,
    existing_gates: list[str],
    existing_ci_runs: dict[str, Any],
) -> str:
    """Origin to stamp when the auto-sync rewrites a sentinel.

    Anything an operator touched (explicit origin, chained ``next_series``, BLOCKED /
    CI-verified / gate-bearing records, or custom notes) stays ``explicit``.
    """
    if not existing:
        return ORIGIN_AUTO
    existing_origin = str(existing.get("origin") or "").strip().lower()
    if existing_next.strip() or existing_origin == ORIGIN_EXPLICIT:
        return ORIGIN_EXPLICIT
    if existing_origin == ORIGIN_AUTO:
        return ORIGIN_AUTO
    if (
        existing_status == "BLOCKED"
        or existing_ci_green
        or existing_gates
        or existing_ci_runs
        or (existing_notes and not existing_notes.startswith("auto-sentinel ("))
    ):
        return ORIGIN_EXPLICIT
    return ORIGIN_AUTO


def sync_epic_auto_sentinel(
    repo_root: Path | str,
    epic_dir: Path | str,
    *,
    by_agent: str = "coordinator",
    trigger: str = "checkpoint",
    scope_id: str | None = None,
    viewer: Any = None,
    registry: Any = None,
    store: Any = None,
    mount_id: str | None = None,
) -> dict[str, Any]:
    """Maintain canonical gitignored ``.eos-board/sentinels/<epic_id_lower>.json``.

    - While cards remain open (``done < total``): maintains ``PENDING`` with live
      ``high_water_marks`` (``completed_cards``, ``total_cards``) and ``head_sha``,
      NEVER downgrading an explicit ``BLOCKED`` or ``READY + ci_verified_green=true``
      sentinel.
    - When ``done == total`` (and ``total > 0``, zero ``blocked``/``in_progress``):
      auto-promotes to ``READY`` with ``completed_epics: [EPIC_ID]`` and ``head_sha``,
      leaving ``ci_verified_green: false`` until explicitly confirmed via
      ``epic.py sentinel set <slug> --status READY --ci-green``.
    - Fail-safe if ``.eos-board/`` is read-only: logs a warning to stderr and never crashes.
    - Skips standing / ledger / triage streams (CRM, Ideas, Inbox, Roadmap, Watchlist,
      Advisory, ...) and ledger-only epics with no delivery cards: they never reach
      ``done == total`` so a bookmark would stay ``PENDING`` forever (returns
      ``{"ok": True, "skipped": True, "reason": ...}`` without touching disk).
    - Stamps ``origin: "auto"`` on passive bookmarks; operator-authored / chained
      sentinels keep ``origin: "explicit"``.
    """
    resolved_root = Path(repo_root).expanduser().resolve()
    resolved_epic = Path(epic_dir).expanduser().resolve()
    epic_id, done_count, total_count, in_prog_count, blocked_count = _scan_epic_card_progress(
        resolved_root, resolved_epic
    )

    if _is_standing_stream_epic(resolved_root, resolved_epic, epic_id):
        return {"ok": True, "skipped": True, "reason": "standing_stream", "epic_id": epic_id}

    raw_slug = epic_id.lower()
    if SENTINEL_SLUG_RE.match(raw_slug) and ".." not in raw_slug:
        clean_slug = raw_slug
    else:
        clean_slug = re.sub(r"[^a-z0-9._-]+", "-", raw_slug).strip("._-") or "epic"
        clean_slug = validate_slug(clean_slug[:64])

    derived_scope = "public"
    if cns_config is not None:
        try:
            if cns_config._is_private_epic_root(resolved_epic, repo_root=resolved_root):
                derived_scope = "local_private"
        except Exception:
            pass
    epic_md_cands: list[Path] = []
    if cns_config is not None:
        try:
            meta_dir = cns_config.resolve_epic_meta_dir(resolved_epic)
            epic_md_cands.append(meta_dir / "EPIC.md")
        except Exception:
            pass
    for fallback_meta in (resolved_epic / "_cns" / "EPIC.md", resolved_epic / "_eos" / "EPIC.md", resolved_epic / "EPIC.md"):
        if fallback_meta not in epic_md_cands:
            epic_md_cands.append(fallback_meta)
    for epic_md_path in epic_md_cands:
        if epic_md_path.is_file() and not epic_md_path.is_symlink():
            try:
                import cns_storage  # type: ignore[import-not-found]
            except ImportError:  # pragma: no cover
                from . import cns_storage  # type: ignore[no-redef]
            try:
                rel_epic_md = epic_md_path.resolve().relative_to(resolved_root).as_posix()
                fm_data: dict[str, Any] = {}
                spi_viewer = cns_storage.ViewerContext.local_cli()
                for prov in _sentinel_providers(resolved_root, registry=registry, store=store, mount_id=mount_id):
                    caps = prov.capabilities()
                    pm = str(getattr(prov, "mount_id", None) or cns_storage.DEFAULT_MOUNT)
                    eref = cns_storage.ObjRef(backend=caps.backend_id, mount=pm, logical_key=rel_epic_md)
                    try:
                        eres = prov.read(eref, viewer=spi_viewer)
                    except cns_storage.ArtifactNotFoundError:
                        continue
                    if isinstance(eres, cns_storage.Readable):
                        fm_data = _split_frontmatter_yaml(eres.as_text())
                        break
                    if isinstance(eres, cns_storage.Locked):
                        sc = str(eres.scope_id or "local_private").strip()
                        if sc != "public" and derived_scope == "public":
                            derived_scope = sc
                        break
                if fm_data:
                    fm_vis = str(fm_data.get("visibility") or "").strip().lower()
                    fm_scope = str(fm_data.get("scope_id") or "").strip()
                    if fm_data.get("is_private") is True or fm_data.get("private") is True or fm_vis in ("local_private", "private"):
                        derived_scope = "local_private"
                    elif fm_vis == "repo_private" and derived_scope == "public":
                        derived_scope = "repo_private"
                    if fm_scope and fm_scope != "public":
                        valid_fm_scope = cns_storage.validate_scope_id(fm_scope)
                        if derived_scope != "local_private":
                            derived_scope = valid_fm_scope
                break
            except Exception:
                pass

    eff_scope = derived_scope
    if scope_id is not None:
        try:
            import cns_storage  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover
            from . import cns_storage  # type: ignore[no-redef]
        req_scope = cns_storage.validate_scope_id(str(scope_id).strip())
        # Monotonic clamp: never let caller scope_id downgrade a private epic's scope.
        if derived_scope == "local_private" and req_scope in ("public", "repo_private"):
            eff_scope = "local_private"
        elif derived_scope == "repo_private" and req_scope == "public":
            eff_scope = "repo_private"
        else:
            eff_scope = req_scope

    # Fail closed before reading/writing if viewer is not cleared for the effective scope.
    if eff_scope != "public" and viewer is not None and not viewer.can_see(eff_scope):
        print(
            f"WARN: auto-sentinel skipped for {clean_slug}: viewer not cleared for scope {eff_scope!r}",
            file=sys.stderr,
        )
        return {
            "ok": False,
            "slug": clean_slug,
            "epic_id": epic_id,
            "scope_id": eff_scope,
            "warning": "viewer_not_cleared",
            "error": "viewer_not_cleared",
        }

    head_sha = _detect_git_head(resolved_root, store=store)
    existing: dict[str, Any] | None = None
    try:
        if eff_scope != "public":
            existing = _read_scoped_sentinel(
                resolved_root,
                clean_slug,
                eff_scope,
                viewer=viewer,
                registry=registry,
                store=store,
                mount_id=mount_id,
            )
        else:
            spath = sentinel_path(resolved_root, clean_slug)
            if spath.exists():
                existing = _read_sentinel_file(spath)
    except (OSError, SentinelError) as exc:
        print(f"WARN: auto-sentinel read skipped for {clean_slug}: {exc}", file=sys.stderr)
        return {
            "ok": False,
            "slug": clean_slug,
            "epic_id": epic_id,
            "warning": str(exc),
            "error": str(exc),
        }

    existing_status = str(existing.get("status") or "").strip().upper() if existing else ""
    existing_ci_green = bool(existing.get("ci_verified_green", False)) if existing else False
    existing_hwm = dict(existing.get("high_water_marks") or {}) if existing and isinstance(existing.get("high_water_marks"), dict) else {}
    existing_hwm["completed_cards"] = done_count
    existing_hwm["total_cards"] = total_count

    existing_epics = [str(x).strip() for x in (existing.get("completed_epics") or []) if str(x).strip()] if existing else []
    existing_gates = [str(x).strip() for x in (existing.get("gates_passed") or []) if str(x).strip()] if existing else []
    existing_ci_runs = dict(existing.get("ci_runs") or {}) if existing and isinstance(existing.get("ci_runs"), dict) else {}
    existing_next = str(existing.get("next_series") or "") if existing else ""
    existing_notes = str(existing.get("notes") or "") if existing else ""

    if existing is None and total_count == 0:
        return {"ok": True, "skipped": True, "reason": "no_delivery_cards", "slug": clean_slug, "epic_id": epic_id}

    is_terminal_ep = _is_epic_terminal_status(resolved_root, resolved_epic)
    is_deferred_ep = _is_epic_all_deferred(resolved_root, resolved_epic)
    if is_terminal_ep or is_deferred_ep:
        existing_origin_low = str((existing or {}).get("origin") or "").strip().lower()
        reason_tag = "epic_completed" if is_terminal_ep else "epic_all_deferred"
        if existing is not None and existing_origin_low == ORIGIN_AUTO:
            if is_terminal_ep or existing_status == "PENDING":
                try:
                    clear_sentinel(
                        resolved_root,
                        clean_slug,
                        scope_id=eff_scope if eff_scope != "public" else None,
                        viewer=viewer,
                    )
                    return {
                        "ok": True,
                        "skipped": True,
                        "cleared_stale": True,
                        "reason": reason_tag,
                        "slug": clean_slug,
                        "epic_id": epic_id,
                    }
                except SentinelError:
                    pass
        if existing is None or (existing_origin_low == ORIGIN_AUTO and existing_status == "PENDING"):
            return {
                "ok": True,
                "skipped": True,
                "reason": reason_tag,
                "slug": clean_slug,
                "epic_id": epic_id,
            }

    target_origin = _resolve_auto_origin(
        existing,
        existing_status=existing_status,
        existing_ci_green=existing_ci_green,
        existing_next=existing_next,
        existing_notes=existing_notes,
        existing_gates=existing_gates,
        existing_ci_runs=existing_ci_runs,
    )

    if existing_status == "BLOCKED":
        target_status = "BLOCKED"
        target_ci_green = existing_ci_green
        target_error = str(existing.get("error_summary") or "Upstream reported BLOCKED.")
        target_epics = existing_epics
        target_notes = existing_notes
    elif existing_status == "READY" and existing_ci_green:
        target_status = "READY"
        target_ci_green = True
        target_error = ""
        target_epics = existing_epics if epic_id in existing_epics else [*existing_epics, epic_id]
        target_notes = existing_notes
    else:
        all_done = total_count > 0 and done_count == total_count and in_prog_count == 0 and blocked_count == 0
        target_status = "READY" if all_done else "PENDING"
        target_ci_green = False
        target_error = ""
        if target_status == "READY":
            target_epics = existing_epics if epic_id in existing_epics else [*existing_epics, epic_id]
        else:
            target_epics = [e for e in existing_epics if e != epic_id]
        if existing_notes and not existing_notes.startswith("auto-sentinel ("):
            target_notes = existing_notes
        else:
            target_notes = f"auto-sentinel ({trigger}): {done_count}/{total_count} cards done"

    try:
        res = set_sentinel(
            resolved_root,
            clean_slug,
            status=target_status,
            head_sha=head_sha or (str(existing.get("head_sha") or "") if existing else ""),
            ci_verified_green=target_ci_green,
            completed_epics=target_epics,
            gates_passed=existing_gates,
            ci_runs=existing_ci_runs,
            high_water_marks=existing_hwm,
            next_series=existing_next,
            by_agent=by_agent,
            error_summary=target_error,
            notes=target_notes,
            broadcast=False,
            origin=target_origin,
            scope_id=eff_scope if eff_scope != "public" else None,
            registry=registry,
            store=store,
            mount_id=mount_id,
        )
        res["epic_id"] = epic_id
        res["trigger"] = trigger
        return res
    except (OSError, SentinelError) as exc:
        print(f"WARN: auto-sentinel write skipped for {clean_slug}: {exc}", file=sys.stderr)
        return {
            "ok": False,
            "slug": clean_slug,
            "epic_id": epic_id,
            "warning": str(exc),
            "error": str(exc),
        }


__all__ = [
    "ORIGIN_AUTO",
    "ORIGIN_EXPLICIT",
    "VALID_SENTINEL_ORIGINS",
    "SENTINELS_SUBDIR",
    "SENTINEL_SLUG_RE",
    "SentinelError",
    "VALID_SENTINEL_STATUSES",
    "check_sentinel",
    "clear_sentinel",
    "format_sentinel_check",
    "list_sentinels",
    "parse_kv_pairs",
    "sentinel_path",
    "sentinels_dir",
    "set_sentinel",
    "sweep_completed_auto_sentinels",
    "sync_epic_auto_sentinel",
    "validate_slug",
    "validate_status",
]
