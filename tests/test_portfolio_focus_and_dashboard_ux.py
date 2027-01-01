"""Backend tests for DEC-05-01: portfolio discovery, <200ms overview SWR, focus-ide, and Recap UX v2."""

from __future__ import annotations

import http.client
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_extensions  # noqa: E402
import cns_recap  # noqa: E402
import cns_selforg  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_repo(repo: Path, *, posture: str = "private_team", discoverable: bool | None = None, legacy_eos: bool = False) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n.cns-board/\n.eos-board/\n", encoding="utf-8")
    cfg_dir = repo / ("eos" if legacy_eos else "cns")
    cfg_dir.mkdir(exist_ok=True)
    cfg_lines = [
        "schema_version: 1",
        "privacy:",
        f"  repo_posture: {posture}",
    ]
    if discoverable is not None:
        cfg_lines.extend(["portfolio:", f"  discoverable: {'true' if discoverable else 'false'}"])
    cfg_name = "eos_repo_config.yaml" if legacy_eos else "cns_repo_config.yaml"
    (cfg_dir / cfg_name).write_text("\n".join(cfg_lines) + "\n", encoding="utf-8")
    return repo


def _add_epic(repo: Path, epic_id: str, title: str, *, private: bool = False, status: str = "active") -> Path:
    base = repo / ".cns-local" / "private" if private else repo / "specs"
    ep_dir = base / epic_id
    epic_mod.init_epic(ep_dir, epic_id, title, light=True, scope=f"Scope for {title}")
    ep_md = ep_dir / "_cns" / "EPIC.md"
    txt = ep_md.read_text(encoding="utf-8")
    parts = txt.split("---", 2)
    if len(parts) == 3:
        extra = f"\nstatus: {status}\n"
        if private:
            extra += "visibility: local_private\nscope_id: local_private\nprivate: true\n"
        else:
            extra += "visibility: public\nscope_id: public\n"
        ep_md.write_text(f"---{parts[1]}{extra}---{parts[2]}", encoding="utf-8")
    return ep_dir


def _http_req(
    srv: Any,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    client_ip: str = "127.0.0.1",
) -> tuple[int, dict[str, str], bytes]:
    port = int(srv.server_address[1])
    payload = json.dumps(body).encode("utf-8") if body is not None else b""
    hdr_lines = [f"Host: 127.0.0.1:{port}", "Connection: close"]
    req_hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    if body is not None:
        req_hdrs.setdefault("content-type", "application/json")
        req_hdrs["content-length"] = str(len(payload))
    for k, v in req_hdrs.items():
        hdr_lines.append(f"{k}: {v}")
    raw = (f"{method} {path} HTTP/1.1\r\n" + "\r\n".join(hdr_lines) + "\r\n\r\n").encode("utf-8") + payload

    class _FakeSock:
        def __init__(self, data: bytes) -> None:
            self._rfile = io.BytesIO(data)
            self._wfile = io.BytesIO()

        def makefile(self, mode: str, *args: Any, **kwargs: Any):
            return self._rfile if "r" in mode else self._wfile

        def sendall(self, b: bytes) -> None:
            self._wfile.write(b)

        def close(self) -> None:
            pass

    sock = _FakeSock(raw)
    srv.RequestHandlerClass(sock, (client_ip, 54321), srv)
    resp_raw = sock._wfile.getvalue()

    class _FakeRespSock:
        def __init__(self, data: bytes) -> None:
            self._bio = io.BytesIO(data)

        def makefile(self, mode: str, *args: Any, **kwargs: Any):
            return self._bio

    resp = http.client.HTTPResponse(_FakeRespSock(resp_raw))  # type: ignore[arg-type]
    resp.begin()
    data = resp.read()
    resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    status = resp.status
    resp.close()
    return status, resp_hdrs, data


def _start_server(repo: Path, *, writable: bool = True, repos: list[Path] | None = None, exclude_private: bool = False):
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        writable=writable,
        repos=repos,
        exclude_private=exclude_private,
        cache_ttl_seconds=5.0,
        epic_mod=epic_mod,
    )
    return srv


# ---------------------------------------------------------------------------
# 1. Portfolio auto-discovery, temp exclusion & passive sensing
# ---------------------------------------------------------------------------


