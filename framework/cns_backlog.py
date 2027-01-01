"""Atomic cross-epic card promotion and backlog reconciliation for EOS.

Pure Python 3.9+ stdlib + PyYAML (via ``cns_config``) + sibling EOS modules.
Zero network imports, zero ``shell=True``, and NEVER nests ``epic_lock`` with
``board_lock``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from _atomic import atomic_write_text
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import atomic_write_text

try:
    import cns_board
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_board

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config

try:
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_privacy

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security

try:
    import cns_followon
except ImportError:  # pragma: no cover - optional sibling fallback
    try:
        from . import cns_followon  # type: ignore[no-redef]
    except ImportError:
        cns_followon = None  # type: ignore[assignment]

try:
    import cns_decisions
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_decisions  # type: ignore[no-redef]


BACKLOG_PROMOTION_GATE_VERDICTS: tuple[str, ...] = (
    "ok",
    "error_unclosed_promoted_source",
    "error_mismatched_promotion_link",
    "error_stale_watchlist_reference",
    "warn_shipped_backlog_overlap",
)

_PROMOTABLE_STATUSES: frozenset[str] = frozenset({"deferred", "todo"})
_PROMOTABLE_ACTIVE_STATUSES: frozenset[str] = frozenset({"deferred", "todo", "in_progress", "blocked"})
PROMOTED_LEDGER_FILENAME = "promoted_ledger.jsonl"
_PROMOTED_LEDGER_REQUIRED_FIELDS: tuple[str, ...] = (
    "source_epic",
    "source_id",
    "dest_epic",
    "dest_id",
    "promoted_at",
    "source_status",
    "source_sha256",
    "title",
    "note",
)

_IDE_ID_RE = re.compile(r"\b(IDE-\d+(?:-[A-Za-z0-9]+)?)\b")
_PRIVATE_REF_TOKEN_RE = re.compile(r"^private-ref:[0-9a-f]{8}$")


def _safe_card_display(ep: Any, card: Any) -> str:
    """Return stable display path or ``ObjRef.uri`` fallback for non-POSIX (``sqlite_local``) cards."""
    c_path = getattr(card, "path", None)
    if c_path is not None:
        return str(ep.display(c_path))
    c_ref = getattr(card, "ref", None)
    if c_ref is not None and getattr(c_ref, "uri", None):
        return str(c_ref.uri)
    return f"{getattr(ep, 'name', 'EPIC')}/{getattr(card, 'id', 'CARD')}"


def _scope_narrows(src_scope: str, dst_scope: str) -> bool:
    """Return True when ``dst_scope`` is strictly narrower than or incomparable with ``src_scope`` in ``ScopeLattice``."""
    try:
        import cns_storage as _cs_lat
    except ImportError:  # pragma: no cover
        from . import cns_storage as _cs_lat  # type: ignore[no-redef]
    s_norm = _cs_lat.normalize_scope_id("local_private" if src_scope == "_scope_conflict" else src_scope)
    d_norm = _cs_lat.normalize_scope_id("local_private" if dst_scope == "_scope_conflict" else dst_scope)
    return not _cs_lat.DEFAULT_SCOPE_LATTICE.leq(d_norm, s_norm)


def _epic_has_active_split_journal(repo_root: Path, ep_obj: Any) -> bool:
    """Return True if ``ep_obj`` carries an active/unreadable ``.splitting_to.json`` lock."""
    try:
        import cns_storage as _cs_sp
    except ImportError:  # pragma: no cover
        from . import cns_storage as _cs_sp  # type: ignore[no-redef]
    try:
        reg = _cs_sp.StoreRegistry.for_repo(repo_root)
        mid = reg.mount_for_epic(str(ep_obj.name)) or _cs_sp.DEFAULT_MOUNT
        if not reg.has_mount(mid):
            return False
        m_reg = reg.get_mount(mid)
        store = m_reg.provider
        backend_id = store.capabilities().backend_id
        viewer = _cs_sp.ViewerContext.create(
            "cns_backlog_split_check",
            visible=frozenset(_cs_sp.CORE_SCOPE_TIERS) | {m_reg.default_scope},
        )
        prefixes: list[str] = [f"specs/{ep_obj.name}"]
        try:
            ep_res = Path(ep_obj.root).expanduser().resolve()
            if m_reg.root_path is not None and ep_res.is_relative_to(Path(m_reg.root_path).expanduser().resolve()):
                rel_p = ep_res.relative_to(Path(m_reg.root_path).expanduser().resolve()).as_posix().strip("/")
                if rel_p and rel_p not in prefixes:
                    prefixes.insert(0, rel_p)
            elif ep_res.is_relative_to(repo_root.expanduser().resolve()):
                rel_p = ep_res.relative_to(repo_root.expanduser().resolve()).as_posix().strip("/")
                if rel_p and rel_p not in prefixes:
                    prefixes.insert(0, rel_p)
        except Exception:
            pass
        for pfx in prefixes:
            for mdir in ("_cns", "_eos"):
                key = f"{pfx}/{mdir}/.splitting_to.json" if pfx else f"{mdir}/.splitting_to.json"
                try:
                    res = store.read(_cs_sp.ObjRef(backend_id, mid, key), viewer=viewer)
                except _cs_sp.ArtifactNotFoundError:
                    continue
                except Exception:
                    return True
                if not isinstance(res, _cs_sp.Readable):
                    return True
                doc = json.loads(res.as_text())
                if not isinstance(doc, dict):
                    return True
                st = str(doc.get("state") or "").strip().lower()
                if doc.get("read_only") is True or st in ("splitting", "quiesced"):
                    return True
    except Exception:
        return True
    return False
_CARD_REF_IN_PROSE_RE = re.compile(r"\b(?:EPIC_\d+_[A-Z0-9]{3}/)?(IDE-\d+(?:-[A-Za-z0-9]+)?)\b")
_WORD_RE = re.compile(r"[a-z0-9]{4,}")

_GENERIC_TAGS: frozenset[str] = frozenset({
    "idea",
    "viral",
    "next-release",
    "eos",
    "cns",
    "swarmcns",
    "ux",
    "ui",
    "api",
    "cli",
    "docs",
    "living-docs",
    "runbook",
    "runbooks",
    "testing",
    "test",
    "tests",
    "qa",
    "e2e",
    "chrome-qa",
    "showcase",
    "showcase-deck",
    "ci",
    "ci-verification",
    "formal-verification",
    "lean",
    "lean4",
    "tla",
    "tla-plus",
    "module",
    "rules",
    "dashboard",
    "admin",
    "admin-ui",
    "admin-mcp",
    "admin-knowledge",
    "admin-reports",
    "frontend",
    "backend",
    "database",
    "db",
    "sql",
    "postgres",
    "pg18",
    "migration",
    "migrations",
    "rls",
    "force-rls",
    "gdpr",
    "privacy",
    "compliance",
    "reducer",
    "state",
    "parity",
    "security",
    "auth",
    "rbac",
    "audit",
    "mcp",
    "github",
    "plugins",
    "integration",
    "integrations",
    "worktree",
    "verification",
    "skeptic",
    "governance",
    "concurrency",
    "coordination",
    "onboarding",
    "metaswarm",
    "growth",
    "community",
    "ai",
    "agent",
    "agents",
    "multi-agent",
    "worker",
    "neon-worker",
    "hygiene",
    "i18n",
    "visual-qa",
    "verifier",
    "formal-gate",
    "handbook",
    "cookbook",
    "assistant-knowledge",
    "changelog",
    "wave",
    "phase",
    "stage",
    "sprint",
    "hardening",
    "polish",
    "cleanup",
    "refactor",
    "ops",
    "sre",
    "observability",
    "monitoring",
    "metrics",
    "logging",
    "deferred",
    "optional",
    "bug",
    "bugs",
    "fix",
})

_TITLE_STOPWORDS: frozenset[str] = frozenset({
    "with",
    "from",
    "into",
    "that",
    "this",
    "your",
    "only",
    "over",
    "under",
    "across",
    "first",
    "class",
    "local",
    "cross",
    "multi",
    "agent",
    "agents",
    "optional",
    "line",
    "check",
    "checks",
    "gate",
    "gates",
    "audit",
    "sync",
    "auto",
    "next",
    "release",
    "build",
    "view",
    "views",
    "viewer",
    "panel",
    "system",
    "engine",
    "bridge",
    "bridges",
    "pack",
    "tool",
    "tools",
    "command",
    "commands",
    "integration",
    "integrations",
    "feature",
    "features",
    "workflow",
    "workflows",
    "guard",
    "guards",
    "guardrails",
    "epic",
    "epics",
    "card",
    "cards",
    "mode",
    "rule",
    "rules",
    "file",
    "files",
    "support",
    "native",
    "strict",
    "strictly",
    "live",
    "zero",
    "based",
    "driven",
    "canonical",
    "assistant",
    "knowledge",
    "handbook",
    "cookbook",
    "changelog",
    "language",
    "visual",
    "chrome",
    "cold",
    "verifier",
    "verification",
    "formal",
    "admin",
    "docs",
    "documentation",
    "living",
    "runbook",
    "runbooks",
    "migration",
    "migrations",
    "pg18",
    "postgres",
    "database",
    "table",
    "tables",
    "force",
    "gdpr",
    "retention",
    "reducer",
    "pure",
    "core",
    "cores",
    "lean",
    "proof",
    "proofs",
    "ratchet",
    "ratchets",
    "showcase",
    "deck",
    "sign",
    "model",
    "models",
    "wave",
    "phase",
    "stage",
    "sprint",
    "full",
    "post",
    "push",
    "flight",
    "update",
    "updates",
    "added",
    "fixed",
    "fixes",
    "wire",
    "wired",
    "wiring",
    "enable",
    "enabled",
    "improve",
    "improved",
    "complete",
    "completed",
    "deferred",
    "real",
    "base",
    "main",
    "default",
    "config",
    "settings",
    "setup",
    "init",
    "data",
    "state",
    "flow",
    "page",
    "pages",
    "list",
    "modal",
    "form",
    "button",
    "studio",
    "parity",
    "fast",
    "unit",
    "test",
    "tests",
    "testing",
    "hardening",
    "polish",
    "cleanup",
    "refactor",
    "pass",
    "report",
    "reports",
    "datasets",
    "grounding",
    "chat",
    "link",
    "links",
})

_NEGATED_CITE_CONTEXT_RE = re.compile(
    r"(?:"
    r"not\s+in\s+scope|out\s+of\s+scope|"
    r"remains?\s+(?:[\w-]+\s+){0,3}deferred|stay(?:s|ed)?\s+(?:[\w-]+\s+){0,3}deferred|"
    r"still\s+(?:[\w-]+\s+){0,3}deferred|keep(?:s|ing)?\s+[^.\n]{0,80}\bdeferred\b|"
    r"explicitly\s+deferred|intentionally\s+deferred|partially\s+deferred|"
    r"deferred\s+(?:in|to)\b|aligned\s+with\s+(?:deferred\s+)?|alignment\s*\)|"
    r"without\s+editing\b|not\s+yet\s+(?:built|implemented|shipped)|"
    r"excluded|vs\.?\s+commercial|\bboundary\b|undecided|separate\s+from"
    r")",
    re.IGNORECASE,
)


def evaluate_backlog_promotion_gate(
    src_is_open: bool,
    has_moved_to: bool,
    dest_has_promoted_from: bool,
    dest_epic_complete: bool,
    links_match: bool,
    watchlist_stale: bool,
) -> str:
    """Pure finite decision gate for cross-epic backlog promotion & reconciliation.

    Auto-exported to Lean 4 (``CnsFormal/BacklogPromotionGateMatrix.lean``).
    Exact precedence:
      1. ``dest_has_promoted_from and src_is_open`` -> ``"error_unclosed_promoted_source"``
      2. ``(has_moved_to or dest_has_promoted_from) and (not links_match)`` -> ``"error_mismatched_promotion_link"``
      3. ``watchlist_stale`` -> ``"error_stale_watchlist_reference"``
      4. ``src_is_open and dest_epic_complete`` -> ``"warn_shipped_backlog_overlap"``
      5. else -> ``"ok"``
    """
    for name, val in (
        ("src_is_open", src_is_open),
        ("has_moved_to", has_moved_to),
        ("dest_has_promoted_from", dest_has_promoted_from),
        ("dest_epic_complete", dest_epic_complete),
        ("links_match", links_match),
        ("watchlist_stale", watchlist_stale),
    ):
        if not isinstance(val, bool):
            raise TypeError(f"{name} must be bool, got {type(val).__name__}")

    if dest_has_promoted_from and src_is_open:
        return "error_unclosed_promoted_source"
    if (has_moved_to or dest_has_promoted_from) and (not links_match):
        return "error_mismatched_promotion_link"
    if watchlist_stale:
        return "error_stale_watchlist_reference"
    if src_is_open and dest_epic_complete:
        return "warn_shipped_backlog_overlap"
    return "ok"


def _resolve_epic_mod(epic_mod: Any | None = None) -> Any:
    if epic_mod is not None:
        return epic_mod
    try:
        import epic as _epic_mod
        return _epic_mod
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import epic as _epic_mod
        return _epic_mod


def _infer_repo_root(epic: Any, epic_mod: Any) -> Path | None:
    if epic.repo_root is not None:
        return epic.repo_root.resolve()
    root_res = epic.root.resolve()
    if root_res.parent.name == "specs":
        return root_res.parent.parent.resolve()
    if root_res.parent.name == "DEFERRED" and root_res.parent.parent.name == "specs":
        return root_res.parent.parent.parent.resolve()
    return epic_mod.find_repo_root(root_res)


def _discover_all_epics(repo_root: Path, epic_mod: Any) -> list[Any]:
    root = Path(repo_root).expanduser().resolve()
    epics: list[Any] = []
    seen: set[Path] = set()
    seen_names: set[str] = set()
    meta_dir = next(
        (cand for cand in (root / "_cns", root / "_eos") if (cand / "EPIC.md").is_file() and (cand / "work").is_dir()),
        None,
    )
    if meta_dir is not None:
        try:
            ep = epic_mod.load_epic(root)
            seen.add(ep.root.resolve())
            seen_names.add(ep.name)
            epics.append(ep)
        except Exception:
            pass
    for ep in epic_mod._iter_repo_epics_for_board(root):
        res = ep.root.resolve()
        if res not in seen:
            seen.add(res)
            seen_names.add(ep.name)
            epics.append(ep)
    try:
        try:
            import cns_storage as _cs_disc
        except ImportError:  # pragma: no cover
            from . import cns_storage as _cs_disc  # type: ignore[no-redef]
        reg_disc = _cs_disc.StoreRegistry.for_repo(root)
        for bound_ep_id, bound_mid in reg_disc.epic_bindings().items():
            if bound_ep_id in seen_names or bound_mid == _cs_disc.DEFAULT_MOUNT or not reg_disc.has_mount(bound_mid):
                continue
            m_reg = reg_disc.get_mount(bound_mid)
            cand_dir = (
                (Path(m_reg.root_path) / "specs" / bound_ep_id)
                if (m_reg.root_path is not None and (Path(m_reg.root_path) / "specs" / bound_ep_id).is_dir())
                else (root / "specs" / bound_ep_id)
            )
            try:
                ep_b = epic_mod.load_epic(cand_dir, repo_root=root)
            except Exception:
                ep_b = epic_mod.Epic(cand_dir)
            seen_names.add(ep_b.name)
            epics.append(ep_b)
    except Exception:
        pass
    return sorted(epics, key=lambda e: (e.name, str(e.root)))


def _resolve_epic_arg(repo_root: Path, epic_arg: str, epic_mod: Any) -> Any:
    clean = str(epic_arg or "").strip()
    if not clean or "\x00" in clean:
        raise epic_mod.CnsError(f"Invalid epic reference {epic_arg!r}")

    cand = Path(clean).expanduser()
    resolved_cand = cand.resolve() if cand.is_absolute() else (repo_root / cand).resolve()
    if not resolved_cand.is_relative_to(repo_root):
        raise epic_mod.PathContainmentError(
            f"Epic reference {epic_arg!r} resolves outside repository root {repo_root}"
        )

    if (
        (resolved_cand / "_cns" / "work").is_dir()
        or (resolved_cand / "_eos" / "work").is_dir()
        or (resolved_cand.name in ("_cns", "_eos") and (resolved_cand / "work").is_dir())
    ):
        return epic_mod.load_epic(resolved_cand)

    norm = clean.rstrip("/")
    for ep in _discover_all_epics(repo_root, epic_mod):
        if (
            ep.name == norm
            or ep.root.name == norm
            or ep.display(ep.root).rstrip("/") == norm
        ):
            return ep

    folder = epic_mod.find_epic_folder(repo_root, norm)
    if folder is not None and ((folder / "_cns" / "work").is_dir() or (folder / "_eos" / "work").is_dir()):
        return epic_mod.load_epic(folder)

    raise epic_mod.CnsError(f"Epic {epic_arg!r} not found under {repo_root}")


def _extract_body_sections(body: str) -> dict[str, str]:
    """Extract level-2 ``## <Section>`` text blocks from card Markdown body."""
    sections: dict[str, str] = {}
    current_key: str | None = None
    buf: list[str] = []
    for line in body.splitlines():
        m = re.match(r"^##\s+(.+?)\s*#*\s*$", line)
        if m:
            if current_key is not None:
                sections[current_key] = "\n".join(buf).strip()
            current_key = m.group(1).strip().lower()
            buf = []
            continue
        if current_key is not None:
            buf.append(line)
    if current_key is not None:
        sections[current_key] = "\n".join(buf).strip()
    return sections


def _snapshot_epic_files(epic: Any, extra_paths: tuple[Path, ...] = ()) -> dict[Path, bytes | None]:
    """Capture original file bytes (or ``None`` if absent) for atomic rollback."""
    snap: dict[Path, bytes | None] = {}
    targets: list[Path] = list(extra_paths)
    state_path = epic.eos / "STATE.md"
    targets.append(state_path)
    if epic.generated.is_dir():
        for p in sorted(epic.generated.glob("*.md")):
            if p.is_file() and not p.is_symlink():
                targets.append(p)
    for fname in ("LEDGER.md", "DAG.md"):
        targets.append(epic.generated / fname)
    for p in targets:
        res = p.resolve()
        if res in snap:
            continue
        if res.is_file() and not res.is_symlink():
            snap[res] = res.read_bytes()
        elif not res.exists():
            snap[res] = None
    return snap


def _restore_snapshot(snap: dict[Path, bytes | None], repo_root: Path, new_ep_dirs: tuple[Any, ...]) -> None:
    """Restore files to pre-transaction snapshot and remove newly created artifacts."""
    root_res = repo_root.resolve()
    for ep in new_ep_dirs:
        if ep.generated.is_dir():
            for p in sorted(ep.generated.glob("*.md")):
                res = p.resolve()
                if res not in snap and res.is_relative_to(root_res) and res.is_file() and not res.is_symlink():
                    try:
                        res.unlink()
                    except OSError:
                        pass
    for res, orig_bytes in snap.items():
        if not res.is_relative_to(root_res):
            continue
        if orig_bytes is None:
            if res.is_file() and not res.is_symlink():
                try:
                    res.unlink()
                except OSError:
                    pass
        else:
            res.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(res, orig_bytes.decode("utf-8"), encoding="utf-8")


def _update_created_card_history(
    dest_path: Path,
    *,
    src_uid: str,
    note: str | None,
) -> None:
    text = dest_path.read_text(encoding="utf-8")
    note_suffix = f" — {note.strip()}" if note and note.strip() else ""
    replacement = f"created (todo); promoted from {src_uid}{note_suffix}."
    updated, count = re.subn(
        r"(?m)^(-\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}\s+ET\s+—\s+)created\s*\(todo\)\.$",
        rf"\g<1>{replacement}",
        text,
        count=1,
    )
    if count == 0:
        updated = text.rstrip("\n") + f"\n- Promoted from {src_uid}{note_suffix}.\n"
    atomic_write_text(dest_path, updated, encoding="utf-8")


_FAST_FILED_TRIAGE_REMINDER = (
    "Source was Fast-filed · Needs Triage: confirm root cause, Acceptance, and owns_paths on the "
    "promoted card (or run `epic.py triage <ID> --acceptance ...`) before claiming it."
)


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def promoted_ledger_path(epic_or_path: Any) -> Path:
    """Return the path to ``<epic>/_cns/promoted_ledger.jsonl`` (or legacy ``_eos/``)."""
    eos_dir = getattr(epic_or_path, "eos", None)
    if eos_dir is not None:
        return Path(eos_dir) / PROMOTED_LEDGER_FILENAME
    ep_dir = Path(epic_or_path)
    meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
    return meta_dir / PROMOTED_LEDGER_FILENAME


