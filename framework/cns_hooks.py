"""Modular upgrade-safe repo-local rules (``.cns/rules/*.md``) and declarative event hooks.

Pure Python 3.9+ stdlib plus sibling SwarmCNS ``framework/`` modules.
Zero network imports — outbound webhooks strictly delegate to ``cns_webhooks``
and local reflexes strictly delegate to ``cns_reflex``.

Key capabilities:
1. Deterministic lexical discovery of ``.cns/rules/*.md`` alongside ``AGENTS.md``
   with strict repo-root symlink containment, optional YAML front-matter parsing
   (``scope``, ``applies_to``, ``visibility``, ``trigger``), ``PRIV-06`` visibility
   checks, and untrusted / ``multi_user`` read-only flagging.
2. Unified declarative lifecycle hooks (``cns/cns_hooks.yaml`` with ``.cns/hooks.yaml``
   fallback) binding 6 typed repo lifecycle events:
   ``on_card_done``, ``on_epic_complete``, ``on_tag_created``,
   ``on_board_handoff``, ``on_intake_drop``, ``on_verify_fail``
   to 3 target kinds:
   ``local_script`` (``shell=False``, strictly repo-contained, bounded timeout),
   ``reflex`` (delegates to ``cns_reflex``),
   ``webhook`` (delegates to ``cns_webhooks`` with ``PRIV-06`` redaction).
3. Pure finite deterministic gate ``evaluate_declarative_hook_gate(...)`` ready
   for Lean 4 decision-table export.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Mapping

try:
    import cns_config as _cns_config  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_config as _cns_config  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _cns_config = None  # type: ignore[assignment]

try:
    import cns_privacy as _cns_privacy  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_privacy as _cns_privacy  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _cns_privacy = None  # type: ignore[assignment]

try:
    import cns_trust as _cns_trust  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_trust as _cns_trust  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _cns_trust = None  # type: ignore[assignment]

try:
    import cns_action_policy as _cns_action_policy  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_action_policy as _cns_action_policy  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _cns_action_policy = None  # type: ignore[assignment]

try:
    import cns_reflex as _cns_reflex  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_reflex as _cns_reflex  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _cns_reflex = None  # type: ignore[assignment]

try:
    import cns_webhooks as _cns_webhooks  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_webhooks as _cns_webhooks  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _cns_webhooks = None  # type: ignore[assignment]

try:
    import cns_secret_patterns as _cns_secret_patterns  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        from . import cns_secret_patterns as _cns_secret_patterns  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _cns_secret_patterns = None  # type: ignore[assignment]

REPO_LOCAL_RULES_REL_DIR = ".cns/rules"
HOOK_CONFIG_CANDIDATES: tuple[str, ...] = (
    "cns/cns_hooks.yaml",
    ".cns/hooks.yaml",
)

HOOK_EVENTS: tuple[str, ...] = (
    "on_card_done",
    "on_epic_complete",
    "on_tag_created",
    "on_board_handoff",
    "on_intake_drop",
    "on_verify_fail",
)
HOOK_EVENT_SET: frozenset[str] = frozenset(HOOK_EVENTS)

HOOK_TARGET_KINDS: tuple[str, ...] = (
    "local_script",
    "reflex",
    "webhook",
)
HOOK_TARGET_KIND_SET: frozenset[str] = frozenset(HOOK_TARGET_KINDS)

HOOK_GATE_DECISIONS: tuple[str, ...] = (
    "allow",
    "deny",
)

HOOK_GATE_REASON_CODES: tuple[str, ...] = (
    "deny_kill_switch",
    "deny_forced_readonly",
    "deny_untrusted_repo",
    "deny_depth_limit",
    "deny_unknown_event",
    "deny_unknown_target_kind",
    "deny_priv06_violation",
    "deny_action_policy",
    "allow_local_script",
    "allow_reflex",
    "allow_webhook",
)

EVENT_TO_WEBHOOK_EVENT: dict[str, str] = {
    "on_card_done": "card_done",
    "on_epic_complete": "gate_closed",
    "on_tag_created": "custom",
    "on_board_handoff": "custom",
    "on_intake_drop": "custom",
    "on_verify_fail": "stale_evidence_detected",
}

VALID_RULE_TRIGGERS: frozenset[str] = frozenset({
    "always",
    "on_demand",
    "model_decision",
    "glob",
    "manual",
})

MAX_HOOK_DEPTH = 1
HOOK_DEPTH_ENV_VAR = "CNS_HOOK_DEPTH"
MAX_RULE_FILE_BYTES = 512 * 1024
MAX_HOOK_CONFIG_BYTES = 256 * 1024
MAX_HOOK_OUTPUT_BYTES = 8192
MAX_HOOKS_PER_CONFIG = 64
MAX_SCRIPT_ARGS = 32
DEFAULT_HOOK_TIMEOUT_SECONDS = 15.0
MIN_HOOK_TIMEOUT_SECONDS = 0.5
MAX_HOOK_TIMEOUT_SECONDS = 60.0

FORBIDDEN_HOOK_KEYS: frozenset[str] = frozenset({
    "shell",
    "command_string",
    "cmd",
    "eval",
    "exec",
    "bypass_policy",
    "ignore_kill_switch",
    "ignore_priv06",
    "url",
    "webhook_url",
    "secret",
    "signing_secret",
    "token",
    "api_key",
})

_SENSITIVE_PAYLOAD_KEY_RE = re.compile(
    r"(?:secret|token|password|passwd|api[_-]?key|authorization|bearer|cookie|"
    r"private[_-]?key|signing[_-]?key|webhook[_-]?url|reporter[_-]?pii|"
    r"reporter[_-]?email|sponsor[_-]?email|email|phone|ssn)",
    re.IGNORECASE,
)

_PRIVATE_PATH_MARKER_RE = re.compile(
    r"(?:^|/)(?:\.(?:cns|eos)-local/private|internal/private)(?:/|$)",
    re.IGNORECASE,
)

_SAFE_HOOK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")

_SAFE_CHILD_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TMPDIR",
    "SYSTEMROOT",
)

_PUBLIC_POSTURES: frozenset[str] = frozenset({"public", "private_may_publish"})
_PRIVATE_VISIBILITIES: frozenset[str] = frozenset({
    "local_private",
    "private_team",
    "repo_private",
    "private",
    "confidential",
    "internal",
    "restricted",
    "founder_only",
})


def evaluate_declarative_hook_gate(
    event_known: bool,
    target_kind: str,
    action_policy_allows: bool,
    priv06_allows: bool,
    kill_switch_active: bool,
    forced_readonly: bool,
    repo_trusted: bool,
    depth_within_limit: bool,
) -> tuple[bool, str, str]:
    """Pure finite decision gate for declarative repo lifecycle hooks (Lean 4 decidable).

    Deterministic 384-state truth table across valid target kinds
    (``local_script``, ``reflex``, ``webhook``), plus fail-closed handling for
    any unknown target kind.

    Fails closed in strict priority order:
      1. ``deny_kill_switch``
      2. ``deny_forced_readonly``
      3. ``deny_untrusted_repo``
      4. ``deny_depth_limit``
      5. ``deny_unknown_event``
      6. ``deny_unknown_target_kind``
      7. ``deny_priv06_violation``
      8. ``deny_action_policy``

    Returns ``(True, "allow", "allow_<target_kind>")`` only when all safety,
    trust, re-entry depth, event/target validity, ``PRIV-06``, and
    ``ActionPolicy`` preconditions pass.
    """
    if bool(kill_switch_active):
        return (False, "deny", "deny_kill_switch")
    if bool(forced_readonly):
        return (False, "deny", "deny_forced_readonly")
    if not bool(repo_trusted):
        return (False, "deny", "deny_untrusted_repo")
    if not bool(depth_within_limit):
        return (False, "deny", "deny_depth_limit")
    if not bool(event_known):
        return (False, "deny", "deny_unknown_event")
    kind = str(target_kind or "").strip().lower()
    if kind not in HOOK_TARGET_KIND_SET:
        return (False, "deny", "deny_unknown_target_kind")
    if not bool(priv06_allows):
        return (False, "deny", "deny_priv06_violation")
    if not bool(action_policy_allows):
        return (False, "deny", "deny_action_policy")
    return (True, "allow", f"allow_{kind}")


def _yaml_safe_load(text: str) -> Any:
    if _cns_config is not None and hasattr(_cns_config, "yaml_safe_load"):
        return _cns_config.yaml_safe_load(text)
    try:
        import yaml  # type: ignore[import-not-found]
        return yaml.safe_load(text)
    except Exception:
        try:
            import cns_yaml_fallback as _fb  # type: ignore[import-not-found]
            return _fb.safe_load(text)
        except Exception:
            from . import cns_yaml_fallback as _fb  # type: ignore[no-redef]
            return _fb.safe_load(text)


def _normalize_visibility(raw: Any, *, default: str = "public") -> str:
    if raw is None or str(raw).strip() == "":
        return default
    clean = str(raw).strip().lower()
    if clean == "private_team":
        return "repo_private"
    if _cns_privacy is not None and hasattr(_cns_privacy, "normalize_visibility_fail_closed"):
        try:
            return str(_cns_privacy.normalize_visibility_fail_closed(clean, context="cns_hooks"))
        except Exception:
            return "local_private"
    if clean in ("public", "repo_private", "local_private"):
        return clean
    if clean in _PRIVATE_VISIBILITIES:
        return "local_private"
    return "local_private"


def _is_private_vis(vis: str) -> bool:
    if _cns_privacy is not None and hasattr(_cns_privacy, "is_private_visibility"):
        try:
            return bool(_cns_privacy.is_private_visibility(vis, include_repo_private=True))
        except Exception:
            return True
    return str(vis or "").strip().lower() in _PRIVATE_VISIBILITIES


def _storage_spi() -> Any:
    """Lazy-load pure-stdlib ``cns_storage`` (+ default ``git_plain`` factory)."""
    try:
        import cns_storage as _cs  # type: ignore[import-not-found]
        import cns_storage_git as _csg  # noqa: F401
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs  # type: ignore[no-redef]
        from . import cns_storage_git as _csg  # type: ignore[no-redef,F401]
    return _cs


def _spi_read_bytes(
    path: Path,
    *,
    repo_root: Path | None = None,
    max_bytes: int | None = None,
) -> bytes:
    """Read a repo-contained file through SwarmCNS Storage SPI (zero raw IO)."""
    cs = _storage_spi()
    eff_root = Path(repo_root).expanduser().resolve() if repo_root is not None else path.parent.resolve()
    reg = cs.StoreRegistry.for_repo(eff_root)
    viewer = cs.ViewerContext.local_cli()
    try:
        ref = reg.to_ref(path, repo_root=eff_root, for_write=False)
        res = reg.get_provider(ref.mount).read(ref, viewer=viewer, max_bytes=max_bytes)
        readable = cs.unwrap_readable(res)
        return bytes(readable.as_bytes())
    except cs.InvalidObjRefError:
        gp = reg.get_provider(cs.DEFAULT_MOUNT)
        raw, _trunc = gp.read_local_path_bounded(path, viewer=viewer, max_bytes=max_bytes)
        return bytes(raw)


def _spi_read_text(
    path: Path,
    *,
    repo_root: Path | None = None,
    errors: str = "strict",
    max_bytes: int | None = None,
) -> str:
    raw = _spi_read_bytes(path, repo_root=repo_root, max_bytes=max_bytes)
    return raw.decode("utf-8", errors=errors)


def _resolve_repo_cfg(repo_root: Path) -> dict[str, Any]:
    if _cns_config is None:
        return {}
    try:
        cfg_path = _cns_config.resolve_repo_config_file(repo_root)
        if cfg_path is None or not cfg_path.is_file() or cfg_path.is_symlink():
            return {}
        if not cfg_path.resolve().is_relative_to(repo_root.resolve()):
            return {}
        raw = _spi_read_text(cfg_path, repo_root=repo_root, errors="replace")
        loaded = _yaml_safe_load(raw)
        return dict(loaded) if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def _resolve_posture(repo_root: Path, cfg: Mapping[str, Any] | None = None) -> str:
    if _cns_privacy is not None and hasattr(_cns_privacy, "resolve_repo_posture"):
        try:
            res = _cns_privacy.resolve_repo_posture(repo_root)
            if isinstance(res, Mapping):
                raw_p = str(res.get("posture") or "").strip().lower()
            else:
                raw_p = str(res or "").strip().lower()
            if raw_p in ("public", "private_may_publish", "private_team", "local_only"):
                return raw_p
        except Exception:
            pass
    privacy_cfg = (cfg or {}).get("privacy")
    if isinstance(privacy_cfg, Mapping):
        raw = str(privacy_cfg.get("repo_posture") or "").strip().lower()
        if raw in ("public", "private_may_publish", "private_team", "local_only"):
            return raw
    return "private_may_publish"


def _is_multi_user(cfg: Mapping[str, Any] | None) -> bool:
    if not isinstance(cfg, Mapping):
        return False
    if _cns_config is not None and hasattr(_cns_config, "is_multi_user_mode"):
        try:
            if bool(_cns_config.is_multi_user_mode(dict(cfg))):
                return True
        except Exception:
            return True
    mode = str(cfg.get("mode") or "").strip().lower()
    return mode in ("multi_user", "multi-user", "team", "shared")


def _load_trust_policy_safe(repo_root: Path) -> dict[str, Any]:
    if _cns_trust is not None and hasattr(_cns_trust, "load_local_trust_policy"):
        try:
            pol = _cns_trust.load_local_trust_policy(repo_root)
            return dict(pol) if isinstance(pol, dict) else {}
        except Exception:
            return {"_load_error": True}
    return {}


def _evaluate_repo_trust_and_mode(
    repo_root: Path,
    *,
    repo_trusted: bool | None = None,
    multi_user: bool | None = None,
    forced_readonly: bool | None = None,
) -> dict[str, Any]:
    """Determine trust, multi-user, privacy posture, and read-only state (fail-closed)."""
    root = repo_root.resolve()
    cfg = _resolve_repo_cfg(root)
    posture = _resolve_posture(root, cfg)
    eff_multi_user = bool(multi_user) if multi_user is not None else _is_multi_user(cfg)
    trust_pol = _load_trust_policy_safe(root)

    hooks_cfg = cfg.get("hooks") if isinstance(cfg.get("hooks"), Mapping) else {}
    trust_tier_raw = str(cfg.get("trust_tier") or trust_pol.get("trust_tier") or "").strip().lower()
    pol_mode = str(trust_pol.get("mode") or "").strip().lower()

    pol_untrusted = (
        bool(trust_pol.get("_load_error"))
        or bool(trust_pol.get("untrusted"))
        or pol_mode in ("untrusted", "read_only", "readonly", "quarantined")
        or trust_tier_raw in ("untrusted", "quarantined", "external", "peer_untrusted")
    )
    pol_hooks_approved = trust_pol.get("hooks_trusted") is True

    if repo_trusted is not None:
        eff_trusted = bool(repo_trusted)
        trust_reason = "explicit_trusted" if eff_trusted else "explicit_untrusted"
    elif pol_untrusted:
        eff_trusted = False
        trust_reason = "untrusted_repo_policy"
    elif eff_multi_user:
        eff_trusted = bool(pol_hooks_approved)
        trust_reason = "multi_user_approved" if eff_trusted else "multi_user_requires_trust_approval"
    else:
        eff_trusted = True
        trust_reason = "solo_local_trusted"

    env_ro = (
        os.environ.get("CNS_READ_ONLY", "").strip() == "1"
        or os.environ.get("CNS_FORCED_READONLY", "").strip() == "1"
    )
    eff_forced_ro = bool(forced_readonly) if forced_readonly is not None else env_ro

    return {
        "cfg": cfg,
        "posture": posture,
        "multi_user": eff_multi_user,
        "repo_trusted": eff_trusted,
        "trust_reason": trust_reason,
        "forced_readonly": eff_forced_ro,
        "read_only": bool(eff_forced_ro or not eff_trusted or eff_multi_user),
    }


def _is_kill_switch_active(repo_root: Path) -> bool:
    if _cns_reflex is not None and hasattr(_cns_reflex, "_is_kill_switch_active_on_disk"):
        try:
            return bool(_cns_reflex._is_kill_switch_active_on_disk(repo_root))
        except Exception:
            return True
    for dir_name in (".cns-local", ".eos-local"):
        local_dir = repo_root / dir_name
        if local_dir.is_symlink():
            return True
        ks = local_dir / "kill_switch.json"
        if ks.is_symlink():
            return True
        if not ks.exists():
            continue
        if not ks.is_file():
            return True
        try:
            if not ks.resolve().is_relative_to(repo_root.resolve()):
                return True
            data = json.loads(_spi_read_text(ks, repo_root=repo_root))
        except Exception:
            return True
        if not isinstance(data, dict) or bool(data.get("active", False)):
            return True
    return False


def _resolve_effective_depth(explicit_depth: int | None = None) -> tuple[int, bool]:
    """Return ``(effective_depth, depth_within_limit)``; fail closed on invalid env."""
    env_raw = os.environ.get(HOOK_DEPTH_ENV_VAR, "").strip()
    env_depth = 0
    if env_raw:
        try:
            env_depth = int(env_raw)
        except ValueError:
            return (MAX_HOOK_DEPTH + 1, False)
        if env_depth < 0:
            return (env_depth, False)
    exp = 0 if explicit_depth is None else int(explicit_depth)
    if exp < 0:
        return (exp, False)
    eff = max(env_depth, exp)
    return (eff, 0 <= eff < MAX_HOOK_DEPTH)


def _check_contained_rel_path(
    repo_root: Path,
    raw_rel: str,
    *,
    require_exists: bool = True,
    require_file: bool = True,
) -> tuple[bool, str, Path | None]:
    """Validate a relative path stays strictly inside ``repo_root`` with zero symlinks."""
    if not isinstance(raw_rel, str):
        return (False, "invalid_path", None)
    clean = raw_rel.strip()
    if not clean or "\x00" in clean or "\\" in clean:
        return (False, "invalid_path", None)
    if clean.startswith("/") or re.match(r"^[A-Za-z]:", clean):
        return (False, "absolute_path_rejected", None)
    parts = [p for p in clean.split("/") if p not in ("", ".")]
    if not parts:
        return (False, "invalid_path", None)
    if any(p == ".." for p in parts):
        return (False, "path_traversal_rejected", None)

    root_res = repo_root.resolve()
    cur = root_res
    for part in parts:
        cur = cur / part
        try:
            if cur.is_symlink():
                try:
                    resolved = cur.resolve()
                    resolved.relative_to(root_res)
                    return (False, "symlink_rejected", None)
                except (OSError, ValueError):
                    return (False, "symlink_escape", None)
        except OSError:
            return (False, "unreadable_path", None)

    try:
        resolved = cur.resolve()
        resolved.relative_to(root_res)
    except (OSError, ValueError):
        return (False, "symlink_escape", None)

    if require_exists:
        if not resolved.exists():
            return (False, "missing_path", None)
        if require_file and not resolved.is_file():
            return (False, "not_a_regular_file", None)
    return (True, "ok", resolved)


def _check_candidate_under_root(repo_root: Path, candidate: Path) -> tuple[bool, str, Path | None]:
    """Verify an existing candidate path has no symlink segments and stays inside ``repo_root``."""
    root_res = repo_root.resolve()
    try:
        rel_parts = candidate.relative_to(repo_root).parts
    except ValueError:
        try:
            rel_parts = candidate.relative_to(root_res).parts
        except ValueError:
            return (False, "outside_repo_root", None)
    return _check_contained_rel_path(
        root_res,
        "/".join(rel_parts),
        require_exists=True,
        require_file=True,
    )


def parse_rule_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """Parse optional leading YAML front-matter from a Markdown rule file."""
    if not text.startswith("---"):
        return ({}, text)
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return ({}, text)
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return ({"_parse_error": "unterminated_front_matter"}, text)
    fm_raw = "".join(lines[1:end_idx])
    body = "".join(lines[end_idx + 1 :])
    if not fm_raw.strip():
        return ({}, body)
    try:
        loaded = _yaml_safe_load(fm_raw)
    except Exception as exc:
        return ({"_parse_error": f"invalid_yaml: {type(exc).__name__}"}, body)
    if loaded is None:
        return ({}, body)
    if not isinstance(loaded, dict):
        return ({"_parse_error": "front_matter_not_mapping"}, body)
    return (dict(loaded), body)


def _normalize_applies_to(raw: Any) -> list[str]:
    if raw is None:
        return ["*"]
    if isinstance(raw, str):
        items = [x.strip() for x in raw.split(",") if x.strip()]
        return items or ["*"]
    if isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw if x is not None and str(x).strip()]
        return items or ["*"]
    return ["*"]


def _check_rule_priv06(
    visibility: str,
    posture: str,
    body: str,
    *,
    viewer_visibility: str,
) -> tuple[bool, str, bool]:
    """Return ``(priv06_ok, reason, should_redact_content)`` for a repo-local rule."""
    is_priv = _is_private_vis(visibility)
    is_public_repo = posture in _PUBLIC_POSTURES
    if is_priv and is_public_repo:
        return (False, "priv06_private_rule_in_public_repo", True)
    if _PRIVATE_PATH_MARKER_RE.search(body) and is_public_repo:
        return (False, "priv06_private_path_in_public_repo_rule", True)
    if is_priv and not _is_private_vis(viewer_visibility):
        return (True, "ok_redacted_for_public_viewer", True)
    return (True, "ok", False)


def discover_repo_local_rules(
    repo_root: Path | str,
    *,
    repo_trusted: bool | None = None,
    multi_user: bool | None = None,
    viewer_visibility: str = "public",
) -> dict[str, Any]:
    """Deterministically discover modular ``.cns/rules/*.md`` rule files.

    Enforces:
    - Lexical sorting by relative POSIX path.
    - Strict repo-root symlink containment (any symlink or escape rejected).
    - Optional YAML front-matter parsing (``scope``, ``applies_to``, ``visibility``, ``trigger``).
    - ``PRIV-06`` visibility checks against repo posture.
    - Read-only flagging for untrusted or ``multi_user`` repos.
    """
    root = Path(repo_root).expanduser().resolve()
    trust_info = _evaluate_repo_trust_and_mode(
        root,
        repo_trusted=repo_trusted,
        multi_user=multi_user,
    )
    rules_dir = root / REPO_LOCAL_RULES_REL_DIR
    rules: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []

    base_ok, base_reason, safe_rules_dir = _check_contained_rel_path(
        root,
        REPO_LOCAL_RULES_REL_DIR,
        require_exists=False,
        require_file=False,
    )
    if not base_ok:
        rejected.append({"rel_path": REPO_LOCAL_RULES_REL_DIR, "reason": base_reason})
        return {
            "ok": False,
            "rules_dir": str(rules_dir),
            "posture": trust_info["posture"],
            "repo_trusted": trust_info["repo_trusted"],
            "trust_reason": trust_info["trust_reason"],
            "multi_user": trust_info["multi_user"],
            "read_only": trust_info["read_only"],
            "rules": [],
            "rejected": rejected,
        }

    if safe_rules_dir is None or not safe_rules_dir.exists():
        return {
            "ok": True,
            "rules_dir": str(rules_dir),
            "posture": trust_info["posture"],
            "repo_trusted": trust_info["repo_trusted"],
            "trust_reason": trust_info["trust_reason"],
            "multi_user": trust_info["multi_user"],
            "read_only": trust_info["read_only"],
            "rules": [],
            "rejected": [],
        }

    if not safe_rules_dir.is_dir():
        rejected.append({"rel_path": REPO_LOCAL_RULES_REL_DIR, "reason": "not_a_directory"})
        return {
            "ok": False,
            "rules_dir": str(rules_dir),
            "posture": trust_info["posture"],
            "repo_trusted": trust_info["repo_trusted"],
            "trust_reason": trust_info["trust_reason"],
            "multi_user": trust_info["multi_user"],
            "read_only": trust_info["read_only"],
            "rules": [],
            "rejected": rejected,
        }

    candidates: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(safe_rules_dir, followlinks=False):
        cur_dir = Path(dirpath)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            sub = cur_dir / dname
            rel_sub = sub.relative_to(root).as_posix()
            if sub.is_symlink():
                try:
                    sub.resolve().relative_to(root)
                    rejected.append({"rel_path": rel_sub, "reason": "symlink_rejected"})
                except (OSError, ValueError):
                    rejected.append({"rel_path": rel_sub, "reason": "symlink_escape"})
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            if not fname.lower().endswith(".md"):
                continue
            candidates.append(cur_dir / fname)

    candidates.sort(key=lambda p: p.relative_to(root).as_posix())
    eff_viewer = _normalize_visibility(viewer_visibility, default="public")

    for cand in candidates:
        rel_posix = cand.relative_to(root).as_posix()
        ok_path, reason, resolved = _check_candidate_under_root(root, cand)
        if not ok_path or resolved is None:
            rejected.append({"rel_path": rel_posix, "reason": reason})
            continue
        try:
            st = resolved.stat()
        except OSError:
            rejected.append({"rel_path": rel_posix, "reason": "unreadable_path"})
            continue
        if st.st_size > MAX_RULE_FILE_BYTES:
            rejected.append({"rel_path": rel_posix, "reason": "exceeds_max_size"})
            continue
        try:
            raw_bytes = _spi_read_bytes(resolved, repo_root=root, max_bytes=MAX_RULE_FILE_BYTES)
            text = raw_bytes.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - OSError or StorageError on locked/redacted mount
            rejected.append({"rel_path": rel_posix, "reason": "unreadable_path"})
            continue

        fm, body = parse_rule_front_matter(text)
        parse_error = str(fm.get("_parse_error") or "")
        scope = str(fm.get("scope") or "repo").strip() or "repo"
        applies_to = _normalize_applies_to(fm.get("applies_to"))
        default_vis = "public" if trust_info["posture"] in _PUBLIC_POSTURES else "repo_private"
        raw_vis = fm.get("visibility")
        visibility = _normalize_visibility(raw_vis, default=default_vis)
        raw_trigger = str(fm.get("trigger") or "always").strip().lower()
        trigger = raw_trigger if raw_trigger in VALID_RULE_TRIGGERS else "invalid"
        always_apply_val = fm.get("alwaysApply")
        always_on = (
            trigger == "always"
            and always_apply_val is not False
            and str(always_apply_val).strip().lower() != "false"
        )

        priv_ok, priv_reason, redact = _check_rule_priv06(
            visibility,
            trust_info["posture"],
            body,
            viewer_visibility=eff_viewer,
        )
        rules.append({
            "path": str(resolved),
            "rel_path": rel_posix,
            "name": resolved.stem,
            "scope": scope,
            "applies_to": applies_to,
            "visibility": visibility,
            "trigger": trigger,
            "always_on": always_on,
            "read_only": bool(trust_info["read_only"] or not priv_ok),
            "trust_reason": trust_info["trust_reason"],
            "priv06_ok": priv_ok,
            "priv06_reason": priv_reason,
            "front_matter_error": parse_error or None,
            "size_bytes": len(raw_bytes),
            "char_count": len(text),
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "front_matter": {k: v for k, v in fm.items() if k != "_parse_error"},
            "content_redacted": redact,
            "content": None if redact else text,
        })

    return {
        "ok": len(rejected) == 0 and all(r["priv06_ok"] and not r["front_matter_error"] for r in rules),
        "rules_dir": str(rules_dir),
        "posture": trust_info["posture"],
        "repo_trusted": trust_info["repo_trusted"],
        "trust_reason": trust_info["trust_reason"],
        "multi_user": trust_info["multi_user"],
        "read_only": trust_info["read_only"],
        "rules": rules,
        "rejected": rejected,
    }


def list_safe_rule_paths(repo_root: Path | str) -> list[Path]:
    """Return lexically sorted, symlink-safe ``.cns/rules/**/*.md`` ``Path`` objects."""
    disc = discover_repo_local_rules(repo_root, viewer_visibility="local_private")
    return [Path(r["path"]) for r in disc["rules"]]


def resolve_hooks_config_path(repo_root: Path | str) -> tuple[Path | None, str]:
    """Resolve ``cns/cns_hooks.yaml`` with ``.cns/hooks.yaml`` fallback (symlink-safe)."""
    root = Path(repo_root).expanduser().resolve()
    for rel in HOOK_CONFIG_CANDIDATES:
        ok, reason, resolved = _check_contained_rel_path(
            root,
            rel,
            require_exists=False,
            require_file=False,
        )
        if not ok:
            return (None, reason)
        if resolved is not None and resolved.exists():
            if not resolved.is_file():
                return (None, "not_a_regular_file")
            return (resolved, rel)
    return (None, "none")


def _clamp_timeout(raw: Any) -> float:
    if raw is None:
        return DEFAULT_HOOK_TIMEOUT_SECONDS
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_HOOK_TIMEOUT_SECONDS
    if val < MIN_HOOK_TIMEOUT_SECONDS:
        return MIN_HOOK_TIMEOUT_SECONDS
    if val > MAX_HOOK_TIMEOUT_SECONDS:
        return MAX_HOOK_TIMEOUT_SECONDS
    return val


def _extract_raw_hooks(data: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Accept either list form ``hooks: [{event, kind, ...}]`` or event-map form."""
    raw_hooks = data.get("hooks")
    errors: list[str] = []
    out: list[dict[str, Any]] = []
    if raw_hooks is None:
        return ([], [])
    if isinstance(raw_hooks, list):
        for idx, item in enumerate(raw_hooks):
            if not isinstance(item, Mapping):
                errors.append(f"hooks[{idx}] must be a mapping")
                continue
            out.append(dict(item))
        return (out, errors)
    if isinstance(raw_hooks, Mapping):
        for ev_name, entries in raw_hooks.items():
            if not isinstance(entries, list):
                errors.append(f"hooks.{ev_name} must be a list of hook mappings")
                continue
            for idx, item in enumerate(entries):
                if not isinstance(item, Mapping):
                    errors.append(f"hooks.{ev_name}[{idx}] must be a mapping")
                    continue
                row = dict(item)
                row.setdefault("event", str(ev_name))
                out.append(row)
        return (out, errors)
    errors.append("'hooks' must be a list or an event-keyed mapping")
    return ([], errors)


