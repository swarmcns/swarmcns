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
