"""Tests for SwarmCNS v2.7.6 automatic & CLI idempotent historical Hebbian citation backfill."""

from __future__ import annotations

import json
import os
from pathlib import Path
import site
import sqlite3
import subprocess
import sys
import time

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_recall  # noqa: E402
import cns_recall_shards  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402

_USER_SITE = str(Path(yaml.__file__).resolve().parent.parent)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    orig_pp = os.environ.get("PYTHONPATH", "")
    extra_paths = [p for p in (_USER_SITE, site.getusersitepackages()) if p]
    merged_pp = os.pathsep.join([*extra_paths, *([orig_pp] if orig_pp else [])])
    monkeypatch.setenv("PYTHONPATH", merged_pp)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    return fake_home


def _write_file(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_epic(repo_root: Path, rel_epic: str, *, private: bool = False) -> Path:
    ep_dir = repo_root / rel_epic
    (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    priv_line = "visibility: private\nprivate: true\n" if private else ""
    _write_file(
        ep_dir / "_cns" / "EPIC.md",
        f"---\nid: {ep_dir.name}\nstatus: active\n{priv_line}---\n\n# {ep_dir.name}\n",
    )
    _write_file(ep_dir / "_cns" / "DECISIONS.md", "# Decisions\n")
    _write_file(ep_dir / "_cns" / "STATE.md", "# State\n")
    _write_file(ep_dir / "_cns" / "PLAN.md", "# Plan\n")
    return ep_dir


def _make_card(
    ep_dir: Path,
    card_id: str,
    *,
    title: str,
    body: str,
    status: str = "todo",
    stage: str = "S1",
    updated: str = "2026-12-20",
    visibility: str | None = None,
    scope_id: str | None = None,
    depends_on: list[str] | None = None,
    decisions: list[str] | None = None,
    spec: list[str] | None = None,
    owns_paths: list[str] | None = None,
    refutes: list[str] | None = None,
) -> Path:
    meta: dict[str, object] = {
        "id": card_id,
        "title": title,
        "stage": stage,
        "status": status,
        "lane": "core",
        "gate": "G1",
        "owner": "owner",
        "depends_on": depends_on or [],
        "decisions": decisions or [],
        "spec": spec or [],
        "evidence": [],
        "owns_paths": owns_paths or [],
        "created_by": "owner",
        "created": updated,
        "updated": updated,
    }
    if visibility is not None:
        meta["visibility"] = visibility
    if scope_id is not None:
        meta["scope_id"] = scope_id
    if refutes:
        meta["refutes"] = refutes
    fm = yaml.safe_dump(meta, sort_keys=False)
    return _write_file(
        ep_dir / "_cns" / "work" / f"{card_id}.md",
        f"---\n{fm}---\n\n# {card_id} — {title}\n\n"
        f"## Scope\n\n{body}\n\n"
        f"## Acceptance\n\n- Verified.\n\n"
        f"## Key facts\n\n- Recorded.\n\n"
        f"## History\n\n- {updated}: created.\n\n"
        f"## Remaining\n\n- None.\n",
    )


def _fetch_rows(db_path: Path, table: str) -> list[tuple[str, str, str, float, float]]:
    con = sqlite3.connect(str(db_path))
    try:
        return [
            (str(r[0]), str(r[1]), str(r[2]), float(r[3]), float(r[4]))
            for r in con.execute(
                f"SELECT src_id, dst_id, rel, hits, last_traversed_epoch FROM {table} ORDER BY src_id, dst_id, rel"
            ).fetchall()
        ]
    finally:
        con.close()


def test_auto_backfill_on_index_build_is_truthful_idempotent_and_non_destructive(tmp_path: Path) -> None:
    """build_or_refresh_recall_index automatically seeds historical done cards once with truthful
    completion timestamps, excludes todo/owns_paths/refutes, preserves higher existing hits,
    and stamps recall_meta('hebbian_backfill_v')."""
    repo = tmp_path / "auto_backfill_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    ep = _make_epic(repo, "specs/EPIC_080_BKF")
    _write_file(
        ep / "_cns" / "DECISIONS.md",
        "# Decisions\n\n## D-20261101-01 — Historical Architecture\n"
        "- **status:** adopted\n- **date:** 2026-11-01\n- **decision:** Historical seed.\n",
    )
    _write_file(ep / "080_001_BKF_SPEC.md", "# Spec\n\nHistorical spec.\n")
    _make_card(ep, "S1-01", title="Base Done", body="base", status="done", updated="2026-10-01", owns_paths=["src/a.py"])
    _make_card(ep, "S1-02", title="Disputed", body="disputed", status="done", updated="2026-10-01")
    _make_card(
        ep,
        "S1-03",
        title="Historical Shipped Feature",
        body="shipped months ago",
        status="done",
        updated="2026-10-15",
        depends_on=["S1-01"],
        decisions=["D-20261101-01"],
        spec=["specs/EPIC_080_BKF/080_001_BKF_SPEC.md"],
        owns_paths=["src/a.py"],
        refutes=["S1-02"],
    )
    _make_card(
        ep,
        "S1-04",
        title="Open Todo Card",
        body="not done yet",
        status="todo",
        updated="2026-12-24",
        depends_on=["S1-03"],
    )

    # First index build with backfill_hebbian=False simulates pre-v2.7.6 DB with existing live edge (hits=4.0)
    cns_recall.build_or_refresh_recall_index(repo, backfill_hebbian=False)
    db_path = cns_recall.recall_index_path(repo)
    assert _fetch_rows(db_path, "edge_reinforcement_public") == []

    now_ep = time.time()
    con = sqlite3.connect(str(db_path))
    con.execute(
        "INSERT OR REPLACE INTO edge_reinforcement_public(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) "
        "VALUES ('card:EPIC_080_BKF/S1-03', 'card:EPIC_080_BKF/S1-01', 'depends_on', 4.0, 1.4023, ?)",
        (now_ep,),
    )
    con.commit()
    con.close()

    # Fast-path refresh (corpus unchanged!) sees missing hebbian_backfill_v -> runs one-time backfill cleanly
    cns_recall.build_or_refresh_recall_index(repo)

    pub_rows = _fetch_rows(db_path, "edge_reinforcement_public")
    by_key = {(s, d, r): (h, ts) for s, d, r, h, ts in pub_rows}
    # Existing live edge preserved untouched (hits == 4.0, NOT clobbered to 1.0 or double-counted to 5.0)
    assert by_key[("card:EPIC_080_BKF/S1-03", "card:EPIC_080_BKF/S1-01", "depends_on")][0] == 4.0
    # Missing historical verified citations seeded at hits == 1.0 with real historical updated_epoch (< now - 30d)
    dec_key = ("card:EPIC_080_BKF/S1-03", "decision:EPIC_080_BKF/D-20261101-01", "decisions")
    spec_key = ("card:EPIC_080_BKF/S1-03", "spec:specs/EPIC_080_BKF/080_001_BKF_SPEC.md", "spec")
    assert dec_key in by_key and by_key[dec_key][0] == 1.0
    assert spec_key in by_key and by_key[spec_key][0] == 1.0
    assert by_key[dec_key][1] < now_ep - 30 * 86400
    # Todo card S1-04, owns_paths, and refutes are NEVER seeded
    assert all("S1-04" not in s for s, _d, _r in by_key)
    assert all(r not in ("owns_paths", "refutes", "contradicts") for _s, _d, r in by_key)

    # Second explicit backfill is 100% idempotent (0 new rows, existing rows skipped)
    bf2 = cns_recall.backfill_verified_card_citations(repo, refresh=False)
    assert bf2["ok"] is True
    assert bf2["total_edges_seeded"] == 0
    assert bf2["edges_skipped_existing"] == 3
    assert _fetch_rows(db_path, "edge_reinforcement_public") == pub_rows


def test_backfill_priv06_sidecar_isolation_and_cli_backfill_flag(tmp_path: Path) -> None:
    """Private/sidecar-narrowed done cards never leak into edge_reinforcement_public;
    --exclude-private seeds public only; CLI `cns recall --backfill-hebbian --json` works cleanly."""
    repo = tmp_path / "priv_backfill_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    pub_ep = _make_epic(repo, "specs/EPIC_081_PUB")
    priv_ep = _make_epic(repo, "specs/EPIC_082_PRV", private=True)

    _make_card(pub_ep, "S1-01", title="Public Base", body="base", status="done")
    _make_card(pub_ep, "S1-02", title="Public Child", body="child", status="done", depends_on=["S1-01"])
    _make_card(pub_ep, "S1-03", title="Sidecar Flipped", body="sidecar", status="done", depends_on=["S1-01"])
    _make_card(
        priv_ep,
        "S1-01",
        title="Private Epic Child",
        body="private citing public",
        status="done",
        depends_on=["EPIC_081_PUB/S1-01"],
    )

    # Narrow S1-03 to local_private via sidecar before backfill
    _write_file(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"scopes": {"specs/EPIC_081_PUB/_cns/work/S1-03.md": "local_private"}}),
    )

    # CLI with --exclude-private seeds ONLY public S1-02 -> S1-01 (zero private rows)
    p_pub = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "recall",
            "--repo",
            str(repo),
            "--backfill-hebbian",
            "--exclude-private",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    res_pub = json.loads(p_pub.stdout)
    assert res_pub["ok"] is True
    assert res_pub["public_edges_seeded"] == 1
    assert res_pub["private_edges_seeded"] == 0
    db_path = cns_recall.recall_index_path(repo)
    pub_rows = _fetch_rows(db_path, "edge_reinforcement_public")
    assert [(s, d, r) for s, d, r, _h, _t in pub_rows] == [
        ("card:EPIC_081_PUB/S1-02", "card:EPIC_081_PUB/S1-01", "depends_on")
    ]
    assert _fetch_rows(db_path, "edge_reinforcement_private") == []

    # Full local CLI backfill seeds private S1-03 (sidecar) + EPIC_082_PRV/S1-01 strictly to private table
    p_all = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "recall",
            "--repo",
            str(repo),
            "--backfill-hebbian",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    res_all = json.loads(p_all.stdout)
    assert res_all["ok"] is True
    assert res_all["public_edges_seeded"] == 0
    assert res_all["private_edges_seeded"] == 2
    assert res_all["edges_skipped_existing"] == 1
    priv_keys = {(s, d, r) for s, d, r, _h, _t in _fetch_rows(db_path, "edge_reinforcement_private")}
    assert priv_keys == {
        ("card:EPIC_081_PUB/S1-03", "card:EPIC_081_PUB/S1-01", "depends_on"),
        ("card:EPIC_082_PRV/S1-01", "card:EPIC_081_PUB/S1-01", "depends_on"),
    }
    # Public table STILL contains zero private/sidecar edges
    assert len(_fetch_rows(db_path, "edge_reinforcement_public")) == 1

    # Corrupt sidecar JSON fails closed with zero writes
    _write_file(repo / ".cns-local" / "storage_scopes_default.json", "{bad json")
    res_corrupt = cns_recall.backfill_verified_card_citations(repo, refresh=False)
    assert res_corrupt["total_edges_seeded"] == 0