def validate_hooks_config(
    raw_data: Any,
    repo_root: Path | str,
    *,
    source: str = "cns/cns_hooks.yaml",
) -> dict[str, Any]:
    """Validate declarative hook configuration against security and schema invariants."""
    root = Path(repo_root).expanduser().resolve()
    errors: list[str] = []
    warnings: list[str] = []
    normalized: list[dict[str, Any]] = []

    if raw_data is None:
        return {
            "ok": True,
            "enabled": False,
            "source": source,
            "schema_version": 1,
            "hooks": [],
            "errors": [],
            "warnings": [],
        }
    if not isinstance(raw_data, Mapping):
        return {
            "ok": False,
            "enabled": False,
            "source": source,
            "schema_version": 1,
            "hooks": [],
            "errors": [f"{source}: root document must be a YAML mapping"],
            "warnings": [],
        }

    schema_version = raw_data.get("schema_version", 1)
    if schema_version != 1:
        errors.append(f"{source}: unsupported schema_version {schema_version!r} (expected 1)")

    enabled = bool(raw_data.get("enabled", True))
    raw_list, extract_errors = _extract_raw_hooks(raw_data)
    errors.extend(f"{source}: {e}" for e in extract_errors)

    if len(raw_list) > MAX_HOOKS_PER_CONFIG:
        errors.append(f"{source}: too many hooks ({len(raw_list)} > {MAX_HOOKS_PER_CONFIG})")
        raw_list = raw_list[:MAX_HOOKS_PER_CONFIG]

    seen_ids: set[str] = set()
    posture = _resolve_posture(root)

    for idx, item in enumerate(raw_list):
        label = f"{source}:hooks[{idx}]"
        bad_keys = sorted(str(k) for k in item.keys() if str(k).strip().lower() in FORBIDDEN_HOOK_KEYS)
        if bad_keys:
            errors.append(f"{label}: forbidden key(s) {', '.join(bad_keys)}")
            continue

        hook_id = str(item.get("id") or f"hook-{idx + 1}").strip()
        if not _SAFE_HOOK_ID_RE.match(hook_id):
            errors.append(f"{label}: invalid hook id {hook_id!r}")
            continue
        if hook_id in seen_ids:
            errors.append(f"{label}: duplicate hook id {hook_id!r}")
            continue
        seen_ids.add(hook_id)

        event = str(item.get("event") or "").strip()
        if event not in HOOK_EVENT_SET:
            errors.append(
                f"{label} ({hook_id}): unknown event {event!r}; expected one of {', '.join(HOOK_EVENTS)}"
            )
            continue

        kind = str(item.get("kind") or item.get("target_kind") or "").strip().lower()
        if kind not in HOOK_TARGET_KIND_SET:
            errors.append(
                f"{label} ({hook_id}): unknown target kind {kind!r}; expected one of {', '.join(HOOK_TARGET_KINDS)}"
            )
            continue

        hook_enabled = bool(item.get("enabled", True))
        visibility = _normalize_visibility(item.get("visibility"), default="public")
        timeout_s = _clamp_timeout(item.get("timeout_seconds"))
        if item.get("timeout_seconds") is not None:
            try:
                raw_t = float(item["timeout_seconds"])
                if raw_t > MAX_HOOK_TIMEOUT_SECONDS or raw_t < MIN_HOOK_TIMEOUT_SECONDS:
                    warnings.append(
                        f"{label} ({hook_id}): timeout_seconds {raw_t} clamped to {timeout_s}s"
                    )
            except (TypeError, ValueError):
                warnings.append(f"{label} ({hook_id}): invalid timeout_seconds; defaulting to {timeout_s}s")

        entry: dict[str, Any] = {
            "id": hook_id,
            "event": event,
            "kind": kind,
            "enabled": hook_enabled,
            "visibility": visibility,
            "timeout_seconds": timeout_s,
        }

        if kind == "local_script":
            raw_script = item.get("script")
            if not isinstance(raw_script, str) or not raw_script.strip():
                errors.append(f"{label} ({hook_id}): local_script requires non-empty 'script' path")
                continue
            ok_s, s_reason, resolved_s = _check_contained_rel_path(
                root,
                raw_script,
                require_exists=False,
                require_file=True,
            )
            if not ok_s:
                errors.append(f"{label} ({hook_id}): unsafe script path {raw_script!r} ({s_reason})")
                continue
            if resolved_s is None or not resolved_s.exists():
                warnings.append(f"{label} ({hook_id}): script {raw_script!r} does not exist yet")
            elif not resolved_s.is_file():
                errors.append(f"{label} ({hook_id}): script {raw_script!r} is not a regular file")
                continue
            raw_args = item.get("args") or []
            if not isinstance(raw_args, list) or len(raw_args) > MAX_SCRIPT_ARGS:
                errors.append(f"{label} ({hook_id}): 'args' must be a list of at most {MAX_SCRIPT_ARGS} strings")
                continue
            if any(not isinstance(a, (str, int, float, bool)) for a in raw_args):
                errors.append(f"{label} ({hook_id}): 'args' entries must be scalar values")
                continue
            entry["script"] = raw_script.strip()
            entry["args"] = [str(a) for a in raw_args]

        elif kind == "reflex":
            entry["reflex_dry_run"] = bool(item.get("reflex_dry_run", False))

        elif kind == "webhook":
            if _is_private_vis(visibility):
                errors.append(
                    f"{label} ({hook_id}): webhook target cannot declare private visibility {visibility!r} (PRIV-06)"
                )
                continue
            if posture in _PUBLIC_POSTURES and item.get("include_private") is True:
                errors.append(
                    f"{label} ({hook_id}): include_private is forbidden on webhook targets in {posture!r} repos"
                )
                continue
            target_id = item.get("target_id")
            if target_id is not None:
                entry["target_id"] = str(target_id).strip() or None
            else:
                entry["target_id"] = None
            raw_ev_override = item.get("event_override")
            if raw_ev_override is not None:
                ev_ov = str(raw_ev_override).strip()
                if _cns_webhooks is not None and ev_ov not in _cns_webhooks.SUPPORTED_EVENTS:
                    errors.append(
                        f"{label} ({hook_id}): unsupported webhook event_override {ev_ov!r}"
                    )
                    continue
                entry["event_override"] = ev_ov
            else:
                entry["event_override"] = EVENT_TO_WEBHOOK_EVENT[event]

        normalized.append(entry)

    return {
        "ok": len(errors) == 0,
        "enabled": enabled,
        "source": source,
        "schema_version": 1,
        "hooks": normalized,
        "errors": errors,
        "warnings": warnings,
    }


