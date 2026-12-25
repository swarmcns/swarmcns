"""Tests for SwarmCNS v2.7.5 direct verified citation reinforcement on release and opt-in claim recall."""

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
import cns_mcp  # noqa: E402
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


def _make_epic(repo_root: Path, rel_epic: str = "specs/EPIC_001_CIT", *, private: bool = False) -> Path:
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
    updated: str = "2026-12-25",
    visibility: str | None = None,
    scope_id: str | None = None,
    depends_on: list[str] | None = None,
    supports: list[str] | None = None,
    governs: list[str] | None = None,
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
    if supports:
        meta["supports"] = supports
    if governs:
        meta["governs"] = governs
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


def _fetch_hebbian_rows(db_path: Path, table: str) -> list[tuple[str, str, str, float]]:
    con = sqlite3.connect(str(db_path))
    try:
        return [
            (str(r[0]), str(r[1]), str(r[2]), float(r[3]))
            for r in con.execute(
                f"SELECT src_id, dst_id, rel, hits FROM {table} ORDER BY src_id, dst_id, rel"
            ).fetchall()
        ]
    finally:
        con.close()


def test_release_done_directly_reinforces_verified_citations_without_prior_recall(tmp_path: Path) -> None:
    """Completing a card via release_card(status='done') directly reinforces its decisions/spec/depends_on
    structural edges even without any prior 15-minute recall exposure, while excluding owns_paths & refutes."""
    repo = tmp_path / "direct_citation_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    ep = _make_epic(repo, "specs/EPIC_070_CIT")
    _write_file(
        ep / "_cns" / "DECISIONS.md",
        "# Decisions\n\n## D-20261225-01 — Citation Architecture\n"
        "- **status:** adopted\n- **date:** 2026-12-25\n- **decision:** Direct citation boost.\n",
    )
    _write_file(
        ep / "070_001_CIT_SPEC.md",
        "# 070_001_CIT_SPEC — Citation Spec\n\nDetailed architecture.\n",
    )
    _make_card(ep, "S1-01", title="Foundation Card", body="Base foundation", owns_paths=["src/core.py"])
    _make_card(ep, "S1-02", title="Code Overlap Neighbor", body="Shares core.py", owns_paths=["src/core.py"])
    _make_card(ep, "S1-03", title="Refuted Card", body="Disputed hypothesis")
    _make_card(
        ep,
        "S1-04",
        title="Completed Feature",
        body="Implements citation flow",
        status="in_progress",
        depends_on=["S1-01"],
        decisions=["D-20261225-01"],
        spec=["specs/EPIC_070_CIT/070_001_CIT_SPEC.md"],
        owns_paths=["src/core.py"],
        refutes=["S1-03"],
    )

    # Build recall index WITHOUT running any recall query (0 exposures recorded)
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = cns_recall.recall_index_path(repo)
    assert _fetch_hebbian_rows(db_path, "edge_reinforcement_public") == []

    # Release S1-04 as done -> directly reinforces depends_on, decisions, spec (NOT owns_paths or refutes!)
    ep_obj = epic_mod.Epic(ep)
    epic_mod.release_card(ep_obj, "S1-04", agent="owner", status="done", note="verified", skip_skeptic=True)

    pub_rows = _fetch_hebbian_rows(db_path, "edge_reinforcement_public")
    pub_keys = {(s, d, r) for s, d, r, _h in pub_rows}
    assert ("card:EPIC_070_CIT/S1-04", "card:EPIC_070_CIT/S1-01", "depends_on") in pub_keys
    assert ("card:EPIC_070_CIT/S1-04", "decision:EPIC_070_CIT/D-20261225-01", "decisions") in pub_keys
    assert ("card:EPIC_070_CIT/S1-04", "spec:specs/EPIC_070_CIT/070_001_CIT_SPEC.md", "spec") in pub_keys
    assert all(r not in ("owns_paths", "refutes", "contradicts") for _s, _d, r, _h in pub_rows)
    assert all(h == 1.0 for _s, _d, _r, h in pub_rows)

    # Re-releasing already-done card does NOT double-reinforce (status transition guard + cooldown)
    epic_mod.release_card(ep_obj, "S1-04", agent="owner", status="done", note="repeat", skip_skeptic=True)
    pub_rows_after = _fetch_hebbian_rows(db_path, "edge_reinforcement_public")
    assert pub_rows_after == pub_rows


