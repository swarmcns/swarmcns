"""Comprehensive multi-scope ScopeId & ViewerContext isolation tests (EPIC_055_SUB S3-01).

Verifies:
  1. Static exports ALWAYS clamp via intersection with ``{'public'}`` (a non-public-only
     viewer clamps to empty ``frozenset()`` — never widens to ``public``).
  2. ``exclude_private=True`` deterministically maps to ``{'public'}`` and excludes
     ``repo_private``, ``local_private``, ``mount:*``, and ``tenant:*``.
  3. Explicit ``--scopes`` / ``?scopes=`` / ``scopes=`` strictly INTERSECT with caller
     clearance and NEVER widen (invalid scope IDs fail closed).
  4. ``results_ledger`` salience is strictly scope-partitioned across ``ScopeId`` values
     and enforces downward-only lattice non-bleed.
  5. Safe additive ``ALTER TABLE`` migration upgrades legacy recall/card/epic SQLite DBs
     without ``scope_id`` column.
  6. Core surfaces — ``cns_recall``, ``streams``, ``cns_site``, ``cns_mcp``,
     ``cns_replay``, ``cns_backlog``, ``cns_housekeep``, and ``epic.py`` CLI — all honor
     ``ViewerContext`` cleanly with zero cross-scope leakage or widening.
"""

from __future__ import annotations

import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_backlog  # noqa: E402
import cns_housekeep  # noqa: E402
import cns_mcp  # noqa: E402
import cns_recall  # noqa: E402
import cns_replay  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402


def _make_epic(
    repo: Path,
    rel: str,
    *,
    status: str = "active",
    visibility: str = "public",
    scope_id: str | None = None,
) -> Path:
    ep = repo / rel
    meta = ep / "_cns"
    (meta / "work").mkdir(parents=True, exist_ok=True)
    scope_line = f'scope_id: "{scope_id}"\n' if scope_id else ""
    (meta / "EPIC.md").write_text(
        f'---\nid: {ep.name}\ntitle: "{ep.name} Title"\nstatus: {status}\nvisibility: {visibility}\n{scope_line}---\n\n# {ep.name}\n',
        encoding="utf-8",
    )
    (meta / "DECISIONS.md").write_text(f"# {ep.name} — Decisions\n", encoding="utf-8")
    return ep


def _make_card(
    ep: Path,
    cid: str,
    *,
    title: str,
    body: str,
    status: str = "todo",
    visibility: str = "public",
    scope_id: str | None = None,
    updated: str = "2026-12-18 12:00",
    extra_fm: str = "",
) -> Path:
    scope_line = f'scope_id: "{scope_id}"\n' if scope_id else ""
    path = ep / "_cns" / "work" / f"{cid}.md"
    path.write_text(
        f"---\n"
        f"id: {cid}\n"
        f'title: "{title}"\n'
        f"kind: task\n"
        f"stage: S1\n"
        f"status: {status}\n"
        f"visibility: {visibility}\n"
        f"{scope_line}"
        f'updated: "{updated}"\n'
        f"{extra_fm}"
        f"---\n\n"
        f"# {cid} — {title}\n\n{body}\n",
        encoding="utf-8",
    )
    return path


def _make_multi_scope_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    ep = _make_epic(repo, "specs/EPIC_001_MS")
    _make_card(
        ep,
        "S1-01",
        title="Public Alpha",
        body="multiscope_token public alpha content",
        visibility="public",
    )
    _make_card(
        ep,
        "S1-02",
        title="Repo Private Beta",
        body="multiscope_token repo private beta content",
        visibility="repo_private",
    )
    _make_card(
        ep,
        "S1-03",
        title="Local Private Gamma",
        body="multiscope_token local private gamma content",
        visibility="local_private",
    )
    _make_card(
        ep,
        "S1-04",
        title="Mount Client A Delta",
        body="multiscope_token mount client_a delta content",
        visibility="public",
        scope_id="mount:client_a",
    )
    _make_card(
        ep,
        "S1-05",
        title="Mount Client B Epsilon",
        body="multiscope_token mount client_b epsilon content",
        visibility="public",
        scope_id="mount:client_b",
    )
    _make_card(
        ep,
        "S1-06",
        title="Tenant Acme Zeta",
        body="multiscope_token tenant acme zeta content",
        visibility="public",
        scope_id="tenant:acme",
    )
    return repo, ep