def load_hooks_config(
    repo_root: Path | str,
    *,
    config_path: Path | str | None = None,
) -> dict[str, Any]:
    """Load and validate ``cns/cns_hooks.yaml`` (or ``.cns/hooks.yaml`` fallback)."""
    root = Path(repo_root).expanduser().resolve()
    if config_path is not None:
        raw_cfg_path = Path(config_path).expanduser()
        if raw_cfg_path.is_symlink():
            return {
                "ok": False,
                "enabled": False,
                "source": str(raw_cfg_path),
                "config_path": None,
                "schema_version": 1,
                "hooks": [],
                "errors": [f"{raw_cfg_path}: symlink rejected for hooks config"],
                "warnings": [],
            }
        if not raw_cfg_path.is_absolute():
            rel_ok, rel_reason, rel_resolved = _check_contained_rel_path(
                root,
                str(config_path).replace("\\", "/"),
                require_exists=False,
                require_file=False,
            )
            if not rel_ok or rel_resolved is None:
                return {
                    "ok": False,
                    "enabled": False,
                    "source": str(config_path),
                    "config_path": None,
                    "schema_version": 1,
                    "hooks": [],
                    "errors": [f"{config_path}: hooks config rejected ({rel_reason})"],
                    "warnings": [],
                }
            resolved = rel_resolved
        else:
            try:
                rel_parts = raw_cfg_path.relative_to(root).parts
            except ValueError:
                root_unres = Path(repo_root).expanduser()
                try:
                    rel_parts = raw_cfg_path.relative_to(root_unres).parts
                except ValueError:
                    try:
                        resolved_abs = raw_cfg_path.resolve()
                        rel_parts = resolved_abs.relative_to(root).parts
                    except (OSError, ValueError):
                        return {
                            "ok": False,
                            "enabled": False,
                            "source": str(raw_cfg_path),
                            "config_path": None,
                            "schema_version": 1,
                            "hooks": [],
                            "errors": [f"{raw_cfg_path}: hooks config escapes repo root"],
                            "warnings": [],
                        }
                    cur_check = raw_cfg_path
                    while cur_check != cur_check.parent:
                        if cur_check.is_symlink():
                            return {
                                "ok": False,
                                "enabled": False,
                                "source": str(raw_cfg_path),
                                "config_path": None,
                                "schema_version": 1,
                                "hooks": [],
                                "errors": [f"{raw_cfg_path}: hooks config rejected (symlink_rejected)"],
                                "warnings": [],
                            }
                        if cur_check.resolve() == root:
                            break
                        cur_check = cur_check.parent
            rel_ok, rel_reason, rel_resolved = _check_contained_rel_path(
                root,
                "/".join(rel_parts),
                require_exists=False,
                require_file=False,
            )
            if not rel_ok or rel_resolved is None:
                return {
                    "ok": False,
                    "enabled": False,
                    "source": str(raw_cfg_path),
                    "config_path": None,
                    "schema_version": 1,
                    "hooks": [],
                    "errors": [f"{raw_cfg_path}: hooks config rejected ({rel_reason})"],
                    "warnings": [],
                }
            resolved = rel_resolved
        if not resolved.exists():
            return {
                "ok": True,
                "enabled": False,
                "source": "none",
                "config_path": None,
                "schema_version": 1,
                "hooks": [],
                "errors": [],
                "warnings": [],
            }
        source_label = resolved.relative_to(root).as_posix()
        cfg_file = resolved
    else:
        cfg_file, source_label = resolve_hooks_config_path(root)
        if cfg_file is None:
            if source_label == "none":
                return {
                    "ok": True,
                    "enabled": False,
                    "source": "none",
                    "config_path": None,
                    "schema_version": 1,
                    "hooks": [],
                    "errors": [],
                    "warnings": [],
                }
            return {
                "ok": False,
                "enabled": False,
                "source": source_label,
                "config_path": None,
                "schema_version": 1,
                "hooks": [],
                "errors": [f"hooks config rejected ({source_label})"],
                "warnings": [],
            }

    try:
        st = cfg_file.stat()
    except OSError as exc:
        return {
            "ok": False,
            "enabled": False,
            "source": source_label,
            "config_path": str(cfg_file),
            "schema_version": 1,
            "hooks": [],
            "errors": [f"{source_label}: unreadable hooks config ({exc})"],
            "warnings": [],
        }
    if st.st_size > MAX_HOOK_CONFIG_BYTES:
        return {
            "ok": False,
            "enabled": False,
            "source": source_label,
            "config_path": str(cfg_file),
            "schema_version": 1,
            "hooks": [],
            "errors": [f"{source_label}: exceeds max size ({MAX_HOOK_CONFIG_BYTES} bytes)"],
            "warnings": [],
        }

    try:
        raw_text = _spi_read_text(cfg_file, repo_root=root, max_bytes=MAX_HOOK_CONFIG_BYTES)
        loaded = _yaml_safe_load(raw_text)
    except Exception as exc:
        return {
            "ok": False,
            "enabled": False,
            "source": source_label,
            "config_path": str(cfg_file),
            "schema_version": 1,
            "hooks": [],
            "errors": [f"{source_label}: YAML parse error ({type(exc).__name__}: {exc})"],
            "warnings": [],
        }

    validated = validate_hooks_config(loaded, root, source=source_label)
    validated["config_path"] = str(cfg_file)
    return validated


