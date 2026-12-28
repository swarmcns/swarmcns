"""Comprehensive regression & integration tests for SwarmCNS v2.14.0 S3-01:

1. Exhaustive `2^10 = 1,024`-state `evaluate_epic_split_gate` parity with `EpicSplitGateMatrix.lean` (#108).
2. TLA+ `CnsEpicSplitAndSurge.tla` (#21) Fixed, Buggy, and IndInv TLC model verification.
3. Safe multi-mount `cns epic split <EPIC> --into <K> [--dry-run | --apply] [--target-mounts ...]`
   preserving 1:1 epic-to-mount ownership (#107), lexicographic lock ordering, `.splitting_to.json`
   tombstone-before-CAS cutover, cross-cut `depends_on` & `wake_on.card_done` rewrites, and zero deletions.
4. `PRIV-06` upward scope-narrowing redaction (`private-ref:<sha8>` on `E_src` stubs, `split_children`,
   and `.splitting_to.json`; zero private ID leaks; cleared vs public viewer non-interference).
5. Unmodified `verify-*.log` & binary evidence SHA-256 lineage parity (`split_lineage_receipt.json` +
   `cns_proof.parse_verify_receipt`).
6. `wake_on.epic_complete` `split_children` barrier in `cns_triggers.py` (public + `private-ref:<sha8>`).
7. `PathRadixTrie` (`path:*` + `symbol:*`) + DAG-wavefront `cns pod plan` (producer->consumer co-location,
   same-wavefront sibling anti-colocation, and `recommended_splits`) + Tier-0 lazy import discipline.
"""

from __future__ import annotations

import argparse
from datetime import date
import hashlib
import itertools
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(FRAMEWORK), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_config  # noqa: E402
import cns_epic_split  # noqa: E402
import cns_pods  # noqa: E402
import cns_privacy  # noqa: E402
import cns_proof  # noqa: E402
import cns_storage  # noqa: E402
import cns_triggers  # noqa: E402
import epic as epic_mod  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_storage.clear_lazy_storage_config_cache()
    epic_mod._find_epic_folder_cached.cache_clear()
    yield
    cns_storage.clear_lazy_storage_config_cache()
    epic_mod._find_epic_folder_cached.cache_clear()


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def _init_repo(tmp_path: Path, name: str = "split_repo", *, posture: str = "public") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Split Tester")
    _git(repo, "config", "user.email", "split@example.com")
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\ninternal/\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "privacy:\n"
        f"  repo_posture: {posture}\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Split Test Repo\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init repo")
    return repo


def _write_verify_receipt(epic_obj: epic_mod.Epic, card_id: str) -> tuple[Path, str, str, bytes]:
    ev_dir = epic_obj.meta_dir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    fname = f"verify-{card_id}.log"
    path = ev_dir / fname
    content = (
        "EOS Verification Receipt\n"
        "Receipt Schema: v2\n"
        f"Card: {card_id}\n"
        f"Epic: {epic_obj.name}\n"
        "Agent: w-test\n"
        "Claim Epoch: 1\n"
        "Git HEAD: " + ("b" * 40) + "\n"
        "Owned Files SHA-256: sha256:" + ("2" * 64) + "\n"
        "Command: pytest -q\n"
        'Command Argv JSON: ["pytest", "-q"]\n'
        "Status: PASS\n"
        "Exit Code: 0\n"
        "Duration (s): 0.25\n"
        "Finished: 2026-12-27T20:00:00Z\n"
        "\n--- STDOUT ---\n"
        "4 passed\n"
    )
    raw_bytes = content.encode("utf-8")
    path.write_bytes(raw_bytes)
    digest = epic_mod.hash_evidence_target(path)
    return path, f"evidence/{fname}", digest, raw_bytes


