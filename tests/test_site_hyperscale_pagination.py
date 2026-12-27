"""Tests for EPIC_066_HSC S2-02 Dashboard pagination, Wave 2 Admin API & Hub LRU/cursor."""

from __future__ import annotations

import gzip
import hashlib
import http.server
import io
import json
import os
import socketserver
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_ambient  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_hub_client  # noqa: E402
import cns_orchestrator  # noqa: E402
import cns_scale  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402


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
    return repo


def _create_epic(repo: Path, epic_id: str, *, cards: int = 2) -> Path:
    ep_dir = repo / "specs" / epic_id
    work = ep_dir / "_cns" / "work"
    work.mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        f"---\nepic: {epic_id}\ntitle: {epic_id}\nstatus: active\n---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    (ep_dir / "_cns" / "STATE.md").write_text("# State\n", encoding="utf-8")
    (ep_dir / "_cns" / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    for idx in range(1, cards + 1):
        cid = f"S1-{idx:02d}"
        (work / f"{cid}.md").write_text(
            f"---\nid: {cid}\ntitle: Card {cid}\nstatus: todo\n---\n\nBody for {cid}\n",
            encoding="utf-8",
        )
    return ep_dir


def _make_unbound_server(
    repo: Path,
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
    srv = cns_site.create_live_server(
        repo,
        port=8765,
        writable=writable,
        exclude_private=exclude_private,
        epic_mod=epic_mod,
    )
    srv.server_close = lambda: None  # type: ignore[method-assign]
    return srv


class _FakeSock:
    def __init__(self, raw_request: bytes) -> None:
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, *args: Any, **kwargs: Any) -> io.BytesIO:
        return self._rfile if "r" in mode else self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def close(self) -> None:
        pass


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
    raw = f"{method} {path} HTTP/1.1\r\n".encode("latin-1")
    for k, v in req_hdrs.items():
        raw += f"{k}: {v}\r\n".encode("latin-1")
    raw += b"\r\n" + body_bytes
    sock = _FakeSock(raw)
    server.RequestHandlerClass(sock, ("127.0.0.1", 50000), server)
    resp_raw = sock._wfile.getvalue()
    head_bytes, _, body = resp_raw.partition(b"\r\n\r\n")
    head_lines = head_bytes.decode("latin-1").split("\r\n")
    status = int(head_lines[0].split()[1])
    resp_headers: dict[str, str] = {}
    for line in head_lines[1:]:
        if ":" in line:
            hk, hv = line.split(":", 1)
            resp_headers[hk.strip().lower()] = hv.strip()
    if resp_headers.get("content-encoding") == "gzip" and body:
        body = gzip.decompress(body)
    try:
        parsed_body: Any = json.loads(body.decode("utf-8")) if body else None
    except Exception:
        parsed_body = body.decode("utf-8", errors="replace")
    return status, parsed_body, resp_headers


def _seed_tier1_hyperscale(repo: Path, *, num_cards: int = 10_000, num_events: int = 100_000) -> Path:
    db_dir = repo / ".cns-local" / cns_scale.TIER1_DIR_NAME
    store = cns_storage_sqlite.SqliteLocalStore(
        mount_id=cns_scale.TIER1_MOUNT_ID,
        repo_root=repo,
        db_dir=db_dir,
        default_scope="repo_private",
    )
    mid = cns_scale.TIER1_MOUNT_ID
    statuses = ("todo", "in_progress", "done", "blocked")

    def _seed_state(conn: Any) -> None:
        card_rows = []
        for i in range(num_cards):
            ep_idx = i // 1000
            epic_id = f"EPIC_{ep_idx:03d}"
            card_id = f"C-{i:05d}"
            card_uid = f"{epic_id}/{card_id}"
            scope_id = "local_private" if (i % 5 == 0) else "public"
            st = statuses[i % 4]
            card_rows.append(
                (mid, epic_id, card_id, card_uid, scope_id, st, "agent-1" if st == "in_progress" else None, 1, "P1", "S1", "[]", "[]", "{}", "2026-12-27T00:00:00Z")
            )
        conn.executemany(
            "INSERT OR REPLACE INTO card_index "
            "(mount_id, epic_id, card_id, card_uid, scope_id, status, owner, claim_epoch, priority, stage, owns_paths_json, depends_on_json, meta_json, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            card_rows,
        )
        ev_rows = []
        for j in range(num_events):
            ep_idx = (j % 10)
            scope_id = "local_private" if (j % 5 == 0) else "public"
            ev_rows.append(
                (mid, f"EPIC_{ep_idx:03d}", f"C-{j % num_cards:05d}", scope_id, "transition", '{"ok":true}', "2026-12-27T00:00:00Z")
            )
        conn.executemany(
            "INSERT INTO card_events (mount_id, epic_id, card_id, scope_id, event_type, payload_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ev_rows,
        )

    store._state_db.run_write(_seed_state)
    store.close()
    return db_dir


# ---------------------------------------------------------------------------
# 1. Tier-0 Zero-sqlite3 Import & Full-Snapshot Preservation
# ---------------------------------------------------------------------------


def test_tier0_zero_sqlite3_import_and_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Clean subprocess (matching active sys.path for optional PyYAML) verifies importing cns_site never imports sqlite3
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path[:0] = {sys.path!r}; "
                "import cns_site; "
                "assert 'sqlite3' not in sys.modules, 'sqlite3 imported on Tier-0 cns_site load!'"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout

    repo = _make_repo(tmp_path, "tier0_repo")
    _create_epic(repo, "EPIC_001_TST", cards=4)
    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    st, ov, hdrs = _dispatch(srv, "GET", "/api/overview.json")
    assert st == 200
    assert ov.get("source") != "sqlite"
    assert "etag" in hdrs

    st_i, items_p, _ = _dispatch(srv, "GET", "/api/items?limit=2")
    assert st_i == 200
    assert items_p["source"] == "snapshot"
    assert len(items_p["items"]) == 2
    assert items_p["has_more"] is True
    assert items_p["next_cursor"]

    st_i2, items_p2, _ = _dispatch(srv, "GET", f"/api/items?limit=2&cursor={items_p['next_cursor']}")
    assert st_i2 == 200
    assert len(items_p2["items"]) == 2
    uids1 = {x["uid"] for x in items_p["items"]}
    uids2 = {x["uid"] for x in items_p2["items"]}
    assert uids1.isdisjoint(uids2)

    st_ev, ev_p, _ = _dispatch(srv, "GET", "/api/events?after_seq=0&limit=10")
    assert st_ev == 200
    assert ev_p["source"] == "board"


# ---------------------------------------------------------------------------
# 2. Tier-1 10k-Card / 100k-Event SQLite Benchmark & PRIV-06 Isolation
# ---------------------------------------------------------------------------


def test_tier1_hyperscale_10k_100k_p95_under_50ms_and_priv06(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(
        tmp_path,
        "tier1_scale",
        config={
            "repo_id": "tier1_scale",
            "storage": {"mode": "git_indexed", "fsync_mode": "batch"},
        },
    )
    _seed_tier1_hyperscale(repo, num_cards=10_000, num_events=100_000)

    srv = _make_unbound_server(repo, monkeypatch, writable=True)
    ctx = srv.cns_repo_registry["tier1_scale"]

    # Guarantee /api/overview.json NEVER calls get_snapshot_entry in Tier-1
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("get_snapshot_entry must NOT be called for Tier-1 /api/overview.json")

    monkeypatch.setattr(ctx, "get_snapshot_entry", _boom)

    # Warm once
    st_w, ov_full, hdr_full = _dispatch(srv, "GET", "/api/overview.json")
    assert st_w == 200
    assert ov_full["source"] == "sqlite"
    assert ov_full["total_cards"] == 10_000
    assert ov_full["chronology_count"] == 100_000
    assert "authorization" in hdr_full.get("vary", "").lower()

    # Narrowed public viewer sees ZERO local_private rows (8,000 cards, 80,000 events)
    st_p, ov_pub, hdr_pub = _dispatch(
        srv,
        "GET",
        "/api/overview.json?scopes=public",
        headers={"X-CNS-Scopes": "public"},
    )
    assert st_p == 200
    assert ov_pub["total_cards"] == 8_000
    assert ov_pub["chronology_count"] == 80_000
    assert hdr_pub["etag"] != hdr_full["etag"]

    # 304 Not Modified on matching viewer-isolated ETag
    st_304, _, _ = _dispatch(
        srv,
        "GET",
        "/api/overview.json?scopes=public",
        headers={"X-CNS-Scopes": "public", "If-None-Match": hdr_pub["etag"]},
    )
    assert st_304 == 304

    # Latency sweep (20 iterations per endpoint)
    def _p95_ms(path: str, headers: dict[str, str] | None = None) -> tuple[float, Any]:
        times = []
        last = None
        for _ in range(20):
            t0 = time.perf_counter()
            st_c, last, _ = _dispatch(srv, "GET", path, headers=headers)
            times.append((time.perf_counter() - t0) * 1000.0)
            assert st_c == 200
        times.sort()
        return times[int(len(times) * 0.95) - 1], last

    ov_p95, _ = _p95_ms("/api/overview.json")
    items_p95, page1 = _p95_ms("/api/items?epic=EPIC_003&status=todo&limit=50")
    assert page1["source"] == "sqlite"
    assert len(page1["items"]) == 50
    assert page1["has_more"] is True
    items_p2_p95, page2 = _p95_ms(f"/api/items?epic=EPIC_003&status=todo&limit=50&cursor={page1['next_cursor']}")
    assert {r["uid"] for r in page1["items"]}.isdisjoint({r["uid"] for r in page2["items"]})

    events_p95, ev1 = _p95_ms("/api/events?after_seq=90000&limit=100")
    assert ev1["source"] == "sqlite"
    assert len(ev1["events"]) == 100
    assert ev1["events"][0]["seq"] > 90000
    assert ev1["has_more"] is True

    lc_p95, lc1 = _p95_ms("/api/cards/lifecycle?limit=50")
    assert lc1["source"] == "sqlite"
    assert len(lc1["items"]) == 50
    assert lc1["has_more"] is True

    # Narrowed viewer cannot see local_private in /api/items or /api/events
    st_pi, pub_items, _ = _dispatch(
        srv,
        "GET",
        "/api/items?limit=100",
        headers={"X-CNS-Scopes": "public"},
    )
    assert st_pi == 200
    assert all(it["scope_id"] == "public" for it in pub_items["items"])

    st_pe, pub_events, _ = _dispatch(
        srv,
        "GET",
        "/api/events?after_seq=0&limit=100",
        headers={"X-CNS-Scopes": "public"},
    )
    assert st_pe == 200
    assert all(ev["scope_id"] == "public" for ev in pub_events["events"])

    assert ov_p95 < 50.0, f"overview p95={ov_p95:.2f}ms >= 50ms"
    assert items_p95 < 50.0, f"items p95={items_p95:.2f}ms >= 50ms"
    assert items_p2_p95 < 50.0, f"items page2 p95={items_p2_p95:.2f}ms >= 50ms"
    assert events_p95 < 50.0, f"events p95={events_p95:.2f}ms >= 50ms"
    assert lc_p95 < 50.0, f"lifecycle p95={lc_p95:.2f}ms >= 50ms"


# ---------------------------------------------------------------------------
# 3. /api/doc O(1) lookup, gzip snapshot & ETag caching on secondary endpoints
# ---------------------------------------------------------------------------


def test_doc_o1_lookup_and_route_etags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path, "etag_repo")
    _create_epic(repo, "EPIC_001_ETG", cards=3)
    srv = _make_unbound_server(repo, monkeypatch, writable=True)
    ctx = srv.cns_repo_registry["etag_repo"]

    snap_entry = ctx.get_snapshot_entry(lite=True)
    assert isinstance(snap_entry.get("items_by_uid"), dict)
    assert "EPIC_001_ETG/S1-01" in snap_entry["items_by_uid"]

    st_d, doc_p, _ = _dispatch(srv, "GET", "/api/doc?uid=EPIC_001_ETG/S1-01")
    assert st_d == 200
    assert "Body for S1-01" in doc_p["markdown"]

    for route in ("/api/sentinels", "/api/orchestrator", "/api/ambient/status"):
        st1, _, h1 = _dispatch(srv, "GET", route)
        assert st1 == 200
        assert "etag" in h1
        assert "authorization" in h1.get("vary", "").lower()
        st_304, _, _ = _dispatch(srv, "GET", route, headers={"If-None-Match": h1["etag"]})
        assert st_304 == 304


# ---------------------------------------------------------------------------
# 4. Archive Pagination & Events/Conflicts Archive Endpoints (PRIV-06)
# ---------------------------------------------------------------------------


def test_archive_pagination_and_events_conflicts_archives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path, "arc_repo")
    bdir = repo / ".cns-board"

    # Seed public + local_private archived board events
    ev_dir = bdir / "archive" / "events"
    ev_dir.mkdir(parents=True, exist_ok=True)
    ev_lines = []
    for i in range(10):
        scope_id = "local_private" if i % 2 == 0 else "public"
        ev_lines.append(json.dumps({"id": f"ev-{i}", "scope_id": scope_id, "event": "card_freed", "seq": i + 1}))
    (ev_dir / "events-20261227.jsonl").write_text("\n".join(ev_lines) + "\n", encoding="utf-8")

    # Seed scoped archive with omitted scope_id (must default fail-closed to local_private!)
    sc_dir = bdir / "scopes" / "deadbeef"
    sc_dir.mkdir(parents=True, exist_ok=True)
    (sc_dir / "events-archive.jsonl").write_text(
        json.dumps({"id": "sc-secret", "event": "secret_wake"}) + "\n",
        encoding="utf-8",
    )

    # Seed archived ambient conflicts
    amb_dir = bdir / "archive" / "ambient-conflicts"
    amb_dir.mkdir(parents=True, exist_ok=True)
    amb_lines = [
        json.dumps({"conflict_id": f"c-{i}", "scope_id": "local_private" if i == 0 else "public", "status": "resolved"})
        for i in range(6)
    ]
    (amb_dir / "conflicts-20261227.jsonl").write_text("\n".join(amb_lines) + "\n", encoding="utf-8")

    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    st_ev_pub, ev_pub, _ = _dispatch(
        srv,
        "GET",
        "/api/board/events/archive?limit=2&offset=0",
        headers={"X-CNS-Scopes": "public"},
    )
    assert st_ev_pub == 200
    assert len(ev_pub["events"]) == 2
    assert ev_pub["total"] == 5
    assert ev_pub["has_more"] is True
    assert all(e.get("id") != "sc-secret" and e.get("scope_id") == "public" for e in ev_pub["events"])

    st_ev_all, ev_all, _ = _dispatch(srv, "GET", "/api/board/events/archive?limit=50&offset=0")
    assert st_ev_all == 200
    assert any(e.get("id") == "sc-secret" for e in ev_all["events"])

    st_amb_pub, amb_pub, _ = _dispatch(
        srv,
        "GET",
        "/api/ambient/conflicts/archive?limit=2&offset=0",
        headers={"X-CNS-Scopes": "public"},
    )
    assert st_amb_pub == 200
    assert len(amb_pub["conflicts"]) == 2
    assert amb_pub["total"] == 5
    assert amb_pub["has_more"] is True
    assert all(c["conflict_id"] != "c-0" for c in amb_pub["conflicts"])


