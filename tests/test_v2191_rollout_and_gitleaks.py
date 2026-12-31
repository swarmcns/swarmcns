"""Regression tests for EPIC_078_P29 S1-04 (3 rollout fixes) and S1-05 (gitleaks entropy)."""

from __future__ import annotations

import math
from pathlib import Path
import re
import subprocess
import sys
import time
import yaml
import pytest

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for _p in (FW, SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_ambient  # noqa: E402
import cns_board  # noqa: E402
import cns_doctor  # noqa: E402
import cns_init  # noqa: E402
import cns_nav_registry  # noqa: E402
import cns_selforg  # noqa: E402
import cns_topology  # noqa: E402
import install_global  # noqa: E402


def _shannon_entropy(value: str) -> float:
    if not value:
        return 0.0
    counts: dict[str, int] = {}
    for ch in value:
        counts[ch] = counts.get(ch, 0) + 1
    total = len(value)
    return -sum((c / total) * math.log2(c / total) for c in counts.values())


def _make_repo(base: Path, name: str, *, posture: str = "public") -> Path:
    repo = base / name
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump({"privacy": {"repo_posture": posture}}),
        encoding="utf-8",
    )
    return repo


# ---------------------------------------------------------------------------
# S1-04 (a): Topology owner role broadcast override (PRIV-06 still fail-closed)
# ---------------------------------------------------------------------------


def test_topology_owner_role_broadcast_and_priv06_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CNS_MCP_CLIENT", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.delenv("CNS_ACTOR_KIND", raising=False)

    assert cns_topology.is_owner_role_binding("owner") is True
    assert cns_topology.is_owner_role_binding("OWNER") is True
    assert cns_topology.is_owner_role_binding("worker") is False
    assert cns_topology.is_owner_role_binding(None) is False

    repo = _make_repo(tmp_path, "topo-owner")
    topo = {
        "schema_version": 1,
        "preset": "custom",
        "epoch": 1,
        "enforce_sender_binding": True,
        "roles": {
            "owner": {
                "direct": ["worker"],
                "read": ["all", "directives", "public_updates"],
                "post": ["directives"],  # intentionally omits "all"
                "max_sends": 16,
            },
            "worker": {
                "direct": [],
                "read": ["directives", "public_updates"],
                "post": ["reports"],
                "max_sends": 16,
            },
        },
        "channels": {
            "public_updates": {"max_scope": "public", "allowed_roles": ["owner", "worker"]},
            "directives": {"max_scope": "local_private", "allowed_roles": ["owner"]},
            "reports": {"max_scope": "local_private", "allowed_roles": ["worker"]},
        },
    }
    (repo / "cns" / "topology.yaml").write_text(yaml.safe_dump(topo), encoding="utf-8")

    cns_topology.register_sender_binding(repo, agent_id="owner", role="owner", topology_epoch=1)
    cns_topology.register_sender_binding(repo, agent_id="worker-1", role="worker", topology_epoch=1)

    # Host-bound role "owner" can broadcast to @all and #all even when "all" is omitted in post list.
    entry_bcast = cns_board.post_message(
        repo,
        from_agent="owner",
        role="owner",
        to="@all",
        message="Rollout notice for all sessions",
    )
    assert entry_bcast["topology_role"] == "owner"

    entry_ch_all = cns_board.post_message(
        repo,
        from_agent="owner",
        role="owner",
        to="@all",
        channel="all",
        message="Channel-all notice",
    )
    assert entry_ch_all["topology_role"] == "owner"

    # Verified human_owner override still works and stamps owner_override=True.
    entry_ho = cns_board.post_message(
        repo,
        from_agent="owner",
        sender_type="human_owner",
        to="@all",
        message="Verified owner override",
    )
    assert entry_ho["owner_override"] is True

    # PRIV-06 scope-widening remains strictly fail-closed for BOTH owner modes.
    with pytest.raises(cns_board.BoardPolicyError, match="deny_scope_widening"):
        cns_board.post_message(
            repo,
            from_agent="owner",
            role="owner",
            channel="public_updates",
            scope_id="local_private",
            message="must not leak",
        )
    with pytest.raises(cns_board.BoardPolicyError, match="deny_scope_widening"):
        cns_board.post_message(
            repo,
            from_agent="owner",
            sender_type="human_owner",
            channel="public_updates",
            scope_id="local_private",
            message="must not leak",
        )

    # Unbound spoofed owner remains denied as spoofed_sender.
    with pytest.raises(cns_board.BoardPolicyError, match="spoofed_sender"):
        cns_board.post_message(
            repo,
            from_agent="impostor",
            role="owner",
            to="@all",
            message="spoofed broadcast",
        )

    # Non-owner worker broadcasting to @all remains denied as deny_channel_disallowed.
    with pytest.raises(cns_board.BoardPolicyError, match="deny_channel_disallowed"):
        cns_board.post_message(
            repo,
            from_agent="worker-1",
            role="worker",
            to="@all",
            message="unauthorized broadcast",
        )

    # MCP client marker disables host-bound owner broadcast override.
    monkeypatch.setenv("CNS_MCP_CLIENT", "1")
    with pytest.raises(cns_board.BoardPolicyError, match="deny_channel_disallowed"):
        cns_board.post_message(
            repo,
            from_agent="owner",
            role="owner",
            to="@all",
            message="mcp must not escalate",
        )