def test_disposable_temp_repo_path_rejection() -> None:
    assert cns_selforg.is_disposable_temp_repo_path("/tmp/demo-repo") is True
    assert cns_selforg.is_disposable_temp_repo_path("/private/tmp/demo-repo") is True
    assert cns_selforg.is_disposable_temp_repo_path("/var/folders/ab/cd/T/xyz") is True
    assert cns_selforg.is_disposable_temp_repo_path("/home/user/pytest-of-alice/test0/repo") is True
    assert cns_selforg.is_disposable_temp_repo_path("/home/user/projects/scratch/demo") is True
    assert cns_selforg.is_disposable_temp_repo_path("/Users/example/projects/my-app") is False


def test_auto_register_metadata_opt_out_and_temp_guard(tmp_path: Path) -> None:
    ghome = tmp_path / "cns_home"
    ghome.mkdir()
    opt_out_repo = _init_repo(tmp_path / "hidden-repo", discoverable=False)
    res_opt = cns_selforg.auto_register_repo(opt_out_repo, global_home=ghome)
    assert res_opt["ok"] is True
    assert res_opt["skipped"] is True
    assert res_opt["reason"] == "portfolio_discoverable_false"

    norm_repo = _init_repo(tmp_path / "alpha-repo")
    res_tmp = cns_selforg.auto_register_repo(norm_repo, global_home=ghome, allow_temp=False)
    assert res_tmp["ok"] is True
    assert res_tmp["skipped"] is True
    assert res_tmp["reason"] == "disposable_temp_path"

    res_ok = cns_selforg.auto_register_repo(
        norm_repo,
        global_home=ghome,
        allow_temp=True,
        ide_client="Antigravity",
        chat_title="Build Portfolio Discovery",
        session_id="sess-alpha-01",
        workstream="EPIC_081_DEC",
    )
    assert res_ok["ok"] is True
    assert res_ok["skipped"] is False
    ent = res_ok["entry"]
    assert ent["ide_client"] == "Antigravity"
    assert ent["chat_title"] == "Build Portfolio Discovery"
    assert ent["session_id"] == "sess-alpha-01"
    assert ent["workstream"] == "EPIC_081_DEC"
    assert ent["group"] in ("active", "dormant")


def test_scan_portfolio_repos_prunes_and_groups(tmp_path: Path) -> None:
    ws_root = tmp_path / "workspace"
    ws_root.mkdir()
    active_repo = _init_repo(ws_root / "active-app")
    (active_repo / ".cns-board").mkdir(exist_ok=True)
    (active_repo / ".cns-board" / "messages.jsonl").write_text('{"id":"m1"}\n', encoding="utf-8")

    dormant_repo = _init_repo(ws_root / "legacy-research", legacy_eos=True)
    old_ep = dormant_repo / "specs" / "EPIC_001_OLD" / "_cns"
    old_ep.mkdir(parents=True)
    st_file = old_ep / "STATE.md"
    st_file.write_text("# Old\n", encoding="utf-8")
    old_ts = time.time() - 60 * 86400.0
    os.utime(st_file, (old_ts, old_ts))

    _init_repo(ws_root / "opt-out-app", discoverable=False)
    # Heavy skip directory MUST be pruned
    skipped_parent = ws_root / "node_modules"
    _init_repo(skipped_parent / "should-not-find")

    scan = cns_selforg.scan_portfolio_repos(ws_root, max_depth=3, allow_temp=True)
    assert scan["ok"] is True
    slugs = {r["slug"] for r in scan["repos"]}
    assert "active-app" in slugs
    assert "legacy-research" in slugs
    assert "opt-out-app" not in slugs
    assert "should-not-find" not in slugs
    assert scan["skipped_opt_out"] == 1
    assert any(r["slug"] == "active-app" for r in scan["active"])
    assert any(r["slug"] == "legacy-research" and r["legacy_eos"] is True for r in scan["dormant"])


