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
    warm_ceiling_ms = 250.0 if os.environ.get("CI") else 100.0
    assert warm_ms < warm_ceiling_ms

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


def test_public_viewer_sig_tracks_finops_global_pricing_and_chains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path, with_private=True)
    global_home = tmp_path / "global_cns"
    global_home.mkdir()
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(global_home))

    ctx = _make_ctx(repo, cache_ttl_seconds=60.0)
    pub_viewer = cns_storage.ViewerContext.public_only()

    sig0 = ctx._compute_repo_snapshot_sig(viewer=pub_viewer, bypass_memo=True)
    assert sig0 is not None

    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)

    # 1. Real FinOps filenames must invalidate even public-only viewer
    for fname, body in (
        ("usage_ledger.json", '{"events": []}\n'),
        ("finops_rollup.json", '{"version": 1, "summary": {}}\n'),
        ("pricing.json", '{"models": {}}\n'),
    ):
        fpath = local_dir / fname
        time.sleep(0.01)
        fpath.write_text(body, encoding="utf-8")
        sig_new = ctx._compute_repo_snapshot_sig(viewer=pub_viewer, bypass_memo=True)
        assert sig_new != sig0, f"{fname} mutation did not invalidate public viewer sig"
        sig0 = sig_new

    # 2. Global pricing override (~/.cns/pricing.json via CNS_GLOBAL_HOME)
    time.sleep(0.01)
    (global_home / "pricing.json").write_text('{"models": {"x": {}}}\n', encoding="utf-8")
    sig_gp = ctx._compute_repo_snapshot_sig(viewer=pub_viewer, bypass_memo=True)
    assert sig_gp != sig0, "global pricing.json mutation did not invalidate public viewer sig"
    sig0 = sig_gp

    # 3. .cns-local/chains/ metadata must invalidate public-only viewer
    chains_dir = local_dir / "chains"
    chains_dir.mkdir(parents=True, exist_ok=True)
    time.sleep(0.01)
    (chains_dir / "chain_state.json").write_text('{"status": "running"}\n', encoding="utf-8")
    sig_ch = ctx._compute_repo_snapshot_sig(viewer=pub_viewer, bypass_memo=True)
    assert sig_ch != sig0, ".cns-local/chains/ mutation did not invalidate public viewer sig"
    sig0 = sig_ch

    # 4. Private scratch file in .cns-local/ must NOT invalidate public-only viewer
    time.sleep(0.01)
    (local_dir / "private_scratch.txt").write_text("secret\n", encoding="utf-8")
    sig_priv = ctx._compute_repo_snapshot_sig(viewer=pub_viewer, bypass_memo=True)
    assert sig_priv == sig0


