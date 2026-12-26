# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Real-git test suite for EPIC_064_WTR S1-02 (worktree race mode & Wave 1 CLI)."""

from __future__ import annotations

import itertools
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_worktree  # noqa: E402
import cns_worktree_race  # noqa: E402

EPIC_CLI = FRAMEWORK_DIR / "epic.py"


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr or proc.stdout}")
    return proc


def _init_repo(path: Path, *, default_branch: str = "main", with_epic: bool = False) -> str:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", default_branch)
    _git(path, "config", "user.name", "Test Operator")
    _git(path, "config", "user.email", "test@example.invalid")
    (path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (path / "shared.txt").write_text("base line\n", encoding="utf-8")
    (path / ".gitignore").write_text(".cns-local/\n", encoding="utf-8")
    if with_epic:
        ep_dir = path / "specs" / "EPIC_001_TST" / "_cns"
        (ep_dir / "work").mkdir(parents=True, exist_ok=True)
        (ep_dir / "EPIC.md").write_text(
            "---\nid: EPIC_001_TST\ntitle: \"Test Epic\"\nstatus: active\nvisibility: public\n---\n\n# Test Epic\n",
            encoding="utf-8",
        )
        (ep_dir / "work" / "S1-01.md").write_text(
            "---\nid: S1-01\ntitle: \"Sample Card\"\nstatus: todo\nstage: S1\ndepends_on: []\n---\n\n# S1-01\n",
            encoding="utf-8",
        )
        cfg_dir = path / "cns"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "cns_repo_config.yaml").write_text(
            "repo_id: test-race-repo\nworktrees:\n  port_start: 4200\n  port_span: 10\n  max_race_slots: 8\n",
            encoding="utf-8",
        )
    _git(path, "add", ".")
    _git(path, "commit", "-m", "initial commit")
    return _git(path, "rev-parse", "HEAD").stdout.strip().lower()


def _commit_file(wt: Path, rel_path: str, content: str, msg: str) -> str:
    target = wt / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(wt, "add", rel_path)
    _git(wt, "commit", "-m", msg)
    return _git(wt, "rev-parse", "HEAD").stdout.strip().lower()


def _append_receipt(
    repo: Path,
    *,
    receipt_hex_char: str,
    git_head: str,
    status: str = "PASS",
    exit_code: int = 0,
    card_id: str = "S1-02",
    epic: str | None = "EPIC_064_WTR",
    finished_utc: str = "2026-12-26T03:00:00Z",
) -> str:
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    sha = receipt_hex_char * 64
    row: dict[str, Any] = {
        "receipt_schema": "v2",
        "receipt_sha256": sha,
        "card_id": card_id,
        "epic": epic,
        "card_uid": f"{epic}/{card_id}" if epic else card_id,
        "git_head": git_head,
        "status": status,
        "exit_code": exit_code,
        "finished_utc": finished_utc,
    }
    p = local_dir / "verify_receipts.jsonl"
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return sha


