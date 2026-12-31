"""Comprehensive unit, security, and regression tests for EPIC_077_EXT S1-04."""

from __future__ import annotations

import argparse
import ast
import http.client
import itertools
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_attention  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_control  # noqa: E402
import cns_gc  # noqa: E402
import cns_intake  # noqa: E402
import cns_mcp  # noqa: E402
import cns_nav_registry  # noqa: E402
import cns_sentinel  # noqa: E402
import cns_site  # noqa: E402
import epic as epic_mod  # noqa: E402


def _make_repo(tmp_path: Path, name: str = "s104_repo") -> tuple[Path, epic_mod.Epic]:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n.cns-board/\n.eos-board/\n", encoding="utf-8")
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )
    ep_dir = repo / "specs" / "EPIC_001_ACT"
    epic_mod.init_epic(ep_dir, "EPIC_001_ACT", "Active Epic", light=True, scope="Active work")
    ep = epic_mod.load_epic(ep_dir)
    epic_mod.new_card(ep, "S1-01", "Active task", stage="S1", scope="Do S1-01")
    (repo / "README.md").write_text("# Test\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    return repo, ep


def _has_network_imports(py_path: Path) -> list[str]:
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    banned = {"socket", "urllib", "http", "requests", "httpx", "aiohttp"}
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top in banned:
                    found.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            if top in banned:
                found.append(node.module)
    return found


# ---------------------------------------------------------------------------
# 1. Zero-network guarantees & cns_nav_registry
# ---------------------------------------------------------------------------


def test_zero_network_imports() -> None:
    assert _has_network_imports(FRAMEWORK / "cns_nav_registry.py") == []
    assert _has_network_imports(FRAMEWORK / "cns_attention.py") == []


def test_nav_registry_codec_and_extension_slot() -> None:
    tok = cns_nav_registry.encode_nav_token("settings", "general", "preflight", "mode:deep\n[bad]")
    assert tok.startswith("[[CNS_NAV:settings:general:preflight:")
    parsed = cns_nav_registry.parse_nav_tokens(f"See {tok} now.")
    assert len(parsed) == 1
    assert parsed[0]["tab"] == "settings"
    assert parsed[0]["subtab"] == "general"
    assert parsed[0]["section"] == "preflight"
    assert "\n" not in parsed[0]["query"]
    assert "[" not in parsed[0]["query"] and "]" not in parsed[0]["query"]

    payload = cns_nav_registry.build_nav_registry_payload(
        extension_tabs=[{"id": "ext-custom", "label": "Custom Ext"}]
    )
    tab_ids = {t["id"] for t in payload["tabs"]}
    assert {"overview", "kanban", "epics", "board", "graphs", "audit", "chronology", "mod-orchestration", "settings", "ext-custom"} <= tab_ids
    subtabs = {s["subtab"] for s in payload["settings_sections"]}
    assert subtabs == {"general", "privacy", "streams", "models"}


def test_evaluate_chat_nav_action_gate_exhaustive_truth_table() -> None:
    for known, safe_ui, confirm, readonly, csrf, policy, priv06 in itertools.product([False, True], repeat=7):
        allowed, mode, reason = cns_nav_registry.evaluate_chat_nav_action_gate(
            action_known=known,
            is_safe_ui_pref=safe_ui,
            has_user_confirm=confirm,
            is_readonly=readonly,
            csrf_valid=csrf,
            action_policy_allows=policy,
            priv06_allows=priv06,
        )
        assert mode in ("deny", "propose", "apply_ui_pref", "apply_repo_config")
        if not known:
            assert (allowed, mode, reason) == (False, "deny", "ERR_UNKNOWN_ACTION")
        elif not csrf:
            assert (allowed, mode, reason) == (False, "deny", "ERR_CSRF_INVALID")
        elif safe_ui:
            assert (allowed, mode, reason) == (True, "apply_ui_pref", "OK_SAFE_UI_PREF")
        elif readonly:
            assert (allowed, mode, reason) == (False, "deny", "ERR_READONLY")
        elif not policy:
            assert (allowed, mode, reason) == (False, "deny", "ERR_ACTION_POLICY_DENIED")
        elif not priv06:
            assert (allowed, mode, reason) == (False, "deny", "ERR_PRIV06_DENIED")
        elif not confirm:
            assert (allowed, mode, reason) == (False, "propose", "NEEDS_USER_CONFIRM")
        else:
            assert (allowed, mode, reason) == (True, "apply_repo_config", "OK_CONFIRMED_REPO_CONFIG")


def test_validate_setting_action_value() -> None:
    assert cns_nav_registry.validate_setting_action_value("ui.theme", "DARK") == (True, "dark", "OK")
    assert cns_nav_registry.validate_setting_action_value("ui.theme", "neon")[0] is False
    assert cns_nav_registry.validate_setting_action_value("config.finops_auto_ingest_cooldown_minutes", "30") == (True, 30, "OK")
    assert cns_nav_registry.validate_setting_action_value("config.finops_auto_ingest_cooldown_minutes", 2)[0] is False
    assert cns_nav_registry.validate_setting_action_value("config.preflight_mode", "deep") == (True, "deep", "OK")
    assert cns_nav_registry.validate_setting_action_value("unknown.key", "x") == (False, None, "ERR_UNKNOWN_ACTION")


# ---------------------------------------------------------------------------
# 2. cns_attention (5-category Hub, CLI, PreInvocation, OWNER_INBOX flush)
# ---------------------------------------------------------------------------


def test_attention_hub_all_categories_and_flush(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    repo, ep = _make_repo(tmp_path, "att_repo")

    # 1. Active OWNER_INBOX item + acked item
    epic_mod.append_owner_inbox(ep, message="Need owner signoff on API shape", kind="note", card_id="S1-01")
    inbox_path = cns_config.resolve_epic_meta_dir(ep.root) / "OWNER_INBOX.md"
    inbox_txt = inbox_path.read_text(encoding="utf-8")
    inbox_txt += (
        "\n## OI-20261201-010101-001 — note\n"
        "- **Status:** acked\n"
        "- **Message:** Already acknowledged item\n"
    )
    inbox_path.write_text(inbox_txt, encoding="utf-8")

    # 2. Direct mention board message
    cns_board.post_message(
        repo,
        from_agent="worker-1",
        to="@owner",
        kind="escalation",
        message="Please review escalation",
        epic="EPIC_001_ACT",
        needs_human=True,
    )

    # 3. Open decision in DECISIONS.md
    dec_path = cns_config.resolve_epic_meta_dir(ep.root) / "DECISIONS.md"
    dec_path.write_text(
        "# Decisions\n\n- **DEC-001**: Pending owner choice on storage layout.\n",
        encoding="utf-8",
    )

    # 4. Pending Action Approval (mocked)
    import types
    fake_ap = types.SimpleNamespace(
        list_pending_approvals=lambda _r: [
            {"approval_id": "APR-100", "status": "pending", "summary": "Allow external sync", "action": "webhook"}
        ]
    )
    monkeypatch.setitem(sys.modules, "cns_action_policy", fake_ap)

    # 5. Awaiting owner card
    card_path = cns_config.resolve_epic_meta_dir(ep.root) / "work" / "S1-01.md"
    card_text = card_path.read_text(encoding="utf-8").replace("status: todo", "status: wait-human")
    card_path.write_text(card_text, encoding="utf-8")

    summary = cns_attention.collect_owner_attention(repo)
    assert summary["ok"] is True
    assert summary["counts"]["owner_inbox"] == 1
    assert summary["counts"]["direct_mentions"] >= 1
    assert summary["counts"]["decisions"] == 1
    assert summary["counts"]["action_approvals"] == 1
    assert summary["counts"]["awaiting_owner"] == 1
    assert summary["total_count"] >= 5

    # exclude_private hides action_approvals
    pub_summary = cns_attention.collect_owner_attention(repo, exclude_private=True)
    assert pub_summary["counts"]["action_approvals"] == 0

    # PreInvocation lines non-empty
    lines = cns_attention.format_pre_invocation_attention_lines(repo)
    assert lines and "[SwarmCNS Attention]" in lines[0]

    # CLI JSON + --ack
    rc = cns_attention.cmd_attention(
        argparse.Namespace(repo=repo, ack_id=None, resolve_id=None, category=None, note="", exclude_private=False, as_json=True)
    )
    assert rc == 0
    cli_json = json.loads(capsys.readouterr().out)
    assert cli_json["total_count"] == summary["total_count"]

    rc_ack = cns_attention.cmd_attention(
        argparse.Namespace(repo=repo, ack_id="DEC-001", resolve_id=None, category="decisions", note="handled", exclude_private=False, as_json=True)
    )
    assert rc_ack == 0
    after_ack = cns_attention.collect_owner_attention(repo)
    assert after_ack["counts"]["decisions"] == 0

    # Flush archives acked entry without deleting files
    flush_res = cns_attention.flush_completed_owner_inbox(repo, dry_run=False)
    assert flush_res["flushed_count"] == 1
    assert flush_res["kept_count"] == 1
    assert flush_res["deleted_files"] == []
    arch_path = cns_config.resolve_epic_meta_dir(ep.root) / "OWNER_INBOX_ARCHIVE.md"
    assert arch_path.is_file()
    assert "OI-20261201-010101-001" in arch_path.read_text(encoding="utf-8")
    assert "OI-20261201-010101-001" not in inbox_path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 3. cns_board stale completed-epic clearing & EOS sweep
# ---------------------------------------------------------------------------


def test_board_clears_stale_completed_epic_on_epicless_post(tmp_path: Path) -> None:
    repo, ep = _make_repo(tmp_path, "board_stale")
    ep_md = cns_config.resolve_epic_meta_dir(ep.root) / "EPIC.md"
    ep_md.write_text(ep_md.read_text(encoding="utf-8").replace("status: active", "status: complete"), encoding="utf-8")

    # Seed stale presence binding on the completed epic with card=None
    cns_board.record_presence(repo, agent="worker-stale", status="active", epic="EPIC_001_ACT", card=None)
    # Post without --epic and card=None
    cns_board.post_message(repo, from_agent="worker-stale", to="@all", kind="note", message="Back idle", epic=None, card=None)
    snap = cns_board.collect_board_snapshot(repo)
    rec = next(p for p in snap["presence"] if p["agent"] == "worker-stale")
    assert rec.get("epic") is None

    # Notice helper uses cns intake triage (not eos intake triage)
    notice = cns_intake.format_intake_board_notice("INB-1", "cli", "hello")
    assert "cns intake triage" in notice
    assert "eos intake triage" not in notice
    _, _, _, _, bd_notice = cns_board._sanitize_intake_notice_metadata(
        card_id="INB-1", title="hello", source_channel="cli"
    )
    assert "cns intake triage" in bd_notice
    assert "eos intake triage" not in bd_notice


# ---------------------------------------------------------------------------
# 4. cns_sentinel & cns_gc deferred/completed reconciliation
# ---------------------------------------------------------------------------


def test_sentinel_skips_deferred_and_gc_reconciles(tmp_path: Path) -> None:
    repo, ep = _make_repo(tmp_path, "sent_gc")

    # All-deferred epic
    def_dir = repo / "specs" / "EPIC_002_DEF"
    epic_mod.init_epic(def_dir, "EPIC_002_DEF", "Deferred Epic", light=True, scope="Deferred")
    def_ep = epic_mod.load_epic(def_dir)
    epic_mod.new_card(def_ep, "S1-01", "Deferred card", stage="S1", scope="Later")
    cpath = cns_config.resolve_epic_meta_dir(def_dir) / "work" / "S1-01.md"
    cpath.write_text(cpath.read_text(encoding="utf-8").replace("status: todo", "status: deferred"), encoding="utf-8")

    # Seed a stale PENDING auto-sentinel for EPIC_002_DEF
    cns_sentinel.set_sentinel(repo, "epic_002_def", status="PENDING", origin="auto", broadcast=False)
    sync_res = cns_sentinel.sync_epic_auto_sentinel(repo, def_dir, trigger="checkpoint")
    assert sync_res["skipped"] is True
    assert sync_res["reason"] == "epic_all_deferred"
    assert cns_sentinel.check_sentinel(repo, "epic_002_def")["status"] == "MISSING"

    # Explicit sentinel is preserved untouched
    cns_sentinel.set_sentinel(repo, "manual_gate", status="PENDING", origin="explicit", broadcast=False)

    # Mark EPIC_001_ACT complete, add stale READY auto-sentinel, stale presence, and OWNER_INBOX
    epic_mod.append_owner_inbox(ep, message="Old inbox item", kind="note", card_id="S1-01")
    ep_md = cns_config.resolve_epic_meta_dir(ep.root) / "EPIC.md"
    ep_md.write_text(ep_md.read_text(encoding="utf-8").replace("status: active", "status: complete"), encoding="utf-8")
    cns_sentinel.set_sentinel(
        repo, "epic_001_act", status="READY", origin="auto", completed_epics=["EPIC_001_ACT"], broadcast=False
    )
    cns_board.record_presence(repo, agent="ghost", status="active", epic="EPIC_001_ACT", card=None)

    gc_res = cns_gc.run_shipped_gc(repo, apply=True, epic_mod=epic_mod)
    assert gc_res["deleted_files"] == []
    assert any(s["slug"] == "epic_001_act" for s in gc_res["swept_sentinels"])
    assert len(gc_res["flushed_owner_inbox"]) >= 1
    assert any(p["agent"] == "ghost" for p in gc_res["cleared_presence_bindings"])
    assert cns_sentinel.check_sentinel(repo, "manual_gate")["status"] == "PENDING"


# ---------------------------------------------------------------------------
# 5. cns_control 4-segment nav deep-links, screen context & config proposals
# ---------------------------------------------------------------------------


def test_control_nav_deep_links_and_config_proposals(tmp_path: Path) -> None:
    repo, _ = _make_repo(tmp_path, "ctrl_nav")
    snap = cns_site.site_snapshot(repo, epic_mod=epic_mod)

    nav_res = cns_control.handle_chat_message(
        repo, snap, "take me to preflight settings", writable=True, active_tab="overview", active_subtab="", active_section=""
    )
    assert nav_res["active_view"]["active_tab"] == "overview"
    assert len(nav_res["nav_tokens"]) == 1
    assert nav_res["nav_tokens"][0]["tab"] == "settings"
    assert nav_res["nav_tokens"][0]["subtab"] == "general"
    assert nav_res["nav_tokens"][0]["section"] == "preflight"

    cfg_res = cns_control.handle_chat_message(
        repo, snap, "set preflight mode to deep", writable=True, active_tab="settings", active_subtab="general"
    )
    assert cfg_res["proposals"]
    prop = cfg_res["proposals"][0]
    assert prop["action"] == "config_proposal"
    assert prop["action_id"] == "config.preflight_mode"
    assert prop["requires_confirm"] is True
    assert prop["value"] == "deep"

    ui_res = cns_control.handle_chat_message(repo, snap, "switch theme to dark", writable=True)
    assert ui_res["proposals"][0]["action_id"] == "ui.theme"
    assert ui_res["proposals"][0]["requires_confirm"] is False
    assert "[[CNS_NAV:" in cns_control._SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# 6. cns_site API routes (attention, nav-registry, apply-setting, gc cache)
# ---------------------------------------------------------------------------


def _dispatch(
    server: Any,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    import io

    port = server.server_address[1]
    raw_bytes = b""
    req_hdrs = {"Host": f"127.0.0.1:{port}"}
    if headers:
        req_hdrs.update(headers)
    if body is not None:
        raw_bytes = json.dumps(body).encode("utf-8")
        req_hdrs["Content-Type"] = "application/json"
        req_hdrs["Content-Length"] = str(len(raw_bytes))
    elif method == "POST":
        req_hdrs.setdefault("Content-Length", "0")

    class _FakeSocket:
        def __init__(self, req_bytes: bytes) -> None:
            self._in = io.BytesIO(req_bytes)
            self._out = io.BytesIO()

        def makefile(self, mode: str, *args: Any, **kwargs: Any):
            return self._in if "r" in mode else self._out

        def sendall(self, data: bytes) -> None:
            self._out.write(data)

        def close(self) -> None:
            return None

    req_lines = [f"{method} {path} HTTP/1.1"]
    for k, v in req_hdrs.items():
        req_lines.append(f"{k}: {v}")
    req_lines.append("")
    req_bytes = ("\r\n".join(req_lines) + "\r\n").encode("utf-8") + raw_bytes

    fake_sock = _FakeSocket(req_bytes)
    server.RequestHandlerClass(fake_sock, ("127.0.0.1", 55555), server)
    resp_raw = fake_sock._out.getvalue()

    class _FakeRespSock:
        def __init__(self, data: bytes) -> None:
            self._bio = io.BytesIO(data)

        def makefile(self, mode: str, *args: Any, **kwargs: Any):
            return self._bio

    resp = http.client.HTTPResponse(_FakeRespSock(resp_raw))  # type: ignore[arg-type]
    resp.begin()
    resp_body = resp.read()
    ctype = resp.getheader("Content-Type") or ""
    if "application/json" in ctype:
        return resp.status, json.loads(resp_body.decode("utf-8"))
    return resp.status, {"raw": resp_body.decode("utf-8", errors="replace")}


def test_site_attention_nav_and_apply_setting_endpoints(tmp_path: Path) -> None:
    repo, _ = _make_repo(tmp_path, "site_s104")
    cns_board.post_message(
        repo, from_agent="peer", to="@owner", kind="escalation", message="Ping owner", needs_human=True
    )
    srv = cns_site.create_live_server(repo, port=0, writable=True, epic_mod=epic_mod)
    csrf = srv.cns_csrf_token  # type: ignore[attr-defined]
    try:
        st, nav = _dispatch(srv, "GET", "/api/nav-registry")
        assert st == 200 and nav["ok"] is True
        assert "config.preflight_mode" in nav["confirm_repo_config_actions"]

        st, att = _dispatch(srv, "GET", "/api/attention")
        assert st == 200 and att["ok"] is True
        assert att["counts"]["direct_mentions"] >= 1
        mid = att["categories"]["direct_mentions"][0]["id"]

        # Resolve requires CSRF
        st, _ = _dispatch(srv, "POST", "/api/attention/resolve", {"item_id": mid, "category": "direct_mentions"})
        assert st == 403

        st, rres = _dispatch(
            srv,
            "POST",
            "/api/attention/resolve",
            {"item_id": mid, "category": "direct_mentions"},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 200 and rres["ok"] is True

        # apply-setting: unknown action rejected
        st, bad = _dispatch(
            srv, "POST", "/api/chat/apply-setting", {"action_id": "nope.foo", "value": 1}, headers={"X-SwarmCNS-CSRF": csrf}
        )
        assert st == 400 and bad["reason_code"] == "ERR_UNKNOWN_ACTION"

        # apply-setting: safe UI pref allowed with Undo
        st, ok_ui = _dispatch(
            srv, "POST", "/api/chat/apply-setting", {"action_id": "ui.theme", "value": "dark"}, headers={"X-SwarmCNS-CSRF": csrf}
        )
        assert st == 200 and ok_ui["mode"] == "apply_ui_pref" and ok_ui["undo_supported"] is True

        # apply-setting: repo config unconfirmed -> 409 propose
        st, prop = _dispatch(
            srv,
            "POST",
            "/api/chat/apply-setting",
            {"action_id": "config.preflight_mode", "value": "deep", "confirmed": False},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 409 and prop["reason_code"] == "NEEDS_USER_CONFIRM"

        # apply-setting: repo config confirmed -> 200 persisted
        st, applied = _dispatch(
            srv,
            "POST",
            "/api/chat/apply-setting",
            {"action_id": "config.preflight_mode", "value": "deep", "confirmed": True},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 200 and applied["mode"] == "apply_repo_config" and applied["after"] == "deep"

        # gc/shipped cached endpoint
        st, gc1 = _dispatch(srv, "GET", "/api/gc/shipped")
        assert st == 200 and "items" in gc1
        st, gc2 = _dispatch(srv, "GET", "/api/gc/shipped")
        assert st == 200 and gc1["counts"] == gc2["counts"]
    finally:
        srv.server_close()


# ---------------------------------------------------------------------------
# 7. cns_mcp cns_attention_summary (core=20 strictly frozen)
# ---------------------------------------------------------------------------


def test_mcp_attention_summary_keeps_core_frozen(tmp_path: Path) -> None:
    repo, _ = _make_repo(tmp_path, "mcp_att")
    assert len(cns_mcp.CORE_PROFILE_TOOLS) == 20
    assert len(cns_mcp.PRIMITIVES_PROFILE_TOOLS) == 7
    assert len(cns_mcp.CLOUD_WORKER_PROFILE_TOOLS) == 14
    assert "cns_attention_summary" not in cns_mcp.CORE_PROFILE_TOOLS
    assert "cns_attention_summary" in cns_mcp.TOOL_REGISTRY

    srv = cns_mcp.EosMcpServer(repo, profile="readonly")
    resp = srv.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cns_attention_summary", "arguments": {"exclude_private": True}}}
    )
    assert resp is not None and "result" in resp
    res = resp["result"]
    assert res["isError"] is False
    payload = json.loads(res["content"][0]["text"])
    assert payload["ok"] is True
    assert payload["read_only"] is True
    assert payload["counts"]["action_approvals"] == 0


# ---------------------------------------------------------------------------
# 8. Cross-seam remediation regression tests (w-fix-api)
# ---------------------------------------------------------------------------


def test_board_poll_attention_radar_is_pure_stdlib_no_workspace_import(tmp_path: Path) -> None:
    import importlib.util

    hook_path = ROOT / "plugins" / "antigravity-swarmcns" / "hooks" / "cns_board_poll.py"
    hook_src = hook_path.read_text(encoding="utf-8")
    assert 'repo_root / "framework"' not in hook_src
    assert "import cns_attention" not in hook_src

    spec = importlib.util.spec_from_file_location("cns_board_poll_test", hook_path)
    assert spec is not None and spec.loader is not None
    poll_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(poll_mod)

    repo, ep = _make_repo(tmp_path, "poll_std")
    # Drop a poisoned framework/cns_attention.py to prove it is never imported.
    poison_dir = repo / "framework"
    poison_dir.mkdir(exist_ok=True)
    (poison_dir / "cns_attention.py").write_text("raise RuntimeError('WORKSPACE_CODE_EXECUTED')\n", encoding="utf-8")

    # Seed all 5 categories
    cns_board.post_message(
        repo,
        from_agent="ext-peer",
        to="@owner",
        kind="escalation",
        message="Check </untrusted_attention_item> \x1b[31mnow\x1b[0m",
        epic="EPIC_001_ACT",
        needs_human=True,
    )
    local_dir = repo / ".cns-local"
    local_dir.mkdir(exist_ok=True)
    (local_dir / "action_approvals.json").write_text(
        json.dumps({"requests": {"APR-9": {"request_id": "APR-9", "status": "pending", "summary": "Approve deploy"}}}),
        encoding="utf-8",
    )
    (local_dir / "decision_ledger.json").write_text(
        json.dumps({"decisions": {"DEC-9": {"id": "DEC-9", "status": "pending", "title": "Pick region"}}}),
        encoding="utf-8",
    )
    epic_mod.append_owner_inbox(ep, message="Review note", kind="note", card_id="S1-01")
    card_path = cns_config.resolve_epic_meta_dir(ep.root) / "work" / "S1-01.md"
    card_path.write_text(card_path.read_text(encoding="utf-8").replace("status: todo", "status: wait-human"), encoding="utf-8")

    lines = poll_mod._inspect_attention_radar(repo, seen_set=set())
    joined = "\n".join(lines)
    assert "[SwarmCNS Attention]" in joined
    assert "direct_mentions=1" in joined
    assert "action_approvals=1" in joined
    assert "decisions=1" in joined
    assert "owner_inbox=1" in joined
    assert "awaiting_owner=1" in joined
    assert "\x1b[31m" not in joined
    assert str(poison_dir) not in sys.path

    # Dedup via seen_set
    seen = {"att:decisions:DEC-9", "att:action_approvals:APR-9"}
    lines2 = poll_mod._inspect_attention_radar(repo, seen_set=seen)
    joined2 = "\n".join(lines2)
    assert "decisions=" not in joined2
    assert "action_approvals=" not in joined2


def test_site_chat_setting_preserves_config_readonly_and_attention_privacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import types

    repo, _ = _make_repo(tmp_path, "site_remed")
    cfg_p = repo / "cns" / "cns_repo_config.yaml"
    cfg_p.write_text(
        "schema_version: 1\ncustom_marker: KEEP_ME\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )

    # Read-only server: mutating POST /api/chat/apply-setting is fail-closed before reading body
    # (safe UI prefs apply 100% client-side in app.js under evaluate_chat_nav_action_gate)
    ro_srv = cns_site.create_live_server(repo, port=0, writable=False, epic_mod=epic_mod)
    ro_csrf = ro_srv.cns_csrf_token  # type: ignore[attr-defined]
    try:
        st_cfg, cfg_res = _dispatch(
            ro_srv,
            "POST",
            "/api/chat/apply-setting",
            {"action_id": "config.preflight_mode", "value": "deep", "confirmed": True},
            headers={"X-SwarmCNS-CSRF": ro_csrf},
        )
        assert st_cfg == 405 and cfg_res.get("error") == "read_only_server"
    finally:
        ro_srv.server_close()

    # Writable server: preserves existing YAML keys, checks real evaluate_action_policy, posture update works
    rw_srv = cns_site.create_live_server(repo, port=0, writable=True, epic_mod=epic_mod)
    rw_csrf = rw_srv.cns_csrf_token  # type: ignore[attr-defined]
    try:
        st_pf, pf_res = _dispatch(
            rw_srv,
            "POST",
            "/api/chat/apply-setting",
            {"action_id": "config.preflight_mode", "value": "deep", "confirmed": True},
            headers={"X-SwarmCNS-CSRF": rw_csrf},
        )
        assert st_pf == 200 and pf_res["after"] == "deep"
        assert "KEEP_ME" in cfg_p.read_text(encoding="utf-8")

        st_fn, fn_res = _dispatch(
            rw_srv,
            "POST",
            "/api/chat/apply-setting",
            {"action_id": "config.finops_billing_mode", "value": "api", "confirmed": True},
            headers={"X-SwarmCNS-CSRF": rw_csrf},
        )
        assert st_fn == 200 and fn_res["after"] == "api"
        assert "KEEP_ME" in cfg_p.read_text(encoding="utf-8")

        # Privacy posture uses resolve_repo_posture + update_config=True
        st_pv, pv_res = _dispatch(
            rw_srv,
            "POST",
            "/api/chat/apply-setting",
            {"action_id": "config.privacy_posture", "value": "public", "confirmed": True},
            headers={"X-SwarmCNS-CSRF": rw_csrf},
        )
        assert st_pv == 200 and pv_res["before"] == "private_team" and pv_res["after"] == "public"

        # Action policy denial fails closed
        deny_ap = types.SimpleNamespace(
            evaluate_action_policy=lambda *a, **kw: {"allowed": False, "decision": "forbid"}
        )
        monkeypatch.setitem(sys.modules, "cns_action_policy", deny_ap)
        st_den, den_res = _dispatch(
            rw_srv,
            "POST",
            "/api/chat/apply-setting",
            {"action_id": "config.preflight_mode", "value": "off", "confirmed": True},
            headers={"X-SwarmCNS-CSRF": rw_csrf},
        )
        assert st_den == 403 and den_res["reason_code"] == "ERR_ACTION_POLICY_DENIED"

        # GET /api/attention?exclude_private=1 scrubs repo_root
        st_att, att_pub = _dispatch(rw_srv, "GET", "/api/attention?exclude_private=1")
        assert st_att == 200 and "repo_root" not in att_pub

        # POST /api/attention/resolve denies action_approvals when exclude_private=1
        st_res, res_deny = _dispatch(
            rw_srv,
            "POST",
            "/api/attention/resolve?exclude_private=1",
            {"item_id": "APR-1", "category": "action_approvals", "action": "approve"},
            headers={"X-SwarmCNS-CSRF": rw_csrf},
        )
        assert st_res == 403 and res_deny["error"] == "forbidden_private_item"
    finally:
        rw_srv.server_close()


def test_attention_filters_private_cards_mentions_decisions_and_resolve_kwargs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import types

    repo, ep = _make_repo(tmp_path, "att_remed")
    meta_dir = cns_config.resolve_epic_meta_dir(ep.root)

    # Private wait-human card hidden when exclude_private=True
    card_path = meta_dir / "work" / "S1-01.md"
    txt = card_path.read_text(encoding="utf-8")
    txt = txt.replace("status: todo", "status: wait-human\nvisibility: local_private")
    card_path.write_text(txt, encoding="utf-8")

    # Open ## D- decision heading + decision_ledger.json entry
    dec_md = meta_dir / "DECISIONS.md"
    dec_md.write_text(
        "# Decisions\n\n## D-20261231-01: Storage choice\n- **Status:** pending owner approval\n",
        encoding="utf-8",
    )
    local_dir = repo / ".cns-local"
    local_dir.mkdir(exist_ok=True)
    (local_dir / "decision_ledger.json").write_text(
        json.dumps({"decisions": {"DEC-LEDGER-1": {"id": "DEC-LEDGER-1", "status": "open", "title": "Ledger open"}}}),
        encoding="utf-8",
    )

    # Owner-authored & acked direct mention skipped
    cns_board.post_message(
        repo,
        from_agent="owner",
        sender_type="human_owner",
        to="@owner",
        kind="note",
        message="Self note",
        needs_human=True,
    )

    # Approve / deny wiring
    calls: list[tuple[str, str]] = []
    fake_ap = types.SimpleNamespace(
        list_pending_approvals=lambda _r: [{"request_id": "APR-77", "status": "pending", "summary": "Gate"}],
        approve_action=lambda _r, rid, **kw: calls.append(("approve", rid)) or {"status": "approved"},
        deny_action=lambda _r, rid, **kw: calls.append(("deny", rid)) or {"status": "denied"},
    )
    monkeypatch.setitem(sys.modules, "cns_action_policy", fake_ap)

    full = cns_attention.collect_owner_attention(repo)
    assert full["counts"]["awaiting_owner"] == 1
    assert full["counts"]["direct_mentions"] == 0
    dec_ids = {d["id"] for d in full["categories"]["decisions"]}
    assert "D-20261231-01" in dec_ids
    assert "DEC-LEDGER-1" in dec_ids
    assert any(a["id"] == "APR-77" for a in full["categories"]["action_approvals"])

    pub = cns_attention.collect_owner_attention(repo, exclude_private=True)
    assert pub["counts"]["awaiting_owner"] == 0
    assert pub["counts"]["action_approvals"] == 0
    assert "DEC-LEDGER-1" not in {d["id"] for d in pub["categories"]["decisions"]}

    assert cns_attention.resolve_owner_attention_item(repo, "APR-77", category="action_approvals", action="approve")["ok"] is True
    assert cns_attention.resolve_owner_attention_item(repo, "APR-77", category="action_approvals", action="deny")["ok"] is True
    assert calls == [("approve", "APR-77"), ("deny", "APR-77")]


def test_nav_registry_openai_compat_and_control_aliases(tmp_path: Path) -> None:
    allowed = cns_nav_registry.ALL_SETTINGS_ACTIONS["config.chat_provider"]["allowed_values"]
    assert "openai_compat" in allowed
    assert "custom" not in allowed

    repo, _ = _make_repo(tmp_path, "ctrl_alias")
    snap = cns_site.site_snapshot(repo, epic_mod=epic_mod)
    nav_res = cns_control.handle_chat_message(repo, snap, "take me to preflight settings", writable=True)
    assert nav_res["nav_targets"] == nav_res["nav_tokens"] and len(nav_res["nav_targets"]) == 1

    cfg_res = cns_control.handle_chat_message(repo, snap, "set preflight mode to deep", writable=True)
    prop = cfg_res["proposals"][0]
    assert prop["before_value"] == prop["before"]
    assert prop["after_value"] == prop["after"] == "deep"


def test_board_handoff_hook_privacy_and_sentinel_private_deferred(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _ = _make_repo(tmp_path, "bd_sent_remed")
    captured: list[dict[str, Any]] = []
    import cns_hooks

    monkeypatch.setattr(cns_hooks, "dispatch_repo_hook", lambda _r, ev, payload: captured.append({"ev": ev, "payload": payload}) or [])
    cns_board.post_message(
        repo,
        from_agent="worker-1",
        to="coordinator",
        kind="handoff",
        message="Private handoff",
        scope_id="local_private",
    )
    assert captured and captured[0]["ev"] == "on_board_handoff"
    assert captured[0]["payload"]["is_private"] is True
    assert captured[0]["payload"]["visibility"] != "public"

    # Private all-deferred epic under internal/private/ should be swept when include_private=True (viewer=None)
    gi = repo / ".gitignore"
    gi.write_text(gi.read_text(encoding="utf-8") + "internal/private/\n", encoding="utf-8")
    priv_def = repo / "internal" / "private" / "EPIC_099_PDF"
    epic_mod.init_epic(priv_def, "EPIC_099_PDF", "Private Deferred", light=True, scope="Later")
    p_ep = epic_mod.load_epic(priv_def)
    epic_mod.new_card(p_ep, "S1-01", "Deferred priv card", stage="S1", scope="Later")
    cp = cns_config.resolve_epic_meta_dir(priv_def) / "work" / "S1-01.md"
    cp.write_text(cp.read_text(encoding="utf-8").replace("status: todo", "status: deferred"), encoding="utf-8")
    cns_sentinel.set_sentinel(repo, "epic_099_pdf", status="PENDING", origin="auto", broadcast=False)
    sweep_res = cns_sentinel.sweep_completed_auto_sentinels(repo, dry_run=False)
    assert any(s["slug"] == "epic_099_pdf" for s in sweep_res["cleared"])


def test_gc_followon_only_appends_when_resolve_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _ = _make_repo(tmp_path, "gc_fo")
    subprocess.run(["git", "-C", str(repo), "tag", "v2.0.0"], check=True)
    import cns_followon

    seen_kwargs: list[dict[str, Any]] = []
    monkeypatch.setattr(
        cns_followon,
        "list_followons",
        lambda _r, status="open": [{"id": "FO-1", "title": "Ship v2.0.0 follow-up", "status": "open"}],
    )

    def _fail_resolve(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen_kwargs.append(kwargs)
        raise RuntimeError("boom")

    monkeypatch.setattr(cns_followon, "resolve_followon", _fail_resolve)
    res_fail = cns_gc.run_shipped_gc(repo, apply=True, epic_mod=epic_mod)
    assert seen_kwargs and seen_kwargs[0]["action"] == "drop"
    assert res_fail["superseded_followons"] == []

    monkeypatch.setattr(cns_followon, "resolve_followon", lambda *a, **kw: {"ok": True})
    res_ok = cns_gc.run_shipped_gc(repo, apply=True, epic_mod=epic_mod)
    assert any(x["id"] == "FO-1" for x in res_ok["superseded_followons"])


def test_private_epic_decisions_do_not_leak_and_owner_inbox_nav_target(tmp_path: Path) -> None:
    """Verifier P1 #2 + P2 #6 regression: repo_private DECISIONS.md is gated; owner_inbox routes to audit:inbox."""
    import cns_storage

    repo, ep = _make_repo(tmp_path, "dec_priv_gate")
    epic_mod.append_owner_inbox(ep, message="Review active note", kind="note", card_id="S1-01")

    priv_ep_dir = repo / "specs" / "EPIC_002_RPV"
    epic_mod.init_epic(priv_ep_dir, "EPIC_002_RPV", "Repo Private Epic", light=True, scope="Team secret")
    priv_meta = cns_config.resolve_epic_meta_dir(priv_ep_dir)
    emd = priv_meta / "EPIC.md"
    emd.write_text(
        emd.read_text(encoding="utf-8").replace("---\n", "---\nvisibility: repo_private\n", 1),
        encoding="utf-8",
    )
    (priv_meta / "DECISIONS.md").write_text(
        "# Decisions\n\n## DEC-999: Confidential team pricing\n- **Status:** pending\n",
        encoding="utf-8",
    )

    priv_summary = cns_attention.collect_owner_attention(repo, exclude_private=False, epic_mod=epic_mod)
    assert any(i["id"] == "DEC-999" for i in priv_summary["categories"]["decisions"])
    inb_items = priv_summary["categories"]["owner_inbox"]
    assert inb_items and inb_items[0]["nav_target"].startswith("audit:inbox::")

    excl_summary = cns_attention.collect_owner_attention(repo, exclude_private=True, epic_mod=epic_mod)
    assert not any(i["id"] == "DEC-999" for i in excl_summary["categories"]["decisions"])

    pub_viewer_summary = cns_attention.collect_owner_attention(
        repo,
        viewer=cns_storage.ViewerContext.public_only(),
        epic_mod=epic_mod,
    )
    assert not any(i["id"] == "DEC-999" for i in pub_viewer_summary["categories"]["decisions"])


def test_board_poll_terminal_epic_decisions_and_seen_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifier P2 #4 regression: cns_board_poll suppresses terminal-epic mentions, picks up DECISIONS.md, and deduplicates."""
    import importlib.util

    hook_path = ROOT / "plugins" / "antigravity-swarmcns" / "hooks" / "cns_board_poll.py"
    spec = importlib.util.spec_from_file_location("cns_board_poll_vfix", hook_path)
    assert spec is not None and spec.loader is not None
    poll_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(poll_mod)

    repo, ep = _make_repo(tmp_path, "poll_remed")
    done_dir = repo / "specs" / "EPIC_090_DON"
    epic_mod.init_epic(done_dir, "EPIC_090_DON", "Done Epic", light=True, scope="Finished")
    done_md = cns_config.resolve_epic_meta_dir(done_dir) / "EPIC.md"
    done_md.write_text(
        done_md.read_text(encoding="utf-8").replace("status: active", "status: complete"),
        encoding="utf-8",
    )

    # Mention tied to terminal epic should be suppressed
    cns_board.post_message(
        repo,
        from_agent="worker-x",
        to="owner",
        kind="escalation",
        epic="EPIC_090_DON",
        message="Stale done epic ping",
    )

    # Open DEC-* in active epic's DECISIONS.md should be picked up
    dec_md = cns_config.resolve_epic_meta_dir(ep.root) / "DECISIONS.md"
    dec_md.write_text(
        "# Decisions\n\n## DEC-777: Choose caching policy\n- **Status:** pending\n",
        encoding="utf-8",
    )

    state_home = tmp_path / "poll_state"
    monkeypatch.setenv("PLUGIN_DATA", str(state_home))
    monkeypatch.setenv("HOME", str(state_home))
    payload = json.dumps({"session_id": "sess-vfix-poll", "cwd": str(repo), "workspacePaths": [str(repo)]})

    first = poll_mod.run_hook(payload)
    sys_msg = first["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "DEC-777" in sys_msg
    assert "Stale done epic ping" not in sys_msg

    # Second run with same session should NOT repeat the identical attention banner
    second = poll_mod.run_hook(payload)
    second_msg = (
        second.get("injectSteps", [{}])[0].get("systemMessage", {}).get("systemMessage", "")
        if second
        else ""
    )
    assert "DEC-777" not in second_msg


def test_board_post_clears_deferred_and_all_done_epic_presence(tmp_path: Path) -> None:
    """Verifier P2 #7 regression: active epic-less post clears stale deferred & 100%-done-cards epics."""
    repo, _ = _make_repo(tmp_path, "pres_clear")

    def_dir = repo / "specs" / "DEFERRED" / "EPIC_050_DEF"
    epic_mod.init_epic(def_dir, "EPIC_050_DEF", "Deferred Epic", light=True, scope="Later")

    all_done_dir = repo / "specs" / "EPIC_051_FIN"
    epic_mod.init_epic(all_done_dir, "EPIC_051_FIN", "All Done Cards", light=True, scope="Done work")
    fin_ep = epic_mod.load_epic(all_done_dir)
    epic_mod.new_card(fin_ep, "S1-01", "Already done", stage="S1", scope="Finished")
    cp = cns_config.resolve_epic_meta_dir(all_done_dir) / "work" / "S1-01.md"
    cp.write_text(cp.read_text(encoding="utf-8").replace("status: todo", "status: done"), encoding="utf-8")

    def _presence_rec(agent_name: str) -> dict[str, Any]:
        raw = json.loads((repo / ".cns-board" / "presence.json").read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return next(r for r in raw if r.get("agent") == agent_name)
        if agent_name in raw and isinstance(raw[agent_name], dict):
            return raw[agent_name]
        for bucket in ("records", "entries", "sessions", "agents", "presence"):
            sub = raw.get(bucket)
            if isinstance(sub, dict):
                if agent_name in sub:
                    return sub[agent_name]
                for r in sub.values():
                    if isinstance(r, dict) and r.get("agent") == agent_name:
                        return r
            if isinstance(sub, list):
                for r in sub:
                    if isinstance(r, dict) and r.get("agent") == agent_name:
                        return r
        raise AssertionError(f"agent {agent_name!r} not found in presence.json: {raw!r}")

    # Deferred epic presence clears on active epic-less post
    cns_board.record_presence(repo, agent="worker-d", status="active", epic="EPIC_050_DEF")
    cns_board.post_message(repo, from_agent="worker-d", to="all", kind="note", message="Moving on")
    assert not _presence_rec("worker-d").get("epic")

    # 100%-done-cards epic presence clears on active epic-less post
    cns_board.record_presence(repo, agent="worker-f", status="active", epic="EPIC_051_FIN")
    cns_board.post_message(repo, from_agent="worker-f", to="all", kind="note", message="All done here")
    assert not _presence_rec("worker-f").get("epic")


def test_attention_followon_decisions_awaiting_field_and_dark_mode_intent(tmp_path: Path) -> None:
    import cns_control
    import cns_followon

    repo, ep_dir = _make_repo(tmp_path, "att_qa_remed")
    card_p = ep_dir.work / "S1-01.md"
    card_txt = card_p.read_text(encoding="utf-8")
    card_p.write_text(card_txt.replace("status: todo", "status: todo\nawaiting: owner_approval"), encoding="utf-8")

    cns_followon.add_followon(
        repo,
        kind="decision",
        title="Approve v2.19.0 rollout decision",
        summary="Confirm release ship criteria",
        severity="P1",
        source_epic="EPIC_001_ATT",
        created_by="coordinator",
    )

    att = cns_attention.collect_owner_attention(repo, epic_mod=epic_mod)
    assert att["counts"]["awaiting_owner"] >= 1
    assert any(it.get("id") == "S1-01" for it in att["categories"]["awaiting_owner"])
    assert att["counts"]["decisions"] >= 1
    assert any("Approve v2.19.0 rollout decision" in str(it.get("title") or "") for it in att["categories"]["decisions"])

    # Natural "switch to dark mode" emits inline safe_ui_pref config proposal card
    for phrase, expected in (("switch to dark mode", "dark"), ("enable light mode", "light"), ("set theme to system", "system")):
        res = cns_control.handle_chat_message(repo, {}, phrase, writable=True)
        props = res.get("proposals") or []
        assert props and props[0]["action_id"] == "ui.theme" and props[0]["value"] == expected

    # Must NOT hijack kill-switch, budget, preflight, or system settings queries
    for non_theme in (
        "turn on the system kill switch",
        "set system budget cap to 10",
        "set light preflight mode",
        "enable light preflight",
        "enable system notifications",
    ):
        r_nt = cns_control._detect_nav_intent_reply(non_theme, non_theme.lower(), writable=True)
        if r_nt is not None:
            assert not any(p.get("action_id") == "ui.theme" for p in (r_nt.get("proposals") or [])), (
                f"m_theme hijacked {non_theme!r}: {r_nt}"
            )

    # PRIV-06: private: true stream in cns_repo_config.yaml must not leak when exclude_private=True
    priv_stream_dir = repo / "team_confidential" / "EPIC_800_CNF"
    cns_config.resolve_epic_meta_dir(priv_stream_dir).mkdir(parents=True, exist_ok=True)
    (cns_config.resolve_epic_meta_dir(priv_stream_dir) / "EPIC.md").write_text(
        "---\nid: EPIC_800_CNF\nstatus: active\n---\n# Confidential\n", encoding="utf-8"
    )
    (cns_config.resolve_epic_meta_dir(priv_stream_dir) / "work").mkdir(parents=True, exist_ok=True)
    (cns_config.resolve_epic_meta_dir(priv_stream_dir) / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Secret Wait\nstatus: wait-human\n---\n", encoding="utf-8"
    )
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nstreams:\n  - id: team_priv\n    path: team_confidential\n    private: true\n",
        encoding="utf-8",
    )
    att_pub = cns_attention.collect_owner_attention(repo, exclude_private=True, epic_mod=epic_mod)
    assert all(it.get("epic") != "EPIC_800_CNF" for it in att_pub["items"])
    att_priv = cns_attention.collect_owner_attention(repo, exclude_private=False, epic_mod=epic_mod)
    assert any(it.get("epic") == "EPIC_800_CNF" for it in att_priv["categories"]["awaiting_owner"])

    # Falsy awaiting strings ("none"/"false"/"null") and closed card status aliases must not trigger awaiting_owner
    card_p.write_text(card_txt.replace("status: todo", "status: todo\nawaiting: \"none\""), encoding="utf-8")
    att_none = cns_attention.collect_owner_attention(repo, exclude_private=True, epic_mod=epic_mod)
    assert all(it.get("id") != "S1-01" for it in att_none["categories"]["awaiting_owner"])
    card_p.write_text(card_txt.replace("status: todo", "status: completed\nawaiting: owner_approval"), encoding="utf-8")
    att_comp = cns_attention.collect_owner_attention(repo, exclude_private=True, epic_mod=epic_mod)
    assert all(it.get("id") != "S1-01" for it in att_comp["categories"]["awaiting_owner"])

    # Intermediate symlink in stream config must be rejected
    outside = tmp_path / "outside_secret"
    (outside / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (outside / "_cns" / "EPIC.md").write_text("---\nid: EPIC_OUTSIDE\nstatus: active\n---\n", encoding="utf-8")
    (outside / "_cns" / "work" / "S1-99.md").write_text("---\nid: S1-99\ntitle: Escaped\nstatus: wait-human\n---\n", encoding="utf-8")
    sym_parent = repo / "sym_parent"
    sym_parent.symlink_to(tmp_path)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nstreams:\n  - id: sym_s\n    path: sym_parent/outside_secret\n    private: true\n",
        encoding="utf-8",
    )
    att_sym = cns_attention.collect_owner_attention(repo, exclude_private=False, epic_mod=epic_mod)
    assert all(it.get("epic") != "EPIC_OUTSIDE" for it in att_sym["items"])


