"""Authoritative zero-I/O Dashboard Navigation Registry & Safe Settings Action Registry.

Single source of truth for:
1. Canonical top-level Dashboard tabs, sub-tabs, and Settings ``data-cns-section`` anchors
   (plus a dynamic SPI extension slot for ``ext-*`` plugin tabs).
2. The 4-segment canonical deep-link codec ``[[CNS_NAV:tab:subtab:section:query]]``.
3. Allowlisted Safe UI Preference actions vs. Confirmed Repo Config actions.
4. Pure finite decision gate ``evaluate_chat_nav_action_gate(...)`` for Lean 4 export.

Zero disk I/O and zero network imports by design.
"""

from __future__ import annotations

import re
from typing import Any

_A2A_COMPOSITION_HEADING_I18N = "a2a_composition.heading"
NAV_SCHEMA_VERSION = 1

# Strict 4-segment deep-link codec: [[CNS_NAV:tab:subtab:section:query]]
NAV_TOKEN_RE = re.compile(
    r"\[\[CNS_NAV:([A-Za-z0-9._-]{1,64}):([A-Za-z0-9._-]{0,64}):([A-Za-z0-9._-]{0,64}):([^\[\]\r\n]{0,160})\]\]"
)

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SAFE_SEG_RE = re.compile(r"[^A-Za-z0-9._-]")

CANONICAL_TOP_TABS: tuple[dict[str, Any], ...] = (
    {
        "id": "overview",
        "kind": "core",
        "label_key": "tabs.overview",
        "default_label": "Overview",
        "panel_id": "panel-overview",
        "subtabs": (),
        "aliases": ("home", "summary", "status"),
    },
    {
        "id": "mission",
        "kind": "core",
        "label_key": "tabs.mission",
        "default_label": "Mission",
        "panel_id": "panel-mission",
        "subtabs": (),
        "aliases": ("frontier", "lens"),
    },
    {
        "id": "kanban",
        "kind": "core",
        "label_key": "tabs.kanban",
        "default_label": "Kanban",
        "panel_id": "panel-kanban",
        "subtabs": ("board", "list", "waiting", "archive", "trash"),
        "aliases": ("cards", "tasks", "queue"),
    },
    {
        "id": "epics",
        "kind": "core",
        "label_key": "tabs.epics",
        "default_label": "Epics & Specs",
        "panel_id": "panel-epics",
        "subtabs": ("active", "complete", "specs"),
        "aliases": ("epic", "specs", "roadmap"),
    },
    {
        "id": "board",
        "kind": "module_promoted",
        "label_key": "tabs.board",
        "default_label": "Board & Swarms",
        "panel_id": "panel-board",
        "subtabs": ("stream", "direct", "decisions", "presence", "quarantine"),
        "aliases": ("swarms", "direct", "inbox", "attention", "mentions", "decisions"),
    },
    {
        "id": "graphs",
        "kind": "core",
        "label_key": "tabs.graphs",
        "default_label": "Graphs",
        "panel_id": "panel-graphs",
        "subtabs": ("dag", "dependencies", "progress", "hebbian"),
        "aliases": ("graph", "dag", "map", "progress"),
    },
    {
        "id": "audit",
        "kind": "core",
        "label_key": "tabs.audit",
        "default_label": "Audit & Rules",
        "panel_id": "panel-audit",
        "subtabs": ("rules", "approvals", "privacy", "security", "doctor"),
        "aliases": ("approvals", "rules", "governance", "security"),
    },
    {
        "id": "chronology",
        "kind": "core",
        "label_key": "tabs.chronology",
        "default_label": "Chronology",
        "panel_id": "panel-chronology",
        "subtabs": ("timeline", "releases"),
        "aliases": ("timeline", "history"),
    },
    {
        "id": "finops",
        "kind": "module_promoted",
        "label_key": "tabs.finops",
        "default_label": "FinOps",
        "panel_id": "panel-finops",
        "subtabs": ("spend", "models", "budget"),
        "aliases": ("cost", "costs", "tokens", "usage", "budget"),
    },
    {
        "id": "mod-orchestration",
        "kind": "module",
        "label_key": "modules.orchestration",
        "default_label": "Orchestration",
        "panel_id": "panel-module",
        "subtabs": ("runs", "sentinels", "personas", "teams", "chains"),
        "aliases": ("orchestration", "sentinels", "chains", "personas", "teams", "autopilot"),
    },
    {
        "id": "settings",
        "kind": "modal",
        "label_key": "topbar.settings",
        "default_label": "Settings",
        "panel_id": "inspectorDialog",
        "subtabs": ("general", "privacy", "streams", "models"),
        "aliases": ("prefs", "preferences", "config", "configuration"),
    },
)