# ---------------------------------------------------------------------------
# 1. resolve_viewer_context / static export clamp / intersection-only rules
# ---------------------------------------------------------------------------


def test_resolve_viewer_context_clamp_and_intersection() -> None:
    # Default exclude_private=True -> public only
    v_pub = cns_recall.resolve_viewer_context(exclude_private=True)
    assert v_pub.visible == frozenset({"public"})

    # Solo CLI exclude_private=False -> core 3 tiers only (no mount/tenant)
    v_cli = cns_recall.resolve_viewer_context(exclude_private=False)
    assert v_cli.visible == frozenset({"public", "repo_private", "local_private"})

    # Static export ALWAYS clamps via intersection with {'public'}
    v_nonpub_only = cns_storage.ViewerContext.create(visible={"local_private", "mount:client_a"})
    v_clamped = cns_recall.resolve_viewer_context(viewer=v_nonpub_only, is_static_export=True)
    assert v_clamped.is_static_export is True
    assert v_clamped.visible == frozenset()

    v_mixed = cns_storage.ViewerContext.create(visible={"public", "mount:client_a"})
    v_mixed_static = cns_recall.resolve_viewer_context(viewer=v_mixed, is_static_export=True)
    assert v_mixed_static.visible == frozenset({"public"})

    # requested_scopes strictly intersects — NEVER widens
    assert cns_recall.resolve_viewer_context(
        viewer=v_pub, requested_scopes="local_private,mount:secret"
    ).visible == frozenset()
    assert cns_recall.resolve_viewer_context(
        viewer=v_mixed, requested_scopes="public,mount:client_a,mount:client_b"
    ).visible == frozenset({"public", "mount:client_a"})
    assert cns_recall.resolve_viewer_context(
        viewer=v_cli, requested_scopes="public,repo_private,mount:secret"
    ).visible == frozenset({"public", "repo_private"})

    # Invalid scope IDs fail closed
    with pytest.raises(cns_storage.ScopeViolationError):
        cns_recall.resolve_viewer_context(viewer=v_cli, requested_scopes="../escape")
    with pytest.raises(cns_storage.ScopeViolationError):
        cns_recall.resolve_viewer_context(viewer=v_cli, requested_scopes="bogus_tier")

    # Unknown explicit scope_id normalizes fail-closed to local_private
    assert cns_storage.normalize_scope_id("mystery_scope") == "local_private"


# ---------------------------------------------------------------------------
# 2. evaluate_recall_visibility_gate multi-scope mode
# ---------------------------------------------------------------------------


def test_evaluate_recall_visibility_gate_multi_scope() -> None:
    v_a = cns_storage.ViewerContext.create(visible={"public", "mount:client_a"})
    assert (
        cns_recall.evaluate_recall_visibility_gate(
            is_static_export=False,
            exclude_private=False,
            doc_is_private=False,
            bridge_has_private_hop=False,
            viewer=v_a,
            doc_scope="mount:client_a",
        )
        == "allow_private_local"
    )
    assert (
        cns_recall.evaluate_recall_visibility_gate(
            is_static_export=False,
            exclude_private=False,
            doc_is_private=False,
            bridge_has_private_hop=False,
            viewer=v_a,
            doc_scope="mount:client_b",
        )
        == "deny_private_doc"
    )
    assert (
        cns_recall.evaluate_recall_visibility_gate(
            is_static_export=False,
            exclude_private=False,
            doc_is_private=False,
            bridge_has_private_hop=False,
            viewer=v_a,
            doc_scope="public",
            bridge_scopes=["public", "mount:client_b"],
        )
        == "deny_private_bridge_hop"
    )
    assert (
        cns_recall.evaluate_recall_visibility_gate(
            is_static_export=True,
            exclude_private=False,
            doc_is_private=False,
            bridge_has_private_hop=False,
            viewer=v_a,
            doc_scope="public",
        )
        == "deny_static_export"
    )


