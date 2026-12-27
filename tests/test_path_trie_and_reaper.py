"""Tests for EPIC_066_HSC S1-04: Segment Radix Trie path leases, out-of-lock TTL reaper, lazy worktree ports, adaptive CAS jitter & privacy token-set."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys
import time

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_config
import cns_path_trie
import cns_privacy
import cns_remote_leases
import cns_storage_leases
import cns_worktree
import epic as epic_mod


def test_path_trie_exact_glob_wildcard_and_semantic_namespaces() -> None:
    trie = cns_path_trie.PathRadixTrie()
    trie.insert("src/auth/login.py", owner="a1")
    trie.insert("src/billing/**", owner="a2")
    trie.insert("symbol:Math.Nat.add_comm", owner="l1")
    trie.insert("subgoal:SG-42", owner="l2")
    trie.insert("approach:spectral", owner="l3")

    # Exact & ancestor/descendant overlap
    assert trie.has_overlap("src/auth/login.py")
    assert trie.has_overlap("src/auth")
    assert trie.has_overlap("src/auth/login.py", exclude_owner="a1") is False
    assert trie.has_overlap("src/other/file.py") is False

    # Static-prefix glob bucket
    assert trie.has_overlap("src/billing/stripe/webhook.py")
    assert trie.has_overlap("src/payments/stripe.py") is False

    # Semantic namespaces stay strictly isolated from filesystem paths
    assert trie.has_overlap("symbol:Math.Nat.add_comm")
    assert trie.has_overlap("symbol:Math.Nat.mul_comm") is False
    assert trie.has_overlap("subgoal:SG-42")
    assert trie.has_overlap("approach:spectral")
    assert trie.has_overlap("src/Math/Nat/add_comm") is False

    # Wildcard root guard
    assert cns_path_trie.is_broad_glob("**")
    assert cns_path_trie.is_broad_glob("*")
    assert cns_path_trie.is_broad_glob("src/**")
    assert cns_path_trie.is_broad_glob("symbol:*")
    assert cns_path_trie.is_broad_glob("src/auth/deep/mod.py") is False
    trie.insert("docs/**", owner="doc-owner")
    assert len(trie.broad_globs()) == 1
    assert trie.has_overlap("docs/guide/intro.md")

    # Remove cleans up trie cleanly
    assert trie.remove("src/auth/login.py", owner="a1") == 1
    assert trie.has_overlap("src/auth/login.py") is False


def test_path_trie_10k_paths_under_2ms() -> None:
    trie = cns_path_trie.PathRadixTrie()
    for i in range(10_000):
        shard = i // 100
        sub = i % 100
        trie.insert(f"pkg/mod_{shard}/sub_{sub}/file_{i}.py", owner=f"w-{i}")

    # Warm lookup
    assert trie.has_overlap("pkg/mod_42/sub_17/file_4217.py")
    t0 = time.perf_counter()
    hit = trie.has_overlap("pkg/mod_99/sub_55/file_9955.py")
    miss = trie.has_overlap("pkg/mod_99/sub_55/nonexistent.py")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert hit is True
    assert miss is False
    assert elapsed_ms < 2.0, f"Expected <2ms lookup across 10k paths, got {elapsed_ms:.3f}ms"


def test_storage_leases_overlapping_refs_trie_parity() -> None:
    refs_a = [f"src/mod_{i}/file.py" for i in range(20)] + ["src/shared/**"]
    refs_b = [f"src/other_{i}/file.py" for i in range(20)] + ["src/shared/util.py", "src/mod_7/file.py"]
    hits = cns_storage_leases.overlapping_refs(refs_a, refs_b)
    keys = {h.logical_key for h in hits}
    assert "src/mod_7/file.py" in keys
    assert "src/shared/**" in keys
    assert "src/mod_0/file.py" not in keys


def test_lazy_worktree_ports_default_off(tmp_path: Path) -> None:
    cfg = cns_config.load_worktree_config({})
    assert cfg["allocate_ports"] is False
    assert cns_worktree._resolve_allocate_ports(tmp_path, allocate_ports=None) is False
    assert cns_worktree._resolve_allocate_ports(tmp_path, allocate_ports=True) is True
    assert cns_worktree._resolve_allocate_ports(tmp_path, allocate_ports=False) is False


def test_remote_cas_retry_policy_config_driven_and_jittered() -> None:
    cfg = {
        "leases": {
            "cas_max_retries": 7,
            "cas_retry_min_delay_seconds": 0.05,
            "cas_retry_max_delay_seconds": 0.4,
        }
    }
    assert cns_config.validate_leases_config(cfg) == []
    max_r, lo, hi = cns_remote_leases._resolve_cas_retry_policy(cfg)
    assert max_r == 7
    assert lo == pytest.approx(0.05)
    assert hi == pytest.approx(0.4)
    samples = [cns_remote_leases._cas_backoff_delay(3, min_delay=lo, max_delay=hi) for _ in range(10)]
    assert all(lo * 0.5 <= s <= hi for s in samples)
    assert len(set(samples)) > 1

    assert cns_config.validate_merge_audit_config({"merge_audit": {"max_range_commits": 1200}}) == []
    assert cns_config.load_merge_audit_config({"merge_audit": {"max_range_commits": 1200}})["max_range_commits"] == 1200
    assert cns_config.validate_merge_audit_config({"merge_audit": {"max_range_commits": 0}})


def test_privacy_priv06_token_set_o_tokens() -> None:
    priv_ids = {f"PRIV-{i:04d}" for i in range(5000)}
    matcher = cns_privacy._Priv06TokenSetMatcher(priv_ids)
    # Standard IDs use pure frozenset fast path with zero regex compilation
    assert matcher._extra_re is None
    assert len(matcher._fast_ids) == 5000

    text = "Discussing public item PUB-123 and referencing PRIV-2048 plus PRIV-0007."
    t0 = time.perf_counter()
    hits = [m.group(0) for m in matcher.finditer(text)]
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert hits == ["PRIV-2048", "PRIV-0007"]
    assert elapsed_ms < 5.0
    # Respect boundary semantics
    assert matcher.search("xPRIV-2048") is None
    assert matcher.search("PRIV-2048x") is None
    assert matcher.search("PRIV-2048-extra") is None


def test_out_of_lock_sweep_stale_claims(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("storage:\n  mode: git_plain\n", encoding="utf-8")
    ep_dir = repo / "specs" / "EPIC_001_RPR" / "_cns"
    (ep_dir / "work").mkdir(parents=True)
    (ep_dir / "generated").mkdir(parents=True)
    (ep_dir / "EPIC.md").write_text("---\nid: EPIC_001_RPR\ntitle: Reaper\nstatus: active\n---\n", encoding="utf-8")
    (ep_dir / "STATE.md").write_text("# State\n", encoding="utf-8")
    (ep_dir / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        "title: Active Card\n"
        "stage: S1\n"
        "status: in_progress\n"
        "owner: ghost-agent\n"
        "claim_epoch: 3\n"
        "claimed_at: '2026-01-01T00:00:00Z'\n"
        "owns_paths: [\"src/x.py\"]\n"
        "---\n# S1-01\n\n## History\n- started\n",
        encoding="utf-8",
    )

    ep = epic_mod.load_epic(repo / "specs" / "EPIC_001_RPR")
    lock_held_during_assess: list[bool] = []
    orig_assess = epic_mod.assess_card_liveness

    def _spy_assess(*args, **kwargs):
        # Verify epic_lock is NOT held during liveness assessment by attempting a non-blocking acquire
        import fcntl

        lock_path = ep.eos / ".lock"
        if lock_path.exists():
            with open(lock_path, "a+") as fh:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    lock_held_during_assess.append(False)
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except BlockingIOError:
                    lock_held_during_assess.append(True)
        else:
            lock_held_during_assess.append(False)
        return orig_assess(*args, **kwargs)

    monkeypatch.setattr(epic_mod, "assess_card_liveness", _spy_assess)
    results = epic_mod.sweep_stale_claims(
        ep,
        repo_root=repo,
        dry_run=True,
        now=datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc),
        shard_size=4,
    )
    assert len(results) == 1
    assert lock_held_during_assess == [False], "assess_card_liveness must execute OUTSIDE epic_lock!"


def test_path_trie_all_five_overlap_regression_cases() -> None:
    # (a) .. normalization even when glob characters are present
    trie_norm = cns_path_trie.PathRadixTrie()
    trie_norm.insert("src/sub/../auth/*.py", owner="w-norm")
    assert trie_norm.has_overlap("src/auth/login.py") is True
    assert trie_norm.has_overlap("src/sub/login.py") is False

    # (b) glob-vs-exact directory/child overlap geometries
    trie_g1 = cns_path_trie.PathRadixTrie()
    trie_g1.insert("src/foo/**/*.py", owner="w-g1")
    assert trie_g1.has_overlap("src/foo/bar") is True

    trie_g2 = cns_path_trie.PathRadixTrie()
    trie_g2.insert("**/*.py", owner="w-g2")
    assert trie_g2.has_overlap("src") is True

    trie_g3 = cns_path_trie.PathRadixTrie()
    trie_g3.insert("src/foo/*", owner="w-g3")
    assert trie_g3.has_overlap("src/foo/bar/baz.py") is True

    # (c) >32 distinct glob buckets must still be checked for exact directory queries
    trie_many = cns_path_trie.PathRadixTrie()
    for i in range(35):
        trie_many.insert(f"src/pkg/mod{i:02d}/*.py", owner=f"w-{i}")
    hits = trie_many.overlaps("src/pkg")
    assert len(hits) == 35


def test_dirty_worktree_backup_captures_uncommitted_edits_and_gate97(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    repo = tmp_path / "dirty_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "tracked.txt").write_text("original\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "tracked.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    head_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()

    # Make uncommitted tracked edit AND untracked file
    (repo / "tracked.txt").write_text("dirty edit\n", encoding="utf-8")
    (repo / "untracked.txt").write_text("wip content\n", encoding="utf-8")

    ref_name = epic_mod._backup_dirty_worktree_ref_best_effort(
        repo, "EPIC_001_RPR", "S1-01", 3, str(repo)
    )
    assert ref_name is not None
    backup_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", ref_name], check=True, capture_output=True, text=True
    ).stdout.strip()
    assert backup_sha != head_sha
    backed_tracked = subprocess.run(
        ["git", "-C", str(repo), "show", f"{ref_name}:tracked.txt"], check=True, capture_output=True, text=True
    ).stdout
    backed_untracked = subprocess.run(
        ["git", "-C", str(repo), "show", f"{ref_name}:untracked.txt"], check=True, capture_output=True, text=True
    ).stdout
    assert backed_tracked == "dirty edit\n"
    assert backed_untracked == "wip content\n"

    # Lean #97 gate fails closed when dirty worktree cannot produce a backup ref.
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("storage:\n  mode: git_plain\n", encoding="utf-8")
    ep_dir = repo / "specs" / "EPIC_001_RPR" / "_cns"
    (ep_dir / "work").mkdir(parents=True)
    (ep_dir / "generated").mkdir(parents=True)
    (ep_dir / "EPIC.md").write_text("---\nid: EPIC_001_RPR\ntitle: Reaper\nstatus: active\n---\n", encoding="utf-8")
    (ep_dir / "STATE.md").write_text("# State\n", encoding="utf-8")
    (ep_dir / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        "title: Dirty Card\n"
        "stage: S1\n"
        "status: in_progress\n"
        "owner: ghost-agent\n"
        "claim_epoch: 3\n"
        f"worktree: {repo}\n"
        "claimed_at: '2026-01-01T00:00:00Z'\n"
        "owns_paths: [\"tracked.txt\"]\n"
        "---\n# S1-01\n\n## History\n- started\n",
        encoding="utf-8",
    )
    ep = epic_mod.load_epic(repo / "specs" / "EPIC_001_RPR")
    monkeypatch.setattr(epic_mod, "_backup_dirty_worktree_ref_best_effort", lambda *a, **kw: None)
    monkeypatch.setattr(
        epic_mod,
        "assess_card_liveness",
        lambda *a, **kw: {"card_id": "S1-01", "stalled": True, "alive": False, "status": "stalled_dirty", "reason": "dirty"},
    )
    reclaimed = epic_mod.sweep_stale_claims(ep, repo_root=repo, dry_run=False)
    assert reclaimed == [], "Dirty card without backup ref must fail closed via Lean #97 gate"