def test_backfill_sharded_mode_isolates_tenant_shards_with_zero_lower_shard_mutations(tmp_path: Path) -> None:
    """Explicit sharded backfill writes tenant:alpha done-card citations strictly to tenant:alpha shard
    with zero lower-shard mutations and idempotency on repeat runs."""
    store = cns_recall_shards.InMemoryOpaqueShardStore()
    lattice = cns_storage.ScopeLattice(extra_edges=(("public", "tenant:alpha"),))
    provider = cns_recall_shards.SqliteRecallShardProvider(
        opaque_store=store,
        allow_plaintext_disk_index=False,
        default_mode="opaque",
        lattice=lattice,
        unlocked_scopes=("public", "tenant:alpha"),
    )
    pub_conn = provider.open_shard("public")
    pub_conn.execute(
        "INSERT INTO docs(doc_id, kind, epic_id, card_id, status, visibility, is_private, scope_id, updated_epoch, title, body) "
        "VALUES ('card:E/P1', 'card', 'E', 'P1', 'done', 'public', 0, 'public', 1700000000.0, 'Pub', 'pub')"
    )
    pub_conn.commit()
    provider.flush("public")

    alpha_conn = provider.open_shard("tenant:alpha")
    alpha_conn.execute(
        "INSERT INTO docs(doc_id, kind, epic_id, card_id, status, visibility, is_private, scope_id, updated_epoch, title, body) "
        "VALUES ('card:E/A1', 'card', 'E', 'A1', 'done', 'public', 1, 'tenant:alpha', 1700000000.0, 'Alpha', 'alpha')"
    )
    alpha_conn.execute(
        "INSERT INTO shard_edges(src_id, dst_id, rel, weight, target_scope) "
        "VALUES ('card:E/A1', 'card:E/P1', 'depends_on', 0.85, 'public')"
    )
    alpha_conn.commit()
    provider.flush("tenant:alpha")

    viewer = cns_storage.ViewerContext.create("tester", visible=frozenset({"public", "tenant:alpha"}))
    r1 = cns_recall.backfill_verified_card_citations(
        tmp_path,
        viewer=viewer,
        shard_provider=provider,
        lattice=lattice,
        now_epoch=1700001000.0,
    )
    assert r1["ok"] is True
    assert r1["sharded_edges_seeded"] == 1
    assert pub_conn.execute("SELECT COUNT(*) FROM edge_reinforcement").fetchone()[0] == 0
    assert alpha_conn.execute("SELECT COUNT(*) FROM edge_reinforcement").fetchone()[0] == 1

    # Repeat sharded backfill is idempotent (0 new edges seeded, 1 existing skipped)
    r2 = cns_recall.backfill_verified_card_citations(
        tmp_path,
        viewer=viewer,
        shard_provider=provider,
        lattice=lattice,
        now_epoch=1700002000.0,
    )
    assert r2["sharded_edges_seeded"] == 0
    assert r2["edges_skipped_existing"] == 1

    # Sharded cap_includes_existing: adding a 2nd edge and running with max_edges_per_card=1
    # respects the pre-existing 1st edge inside the cap instead of writing past eff_cap
    alpha_conn.execute(
        "INSERT INTO docs(doc_id, kind, epic_id, card_id, status, visibility, is_private, scope_id, updated_epoch, title, body) "
        "VALUES ('card:E/P2', 'card', 'E', 'P2', 'done', 'public', 0, 'public', 1700000000.0, 'Pub2', 'pub2')"
    )
    alpha_conn.execute(
        "INSERT INTO shard_edges(src_id, dst_id, rel, weight, target_scope) "
        "VALUES ('card:E/A1', 'card:E/P2', 'depends_on', 0.85, 'public')"
    )
    alpha_conn.commit()
    provider.flush("tenant:alpha")
    r3 = cns_recall.backfill_verified_card_citations(
        tmp_path,
        viewer=viewer,
        shard_provider=provider,
        lattice=lattice,
        max_edges_per_card=1,
        now_epoch=1700003000.0,
    )
    assert r3["sharded_edges_seeded"] == 0
    assert r3["edges_skipped_existing"] == 1
    assert alpha_conn.execute("SELECT COUNT(*) FROM edge_reinforcement").fetchone()[0] == 1


