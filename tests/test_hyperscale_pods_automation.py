"""Comprehensive tests for EPIC_069_A2A / S3-06-01:
  - Exhaustive 2^8 = 256-state Lean #107 (`PodLifecycleGateMatrix.lean`) parity
  - `validate_pods_config()` schema validation
  - `plan_pods`: Tier 0 (`10`), Tier 1 (`250`), Tier 2 (`2500`) + balanced epic
    partition minimizing cross-pod `owns_paths` overlap
  - Zero-mock multi-pod E2E:
      * `bootstrap --dry-run` performs zero mutations
      * `bootstrap --apply` creates bare `reftable`/fallback mirrors, updates
        `cns/cns_repo_config.yaml`, preserves human privacy pins, and relocates
        assigned epics cleanly
      * Tampered human privacy pin fails closed (`deny_policy_pin_tampered`)
      * `doctor` reports all healthy
      * `drain pod-2 --to-pod pod-1 --apply` moves epics with 100% SHA-256
        parity and pauses `pod-2`
      * `drain pod-1 --to-pod default --apply` collapses cleanly back to
        `git_plain` without deleting mirrors/files
      * Active claim lease blocks drain fail-closed (`deny_active_lease`)
  - CLI `_is_cli_command_mutating` classification for `cns pod`
  - Tier-0 zero overhead check proving `cns_pods` is NOT imported on normal startup
"""

from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_config  # noqa: E402
import cns_pods  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_storage.clear_lazy_storage_config_cache()
    yield
    cns_storage.clear_lazy_storage_config_cache()


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def _create_multi_epic_repo(
    tmp_path: Path,
    name: str = "pods_e2e_repo",
    *,
    epics: list[dict[str, Any]] | None = None,
    posture: str = "private_team",
) -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Pods Tester")
    _git(repo, "config", "user.email", "pods@example.com")

    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "privacy:\n"
        f"  repo_posture: {posture}\n",
        encoding="utf-8",
    )

    spec_list = epics or [
        {
            "id": "EPIC_001_ALP",
            "title": "Alpha Auth",
            "cards": [
                {"id": "A-01", "owns_paths": ["src/auth/tokens.py"], "status": "todo"},
                {"id": "A-02", "owns_paths": ["src/auth/session.py"], "status": "todo"},
            ],
        },
        {
            "id": "EPIC_002_BET",
            "title": "Beta Auth Overlap",
            "cards": [
                {"id": "B-01", "owns_paths": ["src/auth/tokens.py"], "status": "todo"},
            ],
        },
        {
            "id": "EPIC_003_GAM",
            "title": "Gamma Billing",
            "cards": [
                {"id": "G-01", "owns_paths": ["src/billing/invoice.py"], "status": "todo"},
                {"id": "G-02", "owns_paths": ["src/billing/tax.py"], "status": "todo"},
            ],
        },
        {
            "id": "EPIC_004_DEL",
            "title": "Delta Search",
            "cards": [
                {"id": "D-01", "owns_paths": ["src/search/index.py"], "status": "todo"},
            ],
        },
    ]

    for ep in spec_list:
        eid = ep["id"]
        ep_dir = repo / "specs" / eid
        work_dir = ep_dir / "_cns" / "work"
        work_dir.mkdir(parents=True, exist_ok=True)
        (ep_dir / "_cns" / "EPIC.md").write_text(
            "---\n"
            f"id: {eid}\n"
            f'title: "{ep["title"]}"\n'
            "status: active\n"
            "supersedes: []\n"
            "superseded_by: []\n"
            "---\n",
            encoding="utf-8",
        )
        for card in ep["cards"]:
            cid = card["id"]
            st = card.get("status", "todo")
            owner_line = f"owner: {card['owner']}\n" if card.get("owner") else ""
            owns_yaml = json.dumps(card.get("owns_paths") or [])
            (work_dir / f"{cid}.md").write_text(
                "---\n"
                f"id: {cid}\n"
                f'title: "Card {cid}"\n'
                f"status: {st}\n"
                f"{owner_line}"
                f"owns_paths: {owns_yaml}\n"
                "---\n\n"
                f"# {cid}\n",
                encoding="utf-8",
            )

    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "initial multi-epic fixture")
    return repo