# ---------------------------------------------------------------------------
# 5. Wave 2 Core Admin UI API Contract (066_004_HSC §4.2)
# ---------------------------------------------------------------------------


def test_admin_scale_config_and_action_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo_contrib = _make_repo(tmp_path, "mu_contrib", multi_user=True, local_handle="bob", local_role="contributor")
    srv_contrib = _make_unbound_server(repo_contrib, monkeypatch, writable=True)

    st_g, cfg_p, hdr_g = _dispatch(srv_contrib, "GET", "/api/admin/scale-config")
    assert st_g == 200
    assert hdr_g.get("cache-control") == "no-store"
    assert "authorization" in hdr_g.get("vary", "").lower()
    assert cfg_p["storage"]["mode"] == "git_plain"

    # Non-leader blocked on POST /api/admin/scale-config
    st_403, _, hdr_403 = _dispatch(
        srv_contrib,
        "POST",
        "/api/admin/scale-config",
        body_json={"storage": {"fsync_mode": "batch"}, "expected_sha256": cfg_p["config_sha256"]},
        csrf=True,
    )
    assert st_403 == 403
    assert hdr_403.get("cache-control") == "no-store"

    # Read-only server blocked
    srv_ro = _make_unbound_server(repo_contrib, monkeypatch, writable=False)
    st_ro, _, _ = _dispatch(srv_ro, "POST", "/api/admin/scale-config", body_json={"storage": {"mode": "git_plain"}}, csrf=True)
    assert st_ro == 405

    # Missing CSRF blocked
    st_csrf, _, _ = _dispatch(srv_contrib, "POST", "/api/admin/scale-config", body_json={"storage": {"mode": "git_plain"}}, csrf=False)
    assert st_csrf == 403

    # Leader CAS + update + scale action
    repo_lead = _make_repo(tmp_path, "mu_lead", multi_user=True, local_handle="alice", local_role="leader")
    _create_epic(repo_lead, "EPIC_001_ADM", cards=2)
    srv_lead = _make_unbound_server(repo_lead, monkeypatch, writable=True)
    _, cur, _ = _dispatch(srv_lead, "GET", "/api/admin/scale-config")

    # Wrong expected_sha256 -> 409
    st_409, _, _ = _dispatch(
        srv_lead,
        "POST",
        "/api/admin/scale-config",
        body_json={"storage": {"fsync_mode": "batch"}, "expected_sha256": "deadbeef"},
        csrf=True,
    )
    assert st_409 == 409

    # Valid update -> 200
    st_ok, updated, hdr_ok = _dispatch(
        srv_lead,
        "POST",
        "/api/admin/scale-config",
        body_json={
            "storage": {"fsync_mode": "batch"},
            "board": {"mode": "sharded", "max_channel_messages": 250, "max_unacked_critical_per_agent": 7},
            "leases": {"default_ttl_seconds": 900, "auto_reclaim_enabled": True},
            "hub": {"cache_max_bytes": 10 * 1024 * 1024},
            "expected_sha256": cur["config_sha256"],
        },
        csrf=True,
    )
    assert st_ok == 200
    assert hdr_ok.get("cache-control") == "no-store"
    assert updated["storage"]["fsync_mode"] == "batch"
    assert updated["board"]["mode"] == "sharded"
    assert updated["board"]["max_unacked_critical_per_agent"] == 7
    assert updated["leases"]["default_ttl_seconds"] == 900
    assert updated["hub"]["cache_max_bytes"] == 10 * 1024 * 1024

    # Scale action requires confirm: true
    st_nc, _, _ = _dispatch(
        srv_lead,
        "POST",
        "/api/admin/scale/action",
        body_json={"action": "enable_indexed", "confirm": False},
        csrf=True,
    )
    assert st_nc == 400

    st_en, en_res, _ = _dispatch(
        srv_lead,
        "POST",
        "/api/admin/scale/action",
        body_json={"action": "enable_indexed", "confirm": True},
        csrf=True,
    )
    assert st_en == 200
    assert en_res["result"]["mode"] == "git_indexed"