# ---------------------------------------------------------------------------
# 3. cns_recall: query_recall, search_cards_index, get_today_activity, list_epics_index
# ---------------------------------------------------------------------------


def test_recall_and_card_index_multi_scope_isolation(tmp_path: Path) -> None:
    repo, _ep = _make_multi_scope_repo(tmp_path)

    # exclude_private=True excludes repo_private, local_private, mount:*, tenant:*
    r_pub = cns_recall.query_recall(repo, "multiscope_token", exclude_private=True)
    assert [a["card_id"] for a in r_pub["anchors"]] == ["S1-01"]
    assert r_pub["meta"]["visible_scopes"] == ["public"]

    # Solo CLI exclude_private=False returns core 3 tiers only (no mount:* or tenant:*)
    r_cli = cns_recall.query_recall(repo, "multiscope_token", exclude_private=False)
    assert sorted(a["card_id"] for a in r_cli["anchors"]) == ["S1-01", "S1-02", "S1-03"]

    # mount:client_a viewer sees ONLY public + mount:client_a (never repo_private, local_private, client_b, acme)
    v_a = cns_storage.ViewerContext.create(visible={"public", "mount:client_a"})
    r_a = cns_recall.query_recall(repo, "multiscope_token", viewer=v_a)
    assert sorted(a["card_id"] for a in r_a["anchors"]) == ["S1-01", "S1-04"]

    # mount:client_a-ONLY viewer (without public) sees ONLY S1-04
    v_a_only = cns_storage.ViewerContext.create(visible={"mount:client_a"})
    r_a_only = cns_recall.query_recall(repo, "multiscope_token", viewer=v_a_only)
    assert [a["card_id"] for a in r_a_only["anchors"]] == ["S1-04"]

    # Requested scopes intersection-only (cannot widen public viewer to mount:client_b or local_private)
    r_widen = cns_recall.query_recall(repo, "multiscope_token", exclude_private=True, scopes="local_private,mount:client_b")
    assert r_widen["anchors"] == []
    assert r_widen["meta"]["visible_scopes"] == []

    # Static export with non-public viewer returns zero hits and deny_static_export
    v_local_only = cns_storage.ViewerContext.create(visible={"local_private"})
    r_static = cns_recall.query_recall(repo, "multiscope_token", viewer=v_local_only, is_static_export=True)
    assert r_static["anchors"] == []
    assert r_static["meta"]["visibility_decision"] == "deny_static_export"
    assert r_static["meta"]["visible_scopes"] == []

    # search_cards_index (both FTS and structured query) honors ViewerContext
    s_pub = cns_recall.search_cards_index(repo, query="multiscope_token", exclude_private=True)
    assert [m["card_id"] for m in s_pub["matches"]] == ["S1-01"]
    assert s_pub["indexed_cards"] == 1

    s_a = cns_recall.search_cards_index(repo, query="multiscope_token", viewer=v_a)
    assert sorted(m["card_id"] for m in s_a["matches"]) == ["S1-01", "S1-04"]
    assert s_a["indexed_cards"] == 2

    s_a_only = cns_recall.search_cards_index(repo, viewer=v_a_only)
    assert [m["card_id"] for m in s_a_only["matches"]] == ["S1-04"]
    assert s_a_only["indexed_cards"] == 1

    # get_today_activity honors ViewerContext and counts only visible cards
    t_a = cns_recall.get_today_activity(repo, since="2026-01-01", viewer=v_a)
    assert sorted(m["card_id"] for m in t_a["items"]) == ["S1-01", "S1-04"]
    assert t_a["indexed_cards"] == 2

    # list_epics_index counts ONLY visible-scope cards (zero hidden-card cardinality leak)
    e_pub = cns_recall.list_epics_index(repo, exclude_private=True)
    assert e_pub["epics"][0]["total"] == 1
    assert e_pub["indexed_cards"] == 1
    e_a = cns_recall.list_epics_index(repo, viewer=v_a)
    assert e_a["epics"][0]["total"] == 2
    assert e_a["indexed_cards"] == 2
    e_cli = cns_recall.list_epics_index(repo, exclude_private=False)
    assert e_cli["epics"][0]["total"] == 3
    assert e_cli["indexed_cards"] == 3

    # confirm_hebbian_followup fails closed when caller_scope is outside viewer clearance
    fh = cns_recall.confirm_hebbian_followup(
        repo,
        card_ids=["EPIC_001_MS/S1-01"],
        viewer=v_a,
        caller_scope="mount:client_b",
    )
    assert fh["hebbian_edges_reinforced"] == 0
    assert fh["confirmed_targets"] == []


