"""PRIV-06-safe self-contained Cloud Agent task brief builder for SwarmCNS (v2.7.0).

Pure Python 3.9+ standard library + sibling SwarmCNS modules.
All file reads/writes go strictly through ``cns_storage.StoreRegistry.for_repo()``
(zero raw ``open()``, ``Path.read_text``/``write_text``, ``os.open``, ``shutil.*``,
or direct ``atomic_write_*`` calls).

Security guarantees (059_001_CLD §2.3, D-20261220-01, D-20261220-06):
  - Hard-refuses ``local_private``, locked/redacted, ``_SCOPE_CONFLICT``, quarantined
    ``INB-*``, and ``hold: true`` cards (never emits partially redacted prompts for
    private cards).
  - Omits ``OWNER_INBOX``, sibling repos, user-home skills, local rewind notes, and
    Hebbian writes; scrubs host absolute paths.
  - Runs ``cns_privacy.check_priv06_references(..., redact_findings=True)`` and
    ``cns_secret_patterns.scan_secrets()`` on the final rendered packet and fails
    closed on any finding.
  - Read-only by default (``acquire_lease=False``); remote CAS lease is acquired
    only when ``acquire_lease=True``.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - optional PyYAML fallback
    try:
        import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    except ImportError:
        try:
            from . import cns_yaml_fallback as yaml  # type: ignore[no-redef]
        except ImportError:
            yaml = None  # type: ignore[assignment]
    if yaml is not None:
        sys.modules.setdefault("yaml", yaml)

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]

try:
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_privacy  # type: ignore[no-redef]

try:
    import cns_secret_patterns
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_secret_patterns  # type: ignore[no-redef]

try:
    import cns_storage
    import cns_storage_git  # noqa: F401 - register default git_plain factory
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_storage  # type: ignore[no-redef]
    from . import cns_storage_git  # type: ignore[no-redef,F401]


class CloudBriefError(RuntimeError):
    """Base error for cloud agent brief generation or policy gating."""


class CloudBriefPrivacyError(CloudBriefError, cns_privacy.PrivacyPolicyError):
    """Raised when a card cannot safely be exported to a cloud agent brief."""


CLOUD_DISPATCH_GATE_DECISIONS: tuple[str, ...] = getattr(
    cns_config,
    "CLOUD_DISPATCH_GATE_DECISIONS",
    (
        "deny_cloud_runner_not_opted_in",
        "deny_kill_switch_or_paused",
        "deny_local_private_card",
        "deny_scope_disallowed_by_posture",
        "deny_priv06_or_secret_leak",
        "deny_quarantined_held_or_unapproved",
        "deny_budget_or_lease_blocked",
        "allow_cloud_dispatch",
    ),
)

DEFAULT_CLOUD_LEASE_TTL_SECONDS = 14400
MIN_CLOUD_LEASE_TTL_SECONDS = 60
MAX_CLOUD_LEASE_TTL_SECONDS = 86400

_PRIVATE_PATH_MARKERS: tuple[str, ...] = (
    ".cns-local/",
    ".eos-local/",
    "internal/private/",
    "internal/founder-private/",
)
_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n(.*))?\Z", re.DOTALL)
_WIN_ABS_PATH_RE = re.compile(r"\b[A-Za-z]:\\[^\s\"'`<>|]+")
_UNIX_PRIVATE_PREFIX_RE = re.compile(r"(?:/private/var/|/var/folders/|/Volumes/[^\s/]+/)[^\s\"'`<>|]*")
_OMITTED_SECTION_RE = re.compile(
    r"(?im)^##\s+(?:local\s+rewind|rewind\s+notes?|owner[_\s]+inbox|hebbian|user[-_\s]+home\s+skills?|sibling\s+repos?)\b.*?(?=^##\s+|\Z)",
    re.DOTALL,
)
_SAFE_CARD_TOKEN_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ALLOWED_PROVIDERS: frozenset[str] = frozenset(
    {
        "generic",
        "antigravity",
        "antigravity-remote",
        "claude",
        "claude-cloud",
        "codex",
        "codex-cloud",
        "cursor",
        "cursor-cloud",
        "copilot",
        "devin",
        "openhands",
    }
)


def _fallback_evaluate_cloud_dispatch_gate(
    cloud_runner_opted_in: bool,
    kill_or_pause_active: bool,
    card_is_local_private: bool,
    scope_allowed_for_posture: bool,
    priv06_and_secrets_clean: bool,
    quarantine_and_approval_clear: bool,
    budget_and_lease_ok: bool,
) -> str:
    """Pure 7-bool 128-state precedence gate matching 059_001_CLD §2.1 #6."""
    if not cloud_runner_opted_in:
        return "deny_cloud_runner_not_opted_in"
    if kill_or_pause_active:
        return "deny_kill_switch_or_paused"
    if card_is_local_private:
        return "deny_local_private_card"
    if not scope_allowed_for_posture:
        return "deny_scope_disallowed_by_posture"
    if not priv06_and_secrets_clean:
        return "deny_priv06_or_secret_leak"
    if not quarantine_and_approval_clear:
        return "deny_quarantined_held_or_unapproved"
    if not budget_and_lease_ok:
        return "deny_budget_or_lease_blocked"
    return "allow_cloud_dispatch"


