"""Deterministic $0 per-squad / per-epic / per-tier board digest generator.

Pure Python standard-library module (zero LLM calls, zero ``sqlite3`` imports,
zero third-party dependencies).

Guarantees:
1. Strict ``PRIV-06`` scope partitioning: digests partition by ``scope_id``.
   ``local_private`` or incomparable ``tenant:*`` / ``mount:*`` content is NEVER
   folded into a ``public`` digest; cross-scope critical/escalation items emit
   opaque ``RedactedEscalation`` pointers with zero plaintext leak.
2. Bounded token budgets aligned to the ``k=4..8`` coordination tree tiers:
   ``worker`` (4k), ``squad`` (8k), ``area`` (12k), ``domain`` (16k),
   ``program`` (24k).
3. Atomic per-scope/per-viewer cache under
   ``.cns-board/digests/<scope_hash>/<channel>.json`` (``0o600`` mode).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cns_board
import cns_config
import cns_hyperscale_gates
import cns_storage

DIGESTS_DIR_NAME = "digests"
TIER_TOKEN_BUDGETS: dict[str, int] = {
    "worker": 4000,
    "squad": 8000,
    "area": 12000,
    "domain": 16000,
    "program": 24000,
}
DEFAULT_DIGEST_TIER = "squad"
VALID_DIGEST_FORMATS = ("md", "json")
_SAFE_CACHE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SIMPLE_YAML_KV_RE = re.compile(r"^([a-z_]+)\s*:\s*(.*)$")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def estimate_tokens(text: str) -> int:
    """Fast deterministic token approximation (~4 UTF-8 chars/token)."""
    clean = str(text or "")
    if not clean:
        return 0
    return max(1, (len(clean) + 3) // 4)


def _safe_cache_stem(raw: str) -> str:
    cleaned = _SAFE_CACHE_NAME_RE.sub("_", str(raw or "global").strip()).strip("._-")
    return cleaned[:96] if cleaned else "global"


def _scope_cache_hash(target_scope: str, viewer_clearance_hash: str) -> str:
    payload = f"{target_scope}|{viewer_clearance_hash}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _digest_cache_path(bdir: Path, scope_hash: str, channel: str) -> Path:
    return bdir / DIGESTS_DIR_NAME / scope_hash / f"{_safe_cache_stem(channel)}.json"


def _normalize_since(since: int | str | None) -> tuple[int | None, str | None]:
    if since is None:
        return None, None
    if isinstance(since, int) and not isinstance(since, bool):
        return since, None
    raw = str(since).strip()
    if not raw:
        return None, None
    if raw.isdigit():
        return int(raw), None
    return None, raw


def _message_effective_scope(msg: dict[str, Any]) -> str:
    raw = msg.get("scope_id")
    if isinstance(raw, str) and raw.strip():
        return cns_storage.normalize_scope_id(raw.strip())
    if bool(msg.get("private")) or str(msg.get("visibility") or "").strip().lower() == "private":
        return cns_storage.SCOPE_LOCAL_PRIVATE
    return cns_storage.SCOPE_PUBLIC


_SCOPE_LATTICE = cns_storage.ScopeLattice()


def _gate_scopes_pair(source_scope: str, target_scope: str) -> tuple[str, str]:
    """Map arbitrary ``ScopeId`` values onto the 6-value Lean #99 ``DIGEST_SCOPES`` lattice."""
    def _core(sc: str) -> str | None:
        if sc == cns_storage.SCOPE_PUBLIC:
            return "public_scope"
        if sc == cns_storage.SCOPE_REPO_PRIVATE:
            return "repo_private"
        if sc == cns_storage.SCOPE_LOCAL_PRIVATE:
            return "local_private"
        return None

    s_core = _core(source_scope)
    t_core = _core(target_scope)
    if s_core and t_core:
        return s_core, t_core
    if s_core and not t_core:
        return s_core, ("tenant_a" if target_scope.startswith("tenant:") else "isolated_mount")
    if not s_core and t_core:
        return ("tenant_a" if source_scope.startswith("tenant:") else "isolated_mount"), t_core
    if source_scope == target_scope:
        return "tenant_a", "tenant_a"
    if source_scope.startswith("tenant:") and target_scope.startswith("tenant:"):
        return "tenant_a", "tenant_b"
    return "isolated_mount", "tenant_b"


