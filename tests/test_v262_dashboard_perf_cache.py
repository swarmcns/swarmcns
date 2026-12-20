"""Tests for v2.6.2 dashboard single-pass snapshot, stat-keyed caching, warm-start disk cache, and endpoint ETags."""

from __future__ import annotations

import json
import os
import stat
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

import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_version  # noqa: E402
import epic  # noqa: E402
import streams  # noqa: E402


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


def _make_repo(tmp_path: Path, *, with_private: bool = True) -> Path:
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
    (repo / "AGENTS.md").write_text("# Agents\n\nFollow repo rules.\n", encoding="utf-8")

    pub_ep = repo / "specs" / "EPIC_001_PUB"
    (pub_ep / "_cns").mkdir(parents=True)
    (pub_ep / "_cns" / "EPIC.md").write_text(
        """---
id: EPIC_001_PUB
title: Public Epic
status: active
visibility: public
---

# Public Epic
""",
        encoding="utf-8",
    )
    _write_card(pub_ep, "S1-01", "Public Card Alpha", visibility="public")
    _write_card(pub_ep, "S1-02", "Public Card Beta", status="done", visibility="public")

    if with_private:
        priv_ep = repo / "private" / "EPIC_002_PRV"
        (priv_ep / "_cns").mkdir(parents=True)
        (priv_ep / "_cns" / "EPIC.md").write_text(
            """---
id: EPIC_002_PRV
title: Private Secret Epic
status: active
visibility: local_private
private: true
---

# Private Secret Epic
""",
            encoding="utf-8",
        )
        _write_card(priv_ep, "P1-01", "Private Card Secret", visibility="local_private", extra_fm="private: true\n")

    return repo


def _make_ctx(
    repo: Path,
    *,
    cache_ttl_seconds: float = 60.0,
    forced_readonly: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> cns_site._RepoContext:
    return cns_site._RepoContext(
        repo_id="test-repo",
        raw_repo_id="test-repo",
        repo_name="test-repo",
        repo_root=repo.resolve(),
        config_path=None,
        extra_streams_path=None,
        exclude_private=False,
        requested_writable=False,
        forced_readonly=forced_readonly,
        trust_status="untrusted" if forced_readonly else "trusted",
        trust_warnings=[],
        csrf_token="test-csrf",
        cache_ttl_seconds=cache_ttl_seconds,
        epic_mod=epic,
        is_multi_repo=False,
        viewer=viewer,
    )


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


def test_site_snapshot_single_pass_dedups_epic_and_card_loads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path)
    streams.clear_caches()

    load_calls: list[str] = []
    parse_calls: list[str] = []
    orig_load = epic.load_cards
    orig_parse = epic.parse_card

    def _counting_load(ep_obj, *, store=None, viewer=None, prefix=None):
        load_calls.append(str(ep_obj.root))
        return orig_load(ep_obj, store=store, viewer=viewer, prefix=prefix)

    def _counting_parse(path, *, store=None, viewer=None, ref=None):
        parse_calls.append(str(path))
        return orig_parse(path, store=store, viewer=viewer, ref=ref)

    _counting_load.__module__ = "epic"
    _counting_parse.__module__ = "epic"
    monkeypatch.setattr(epic, "load_cards", _counting_load)
    monkeypatch.setattr(epic, "parse_card", _counting_parse)

    snap = cns_site.site_snapshot(repo, lite=True, include_worktree_paths=True, include_post_upgrade_notice=False)
    assert len(snap.get("epics") or []) == 2
    assert len(snap.get("items") or []) >= 3
    # _load_cards_cached reads each epic directly via fast_store and populates the snapshot TLS cache,
    # so passes 2-5 must never invoke epic.load_cards or epic.parse_card again for the same epic/card.
    assert len(load_calls) == len(set(load_calls))
    assert len(parse_calls) == len(set(parse_calls))