def test_passive_version_and_controller_hub_readers(tmp_path: Path) -> None:
    ghome = tmp_path / "cns_home"
    ghome.mkdir()
    # Missing files return clean unavailable state
    assert cns_selforg.read_latest_installed_version(ghome, current_version="2.20.0")["available"] is False
    assert cns_selforg.read_controller_hub_pointer(ghome)["available"] is False

    ver_file = ghome / cns_selforg.LATEST_INSTALLED_VERSION_FILENAME
    ver_file.write_text(json.dumps({"version": "2.21.3", "installed_at": "2027-01-01T00:00:00Z"}), encoding="utf-8")
    os.chmod(ver_file, 0o600)
    ver = cns_selforg.read_latest_installed_version(ghome, current_version="2.20.9")
    assert ver["available"] is True
    assert ver["latest_version"] == "2.21.3"
    assert ver["upgrade_available"] is True

    ver_same = cns_selforg.read_latest_installed_version(ghome, current_version="2.21.3")
    assert ver_same["upgrade_available"] is False

    hub_file = ghome / cns_selforg.CONTROLLER_HUB_FILENAME
    hub_file.write_text(json.dumps({"name": "Local Hub", "url": "http://127.0.0.1:9999", "status": "online"}), encoding="utf-8")
    os.chmod(hub_file, 0o600)
    hub = cns_selforg.read_controller_hub_pointer(ghome)
    assert hub["available"] is True
    assert hub["name"] == "Local Hub"
    assert hub["url"] == "http://127.0.0.1:9999"


# ---------------------------------------------------------------------------
# 2. <200ms overview.json fast-path + SWR + portfolio kanban parity
# ---------------------------------------------------------------------------


def test_overview_fast_path_swr_and_portfolio_kanban_parity(tmp_path: Path) -> None:
    repo_a = _init_repo(tmp_path / "repo-a")
    _add_epic(repo_a, "EPIC_001_PUB", "Public Alpha Epic", private=False)
    _add_epic(repo_a, "EPIC_999_PRV", "TopSecretHiddenEpic", private=True)
    repo_b = _init_repo(tmp_path / "repo-b")
    _add_epic(repo_b, "EPIC_002_BET", "Beta Repo Epic", private=False)

    srv = _start_server(repo_a, writable=True, repos=[repo_a, repo_b])
    try:
        # Cold overview MUST return fast (<200ms budget in steady local test) with strict viewer isolation
        t0 = time.monotonic()
        st, hdrs, body = _http_req(srv, "GET", "/api/repos/repo-a/overview.json?exclude_private=1")
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        assert st == 200, b.decode("utf-8")
        assert elapsed_ms < 1000.0  # Generous CI headroom; warm assertion below enforces <200ms
        ov = json.loads(body.decode("utf-8"))
        assert ov["progressive_tier"] == "overview"
        assert "TopSecretHiddenEpic" not in body.decode("utf-8")
        assert "etag" in hdrs

        # Warm overview MUST complete in <200ms and honor ETag / 304
        t1 = time.monotonic()
        st2, _h2, _b2 = _http_req(srv, "GET", "/api/repos/repo-a/overview.json?exclude_private=1")
        warm_ms = (time.monotonic() - t1) * 1000.0
        assert st2 == 200
        assert warm_ms < 200.0

        st304, _, _ = _http_req(
            srv,
            "GET",
            "/api/repos/repo-a/overview.json?exclude_private=1",
            headers={"If-None-Match": hdrs["etag"]},
        )
        assert st304 == 304

        # Portfolio endpoint exposes grouping & passive fields
        st_pf, _, b_pf = _http_req(srv, "GET", "/api/portfolio")
        assert st_pf == 200
        pf = json.loads(b_pf.decode("utf-8"))
        assert "portfolio_groups" in pf
        assert "latest_installed_version" in pf
        assert "controller_hub" in pf
        assert all(r.get("group") in ("active", "dormant") for r in pf["repos"])

        # Portfolio /api/repos/<slug>/kanban.json parity with /api/kanban.json
        st_kb_a, _, b_kb_a = _http_req(srv, "GET", "/api/kanban.json?exclude_private=1")
        st_kb_slug, _, b_kb_slug = _http_req(srv, "GET", "/api/repos/repo-a/kanban.json?exclude_private=1")
        assert st_kb_a == 200 and st_kb_slug == 200
        assert json.loads(b_kb_a.decode("utf-8"))["meta"]["counts"] == json.loads(b_kb_slug.decode("utf-8"))["meta"]["counts"]
        assert "TopSecretHiddenEpic" not in b_kb_slug.decode("utf-8")

        st_kb_b, _, b_kb_b = _http_req(srv, "GET", "/api/repos/repo-b/kanban.json")
        assert st_kb_b == 200
        assert "EPIC_002_BET" in b_kb_b.decode("utf-8")
        assert "EPIC_001_PUB" not in b_kb_b.decode("utf-8")
    finally:
        srv.server_close()