def test_storage_substrate_mounts_invalidate_sig_and_no_sqlite3_on_git_plain(tmp_path: Path) -> None:
    import subprocess

    # 1. Verify zero sqlite3 import on a git_plain repo
    plain_repo = _make_repo(tmp_path / "plain", with_private=False)
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(FRAMEWORK)!r}); "
                "import cns_site, epic; from pathlib import Path; "
                f"repo = Path({str(plain_repo)!r}).resolve(); "
                "ctx = cns_site._RepoContext("
                "repo_id='p', raw_repo_id='p', repo_name='p', repo_root=repo, "
                "config_path=None, extra_streams_path=None, exclude_private=False, "
                "requested_writable=False, forced_readonly=False, trust_status='trusted', "
                "trust_warnings=[], csrf_token='t', cache_ttl_seconds=60.0, epic_mod=epic, is_multi_repo=False); "
                "assert ctx._compute_repo_snapshot_sig(bypass_memo=True); "
                "assert 'sqlite3' not in sys.modules, 'sqlite3 imported on git_plain!'; "
                "assert 'cns_storage_sqlite' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"

    # 2. companion_git (external) + sqlite_local (custom db_dir & default dir) mount invalidation
    repo = tmp_path / "mounted"
    (repo / ".git").mkdir(parents=True)
    (repo / "cns").mkdir(parents=True)
    companion = tmp_path / "companion_vault"
    (companion / "_cns").mkdir(parents=True)
    (companion / "_cns" / "EPIC.md").write_text("---\nid: EPIC_900_CMP\ntitle: Cmp\nstatus: active\n---\n", encoding="utf-8")
    custom_db_dir = tmp_path / "custom_sqlite_dir"
    custom_db_dir.mkdir(parents=True)
    pub_companion = tmp_path / "pub_companion"
    (pub_companion / "_cns").mkdir(parents=True)

    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"""privacy:
  repo_posture: private_team
storage:
  mounts:
    vault:
      backend: companion_git
      path: "{companion}"
      default_scope: repo_private
    pub_ext:
      backend: companion_git
      path: "{pub_companion}"
      default_scope: public
    idx_custom:
      backend: sqlite_local
      db_dir: "{custom_db_dir}"
      default_scope: repo_private
    idx_default:
      backend: sqlite_local
      default_scope: repo_private
streams:
  - id: epics
    path: specs
    visibility: public
""",
        encoding="utf-8",
    )
    (repo / "specs").mkdir(parents=True)

    ctx = _make_ctx(repo, cache_ttl_seconds=60.0)
    pub_v = cns_storage.ViewerContext.public_only()
    team_v = cns_storage.ViewerContext(
        viewer_id="team",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}),
    )

    pub_sig0 = ctx._compute_repo_snapshot_sig(viewer=pub_v, bypass_memo=True)
    team_sig0 = ctx._compute_repo_snapshot_sig(viewer=team_v, bypass_memo=True)

    # External repo_private companion_git edit invalidates team_v, NOT pub_v
    time.sleep(0.01)
    (companion / "_cns" / "card.md").write_text("updated\n", encoding="utf-8")
    pub_sig1 = ctx._compute_repo_snapshot_sig(viewer=pub_v, bypass_memo=True)
    team_sig1 = ctx._compute_repo_snapshot_sig(viewer=team_v, bypass_memo=True)
    assert pub_sig1 == pub_sig0
    assert team_sig1 != team_sig0

    # External public companion_git edit invalidates pub_v too
    time.sleep(0.01)
    (pub_companion / "_cns" / "pub_card.md").write_text("pub-updated\n", encoding="utf-8")
    pub_sig2 = ctx._compute_repo_snapshot_sig(viewer=pub_v, bypass_memo=True)
    assert pub_sig2 != pub_sig1

    # sqlite_local custom db_dir (+ -wal) invalidates team_v even with can_local_priv=False, NOT pub_v
    for db_file in ("state.sqlite", "state.sqlite-wal", "leases.sqlite", "board.sqlite-shm"):
        time.sleep(0.01)
        (custom_db_dir / db_file).write_bytes(b"sqlite-bytes-1")
        p_after = ctx._compute_repo_snapshot_sig(viewer=pub_v, bypass_memo=True)
        t_after = ctx._compute_repo_snapshot_sig(viewer=team_v, bypass_memo=True)
        assert p_after == pub_sig2, f"{db_file} leaked into public viewer sig"
        assert t_after != team_sig1, f"{db_file} did not invalidate team viewer sig"
        team_sig1 = t_after

    # sqlite_local default db_dir (.cns-local/mounts/idx_default/state.sqlite) invalidates team_v
    def_db_dir = repo / ".cns-local" / "mounts" / "idx_default"
    def_db_dir.mkdir(parents=True, exist_ok=True)
    time.sleep(0.01)
    (def_db_dir / "state.sqlite").write_bytes(b"default-sqlite")
    t_def = ctx._compute_repo_snapshot_sig(viewer=team_v, bypass_memo=True)
    p_def = ctx._compute_repo_snapshot_sig(viewer=pub_v, bypass_memo=True)
    assert p_def == pub_sig2
    assert t_def != team_sig1