def _payload_is_private(payload: Mapping[str, Any] | None) -> tuple[bool, str]:
    """Detect whether a hook event payload carries private content under PRIV-06."""
    if not isinstance(payload, Mapping):
        return (False, "public")
    if payload.get("is_private") is True or payload.get("private") is True:
        return (True, "payload_private_flag")
    for key in ("visibility", "scope_id", "scope"):
        raw = payload.get(key)
        if raw is not None and str(raw).strip() and _is_private_vis(str(raw).strip().lower()):
            return (True, f"payload_{key}_{str(raw).strip().lower()}")
    raw_tags = payload.get("tags")
    if isinstance(raw_tags, (list, tuple, set)):
        norm_tags = {str(t).strip().lower() for t in raw_tags if t is not None}
        if norm_tags & {"private", "local_private", "confidential", "moderation", "pii", "founder"}:
            return (True, "payload_private_tag")
    for key in ("path", "file", "rel_path", "card_path"):
        val = payload.get(key)
        if isinstance(val, str) and _PRIVATE_PATH_MARKER_RE.search(val.replace("\\", "/")):
            return (True, f"payload_private_path_{key}")
    return (False, "public")


def _redact_string_for_webhook(value: str) -> str:
    """Redact private path markers, secret tokens, and PII from a string value."""
    if _PRIVATE_PATH_MARKER_RE.search(value.replace("\\", "/")):
        return "[REDACTED_PRIVATE_PATH]"
    if _cns_secret_patterns is not None and hasattr(_cns_secret_patterns, "redact_secrets"):
        try:
            return str(_cns_secret_patterns.redact_secrets(value))
        except Exception:
            return "[REDACTED]"
    return value


