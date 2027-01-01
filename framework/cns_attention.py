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


def _spi_read_text(root: Path, path: Path, *, viewer: Any = None) -> str | None:
    """Read a repo-contained text file through ``cns_storage.ArtifactStoreProvider``."""
    if _has_symlink_segment(root, path):
        return None
    try:
        rel_key = path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return None
    try:
        prov = cns_storage.StoreRegistry.for_repo(root).get_provider()
        mount_id = str(getattr(prov, "mount_id", None) or cns_storage.DEFAULT_MOUNT)
        ref = cns_storage.ObjRef(backend=prov.capabilities().backend_id, mount=mount_id, logical_key=rel_key)
        eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
        res = prov.read(ref, viewer=eff_viewer)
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

_SEVERITY_RANK: dict[str, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
}

BLAST_RADIUS_FLAGS: dict[str, dict[str, str]] = {
    "secrets": {
        "id": "secrets",
        "severity": "critical",
        "label": "Secrets & Credentials",
        "description": "Touches secrets, credentials, .env files, tokens, or private keys.",
    },
    "destructive_delete": {
        "id": "destructive_delete",
        "severity": "critical",
        "label": "Destructive Delete",
        "description": "Deletes files, branches, repos, buckets, volumes, or database objects, or force-pushes.",
    },
    "prod_deploy": {
        "id": "prod_deploy",
        "severity": "critical",
        "label": "Production Deploy / DNS",
        "description": "Deploys to production, cuts release tags, publishes packages, or mutates DNS/infra.",
    },
    "public_visibility": {
        "id": "public_visibility",
        "severity": "critical",
        "label": "Public Visibility / PRIV-06",
        "description": "Flips private content public, risks external disclosure, or affects PRIV-06 boundaries.",
    },
    "iam_auth": {
        "id": "iam_auth",
        "severity": "high",
        "label": "IAM / Auth / Permissions",
        "description": "Changes authentication, authorization, RBAC, OAuth/OIDC, ACLs, or permission scopes.",
    },
    "billing_spend": {
        "id": "billing_spend",
        "severity": "high",
        "label": "Billing & Spend",
        "description": "Touches paid APIs, cloud budgets, spend caps, billing, invoices, or subscriptions.",
    },
    "schema_migration": {
        "id": "schema_migration",
        "severity": "high",
        "label": "Schema / Storage Migration",
        "description": "Modifies database schemas, migrations, backfills, or durable storage formats.",
    },
    "external_comms": {
        "id": "external_comms",
        "severity": "medium",
        "label": "External Communications",
        "description": "Sends emails, DMs, social posts, webhooks, broadcasts, or opens public PRs/issues.",
    },
}