def _run_cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        [sys.executable, str(EPIC_CLI), *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_evaluate_worktree_race_land_gate_exhaustive_512_states() -> None:
    seen_decisions: set[str] = set()
    for bits in itertools.product((False, True), repeat=9):
        (
            winner_is_clean,
            head_matches_expected,
            base_matches_expected,
            allow_base_advance,
            winner_verified,
            allow_unverified,
            target_checked_out,
            target_clean_and_allowed,
            request_delete_loser_branches,
        ) = bits
        res = cns_worktree_race.evaluate_worktree_race_land_gate(
            winner_is_clean=winner_is_clean,
            head_matches_expected=head_matches_expected,
            base_matches_expected=base_matches_expected,
            allow_base_advance=allow_base_advance,
            winner_verified=winner_verified,
            allow_unverified=allow_unverified,
            target_checked_out=target_checked_out,
            target_clean_and_allowed=target_clean_and_allowed,
            request_delete_loser_branches=request_delete_loser_branches,
        )
        assert res["decision"] in cns_worktree_race.WORKTREE_RACE_LAND_GATE_DECISIONS
        assert res["delete_loser_branches"] is False
        seen_decisions.add(res["decision"])

        if request_delete_loser_branches:
            assert res["allow"] is False
            assert res["decision"] == "deny_loser_branch_deletion"
        elif not winner_is_clean:
            assert res["allow"] is False
            assert res["decision"] == "deny_winner_dirty"
        elif not head_matches_expected:
            assert res["allow"] is False
            assert res["decision"] == "deny_head_sha_mismatch"
        elif not base_matches_expected and not allow_base_advance:
            assert res["allow"] is False
            assert res["decision"] == "deny_base_drift"
        elif not winner_verified and not allow_unverified:
            assert res["allow"] is False
            assert res["decision"] == "deny_unverified_winner"
        elif target_checked_out and not target_clean_and_allowed:
            assert res["allow"] is False
            assert res["decision"] == "deny_checked_out_target_unsafe"
        elif target_checked_out and target_clean_and_allowed:
            assert res["allow"] is True
            assert res["decision"] == "allow_land_checked_out"
        else:
            assert res["allow"] is True
            assert res["decision"] == "allow_land_detached_cas"

    assert seen_decisions == set(cns_worktree_race.WORKTREE_RACE_LAND_GATE_DECISIONS)


def test_full_race_verify_compare_diff_land_archive_losers(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    wt_root = tmp_path / "wts"
    fork_sha = _init_repo(repo)
    # Detach primary onto a parking branch so `main` is NOT checked out anywhere for CAS merge.
    _git(repo, "checkout", "-b", "parking")

    race = cns_worktree_race.start_worktree_race(
        repo,
        "S1-02",
        4,
        epic="EPIC_064_WTR",
        labels="alpha,beta,gamma,delta",
        base_ref="main",
        worktree_root=wt_root,
    )
    race_id = race["race_id"]
    manifest_path = Path(race["manifest_path"])
    assert manifest_path.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(manifest_path.stat().st_mode) == 0o600
    assert race["fork_sha"] == fork_sha
    assert len(race["slots"]) == 4

    # All branches follow cns/race/<race_id>/<slot>-<label> and ports are disjoint.
    port_sets: list[set[int]] = []
    for idx, sl in enumerate(race["slots"], start=1):
        assert sl["branch"].startswith(f"cns/race/{race_id}/{idx}-")
        pb, pe = sl["port_base"], sl["port_end"]
        assert isinstance(pb, int) and isinstance(pe, int)
        rset = set(range(pb, pe + 1))
        for prev in port_sets:
            assert rset.isdisjoint(prev)
        port_sets.append(rset)

    # Slot 1 (alpha): failed receipt on HEAD
    wt1 = Path(race["slots"][0]["worktree_path"])
    sha1 = _commit_file(wt1, "alpha.txt", "a\n", "alpha work")
    _append_receipt(repo, receipt_hex_char="1", git_head=sha1, status="FAIL", exit_code=1)

    # Slot 2 (beta): stale receipt (PASS on ancestor, then new commit on overlapping shared.txt)
    wt2 = Path(race["slots"][1]["worktree_path"])
    sha2_old = _commit_file(wt2, "shared.txt", "beta v1\n", "beta v1")
    _append_receipt(repo, receipt_hex_char="2", git_head=sha2_old, status="PASS", exit_code=0)
    sha2 = _commit_file(wt2, "beta.txt", "b\n", "beta v2")

    # Slot 3 (gamma): verified clean PASS receipt on exact HEAD, overlaps shared.txt with beta
    wt3 = Path(race["slots"][2]["worktree_path"])
    sha3 = _commit_file(wt3, "shared.txt", "gamma wins\n", "gamma work")
    _append_receipt(repo, receipt_hex_char="3", git_head=sha3, status="PASS", exit_code=0)

    # Slot 4 (delta): not_run (no receipt) + dirty untracked file (for backup ref verification on archive)
    wt4 = Path(race["slots"][3]["worktree_path"])
    _commit_file(wt4, "delta.txt", "d\n", "delta work")
    (wt4 / "scratch_untracked.txt").write_text("keep me safe\n", encoding="utf-8")

    # Advance `main` tip on unrelated commit -> compare must still anchor strictly against fork_sha.
    _git(repo, "checkout", "main")
    _commit_file(repo, "unrelated.txt", "base moved\n", "advance main")
    moved_main = _git(repo, "rev-parse", "main").stdout.strip().lower()
    _git(repo, "checkout", "parking")

    cmp_res = cns_worktree_race.compare_worktree_race(repo, race_id, diff_slots=("beta", "gamma"))
    assert cmp_res["fork_sha"] == fork_sha
    assert cmp_res["current_base_sha"] == moved_main
    assert cmp_res["base_drifted"] is True

    # Exact deterministic ranking: verified (gamma #3) > not_run (delta #4) > stale (beta #2) > failed (alpha #1)
    ranked_labels = [s["label"] for s in cmp_res["slots"]]
    assert ranked_labels == ["gamma", "delta", "beta", "alpha"]
    by_label = {s["label"]: s for s in cmp_res["slots"]}
    assert by_label["gamma"]["verify_state"] == "verified"
    assert by_label["delta"]["verify_state"] == "not_run"
    assert by_label["delta"]["dirty_count"] == 1
    assert by_label["beta"]["verify_state"] == "stale"
    assert by_label["alpha"]["verify_state"] == "failed"

    # Pairwise overlap catches beta & gamma both editing shared.txt
    assert cmp_res["total_overlapping_pairs"] == 1
    ov = cmp_res["pairwise_overlap"][0]
    assert {ov["label_a"], ov["label_b"]} == {"beta", "gamma"}
    assert ov["overlap_files"] == ["shared.txt"]

    # Unified diff between beta and gamma
    udiff = cmp_res["diff"]["unified_diff"]
    assert "gamma wins" in udiff
    assert "beta v1" in udiff

    # Refuses landing without explicit updated expected_base when main drifted
    refused = cns_worktree_race.land_worktree_race(repo, race_id, "gamma", sha3)
    assert refused["ok"] is False
    assert refused["decision"] == "deny_base_drift"

    # Land with explicit expected_base=moved_main and archive losers (detached CAS merge)
    landed = cns_worktree_race.land_worktree_race(
        repo,
        race_id,
        "gamma",
        sha3,
        expected_base=moved_main,
        archive_losers=True,
    )
    assert landed["ok"] is True
    assert landed["decision"] == "allow_land_detached_cas"
    assert landed["delete_loser_branches"] is False
    assert len(landed["archived_losers"]) == 3

    # Main now points to merge commit with parents (moved_main, sha3)
    new_main = _git(repo, "rev-parse", "main").stdout.strip().lower()
    assert new_main == landed["merge_sha"]
    parents = _git(repo, "show", "-s", "--format=%P", new_main).stdout.strip().lower().split()
    assert parents == [moved_main, sha3]

    # Loser worktrees removed; dirty delta worktree was snapshotted to refs/cns-backups/*
    assert not wt1.exists()
    assert not wt2.exists()
    assert not wt4.exists()
    assert wt3.exists()  # winner preserved
    delta_arch = next(a for a in landed["archived_losers"] if a["label"] == "delta")
    assert delta_arch["backup_ref"] and delta_arch["backup_ref"].startswith("refs/cns-backups/")

    # Every single loser branch is preserved!
    for loser_br in landed["preserved_loser_branches"]:
        assert _git(repo, "show-ref", "--verify", f"refs/heads/{loser_br}").returncode == 0

    # Manifest updated to landed
    loaded = cns_worktree_race.load_worktree_race(repo, race_id)
    assert loaded["status"] == "landed"
    assert loaded["landed_slot"] == 3


def test_land_gate_rejections_and_checked_out_target(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    wt_root = tmp_path / "wts"
    fork_sha = _init_repo(repo)
    race = cns_worktree_race.start_worktree_race(
        repo,
        "S1-02",
        2,
        epic="EPIC_064_WTR",
        labels="win,lose",
        base_ref="main",
        worktree_root=wt_root,
    )
    rid = race["race_id"]
    wt1 = Path(race["slots"][0]["worktree_path"])
    sha1 = _commit_file(wt1, "feature.txt", "ok\n", "winner commit")

    # 1. Requesting loser branch deletion always refused
    r = cns_worktree_race.land_worktree_race(
        repo, rid, 1, sha1, allow_unverified=True, allow_checked_out_merge=True, request_delete_loser_branches=True
    )
    assert r["ok"] is False and r["decision"] == "deny_loser_branch_deletion"

    # 2. Dirty winner refused
    (wt1 / "dirty.txt").write_text("wip\n", encoding="utf-8")
    r = cns_worktree_race.land_worktree_race(repo, rid, 1, sha1, allow_unverified=True, allow_checked_out_merge=True)
    assert r["ok"] is False and r["decision"] == "deny_winner_dirty"
    (wt1 / "dirty.txt").unlink()

    # 3. SHA mismatch refused
    r = cns_worktree_race.land_worktree_race(repo, rid, 1, fork_sha, allow_unverified=True, allow_checked_out_merge=True)
    assert r["ok"] is False and r["decision"] == "deny_head_sha_mismatch"

    # 4. Unverified winner refused without --allow-unverified
    r = cns_worktree_race.land_worktree_race(repo, rid, 1, sha1, allow_checked_out_merge=True)
    assert r["ok"] is False and r["decision"] == "deny_unverified_winner"

    # 5. Checked-out target without allow_checked_out_merge refused
    r = cns_worktree_race.land_worktree_race(repo, rid, 1, sha1, allow_unverified=True)
    assert r["ok"] is False and r["decision"] == "deny_checked_out_target_unsafe"

    # 6. Checked-out DIRTY target refused even with allow_checked_out_merge=True
    (repo / "primary_dirty.txt").write_text("dirty\n", encoding="utf-8")
    r = cns_worktree_race.land_worktree_race(repo, rid, 1, sha1, allow_unverified=True, allow_checked_out_merge=True)
    assert r["ok"] is False and r["decision"] == "deny_checked_out_target_unsafe"
    (repo / "primary_dirty.txt").unlink()

    # 7. Checked-out CLEAN target with allow_checked_out_merge=True succeeds
    r = cns_worktree_race.land_worktree_race(repo, rid, 1, sha1, allow_unverified=True, allow_checked_out_merge=True)
    assert r["ok"] is True and r["decision"] == "allow_land_checked_out"
    assert _git(repo, "rev-parse", "main").stdout.strip().lower() == r["merge_sha"]


def test_land_cas_base_drift_and_merge_conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    wt_root = tmp_path / "wts"
    fork_sha = _init_repo(repo)
    _git(repo, "checkout", "-b", "parking")

    # Conflict test
    race_c = cns_worktree_race.start_worktree_race(
        repo, "S1-02", 1, labels="conf", base_ref="main", worktree_root=wt_root
    )
    wt_c = Path(race_c["slots"][0]["worktree_path"])
    sha_c = _commit_file(wt_c, "shared.txt", "slot edit\n", "slot conflict")
    _git(repo, "checkout", "main")
    main_c = _commit_file(repo, "shared.txt", "main edit\n", "main conflict")
    _git(repo, "checkout", "parking")

    res_c = cns_worktree_race.land_worktree_race(
        repo, race_c["race_id"], 1, sha_c, expected_base=main_c, allow_unverified=True
    )
    assert res_c["ok"] is False
    assert res_c["decision"] == "merge_conflict"
    assert "shared.txt" in res_c["conflicted_paths"]
    assert _git(repo, "rev-parse", "main").stdout.strip().lower() == main_c

    # Atomic CAS drift test: advance main right before `git update-ref` runs
    race_d = cns_worktree_race.start_worktree_race(
        repo, "S1-02", 1, labels="cas", base_ref="main", worktree_root=wt_root
    )
    wt_d = Path(race_d["slots"][0]["worktree_path"])
    sha_d = _commit_file(wt_d, "cas_only.txt", "new\n", "cas commit")
    real_run_git = cns_worktree_race._run_git
    injected = {"done": False}

    def _race_update_ref(cwd: Path, args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if not injected["done"] and list(args)[:1] == ["update-ref"]:
            injected["done"] = True
            _git(repo, "branch", "-f", "main", fork_sha)  # simulate concurrent ref change
        return real_run_git(cwd, args, **kwargs)

    monkeypatch.setattr(cns_worktree_race, "_run_git", _race_update_ref)
    res_d = cns_worktree_race.land_worktree_race(
        repo, race_d["race_id"], 1, sha_d, expected_base=main_c, allow_unverified=True
    )
    assert injected["done"] is True
    assert res_d["ok"] is False
    assert res_d["decision"] == "cas_base_drift"
    # Concurrent ref tip was NOT overwritten
    assert _git(repo, "rev-parse", "main").stdout.strip().lower() == fork_sha


def test_max_race_slots_abort_read_only_and_list(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    wt_root = tmp_path / "wts"
    _init_repo(repo)

    with pytest.raises(cns_worktree_race.WorktreeRaceError, match="slots must be in"):
        cns_worktree_race.start_worktree_race(repo, "S1-02", 9, worktree_root=wt_root)

    race = cns_worktree_race.start_worktree_race(
        repo,
        "S1-02",
        2,
        labels="ro1,ro2",
        read_only_verifier=True,
        worktree_root=wt_root,
    )
    assert len(cns_worktree_race.list_worktree_races(repo)) == 1
    assert all(sl["read_only"] is True for sl in race["slots"])

    ab = cns_worktree_race.abort_worktree_race(repo, race["race_id"], archive_worktrees=True)
    assert ab["ok"] is True
    assert ab["status"] == "aborted"
    assert len(ab["preserved_branches"]) == 2
    for br in ab["preserved_branches"]:
        assert _git(repo, "show-ref", "--verify", f"refs/heads/{br}").returncode == 0
    for sl in race["slots"]:
        assert not Path(sl["worktree_path"]).exists()


def test_wave1_cli_smoke_all_subcommands(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo, with_epic=True)

    # 1. cns worktree spawn --read-only --port-start --port-span --slot-index --json
    sp = _run_cli(
        repo, "worktree", "spawn", "S1-01",
        "--epic", "EPIC_001_TST",
        "--read-only", "--port-start", "4500", "--port-span", "5", "--slot-index", "0",
        "--repo", str(repo), "--json",
    )
    assert sp.returncode == 0, sp.stderr + sp.stdout
    sp_data = json.loads(sp.stdout)
    assert sp_data["read_only"] is True
    assert sp_data["port_base"] == 4500 and sp_data["port_span"] == 5 and sp_data["port_end"] == 4504

    # 2. cns worktree list --json surfaces port_base, port_span, port_end, read_only
    ls = _run_cli(repo, "worktree", "list", "--repo", str(repo), "--json")
    assert ls.returncode == 0, ls.stderr + ls.stdout
    ls_data = json.loads(ls.stdout)
    linked = [w for w in ls_data["worktrees"] if w.get("is_linked")]
    assert len(linked) == 1
    assert linked[0]["port_base"] == 4500
    assert linked[0]["port_span"] == 5
    assert linked[0]["port_end"] == 4504
    assert linked[0]["read_only"] is True

    # Unlock before cleanup at tmp_path teardown
    cns_worktree.unlock_read_only_worktree(linked[0]["path"], primary_root=repo)

    # 3. cns worktree race / compare / backups / race-abort via CLI
    rc = _run_cli(
        repo, "worktree", "race", "--card", "S1-01", "--epic", "EPIC_001_TST",
        "--slots", "2", "--labels", "a,b", "--repo", str(repo), "--json",
    )
    assert rc.returncode == 0, rc.stderr + rc.stdout
    rc_data = json.loads(rc.stdout)
    rid = rc_data["race_id"]
    wt_a = Path(rc_data["slots"][0]["worktree_path"])
    (wt_a / "dirty_cli.txt").write_text("snap me\n", encoding="utf-8")

    cmp_p = _run_cli(repo, "worktree", "compare", rid, "--diff", "a", "b", "--repo", str(repo), "--json")
    assert cmp_p.returncode == 0, cmp_p.stderr + cmp_p.stdout
    cmp_data = json.loads(cmp_p.stdout)
    assert "diff" in cmp_data and len(cmp_data["slots"]) == 2

    ab_p = _run_cli(repo, "worktree", "race-abort", rid, "--archive-worktrees", "--repo", str(repo), "--json")
    assert ab_p.returncode == 0, ab_p.stderr + ab_p.stdout

    bk_p = _run_cli(repo, "worktree", "backups", "--repo", str(repo), "--json")
    assert bk_p.returncode == 0, bk_p.stderr + bk_p.stdout
    bk_data = json.loads(bk_p.stdout)
    assert bk_data["count"] >= 1

    bk_pr = _run_cli(repo, "worktree", "backups", "--prune", "--repo", str(repo), "--json")
    assert bk_pr.returncode == 0, bk_pr.stderr + bk_pr.stdout
    assert json.loads(bk_pr.stdout)["dry_run"] is True

    # 4. cns merge-audit (evil merge flagged under --strict)
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "checkout", "-b", "side")
    _commit_file(repo, "side.txt", "side\n", "side commit")
    _git(repo, "checkout", "main")
    _commit_file(repo, "main.txt", "main\n", "main commit")
    _git(repo, "merge", "--no-ff", "--no-commit", "side")
    (repo / "evil.txt").write_text("sneaky\n", encoding="utf-8")
    _git(repo, "add", "evil.txt")
    _git(repo, "commit", "-m", "evil merge")
    evil_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    ma = _run_cli(repo, "merge-audit", evil_sha, "--strict", "--repo", str(repo), "--json")
    assert ma.returncode == 1, ma.stderr + ma.stdout
    ma_data = json.loads(ma.stdout)
    assert "evil.txt" in ma_data["outside_conflict_paths"]

    # 5. cns check-pr --audit-merges runs cleanly
    cp = _run_cli(
        repo, "check-pr", "--base", base_sha, "--head", evil_sha,
        "--audit-merges", "--format", "json", "--repo", str(repo),
    )
    assert cp.returncode in (0, 1), cp.stderr + cp.stdout
    cp_data = json.loads(cp.stdout)
    assert "merge_audit" in cp_data

    # 6. cns export --format herdr-dagr --json
    ex = _run_cli(repo, "export", "--format", "herdr-dagr", "--repo", str(repo), "--json")
    assert ex.returncode == 0, ex.stderr + ex.stdout
    ex_data = json.loads(ex.stdout)
    assert ex_data["dagr"] == 3
    assert ex_data["schema"] == "herdr-dagr/v3"