# ---------------------------------------------------------------------------
# S1-04 (b): ERR_SHARED_RUNTIME_BUSY ignores maintenance HOLD / idle posts
# ---------------------------------------------------------------------------


def test_shared_runtime_busy_ignores_hold_and_idle_but_blocks_active_work(tmp_path: Path) -> None:
    prefix = tmp_path / "global_cns"
    install_global.install_global_cns(prefix)

    repo_hold = _make_repo(tmp_path, "repo-hold")
    repo_idle = _make_repo(tmp_path, "repo-idle")
    repo_busy_card = _make_repo(tmp_path, "repo-busy-card")
    repo_busy_paths = _make_repo(tmp_path, "repo-busy-paths")
    repo_busy_lease = _make_repo(tmp_path, "repo-busy-lease")
    now = time.time()

    cns_selforg.auto_register_repo(repo_hold, global_home=prefix, now_ts=now)
    cns_selforg.auto_register_repo(repo_idle, global_home=prefix, now_ts=now)

    # 1. Maintenance HOLD directive board post (no card, no owns_paths) must NOT self-block.
    cns_board.post_message(
        repo_hold,
        from_agent="coordinator",
        to="@all",
        kind="directive",
        message="[CONTROL -> BOTS: HOLD] Upgrading shared runtime",
        allow_offline=True,
    )
    pres_hold = cns_board.list_presence(repo_hold)
    assert pres_hold and pres_hold[0]["status"] == "paused"

    # 2. Bare idle board-only active presence row (no card, no owns_paths) + ambient session
    #    must NOT trigger ERR_SHARED_RUNTIME_BUSY.
    cns_board.record_presence(repo_idle, agent="observer", status="active")
    cns_ambient.heartbeat_ambient_session(
        repo_idle,
        session_id="sess-idle",
        agent="observer",
        now_ts=now,
    )

    busy_clean = cns_selforg.check_sibling_runtime_busy(global_home=prefix, now_ts=now)
    assert busy_clean["ok"] is True
    assert busy_clean["busy"] is False
    upgraded = install_global.install_global_cns(prefix, upgrade=True)
    assert (upgraded["trusted_dir"] / "OFFICIAL_MANIFEST.json").is_file()

    # 3. Genuine claimed card MUST block.
    cns_selforg.auto_register_repo(repo_busy_card, global_home=prefix, now_ts=now)
    cns_board.record_presence(repo_busy_card, agent="w-card", status="active", card="S1-01")
    with pytest.raises(cns_selforg.SharedRuntimeLockError) as exc_card:
        install_global.install_global_cns(prefix, upgrade=True)
    assert exc_card.value.reason_code == cns_selforg.ERR_SHARED_RUNTIME_BUSY
    assert any(r["slug"] == "repo-busy-card" for r in exc_card.value.busy_repos)
    cns_board.record_presence(repo_busy_card, agent="w-card", status="released")

    # 4. Genuine owns_paths claim MUST block.
    cns_selforg.auto_register_repo(repo_busy_paths, global_home=prefix, now_ts=now)
    cns_board.record_presence(
        repo_busy_paths,
        agent="w-paths",
        status="active",
        owns_paths=["framework/cns_selforg.py"],
    )
    with pytest.raises(cns_selforg.SharedRuntimeLockError) as exc_paths:
        install_global.install_global_cns(prefix, upgrade=True)
    assert exc_paths.value.reason_code == cns_selforg.ERR_SHARED_RUNTIME_BUSY
    assert any(r["slug"] == "repo-busy-paths" for r in exc_paths.value.busy_repos)
    cns_board.record_presence(repo_busy_paths, agent="w-paths", status="released")

    # 5. Genuine ambient editing lease MUST block unless excluded as caller repo.
    cns_selforg.auto_register_repo(repo_busy_lease, global_home=prefix, now_ts=now)
    cns_ambient.acquire_ambient_lease(
        repo_busy_lease,
        session_id="sess-edit",
        agent="w-edit",
        paths=["src/app.py"],
        ttl_seconds=600,
        now_ts=now,
    )
    with pytest.raises(cns_selforg.SharedRuntimeLockError) as exc_lease:
        install_global.install_global_cns(prefix, upgrade=True)
    assert exc_lease.value.reason_code == cns_selforg.ERR_SHARED_RUNTIME_BUSY
    assert any(r["slug"] == "repo-busy-lease" for r in exc_lease.value.busy_repos)

    ok_excluded = install_global.install_global_cns(prefix, upgrade=True, exclude_repo=repo_busy_lease)
    assert (ok_excluded["trusted_dir"] / "OFFICIAL_MANIFEST.json").is_file()


