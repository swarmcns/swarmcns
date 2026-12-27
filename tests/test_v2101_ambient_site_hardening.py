"""Regression tests for EPIC_066_HSC / BUG-01 (cns_ambient.py + cns_site.py hardening)."""

from __future__ import annotations

import ast
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import site
import sys
import types
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import yaml  # noqa: E402

import cns_ambient  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_site  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402

_USER_SITE = str(Path(yaml.__file__).resolve().parent.parent)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    orig_pp = os.environ.get("PYTHONPATH", "")
    extra_paths = [p for p in (_USER_SITE, site.getusersitepackages()) if p]
    merged_pp = os.pathsep.join([*extra_paths, *([orig_pp] if orig_pp else [])])
    monkeypatch.setenv("PYTHONPATH", merged_pp)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_TRUSTED_RUNTIME", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    streams.clear_caches()
    return fake_home


def _make_repo(tmp_path: Path, name: str = "repo", *, config: dict[str, Any] | None = None) -> Path:
    repo = tmp_path / name
    (repo / ".cns-board").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg = config if config is not None else {"repo_id": name, "site": {"title": name}}
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "shared.py").write_text("VALUE = 1\n", encoding="utf-8")
    return repo


def _create_epic(
    repo: Path,
    epic_id: str,
    *,
    private_epic_md: bool = False,
) -> Path:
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


