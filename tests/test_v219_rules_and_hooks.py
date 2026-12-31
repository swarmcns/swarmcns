"""Unit, security, containment, upgrade-preservation, and seeded chaos tests for S1-03.

Covers:
- ``framework/cns_hooks.py`` (modular ``.cns/rules/*.md`` discovery, declarative
  ``cns_hooks.yaml`` / ``.cns/hooks.yaml`` lifecycle hooks, pure finite Lean-ready
  ``evaluate_declarative_hook_gate``, ``cmd_hooks`` CLI handler)
- ``framework/cns_rules_lint.py`` discovery and linting of ``.cns/rules/*.md``
- ``scripts/install.py`` ``--upgrade`` preservation of ``.cns/rules/*.md`` and ``cns_hooks.yaml``
- ``framework/cns_doctor.py`` audit of ``.cns/rules/*.md`` & ``cns_hooks.yaml`` and preservation on ``--fix``
"""

from __future__ import annotations

import ast
import importlib.util
import itertools
import json
import os
from pathlib import Path
import random
import sys
import types
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_doctor  # noqa: E402
import cns_hooks  # noqa: E402
import cns_rules_lint  # noqa: E402


def _load_install_module():
    spec = importlib.util.spec_from_file_location("install_s103_test", REPO_ROOT / "scripts" / "install.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_repo_config(repo_root: Path, text: str) -> Path:
    cfg = repo_root / "cns" / "cns_repo_config.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(text, encoding="utf-8")
    return cfg


def _ns(**kwargs: Any) -> types.SimpleNamespace:
    return types.SimpleNamespace(**kwargs)


# ---------------------------------------------------------------------------
# 1. Static zero-network / safe-exec hygiene check
# ---------------------------------------------------------------------------


def test_cns_hooks_has_zero_network_imports_and_no_shell_true() -> None:
    source = (FRAMEWORK_DIR / "cns_hooks.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    banned_modules = {
        "urllib",
        "http",
        "socket",
        "ssl",
        "requests",
        "httpx",
        "aiohttp",
        "ftplib",
        "smtplib",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top not in banned_modules, f"Forbidden network import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            assert top not in banned_modules, f"Forbidden network import: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                pytest.fail(f"Forbidden dynamic call: {node.func.id}")
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    pytest.fail("shell=True is forbidden in cns_hooks.py")


# ---------------------------------------------------------------------------
# 2. Pure finite gate exhaustive truth table (Lean 4 ready)
# ---------------------------------------------------------------------------


def test_evaluate_declarative_hook_gate_exhaustive_truth_table() -> None:
    seen_reasons: set[str] = set()
    allowed_count = 0

    for (
        event_known,
        target_kind,
        action_policy_allows,
        priv06_allows,
        kill_switch_active,
        forced_readonly,
        repo_trusted,
        depth_within_limit,
    ) in itertools.product(
        (False, True),
        ("local_script", "reflex", "webhook", "unknown"),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
    ):
        allowed, decision, reason = cns_hooks.evaluate_declarative_hook_gate(
            event_known=event_known,
            target_kind=target_kind,
            action_policy_allows=action_policy_allows,
            priv06_allows=priv06_allows,
            kill_switch_active=kill_switch_active,
            forced_readonly=forced_readonly,
            repo_trusted=repo_trusted,
            depth_within_limit=depth_within_limit,
        )
        assert isinstance(allowed, bool)
        assert decision in cns_hooks.HOOK_GATE_DECISIONS
        assert reason in cns_hooks.HOOK_GATE_REASON_CODES
        seen_reasons.add(reason)

        # Strict priority order check
        if kill_switch_active:
            assert (allowed, decision, reason) == (False, "deny", "deny_kill_switch")
        elif forced_readonly:
            assert (allowed, decision, reason) == (False, "deny", "deny_forced_readonly")
        elif not repo_trusted:
            assert (allowed, decision, reason) == (False, "deny", "deny_untrusted_repo")
        elif not depth_within_limit:
            assert (allowed, decision, reason) == (False, "deny", "deny_depth_limit")
        elif not event_known:
            assert (allowed, decision, reason) == (False, "deny", "deny_unknown_event")
        elif target_kind not in cns_hooks.HOOK_TARGET_KINDS:
            assert (allowed, decision, reason) == (False, "deny", "deny_unknown_target_kind")
        elif not priv06_allows:
            assert (allowed, decision, reason) == (False, "deny", "deny_priv06_violation")
        elif not action_policy_allows:
            assert (allowed, decision, reason) == (False, "deny", "deny_action_policy")
        else:
            assert (allowed, decision, reason) == (True, "allow", f"allow_{target_kind}")
            allowed_count += 1

    # Exactly 3 valid target kinds allow when all 7 boolean preconditions are satisfied
    assert allowed_count == 3
    assert seen_reasons == set(cns_hooks.HOOK_GATE_REASON_CODES)


# ---------------------------------------------------------------------------
# 3. Modular .cns/rules/*.md discovery, containment, front-matter, PRIV-06
# ---------------------------------------------------------------------------


def test_discover_repo_local_rules_lexical_frontmatter_and_privacy(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    rules = repo / ".cns" / "rules"
    (rules / "sub").mkdir(parents=True)
    _write_repo_config(repo, "repo_id: demo\nprivacy:\n  repo_posture: public\n")

    (rules / "20-second.md").write_text(
        "---\nscope: backend\napplies_to:\n  - \"src/**/*.py\"\nvisibility: public\ntrigger: on_demand\n---\n"
        "Use strict typing.\n",
        encoding="utf-8",
    )
    (rules / "10-first.md").write_text(
        "---\nscope: repo\nvisibility: public\ntrigger: always\n---\n"
        "Keep commits scoped to owned files.\n",
        encoding="utf-8",
    )
    (rules / "sub" / "05-nested.md").write_text(
        "Simple rule without front-matter.\n",
        encoding="utf-8",
    )
    (rules / "99-private.md").write_text(
        "---\nvisibility: local_private\n---\nInternal secret note.\n",
        encoding="utf-8",
    )
    (rules / "98-bad-fm.md").write_text(
        "---\n: [unclosed\n---\nBody.\n",
        encoding="utf-8",
    )

    disc = cns_hooks.discover_repo_local_rules(repo, viewer_visibility="public")
    assert disc["ok"] is False  # due to 99-private.md PRIV-06 & 98-bad-fm.md
    rel_paths = [r["rel_path"] for r in disc["rules"]]
    assert rel_paths == sorted(rel_paths)
    assert rel_paths == [
        ".cns/rules/10-first.md",
        ".cns/rules/20-second.md",
        ".cns/rules/98-bad-fm.md",
        ".cns/rules/99-private.md",
        ".cns/rules/sub/05-nested.md",
    ]
    by_rel = {r["rel_path"]: r for r in disc["rules"]}
    assert by_rel[".cns/rules/20-second.md"]["scope"] == "backend"
    assert by_rel[".cns/rules/20-second.md"]["applies_to"] == ["src/**/*.py"]
    assert by_rel[".cns/rules/20-second.md"]["trigger"] == "on_demand"
    assert by_rel[".cns/rules/20-second.md"]["always_on"] is False
    assert by_rel[".cns/rules/10-first.md"]["always_on"] is True
    assert by_rel[".cns/rules/99-private.md"]["priv06_ok"] is False
    assert by_rel[".cns/rules/99-private.md"]["content_redacted"] is True
    assert by_rel[".cns/rules/99-private.md"]["content"] is None
    assert by_rel[".cns/rules/98-bad-fm.md"]["front_matter_error"] is not None


def test_discover_repo_local_rules_symlink_containment_and_trust_readonly(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    rules = repo / ".cns" / "rules"
    rules.mkdir(parents=True)
    outside = tmp_path / "outside.md"
    outside.write_text("ESCAPED RULE\n", encoding="utf-8")
    inside = repo / "inside.md"
    inside.write_text("INSIDE TARGET\n", encoding="utf-8")

    (rules / "escape.md").symlink_to(outside)
    (rules / "internal-link.md").symlink_to(inside)
    (rules / "ok.md").write_text("Safe rule.\n", encoding="utf-8")

    _write_repo_config(repo, "repo_id: team\nmode: multi_user\nprivacy:\n  repo_posture: private_team\n")
    disc = cns_hooks.discover_repo_local_rules(repo)
    assert disc["read_only"] is True
    assert disc["multi_user"] is True
    assert disc["repo_trusted"] is False
    assert [r["rel_path"] for r in disc["rules"]] == [".cns/rules/ok.md"]
    assert disc["rules"][0]["read_only"] is True
    rej = {item["rel_path"]: item["reason"] for item in disc["rejected"]}
    assert rej[".cns/rules/escape.md"] == "symlink_escape"
    assert rej[".cns/rules/internal-link.md"] == "symlink_rejected"

    # Symlinked .cns/rules directory itself is rejected fail-closed
    repo2 = tmp_path / "repo2"
    (repo2 / ".cns").mkdir(parents=True)
    ext_dir = tmp_path / "ext_rules"
    ext_dir.mkdir()
    (ext_dir / "evil.md").write_text("EVIL\n", encoding="utf-8")
    (repo2 / ".cns" / "rules").symlink_to(ext_dir)
    disc2 = cns_hooks.discover_repo_local_rules(repo2)
    assert disc2["ok"] is False
    assert disc2["rules"] == []
    assert disc2["rejected"][0]["reason"] == "symlink_escape"


def test_discover_repo_local_rules_rejects_oversize_file(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    rules = repo / ".cns" / "rules"
    rules.mkdir(parents=True)
    (rules / "huge.md").write_text("x" * (cns_hooks.MAX_RULE_FILE_BYTES + 10), encoding="utf-8")
    disc = cns_hooks.discover_repo_local_rules(repo)
    assert disc["rules"] == []
    assert disc["rejected"] == [{"rel_path": ".cns/rules/huge.md", "reason": "exceeds_max_size"}]


# ---------------------------------------------------------------------------
# 4. Upgrade & Doctor --fix preservation of .cns/rules/*.md and cns_hooks.yaml
# ---------------------------------------------------------------------------


def test_install_upgrade_and_doctor_fix_preserve_cns_rules_and_hooks_yaml(tmp_path: Path) -> None:
    install_mod = _load_install_module()
    dest = tmp_path / "project"
    dest.mkdir()
    install_mod.install(dest)

    rules_dir = dest / ".cns" / "rules"
    rules_dir.mkdir(parents=True)
    custom_rule_text = (
        "---\nscope: repo\nvisibility: public\ntrigger: always\n---\n"
        "<!-- cns:start -->\n# Custom user-authored block inside .cns/rules\n<!-- cns:end -->\n"
        "Never delete me on upgrade.\n"
    )
    rule_a = rules_dir / "01-custom.md"
    rule_b = rules_dir / "02-conventions.md"
    rule_a.write_text(custom_rule_text, encoding="utf-8")
    rule_b.write_text("Always prefer deterministic tests.\n", encoding="utf-8")

    hooks_yaml = dest / "cns" / "cns_hooks.yaml"
    hooks_text = "schema_version: 1\nenabled: true\nhooks: []\n"
    hooks_yaml.write_text(hooks_text, encoding="utf-8")

    # 1. scripts/install.py --upgrade
    res = install_mod.upgrade(dest, force=True)
    assert rule_a.exists() and rule_a.read_text(encoding="utf-8") == custom_rule_text
    assert rule_b.exists() and rule_b.read_text(encoding="utf-8") == "Always prefer deterministic tests.\n"
    assert hooks_yaml.exists() and hooks_yaml.read_text(encoding="utf-8") == hooks_text
    assert ".cns/rules/01-custom.md" in res["preserved_rules"]
    assert ".cns/rules/02-conventions.md" in res["preserved_rules"]
    assert "cns_hooks.yaml" in res["preserved"]
    assert "cns_hooks.py" in install_mod.REQUIRED_PACKAGED_RUNTIME_ASSETS
    assert (dest / "cns" / "cns_hooks.py").is_file()

    # 2. cns doctor --fix
    doc = cns_doctor.run_doctor(dest, include_global=False, check_epics=False, fix=True)
    assert rule_a.read_text(encoding="utf-8") == custom_rule_text
    assert rule_b.read_text(encoding="utf-8") == "Always prefer deterministic tests.\n"
    assert hooks_yaml.read_text(encoding="utf-8") == hooks_text
    assert doc["rules_and_hooks_summary"]["rules_count"] == 2
    assert doc["rules_and_hooks_summary"]["hooks_source"] == "cns/cns_hooks.yaml"
    # Existing DOC-01..DOC-25 numbering contract remains intact
    assert "DOC-02" in doc["checks_executed"]
    assert "DOC-17" in doc["checks_executed"]
    assert "DOC-26" not in doc["checks_executed"]


# ---------------------------------------------------------------------------
# 5. cns_rules_lint + cns_doctor integration
# ---------------------------------------------------------------------------


def test_rules_lint_and_doctor_audit_cns_rules_and_hooks(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".cns" / "rules").mkdir(parents=True)
    _write_repo_config(repo, "repo_id: demo\nprivacy:\n  repo_posture: public\n")
    (repo / "AGENTS.md").write_text("Follow SwarmCNS (`cns status`).\n", encoding="utf-8")
    (repo / ".cns" / "rules" / "bad-rule.md").write_text(
        "Always run git add -A before committing.\n",
        encoding="utf-8",
    )
    (repo / ".cns" / "rules" / "on-demand-big.md").write_text(
        "---\ntrigger: on_demand\n---\n" + ("word " * 4000) + "\n",
        encoding="utf-8",
    )
    (repo / "cns" / "cns_hooks.yaml").write_text(
        "schema_version: 1\nenabled: true\nhooks:\n  - id: bad\n    event: bogus_event\n    kind: local_script\n    script: ../evil.py\n",
        encoding="utf-8",
    )

    lint = cns_rules_lint.lint_repo_rules(repo)
    assert ".cns/rules/bad-rule.md" in lint["scanned_files"]
    assert lint["repo_local_rules"]["count"] == 2
    codes_files = {(f["code"], f["file"]) for f in lint["findings"]}
    assert ("RL-06", ".cns/rules/bad-rule.md") in codes_files
    # on_demand rule does NOT trigger RL-08 always-on budget warning
    assert ("RL-08", ".cns/rules/on-demand-big.md") not in codes_files

    doc = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    doc_hooks = [f for f in doc["findings"] if f["code"] == "DOC-17" and f["category"] == "declarative_hooks"]
    assert doc_hooks and doc_hooks[0]["severity"] == "error"


# ---------------------------------------------------------------------------
# 6. Declarative hooks config precedence, schema, and validation
# ---------------------------------------------------------------------------


def test_hooks_config_precedence_fallback_and_validation(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".cns").mkdir(parents=True)
    (repo / "cns").mkdir(parents=True)
    (repo / "scripts").mkdir()
    (repo / "scripts" / "h.py").write_text("import sys\n", encoding="utf-8")

    # Fallback .cns/hooks.yaml works when cns/cns_hooks.yaml absent
    fallback = repo / ".cns" / "hooks.yaml"
    fallback.write_text(
        "schema_version: 1\n"
        "enabled: true\n"
        "hooks:\n"
        "  on_tag_created:\n"
        "    - id: tag-hook\n"
        "      kind: local_script\n"
        "      script: scripts/h.py\n"
        "      timeout_seconds: 999\n",
        encoding="utf-8",
    )
    cfg_fb = cns_hooks.load_hooks_config(repo)
    assert cfg_fb["ok"] is True
    assert cfg_fb["source"] == ".cns/hooks.yaml"
    assert cfg_fb["hooks"][0]["timeout_seconds"] == cns_hooks.MAX_HOOK_TIMEOUT_SECONDS
    assert cfg_fb["warnings"]  # timeout clamped warning

    # Primary cns/cns_hooks.yaml takes precedence over .cns/hooks.yaml
    primary = repo / "cns" / "cns_hooks.yaml"
    primary.write_text(
        "schema_version: 1\nenabled: true\nhooks:\n  - id: primary-hook\n    event: on_card_done\n    kind: reflex\n",
        encoding="utf-8",
    )
    cfg_pri = cns_hooks.load_hooks_config(repo)
    assert cfg_pri["ok"] is True
    assert cfg_pri["source"] == "cns/cns_hooks.yaml"
    assert cfg_pri["hooks"][0]["id"] == "primary-hook"

    # Reject forbidden keys, traversal, absolute paths, private webhook, duplicate ids
    bad_cases = [
        {"schema_version": 1, "hooks": [{"id": "a", "event": "on_card_done", "kind": "local_script", "script": "../out.py"}]},
        {"schema_version": 1, "hooks": [{"id": "a", "event": "on_card_done", "kind": "local_script", "script": "/bin/sh"}]},
        {"schema_version": 1, "hooks": [{"id": "a", "event": "on_card_done", "kind": "local_script", "script": "scripts/h.py", "shell": True}]},
        {"schema_version": 1, "hooks": [{"id": "a", "event": "on_card_done", "kind": "webhook", "visibility": "local_private"}]},
        {"schema_version": 1, "hooks": [{"id": "a", "event": "on_card_done", "kind": "webhook", "url": "https://example.com"}]},
        {"schema_version": 1, "hooks": [{"id": "dup", "event": "on_card_done", "kind": "reflex"}, {"id": "dup", "event": "on_verify_fail", "kind": "reflex"}]},
        {"schema_version": 1, "hooks": [{"id": "a", "event": "not_an_event", "kind": "reflex"}]},
        {"schema_version": 1, "hooks": [{"id": "a", "event": "on_card_done", "kind": "shell_exec"}]},
    ]
    for case in bad_cases:
        res = cns_hooks.validate_hooks_config(case, repo)
        assert res["ok"] is False, f"Expected validation failure for: {case}"


# ---------------------------------------------------------------------------
# 7. Execution: local_script, reflex, webhook, PRIV-06, policy, depth, kill-switch
# ---------------------------------------------------------------------------


def test_dispatch_local_script_sanitized_env_depth_and_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "scripts").mkdir()
    out_file = repo / "hook_out.json"
    script = repo / "scripts" / "record.py"
    script.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "data = json.load(sys.stdin)\n"
        "Path('hook_out.json').write_text(json.dumps({\n"
        "  'event': data['event'],\n"
        "  'depth': os.environ.get('CNS_HOOK_DEPTH'),\n"
        "  'leaked_secret': os.environ.get('TOP_SECRET_API_KEY'),\n"
        "  'argv': sys.argv[1:],\n"
        "}), encoding='utf-8')\n"
        "print('recorded')\n",
        encoding="utf-8",
    )
    slow_script = repo / "scripts" / "slow.py"
    slow_script.write_text("import time\ntime.sleep(3.0)\n", encoding="utf-8")

    (repo / "cns" / "cns_hooks.yaml").write_text(
        "schema_version: 1\n"
        "enabled: true\n"
        "hooks:\n"
        "  - id: rec\n"
        "    event: on_card_done\n"
        "    kind: local_script\n"
        "    script: scripts/record.py\n"
        "    args: ['--ev', '{event}']\n"
        "    timeout_seconds: 10\n"
        "  - id: slow\n"
        "    event: on_verify_fail\n"
        "    kind: local_script\n"
        "    script: scripts/slow.py\n"
        "    timeout_seconds: 0.5\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("TOP_SECRET_API_KEY", "should-never-leak")
    monkeypatch.delenv("CNS_HOOK_DEPTH", raising=False)

    # dry_run does not spawn subprocess
    dry = cns_hooks.dispatch_repo_hook(repo, "on_card_done", {"card": "S1-03"}, dry_run=True)
    assert dry["ok"] is True
    assert dry["dispatched"] == 1
    assert dry["results"][0]["status"] == "dry_run"
    assert not out_file.exists()

    # real run
    run = cns_hooks.dispatch_repo_hook(repo, "on_card_done", {"card": "S1-03"}, dry_run=False)
    assert run["ok"] is True
    assert run["dispatched"] == 1
    recorded = json.loads(out_file.read_text(encoding="utf-8"))
    assert recorded["event"] == "on_card_done"
    assert recorded["depth"] == "1"
    assert recorded["leaked_secret"] is None
    assert recorded["argv"] == ["--ev", "on_card_done"]

    # bounded timeout
    timed = cns_hooks.dispatch_repo_hook(repo, "on_verify_fail", {}, dry_run=False)
    assert timed["ok"] is False
    assert timed["results"][0]["status"] == "timeout"

    # re-entry blocked via env var & explicit depth & corrupt env
    monkeypatch.setenv("CNS_HOOK_DEPTH", "1")
    reent = cns_hooks.dispatch_repo_hook(repo, "on_card_done", {})
    assert reent["ok"] is False
    assert reent["results"][0]["reason_code"] == "deny_depth_limit"

    monkeypatch.setenv("CNS_HOOK_DEPTH", "not-an-int")
    corrupt = cns_hooks.dispatch_repo_hook(repo, "on_card_done", {})
    assert corrupt["ok"] is False
    assert corrupt["results"][0]["reason_code"] == "deny_depth_limit"


def test_dispatch_fail_closed_guards_and_delegations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    (repo / ".cns-local").mkdir(parents=True)
    (repo / "cns" / "cns_hooks.yaml").write_text(
        "schema_version: 1\n"
        "enabled: true\n"
        "hooks:\n"
        "  - id: rf\n"
        "    event: on_board_handoff\n"
        "    kind: reflex\n"
        "  - id: wh\n"
        "    event: on_epic_complete\n"
        "    kind: webhook\n",
        encoding="utf-8",
    )

    captured_reflex: list[dict[str, Any]] = []
    captured_webhook: list[dict[str, Any]] = []

    def fake_reflex_tick(root: Path, **kwargs: Any) -> dict[str, Any]:
        captured_reflex.append({"root": root, **kwargs})
        return {"ok": True, "triggered": 0}

    def fake_dispatch_event(root: Path, event: str, payload: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        captured_webhook.append({"root": root, "event": event, "payload": payload, **kwargs})
        return {"ok": True, "dispatched": 1}

    monkeypatch.setattr(cns_hooks._cns_reflex, "reflex_tick", fake_reflex_tick)
    monkeypatch.setattr(cns_hooks._cns_webhooks, "dispatch_event", fake_dispatch_event)

    # 1. Kill switch on disk fails closed
    ks = repo / ".cns-local" / "kill_switch.json"
    ks.write_text(json.dumps({"active": True}), encoding="utf-8")
    r_ks = cns_hooks.dispatch_repo_hook(repo, "on_board_handoff", {})
    assert r_ks["ok"] is False
    assert r_ks["results"][0]["reason_code"] == "deny_kill_switch"
    assert not captured_reflex
    ks.unlink()

    # 2. forced_readonly fails closed
    r_ro = cns_hooks.dispatch_repo_hook(repo, "on_board_handoff", {}, forced_readonly=True)
    assert r_ro["results"][0]["reason_code"] == "deny_forced_readonly"

    # 3. multi_user repo without trust approval fails closed
    r_mu = cns_hooks.dispatch_repo_hook(repo, "on_board_handoff", {}, multi_user=True)
    assert r_mu["results"][0]["reason_code"] == "deny_untrusted_repo"

    # 4. Private payload leak to webhook fails closed (PRIV-06)
    r_priv = cns_hooks.dispatch_repo_hook(
        repo,
        "on_epic_complete",
        {"visibility": "local_private", "note": "confidential"},
    )
    assert r_priv["ok"] is False
    assert r_priv["results"][0]["reason_code"] == "deny_priv06_violation"
    assert not captured_webhook

    # 5. Public payload webhook strips sensitive keys recursively
    r_wh = cns_hooks.dispatch_repo_hook(
        repo,
        "on_epic_complete",
        {
            "epic": "EPIC_077_EXT",
            "api_key": "sk-secret",
            "nested": {"reporter_email": "alice@example.com", "ok_field": 42},
        },
    )
    assert r_wh["ok"] is True
    assert len(captured_webhook) == 1
    sent_payload = captured_webhook[0]["payload"]
    assert sent_payload["api_key"] == "[REDACTED]"
    assert sent_payload["nested"]["reporter_email"] == "[REDACTED]"
    assert sent_payload["nested"]["ok_field"] == 42
    assert sent_payload["hook_event"] == "on_epic_complete"

    # 6. Reflex delegation works cleanly
    r_rf = cns_hooks.dispatch_repo_hook(repo, "on_board_handoff", {"from": "a"})
    assert r_rf["ok"] is True
    assert len(captured_reflex) == 1

    # 7. ActionPolicy forbid rule fails closed
    (repo / "cns" / "action_policy.yaml").write_text(
        "schema_version: 1\n"
        "rules:\n"
        "  - id: forbid-hooks\n"
        "    effect: forbid\n"
        "    tools: ['hooks.*']\n",
        encoding="utf-8",
    )
    r_pol = cns_hooks.dispatch_repo_hook(repo, "on_board_handoff", {})
    assert r_pol["ok"] is False
    assert r_pol["results"][0]["reason_code"] == "deny_action_policy"


# ---------------------------------------------------------------------------
# 8. CLI cmd_hooks handler
# ---------------------------------------------------------------------------


def test_cmd_hooks_list_validate_test_and_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "scripts").mkdir()
    marker = repo / "ran.txt"
    (repo / "scripts" / "touch.py").write_text(
        "from pathlib import Path\nPath('ran.txt').write_text('ok', encoding='utf-8')\n",
        encoding="utf-8",
    )
    (repo / "cns" / "cns_hooks.yaml").write_text(
        "schema_version: 1\nenabled: true\nhooks:\n  - id: touch\n    event: on_intake_drop\n    kind: local_script\n    script: scripts/touch.py\n",
        encoding="utf-8",
    )

    assert cns_hooks.cmd_hooks(_ns(hooks_action="list", repo=str(repo), json=True)) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed["hooks"]) == 1

    assert cns_hooks.cmd_hooks(_ns(hooks_action="validate", repo=str(repo), json=True)) == 0
    validated = json.loads(capsys.readouterr().out)
    assert validated["ok"] is True

    # `test` is dry-run by default -> does NOT create marker
    assert cns_hooks.cmd_hooks(_ns(hooks_action="test", repo=str(repo), event="on_intake_drop", json=True)) == 0
    tested = json.loads(capsys.readouterr().out)
    assert tested["dry_run"] is True
    assert not marker.exists()

    # `run` executes script -> creates marker
    assert cns_hooks.cmd_hooks(_ns(hooks_action="run", repo=str(repo), event="on_intake_drop", json=True)) == 0
    ran = json.loads(capsys.readouterr().out)
    assert ran["ok"] is True
    assert marker.read_text(encoding="utf-8") == "ok"


# ---------------------------------------------------------------------------
# 9. Seeded chaos / fuzz test
# ---------------------------------------------------------------------------


def test_seeded_chaos_hooks_and_rules_never_escape_or_crash(tmp_path: Path) -> None:
    rng = random.Random(219_003)
    repo = tmp_path / "chaos"
    (repo / "cns").mkdir(parents=True)
    (repo / ".cns" / "rules").mkdir(parents=True)

    path_samples = [
        "scripts/ok.py",
        "../outside.py",
        "../../etc/passwd",
        "/abs/path.py",
        "scripts\\backslash.py",
        "scripts/foo\x00bar.py",
        "",
        "   ",
        "a/b/c/../../../d.py",
    ]
    kind_samples = list(cns_hooks.HOOK_TARGET_KINDS) + ["bogus", "", "EXEC"]
    event_samples = list(cns_hooks.HOOK_EVENTS) + ["unknown", ""]
    vis_samples = ["public", "private_team", "local_private", "weird_vis", None]

    for i in range(250):
        # Random front-matter parsing
        fm = f"---\nscope: s{i}\nvisibility: {rng.choice(vis_samples)}\ntrigger: {rng.choice(['always', 'on_demand', 'bad'])}\n---\nbody {i}\n"
        parsed, body = cns_hooks.parse_rule_front_matter(fm)
        assert isinstance(parsed, dict)
        assert isinstance(body, str)

        # Random hook validation
        raw_cfg = {
            "schema_version": rng.choice([1, 2, "bad"]),
            "enabled": rng.choice([True, False]),
            "hooks": [
                {
                    "id": f"h-{i}",
                    "event": rng.choice(event_samples),
                    "kind": rng.choice(kind_samples),
                    "script": rng.choice(path_samples),
                    "visibility": rng.choice(vis_samples),
                    "timeout_seconds": rng.choice([-5, 0, 0.5, 5, 999, "bad"]),
                }
            ],
        }
        v = cns_hooks.validate_hooks_config(raw_cfg, repo)
        assert isinstance(v["ok"], bool)
        if v["ok"] and v["hooks"]:
            h = v["hooks"][0]
            if h["kind"] == "local_script":
                assert not h["script"].startswith("/")
                assert ".." not in h["script"].split("/")
                assert "\\" not in h["script"]
                assert "\x00" not in h["script"]
                assert cns_hooks.MIN_HOOK_TIMEOUT_SECONDS <= h["timeout_seconds"] <= cns_hooks.MAX_HOOK_TIMEOUT_SECONDS
            if h["kind"] == "webhook":
                assert h["visibility"] == "public"

        # Random gate check
        allowed, decision, reason = cns_hooks.evaluate_declarative_hook_gate(
            event_known=rng.choice([True, False]),
            target_kind=rng.choice(kind_samples),
            action_policy_allows=rng.choice([True, False]),
            priv06_allows=rng.choice([True, False]),
            kill_switch_active=rng.choice([True, False]),
            forced_readonly=rng.choice([True, False]),
            repo_trusted=rng.choice([True, False]),
            depth_within_limit=rng.choice([True, False]),
        )
        assert decision in cns_hooks.HOOK_GATE_DECISIONS
        assert reason in cns_hooks.HOOK_GATE_REASON_CODES
        assert allowed == (decision == "allow")


# ---------------------------------------------------------------------------
# Cross-seam security & privacy regression tests (Worker 1 / w-fix-sec)
# ---------------------------------------------------------------------------


def test_multi_user_hooks_require_explicit_bool_trust_policy(tmp_path: Path) -> None:
    repo = tmp_path / "mu_repo"
    (repo / "cns").mkdir(parents=True)
    _write_repo_config(
        repo,
        "team:\n  mode: multi_user\nhooks:\n  allow_in_multi_user: true\n",
    )

    # Without out-of-band .cns-local/policy.json, in-repo allow_in_multi_user CANNOT self-approve.
    t1 = cns_hooks._evaluate_repo_trust_and_mode(repo)
    assert t1["multi_user"] is True
    assert t1["repo_trusted"] is False
    assert t1["trust_reason"] == "multi_user_requires_trust_approval"

    # Truthy non-boolean values ("false", "true", 1) must NOT grant trust.
    pol_dir = repo / ".cns-local"
    pol_dir.mkdir(parents=True)
    (pol_dir / "policy.json").write_text(json.dumps({"hooks_trusted": "true"}), encoding="utf-8")
    t2 = cns_hooks._evaluate_repo_trust_and_mode(repo)
    assert t2["repo_trusted"] is False

    (pol_dir / "policy.json").write_text(json.dumps({"hooks_trusted": 1}), encoding="utf-8")
    t3 = cns_hooks._evaluate_repo_trust_and_mode(repo)
    assert t3["repo_trusted"] is False

    # Explicit boolean true in out-of-band policy.json grants trust.
    (pol_dir / "policy.json").write_text(json.dumps({"hooks_trusted": True}), encoding="utf-8")
    t4 = cns_hooks._evaluate_repo_trust_and_mode(repo)
    assert t4["repo_trusted"] is True
    assert t4["trust_reason"] == "multi_user_approved"


def test_redact_payload_for_webhook_scrubs_secret_values_recursively() -> None:
    # Build synthetic secret tokens dynamically to avoid static literal false positives.
    gh_tok = "ghp_" + ("A1b2" * 9)
    oa_tok = "sk-" + ("z9Y8" * 10)
    payload = {
        "note": f"leaked {gh_tok} inline",
        "nested": {
            "summary": f"backup {oa_tok}",
            "items": [
                ["deep", f"token={gh_tok}"],
                ".cns-local/private/secret.md",
                {"msg": f"inner {oa_tok}"},
            ],
        },
        "safe_count": 3,
    }
    redacted = cns_hooks._redact_payload_for_webhook(payload)
    blob = json.dumps(redacted)
    assert gh_tok not in blob
    assert oa_tok not in blob
    assert ".cns-local/private" not in blob
    assert redacted["nested"]["items"][1] == "[REDACTED_PRIVATE_PATH]"
    assert redacted["safe_count"] == 3


def test_load_hooks_config_resolves_relative_to_root_and_rejects_intermediate_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    other_cwd = tmp_path / "other_cwd"
    (repo / "cns").mkdir(parents=True)
    other_cwd.mkdir(parents=True)
    cfg_file = repo / "cns" / "custom_hooks.yaml"
    cfg_file.write_text(
        "schema_version: 1\nenabled: true\nhooks: []\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(other_cwd)

    res = cns_hooks.load_hooks_config(repo, config_path="cns/custom_hooks.yaml")
    assert res["ok"] is True
    assert res["enabled"] is True
    assert res["source"] == "cns/custom_hooks.yaml"

    # Intermediate symlink directory inside repo must be rejected (both relative & absolute).
    real_dir = repo / "real_hooks"
    real_dir.mkdir()
    (real_dir / "h.yaml").write_text("schema_version: 1\nenabled: true\nhooks: []\n", encoding="utf-8")
    link_dir = repo / "sym_hooks"
    os.symlink(real_dir, link_dir)

    res_rel_sym = cns_hooks.load_hooks_config(repo, config_path="sym_hooks/h.yaml")
    assert res_rel_sym["ok"] is False
    assert any("symlink" in e for e in res_rel_sym["errors"])

    res_abs_sym = cns_hooks.load_hooks_config(repo, config_path=link_dir / "h.yaml")
    assert res_abs_sym["ok"] is False
    assert any("symlink" in e for e in res_abs_sym["errors"])


def test_reflex_delegation_lifts_privacy_and_identity_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "pub_repo"
    (repo / "cns").mkdir(parents=True)
    _write_repo_config(repo, "privacy:\n  repo_posture: public\n")
    (repo / "cns" / "cns_hooks.yaml").write_text(
        "schema_version: 1\n"
        "enabled: true\n"
        "hooks:\n"
        "  - id: rf-1\n"
        "    event: on_card_done\n"
        "    kind: reflex\n",
        encoding="utf-8",
    )

    captured: dict[str, Any] = {}

    def _fake_reflex_tick(root: Any, **kwargs: Any) -> dict[str, Any]:
        captured["root"] = root
        captured.update(kwargs)
        return {"ok": True, "actions": []}

    monkeypatch.setattr(cns_hooks._cns_reflex, "reflex_tick", _fake_reflex_tick)
    monkeypatch.setattr(cns_hooks, "_check_action_policy_for_hook", lambda *a, **kw: (True, "ok"))

    res = cns_hooks.dispatch_repo_hook(
        repo,
        "on_card_done",
        payload={
            "epic": "EPIC_099_SEC",
            "card_id": "S1-01",
            "visibility": "local_private",
            "card_path": ".cns-local/private/EPIC_099_SEC/work/S1-01.md",
            "is_private": True,
        },
        dry_run=True,
    )
    assert res["ok"] is True
    assert captured["exclude_private"] is True
    ev = captured["events"][0]
    assert ev["epic_id"] == "EPIC_099_SEC"
    assert ev["card_id"] == "S1-01"
    assert ev["visibility"] == "local_private"
    assert ev["card_path"] == ".cns-local/private/EPIC_099_SEC/work/S1-01.md"
    assert ev["private"] is True


def test_cns_hooks_yaml_in_preserved_unhashed_files() -> None:
    import cns_trust

    assert "cns_hooks.yaml" in cns_trust.PRESERVED_UNHASHED_EOS_FILES


def test_epic_cli_decide_register_help_uses_cns_local(capsys: pytest.CaptureFixture[str]) -> None:
    import epic

    with pytest.raises(SystemExit) as exc:
        epic.main(["decide", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    compact = "".join(line.strip() for line in out.splitlines())
    assert ".cns-local/decision_ledger.json" in compact
    assert ".eos-local/decision_ledger.json" not in compact


def test_epic_verify_fail_hook_forwards_private_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import epic

    repo = tmp_path / "priv_repo"
    ep_root = repo / "internal" / "private" / "EPIC_001_PRV"
    (repo / "cns").mkdir(parents=True)
    (ep_root / "_cns" / "work").mkdir(parents=True)
    (ep_root / "_cns" / "receipts").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: private_may_publish\n",
        encoding="utf-8",
    )
    card_text = (
        "---\n"
        "id: S1-01\n"
        "title: Private check\n"
        "status: in_progress\n"
        "owner: tester\n"
        "visibility: local_private\n"
        "private: true\n"
        "---\n"
        "Body\n"
    )
    (ep_root / "_cns" / "work" / "S1-01.md").write_text(card_text, encoding="utf-8")

    seen: list[tuple[str, dict[str, Any]]] = []

    def _capture_hook(root: Any, event: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        seen.append((event, dict(payload)))
        return {"ok": True, "dispatched": 0}

    monkeypatch.setattr(cns_hooks, "dispatch_repo_hook", _capture_hook)
    rc = epic.main(
        [
            "verify",
            "S1-01",
            "--epic",
            str(ep_root),
            "--",
            sys.executable,
            "-c",
            "raise SystemExit(7)",
        ]
    )
    assert rc == 7
    vf = [p for ev, p in seen if ev == "on_verify_fail"]
    assert vf, f"expected on_verify_fail hook call, saw {seen}"
    assert vf[0]["is_private"] is True
    assert vf[0]["visibility"] == "local_private"


def test_private_team_posture_rules_and_private_local_script_hook(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Verifier P1 #1 regression: private_team posture resolves accurately and maps cleanly to repo_private."""
    import cns_doctor
    import cns_rules_lint
    import logging
    import subprocess

    repo = tmp_path / "team_priv_repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )
    rules_dir = repo / ".cns" / "rules"
    rules_dir.mkdir(parents=True)
    (rules_dir / "team.md").write_text(
        "---\nscope: repo\nvisibility: private_team\ntrigger: always\n---\nKeep internal playbooks private.\n",
        encoding="utf-8",
    )
    (rules_dir / "local.md").write_text(
        "---\nscope: repo\nvisibility: local_private\ntrigger: always\n---\nLocal private guidance.\n",
        encoding="utf-8",
    )
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir(parents=True)
    hook_script = scripts_dir / "on_done.py"
    hook_script.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (repo / "cns" / "cns_hooks.yaml").write_text(
        "schema_version: 1\nenabled: true\nhooks:\n"
        "  - id: team-priv-hook\n"
        "    event: on_card_done\n"
        "    kind: local_script\n"
        "    script: scripts/on_done.py\n"
        "    visibility: private_team\n",
        encoding="utf-8",
    )
    (repo / "AGENTS.md").write_text(
        "# Team Repo\n\nUse `cns claim` before editing.\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

    with caplog.at_level(logging.WARNING):
        disc = cns_hooks.discover_repo_local_rules(repo, viewer_visibility="local_private")
    assert disc["posture"] == "private_team"
    assert not any("Unrecognized visibility" in r.message for r in caplog.records)
    by_name = {Path(r["rel_path"]).name: r for r in disc["rules"]}
    assert by_name["team.md"]["priv06_ok"] is True
    assert by_name["team.md"]["visibility"] == "repo_private"
    assert by_name["team.md"]["content"] is not None
    assert by_name["local.md"]["priv06_ok"] is True
    assert by_name["local.md"]["content"] is not None

    lint_res = cns_rules_lint.lint_repo_rules(repo)
    assert not any(
        str(f.get("code") or f.get("rule_id") or "") == "RL-09"
        and str(f.get("severity") or "").lower() in ("error", "fail", "critical")
        for f in (lint_res.get("findings") or [])
    ), lint_res

    doc_res = cns_doctor.run_doctor(repo, include_global=False)
    assert not any(
        str(f.get("code") or f.get("id") or "") == "DOC-02"
        and str(f.get("severity") or f.get("status") or "").lower() in ("fail", "error", "critical")
        for f in (doc_res.get("findings") or doc_res.get("checks") or [])
    ), doc_res

    hk_res = cns_hooks.dispatch_repo_hook(
        repo,
        "on_card_done",
        {"card_id": "S1-01", "visibility": "local_private", "is_private": True},
        repo_trusted=True,
        dry_run=True,
    )
    assert hk_res["results"], hk_res
    assert hk_res["results"][0]["ok"] is True
    assert hk_res["results"][0].get("reason") != "deny_priv06_violation"