def load_promoted_ledger_entries(
    epic_or_path: Any,
    *,
    repo_root: Path | None = None,
    viewer: Any = None,
    epic_mod: Any | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Load append-only ``promoted_ledger.jsonl`` records and any JSONL parse errors.

    Returns ``([], [])`` with O(1) overhead when the ledger file does not exist or is
    not visible to ``viewer`` (honoring ``StoreRegistry`` and ``ViewerContext``).
    """
    raw_text: str | None = None
    em = epic_mod
    is_path_like = isinstance(epic_or_path, (Path, str))
    if not is_path_like and em is not None and hasattr(epic_or_path, "eos") and hasattr(epic_or_path, "root"):
        read_fn = getattr(em, "_epic_meta_read_text", None)
        if callable(read_fn):
            try:
                raw_text = read_fn(
                    epic_or_path,
                    PROMOTED_LEDGER_FILENAME,
                    viewer=viewer,
                    repo_root=repo_root,
                )
            except Exception:
                raw_text = None
    else:
        eos_dir = None if is_path_like else getattr(epic_or_path, "eos", None)
        ep_dir = Path(epic_or_path) if is_path_like else Path(epic_or_path.root)
        meta_dir = Path(eos_dir) if eos_dir is not None else cns_config.resolve_epic_meta_dir(ep_dir)
        cand = meta_dir / PROMOTED_LEDGER_FILENAME
        if not cand.is_file():
            for alt_name in ("_cns", "_eos"):
                alt_cand = ep_dir / alt_name / PROMOTED_LEDGER_FILENAME
                if alt_cand.is_file():
                    cand = alt_cand
                    break
        if cand.is_file() and not cand.is_symlink():
            try:
                import cns_storage as _cs_pl
            except ImportError:  # pragma: no cover
                from . import cns_storage as _cs_pl  # type: ignore[no-redef]
            eff_root: Path | None = (
                Path(repo_root).expanduser().resolve() if repo_root is not None else None
            )
            if eff_root is None and em is not None and hasattr(em, "find_repo_root"):
                try:
                    eff_root = em.find_repo_root(ep_dir)
                except Exception:
                    eff_root = None
            if eff_root is None:
                eff_root = ep_dir.parent.parent if ep_dir.parent.name == "specs" else ep_dir.parent
            eff_viewer = viewer if viewer is not None else _cs_pl.ViewerContext.local_cli()
            try:
                reg = _cs_pl.StoreRegistry.for_repo(eff_root)
                ref = reg.to_ref(cand, repo_root=eff_root, for_write=False)
                provider = reg.get_provider(ref.mount)
                res = provider.read(ref, viewer=eff_viewer)
                if isinstance(res, _cs_pl.Readable):
                    raw_text = res.as_text()
                else:
                    raw_text = None
            except _cs_pl.ArtifactNotFoundError:
                raw_text = None
            except Exception:
                return [], [f"{PROMOTED_LEDGER_FILENAME}: unreadable ledger file"]

    if raw_text is None:
        return [], []

    entries: list[dict[str, Any]] = []
    errors: list[str] = []
    for lineno, line in enumerate(raw_text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            errors.append(f"{PROMOTED_LEDGER_FILENAME}:{lineno}: malformed JSONL record ({exc.msg})")
            continue
        if not isinstance(obj, dict):
            errors.append(f"{PROMOTED_LEDGER_FILENAME}:{lineno}: expected JSON object, got {type(obj).__name__}")
            continue
        entries.append(obj)
    return entries, errors


def load_promoted_ledger(
    epic_or_path: Any,
    *,
    repo_root: Path | None = None,
    viewer: Any = None,
    epic_mod: Any | None = None,
) -> list[dict[str, Any]]:
    """Return valid records from ``<epic>/_cns/promoted_ledger.jsonl`` (or ``[]`` if absent)."""
    entries, _errs = load_promoted_ledger_entries(
        epic_or_path,
        repo_root=repo_root,
        viewer=viewer,
        epic_mod=epic_mod,
    )
    return entries


def find_promoted_ledger_record(
    epic_or_path: Any,
    source_id: str,
    *,
    repo_root: Path | None = None,
    viewer: Any = None,
    epic_mod: Any | None = None,
) -> dict[str, Any] | None:
    """Find the latest compacted provenance record for ``source_id`` in ``promoted_ledger.jsonl``."""
    target = str(source_id or "").strip()
    if not target:
        return None
    entries = load_promoted_ledger(
        epic_or_path,
        repo_root=repo_root,
        viewer=viewer,
        epic_mod=epic_mod,
    )
    for rec in reversed(entries):
        if str(rec.get("source_id") or "").strip() == target:
            return rec
    return None


def _append_promoted_ledger_record(
    repo_root: Path,
    src_ep: Any,
    record: Mapping[str, Any],
    *,
    is_private: bool,
    epic_mod: Any,
) -> Path:
    """Append a structured provenance record to ``<src_ep>/_cns/promoted_ledger.jsonl`` via StoreRegistry."""
    ledger_path = promoted_ledger_path(src_ep)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    rec_dict = dict(record)
    dest_part = (
        f"token:{rec_dict.get('moved_to_token')}"
        if rec_dict.get("has_private_companion") and rec_dict.get("moved_to_token")
        else f"{rec_dict.get('dest_epic')}/{rec_dict.get('dest_id')}"
    )
    idem_key = f"{rec_dict.get('source_epic')}/{rec_dict.get('source_id')}->{dest_part}:{rec_dict.get('source_sha256')}"

    try:
        import cns_storage as _cs_al
    except ImportError:  # pragma: no cover
        from . import cns_storage as _cs_al  # type: ignore[no-redef]

    reg = _cs_al.StoreRegistry.for_repo(repo_root)
    ref = reg.to_ref(ledger_path, repo_root=repo_root, for_write=True)
    provider = reg.get_provider(ref.mount)
    if is_private:
        scope_id = _cs_al.SCOPE_LOCAL_PRIVATE
    else:
        scope_fn = getattr(epic_mod, "_default_scope_for_store_write", None)
        if callable(scope_fn):
            scope_id = scope_fn(
                ref.logical_key,
                text=json.dumps(rec_dict, ensure_ascii=False),
                cs_mod=_cs_al,
                provider=provider,
                ref=ref,
                repo_root=repo_root,
            )
        else:
            scope_id = _cs_al.SCOPE_PUBLIC
    provider.append_record(
        ref,
        rec_dict,
        idempotency_key=idem_key,
        scope_id=scope_id,
    )
    return ledger_path


def _archive_compacted_source_stub(
    repo_root: Path,
    src_ep: Any,
    src_path: Path,
    arch_path: Path,
    *,
    dest_uid: str,
    ledger_rel: str,
    is_private: bool,
    priv06_split: bool,
    epic_mod: Any,
) -> Path:
    """Archive a promoted source stub from ``_cns/work/`` into ``_cns/archive/`` with zero deletions."""
    try:
        import cns_card_lifecycle as _ccl
    except ImportError:  # pragma: no cover
        from . import cns_card_lifecycle as _ccl  # type: ignore[no-redef]

    stamp = epic_mod.now_et()
    now_iso = _utc_iso_now()
    reason_target = "PRIV-06 opaque companion" if priv06_split else dest_uid
    reason = f"compacted to {ledger_rel} ({reason_target})"
    updates: dict[str, Any] = {
        "archived": True,
        "archived_at": now_iso,
        "archived_by": "promote",
        "archived_reason": reason,
        "updated": stamp.strftime("%Y-%m-%d"),
    }
    hist_entry = f"- {stamp.strftime('%Y-%m-%d %H:%M ET')} — archived by promote ({reason})."
    updated_text = _ccl._rewrite_card_for_transition(
        src_path,
        epic_mod=epic_mod,
        updates=updates,
        history_entry=hist_entry,
        repo_root=repo_root,
    )
    _ccl._atomic_move_card_text(
        src_path,
        arch_path,
        updated_text,
        is_private=is_private,
        repo_root=repo_root,
    )
    return arch_path


def promote_card(
    repo_root: Path | str,
    *,
    src_card_id: str,
    from_epic: str,
    to_epic: str,
    new_id: str | None = None,
    stage: str = "S1",
    gate: str | None = None,
    lane: str | None = None,
    note: str | None = None,
    allow_active: bool = False,
    compact_source: bool = False,
    dry_run: bool = False,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Atomically promote a ``deferred``/``todo`` card (or active card when ``allow_active=True``) into another epic.

    Creates the destination ``todo`` card carrying ``promoted_from: "<SRC_EPIC>/<SRC_ID>"``,
    marks the source card ``status: moved`` with ``moved_to: "<DEST_EPIC>/<NEW_ID>"``,
    and re-renders both epics cleanly. When ``allow_active=True``, ``in_progress`` and
    ``blocked`` cards may be promoted across epics (clearing active agent claims cleanly
    on the moved source and recording the handoff). When ``compact_source=True``, appends
    a structured SHA-256 provenance record to ``<SRC_EPIC>/_cns/promoted_ledger.jsonl``
    via ``StoreRegistry`` and archives the moved source stub into ``_cns/archive/`` with
    zero file deletions. Acquires epic locks in deterministic sorted path order (never
    nesting ``epic_lock`` with ``board_lock``). Supports ``dry_run=True`` with zero
    filesystem mutations and rolls back cleanly on any failure.
    """
    em = _resolve_epic_mod(epic_mod)
    root = Path(repo_root).expanduser().resolve()

    clean_src_id = str(src_card_id or "").strip()
    if not clean_src_id or "\x00" in clean_src_id or "/" in clean_src_id or "\\" in clean_src_id or ".." in clean_src_id:
        raise em.CnsError(f"Invalid source card ID {src_card_id!r}")

    src_ep = _resolve_epic_arg(root, from_epic, em)
    dest_ep = _resolve_epic_arg(root, to_epic, em)
    if src_ep.root.resolve() == dest_ep.root.resolve() or src_ep.name == dest_ep.name:
        raise em.CnsError(
            f"Cannot promote {clean_src_id} within the same epic {src_ep.name}; --to-epic must be a different epic"
        )
    for checked_ep in (src_ep, dest_ep):
        if _epic_has_active_split_journal(root, checked_ep):
            raise em.CnsError(
                f"Epic {checked_ep.name} is read-only during an active epic split (.splitting_to.json); "
                "complete or roll back the split before promoting cards."
            )

    eff_stages = em._effective_stages(root)
    eff_cid_re = em._effective_card_id_re(root)
    clean_stage = str(stage or "S1").strip().upper()
    if not em._is_valid_stage(clean_stage, eff_stages):
        raise em.CnsError(f"Invalid target stage {stage!r}; expected one of {', '.join(eff_stages)}")

    clean_new_id: str | None = None
    if new_id is not None and str(new_id).strip():
        clean_new_id = str(new_id).strip()
        if "\x00" in clean_new_id or "/" in clean_new_id or "\\" in clean_new_id or ".." in clean_new_id:
            raise em.CnsError(f"Invalid target card ID {new_id!r}")
        if em.D_ID_RE.match(clean_new_id) or not eff_cid_re.match(clean_new_id):
            raise em.CnsError(f"{clean_new_id!r} is not a valid EOS card ID")

    def _prepare_and_validate() -> tuple[Any, Path, str, Path, dict[str, Any]]:
        src_path = src_ep.work / f"{clean_src_id}.md"
        if not src_path.is_file() or src_path.is_symlink():
            raise em.CnsError(f"Source card {clean_src_id} not found at {src_ep.display(src_path)}")
        src_card = em.parse_card(src_path)
        if src_card.error:
            raise em.CnsError(f"{src_path.name}: {src_card.error}")
        allowed_statuses = _PROMOTABLE_ACTIVE_STATUSES if allow_active else _PROMOTABLE_STATUSES
        if src_card.status not in allowed_statuses:
            if allow_active:
                raise em.CnsError(
                    f"Card {src_ep.name}/{src_card.id} has status {src_card.status!r} and cannot be promoted "
                    f"(only {', '.join(sorted(allowed_statuses))} cards can be promoted even with --allow-active)"
                )
            raise em.CnsError(
                f"Card {src_ep.name}/{src_card.id} has status {src_card.status!r} and cannot be promoted "
                f"(only {', '.join(sorted(_PROMOTABLE_STATUSES))} cards can be promoted)"
            )
        if not allow_active and em.is_card_claimed(src_card):
            raise em.CardClaimedError(src_card.id, em.claimed_by(src_card) or "active worker")

        prior_agent = src_card.opt("agent")
        clear_agent_on_source = bool(allow_active and (prior_agent or src_card.status == "in_progress"))
        arch_path: Path | None = None
        ledger_path: Path | None = None
        source_sha256: str | None = None
        orig_src_text: str | None = None
        if compact_source:
            arch_path = src_ep.eos / "archive" / f"{src_card.id}.md"
            ledger_path = promoted_ledger_path(src_ep)
            if arch_path.exists():
                raise em.CnsError(
                    f"Cannot compact source card {src_ep.name}/{src_card.id}: archive destination "
                    f"already exists at {src_ep.display(arch_path)}"
                )
            orig_src_text = em._store_read_text(src_path, repo_root=root)
            source_sha256 = hashlib.sha256(orig_src_text.encode("utf-8")).hexdigest()

        dest_cards, dest_errs = em.load_cards(dest_ep)
        if dest_errs:
            raise em.CnsError(f"Cannot load destination epic {dest_ep.name}: {'; '.join(dest_errs[:3])}")

        target_id = clean_new_id or em._next_card_id_unlocked(
            dest_ep,
            clean_stage,
            cards=dest_cards,
            repo_root=root,
        )
        dest_path = dest_ep.work / f"{target_id}.md"
        if dest_path.exists() or target_id in dest_cards:
            raise em.CnsError(f"Target card {dest_ep.name}/{target_id} already exists at {dest_ep.display(dest_path)}")

        sections = _extract_body_sections(src_card.body)
        raw_scope = sections.get("scope", "")
        scope_val = "" if raw_scope == em.PLACEHOLDER_SCOPE else raw_scope
        raw_acc = sections.get("acceptance", "")
        acc_val = None if (not raw_acc or raw_acc == em.PLACEHOLDER_ACCEPTANCE) else raw_acc
        raw_kf = sections.get("key facts", "")
        src_uid = f"{src_ep.name}/{src_card.id}"
        handoff_detail = ""
        if allow_active and src_card.status in ("in_progress", "blocked"):
            agent_suffix = f", prior agent `{prior_agent}`" if prior_agent else ""
            handoff_detail = f" (was `{src_card.status}`{agent_suffix})"
        if raw_kf and raw_kf != em.PLACEHOLDER_KEY_FACTS:
            kf_val = f"{raw_kf}\n- Promoted from `{src_uid}`{handoff_detail}."
        else:
            kf_val = f"- Promoted from `{src_uid}`{handoff_detail}."

        eff_gate = gate if gate is not None else src_card.opt("gate")
        eff_lane = lane if lane is not None else src_card.opt("lane")
        eff_tags = list(dict.fromkeys(src_card.lst("tags")))

        raw_src_vis = src_card.opt("visibility")
        norm_src_vis = str(raw_src_vis or "").strip().lower() or None
        src_in_private_stream = cns_privacy.is_epic_in_private_stream(root, src_ep.root)
        dest_in_private_stream = cns_privacy.is_epic_in_private_stream(root, dest_ep.root)
        src_matches_private = (
            norm_src_vis in ("private", "local_private")
            or src_in_private_stream
            or cns_privacy.card_matches_private_policy(
                visibility=norm_src_vis,
                stream_id=src_card.opt("stream"),
                tags=eff_tags,
                repo_root=root,
            )
        )
        eff_visibility = "private" if (src_matches_private or dest_in_private_stream) else norm_src_vis
        priv06_split = bool(not src_matches_private and dest_in_private_stream)

        privacy_res = cns_privacy.enforce_card_write_privacy(
            root,
            epic_root=dest_ep.root,
            card_id=target_id,
            visibility=eff_visibility,
            tags=eff_tags,
        )
        if privacy_res.get("decision") == "redirect_to_private_stream":
            raise cns_privacy.PrivacyPolicyError(
                f"Privacy guardrail blocked promoting private card {src_uid!r} into non-private epic "
                f"{dest_ep.name!r}: cross-epic promotion cannot silently redirect across epics.",
                decision="block_private_in_tracked_path",
                details={
                    "src_uid": src_uid,
                    "dest_epic": dest_ep.name,
                    "target_id": target_id,
                    "reasons": privacy_res.get("reasons") or [],
                },
            )

        if not dest_in_private_stream and eff_visibility not in ("private", "local_private", "repo_private", "tracked"):
            cand_meta = {
                "id": target_id,
                "visibility": eff_visibility or "public",
                "depends_on": src_card.lst("depends_on"),
                "spec": src_card.lst("spec"),
                "promoted_from": src_uid,
            }
            cand_body = "\n".join(x for x in (scope_val, acc_val or "", kf_val) if x)
            p6_hits = cns_privacy.check_priv06_references(
                root,
                card_path=dest_path,
                meta=cand_meta,
                body=cand_body,
                redact_findings=cns_privacy.resolve_redact_findings(None),
            )
            if p6_hits:
                raise cns_privacy.PrivacyPolicyError(
                    p6_hits[0]["reason"],
                    decision="PRIV-06",
                    details={"src_uid": src_uid, "dest_epic": dest_ep.name, "priv06": p6_hits},
                )

        src_owns_norm = cns_board.normalize_owned_paths(src_card.lst("owns_paths"))
        src_code_owns = [p for p in src_owns_norm if not cns_security.is_doc_or_spec_path(p, repo_root=root)]
        if src_code_owns:
            all_cfg_streams = cns_privacy._load_all_configured_streams(root)
            dest_stream_hint: dict[str, Any] | str | None = cns_privacy._resolve_stream_for_epic(
                dest_ep.root, root, all_cfg_streams
            )
            if dest_stream_hint is None:
                try:
                    rel_dest = dest_ep.root.resolve().relative_to(root).as_posix().strip("/").lower()
                except Exception:
                    rel_dest = ""
                if dest_ep.root.name.lower() == "inbox" or "/.eos-local/private/inbox" in f"/{rel_dest}":
                    dest_stream_hint = {"id": "inbox", "kind": "triage_inbox", "private": True}
                elif rel_dest.startswith("specs/streams/"):
                    parts = rel_dest.split("/")
                    sid_g = parts[2] if len(parts) >= 3 else "streams"
                    dest_stream_hint = {
                        "id": sid_g,
                        "kind": "epic_stream",
                        "stream_kind": (
                            "standing_stream"
                            if sid_g in cns_config.NON_CODE_STANDING_STREAM_IDS
                            else "delivery_epic"
                        ),
                    }
            if dest_stream_hint is not None:
                dest_ss = cns_config.resolve_stream_settings(dest_stream_hint, repo_root=root)
                if dest_ss.get("skeptic_policy") in ("skip_non_code", "skip"):
                    raise em.CnsError(
                        f"Cannot promote code-owning card {src_uid!r} "
                        f"(code owns_paths: {', '.join(src_code_owns[:3])}) "
                        f"into skip stream {dest_ep.name!r} "
                        f"(skeptic_policy={dest_ss.get('skeptic_policy')})."
                    )

        ledger_record: dict[str, Any] | None = None
        if compact_source:
            dest_uid_str = f"{dest_ep.name}/{target_id}"
            if priv06_split:
                ledger_record = {
                    "source_epic": src_ep.name,
                    "source_id": src_card.id,
                    "dest_epic": None,
                    "dest_id": None,
                    "moved_to_token": cns_privacy.private_ref_token(dest_uid_str),
                    "has_private_companion": True,
                    "promoted_at": _utc_iso_now(),
                    "source_status": src_card.status,
                    "source_sha256": source_sha256,
                    "title": src_card.title,
                    "note": "",
                }
            else:
                ledger_record = {
                    "source_epic": src_ep.name,
                    "source_id": src_card.id,
                    "dest_epic": dest_ep.name,
                    "dest_id": target_id,
                    "promoted_at": _utc_iso_now(),
                    "source_status": src_card.status,
                    "source_sha256": source_sha256,
                    "title": src_card.title,
                    "note": note.strip() if note and note.strip() else "",
                }

        plan = {
            "src_uid": src_uid,
            "dest_uid": f"{dest_ep.name}/{target_id}",
            "scope": scope_val,
            "acceptance": acc_val,
            "key_facts": kf_val,
            "gate": eff_gate,
            "lane": eff_lane,
            "tags": eff_tags,
            "visibility": eff_visibility,
            "priv06_split": priv06_split,
            "src_is_private": bool(src_matches_private),
            "source_status": src_card.status,
            "prior_agent": prior_agent,
            "clear_agent_on_source": clear_agent_on_source,
            "compact_source": bool(compact_source),
            "arch_path": arch_path,
            "ledger_path": ledger_path,
            "source_sha256": source_sha256,
            "orig_src_text": orig_src_text,
            "ledger_record": ledger_record,
            "kind": src_card.opt("kind"),
            "severity": src_card.opt("severity"),
            "external_refs": src_card.lst("external_refs") or None,
            "related": src_card.lst("related") or None,
            "created_by": src_card.opt("created_by"),
            "fast_filed_source": src_card.meta.get("fast_filed") is True,
            "source_repo": src_card.opt("source_repo"),
        }
        return src_card, src_path, target_id, dest_path, plan

    if dry_run:
        src_card, src_path, target_id, dest_path, plan = _prepare_and_validate()
        lock_epics = sorted([src_ep, dest_ep], key=lambda e: str(e.root.resolve()))
        return {
            "dry_run": True,
            "src_epic": src_ep.name,
            "src_card_id": src_card.id,
            "src_uid": plan["src_uid"],
            "src_path": src_ep.display(src_path),
            "dest_epic": dest_ep.name,
            "dest_card_id": target_id,
            "dest_uid": plan["dest_uid"],
            "dest_path": dest_ep.display(dest_path),
            "promoted_from": plan["src_uid"],
            "moved_to": None if plan["priv06_split"] else plan["dest_uid"],
            "has_private_companion": bool(plan["priv06_split"]),
            "public_ref": plan["src_uid"] if plan["priv06_split"] else None,
            "allow_active": bool(allow_active),
            "compact_source": bool(compact_source),
            "compacted": bool(compact_source),
            "source_status": plan["source_status"],
            "prior_agent": plan["prior_agent"],
            "agent_cleared": bool(plan["clear_agent_on_source"]),
            "ledger_path": src_ep.display(plan["ledger_path"]) if plan["ledger_path"] is not None else None,
            "archived_path": src_ep.display(plan["arch_path"]) if plan["arch_path"] is not None else None,
            "source_sha256": plan["source_sha256"],
            "ledger_record": plan["ledger_record"],
            "stage": clean_stage,
            "gate": plan["gate"],
            "lane": plan["lane"],
            "tags": plan["tags"],
            "visibility": plan["visibility"],
            "title": src_card.title,
            "fast_filed_source": plan["fast_filed_source"],
            "triage_reminder": _FAST_FILED_TRIAGE_REMINDER if plan["fast_filed_source"] else None,
            "lock_order": [str(e.root.resolve()) for e in lock_epics],
        }

    # Acquire locks strictly in deterministic sorted path order (never touching board_lock).
    lock_epics = sorted([src_ep, dest_ep], key=lambda e: str(e.root.resolve()))
    with contextlib.ExitStack() as lock_stack:
        seen_lock_roots: set[Path] = set()
        for ep_item in lock_epics:
            ep_res = ep_item.root.resolve()
            if ep_res not in seen_lock_roots:
                seen_lock_roots.add(ep_res)
                lock_stack.enter_context(em.epic_lock(ep_item))

        src_card, src_path, target_id, dest_path, plan = _prepare_and_validate()

        extra_src_paths: list[Path] = [src_path]
        orig_src_text_rb: str | None = None
        if plan["compact_source"] and plan["ledger_path"] is not None:
            extra_src_paths.append(plan["ledger_path"])
            orig_src_text_rb = plan["orig_src_text"]

        snap: dict[Path, bytes | None] = {}
        snap.update(_snapshot_epic_files(src_ep, extra_paths=tuple(extra_src_paths)))
        snap.update(_snapshot_epic_files(dest_ep, extra_paths=(dest_path,)))
        archived_done_path: Path | None = None

        try:
            created_path = em.new_card(
                dest_ep,
                target_id,
                src_card.title,
                clean_stage,
                lane=plan["lane"],
                gate=plan["gate"],
                scope=plan["scope"],
                status="todo",
                tags=plan["tags"],
                kind=plan["kind"],
                severity=plan["severity"],
                related=plan["related"],
                external_refs=plan["external_refs"],
                created_by=plan["created_by"],
                acceptance=plan["acceptance"],
                key_facts=plan["key_facts"],
                extra_meta={
                    "promoted_from": plan["src_uid"],
                    **({"source_repo": plan["source_repo"]} if plan["source_repo"] else {}),
                },
                visibility=plan["visibility"],
                allow_redirect=False,
                _locked=True,
                auto_approve_dangerous=False,
            )
            _update_created_card_history(created_path, src_uid=plan["src_uid"], note=note)
            if plan["priv06_split"]:
                em._mutate_card_front_matter_unlocked(
                    dest_ep,
                    target_id,
                    {"public_ref": plan["src_uid"]},
                    f"Recorded one-way PRIV-06 public_ref {plan['src_uid']}",
                    allow_if_claimed=True,
                )

            handoff_note = ""
            if allow_active and plan["source_status"] in ("in_progress", "blocked"):
                if plan["prior_agent"]:
                    handoff_note = f" (handoff from active {plan['source_status']}, prior agent={plan['prior_agent']})"
                else:
                    handoff_note = f" (promoted active {plan['source_status']})"

            if plan["priv06_split"]:
                hist_note = f"Moved to confidential companion (PRIV-06 opaque reference){handoff_note}"
                if note and note.strip():
                    hist_note = f"{hist_note} — {note.strip()}"
                em._set_status_unlocked(
                    src_ep,
                    src_card.id,
                    "done",
                    hist_note,
                    clear_agent=bool(plan["clear_agent_on_source"]),
                )
                em._mutate_card_front_matter_unlocked(
                    src_ep,
                    src_card.id,
                    {"has_private_companion": True},
                    "Recorded opaque has_private_companion: true (PRIV-06)",
                    allow_if_claimed=True,
                )
            else:
                hist_note = f"Promoted to {plan['dest_uid']}{handoff_note}"
                if note and note.strip():
                    hist_note = f"{hist_note} — {note.strip()}"
                em._set_status_unlocked(
                    src_ep,
                    src_card.id,
                    "moved",
                    hist_note,
                    moved_to=plan["dest_uid"],
                    clear_agent=bool(plan["clear_agent_on_source"]),
                )

            if plan["fast_filed_source"]:
                em._mutate_card_front_matter_unlocked(
                    src_ep,
                    src_card.id,
                    {"fast_filed": None},
                    "Cleared fast_filed on promotion (triage continues on the promoted card)",
                    allow_if_claimed=True,
                )
            if src_card.meta.get("wake_on") is not None:
                em._mutate_card_front_matter_unlocked(
                    src_ep,
                    src_card.id,
                    {"wake_on": None},
                    "Cleared wake_on on closed promoted source card",
                    allow_if_claimed=True,
                )

            if plan["compact_source"] and plan["ledger_record"] is not None and plan["arch_path"] is not None:
                written_ledger = _append_promoted_ledger_record(
                    root,
                    src_ep,
                    plan["ledger_record"],
                    is_private=bool(plan["src_is_private"]),
                    epic_mod=em,
                )
                archived_done_path = _archive_compacted_source_stub(
                    root,
                    src_ep,
                    src_path,
                    plan["arch_path"],
                    dest_uid=plan["dest_uid"],
                    ledger_rel=src_ep.display(written_ledger),
                    is_private=bool(plan["src_is_private"]),
                    priv06_split=bool(plan["priv06_split"]),
                    epic_mod=em,
                )

            dest_render_lines = em.render_epic(dest_ep)
            src_render_lines = em.render_epic(src_ep)
        except BaseException:
            if (
                archived_done_path is not None
                and archived_done_path.is_file()
                and not src_path.exists()
                and orig_src_text_rb is not None
            ):
                try:
                    import cns_card_lifecycle as _ccl_rb
                except ImportError:  # pragma: no cover
                    from . import cns_card_lifecycle as _ccl_rb  # type: ignore[no-redef]
                try:
                    _ccl_rb._atomic_move_card_text(
                        archived_done_path,
                        src_path,
                        orig_src_text_rb,
                        is_private=bool(plan["src_is_private"]),
                        repo_root=root,
                    )
                except Exception:
                    pass
            _restore_snapshot(snap, root, (src_ep, dest_ep))
            raise

    return {
        "dry_run": False,
        "src_epic": src_ep.name,
        "src_card_id": src_card.id,
        "src_uid": plan["src_uid"],
        "src_path": src_ep.display(src_path),
        "dest_epic": dest_ep.name,
        "dest_card_id": target_id,
        "dest_uid": plan["dest_uid"],
        "dest_path": dest_ep.display(dest_path),
        "promoted_from": plan["src_uid"],
        "moved_to": None if plan["priv06_split"] else plan["dest_uid"],
        "has_private_companion": bool(plan["priv06_split"]),
        "public_ref": plan["src_uid"] if plan["priv06_split"] else None,
        "allow_active": bool(allow_active),
        "compact_source": bool(compact_source),
        "compacted": bool(compact_source),
        "source_status": plan["source_status"],
        "prior_agent": plan["prior_agent"],
        "agent_cleared": bool(plan["clear_agent_on_source"]),
        "ledger_path": src_ep.display(plan["ledger_path"]) if plan["ledger_path"] is not None else None,
        "archived_path": src_ep.display(plan["arch_path"]) if plan["arch_path"] is not None else None,
        "source_sha256": plan["source_sha256"],
        "ledger_record": plan["ledger_record"],
        "stage": clean_stage,
        "gate": plan["gate"],
        "lane": plan["lane"],
        "tags": plan["tags"],
        "visibility": plan["visibility"],
        "title": src_card.title,
        "fast_filed_source": plan["fast_filed_source"],
        "fast_filed_cleared": plan["fast_filed_source"],
        "triage_reminder": _FAST_FILED_TRIAGE_REMINDER if plan["fast_filed_source"] else None,
        "lock_order": [str(e.root.resolve()) for e in lock_epics],
        "rendered": {
            "dest": dest_render_lines,
            "src": src_render_lines,
        },
    }


def _read_epic_md_text_spi(epic: Any, epic_mod: Any) -> str | None:
    read_fn = getattr(epic_mod, "_epic_meta_read_text", None)
    if callable(read_fn):
        try:
            txt = read_fn(epic, "EPIC.md")
            if txt is not None:
                return str(txt)
        except Exception:
            pass
    try:
        try:
            import cns_storage as _cs_em
            import cns_storage_git as _cs_git_em
        except ImportError:  # pragma: no cover
            from . import cns_storage as _cs_em  # type: ignore[no-redef]
            from . import cns_storage_git as _cs_git_em  # type: ignore[no-redef]
        epic_md = epic.eos / "EPIC.md"
        if epic_md.is_file() and not epic_md.is_symlink():
            st = _cs_git_em.GitPlainStore(epic_md.parent)
            res = st.read(_cs_em.ObjRef(_cs_em.DEFAULT_BACKEND, _cs_em.DEFAULT_MOUNT, "EPIC.md"), viewer=_cs_em.ViewerContext.local_cli())
            if isinstance(res, _cs_em.Readable):
                return res.as_text()
    except Exception:
        return None
    return None


def _read_epic_status(epic: Any, epic_mod: Any) -> str:
    raw = _read_epic_md_text_spi(epic, epic_mod)
    if not raw:
        return ""
    try:
        fm_text, _body, _n = epic_mod.split_front_matter(raw)
        meta = cns_config.yaml_safe_load(fm_text or "") or {}
        if isinstance(meta, dict):
            return str(meta.get("status") or "").strip().lower()
    except Exception:
        return ""
    return ""


def _parse_watchlist_stale_refs(
    repo_root: Path,
    *,
    cards_by_uid: dict[str, tuple[Any, Any]],
    cards_by_id: dict[str, list[tuple[Any, Any]]],
    epic_status_by_id: dict[str, str],
    max_hops: int = 5,
) -> list[dict[str, Any]]:
    wl_path = repo_root / "specs" / "WATCHLIST.md"
    if not wl_path.is_file() or wl_path.is_symlink():
        return []
    try:
        lines = wl_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    verdict_col: int | None = None
    item_col = 0
    findings: list[dict[str, Any]] = []

    for lineno, raw in enumerate(lines, 1):
        stripped = raw.strip()
        if not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if not cells:
            continue
        if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells):
            continue
        lower_cells = [c.lower() for c in cells]
        if verdict_col is None and "verdict" in lower_cells:
            verdict_col = lower_cells.index("verdict")
            if "item" in lower_cells:
                item_col = lower_cells.index("item")
            continue

        eff_verdict_idx = verdict_col if verdict_col is not None else (3 if len(cells) >= 4 else -1)
        if eff_verdict_idx < 0 or eff_verdict_idx >= len(cells):
            continue
        verdict_clean = re.sub(r"[`*_]+", "", cells[eff_verdict_idx]).strip().lower()
        if verdict_clean != "watch":
            continue

        row_item = re.sub(r"[`*_]+", "", cells[item_col]).strip() if item_col < len(cells) else ""
        ide_refs = sorted(set(_IDE_ID_RE.findall(raw)))
        if not ide_refs:
            continue

        for ide_id in ide_refs:
            candidates = list(cards_by_id.get(ide_id) or [])
            # Prefer EPIC_002_IDE if multiple epics happen to hold an IDE-* card
            candidates.sort(key=lambda pair: (pair[0].name != "EPIC_002_IDE", pair[0].name))
            for src_ep, src_card in candidates:
                if src_card.status != "moved":
                    continue
                cur_ep, cur_card = src_ep, src_card
                hops = 0
                while cur_card.status == "moved" and hops < max_hops:
                    mt = cur_card.opt("moved_to")
                    if not mt or mt not in cards_by_uid:
                        cur_card = None
                        break
                    cur_ep, cur_card = cards_by_uid[mt]
                    hops += 1
                if cur_card is None:
                    continue
                dest_epic_status = epic_status_by_id.get(cur_ep.name, "")
                if cur_card.status == "done" and dest_epic_status == "complete":
                    dest_uid = f"{cur_ep.name}/{cur_card.id}"
                    src_uid = f"{src_ep.name}/{src_card.id}"
                    findings.append({
                        "code": "error_stale_watchlist_reference",
                        "verdict": "error_stale_watchlist_reference",
                        "path": "specs/WATCHLIST.md",
                        "line": lineno,
                        "item": row_item,
                        "ide_id": ide_id,
                        "src_uid": src_uid,
                        "dest_uid": dest_uid,
                        "summary": (
                            f"specs/WATCHLIST.md:{lineno} ({row_item or ide_id}) is still marked 'Watch' "
                            f"while {src_uid} already moved to shipped {dest_uid} (done in complete {cur_ep.name})."
                        ),
                        "recommendation": (
                            f"Update specs/WATCHLIST.md:{lineno} verdict from 'Watch' to 'Adopted' (or remove/archive) "
                            f"citing {dest_uid}."
                        ),
                    })
                    break
    return findings


