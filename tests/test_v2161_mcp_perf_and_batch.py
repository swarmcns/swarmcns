"""Regression, benchmark, concurrency, privacy, and batch tests for SwarmCNS v2.16.1.

Covers:
1. Warm cns_search / cns_card_read / cns_overview < 50ms on a realistic multi-epic 120-card repo.
2. Concurrent 8-bot HTTP MCP throughput without 20-44s GIL pileup (single-flight snapshot cache).
3. Viewer-isolated cache non-interference across public / repo_private / local_private / custom scopes.
4. Immediate cache invalidation on local MCP writes, external file edits, and sidecar scope edits/corruption.
5. _tool_search() pre-filters by query terms BEFORE calling parse_card() while preserving 100% PRIV-06 / ViewerContext fail-closed isolation and zero existence oracles.
6. Bounded cns_new_cards_batch (1..50): single sorted epic_lock, single render/validate, render=False burst mode, auto_id, atomic pre-validation, bind_epic/bind_card enforcement, and profile matrix (cos=90 / full=92, core=20 unchanged).
7. BUG-01: PRIV-05 exempts SwarmCNS board MSG-* reply_to IDs while still flagging actual email PII.
"""

from __future__ import annotations

import concurrent.futures
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_mcp  # noqa: E402
import cns_mcp_http  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402


def _is_ci_runner() -> bool:
    """Return True when running inside a CI environment (ignores explicit falsey values)."""
    return os.environ.get("CI", "").strip().lower() in ("1", "true", "yes")


def _perf_budget_ms(local_ms: float, *, ci_ms: float) -> float:
    """Keep strict local perf thresholds while giving shared CI / macOS runners headroom."""
    if _is_ci_runner():
        return ci_ms
    return local_ms


def _seed_multi_epic_repo(
    tmp_path: Path,
    *,
    num_epics: int = 6,
    cards_per_epic: int = 20,
    with_private_epic: bool = True,
) -> Path:
    """Create a realistic multi-epic repo with 120+ cards plus an optional private stream epic."""
    repo = tmp_path / "perf_repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n"
        "  repo_posture: public\n"
        "  private_storage_root: .cns-local/private\n"
        "streams:\n"
        "  - id: specs\n"
        "    label: Specs\n"
        "    kind: epics_dir\n"
        "    paths: ['specs']\n"
        "    visibility: public\n",
        encoding="utf-8",
    )
    for e_idx in range(1, num_epics + 1):
        ep_dir = repo / "specs" / f"EPIC_{e_idx:03d}_PRF"
        epic_mod.init_epic(ep_dir, f"EPIC_{e_idx:03d}_PRF", f"Performance Epic {e_idx}")
        ep = epic_mod.load_epic(ep_dir, repo_root=repo)
        with epic_mod.epic_lock(ep):
            for c_idx in range(1, cards_per_epic + 1):
                cid = f"S1-{c_idx:02d}"
                extra_kw = "quantum_needle_token" if (e_idx == 2 and c_idx == 7) else f"worker_item_{e_idx}_{c_idx}"
                epic_mod.new_card(
                    ep,
                    cid,
                    f"Task {e_idx}-{c_idx} {extra_kw}",
                    "S1",
                    scope=f"Scope details for {extra_kw}.",
                    _locked=True,
                )
            epic_mod.render_epic(ep)

    if with_private_epic:
        priv_dir = repo / ".cns-local" / "private" / "EPIC_999_SEC"
        epic_mod.init_epic(priv_dir, "EPIC_999_SEC", "Private Secret Epic")
        (repo / ".cns-local" / "cns_local_streams.yaml").write_text(
            "streams:\n"
            "  - id: private_secret\n"
            "    label: Private Secret\n"
            "    kind: epics_dir\n"
            "    paths: ['.cns-local/private']\n"
            "    visibility: local_private\n"
            "    local_private: true\n",
            encoding="utf-8",
        )
        priv_ep = epic_mod.load_epic(priv_dir, repo_root=repo)
        with epic_mod.epic_lock(priv_ep):
            epic_mod.new_card(
                priv_ep,
                "S1-01",
                "Secret quantum_needle_token confidential roadmap",
                "S1",
                visibility="private",
                scope="Confidential private details.",
                _locked=True,
            )
            epic_mod.render_epic(priv_ep)

    cns_mcp.invalidate_mcp_caches(repo)
    return repo


def test_warm_search_card_read_and_overview_under_50ms(tmp_path: Path) -> None:
    """Warm cns_search, cns_card_read, and cns_overview must all complete in <50ms on a 120-card repo."""
    repo = _seed_multi_epic_repo(tmp_path, num_epics=6, cards_per_epic=20)
    srv = cns_mcp.CnsMcpServer(repo, profile="full", is_http=True)

    # Cold warm-up pass
    cold_search = cns_mcp._tool_search(srv, {"query": "quantum_needle_token", "scope": "cards", "limit": 10})
    assert len(cold_search["cards"]) == 1
    assert cold_search["cards"][0]["id"] == "S1-07"
    assert cold_search["cards"][0]["epic"] == "EPIC_002_PRF"
    cns_mcp._tool_overview(srv, {"lite": True})
    cns_mcp._tool_card_read(srv, {"epic": "EPIC_002_PRF", "card_id": "S1-07"})

    # Warm timings (median of 5 runs)
    search_ms: list[float] = []
    read_ms: list[float] = []
    overview_ms: list[float] = []
    for _ in range(5):
        t0 = time.perf_counter()
        res_s = cns_mcp._tool_search(srv, {"query": "quantum_needle_token", "scope": "cards", "limit": 10})
        search_ms.append((time.perf_counter() - t0) * 1000.0)
        assert len(res_s["cards"]) == 1

        t0 = time.perf_counter()
        res_r = cns_mcp._tool_card_read(srv, {"epic": "EPIC_002_PRF", "card_id": "S1-07"})
        read_ms.append((time.perf_counter() - t0) * 1000.0)
        assert res_r["card_id"] == "S1-07"

        t0 = time.perf_counter()
        res_o = cns_mcp._tool_overview(srv, {"lite": True})
        overview_ms.append((time.perf_counter() - t0) * 1000.0)
        assert len(res_o["epics"]) == 6

    search_ms.sort()
    read_ms.sort()
    overview_ms.sort()
    warm_budget_ms = _perf_budget_ms(50.0, ci_ms=150.0)
    assert search_ms[2] < warm_budget_ms, (
        f"Warm cns_search median {search_ms[2]:.1f}ms >= {warm_budget_ms:.1f}ms"
    )
    assert read_ms[2] < warm_budget_ms, (
        f"Warm cns_card_read median {read_ms[2]:.1f}ms >= {warm_budget_ms:.1f}ms"
    )
    assert overview_ms[2] < warm_budget_ms, (
        f"Warm cns_overview median {overview_ms[2]:.1f}ms >= {warm_budget_ms:.1f}ms"
    )