def test_quarantine_digest_and_coalesced_escapes_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path, "qde_repo", multi_user=True, local_handle="alice", local_role="leader")
    _create_epic(repo, "EPIC_001_QDE", cards=2)
    bdir = repo / ".cns-board"
    (bdir / "quarantine").mkdir(parents=True, exist_ok=True)
    ov_rec = {
        "overflow_id": "OV-001",
        "sender_key": "bot-noisy",
        "from_agent": "bot-noisy",
        "scope_id": "public",
        "status": "quarantined",
        "message": {"from_agent": "bot-noisy", "kind": "blocker", "body": "flood", "priority": "critical"},
    }
    (bdir / "quarantine" / "priority_overflow.jsonl").write_text(json.dumps(ov_rec) + "\n", encoding="utf-8")

    # Seed a coalesced escape
    esc_state_path = bdir / "coalesced_escapes.json"
    esc_entry = {
        "envelope_key": "env-1",
        "action": "kill_switch",
        "scope_id": "public",
        "status": "pending",
        "affected_count": 2,
        "sample_refs": ["S1-01", "S1-02"],
    }
    esc_state_path.write_text(
        json.dumps({"scope_epochs": {"public": 3}, "envelopes": {"env-1": esc_entry}}),
        encoding="utf-8",
    )

    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    st_q, q_res, h_q = _dispatch(srv, "GET", "/api/board/quarantine")
    assert st_q == 200
    assert h_q.get("cache-control") == "no-store"
    assert q_res["count"] == 1

    st_qt, qt_res, _ = _dispatch(
        srv,
        "POST",
        "/api/board/quarantine/triage",
        body_json={"overflow_id": "OV-001", "action": "ack_dismiss", "reason": "duplicate"},
        csrf=True,
    )
    assert st_qt == 200
    assert qt_res["disposition"]["result_status"] == "dismissed"

    st_dg, dg_res, h_dg = _dispatch(srv, "GET", "/api/board/digest?tier=squad&fmt=json")
    assert st_dg == 200
    assert h_dg.get("cache-control") == "no-store"
    assert "rendered" in dg_res

    st_el, el_res, _ = _dispatch(srv, "GET", "/api/orchestrator/escapes")
    assert st_el == 200
    cas = el_res["cas"]
    assert cas["scope_epoch"] == 3
    assert cas["visible_count"] == 1

    # Non-human actor_type rejected with 403
    st_ag, _, _ = _dispatch(
        srv,
        "POST",
        "/api/orchestrator/escapes/decide",
        body_json={
            "envelope_key": "env-1",
            "decision": "approve",
            "actor_type": "agent",
            "expected_scope_epoch": cas["scope_epoch"],
            "expected_visible_count": cas["visible_count"],
            "expected_sorted_ids_sha256": cas["sorted_ids_sha256"],
        },
        csrf=True,
    )
    assert st_ag == 403

    # Anti-ABA CAS mismatch -> 409
    st_409, _, _ = _dispatch(
        srv,
        "POST",
        "/api/orchestrator/escapes/decide",
        body_json={
            "envelope_key": "env-1",
            "decision": "approve",
            "actor_type": "human",
            "expected_scope_epoch": 999,
            "expected_visible_count": cas["visible_count"],
            "expected_sorted_ids_sha256": cas["sorted_ids_sha256"],
        },
        csrf=True,
    )
    assert st_409 == 409

    # Valid human leader decision -> 200
    st_ok, dec_res, _ = _dispatch(
        srv,
        "POST",
        "/api/orchestrator/escapes/decide",
        body_json={
            "envelope_key": "env-1",
            "decision": "approve",
            "actor_type": "human",
            "reason": "verified",
            "expected_scope_epoch": cas["scope_epoch"],
            "expected_visible_count": cas["visible_count"],
            "expected_sorted_ids_sha256": cas["sorted_ids_sha256"],
        },
        csrf=True,
    )
    assert st_ok == 200
    assert dec_res["escape"]["status"] == "approved"