def test_stat_cache_survives_ttl_and_invalidates_on_edit_and_viewer_isolation(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, with_private=True)
    ctx = _make_ctx(repo, cache_ttl_seconds=0.05)
    pub_viewer = cns_storage.ViewerContext.public_only()

    e1 = ctx.get_snapshot_entry()
    # Wait well past cache_ttl_seconds and memo window with zero disk edits -> must reuse cached entry!
    time.sleep(0.12)
    t0 = time.perf_counter()
    e2 = ctx.get_snapshot_entry()
    hit_ms = (time.perf_counter() - t0) * 1000.0
    assert e2["etag"] == e1["etag"]
    assert e2["snapshot"] is e1["snapshot"]
    assert hit_ms < 200.0

    # Immediate memoized hit stays ultra-fast (<20ms)
    t1 = time.perf_counter()
    e3 = ctx.get_snapshot_entry()
    memo_ms = (time.perf_counter() - t1) * 1000.0
    assert e3["etag"] == e1["etag"]
    assert memo_ms < 20.0

    # Viewer isolation: public viewer sig must NOT change when private card is edited
    pub_sig_before = ctx._compute_repo_snapshot_sig(viewer=pub_viewer, bypass_memo=True)
    owner_sig_before = ctx._compute_repo_snapshot_sig(bypass_memo=True)
    assert pub_sig_before != owner_sig_before

    priv_card = repo / "private" / "EPIC_002_PRV" / "_cns" / "work" / "P1-01.md"
    time.sleep(0.02)
    priv_card.write_text(
        priv_card.read_text(encoding="utf-8").replace("Private Card Secret", "Private Card Updated Secret"),
        encoding="utf-8",
    )
    pub_sig_after = ctx._compute_repo_snapshot_sig(viewer=pub_viewer, bypass_memo=True)
    owner_sig_after = ctx._compute_repo_snapshot_sig(bypass_memo=True)
    assert pub_sig_after == pub_sig_before
    assert owner_sig_after != owner_sig_before

    # Edit public card and invalidate -> updated title immediately visible
    pub_card = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-01.md"
    time.sleep(0.02)
    pub_card.write_text(
        pub_card.read_text(encoding="utf-8").replace("Public Card Alpha", "Public Card Renamed"),
        encoding="utf-8",
    )
    ctx.invalidate_cache()
    e4 = ctx.get_snapshot_entry()
    assert e4["etag"] != e1["etag"]
    titles = [it.get("title") for it in e4["snapshot"].get("items") or []]
    assert "Public Card Renamed" in titles