def _dispatch_in_process(server: Any, method: str, path: str, *, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    """Dispatch an HTTP request directly through BaseHTTPRequestHandler without any TCP socket."""
    port = server.server_address[1]
    req_hdrs = {"Host": f"127.0.0.1:{port}"}
    if headers:
        req_hdrs.update(headers)
    raw_req = (
        f"{method} {path} HTTP/1.1\r\n"
        + "".join(f"{k}: {v}\r\n" for k, v in req_hdrs.items())
        + "\r\n"
    ).encode("utf-8")

    class _FakeSocket:
        def __init__(self, data: bytes) -> None:
            self._in = io.BytesIO(data)
            self._out = io.BytesIO()

        def makefile(self, mode: str, *args: Any, **kwargs: Any):
            return self._in if "r" in mode else self._out

        def sendall(self, chunk: bytes) -> None:
            self._out.write(chunk)

        def close(self) -> None:
            pass

    sock = _FakeSocket(raw_req)
    server.RequestHandlerClass(sock, ("127.0.0.1", 50000), server)
    raw_resp = sock._out.getvalue()
    head, _, body = raw_resp.partition(b"\r\n\r\n")
    status_line = head.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
    status_code = int(status_line.split(" ", 2)[1])
    return status_code, json.loads(body.decode("utf-8"))


def _make_unbound_live_server(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    exclude_private: bool = True,
) -> Any:
    """Construct cns_site live server handler without binding any loopback TCP port."""
    import http.server
    import socketserver

    def _fake_bind(self: Any) -> None:
        self.server_address = ("127.0.0.1", 8765)

    monkeypatch.setattr(socketserver.TCPServer, "server_bind", _fake_bind)
    monkeypatch.setattr(socketserver.TCPServer, "server_activate", lambda self: None)
    monkeypatch.setattr(http.server.BaseHTTPRequestHandler, "log_message", lambda self, *args: None)
    srv = cns_site.create_live_server(
        repo,
        port=8765,
        exclude_private=exclude_private,
        writable=False,
        epic_mod=epic_mod,
    )
    srv.server_close = lambda: None  # type: ignore[method-assign]
    return srv


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# 1. cns_ambient.py resolved-conflict TTL archive pruning
# ---------------------------------------------------------------------------


def test_ambient_resolved_conflict_ttl_prunes_archives_and_keeps_seq_monotonic(tmp_path: Path) -> None:
    assert cns_ambient.DEFAULT_RESOLVED_CONFLICT_TTL_HOURS == 24.0
    repo = _make_repo(tmp_path, "amb_ttl_default")
    t0 = 1_766_800_000.0  # fixed UTC timestamp

    cns_ambient.heartbeat_ambient_session(repo, session_id="s1", agent="alice", now_ts=t0)
    cns_ambient.acquire_ambient_lease(repo, session_id="s1", agent="alice", paths=["src/shared.py"], now_ts=t0)
    cns_ambient.heartbeat_ambient_session(repo, session_id="s2", agent="bob", now_ts=t0 + 1)
    overlap = cns_ambient.acquire_ambient_lease(repo, session_id="s2", agent="bob", paths=["src/shared.py"], now_ts=t0 + 2)
    cid1 = overlap["conflict_id"]
    assert cid1 == "CONFLICT-01"

    cns_ambient.resolve_ambient_conflict(repo, conflict_id=cid1, answer="alice first", now_ts=t0 + 10)

    # Create a second conflict that stays active/negotiating (older than 24h later!).
    (repo / "src" / "active.py").write_text("X = 1\n", encoding="utf-8")
    cns_ambient.heartbeat_ambient_session(repo, session_id="s3", agent="carol", now_ts=t0 + 20)
    cns_ambient.acquire_ambient_lease(repo, session_id="s3", agent="carol", paths=["src/active.py"], now_ts=t0 + 21)
    cns_ambient.heartbeat_ambient_session(repo, session_id="s4", agent="dave", now_ts=t0 + 22)
    neg = cns_ambient.acquire_ambient_lease(repo, session_id="s4", agent="dave", paths=["src/active.py"], now_ts=t0 + 23)
    cid2 = neg["conflict_id"]
    assert cid2 == "CONFLICT-02"

    # Before 24h: resolved conflict stays in ambient.json and no archive file exists yet.
    t_before = t0 + 10 + (23.0 * 3600.0)
    cns_ambient.heartbeat_ambient_session(repo, session_id="s1", agent="alice", now_ts=t_before)
    amb_before = json.loads((repo / ".cns-board" / "ambient.json").read_text(encoding="utf-8"))
    assert cid1 in amb_before["conflicts"]
    assert cid2 in amb_before["conflicts"]
    arc_dir = repo / ".cns-board" / "archive" / "ambient-conflicts"
    assert not arc_dir.exists() or list(arc_dir.glob("*.jsonl")) == []

    # After 24h: read-only get_ambient_status hides expired resolved conflict WITHOUT writing archive.
    t_after = t0 + 10 + (24.5 * 3600.0)
    st_ro = cns_ambient.get_ambient_status(repo, now_ts=t_after)
    assert all(c["conflict_id"] != cid1 for c in st_ro["conflicts"])
    assert any(c["conflict_id"] == cid2 for c in st_ro["conflicts"])
    assert not arc_dir.exists() or list(arc_dir.glob("*.jsonl")) == []

    # Mutating write under board_lock archives cid1, leaves active cid2 untouched, keeps seq monotonic.
    cns_ambient.heartbeat_ambient_session(repo, session_id="s1", agent="alice", now_ts=t_after)
    amb_after = json.loads((repo / ".cns-board" / "ambient.json").read_text(encoding="utf-8"))
    assert cid1 not in amb_after["conflicts"]
    assert cid2 in amb_after["conflicts"]
    assert amb_after["next_conflict_seq"] >= 3

    day = datetime.fromtimestamp(t_after, tz=timezone.utc).strftime("%Y%m%d")
    arc_file = arc_dir / f"conflicts-{day}.jsonl"
    assert arc_file.is_file()
    rows = _read_jsonl(arc_file)
    assert len(rows) == 1
    assert rows[0]["conflict_id"] == cid1
    assert rows[0]["status"] == "resolved"
    assert rows[0]["answer"] == "alice first"
    assert rows[0]["archived_at"]

    # New conflict must NOT reuse CONFLICT-01.
    (repo / "src" / "third.py").write_text("Z = 1\n", encoding="utf-8")
    cns_ambient.acquire_ambient_lease(repo, session_id="s1", agent="alice", paths=["src/third.py"], now_ts=t_after + 1)
    cns_ambient.heartbeat_ambient_session(repo, session_id="s2", agent="bob", now_ts=t_after + 2)
    third = cns_ambient.acquire_ambient_lease(repo, session_id="s2", agent="bob", paths=["src/third.py"], now_ts=t_after + 3)
    assert third["conflict_id"] == "CONFLICT-03"


def test_ambient_resolved_conflict_ttl_configurable_and_safe_fallback(tmp_path: Path) -> None:
    t0 = 1_766_800_000.0
    # 1. Custom 2-hour TTL prunes after 2h, appends across multiple prunes on same day.
    repo = _make_repo(
        tmp_path,
        "amb_ttl_custom",
        config={"repo_id": "amb_ttl_custom", "ambient": {"resolved_conflict_ttl_hours": 2.0}},
    )
    cns_ambient.heartbeat_ambient_session(repo, session_id="a", agent="alice", now_ts=t0)
    cns_ambient.acquire_ambient_lease(repo, session_id="a", agent="alice", paths=["src/shared.py"], now_ts=t0)
    cns_ambient.heartbeat_ambient_session(repo, session_id="b", agent="bob", now_ts=t0 + 1)
    c1 = cns_ambient.acquire_ambient_lease(repo, session_id="b", agent="bob", paths=["src/shared.py"], now_ts=t0 + 2)["conflict_id"]
    # Negotiate auto-resolve (verifies negotiated path also records resolved_ts!).
    cns_ambient.negotiate_ambient_conflict(
        repo,
        conflict_id=c1,
        session_id="a",
        agent="alice",
        proposal="I take shared.py",
        resolved_paths=["src/shared.py"],
        now_ts=t0 + 5,
    )
    n2 = cns_ambient.negotiate_ambient_conflict(
        repo,
        conflict_id=c1,
        session_id="b",
        agent="bob",
        proposal="I take other.py",
        resolved_paths=["src/other.py"],
        now_ts=t0 + 6,
    )
    assert n2["resolved"] is True

    # Prune first resolved conflict at +2.1h
    t_p1 = t0 + 6 + (2.1 * 3600.0)
    cns_ambient.heartbeat_ambient_session(repo, session_id="a", agent="alice", now_ts=t_p1)
    day = datetime.fromtimestamp(t_p1, tz=timezone.utc).strftime("%Y%m%d")
    arc_file = repo / ".cns-board" / "archive" / "ambient-conflicts" / f"conflicts-{day}.jsonl"
    assert len(_read_jsonl(arc_file)) == 1

    # Second conflict on same day also resolves and expires -> appends instead of overwriting.
    cns_ambient.acquire_ambient_lease(repo, session_id="a", agent="alice", paths=["src/second.py"], now_ts=t_p1 + 1)
    cns_ambient.heartbeat_ambient_session(repo, session_id="b", agent="bob", now_ts=t_p1 + 2)
    c2 = cns_ambient.acquire_ambient_lease(repo, session_id="b", agent="bob", paths=["src/second.py"], now_ts=t_p1 + 3)["conflict_id"]
    assert c2 == "CONFLICT-02"
    cns_ambient.resolve_ambient_conflict(repo, conflict_id=c2, answer="done", now_ts=t_p1 + 5)

    t_p2 = t_p1 + 5 + (2.1 * 3600.0)
    cns_ambient.heartbeat_ambient_session(repo, session_id="a", agent="alice", now_ts=t_p2)
    amb_doc = json.loads((repo / ".cns-board" / "ambient.json").read_text(encoding="utf-8"))
    assert amb_doc["conflicts"] == {}
    assert amb_doc["next_conflict_seq"] >= 3
    rows = _read_jsonl(arc_file)
    assert [r["conflict_id"] for r in rows] == ["CONFLICT-01", "CONFLICT-02"]

    # 2. Invalid config values safely fall back to 24.0h default.
    for bad_val in ("not-a-number", -5, True, None, float("nan"), float("inf")):
        bad_repo = _make_repo(
            tmp_path,
            f"amb_bad_{type(bad_val).__name__}_{str(bad_val).replace('-', 'neg')}",
            config={"repo_id": "bad", "ambient": {"resolved_conflict_ttl_hours": bad_val}},
        )
        assert cns_ambient._resolve_resolved_conflict_ttl_seconds(bad_repo) == 24.0 * 3600.0


def test_ambient_prune_keeps_escalated_legacy_no_ts_and_handles_stale_seq_and_write_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _make_repo(tmp_path, "amb_edge")
    t0 = 1_766_800_000.0
    now = t0 + 48.0 * 3600.0

    legacy_resolved_iso = datetime.fromtimestamp(t0, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    doc = {
        "schema_version": 1,
        "updated_at": legacy_resolved_iso,
        "next_conflict_seq": 1,  # intentionally stale!
        "sessions": {},
        "leases": {},
        "conflicts": {
            "CONFLICT-07": {
                "conflict_id": "CONFLICT-07",
                "status": "resolved",
                "resolved_at": legacy_resolved_iso,  # legacy: no resolved_ts float
                "answer": "legacy resolved",
            },
            "CONFLICT-08": {
                "conflict_id": "CONFLICT-08",
                "status": "escalated",
                "created_at": legacy_resolved_iso,
                "question": "still waiting",
            },
            "CONFLICT-09": {
                "conflict_id": "CONFLICT-09",
                "status": "resolved",
                # no timestamp fields at all -> fail-safe keep
                "answer": "undated",
            },
        },
    }
    bdir = repo / ".cns-board"
    (bdir / "ambient.json").write_text(json.dumps(doc), encoding="utf-8")

    # Simulate archive write failure -> MUST propagate and MUST NOT drop CONFLICT-07!
    def _boom(**kwargs: Any) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(cns_ambient, "_archive_resolved_conflicts_unlocked", _boom)
    with pytest.raises(OSError, match="disk full"):
        cns_ambient.heartbeat_ambient_session(repo, session_id="s1", agent="alice", now_ts=now)
    still_there = json.loads((bdir / "ambient.json").read_text(encoding="utf-8"))
    assert "CONFLICT-07" in still_there["conflicts"]

    # Restore archive writer -> prune succeeds, seq advances past 07, escalated & undated stay.
    monkeypatch.undo()
    cns_ambient.heartbeat_ambient_session(repo, session_id="s1", agent="alice", now_ts=now)
    after = json.loads((bdir / "ambient.json").read_text(encoding="utf-8"))
    assert "CONFLICT-07" not in after["conflicts"]
    assert "CONFLICT-08" in after["conflicts"]
    assert "CONFLICT-09" in after["conflicts"]
    assert after["next_conflict_seq"] >= 8
    # Verify in a clean subprocess (immune to prior tests in the same pytest-xdist worker)
    # that git_plain ambient conflict pruning imports zero sqlite3.
    probe_code = (
        f"import sys; sys.path.insert(0, {str(FRAMEWORK)!r}); "
        f"import cns_ambient; cns_ambient.heartbeat_ambient_session({str(repo)!r}, session_id='s-probe', agent='alice', now_ts={now!r}); "
        "assert 'sqlite3' not in sys.modules and 'cns_storage_sqlite' not in sys.modules"
    )
    import subprocess  # noqa: PLC0415

    probe = subprocess.run([sys.executable, "-c", probe_code], capture_output=True, text=True, check=False)
    assert probe.returncode == 0, probe.stderr


# ---------------------------------------------------------------------------
# 2. cns_site.py GET /api/board/archive bounded pagination & record_filter
# ---------------------------------------------------------------------------


def test_site_no_longer_overrides_archive_limit_to_100k() -> None:
    site_path = FRAMEWORK / "cns_site.py"
    src = site_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(site_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Attribute) and fn.attr == "read_archive":
                for kw in node.keywords:
                    if kw.arg == "limit" and isinstance(kw.value, ast.Constant):
                        assert kw.value.value != 100_000, f"Found limit=100_000 in cns_site.py:{node.lineno}"


def test_read_archive_private_filtered_bounded_window_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Build 265 synthetic records spanning multiple bounded windows.
    records = [
        {
            "id": f"M-{i:03d}",
            "message": f"{'priv' if i % 3 == 0 else 'pub'}-{i:03d}",
            "is_priv": (i % 3 == 0),
        }
        for i in range(265)
    ]
    seen_limits: list[int] = []

    def _legacy_read_archive(repo_root: Path | str, archive_id: str, *, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        seen_limits.append(limit)
        end = max(0, len(records) - offset)
        start = max(0, end - limit)
        return {
            "archive": {"id": archive_id, "count": len(records)},
            "total": len(records),
            "offset": offset,
            "limit": limit,
            "messages": records[start:end],
        }

    monkeypatch.setattr(cns_board, "read_archive", _legacy_read_archive)
    expected_kept = [r for r in records if not r["is_priv"]]

    for lim, off in ((10, 0), (10, 15), (75, 0), (250, 0), (10, len(expected_kept) - 3), (10, len(expected_kept) + 5)):
        seen_limits.clear()
        res = cns_site._read_archive_private_filtered(
            tmp_path,
            "board-001",
            limit=lim,
            offset=off,
            keep_fn=lambda m: not m.get("is_priv"),
        )
        expected_window = min(max(lim * 2, 100), 250)
        assert seen_limits and all(l == expected_window for l in seen_limits)
        assert all(l <= 250 for l in seen_limits)

        end = max(0, len(expected_kept) - off)
        start = max(0, end - lim)
        assert res["messages"] == expected_kept[start:end]
        assert res["total"] == len(expected_kept)
        assert res["offset"] == off
        assert res["limit"] == lim
        assert res["has_more"] is (start > 0)


def test_read_archive_private_filtered_uses_record_filter_when_supported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[int, int, bool]] = []
    sample = [
        {"id": "M-1", "message": "pub-1", "is_priv": False},
        {"id": "M-2", "message": "priv-leaked", "is_priv": True},
        {"id": "M-3", "message": "pub-2", "is_priv": False},
    ]

    def _modern_read_archive(
        repo_root: Path | str,
        archive_id: str,
        *,
        limit: int = 100,
        offset: int = 0,
        record_filter: Any = None,
    ) -> dict[str, Any]:
        calls.append((limit, offset, callable(record_filter)))
        # Intentionally include one private row to verify defensive post-filter.
        return {
            "archive": {"id": archive_id, "count": 5},
            "total": 5,
            "offset": offset,
            "limit": limit,
            "messages": list(sample),
        }

    monkeypatch.setattr(cns_board, "read_archive", _modern_read_archive)
    res = cns_site._read_archive_private_filtered(
        tmp_path,
        "board-002",
        limit=2,
        offset=1,
        keep_fn=lambda m: not m.get("is_priv"),
    )
    assert calls == [(2, 1, True)]
    assert [m["message"] for m in res["messages"]] == ["pub-1", "pub-2"]
    assert res["total"] == 5
    assert res["offset"] == 1
    assert res["limit"] == 2
    assert res["has_more"] is True


def test_site_api_board_archive_private_filtering_and_403_no_tcp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _make_repo(tmp_path, "site_arc")
    _create_epic(repo, "EPIC_001_PUB", private_epic_md=False)
    _create_epic(repo, "EPIC_002_PRV", private_epic_md=True)

    # Purely private archive -> must return 403 forbidden_path.
    cns_board.post_message(repo, from_agent="priv-agent", message="TOP_SECRET_ONLY", epic="EPIC_002_PRV")
    arc_priv = cns_board.archive_board(repo, reason="Priv", archived_by="owner", epic="EPIC_002_PRV", force=True)

    # Mixed archive: 4 public + 3 private -> verify paginated filtered reads.
    for msg_agent, msg_text, msg_epic in (
        ("pub-agent", "pub-1", "EPIC_001_PUB"),
        ("priv-agent", "secret-1", "EPIC_002_PRV"),
        ("pub-agent", "pub-2", "EPIC_001_PUB"),
        ("priv-agent", "secret-2", "EPIC_002_PRV"),
        ("pub-agent", "pub-3", "EPIC_001_PUB"),
        ("priv-agent", "secret-3", "EPIC_002_PRV"),
        ("pub-agent", "pub-4", "EPIC_001_PUB"),
    ):
        cns_board.post_message(repo, from_agent=msg_agent, message=msg_text, epic=msg_epic)
    arc_mixed = cns_board.archive_board(repo, reason="Mixed", archived_by="owner", epic="general", force=True)

    srv = _make_unbound_live_server(repo, monkeypatch, exclude_private=True)

    st_priv, body_priv = _dispatch_in_process(srv, "GET", f"/api/board/archive?id={arc_priv['archive_id']}&limit=10&offset=0")
    assert st_priv == 403
    assert body_priv["error"] == "forbidden_path"

    st_p1, body_p1 = _dispatch_in_process(srv, "GET", f"/api/board/archive?id={arc_mixed['archive_id']}&limit=2&offset=0")
    assert st_p1 == 200
    assert body_p1["total"] == 4
    assert body_p1["offset"] == 0
    assert body_p1["limit"] == 2
    assert body_p1["has_more"] is True
    assert [m["message"] for m in body_p1["messages"]] == ["pub-3", "pub-4"]
    assert "EPIC_002_PRV" not in (body_p1["archive"].get("epics") or [])
    assert "visible_scopes" in body_p1 and "viewer_clearance_hash" in body_p1

    st_p2, body_p2 = _dispatch_in_process(srv, "GET", f"/api/board/archive?id={arc_mixed['archive_id']}&limit=2&offset=2")
    assert st_p2 == 200
    assert body_p2["total"] == 4
    assert body_p2["offset"] == 2
    assert body_p2["limit"] == 2
    assert body_p2["has_more"] is False
    assert [m["message"] for m in body_p2["messages"]] == ["pub-1", "pub-2"]


def test_ambient_resolve_and_negotiate_unpin_needs_human_escalations(tmp_path: Path) -> None:
    """Fix #5 (#12-4 ambient side): resolve & negotiate auto-resolve mark needs_human resolved."""
    repo = _make_repo(tmp_path, "ambient_unpin")

    # Case A: resolve_ambient_conflict
    cns_ambient.acquire_ambient_lease(repo, session_id="s1", agent="w1", paths=["src/a.py"], now_ts=100.0)
    chk_a = cns_ambient.acquire_ambient_lease(repo, session_id="s2", agent="w2", paths=["src/a.py"], now_ts=101.0)
    cid_a = chk_a["conflict_id"]
    cns_ambient.escalate_ambient_conflict(
        repo, conflict_id=cid_a, session_id="s1", agent="w1", question="Who edits src/a.py?", now_ts=103.0
    )
    cns_ambient.resolve_ambient_conflict(
        repo, conflict_id=cid_a, answer="w1 owns src/a.py", answered_by="owner", now_ts=104.0
    )
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        esc_a = next(m for m in msgs if m.get("conflict_id") == cid_a and m.get("kind") == "ambient_conflict_escalated")
        assert esc_a["resolved"] is True
        assert esc_a["human_resolved"] is True
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert esc_a["id"] not in {m["id"] for _i, m in pinned}

    # Case B: negotiate_ambient_conflict auto-resolve marks any matching needs_human msg resolved
    cns_ambient.acquire_ambient_lease(repo, session_id="s3", agent="w3", paths=["src/b.py"], now_ts=200.0)
    chk_b = cns_ambient.acquire_ambient_lease(repo, session_id="s4", agent="w4", paths=["src/b.py"], now_ts=201.0)
    cid_b = chk_b["conflict_id"]
    with cns_board.board_lock(repo) as bdir:
        cns_ambient._append_board_message_unlocked(
            bdir,
            from_agent="w3",
            kind="ambient_conflict_escalated",
            message=f"[{cid_b} ESCALATED] Split src/b.py?",
            to="@all",
            paths=["src/b.py"],
            priority="high",
            session_id="s3",
            conflict_id=cid_b,
            extra={"needs_human": True},
            now=203.0,
        )
    cns_ambient.negotiate_ambient_conflict(
        repo,
        conflict_id=cid_b,
        session_id="s3",
        agent="w3",
        proposal="I take b1",
        resolved_paths=["src/b1.py"],
        now_ts=204.0,
    )
    neg = cns_ambient.negotiate_ambient_conflict(
        repo,
        conflict_id=cid_b,
        session_id="s4",
        agent="w4",
        proposal="I take b2",
        resolved_paths=["src/b2.py"],
        now_ts=205.0,
    )
    assert neg["resolved"] is True
    with cns_board.board_lock(repo) as bdir:
        msgs = cns_board._load_messages_unlocked(bdir)
        esc_b = next(m for m in msgs if m.get("conflict_id") == cid_b and m.get("kind") == "ambient_conflict_escalated")
        assert esc_b["resolved"] is True
        assert esc_b["human_resolved"] is True
        pinned, _ = cns_board._partition_messages_for_rollover(msgs, bdir=bdir)
        assert esc_b["id"] not in {m["id"] for _i, m in pinned}


def test_archive_resolved_conflicts_returns_real_eos_board_path_on_legacy_repo(tmp_path: Path) -> None:
    """Fix #8 (#12-9): legacy .eos-board repo returns real on-disk .eos-board archive path."""
    repo = tmp_path / "legacy_eos_ambient"
    (repo / ".eos-board").mkdir(parents=True, exist_ok=True)
    (repo / ".eos-board" / "messages.jsonl").write_text("", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("repo_id: legacy_eos\n", encoding="utf-8")

    bdir = cns_board.board_dir(repo)
    assert bdir.name == ".eos-board"
    now = 1766750400.0  # 2025-12-26T12:00:00Z
    entries = [("AMB-LEG-1", {"status": "resolved", "paths": ["src/shared.py"], "resolved_ts": now - 999999.0})]
    returned = cns_ambient._archive_resolved_conflicts_unlocked(repo, bdir, entries, now)
    assert returned is not None
    assert returned.parent.parent.parent.name == ".eos-board"
    assert returned.is_file()
    assert not (repo / ".cns-board" / "archive" / "ambient-conflicts").exists()
    rows = [json.loads(line) for line in returned.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1
    assert rows[0]["conflict_id"] == "AMB-LEG-1"