def _patch_card_frontmatter(epic_obj: epic_mod.Epic, card_id: str, **updates: Any) -> None:
    import yaml

    cpath = epic_obj.work / f"{card_id}.md"
    fm, body = cns_epic_split._split_yaml_front_matter(cpath.read_text(encoding="utf-8"))
    for k, v in updates.items():
        if v is None and k in fm:
            fm.pop(k, None)
        else:
            fm[k] = v
    dumped = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).rstrip("\n")
    cpath.write_text(f"---\n{dumped}\n---{body if body.startswith(chr(10)) else chr(10) + body}", encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Exhaustive 1,024-state Lean #108 parity & TLA+ #21 TLC verification
# ---------------------------------------------------------------------------


def _reference_split_gate(
    b1: bool,
    b2: bool,
    b3: bool,
    b4: bool,
    b5: bool,
    b6: bool,
    b7: bool,
    b8: bool,
    b9: bool,
    b10: bool,
) -> str:
    if not b1:
        return "deny_policy_pin_or_scope_widening"
    if not b2:
        return "deny_plaintext_index_leak"
    if not b3:
        return "deny_multi_mount_or_overlapping_partition"
    if not b4:
        return "deny_mutex_order"
    if not b5:
        return "deny_active_lease_or_split_journal"
    if not b6:
        return "deny_dag_or_wake_barrier_invalid"
    if not b7:
        return "deny_priv06_unredacted_narrowing"
    if not b8:
        return "deny_receipt_or_acceptance_mismatch"
    if not b9:
        return "deny_cutover_order_unsafe"
    if not b10:
        return "deny_destructive_cleanup"
    return "allow_epic_split"


def test_lean_108_epic_split_gate_exhaustive_1024_states() -> None:
    seen: set[str] = set()
    allow_count = 0
    for bits in itertools.product((False, True), repeat=10):
        actual = cns_epic_split.evaluate_epic_split_gate(*bits)
        expected = _reference_split_gate(*bits)
        assert actual == expected, f"Mismatch at {bits}: {actual} != {expected}"
        assert actual in cns_epic_split.EPIC_SPLIT_GATE_DECISIONS
        seen.add(actual)
        if actual == "allow_epic_split":
            allow_count += 1
            assert all(bits)
        else:
            assert not all(bits)

    assert allow_count == 1
    assert len(seen) == 11
    assert seen == set(cns_epic_split.EPIC_SPLIT_GATE_DECISIONS)

    lean_path = ROOT / "formal" / "lean" / "CnsFormal" / "EpicSplitGateMatrix.lean"
    assert lean_path.is_file()
    lean_text = lean_path.read_text(encoding="utf-8")
    for forbidden in ("sorry", "admit", "axiom"):
        assert forbidden not in lean_text.lower()
    for ctor in cns_epic_split.EPIC_SPLIT_GATE_DECISIONS:
        assert f"| {ctor}" in lean_text
    for thm in (
        "multi_mount_epic_always_denied",
        "priv06_unredacted_narrowing_denied",
        "plaintext_index_leak_denied",
        "active_lease_blocks_split",
        "allow_epic_split_iff_all_10_hold",
    ):
        assert f"theorem {thm}" in lean_text


def test_tla_21_epic_split_and_surge_configs_and_tlc() -> None:
    tla_dir = ROOT / "formal" / "tla"
    tla_file = tla_dir / "CnsEpicSplitAndSurge.tla"
    assert tla_file.is_file()
    tla_text = tla_file.read_text(encoding="utf-8")
    assert "Models: framework/cns_epic_split.py" in tla_text
    for sym in (
        "InvSingleAuthoritativeMountPerEpic",
        "InvNoSplitBrainClaimAcrossMovedTombstone",
        "IndInv",
        "LivenessSplitTerminates",
    ):
        assert sym in tla_text

    for suffix in ("Fixed", "Buggy", "IndInv"):
        assert (tla_dir / f"CnsEpicSplitAndSurge_{suffix}.cfg").is_file()

    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "run_tlc.py"), "--module", "CnsEpicSplitAndSurge", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    summary = json.loads(proc.stdout)
    assert summary["ok"] is True
    if not summary.get("skipped"):
        assert len(summary["results"]) == 3
        assert all(r["ok"] for r in summary["results"])


# ---------------------------------------------------------------------------
# 2. Multi-Mount Dry-Run / Apply Split, Lineage Receipts & Gate Denials
# ---------------------------------------------------------------------------