def _get_backfill_marker(db_path: Path) -> str | None:
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT value FROM recall_meta WHERE key = 'hebbian_backfill_v'"
        ).fetchone()
        return None if row is None else str(row[0])
    finally:
        conn.close()


def test_p1_non_binary_multiscope_skips_monolithic_auto_backfill_and_marker(tmp_path: Path) -> None:
    """P1-1: repos with repo_private + local_private (non-binary scopes) must NEVER run
    monolithic auto-backfill or stamp hebbian_backfill_v during build_or_refresh_recall_index."""
    repo = tmp_path / "repo_multiscope"
    repo.mkdir()
    ep_pub = _make_epic(repo, "specs/EPIC_090_PUB")
    _make_card(ep_pub, "S1-01", title="Base", body="base", status="done")
    _make_card(
        ep_pub,
        "S1-02",
        title="Repo Private Card",
        body="repo private work",
        status="done",
        visibility="repo_private",
        scope_id="repo_private",
        depends_on=["S1-01"],
    )
    _make_card(
        ep_pub,
        "S1-03",
        title="Local Private Card",
        body="local private work",
        status="done",
        visibility="local_private",
        scope_id="local_private",
        depends_on=["S1-01"],
    )

    cns_recall.build_or_refresh_recall_index(repo, force=True, backfill_hebbian=True)
    db_path = cns_recall.recall_index_path(repo)
    assert _fetch_rows(db_path, "edge_reinforcement_public") == []
    assert _fetch_rows(db_path, "edge_reinforcement_private") == []
    assert _get_backfill_marker(db_path) is None

    # Fast-path unchanged-corpus refresh also skips monolithic backfill and marker
    cns_recall.build_or_refresh_recall_index(repo, force=False, backfill_hebbian=True)
    assert _fetch_rows(db_path, "edge_reinforcement_public") == []
    assert _fetch_rows(db_path, "edge_reinforcement_private") == []
    assert _get_backfill_marker(db_path) is None