def _redact_value_for_webhook(value: Any, *, depth: int = 0) -> Any:
    """Recursively redact secrets/PII/private paths in nested dicts, lists, and strings."""
    if depth > 6:
        return "[REDACTED_DEPTH]"
    if isinstance(value, Mapping):
        return _redact_payload_for_webhook(value, depth=depth)
    if isinstance(value, (list, tuple)):
        return [
            _redact_value_for_webhook(item, depth=depth + 1)
            for item in value[:50]
        ]
    if isinstance(value, str):
        return _redact_string_for_webhook(value)
    return value


def _redact_payload_for_webhook(
    payload: Mapping[str, Any] | None,
    *,
    depth: int = 0,
) -> dict[str, Any]:
    """Recursively strip secrets/PII keys and value patterns from outbound webhook payloads (PRIV-06)."""
    if not isinstance(payload, Mapping) or depth > 6:
        return {}
    out: dict[str, Any] = {}
    for k, v in payload.items():
        ks = str(k)
        if _SENSITIVE_PAYLOAD_KEY_RE.search(ks):
            out[ks] = "[REDACTED]"
            continue
        out[ks] = _redact_value_for_webhook(v, depth=depth + 1)
    return out


def _check_priv06_for_hook(
    hook: Mapping[str, Any],
    payload: Mapping[str, Any] | None,
    *,
    posture: str,
) -> tuple[bool, str]:
    kind = str(hook.get("kind") or "").strip().lower()
    hook_vis = str(hook.get("visibility") or "public").strip().lower()
    is_priv_payload, priv_reason = _payload_is_private(payload)
    if kind == "webhook":
        if is_priv_payload:
            return (False, f"priv06_private_payload_to_webhook:{priv_reason}")
        if _is_private_vis(hook_vis):
            return (False, "priv06_private_webhook_target")
    if posture in _PUBLIC_POSTURES and kind == "local_script" and _is_private_vis(hook_vis):
        return (False, "priv06_private_hook_in_public_repo")
    return (True, "ok")


