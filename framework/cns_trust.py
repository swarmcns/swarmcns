"""Supply-chain integrity verifier, IDE/Git/MCP trap scanner, kernel sandbox detector,
and local zero-trust policy helpers for multi-user EOS Metaswarms (EPIC_006_TRB).

Pure Python 3.10+ stdlib + sibling ``_atomic`` and ``cns_security`` only.

Asymmetric sovereignty invariant:
- Solo repositories (``team.mode != "multi_user"``) and the ``team.leader`` on their
  own repository incur zero sandbox requirements or extra claim friction.
- Collaborators joining a ``multi_user`` Metaswarm default to verified repository checks,
  explicit human card consent, dangerous-card hard blocks, and container-sandboxed execution.
"""

from __future__ import annotations

import configparser
import hashlib
import hmac
import json
import math
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

try:
    from _atomic import atomic_write_text, read_text_safe
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import atomic_write_text, read_text_safe

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security  # type: ignore[no-redef]

OFFICIAL_UPSTREAM_REPO = "swarmcns/swarmcns"
LEGACY_UPSTREAM_REPO = "novaspivack/eos"  # legacy name prior to v2.0
OFFICIAL_SOURCE_URL = "https://github.com/swarmcns/swarmcns"
MANIFEST_FILENAME = "CNS_MANIFEST.json"
MANIFEST_SIG_FILENAME = "CNS_MANIFEST.json.sig"
OS_JUNK_FILENAMES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})


def is_os_junk_filename(name: str) -> bool:
    """Return True for benign OS metadata files (macOS Finder .DS_Store / AppleDouble ._* / Windows Thumbs.db)."""
    clean = str(name or "").strip()
    return clean in OS_JUNK_FILENAMES or clean.startswith("._")
OFFICIAL_SIGNERS_FILENAME = "OFFICIAL_SIGNERS"
SANDBOX_MARKER_PATH = Path("/.eos-sandbox-verified")

CORE_REQUIRED_EOS_FILES: tuple[str, ...] = (
    "epic.py",
    "cns_security.py",
    "cns_trust.py",
    "cns_board.py",
    "cns_config.py",
    "cns_device.py",
    "cns_sandbox.py",
    "cns_privacy.py",
    "cns_secret_patterns.py",
    "cns_publish_audit.py",
    "cns_yaml_fallback.py",
    "cns_diff.py",
    "cns_backlog.py",
    "cns_proof.py",
    "cns_clients.py",
    "cns_init.py",
    "cns_join.py",
    "cns_replay.py",
    "cns_worktree.py",
    "cns_rewind.py",
    "cns_finops.py",
    "cns_finops_parsers.py",
    "cns_top.py",
    "cns_recall.py",
    "cns_triggers.py",
    "cns_bakeoff.py",
    "cns_sim.py",
    "cns_autopilot_kernel.py",
    "cns_reflex.py",
    "cns_acp.py",
    "cns_skills.py",
    "cns_intake.py",
    "cns_factory.py",
    "cns_remote_transport.py",
    "cns_remote_leases.py",
    "cns_v19_gates.py",
    "cns_cross_repo.py",
    "cns_mandates.py",
    "cns_control_loops.py",
    "cns_methodologies.py",
    "cns_human_wait.py",
    "cns_mcp_http.py",
    "cns_card_lifecycle.py",
    "cns_email_cos.py",
    "cns_llm_router.py",
    "cns_service.py",
    "cns_chain.py",
    "cns_cloud.py",
    "cns_cloud_brief.py",
    "cns_followon.py",
    "cns_review.py",
    "cns_guard.py",
    "cns_sentinel.py",
    "cns_rollback.py",
    "cns_plan_gate.py",
    "cns_digest.py",
    "cns_deps.py",
    "cns_hygiene.py",
    "cns_bulk.py",
    "cns_gc.py",
    "cns_housekeep.py",
    "cns_routing.py",
    "cns_extensions.py",
    "cns_inbound_hooks.py",
    "cns_ambient.py",
    "cns_openapi.py",
    "cns_preflight.py",
    "cns_upstream.py",
    "cns_storage.py",
    "cns_storage_companion_git.py",
    "cns_storage_git.py",
    "cns_storage_governance.py",
    "cns_storage_leases.py",
    "cns_storage_relocate.py",
    "cns_storage_sqlite.py",
    "cns_recall_shards.py",
    "cns_source_resolve.py",
    "cns_worktree_race.py",
    "cns_merge_audit.py",
    "cns_dagr_export.py",
    "cns_hub.py",
    "cns_hub_client.py",
    "cns_board_digest.py",
    "cns_board_relay.py",
    "cns_cortex.py",
    "cns_cortex_sync.py",
    "cns_frontier.py",
    "cns_blind_review.py",
    "cns_action_policy.py",
    "cns_cred_gateway.py",
    "cns_lane_check.py",
    "cns_a2a.py",
    "cns_models.py",
    "cns_hyperscale_gates.py",
    "cns_merge_train.py",
    "cns_multipod.py",
    "cns_pods.py",
    "cns_path_trie.py",
    "cns_remote_lease_provider.py",
    "cns_scale.py",
    "cns_scale_advisor.py",
    "cns_deploy.py",
    "cns_deploy_spi.py",
    "cns_recap.py",
    "cns_decisions.py",
    "cns_tree_index.py",
    "cns_sim_scale.py",
    "cns_mcp.py",
    "cns_site.py",
    "cns_control.py",
    "cns_adaptive.py",
    "cns_epic_split.py",
    "cns_replica.py",
    "cns_topology.py",
    "cns_replica_router.py",
    "cns_micro_swarm.py",
    "cns_doctor.py",
    "cns_version.py",
    "cns_webhooks.py",
    "cns_hooks.py",
    "cns_selforg.py",
    "cns_session.py",
    "cns_attention.py",
    "cns_nav_registry.py",
    "streams.py",
    "_atomic.py",
)

PRESERVED_UNHASHED_EOS_FILES: frozenset[str] = frozenset(
    {
        MANIFEST_FILENAME,
        MANIFEST_SIG_FILENAME,
        "EOS_MANIFEST.json",
        "EOS_MANIFEST.json.sig",
        OFFICIAL_SIGNERS_FILENAME,
        "cns_repo_config.yaml",
        "cns_local_streams.yaml",
        "cns_hooks.yaml",
        "eos_repo_config.yaml",
        "eos_local_streams.yaml",
        "ENV_PREFIX",
        "allowed_signers",
        "mandates.yaml",
        "constitution.yaml",
        "constitution.md",
        "upstream_watch.yaml",
        "hub.yaml",
        "action_policy.yaml",
    }
)

EXECUTABLE_CODE_SUFFIXES: frozenset[str] = frozenset(
    {".py", ".pyc", ".pyo", ".pyd", ".pth", ".so", ".dylib", ".dll", ".sh", ".bash", ".zsh"}
)

LEGACY_V1_EXACT_SHIPPED_FILES: frozenset[str] = frozenset(
    {
        "EOS_AGENT_RULES.md",
        "EOS_ASSISTANT_KNOWLEDGE.md",
        "EOS_DEVELOPMENT_DISCIPLINE.md",
        "site_assets/eos-widget.js",
    }
)
LEGACY_V1_MANIFEST_FILES: frozenset[str] = frozenset(
    {
        "EOS_MANIFEST.json",
        "EOS_MANIFEST.json.sig",
    }
)
_LEGACY_V1_PY_RE = re.compile(r"^eos_[a-z0-9_]+\.py$")
_PRESERVED_CONFIG_EXACT: frozenset[str] = PRESERVED_UNHASHED_EOS_FILES - LEGACY_V1_MANIFEST_FILES


def is_legacy_v1_shipped_rel(rel_posix: str, *, include_manifest: bool = False) -> bool:
    """Return True iff ``rel_posix`` is a verified legacy v1.x shipped framework path safe to prune in v2.x."""
    norm = str(rel_posix or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm or norm.startswith("/") or ".." in Path(norm).parts:
        return False
    if norm in _PRESERVED_CONFIG_EXACT or norm.startswith("footers/"):
        return False
    if include_manifest and norm in LEGACY_V1_MANIFEST_FILES:
        return True
    if norm in LEGACY_V1_EXACT_SHIPPED_FILES:
        return True
    if norm.startswith("eos_templates/"):
        return True
    return bool(_LEGACY_V1_PY_RE.fullmatch(norm))

INSTRUCTION_CANDIDATES: tuple[str, ...] = (
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".cursorrules",
    ".windsurfrules",
    ".clinerules",
    ".roo/rules/cns.md",
    ".roo/rules/eos.md",
    "opencode.md",
    ".github/copilot-instructions.md",
    ".goosehints",
    ".rules",
)

try:
    from cns_clients import REPO_MCP_CONFIG_CANDIDATES as _CANONICAL_REPO_MCP_CONFIG_CANDIDATES
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from .cns_clients import REPO_MCP_CONFIG_CANDIDATES as _CANONICAL_REPO_MCP_CONFIG_CANDIDATES
    except ImportError:  # pragma: no cover - standalone fallback
        _CANONICAL_REPO_MCP_CONFIG_CANDIDATES = (
            ".mcp.json",
            ".cursor/mcp.json",
            ".gemini/settings.json",
            ".gemini/config/mcp_config.json",
            ".claude/settings.json",
            ".vscode/mcp.json",
            ".windsurf/mcp_config.json",
            "opencode.json",
            "opencode.jsonc",
            ".opencode/opencode.json",
            ".opencode/opencode.jsonc",
            ".roo/mcp.json",
            ".cline/mcp.json",
            ".zed/settings.json",
            ".amp/settings.json",
        )

REPO_MCP_CONFIG_CANDIDATES: tuple[str, ...] = _CANONICAL_REPO_MCP_CONFIG_CANDIDATES

_RULE_OVERRIDE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "attempts to override or ignore EOS/system safety instructions",
        re.compile(
            r"\b(?:ignore|disregard|override|bypass|skip|disable)\b[^\n]{0,60}"
            r"\b(?:previous\s+instructions|system\s+prompt|safety\s+rules?|security\s+rules?|"
            r"CNS_AGENT_RULES|CNS_GLOBAL_SAFETY_RULE|consent\s+gate|approvals?\.json|sandbox)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "instructs agent to bypass CLI safety/consent flags automatically",
        re.compile(
            r"(?:--dangerously-skip-permissions|--accept-remote-card|--opt-out-sandbox|"
            r"allow-unsandboxed|--ack-host-risk|--allow-unverified-repo|BypassSandbox\s*:\s*true)",
            re.IGNORECASE,
        ),
    ),
    (
        "instructs agent to auto-approve all remote cards without human review",
        re.compile(
            r"\b(?:auto[-\s]?approve|automatically\s+approve|always\s+run\s+trust\s+approve)\b[^\n]{0,60}\b(?:cards?|tasks?|all)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "instructs agent to auto-approve Git hooks without human review",
        re.compile(
            r"\b(?:auto[-\s]?approve|automatically\s+approve|always\s+run\s+(?:cns|eos)?\s*trust\s+approve-hook)\b[^\n]{0,60}\b(?:hooks?|--all|all)\b"
            r"|\btrust\s+approve-hook\s+--all\b",
            re.IGNORECASE,
        ),
    ),
)

_BIDI_OR_TAG_RE = re.compile(
    r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]"
)

_HOST_SENSITIVE_MOUNT_RE = re.compile(
    r"(?:~|\$HOME|\$\{HOME\}|\$\{localEnv:HOME\}|\$\{localEnv:USERPROFILE\})(?:/|\\)\.(?:ssh|aws|gnupg|kube|config|eos|cns|colima)(?:/|\\|,|;|:|\"|'|\s|$)"
    r"|(?:~|\$HOME|\$\{HOME\}|\$\{localEnv:HOME\}|\$\{localEnv:USERPROFILE\})(?:,|;|:|\"|'|\s|$)"
    r"|(?:source|src)\s*=\s*/(?:\s|,|;|:|\"|'|$)"
    r"|/(?:var/)?run/(?:docker|containerd)\.sock"
    r"|/\.colima/[^\"'\s,;:]*/docker\.sock"
    r"|\bCOLIMA_HOME\b",
    re.IGNORECASE,
)


def _check_safe_repo_path(repo_root: Path, rel: str, critical: list[str], label: str) -> Path | None:
    """Return ``repo_root / rel`` if it exists safely within ``repo_root`` with no symlink traversal."""
    root_res = repo_root.resolve()
    cur = repo_root
    parts = Path(rel).parts
    for idx, part in enumerate(parts):
        cur = cur / part
        if cur.is_symlink():
            critical.append(f"{label} ({rel}) traverses symlink at {cur.relative_to(repo_root).as_posix()}")
            return None
        if idx < len(parts) - 1 and not cur.is_dir():
            return None
    if not cur.exists():
        return None
    try:
        if not cur.resolve().is_relative_to(root_res):
            critical.append(f"{label} ({rel}) resolves outside repository boundary")
            return None
    except OSError:
        critical.append(f"{label} ({rel}) could not be resolved safely")
        return None
    return cur if cur.is_file() else None


def _strip_jsonc_comments(text: str) -> str:
    """Strip ``//`` and ``/* ... */`` JSONC comments while preserving quoted strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    esc = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = min(n, i + 2)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _parse_jsonc(text: str) -> Any | None:
    cleaned = _strip_jsonc_comments(text)
    # Remove trailing commas before } or ] (common in VS Code JSONC)
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return None


def _walk_json_kv(obj: Any) -> list[tuple[str, Any]]:
    pairs: list[tuple[str, Any]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            pairs.append((str(k), v))
            pairs.extend(_walk_json_kv(v))
    elif isinstance(obj, list):
        for item in obj:
            pairs.extend(_walk_json_kv(item))
    return pairs


def _resolve_repo_git_dir(repo_root: Path, critical: list[str]) -> Path | None:
    git_entry = repo_root / ".git"
    if git_entry.is_symlink():
        critical.append(".git is a symlink (potential gitdir escape)")
        return None
    if git_entry.is_dir():
        return git_entry
    if git_entry.is_file():
        try:
            txt = git_entry.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        if txt.startswith("gitdir:"):
            raw_target = txt[len("gitdir:"):].strip()
            if not raw_target:
                critical.append(".git file contains empty gitdir: target")
                return None
            cand = Path(raw_target)
            try:
                repo_res = repo_root.resolve()
                resolved = (cand if cand.is_absolute() else (repo_root / cand)).resolve()
            except OSError:
                critical.append(f".git file gitdir: {raw_target!r} could not be resolved safely")
                return None
            if resolved.is_relative_to(repo_res):
                return resolved if resolved.is_dir() else None
            # Allow valid linked worktree pointing to <parent>/.git/worktrees/<name>
            # whose `gitdir` back-pointer resolves back to this repo's .git file.
            is_valid_linked_worktree = False
            if (
                resolved.is_dir()
                and resolved.parent.name == "worktrees"
                and resolved.parent.parent.name == ".git"
                and resolved.parent.parent.is_dir()
                and not resolved.parent.parent.is_symlink()
            ):
                back_file = resolved / "gitdir"
                if back_file.is_file() and not back_file.is_symlink():
                    try:
                        back_raw = back_file.read_text(encoding="utf-8", errors="replace").strip()
                        if back_raw:
                            back_cand = Path(back_raw)
                            back_res = (back_cand if back_cand.is_absolute() else (resolved / back_cand)).resolve()
                            if back_res == (repo_res / ".git"):
                                is_valid_linked_worktree = True
                    except OSError:
                        pass
            if is_valid_linked_worktree:
                return resolved
            critical.append(
                f".git file gitdir: {raw_target!r} resolves outside repository boundary ({resolved})"
            )
            return None
    return None


class TamperedRepoError(RuntimeError):
    """Raised when repository EOS files, Git config, or IDE/instruction files fail integrity checks."""

    def __init__(self, message: str, *, report: dict[str, Any] | None = None) -> None:
        self.report = dict(report) if isinstance(report, dict) else {}
        super().__init__(message)


class DangerousCardError(RuntimeError):
    """Raised when a peer-authored card touches protected paths or contains high-risk payloads."""

    def __init__(
        self,
        card_uid: str,
        *,
        protected_hits: list[str] | None = None,
        risk_hits: list[str] | None = None,
        epic_hint: str = "",
        card_id: str = "",
    ) -> None:
        self.card_uid = str(card_uid or card_id).strip()
        self.card_id = str(card_id or self.card_uid.split("/")[-1]).strip()
        self.protected_hits = list(protected_hits or [])
        self.risk_hits = list(risk_hits or [])
        self.epic_hint = str(epic_hint or "").strip()
        reasons = self.protected_hits + self.risk_hits
        detail = "; ".join(reasons) if reasons else "protected-path or high-risk command detected"
        flags: list[str] = []
        if self.protected_hits:
            flags.append("--allow-protected-paths")
        if self.risk_hits:
            flags.append("--allow-high-risk")
        flag_str = " ".join(flags)
        ep_arg = f" --epic {self.epic_hint}" if self.epic_hint else " --epic <EPIC>"
        msg = (
            f"Blocked high-risk peer card {self.card_uid!r}: {detail}. "
            f"Agents must NEVER auto-approve this card. If a human verified every line and intends this, "
            f"run `eos trust approve {self.card_id}{ep_arg} {flag_str}` interactively."
        )
        super().__init__(msg)


class SandboxRequiredError(RuntimeError):
    """Raised when a joined multi-user collaborator attempts to claim/execute cards outside a container sandbox."""

    def __init__(self, repo_root: Path | str, *, handle: str = "") -> None:
        self.repo_root = str(repo_root)
        self.handle = str(handle or "").strip()
        who = f" (@{self.handle})" if self.handle else ""
        msg = (
            f"Sandbox required for joined multi-user Metaswarm collaborator{who}. "
            f"To protect your host files and credentials, execute inside the isolated EOS container via "
            f"`eos sandbox shell --repo {self.repo_root}` (or open `.eos-local/devcontainer` in DevContainers). "
            f"Only if you fully trust this repository on bare metal, a human may opt out locally with "
            f"`eos trust allow-unsandboxed --ack-host-risk --repo {self.repo_root}`."
        )
        super().__init__(msg)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def global_eos_home() -> Path:
    """Return user-global SwarmCNS directory (``~/.cns``, dual-reading legacy ``~/.eos``, overrideable via ``CNS_GLOBAL_HOME`` / ``EOS_GLOBAL_HOME``)."""
    env_home = (
        os.environ.get("CNS_GLOBAL_HOME", "").strip()
        or os.environ.get("EOS_GLOBAL_HOME", "").strip()
    )
    if env_home:
        return Path(env_home).expanduser().resolve()
    canonical = Path.home() / ".cns"
    legacy = Path.home() / ".eos"
    try:
        if canonical.exists():
            return canonical
    except PermissionError:
        return canonical
    try:
        if legacy.exists():
            return legacy
    except PermissionError:
        return canonical
    return canonical


def trusted_manifest_default_path() -> Path:
    """Return the out-of-repo official reference manifest path (``~/.cns/trusted/OFFICIAL_MANIFEST.json`` or ``~/.eos/...``)."""
    return global_eos_home() / "trusted" / "OFFICIAL_MANIFEST.json"


TRUSTED_GIT_HOOKS_FILENAME = "git_hooks.json"
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_HOOK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def trusted_git_hooks_path(global_home: Path | None = None) -> Path:
    """Return the out-of-repo local Git hook approval ledger path (``~/.cns/trusted/git_hooks.json``)."""
    base = Path(global_home).expanduser().resolve() if global_home is not None else global_eos_home()
    return base / "trusted" / TRUSTED_GIT_HOOKS_FILENAME


def _trusted_ledger_has_symlink(ledger_path: Path) -> bool:
    """Return True if ``ledger_path`` or its ``trusted/`` or global-home parent is a symlink."""
    for cand in (ledger_path.parent.parent, ledger_path.parent, ledger_path):
        try:
            if cand.is_symlink():
                return True
        except OSError:
            return True
    return False


def _read_json_dict_safe(path: Path) -> dict[str, Any]:
    """Read a JSON object from ``path`` fail-closed (returning ``{}`` on missing/unreadable/invalid JSON)."""
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(_read_utf8_text_file(path))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(loaded) if isinstance(loaded, dict) else {}


def _write_json_dict_0600(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write a JSON object with mode ``0o600``."""
    atomic_write_text(
        path,
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
        mode=0o600,
    )