def _significant_title_tokens(title: str) -> set[str]:
    tokens = {
        tok
        for tok in _WORD_RE.findall(str(title or "").lower())
        if tok not in _TITLE_STOPWORDS and not tok.isdigit()
    }
    return tokens


def _specific_tags(tags: list[str]) -> set[str]:
    return {t.strip().lower() for t in tags if t and t.strip().lower() not in _GENERIC_TAGS}


def _is_epic_in_private_partition(
    epic: Any,
    *,
    repo_root: Path | None,
    policy: dict[str, Any] | None = None,
    configured_streams: list[dict[str, Any]] | None = None,
) -> bool:
    """Return True if ``epic`` belongs to a private stream or storage root (fail-closed)."""
    try:
        ep_root = Path(epic.root).expanduser().resolve()
        if repo_root is not None:
            resolved_root = Path(repo_root).expanduser().resolve()
            if cns_privacy.is_epic_in_private_stream(
                resolved_root, ep_root, policy=policy, configured_streams=configured_streams
            ):
                return True
            if ep_root.is_relative_to(resolved_root):
                rel_posix = ep_root.relative_to(resolved_root).as_posix()
                rel_low = rel_posix.lower()
                if rel_low.startswith((".cns-local/", ".eos-local/", ".cns-board/", ".eos-board/", ".cns-chat/", ".eos-chat/", "internal/private/", "internal/founder-private/")):
                    return True
                try:
                    import cns_storage_git as _cs_git_part
                except ImportError:  # pragma: no cover - package-relative fallback
                    from . import cns_storage_git as _cs_git_part
                if _cs_git_part._is_local_private_rel(rel_posix):
                    return True
                return any(part in (".cns-local", ".eos-local", ".cns-board", ".eos-board", ".cns-chat", ".eos-chat", "founder-private") for part in ep_root.relative_to(resolved_root).parts)
            return False
        if cns_privacy.is_epic_meta_private(ep_root):
            return True
        return any(part in (".cns-local", ".eos-local", "founder-private") for part in ep_root.parts)
    except Exception:  # noqa: BLE001 - fail closed on privacy check errors
        return True


def _resolve_owning_stream_scope(
    epic: Any,
    *,
    repo_root: Path | None,
    configured_streams: list[dict[str, Any]] | None = None,
) -> tuple[bool, bool, str, str]:
    """Return ``(st_is_lp, st_is_rp, st_vis_norm, st_scope_raw)`` for an epic's owning stream."""
    if repo_root is None:
        return False, False, "", ""
    try:
        resolved_root = Path(repo_root).expanduser().resolve()
        ep_root = Path(epic.root).expanduser().resolve()
        eff_streams = (
            configured_streams
            if configured_streams is not None
            else cns_privacy._load_all_configured_streams(resolved_root)
        )
        owning_st = cns_privacy._resolve_stream_for_epic(ep_root, resolved_root, eff_streams)
    except Exception:  # noqa: BLE001 — fail closed on stream resolution errors
        return True, False, "local_private", "local_private"
    if not isinstance(owning_st, dict):
        return False, False, "", ""
    st_vis_raw = owning_st.get("_normalized_visibility")
    if st_vis_raw is None:
        st_vis_raw = owning_st.get("visibility")
    st_vis_norm = str(st_vis_raw or "").strip().lower() if st_vis_raw is not True else "private"
    st_is_lp = cns_privacy._is_truthy_private_flag(owning_st.get("private", False)) or st_vis_norm in ("private", "local_private")
    st_is_rp = st_vis_norm in ("repo_private", "tracked")
    st_scope_raw = str(owning_st.get("scope_id") or "").strip().lower()
    return st_is_lp, st_is_rp, st_vis_norm, st_scope_raw


_SCOPE_CONFLICT = "__cns_scope_conflict__"


def _viewer_can_see_scope(viewer: Any, scope_id: str | None) -> bool:
    """Return False for ``None`` or ``_SCOPE_CONFLICT``; never expose boundary conflicts."""
    if not scope_id or scope_id == _SCOPE_CONFLICT:
        return False
    return bool(viewer.can_see(scope_id))


def _normalize_sidecar_scope_map(
    raw_map: Mapping[str, str] | None,
    cs_git_mod: Any,
) -> dict[str, str]:
    """Normalize sidecar keys with ``.strip('/')`` and merge duplicates preserving ``_SCOPE_CONFLICT``."""
    if not raw_map:
        return {}
    out: dict[str, str] = {}
    for k, v in raw_map.items():
        if not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip():
            raise ValueError("Invalid sidecar scope entry")
        norm_k = k.replace("\\", "/").strip("/")
        if not norm_k:
            raise ValueError("Empty sidecar scope key")
        norm_v = _SCOPE_CONFLICT if v == _SCOPE_CONFLICT else cs_git_mod.normalize_scope_id(v)
        prev = out.get(norm_k)
        out[norm_k] = cs_git_mod._clamp_boundary_scope(prev, norm_v) if prev is not None else norm_v
    return out


def _mount_scope_floor_for_path(
    target_path: Path,
    mount_scope_roots: Sequence[tuple[Path, str]] | None,
    *,
    repo_root: Path | None,
    cs_git_mod: Any,
) -> str | None:
    """Return boundary-clamped mount ``default_scope`` floor covering ``target_path``.

    Skips root ``storage.default_scope`` entries (``mr == repo_root``) for
    ``_is_local_private_rel`` paths (``.cns-local/``, ``.eos-local/``, ``.cns-board/``,
    ``.eos-board/``, ``.cns-chat/``, ``.eos-chat/``, ``internal/private/``) and
    ``internal/founder-private/``, preserving ``_SCOPE_CONFLICT`` across overlapping mounts.
    """
    if not mount_scope_roots:
        return None
    try:
        tp_res = target_path.expanduser().resolve()
    except OSError:
        return _SCOPE_CONFLICT
    repo_res: Path | None = None
    if repo_root is not None:
        try:
            repo_res = Path(repo_root).expanduser().resolve()
        except OSError:
            return _SCOPE_CONFLICT
    eff: str | None = None
    for mr, m_scope in mount_scope_roots:
        try:
            mr_res = Path(mr).expanduser().resolve()
        except OSError:
            return _SCOPE_CONFLICT
        if tp_res == mr_res or tp_res.is_relative_to(mr_res):
            if repo_res is not None and mr_res == repo_res and tp_res.is_relative_to(repo_res):
                rel_posix = tp_res.relative_to(repo_res).as_posix()
                if cs_git_mod._is_local_private_rel(rel_posix) or rel_posix.startswith("internal/founder-private/") or rel_posix == "internal/founder-private":
                    continue
            norm_ms = _SCOPE_CONFLICT if m_scope == _SCOPE_CONFLICT else cs_git_mod.normalize_scope_id(m_scope)
            eff = norm_ms if eff is None else cs_git_mod._clamp_boundary_scope(eff, norm_ms)
    return eff


def _sidecar_epic_scope_floor_strict(
    epic: Any,
    sidecar_map: Mapping[str, str] | None,
    *,
    repo_root: Path | None,
    cs_git_mod: Any,
) -> str | None:
    """Clamp epic-level entries in ``sidecar_map`` preserving ``_SCOPE_CONFLICT``."""
    if not sidecar_map or repo_root is None:
        return None
    rel_cands: list[str] = []
    seen: set[str] = set()

    def _add(rel_posix: str) -> None:
        norm = rel_posix.replace("\\", "/").strip("/")
        if norm and norm not in seen:
            seen.add(norm)
            rel_cands.append(norm)

    try:
        repo_res = Path(repo_root).expanduser().resolve()
        ep_res = Path(epic.root).expanduser().resolve()
        if ep_res.is_relative_to(repo_res):
            ep_rel = ep_res.relative_to(repo_res).as_posix()
            _add(ep_rel)
            _add(f"{ep_rel}/_cns/EPIC.md")
            _add(f"{ep_rel}/_eos/EPIC.md")
            _add(f"{ep_rel}/EPIC.md")
        meta_dir = getattr(epic, "meta_dir", getattr(epic, "eos", None))
        if meta_dir is not None:
            md_res = (Path(meta_dir) / "EPIC.md").expanduser().resolve()
            if md_res.is_relative_to(repo_res):
                _add(md_res.relative_to(repo_res).as_posix())
    except OSError:
        return _SCOPE_CONFLICT

    eff: str | None = None
    for cand in rel_cands:
        vals: list[str] = []
        v_hit = sidecar_map.get(cand)
        if v_hit:
            vals.append(v_hit)
        if "/_cns/" in cand:
            v_alt = sidecar_map.get(cand.replace("/_cns/", "/_eos/", 1))
            if v_alt:
                vals.append(v_alt)
        elif "/_eos/" in cand:
            v_alt = sidecar_map.get(cand.replace("/_eos/", "/_cns/", 1))
            if v_alt:
                vals.append(v_alt)
        for raw_v in vals:
            try:
                norm_v = _SCOPE_CONFLICT if raw_v == _SCOPE_CONFLICT else cs_git_mod.normalize_scope_id(raw_v)
            except Exception:  # noqa: BLE001 — fail closed on invalid sidecar scope token
                return _SCOPE_CONFLICT
            eff = norm_v if eff is None else cs_git_mod._clamp_boundary_scope(eff, norm_v)
    return eff