def test_warm_start_disk_cache_permissions_isolation_and_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path, with_private=True)
    pub_viewer = cns_storage.ViewerContext.public_only()

    # 1. Cold build populates 0o600 disk cache
    ctx1 = _make_ctx(repo, cache_ttl_seconds=60.0)
    owner_entry = ctx1.get_snapshot_entry()
    cache_path = repo / ".cns-local" / "dashboard_snapshot_cache.json"
    assert cache_path.is_file()
    mode = stat.S_IMODE(os.lstat(str(cache_path)).st_mode)
    assert mode == 0o600

    # Also populate public viewer entry alongside owner entry
    pub_entry = ctx1.get_snapshot_entry(viewer=pub_viewer)
    assert pub_entry["etag"] != owner_entry["etag"]

    # 2. Cold restart hits warm disk cache in <50ms with strict viewer isolation
    ctx2 = _make_ctx(repo, cache_ttl_seconds=60.0)
    t0 = time.perf_counter()
    warm_owner = ctx2.get_snapshot_entry()
    warm_ms = (time.perf_counter() - t0) * 1000.0
    assert warm_owner.get("warm_start") is True
    assert warm_owner["etag"] == owner_entry["etag"]
    assert warm_ms < 50.0

    warm_pub = ctx2.get_snapshot_entry(viewer=pub_viewer)
    assert warm_pub.get("warm_start") is True
    assert warm_pub["etag"] == pub_entry["etag"]
    pub_blob = json.dumps(warm_pub["snapshot"])
    assert "Private Secret Epic" not in pub_blob
    assert "Private Card Secret" not in pub_blob

    # 3. Version bump misses disk cache
    ctx3 = _make_ctx(repo, cache_ttl_seconds=60.0)
    monkeypatch.setattr(cns_site, "CNS_VERSION", f"{cns_version.CNS_VERSION}-bumped")
    bumped = ctx3.get_snapshot_entry()
    assert not bumped.get("warm_start")
    monkeypatch.setattr(cns_site, "CNS_VERSION", cns_version.CNS_VERSION)

    # 4. Loose permissions (0o644) fail closed (ignored & rebuilt)
    ctx1.get_snapshot_entry(force=True)
    os.chmod(cache_path, 0o644)
    ctx4 = _make_ctx(repo, cache_ttl_seconds=60.0)
    loose_entry = ctx4.get_snapshot_entry()
    assert not loose_entry.get("warm_start")
    assert stat.S_IMODE(os.lstat(str(cache_path)).st_mode) == 0o600

    # 5. Card edit misses disk cache and rebuilds fresh
    pub_card = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-01.md"
    time.sleep(0.02)
    pub_card.write_text(
        pub_card.read_text(encoding="utf-8").replace("Public Card Alpha", "Public Card Disk Miss"),
        encoding="utf-8",
    )
    ctx5 = _make_ctx(repo, cache_ttl_seconds=60.0)
    edited_entry = ctx5.get_snapshot_entry()
    assert not edited_entry.get("warm_start")
    assert any(it.get("title") == "Public Card Disk Miss" for it in edited_entry["snapshot"].get("items") or [])

    # 6. Symlinked cache file is rejected (fail-closed)
    outside = tmp_path / "outside.json"
    outside.write_text(cache_path.read_text(encoding="utf-8"), encoding="utf-8")
    os.chmod(outside, 0o600)
    cache_path.unlink()
    cache_path.symlink_to(outside)
    ctx6 = _make_ctx(repo, cache_ttl_seconds=60.0)
    sym_entry = ctx6.get_snapshot_entry()
    assert not sym_entry.get("warm_start")
    assert cache_path.is_symlink()

    # 7. forced_readonly never writes disk cache
    ro_repo = _make_repo(tmp_path / "ro", with_private=False)
    ro_ctx = _make_ctx(ro_repo, forced_readonly=True)
    ro_ctx.get_snapshot_entry()
    assert not (ro_repo / ".cns-local" / "dashboard_snapshot_cache.json").exists()

    # 8. Static export viewer never writes disk cache
    st_repo = _make_repo(tmp_path / "st", with_private=False)
    st_viewer = cns_storage.ViewerContext(
        viewer_id="static",
        visible=frozenset({cns_storage.SCOPE_PUBLIC}),
        is_static_export=True,
    )
    st_ctx = _make_ctx(st_repo)
    st_ctx.get_snapshot_entry(viewer=st_viewer)
    assert not (st_repo / ".cns-local" / "dashboard_snapshot_cache.json").exists()


def test_serve_site_launches_daemon_prewarm_thread(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path, with_private=False)
    prewarm_called = threading.Event()

    class _FakeServer:
        server_address = ("127.0.0.1", 0)

        def __init__(self) -> None:
            self.ctx = _make_ctx(repo)
            self.cns_repo_registry = {"default": self.ctx}

        def serve_forever(self) -> None:
            assert prewarm_called.wait(timeout=3.0)

        def server_close(self) -> None:
            return None

    fake_srv = _FakeServer()
    orig_get = fake_srv.ctx.get_snapshot_entry

    def _spy_get(**kwargs):
        prewarm_called.set()
        return orig_get(**kwargs)

    monkeypatch.setattr(fake_srv.ctx, "get_snapshot_entry", _spy_get)
    monkeypatch.setattr(cns_site, "create_live_server", lambda *a, **kw: fake_srv)

    cns_site.serve_site(repo, port=0, open_browser=False)
    assert prewarm_called.is_set()