# ---------------------------------------------------------------------------
# S1-04 (c): Version-agnostic AGENTS templates & 1-step doctor DOC-02 fix
# ---------------------------------------------------------------------------


def test_starter_agents_templates_are_version_agnostic() -> None:
    v2_pin_re = re.compile(r"\bv2\.\d+(?:\.\d+)?\b", re.IGNORECASE)
    agents_example = (ROOT / "instructions" / "AGENTS.example.md").read_text(encoding="utf-8")
    assert not v2_pin_re.search(agents_example), "AGENTS.example.md must remain version-agnostic"
    assert not v2_pin_re.search(cns_init.CNS_INIT_RULE_BLOCK_BODY)
    assert not v2_pin_re.search(cns_init.CNS_INIT_RULE_BLOCK_BODY_VENDORED)

    import install as install_mod  # noqa: PLC0415

    for mod_name, pointer in install_mod.MODULE_POINTERS.items():
        assert not v2_pin_re.search(pointer), f"MODULE_POINTERS[{mod_name!r}] has hardcoded v2.x pin"


def test_doctor_fix_stale_versions_preserves_custom_prose(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "doc02-v2-pin")
    installed_ver = cns_doctor.detect_installed_eos_version(repo)

    agents_md = repo / "AGENTS.md"
    original = (
        "# Custom Project Guide\n\n"
        "This repository uses SwarmCNS v2.10.0 (Apache-2.0) for coordination.\n"
        "Historically migrated from EOS v1.10.4 earlier.\n"
        "Keep this custom team convention untouched.\n\n"
        "```sh\n"
        "# Example pinned command in fence must stay untouched\n"
        "echo SwarmCNS v2.10.0\n"
        "```\n"
    )
    agents_md.write_text(original, encoding="utf-8")

    # Modular rule file under .cns/rules/ must never be mutated.
    mod_rule = repo / ".cns" / "rules" / "custom.md"
    mod_rule.parent.mkdir(parents=True, exist_ok=True)
    mod_rule_orig = "Team note referencing SwarmCNS v2.10.0.\n"
    mod_rule.write_text(mod_rule_orig, encoding="utf-8")

    rep_ro = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    doc02 = [f for f in rep_ro["findings"] if f["code"] == "DOC-02" and f["path"].startswith("AGENTS.md:")]
    assert len(doc02) == 1
    assert "--fix-stale-versions" in doc02[0]["recommendation"]
    assert "--fix-stale-versions" in doc02[0]["details"]["fix_command"]

    rep_fix = cns_doctor.run_doctor(
        repo,
        include_global=False,
        check_epics=False,
        fix_stale_versions=True,
    )
    assert any("AGENTS.md" in msg for msg in rep_fix["applied_fixes"])
    assert not any(f["code"] == "DOC-02" and f["path"].startswith("AGENTS.md:") for f in rep_fix["findings"])

    updated = agents_md.read_text(encoding="utf-8")
    assert f"SwarmCNS v{installed_ver} (Apache-2.0)" in updated
    assert "Historically migrated from EOS v1.10.4 earlier." in updated
    assert "Keep this custom team convention untouched." in updated
    assert "echo SwarmCNS v2.10.0" in updated
    assert mod_rule.read_text(encoding="utf-8") == mod_rule_orig