# ---------------------------------------------------------------------------
# 3. Allowlisted POST /api/local/focus-ide security gates
# ---------------------------------------------------------------------------


def test_focus_ide_allowlist_csrf_readonly_and_path_traversal(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "focus-repo")
    outside_dir = tmp_path / "outside-unregistered"
    outside_dir.mkdir()

    # Read-only server must reject
    ro_srv = _start_server(repo, writable=False)
    try:
        st, _, _ = _http_req(
            ro_srv,
            "POST",
            "/api/local/focus-ide",
            body={"ide": "Cursor", "dry_run": True},
            headers={"X-SwarmCNS-CSRF": ro_srv.cns_csrf_token},
        )
        assert st in (403, 405)
    finally:
        ro_srv.server_close()

    srv = _start_server(repo, writable=True)
    csrf = srv.cns_csrf_token
    try:
        # Non-localhost client IP rejected
        st, _, b = _http_req(
            srv,
            "POST",
            "/api/local/focus-ide",
            body={"ide": "Cursor", "dry_run": True},
            headers={"X-SwarmCNS-CSRF": csrf},
            client_ip="192.0.2.55",
        )
        assert st == 403
        assert json.loads(b.decode("utf-8"))["error"] == "localhost_only"

        # Missing CSRF rejected
        st, _, _ = _http_req(srv, "POST", "/api/local/focus-ide", body={"ide": "Cursor", "dry_run": True})
        assert st == 403

        # Disallowed IDE rejected with 400
        st, _, b = _http_req(
            srv,
            "POST",
            "/api/local/focus-ide",
            body={"ide": "sh -c whoami", "dry_run": True},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 400
        assert json.loads(b.decode("utf-8"))["error"] == "invalid_ide"

        # Path traversal rejected with 400
        st, _, b = _http_req(
            srv,
            "POST",
            "/api/local/focus-ide",
            body={"ide": "Cursor", "repo_path": str(repo) + "/../outside-unregistered", "dry_run": True},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 400
        assert json.loads(b.decode("utf-8"))["error"] == "invalid_repo_path"

        # Unregistered directory rejected with 403
        st, _, b = _http_req(
            srv,
            "POST",
            "/api/local/focus-ide",
            body={"ide": "Cursor", "repo_path": str(outside_dir), "dry_run": True},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 403
        assert json.loads(b.decode("utf-8"))["error"] == "repo_path_not_registered"

        # Valid allowlisted IDE dry-run returns fixed argv + URI deep links
        st, _, b = _http_req(
            srv,
            "POST",
            "/api/local/focus-ide",
            body={"ide": "cursor", "repo_path": str(repo), "dry_run": True},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 200, b.decode("utf-8")
        payload = json.loads(b.decode("utf-8"))
        assert payload["ide"] == "Cursor"
        expected_open = "/usr/bin/open" if os.path.isfile("/usr/bin/open") else "open"
        assert payload["argv"] == [expected_open, "-a", "Cursor", str(repo.resolve())]
        assert payload["uris"]["cursor_uri"].startswith("cursor://file")
        assert payload["uris"]["vscode_uri"].startswith("vscode://file")
        assert payload["dry_run"] is True
    finally:
        srv.server_close()


# ---------------------------------------------------------------------------
# 4. Recap UX v2 identity fallback, Section 4, decision scoping & dedup
# ---------------------------------------------------------------------------


def test_recap_ux_v2_identity_fallbacks_scoping_and_section4(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "recap-v2-repo")
    ep_dir = _add_epic(repo, "EPIC_010_UXA", "Dashboard UX Upgrade", private=False)
    (ep_dir / "010_001_UX_DESIGN.md").write_text("# UX Design Spec\n", encoding="utf-8")
    (ep_dir / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n## DEC-20270101-01: Keep pure DOM\n- Status: approved\n- Choice: Zero innerHTML.\n",
        encoding="utf-8",
    )
    ep_obj = epic_mod.load_epic(ep_dir)
    epic_mod.new_card(ep_obj, "S1-01", "Build focus bar", stage="S1", scope="Focus bar")
    c_path = ep_dir / "_cns" / "work" / "S1-01.md"
    c_path.write_text(
        c_path.read_text(encoding="utf-8").replace("status: todo", "status: in_progress\nowns_paths: [framework/cns_site.py]"),
        encoding="utf-8",
    )
    # Seed private decision ledger with an INBOX entry that must NOT leak into EPIC_010_UXA session recap
    priv_dir = repo / ".cns-local"
    priv_dir.mkdir(exist_ok=True)
    (priv_dir / "decisions.jsonl").write_text(
        json.dumps({"id": "D-INBOX-99", "epic": "INBOX", "status": "open", "summary": "Unrelated inbox choice"}) + "\n",
        encoding="utf-8",
    )
    bdir = repo / ".cns-board"
    bdir.mkdir(exist_ok=True)
    uuid_sid = "12345678-1234-4123-8123-123456789abc"
    presence = {
        "sessions": {
            uuid_sid: {
                "session_id": uuid_sid,
                "agent": "w-ide",
                "ide_client": "antigravity",
                "chat_title": "Polish Focus Bar & Recap",
                "epic": "EPIC_010_UXA",
                "swarm_active": True,
                "worker_count": 3,
                "status": "active",
                "is_active": True,
                "last_seen": "2027-01-01T02:00:00Z",
            },
            "dup-sid-002": {
                "session_id": "dup-sid-002",
                "agent": "w-ide",
                "ide_client": "antigravity",
                "chat_title": "Polish Focus Bar & Recap",
                "epic": "EPIC_010_UXA",
                "swarm_active": True,
                "worker_count": 2,
                "status": "active",
                "is_active": True,
                "last_seen": "2027-01-01T02:05:00Z",
            },
            "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb": {
                "session_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                "agent": "auto-runner",
                "tool": "autopilot",
                "epic": "EPIC_010_UXA",
                "status": "active",
                "is_active": True,
                "last_seen": "2027-01-01T01:55:00Z",
            },
            "cli-99": {
                "session_id": "cli-99",
                "agent": "dev-cli",
                "tool": "cli",
                "host": "workstation",
                "pid": 4242,
                "epic": "EPIC_010_UXA",
                "card": "S1-01",
                "status": "active",
                "is_active": True,
                "last_seen": "2027-01-01T01:50:00Z",
            },
        }
    }
    (bdir / "presence.json").write_text(json.dumps(presence), encoding="utf-8")

    ws_res = cns_recap.collect_active_workstreams(repo, limit=10)
    ws_list = ws_res["workstreams"]
    # Duplicate (epic, chat_title) merged into one tile
    ide_tiles = [w for w in ws_list if w.get("chat_title") == "Polish Focus Bar & Recap"]
    assert len(ide_tiles) == 1
    assert ide_tiles[0]["headline"] == "Polish Focus Bar & Recap"
    assert ide_tiles[0]["runtime_badge"] == "Antigravity"
    assert ide_tiles[0]["swarm_active"] is True
    assert ide_tiles[0]["worker_count"] == 3
    assert ide_tiles[0]["provenance"]["epic_id"] == "EPIC_010_UXA"

    # Headless bare-UUID session NEVER uses UUID as headline
    auto_tile = next(w for w in ws_list if w.get("session_id") == "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    assert "bbbbbbbb" not in auto_tile["headline"]
    assert auto_tile["runtime_badge"] == "Autopilot"

    # CLI tile has CLI pill + host/pid metadata
    cli_tile = next(w for w in ws_list if w.get("session_id") == "cli-99")
    assert cli_tile["runtime_badge"] == "CLI"
    assert cli_tile["pid"] == 4242
    assert cli_tile["host"] == "workstation"

    # Idle epic tile has Epic title + runtime badge
    ep_tile = next(w for w in ws_list if w.get("kind") == "epic" and w.get("epic") == "EPIC_010_UXA")
    assert "Dashboard UX Upgrade" in ep_tile["headline"]
    assert ep_tile["runtime_badge"] in ("Active", "Idle", "Sentinel")

    # Session recap has Section 4 specs/artifacts/swarms and NO unrelated INBOX decision
    recap = cns_recap.build_human_recap(repo, session=uuid_sid)
    assert recap["headline"] == "Polish Focus Bar & Recap"
    assert recap["runtime_badge"] == "Antigravity"
    assert recap["provenance"]["epic_id"] == "EPIC_010_UXA"
    assert set(recap["sections"].keys()) == set(cns_recap.RECAP_SECTIONS)
    sec4 = recap["specs_artifacts_swarms"]
    assert sec4["specs_written"] == recap["sections"]["artifacts_and_code_touched"]["specs_written"]
    assert any(s["id"] == "010_001_UX_DESIGN" for s in sec4["specs_written"])
    assert len(sec4["swarms"]) >= 1
    assert "commit_summary" in sec4
    dec_ids = {d["id"] for d in recap["sections"]["key_decisions_and_settled_battles"]["records"]}
    assert "D-INBOX-99" not in dec_ids
    assert "DEC-20270101-01" in dec_ids


# ---------------------------------------------------------------------------
# 5. Actionable Recap Chat: POST /api/recap/action (Core + SPI v1.5 hook)
# ---------------------------------------------------------------------------


def test_recap_action_confirmation_core_directive_intake_and_spi_hook(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "recap-action-repo")
    _add_epic(repo, "EPIC_020_ACT", "Actionable Recap Epic", private=False)
    srv = _start_server(repo, writable=True)
    csrf = srv.cns_csrf_token
    try:
        # Missing confirmed: true MUST fail closed with 400
        st, _, b = _http_req(
            srv,
            "POST",
            "/api/recap/action",
            body={"action_kind": "directive", "epic": "EPIC_020_ACT", "message": "Pause"},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 400
        assert json.loads(b.decode("utf-8"))["error"] == "confirmation_required"

        # Idle epic directive -> durable intake drop + copyable IDE prompt
        st, _, b = _http_req(
            srv,
            "POST",
            "/api/recap/action",
            body={
                "action_kind": "directive",
                "epic": "EPIC_020_ACT",
                "title": "Follow up on UX",
                "message": "Check focus bar contrast",
                "confirmed": True,
            },
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 200, b.decode("utf-8")
        res_idle = json.loads(b.decode("utf-8"))
        assert res_idle["ok"] is True
        assert res_idle["handled_by"] == "core_intake_drop"
        assert res_idle["has_live_owner"] is False
        assert "EPIC_020_ACT" in res_idle["ide_prompt"]

        # Seed live owner presence -> directive posts high-priority board directive
        cns_board.record_presence(
            repo,
            agent="live-owner",
            tool="antigravity",
            epic="EPIC_020_ACT",
            status="active",
            session_id="live-sess-1",
        )
        st, _, b = _http_req(
            srv,
            "POST",
            "/api/recap/action",
            body={
                "action_kind": "directive",
                "epic": "EPIC_020_ACT",
                "message": "Prioritize tests first",
                "confirmed": True,
            },
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st == 200, b.decode("utf-8")
        res_live = json.loads(b.decode("utf-8"))
        assert res_live["ok"] is True
        assert res_live["handled_by"] == "core_board_directive"
        assert res_live["has_live_owner"] is True
        assert res_live["entry"]["kind"] == "directive"
        assert res_live["entry"]["priority"] == "high"

        # Safe note & resolve actions
        st_n, _, b_n = _http_req(
            srv,
            "POST",
            "/api/recap/action",
            body={"action_kind": "note", "epic": "EPIC_020_ACT", "message": "Looks good", "confirmed": True},
            headers={"X-SwarmCNS-CSRF": csrf},
        )
        assert st_n == 200 and json.loads(b_n.decode("utf-8"))["handled_by"] == "core_board_note"

        # SPI v1.5 hook intercept check (monkeypatched safely via hooks)
        orig_invoke = cns_extensions.invoke_recap_action_hooks
        try:
            cns_extensions.invoke_recap_action_hooks = lambda *a, **kw: {  # type: ignore[assignment]
                "ok": True,
                "handled": True,
                "status": "handled",
                "results": [{"extension": "mock-hub", "result": {"handled": True}}],
                "rejections": [],
            }
            st_h, _, b_h = _http_req(
                srv,
                "POST",
                "/api/recap/action",
                body={"action_kind": "directive", "epic": "EPIC_020_ACT", "message": "Routed", "confirmed": True},
                headers={"X-SwarmCNS-CSRF": csrf},
            )
            assert st_h == 200
            assert json.loads(b_h.decode("utf-8"))["handled_by"] == "extension"
        finally:
            cns_extensions.invoke_recap_action_hooks = orig_invoke  # type: ignore[assignment]
    finally:
        srv.server_close()