# ---------------------------------------------------------------------------
# 4. Scope-partitioned results_ledger salience (zero cross-scope bleed)
# ---------------------------------------------------------------------------


def test_results_ledger_salience_strictly_scope_partitioned(tmp_path: Path) -> None:
    repo = tmp_path / "sal_repo"
    ep = _make_epic(repo, "specs/EPIC_002_SAL")
    for cid in ("S1-01", "S1-02", "S1-03", "S1-04"):
        _make_card(
            ep,
            cid,
            title=f"Candidate {cid}",
            body="sal_scope_probe identical body text",
            status="done",
            visibility="public",
        )

    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "results_ledger.jsonl").write_text(
        "\n".join(
            [
                # Public win -> boosts S1-01 for public viewers
                json.dumps({"seq": 1, "outcome": "win", "card_uid": "EPIC_002_SAL/S1-01", "scope_id": "public"}),
                # mount:client_b win targeting public card S1-02 -> MUST NOT boost S1-02 for ANY viewer
                json.dumps({"seq": 2, "outcome": "win", "card_uid": "EPIC_002_SAL/S1-02", "scope_id": "mount:client_b"}),
                # local_private win targeting public card S1-03 -> MUST NOT boost S1-03 on public view
                json.dumps({"seq": 3, "outcome": "win", "card_uid": "EPIC_002_SAL/S1-03", "scope_id": "local_private"}),
                # tenant:acme loss targeting public card S1-04 -> MUST NOT penalize S1-04 for mount:client_a
                json.dumps({"seq": 4, "outcome": "loss", "card_uid": "EPIC_002_SAL/S1-04", "scope_id": "tenant:acme"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    for viewer in (
        cns_storage.ViewerContext.public_only(),
        cns_storage.ViewerContext.create(visible={"public", "mount:client_a"}),
        cns_storage.ViewerContext.create(visible={"public", "mount:client_b", "local_private", "tenant:acme"}),
    ):
        res = cns_recall.query_recall(repo, "sal_scope_probe", viewer=viewer, no_decay=True)
        by_id = {a["card_id"]: a for a in res["anchors"]}
        assert by_id["S1-01"]["salience"] > 1.0
        assert by_id["S1-02"]["salience"] == 1.0
        assert by_id["S1-03"]["salience"] == 1.0
        assert by_id["S1-04"]["salience"] == 1.0


# ---------------------------------------------------------------------------
# 5. Legacy DB additive ALTER TABLE migration for scope_id
# ---------------------------------------------------------------------------


def test_legacy_recall_and_card_index_db_migrates_scope_id(tmp_path: Path) -> None:
    repo, _ep = _make_multi_scope_repo(tmp_path)
    # Build current DB first, then drop scope_id column on SQLite 3.35+ or simulate legacy tables
    cns_recall.build_or_refresh_recall_index(repo)
    cns_recall.search_cards_index(repo)
    db_path = cns_recall.recall_index_path(repo)

    conn = sqlite3.connect(str(db_path))
    try:
        cols_docs = {r[1] for r in conn.execute("PRAGMA table_info(docs)").fetchall()}
        assert "scope_id" in cols_docs
        cols_cards = {r[1] for r in conn.execute("PRAGMA table_info(card_index)").fetchall()}
        assert "scope_id" in cols_cards
        # Create a legacy-like table copy without scope_id to verify _ensure_* migration
        conn.execute("ALTER TABLE docs RENAME TO docs_new")
        conn.execute(
            """
            CREATE TABLE docs (
                doc_id TEXT PRIMARY KEY, kind TEXT NOT NULL, epic_id TEXT NOT NULL, card_id TEXT NOT NULL,
                status TEXT NOT NULL, visibility TEXT NOT NULL, is_private INTEGER NOT NULL,
                standing INTEGER NOT NULL, updated_epoch REAL NOT NULL, rel_path TEXT NOT NULL,
                mtime_ns INTEGER NOT NULL, sha256 TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
                tokens_meta TEXT NOT NULL, review_status TEXT NOT NULL DEFAULT 'unreviewed',
                reviewed_by TEXT NOT NULL DEFAULT '', reviewed_at TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '', provenance_tier TEXT NOT NULL DEFAULT 'unverified_claim',
                has_receipt INTEGER NOT NULL DEFAULT 0, receipt_sha_valid INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            INSERT INTO docs VALUES
            ('card:L/P1','card','L','P1','todo','public',0,0,1.0,'specs/L/P1.md',1,'a','Pub','b','m','unreviewed','','','','unverified_claim',0,0),
            ('card:L/R1','card','L','R1','todo','repo_private',1,0,1.0,'specs/L/R1.md',1,'b','Rep','b','m','unreviewed','','','','unverified_claim',0,0),
            ('card:L/L1','card','L','L1','todo','local_private',1,0,1.0,'specs/L/L1.md',1,'c','Loc','b','m','unreviewed','','','','unverified_claim',0,0)
            """
        )
        assert cns_recall._ensure_docs_scope_column(conn) is True
        scopes = dict(conn.execute("SELECT card_id, scope_id FROM docs").fetchall())
        assert scopes == {"P1": "public", "R1": "repo_private", "L1": "local_private"}
        # Idempotent on second run
        assert cns_recall._ensure_docs_scope_column(conn) is False
        conn.execute("DROP TABLE docs")
        conn.execute("ALTER TABLE docs_new RENAME TO docs")
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 6. streams, cns_site, cns_mcp, cns_replay, cns_backlog, cns_housekeep
# ---------------------------------------------------------------------------


def test_streams_and_site_honor_viewer_context(tmp_path: Path) -> None:
    repo, _ep = _make_multi_scope_repo(tmp_path)
    v_pub = cns_storage.ViewerContext.public_only()
    v_a = cns_storage.ViewerContext.create(visible={"public", "mount:client_a"})
    v_local_only = cns_storage.ViewerContext.create(visible={"local_private"})

    snap_pub = streams.collect_repo_snapshot(repo, viewer=v_pub, epic_mod=epic_mod)
    assert [i["id"] for i in snap_pub["items"]] == ["S1-01"]
    assert snap_pub["meta"]["visible_scopes"] == ["public"]

    snap_a = streams.collect_repo_snapshot(repo, viewer=v_a, epic_mod=epic_mod)
    assert sorted(i["id"] for i in snap_a["items"]) == ["S1-01", "S1-04"]
    assert snap_a["meta"]["viewer_clearance_hash"] == v_a.viewer_clearance_hash

    # Site snapshot and static build honor ViewerContext & static export clamp
    site_pub = cns_site.site_snapshot(repo, viewer=v_a, is_static_export=True, epic_mod=epic_mod)
    assert [i["id"] for i in site_pub["items"]] == ["S1-01"]
    assert site_pub["meta"]["visible_scopes"] == ["public"]

    site_empty = cns_site.site_snapshot(repo, viewer=v_local_only, is_static_export=True, epic_mod=epic_mod)
    assert site_empty["items"] == []
    assert site_empty["meta"]["visible_scopes"] == []

    out_dir = tmp_path / "site_out"
    built = cns_site.build_site(repo, out_dir, viewer=v_a, is_static_export=True, epic_mod=epic_mod)
    assert [i["id"] for i in built["snapshot"]["items"]] == ["S1-01"]


def test_cns_site_http_scopes_query_param_intersection_only(tmp_path: Path) -> None:
    repo, _ep = _make_multi_scope_repo(tmp_path)
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=True,
        epic_mod=epic_mod,
    )
    import threading

    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        for route in ("/api/ambient/status", "/api/chains/status", "/api/followons", "/api/upstream/status"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", f"{route}?scopes=local_private,mount:secret")
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                assert resp.status == 200
                # Server has exclude_private=True (public only) -> intersection is empty, NEVER widened!
                assert data["exclude_private"] is True
                assert data["visible_scopes"] == []
            finally:
                conn.close()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", f"{route}?scopes=../bad")
                resp = conn.getresponse()
                resp.read()
                assert resp.status == 400
            finally:
                conn.close()
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def test_mcp_replay_backlog_and_housekeep_honor_viewer_context(tmp_path: Path) -> None:
    repo, _ep = _make_multi_scope_repo(tmp_path)
    v_pub = cns_storage.ViewerContext.public_only()
    v_a = cns_storage.ViewerContext.create(visible={"public", "mount:client_a"})
    v_local_only = cns_storage.ViewerContext.create(visible={"local_private"})

    # MCP gate & server viewer intersection
    assert (
        cns_mcp.evaluate_mcp_resource_gate(
            True, False, False, False, viewer=v_a, item_scope="mount:client_a"
        )
        == "allow_private_local"
    )
    assert (
        cns_mcp.evaluate_mcp_resource_gate(
            True, False, False, False, viewer=v_a, item_scope="mount:client_b"
        )
        == "filter_private"
    )

    srv = cns_mcp.EosMcpServer(repo, profile="owner_readonly")
    srv.viewer = v_a  # type: ignore[attr-defined]
    srv.allowed_scopes = ("public", "mount:client_a")  # type: ignore[attr-defined]
    ov = cns_mcp._tool_overview(srv, {"scopes": "public,mount:client_a,mount:client_b"})
    assert ov["exclude_private"] is False
    assert ov["counts"]["items"] == 2
    rec = cns_mcp._tool_recall_related(srv, {"query": "multiscope_token", "scopes": "public,mount:client_b"})
    assert [a["card_id"] for a in rec["anchors"]] == ["S1-01"]

    # Replay always clamps to public on static export
    assert (
        cns_replay.evaluate_replay_export_filter(
            "public", "card_transition", "core", False, viewer=v_a, scope_id="mount:client_a"
        )
        == "strip_event"
    )
    assert (
        cns_replay.evaluate_replay_export_filter(
            "public", "card_transition", "core", False, viewer=v_local_only, scope_id="public"
        )
        == "strip_event"
    )
    bundle = cns_replay.compile_replay_bundle(repo, viewer=v_a)
    assert bundle["summary"]["cards_total"] == 1
    card_ids_in_replay = {e.get("card_id") for e in bundle.get("events", []) if e.get("card_id")}
    assert card_ids_in_replay.isdisjoint({"S1-02", "S1-03", "S1-04", "S1-05", "S1-06"})
    bundle_empty = cns_replay.compile_replay_bundle(repo, viewer=v_local_only)
    assert bundle_empty["summary"]["cards_total"] == 0

    # Backlog classify_next_batch_tier & audit_backlog_reconciliation
    cls_denied = cns_backlog.classify_next_batch_tier(
        category="closeout_candidate",
        is_quarantined=False,
        is_private=False,
        viewer=v_a,
        scope_id="mount:client_b",
    )
    assert cls_denied["allowed"] is False
    assert cls_denied["tier"] == "filtered_private"
    audit_pub = cns_backlog.audit_backlog_reconciliation(repo, viewer=v_pub, epic_mod=epic_mod)
    assert audit_pub["epics_scanned"] == 1
    assert audit_pub["cards_scanned"] == 1
    audit_a = cns_backlog.audit_backlog_reconciliation(repo, viewer=v_a, epic_mod=epic_mod)
    assert audit_a["cards_scanned"] == 2

    # Housekeep honors viewer + scopes intersection
    hk = cns_housekeep.run_housekeep(repo, apply=False, viewer=v_a, scopes="public,mount:client_b")
    assert hk["visible_scopes"] == ["public"]
    assert hk["exclude_private"] is True


# ---------------------------------------------------------------------------
# 7. CLI --scopes on epic.py recall / find / today (intersection-only)
# ---------------------------------------------------------------------------


def test_epic_cli_scopes_flag_intersection_only(tmp_path: Path) -> None:
    repo, _ep = _make_multi_scope_repo(tmp_path)
    epic_py = str(FRAMEWORK / "epic.py")

    def _run(*args: str) -> dict:
        proc = subprocess.run(
            [sys.executable, epic_py, *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(proc.stdout)

    # recall --exclude-private --scopes local_private,mount:client_b -> empty (never widens!)
    r_widen = _run("recall", "multiscope_token", "--repo", str(repo), "--exclude-private", "--scopes", "local_private,mount:client_b", "--json")
    assert r_widen["anchors"] == []
    assert r_widen["meta"]["visible_scopes"] == []

    # find --scopes public,repo_private -> intersects solo CLI clearance
    f_res = _run("find", "multiscope_token", "--repo", str(repo), "--scopes", "public,repo_private", "--json")
    assert sorted(m["card_id"] for m in f_res["matches"]) == ["S1-01", "S1-02"]

    # find --epics --scopes public -> total counts only public cards
    e_res = _run("find", "--epics", "--repo", str(repo), "--scopes", "public", "--json")
    assert e_res["epics"][0]["total"] == 1

    # today --scopes public -> only public card
    t_res = _run("today", "--since", "2026-01-01", "--repo", str(repo), "--scopes", "public", "--json")
    assert [m["card_id"] for m in t_res["items"]] == ["S1-01"]


def test_refresh_fast_path_migrates_missing_docs_scope_column(tmp_path: Path) -> None:
    """P2-2: build_or_refresh_recall_index(force=False) migrates docs.scope_id even when corpus_stat_sig matches."""
    repo, _ep = _make_multi_scope_repo(tmp_path)
    cns_recall.build_or_refresh_recall_index(repo, force=True)
    db_path = cns_recall.recall_index_path(repo)

    conn = sqlite3.connect(str(db_path))
    try:
        # Rebuild docs WITHOUT scope_id while preserving matching recall_meta stat signature
        conn.execute(
            """
            CREATE TABLE docs_old (
                doc_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                epic_id TEXT NOT NULL,
                card_id TEXT NOT NULL,
                status TEXT NOT NULL,
                visibility TEXT NOT NULL,
                is_private INTEGER NOT NULL,
                standing INTEGER NOT NULL,
                updated_epoch REAL NOT NULL,
                rel_path TEXT NOT NULL,
                mtime_ns INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                tokens_meta TEXT NOT NULL,
                review_status TEXT NOT NULL DEFAULT 'unreviewed',
                reviewed_by TEXT NOT NULL DEFAULT '',
                reviewed_at TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '',
                provenance_tier TEXT NOT NULL DEFAULT 'unverified_claim',
                has_receipt INTEGER NOT NULL DEFAULT 0,
                receipt_sha_valid INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            "INSERT INTO docs_old SELECT doc_id, kind, epic_id, card_id, status, visibility, "
            "is_private, standing, updated_epoch, rel_path, mtime_ns, sha256, title, body, "
            "tokens_meta, review_status, reviewed_by, reviewed_at, author, provenance_tier, "
            "has_receipt, receipt_sha_valid FROM docs"
        )
        conn.execute("DROP TABLE docs")
        conn.execute("ALTER TABLE docs_old RENAME TO docs")
        conn.commit()
        cols_before = {str(r[1]) for r in conn.execute("PRAGMA table_info(docs)").fetchall()}
        assert "scope_id" not in cols_before
    finally:
        conn.close()

    # Fast-path refresh MUST detect missing scope_id and run ALTER TABLE migration
    cns_recall.build_or_refresh_recall_index(repo, force=False)

    conn2 = sqlite3.connect(str(db_path))
    try:
        cols_after = {str(r[1]) for r in conn2.execute("PRAGMA table_info(docs)").fetchall()}
        assert "scope_id" in cols_after
    finally:
        conn2.close()