def _resolve_epic_effective_scope(
    epic: Any,
    ep_meta: dict[str, Any],
    *,
    repo_root: Path | None,
    policy: dict[str, Any] | None = None,
    configured_streams: list[dict[str, Any]] | None = None,
    streams_mod: Any = None,
    mount_scope_roots: Sequence[tuple[Path, str]] | None = None,
    mount_scope_ok: bool | None = None,
    sidecar_map: Mapping[str, str] | None = None,
    sidecar_failed: bool = False,
) -> tuple[bool, str]:
    """Return ``(ep_is_local_private, ep_scope_id)`` including EPIC.md, owning stream, mounts, and sidecar."""
    if sidecar_failed or mount_scope_ok is False:
        return True, _SCOPE_CONFLICT
    if streams_mod is None:
        try:
            import streams as streams_mod
        except ImportError:
            from . import streams as streams_mod
    try:
        import cns_storage_git as _cs_git_bl
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_git as _cs_git_bl

    eff_mount_roots: Sequence[tuple[Path, str]] | None = mount_scope_roots
    eff_sidecar_map: Mapping[str, str] | None = sidecar_map
    repo_res: Path | None = None
    if repo_root is not None:
        try:
            repo_res = Path(repo_root).expanduser().resolve()
        except OSError:
            return True, _SCOPE_CONFLICT
        if eff_mount_roots is None and mount_scope_ok is None and hasattr(streams_mod, "_load_mount_scope_roots"):
            try:
                m_ok, loaded_mounts = streams_mod._load_mount_scope_roots(repo_res)
            except Exception:  # noqa: BLE001 — fail closed on mount config errors
                return True, _SCOPE_CONFLICT
            if not m_ok:
                return True, _SCOPE_CONFLICT
            eff_mount_roots = loaded_mounts
        if eff_sidecar_map is None and hasattr(streams_mod, "_load_sidecar_scope_map"):
            try:
                raw_sc = streams_mod._load_sidecar_scope_map(repo_res)
                eff_sidecar_map = _normalize_sidecar_scope_map(raw_sc, _cs_git_bl)
            except Exception:  # noqa: BLE001 — fail closed on sidecar errors
                return True, _SCOPE_CONFLICT
        elif eff_sidecar_map is not None:
            try:
                eff_sidecar_map = _normalize_sidecar_scope_map(eff_sidecar_map, _cs_git_bl)
            except Exception:  # noqa: BLE001 — fail closed on invalid sidecar map
                return True, _SCOPE_CONFLICT

    st_is_lp, st_is_rp, st_vis_norm, st_scope_raw = _resolve_owning_stream_scope(
        epic, repo_root=repo_res, configured_streams=configured_streams
    )
    ep_vis_raw = ep_meta.get("visibility")
    ep_vis_norm = str(ep_vis_raw or "").strip().lower() if ep_vis_raw is not True else "private"
    ep_explicit_scope = str(ep_meta.get("scope_id") or "").strip().lower()
    ep_priv_raw = ep_meta.get("private")
    ep_is_priv_raw = ep_meta.get("is_private")
    ep_meta_is_priv = bool(
        ep_priv_raw is True
        or (isinstance(ep_priv_raw, str) and ep_priv_raw.strip().lower() in ("true", "yes", "1"))
        or ep_is_priv_raw is True
        or (isinstance(ep_is_priv_raw, str) and ep_is_priv_raw.strip().lower() in ("true", "yes", "1"))
        or ep_vis_raw is True
        or ep_vis_norm in ("private", "local_private")
        or ep_explicit_scope == "local_private"
    )
    ep_part_priv = bool(
        _is_epic_in_private_partition(
            epic,
            repo_root=repo_res,
            policy=policy,
            configured_streams=configured_streams,
        )
    )
    ep_is_priv = bool(ep_part_priv or st_is_lp or ep_meta_is_priv)
    try:
        ep_scope = streams_mod._derive_item_scope_id(
            explicit_scope=ep_meta.get("scope_id") or (st_scope_raw or None),
            visibility=ep_meta.get("visibility") or (st_vis_norm or None),
            is_private=ep_is_priv,
        )
        if ep_vis_norm and cns_privacy._is_isolated_visibility(ep_vis_norm):
            ep_scope = _cs_git_bl._clamp_boundary_scope(
                ep_scope, _cs_git_bl.normalize_scope_id(ep_vis_norm)
            )
        elif ep_vis_norm and ep_vis_norm not in ("public", "repo_private", "tracked", "private", "local_private"):
            ep_scope = _cs_git_bl._clamp_boundary_scope(ep_scope, "local_private")
        if ep_explicit_scope:
            ep_scope = _cs_git_bl._clamp_boundary_scope(
                ep_scope, _cs_git_bl.normalize_scope_id(ep_explicit_scope)
            )
        if ep_is_priv:
            ep_scope = _cs_git_bl._clamp_boundary_scope(ep_scope, "local_private")
        elif (st_is_rp or ep_vis_norm in ("repo_private", "tracked")) and ep_scope == "public":
            ep_scope = "repo_private"
        st_is_iso = cns_privacy._is_isolated_visibility(st_vis_norm)
        if st_is_iso:
            ep_scope = _cs_git_bl._clamp_boundary_scope(
                ep_scope, _cs_git_bl.normalize_scope_id(st_vis_norm)
            )
        elif st_vis_norm and st_vis_norm not in ("public", "repo_private", "tracked", "private", "local_private"):
            ep_scope = _cs_git_bl._clamp_boundary_scope(ep_scope, "local_private")
        if st_scope_raw and st_scope_raw != "public":
            ep_scope = _cs_git_bl._clamp_boundary_scope(
                ep_scope, _cs_git_bl.normalize_scope_id(st_scope_raw)
            )
        if st_is_lp:
            ep_scope = _cs_git_bl._clamp_boundary_scope(ep_scope, "local_private")
        if eff_mount_roots and repo_res is not None:
            mnt_floor = _mount_scope_floor_for_path(
                Path(epic.root),
                eff_mount_roots,
                repo_root=repo_res,
                cs_git_mod=_cs_git_bl,
            )
            if mnt_floor:
                ep_scope = _cs_git_bl._clamp_boundary_scope(ep_scope, mnt_floor)
        if repo_res is not None:
            try:
                import cns_storage as _cs_reg_bl
            except ImportError:  # pragma: no cover
                from . import cns_storage as _cs_reg_bl  # type: ignore[no-redef]
            reg_bl = _cs_reg_bl.StoreRegistry.for_repo(repo_res)
            bound_mid = reg_bl.mount_for_epic(str(epic.name))
            if bound_mid and bound_mid != _cs_reg_bl.DEFAULT_MOUNT and reg_bl.has_mount(bound_mid):
                bm_scope = reg_bl.get_mount(bound_mid).default_scope
                ep_scope = _cs_git_bl._clamp_boundary_scope(
                    ep_scope, _cs_git_bl.normalize_scope_id(bm_scope)
                )
        if eff_sidecar_map and repo_res is not None:
            sc_floor = _sidecar_epic_scope_floor_strict(
                epic,
                eff_sidecar_map,
                repo_root=repo_res,
                cs_git_mod=_cs_git_bl,
            )
            if sc_floor:
                ep_scope = _cs_git_bl._clamp_boundary_scope(ep_scope, sc_floor)
    except Exception:  # noqa: BLE001 — fail closed on scope normalization/clamping errors
        return True, _SCOPE_CONFLICT
    ep_is_priv = ep_scope in ("local_private", _SCOPE_CONFLICT)
    if ep_scope in ("public", "repo_private") and ep_meta:
        try:
            ep_pol_lp = bool(
                cns_privacy.card_has_local_private_policy(
                    ep_meta,
                    repo_res,
                    epic_root=getattr(epic, "root", None),
                    policy=policy,
                )
            )
        except Exception:  # noqa: BLE001 — fail closed on privacy policy check errors
            ep_pol_lp = True
        if ep_pol_lp:
            ep_scope = "local_private"
            ep_is_priv = True
    return ep_is_priv, ep_scope


def _resolve_card_effective_scope(
    epic: Any,
    card: Any,
    ep_scope_id: str,
    *,
    repo_root: Path | None,
    policy: dict[str, Any] | None = None,
    streams_mod: Any = None,
    sidecar_map: dict[str, str] | None = None,
    sidecar_failed: bool = False,
) -> str:
    """Return effective scope for ``card``, clamping explicit/sidecar/epic boundaries before policy tags."""
    if sidecar_failed:
        return _SCOPE_CONFLICT
    if streams_mod is None:
        try:
            import streams as streams_mod
        except ImportError:
            from . import streams as streams_mod
    try:
        import cns_storage_git as _cs_git_bl
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_git as _cs_git_bl

    c_meta = card.meta if isinstance(getattr(card, "meta", None), dict) else {}
    c_vis_raw = c_meta.get("visibility")
    c_vis = "private" if c_vis_raw is True else str(c_vis_raw or "").strip().lower()
    c_attr_scope = getattr(card, "scope_id", None)
    c_raw_sc = str(c_meta.get("scope_id") or "").strip()
    c_priv_raw = c_meta.get("private")
    c_is_priv_raw = c_meta.get("is_private")
    c_explicit_lp = bool(
        ep_scope_id == "local_private"
        or c_priv_raw is True
        or (isinstance(c_priv_raw, str) and c_priv_raw.strip().lower() in ("true", "yes", "1"))
        or c_is_priv_raw is True
        or (isinstance(c_is_priv_raw, str) and c_is_priv_raw.strip().lower() in ("true", "yes", "1"))
        or c_vis_raw is True
        or c_vis in ("private", "local_private", "true", "yes", "1")
        or c_raw_sc.lower() in ("local_private", "private")
        or str(c_attr_scope or "").strip().lower() in ("local_private", "private")
    )
    c_scope_id = streams_mod._derive_item_scope_id(
        explicit_scope=c_attr_scope or c_raw_sc or None,
        visibility=c_vis or ("local_private" if c_explicit_lp else None),
        is_private=c_explicit_lp,
    )
    try:
        if c_attr_scope:
            norm_attr = _SCOPE_CONFLICT if str(c_attr_scope) == _SCOPE_CONFLICT else _cs_git_bl.normalize_scope_id(str(c_attr_scope))
            c_scope_id = _cs_git_bl._clamp_boundary_scope(c_scope_id, norm_attr)
        if c_raw_sc:
            norm_raw = _SCOPE_CONFLICT if c_raw_sc == _SCOPE_CONFLICT else _cs_git_bl.normalize_scope_id(c_raw_sc)
            c_scope_id = _cs_git_bl._clamp_boundary_scope(c_scope_id, norm_raw)
        if c_explicit_lp:
            c_scope_id = _cs_git_bl._clamp_boundary_scope(c_scope_id, "local_private")
        if cns_privacy._is_isolated_visibility(c_vis):
            c_scope_id = _cs_git_bl._clamp_boundary_scope(
                c_scope_id, _cs_git_bl.normalize_scope_id(c_vis)
            )
        elif c_vis and c_vis not in ("public", "repo_private", "tracked", "private", "local_private", "true", "yes", "1"):
            c_scope_id = _cs_git_bl._clamp_boundary_scope(c_scope_id, "local_private")
    except Exception:  # noqa: BLE001 — fail closed on invalid explicit card scope
        return _SCOPE_CONFLICT
    c_path = getattr(card, "path", None)
    if c_path is not None and repo_root is not None and sidecar_map:
        try:
            cp_res = Path(c_path).resolve()
            repo_res = Path(repo_root).resolve()
            if cp_res.is_relative_to(repo_res):
                rel_cp = cp_res.relative_to(repo_res).as_posix().strip("/")
                norm_sc_map = _normalize_sidecar_scope_map(sidecar_map, _cs_git_bl)
                sc_val = norm_sc_map.get(rel_cp)
                alt_val: str | None = None
                if "/_cns/" in rel_cp:
                    alt_val = norm_sc_map.get(rel_cp.replace("/_cns/", "/_eos/", 1))
                elif "/_eos/" in rel_cp:
                    alt_val = norm_sc_map.get(rel_cp.replace("/_eos/", "/_cns/", 1))
                if sc_val:
                    c_scope_id = _cs_git_bl._clamp_boundary_scope(c_scope_id, sc_val)
                if alt_val:
                    c_scope_id = _cs_git_bl._clamp_boundary_scope(c_scope_id, alt_val)
        except Exception:  # noqa: BLE001 — fail closed on sidecar lookup errors
            return _SCOPE_CONFLICT
    c_scope_id = _cs_git_bl._clamp_boundary_scope(ep_scope_id, c_scope_id)
    if c_scope_id in ("public", "repo_private"):
        try:
            c_pol_lp = bool(
                cns_privacy.card_has_local_private_policy(
                    c_meta, repo_root, epic_root=getattr(epic, "root", None), policy=policy
                )
            )
        except Exception:  # noqa: BLE001 — fail closed on privacy policy check errors
            c_pol_lp = True
        if c_pol_lp:
            c_scope_id = "local_private"
        elif c_scope_id == "public":
            try:
                c_pol_rp = bool(
                    cns_privacy.card_matches_private_policy(
                        card_meta=c_meta, policy=policy, repo_root=repo_root
                    )
                )
            except Exception:  # noqa: BLE001 — fail closed on privacy policy check errors
                c_pol_rp = True
            if c_pol_rp:
                c_scope_id = "repo_private"
    return c_scope_id


def _is_card_in_private_partition(
    ep_is_private: bool,
    card: Any,
    *,
    policy: dict[str, Any] | None = None,
    repo_root: Path | None = None,
) -> bool:
    """Return True if ``card`` belongs to the private partition (fail-closed)."""
    if ep_is_private:
        return True
    try:
        vis = card.opt("visibility")
        if vis and cns_privacy.is_private_visibility(vis, include_repo_private=True):
            return True
        return bool(
            cns_privacy.card_matches_private_policy(
                visibility=vis,
                stream_id=card.opt("stream"),
                tags=card.lst("tags"),
                card_meta=card.meta,
                policy=policy,
                repo_root=repo_root,
            )
        )
    except Exception:  # noqa: BLE001 - fail closed on privacy check errors
        return True


def _scan_overlap_partition(
    *,
    open_deferred: list[tuple[Any, Any, set[str], set[str]]],
    complete_epics: list[Any],
    complete_epic_prose: dict[str, str],
    complete_done_cards: list[tuple[Any, Any, set[str], set[str]]],
    epic_mod: Any,
    complete_epic_sources: dict[str, list[tuple[str, str]]] | None = None,
) -> list[dict[str, Any]]:
    """Run shipped-backlog overlap matching strictly within a single visibility partition."""
    if not open_deferred or (not complete_epics and not complete_done_cards):
        return []

    # Dynamic partition-scoped epic document-frequency suppression: on multi-epic repos
    # (>= 5 epics in partition), automatically filter out ubiquitous repo-wide taxonomy
    # tags and boilerplate title nouns without needing per-repo hardcoded wordlists.
    tag_epics: dict[str, set[str]] = {}
    tok_epics: dict[str, set[str]] = {}
    all_partition_epics: set[str] = {cep.name for cep in complete_epics}
    for ep_obj, _card_obj, toks, tags in (*open_deferred, *complete_done_cards):
        ep_name = ep_obj.name
        all_partition_epics.add(ep_name)
        for t in tags:
            tag_epics.setdefault(t, set()).add(ep_name)
        for w in toks:
            tok_epics.setdefault(w, set()).add(ep_name)

    ubiquitous_tags: set[str] = set()
    ubiquitous_tokens: set[str] = set()
    total_epics = len(all_partition_epics)
    if total_epics >= 5:
        tag_df_cap = min(4, max(3, int(total_epics * 0.15)))
        tok_df_cap = min(5, max(4, int(total_epics * 0.15)))
        ubiquitous_tags = {t for t, eps in tag_epics.items() if len(eps) >= tag_df_cap}
        ubiquitous_tokens = {w for w, eps in tok_epics.items() if len(eps) >= tok_df_cap}

    findings: list[dict[str, Any]] = []
    for dep_ep, d_card, raw_d_tokens, raw_d_tags in open_deferred:
        d_tokens = raw_d_tokens - ubiquitous_tokens
        d_tags = raw_d_tags - ubiquitous_tags
        d_uid = f"{dep_ep.name}/{d_card.id}"
        is_global_backlog_id = bool(_IDE_ID_RE.fullmatch(d_card.id))
        if is_global_backlog_id:
            id_pat = re.compile(
                rf"(?:\b{re.escape(dep_ep.name)}/|(?<![A-Za-z0-9_/-])){re.escape(d_card.id)}(?![A-Za-z0-9_-])"
            )
        else:
            id_pat = re.compile(
                rf"\b{re.escape(dep_ep.name)}/{re.escape(d_card.id)}(?![A-Za-z0-9_-])"
            )
        matched_targets: list[str] = []
        match_reasons: list[str] = []

        # 1. Explicit citation check inside completed epics in the same partition.
        # Epic-level negation precedence: if ANY citing line in `cep` declares the deferred
        # card out-of-scope / still deferred / untouched, skip `cep` so secondary alignment
        # mentions in the same epic do not emit a false positive.
        for cep in complete_epics:
            if cep.name == dep_ep.name:
                continue
            if complete_epic_sources is not None and cep.name in complete_epic_sources:
                sources = complete_epic_sources[cep.name]
            else:
                sources = [(cep.name, complete_epic_prose.get(cep.name, ""))]
            epic_negated = False
            positive_ref: str | None = None
            for src_ref, src_text in sources:
                for line in src_text.splitlines():
                    if not id_pat.search(line):
                        continue
                    if _NEGATED_CITE_CONTEXT_RE.search(line):
                        epic_negated = True
                        break
                    if positive_ref is None or ("/" not in positive_ref and "/" in src_ref):
                        positive_ref = src_ref
                if epic_negated:
                    break
            if epic_negated or positive_ref is None:
                continue
            matched_targets.append(positive_ref)
            cited_label = d_card.id if is_global_backlog_id else d_uid
            match_reasons.append(f"{positive_ref} explicitly cites {cited_label}")

        # 2. High-confidence deterministic tag + title-keyword overlap against done cards in the same partition
        for cep, c_card, raw_c_tokens, raw_c_tags in complete_done_cards:
            c_tokens = raw_c_tokens - ubiquitous_tokens
            c_tags = raw_c_tags - ubiquitous_tags
            c_uid = f"{cep.name}/{c_card.id}"
            shared_tokens = d_tokens & c_tokens
            shared_tags = d_tags & c_tags
            union_tokens = d_tokens | c_tokens
            jaccard = (len(shared_tokens) / len(union_tokens)) if union_tokens else 0.0
            min_len = min(len(d_tokens), len(c_tokens))
            overlap_ratio = (len(shared_tokens) / min_len) if min_len else 0.0

            high_tag_and_title = len(shared_tags) >= 2 and len(shared_tokens) >= 2 and jaccard >= 0.25
            high_title_only = len(shared_tokens) >= 4 and overlap_ratio >= 0.45
            if high_tag_and_title or high_title_only:
                matched_targets.append(c_uid)
                detail_bits: list[str] = []
                if shared_tags:
                    detail_bits.append(f"tags={sorted(shared_tags)}")
                if shared_tokens:
                    detail_bits.append(f"keywords={sorted(shared_tokens)[:5]}")
                match_reasons.append(f"{c_uid} ({'; '.join(detail_bits)})")

        if matched_targets:
            unique_targets = list(dict.fromkeys(matched_targets))
            unique_reasons = list(dict.fromkeys(match_reasons))
            first_card_target = next((t for t in unique_targets if "/" in t), None)
            moved_to_target = first_card_target if first_card_target is not None else f"{unique_targets[0]}/<CARD_ID>"
            findings.append({
                "code": "warn_shipped_backlog_overlap",
                "verdict": "warn_shipped_backlog_overlap",
                "path": _safe_card_display(dep_ep, d_card),
                "uid": d_uid,
                "card_id": d_card.id,
                "title": d_card.title,
                "matched_targets": unique_targets,
                "reasons": unique_reasons,
                "summary": (
                    f"Open deferred card {d_uid} ({d_card.title!r}) overlaps shipped work in "
                    f"{', '.join(unique_targets[:3])}: {'; '.join(unique_reasons[:2])}."
                ),
                "recommendation": (
                    f"If already shipped, close {d_uid} via "
                    f"`python3 {epic_mod.EPIC_TOOL} status {d_card.id} moved --moved-to {moved_to_target} "
                    f"--epic {dep_ep.display(dep_ep.root)} --note \"Already shipped\"` (or promote/drop)."
                ),
            })

    return findings


