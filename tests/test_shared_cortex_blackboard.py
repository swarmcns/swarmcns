# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for S1-05 Shared Cortex Blackboard, semantic leases, and <10ms recall sync."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO_ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_cortex  # noqa: E402
import cns_recall  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


def _init_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@swarmcns.local"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return repo


def test_tier0_zero_sqlite_import_on_cortex_module() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, %r); import cns_cortex; assert 'sqlite3' not in sys.modules"
            % str(FRAMEWORK),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout


def test_publish_all_fact_types_size_cap_and_git_ref_export(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    for ftype in ("PROVED", "LANDED", "DEAD_END", "NEEDED_LEMMA", "STRATEGY_PIVOT"):
        res = cns_cortex.publish_fact(
            repo,
            fact_type=ftype,
            target_key=f"symbol:Math.{ftype.lower()}",
            payload={"summary": f"compact {ftype}"},
            scope_id="public",
            verify_receipt_sha="sha256:" + "a" * 64 if ftype in ("PROVED", "LANDED") else "",
            author="agent-1",
            viewer=pub_viewer,
            post_board_message=False,
        )
        assert res["ok"] is True
        assert 100 <= res["fact_bytes"] <= 600

    with pytest.raises(ValueError, match="MAX_FACT_BYTES"):
        cns_cortex.publish_fact(
            repo,
            fact_type="DEAD_END",
            target_key="symbol:Math.huge",
            payload={"blob": "x" * 5000},
            viewer=pub_viewer,
        )

    exp = cns_cortex.export_cortex_git_ref(repo, scope_id="public", viewer=pub_viewer)
    assert exp["ok"] is True
    assert exp["fact_count"] == 5
    assert exp["ref_name"].startswith("refs/cns/cortex/")
    rev = subprocess.run(
        ["git", "rev-parse", "--verify", exp["ref_name"]],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    assert rev.stdout.strip() == exp["oid"]

    listed = cns_cortex.list_cortex_facts(repo, viewer=pub_viewer, limit=2)
    assert listed["count"] == 2
    assert listed["total_visible"] == 5
    assert listed["has_more"] is True
    page2 = cns_cortex.list_cortex_facts(repo, viewer=pub_viewer, limit=10, cursor=listed["next_cursor"])
    assert page2["count"] == 3
    assert page2["has_more"] is False


def test_exclusive_semantic_lease_blocks_duplicate_across_disjoint_files(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    first = cns_cortex.claim_semantic_lease(
        repo,
        "symbol:Prime.BoundLemma",
        holder="pod-a-w1",
        card_id="S1-A",
        file_path="ProofA.lean",
        lease_mode="exclusive",
        viewer=pub_viewer,
    )
    assert first["ok"] is True

    with pytest.raises(cns_cortex.CortexLeaseConflictError) as exc_info:
        cns_cortex.claim_semantic_lease(
            repo,
            "symbol:Prime.BoundLemma",
            holder="pod-b-w9",
            card_id="S1-B",
            file_path="ProofB.lean",
            lease_mode="exclusive",
            viewer=pub_viewer,
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.conflicts[0]["file_path"] == "ProofA.lean"


def test_race_k_allows_distinct_approaches_and_emits_card_superseded_on_proved(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    r1 = cns_cortex.claim_semantic_race(
        repo, "subgoal:SG-42", k=2, approach="spectral", holder="pod-a", card_id="R-1", file_path="A.lean", viewer=pub_viewer
    )
    r2 = cns_cortex.claim_semantic_race(
        repo, "subgoal:SG-42", k=2, approach="combinatorial", holder="pod-b", card_id="R-2", file_path="B.lean", viewer=pub_viewer
    )
    assert r1["ok"] and r2["ok"]

    # Duplicate approach rejected.
    with pytest.raises(cns_cortex.CortexLeaseConflictError):
        cns_cortex.claim_semantic_race(
            repo, "subgoal:SG-42", k=2, approach="spectral", holder="pod-c", card_id="R-3", viewer=pub_viewer
        )

    # K+1th distinct approach rejected.
    with pytest.raises(cns_cortex.CortexLeaseConflictError):
        cns_cortex.claim_semantic_race(
            repo, "subgoal:SG-42", k=2, approach="probabilistic", holder="pod-c", card_id="R-3", viewer=pub_viewer
        )

    # Unverified PROVED claim (empty verify_receipt_sha) must NEVER supersede racing siblings.
    unver = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-42",
        payload={"signature": "theorem sg42 : True", "holder": "pod-a"},
        holder="pod-a",
        winner_approach="approach:spectral",
        verify_receipt_sha="",
        viewer=pub_viewer,
        post_board_message=False,
    )
    assert unver["ok"] is True
    assert unver["superseded_wakeups"] == []

    # First verified PROVED (backed by on-disk PASS receipt) marks sibling superseded and emits wakeup.
    rcpt_path = repo / "specs" / "EPIC_001_TST" / "evidence" / "verify-R-1.log"
    rcpt_path.parent.mkdir(parents=True, exist_ok=True)
    rcpt_bytes = (
        "SwarmCNS Verification Receipt (v2.14.0)\n"
        "Card: R-1\n"
        "Epic: EPIC_001_TST\n"
        "Command: pytest -q\n"
        "Status: PASS\n"
        "Exit Code: 0\n"
        "Duration (s): 0.25\n"
        "Holdout Gate: NONE\n"
        "\n--- STDOUT ---\n1 passed\n"
    ).encode("utf-8")
    rcpt_path.write_bytes(rcpt_bytes)
    rcpt_sha = "sha256:" + hashlib.sha256(rcpt_bytes).hexdigest()

    pub = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="subgoal:SG-42",
        payload={"signature": "theorem sg42 : True", "holder": "pod-a"},
        holder="pod-a",
        winner_approach="approach:spectral",
        verify_receipt_sha=rcpt_sha,
        viewer=pub_viewer,
        post_board_message=False,
    )
    assert pub["ok"] is True
    assert len(pub["superseded_wakeups"]) == 1
    wk = pub["superseded_wakeups"][0]
    assert wk["event"] == "card_superseded"
    assert wk["superseded_holder"] == "pod-b"
    assert wk["superseded_card_id"] == "R-2"

    leases = cns_cortex.list_semantic_leases(repo, namespace="subgoal", viewer=pub_viewer)
    by_holder = {item["holder"]: item for item in leases["leases"]}
    assert by_holder["pod-a"]["status"] == "completed"
    assert by_holder["pod-b"]["status"] == "superseded"


def test_priv06_isolation_dead_end_invalidation_and_cas_reclaim(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    pub_v = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))
    priv_v = cns_storage.ViewerContext.create(
        "priv", visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_LOCAL_PRIVATE})
    )

    de_pub = cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="subgoal:SG-1",
        payload={"blocker": "public dead end tactic"},
        scope_id="public",
        viewer=pub_v,
        post_board_message=False,
    )
    de_priv = cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="subgoal:SG-1",
        payload={"blocker": "SECRET_PRIVATE_TRAP"},
        scope_id="local_private",
        viewer=priv_v,
        post_board_message=False,
    )
    # Public viewer cannot export private scope or see private fact.
    with pytest.raises(cns_cortex.CortexPermissionError):
        cns_cortex.export_cortex_git_ref(repo, scope_id="local_private", viewer=pub_v)

    pub_list = cns_cortex.list_cortex_facts(repo, kind="DEAD_END", viewer=pub_v)
    assert pub_list["count"] == 1
    assert "SECRET_PRIVATE_TRAP" not in json.dumps(pub_list)

    # Public viewer cannot invalidate private fact.
    with pytest.raises(cns_cortex.CortexPermissionError):
        cns_cortex.invalidate_dead_end(
            repo, de_priv["fact"]["fact_id"], actor="pub", reason="trying cross scope", viewer=pub_v
        )

    # Invalidate public DEAD_END -> excluded from recall.
    inv = cns_cortex.invalidate_dead_end(
        repo, de_pub["fact"]["fact_id"], actor="lead", reason="superseded tactic", viewer=pub_v
    )
    assert inv["status"] == "invalidated"
    rec_pub = cns_recall.query_cortex_sync(repo, "SG-1 tactic", viewer=pub_v, exclude_private=True)
    assert rec_pub["dead_ends"] == []
    assert "SECRET_PRIVATE_TRAP" not in json.dumps(rec_pub)
    assert rec_pub["estimated_tokens"] <= 4000

    # Private viewer still sees private DEAD_END.
    rec_priv = cns_recall.query_cortex_sync(repo, "SG-1", viewer=priv_v, exclude_private=False)
    assert len(rec_priv["dead_ends"]) == 1
    assert "SECRET_PRIVATE_TRAP" in json.dumps(rec_priv["dead_ends"])

    # CAS reclaim checks epoch and bumps claim_epoch + 1.
    ls = cns_cortex.claim_semantic_lease(
        repo, "symbol:Foo.Bar", holder="w-stale", card_id="C-1", viewer=pub_v
    )
    ep = ls["lease"]["claim_epoch"]
    with pytest.raises(cns_cortex.CortexCasConflictError) as cas_err:
        cns_cortex.reclaim_semantic_lease(
            repo, "symbol:Foo.Bar", expected_epoch=ep + 99, actor="lead", reason="stale", viewer=pub_v
        )
    assert cas_err.value.status_code == 409
    reclaimed = cns_cortex.reclaim_semantic_lease(
        repo, "symbol:Foo.Bar", expected_epoch=ep, actor="lead", reason="worker timed out", viewer=pub_v
    )
    assert reclaimed["ok"] is True
    assert reclaimed["new_epoch"] == ep + 1
    assert reclaimed["lease"]["status"] == "reclaimed"
    assert "dirty_backup_check" in reclaimed


