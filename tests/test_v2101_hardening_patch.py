"""Cross-seam integration & regression tests for SwarmCNS v2.10.1 Hardening Patch (EPIC_066_HSC / BUG-01)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_hub  # noqa: E402
import cns_site  # noqa: E402
import streams as cns_streams  # noqa: E402


def _init_git_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return repo


def test_cns_site_uses_streaming_record_filter_on_real_cns_board_read_archive(tmp_path: Path) -> None:
    """End-to-end seam: cns_site._read_archive_private_filtered invokes cns_board.read_archive(record_filter=...)."""
    repo = _init_git_repo(tmp_path / "site_board_seam")
    bdir = cns_board.board_dir(repo)
    bdir.mkdir(parents=True, exist_ok=True)

    chunk = []
    for i in range(40):
        is_priv = (i % 2 == 1)
        chunk.append(
            {
                "id": f"MSG-20261226-0000{i:02d}-aabbcc",
                "ts": f"2026-12-26T00:00:{i:02d}Z",
                "from_agent": "worker-1",
                "to": "@all",
                "kind": "note",
                "priority": "normal",
                "epic": "EPIC_999_PRV" if is_priv else "EPIC_001_PUB",
                "message": f"msg-{i}",
            }
        )
    meta = cns_board._write_archive_chunk_unlocked(
        bdir, chunk, reason="seam-test", archived_by="test", epic="EPIC_001_PUB"
    )
    scope = {
        "priv_epic_names": {"EPIC_999_PRV"},
        "priv_card_uids": set(),
        "priv_card_ids": set(),
        "priv_rel_paths": set(),
        "token_re": None,
    }

    keep_fn = lambda m: not cns_streams.is_board_record_private(m, scope)
    page0 = cns_site._read_archive_private_filtered(
        repo, meta["id"], limit=5, offset=0, keep_fn=keep_fn
    )
    assert page0["total"] == 20
    assert page0["limit"] == 5
    assert page0["offset"] == 0
    assert page0["has_more"] is True
    assert [m["message"] for m in page0["messages"]] == ["msg-30", "msg-32", "msg-34", "msg-36", "msg-38"]

    page3 = cns_site._read_archive_private_filtered(
        repo, meta["id"], limit=5, offset=15, keep_fn=keep_fn
    )
    assert page3["total"] == 20
    assert page3["has_more"] is False
    assert [m["message"] for m in page3["messages"]] == ["msg-0", "msg-2", "msg-4", "msg-6", "msg-8"]


def test_cns_config_worktree_allocate_ports_loader_and_validators() -> None:
    """worktree.allocate_ports and worktrees.allocate_ports load and validate cleanly."""
    assert cns_config.load_worktree_config({})["allocate_ports"] is False
    assert cns_config.load_worktree_config({"worktree": {"allocate_ports": True}})["allocate_ports"] is True
    assert (
        cns_config.load_worktree_config(
            {"worktree": {"allocate_ports": True}, "worktrees": {"allocate_ports": False}}
        )["allocate_ports"]
        is False
    )

    assert cns_config.validate_worktree_config({"worktree": {"allocate_ports": True}}) == []
    assert cns_config.validate_worktrees_config({"worktrees": {"allocate_ports": False}}) == []

    bad_wt = cns_config.validate_worktree_config({"worktree": {"allocate_ports": "yes"}})
    assert any("worktree.allocate_ports must be a boolean" in e for e in bad_wt)
    bad_wts = cns_config.validate_worktrees_config({"worktrees": {"allocate_ports": 1}})
    assert any("worktrees.allocate_ports must be a boolean" in e for e in bad_wts)


def test_cli_board_post_offline_fallback_prints_epic_target(tmp_path: Path) -> None:
    """CLI non-JSON output prints [offline-fallback -> epic:<EPIC_ID>] instead of @all."""
    repo = _init_git_repo(tmp_path / "cli_offline_epic")
    proc = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK_DIR / "epic.py"),
            "board",
            "post",
            "--repo",
            str(repo),
            "--from",
            "program-lead",
            "--to-epic",
            "EPIC_066_HSC",
            "--allow-offline",
            "--message",
            "Wave 1 offline routing check",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[offline-fallback -> epic:EPIC_066_HSC]" in proc.stdout
    assert "-> @all" not in proc.stdout


def test_cns_hub_priv06_hits_uses_epic_index_without_false_positives(tmp_path: Path) -> None:
    """cns_hub._find_priv06_hits matches private epic & card IDs via _Priv06EpicRefIndex cleanly."""
    repo = _init_git_repo(tmp_path / "hub_priv_idx")
    priv_work = repo / ".cns-local" / "streams" / "crm" / "EPIC_777_SEC" / "_cns" / "work"
    priv_work.mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "streams" / "crm" / "EPIC_777_SEC" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_777_SEC\ntitle: Private\nstatus: active\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    (priv_work / "CRM-77.md").write_text("---\nid: CRM-77\n---\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\nstreams:\n  - id: crm\n    kind: crm\n    path: .cns-local/streams/crm\n    visibility: local_private\n",
        encoding="utf-8",
    )
    hits = cns_hub._find_priv06_hits("References EPIC_777_SEC and CRM-77 directly", repo_root=repo)
    assert any(h.startswith("private_epic:") for h in hits), hits
    assert any(h.startswith("private_card:") for h in hits), hits
    clean_hits = cns_hub._find_priv06_hits("References EPIC_001_PUB safely", repo_root=repo)
    assert clean_hits == []


def test_tier0_zero_sqlite3_import_across_bug01_modules() -> None:
    """Importing all Wave 1 hardened core modules on git_plain imports zero sqlite3."""
    code = (
        "import sys; sys.path.insert(0, "
        + json.dumps(str(FRAMEWORK_DIR))
        + "); "
        "import cns_board, cns_ambient, cns_worktree, cns_privacy; "
        "assert 'sqlite3' not in sys.modules, 'sqlite3 imported on Tier-0 git_plain!'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def _dispatch_in_process(
    server: object,
    method: str,
    path: str,
    *,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    """Invoke cns_site RequestHandlerClass in-memory without binding any TCP port."""
    import io

    payload = json.dumps(body).encode("utf-8") if body is not None else b""
    req_lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1:8765"]
    hdrs = dict(headers or {})
    if body is not None:
        hdrs.setdefault("Content-Type", "application/json")
        hdrs.setdefault("Content-Length", str(len(payload)))
    for hk, hv in hdrs.items():
        req_lines.append(f"{hk}: {hv}")
    raw_req = ("\r\n".join(req_lines) + "\r\n\r\n").encode("utf-8") + payload

    class _FakeSocket:
        def __init__(self, data: bytes) -> None:
            self._in = io.BytesIO(data)
            self._out = io.BytesIO()

        def makefile(self, mode: str, *args: object, **kwargs: object) -> io.BytesIO:
            return self._in if "r" in mode else self._out

        def sendall(self, chunk: bytes) -> None:
            self._out.write(chunk)

        def close(self) -> None:
            pass

    sock = _FakeSocket(raw_req)
    server.RequestHandlerClass(sock, ("127.0.0.1", 50000), server)  # type: ignore[attr-defined]
    raw_resp = sock._out.getvalue()
    head, _, resp_body = raw_resp.partition(b"\r\n\r\n")
    status_line = head.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
    status_code = int(status_line.split(" ", 2)[1])
    return status_code, json.loads(resp_body.decode("utf-8"))


def _make_unbound_server(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    exclude_private: bool = True,
    writable: bool = False,
) -> object:
    import http.server
    import socketserver

    import epic as epic_mod

    def _fake_bind(self: object) -> None:
        self.server_address = ("127.0.0.1", 8765)  # type: ignore[attr-defined]

    monkeypatch.setattr(socketserver.TCPServer, "server_bind", _fake_bind)
    monkeypatch.setattr(socketserver.TCPServer, "server_activate", lambda self: None)
    monkeypatch.setattr(http.server.BaseHTTPRequestHandler, "log_message", lambda self, *args: None)
    srv = cns_site.create_live_server(
        repo,
        port=8765,
        exclude_private=exclude_private,
        writable=writable,
        epic_mod=epic_mod,
    )
    srv.server_close = lambda: None  # type: ignore[method-assign]
    return srv


def _create_scoped_epic(repo: Path, epic_id: str, *, private: bool) -> None:
    ed = repo / "specs" / epic_id / "_cns"
    (ed / "work").mkdir(parents=True, exist_ok=True)
    vis = "local_private" if private else "public"
    (ed / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: {epic_id}\nstatus: active\nvisibility: {vis}\n---\n",
        encoding="utf-8",
    )
    (ed / "STATE.md").write_text("# State\n", encoding="utf-8")
    (ed / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")


def test_is_board_record_private_catches_to_epic_prefix() -> None:
    """#11-1: to='epic:<PRIV_EPIC>' without epic/to_epic is treated as private fail-closed."""
    scope = {
        "priv_epic_names": {"EPIC_999_PRV"},
        "priv_card_uids": set(),
        "priv_card_ids": set(),
        "priv_rel_paths": set(),
        "token_re": None,
    }
    assert cns_streams.is_board_record_private({"to": "epic:EPIC_999_PRV", "message": "ping"}, scope) is True
    assert cns_streams.is_board_record_private({"to": "EPIC:epic_999_prv", "message": "ping"}, scope) is True
    assert cns_streams.is_board_record_private({"to": "epic:specs/EPIC_999_PRV", "message": "ping"}, scope) is True
    assert cns_streams.is_board_record_private({"to": ["@worker", "epic:EPIC_999_PRV"], "message": "ping"}, scope) is True
    assert cns_streams.is_board_record_private({"to": "epic:EPIC_001_PUB", "message": "ping"}, scope) is False
    assert cns_streams.is_board_record_private({"to": "@all", "message": "ping"}, scope) is False