def audit_overlap_with_decisions(
    candidate_pairs: Sequence[Mapping[str, Any]],
    *,
    partition_scope: str = "public",
    engine: Any | None = None,
    repo_root: Path | str | None = None,
    policy_ctx: Mapping[str, Any] | None = None,
    shadow_mode: bool = True,
    max_egress_rank: str = "any",
    noul_threshold: float = 0.70,
    min_confidence: float = 0.65,
    kill_switch_clear: bool = True,
    budget_ok: bool = True,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Post-lexical Shadow-First semantic duplicate/already-shipped audit (advisory only).

    Enforces strict single-partition visibility isolation:
      - ``local_private`` (or unknown/opaque) partitions stay ``$0`` lexical and
        never invoke remote decision providers.
      - Mixed-scope ``candidate_pairs`` are rejected fail-closed with ``ValueError``.
      - ``evaluate_backlog_promotion_gate`` remains 100% deterministic NEVER-AI.
    """
    norm_scope = str(partition_scope or "local_private").strip().lower()
    if norm_scope not in ("public", "repo_private", "private", "local_private"):
        norm_scope = "local_private"

    pairs = list(candidate_pairs or ())
    if not pairs:
        return {
            "ok": True,
            "partition_scope": norm_scope,
            "shadow_mode": bool(shadow_mode),
            "advisory_only": True,
            "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
            "trust_tier": cns_decisions.DECISION_TRUST_TIER,
            "gate_verdict": "shadow_log_only" if shadow_mode else "allow_advisory_pass",
            "provider": "deterministic_fallback",
            "model": "offline-fallback",
            "candidates_evaluated": 0,
            "advisory_matches": [],
            "cost_usd": 0.0,
            "output_tokens": 0,
            "skipped_reason": "no_candidates",
        }

    # Strict single-partition isolation check across all candidate pairs.
    for idx, pair in enumerate(pairs):
        if not isinstance(pair, Mapping):
            raise ValueError(f"candidate_pairs[{idx}] must be a mapping")
        for key in ("deferred_scope", "done_scope"):
            raw_s = pair.get(key)
            if raw_s is not None and str(raw_s).strip():
                pair_scope = str(raw_s).strip().lower()
                if pair_scope != norm_scope:
                    raise ValueError(
                        f"Mixed visibility partition refused at candidate_pairs[{idx}]: "
                        f"{key}={pair_scope!r} != partition_scope={norm_scope!r}"
                    )

    if norm_scope == "local_private":
        gate_v = cns_decisions.evaluate_decision_gate(
            det_verdict="allow",
            kill_switch_clear=kill_switch_clear,
            privacy_egress_ok=False,
            budget_ok=budget_ok,
            engine_ok=False,
            calibrated_ok=False,
            shadow_mode=shadow_mode,
            band="abstain",
            confidence_ok=False,
            action_is_autonomous=False,
        )
        return {
            "ok": not gate_v.startswith("deny_"),
            "partition_scope": norm_scope,
            "shadow_mode": bool(shadow_mode),
            "advisory_only": True,
            "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
            "trust_tier": cns_decisions.DECISION_TRUST_TIER,
            "gate_verdict": gate_v,
            "provider": "lexical_only",
            "model": "offline-lexical",
            "candidates_evaluated": 0,
            "advisory_matches": [],
            "cost_usd": 0.0,
            "output_tokens": 0,
            "skipped_reason": "local_private_lexical_only",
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
            "partition_scope": norm_scope,
            "shadow_mode": bool(shadow_mode),
            "advisory_only": True,
            "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
            "trust_tier": cns_decisions.DECISION_TRUST_TIER,
            "egress_rank": eff_rank,
            "gate_verdict": gate_v,
            "provider": str(getattr(eff_engine, "provider", "unknown")),
            "model": str(getattr(eff_engine, "model", "unknown")),
            "candidates_evaluated": 0,
            "advisory_matches": [],
            "cost_usd": 0.0,
            "output_tokens": 0,
            "skipped_reason": reason,
        }

    batch_pairs = pairs[: cns_decisions.DECISION_MAX_QUESTIONS]
    lines: list[str] = []
    questions: list[cns_decisions.NoulQuestion] = []
    for idx, pair in enumerate(batch_pairs):
        def_uid = str(pair.get("deferred_uid") or f"deferred_{idx}").strip()
        def_title = str(pair.get("deferred_title") or "").strip()
        done_uid = str(pair.get("done_uid") or f"done_{idx}").strip()
        done_title = str(pair.get("done_title") or "").strip()
        lines.append(f"[{idx}] deferred={def_uid} ({def_title}) | done={done_uid} ({done_title})")
        questions.append(
            cns_decisions.NoulQuestion(
                id=f"dup_{idx}",
                instructions=(
                    f"For pair [{idx}], is deferred item {def_uid} semantically duplicated or "
                    f"already shipped by completed item {done_uid}?"
                ),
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
        scope_id=norm_scope,
        policy_ctx=ctx,
        max_egress_rank=eff_rank,
        contains_free_text_external=False,
        timeout_s=eff_timeout,
        kind="backlog_overlap",
    )

    advisory_matches: list[dict[str, Any]] = []
    any_high_match = False
    all_conf_ok = bool(res.ok and res.answers)
    for idx, pair in enumerate(batch_pairs):
        ans = res.answers.get(f"dup_{idx}")
        if not isinstance(ans, cns_decisions.NoulAnswer):
            all_conf_ok = False
            continue
        conf_ok = ans.confidence >= float(min_confidence)
        if not conf_ok:
            all_conf_ok = False
        is_dup = bool(res.calibrated and conf_ok and ans.noul >= float(noul_threshold))
        if is_dup:
            any_high_match = True
            advisory_matches.append(
                {
                    "code": "advisory_semantic_backlog_overlap",
                    "deferred_uid": str(pair.get("deferred_uid") or f"deferred_{idx}"),
                    "done_uid": str(pair.get("done_uid") or f"done_{idx}"),
                    "noul": round(ans.noul, 6),
                    "confidence": round(ans.confidence, 6),
                    "shadow_only": bool(shadow_mode),
                    "trust_tier": cns_decisions.DECISION_TRUST_TIER,
                    "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
                }
            )

    band = "abstain" if not res.ok else ("hold" if any_high_match else "pass")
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
            seam="backlog_overlap",
            gate_verdict=gate_v,
        )

    return {
        "ok": (not gate_v.startswith("deny_")) if shadow_mode else bool(res.ok),
        "partition_scope": norm_scope,
        "shadow_mode": bool(shadow_mode),
        "advisory_only": True,
        "mutation_authority": cns_decisions.DECISION_MUTATION_AUTHORITY,
        "trust_tier": cns_decisions.DECISION_TRUST_TIER,
        "egress_rank": eff_rank,
        "gate_verdict": gate_v,
        "provider": res.provider,
        "model": res.model,
        "calibrated": bool(res.calibrated),
        "status": res.status,
        "candidates_evaluated": len(batch_pairs),
        "advisory_matches": advisory_matches,
        "cost_usd": float(res.cost_usd),
        "input_tokens": int(res.input_tokens),
        "output_tokens": 0,
        "input_sha256": res.input_sha256,
        "questions_sha256": res.questions_sha256,
    }


def _scan_shipped_backlog_overlap(
    *,
    epics: list[Any],
    cards_by_epic: dict[str, dict[str, Any]],
    epic_status_by_id: dict[str, str],
    epic_mod: Any,
    repo_root: Path | None = None,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
) -> list[dict[str, Any]]:
    """Deterministic, zero-network scan of open deferred cards against completed epics.

    Enforces strict ViewerContext / PRIV-01 / PRIV-06 partitioning: public deferred cards are
    matched exclusively against public completed epics/cards, and private deferred cards are
    matched exclusively against private completed epics/cards (or skipped when hidden by
    ``viewer`` / ``exclude_private=True``).
    """
    import streams as _streams_bl

    eff_viewer = _streams_bl._resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    exclude_private = eff_viewer.is_static_export or eff_viewer.visible.issubset({"public"})
    eff_root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    if eff_root is None and epics:
        eff_root = _infer_repo_root(epics[0], epic_mod)

    policy = cns_privacy.load_privacy_policy(eff_root) if eff_root is not None else None
    configured_streams = cns_privacy._load_all_configured_streams(eff_root) if eff_root is not None else None

    epic_priv_by_root: dict[Path, bool] = {}
    for ep in epics:
        ep_res = Path(ep.root).expanduser().resolve()
        epic_priv_by_root[ep_res] = _is_epic_in_private_partition(
            ep,
            repo_root=eff_root,
            policy=policy,
            configured_streams=configured_streams,
        )

    deferred_epics = [
        ep
        for ep in epics
        if "DEFERRED" in ep.root.parts
        or any(
            not c.error and c.status == "deferred"
            for c in (cards_by_epic.get(ep.name) or {}).values()
        )
    ]
    complete_epics = [ep for ep in epics if epic_status_by_id.get(ep.name) == "complete"]
    if not deferred_epics or not complete_epics:
        return []

    pub_deferred: list[tuple[Any, Any, set[str], set[str]]] = []
    priv_deferred: list[tuple[Any, Any, set[str], set[str]]] = []
    seen_deferred_uids: set[str] = set()
    for dep_ep in deferred_epics:
        dep_is_priv = epic_priv_by_root.get(Path(dep_ep.root).expanduser().resolve(), True)
        for c in (cards_by_epic.get(dep_ep.name) or {}).values():
            if c.error or c.status != "deferred":
                continue
            uid = f"{dep_ep.name}/{c.id}"
            if uid in seen_deferred_uids:
                continue
            seen_deferred_uids.add(uid)
            c_is_priv = _is_card_in_private_partition(
                dep_is_priv,
                c,
                policy=policy,
                repo_root=eff_root,
            )
            entry = (
                dep_ep,
                c,
                _significant_title_tokens(c.title),
                _specific_tags(c.lst("tags")),
            )
            if c_is_priv:
                if not exclude_private:
                    priv_deferred.append(entry)
            else:
                pub_deferred.append(entry)

    if not pub_deferred and not priv_deferred:
        return []

    pub_complete_epics: list[Any] = []
    priv_complete_epics: list[Any] = []
    pub_epic_prose: dict[str, str] = {}
    priv_epic_prose: dict[str, str] = {}
    pub_epic_sources: dict[str, list[tuple[str, str]]] = {}
    priv_epic_sources: dict[str, list[tuple[str, str]]] = {}
    pub_done_cards: list[tuple[Any, Any, set[str], set[str]]] = []
    priv_done_cards: list[tuple[Any, Any, set[str], set[str]]] = []

    for cep in complete_epics:
        cep_is_priv = epic_priv_by_root.get(Path(cep.root).expanduser().resolve(), True)
        epic_md_text = ""
        epic_md = cep.eos / "EPIC.md"
        if epic_md.is_file():
            try:
                epic_md_text = epic_md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                epic_md_text = ""

        pub_parts: list[str] = [] if cep_is_priv else ([epic_md_text] if epic_md_text else [])
        priv_parts: list[str] = [epic_md_text] if (cep_is_priv and epic_md_text) else []
        pub_srcs: list[tuple[str, str]] = [] if cep_is_priv else ([(cep.name, epic_md_text)] if epic_md_text else [])
        priv_srcs: list[tuple[str, str]] = [(cep.name, epic_md_text)] if (cep_is_priv and epic_md_text) else []

        for cc in (cards_by_epic.get(cep.name) or {}).values():
            if cc.error or cc.status != "done":
                continue
            cc_is_priv = _is_card_in_private_partition(
                cep_is_priv,
                cc,
                policy=policy,
                repo_root=eff_root,
            )
            card_entry = (
                cep,
                cc,
                _significant_title_tokens(cc.title),
                _specific_tags(cc.lst("tags")),
            )
            card_text_blob = f"{cc.title}\n{cc.body}"
            c_uid = f"{cep.name}/{cc.id}"
            if cc_is_priv:
                if not exclude_private:
                    priv_parts.append(card_text_blob)
                    priv_srcs.append((c_uid, card_text_blob))
                    priv_done_cards.append(card_entry)
            else:
                pub_parts.append(card_text_blob)
                pub_srcs.append((c_uid, card_text_blob))
                pub_done_cards.append(card_entry)

        if cep_is_priv:
            if not exclude_private:
                priv_complete_epics.append(cep)
                priv_epic_prose[cep.name] = "\n".join(priv_parts)
                priv_epic_sources[cep.name] = priv_srcs
        else:
            pub_complete_epics.append(cep)
            pub_epic_prose[cep.name] = "\n".join(pub_parts)
            pub_epic_sources[cep.name] = pub_srcs
            if priv_parts and not exclude_private:
                priv_complete_epics.append(cep)
                priv_epic_prose[cep.name] = "\n".join(priv_parts)
                priv_epic_sources[cep.name] = priv_srcs

    findings = _scan_overlap_partition(
        open_deferred=pub_deferred,
        complete_epics=pub_complete_epics,
        complete_epic_prose=pub_epic_prose,
        complete_done_cards=pub_done_cards,
        epic_mod=epic_mod,
        complete_epic_sources=pub_epic_sources,
    )
    if not exclude_private and priv_deferred:
        findings.extend(
            _scan_overlap_partition(
                open_deferred=priv_deferred,
                complete_epics=priv_complete_epics,
                complete_epic_prose=priv_epic_prose,
                complete_done_cards=priv_done_cards,
                epic_mod=epic_mod,
                complete_epic_sources=priv_epic_sources,
            )
        )
    return findings


def validate_epic_promotion_links(
    epic: Any,
    cards: dict[str, Any],
    *,
    repo_root: Path | None = None,
    viewer: Any = None,
    epic_mod: Any | None = None,
) -> tuple[list[str], list[str]]:
    """Validate ``promoted_from`` and bidirectional ``moved_to`` links for ``epic``."""
    em = _resolve_epic_mod(epic_mod)
    eff_root = repo_root if repo_root is not None else _infer_repo_root(epic, em)
    if eff_root is None:
        return [], []

    eff_moved_re = em._effective_moved_to_re(eff_root)
    errors: list[str] = []
    warnings: list[str] = []

    all_epics = _discover_all_epics(eff_root, em)
    epics_by_id = {ep.name: ep for ep in all_epics}
    epics_by_id.setdefault(epic.name, epic)
    has_other_epics = any(ep.name != epic.name or ep.root.resolve() != epic.root.resolve() for ep in all_epics)

    policy_vl = cns_privacy.load_privacy_policy(eff_root)
    streams_vl = cns_privacy._load_all_configured_streams(eff_root)
    epic_scope_cache: dict[str, str] = {}

    def _epic_scope_for(ep_obj: Any) -> str:
        if ep_obj.name in epic_scope_cache:
            return epic_scope_cache[ep_obj.name]
        ep_m = _read_epic_meta_dict(ep_obj, em)
        _is_p, ep_sc = _resolve_epic_effective_scope(
            ep_obj,
            ep_m,
            repo_root=eff_root,
            policy=policy_vl,
            configured_streams=streams_vl,
        )
        epic_scope_cache[ep_obj.name] = ep_sc
        return ep_sc

    def _card_scope_for(ep_obj: Any, card_obj: Any) -> str:
        ep_sc = _epic_scope_for(ep_obj)
        return _resolve_card_effective_scope(
            ep_obj,
            card_obj,
            ep_sc,
            repo_root=eff_root,
            policy=policy_vl,
        )

    cards_cache: dict[str, dict[str, Any]] = {epic.name: cards}

    def _load_epic_cards(epic_id: str) -> dict[str, Any] | None:
        if epic_id in cards_cache:
            return cards_cache[epic_id]
        ep_obj = epics_by_id.get(epic_id)
        if ep_obj is None:
            folder = em.find_epic_folder(eff_root, epic_id)
            if folder is not None and ((folder / "_cns" / "work").is_dir() or (folder / "_eos" / "work").is_dir()):
                try:
                    ep_obj = em.load_epic(folder)
                except Exception:
                    ep_obj = None
        if ep_obj is None:
            try:
                try:
                    import cns_storage as _cs_vl
                except ImportError:  # pragma: no cover
                    from . import cns_storage as _cs_vl  # type: ignore[no-redef]
                reg_vl = _cs_vl.StoreRegistry.for_repo(eff_root)
                b_mid = reg_vl.mount_for_epic(epic_id)
                if b_mid and reg_vl.has_mount(b_mid):
                    ep_obj = em.Epic(eff_root / "specs" / epic_id)
            except Exception:
                ep_obj = None
        if ep_obj is None:
            return None
        epics_by_id[epic_id] = ep_obj
        loaded, _ = em.load_cards(ep_obj)
        if not loaded and epic_id not in {e.name for e in all_epics}:
            return None
        cards_cache[epic_id] = loaded
        return loaded

    for c in cards.values():
        if c.error:
            continue
        uid = f"{epic.name}/{c.id}"
        c_scope = _card_scope_for(epic, c)
        pf = c.opt("promoted_from")
        if pf:
            m = eff_moved_re.match(pf)
            if not m:
                # Schema validator already reports malformed promoted_from
                continue
            src_epic_id, src_card_id = m.group(1), m.group(2)
            if src_epic_id == epic.name:
                errors.append(f"{c.id}: promoted_from {pf!r} points at this same epic; promotion must cross epics")
                continue
            src_cards = _load_epic_cards(src_epic_id)
            if src_cards is None:
                if has_other_epics or (eff_root / "specs").is_dir():
                    errors.append(
                        f"{c.id}: promoted_from {pf!r} points to missing epic {src_epic_id} (error_mismatched_promotion_link)"
                    )
                else:
                    warnings.append(
                        f"{c.id}: source epic {src_epic_id} for promoted_from {pf!r} not found"
                    )
                continue
            src_card = src_cards.get(src_card_id)
            if src_card is None or src_card.error:
                src_ep_obj = epics_by_id.get(src_epic_id)
                ledger_rec = (
                    find_promoted_ledger_record(
                        src_ep_obj,
                        src_card_id,
                        repo_root=eff_root,
                        viewer=viewer,
                        epic_mod=em,
                    )
                    if src_ep_obj is not None
                    else None
                )
                if ledger_rec is not None:
                    rec_src_ep = str(ledger_rec.get("source_epic") or "").strip()
                    rec_dest_ep = str(ledger_rec.get("dest_epic") or "").strip()
                    rec_dest_id = str(ledger_rec.get("dest_id") or "").strip()
                    rec_sha = str(ledger_rec.get("source_sha256") or "").strip()
                    rec_tok = str(ledger_rec.get("moved_to_token") or "").strip()
                    src_ep_scope = _epic_scope_for(src_ep_obj)
                    direct_match = rec_src_ep == src_epic_id and rec_dest_ep == epic.name and rec_dest_id == c.id
                    narrowed_match = (
                        rec_src_ep == src_epic_id
                        and ledger_rec.get("has_private_companion") is True
                        and _scope_narrows(src_ep_scope, c_scope)
                        and rec_tok == cns_privacy.private_ref_token(uid)
                    )
                    if not rec_sha or not str(ledger_rec.get("promoted_at") or "").strip():
                        errors.append(
                            f"{c.id}: promoted_from {pf!r} matched compacted record in {src_epic_id}'s "
                            f"{PROMOTED_LEDGER_FILENAME} missing required provenance fields "
                            f"(error_mismatched_promotion_link)"
                        )
                    elif not (direct_match or narrowed_match):
                        errors.append(
                            f"{c.id}: promoted_from {pf!r} disagrees with compacted ledger record in "
                            f"{src_epic_id}'s {PROMOTED_LEDGER_FILENAME} "
                            f"(expected {uid!r}, got {rec_dest_ep}/{rec_dest_id}) "
                            f"(error_mismatched_promotion_link)"
                        )
                    continue
                errors.append(
                    f"{c.id}: promoted_from {pf!r} points to missing/unreadable card {src_card_id} in {src_epic_id} "
                    f"(error_mismatched_promotion_link)"
                )
                continue
            if src_card.status in em.OPEN_STATUSES:
                errors.append(
                    f"{c.id}: promoted_from {pf!r} has unclosed source card {pf} (status={src_card.status!r}; "
                    f"expected status: moved with moved_to: {uid}) (error_unclosed_promoted_source)"
                )
            else:
                src_ep_obj = epics_by_id.get(src_epic_id, epic)
                src_scope = _card_scope_for(src_ep_obj, src_card)
                src_mt = (src_card.opt("moved_to") or "").strip()
                accepted_mts = {uid}
                if _scope_narrows(src_scope, c_scope):
                    accepted_mts.add(cns_privacy.private_ref_token(uid))
                if src_card.status != "moved" or src_mt not in accepted_mts:
                    errors.append(
                        f"{c.id}: promoted_from {pf!r} disagrees with source card {pf} "
                        f"(status={src_card.status!r}, moved_to={src_card.opt('moved_to')!r}; expected moved_to={uid!r}) "
                        f"(error_mismatched_promotion_link)"
                    )

        if c.status == "moved":
            mt = c.opt("moved_to")
            if mt and _PRIVATE_REF_TOKEN_RE.match(mt.strip()):
                tok = mt.strip()
                for cand_ep in all_epics:
                    if cand_ep.name == epic.name:
                        continue
                    cand_cards = _load_epic_cards(cand_ep.name)
                    if not cand_cards:
                        continue
                    for cand_cid, cand_card in cand_cards.items():
                        if cand_card.error:
                            continue
                        cand_uid = f"{cand_ep.name}/{cand_cid}"
                        if cns_privacy.private_ref_token(cand_uid) != tok:
                            continue
                        cand_scope = _card_scope_for(cand_ep, cand_card)
                        if not _scope_narrows(c_scope, cand_scope):
                            errors.append(
                                f"{c.id}: moved_to {mt!r} uses redacted private-ref token for non-narrowed target "
                                f"(error_mismatched_promotion_link)"
                            )
                        else:
                            dest_pf = cand_card.opt("promoted_from")
                            if dest_pf and dest_pf not in (uid, c.id):
                                errors.append(
                                    f"{c.id}: moved_to {mt!r} conflicts with target card promoted_from value "
                                    f"(expected {uid!r}) (error_mismatched_promotion_link)"
                                )
            elif mt and eff_moved_re.match(mt):
                m_mt = eff_moved_re.match(mt)
                assert m_mt is not None
                dest_epic_id, dest_card_id = m_mt.group(1), m_mt.group(2)
                if dest_epic_id != epic.name:
                    dest_cards = _load_epic_cards(dest_epic_id)
                    if dest_cards is not None and dest_card_id in dest_cards and not dest_cards[dest_card_id].error:
                        dest_card = dest_cards[dest_card_id]
                        dest_pf = dest_card.opt("promoted_from")
                        if dest_pf and dest_pf not in (uid, c.id):
                            errors.append(
                                f"{c.id}: moved_to {mt!r} conflicts with target card promoted_from {dest_pf!r} "
                                f"(expected {uid!r}) (error_mismatched_promotion_link)"
                            )

    own_ledger_entries, own_ledger_errs = load_promoted_ledger_entries(
        epic,
        repo_root=eff_root,
        viewer=viewer,
        epic_mod=em,
    )
    errors.extend(own_ledger_errs)
    for rec in own_ledger_entries:
        rec_src_ep = str(rec.get("source_epic") or "").strip()
        rec_src_id = str(rec.get("source_id") or "").strip()
        rec_dest_ep = str(rec.get("dest_epic") or "").strip()
        rec_dest_id = str(rec.get("dest_id") or "").strip()
        if not rec_src_id:
            continue
        rec_src_uid = f"{rec_src_ep or epic.name}/{rec_src_id}"
        if rec.get("has_private_companion") is True:
            rec_tok = str(rec.get("moved_to_token") or "").strip()
            if rec_tok and _PRIVATE_REF_TOKEN_RE.match(rec_tok):
                src_ep_scope = _epic_scope_for(epic)
                for cand_ep in all_epics:
                    if cand_ep.name == epic.name:
                        continue
                    cand_cards = _load_epic_cards(cand_ep.name)
                    if not cand_cards:
                        continue
                    for cand_cid, cand_card in cand_cards.items():
                        if cand_card.error:
                            continue
                        cand_uid = f"{cand_ep.name}/{cand_cid}"
                        if cns_privacy.private_ref_token(cand_uid) != rec_tok:
                            continue
                        cand_scope = _card_scope_for(cand_ep, cand_card)
                        if not _scope_narrows(src_ep_scope, cand_scope):
                            errors.append(
                                f"{rec_src_id}: compacted ledger moved_to_token {rec_tok!r} uses redacted "
                                f"private-ref token for non-narrowed target (error_mismatched_promotion_link)"
                            )
                        else:
                            dest_pf = cand_card.opt("promoted_from")
                            if dest_pf and dest_pf not in (rec_src_uid, rec_src_id):
                                errors.append(
                                    f"{rec_src_id}: compacted ledger moved_to_token {rec_tok!r} conflicts with "
                                    f"target card promoted_from value (expected {rec_src_uid!r}) "
                                    f"(error_mismatched_promotion_link)"
                                )
            continue
        if not rec_dest_ep or not rec_dest_id or rec_dest_ep == epic.name:
            continue
        dest_ref = f"{rec_dest_ep}/{rec_dest_id}"
        mt_res = em.resolve_moved_to(
            epic,
            dest_ref,
            f"{rec_src_id} (promoted_ledger)",
            viewer=viewer,
            repo_root=eff_root,
        )
        errors.extend(mt_res.errors)
        warnings.extend(mt_res.warnings)
        dest_cards = _load_epic_cards(rec_dest_ep)
        if dest_cards is not None and rec_dest_id in dest_cards and not dest_cards[rec_dest_id].error:
            dest_card = dest_cards[rec_dest_id]
            dest_pf = dest_card.opt("promoted_from")
            if dest_pf and dest_pf not in (rec_src_uid, rec_src_id):
                errors.append(
                    f"{rec_src_id}: compacted ledger record -> {rec_dest_ep}/{rec_dest_id} conflicts with "
                    f"target card promoted_from {dest_pf!r} (expected {rec_src_uid!r}) "
                    f"(error_mismatched_promotion_link)"
                )

    return errors, warnings


def audit_backlog_reconciliation(
    repo_root: Path | str,
    *,
    strict: bool = False,
    include_shipped_overlap: bool = True,
    exclude_private: bool | None = None,
    viewer: Any = None,
    scopes: Any = None,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Run full cross-epic backlog promotion & reconciliation audit across ``repo_root``."""
    import streams as _streams_bl

    em = _resolve_epic_mod(epic_mod)
    root = Path(repo_root).expanduser().resolve()
    eff_viewer = _streams_bl._resolve_viewer_context(
        viewer=viewer,
        exclude_private=exclude_private,
        requested_scopes=scopes,
        default_exclude_private=False,
    )
    exclude_private = eff_viewer.is_static_export or eff_viewer.visible.issubset({"public"})
    eff_moved_re = em._effective_moved_to_re(root)
    policy = cns_privacy.load_privacy_policy(root)
    configured_streams = cns_privacy._load_all_configured_streams(root)
    import cns_storage_git as _cs_git_rec

    bl_sidecar_map: dict[str, str] = {}
    bl_sidecar_failed = False
    try:
        bl_sidecar_map = _normalize_sidecar_scope_map(
            _streams_bl._load_sidecar_scope_map(root), _cs_git_rec
        )
    except Exception:  # noqa: BLE001 — fail closed on symlink/corrupt sidecar
        bl_sidecar_failed = True
    bl_mount_ok = True
    bl_mount_roots: list[tuple[Path, str]] = []
    if hasattr(_streams_bl, "_load_mount_scope_roots"):
        try:
            bl_mount_ok, bl_mount_roots = _streams_bl._load_mount_scope_roots(root)
        except Exception:  # noqa: BLE001 — fail closed on invalid mount config
            bl_mount_ok = False
            bl_mount_roots = []

    raw_epics = _discover_all_epics(root, em)
    epics: list[Any] = []
    epics_by_id: dict[str, Any] = {}
    epic_scope_by_id: dict[str, str] = {}
    epic_status_by_id: dict[str, str] = {}
    cards_by_epic: dict[str, dict[str, Any]] = {}
    cards_by_uid: dict[str, tuple[Any, Any]] = {}
    cards_by_id: dict[str, list[tuple[Any, Any]]] = {}
    card_scope_by_uid: dict[str, str] = {}
    hidden_by_viewer_count = 0

    for ep in raw_epics:
        ep_meta = _read_epic_meta_dict(ep, em)
        ep_is_priv, ep_scope_id = _resolve_epic_effective_scope(
            ep,
            ep_meta,
            repo_root=root,
            policy=policy,
            configured_streams=configured_streams,
            streams_mod=_streams_bl,
            mount_scope_roots=bl_mount_roots,
            mount_scope_ok=bl_mount_ok,
            sidecar_map=bl_sidecar_map,
            sidecar_failed=bl_sidecar_failed,
        )
        if not _viewer_can_see_scope(eff_viewer, ep_scope_id):
            hidden_by_viewer_count += 1
            continue
        epics.append(ep)
        epics_by_id[ep.name] = ep
        epic_scope_by_id[ep.name] = ep_scope_id
        epic_status_by_id[ep.name] = _read_epic_status(ep, em)
        cards, _ = em.load_cards(ep, viewer=eff_viewer)
        filtered_cards: dict[str, Any] = {}
        for cid, c in cards.items():
            if getattr(c, "read_state", "readable") in ("locked", "redacted"):
                hidden_by_viewer_count += 1
                continue
            c_scope_id = ep_scope_id
            if not c.error:
                c_scope_id = _resolve_card_effective_scope(
                    ep,
                    c,
                    ep_scope_id,
                    repo_root=root,
                    policy=policy,
                    streams_mod=_streams_bl,
                    sidecar_map=bl_sidecar_map,
                    sidecar_failed=bl_sidecar_failed,
                )
                if not _viewer_can_see_scope(eff_viewer, c_scope_id):
                    hidden_by_viewer_count += 1
                    continue
            filtered_cards[cid] = c
            if c.error:
                continue
            uid = f"{ep.name}/{c.id}"
            cards_by_uid[uid] = (ep, c)
            card_scope_by_uid[uid] = c_scope_id
            cards_by_id.setdefault(c.id, []).append((ep, c))
        cards_by_epic[ep.name] = filtered_cards

    viewer_has_unseen_scopes = bool(
        hidden_by_viewer_count > 0
        or exclude_private
        or not (
            _viewer_can_see_scope(eff_viewer, "repo_private")
            and _viewer_can_see_scope(eff_viewer, "local_private")
        )
    )
    if not viewer_has_unseen_scopes:
        try:
            import cns_storage as _cs_chk_bl

            reg_chk = _cs_chk_bl.StoreRegistry.for_repo(root)
            for _m in reg_chk.list_mounts():
                if not _viewer_can_see_scope(eff_viewer, reg_chk.get_mount(_m).default_scope):
                    viewer_has_unseen_scopes = True
                    break
        except Exception:
            pass

    visible_by_priv_token: dict[str, str] = {
        cns_privacy.private_ref_token(u): u for u in cards_by_uid
    }

    hard_errors: list[dict[str, Any]] = []

    for ep in epics:
        for c in (cards_by_epic.get(ep.name) or {}).values():
            if c.error:
                continue
            uid = f"{ep.name}/{c.id}"
            rel_path = _safe_card_display(ep, c)

            # 1. Check promoted_from backlinks (accept bare INB-YYYYMMDD-NNN Ship-to-Notify intake tokens)
            pf = c.opt("promoted_from")
            if pf and not re.match(r"^INB-\d{8}-\d{3,}$", str(pf).strip()):
                m_pf = eff_moved_re.match(pf)
                if not m_pf:
                    hard_errors.append({
                        "code": "error_mismatched_promotion_link",
                        "verdict": "error_mismatched_promotion_link",
                        "path": rel_path,
                        "uid": uid,
                        "promoted_from": pf,
                        "summary": f"{uid}: invalid promoted_from {pf!r} (expected '<EPIC_ID>/<CARD_ID>').",
                        "recommendation": f"Fix or remove promoted_from on {uid}.",
                    })
                else:
                    src_epic_id, src_card_id = m_pf.group(1), m_pf.group(2)
                    src_uid = f"{src_epic_id}/{src_card_id}"
                    if src_epic_id == ep.name:
                        hard_errors.append({
                            "code": "error_mismatched_promotion_link",
                            "verdict": "error_mismatched_promotion_link",
                            "path": rel_path,
                            "uid": uid,
                            "src_uid": src_uid,
                            "summary": f"{uid}: promoted_from {pf!r} points to the same epic.",
                            "recommendation": f"Set promoted_from to a distinct source epic card.",
                        })
                    elif src_uid not in cards_by_uid:
                        src_ep_cand = epics_by_id.get(src_epic_id)
                        ledger_rec = (
                            find_promoted_ledger_record(
                                src_ep_cand,
                                src_card_id,
                                repo_root=root,
                                viewer=eff_viewer,
                                epic_mod=em,
                            )
                            if src_ep_cand is not None
                            else None
                        )
                        if ledger_rec is not None:
                            rec_src_ep = str(ledger_rec.get("source_epic") or "").strip()
                            rec_dest_ep = str(ledger_rec.get("dest_epic") or "").strip()
                            rec_dest_id = str(ledger_rec.get("dest_id") or "").strip()
                            rec_tok = str(ledger_rec.get("moved_to_token") or "").strip()
                            src_sc = epic_scope_by_id.get(src_epic_id, "public")
                            dst_sc = card_scope_by_uid.get(uid, "public")
                            direct_ok = rec_src_ep == src_epic_id and rec_dest_ep == ep.name and rec_dest_id == c.id
                            narrow_ok = (
                                rec_src_ep == src_epic_id
                                and ledger_rec.get("has_private_companion") is True
                                and _scope_narrows(src_sc, dst_sc)
                                and rec_tok == cns_privacy.private_ref_token(uid)
                            )
                            if not (direct_ok or narrow_ok):
                                hard_errors.append({
                                    "code": "error_mismatched_promotion_link",
                                    "verdict": "error_mismatched_promotion_link",
                                    "path": rel_path,
                                    "uid": uid,
                                    "src_uid": src_uid,
                                    "summary": (
                                        f"{uid}: promoted_from {pf!r} disagrees with compacted ledger record "
                                        f"in {src_epic_id}/{PROMOTED_LEDGER_FILENAME}."
                                    ),
                                    "recommendation": f"Reconcile promoted_from on {uid} with {src_epic_id}/{PROMOTED_LEDGER_FILENAME}.",
                                })
                        else:
                            hard_errors.append({
                                "code": "error_mismatched_promotion_link",
                                "verdict": "error_mismatched_promotion_link",
                                "path": rel_path,
                                "uid": uid,
                                "src_uid": src_uid,
                                "summary": f"{uid}: promoted_from {pf!r} points to missing card {src_uid}.",
                                "recommendation": f"Point promoted_from at an existing source card or remove the broken link.",
                            })
                    else:
                        src_ep, src_card = cards_by_uid[src_uid]
                        src_is_open = src_card.status in em.OPEN_STATUSES
                        src_mt = (src_card.opt("moved_to") or "").strip()
                        dest_complete = epic_status_by_id.get(ep.name) == "complete"
                        dest_is_priv_split = (
                            (
                                cns_privacy.is_epic_in_private_stream(root, ep.root)
                                or str(c.opt("visibility") or "").strip().lower() in ("private", "local_private", "repo_private", "tracked")
                            )
                            and src_card.meta.get("has_private_companion") is True
                            and not src_mt
                            and src_card.status in ("done", "dropped")
                        )
                        src_sc = card_scope_by_uid.get(src_uid, "public")
                        dst_sc = card_scope_by_uid.get(uid, "public")
                        narrowed_tok_ok = (
                            _scope_narrows(src_sc, dst_sc)
                            and src_mt == cns_privacy.private_ref_token(uid)
                        )
                        links_match = (
                            src_card.status == "moved" and (src_mt == uid or narrowed_tok_ok)
                        ) or dest_is_priv_split
                        verdict = evaluate_backlog_promotion_gate(
                            src_is_open=src_is_open,
                            has_moved_to=bool(src_mt) or dest_is_priv_split,
                            dest_has_promoted_from=True,
                            dest_epic_complete=dest_complete,
                            links_match=links_match,
                            watchlist_stale=False,
                        )
                        if verdict == "error_unclosed_promoted_source":
                            hard_errors.append({
                                "code": verdict,
                                "verdict": verdict,
                                "path": _safe_card_display(src_ep, src_card),
                                "uid": src_uid,
                                "src_uid": src_uid,
                                "dest_uid": uid,
                                "summary": (
                                    f"{uid} has promoted_from {pf!r}, but source card {src_uid} is still "
                                    f"status={src_card.status!r} instead of 'moved' -> {uid}."
                                ),
                                "recommendation": (
                                    f"Close {src_uid} via `python3 {em.EPIC_TOOL} status {src_card.id} moved "
                                    f"--moved-to {uid} --epic {src_ep.display(src_ep.root)} "
                                    f"--note \"Promoted to {uid}\"`."
                                ),
                            })
                        elif verdict == "error_mismatched_promotion_link":
                            hard_errors.append({
                                "code": verdict,
                                "verdict": verdict,
                                "path": rel_path,
                                "uid": uid,
                                "src_uid": src_uid,
                                "dest_uid": uid,
                                "summary": (
                                    f"{uid} has promoted_from {pf!r}, but source card {src_uid} has "
                                    f"status={src_card.status!r}, moved_to={src_mt!r} (expected moved_to={uid!r})."
                                ),
                                "recommendation": f"Reconcile moved_to on {src_uid} and promoted_from on {uid}.",
                            })

            # 2. Check moved_to forward links (tolerating pre-S1-04 destination cards without promoted_from)
            mt = c.opt("moved_to")
            if mt:
                clean_mt = mt.strip()
                if _PRIVATE_REF_TOKEN_RE.match(clean_mt):
                    if c.status != "moved":
                        hard_errors.append({
                            "code": "error_mismatched_promotion_link",
                            "verdict": "error_mismatched_promotion_link",
                            "path": rel_path,
                            "uid": uid,
                            "moved_to": mt,
                            "summary": f"{uid}: sets moved_to {mt!r} while status is {c.status!r} (expected 'moved').",
                            "recommendation": f"Set status to 'moved' or remove moved_to on {uid}.",
                        })
                    elif clean_mt in visible_by_priv_token:
                        matched_dest_uid = visible_by_priv_token[clean_mt]
                        src_sc = card_scope_by_uid.get(uid, "public")
                        dst_sc = card_scope_by_uid.get(matched_dest_uid, "local_private")
                        if not _scope_narrows(src_sc, dst_sc):
                            hard_errors.append({
                                "code": "error_mismatched_promotion_link",
                                "verdict": "error_mismatched_promotion_link",
                                "path": rel_path,
                                "uid": uid,
                                "moved_to": mt,
                                "summary": (
                                    f"{uid}: moved_to {mt!r} uses redacted private-ref token for non-narrowed target."
                                ),
                                "recommendation": f"Use direct '<EPIC_ID>/<CARD_ID>' moved_to when scope does not narrow.",
                            })
                        else:
                            _dest_ep_r, dest_card_r = cards_by_uid[matched_dest_uid]
                            dest_pf_r = dest_card_r.opt("promoted_from")
                            if dest_pf_r and dest_pf_r not in (uid, c.id):
                                hard_errors.append({
                                    "code": "error_mismatched_promotion_link",
                                    "verdict": "error_mismatched_promotion_link",
                                    "path": rel_path,
                                    "uid": uid,
                                    "src_uid": uid,
                                    "moved_to": mt,
                                    "summary": (
                                        f"{uid} has moved_to {mt!r}, but narrowed target card has conflicting promoted_from."
                                    ),
                                    "recommendation": f"Align moved_to on {uid} and promoted_from on target card.",
                                })
                    elif not viewer_has_unseen_scopes:
                        hard_errors.append({
                            "code": "error_mismatched_promotion_link",
                            "verdict": "error_mismatched_promotion_link",
                            "path": rel_path,
                            "uid": uid,
                            "moved_to": mt,
                            "summary": f"{uid}: moved_to {mt!r} does not match any narrowed card in repository.",
                            "recommendation": f"Fix moved_to on {uid} to reference an existing narrowed target card.",
                        })
                    continue

                m_mt = eff_moved_re.match(mt)
                if not m_mt:
                    hard_errors.append({
                        "code": "error_mismatched_promotion_link",
                        "verdict": "error_mismatched_promotion_link",
                        "path": rel_path,
                        "uid": uid,
                        "moved_to": mt,
                        "summary": f"{uid}: invalid moved_to {mt!r} (expected '<EPIC_ID>/<CARD_ID>').",
                        "recommendation": f"Fix moved_to on {uid}.",
                    })
                else:
                    dest_epic_id, dest_card_id = m_mt.group(1), m_mt.group(2)
                    dest_uid = f"{dest_epic_id}/{dest_card_id}"
                    if dest_epic_id == ep.name:
                        hard_errors.append({
                            "code": "error_mismatched_promotion_link",
                            "verdict": "error_mismatched_promotion_link",
                            "path": rel_path,
                            "uid": uid,
                            "dest_uid": dest_uid,
                            "summary": f"{uid}: moved_to {mt!r} points to the same epic.",
                            "recommendation": f"Point moved_to at a distinct destination epic.",
                        })
                    elif dest_uid not in cards_by_uid:
                        hard_errors.append({
                            "code": "error_mismatched_promotion_link",
                            "verdict": "error_mismatched_promotion_link",
                            "path": rel_path,
                            "uid": uid,
                            "dest_uid": dest_uid,
                            "summary": f"{uid}: moved_to {mt!r} points to missing card {dest_uid}.",
                            "recommendation": f"Fix moved_to on {uid} to reference an existing target card.",
                        })
                    else:
                        if c.status != "moved":
                            hard_errors.append({
                                "code": "error_mismatched_promotion_link",
                                "verdict": "error_mismatched_promotion_link",
                                "path": rel_path,
                                "uid": uid,
                                "dest_uid": dest_uid,
                                "summary": f"{uid}: sets moved_to {mt!r} while status is {c.status!r} (expected 'moved').",
                                "recommendation": f"Set status to 'moved' or remove moved_to on {uid}.",
                            })
                        _dest_ep, dest_card = cards_by_uid[dest_uid]
                        dest_pf = dest_card.opt("promoted_from")
                        if dest_pf and dest_pf not in (uid, c.id):
                            hard_errors.append({
                                "code": "error_mismatched_promotion_link",
                                "verdict": "error_mismatched_promotion_link",
                                "path": rel_path,
                                "uid": uid,
                                "src_uid": uid,
                                "dest_uid": dest_uid,
                                "summary": (
                                    f"{uid} has moved_to {mt!r}, but target {dest_uid} has conflicting "
                                    f"promoted_from {dest_pf!r} (expected {uid!r})."
                                ),
                                "recommendation": f"Align moved_to on {uid} and promoted_from on {dest_uid}.",
                            })

        # 3. Check forward compacted promoted_ledger.jsonl entries for this epic
        ep_ledger_entries, ep_ledger_errs = load_promoted_ledger_entries(
            ep,
            repo_root=root,
            viewer=eff_viewer,
            epic_mod=em,
        )
        ledger_rel_path = str(promoted_ledger_path(ep).relative_to(root)) if promoted_ledger_path(ep).is_relative_to(root) else promoted_ledger_path(ep).name
        for lerr in ep_ledger_errs:
            hard_errors.append({
                "code": "error_mismatched_promotion_link",
                "verdict": "error_mismatched_promotion_link",
                "path": ledger_rel_path,
                "uid": ep.name,
                "summary": lerr,
                "recommendation": f"Repair malformed entry in {ep.name}/{PROMOTED_LEDGER_FILENAME}.",
            })
        for lrec in ep_ledger_entries:
            lsrc_ep = str(lrec.get("source_epic") or ep.name).strip()
            lsrc_id = str(lrec.get("source_id") or "").strip()
            if not lsrc_id:
                continue
            lsrc_uid = f"{lsrc_ep}/{lsrc_id}"
            if lrec.get("has_private_companion") is True:
                ltok = str(lrec.get("moved_to_token") or "").strip()
                if ltok and ltok in visible_by_priv_token:
                    matched_dest_uid = visible_by_priv_token[ltok]
                    src_sc = epic_scope_by_id.get(ep.name, "public")
                    dst_sc = card_scope_by_uid.get(matched_dest_uid, "local_private")
                    if not _scope_narrows(src_sc, dst_sc):
                        hard_errors.append({
                            "code": "error_mismatched_promotion_link",
                            "verdict": "error_mismatched_promotion_link",
                            "path": ledger_rel_path,
                            "uid": lsrc_uid,
                            "moved_to": ltok,
                            "summary": f"{lsrc_uid}: compacted ledger uses private-ref token for non-narrowed target.",
                            "recommendation": f"Reconcile {ep.name}/{PROMOTED_LEDGER_FILENAME} scope.",
                        })
                    else:
                        _dest_ep_l, dest_card_l = cards_by_uid[matched_dest_uid]
                        dest_pf_l = (dest_card_l.opt("promoted_from") or "").strip()
                        if dest_pf_l and dest_pf_l not in (lsrc_uid, lsrc_id):
                            hard_errors.append({
                                "code": "error_mismatched_promotion_link",
                                "verdict": "error_mismatched_promotion_link",
                                "path": ledger_rel_path,
                                "uid": lsrc_uid,
                                "moved_to": ltok,
                                "summary": f"{lsrc_uid}: compacted ledger target has conflicting promoted_from.",
                                "recommendation": f"Align {ep.name}/{PROMOTED_LEDGER_FILENAME} and target promoted_from.",
                            })
                continue
            ldest_ep = str(lrec.get("dest_epic") or "").strip()
            ldest_id = str(lrec.get("dest_id") or "").strip()
            if not ldest_ep or not ldest_id:
                continue
            ldest_uid = f"{ldest_ep}/{ldest_id}"
            if ldest_uid not in cards_by_uid:
                dest_ep_obj = epics_by_id.get(ldest_ep)
                chained_dest = (
                    find_promoted_ledger_record(
                        dest_ep_obj,
                        ldest_id,
                        repo_root=root,
                        viewer=eff_viewer,
                        epic_mod=em,
                    )
                    if dest_ep_obj is not None
                    else None
                )
                if chained_dest is None and not viewer_has_unseen_scopes:
                    hard_errors.append({
                        "code": "error_mismatched_promotion_link",
                        "verdict": "error_mismatched_promotion_link",
                        "path": ledger_rel_path,
                        "uid": lsrc_uid,
                        "dest_uid": ldest_uid,
                        "summary": f"{lsrc_uid}: compacted ledger points to missing destination card {ldest_uid}.",
                        "recommendation": f"Reconcile {ep.name}/{PROMOTED_LEDGER_FILENAME} against {ldest_uid}.",
                    })
            else:
                _dest_ep_l, dest_card_l = cards_by_uid[ldest_uid]
                dest_pf_l = (dest_card_l.opt("promoted_from") or "").strip()
                if not dest_pf_l or dest_pf_l not in (lsrc_uid, lsrc_id):
                    hard_errors.append({
                        "code": "error_mismatched_promotion_link",
                        "verdict": "error_mismatched_promotion_link",
                        "path": ledger_rel_path,
                        "uid": lsrc_uid,
                        "src_uid": lsrc_uid,
                        "dest_uid": ldest_uid,
                        "summary": (
                            f"{lsrc_uid}: compacted ledger points to {ldest_uid}, but target card has "
                            f"promoted_from={dest_pf_l!r} (expected {lsrc_uid!r})."
                        ),
                        "recommendation": f"Restore promoted_from: {lsrc_uid} on {ldest_uid} or reconcile ledger.",
                    })

    stale_watchlist = _parse_watchlist_stale_refs(
        root,
        cards_by_uid=cards_by_uid,
        cards_by_id=cards_by_id,
        epic_status_by_id=epic_status_by_id,
        max_hops=getattr(em, "MAX_MOVED_HOPS", 5),
    )

    shipped_overlap = (
        _scan_shipped_backlog_overlap(
            epics=epics,
            cards_by_epic=cards_by_epic,
            epic_status_by_id=epic_status_by_id,
            epic_mod=em,
            repo_root=root,
            exclude_private=exclude_private,
            viewer=eff_viewer,
        )
        if include_shipped_overlap
        else []
    )

    errors_out = list(hard_errors)
    warnings_out = list(shipped_overlap)
    if strict:
        errors_out.extend(stale_watchlist)
    else:
        warnings_out.extend(stale_watchlist)

    all_findings = [*hard_errors, *stale_watchlist, *shipped_overlap]
    present_codes = {f["code"] for f in all_findings}
    verdict = "ok"
    for cand_verdict in (
        "error_unclosed_promoted_source",
        "error_mismatched_promotion_link",
        "error_stale_watchlist_reference",
        "warn_shipped_backlog_overlap",
    ):
        if cand_verdict in present_codes:
            verdict = cand_verdict
            break

    return {
        "ok": len(errors_out) == 0,
        "verdict": verdict,
        "strict": bool(strict),
        "epics_scanned": len(epics),
        "cards_scanned": len(cards_by_uid),
        "errors": errors_out,
        "warnings": warnings_out,
        "hard_errors": hard_errors,
        "stale_watchlist": stale_watchlist,
        "shipped_overlap": shipped_overlap,
        "findings": all_findings,
    }


def doctor_backlog_findings(
    repo_root: Path | str,
    *,
    epic_mod: Any | None = None,
) -> list[dict[str, Any]]:
    """Return ``DOC-12`` findings for ``framework/cns_doctor.py``."""
    report = audit_backlog_reconciliation(
        repo_root,
        strict=False,
        include_shipped_overlap=True,
        epic_mod=epic_mod,
    )
    out: list[dict[str, Any]] = []
    for err in report.get("hard_errors") or []:
        out.append({
            "code": "DOC-12",
            "category": str(err.get("code") or "backlog_reconciliation"),
            "severity": "error",
            "path": str(err.get("path") or "specs/"),
            "summary": str(err.get("summary") or ""),
            "recommendation": str(err.get("recommendation") or ""),
            "details": err,
        })
    for wl in report.get("stale_watchlist") or []:
        out.append({
            "code": "DOC-12",
            "category": "error_stale_watchlist_reference",
            "severity": "warning",
            "path": str(wl.get("path") or "specs/WATCHLIST.md"),
            "summary": str(wl.get("summary") or ""),
            "recommendation": str(wl.get("recommendation") or ""),
            "details": wl,
        })
    for ov in report.get("shipped_overlap") or []:
        out.append({
            "code": "DOC-12",
            "category": "warn_shipped_backlog_overlap",
            "severity": "warning",
            "path": str(ov.get("path") or "specs/DEFERRED/"),
            "summary": str(ov.get("summary") or ""),
            "recommendation": str(ov.get("recommendation") or ""),
            "details": ov,
        })
    return out


NEXT_BATCH_TIERS: tuple[str, ...] = (
    "tier1_auto_safe",
    "tier2_policy_bounded",
    "tier3_human_approval",
)

_NEXT_BATCH_BUCKET_ORDER: tuple[str, ...] = (
    "quarantined_intake",
    "fast_filed",
    "open_followons",
    "closeout_candidates",
    "needs_review_or_blocked",
    "ready_quick_wins",
    "planned_epics",
)

_NEXT_BATCH_BUCKET_LABELS: dict[str, str] = {
    "quarantined_intake": "Quarantined Intake (Human Triage Required)",
    "fast_filed": "Fast-Filed Cards (Needs Triage)",
    "open_followons": "Open Follow-Ons",
    "closeout_candidates": "Closeout Candidates (Ready to Complete)",
    "needs_review_or_blocked": "Needs Review, Blocked, or Awaiting Human",
    "ready_quick_wins": "Ready Quick Wins",
    "planned_epics": "Planned Epics (Larger Batches)",
}

_NEXT_BATCH_SEVERITY_RANK: dict[str, int] = {
    "P0": 0,
    "P1": 1,
    "P2": 2,
    "P3": 3,
}


def classify_next_batch_tier(
    *,
    category: str,
    is_quarantined: bool,
    is_private: bool,
    exclude_private: bool = False,
    viewer: Any = None,
    scope_id: str | None = None,
    scopes: Any = None,
    has_decision_gate: bool = False,
    autopilot_enabled: bool = False,
    autopilot_tier2_allowed: bool = False,
) -> dict[str, Any]:
    """Classify a next-batch triage item using a fail-closed Autopilot policy matrix.

    Mirrors ``CnsFormal.NextBatchPolicyGateMatrix``:
      1. ``exclude_private and is_private`` (or ``scope_id`` invisible to ``viewer``) ->
         excluded (``filtered_private`` / ``exclude``).
      2. ``is_quarantined`` -> ALWAYS ``tier3_human_approval`` / ``escalate_human``.
      3. ``has_decision_gate`` or ``category`` in ``{"quarantined_intake", "draft_or_blocked",
         "planned_epic"}`` -> ``tier3_human_approval`` / ``escalate_human``.
      4. ``category == "closeout_candidate"`` -> ``tier1_auto_safe`` /
         (``"auto_execute"`` if ``autopilot_enabled`` else ``"suggest"``).
      5. ``category`` in ``{"ready_quick_win", "open_followon", "fast_filed"}`` ->
         ``tier2_policy_bounded`` / ``"auto_execute"`` when ``autopilot_enabled and
         autopilot_tier2_allowed``, else ``tier3_human_approval`` / ``"suggest"``.
      6. Unknown category fails closed to ``tier3_human_approval`` / ``escalate_human``.
    """
    if viewer is not None or scope_id is not None or scopes is not None:
        import streams as _streams_bl

        eff_viewer = _streams_bl._resolve_viewer_context(
            viewer=viewer,
            exclude_private=True if exclude_private else None,
            requested_scopes=scopes,
            default_exclude_private=bool(exclude_private),
        )
        eff_scope = _streams_bl._derive_item_scope_id(
            explicit_scope=scope_id,
            is_private=bool(is_private),
        )
        if not _viewer_can_see_scope(eff_viewer, eff_scope):
            return {
                "allowed": False,
                "tier": "filtered_private",
                "auto_action": "exclude",
                "reason": "excluded_by_privacy_filter",
            }
    if bool(exclude_private) and bool(is_private):
        return {
            "allowed": False,
            "tier": "filtered_private",
            "auto_action": "exclude",
            "reason": "excluded_by_privacy_filter",
        }

    if bool(is_quarantined):
        return {
            "allowed": True,
            "tier": "tier3_human_approval",
            "auto_action": "escalate_human",
            "reason": "quarantined_requires_human_approval",
        }

    cat = str(category or "").strip().lower()

    if bool(has_decision_gate) or cat in {"quarantined_intake", "draft_or_blocked", "planned_epic"}:
        reason = "decision_gate_requires_human" if bool(has_decision_gate) else f"{cat}_requires_human"
        return {
            "allowed": True,
            "tier": "tier3_human_approval",
            "auto_action": "escalate_human",
            "reason": reason,
        }

    if cat == "closeout_candidate":
        ap_on = bool(autopilot_enabled)
        return {
            "allowed": True,
            "tier": "tier1_auto_safe",
            "auto_action": "auto_execute" if ap_on else "suggest",
            "reason": "closeout_tier1_auto_safe" if ap_on else "closeout_interactive_suggest",
        }

    if cat in {"ready_quick_win", "open_followon", "fast_filed"}:
        if bool(autopilot_enabled) and bool(autopilot_tier2_allowed):
            return {
                "allowed": True,
                "tier": "tier2_policy_bounded",
                "auto_action": "auto_execute",
                "reason": "tier2_policy_bounded_auto",
            }
        return {
            "allowed": True,
            "tier": "tier3_human_approval",
            "auto_action": "suggest",
            "reason": "tier2_requires_autopilot_policy",
        }

    return {
        "allowed": True,
        "tier": "tier3_human_approval",
        "auto_action": "escalate_human",
        "reason": "unknown_category_fail_closed",
    }


def _read_epic_meta_dict(epic: Any, epic_mod: Any) -> dict[str, Any]:
    raw = _read_epic_md_text_spi(epic, epic_mod)
    if not raw:
        return {}
    try:
        fm_text, _body, _n = epic_mod.split_front_matter(raw)
        meta = cns_config.yaml_safe_load(fm_text or "") or {}
        return dict(meta) if isinstance(meta, dict) else {}
    except Exception:
        return {}


def _extract_epic_title(epic: Any, epic_meta: dict[str, Any], epic_mod: Any) -> str:
    title = str(epic_meta.get("title") or "").strip()
    if title:
        return title
    epic_md = epic.eos / "EPIC.md"
    if epic_md.is_file() and not epic_md.is_symlink():
        try:
            _fm, body, _n = epic_mod.split_front_matter(epic_md.read_text(encoding="utf-8", errors="replace"))
            for line in body.splitlines():
                stripped = line.strip()
                if stripped.startswith("# "):
                    return stripped[2:].strip()
        except Exception:
            pass
    return str(epic.name)


def _discover_epics_and_streams_for_audit(
    root: Path,
    epic_mod: Any,
    *,
    configured_streams: list[dict[str, Any]],
    exclude_private: bool,
    skip_repo_private: bool | None = None,
    viewer: Any = None,
) -> list[Any]:
    eff_skip_rp = bool(exclude_private) if skip_repo_private is None else bool(skip_repo_private)
    epics_by_root: dict[Path, Any] = {}

    for ep in _discover_all_epics(root, epic_mod):
        epics_by_root[Path(ep.root).resolve()] = ep

    def _try_register_epic_dir(cand: Path) -> None:
        try:
            if cand.is_symlink():
                return
            resolved = cand.resolve()
        except OSError:
            return
        if not resolved.is_relative_to(root) or resolved in epics_by_root:
            return
        meta_dir = next(
            (m for m in (resolved / "_cns", resolved / "_eos") if (m / "EPIC.md").is_file() and (m / "work").is_dir()),
            None,
        )
        if meta_dir is None or meta_dir.is_symlink():
            return
        try:
            ep = epic_mod.load_epic(resolved)
            epics_by_root[Path(ep.root).resolve()] = ep
        except Exception:
            pass

    def _walk_stream_base(base: Path, *, max_depth: int = 3) -> None:
        if not base.is_dir() or base.is_symlink():
            return
        try:
            base_res = base.resolve()
        except OSError:
            return
        if not base_res.is_relative_to(root):
            return
        _try_register_epic_dir(base_res)
        base_depth = len(base_res.parts)
        for dirpath, dirnames, _files in os.walk(base_res, followlinks=False):
            cur = Path(dirpath)
            if cur.is_symlink():
                dirnames[:] = []
                continue
            depth = len(cur.parts) - base_depth
            if (cur / "_cns" / "EPIC.md").is_file() or (cur / "_eos" / "EPIC.md").is_file():
                _try_register_epic_dir(cur)
                dirnames[:] = []
                continue
            if depth >= max_depth:
                dirnames[:] = []
                continue
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in ("_cns", "_eos", ".git", "node_modules", "__pycache__")
                and not (cur / d).is_symlink()
            )

    for st in configured_streams:
        if not isinstance(st, dict):
            continue
        st_vis_raw = st.get("_normalized_visibility")
        if st_vis_raw is None:
            st_vis_raw = st.get("visibility")
        st_vis_norm = str(st_vis_raw or "").strip().lower() if st_vis_raw is not True else "private"
        st_scope_raw = str(st.get("scope_id") or "").strip().lower()
        st_is_iso = cns_privacy._is_isolated_visibility(st_vis_norm)
        st_is_lp = cns_privacy._is_truthy_private_flag(st.get("private", False)) or st_vis_norm in ("private", "local_private")
        st_is_rp = st_vis_norm in ("repo_private", "tracked") or (
            (st_is_iso or bool(st_scope_raw and st_scope_raw != "public")) and not st_is_lp
        )
        if st_is_lp and exclude_private:
            continue
        if st_is_iso:
            if viewer is not None and not st_is_lp:
                try:
                    import cns_storage_git as _cs_git_disc

                    st_eff = _cs_git_disc.normalize_scope_id(st_vis_norm)
                    if st_scope_raw and st_scope_raw != "public":
                        st_eff = _cs_git_disc._clamp_boundary_scope(
                            st_eff, _cs_git_disc.normalize_scope_id(st_scope_raw)
                        )
                except Exception:  # noqa: BLE001 — fail closed on invalid stream scope
                    continue
                if not _viewer_can_see_scope(viewer, st_eff):
                    continue
            elif exclude_private or eff_skip_rp:
                continue
        elif eff_skip_rp and st_is_rp:
            continue
        raw_paths: list[str] = []
        if st.get("path"):
            raw_paths.append(str(st["path"]))
        if isinstance(st.get("paths"), (list, tuple)):
            raw_paths.extend(str(p) for p in st["paths"] if p)
        for raw_p in raw_paths:
            clean_p = raw_p.strip().replace("\\", "/")
            if not clean_p or "\x00" in clean_p or clean_p.startswith("/") or clean_p.startswith("~") or ".." in Path(clean_p).parts:
                continue
            _walk_stream_base(root / clean_p, max_depth=3)

    extra_bases: list[str] = ["specs/STREAMS", "specs/streams", "specs/DEFERRED"]
    if not exclude_private:
        extra_bases.extend([
            ".cns-local/streams",
            ".eos-local/streams",
            ".cns-local/private",
            ".eos-local/private",
            "internal/private",
            "internal/founder-private",
        ])
    for rel_base in extra_bases:
        _walk_stream_base(root / rel_base, max_depth=3)

    return sorted(epics_by_root.values(), key=lambda e: (e.name, str(e.root)))