def test_release_done_no_double_count_when_recall_exposure_also_present(tmp_path: Path) -> None:
    """When a prior recall exposure AND direct citations both match on the same release,
    each edge receives exactly 1.0 hit (zero double-counting)."""
    repo = tmp_path / "no_double_count_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    ep = _make_epic(repo, "specs/EPIC_071_NDB")
    _make_card(ep, "S1-01", title="Root Anchor", body="nodbl_anchor_token root")
    _make_card(ep, "S1-02", title="Child Feature", body="implements child", status="in_progress", depends_on=["S1-01"])

    res = cns_recall.query_recall(repo, "nodbl_anchor_token", graph_weight=0.0, reinforce=True)
    assert res["meta"]["hebbian_neighbor_exposures_recorded"] == 1
    db_path = cns_recall.recall_index_path(repo)

    epic_mod.release_card(epic_mod.Epic(ep), "S1-02", agent="owner", status="done", note="done", skip_skeptic=True)
    pub_rows = _fetch_hebbian_rows(db_path, "edge_reinforcement_public")
    assert pub_rows == [("card:EPIC_071_NDB/S1-02", "card:EPIC_071_NDB/S1-01", "depends_on", 1.0)]


def test_direct_citation_priv06_isolation_and_readonly_and_cap(tmp_path: Path) -> None:
    """Private card/epic completions write strictly to edge_reinforcement_private (zero public writes),
    read-only DB degrades safely, and max_edges caps fan-out."""
    repo = tmp_path / "priv06_direct_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    pub_ep = _make_epic(repo, "specs/EPIC_072_PUB")
    priv_ep = _make_epic(repo, "specs/EPIC_073_PRV", private=True)

    _make_card(pub_ep, "S1-01", title="Public Base", body="public foundation")
    _make_card(
        priv_ep,
        "S1-01",
        title="Private Feature",
        body="private implementation citing public base",
        status="in_progress",
        depends_on=["EPIC_072_PUB/S1-01"],
    )
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = cns_recall.recall_index_path(repo)

    # Releasing card in private epic writes strictly to private table, zero public mutation
    epic_mod.release_card(epic_mod.Epic(priv_ep), "S1-01", agent="owner", status="done", note="shipped", skip_skeptic=True)
    assert _fetch_hebbian_rows(db_path, "edge_reinforcement_public") == []
    priv_rows = _fetch_hebbian_rows(db_path, "edge_reinforcement_private")
    assert priv_rows == [("card:EPIC_073_PRV/S1-01", "card:EPIC_072_PUB/S1-01", "depends_on", 1.0)]

    # Static export & exclude_private with caller_is_private=True fail closed
    t0 = time.time() + 3600.0
    st_res = cns_recall.reinforce_verified_card_citations(
        repo,
        epic_id="EPIC_073_PRV",
        card_id="S1-01",
        is_static_export=True,
        now_epoch=t0,
    )
    assert st_res["hebbian_edges_reinforced"] == 0

    # Read-only DB degrades cleanly to 0 writes
    db_path.chmod(0o444)
    try:
        ro_res = cns_recall.reinforce_verified_card_citations(
            repo,
            epic_id="EPIC_073_PRV",
            card_id="S1-01",
            exclude_private=False,
            caller_is_private=True,
            now_epoch=t0,
        )
        assert ro_res["hebbian_edges_reinforced"] == 0
    finally:
        db_path.chmod(0o600)

    # Anti-echo-chamber cap: max_edges bounds per-release fan-out
    for i in range(1, 6):
        _make_card(pub_ep, f"S2-{i:02d}", title=f"Dep {i}", body=f"dep {i}")
    _make_card(
        pub_ep,
        "S2-99",
        title="High Fanout Card",
        body="depends on many",
        depends_on=[f"S2-{i:02d}" for i in range(1, 6)],
    )
    cns_recall.build_or_refresh_recall_index(repo)
    cap_res = cns_recall.reinforce_verified_card_citations(
        repo,
        epic_id="EPIC_072_PUB",
        card_id="S2-99",
        exclude_private=True,
        max_edges=2,
        now_epoch=t0,
    )
    assert cap_res["hebbian_edges_reinforced"] == 2
    assert len(cap_res["reinforced_edges"]) == 2


def test_direct_citation_refreshes_newly_added_card_when_index_exists(tmp_path: Path) -> None:
    """If recall_index.sqlite already exists and a brand-new card is released before the next recall query,
    reinforce_verified_card_citations incrementally refreshes the index and reinforces its citations."""
    repo = tmp_path / "new_card_refresh_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    ep = _make_epic(repo, "specs/EPIC_074_REF")
    _make_card(ep, "S1-01", title="Original Card", body="initial card")
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = cns_recall.recall_index_path(repo)

    # Create S1-02 AFTER index was built
    _make_card(ep, "S1-02", title="New Card", body="new card citing S1-01", status="in_progress", depends_on=["S1-01"])
    epic_mod.release_card(epic_mod.Epic(ep), "S1-02", agent="owner", status="done", note="shipped", skip_skeptic=True)

    pub_rows = _fetch_hebbian_rows(db_path, "edge_reinforcement_public")
    assert pub_rows == [("card:EPIC_074_REF/S1-02", "card:EPIC_074_REF/S1-01", "depends_on", 1.0)]