def test_invalidate_cache_multi_viewer_never_loads_pre_invalidation_disk_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path, with_private=True)
    pub_viewer = cns_storage.ViewerContext.public_only()
    ctx = _make_ctx(repo, cache_ttl_seconds=60.0)

    # Populate both owner and public entries in memory + disk cache
    owner_e1 = ctx.get_snapshot_entry()
    pub_e1 = ctx.get_snapshot_entry(viewer=pub_viewer)
    assert owner_e1["etag"] != pub_e1["etag"]
    cache_path = repo / ".cns-local" / "dashboard_snapshot_cache.json"
    assert cache_path.is_file()
    raw_before = json.loads(cache_path.read_text(encoding="utf-8"))
    assert len(raw_before["entries"]) == 2

    # Spy on _load_disk_snapshot_cache and keep repo sig stable to prove invalidation itself blocks disk load
    load_calls: list[str] = []
    orig_load = ctx._load_disk_snapshot_cache

    def _spy_load(*, eff_viewer, lite, cur_sig):
        load_calls.append(str(eff_viewer.viewer_clearance_hash))
        return orig_load(eff_viewer=eff_viewer, lite=lite, cur_sig=cur_sig)

    monkeypatch.setattr(ctx, "_load_disk_snapshot_cache", _spy_load)

    # Invalidate -> disk cache entries cleared AND rebuilding viewer A must NOT unlock disk load for viewer B
    ctx.invalidate_cache()
    raw_after_inv = json.loads(cache_path.read_text(encoding="utf-8"))
    assert raw_after_inv["entries"] == {}

    # Rebuild owner (viewer A)
    owner_e2 = ctx.get_snapshot_entry()
    assert not owner_e2.get("warm_start")
    assert load_calls == []

    # Simulate an old pre-invalidation entry somehow still residing on disk for viewer B
    stale_disk = json.loads(cache_path.read_text(encoding="utf-8"))
    pub_key = f"{pub_viewer.viewer_clearance_hash}:lite"
    stale_disk["entries"][pub_key] = raw_before["entries"][pub_key]
    cache_path.write_text(json.dumps(stale_disk), encoding="utf-8")
    os.chmod(cache_path, 0o600)

    # Viewer B MUST rebuild fresh (never load pre-invalidation disk entry)
    pub_e2 = ctx.get_snapshot_entry(viewer=pub_viewer)
    assert not pub_e2.get("warm_start")
    assert load_calls == []

    # After viewer B rebuilds, stale entry must NOT have survived on disk
    final_disk = json.loads(cache_path.read_text(encoding="utf-8"))
    assert final_disk["entries"][pub_key]["saved_at_ns"] >= ctx._disk_cache_invalidated_at_ns


def test_rules_check_sig_tracks_docs_000_nested_rules_and_config(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, with_private=False)
    alt_cfg = tmp_path / "custom_repo_config.yaml"
    alt_cfg.write_text("push_policy: no_push\n", encoding="utf-8")
    ctx = _make_ctx(repo, cache_ttl_seconds=60.0)
    ctx.config_path = alt_cfg

    sig0 = ctx._compute_rules_check_sig(bypass_memo=True)
    assert sig0 is not None

    targets = [
        repo / "docs" / "000_INDEX.md",
        repo / ".cursor" / "rules" / "nested" / "sub" / "rule.mdc",
        repo / ".roo" / "rules" / "team.md",
        repo / ".roo" / "rules" / "nested" / "deep.md",
        repo / ".cns-local" / "cns_repo_config.yaml",
        alt_cfg,
    ]
    for i, tp in enumerate(targets):
        tp.parent.mkdir(parents=True, exist_ok=True)
        time.sleep(0.01)
        tp.write_text(f"# rule update {i}\npush_policy: no_push\n", encoding="utf-8")
        sig_new = ctx._compute_rules_check_sig(bypass_memo=True)
        assert sig_new != sig0, f"{tp} mutation did not invalidate rules_check sig"
        sig0 = sig_new