def evaluate_cloud_dispatch_gate(
    cloud_runner_opted_in: bool,
    kill_or_pause_active: bool,
    card_is_local_private: bool,
    scope_allowed_for_posture: bool,
    priv06_and_secrets_clean: bool,
    quarantine_and_approval_clear: bool,
    budget_and_lease_ok: bool,
) -> str:
    """Evaluate the 7-bool 128-state cloud dispatch gate (delegating to ``cns_config`` if present)."""
    cfg_fn = getattr(cns_config, "evaluate_cloud_dispatch_gate", None)
    if callable(cfg_fn):
        return str(
            cfg_fn(
                cloud_runner_opted_in=bool(cloud_runner_opted_in),
                kill_or_pause_active=bool(kill_or_pause_active),
                card_is_local_private=bool(card_is_local_private),
                scope_allowed_for_posture=bool(scope_allowed_for_posture),
                priv06_and_secrets_clean=bool(priv06_and_secrets_clean),
                quarantine_and_approval_clear=bool(quarantine_and_approval_clear),
                budget_and_lease_ok=bool(budget_and_lease_ok),
            )
        )
    return _fallback_evaluate_cloud_dispatch_gate(
        bool(cloud_runner_opted_in),
        bool(kill_or_pause_active),
        bool(card_is_local_private),
        bool(scope_allowed_for_posture),
        bool(priv06_and_secrets_clean),
        bool(quarantine_and_approval_clear),
        bool(budget_and_lease_ok),
    )


def _spi_read_text_optional(
    reg: Any,
    logical_key: str,
    *,
    viewer: Any,
) -> tuple[str | None, str]:
    """Read ``logical_key`` via ``StoreRegistry``; returns ``(text, state)``.

    ``state`` is one of ``"readable"``, ``"missing"``, ``"locked"``, ``"redacted"``.
    """
    clean_key = str(logical_key or "").replace("\\", "/").lstrip("/")
    if not clean_key:
        return None, "missing"
    ref = cns_storage.ObjRef(
        backend=reg.get_provider(cns_storage.DEFAULT_MOUNT).capabilities().backend_id,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=clean_key,
    )
    provider = reg.provider_for(ref)
    try:
        res = provider.read(ref, viewer=viewer)
    except cns_storage.ArtifactNotFoundError:
        return None, "missing"
    except cns_storage.ArtifactLockedError:
        return None, "locked"
    except cns_storage.ArtifactRedactedError:
        return None, "redacted"
    if isinstance(res, cns_storage.Locked):
        return None, "locked"
    if isinstance(res, cns_storage.Redacted):
        return None, "redacted"
    readable = cns_storage.unwrap_readable(res)
    return readable.as_text(), "readable"


def _spi_list_keys(reg: Any, prefix: str, *, viewer: Any) -> list[str]:
    """List logical keys under ``prefix`` strictly via ``StoreRegistry``."""
    clean_prefix = str(prefix or "").replace("\\", "/").strip("/")
    provider = reg.get_provider(cns_storage.DEFAULT_MOUNT)
    try:
        entries = provider.list_refs(clean_prefix, viewer=viewer, recursive=True)
    except (cns_storage.ArtifactNotFoundError, cns_storage.StorageError):
        return []
    keys: list[str] = []
    for entry in entries:
        lk = str(entry.ref.logical_key or "").replace("\\", "/").lstrip("/")
        if lk:
            keys.append(lk)
    return sorted(set(keys))


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER_RE.match(text or "")
    if not match:
        return {}, str(text or "")
    raw_yaml = match.group(1)
    body = match.group(2) or ""
    meta: dict[str, Any] = {}
    if yaml is not None:
        try:
            loaded = yaml.safe_load(raw_yaml)
            if isinstance(loaded, dict):
                meta = dict(loaded)
        except Exception:
            meta = {}
    if not meta:
        for line in raw_yaml.splitlines():
            if ":" not in line or line.lstrip().startswith("#"):
                continue
            k, v = line.split(":", 1)
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if key:
                if val.lower() == "true":
                    meta[key] = True
                elif val.lower() == "false":
                    meta[key] = False
                elif val.lower() in ("null", "none", "~"):
                    meta[key] = None
                else:
                    meta[key] = val
    return meta, body