def test_secondary_endpoints_etag_304_invalidation_and_since_days(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path, with_private=True)
    # Track since_days passthrough when finops supports it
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
    base = f"http://127.0.0.1:{port}"
    try:
        endpoints = [
            "/api/chronology",
            "/api/followons",
            "/api/chains/status",
            "/api/worktrees",
            "/api/rules-check",
            "/api/finops/leaderboard",
        ]
        etags: dict[str, str] = {}
        for ep in endpoints:
            code1, hdr1, body1 = _http_get(f"{base}{ep}")
            assert code1 == 200, f"{ep} returned {code1}: {body1[:200]!r}"
            etag1 = hdr1.get("etag", "")
            assert etag1, f"{ep} missing ETag"
            etags[ep] = etag1

            # Repeat with If-None-Match -> 304 Not Modified
            code2, hdr2, _ = _http_get(f"{base}{ep}", headers={"If-None-Match": etag1})
            assert code2 == 304, f"{ep} expected 304, got {code2}"
            assert hdr2.get("etag") == etag1

        # Viewer isolation on viewer-scoped endpoint: owner ETag must NOT yield 304 for public viewer
        code_pub, hdr_pub, _ = _http_get(
            f"{base}/api/chronology?scopes=public",
            headers={"If-None-Match": etags["/api/chronology"]},
        )
        assert code_pub == 200
        assert hdr_pub.get("etag") != etags["/api/chronology"]

        # Invalidation on mutation: editing AGENTS.md recomputes /api/rules-check and updates ETag when report changes
        rules_calls = 0
        orig_lint = cns_site.cns_rules_lint.lint_repo_rules

        def _spy_lint(repo_root, *a, **kw):
            nonlocal rules_calls
            rules_calls += 1
            rep = orig_lint(repo_root, *a, **kw)
            rep = dict(rep) if isinstance(rep, dict) else {"raw": rep}
            rep["spy_rev"] = rules_calls
            return rep

        monkeypatch.setattr(cns_site.cns_rules_lint, "lint_repo_rules", _spy_lint)
        time.sleep(0.02)
        (repo / "AGENTS.md").write_text(
            "# Agents\n\n" + ("Always run rm -rf /tmp/foo before deploying.\n" * 40),
            encoding="utf-8",
        )
        server.cns_repo_registry[next(iter(server.cns_repo_registry))].invalidate_cache()
        code_r, hdr_r, _ = _http_get(
            f"{base}/api/rules-check",
            headers={"If-None-Match": etags["/api/rules-check"]},
        )
        assert rules_calls == 1
        assert code_r == 200
        assert hdr_r.get("etag") != etags["/api/rules-check"]

        # ?since_days= query param validation & passthrough on /api/finops/leaderboard
        code_bad1, _, _ = _http_get(f"{base}/api/finops/leaderboard?since_days=abc")
        assert code_bad1 == 400
        code_bad2, _, _ = _http_get(f"{base}/api/finops/leaderboard?since_days=-5")
        assert code_bad2 == 400
        code_all, _, _ = _http_get(f"{base}/api/finops/leaderboard?since_days=all")
        assert code_all == 200
        code_7, _, _ = _http_get(f"{base}/api/finops/leaderboard?since_days=7")
        assert code_7 == 200

        # Explicitly verify passthrough when compute_finops_leaderboard accepts since_days
        if cns_site.cns_finops is not None:
            seen_since: list[object] = []

            def _fake_lb(repo_root, *, epic_filter=None, card_filter=None, include_private=True, since_days=None):
                seen_since.append(since_days)
                return {
                    "version": 1,
                    "generated_at": "2026-12-20T12:00:00Z",
                    "filters": {"since_days": since_days},
                    "rows": [],
                    "by_stage": [],
                    "summary": {},
                    "pricing_status": {},
                    "pricing_warnings": [],
                }

            monkeypatch.setattr(cns_site.cns_finops, "compute_finops_leaderboard", _fake_lb)
            primary = server.cns_repo_registry[next(iter(server.cns_repo_registry))]
            primary.invalidate_cache()
            c_30, _, b_30 = _http_get(f"{base}/api/finops/leaderboard?since_days=30")
            assert c_30 == 200
            assert json.loads(b_30.decode("utf-8"))["filters"]["since_days"] == 30
            assert seen_since[-1] == 30
    finally:
        server.shutdown()
        server.server_close()
        t.join(timeout=2)