def test_cortex_and_merge_train_routes_with_cas_and_rbac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path, "cmt_repo", multi_user=True, local_handle="alice", local_role="leader")

    class _FakeCasError(RuntimeError):
        status_code = 409

    fake_cortex = types.ModuleType("cns_cortex")
    fake_cortex.list_cortex_facts = lambda repo_root, **kw: {"facts": [{"fact_id": "F1", "kind": "PROVED"}]}  # type: ignore[attr-defined]
    fake_cortex.list_semantic_leases = lambda repo_root, **kw: {"leases": [{"lease_key": "symbol:foo", "epoch": 1}]}  # type: ignore[attr-defined]
    fake_cortex.invalidate_dead_end = lambda repo_root, fact_id, **kw: {"fact_id": fact_id, "status": "invalidated"}  # type: ignore[attr-defined]

    def _reclaim(repo_root: Any, lease_key: str, **kw: Any) -> dict[str, Any]:
        if kw["expected_epoch"] != 1:
            raise _FakeCasError("epoch mismatch")
        return {"lease_key": lease_key, "epoch": 2}

    fake_cortex.reclaim_semantic_lease = _reclaim  # type: ignore[attr-defined]

    fake_mt = types.ModuleType("cns_merge_train")
    fake_mt.get_merge_train_status = lambda repo_root, *, tier="main": {"tier": tier, "epoch": 4, "paused": False}  # type: ignore[attr-defined]

    def _ctrl(repo_root: Any, **kw: Any) -> dict[str, Any]:
        if kw["expected_epoch"] != 4:
            raise _FakeCasError("train epoch mismatch")
        return {"action": kw["action"], "epoch": 5}

    fake_mt.control_merge_train = _ctrl  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "cns_cortex", fake_cortex)
    monkeypatch.setitem(sys.modules, "cns_merge_train", fake_mt)

    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    st_f, f_res, hf = _dispatch(srv, "GET", "/api/cortex/facts?kind=PROVED")
    assert st_f == 200 and hf.get("cache-control") == "no-store"
    assert f_res["facts"][0]["fact_id"] == "F1"

    st_l, l_res, _ = _dispatch(srv, "GET", "/api/cortex/leases?namespace=symbol")
    assert st_l == 200
    assert l_res["leases"][0]["lease_key"] == "symbol:foo"

    st_inv, inv_res, _ = _dispatch(
        srv,
        "POST",
        "/api/cortex/dead-end/invalidate",
        body_json={"fact_id": "DE-1", "reason": "counterexample"},
        csrf=True,
    )
    assert st_inv == 200 and inv_res["status"] == "invalidated"

    st_r409, _, _ = _dispatch(
        srv,
        "POST",
        "/api/cortex/lease/reclaim",
        body_json={"lease_key": "symbol:foo", "expected_epoch": 99, "reason": "stale"},
        csrf=True,
    )
    assert st_r409 == 409

    st_r200, r_res, _ = _dispatch(
        srv,
        "POST",
        "/api/cortex/lease/reclaim",
        body_json={"lease_key": "symbol:foo", "expected_epoch": 1, "reason": "stale"},
        csrf=True,
    )
    assert st_r200 == 200 and r_res["epoch"] == 2

    st_ms, ms_res, hms = _dispatch(srv, "GET", "/api/merge-train/status?tier=squad")
    assert st_ms == 200 and hms.get("cache-control") == "no-store"
    assert ms_res["tier"] == "squad" and ms_res["epoch"] == 4

    st_m409, _, _ = _dispatch(
        srv,
        "POST",
        "/api/merge-train/control",
        body_json={"action": "pause", "expected_epoch": 9},
        csrf=True,
    )
    assert st_m409 == 409

    st_m200, m_res, _ = _dispatch(
        srv,
        "POST",
        "/api/merge-train/control",
        body_json={"action": "pause", "expected_epoch": 4, "reason": "incident"},
        csrf=True,
    )
    assert st_m200 == 200 and m_res["epoch"] == 5