def _evaluate_digest_scope_decision(
    item_scope: str,
    target_scope: str,
    viewer: cns_storage.ViewerContext,
    *,
    bridge_grant: bool = True,
    is_static_export: bool = False,
) -> str:
    """Evaluate Lean #99 ``evaluate_sharded_digest_scope_gate`` for a digest item."""
    src_gate, tgt_gate = _gate_scopes_pair(item_scope, target_scope)
    return cns_hyperscale_gates.evaluate_sharded_digest_scope_gate(
        source_scope=src_gate,
        target_digest_scope=tgt_gate,
        viewer_cleared=bool(viewer.can_see(item_scope)),
        bridge_grant=bool(bridge_grant),
        public_export=bool(is_static_export),
    )


def _is_scope_allowed_in_digest(item_scope: str, target_scope: str, viewer: cns_storage.ViewerContext) -> bool:
    """Fail-closed PRIV-06 check: item must be visible to viewer AND not above/incomparable to target_scope."""
    if not viewer.can_see(item_scope):
        return False
    if item_scope == target_scope:
        return True
    return _SCOPE_LATTICE.leq(item_scope, target_scope)


def _build_redacted_pointer(item: dict[str, Any], item_scope: str) -> dict[str, str]:
    """Build an opaque metadata-only RedactedEscalation pointer (zero plaintext leak)."""
    action_cls = str(item.get("action") or item.get("kind") or "escalation").strip().lower() or "escalation"
    raw_id = str(item.get("id") or item.get("escalation_id") or "")
    opaque = hashlib.sha256(f"{item_scope}|{raw_id}|{action_cls}".encode("utf-8")).hexdigest()[:16]
    esc_id = f"ESC-{opaque[:12]}"
    return {
        "escalation_id": esc_id,
        "scope_id": item_scope,
        "opaque_ref": opaque,
        "action_class": action_cls,
    }


def _parse_front_matter_scope_map(text: str) -> dict[str, str]:
    meta: dict[str, str] = {}
    if not text.startswith("---"):
        return meta
    parts = text.split("---", 2)
    if len(parts) < 3:
        return meta
    for line in parts[1].splitlines():
        m = _SIMPLE_YAML_KV_RE.match(line.strip())
        if m:
            meta[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return meta


def _resolve_fm_scope(meta: dict[str, str], *, default_scope: str) -> str:
    raw_scope = meta.get("scope_id", "").strip()
    if raw_scope and raw_scope.lower() not in ("null", "none", "~"):
        return cns_storage.normalize_scope_id(raw_scope)
    if meta.get("local_private", "").lower() in ("true", "yes", "1") or meta.get("private", "").lower() in ("true", "yes", "1") or meta.get("is_private", "").lower() in ("true", "yes", "1"):
        return cns_storage.SCOPE_LOCAL_PRIVATE
    vis = meta.get("visibility", "").strip().lower()
    if vis in ("true", "private", "local_private", "internal"):
        return cns_storage.SCOPE_LOCAL_PRIVATE
    if vis in ("repo_private", "tracked"):
        return cns_storage.SCOPE_REPO_PRIVATE
    if vis == "public":
        return cns_storage.SCOPE_PUBLIC
    if vis and cns_storage.is_valid_scope_id(vis):
        return vis
    if vis:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    return default_scope


def _scan_card_throughput(
    root: Path,
    *,
    epic: str | None = None,
    target_scope: str = "public",
    viewer: cns_storage.ViewerContext | None = None,
    is_static_export: bool = False,
) -> dict[str, int]:
    """Best-effort lock-free card throughput summary strictly scoped via ScopeLattice + Lean #99."""
    counts = {"done": 0, "in_progress": 0, "blocked": 0, "stale": 0, "todo": 0}
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    specs_dir = root / "specs"
    candidate_epics: list[Path] = []
    if specs_dir.is_dir():
        for entry in sorted(specs_dir.iterdir()):
            if not entry.is_dir() or entry.is_symlink():
                continue
            if epic and entry.name.casefold() != Path(str(epic)).name.casefold():
                continue
            if (entry / "_cns" / "work").is_dir() or (entry / "_eos" / "work").is_dir():
                candidate_epics.append(entry)
    for ep_dir in candidate_epics:
        meta_dir = ep_dir / "_cns" if (ep_dir / "_cns" / "work").is_dir() else ep_dir / "_eos"
        work_dir = meta_dir / "work"
        ep_is_priv = bool(cns_config._is_private_epic_root(ep_dir, repo_root=root))
        ep_md = meta_dir / "EPIC.md"
        ep_meta: dict[str, str] = {}
        if ep_md.is_file() and not ep_md.is_symlink():
            ep_head = cns_board._spi_read_text(root, ep_md, max_bytes=1024) or ""
            ep_meta = _parse_front_matter_scope_map(ep_head[:1024])
        ep_floor = (
            cns_storage.SCOPE_LOCAL_PRIVATE
            if ep_is_priv
            else _resolve_fm_scope(ep_meta, default_scope=cns_storage.SCOPE_PUBLIC)
        )
        for md_file in sorted(work_dir.glob("*.md")):
            if md_file.is_symlink():
                continue
            head_text = cns_board._spi_read_text(root, md_file, max_bytes=1024)
            if not head_text:
                continue
            meta = _parse_front_matter_scope_map(head_text[:1024])
            if not meta:
                continue
            card_scope = _resolve_fm_scope(meta, default_scope=ep_floor)
            if ep_is_priv and card_scope in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE):
                card_scope = cns_storage.SCOPE_LOCAL_PRIVATE
            elif ep_floor not in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE) and card_scope in (
                cns_storage.SCOPE_PUBLIC,
                cns_storage.SCOPE_REPO_PRIVATE,
            ):
                card_scope = ep_floor
            elif not _SCOPE_LATTICE.leq(ep_floor, card_scope) and card_scope in (
                cns_storage.SCOPE_PUBLIC,
                cns_storage.SCOPE_REPO_PRIVATE,
            ):
                card_scope = ep_floor

            decision = _evaluate_digest_scope_decision(
                card_scope,
                target_scope,
                eff_viewer,
                bridge_grant=False,
                is_static_export=is_static_export,
            )
            if decision != "include_plaintext":
                continue
            st = meta.get("status", "todo").lower()
            if st == "done":
                counts["done"] += 1
            elif st in ("in_progress", "claimed", "active"):
                counts["in_progress"] += 1
            elif st in ("blocked", "wait_human"):
                counts["blocked"] += 1
            elif st == "stale":
                counts["stale"] += 1
            else:
                counts["todo"] += 1
    return counts