def test_p1_release_prerefresh_does_not_double_count_on_pre_v276_db(tmp_path: Path) -> None:
    """P1-2: reinforce_verified_card_citations pre-refresh must NOT run auto-backfill and
    double-count a newly released done card to hits=2.0 on a pre-v2.7.6 DB."""
    repo = tmp_path / "repo_nodouble"
    repo.mkdir()
    ep = _make_epic(repo, "specs/EPIC_091_NODBL")
    _make_card(ep, "S1-01", title="Base", body="base", status="done")
    # Build a pre-v2.7.6 style index without hebbian_backfill_v
    cns_recall.build_or_refresh_recall_index(repo, force=True, backfill_hebbian=False)
    db_path = cns_recall.recall_index_path(repo)
    assert _get_backfill_marker(db_path) is None

    # Add a brand-new completed card citing S1-01 (triggers pre-refresh inside reinforce_verified_card_citations)
    _make_card(
        ep,
        "S1-02",
        title="New Done Card",
        body="newly finished card",
        status="done",
        depends_on=["S1-01"],
    )
    res = cns_recall.reinforce_verified_card_citations(
        repo,
        card_id="S1-02",
        epic_id="EPIC_091_NODBL",
        expected_has_citations=True,
    )
    assert res["ok"] is True
    assert res["hebbian_edges_reinforced"] == 1
    pub_rows = _fetch_rows(db_path, "edge_reinforcement_public")
    assert len(pub_rows) == 1
    assert pub_rows[0][3] == pytest.approx(1.0)