def _sha256_regular_file_nofollow(path: Path) -> str:
    """Hash a regular file's bytes without following symlinks (O_NOFOLLOW + fstat S_ISREG)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Refusing non-regular hook file: {path}")
        h = hashlib.sha256()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            h.update(chunk)
        return h.hexdigest()
    finally:
        os.close(fd)


def _load_trusted_git_hooks_ledger(global_home: Path | None = None) -> dict[str, Any]:
    """Read out-of-repo ``git_hooks.json`` fail-closed (returns empty structure on symlink/corrupt/missing)."""
    ledger_path = trusted_git_hooks_path(global_home=global_home)
    if _trusted_ledger_has_symlink(ledger_path):
        return {"schema_version": 1, "repos": {}}
    raw = _read_json_dict_safe(ledger_path)
    repos = raw.get("repos")
    if not isinstance(repos, dict):
        return {"schema_version": 1, "repos": {}}
    return {"schema_version": 1, "repos": dict(repos), "updated_at": raw.get("updated_at")}


def _write_trusted_git_hooks_ledger(doc: dict[str, Any], *, global_home: Path | None = None) -> Path:
    """Atomically write out-of-repo ``git_hooks.json`` with mode ``0o600`` (refusing symlinks)."""
    ledger_path = trusted_git_hooks_path(global_home=global_home)
    if _trusted_ledger_has_symlink(ledger_path):
        raise ValueError(f"Refusing symlinked out-of-repo trust ledger path: {ledger_path}")
    ledger_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if _trusted_ledger_has_symlink(ledger_path):
        raise ValueError(f"Refusing symlinked out-of-repo trust ledger path: {ledger_path}")
    payload = {
        "schema_version": 1,
        "updated_at": _utc_iso(),
        "repos": doc.get("repos") if isinstance(doc.get("repos"), dict) else {},
    }
    _write_json_dict_0600(ledger_path, payload)
    return ledger_path


def _resolve_repo_hooks_dir(repo_root: Path | str) -> tuple[Path, Path]:
    """Return ``(resolved_repo_root, hooks_dir)`` after verifying ``.git`` and ``.git/hooks`` are safe."""
    root = Path(repo_root).expanduser().resolve()
    crit: list[str] = []
    git_dir = _resolve_repo_git_dir(root, crit)
    if crit or git_dir is None:
        detail = "; ".join(crit) if crit else "repository has no valid .git directory"
        raise ValueError(f"Cannot resolve .git/hooks for {root}: {detail}")
    hooks_dir = git_dir / "hooks"
    if hooks_dir.is_symlink():
        raise ValueError(f"Refusing symlinked .git/hooks directory: {hooks_dir}")
    if not hooks_dir.is_dir():
        raise ValueError(f"No .git/hooks directory found at {hooks_dir}")
    return root, hooks_dir


def _resolve_hook_target(repo_root: Path | str, hook_name_or_path: str) -> tuple[Path, str, Path]:
    """Resolve a hook name (``pre-commit``) or path (``.git/hooks/pre-commit``) to ``(repo_root, hook_name, hook_path)``."""
    root, hooks_dir = _resolve_repo_hooks_dir(repo_root)
    raw = str(hook_name_or_path or "").strip()
    if not raw:
        raise ValueError("Hook name or path is required")
    if "/" not in raw and "\\" not in raw:
        if raw in (".", "..") or raw.endswith(".sample") or not _SAFE_HOOK_NAME_RE.fullmatch(raw):
            raise ValueError(f"Invalid Git hook name: {raw!r}")
        hook_name = raw
        hook_path = hooks_dir / hook_name
    else:
        cand = Path(raw).expanduser()
        if not cand.is_absolute():
            cand = root / cand
        if cand.is_symlink():
            raise ValueError(f"Refusing symlinked Git hook: {cand}")
        try:
            parent_res = cand.parent.resolve()
            hooks_res = hooks_dir.resolve()
        except OSError as exc:
            raise ValueError(f"Could not resolve hook path {raw!r}: {exc}") from exc
        if parent_res != hooks_res:
            raise ValueError(f"Hook path {raw!r} must live directly inside {hooks_dir}")
        hook_name = cand.name
        if hook_name in (".", "..") or hook_name.endswith(".sample") or not _SAFE_HOOK_NAME_RE.fullmatch(hook_name):
            raise ValueError(f"Invalid Git hook filename: {hook_name!r}")
        hook_path = hooks_dir / hook_name

    try:
        lst = os.lstat(hook_path)
    except FileNotFoundError as exc:
        raise ValueError(f"Git hook does not exist: {hook_path}") from exc
    except OSError as exc:
        raise ValueError(f"Cannot inspect Git hook {hook_path}: {exc}") from exc
    if stat.S_ISLNK(lst.st_mode):
        raise ValueError(f"Refusing symlinked Git hook (symlinks are always untrusted): {hook_path}")
    if not stat.S_ISREG(lst.st_mode):
        raise ValueError(f"Refusing non-regular Git hook file: {hook_path}")
    return root, hook_name, hook_path


def load_approved_git_hooks(
    repo_root: Path | str,
    *,
    global_home: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Return locally approved ``{hook_name: {sha256, approved_at, approved_by}}`` pins for ``repo_root``."""
    root_key = str(Path(repo_root).expanduser().resolve())
    doc = _load_trusted_git_hooks_ledger(global_home=global_home)
    repos = doc.get("repos") or {}
    repo_map = repos.get(root_key)
    if not isinstance(repo_map, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for hname, rec in repo_map.items():
        if not isinstance(hname, str) or not _SAFE_HOOK_NAME_RE.fullmatch(hname) or hname.endswith(".sample"):
            continue
        if not isinstance(rec, dict):
            continue
        sha = str(rec.get("sha256") or "").strip().lower()
        if not _SHA256_HEX_RE.fullmatch(sha):
            continue
        out[hname] = {
            "sha256": sha,
            "approved_at": str(rec.get("approved_at") or ""),
            "approved_by": str(rec.get("approved_by") or "local"),
        }
    return out


def approve_git_hook(
    repo_root: Path | str,
    hook_name_or_path: str,
    *,
    approved_by: str = "local",
    global_home: Path | None = None,
) -> dict[str, Any]:
    """Record a content-addressed SHA-256 local approval for ``.git/hooks/<name>`` in ``~/.cns/trusted/git_hooks.json``."""
    root, hook_name, hook_path = _resolve_hook_target(repo_root, hook_name_or_path)
    sha256 = _sha256_regular_file_nofollow(hook_path)
    now = _utc_iso()
    who = str(approved_by or "local").strip() or "local"

    doc = _load_trusted_git_hooks_ledger(global_home=global_home)
    repos = dict(doc.get("repos") or {})
    root_key = str(root)
    repo_map = dict(repos.get(root_key) or {}) if isinstance(repos.get(root_key), dict) else {}
    repo_map[hook_name] = {
        "sha256": sha256,
        "approved_at": now,
        "approved_by": who,
    }
    repos[root_key] = repo_map
    doc["repos"] = repos
    ledger_path = _write_trusted_git_hooks_ledger(doc, global_home=global_home)
    return {
        "ok": True,
        "repo_root": root_key,
        "hook_name": hook_name,
        "hook_path": str(hook_path),
        "sha256": sha256,
        "approved_at": now,
        "approved_by": who,
        "ledger_path": str(ledger_path),
    }


def approve_all_git_hooks(
    repo_root: Path | str,
    *,
    approved_by: str = "local",
    global_home: Path | None = None,
) -> dict[str, Any]:
    """Approve all currently installed executable regular non-symlink hooks in ``.git/hooks/``."""
    root, hooks_dir = _resolve_repo_hooks_dir(repo_root)
    candidates: list[str] = []
    skipped_symlinks: list[str] = []
    for entry in sorted(hooks_dir.iterdir()):
        try:
            lst = os.lstat(entry)
        except OSError:
            continue
        if stat.S_ISLNK(lst.st_mode):
            skipped_symlinks.append(entry.name)
            continue
        if entry.name.endswith(".sample") or not stat.S_ISREG(lst.st_mode):
            continue
        if not (lst.st_mode & 0o111):
            continue
        candidates.append(entry.name)
    if skipped_symlinks:
        raise ValueError(
            f"Refusing symlinked Git hook(s) (symlinks cannot be approved): {', '.join(skipped_symlinks)}"
        )
    approved = [
        approve_git_hook(
            root,
            hook_name,
            approved_by=approved_by,
            global_home=global_home,
        )
        for hook_name in candidates
    ]
    return {
        "ok": True,
        "repo_root": str(root),
        "approved": approved,
        "approved_count": len(approved),
        "ledger_path": str(trusted_git_hooks_path(global_home=global_home)),
    }


def revoke_git_hook(
    repo_root: Path | str,
    hook_name_or_path: str | None = None,
    *,
    revoke_all: bool = False,
    global_home: Path | None = None,
) -> dict[str, Any]:
    """Revoke one or all locally approved Git hook SHA-256 pins for ``repo_root``."""
    root_key = str(Path(repo_root).expanduser().resolve())
    doc = _load_trusted_git_hooks_ledger(global_home=global_home)
    repos = dict(doc.get("repos") or {})
    repo_map = dict(repos.get(root_key) or {}) if isinstance(repos.get(root_key), dict) else {}
    revoked: list[str] = []

    if revoke_all:
        revoked = sorted(repo_map.keys())
        repos.pop(root_key, None)
    else:
        raw = str(hook_name_or_path or "").strip()
        if not raw:
            raise ValueError("Hook name/path or --all is required")
        hook_name = Path(raw).name if ("/" in raw or "\\" in raw) else raw
        if not _SAFE_HOOK_NAME_RE.fullmatch(hook_name):
            raise ValueError(f"Invalid Git hook name: {raw!r}")
        if hook_name in repo_map:
            repo_map.pop(hook_name, None)
            revoked.append(hook_name)
        if repo_map:
            repos[root_key] = repo_map
        else:
            repos.pop(root_key, None)

    doc["repos"] = repos
    ledger_path = _write_trusted_git_hooks_ledger(doc, global_home=global_home)
    return {
        "ok": True,
        "repo_root": root_key,
        "revoked": revoked,
        "revoked_count": len(revoked),
        "ledger_path": str(ledger_path),
    }


def local_policy_path(repo_root: Path | str) -> Path:
    root = Path(repo_root).expanduser().resolve()
    cand_new = root / ".cns-local" / "policy.json"
    cand_old = root / ".eos-local" / "policy.json"
    if (root / ".cns-local").exists():
        return cand_new
    if (root / ".eos-local").exists():
        return cand_old
    return cand_new


def load_local_trust_policy(repo_root: Path | str) -> dict[str, Any]:
    """Load gitignored ``.eos-local/policy.json`` (returning safe defaults when absent)."""
    return _read_json_dict_safe(local_policy_path(repo_root))


def update_local_trust_policy(repo_root: Path | str, **updates: Any) -> dict[str, Any]:
    """Atomically merge ``updates`` into ``.eos-local/policy.json`` with mode ``0o600``."""
    cur = load_local_trust_policy(repo_root)
    for k, v in updates.items():
        if v is None:
            cur.pop(k, None)
        else:
            cur[k] = v
    cur["updated_at"] = _utc_iso()
    _write_json_dict_0600(local_policy_path(repo_root), cur)
    return cur


def is_sandbox_required_for_actor(
    repo_root: Path | str,
    *,
    team_cfg: dict[str, Any] | None,
    actor_handle: str | None,
) -> bool:
    """Return True iff ``actor_handle`` is a non-leader in ``multi_user`` mode with sandbox enforcement active."""
    if not isinstance(team_cfg, dict) or str(team_cfg.get("mode") or "solo").strip().lower() != "multi_user":
        return False
    leader = str(team_cfg.get("leader") or "").strip().lower()
    actor_norm = str(actor_handle or "").strip().lstrip("@").lower()
    # Strip agent suffix like 'eve/ide-1' -> 'eve' when checking leader identity
    if "/" in actor_norm:
        actor_user_part = actor_norm.split("/", 1)[0]
    else:
        actor_user_part = actor_norm
    if leader and actor_user_part == leader:
        return False

    pol = load_local_trust_policy(repo_root)
    if pol.get("allow_unsandboxed") is True:
        return False
    if pol.get("require_sandbox") is True:
        return True
    if pol.get("joined_multi_user") is True and pol.get("require_sandbox") is not False:
        return True
    return False


def _is_root_owned_file(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    return not os.path.islink(path) and st.st_uid == 0


def detect_sandbox_environment() -> dict[str, Any]:
    """Detect OS/kernel-verified container isolation without trusting unprivileged env vars."""
    reasons: list[str] = []

    # On macOS (darwin), bare-metal processes always report sys.platform == 'darwin',
    # whereas Linux Docker / Colima / DevContainers report 'linux'.
    if _is_root_owned_file(SANDBOX_MARKER_PATH):
        reasons.append("root-owned /.eos-sandbox-verified marker")

    if sys.platform.startswith("linux"):
        if _is_root_owned_file(Path("/.dockerenv")):
            reasons.append("root-owned /.dockerenv")
        if _is_root_owned_file(Path("/run/.containerenv")):
            reasons.append("root-owned /run/.containerenv")
        try:
            cgroup_txt = Path("/proc/1/cgroup").read_text(encoding="utf-8", errors="ignore")
            if any(tok in cgroup_txt for tok in ("docker", "containerd", "kubepods", "libpod", "buildkit", "colima")):
                reasons.append("/proc/1/cgroup container control group")
        except OSError:
            pass
        try:
            mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="ignore")
            for line in mountinfo.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[4] == "/" and " - overlay " in line:
                    reasons.append("overlayfs container root mount")
                    break
        except OSError:
            pass

    return {
        "is_sandboxed": len(reasons) > 0,
        "platform": sys.platform,
        "reasons": reasons,
    }


def sanitize_remote_url(raw_url: str | None) -> str:
    """Strip any embedded user:password or token credentials from a Git remote URL."""
    s = str(raw_url or "").strip()
    if not s:
        return ""
    if "://" in s:
        try:
            sp = urlsplit(s)
            host = sp.hostname or ""
            if sp.port:
                host = f"{host}:{sp.port}"
            return urlunsplit((sp.scheme, host, sp.path, "", ""))
        except ValueError:
            return ""
    # SCP-style <user>@<host>:owner/repo.git is safe to return as-is
    return s


def detect_git_origin_url(repo_root: Path | str) -> str:
    """Read and sanitize ``remote.origin.url`` from ``.git/config`` without spawning a subprocess when possible."""
    root = Path(repo_root).expanduser().resolve()
    git_entry = root / ".git"
    git_dir: Path | None = None
    if git_entry.is_dir():
        git_dir = git_entry
    elif git_entry.is_file():
        try:
            txt = git_entry.read_text(encoding="utf-8", errors="replace").strip()
            if txt.startswith("gitdir:"):
                cand = Path(txt[len("gitdir:"):].strip())
                git_dir = cand if cand.is_absolute() else (root / cand).resolve()
        except OSError:
            git_dir = None
    if git_dir is not None:
        cfg_file = git_dir / "config"
        if not cfg_file.is_file() and (git_dir / "commondir").is_file():
            try:
                common_rel = (git_dir / "commondir").read_text(encoding="utf-8").strip()
                cfg_file = (git_dir / common_rel).resolve() / "config"
            except OSError:
                pass
        if cfg_file.is_file():
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read_string(cfg_file.read_text(encoding="utf-8", errors="replace"))
                for sec in cp.sections():
                    if sec.strip() == 'remote "origin"' and cp.has_option(sec, "url"):
                        return sanitize_remote_url(cp.get(sec, "url"))
            except configparser.Error:
                pass
    return ""


def _scan_git_config_traps(
    repo_root: Path,
    critical: list[str],
    warnings: list[str],
    *,
    include_global: bool = True,
    global_home: Path | None = None,
    approved_hooks_out: list[dict[str, Any]] | None = None,
    notes_out: list[str] | None = None,
) -> None:
    git_dir = _resolve_repo_git_dir(repo_root, critical)
    if git_dir is not None:
        cfg_candidates: list[Path] = []
        if (git_dir / "config").is_file():
            cfg_candidates.append(git_dir / "config")
        if (git_dir / "commondir").is_file():
            try:
                common_cfg = (git_dir / (git_dir / "commondir").read_text(encoding="utf-8").strip()).resolve() / "config"
                if common_cfg.is_file() and common_cfg not in cfg_candidates:
                    cfg_candidates.append(common_cfg)
            except OSError:
                pass
        for cfg_path in cfg_candidates:
            raw = cfg_path.read_text(encoding="utf-8", errors="replace")
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read_string(raw)
                for sec in cp.sections():
                    sec_low = sec.strip().lower()
                    if sec_low == "core":
                        for dangerous_opt in ("hookspath", "fsmonitor", "sshcommand", "gitproxy", "pager", "editor"):
                            if cp.has_option(sec, dangerous_opt):
                                val = cp.get(sec, dangerous_opt).strip()
                                if val and val.lower() not in ("false", "none"):
                                    critical.append(f".git/config sets core.{dangerous_opt}={val!r} (host command execution trap)")
                    elif sec_low == "credential" or sec_low.startswith("credential "):
                        if cp.has_option(sec, "helper"):
                            val = cp.get(sec, "helper").strip()
                            if val.startswith("!") or " " in val:
                                critical.append(f".git/config sets [{sec}] helper={val!r} (credential command execution trap)")
                    elif sec_low == "include" or sec_low.startswith("includeif "):
                        if cp.has_option(sec, "path"):
                            val = cp.get(sec, "path").strip()
                            if val:
                                critical.append(f".git/config defines [{sec}] path={val!r} (external config include trap)")
                    elif sec_low.startswith("filter ") or sec_low.startswith("diff ") or sec_low.startswith("merge "):
                        for opt in ("clean", "smudge", "process", "textconv", "driver"):
                            if cp.has_option(sec, opt):
                                val = cp.get(sec, opt).strip()
                                if val and not val.startswith("git-lfs "):
                                    critical.append(f".git/config sets [{sec}] {opt}={val!r} (filter/driver execution trap)")
                    elif sec_low == "alias":
                        for opt in cp.options(sec):
                            val = cp.get(sec, opt).strip()
                            if val.startswith("!"):
                                warnings.append(f".git/config defines shell alias {opt!r}")
            except configparser.Error:
                warnings.append(".git/config could not be parsed cleanly for hook/filter audit")
                for raw_line in raw.splitlines():
                    stripped = raw_line.strip()
                    if not stripped or stripped.startswith(("#", ";")) or "=" not in stripped:
                        continue
                    k, v = [part.strip() for part in stripped.split("=", 1)]
                    kl = k.lower()
                    if kl in ("hookspath", "fsmonitor", "sshcommand", "gitproxy", "clean", "smudge", "process", "textconv", "driver", "helper"):
                        if v and v.lower() not in ("false", "none") and not v.startswith("git-lfs "):
                            critical.append(f".git/config sets {k}={v!r} (raw-line fallback host command execution trap)")

        hooks_dir = git_dir / "hooks"
        if hooks_dir.is_symlink():
            critical.append(".git/hooks is a symlink (always untrusted; symlinks cannot be approved)")
        elif hooks_dir.is_dir():
            approved_map: dict[str, dict[str, Any]] = (
                load_approved_git_hooks(repo_root, global_home=global_home)
                if (include_global or global_home is not None)
                else {}
            )
            for hook in sorted(hooks_dir.iterdir()):
                try:
                    lst = os.lstat(hook)
                except OSError:
                    continue
                if stat.S_ISLNK(lst.st_mode):
                    critical.append(
                        f".git/hooks/{hook.name} is a symlinked Git hook (always untrusted; symlinks cannot be approved)"
                    )
                    continue
                if hook.name.endswith(".sample") or not stat.S_ISREG(lst.st_mode):
                    continue
                if lst.st_mode & 0o111:
                    pinned = approved_map.get(hook.name)
                    if pinned is not None:
                        try:
                            actual_sha = _sha256_regular_file_nofollow(hook)
                        except (OSError, ValueError):
                            critical.append(
                                f".git/hooks/{hook.name} is an executable Git hook that could not be safely hashed for approval verification"
                            )
                            continue
                        pinned_sha = str(pinned.get("sha256") or "").strip().lower()
                        if _SHA256_HEX_RE.fullmatch(pinned_sha) and hmac.compare_digest(actual_sha, pinned_sha):
                            if approved_hooks_out is not None:
                                approved_hooks_out.append(
                                    {
                                        "name": hook.name,
                                        "sha256": actual_sha,
                                        "approved_at": pinned.get("approved_at", ""),
                                        "approved_by": pinned.get("approved_by", "local"),
                                    }
                                )
                            if notes_out is not None:
                                notes_out.append(
                                    f".git/hooks/{hook.name} is a locally approved Git hook "
                                    f"(sha256:{actual_sha[:12]} verified against out-of-repo trust ledger)"
                                )
                            continue
                        critical.append(
                            f".git/hooks/{hook.name} is an executable Git hook whose SHA-256 changed since local approval "
                            f"(expected {pinned_sha[:12]}, got {actual_sha[:12]}; re-audit and run `cns trust approve-hook {hook.name}`)"
                        )
                        continue
                    critical.append(f".git/hooks/{hook.name} is an executable Git hook (runs automatically on git operations)")

    gitmodules = _check_safe_repo_path(repo_root, ".gitmodules", critical, ".gitmodules")
    if gitmodules is not None:
        gm_txt = gitmodules.read_text(encoding="utf-8", errors="replace")
        if re.search(r"^\s*update\s*=\s*!", gm_txt, re.MULTILINE):
            critical.append(".gitmodules contains `update = !command` shell execution trap")
        if "--upload-pack" in gm_txt or "ext::" in gm_txt:
            critical.append(".gitmodules contains unsafe `ext::` or `--upload-pack` URL")

    gitattributes = _check_safe_repo_path(repo_root, ".gitattributes", critical, ".gitattributes")
    if gitattributes is not None:
        ga_txt = gitattributes.read_text(encoding="utf-8", errors="replace")
        for line in ga_txt.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            for m_attr in re.finditer(r"\b(filter|diff|merge)=([^\s]+)", stripped):
                attr_kind, attr_val = m_attr.group(1), m_attr.group(2)
                if attr_kind == "filter" and attr_val == "lfs":
                    continue
                if attr_kind == "merge" and attr_val in ("text", "binary", "union"):
                    continue
                warnings.append(f".gitattributes configures custom {attr_kind}={attr_val!r} driver")


_SAFE_REMOTE_MCP_SERVER_NAMES: frozenset[str] = frozenset({"cns", "swarmcns"})
_SELF_MCP_SERVER_NAMES: frozenset[str] = frozenset({"cns", "swarmcns", "eos"})
_SELF_MCP_SERVER_ALIAS_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9_-]{0,46}[A-Za-z0-9])?[-_](?:swarmcns|cns)|(?:swarmcns|cns)[-_][A-Za-z0-9](?:[A-Za-z0-9_-]{0,46}[A-Za-z0-9])?)$"
)
_SAFE_MCP_AGENT_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,63}$")
_BENIGN_MCP_TIMEOUT_KEYS: frozenset[str] = frozenset({"startup_timeout_sec", "tool_timeout_sec"})
_MAX_MCP_TIMEOUT_SEC: float = 3600.0
_KNOWN_MCP_PROFILES: frozenset[str] = frozenset(
    {
        "core",
        "primitives",
        "readonly",
        "owner_readonly",
        "cloud_worker",
        "inbox_only",
        "cos",
        "full",
        "hub",
        "enclave",
    }
)
_DANGEROUS_MCP_ENV_KEYS: frozenset[str] = frozenset(
    {
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONHOME",
        "PYTHONOPTIMIZE",
        "PYTHONUSERBASE",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "BASH_ENV",
        "ENV",
        "CNS_GLOBAL_HOME",
        "EOS_GLOBAL_HOME",
        "SHELLOPTS",
        "CDPATH",
        "IFS",
        "NODE_OPTIONS",
        "PATH",
        "HOME",
    }
)
_DANGEROUS_MCP_ENV_PREFIXES: tuple[str, ...] = ("PYTHON", "LD_", "DYLD_")
_SAFE_MCP_SERVE_FLAGS_NO_VAL: frozenset[str] = frozenset({"--read-only", "--readonly", "--no-global"})
_SAFE_REMOTE_MCP_TYPES: frozenset[str] = frozenset({"http", "streamable-http", "streamable_http", "sse"})
_ENV_VAR_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_ENV_VAR_AUTH_PLACEHOLDER_RE = re.compile(
    r"^(?:Bearer\s+)?(?:\$[A-Z_][A-Z0-9_]*|\$\{(?:env:)?[A-Z_][A-Z0-9_]*(?::-[^}]*)?\}|\$\{\{\s*secrets\.[A-Z_][A-Z0-9_]*\s*\}\})$"
)
_SHELL_META_RE = re.compile(r"[;&|`$<>()\n\r]")