def _reference_gate_model(
    privacy_pin_valid: bool,
    topology_valid: bool,
    mirror_healthy: bool,
    epic_partition_unique: bool,
    no_active_leases: bool,
    parity_verified: bool,
    cutover_atomic: bool,
    no_destructive_cleanup: bool,
) -> str:
    if not privacy_pin_valid:
        return "deny_policy_pin_tampered"
    if not topology_valid:
        return "deny_invalid_topology"
    if not mirror_healthy:
        return "deny_mirror_unhealthy"
    if not epic_partition_unique:
        return "deny_split_epic_assignment"
    if not no_active_leases:
        return "deny_active_lease"
    if not parity_verified:
        return "deny_parity_mismatch"
    if not cutover_atomic:
        return "deny_cutover_not_atomic"
    if not no_destructive_cleanup:
        return "deny_destructive_cleanup"
    return "allow_lifecycle_op"


def test_lean_107_pod_lifecycle_gate_exhaustive_256_states() -> None:
    seen: set[str] = set()
    for bits in itertools.product((False, True), repeat=8):
        actual = cns_pods.evaluate_pod_lifecycle_gate(*bits)
        expected = _reference_gate_model(*bits)
        assert actual == expected, f"Mismatch for {bits}: {actual} != {expected}"
        assert actual in cns_pods.POD_LIFECYCLE_GATE_DECISIONS
        seen.add(actual)
        if actual == "allow_lifecycle_op":
            assert all(bits)
        else:
            assert not all(bits)
    assert seen == set(cns_pods.POD_LIFECYCLE_GATE_DECISIONS)

    lean_path = ROOT / "formal" / "lean" / "CnsFormal" / "PodLifecycleGateMatrix.lean"
    lean_text = lean_path.read_text(encoding="utf-8")
    assert "sorry" not in lean_text
    assert "axiom " not in lean_text
    for ctor in cns_pods.POD_LIFECYCLE_GATE_DECISIONS:
        assert f"| {ctor}" in lean_text


def test_validate_pods_config_schema() -> None:
    assert cns_config.validate_pods_config({}) == []
    assert cns_config.validate_pods_config({"pods": {}}) == []
    assert (
        cns_config.validate_pods_config(
            {
                "pods": {
                    "enabled": True,
                    "strategy": "balanced",
                    "target_agents": 2500,
                    "max_agents_per_pod": 200,
                    "mirror_root": ".cns-local/pod-mirrors",
                    "topology": "tiered_5",
                    "pods": ["pod-1", {"id": "pod-2"}],
                }
            }
        )
        == []
    )
    assert (
        cns_config.validate_pods_config(
            {"pods": {"pods": {"pod-1": {"mirror_path": "/tmp/m"}}}}
        )
        == []
    )
    errs = cns_config.validate_pods_config(
        {
            "pods": {
                "enabled": "yes",
                "strategy": "random_invalid",
                "target_agents": 0,
                "topology": "star",
                "bogus": True,
            }
        }
    )
    assert len(errs) >= 4


def test_plan_tiers_and_balanced_overlap_minimizing_partition(tmp_path: Path) -> None:
    repo = _create_multi_epic_repo(tmp_path, "plan_repo")

    p10 = cns_pods.plan_pods(repo, target_agents=10)
    assert p10["ok"] is True
    assert p10["plan"]["recommended_tier"] == 0
    assert p10["plan"]["recommended_mode"] == "git_plain"
    assert p10["plan"]["recommended_pods"] == 1
    assert p10["plan"]["assignments"] == []

    p250 = cns_pods.plan_pods(repo, target_agents=250)
    assert p250["ok"] is True
    assert p250["plan"]["recommended_tier"] == 1
    assert p250["plan"]["recommended_mode"] == "git_indexed"
    assert p250["plan"]["recommended_pods"] == 1
    assert p250["plan"]["assignments"] == []

    p2500 = cns_pods.plan_pods(repo, target_agents=2500, pods=2, strategy="balanced")
    assert p2500["ok"] is True
    pl = p2500["plan"]
    assert pl["recommended_tier"] == 2
    assert pl["recommended_mode"] == "federated_refs"
    assert pl["recommended_pods"] == 2
    assert pl["cross_pod_overlap_pairs"] == 0

    assigned_all = [eid for a in pl["assignments"] for eid in a["epics"]]
    assert sorted(assigned_all) == ["EPIC_001_ALP", "EPIC_002_BET", "EPIC_003_GAM", "EPIC_004_DEL"]
    # Overlapping auth epics MUST land in the same pod.
    pod_of = {eid: a["pod_id"] for a in pl["assignments"] for eid in a["epics"]}
    assert pod_of["EPIC_001_ALP"] == pod_of["EPIC_002_BET"]