def test_p1_read_only_and_exclude_private_callers_never_mutate_hebbian_tables(tmp_path: Path) -> None:
    """P1-3 & P2-3: query_recall(reinforce=False), query_recall(exclude_private=True),
    export_recall_graph(exclude_private=True, refresh=True), and is_static_export=True
    must never mutate edge_reinforcement_private (or any table when reinforce=False)."""
    repo = tmp_path / "repo_nomutate"
    repo.mkdir()
    ep_pub = _make_epic(repo, "specs/EPIC_092_PUB")
    _make_card(ep_pub, "S1-01", title="Alpha token", body="alpha token base", status="done")
    _make_card(
        ep_pub,
        "S1-02",
        title="Alpha follower",
        body="alpha token work",
        status="done",
        depends_on=["S1-01"],
    )
    ep_priv = _make_epic(repo, ".cns-local/private/EPIC_093_PRV", private=True)
    _make_card(
        ep_priv,
        "S1-01",
        title="Secret alpha",
        body="secret alpha token",
        status="done",
        visibility="private",
        depends_on=["S1-01"],
    )

    cns_recall.build_or_refresh_recall_index(repo, force=True, backfill_hebbian=False)
    db_path = cns_recall.recall_index_path(repo)

    # 1. query_recall(reinforce=False, refresh=True) mutates NEITHER table
    cns_recall.query_recall(repo, "alpha token", reinforce=False, refresh=True)
    assert _fetch_rows(db_path, "edge_reinforcement_public") == []
    assert _fetch_rows(db_path, "edge_reinforcement_private") == []

    # 2. query_recall(exclude_private=True, refresh=True) never mutates private table
    cns_recall.query_recall(repo, "alpha token", exclude_private=True, reinforce=True, refresh=True)
    assert _fetch_rows(db_path, "edge_reinforcement_private") == []

    # 3. export_recall_graph(exclude_private=True, refresh=True) never mutates private table
    cns_recall.export_recall_graph(repo, exclude_private=True, refresh=True)
    assert _fetch_rows(db_path, "edge_reinforcement_private") == []

    # 4. backfill_verified_card_citations(is_static_export=True) is a strict no-op
    res_static = cns_recall.backfill_verified_card_citations(repo, is_static_export=True, refresh=False)
    assert res_static["total_edges_seeded"] == 0
    assert _fetch_rows(db_path, "edge_reinforcement_private") == []