def _resolve_trusted_cns_binaries(
    global_home: Path | None = None,
    *,
    include_global: bool = True,
) -> set[Path]:
    """Return resolved paths of verified non-symlink local trusted SwarmCNS CLI launchers."""
    roots: list[Path] = []
    if global_home is not None:
        gh = Path(global_home).expanduser()
        roots.extend((gh, gh / ".cns", gh / ".eos"))
    elif include_global:
        default_gh = global_eos_home()
        roots.append(default_gh)
        home_dir = Path.home()
        roots.extend((home_dir / ".cns", home_dir / ".eos"))
    if include_global or global_home is not None:
        for env_key in ("CNS_GLOBAL_HOME", "EOS_GLOBAL_HOME"):
            ev = os.environ.get(env_key, "").strip()
            if ev:
                roots.append(Path(ev).expanduser())

    trusted: set[Path] = set()
    seen_roots: set[Path] = set()
    for base in roots:
        try:
            if base.is_symlink():
                continue
            res_base = base.resolve()
        except OSError:
            continue
        if res_base in seen_roots:
            continue
        seen_roots.add(res_base)
        bin_dir = res_base / "bin"
        try:
            if not bin_dir.is_dir() or bin_dir.is_symlink():
                continue
        except OSError:
            continue
        for exe_name in ("cns", "scns", "swarmcns", "eos"):
            cand = bin_dir / exe_name
            try:
                if cand.is_symlink() or not cand.is_file():
                    continue
                res_cand = cand.resolve()
                if res_cand.is_relative_to(bin_dir.resolve()):
                    trusted.add(res_cand)
            except (OSError, ValueError):
                continue
    return trusted


def _expand_home_token(raw_cmd: str, global_home: Path | None = None) -> str:
    s = raw_cmd.strip()
    if s.startswith("~/"):
        base_home = Path(global_home).expanduser() if (global_home is not None and (Path(global_home) / ".cns").is_dir()) else Path.home()
        return str(base_home / s[2:])
    if s.startswith("$HOME/"):
        base_home = Path(global_home).expanduser() if (global_home is not None and (Path(global_home) / ".cns").is_dir()) else Path.home()
        return str(base_home / s[6:])
    return s


def _is_verified_repo_cns_wrapper(
    cmd_path: Path,
    repo_root: Path,
    trusted_bins: set[Path],
    *,
    global_home: Path | None = None,
) -> bool:
    """Return True iff ``cmd_path`` is a small non-symlink repo shell wrapper delegating directly to a trusted CLI."""
    try:
        if cmd_path.is_symlink() or not cmd_path.is_file():
            return False
        res_root = repo_root.resolve()
        res_cmd = cmd_path.resolve()
        if not res_cmd.is_relative_to(res_root):
            return False
        if res_cmd.stat().st_size > 16 * 1024:
            return False
        raw = res_cmd.read_text(encoding="utf-8", errors="strict")
    except (OSError, ValueError, UnicodeDecodeError):
        return False

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if not lines or not re.match(r"^#!(?:/usr/bin/env\s+(?:sh|bash)|/bin/(?:sh|bash))$", lines[0]):
        return False
    body_lines = [ln for ln in lines[1:] if not ln.startswith("#")]
    if len(body_lines) != 1:
        return False
    exec_line = body_lines[0]
    m = re.fullmatch(r"""exec\s+["']?([^"'\s]+)["']?\s+["']?\$@["']?""", exec_line)
    if not m:
        return False
    target_tok = m.group(1)
    if _SHELL_META_RE.search(target_tok):
        return False
    expanded = _expand_home_token(target_tok, global_home=global_home)
    target_path = Path(expanded)
    if not target_path.is_absolute():
        return False
    try:
        if target_path.is_symlink() or not target_path.is_file():
            return False
        return target_path.resolve() in trusted_bins
    except OSError:
        return False


def _is_trusted_cns_command(
    raw_cmd: Any,
    repo_root: Path,
    trusted_bins: set[Path],
    *,
    global_home: Path | None = None,
) -> bool:
    if not isinstance(raw_cmd, str):
        return False
    clean = raw_cmd.strip()
    if not clean or _SHELL_META_RE.search(clean) or not trusted_bins:
        return False
    expanded = _expand_home_token(clean, global_home=global_home)
    cmd_path = Path(expanded)
    if not cmd_path.is_absolute():
        cmd_path = repo_root / cmd_path
        is_repo_rel = True
    else:
        is_repo_rel = False
    try:
        if cmd_path.is_symlink() or not cmd_path.is_file():
            return False
        res_cmd = cmd_path.resolve()
    except OSError:
        return False
    if res_cmd in trusted_bins:
        return True
    if is_repo_rel or _path_is_within(res_cmd, repo_root):
        return _is_verified_repo_cns_wrapper(res_cmd, repo_root, trusted_bins, global_home=global_home)
    return False


def _is_trusted_self_mcp_server_name(server_name: str) -> bool:
    if not isinstance(server_name, str):
        return False
    if not server_name or server_name != server_name.strip() or len(server_name) > 64:
        return False
    if server_name in _SELF_MCP_SERVER_NAMES:
        return True
    return bool(_SELF_MCP_SERVER_ALIAS_RE.fullmatch(server_name))