# ---------------------------------------------------------------------------
# S1-05: Gitleaks 8.24.3 generic-api-key entropy ratchet across framework/
# ---------------------------------------------------------------------------


def test_nav_registry_a2a_composition_runtime_value_preserved() -> None:
    hits = [
        sec for sec in cns_nav_registry.SETTINGS_SECTIONS if sec.get("section") == "a2a_composition"
    ]
    assert len(hits) == 1
    assert hits[0]["label_key"] == "a2a_composition.heading"

    app_js = (FW / "site_assets" / "app.js").read_text(encoding="utf-8")
    assert 'const _A2A_COMPOSITION_HEADING_I18N = "a2a_composition.heading";' in app_js
    assert 'section: "a2a_composition", labelKey: _A2A_COMPOSITION_HEADING_I18N' in app_js


def test_framework_zero_gitleaks_generic_api_key_entropy_matches() -> None:
    """Permanent ratchet: zero gitleaks 8.24.3 generic-api-key quoted-literal hits under framework/."""
    gitleaks_quoted_re = re.compile(
        r"""(?i)[\w.-]{0,50}?(?:access|auth|(?-i:[Aa]pi|API)|credential|creds|key|passw(?:or)?d|secret|token)(?:[ \t\w.-]{0,20})[\s'"]{0,3}(?:=|>|:{1,3}=|\|\||:|=>|\?=|,)[\s]*["'`]([0-9A-Za-z._=-]{10,150})["'`]"""
    )
    scan_suffixes = {".py", ".js", ".mjs", ".cjs", ".html", ".css"}
    tracked = subprocess.check_output(
        ["git", "-C", str(ROOT), "ls-files", "framework/"],
        text=True,
    ).splitlines()

    violations: list[tuple[str, int, float, str]] = []
    for rel in tracked:
        p = ROOT / rel
        if not p.is_file() or p.suffix.lower() not in scan_suffixes:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            for match in gitleaks_quoted_re.finditer(line):
                secret_tok = match.group(1)
                if not any(ch.isdigit() for ch in secret_tok):
                    continue
                entropy = _shannon_entropy(secret_tok)
                if entropy >= 3.5:
                    violations.append((rel, lineno, round(entropy, 3), secret_tok))

    assert violations == [], f"gitleaks generic-api-key entropy matches found in framework/: {violations}"
