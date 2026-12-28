"""Plane 1 Cross-Seam & Cross-Epic Remediation Regression Suite (`S5-03`).

Covers every Plane 1 finding (`P1-01`..`P1-04`, `P1-06`..`P1-08`, `P1-10`..`P1-12`)
plus cross-plane storage/pod privacy findings (`P2-05`, `P2-06`) across owned
Storage SPI, Epic Split, Backlog, Proof, Multi-Pod, Pod Failover, Scale, and
Worktree modules.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping
from unittest import mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"

for p in (ROOT, FRAMEWORK, SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import check_cns_invariants as inv  # noqa: E402
import cns_backlog  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_cortex  # noqa: E402
import cns_epic_split  # noqa: E402
import cns_multipod  # noqa: E402
import cns_pods  # noqa: E402
import cns_privacy  # noqa: E402
import cns_proof  # noqa: E402
import cns_remote_lease_provider  # noqa: E402
import cns_scale  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_relocate  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import cns_worktree  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_git_repo(repo: Path, *, posture: str = "private_team", extra_cfg: Mapping[str, Any] | None = None) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n.eos-local/\n.eos-board/\n", encoding="utf-8")
    cfg: dict[str, Any] = {
        "project": "Plane1Test",
        "privacy": {"repo_posture": posture},
    }
    if extra_cfg:
        cfg.update(extra_cfg)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    cns_storage.clear_lazy_storage_config_cache()
    return repo


def _write_epic_and_cards(
    base_root: Path,
    epic_id: str,
    cards: list[tuple[str, dict[str, Any], str]],
    *,
    epic_meta_extra: Mapping[str, Any] | None = None,
) -> Path:
    ep_dir = base_root / "specs" / epic_id
    cns_dir = ep_dir / "_cns"
    work_dir = cns_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    ep_fm: dict[str, Any] = {
        "id": epic_id,
        "title": f"Test {epic_id}",
        "status": "active",
        "scope": f"Scope for {epic_id}",
        "supersedes": [],
        "superseded_by": [],
        "tracked_by": ["_cns/STATE.md"],
        "open_items": [],
    }
    if epic_meta_extra:
        ep_fm.update(epic_meta_extra)
    (cns_dir / "EPIC.md").write_text(
        f"---\n{yaml.safe_dump(ep_fm, sort_keys=False).strip()}\n---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    (cns_dir / "DECISIONS.md").write_text(f"# {epic_id} Decisions\n", encoding="utf-8")
    (cns_dir / "STATE.md").write_text(f"# {epic_id} State\n", encoding="utf-8")

    for cid, extra_fm, body_tail in cards:
        fm: dict[str, Any] = {
            "id": cid,
            "title": f"Card {cid}",
            "kind": "task",
            "stage": cid.split("-")[0],
            "status": "todo",
            "priority": 10,
            "depends_on": [],
            "decisions": [],
            "spec": ["001_000_TST §1"],
            "evidence": [],
            "owns_paths": [f"src/{cid.lower()}.py"],
            "created": "2026-12-27",
            "created_by": "owner",
            "updated": "2026-12-27",
        }
        fm.update(extra_fm)
        body = body_tail or (
            f"# {cid} — Card {cid}\n\n"
            "## Scope\n\nTest scope.\n\n"
            "## Acceptance\n\n1. Acceptance check.\n\n"
            "## Key facts\n\n- None.\n\n"
            "## History\n\n- 2026-12-27 — created (todo).\n\n"
            "## Remaining\n\nnone\n"
        )
        (work_dir / f"{cid}.md").write_text(
            f"---\n{yaml.safe_dump(fm, sort_keys=False).strip()}\n---\n\n{body}",
            encoding="utf-8",
        )
    return ep_dir


# ---------------------------------------------------------------------------
# 1. P1-01: PRIV-06 narrowed `private-ref:<sha8>` stubs in backlog & proof
# ---------------------------------------------------------------------------


def test_p1_01_priv06_narrowed_private_ref_stubs_backlog_and_proof_lineage(tmp_path: Path) -> None:
    priv_mount_dir = tmp_path / "priv_mount"
    priv_mount_dir.mkdir(parents=True, exist_ok=True)
    repo = _init_git_repo(
        tmp_path / "repo",
        posture="public",
        extra_cfg={
            "storage": {
                "mounts": {
                    "priv_vault": {
                        "backend": "git_plain",
                        "path": str(priv_mount_dir),
                        "default_scope": "repo_private",
                        "epics": [],
                    }
                }
            }
        },
    )
    src_ep_dir = _write_epic_and_cards(
        repo,
        "EPIC_001_SRC",
        [
            ("S1-01", {}, ""),
            ("S2-01", {}, ""),
        ],
    )
    # Stamp a verified origin receipt bound to EPIC_001_SRC / S1-01
    ev_dir = src_ep_dir / "_cns" / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    receipt_text = (
        "# SwarmCNS Verify Receipt v2\n"
        "epic: EPIC_001_SRC\n"
        "card: S1-01\n"
        "exit_code: 0\n"
        "verdict: PASS\n"
    )
    rcpt_file = ev_dir / "verify-S1-01.log"
    rcpt_file.write_text(receipt_text, encoding="utf-8")
    rcpt_sha = hashlib.sha256(receipt_text.encode("utf-8")).hexdigest()

    split_res = cns_epic_split.split_epic(
        repo,
        "EPIC_001_SRC",
        into=2,
        target_mounts=["priv_vault", "priv_vault"],
        dry_run=False,
    )
    assert split_res.ok is True, split_res.reason
    child_1 = split_res.children[0].child_epic_id
    child_1_card = split_res.children[0].card_ids[0]

    # Source card has `status: moved, moved_to: private-ref:<sha8>`
    src_ep = epic_mod.load_epic(src_ep_dir)
    src_cards, _ = epic_mod.load_cards(src_ep)
    expected_tok = cns_privacy.private_ref_token(f"{child_1}/{child_1_card}")
    assert src_cards[child_1_card].status == "moved"
    assert src_cards[child_1_card].opt("moved_to") == expected_tok

    # 1. validate_epic_promotion_links passes on BOTH source epic and narrowed child epic!
    errs_src, _ = cns_backlog.validate_epic_promotion_links(src_ep, src_cards, repo_root=repo)
    assert errs_src == []

    child_ep = epic_mod.load_epic(priv_mount_dir / "specs" / child_1, repo_root=repo)
    child_cards, _ = epic_mod.load_cards(child_ep)
    errs_child, _ = cns_backlog.validate_epic_promotion_links(child_ep, child_cards, repo_root=repo)
    assert errs_child == []

    # 2. audit_backlog_reconciliation passes for BOTH full local_cli viewer AND public viewer!
    audit_admin = cns_backlog.audit_backlog_reconciliation(repo)
    assert audit_admin["ok"] is True, audit_admin["hard_errors"]

    audit_pub = cns_backlog.audit_backlog_reconciliation(repo, exclude_private=True)
    assert audit_pub["ok"] is True, audit_pub["hard_errors"]

    # 3. Negative check: forged `private-ref:<sha8>` between two PUBLIC epics (no scope narrowing) MUST fail!
    pub_dst_dir = _write_epic_and_cards(
        repo,
        "EPIC_002_PUB",
        [("S1-01", {"promoted_from": "EPIC_003_PUB/S1-01"}, "")],
    )
    forged_tok = cns_privacy.private_ref_token("EPIC_002_PUB/S1-01")
    _write_epic_and_cards(
        repo,
        "EPIC_003_PUB",
        [("S1-01", {"status": "moved", "moved_to": forged_tok}, "")],
    )
    pub_dst_ep = epic_mod.load_epic(pub_dst_dir)
    pub_dst_cards, _ = epic_mod.load_cards(pub_dst_ep)
    forged_errs, _ = cns_backlog.validate_epic_promotion_links(pub_dst_ep, pub_dst_cards, repo_root=repo)
    assert any("error_mismatched_promotion_link" in e for e in forged_errs)
    audit_forged = cns_backlog.audit_backlog_reconciliation(repo)
    assert audit_forged["ok"] is False

    # 4. cns_proof._resolve_verified_origin_lineage accepts reciprocal private-ref:<sha8> narrowed link!
    ok_lin, lin_src, orig_ep, orig_card = cns_proof._resolve_verified_origin_lineage(
        receipt_path=rcpt_file,
        actual_hash=f"sha256:{rcpt_sha}",
        parsed_epic="EPIC_001_SRC",
        parsed_card=child_1_card,
        expected_epic_name=child_1,
        expected_card_id=child_1_card,
        repo_root=repo,
        promoted_from=f"EPIC_001_SRC/{child_1_card}",
    )
    assert ok_lin is True
    assert lin_src in ("split_lineage_receipt", "promoted_from_reciprocal")
    assert orig_ep == "EPIC_001_SRC"
    assert orig_card == child_1_card

    # Remove split_lineage_receipt.json on child_1 to force pure promoted_from_reciprocal path via private-ref:<sha8>!
    lin_json = priv_mount_dir / "specs" / child_1 / "_cns" / "split_lineage_receipt.json"
    if lin_json.is_file():
        lin_json.rename(lin_json.with_suffix(".json.bak"))
    ok_recip, recip_src, _, _ = cns_proof._resolve_verified_origin_lineage(
        receipt_path=rcpt_file,
        actual_hash=f"sha256:{rcpt_sha}",
        parsed_epic="EPIC_001_SRC",
        parsed_card=child_1_card,
        expected_epic_name=child_1,
        expected_card_id=child_1_card,
        repo_root=repo,
        promoted_from=f"EPIC_001_SRC/{child_1_card}",
    )
    assert ok_recip is True
    assert recip_src == "promoted_from_reciprocal"


# ---------------------------------------------------------------------------
# 2. P1-02: Non-POSIX `sqlite_local` backlog audit & SPI proof lineage
# ---------------------------------------------------------------------------


def test_p1_02_sqlite_local_audit_backlog_and_spi_proof_lineage(tmp_path: Path) -> None:
    sqlite_dir = tmp_path / "sqlite_mount"
    repo = _init_git_repo(
        tmp_path / "repo_sql",
        posture="private_team",
        extra_cfg={
            "storage": {
                "mounts": {
                    "sql_pod": {
                        "backend": "sqlite_local",
                        "db_dir": str(sqlite_dir),
                        "default_scope": "repo_private",
                        "epics": [],
                    }
                }
            }
        },
    )
    src_dir = _write_epic_and_cards(
        repo,
        "EPIC_010_SQL",
        [
            ("S1-01", {}, ""),
            ("S2-01", {}, ""),
        ],
    )
    ev_dir = src_dir / "_cns" / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    rcpt_body = "epic: EPIC_010_SQL\ncard: S1-01\nverdict: PASS\n"
    rcpt_path = ev_dir / "verify-S1-01.log"
    rcpt_path.write_text(rcpt_body, encoding="utf-8")
    rcpt_sha = hashlib.sha256(rcpt_body.encode("utf-8")).hexdigest()

    split_res = cns_epic_split.split_epic(
        repo,
        "EPIC_010_SQL",
        into=2,
        target_mounts=["sql_pod", "sql_pod"],
        dry_run=False,
    )
    assert split_res.ok is True, split_res.reason
    ch_id = split_res.children[0].child_epic_id
    ch_cid = split_res.children[0].card_ids[0]

    # Verify child cards have `path is None` (non-POSIX sqlite_local) and audit_backlog_reconciliation succeeds!
    ch_ep = epic_mod.Epic(repo / "specs" / ch_id)
    ch_cards, errs = epic_mod.load_cards(ch_ep)
    assert errs == []
    assert ch_cards[ch_cid].path is None
    assert ch_cards[ch_cid].ref is not None

    audit = cns_backlog.audit_backlog_reconciliation(repo)
    assert audit["ok"] is True, audit["hard_errors"]

    # Verify cns_proof._resolve_verified_origin_lineage reads split_lineage_receipt.json from sqlite_local via SPI!
    ok_sql, src_kind, orig_ep, orig_cid = cns_proof._resolve_verified_origin_lineage(
        receipt_path=rcpt_path,
        actual_hash=f"sha256:{rcpt_sha}",
        parsed_epic="EPIC_010_SQL",
        parsed_card=ch_cid,
        expected_epic_name=ch_id,
        expected_card_id=ch_cid,
        repo_root=repo,
    )
    assert ok_sql is True
    assert src_kind == "split_lineage_receipt"
    assert orig_ep == "EPIC_010_SQL"
    assert orig_cid == ch_cid


# ---------------------------------------------------------------------------
# 3. P1-03: Zombie pod `pod_epoch` fencing & `HttpLeaseProvider.fence_check`
# ---------------------------------------------------------------------------


def test_p1_03_zombie_pod_epoch_fencing_and_http_lease_fence_check_parity(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo_pod")
    carrier = tmp_path / "carrier.git"
    cns_multipod.init_pod_mirror(carrier, repo, prefer_reftable=True)

    # Initial epoch 1 bootstrap allows pod_epoch=None
    hb1 = cns_multipod.register_pod_heartbeat(repo, pod_id="pod-1", carrier_path=carrier)
    assert hb1["pod"]["pod_epoch"] == 1

    # Fence pod-1: bumps pod_epoch 1 -> 2 with liveness_state="dead_fenced"
    f_res = cns_multipod.fence_pod_epoch(repo, pod_id="pod-1", carrier_path=carrier)
    assert f_res["ok"] is True
    assert f_res["new_pod_epoch"] == 2

    # Zombie pod-1 calling with pod_epoch=None OR even pod_epoch=2 while dead_fenced MUST raise StalePodEpochError!
    with pytest.raises(cns_multipod.StalePodEpochError):
        cns_multipod.register_pod_heartbeat(repo, pod_id="pod-1", pod_epoch=None, carrier_path=carrier)
    with pytest.raises(cns_multipod.StalePodEpochError):
        cns_multipod.register_pod_heartbeat(repo, pod_id="pod-1", pod_epoch=2, carrier_path=carrier)
    with pytest.raises(cns_multipod.StalePodEpochError):
        cns_multipod.push_pod_checkpoint(repo, pod_id="pod-1", pod_epoch=None, carrier_path=carrier)
    with pytest.raises(cns_multipod.StalePodEpochError):
        cns_multipod.publish_live_step_snapshot(
            repo,
            carrier_path=carrier,
            pod_id="pod-1",
            step_index=1,
            pod_epoch=None,
        )

    # Transition to `recovered` -> STILL blocks zombie writes without explicit reactivation!
    cns_multipod.mark_pod_epoch_recovered(
        repo,
        pod_id="pod-1",
        recovered_to_pod="pod-2",
        fenced_epoch=1,
        carrier_path=carrier,
    )
    with pytest.raises(cns_multipod.StalePodEpochError):
        cns_multipod.register_pod_heartbeat(repo, pod_id="pod-1", pod_epoch=None, carrier_path=carrier)

    # Explicit reactivation bumps pod_epoch 2 -> 3 (`healthy`), but pod_epoch=None is still rejected when cur_epoch > 1!
    react = cns_multipod.reactivate_pod_epoch(repo, pod_id="pod-1", carrier_path=carrier)
    assert react["new_pod_epoch"] == 3
    with pytest.raises(cns_multipod.StalePodEpochError):
        cns_multipod.register_pod_heartbeat(repo, pod_id="pod-1", pod_epoch=None, carrier_path=carrier)
    hb3 = cns_multipod.register_pod_heartbeat(repo, pod_id="pod-1", pod_epoch=3, carrier_path=carrier)
    assert hb3["pod"]["pod_epoch"] == 3
    assert hb3["pod"]["liveness_state"] == "healthy"

    # HttpLeaseProvider.fence_check parity with GitRefLeaseProvider.fence_check:
    http_calls: list[tuple[str, str]] = []
    stored_lease_epoch = 1

    def _fake_transport(
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        headers: dict[str, str],
    ) -> tuple[int, dict[str, Any]]:
        http_calls.append((method, url))
        if url.endswith("/v1/leases/fence"):
            return (404, {"error": "not implemented"})
        return (
            200,
            {
                "server_now_epoch": 1_800_000_000.0,
                "lease": {
                    "holder": "pod-1:worker-a",
                    "fencing_token": 7,
                    "status": "active",
                    "ttl_s": 300,
                    "acquired_at_epoch": 1_799_999_900.0,
                    "renewed_at_epoch": 1_799_999_950.0,
                    "expires_at_epoch": 1_800_000_250.0,
                    "pod_id": "pod-1",
                    "pod_epoch": stored_lease_epoch,
                },
            },
        )

    res_ref = cns_storage.ObjRef("git_plain", "pod-1", "specs/EPIC_001/S1-01.md")
    http_lp_stale = cns_remote_lease_provider.HttpLeaseProvider(
        "https://leases.swarmcns.example",
        allowed_hosts=["leases.swarmcns.example"],
        repo_root=repo,
        carrier_path=carrier,
        pod_id="pod-1",
        pod_epoch=1,
        transport=_fake_transport,
    )
    fv_stale_writer = http_lp_stale.fence_check(res_ref, holder="pod-1:worker-a", fencing_token=7)
    assert fv_stale_writer.allowed is False
    assert fv_stale_writer.code == "deny_stale_pod_epoch"
    assert http_calls == []  # Short-circuited locally before HTTP call!

    # Writer at current pod_epoch=3, but remote stored lease was acquired at stale pod_epoch=1 -> DENIED!
    http_lp_cur = cns_remote_lease_provider.HttpLeaseProvider(
        "https://leases.swarmcns.example",
        allowed_hosts=["leases.swarmcns.example"],
        repo_root=repo,
        carrier_path=carrier,
        pod_id="pod-1",
        pod_epoch=3,
        transport=_fake_transport,
    )
    fv_stale_stored = http_lp_cur.fence_check(res_ref, holder="pod-1:worker-a", fencing_token=7)
    assert fv_stale_stored.allowed is False
    assert fv_stale_stored.code == "deny_stale_pod_epoch"

    # Both writer and stored lease at current pod_epoch=3 -> ALLOWED!
    stored_lease_epoch = 3
    fv_ok = http_lp_cur.fence_check(res_ref, holder="pod-1:worker-a", fencing_token=7, pod_id="pod-1", pod_epoch=3)
    assert fv_ok.allowed is True
    assert fv_ok.code == "allow_write"


# ---------------------------------------------------------------------------
# 4. P1-04: Fail-closed `StoreRegistry` config loader + raw-IO ceiling ratchets
# ---------------------------------------------------------------------------


def test_p1_04_store_registry_json_flow_yaml_portable_env_and_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. JSON-formatted / indented YAML must NOT fail open to public / allow_plaintext_disk_index=True
    repo = tmp_path / "json_cfg_repo"
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        json.dumps(
            {
                "project": "JsonCfg",
                "storage": {
                    "allow_plaintext_disk_index": False,
                    "default_scope": "local_private",
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    cns_storage.clear_lazy_storage_config_cache()
    reg = cns_storage.StoreRegistry.for_repo(repo)
    m_def = reg.get_mount(cns_storage.DEFAULT_MOUNT)
    assert m_def.default_scope == "local_private"
    assert m_def.provider.capabilities().allow_plaintext_disk_index is False

    # 2. PORTABLE_EOS_CONFIG override is honored and fails closed on missing file
    portable_cfg = tmp_path / "portable_override.yaml"
    portable_cfg.write_text(
        "{storage: {default_scope: repo_private, allow_plaintext_disk_index: false}}\n",
        encoding="utf-8",
    )
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PORTABLE_EOS_CONFIG", str(portable_cfg))
    cns_storage.clear_lazy_storage_config_cache()
    reg_env = cns_storage.StoreRegistry.for_repo(empty_repo)
    assert reg_env.get_mount("default").default_scope == "repo_private"
    assert reg_env.get_mount("default").provider.capabilities().allow_plaintext_disk_index is False

    monkeypatch.setenv("PORTABLE_EOS_CONFIG", str(tmp_path / "missing_portable.yaml"))
    with pytest.raises(cns_storage.StorageError):
        cns_storage.StoreRegistry.for_repo(empty_repo)
    monkeypatch.delenv("PORTABLE_EOS_CONFIG", raising=False)
    monkeypatch.delenv(cns_config.CONFIG_ENV_VAR, raising=False)
    monkeypatch.delenv(cns_config.LEGACY_CONFIG_ENV_VAR, raising=False)

    # 3. Symlinked or corrupt YAML config fails closed with StorageError
    bad_repo = tmp_path / "bad_yaml_repo"
    (bad_repo / "cns").mkdir(parents=True, exist_ok=True)
    (bad_repo / "cns" / "cns_repo_config.yaml").write_text("storage: [unclosed\n", encoding="utf-8")
    cns_storage.clear_lazy_storage_config_cache()
    with pytest.raises(cns_storage.StorageError):
        cns_storage.StoreRegistry.for_repo(bad_repo)

    sym_repo = tmp_path / "sym_cfg_repo"
    (sym_repo / "cns").mkdir(parents=True, exist_ok=True)
    outside_cfg = tmp_path / "outside.yaml"
    outside_cfg.write_text("storage:\n  default_scope: public\n", encoding="utf-8")
    (sym_repo / "cns" / "cns_repo_config.yaml").symlink_to(outside_cfg)
    cns_storage.clear_lazy_storage_config_cache()
    with pytest.raises(cns_storage.StorageError):
        cns_storage.StoreRegistry.for_repo(sym_repo)

    # 4. Owned Plane 1 files have ZERO Storage SPI raw-IO / atomic ratchet violations!
    owned_plane1 = {
        "framework/cns_storage.py",
        "framework/cns_storage_git.py",
        "framework/cns_storage_sqlite.py",
        "framework/cns_storage_relocate.py",
        "framework/cns_epic_split.py",
        "framework/cns_backlog.py",
        "framework/cns_proof.py",
        "framework/cns_multipod.py",
        "framework/cns_pods.py",
        "framework/cns_remote_lease_provider.py",
        "framework/cns_scale.py",
        "framework/cns_worktree.py",
    }
    ratchet_errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(ratchet_errors, repo_root=ROOT)
    owned_violations = [e for e in ratchet_errors if any(rel in e for rel in owned_plane1)]
    assert owned_violations == []


# ---------------------------------------------------------------------------
# 5. P1-06 & P2-06: `.splitting_to.json` guards, Phase 3->4 rollback, redaction
# ---------------------------------------------------------------------------


def test_p1_06_and_p2_06_splitting_to_write_guards_phase4_rollback_and_reason_redaction(
    tmp_path: Path,
) -> None:
    pod_a_dir = tmp_path / "pod_a"
    pod_b_dir = tmp_path / "pod_b"
    pod_a_dir.mkdir()
    pod_b_dir.mkdir()
    sql_dir = tmp_path / "sql_guard"

    repo = _init_git_repo(
        tmp_path / "repo_split",
        posture="public",
        extra_cfg={
            "storage": {
                "mounts": {
                    "pod-a": {
                        "backend": "git_plain",
                        "path": str(pod_a_dir),
                        "default_scope": "repo_private",
                        "epics": [],
                    },
                    "pod-b": {
                        "backend": "git_plain",
                        "path": str(pod_b_dir),
                        "default_scope": "local_private",
                        "epics": [],
                    },
                }
            }
        },
    )
    _write_epic_and_cards(
        repo,
        "EPIC_020_SPL",
        [
            ("S1-01", {}, ""),
            ("S2-01", {}, ""),
        ],
    )
    _write_epic_and_cards(repo, "EPIC_021_DST", [("S1-01", {}, "")])

    reg = cns_storage.StoreRegistry.for_repo(repo)
    def_store = reg.get_provider("default")

    # 1. Active `.splitting_to.json` (`read_only: True`) blocks GitPlainStore, SqliteLocalStore, relocate_mount, & promote!
    journal_ref = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_020_SPL/_cns/.splitting_to.json")
    def_store.write_cas(
        journal_ref,
        json.dumps({"schema": "cns.splitting_to.v1", "state": "splitting", "read_only": True}),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    card_ref = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_020_SPL/_cns/work/S1-01.md")
    with pytest.raises(cns_storage.StorageError, match="splitting_to.json"):
        def_store.write_cas(card_ref, "mutated", expected_version=cns_storage.UNCONDITIONAL, scope_id="public")

    rel_res = cns_storage_relocate.relocate_mount(
        repo,
        "EPIC_020_SPL",
        to_mount="pod-a",
        dry_run=False,
    )
    assert rel_res.ok is False
    assert rel_res.decision == "deny_active_lease"
    assert any("split_journal:" in x for x in rel_res.active_leases)

    with pytest.raises(epic_mod.CnsError, match="splitting_to.json"):
        cns_backlog.promote_card(repo, src_card_id="S1-01", from_epic="EPIC_020_SPL", to_epic="EPIC_021_DST")

    # SqliteLocalStore also blocks writes under active `.splitting_to.json`!
    sql_store = cns_storage_sqlite.SqliteLocalStore(mount_id="sql-m", repo_root=repo, db_dir=sql_dir)
    try:
        sql_store.write_cas(
            cns_storage.ObjRef("sqlite_local", "sql-m", "specs/EPIC_099_SQL/_cns/.splitting_to.json"),
            json.dumps({"state": "splitting", "read_only": True}),
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id="repo_private",
        )
        with pytest.raises(cns_storage.StorageError, match="splitting_to.json"):
            sql_store.write_cas(
                cns_storage.ObjRef("sqlite_local", "sql-m", "specs/EPIC_099_SQL/_cns/work/S1-01.md"),
                "blocked",
                expected_version=cns_storage.UNCONDITIONAL,
                scope_id="repo_private",
            )
    finally:
        sql_store.close()

    # Clear active journal (`read_only: False`, `state: "aborted_test"`) so Phase 3->4 CAS rollback test can run.
    def_store.write_cas(
        journal_ref,
        json.dumps({"schema": "cns.splitting_to.v1", "state": "aborted_test", "read_only": False}),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )

    # 2. Simulate concurrent Phase 4 config CAS `VersionConflictError` -> Phase 3 stubs MUST roll back cleanly!
    orig_s1 = (repo / "specs" / "EPIC_020_SPL" / "_cns" / "work" / "S1-01.md").read_text(encoding="utf-8")
    orig_ep_md = (repo / "specs" / "EPIC_020_SPL" / "_cns" / "EPIC.md").read_text(encoding="utf-8")
    real_write_cas = def_store.write_cas

    def _conflicting_cfg_write_cas(ref: cns_storage.ObjRef, content: Any, **kwargs: Any) -> Any:
        if ref.logical_key.endswith("cns_repo_config.yaml"):
            raise cns_storage.VersionConflictError("Simulated concurrent cns_repo_config.yaml edit")
        return real_write_cas(ref, content, **kwargs)

    with mock.patch.object(def_store, "write_cas", side_effect=_conflicting_cfg_write_cas):
        cas_fail_res = cns_epic_split.split_epic(
            repo,
            "EPIC_020_SPL",
            into=2,
            target_mounts=["pod-a", "pod-a"],
            registry=reg,
            dry_run=False,
        )
    assert cas_fail_res.ok is False
    assert cas_fail_res.applied is False
    assert "rolled back" in cas_fail_res.reason.lower()
    assert (repo / "specs" / "EPIC_020_SPL" / "_cns" / "work" / "S1-01.md").read_text(encoding="utf-8") == orig_s1
    assert (repo / "specs" / "EPIC_020_SPL" / "_cns" / "EPIC.md").read_text(encoding="utf-8") == orig_ep_md
    j_after = json.loads((repo / "specs" / "EPIC_020_SPL" / "_cns" / ".splitting_to.json").read_text(encoding="utf-8"))
    assert j_after["read_only"] is False
    assert j_after["state"] == "aborted_config_cas_conflict"

    # Retry succeeds cleanly because source cards were restored and read_only lock was cleared!
    retry_ok = cns_epic_split.split_epic(
        repo,
        "EPIC_020_SPL",
        into=2,
        target_mounts=["pod-a", "pod-a"],
        dry_run=False,
    )
    assert retry_ok.ok is True, retry_ok.reason

    # 3. P2-06: Cross-scope dependency leak redacts stricter `tgt_ep/local_target` unless explicit cleared viewer is supplied!
    _write_epic_and_cards(
        repo,
        "EPIC_022_LEK",
        [
            ("S1-01", {"depends_on": ["S2-01"]}, ""),
            ("S2-01", {}, ""),
        ],
    )
    denied_unredacted_caller = cns_epic_split.split_epic(
        repo,
        "EPIC_022_LEK",
        into=2,
        target_mounts=["pod-a", "pod-b"],
        child_epics=["EPIC_023_CPA", "EPIC_024_CPB"],
        card_partitions=[["S1-01"], ["S2-01"]],
        dry_run=True,
    )
    assert denied_unredacted_caller.ok is False
    assert "EPIC_024_CPB/S2-01" not in denied_unredacted_caller.reason
    assert cns_privacy.private_ref_token("EPIC_024_CPB/S2-01") in denied_unredacted_caller.reason

    pub_viewer = cns_storage.ViewerContext.public_only()
    denied_pub_viewer = cns_epic_split.split_epic(
        repo,
        "EPIC_022_LEK",
        into=2,
        target_mounts=["pod-a", "pod-b"],
        child_epics=["EPIC_023_CPA", "EPIC_024_CPB"],
        card_partitions=[["S1-01"], ["S2-01"]],
        viewer=pub_viewer,
        dry_run=True,
    )
    assert "EPIC_024_CPB/S2-01" not in denied_pub_viewer.reason

    admin_viewer = cns_storage.ViewerContext.local_cli()
    denied_admin_viewer = cns_epic_split.split_epic(
        repo,
        "EPIC_022_LEK",
        into=2,
        target_mounts=["pod-a", "pod-b"],
        child_epics=["EPIC_023_CPA", "EPIC_024_CPB"],
        card_partitions=[["S1-01"], ["S2-01"]],
        viewer=admin_viewer,
        dry_run=True,
    )
    assert "EPIC_024_CPB/S2-01" in denied_admin_viewer.reason


# ---------------------------------------------------------------------------
# 6. P1-07 & P1-10: Sibling worktree counting, `:memory:` Tier-1 pool, lazy companion
# ---------------------------------------------------------------------------


def test_p1_07_p1_10_worktree_counting_pooled_in_memory_tier1_and_lazy_companion_mounts(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path / "repo_scale", extra_cfg={"storage": {"auto_scale": True}})
    _write_epic_and_cards(repo, "EPIC_030_SCL", [("S1-01", {}, ""), ("S1-02", {}, "")])

    # Spawn a real sibling Git worktree `../repo_scale-wt-1` AND record in worktree_lineage.json -> counted once!
    sib_wt = tmp_path / "repo_scale-wt-1"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wt-1", str(sib_wt)], check=True)
    cns_worktree.record_worktree_lineage(repo, sib_wt, card_uid="EPIC_030_SCL/S1-01")
    assert cns_scale._count_active_worktrees(repo) == 1

    # Add 16 more sibling directories recorded in worktree_lineage.json -> total 17 (> 16) triggers Tier 0 -> 1!
    lin_doc = cns_worktree.load_worktree_lineage(repo)
    for idx in range(2, 18):
        extra_wt = tmp_path / f"repo_scale-wt-{idx}"
        extra_wt.mkdir(parents=True, exist_ok=True)
        lin_doc["worktrees"][str(extra_wt.resolve())] = {
            "path": str(extra_wt.resolve()),
            "card_uid": "EPIC_030_SCL/S1-02",
        }
    (repo / ".cns-local" / "worktree_lineage.json").write_text(
        json.dumps(lin_doc, indent=2),
        encoding="utf-8",
    )
    assert cns_scale._count_active_worktrees(repo) == 17

    tick = cns_scale.auto_scale_tick(repo)
    assert tick["transition"] == "promote_0_to_1"
    assert tick["mode"] == "git_indexed"

    # cns_multipod._storage_mode, cns_pods.plan_pods, & cns_pods.doctor_pods all reflect effective_storage_mode!
    assert cns_multipod._storage_mode(repo) == "git_indexed"
    assert cns_pods.plan_pods(repo, target_agents=0)["current_mode"] == "git_indexed"
    assert cns_pods.doctor_pods(repo)["mode"] == "git_indexed"

    # Pooled `:memory:` Tier-1 store when `allow_plaintext_disk_index=False`
    mem_repo = _init_git_repo(
        tmp_path / "mem_tier1_repo",
        extra_cfg={"storage": {"mode": "git_indexed", "allow_plaintext_disk_index": False}},
    )
    mem_ep = _write_epic_and_cards(mem_repo, "EPIC_031_MEM", [("S1-01", {}, ""), ("S1-02", {}, "")])
    cns_scale.clear_in_memory_tier1_pool(mem_repo)
    rb = cns_scale.rebuild_index(mem_repo)
    assert rb["in_memory"] is True
    assert rb["cards_indexed"] == 2
    assert not (mem_repo / ".cns-local" / "tier1").exists()

    cns_scale.index_card_transition(
        mem_repo,
        mem_ep,
        epic_id="EPIC_031_MEM",
        card_id="S1-01",
        scope_id="repo_private",
        status="in_progress",
        owner="agent-mem",
        claim_epoch=1,
    )
    st_mem = cns_scale.scale_status(mem_repo)
    assert st_mem["indexed_counts"].get("cards") == 2
    assert not (mem_repo / ".cns-local" / "tier1").exists()
    cns_scale.clear_in_memory_tier1_pool(mem_repo)

    # StoreRegistry.for_repo caches CompanionGitStore & resolves secondary companion mounts lazily
    online_comp = _init_git_repo(tmp_path / "online_companion")
    offline_comp = tmp_path / "offline_unmounted_volume"
    cns_storage_companion_git.clear_companion_git_store_cache()
    comp_cfg = {
        "storage": {
            "mounts": {
                "alpha": {"backend": "companion_git", "path": str(online_comp), "default_scope": "repo_private"},
                "offline_zed": {"backend": "companion_git", "path": str(offline_comp), "default_scope": "local_private"},
            }
        }
    }
    reg1 = cns_storage.StoreRegistry.for_repo(repo, config=comp_cfg)
    reg2 = cns_storage.StoreRegistry.for_repo(repo, config=comp_cfg)
    # Offline secondary mount did NOT crash StoreRegistry.for_repo or default/alpha mounts!
    prov_a1 = reg1.get_provider("alpha")
    prov_a2 = reg2.get_provider("alpha")
    assert isinstance(prov_a1, cns_storage_companion_git.CompanionGitStore)
    assert prov_a1 is prov_a2  # Cached instance via get_companion_git_store!
    with pytest.raises(cns_storage.StorageError):
        reg1.get_provider("offline_zed")


# ---------------------------------------------------------------------------
# 7. P1-08: `pod_recover` reaps Cortex/SQLite/board leases & rewinds cards
# ---------------------------------------------------------------------------


def test_p1_08_pod_recover_reaps_semantic_sqlite_board_leases_and_rewinds_in_progress_cards(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(
        tmp_path / "repo_recover",
        extra_cfg={"storage": {"mode": "git_indexed"}},
    )
    _write_epic_and_cards(repo, "EPIC_001_SUR", [("A1-01", {}, "")])
    _write_epic_and_cards(repo, "EPIC_002_VIC", [("V1-01", {}, "")])
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "seed epics"], check=True)

    boot = cns_pods.bootstrap_pods(repo, target_agents=2500, pods=2, strategy="round_robin", apply=True)
    assert boot["ok"] is True

    # Identify which pod owns EPIC_002_VIC and mark V1-01 `in_progress` on victim_pod before crash
    _rel, cfg_b, _ver = cns_pods._read_repo_config_spi(repo)
    bindings, _ = cns_pods._epic_mount_bindings(cfg_b)
    victim_pod = bindings["EPIC_002_VIC"][0]
    survivor_pod = "pod-1" if victim_pod == "pod-2" else "pod-2"
    carrier = repo / ".cns-local" / "pod-mirrors" / f"{victim_pod}.git"

    vic_card_path = (
        repo / ".cns-local" / "pods" / victim_pod / "specs" / "EPIC_002_VIC" / "_cns" / "work" / "V1-01.md"
    )
    vic_txt = vic_card_path.read_text(encoding="utf-8")
    vic_txt = vic_txt.replace(
        "status: todo\n",
        (
            "status: in_progress\n"
            f"owner: {victim_pod}:dead-worker\n"
            f"agent: {victim_pod}:dead-worker\n"
            "claim_epoch: 1\n"
            "claimed_at: '2026-12-27T23:00:00Z'\n"
        ),
        1,
    )
    vic_card_path.write_text(vic_txt, encoding="utf-8")

    t0 = 1_800_000_000.0
    cns_multipod.register_pod_heartbeat(repo, pod_id=survivor_pod, status="healthy", now_ts=t0, carrier_path=carrier)
    cns_multipod.register_pod_heartbeat(repo, pod_id=victim_pod, status="healthy", now_ts=t0, carrier_path=carrier)

    # Publish a live working-tree step + checkpoint on victim_pod
    (repo / "src" / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
    snap = cns_multipod.publish_live_step_snapshot(
        repo,
        carrier_path=carrier,
        pod_id=victim_pod,
        scope_id="repo_private",
        slot_key="V1-01",
        step_index=3,
        card_id="V1-01",
        epic_id="EPIC_002_VIC",
    )
    ck = cns_pods.pod_checkpoint(repo, victim_pod, carrier_path=carrier, scope_id="repo_private")
    assert ck["ok"] is True

    # Seed auxiliary leases across semantic_leases.json, Tier-1 leases.sqlite, and reservations.json
    bdir = cns_config.resolve_repo_state_dir(repo, ".cns-board", for_write=True)
    cns_board._spi_write_json(
        repo,
        bdir / "cortex" / "semantic_leases.json",
        {
            "leases": {
                "sym:victim": {
                    "status": "active",
                    "pod_id": victim_pod,
                    "pod_epoch": 1,
                    "holder": f"{victim_pod}:dead-worker",
                    "card_uid": "EPIC_002_VIC/V1-01",
                },
                "sym:survivor": {
                    "status": "active",
                    "pod_id": survivor_pod,
                    "pod_epoch": 1,
                    "holder": f"{survivor_pod}:live-worker",
                    "card_uid": "EPIC_001_SUR/A1-01",
                },
            }
        },
        scope_id="repo_private",
    )
    cns_board._spi_write_json(
        repo,
        bdir / "reservations.json",
        {
            "reservations": {
                "res-victim": {"agent": f"{victim_pod}:dead-worker", "epic": "EPIC_002_VIC", "paths": ["src/v1-01.py"]},
                "res-survivor": {"agent": f"{survivor_pod}:live-worker", "epic": "EPIC_001_SUR", "paths": ["src/a1-01.py"]},
            }
        },
        scope_id="repo_private",
    )
    t1_st = cns_scale._open_tier1_store(repo)
    try:
        t1_st.upsert_path_trie_lease(
            pattern="src/v1-01.py",
            scope_id="repo_private",
            holder=f"{victim_pod}:dead-worker",
            card_uid="EPIC_002_VIC/V1-01",
            claim_epoch=1,
            lease_mode="exclusive",
            status="active",
        )
        t1_st.upsert_path_trie_lease(
            pattern="src/a1-01.py",
            scope_id="repo_private",
            holder=f"{survivor_pod}:live-worker",
            card_uid="EPIC_001_SUR/A1-01",
            claim_epoch=1,
            lease_mode="exclusive",
            status="active",
        )
    finally:
        cns_scale._release_tier1_store(t1_st)

    # Advance past TTL + skew grace and run `pod_recover`!
    cns_multipod.register_pod_heartbeat(
        repo,
        pod_id=survivor_pod,
        status="healthy",
        now_ts=t0 + 180.0,
        carrier_path=carrier,
    )
    rec = cns_pods.pod_recover(
        repo,
        victim_pod,
        to_pod=survivor_pod,
        carrier_path=carrier,
        scope_id="repo_private",
        now_ts=t0 + 180.0,
        apply=True,
    )
    assert rec["ok"] is True, rec
    assert len(rec["rewound_cards"]) == 1
    rw = rec["rewound_cards"][0]
    assert rw["card_id"] == "V1-01"
    assert rw["claim_epoch"] == 2
    assert rw["hot_resume_checkpoint_oid"] == ck["checkpoint_oid"]
    assert rw["hot_resume_step_commit_oid"] == snap["commit_oid"]

    # Hydrated card on survivor_pod is now `status: todo`, `claim_epoch: 2`, `agent: None`, with hot-resume history!
    surv_card_path = (
        repo / ".cns-local" / "pods" / survivor_pod / "specs" / "EPIC_002_VIC" / "_cns" / "work" / "V1-01.md"
    )
    parsed_v1 = epic_mod.parse_card(surv_card_path)
    assert parsed_v1.error is None
    assert parsed_v1.status == "todo"
    assert parsed_v1.meta["claim_epoch"] == 2
    assert parsed_v1.opt("agent") is None
    assert snap["commit_oid"][:12] in parsed_v1.body

    # Victim auxiliary leases were reaped while survivor leases remained untouched!
    sem_after = json.loads((bdir / "cortex" / "semantic_leases.json").read_text(encoding="utf-8"))
    assert sem_after["leases"]["sym:victim"]["status"] == "expired"
    assert sem_after["leases"]["sym:survivor"]["status"] == "active"

    res_after = json.loads((bdir / "reservations.json").read_text(encoding="utf-8"))
    assert "res-victim" not in res_after["reservations"]
    assert "res-survivor" in res_after["reservations"]

    t1_after = cns_scale._open_tier1_store(repo)
    try:
        active_pt = t1_after.list_path_trie_leases(status="active")
        assert [r["card_uid"] for r in active_pt] == ["EPIC_001_SUR/A1-01"]
    finally:
        cns_scale._release_tier1_store(t1_after)


# ---------------------------------------------------------------------------
# 8. P1-10, P1-11, P1-12, P2-05: Checkpoint privacy/watermarks, defaults, CoW stage_dir
# ---------------------------------------------------------------------------


def test_p1_10_p1_11_p1_12_p2_05_checkpoint_privacy_watermarks_config_defaults_and_stage_dir_cleanup(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path / "repo_priv_ckpt", posture="public")
    ep_dir = _write_epic_and_cards(
        repo,
        "EPIC_040_CHK",
        [
            ("S1-01", {}, ""),
            ("S1-02", {"visibility": "private", "scope_id": "local_private"}, ""),
        ],
    )
    (ep_dir / "_cns" / "OWNER_INBOX.md").write_text("Founder private inbox note\n", encoding="utf-8")
    carrier = tmp_path / "ckpt_carrier.git"
    cns_multipod.init_pod_mirror(carrier, repo, prefer_reftable=True)

    # 1. P2-05: Unified default shadow-ref HMAC key parity between cns_multipod and cns_privacy
    assert cns_multipod._resolve_beacon_signing_key(None) == b"cns-shadow-default-key"
    key = cns_multipod._resolve_beacon_signing_key(repo)
    snap = cns_multipod.publish_live_step_snapshot(
        repo,
        carrier_path=carrier,
        pod_id="pod-1",
        scope_id="public",
        slot_key="S1-01",
        step_index=1,
    )
    expected_shadow = cns_privacy.compute_opaque_shadow_ref(
        "public",
        "pod-1",
        "S1-01",
        hmac_secret=key,
    )
    assert snap["live_ref"] == expected_shadow["ref_name"]

    # Uncommitted raw GitHub token in working tree MUST be caught by publish_live_step_snapshot!
    fake_ghp = "ghp_" + ("A1b2C3d4E5f6" * 3)
    (repo / "src" / "leaked.py").write_text(f"TOKEN = '{fake_ghp}'\n", encoding="utf-8")
    with pytest.raises(cns_multipod.PodCheckpointPrivacyError):
        cns_multipod.publish_live_step_snapshot(
            repo,
            carrier_path=carrier,
            pod_id="pod-1",
            scope_id="public",
            slot_key="S1-01",
            step_index=2,
        )
    (repo / "src" / "leaked.py").unlink()

    # 2. P2-05 + P1-10: OWNER_INBOX.md and local_private card S1-02 are excluded from checkpoint,
    #    and incremental `last_fact_seq` watermark avoids re-processing unchanged facts!
    cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="sym:alpha",
        payload={"summary": "first dead end"},
        scope_id="public",
        author="worker-1",
        post_board_message=False,
    )
    ck1 = cns_multipod.push_pod_checkpoint(repo, pod_id="pod-1", carrier_path=carrier, scope_id="public")
    assert ck1["ok"] is True
    assert ck1["last_fact_seq"] >= 1
    assert ck1["incremental_new_facts_count"] == 1
    art_keys_1 = [a["logical_key"] for a in ck1["manifest"]["artifacts"]]
    assert not any("OWNER_INBOX.md" in k for k in art_keys_1)
    assert not any("S1-02.md" in k for k in art_keys_1)
    assert any("S1-01.md" in k for k in art_keys_1)

    # Second tick with zero new Cortex facts reports `incremental_new_facts_count == 0` and reuses blob_oid!
    ck2 = cns_multipod.push_pod_checkpoint(repo, pod_id="pod-1", carrier_path=carrier, scope_id="public")
    assert ck2["ok"] is True
    assert ck2["last_fact_seq"] == ck1["last_fact_seq"]
    assert ck2["incremental_new_facts_count"] == 0
    assert ck2["manifest"]["artifacts"][0]["blob_oid"] == ck1["manifest"]["artifacts"][0]["blob_oid"]

    # Secret inside a public `_cns/` artifact blocks `push_pod_checkpoint` fail-closed!
    (ep_dir / "_cns" / "DECISIONS.md").write_text(f"Leaked token {fake_ghp}\n", encoding="utf-8")
    with pytest.raises(cns_multipod.PodCheckpointPrivacyError):
        cns_multipod.push_pod_checkpoint(repo, pod_id="pod-1", carrier_path=carrier, scope_id="public")

    # 3. P1-11: Unified 200 fallback across cns_pods & cns_multipod + config-driven override
    assert cns_pods.DEFAULT_MAX_AGENTS_PER_POD == 200
    assert cns_multipod.DEFAULT_MAX_AGENTS_PER_POD == 200
    custom_cfg = {"pods": {"max_agents_per_pod": 160}, "scale": {"max_surge_fleet_fraction": 0.6}}
    assert cns_pods.load_pod_planner_config(cfg=custom_cfg)["max_agents_per_pod"] == 160
    surge_loaded = cns_multipod.load_pod_surge_config(cfg=custom_cfg)
    assert surge_loaded["max_agents_per_pod"] == 160
    assert surge_loaded["max_surge_fleet_fraction"] == 0.6

    # 4. P1-12: Warm-cache `stage_dir` cleanup on collision & zero legacy `python3 eos/epic.py doctor`
    wt_src = pathlib.Path(FRAMEWORK / "cns_worktree.py").read_text(encoding="utf-8") if False else (FRAMEWORK / "cns_worktree.py").read_text(encoding="utf-8")
    assert "eos/epic.py doctor" not in wt_src

    cow_src = tmp_path / "cow_src"
    (cow_src / "deps").mkdir(parents=True)
    (cow_src / "deps" / "lib.txt").write_text("cached\n", encoding="utf-8")
    (cow_src / "deps" / ".env.secret").write_text("SECRET=1\n", encoding="utf-8")
    wc_dir = tmp_path / "warm_cache"
    audit = {
        "snapshot_digest": hashlib.sha256(b"deps-lib-v1").hexdigest(),
        "eligible_files": 1,
        "blocked_secrets": ["deps/.env.secret"],
    }

    # Pre-create `tree/` without `manifest.json` to simulate a concurrent worker winning `snap_dir` right before `os.replace`
    digest16 = str(audit["snapshot_digest"])[:16]
    rel_key = hashlib.sha256(b"deps").hexdigest()[:8]
    bundle_dir = wc_dir / f"{digest16}-{rel_key}"
    (bundle_dir / "tree").mkdir(parents=True, exist_ok=True)
    snap_dir, hit, built, _, _ = cns_worktree._ensure_scrubbed_warm_cache_snapshot(
        cow_src,
        cow_src / "deps",
        "deps",
        audit,
        resolved_src_root=cow_src.resolve(),
        warm_cache_dir=wc_dir,
        allow_fallback=True,
    )
    assert snap_dir == bundle_dir / "tree"
    assert hit is False and built is True
    leaked_stages = [p.name for p in bundle_dir.iterdir() if p.name.startswith(".stage-")]
    assert leaked_stages == []