SETTINGS_SECTIONS: tuple[dict[str, Any], ...] = (
    # --- General ---
    {
        "tab": "settings",
        "subtab": "general",
        "section": "language",
        "anchor": "language",
        "label_key": "settings.language_section",
        "default_label": "Language & Locale",
        "default_collapsed": False,
        "keywords": ("language", "locale", "i18n", "rtl", "translation"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "repo_purpose",
        "anchor": "repo_purpose",
        "label_key": "repo_purpose.heading",
        "default_label": "Repository Purpose & Modules",
        "default_collapsed": False,
        "keywords": ("purpose", "modules", "profile", "solo", "team"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "team",
        "anchor": "team",
        "label_key": "settings.team_title",
        "default_label": "Team & Governance",
        "default_collapsed": True,
        "keywords": ("team", "governance", "policy", "leader", "multi-user"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "alerts",
        "anchor": "alerts",
        "label_key": "settings.alerts_title",
        "default_label": "Desktop Alerts",
        "default_collapsed": True,
        "keywords": ("alerts", "notifications", "desktop", "bell"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "chat_fab",
        "anchor": "chat_fab",
        "label_key": "settings.fab_title",
        "default_label": "Floating Chat Button",
        "default_collapsed": True,
        "keywords": ("chat", "fab", "button", "floating", "assistant"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "updates",
        "anchor": "updates",
        "label_key": "settings.updates_title",
        "default_label": "Update Checks",
        "default_collapsed": True,
        "keywords": ("updates", "version", "release", "upgrade"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "registration",
        "anchor": "registration",
        "label_key": "registration.settings_title",
        "default_label": "Release Notifications & Feed",
        "default_collapsed": True,
        "keywords": ("registration", "feed", "atom", "banner", "newsletter"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "whats_new",
        "anchor": "whats_new",
        "label_key": "whats_new.settings_title",
        "default_label": "What's New",
        "default_collapsed": True,
        "keywords": ("whats new", "changelog", "notes"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "preflight",
        "anchor": "preflight",
        "label_key": "settings.preflight_title",
        "default_label": "Preflight Coherence Gate",
        "default_collapsed": True,
        "keywords": ("preflight", "coherence", "gate", "claim", "block"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "adaptive_orchestration",
        "anchor": "adaptive_orchestration",
        "label_key": "settings.adaptive_title",
        "default_label": "Adaptive Orchestration",
        "default_collapsed": True,
        "keywords": ("adaptive", "orchestration", "topology", "micro-swarm"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "runtime_scale",
        "anchor": "runtime_scale",
        "label_key": "hsc.scale.title",
        "default_label": "Runtime Scale & Sharding",
        "default_collapsed": True,
        "keywords": ("scale", "scaling", "sharding", "hyperscale", "performance"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "pods_wizard",
        "anchor": "pods_wizard",
        "label_key": "pods_wizard.heading",
        "default_label": "Hyperscale Pods",
        "default_collapsed": True,
        "keywords": ("pods", "fleet", "multipod", "scaling pods", "bootstrap"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "finops_auto_ingest",
        "anchor": "finops_auto_ingest",
        "label_key": "settings.finops_auto_ingest_title",
        "default_label": "FinOps Auto-Import IDE Costs",
        "default_collapsed": True,
        "keywords": ("finops", "cost", "billing", "ingest", "auto-import", "subscription"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "shipped_gc",
        "anchor": "shipped_gc",
        "label_key": "settings.gc_shipped_title",
        "default_label": "Shipped Garbage Collection",
        "default_collapsed": True,
        "keywords": ("gc", "shipped", "cleanup", "sentinels", "archive", "stale"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "upstream_watch",
        "anchor": "upstream_watch",
        "label_key": "settings.upstream_title",
        "default_label": "Upstream Watch",
        "default_collapsed": True,
        "keywords": ("upstream", "watch", "dependency", "drift"),
    },
    {
        "tab": "settings",
        "subtab": "general",
        "section": "cloud_agents",
        "anchor": "cloud_agents",
        "label_key": "settings.cloud_title",
        "default_label": "Cloud Agents",
        "default_collapsed": True,
        "keywords": ("cloud", "workers", "tokens", "remote"),
    },
    # --- Privacy ---
    {
        "tab": "settings",
        "subtab": "privacy",
        "section": "privacy_posture",
        "anchor": "privacy_posture",
        "label_key": "settings.tab_privacy",
        "default_label": "Privacy Posture & Scopes",
        "default_collapsed": False,
        "keywords": ("privacy", "posture", "public", "private", "priv-06", "scopes"),
    },
    {
        "tab": "settings",
        "subtab": "privacy",
        "section": "privacy_exceptions",
        "anchor": "privacy_exceptions",
        "label_key": "settings.privacy_exceptions_title",
        "default_label": "Privacy Exceptions",
        "default_collapsed": True,
        "keywords": ("privacy", "exception", "revoke", "audit"),
    },
    # --- Streams ---
    {
        "tab": "settings",
        "subtab": "streams",
        "section": "streams_list",
        "anchor": "streams_list",
        "label_key": "settings.tab_streams",
        "default_label": "Configured Streams",
        "default_collapsed": False,
        "keywords": ("streams", "standing", "inbox", "crm", "ideas", "roadmap"),
    },
    {
        "tab": "settings",
        "subtab": "streams",
        "section": "intake_routing",
        "anchor": "intake_routing",
        "label_key": "settings.intake_routing_title",
        "default_label": "Intake Routing Rules",
        "default_collapsed": True,
        "keywords": ("intake", "routing", "triage", "destination", "bridge"),
    },
    # --- Models & AI ---
    {
        "tab": "settings",
        "subtab": "models",
        "section": "models_simple",
        "anchor": "models_simple",
        "label_key": "settings.tab_models",
        "default_label": "Assistant Provider & Model",
        "default_collapsed": False,
        "keywords": ("model", "models", "provider", "ai", "llm", "ollama", "openai", "anthropic", "gemini", "budget", "cap"),
    },
    {
        "tab": "settings",
        "subtab": "models",
        "section": "models_advanced",
        "anchor": "models_advanced",
        "label_key": "settings.models_mode_advanced",
        "default_label": "Advanced Model Routing & Caps",
        "default_collapsed": True,
        "keywords": ("routing", "fallback", "replicas", "advanced", "caps", "effort"),
    },
    {
        "tab": "settings",
        "subtab": "models",
        "section": "a2a_composition",
        "anchor": "a2a_composition",
        "label_key": _A2A_COMPOSITION_HEADING_I18N,
        "default_label": "Agent Composition (A2A)",
        "default_collapsed": True,
        "keywords": ("a2a", "composition", "preset", "specialist", "agent"),
    },
)

CANONICAL_NAV_TARGETS: tuple[dict[str, Any], ...] = (
    *CANONICAL_TOP_TABS,
    *SETTINGS_SECTIONS,
)

# Allowlisted client-side safe UI preferences (auto-apply with Undo toast).
SAFE_UI_PREF_ACTIONS: dict[str, dict[str, Any]] = {
    "ui.theme": {
        "action_id": "ui.theme",
        "tier": "safe_ui_pref",
        "label": "Dashboard color theme",
        "nav_target": "settings:general:language:",
        "value_type": "enum",
        "allowed_values": ("system", "light", "dark"),
        "requires_confirm": False,
        "requires_priv06_check": False,
        "requires_action_policy": False,
    },
    "ui.locale": {
        "action_id": "ui.locale",
        "tier": "safe_ui_pref",
        "label": "Dashboard display language",
        "nav_target": "settings:general:language:",
        "value_type": "enum",
        "allowed_values": ("en", "es", "fr", "de", "pt", "ja", "zh", "zh-TW", "ar", "ko", "hi", "it", "nl", "he"),
        "requires_confirm": False,
        "requires_priv06_check": False,
        "requires_action_policy": False,
    },
    "ui.chat_fab_visible": {
        "action_id": "ui.chat_fab_visible",
        "tier": "safe_ui_pref",
        "label": "Show floating Chat button",
        "nav_target": "settings:general:chat_fab:",
        "value_type": "bool",
        "allowed_values": (True, False),
        "requires_confirm": False,
        "requires_priv06_check": False,
        "requires_action_policy": False,
    },
    "ui.auto_refresh": {
        "action_id": "ui.auto_refresh",
        "tier": "safe_ui_pref",
        "label": "Auto-refresh live dashboard",
        "nav_target": "overview:::",
        "value_type": "bool",
        "allowed_values": (True, False),
        "requires_confirm": False,
        "requires_priv06_check": False,
        "requires_action_policy": False,
    },
    "ui.alerts_enabled": {
        "action_id": "ui.alerts_enabled",
        "tier": "safe_ui_pref",
        "label": "Desktop notification alerts",
        "nav_target": "settings:general:alerts:",
        "value_type": "bool",
        "allowed_values": (True, False),
        "requires_confirm": False,
        "requires_priv06_check": False,
        "requires_action_policy": False,
    },
    "ui.updates_opt_in": {
        "action_id": "ui.updates_opt_in",
        "tier": "safe_ui_pref",
        "label": "Check for SwarmCNS updates",
        "nav_target": "settings:general:updates:",
        "value_type": "bool",
        "allowed_values": (True, False),
        "requires_confirm": False,
        "requires_priv06_check": False,
        "requires_action_policy": False,
    },
    "ui.registration_banner_hidden": {
        "action_id": "ui.registration_banner_hidden",
        "tier": "safe_ui_pref",
        "label": "Hide release registration banner",
        "nav_target": "settings:general:registration:",
        "value_type": "bool",
        "allowed_values": (True, False),
        "requires_confirm": False,
        "requires_priv06_check": False,
        "requires_action_policy": False,
    },
    "ui.settings_models_mode": {
        "action_id": "ui.settings_models_mode",
        "tier": "safe_ui_pref",
        "label": "Models settings view mode",
        "nav_target": "settings:models:models_simple:",
        "value_type": "enum",
        "allowed_values": ("simple", "advanced"),
        "requires_confirm": False,
        "requires_priv06_check": False,
        "requires_action_policy": False,
    },
}

# Allowlisted repo-configuration actions (render Before/After diff, require explicit confirm).
CONFIRM_REPO_CONFIG_ACTIONS: dict[str, dict[str, Any]] = {
    "config.preflight_mode": {
        "action_id": "config.preflight_mode",
        "tier": "confirm_repo_config",
        "label": "Preflight coherence mode",
        "nav_target": "settings:general:preflight:",
        "value_type": "enum",
        "allowed_values": ("off", "light", "deep"),
        "requires_confirm": True,
        "requires_priv06_check": True,
        "requires_action_policy": True,
    },
    "config.preflight_block_on": {
        "action_id": "config.preflight_block_on",
        "tier": "confirm_repo_config",
        "label": "Preflight blocking policy",
        "nav_target": "settings:general:preflight:",
        "value_type": "enum",
        "allowed_values": ("hard_only", "warn_only"),
        "requires_confirm": True,
        "requires_priv06_check": True,
        "requires_action_policy": True,
    },
    "config.finops_auto_ingest_enabled": {
        "action_id": "config.finops_auto_ingest_enabled",
        "tier": "confirm_repo_config",
        "label": "FinOps auto-import IDE costs",
        "nav_target": "settings:general:finops_auto_ingest:",
        "value_type": "bool",
        "allowed_values": (True, False),
        "requires_confirm": True,
        "requires_priv06_check": True,
        "requires_action_policy": True,
    },
    "config.finops_auto_ingest_cooldown_minutes": {
        "action_id": "config.finops_auto_ingest_cooldown_minutes",
        "tier": "confirm_repo_config",
        "label": "FinOps auto-import cooldown (minutes)",
        "nav_target": "settings:general:finops_auto_ingest:",
        "value_type": "int",
        "min_val": 5,
        "max_val": 1440,
        "requires_confirm": True,
        "requires_priv06_check": True,
        "requires_action_policy": True,
    },
    "config.finops_billing_mode": {
        "action_id": "config.finops_billing_mode",
        "tier": "confirm_repo_config",
        "label": "FinOps billing mode",
        "nav_target": "settings:general:finops_auto_ingest:",
        "value_type": "enum",
        "allowed_values": ("api", "subscription"),
        "requires_confirm": True,
        "requires_priv06_check": True,
        "requires_action_policy": True,
    },
    "config.chat_provider": {
        "action_id": "config.chat_provider",
        "tier": "confirm_repo_config",
        "label": "Assistant LLM provider",
        "nav_target": "settings:models:models_simple:",
        "value_type": "enum",
        "allowed_values": ("local", "ollama", "lmstudio", "openrouter", "openai", "anthropic", "gemini", "deepseek", "xai", "groq", "mistral", "openai_compat"),
        "requires_confirm": True,
        "requires_priv06_check": True,
        "requires_action_policy": True,
    },
    "config.chat_model": {
        "action_id": "config.chat_model",
        "tier": "confirm_repo_config",
        "label": "Assistant LLM model",
        "nav_target": "settings:models:models_simple:",
        "value_type": "str",
        "max_len": 128,
        "requires_confirm": True,
        "requires_priv06_check": True,
        "requires_action_policy": True,
    },
    "config.chat_local_slash_fast_path": {
        "action_id": "config.chat_local_slash_fast_path",
        "tier": "confirm_repo_config",
        "label": "Local $0 slash-command fast path",
        "nav_target": "settings:models:models_simple:",
        "value_type": "bool",
        "allowed_values": (True, False),
        "requires_confirm": True,
        "requires_priv06_check": True,
        "requires_action_policy": True,
    },
    "config.privacy_posture": {
        "action_id": "config.privacy_posture",
        "tier": "confirm_repo_config",
        "label": "Repository privacy posture",
        "nav_target": "settings:privacy:privacy_posture:",
        "value_type": "enum",
        "allowed_values": ("local_only", "private_team", "private_may_publish", "public"),
        "requires_confirm": True,
        "requires_priv06_check": True,
        "requires_action_policy": True,
    },
}

ALL_SETTINGS_ACTIONS: dict[str, dict[str, Any]] = {
    **SAFE_UI_PREF_ACTIONS,
    **CONFIRM_REPO_CONFIG_ACTIONS,
}


def sanitize_nav_segment(raw: str | None, *, is_query: bool = False) -> str:
    """Strip control characters and delimiter tokens from a deep-link segment."""
    txt = _CTRL_RE.sub("", str(raw or "")).strip()
    if is_query:
        txt = txt.replace("[", "").replace("]", "").replace(":", " ")
        return txt[:160].strip()
    txt = _SAFE_SEG_RE.sub("", txt)
    return txt[:64]


def encode_nav_token(
    tab: str,
    subtab: str = "",
    section: str = "",
    query: str = "",
) -> str:
    """Encode a canonical 4-segment ``[[CNS_NAV:tab:subtab:section:query]]`` deep-link."""
    t_seg = sanitize_nav_segment(tab) or "overview"
    st_seg = sanitize_nav_segment(subtab)
    sec_seg = sanitize_nav_segment(section)
    q_seg = sanitize_nav_segment(query, is_query=True)
    return f"[[CNS_NAV:{t_seg}:{st_seg}:{sec_seg}:{q_seg}]]"


def parse_nav_tokens(text: str) -> list[dict[str, str]]:
    """Extract all valid 4-segment ``[[CNS_NAV:...]]`` deep-links from text."""
    out: list[dict[str, str]] = []
    for m in NAV_TOKEN_RE.finditer(str(text or "")):
        out.append(
            {
                "raw": m.group(0),
                "tab": m.group(1),
                "subtab": m.group(2),
                "section": m.group(3),
                "query": m.group(4).strip(),
            }
        )
    return out


def resolve_nav_target(target_id_or_alias: str) -> dict[str, Any] | None:
    """Resolve a tab/subtab/section ID or alias to its canonical target dict."""
    key = str(target_id_or_alias or "").strip().lower()
    if not key:
        return None
    for sec in SETTINGS_SECTIONS:
        if sec["section"].lower() == key or sec["anchor"].lower() == key:
            return dict(sec)
    for tab in CANONICAL_TOP_TABS:
        if tab["id"].lower() == key:
            return dict(tab)
    for tab in CANONICAL_TOP_TABS:
        if key in tuple(str(a).lower() for a in (tab.get("aliases") or ())):
            return dict(tab)
    return None


def validate_setting_action_value(action_id: str, value: Any) -> tuple[bool, Any, str]:
    """Validate and normalize a proposed value against the allowlisted Settings Action Registry."""
    spec = ALL_SETTINGS_ACTIONS.get(str(action_id or "").strip())
    if spec is None:
        return False, None, "ERR_UNKNOWN_ACTION"
    vtype = spec.get("value_type")
    if vtype == "bool":
        if isinstance(value, bool):
            return True, value, "OK"
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "1", "yes", "on"):
                return True, True, "OK"
            if low in ("false", "0", "no", "off"):
                return True, False, "OK"
        return False, None, "ERR_INVALID_BOOL"
    if vtype == "int":
        if isinstance(value, bool):
            return False, None, "ERR_INVALID_INT"
        try:
            num = int(str(value).strip())
        except (TypeError, ValueError):
            return False, None, "ERR_INVALID_INT"
        min_v = spec.get("min_val")
        max_v = spec.get("max_val")
        if min_v is not None and num < int(min_v):
            return False, None, "ERR_OUT_OF_RANGE"
        if max_v is not None and num > int(max_v):
            return False, None, "ERR_OUT_OF_RANGE"
        return True, num, "OK"
    if vtype == "enum":
        allowed = spec.get("allowed_values") or ()
        if isinstance(value, str):
            s = value.strip()
            for opt in allowed:
                if isinstance(opt, str) and opt.lower() == s.lower():
                    return True, opt, "OK"
        return False, None, "ERR_INVALID_ENUM"
    if vtype == "str":
        if not isinstance(value, str):
            return False, None, "ERR_INVALID_STR"
        cleaned = _CTRL_RE.sub("", value).strip()
        max_len = int(spec.get("max_len") or 128)
        if len(cleaned) > max_len:
            return False, None, "ERR_STR_TOO_LONG"
        return True, cleaned, "OK"
    return False, None, "ERR_UNSUPPORTED_TYPE"


def evaluate_chat_nav_action_gate(
    action_known: bool,
    is_safe_ui_pref: bool,
    has_user_confirm: bool,
    is_readonly: bool,
    csrf_valid: bool,
    action_policy_allows: bool,
    priv06_allows: bool,
) -> tuple[bool, str, str]:
    """Pure finite decision gate for Chat-driven Settings actions (Lean 4 export source).

    Returns ``(allowed, mode, reason_code)`` where ``mode`` is one of:
    ``"deny"``, ``"propose"``, ``"apply_ui_pref"``, ``"apply_repo_config"``.
    """
    if not action_known:
        return (False, "deny", "ERR_UNKNOWN_ACTION")
    if not csrf_valid:
        return (False, "deny", "ERR_CSRF_INVALID")
    if is_safe_ui_pref:
        return (True, "apply_ui_pref", "OK_SAFE_UI_PREF")
    if is_readonly:
        return (False, "deny", "ERR_READONLY")
    if not action_policy_allows:
        return (False, "deny", "ERR_ACTION_POLICY_DENIED")
    if not priv06_allows:
        return (False, "deny", "ERR_PRIV06_DENIED")
    if not has_user_confirm:
        return (False, "propose", "NEEDS_USER_CONFIRM")
    return (True, "apply_repo_config", "OK_CONFIRMED_REPO_CONFIG")


def build_nav_registry_payload(
    extension_tabs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a JSON-serializable nav + settings action registry payload."""
    tabs_out: list[dict[str, Any]] = [
        {
            **t,
            "subtabs": list(t.get("subtabs") or ()),
            "aliases": list(t.get("aliases") or ()),
        }
        for t in CANONICAL_TOP_TABS
    ]
    seen_ids = {t["id"] for t in tabs_out}
    if isinstance(extension_tabs, list):
        for ext in extension_tabs:
            if not isinstance(ext, dict):
                continue
            eid = sanitize_nav_segment(str(ext.get("id") or ""))
            if not eid or eid in seen_ids:
                continue
            seen_ids.add(eid)
            tabs_out.append(
                {
                    "id": eid,
                    "kind": "extension",
                    "label_key": str(ext.get("label_key") or ""),
                    "default_label": _CTRL_RE.sub("", str(ext.get("label") or eid)).strip()[:64],
                    "panel_id": f"panel-ext-{eid}",
                    "subtabs": [],
                    "aliases": [],
                }
            )

    sections_out = [
        {
            **s,
            "keywords": list(s.get("keywords") or ()),
        }
        for s in SETTINGS_SECTIONS
    ]
    actions_out: dict[str, dict[str, Any]] = {}
    for aid, spec in ALL_SETTINGS_ACTIONS.items():
        row = dict(spec)
        if "allowed_values" in row:
            row["allowed_values"] = list(row["allowed_values"])
        actions_out[aid] = row

    return {
        "schema_version": NAV_SCHEMA_VERSION,
        "token_format": "[[CNS_NAV:tab:subtab:section:query]]",
        "tabs": tabs_out,
        "settings_sections": sections_out,
        "safe_ui_pref_actions": sorted(SAFE_UI_PREF_ACTIONS.keys()),
        "confirm_repo_config_actions": sorted(CONFIRM_REPO_CONFIG_ACTIONS.keys()),
        "actions": actions_out,
    }


__all__ = [
    "ALL_SETTINGS_ACTIONS",
    "CANONICAL_NAV_TARGETS",
    "CANONICAL_TOP_TABS",
    "CONFIRM_REPO_CONFIG_ACTIONS",
    "NAV_SCHEMA_VERSION",
    "NAV_TOKEN_RE",
    "SAFE_UI_PREF_ACTIONS",
    "SETTINGS_SECTIONS",
    "build_nav_registry_payload",
    "encode_nav_token",
    "evaluate_chat_nav_action_gate",
    "parse_nav_tokens",
    "resolve_nav_target",
    "sanitize_nav_segment",
    "validate_setting_action_value",
]
