"""Regression and benchmark tests for EPIC_064_WTR S1-05 dashboard & FinOps performance."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_device  # noqa: E402
import cns_finops  # noqa: E402
import cns_privacy  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402
import streams  # noqa: E402


def _http_get(url: str, *, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, headers=headers or {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, hdrs, resp.read()
    except urllib.error.HTTPError as err:
        hdrs = {k.lower(): v for k, v in err.headers.items()}
        return err.code, hdrs, err.read()


def _write_card(
    ep_dir: Path,
    card_id: str,
    title: str,
    *,
    status: str = "todo",
    visibility: str = "public",
    extra_fm: str = "",
) -> Path:
    work = ep_dir / "_cns" / "work"
    work.mkdir(parents=True, exist_ok=True)
    path = work / f"{card_id}.md"
    path.write_text(
        f"""---
id: {card_id}
title: "{title}"
kind: task
severity: P2
stage: S1
status: {status}
visibility: {visibility}
depends_on: []
created: "2026-12-20"
created_by: owner
updated: "2026-12-20"
{extra_fm}---

# {card_id} — {title}

## Scope

Test card scope.

## Acceptance

Test card acceptance.

## History

- 2026-12-20 10:00 ET — created ({status}).
""",
        encoding="utf-8",
    )
    return path


def _make_perf_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        """privacy:
  repo_posture: private_team
streams:
  - id: epics
    path: specs
    visibility: public
  - id: priv
    path: private
    visibility: local_private
    private: true
""",
        encoding="utf-8",
    )
    (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")

    # Completed epic
    done_ep = repo / "specs" / "EPIC_001_DON"
    (done_ep / "_cns").mkdir(parents=True)
    (done_ep / "_cns" / "EPIC.md").write_text(
        """---
id: EPIC_001_DON
title: Completed Epic
status: complete
visibility: public
---

# Completed Epic
""",
        encoding="utf-8",
    )
    _write_card(done_ep, "S1-01", "Done Card 1", status="done", visibility="public")
    _write_card(done_ep, "S1-02", "Done Card 2", status="done", visibility="public")

    # Active epic
    act_ep = repo / "specs" / "EPIC_002_ACT"
    (act_ep / "_cns").mkdir(parents=True)
    (act_ep / "_cns" / "EPIC.md").write_text(
        """---
id: EPIC_002_ACT
title: Active Epic
status: active
visibility: public
---

# Active Epic
""",
        encoding="utf-8",
    )
    _write_card(act_ep, "S1-01", "Active Card 1", status="in_progress", visibility="public")

    # Private epic
    priv_ep = repo / "private" / "EPIC_003_PRV"
    (priv_ep / "_cns").mkdir(parents=True)
    (priv_ep / "_cns" / "EPIC.md").write_text(
        """---
id: EPIC_003_PRV
title: Private Secret Epic
status: active
visibility: local_private
private: true
---