def _extract_markdown_section(body: str, heading: str) -> str:
    pat = re.compile(
        rf"(?im)^##\s+{re.escape(heading)}\s*$\n(.*?)(?=^##\s+|\Z)",
        re.DOTALL,
    )
    match = pat.search(body or "")
    if not match:
        return ""
    return match.group(1).strip()


def _scrub_host_paths(text: str, repo_root: Path) -> str:
    if not text:
        return ""
    cleaned = str(text)
    root_strs = [str(repo_root), str(repo_root.expanduser().resolve())]
    for rs in sorted(set(root_strs), key=len, reverse=True):
        if rs and len(rs) > 1:
            cleaned = cleaned.replace(rs, "<repo>")
    cleaned = cns_secret_patterns.LOCAL_HOME_PATH_PATTERN.sub("<home>/", cleaned)
    cleaned = _UNIX_PRIVATE_PREFIX_RE.sub("<host-path>", cleaned)
    cleaned = _WIN_ABS_PATH_RE.sub("<win-path>", cleaned)
    return cleaned


def _strip_local_only_sections(body: str) -> str:
    if not body:
        return ""
    return _OMITTED_SECTION_RE.sub("", body).strip()


def _coerce_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in ("true", "yes", "1", "on")
    return bool(val)


def _is_private_path(rel_key: str) -> bool:
    low = str(rel_key or "").replace("\\", "/").lower()
    return any(marker in low for marker in _PRIVATE_PATH_MARKERS)


def _resolve_cloud_brief_viewer(
    viewer: cns_storage.ViewerContext | None = None,
) -> cns_storage.ViewerContext:
    """Clamp cloud-brief content reads strictly to static-export public scope.

    Cloud briefs are external dispatch packets and must never grant
    ``local_private``, ``repo_private``, or custom ``mount:``/``tenant:``/
    ``stream:`` clearance even when a caller passes a broader viewer.
    """
    if viewer is None:
        return cns_storage.ViewerContext.for_static_export(viewer_id="cloud_brief")
    return viewer.restrict(
        frozenset({cns_storage.SCOPE_PUBLIC}),
        is_static_export=True,
    )


def _internal_guard_viewer() -> cns_storage.ViewerContext:
    """Scoped guard viewer strictly for local quarantine/collision refusal checks."""
    return cns_storage.ViewerContext.create(
        viewer_id="cloud_brief_security_guard",
        visible=frozenset({cns_storage.SCOPE_LOCAL_PRIVATE}),
    )


def _load_quarantined_card_uids(reg: Any, *, viewer: Any = None) -> set[str]:
    del viewer  # Always inspect local quarantine ledger via guard viewer (never exported).
    guard_viewer = _internal_guard_viewer()
    quarantined: set[str] = set()
    for base in (".cns-local", ".eos-local"):
        raw_text, state = _spi_read_text_optional(
            reg, f"{base}/autopilot_quarantine.json", viewer=guard_viewer
        )
        if state != "readable" or not raw_text:
            continue
        try:
            doc = json.loads(raw_text)
        except json.JSONDecodeError:
            continue
        if not isinstance(doc, Mapping):
            continue
        entries = doc.get("entries") or doc.get("cards") or {}
        if isinstance(entries, Mapping):
            for uid, rec in entries.items():
                if isinstance(rec, Mapping):
                    st = str(rec.get("status") or "active").strip().lower()
                    if st in ("active", "quarantined", "held", "blocked"):
                        quarantined.add(str(uid).strip())
                elif rec:
                    quarantined.add(str(uid).strip())
    return quarantined


def _resolve_repo_config(reg: Any, *, viewer: Any) -> dict[str, Any]:
    for cand in (
        "cns/cns_repo_config.yaml",
        "eos/cns_repo_config.yaml",
        "eos/eos_repo_config.yaml",
        "framework/cns_repo_config.yaml",
    ):
        txt, state = _spi_read_text_optional(reg, cand, viewer=viewer)
        if state == "readable" and txt and yaml is not None:
            try:
                loaded = yaml.safe_load(txt)
                if isinstance(loaded, dict):
                    return dict(loaded)
            except Exception:
                continue
    return {}