def test_site_post_board_blocks_to_epic_private_with_blank_epic(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#11-1: POST /api/board/post blocks to='epic:<PRIV_EPIC>' even when epic/to_epic are blank or public."""
    repo = _init_git_repo(tmp_path / "post_to_epic_priv")
    _create_scoped_epic(repo, "EPIC_001_PUB", private=False)
    _create_scoped_epic(repo, "EPIC_999_PRV", private=True)

    srv = _make_unbound_server(repo, monkeypatch, exclude_private=True, writable=True)
    hdrs = {
        "Origin": "http://127.0.0.1:8765",
        "X-SwarmCNS-CSRF": srv.cns_csrf_token,  # type: ignore[attr-defined]
    }

    st_blank, body_blank = _dispatch_in_process(
        srv,
        "POST",
        "/api/board/post",
        body={"to": "epic:EPIC_999_PRV", "message": "ping"},
        headers=hdrs,
    )
    assert st_blank == 403
    assert body_blank["error"] == "forbidden_path"

    st_spoof, body_spoof = _dispatch_in_process(
        srv,
        "POST",
        "/api/board/post",
        body={
            "to": "epic:EPIC_999_PRV",
            "epic": "EPIC_001_PUB",
            "to_epic": "EPIC_001_PUB",
            "message": "ping",
        },
        headers=hdrs,
    )
    assert st_spoof == 403
    assert body_spoof["error"] == "forbidden_path"

    st_pub, _ = _dispatch_in_process(
        srv,
        "POST",
        "/api/board/post",
        body={"to": "epic:EPIC_001_PUB", "message": "public ping"},
        headers=hdrs,
    )
    assert st_pub in (200, 201)


def test_site_archive_prechecks_403_before_scan_and_avoids_full_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#11-4 & #12-6: GET /api/board/archive?id=... fast-refuses private archives and never calls _read_messages_readonly."""
    repo = _init_git_repo(tmp_path / "arc_fast_refuse")
    _create_scoped_epic(repo, "EPIC_001_PUB", private=False)
    _create_scoped_epic(repo, "EPIC_002_PRV", private=True)

    cns_board.post_message(repo, from_agent="priv-agent", message="TOP_SECRET_ONLY", epic="EPIC_002_PRV")
    arc_priv = cns_board.archive_board(repo, reason="Priv", archived_by="owner", epic="EPIC_002_PRV", force=True)

    for agent, text, ep in (
        ("pub-agent", "pub-1", "EPIC_001_PUB"),
        ("priv-agent", "secret-1", "EPIC_002_PRV"),
        ("pub-agent", "pub-2", "EPIC_001_PUB"),
        ("priv-agent", "secret-2", "EPIC_002_PRV"),
        ("pub-agent", "pub-3", "EPIC_001_PUB"),
        ("priv-agent", "secret-3", "EPIC_002_PRV"),
        ("pub-agent", "pub-4", "EPIC_001_PUB"),
    ):
        cns_board.post_message(repo, from_agent=agent, message=text, epic=ep)
    arc_mixed = cns_board.archive_board(repo, reason="Mixed", archived_by="owner", epic="general", force=True)

    # Forbid full-file _read_messages_readonly during paginated archive GETs.
    monkeypatch.setattr(
        cns_board,
        "_read_messages_readonly",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("_read_messages_readonly must not be called")),
    )
    scan_calls = 0
    orig_filtered = cns_site._read_archive_private_filtered

    def _counting_filtered(*args: object, **kwargs: object) -> dict:
        nonlocal scan_calls
        scan_calls += 1
        return orig_filtered(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(cns_site, "_read_archive_private_filtered", _counting_filtered)

    srv = _make_unbound_server(repo, monkeypatch, exclude_private=True, writable=False)

    st_priv, body_priv = _dispatch_in_process(
        srv, "GET", f"/api/board/archive?id={arc_priv['archive_id']}&limit=10&offset=0"
    )
    assert st_priv == 403
    assert body_priv["error"] == "forbidden_path"
    assert scan_calls == 0

    st_p0, body_p0 = _dispatch_in_process(
        srv, "GET", f"/api/board/archive?id={arc_mixed['archive_id']}&limit=2&offset=0"
    )
    assert st_p0 == 200
    assert body_p0["archive"]["count"] == 4
    assert body_p0["archive"]["preview"] == "pub-4"
    assert body_p0["archive"]["preview_epic"] == "EPIC_001_PUB"
    assert "EPIC_002_PRV" not in (body_p0["archive"].get("epics") or [])
    assert scan_calls == 1

    st_p1, body_p1 = _dispatch_in_process(
        srv, "GET", f"/api/board/archive?id={arc_mixed['archive_id']}&limit=2&offset=2"
    )
    assert st_p1 == 200
    assert body_p1["archive"]["count"] == 4
    assert body_p1["archive"]["preview"] == "pub-4"
    assert body_p1["archive"]["preview_epic"] == "EPIC_001_PUB"
    assert [m["message"] for m in body_p1["messages"]] == ["pub-1", "pub-2"]

    scope = {
        "priv_epic_names": {"EPIC_002_PRV"},
        "priv_card_uids": set(),
        "priv_card_ids": set(),
        "priv_rel_paths": set(),
        "token_re": None,
    }
    assert (
        cns_streams.sanitize_archive_entry_for_private(
            repo, {"id": "a1", "epic": "general", "count": 5}, scope, public_total=0, latest_public_msg=None
        )
        is None
    )
    empty_ok = cns_streams.sanitize_archive_entry_for_private(
        repo, {"id": "a0", "epic": "general", "count": 0}, scope, public_total=0, latest_public_msg=None
    )
    assert empty_ok is not None and empty_ok["count"] == 0


def test_cns_config_validate_ambient_config_and_epic_wiring(tmp_path: Path) -> None:
    """#11-5: validate_ambient_config validates TTL and unknown keys, and epic.validate_epic invokes it."""
    assert cns_config.validate_ambient_config(None) == []
    assert cns_config.validate_ambient_config({}) == []
    assert cns_config.validate_ambient_config({"ambient": {}}) == []
    assert cns_config.validate_ambient_config({"ambient": {"resolved_conflict_ttl_hours": None}}) == []
    assert cns_config.validate_ambient_config({"ambient": {"resolved_conflict_ttl_hours": 0}}) == []
    assert cns_config.validate_ambient_config({"ambient": {"resolved_conflict_ttl_hours": 12.5}}) == []

    assert any("mapping" in e for e in cns_config.validate_ambient_config({"ambient": "bad"}))
    assert any("unknown key" in e for e in cns_config.validate_ambient_config({"ambient": {"ttl_hours": 1}}))
    for bad_val in (True, False, "24", -0.5, float("nan"), float("inf"), float("-inf")):
        errs = cns_config.validate_ambient_config({"ambient": {"resolved_conflict_ttl_hours": bad_val}})
        assert errs, f"Expected validation error for {bad_val!r}"

    import epic as epic_mod

    repo = _init_git_repo(tmp_path / "ambient_cfg_epic")
    _create_scoped_epic(repo, "EPIC_001_AMB", private=False)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "ambient:\n  resolved_conflict_ttl_hours: -5\n  typo_key: true\n",
        encoding="utf-8",
    )
    ep = epic_mod.load_epic(repo / "specs" / "EPIC_001_AMB")
    rep = epic_mod.validate(ep, strict=False)
    assert any("ambient.resolved_conflict_ttl_hours" in e for e in rep.errors)
    assert any("ambient has unknown key(s): typo_key" in e for e in rep.errors)