def test_sharded_verified_citations_lower_shard_immutability_and_incomparable_deny(tmp_path: Path) -> None:
    """Sharded direct citation reinforcement writes strictly into LUB target shard with zero lower-shard mutations,
    and denies incomparable scopes cleanly."""
    store = cns_recall_shards.InMemoryOpaqueShardStore()
    lattice = cns_storage.ScopeLattice(
        extra_edges=(("public", "tenant:alpha"), ("public", "tenant:beta")),
    )
    provider = cns_recall_shards.SqliteRecallShardProvider(
        opaque_store=store,
        allow_plaintext_disk_index=False,
        default_mode="opaque",
        lattice=lattice,
        unlocked_scopes=("public", "tenant:alpha", "tenant:beta", "local_private"),
    )
    # Seed public doc + tenant:alpha card citing public doc
    pub_conn = provider.open_shard("public")
    pub_conn.execute(
        "INSERT INTO docs(doc_id, kind, epic_id, card_id, status, visibility, is_private, scope_id, title, body) "
        "VALUES ('card:E/P1', 'card', 'E', 'P1', 'done', 'public', 0, 'public', 'Pub', 'pub')"
    )
    pub_conn.commit()
    provider.flush("public")

    alpha_conn = provider.open_shard("tenant:alpha")
    alpha_conn.execute(
        "INSERT INTO docs(doc_id, kind, epic_id, card_id, status, visibility, is_private, scope_id, title, body) "
        "VALUES ('card:E/A1', 'card', 'E', 'A1', 'done', 'tenant:alpha', 1, 'tenant:alpha', 'Alpha', 'alpha')"
    )
    alpha_conn.execute(
        "INSERT INTO shard_edges(src_id, dst_id, rel, weight, target_scope) "
        "VALUES ('card:E/A1', 'card:E/P1', 'depends_on', 0.85, 'public')"
    )
    alpha_conn.commit()
    provider.flush("tenant:alpha")

    viewer_alpha = cns_storage.ViewerContext(viewer_id="tester", visible=frozenset({"public", "tenant:alpha"}))
    res = cns_recall_shards.reinforce_sharded_verified_citations(
        provider,
        viewer_alpha,
        source_doc_ids=["card:E/A1"],
        allowed_relations=cns_recall.VERIFIED_CITATION_RELATIONS,
        caller_scope="tenant:alpha",
        now_epoch=1000.0,
        lattice=lattice,
    )
    assert res["ok"] is True
    assert res["target_scope"] == "tenant:alpha"
    assert res["hebbian_edges_reinforced"] == 1
    assert res["lower_shards_mutated"] == 0
    assert pub_conn.execute("SELECT COUNT(*) FROM edge_reinforcement").fetchone()[0] == 0
    assert alpha_conn.execute("SELECT COUNT(*) FROM edge_reinforcement").fetchone()[0] == 1

    # Incomparable caller_scope (tenant:beta) vs edge in tenant:alpha -> deny_cross_scope_incomparable, 0 writes
    viewer_both = cns_storage.ViewerContext(viewer_id="tester", visible=frozenset({"public", "tenant:alpha", "tenant:beta"}))
    deny = cns_recall_shards.reinforce_sharded_verified_citations(
        provider,
        viewer_both,
        source_doc_ids=["card:E/A1"],
        allowed_relations=cns_recall.VERIFIED_CITATION_RELATIONS,
        caller_scope="tenant:beta",
        now_epoch=2500.0,
        lattice=lattice,
    )
    assert deny["ok"] is False
    assert deny["decision"] == cns_recall_shards.HEBBIAN_DENY_INCOMPARABLE
    assert deny["hebbian_edges_reinforced"] == 0
    assert deny["lower_shards_mutated"] == 0