def _resolve_verify_command(meta: Mapping[str, Any], repo_cfg: Mapping[str, Any], card_id: str) -> str:
    raw_cmd = meta.get("verify_cmd") or meta.get("verify_command")
    if isinstance(raw_cmd, str) and raw_cmd.strip():
        return raw_cmd.strip()
    if isinstance(raw_cmd, Sequence) and not isinstance(raw_cmd, (str, bytes)):
        joined = " ".join(str(x).strip() for x in raw_cmd if str(x).strip())
        if joined:
            return joined
    verify_cfg = repo_cfg.get("verify") if isinstance(repo_cfg.get("verify"), Mapping) else {}
    default_cmd = verify_cfg.get("command") or verify_cfg.get("default_command")
    if isinstance(default_cmd, str) and default_cmd.strip():
        return default_cmd.strip()
    return f"python3 cns/epic.py verify {card_id}"


def _locate_card_key(
    reg: Any,
    card_id: str,
    *,
    epic: str | None,
    viewer: Any,
) -> tuple[str, str, str]:
    """Return ``(epic_id, clean_card_id, logical_card_key)`` via ``StoreRegistry``."""
    raw_cid = str(card_id or "").strip()
    eff_epic = str(epic or "").strip()
    if "/" in raw_cid and not eff_epic:
        eff_epic, raw_cid = raw_cid.split("/", 1)
    clean_cid = raw_cid.strip()
    if not clean_cid:
        raise CloudBriefError("card_id must not be empty")
    if ".." in clean_cid or "/" in clean_cid or "\\" in clean_cid:
        raise CloudBriefPrivacyError(f"Unsafe card_id rejected: {clean_cid!r}")

    # Refuse private paths explicitly before searching tracked specs.
    if eff_epic and _is_private_path(eff_epic):
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for local_private epic path {eff_epic!r} (never exported to cloud)"
        )

    # Check private storage mirrors first so a private card can never masquerade or leak.
    guard_viewer = _internal_guard_viewer()
    for priv_root in (".cns-local/streams", ".cns-local/private", ".eos-local/streams", ".eos-local/private", "internal/private", "internal/founder-private"):
        priv_keys = _spi_list_keys(reg, priv_root, viewer=guard_viewer)
        for pk in priv_keys:
            if pk.endswith(f"/work/{clean_cid}.md"):
                if not eff_epic or f"/{eff_epic}/" in f"/{pk}":
                    raise CloudBriefPrivacyError(
                        f"Refusing cloud brief for local_private card {clean_cid!r} stored under private storage"
                    )

    if eff_epic:
        for state_dir in ("_cns", "_eos"):
            for prefix in (f"specs/{eff_epic}/{state_dir}/work/{clean_cid}.md", f"{eff_epic}/{state_dir}/work/{clean_cid}.md"):
                txt, state = _spi_read_text_optional(reg, prefix, viewer=viewer)
                if state in ("locked", "redacted"):
                    raise CloudBriefPrivacyError(
                        f"Refusing cloud brief for {state} card {eff_epic}/{clean_cid}"
                    )
                if state == "readable" and txt is not None:
                    return eff_epic, clean_cid, prefix

    spec_keys = _spi_list_keys(reg, "specs", viewer=viewer)
    matches: list[tuple[str, str]] = []
    for key in spec_keys:
        if key.endswith(f"/_cns/work/{clean_cid}.md") or key.endswith(f"/_eos/work/{clean_cid}.md"):
            parts = key.split("/")
            ep_name = parts[1] if len(parts) >= 5 and parts[0] == "specs" else parts[0]
            if eff_epic and ep_name != eff_epic:
                continue
            matches.append((ep_name, key))

    if not matches:
        raise CloudBriefError(f"Card {card_id!r} not found in readable tracked specs")
    if len(matches) > 1:
        ep_list = ", ".join(sorted({m[0] for m in matches}))
        raise CloudBriefError(
            f"Card {clean_cid!r} is ambiguous across epics ({ep_list}); pass epic= explicitly"
        )
    return matches[0][0], clean_cid, matches[0][1]