def test_multi_mount_epic_split_dry_run_apply_receipts_and_cross_cut_rewrites(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "multi_mount_split", posture="private_team")

    # Bootstrap 2 pod mounts without relocating yet.
    boot = cns_pods.bootstrap_pods(
        repo,
        target_agents=2500,
        pods=2,
        relocate_epics=False,
        apply=True,
    )
    assert boot["ok"] is True

    src_dir = repo / "specs" / "EPIC_900_SRC"
    epic_mod.init_epic(src_dir, "EPIC_900_SRC", "Source Monolith", light=True)
    src_ep = epic_mod.load_epic(src_dir)

    epic_mod.new_card(src_ep, "S1-01", "Auth Foundation", "S1", owns_paths=["src/auth/core.py"])
    epic_mod.new_card(
        src_ep,
        "S1-02",
        "Auth Tokens",
        "S1",
        depends_on=["S1-01"],
        owns_paths=["src/auth/tokens.py"],
    )
    epic_mod.new_card(
        src_ep,
        "S2-01",
        "Billing Engine",
        "S2",
        depends_on=["S1-01"],
        owns_paths=["src/billing/engine.py"],
    )
    epic_mod.new_card(
        src_ep,
        "S2-02",
        "Deferred Billing Rollout",
        "S2",
        status="deferred",
        depends_on=["S2-01"],
        owns_paths=["src/billing/rollout.py"],
    )
    _patch_card_frontmatter(src_ep, "S2-02", wake_on={"card_done": "S1-02"})

    # Attach verified v2 receipt + binary evidence blob to S1-01 and mark S1-01 done.
    rec_path, rec_ref, rec_sha, rec_bytes = _write_verify_receipt(src_ep, "S1-01")
    bin_blob_path = src_ep.meta_dir / "evidence" / "snap.bin"
    bin_bytes = b"\x00\x89PNG\r\n\x1a\nbinary-proof-payload"
    bin_blob_path.write_bytes(bin_bytes)
    bin_sha = f"sha256:{hashlib.sha256(bin_bytes).hexdigest()}"
    _patch_card_frontmatter(
        src_ep,
        "S1-01",
        status="done",
        evidence=[rec_ref, "evidence/snap.bin"],
        evidence_hashes={rec_ref: rec_sha, "evidence/snap.bin": bin_sha},
    )

    # Also create a sibling epic with cross-epic `depends_on` & `wake_on` pointing to `EPIC_900_SRC/*`.
    ext_dir = repo / "specs" / "EPIC_950_EXT"
    epic_mod.init_epic(ext_dir, "EPIC_950_EXT", "Downstream Consumer", light=True)
    ext_ep = epic_mod.load_epic(ext_dir)
    epic_mod.new_card(
        ext_ep,
        "S1-01",
        "External Consumer",
        "S1",
        status="deferred",
        depends_on=["EPIC_900_SRC/S2-01"],
    )
    _patch_card_frontmatter(ext_ep, "S1-01", wake_on={"card_done": "EPIC_900_SRC/S1-02"})

    # 1. Dry-run performs zero mutations.
    cfg_before = (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    dry_res = cns_epic_split.split_epic(
        repo,
        "EPIC_900_SRC",
        into=2,
        target_mounts=["pod-1", "pod-2"],
        card_partitions=[["S1-01", "S1-02"], ["S2-01", "S2-02"]],
        dry_run=True,
    )
    assert dry_res.ok is True
    assert dry_res.decision == "allow_epic_split"
    assert dry_res.applied is False
    assert (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8") == cfg_before
    assert not (src_ep.meta_dir / ".splitting_to.json").exists()

    # 2. Apply split across pod-1 and pod-2.
    app_res = cns_epic_split.split_epic(
        repo,
        "EPIC_900_SRC",
        into=2,
        target_mounts=["pod-1", "pod-2"],
        card_partitions=[["S1-01", "S1-02"], ["S2-01", "S2-02"]],
        dry_run=False,
    )
    assert app_res.ok is True, app_res.reason
    assert app_res.applied is True
    assert app_res.decision == "allow_epic_split"
    assert [c.child_epic_id for c in app_res.children] == ["EPIC_900_S01", "EPIC_900_S02"]
    assert [c.target_mount for c in app_res.children] == ["pod-1", "pod-2"]
    assert app_res.lock_order == ("default:EPIC_900_SRC", "pod-1:EPIC_900_S01", "pod-2:EPIC_900_S02")
    assert "TOMBSTONES_BEFORE_CAS" in app_res.phases_completed
    assert app_res.phases_completed.index("TOMBSTONES_BEFORE_CAS") < app_res.phases_completed.index("ATOMIC_CONFIG_CAS")

    # 3. Verify 1:1 epic-to-mount bindings via `cns pod doctor` (#107 parity).
    doc = cns_pods.doctor_pods(repo)
    assert doc["ok"] is True
    assert doc["healthy"] is True
    pod_epics = {p["pod_id"]: p["epics"] for p in doc["pods"]}
    assert pod_epics["pod-1"] == ["EPIC_900_S01"]
    assert pod_epics["pod-2"] == ["EPIC_900_S02"]

    # 4. Source epic retains all files (zero deletions), `status: moved` stubs, and `split_children` barrier.
    assert rec_path.read_bytes() == rec_bytes
    src_cards, src_errs = epic_mod.load_cards(src_ep)
    assert src_errs == []
    assert all(c.status == "moved" for c in src_cards.values())
    assert src_cards["S1-01"].opt("moved_to") == "EPIC_900_S01/S1-01"
    assert src_cards["S2-02"].opt("moved_to") == "EPIC_900_S02/S2-02"
    assert "wake_on" not in src_cards["S2-02"].meta
    assert epic_mod.validate(src_ep).ok is True

    # 5. Child epics resolve via `find_epic_folder`, preserve SHA-256 receipts byte-for-byte, and rewrite cross-cut edges.
    ch1_folder = epic_mod.find_epic_folder(repo, "EPIC_900_S01")
    ch2_folder = epic_mod.find_epic_folder(repo, "EPIC_900_S02")
    assert ch1_folder is not None and ch2_folder is not None
    ch1 = epic_mod.load_epic(ch1_folder)
    ch2 = epic_mod.load_epic(ch2_folder)
    assert epic_mod.validate(ch1).ok is True
    assert epic_mod.validate(ch2).ok is True

    copied_rec = ch1.meta_dir / "evidence" / "verify-S1-01.log"
    copied_bin = ch1.meta_dir / "evidence" / "snap.bin"
    assert copied_rec.read_bytes() == rec_bytes
    assert copied_bin.read_bytes() == bin_bytes

    parsed_rec = cns_proof.parse_verify_receipt(
        copied_rec,
        rec_ref,
        rec_sha,
        expected_card_id="S1-01",
        expected_epic_name="EPIC_900_S01",
        repo_root=repo,
    )
    assert parsed_rec is not None
    assert parsed_rec["valid"] is True
    assert parsed_rec["lineage_verified"] is True
    assert parsed_rec["origin_epic"] == "EPIC_900_SRC"

    ch2_cards, _ = epic_mod.load_cards(ch2)
    # Cross-cut dependency S2-01 -> S1-01 rewritten to EPIC_900_S01/S1-01 (which is done, so S2-01 is immediately ready!).
    assert ch2_cards["S2-01"].deps == ["EPIC_900_S01/S1-01"]
    assert ch2_cards["S2-01"].opt("promoted_from") == "EPIC_900_SRC/S2-01"
    # Intra-shard dependency S2-02 -> S2-01 stays local, while cross-cut wake_on.card_done S1-02 rewrote to EPIC_900_S01/S1-02!
    assert ch2_cards["S2-02"].deps == ["S2-01"]
    assert ch2_cards["S2-02"].meta["wake_on"]["card_done"] == "EPIC_900_S01/S1-02"
    assert [c.id for c in epic_mod.ready_cards(ch2_cards, repo_root=repo)] == ["S2-01"]

    # External sibling epic EPIC_950_EXT also had its cross-epic depends_on & wake_on.card_done rewritten!
    ext_cards, _ = epic_mod.load_cards(ext_ep)
    assert ext_cards["S1-01"].deps == ["EPIC_900_S02/S2-01"]
    assert ext_cards["S1-01"].meta["wake_on"]["card_done"] == "EPIC_900_S01/S1-02"


def test_split_gate_runtime_denials_and_splitting_journal_claim_fence(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "denials_repo", posture="public")
    ep_dir = repo / "specs" / "EPIC_910_DEN"
    epic_mod.init_epic(ep_dir, "EPIC_910_DEN", "Denial Matrix", light=True)
    ep = epic_mod.load_epic(ep_dir)
    epic_mod.new_card(ep, "S1-01", "Task 1", "S1")
    epic_mod.new_card(ep, "S1-02", "Task 2", "S1")

    # (a) Destructive cleanup forbidden -> deny_destructive_cleanup
    r_dest = cns_epic_split.split_epic(repo, "EPIC_910_DEN", into=2, dry_run=False, _allow_destructive_cleanup=True)
    assert r_dest.ok is False and r_dest.decision == "deny_destructive_cleanup"

    # (b) Plaintext disk index violation -> deny_plaintext_index_leak
    r_pt = cns_epic_split.split_epic(repo, "EPIC_910_DEN", into=2, dry_run=True, _force_plaintext_index_leak=True)
    assert r_pt.ok is False and r_pt.decision == "deny_plaintext_index_leak"

    # (c) Invalid `--into 1` -> deny_multi_mount_or_overlapping_partition
    r_into1 = cns_epic_split.split_epic(repo, "EPIC_910_DEN", into=1, dry_run=True)
    assert r_into1.ok is False and r_into1.decision == "deny_multi_mount_or_overlapping_partition"

    # (d) Non-monotonic mutex order -> deny_mutex_order
    r_mut = cns_epic_split.split_epic(repo, "EPIC_910_DEN", into=2, dry_run=True, _force_non_monotonic_mutex=True)
    assert r_mut.ok is False and r_mut.decision == "deny_mutex_order"

    # (e) Active worker claim blocks split -> deny_active_lease_or_split_journal
    epic_mod.set_status(ep, "S1-01", "in_progress", "claiming", agent="w-busy")
    r_lease = cns_epic_split.split_epic(repo, "EPIC_910_DEN", into=2, dry_run=False)
    assert r_lease.ok is False
    assert r_lease.decision == "deny_active_lease_or_split_journal"
    assert any("S1-01" in blk for blk in r_lease.active_leases)
    epic_mod.set_status(ep, "S1-01", "todo", "releasing", clear_agent=True)

    # (f) Cutover order violation -> deny_cutover_order_unsafe
    r_cut = cns_epic_split.split_epic(repo, "EPIC_910_DEN", into=2, dry_run=False, _skip_tombstones_before_cas=True)
    assert r_cut.ok is False and r_cut.decision == "deny_cutover_order_unsafe"

    # (g) Receipt parity corruption during COPY_AND_VERIFY aborts before tombstones/CAS -> deny_receipt_or_acceptance_mismatch
    def _corrupt_readback(rb: dict[str, bytes]) -> None:
        first_k = sorted(rb.keys())[0]
        rb[first_k] = rb[first_k] + b"corrupted"

    r_par = cns_epic_split.split_epic(
        repo, "EPIC_910_DEN", into=2, dry_run=False, _receipt_fault_injector=_corrupt_readback
    )
    assert r_par.ok is False and r_par.decision == "deny_receipt_or_acceptance_mismatch"
    cards_after_abort, _ = epic_mod.load_cards(ep)
    assert cards_after_abort["S1-01"].status == "todo"

    # (h) Active `.splitting_to.json` fence blocks concurrent `set_status` worker claims fail-closed!
    (ep.meta_dir / ".splitting_to.json").write_text(
        json.dumps({"state": "splitting", "read_only": True}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(epic_mod.CnsError, match="splitting_to.json"):
        epic_mod.set_status(ep, "S1-02", "in_progress", "racing claim", agent="w-racer")


# ---------------------------------------------------------------------------
# 3. PRIV-06 Upward Narrowing Redaction (`public` -> `local_private`) & Scope Widening Denial
# ---------------------------------------------------------------------------


def test_priv06_upward_narrowing_redaction_and_downward_widening_denial(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "priv06_split_repo", posture="public")
    (repo / ".cns-local" / "pods" / "priv-pod-1").mkdir(parents=True)
    (repo / ".cns-local" / "pods" / "priv-pod-2").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "privacy:\n"
        "  repo_posture: public\n"
        "storage:\n"
        "  mode: federated_refs\n"
        "  mounts:\n"
        "    priv-pod-1:\n"
        "      backend: git_plain\n"
        "      path: .cns-local/pods/priv-pod-1\n"
        "      default_scope: local_private\n"
        "      epics: []\n"
        "    priv-pod-2:\n"
        "      backend: git_plain\n"
        "      path: .cns-local/pods/priv-pod-2\n"
        "      default_scope: local_private\n"
        "      epics: []\n",
        encoding="utf-8",
    )
    cns_storage.clear_lazy_storage_config_cache()

    pub_dir = repo / "specs" / "EPIC_920_PUB"
    epic_mod.init_epic(pub_dir, "EPIC_920_PUB", "Public Source Epic", light=True)
    pub_ep = epic_mod.load_epic(pub_dir)
    epic_mod.new_card(pub_ep, "S1-01", "Confidential Shard A", "S1")
    epic_mod.new_card(pub_ep, "S1-02", "Confidential Shard B", "S1", depends_on=["S1-01"])

    # Unredacted narrowing fault injection MUST deny (`deny_priv06_unredacted_narrowing`).
    r_leak = cns_epic_split.split_epic(
        repo,
        "EPIC_920_PUB",
        into=2,
        target_mounts=["priv-pod-1", "priv-pod-2"],
        dry_run=True,
        _force_unredacted_narrowing=True,
    )
    assert r_leak.ok is False
    assert r_leak.decision == "deny_priv06_unredacted_narrowing"

    # Real upward split (`public` -> `local_private`) redacts every reference on `E_src` to `private-ref:<sha8>`.
    res = cns_epic_split.split_epic(
        repo,
        "EPIC_920_PUB",
        into=2,
        target_mounts=["priv-pod-1", "priv-pod-2"],
        card_partitions=[["S1-01"], ["S1-02"]],
        dry_run=False,
    )
    assert res.ok is True, res.reason
    child_ids = [c.child_epic_id for c in res.children]
    assert child_ids == ["EPIC_920_S01", "EPIC_920_S02"]
    assert all(tok.startswith("private-ref:") for tok in res.split_children_barrier)

    # Zero plaintext private child IDs or private mount IDs appear anywhere in public `EPIC_920_PUB`!
    for fpath in pub_dir.rglob("*"):
        if fpath.is_file():
            txt = fpath.read_text(encoding="utf-8", errors="replace")
            for secret_tok in ("EPIC_920_S01", "EPIC_920_S02", "priv-pod-1", "priv-pod-2"):
                assert secret_tok not in txt, f"Leaked {secret_tok!r} in public file {fpath}"

    # Public epic passes strict schema + PRIV-06 validation with zero errors.
    val_rep = epic_mod.validate(pub_ep)
    assert val_rep.ok is True, val_rep.errors

    # Non-interference on `moved_follow`: public viewer sees `None`, cleared viewer sees live private status!
    ch1_ep = epic_mod.load_epic(epic_mod.find_epic_folder(repo, "EPIC_920_S01"))
    epic_mod.set_status(ch1_ep, "S1-01", "done", "completed privately")
    pub_cards, _ = epic_mod.load_cards(pub_ep)
    pub_viewer = cns_storage.ViewerContext.public_only()
    owner_viewer = cns_storage.ViewerContext.local_cli()
    assert epic_mod.moved_follow(pub_ep, pub_cards, viewer=pub_viewer, repo_root=repo)["S1-01"] is None
    assert epic_mod.moved_follow(pub_ep, pub_cards, viewer=owner_viewer, repo_root=repo)["S1-01"] == "done"

    # Reverse direction (`local_private` -> `public` default mount) MUST be denied (`deny_policy_pin_or_scope_widening`)!
    epic_mod.new_card(ch1_ep, "S1-09", "Extra private card", "S1")
    r_widen = cns_epic_split.split_epic(
        repo,
        "EPIC_920_S01",
        into=2,
        target_mounts=["default", "default"],
        dry_run=True,
    )
    assert r_widen.ok is False
    assert r_widen.decision == "deny_policy_pin_or_scope_widening"


# ---------------------------------------------------------------------------
# 4. `wake_on.epic_complete` `split_children` Barrier (`cns_triggers.py`)
# ---------------------------------------------------------------------------


def test_wake_on_epic_complete_honors_split_children_barrier_and_cli(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "barrier_repo", posture="public")
    src_dir = repo / "specs" / "EPIC_930_BAR"
    wait_dir = repo / "specs" / "EPIC_931_WTR"
    epic_mod.init_epic(src_dir, "EPIC_930_BAR", "Barrier Source", light=True)
    epic_mod.init_epic(wait_dir, "EPIC_931_WTR", "Barrier Waiter", light=True)
    src_ep = epic_mod.load_epic(src_dir)
    wait_ep = epic_mod.load_epic(wait_dir)

    epic_mod.new_card(src_ep, "S1-01", "Part 1", "S1")
    epic_mod.new_card(src_ep, "S1-02", "Part 2", "S1")
    epic_mod.new_card(wait_ep, "S1-01", "Wake after full split completes", "S1", status="deferred")
    _patch_card_frontmatter(wait_ep, "S1-01", wake_on={"epic_complete": "EPIC_930_BAR"})

    # Invoke real CLI `epic.py epic split EPIC_930_BAR --into 2 --apply --json`.
    cli_proc = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK / "epic.py"),
            "epic",
            "split",
            "EPIC_930_BAR",
            "--into",
            "2",
            "--apply",
            "--repo",
            str(repo),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_proc.returncode == 0, cli_proc.stderr or cli_proc.stdout
    cli_out = json.loads(cli_proc.stdout)
    assert cli_out["ok"] is True
    assert cli_out["applied"] is True
    child_a, child_b = [c["child_epic_id"] for c in cli_out["children"]]

    # Immediately after split, all cards on EPIC_930_BAR are `moved` (closed),
    # MUST NOT wake EPIC_931_WTR/S1-01 while child epics are still `todo`!
    scan_0 = cns_triggers.scan_repo_wake_triggers(repo, today=date(2026, 12, 28))
    assert scan_0["woken_candidates"] == []
    assert len(scan_0["waiting_triggers"]) == 1
    assert "split_children 0/2 complete" in scan_0["waiting_triggers"][0]["summary"]

    # Complete first child epic only -> barrier STILL holds (`1/2 complete`).
    ep_a = epic_mod.load_epic(epic_mod.find_epic_folder(repo, child_a))
    cards_a, _ = epic_mod.load_cards(ep_a)
    for cid in cards_a:
        epic_mod.set_status(ep_a, cid, "done", "done shard a")

    scan_1 = cns_triggers.scan_repo_wake_triggers(repo, today=date(2026, 12, 28))
    assert scan_1["woken_candidates"] == []
    assert "split_children 1/2 complete" in scan_1["waiting_triggers"][0]["summary"]

    # Complete second child epic -> barrier opens and surfaces ready_to_wake!
    ep_b = epic_mod.load_epic(epic_mod.find_epic_folder(repo, child_b))
    cards_b, _ = epic_mod.load_cards(ep_b)
    for cid in cards_b:
        epic_mod.set_status(ep_b, cid, "done", "done shard b")

    scan_2 = cns_triggers.scan_repo_wake_triggers(repo, today=date(2026, 12, 28))
    assert len(scan_2["woken_candidates"]) == 1
    assert scan_2["woken_candidates"][0]["card_id"] == "S1-01"
    assert "split_children 2/2 complete" in scan_2["woken_candidates"][0]["summary"]


# ---------------------------------------------------------------------------
# 5. `PathRadixTrie` (`path:*` + `symbol:*`) DAG-Wavefront `cns pod plan` & `recommended_splits`
# ---------------------------------------------------------------------------


def test_pod_plan_dag_wavefronts_symbol_trie_and_recommended_splits(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "wavefront_plan_repo", posture="private_team")

    # Build 3 epics with disjoint file paths to test pure DAG-wavefront co-location / anti-colocation,
    # PLUS 2 epics overlapping purely on `symbol:Lean.Kernel.*` (without colliding with `path:Lean/Kernel/check`).
    epics_fixture = [
        # Producer (wf=0, depth=3) -> Zero-slack Consumer (wf=1, depth=2): MUST co-locate on same pod!
        {
            "id": "EPIC_101_PRD",
            "cards": [
                {"id": "S1-01", "owns_paths": ["src/compiler/ir.py"], "deps": []},
                {"id": "S1-02", "owns_paths": ["src/compiler/opt.py"], "deps": ["S1-01"]},
                {"id": "S1-03", "owns_paths": ["src/compiler/emit.py"], "deps": ["S1-02"]},
            ],
        },
        {
            "id": "EPIC_102_CNS",
            "cards": [
                {"id": "S1-01", "owns_paths": ["src/runtime/vm.py"], "deps": ["EPIC_101_PRD/S1-03"]},
                {"id": "S1-02", "owns_paths": ["src/runtime/jit.py"], "deps": ["S1-01"]},
            ],
        },
        # Independent same-wavefront (wf=0) sibling with disjoint paths: MUST anti-colocate onto the OTHER pod!
        {
            "id": "EPIC_103_SIB",
            "cards": [
                {"id": "S1-01", "owns_paths": ["path:Lean/Kernel/check"], "deps": []},
                {"id": "S1-02", "owns_paths": ["src/ui/dashboard.ts"], "deps": []},
                {"id": "S1-03", "owns_paths": ["src/ui/charts.ts"], "deps": []},
            ],
        },
    ]

    for spec in epics_fixture:
        ed = repo / "specs" / spec["id"]
        epic_mod.init_epic(ed, spec["id"], spec["id"], light=True)
        ep_o = epic_mod.load_epic(ed)
        for c in spec["cards"]:
            epic_mod.new_card(ep_o, c["id"], f"Card {c['id']}", "S1", depends_on=c["deps"], owns_paths=c["owns_paths"])

    plan_res = cns_pods.plan_pods(repo, target_agents=2500, pods=2, max_agents_per_pod=200, strategy="balanced")
    assert plan_res["ok"] is True
    pl = plan_res["plan"]
    assert pl["epic_wavefronts"]["EPIC_101_PRD"] == 0
    assert pl["epic_wavefronts"]["EPIC_103_SIB"] == 0
    assert pl["epic_wavefronts"]["EPIC_102_CNS"] == 1
    assert ["EPIC_101_PRD", "EPIC_102_CNS"] in pl["zero_slack_chain_edges"]

    pod_of = {eid: a["pod_id"] for a in pl["assignments"] for eid in a["epics"]}
    # Zero-slack sequential chain co-located; independent same-wavefront sibling anti-colocated!
    assert pod_of["EPIC_101_PRD"] == pod_of["EPIC_102_CNS"]
    assert pod_of["EPIC_103_SIB"] != pod_of["EPIC_101_PRD"]
    assert pl["recommended_splits"] == []

    # Symbol namespace overlap via `PathRadixTrie`: `symbol:Lean.Kernel.check` overlaps `symbol:Lean.Kernel.*`
    # while staying disjoint from `path:Lean/Kernel/check` on EPIC_103_SIB!
    for sym_ep_id, sym_pat in (("EPIC_201_SYA", "symbol:Lean.Kernel.check"), ("EPIC_202_SYB", "symbol:Lean.Kernel.*")):
        ed = repo / "specs" / sym_ep_id
        epic_mod.init_epic(ed, sym_ep_id, sym_ep_id, light=True)
        ep_o = epic_mod.load_epic(ed)
        epic_mod.new_card(ep_o, "S1-01", "Sym card", "S1", owns_paths=[sym_pat])

    plan_sym = cns_pods.plan_pods(repo, target_agents=2500, pods=2, max_agents_per_pod=200, strategy="owns_paths")
    pod_of_sym = {eid: a["pod_id"] for a in plan_sym["plan"]["assignments"] for eid in a["epics"]}
    assert pod_of_sym["EPIC_201_SYA"] == pod_of_sym["EPIC_202_SYB"]
    assert plan_sym["plan"]["cross_pod_overlap_pairs"] == 0

    # `recommended_splits` emitted when an epic exceeds `1.5 * max_agents_per_pod` (e.g. max_agents_per_pod=2 -> threshold 3)!
    oversized_dir = repo / "specs" / "EPIC_300_BIG"
    epic_mod.init_epic(oversized_dir, "EPIC_300_BIG", "Oversized Epic", light=True)
    big_ep = epic_mod.load_epic(oversized_dir)
    for i in range(1, 8):
        epic_mod.new_card(big_ep, f"S1-0{i}", f"Big task {i}", "S1")

    plan_big = cns_pods.plan_pods(repo, target_agents=20, pods=2, max_agents_per_pod=4, strategy="balanced")
    recs = plan_big["plan"]["recommended_splits"]
    assert len(recs) == 1
    assert recs[0]["epic_id"] == "EPIC_300_BIG"
    assert recs[0]["card_count"] == 7
    assert recs[0]["recommended_into"] >= 2
    assert "cns epic split EPIC_300_BIG --into" in recs[0]["cli_command"]

    # Also verify >500-card threshold triggers even when `1.5 * max_agents_per_pod` is higher (e.g. 600).
    synthetic_505 = [{"epic_id": "EPIC_505_HUG", "card_count": 505, "current_mount": "default"}]
    recs_505 = cns_pods._compute_recommended_splits(synthetic_505, max_agents_per_pod=400, pod_ids=["pod-1", "pod-2"])
    assert len(recs_505) == 1
    assert recs_505[0]["epic_id"] == "EPIC_505_HUG"
    assert any("exceeds_500_cards" in r for r in recs_505[0]["reasons"])


def test_epic_split_lazy_import_and_mutating_classification(tmp_path: Path) -> None:
    assert epic_mod._is_cli_command_mutating(argparse.Namespace(cmd="epic", epic_cmd="split", apply=False, dry_run=False)) is False
    assert epic_mod._is_cli_command_mutating(argparse.Namespace(cmd="epic", epic_cmd="split", apply=True, dry_run=True)) is False
    assert epic_mod._is_cli_command_mutating(argparse.Namespace(cmd="epic", epic_cmd="split", apply=True, dry_run=False)) is True

    repo = _init_repo(tmp_path, "lazy_startup_repo")
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(FRAMEWORK)!r}); "
        "import epic; "
        f"epic.build_parser(_pre_repo_root=None, _argv=['ready', '--repo', {str(repo)!r}]); "
        "assert 'cns_epic_split' not in sys.modules, 'cns_epic_split eagerly imported!'; "
        "assert 'cns_pods' not in sys.modules, 'cns_pods eagerly imported!'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout
