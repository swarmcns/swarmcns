# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for S2-01 single-host speculative merge-train, O(log B) bisection, and Tier-2 SPIs."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO_ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_ambient  # noqa: E402
import cns_board  # noqa: E402
import cns_cortex  # noqa: E402
import cns_merge_audit  # noqa: E402
import cns_merge_train  # noqa: E402
import cns_storage_leases  # noqa: E402
import epic  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@swarmcns.local")
    _git(repo, "config", "user.name", "Test")
    (repo / "base.txt").write_text("line1\nline2\n", encoding="utf-8")
    _git(repo, "add", "base.txt")
    _git(repo, "commit", "-m", "initial")
    return repo


def _make_branch(repo: Path, name: str, files: dict[str, str], base: str = "main") -> str:
    _git(repo, "checkout", "-b", name, base)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        _git(repo, "add", rel)
    _git(repo, "commit", "-m", f"commit {name}")
    sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    return sha


def test_clean_batch_lands_atomically_and_scales_adaptive_batch(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    base_sha = _git(repo, "rev-parse", "main")
    for idx in range(4):
        b = f"cns/work/s{idx}/C-{idx}"
        _make_branch(repo, b, {f"mod_{idx}.txt": f"hello {idx}\n"})
        enq = cns_merge_train.enqueue_branch(repo, b, card_id=f"C-{idx}", agent=f"w{idx}")
        assert enq["ok"] is True

    res = cns_merge_train.run_merge_train(repo, target_ref="refs/heads/main", allow_unverified=True)
    assert res["ok"] is True
    assert res["status"] == "landed"
    assert res["landed_count"] == 4
    assert res["bounced_count"] == 0
    assert res["bisect_steps"] == 1
    assert res["next_batch_size"] == 8  # adaptive 4 -> 8
    assert res["old_oid"] == base_sha
    assert res["new_oid"] != base_sha

    # Verify target ref advanced without touching working tree checkout.
    main_sha = _git(repo, "rev-parse", "refs/heads/main")
    assert main_sha == res["new_oid"]
    tree_files = _git(repo, "ls-tree", "--name-only", main_sha).splitlines()
    for idx in range(4):
        assert f"mod_{idx}.txt" in tree_files


def test_conflict_bisects_and_lands_clean_siblings(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _make_branch(repo, "b-clean-1", {"c1.txt": "ok 1\n"})
    _make_branch(repo, "b-conflict-a", {"shared.txt": "version A\n"})
    _make_branch(repo, "b-conflict-b", {"shared.txt": "version B\n"})
    _make_branch(repo, "b-clean-2", {"c2.txt": "ok 2\n"})

    for b in ("b-clean-1", "b-conflict-a", "b-conflict-b", "b-clean-2"):
        cns_merge_train.enqueue_branch(repo, b)

    res = cns_merge_train.run_merge_train(repo, target_ref="refs/heads/main", max_batch_size=4, allow_unverified=True)
    assert res["ok"] is True
    assert res["status"] == "partial"
    landed = {x["branch"] for x in res["landed"]}
    bounced = {x["branch"]: x for x in res["bounced"]}
    assert {"b-clean-1", "b-clean-2", "b-conflict-a"}.issubset(landed)
    assert "b-conflict-b" in bounced
    assert bounced["b-conflict-b"]["reason"] == "merge_conflict"
    assert "shared.txt" in bounced["b-conflict-b"]["conflicted_paths"]
    assert res["bisect_steps"] > 1


def test_verify_failure_bisects_exact_poisoned_branch_in_log_steps(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    branches = [f"br-{i}" for i in range(8)]
    for i, b in enumerate(branches):
        content = "POISON\n" if i == 5 else f"good-{i}\n"
        _make_branch(repo, b, {f"f{i}.txt": content})
        cns_merge_train.enqueue_branch(repo, b)

    def _verify(_root: Path, tree_oid: str, _entries: list[dict]) -> tuple[bool, str]:
        p = subprocess.run(
            ["git", "show", f"{tree_oid}:f5.txt"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
        if p.returncode == 0 and "POISON" in p.stdout:
            return False, "poisoned f5.txt detected"
        return True, ""

    res = cns_merge_train.run_merge_train(
        repo,
        target_ref="refs/heads/main",
        verify_tree_fn=_verify,
        max_batch_size=8,
        allow_unverified=True,
    )
    assert res["ok"] is True
    assert res["status"] == "partial"
    landed = {x["branch"] for x in res["landed"]}
    bounced = [x["branch"] for x in res["bounced"]]
    assert bounced == ["br-5"]
    assert len(landed) == 7
    assert res["bounced"][0]["reason"] == "verify_failed"
    assert res["bisect_steps"] <= 7  # O(log B) tree walk


def test_outside_conflict_merge_commit_rejected(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _make_branch(repo, "side-a", {"a.txt": "alpha\n"})
    _make_branch(repo, "side-b", {"b.txt": "beta\n"})
    _git(repo, "checkout", "-b", "evil-merge", "side-a")
    _git(repo, "merge", "--no-commit", "--no-ff", "side-b")
    # Sneak an edit to base.txt outside any conflict!
    (repo / "base.txt").write_text("line1\nevil_edit\n", encoding="utf-8")
    _git(repo, "add", "base.txt")
    _git(repo, "commit", "-m", "evil merge commit")
    _git(repo, "checkout", "main")

    cns_merge_train.enqueue_branch(repo, "evil-merge")
    res = cns_merge_train.run_merge_train(
        repo, target_ref="refs/heads/main", audit_outside_conflict=True, allow_unverified=True
    )
    assert res["ok"] is True
    assert res["landed_count"] == 0
    assert res["bounced_count"] == 1
    assert res["bounced"][0]["reason"] == "outside_conflict"
    assert "base.txt" in res["bounced"][0]["outside_conflict_paths"]


def test_control_merge_train_cas_and_actions(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _make_branch(repo, "b1", {"one.txt": "1\n"})
    enq = cns_merge_train.enqueue_branch(repo, "b1")
    ep = enq["epoch"]

    with pytest.raises(cns_merge_train.MergeTrainCasError) as cas_err:
        cns_merge_train.control_merge_train(
            repo, action="pause", expected_epoch=ep + 5, actor="op", reason="wrong epoch"
        )
    assert cas_err.value.status_code == 409

    paused = cns_merge_train.control_merge_train(
        repo, action="pause", expected_epoch=ep, actor="op", reason="maintenance"
    )
    assert paused["paused"] is True
    run_p = cns_merge_train.run_merge_train(repo, target_ref="refs/heads/main")
    assert run_p["status"] == "paused"

    capped = cns_merge_train.control_merge_train(
        repo, action="set_batch_cap", expected_epoch=paused["epoch"], actor="op", batch_cap=16
    )
    assert capped["batch_cap"] == 16

    skipped = cns_merge_train.control_merge_train(
        repo, action="skip_branch", expected_epoch=capped["epoch"], actor="op", branch="b1", reason="defer"
    )
    assert skipped["queue_length"] == 0

    resumed = cns_merge_train.control_merge_train(
        repo, action="resume", expected_epoch=skipped["epoch"], actor="op", reason="done"
    )
    assert resumed["paused"] is False

    st = cns_merge_train.get_merge_train_status(repo, tier="main")
    assert st["skipped_count"] == 1
    assert st["epoch"] == resumed["epoch"]


def test_tier2_open_spis_and_merge_audit_config_and_trie_wiring(tmp_path: Path) -> None:
    # Tier-2 SPIs present and runtime-checkable.
    assert cns_storage_leases.LeaseProviderSPI is cns_storage_leases.LeaseProvider
    assert cns_merge_train.LeaseProviderSPI is cns_storage_leases.LeaseProvider
    assert cns_merge_train.BoardTransportSPI is cns_board.BoardTransportSPI
    assert cns_merge_train.CortexSyncSPI is cns_cortex.CortexSync

    # merge_audit.max_range_commits loaded from repo config.
    repo = _init_repo(tmp_path)
    cfg_dir = repo / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "cns_repo_config.yaml").write_text(
        "merge_audit:\n  max_range_commits: 42\n", encoding="utf-8"
    )
    assert cns_merge_audit.resolve_max_range_commits(repo) == 42

    # cns_ambient Radix Trie overlap integration.
    hits = cns_ambient._paths_list_overlap(["src/auth/login.py", "docs/a.md"], ["src/auth/**"])
    assert "src/auth/login.py" in hits
    assert "docs/a.md" not in hits

    # CLI smoke checks.
    assert epic.main(["merge-train", "status", "--repo", str(repo), "--json"]) == 0
    assert epic.main(["board", "digest", "--repo", str(repo), "--format", "json"]) == 0


def test_merge_train_receipt_gate_skip_bounced_viewer_filter_mid_bisect_and_cortex_landed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cns_storage

    repo = _init_repo(tmp_path)
    _make_branch(repo, "unverified", {"u.txt": "u\n"})
    _make_branch(repo, "verified", {"v.txt": "v\n"})
    _make_branch(repo, "priv-br", {"p.txt": "p\n"})
    valid_sha = "sha256:" + "a" * 64

    cns_merge_train.enqueue_branch(repo, "unverified", verify_receipt_sha="")
    cns_merge_train.enqueue_branch(repo, "verified", verify_receipt_sha=valid_sha, scope_id="public")
    cns_merge_train.enqueue_branch(repo, "priv-br", verify_receipt_sha=valid_sha, scope_id="local_private")

    # Viewer filtering hides local_private branch from public viewer status.
    pub_v = cns_storage.ViewerContext.create("pub", visible=frozenset({"public"}))
    st_pub = cns_merge_train.get_merge_train_status(repo, tier="main", viewer=pub_v)
    assert "priv-br" not in [q["branch"] for q in st_pub["queue"]]
    assert "verified" in [q["branch"] for q in st_pub["queue"]]

    # Default allow_unverified=False rejects empty receipt SHA via Lean #98 gate.
    res = cns_merge_train.run_merge_train(repo, target_ref="refs/heads/main", max_batch_size=2)
    bounced_reasons = {b["branch"]: b["reason"] for b in res["bounced"]}
    assert bounced_reasons["unverified"] == "deny_invalid_receipt"
    assert [x["branch"] for x in res["landed"]] == ["verified"]

    # Best-effort LANDED fact emitted to Shared Cortex.
    facts = cns_cortex.list_cortex_facts(repo, kind="LANDED", viewer=pub_v)
    assert any(f["target_key"] == "branch:verified" for f in facts["facts"])

    # skip_branch works on bounced branches as well as queued branches.
    st_now = cns_merge_train.get_merge_train_status(repo, tier="main")
    sk = cns_merge_train.control_merge_train(
        repo,
        action="skip_branch",
        expected_epoch=st_now["epoch"],
        actor="op",
        branch="unverified",
        reason="drop unverified",
    )
    assert sk["detail"]["skipped_from"] == "bounced"
    st_after_sk = cns_merge_train.get_merge_train_status(repo, tier="main")
    assert st_after_sk["bounced_count"] == 0
    assert st_after_sk["skipped_count"] == 1

    # Mid-bisect CAS failure persists already-landed left half (no orphaned queue entries).
    _make_branch(repo, "mb-1", {"mb1.txt": "1\n"})
    _make_branch(repo, "mb-2", {"mb2.txt": "2\n"})
    cns_merge_train.enqueue_branch(repo, "mb-1", verify_receipt_sha=valid_sha)
    cns_merge_train.enqueue_branch(repo, "mb-2", verify_receipt_sha=valid_sha)
    # Force batch failure on size > 1 so it bisects into [mb-1] and [mb-2].
    call_count = 0
    orig_cas = cns_merge_train._atomic_update_ref_cas

    def _fail_second_cas(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            return False, "simulated concurrent ref move"
        return orig_cas(*args, **kwargs)

    def _fail_pair(_root, _tree, entries):
        return (len(entries) == 1, "split me" if len(entries) > 1 else "")

    monkeypatch.setattr(cns_merge_train, "_atomic_update_ref_cas", _fail_second_cas)
    # First skip priv-br so queue is [mb-1, mb-2].
    st_q = cns_merge_train.get_merge_train_status(repo, tier="main")
    cns_merge_train.control_merge_train(
        repo, action="skip_branch", expected_epoch=st_q["epoch"], actor="op", branch="priv-br", reason="isolate"
    )
    with pytest.raises(cns_merge_train.MergeTrainCasError):
        cns_merge_train.run_merge_train(
            repo, target_ref="refs/heads/main", verify_tree_fn=_fail_pair, max_batch_size=2
        )
    st_crash = cns_merge_train.get_merge_train_status(repo, tier="main")
    assert "mb-1" in [x["branch"] for x in st_crash["landed"]]
    assert "mb-1" not in [x["branch"] for x in st_crash["queue"]]
    assert "mb-2" in [x["branch"] for x in st_crash["queue"]]


def test_merge_train_priv06_card_scope_retry_and_viewer_control(tmp_path: Path) -> None:
    """Private card inside public epic keeps local_private across retry_branch and blocks narrowed control."""
    import cns_storage

    repo = _init_repo(tmp_path)
    card_dir = repo / "specs" / "EPIC_PUB" / "_cns" / "work"
    card_dir.mkdir(parents=True)
    (card_dir / "P1-01.md").write_text(
        "---\nid: P1-01\ntitle: Secret card\nlocal_private: true\nstatus: in_progress\n---\n# Secret\n",
        encoding="utf-8",
    )
    br = "priv-card-br"
    _make_branch(repo, br, {"secret.txt": "classified\n"})

    enq = cns_merge_train.enqueue_branch(
        repo,
        br,
        card_id="P1-01",
        epic="EPIC_PUB",
        agent="worker-p",
        verify_receipt_sha="",  # invalid receipt -> will bounce so we test retry_branch
    )
    assert enq["entry"]["scope_id"] == cns_storage.SCOPE_LOCAL_PRIVATE

    # Run merge train -> bounces because receipt is invalid
    run_res = cns_merge_train.run_merge_train(repo, audit_outside_conflict=False)
    assert any(b.get("branch") == br for b in run_res.get("bounced", []))

    pub_viewer = cns_storage.ViewerContext.public_only()
    priv_viewer = cns_storage.ViewerContext.local_cli()

    # Narrowed public viewer cannot see or control the private bounced branch
    st_pub = cns_merge_train.get_merge_train_status(repo, viewer=pub_viewer)
    assert st_pub["bounced_count"] == 0
    with pytest.raises(PermissionError):
        cns_merge_train.control_merge_train(
            repo,
            action="retry_branch",
            expected_epoch=st_pub["epoch"],
            actor="viewer",
            branch=br,
            viewer=pub_viewer,
        )

    # Owner retries the private bounced branch -> scope_id MUST remain local_private (never downgraded to public)
    st_priv = cns_merge_train.get_merge_train_status(repo, viewer=priv_viewer)
    assert st_priv["bounced_count"] == 1
    cns_merge_train.control_merge_train(
        repo,
        action="retry_branch",
        expected_epoch=st_priv["epoch"],
        actor="owner",
        branch=br,
        viewer=priv_viewer,
    )
    st_after_pub = cns_merge_train.get_merge_train_status(repo, viewer=pub_viewer)
    assert st_after_pub["queue_length"] == 0
    st_after_priv = cns_merge_train.get_merge_train_status(repo, viewer=priv_viewer)
    assert st_after_priv["queue_length"] == 1
    assert st_after_priv["queue"][0]["scope_id"] == cns_storage.SCOPE_LOCAL_PRIVATE

    # Narrowed viewer also blocked from skip_branch on queued private branch
    with pytest.raises(PermissionError):
        cns_merge_train.control_merge_train(
            repo,
            action="skip_branch",
            expected_epoch=st_after_priv["epoch"],
            actor="viewer",
            branch=br,
            viewer=pub_viewer,
        )

