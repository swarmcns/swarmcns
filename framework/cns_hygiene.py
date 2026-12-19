"""Pure-stdlib zero-network offline backlog hygiene engine for EOS (v1.10.0).

Pure Python 3.9+ stdlib + sibling EOS modules (``cns_backlog``, ``cns_config``,
``cns_privacy``, ``epic``). Zero network imports, zero ``framework -> modules``
imports, zero ``shell=True``, zero nested locks, and zero file mutations.

Enforces strict PRIV-06 disjoint partitioning:
  - Resolves ``cns_privacy.load_privacy_policy(repo_root)``,
    ``cns_privacy.is_epic_in_private_stream()``, and
    ``cns_privacy.card_matches_private_policy()`` BEFORE tokenizing any card.
  - Public duplicate clustering, IDF/token sets, and findings operate strictly on
    ``public_partition`` (ZERO private IDs, titles, or tokens ever enter
    public findings).
  - Private findings are emitted ONLY when ``include_private=True`` AND
    ``exclude_private=False``, under a separate ``"private_findings"`` key.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import re
from typing import Any

try:
    import cns_backlog
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_backlog

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config

try:
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_privacy


_HYGIENE_STOPWORDS: frozenset[str] = frozenset({
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "into",
    "over",
    "under",
    "are",
    "was",
    "were",
    "has",
    "have",
    "had",
    "not",
    "but",
    "can",
    "will",
    "should",
    "must",
    "use",
    "used",
    "using",
    "our",
    "your",
    "all",
    "any",
    "each",
    "only",
    "also",
    "when",
    "where",
    "which",
    "what",
    "who",
    "how",
    "none",
})

_WORD_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\b")
_PLACEHOLDER_ONLY_RE = re.compile(r"^<[^>\n]{2,}>$")
_PLACEHOLDER_GENERIC_RE = re.compile(r"^<(?:tbd|todo|placeholder|fill\s+in|none)>$", re.IGNORECASE)
_GHERKIN_GIVEN_RE = re.compile(r"^\s*(?:[-*]|\d+\.)?\s*(?:\*\*|__)?given\b", re.IGNORECASE)
_GHERKIN_WHEN_RE = re.compile(r"^\s*(?:[-*]|\d+\.)?\s*(?:\*\*|__)?when\b", re.IGNORECASE)
_GHERKIN_THEN_RE = re.compile(r"^\s*(?:[-*]|\d+\.)?\s*(?:\*\*|__)?then\b", re.IGNORECASE)
_NON_CODE_ADMIN_STAGES: frozenset[str] = frozenset({"DEC", "INB", "KFL", "COND", "X", "Z", "D"})


def _storage_spi() -> Any:
    """Lazy-load pure-stdlib ``cns_storage`` (+ default ``git_plain`` factory)."""
    try:
        import cns_storage as _cs
        import cns_storage_git as _csg  # noqa: F401
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs  # type: ignore[no-redef]
        from . import cns_storage_git as _csg  # type: ignore[no-redef,F401]
    return _cs


def _resolve_epic_mod(epic_mod: Any | None = None) -> Any:
    return cns_backlog._resolve_epic_mod(epic_mod)


def _strip_fenced_code_blocks(text: str) -> str:
    """Strip triple-backtick and triple-tilde fenced code blocks from Markdown."""
    out: list[str] = []
    fence_marker: str | None = None
    for line in str(text or "").splitlines():
        stripped = line.lstrip()
        if fence_marker is None:
            if stripped.startswith("```"):
                fence_marker = "```"
                continue
            if stripped.startswith("~~~"):
                fence_marker = "~~~"
                continue
            out.append(line)
        else:
            if stripped.startswith(fence_marker):
                fence_marker = None
    return "\n".join(out)


def check_gherkin_acceptance(text: str) -> dict[str, Any]:
    """Verify non-fenced Given / When / Then lines exist in acceptance text."""
    prose = _strip_fenced_code_blocks(text)
    has_given = False
    has_when = False
    has_then = False
    for line in prose.splitlines():
        if _GHERKIN_GIVEN_RE.match(line):
            has_given = True
        if _GHERKIN_WHEN_RE.match(line):
            has_when = True
        if _GHERKIN_THEN_RE.match(line):
            has_then = True
    missing: list[str] = []
    if not has_given:
        missing.append("Given")
    if not has_when:
        missing.append("When")
    if not has_then:
        missing.append("Then")
    return {
        "ok": has_given and has_when and has_then,
        "has_given": has_given,
        "has_when": has_when,
        "has_then": has_then,
        "missing": missing,
    }


def _is_placeholder_section(raw_text: str, canonical_placeholder: str) -> bool:
    stripped = str(raw_text or "").strip()
    if not stripped:
        return True
    if canonical_placeholder and canonical_placeholder in stripped:
        return True
    if _PLACEHOLDER_ONLY_RE.fullmatch(stripped) or _PLACEHOLDER_GENERIC_RE.fullmatch(stripped):
        return True
    non_empty_lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    if non_empty_lines and all(_PLACEHOLDER_ONLY_RE.fullmatch(ln) for ln in non_empty_lines):
        return True
    return False


def _tokenize_title_and_scope(title: str, scope: str) -> set[str]:
    combined = f"{title or ''}\n{scope or ''}".lower()
    return {
        tok
        for tok in _WORD_TOKEN_RE.findall(combined)
        if tok not in _HYGIENE_STOPWORDS
    }


def _parse_card_date(raw_val: str | None) -> date | None:
    if not raw_val:
        return None
    m = _DATE_PREFIX_RE.match(str(raw_val).strip())
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%d").date()
    except ValueError:
        return None


def _is_non_code_standing_epic(epic: Any, root: Path) -> bool:
    try:
        streams = cns_privacy._load_all_configured_streams(root)
        matched = cns_privacy._resolve_stream_for_epic(epic.root, root, streams)
        if matched is not None:
            ss = cns_config.resolve_stream_settings(matched, repo_root=root)
            if ss.get("skeptic_policy") in ("skip", "skip_non_code"):
                return True
    except (OSError, ValueError, KeyError):
        return False
    return False


def _is_code_stage_card(card: Any, epic: Any, root: Path, epic_mod: Any, non_code_epic: bool) -> bool:
    if non_code_epic:
        return False
    if epic_mod.is_ledger_card(card, repo_root=root):
        return False
    stage = str(card.stage or "").strip().upper()
    if stage in _NON_CODE_ADMIN_STAGES:
        return False
    return True


def _compute_readiness_score(
    *,
    total_cards: int,
    duplicates_count: int,
    stale_count: int,
    placeholder_count: int,
    gherkin_failures_count: int,
    broken_deps_count: int,
    missing_owns_paths_count: int = 0,
    promotion_errors_count: int = 0,
) -> int:
    if total_cards == 0 and promotion_errors_count == 0:
        return 100
    weighted = (
        broken_deps_count * 2.0
        + gherkin_failures_count * 1.5
        + duplicates_count * 1.5
        + placeholder_count * 1.2
        + stale_count * 1.0
        + missing_owns_paths_count * 0.4
        + promotion_errors_count * 2.0
    )
    if weighted <= 0.0:
        return 100
    denom = max(total_cards, 1)
    penalty = round(min(100.0, (weighted / denom) * 35.0))
    return max(0, min(100, int(100 - penalty)))


def _discover_epics_for_hygiene(
    root: Path,
    em: Any,
    *,
    include_private_dirs: bool,
    policy: dict[str, Any],
    configured_streams: list[dict[str, Any]],
) -> list[Any]:
    epics = cns_backlog._discover_all_epics(root, em)
    seen_roots: set[Path] = {Path(ep.root).expanduser().resolve() for ep in epics}
    if include_private_dirs:
        for ep_dir in cns_privacy._discover_epic_dirs_for_privacy(root, configured_streams, policy):
            res = ep_dir.resolve()
            if res in seen_roots or ep_dir.is_symlink():
                continue
            if not any((res / m / "EPIC.md").is_file() and (res / m / "work").is_dir() for m in ("_cns", "_eos")):
                continue
            try:
                ep_obj = em.load_epic(res)
            except Exception:  # noqa: BLE001 - skip malformed/unreadable optional epic dir
                continue
            seen_roots.add(res)
            epics.append(ep_obj)
    return sorted(epics, key=lambda e: (e.name, str(e.root)))


def _epic_matches_filter(ep: Any, root: Path, epic_filter: str) -> bool:
    clean = epic_filter.strip().rstrip("/")
    if not clean:
        return True
    if ep.name == clean or ep.root.name == clean:
        return True
    if ep.display(ep.root).rstrip("/") == clean:
        return True
    cand = Path(clean).expanduser()
    resolved = cand.resolve() if cand.is_absolute() else (root / cand).resolve()
    return resolved == Path(ep.root).expanduser().resolve()


def _cards_are_linked_pair(c1: Any, ep1: Any, c2: Any, ep2: Any) -> bool:
    uid1 = f"{ep1.name}/{c1.id}"
    uid2 = f"{ep2.name}/{c2.id}"
    if c1.opt("promoted_from") == uid2 or c2.opt("promoted_from") == uid1:
        return True
    if c1.opt("moved_to") == uid2 or c2.opt("moved_to") == uid1:
        return True
    if uid2 in c1.lst("supersedes") or uid1 in c2.lst("supersedes"):
        return True
    if uid2 in c1.lst("superseded_by") or uid1 in c2.lst("superseded_by"):
        return True
    return False


def _analyze_partition(
    *,
    epics: list[Any],
    cards_by_epic: dict[str, dict[str, Any]],
    dep_cards_by_epic: dict[str, dict[str, Any]] | None = None,
    epic_status_by_name: dict[str, str],
    root: Path,
    em: Any,
    eff_today: date,
    stale_days: int,
    duplicate_threshold: float,
    check_gherkin: bool,
    promotion_errors_count: int = 0,
) -> dict[str, Any]:
    """Run all deterministic hygiene checks strictly inside one isolated visibility partition."""
    findings: list[dict[str, Any]] = []
    duplicate_clusters: list[dict[str, Any]] = []
    partition_cards_by_epic = dep_cards_by_epic if dep_cards_by_epic is not None else cards_by_epic

    open_entries: list[tuple[Any, Any, set[str]]] = []
    per_epic_counts: dict[str, dict[str, Any]] = {}

    for ep in epics:
        epic_cards = cards_by_epic.get(ep.name) or {}
        if not epic_cards and not epics:
            continue
        non_code_ep = _is_non_code_standing_epic(ep, root)
        ep_counts: dict[str, Any] = {
            "epic": ep.name,
            "path": ep.display(ep.root),
            "status": epic_status_by_name.get(ep.name, ""),
            "total_cards": 0,
            "open_cards": 0,
            "duplicates_count": 0,
            "stale_count": 0,
            "placeholder_count": 0,
            "gherkin_failures_count": 0,
            "broken_deps_count": 0,
            "missing_owns_paths_count": 0,
            "fast_filed_count": 0,
            "readiness_score": 100,
        }
        per_epic_counts[ep.name] = ep_counts

        for c in epic_cards.values():
            if c.error:
                continue
            if c.meta.get("archived") is True or c.meta.get("trashed") is True:
                continue
            ep_counts["total_cards"] += 1
            uid = f"{ep.name}/{c.id}"
            rel_path = ep.display(c.path)
            is_open = c.status in em.OPEN_STATUSES
            if is_open:
                ep_counts["open_cards"] += 1

            sections = cns_backlog._extract_body_sections(c.body)
            raw_scope = sections.get("scope", "")
            raw_acc = sections.get("acceptance", "")
            scope_is_placeholder = _is_placeholder_section(raw_scope, em.PLACEHOLDER_SCOPE)
            acc_is_placeholder = _is_placeholder_section(raw_acc, em.PLACEHOLDER_ACCEPTANCE)

            # 1. Tokenize ONLY within this partition for near-duplicate detection
            if is_open:
                clean_scope = "" if scope_is_placeholder else raw_scope
                tokens = _tokenize_title_and_scope(c.title, clean_scope)
                if tokens:
                    open_entries.append((ep, c, tokens))

            # 2. Stale untouched cards (todo / blocked older than stale_days)
            if c.status in ("todo", "blocked"):
                ref_date = _parse_card_date(c.opt("updated")) or _parse_card_date(c.opt("created"))
                if ref_date is not None:
                    age_days = (eff_today - ref_date).days
                    if age_days > stale_days:
                        ep_counts["stale_count"] += 1
                        findings.append({
                            "code": "stale_card",
                            "severity": "warning",
                            "epic": ep.name,
                            "card_id": c.id,
                            "uid": uid,
                            "path": rel_path,
                            "status": c.status,
                            "updated": ref_date.isoformat(),
                            "age_days": age_days,
                            "title": c.title,
                            "summary": (
                                f"{uid} ({c.status}) has not been updated for {age_days} days "
                                f"(last updated {ref_date.isoformat()}, threshold {stale_days}d)."
                            ),
                        })

            # 3. Placeholder / missing scope or acceptance
            if is_open:
                missing_secs: list[str] = []
                if scope_is_placeholder:
                    missing_secs.append("Scope")
                if acc_is_placeholder:
                    missing_secs.append("Acceptance")
                if missing_secs:
                    ep_counts["placeholder_count"] += 1
                    findings.append({
                        "code": "placeholder_or_missing_section",
                        "severity": "warning",
                        "epic": ep.name,
                        "card_id": c.id,
                        "uid": uid,
                        "path": rel_path,
                        "missing_sections": missing_secs,
                        "title": c.title,
                        "summary": (
                            f"{uid} has placeholder or missing {', '.join(missing_secs)} section(s)."
                        ),
                    })

            # 3b. Fast-filed cards still awaiting a deeper triage pass (never affects readiness score)
            if is_open and c.meta.get("fast_filed") is True:
                ep_counts["fast_filed_count"] += 1
                src_repo = c.opt("source_repo")
                findings.append({
                    "code": "fast_filed_needs_triage",
                    "severity": "warning",
                    "epic": ep.name,
                    "card_id": c.id,
                    "uid": uid,
                    "path": rel_path,
                    "title": c.title,
                    "source_repo": src_repo,
                    "summary": (
                        f"{uid} is Fast-filed · Needs Triage"
                        + (f" (filed from repo {src_repo})" if src_repo else "")
                        + "."
                    ),
                    "recommendation": (
                        f"Run a deeper triage pass on {uid} (root cause, Acceptance, owns_paths) before pulling it "
                        f"into an Epic/Spec; then `epic.py triage {c.id} --epic <EPIC> --acceptance \"...\"` "
                        "(or --mark-triaged) to clear the stamp."
                    ),
                })

            # 4. Optional Gherkin AC check
            card_tags_low = {t.strip().lower() for t in c.lst("tags")}
            wants_gherkin = (
                bool(check_gherkin)
                or str(c.opt("ac_format") or "").strip().lower() == "gherkin"
                or "gherkin-ac-required" in card_tags_low
            )
            if is_open and wants_gherkin:
                gk = check_gherkin_acceptance(raw_acc)
                if not gk["ok"]:
                    ep_counts["gherkin_failures_count"] += 1
                    findings.append({
                        "code": "gherkin_ac_invalid",
                        "severity": "warning",
                        "epic": ep.name,
                        "card_id": c.id,
                        "uid": uid,
                        "path": rel_path,
                        "missing_clauses": gk["missing"],
                        "title": c.title,
                        "summary": (
                            f"{uid} failed Gherkin Acceptance check (missing {', '.join(gk['missing'])})."
                        ),
                    })

            # 5a. Broken or self-referential depends_on
            if c.status != "dropped":
                for dep in c.deps:
                    reason: str | None = None
                    sev = "error"
                    if dep == c.id:
                        reason = "self_referential_dep"
                    elif "/" in dep:
                        tgt_ep, tgt_cid = dep.split("/", 1)
                        tgt_ep = tgt_ep.strip()
                        tgt_cid = tgt_cid.strip()
                        tgt_cards = partition_cards_by_epic.get(tgt_ep) or {}
                        if not tgt_ep or not tgt_cid or tgt_cid not in tgt_cards:
                            reason = "missing_dep"
                        elif tgt_ep == ep.name and tgt_cid == c.id:
                            reason = "self_referential_dep"
                        elif tgt_cards[tgt_cid].status == "dropped" and is_open:
                            reason = "dropped_dep"
                            sev = "warning"
                    elif dep not in epic_cards:
                        reason = "missing_dep"
                    elif epic_cards[dep].status == "dropped" and is_open:
                        reason = "dropped_dep"
                        sev = "warning"
                    if reason is not None:
                        ep_counts["broken_deps_count"] += 1
                        findings.append({
                            "code": "broken_dependency",
                            "severity": sev,
                            "epic": ep.name,
                            "card_id": c.id,
                            "uid": uid,
                            "path": rel_path,
                            "dep": dep,
                            "reason": reason,
                            "title": c.title,
                            "summary": f"{uid} depends_on {dep!r} ({reason.replace('_', ' ')}).",
                        })

            # 5b. Missing owns_paths on active/todo code-stage cards (advisory)
            if c.status in ("todo", "in_progress", "blocked") and _is_code_stage_card(
                c, ep, root, em, non_code_ep
            ):
                if not c.lst("owns_paths"):
                    ep_counts["missing_owns_paths_count"] += 1
                    findings.append({
                        "code": "missing_owns_paths",
                        "severity": "warning",
                        "epic": ep.name,
                        "card_id": c.id,
                        "uid": uid,
                        "path": rel_path,
                        "stage": c.stage,
                        "status": c.status,
                        "title": c.title,
                        "summary": f"{uid} ({c.stage}, {c.status}) has empty owns_paths (advisory).",
                    })

    # Pairwise token-Jaccard duplicate clustering strictly within partition
    n = len(open_entries)
    adj: dict[int, list[tuple[int, float, list[str]]]] = {i: [] for i in range(n)}
    for i in range(n):
        ep1, c1, t1 = open_entries[i]
        for j in range(i + 1, n):
            ep2, c2, t2 = open_entries[j]
            if _cards_are_linked_pair(c1, ep1, c2, ep2):
                continue
            union = t1 | t2
            if not union:
                continue
            inter = t1 & t2
            sim = len(inter) / len(union)
            if sim >= duplicate_threshold:
                shared = sorted(inter)[:8]
                adj[i].append((j, sim, shared))
                adj[j].append((i, sim, shared))

    visited: set[int] = set()
    cluster_idx = 0
    for start in range(n):
        if start in visited or not adj[start]:
            continue
        stack = [start]
        comp: list[int] = []
        visited.add(start)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nxt, _sim, _shared in adj[cur]:
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
        if len(comp) < 2:
            continue
        cluster_idx += 1
        comp_sorted = sorted(comp, key=lambda idx: (open_entries[idx][0].name, open_entries[idx][1].id))
        comp_set = set(comp_sorted)
        sims: list[float] = []
        shared_all: set[str] = set()
        for u in comp_sorted:
            for v, sim, shared in adj[u]:
                if v in comp_set and u < v:
                    sims.append(sim)
                    shared_all.update(shared)
        cluster_cards = [
            {
                "uid": f"{open_entries[idx][0].name}/{open_entries[idx][1].id}",
                "epic": open_entries[idx][0].name,
                "card_id": open_entries[idx][1].id,
                "title": open_entries[idx][1].title,
                "status": open_entries[idx][1].status,
                "path": open_entries[idx][0].display(open_entries[idx][1].path),
            }
            for idx in comp_sorted
        ]
        involved_epics = sorted({item["epic"] for item in cluster_cards})
        for ep_name in involved_epics:
            if ep_name in per_epic_counts:
                per_epic_counts[ep_name]["duplicates_count"] += 1
        max_sim = round(max(sims), 3) if sims else 0.0
        min_sim = round(min(sims), 3) if sims else 0.0
        cluster_entry = {
            "cluster_id": f"DUP-{cluster_idx:03d}",
            "cards": cluster_cards,
            "epics": involved_epics,
            "max_similarity": max_sim,
            "min_similarity": min_sim,
            "shared_tokens": sorted(shared_all)[:10],
        }
        duplicate_clusters.append(cluster_entry)
        uid_list = ", ".join(item["uid"] for item in cluster_cards[:5])
        findings.append({
            "code": "duplicate_cluster",
            "severity": "warning",
            "cluster_id": cluster_entry["cluster_id"],
            "epics": involved_epics,
            "cards": cluster_cards,
            "max_similarity": max_sim,
            "min_similarity": min_sim,
            "shared_tokens": cluster_entry["shared_tokens"],
            "path": cluster_cards[0]["path"],
            "uid": cluster_cards[0]["uid"],
            "summary": (
                f"Potential near-duplicate cards ({uid_list}; max Jaccard={max_sim:.2f}, "
                f"shared={', '.join(cluster_entry['shared_tokens'][:5])})."
            ),
        })

    for ep_counts in per_epic_counts.values():
        ep_counts["readiness_score"] = _compute_readiness_score(
            total_cards=ep_counts["total_cards"],
            duplicates_count=ep_counts["duplicates_count"],
            stale_count=ep_counts["stale_count"],
            placeholder_count=ep_counts["placeholder_count"],
            gherkin_failures_count=ep_counts["gherkin_failures_count"],
            broken_deps_count=ep_counts["broken_deps_count"],
            missing_owns_paths_count=ep_counts["missing_owns_paths_count"],
        )

    total_cards = sum(ec["total_cards"] for ec in per_epic_counts.values())
    open_cards = sum(ec["open_cards"] for ec in per_epic_counts.values())
    duplicates_count = len(duplicate_clusters)
    stale_count = sum(1 for f in findings if f["code"] == "stale_card")
    placeholder_count = sum(1 for f in findings if f["code"] == "placeholder_or_missing_section")
    gherkin_failures_count = sum(1 for f in findings if f["code"] == "gherkin_ac_invalid")
    broken_deps_count = sum(1 for f in findings if f["code"] == "broken_dependency")
    missing_owns_paths_count = sum(1 for f in findings if f["code"] == "missing_owns_paths")
    fast_filed_count = sum(1 for f in findings if f["code"] == "fast_filed_needs_triage")
    error_findings_count = sum(1 for f in findings if f.get("severity") == "error")
    errors_count = error_findings_count + int(promotion_errors_count or 0)

    readiness_score = _compute_readiness_score(
        total_cards=total_cards,
        duplicates_count=duplicates_count,
        stale_count=stale_count,
        placeholder_count=placeholder_count,
        gherkin_failures_count=gherkin_failures_count,
        broken_deps_count=broken_deps_count,
        missing_owns_paths_count=missing_owns_paths_count,
        promotion_errors_count=promotion_errors_count,
    )

    return {
        "summary": {
            "epics_scanned": len(per_epic_counts),
            "total_cards": total_cards,
            "open_cards": open_cards,
            "duplicates_count": duplicates_count,
            "stale_count": stale_count,
            "placeholder_count": placeholder_count,
            "gherkin_failures_count": gherkin_failures_count,
            "broken_deps_count": broken_deps_count,
            "missing_owns_paths_count": missing_owns_paths_count,
            "fast_filed_count": fast_filed_count,
            "errors_count": errors_count,
            "readiness_score": readiness_score,
        },
        "per_epic": [per_epic_counts[k] for k in sorted(per_epic_counts)],
        "duplicate_clusters": duplicate_clusters,
        "findings": findings,
    }


def _filter_promotion_report(
    promo_rep: dict[str, Any],
    *,
    selected_epic_names: set[str] | None,
) -> dict[str, Any]:
    if selected_epic_names is None:
        return {
            "ok": bool(promo_rep.get("ok", True)),
            "verdict": str(promo_rep.get("verdict") or "ok"),
            "hard_errors_count": len(promo_rep.get("hard_errors") or []),
            "stale_watchlist_count": len(promo_rep.get("stale_watchlist") or []),
            "shipped_overlap_count": len(promo_rep.get("shipped_overlap") or []),
            "hard_errors": list(promo_rep.get("hard_errors") or []),
            "stale_watchlist": list(promo_rep.get("stale_watchlist") or []),
            "shipped_overlap": list(promo_rep.get("shipped_overlap") or []),
        }

    def _matches(item: dict[str, Any]) -> bool:
        for key in ("uid", "src_uid", "dest_uid"):
            val = str(item.get(key) or "")
            if "/" in val and val.split("/", 1)[0] in selected_epic_names:
                return True
        for tgt in item.get("matched_targets") or []:
            ep_name = str(tgt).split("/", 1)[0]
            if ep_name in selected_epic_names:
                return True
        return False

    hard_errors = [x for x in (promo_rep.get("hard_errors") or []) if _matches(x)]
    stale_watchlist = [x for x in (promo_rep.get("stale_watchlist") or []) if _matches(x)]
    shipped_overlap = [x for x in (promo_rep.get("shipped_overlap") or []) if _matches(x)]
    all_items = [*hard_errors, *stale_watchlist, *shipped_overlap]
    present_codes = {x.get("code") for x in all_items}
    verdict = "ok"
    for cand in (
        "error_unclosed_promoted_source",
        "error_mismatched_promotion_link",
        "error_stale_watchlist_reference",
        "warn_shipped_backlog_overlap",
    ):
        if cand in present_codes:
            verdict = cand
            break
    return {
        "ok": len(hard_errors) == 0,
        "verdict": verdict,
        "hard_errors_count": len(hard_errors),
        "stale_watchlist_count": len(stale_watchlist),
        "shipped_overlap_count": len(shipped_overlap),
        "hard_errors": hard_errors,
        "stale_watchlist": stale_watchlist,
        "shipped_overlap": shipped_overlap,
    }


def _discover_epics_and_cards_non_posix(
    store: Any,
    *,
    root: Path,
    em: Any,
    viewer: Any,
    show_private: bool,
    policy: dict[str, Any],
    configured_streams: list[dict[str, Any]],
) -> tuple[list[Any], dict[str, dict[str, Any]], dict[str, str]]:
    """Discover epics and cards from a non-POSIX ArtifactStoreProvider (e.g. sqlite_local)."""
    cs = _storage_spi()
    entries = store.list_refs("", viewer=viewer, recursive=True)
    epic_meta_refs: dict[str, tuple[str, Any]] = {}
    card_refs_by_epic: dict[str, list[tuple[str, Any]]] = {}

    for entry in entries:
        key = entry.ref.logical_key
        parts = key.split("/")
        if len(parts) >= 2 and parts[-1] == "EPIC.md" and parts[-2] in ("_cns", "_eos"):
            ep_rel = "/".join(parts[:-2])
            if not ep_rel:
                continue
            # Prefer canonical _cns over legacy _eos if both exist
            prev = epic_meta_refs.get(ep_rel)
            if prev is None or (prev[0] == "_eos" and parts[-2] == "_cns"):
                epic_meta_refs[ep_rel] = (parts[-2], entry.ref)
        elif len(parts) >= 3 and parts[-2] == "work" and parts[-3] in ("_cns", "_eos") and parts[-1].endswith(".md"):
            ep_rel = "/".join(parts[:-3])
            if not ep_rel:
                continue
            card_refs_by_epic.setdefault(ep_rel, []).append((parts[-3], entry.ref))

    epics: list[Any] = []
    cards_by_ep_name: dict[str, dict[str, Any]] = {}
    status_by_ep_name: dict[str, str] = {}

    for ep_rel in sorted(epic_meta_refs):
        meta_dir_name, epic_ref = epic_meta_refs[ep_rel]
        ep_res = store.read(epic_ref, viewer=viewer)
        if not isinstance(ep_res, cs.Readable):
            # Fail-closed: skip Locked/Redacted epics when viewer lacks clearance (never coerce to "")
            if not show_private:
                continue
            cs.unwrap_readable(ep_res)
        ep_text = ep_res.as_text()
        ep_fm_text, _ep_body, _ = em.split_front_matter(ep_text)
        if ep_text.lstrip().startswith("---") and ep_fm_text is None:
            ep_fm: dict[str, Any] = {"private": True, "visibility": "local_private"}
        else:
            try:
                parsed_ep_fm = cns_config.yaml_safe_load(ep_fm_text or "") if ep_fm_text else {}
            except Exception:  # noqa: BLE001 - fail closed on malformed EPIC.md frontmatter
                parsed_ep_fm = {"private": True, "visibility": "local_private"}
            if not isinstance(parsed_ep_fm, dict):
                ep_fm = {"private": True, "visibility": "local_private"}
            else:
                ep_fm = parsed_ep_fm
        ep_root = root / ep_rel
        ep_name = ep_root.name

        class _SpiEpic:
            def __init__(self, r: Path, n: str, st: str, fm: dict[str, Any], rel: str, md: str) -> None:
                self.root = r
                self.name = n
                self.status = st
                self.meta = fm
                self.rel = rel
                self.meta_dir_name = md

            def display(self, p: Path) -> str:
                try:
                    return Path(p).resolve().relative_to(root).as_posix()
                except (ValueError, OSError):
                    return Path(p).as_posix()

        ep_obj = _SpiEpic(
            ep_root,
            ep_name,
            str(ep_fm.get("status") or "").strip().lower(),
            ep_fm,
            ep_rel,
            meta_dir_name,
        )
        ep_cards: dict[str, Any] = {}
        for _md_name, cref in sorted(card_refs_by_epic.get(ep_rel, ()), key=lambda item: item[1].logical_key):
            c_res = store.read(cref, viewer=viewer)
            if not isinstance(c_res, cs.Readable):
                if not show_private:
                    continue
                cs.unwrap_readable(c_res)
            c_text = c_res.as_text()
            fm_text, body, _ = em.split_front_matter(c_text)
            c_fm = cns_config.yaml_safe_load(fm_text or "") if fm_text else {}
            if not isinstance(c_fm, dict):
                continue
            card_path = root / cref.logical_key
            card = em.Card(path=card_path, meta=c_fm, body=body)
            cid = str(getattr(card, "id", "") or Path(cref.logical_key).stem).strip()
            if cid:
                ep_cards[cid] = card
        epics.append(ep_obj)
        cards_by_ep_name[ep_name] = ep_cards
        status_by_ep_name[ep_name] = ep_obj.status

    return epics, cards_by_ep_name, status_by_ep_name


def audit_backlog_hygiene(
    repo_root: Path | str,
    *,
    epic_filter: str | None = None,
    stale_days: int = 90,
    duplicate_threshold: float = 0.55,
    check_gherkin: bool = False,
    exclude_private: bool = True,
    include_private: bool = False,
    today: date | None = None,
    epic_mod: Any | None = None,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any]:
    """Run deterministic, zero-network, read-only backlog hygiene audit across ``repo_root``."""
    if isinstance(stale_days, bool) or not isinstance(stale_days, int) or stale_days < 0:
        raise ValueError(f"stale_days must be a non-negative integer, got {stale_days!r}")
    if (
        isinstance(duplicate_threshold, bool)
        or not isinstance(duplicate_threshold, (int, float))
        or not (0.0 <= float(duplicate_threshold) <= 1.0)
    ):
        raise ValueError(
            f"duplicate_threshold must be between 0.0 and 1.0, got {duplicate_threshold!r}"
        )

    cs = _storage_spi()
    em = _resolve_epic_mod(epic_mod)
    root = Path(repo_root).expanduser().resolve()
    eff_today = today if today is not None else em.now_et().date()
    show_private = bool(include_private) and (not bool(exclude_private))
    if viewer is None:
        eff_viewer = cs.ViewerContext.from_exclude_private(not show_private)
    else:
        eff_viewer = viewer
        if not show_private:
            eff_viewer = eff_viewer.restrict(frozenset({cs.SCOPE_PUBLIC}))

    # Resolve live privacy policy BEFORE loading or tokenizing any cards.
    policy = cns_privacy.load_privacy_policy(root)
    configured_streams = cns_privacy._load_all_configured_streams(root)

    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    is_non_posix = not bool(eff_store.capabilities().posix_path_backed)
    non_posix_cards_by_epic: dict[str, dict[str, Any]] = {}
    non_posix_status_by_epic: dict[str, str] = {}
    if is_non_posix:
        all_epics, non_posix_cards_by_epic, non_posix_status_by_epic = _discover_epics_and_cards_non_posix(
            eff_store,
            root=root,
            em=em,
            viewer=eff_viewer,
            show_private=show_private,
            policy=policy,
            configured_streams=configured_streams,
        )
    else:
        all_epics = _discover_epics_for_hygiene(
            root,
            em,
            include_private_dirs=show_private,
            policy=policy,
            configured_streams=configured_streams,
        )

    public_epics: list[Any] = []
    private_epics: list[Any] = []
    public_cards_by_epic: dict[str, dict[str, Any]] = {}
    private_cards_by_epic: dict[str, dict[str, Any]] = {}
    public_dep_cards_by_epic: dict[str, dict[str, Any]] = {}
    private_dep_cards_by_epic: dict[str, dict[str, Any]] = {}
    epic_status_by_name: dict[str, str] = {}

    try:
        import streams as _cns_streams
    except ImportError:
        from . import streams as _cns_streams

    for ep in all_epics:
        ep_meta = (
            dict(getattr(ep, "meta", None) or {})
            if is_non_posix
            else cns_backlog._read_epic_meta_dict(ep, em)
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
            or ep_explicit_scope == cs.SCOPE_LOCAL_PRIVATE
        )
        ep_is_priv = bool(
            cns_backlog._is_epic_in_private_partition(
                ep,
                repo_root=root,
                policy=policy,
                configured_streams=configured_streams,
            )
            or ep_meta_is_priv
        )
        # Never tokenize or retain private epics unless caller explicitly enabled BOTH flags.
        if ep_is_priv and not show_private:
            continue
        ep_scope = _cns_streams._derive_item_scope_id(
            explicit_scope=ep_meta.get("scope_id"),
            visibility=ep_meta.get("visibility"),
            is_private=ep_is_priv,
        )
        if ep_meta_is_priv and ep_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
            ep_scope = cs.SCOPE_LOCAL_PRIVATE
        elif ep_is_priv and ep_scope == cs.SCOPE_PUBLIC:
            ep_scope = cs.SCOPE_LOCAL_PRIVATE
        elif ep_vis_norm in ("repo_private", "tracked") and ep_scope == cs.SCOPE_PUBLIC:
            ep_scope = cs.SCOPE_REPO_PRIVATE
        try:
            if not eff_viewer.can_see(cs.validate_scope_id(ep_scope)):
                continue
        except ValueError:
            continue

        matches_filter = (not epic_filter) or _epic_matches_filter(ep, root, epic_filter)
        if is_non_posix:
            cards = non_posix_cards_by_epic.get(ep.name) or {}
            ep_status_val = non_posix_status_by_epic.get(ep.name, "")
        else:
            cards, _load_errs = em.load_cards(ep, store=eff_store, viewer=eff_viewer)
            ep_status_val = cns_backlog._read_epic_status(ep, em)
        pub_cards: dict[str, Any] = {}
        priv_cards: dict[str, Any] = {}

        for cid, c in cards.items():
            c_read_state = str(getattr(c, "read_state", "readable") or "readable")
            if c_read_state in ("locked", "redacted"):
                continue
            c_scope = str(
                getattr(c, "scope_id", None)
                or (c.meta.get("scope_id") if isinstance(getattr(c, "meta", None), dict) else None)
                or ""
            ).strip()
            if c_scope:
                try:
                    if not eff_viewer.can_see(cs.validate_scope_id(c_scope)):
                        continue
                except ValueError:
                    continue
            if c.error:
                continue
            c_is_priv = cns_backlog._is_card_in_private_partition(
                ep_is_priv,
                c,
                policy=policy,
                repo_root=root,
            )
            c_meta = c.meta if isinstance(getattr(c, "meta", None), dict) else {}
            c_vis_raw = c_meta.get("visibility")
            c_vis_norm = str(c_vis_raw or "").strip().lower() if c_vis_raw is not True else "private"
            c_priv_raw = c_meta.get("private")
            c_is_priv_raw = c_meta.get("is_private")
            c_meta_is_priv = bool(
                c_priv_raw is True
                or (isinstance(c_priv_raw, str) and c_priv_raw.strip().lower() in ("true", "yes", "1"))
                or c_is_priv_raw is True
                or (isinstance(c_is_priv_raw, str) and c_is_priv_raw.strip().lower() in ("true", "yes", "1"))
                or c_vis_raw is True
                or c_vis_norm in ("private", "local_private")
            )
            c_is_lp = bool(
                ep_scope == cs.SCOPE_LOCAL_PRIVATE
                or cns_privacy.card_has_local_private_policy(
                    c_meta, root, epic_root=ep.root, policy=policy
                )
            )
            derived_scope = _cns_streams._derive_item_scope_id(
                explicit_scope=c_scope or None,
                visibility=c.opt("visibility"),
                is_private=c_is_lp,
            )
            if c_is_lp and derived_scope in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                derived_scope = cs.SCOPE_LOCAL_PRIVATE
            elif ep_scope == cs.SCOPE_LOCAL_PRIVATE:
                derived_scope = cs.SCOPE_LOCAL_PRIVATE
            elif c_vis_norm in ("repo_private", "tracked") and derived_scope == cs.SCOPE_PUBLIC:
                derived_scope = cs.SCOPE_REPO_PRIVATE
            if derived_scope == cs.SCOPE_PUBLIC and ep_scope != cs.SCOPE_PUBLIC:
                derived_scope = ep_scope
            elif derived_scope == cs.SCOPE_REPO_PRIVATE and ep_scope not in (cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE):
                derived_scope = ep_scope
            try:
                if not eff_viewer.can_see(cs.validate_scope_id(derived_scope)):
                    continue
            except ValueError:
                continue
            if c_is_priv:
                if show_private:
                    priv_cards[cid] = c
            else:
                pub_cards[cid] = c

        if not ep_is_priv:
            public_dep_cards_by_epic[ep.name] = pub_cards
            if matches_filter:
                epic_status_by_name[ep.name] = ep_status_val
                public_epics.append(ep)
                public_cards_by_epic[ep.name] = pub_cards
        if show_private and (ep_is_priv or priv_cards):
            private_dep_cards_by_epic[ep.name] = priv_cards
            if matches_filter:
                epic_status_by_name[ep.name] = ep_status_val
                private_epics.append(ep)
                private_cards_by_epic[ep.name] = priv_cards

    # Delegate promotion/overlap reconciliation strictly within public partition first
    if is_non_posix:
        pub_promo_raw: dict[str, Any] = {
            "ok": True,
            "verdict": "ok",
            "hard_errors": [],
            "stale_watchlist": [],
            "shipped_overlap": [],
            "reconciliation_mode": "non_posix_skipped",
        }
    else:
        pub_promo_raw = cns_backlog.audit_backlog_reconciliation(
            root,
            strict=False,
            include_shipped_overlap=True,
            exclude_private=True,
            epic_mod=em,
        )
    pub_epic_names = {ep.name for ep in public_epics} if epic_filter else None
    promotion_summary = _filter_promotion_report(pub_promo_raw, selected_epic_names=pub_epic_names)

    public_res = _analyze_partition(
        epics=public_epics,
        cards_by_epic=public_cards_by_epic,
        dep_cards_by_epic=public_dep_cards_by_epic,
        epic_status_by_name=epic_status_by_name,
        root=root,
        em=em,
        eff_today=eff_today,
        stale_days=stale_days,
        duplicate_threshold=float(duplicate_threshold),
        check_gherkin=bool(check_gherkin),
        promotion_errors_count=promotion_summary["hard_errors_count"],
    )

    result: dict[str, Any] = {
        "ok": True,
        "read_only": True,
        "repo_root": str(root),
        "as_of": eff_today.isoformat(),
        "epic_filter": epic_filter,
        "stale_days": stale_days,
        "duplicate_threshold": float(duplicate_threshold),
        "check_gherkin": bool(check_gherkin),
        "exclude_private": bool(exclude_private),
        "include_private": bool(include_private),
        "summary": public_res["summary"],
        "per_epic": public_res["per_epic"],
        "duplicate_clusters": public_res["duplicate_clusters"],
        "findings": public_res["findings"],
        "promotion_summary": promotion_summary,
    }

    if show_private:
        priv_res = _analyze_partition(
            epics=private_epics,
            cards_by_epic=private_cards_by_epic,
            dep_cards_by_epic=private_dep_cards_by_epic,
            epic_status_by_name=epic_status_by_name,
            root=root,
            em=em,
            eff_today=eff_today,
            stale_days=stale_days,
            duplicate_threshold=float(duplicate_threshold),
            check_gherkin=bool(check_gherkin),
        )
        result["private_summary"] = priv_res["summary"]
        result["private_per_epic"] = priv_res["per_epic"]
        result["private_duplicate_clusters"] = priv_res["duplicate_clusters"]
        result["private_findings"] = priv_res["findings"]

    return result


def format_hygiene_markdown(report: dict[str, Any]) -> str:
    """Render an ``audit_backlog_hygiene()`` report dict as scannable Markdown."""
    summary = report.get("summary") or {}
    lines: list[str] = [
        "# EOS Backlog Hygiene Report",
        "",
        f"- **As of:** {report.get('as_of', '')}",
        f"- **Epics scanned:** {summary.get('epics_scanned', 0)}",
        f"- **Total cards:** {summary.get('total_cards', 0)} (open: {summary.get('open_cards', 0)})",
        f"- **Readiness score:** {summary.get('readiness_score', 100)} / 100",
        f"- **Near-duplicate clusters:** {summary.get('duplicates_count', 0)}",
        f"- **Stale cards:** {summary.get('stale_count', 0)}",
        f"- **Placeholder/missing Scope or Acceptance:** {summary.get('placeholder_count', 0)}",
        f"- **Gherkin AC failures:** {summary.get('gherkin_failures_count', 0)}",
        f"- **Broken dependencies:** {summary.get('broken_deps_count', 0)}",
        f"- **Missing owns_paths (advisory):** {summary.get('missing_owns_paths_count', 0)}",
        f"- **Fast-filed · Needs Triage:** {summary.get('fast_filed_count', 0)}",
    ]

    promo = report.get("promotion_summary") or {}
    lines.extend([
        "",
        "## Promotion & Overlap Summary",
        "",
        f"- **Verdict:** `{promo.get('verdict', 'ok')}`",
        f"- **Hard errors:** {promo.get('hard_errors_count', 0)}",
        f"- **Stale watchlist refs:** {promo.get('stale_watchlist_count', 0)}",
        f"- **Shipped backlog overlaps:** {promo.get('shipped_overlap_count', 0)}",
    ])

    per_epic = report.get("per_epic") or []
    if per_epic:
        lines.extend(["", "## Per-Epic Readiness", ""])
        lines.append("| Epic | Cards | Open | Duplicates | Stale | Placeholders | Gherkin | Broken Deps | Readiness |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for row in per_epic:
            lines.append(
                f"| {row.get('epic', '')} | {row.get('total_cards', 0)} | {row.get('open_cards', 0)} | "
                f"{row.get('duplicates_count', 0)} | {row.get('stale_count', 0)} | "
                f"{row.get('placeholder_count', 0)} | {row.get('gherkin_failures_count', 0)} | "
                f"{row.get('broken_deps_count', 0)} | {row.get('readiness_score', 100)} |"
            )

    findings = report.get("findings") or []
    lines.extend(["", "## Findings", ""])
    if not findings:
        lines.append("- None — all checked public backlog items passed hygiene checks.")
    else:
        for item in findings:
            sev = str(item.get("severity") or "warning").upper()
            code = str(item.get("code") or "hygiene")
            lines.append(f"- **[{sev}] `{code}`:** {item.get('summary', '')}")

    fast_filed_items = [f for f in findings if f.get("code") == "fast_filed_needs_triage"]
    if fast_filed_items:
        lines.extend([
            "",
            "## Fast-filed · Needs Triage",
            "",
            f"- {len(fast_filed_items)} quick-dropped card(s) lack full Acceptance/spec. "
            "Do a deeper triage pass (root cause, Acceptance, owns_paths) before pulling them into an Epic/Spec.",
        ])
        for item in fast_filed_items:
            lines.append(f"  - `{item.get('uid', '')}` — {item.get('title', '')}")

    if "private_findings" in report:
        priv_sum = report.get("private_summary") or {}
        priv_findings = report.get("private_findings") or []
        lines.extend([
            "",
            "## Private Stream Hygiene (Explicitly Requested)",
            "",
            f"- **Private epics scanned:** {priv_sum.get('epics_scanned', 0)}",
            f"- **Private cards:** {priv_sum.get('total_cards', 0)} (readiness: {priv_sum.get('readiness_score', 100)}/100)",
        ])
        if not priv_findings:
            lines.append("- None.")
        else:
            for item in priv_findings:
                sev = str(item.get("severity") or "warning").upper()
                code = str(item.get("code") or "hygiene")
                lines.append(f"- **[{sev}] `{code}`:** {item.get('summary', '')}")

    return "\n".join(lines) + "\n"


__all__ = [
    "audit_backlog_hygiene",
    "check_gherkin_acceptance",
    "format_hygiene_markdown",
]