def _check_action_policy_for_hook(
    repo_root: Path,
    hook: Mapping[str, Any],
    *,
    actor: str,
    payload: Mapping[str, Any] | None,
    approval_token: str | None = None,
) -> tuple[bool, str]:
    if _cns_action_policy is None or not hasattr(_cns_action_policy, "evaluate_action_policy"):
        return (True, "policy_unavailable_default_allow")
    kind = str(hook.get("kind") or "").strip().lower()
    tool_name = f"hooks.{kind}"
    target = str(hook.get("script") or hook.get("target_id") or hook.get("id") or "")
    scope_id = str(hook.get("visibility") or "repo_private")
    try:
        res = _cns_action_policy.evaluate_action_policy(
            repo_root,
            actor=actor or "cns-hooks",
            profile="hooks",
            tool=tool_name,
            effect_class="write",
            target_resource=target,
            scope_id=scope_id,
            args={"event": hook.get("event"), "hook_id": hook.get("id"), "kind": kind},
            approval_token=approval_token,
            consume_approval=False,
        )
        return (bool(res.get("allowed", False)), str(res.get("verdict") or "unknown"))
    except Exception:
        return (False, "action_policy_error_fail_closed")


def _build_safe_child_env(root: Path, *, event: str, hook_id: str, next_depth: int) -> dict[str, str]:
    env: dict[str, str] = {}
    for key in _SAFE_CHILD_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env[HOOK_DEPTH_ENV_VAR] = str(next_depth)
    env["CNS_HOOK_EVENT"] = event
    env["CNS_HOOK_ID"] = hook_id
    env["CNS_REPO_ROOT"] = str(root)
    return env


def _execute_local_script(
    root: Path,
    hook: Mapping[str, Any],
    *,
    event: str,
    payload: Mapping[str, Any],
    next_depth: int,
    dry_run: bool,
) -> dict[str, Any]:
    raw_script = str(hook.get("script") or "")
    ok_s, s_reason, resolved = _check_contained_rel_path(
        root,
        raw_script,
        require_exists=True,
        require_file=True,
    )
    if not ok_s or resolved is None:
        return {
            "ok": False,
            "status": "blocked",
            "reason": f"script_containment_failed:{s_reason}",
        }

    raw_args = list(hook.get("args") or [])
    subst_map = {
        "{event}": event,
        "{hook_id}": str(hook.get("id") or ""),
        "{repo_root}": str(root),
    }
    args: list[str] = []
    for a in raw_args:
        val = str(a)
        for token, repl in subst_map.items():
            if token in val:
                val = val.replace(token, repl)
        args.append(val)

    if resolved.suffix.lower() == ".py":
        argv = [sys.executable, str(resolved), *args]
    else:
        if not os.access(resolved, os.X_OK):
            return {
                "ok": False,
                "status": "error",
                "reason": "script_not_executable",
            }
        argv = [str(resolved), *args]

    timeout_s = _clamp_timeout(hook.get("timeout_seconds"))
    if dry_run:
        return {
            "ok": True,
            "status": "dry_run",
            "argv": argv,
            "timeout_seconds": timeout_s,
            "next_depth": next_depth,
        }

    stdin_bytes = json.dumps(
        {
            "event": event,
            "hook_id": str(hook.get("id") or ""),
            "depth": next_depth,
            "payload": dict(payload),
        },
        sort_keys=True,
        default=str,
    ).encode("utf-8")

    try:
        proc = subprocess.run(
            argv,
            input=stdin_bytes,
            capture_output=True,
            cwd=str(root),
            env=_build_safe_child_env(root, event=event, hook_id=str(hook.get("id") or ""), next_depth=next_depth),
            shell=False,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "status": "timeout",
            "reason": f"timed_out_after_{timeout_s}s",
            "timeout_seconds": timeout_s,
        }
    except OSError as exc:
        return {
            "ok": False,
            "status": "error",
            "reason": f"os_error:{type(exc).__name__}",
        }

    stdout_txt = (proc.stdout or b"")[:MAX_HOOK_OUTPUT_BYTES].decode("utf-8", errors="replace")
    stderr_txt = (proc.stderr or b"")[:MAX_HOOK_OUTPUT_BYTES].decode("utf-8", errors="replace")
    return {
        "ok": proc.returncode == 0,
        "status": "executed" if proc.returncode == 0 else "failed",
        "returncode": proc.returncode,
        "stdout": stdout_txt,
        "stderr": stderr_txt,
        "timeout_seconds": timeout_s,
    }