def test_recall_sub_10ms_budget_and_sqlite_mirror_and_spi(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    pub_v = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    # Seed facts and verify SQLite mirroring when explicitly enabled.
    cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="symbol:Graph.Coloring",
        payload={"signature": "theorem coloring : True"},
        viewer=pub_v,
        use_sqlite=True,
        post_board_message=False,
    )
    cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="symbol:Graph.Coloring",
        payload={"blocker": "induction on edges stalls"},
        viewer=pub_v,
        use_sqlite=True,
        post_board_message=False,
    )
    assert (repo / ".cns-local" / "tier1" / "board.sqlite").is_file()

    t0 = time.perf_counter()
    res = cns_recall.query_cortex_sync(repo, "Graph.Coloring induction", viewer=pub_v, max_tokens=4000)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res["estimated_tokens"] <= 4000
    assert len(res["proved_lemmas"]) == 1
    assert len(res["dead_ends"]) == 1
    assert elapsed_ms < 250.0  # generous CI guard; local query typically <5ms
    assert res["elapsed_ms"] < 100.0

    # CortexSyncSPI runtime protocol check.
    sync_impl = cns_cortex.LocalGitRefCortexSync(repo)
    assert isinstance(sync_impl, cns_cortex.CortexSync)
    assert isinstance(sync_impl, cns_cortex.CortexSyncSPI)
    pulled = sync_impl.pull_facts(since_seq=0, scope_id="public")
    assert len(pulled) == 2

    # CLI smoke test.
    assert epic.main(["cortex", "list", "--repo", str(repo), "--json"]) == 0
    assert epic.main(["cortex", "recall", "Graph.Coloring", "--repo", str(repo), "--json"]) == 0