def test_cli_worktree_race_omits_none_ports_on_failed_slot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """#11-6: cns worktree race omits ports=None-None when a slot has port_base/port_end None."""
    import cns_worktree_race
    import epic as epic_mod

    repo = _init_git_repo(tmp_path / "wt_race_fmt")

    def _fake_start(*_args: object, **_kwargs: object) -> dict:
        return {
            "race_id": "race-001",
            "base_ref": "main",
            "fork_sha": "abcdef1234567890",
            "slots": [
                {
                    "slot": 1,
                    "label": "a",
                    "branch": "cns/wt-a",
                    "port_base": 4100,
                    "port_end": 4109,
                    "worktree_path": str(tmp_path / "wt-a"),
                },
                {
                    "slot": 2,
                    "label": "b",
                    "branch": "cns/wt-b",
                    "port_base": None,
                    "port_end": None,
                    "worktree_path": str(tmp_path / "wt-b"),
                },
            ],
        }

    monkeypatch.setattr(cns_worktree_race, "start_worktree_race", _fake_start)
    rc = epic_mod.main(["worktree", "race", "--repo", str(repo), "--card", "BUG-01", "--slots", "2"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "ports=4100-4109" in out
    assert "ports=None-None" not in out


def test_epic_validate_checks_plural_worktrees_only_and_factory_validates_ambient(tmp_path: Path) -> None:
    """epic.validate validates plural-only worktrees: config, and cns_factory validates ambient:."""
    import cns_factory  # noqa: PLC0415
    import epic as epic_mod  # noqa: PLC0415

    repo = _init_git_repo(tmp_path / "plural_wt_validate")
    ep_dir = repo / "specs" / "EPIC_001_TST" / "_cns"
    (ep_dir / "work").mkdir(parents=True, exist_ok=True)
    (ep_dir / "generated").mkdir(parents=True, exist_ok=True)
    (ep_dir / "EPIC.md").write_text(
        "---\nid: EPIC_001_TST\ntitle: Test\nstatus: active\n---\n\n# Test\n",
        encoding="utf-8",
    )
    (ep_dir / "STATE.md").write_text("# State\n", encoding="utf-8")
    (ep_dir / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (ep_dir / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "worktrees:\n  allocate_ports: not_a_bool\n  unknown_key: 1\n",
        encoding="utf-8",
    )
    ep = epic_mod.load_epic(repo / "specs" / "EPIC_001_TST")
    rep = epic_mod.validate(ep)
    assert any("worktrees.allocate_ports must be a boolean" in e for e in rep.errors), rep.errors
    assert any("worktrees has unknown key(s): unknown_key" in e for e in rep.errors), rep.errors

    # cns_factory validates ambient.resolved_conflict_ttl_hours
    f_ok, f_errs, _f_warns = cns_factory._validate_factory_schema(
        {
            "schema_version": 1,
            "ambient": {"resolved_conflict_ttl_hours": -5, "bad_key": True},
        }
    )
    assert f_ok is False
    assert any("resolved_conflict_ttl_hours" in e for e in f_errs), f_errs
    assert any("ambient has unknown key(s): bad_key" in e for e in f_errs), f_errs
