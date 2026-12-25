"""Tests for Hebbian GraphRAG export API, privacy partitioning, and Dashboard Graphs tab integration."""

from __future__ import annotations

import http.client
import json
import re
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

import cns_control  # noqa: E402
import cns_recall  # noqa: E402
import cns_site  # noqa: E402
import epic as epic_mod  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_repo_with_hebbian_data(tmp_path: Path) -> Path:
    repo = tmp_path / "hebbian_dash_repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Tester")

    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "cns_repo_config.yaml").write_text(
        "repo_id: hebbian-demo\n"
        "approval_authority: Owner\n"
        "worktree:\n  enabled: false\n"
        "validate:\n  worktree_check: false\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Hebbian Demo\n", encoding="utf-8")

    ep_a = repo / "specs" / "EPIC_001_ALP"
    ep_b = repo / "specs" / "EPIC_002_BET"
    epic_mod.init_epic(ep_a, "EPIC_001_ALP", "Alpha Engine", light=True)
    epic_mod.init_epic(ep_b, "EPIC_002_BET", "Beta Bridge", light=True)

    def _write_card(
        ep_dir: Path,
        card_id: str,
        title: str,
        *,
        stage: str = "S1",
        owns_paths: list[str] | None = None,
        depends_on: list[str] | None = None,
        decisions: list[str] | None = None,
        visibility: str = "",
    ) -> None:
        lines = [
            "---",
            f"id: {card_id}",
            f"title: {title}",
            "status: todo",
            f"stage: {stage}",
            "updated: 2026-12-24",
        ]
        if visibility:
            lines.append(f"visibility: {visibility}")
        if owns_paths:
            lines.append("owns_paths:")
            lines.extend(f"  - {p}" for p in owns_paths)
        if depends_on:
            lines.append("depends_on:")
            lines.extend(f"  - {d}" for d in depends_on)
        if decisions:
            lines.append("decisions:")
            lines.extend(f"  - {d}" for d in decisions)
        lines.extend(["---", "", f"# {card_id}: {title}", "", "Implementation details.", ""])
        cns_sub = ep_dir / "_cns" if (ep_dir / "_cns").is_dir() else ep_dir / "_eos"
        (cns_sub / "work" / f"{card_id}.md").write_text("\n".join(lines), encoding="utf-8")

    # Public cards across two epics sharing an owns_paths file + explicit depends_on & decision
    _write_card(
        ep_a,
        "S1-01",
        "Alpha Parser Core",
        stage="S1",
        owns_paths=["src/shared_core.py"],
        decisions=["D-20261224-01"],
    )
    _write_card(
        ep_a,
        "S1-02",
        "Alpha Graph Indexer",
        stage="S1",
        depends_on=["S1-01"],
        owns_paths=["src/shared_core.py"],
    )
    _write_card(
        ep_b,
        "S1-01",
        "Beta Cross-Epic Consumer",
        stage="S1",
        owns_paths=["src/shared_core.py"],
    )
    # Private card touching the same path (must be stripped under exclude_private=True)
    _write_card(
        ep_a,
        "S1-99",
        "SECRET_PRIVATE_STRATAGEM",
        stage="S1",
        owns_paths=["src/shared_core.py"],
        visibility="local_private",
    )

    cns_a = ep_a / "_cns" if (ep_a / "_cns").is_dir() else ep_a / "_eos"
    (cns_a / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## D-20261224-01 — Shared Core Architecture\n"
        "- **status:** adopted\n"
        "- **summary:** Keep shared_core pure and deterministic.\n",
        encoding="utf-8",
    )

    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init hebbian test repo")

    # Build recall index & seed both public and private Hebbian reinforcements
    cns_recall.build_or_refresh_recall_index(repo, force=True)
    now_ep = time.time()
    with cns_recall.recall_index_lock(repo):
        conn = cns_recall._open_recall_db(repo, create=False)
        assert conn is not None
        try:
            cns_recall._ensure_hebbian_tables(conn)
            conn.execute(
                "INSERT OR REPLACE INTO edge_reinforcement_public"
                "(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "card:EPIC_001_ALP/S1-02",
                    "card:EPIC_001_ALP/S1-01",
                    "depends_on",
                    3.0,
                    1.3466,
                    now_ep,
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO edge_reinforcement_private"
                "(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "card:EPIC_001_ALP/S1-01",
                    "card:EPIC_001_ALP/S1-99",
                    "owns_paths",
                    5.0,
                    1.4479,
                    now_ep,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    return repo


def _http_get(
    host: str,
    port: int,
    path: str,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, body
    finally:
        conn.close()


def test_export_recall_graph_weights_decay_and_privacy_isolation(tmp_path: Path) -> None:
    repo = _init_repo_with_hebbian_data(tmp_path)
    now_ep = time.time()

    # 1. Local full view includes both public & private nodes and reinforced edges
    full_g = cns_recall.export_recall_graph(repo, exclude_private=False, now_epoch=now_ep)
    assert full_g["ok"] is True
    assert full_g["index_available"] is True
    node_ids = {n["id"] for n in full_g["nodes"]}
    assert "card:EPIC_001_ALP/S1-01" in node_ids
    assert "card:EPIC_001_ALP/S1-02" in node_ids
    assert "card:EPIC_002_BET/S1-01" in node_ids
    assert "card:EPIC_001_ALP/S1-99" in node_ids
    assert "decision:EPIC_001_ALP/D-20261224-01" in node_ids

    # Symmetric owns_paths edge between ALP/S1-01 and BET/S1-01 is canonicalized (emitted once) and cross-epic
    cross_owns = [
        e
        for e in full_g["edges"]
        if e["rel"] == "owns_paths"
        and {e["from"], e["to"]} == {"card:EPIC_001_ALP/S1-01", "card:EPIC_002_BET/S1-01"}
    ]
    assert len(cross_owns) == 1
    assert cross_owns[0]["cross_epic"] is True
    assert cross_owns[0]["symmetric"] is True

    # Public reinforced depends_on edge shows live boost > 1.0 and effective_weight = base * boost
    reinf_dep = next(
        e
        for e in full_g["edges"]
        if e["from"] == "card:EPIC_001_ALP/S1-02"
        and e["to"] == "card:EPIC_001_ALP/S1-01"
        and e["rel"] == "depends_on"
    )
    assert reinf_dep["reinforced"] is True
    assert reinf_dep["hebbian_boost"] > 1.3
    assert reinf_dep["effective_weight"] == pytest.approx(
        reinf_dep["base_weight"] * reinf_dep["hebbian_boost"], rel=1e-3
    )

    # 90-day decay check: 90 days later, hits halve and boost drops cleanly
    later_g = cns_recall.export_recall_graph(repo, exclude_private=False, now_epoch=now_ep + 90 * 86400)
    reinf_later = next(
        e
        for e in later_g["edges"]
        if e["from"] == "card:EPIC_001_ALP/S1-02"
        and e["to"] == "card:EPIC_001_ALP/S1-01"
        and e["rel"] == "depends_on"
    )
    assert reinf_later["hebbian_hits"] < reinf_dep["hebbian_hits"]
    assert 1.0 < reinf_later["hebbian_boost"] < reinf_dep["hebbian_boost"]

    # 2. Public-only view strictly strips private node, incident edges, and private Hebbian table
    pub_g = cns_recall.export_recall_graph(repo, exclude_private=True, now_epoch=now_ep)
    pub_json = json.dumps(pub_g)
    assert "S1-99" not in pub_json
    assert "SECRET_PRIVATE_STRATAGEM" not in pub_json
    assert pub_g["stats"]["reinforced_edges"] == 1

    # 3. Static export fails closed
    static_g = cns_recall.export_recall_graph(repo, is_static_export=True, now_epoch=now_ep)
    assert static_g["nodes"] == []
    assert static_g["edges"] == []
    assert static_g["meta"]["visibility_decision"] == "deny_static_export"


def test_http_recall_graph_endpoint_etag_privacy_and_non_mutating_highlight(tmp_path: Path) -> None:
    repo = _init_repo_with_hebbian_data(tmp_path)
    srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=False, epic_mod=epic_mod)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    host, port = srv.server_address[:2]

    try:
        # Live HTML exposes recall_graph_api
        st_html, _, body_html = _http_get(host, port, "/")
        assert st_html == 200
        html_str = body_html.decode("utf-8")
        assert '"recall_graph_api":"/api/recall/graph"' in html_str.replace(" ", "")

        # GET /api/recall/graph returns 200 + ETag + 304 on repeat
        st, hdrs, body = _http_get(host, port, "/api/recall/graph")
        assert st == 200
        etag = hdrs.get("etag", "")
        assert etag
        data = json.loads(body.decode("utf-8"))
        assert data["ok"] is True
        assert data["stats"]["total_nodes"] >= 5
        assert data["stats"]["reinforced_edges"] >= 2

        st_304, _, body_304 = _http_get(host, port, "/api/recall/graph", headers={"If-None-Match": etag})
        assert st_304 == 304
        assert body_304 == b""

        # exclude_private=1 strips private card & private reinforcement
        st_pub, _, body_pub = _http_get(host, port, "/api/recall/graph?exclude_private=1")
        assert st_pub == 200
        pub_txt = body_pub.decode("utf-8")
        assert "SECRET_PRIVATE_STRATAGEM" not in pub_txt
        assert "S1-99" not in pub_txt

        # Unknown repo returns 404; bad host rejected
        st_unk, _, _ = _http_get(host, port, "/api/recall/graph?repo=nonexistent")
        assert st_unk == 404
        st_bad_host, _, _ = _http_get(host, port, "/api/recall/graph", headers={"Host": "evil.example.com"})
        assert st_bad_host == 403

        # Non-mutating highlight query (?reinforce=0) does not reinforce Hebbian edges
        st_q, _, body_q = _http_get(host, port, "/api/recall?q=Alpha&reinforce=0")
        assert st_q == 200
        q_data = json.loads(body_q.decode("utf-8"))
        assert q_data["meta"]["reinforce_enabled"] is False
        assert q_data["meta"]["hebbian_edges_reinforced"] == 0
    finally:
        srv.shutdown()
        srv.server_close()

    # Static site build keeps recall_graph_api as None and never embeds recall_index.sqlite
    static_out = tmp_path / "static_out"
    built = cns_site.build_site(repo, static_out, exclude_private=True, epic_mod=epic_mod)
    static_html = built["index_path"].read_text(encoding="utf-8")
    m = re.search(r"window\.__EOS_RUNTIME__\s*=\s*(\{.*?\});", static_html, re.S)
    assert m is not None
    rt = json.loads(m.group(1))
    assert rt["recall_graph_api"] is None
    assert "SECRET_PRIVATE_STRATAGEM" not in static_html


def test_local_assistant_knows_hebbian_memory_graph(tmp_path: Path) -> None:
    repo = _init_repo_with_hebbian_data(tmp_path)
    res = cns_control._local_grounded_chat(
        {"meta": {"repo_name": "hebbian-demo"}, "epics": [], "items": [], "decisions": []},
        "How does the Hebbian GraphRAG graph work?",
        writable=False,
        repo_root=repo,
    )
    reply = str(res.get("reply") or "")
    assert "Hebbian Memory" in reply
    assert "/api/recall/graph" in reply


def test_export_recall_graph_readonly_db_missing_docs_degrades_gracefully(tmp_path: Path) -> None:
    """P2 regression: read-only recall_index.sqlite lacking `docs` table returns empty payload instead of OperationalError."""
    import os
    import sqlite3

    repo = tmp_path / "ro_card_only_repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Tester")
    (repo / "README.md").write_text("# RO Card Index Only\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")

    local_dir = repo / ".cns-local"
    local_dir.mkdir(mode=0o700, exist_ok=True)
    db_path = local_dir / "recall_index.sqlite"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE card_index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.commit()
    finally:
        conn.close()
    os.chmod(db_path, 0o444)
    try:
        res = cns_recall.export_recall_graph(repo, exclude_private=False)
        assert res["ok"] is True
        assert res["index_available"] is False
        assert res["nodes"] == []
        assert res["edges"] == []
    finally:
        os.chmod(db_path, 0o600)