def _check_card_not_private_or_blocked(
    eff_root: Path,
    reg: Any,
    *,
    epic_id: str,
    card_id: str,
    card_key: str,
    card_meta: Mapping[str, Any],
    viewer: Any,
) -> None:
    """Hard-refuse private, conflicted, quarantined INB-*, or held cards."""
    if _is_private_path(card_key):
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for local_private card path {card_key!r}"
        )

    # Check raw scope / visibility conflicts and non-public labels.
    vis_raw = card_meta.get("visibility")
    if vis_raw is not None:
        vis_str = str(vis_raw).strip().lower()
        if vis_str in ("local_private", "repo_private", "_scope_conflict") or vis_str.startswith(
            ("mount:", "tenant:", "stream:")
        ):
            raise CloudBriefPrivacyError(
                f"Refusing cloud brief for {epic_id}/{card_id}: visibility={vis_raw!r} is forbidden in cloud briefs"
            )
        try:
            if cns_privacy.normalize_visibility(vis_raw) == "local_private":
                raise CloudBriefPrivacyError(
                    f"Refusing cloud brief for local_private card {epic_id}/{card_id}"
                )
        except ValueError as exc:
            raise CloudBriefPrivacyError(
                f"Refusing cloud brief for {epic_id}/{card_id}: unrecognized visibility {vis_raw!r} (fail-closed)"
            ) from exc

    scope_raw = str(card_meta.get("scope") or "").strip().lower()
    scope_id_raw = str(card_meta.get("scope_id") or "").strip().lower()
    if (
        scope_raw in ("local_private", "repo_private", "_scope_conflict")
        or scope_raw.startswith(("mount:", "tenant:", "stream:"))
        or scope_id_raw in ("local_private", "repo_private", "_scope_conflict")
        or scope_id_raw.startswith(("mount:", "tenant:", "stream:"))
        or _coerce_bool(card_meta.get("private"))
        or _coerce_bool(card_meta.get("local_private"))
    ):
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for private/conflicted card {epic_id}/{card_id}"
        )

    if str(card_meta.get("read_state") or "").strip().lower() in ("locked", "redacted"):
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for locked/redacted card {epic_id}/{card_id}"
        )

    if _coerce_bool(card_meta.get("hold")):
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for held card {epic_id}/{card_id} (hold: true)"
        )

    if card_id.upper().startswith("INB-"):
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for quarantined/triage inbox card {epic_id}/{card_id} (INB-*)"
        )

    if str(card_meta.get("quarantine_state") or "").strip().lower() in ("quarantined", "active", "held"):
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for quarantined card {epic_id}/{card_id}"
        )

    # Check epic metadata for private scope or _SCOPE_CONFLICT.
    epic_dir_prefix = card_key.split("/work/", 1)[0]
    epic_md_key = f"{epic_dir_prefix}/EPIC.md"
    ep_txt, ep_state = _spi_read_text_optional(reg, epic_md_key, viewer=viewer)
    if ep_state in ("locked", "redacted"):
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for card {epic_id}/{card_id}: owning epic is {ep_state}"
        )
    if ep_txt:
        ep_meta, _ = _parse_frontmatter(ep_txt)
        ep_vis = str(ep_meta.get("visibility") or "").strip().lower()
        ep_scope = str(ep_meta.get("scope") or "").strip().lower()
        ep_scope_id = str(ep_meta.get("scope_id") or "").strip().lower()
        if (
            ep_vis in ("local_private", "repo_private", "_scope_conflict")
            or ep_vis.startswith(("mount:", "tenant:", "stream:"))
            or ep_scope in ("local_private", "repo_private", "_scope_conflict")
            or ep_scope.startswith(("mount:", "tenant:", "stream:"))
            or ep_scope_id in ("local_private", "repo_private", "_scope_conflict")
            or ep_scope_id.startswith(("mount:", "tenant:", "stream:"))
            or _coerce_bool(ep_meta.get("private"))
            or _coerce_bool(ep_meta.get("local_private"))
        ):
            raise CloudBriefPrivacyError(
                f"Refusing cloud brief for card {epic_id}/{card_id}: owning epic {epic_id} is non-public or conflicted"
            )

    # Enforce repo privacy policy on stream/epic ID.
    try:
        policy = cns_privacy.load_privacy_policy(eff_root)
        if cns_privacy.card_matches_private_policy(
            stream_id=epic_id,
            policy=policy,
            card_meta=dict(card_meta),
        ):
            raise CloudBriefPrivacyError(
                f"Refusing cloud brief for card {epic_id}/{card_id}: matched private policy"
            )
    except CloudBriefPrivacyError:
        raise
    except Exception:
        # Fail closed only when policy check indicates private; unreadable policy warns via check_priv06 below.
        pass

    # Check active quarantine ledger.
    quarantined = _load_quarantined_card_uids(reg, viewer=viewer)
    if f"{epic_id}/{card_id}" in quarantined or card_id in quarantined:
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for quarantined card {epic_id}/{card_id}"
        )


