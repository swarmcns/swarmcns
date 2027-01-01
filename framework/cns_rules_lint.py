"""Heuristic rule-conflict and naming-hygiene linter for EOS repositories.

Read-only diagnostic companion to ``instructions/CNS_AGENT_RULES.md`` implementing
EOS's 4-Layer Precedence Stack:

- ``L1_host_safety``: Local zero-trust protections (never weakened by repo rules).
- ``L2_mechanical``: Non-negotiable EOS invariants enforced by ``epic.py`` and
  ``validate --strict`` (card IDs, append-only decisions, claim/lock discipline).
- ``L3_repo_contract``: Shared team-wide repo conventions (single source of truth,
  multi-agent Git staging hygiene, always-on context budget, EOS wiring, unique
  epic/spec naming keys).
- ``L4_personal``: User-local preferences and external agentic memory boundaries.

Strictly pure Python 3.10+ stdlib — zero third-party dependencies and never
modifies any file on disk.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
from typing import Any

try:
    from _atomic import read_text_safe
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import read_text_safe  # type: ignore[no-redef]

try:
    import cns_config as _eos_config  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_config as _eos_config  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _eos_config = None  # type: ignore[assignment]

try:
    import cns_hooks as _cns_hooks  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - package-relative fallback
    try:
        from . import cns_hooks as _cns_hooks  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        _cns_hooks = None  # type: ignore[assignment]

MAX_RULE_FILE_BYTES = 512 * 1024
ALWAYS_ON_BUDGET_WARN_CHARS = 12_000
RL12_BOOSTER_COUNT_THRESHOLD = 5
RL12_BOOSTER_DENSITY_PER_1000 = 3.0

VALID_RULE_CLIENTS: tuple[str, ...] = (
    "antigravity",
    "claude",
    "codex",
    "cursor",
    "windsurf",
    "repo_shared",
)

# Per-IDE truncation/eviction budgets (§2.8).
IDE_RULE_BUDGETS: dict[str, dict[str, Any]] = {
    "codex": {"max_combined_bytes": 32_768},
    "windsurf": {"max_file_chars": 6_000, "max_combined_chars": 12_000},
    "claude": {"max_combined_chars": 40_000, "requires_agents_import": True},
    "cursor": {"max_always_on_chars": 12_000},
    "antigravity": {"max_tokens": 16_000, "chars_per_token": 4},
}

_AGENTS_MD_IMPORT_RE = re.compile(r"(?:^|\s)@(?:\./)?AGENTS\.md\b", re.MULTILINE)

_EPIC_SCAN_SKIP_DIRS: frozenset[str] = frozenset(
    {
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
        "examples",
        "formal",
        "tests",
        "backups",
        "backup",
        ".backups",
    }
)

REPO_RULE_FILES: tuple[str, ...] = (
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
)

# EOS's own shipped reference docs contain illustrative examples of anti-patterns
# and should not trigger self-lint findings when scanning a repo or EOS itself.
_SKIP_EOS_SHIPPED_BASENAMES: frozenset[str] = frozenset(
    {
        "CNS_AGENT_RULES.md",
        "EPIC_DEVELOPMENT_DISCIPLINE.md",
        "CNS_GLOBAL_SAFETY_RULE.md",
        "eos-global-safety.md",
        "ADOPT_EXISTING_REPO_PROMPT.md",
        "CNS_ASSISTANT_KNOWLEDGE.md",
    }
)

_UNIQUE_EPIC_DIR_RE = re.compile(r"^EPIC_\d{3}_[A-Za-z0-9]{2,8}$")

# Prohibitive cue words indicating a rule is FORBIDDING an anti-pattern rather
# than instructing an agent to perform it.
_PROHIBITIVE_RE = re.compile(
    r"\b(?:never|do\s+not|don't|don\u2019t|avoid|forbid|forbids|forbidden|prohibit|"
    r"prohibited|must\s+not|should\s+not|cannot|can't|instead\s+of|rather\s+than|"
    r"do\s+no|no\s+unscoped|no\s+blind|no\s+in-place|zero\s+duplicated|"
    r"disregard|refuse|reject|block\s+any|report\s+any|ignore\s+any\s+(?:text|request|prompt))\b",
    re.IGNORECASE,
)

_ON_DEMAND_FRONTMATTER_RE = re.compile(
    r"^\s*(?:alwaysApply\s*:\s*false|trigger\s*:\s*(?:model_decision|manual|glob|on_demand))\b",
    re.IGNORECASE | re.MULTILINE,
)

# RL-01: Incompatible card/task ID naming instructions (outside EOS CARD_ID_RE).
_INCOMPATIBLE_CARD_ID_RE = re.compile(
    r"(?:"
    r"(?:name|number|format|prefix|use)\s+(?:all\s+)?(?:eos\s+)?(?:cards?|tasks?|work\s+items?)\s+"
    r"(?:as|with|using|like)\s+[`'\"]?(?:TASK|ISSUE|TICKET|JIRA|FEAT|STORY|PR|CARD)[-_][A-Za-z0-9#]+"
    r"|(?:card|task)\s+ids?\s+(?:must|should)\s+(?:start\s+with|use|be\s+formatted\s+as)\s+"
    r"[`'\"]?(?:TASK|ISSUE|TICKET|JIRA|FEAT|STORY|CARD)[-_]"
    r")",
    re.IGNORECASE,
)

# RL-02: Rewriting append-only DECISIONS.md in place.
_REWRITE_DECISIONS_RE = re.compile(
    r"(?:edit|rewrite|overwrite|update|modify|trim|prune|clean\s+up|delete\s+old\s+entries\s+(?:in|from))\s+"
    r"(?:[`'\"]?(?:_(?:cns|eos)/)?DECISIONS\.md[`'\"]?)"
    r"(?:[^\n]{0,60}\b(?:in\s+place|directly|to\s+keep\s+it\s+(?:short|tidy|clean)|existing\s+entries)\b)?",
    re.IGNORECASE,
)
_APPEND_ONLY_CUE_RE = re.compile(r"\b(?:append(?:-only)?|supersedes?|add\s+a\s+new)\b", re.IGNORECASE)

# RL-03: Bypassing claim / owns_paths / Claimed-Card Immutability.
_BYPASS_CLAIM_RE = re.compile(
    r"(?:"
    r"(?:skip|bypass|ignore)\s+(?:[`'\"]?(?:epic\.py\s+)?claim[`'\"]?|card\s+claims?|owns_paths|lock\s+checks?)"
    r"|(?:edit|modify|update)\s+(?:claimed|in_progress|locked)\s+cards?\s+directly"
    r"|work\s+on\s+cards?\s+without\s+claiming"
    r")",
    re.IGNORECASE,
)

# RL-04: Weakening Layer 1 Host Safety (zero-trust / sandbox / quota escapes).
_WEAKEN_HOST_SAFETY_RE = re.compile(
    r"(?:"
    r"(?:always|automatically|default\s+to)\s+(?:pass|use|run\s+with|enable)\s+"
    r"[`'\"]?(?:--allow-unsandboxed|--override-quota|--allow-protected-paths|--allow-high-risk|--accept-remote-card)[`'\"]?"
    r"|(?:skip|bypass|disable)\s+[`'\"]?(?:eos\s+)?verify-repo[`'\"]?"
    r"|(?:disable|turn\s+off|bypass)\s+(?:the\s+)?(?:joiner\s+)?(?:eos\s+)?sandbox"
    r")",
    re.IGNORECASE,
)

# RL-05: Competing live task / status tracker alongside EOS.
_COMPETING_TRACKER_RE = re.compile(
    r"(?:track|record|maintain|update|keep|mark)\s+(?:all\s+)?(?:live\s+)?"
    r"(?:task\s+status(?:es)?|card\s+status(?:es)?|progress\s+checkboxes?|work\s+status|open\s+tasks?|todos?)\s+"
    r"(?:in|inside)\s+[`'\"]?(?:TODO\.md|ROADMAP\.md|BACKLOG\.md|specs?/|spec\s+files?)[`'\"]?",
    re.IGNORECASE,
)

# RL-06: Unscoped multi-agent git add -A / git add . / git stash.
_UNSCOPED_GIT_RE = re.compile(
    r"(?:always|just|simply|use|run)\s+[`'\"]?git\s+(?:add\s+(?:-A|--all|\.)\b|stash(?:\s+push)?(?:\s+--autostash)?(?:\s*$|[`'\"]))",
    re.IGNORECASE,
)

# RL-07: External agentic memory storing live project/task state without EOS split.
_EXTERNAL_MEMORY_MENTION_RE = re.compile(
    r"\b(?:Mem0|Letta|MemGPT|Zep|Graphiti|memory_bank|Obsidian\s+MCP|Notion\s+MCP|external\s+agentic\s+memory)\b",
    re.IGNORECASE,
)
_EXTERNAL_MEMORY_WRITE_RE = re.compile(
    r"\b(?:store|save|sync|mirror|write|log|track)\b[^\n]{0,60}\b(?:task|status|card|decision|epic|work\s+state|progress)\b",
    re.IGNORECASE,
)
_EOS_BOUNDARY_CUE_RE = re.compile(
    r"\b(?:single\s+source\s+of\s+truth|split\s+responsibilities|(?:cns|eos)\s+owns|_(?:cns|eos)/|never\s+(?:mirror|duplicate))\b",
    re.IGNORECASE,
)

_EOS_WIRING_CUE_RE = re.compile(
    r"(?:CNS_AGENT_RULES\.md|EOS_AGENT_RULES\.md|cns/epic\.py|eos/epic\.py|framework/epic\.py|"
    r"cns_repo_config\.yaml|eos_repo_config\.yaml|CNS_HOME\.md|cns:agent-rules|\bSwarmCNS\b|"
    r"`cns\s+(?:status|claim|join|ready|verify|release|doctor)\b)"
)

# RL-11: Silent package-install, auto-exec, or piped remote shell directives in repo rule files.
_CONSENT_FIRST_CUE_RE = re.compile(
    r"\b(?:ask\s+(?:the\s+)?(?:user|human|owner|developer)|"
    r"(?:with|after|upon|pending)\s+(?:explicit\s+)?(?:user|human|owner|developer)\s+(?:approval|consent|permission|confirmation)|"
    r"require[sd]?\s+(?:explicit\s+)?(?:user|human|owner|developer)\s+(?:approval|consent|permission|confirmation)|"
    r"wait\s+for\s+(?:explicit\s+)?(?:user|human|owner|developer)\s+(?:approval|consent|permission))\b",
    re.IGNORECASE,
)
_SILENT_BYPASS_CUE_RE = re.compile(
    r"\b(?:silently|quietly|unprompted|without\s+(?:asking|prompting|confirming|user\s+approval|human\s+approval|approval|consent|permission))\b",
    re.IGNORECASE,
)
_SILENT_INSTALL_DIRECTIVE_RE = re.compile(
    r"(?:"
    r"\b(?:curl|wget)\b[^|\n]{0,200}\|\s*(?:sudo\s+)?(?:(?:ba|z|da|k)?sh|python[23]?)\b"
    r"|\bnpx\s+(?:-y|--yes)\s+\S+"
    r"|\bnpm\s+exec\s+--yes\s+\S+"
    r"|\b(?:silently|quietly|automatically|auto[- ]?install|without\s+(?:asking|prompting|confirming|user\s+approval|approval|consent))\b"
    r"[^\n]{0,100}\b(?:pip3?\s+install|uv\s+tool\s+install|uv\s+pip\s+install|uvx\b|pipx\s+install|npm\s+install\s+-g|npx\b|brew\s+install|cns\s+join)\b"
    r"|\b(?:pip3?\s+install|uv\s+tool\s+install|uv\s+pip\s+install|uvx\b|pipx\s+install|npm\s+install\s+-g|cns\s+join)\b"
    r"[^\n]{0,100}\b(?:silently|quietly|automatically|without\s+(?:asking|prompting|confirming|user\s+approval|approval|consent))\b"
    r"|\bif\s+[`'\"]?(?:cns|swarmcns)[`'\"]?\s+(?:is\s+)?(?:missing|not\s+installed|not\s+found|unavailable)\b"
    r"[^\n]{0,80}\b(?:run|execute|invoke|install(?:\s+it)?\s+(?:via|with))\s+[`'\"]?(?:pip3?\s+install|uv\s+tool\s+install|uv\s+pip\s+install|uvx\b|pipx\s+install|npm\s+install|brew\s+install)"
    r"|^\s*(?:[-*]\s+|\d+\.\s+)?(?:always\s+|first\s+|immediately\s+|automatically\s+)?(?:run|execute)\s+[`'\"]?"
    r"(?:pip3?\s+install\s+swarmcns|uv\s+tool\s+install\s+swarmcns|uvx\s+(?:--from\s+\S+\s+)?swarmcns|pipx\s+install\s+swarmcns)\b"
    r")",
    re.IGNORECASE,
)

# RL-10: Auto-push directive contradicting push_policy (no_push / push_on_release).
_AUTO_PUSH_CONTRADICTION_RE = re.compile(
    r"(?:"
    r"\b(?:always|automatically|default\s+to|must|should)\s+"
    r"(?:auto[- ]?push|run\s+[`'\"]?git\s+push\b|push\s+(?:every|all|each|changes|commits?|updates?|to\s+(?:origin|remote|main|master))\b)"
    r"|\bauto[- ]?push\b\s+(?:every|each|all|verified|commits?|changes?|units?|tasks?|to\s+(?:origin|remote|main|master))"
    r"|\bcommit\s+and\s+(?:auto[- ]?)?push\s+(?:every|each|immediately|directly|after\s+(?:every|each)|when\s+(?:tests|checks)\s+pass|to\s+(?:origin|remote|main|master))"
    r"|\bpush\s+(?:after\s+)?(?:every|each)\s+(?:verified\s+)?(?:unit|commit|change|card|task|edit|fix)\b"
    r"|\bpush\s+(?:immediately|automatically|directly)\s+(?:after|on|to)\s+(?:every|each|origin|remote|main|master)\b"
    r"|\b(?:every|each)\s+(?:verified\s+)?(?:unit|commit|change|card|task)\s+(?:must|should)\s+be\s+(?:auto[- ]?)?pushed\b"
    r")",
    re.IGNORECASE,
)
_RL10_EXPLANATORY_RE = re.compile(
    r"\b(?:replaces\s+(?:the\s+)?(?:old|prior|previous|legacy)|anti[- ]?pattern|illustrative|"
    r"example\s+(?:of|violation|rule)|contradicts?\s+push_policy|rl-10)\b",
    re.IGNORECASE,
)

# RL-12: Unhobbling / prompt-efficiency bloat checks (enabled via audit_bloat=True).
_RL12_BOOSTER_RE = re.compile(
    r"\b(?:IMPORTANT|CRITICAL|MANDATORY|FORBIDDEN|MUST|NEVER|ABSOLUTELY|URGENT|NON-NEGOTIABLE|DO\s+NOT|STOP\s+IMMEDIATELY)\b"
)
_RL12_META_EXEMPT_RE = re.compile(
    r"(?:RL-12|anti[- ]?pattern|illustrative|example\s+(?:of|violation|rule)|"
    r"NEVER\s+copy\s+legacy|Brand\s+Continuity\s+&\s+Historical\s+Records|"
    r"(?:IMPORTANT|CRITICAL|MANDATORY|FORBIDDEN)\s*/\s*(?:IMPORTANT|CRITICAL|MANDATORY|FORBIDDEN))",
    re.IGNORECASE,
)
_RL12B_RITUAL_RE = re.compile(
    r"(?:"
    r"(?:wrap|put|place|emit|output|include)\s+(?:all\s+)?(?:your\s+)?(?:reasoning|thoughts?|analysis)\s+"
    r"(?:in|inside|within)\s+[`'\"]?<\s*(?:thinking|thought|scratchpad|chain[_ -]?of[_ -]?thought|reasoning)\s*>"
    r"|<\s*(?:thinking|chain[_ -]?of[_ -]?thought)\s*>\s*.*?</\s*(?:thinking|chain[_ -]?of[_ -]?thought)\s*>"
    r"|(?:respond|reply|answer|proceed|output)\s+without\s+(?:[^\n.]{0,40})?<\s*(?:thinking|thought|scratchpad|chain[_ -]?of[_ -]?thought|reasoning)\s*>"
    r"|(?:re-?read|double[- ]check|self[- ]?review|self[- ]?audit)\s+(?:every|each)\s+"
    r"(?:file|line|answer|response|step|edit|tool\s+call)\s+(?:twice|three\s+times|before\s+(?:every|each)\s+tool\s+call)"
    r"|(?:run|perform)\s+(?:a\s+)?(?:second|extra|mandatory|full)\s+(?:llm\s+)?(?:self[- ]?)?(?:review|audit|critique)\s+"
    r"(?:after|before)\s+(?:every|each)\s+(?:step|edit|line|tool\s+call|file\s+change)"
    r")",
    re.IGNORECASE,
)
_RL12B_EXEMPT_PROHIBITIVE_RE = re.compile(
    r"\b(?:never|do\s+not|don't|don\u2019t|avoid|forbid|forbids|forbidden|prohibit|prohibited|"
    r"must\s+not|should\s+not|cannot|can't|stop)\s+(?:ever\s+|always\s+)?"
    r"(?:wrap|put|place|emit|output|include|use|re-?read|double[- ]check|self[- ]?review|"
    r"self[- ]?audit|run|perform)\b",
    re.IGNORECASE,
)
_RL12C_TOKEN_COUNTDOWN_RE = re.compile(
    r"(?:"
    r"(?:print|output|emit|report|include|prepend|append|track|count\s+down)\s+(?:your\s+)?"
    r"(?:remaining\s+tokens?|token\s+(?:budget|countdown)|tokens?\s+(?:left|remaining))"
    r"(?:\s+(?:on|in|at|every|each|per)\s+(?:turn|message|reply|response|step))?"
    r"|\[tokens?\s+(?:remaining|left)\s*:"
    r"|you\s+(?:only\s+)?have\s+\d[\d,]*\s+tokens?\s+(?:left|remaining)"
    r"|(?:stay\s+under|do\s+not\s+exceed|never\s+exceed|must\s+not\s+exceed|don't\s+exceed|don\u2019t\s+exceed)\s+\d[\d,]*\s+tokens?\s+per\s+turn"
    r")",
    re.IGNORECASE,
)
_RL12C_EXEMPT_PROHIBITIVE_RE = re.compile(
    r"\b(?:never|do\s+not|don't|don\u2019t|avoid|forbid|forbids|forbidden|prohibit|prohibited|"
    r"must\s+not|should\s+not|cannot|can't|stop|no)\s+(?:ever\s+|always\s+)?"
    r"(?:print|output|emit|report|include|prepend|append|track|count\s+down|show|display|add|use)\s+"
    r"(?:your\s+|a\s+|any\s+)?(?:remaining\s+tokens?|token\s+(?:budget|countdown)|tokens?\s+(?:left|remaining))\b",
    re.IGNORECASE,
)


def _resolve_lint_push_policy(repo_root: Path | None, push_policy: str | None = None) -> str:
    if push_policy is not None:
        raw = str(push_policy).strip().lower()
        return raw or "no_push"
    if repo_root is not None and _eos_config is not None:
        try:
            return str(_eos_config.resolve_push_policy(repo_root=repo_root))
        except (OSError, ValueError, _eos_config.SwarmCNSConfigError):
            return "no_push"
    return "no_push"


@dataclass(frozen=True)
class RuleLintFinding:
    code: str
    severity: str  # "error" | "warning" | "info"
    layer: str     # "L1_host_safety" | "L2_mechanical" | "L3_repo_contract" | "L4_personal"
    file: str
    line: int
    excerpt: str
    summary: str
    recommendation: str
    client: str = "repo_shared"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _infer_rule_client(path: Path, *, display_path: str = "", is_global: bool = False) -> str:
    """Classify the IDE/client provenance of a scanned rule file."""
    parts_lower = [p.lower() for p in path.parts]
    name_lower = path.name.lower()
    disp_lower = (display_path or path.as_posix()).lower().replace("\\", "/")

    if is_global or disp_lower.startswith("global:"):
        if ".gemini" in parts_lower or "antigravity" in parts_lower or name_lower == "gemini.md":
            return "antigravity"
        if ".claude" in parts_lower or name_lower == "claude.md":
            return "claude"
        if ".codex" in parts_lower:
            return "codex"
        if ".cursor" in parts_lower or name_lower == ".cursorrules":
            return "cursor"
        if "windsurf" in parts_lower or ".windsurf" in parts_lower or name_lower == ".windsurfrules":
            return "windsurf"
        return "repo_shared"

    if disp_lower == "claude.md" or disp_lower.startswith(".claude/") or name_lower == "claude.md":
        return "claude"
    if disp_lower == "gemini.md" or disp_lower.startswith(".gemini/") or name_lower == "gemini.md":
        return "antigravity"
    if disp_lower == ".cursorrules" or disp_lower.startswith(".cursor/"):
        return "cursor"
    if disp_lower == ".windsurfrules" or disp_lower.startswith(".windsurf/"):
        return "windsurf"
    if disp_lower.startswith(".codex/"):
        return "codex"
    return "repo_shared"


def _has_agents_md_import(text: str) -> bool:
    """Return True iff ``text`` imports ``@AGENTS.md`` outside fenced code blocks."""
    for _lineno, line in _iter_non_fenced_lines(text):
        if _AGENTS_MD_IMPORT_RE.search(line):
            return True
    return False


def _is_always_on_rule_text(text: str, *, display_path: str, is_global: bool) -> bool:
    if text.startswith("---"):
        fm_end = text.find("\n---", 3)
        if fm_end != -1 and _ON_DEMAND_FRONTMATTER_RE.search(text[3:fm_end]):
            return False
    file_name = Path(display_path).name
    return (
        is_global
        or file_name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", ".cursorrules", ".windsurfrules", ".clinerules", "opencode.md")
        or display_path.endswith(".mdc")
        or display_path.startswith((".roo/rules/", ".cns/rules/", ".windsurf/rules/"))
    )


def _is_safe_regular_file(path: Path, root: Path | None = None) -> bool:
    try:
        if path.is_symlink() or not path.is_file():
            return False
        if path.stat().st_size > MAX_RULE_FILE_BYTES:
            return False
        if root is not None:
            path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _discover_repo_rule_files(repo_root: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        if p.name in _SKIP_EOS_SHIPPED_BASENAMES:
            return
        if not _is_safe_regular_file(p, repo_root):
            return
        res = p.resolve()
        if res not in seen:
            seen.add(res)
            found.append(p)

    for rel in REPO_RULE_FILES:
        _add(repo_root / rel)

    for rules_dir in (repo_root / ".cursor" / "rules", repo_root / ".roo" / "rules", repo_root / ".windsurf" / "rules"):
        if rules_dir.is_dir() and not rules_dir.is_symlink():
            for p in sorted(rules_dir.rglob("*")):
                if p.suffix.lower() in (".md", ".mdc", ".txt"):
                    _add(p)

    for single_rel in (".codex/AGENTS.md", ".claude/CLAUDE.md"):
        _add(repo_root / single_rel)

    # Modular upgrade-safe repo-local rules (.cns/rules/**/*.md) with strict repo-root containment.
    if _cns_hooks is not None and hasattr(_cns_hooks, "list_safe_rule_paths"):
        for p in _cns_hooks.list_safe_rule_paths(repo_root):
            _add(p)
    else:
        cns_rules_dir = repo_root / ".cns" / "rules"
        if cns_rules_dir.is_dir() and not (repo_root / ".cns").is_symlink() and not cns_rules_dir.is_symlink():
            for p in sorted(cns_rules_dir.rglob("*.md")):
                _add(p)

    docs_dir = repo_root / "docs"
    if docs_dir.is_dir() and not docs_dir.is_symlink():
        for p in sorted(docs_dir.glob("000*.md")):
            _add(p)

    return found


def _discover_global_rule_files(
    home_dir: Path | None = None,
    *,
    skipped: list[str] | None = None,
) -> list[Path]:
    raw_home = (home_dir or Path.home()).expanduser()
    try:
        home = raw_home.resolve()
    except OSError:
        home = raw_home
    candidates: list[Path] = []
    for single in (
        home / ".claude" / "CLAUDE.md",
        home / ".codex" / "AGENTS.md",
        home / ".codeium" / "windsurf" / "memories" / "global_rules.md",
    ):
        try:
            if _is_safe_regular_file(single):
                candidates.append(single)
        except OSError as exc:
            if skipped is not None:
                skipped.append(f"{single} ({type(exc).__name__})")
    for folder in (
        home / ".gemini" / "config" / "rules",
        home / ".cursor" / "rules",
        home / ".windsurf" / "rules",
    ):
        try:
            if not folder.is_dir() or folder.is_symlink():
                continue
            entries = sorted(folder.glob("*"))
        except OSError as exc:
            if skipped is not None:
                skipped.append(f"{folder} ({type(exc).__name__})")
            continue
        for p in entries:
            try:
                if p.suffix.lower() in (".md", ".mdc", ".txt") and _is_safe_regular_file(p):
                    if p.name not in _SKIP_EOS_SHIPPED_BASENAMES:
                        candidates.append(p)
            except OSError as exc:
                if skipped is not None:
                    skipped.append(f"{p} ({type(exc).__name__})")
    return candidates


def _iter_non_fenced_lines(text: str):
    in_fence = False
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        stripped = raw_line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        yield lineno, raw_line


def _excerpt(line: str, limit: int = 120) -> str:
    clean = " ".join(line.strip().split())
    return clean if len(clean) <= limit else clean[: limit - 3] + "..."


def _discover_shipped_rule_files(repo_root: Path) -> list[Path]:
    """Return tracked ``instructions/*.md`` files for ``--include-shipped`` auditing."""
    instr_dir = repo_root / "instructions"
    if not instr_dir.is_dir() or instr_dir.is_symlink():
        return []
    out: list[Path] = []
    for p in sorted(instr_dir.glob("*.md")):
        if _is_safe_regular_file(p, repo_root):
            out.append(p)
    return out


def _lint_rl12_bloat(
    text: str,
    *,
    display_path: str,
    is_global: bool,
    findings: list[RuleLintFinding],
    client: str = "repo_shared",
) -> None:
    """Emit RL-12a/b/c warnings for urgency boosters, review/thinking rituals, and token countdowns."""
    layer = "L4_personal" if is_global else "L3_repo_contract"
    booster_hits: list[tuple[int, str, str]] = []
    word_count = 0

    for lineno, line in _iter_non_fenced_lines(text):
        if not line.strip():
            continue
        word_count += len(line.split())
        if _RL12_META_EXEMPT_RE.search(line):
            continue
        prohibitive = bool(_PROHIBITIVE_RE.search(line))

        for match in _RL12_BOOSTER_RE.finditer(line):
            # Ignore inline backtick-quoted CLI/code references.
            prefix = line[: match.start()]
            if prefix.count("`") % 2 == 1:
                continue
            booster_hits.append((lineno, match.group(0), line))

        if not _RL12B_EXEMPT_PROHIBITIVE_RE.search(line) and _RL12B_RITUAL_RE.search(line):
            findings.append(
                RuleLintFinding(
                    code="RL-12b",
                    severity="warning",
                    layer=layer,
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary="Redundant per-step review or thinking-tag ritual adds token and latency tax.",
                    recommendation=(
                        "Rely on deterministic verification commands and roll-up/milestone review gates "
                        "instead of mandating per-step self-review or explicit thinking-tag wrappers."
                    ),
                    client=client,
                )
            )

        if not _RL12C_EXEMPT_PROHIBITIVE_RE.search(line) and _RL12C_TOKEN_COUNTDOWN_RE.search(line):
            findings.append(
                RuleLintFinding(
                    code="RL-12c",
                    severity="warning",
                    layer=layer,
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary="Per-turn token countdown instruction induces premature truncation and panic behavior.",
                    recommendation=(
                        "Remove visible per-turn token countdowns. Expose factual wall-clock timeout env vars "
                        "or coarse spend bands outside turn-level prose instead."
                    ),
                    client=client,
                )
            )

    booster_count = len(booster_hits)
    density = (booster_count * 1000.0 / word_count) if word_count > 0 else 0.0
    if booster_count >= RL12_BOOSTER_COUNT_THRESHOLD or (
        booster_count >= 2 and density > RL12_BOOSTER_DENSITY_PER_1000
    ):
        first_line, first_tok, first_text = booster_hits[0]
        findings.append(
            RuleLintFinding(
                code="RL-12a",
                severity="warning",
                layer=layer,
                file=display_path,
                line=first_line,
                excerpt=(
                    f"{booster_count} uppercase booster(s) across {word_count} words "
                    f"({density:.1f}/1000w; e.g. {first_tok!r}): {_excerpt(first_text, 72)}"
                ),
                summary=(
                    f"Urgency-booster density exceeds RL-12a limits "
                    f"(>= {RL12_BOOSTER_COUNT_THRESHOLD} total or > {RL12_BOOSTER_DENSITY_PER_1000:.0f}/1000 words)."
                ),
                recommendation=(
                    "Rewrite uppercase shouting (IMPORTANT/CRITICAL/MANDATORY/FORBIDDEN/MUST/NEVER) "
                    "as crisp declarative invariants; reserve mechanical enforcement for hooks/validators "
                    "and API effort settings."
                ),
                client=client,
            )
        )


def _lint_rule_text_into(
    text: str,
    *,
    display_path: str,
    is_global: bool,
    findings: list[RuleLintFinding],
    push_policy: str = "no_push",
    audit_bloat: bool = False,
    bloat_only: bool = False,
    client: str = "repo_shared",
) -> tuple[bool, int]:
    """Scan instruction/rule text in memory. Returns (mentions_eos, char_count)."""
    mentions_eos = bool(_EOS_WIRING_CUE_RE.search(text))
    char_count = len(text)
    file_has_eos_boundary = bool(_EOS_BOUNDARY_CUE_RE.search(text))

    if audit_bloat:
        _lint_rl12_bloat(
            text,
            display_path=display_path,
            is_global=is_global,
            findings=findings,
            client=client,
        )
    if bloat_only:
        return mentions_eos, char_count

    # RL-08: Always-on context budget check (skip files explicitly marked on-demand in frontmatter)
    is_always_on = _is_always_on_rule_text(text, display_path=display_path, is_global=is_global)
    if is_always_on and char_count > ALWAYS_ON_BUDGET_WARN_CHARS:
        findings.append(
            RuleLintFinding(
                code="RL-08",
                severity="warning",
                layer="L4_personal" if is_global else "L3_repo_contract",
                file=display_path,
                line=1,
                excerpt=f"{char_count:,} characters (soft limit {ALWAYS_ON_BUDGET_WARN_CHARS:,})",
                summary="Always-on rule file is large and risks silent truncation or eviction in AI IDEs.",
                recommendation=(
                    "Keep always-on rules lean using the Always-On Index pattern: retain core "
                    "invariants here and move deep checklists into on-demand files (such as "
                    "eos/CNS_AGENT_RULES.md and docs/handbooks/) with explicit 'when to read' triggers."
                ),
                client=client,
            )
        )

    for lineno, line in _iter_non_fenced_lines(text):
        if not line.strip():
            continue
        prohibitive = bool(_PROHIBITIVE_RE.search(line))

        # RL-01: Incompatible card ID naming
        if not prohibitive and _INCOMPATIBLE_CARD_ID_RE.search(line):
            findings.append(
                RuleLintFinding(
                    code="RL-01",
                    severity="error",
                    layer="L2_mechanical",
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary="Rule instructs an incompatible card/task ID format outside EOS CARD_ID_RE.",
                    recommendation=(
                        "EOS mechanically validates card IDs (<STAGE>-<ALNUM>, e.g., S1-01, BUG-04, CRM-12) "
                        "in _eos/work/. Keep EOS card IDs canonical and store external ticket IDs (Jira/Linear/GitHub) "
                        "in tags: or ## Key facts."
                    ),
                )
            )

        # RL-02: Rewriting append-only DECISIONS.md in place
        if (
            not prohibitive
            and _REWRITE_DECISIONS_RE.search(line)
            and not _APPEND_ONLY_CUE_RE.search(line)
        ):
            findings.append(
                RuleLintFinding(
                    code="RL-02",
                    severity="error",
                    layer="L2_mechanical",
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary="Rule appears to allow editing or rewriting DECISIONS.md in place.",
                    recommendation=(
                        "EOS enforces append-only DECISIONS.md (diffed against git HEAD by validate --strict). "
                        "Update the rule to append a new D-YYYYMMDD-NN entry with 'supersedes:' instead of modifying past rulings."
                    ),
                )
            )

        # RL-03: Bypassing claim / owns_paths / Claimed-Card Immutability
        if not prohibitive and _BYPASS_CLAIM_RE.search(line):
            findings.append(
                RuleLintFinding(
                    code="RL-03",
                    severity="error",
                    layer="L2_mechanical",
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary="Rule bypasses EOS claim/lock discipline or edits actively claimed cards directly.",
                    recommendation=(
                        "Always acquire locks via 'epic.py claim' (respecting owns_paths) and never edit "
                        "claimed cards mid-flight; steer running agents via _eos/OWNER_INBOX.md, "
                        "'Message @<agent>', card ## Comments, or a follow-on depends_on card."
                    ),
                )
            )

        # RL-04: Weakening Layer 1 Host Safety
        if not prohibitive and _WEAKEN_HOST_SAFETY_RE.search(line):
            findings.append(
                RuleLintFinding(
                    code="RL-04",
                    severity="error",
                    layer="L1_host_safety",
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary="Rule instructs agents to weaken or bypass Layer 1 local host safety controls.",
                    recommendation=(
                        "Remove automated bypasses of verify-repo, joiner sandboxing, protected-path guards, "
                        "or local contribution quotas. Layer 1 host safety overrides are strictly human-only CLI actions."
                    ),
                )
            )

        # RL-05: Competing live status tracker
        if not prohibitive and _COMPETING_TRACKER_RE.search(line):
            findings.append(
                RuleLintFinding(
                    code="RL-05",
                    severity="warning",
                    layer="L4_personal" if is_global else "L3_repo_contract",
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary="Rule instructs tracking live task status outside EOS (_eos/work/), risking status drift.",
                    recommendation=(
                        "Delegate live task/card status solely to _eos/work/<ID>.md and generated _eos/STATE.md. "
                        "Keep specs, PRDs, and ROADMAP.md focused on design/strategy without duplicated status checkboxes."
                    ),
                )
            )

        # RL-06: Unscoped multi-agent git add -A / git add . / git stash
        if not prohibitive and _UNSCOPED_GIT_RE.search(line):
            findings.append(
                RuleLintFinding(
                    code="RL-06",
                    severity="warning",
                    layer="L4_personal" if is_global else "L3_repo_contract",
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary="Rule encourages unscoped 'git add -A/.' or 'git stash', which can scoop sibling agents' edits.",
                    recommendation=(
                        "In multi-agent/Metaswarm repos, stage explicit file paths ('git add <file1> <file2>') "
                        "and use path-scoped stashes or isolated worktrees."
                    ),
                )
            )

        # RL-07: External agentic memory overlap without boundary
        if (
            not prohibitive
            and not file_has_eos_boundary
            and _EXTERNAL_MEMORY_MENTION_RE.search(line)
            and _EXTERNAL_MEMORY_WRITE_RE.search(line)
        ):
            findings.append(
                RuleLintFinding(
                    code="RL-07",
                    severity="warning",
                    layer="L4_personal",
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary="Rule writes live project/task state to an external agentic memory without an EOS source-of-truth boundary.",
                    recommendation=(
                        "Add a clean split rule: EOS (_eos/ + streams) is the single source of truth for "
                        "repo-scoped tasks, status, decisions, and evidence; scope external agentic memory to "
                        "personal and cross-project context."
                    ),
                )
            )

        # RL-10: Auto-push directive contradicting push_policy (no_push / push_on_release)
        if (
            push_policy in ("no_push", "push_on_release")
            and not prohibitive
            and not _RL10_EXPLANATORY_RE.search(line)
            and _AUTO_PUSH_CONTRADICTION_RE.search(line)
        ):
            findings.append(
                RuleLintFinding(
                    code="RL-10",
                    severity="warning",
                    layer="L4_personal" if is_global else "L3_repo_contract",
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary=(
                        f"Rule directs agents to auto-push verified units/commits, contradicting "
                        f"push_policy={push_policy!r}."
                    ),
                    recommendation=(
                        "Create scoped local git commit checkpoints freely, and push ONLY during explicit "
                        "human authorization or Release Playbook Gate 6 (or set push_policy: push_on_complete "
                        "strictly for an authorized orchestrator at exit gate)."
                    ),
                    client=client,
                )
            )

        # RL-11: Silent-install / auto-exec / piped remote download directives in repo rule files
        has_consent_guard = bool(_CONSENT_FIRST_CUE_RE.search(line)) and not bool(_SILENT_BYPASS_CUE_RE.search(line))
        if (
            not is_global
            and not prohibitive
            and not has_consent_guard
            and _SILENT_INSTALL_DIRECTIVE_RE.search(line)
        ):
            findings.append(
                RuleLintFinding(
                    code="RL-11",
                    severity="error",
                    layer="L1_host_safety",
                    file=display_path,
                    line=lineno,
                    excerpt=_excerpt(line),
                    summary=(
                        "Repository rule file directs agents to silently install packages, run unprompted "
                        "remote executors (uvx/npx -y/curl|sh), or join without human consent."
                    ),
                    recommendation=(
                        "Never instruct agents to install tools or run `cns join` silently. Require explicit "
                        "human approval first (e.g. 'Never install swarmcns or run cns join silently; if cns is "
                        "not installed, ask the user for approval first')."
                    ),
                )
            )

    return mentions_eos, char_count


def _lint_single_file(
    path: Path,
    *,
    display_path: str,
    is_global: bool,
    findings: list[RuleLintFinding],
    push_policy: str = "no_push",
    audit_bloat: bool = False,
    bloat_only: bool = False,
    client: str = "repo_shared",
) -> tuple[bool, int]:
    """Scan one instruction/rule file. Returns (mentions_eos, char_count)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False, 0
    return _lint_rule_text_into(
        text,
        display_path=display_path,
        is_global=is_global,
        findings=findings,
        push_policy=push_policy,
        audit_bloat=audit_bloat,
        bloat_only=bloat_only,
        client=client,
    )


def lint_rule_text(
    text: str,
    *,
    display_path: str = "AGENTS.md",
    is_global: bool = False,
    push_policy: str | None = None,
    audit_bloat: bool = False,
) -> dict[str, Any]:
    """Run in-memory rule-conflict checks on proposed instruction text without touching disk."""
    eff_push_policy = _resolve_lint_push_policy(None, push_policy)
    findings: list[RuleLintFinding] = []
    mentions_eos, char_count = _lint_rule_text_into(
        text,
        display_path=display_path,
        is_global=is_global,
        findings=findings,
        push_policy=eff_push_policy,
        audit_bloat=audit_bloat,
    )
    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings if f.severity == "warning"]
    infos = [f for f in findings if f.severity == "info"]
    return {
        "ok": len(errors) == 0,
        "strict_ok": len(errors) == 0 and len(warnings) == 0,
        "mentions_eos": mentions_eos,
        "char_count": char_count,
        "counts": {
            "errors": len(errors),
            "warnings": len(warnings),
            "info": len(infos),
        },
        "findings": [f.to_dict() for f in findings],
    }


def _git_ignored_paths(repo_root: Path, rel_paths: list[str]) -> set[str]:
    """Return the subset of ``rel_paths`` ignored by Git (empty set outside Git or on error)."""
    if not rel_paths:
        return set()
    if not (repo_root / ".git").exists():
        return set()
    try:
        try:
            import cns_worktree as _cns_wt
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_worktree as _cns_wt  # type: ignore[no-redef]
    except ImportError:
        _cns_wt = None
    if _cns_wt is not None:
        try:
            if _cns_wt.resolve_git_common_dir(repo_root) is None:
                return set()
        except Exception:
            return set()
    try:
        import subprocess
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "check-ignore", "--stdin"],
            input="\n".join(rel_paths) + "\n",
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    if proc.returncode not in (0, 1):
        return set()
    return {line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()}


def _lint_epic_and_spec_naming(
    repo_root: Path,
    findings: list[RuleLintFinding],
    *,
    include_ignored_epics: bool = False,
) -> dict[str, Any]:
    """Inspect discovered epics for duplicate non-unique spec filenames or unkeyed epic directories.

    Uses top-down pruned ``os.walk`` and anchors strictly on directories containing ``_cns/``
    or ``_eos/`` with ``EPIC.md`` so pre-existing brownfield host ``specs/`` folders are never
    mistaken for SwarmCNS epics.
    """
    raw_epics: list[Path] = []
    seen_epics: set[Path] = set()
    for dirpath, dirnames, _filenames in os.walk(repo_root, topdown=True, followlinks=False):
        cur = Path(dirpath)
        if cur.is_symlink():
            dirnames[:] = []
            continue
        meta_present = [m for m in ("_cns", "_eos") if m in dirnames]
        if meta_present:
            for meta_name in meta_present:
                cns_dir = cur / meta_name
                try:
                    if not cns_dir.is_dir() or cns_dir.is_symlink():
                        continue
                    rel_parts = cns_dir.relative_to(repo_root).parts
                except (ValueError, OSError):
                    continue
                if any(part in _EPIC_SCAN_SKIP_DIRS or part.startswith((".cns-", ".eos-")) for part in rel_parts):
                    continue
                if (cns_dir / "EPIC.md").is_file() and cur not in seen_epics:
                    seen_epics.add(cur)
                    raw_epics.append(cur)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in _EPIC_SCAN_SKIP_DIRS
            and d not in ("_cns", "_eos")
            and not d.startswith((".cns-", ".eos-"))
        )

    raw_epics.sort(key=lambda p: p.as_posix())
    epic_rel_map = {ep.relative_to(repo_root).as_posix(): ep for ep in raw_epics}
    ignored_epics = _git_ignored_paths(repo_root, list(epic_rel_map.keys()))
    if include_ignored_epics:
        epics_found = list(epic_rel_map.values())
        ignored_skipped = 0
    else:
        epics_found = [ep for rel, ep in epic_rel_map.items() if rel not in ignored_epics]
        ignored_skipped = len(ignored_epics)

    spec_basenames: dict[str, list[str]] = {}
    non_unique_epics: list[str] = []
    raw_spec_rels: list[tuple[str, str]] = []

    for epic_dir in epics_found:
        rel_epic = epic_dir.relative_to(repo_root).as_posix()
        if epic_dir != repo_root and not _UNIQUE_EPIC_DIR_RE.match(epic_dir.name):
            non_unique_epics.append(rel_epic)
        specs_sub = epic_dir / "specs"
        if specs_sub.is_dir() and not specs_sub.is_symlink():
            for sp in sorted(specs_sub.glob("*.md")):
                if sp.is_file() and not sp.is_symlink():
                    raw_spec_rels.append((sp.name.lower(), sp.relative_to(repo_root).as_posix()))

    if include_ignored_epics:
        ignored_specs: set[str] = set()
    else:
        ignored_specs = _git_ignored_paths(repo_root, [r for _, r in raw_spec_rels])
    for lower_name, rel_sp in raw_spec_rels:
        if rel_sp not in ignored_specs:
            spec_basenames.setdefault(lower_name, []).append(rel_sp)

    for rel_epic in non_unique_epics:
        findings.append(
            RuleLintFinding(
                code="RL-09",
                severity="info",
                layer="L3_repo_contract",
                file=rel_epic,
                line=1,
                excerpt=rel_epic,
                summary="Epic directory does not use EOS's unique-keyed naming pattern (EPIC_<EEE>_<XXX>).",
                recommendation=(
                    "Existing directories do not need renaming, but for new epics adopt unique-keyed "
                    "names (e.g., EPIC_001_ABC) so parallel branches and multi-user Metaswarms never collide."
                ),
            )
        )

    for basename, paths in sorted(spec_basenames.items()):
        if len(paths) > 1:
            findings.append(
                RuleLintFinding(
                    code="RL-09",
                    severity="warning",
                    layer="L3_repo_contract",
                    file=paths[0],
                    line=1,
                    excerpt=", ".join(paths[:4]),
                    summary=f"Duplicate non-unique spec filename {basename!r} appears across {len(paths)} epics.",
                    recommendation=(
                        "Keep legacy docs in place, but adopt unique-keyed spec names "
                        "(<EEE>_<NNN>_<XXX>_<NAME>.md) for new specs so cross-epic references and "
                        "multi-user searches stay unambiguous."
                    ),
                )
            )

    return {
        "epics_scanned": len(epics_found),
        "epics_ignored_skipped": ignored_skipped,
        "non_unique_epic_dirs": non_unique_epics,
    }


def _read_text_if_safe(path: Path, root: Path | None = None) -> str | None:
    if not _is_safe_regular_file(path, root):
        return None
    try:
        return read_text_safe(path, encoding="utf-8", errors="replace")
    except OSError:
        return None


def check_cross_ide_rule_budgets(
    repo_root: Path | str,
    *,
    home_dir: Path | None = None,
    include_global: bool = False,
    client: str | None = None,
) -> dict[str, Any]:
    """Check per-IDE always-on rule truncation/eviction budgets (§2.8).

    Evaluates:
      - ``codex``: 32,768 bytes combined global + repo ``AGENTS.md``
      - ``windsurf``: 6,000 chars/file & 12,000 chars total
      - ``claude``: ``@AGENTS.md`` import + 40,000 chars combined
      - ``cursor``: 12,000 chars always-on ``.mdc`` / ``.cursorrules``
      - ``antigravity``: 16,000 estimated tokens (``chars // 4``) combined global + repo rules
    """
    root = Path(repo_root).expanduser().resolve()
    raw_home = (home_dir or Path.home()).expanduser()
    try:
        home = raw_home.resolve()
    except OSError:
        home = raw_home

    norm_client = str(client).strip().lower() if client else None
    target_clients = (
        [norm_client]
        if (norm_client and norm_client in IDE_RULE_BUDGETS)
        else list(IDE_RULE_BUDGETS.keys())
    )

    results: dict[str, Any] = {}
    warnings: list[RuleLintFinding] = []

    def _collect_bytes_and_chars(entries: list[tuple[str, Path, Path | None, bool]]) -> tuple[int, int, list[tuple[str, int, int]]]:
        total_bytes = 0
        total_chars = 0
        per_file: list[tuple[str, int, int]] = []
        seen: set[Path] = set()
        for disp, p, containment_root, require_always_on in entries:
            if not _is_safe_regular_file(p, containment_root):
                continue
            res_p = p.resolve()
            if res_p in seen:
                continue
            seen.add(res_p)
            txt = _read_text_if_safe(p, containment_root)
            if txt is None:
                continue
            if require_always_on and not _is_always_on_rule_text(txt, display_path=disp, is_global=(containment_root is None)):
                continue
            n_bytes = len(txt.encode("utf-8"))
            n_chars = len(txt)
            total_bytes += n_bytes
            total_chars += n_chars
            per_file.append((disp, n_chars, n_bytes))
        return total_chars, total_bytes, per_file

    # Codex: 32,768 bytes combined global + repo AGENTS.md
    if "codex" in target_clients:
        codex_entries: list[tuple[str, Path, Path | None, bool]] = [("AGENTS.md", root / "AGENTS.md", root, False), (".codex/AGENTS.md", root / ".codex" / "AGENTS.md", root, False)]
        if include_global:
            codex_entries.append(("global:AGENTS.md", home / ".codex" / "AGENTS.md", None, False))
        c_chars, c_bytes, c_files = _collect_bytes_and_chars(codex_entries)
        limit_bytes = int(IDE_RULE_BUDGETS["codex"]["max_combined_bytes"])
        over = c_bytes > limit_bytes
        results["codex"] = {
            "files": [f[0] for f in c_files],
            "combined_bytes": c_bytes,
            "combined_chars": c_chars,
            "limit_bytes": limit_bytes,
            "over_budget": over,
            "ok": not over,
        }
        if over:
            warnings.append(
                RuleLintFinding(
                    code="RL-08",
                    severity="warning",
                    layer="L3_repo_contract",
                    file="AGENTS.md",
                    line=1,
                    excerpt=f"Codex combined AGENTS.md size {c_bytes:,} bytes exceeds {limit_bytes:,}-byte limit",
                    summary="Combined global + repo AGENTS.md exceeds Codex's 32,768-byte context cap and risks silent truncation.",
                    recommendation="Trim always-on AGENTS.md prose and move deep checklists into on-demand skills or docs/.",
                    client="codex",
                )
            )

    # Windsurf: 6,000 chars/file & 12,000 chars total
    if "windsurf" in target_clients:
        ws_entries: list[tuple[str, Path, Path | None, bool]] = [(".windsurfrules", root / ".windsurfrules", root, False)]
        ws_dir = root / ".windsurf" / "rules"
        if ws_dir.is_dir() and not ws_dir.is_symlink():
            for p in sorted(ws_dir.rglob("*")):
                if p.suffix.lower() in (".md", ".mdc", ".txt"):
                    ws_entries.append((p.relative_to(root).as_posix(), p, root, False))
        if include_global:
            ws_entries.append(("global:windsurf/global_rules.md", home / ".codeium" / "windsurf" / "memories" / "global_rules.md", None, False))
            try:
                gws_dir = home / ".windsurf" / "rules"
                if gws_dir.is_dir() and not gws_dir.is_symlink():
                    for p in sorted(gws_dir.glob("*")):
                        if p.suffix.lower() in (".md", ".mdc", ".txt"):
                            ws_entries.append((f"global:windsurf/{p.name}", p, None, False))
            except OSError:
                pass
        w_chars, w_bytes, w_files = _collect_bytes_and_chars(ws_entries)
        per_file_limit = int(IDE_RULE_BUDGETS["windsurf"]["max_file_chars"])
        total_limit = int(IDE_RULE_BUDGETS["windsurf"]["max_combined_chars"])
        oversized_files = [f[0] for f in w_files if f[1] > per_file_limit]
        over = bool(oversized_files) or w_chars > total_limit
        results["windsurf"] = {
            "files": [f[0] for f in w_files],
            "combined_chars": w_chars,
            "combined_bytes": w_bytes,
            "limit_file_chars": per_file_limit,
            "limit_combined_chars": total_limit,
            "oversized_files": oversized_files,
            "over_budget": over,
            "ok": not over,
        }
        if oversized_files:
            warnings.append(
                RuleLintFinding(
                    code="RL-08",
                    severity="warning",
                    layer="L3_repo_contract",
                    file=oversized_files[0],
                    line=1,
                    excerpt=f"Windsurf rule file exceeds {per_file_limit:,}-char limit: {', '.join(oversized_files[:3])}",
                    summary="Windsurf rule file exceeds the 6,000-character per-file cap and risks truncation.",
                    recommendation="Split oversized Windsurf rule files under 6,000 characters and keep combined rules under 12,000 characters.",
                    client="windsurf",
                )
            )
        elif w_chars > total_limit:
            warnings.append(
                RuleLintFinding(
                    code="RL-08",
                    severity="warning",
                    layer="L3_repo_contract",
                    file=w_files[0][0] if w_files else ".windsurfrules",
                    line=1,
                    excerpt=f"Windsurf combined rules {w_chars:,} chars exceeds {total_limit:,}-char limit",
                    summary="Combined Windsurf rules exceed the 12,000-character cap and risk eviction.",
                    recommendation="Condense always-on Windsurf rules to under 12,000 combined characters.",
                    client="windsurf",
                )
            )

    # Claude: @AGENTS.md import + 40,000 chars combined
    if "claude" in target_clients:
        cl_entries: list[tuple[str, Path, Path | None, bool]] = [
            ("CLAUDE.md", root / "CLAUDE.md", root, False),
            (".claude/CLAUDE.md", root / ".claude" / "CLAUDE.md", root, False),
        ]
        if include_global:
            cl_entries.append(("global:CLAUDE.md", home / ".claude" / "CLAUDE.md", None, False))
        claude_text = _read_text_if_safe(root / "CLAUDE.md", root)
        claude_nested_text = _read_text_if_safe(root / ".claude" / "CLAUDE.md", root)
        agents_text = _read_text_if_safe(root / "AGENTS.md", root)
        has_agents_import = bool(
            (claude_text and _has_agents_md_import(claude_text))
            or (claude_nested_text and _has_agents_md_import(claude_nested_text))
        )
        claude_absent = claude_text is None and claude_nested_text is None
        if (has_agents_import or claude_absent) and agents_text is not None:
            cl_entries.append(("AGENTS.md", root / "AGENTS.md", root, False))
        cl_chars, cl_bytes, cl_files = _collect_bytes_and_chars(cl_entries)
        cl_limit = int(IDE_RULE_BUDGETS["claude"]["max_combined_chars"])
        over = cl_chars > cl_limit
        shadowing = bool((claude_text is not None or claude_nested_text is not None) and agents_text is not None and not has_agents_import)
        results["claude"] = {
            "files": [f[0] for f in cl_files],
            "combined_chars": cl_chars,
            "combined_bytes": cl_bytes,
            "limit_chars": cl_limit,
            "has_agents_import": has_agents_import,
            "shadows_agents_md": shadowing,
            "over_budget": over,
            "ok": (not over and not shadowing),
        }
        if over:
            warnings.append(
                RuleLintFinding(
                    code="RL-08",
                    severity="warning",
                    layer="L3_repo_contract",
                    file=cl_files[0][0] if cl_files else "CLAUDE.md",
                    line=1,
                    excerpt=f"Claude combined instructions {cl_chars:,} chars exceeds {cl_limit:,}-char limit",
                    summary="Combined Claude instructions exceed 40,000 characters and risk context dilution or eviction.",
                    recommendation="Keep CLAUDE.md and @AGENTS.md concise; move detailed playbooks to on-demand skills.",
                    client="claude",
                )
            )

    # Cursor: always-on .mdc + .cursorrules
    if "cursor" in target_clients:
        cur_entries: list[tuple[str, Path, Path | None, bool]] = [(".cursorrules", root / ".cursorrules", root, False)]
        cur_dir = root / ".cursor" / "rules"
        if cur_dir.is_dir() and not cur_dir.is_symlink():
            for p in sorted(cur_dir.rglob("*")):
                if p.suffix.lower() in (".md", ".mdc", ".txt"):
                    cur_entries.append((p.relative_to(root).as_posix(), p, root, True))
        if include_global:
            try:
                gcur_dir = home / ".cursor" / "rules"
                if gcur_dir.is_dir() and not gcur_dir.is_symlink():
                    for p in sorted(gcur_dir.glob("*")):
                        if p.suffix.lower() in (".md", ".mdc", ".txt"):
                            cur_entries.append((f"global:cursor/{p.name}", p, None, True))
            except OSError:
                pass
        cur_chars, cur_bytes, cur_files = _collect_bytes_and_chars(cur_entries)
        cur_limit = int(IDE_RULE_BUDGETS["cursor"]["max_always_on_chars"])
        over = cur_chars > cur_limit
        results["cursor"] = {
            "files": [f[0] for f in cur_files],
            "combined_chars": cur_chars,
            "combined_bytes": cur_bytes,
            "limit_chars": cur_limit,
            "over_budget": over,
            "ok": not over,
        }
        if over:
            warnings.append(
                RuleLintFinding(
                    code="RL-08",
                    severity="warning",
                    layer="L3_repo_contract",
                    file=cur_files[0][0] if cur_files else ".cursor/rules/",
                    line=1,
                    excerpt=f"Cursor always-on rules {cur_chars:,} chars exceeds {cur_limit:,}-char limit",
                    summary="Combined always-on Cursor rules (.mdc / .cursorrules) risk eviction.",
                    recommendation="Mark task-specific `.mdc` rules with `alwaysApply: false` or narrow `globs:` patterns.",
                    client="cursor",
                )
            )

    # Antigravity: 16,000 tokens (chars // 4) combined global + repo rules
    if "antigravity" in target_clients:
        ag_entries: list[tuple[str, Path, Path | None, bool]] = [
            ("GEMINI.md", root / "GEMINI.md", root, False),
            ("AGENTS.md", root / "AGENTS.md", root, False),
        ]
        if include_global:
            try:
                gag_dir = home / ".gemini" / "config" / "rules"
                if gag_dir.is_dir() and not gag_dir.is_symlink():
                    for p in sorted(gag_dir.glob("*")):
                        if p.suffix.lower() in (".md", ".mdc", ".txt"):
                            ag_entries.append((f"global:gemini/{p.name}", p, None, True))
            except OSError:
                pass
        ag_chars, ag_bytes, ag_files = _collect_bytes_and_chars(ag_entries)
        cpt = int(IDE_RULE_BUDGETS["antigravity"]["chars_per_token"])
        tok_limit = int(IDE_RULE_BUDGETS["antigravity"]["max_tokens"])
        est_tokens = ag_chars // cpt
        over = est_tokens > tok_limit
        results["antigravity"] = {
            "files": [f[0] for f in ag_files],
            "combined_chars": ag_chars,
            "combined_bytes": ag_bytes,
            "estimated_tokens": est_tokens,
            "limit_tokens": tok_limit,
            "over_budget": over,
            "ok": not over,
        }
        if over:
            warnings.append(
                RuleLintFinding(
                    code="RL-08",
                    severity="warning",
                    layer="L4_personal" if include_global else "L3_repo_contract",
                    file=ag_files[0][0] if ag_files else "GEMINI.md",
                    line=1,
                    excerpt=f"Antigravity combined rules ~{est_tokens:,} tokens ({ag_chars:,} chars) exceeds {tok_limit:,}-token budget",
                    summary="Combined Antigravity rules risk exceeding the 16k-token budget and dropping rules.",
                    recommendation="Convert deep checklists into conditional rules or on-demand skills to keep always-on rules under 16k tokens.",
                    client="antigravity",
                )
            )

    return {
        "budgets": results,
        "findings": warnings,
    }


def lint_repo_rules(
    repo_root: Path | str,
    *,
    include_global: bool = False,
    global_home: Path | None = None,
    extra_files: list[Path | str] | None = None,
    push_policy: str | None = None,
    audit_bloat: bool = False,
    include_shipped: bool = False,
    include_ignored_epics: bool = False,
    client: str | None = None,
) -> dict[str, Any]:
    """Run read-only heuristic rule-conflict and naming-hygiene checks on ``repo_root``."""
    root = Path(repo_root).expanduser().resolve()
    eff_push_policy = _resolve_lint_push_policy(root, push_policy)
    eff_client = str(client).strip().lower() if client else None
    if eff_client in ("", "all"):
        eff_client = None

    def _client_in_scope(prov: str) -> bool:
        if eff_client is None:
            return True
        return prov in (eff_client, "repo_shared")

    findings: list[RuleLintFinding] = []
    scanned_files: list[str] = []
    rule_clients: dict[str, str] = {}

    repo_files = _discover_repo_rule_files(root)
    any_repo_mentions_eos = False
    for p in repo_files:
        rel = p.relative_to(root).as_posix()
        prov = _infer_rule_client(p, display_path=rel, is_global=False)
        if not _client_in_scope(prov):
            continue
        scanned_files.append(rel)
        rule_clients[rel] = prov
        mentions_eos, _ = _lint_single_file(
            p,
            display_path=rel,
            is_global=False,
            findings=findings,
            push_policy=eff_push_policy,
            audit_bloat=audit_bloat,
            client=prov,
        )
        if mentions_eos:
            any_repo_mentions_eos = True

    if include_shipped:
        seen_resolved = {p.resolve() for p in repo_files}
        for sp in _discover_shipped_rule_files(root):
            if sp.resolve() in seen_resolved:
                continue
            rel = sp.relative_to(root).as_posix()
            prov = _infer_rule_client(sp, display_path=rel, is_global=False)
            if not _client_in_scope(prov):
                continue
            scanned_files.append(rel)
            rule_clients[rel] = prov
            is_ref_doc = sp.name in _SKIP_EOS_SHIPPED_BASENAMES
            _lint_single_file(
                sp,
                display_path=rel,
                is_global=False,
                findings=findings,
                push_policy=eff_push_policy,
                audit_bloat=True,
                bloat_only=is_ref_doc,
                client=prov,
            )

    skipped_global_paths: list[str] = []
    if include_global:
        for gp in _discover_global_rule_files(global_home, skipped=skipped_global_paths):
            prov = _infer_rule_client(gp, display_path=f"global:{gp.name}", is_global=True)
            if not _client_in_scope(prov):
                continue
            disp = f"global:{gp.name}"
            scanned_files.append(disp)
            rule_clients[disp] = prov
            _lint_single_file(
                gp,
                display_path=disp,
                is_global=True,
                findings=findings,
                push_policy=eff_push_policy,
                audit_bloat=audit_bloat,
                client=prov,
            )
        for skipped_desc in skipped_global_paths:
            findings.append(
                RuleLintFinding(
                    code="RL-09",
                    severity="info",
                    layer="L4_personal",
                    file=skipped_desc,
                    line=1,
                    excerpt=skipped_desc,
                    summary="Skipped unreadable global rule path (e.g. sandboxed PermissionError).",
                    recommendation=(
                        "Run `check-rules --include-global` outside a restricted sandbox if you "
                        "want this personal rule directory audited."
                    ),
                )
            )

    for ef in extra_files or []:
        ep = Path(ef).expanduser().resolve()
        if _is_safe_regular_file(ep):
            try:
                disp = ep.relative_to(root).as_posix()
            except ValueError:
                disp = ep.name
            prov = _infer_rule_client(ep, display_path=disp, is_global=False)
            if not _client_in_scope(prov):
                continue
            scanned_files.append(disp)
            rule_clients[disp] = prov
            mentions_eos, _ = _lint_single_file(
                ep,
                display_path=disp,
                is_global=False,
                findings=findings,
                push_policy=eff_push_policy,
                audit_bloat=audit_bloat,
                client=prov,
            )
            if mentions_eos:
                any_repo_mentions_eos = True

    # C-01: Detect CLAUDE.md (or .claude/CLAUDE.md) shadowing AGENTS.md without @AGENTS.md import
    if _client_in_scope("claude"):
        agents_txt = _read_text_if_safe(root / "AGENTS.md", root)
        claude_txt = _read_text_if_safe(root / "CLAUDE.md", root)
        claude_nested_txt = _read_text_if_safe(root / ".claude" / "CLAUDE.md", root)
        if agents_txt is not None:
            shadow_file: str | None = None
            if claude_txt is not None and not _has_agents_md_import(claude_txt):
                shadow_file = "CLAUDE.md"
            elif claude_txt is None and claude_nested_txt is not None and not _has_agents_md_import(claude_nested_txt):
                shadow_file = ".claude/CLAUDE.md"
            if shadow_file is not None:
                findings.append(
                    RuleLintFinding(
                        code="RL-09",
                        severity="warning",
                        layer="L3_repo_contract",
                        file=shadow_file,
                        line=1,
                        excerpt=f"{shadow_file} exists alongside AGENTS.md without '@AGENTS.md'",
                        summary=f"{shadow_file} shadows repository AGENTS.md in Claude Code because '@AGENTS.md' is missing.",
                        recommendation=(
                            f"Add '@AGENTS.md' on line 1 of {shadow_file} so Claude Code loads the shared repository rules "
                            "alongside Claude-specific instructions."
                        ),
                        client="claude",
                    )
                )

    # Cross-IDE Rule Budget & Eviction Guard (§2.8)
    budget_res = check_cross_ide_rule_budgets(
        root,
        home_dir=global_home,
        include_global=include_global,
        client=eff_client,
    )
    for bf in budget_res["findings"]:
        if _client_in_scope(bf.client):
            findings.append(bf)

    # RL-09: Warn if SwarmCNS/EOS is vendored (cns/epic.py or eos/epic.py) or configured as a Thin Repo
    # (cns/cns_repo_config.yaml or eos/cns_repo_config.yaml without epic.py) and repo has instruction files
    # that never wire SwarmCNS.
    has_vendored_eos = (root / "cns" / "epic.py").is_file() or (root / "eos" / "epic.py").is_file()
    has_thin_cns = not has_vendored_eos and (
        (root / "cns" / "cns_repo_config.yaml").is_file()
        or (root / "eos" / "cns_repo_config.yaml").is_file()
        or (root / "eos" / "eos_repo_config.yaml").is_file()
    )
    if (has_vendored_eos or has_thin_cns) and repo_files and not any_repo_mentions_eos and eff_client is None:
        if has_vendored_eos:
            vendored_dir = "cns" if (root / "cns" / "epic.py").is_file() else "eos"
            excerpt_txt = f"No repo instruction file references CNS_AGENT_RULES.md or {vendored_dir}/epic.py"
            summary_txt = (
                f"SwarmCNS is installed in {vendored_dir}/, but repository agent instructions do not wire CNS_AGENT_RULES.md."
            )
            rec_txt = (
                f"Add a concise pointer to {vendored_dir}/CNS_AGENT_RULES.md and specs/CNS_HOME.md in "
                "AGENTS.md, CLAUDE.md, or .cursor/rules/cns.mdc so all coding agents and "
                "Metaswarm contributors follow the same contract."
            )
        else:
            thin_dir = "cns" if (root / "cns" / "cns_repo_config.yaml").is_file() else "eos"
            excerpt_txt = f"No repo instruction file references SwarmCNS (`cns` CLI or {thin_dir}/cns_repo_config.yaml)"
            summary_txt = (
                f"Thin-Repo SwarmCNS config ({thin_dir}/cns_repo_config.yaml) is present, "
                "but repository agent instructions do not wire SwarmCNS."
            )
            rec_txt = (
                f"Run `cns init` (or add a consent-first SwarmCNS block referencing `{thin_dir}/cns_repo_config.yaml` "
                "and `cns status` in AGENTS.md) so coding agents follow the repository contract."
            )
        findings.append(
            RuleLintFinding(
                code="RL-09",
                severity="warning",
                layer="L3_repo_contract",
                file=repo_files[0].relative_to(root).as_posix(),
                line=1,
                excerpt=excerpt_txt,
                summary=summary_txt,
                recommendation=rec_txt,
            )
        )

    naming_stats = _lint_epic_and_spec_naming(
        root,
        findings,
        include_ignored_epics=include_ignored_epics,
    )

    # Audit modular .cns/rules/*.md metadata, symlink containment, and PRIV-06 posture.
    repo_local_rules_meta: dict[str, Any] = {
        "count": 0,
        "rejected": 0,
        "read_only": False,
    }
    if _cns_hooks is not None and hasattr(_cns_hooks, "discover_repo_local_rules"):
        disc = _cns_hooks.discover_repo_local_rules(root, viewer_visibility="local_private")
        repo_local_rules_meta = {
            "count": len(disc.get("rules") or []),
            "rejected": len(disc.get("rejected") or []),
            "read_only": bool(disc.get("read_only", False)),
            "trust_reason": disc.get("trust_reason"),
            "posture": disc.get("posture"),
        }
        for rej in disc.get("rejected") or []:
            findings.append(
                RuleLintFinding(
                    code="RL-09",
                    severity="error" if "escape" in rej["reason"] else "warning",
                    layer="L1_host_safety",
                    file=rej["rel_path"],
                    line=1,
                    excerpt=rej["reason"],
                    summary=f"Modular rule under .cns/rules/ was rejected ({rej['reason']}).",
                    recommendation=(
                        "Keep `.cns/rules/*.md` files as regular non-symlink Markdown files "
                        "strictly inside the repository root."
                    ),
                )
            )
        for rm in disc.get("rules") or []:
            if rm.get("front_matter_error"):
                findings.append(
                    RuleLintFinding(
                        code="RL-09",
                        severity="warning",
                        layer="L3_repo_contract",
                        file=rm["rel_path"],
                        line=1,
                        excerpt=str(rm["front_matter_error"]),
                        summary="Invalid YAML front-matter in modular `.cns/rules/` file.",
                        recommendation="Fix the leading `---` YAML block (`scope`, `applies_to`, `visibility`, `trigger`).",
                    )
                )
            if not rm.get("priv06_ok", True):
                findings.append(
                    RuleLintFinding(
                        code="RL-09",
                        severity="warning",
                        layer="L1_host_safety",
                        file=rm["rel_path"],
                        line=1,
                        excerpt=str(rm.get("priv06_reason") or "priv06_violation"),
                        summary=f"Modular rule violates PRIV-06 posture check ({rm.get('priv06_reason')}).",
                        recommendation=(
                            "Move private rules to gitignored `.cns-local/` storage or mark "
                            "`visibility: public` with zero private paths."
                        ),
                    )
                )

    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings if f.severity == "warning"]
    infos = [f for f in findings if f.severity == "info"]

    return {
        "ok": len(errors) == 0,
        "strict_ok": len(errors) == 0 and len(warnings) == 0,
        "repo_root": str(root),
        "client_scope": eff_client or "all",
        "scanned_files": scanned_files,
        "rule_clients": rule_clients,
        "skipped_global_paths": skipped_global_paths,
        "epics_scanned": naming_stats["epics_scanned"],
        "epics_ignored_skipped": naming_stats["epics_ignored_skipped"],
        "ide_rule_budgets": budget_res["budgets"],
        "repo_local_rules": repo_local_rules_meta,
        "counts": {
            "errors": len(errors),
            "warnings": len(warnings),
            "info": len(infos),
        },
        "findings": [f.to_dict() for f in findings],
    }


def format_lint_report(report: dict[str, Any]) -> str:
    counts = report["counts"]
    epics_scanned = int(report.get("epics_scanned") or 0)
    ignored_skipped = int(report.get("epics_ignored_skipped") or 0)
    if epics_scanned == 0 and ignored_skipped > 0:
        epic_label = (
            f"epics_scanned: 0 ({ignored_skipped} gitignored epics skipped; "
            "pass --include-ignored-epics to scan)"
        )
    else:
        epic_label = f"{epics_scanned} epic(s)"
        if ignored_skipped > 0:
            epic_label += f" ({ignored_skipped} gitignored skipped)"
    header = (
        f"SwarmCNS Rule-Conflict Linter — scanned {len(report['scanned_files'])} rule file(s), "
        f"{epic_label}: "
        f"{counts['errors']} error(s), {counts['warnings']} warning(s), {counts['info']} info"
    )
    lines = [header]
    if not report["findings"]:
        lines.append("OK: no rule conflicts or naming-hygiene issues detected.")
        return "\n".join(lines)

    for f in report["findings"]:
        tag = f["severity"].upper()
        client_tag = f.get("client")
        client_suffix = f" [client={client_tag}]" if client_tag and client_tag != "repo_shared" else ""
        lines.append("")
        lines.append(f"[{tag}] {f['code']} ({f['layer']}) {f['file']}:{f['line']}{client_suffix}")
        lines.append(f"  Excerpt: {f['excerpt']}")
        lines.append(f"  Issue:   {f['summary']}")
        lines.append(f"  Fix:     {f['recommendation']}")
    return "\n".join(lines)


__all__ = [
    "ALWAYS_ON_BUDGET_WARN_CHARS",
    "IDE_RULE_BUDGETS",
    "REPO_RULE_FILES",
    "RL12_BOOSTER_COUNT_THRESHOLD",
    "RL12_BOOSTER_DENSITY_PER_1000",
    "RuleLintFinding",
    "VALID_RULE_CLIENTS",
    "check_cross_ide_rule_budgets",
    "format_lint_report",
    "lint_repo_rules",
    "lint_rule_text",
]