# ---------------------------------------------------------------------------
# 6. cns_hub_client cursor pagination & LRU eviction cap
# ---------------------------------------------------------------------------


def test_hub_client_cursor_and_lru_cache_eviction(tmp_path: Path) -> None:
    seen_urls: list[str] = []

    class _FakeResp:
        status = 200

        def __init__(self, payload: dict[str, Any]) -> None:
            self._data = json.dumps(payload).encode("utf-8")

        def read(self, n: int = -1) -> bytes:
            return self._data

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

    class _FakeOpener:
        def open(self, req: Any, timeout: float = 10.0) -> _FakeResp:
            seen_urls.append(req.full_url)
            return _FakeResp({"swarms": [{"slug": "org/repo-a"}], "next_cursor": "cur-2", "has_more": True})

    client = cns_hub_client.HubClient(
        hub_url="http://127.0.0.1:9999/api/v1",
        allow_local_hub=True,
        opener=_FakeOpener(),
        use_cache=False,
    )
    res = client.list_swarms(limit=10, cursor="cur-1")
    assert res["next_cursor"] == "cur-2"
    assert any("cursor=cur-1" in u for u in seen_urls)

    # Test LRU cache eviction cap (keep ~2 entries, evict oldest unused entry)
    blob = "x" * 200
    cns_hub_client._write_cache("k1", {"v": blob}, max_bytes=10_000)
    time.sleep(0.02)
    cns_hub_client._write_cache("k2", {"v": blob}, max_bytes=10_000)
    time.sleep(0.02)
    # Touch k1 so k2 becomes least-recently-used
    assert cns_hub_client._read_cache("k1") is not None
    time.sleep(0.02)

    cdir = cns_hub_client.hub_cache_dir()
    p1 = cns_hub_client._cache_entry_path(cdir, "k1")
    p2 = cns_hub_client._cache_entry_path(cdir, "k2")
    # Fits 2 entries (k1 + k3), must evict least-recently-used k2 when k3 is written.
    cap_bytes = p1.stat().st_size + p2.stat().st_size + 50
    cns_hub_client._write_cache("k3", {"v": blob}, max_bytes=cap_bytes)

    assert p1.exists(), "Recently read k1 should be preserved by LRU"
    assert not p2.exists(), "Least-recently-used k2 should be evicted"
    assert cns_hub_client._cache_entry_path(cdir, "k3").exists()