def _normalize_owns_paths(raw_owns: Any) -> list[str]:
    if isinstance(raw_owns, str):
        items = [x.strip() for x in raw_owns.split(",") if x.strip()]
    elif isinstance(raw_owns, Sequence) and not isinstance(raw_owns, (str, bytes)):
        items = [str(x).strip() for x in raw_owns if str(x).strip()]
    else:
        items = []
    return [x.replace("\\", "/") for x in items]


def _normalize_claim_epoch(meta: Mapping[str, Any]) -> int:
    raw = meta.get("claim_epoch")
    if raw is None or isinstance(raw, bool):
        return 1
    try:
        val = int(raw)
        return val if val >= 0 else 1
    except (TypeError, ValueError):
        return 1


def _render_cloud_brief_markdown(
    *,
    repo_name: str,
    epic_id: str,
    card_id: str,
    title: str,
    branch: str,
    provider: str,
    session_tool: str,
    model_family: str,
    owns_paths: Sequence[str],
    scope_text: str,
    acceptance_text: str,
    verify_cmd: str,
    require_cross_model: bool,
    claim_epoch: int,
    fencing_token: int | None = None,
    lease_ref: str = "",
) -> str:
    owns_block = "\n".join(f"- `{p}`" for p in owns_paths) if owns_paths else "- (specify strictly before editing)"
    pr_title_rule = f"[{epic_id}/{card_id}]"
    lines = [
        f"# Cloud Agent Task Brief — `{pr_title_rule}`",
        "",
        "## Task Metadata",
        f"- **Repository:** `{repo_name}`",
        f"- **Epic / Card:** `{epic_id}` / `{card_id}`",
        f"- **Title:** {title}",
        f"- **Branch:** `{branch}`",
        f"- **Provider:** `{provider}`",
        f"- **Claim Epoch:** `{claim_epoch}`",
        f"- **Writer Attribution:** `--session-tool {session_tool}`"
        + (f" `--model-family {model_family}`" if model_family else " `--model-family <actual-writer-model-family>`"),
    ]
    if fencing_token is not None and lease_ref:
        lines.append(f"- **Remote CAS Lease:** `{lease_ref}` (fencing_token=`{fencing_token}`)")

    lines.extend(
        [
            "",
            "## Scope",
            scope_text or "(no scope section recorded)",
            "",
            "## Acceptance Criteria",
            acceptance_text or "(no acceptance section recorded)",
            "",
            "## Owned Paths (Edit ONLY These)",
            owns_block,
            "",
            "## Verification Command",
            "```sh",
            verify_cmd,
            "```",
            "",
            "## Mandatory Cloud PR & Proof Rules (Card-Only / No-STATE-Mutation Mode)",
            f"1. **Branch:** Work on `{branch}` (epoch-suffixed to avoid orphan retry collisions).",
            f"2. **PR Title & Commit Subject:** Prefix BOTH with uppercase **`{pr_title_rule}`** (e.g. `{pr_title_rule} {title[:60]}`).",
            "3. **Strict File Boundaries:** Commit **ONLY** your `owns_paths`, "
            f"`specs/{epic_id}/_cns/work/{card_id}.md`, and `specs/{epic_id}/evidence/verify-{card_id}.log`.",
            "4. **FORBIDDEN Commands Inside Cloud Branches:** Do **NOT** run `cns state`, `cns render`, or `cns checkpoint` "
            "(the coordinator updates shared state post-merge to guarantee zero merge conflicts across parallel PRs).",
            "5. **Verification Receipt:** Run the verification command above and record the receipt on your branch.",
            "6. **Attribution Flags:** Pass explicit "
            f"`--session-tool {session_tool}` and "
            + (f"`--model-family {model_family}`" if model_family else "`--model-family <actual-writer-model-family>`")
            + " when running SwarmCNS CLI commands.",
        ]
    )
    if require_cross_model:
        lines.extend(
            [
                "7. **Cross-Model Review Required (`require_cross_model: true`):** Open a **Draft PR**, keep card "
                "`status: in_progress`, and do **NOT** self-sign auditor review. An independent cross-model auditor "
                "must run `cns release --status done --skeptic-by <auditor> --auditor-model-family <distinct_family>`.",
            ]
        )
    else:
        lines.extend(
            [
                "7. **Completion:** Leave `status: in_progress` until CI and PR review pass, then open a PR ready for review.",
            ]
        )
    lines.append("")
    lines.append("## Privacy & Isolation Reminder")
    lines.append(
        "- This packet intentionally omits `OWNER_INBOX`, sibling repositories, user-home skills, "
        "local rewind notes, and Hebbian writes. Never access or commit `.cns-local/`, `.eos-local/`, "
        "`internal/private/`, or credentials."
    )
    return "\n".join(lines) + "\n"