_BLAST_RADIUS_TEXT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "secrets",
        re.compile(
            r"(?<!\w)\.env(?:\.[a-z0-9_-]+)?\b"
            r"|\b(?:secrets?|credentials?|api[\s_-]?keys?|private[\s_-]?keys?|access[\s_-]?tokens?|"
            r"refresh[\s_-]?tokens?|auth[\s_-]?tokens?|client[\s_-]?secrets?|signing[\s_-]?keys?|"
            r"ssh[\s_-]?keys?|encryption[\s_-]?keys?|master[\s_-]?keys?|id[\s_-]?rsa|id[\s_-]?ed25519|"
            r"passwords?|passphrases?|vault|keychain|kms|secret[\s_-]?mounts?|gitleaks)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "destructive_delete",
        re.compile(
            r"\b(?:rm\s+-[a-z]*[rf][a-z]*|rm\s+--recursive|shutil\.rmtree|"
            r"drop\s+(?:table|schema|database|db|index|column)|truncate\s+table|"
            r"delete\s+(?:branch|bucket|repo(?:sitory)?|database|db|table|schema|volume|cluster|"
            r"files?|records?|users?|data|dir(?:ectory)?)|"
            r"git\s+branch\s+-D|force[\s_-]?push|push\s+--force(?:-with-lease)?|push\s+-f|"
            r"wipe\s+(?:db|data|disk|repo|volume)|purge\s+(?:data|cache|records|bucket)|"
            r"destroy\s+(?:infra|cluster|stack|bucket|database|env)|"
            r"permanent(?:ly)?\s+delete|irreversible\s+delet(?:e|ion)|"
            r"destructive[\s_-]?delete)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prod_deploy",
        re.compile(
            r"\b(?:prod(?:uction)?[\s_-]+(?:deploy(?:ment)?|env(?:ironment)?|db|database|cluster|"
            r"rollout|server|service|release|config|cutover|k8s|kubernetes|cloudflare|railway)|"
            r"deploy(?:ing)?\s+(?:to\s+)?prod(?:uction)?|release[\s_-]+tags?|git[\s_-]+tag|"
            r"dns(?:\s+records?|\s+cutover|\s+change)?|cloudflare[\s_-]+(?:prod|workers?|dns)|"
            r"railway[\s_-]+(?:prod|deploy)|k8s[\s_-]+prod|kubernetes[\s_-]+prod|"
            r"helm[\s_-]+upgrade|terraform[\s_-]+apply|vercel\s+--prod|fly[\s_-]+deploy|"
            r"cut\s+(?:a\s+)?release|publish\s+(?:to\s+)?pypi|pypi[\s_-]+upload)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "public_visibility",
        re.compile(
            r"\b(?:priv-06|private\s*(?:->|→|to)\s*public|"
            r"flip(?:ping)?\s+(?:repo\s+|visibility\s+)?(?:to\s+)?public|"
            r"make\s+(?:repo|repository|project|epic|bucket|package)\s+public|"
            r"public[\s_-]+visibility|visibility\s*[:=]\s*public|"
            r"repo[\s_-]+posture\s*[:=]\s*public|"
            r"open[\s-]?source\s+(?:release|publish|repo)|"
            r"external[\s_-]+disclosure|declassif(?:y|ication)|"
            r"publicly\s+(?:publish|expose|release|share)|make[\s_-]+public)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "iam_auth",
        re.compile(
            r"\b(?:iam|rbac|abac|oauth2?|oidc|sso|saml|mfa|2fa|acls?|"
            r"auth(?:n|z|entication|orization)|auth[\s_-]+middleware|"
            r"permissions?|access[\s_-]+control|role[\s_-]+bindings?|"
            r"privilege[\s_-]+escalation|admin[\s_-]+roles?|jwt|csrf|"
            r"(?:oauth|iam|auth|token|permission|rbac|access)[\s_-]+scopes?|"
            r"scope[\s_-]+id|viewer[\s_-]+context|allowlist|entitlements?|iam[\s_-]+auth)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "billing_spend",
        re.compile(
            r"\b(?:billing|billed|invoices?|stripe|payments?|credit[\s_-]+cards?|"
            r"subscriptions?|spend[\s_-]+caps?|spend[\s_-]+limits?|"
            r"budget[\s_-]+(?:cap|limit|increase|change)|paid[\s_-]+apis?|"
            r"cloud[\s_-]+spend|paid[\s_-]+tier|cost[\s_-]+cap|quota[\s_-]+purchase|"
            r"ai[\s_-]+credits?|charge[\s_-]+card|pricing[\s_-]+change|paid[\s_-]+plan)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "schema_migration",
        re.compile(
            r"\b(?:schema[\s_-]+migrations?|db[\s_-]+migrations?|database[\s_-]+migrations?|"
            r"alembic|prisma[\s_-]+migrate|flyway|liquibase|knex[\s_-]+migrate|"
            r"drizzle(?:-kit)?\s+(?:push|migrate)|alter[\s_-]+table|create[\s_-]+table|"
            r"drop[\s_-]+column|add[\s_-]+column|backfill|storage[\s_-]+format[\s_-]+change|"
            r"schema[\s_-]+version[\s_-]+(?:bump|migration|upgrade|change)|"
            r"sqlite[\s_-]+migration|postgres(?:ql)?[\s_-]+migration)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "external_comms",
        re.compile(
            r"\b(?:emails?|e-mails?|smtp|sendgrid|resend|mailgun|social[\s_-]+posts?|"
            r"tweets?|linkedin[\s_-]+post|blog[\s_-]+posts?|newsletters?|press[\s_-]+release|"
            r"webhooks?|public[\s_-]+(?:pr|prs|pull[\s_-]+request|issue|issues|github[\s_-]+issue|"
            r"github[\s_-]+pr|announcement|discussion)|open(?:ing)?\s+(?:a\s+)?(?:public\s+)?pr|"
            r"external[\s_-]+(?:comms?|communications?|email|message|outreach|post|webhook)|"
            r"send(?:ing)?\s+(?:email|dm|dms|message|announcement|broadcast)|"
            r"broadcast(?:ing)?\s+(?:email|update)|slack[\s_-]+(?:post|webhook|broadcast)|"
            r"discord[\s_-]+(?:post|webhook|broadcast)|awesome-herdr[\s_-]+pr)\b",
            re.IGNORECASE,
        ),
    ),
)

_BLAST_RADIUS_PATH_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("secrets", re.compile(r"(?:^|/)(?:\.env(?:\.[a-z0-9_-]+)?|[^/]*\.(?:pem|key)|id_rsa|id_ed25519|secrets?|credentials?)(?:/|$|\.)", re.IGNORECASE)),
    ("iam_auth", re.compile(r"(?:^|/)(?:iam|auth|oauth|rbac|acl|permissions?)(?:/|$)", re.IGNORECASE)),
    ("prod_deploy", re.compile(r"(?:^|/)(?:deploy/prod|k8s/prod|kubernetes/prod|terraform/prod|helm|\.github/workflows/release)(?:/|$|\.)", re.IGNORECASE)),
    ("schema_migration", re.compile(r"(?:^|/)(?:migrations?|alembic|prisma/schema\.prisma|schema\.sql)(?:/|$)", re.IGNORECASE)),
)

_CUSTOM_REPLY_ACTIONS = frozenset({"custom", "reply", "answer"})
_CTRL_ESC_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _sanitize_brief_text(raw: Any, *, max_len: int = 240) -> str:
    """Scrub secrets and ANSI/control characters from freeform brief snippets."""
    txt = str(raw or "")
    if not txt:
        return ""
    txt = _CTRL_ESC_RE.sub(" ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    try:
        import cns_secret_patterns as _csp  # noqa: PLC0415

        if callable(getattr(_csp, "redact_secrets", None)):
            txt = str(_csp.redact_secrets(txt))
    except Exception:  # noqa: BLE001
        pass
    if max_len > 0 and len(txt) > max_len:
        return txt[: max_len - 1].rstrip() + "…"
    return txt


def _extract_item_paths(item: dict[str, Any], meta: dict[str, Any] | None = None) -> list[str]:
    """Collect candidate repo-relative paths from item/meta fields and freeform text."""
    raw_paths: list[str] = []
    sources: list[dict[str, Any]] = [item]
    if isinstance(meta, dict):
        sources.append(meta)
    for src in sources:
        for key in ("owns_paths", "paths", "affected_paths", "files"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                raw_paths.append(val.strip())
            elif isinstance(val, (list, tuple, set)):
                for p in val:
                    if str(p or "").strip():
                        raw_paths.append(str(p).strip())
        for key in ("path", "target"):
            val = src.get(key)
            if isinstance(val, str) and val.strip() and ("/" in val or "." in val):
                raw_paths.append(val.strip())
    blob = " ".join(
        str(src.get(k) or "")
        for src in sources
        for k in ("title", "summary", "message", "reason", "description", "note")
    )
    for extracted in _extract_candidate_repo_paths(blob):
        raw_paths.append(extracted)
    seen: set[str] = set()
    out: list[str] = []
    for p in raw_paths:
        norm = _normalize_repo_path_token(p)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _is_protected_repo_path(rel_path: str) -> bool:
    """Return True if ``rel_path`` overlaps ``cns_security.DEFAULT_PROTECTED_PATHS``."""
    low = rel_path.strip().replace("\\", "/").lstrip("./").lower()
    if not low:
        return False
    try:
        import fnmatch
        import cns_security as _csec  # noqa: PLC0415

        for pat in getattr(_csec, "DEFAULT_PROTECTED_PATHS", ()):
            pat_l = str(pat or "").strip().replace("\\", "/").lower()
            if not pat_l:
                continue
            if pat_l.endswith("/**"):
                prefix = pat_l[:-3]
                if low == prefix or low.startswith(prefix + "/"):
                    return True
            elif fnmatch.fnmatch(low, pat_l):
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _extract_raw_blast_radius_paths(item: dict[str, Any], meta: dict[str, Any] | None = None) -> list[str]:
    """Collect raw sanitized paths (including ``/abs/...`` and ``~/...``) for blast-radius scanning."""
    raw_paths: list[str] = []
    sources: list[dict[str, Any]] = [item]
    if isinstance(meta, dict):
        sources.append(meta)
    for src in sources:
        for key in ("owns_paths", "paths", "affected_paths", "files"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                raw_paths.append(val.strip())
            elif isinstance(val, (list, tuple, set)):
                for p in val:
                    if str(p or "").strip():
                        raw_paths.append(str(p).strip())
        for key in ("path", "target"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                raw_paths.append(val.strip())
    seen: set[str] = set()
    out: list[str] = []
    for p in raw_paths:
        clean = _sanitize_brief_text(p, max_len=300).replace("\\", "/").strip()
        if clean.startswith("./"):
            clean = clean[2:]
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def classify_blast_radius(
    item: dict[str, Any],
    *,
    repo_root: Path | str | None = None,
) -> tuple[list[dict[str, str]], str]:
    """Deterministically classify Policy & Security Blast-Radius flags and risk level.

    Returns ``(flags, risk_level)`` where ``risk_level`` is one of
    ``"critical" | "high" | "medium" | "low"``. Never executes network calls and
    never echoes raw secret values into flag reasons.
    """
    if not isinstance(item, dict):
        return [], "low"
    meta = item.get("_brief_meta") if isinstance(item.get("_brief_meta"), dict) else {}
    parts: list[str] = []
    for src in (item, meta):
        for key in (
            "title",
            "summary",
            "message",
            "reason",
            "description",
            "body",
            "note",
            "recommendation",
            "scope",
            "target",
        ):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val.strip())
        for key in ("kind", "action", "effect_class"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                # Normalize snake_case action identifiers so word boundaries match cleanly.
                parts.append(val.strip().replace("_", " "))
        for opt in (src.get("options") or []) if isinstance(src.get("options"), list) else []:
            if isinstance(opt, str):
                parts.append(opt)
            elif isinstance(opt, dict):
                parts.append(f"{opt.get('label') or ''} {opt.get('summary') or ''}")
    raw_blast_paths = _extract_raw_blast_radius_paths(item, meta)
    parts.extend(raw_blast_paths)
    scan_text = _sanitize_brief_text(" | ".join(parts), max_len=4000)
    cand_paths = _extract_item_paths(item, meta)
    all_scan_paths = list(dict.fromkeys([*raw_blast_paths, *cand_paths]))

    found: dict[str, dict[str, str]] = {}

    def _add_flag(flag_id: str, reason: str) -> None:
        if flag_id in found:
            return
        spec = BLAST_RADIUS_FLAGS[flag_id]
        found[flag_id] = {
            "id": spec["id"],
            "severity": spec["severity"],
            "label": spec["label"],
            "reason": _sanitize_brief_text(reason, max_len=140),
        }

    for flag_id, pat in _BLAST_RADIUS_TEXT_RULES:
        m = pat.search(scan_text)
        if m:
            matched_lbl = _sanitize_brief_text(m.group(0), max_len=40).lower()
            _add_flag(flag_id, f"matched signal '{matched_lbl}'")

    root_path: Path | None = None
    if repo_root is not None:
        try:
            rp = Path(repo_root).expanduser().resolve()
            if rp.is_dir():
                root_path = rp
        except OSError:
            root_path = None

    for rel_p in all_scan_paths:
        is_prot = _is_protected_repo_path(rel_p)
        exists_note = ""
        if (
            root_path is not None
            and not rel_p.startswith(("/", "~"))
            and _resolve_contained_non_symlink_path(root_path, rel_p) is not None
        ):
            exists_note = " (in repo)"
        for flag_id, pat in _BLAST_RADIUS_PATH_RULES:
            if pat.search(rel_p):
                prot_lbl = "protected path" if is_prot else "sensitive path"
                _add_flag(flag_id, f"references {prot_lbl} '{rel_p}'{exists_note}")

    ordered_flags = sorted(
        found.values(),
        key=lambda f: (_SEVERITY_RANK.get(f["severity"], 9), f["id"]),
    )
    if any(f["severity"] == "critical" for f in ordered_flags):
        risk_level = "critical"
    elif any(f["severity"] == "high" for f in ordered_flags) or len(ordered_flags) >= 2:
        risk_level = "high"
    elif any(f["severity"] == "medium" for f in ordered_flags):
        risk_level = "medium"
    else:
        risk_level = "low"
    return ordered_flags, risk_level


def _build_brief_options(
    item: dict[str, Any],
    meta: dict[str, Any],
    risk_level: str,
    flags: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], str]:
    """Derive 2-3 concise structured options and a 1-line recommendation."""
    cat = str(item.get("category") or "decisions").strip().lower()
    raw_rec = _sanitize_brief_text(item.get("recommendation") or meta.get("recommendation") or "", max_len=140)
    raw_opts = item.get("options") if isinstance(item.get("options"), list) else (
        meta.get("options") if isinstance(meta.get("options"), list) else []
    )
    flag_ids = ", ".join(f["id"] for f in flags[:3])
    is_high_risk = risk_level in ("critical", "high")

    options: list[dict[str, Any]] = []
    if raw_opts:
        for idx, opt in enumerate(raw_opts[:3]):
            if isinstance(opt, dict):
                oid = str(opt.get("id") or f"opt_{idx + 1}").strip()[:40]
                lbl = _sanitize_brief_text(opt.get("label") or opt.get("title") or oid, max_len=60)
                summ = _sanitize_brief_text(opt.get("summary") or opt.get("description") or "", max_len=120)
                rec_flag = bool(opt.get("recommended"))
            else:
                oid = f"opt_{idx + 1}"
                lbl = _sanitize_brief_text(opt, max_len=60)
                summ = ""
                rec_flag = False
            if not lbl:
                continue
            options.append({"id": oid, "label": lbl, "summary": summ, "recommended": rec_flag})
        if options and not any(o["recommended"] for o in options):
            # Never auto-recommend the first option blindly when critical/high flags are present.
            if is_high_risk and len(options) >= 2:
                options[1]["recommended"] = True
            else:
                options[0]["recommended"] = True
        if len(options) < 3 and not any(o["id"] == "custom" for o in options):
            options.append(
                {
                    "id": "custom",
                    "label": "Custom 3rd option",
                    "summary": "Provide your own instruction or alternate constraints.",
                    "recommended": False,
                }
            )
    else:
        if cat == "action_approvals":
            options = [
                {
                    "id": "approve",
                    "label": "Approve",
                    "summary": "Authorize this action under current policy.",
                    "recommended": not is_high_risk,
                },
                {
                    "id": "deny",
                    "label": "Deny",
                    "summary": "Block this action and keep repository state unchanged.",
                    "recommended": is_high_risk,
                },
                {
                    "id": "custom",
                    "label": "Custom reply",
                    "summary": "Specify narrower scope, conditions, or an alternate path.",
                    "recommended": False,
                },
            ]
        elif cat == "direct_mentions":
            options = [
                {
                    "id": "ack",
                    "label": "Acknowledge",
                    "summary": "Mark seen without changing direction.",
                    "recommended": risk_level == "low",
                },
                {
                    "id": "answer",
                    "label": "Reply with guidance",
                    "summary": "Answer directly on the board to unblock the sender.",
                    "recommended": risk_level != "low",
                },
                {
                    "id": "custom",
                    "label": "Custom instruction",
                    "summary": "Send an explicit alternative direction or redirect.",
                    "recommended": False,
                },
            ]
        elif cat == "owner_inbox":
            options = [
                {
                    "id": "ack",
                    "label": "Acknowledge",
                    "summary": "Confirm review and clear from OWNER_INBOX.",
                    "recommended": risk_level == "low",
                },
                {
                    "id": "hold",
                    "label": "Hold for follow-up",
                    "summary": "Keep open until your requested changes are addressed.",
                    "recommended": risk_level != "low",
                },
                {
                    "id": "custom",
                    "label": "Custom reply",
                    "summary": "Record your own note or alternate direction.",
                    "recommended": False,
                },
            ]
        elif cat == "awaiting_owner":
            options = [
                {
                    "id": "approve",
                    "label": "Unblock & continue",
                    "summary": "Acknowledge the wait-human gate and resume execution.",
                    "recommended": risk_level == "low",
                },
                {
                    "id": "hold",
                    "label": "Pause / redirect",
                    "summary": "Keep paused until blast-radius concerns are resolved.",
                    "recommended": risk_level != "low",
                },
                {
                    "id": "custom",
                    "label": "Custom direction",
                    "summary": "Provide explicit instructions for the next step.",
                    "recommended": False,
                },
            ]
        else:
            options = [
                {
                    "id": "accept",
                    "label": "Accept & proceed",
                    "summary": raw_rec or "Proceed with the proposed decision.",
                    "recommended": not is_high_risk,
                },
                {
                    "id": "defer",
                    "label": "Hold / defer",
                    "summary": "Pause or drop pending further review.",
                    "recommended": is_high_risk,
                },
                {
                    "id": "custom",
                    "label": "Custom 3rd option",
                    "summary": "Supply your own direction or modified constraints.",
                    "recommended": False,
                },
            ]

    rec_opt = next((o for o in options if o.get("recommended")), options[0])
    if flags and is_high_risk:
        recommendation = (
            f"{rec_opt['label']} — touches {flag_ids} ({risk_level} blast radius); "
            "review explicitly before authorizing."
        )
    elif flags:
        recommendation = f"{rec_opt['label']} — note {flag_ids} ({risk_level} blast radius)."
    elif raw_rec:
        recommendation = f"{rec_opt['label']} — {raw_rec}"
    else:
        recommendation = f"{rec_opt['label']} — low blast radius with no policy flags detected."
    return options[:3], _sanitize_brief_text(recommendation, max_len=180)


def build_anti_yolo_brief(
    item: dict[str, Any],
    *,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """Build a deterministic Anti-YOLO Decision Context Brief for one attention item.

    Guarantees 1-2 crisp context lines, deterministic blast-radius flags, risk level,
    2-3 structured options (never YOLO-recommending approve on high/critical items),
    a 1-line recommendation, and an explicit 3rd-option custom reply prompt.
    """
    if not isinstance(item, dict):
        item = {}
    meta = item.get("_brief_meta") if isinstance(item.get("_brief_meta"), dict) else {}
    flags, risk_level = classify_blast_radius(item, repo_root=repo_root)

    item_id = _sanitize_brief_text(item.get("id") or "item", max_len=64)
    cat = str(item.get("category") or "decisions").strip().lower()
    epic_id = _sanitize_brief_text(item.get("epic") or meta.get("source_epic") or "", max_len=48)
    card_id = _sanitize_brief_text(item.get("card") or meta.get("source_card") or "", max_len=48)
    author = _sanitize_brief_text(item.get("author") or meta.get("created_by") or "", max_len=48)
    session_id = _sanitize_brief_text(item.get("source_session") or meta.get("source_session") or "", max_len=24)
    cand_paths = _extract_item_paths(item, meta)

    origin_parts: list[str] = []
    if epic_id:
        origin_parts.append(epic_id)
    if card_id:
        origin_parts.append(card_id)
    if author:
        origin_parts.append(f"by {author}")
    if session_id:
        origin_parts.append(f"session {session_id[:12]}")
    if cand_paths:
        origin_parts.append(f"surface: {', '.join(cand_paths[:2])}")
    origin_line = f"Origin ({cat}): " + (" · ".join(origin_parts) if origin_parts else "unlinked active item")

    if flags:
        flag_names = ", ".join(f["id"] for f in flags[:4])
        why_line = f"Why you: Touches {risk_level} blast-radius area(s) ({flag_names}) — confirm explicitly before proceeding."
    elif cat == "action_approvals":
        why_line = "Why you: ActionPolicy gate requires explicit owner approval or denial before execution."
    elif cat == "direct_mentions":
        why_line = "Why you: Direct question/escalation addressed to you needs an answer or acknowledgment."
    elif cat == "owner_inbox":
        why_line = "Why you: Pending OWNER_INBOX note flagged for your review."
    elif cat == "awaiting_owner":
        why_line = "Why you: Card is paused in wait-human status until you reply or approve."
    else:
        why_line = "Why you: Open decision awaits your choice (or a custom direction) to unblock work."

    context_lines = [
        _sanitize_brief_text(origin_line, max_len=160),
        _sanitize_brief_text(why_line, max_len=160),
    ]
    options, recommendation = _build_brief_options(item, meta, risk_level, flags)
    custom_reply_prompt = (
        f"Or enter a custom direction / 3rd option "
        f'(CLI: cns attention --resolve {item_id} --action custom --note "<your instruction>").'
    )
    gate_decision = "allow_brief_with_guardrail" if risk_level in ("critical", "high") else "allow_recap"
    try:
        try:
            import cns_recap as _cns_recap  # type: ignore[import-not-found]
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_recap as _cns_recap  # type: ignore[no-redef]
        item_scope = str(item.get("scope_id") or meta.get("scope_id") or "public").strip().lower()
        target_is_priv = item_scope != "public"
        gate_decision = str(
            _cns_recap.evaluate_recap_and_brief_gate(
                viewer_can_see_private=True,
                exclude_private=False,
                target_is_private=target_is_priv,
                scope_matches=True,
                has_critical_blast_radius=(risk_level in ("critical", "high")),
                brief_has_context_and_options=bool(context_lines and len(options) >= 2),
                custom_reply_available=bool(custom_reply_prompt),
            )
        )
    except Exception:  # noqa: BLE001
        pass
    return {
        "context_lines": context_lines,
        "blast_radius_flags": flags,
        "risk_level": risk_level,
        "options": options,
        "recommendation": recommendation,
        "custom_reply_prompt": custom_reply_prompt,
        "gate_decision": gate_decision,
    }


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


def _ack_key(category: str, item_id: str) -> str:
    cat = str(category or "").strip().lower()
    iid = str(item_id or "").strip()
    return f"{cat}:{iid}" if cat else iid


def _is_locally_acked(local_acks: set[str], category: str, item_id: str, *extra_ids: str) -> bool:
    """Check namespaced ``category:item_id`` ack key with legacy bare-ID compatibility."""
    if not local_acks:
        return False
    for cand in (item_id, *extra_ids):
        c = str(cand or "").strip()
        if not c:
            continue
        if _ack_key(category, c) in local_acks or c in local_acks:
            return True
    return False


def _save_local_ack(
    root: Path,
    item_id: str,
    *,
    category: str = "",
    actor: str = "owner",
    note: str = "",
) -> None:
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
    store_key = _ack_key(category, item_id) if category else str(item_id or "").strip()
    acked = set(str(x).strip() for x in (data.get("acked_ids") or []) if str(x).strip())
    acked.add(store_key)
    data["acked_ids"] = sorted(acked)
    recs = dict(data.get("records") or {}) if isinstance(data.get("records"), dict) else {}
    recs[store_key] = {"actor": actor, "category": category or None, "note": note[:280], "acked_at": _utc_now_iso()}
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


def _parse_inbox_entries(path: Path, *, root: Path | None = None, viewer: Any = None) -> list[dict[str, Any]]:
    if not path.is_file() or path.is_symlink():
        return []
    eff_root = root if root is not None else path.parent
    raw_txt = _spi_read_text(eff_root, path, viewer=viewer)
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
                entries = _parse_inbox_entries(cns_config.resolve_epic_meta_dir(ep_dir) / "OWNER_INBOX.md", root=root, viewer=viewer)
        else:
            entries = _parse_inbox_entries(cns_config.resolve_epic_meta_dir(ep_dir) / "OWNER_INBOX.md", root=root, viewer=viewer)
        for e in entries:
            iid = str(e.get("id") or "").strip()
            if not iid or iid in seen_ids or _is_locally_acked(local_acks, "owner_inbox", iid):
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
                    "scope_id": e_scope,
                    "kind": str(e.get("kind") or "note").strip().lower(),
                    "status": st,
                    "title": str(e.get("message") or e.get("title") or iid).strip()[:200],
                    "author": str(e.get("author") or "").strip() or None,
                    "created_at": str(e.get("created") or "").strip() or None,
                    "nav_target": f"audit:inbox::{eid}",
                    "_brief_meta": {
                        "message": str(e.get("message") or "").strip(),
                        "options": e.get("options") if isinstance(e.get("options"), list) else [],
                        "recommendation": str(e.get("recommendation") or "").strip(),
                        "scope_id": e_scope,
                    },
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
        if not mid or mid in seen or _is_locally_acked(local_acks, "direct_mentions", mid):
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
                "_brief_meta": {
                    "message": str(row.get("message") or row.get("summary") or "").strip(),
                    "source_session": str(row.get("session_id") or row.get("source_session") or "").strip(),
                },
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
        text = _spi_read_text(root, dec_path, viewer=viewer)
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
            if did in seen or _is_locally_acked(local_acks, "decisions", did):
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
                    "_brief_meta": {"summary": body},
                }
            )

    # Also include open/pending entries from .cns-local/decision_ledger.json (gated when exclude_private is active).
    if not exclude_private and (viewer is None or viewer.can_see("local_private")):
        dl_path = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local") / "decision_ledger.json"
        if dl_path.is_file() and not dl_path.is_symlink():
            dl_txt = _spi_read_text(root, dl_path, viewer=viewer)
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
                        if not did or did in seen or _is_locally_acked(local_acks, "decisions", did):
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
                                "_brief_meta": {
                                    "summary": str(rec.get("summary") or rec.get("description") or "").strip(),
                                    "options": rec.get("options") if isinstance(rec.get("options"), list) else [],
                                    "recommendation": str(rec.get("recommendation") or "").strip(),
                                    "owns_paths": rec.get("owns_paths") if isinstance(rec.get("owns_paths"), list) else [],
                                },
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
                if not fid or fid in seen or _is_locally_acked(local_acks, "decisions", fid):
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
                        "_brief_meta": {
                            "summary": str(frow.get("summary") or "").strip(),
                            "options": frow.get("options") if isinstance(frow.get("options"), list) else [],
                            "recommendation": str(frow.get("recommendation") or "").strip(),
                            "owns_paths": frow.get("owns_paths") if isinstance(frow.get("owns_paths"), list) else [],
                            "source_session": str(frow.get("source_session") or "").strip(),
                        },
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
        if not aid or _is_locally_acked(local_acks, "action_approvals", aid):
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
                "_brief_meta": {
                    "action": str(row.get("action") or "").strip(),
                    "effect_class": str(row.get("effect_class") or "").strip(),
                    "reason": str(row.get("reason") or "").strip(),
                    "summary": str(row.get("summary") or "").strip(),
                    "target": str(row.get("target") or "").strip(),
                    "paths": row.get("paths") if isinstance(row.get("paths"), list) else [],
                },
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
            md_txt = _spi_read_text(root, md, viewer=viewer)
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
            if key in seen or _is_locally_acked(local_acks, "awaiting_owner", cid, key):
                continue
            seen.add(key)
            raw_owns = fm.get("owns_paths")
            owns_list = list(raw_owns) if isinstance(raw_owns, list) else ([str(raw_owns)] if raw_owns else [])
            out.append(
                {
                    "id": cid,
                    "category": "awaiting_owner",
                    "epic": eid,
                    "card": cid,
                    "scope_id": card_scope,
                    "kind": "wait_human",
                    "status": st or "awaiting_owner",
                    "title": str(fm.get("title") or cid).strip()[:200],
                    "author": str(fm.get("agent") or fm.get("owner") or "").strip() or None,
                    "created_at": str(fm.get("updated") or fm.get("created") or "").strip() or None,
                    "nav_target": f"kanban:waiting::{cid}",
                    "_brief_meta": {
                        "owns_paths": owns_list,
                        "scope": str(fm.get("scope") or "").strip(),
                        "source_session": str(fm.get("session_id") or "").strip(),
                        "scope_id": card_scope,
                    },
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
    pub_only_excl = bool(exclude_private) or (
        viewer is not None
        and (
            bool(getattr(viewer, "is_static_export", False))
            or set(getattr(viewer, "visible", ()) or ()).issubset({"public"})
        )
    )
    epics = _iter_repo_epic_dirs(root, include_private=not pub_only_excl, epic_mod=epic_mod)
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
            exclude_private=pub_only_excl,
            epic_mod=epic_mod,
        ),
        "direct_mentions": _collect_direct_mentions(
            root,
            local_acks,
            viewer=viewer,
            exclude_private=pub_only_excl,
            terminal_epic_ids=terminal_epic_ids,
        ),
        "decisions": _collect_open_decisions(
            root,
            epics,
            local_acks,
            viewer=viewer,
            exclude_private=pub_only_excl,
            terminal_epic_ids=terminal_epic_ids,
        ),
        "action_approvals": _collect_action_approvals(root, local_acks, viewer=viewer, exclude_private=eff_excl),
        "awaiting_owner": _collect_awaiting_owner_cards(
            root,
            epics,
            local_acks,
            viewer=viewer,
            exclude_private=pub_only_excl,
        ),
    }
    # Enrich every attention item across all 5 categories with a deterministic Anti-YOLO brief,
    # then drop transient private collector metadata before returning.
    for cat in ATTENTION_CATEGORIES:
        for entry in cats[cat]:
            entry["brief"] = build_anti_yolo_brief(entry, repo_root=root)
            entry.pop("_brief_meta", None)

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
    pub_only_excl = bool(exclude_private) or (
        viewer is not None
        and (
            bool(getattr(viewer, "is_static_export", False))
            or set(getattr(viewer, "visible", ()) or ()).issubset({"public"})
        )
    )
    cat = str(category or "").strip().lower()
    snap = collect_owner_attention(root, viewer=viewer, exclude_private=pub_only_excl, epic_mod=epic_mod)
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
    # P1 #4: Require a visible matching item across ALL 5 categories before mutating or acking.
    if hit is None:
        return {"ok": False, "error": "item_not_found", "item_id": clean_id, "category": cat}

    act_l = str(action or "ack").strip().lower()
    clean_note = str(note or "").strip()
    if act_l == "custom" and not clean_note:
        return {
            "ok": False,
            "error": "empty_custom_note",
            "item_id": clean_id,
            "category": cat,
            "message": "A non-empty note is required for custom reply actions.",
        }

    # P0 #1 (Anti-YOLO option inversion): hold/defer MUST NOT close or ack non-FO items.
    if act_l in ("defer", "deferred", "hold"):
        if cat == "decisions" and clean_id.upper().startswith("FO-"):
            try:
                import cns_followon as _cns_fo  # noqa: PLC0415

                fo_res_txt = clean_note or "Deferred via Owner Attention Hub"
                _cns_fo.resolve_followon(
                    root,
                    clean_id,
                    action="defer",
                    resolution=fo_res_txt,
                    actor=actor or "owner",
                    via="dashboard",
                    post_to_board=False,
                    viewer=viewer,
                )
                return {
                    "ok": True,
                    "item_id": clean_id,
                    "category": cat,
                    "action": "defer",
                    "source": "followon_ledger",
                }
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "error": "followon_defer_failed",
                    "item_id": clean_id,
                    "category": cat,
                    "message": str(exc),
                }
        non_close_label = "deferred" if act_l in ("defer", "deferred") else "held"
        out_hold: dict[str, Any] = {
            "ok": True,
            "item_id": clean_id,
            "category": cat,
            "action": non_close_label,
            "source": "non_closing",
        }
        if clean_note:
            out_hold["note"] = clean_note
        if cat == "action_approvals":
            out_hold["approval_executed"] = False
        return out_hold

    is_custom = act_l == "custom"
    reply_action_label = "custom_reply" if is_custom else "answered"

    if cat == "direct_mentions":
        if act_l in _CUSTOM_REPLY_ACTIONS and clean_note:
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
            _save_local_ack(root, clean_id, category=cat, actor=actor, note=clean_note)
            out_dm: dict[str, Any] = {
                "ok": True,
                "item_id": clean_id,
                "category": cat,
                "action": reply_action_label,
                "source": "board_reply",
            }
            if is_custom:
                out_dm["note"] = clean_note
            return out_dm
        try:
            _load_board().ack_human_attention(root, actor or "owner", up_to_id=clean_id)
            try:
                _load_board().ack_messages(root, actor or "owner", up_to_id=clean_id)
            except Exception:  # noqa: BLE001
                pass
            return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked", "source": "board"}
        except Exception as exc:  # noqa: BLE001
            _save_local_ack(root, clean_id, category=cat, actor=actor, note=note or str(exc))
            return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "warning": str(exc)}

    if cat == "owner_inbox":
        em = _load_epic_mod(epic_mod)
        if em is not None and callable(getattr(em, "ack_owner_inbox", None)):
            for _, ep_dir, _ in _iter_repo_epic_dirs(root, include_private=not eff_excl, epic_mod=em):
                try:
                    ep_obj = em.load_epic(ep_dir)
                    entries = em.load_owner_inbox(ep_obj) or []
                    if any(str(e.get("id") or "").strip() == clean_id for e in entries):
                        em.ack_owner_inbox(ep_obj, clean_id, note=clean_note or "Acknowledged via Owner Attention Hub", by=actor)
                        if act_l in _CUSTOM_REPLY_ACTIONS and clean_note:
                            _save_local_ack(root, clean_id, category=cat, actor=actor, note=clean_note)
                            return {
                                "ok": True,
                                "item_id": clean_id,
                                "category": cat,
                                "action": reply_action_label,
                                "source": "owner_inbox",
                                "note": clean_note,
                            }
                        return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked", "source": "owner_inbox"}
                except Exception:  # noqa: BLE001
                    continue
        _save_local_ack(root, clean_id, category=cat, actor=actor, note=clean_note or note)
        if act_l in _CUSTOM_REPLY_ACTIONS and clean_note:
            return {
                "ok": True,
                "item_id": clean_id,
                "category": cat,
                "action": reply_action_label,
                "source": "local_ack",
                "note": clean_note,
            }
        return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "source": "local_ack"}

    if cat == "action_approvals":
        ap = _load_action_policy()
        if ap is not None and act_l == "approve" and callable(getattr(ap, "approve_action", None)):
            try:
                res = ap.approve_action(root, clean_id, approver=actor, note=clean_note)
                return {"ok": True, "item_id": clean_id, "category": cat, "action": "approve", "result": res}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": "approval_resolve_failed", "item_id": clean_id, "message": str(exc)}
        if ap is not None and act_l == "deny" and callable(getattr(ap, "deny_action", None)):
            try:
                res = ap.deny_action(root, clean_id, actor=actor, reason=clean_note)
                return {"ok": True, "item_id": clean_id, "category": cat, "action": "deny", "result": res}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": "approval_resolve_failed", "item_id": clean_id, "message": str(exc)}
        if act_l in ("approve", "deny"):
            return {"ok": False, "error": "approval_policy_unavailable", "item_id": clean_id}
        if act_l in _CUSTOM_REPLY_ACTIONS and clean_note:
            # Anti-YOLO safeguard: a custom reply never silently executes an action approval.
            _save_local_ack(root, clean_id, category=cat, actor=actor, note=clean_note)
            return {
                "ok": True,
                "item_id": clean_id,
                "category": cat,
                "action": reply_action_label,
                "source": "local_ack",
                "note": clean_note,
                "approval_executed": False,
            }
        _save_local_ack(root, clean_id, category=cat, actor=actor, note=clean_note or f"attention:{action}")
        return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "source": "local_ack"}

    # decisions / awaiting_owner: resolve real FO-* follow-ons in the ledger + record non-destructive local ack
    if cat == "decisions" and clean_id.upper().startswith("FO-"):
        try:
            import cns_followon as _cns_fo  # noqa: PLC0415

            if act_l in ("drop", "dropped", "dismiss"):
                fo_act = "drop"
            elif act_l in ("defer", "deferred", "hold"):
                fo_act = "defer"
            elif act_l in (*_CUSTOM_REPLY_ACTIONS, "resolve") and clean_note:
                fo_act = "answer"
            else:
                fo_act = "done"
            fo_res_txt = clean_note or (
                "Dismissed via Owner Attention Hub"
                if fo_act == "drop"
                else ("Deferred via Owner Attention Hub" if fo_act == "defer" else "Acknowledged via Owner Attention Hub")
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
            if fo_act != "defer":
                _save_local_ack(root, clean_id, category=cat, actor=actor, note=fo_res_txt)
            out_fo: dict[str, Any] = {
                "ok": True,
                "item_id": clean_id,
                "category": cat,
                "action": "custom_reply" if is_custom else fo_act,
                "source": "followon_ledger",
            }
            if is_custom:
                out_fo["note"] = clean_note
            return out_fo
        except Exception as exc:  # noqa: BLE001
            _save_local_ack(root, clean_id, category=cat, actor=actor, note=clean_note or f"attention:{action}:{exc}")
            return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "source": "local_ack"}

    if cat == "decisions":
        if act_l in _CUSTOM_REPLY_ACTIONS and clean_note:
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
            _save_local_ack(root, clean_id, category=cat, actor=actor, note=clean_note)
            out_dec: dict[str, Any] = {
                "ok": True,
                "item_id": clean_id,
                "category": cat,
                "action": reply_action_label,
                "source": "board_and_local_ack",
            }
            if is_custom:
                out_dec["note"] = clean_note
            return out_dec

    if cat == "awaiting_owner" and act_l in _CUSTOM_REPLY_ACTIONS and clean_note:
        reply_epic = str((hit or {}).get("epic") or "").strip() or None
        reply_scope = str((hit or {}).get("scope_id") or "").strip().lower() or None
        try:
            _load_board().post_message(
                root,
                from_agent=actor or "owner",
                to="@all",
                kind="answer",
                epic=reply_epic,
                card=clean_id,
                scope_id=reply_scope,
                message=f"[Owner Direction {clean_id}] {clean_note}",
                sender_type="human_owner",
                tool="dashboard",
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "board_reply_failed", "item_id": clean_id, "category": cat, "message": str(exc)}
        _save_local_ack(root, clean_id, category=cat, actor=actor, note=clean_note)
        return {
            "ok": True,
            "item_id": clean_id,
            "category": cat,
            "action": reply_action_label,
            "source": "board_and_local_ack",
            "note": clean_note,
        }

    _save_local_ack(root, clean_id, category=cat, actor=actor, note=clean_note or f"attention:{action}")
    return {"ok": True, "item_id": clean_id, "category": cat, "action": "acked_local", "source": "local_ack"}


_FO_EPIC_ID_RE = re.compile(r"\b(EPIC_\d{3}_[A-Z0-9]{2,8})\b")
_FO_SEMVER_RE = re.compile(r"\bv(\d+)\.(\d+)\.(\d+)\b")
_FO_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_FO_URL_RE = re.compile(r"\b(?:https?|file|mailto|ssh|git)://\S+", re.IGNORECASE)
_FO_PATH_CAND_RE = re.compile(r"(?<![A-Za-z0-9_:/.-])((?:\./)?[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+|[A-Za-z0-9_.-]+\.(?:py|js|mjs|cjs|ts|tsx|jsx|toml|yaml|yml|sql|sh|rs|go|lean|tla))(?![A-Za-z0-9_.-])")
_FO_GENERIC_ROOTS = frozenset({"specs", "docs", "tests", "scripts", "framework", "plugins", "modules", "examples", "instructions", "src", "lib", "app"})
_FO_GENERIC_FILES = frozenset({
    "readme.md",
    "skill.md",
    "epic.md",
    "state.md",
    "decisions.md",
    "plan.md",
    "changelog.md",
    "agents.md",
    "claude.md",
    "gemini.md",
    "quickstart.md",
    "package.json",
    "pyproject.toml",
})
_FO_DOMAIN_STOPWORDS = frozenset({
    "the", "and", "for", "with", "into", "from", "that", "this", "these", "those",
    "should", "whether", "decide", "decision", "decisions", "invest", "upgrade",
    "add", "fix", "update", "new", "use", "using", "via", "all", "any", "open",
    "done", "complete", "completed", "shipped", "ship", "release", "version",
    "epic", "card", "cards", "swarmcns", "cns", "eos", "owner", "pending", "awaiting",
    "doc", "docs", "test", "tests", "testing", "suite", "script", "scripts",
    "file", "files", "path", "paths", "repo", "repository", "code", "plugins",
    "plugin", "framework", "specs", "module", "modules", "integration", "support",
    "follow", "followon", "follow-on", "approve", "enable", "disable", "default",
    "option", "options", "status", "change", "changes", "create", "remove", "drop",
    "keep", "move", "merge", "commit", "push", "branch", "also", "more", "less",
    "only", "just", "will", "would", "could", "can", "may", "might", "not", "are",
    "was", "were", "been", "has", "have", "had", "but", "yet", "now", "next",
    "after", "before", "while", "when", "where", "what", "which", "who", "how",
    "why", "their", "there", "here", "our", "your", "its", "per", "over", "under",
    "between", "within", "without", "about", "across", "around", "against", "toward",
    "upon", "onto", "draft", "plan", "work", "task", "item", "items", "issue",
    "review", "check", "need", "needs", "make", "set", "run", "build", "offline",
    "full", "substantive", "apache", "listing", "submission", "redacted",
})


def _normalize_repo_path_token(raw: str) -> str:
    """Normalize a candidate repo-relative path without allowing absolute/URL traversal."""
    s = str(raw or "").strip().strip("`'\"()[]{}<>,;:")
    if not s or "://" in s or s.startswith("/") or s.startswith("~"):
        return ""
    s = s.replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    s = s.rstrip("/")
    if not s or ".." in s.split("/") or s.startswith(".") and "/" not in s and not s.startswith(".env"):
        return ""
    low = s.lower()
    if low in _FO_GENERIC_ROOTS or low in _FO_GENERIC_FILES:
        return ""
    if "/" not in low and "." not in low:
        return ""
    return low


def _extract_candidate_repo_paths(text: str) -> list[str]:
    """Extract concrete repo-relative path/artifact references from freeform text.

    Preserves markdown link labels like ``[plugins/herdr-swarmcns](file://...)`` while
    stripping the URL target itself so ``file://`` / ``https://`` URLs never masquerade
    as repo-relative paths.
    """
    raw = str(text or "")
    if not raw:
        return []
    # Unwrap markdown links to keep their visible label text, then strip bare URLs.
    cleaned = _FO_MD_LINK_RE.sub(lambda m: f" {m.group(1)} ", raw)
    cleaned = _FO_URL_RE.sub(" ", cleaned)
    seen: set[str] = set()
    out: list[str] = []
    for m in _FO_PATH_CAND_RE.finditer(cleaned):
        cand = _normalize_repo_path_token(m.group(1))
        if not cand or cand in seen:
            continue
        # Reject single-segment generic directories and bare version-like strings (e.g. 2.19.1.py doesn't occur).
        if "/" in cand:
            segs = [seg for seg in cand.split("/") if seg]
            if len(segs) < 2 or all(seg in _FO_GENERIC_ROOTS for seg in segs):
                continue
        seen.add(cand)
        out.append(cand)
    return out


def _extract_domain_tokens(text: str) -> set[str]:
    """Extract normalized non-stopword domain tokens (``len >= 3``) for artifact matching."""
    cleaned = _FO_MD_LINK_RE.sub(lambda m: f" {m.group(1)} ", str(text or ""))
    cleaned = _FO_URL_RE.sub(" ", cleaned).lower()
    raw_tokens = re.findall(r"[a-z0-9]{3,}", cleaned)
    return {t for t in raw_tokens if t not in _FO_DOMAIN_STOPWORDS and not t.isdigit()}


def _parse_iso_date_str(raw: Any) -> str:
    """Extract a ``YYYY-MM-DD`` calendar date string when parseable, else empty string."""
    s = str(raw or "").strip()
    if not s:
        return ""
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else ""


_CONCRETE_CODE_CONFIG_EXTS = frozenset({
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".toml", ".yaml", ".yml",
    ".sql", ".sh", ".rs", ".go", ".lean", ".tla", ".json", ".md", ".html", ".css",
})


def _is_concrete_repo_artifact(root: Path, cand: str) -> bool:
    """Return True iff ``cand`` exists under ``root`` or carries a concrete code/config extension."""
    if not cand:
        return False
    if _resolve_contained_non_symlink_path(root, cand) is not None:
        return True
    return Path(cand).suffix.lower() in _CONCRETE_CODE_CONFIG_EXTS


def _build_completed_epic_profiles(
    root: Path,
    epics: list[tuple[str, Path, dict[str, Any]]],
    done_ids: set[str],
) -> list[dict[str, Any]]:
    """Build concrete path/artifact + domain-token profiles for completed epics."""
    profiles: list[dict[str, Any]] = []
    for eid, ep_dir, meta in epics:
        is_term = _is_epic_terminal(root, ep_dir, meta)
        if not (is_term or eid.upper() in done_ids or ep_dir.name.upper() in done_ids):
            continue
        meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
        title = str(meta.get("title") or "")
        scope = str(meta.get("scope") or "")
        updated_candidates = [_parse_iso_date_str(meta.get("updated")), _parse_iso_date_str(meta.get("completed")), _parse_iso_date_str(meta.get("created"))]
        artifact_paths: set[str] = set()
        # Require EPIC.md-extracted candidate paths to exist under root OR have a concrete code/config extension
        # (prevents prose tokens like "cli/mcp" from becoming false artifact matches).
        for p in _extract_candidate_repo_paths(f"{title} {scope}"):
            if _is_concrete_repo_artifact(root, p):
                artifact_paths.add(p)

        text_blobs: list[str] = [title, scope]
        work_dir = meta_dir / "work"
        if work_dir.is_dir() and not work_dir.is_symlink():
            for md in sorted(work_dir.glob("*.md")):
                if md.is_symlink():
                    continue
                md_txt = _spi_read_text(root, md)
                if not md_txt:
                    continue
                fm = _split_frontmatter(md_txt)
                if not fm:
                    continue
                st = str(fm.get("status") or "").strip().lower()
                if st not in ("done", "complete", "completed", "shipped"):
                    continue
                updated_candidates.append(_parse_iso_date_str(fm.get("updated")))
                raw_owns = fm.get("owns_paths")
                if isinstance(raw_owns, str):
                    owns_iter = [raw_owns]
                elif isinstance(raw_owns, list):
                    owns_iter = [str(x or "") for x in raw_owns]
                else:
                    owns_iter = []
                for op in owns_iter:
                    norm_op = _normalize_repo_path_token(op)
                    if norm_op:
                        artifact_paths.add(norm_op)
                c_title = str(fm.get("title") or "")
                if c_title:
                    text_blobs.append(c_title)
                    for p in _extract_candidate_repo_paths(c_title):
                        artifact_paths.add(p)

        if not artifact_paths:
            continue
        latest_updated = max((d for d in updated_candidates if d), default="")
        status_l = str(meta.get("status") or "").strip().lower()
        is_complete_status = status_l in _TERMINAL_EPIC_STATUSES or is_term
        profiles.append(
            {
                "epic_id": eid,
                "dir_name": ep_dir.name,
                "artifact_paths": artifact_paths,
                "domain_tokens": _extract_domain_tokens(" ".join(text_blobs)),
                "updated_date": latest_updated,
                "is_complete_status": is_complete_status,
            }
        )
    return profiles


def _match_completed_epic_by_artifact(
    row: dict[str, Any],
    profiles: list[dict[str, Any]],
) -> tuple[str, str, list[str]] | None:
    """Match an unlinked open ``FO-*`` decision to a completed epic's delivered artifacts.

    Safeguards (all 3 required):
      1. Concrete repo-relative path/artifact match (exact or parent/child prefix) against
         the completed epic's ``EPIC.md`` title/scope or done cards' ``owns_paths``.
      2. Strong domain token overlap (``>= 2`` non-stopword domain tokens).
      3. Epic already has terminal ``status: complete`` OR ``completed_epic_updated >= fo_created``.
    """
    if not profiles:
        return None
    raw_owns = row.get("owns_paths")
    owns_blob = " ".join(str(x or "") for x in raw_owns) if isinstance(raw_owns, list) else str(raw_owns or "")
    text_blob = f"{row.get('title') or ''} {row.get('summary') or ''} {owns_blob}"
    cand_paths = _extract_candidate_repo_paths(text_blob)
    if isinstance(raw_owns, list):
        for op in raw_owns:
            norm = _normalize_repo_path_token(str(op or ""))
            if norm and norm not in cand_paths:
                cand_paths.append(norm)
    if not cand_paths:
        return None

    fo_tokens = _extract_domain_tokens(text_blob)
    if len(fo_tokens) < 2:
        return None
    fo_date = _parse_iso_date_str(row.get("created_at") or row.get("updated_at"))

    best: tuple[tuple[int, int, str], str, str, list[str]] | None = None
    for prof in profiles:
        # Unconditionally enforce updated_date >= fo_date across ALL completed epics
        # so newer post-ship decisions are never falsely flushed by an older completed epic.
        if fo_date and (not prof["updated_date"] or prof["updated_date"] < fo_date):
            continue
        matched_path = ""
        for cp in cand_paths:
            for ap in prof["artifact_paths"]:
                if cp == ap or ap.startswith(cp + "/") or cp.startswith(ap + "/"):
                    if len(cp) > len(matched_path):
                        matched_path = cp
                    break
        if not matched_path:
            continue
        overlap = sorted(fo_tokens & prof["domain_tokens"])
        if len(overlap) < 2:
            continue
        rank = (len(overlap), len(matched_path), prof["epic_id"])
        if best is None or rank > best[0]:
            best = (rank, prof["epic_id"], matched_path, overlap)

    if best is None:
        return None
    return best[1], best[2], best[3]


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
    """Auto-flush open ``FO-*`` decisions whose referenced epic, artifact, or release version has shipped."""
    root = _load_board().resolve_primary_repo_root(repo_root)
    epics = _iter_repo_epic_dirs(root, include_private=include_private, epic_mod=epic_mod)
    done_ids = {str(x).strip().upper() for x in (completed_epic_ids or set()) if str(x).strip()}
    if not done_ids:
        for eid, ep_dir, meta in epics:
            if _is_epic_terminal(root, ep_dir, meta):
                done_ids.add(eid.upper())
                done_ids.add(ep_dir.name.upper())
    completed_profiles = _build_completed_epic_profiles(root, epics, done_ids)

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
            semver_hits = [
                (int(vm.group(1)), int(vm.group(2)), int(vm.group(3)))
                for vm in _FO_SEMVER_RE.finditer(text)
            ]
            # Do NOT semver-flush when any referenced version in the text is still in the future (> current).
            if semver_hits and all(vt <= cur_ver_tuple for vt in semver_hits):
                v_tup = semver_hits[0]
                reason = f"referenced release v{v_tup[0]}.{v_tup[1]}.{v_tup[2]} already shipped (current v{cur_ver_str})"
        # Unlinked decision matching concrete delivered paths/artifacts of a completed epic
        # (checked before generic 48h TTL so the recorded reason accurately cites the shipped epic).
        if not reason and not src_ep:
            art_hit = _match_completed_epic_by_artifact(row, completed_profiles)
            if art_hit is not None:
                matched_eid, matched_path, overlap_tokens = art_hit
                reason = (
                    f"referenced artifact '{matched_path}' delivered by completed epic {matched_eid} "
                    f"(matched tokens: {', '.join(overlap_tokens[:4])})"
                )
        if not reason and _is_expired_unlinked_chat_followon(row):
            reason = "unlinked chat-harvested decision expired (>48h without card/epic link)"
        if not reason:
            kept += 1
            continue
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
                kept += 1
                continue
        flushed.append(
            {
                "id": fid,
                "reason": reason,
                "action": "would_resolve_done" if dry_run else "resolved_done",
            }
        )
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


def _format_risk_badge(brief: dict[str, Any]) -> str:
    """Render a compact blast-radius badge such as `` [CRITICAL: secrets, prod_deploy]``."""
    risk = str(brief.get("risk_level") or "low").strip().upper()
    flags = brief.get("blast_radius_flags") or []
    flag_ids = [str(f.get("id") or "") for f in flags if isinstance(f, dict) and f.get("id")]
    if flag_ids:
        shown = ", ".join(flag_ids[:3])
        if len(flag_ids) > 3:
            shown += f", +{len(flag_ids) - 3}"
        return f" [{risk}: {shown}]"
    return f" [{risk}]" if risk != "LOW" else ""


def format_pre_invocation_attention_lines(
    repo_root: Path | str,
    *,
    max_lines: int = 6,
    exclude_private: bool = False,
) -> list[str]:
    """Return compact chat-first PreInvocation lines with Anti-YOLO briefs (empty list when 0)."""
    snap = collect_owner_attention(repo_root, exclude_private=exclude_private)
    total = int(snap.get("total_count") or 0)
    if total <= 0:
        return []
    counts = snap.get("counts") or {}
    parts = [f"{k}={v}" for k, v in counts.items() if v]
    lines = [f"[SwarmCNS Attention] {total} pending item(s): {', '.join(parts)}"]
    budget = max(1, min(int(max_lines), 12)) - 2  # Reserve header + CLI hint footer.
    used = 0
    for item in snap.get("items") or []:
        if used >= budget:
            break
        brief = item.get("brief") if isinstance(item.get("brief"), dict) else build_anti_yolo_brief(item)
        ep = f" ({item['epic']})" if item.get("epic") else ""
        badge = _format_risk_badge(brief)
        safe_title = _sanitize_brief_text(item.get("title") or item.get("id") or "", max_len=90)
        lines.append(f"  - [{item['category']}] {item['id']}{ep}{badge}: {safe_title}")
        used += 1
        if used < budget:
            ctx = (brief.get("context_lines") or [""])[0]
            rec = str(brief.get("recommendation") or "").strip()
            detail_parts: list[str] = []
            if ctx:
                detail_parts.append(ctx[:90])
            if rec:
                detail_parts.append(f"Rec: {rec[:90]}")
            if detail_parts:
                lines.append("    " + " | ".join(detail_parts))
                used += 1
    lines.append(
        '  Run `cns attention --resolve <id> --action custom --note "..."` (or `--ack <id>`) to respond from chat.'
    )
    return lines[: max(1, int(max_lines))]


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
        brief = item.get("brief") if isinstance(item.get("brief"), dict) else build_anti_yolo_brief(item)
        ep = f" [{item['epic']}]" if item.get("epic") else ""
        badge = _format_risk_badge(brief)
        safe_title = _sanitize_brief_text(item.get("title") or item.get("id") or "", max_len=200)
        lines.append(f"  [{item['category']}] {item['id']}{ep}{badge}: {safe_title}")
        for ctx_line in (brief.get("context_lines") or [])[:2]:
            lines.append(f"    {ctx_line}")
        rec = str(brief.get("recommendation") or "").strip()
        if rec:
            lines.append(f"    Rec: {rec}")
        lines.append(
            f'    Custom reply: cns attention --resolve {item["id"]} --action custom --note "<your instruction>"'
        )
    return "\n".join(lines)


def register_attention_subparser(subparsers: Any) -> Any:
    p = subparsers.add_parser(
        "attention",
        help="show or acknowledge unified 5-category Owner Attention items",
    )
    p.add_argument("--repo", type=Path, default=None, help="repository root (defaults to owning repo or cwd)")
    p.add_argument("--ack", dest="ack_id", default=None, help="acknowledge an attention item ID")
    p.add_argument("--resolve", dest="resolve_id", default=None, help="resolve an attention item ID")
    p.add_argument(
        "--action",
        default=None,
        choices=("ack", "resolve", "answer", "reply", "custom", "approve", "deny", "drop", "defer", "hold"),
        help="explicit resolution action (use 'custom' with --note for a 3rd-option reply)",
    )
    p.add_argument("--category", default=None, choices=ATTENTION_CATEGORIES, help="optional category hint for --ack/--resolve")
    p.add_argument("--note", default="", help="optional acknowledgment/resolution/custom reply note")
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
        explicit_action = getattr(args, "action", None)
        eff_action = (
            str(explicit_action).strip().lower()
            if explicit_action
            else ("resolve" if getattr(args, "resolve_id", None) else "ack")
        )
        res = resolve_owner_attention_item(
            repo_root,
            str(target_id),
            category=getattr(args, "category", None),
            action=eff_action,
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
    "BLAST_RADIUS_FLAGS",
    "build_anti_yolo_brief",
    "classify_blast_radius",
    "cmd_attention",
    "collect_owner_attention",
    "flush_completed_owner_inbox",
    "flush_shipped_followon_decisions",
    "format_attention_text",
    "format_pre_invocation_attention_lines",
    "register_attention_subparser",
    "resolve_owner_attention_item",
]