# ---------------------------------------------------------------------------
# 7. Wave 2 QA & Cross-Seam Regression Tests (P0.2, P1.1, P1.4, P1.6)
# ---------------------------------------------------------------------------


def test_board_digest_tier_aliases_global_and_epic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path, "digest_alias_repo")
    _create_epic(repo, "EPIC_001_DIG", cards=2)
    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    st_g, g_res, _ = _dispatch(srv, "GET", "/api/board/digest?tier=global&fmt=json")
    assert st_g == 200
    assert g_res.get("tier") == "program"

    st_e, e_res, _ = _dispatch(srv, "GET", "/api/board/digest?tier=epic&fmt=json")
    assert st_e == 200
    assert e_res.get("tier") == "domain"

    st_s, s_res, _ = _dispatch(srv, "GET", "/api/board/digest?tier=squad&fmt=json")
    assert st_s == 200
    assert s_res.get("tier") == "squad"

    st_bad, _, _ = _dispatch(srv, "GET", "/api/board/digest?tier=nonexistent_tier&fmt=json")
    assert st_bad == 400


def test_merge_train_status_priv06_and_viewer_passthrough(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path, "mt_priv_repo", multi_user=True, local_handle="alice", local_role="leader")
    _create_epic(repo, "EPIC_001_PUB", cards=1)
    # Create a private epic marked local_private in frontmatter
    priv_ep = repo / "specs" / "EPIC_002_PRV"
    priv_work = priv_ep / "_cns" / "work"
    priv_work.mkdir(parents=True, exist_ok=True)
    (priv_ep / "EPIC_002_PRV_MASTER_ORCHESTRATION.md").write_text(
        "---\nid: EPIC_002_PRV\ntitle: Secret Epic\nstatus: active\nprivacy: local_private\n---\n",
        encoding="utf-8",
    )
    (priv_work / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Secret Card\nstatus: in_progress\nlocal_private: true\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )

    seen_calls: list[dict[str, Any]] = []
    fake_mt = types.ModuleType("cns_merge_train")

    def _status(repo_root: Any, *, tier: str = "main", viewer: Any = None) -> dict[str, Any]:
        seen_calls.append({"fn": "status", "tier": tier, "viewer": viewer})
        return {
            "tier": tier,
            "epoch": 7,
            "paused": False,
            "queue_length": 2,
            "queue": [
                {"branch": "feat/pub", "epic": "EPIC_001_PUB", "card_id": "S1-01", "scope_id": "public"},
                {"branch": "feat/prv", "epic": "EPIC_002_PRV", "card_id": "S1-01", "scope_id": "local_private"},
            ],
            "landed_count": 2,
            "landed": [
                {"branch": "feat/pub-old", "epic": "EPIC_001_PUB", "card_id": "S1-01", "scope_id": "public"},
                {"branch": "feat/prv-old", "epic": "EPIC_002_PRV", "card_id": "S1-01", "scope_id": "local_private"},
            ],
            "bounced_count": 2,
            "bounced": [
                {
                    "branch": "feat/pub-bad",
                    "epic": "EPIC_001_PUB",
                    "card_id": "S1-01",
                    "scope_id": "public",
                    "conflicted_paths": ["README.md", "specs/EPIC_002_PRV/_cns/work/S1-01.md"],
                },
                {
                    "branch": "feat/prv-bad",
                    "epic": "EPIC_002_PRV",
                    "card_id": "S1-01",
                    "scope_id": "local_private",
                    "conflicted_paths": ["specs/EPIC_002_PRV/_cns/work/S1-01.md"],
                },
            ],
        }

    def _ctrl(repo_root: Any, *, action: str, expected_epoch: int, actor: str, tier: str = "main", **kw: Any) -> dict[str, Any]:
        seen_calls.append({"fn": "control", "action": action, "tier": tier, "expected_epoch": expected_epoch})
        return {"tier": tier, "action": action, "epoch": expected_epoch + 1}

    fake_mt.get_merge_train_status = _status  # type: ignore[attr-defined]
    fake_mt.control_merge_train = _ctrl  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "cns_merge_train", fake_mt)

    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    st_pub, res_pub, hdr_pub = _dispatch(
        srv,
        "GET",
        "/api/merge-train/status?tier=squad&scopes=public",
        headers={"X-CNS-Scopes": "public"},
    )
    assert st_pub == 200
    vary_low = hdr_pub.get("vary", "").lower()
    assert "authorization" in vary_low and "x-cns-scopes" in vary_low
    assert seen_calls[-1]["viewer"] is not None
    assert [q["branch"] for q in res_pub["queue"]] == ["feat/pub"]
    assert res_pub["queue_length"] == 1
    assert [l["branch"] for l in res_pub["landed"]] == ["feat/pub-old"]
    assert res_pub["landed_count"] == 1
    assert [b["branch"] for b in res_pub["bounced"]] == ["feat/pub-bad"]
    assert res_pub["bounced_count"] == 1
    assert res_pub["bounced"][0]["conflicted_paths"] == ["README.md"]

    # Control forwards tier
    st_ctrl, ctrl_res, _ = _dispatch(
        srv,
        "POST",
        "/api/merge-train/control",
        body_json={"action": "pause", "tier": "squad", "expected_epoch": 7, "reason": "check"},
        csrf=True,
    )
    assert st_ctrl == 200
    assert ctrl_res["tier"] == "squad"
    assert seen_calls[-1] == {"fn": "control", "action": "pause", "tier": "squad", "expected_epoch": 7}


