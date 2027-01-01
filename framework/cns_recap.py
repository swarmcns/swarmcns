"""Universal human context-reloading ``/recap``, active-workstream strip, and finite brief gate.

Pure Python 3.9+ stdlib + sibling SwarmCNS modules (zero network imports,
zero subprocess calls, zero file deletions).

Provides:
  1. ``build_human_recap(...)`` — structured 5-section human recap (Goal, Key
     Decisions & Settled Battles, Open Questions & Critical Risks, Artifacts &
     Code Touched, Current Frontier / Exact Next Move) with strict ``<= 20``
     non-empty line default budget (``<15s`` scan) and ``full=True`` expansion.
  2. ``format_human_recap_text(recap)`` and ``format_human_recap_markdown(recap)``.
  3. ``collect_active_workstreams(...)`` — aggregates up to 10 live/recent
     sessions, epics, and board threads from ``presence.json``, ``ambient.json``,
     active non-terminal epics, and recent board messages.
  4. Strict ``PRIV-06`` / ``ViewerContext`` non-oracle fail-closed isolation and
     secret scrubbing via ``cns_secret_patterns.redact_secrets``.
  5. Pure 128-state finite gate ``evaluate_recap_and_brief_gate(...)`` for live
     Lean 4 export (``RecapAndBriefGateMatrix.lean``).
  6. CLI helpers ``register_recap_subparser(subparsers)`` and ``cmd_recap(args)``.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

try:
    import cns_config  # type: ignore[import-not-found]
    import cns_secret_patterns  # type: ignore[import-not-found]
    import cns_storage  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]
    from . import cns_secret_patterns  # type: ignore[no-redef]
    from . import cns_storage  # type: ignore[no-redef]


DEFAULT_MAX_LINES: int = 20
DEFAULT_WORKSTREAM_LIMIT: int = 10

RECAP_SECTIONS: tuple[str, ...] = (
    "goal",
    "key_decisions_and_settled_battles",
    "open_questions_and_risks",
    "artifacts_and_code_touched",
    "current_frontier_and_next_move",
)

SECTION_TITLES: dict[str, str] = {
    "goal": "Goal",
    "key_decisions_and_settled_battles": "Key Decisions & Settled Battles",
    "open_questions_and_risks": "Open Questions & Critical Risks",
    "artifacts_and_code_touched": "Artifacts & Code Touched",
    "current_frontier_and_next_move": "Current Frontier / Exact Next Move",
}

RECAP_AND_BRIEF_GATE_DECISIONS: tuple[str, ...] = (
    "deny_private_viewer_isolation",
    "deny_scope_mismatch",
    "require_anti_yolo_brief",
    "allow_brief_with_guardrail",
    "allow_recap",
)

_TERMINAL_EPIC_STATUSES = frozenset(
    {"complete", "completed", "done", "shipped", "archived", "cancelled", "canceled"}
)
_TERMINAL_CARD_STATUSES = frozenset(
    {"done", "dropped", "deferred", "archived", "moved", "complete", "completed", "closed", "cancelled", "canceled", "superseded"}
)
_ACTIVE_CARD_STATUSES = frozenset({"in_progress", "claimed", "active", "review", "verifying"})
_BLOCKED_CARD_STATUSES = frozenset({"blocked", "wait-human", "wait_human", "awaiting_owner", "waiting_human", "needs_human"})
_HIGH_SEVERITIES = frozenset({"p0", "p1", "critical", "high", "blocker"})

_DECISION_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?((?:DEC|D|FO)-[A-Za-z0-9._-]+)(?:\*\*)?\s*[:\-—|]\s*(.+)$"
)
_DECISION_HEADING_RE = re.compile(
    r"^\s*#{2,4}\s+(?:\*\*)?((?:DEC|D|FO)-[A-Za-z0-9._-]+)(?:\*\*)?\s*(?:[:\-—|]\s*(.*))?$"
)
_PLACEHOLDER_DECISION_IDS = frozenset({"D-YYYYMMDD-NN", "DEC-YYYYMMDD-NN", "FO-YYYYMMDD-NNN", "D-XXXX", "DEC-XXX"})
_STATE_BOILERPLATE_PREFIXES = ("last checkpoint:", "epic.py checkpoint", "<!--", "<one-paragraph")
_REJECTED_MARKERS = ("rejected", "superseded", "rolled_back", "rolled back", "declined", "reverted", "replaced", "dropped", "not chosen")
_ADOPTED_MARKERS = ("approved", "decided", "adopted", "accepted", "resolved", "done", "shipped", "selected", "confirmed")
_OPEN_MARKERS = ("pending", "open", "needs owner", "awaiting", "decision needed", "todo", "unanswered")
_NEG_MEMORY_HEADING_RE = re.compile(r"^##\s+Prior Attempt Summary \(Do Not Repeat\)\s*$", re.IGNORECASE)
_PRIVATE_PATH_MARKERS = (".cns-local/private", ".eos-local/private", ".private-provenance", "internal/private")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_WHITESPACE_RE = re.compile(r"\s+")
_EPIC_ID_EXTRACT_RE = re.compile(r"\b(EPIC_\d{3}_[A-Z0-9]{2,8})\b", re.IGNORECASE)
_BARE_UUID_RE = re.compile(
    r"^(?:(?:sess(?:ion)?|run|id)[-_])?(?:"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|[0-9a-f]{16,}"
    r")$",
    re.IGNORECASE,
)
_IDE_CLIENT_LABELS: dict[str, str] = {
    "antigravity": "Antigravity",
    "agy": "Antigravity",
    "claude": "Claude Code",
    "claude-code": "Claude Code",
    "claude_code": "Claude Code",
    "claudecode": "Claude Code",
    "cursor": "Cursor",
    "codex": "Codex",
    "windsurf": "Windsurf",
}
_HEADLESS_RUNTIME_LABELS: dict[str, str] = {
    "mcp": "MCP Bot",
    "mcp_bot": "MCP Bot",
    "mcp-bot": "MCP Bot",
    "mcpbot": "MCP Bot",
    "autopilot": "Autopilot",
    "ci": "CI",
    "github-actions": "CI",
    "github_actions": "CI",
    "headless": "Headless",
    "daemon": "Headless",
    "cron": "Headless",
    "bot": "MCP Bot",
    "sentinel": "Sentinel",
}
_CLI_RUNTIME_LABELS: frozenset[str] = frozenset({"cli", "terminal", "shell", "zsh", "bash"})
_GENERIC_INBOX_TOKENS: frozenset[str] = frozenset({"inbox", "triage", "triage_inbox", "generic"})


def _looks_like_bare_uuid(value: Any) -> bool:
    s = str(value or "").strip()
    if not s:
        return True
    if " " in s:
        return False
    return bool(_BARE_UUID_RE.match(s))


def _is_generic_inbox_token(value: Any) -> bool:
    tok = str(value or "").strip().lower()
    if not tok:
        return True
    return tok in _GENERIC_INBOX_TOKENS or tok.endswith("_inbox") or tok == "epic_000_inb"


def _normalize_ide_client_badge(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return ""
    if s in _IDE_CLIENT_LABELS:
        return _IDE_CLIENT_LABELS[s]
    for key, label in _IDE_CLIENT_LABELS.items():
        if key in s:
            return label
    return ""


def _format_workstream_identity(
    rec: dict[str, Any],
    *,
    kind: str = "session",
    epic_title: str = "",
) -> dict[str, Any]:
    """Deterministic 4-tier headline & runtime-badge fallback (never a bare UUID)."""
    sid = str(rec.get("session_id") or "").strip()
    agent = _scrub_snippet(rec.get("agent") or "", max_len=48)
    raw_chat = _scrub_snippet(rec.get("chat_title") or "", max_len=120)
    raw_title = _scrub_snippet(rec.get("title") or "", max_len=120)
    ep_id = _scrub_snippet(rec.get("epic") or "", max_len=60)
    ep_label = _scrub_snippet(epic_title or ep_id, max_len=80)
    card_id = _scrub_snippet(rec.get("card") or "", max_len=40)
    host = _scrub_snippet(rec.get("host") or "", max_len=48)
    worktree = _scrub_snippet(rec.get("worktree") or "", max_len=80)
    pid_val = rec.get("pid")
    swarm_active = bool(rec.get("swarm_active") or int(rec.get("worker_count") or 0) > 0)
    worker_count = max(0, int(rec.get("worker_count") or 0))
    is_sentinel = bool(rec.get("is_sentinel"))

    raw_ide = str(rec.get("ide_client") or "").strip()
    raw_tool = str(rec.get("tool") or "").strip()
    raw_rt = str(rec.get("runtime_kind") or "").strip().lower()

    ide_badge = _normalize_ide_client_badge(raw_ide) or _normalize_ide_client_badge(raw_tool)
    headless_badge = ""
    for cand in (raw_rt, raw_tool.lower(), raw_ide.lower(), agent.lower()):
        if not cand:
            continue
        if cand in _HEADLESS_RUNTIME_LABELS:
            headless_badge = _HEADLESS_RUNTIME_LABELS[cand]
            break
        for hk, hlbl in _HEADLESS_RUNTIME_LABELS.items():
            if hk in ("autopilot", "mcp_bot", "mcp-bot", "sentinel", "headless") and hk in cand:
                headless_badge = hlbl
                break
        if headless_badge:
            break

    human_chat = raw_chat if (raw_chat and not _looks_like_bare_uuid(raw_chat)) else ""
    human_title = raw_title if (raw_title and not _looks_like_bare_uuid(raw_title)) else ""

    if kind == "epic":
        runtime_kind = "idle_epic"
        runtime_badge = "Sentinel" if is_sentinel else ("Active" if rec.get("is_active") else "Idle")
        if ep_title_clean := _scrub_snippet(epic_title or raw_title, max_len=90):
            headline = (
                f"{ep_id} — {ep_title_clean}"
                if ep_id and ep_id.lower() not in ep_title_clean.lower()
                else ep_title_clean
            )
        else:
            headline = ep_id or "Project Epic"
        if _looks_like_bare_uuid(headline):
            headline = ep_id or "Project Epic"
    elif ide_badge:
        runtime_kind = "ide"
        runtime_badge = ide_badge
        if human_chat:
            headline = human_chat
        elif human_title:
            headline = human_title
        else:
            tail = ep_label or card_id or "Active Session"
            headline = f"{ide_badge} — {tail}"
    elif headless_badge and raw_rt not in _CLI_RUNTIME_LABELS:
        runtime_kind = "headless"
        runtime_badge = headless_badge
        runner = agent if (agent and not _looks_like_bare_uuid(agent)) else headless_badge
        if human_chat:
            headline = human_chat
        elif human_title:
            headline = human_title
        else:
            tail = ep_label or card_id or "Stream"
            headline = f"{runner} — {tail}"
    elif raw_rt in _CLI_RUNTIME_LABELS or raw_tool.lower() in _CLI_RUNTIME_LABELS or pid_val or host or agent or sid:
        runtime_kind = "cli"
        runtime_badge = "CLI"
        who = agent if (agent and not _looks_like_bare_uuid(agent)) else "CLI Agent"
        if human_chat:
            headline = human_chat
        elif human_title:
            headline = human_title
        else:
            tail = card_id or ep_label or "Active Session"
            headline = f"{who} — {tail}"
    else:
        runtime_kind = "idle_epic"
        runtime_badge = "Sentinel" if is_sentinel else "Idle"
        headline = human_chat or human_title or ep_label or "Active Workstream"

    headline = _scrub_snippet(headline, max_len=120) or "Active Workstream"
    return {
        "headline": headline,
        "chat_title": human_chat or "",
        "ide_client": ide_badge or "",
        "runtime_kind": runtime_kind,
        "runtime_badge": runtime_badge,
        "swarm_active": swarm_active,
        "worker_count": worker_count,
        "pid": pid_val if isinstance(pid_val, int) and pid_val > 0 else None,
        "host": host or None,
        "worktree": worktree or None,
    }


def evaluate_recap_and_brief_gate(
    viewer_can_see_private: bool,
    exclude_private: bool,
    target_is_private: bool,
    scope_matches: bool,
    has_critical_blast_radius: bool,
    brief_has_context_and_options: bool,
    custom_reply_available: bool,
) -> str:
    """Pure 128-state finite decision gate for recap isolation and Anti-YOLO briefs.

    Designed for direct Lean 4 export (``RecapAndBriefGateMatrix.lean``).
    Precedence (fail-closed):
      1. ``target_is_private and (exclude_private or not viewer_can_see_private)``
         -> ``"deny_private_viewer_isolation"``
      2. ``not scope_matches``
         -> ``"deny_scope_mismatch"``
      3. ``has_critical_blast_radius and not (brief_has_context_and_options and custom_reply_available)``
         -> ``"require_anti_yolo_brief"``
      4. ``has_critical_blast_radius``
         -> ``"allow_brief_with_guardrail"``
      5. otherwise
         -> ``"allow_recap"``
    """
    if target_is_private and (exclude_private or not viewer_can_see_private):
        return "deny_private_viewer_isolation"
    if not scope_matches:
        return "deny_scope_mismatch"
    if has_critical_blast_radius:
        if not (brief_has_context_and_options and custom_reply_available):
            return "require_anti_yolo_brief"
        return "allow_brief_with_guardrail"
    return "allow_recap"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts_epoch(raw: Any) -> float:
    s = str(raw or "").strip()
    if not s:
        return 0.0
    if s.isdigit():
        return float(int(s))
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return float(dt.timestamp())
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s[:16] if fmt.endswith("%M") else s[:10], fmt).replace(tzinfo=timezone.utc)
            return float(dt.timestamp())
        except ValueError:
            continue
    return 0.0


def _scrub_snippet(value: Any, *, max_len: int = 120) -> str:
    raw = str(value or "")
    if not raw:
        return ""
    cleaned = _CONTROL_RE.sub(" ", raw)
    cleaned = cns_secret_patterns.redact_secrets(cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if max_len > 3 and len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _is_private_path(raw_path: Any) -> bool:
    norm = str(raw_path or "").strip().replace("\\", "/").lower()
    if not norm:
        return False
    return any(marker in norm for marker in _PRIVATE_PATH_MARKERS)


def _normalize_item_scope(raw_scope: Any = None, raw_vis: Any = None, *, private_flag: bool = False, default: str = "public") -> str:
    sc = str(raw_scope or "").strip().lower()
    if sc:
        if sc in ("private", "restricted"):
            return "local_private"
        if sc == "tracked":
            return "repo_private"
        return sc
    vis = str(raw_vis or "").strip().lower()
    if private_flag or vis in ("local_private", "private", "restricted"):
        return "local_private"
    if vis in ("repo_private", "tracked"):
        return "repo_private"
    if vis == "public":
        return "public"
    return default


def _viewer_allows_scope(viewer: Any, scope_id: str, *, exclude_private: bool = False) -> bool:
    eff_scope = _normalize_item_scope(raw_scope=scope_id, default="public")
    if exclude_private and eff_scope != "public":
        return False
    if viewer is not None:
        return bool(viewer.can_see(eff_scope))
    return True


def _build_hidden_epic_re(hidden_epic_ids: set[str]) -> re.Pattern[str] | None:
    """Build an escaped word-boundary regex matching ALL hidden epic IDs and dir names."""
    clean = sorted({str(x).strip() for x in hidden_epic_ids if str(x).strip()}, key=len, reverse=True)
    if not clean:
        return None
    alt = "|".join(re.escape(tok) for tok in clean)
    return re.compile(rf"(?<![A-Za-z0-9_])(?:{alt})(?![A-Za-z0-9_])", re.IGNORECASE)


def _text_mentions_hidden(value: Any, hidden_re: re.Pattern[str] | None) -> bool:
    if hidden_re is None:
        return False
    s = str(value or "")
    if not s:
        return False
    return hidden_re.search(s) is not None


def _has_symlink_segment(root: Path, path: Path) -> bool:
    """Check every path segment from ``root`` to ``path`` for symlinks BEFORE ``.resolve()``."""
    try:
        root_norm = Path(os.path.abspath(str(root)))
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


def _effective_exclude_private(viewer: Any, exclude_private: bool) -> bool:
    """Return True iff the caller is restricted strictly to public items.

    Viewers cleared for ``repo_private`` or custom ``mount:*`` scopes (without
    ``local_private``) are NOT collapsed to public-only here; per-item
    ``viewer.can_see(scope_id)`` enforces exact scope clearance everywhere.
    """
    if exclude_private:
        return True
    if viewer is not None:
        if getattr(viewer, "is_static_export", False):
            return True
        vis = getattr(viewer, "visible", None)
        if vis is not None:
            return len(set(vis) - {"public"}) == 0
        if not viewer.can_see("local_private"):
            return True
    return False


def _exclude_local_private(viewer: Any, exclude_private: bool) -> bool:
    """Return True iff ``local_private`` paths and unlabelled local entries must be hidden.

    Unlike :func:`_effective_exclude_private` (which stays False for viewers
    holding ``repo_private`` or ``mount:*`` scopes), this returns True whenever
    ``viewer`` lacks ``local_private`` clearance so ``.cns-local/private/*``,
    ``.eos-local/private/*``, ``.private-provenance``, and ``internal/private/*``
    paths and unlabelled local-private presence/ambient/board entries never leak.
    """
    return bool(
        _effective_exclude_private(viewer, exclude_private)
        or (viewer is not None and not viewer.can_see("local_private"))
    )


def _load_board() -> Any | None:
    try:
        import cns_board as _cb  # type: ignore[import-not-found]
        return _cb
    except ImportError:
        try:
            from . import cns_board as _cb  # type: ignore[no-redef]
            return _cb
        except ImportError:
            return None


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


def _load_attention_mod() -> Any | None:
    try:
        import cns_attention as _ca  # type: ignore[import-not-found]
        return _ca
    except ImportError:
        try:
            from . import cns_attention as _ca  # type: ignore[no-redef]
            return _ca
        except ImportError:
            return None


def _load_streams_mod() -> Any | None:
    try:
        import streams as _st  # type: ignore[import-not-found]
        return _st
    except ImportError:
        try:
            from . import streams as _st  # type: ignore[no-redef]
            return _st
        except ImportError:
            return None


def _resolve_repo_root(repo_root: Path | str) -> Path:
    cb = _load_board()
    if cb is not None and callable(getattr(cb, "resolve_primary_repo_root", None)):
        try:
            return Path(cb.resolve_primary_repo_root(repo_root)).expanduser().resolve()
        except Exception:  # noqa: BLE001
            pass
    return Path(repo_root).expanduser().resolve()


def _spi_read_text(root: Path, path: Path, *, viewer: Any = None) -> str | None:
    """Read a repo-contained non-symlink text file via ``cns_storage.ArtifactStoreProvider``."""
    if _has_symlink_segment(root, path):
        return None
    try:
        if path.is_symlink() or not path.is_file():
            return None
        rel_key = path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return None
    try:
        prov = cns_storage.StoreRegistry.for_repo(root).get_provider()
        mount_id = str(getattr(prov, "mount_id", None) or cns_storage.DEFAULT_MOUNT)
        ref = cns_storage.ObjRef(
            backend=prov.capabilities().backend_id,
            mount=mount_id,
            logical_key=rel_key,
        )
        eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
        res = prov.read(ref, viewer=eff_viewer)
        if isinstance(res, cns_storage.Readable):
            return res.as_text()
        return None
    except Exception:  # noqa: BLE001
        return None


def _rel_posix(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return ""


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, text
    body_fm = "\n".join(lines[1:end])
    rest = "\n".join(lines[end + 1 :])
    try:
        loaded = cns_config.yaml_safe_load(body_fm)
        meta = dict(loaded) if isinstance(loaded, dict) else {}
    except Exception:  # noqa: BLE001
        meta = {}
        for ln in body_fm.splitlines():
            if ":" in ln and not ln.lstrip().startswith(("-", "#")):
                k, v = ln.split(":", 1)
                meta[k.strip()] = v.strip().strip("'\"")
    return meta, rest


def _is_private_epic(root: Path, epic_dir: Path, meta: dict[str, Any]) -> bool:
    scope_id = _normalize_item_scope(
        raw_scope=meta.get("scope_id"),
        raw_vis=meta.get("visibility"),
        private_flag=bool(meta.get("is_private") is True or meta.get("private") is True),
        default="public",
    )
    if scope_id != "public":
        return True
    try:
        if cns_config._is_private_epic_root(epic_dir, repo_root=root):
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        import cns_privacy as _cp  # type: ignore[import-not-found]
        if callable(getattr(_cp, "is_epic_in_private_stream", None)):
            if _cp.is_epic_in_private_stream(root, epic_dir):
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _epic_scope_id(root: Path, epic_dir: Path, meta: dict[str, Any]) -> str:
    explicit = _normalize_item_scope(
        raw_scope=meta.get("scope_id"),
        raw_vis=meta.get("visibility"),
        private_flag=bool(meta.get("is_private") is True or meta.get("private") is True),
        default="",
    )
    if explicit:
        return explicit
    return "local_private" if _is_private_epic(root, epic_dir, meta) else "public"


def _is_terminal_epic(root: Path, epic_dir: Path, meta: dict[str, Any]) -> bool:
    st = str(meta.get("status") or "").strip().lower()
    if st in _TERMINAL_EPIC_STATUSES:
        return True
    try:
        rel_parts = {p.lower() for p in epic_dir.resolve().relative_to(root.resolve()).parts[:-1]}
    except ValueError:
        rel_parts = set()
    return bool(rel_parts & {"complete", "archive", "archives"})


def _resolve_contained_non_symlink(root: Path, rel_path: str) -> Path | None:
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


def _has_meta_dir(epic_dir: Path) -> bool:
    for name in ("_cns", "_eos"):
        d = epic_dir / name
        if d.is_dir() and not d.is_symlink():
            return True
    return False


def _scan_epics_with_isolation(
    root: Path,
    *,
    viewer: Any = None,
    exclude_private: bool = False,
    epic_mod: Any | None = None,
) -> tuple[list[dict[str, Any]], set[str]]:
    """Return ``(visible_epics, hidden_private_epic_ids)``.

    ``hidden_private_epic_ids`` is strictly internal so callers can suppress
    board messages, presence records, and workstream chips referencing private
    epics without ever leaking their IDs, titles, or paths.
    """
    eff_excl = _effective_exclude_private(viewer, exclude_private)
    excl_local_priv = _exclude_local_private(viewer, exclude_private)
    em = _load_epic_mod(epic_mod)
    seen_dirs: set[Path] = set()
    raw_dirs: list[tuple[Path, str]] = []

    if em is not None and callable(getattr(em, "_iter_repo_epics_for_board", None)):
        try:
            try:
                eps = em._iter_repo_epics_for_board(root, include_configured_streams=True)
            except TypeError:
                eps = em._iter_repo_epics_for_board(root)
            for ep in eps:
                ep_root = Path(ep.root).expanduser().resolve()
                if ep_root not in seen_dirs and ep_root.is_dir() and not ep_root.is_symlink() and _has_meta_dir(ep_root):
                    seen_dirs.add(ep_root)
                    raw_dirs.append((ep_root, str(getattr(ep, "name", "") or ep_root.name)))
        except Exception:  # noqa: BLE001
            pass

    # Configured streams (including private streams for hidden-ID suppression)
    try:
        sc = cns_config.load_streams_config(repo_root=root)
        for entry in (sc.get("streams") or []) if isinstance(sc, dict) else []:
            if not isinstance(entry, dict):
                continue
            raw_paths = entry.get("paths") or ([entry.get("path")] if entry.get("path") else [])
            if isinstance(raw_paths, str):
                raw_paths = [raw_paths]
            for rp in raw_paths:
                resolved = _resolve_contained_non_symlink(root, str(rp or ""))
                if resolved is None or not resolved.is_dir():
                    continue
                if _has_meta_dir(resolved) and resolved not in seen_dirs:
                    seen_dirs.add(resolved)
                    raw_dirs.append((resolved, resolved.name))
                else:
                    for dirpath, dirnames, _ in os.walk(resolved, followlinks=False):
                        cur = Path(dirpath)
                        if cur.is_symlink():
                            dirnames[:] = []
                            continue
                        dirnames[:] = [
                            d for d in sorted(dirnames)
                            if d not in ("_cns", "_eos", ".git") and not (cur / d).is_symlink()
                        ]
                        if _has_meta_dir(cur):
                            r = cur.resolve()
                            if r not in seen_dirs:
                                seen_dirs.add(r)
                                raw_dirs.append((r, r.name))
    except Exception:  # noqa: BLE001
        pass

    # Fallback specs/ and private store walks (for hidden-ID suppression and cleared owner reads)
    for base_rel in ("specs", "internal/private", ".cns-local/private", ".eos-local/private"):
        base_dir = _resolve_contained_non_symlink(root, base_rel)
        if base_dir is None or not base_dir.is_dir():
            continue
        for dirpath, dirnames, _ in os.walk(base_dir, followlinks=False):
            cur = Path(dirpath)
            if cur.is_symlink():
                dirnames[:] = []
                continue
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in ("_cns", "_eos", ".git") and not (cur / d).is_symlink()
            ]
            if _has_meta_dir(cur):
                r = cur.resolve()
                if r not in seen_dirs:
                    seen_dirs.add(r)
                    raw_dirs.append((r, r.name))

    visible: list[dict[str, Any]] = []
    hidden_ids: set[str] = set()
    for ep_dir, fallback_name in raw_dirs:
        if _has_symlink_segment(root, ep_dir):
            continue
        meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
        if _has_symlink_segment(root, meta_dir) or meta_dir.is_symlink():
            continue
        emd = meta_dir / "EPIC.md"
        # Read EPIC.md strictly for internal scope classification; if viewer is blocked by SPI, fail closed.
        emd_txt = _spi_read_text(root, emd, viewer=None) or ""
        meta, emd_body = _split_frontmatter(emd_txt)
        eid = str(meta.get("id") or fallback_name or ep_dir.name).strip()
        scope_id = _epic_scope_id(root, ep_dir, meta)
        rel_dir = _rel_posix(root, ep_dir)
        if _is_private_path(rel_dir) and scope_id == "public":
            scope_id = "local_private"
        if not _viewer_allows_scope(viewer, scope_id, exclude_private=eff_excl):
            hidden_ids.add(eid.upper())
            hidden_ids.add(ep_dir.name.upper())
            if fallback_name:
                hidden_ids.add(fallback_name.upper())
            continue
        if emd.is_file() and _spi_read_text(root, emd, viewer=viewer) is None:
            hidden_ids.add(eid.upper())
            hidden_ids.add(ep_dir.name.upper())
            if fallback_name:
                hidden_ids.add(fallback_name.upper())
            continue
        title = _scrub_snippet(meta.get("title") or meta.get("name") or eid, max_len=100)
        goal_hint = _scrub_snippet(
            meta.get("goal") or meta.get("summary") or meta.get("scope") or _first_prose_line(emd_body) or title,
            max_len=160,
        )
        updated_str = str(meta.get("updated") or meta.get("created") or "").strip()
        updated_ep = _parse_ts_epoch(updated_str)
        if updated_ep <= 0.0:
            try:
                updated_ep = float((meta_dir / "STATE.md").stat().st_mtime) if (meta_dir / "STATE.md").is_file() else float(ep_dir.stat().st_mtime)
            except OSError:
                updated_ep = 0.0
        if not updated_str and updated_ep > 0.0:
            updated_str = datetime.fromtimestamp(updated_ep, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if excl_local_priv and _is_private_path(rel_dir):
            hidden_ids.add(eid.upper())
            hidden_ids.add(ep_dir.name.upper())
            continue
        visible.append(
            {
                "id": eid,
                "dir_name": ep_dir.name,
                "path": ep_dir,
                "meta_dir": meta_dir,
                "rel_dir": rel_dir,
                "title": title,
                "goal_hint": goal_hint,
                "status": str(meta.get("status") or "active").strip().lower(),
                "is_terminal": _is_terminal_epic(root, ep_dir, meta),
                "scope_id": scope_id,
                "updated_at": updated_str,
                "updated_epoch": updated_ep,
                "meta": meta,
            }
        )
    visible.sort(key=lambda e: (e["is_terminal"], -float(e["updated_epoch"]), e["id"]))
    return visible, hidden_ids


def _first_prose_line(body: str) -> str:
    for ln in body.splitlines():
        s = ln.strip()
        if not s or s.startswith(("#", "---", "```", "|", "- [")):
            continue
        return s.lstrip("-* ").strip()
    return ""


def _parse_cards_for_epic(
    root: Path,
    ep: dict[str, Any],
    *,
    viewer: Any = None,
    exclude_private: bool = False,
) -> list[dict[str, Any]]:
    eff_excl = _effective_exclude_private(viewer, exclude_private)
    excl_local_priv = _exclude_local_private(viewer, exclude_private)
    work_dir = ep["meta_dir"] / "work"
    if not work_dir.is_dir() or work_dir.is_symlink():
        return []
    cards: list[dict[str, Any]] = []
    for md in sorted(work_dir.glob("*.md")):
        if md.is_symlink():
            continue
        txt = _spi_read_text(root, md, viewer=viewer)
        if not txt:
            continue
        fm, body = _split_frontmatter(txt)
        if not fm or fm.get("archived") is True or fm.get("trashed") is True:
            continue
        card_scope = _normalize_item_scope(
            raw_scope=fm.get("scope_id"),
            raw_vis=fm.get("visibility"),
            private_flag=bool(fm.get("is_private") is True or fm.get("private") is True),
            default=ep["scope_id"],
        )
        if not _viewer_allows_scope(viewer, card_scope, exclude_private=eff_excl):
            continue
        cid = str(fm.get("id") or md.stem).strip()
        owns_raw = fm.get("owns_paths") or []
        if isinstance(owns_raw, str):
            owns_raw = [owns_raw]
        owns = [
            _scrub_snippet(p, max_len=100)
            for p in owns_raw
            if str(p or "").strip() and (not excl_local_priv or not _is_private_path(p))
        ]
        evidence_raw = fm.get("evidence") or []
        if isinstance(evidence_raw, str):
            evidence_raw = [evidence_raw]
        evidence = [str(x).strip() for x in evidence_raw if str(x or "").strip()]
        neg_memories = _extract_negative_memory_lines(body)
        rel_card = _rel_posix(root, md)
        if excl_local_priv and _is_private_path(rel_card):
            continue
        cards.append(
            {
                "id": cid,
                "epic": ep["id"],
                "title": _scrub_snippet(fm.get("title") or cid, max_len=100),
                "status": str(fm.get("status") or "todo").strip().lower(),
                "stage": str(fm.get("stage") or "").strip(),
                "agent": str(fm.get("agent") or fm.get("owner") or "").strip() or None,
                "session_id": str(fm.get("claimed_session_id") or fm.get("session_id") or "").strip() or None,
                "priority": str(fm.get("priority") or "").strip().lower(),
                "severity": str(fm.get("severity") or "").strip().lower(),
                "owns_paths": owns,
                "evidence": evidence,
                "updated_at": str(fm.get("updated") or fm.get("claimed_at") or fm.get("created") or "").strip(),
                "updated_epoch": _parse_ts_epoch(fm.get("updated") or fm.get("claimed_at") or fm.get("created")),
                "rel_path": rel_card,
                "scope_id": card_scope,
                "negative_memories": neg_memories,
                "depends_on": [str(d).strip() for d in (fm.get("depends_on") or []) if str(d or "").strip()],
            }
        )
    return cards


def _extract_negative_memory_lines(body: str) -> list[str]:
    out: list[str] = []
    in_section = False
    for ln in body.splitlines():
        s = ln.strip()
        if _NEG_MEMORY_HEADING_RE.match(s):
            in_section = True
            continue
        if in_section and s.startswith("## "):
            break
        if in_section and s.startswith(("-", "*")):
            cleaned = _scrub_snippet(s.lstrip("-* ").strip(), max_len=120)
            if cleaned:
                out.append(cleaned)
    return out


def _parse_decisions_for_epic(root: Path, ep: dict[str, Any], *, viewer: Any = None) -> list[dict[str, Any]]:
    dec_path = ep["meta_dir"] / "DECISIONS.md"
    txt = _spi_read_text(root, dec_path, viewer=viewer)
    if not txt:
        return []
    rel_dec = _rel_posix(root, dec_path)
    lines = txt.splitlines()
    records: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _classify(low_text: str) -> str:
        if any(tok in low_text for tok in _REJECTED_MARKERS):
            return "rejected"
        if any(tok in low_text for tok in _OPEN_MARKERS) and not any(tok in low_text for tok in _ADOPTED_MARKERS):
            return "open"
        if any(tok in low_text for tok in _ADOPTED_MARKERS):
            return "adopted"
        return "settled"

    idx = 0
    while idx < len(lines):
        ln = lines[idx]
        m = _DECISION_HEADING_RE.match(ln)
        if m:
            did = m.group(1).strip()
            if did.upper() in _PLACEHOLDER_DECISION_IDS or "YYYYMMDD" in did.upper():
                idx += 1
                while idx < len(lines) and not lines[idx].lstrip().startswith("#"):
                    idx += 1
                continue
            title_part = (m.group(2) or "").strip()
            sub_lines: list[str] = []
            j = idx + 1
            while j < len(lines) and not lines[j].lstrip().startswith("#"):
                st_ln = lines[j].strip()
                if st_ln:
                    sub_lines.append(st_ln)
                j += 1
            joined = " | ".join([p for p in [title_part, *sub_lines[:4]] if p])
            if did not in seen and "short title that names the decision" not in title_part.lower():
                seen.add(did)
                records.append(
                    {
                        "id": did,
                        "epic": ep["id"],
                        "status": _classify(joined.lower()),
                        "summary": _scrub_snippet(title_part or joined or did, max_len=110),
                        "why": _scrub_snippet(" ".join(sub_lines[:2]), max_len=120),
                        "ref": rel_dec,
                        "scope_id": ep["scope_id"],
                    }
                )
            idx = j
            continue
        ml = _DECISION_LINE_RE.match(ln)
        if ml:
            did = ml.group(1).strip()
            body = ml.group(2).strip()
            if did.upper() in _PLACEHOLDER_DECISION_IDS or "YYYYMMDD" in did.upper():
                idx += 1
                continue
            if did not in seen:
                seen.add(did)
                records.append(
                    {
                        "id": did,
                        "epic": ep["id"],
                        "status": _classify(body.lower()),
                        "summary": _scrub_snippet(body, max_len=110),
                        "why": "",
                        "ref": rel_dec,
                        "scope_id": ep["scope_id"],
                    }
                )
        idx += 1
    return records


def _parse_decision_ledger(root: Path, *, viewer: Any, exclude_private: bool) -> list[dict[str, Any]]:
    eff_excl = _effective_exclude_private(viewer, exclude_private)
    if eff_excl or not _viewer_allows_scope(viewer, "local_private", exclude_private=eff_excl):
        return []
    dl_path = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local") / "decision_ledger.json"
    txt = _spi_read_text(root, dl_path, viewer=viewer)
    if not txt:
        return []
    try:
        doc = json.loads(txt)
    except ValueError:
        return []
    raw_decs = doc.get("decisions") if isinstance(doc, dict) else None
    if not isinstance(raw_decs, dict):
        return []
    out: list[dict[str, Any]] = []
    rel_dl = _rel_posix(root, dl_path)
    for k in sorted(raw_decs):
        rec = raw_decs[k]
        if not isinstance(rec, dict):
            continue
        st_raw = str(rec.get("status") or "settled").strip().lower()
        if st_raw in ("rejected", "superseded", "rolled_back", "declined", "reverted"):
            norm_st = "rejected"
        elif st_raw in ("pending", "open", "awaiting"):
            norm_st = "open"
        else:
            norm_st = "adopted"
        out.append(
            {
                "id": str(rec.get("id") or k).strip(),
                "epic": str(rec.get("epic") or "").strip() or None,
                "status": norm_st,
                "summary": _scrub_snippet(rec.get("title") or rec.get("summary") or k, max_len=110),
                "why": _scrub_snippet(rec.get("reason") or rec.get("rationale") or "", max_len=120),
                "ref": rel_dl,
                "scope_id": "local_private",
            }
        )
    return out


def _parse_state_summary(root: Path, ep: dict[str, Any], *, viewer: Any = None) -> tuple[str, list[str]]:
    state_path = ep["meta_dir"] / "STATE.md"
    txt = _spi_read_text(root, state_path, viewer=viewer)
    if not txt:
        return "", []
    _, body = _split_frontmatter(txt)
    summary = ""
    bullets: list[str] = []
    skip_section = False
    in_comment = False
    for ln in body.splitlines():
        s = ln.strip()
        if in_comment:
            if "-->" in s:
                in_comment = False
            continue
        if s.startswith("<!--"):
            if "-->" not in s:
                in_comment = True
            continue
        if not s or s.startswith(("```", "---")):
            continue
        if s.startswith("#"):
            hashes = len(s) - len(s.lstrip("#"))
            h_low = s.lstrip("# ").strip().lower()
            if hashes <= 2:
                skip_section = any(
                    tok in h_low
                    for tok in ("read in this order", "rehydration", "how to resume", "generated from the cards", "template")
                )
            continue
        if skip_section:
            continue
        low_s = s.lower()
        if any(low_s.startswith(pfx) for pfx in _STATE_BOILERPLATE_PREFIXES):
            continue
        if "`epic.py checkpoint`" in low_s:
            continue
        if re.match(r"^\d+\.\s+this file\b", low_s):
            continue
        cleaned = _scrub_snippet(s.lstrip("-* ").strip(), max_len=140)
        if not cleaned:
            continue
        if not summary:
            summary = cleaned
        else:
            bullets.append(cleaned)
        if len(bullets) >= 4:
            break
    return summary, bullets


def _load_presence_records(
    root: Path,
    hidden_epic_ids: set[str],
    *,
    viewer: Any = None,
    exclude_private: bool = False,
) -> list[dict[str, Any]]:
    eff_excl = _effective_exclude_private(viewer, exclude_private)
    excl_local_priv = _exclude_local_private(viewer, exclude_private)
    rows: list[dict[str, Any]] = []
    cb = _load_board()
    if cb is not None and callable(getattr(cb, "list_presence", None)):
        try:
            rows = list(cb.list_presence(root, include_inactive=True, exclude_private=excl_local_priv) or [])
        except Exception:  # noqa: BLE001
            rows = []
    if not rows:
        bdir = cns_config.resolve_repo_state_dir(root, ".cns-board", ".eos-board")
        p_path = bdir / "presence.json"
        txt = _spi_read_text(root, p_path)
        if txt:
            try:
                loaded = json.loads(txt)
                if isinstance(loaded, dict):
                    sess = loaded.get("sessions") if isinstance(loaded.get("sessions"), dict) else loaded
                    if isinstance(sess, dict):
                        rows = [v for v in sess.values() if isinstance(v, dict)]
            except ValueError:
                rows = []

    out: list[dict[str, Any]] = []
    hidden_re = _build_hidden_epic_re(hidden_epic_ids)
    for rec in rows:
        if not isinstance(rec, dict):
            continue
        rec_scope = _normalize_item_scope(
            raw_scope=rec.get("scope_id"),
            raw_vis=rec.get("visibility"),
            private_flag=bool(rec.get("private")),
            default="public",
        )
        if not _viewer_allows_scope(viewer, rec_scope, exclude_private=eff_excl):
            continue
        ep_ref = str(rec.get("epic") or "").strip()
        if ep_ref and (ep_ref.upper() in hidden_epic_ids or _text_mentions_hidden(ep_ref, hidden_re)):
            continue
        raw_paths = rec.get("owns_paths") or []
        if isinstance(raw_paths, str):
            raw_paths = [raw_paths]
        check_fields = (
            rec.get("chat_title"),
            rec.get("title"),
            rec.get("session_title"),
            rec.get("note"),
            rec.get("summary"),
            rec.get("card"),
            rec.get("epic"),
            rec.get("worktree"),
            rec.get("branch"),
        )
        if hidden_re is not None and any(_text_mentions_hidden(v, hidden_re) for v in (*check_fields, *raw_paths)):
            continue
        if excl_local_priv and any(_is_private_path(v) for v in (*check_fields, *raw_paths)):
            continue
        safe_paths = [_scrub_snippet(p, max_len=100) for p in raw_paths if str(p or "").strip()]
        sid = str(rec.get("session_id") or rec.get("key") or rec.get("agent") or "").strip()
        if not sid:
            continue
        last_seen = str(rec.get("last_seen") or rec.get("updated_at") or "").strip()
        status = str(rec.get("status") or ("active" if rec.get("is_active") else "recent")).strip().lower()
        raw_wc = rec.get("worker_count")
        try:
            worker_count = max(0, int(raw_wc)) if raw_wc is not None else 0
        except (TypeError, ValueError):
            worker_count = 0
        raw_pid = rec.get("pid")
        try:
            pid_val = int(raw_pid) if raw_pid is not None and int(raw_pid) > 0 else None
        except (TypeError, ValueError):
            pid_val = None
        out.append(
            {
                "session_id": sid,
                "agent": _scrub_snippet(rec.get("agent") or "", max_len=48) or None,
                "tool": _scrub_snippet(rec.get("tool") or rec.get("writer_tool") or "", max_len=32) or None,
                "ide_client": _scrub_snippet(rec.get("ide_client") or "", max_len=32) or None,
                "runtime_kind": _scrub_snippet(rec.get("runtime_kind") or "", max_len=32) or None,
                "chat_title": _scrub_snippet(rec.get("chat_title") or rec.get("session_title") or "", max_len=120),
                "epic": _scrub_snippet(ep_ref, max_len=60) or None,
                "card": _scrub_snippet(rec.get("card") or "", max_len=40) or None,
                "title": _scrub_snippet(rec.get("chat_title") or rec.get("title") or rec.get("session_title") or rec.get("note") or rec.get("summary") or "", max_len=120),
                "swarm_active": bool(rec.get("swarm_active") or worker_count > 0),
                "worker_count": worker_count,
                "is_sentinel": bool(rec.get("is_sentinel") or status == "sentinel"),
                "pid": pid_val,
                "host": _scrub_snippet(rec.get("host") or "", max_len=48) or None,
                "worktree": _scrub_snippet(rec.get("worktree") or "", max_len=80) or None,
                "status": status,
                "is_active": bool(rec.get("is_active", status in ("active", "paused"))),
                "updated_at": last_seen,
                "updated_epoch": _parse_ts_epoch(last_seen),
                "owns_paths": safe_paths,
                "scope_id": rec_scope,
                "source": "presence",
            }
        )
    return out


def _load_ambient_sessions(
    root: Path,
    hidden_epic_ids: set[str],
    *,
    viewer: Any = None,
    exclude_private: bool = False,
) -> list[dict[str, Any]]:
    eff_excl = _effective_exclude_private(viewer, exclude_private)
    excl_local_priv = _exclude_local_private(viewer, exclude_private)
    bdir = cns_config.resolve_repo_state_dir(root, ".cns-board", ".eos-board")
    amb_path = bdir / "ambient.json"
    txt = _spi_read_text(root, amb_path)
    if not txt:
        return []
    try:
        doc = json.loads(txt)
    except ValueError:
        return []
    if not isinstance(doc, dict):
        return []
    sessions = doc.get("sessions") if isinstance(doc.get("sessions"), dict) else {}
    leases = doc.get("leases") if isinstance(doc.get("leases"), dict) else {}
    out: list[dict[str, Any]] = []
    hidden_re = _build_hidden_epic_re(hidden_epic_ids)
    for key, rec in sessions.items():
        if not isinstance(rec, dict):
            continue
        rec_scope = _normalize_item_scope(
            raw_scope=rec.get("scope_id"),
            raw_vis=rec.get("visibility"),
            private_flag=bool(rec.get("private")),
            default="public",
        )
        if not _viewer_allows_scope(viewer, rec_scope, exclude_private=eff_excl):
            continue
        sid = str(rec.get("session_id") or key).strip()
        if not sid:
            continue
        ep_ref = str(rec.get("epic") or "").strip()
        if ep_ref and (ep_ref.upper() in hidden_epic_ids or _text_mentions_hidden(ep_ref, hidden_re)):
            continue
        raw_paths = list(rec.get("paths") or [])
        lease = leases.get(sid)
        if isinstance(lease, dict):
            raw_paths.extend(list(lease.get("paths") or []))
        check_fields = (
            rec.get("chat_title"),
            rec.get("title"),
            rec.get("session_title"),
            rec.get("note"),
            rec.get("summary"),
            rec.get("card"),
            rec.get("epic"),
            rec.get("worktree"),
            rec.get("branch"),
        )
        if hidden_re is not None and any(_text_mentions_hidden(v, hidden_re) for v in (*check_fields, *raw_paths)):
            continue
        if excl_local_priv and any(_is_private_path(v) for v in (*check_fields, *raw_paths)):
            continue
        safe_paths = list(dict.fromkeys(_scrub_snippet(p, max_len=100) for p in raw_paths if str(p or "").strip()))
        ts_val = rec.get("last_seen") or rec.get("updated_at") or rec.get("heartbeat_at") or ""
        raw_wc = rec.get("worker_count")
        try:
            worker_count = max(0, int(raw_wc)) if raw_wc is not None else 0
        except (TypeError, ValueError):
            worker_count = 0
        raw_pid = rec.get("pid")
        try:
            pid_val = int(raw_pid) if raw_pid is not None and int(raw_pid) > 0 else None
        except (TypeError, ValueError):
            pid_val = None
        out.append(
            {
                "session_id": sid,
                "agent": _scrub_snippet(rec.get("agent") or "", max_len=48) or None,
                "tool": _scrub_snippet(rec.get("tool") or "", max_len=32) or None,
                "ide_client": _scrub_snippet(rec.get("ide_client") or "", max_len=32) or None,
                "runtime_kind": _scrub_snippet(rec.get("runtime_kind") or "", max_len=32) or None,
                "chat_title": _scrub_snippet(rec.get("chat_title") or rec.get("session_title") or "", max_len=120),
                "epic": _scrub_snippet(ep_ref, max_len=60) or None,
                "card": _scrub_snippet(rec.get("card") or "", max_len=40) or None,
                "title": _scrub_snippet(rec.get("chat_title") or rec.get("title") or rec.get("session_title") or rec.get("note") or rec.get("summary") or "", max_len=120),
                "swarm_active": bool(rec.get("swarm_active") or worker_count > 0),
                "worker_count": worker_count,
                "is_sentinel": bool(rec.get("is_sentinel")),
                "pid": pid_val,
                "host": _scrub_snippet(rec.get("host") or "", max_len=48) or None,
                "worktree": _scrub_snippet(rec.get("worktree") or "", max_len=80) or None,
                "status": "active",
                "is_active": True,
                "updated_at": str(ts_val) if isinstance(ts_val, str) else (
                    datetime.fromtimestamp(float(ts_val), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    if isinstance(ts_val, (int, float)) and ts_val > 0 else ""
                ),
                "updated_epoch": _parse_ts_epoch(ts_val),
                "owns_paths": safe_paths,
                "scope_id": rec_scope,
                "source": "ambient",
            }
        )
    return out


def _load_board_messages(
    root: Path,
    hidden_epic_ids: set[str],
    *,
    viewer: Any = None,
    exclude_private: bool = False,
    limit: int = 80,
) -> list[dict[str, Any]]:
    eff_excl = _effective_exclude_private(viewer, exclude_private)
    excl_local_priv = _exclude_local_private(viewer, exclude_private)
    msgs: list[dict[str, Any]] = []
    cb = _load_board()
    if cb is not None and callable(getattr(cb, "collect_board_snapshot", None)):
        try:
            snap = cb.collect_board_snapshot(root, message_limit=limit)
            msgs = list(snap.get("messages") or snap.get("recent_messages") or [])
        except Exception:  # noqa: BLE001
            msgs = []
    if not msgs:
        bdir = cns_config.resolve_repo_state_dir(root, ".cns-board", ".eos-board")
        msg_path = bdir / "messages.jsonl"
        txt = _spi_read_text(root, msg_path)
        if txt:
            for ln in txt.splitlines()[-limit:]:
                s = ln.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                    if isinstance(obj, dict):
                        msgs.append(obj)
                except ValueError:
                    continue

    if (eff_excl or viewer is not None) and msgs:
        st_mod = _load_streams_mod()
        if st_mod is not None and callable(getattr(st_mod, "filter_board_records_for_private", None)):
            try:
                msgs = list(st_mod.filter_board_records_for_private(root, msgs, viewer=viewer))
            except Exception:  # noqa: BLE001
                pass

    out: list[dict[str, Any]] = []
    hidden_re = _build_hidden_epic_re(hidden_epic_ids)
    for row in msgs:
        if not isinstance(row, dict):
            continue
        row_scope = _normalize_item_scope(
            raw_scope=row.get("scope_id"),
            raw_vis=row.get("visibility"),
            private_flag=bool(row.get("private")),
            default="public",
        )
        if not _viewer_allows_scope(viewer, row_scope, exclude_private=eff_excl):
            continue
        ep_ref = str(row.get("epic") or row.get("to_epic") or "").strip()
        if ep_ref and (ep_ref.upper() in hidden_epic_ids or _text_mentions_hidden(ep_ref, hidden_re)):
            continue
        raw_msg = str(row.get("message") or row.get("summary") or "")
        if _text_mentions_hidden(raw_msg, hidden_re) or _text_mentions_hidden(row.get("card"), hidden_re):
            continue
        if excl_local_priv and _is_private_path(raw_msg):
            continue
        ts_val = str(row.get("ts") or row.get("created_at") or "").strip()
        out.append(
            {
                "id": str(row.get("id") or "").strip(),
                "from_agent": _scrub_snippet(row.get("from_agent") or row.get("from") or "", max_len=48),
                "to": _scrub_snippet(row.get("to") or "", max_len=48),
                "kind": str(row.get("kind") or "note").strip().lower(),
                "priority": str(row.get("priority") or "normal").strip().lower(),
                "epic": ep_ref or None,
                "card": _scrub_snippet(row.get("card") or "", max_len=40) or None,
                "thread_id": str(row.get("thread_id") or row.get("reply_to") or row.get("id") or "").strip(),
                "message": _scrub_snippet(raw_msg, max_len=140),
                "ts": ts_val,
                "ts_epoch": _parse_ts_epoch(ts_val),
                "scope_id": row_scope,
            }
        )
    return out


def collect_active_workstreams(
    repo_root: Path | str,
    *,
    viewer: Any = None,
    exclude_private: bool = False,
    limit: int = DEFAULT_WORKSTREAM_LIMIT,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Return 5–10 active/recent sessions, epics, and board threads sorted by recency.

    Strictly enforces ``PRIV-06`` / ``ViewerContext`` isolation and scrubs
    secrets from all preview snippets.
    """
    root = _resolve_repo_root(repo_root)
    eff_excl = _effective_exclude_private(viewer, exclude_private)
    eff_limit = max(1, min(int(limit or DEFAULT_WORKSTREAM_LIMIT), 50))
    epics, hidden_epic_ids = _scan_epics_with_isolation(
        root, viewer=viewer, exclude_private=eff_excl, epic_mod=epic_mod
    )
    presence = _load_presence_records(root, hidden_epic_ids, viewer=viewer, exclude_private=eff_excl)
    ambient = _load_ambient_sessions(root, hidden_epic_ids, viewer=viewer, exclude_private=eff_excl)
    messages = _load_board_messages(root, hidden_epic_ids, viewer=viewer, exclude_private=eff_excl, limit=60)

    by_id: dict[str, dict[str, Any]] = {}
    epic_title_map: dict[str, str] = {e["id"].upper(): str(e.get("title") or e["id"]) for e in epics}
    session_dedup_key_to_wid: dict[tuple[str, str], str] = {}

    def _upsert_session(rec: dict[str, Any]) -> None:
        sid = rec["session_id"]
        ep_ref = str(rec.get("epic") or "").strip()
        ep_title = epic_title_map.get(ep_ref.upper(), "") if ep_ref else ""
        ident = _format_workstream_identity(rec, kind="session", epic_title=ep_title)
        dedup_chat = ident["chat_title"].strip().lower()
        wid = f"session:{sid}"
        if dedup_chat and ep_ref:
            dk = (ep_ref.upper(), dedup_chat)
            if dk in session_dedup_key_to_wid:
                wid = session_dedup_key_to_wid[dk]
            else:
                session_dedup_key_to_wid[dk] = wid
        existing = by_id.get(wid)
        preview_bits = [b for b in (rec.get("epic"), rec.get("card"), ident["headline"] if ident["headline"] != rec.get("agent") else "") if b]
        if not preview_bits and rec.get("owns_paths"):
            preview_bits.append(", ".join(rec["owns_paths"][:2]))
        preview = _scrub_snippet(" · ".join(preview_bits) or f"{rec.get('agent') or 'agent'} session", max_len=120)
        label = _scrub_snippet(ident["headline"], max_len=100)
        if existing is None:
            by_id[wid] = {
                "id": wid,
                "kind": "session",
                "label": label,
                "headline": ident["headline"],
                "chat_title": ident["chat_title"],
                "ide_client": ident["ide_client"],
                "runtime_kind": ident["runtime_kind"],
                "runtime_badge": ident["runtime_badge"],
                "swarm_active": ident["swarm_active"],
                "worker_count": ident["worker_count"],
                "pid": ident["pid"],
                "host": ident["host"],
                "worktree": ident["worktree"],
                "status": rec["status"] or ("active" if rec["is_active"] else "recent"),
                "is_active": bool(rec["is_active"]),
                "epic": rec.get("epic"),
                "epic_title": ep_title or None,
                "session_id": sid,
                "agent": rec.get("agent"),
                "tool": rec.get("tool"),
                "updated_at": rec.get("updated_at") or "",
                "updated_epoch": float(rec.get("updated_epoch") or 0.0),
                "preview": preview,
                "touched_paths": list(rec.get("owns_paths") or [])[:5],
                "scope_id": rec["scope_id"],
                "source": rec["source"],
                "recap_query": {"session": sid},
                "drilldown_ref": f"session:{sid}",
                "provenance": {
                    "epic_id": rec.get("epic"),
                    "epic_title": ep_title or None,
                    "workstream_id": wid,
                    "session_id": sid,
                    "target": f"epic:{ep_ref}" if ep_ref else f"session:{sid}",
                },
            }
        else:
            existing["is_active"] = existing["is_active"] or bool(rec["is_active"])
            existing["swarm_active"] = existing["swarm_active"] or ident["swarm_active"]
            existing["worker_count"] = max(int(existing.get("worker_count") or 0), ident["worker_count"])
            if float(rec.get("updated_epoch") or 0.0) > float(existing["updated_epoch"]):
                existing["updated_epoch"] = float(rec["updated_epoch"])
                existing["updated_at"] = rec.get("updated_at") or existing["updated_at"]
            merged_paths = list(dict.fromkeys([*existing["touched_paths"], *(rec.get("owns_paths") or [])]))
            existing["touched_paths"] = merged_paths[:5]
            if not existing.get("epic") and rec.get("epic"):
                existing["epic"] = rec["epic"]
                existing["epic_title"] = ep_title or None
                existing["provenance"]["epic_id"] = rec["epic"]
                existing["provenance"]["epic_title"] = ep_title or None
                existing["provenance"]["target"] = f"epic:{ep_ref}"
            if not existing.get("agent") and rec.get("agent"):
                existing["agent"] = rec["agent"]
            if not existing.get("tool") and rec.get("tool"):
                existing["tool"] = rec["tool"]
            if not existing.get("ide_client") and ident["ide_client"]:
                existing["ide_client"] = ident["ide_client"]
                existing["runtime_kind"] = ident["runtime_kind"]
                existing["runtime_badge"] = ident["runtime_badge"]
            if not existing.get("chat_title") and ident["chat_title"]:
                existing["chat_title"] = ident["chat_title"]
                existing["headline"] = ident["headline"]
                existing["label"] = label
            elif rec.get("title") and len(existing["label"]) < 10:
                existing["label"] = label
                existing["headline"] = ident["headline"]

    for rec in presence:
        _upsert_session(rec)
    for rec in ambient:
        _upsert_session(rec)

    for ep in epics:
        if ep["is_terminal"]:
            continue
        cards = _parse_cards_for_epic(root, ep, viewer=viewer, exclude_private=eff_excl)
        done_c = sum(1 for c in cards if c["status"] == "done")
        total_c = len(cards)
        active_c = [c for c in cards if c["status"] in _ACTIVE_CARD_STATUSES]
        blocked_c = [c for c in cards if c["status"] in _BLOCKED_CARD_STATUSES]
        touched = list(dict.fromkeys(p for c in (active_c or cards) for p in c["owns_paths"]))[:5]
        latest_ep = max([float(ep["updated_epoch"]), *(float(c["updated_epoch"]) for c in cards)], default=0.0)
        latest_ts = ep["updated_at"] or (
            datetime.fromtimestamp(latest_ep, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if latest_ep > 0 else ""
        )
        status = "blocked" if blocked_c and not active_c else ("active" if active_c else "recent")
        preview_head = f"{done_c}/{total_c} done" if total_c else ep["status"]
        preview_tail = active_c[0]["title"] if active_c else ep["goal_hint"]
        wid = f"epic:{ep['id']}"
        ep_is_active = bool(active_c or ep["status"] in ("active", "in_progress"))
        ep_ident = _format_workstream_identity(
            {"epic": ep["id"], "title": ep["title"], "is_active": ep_is_active, "is_sentinel": bool(ep.get("status") == "sentinel")},
            kind="epic",
            epic_title=ep["title"],
        )
        by_id[wid] = {
            "id": wid,
            "kind": "epic",
            "label": _scrub_snippet(ep_ident["headline"], max_len=100),
            "headline": ep_ident["headline"],
            "chat_title": "",
            "ide_client": "",
            "runtime_kind": ep_ident["runtime_kind"],
            "runtime_badge": ep_ident["runtime_badge"],
            "swarm_active": False,
            "worker_count": 0,
            "pid": None,
            "host": None,
            "worktree": None,
            "status": status,
            "is_active": ep_is_active,
            "epic": ep["id"],
            "epic_title": ep["title"],
            "session_id": None,
            "agent": active_c[0]["agent"] if active_c else None,
            "tool": None,
            "updated_at": latest_ts,
            "updated_epoch": latest_ep,
            "preview": _scrub_snippet(f"{preview_head} · {preview_tail}", max_len=120),
            "touched_paths": touched,
            "scope_id": ep["scope_id"],
            "source": "epic",
            "recap_query": {"epic": ep["id"]},
            "drilldown_ref": f"{ep['rel_dir']}/_cns/STATE.md",
            "provenance": {
                "epic_id": ep["id"],
                "epic_title": ep["title"],
                "workstream_id": wid,
                "session_id": None,
                "target": f"{ep['rel_dir']}/_cns/STATE.md",
            },
        }

    # Add recent board threads not already subsumed by an epic or session entry
    represented_epics = {str(w["epic"]).upper() for w in by_id.values() if w.get("epic")}
    thread_latest: dict[str, dict[str, Any]] = {}
    for msg in messages:
        ep_ref = msg.get("epic")
        if ep_ref and ep_ref.upper() in represented_epics:
            continue
        tkey = str(msg.get("thread_id") or ep_ref or msg.get("from_agent") or msg.get("id") or "").strip()
        if not tkey:
            continue
        prev = thread_latest.get(tkey)
        if prev is None or float(msg["ts_epoch"]) >= float(prev["ts_epoch"]):
            thread_latest[tkey] = msg

    for tkey, msg in thread_latest.items():
        wid = f"thread:{tkey}"
        label = _scrub_snippet(
            f"Thread {msg.get('epic') or msg.get('from_agent') or tkey[:18]}",
            max_len=60,
        )
        by_id[wid] = {
            "id": wid,
            "kind": "thread",
            "label": label,
            "headline": label,
            "chat_title": "",
            "ide_client": "",
            "runtime_kind": "thread",
            "runtime_badge": "Thread",
            "swarm_active": False,
            "worker_count": 0,
            "pid": None,
            "host": None,
            "worktree": None,
            "status": "recent",
            "is_active": False,
            "epic": msg.get("epic"),
            "epic_title": epic_title_map.get(str(msg.get("epic") or "").upper()) or None,
            "session_id": None,
            "agent": msg.get("from_agent") or None,
            "tool": None,
            "updated_at": msg.get("ts") or "",
            "updated_epoch": float(msg.get("ts_epoch") or 0.0),
            "preview": _scrub_snippet(msg.get("message") or msg.get("kind") or "board thread", max_len=120),
            "touched_paths": [],
            "scope_id": msg["scope_id"],
            "source": "board",
            "recap_query": {"workstream": wid},
            "drilldown_ref": f"board:thread::{tkey}",
            "provenance": {
                "epic_id": msg.get("epic"),
                "epic_title": epic_title_map.get(str(msg.get("epic") or "").upper()) or None,
                "workstream_id": wid,
                "session_id": None,
                "target": f"board:thread::{tkey}",
            },
        }

    ranked = sorted(
        by_id.values(),
        key=lambda item: (not item["is_active"], -float(item["updated_epoch"]), item["id"]),
    )
    selected = ranked[:eff_limit]
    for item in selected:
        item.pop("updated_epoch", None)

    digest = hashlib.sha256(
        json.dumps(
            [{"id": i["id"], "status": i["status"], "updated_at": i["updated_at"]} for i in selected],
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]
    return {
        "ok": True,
        "repo_root": str(root),
        "count": len(selected),
        "total_available": len(ranked),
        "limit": eff_limit,
        "workstreams": selected,
        "privacy_filtered": eff_excl,
        "viewer_clearance_hash": str(getattr(viewer, "viewer_clearance_hash", "") or ""),
        "digest": digest,
        "updated_at": _utc_now_iso(),
    }


def _empty_opaque_recap(
    root: Path,
    *,
    scope_type: str,
    scope_id: str,
    viewer: Any,
    exclude_private: bool,
    full: bool,
    max_lines: int,
) -> dict[str, Any]:
    """Return an identical opaque not-found recap (zero existence oracle for hidden private targets)."""
    eff_excl = _effective_exclude_private(viewer, exclude_private)
    sections = {
        "goal": {
            "title": SECTION_TITLES["goal"],
            "summary": "No matching recap target found in current scope.",
            "items": ["No matching recap target found in current scope."],
        },
        "key_decisions_and_settled_battles": {
            "title": SECTION_TITLES["key_decisions_and_settled_battles"],
            "items": ["None visible in current scope."],
            "records": [],
        },
        "open_questions_and_risks": {
            "title": SECTION_TITLES["open_questions_and_risks"],
            "items": ["None visible in current scope."],
            "records": [],
        },
        "artifacts_and_code_touched": {
            "title": SECTION_TITLES["artifacts_and_code_touched"],
            "items": ["None visible in current scope."],
            "paths": [],
            "receipts": [],
        },
        "current_frontier_and_next_move": {
            "title": SECTION_TITLES["current_frontier_and_next_move"],
            "items": ["Run `cns recap` to view active workstreams in permitted scope."],
            "active_cards": [],
            "ready_cards": [],
            "next_command": "cns recap",
        },
    }
    recap: dict[str, Any] = {
        "ok": True,
        "found": False,
        "not_found": True,
        "repo_root": str(root),
        "title": f"{scope_type}:{_scrub_snippet(scope_id, max_len=40)}",
        "scope_type": scope_type,
        "scope_id": _scrub_snippet(scope_id, max_len=80),
        "effective_scope": "public" if eff_excl else "all_permitted",
        "privacy_filtered": eff_excl,
        "exclude_private": bool(exclude_private),
        "viewer_clearance_hash": str(getattr(viewer, "viewer_clearance_hash", "") or ""),
        "full": bool(full),
        "max_lines": int(max_lines),
        "sections": sections,
        "drilldown_links": [{"label": "Repo Recap", "target": "cns recap", "kind": "command"}],
        "updated_at": _utc_now_iso(),
    }
    recap["markdown"] = format_human_recap_markdown(recap, full=full, max_lines=max_lines)
    recap["text"] = format_human_recap_text(recap, full=full, max_lines=max_lines)
    recap["line_count"] = _count_non_empty_lines(recap["markdown"])
    recap["text_line_count"] = _count_non_empty_lines(recap["text"])
    recap["digest"] = _recap_digest(recap)
    return recap


def _count_non_empty_lines(text: str) -> int:
    return sum(1 for ln in str(text or "").splitlines() if ln.strip())


def _recap_digest(recap: dict[str, Any]) -> str:
    payload = {
        "found": recap.get("found"),
        "scope_type": recap.get("scope_type"),
        "scope_id": recap.get("scope_id"),
        "effective_scope": recap.get("effective_scope"),
        "privacy_filtered": recap.get("privacy_filtered"),
        "viewer_clearance_hash": recap.get("viewer_clearance_hash"),
        "sections": recap.get("sections"),
        "drilldown_links": recap.get("drilldown_links"),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def build_human_recap(
    repo_root: Path | str,
    *,
    epic: str | None = None,
    session: str | None = None,
    workstream: str | None = None,
    full: bool = False,
    max_lines: int = DEFAULT_MAX_LINES,
    viewer: Any = None,
    exclude_private: bool = False,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Build a structured 5-section human recap with strict ``<=20``-line default budget.

    Supports whole-repo, ``session``, ``workstream``, and ``epic`` scopes (prioritized
    ``session`` > ``workstream`` > ``epic``) with fail-closed non-oracle ``PRIV-06`` /
    ``ViewerContext`` isolation enforced through :func:`evaluate_recap_and_brief_gate`.
    """
    root = _resolve_repo_root(repo_root)
    eff_excl = _effective_exclude_private(viewer, exclude_private)
    excl_local_priv = _exclude_local_private(viewer, exclude_private)
    eff_max_lines = max(6, min(int(max_lines or DEFAULT_MAX_LINES), 200))
    viewer_can_priv = (viewer is None) or bool(viewer.can_see("local_private"))

    req_epic = str(epic or "").strip()
    req_session = str(session or "").strip()
    req_ws = str(workstream or "").strip()

    epics, hidden_epic_ids = _scan_epics_with_isolation(
        root, viewer=viewer, exclude_private=eff_excl, epic_mod=epic_mod
    )
    hidden_re = _build_hidden_epic_re(hidden_epic_ids)
    presence = _load_presence_records(root, hidden_epic_ids, viewer=viewer, exclude_private=eff_excl)
    ambient = _load_ambient_sessions(root, hidden_epic_ids, viewer=viewer, exclude_private=eff_excl)
    board_msgs = _load_board_messages(root, hidden_epic_ids, viewer=viewer, exclude_private=eff_excl, limit=80)

    def _gate_check(
        *,
        target_is_private: bool,
        scope_matches: bool,
        target_scopes: Any = None,
    ) -> str:
        eff_can_see_target = viewer_can_priv
        if viewer is not None and target_scopes is not None:
            norm_scopes = {
                _normalize_item_scope(raw_scope=sc, default="public")
                for sc in target_scopes
                if sc
            }
            eff_can_see_target = all(bool(viewer.can_see(sc)) for sc in norm_scopes) if norm_scopes else True
        return evaluate_recap_and_brief_gate(
            viewer_can_see_private=eff_can_see_target,
            exclude_private=bool(exclude_private),
            target_is_private=target_is_private,
            scope_matches=scope_matches,
            has_critical_blast_radius=False,
            brief_has_context_and_options=True,
            custom_reply_available=True,
        )

    # Determine scope & filter targets (priority: req_session > req_ws > req_epic)
    scope_type = "repo"
    scope_id = root.name
    selected_epics: list[dict[str, Any]] = [e for e in epics if not e["is_terminal"]] or epics[:3]
    selected_sessions: list[dict[str, Any]] = []
    selected_thread_msgs: list[dict[str, Any]] = []
    title = f"{root.name} (repo recap)"
    gate_decision = _gate_check(target_is_private=False, scope_matches=True)

    if req_session:
        scope_type = "session"
        scope_id = req_session
        matched_sessions = [
            s for s in [*presence, *ambient]
            if s["session_id"].lower() == req_session.lower()
            or (s.get("agent") and str(s["agent"]).lower() == req_session.lower())
        ]
        # Also match cards claimed by this session_id
        session_epics: list[dict[str, Any]] = []
        for ep in epics:
            cards = _parse_cards_for_epic(root, ep, viewer=viewer, exclude_private=eff_excl)
            if any(str(c.get("session_id") or "").lower() == req_session.lower() for c in cards):
                session_epics.append(ep)
        for s in matched_sessions:
            ep_tok = str(s.get("epic") or "").strip().upper()
            if ep_tok:
                for ep in epics:
                    if ep["id"].upper() == ep_tok or ep["dir_name"].upper() == ep_tok:
                        if ep not in session_epics:
                            session_epics.append(ep)
        if not matched_sessions and not session_epics:
            _gate_check(target_is_private=False, scope_matches=False)
            return _empty_opaque_recap(
                root,
                scope_type=scope_type,
                scope_id=scope_id,
                viewer=viewer,
                exclude_private=exclude_private,
                full=full,
                max_lines=eff_max_lines,
            )
        sess_target_scopes = {
            _normalize_item_scope(raw_scope=s.get("scope_id"), default="public") for s in matched_sessions
        } | {
            _normalize_item_scope(raw_scope=e.get("scope_id"), default="public") for e in session_epics
        }
        target_priv = any(sc != "public" for sc in sess_target_scopes)
        scope_ok = all(
            _viewer_allows_scope(viewer, sc, exclude_private=eff_excl)
            for sc in sess_target_scopes
        )
        gate_decision = _gate_check(
            target_is_private=target_priv,
            scope_matches=scope_ok,
            target_scopes=sess_target_scopes,
        )
        if gate_decision != "allow_recap":
            return _empty_opaque_recap(
                root,
                scope_type=scope_type,
                scope_id=scope_id,
                viewer=viewer,
                exclude_private=exclude_private,
                full=full,
                max_lines=eff_max_lines,
            )
        selected_sessions = matched_sessions
        selected_epics = session_epics
        first_s = matched_sessions[0] if matched_sessions else {}
        first_ep_title = session_epics[0]["title"] if session_epics else ""
        s_ident = _format_workstream_identity(
            {
                **first_s,
                "session_id": first_s.get("session_id") or req_session,
                "epic": first_s.get("epic") or (session_epics[0]["id"] if session_epics else ""),
            },
            kind="session",
            epic_title=first_ep_title,
        )
        title = s_ident["headline"]
    elif req_ws:
        scope_type = "workstream"
        scope_id = req_ws
        low_ws = req_ws.lower()
        clean_ws = req_ws.split(":", 1)[1] if ":" in req_ws else req_ws
        low_clean = clean_ws.lower()
        ep_hit = next(
            (
                e for e in epics
                if e["id"].lower() in (low_ws, low_clean)
                or e["dir_name"].lower() in (low_ws, low_clean)
                or low_clean in e["title"].lower()
            ),
            None,
        )
        sess_hits = [
            s for s in [*presence, *ambient]
            if s["session_id"].lower() in (low_ws, low_clean)
            or (s.get("agent") and str(s["agent"]).lower() in (low_ws, low_clean))
            or (s.get("title") and low_clean in str(s["title"]).lower())
        ]
        thread_hits = [
            m for m in board_msgs
            if m["thread_id"].lower() in (low_ws, low_clean)
            or (m.get("epic") and str(m["epic"]).lower() in (low_ws, low_clean))
            or (m.get("from_agent") and str(m["from_agent"]).lower() in (low_ws, low_clean))
        ]
        if not ep_hit and not sess_hits and not thread_hits:
            target_is_hidden = _text_mentions_hidden(clean_ws, hidden_re) or clean_ws.upper() in hidden_epic_ids
            _gate_check(
                target_is_private=target_is_hidden,
                scope_matches=not target_is_hidden,
                target_scopes={"local_private"} if target_is_hidden else set(),
            )
            return _empty_opaque_recap(
                root,
                scope_type=scope_type,
                scope_id=scope_id,
                viewer=viewer,
                exclude_private=exclude_private,
                full=full,
                max_lines=eff_max_lines,
            )
        ws_target_scopes: set[str] = set()
        if ep_hit is not None:
            ws_target_scopes.add(_normalize_item_scope(raw_scope=ep_hit.get("scope_id"), default="public"))
        ws_target_scopes.update(_normalize_item_scope(raw_scope=s.get("scope_id"), default="public") for s in sess_hits)
        ws_target_scopes.update(_normalize_item_scope(raw_scope=m.get("scope_id"), default="public") for m in thread_hits)
        target_priv = any(sc != "public" for sc in ws_target_scopes)
        scope_ok = all(
            _viewer_allows_scope(viewer, sc, exclude_private=eff_excl)
            for sc in ws_target_scopes
        )
        gate_decision = _gate_check(
            target_is_private=target_priv,
            scope_matches=scope_ok,
            target_scopes=ws_target_scopes,
        )
        if gate_decision != "allow_recap":
            return _empty_opaque_recap(
                root,
                scope_type=scope_type,
                scope_id=scope_id,
                viewer=viewer,
                exclude_private=exclude_private,
                full=full,
                max_lines=eff_max_lines,
            )
        selected_epics = [ep_hit] if ep_hit else []
        selected_sessions = sess_hits
        selected_thread_msgs = thread_hits
        if ep_hit:
            title = f"{ep_hit['id']} — {ep_hit['title']}"
        elif sess_hits:
            title = f"Workstream {sess_hits[0].get('title') or sess_hits[0].get('agent') or clean_ws[:24]}"
        else:
            title = f"Thread {clean_ws[:24]}"
    elif req_epic:
        scope_type = "epic"
        scope_id = req_epic
        hit = next(
            (e for e in epics if e["id"].upper() == req_epic.upper() or e["dir_name"].upper() == req_epic.upper()),
            None,
        )
        if hit is None:
            target_is_hidden = req_epic.upper() in hidden_epic_ids
            _gate_check(
                target_is_private=target_is_hidden,
                scope_matches=False,
                target_scopes={"local_private"} if target_is_hidden else set(),
            )
            return _empty_opaque_recap(
                root,
                scope_type=scope_type,
                scope_id=scope_id,
                viewer=viewer,
                exclude_private=exclude_private,
                full=full,
                max_lines=eff_max_lines,
            )
        hit_scope = _normalize_item_scope(raw_scope=hit.get("scope_id"), default="public")
        target_priv = hit_scope != "public"
        scope_ok = _viewer_allows_scope(viewer, hit_scope, exclude_private=eff_excl)
        gate_decision = _gate_check(
            target_is_private=target_priv,
            scope_matches=scope_ok,
            target_scopes={hit_scope},
        )
        if gate_decision != "allow_recap":
            return _empty_opaque_recap(
                root,
                scope_type=scope_type,
                scope_id=scope_id,
                viewer=viewer,
                exclude_private=exclude_private,
                full=full,
                max_lines=eff_max_lines,
            )
        selected_epics = [hit]
        title = f"{hit['id']} — {hit['title']}"
        selected_sessions = [
            s for s in [*presence, *ambient]
            if str(s.get("epic") or "").upper() in (hit["id"].upper(), hit["dir_name"].upper())
        ]

    # Gather cards, decisions, risks, artifacts, frontier
    all_cards: list[dict[str, Any]] = []
    decision_records: list[dict[str, Any]] = []
    risk_records: list[dict[str, Any]] = []
    artifact_paths: list[str] = []
    receipts: list[dict[str, str]] = []
    drilldown_links: list[dict[str, str]] = []

    selected_epic_ids_upper = {e["id"].upper() for e in selected_epics}
    selected_thread_msg_ids = {str(m.get("id") or "") for m in selected_thread_msgs if m.get("id")}
    selected_thread_epics_upper = {str(m.get("epic") or "").strip().upper() for m in selected_thread_msgs if m.get("epic")}
    if selected_epics:
        for ep in selected_epics:
            cards = _parse_cards_for_epic(root, ep, viewer=viewer, exclude_private=eff_excl)
            if scope_type == "session":
                sess_cards = [c for c in cards if str(c.get("session_id") or "").lower() == req_session.lower()]
                if sess_cards:
                    cards = sess_cards
            all_cards.extend(cards)
            decision_records.extend(_parse_decisions_for_epic(root, ep, viewer=viewer))
            for c in cards:
                for nm in c["negative_memories"]:
                    decision_records.append(
                        {
                            "id": f"{c['id']}-rewind",
                            "epic": ep["id"],
                            "status": "rejected",
                            "summary": nm,
                            "why": "prior attempt rewound",
                            "ref": c["rel_path"],
                            "scope_id": c["scope_id"],
                        }
                    )
                for p in c["owns_paths"]:
                    if p not in artifact_paths:
                        artifact_paths.append(p)
                if c["evidence"]:
                    ev_clean = _scrub_snippet(c["evidence"][-1], max_len=80)
                    if not _text_mentions_hidden(ev_clean, hidden_re) and (not excl_local_priv or not _is_private_path(ev_clean)):
                        receipts.append({"card": c["id"], "epic": ep["id"], "evidence": ev_clean})
            state_rel = _rel_posix(root, ep["meta_dir"] / "STATE.md")
            if state_rel and (not excl_local_priv or not _is_private_path(state_rel)):
                drilldown_links.append({"label": f"{ep['id']} STATE", "target": state_rel, "kind": "state", "epic": ep["id"]})
            dec_rel = _rel_posix(root, ep["meta_dir"] / "DECISIONS.md")
            if dec_rel and (ep["meta_dir"] / "DECISIONS.md").is_file() and (not excl_local_priv or not _is_private_path(dec_rel)):
                drilldown_links.append({"label": f"{ep['id']} DECISIONS", "target": dec_rel, "kind": "decisions", "epic": ep["id"]})

    selected_card_ids_upper = {str(c.get("id") or "").upper() for c in all_cards if c.get("id")}

    # Private decision ledger (only when cleared, and strictly scoped to matched epic/session/thread; never fall back to INBOX)
    explicit_inbox_req = _is_generic_inbox_token(req_epic) if req_epic else (
        _is_generic_inbox_token(req_ws) if req_ws else False
    )
    ledger_decs = _parse_decision_ledger(root, viewer=viewer, exclude_private=eff_excl)
    for lrec in ledger_decs:
        lrec_ep = str(lrec.get("epic") or "").strip().upper()
        if not explicit_inbox_req and _is_generic_inbox_token(lrec_ep) and scope_type in ("epic", "workstream", "session"):
            continue
        if scope_type in ("epic", "workstream"):
            if not selected_epic_ids_upper or lrec_ep not in selected_epic_ids_upper:
                continue
        elif scope_type == "session":
            if selected_epic_ids_upper:
                if lrec_ep not in selected_epic_ids_upper:
                    continue
            else:
                continue
        decision_records.append(lrec)

    # Session owned paths
    for s in selected_sessions:
        for p in s.get("owns_paths") or []:
            if p not in artifact_paths and (not excl_local_priv or not _is_private_path(p)):
                artifact_paths.append(p)

    # Open Owner Attention (strictly scoped to matched epic/session/thread)
    attn_mod = _load_attention_mod()
    if attn_mod is not None and callable(getattr(attn_mod, "collect_owner_attention", None)):
        try:
            attn_snap = attn_mod.collect_owner_attention(
                root, viewer=viewer, exclude_private=eff_excl, epic_mod=epic_mod
            )
            for item in attn_snap.get("items") or []:
                item_id = str(item.get("id") or "").strip()
                item_ep = str(item.get("epic") or "").strip().upper()
                item_card = str(item.get("card") or "").strip().upper()
                if scope_type == "epic":
                    if not selected_epic_ids_upper or item_ep not in selected_epic_ids_upper:
                        continue
                elif scope_type == "session":
                    ep_match = bool(selected_epic_ids_upper and item_ep and item_ep in selected_epic_ids_upper)
                    card_match = bool(selected_card_ids_upper and item_card and item_card in selected_card_ids_upper)
                    if not (ep_match or card_match):
                        continue
                elif scope_type == "workstream":
                    if selected_epic_ids_upper:
                        if item_ep not in selected_epic_ids_upper:
                            continue
                    else:
                        msg_match = bool(item_id and item_id in selected_thread_msg_ids)
                        th_ep_match = bool(selected_thread_epics_upper and item_ep and item_ep in selected_thread_epics_upper)
                        if not (msg_match or th_ep_match):
                            continue
                risk_records.append(
                    {
                        "id": item_id or "attn",
                        "kind": str(item.get("category") or "attention"),
                        "severity": "high" if item.get("category") in ("action_approvals", "direct_mentions") else "medium",
                        "summary": _scrub_snippet(item.get("title") or item_id, max_len=100),
                        "ref": _scrub_snippet(str(item.get("nav_target") or f"attention:{item_id}"), max_len=100),
                    }
                )
        except Exception:  # noqa: BLE001
            pass

    # Add blocked / wait-human / P0-P1 open cards
    seen_risk_ids = {r["id"] for r in risk_records}
    for c in all_cards:
        if c["status"] in _TERMINAL_CARD_STATUSES:
            continue
        is_blocked = c["status"] in _BLOCKED_CARD_STATUSES
        is_high = c["severity"] in _HIGH_SEVERITIES or c["priority"] in _HIGH_SEVERITIES
        if (is_blocked or is_high) and c["id"] not in seen_risk_ids:
            seen_risk_ids.add(c["id"])
            risk_records.append(
                {
                    "id": c["id"],
                    "kind": "blocked" if is_blocked else "high_risk",
                    "severity": "high" if (is_blocked or c["severity"] in ("p0", "critical")) else "medium",
                    "summary": _scrub_snippet(f"[{c['status']}] {c['title']}", max_len=100),
                    "ref": c["rel_path"],
                }
            )

    # Filter out any item referencing a hidden private epic ID (escaped word-boundary regex for ALL IDs)
    def _mentions_hidden(text: Any) -> bool:
        return _text_mentions_hidden(text, hidden_re)

    # Deduplicate decisions preserving rejected/settled battles first when compact
    dedup_decs: list[dict[str, Any]] = []
    seen_dec_ids: set[str] = set()
    for d in decision_records:
        if d["id"] in seen_dec_ids:
            continue
        if _mentions_hidden(d.get("summary")) or _mentions_hidden(d.get("why")) or _mentions_hidden(d.get("epic")) or _mentions_hidden(d.get("ref")):
            continue
        if excl_local_priv and _is_private_path(d.get("ref")):
            continue
        seen_dec_ids.add(d["id"])
        dedup_decs.append(d)
    dec_rank = {"rejected": 0, "adopted": 1, "settled": 2, "open": 3}
    ordered_decs = sorted(dedup_decs, key=lambda d: (dec_rank.get(d["status"], 4), d["id"]))

    risk_records = [
        r for r in risk_records
        if not _mentions_hidden(r.get("summary")) and not _mentions_hidden(r.get("ref")) and (not excl_local_priv or not _is_private_path(r.get("ref")))
    ]

    # Compose Section 1: Goal
    if selected_epics:
        primary_ep = selected_epics[0]
        state_sum, _ = _parse_state_summary(root, primary_ep, viewer=viewer)
        done_n = sum(1 for c in all_cards if c["status"] == "done")
        total_n = len(all_cards)
        progress = f"{done_n}/{total_n} done" if total_n else primary_ep["status"]
        if len(selected_epics) == 1:
            goal_line = _scrub_snippet(f"{primary_ep['id']} ({progress}): {primary_ep['goal_hint']}", max_len=135)
        else:
            names = ", ".join(e["id"] for e in selected_epics[:3])
            extra = f" (+{len(selected_epics) - 3})" if len(selected_epics) > 3 else ""
            goal_line = _scrub_snippet(f"{len(selected_epics)} active epic(s): {names}{extra} ({progress})", max_len=135)
        goal_items = [goal_line]
        if state_sum and state_sum.lower() not in goal_line.lower():
            goal_items.append(state_sum)
    elif selected_sessions:
        s0 = selected_sessions[0]
        goal_line = _scrub_snippet(
            f"Session {s0.get('agent') or s0['session_id'][:16]} ({s0['status']}): {s0.get('title') or 'Active workstream'}",
            max_len=135,
        )
        goal_items = [goal_line]
    elif selected_thread_msgs:
        latest_t = max(selected_thread_msgs, key=lambda m: float(m.get("ts_epoch") or 0.0))
        goal_line = _scrub_snippet(f"Workstream {scope_id}: {latest_t.get('message') or 'Active board thread'}", max_len=135)
        goal_items = [goal_line]
        tid_val = str(latest_t.get("thread_id") or scope_id).strip()
        drilldown_links.append({"label": f"Thread {tid_val[:20]}", "target": f"board:thread::{tid_val}", "kind": "thread"})
    else:
        goal_line = _scrub_snippet(f"Workstream {scope_id}: Active workstream", max_len=135)
        goal_items = [goal_line]

    # Uniform hidden-epic, private-path, and secret scrubbing on goal_items & receipts
    goal_items = [
        _scrub_snippet(g, max_len=140)
        for g in goal_items
        if not _mentions_hidden(g) and (not excl_local_priv or not _is_private_path(g))
    ] or ["No visible goal summary in current scope."]
    receipts = [
        {
            "card": _scrub_snippet(rc["card"], max_len=48),
            "epic": _scrub_snippet(rc["epic"], max_len=48),
            "evidence": _scrub_snippet(rc["evidence"], max_len=80),
        }
        for rc in receipts
        if not _mentions_hidden(rc.get("card"))
        and not _mentions_hidden(rc.get("epic"))
        and not _mentions_hidden(rc.get("evidence"))
        and (not excl_local_priv or not _is_private_path(rc.get("evidence")))
    ]

    # Compose Section 2: Key Decisions & Settled Battles
    dec_items: list[str] = []
    for d in ordered_decs:
        tag = d["status"].upper()
        reason_part = f" — {d['why']}" if d.get("why") else ""
        dec_items.append(_scrub_snippet(f"[{tag}] {d['id']}: {d['summary']}{reason_part}", max_len=125))
    if not dec_items:
        dec_items = ["No recorded decisions or rewound attempts in this scope yet."]

    # Compose Section 3: Open Questions & Critical Risks
    risk_items: list[str] = []
    for r in risk_records:
        risk_items.append(_scrub_snippet(f"[{r['kind']}] {r['id']}: {r['summary']}", max_len=125))
    if not risk_items:
        risk_items = ["No open owner decisions, wait-human cards, or P0/P1 blockers."]

    # Compose Section 4: Specs, Artifacts & Swarms (ViewerContext-filtered & backward compatible)
    specs_written: list[dict[str, str]] = []
    seen_spec_paths: set[str] = set()
    for ep in selected_epics:
        ep_dir_path = Path(ep["path"]) if ep.get("path") else None
        ep_rel_dir = str(ep.get("rel_dir") or "").strip()
        if ep_rel_dir and not _mentions_hidden(ep_rel_dir) and (not excl_local_priv or not _is_private_path(ep_rel_dir)):
            ep_md_rel = f"{ep_rel_dir}/_cns/EPIC.md"
            if ep_md_rel not in seen_spec_paths:
                seen_spec_paths.add(ep_md_rel)
                specs_written.append(
                    {
                        "id": _scrub_snippet(ep["id"], max_len=48),
                        "title": _scrub_snippet(ep.get("title") or ep["id"], max_len=90),
                        "path": _scrub_snippet(ep_md_rel, max_len=160),
                        "epic": _scrub_snippet(ep["id"], max_len=48),
                        "kind": "epic",
                    }
                )
        if ep_dir_path is not None and ep_dir_path.is_dir():
            # Load sidecar/mount/privacy scope context once per epic for spec-file isolation
            _sp_scope_ctx: dict[str, Any] | None = None
            try:
                import cns_tree_index as _cti_rec  # noqa: PLC0415
                _sp_scope_ctx = _cti_rec._load_repo_scope_context(root.resolve())
            except Exception:  # noqa: BLE001
                _sp_scope_ctx = {"sidecar_ok": False, "mounts_ok": False, "policy_ok": False}
            ep_base_scope = _normalize_item_scope(raw_scope=ep.get("scope_id"), default="public")
            ep_base_priv = bool(ep.get("is_private") or ep_base_scope != "public")
            try:
                with os.scandir(str(ep_dir_path)) as it:
                    for ent in sorted(it, key=lambda e: e.name):
                        if not ent.name.lower().endswith(".md") or ent.name.startswith("."):
                            continue
                        if not ent.is_file(follow_symlinks=False):
                            continue
                        sp_path = Path(ent.path)
                        rel_sp = _rel_posix(root, sp_path)
                        if not rel_sp or rel_sp in seen_spec_paths:
                            continue
                        if _mentions_hidden(rel_sp) or (excl_local_priv and _is_private_path(rel_sp)):
                            continue
                        try:
                            import cns_tree_index as _cti_rec  # noqa: PLC0415
                            sfm, sfm_raw, _stitle, _sbody = _cti_rec._parse_frontmatter_and_head_with_raw(sp_path)
                            sp_scope, sp_priv = _cti_rec._infer_scope_and_privacy(
                                sfm, rel_sp, parent_private=ep_base_priv, parent_scope=ep_base_scope
                            )
                            sp_scope, sp_priv = _cti_rec._apply_scope_context(
                                sp_scope,
                                sp_priv,
                                rel_sp,
                                sp_path,
                                meta_raw=sfm_raw,
                                epic_root=ep_dir_path,
                                root_res=root.resolve(),
                                scope_ctx=_sp_scope_ctx,
                            )
                        except Exception:  # noqa: BLE001
                            continue
                        if sp_scope in ("__scope_conflict__", "__cns_scope_conflict__"):
                            continue
                        if excl_local_priv and sp_scope == "local_private":
                            continue
                        if eff_excl and sp_scope != "public":
                            continue
                        if viewer is not None and not viewer.can_see(sp_scope):
                            continue
                        seen_spec_paths.add(rel_sp)
                        specs_written.append(
                            {
                                "id": _scrub_snippet(Path(ent.name).stem, max_len=60),
                                "title": _scrub_snippet(ent.name, max_len=90),
                                "path": _scrub_snippet(rel_sp, max_len=160),
                                "epic": _scrub_snippet(ep["id"], max_len=48),
                                "kind": "spec",
                            }
                        )
                        if len(specs_written) >= 30:
                            break
            except OSError:
                pass

    structured_artifacts: list[dict[str, str]] = []
    seen_art_paths: set[str] = set()
    for p in artifact_paths:
        if p in seen_art_paths or _mentions_hidden(p) or (excl_local_priv and _is_private_path(p)):
            continue
        seen_art_paths.add(p)
        art_kind = "handbook" if "handbook" in p.lower() else ("evidence" if "evidence" in p.lower() else "code")
        structured_artifacts.append(
            {
                "label": _scrub_snippet(Path(p).name or p, max_len=80),
                "path": _scrub_snippet(p, max_len=160),
                "epic": _scrub_snippet(selected_epics[0]["id"], max_len=48) if selected_epics else "",
                "kind": art_kind,
            }
        )
    for rc in receipts:
        rc_lbl = f"{rc['card']} ({rc['evidence']})"
        structured_artifacts.append(
            {
                "label": _scrub_snippet(rc_lbl, max_len=100),
                "path": _scrub_snippet(rc["evidence"], max_len=160),
                "epic": _scrub_snippet(rc["epic"], max_len=48),
                "kind": "receipt",
            }
        )

    epic_title_lookup = {e["id"].upper(): str(e.get("title") or e["id"]) for e in selected_epics}
    swarms_records: list[dict[str, Any]] = []
    seen_swarm_ids: set[str] = set()
    for s in selected_sessions:
        s_sid = str(s.get("session_id") or "").strip()
        if not s_sid or s_sid in seen_swarm_ids:
            continue
        seen_swarm_ids.add(s_sid)
        s_ep = str(s.get("epic") or "").strip()
        s_ident = _format_workstream_identity(s, kind="session", epic_title=epic_title_lookup.get(s_ep.upper(), ""))
        swarms_records.append(
            {
                "session_id": s_sid,
                "headline": s_ident["headline"],
                "chat_title": s_ident["chat_title"],
                "runtime_badge": s_ident["runtime_badge"],
                "runtime_kind": s_ident["runtime_kind"],
                "ide_client": s_ident["ide_client"],
                "swarm_active": s_ident["swarm_active"],
                "worker_count": s_ident["worker_count"],
                "status": str(s.get("status") or "active"),
                "epic": s_ep or None,
                "agent": s.get("agent"),
            }
        )

    commit_summary: dict[str, Any] = {
        "paths_count": len(artifact_paths),
        "specs_count": len(specs_written),
        "artifacts_count": len(structured_artifacts),
        "swarms_count": len(swarms_records),
        "commits": [],
    }

    artifact_items: list[str] = []
    if specs_written:
        spec_names = ", ".join(s["id"] for s in (specs_written if full else specs_written[:3]))
        extra_sp = f" (+{len(specs_written) - 3} more)" if (not full and len(specs_written) > 3) else ""
        artifact_items.append(_scrub_snippet(f"Specs: {spec_names}{extra_sp}", max_len=125))
    if artifact_paths:
        shown_paths = artifact_paths if full else artifact_paths[:6]
        if full:
            artifact_items.extend(shown_paths)
        else:
            head = ", ".join(shown_paths[:3])
            extra = f" (+{len(artifact_paths) - 3} more)" if len(artifact_paths) > 3 else ""
            artifact_items.append(_scrub_snippet(f"Paths: {head}{extra}", max_len=125))
    if swarms_records:
        sw0 = swarms_records[0]
        artifact_items.append(
            _scrub_snippet(
                f"Swarms: {len(swarms_records)} active/recent ({sw0['headline']} [{sw0['runtime_badge']}])",
                max_len=125,
            )
        )
    if receipts:
        rc = receipts[-1]
        artifact_items.append(_scrub_snippet(f"Latest receipt: {rc['card']} ({rc['evidence']})", max_len=125))
    if not artifact_items:
        artifact_items = ["No owned paths or verified receipts recorded yet."]

    # Compose Section 5: Current Frontier / Exact Next Move
    active_cards = [c for c in all_cards if c["status"] in _ACTIVE_CARD_STATUSES]
    done_ids = {c["id"] for c in all_cards if c["status"] == "done"}
    ready_cards = [
        c for c in all_cards
        if c["status"] == "todo" and all(dep in done_ids for dep in c["depends_on"])
    ]
    frontier_items: list[str] = []
    next_cmd = "cns attention" if risk_records else "cns status"
    if active_cards:
        c0 = active_cards[0]
        cap_active = len(active_cards) if full else 3
        for cx in active_cards[:cap_active]:
            who = f" ({cx['agent']})" if cx.get("agent") else ""
            frontier_items.append(_scrub_snippet(f"In progress: {cx['id']} — {cx['title']}{who}", max_len=125))
        next_cmd = f"cns brief {c0['id']} --epic {c0['epic']}"
    if ready_cards:
        cap_ready = len(ready_cards) if full else 2
        for rx in ready_cards[:cap_ready]:
            frontier_items.append(_scrub_snippet(f"Next ready: {rx['id']} — {rx['title']}", max_len=125))
        if not active_cards:
            next_cmd = f"cns claim {ready_cards[0]['id']} --epic {ready_cards[0]['epic']} --agent <you>"
    if not frontier_items:
        if risk_records:
            frontier_items.append(_scrub_snippet(f"Resolve top blocker: {risk_records[0]['id']}", max_len=125))
            next_cmd = f"cns attention --resolve {risk_records[0]['id']}"
        else:
            frontier_items.append("All visible cards complete or idle; run `cns status` for details.")

    # Uniform hidden-epic, private-path, and secret scrubbing on frontier_items
    frontier_items = [
        _scrub_snippet(f, max_len=125)
        for f in frontier_items
        if not _mentions_hidden(f) and (not excl_local_priv or not _is_private_path(f))
    ] or ["All visible cards complete or idle; run `cns status` for details."]

    # Add compact drill-down links for top card / attention / board
    if active_cards:
        drilldown_links.append({"label": f"Card {active_cards[0]['id']}", "target": active_cards[0]["rel_path"], "kind": "card", "epic": active_cards[0]["epic"]})
    elif ready_cards:
        drilldown_links.append({"label": f"Card {ready_cards[0]['id']}", "target": ready_cards[0]["rel_path"], "kind": "card", "epic": ready_cards[0]["epic"]})
    if risk_records:
        drilldown_links.append({"label": "Owner Attention", "target": "cns attention", "kind": "attention"})
    drilldown_links.append({"label": "Next", "target": next_cmd, "kind": "command"})

    # Deduplicate and uniformly scrub/filter drill-down links
    dedup_links: list[dict[str, str]] = []
    seen_targets: set[str] = set()
    for lnk in drilldown_links:
        raw_lbl = str(lnk.get("label") or "")
        raw_t = str(lnk.get("target") or "")
        if not raw_t:
            continue
        if _mentions_hidden(raw_lbl) or _mentions_hidden(raw_t):
            continue
        if excl_local_priv and (_is_private_path(raw_lbl) or _is_private_path(raw_t)):
            continue
        lbl = _scrub_snippet(raw_lbl, max_len=60)
        t = _scrub_snippet(raw_t, max_len=120)
        if not t or t in seen_targets:
            continue
        seen_targets.add(t)
        entry: dict[str, str] = {"label": lbl, "target": t, "kind": str(lnk.get("kind") or "ref")}
        raw_ep = str(lnk.get("epic") or "").strip()
        if raw_ep and not _mentions_hidden(raw_ep):
            entry["epic"] = _scrub_snippet(raw_ep, max_len=60)
        dedup_links.append(entry)

    # Determine effective privacy scope label
    all_scopes = {e["scope_id"] for e in selected_epics} | {s["scope_id"] for s in selected_sessions}
    if "local_private" in all_scopes:
        eff_scope = "local_private"
    elif "repo_private" in all_scopes:
        eff_scope = "repo_private"
    else:
        eff_scope = "public"

    # Build clickable frontier card records & top-level identity/provenance metadata
    frontier_card_records: list[dict[str, str]] = [
        {
            "id": _scrub_snippet(c["id"], max_len=48),
            "title": _scrub_snippet(c["title"], max_len=90),
            "status": _scrub_snippet(c["status"], max_len=32),
            "epic": _scrub_snippet(c["epic"], max_len=48),
            "path": _scrub_snippet(c["rel_path"], max_len=160),
        }
        for c in [*active_cards, *ready_cards]
        if not _mentions_hidden(c.get("epic")) and not _mentions_hidden(c.get("rel_path"))
    ]
    primary_ep_obj = selected_epics[0] if selected_epics else None
    primary_sess_obj = selected_sessions[0] if selected_sessions else None
    if primary_sess_obj is not None:
        top_ident = _format_workstream_identity(
            primary_sess_obj,
            kind="session",
            epic_title=(primary_ep_obj["title"] if primary_ep_obj else ""),
        )
    elif primary_ep_obj is not None:
        top_ident = _format_workstream_identity(
            {
                "epic": primary_ep_obj["id"],
                "title": primary_ep_obj["title"],
                "is_active": bool(active_cards or primary_ep_obj["status"] in ("active", "in_progress")),
            },
            kind="epic",
            epic_title=primary_ep_obj["title"],
        )
    else:
        top_ident = _format_workstream_identity(
            {"title": title, "session_id": scope_id if scope_type == "session" else ""},
            kind="session" if scope_type == "session" else "idle_epic",
        )
    provenance_meta: dict[str, Any] = {
        "epic_id": primary_ep_obj["id"] if primary_ep_obj else None,
        "epic_title": primary_ep_obj["title"] if primary_ep_obj else None,
        "workstream_id": f"{scope_type}:{scope_id}",
        "session_id": primary_sess_obj["session_id"] if primary_sess_obj else (scope_id if scope_type == "session" else None),
        "target": (
            f"{primary_ep_obj['rel_dir']}/_cns/STATE.md"
            if primary_ep_obj and primary_ep_obj.get("rel_dir")
            else (f"session:{primary_sess_obj['session_id']}" if primary_sess_obj else f"{scope_type}:{scope_id}")
        ),
    }

    sec4_dict: dict[str, Any] = {
        "title": SECTION_TITLES["artifacts_and_code_touched"],
        "items": artifact_items,
        "paths": artifact_paths if full else artifact_paths[:10],
        "receipts": receipts if full else receipts[-5:],
        "specs_written": specs_written if full else specs_written[:10],
        "artifacts": structured_artifacts if full else structured_artifacts[:12],
        "swarms": swarms_records if full else swarms_records[:10],
        "commit_summary": commit_summary,
    }
    sections: dict[str, dict[str, Any]] = {
        "goal": {
            "title": SECTION_TITLES["goal"],
            "summary": goal_line,
            "items": goal_items,
            "epic_id": primary_ep_obj["id"] if primary_ep_obj else None,
        },
        "key_decisions_and_settled_battles": {
            "title": SECTION_TITLES["key_decisions_and_settled_battles"],
            "items": dec_items,
            "records": ordered_decs if full else ordered_decs[:6],
        },
        "open_questions_and_risks": {
            "title": SECTION_TITLES["open_questions_and_risks"],
            "items": risk_items,
            "records": risk_records if full else risk_records[:6],
        },
        "artifacts_and_code_touched": sec4_dict,
        "current_frontier_and_next_move": {
            "title": SECTION_TITLES["current_frontier_and_next_move"],
            "items": frontier_items,
            "active_cards": [c["id"] for c in active_cards],
            "ready_cards": [c["id"] for c in ready_cards],
            "card_records": frontier_card_records if full else frontier_card_records[:8],
            "next_command": next_cmd,
        },
    }

    recap: dict[str, Any] = {
        "ok": True,
        "found": True,
        "not_found": False,
        "repo_root": str(root),
        "title": _scrub_snippet(title, max_len=120),
        "headline": top_ident["headline"],
        "chat_title": top_ident["chat_title"],
        "ide_client": top_ident["ide_client"],
        "runtime_kind": top_ident["runtime_kind"],
        "runtime_badge": top_ident["runtime_badge"],
        "swarm_active": top_ident["swarm_active"],
        "worker_count": top_ident["worker_count"],
        "session_id": provenance_meta["session_id"],
        "provenance": provenance_meta,
        "specs_artifacts_swarms": dict(sec4_dict),
        "scope_type": scope_type,
        "scope_id": _scrub_snippet(scope_id, max_len=80),
        "effective_scope": eff_scope,
        "privacy_filtered": eff_excl,
        "exclude_private": bool(exclude_private),
        "gate_decision": gate_decision,
        "viewer_clearance_hash": str(getattr(viewer, "viewer_clearance_hash", "") or ""),
        "full": bool(full),
        "max_lines": eff_max_lines,
        "sections": sections,
        "drilldown_links": dedup_links,
        "updated_at": _utc_now_iso(),
    }
    recap["markdown"] = format_human_recap_markdown(recap, full=full, max_lines=eff_max_lines)
    recap["text"] = format_human_recap_text(recap, full=full, max_lines=eff_max_lines)
    recap["line_count"] = _count_non_empty_lines(recap["markdown"])
    recap["text_line_count"] = _count_non_empty_lines(recap["text"])
    recap["digest"] = _recap_digest(recap)
    return recap


def _render_recap_lines(
    recap: dict[str, Any],
    *,
    markdown: bool,
    full: bool | None = None,
    max_lines: int | None = None,
) -> list[str]:
    eff_full = bool(recap.get("full", False) if full is None else full)
    eff_max = max(6, int(recap.get("max_lines", DEFAULT_MAX_LINES) if max_lines is None else max_lines))
    sections = recap.get("sections") or {}
    links = recap.get("drilldown_links") or []
    title = _scrub_snippet(recap.get("title") or "SwarmCNS Recap", max_len=90)
    header = f"# Recap: {title}" if markdown else f"SwarmCNS Recap — {title}"

    if eff_full:
        lines: list[str] = [header]
        for idx, key in enumerate(RECAP_SECTIONS, start=1):
            sec = sections.get(key) or {}
            stitle = sec.get("title") or SECTION_TITLES[key]
            lines.append(f"## {idx}. {stitle}" if markdown else f"{idx}. {stitle}:")
            for item in sec.get("items") or ["None."]:
                lines.append(f"- {_scrub_snippet(item, max_len=240)}")
        if links:
            lines.append("## Drill-down" if markdown else "Drill-down:")
            for lnk in links:
                lbl_s = _scrub_snippet(lnk.get("label") or "ref", max_len=60)
                tgt_s = _scrub_snippet(lnk.get("target") or "", max_len=160)
                lines.append(f"- {lbl_s}: `{tgt_s}`" if markdown else f"  - {lbl_s}: {tgt_s}")
        return lines

    # Compact budget: strictly <= eff_max non-empty lines while keeping all 5 sections.
    # Allocate fixed overhead: 1 header + 5 section headers (+ 1 footer if room)
    has_footer = bool(links) and eff_max >= 12
    overhead = 1 + len(RECAP_SECTIONS) + (1 if has_footer else 0)
    remaining = max(0, eff_max - overhead)
    # Give every section at least 1 bullet when budget allows; distribute extras to decisions/risks/frontier
    alloc: dict[str, int] = {k: 0 for k in RECAP_SECTIONS}
    for k in RECAP_SECTIONS:
        if remaining <= 0:
            break
        alloc[k] = 1
        remaining -= 1
    priority_order = (
        "key_decisions_and_settled_battles",
        "open_questions_and_risks",
        "current_frontier_and_next_move",
        "artifacts_and_code_touched",
        "goal",
    )
    for k in priority_order:
        if remaining <= 0:
            break
        avail = len((sections.get(k) or {}).get("items") or [])
        if avail > alloc[k]:
            alloc[k] += 1
            remaining -= 1
    # Second pass if still room and items exist
    for k in priority_order:
        while remaining > 0 and len((sections.get(k) or {}).get("items") or []) > alloc[k]:
            alloc[k] += 1
            remaining -= 1

    lines = [header]
    for idx, key in enumerate(RECAP_SECTIONS, start=1):
        sec = sections.get(key) or {}
        stitle = sec.get("title") or SECTION_TITLES[key]
        items = list(sec.get("items") or ["None."])
        n = alloc[key]
        if n == 0:
            inline = _scrub_snippet(items[0], max_len=85) if items else "None."
            lines.append(f"**{idx}. {stitle}:** {inline}" if markdown else f"{idx}. {stitle}: {inline}")
            continue
        lines.append(f"## {idx}. {stitle}" if markdown else f"{idx}. {stitle}:")
        shown = items[:n]
        hidden = len(items) - len(shown)
        for bi, item in enumerate(shown):
            suffix = f" (+{hidden} more; --full)" if (bi == len(shown) - 1 and hidden > 0) else ""
            cap = max(40, 120 - len(suffix))
            lines.append(f"- {_scrub_snippet(item, max_len=cap)}{suffix}")
    if has_footer:
        parts: list[str] = []
        used = len("Drill-down: ")
        for lnk in links[:3]:
            lbl = _scrub_snippet(lnk.get("label") or "ref", max_len=28)
            tgt = _scrub_snippet(lnk.get("target") or "", max_len=56)
            if not tgt:
                continue
            seg = f"{lbl}: `{tgt}`" if markdown else f"{lbl}: {tgt}"
            sep = " | " if parts else ""
            if used + len(sep) + len(seg) > 155 and parts:
                break
            parts.append(seg)
            used += len(sep) + len(seg)
        if parts:
            lines.append("Drill-down: " + " | ".join(parts))
    return lines[:eff_max]


def format_human_recap_markdown(
    recap: dict[str, Any],
    *,
    full: bool | None = None,
    max_lines: int | None = None,
) -> str:
    """Render a recap dict as scannable Markdown (strictly ``<=20`` non-empty lines by default)."""
    return "\n".join(_render_recap_lines(recap, markdown=True, full=full, max_lines=max_lines))


def format_human_recap_text(
    recap: dict[str, Any],
    *,
    full: bool | None = None,
    max_lines: int | None = None,
) -> str:
    """Render a recap dict as plain CLI text (strictly ``<=20`` non-empty lines by default)."""
    return "\n".join(_render_recap_lines(recap, markdown=False, full=full, max_lines=max_lines))


def register_recap_subparser(subparsers: Any) -> Any:
    """Register the ``cns recap`` CLI subcommand on an argparse subparsers object."""
    p = subparsers.add_parser(
        "recap",
        help="show a <=20-line 5-section human context recap for the repo, an epic, or a session",
    )
    p.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p.add_argument("--epic", default=None, help="recap a specific epic ID")
    p.add_argument("--session", default=None, help="recap a specific session ID or agent")
    p.add_argument("--workstream", default=None, help="recap a specific workstream ID or name")
    p.add_argument("--full", action="store_true", help="expand full details beyond the 20-line default budget")
    p.add_argument("--lines", type=int, default=DEFAULT_MAX_LINES, help="maximum non-empty lines for compact output (default 20)")
    p.add_argument("--exclude-private", dest="exclude_private", action="store_true", help="exclude local_private epics, sessions, and decisions")
    p.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    return p


def cmd_recap(args: Any, epic_mod: Any | None = None) -> int:
    """Execute ``cns recap`` CLI command."""
    import sys

    raw_lines = getattr(args, "lines", DEFAULT_MAX_LINES)
    try:
        lines_val = int(DEFAULT_MAX_LINES if raw_lines is None else raw_lines)
    except (TypeError, ValueError):
        print("ERR: --lines must be a positive integer", file=sys.stderr)
        return 1
    if lines_val <= 0:
        print("ERR: --lines must be >= 1", file=sys.stderr)
        return 1
    eff_lines = max(6, min(lines_val, 200))

    raw_repo = getattr(args, "repo", None)
    em = _load_epic_mod(epic_mod)
    if raw_repo is not None:
        repo_cand = Path(raw_repo).expanduser()
        if not repo_cand.exists() or not repo_cand.is_dir():
            print(f"ERR: --repo path does not exist or is not a directory: {raw_repo}", file=sys.stderr)
            return 1
        repo_root = repo_cand.resolve()
    elif em is not None and hasattr(em, "_resolve_cli_repo_root"):
        repo_root = em._resolve_cli_repo_root(None)
    else:
        repo_root = Path.cwd().resolve()

    recap = build_human_recap(
        repo_root,
        epic=getattr(args, "epic", None),
        session=getattr(args, "session", None),
        workstream=getattr(args, "workstream", None),
        full=bool(getattr(args, "full", False)),
        max_lines=eff_lines,
        exclude_private=bool(getattr(args, "exclude_private", False)),
        epic_mod=em,
    )
    if bool(getattr(args, "as_json", False)):
        print(json.dumps(recap, indent=2))
    else:
        print(recap["text"])
    return 0


__all__ = [
    "DEFAULT_MAX_LINES",
    "DEFAULT_WORKSTREAM_LIMIT",
    "RECAP_AND_BRIEF_GATE_DECISIONS",
    "RECAP_SECTIONS",
    "SECTION_TITLES",
    "build_human_recap",
    "cmd_recap",
    "collect_active_workstreams",
    "evaluate_recap_and_brief_gate",
    "format_human_recap_markdown",
    "format_human_recap_text",
    "register_recap_subparser",
]
