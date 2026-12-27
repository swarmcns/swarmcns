"""Regression tests for EPIC_066_HSC S5-06 SwarmCNS Core Wave 1 Admin UI & Security Hardening."""

from __future__ import annotations

import http.client
import http.server
import io
import json
import os
import socketserver
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
I18N_DIR = FRAMEWORK / "site_assets" / "i18n"

if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_ambient  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402

EXPECTED_LOCALES = (
    "en",
    "es",
    "fr",
    "de",
    "pt",
    "ja",
    "zh",
    "zh-TW",
    "ar",
    "ko",
    "hi",
    "it",
    "nl",
    "he",
)

NEW_I18N_KEYS = (
    "board.archive_conflict",
    "board.archive_guard_mod",
    "board.archive_guard_paused",
    "board.archive_guard_unread",
    "board.archive_guardrails_blocked",
    "board.archive_leader_force_label",
    "board.archive_leader_force_summary",
    "board.archive_pinned_summary",
    "settings.runtime_allocate_ports_label",
    "settings.runtime_ambient_ttl_label",
    "settings.runtime_conflict",
    "settings.runtime_invalid",
    "settings.runtime_max_race_slots_label",
    "settings.runtime_port_span_label",
    "settings.runtime_port_start_label",
    "settings.runtime_propagation_hint",
    "settings.runtime_readonly_hint",
    "settings.runtime_save_btn",
    "settings.runtime_save_failed",
    "settings.runtime_saved_toast",
    "settings.runtime_subtitle",
    "settings.runtime_title",
)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_TRUSTED_RUNTIME", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_config._REPO_CONFIG_CACHE.clear()
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    streams.clear_caches()
    return fake_home