def dispatch_repo_hook(
    repo_root: Path | str,
    event: str,
    payload: Mapping[str, Any] | None = None,
    *,
    dry_run: bool = False,
    depth: int | None = None,
    hook_id: str | None = None,
    actor: str = "cns-hooks",
    repo_trusted: bool | None = None,
    multi_user: bool | None = None,
    forced_readonly: bool | None = None,
    kill_switch_active: bool | None = None,
    approval_token: str | None = None,
    config_path: Path | str | None = None,
    webhook_opener: Any = None,
) -> dict[str, Any]:
    """Evaluate and dispatch declarative repo hooks matching ``event``.

    Zero-overhead no-op when no ``cns/cns_hooks.yaml`` / ``.cns/hooks.yaml``
    exists. Always runs ``evaluate_declarative_hook_gate`` fail-closed before
    invoking any target.
    """
    root = Path(repo_root).expanduser().resolve()
    clean_event = str(event or "").strip()
    eff_payload: dict[str, Any] = dict(payload) if isinstance(payload, Mapping) else {}
    event_known = clean_event in HOOK_EVENT_SET
    eff_depth, depth_ok = _resolve_effective_depth(depth)
    eff_kill = bool(kill_switch_active) if kill_switch_active is not None else _is_kill_switch_active(root)
    trust_info = _evaluate_repo_trust_and_mode(
        root,
        repo_trusted=repo_trusted,
        multi_user=multi_user,
        forced_readonly=forced_readonly,
    )

    cfg = load_hooks_config(root, config_path=config_path)
    if not cfg["ok"]:
        return {
            "ok": False,
            "event": clean_event,
            "event_known": event_known,
            "source": cfg["source"],
            "config_path": cfg["config_path"],
            "dry_run": bool(dry_run),
            "depth": eff_depth,
            "kill_switch_active": eff_kill,
            "forced_readonly": trust_info["forced_readonly"],
            "repo_trusted": trust_info["repo_trusted"],
            "matched": 0,
            "dispatched": 0,
            "blocked": 0,
            "errors": list(cfg["errors"]),
            "results": [],
        }

    if not cfg["enabled"] or not cfg["hooks"]:
        return {
            "ok": event_known,
            "event": clean_event,
            "event_known": event_known,
            "source": cfg["source"],
            "config_path": cfg["config_path"],
            "dry_run": bool(dry_run),
            "depth": eff_depth,
            "kill_switch_active": eff_kill,
            "forced_readonly": trust_info["forced_readonly"],
            "repo_trusted": trust_info["repo_trusted"],
            "matched": 0,
            "dispatched": 0,
            "blocked": 0,
            "errors": [] if event_known else [f"unknown hook event {clean_event!r}"],
            "results": [],
        }

    if not event_known:
        allowed, decision, reason = evaluate_declarative_hook_gate(
            event_known=False,
            target_kind="",
            action_policy_allows=False,
            priv06_allows=False,
            kill_switch_active=eff_kill,
            forced_readonly=trust_info["forced_readonly"],
            repo_trusted=trust_info["repo_trusted"],
            depth_within_limit=depth_ok,
        )
        return {
            "ok": False,
            "event": clean_event,
            "event_known": False,
            "source": cfg["source"],
            "config_path": cfg["config_path"],
            "dry_run": bool(dry_run),
            "depth": eff_depth,
            "kill_switch_active": eff_kill,
            "forced_readonly": trust_info["forced_readonly"],
            "repo_trusted": trust_info["repo_trusted"],
            "matched": 0,
            "dispatched": 0,
            "blocked": 1,
            "errors": [reason],
            "results": [
                {
                    "hook_id": None,
                    "event": clean_event,
                    "kind": None,
                    "allowed": allowed,
                    "decision": decision,
                    "reason_code": reason,
                    "ok": False,
                    "status": "blocked",
                }
            ],
        }

    matched = [
        h for h in cfg["hooks"]
        if h["enabled"]
        and h["event"] == clean_event
        and (hook_id is None or h["id"] == hook_id)
    ]

    results: list[dict[str, Any]] = []
    dispatched = 0
    blocked = 0
    all_ok = True

    for hook in matched:
        kind = str(hook["kind"])
        priv_ok, priv_detail = _check_priv06_for_hook(
            hook,
            eff_payload,
            posture=trust_info["posture"],
        )
        pol_ok, pol_detail = _check_action_policy_for_hook(
            root,
            hook,
            actor=actor,
            payload=eff_payload,
            approval_token=approval_token,
        )
        allowed, decision, reason_code = evaluate_declarative_hook_gate(
            event_known=event_known,
            target_kind=kind,
            action_policy_allows=pol_ok,
            priv06_allows=priv_ok,
            kill_switch_active=eff_kill,
            forced_readonly=trust_info["forced_readonly"],
            repo_trusted=trust_info["repo_trusted"],
            depth_within_limit=depth_ok,
        )
        row: dict[str, Any] = {
            "hook_id": hook["id"],
            "event": clean_event,
            "kind": kind,
            "allowed": allowed,
            "decision": decision,
            "reason_code": reason_code,
            "priv06_detail": priv_detail,
            "policy_detail": pol_detail,
        }
        if not allowed:
            row["ok"] = False
            row["status"] = "blocked"
            blocked += 1
            all_ok = False
            results.append(row)
            continue

        if kind == "local_script":
            exec_res = _execute_local_script(
                root,
                hook,
                event=clean_event,
                payload=eff_payload,
                next_depth=eff_depth + 1,
                dry_run=dry_run,
            )
            row.update(exec_res)
            if exec_res.get("ok"):
                dispatched += 1
            else:
                all_ok = False
                if exec_res.get("status") == "blocked":
                    blocked += 1

        elif kind == "reflex":
            if _cns_reflex is None or not hasattr(_cns_reflex, "reflex_tick"):
                row.update({"ok": False, "status": "unavailable", "reason": "cns_reflex_unavailable"})
                all_ok = False
            else:
                try:
                    is_priv_ev, _priv_ev_reason = _payload_is_private(eff_payload)
                    rf_event: dict[str, Any] = {
                        "type": clean_event,
                        "payload": dict(eff_payload),
                        "hook_id": hook["id"],
                    }
                    epic_val = eff_payload.get("epic_id")
                    if epic_val is None or not str(epic_val).strip():
                        epic_val = eff_payload.get("epic")
                    if epic_val is not None and str(epic_val).strip():
                        rf_event["epic_id"] = str(epic_val).strip()
                    for _lift_k in ("card_id", "visibility", "card_path"):
                        _lv = eff_payload.get(_lift_k)
                        if _lv is not None and str(_lv).strip():
                            rf_event[_lift_k] = str(_lv).strip()
                    if is_priv_ev:
                        rf_event["private"] = True
                    hook_vis = str(hook.get("visibility") or "public").strip().lower()
                    eff_exclude_private = bool(
                        hook.get("exclude_private") is True
                        or trust_info["posture"] in _PUBLIC_POSTURES
                        or (not _is_private_vis(hook_vis) and is_priv_ev)
                    )
                    rf_res = _cns_reflex.reflex_tick(
                        root,
                        events=[rf_event],
                        dry_run=bool(dry_run or hook.get("reflex_dry_run", False)),
                        exclude_private=eff_exclude_private,
                        kill_switch_active=eff_kill,
                        trust_tier="trusted_owner" if trust_info["repo_trusted"] else "untrusted",
                    )
                    row.update({
                        "ok": True,
                        "status": "dry_run" if dry_run else "delegated",
                        "reflex_result": rf_res,
                    })
                    dispatched += 1
                except Exception as exc:
                    row.update({"ok": False, "status": "error", "reason": f"{type(exc).__name__}: {exc}"[:200]})
                    all_ok = False

        elif kind == "webhook":
            if _cns_webhooks is None or not hasattr(_cns_webhooks, "dispatch_event"):
                row.update({"ok": False, "status": "unavailable", "reason": "cns_webhooks_unavailable"})
                all_ok = False
            else:
                safe_payload = _redact_payload_for_webhook(eff_payload)
                safe_payload["hook_event"] = clean_event
                safe_payload["hook_id"] = hook["id"]
                wh_event = str(hook.get("event_override") or EVENT_TO_WEBHOOK_EVENT[clean_event])
                try:
                    wh_res = _cns_webhooks.dispatch_event(
                        root,
                        wh_event,
                        payload=safe_payload,
                        target_id=hook.get("target_id"),
                        dry_run=bool(dry_run),
                        raise_on_error=False,
                        opener=webhook_opener,
                    )
                    row.update({
                        "ok": bool(wh_res.get("ok", False)),
                        "status": "dry_run" if dry_run else ("delegated" if wh_res.get("ok") else "failed"),
                        "webhook_event": wh_event,
                        "webhook_result": wh_res,
                    })
                    if row["ok"]:
                        dispatched += 1
                    else:
                        all_ok = False
                except Exception as exc:
                    row.update({"ok": False, "status": "error", "reason": f"{type(exc).__name__}: {exc}"[:200]})
                    all_ok = False

        results.append(row)

    return {
        "ok": all_ok,
        "event": clean_event,
        "event_known": True,
        "source": cfg["source"],
        "config_path": cfg["config_path"],
        "dry_run": bool(dry_run),
        "depth": eff_depth,
        "kill_switch_active": eff_kill,
        "forced_readonly": trust_info["forced_readonly"],
        "repo_trusted": trust_info["repo_trusted"],
        "matched": len(matched),
        "dispatched": dispatched,
        "blocked": blocked,
        "errors": [],
        "results": results,
    }