# Private Secret Epic
""",
        encoding="utf-8",
    )
    _write_card(priv_ep, "P1-01", "Private Secret Card", status="todo", visibility="local_private", extra_fm="private: true\n")
    return repo


def _make_ctx(repo: Path, *, cache_ttl_seconds: float = 60.0) -> cns_site._RepoContext:
    return cns_site._RepoContext(
        repo_id="perf-repo",
        raw_repo_id="perf-repo",
        repo_name="perf-repo",
        repo_root=repo.resolve(),
        config_path=None,
        extra_streams_path=None,
        exclude_private=False,
        requested_writable=False,
        forced_readonly=False,
        trust_status="trusted",
        trust_warnings=[],
        csrf_token="csrf-perf",
        cache_ttl_seconds=cache_ttl_seconds,
        epic_mod=epic,
        is_multi_repo=False,
    )


def _reference_attribute(event: dict, attr_index: dict, now_epoch: float) -> tuple[str, str, str, int, dict | None]:
    """Exact brute-force reference matching the pre-index linear _window_matches() scan."""
    windows = attr_index["windows"]
    uid_meta = attr_index["uid_meta"]
    sid_to_uids = attr_index["sid_to_uids"]
    hashed_sid_to_uids = attr_index["hashed_sid_to_uids"]
    sid_to_actors = attr_index["sid_to_actors"]

    def _matches(w: dict, ts_val: float) -> bool:
        if ts_val < float(w["start_ts"]):
            return False
        end_ts = w.get("end_ts")
        if end_ts is None:
            return ts_val <= (now_epoch + 5.0)
        return ts_val <= float(end_ts)

    def _ret(uid: str, fallback_actor: str = "") -> tuple[str, str, str, int, None]:
        meta = uid_meta.get(uid) or {}
        return uid, str(meta.get("stage") or ""), fallback_actor or str(meta.get("actor") or ""), int(meta.get("claim_epoch") or 0), None

    ev_sid = str(event.get("_raw_session_id") or event.get("session_id") or "").strip()
    ev_tool = str(event.get("tool") or "").strip().lower()
    ev_actor = str(event.get("actor") or "").strip()
    ev_ts = float(event["ts_epoch"])
    actors = sorted(sid_to_actors.get(ev_sid) or set()) if ev_sid else []
    sid_actor = actors[0] if len(actors) == 1 else ""

    if ev_sid:
        matched_set = set(sid_to_uids.get(ev_sid) or set()) or set(hashed_sid_to_uids.get(ev_sid) or set())
        matched_uids = sorted(matched_set)
        if len(matched_uids) == 1:
            return _ret(matched_uids[0], ev_actor or sid_actor)
        if len(matched_uids) > 1:
            win_uids = sorted({w["card_uid"] for w in windows if w["card_uid"] in matched_set and _matches(w, ev_ts)})
            if len(win_uids) == 1:
                return _ret(win_uids[0], ev_actor or sid_actor)
            return "", "", ev_actor or sid_actor, 0, {"code": "ambiguous_session_attribution"}

    cand_windows = [
        w for w in windows
        if _matches(w, ev_ts) and cns_finops._session_ids_compatible(str(w.get("session_id") or ""), ev_sid)
    ]
    cand_uids = sorted({w["card_uid"] for w in cand_windows})
    if len(cand_uids) == 1:
        return _ret(cand_uids[0], ev_actor or sid_actor)
    if len(cand_uids) > 1:
        if ev_tool:
            tools_by_uid: dict[str, set[str]] = {}
            for w in cand_windows:
                t = str(w.get("claim_tool") or "").strip().lower()
                if t:
                    tools_by_uid.setdefault(w["card_uid"], set()).add(t)
            if all(bool(tools_by_uid.get(u)) for u in cand_uids):
                hits = [u for u in cand_uids if ev_tool in tools_by_uid[u]]
                if len(hits) == 1:
                    return _ret(hits[0], ev_actor or sid_actor)
        if ev_actor:
            agents_by_uid: dict[str, set[str]] = {}
            for w in cand_windows:
                a = str(w.get("agent") or (uid_meta.get(w["card_uid"]) or {}).get("actor") or "").strip()
                if a:
                    agents_by_uid.setdefault(w["card_uid"], set()).add(a)
            if all(bool(agents_by_uid.get(u)) for u in cand_uids):
                hits = [u for u in cand_uids if ev_actor in agents_by_uid[u]]
                if len(hits) == 1:
                    return _ret(hits[0], ev_actor or sid_actor)
    return "", "", ev_actor or sid_actor, 0, None


def test_finops_indexed_attribution_parity_and_scaling() -> None:
    """Indexed/bisected interval lookup matches brute-force exactly and scales well on 500 cards x 3000 events."""
    base_ts = 1_760_000_000.0
    now_epoch = base_ts + 600_000.0

    windows: list[dict] = []
    uid_meta: dict[str, dict] = {}
    sid_to_uids: dict[str, set[str]] = {}
    sid_to_actors: dict[str, set[str]] = {}

    # 500 sequential + overlapping closed windows, 5 open windows, and 1 spanning umbrella window
    for i in range(500):
        uid = f"EPIC_{i // 20:03d}/S1-{i % 20:02d}"
        start = base_ts + i * 1000.0
        end = start + 800.0
        sid = f"sid-{i}" if i % 4 != 0 else ""
        windows.append({
            "card_uid": uid,
            "start_ts": start,
            "end_ts": end,
            "session_id": sid,
            "agent": f"agent-{i % 5}",
            "tool": "antigravity" if i % 2 == 0 else "codex",
            "claim_tool": "antigravity" if i % 2 == 0 else "codex",
        })
        uid_meta[uid] = {"stage": "S1", "actor": f"agent-{i % 5}", "tool": "antigravity", "claim_epoch": 1}
        if sid:
            sid_to_uids.setdefault(sid, set()).add(uid)
            sid_to_actors.setdefault(sid, set()).add(f"agent-{i % 5}")

    # Multi-card shared session
    sid_to_uids["shared-sid"] = {"EPIC_000/S1-00", "EPIC_000/S1-01"}

    # Long umbrella window spanning the whole range to test worst-case segment-tree pruning
    umbrella_uid = "EPIC_999/S1-00"
    windows.append({
        "card_uid": umbrella_uid,
        "start_ts": base_ts - 500.0,
        "end_ts": base_ts + 550_000.0,
        "session_id": "umbrella-sid",
        "agent": "coord",
        "tool": "antigravity",
        "claim_tool": "antigravity",
    })
    uid_meta[umbrella_uid] = {"stage": "S1", "actor": "coord", "tool": "antigravity", "claim_epoch": 1}

    # Open-ended active windows
    for j in range(5):
        uid = f"EPIC_OPEN/S1-{j:02d}"
        windows.append({
            "card_uid": uid,
            "start_ts": base_ts + 590_000.0 + j * 100.0,
            "end_ts": None,
            "session_id": f"open-sid-{j}",
            "agent": f"open-ag-{j}",
            "tool": "codex",
            "claim_tool": "codex",
        })
        uid_meta[uid] = {"stage": "S1", "actor": f"open-ag-{j}", "tool": "codex", "claim_epoch": 1}

    attr_index = {
        "sid_to_uids": sid_to_uids,
        "hashed_sid_to_uids": {},
        "sid_to_actors": sid_to_actors,
        "uid_meta": uid_meta,
        "alias_to_uid": {},
        "windows": windows,
        "_window_index": cns_finops._build_window_interval_index(windows),
    }

    # Parity check over 250 diverse probe events (in-window, gaps, umbrella, open, shared-session, mismatched sid)
    for k in range(250):
        ts = base_ts + (k * 2_450.0) - 200.0
        ev_sid = ""
        if k % 7 == 0:
            ev_sid = "shared-sid"
        elif k % 11 == 0:
            ev_sid = "other-worker-sid"
        elif k % 13 == 0:
            ev_sid = "umbrella-sid"
        ev = {
            "ts_epoch": ts,
            "session_id": ev_sid,
            "tool": "antigravity" if k % 2 == 0 else "codex",
            "actor": f"agent-{k % 5}",
        }
        got = cns_finops.attribute_event_to_card(ev, attr_index, now_epoch=now_epoch)
        exp = _reference_attribute(ev, attr_index, now_epoch=now_epoch)
        assert got[:4] == exp[:4], f"Mismatch at k={k}, ts={ts}: got={got}, exp={exp}"
        assert ((got[4] or {}).get("code")) == ((exp[4] or {}).get("code"))

        # Check unattributed classifier parity for mismatched session IDs
        got_reason = cns_finops._classify_unattributed_reason(
            ev, attr_index, got[4], has_card_uid=False, now_epoch=now_epoch
        )
        if got[4] and got[4].get("code") == "ambiguous_session_attribution":
            assert got_reason == "multi_card_session"
        elif ev_sid == "other-worker-sid" and base_ts - 500.0 <= ts <= base_ts + 550_000.0:
            assert got_reason == "swarm_worker_session"

    # Benchmark 3,000 events against 506 windows — must finish comfortably under 0.5s
    bench_events = [
        {"ts_epoch": base_ts + (i * 195.0), "session_id": "", "tool": "antigravity", "actor": f"agent-{i % 5}"}
        for i in range(3000)
    ]
    t0 = time.perf_counter()
    for ev in bench_events:
        cns_finops.attribute_event_to_card(ev, attr_index, now_epoch=now_epoch)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.5, f"Indexed attribution took too long for 3,000 events: {elapsed:.3f}s"


def test_finops_leaderboard_and_usage_24h_cache_isolation_and_invalidation(tmp_path: Path) -> None:
    repo = _make_perf_repo(tmp_path)
    cns_finops.clear_finops_caches()
    now_ep = time.time()
    ledger_dir = repo / ".cns-local"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = ledger_dir / "usage_ledger.json"
    ledger_path.write_text(
        json.dumps({
            "version": 1,
            "events": [
                {
                    "ts_epoch": now_ep - 60,
                    "kind": "claim",
                    "card_uid": "EPIC_001_DON/S1-01",
                    "tool": "antigravity",
                    "model": "gemini-4-neon",
                    "tokens": 1200,
                    "cost_usd": 0.12,
                    "cost_source": "explicit",
                    "attempt_outcome": "verified_done",
                },
                {
                    "ts_epoch": now_ep - 30,
                    "kind": "claim",
                    "card_uid": "EPIC_003_PRV/P1-01",
                    "tool": "antigravity",
                    "model": "gemini-4-neon",
                    "tokens": 800,
                    "cost_usd": 0.08,
                    "cost_source": "explicit",
                    "attempt_outcome": "active",
                },
            ],
        }),
        encoding="utf-8",
    )

    # Warm leaderboard + usage_24h caches
    lb_pub = cns_finops.compute_finops_leaderboard(repo, include_private=False, viewer_clearance_hash="pub111")
    lb_priv = cns_finops.compute_finops_leaderboard(repo, include_private=True, viewer_clearance_hash="priv222")
    assert lb_pub["summary"]["total_tokens"] == 1200
    assert lb_priv["summary"]["total_tokens"] == 2000

    t0 = time.perf_counter()
    lb_pub_warm = cns_finops.compute_finops_leaderboard(repo, include_private=False, viewer_clearance_hash="pub111")
    lb_warm_ms = (time.perf_counter() - t0) * 1000.0
    assert lb_pub_warm["summary"]["total_tokens"] == 1200
    assert lb_warm_ms < 25.0, f"Warm leaderboard took {lb_warm_ms:.2f}ms"

    u1 = cns_finops.get_cached_usage_24h(repo, viewer_clearance_hash="pub111")
    t1 = time.perf_counter()
    u2 = cns_finops.get_cached_usage_24h(repo, viewer_clearance_hash="pub111")
    u_warm_ms = (time.perf_counter() - t1) * 1000.0
    assert u1 == u2
    assert u1["tokens_24h"] == 2000
    assert u_warm_ms < 5.0, f"Warm usage_24h took {u_warm_ms:.2f}ms"

    # Mutate ledger -> cache MUST invalidate immediately (mtime/size change)
    time.sleep(0.01)
    ledger_data = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger_data["events"].append({
        "ts_epoch": now_ep - 10,
        "kind": "claim",
        "card_uid": "EPIC_001_DON/S1-02",
        "tool": "antigravity",
        "model": "gemini-4-neon",
        "tokens": 500,
        "cost_usd": 0.05,
        "cost_source": "explicit",
        "attempt_outcome": "verified_done",
    })
    ledger_path.write_text(json.dumps(ledger_data), encoding="utf-8")
    lb_after = cns_finops.compute_finops_leaderboard(repo, include_private=False, viewer_clearance_hash="pub111")
    u_after = cns_finops.get_cached_usage_24h(repo, viewer_clearance_hash="pub111")
    assert lb_after["summary"]["total_tokens"] == 1700
    assert u_after["tokens_24h"] == 2500


def test_enrich_board_payload_uses_repo_scan_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_perf_repo(tmp_path)
    ctx = _make_ctx(repo)
    scope_states: list[bool] = []
    orig_loader = cns_privacy._load_all_configured_streams_uncached

    def _spy(root: Path):
        scope_states.append(cns_privacy._scan_cache() is not None)
        return orig_loader(root)

    monkeypatch.setattr(cns_privacy, "_load_all_configured_streams_uncached", _spy)
    ctx.enrich_board_payload({"messages": [], "presence": []})
    assert scope_states, "Expected enrich_board_payload to touch privacy stream loader"
    assert all(scope_states), "Expected repo_scan_scope() to be active throughout enrich_board_payload()"


def test_api_board_cache_etag_304_and_viewer_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_perf_repo(tmp_path)
    cns_finops.clear_finops_caches()
    server = cns_site.create_live_server(
        repo,
        port=0,
        writable=False,
        cache_ttl_seconds=60.0,
        epic_mod=epic,
    )
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        ctx = server.cns_repo_registry[next(iter(server.cns_repo_registry))]

        enrich_calls = 0
        orig_enrich = ctx.collect_enriched_board

        def _counting_enrich(*, viewer=None):
            nonlocal enrich_calls
            enrich_calls += 1
            return orig_enrich(viewer=viewer)

        monkeypatch.setattr(ctx, "collect_enriched_board", _counting_enrich)

        # First call (full viewer) misses cache
        c1, h1, b1 = _http_get(f"{base}/api/board")
        assert c1 == 200
        etag1 = h1["etag"]
        assert enrich_calls == 1
        assert b"EPIC_003_PRV" in b1 or b"finops_summary" in b1

        # Warm unchanged poll with If-None-Match MUST return 304 in < 100ms without re-enriching
        t0 = time.perf_counter()
        c2, h2, _ = _http_get(f"{base}/api/board", headers={"If-None-Match": etag1})
        warm_ms = (time.perf_counter() - t0) * 1000.0
        assert c2 == 304
        assert h2["etag"] == etag1
        assert enrich_calls == 1
        assert warm_ms < 100.0, f"Warm /api/board 304 took {warm_ms:.2f}ms"

        # Public viewer MUST NOT share cache entry or ETag with full viewer
        c_pub, h_pub, _ = _http_get(
            f"{base}/api/board?scopes=public",
            headers={"If-None-Match": etag1},
        )
        assert c_pub == 200
        etag_pub = h_pub["etag"]
        assert etag_pub != etag1
        assert enrich_calls == 2

        # Warm public 304 works independently
        c_pub2, _, _ = _http_get(
            f"{base}/api/board?scopes=public",
            headers={"If-None-Match": etag_pub},
        )
        assert c_pub2 == 304
        assert enrich_calls == 2

        # Mutate FinOps ledger -> finops_sig changes -> invalidates /api/board cache
        time.sleep(0.01)
        ldir = repo / ".cns-local"
        ldir.mkdir(parents=True, exist_ok=True)
        (ldir / "usage_ledger.json").write_text(
            json.dumps({
                "version": 1,
                "events": [
                    {
                        "ts_epoch": time.time() - 5,
                        "kind": "claim",
                        "card_uid": "EPIC_001_DON/S1-01",
                        "tool": "antigravity",
                        "model": "gemini-4-neon",
                        "tokens": 999,
                        "cost_usd": 0.1,
                        "cost_source": "explicit",
                    }
                ],
            }),
            encoding="utf-8",
        )
        c3, h3, b3 = _http_get(f"{base}/api/board", headers={"If-None-Match": etag1})
        assert c3 == 200
        assert h3["etag"] != etag1
        assert enrich_calls == 3
        assert json.loads(b3.decode("utf-8"))["usage_24h"]["tokens_24h"] == 999
    finally:
        server.shutdown()
        server.server_close()
        t.join(timeout=2)


def test_proof_readiness_completed_epic_memoization_and_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_perf_repo(tmp_path)
    cns_site.clear_proof_readiness_cache()
    streams.clear_caches()

    load_counts: dict[str, int] = {}
    orig_load_cards = epic.load_cards

    def _spy_load_cards(ep_obj, *, store=None, viewer=None, prefix=None):
        load_counts[ep_obj.name] = load_counts.get(ep_obj.name, 0) + 1
        return orig_load_cards(ep_obj, store=store, viewer=viewer, prefix=prefix)

    monkeypatch.setattr(epic, "load_cards", _spy_load_cards)
    full_viewer = cns_storage.ViewerContext.local_cli()
    pub_viewer = cns_storage.ViewerContext.public_only()

    # Call 1 (full viewer) computes all epics
    pr1 = cns_site._compute_proof_readiness_snapshot_memoized(repo.resolve(), viewer=full_viewer)
    assert pr1["total_cards"] == 4
    assert load_counts["EPIC_001_DON"] == 1
    assert load_counts["EPIC_002_ACT"] == 1
    assert load_counts["EPIC_003_PRV"] == 1

    # Call 2 (full viewer) reuses memoized epics — zero load_cards calls!
    pr2 = cns_site._compute_proof_readiness_snapshot_memoized(repo.resolve(), viewer=full_viewer)
    assert pr2["total_cards"] == 4
    assert load_counts["EPIC_001_DON"] == 1
    assert load_counts["EPIC_002_ACT"] == 1

    # Public viewer MUST NOT hit full viewer's cache entry
    pr_pub = cns_site._compute_proof_readiness_snapshot_memoized(repo.resolve(), viewer=pub_viewer)
    assert pr_pub["total_cards"] == 3
    assert all(not c.get("is_private") for c in pr_pub["cards"])
    assert load_counts["EPIC_001_DON"] == 2
    assert load_counts["EPIC_002_ACT"] == 2

    # Editing a card in the completed epic invalidates ONLY that epic for full_viewer
    time.sleep(0.01)
    card_path = repo / "specs" / "EPIC_001_DON" / "_cns" / "work" / "S1-01.md"
    card_path.write_text(card_path.read_text(encoding="utf-8") + "\n<!-- touched -->\n", encoding="utf-8")
    cns_site._compute_proof_readiness_snapshot_memoized(repo.resolve(), viewer=full_viewer)
    assert load_counts["EPIC_001_DON"] == 3
    assert load_counts["EPIC_002_ACT"] == 2  # untouched active epic stayed memoized for full_viewer!


def test_api_snapshot_stale_while_revalidate_when_build_lock_busy(tmp_path: Path) -> None:
    repo = _make_perf_repo(tmp_path)
    server = cns_site.create_live_server(
        repo,
        port=0,
        writable=False,
        cache_ttl_seconds=60.0,
        epic_mod=epic,
    )
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        ctx = server.cns_repo_registry[next(iter(server.cns_repo_registry))]

        # Warm the snapshot cache first
        c1, h1, _ = _http_get(f"{base}/api/snapshot.json")
        assert c1 == 200
        assert h1.get("etag")

        # Expire the fast memo so a blocking caller would try to acquire build_lock
        with ctx.lock:
            for ent in ctx.cache.values():
                ent["sig_checked_ts"] = 0.0

        # Hold build_lock on the test thread and verify /api/snapshot.json returns stale immediately
        assert ctx.build_lock.acquire(blocking=False)
        try:
            t0 = time.perf_counter()
            c2, h2, b2 = _http_get(f"{base}/api/snapshot.json")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert c2 == 200
            assert h2.get("etag") == h1.get("etag")
            assert json.loads(b2.decode("utf-8")).get("epics")
            assert elapsed_ms < 500.0, f"Poll blocked behind build_lock for {elapsed_ms:.2f}ms"
        finally:
            ctx.build_lock.release()

        # Give the background refresh thread a moment to finish cleanly and drain inflight set
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with ctx._bg_refresh_lock:
                if not ctx._bg_refresh_inflight:
                    break
            time.sleep(0.02)
        with ctx._bg_refresh_lock:
            assert not ctx._bg_refresh_inflight
    finally:
        server.shutdown()
        server.server_close()
        t.join(timeout=2)