def test_tool_search_prefilters_before_parse_card_and_blocks_private_hits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_tool_search must only parse_card() on matching hits while enforcing fail-closed sidecar/PRIV-06 blocks."""
    repo = _seed_multi_epic_repo(tmp_path, num_epics=4, cards_per_epic=25, with_private_epic=True)
    pub_srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)

    # Warm snapshot
    first = cns_mcp._tool_search(pub_srv, {"query": "quantum_needle_token", "scope": "cards", "limit": 10})
    assert [c["epic"] for c in first["cards"]] == ["EPIC_002_PRF"]

    # Spy on parse_card: searching for a 1-hit needle across 100+ cards must call parse_card ONCE, not 100+ times.
    parse_calls: list[Path] = []
    orig_parse = epic_mod.parse_card

    def _spy_parse(path: Path, *args: Any, **kwargs: Any) -> Any:
        parse_calls.append(Path(path))
        return orig_parse(path, *args, **kwargs)

    monkeypatch.setattr(epic_mod, "parse_card", _spy_parse)
    res_hit = cns_mcp._tool_search(pub_srv, {"query": "quantum_needle_token", "scope": "cards", "limit": 10})
    assert len(res_hit["cards"]) == 1
    assert len(parse_calls) == 1, f"Expected parse_card called once on 1 matching hit, got {len(parse_calls)}"

    # Searching for a non-matching term must call parse_card ZERO times!
    parse_calls.clear()
    res_miss = cns_mcp._tool_search(pub_srv, {"query": "nonexistent_xyz_99999", "scope": "cards", "limit": 10})
    assert res_miss["cards"] == []
    assert len(parse_calls) == 0, f"Expected 0 parse_card calls on miss, got {len(parse_calls)}"

    # Narrow matching card's sidecar scope to local_private -> public viewer MUST NOT see it (zero existence oracle),
    # and invalidation must take effect immediately even under is_http=True!
    http_pub_srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=True)
    assert len(cns_mcp._tool_search(http_pub_srv, {"query": "quantum_needle_token", "scope": "cards"})["cards"]) == 1

    sc_dir = repo / ".cns-local"
    sc_dir.mkdir(parents=True, exist_ok=True)
    (sc_dir / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_002_PRF/_cns/work/S1-07.md": "local_private"}),
        encoding="utf-8",
    )
    res_blocked = cns_mcp._tool_search(http_pub_srv, {"query": "quantum_needle_token", "scope": "cards"})
    assert res_blocked["cards"] == [], "Sidecar-narrowed local_private card leaked to readonly viewer!"

    # Corrupt sidecar JSON -> fail closed immediately!
    (sc_dir / "storage_scopes_default.json").write_text("{corrupt json", encoding="utf-8")
    res_corrupt = cns_mcp._tool_search(http_pub_srv, {"query": "worker_item_1_1", "scope": "cards"})
    assert res_corrupt["cards"] == [], "Corrupt sidecar failed open instead of fail-closed!"


def test_viewer_isolated_cache_and_immediate_write_invalidation(tmp_path: Path) -> None:
    """Public and local_private viewers must never share snapshot cache entries, and writes invalidate immediately."""
    repo = _seed_multi_epic_repo(tmp_path, num_epics=2, cards_per_epic=8, with_private_epic=True)
    pub_srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=True)
    priv_srv = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        allowed_scopes={"public", "repo_private", "local_private"},
        is_http=True,
    )

    # Full private viewer warms cache first (sees both public + private cards matching quantum_needle_token)
    priv_res = cns_mcp._tool_search(
        priv_srv, {"query": "quantum_needle_token", "scope": "cards", "exclude_private": False}
    )
    assert len(priv_res["cards"]) == 2
    assert {c["epic"] for c in priv_res["cards"]} == {"EPIC_002_PRF", "EPIC_999_SEC"}

    # Readonly public viewer MUST NOT inherit private viewer's cached snapshot
    pub_res = cns_mcp._tool_search(pub_srv, {"query": "quantum_needle_token", "scope": "cards"})
    assert len(pub_res["cards"]) == 1
    assert pub_res["cards"][0]["epic"] == "EPIC_002_PRF"

    # Local MCP write (cns_new_card via handle_message) MUST invalidate cache immediately (0ms delay)
    cos_srv = cns_mcp.CnsMcpServer(repo, profile="cos", is_http=True)
    write_resp = cos_srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "cns_new_card",
                "arguments": {
                    "epic": "EPIC_001_PRF",
                    "card_id": "S1-99",
                    "stage": "S1",
                    "title": "Freshly written hyper_unique_marker_v2161",
                },
            },
        }
    )
    assert write_resp is not None and not write_resp["result"]["isError"]

    after_search = cns_mcp._tool_search(pub_srv, {"query": "hyper_unique_marker_v2161", "scope": "cards"})
    assert [c["id"] for c in after_search["cards"]] == ["S1-99"]


def test_cns_new_cards_batch_atomic_single_lock_render_and_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """cns_new_cards_batch creates 1..50 cards in one lock + one render/validate and enforces all security gates."""
    repo = _seed_multi_epic_repo(tmp_path, num_epics=2, cards_per_epic=3, with_private_epic=False)

    # Profile matrix checks: cos=93, full=96, core=20 unchanged, cloud_worker=14 unchanged, primitives=7 unchanged
    assert len(cns_mcp.CORE_PROFILE_TOOLS) == 20
    assert "cns_new_cards_batch" not in cns_mcp.CORE_PROFILE_TOOLS
    assert len(cns_mcp.CLOUD_WORKER_PROFILE_TOOLS) == 14
    assert "cns_new_cards_batch" not in cns_mcp.CLOUD_WORKER_PROFILE_TOOLS
    assert len(cns_mcp.PRIMITIVES_PROFILE_TOOLS) == 7
    assert len(cns_mcp.TOOL_REGISTRY) == 96

    for denied_profile in ("readonly", "owner_readonly", "inbox_only", "primitives", "cloud_worker", "core"):
        dsrv = cns_mcp.CnsMcpServer(repo, profile=denied_profile)
        resp = dsrv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "cns_new_cards_batch",
                    "arguments": {
                        "epic": "EPIC_001_PRF",
                        "cards": [{"title": "Blocked batch card", "auto_id": True}],
                    },
                },
            }
        )
        assert resp is not None and resp["result"]["isError"]
        assert "ProfileDeniedError" in resp["result"]["content"][0]["text"]

    # Spy on epic_lock and render_epic to prove SINGLE lock + SINGLE render for 20 cards
    lock_count = 0
    render_count = 0
    orig_lock = epic_mod.epic_lock
    orig_render = epic_mod.render_epic

    def _spy_lock(ep: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal lock_count
        lock_count += 1
        return orig_lock(ep, *args, **kwargs)

    def _spy_render(ep: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal render_count
        render_count += 1
        return orig_render(ep, *args, **kwargs)

    monkeypatch.setattr(epic_mod, "epic_lock", _spy_lock)
    monkeypatch.setattr(epic_mod, "render_epic", _spy_render)

    cos_srv = cns_mcp.CnsMcpServer(repo, profile="cos", is_http=True)
    batch_items = [
        {"title": f"Batch generated item {i}", "stage": "S1", "auto_id": True, "tags": ["batch"]}
        for i in range(1, 21)
    ]
    t0 = time.perf_counter()
    resp = cos_srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "cns_new_cards_batch",
                "arguments": {
                    "epic": "EPIC_001_PRF",
                    "cards": batch_items,
                    "render": True,
                    "validate": True,
                },
            },
        }
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert resp is not None and not resp["result"]["isError"], resp
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["ok"] is True
    assert payload["count"] == 20
    assert payload["rendered"] is True
    assert payload["rendered_epics"] == ["EPIC_001_PRF"]
    assert payload["validations"]["EPIC_001_PRF"]["ok"] is True
    assert len({c["card_id"] for c in payload["cards"]}) == 20
    assert lock_count == 1, f"Expected 1 epic_lock for 20 cards, got {lock_count}"
    assert render_count == 1, f"Expected 1 render_epic for 20 cards, got {render_count}"
    batch_budget_ms = _perf_budget_ms(2000.0, ci_ms=5000.0)
    assert elapsed_ms < batch_budget_ms, (
        f"20-card batch took {elapsed_ms:.1f}ms >= {batch_budget_ms:.1f}ms"
    )

    # Burst mode (render=False, validate=False) must skip render_epic completely
    lock_count = 0
    render_count = 0
    burst_resp = cos_srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "cns_new_cards_batch",
                "arguments": {
                    "epic": "EPIC_002_PRF",
                    "cards": [
                        {"card_id": "S2-01", "stage": "S2", "title": "Burst card 1"},
                        {"card_id": "S2-02", "stage": "S2", "title": "Burst card 2"},
                    ],
                    "render": False,
                    "validate": False,
                },
            },
        }
    )
    assert burst_resp is not None and not burst_resp["result"]["isError"]
    assert lock_count == 1
    assert render_count == 0

    # Atomic pre-validation: duplicate ID or >50 cards or DangerousCardError writes ZERO partial cards
    before_files = sorted(p.name for p in (repo / "specs" / "EPIC_002_PRF" / "_cns" / "work").glob("*.md"))
    dup_resp = cos_srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "cns_new_cards_batch",
                "arguments": {
                    "epic": "EPIC_002_PRF",
                    "cards": [
                        {"card_id": "S3-01", "stage": "S3", "title": "Should not be written"},
                        {"card_id": "S3-01", "stage": "S3", "title": "Duplicate ID"},
                    ],
                },
            },
        }
    )
    assert dup_resp is not None and dup_resp["result"]["isError"]
    after_files = sorted(p.name for p in (repo / "specs" / "EPIC_002_PRF" / "_cns" / "work").glob("*.md"))
    assert before_files == after_files, "Partial card written on failed batch validation!"

    # Bound enforcement (> MAX_MCP_BATCH_CARDS rejected)
    over_resp = cos_srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "cns_new_cards_batch",
                "arguments": {
                    "epic": "EPIC_002_PRF",
                    "cards": [{"title": f"Item {i}", "auto_id": True} for i in range(cns_mcp.MAX_MCP_BATCH_CARDS + 1)],
                },
            },
        }
    )
    assert over_resp is not None and over_resp["result"]["isError"]

    # Bound server enforcement: dict entries inside cards[] cannot escape bind_epic
    bound_srv = cns_mcp.CnsMcpServer(repo, profile="cos", bind_epic="EPIC_001_PRF")
    esc_resp = bound_srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "cns_new_cards_batch",
                "arguments": {
                    "epic": "EPIC_001_PRF",
                    "cards": [{"epic": "EPIC_002_PRF", "card_id": "S3-99", "stage": "S3", "title": "Escape"}],
                },
            },
        }
    )
    assert esc_resp is not None and esc_resp["result"]["isError"]
    assert "deny_epic_or_card_binding_mismatch" in esc_resp["result"]["content"][0]["text"]


def test_concurrent_http_mcp_inprocess_multibot_singleflight(tmp_path: Path) -> None:
    """8 concurrent threads hitting process_mcp_http_request simultaneously (cold + warm) stay fast with zero leaks."""
    repo = _seed_multi_epic_repo(tmp_path, num_epics=5, cards_per_epic=20, with_private_epic=True)
    tok_info = cns_mcp_http.ensure_mcp_http_token(
        repo, label="inproc-bot", profile="cos", allowed_scopes=["public", "repo_private"]
    )
    token = tok_info["token"]
    sessions = cns_mcp_http.McpHttpSessionStore()
    limiter = cns_mcp_http.McpHttpRateLimiter(max_requests=500, window_seconds=60.0)

    def _call(method: str, params: dict[str, Any], req_id: int, *, sid: str | None = None) -> tuple[dict[str, Any], str | None]:
        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode("utf-8")
        res = cns_mcp_http.process_mcp_http_request(
            repo,
            host="127.0.0.1",
            host_header="127.0.0.1:8768",
            auth_header=f"Bearer {token}",
            body_bytes=body,
            profile="cos",
            session_store=sessions,
            session_id_header=sid,
            protocol_version_header="2025-06-18",
            rate_limiter=limiter,
        )
        assert res.get("status_code") == 200, res
        out_sid = (res.get("headers") or {}).get("Mcp-Session-Id") or sid
        payload = res.get("body")
        if isinstance(payload, (bytes, bytearray)):
            payload = json.loads(payload.decode("utf-8"))
        elif isinstance(payload, str):
            payload = json.loads(payload)
        return payload, out_sid

    _init, sid = _call(
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "inproc-test", "version": "1.0"}},
        0,
    )
    assert sid

    # 8 concurrent threads hit COLD snapshot simultaneously (exercises single-flight deduplication!)
    def _bot_cold(bot_idx: int) -> float:
        t_b = time.perf_counter()
        r1, _ = _call("tools/call", {"name": "cns_search", "arguments": {"query": "quantum_needle_token", "scope": "cards"}}, bot_idx * 10 + 1, sid=sid)
        assert not r1["result"]["isError"]
        p1 = json.loads(r1["result"]["content"][0]["text"])
        assert len(p1["cards"]) == 1 and p1["cards"][0]["epic"] == "EPIC_002_PRF"
        return (time.perf_counter() - t_b) * 1000.0

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(_bot_cold, range(8)))

    # Warm overview + card_read once before measuring warm multi-bot throughput
    _call("tools/call", {"name": "cns_overview", "arguments": {"lite": True}}, 50, sid=sid)

    # 8 concurrent threads hit WARM search + card_read + overview (24 requests)
    def _bot_warm(bot_idx: int) -> float:
        t_b = time.perf_counter()
        r1, _ = _call("tools/call", {"name": "cns_search", "arguments": {"query": "quantum_needle_token", "scope": "cards"}}, 100 + bot_idx * 10 + 1, sid=sid)
        r2, _ = _call("tools/call", {"name": "cns_card_read", "arguments": {"epic": "EPIC_002_PRF", "card_id": "S1-07"}}, 100 + bot_idx * 10 + 2, sid=sid)
        r3, _ = _call("tools/call", {"name": "cns_overview", "arguments": {"lite": True}}, 100 + bot_idx * 10 + 3, sid=sid)
        assert not r1["result"]["isError"]
        assert not r2["result"]["isError"]
        assert not r3["result"]["isError"]
        p1 = json.loads(r1["result"]["content"][0]["text"])
        assert all(c["epic"] != "EPIC_999_SEC" for c in p1["cards"])
        return (time.perf_counter() - t_b) * 1000.0

    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        warm_latencies = list(ex.map(_bot_warm, range(8)))
    wall_ms = (time.perf_counter() - t0) * 1000.0
    inproc_budget_ms = _perf_budget_ms(4000.0, ci_ms=12000.0)
    assert wall_ms < inproc_budget_ms, (
        f"8 concurrent in-process HTTP MCP bots took {wall_ms:.1f}ms "
        f"(budget={inproc_budget_ms:.0f}ms, max_bot={max(warm_latencies):.1f}ms)"
    )


def test_concurrent_http_mcp_multibot_throughput(tmp_path: Path) -> None:
    """8 concurrent live loopback HTTP MCP bots hitting search/overview/card_read finish cleanly without GIL pileups."""
    repo = _seed_multi_epic_repo(tmp_path, num_epics=5, cards_per_epic=20, with_private_epic=True)
    tok_info = cns_mcp_http.ensure_mcp_http_token(
        repo, label="perf-bot", profile="cos", allowed_scopes=["public", "repo_private"]
    )
    token = tok_info["token"]
    try:
        httpd = cns_mcp_http.create_mcp_http_server(
            repo, host="127.0.0.1", port=0, profile="cos"
        )
    except PermissionError:
        pytest.skip("Loopback TCP bind blocked in restricted sandbox")
    port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    session_id_box: list[str] = []

    def _rpc(method: str, params: dict[str, Any], req_id: int, *, session_id: str | None = None) -> tuple[dict[str, Any], str | None]:
        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode("utf-8")
        headers = {
            "Host": f"127.0.0.1:{port}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2025-06-18",
        }
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            conn.request("POST", "/mcp", body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            assert resp.status == 200, f"HTTP {resp.status}: {raw}"
            sid = resp.getheader("Mcp-Session-Id") or session_id
            return json.loads(raw), sid
        finally:
            conn.close()

    try:
        # Initialize MCP HTTP session once
        try:
            _init_resp, sid = _rpc(
                "initialize",
                {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "perf-test", "version": "1.0"}},
                0,
            )
        except PermissionError:
            pytest.skip("Loopback TCP connect blocked in restricted sandbox")
        assert sid
        session_id_box.append(sid)

        # Cold warm-up over live HTTP (search + overview)
        r_init, _ = _rpc(
            "tools/call",
            {"name": "cns_search", "arguments": {"query": "quantum_needle_token", "scope": "cards"}},
            1,
            session_id=sid,
        )
        assert not r_init["result"]["isError"]
        init_payload = json.loads(r_init["result"]["content"][0]["text"])
        assert len(init_payload["cards"]) == 1
        assert init_payload["cards"][0]["epic"] == "EPIC_002_PRF"
        r_init_ov, _ = _rpc(
            "tools/call",
            {"name": "cns_overview", "arguments": {"lite": True}},
            2,
            session_id=sid,
        )
        assert not r_init_ov["result"]["isError"]

        # 8 concurrent bots running search + card_read + overview (24 live HTTP MCP calls)
        def _bot(bot_idx: int) -> float:
            t_b = time.perf_counter()
            r1, _ = _rpc("tools/call", {"name": "cns_search", "arguments": {"query": "quantum_needle_token", "scope": "cards"}}, bot_idx * 10 + 1, session_id=sid)
            r2, _ = _rpc("tools/call", {"name": "cns_card_read", "arguments": {"epic": "EPIC_002_PRF", "card_id": "S1-07"}}, bot_idx * 10 + 2, session_id=sid)
            r3, _ = _rpc("tools/call", {"name": "cns_overview", "arguments": {"lite": True}}, bot_idx * 10 + 3, session_id=sid)
            assert not r1["result"]["isError"]
            assert not r2["result"]["isError"]
            assert not r3["result"]["isError"]
            # Verify private epic NEVER leaks to public/repo_private bot
            p1 = json.loads(r1["result"]["content"][0]["text"])
            assert all(c["epic"] != "EPIC_999_SEC" for c in p1["cards"])
            return (time.perf_counter() - t_b) * 1000.0

        t_start = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            bot_latencies = list(ex.map(_bot, range(8)))
        wall_ms = (time.perf_counter() - t_start) * 1000.0
        # 5s strict local budget; 15s on contended CI runners (still catches 20-44s GIL pileups)
        max_wall_ms = _perf_budget_ms(5000.0, ci_ms=15000.0)
        assert wall_ms < max_wall_ms, (
            f"8 concurrent HTTP MCP bots took {wall_ms:.1f}ms (budget={max_wall_ms:.0f}ms, max_bot={max(bot_latencies):.1f}ms)"
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        srv_thread.join(timeout=5)


def test_priv05_ignores_board_msg_id_reply_to_but_catches_email_pii(tmp_path: Path) -> None:
    """BUG-01: PRIV-05 must exempt SwarmCNS board MSG-* reply_to IDs while flagging actual email PII."""
    board_msg = {
        "id": "MSG-20261229-223500-ab12cd",
        "from": "coordinator",
        "to": "atc-coordinator",
        "kind": "answer",
        "reply_to": "MSG-20261229-222327-e9fb36",
        "message": "Acknowledged directive.",
    }
    assert cns_privacy._priv05_mapping_hits(board_msg) == []
    assert cns_privacy._priv05_lexical_hits(json.dumps(board_msg)) == []

    # Real email PII or arbitrary non-MSG reply_to MUST still trigger PRIV-05
    email_msg = {"reply_to": "alice@example.com", "message": "hello"}
    assert cns_privacy._priv05_mapping_hits(email_msg) == ["reply_to PII"]
    assert cns_privacy._priv05_lexical_hits(json.dumps(email_msg)) == ["reply_to PII"]

    non_msg_reply = {"reply_to": "alice-personal-thread"}
    assert cns_privacy._priv05_mapping_hits(non_msg_reply) == ["reply_to PII"]
    assert cns_privacy._priv05_lexical_hits(json.dumps(non_msg_reply)) == ["reply_to PII"]

    sender_email_msg = {"sender_email": "bob@example.org", "reply_to": "MSG-20261229-222327-e9fb36"}
    assert cns_privacy._priv05_mapping_hits(sender_email_msg) == ["sender_email PII"]
    assert cns_privacy._priv05_lexical_hits(json.dumps(sender_email_msg)) == ["sender_email PII"]

    # Smuggling attempts with valid MSG-* prefix followed by email PII MUST be caught lexically too!
    for smuggled in (
        'reply_to: "MSG-20261229-223500-ab12@evil.com"',
        'reply_to: "MSG-20261229-223500-ab12 <alice@example.com>"',
        'reply_to: MSG-20261229-223500-ab12 <alice@example.com>',
        '{"reply_to": "MSG-20261229-223500-ab12@evil.com"}',
        'reply_to: "MSG-20261229-223500-ab12\', alice@evil.com"\nx: {{ .Values.foo }}',
        "reply_to: 'MSG-20261229-223500-ab12\", alice@evil.com'",
    ):
        assert "reply_to PII" in cns_privacy._priv05_lexical_hits(smuggled), smuggled

    # Clean unquoted YAML and inline comment forms remain exempt
    for clean_board in (
        "reply_to: MSG-20261229-223500-ab12\n",
        'reply_to: "MSG-20261229-223500-ab12" # thread\n',
        "reply_to: null\n",
    ):
        assert cns_privacy._priv05_lexical_hits(clean_board) == [], clean_board


def test_batch_binding_action_policy_and_atomicity_regressions(tmp_path: Path) -> None:
    """Verifier R1 P0/P1 regressions: bind_epic/bind_card pinning, action_policy per-item gating, and auto_id+explicit atomicity."""
    repo = _seed_multi_epic_repo(tmp_path, num_epics=1, cards_per_epic=3, with_private_epic=True)

    # 1. P0: Omitted epic + auto_id on bind_epic+bind_card token CANNOT escape to public EPIC_001_PRF
    bound_both = cns_mcp.CnsMcpServer(
        repo,
        profile="cos",
        allowed_scopes=("public", "repo_private", "local_private"),
        bind_epic="EPIC_999_SEC",
        bind_card="S1-01",
    )
    r_esc_auto = bound_both.handle_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "cns_new_cards_batch", "arguments": {"cards": [{"title": "Escape auto", "auto_id": True}]}},
    })
    assert r_esc_auto is not None and r_esc_auto["result"]["isError"]
    assert "deny_epic_or_card_binding_mismatch" in r_esc_auto["result"]["content"][0]["text"]
    assert not (repo / "specs" / "EPIC_001_PRF" / "_cns" / "work" / "S1-04.md").exists()

    # Multi-card batch on card-bound token is denied
    r_esc_multi = bound_both.handle_message({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "cns_new_cards_batch",
            "arguments": {
                "epic": "EPIC_999_SEC",
                "cards": [
                    {"card_id": "S1-01", "stage": "S1", "title": "One"},
                    {"card_id": "S1-02", "stage": "S1", "title": "Two"},
                ],
            },
        },
    })
    assert r_esc_multi is not None and r_esc_multi["result"]["isError"]
    assert "deny_epic_or_card_binding_mismatch" in r_esc_multi["result"]["content"][0]["text"]

    # Epic-bound token omitting top-level epic pins to bind_epic (EPIC_999_SEC), NOT public EPIC_001_PRF
    bound_ep_only = cns_mcp.CnsMcpServer(
        repo,
        profile="cos",
        allowed_scopes=("public", "repo_private", "local_private"),
        bind_epic="EPIC_999_SEC",
    )
    r_pinned = bound_ep_only.handle_message({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "cns_new_cards_batch", "arguments": {"cards": [{"title": "Pinned private", "auto_id": True}]}},
    })
    assert r_pinned is not None and not r_pinned["result"]["isError"], r_pinned
    pinned_payload = json.loads(r_pinned["result"]["content"][0]["text"])
    assert pinned_payload["cards"][0]["epic"] == "EPIC_999_SEC"
    assert not (repo / "specs" / "EPIC_001_PRF" / "_cns" / "work" / "S1-04.md").exists()

    # 2. P1: Mixing auto_id + explicit card_id (S1-04) in the same batch must NOT collide or leave partial cards!
    srv = cns_mcp.CnsMcpServer(repo, profile="cos", allowed_scopes=("public", "repo_private", "local_private"))
    r_mix = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {
            "name": "cns_new_cards_batch",
            "arguments": {
                "epic": "EPIC_001_PRF",
                "cards": [
                    {"auto_id": True, "stage": "S1", "title": "Auto card"},
                    {"card_id": "S1-04", "stage": "S1", "title": "Explicit S1-04"},
                ],
            },
        },
    })
    assert r_mix is not None and not r_mix["result"]["isError"], r_mix
    mix_payload = json.loads(r_mix["result"]["content"][0]["text"])
    cids = [c["card_id"] for c in mix_payload["cards"]]
    assert cids[1] == "S1-04"
    assert cids[0] != "S1-04" and len(set(cids)) == 2

    # 3. P0: action_policy.yaml forbids local_private / EPIC_999_SEC even when top-level epic is public EPIC_001_PRF
    policy_path = repo / "cns" / "action_policy.yaml"
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    policy_path.write_text(
        "version: 1\n"
        "default_verdict: permit\n"
        "rules:\n"
        "  - id: block_private_batch\n"
        "    verdict: forbid\n"
        "    tools: ['cns_new_cards_batch']\n"
        "    scopes: ['local_private']\n"
        "    reason: 'Private batch writes forbidden by policy'\n",
        encoding="utf-8",
    )
    r_pol = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {
            "name": "cns_new_cards_batch",
            "arguments": {
                "epic": "EPIC_001_PRF",
                "cards": [
                    {"card_id": "S1-50", "stage": "S1", "title": "Pub ok"},
                    {"epic": "EPIC_999_SEC", "visibility": "private", "stage": "S1", "auto_id": True, "title": "Priv sneak"},
                ],
            },
        },
    })
    assert r_pol is not None and r_pol["result"]["isError"]
    assert "ActionPolicyDeniedError" in r_pol["result"]["content"][0]["text"]
    assert not (repo / "specs" / "EPIC_001_PRF" / "_cns" / "work" / "S1-50.md").exists()


def test_snapshot_and_recall_stat_sig_cover_top_level_and_non_specs_epics(tmp_path: Path) -> None:
    """Verifier R1 P1 #3 & #4: top-level epics, owner_inbox.md, and repos without specs/ invalidate snapshot & recall caches."""
    import cns_recall

    repo = tmp_path / "no_specs_repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")

    # Top-level epic <repo>/EPIC_001_TOP + epics/EPIC_002_ALT (no specs/ directory at all!)
    epic_mod.init_epic(repo / "EPIC_001_TOP", "EPIC_001_TOP", "Top Epic")
    ep_top = epic_mod.load_epic(repo / "EPIC_001_TOP")
    epic_mod.new_card(ep_top, "S1-01", "Alpha top card", "S1")
    epic_mod.init_epic(repo / "epics" / "EPIC_002_ALT", "EPIC_002_ALT", "Alt Epic")
    ep_alt = epic_mod.load_epic(repo / "epics" / "EPIC_002_ALT")
    epic_mod.new_card(ep_alt, "S1-01", "Alpha alt card", "S1")

    srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)
    r1 = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "cns_search", "arguments": {"query": "fresh_top_needle", "scope": "cards"}},
    })
    assert r1 is not None and len(json.loads(r1["result"]["content"][0]["text"])["cards"]) == 0

    # External write to top-level EPIC_001_TOP must immediately invalidate snapshot cache
    epic_mod.new_card(ep_top, "S1-02", "Contains fresh_top_needle", "S1")
    r2 = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "cns_search", "arguments": {"query": "fresh_top_needle", "scope": "cards"}},
    })
    assert r2 is not None and len(json.loads(r2["result"]["content"][0]["text"])["cards"]) == 1

    # Recall & snapshot stat sigs must also detect new cards under custom_dir/EPIC_002_CUS (depth 2, no specs/)
    repo_alt = tmp_path / "alt_only_repo"
    repo_alt.mkdir()
    subprocess.run(["git", "-C", str(repo_alt), "init", "-q"], check=True)
    (repo_alt / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")
    epic_mod.init_epic(repo_alt / "custom_dir" / "EPIC_002_CUS", "EPIC_002_CUS", "Custom Subdir Epic")
    ep_alt2 = epic_mod.load_epic(repo_alt / "custom_dir" / "EPIC_002_CUS")
    epic_mod.new_card(ep_alt2, "S1-01", "Alpha custom card", "S1")

    srv_cus = cns_mcp.CnsMcpServer(repo_alt, profile="readonly", is_http=False)
    rc1 = srv_cus.handle_message({
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/call",
        "params": {"name": "cns_search", "arguments": {"query": "zephyr_cus_needle", "scope": "cards"}},
    })
    assert rc1 is not None and len(json.loads(rc1["result"]["content"][0]["text"])["cards"]) == 0

    cns_recall.build_or_refresh_recall_index(repo_alt)
    sig1 = cns_recall._compute_corpus_stat_signature(repo_alt)
    epic_mod.new_card(ep_alt2, "S1-02", "Beta recall zephyr_cus_needle", "S1")
    sig2 = cns_recall._compute_corpus_stat_signature(repo_alt)
    assert sig1 != sig2

    rc2 = srv_cus.handle_message({
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {"name": "cns_search", "arguments": {"query": "zephyr_cus_needle", "scope": "cards"}},
    })
    assert rc2 is not None and len(json.loads(rc2["result"]["content"][0]["text"])["cards"]) == 1

    st2 = cns_recall.build_or_refresh_recall_index(repo_alt)
    assert st2.get("indexed", 0) >= 1
    qres = cns_recall.query_recall(repo_alt, "zephyr_cus_needle", refresh=True)
    assert qres.get("anchors"), qres

    # Verifier R2 P1 #2: privacy redirect inside cns_new_cards_batch on bind_epic token must fail closed cleanly (no NameError)
    repo_redir = _seed_multi_epic_repo(tmp_path / "redir_case", num_epics=1, cards_per_epic=1, with_private_epic=True)
    (repo_redir / ".cns-local" / "privacy_policy.yaml").write_text(
        "repo_posture: public\nauto_redirect_enabled: true\n",
        encoding="utf-8",
    )
    bound_pub = cns_mcp.CnsMcpServer(
        repo_redir,
        profile="cos",
        allowed_scopes=("public", "repo_private", "local_private"),
        bind_epic="EPIC_001_PRF",
    )
    r_redir = bound_pub.handle_message({
        "jsonrpc": "2.0",
        "id": 12,
        "method": "tools/call",
        "params": {
            "name": "cns_new_cards_batch",
            "arguments": {
                "epic": "EPIC_001_PRF",
                "cards": [{"title": "Private redirect attempt", "visibility": "private", "auto_id": True}],
            },
        },
    })
    assert r_redir is not None and r_redir["result"]["isError"]
    err_txt = r_redir["result"]["content"][0]["text"]
    assert "NameError" not in err_txt and "outside token bind_epic" in err_txt


def test_bug02_board_priority_quota_human_bookkeeping_uid_isolation_and_auto_unpin(tmp_path: Path) -> None:
    """BUG-02: Non-directive human bookkeeping answers never pin or consume agent quota; local agents isolate buckets; stale/superseded pins auto-unpin."""
    import cns_board
    import cns_board_relay
    from datetime import datetime, timedelta, timezone

    assert cns_board.DEFAULT_MAX_UNACKED_CRITICAL_PER_AGENT == 25
    assert cns_board_relay.DEFAULT_MAX_UNACKED_CRITICAL_PER_AGENT == 25
    assert cns_board.DEFAULT_STALE_PIN_HOURS == 168

    repo = _seed_multi_epic_repo(tmp_path / "board_quota_repo", num_epics=1, cards_per_epic=2, with_private_epic=False)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo:\n  name: board-quota-test\nboard:\n  max_unacked_critical_per_agent: 2\n  stale_pin_hours: 24\n",
        encoding="utf-8",
    )

    # 1. Non-directive human_owner / human_collaborator bookkeeping answers/notes MUST NOT pin
    for kind in ("answer", "note", "checkin", "handoff"):
        msg = cns_board.post_message(
            repo,
            from_agent="owner",
            sender_type="human_owner",
            kind=kind,
            priority="normal",
            message=f"[followon-resolved:FO-20261230-001] done by owner (cli): routine {kind}",
        )
        assert not msg.get("quarantined")
        assert cns_board._entry_is_critical_class(msg) is False
    assert cns_board._entry_is_critical_class(
        {"sender_type": "human_owner", "kind": "status", "priority": "normal", "message": "ok"}
    ) is False

    collab_note = cns_board.post_message(
        repo,
        from_agent="collab-user",
        sender_type="human_collaborator",
        kind="answer",
        priority="normal",
        message="Routine collaborator answer",
    )
    assert cns_board._entry_is_critical_class(collab_note) is False

    snap0 = cns_board.collect_board_snapshot(repo, message_limit=50)
    assert snap0["pinned_critical_count"] == 0

    # 2. Exempt human_owner directives still pin, and NEVER count against non-exempt local agents
    for i in range(4):
        d = cns_board.post_message(
            repo,
            from_agent="owner",
            sender_type="human_owner",
            kind="directive",
            priority="high",
            message=f"Owner directive {i}",
        )
        assert not d.get("quarantined")
        assert cns_board._entry_is_critical_class(d) is True

    # Distinct local agents under the SAME OS user get independent quota buckets (cap=2 each)
    for agent_name in ("atc-coordinator", "worker-alpha"):
        m1 = cns_board.post_message(
            repo, from_agent=agent_name, kind="directive", priority="high", message=f"{agent_name} dir 1"
        )
        m2 = cns_board.post_message(
            repo, from_agent=agent_name, kind="directive", priority="high", message=f"{agent_name} dir 2"
        )
        m3 = cns_board.post_message(
            repo, from_agent=agent_name, kind="directive", priority="high", message=f"{agent_name} dir 3 overflow"
        )
        assert not m1.get("quarantined"), m1
        assert not m2.get("quarantined"), m2
        assert m3.get("quarantined") is True, m3

    # 3. Anti-bypass: same sender CANNOT self-unpin via reply_to, while another agent/owner CAN supersede
    snap_pre = cns_board.collect_board_snapshot(repo, message_limit=50)
    alpha_msgs = [m for m in snap_pre["messages"] if m.get("from_agent") == "worker-alpha" and m.get("kind") == "directive"]
    assert len(alpha_msgs) == 2
    target_alpha_id = alpha_msgs[0]["id"]

    # Self-reply from worker-alpha MUST NOT unpin target_alpha_id
    cns_board.post_message(
        repo,
        from_agent="worker-alpha",
        kind="answer",
        priority="normal",
        reply_to=target_alpha_id,
        message="Self-reply attempt to clear own quota",
    )
    m_still_blocked = cns_board.post_message(
        repo, from_agent="worker-alpha", kind="directive", priority="high", message="still blocked"
    )
    assert m_still_blocked.get("quarantined") is True

    # Reply from a different agent (coordinator) supersedes target_alpha_id -> frees 1 quota slot
    cns_board.post_message(
        repo,
        from_agent="coordinator",
        kind="answer",
        priority="normal",
        reply_to=target_alpha_id,
        message="Handled and superseded.",
    )
    m_now_allowed = cns_board.post_message(
        repo, from_agent="worker-alpha", kind="directive", priority="high", message="now allowed after supersede"
    )
    assert not m_now_allowed.get("quarantined"), m_now_allowed

    # 4. needs_human=True AND exempt human_owner directives CANNOT be superseded by an unverified agent reply
    owner_dir = cns_board.post_message(
        repo,
        from_agent="owner",
        sender_type="human_owner",
        kind="directive",
        priority="high",
        message="Owner directive must resist worker reply_to unpin",
    )
    cns_board.post_message(
        repo,
        from_agent="coordinator",
        kind="answer",
        priority="normal",
        reply_to=owner_dir["id"],
        message="Worker reply cannot unpin owner directive",
    )
    nh = cns_board.post_message(
        repo,
        from_agent="worker-beta",
        kind="escalation",
        priority="high",
        needs_human=True,
        message="Human decision needed",
    )
    cns_board.post_message(
        repo,
        from_agent="coordinator",
        kind="answer",
        priority="normal",
        reply_to=nh["id"],
        message="Agent trying to close needs_human",
    )
    snap_nh = cns_board.collect_board_snapshot(repo, message_limit=50)
    assert owner_dir["id"] in snap_nh["pinned_message_ids"]
    assert nh["id"] in snap_nh["pinned_message_ids"]

    # 4b. multi_user local leader stamps leader_verified=True (sharded mirror parity) while worker agent on leader's machine is NOT exempt
    mu_repo = _seed_multi_epic_repo(tmp_path / "mu_board_quota", num_epics=1, cards_per_epic=1, with_private_epic=False)
    (mu_repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo:\n  name: mu-board-test\n"
        "team:\n  mode: multi_user\n  leader: alice\n  members:\n"
        "    - handle: alice\n      uid: u-alice\n      role: leader\n"
        "board:\n  mode: sharded\n  max_unacked_critical_per_agent: 1\n",
        encoding="utf-8",
    )
    cns_board.init_sharded_channels(mu_repo, channels=["global"])
    for i in range(3):
        ld = cns_board.post_message(
            mu_repo,
            from_agent="alice",
            user="alice",
            uid="u-alice",
            sender_type="human_owner",
            kind="directive",
            priority="critical",
            message=f"Leader directive {i}",
        )
        assert not ld.get("quarantined"), ld
        assert ld.get("leader_verified") is True
    assert len(cns_board.list_priority_overflow(mu_repo)) == 0
    # Worker agent running on leader's machine MUST NOT be quota-exempt
    w1 = cns_board.post_message(
        mu_repo,
        from_agent="worker-1",
        user="alice",
        uid="u-alice",
        sender_type="agent",
        kind="escalation",
        priority="critical",
        message="Worker crit 1",
    )
    w2 = cns_board.post_message(
        mu_repo,
        from_agent="worker-1",
        user="alice",
        uid="u-alice",
        sender_type="agent",
        kind="escalation",
        priority="critical",
        message="Worker crit 2 overflow",
    )
    assert not w1.get("quarantined")
    assert not w1.get("leader_verified")
    assert w2.get("quarantined") is True

    # 5. Stale non-exempt pins older than stale_pin_hours (24h) auto-unpin while owner/needs_human pins stay pinned
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    synthetic = [
        {
            "id": "MSG-OLD-AGENT",
            "ts": old_ts,
            "from_agent": "worker-old",
            "sender_type": "agent",
            "kind": "directive",
            "priority": "high",
            "to": "@all",
            "message": "stale agent directive",
        },
        {
            "id": "MSG-OLD-OWNER",
            "ts": old_ts,
            "from_agent": "owner",
            "sender_type": "human_owner",
            "kind": "directive",
            "priority": "high",
            "to": "@all",
            "message": "old owner directive stays pinned",
        },
        {
            "id": "MSG-OLD-NH",
            "ts": old_ts,
            "from_agent": "worker-old",
            "sender_type": "agent",
            "kind": "escalation",
            "priority": "high",
            "needs_human": True,
            "to": "@owner",
            "message": "old needs_human stays pinned",
        },
        {
            "id": "MSG-FRESH",
            "ts": now_ts,
            "from_agent": "worker-old",
            "sender_type": "agent",
            "kind": "note",
            "priority": "normal",
            "to": "@all",
            "message": "fresh heartbeat",
        },
    ]
    bdir = cns_board.board_dir(repo)
    pinned_pairs, _eph = cns_board._partition_messages_for_rollover(synthetic, bdir=bdir)
    pinned_ids = {m["id"] for _i, m in pinned_pairs}
    assert "MSG-OLD-AGENT" not in pinned_ids
    assert "MSG-OLD-OWNER" in pinned_ids
    assert "MSG-OLD-NH" in pinned_ids

    # 6. multi_user / remote quota key collapses by uid to prevent handle rotation bypass
    m_rem_a = {"from_uid": "u-mallory", "from_agent": "alias-1"}
    m_rem_b = {"from_uid": "u-mallory", "from_agent": "alias-2"}
    assert cns_board._sender_quota_key(m_rem_a, is_multi_user=True) == "uid:u-mallory"
    assert cns_board._sender_quota_key(m_rem_b, is_multi_user=True) == "uid:u-mallory"
    assert cns_board._sender_quota_key(m_rem_a, is_remote=True) == "uid:u-mallory"
    assert cns_board._sender_quota_key(m_rem_a, is_multi_user=False, is_remote=False) == "uid:u-mallory:agent:alias-1"
    assert cns_board._sender_quota_key(m_rem_b, is_multi_user=False, is_remote=False) == "uid:u-mallory:agent:alias-2"

    # 7. Sharded channel append excludes exempt human_owner directives from non-exempt agent quota
    cns_board.init_sharded_channels(repo, channels=["squad/Q1"])
    for i in range(3):
        cns_board.append_channel_message(
            repo,
            "squad/Q1",
            {
                "id": f"SH-OWN-{i}",
                "from_uid": "nova",
                "from_agent": "owner",
                "sender_type": "human_owner",
                "kind": "directive",
                "priority": "critical",
                "message": f"owner dir {i}",
            },
        )
    sh_a = cns_board.append_channel_message(
        repo,
        "squad/Q1",
        {
            "id": "SH-AG-1",
            "from_uid": "nova",
            "from_agent": "atc-coordinator",
            "sender_type": "agent",
            "kind": "directive",
            "priority": "high",
            "message": "first agent directive in sharded channel",
        },
    )
    assert not sh_a.get("quarantined"), sh_a