def _load_ambient_conflicts_for_digest(
    root: Path,
    *,
    target_scope: str,
    viewer: cns_storage.ViewerContext,
    bridge_grant: bool = True,
    is_static_export: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Read open ambient conflicts (spokesperson + conflict ID only) with strict PRIV-06 filtering."""
    bdir = cns_board.board_dir(root)
    amb_path = bdir / "ambient.json"
    if not amb_path.is_file() or amb_path.is_symlink():
        return [], []
    amb_text = cns_board._spi_read_text(root, amb_path)
    if not amb_text:
        return [], []
    try:
        doc = json.loads(amb_text)
    except json.JSONDecodeError:
        return [], []
    conflicts = doc.get("conflicts") if isinstance(doc, dict) else None
    if not isinstance(conflicts, dict):
        return [], []
    visible: list[dict[str, Any]] = []
    redacted: list[dict[str, str]] = []
    for cid in sorted(conflicts):
        rec = conflicts[cid]
        if not isinstance(rec, dict):
            continue
        if str(rec.get("status") or "").strip().lower() == "resolved":
            continue
        c_scope = _message_effective_scope(rec)
        decision = _evaluate_digest_scope_decision(
            c_scope,
            target_scope,
            viewer,
            bridge_grant=bridge_grant,
            is_static_export=is_static_export,
        )
        if decision == "include_plaintext":
            visible.append(
                {
                    "conflict_id": str(rec.get("conflict_id") or cid),
                    "spokesperson": str(rec.get("spokesperson") or rec.get("spokesperson_agent") or ""),
                    "status": str(rec.get("status") or "open"),
                }
            )
        elif decision == "emit_redacted_pointer":
            redacted.append(_build_redacted_pointer({"id": cid, "kind": "ambient_conflict"}, c_scope))
    return visible, redacted


def _collect_messages_for_digest(
    root: Path,
    *,
    channel: str | None,
    epic: str | None,
    squad: str | None,
    since_seq: int | None,
    since_ts: str | None,
) -> tuple[str, list[dict[str, Any]], str]:
    """Return ``(effective_channel, messages, source_mode)`` from sharded channel or flat board."""
    eff_channel = channel or (
        f"squad/{squad}" if squad else (f"epic/{Path(str(epic)).name}" if epic else "global")
    )
    if cns_board.is_sharded_board(root):
        try:
            norm_ch = cns_board.normalize_channel_name(eff_channel)
        except ValueError:
            norm_ch = "global"
        # Pass an unrestricted internal reader ONLY to detect cross-scope criticals
        # so we can emit opaque RedactedEscalation pointers before dropping plaintext.
        full_res = cns_board.read_channel_messages(
            root,
            norm_ch,
            since_seq=int(since_seq or 0),
            viewer=cns_storage.ViewerContext.local_cli(),
            limit=2000,
            _include_redacted_raw=True,
        )
        msgs = list(full_res.get("messages") or [])
        if since_ts:
            msgs = [m for m in msgs if str(m.get("ts") or "") > since_ts]
        return norm_ch, msgs, "sharded"

    bdir = cns_board.board_dir(root)
    msgs_path = cns_board._messages_path(bdir)
    msgs = cns_board._read_messages_readonly(msgs_path) if msgs_path.is_file() else []
    if epic:
        ep_name = Path(str(epic)).name.casefold()
        msgs = [
            m
            for m in msgs
            if Path(str(m.get("epic") or "")).name.casefold() == ep_name
            or str(m.get("to") or "").strip().lower() == f"epic:{ep_name}"
        ]
    if squad:
        sq_cf = str(squad).strip().casefold()
        msgs = [m for m in msgs if str(m.get("squad") or "").strip().casefold() == sq_cf]
    if since_seq is not None and since_seq > 0:
        filtered: list[dict[str, Any]] = []
        for idx, m in enumerate(msgs, start=1):
            raw_seq = m.get("seq") if m.get("seq") is not None else m.get("channel_seq")
            if raw_seq is not None and str(raw_seq).strip().isdigit():
                seq_val = int(raw_seq)
            else:
                seq_val = idx
            if seq_val > since_seq:
                filtered.append(m)
        msgs = filtered
    if since_ts:
        msgs = [m for m in msgs if str(m.get("ts") or "") > since_ts]
    return eff_channel, msgs, "flat"


def format_digest_markdown(digest: dict[str, Any]) -> str:
    """Render a structured digest dict as compact human/agent-readable Markdown."""
    lines: list[str] = [
        f"## Board Digest — {digest.get('channel', 'global')} (tier={digest.get('tier', 'squad')}, scope={digest.get('scope_id', 'public')})",
        f"- Generated: {digest.get('generated_at', '')} | Budget: {digest.get('estimated_tokens', 0)}/{digest.get('budget_tokens', 8000)} tokens | Source: {digest.get('source_mode', 'flat')}",
    ]
    crit = digest.get("pinned_critical") or []
    lines.append(f"### Unacked Critical / Directive / Escalation ({len(crit)})")
    if crit:
        for item in crit:
            cnt = int(item.get("count") or 1)
            suffix = f" (x{cnt})" if cnt > 1 else ""
            lines.append(
                f"- [{item.get('kind', 'note')}/{item.get('priority', 'normal')}] {item.get('from_agent', '?')}: "
                f"{item.get('summary', '')}{suffix} — ref: `{item.get('drill_down_ref', '')}`"
            )
    else:
        lines.append("- None")

    blockers = digest.get("open_blockers") or []
    conflicts = digest.get("ambient_conflicts") or []
    lines.append(f"### Open Blockers & Ambient Conflicts ({len(blockers) + len(conflicts)})")
    for b in blockers:
        lines.append(f"- Blocker: {b.get('summary', '')} — ref: `{b.get('drill_down_ref', '')}`")
    for c in conflicts:
        lines.append(
            f"- Conflict `{c.get('conflict_id', '')}` (spokesperson: {c.get('spokesperson') or 'unassigned'}, status: {c.get('status', 'open')})"
        )
    if not blockers and not conflicts:
        lines.append("- None")

    tp = digest.get("card_throughput") or {}
    lines.append(
        f"### Card Throughput Delta\n"
        f"- done={tp.get('done', 0)} in_progress={tp.get('in_progress', 0)} "
        f"blocked={tp.get('blocked', 0)} stale={tp.get('stale', 0)} todo={tp.get('todo', 0)}"
    )

    red = digest.get("redacted_escalations") or []
    if red:
        lines.append(f"### Cross-Scope Redacted Escalations ({len(red)})")
        for r in red:
            lines.append(
                f"- `{r.get('escalation_id', '')}` scope=`{r.get('scope_id', '')}` "
                f"ref=`{r.get('opaque_ref', '')}` class=`{r.get('action_class', '')}`"
            )
    return "\n".join(lines) + "\n"


def _apply_token_budget(
    pinned_items: list[dict[str, Any]],
    blocker_items: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
    redacted: list[dict[str, str]],
    budget_tokens: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]], bool]:
    """Deterministically cap digest sections to stay within ``budget_tokens``.

    Caps ``redacted_escalations`` to at most 25% of ``budget_tokens`` so visible
    items are never starved by cross-scope pointer volume.
    """
    truncated = False
    eff_budget = max(64, int(budget_tokens))
    max_redacted_tokens = max(0, eff_budget // 4)
    kept_redacted: list[dict[str, str]] = []
    red_used = 0
    for r in redacted:
        cost = estimate_tokens(json.dumps(r))
        if red_used + cost > max_redacted_tokens:
            truncated = True
            break
        kept_redacted.append(r)
        red_used += cost

    # Always reserve overhead for headers, throughput summary, and kept redacted pointers.
    used = 80 + red_used

    kept_pinned: list[dict[str, Any]] = []
    for item in pinned_items:
        cost = estimate_tokens(json.dumps(item))
        if used + cost > eff_budget and kept_pinned:
            truncated = True
            break
        kept_pinned.append(item)
        used += cost

    kept_blockers: list[dict[str, Any]] = []
    for item in blocker_items:
        cost = estimate_tokens(json.dumps(item))
        if used + cost > eff_budget:
            truncated = True
            break
        kept_blockers.append(item)
        used += cost

    kept_conflicts: list[dict[str, Any]] = []
    for item in conflicts:
        cost = estimate_tokens(json.dumps(item))
        if used + cost > eff_budget:
            truncated = True
            break
        kept_conflicts.append(item)
        used += cost

    return kept_pinned, kept_blockers, kept_conflicts, kept_redacted, truncated


def generate_board_digest(
    repo_root: Path | str,
    *,
    epic: str | None = None,
    squad: str | None = None,
    tier: str | None = None,
    since: int | str | None = None,
    budget_tokens: int | None = None,
    viewer: cns_storage.ViewerContext | None = None,
    scope_id: str | None = None,
    channel: str | None = None,
    fmt: str = "md",
    use_cache: bool = False,
    write_cache: bool = True,
    is_static_export: bool = False,
    bridge_grant: bool = True,
) -> dict[str, Any]:
    """Generate a deterministic $0 PRIV-06-partitioned board digest.

    Returns a JSON-serializable dict containing structured sections, ``redacted_escalations``,
    ``cache_path``, ``markdown``, and ``rendered`` (respecting ``fmt='md'|'json'``).
    """
    clean_fmt = str(fmt or "md").strip().lower()
    if clean_fmt not in VALID_DIGEST_FORMATS:
        raise ValueError(f"Invalid digest format {fmt!r}; expected one of {', '.join(VALID_DIGEST_FORMATS)}")
    eff_tier = str(tier or ("squad" if squad else DEFAULT_DIGEST_TIER)).strip().lower()
    if eff_tier not in TIER_TOKEN_BUDGETS:
        raise ValueError(
            f"Invalid digest tier {tier!r}; expected one of {', '.join(TIER_TOKEN_BUDGETS)}"
        )
    eff_budget = int(budget_tokens) if budget_tokens is not None else int(TIER_TOKEN_BUDGETS[eff_tier])
    if eff_budget <= 0:
        raise ValueError("budget_tokens must be positive")

    root = cns_board.resolve_primary_repo_root(repo_root)
    bdir = cns_board.board_dir(root)
    eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
    if scope_id is not None and str(scope_id).strip():
        target_scope = cns_storage.normalize_scope_id(str(scope_id).strip())
    elif eff_viewer.can_see(cns_storage.SCOPE_PUBLIC):
        target_scope = cns_storage.SCOPE_PUBLIC
    else:
        target_scope = sorted(eff_viewer.visible)[0] if eff_viewer.visible else cns_storage.SCOPE_LOCAL_PRIVATE

    # Refuse to generate a plaintext digest for a scope the viewer cannot see.
    if not eff_viewer.can_see(target_scope):
        raise PermissionError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance for digest scope {target_scope!r}"
        )

    since_seq, since_ts = _normalize_since(since)
    eff_channel, raw_msgs, source_mode = _collect_messages_for_digest(
        root,
        channel=channel,
        epic=epic,
        squad=squad,
        since_seq=since_seq,
        since_ts=since_ts,
    )
    cur_max_seq = 0
    for m in raw_msgs:
        if isinstance(m, dict):
            sv = int(m.get("channel_seq") or m.get("seq") or 0)
            if sv > cur_max_seq:
                cur_max_seq = sv
    cur_last_msg_id = str(raw_msgs[-1].get("id") or "") if (raw_msgs and isinstance(raw_msgs[-1], dict)) else ""
    cur_msg_count = len(raw_msgs)

    scope_hash = _scope_cache_hash(target_scope, eff_viewer.viewer_clearance_hash)
    cache_path = _digest_cache_path(bdir, scope_hash, eff_channel)

    if use_cache and since is None and cache_path.is_file() and not cache_path.is_symlink():
        cached_text = cns_board._spi_read_text(root, cache_path)
        if cached_text:
            try:
                cached = json.loads(cached_text)
                cached_seq_range = cached.get("seq_range") if isinstance(cached, dict) else None
                cached_max_seq = (
                    int(cached_seq_range[1])
                    if isinstance(cached_seq_range, list) and len(cached_seq_range) >= 2
                    else -1
                )
                if (
                    isinstance(cached, dict)
                    and cached.get("scope_hash") == scope_hash
                    and cached.get("scope_id") == target_scope
                    and cached.get("viewer_clearance_hash") == eff_viewer.viewer_clearance_hash
                    and cached.get("tier") == eff_tier
                    and int(cached.get("budget_tokens") or 0) == eff_budget
                    and cached.get("epic") == epic
                    and cached.get("squad") == squad
                    and cached.get("channel") == eff_channel
                    and bool(cached.get("is_static_export", False)) == bool(is_static_export)
                    and bool(cached.get("bridge_grant", True)) == bool(bridge_grant)
                    and cached_max_seq == cur_max_seq
                    and int(cached.get("source_msg_count", -1)) == cur_msg_count
                    and str(cached.get("last_msg_id") or "") == cur_last_msg_id
                ):
                    cached["cache_hit"] = True
                    cached["format"] = clean_fmt
                    cached["rendered"] = (
                        format_digest_markdown(cached)
                        if clean_fmt == "md"
                        else json.dumps(cached, indent=2, ensure_ascii=False)
                    )
                    return cached
            except (json.JSONDecodeError, ValueError, TypeError):
                pass

    # Partition messages strictly by target_scope + viewer clearance via Lean #99.
    critical_clusters: dict[tuple[str, str, str], dict[str, Any]] = {}
    blocker_clusters: dict[str, dict[str, Any]] = {}
    redacted_escalations: list[dict[str, str]] = []
    drill_down_refs: list[str] = []
    seen_refs: set[str] = set()
    max_seq = 0
    min_seq: int | None = None

    for msg in raw_msgs:
        if not isinstance(msg, dict):
            continue
        seq_val = int(msg.get("channel_seq") or msg.get("seq") or 0)
        if seq_val > 0:
            max_seq = max(max_seq, seq_val)
            min_seq = seq_val if min_seq is None else min(min_seq, seq_val)
        msg_scope = _message_effective_scope(msg)
        is_crit = cns_board._entry_is_critical_class(msg)
        is_acked = bool(msg.get("acked")) or bool(msg.get("resolved"))
        decision = _evaluate_digest_scope_decision(
            msg_scope,
            target_scope,
            eff_viewer,
            bridge_grant=bridge_grant,
            is_static_export=is_static_export,
        )
        if decision != "include_plaintext":
            if decision == "emit_redacted_pointer" and is_crit and not is_acked:
                redacted_escalations.append(_build_redacted_pointer(msg, msg_scope))
            continue

        thread_id = str(msg.get("thread_id") or msg.get("id") or "")
        kind = str(msg.get("kind") or "note").strip().lower()
        prio = str(msg.get("priority") or "normal").strip().lower()
        text = " ".join(str(msg.get("message") or "").split())
        summary = text[:160] + ("..." if len(text) > 160 else "")
        ref = (
            f"channel:{eff_channel}@seq={seq_val}"
            if seq_val > 0
            else f"board:thread={thread_id}"
        )
        if ref not in seen_refs:
            seen_refs.add(ref)
            drill_down_refs.append(ref)

        if is_crit and not is_acked:
            ckey = (thread_id, kind, hashlib.sha256(summary.lower().encode("utf-8")).hexdigest()[:10])
            if ckey in critical_clusters:
                critical_clusters[ckey]["count"] += 1
            else:
                critical_clusters[ckey] = {
                    "id": str(msg.get("id") or ""),
                    "thread_id": thread_id,
                    "kind": kind,
                    "priority": prio,
                    "from_agent": str(msg.get("from_agent") or ""),
                    "summary": summary,
                    "count": 1,
                    "drill_down_ref": ref,
                }
        elif kind in ("warning", "blocker") or "blocked" in text.lower():
            bkey = str(msg.get("card") or thread_id or ref)
            if bkey not in blocker_clusters:
                blocker_clusters[bkey] = {
                    "card": msg.get("card"),
                    "summary": summary,
                    "drill_down_ref": ref,
                }

    ambient_conflicts, red_conflicts = _load_ambient_conflicts_for_digest(
        root,
        target_scope=target_scope,
        viewer=eff_viewer,
        bridge_grant=bridge_grant,
        is_static_export=is_static_export,
    )
    redacted_escalations.extend(red_conflicts)
    card_throughput = _scan_card_throughput(
        root,
        epic=epic,
        target_scope=target_scope,
        viewer=eff_viewer,
        is_static_export=is_static_export,
    )

    raw_crit = list(critical_clusters.values())
    raw_blockers = list(blocker_clusters.values())
    kept_crit, kept_blockers, kept_conflicts, kept_redacted, truncated = _apply_token_budget(
        raw_crit, raw_blockers, ambient_conflicts, redacted_escalations, eff_budget
    )

    digest: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": _utc_iso(),
        "source_mode": source_mode,
        "channel": eff_channel,
        "epic": epic,
        "squad": squad,
        "tier": eff_tier,
        "scope_id": target_scope,
        "scope_hash": scope_hash,
        "viewer_clearance_hash": eff_viewer.viewer_clearance_hash,
        "is_static_export": bool(is_static_export),
        "bridge_grant": bool(bridge_grant),
        "since": since,
        "seq_range": [min_seq or 0, max_seq],
        "source_msg_count": cur_msg_count,
        "last_msg_id": cur_last_msg_id,
        "budget_tokens": eff_budget,
        "truncated": truncated,
        "pinned_critical": kept_crit,
        "pinned_critical_total": len(raw_crit),
        "open_blockers": kept_blockers,
        "ambient_conflicts": kept_conflicts,
        "card_throughput": card_throughput,
        "drill_down_refs": drill_down_refs[:50],
        "redacted_escalations": kept_redacted,
        "cache_path": str(cache_path),
        "cache_hit": False,
    }
    md = format_digest_markdown(digest)
    digest["markdown"] = md
    digest["estimated_tokens"] = estimate_tokens(md)
    digest["format"] = clean_fmt
    digest["rendered"] = md if clean_fmt == "md" else json.dumps(digest, indent=2, ensure_ascii=False)

    if write_cache:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_payload = {k: v for k, v in digest.items() if k != "rendered"}
        cns_board._spi_write_json(
            root,
            cache_path,
            cache_payload,
            scope_id=target_scope,
            indent=2,
            mode=0o600,
        )
    return digest


__all__ = [
    "DEFAULT_DIGEST_TIER",
    "DIGESTS_DIR_NAME",
    "TIER_TOKEN_BUDGETS",
    "VALID_DIGEST_FORMATS",
    "estimate_tokens",
    "format_digest_markdown",
    "generate_board_digest",
]