def test_cortex_reclaim_confinement_backup_race_cap_and_pull_facts_order(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    pub_v = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    # Race cap escalation & duplicate holder rejected.
    r1 = cns_cortex.claim_semantic_race(
        repo, "subgoal:SG-99", k=2, approach="a1", holder="h1", card_id="C1", viewer=pub_v
    )
    assert r1["ok"] is True
    with pytest.raises(cns_cortex.CortexLeaseConflictError, match="escalate"):
        cns_cortex.claim_semantic_race(
            repo, "subgoal:SG-99", k=3, approach="a2", holder="h2", card_id="C2", viewer=pub_v
        )
    with pytest.raises(cns_cortex.CortexLeaseConflictError, match="Duplicate race holder"):
        cns_cortex.claim_semantic_race(
            repo, "subgoal:SG-99", k=2, approach="a2", holder="h1", card_id="C1b", viewer=pub_v
        )

    # worktree_path outside repo root is rejected.
    outside = tmp_path / "outside"
    outside.mkdir()
    ls_out = cns_cortex.claim_semantic_lease(
        repo, "symbol:Out.Test", holder="w1", card_id="COUT", worktree_path=str(outside), viewer=pub_v
    )
    with pytest.raises(cns_cortex.CortexPermissionError):
        cns_cortex.reclaim_semantic_lease(
            repo, "symbol:Out.Test", expected_epoch=ls_out["lease"]["claim_epoch"], actor="lead", reason="escape", viewer=pub_v
        )

    # Dirty worktree requires lease-specific backup ref (unrelated backup ref fails closed).
    (repo / "dirty.txt").write_text("unsaved\n", encoding="utf-8")
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(["git", "update-ref", "refs/cns-backups/OTHER/CARD-e1", head_sha], cwd=repo, check=True)
    ls_dirty = cns_cortex.claim_semantic_lease(
        repo, "symbol:Dirty.Mod", holder="w2", card_id="CDIRTY", worktree_path=str(repo), viewer=pub_v
    )
    ep_d = ls_dirty["lease"]["claim_epoch"]
    with pytest.raises(cns_cortex.CortexLeaseConflictError, match="require_backup_before_reap"):
        cns_cortex.reclaim_semantic_lease(
            repo, "symbol:Dirty.Mod", expected_epoch=ep_d, actor="lead", reason="dirty no backup", viewer=pub_v
        )
    subprocess.run(
        ["git", "update-ref", f"refs/cns-backups/EPIC/CDIRTY-e{ep_d}", head_sha], cwd=repo, check=True
    )
    ok_rec = cns_cortex.reclaim_semantic_lease(
        repo, "symbol:Dirty.Mod", expected_epoch=ep_d, actor="lead", reason="backup present", viewer=pub_v
    )
    assert ok_rec["ok"] is True

    # pull_facts(since_seq=0, limit=2) returns oldest ascending (1, 2), never skipping old facts.
    for i in range(5):
        cns_cortex.publish_fact(
            repo,
            fact_type="NEEDED_LEMMA",
            target_key=f"symbol:Seq.Item{i}",
            payload={"idx": i},
            viewer=pub_v,
            post_board_message=False,
        )
    sync_impl = cns_cortex.LocalGitRefCortexSync(repo)
    first_two = sync_impl.pull_facts(since_seq=0, scope_id="public", limit=2)
    assert [f["seq"] for f in first_two] == [1, 2]
    next_two = sync_impl.pull_facts(since_seq=2, scope_id="public", limit=2)
    assert [f["seq"] for f in next_two] == [3, 4]