def _make_repo(
    tmp_path: Path,
    name: str,
    *,
    config: dict[str, Any] | None = None,
    multi_user: bool = False,
    local_handle: str = "alice",
    local_role: str = "leader",
    init_git: bool = False,
) -> Path:
    repo = tmp_path / name
    (repo / ".cns-board").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    if config is not None:
        cfg = dict(config)
    elif multi_user:
        cfg = {
            "repo_id": name,
            "site": {"title": name},
            "team": {
                "mode": "multi_user",
                "leader": "alice",
                "members": [
                    {"uid": "u-alice", "handle": "alice", "role": "leader"},
                    {"uid": "u-bob", "handle": "bob", "role": "contributor"},
                ],
            },
        }
    else:
        cfg = {"repo_id": name, "site": {"title": name}}
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    if multi_user:
        uid = "u-alice" if local_handle == "alice" else "u-bob"
        (repo / ".cns-local" / "identity.json").write_text(
            json.dumps(
                {
                    "uid": uid,
                    "handle": local_handle,
                    "display_name": local_handle.title(),
                    "role": local_role,
                }
            ),
            encoding="utf-8",
        )
    if init_git:
        subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True, capture_output=True)
        (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    return repo


def _create_epic(repo: Path, epic_id: str, *, private_epic_md: bool = False) -> Path:
    ep_dir = repo / "specs" / epic_id
    (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    fm = ["---", f"epic: {epic_id}", f"title: {epic_id}", "status: active"]
    if private_epic_md:
        fm.append("private: true")
    fm.append("---")
    (ep_dir / "_cns" / "EPIC.md").write_text("\n".join(fm) + f"\n\n# {epic_id}\n", encoding="utf-8")
    (ep_dir / "_cns" / "STATE.md").write_text("# State\n", encoding="utf-8")
    (ep_dir / "_cns" / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    return ep_dir


def _make_unbound_server(
    repo: Path | list[Path],
    monkeypatch: pytest.MonkeyPatch,
    *,
    writable: bool = True,
    exclude_private: bool = False,
) -> Any:
    def _fake_bind(self: Any) -> None:
        self.server_address = ("127.0.0.1", 8765)

    monkeypatch.setattr(socketserver.TCPServer, "server_bind", _fake_bind)
    monkeypatch.setattr(socketserver.TCPServer, "server_activate", lambda self: None)
    monkeypatch.setattr(http.server.BaseHTTPRequestHandler, "log_message", lambda self, *args: None)
    if isinstance(repo, list):
        srv = cns_site.create_live_server(
            repo[0],
            repos=repo,
            port=8765,
            writable=writable,
            exclude_private=exclude_private,
            epic_mod=epic_mod,
        )
    else:
        srv = cns_site.create_live_server(
            repo,
            port=8765,
            writable=writable,
            exclude_private=exclude_private,
            epic_mod=epic_mod,
        )
    srv.server_close = lambda: None  # type: ignore[method-assign]
    return srv


def _dispatch(
    server: Any,
    method: str,
    path: str,
    *,
    body_json: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    csrf: bool = False,
) -> tuple[int, Any, dict[str, str]]:
    port = server.server_address[1]
    req_hdrs = {"Host": f"127.0.0.1:{port}"}
    body_bytes = b""
    if body_json is not None:
        body_bytes = json.dumps(body_json).encode("utf-8")
        req_hdrs["Content-Type"] = "application/json"
        req_hdrs["Content-Length"] = str(len(body_bytes))
    if csrf:
        req_hdrs["X-SwarmCNS-CSRF"] = server.cns_csrf_token
    if headers:
        req_hdrs.update(headers)

    class _FakeSocket:
        def __init__(self, req_bytes: bytes) -> None:
            self._in = io.BytesIO(req_bytes)
            self._out = io.BytesIO()

        def makefile(self, mode: str, *args: object, **kwargs: object):
            return self._in if "r" in mode else self._out

        def sendall(self, data: bytes) -> None:
            self._out.write(data)

        def close(self) -> None:
            return None

    req_lines = [f"{method} {path} HTTP/1.1"]
    req_lines.extend(f"{k}: {v}" for k, v in req_hdrs.items())
    req_lines.append("")
    raw_req = ("\r\n".join(req_lines) + "\r\n").encode("utf-8") + body_bytes
    sock = _FakeSocket(raw_req)
    server.RequestHandlerClass(sock, ("127.0.0.1", 50000), server)
    resp_raw = sock._out.getvalue()

    class _FakeRespSock:
        def __init__(self, data: bytes) -> None:
            self._bio = io.BytesIO(data)

        def makefile(self, mode: str, *args: object, **kwargs: object):
            return self._bio

    resp = http.client.HTTPResponse(_FakeRespSock(resp_raw))  # type: ignore[arg-type]
    resp.begin()
    raw_body = resp.read()
    resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    ctype = resp_hdrs.get("content-type", "")
    payload: Any = json.loads(raw_body.decode("utf-8")) if "application/json" in ctype else raw_body.decode("utf-8", errors="replace")
    return resp.status, payload, resp_hdrs


def _create_conflict(repo: Path, path_str: str) -> str:
    cns_ambient.heartbeat_ambient_session(repo, session_id="s1", agent="agent-a", paths=[path_str])
    cns_ambient.heartbeat_ambient_session(repo, session_id="s2", agent="agent-b", paths=[path_str])
    cns_ambient.acquire_ambient_lease(repo, session_id="s1", agent="agent-a", paths=[path_str])
    lease_b = cns_ambient.acquire_ambient_lease(repo, session_id="s2", agent="agent-b", paths=[path_str])
    cid = lease_b["conflict_id"]
    cns_ambient.escalate_ambient_conflict(
        repo,
        conflict_id=cid,
        session_id="s1",
        agent="agent-a",
        question="Who goes first?",
        options=["s1", "s2"],
    )
    return cid


def test_p0_ambient_resolve_actor_and_scope_visibility(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Solo mode: spoofed answered_by is ignored; narrowed viewer cannot resolve private conflict.
    repo = _make_repo(tmp_path, "amb_solo")
    priv_cid = _create_conflict(repo, "internal/private/secret.py")
    pub_cid = _create_conflict(repo, "src/public.py")
    srv = _make_unbound_server(repo, monkeypatch, writable=True, exclude_private=False)
    try:
        st_bad_scope, _, _ = _dispatch(
            srv,
            "POST",
            "/api/ambient/resolve",
            body_json={"conflict_id": pub_cid, "answer": "s1"},
            headers={"X-CNS-Scopes": "bogus_scope"},
            csrf=True,
        )
        assert st_bad_scope == 400

        st_priv, body_priv, hdrs_priv = _dispatch(
            srv,
            "POST",
            "/api/ambient/resolve",
            body_json={"conflict_id": priv_cid, "answer": "leak", "create_decision": True},
            headers={"X-CNS-Scopes": "public"},
            csrf=True,
        )
        assert st_priv == 403
        assert body_priv["error"] == "forbidden"
        assert "x-cns-scopes" in hdrs_priv.get("vary", "").lower()
        assert cns_ambient.is_conflict_visible_to_scope(repo, priv_cid, exclude_private=True) is False
        st_after = cns_ambient.get_ambient_status(repo, exclude_private=False)
        priv_rec = next(c for c in st_after["conflicts"] if c["conflict_id"] == priv_cid)
        assert priv_rec["status"] == "escalated"
        assert not priv_rec.get("decision_id")

        st_pub, body_pub, _ = _dispatch(
            srv,
            "POST",
            "/api/ambient/resolve",
            body_json={"conflict_id": pub_cid, "answer": "s1 first", "answered_by": "mallory"},
            headers={"X-CNS-Scopes": "public"},
            csrf=True,
        )
        assert st_pub == 200
        assert body_pub["status"] == "resolved"
        pub_after = cns_ambient.get_ambient_status(repo, exclude_private=False)
        pub_rec = next(c for c in pub_after["conflicts"] if c["conflict_id"] == pub_cid)
        assert pub_rec["answered_by"] != "mallory"
    finally:
        srv.server_close()

    # Multi-user mode: mismatched answered_by is rejected with 403 LocalActorError.
    mu_repo = _make_repo(tmp_path, "amb_mu", multi_user=True, local_handle="bob", local_role="contributor")
    mu_cid = _create_conflict(mu_repo, "src/mu.py")
    mu_srv = _make_unbound_server(mu_repo, monkeypatch, writable=True, exclude_private=False)
    try:
        st_spoof, body_spoof, _ = _dispatch(
            mu_srv,
            "POST",
            "/api/ambient/resolve",
            body_json={"conflict_id": mu_cid, "answer": "go", "answered_by": "alice"},
            csrf=True,
        )
        assert st_spoof == 403
        assert body_spoof.get("error")
    finally:
        mu_srv.server_close()


def test_p0_archive_board_rbac_cas_and_force(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mu_repo = _make_repo(tmp_path, "arc_mu", multi_user=True, local_handle="bob", local_role="contributor")
    m1 = cns_board.post_message(mu_repo, from_agent="agent-a", message="first message")
    cns_board.pause_board(mu_repo, message="hold", by="alice", post_broadcast=False)

    # Direct backend RBAC rejects contributor even with force=True.
    with pytest.raises(cns_board.BoardPolicyError, match="Only team leader"):
        cns_board.archive_board(mu_repo, archived_by="bob", force=True)

    bob_srv = _make_unbound_server(mu_repo, monkeypatch, writable=True)
    try:
        st_bob, body_bob, _ = _dispatch(
            bob_srv,
            "POST",
            "/api/board/archive",
            body_json={"confirm": True, "force": True, "reason": "try wipe"},
            csrf=True,
        )
        assert st_bob == 403
        assert body_bob["error"] == "forbidden"
    finally:
        bob_srv.server_close()

    # Switch local identity to leader alice and verify CAS guard + force.
    (mu_repo / ".cns-local" / "identity.json").write_text(
        json.dumps({"uid": "u-alice", "handle": "alice", "display_name": "Alice", "role": "leader"}),
        encoding="utf-8",
    )
    alice_srv = _make_unbound_server(mu_repo, monkeypatch, writable=True)
    try:
        st_cas, body_cas, _ = _dispatch(
            alice_srv,
            "POST",
            "/api/board/archive",
            body_json={"confirm": True, "force": True, "expected_last_msg_id": "MSG-STALE"},
            csrf=True,
        )
        assert st_cas == 409
        assert body_cas["error"] == "archive_conflict"
        # Live message preserved after CAS conflict.
        assert len(cns_board.collect_board_snapshot(mu_repo)["messages"]) == 1

        st_ok, body_ok, hdrs_ok = _dispatch(
            alice_srv,
            "POST",
            "/api/board/archive",
            body_json={"confirm": True, "force": True, "expected_last_msg_id": m1["id"]},
            csrf=True,
        )
        assert st_ok == 200
        assert body_ok["ok"] is True
        assert body_ok["archived_messages"] == 1
        assert "x-cns-scopes" in hdrs_ok.get("vary", "").lower()
    finally:
        alice_srv.server_close()


def test_p0_kill_switch_clear_enforces_leader_rbac_without_unpause(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mu_repo = _make_repo(tmp_path, "ks_mu", multi_user=True, local_handle="bob", local_role="contributor")
    cns_board.trigger_kill_switch(mu_repo, actor="alice", reason="stop", terminate_processes=False)

    # Backend clear_kill_switch enforces leader RBAC even when unpause_board=False.
    with pytest.raises(cns_board.BoardPolicyError, match="Only team leader"):
        cns_board.clear_kill_switch(mu_repo, actor="bob", reason="bypass", unpause_board=False)

    bob_srv = _make_unbound_server(mu_repo, monkeypatch, writable=True)
    try:
        st_bob, body_bob, _ = _dispatch(
            bob_srv,
            "POST",
            "/api/autopilot/kill-switch",
            body_json={"action": "clear", "reason": "bypass"},
            csrf=True,
        )
        assert st_bob == 403
        assert body_bob["error"] == "leader_required"
        assert cns_board.get_kill_switch_state(mu_repo)["active"] is True
    finally:
        bob_srv.server_close()

    # Leader can clear kill-switch.
    (mu_repo / ".cns-local" / "identity.json").write_text(
        json.dumps({"uid": "u-alice", "handle": "alice", "display_name": "Alice", "role": "leader"}),
        encoding="utf-8",
    )
    alice_srv = _make_unbound_server(mu_repo, monkeypatch, writable=True)
    try:
        st_alice, body_alice, _ = _dispatch(
            alice_srv,
            "POST",
            "/api/autopilot/kill-switch",
            body_json={"action": "clear", "reason": "resolved"},
            csrf=True,
        )
        assert st_alice == 200
        assert body_alice["ok"] is True
        assert cns_board.get_kill_switch_state(mu_repo)["active"] is False
    finally:
        alice_srv.server_close()


def test_p1_viewer_narrowing_on_board_post_pinned_snapshot_and_worktrees(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _make_repo(tmp_path, "priv_narrow", init_git=True)
    _create_epic(repo, "EPIC_001_PUB", private_epic_md=False)
    _create_epic(repo, "EPIC_002_PRV", private_epic_md=True)

    m_pub_pin = cns_board.post_message(
        repo, from_agent="pub-agent", message="public directive", epic="EPIC_001_PUB", kind="directive"
    )
    m_priv_pin = cns_board.post_message(
        repo, from_agent="priv-agent", message="SECRET_PRIV_MSG", epic="EPIC_002_PRV", kind="directive"
    )

    full_snap = cns_board.collect_board_snapshot(repo)
    assert full_snap["max_board_messages"] == cns_board.MAX_BOARD_MESSAGES
    assert full_snap["pinned_critical_count"] == 2
    assert m_pub_pin["id"] in full_snap["pinned_message_ids"]
    assert m_priv_pin["id"] in full_snap["pinned_message_ids"]
    assert full_snap["last_msg_id"] == m_priv_pin["id"]

    srv = _make_unbound_server(repo, monkeypatch, writable=True, exclude_private=False)
    try:
        st_post, body_post, hdrs_post = _dispatch(
            srv,
            "POST",
            "/api/board/post",
            body_json={"from_agent": "pub-agent", "message": "hello public", "epic": "EPIC_001_PUB"},
            headers={"X-CNS-Scopes": "public"},
            csrf=True,
        )
        assert st_post == 200
        assert "x-cns-scopes" in hdrs_post.get("vary", "").lower()
        b = body_post["board"]
        assert all("SECRET_PRIV_MSG" not in str(m.get("message", "")) for m in b["messages"])
        assert m_priv_pin["id"] not in b["pinned_message_ids"]
        assert m_pub_pin["id"] in b["pinned_message_ids"]
        assert b["pinned_critical_count"] == len(b["pinned_message_ids"])
        assert b["last_msg_id"] != m_priv_pin["id"]
        # Direct redaction check on the 2-message snapshot (1 public pinned, 1 private pinned).
        red_snap = streams.redact_board_snapshot_for_private(
            repo, full_snap, viewer=cns_storage.ViewerContext(viewer_id="test-pub", visible=frozenset({"public"}))
        )
        assert red_snap["pinned_critical_count"] == 1
        assert red_snap["pinned_message_ids"] == [m_pub_pin["id"]]
        assert red_snap["last_msg_id"] == m_pub_pin["id"]

        st_wt, body_wt, hdrs_wt = _dispatch(
            srv,
            "GET",
            "/api/worktrees",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_wt == 200
        assert "x-cns-scopes" in hdrs_wt.get("vary", "").lower()
        assert body_wt["exclude_private"] is True

        st_gc, body_gc, hdrs_gc = _dispatch(
            srv,
            "POST",
            "/api/worktrees/gc",
            body_json={"confirm": False},
            headers={"X-CNS-Scopes": "public"},
            csrf=True,
        )
        assert st_gc == 200
        assert body_gc["dry_run"] is True
        assert "x-cns-scopes" in hdrs_gc.get("vary", "").lower()
    finally:
        srv.server_close()


def test_p1_settings_repo_param_scope_separation_rbac_cas_and_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_a = _make_repo(tmp_path, "repo_a", config={"repo_id": "repo_a", "worktrees": {"port_start": 4200}})
    repo_b = _make_repo(tmp_path, "repo_b", config={"repo_id": "repo_b", "worktrees": {"port_start": 5300}})
    srv = _make_unbound_server([repo_a, repo_b], monkeypatch, writable=True)
    try:
        st_b, data_b, _ = _dispatch(srv, "GET", "/api/settings?repo=repo_b")
        assert st_b == 200
        assert data_b["worktrees"]["port_start"] == 5300
        assert data_b["ambient"]["resolved_conflict_ttl_hours"] == 24.0
        assert len(data_b["repo_config_sha256"]) == 64

        st_unk, _, _ = _dispatch(srv, "GET", "/api/settings?repo=no_such_repo")
        assert st_unk == 404

        # Global scope rejects repo-config keys without mutating repo YAML.
        st_mix, data_mix, _ = _dispatch(
            srv,
            "POST",
            "/api/settings",
            body_json={"scope": "global", "worktrees": {"allocate_ports": True}},
            csrf=True,
        )
        assert st_mix == 400
        assert data_mix["error"] == "scope_mismatch"

        # Validation rejects out-of-range worktrees and ambient TTL.
        st_bad_wt, data_bad_wt, _ = _dispatch(
            srv,
            "POST",
            "/api/settings",
            body_json={"scope": "repo", "worktrees": {"max_race_slots": 99}},
            csrf=True,
        )
        assert st_bad_wt == 400
        assert data_bad_wt["error"] == "invalid_worktrees_settings"

        st_bad_amb, data_bad_amb, _ = _dispatch(
            srv,
            "POST",
            "/api/settings",
            body_json={"scope": "repo", "ambient": {"resolved_conflict_ttl_hours": -5}},
            csrf=True,
        )
        assert st_bad_amb == 400
        assert data_bad_amb["error"] == "invalid_ambient_settings"

        # Stale expected_sha256 returns 409 settings_conflict.
        repo_b_csrf = {"X-SwarmCNS-CSRF": srv.cns_repo_csrf_tokens["repo_b"]}
        st_stale, data_stale, _ = _dispatch(
            srv,
            "POST",
            "/api/settings?repo=repo_b",
            body_json={
                "scope": "repo",
                "expected_sha256": "0" * 64,
                "worktrees": {"allocate_ports": True},
            },
            headers=repo_b_csrf,
        )
        assert st_stale == 409
        assert data_stale["error"] == "settings_conflict"

        # Populate caches, then save valid worktrees + ambient and verify caches cleared.
        cns_config._CONFIG = {"stale": True}
        cns_config._REPO_CONFIG_CACHE[("dummy", 0, 0)] = {"stale": True}
        st_ok, data_ok, _ = _dispatch(
            srv,
            "POST",
            "/api/settings?repo=repo_b",
            body_json={
                "scope": "repo",
                "expected_sha256": data_b["repo_config_sha256"],
                "worktrees": {"allocate_ports": True, "port_start": 6100, "port_span": 20, "max_race_slots": 12},
                "ambient": {"resolved_conflict_ttl_hours": 48.0},
            },
            headers=repo_b_csrf,
        )
        assert st_ok == 200
        assert cns_config._CONFIG is None
        assert not cns_config._REPO_CONFIG_CACHE
        saved = data_ok["settings"]
        assert saved["worktrees"] == {
            "allocate_ports": True,
            "port_start": 6100,
            "port_span": 20,
            "max_race_slots": 12,
        }
        assert saved["ambient"]["resolved_conflict_ttl_hours"] == 48.0
    finally:
        srv.server_close()

    # Multi-user contributor cannot modify repo settings.
    mu_repo = _make_repo(tmp_path, "set_mu", multi_user=True, local_handle="bob", local_role="contributor")
    mu_srv = _make_unbound_server(mu_repo, monkeypatch, writable=True)
    try:
        st_mu, data_mu, _ = _dispatch(
            mu_srv,
            "POST",
            "/api/settings",
            body_json={"scope": "repo", "ambient": {"resolved_conflict_ttl_hours": 12}},
            csrf=True,
        )
        assert st_mu == 403
        assert data_mu["error"] == "leader_required"
    finally:
        mu_srv.server_close()


def test_14_locale_parity_and_app_js_wiring() -> None:
    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    for key in NEW_I18N_KEYS:
        assert key in en_cat, f"Missing {key} in en.json"
    for code in EXPECTED_LOCALES:
        cat = json.loads((I18N_DIR / f"{code}.json").read_text(encoding="utf-8"))
        for key in NEW_I18N_KEYS:
            assert key in cat and isinstance(cat[key], str) and cat[key].strip(), f"Missing/empty {key} in {code}.json"
            if code != "en":
                assert cat[key] != en_cat[key], f"Untranslated {key} in {code}.json"

    zh_cat = json.loads((I18N_DIR / "zh.json").read_text(encoding="utf-8"))
    zh_tw_cat = json.loads((I18N_DIR / "zh-TW.json").read_text(encoding="utf-8"))
    for key in NEW_I18N_KEYS:
        assert zh_cat[key] != zh_tw_cat[key], f"zh and zh-TW identical for {key}"

    app_js = (FRAMEWORK / "site_assets" / "app.js").read_text(encoding="utf-8")
    for marker in (
        "renderRuntimeScaleSettingsSection",
        "saveRuntimeScaleSettingsRequest",
        "settingsRuntimeScaleMount",
        "expected_last_msg_id",
        "boardArchivePinnedSummary",
        "boardArchiveGuardrailBanner",
        "boardArchiveForceDetails",
    ):
        assert marker in app_js

    proc = subprocess.run(
        ["node", "--check", str(FRAMEWORK / "site_assets" / "app.js")],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"app.js syntax error:\n{proc.stderr}"


def test_wave4a_ambient_priv06_and_mcp_bypass_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Wave 4a P0 #1: private paths and private epics are completely omitted from ambient status/radar and blocked on MCP resolve."""
    repo = _make_repo(tmp_path, "amb_w4a")
    priv_epic = repo / "specs" / "EPIC_002_PRV"
    (priv_epic / "_cns" / "work").mkdir(parents=True)
    (priv_epic / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_002_PRV\ntitle: Secret Epic\nprivate: true\nstatus: active\n---\n\n# Secret\n",
        encoding="utf-8",
    )
    (priv_epic / "_cns" / "work" / "S1-99.md").write_text(
        "---\nid: S1-99\ntitle: Secret Task\nstatus: todo\nstage: S1\n---\n\n# Secret Task\n",
        encoding="utf-8",
    )

    pub_cid = _create_conflict(repo, "src/public_file.py")
    priv_path_cid = _create_conflict(repo, "internal/private/secret_plan.md")
    priv_epic_cid = _create_conflict(repo, "specs/EPIC_002_PRV/_cns/work/S1-99.md")

    # Scope visibility checks
    assert cns_ambient.is_conflict_visible_to_scope(repo, pub_cid, exclude_private=True) is True
    assert cns_ambient.is_conflict_visible_to_scope(repo, priv_path_cid, exclude_private=True) is False
    assert cns_ambient.is_conflict_visible_to_scope(repo, priv_epic_cid, exclude_private=True) is False

    # get_ambient_status(exclude_private=True) completely omits invisible conflicts & radar text
    st_pub = cns_ambient.get_ambient_status(repo, exclude_private=True)
    visible_ids = {c["conflict_id"] for c in st_pub["conflicts"]}
    assert pub_cid in visible_ids
    assert priv_path_cid not in visible_ids
    assert priv_epic_cid not in visible_ids
    blob = json.dumps(st_pub)
    assert "secret_plan" not in blob
    assert "EPIC_002_PRV" not in blob
    assert priv_path_cid not in st_pub["radar"]
    assert priv_epic_cid not in st_pub["radar"]

    # HTTP GET /api/ambient/status and POST /api/ambient/resolve enforce private-epic scope
    srv = _make_unbound_server(repo, monkeypatch, writable=True, exclude_private=False)
    try:
        st_http, body_http, _ = _dispatch(
            srv,
            "GET",
            "/api/ambient/status",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_http == 200
        http_ids = {c["conflict_id"] for c in body_http["conflicts"]}
        assert http_ids == {pub_cid}
        assert "EPIC_002_PRV" not in json.dumps(body_http)

        st_res, body_res, _ = _dispatch(
            srv,
            "POST",
            "/api/ambient/resolve",
            body_json={"conflict_id": priv_epic_cid, "answer": "bypass"},
            headers={"X-CNS-Scopes": "public"},
            csrf=True,
        )
        assert st_res == 403
        assert body_res["error"] == "forbidden"
    finally:
        srv.server_close()

    # Sibling MCP _tool_ambient_conflict_resolve enforces scope visibility BEFORE mutation
    import cns_mcp

    mcp_srv = cns_mcp.EosMcpServer(repo, profile="cos")
    with pytest.raises(cns_board.BoardPolicyError, match="outside your viewer scope"):
        cns_mcp._tool_ambient_conflict_resolve(
            mcp_srv,
            {"conflict_id": priv_epic_cid, "answer": "mcp leak", "exclude_private": True},
        )
    with pytest.raises(cns_board.BoardPolicyError, match="outside your viewer scope"):
        cns_mcp._tool_ambient_conflict_resolve(
            mcp_srv,
            {"conflict_id": priv_path_cid, "answer": "mcp leak", "exclude_private": True},
        )
    # Verify neither private conflict was resolved on disk
    st_full = cns_ambient.get_ambient_status(repo, exclude_private=False)
    for cid in (priv_epic_cid, priv_path_cid):
        rec = next(c for c in st_full["conflicts"] if c["conflict_id"] == cid)
        assert rec["status"] == "escalated"

    # Multi-user MCP actor validation rejects spoofed answered_by
    mu_repo = _make_repo(tmp_path, "amb_mcp_mu", multi_user=True, local_handle="bob", local_role="contributor")
    mu_cid = _create_conflict(mu_repo, "src/mu_mcp.py")
    mu_mcp = cns_mcp.EosMcpServer(mu_repo, profile="cos")
    with pytest.raises(cns_board.BoardPolicyError, match="does not match local identity"):
        cns_mcp._tool_ambient_conflict_resolve(
            mu_mcp,
            {"conflict_id": mu_cid, "answer": "spoof", "answered_by": "alice"},
        )
    mu_st = cns_ambient.get_ambient_status(mu_repo, exclude_private=False)
    assert next(c for c in mu_st["conflicts"] if c["conflict_id"] == mu_cid)["status"] == "escalated"


def test_wave4a_narrowed_viewer_archive_gc_and_cas_privacy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wave 4a P0 #2: narrowed viewers get 403 on repo-wide archive/gc confirm=true, and 409 omits cur_last_id."""
    repo = _make_repo(tmp_path, "arc_priv_w4a")
    m1 = cns_board.post_message(repo, from_agent="agent-a", message="public msg")
    priv_dir = repo / "specs" / "EPIC_002_PRV" / "_cns" / "work"
    priv_dir.mkdir(parents=True)
    (repo / "specs" / "EPIC_002_PRV" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_002_PRV\ntitle: Secret\nprivate: true\nstatus: active\n---\n",
        encoding="utf-8",
    )
    m2 = cns_board.post_message(
        repo,
        from_agent="agent-a",
        epic="EPIC_002_PRV",
        message="private secret board entry",
    )
    srv = _make_unbound_server(repo, monkeypatch, writable=True, exclude_private=False)
    try:
        # Narrowed viewer cannot archive repo-wide board
        st_arc, body_arc, _ = _dispatch(
            srv,
            "POST",
            "/api/board/archive",
            body_json={"confirm": True, "force": True, "expected_last_msg_id": m1["id"]},
            headers={"X-CNS-Scopes": "public"},
            csrf=True,
        )
        assert st_arc == 403
        assert body_arc["error"] == "forbidden_scope"
        assert len(cns_board.collect_board_snapshot(repo)["messages"]) == 2

        # Narrowed viewer cannot run destructive worktrees gc (confirm=true)
        st_gc, body_gc, _ = _dispatch(
            srv,
            "POST",
            "/api/worktrees/gc",
            body_json={"confirm": True},
            headers={"X-CNS-Scopes": "public"},
            csrf=True,
        )
        assert st_gc == 403
        assert body_gc["error"] == "forbidden_scope"

        # Full viewer 409 archive_conflict must NOT echo raw cur_last_id (m2["id"])
        st_cas, body_cas, _ = _dispatch(
            srv,
            "POST",
            "/api/board/archive",
            body_json={"confirm": True, "force": True, "expected_last_msg_id": m1["id"]},
            csrf=True,
        )
        assert st_cas == 409
        assert body_cas["error"] == "archive_conflict"
        assert m2["id"] not in body_cas["message"]
        assert "current=" not in body_cas["message"]
    finally:
        srv.server_close()


def test_wave4a_settings_cas_wired_on_all_repo_savers() -> None:
    """Wave 4a P2 #10: sibling repo-config savers pass expected_sha256 and openSettingsModal fetches enriched settings."""
    app_js = (FRAMEWORK / "site_assets" / "app.js").read_text(encoding="utf-8")
    for fn_name in (
        "function savePreflightSettingsRequest",
        "function saveFinopsBillingModeRequest",
        "function saveFinopsAutoIngestSettingsRequest",
    ):
        idx = app_js.index(fn_name)
        chunk = app_js[idx : idx + 1400]
        assert "payload.expected_sha256 = state.chatSettings.repo_config_sha256" in chunk, (
            f"{fn_name} must pass expected_sha256 CAS guard"
        )
    om_idx = app_js.index("async function openSettingsModal()")
    om_chunk = app_js[om_idx : om_idx + 900]
    assert 'typeof state.chatSettings.repo_config_sha256 !== "string"' in om_chunk