def _normalize_item_review_status(card: Any) -> str:
    raw = str(card.opt("review_status") or "").strip().lower()
    if raw in ("draft", "reviewed", "unreviewed"):
        return raw
    if card.status == "done" and (card.lst("evidence") or card.evidence_hashes):
        return "reviewed"
    return "unreviewed"


def _normalize_item_visibility(
    *,
    ep_is_priv: bool,
    card: Any | None = None,
    raw_vis: Any = None,
) -> str:
    cand = raw_vis if raw_vis is not None else (card.opt("visibility") if card is not None else None)
    if cand is not None and str(cand).strip():
        try:
            norm = cns_privacy.normalize_visibility(cand)
            if ep_is_priv and norm == "public":
                return "local_private"
            return norm
        except ValueError:
            # Unrecognized tiers are clamped fail-closed (never labeled public).
            return "local_private"
    return "local_private" if ep_is_priv else "public"


def _normalize_card_severity(card: Any, epic_mod: Any) -> str:
    sev = epic_mod.bug_severity(card)
    if sev in ("P0", "P1", "P2", "P3"):
        return sev
    raw = str(card.opt("severity") or "").strip().upper()
    if raw in ("P0", "P1", "P2", "P3"):
        return raw
    return "P2"


def _is_card_quarantined_for_audit(
    card: Any,
    *,
    epic_root: Path,
    repo_root: Path,
    epic_meta: dict[str, Any],
    epic_mod: Any,
    epic_cache: dict[str, tuple[dict[str, Any], bool, bool]],
) -> bool:
    if card.meta.get("quarantine") is True:
        return True
    hold_reason = str(card.opt("hold_reason") or "").strip().lower()
    if hold_reason.startswith("quarantine:"):
        return True
    if str(card.opt("trust_tier") or "").strip().lower() == "untrusted_external":
        return True
    ep_kind = str(epic_meta.get("kind") or "").strip().lower()
    ep_id = str(epic_meta.get("id") or "").strip().lower()
    is_inbox_card = (
        str(card.id or "").strip().upper().startswith("INB-")
        or str(card.stage or "").strip().upper() == "INB"
        or ep_kind == "triage_inbox"
        or ep_id == "inbox"
    )
    created_by = str(card.opt("created_by") or "").strip().lower()
    if is_inbox_card and card.meta.get("human_promoted") is not True and created_by != "owner":
        return True
    eval_fn = getattr(epic_mod, "_evaluate_card_quarantine_for_worker", None)
    if callable(eval_fn) and created_by != "owner":
        try:
            q_decision, _q_info = eval_fn(
                card,
                epic_root=epic_root,
                repo_root=repo_root,
                epic_cache=epic_cache,
            )
            if q_decision == "deny_quarantine":
                return True
        except Exception:
            return True
    return False