def test_bootstrap_dry_run_is_non_mutating(tmp_path: Path) -> None:
    repo = _create_multi_epic_repo(tmp_path, "dry_run_repo")
    cfg_before = (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")

    res = cns_pods.bootstrap_pods(repo, target_agents=2500, pods=2, apply=False)
    assert res["ok"] is True
    assert res["applied"] is False
    assert res["dry_run"] is True
    assert res["pods_created"] == []
    assert res["relocated_epics"] == []
    assert len(res["would_relocate"]) == 4

    assert (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8") == cfg_before
    assert not (repo / ".cns-local" / "pod-mirrors").exists()
    assert not (repo / ".cns-local" / "pods").exists()


def test_bootstrap_tampered_privacy_pin_fails_closed(tmp_path: Path) -> None:
    repo = _create_multi_epic_repo(tmp_path, "pin_repo", posture="private_team")
    # Establish valid human pin.
    pin_res = cns_privacy.pin_repo_privacy_posture(repo, "private_team")
    assert pin_res["ok"] is True

    # Tamper with repo config privacy block.
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    res = cns_pods.bootstrap_pods(repo, target_agents=2500, pods=2, apply=True)
    assert res["ok"] is False
    assert res["decision"] == "deny_policy_pin_tampered"
    assert not (repo / ".cns-local" / "pod-mirrors").exists()


def test_full_e2e_bootstrap_doctor_drain_and_collapse_undo(tmp_path: Path) -> None:
    repo = _create_multi_epic_repo(tmp_path, "e2e_repo", posture="private_team")
    pin_res = cns_privacy.pin_repo_privacy_posture(repo, "private_team")
    assert pin_res["ok"] is True
    ledger_before = Path(pin_res["ledger_path"]).read_text(encoding="utf-8")

    # 1. Bootstrap 2 pods with mirror creation + epic relocation.
    boot = cns_pods.bootstrap_pods(repo, target_agents=2500, pods=2, strategy="balanced", apply=True)
    assert boot["ok"] is True, boot
    assert boot["applied"] is True
    assert len(boot["pods_created"]) == 2
    assert len(boot["relocated_epics"]) == 4

    # Human privacy pin MUST remain valid and untouched.
    assert Path(pin_res["ledger_path"]).read_text(encoding="utf-8") == ledger_before
    pin_after = cns_privacy.verify_repo_privacy_pin(repo)
    assert pin_after["valid"] is True

    # Bare mirrors exist on disk under portable repo-relative paths (zero host absolute paths in config).
    for created in boot["pods_created"]:
        assert not Path(created["mirror_path"]).is_absolute()
        assert not Path(created["mount_path"]).is_absolute()
        assert (repo / created["mirror_path"] / "HEAD").is_file()
    cfg_raw = (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    assert str(repo.resolve()) not in cfg_raw

    # 2. Doctor reports all healthy.
    doc = cns_pods.doctor_pods(repo)
    assert doc["ok"] is True
    assert doc["healthy"] is True
    assert doc["privacy_pin_valid"] is True
    assert len(doc["pods"]) == 2
    assert all(p["healthy"] for p in doc["pods"])

    # 3. Drain pod-2 -> pod-1 with 100% SHA-256 parity and pause pod-2.
    drain_2 = cns_pods.drain_pod(repo, "pod-2", to_pod="pod-1", apply=True)
    assert drain_2["ok"] is True, drain_2
    assert drain_2["pod_paused"] is True
    assert drain_2["collapsed_to_mode"] is None
    assert len(drain_2["moved_epics"]) >= 1
    for mv in drain_2["moved_epics"]:
        assert mv["source_manifest_sha256"] == mv["target_manifest_sha256"]
        assert mv["verified_count"] == mv["object_count"]

    doc_after_d2 = cns_pods.doctor_pods(repo)
    states = {p["pod_id"]: p["state"] for p in doc_after_d2["pods"]}
    assert states["pod-2"] == "paused"
    assert states["pod-1"] == "healthy"
    ep_counts = {p["pod_id"]: p["epic_count"] for p in doc_after_d2["pods"]}
    assert ep_counts["pod-2"] == 0
    assert ep_counts["pod-1"] == 4

    # 4. Collapse/undo pod-1 -> default reverts storage.mode cleanly to git_plain (zero deletions).
    drain_1 = cns_pods.drain_pod(repo, "pod-1", to_pod="default", apply=True)
    assert drain_1["ok"] is True, drain_1
    assert drain_1["collapsed_to_mode"] == "git_plain"
    assert len(drain_1["moved_epics"]) == 4

    cfg_after = cns_config.load_repo_config(repo_root=repo)
    assert cfg_after["storage"]["mode"] == "git_plain"
    assert cfg_after["pods"]["enabled"] is False
    # Mirrors remain intact (zero autonomous deletions).
    for created in boot["pods_created"]:
        assert (repo / created["mirror_path"]).is_dir()


def test_active_lease_blocks_drain_fail_closed(tmp_path: Path) -> None:
    repo = _create_multi_epic_repo(
        tmp_path,
        "lease_block_repo",
        epics=[
            {
                "id": "EPIC_001_ACT",
                "title": "Active Claim Epic",
                "cards": [
                    {
                        "id": "C-01",
                        "status": "in_progress",
                        "owner": "worker-9",
                        "owns_paths": ["src/active.py"],
                    }
                ],
            }
        ],
    )
    # Bootstrap WITHOUT relocating first so mount exists cleanly.
    boot = cns_pods.bootstrap_pods(
        repo,
        target_agents=2500,
        pods=2,
        relocate_epics=False,
        apply=True,
    )
    assert boot["ok"] is True

    # Manually bind EPIC_001_ACT on pod-1 by updating status to todo, relocating, then setting in_progress.
    card_path = repo / "specs" / "EPIC_001_ACT" / "_cns" / "work" / "C-01.md"
    orig_text = card_path.read_text(encoding="utf-8")
    card_path.write_text(
        orig_text.replace("status: in_progress\nowner: worker-9\n", "status: todo\n"),
        encoding="utf-8",
    )
    rel_res = cns_pods.cns_storage_relocate.relocate_mount(
        repo, "EPIC_001_ACT", to_mount="pod-1", dry_run=False
    )
    assert rel_res.ok is True

    # Re-activate claim directly on target pod mount.
    pod1_card = repo / ".cns-local" / "pods" / "pod-1" / "specs" / "EPIC_001_ACT" / "_cns" / "work" / "C-01.md"
    pod1_card.write_text(orig_text, encoding="utf-8")

    drain = cns_pods.drain_pod(repo, "pod-1", to_pod="default", apply=True)
    assert drain["ok"] is False
    assert drain["decision"] == "deny_active_lease"
    assert drain["blocked_epic"] == "EPIC_001_ACT"
    assert drain["active_leases"]


def test_cli_mutating_classification_for_pod() -> None:
    assert epic._is_cli_command_mutating(argparse.Namespace(cmd="pod", pod_cmd="plan")) is False
    assert epic._is_cli_command_mutating(argparse.Namespace(cmd="pod", pod_cmd="doctor")) is False
    assert epic._is_cli_command_mutating(argparse.Namespace(cmd="pod", pod_cmd="bootstrap", apply=False)) is False
    assert epic._is_cli_command_mutating(argparse.Namespace(cmd="pod", pod_cmd="bootstrap", apply=True)) is True
    assert epic._is_cli_command_mutating(argparse.Namespace(cmd="pod", pod_cmd="drain", apply=False)) is False
    assert epic._is_cli_command_mutating(argparse.Namespace(cmd="pod", pod_cmd="drain", apply=True)) is True
    assert epic._is_cli_command_mutating(argparse.Namespace(cmd="pod", pod_cmd="rebalance", apply=False)) is False
    assert epic._is_cli_command_mutating(argparse.Namespace(cmd="pod", pod_cmd="rebalance", apply=True)) is True


def test_cli_pod_plan_doctor_and_site_lazy_allowlist(tmp_path: Path) -> None:
    import cns_site  # noqa: PLC0415

    assert cns_site._lazy_import_framework_module("cns_pods") is cns_pods

    repo = _create_multi_epic_repo(tmp_path, "cli_pod_repo")
    plan_proc = subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), "pod", "plan", "--repo", str(repo), "--agents", "2500", "--pods", "2", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert plan_proc.returncode == 0, plan_proc.stderr or plan_proc.stdout
    plan_data = json.loads(plan_proc.stdout)
    assert plan_data["ok"] is True
    assert plan_data["plan"]["recommended_tier"] == 2
    assert plan_data["plan"]["recommended_pods"] == 2

    doc_proc = subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), "pod", "doctor", "--repo", str(repo), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert doc_proc.returncode == 0, doc_proc.stderr or doc_proc.stdout
    doc_data = json.loads(doc_proc.stdout)
    assert doc_data["ok"] is True
    assert doc_data["healthy"] is True


def test_mirror_root_traversal_symlink_and_priv06_scope_filtering(tmp_path: Path) -> None:
    repo = _create_multi_epic_repo(tmp_path, "sec_pods_repo")
    # Seed a local_private epic alongside the public/repo_private ones
    priv_ep = repo / "specs" / "EPIC_999_SECRET"
    (priv_ep / "_cns" / "work").mkdir(parents=True)
    (priv_ep / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_999_SECRET\nstatus: active\nvisibility: local_private\nscope: Hidden\n---\n# Secret\n",
        encoding="utf-8",
    )
    (priv_ep / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Hidden card\nstatus: todo\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )

    # 1. Path traversal, tilde, outside-repo, .git, and symlink escapes all fail closed
    outside = tmp_path / "outside_escape"
    outside.mkdir()
    sym_link = repo / ".cns-local" / "sym_mirrors"
    sym_link.parent.mkdir(parents=True, exist_ok=True)
    sym_link.symlink_to(outside)

    for bad_mr in ("../outside_escape", "~/mirrors", str(outside), ".git/mirrors", ".cns-local/sym_mirrors"):
        r_plan = cns_pods.plan_pods(repo, target_agents=2500, pods=2, mirror_root=bad_mr)
        assert r_plan["ok"] is False, f"Expected denial for mirror_root={bad_mr!r}"
        assert r_plan["decision"] == "deny_invalid_topology"
        r_boot = cns_pods.bootstrap_pods(repo, target_agents=2500, pods=2, mirror_root=bad_mr, apply=True)
        assert r_boot["ok"] is False
        assert r_boot["applied"] is False

    # 2. Public viewer never sees local_private epic IDs in plan_pods or doctor_pods
    pub_viewer = cns_storage.ViewerContext.public_only()
    pub_plan = cns_pods.plan_pods(repo, target_agents=2500, pods=2, viewer=pub_viewer)
    assert pub_plan["ok"] is True
    pub_assigned = [eid for a in pub_plan["plan"]["assignments"] for eid in a["epics"]]
    assert "EPIC_999_SECRET" not in pub_assigned

    # 3. Bootstrap with active claim fails closed BEFORE creating any mirrors or mutating config
    cfg_before = (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    busy_card = sorted((repo / "specs" / "EPIC_001_ALP" / "_cns" / "work").glob("*.md"))[0]
    busy_orig = busy_card.read_text(encoding="utf-8")
    busy_card.write_text(busy_orig.replace("status: todo", "status: in_progress\nowner: worker-1"), encoding="utf-8")
    r_busy = cns_pods.bootstrap_pods(repo, target_agents=2500, pods=2, apply=True)
    assert r_busy["ok"] is False
    assert r_busy["applied"] is False
    assert r_busy["decision"] == "deny_active_lease"
    assert not (repo / ".cns-local" / "pod-mirrors").exists()
    assert (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8") == cfg_before
    busy_card.write_text(busy_orig, encoding="utf-8")

    # 4. After successful bootstrap, Tier < 2 downgrade via bootstrap_pods fails closed while pods own epics,
    #    and public doctor_pods sees federated_refs mode without leaking EPIC_999_SECRET
    boot_ok = cns_pods.bootstrap_pods(repo, target_agents=2500, pods=2, apply=True)
    assert boot_ok["ok"] is True, boot_ok
    downgrade = cns_pods.bootstrap_pods(repo, target_agents=10, apply=True)
    assert downgrade["ok"] is False
    assert downgrade["applied"] is False
    assert downgrade["decision"] == "deny_invalid_topology"

    pub_doc = cns_pods.doctor_pods(repo, viewer=pub_viewer)
    assert pub_doc["ok"] is True
    assert pub_doc["mode"] == "federated_refs"
    all_pub_doc_epics = [eid for p in pub_doc["pods"] for eid in p["epics"]]
    assert "EPIC_999_SECRET" not in all_pub_doc_epics


def test_tier0_zero_overhead_cns_pods_not_imported_on_startup(tmp_path: Path) -> None:
    repo = _create_multi_epic_repo(tmp_path, "tier0_startup_repo")
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(FRAMEWORK)!r}); "
        "import epic; "
        f"p = epic.build_parser(_pre_repo_root=None, _argv=['ready', '--repo', {str(repo)!r}]); "
        "assert 'cns_pods' not in sys.modules, 'cns_pods eagerly imported!'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