def test_export_recall_graph_symmetric_edge_picks_stronger_decayed_boost(tmp_path: Path) -> None:
    """P2 regression: symmetric owns_paths edge selects stronger decayed boost rather than merely newest timestamp."""
    repo = _init_repo_with_hebbian_data(tmp_path)
    now_ep = time.time()
    src = "card:EPIC_001_ALP/S1-01"
    dst = "card:EPIC_002_BET/S1-01"

    with cns_recall.recall_index_lock(repo):
        conn = cns_recall._open_recall_db(repo, create=False)
        assert conn is not None
        try:
            cns_recall._ensure_hebbian_tables(conn)
            # Direction A->B has 10 hits from 1 day ago (strong boost ~1.60x)
            conn.execute(
                "INSERT OR REPLACE INTO edge_reinforcement_public"
                "(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (src, dst, "owns_paths", 10.0, 1.599, now_ep - 86400.0),
            )
            # Direction B->A has only 1 hit right now (weaker boost ~1.17x)
            conn.execute(
                "INSERT OR REPLACE INTO edge_reinforcement_public"
                "(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (dst, src, "owns_paths", 1.0, 1.173, now_ep),
            )
            conn.commit()
        finally:
            conn.close()

    g = cns_recall.export_recall_graph(repo, exclude_private=True, now_epoch=now_ep)
    edge = next(
        e for e in g["edges"]
        if e["rel"] == "owns_paths" and {e["from"], e["to"]} == {src, dst}
    )
    assert edge["hebbian_boost"] > 1.50
    assert edge["hebbian_hits"] > 9.0