def _audit_item_sort_key(item: dict[str, Any], priority: int | None = None) -> tuple[int, int, str, str, str]:
    sev_rank = _NEXT_BATCH_SEVERITY_RANK.get(str(item.get("severity") or "P2").upper(), 2)
    prio_rank = priority if priority is not None else 999999
    return (
        sev_rank,
        prio_rank,
        str(item.get("epic") or ""),
        str(item.get("id") or ""),
        str(item.get("uid") or ""),
    )


def _build_upstream_drift_summary(root: Path, *, exclude_private: bool) -> dict[str, Any]:
    """Read-only offline Upstream Drift Radar summary for ``cns next`` (0 network calls, 0 disk writes)."""
    default_out = {
        "enabled": False,
        "remediation_mode": "report_only",
        "actionable_count": 0,
        "clean_count": 0,
        "items": [],
        "recommended_cmd": "cns upstream check --card",
    }
    try:
        try:
            import cns_upstream  # noqa: PLC0415
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_upstream  # type: ignore[no-redef] # noqa: PLC0415
        st = cns_upstream.get_upstream_status_summary(root, exclude_private=bool(exclude_private))
    except Exception:
        return default_out

    enabled = bool(st.get("enabled"))
    if not enabled:
        return {
            **default_out,
            "remediation_mode": str(st.get("remediation_mode") or "report_only"),
        }

    items: list[dict[str, Any]] = []
    for it in st.get("actionable") or ():
        if not isinstance(it, dict):
            continue
        items.append(
            {
                "id": str(it.get("id") or ""),
                "latest_seen_version": it.get("latest_seen_version"),
                "last_audited_version": it.get("last_audited_version"),
                "bump_kind": str(it.get("bump_kind") or "unknown"),
                "reason": str(it.get("reason") or ""),
                "matched_signals": list(it.get("matched_signals") or []),
                "last_card_id": None if exclude_private else it.get("last_card_id"),
            }
        )
    return {
        "enabled": True,
        "remediation_mode": str(st.get("remediation_mode") or "report_only"),
        "actionable_count": len(items),
        "clean_count": int(st.get("clean_count") or 0),
        "items": items,
        "recommended_cmd": "cns upstream check --card",
    }