def audit_rules_and_hooks(repo_root: Path | str) -> dict[str, Any]:
    """Read-only health audit of ``.cns/rules/*.md`` and ``cns_hooks.yaml`` for ``cns doctor``."""
    root = Path(repo_root).expanduser().resolve()
    rules_disc = discover_repo_local_rules(root, viewer_visibility="local_private")
    hooks_cfg = load_hooks_config(root)
    findings: list[dict[str, Any]] = []

    for rej in rules_disc.get("rejected") or []:
        findings.append({
            "code": "DOC-02",
            "category": "repo_local_rules",
            "severity": "error" if "escape" in rej["reason"] else "warning",
            "path": rej["rel_path"],
            "summary": f"Repo-local rule rejected during discovery ({rej['reason']}).",
            "recommendation": (
                "Keep all `.cns/rules/*.md` files as regular non-symlink Markdown files "
                f"inside the repository (<= {MAX_RULE_FILE_BYTES // 1024} KiB)."
            ),
            "auto_fixable": False,
        })

    for rule in rules_disc.get("rules") or []:
        if rule.get("front_matter_error"):
            findings.append({
                "code": "DOC-02",
                "category": "repo_local_rules",
                "severity": "warning",
                "path": rule["rel_path"],
                "summary": f"Invalid YAML front-matter in repo-local rule ({rule['front_matter_error']}).",
                "recommendation": "Fix the leading `---` YAML front-matter block (`scope`, `applies_to`, `visibility`, `trigger`).",
                "auto_fixable": False,
            })
        if rule.get("trigger") == "invalid":
            findings.append({
                "code": "DOC-02",
                "category": "repo_local_rules",
                "severity": "warning",
                "path": rule["rel_path"],
                "summary": "Repo-local rule specifies an unrecognized `trigger` value.",
                "recommendation": f"Use one of: {', '.join(sorted(VALID_RULE_TRIGGERS))}.",
                "auto_fixable": False,
            })
        if not rule.get("priv06_ok", True):
            findings.append({
                "code": "DOC-02",
                "category": "repo_local_rules",
                "severity": "warning",
                "path": rule["rel_path"],
                "summary": f"Repo-local rule violates PRIV-06 posture check ({rule.get('priv06_reason')}).",
                "recommendation": (
                    "Move private rules to gitignored `.cns-local/` storage or mark the rule "
                    "`visibility: public` with zero private paths."
                ),
                "auto_fixable": False,
            })

    if rules_disc.get("rules") and rules_disc.get("read_only"):
        findings.append({
            "code": "DOC-02",
            "category": "repo_local_rules",
            "severity": "info",
            "path": REPO_LOCAL_RULES_REL_DIR,
            "summary": f"Repo-local rules loaded in read-only mode ({rules_disc.get('trust_reason')}).",
            "recommendation": "Untrusted or multi-user repositories keep `.cns/rules/*.md` read-only by default.",
            "auto_fixable": False,
        })

    for err in hooks_cfg.get("errors") or []:
        findings.append({
            "code": "DOC-17",
            "category": "declarative_hooks",
            "severity": "error",
            "path": str(hooks_cfg.get("source") or "cns/cns_hooks.yaml"),
            "summary": str(err),
            "recommendation": "Fix `cns/cns_hooks.yaml` (or `.cns/hooks.yaml`) and run `cns hooks validate`.",
            "auto_fixable": False,
        })
    for warn in hooks_cfg.get("warnings") or []:
        findings.append({
            "code": "DOC-17",
            "category": "declarative_hooks",
            "severity": "warning",
            "path": str(hooks_cfg.get("source") or "cns/cns_hooks.yaml"),
            "summary": str(warn),
            "recommendation": "Review the warning and re-run `cns hooks validate`.",
            "auto_fixable": False,
        })

    return {
        "ok": all(f["severity"] != "error" for f in findings),
        "rules_count": len(rules_disc.get("rules") or []),
        "rules_rejected_count": len(rules_disc.get("rejected") or []),
        "rules_read_only": bool(rules_disc.get("read_only", False)),
        "hooks_source": hooks_cfg.get("source"),
        "hooks_enabled": bool(hooks_cfg.get("enabled", False)),
        "hooks_count": len(hooks_cfg.get("hooks") or []),
        "findings": findings,
    }


def _parse_payload_arg(raw: str | None) -> tuple[dict[str, Any] | None, str | None]:
    if raw is None or not str(raw).strip():
        return ({}, None)
    try:
        loaded = json.loads(str(raw))
    except json.JSONDecodeError as exc:
        return (None, f"Invalid --payload JSON: {exc}")
    if not isinstance(loaded, dict):
        return (None, "--payload must be a JSON object")
    return (loaded, None)


def cmd_hooks(args: Any) -> int:
    """CLI handler for ``cns hooks list|validate|test|run``."""
    action = str(getattr(args, "hooks_action", None) or getattr(args, "action", None) or "list").strip().lower()
    repo_raw = getattr(args, "repo", None) or "."
    repo_root = Path(repo_raw).expanduser().resolve()
    as_json = bool(getattr(args, "json", False))
    config_path = getattr(args, "config", None)

    if action == "list":
        cfg = load_hooks_config(repo_root, config_path=config_path)
        if as_json:
            print(json.dumps(cfg, indent=2, sort_keys=True))
        else:
            if not cfg["hooks"]:
                print(f"No declarative hooks configured (source: {cfg['source']}).")
            else:
                print(f"Declarative hooks ({cfg['source']}, enabled={cfg['enabled']}):")
                for h in cfg["hooks"]:
                    status = "on" if h["enabled"] else "off"
                    print(f"  - {h['id']} [{status}] {h['event']} -> {h['kind']} (vis={h['visibility']}, timeout={h['timeout_seconds']}s)")
            for err in cfg["errors"]:
                print(f"  [ERROR] {err}", file=sys.stderr)
        return 0 if cfg["ok"] else 1

    if action == "validate":
        cfg = load_hooks_config(repo_root, config_path=config_path)
        if as_json:
            print(json.dumps(cfg, indent=2, sort_keys=True))
        else:
            if cfg["ok"]:
                print(f"OK: {len(cfg['hooks'])} hook(s) valid (source: {cfg['source']}).")
            else:
                print(f"INVALID: {len(cfg['errors'])} error(s) in {cfg['source']}.", file=sys.stderr)
                for err in cfg["errors"]:
                    print(f"  [ERROR] {err}", file=sys.stderr)
            for warn in cfg["warnings"]:
                print(f"  [WARN] {warn}", file=sys.stderr)
        return 0 if cfg["ok"] else 1

    if action in ("test", "run"):
        event = str(getattr(args, "event", None) or "").strip()
        if not event:
            err = {"ok": False, "error": f"--event is required for `cns hooks {action}` (one of {', '.join(HOOK_EVENTS)})"}
            if as_json:
                print(json.dumps(err, indent=2))
            else:
                print(err["error"], file=sys.stderr)
            return 1
        payload, p_err = _parse_payload_arg(getattr(args, "payload", None))
        if p_err is not None or payload is None:
            if as_json:
                print(json.dumps({"ok": False, "error": p_err}, indent=2))
            else:
                print(p_err, file=sys.stderr)
            return 1
        # `test` is strictly dry-run by default; `run` executes unless --dry-run is set.
        eff_dry_run = True if action == "test" else bool(getattr(args, "dry_run", False))
        hook_id = getattr(args, "hook_id", None)
        res = dispatch_repo_hook(
            repo_root,
            event,
            payload,
            dry_run=eff_dry_run,
            hook_id=str(hook_id).strip() if hook_id else None,
            config_path=config_path,
        )
        if as_json:
            print(json.dumps(res, indent=2, sort_keys=True, default=str))
        else:
            mode_lbl = "DRY-RUN" if eff_dry_run else "RUN"
            print(
                f"Hooks [{mode_lbl}] event={res['event']}: "
                f"matched={res['matched']}, dispatched={res['dispatched']}, blocked={res['blocked']}"
            )
            for r in res["results"]:
                print(f"  - {r.get('hook_id')}: {r.get('status')} ({r.get('reason_code')})")
            for err in res.get("errors") or []:
                print(f"  [ERROR] {err}", file=sys.stderr)
        return 0 if res["ok"] else 1

    msg = f"Unknown hooks action {action!r}; expected one of: list, validate, test, run"
    if as_json:
        print(json.dumps({"ok": False, "error": msg}, indent=2))
    else:
        print(msg, file=sys.stderr)
    return 1


__all__ = [
    "DEFAULT_HOOK_TIMEOUT_SECONDS",
    "EVENT_TO_WEBHOOK_EVENT",
    "FORBIDDEN_HOOK_KEYS",
    "HOOK_CONFIG_CANDIDATES",
    "HOOK_DEPTH_ENV_VAR",
    "HOOK_EVENTS",
    "HOOK_EVENT_SET",
    "HOOK_GATE_DECISIONS",
    "HOOK_GATE_REASON_CODES",
    "HOOK_TARGET_KINDS",
    "HOOK_TARGET_KIND_SET",
    "MAX_HOOK_CONFIG_BYTES",
    "MAX_HOOK_DEPTH",
    "MAX_HOOK_TIMEOUT_SECONDS",
    "MAX_RULE_FILE_BYTES",
    "MIN_HOOK_TIMEOUT_SECONDS",
    "REPO_LOCAL_RULES_REL_DIR",
    "VALID_RULE_TRIGGERS",
    "audit_rules_and_hooks",
    "cmd_hooks",
    "discover_repo_local_rules",
    "dispatch_repo_hook",
    "evaluate_declarative_hook_gate",
    "list_safe_rule_paths",
    "load_hooks_config",
    "parse_rule_front_matter",
    "resolve_hooks_config_path",
    "validate_hooks_config",
]
