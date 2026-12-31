"""Unified 5-Category Owner Attention Hub, PreInvocation parity & OWNER_INBOX auto-flush.

Consolidates all 5 live owner-needed attention sources into one viewer-scoped contract:
1. ``owner_inbox`` — unacked active ``OWNER_INBOX.md`` (and local inbox) entries on non-terminal epics.
2. ``direct_mentions`` — unread ``Direct to You`` / ``needs_human`` board messages.
3. ``decisions`` — open ``DEC-*`` decision records awaiting owner choice.
4. ``action_approvals`` — pending ActionPolicy approvals (strictly ``local_private`` owner clearance).
5. ``awaiting_owner`` — cards in ``wait-human`` / ``awaiting_owner`` status.

Zero network imports and zero file deletions by design.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import cns_config  # type: ignore[import-not-found]
    import cns_storage  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]
    from . import cns_storage  # type: ignore[no-redef]


def _load_board() -> Any:
    """Lazy-load ``cns_board`` so CLI parser construction stays fast and minimal."""
    try:
        import cns_board as _cb  # type: ignore[import-not-found]
        return _cb
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_board as _cb  # type: ignore[no-redef]
        return _cb


def _spi_read_text(root: Path, path: Path) -> str | None:
    """Read a repo-contained text file through ``cns_storage.ArtifactStoreProvider``."""
    try:
        rel_key = path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return None
    try:
        prov = cns_storage.StoreRegistry.for_repo(root).get_provider()
        mount_id = str(getattr(prov, "mount_id", None) or cns_storage.DEFAULT_MOUNT)
        ref = cns_storage.ObjRef(backend=prov.capabilities().backend_id, mount=mount_id, logical_key=rel_key)
        res = prov.read(ref, viewer=cns_storage.ViewerContext.local_cli())
        if isinstance(res, cns_storage.Readable):
            return res.as_text()
        return None
    except Exception:  # noqa: BLE001
        return None


def _spi_write_text(root: Path, path: Path, text: str, *, mode: int | None = None) -> bool:
    """Write a repo-contained text file through ``cns_storage.ArtifactStoreProvider``."""
    try:
        rel_key = path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return False
    scope_id = "local_private" if (".cns-local/" in rel_key or ".eos-local/" in rel_key) else "public"
    try:
        prov = cns_storage.StoreRegistry.for_repo(root).get_provider()
        mount_id = str(getattr(prov, "mount_id", None) or cns_storage.DEFAULT_MOUNT)
        ref = cns_storage.ObjRef(backend=prov.capabilities().backend_id, mount=mount_id, logical_key=rel_key)
        prov.write_blob(
            ref,
            text.encode("utf-8"),
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=scope_id,
            mode=mode,
        )
        return True
    except Exception:  # noqa: BLE001
        return False

ATTENTION_CATEGORIES: tuple[str, ...] = (
    "owner_inbox",
    "direct_mentions",
    "decisions",
    "action_approvals",
    "awaiting_owner",
)

_TERMINAL_EPIC_STATUSES = frozenset({"complete", "completed", "done", "shipped", "archived", "cancelled", "canceled"})
_INBOX_INACTIVE_STATUSES = frozenset({"acked", "acknowledged", "resolved", "done", "closed", "superseded", "archived", "dismissed"})
_AWAITING_CARD_STATUSES = frozenset({"wait-human", "wait_human", "awaiting_owner", "waiting_human", "needs_human"})
_DECISION_OPEN_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?(DEC-[A-Za-z0-9._-]+)(?:\*\*)?\s*[:\-—|]\s*(.+)$"
)
_DECISION_HEADING_RE = re.compile(
    r"^\s*#{2,4}\s+(?:\*\*)?((?:DEC|D)-[A-Za-z0-9._-]+)(?:\*\*)?\s*(?:[:\-—|]\s*(.*))?$"
)
_DECISION_CLOSED_MARKERS = ("resolved", "decided", "approved", "rejected", "superseded", "closed", "done", "rolled_back", "archived")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_epic_mod(epic_mod: Any | None = None) -> Any | None:
    if epic_mod is not None:
        return epic_mod
    try:
        import epic as _em  # type: ignore[import-not-found]
        return _em
    except ImportError:
        try:
            from . import epic as _em  # type: ignore[no-redef]
            return _em
        except ImportError:
            return None


def _load_action_policy() -> Any | None:
    try:
        import cns_action_policy as _ap  # type: ignore[import-not-found]
        return _ap
    except ImportError:
        try:
            from . import cns_action_policy as _ap  # type: ignore[no-redef]
            return _ap
        except ImportError:
            return None


def _attention_acks_path(root: Path) -> Path:
    return cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local") / "attention_acks.json"


def _load_local_acks(root: Path) -> set[str]:
    p = _attention_acks_path(root)
    if not p.is_file() or p.is_symlink():
        return set()
    raw_txt = _spi_read_text(root, p)
    if not raw_txt:
        return set()
    try:
        raw = json.loads(raw_txt)
        if isinstance(raw, dict) and isinstance(raw.get("acked_ids"), list):
            return {str(x).strip() for x in raw["acked_ids"] if str(x).strip()}
    except ValueError:
        pass
    return set()


def _save_local_ack(root: Path, item_id: str, *, actor: str = "owner", note: str = "") -> None:
    p = _attention_acks_path(root)
    data: dict[str, Any] = {"schema_version": 1, "acked_ids": [], "records": {}}
    if p.is_file() and not p.is_symlink():
        raw_txt = _spi_read_text(root, p)
        if raw_txt:
            try:
                loaded = json.loads(raw_txt)
                if isinstance(loaded, dict):
                    data = loaded
            except ValueError:
                pass
    acked = set(str(x).strip() for x in (data.get("acked_ids") or []) if str(x).strip())
    acked.add(item_id)
    data["acked_ids"] = sorted(acked)
    recs = dict(data.get("records") or {}) if isinstance(data.get("records"), dict) else {}
    recs[item_id] = {"actor": actor, "note": note[:280], "acked_at": _utc_now_iso()}
    data["records"] = recs
    _spi_write_text(root, p, json.dumps(data, indent=2) + "\n", mode=0o600)


def _split_frontmatter(text: str) -> dict[str, Any]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}
    body = "\n".join(lines[1:end])
    try:
        loaded = cns_config.yaml_safe_load(body)
        return dict(loaded) if isinstance(loaded, dict) else {}
    except Exception:  # noqa: BLE001
        out: dict[str, Any] = {}
        for ln in body.splitlines():
            if ":" in ln and not ln.lstrip().startswith(("-", "#")):
                k, v = ln.split(":", 1)
                out[k.strip()] = v.strip().strip("'\"")
        return out


def _is_private_epic(root: Path, epic_dir: Path, meta: dict[str, Any]) -> bool:
    vis = str(meta.get("visibility") or "").strip().lower()
    scope_id = str(meta.get("scope_id") or "").strip().lower()
    if (
        meta.get("is_private") is True
        or meta.get("private") is True
        or vis in ("local_private", "private", "repo_private", "restricted")
        or bool(scope_id and scope_id != "public")
    ):
        return True
    try:
        if cns_config._is_private_epic_root(epic_dir, repo_root=root):
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        import cns_privacy as _cns_priv  # noqa: PLC0415

        if callable(getattr(_cns_priv, "is_epic_in_private_stream", None)):
            if _cns_priv.is_epic_in_private_stream(root, epic_dir):
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _has_non_symlink_meta_dir(epic_dir: Path) -> bool:
    for name in ("_cns", "_eos"):
        d = epic_dir / name
        if d.is_dir() and not d.is_symlink():
            return True
    return False


def _resolve_contained_non_symlink_path(root: Path, rel_path: str) -> Path | None:
    rp_s = str(rel_path or "").strip()
    if not rp_s:
        return None
    p_rel = Path(rp_s)
    if p_rel.is_absolute() or ".." in p_rel.parts:
        return None
    root_res = root.resolve()
    cur = root_res
    for part in p_rel.parts:
        if not part or part in (".", ".."):
            return None
        cur = cur / part
        if not cur.exists() or cur.is_symlink():
            return None
    resolved = cur.resolve()
    try:
        resolved.relative_to(root_res)
    except ValueError:
        return None
    return resolved


def _iter_repo_epic_dirs(root: Path, *, include_private: bool = True, epic_mod: Any | None = None) -> list[tuple[str, Path, dict[str, Any]]]:
    """Return ``(epic_id, epic_dir, epic_meta)`` tuples safely without symlink traversal."""
    em = _load_epic_mod(epic_mod)
    out: list[tuple[str, Path, dict[str, Any]]] = []
    seen: set[Path] = set()

    def _add_epic_dir(ep_root: Path, fallback_name: str = "") -> None:
        if ep_root in seen or not ep_root.is_dir() or ep_root.is_symlink():
            return
        if not _has_non_symlink_meta_dir(ep_root):
            return
        seen.add(ep_root)
        meta_dir = cns_config.resolve_epic_meta_dir(ep_root)
        if meta_dir.is_symlink():
            return
        emd = meta_dir / "EPIC.md"
        emd_txt = _spi_read_text(root, emd) if emd.is_file() and not emd.is_symlink() else None
        meta = _split_frontmatter(emd_txt) if emd_txt else {}
        if not include_private and _is_private_epic(root, ep_root, meta):
            return
        eid = str(meta.get("id") or fallback_name or ep_root.name).strip()
        out.append((eid, ep_root, meta))

    if em is not None and callable(getattr(em, "_iter_repo_epics_for_board", None)):
        try:
            try:
                board_epics = em._iter_repo_epics_for_board(root, include_configured_streams=include_private)
            except TypeError:
                board_epics = em._iter_repo_epics_for_board(root)
            for ep in board_epics:
                ep_root = Path(ep.root).expanduser().resolve()
                _add_epic_dir(ep_root, fallback_name=str(getattr(ep, "name", "") or ""))
        except Exception:  # noqa: BLE001
            pass

    # Also include configured private/custom stream roots (and multi-epic stream containers) when include_private=True
    if include_private:
        try:
            sc = cns_config.load_streams_config(repo_root=root)
            for s_entry in (sc.get("streams") or []) if isinstance(sc, dict) else []:
                if not isinstance(s_entry, dict):
                    continue
                raw_paths = s_entry.get("paths") or ([s_entry.get("path")] if s_entry.get("path") else [])
                if isinstance(raw_paths, str):
                    raw_paths = [raw_paths]
                for rp in raw_paths:
                    resolved = _resolve_contained_non_symlink_path(root, str(rp or ""))
                    if resolved is None or not resolved.is_dir():
                        continue
                    if _has_non_symlink_meta_dir(resolved):
                        _add_epic_dir(resolved)
                    else:
                        for dirpath, dirnames, _ in os.walk(resolved, followlinks=False):
                            cur_d = Path(dirpath)
                            if cur_d.is_symlink():
                                dirnames[:] = []
                                continue
                            dirnames[:] = [
                                d for d in sorted(dirnames)
                                if d not in ("_cns", "_eos", ".git") and not (cur_d / d).is_symlink()
                            ]
                            if _has_non_symlink_meta_dir(cur_d):
                                _add_epic_dir(cur_d.resolve())
        except Exception:  # noqa: BLE001
            pass

    if out:
        return out

    specs_dir = root / "specs"
    if not specs_dir.is_dir() or specs_dir.is_symlink():
        return out
    for dirpath, dirnames, _ in os.walk(specs_dir, followlinks=False):
        cur = Path(dirpath)
        if cur.is_symlink():
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in sorted(dirnames) if d not in ("_cns", "_eos", ".git")]
        if (cur / "_cns").is_dir() or (cur / "_eos").is_dir():
            resolved = cur.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            meta_dir = cns_config.resolve_epic_meta_dir(resolved)
            emd = meta_dir / "EPIC.md"
            emd_txt = _spi_read_text(root, emd) if emd.is_file() and not emd.is_symlink() else None
            meta = _split_frontmatter(emd_txt) if emd_txt else {}
            if not include_private and _is_private_epic(root, resolved, meta):
                continue
            eid = str(meta.get("id") or resolved.name).strip()
            out.append((eid, resolved, meta))
    return out


def _is_epic_terminal(root: Path, epic_dir: Path, meta: dict[str, Any]) -> bool:
    st = str(meta.get("status") or "").strip().lower()
    if st in _TERMINAL_EPIC_STATUSES:
        return True
    try:
        rel_parts = {p.lower() for p in epic_dir.resolve().relative_to(root.resolve()).parts[:-1]}
    except ValueError:
        rel_parts = set()
    return bool(rel_parts & {"complete", "archive", "archives"})


def _parse_inbox_entries(path: Path, *, root: Path | None = None) -> list[dict[str, Any]]:
    if not path.is_file() or path.is_symlink():
        return []
    eff_root = root if root is not None else path.parent
    raw_txt = _spi_read_text(eff_root, path)
    if not raw_txt:
        return []
    entries: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    heading_re = re.compile(r"^##\s+\[?([A-Za-z0-9._-]+)\]?\s*(?:\(([^)]+)\))?")
    field_re = re.compile(r"^-\s*\*\*([^*:]+):?\*\*\s*(.*)$")
    for raw in raw_txt.splitlines():
        hm = heading_re.match(raw.strip())
        if hm:
            if cur is not None:
                entries.append(cur)
            cur = {
                "id": hm.group(1).strip(),
                "kind": (hm.group(2) or "note").strip().lower(),
                "status": "pending",
                "card": "",
                "author": "",
                "created": "",
                "message": "",
            }
            continue
        if cur is None:
            continue
        fm = field_re.match(raw.strip())
        if fm:
            k = fm.group(1).strip().lower().replace(" ", "_").replace("-", "_")
            cur[k] = fm.group(2).strip()
    if cur is not None:
        entries.append(cur)
    return entries


def _item_scope_from_meta(meta: dict[str, Any], *, default: str = "public") -> str:
    raw_scope = str(meta.get("scope_id") or "").strip().lower()
    if raw_scope:
        return raw_scope
    vis = str(meta.get("visibility") or "").strip().lower()
    if meta.get("is_private") is True or meta.get("private") is True or vis in ("local_private", "private", "restricted"):
        return "local_private"
    if vis:
        return vis
    return default


def _collect_owner_inbox(
    root: Path,
    epics: list[tuple[str, Path, dict[str, Any]]],
    local_acks: set[str],
    *,
    viewer: Any = None,
    exclude_private: bool = False,
    epic_mod: Any | None = None,
) -> list[dict[str, Any]]:
    em = _load_epic_mod(epic_mod)
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for eid, ep_dir, meta in epics:
        if _is_epic_terminal(root, ep_dir, meta):
            continue
        ep_scope = _item_scope_from_meta(meta, default="local_private" if _is_private_epic(root, ep_dir, meta) else "public")
        if exclude_private and ep_scope != "public":
            continue
        if viewer is not None and not viewer.can_see(ep_scope):
            continue
        entries: list[dict[str, Any]] = []
        if em is not None and callable(getattr(em, "load_owner_inbox", None)) and callable(getattr(em, "load_epic", None)):
            try:
                ep_obj = em.load_epic(ep_dir)
                entries = list(em.load_owner_inbox(ep_obj) or [])
            except Exception:  # noqa: BLE001
                entries = _parse_inbox_entries(cns_config.resolve_epic_meta_dir(ep_dir) / "OWNER_INBOX.md", root=root)
        else:
            entries = _parse_inbox_entries(cns_config.resolve_epic_meta_dir(ep_dir) / "OWNER_INBOX.md", root=root)
        for e in entries:
            iid = str(e.get("id") or "").strip()
            if not iid or iid in seen_ids or iid in local_acks:
                continue
            e_scope = _item_scope_from_meta(e, default=ep_scope)
            if exclude_private and e_scope != "public":
                continue
            if viewer is not None and not viewer.can_see(e_scope):
                continue
            st = str(e.get("status") or "pending").strip().lower()
            if st in _INBOX_INACTIVE_STATUSES:
                continue
            seen_ids.add(iid)
            out.append(
                {
                    "id": iid,
                    "category": "owner_inbox",
                    "epic": eid,
                    "card": str(e.get("card") or "").strip() or None,
                    "kind": str(e.get("kind") or "note").strip().lower(),
                    "status": st,
                    "title": str(e.get("message") or e.get("title") or iid).strip()[:200],
                    "author": str(e.get("author") or "").strip() or None,
                    "created_at": str(e.get("created") or "").strip() or None,
                    "nav_target": f"audit:inbox::{eid}",
                }
            )
    return out


def _collect_direct_mentions(
    root: Path,
    local_acks: set[str],
    *,
    viewer: Any = None,
    exclude_private: bool = False,
    terminal_epic_ids: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        snap = _load_board().collect_board_snapshot(root, message_limit=120)
    except Exception:  # noqa: BLE001
        return out
    human_items = list(snap.get("human_attention_items") or [])
    if (exclude_private or viewer is not None) and human_items:
        try:
            import streams as _streams  # type: ignore[import-not-found]
            human_items = list(_streams.filter_board_records_for_private(root, human_items, viewer=viewer))
        except Exception:  # noqa: BLE001
            human_items = [
                r for r in human_items
                if (
                    viewer.can_see(str(r.get("scope_id") or "public").strip().lower())
                    if viewer is not None
                    else str(r.get("scope_id") or "public").strip().lower() == "public"
                )
            ]
    seen: set[str] = set()
    for row in human_items:
        if not isinstance(row, dict):
            continue
        mid = str(row.get("id") or "").strip()
        if not mid or mid in seen or mid in local_acks:
            continue
        if row.get("is_own") is True or row.get("unread") is False:
            continue
        if row.get("acked") is True or str(row.get("status") or "").strip().lower() in ("acked", "resolved"):
            continue
        kind_l = str(row.get("kind") or "mention").strip().lower()
        author_l = str(row.get("from_agent") or row.get("from") or "").strip().lower()
        sender_type_l = str(row.get("sender_type") or "").strip().lower()
        if kind_l in ("ambient_conflict_resolved", "answer") and (
            author_l in ("owner", "human") or sender_type_l == "human_owner"
        ):
            continue
        if kind_l == "ambient_conflict_resolved":
            continue
        epic_ref = str(row.get("epic") or row.get("to_epic") or "").strip()
        if epic_ref and epic_ref in terminal_epic_ids:
            continue
        row_scope = str(row.get("scope_id") or "").strip().lower() or ("local_private" if row.get("private") else None)
        eff_scope = row_scope or "public"
        if exclude_private and eff_scope != "public":
            continue
        if viewer is not None and not viewer.can_see(eff_scope):
            continue
        seen.add(mid)
        out.append(
            {
                "id": mid,
                "category": "direct_mentions",
                "epic": epic_ref or None,
                "card": str(row.get("card") or "").strip() or None,
                "scope_id": row_scope,
                "kind": str(row.get("kind") or "mention").strip().lower(),
                "status": "unread",
                "title": str(row.get("message") or row.get("summary") or mid).strip()[:200],
                "author": str(row.get("from_agent") or row.get("from") or "").strip() or None,
                "created_at": str(row.get("ts") or row.get("created_at") or "").strip() or None,
                "nav_target": f"board:direct::{mid}",
            }
        )
    return out


UNLINKED_CHAT_DECISION_TTL_SECONDS: float = 48.0 * 3600.0


def _is_expired_unlinked_chat_followon(frow: dict[str, Any], *, now_epoch: float | None = None) -> bool:
    """Return True for ephemeral auto-harvested chat decisions (>48h old with no active card/epic link)."""
    if str(frow.get("source_epic") or frow.get("epic") or "").strip():
        return False
    if str(frow.get("source_card") or frow.get("card") or "").strip():
        return False
    # Durable manually filed items without harvest_key/source_session stay open until explicitly resolved.
    if not (str(frow.get("harvest_key") or "").strip() or str(frow.get("source_session") or "").strip()):
        return False
    raw_ts = str(frow.get("updated_at") or frow.get("created_at") or "").strip()
    if not raw_ts:
        return False
    try:
        ts_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        if ts_dt.tzinfo is None:
            ts_dt = ts_dt.replace(tzinfo=timezone.utc)
        now_s = float(now_epoch) if now_epoch is not None else datetime.now(timezone.utc).timestamp()
        return (now_s - ts_dt.timestamp()) > UNLINKED_CHAT_DECISION_TTL_SECONDS
    except ValueError:
        return False


def _collect_open_decisions(
    root: Path,
    epics: list[tuple[str, Path, dict[str, Any]]],
    local_acks: set[str],
    *,
    viewer: Any = None,
    exclude_private: bool = False,
    terminal_epic_ids: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    open_markers = ("pending", "open", "needs owner", "awaiting", "decision needed", "todo")
    for eid, ep_dir, meta in epics:
        if _is_epic_terminal(root, ep_dir, meta):
            continue
        ep_scope = _item_scope_from_meta(meta, default="local_private" if _is_private_epic(root, ep_dir, meta) else "public")
        if exclude_private and ep_scope != "public":
            continue
        if viewer is not None and not viewer.can_see(ep_scope):
            continue
        dec_path = cns_config.resolve_epic_meta_dir(ep_dir) / "DECISIONS.md"
        if not dec_path.is_file() or dec_path.is_symlink():
            continue
        text = _spi_read_text(root, dec_path)
        if not text:
            continue
        lines = text.splitlines()
        for idx, ln in enumerate(lines):
            did = ""
            body = ""
            m = _DECISION_OPEN_RE.match(ln)
            if m:
                did = m.group(1).strip()
                body = m.group(2).strip()
            else:
                hm = _DECISION_HEADING_RE.match(ln)
                if hm:
                    did = hm.group(1).strip()
                    title_part = (hm.group(2) or "").strip()
                    # Inspect immediate metadata lines under this heading until the next heading.
                    ctx_lines: list[str] = [title_part] if title_part else []
                    for sub in lines[idx + 1 :]:
                        if sub.lstrip().startswith("#"):
                            break
                        if sub.strip():
                            ctx_lines.append(sub.strip())
                        if len(ctx_lines) >= 6:
                            break
                    body = " | ".join(ctx_lines).strip()
            if not did:
                continue
            low = body.lower()
            if did in seen or did in local_acks:
                continue
            # Only treat explicitly open/pending decisions as owner-attention items.
            if not any(tok in low for tok in open_markers):
                continue
            if any(tok in low for tok in _DECISION_CLOSED_MARKERS):
                continue
            seen.add(did)
            out.append(
                {
                    "id": did,
                    "category": "decisions",
                    "epic": eid,
                    "card": None,
                    "scope_id": ep_scope,
                    "kind": "decision",
                    "status": "open",
                    "title": (body or did)[:200],
                    "author": None,
                    "created_at": None,
                    "nav_target": f"board:decisions::{did}",
                }
            )

    # Also include open/pending entries from .cns-local/decision_ledger.json (gated when exclude_private is active).
    if not exclude_private and (viewer is None or viewer.can_see("local_private")):
        dl_path = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local") / "decision_ledger.json"
        if dl_path.is_file() and not dl_path.is_symlink():
            dl_txt = _spi_read_text(root, dl_path)
            if dl_txt:
                try:
                    dl_doc = json.loads(dl_txt)
                except ValueError:
                    dl_doc = {}
                raw_decs = dl_doc.get("decisions") if isinstance(dl_doc, dict) else None
                if isinstance(raw_decs, dict):
                    for dec_key in sorted(raw_decs):
                        rec = raw_decs[dec_key]
                        if not isinstance(rec, dict):
                            continue
                        st = str(rec.get("status") or "").strip().lower()
                        if st not in ("pending", "open", "awaiting"):
                            continue
                        did = str(rec.get("id") or dec_key).strip()
                        if not did or did in seen or did in local_acks:
                            continue
                        seen.add(did)
                        out.append(
                            {
                                "id": did,
                                "category": "decisions",
                                "epic": str(rec.get("epic") or "").strip() or None,
                                "card": str(rec.get("card") or "").strip() or None,
                                "scope_id": "local_private",
                                "kind": "decision",
                                "status": st,
                                "title": str(rec.get("title") or rec.get("summary") or did).strip()[:200],
                                "author": str(rec.get("requested_by") or rec.get("author") or "").strip() or None,
                                "created_at": str(rec.get("created_at") or "").strip() or None,
                                "nav_target": f"board:decisions::{did}",
                            }
                        )
    # Also include open kind="decision" entries from durable follow-on ledger (strictly PRIV-06 / viewer scoped)
    try:
        import cns_followon as _cns_fo  # noqa: PLC0415

        if callable(getattr(_cns_fo, "list_followons", None)):
            fo_rows = _cns_fo.list_followons(
                root,
                status="open",
                kind="decision",
                exclude_private=exclude_private,
                viewer=viewer,
            )
            for frow in fo_rows or []:
                if not isinstance(frow, dict):
                    continue
                fid = str(frow.get("id") or "").strip()
                if not fid or fid in seen or fid in local_acks:
                    continue
                f_epic = str(frow.get("source_epic") or frow.get("epic") or "").strip()
                if f_epic and f_epic in terminal_epic_ids:
                    continue
                if _is_expired_unlinked_chat_followon(frow):
                    continue
                seen.add(fid)
                out.append(
                    {
                        "id": fid,
                        "category": "decisions",
                        "epic": f_epic or None,
                        "card": str(frow.get("source_card") or frow.get("card") or "").strip() or None,
                        "scope_id": str(frow.get("scope_id") or "").strip().lower() or None,
                        "kind": "decision",
                        "status": "open",
                        "title": str(frow.get("title") or frow.get("summary") or fid).strip()[:200],
                        "author": str(frow.get("created_by") or frow.get("author") or "").strip() or None,
                        "created_at": str(frow.get("created_at") or "").strip() or None,
                        "nav_target": f"board:decisions::{fid}",
                    }
                )
    except Exception:  # noqa: BLE001
        pass
    return out


def _collect_action_approvals(
    root: Path,
    local_acks: set[str],
    *,
    viewer: Any = None,
    exclude_private: bool = False,
) -> list[dict[str, Any]]:
    if exclude_private:
        return []
    if viewer is not None and not viewer.can_see("local_private"):
        return []
    ap = _load_action_policy()
    if ap is None or not callable(getattr(ap, "list_pending_approvals", None)):
        return []
    try:
        rows = ap.list_pending_approvals(root)
    except Exception:  # noqa: BLE001
        return []
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        aid = str(row.get("approval_id") or row.get("request_id") or row.get("id") or "").strip()
        if not aid or aid in local_acks:
            continue
        st = str(row.get("status") or "pending").strip().lower()
        if st not in ("pending", "open", "awaiting"):
            continue
        out.append(
            {
                "id": aid,
                "category": "action_approvals",
                "epic": str(row.get("epic") or "").strip() or None,
                "card": str(row.get("card") or "").strip() or None,
                "kind": str(row.get("action") or row.get("effect_class") or "approval").strip().lower(),
                "status": st,
                "title": str(row.get("summary") or row.get("reason") or row.get("action") or aid).strip()[:200],
                "author": str(row.get("requested_by") or row.get("agent") or "").strip() or None,
                "created_at": str(row.get("created_at") or "").strip() or None,
                "nav_target": f"audit:approvals::{aid}",
            }
        )
    return out


def _collect_awaiting_owner_cards(
    root: Path,
    epics: list[tuple[str, Path, dict[str, Any]]],
    local_acks: set[str],
    *,
    viewer: Any = None,
    exclude_private: bool = False,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for eid, ep_dir, meta in epics:
        if _is_epic_terminal(root, ep_dir, meta):
            continue
        ep_scope = _item_scope_from_meta(meta, default="local_private" if _is_private_epic(root, ep_dir, meta) else "public")
        work_dir = cns_config.resolve_epic_meta_dir(ep_dir) / "work"
        if not work_dir.is_dir() or work_dir.is_symlink():
            continue
        for md in sorted(work_dir.glob("*.md")):
            if md.is_symlink():
                continue
            md_txt = _spi_read_text(root, md)
            if not md_txt:
                continue
            fm = _split_frontmatter(md_txt)
            if not fm or fm.get("archived") is True or fm.get("trashed") is True:
                continue
            card_scope = _item_scope_from_meta(fm, default=ep_scope)
            if exclude_private and card_scope != "public":
                continue
            if viewer is not None and not viewer.can_see(card_scope):
                continue
            st = str(fm.get("status") or "").strip().lower()
            waiting_on = str(fm.get("waiting_on") or "").strip().lower()
            awaiting_val = str(fm.get("awaiting") or "").strip().lower()
            is_terminal_card = st in (
                "done",
                "dropped",
                "deferred",
                "archived",
                "moved",
                "complete",
                "completed",
                "closed",
                "cancelled",
                "canceled",
                "superseded",
            )
            if is_terminal_card:
                continue
            has_awaiting = bool(awaiting_val) and awaiting_val not in ("none", "false", "null", "n/a", "no", "0")
            if st not in _AWAITING_CARD_STATUSES and waiting_on not in ("human", "owner") and not has_awaiting:
                continue
            cid = str(fm.get("id") or md.stem).strip()
            key = f"{eid}:{cid}"
            if key in seen or cid in local_acks or key in local_acks:
                continue
            seen.add(key)
            out.append(
                {
                    "id": cid,
                    "category": "awaiting_owner",
                    "epic": eid,
                    "card": cid,
                    "kind": "wait_human",
                    "status": st or "awaiting_owner",
                    "title": str(fm.get("title") or cid).strip()[:200],
                    "author": str(fm.get("agent") or fm.get("owner") or "").strip() or None,
                    "created_at": str(fm.get("updated") or fm.get("created") or "").strip() or None,
                    "nav_target": f"kanban:waiting::{cid}",
                }
            )
    return out


def collect_owner_attention(
    repo_root: Path | str,
    *,
    viewer: Any = None,
    exclude_private: bool = False,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Collect unified 5-category Owner Attention summary honoring PRIV-06 / ViewerContext."""
    root = _load_board().resolve_primary_repo_root(repo_root)
    eff_excl = bool(exclude_private) or (viewer is not None and not viewer.can_see("local_private"))
    epics = _iter_repo_epic_dirs(root, include_private=not eff_excl, epic_mod=epic_mod)
    terminal_epic_ids = frozenset(
        eid for eid, ep_dir, meta in epics if _is_epic_terminal(root, ep_dir, meta)
    )
    local_acks = _load_local_acks(root)

    cats: dict[str, list[dict[str, Any]]] = {
        "owner_inbox": _collect_owner_inbox(
            root,
            epics,
            local_acks,
            viewer=viewer,
            exclude_private=eff_excl,
            epic_mod=epic_mod,
        ),
        "direct_mentions": _collect_direct_mentions(
            root,
            local_acks,
            viewer=viewer,
            exclude_private=eff_excl,
            terminal_epic_ids=terminal_epic_ids,
        ),
        "decisions": _collect_open_decisions(
            root,
            epics,
            local_acks,
            viewer=viewer,
            exclude_private=eff_excl,
            terminal_epic_ids=terminal_epic_ids,
        ),
        "action_approvals": _collect_action_approvals(root, local_acks, viewer=viewer, exclude_private=eff_excl),
        "awaiting_owner": _collect_awaiting_owner_cards(
            root,
            epics,
            local_acks,
            viewer=viewer,
            exclude_private=eff_excl,
        ),
    }
    counts = {k: len(cats[k]) for k in ATTENTION_CATEGORIES}
    total = sum(counts.values())
    items: list[dict[str, Any]] = []
    # Surface unread Direct to You mentions & Action Approvals first, then Inbox, Decisions, Awaiting Owner.
    order = ("direct_mentions", "action_approvals", "owner_inbox", "decisions", "awaiting_owner")
    primary_category = next((c for c in order if counts[c] > 0), "")
    for cat in order:
        items.extend(cats[cat])
    digest = hashlib.sha256(
        json.dumps({"counts": counts, "ids": [i["id"] for i in items]}, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    return {
        "ok": True,
        "repo_root": str(root),
        "total_count": total,
        "counts": counts,
        "primary_category": primary_category,
        "categories": cats,
        "items": items,
        "digest": digest,
        "updated_at": _utc_now_iso(),
    }


def resolve_owner_attention_item(
    repo_root: Path | str,
    item_id: str,
    *,
    category: str | None = None,
    action: str = "ack",
    note: str = "",
    actor: str = "owner",
    viewer: Any = None,
    exclude_private: bool = False,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Resolve or acknowledge one attention item across chat, CLI, and Dashboard."""
    clean_id = str(item_id or "").strip()
    if not clean_id:
        return {"ok": False, "error": "empty_item_id", "message": "item_id is required"}
    root = _load_board().resolve_primary_repo_root(repo_root)
    eff_excl = bool(exclude_private) or (viewer is not None and not viewer.can_see("local_private"))
    cat = str(category or "").strip().lower()
    snap = collect_owner_attention(root, viewer=viewer, exclude_private=eff_excl, epic_mod=epic_mod)
    hit = next(
        (i for i in snap["items"] if i["id"] == clean_id and (not cat or i["category"] == cat)),
        None,
    )
    if not cat:
        cat = hit["category"] if hit else ""
    if not cat:
        return {"ok": False, "error": "item_not_found", "item_id": clean_id}
    if cat == "action_approvals" and eff_excl:
        return {"ok": False, "error": "forbidden_private_item", "item_id": clean_id, "category": cat}
    if cat in ("direct_mentions", "decisions") and hit is None:
        return {"ok": False, "error": "item_not_found", "item_id": clean_id}

    if cat == "direct_mentions":
        act_l = str(action or "ack").strip().lower()
        clean_note = str(note or "").strip()
        if act_l in ("answer", "reply") and clean_note:
            reply_epic = str((hit or {}).get("epic") or "").strip() or None
            reply_scope = str((hit or {}).get("scope_id") or "").strip().lower() or None
            try:
                _load_board().post_message(
                    root,
                    from_agent=actor or "owner",
                    to="@all",
                    kind="answer",
                    reply_to=clean_id,
                    epic=reply_epic,
                    scope_id=reply_scope,
                    message=clean_note,
                    sender_type="human_owner",
                    tool="dashboard",
                )
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": "board_reply_failed", "item_id": clean_id, "category": cat, "message": str(exc)}
            try:
                _load_board().ack_human_attention(root, actor or "owner", up_to_id=clean_id)
            except Exception:  # noqa: BLE001
                pass
            try:
                _load_board().ack_messages(root, actor or "owner", up_to_id=clean_id)
            except Exception:  # noqa: BLE001
                pass
            _save_local_ack(root, clean_id, actor=actor, note=clean_note)
            return {"ok": True, "item_id": clean_id, "category": cat, "action": "answered", "source": "board_reply"}
        try:
            _load_board().ack_human_attention(root, actor or "owner", up_to_id=clean_id)
            try:
                _load_board().ack_messages(root, actor or "owner", up_to_id=clean_id)
            except Exception:  # noqa: BLE001
                pass
            return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked", "source": "board"}
        except Exception as exc:  # noqa: BLE001
            _save_local_ack(root, clean_id, actor=actor, note=note or str(exc))
            return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "warning": str(exc)}

    if cat == "owner_inbox":
        em = _load_epic_mod(epic_mod)
        if em is not None and callable(getattr(em, "ack_owner_inbox", None)):
            for _, ep_dir, _ in _iter_repo_epic_dirs(root, include_private=not eff_excl, epic_mod=em):
                try:
                    ep_obj = em.load_epic(ep_dir)
                    entries = em.load_owner_inbox(ep_obj) or []
                    if any(str(e.get("id") or "").strip() == clean_id for e in entries):
                        em.ack_owner_inbox(ep_obj, clean_id, note=note or "Acknowledged via Owner Attention Hub", by=actor)
                        return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked", "source": "owner_inbox"}
                except Exception:  # noqa: BLE001
                    continue
        _save_local_ack(root, clean_id, actor=actor, note=note)
        return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "source": "local_ack"}

    if cat == "action_approvals":
        ap = _load_action_policy()
        if ap is not None and action == "approve" and callable(getattr(ap, "approve_action", None)):
            try:
                res = ap.approve_action(root, clean_id, approver=actor, note=note)
                return {"ok": True, "item_id": clean_id, "category": cat, "action": "approve", "result": res}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": "approval_resolve_failed", "item_id": clean_id, "message": str(exc)}
        if ap is not None and action == "deny" and callable(getattr(ap, "deny_action", None)):
            try:
                res = ap.deny_action(root, clean_id, actor=actor, reason=note)
                return {"ok": True, "item_id": clean_id, "category": cat, "action": "deny", "result": res}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": "approval_resolve_failed", "item_id": clean_id, "message": str(exc)}
        if action in ("approve", "deny"):
            return {"ok": False, "error": "approval_policy_unavailable", "item_id": clean_id}
        _save_local_ack(root, clean_id, actor=actor, note=note or f"attention:{action}")
        return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "source": "local_ack"}

    # decisions / awaiting_owner: resolve real FO-* follow-ons in the ledger + record non-destructive local ack
    if cat == "decisions" and clean_id.upper().startswith("FO-"):
        try:
            import cns_followon as _cns_fo  # noqa: PLC0415

            act_l = str(action or "ack").strip().lower()
            fo_act = "drop" if act_l in ("drop", "dropped", "dismiss") else (
                "answer" if (act_l in ("answer", "reply", "resolve") and str(note or "").strip()) else "done"
            )
            fo_res_txt = str(note or "").strip() or (
                "Dismissed via Owner Attention Hub" if fo_act == "drop" else "Acknowledged via Owner Attention Hub"
            )
            _cns_fo.resolve_followon(
                root,
                clean_id,
                action=fo_act,
                resolution=fo_res_txt,
                actor=actor or "owner",
                via="dashboard",
                post_to_board=(fo_act == "answer"),
                viewer=viewer,
            )
            _save_local_ack(root, clean_id, actor=actor, note=fo_res_txt)
            return {"ok": True, "item_id": clean_id, "category": cat, "action": fo_act, "source": "followon_ledger"}
        except Exception as exc:  # noqa: BLE001
            _save_local_ack(root, clean_id, actor=actor, note=note or f"attention:{action}:{exc}")
            return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "source": "local_ack"}

    if cat == "decisions":
        act_l = str(action or "ack").strip().lower()
        clean_note = str(note or "").strip()
        if act_l in ("answer", "reply") and clean_note:
            reply_epic = str((hit or {}).get("epic") or "").strip() or None
            reply_scope = str((hit or {}).get("scope_id") or "").strip().lower() or None
            try:
                _load_board().post_message(
                    root,
                    from_agent=actor or "owner",
                    to="@all",
                    kind="answer",
                    epic=reply_epic,
                    scope_id=reply_scope,
                    message=f"[Owner Decision {clean_id}] {clean_note}",
                    sender_type="human_owner",
                    tool="dashboard",
                )
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": "board_reply_failed", "item_id": clean_id, "category": cat, "message": str(exc)}
            _save_local_ack(root, clean_id, actor=actor, note=clean_note)
            return {"ok": True, "item_id": clean_id, "category": cat, "action": "answered", "source": "board_and_local_ack"}

    _save_local_ack(root, clean_id, actor=actor, note=note or f"attention:{action}")
    return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "source": "local_ack"}


_FO_EPIC_ID_RE = re.compile(r"\b(EPIC_\d{3}_[A-Z0-9]{2,8})\b")
_FO_SEMVER_RE = re.compile(r"\bv(\d+)\.(\d+)\.(\d+)\b")


def _parse_semver_tuple(ver: str) -> tuple[int, int, int] | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", str(ver or ""))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def flush_shipped_followon_decisions(
    repo_root: Path | str,
    *,
    dry_run: bool = False,
    completed_epic_ids: set[str] | None = None,
    current_version: str | None = None,
    include_private: bool = True,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Auto-flush open ``FO-*`` decisions whose referenced epic or release version has already shipped."""
    root = _load_board().resolve_primary_repo_root(repo_root)
    done_ids = {str(x).strip().upper() for x in (completed_epic_ids or set()) if str(x).strip()}
    if not done_ids:
        for eid, ep_dir, meta in _iter_repo_epic_dirs(root, include_private=include_private, epic_mod=epic_mod):
            if _is_epic_terminal(root, ep_dir, meta):
                done_ids.add(eid.upper())
                done_ids.add(ep_dir.name.upper())
    cur_ver_str = str(current_version or "").strip()
    if not cur_ver_str:
        try:
            import cns_version as _cns_ver  # noqa: PLC0415

            cur_ver_str = str(getattr(_cns_ver, "CNS_VERSION", "") or "")
        except Exception:  # noqa: BLE001
            cur_ver_str = ""
    cur_ver_tuple = _parse_semver_tuple(cur_ver_str)

    flushed: list[dict[str, Any]] = []
    kept = 0
    try:
        import cns_followon as _cns_fo  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return {"ok": True, "dry_run": bool(dry_run), "flushed_count": 0, "kept_count": 0, "flushed": []}

    rows = _cns_fo.list_followons(root, status="open", kind="decision", exclude_private=not include_private) or []
    for row in rows:
        if not isinstance(row, dict):
            continue
        fid = str(row.get("id") or "").strip()
        if not fid:
            continue
        text = f"{row.get('title') or ''} {row.get('summary') or ''} {row.get('source_epic') or ''}"
        reason = ""
        src_ep = str(row.get("source_epic") or "").strip().upper()
        if src_ep and src_ep in done_ids:
            reason = f"source epic {src_ep} is complete"
        if not reason:
            for ep_match in _FO_EPIC_ID_RE.findall(text.upper()):
                if ep_match in done_ids:
                    reason = f"referenced epic {ep_match} is complete"
                    break
        if not reason and cur_ver_tuple is not None:
            for vm in _FO_SEMVER_RE.finditer(text):
                v_tup = (int(vm.group(1)), int(vm.group(2)), int(vm.group(3)))
                if v_tup <= cur_ver_tuple:
                    reason = f"referenced release v{v_tup[0]}.{v_tup[1]}.{v_tup[2]} already shipped (current v{cur_ver_str})"
                    break
        if not reason and _is_expired_unlinked_chat_followon(row):
            reason = "unlinked chat-harvested decision expired (>48h without card/epic link)"
        if not reason:
            kept += 1
            continue
        flushed.append(
            {
                "id": fid,
                "reason": reason,
                "action": "would_resolve_done" if dry_run else "resolved_done",
            }
        )
        if not dry_run:
            try:
                _cns_fo.resolve_followon(
                    root,
                    fid,
                    action="done",
                    resolution=f"Auto-flushed by cns gc --shipped: {reason}",
                    actor="cns-gc",
                    via="cli",
                    post_to_board=False,
                )
            except Exception:  # noqa: BLE001
                pass
    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "flushed_count": len(flushed),
        "kept_count": kept,
        "flushed": flushed,
    }


def flush_completed_owner_inbox(
    repo_root: Path | str,
    *,
    dry_run: bool = False,
    completed_epic_ids: set[str] | None = None,
    include_private: bool = True,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Archive acked/resolved and completed-epic ``OWNER_INBOX.md`` entries without deleting files.

    Active pending entries stay in ``OWNER_INBOX.md``; flushed entries are appended to
    sibling ``OWNER_INBOX_ARCHIVE.md`` inside the same metadata directory.
    """
    root = _load_board().resolve_primary_repo_root(repo_root)
    done_ids = {str(x).strip().upper() for x in (completed_epic_ids or set()) if str(x).strip()}
    epics = _iter_repo_epic_dirs(root, include_private=include_private, epic_mod=epic_mod)
    flushed: list[dict[str, Any]] = []
    kept_total = 0

    heading_re = re.compile(r"^##\s+\[?([A-Za-z0-9._-]+)\]?\s*(?:\(([^)]+)\))?")
    field_re = re.compile(r"^-\s*\*\*([^*:]+):?\*\*\s*(.*)$")

    for eid, ep_dir, meta in epics:
        meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
        inbox_path = meta_dir / "OWNER_INBOX.md"
        if not inbox_path.is_file() or inbox_path.is_symlink():
            continue
        raw_text = _spi_read_text(root, inbox_path)
        if raw_text is None:
            continue
        lines = raw_text.splitlines()
        preamble: list[str] = []
        blocks: list[tuple[str, str, list[str]]] = []
        cur_id = ""
        cur_status = "pending"
        cur_lines: list[str] = []
        for ln in lines:
            hm = heading_re.match(ln.strip())
            if hm:
                if cur_id:
                    blocks.append((cur_id, cur_status, cur_lines))
                cur_id = hm.group(1).strip()
                cur_status = "pending"
                cur_lines = [ln]
                continue
            if not cur_id:
                preamble.append(ln)
            else:
                cur_lines.append(ln)
                fm = field_re.match(ln.strip())
                if fm and fm.group(1).strip().lower() == "status":
                    cur_status = fm.group(2).strip().lower()
        if cur_id:
            blocks.append((cur_id, cur_status, cur_lines))

        if not blocks:
            continue
        ep_is_done = _is_epic_terminal(root, ep_dir, meta) or (eid.upper() in done_ids) or (ep_dir.name.upper() in done_ids)
        keep_blocks: list[list[str]] = []
        archive_blocks: list[list[str]] = []
        for bid, bst, blines in blocks:
            if ep_is_done or bst in _INBOX_INACTIVE_STATUSES:
                archive_blocks.append(blines)
                flushed.append(
                    {
                        "epic_id": eid,
                        "entry_id": bid,
                        "status": bst,
                        "reason": "epic_completed" if ep_is_done else f"status_{bst}",
                        "action": "would_archive" if dry_run else "archived",
                    }
                )
            else:
                keep_blocks.append(blines)
                kept_total += 1

        if archive_blocks and not dry_run:
            arch_path = meta_dir / "OWNER_INBOX_ARCHIVE.md"
            existing_arch = (
                (_spi_read_text(root, arch_path) or "# Owner Inbox Archive\n\n")
                if arch_path.is_file() and not arch_path.is_symlink()
                else "# Owner Inbox Archive\n\n"
            )
            addition = "\n\n".join("\n".join(b).rstrip() for b in archive_blocks) + "\n"
            _spi_write_text(root, arch_path, existing_arch.rstrip() + "\n\n" + addition)

            header_txt = "\n".join(preamble).rstrip() or "# Owner Inbox"
            new_inbox = header_txt + "\n"
            if keep_blocks:
                new_inbox += "\n" + "\n\n".join("\n".join(b).rstrip() for b in keep_blocks) + "\n"
            _spi_write_text(root, inbox_path, new_inbox)

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "flushed_count": len(flushed),
        "kept_count": kept_total,
        "flushed": flushed,
        "deleted_files": [],
    }


def format_pre_invocation_attention_lines(
    repo_root: Path | str,
    *,
    max_lines: int = 6,
    exclude_private: bool = False,
) -> list[str]:
    """Return compact chat-first PreInvocation lines when owner attention items exist (empty list when 0)."""
    snap = collect_owner_attention(repo_root, exclude_private=exclude_private)
    total = int(snap.get("total_count") or 0)
    if total <= 0:
        return []
    counts = snap.get("counts") or {}
    parts = [f"{k}={v}" for k, v in counts.items() if v]
    lines = [f"[SwarmCNS Attention] {total} pending item(s): {', '.join(parts)}"]
    cap = max(1, min(int(max_lines), 12)) - 1
    for item in (snap.get("items") or [])[:cap]:
        ep = f" ({item['epic']})" if item.get("epic") else ""
        lines.append(f"  - [{item['category']}] {item['id']}{ep}: {item['title'][:100]}")
    lines.append("  Run `cns attention --ack <id>` to acknowledge from chat (syncs to Dashboard).")
    return lines


def format_attention_text(summary: dict[str, Any]) -> str:
    total = int(summary.get("total_count") or 0)
    if total == 0:
        return "SwarmCNS Owner Attention: 0 pending items."
    counts = summary.get("counts") or {}
    lines = [
        f"SwarmCNS Owner Attention — {total} pending item(s) "
        + "(" + ", ".join(f"{k}={counts.get(k, 0)}" for k in ATTENTION_CATEGORIES) + ")"
    ]
    for item in summary.get("items") or []:
        ep = f" [{item['epic']}]" if item.get("epic") else ""
        lines.append(f"  [{item['category']}] {item['id']}{ep}: {item['title']}")
    return "\n".join(lines)


def register_attention_subparser(subparsers: Any) -> Any:
    p = subparsers.add_parser(
        "attention",
        help="show or acknowledge unified 5-category Owner Attention items",
    )
    p.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p.add_argument("--ack", dest="ack_id", default=None, help="acknowledge an attention item ID")
    p.add_argument("--resolve", dest="resolve_id", default=None, help="resolve an attention item ID")
    p.add_argument("--category", default=None, choices=ATTENTION_CATEGORIES, help="optional category hint for --ack/--resolve")
    p.add_argument("--note", default="", help="optional acknowledgment/resolution note")
    p.add_argument("--exclude-private", dest="exclude_private", action="store_true", help="exclude local_private items")
    p.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    return p


def cmd_attention(args: Any, *, epic_mod: Any | None = None) -> int:
    raw_repo = getattr(args, "repo", None)
    em = _load_epic_mod(epic_mod)
    if raw_repo is not None:
        repo_root = Path(raw_repo).expanduser().resolve()
    elif em is not None and hasattr(em, "_resolve_cli_repo_root"):
        repo_root = em._resolve_cli_repo_root(None)
    else:
        repo_root = Path.cwd().resolve()

    target_id = getattr(args, "resolve_id", None) or getattr(args, "ack_id", None)
    if target_id:
        res = resolve_owner_attention_item(
            repo_root,
            str(target_id),
            category=getattr(args, "category", None),
            action="resolve" if getattr(args, "resolve_id", None) else "ack",
            note=str(getattr(args, "note", "") or ""),
            epic_mod=em,
        )
        if bool(getattr(args, "as_json", False)):
            print(json.dumps(res, indent=2))
        else:
            print(f"{'OK' if res.get('ok') else 'ERR'}: {res}")
        return 0 if res.get("ok") else 1

    summary = collect_owner_attention(
        repo_root,
        exclude_private=bool(getattr(args, "exclude_private", False)),
        epic_mod=em,
    )
    if bool(getattr(args, "as_json", False)):
        print(json.dumps(summary, indent=2))
    else:
        print(format_attention_text(summary))
    return 0


__all__ = [
    "ATTENTION_CATEGORIES",
    "cmd_attention",
    "collect_owner_attention",
    "flush_completed_owner_inbox",
    "flush_shipped_followon_decisions",
    "format_attention_text",
    "format_pre_invocation_attention_lines",
    "register_attention_subparser",
    "resolve_owner_attention_item",
]