def test_claim_cli_and_mcp_optional_recall_footer_and_config_toggle(tmp_path: Path) -> None:
    """cns claim --recall (and recall.on_claim: true / MCP cns_claim recall=True) surfaces a bounded
    Related Memory footer while default cns claim stays quiet and preserves PRIV-06 boundaries."""
    repo = tmp_path / "claim_recall_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    ep = _make_epic(repo, "specs/EPIC_075_CLM")
    _make_card(ep, "S1-01", title="Quantum Ledger Cache", body="quantum_ledger_cache_token optimization")
    _make_card(
        ep,
        "S1-02",
        title="Secret Quantum Vault",
        body="quantum_ledger_cache_token private_secret_phrase",
        visibility="private",
    )
    _make_card(ep, "S1-03", title="Quantum Ledger Cache Tuning", body="tune quantum_ledger_cache_token", status="todo")
    _make_card(ep, "S1-04", title="Quantum Ledger Cache Audit", body="audit quantum_ledger_cache_token", status="todo")
    _make_card(ep, "S1-05", title="Quantum Ledger Cache MCP", body="mcp quantum_ledger_cache_token", status="todo")
    cns_recall.build_or_refresh_recall_index(repo)

    # 1. Default `cns claim` (no --recall, no config) emits NO Related Memory footer
    p_default = subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), "claim", "S1-03", "--epic", str(ep), "--agent", "w1", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    data_default = json.loads(p_default.stdout)
    assert data_default["ok"] is True
    assert "related_memory" not in data_default

    # 2. `cns claim --recall` emits Related Memory footer with public hit S1-01 and NEVER leaks private S1-02
    p_recall = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "claim",
            "S1-04",
            "--epic",
            str(ep),
            "--agent",
            "w2",
            "--recall",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data_recall = json.loads(p_recall.stdout)
    assert data_recall["ok"] is True
    assert "related_memory" in data_recall
    assert "S1-01" in data_recall["related_memory"]
    assert "S1-02" not in data_recall["related_memory"]
    assert "private_secret_phrase" not in data_recall["related_memory"]

    # 3. MCP `cns_claim(..., recall=True)` surfaces `related_memory` strictly within viewer scope
    srv = cns_mcp.EosMcpServer(repo_root=repo, profile="core")
    mcp_res = cns_mcp._tool_claim(srv, {"epic": "EPIC_075_CLM", "card_id": "S1-05", "agent": "w3", "recall": True})
    assert mcp_res["ok"] is True
    assert "related_memory" in mcp_res
    assert "S1-01" in mcp_res["related_memory"]
    assert "S1-02" not in mcp_res["related_memory"]

    # 4. Repo config `recall.on_claim: true` enables recall by default, and `--no-recall` suppresses it
    _write_file(repo / "cns" / "cns_repo_config.yaml", "recall:\n  on_claim: true\n")
    _make_card(ep, "S1-06", title="Quantum Ledger Cache Config", body="cfg quantum_ledger_cache_token", status="todo")
    _make_card(ep, "S1-07", title="Quantum Ledger Cache Override", body="ovr quantum_ledger_cache_token", status="todo")
    p_cfg = subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), "claim", "S1-06", "--epic", str(ep), "--agent", "w4", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "related_memory" in json.loads(p_cfg.stdout)

    p_no = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "claim",
            "S1-07",
            "--epic",
            str(ep),
            "--agent",
            "w5",
            "--no-recall",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "related_memory" not in json.loads(p_no.stdout)


def test_retroactive_sidecar_flip_and_corrupt_sidecar_fail_closed(tmp_path: Path) -> None:
    """P1-1 regression: retroactive .cns-local/storage_scopes_default.json privacy flip without reindex
    blocks public reinforcement and routes private calls strictly to edge_reinforcement_private;
    malformed sidecar JSON fails closed with zero writes."""
    repo = tmp_path / "sidecar_flip_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    ep = _make_epic(repo, "specs/EPIC_076_SDC")
    _make_card(ep, "S1-01", title="Public Root", body="sidecar root")
    _make_card(ep, "S1-02", title="Flipped By Sidecar", body="was public", depends_on=["S1-01"])
    cns_recall.build_or_refresh_recall_index(repo)
    db_path = cns_recall.recall_index_path(repo)

    # Retroactively narrow S1-02 via .cns-local/storage_scopes_default.json WITHOUT reindexing
    sidecar = repo / ".cns-local" / "storage_scopes_default.json"
    _write_file(
        sidecar,
        json.dumps({"scopes": {"specs/EPIC_076_SDC/_cns/work/S1-02.md": "local_private"}}),
    )

    pub_res = cns_recall.reinforce_verified_card_citations(
        repo,
        epic_id="EPIC_076_SDC",
        card_id="S1-02",
        exclude_private=True,
        now_epoch=1000.0,
    )
    assert pub_res["hebbian_edges_reinforced"] == 0
    assert _fetch_hebbian_rows(db_path, "edge_reinforcement_public") == []

    priv_res = cns_recall.reinforce_verified_card_citations(
        repo,
        epic_id="EPIC_076_SDC",
        card_id="S1-02",
        exclude_private=False,
        now_epoch=1000.0,
    )
    assert priv_res["hebbian_edges_reinforced"] == 1
    assert _fetch_hebbian_rows(db_path, "edge_reinforcement_public") == []
    assert _fetch_hebbian_rows(db_path, "edge_reinforcement_private") == [
        ("card:EPIC_076_SDC/S1-02", "card:EPIC_076_SDC/S1-01", "depends_on", 1.0)
    ]

    # Corrupt sidecar JSON fails closed with zero writes on either table
    _write_file(sidecar, "{corrupt json")
    corrupt_res = cns_recall.reinforce_verified_card_citations(
        repo,
        epic_id="EPIC_076_SDC",
        card_id="S1-02",
        exclude_private=False,
        now_epoch=5000.0,
    )
    assert corrupt_res["hebbian_edges_reinforced"] == 0