def test_p1_partial_or_capped_backfill_does_not_stamp_marker_and_readonly_db_fails_closed(tmp_path: Path) -> None:
    """P1-4 & P2-3: partial scope (--scopes local_private) and capped (max_edges_per_card=1)
    runs must NOT stamp hebbian_backfill_v; read-only DBs fail closed without crashing."""
    repo = tmp_path / "repo_partial"
    repo.mkdir()
    ep_pub = _make_epic(repo, "specs/EPIC_094_PUB")
    _make_card(ep_pub, "S1-01", title="Base A", body="base a", status="done")
    _make_card(ep_pub, "S1-02", title="Base B", body="base b", status="done")
    _make_card(
        ep_pub,
        "S1-03",
        title="Follower",
        body="depends on both",
        status="done",
        depends_on=["S1-01", "S1-02"],
    )
    ep_priv = _make_epic(repo, ".cns-local/private/EPIC_095_PRV", private=True)
    _make_card(
        ep_priv,
        "S1-01",
        title="Priv A",
        body="priv a",
        status="done",
        visibility="private",
        depends_on=["S1-01"],
    )

    cns_recall.build_or_refresh_recall_index(repo, force=True, backfill_hebbian=False)
    db_path = cns_recall.recall_index_path(repo)

    # Partial scope backfill: local_private only -> does NOT stamp marker
    r_priv_only = cns_recall.backfill_verified_card_citations(
        repo, scopes=["local_private"], refresh=False
    )
    assert r_priv_only["public_edges_seeded"] == 0
    assert _get_backfill_marker(db_path) is None

    # Capped backfill (max_edges_per_card=1) -> seeds only 1 public edge and does NOT stamp marker
    r_cap = cns_recall.backfill_verified_card_citations(
        repo, max_edges_per_card=1, refresh=False
    )
    assert r_cap["public_edges_seeded"] == 1
    assert _get_backfill_marker(db_path) is None

    # Full backfill now seeds the 2nd public edge and DOES stamp marker
    r_full = cns_recall.backfill_verified_card_citations(repo, refresh=False)
    assert r_full["public_edges_seeded"] == 1
    assert r_full["edges_skipped_existing"] >= 1
    assert _get_backfill_marker(db_path) == cns_recall.HEBBIAN_BACKFILL_MARKER

    # Read-only DB fails closed cleanly without raising
    db_path.chmod(0o444)
    try:
        r_ro = cns_recall.backfill_verified_card_citations(repo, refresh=False)
        assert r_ro["ok"] is True
        assert r_ro["total_edges_seeded"] == 0
    finally:
        db_path.chmod(0o600)


def test_readme_quick_start_and_cns_new_stage_auto_inference_e2e(tmp_path: Path) -> None:
    """Stranger E2E: literal README Quick Start sequence succeeds end-to-end, and cns new
    auto-infers --stage from dash-prefixed IDs (e.g. S2-01 -> S2) while rejecting non-dash IDs."""
    repo = tmp_path / "quickstart_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    _write_file(repo / "src" / "auth.py", "def login():\n    return True\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo, check=True)

    epic_py = str(FRAMEWORK / "epic.py")

    def _run_cns(*cmd: str, expect_ok: bool = True) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            [sys.executable, epic_py, *cmd],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        if expect_ok:
            assert proc.returncode == 0, f"cmd={cmd} rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
        return proc

    # 1. Literal README Quick Start: init -> init-epic -> new (with --stage S1) -> claim -> verify -> release
    _run_cns("init", "--repo", ".", "--yes")
    _run_cns("init-epic", "--epic", "specs/EPIC_001_APP", "--id", "EPIC_001_APP", "--title", "Core App")
    _run_cns("new", "S1-01", "--epic", "specs/EPIC_001_APP", "--stage", "S1", "--title", "Implement auth")
    _run_cns("claim", "S1-01", "--agent", "agent-1", "--epic", "specs/EPIC_001_APP", "--owns-paths", "src/auth.py")
    _run_cns("verify", "S1-01", "--epic", "specs/EPIC_001_APP", "--", sys.executable, "-c", "print('ok')")
    _run_cns(
        "release",
        "S1-01",
        "--agent",
        "agent-1",
        "--status",
        "done",
        "--note",
        "Verified tests",
        "--epic",
        "specs/EPIC_001_APP",
    )

    card_s1 = (repo / "specs" / "EPIC_001_APP" / "_cns" / "work" / "S1-01.md").read_text(encoding="utf-8")
    assert "status: done" in card_s1
    assert "stage: S1" in card_s1

    # 2. Omitting --stage with a dash-prefixed card ID auto-infers stage from prefix (S2-01 -> S2)
    _run_cns("new", "S2-01", "--epic", "specs/EPIC_001_APP", "--title", "Auto stage card")
    card_s2 = (repo / "specs" / "EPIC_001_APP" / "_cns" / "work" / "S2-01.md").read_text(encoding="utf-8")
    assert "stage: S2" in card_s2

    # 3. Omitting --stage with a non-dash card ID still fails loudly with a clear error
    bad = _run_cns("new", "FOOBAR", "--epic", "specs/EPIC_001_APP", "--title", "Missing stage", expect_ok=False)
    assert bad.returncode != 0
    assert "--stage is required" in (bad.stderr + bad.stdout)