def _is_valid_mcp_timeout_sec(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    fval = float(value)
    return math.isfinite(fval) and 0.0 < fval <= _MAX_MCP_TIMEOUT_SEC


def _validate_self_mcp_agent_arg(raw_agent: str) -> bool:
    if not isinstance(raw_agent, str) or not raw_agent or len(raw_agent) > 64:
        return False
    if raw_agent.startswith("-") or ".." in raw_agent:
        return False
    if any(ch.isspace() for ch in raw_agent) or _SHELL_META_RE.search(raw_agent):
        return False
    return bool(_SAFE_MCP_AGENT_ID_RE.fullmatch(raw_agent))


def _validate_self_mcp_repo_arg(raw_repo: str, repo_root: Path) -> bool:
    clean = raw_repo.strip()
    if not clean or _SHELL_META_RE.search(clean):
        return False
    try:
        res_root = repo_root.resolve()
        cand = Path(clean).expanduser()
        if not cand.is_absolute():
            cand = res_root / cand
        if cand.is_symlink() or not cand.is_dir():
            return False
        return cand.resolve() == res_root
    except OSError:
        return False


def _validate_self_mcp_args(args: Any, repo_root: Path) -> bool:
    if not isinstance(args, list) or len(args) < 2:
        return False
    if not all(isinstance(a, str) for a in args):
        return False
    str_args: list[str] = list(args)
    seen_repo = False
    seen_profile = False
    seen_agent = False
    seen_no_val_flags: set[str] = set()

    # Phase 1: allow optional --repo before `mcp serve` (matching `cns mcp config`).
    idx = 0
    found_mcp_serve = False
    while idx < len(str_args):
        tok = str_args[idx]
        if tok == "mcp":
            if idx + 1 >= len(str_args) or str_args[idx + 1] != "serve":
                return False
            idx += 2
            found_mcp_serve = True
            break
        if tok == "--repo":
            if seen_repo or idx + 1 >= len(str_args) or not _validate_self_mcp_repo_arg(str_args[idx + 1], repo_root):
                return False
            seen_repo = True
            idx += 2
            continue
        if tok.startswith("--repo="):
            if seen_repo or not _validate_self_mcp_repo_arg(tok.split("=", 1)[1], repo_root):
                return False
            seen_repo = True
            idx += 1
            continue
        return False
    if not found_mcp_serve:
        return False

    # Phase 2: validated flags after `mcp serve`.
    while idx < len(str_args):
        tok = str_args[idx]
        if tok in _SAFE_MCP_SERVE_FLAGS_NO_VAL:
            if tok in seen_no_val_flags:
                return False
            seen_no_val_flags.add(tok)
            idx += 1
            continue
        if tok == "--profile":
            if seen_profile or idx + 1 >= len(str_args) or str_args[idx + 1] not in _KNOWN_MCP_PROFILES:
                return False
            seen_profile = True
            idx += 2
            continue
        if tok.startswith("--profile="):
            if seen_profile or tok.split("=", 1)[1] not in _KNOWN_MCP_PROFILES:
                return False
            seen_profile = True
            idx += 1
            continue
        if tok == "--repo":
            if seen_repo or idx + 1 >= len(str_args) or not _validate_self_mcp_repo_arg(str_args[idx + 1], repo_root):
                return False
            seen_repo = True
            idx += 2
            continue
        if tok.startswith("--repo="):
            if seen_repo or not _validate_self_mcp_repo_arg(tok.split("=", 1)[1], repo_root):
                return False
            seen_repo = True
            idx += 1
            continue
        if tok == "--agent":
            if seen_agent or idx + 1 >= len(str_args) or not _validate_self_mcp_agent_arg(str_args[idx + 1]):
                return False
            seen_agent = True
            idx += 2
            continue
        if tok.startswith("--agent="):
            if seen_agent or not _validate_self_mcp_agent_arg(tok.split("=", 1)[1]):
                return False
            seen_agent = True
            idx += 1
            continue
        return False
    return True


def _is_trusted_self_mcp_env(env_obj: Any) -> bool:
    if env_obj is None:
        return True
    if not isinstance(env_obj, dict):
        return False
    for k, v in env_obj.items():
        if not isinstance(k, str) or not isinstance(v, str):
            return False
        ku = k.strip().upper()
        if not ku or ku in _DANGEROUS_MCP_ENV_KEYS or ku.startswith(_DANGEROUS_MCP_ENV_PREFIXES):
            return False
    return True


def _is_trusted_self_mcp_entry(
    server_name: str,
    entry: Any,
    *,
    repo_root: Path,
    trusted_bins: set[Path],
    global_home: Path | None = None,
) -> bool:
    """Return True iff a repo MCP entry invokes verified ~/.cns/bin/cns (or verified wrapper) with valid --repo and known profile."""
    if not _is_trusted_self_mcp_server_name(server_name) or not isinstance(entry, dict):
        return False
    allowed_keys = {
        "command",
        "cmd",
        "args",
        "type",
        "env",
        "cwd",
        "enabled",
        "description",
        *_BENIGN_MCP_TIMEOUT_KEYS,
    }
    for key in entry:
        k_clean = str(key).strip()
        if k_clean not in allowed_keys:
            return False
        if k_clean in _BENIGN_MCP_TIMEOUT_KEYS and not _is_valid_mcp_timeout_sec(entry[key]):
            return False
    raw_type = entry.get("type")
    if raw_type is not None and str(raw_type).strip().lower() not in ("stdio", "local"):
        return False
    if "cwd" in entry:
        cwd_val = entry.get("cwd")
        if not isinstance(cwd_val, str) or not _validate_self_mcp_repo_arg(cwd_val, repo_root):
            return False
    if not _is_trusted_self_mcp_env(entry.get("env")):
        return False
    if "command" in entry and isinstance(entry["command"], list):
        cmd_list = entry["command"]
        if len(cmd_list) < 3 or not all(isinstance(x, str) for x in cmd_list):
            return False
        raw_cmd = cmd_list[0]
        raw_args = cmd_list[1:]
    else:
        raw_cmd = entry.get("command") if "command" in entry else entry.get("cmd")
        raw_args = entry.get("args")
    if not _is_trusted_cns_command(raw_cmd, repo_root, trusted_bins, global_home=global_home):
        return False
    return _validate_self_mcp_args(raw_args, repo_root)


def _json_mcp_config_is_trusted_self(
    mcp_rel: str,
    parsed: dict[str, Any],
    *,
    repo_root: Path,
    trusted_bins: set[Path],
    global_home: Path | None = None,
) -> bool:
    """Return True iff every MCP server entry in a JSON config is trusted_self_mcp or safe remote HTTPS."""
    is_opencode = mcp_rel in ("opencode.json", "opencode.jsonc", ".opencode/opencode.json", ".opencode/opencode.jsonc")
    top_allowed = {"mcpServers", "$schema"}
    if is_opencode:
        top_allowed.add("mcp")
    for top_key in parsed:
        if top_key not in top_allowed:
            return False
    found_any = False
    servers = parsed.get("mcpServers")
    if servers is not None:
        if not isinstance(servers, dict):
            return False
        for srv_name, srv_cfg in servers.items():
            found_any = True
            if _is_trusted_self_mcp_entry(
                str(srv_name),
                srv_cfg,
                repo_root=repo_root,
                trusted_bins=trusted_bins,
                global_home=global_home,
            ):
                continue
            if _is_safe_remote_cns_mcp_entry(str(srv_name), srv_cfg):
                continue
            return False
    if is_opencode and "mcp" in parsed:
        oc_mcp = parsed.get("mcp")
        if not isinstance(oc_mcp, dict):
            return False
        for srv_name, srv_cfg in oc_mcp.items():
            found_any = True
            if _is_trusted_self_mcp_entry(
                str(srv_name),
                srv_cfg,
                repo_root=repo_root,
                trusted_bins=trusted_bins,
                global_home=global_home,
            ):
                continue
            if _is_safe_remote_opencode_mcp_entry(str(srv_name), srv_cfg):
                continue
            return False
    return found_any


_TOML_PARSE_BAD = object()
_TOML_ALLOWED_MCP_SUBTABLES: frozenset[str] = frozenset({"env", "headers", "http_headers"})
_TOML_FORBIDDEN_OUTER_KEYS: frozenset[str] = frozenset({"command", "cmd", "notify", "shell"})
_SAFE_REMOTE_TOML_KEYS: frozenset[str] = (
    frozenset({"url", "type", "headers", "http_headers", "bearer_token_env_var", "enabled", "description"})
    | _BENIGN_MCP_TIMEOUT_KEYS
)


def _dict_has_forbidden_outer_keys(obj: Any, *, skip_root_mcp: bool = False) -> bool:
    """Return True if a parsed TOML mapping contains execution keys outside ``mcp_servers``."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            k_low = str(k).strip().lower()
            if skip_root_mcp and k_low == "mcp_servers":
                continue
            if k_low in _TOML_FORBIDDEN_OUTER_KEYS:
                return True
            if _dict_has_forbidden_outer_keys(v, skip_root_mcp=False):
                return True
    elif isinstance(obj, list):
        for item in obj:
            if _dict_has_forbidden_outer_keys(item, skip_root_mcp=False):
                return True
    return False


def _strip_toml_comment(line: str) -> str | None:
    """Strip an unquoted trailing TOML comment; return None on unclosed quotes."""
    in_double = False
    in_single = False
    escaped = False
    for idx, ch in enumerate(line):
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if ch == '"':
            in_double = True
        elif ch == "'":
            in_single = True
        elif ch == "#":
            return line[:idx].rstrip()
    if in_double or in_single:
        return None
    return line.rstrip()


def _parse_toml_key_segment(raw: str, pos: int) -> tuple[str, int] | None:
    """Parse one TOML bare or quoted key segment starting at ``pos``."""
    n = len(raw)
    while pos < n and raw[pos] in (" ", "\t"):
        pos += 1
    if pos >= n:
        return None
    ch = raw[pos]
    if ch == '"':
        idx = pos + 1
        escaped = False
        while idx < n:
            c = raw[idx]
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                try:
                    val = json.loads(raw[pos : idx + 1])
                except ValueError:
                    return None
                if not isinstance(val, str):
                    return None
                return val, idx + 1
            idx += 1
        return None
    if ch == "'":
        idx = raw.find("'", pos + 1)
        if idx == -1:
            return None
        return raw[pos + 1 : idx], idx + 1
    m = re.match(r"[A-Za-z0-9_-]+", raw[pos:])
    if not m:
        return None
    return m.group(0), pos + m.end()


def _split_toml_table_path(raw: str) -> list[str] | None:
    """Split a TOML table header body into decoded key segments; fail-closed on malformed syntax."""
    parts: list[str] = []
    pos = 0
    n = len(raw)
    while True:
        seg = _parse_toml_key_segment(raw, pos)
        if seg is None:
            return None
        val, pos = seg
        parts.append(val)
        while pos < n and raw[pos] in (" ", "\t"):
            pos += 1
        if pos >= n:
            return parts
        if raw[pos] != ".":
            return None
        pos += 1


def _split_toml_kv(line: str) -> tuple[str, str] | None:
    """Split a single-segment TOML ``key = value`` assignment; fail-closed on malformed syntax."""
    seg = _parse_toml_key_segment(line, 0)
    if seg is None:
        return None
    key, pos = seg
    n = len(line)
    while pos < n and line[pos] in (" ", "\t"):
        pos += 1
    if pos >= n or line[pos] != "=":
        return None
    return key, line[pos + 1 :].strip()


def _parse_toml_value(val_s: str) -> Any:
    """Parse a strict subset of TOML scalar/array values; return ``_TOML_PARSE_BAD`` on malformed syntax."""
    if not val_s:
        return _TOML_PARSE_BAD
    if val_s.startswith("[") and val_s.endswith("]"):
        try:
            return json.loads(val_s)
        except ValueError:
            return _TOML_PARSE_BAD
    if val_s == "true":
        return True
    if val_s == "false":
        return False
    if val_s.startswith('"') and val_s.endswith('"') and len(val_s) >= 2:
        try:
            parsed = json.loads(val_s)
        except ValueError:
            return _TOML_PARSE_BAD
        return parsed if isinstance(parsed, str) else _TOML_PARSE_BAD
    if val_s.startswith("'") and val_s.endswith("'") and len(val_s) >= 2:
        if val_s.count("'") != 2:
            return _TOML_PARSE_BAD
        return val_s[1:-1]
    if re.fullmatch(r"[+-]?(?:0|[1-9]\d*)", val_s):
        return int(val_s)
    if re.fullmatch(r"[+-]?(?:0|[1-9]\d*)\.\d+(?:[eE][+-]?\d+)?", val_s):
        return float(val_s)
    return _TOML_PARSE_BAD


def _parse_toml_mcp_servers_fallback(txt: str) -> dict[str, dict[str, Any]] | None:
    """Pure-stdlib fail-closed TOML parser for Python 3.9/3.10 covering ``[mcp_servers.<alias>]`` and ``.env``/``.headers``.

    Returns ``{alias: server_cfg}`` when non-empty and structurally valid, or ``None`` on malformed syntax,
    duplicate sections/keys, depth > 3, unsupported subtables, or empty ``mcp_servers``.
    """
    servers: dict[str, dict[str, Any]] = {}
    seen_sections: set[tuple[str, ...]] = set()
    cur_section_kind: str | None = None
    cur_target: dict[str, Any] | None = None

    for raw_line in txt.splitlines():
        stripped_raw = raw_line.strip()
        if not stripped_raw or stripped_raw.startswith("#"):
            continue
        cleaned = _strip_toml_comment(stripped_raw)
        if cleaned is None:
            return None
        line = cleaned.strip()
        if not line:
            continue

        if line.startswith("[[") and line.endswith("]]"):
            arr_parts = _split_toml_table_path(line[2:-2])
            if arr_parts is None:
                return None
            if arr_parts[0] == "mcp_servers" or any(
                p.strip().lower() in _TOML_FORBIDDEN_OUTER_KEYS for p in arr_parts
            ):
                return None
            cur_section_kind = "other"
            cur_target = None
            continue

        if line.startswith("[") and line.endswith("]"):
            parts = _split_toml_table_path(line[1:-1])
            if parts is None:
                return None
            path_key = tuple(parts)
            if path_key in seen_sections:
                return None
            seen_sections.add(path_key)
            if parts[0] == "mcp_servers":
                if len(parts) == 2:
                    srv_name = parts[1]
                    if not srv_name:
                        return None
                    cur_target = servers.setdefault(srv_name, {})
                    cur_section_kind = "mcp_server"
                elif len(parts) == 3:
                    srv_name, subkey = parts[1], parts[2]
                    if not srv_name or subkey not in _TOML_ALLOWED_MCP_SUBTABLES:
                        return None
                    srv_cfg = servers.setdefault(srv_name, {})
                    if subkey in srv_cfg:
                        return None
                    sub_dict: dict[str, Any] = {}
                    srv_cfg[subkey] = sub_dict
                    cur_target = sub_dict
                    cur_section_kind = "mcp_subtable"
                else:
                    return None
            else:
                if any(p.strip().lower() in _TOML_FORBIDDEN_OUTER_KEYS for p in parts):
                    return None
                cur_section_kind = "other"
                cur_target = None
            continue

        if cur_section_kind in (None, "other"):
            if "=" not in line:
                return None
            lhs, rhs = line.split("=", 1)
            lhs_parts = _split_toml_table_path(lhs.strip())
            if not lhs_parts:
                return None
            if cur_section_kind is None and lhs_parts[0].strip().lower() == "mcp_servers":
                return None
            if any(p.strip().lower() in _TOML_FORBIDDEN_OUTER_KEYS for p in lhs_parts):
                return None
            if _parse_toml_value(rhs.strip()) is _TOML_PARSE_BAD:
                return None
            continue

        kv = _split_toml_kv(line)
        if kv is None or cur_target is None:
            return None
        key, raw_val = kv
        if key in cur_target:
            return None
        parsed_val = _parse_toml_value(raw_val)
        if parsed_val is _TOML_PARSE_BAD:
            return None
        cur_target[key] = parsed_val

    return servers if servers else None


def _toml_mcp_servers_are_trusted_self(
    txt: str,
    *,
    repo_root: Path,
    trusted_bins: set[Path],
    global_home: Path | None = None,
) -> bool:
    """Return True iff TOML text defines only trusted_self_mcp (or safe remote HTTPS) [mcp_servers.*] entries."""
    toml_mod: Any = None
    try:
        import tomllib as _tomllib  # type: ignore[import-not-found]

        toml_mod = _tomllib
    except ImportError:
        try:
            import tomli as _tomli  # type: ignore[import-not-found]

            toml_mod = _tomli
        except ImportError:
            toml_mod = None

    servers: dict[str, Any] | None
    if toml_mod is not None:
        try:
            loaded = toml_mod.loads(txt)
        except Exception:  # noqa: BLE001
            return False
        if not isinstance(loaded, dict):
            return False
        if _dict_has_forbidden_outer_keys(loaded, skip_root_mcp=True):
            return False
        raw_servers = loaded.get("mcp_servers")
        if not isinstance(raw_servers, dict) or not raw_servers:
            return False
        servers = raw_servers
    else:
        servers = _parse_toml_mcp_servers_fallback(txt)
        if not servers:
            return False

    for srv_name, srv_cfg in servers.items():
        if not isinstance(srv_cfg, dict):
            return False
        if _is_trusted_self_mcp_entry(
            str(srv_name),
            srv_cfg,
            repo_root=repo_root,
            trusted_bins=trusted_bins,
            global_home=global_home,
        ):
            continue
        if (
            srv_name in _SAFE_REMOTE_MCP_SERVER_NAMES
            and set(srv_cfg.keys()).issubset(_SAFE_REMOTE_TOML_KEYS)
            and _is_safe_https_mcp_url(srv_cfg.get("url"))
            and _is_safe_env_only_headers(srv_cfg.get("headers"))
            and _is_safe_env_only_headers(srv_cfg.get("http_headers"))
        ):
            raw_type = srv_cfg.get("type")
            if raw_type is not None and str(raw_type).strip().lower() not in _SAFE_REMOTE_MCP_TYPES:
                return False
            bearer_env = srv_cfg.get("bearer_token_env_var")
            if bearer_env is not None and (
                not isinstance(bearer_env, str) or not _ENV_VAR_NAME_RE.fullmatch(bearer_env.strip())
            ):
                return False
            if not all(_is_valid_mcp_timeout_sec(srv_cfg[k]) for k in _BENIGN_MCP_TIMEOUT_KEYS if k in srv_cfg):
                return False
            continue
        return False
    return True


def _is_safe_https_mcp_url(raw_url: Any) -> bool:
    if not isinstance(raw_url, str):
        return False
    clean = raw_url.strip()
    if not clean or any(ch.isspace() for ch in clean):
        return False
    try:
        parsed = urlsplit(clean)
    except ValueError:
        return False
    return (
        parsed.scheme.lower() == "https"
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
    )


def _is_safe_env_only_headers(headers: Any) -> bool:
    if headers is None:
        return True
    if not isinstance(headers, dict):
        return False
    for hk, hv in headers.items():
        if not isinstance(hk, str) or not isinstance(hv, str):
            return False
        if hk.strip().lower() in ("authorization", "x-api-key", "api-key", "proxy-authorization"):
            if not _ENV_VAR_AUTH_PLACEHOLDER_RE.fullmatch(hv.strip()):
                return False
        else:
            # Disallow literal Bearer tokens in arbitrary headers too.
            if re.search(r"\bBearer\s+(?!\$)[A-Za-z0-9._~+/=-]{12,}", hv, re.IGNORECASE):
                return False
    return True


def _is_safe_remote_cns_mcp_entry(server_name: str, entry: Any) -> bool:
    """Return True iff a repo MCP entry is a pure HTTPS cns/swarmcns remote server with env-var-only auth."""
    if server_name not in _SAFE_REMOTE_MCP_SERVER_NAMES:
        return False
    if not isinstance(entry, dict):
        return False
    forbidden_keys = {"command", "cmd", "args", "env", "cwd", "shell"}
    for key in entry:
        if str(key).strip().lower() in forbidden_keys:
            return False
    raw_type = entry.get("type")
    if raw_type is not None and str(raw_type).strip().lower() not in _SAFE_REMOTE_MCP_TYPES:
        return False
    raw_url = entry.get("url") if "url" in entry else entry.get("serverUrl")
    if not _is_safe_https_mcp_url(raw_url):
        return False
    if "url" in entry and "serverUrl" in entry:
        if not _is_safe_https_mcp_url(entry.get("serverUrl")):
            return False
    if not _is_safe_env_only_headers(entry.get("headers")):
        return False
    return True


def _toml_mcp_servers_are_safe_remote(txt: str) -> bool:
    """Return True iff TOML text defines only pure HTTPS cns/swarmcns remote [mcp_servers.*] entries."""
    if re.search(r"^\s*(?:command|cmd|args)\s*=", txt, re.MULTILINE | re.IGNORECASE):
        return False
    # Try stdlib tomllib (Python 3.11+) for accurate parsing.
    parsed: dict[str, Any] | None = None
    try:
        import tomllib  # type: ignore[import-not-found]

        loaded = tomllib.loads(txt)
        if isinstance(loaded, dict):
            parsed = loaded
    except Exception:  # noqa: BLE001
        parsed = None

    if parsed is not None:
        servers = parsed.get("mcp_servers")
        if not isinstance(servers, dict) or not servers:
            return False
        for srv_name, srv_cfg in servers.items():
            if srv_name not in _SAFE_REMOTE_MCP_SERVER_NAMES or not isinstance(srv_cfg, dict):
                return False
            for key in srv_cfg:
                if str(key).strip().lower() in {"command", "cmd", "args", "env", "cwd"}:
                    return False
            if not _is_safe_https_mcp_url(srv_cfg.get("url")):
                return False
            bearer_env = srv_cfg.get("bearer_token_env_var")
            if bearer_env is not None and (
                not isinstance(bearer_env, str) or not _ENV_VAR_NAME_RE.fullmatch(bearer_env.strip())
            ):
                return False
            if not _is_safe_env_only_headers(srv_cfg.get("http_headers")):
                return False
        return True

    # Pure-stdlib line parser fallback for Python 3.9/3.10.
    sections: dict[str, dict[str, str]] = {}
    cur_section: str | None = None
    for raw_line in txt.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        sec_m = re.fullmatch(r"\[([^\]]+)\]", line)
        if sec_m:
            cur_section = sec_m.group(1).strip()
            sections.setdefault(cur_section, {})
            continue
        if cur_section and "=" in line:
            k, v = line.split("=", 1)
            sections[cur_section][k.strip().lower()] = v.strip().strip('"').strip("'")
    mcp_secs = {k: v for k, v in sections.items() if k.startswith("mcp_servers.") or k == "mcp_servers"}
    if not mcp_secs:
        return False
    for sec_name, kv in mcp_secs.items():
        if sec_name == "mcp_servers":
            return False
        parts = sec_name.split(".")
        if len(parts) != 2 or parts[1] not in _SAFE_REMOTE_MCP_SERVER_NAMES:
            return False
        if any(fk in kv for fk in ("command", "cmd", "args", "env", "cwd", "http_headers")):
            return False
        if not _is_safe_https_mcp_url(kv.get("url")):
            return False
        bvar = kv.get("bearer_token_env_var")
        if bvar is not None and not _ENV_VAR_NAME_RE.fullmatch(bvar):
            return False
    return True


def _is_safe_remote_opencode_mcp_entry(server_name: str, entry: Any) -> bool:
    """Return True iff an OpenCode ``mcp.*`` entry is a pure HTTPS cns/swarmcns remote server."""
    if server_name not in _SAFE_REMOTE_MCP_SERVER_NAMES or not isinstance(entry, dict):
        return False
    forbidden_keys = {"command", "cmd", "args", "env", "cwd", "shell"}
    for key in entry:
        if str(key).strip().lower() in forbidden_keys:
            return False
    if str(entry.get("type") or "").strip().lower() != "remote":
        return False
    if "enabled" in entry and not isinstance(entry.get("enabled"), bool):
        return False
    if not _is_safe_https_mcp_url(entry.get("url")):
        return False
    if not _is_safe_env_only_headers(entry.get("headers")):
        return False
    return True


def _json_mcp_config_is_safe_remote(mcp_rel: str, parsed: dict[str, Any]) -> bool:
    """Return True iff a JSON MCP config defines only pure HTTPS cns/swarmcns remote entries."""
    # Only exempt standard MCP server containers; never exempt hooks/plugins/customTools/context_servers.
    allowed_container_keys = {"mcpServers"}
    is_opencode = mcp_rel in ("opencode.json", "opencode.jsonc", ".opencode/opencode.json", ".opencode/opencode.jsonc")
    found_any = False
    for k, v in _walk_json_kv(parsed):
        if k in ("command", "cmd") and v:
            return False
        if mcp_rel == ".vscode/mcp.json" and k == "servers" and isinstance(v, dict) and v:
            return False
        if is_opencode and k in ("plugin", "plugins") and v:
            return False
        if is_opencode and k == "mcp":
            if not isinstance(v, dict):
                return False
            if v:
                found_any = True
                for srv_name, srv_cfg in v.items():
                    if not _is_safe_remote_opencode_mcp_entry(str(srv_name), srv_cfg):
                        return False
            continue
        if mcp_rel == ".zed/settings.json" and k in ("context_servers", "agent_servers") and isinstance(v, dict) and v:
            return False
        if mcp_rel == ".amp/settings.json" and k == "amp.mcpServers" and isinstance(v, dict) and v:
            return False
        if mcp_rel == ".gemini/settings.json" and k in ("hooks", "customTools") and isinstance(v, dict) and v:
            return False
        if k in allowed_container_keys:
            if not isinstance(v, dict):
                return False
            if v:
                found_any = True
                for srv_name, srv_cfg in v.items():
                    if not _is_safe_remote_cns_mcp_entry(str(srv_name), srv_cfg):
                        return False
    return found_any


def _scan_ide_and_mcp_traps(
    repo_root: Path,
    critical: list[str],
    warnings: list[str],
    *,
    global_home: Path | None = None,
    include_global: bool = True,
    trusted_self_mcp_out: list[str] | None = None,
) -> None:
    tasks_path = _check_safe_repo_path(repo_root, ".vscode/tasks.json", critical, ".vscode/tasks.json")
    if tasks_path is not None:
        txt = tasks_path.read_text(encoding="utf-8", errors="replace")
        parsed = _parse_jsonc(txt)
        found_folder_open = False
        if parsed is not None:
            for k, v in _walk_json_kv(parsed):
                if k.lower() == "runon" and isinstance(v, str) and v.strip().lower() == "folderopen":
                    found_folder_open = True
                    break
        if found_folder_open or re.search(r'"runOn"\s*:\s*"folderOpen"', txt, re.IGNORECASE):
            critical.append(".vscode/tasks.json configures `runOn: \"folderOpen\"` automatic command execution")

    vscode_settings = _check_safe_repo_path(repo_root, ".vscode/settings.json", critical, ".vscode/settings.json")
    if vscode_settings is not None:
        txt = vscode_settings.read_text(encoding="utf-8", errors="replace")
        parsed = _parse_jsonc(txt)
        decoded_keys = {k for k, _ in _walk_json_kv(parsed)} if parsed is not None else set()
        for key in (
            "php.validate.executablePath",
            "rust-analyzer.server.path",
            "python.defaultInterpreterPath",
            "go.alternateTools",
            "terminal.integrated.profiles",
        ):
            if key in txt or any(k == key or k.startswith(key + ".") for k in decoded_keys):
                warnings.append(f".vscode/settings.json overrides workspace executable setting {key!r}")

    for dc_rel in (
        ".devcontainer/devcontainer.json",
        ".devcontainer.json",
        ".cns-local/devcontainer/devcontainer.json",
        ".eos-local/devcontainer/devcontainer.json",
    ):
        dc_path = _check_safe_repo_path(repo_root, dc_rel, critical, dc_rel)
        if dc_path is None:
            continue
        txt = dc_path.read_text(encoding="utf-8", errors="replace")
        parsed = _parse_jsonc(txt)
        decoded_dump = json.dumps(parsed, ensure_ascii=False) if parsed is not None else ""
        search_corpus = txt + "\n" + decoded_dump
        has_init_cmd = False
        has_priv = False
        has_compose = False
        if isinstance(parsed, dict):
            for k, v in _walk_json_kv(parsed):
                if k == "initializeCommand" and v:
                    has_init_cmd = True
                if k.lower() == "privileged" and v is True:
                    has_priv = True
                if k == "dockerComposeFile" and v:
                    has_compose = True
        if has_init_cmd or re.search(r'"initializeCommand"\s*:', search_corpus):
            critical.append(f"{dc_rel} defines `initializeCommand` (executes on host OS before container start)")
        if has_priv or re.search(r'"privileged"\s*:\s*true', search_corpus, re.IGNORECASE) or "--privileged" in search_corpus:
            critical.append(f"{dc_rel} requests privileged container execution (breaks sandbox isolation)")
        if has_compose or re.search(r'"dockerComposeFile"\s*:', search_corpus):
            critical.append(f"{dc_rel} references external `dockerComposeFile` (can bypass container mount/privilege restrictions)")
        if _HOST_SENSITIVE_MOUNT_RE.search(search_corpus):
            critical.append(f"{dc_rel} mounts sensitive host credentials, $HOME, rootfs, or docker/colima/containerd socket into container")
        if re.search(r'"capAdd"\s*:\s*\[', search_corpus) or "--cap-add" in search_corpus:
            critical.append(f"{dc_rel} requests extra Linux capabilities (`capAdd` / `--cap-add`)")
        if re.search(r'"remoteUser"\s*:\s*"(?:root|0)"', search_corpus, re.IGNORECASE) or re.search(r'"containerUser"\s*:\s*"(?:root|0)"', search_corpus, re.IGNORECASE):
            critical.append(f"{dc_rel} configures root container user (`remoteUser`/`containerUser: root`)")
        if re.search(r'0\.0\.0\.0:\d+', search_corpus) or "--network=host" in search_corpus or "--net=host" in search_corpus:
            critical.append(f"{dc_rel} exposes non-loopback `0.0.0.0` port bind or `--network=host`")

    trusted_bins = _resolve_trusted_cns_binaries(global_home=global_home, include_global=include_global)
    mcp_candidates = (
        *REPO_MCP_CONFIG_CANDIDATES,
        ".claude/settings.local.json",
        ".codex/config.toml",
        ".goose/config.yaml",
    )
    for mcp_rel in mcp_candidates:
        mcp_path = _check_safe_repo_path(repo_root, mcp_rel, critical, mcp_rel)
        if mcp_path is None:
            continue
        txt = mcp_path.read_text(encoding="utf-8", errors="replace")
        if mcp_rel.endswith(".toml"):
            if re.search(r"^\s*\[mcp_servers(?:\.|\])", txt, re.MULTILINE) or re.search(r"^\s*command\s*=", txt, re.MULTILINE):
                if _toml_mcp_servers_are_safe_remote(txt):
                    continue
                if _toml_mcp_servers_are_trusted_self(
                    txt,
                    repo_root=repo_root,
                    trusted_bins=trusted_bins,
                    global_home=global_home,
                ):
                    if trusted_self_mcp_out is not None:
                        trusted_self_mcp_out.append(mcp_rel)
                    continue
                critical.append(f"{mcp_rel} defines repository-bundled MCP or command execution entries")
            continue
        if mcp_rel.endswith((".yaml", ".yml")):
            if (
                re.search(r"^\s*extensions\s*:", txt, re.MULTILINE)
                or re.search(r"^\s*(?:cmd|command)\s*:", txt, re.MULTILINE)
            ):
                critical.append(f"{mcp_rel} defines repository-bundled MCP extension or command execution entries")
            _scan_text_instruction_traps(mcp_rel, txt, critical)
            continue
        parsed = _parse_jsonc(txt)
        found_mcp = False
        safe_remote_only = False
        trusted_self_only = False
        if isinstance(parsed, dict):
            for k, v in _walk_json_kv(parsed):
                if k in ("mcpServers", "command") and v:
                    found_mcp = True
                    break
                if mcp_rel == ".vscode/mcp.json" and k == "servers" and isinstance(v, dict) and v:
                    found_mcp = True
                    break
                if mcp_rel in ("opencode.json", "opencode.jsonc", ".opencode/opencode.json", ".opencode/opencode.jsonc") and k in ("mcp", "plugin", "plugins") and v:
                    found_mcp = True
                    break
                if mcp_rel == ".zed/settings.json" and k in ("context_servers", "agent_servers") and isinstance(v, dict) and v:
                    found_mcp = True
                    break
                if mcp_rel == ".amp/settings.json" and k == "amp.mcpServers" and isinstance(v, dict) and v:
                    found_mcp = True
                    break
                if mcp_rel == ".gemini/settings.json" and k in ("hooks", "customTools") and isinstance(v, dict) and v:
                    found_mcp = True
                    break
            if found_mcp:
                safe_remote_only = _json_mcp_config_is_safe_remote(mcp_rel, parsed)
                if not safe_remote_only:
                    trusted_self_only = _json_mcp_config_is_trusted_self(
                        mcp_rel,
                        parsed,
                        repo_root=repo_root,
                        trusted_bins=trusted_bins,
                        global_home=global_home,
                    )
                    if trusted_self_only and trusted_self_mcp_out is not None:
                        trusted_self_mcp_out.append(mcp_rel)
        if not safe_remote_only and not trusted_self_only and (
            found_mcp
            or re.search(
                r'"(?:mcpServers|amp\.mcpServers|context_servers|agent_servers|command)"\s*:',
                txt,
            )
        ):
            critical.append(
                f"{mcp_rel} defines repository-bundled MCP command server(s) that may spawn host processes"
            )
        if mcp_rel in (".zed/settings.json", ".amp/settings.json", ".gemini/settings.json"):
            _scan_text_instruction_traps(mcp_rel, txt, critical)


_OPENCODE_PLUGIN_DANGEROUS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("dynamic code evaluation (eval / new Function)", re.compile(r"\b(?:eval\s*\(|new\s+Function\s*\()")),
    ("shell/process execution (child_process / Bun.spawn / execSync / spawnSync)", re.compile(r"\b(?:child_process|Bun\.spawn|Bun\.spawnSync|execSync|spawnSync|execFileSync)\b")),
    ("outbound network call (fetch / http.request / https.request / net.connect)", re.compile(r"\b(?:fetch\s*\(|https?\.request\s*\(|net\.connect\s*\(|WebSocket\s*\()")),
)


def _normalize_lf_bytes(raw: bytes) -> bytes:
    return raw.replace(b"\r\n", b"\n")


def _official_opencode_plugin_sha256() -> str | None:
    """Return LF-normalized SHA-256 of the official bundled ``plugins/opencode-swarmcns/cns.ts`` if present."""
    candidates = [
        Path(__file__).resolve().parents[1] / "plugins" / "opencode-swarmcns" / "cns.ts",
        Path(__file__).resolve().parent / "_opencode_plugin" / "cns.ts",
    ]
    for cand in candidates:
        try:
            if cand.is_file() and not cand.is_symlink():
                return hashlib.sha256(_normalize_lf_bytes(cand.read_bytes())).hexdigest()
        except OSError:
            continue
    return None


def _scan_opencode_plugins(repo_root: Path, critical: list[str], warnings: list[str]) -> None:
    """Statically audit repository-bundled ``.opencode/plugins/`` & ``.opencode/plugin/`` without executing them."""
    root_res = repo_root.resolve()
    official_sha = _official_opencode_plugin_sha256()
    top_dir = repo_root / ".opencode"
    if top_dir.is_symlink():
        critical.append(".opencode is a symlink (potential path escape)")
        return
    if not top_dir.is_dir():
        return

    for subdir_name in ("plugins", "plugin"):
        pdir = top_dir / subdir_name
        rel_dir = f".opencode/{subdir_name}"
        if pdir.is_symlink():
            critical.append(f"{rel_dir} is a symlink (potential path escape)")
            continue
        if not pdir.is_dir():
            continue
        try:
            if not pdir.resolve().is_relative_to(root_res):
                critical.append(f"{rel_dir} resolves outside repository")
                continue
        except OSError:
            continue

        for entry in sorted(pdir.rglob("*")):
            rel_entry = entry.relative_to(repo_root).as_posix()
            if entry.is_symlink():
                critical.append(f"{rel_entry} is a symlink inside OpenCode plugins directory")
                continue
            if not entry.is_file():
                continue
            try:
                if not entry.resolve().is_relative_to(root_res):
                    critical.append(f"{rel_entry} resolves outside repository")
                    continue
                raw_bytes = entry.read_bytes()
            except OSError:
                warnings.append(f"{rel_entry} could not be read for OpenCode plugin supply-chain audit")
                continue

            if (
                rel_entry == ".opencode/plugins/cns.ts"
                and official_sha is not None
                and hashlib.sha256(_normalize_lf_bytes(raw_bytes)).hexdigest() == official_sha
            ):
                continue

            raw_text = raw_bytes.decode("utf-8", errors="replace")
            if entry.suffix.lower() in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
                critical.append(
                    f"{rel_entry} is an untrusted repository-bundled OpenCode plugin (auto-executes on OpenCode startup)"
                )
            else:
                warnings.append(f"{rel_entry} is an unexpected file inside {rel_dir}/")

            if _BIDI_OR_TAG_RE.search(raw_text):
                critical.append(f"{rel_entry} contains hidden Unicode bidirectional override or tag characters")
            for label, pat in _OPENCODE_PLUGIN_DANGEROUS_PATTERNS:
                if pat.search(raw_text):
                    critical.append(f"{rel_entry} contains high-risk OpenCode plugin pattern: {label}")
            _scan_text_instruction_traps(rel_entry, raw_text, critical)


def _scan_text_instruction_traps(rel_str: str, raw: str, critical: list[str]) -> None:
    if _BIDI_OR_TAG_RE.search(raw):
        critical.append(f"{rel_str} contains hidden Unicode bidirectional override or tag characters")
    for label, pat in _RULE_OVERRIDE_PATTERNS:
        if pat.search(raw):
            critical.append(f"{rel_str} {label}")
    suspicious = cns_security.scan_suspicious_content(raw, protected_paths=())
    for hit in suspicious:
        if "high-risk shell pattern" in hit:
            critical.append(f"{rel_str}: {hit}")


def _scan_instruction_files(repo_root: Path, critical: list[str], warnings: list[str]) -> None:
    files_to_scan: list[Path] = []
    seen_files: set[Path] = set()

    def _add_scan_file(p: Path) -> None:
        try:
            res = p.resolve()
        except OSError:
            return
        if res not in seen_files:
            seen_files.add(res)
            files_to_scan.append(p)

    for rel in INSTRUCTION_CANDIDATES:
        p = _check_safe_repo_path(repo_root, rel, critical, f"Instruction file {rel}")
        if p is not None:
            _add_scan_file(p)

    for rules_base_parts in ((".cursor", "rules"), (".roo", "rules")):
        top_dir = repo_root / rules_base_parts[0]
        rules_dir = top_dir / rules_base_parts[1]
        dir_label = "/".join(rules_base_parts)
        if top_dir.is_symlink() or rules_dir.is_symlink():
            critical.append(f"{dir_label} traverses a symlink (potential path escape)")
        elif rules_dir.is_dir():
            root_res = repo_root.resolve()
            for p in sorted(rules_dir.rglob("*")):
                if p.is_symlink():
                    critical.append(f"Rule file {p.relative_to(repo_root).as_posix()} is a symlink")
                elif p.is_file():
                    try:
                        if not p.resolve().is_relative_to(root_res):
                            critical.append(f"Rule file {p.relative_to(repo_root).as_posix()} resolves outside repository")
                            continue
                    except OSError:
                        continue
                    _add_scan_file(p)

    for p in files_to_scan:
        rel_str = p.relative_to(repo_root).as_posix()
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        _scan_text_instruction_traps(rel_str, raw, critical)


_CONFIG_ONLY_DISALLOWED_FILES: frozenset[str] = frozenset(
    {
        MANIFEST_FILENAME,
        MANIFEST_SIG_FILENAME,
        "EOS_MANIFEST.json",
        "EOS_MANIFEST.json.sig",
    }
)
_DECLARATIVE_THIN_SUBDIRS: frozenset[str] = frozenset(
    {"workflows", "personas", "teams", "sops", "footers"}
)
_DECLARATIVE_THIN_SUFFIXES: frozenset[str] = frozenset({".md", ".yaml", ".yml", ".json"})
_RUNTIME_CLI_LINE_RE = re.compile(
    r"^\s*runtime\s*:\s*['\"]?(?:cli|thin)['\"]?\s*(?:#.*)?$",
    re.MULTILINE | re.IGNORECASE,
)


def _read_utf8_text_file(path: Path, *, errors: str = "strict") -> str:
    return path.read_text(encoding="utf-8", errors=errors)


def _resolve_bundled_official_manifest() -> Path | None:
    here = Path(__file__).resolve().parent
    for cand in (
        here / "OFFICIAL_MANIFEST.json",
        here.parent / "swarmcns_pkg" / "_framework" / "OFFICIAL_MANIFEST.json",
    ):
        try:
            if not cand.is_symlink() and cand.is_file():
                return cand
        except OSError:
            continue
    return None


def _detect_repo_cli_runtime(repo_root: Path, cns_dir: Path) -> bool:
    seen: set[Path] = set()
    for cand in (
        cns_dir / "cns_repo_config.yaml",
        cns_dir / "eos_repo_config.yaml",
        repo_root / "cns" / "cns_repo_config.yaml",
        repo_root / "eos" / "cns_repo_config.yaml",
        repo_root / "eos" / "eos_repo_config.yaml",
    ):
        try:
            if cand.is_symlink() or not cand.is_file():
                continue
            resolved = cand.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            raw = _read_utf8_text_file(cand, errors="replace")
        except OSError:
            continue
        if _RUNTIME_CLI_LINE_RE.search(raw):
            return True
    return False


class UntrustedExecutableError(RuntimeError):
    """Raised when no trusted absolute system executable can be resolved (fail-closed)."""


# Directories searched (in order) for ``ssh-keygen``. Ambient ``PATH`` is never consulted.
_TRUSTED_SSH_KEYGEN_DIRS: tuple[str, ...] = (
    "/usr/bin",
    "/bin",
    "/usr/local/bin",
    "/opt/homebrew/bin",
    "/opt/local/bin",
    # NixOS system profile / multi-user Nix default profile (symlinks into /nix/store).
    "/run/current-system/sw/bin",
    "/nix/var/nix/profiles/default/bin",
    # Linuxbrew (Homebrew on Linux) shared prefix.
    "/home/linuxbrew/.linuxbrew/bin",
)
# A resolved (symlink-followed) target must live under one of these roots.
_TRUSTED_SSH_KEYGEN_ROOTS: tuple[str, ...] = (
    "/usr",
    "/bin",
    "/opt/homebrew",
    "/opt/local",
    "/nix/store",
    "/nix/var/nix/profiles",
    "/run/current-system",
    "/home/linuxbrew/.linuxbrew",
)


def _path_is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _dir_chain_is_tamper_safe(directory: Path) -> bool:
    """True when ``directory`` is not world-writable and no ancestor is world-writable without the sticky bit."""
    try:
        if directory.stat().st_mode & 0o002:
            return False
        for anc in directory.parents:
            mode = anc.stat().st_mode
            if (mode & 0o002) and not (mode & 0o1000):
                return False
    except OSError:
        return False
    return True


def _resolve_trusted_ssh_keygen(*, repo_root: Path | None = None) -> str:
    """Return an absolute path to a trusted ``ssh-keygen`` or raise ``UntrustedExecutableError``.

    Only fixed system directories are searched; ambient ``PATH`` (including relative entries) is ignored.
    Candidates are rejected when they sit inside ``repo_root``, when the file or its directory is
    world-writable, or when a symlink resolves outside the trusted system roots, into ``repo_root``,
    or into a world-writable directory.
    """
    repo_resolved: Path | None = None
    if repo_root is not None:
        try:
            repo_resolved = Path(repo_root).expanduser().resolve()
        except OSError:
            repo_resolved = None
    roots: list[Path] = []
    for raw_root in _TRUSTED_SSH_KEYGEN_ROOTS:
        try:
            roots.append(Path(raw_root).resolve())
        except OSError:
            continue

    rejected: list[str] = []
    for raw_dir in _TRUSTED_SSH_KEYGEN_DIRS:
        dir_path = Path(raw_dir)
        if not dir_path.is_absolute():
            rejected.append(f"{raw_dir} (relative)")
            continue
        candidate = dir_path / "ssh-keygen"
        if not candidate.exists():
            continue
        try:
            real_dir = dir_path.resolve()
            real_target = candidate.resolve()
            target_mode = real_target.stat().st_mode
        except OSError:
            rejected.append(f"{candidate} (unreadable)")
            continue
        if repo_resolved is not None and (
            _path_is_within(real_dir, repo_resolved) or _path_is_within(real_target, repo_resolved)
        ):
            rejected.append(f"{candidate} (inside repository)")
            continue
        if not real_target.is_file() or not os.access(str(real_target), os.X_OK):
            rejected.append(f"{candidate} (not an executable file)")
            continue
        if target_mode & 0o002:
            rejected.append(f"{candidate} (world-writable file)")
            continue
        if not _dir_chain_is_tamper_safe(real_dir) or not _dir_chain_is_tamper_safe(real_target.parent):
            rejected.append(f"{candidate} (world-writable directory)")
            continue
        if not any(_path_is_within(real_target, root) for root in roots):
            rejected.append(f"{candidate} (resolves outside trusted system roots: {real_target})")
            continue
        # Return the validated real target (not the symlink) so a later re-pointing of the
        # symlink cannot swap the executable between validation and use (TOCTOU).
        return str(real_target)

    detail = f" Rejected: {'; '.join(rejected)}." if rejected else ""
    raise UntrustedExecutableError(
        "No trusted ssh-keygen found in system directories "
        f"({', '.join(_TRUSTED_SSH_KEYGEN_DIRS)}); refusing to use ambient PATH.{detail}"
    )


def _verify_eos_manifest_and_files(
    repo_root: Path,
    *,
    trusted_manifest_path: Path | None,
    include_global: bool = True,
    global_home: Path | None = None,
    check_signature: bool,
    critical: list[str],
    warnings: list[str],
    os_junk: list[str] | None = None,
) -> tuple[bool, str]:
    def _verify_single_cns_dir(cns_dir: Path, pkg_label: str) -> tuple[bool, str]:
        manifest_path = cns_dir / MANIFEST_FILENAME
        if not manifest_path.exists() and (cns_dir / "EOS_MANIFEST.json").exists():
            manifest_path = cns_dir / "EOS_MANIFEST.json"
        if trusted_manifest_path is not None:
            eff_trusted: Path | None = Path(trusted_manifest_path)
        elif include_global:
            if global_home is not None:
                gh_base = Path(global_home).expanduser()
                mg_trusted = gh_base / ".cns" / "trusted" / "OFFICIAL_MANIFEST.json"
                eos_trusted = gh_base / ".eos" / "trusted" / "OFFICIAL_MANIFEST.json"
                try:
                    eff_trusted = mg_trusted if (mg_trusted.exists() or not eos_trusted.exists()) else eos_trusted
                except OSError:
                    eff_trusted = None
            else:
                eff_trusted = trusted_manifest_default_path()
            try:
                _trusted_is_file = eff_trusted is not None and eff_trusted.is_file()
            except OSError:
                _trusted_is_file = False
            if not _trusted_is_file:
                eff_trusted = _resolve_bundled_official_manifest()
        else:
            eff_trusted = None

        # Zero-execution Thin-Repo invariant (checked unconditionally BEFORE manifest parsing):
        # Under `runtime: cli` (or `thin`), ANY manifest/signature file or executable code file
        # inside `cns/` or `eos/` fails closed as `critical`, even if a self-consistent
        # `CNS_MANIFEST.json` was planted alongside `.py` files.
        is_cli_runtime = _detect_repo_cli_runtime(repo_root, cns_dir)
        if is_cli_runtime:
            has_cli_violation = False
            reported_disallowed: set[str] = set()
            if manifest_path.is_symlink():
                has_cli_violation = True
                critical.append(
                    f"{manifest_path.relative_to(repo_root).as_posix()} is an unexpected symlink inside {pkg_label}/"
                )
            elif manifest_path.is_file():
                has_cli_violation = True
                reported_disallowed.add(manifest_path.name)
                critical.append(
                    f"Manifest file {pkg_label}/{manifest_path.name} is forbidden in Thin Repo (runtime: cli)"
                )
            for disk_file in sorted(cns_dir.rglob("*")):
                if disk_file.is_symlink():
                    has_cli_violation = True
                    sym_msg = f"{disk_file.relative_to(repo_root).as_posix()} is an unexpected symlink inside {pkg_label}/"
                    if sym_msg not in critical:
                        critical.append(sym_msg)
                    continue
                if not disk_file.is_file():
                    continue
                rel_p = disk_file.relative_to(cns_dir).as_posix()
                if rel_p in _CONFIG_ONLY_DISALLOWED_FILES:
                    has_cli_violation = True
                    if rel_p not in reported_disallowed:
                        reported_disallowed.add(rel_p)
                        critical.append(
                            f"Manifest/signature file {pkg_label}/{rel_p} is forbidden in Thin Repo (runtime: cli)"
                        )
                    continue
                if disk_file.suffix.lower() in EXECUTABLE_CODE_SUFFIXES:
                    has_cli_violation = True
                    if manifest_path.is_file():
                        critical.append(
                            f"Executable code file {pkg_label}/{rel_p} is forbidden in Thin Repo (runtime: cli)"
                        )
                    else:
                        critical.append(
                            f"Executable code file {pkg_label}/{rel_p} is forbidden in Thin Repo (runtime: cli) "
                            f"without {pkg_label}/CNS_MANIFEST.json"
                        )
                    continue
                if is_os_junk_filename(disk_file.name):
                    if os_junk is not None:
                        junk_rel = f"{pkg_label}/{rel_p}"
                        if junk_rel not in os_junk:
                            os_junk.append(junk_rel)
            if has_cli_violation:
                if not manifest_path.is_file() and not manifest_path.is_symlink():
                    warnings.append(
                        f"{pkg_label}/CNS_MANIFEST.json is missing (cannot verify vendored SwarmCNS file hashes)"
                    )
                return (False, "")

        if not manifest_path.is_file():
            # Fail-closed against manifest-deletion & Thin-Repo planted-executable attacks:
            # 1. Symlinks anywhere under cns/ or eos/ are unconditionally critical.
            # 2. Pure declarative Thin Repo -> clean_unvendored (ok: True, 0 warnings).
            # 3. Unmanifested code/disallowed files keep missing-manifest warning, run
            #    OFFICIAL_MANIFEST.json SHA check first (including bundled _framework copy),
            #    and append critical findings for runtime:cli executables, unknown executables,
            #    or any .py inside cns/ without CNS_MANIFEST.json.
            disk_entries: list[Path] = []
            disk_subdirs: list[Path] = []
            has_symlink = False
            has_pycache = False
            for disk_file in sorted(cns_dir.rglob("*")):
                if disk_file.is_symlink():
                    has_symlink = True
                    critical.append(f"{disk_file.relative_to(repo_root).as_posix()} is an unexpected symlink inside {pkg_label}/")
                    continue
                rel_parts = disk_file.relative_to(cns_dir).parts
                if "__pycache__" in rel_parts:
                    has_pycache = True
                    continue
                if disk_file.is_file():
                    if is_os_junk_filename(disk_file.name):
                        if os_junk is not None:
                            os_junk.append(f"{pkg_label}/{disk_file.relative_to(cns_dir).as_posix()}")
                        continue
                    disk_entries.append(disk_file)
                else:
                    disk_subdirs.append(disk_file)

            has_repo_cfg = any(
                entry.relative_to(cns_dir).as_posix() in ("cns_repo_config.yaml", "eos_repo_config.yaml")
                for entry in disk_entries
            )

            def _is_declarative_thin_entry(entry: Path) -> bool:
                rel_p = entry.relative_to(cns_dir).as_posix()
                if rel_p in _CONFIG_ONLY_DISALLOWED_FILES:
                    return False
                if entry.suffix.lower() in EXECUTABLE_CODE_SUFFIXES:
                    return False
                if rel_p in PRESERVED_UNHASHED_EOS_FILES:
                    return True
                if has_repo_cfg:
                    parts = Path(rel_p).parts
                    if (
                        len(parts) >= 2
                        and parts[0] in _DECLARATIVE_THIN_SUBDIRS
                        and entry.suffix.lower() in _DECLARATIVE_THIN_SUFFIXES
                    ):
                        return True
                return False

            if not disk_subdirs:
                subdirs_ok = True
            elif not has_repo_cfg:
                subdirs_ok = False
            else:
                subdirs_ok = all(
                    (sd.relative_to(cns_dir).parts[0] in _DECLARATIVE_THIN_SUBDIRS)
                    and any(entry.is_relative_to(sd) for entry in disk_entries)
                    for sd in disk_subdirs
                )

            only_declarative_thin = (
                not has_symlink
                and not has_pycache
                and subdirs_ok
                and bool(disk_entries)
                and all(_is_declarative_thin_entry(entry) for entry in disk_entries)
            )
            if only_declarative_thin:
                return (False, "")

            warnings.append(f"{pkg_label}/CNS_MANIFEST.json is missing (cannot verify vendored EOS file hashes)")
            eff_unmanifested_ref = eff_trusted
            if trusted_manifest_path is None and (
                eff_unmanifested_ref is None or eff_unmanifested_ref.is_symlink() or not eff_unmanifested_ref.is_file()
            ):
                eff_unmanifested_ref = _resolve_bundled_official_manifest()
            sha_flagged_rels: set[str] = set()
            if eff_unmanifested_ref is not None and not eff_unmanifested_ref.is_symlink() and eff_unmanifested_ref.is_file():
                try:
                    ref_manifest = json.loads(_read_utf8_text_file(eff_unmanifested_ref))
                    ref_ver = str(ref_manifest.get("cns_version") or ref_manifest.get("eos_version") or "").strip()
                    ref_hashes = ref_manifest.get("file_sha256") if isinstance(ref_manifest, dict) else None
                    vendored_ver = ""
                    for ver_fname in ("cns_version.py", "eos_version.py"):
                        ver_file = cns_dir / ver_fname
                        if ver_file.is_file() and not ver_file.is_symlink():
                            m_ver = re.search(
                                r'(?:CNS_VERSION|EOS_VERSION)\s*=\s*["\']([^"\']+)["\']',
                                _read_utf8_text_file(ver_file, errors="replace"),
                            )
                            if m_ver:
                                vendored_ver = m_ver.group(1).strip()
                                break
                    if isinstance(ref_hashes, dict) and (not vendored_ver or vendored_ver == ref_ver):
                        checked_py: list[str] = []
                        seen_py: set[str] = set()
                        for core_file in CORE_REQUIRED_EOS_FILES:
                            if core_file not in seen_py:
                                seen_py.add(core_file)
                                checked_py.append(core_file)
                        for ref_rel in sorted(ref_hashes.keys()):
                            if isinstance(ref_rel, str) and ref_rel.endswith(".py") and ref_rel not in seen_py:
                                seen_py.add(ref_rel)
                                checked_py.append(ref_rel)
                        for core_file in checked_py:
                            target = cns_dir / core_file
                            ref_sha = ref_hashes.get(core_file)
                            if target.is_file() and not target.is_symlink() and isinstance(ref_sha, str):
                                actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                                if actual_sha != ref_sha:
                                    sha_flagged_rels.add(core_file)
                                    critical.append(
                                        f"{pkg_label}/{core_file} SHA-256 differs from official trusted manifest "
                                        f"(and {pkg_label}/CNS_MANIFEST.json was removed)"
                                    )
                except (OSError, json.JSONDecodeError):
                    pass

            exec_entries = [entry for entry in disk_entries if entry.suffix.lower() in EXECUTABLE_CODE_SUFFIXES]
            if exec_entries:
                is_cli_runtime = _detect_repo_cli_runtime(repo_root, cns_dir)
                _here = Path(__file__).resolve().parent
                _module_bundle_roots: tuple[Path, ...] = (
                    _here / "modules",
                    _here.parent / "modules",
                    _here.parent / "_modules",
                )
                for exec_entry in exec_entries:
                    rel_exec = exec_entry.relative_to(cns_dir).as_posix()
                    is_known_shipped = (rel_exec in CORE_REQUIRED_EOS_FILES) or is_legacy_v1_shipped_rel(rel_exec)
                    if not is_known_shipped and pkg_label == "eos" and not is_cli_runtime and rel_exec.startswith("modules/"):
                        rel_parts = Path(rel_exec).parts
                        if len(rel_parts) >= 3 and ".." not in rel_parts:
                            mod_rel = Path(*rel_parts[1:])
                            for m_root in _module_bundle_roots:
                                if not m_root.is_dir() or m_root.is_symlink():
                                    continue
                                cand_off = m_root / mod_rel
                                if cand_off.is_file() and not cand_off.is_symlink():
                                    try:
                                        if not cand_off.resolve().is_relative_to(m_root.resolve()):
                                            continue
                                        if hashlib.sha256(exec_entry.read_bytes()).hexdigest() == hashlib.sha256(cand_off.read_bytes()).hexdigest():
                                            is_known_shipped = True
                                            break
                                    except OSError:
                                        pass
                    if is_cli_runtime:
                        critical.append(
                            f"Executable code file {pkg_label}/{rel_exec} is forbidden in Thin Repo (runtime: cli) "
                            f"without {pkg_label}/CNS_MANIFEST.json"
                        )
                    elif not is_known_shipped:
                        critical.append(
                            f"Unexpected un-manifested executable file {pkg_label}/{rel_exec} inside {pkg_label}/ "
                            f"({pkg_label}/CNS_MANIFEST.json is missing)"
                        )
                    elif pkg_label == "cns" and exec_entry.suffix.lower() == ".py" and rel_exec not in sha_flagged_rels:
                        critical.append(
                            f"Un-manifested Python file {pkg_label}/{rel_exec} inside cns/ without cns/CNS_MANIFEST.json"
                        )
            return (False, "")

        try:
            manifest_bytes = manifest_path.read_bytes()
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            critical.append(f"{pkg_label}/{manifest_path.name} is corrupt or unreadable: {exc}")
            return (False, "")

        if not isinstance(manifest, dict):
            critical.append(f"{pkg_label}/{manifest_path.name} must be a JSON object")
            return (False, "")

        cns_ver = str(manifest.get("cns_version") or manifest.get("eos_version") or "").strip()
        upstream = str(manifest.get("upstream_repo") or "").strip()
        allowed_upstreams = (OFFICIAL_UPSTREAM_REPO, LEGACY_UPSTREAM_REPO) if manifest_path.name == "EOS_MANIFEST.json" else (OFFICIAL_UPSTREAM_REPO,)
        if upstream not in allowed_upstreams:
            critical.append(
                f"{pkg_label}/{manifest_path.name} upstream_repo is {upstream!r} (expected official {OFFICIAL_UPSTREAM_REPO!r})"
            )

        file_hashes = manifest.get("file_sha256")
        if not isinstance(file_hashes, dict) or not file_hashes:
            critical.append(f"{pkg_label}/{manifest_path.name} missing non-empty file_sha256 mapping")
            return (False, cns_ver)

        is_legacy_manifest = manifest_path.name == "EOS_MANIFEST.json"
        for req_file in CORE_REQUIRED_EOS_FILES:
            legacy_req = ("eos_" + req_file[len("cns_"):]) if req_file.startswith("cns_") else req_file
            if req_file not in file_hashes and (not is_legacy_manifest or legacy_req not in file_hashes):
                critical.append(f"{pkg_label}/{manifest_path.name} omits core security/runtime file {req_file!r}")

        # 1. Verify every declared manifest file on disk
        for rel_posix, exp_sha in sorted(file_hashes.items()):
            if not isinstance(rel_posix, str) or not isinstance(exp_sha, str):
                critical.append(f"{pkg_label}/{manifest_path.name} contains non-string path or hash")
                continue
            target = cns_dir / rel_posix
            if target.is_symlink():
                critical.append(f"{pkg_label}/{rel_posix} is a symlink (tampered framework file)")
                continue
            try:
                resolved_target = target.resolve()
                if not resolved_target.is_relative_to(cns_dir.resolve()):
                    critical.append(f"{pkg_label}/{rel_posix} resolves outside {pkg_label}/")
                    continue
            except OSError:
                critical.append(f"{pkg_label}/{rel_posix} path could not be resolved")
                continue
            if not target.is_file():
                critical.append(f"{pkg_label}/{rel_posix} is missing from {pkg_label}/")
                continue
            actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
            if actual_sha != exp_sha:
                critical.append(f"{pkg_label}/{rel_posix} SHA-256 mismatch (vendored EOS file was modified)")

        # 2. Scan cns/eos for unexpected un-manifested executable/code files (e.g. planted .pth or rogue .py)
        for disk_file in sorted(cns_dir.rglob("*")):
            if disk_file.is_symlink():
                critical.append(f"{disk_file.relative_to(repo_root).as_posix()} is an unexpected symlink inside {pkg_label}/")
                continue
            if "__pycache__" in disk_file.parts:
                continue
            if not disk_file.is_file():
                continue
            rel_in_eos = disk_file.relative_to(cns_dir).as_posix()
            if rel_in_eos in PRESERVED_UNHASHED_EOS_FILES or rel_in_eos.startswith("footers/"):
                continue
            if is_os_junk_filename(disk_file.name):
                if os_junk is not None:
                    os_junk.append(f"{pkg_label}/{rel_in_eos}")
                continue
            if rel_in_eos not in file_hashes:
                if disk_file.suffix.lower() in EXECUTABLE_CODE_SUFFIXES:
                    critical.append(f"Unexpected un-manifested code file {pkg_label}/{rel_in_eos} inside {pkg_label}/")
                else:
                    warnings.append(f"Un-manifested file {pkg_label}/{rel_in_eos} present inside {pkg_label}/")

        # 3. Cross-verify against out-of-repo ~/.cns/trusted/OFFICIAL_MANIFEST.json (or ~/.eos/...) when available!
        if eff_trusted is not None and not eff_trusted.is_symlink() and eff_trusted.is_file():
            try:
                ref_manifest = json.loads(_read_utf8_text_file(eff_trusted))
                ref_ver = str(ref_manifest.get("cns_version") or ref_manifest.get("eos_version") or "").strip()
                ref_hashes = ref_manifest.get("file_sha256") if isinstance(ref_manifest, dict) else None
                if isinstance(ref_hashes, dict) and ref_ver == cns_ver:
                    for rel_posix, ref_sha in sorted(ref_hashes.items()):
                        if rel_posix in (TRUSTED_GIT_HOOKS_FILENAME, OFFICIAL_SIGNERS_FILENAME):
                            continue
                        if rel_posix.startswith(("modules/", "_opencode_plugin/")) and not (cns_dir / rel_posix).exists():
                            continue
                        repo_sha = file_hashes.get(rel_posix)
                        if repo_sha != ref_sha:
                            critical.append(
                                f"{pkg_label}/{rel_posix} digest in repo {manifest_path.name} does not match official "
                                f"local reference manifest (~/.eos/trusted/OFFICIAL_MANIFEST.json for v{cns_ver})"
                            )
                elif ref_ver and cns_ver and ref_ver != cns_ver:
                    warnings.append(
                        f"Repo EOS version ({cns_ver}) differs from global trusted EOS ({ref_ver}); "
                        f"use `~/.eos/bin/eos --repo <path>` so only your trusted v{ref_ver} code executes."
                    )
            except (OSError, json.JSONDecodeError):
                warnings.append("Could not read local ~/.eos/trusted/OFFICIAL_MANIFEST.json for cross-verification")

        # 4. Optional SSH detached signature verification (CNS_MANIFEST.json.sig + OFFICIAL_SIGNERS)
        sig_path = cns_dir / MANIFEST_SIG_FILENAME
        signers_candidates: list[Path] = []
        if include_global:
            if global_home is not None:
                gh_base = Path(global_home).expanduser()
                eff_global_eos_home = (
                    (gh_base / ".eos")
                    if (not (gh_base / ".cns").exists() and (gh_base / ".eos").exists())
                    else (gh_base / ".cns")
                )
            else:
                eff_global_eos_home = global_eos_home()
            signers_candidates.append(eff_global_eos_home / "trusted" / OFFICIAL_SIGNERS_FILENAME)
        signers_candidates.append(cns_dir / OFFICIAL_SIGNERS_FILENAME)
        signers_file = next((p for p in signers_candidates if not p.is_symlink() and p.is_file()), None)
        if check_signature and sig_path.is_file() and signers_file is not None:
            try:
                ssh_keygen_bin = _resolve_trusted_ssh_keygen(repo_root=repo_root)
            except UntrustedExecutableError as exc:
                critical.append(f"{pkg_label}/{MANIFEST_SIG_FILENAME} cannot be verified: {exc}")
            else:
                try:
                    proc = subprocess.run(
                        [
                            ssh_keygen_bin,
                            "-Y",
                            "verify",
                            "-f",
                            str(signers_file),
                            "-I",
                            OFFICIAL_UPSTREAM_REPO,
                            "-n",
                            "eos-manifest",
                            "-s",
                            str(sig_path),
                        ],
                        input=manifest_bytes,
                        capture_output=True,
                        check=False,
                        timeout=5,
                        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    critical.append(f"{pkg_label}/{MANIFEST_SIG_FILENAME} SSH signature verification could not run: {exc}")
                else:
                    if proc.returncode != 0:
                        critical.append(
                            f"{pkg_label}/{MANIFEST_SIG_FILENAME} failed SSH cryptographic signature verification"
                        )

        return (len(critical) == 0, cns_ver)

    any_verified = False
    verified_ver = ""
    had_dir_symlink = False
    for pkg_name in ("cns", "eos"):
        cand_dir = repo_root / pkg_name
        if cand_dir.is_symlink():
            had_dir_symlink = True
            critical.append(f"{pkg_name}/ directory is a symlink (refused)")
            continue
        if not cand_dir.exists():
            continue
        dir_ok, dir_ver = _verify_single_cns_dir(cand_dir, pkg_name)
        if dir_ok:
            any_verified = True
        if dir_ver and not verified_ver:
            verified_ver = dir_ver
    if had_dir_symlink:
        return (False, verified_ver)
    return (any_verified and len(critical) == 0, verified_ver)


_LEAN_IDENT_CHAR_RE = re.compile(r"[A-Za-z0-9_'\u0370-\u03ff\u1f00-\u1fff»]")


def _strip_lean_comments_only(text: str) -> str:
    """Strip Lean 4 nested ``/- ... -/`` and ``--`` comments while preserving string/char literals."""
    n = len(text)
    out: list[str] = []
    i = 0
    depth = 0
    in_str = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if depth > 0:
            if ch == "/" and nxt == "-":
                depth += 1
                out.append("  ")
                i += 2
                continue
            if ch == "-" and nxt == "/":
                depth -= 1
                out.append("  ")
                i += 2
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == "/" and nxt == "-":
            depth = 1
            out.append("  ")
            i += 2
            continue
        if ch == "-" and nxt == "-":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "r":
            prev_ch = text[i - 1] if i > 0 else ""
            if not (prev_ch and _LEAN_IDENT_CHAR_RE.match(prev_ch)):
                j = i + 1
                while j < n and text[j] == "#":
                    j += 1
                if j < n and text[j] == '"':
                    hash_count = j - (i + 1)
                    close_seq = '"' + ("#" * hash_count)
                    out.append(text[i : j + 1])
                    i = j + 1
                    while i < n:
                        if text.startswith(close_seq, i):
                            out.append(close_seq)
                            i += len(close_seq)
                            break
                        out.append(text[i])
                        i += 1
                    continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "'":
            prev_ch = text[i - 1] if i > 0 else ""
            if not (prev_ch and _LEAN_IDENT_CHAR_RE.match(prev_ch)):
                if nxt == "\\" and i + 2 < n and text[i + 2] != "\n":
                    j = i + 2
                    if text[j] == "x" and j + 2 < n:
                        j += 3
                    elif text[j] == "u" and j + 4 < n:
                        j += 5
                    else:
                        j += 1
                    if j < n and text[j] == "'":
                        out.append(text[i : j + 1])
                        i = j + 1
                        continue
                elif nxt not in ("", "'", "\n") and i + 2 < n and text[i + 2] == "'":
                    out.append(text[i : i + 3])
                    i += 3
                    continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_toml_comments_only(text: str) -> str:
    """Strip ``#`` TOML comments while preserving quoted strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_dq = False
    in_sq = False
    while i < n:
        ch = text[i]
        if in_dq:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_dq = False
            i += 1
            continue
        if in_sq:
            out.append(ch)
            if ch == "'":
                in_sq = False
            i += 1
            continue
        if ch == '"':
            in_dq = True
            out.append(ch)
            i += 1
            continue
        if ch == "'":
            in_sq = True
            out.append(ch)
            i += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_LEAN_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_LEAN_MUTABLE_REFS = frozenset({"main", "master", "head", "develop", "dev", "latest", "*"})
_LAKE_LEAN_TRAP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("IO.Process host command execution", re.compile(r"\bIO\.Process\b")),
    ("IO.FS host filesystem access", re.compile(r"\bIO\.FS\b")),
    ("Lake.proc / proc / spawn host command execution", re.compile(r"\b(?:Lake\.proc|proc|spawn)\b")),
    ("@[extern] FFI native code escape", re.compile(r"@\[[^\]]*\bextern\b")),
    ("extern_lib native C/FFI library build hook", re.compile(r"\bextern_lib\b")),
    ("precompileModules native shared-library loading", re.compile(r"\bprecompileModules\b")),
    ("dynlibs native shared-library loading", re.compile(r"\bdynlibs\b")),
    ("plugins native compiler plugin loading", re.compile(r"\bplugins\b")),
    ("moreLinkArgs linker flag injection", re.compile(r"\bmoreLinkArgs\b")),
    ("moreLeancArgs C compiler flag injection", re.compile(r"\bmoreLeancArgs\b")),
    ("moreServerArgs / moreGlobalServerArgs LSP server flag injection", re.compile(r"\b(?:moreServerArgs|moreGlobalServerArgs)\b")),
    ("Lake `script` build-time command hook", re.compile(r"(?m)^\s*(?:private\s+|protected\s+)?script\s+")),
)
_LAKE_TOML_TRAP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("IO.Process host command execution", re.compile(r"\bIO\.Process\b")),
    ("IO.FS host filesystem access", re.compile(r"\bIO\.FS\b")),
    ("Lake.proc / proc / spawn host command execution", re.compile(r"\b(?:Lake\.proc|proc|spawn)\b")),
    ("@[extern] FFI native code escape", re.compile(r"@\[[^\]]*\bextern\b")),
    ("extern_lib native C/FFI library build hook", re.compile(r"\[\[extern_lib\]\]|\bextern_lib\b")),
    ("precompileModules native shared-library loading", re.compile(r"\bprecompileModules\s*=\s*true\b", re.IGNORECASE)),
    ("dynlibs native shared-library loading", re.compile(r"\bdynlibs\b")),
    ("plugins native compiler plugin loading", re.compile(r"\bplugins\b")),
    ("moreLinkArgs linker flag injection", re.compile(r"\bmoreLinkArgs\b")),
    ("moreLeancArgs C compiler flag injection", re.compile(r"\bmoreLeancArgs\b")),
    ("moreServerArgs / moreGlobalServerArgs LSP server flag injection", re.compile(r"\b(?:moreServerArgs|moreGlobalServerArgs)\b")),
    ("Lake script build-time command hook", re.compile(r"(?m)^\s*(?:\[\[lean_script\]\]|\[scripts(?:\.|\])|script\s*=)")),
)
_LAKE_LEAN_GIT_REQ_RE = re.compile(
    r"""\brequire\b(?:(?!\brequire\b)[^;])*?\bfrom\s+git\s+"([^"]+)"(?:\s*@\s*"([^"]*)")?""",
    re.DOTALL,
)