def test_mcp_claim_recall_clamps_viewer_to_card_scope_on_tenant_and_repo_private(tmp_path: Path) -> None:
    """P1-2 regression: MCP cns_claim(recall=True) clamps recall_viewer to the claimed card's scope
    so a wider viewer claiming a tenant:alpha or repo_private card never receives incomparable
    tenant:beta or local_private hits in related_memory."""
    repo = tmp_path / "mcp_scope_clamp_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    _write_file(
        repo / "cns" / "cns_repo_config.yaml",
        "privacy:\n  repo_posture: private_team\n",
    )
    ep = _make_epic(repo, "specs/EPIC_077_MSC")
    _make_card(ep, "S1-01", title="Nebula Router", body="nebula_router_scope_tok public")
    _make_card(
        ep,
        "S1-02",
        title="Nebula Router",
        body="nebula_router_scope_tok repo_priv_ref",
        visibility="repo_private",
    )
    _make_card(
        ep,
        "S1-03",
        title="Nebula Router",
        body="nebula_router_scope_tok local_secret_leak",
        visibility="local_private",
    )
    _make_card(
        ep,
        "S1-04",
        title="Nebula Router",
        body="nebula_router_scope_tok work",
        visibility="repo_private",
        status="todo",
    )
    _make_card(
        ep,
        "S1-05",
        title="Nebula Router",
        body="nebula_router_scope_tok alpha_ref",
        visibility="public",
        scope_id="tenant:alpha",
    )
    _make_card(
        ep,
        "S1-06",
        title="Nebula Router",
        body="nebula_router_scope_tok beta_secret_leak",
        visibility="public",
        scope_id="tenant:beta",
    )
    _make_card(
        ep,
        "S1-07",
        title="Nebula Router",
        body="nebula_router_scope_tok alpha_work",
        visibility="public",
        scope_id="tenant:alpha",
        status="todo",
    )
    cns_recall.build_or_refresh_recall_index(repo)

    # 1. Wide viewer {public, repo_private, local_private} claiming repo_private S1-04 in private_team posture
    srv_rp = cns_mcp.EosMcpServer(
        repo_root=repo,
        profile="core",
        allowed_scopes=frozenset({"public", "repo_private", "local_private"}),
    )
    res_rp = cns_mcp._tool_claim(srv_rp, {"epic": "EPIC_077_MSC", "card_id": "S1-04", "agent": "w1", "recall": True})
    assert res_rp["ok"] is True
    assert "related_memory" in res_rp
    assert "S1-02" in res_rp["related_memory"]
    assert "S1-03" not in res_rp["related_memory"]
    assert "local_secret_leak" not in res_rp["related_memory"]

    # 2. Wide viewer {public, tenant:alpha, tenant:beta, local_private} claiming tenant:alpha S1-07
    srv_alpha = cns_mcp.EosMcpServer(
        repo_root=repo,
        profile="core",
        allowed_scopes=frozenset({"public", "tenant:alpha", "tenant:beta", "local_private"}),
        viewer=cns_storage.ViewerContext.create(
            "wide_alpha",
            visible=frozenset({"public", "tenant:alpha", "tenant:beta", "local_private"}),
        ),
    )
    res_alpha = cns_mcp._tool_claim(
        srv_alpha,
        {"epic": "EPIC_077_MSC", "card_id": "S1-07", "agent": "w2", "recall": True},
    )
    assert res_alpha["ok"] is True
    assert "related_memory" in res_alpha
    assert "S1-05" in res_alpha["related_memory"]
    assert "S1-06" not in res_alpha["related_memory"]
    assert "beta_secret_leak" not in res_alpha["related_memory"]
    assert "S1-03" not in res_alpha["related_memory"]