def test_worktrees_sig_slashed_branch_index_linked_worktree_and_max_age(tmp_path: Path) -> None:
    import subprocess

    repo = _make_repo(tmp_path / "wt_primary", with_private=False)
    # Replace dummy .git dir with a real git repo
    (repo / ".git").rmdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "AGENTS.md", "cns", "specs"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    ctx = _make_ctx(repo, cache_ttl_seconds=60.0)
    wt_sig0 = ctx._compute_worktrees_sig(bypass_memo=True)
    assert wt_sig0 is not None

    # 1. Slashed branch name (refs/heads/cns/S1-01) must invalidate
    time.sleep(0.01)
    subprocess.run(["git", "branch", "cns/S1-01"], cwd=repo, check=True, capture_output=True)
    wt_sig1 = ctx._compute_worktrees_sig(bypass_memo=True)
    assert wt_sig1 != wt_sig0

    # 2. Updating .git/index (staging a change) must invalidate
    time.sleep(0.01)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    wt_sig2 = ctx._compute_worktrees_sig(bypass_memo=True)
    assert wt_sig2 != wt_sig1

    # 3. Linked worktree (.git is a file) resolves common git dir & tracks worktree index
    linked_wt = tmp_path / "wt_linked"
    subprocess.run(
        ["git", "worktree", "add", str(linked_wt), "cns/S1-01"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    assert (linked_wt / ".git").is_file()
    wt_sig3 = ctx._compute_worktrees_sig(bypass_memo=True)
    assert wt_sig3 != wt_sig2

    linked_ctx = _make_ctx(linked_wt, cache_ttl_seconds=60.0)
    l_sig0 = linked_ctx._compute_worktrees_sig(bypass_memo=True)
    assert l_sig0 is not None
    time.sleep(0.01)
    (linked_wt / "linked_file.txt").write_text("staged\n", encoding="utf-8")
    subprocess.run(["git", "add", "linked_file.txt"], cwd=linked_wt, check=True, capture_output=True)
    l_sig1 = linked_ctx._compute_worktrees_sig(bypass_memo=True)
    p_sig4 = ctx._compute_worktrees_sig(bypass_memo=True)
    assert l_sig1 != l_sig0, "linked worktree index edit did not invalidate linked worktree sig"
    assert p_sig4 != wt_sig3, "linked worktree index edit did not invalidate primary worktrees sig"

    # 4. get_or_compute_endpoint_cache max_age_seconds expires even when sig is unchanged
    calls = 0

    def _compute():
        nonlocal calls
        calls += 1
        return {"rev": calls}

    b1, e1 = ctx.get_or_compute_endpoint_cache(
        "worktrees", ("", False), viewer_hash="vh", sig="same", compute_fn=_compute, max_age_seconds=0.05
    )
    b2, e2 = ctx.get_or_compute_endpoint_cache(
        "worktrees", ("", False), viewer_hash="vh", sig="same", compute_fn=_compute, max_age_seconds=0.05
    )
    assert calls == 1 and b1 == b2 and e1 == e2
    time.sleep(0.07)
    b3, e3 = ctx.get_or_compute_endpoint_cache(
        "worktrees", ("", False), viewer_hash="vh", sig="same", compute_fn=_compute, max_age_seconds=0.05
    )
    assert calls == 2 and b3 != b1 and e3 != e1

    # 5. bypass_cache=True (?refresh=1) recomputes even within max_age_seconds
    b4, e4 = ctx.get_or_compute_endpoint_cache(
        "worktrees", ("", False), viewer_hash="vh", sig="same", compute_fn=_compute, bypass_cache=True, max_age_seconds=60.0
    )
    assert calls == 3 and b4 != b3 and e4 != e3


def test_secondary_endpoints_refresh_bypass_and_wildcard_etag_guard(tmp_path: Path) -> None:
    """In-process check (no loopback socket needed): ?refresh=1 bypasses cache & If-None-Match: * never 304s across viewers."""
    import io
    import urllib.parse

    repo = _make_repo(tmp_path, with_private=True)
    server = cns_site.create_live_server(
        repo,
        port=0,
        writable=False,
        cache_ttl_seconds=60.0,
        epic_mod=epic,
    )
    try:
        handler_cls = server.RequestHandlerClass
        primary_ctx = server.cns_repo_registry[next(iter(server.cns_repo_registry))]

        def _call_get(path_and_qs: str, *, if_none_match: str | None = None) -> tuple[int, dict[str, str], bytes]:
            h = handler_cls.__new__(handler_cls)
            h.server = server
            h.path = path_and_qs
            h.request_version = "HTTP/1.1"
            h.command = "GET"
            hdrs: dict[str, str] = {}
            if if_none_match is not None:
                hdrs["If-None-Match"] = if_none_match
            h.headers = hdrs
            h.wfile = io.BytesIO()
            captured: dict[str, object] = {"status": 0, "headers": {}}

            def _send_response(code, message=None):
                captured["status"] = code

            def _send_header(k, v):
                captured["headers"][k.lower()] = v  # type: ignore[index]

            def _end_headers():
                return None

            h.send_response = _send_response
            h.send_header = _send_header
            h.end_headers = _end_headers
            parsed = urllib.parse.urlsplit(path_and_qs)
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            force = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
            full_mode = qs.get("full", ["0"])[0] in ("1", "true", "yes")
            h._dispatch_repo_get(primary_ctx, parsed.path, qs, force=force, full_mode=full_mode, head_only=False)
            return int(captured["status"]), dict(captured["headers"]), h.wfile.getvalue()  # type: ignore[arg-type]

        viewer_scoped_eps = [
            "/api/chronology",
            "/api/chains/status",
            "/api/followons",
            "/api/worktrees",
            "/api/finops/leaderboard",
        ]
        for ep in viewer_scoped_eps:
            st1, h1, _ = _call_get(ep)
            assert st1 == 200, f"{ep} returned {st1}"
            etag1 = h1.get("etag", "")
            assert etag1

            # Matching exact ETag returns 304
            st_304, _, _ = _call_get(ep, if_none_match=etag1)
            assert st_304 == 304, f"{ep} expected 304 on exact ETag, got {st_304}"

            # Wildcard If-None-Match: * must NOT return 304 on viewer-scoped endpoints
            st_star, _, _ = _call_get(ep, if_none_match="*")
            assert st_star == 200, f"{ep} illegally returned 304 for If-None-Match: *"

            # Owner ETag with ?scopes=public must return 200
            st_cross, _, _ = _call_get(f"{ep}?scopes=public", if_none_match=etag1)
            assert st_cross == 200, f"{ep} leaked 304 across viewer scopes"

        # Verify ?refresh=1 calls bypass_cache=True on all 6 secondary endpoints
        seen_bypass: list[tuple[str, bool]] = []
        orig_cache = primary_ctx.get_or_compute_endpoint_cache

        def _spy_cache(endpoint_name, *args, **kwargs):
            seen_bypass.append((endpoint_name, bool(kwargs.get("bypass_cache", False))))
            return orig_cache(endpoint_name, *args, **kwargs)

        primary_ctx.get_or_compute_endpoint_cache = _spy_cache  # type: ignore[method-assign]
        for ep in viewer_scoped_eps + ["/api/rules-check"]:
            st_ref, _, _ = _call_get(f"{ep}?refresh=1")
            assert st_ref == 200, f"{ep}?refresh=1 returned {st_ref}"
        assert len(seen_bypass) == 6
        assert all(flag is True for _, flag in seen_bypass), f"refresh=1 missed bypass_cache: {seen_bypass}"
    finally:
        server.server_close()


def test_r2_privacy_policy_master_policy_storage_scopes_and_rules_base_sig(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round-2 regression: privacy_policy.yaml, storage_scopes_<mount>.json, master_policy, device_profile, and RL-09 spec edits invalidate caches."""
    repo = _make_repo(tmp_path, with_private=True)
    # Add a tagged card in public epic
    epic_dir = repo / "specs" / "EPIC_001_PUB"
    card_path = epic_dir / "_cns" / "work" / "S1-01.md"
    txt = card_path.read_text(encoding="utf-8")
    if "tags:" not in txt:
        txt = txt.replace("status: todo", "status: todo\ntags: [stealth]", 1)
        card_path.write_text(txt, encoding="utf-8")

    # Point HOME to tmp_path so master_policy.yaml changes are isolated
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    pub_v = cns_storage.ViewerContext.public_only()
    ctx = _make_ctx(repo, cache_ttl_seconds=3600.0)
    snap1 = ctx.get_snapshot(viewer=pub_v)
    assert any(it.get("id") == "S1-01" for it in snap1.get("items") or [])

    # 1. Writing .cns-local/privacy_policy.yaml must immediately invalidate public snapshot (zero leak!)
    local_dir = repo / ".cns-local"
    local_dir.mkdir(exist_ok=True)
    (local_dir / "privacy_policy.yaml").write_text(
        "force_private_tags:\n  - stealth\n", encoding="utf-8"
    )
    ctx._sig_memo.clear()
    for _e in ctx.cache.values():
        _e["sig_checked_ts"] = 0.0
    snap2 = ctx.get_snapshot(viewer=pub_v)
    assert not any(it.get("id") == "S1-01" for it in snap2.get("items") or []), (
        "Public viewer served stale newly-redacted card after privacy_policy.yaml update"
    )

    # 2. Named mount storage_scopes_<mount>.json, device_profile.json, and global master_policy.yaml invalidate sig
    sig_before = ctx._compute_repo_snapshot_sig(viewer=pub_v, bypass_memo=True)
    (local_dir / "storage_scopes_finance.json").write_text('{"entries": {}}\n', encoding="utf-8")
    sig_after_scope = ctx._compute_repo_snapshot_sig(viewer=pub_v, bypass_memo=True)
    assert sig_after_scope != sig_before

    (local_dir / "device_profile.json").write_text('{"tier": "light"}\n', encoding="utf-8")
    sig_after_dev = ctx._compute_repo_snapshot_sig(viewer=pub_v, bypass_memo=True)
    assert sig_after_dev != sig_after_scope

    mp_dir = fake_home / ".cns"
    mp_dir.mkdir(parents=True, exist_ok=True)
    (mp_dir / "master_policy.yaml").write_text("version: 1\n", encoding="utf-8")
    sig_after_mp = ctx._compute_repo_snapshot_sig(viewer=pub_v, bypass_memo=True)
    assert sig_after_mp != sig_after_dev

    # 3. _compute_rules_check_sig() includes base_sig & epic/spec trees (catches RL-09 duplicate specs and cns/epic.py)
    rsig1 = ctx._compute_rules_check_sig(bypass_memo=True)
    assert rsig1 is not None
    spec_dir = epic_dir / "specs"
    spec_dir.mkdir(exist_ok=True)
    (spec_dir / "shared.md").write_text("# Shared spec\n", encoding="utf-8")
    rsig2 = ctx._compute_rules_check_sig(bypass_memo=True)
    assert rsig2 != rsig1, "rules_check_sig missed epic specs/*.md addition"

    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "epic.py").write_text("# stub\n", encoding="utf-8")
    rsig3 = ctx._compute_rules_check_sig(bypass_memo=True)
    assert rsig3 != rsig2, "rules_check_sig missed vendored cns/epic.py addition"