def test_cortex_and_merge_train_typed_errors_no_500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path, "err_map_repo", multi_user=True, local_handle="alice", local_role="leader")

    class CortexNotFoundError(RuntimeError):
        status_code = 404

    class CortexLeaseConflictError(RuntimeError):
        status_code = 409

    class MergeTrainError(RuntimeError):
        status_code = 400

    class MergeTrainCasError(MergeTrainError):
        status_code = 409

    fake_cortex = types.ModuleType("cns_cortex")

    def _inv(repo_root: Any, fact_id: str, **kw: Any) -> dict[str, Any]:
        raise CortexNotFoundError(f"missing fact {fact_id}")

    def _rec(repo_root: Any, lease_key: str, **kw: Any) -> dict[str, Any]:
        if lease_key == "missing":
            raise CortexNotFoundError("missing lease")
        raise CortexLeaseConflictError("lease conflict")

    fake_cortex.invalidate_dead_end = _inv  # type: ignore[attr-defined]
    fake_cortex.reclaim_semantic_lease = _rec  # type: ignore[attr-defined]

    fake_mt = types.ModuleType("cns_merge_train")

    def _ctrl(repo_root: Any, **kw: Any) -> dict[str, Any]:
        if kw["action"] == "skip_branch":
            raise MergeTrainError("not in queue")
        raise MergeTrainCasError("stale epoch")

    fake_mt.control_merge_train = _ctrl  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "cns_cortex", fake_cortex)
    monkeypatch.setitem(sys.modules, "cns_merge_train", fake_mt)

    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    st_f404, _, _ = _dispatch(srv, "POST", "/api/cortex/dead-end/invalidate", body_json={"fact_id": "F-404"}, csrf=True)
    assert st_f404 == 404

    st_l404, _, _ = _dispatch(
        srv, "POST", "/api/cortex/lease/reclaim", body_json={"lease_key": "missing", "expected_epoch": 1}, csrf=True
    )
    assert st_l404 == 404

    st_l409, _, _ = _dispatch(
        srv, "POST", "/api/cortex/lease/reclaim", body_json={"lease_key": "busy", "expected_epoch": 1}, csrf=True
    )
    assert st_l409 == 409

    st_mt400, _, _ = _dispatch(
        srv,
        "POST",
        "/api/merge-train/control",
        body_json={"action": "skip_branch", "branch": "feat/bounced", "expected_epoch": 1},
        csrf=True,
    )
    assert st_mt400 == 400

    st_mt409, _, _ = _dispatch(
        srv, "POST", "/api/merge-train/control", body_json={"action": "pause", "expected_epoch": 99}, csrf=True
    )
    assert st_mt409 == 409