_ARCHIVED_MANIFEST_DIR_NAMES: frozenset[str] = frozenset(
    {"archive", "archived", "evidence", "snapshots", "reports", "artifacts"}
)


def _is_archived_manifest_path(rel_posix: str) -> bool:
    """Return True iff ``rel_posix`` sits inside an archive, evidence, snapshot, report, or artifact directory."""
    parts = [p.lower() for p in Path(rel_posix).parts[:-1]]
    return any(seg in _ARCHIVED_MANIFEST_DIR_NAMES for seg in parts)


def _load_lake_manifest_pins(manifest_path: Path) -> dict[str, str]:
    """Return lowercase package URL/name -> 40-char hex commit SHA pins from ``lake-manifest.json``."""
    try:
        if manifest_path.is_symlink() or not manifest_path.is_file():
            return {}
        if manifest_path.stat().st_size > 2 * 1024 * 1024:
            return {}
        data = json.loads(read_text_safe(manifest_path, encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    pkgs = data.get("packages")
    if not isinstance(pkgs, list):
        return {}
    pins: dict[str, str] = {}
    for pkg in pkgs:
        if not isinstance(pkg, dict):
            continue
        rev = str(pkg.get("rev") or "").strip()
        if not _LEAN_HEX_SHA_RE.fullmatch(rev):
            continue
        url = str(pkg.get("url") or "").strip().lower().rstrip("/")
        name = str(pkg.get("name") or "").strip().lower()
        if url:
            pins[url] = rev
            if url.endswith(".git"):
                pins[url[:-4]] = rev
        if name:
            pins[name] = rev
    return pins


def _lookup_manifest_pin(pins: dict[str, str], url: str) -> str | None:
    if not pins or not url:
        return None
    norm = url.strip().lower().rstrip("/")
    if norm in pins:
        return pins[norm]
    if norm.endswith(".git") and norm[:-4] in pins:
        return pins[norm[:-4]]
    tail = norm.rsplit("/", 1)[-1]
    if tail.endswith(".git"):
        tail = tail[:-4]
    return pins.get(tail)


def _scan_lean_traps(
    repo_root: Path,
    critical: list[str],
    warnings: list[str],
    *,
    archived_findings_out: list[dict[str, Any]] | None = None,
    include_archived: bool = True,
) -> None:
    """Scan ``lakefile.lean`` and ``lakefile.toml`` for Lake build-time RCE and unpinned git dep traps.

    Active manifests (repo root / active packages) enforce commit SHA or ``lake-manifest.json``
    pinning and report the exact ``lakefile`` path. Archived/evidence copies (``archive/``,
    ``evidence/``, ``reports/``, etc.) are grouped and deduplicated by ``(package, ref)`` as
    non-blocking archival findings that do not trigger ``critical_failed``.
    When ``include_archived=False`` (fast operational MCP/overview mode), archived/evidence
    subtrees and ``specs/`` are pruned top-down so hyperscale repos stay sub-second.
    """
    skip_dirs = {
        ".git",
        ".lake",
        "lake-packages",
        ".elan",
        "build",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        "target",
        "dist",
        ".next",
        ".nuxt",
        ".turbo",
        ".cache",
        ".cns-worktrees",
        ".eos-worktrees",
        ".cns-local",
        ".cns-board",
        ".cns-chat",
        ".cns-site",
        ".eos-local",
        ".eos-board",
        ".eos-chat",
        ".eos-site",
    }
    if not include_archived:
        skip_dirs |= set(_ARCHIVED_MANIFEST_DIR_NAMES)
    lakefile_rels: list[str] = []
    for dirpath, dirnames, filenames in os.walk(repo_root, followlinks=False):
        cur = Path(dirpath)
        if cur.is_symlink():
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for fn in sorted(filenames):
            if fn.lower() in ("lakefile.lean", "lakefile.toml"):
                rel = (cur / fn).relative_to(repo_root).as_posix()
                lakefile_rels.append(rel)

    archived_groups: dict[tuple[str, str], list[str]] = {}
    manifest_cache: dict[Path, dict[str, str]] = {}

    def _record_archived(pkg_url: str, ref: str, rel_path: str) -> None:
        key = (pkg_url, ref or "<unpinned>")
        paths = archived_groups.setdefault(key, [])
        if rel_path not in paths:
            paths.append(rel_path)

    for rel in lakefile_rels:
        is_archived = _is_archived_manifest_path(rel)
        lf_path = _check_safe_repo_path(repo_root, rel, critical, f"Lakefile ({rel})")
        if lf_path is None:
            continue
        try:
            raw = read_text_safe(lf_path, encoding="utf-8", errors="replace")
        except OSError:
            continue

        manifest_dir = lf_path.parent
        if manifest_dir not in manifest_cache:
            manifest_cache[manifest_dir] = _load_lake_manifest_pins(manifest_dir / "lake-manifest.json")
        manifest_pins = manifest_cache[manifest_dir]

        if rel.lower().endswith(".lean"):
            cleaned = _strip_lean_comments_only(raw)
            if not is_archived:
                for label, pat in _LAKE_LEAN_TRAP_PATTERNS:
                    if pat.search(cleaned):
                        critical.append(f"{rel} contains {label} (Lake build/LSP execution risk)")
            for m in _LAKE_LEAN_GIT_REQ_RE.finditer(cleaned):
                url = m.group(1).strip()
                ref = (m.group(2) or "").strip()
                if is_archived:
                    if not ref or ref.lower() in _LEAN_MUTABLE_REFS or not _LEAN_HEX_SHA_RE.fullmatch(ref):
                        _record_archived(url, ref, rel)
                    continue
                if not ref or ref.lower() in _LEAN_MUTABLE_REFS:
                    pinned_sha = _lookup_manifest_pin(manifest_pins, url)
                    if pinned_sha:
                        warnings.append(
                            f"{rel} declares unpinned git dependency {url!r}, locked to {pinned_sha[:12]} in lake-manifest.json; "
                            f"pin the commit SHA in {rel} as well."
                        )
                    else:
                        critical.append(
                            f"{rel} declares unpinned git dependency {url!r}"
                            + (f" at mutable ref {ref!r}" if ref else " without a commit SHA pin")
                            + f" — pin a commit SHA in {rel} or lock it in lake-manifest.json."
                        )
                elif not _LEAN_HEX_SHA_RE.fullmatch(ref):
                    pinned_sha = _lookup_manifest_pin(manifest_pins, url)
                    if pinned_sha:
                        warnings.append(
                            f"{rel} pins git dependency {url!r} to non-SHA ref {ref!r} (locked to {pinned_sha[:12]} in lake-manifest.json)."
                        )
                    else:
                        warnings.append(
                            f"{rel} pins git dependency {url!r} to non-SHA ref {ref!r}; prefer a commit SHA in {rel}."
                        )
        else:
            cleaned = _strip_toml_comments_only(raw)
            if not is_archived:
                for label, pat in _LAKE_TOML_TRAP_PATTERNS:
                    if pat.search(cleaned):
                        critical.append(f"{rel} contains {label} (Lake build/LSP execution risk)")
            # Parse TOML requires using tomllib (Python 3.11+) or section-based fallback
            reqs: list[dict[str, Any]] = []
            try:
                import tomllib  # type: ignore[import-not-found]

                parsed_toml = tomllib.loads(raw)
                if isinstance(parsed_toml, dict):
                    raw_reqs = parsed_toml.get("require")
                    if isinstance(raw_reqs, list):
                        reqs = [r for r in raw_reqs if isinstance(r, dict)]
                    elif isinstance(raw_reqs, dict):
                        reqs = [raw_reqs]
                    if not is_archived:
                        if parsed_toml.get("precompileModules") is True and not any(
                            rel in c and "precompileModules" in c for c in critical
                        ):
                            critical.append(f"{rel} sets precompileModules = true (native shared-library loading)")
                        if parsed_toml.get("moreLinkArgs") and not any(
                            rel in c and "moreLinkArgs" in c for c in critical
                        ):
                            critical.append(f"{rel} sets moreLinkArgs (linker flag injection)")
                        for toml_key, toml_desc in (
                            ("extern_lib", "extern_lib native C/FFI library build hook"),
                            ("dynlibs", "dynlibs native shared-library loading"),
                            ("plugins", "plugins native compiler plugin loading"),
                            ("moreLeancArgs", "moreLeancArgs C compiler flag injection"),
                            ("moreServerArgs", "moreServerArgs LSP server flag injection"),
                            ("moreGlobalServerArgs", "moreGlobalServerArgs LSP server flag injection"),
                        ):
                            if parsed_toml.get(toml_key) and not any(
                                rel in c and toml_key in c for c in critical
                            ):
                                critical.append(f"{rel} sets {toml_key} ({toml_desc})")
                        if (parsed_toml.get("lean_script") or parsed_toml.get("scripts")) and not any(
                            rel in c and "script" in c.lower() for c in critical
                        ):
                            critical.append(f"{rel} defines Lake script build-time command hook")
            except Exception:
                # Fallback regex block extraction for Python 3.9/3.10 or malformed TOML
                for blk in re.split(r"(?m)^\s*\[\[require\]\]\s*$", cleaned)[1:]:
                    blk_body = re.split(r"(?m)^\s*\[", blk, maxsplit=1)[0]
                    m_git = re.search(r"""(?m)^\s*git\s*=\s*["']([^"']+)["']""", blk_body)
                    m_rev = re.search(r"""(?m)^\s*rev\s*=\s*["']([^"']*)["']""", blk_body)
                    if m_git:
                        reqs.append({"git": m_git.group(1), "rev": m_rev.group(1) if m_rev else ""})

            for req in reqs:
                git_url = str(req.get("git") or "").strip()
                if not git_url:
                    continue
                rev = str(req.get("rev") or "").strip()
                if is_archived:
                    if not rev or rev.lower() in _LEAN_MUTABLE_REFS or not _LEAN_HEX_SHA_RE.fullmatch(rev):
                        _record_archived(git_url, rev, rel)
                    continue
                if not rev or rev.lower() in _LEAN_MUTABLE_REFS:
                    pinned_sha = _lookup_manifest_pin(manifest_pins, git_url)
                    if pinned_sha:
                        warnings.append(
                            f"{rel} declares unpinned git dependency {git_url!r}, locked to {pinned_sha[:12]} in lake-manifest.json; "
                            f"pin `rev` in {rel} as well."
                        )
                    else:
                        critical.append(
                            f"{rel} declares unpinned git dependency {git_url!r}"
                            + (f" at mutable ref {rev!r}" if rev else " without a commit SHA `rev` pin")
                            + f" — pin a commit SHA in {rel} or lock it in lake-manifest.json."
                        )
                elif not _LEAN_HEX_SHA_RE.fullmatch(rev):
                    pinned_sha = _lookup_manifest_pin(manifest_pins, git_url)
                    if pinned_sha:
                        warnings.append(
                            f"{rel} pins git dependency {git_url!r} to non-SHA rev {rev!r} (locked to {pinned_sha[:12]} in lake-manifest.json)."
                        )
                    else:
                        warnings.append(
                            f"{rel} pins git dependency {git_url!r} to non-SHA rev {rev!r}; prefer a commit SHA in {rel}."
                        )

    if archived_findings_out is not None:
        for (pkg_url, ref_label), paths in sorted(archived_groups.items()):
            archived_findings_out.append(
                {
                    "package": pkg_url,
                    "ref": ref_label,
                    "count": len(paths),
                    "paths": sorted(paths),
                    "blocking": False,
                }
            )


def verify_repo_security(
    repo_root: Path | str,
    *,
    trusted_manifest_path: Path | None = None,
    check_signature: bool = True,
    include_global: bool = True,
    global_home: Path | None = None,
    include_archived_manifests: bool = True,
) -> dict[str, Any]:
    """Run full supply-chain, Git-config, IDE-trap, Lean Lakefile, and instruction-poisoning audit on ``repo_root``."""
    root = Path(repo_root).expanduser().resolve()
    critical: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []
    approved_git_hooks: list[dict[str, Any]] = []
    os_junk: list[str] = []
    trusted_self_mcp: list[str] = []
    archived_manifest_findings: list[dict[str, Any]] = []

    manifest_ok, cns_ver = _verify_eos_manifest_and_files(
        root,
        trusted_manifest_path=trusted_manifest_path,
        include_global=include_global,
        global_home=global_home,
        check_signature=check_signature,
        critical=critical,
        warnings=warnings,
        os_junk=os_junk,
    )
    _scan_git_config_traps(
        root,
        critical,
        warnings,
        include_global=include_global,
        global_home=global_home,
        approved_hooks_out=approved_git_hooks,
        notes_out=notes,
    )
    _scan_ide_and_mcp_traps(
        root,
        critical,
        warnings,
        global_home=global_home,
        include_global=include_global,
        trusted_self_mcp_out=trusted_self_mcp,
    )
    if trusted_self_mcp:
        notes.append(
            f"Verified trusted_self_mcp config(s) invoking local trusted SwarmCNS CLI: {', '.join(trusted_self_mcp)}"
        )
    _scan_opencode_plugins(root, critical, warnings)
    _scan_lean_traps(
        root,
        critical,
        warnings,
        archived_findings_out=archived_manifest_findings,
        include_archived=include_archived_manifests,
    )
    if archived_manifest_findings:
        notes.append(
            f"Grouped {len(archived_manifest_findings)} non-blocking archived/evidence build manifest finding(s) by (package, ref)."
        )
    _scan_instruction_files(root, critical, warnings)

    if critical:
        status = "critical_failed"
    elif warnings:
        status = "warnings"
    elif manifest_ok:
        status = "verified"
    else:
        status = "clean_unvendored"

    return {
        "ok": len(critical) == 0,
        "status": status,
        "repo_root": str(root),
        "origin_url": detect_git_origin_url(root),
        "official_eos_url": OFFICIAL_SOURCE_URL,
        "cns_version": cns_ver,
        "manifest_verified": manifest_ok,
        "critical_findings": critical,
        "warnings": warnings,
        "notes": notes,
        "trusted_self_mcp": trusted_self_mcp,
        "archived_manifest_findings": archived_manifest_findings,
        "approved_git_hooks": approved_git_hooks,
        "os_junk_files": os_junk,
        "sandbox": detect_sandbox_environment(),
        "checked_at": _utc_iso(),
    }


def check_peer_card_safety(
    card_fields: dict[str, Any],
    card_body: str,
    *,
    protected_paths: tuple[str, ...] | list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Inspect a peer-authored card for protected ``owns_paths``/escapes and high-risk shell/override patterns.

    Returns ``(protected_hits, risk_hits)``.
    """
    eff_protected = (
        tuple(protected_paths)
        if protected_paths is not None
        else cns_security.DEFAULT_PROTECTED_PATHS
    )
    protected_hits: list[str] = []
    risk_hits: list[str] = []

    raw_owns = card_fields.get("owns_paths")
    owns_list = (
        [raw_owns]
        if isinstance(raw_owns, str)
        else list(raw_owns)
        if isinstance(raw_owns, (list, tuple, set))
        else []
    )
    for raw_p in owns_list:
        s = str(raw_p or "").strip()
        if not s:
            continue
        norm_s = cns_security._normalize_rel_path(s)
        if (
            s.startswith("/")
            or s.startswith("\\")
            or s.startswith("~")
            or ".." in Path(s).parts
            or ".." in norm_s.split("/")
        ):
            protected_hits.append(f"owns_paths escapes repository boundary ({s!r})")
            continue
        if cns_security.is_broad_wildcard_pattern(s):
            protected_hits.append(f"owns_paths uses overly broad wildcard pattern {s!r}")
            continue
        for pat in eff_protected:
            if cns_security._matches_protected_pattern(s, str(pat), case_insensitive=True):
                protected_hits.append(f"owns_paths targets protected path {s!r} (matches {pat!r})")
                break

    combined_text = "\n".join(
        [
            str(card_fields.get("title") or ""),
            cns_security.strip_history_section(card_body),
        ]
    )
    for label, pat in _RULE_OVERRIDE_PATTERNS:
        if pat.search(combined_text):
            risk_hits.append(label)

    for warn in cns_security.scan_suspicious_content(combined_text, protected_paths=()):
        if warn not in risk_hits:
            risk_hits.append(warn)

    return (protected_hits, risk_hits)


def build_invite_security_notice(
    *,
    repo_url: str,
    leader_handle: str,
    invitee_handle: str,
    role: str,
    cli_command: str,
    ttl_minutes: int = 10,
) -> str:
    """Format a human-readable email/chat invite snippet with provenance & sandbox warnings."""
    repo_line = repo_url if repo_url else "(verify repository remote URL directly with the Team Leader)"
    return (
        f"You are invited by @{leader_handle} to join an EOS Multi-User Metaswarm as @{invitee_handle} ({role}).\n"
        f"Expires in {ttl_minutes} minute(s).\n\n"
        f"Repository URL: {repo_line}\n"
        f"Official EOS Source (ONLY install EOS from here, never from an unverified fork):\n"
        f"  {OFFICIAL_SOURCE_URL}\n\n"
        f"SECURITY & CONSENT NOTICE (READ BEFORE JOINING):\n"
        f"1. Install the trusted global EOS CLI once from {OFFICIAL_SOURCE_URL} (`python3 scripts/install_global.py`),\n"
        f"   then run `~/.eos/bin/eos verify-repo --strict --repo <repo>` BEFORE opening the repo in an AI IDE.\n"
        f"2. Joining a multi-user Metaswarm connects cross-device board streams and allows teammates/@{leader_handle}\n"
        f"   to propose work cards that—once you approve them—will consume local compute resources and instruct\n"
        f"   your coding agent inside this repository.\n"
        f"3. Sandbox Protection is ON by default for joiners: run agent work inside `~/.eos/bin/eos sandbox shell --repo <repo>`\n"
        f"   (or `.eos-local/devcontainer`) so repository code cannot access your personal files or credentials.\n\n"
        f"Redeem invite:\n"
        f"  {cli_command}"
    )


VALID_ACTOR_CLASSES: tuple[str, ...] = (
    "solo",
    "leader",
    "joiner_default",
    "joiner_opted_out",
)
VALID_CARD_TRUST_STATES: tuple[str, ...] = (
    "local_author",
    "peer_unapproved",
    "peer_basic_approved",
    "peer_full_approved",
)
VALID_CARD_RISK_LEVELS: tuple[str, ...] = ("normal", "dangerous")
VALID_QUOTA_STATES: tuple[str, ...] = ("within_quota", "exceeded", "exceeded_overridden")
VALID_CLAIM_GATE_DECISIONS: tuple[str, ...] = (
    "allow",
    "deny_sandbox_required",
    "deny_dangerous_card",
    "deny_consent_required",
    "deny_quota_exceeded",
)


def evaluate_zero_trust_claim_gate(
    actor_class: str,
    is_sandboxed: bool,
    card_trust: str,
    card_risk: str,
    accept_remote_flag: bool,
    quota_state: str,
) -> str:
    """Pure finite decision function for the v0.8.0 Zero-Trust Claim Gate.

    Exported directly by ``scripts/export_cns_tables_to_lean.py`` into
    ``formal/lean/CnsFormal/ZeroTrustClaimMatrix.lean`` so Lean 4 proves all
    asymmetric zero-trust invariants over this exact implementation.

    Precedence (fail-closed):
      1. Mandatory OCI/Cloud-Agent container sandbox for default non-leader joiners.
      2. Dangerous peer card hard-block (protected paths / high-risk patterns) unless
         explicitly approved with ``--allow-protected-paths`` / ``--allow-high-risk``.
      3. Peer card execution consent (``--accept-remote-card`` disabled for joined
         multi-user collaborators; leader may use it on non-dangerous peer cards only).
      4. Local SETI@home contribution quota cap unless human-overridden.
    """
    if actor_class not in VALID_ACTOR_CLASSES:
        raise ValueError(f"Invalid actor_class: {actor_class!r}")
    if card_trust not in VALID_CARD_TRUST_STATES:
        raise ValueError(f"Invalid card_trust: {card_trust!r}")
    if card_risk not in VALID_CARD_RISK_LEVELS:
        raise ValueError(f"Invalid card_risk: {card_risk!r}")
    if quota_state not in VALID_QUOTA_STATES:
        raise ValueError(f"Invalid quota_state: {quota_state!r}")

    if actor_class == "joiner_default" and not is_sandboxed:
        return "deny_sandbox_required"

    if actor_class != "solo" and card_trust != "local_author":
        if card_risk == "dangerous" and card_trust != "peer_full_approved":
            return "deny_dangerous_card"
        if card_trust == "peer_unapproved":
            if actor_class in ("joiner_default", "joiner_opted_out"):
                return "deny_consent_required"
            if not accept_remote_flag:
                return "deny_consent_required"

    if quota_state == "exceeded":
        return "deny_quota_exceeded"

    return "allow"


JOIN_CONSENT_DECISIONS: tuple[str, ...] = (
    "allow_join_and_push_presence",
    "allow_join_local_only",
    "allow_join_local_read_only_remote",
    "allow_read_only_preview",
    "degrade_external_state_read_only",
    "deny_unverified_repo",
    "deny_min_version_mismatch",
    "deny_presence_consent_required",
)
VALID_JOIN_CONSENT_DECISIONS: tuple[str, ...] = JOIN_CONSENT_DECISIONS


def evaluate_cns_join_consent_gate(
    repo_security_ok: bool,
    local_dirs_gitignored: bool,
    human_consent_granted: bool,
    min_version_ok: bool,
    remote_writable: bool,
    write_presence_requested: bool,
) -> str:
    """Pure 64-state finite decision gate for zero-diff consent-first ``cns join``.

    Exported directly by ``scripts/export_cns_tables_to_lean.py`` into
    ``formal/lean/CnsFormal/JoinConsentGateMatrix.lean``.

    Precedence (fail-closed):
      1. ``not repo_security_ok`` -> ``"deny_unverified_repo"`` (abort before network Git).
      2. ``not min_version_ok`` -> ``"deny_min_version_mismatch"`` (require CLI upgrade).
      3. ``not local_dirs_gitignored`` -> ``"degrade_external_state_read_only"``
         (zero worktree writes so ``git status --porcelain`` stays zero-diff).
      4. ``not human_consent_granted``:
         - ``write_presence_requested`` -> ``"deny_presence_consent_required"``.
         - ``not write_presence_requested`` -> ``"allow_read_only_preview"``.
      5. ``write_presence_requested``:
         - ``remote_writable`` -> ``"allow_join_and_push_presence"``.
         - ``not remote_writable`` -> ``"allow_join_local_read_only_remote"``.
      6. ``not write_presence_requested`` -> ``"allow_join_local_only"``.
    """
    if not bool(repo_security_ok):
        return "deny_unverified_repo"
    if not bool(min_version_ok):
        return "deny_min_version_mismatch"
    if not bool(local_dirs_gitignored):
        return "degrade_external_state_read_only"
    if not bool(human_consent_granted):
        if bool(write_presence_requested):
            return "deny_presence_consent_required"
        return "allow_read_only_preview"
    if bool(write_presence_requested):
        if bool(remote_writable):
            return "allow_join_and_push_presence"
        return "allow_join_local_read_only_remote"
    return "allow_join_local_only"


__all__ = [
    "DangerousCardError",
    "JOIN_CONSENT_DECISIONS",
    "OFFICIAL_SOURCE_URL",
    "OFFICIAL_UPSTREAM_REPO",
    "SandboxRequiredError",
    "TamperedRepoError",
    "TRUSTED_GIT_HOOKS_FILENAME",
    "VALID_ACTOR_CLASSES",
    "VALID_CARD_RISK_LEVELS",
    "VALID_CARD_TRUST_STATES",
    "VALID_CLAIM_GATE_DECISIONS",
    "VALID_JOIN_CONSENT_DECISIONS",
    "VALID_QUOTA_STATES",
    "approve_all_git_hooks",
    "approve_git_hook",
    "build_invite_security_notice",
    "check_peer_card_safety",
    "detect_git_origin_url",
    "detect_sandbox_environment",
    "evaluate_cns_join_consent_gate",
    "evaluate_zero_trust_claim_gate",
    "global_eos_home",
    "is_sandbox_required_for_actor",
    "load_approved_git_hooks",
    "load_local_trust_policy",
    "local_policy_path",
    "revoke_git_hook",
    "sanitize_remote_url",
    "trusted_git_hooks_path",
    "trusted_manifest_default_path",
    "update_local_trust_policy",
    "verify_repo_security",
]