def _maybe_acquire_remote_lease(
    eff_root: Path,
    epic_id: str,
    card_id: str,
    *,
    holder: str,
    ttl_seconds: int,
) -> dict[str, Any]:
    if ttl_seconds < MIN_CLOUD_LEASE_TTL_SECONDS or ttl_seconds > MAX_CLOUD_LEASE_TTL_SECONDS:
        raise CloudBriefError(
            f"ttl_seconds must be between {MIN_CLOUD_LEASE_TTL_SECONDS} and {MAX_CLOUD_LEASE_TTL_SECONDS}; got {ttl_seconds}"
        )
    try:
        import cns_remote_leases  # type: ignore[import-not-found]
    except ImportError:
        from . import cns_remote_leases  # type: ignore[no-redef]
    eff_holder = str(holder or "").strip() or f"cloud-brief:{os.getpid()}"
    return dict(
        cns_remote_leases.acquire_remote_lease(
            eff_root,
            epic_id,
            card_id,
            holder=eff_holder,
            ttl_seconds=int(ttl_seconds),
            remote_enabled=True,
        )
    )


def build_cloud_brief(
    repo_root: Path | str,
    card_id: str,
    *,
    epic: str | None = None,
    provider: str = "generic",
    acquire_lease: bool = False,
    agent_id: str = "",
    model_family: str = "",
    ttl_seconds: int = DEFAULT_CLOUD_LEASE_TTL_SECONDS,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Build a self-contained, PRIV-06-clean cloud agent prompt packet via ``StoreRegistry``.

    Read-only by default (``acquire_lease=False``). Clamps content reads strictly
    to static-export ``public`` scope and hard-refuses ``local_private``,
    ``repo_private``, custom ``mount:``/``tenant:``/``stream:`` scopes,
    locked/redacted, ``_SCOPE_CONFLICT``, quarantined ``INB-*``, and ``hold: true`` cards.
    """
    eff_root = Path(repo_root).expanduser().resolve()
    clean_provider = str(provider or "generic").strip().lower() or "generic"
    if clean_provider not in _ALLOWED_PROVIDERS:
        clean_provider = _SAFE_CARD_TOKEN_RE.sub("-", clean_provider).strip("-") or "generic"

    reg = cns_storage.StoreRegistry.for_repo(eff_root)
    eff_viewer = _resolve_cloud_brief_viewer(viewer)

    epic_id, clean_card_id, card_key = _locate_card_key(
        reg,
        card_id,
        epic=epic,
        viewer=eff_viewer,
    )
    card_text, card_state = _spi_read_text_optional(reg, card_key, viewer=eff_viewer)
    if card_state in ("locked", "redacted"):
        raise CloudBriefPrivacyError(
            f"Refusing cloud brief for {card_state} card {epic_id}/{clean_card_id}"
        )
    if card_state != "readable" or card_text is None:
        raise CloudBriefError(f"Card {epic_id}/{clean_card_id} is not readable")

    card_meta, card_body = _parse_frontmatter(card_text)
    _check_card_not_private_or_blocked(
        eff_root,
        reg,
        epic_id=epic_id,
        card_id=clean_card_id,
        card_key=card_key,
        card_meta=card_meta,
        viewer=eff_viewer,
    )

    repo_cfg = _resolve_repo_config(reg, viewer=eff_viewer)
    skeptic_cfg = repo_cfg.get("skeptic") if isinstance(repo_cfg.get("skeptic"), Mapping) else {}
    require_cross_model = _coerce_bool(
        card_meta.get("require_cross_model")
        if card_meta.get("require_cross_model") is not None
        else skeptic_cfg.get("require_cross_model", False)
    )

    claim_epoch = _normalize_claim_epoch(card_meta)
    safe_card_slug = _SAFE_CARD_TOKEN_RE.sub("-", clean_card_id).strip("-") or clean_card_id
    branch = f"cns/cloud/{safe_card_slug}-e{claim_epoch}"

    owns_paths = _normalize_owns_paths(card_meta.get("owns_paths"))
    cleaned_body = _strip_local_only_sections(card_body)
    title = _scrub_host_paths(str(card_meta.get("title") or clean_card_id).strip(), eff_root)
    scope_text = _scrub_host_paths(_extract_markdown_section(cleaned_body, "Scope"), eff_root)
    acceptance_text = _scrub_host_paths(_extract_markdown_section(cleaned_body, "Acceptance"), eff_root)
    verify_cmd = _scrub_host_paths(_resolve_verify_command(card_meta, repo_cfg, clean_card_id), eff_root)

    # Pre-check PRIV-06 and secrets before ever touching remote leases.
    candidate_packet = _render_cloud_brief_markdown(
        repo_name=eff_root.name,
        epic_id=epic_id,
        card_id=clean_card_id,
        title=title,
        branch=branch,
        provider=clean_provider,
        session_tool=clean_provider,
        model_family=str(model_family or "").strip(),
        owns_paths=owns_paths,
        scope_text=scope_text,
        acceptance_text=acceptance_text,
        verify_cmd=verify_cmd,
        require_cross_model=require_cross_model,
        claim_epoch=claim_epoch,
    )
    priv06_hits = cns_privacy.check_priv06_references(
        eff_root,
        card_path=eff_root / card_key,
        meta=dict(card_meta),
        body=candidate_packet,
        redact_findings=True,
    )
    if priv06_hits:
        raise CloudBriefPrivacyError(
            f"PRIV-06 blocked cloud brief for {epic_id}/{clean_card_id}: {len(priv06_hits)} private reference(s) detected"
        )
    secret_hits = cns_secret_patterns.scan_secrets(candidate_packet)
    if secret_hits:
        raise CloudBriefPrivacyError(
            f"Secret scanner blocked cloud brief for {epic_id}/{clean_card_id}: {len(secret_hits)} secret pattern(s) detected"
        )

    lease_info: dict[str, Any] | None = None
    fencing_token: int | None = None
    lease_ref = ""
    if acquire_lease:
        lease_info = _maybe_acquire_remote_lease(
            eff_root,
            epic_id,
            clean_card_id,
            holder=str(agent_id or f"{clean_provider}:cloud-brief").strip(),
            ttl_seconds=ttl_seconds,
        )
        raw_ft = lease_info.get("fencing_token")
        fencing_token = int(raw_ft) if raw_ft is not None else None
        lease_ref = str(lease_info.get("ref") or "")
        candidate_packet = _render_cloud_brief_markdown(
            repo_name=eff_root.name,
            epic_id=epic_id,
            card_id=clean_card_id,
            title=title,
            branch=branch,
            provider=clean_provider,
            session_tool=clean_provider,
            model_family=str(model_family or "").strip(),
            owns_paths=owns_paths,
            scope_text=scope_text,
            acceptance_text=acceptance_text,
            verify_cmd=verify_cmd,
            require_cross_model=require_cross_model,
            claim_epoch=claim_epoch,
            fencing_token=fencing_token,
            lease_ref=lease_ref,
        )
        # Re-verify final output after injecting lease metadata.
        if cns_privacy.check_priv06_references(
            eff_root,
            card_path=eff_root / card_key,
            meta=dict(card_meta),
            body=candidate_packet,
            redact_findings=True,
        ):
            raise CloudBriefPrivacyError(
                f"PRIV-06 blocked final cloud brief for {epic_id}/{clean_card_id}"
            )
        if cns_secret_patterns.scan_secrets(candidate_packet):
            raise CloudBriefPrivacyError(
                f"Secret scanner blocked final cloud brief for {epic_id}/{clean_card_id}"
            )

    return {
        "ok": True,
        "epic_id": epic_id,
        "card_id": clean_card_id,
        "card_uid": f"{epic_id}/{clean_card_id}",
        "title": title,
        "provider": clean_provider,
        "branch": branch,
        "claim_epoch": claim_epoch,
        "owns_paths": owns_paths,
        "verify_cmd": verify_cmd,
        "require_cross_model": require_cross_model,
        "draft_pr_required": require_cross_model,
        "pr_title_prefix": f"[{epic_id}/{clean_card_id}]",
        "session_tool": clean_provider,
        "model_family": str(model_family or "").strip(),
        "lease_acquired": bool(lease_info),
        "lease": lease_info,
        "priv06_clean": True,
        "secrets_clean": True,
        "prompt": candidate_packet,
    }


__all__ = [
    "CLOUD_DISPATCH_GATE_DECISIONS",
    "CloudBriefError",
    "CloudBriefPrivacyError",
    "DEFAULT_CLOUD_LEASE_TTL_SECONDS",
    "MAX_CLOUD_LEASE_TTL_SECONDS",
    "MIN_CLOUD_LEASE_TTL_SECONDS",
    "build_cloud_brief",
    "evaluate_cloud_dispatch_gate",
]