def test_tier1_overview_lifecycle_and_items_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(
        tmp_path,
        "t1_ux_repo",
        config={"repo_id": "t1_ux_repo", "storage": {"mode": "git_indexed", "fsync_mode": "batch"}},
    )
    ep_dir = _create_epic(repo, "EPIC_001_UX", cards=2)
    arch_dir = ep_dir / "_cns" / "archive"
    trash_dir = ep_dir / "_cns" / "trash"
    arch_dir.mkdir(parents=True, exist_ok=True)
    trash_dir.mkdir(parents=True, exist_ok=True)
    (arch_dir / "S9-01.md").write_text("---\nid: S9-01\ntitle: Archived Card\nstatus: done\n---\n", encoding="utf-8")
    (trash_dir / "S9-02.md").write_text("---\nid: S9-02\ntitle: Trashed Card\nstatus: dropped\n---\n", encoding="utf-8")

    rcfg = cns_config.load_repo_config(repo / "cns" / "cns_repo_config.yaml", repo_root=repo)
    store = cns_scale._open_tier1_store(repo, cfg=rcfg)
    try:
        store.upsert_card_index(
            epic_id="EPIC_001_UX",
            card_id="S1-01",
            card_uid="EPIC_001_UX/S1-01",
            scope_id="public",
            status="in_progress",
            owner="worker-a",
            claim_epoch=1,
            priority="P1",
            stage="build",
            owns_paths=["src/a.py"],
            depends_on=[],
            meta={"title": "Build Alpha Feature", "epic_title": "UX Polish Epic"},
        )
        store.upsert_card_index(
            epic_id="EPIC_001_UX",
            card_id="S1-02",
            card_uid="EPIC_001_UX/S1-02",
            scope_id="public",
            status="done",
            owner="worker-b",
            claim_epoch=2,
            priority="P2",
            stage="verify",
            owns_paths=["tests/a.py"],
            depends_on=["S1-01"],
            meta={"title": "Verify Alpha Feature", "epic_title": "UX Polish Epic"},
        )
    finally:
        store.close()

    srv = _make_unbound_server(repo, monkeypatch, writable=True)
    st_ov, ov, _ = _dispatch(srv, "GET", "/api/overview.json")
    assert st_ov == 200
    assert ov["source"] == "sqlite"
    assert ov["meta"]["counts"]["epics"] == 1
    assert ov["meta"]["counts"]["cards"] == 2
    assert ov["meta"]["counts"]["done"] == 1
    assert ov["meta"]["counts"]["in_progress"] == 1
    ep0 = ov["epics"][0]
    assert ep0["title"] == "UX Polish Epic"
    assert ep0["done"] == 1 and ep0["total"] == 2 and ep0["in_progress"] == 1
    assert ep0["status"] == "in_progress"
    assert isinstance(ov["items"], list) and len(ov["items"]) == 2
    assert ov["items"][0]["title"] == "Build Alpha Feature"
    assert isinstance(ov["board"], dict) and ov["board"]["total_cards"] == 2
    assert isinstance(ov["sentinels"], list)
    assert isinstance(ov["human_waits"], list)
    assert isinstance(ov["owner_inbox"], list)

    st_lc, lc, _ = _dispatch(srv, "GET", "/api/cards/lifecycle?limit=50")
    assert st_lc == 200
    assert lc["source"] == "sqlite"
    assert lc["archived_count"] == 1
    assert lc["trashed_count"] == 1
    assert lc["archived"][0]["id"] == "S9-01"
    assert lc["trashed"][0]["id"] == "S9-02"

    st_it, it_page, _ = _dispatch(srv, "GET", "/api/items?epic=EPIC_001_UX&stage=build&limit=50")
    assert st_it == 200
    assert len(it_page["items"]) == 1
    row = it_page["items"][0]
    assert row["id"] == "S1-01" and row["card_id"] == "S1-01"
    assert row["title"] == "Build Alpha Feature"
    assert row["claimed_by"] == "worker-a" and row["owner"] == "worker-a"
    assert row["epic"] == "EPIC_001_UX" and row["stage"] == "build" and row["status"] == "in_progress"
    assert row["updated_at"]