def build_next_batch_audit(
    repo_root: Path | str,
    *,
    limit: int = 20,
    mode: str = "interactive",
    exclude_private: bool = False,
    include_planned_epics: bool = True,
    autopilot_tier2_allowed: bool = False,
    epic_mod: Any | None = None,
    viewer: Any = None,
) -> dict[str, Any]:
    """Build a deterministic, offline 6-bucket next-batch triage audit for ``repo_root``.

    Scans all repository epics/streams (respecting ``cns_privacy`` boundaries when
    ``exclude_private=True`` and ``viewer`` scope clearance when supplied) and open
    follow-ons (via ``cns_followon.list_followons``), classifies every actionable item
    through ``classify_next_batch_tier()``, and returns a JSON-serializable summary,
    bucketed items, and an Autopilot plan.
    """
    em = _resolve_epic_mod(epic_mod)
    root = Path(repo_root).expanduser().resolve()

    try:
        import streams as _cns_streams
    except ImportError:
        from . import streams as _cns_streams

    eff_viewer = _cns_streams._resolve_viewer_context(
        viewer=viewer,
        exclude_private=True if exclude_private else None,
        default_exclude_private=bool(exclude_private),
    )
    eff_exclude_private = bool(
        exclude_private
        or eff_viewer.is_static_export
        or not (eff_viewer.can_see("local_private") and eff_viewer.can_see("repo_private"))
    )

    norm_mode = str(mode or "interactive").strip().lower()
    if norm_mode not in ("interactive", "autopilot"):
        raise ValueError(f"Invalid next-batch mode {mode!r}; expected 'interactive' or 'autopilot'")
    autopilot_enabled = norm_mode == "autopilot"
    eff_limit = max(0, int(limit))

    try:
        import cns_storage_git as _cs_git_nb
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_git as _cs_git_nb

    policy = cns_privacy.load_privacy_policy(root)
    configured_streams = cns_privacy._load_all_configured_streams(root)
    nb_sidecar_map: dict[str, str] = {}
    nb_sidecar_failed = False
    try:
        nb_sidecar_map = _normalize_sidecar_scope_map(
            _cns_streams._load_sidecar_scope_map(root), _cs_git_nb
        )
    except Exception:  # noqa: BLE001 — fail closed on symlink/corrupt sidecar
        nb_sidecar_failed = True
    nb_mount_ok = True
    nb_mount_roots: list[tuple[Path, str]] = []
    if hasattr(_cns_streams, "_load_mount_scope_roots"):
        try:
            nb_mount_ok, nb_mount_roots = _cns_streams._load_mount_scope_roots(root)
        except Exception:  # noqa: BLE001 — fail closed on invalid mount config
            nb_mount_ok = False
            nb_mount_roots = []
    epics = _discover_epics_and_streams_for_audit(
        root,
        em,
        configured_streams=configured_streams,
        exclude_private=eff_exclude_private,
        skip_repo_private=bool(
            exclude_private
            or eff_viewer.is_static_export
            or not eff_viewer.can_see("repo_private")
        ),
        viewer=eff_viewer,
    )

    quarantine_epic_cache: dict[str, tuple[dict[str, Any], bool, bool]] = {}

    raw_buckets: dict[str, list[tuple[tuple[int, int, str, str, str], dict[str, Any]]]] = {
        key: [] for key in _NEXT_BATCH_BUCKET_ORDER
    }

    def _build_entry(
        *,
        item_id: str,
        uid: str,
        epic_name: str,
        title: str,
        category: str,
        severity: str,
        status: str,
        review_status: str,
        quarantine: bool,
        visibility: str,
        is_private: bool,
        has_decision_gate: bool,
        recommended_action: str,
        recommended_cmd: str,
        priority: int | None = None,
    ) -> tuple[tuple[int, int, str, str, str], dict[str, Any]] | None:
        cls = classify_next_batch_tier(
            category=category,
            is_quarantined=quarantine,
            is_private=is_private,
            exclude_private=bool(exclude_private),
            has_decision_gate=has_decision_gate,
            autopilot_enabled=autopilot_enabled,
            autopilot_tier2_allowed=bool(autopilot_tier2_allowed),
        )
        if not cls["allowed"]:
            return None
        entry = {
            "id": item_id,
            "uid": uid,
            "epic": epic_name,
            "title": title,
            "category": category,
            "severity": severity,
            "status": status,
            "review_status": review_status,
            "quarantine": bool(quarantine),
            "visibility": visibility,
            "autopilot_tier": cls["tier"],
            "auto_action": cls["auto_action"],
            "recommended_action": recommended_action,
            "recommended_cmd": recommended_cmd,
        }
        return _audit_item_sort_key(entry, priority=priority), entry

    for ep in epics:
        ep_meta = _read_epic_meta_dict(ep, em)
        ep_is_priv, ep_scope = _resolve_epic_effective_scope(
            ep,
            ep_meta,
            repo_root=root,
            policy=policy,
            configured_streams=configured_streams,
            streams_mod=_cns_streams,
            mount_scope_roots=nb_mount_roots,
            mount_scope_ok=nb_mount_ok,
            sidecar_map=nb_sidecar_map,
            sidecar_failed=nb_sidecar_failed,
        )
        if eff_exclude_private and ep_is_priv:
            continue
        if not _viewer_can_see_scope(eff_viewer, ep_scope):
            continue
        ep_status = str(ep_meta.get("status") or "").strip().lower()
        ep_kind = str(ep_meta.get("kind") or "").strip().lower()
        ep_stream = str(ep_meta.get("stream") or "").strip().lower()
        ep_title = _extract_epic_title(ep, ep_meta, em)
        cards, _errs = em.load_cards(ep, viewer=eff_viewer)
        follow_map: dict[str, str | None] | None = None
        moved_follow_fn = getattr(em, "moved_follow", None)
        if callable(moved_follow_fn):
            try:
                try:
                    follow_map = moved_follow_fn(ep, cards, viewer=eff_viewer)
                except TypeError:
                    follow_map = moved_follow_fn(ep, cards)
            except Exception:
                follow_map = None

        visible_cards: dict[str, Any] = {}
        locked_card_count = 0
        for cid, c in cards.items():
            if str(getattr(c, "read_state", "readable") or "readable") in ("locked", "redacted"):
                locked_card_count += 1
                continue
            if c.error:
                continue
            if c.meta.get("archived") is True or c.meta.get("trashed") is True:
                continue
            c_scope = _resolve_card_effective_scope(
                ep,
                c,
                ep_scope,
                repo_root=root,
                policy=policy,
                streams_mod=_cns_streams,
                sidecar_map=nb_sidecar_map,
                sidecar_failed=nb_sidecar_failed,
            )
            if not _viewer_can_see_scope(eff_viewer, c_scope):
                locked_card_count += 1
                continue
            c_is_priv = bool(
                c_scope in ("local_private", _SCOPE_CONFLICT) or c_scope == "repo_private"
            )
            if exclude_private and c_is_priv:
                continue
            visible_cards[cid] = (c, c_is_priv, c_scope)

        total_open_card_count = locked_card_count + sum(
            1
            for c in cards.values()
            if str(getattr(c, "read_state", "readable") or "readable") not in ("locked", "redacted")
            and not c.error
            and c.meta.get("archived") is not True
            and c.meta.get("trashed") is not True
            and c.status in ("open", "todo", "in_progress", "blocked")
        )
        open_card_count = sum(
            1
            for c, _cp, _cs in visible_cards.values()
            if c.status in ("open", "todo", "in_progress", "blocked")
        )
        done_card_count = sum(1 for c, _cp, _cs in visible_cards.values() if c.status == "done")

        is_standing_inbox = (
            ep_kind in ("triage_inbox", "standing_stream")
            or ep_stream == "inbox"
            or ep.name.lower() == "inbox"
        )
        if ep_status == "active" and not is_standing_inbox and done_card_count >= 1 and total_open_card_count == 0:
            ep_vis = (
                ep_scope
                if ep_scope.startswith(("mount:", "tenant:", "stream:"))
                else _normalize_item_visibility(ep_is_priv=ep_is_priv, raw_vis=ep_meta.get("visibility"))
            )
            built = _build_entry(
                item_id=ep.name,
                uid=ep.name,
                epic_name=ep.name,
                title=ep_title,
                category="closeout_candidate",
                severity="P2",
                status=ep_status,
                review_status="reviewed",
                quarantine=False,
                visibility=ep_vis,
                is_private=ep_is_priv,
                has_decision_gate=False,
                recommended_action=f"Close out completed epic {ep.name} ({done_card_count} done, 0 open)",
                recommended_cmd="cns gc --shipped --dry-run",
            )
            if built is not None:
                raw_buckets["closeout_candidates"].append(built)

        is_bug_or_inbox_epic = (
            ep_kind in ("triage_inbox", "inbox", "bugs")
            or ep_stream in ("inbox", "bugs")
            or "inbox" in ep.name.lower()
            or "bug" in ep.name.lower()
        )

        for cid, (c, c_is_priv, c_scope) in visible_cards.items():
            if c.status in ("moved", "dropped"):
                continue
            uid = f"{ep.name}/{c.id}"
            sev = _normalize_card_severity(c, em)
            prio = em.card_priority(c)
            rev_status = _normalize_item_review_status(c)
            vis = (
                c_scope
                if c_scope.startswith(("mount:", "tenant:", "stream:"))
                else _normalize_item_visibility(ep_is_priv=ep_is_priv or c_is_priv, card=c)
            )
            is_open_status = c.status in em.OPEN_STATUSES or c.status == "open"

            is_quarantined = is_open_status and _is_card_quarantined_for_audit(
                c,
                epic_root=ep.root,
                repo_root=root,
                epic_meta=ep_meta,
                epic_mod=em,
                epic_cache=quarantine_epic_cache,
            )

            awaiting_val = bool(
                c.opt("awaiting")
                or c.opt("awaiting_kind")
                or c.meta.get("awaiting_human") is True
            )
            decision_blocked = False
            if is_open_status and not is_quarantined:
                try:
                    blocking = em._card_blocking_decisions_safe(
                        c,
                        repo_root=root,
                        epic_root=ep.root,
                        all_cards=cards,
                    )
                    decision_blocked = bool(blocking)
                except Exception:
                    decision_blocked = True

            if is_quarantined:
                built = _build_entry(
                    item_id=c.id,
                    uid=uid,
                    epic_name=ep.name,
                    title=c.title,
                    category="quarantined_intake",
                    severity=sev,
                    status=c.status,
                    review_status=rev_status,
                    quarantine=True,
                    visibility=vis,
                    is_private=c_is_priv,
                    has_decision_gate=True,
                    recommended_action="Review and triage quarantined intake item (promote, route, or drop)",
                    recommended_cmd=f"cns intake triage {c.id} --action promote --to-epic <EPIC>",
                    priority=prio,
                )
                if built is not None:
                    raw_buckets["quarantined_intake"].append(built)
                continue

            is_blocked_or_awaiting = c.status == "blocked" or awaiting_val or decision_blocked
            is_fast_filed = c.meta.get("fast_filed") is True

            if is_fast_filed and is_open_status and not is_blocked_or_awaiting:
                built = _build_entry(
                    item_id=c.id,
                    uid=uid,
                    epic_name=ep.name,
                    title=c.title,
                    category="fast_filed",
                    severity=sev,
                    status=c.status,
                    review_status=rev_status,
                    quarantine=False,
                    visibility=vis,
                    is_private=c_is_priv,
                    has_decision_gate=(rev_status == "draft"),
                    recommended_action="Complete triage (add Acceptance/spec/owns_paths and clear fast_filed)",
                    recommended_cmd=f"cns triage {c.id} --epic {ep.name} --mark-triaged",
                    priority=prio,
                )
                if built is not None:
                    raw_buckets["fast_filed"].append(built)
                continue

            if (is_open_status and is_blocked_or_awaiting) or rev_status == "draft":
                if rev_status == "draft" and not is_blocked_or_awaiting:
                    rec_action = "Review draft working note/card and mark reviewed"
                    rec_cmd = f"cns review {c.id} --epic {ep.name} --by <reviewer>"
                elif awaiting_val or decision_blocked:
                    rec_action = "Resolve human wait or pending decision gate"
                    rec_cmd = f"cns status {c.id} todo --epic {ep.name} --note \"<resolution>\""
                else:
                    rec_action = "Unblock card or resolve dependency"
                    rec_cmd = f"cns status {c.id} todo --epic {ep.name} --note \"<unblocked>\""
                built = _build_entry(
                    item_id=c.id,
                    uid=uid,
                    epic_name=ep.name,
                    title=c.title,
                    category="draft_or_blocked",
                    severity=sev,
                    status=c.status,
                    review_status=rev_status,
                    quarantine=False,
                    visibility=vis,
                    is_private=c_is_priv,
                    has_decision_gate=True,
                    recommended_action=rec_action,
                    recommended_cmd=rec_cmd,
                    priority=prio,
                )
                if built is not None:
                    raw_buckets["needs_review_or_blocked"].append(built)
                continue

            if c.status != "todo":
                continue
            if em.is_ledger_card(c, repo_root=root) or em.is_card_held(c):
                continue
            if not all(em.dep_done(cards, d, follow_map) for d in c.deps):
                continue

            is_quick_win = is_bug_or_inbox_epic or em.is_bug_card(c) or open_card_count <= 3
            if is_quick_win:
                built = _build_entry(
                    item_id=c.id,
                    uid=uid,
                    epic_name=ep.name,
                    title=c.title,
                    category="ready_quick_win",
                    severity=sev,
                    status=c.status,
                    review_status=rev_status,
                    quarantine=False,
                    visibility=vis,
                    is_private=c_is_priv,
                    has_decision_gate=False,
                    recommended_action="Claim and execute ready quick-win card",
                    recommended_cmd=f"cns claim {c.id} --epic {ep.name} --agent <agent>",
                    priority=prio,
                )
                if built is not None:
                    raw_buckets["ready_quick_wins"].append(built)
            elif include_planned_epics:
                built = _build_entry(
                    item_id=c.id,
                    uid=uid,
                    epic_name=ep.name,
                    title=c.title,
                    category="planned_epic",
                    severity=sev,
                    status=c.status,
                    review_status=rev_status,
                    quarantine=False,
                    visibility=vis,
                    is_private=c_is_priv,
                    has_decision_gate=False,
                    recommended_action="Review or claim card in larger planned epic",
                    recommended_cmd=f"cns claim {c.id} --epic {ep.name} --agent <agent>",
                    priority=prio,
                )
                if built is not None:
                    raw_buckets["planned_epics"].append(built)

    if cns_followon is not None and hasattr(cns_followon, "list_followons"):
        try:
            open_fos = cns_followon.list_followons(
                root,
                status="open",
                exclude_private=eff_exclude_private,
            )
        except Exception:
            open_fos = []
        for fo in open_fos:
            fo_id = str(fo.get("id") or "").strip()
            if not fo_id:
                continue
            fo_vis = _normalize_item_visibility(ep_is_priv=False, raw_vis=fo.get("visibility") or "public")
            fo_is_priv = fo_vis != "public"
            fo_trust = str(fo.get("trust_tier") or "local_self").strip().lower()
            fo_quarantine = fo_trust in ("untrusted_external", "untrusted_runner_stdout")
            fo_kind = str(fo.get("kind") or "implied").strip().lower()
            fo_has_gate = fo_kind == "decision" or bool(fo.get("touches_protected_path"))
            fo_sev = str(fo.get("severity") or "P2").strip().upper()
            if fo_sev not in ("P0", "P1", "P2", "P3"):
                fo_sev = "P2"
            fo_epic = str(fo.get("source_epic") or fo.get("unblocks_stream") or "followons").strip() or "followons"
            if fo_has_gate:
                rec_action = "Resolve human decision follow-on"
                rec_cmd = f"cns followon resolve {fo_id} --resolution \"<decision>\""
            else:
                rec_action = "Triage open follow-on (promote to card, answer, or drop)"
                rec_cmd = (
                    f"cns followon promote {fo_id} --epic {fo_epic}"
                    if fo_epic and fo_epic != "followons"
                    else f"cns followon promote {fo_id}"
                )
            built = _build_entry(
                item_id=fo_id,
                uid=fo_id,
                epic_name=fo_epic,
                title=str(fo.get("title") or fo_id),
                category="open_followon",
                severity=fo_sev,
                status=str(fo.get("status") or "open"),
                review_status="unreviewed",
                quarantine=fo_quarantine,
                visibility=fo_vis,
                is_private=fo_is_priv,
                has_decision_gate=fo_has_gate,
                recommended_action=rec_action,
                recommended_cmd=rec_cmd,
            )
            if built is not None:
                raw_buckets["open_followons"].append(built)

    buckets: dict[str, list[dict[str, Any]]] = {}
    full_counts: dict[str, int] = {}
    tier_counts = {
        "tier1_auto_safe": 0,
        "tier2_policy_bounded": 0,
        "tier3_human_approval": 0,
    }
    truncated = False

    for bkey in _NEXT_BATCH_BUCKET_ORDER:
        sorted_pairs = sorted(raw_buckets[bkey], key=lambda pair: pair[0])
        full_items = [pair[1] for pair in sorted_pairs]
        full_counts[bkey] = len(full_items)
        for item in full_items:
            t = item["autopilot_tier"]
            if t in tier_counts:
                tier_counts[t] += 1
        if len(full_items) > eff_limit:
            truncated = True
        buckets[bkey] = full_items[:eff_limit]

    autopilot_plan: dict[str, list[dict[str, Any]]] = {
        "auto_safe": [],
        "policy_bounded": [],
        "escalate_human": [],
    }
    for bkey in _NEXT_BATCH_BUCKET_ORDER:
        for item in buckets[bkey]:
            tier = item["autopilot_tier"]
            if tier == "tier1_auto_safe":
                autopilot_plan["auto_safe"].append(item)
            elif tier == "tier2_policy_bounded":
                autopilot_plan["policy_bounded"].append(item)
            else:
                autopilot_plan["escalate_human"].append(item)

    total_actionable = sum(full_counts.values())
    summary: dict[str, int] = {
        "quarantined_intake": full_counts["quarantined_intake"],
        "fast_filed": full_counts["fast_filed"],
        "open_followons": full_counts["open_followons"],
        "closeout_candidates": full_counts["closeout_candidates"],
        "needs_review_or_blocked": full_counts["needs_review_or_blocked"],
        "ready_quick_wins": full_counts["ready_quick_wins"],
        "planned_epics": full_counts["planned_epics"],
        "total_actionable": total_actionable,
        "tier1_count": tier_counts["tier1_auto_safe"],
        "tier2_count": tier_counts["tier2_policy_bounded"],
        "tier3_count": tier_counts["tier3_human_approval"],
    }

    upstream_drift = _build_upstream_drift_summary(root, exclude_private=bool(exclude_private))

    return {
        "schema_version": 1,
        "mode": norm_mode,
        "exclude_private": bool(exclude_private),
        "include_planned_epics": bool(include_planned_epics),
        "autopilot_tier2_allowed": bool(autopilot_tier2_allowed),
        "limit": eff_limit,
        "truncated": truncated,
        "summary": summary,
        "buckets": buckets,
        "autopilot_plan": autopilot_plan,
        "upstream_drift": upstream_drift,
    }


def _format_upstream_drift_line(audit: dict[str, Any]) -> str | None:
    ud = audit.get("upstream_drift") if isinstance(audit.get("upstream_drift"), dict) else None
    if not ud or not ud.get("enabled"):
        return None
    count = int(ud.get("actionable_count") or 0)
    if count <= 0:
        return None
    ids = [str(it.get("id") or "") for it in (ud.get("items") or [])[:5] if isinstance(it, dict) and it.get("id")]
    ids_label = ", ".join(ids) if ids else "drift"
    mode = str(ud.get("remediation_mode") or "report_only")
    cmd = str(ud.get("recommended_cmd") or "cns upstream check --card")
    return f"Upstream Drift: {count} actionable ({ids_label}) [mode={mode}] -> $ {cmd}"


def format_next_batch_audit(audit: dict[str, Any]) -> str:
    """Render a crisp, plain-English terminal summary from ``build_next_batch_audit()``."""
    summary = audit.get("summary") if isinstance(audit.get("summary"), dict) else {}
    buckets = audit.get("buckets") if isinstance(audit.get("buckets"), dict) else {}
    mode = str(audit.get("mode") or "interactive")
    exclude_private = bool(audit.get("exclude_private", False))
    total = int(summary.get("total_actionable", 0) or 0)
    t1 = int(summary.get("tier1_count", 0) or 0)
    t2 = int(summary.get("tier2_count", 0) or 0)
    t3 = int(summary.get("tier3_count", 0) or 0)

    priv_note = " | privacy=public-only" if exclude_private else ""
    lines: list[str] = [
        f"Next-Batch Triage Audit ({total} actionable | mode={mode}{priv_note})",
        f"Policy Tiers: Tier-1 Auto-Safe={t1}, Tier-2 Policy-Bounded={t2}, Tier-3 Human Approval={t3}",
    ]

    if total == 0:
        lines.append("Backlog is clear — nothing awaiting triage, closeout, or dispatch.")
        ud_line = _format_upstream_drift_line(audit)
        if ud_line:
            lines.append(ud_line)
        return "\n".join(lines)

    for bkey in _NEXT_BATCH_BUCKET_ORDER:
        items = buckets.get(bkey) or []
        full_count = int(summary.get(bkey, len(items)) or 0)
        if not items and full_count == 0:
            continue
        label = _NEXT_BATCH_BUCKET_LABELS.get(bkey, bkey)
        lines.append("")
        shown_note = f" (showing {len(items)} of {full_count})" if full_count > len(items) else ""
        lines.append(f"## {label} [{full_count}]{shown_note}")
        for it in items:
            uid = str(it.get("uid") or it.get("id") or "")
            title = str(it.get("title") or "").strip()
            sev = str(it.get("severity") or "P2")
            tier = str(it.get("autopilot_tier") or "tier3_human_approval")
            action = str(it.get("auto_action") or "suggest")
            cmd = str(it.get("recommended_cmd") or "").strip()
            q_tag = " [QUARANTINED]" if it.get("quarantine") else ""
            lines.append(f"  - [{sev}] {uid}{q_tag} — {title} ({tier}, {action})")
            if cmd:
                lines.append(f"      $ {cmd}")

    if audit.get("truncated"):
        lines.append("")
        lines.append(f"Note: some buckets were capped at limit={audit.get('limit')}.")

    ud_line = _format_upstream_drift_line(audit)
    if ud_line:
        lines.append("")
        lines.append(ud_line)

    return "\n".join(lines)


__all__ = [
    "BACKLOG_PROMOTION_GATE_VERDICTS",
    "NEXT_BATCH_TIERS",
    "PROMOTED_LEDGER_FILENAME",
    "audit_backlog_reconciliation",
    "audit_overlap_with_decisions",
    "build_next_batch_audit",
    "classify_next_batch_tier",
    "doctor_backlog_findings",
    "evaluate_backlog_promotion_gate",
    "find_promoted_ledger_record",
    "format_next_batch_audit",
    "load_promoted_ledger",
    "load_promoted_ledger_entries",
    "promote_card",
    "promoted_ledger_path",
    "validate_epic_promotion_links",
]