def test_bug03_followon_resolve_narrowed_guard_requires_verified_done_card_receipt(tmp_path: Path) -> None:
    """BUG-03: cns_followon_resolve keeps HumanOnlyEscapeDenied for decisions & defer/drop/unverified items,
    but permits action='done' on non-decision unblocks_chain/unblocks_stream backed by a verified done card."""
    import cns_followon

    repo = _seed_multi_epic_repo(tmp_path / "fo_guard_repo", num_epics=1, cards_per_epic=2, with_private_epic=True)
    ep = epic_mod.load_epic(repo / "specs" / "EPIC_001_PRF", repo_root=repo)
    priv_ep = epic_mod.load_epic(repo / ".cns-local" / "private" / "EPIC_999_SEC", repo_root=repo)

    # Create a real verified done card (S1-01) with an intact SHA-256 verify receipt
    epic_mod.claim_card(ep, "S1-01", agent="worker-1", owns_paths=["src/app.py"])
    epic_mod.run_card_verification(ep, "S1-01", [sys.executable, "-c", "print('verify-ok')"], agent="worker-1")
    epic_mod.release_card(ep, "S1-01", status="done", agent="worker-1", note="Verified done")

    # Also verify private card S1-01 in EPIC_999_SEC
    epic_mod.claim_card(priv_ep, "S1-01", agent="worker-1", owns_paths=["src/priv_app.py"])
    epic_mod.run_card_verification(priv_ep, "S1-01", [sys.executable, "-c", "print('priv-verify-ok')"], agent="worker-1")
    epic_mod.release_card(priv_ep, "S1-01", status="done", agent="worker-1", note="Private verified done")

    # Create follow-ons covering every branch
    fo_dec = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Decision with verified card still human-only",
        source_epic="EPIC_001_PRF",
        source_card="S1-01",
        unblocks_chain="CH-1",
    )["followon"]
    fo_unverified_todo = cns_followon.add_followon(
        repo,
        kind="bug",
        title="Unblocking bug on still-todo card",
        source_epic="EPIC_001_PRF",
        source_card="S1-02",
        unblocks_chain="CH-1",
    )["followon"]
    fo_verified_src = cns_followon.add_followon(
        repo,
        kind="bug",
        title="Unblocking bug backed by verified done source_card",
        source_epic="EPIC_001_PRF",
        source_card="S1-01",
        unblocks_chain="CH-1",
    )["followon"]
    fo_promoted = cns_followon.add_followon(
        repo,
        kind="explicit",
        title="Unblocking stream follow-on promoted to card",
        source_epic="EPIC_001_PRF",
        unblocks_stream="S2",
    )["followon"]
    prom = cns_followon.promote_followon(repo, fo_promoted["id"], epic="EPIC_001_PRF", created_by="worker-1")
    prom_card_id = prom["card_ref"].split("/", 1)[1]
    fo_priv_backed = cns_followon.add_followon(
        repo,
        kind="implied",
        title="Public follow-on pointing to private verified card",
        source_epic="EPIC_999_SEC",
        source_card="S1-01",
        unblocks_chain="CH-PRIV",
    )["followon"]

    srv_cos = cns_mcp.CnsMcpServer(
        repo, profile="cos", allowed_scopes=("public", "repo_private", "local_private")
    )
    srv_pub = cns_mcp.CnsMcpServer(repo, profile="cos", allowed_scopes=("public",))

    def _call(srv: cns_mcp.CnsMcpServer, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        resp = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "cns_followon_resolve", "arguments": arguments},
        })
        assert resp is not None
        return bool(resp["result"].get("isError")), json.loads(resp["result"]["content"][0]["text"])

    # 1. kind='decision' is ALWAYS HumanOnlyEscapeDenied even with action='done' and a verified done card
    is_err, body = _call(srv_cos, {"followon_id": fo_dec["id"], "action": "done", "resolution": "Trying to bypass"})
    assert is_err and body["error_type"] == "HumanOnlyEscapeDenied"

    # 2. defer/drop/answer on unblocks_chain are ALWAYS HumanOnlyEscapeDenied even with a verified done card
    for bad_act in ("defer", "drop", "answer"):
        is_err, body = _call(
            srv_cos,
            {"followon_id": fo_verified_src["id"], "action": bad_act, "resolution": "Trying non-done action"},
        )
        assert is_err and body["error_type"] == "HumanOnlyEscapeDenied", (bad_act, body)

    # 3. action='done' on a non-done card (S1-002 is todo) MUST be denied
    is_err, body = _call(srv_cos, {"followon_id": fo_unverified_todo["id"], "action": "done", "resolution": "Not done yet"})
    assert is_err and body["error_type"] == "HumanOnlyEscapeDenied"

    # 4. action='done' on promoted card BEFORE verify+done MUST be denied
    is_err, body = _call(srv_cos, {"followon_id": fo_promoted["id"], "action": "done", "resolution": "Promoted still todo"})
    assert is_err and body["error_type"] == "HumanOnlyEscapeDenied"

    # 5. action='done' on verified done source_card SUCCEEDS and reports verified_card_ref
    is_err, body = _call(
        srv_cos,
        {"followon_id": fo_verified_src["id"], "action": "done", "resolution": "Fixed and verified on S1-01"},
    )
    assert not is_err, body
    assert body["followon"]["status"] == "done"
    assert body["verified_card_ref"] == "EPIC_001_PRF/S1-01"

    # 6. Once promoted card is verified & done, action='done' on fo_promoted SUCCEEDS
    epic_mod.claim_card(ep, prom_card_id, agent="worker-1", owns_paths=["src/prom.py"])
    epic_mod.run_card_verification(ep, prom_card_id, [sys.executable, "-c", "print('prom-ok')"], agent="worker-1")
    epic_mod.release_card(ep, prom_card_id, status="done", agent="worker-1", note="Promoted done")
    is_err, body = _call(
        srv_cos,
        {"followon_id": fo_promoted["id"], "action": "done", "resolution": "Promoted card verified done"},
    )
    assert not is_err, body
    assert body["followon"]["status"] == "done"
    assert body["verified_card_ref"] == f"EPIC_001_PRF/{prom_card_id}"

    # 7. Public-only viewer CANNOT rely on a private verified card (zero existence oracle / fail closed)
    is_err, body = _call(
        srv_pub,
        {"followon_id": fo_priv_backed["id"], "action": "done", "resolution": "Public viewer probe"},
    )
    assert is_err and body["error_type"] == "HumanOnlyEscapeDenied", body

    # 8. Tampered receipt log (SHA-256 mismatch) MUST fail closed with HumanOnlyEscapeDenied
    fo_tampered = cns_followon.add_followon(
        repo,
        kind="bug",
        title="Unblocking bug whose card receipt is later tampered",
        source_epic="EPIC_001_PRF",
        source_card="S1-01",
        unblocks_chain="CH-TAMPER",
    )["followon"]
    for rlog in (ep.root / "evidence").glob("verify-S1-01*.log"):
        rlog.write_text(rlog.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
    is_err, body = _call(
        srv_cos,
        {"followon_id": fo_tampered["id"], "action": "done", "resolution": "Tampered receipt probe"},
    )
    assert is_err and body["error_type"] == "HumanOnlyEscapeDenied", body

    # 9. Token bind_epic / bind_card prevents cross-epic / cross-card followon resolution
    srv_bound_other = cns_mcp.CnsMcpServer(
        repo,
        profile="cos",
        allowed_scopes=("public", "repo_private", "local_private"),
        bind_epic="EPIC_999_SEC",
        bind_card="S1-01",
    )
    is_err, body = _call(
        srv_bound_other,
        {"followon_id": fo_unverified_todo["id"], "action": "done", "resolution": "Cross-epic token escape"},
    )
    assert is_err and body["error_type"] == "PrivacyPolicyError", body

    # 10. Unpromoted follow-on missing source_epic CANNOT point args["epic"] at an arbitrary done card
    fo_no_src_ep = cns_followon.add_followon(
        repo,
        kind="bug",
        title="Unblocking bug missing source_epic",
        source_epic="",
        source_card="S1-01",
        unblocks_chain="CH-NOEP",
    )["followon"]
    is_err, body = _call(
        srv_cos,
        {
            "followon_id": fo_no_src_ep["id"],
            "action": "done",
            "epic": "EPIC_001_PRF",
            "resolution": "Trying caller epic override",
        },
    )
    assert is_err and body["error_type"] == "HumanOnlyEscapeDenied", body

    # 11. Sidecar-scoped non-public card redacts verified_card_ref on a public follow-on
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({f"specs/EPIC_001_PRF/_cns/work/{prom_card_id}.md": "repo_private"}),
        encoding="utf-8",
    )
    fo_sidecar = cns_followon.add_followon(
        repo,
        kind="bug",
        title="Public follow-on pointing to sidecar repo_private verified card",
        source_epic="EPIC_001_PRF",
        source_card=prom_card_id,
        unblocks_chain="CH-SIDECAR",
    )["followon"]
    is_err, body = _call(
        srv_cos,
        {"followon_id": fo_sidecar["id"], "action": "done", "resolution": "Sidecar scoped card verified"},
    )
    assert not is_err, body
    assert body["verified_card_ref"] == "[redacted]"

    # 12. Zero 1-bit existence oracle on bind_epic token between existing private epic and nonexistent epic
    srv_pub_bound = cns_mcp.CnsMcpServer(
        repo, profile="cos", allowed_scopes=("public",), bind_epic="EPIC_001_PRF"
    )
    fo_nonexist_ep = cns_followon.add_followon(
        repo,
        kind="implied",
        title="Public follow-on pointing to nonexistent epic",
        source_epic="EPIC_998_NOPE",
        source_card="S1-01",
        unblocks_chain="CH-NOPE",
    )["followon"]
    err_ex, body_ex = _call(srv_pub_bound, {"followon_id": fo_priv_backed["id"], "action": "done", "resolution": "probe"})
    err_no, body_no = _call(srv_pub_bound, {"followon_id": fo_nonexist_ep["id"], "action": "done", "resolution": "probe"})
    assert err_ex and err_no
    assert body_ex["error_type"] == body_no["error_type"] == "PrivacyPolicyError"
    assert body_ex["message"].replace(fo_priv_backed["id"], "<ID>") == body_no["message"].replace(fo_nonexist_ep["id"], "<ID>")


