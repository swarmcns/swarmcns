"""Regression tests for Cold @verifier Round-2 findings P1-R2-2 and P1-R2-3."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_autopilot_kernel
import cns_chain
import cns_digest
import cns_human_wait
import cns_init
import cns_publish_audit
import cns_reflex
import cns_review
import cns_routing
import cns_storage
import cns_storage_sqlite  # noqa: F401
import cns_triggers
import epic


def _write_sqlite_default_config(root: Path, *, repo_posture: str = "public") -> None:
    cfg_dir = root / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg = {
        "privacy": {"repo_posture": repo_posture},
        "storage": {
            "default_backend": "sqlite_local",
            "db_dir": ".cns-local/sqlite_store",
        },
    }
    (cfg_dir / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )


def _seed_sqlite_epic(
    store: cns_storage.ArtifactStoreProvider,
    epic_rel: str,
    epic_id: str,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
) -> None:
    ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=store.mount_id,
        logical_key=f"{epic_rel}/_cns/EPIC.md",
    )
    text = (
        f"---\n"
        f"id: {epic_id}\n"
        f"title: Test Epic {epic_id}\n"
        f"status: active\n"
        f"scope_id: {scope_id}\n"
        f"---\n\n"
        f"# {epic_id}\n"
    )
    store.write_cas(ref, text, expected_version=cns_storage.UNCONDITIONAL, scope_id=scope_id)


def _seed_sqlite_card(
    store: cns_storage.ArtifactStoreProvider,
    epic_rel: str,
    card_id: str,
    *,
    title: str,
    status: str = "todo",
    stage: str = "S1",
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    body: str = "Test body.",
    extra_meta: dict | None = None,
) -> cns_storage.ObjRef:
    meta: dict = {
        "id": card_id,
        "title": title,
        "stage": stage,
        "status": status,
        "scope_id": scope_id,
        "tags": [],
    }
    if extra_meta:
        meta.update(extra_meta)
    text = f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n\n# {card_id}\n\n{body}\n"
    ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=store.mount_id,
        logical_key=f"{epic_rel}/_cns/work/{card_id}.md",
    )
    store.write_cas(ref, text, expected_version=cns_storage.UNCONDITIONAL, scope_id=scope_id)
    return ref


def test_p1_r2_2_chain_plan_and_approve_roundtrip_sqlite_local(tmp_path: Path) -> None:
    repo = tmp_path / "chain_sq"
    repo.mkdir()
    _write_sqlite_default_config(repo)

    manifest = {
        "schema_version": 1,
        "chain_id": "ch-sq-r2",
        "title": "SQLite R2 Approval Test",
        "mode": "background",
        "worktree_mode": "isolated",
        "visibility": "public",
        "streams": [
            {
                "id": "s1",
                "title": "Stream 1",
                "adapter": "print_only",
                "prompt": "Verify approval roundtrip",
                "owns_paths": ["README.md"],
            }
        ],
    }

    planned = cns_chain.plan_chain(repo, manifest, save=True)
    assert planned["ok"] is True
    assert planned["draft_path"].endswith("/.cns-board/chains/ch-sq-r2.draft.json")

    approved = cns_chain.approve_chain(
        repo,
        "ch-sq-r2",
        confirm_sha=planned["manifest_sha256"],
        actor="tester",
    )
    assert approved["ok"] is True
    assert approved["approved_path"].endswith("/.cns-local/chains/ch-sq-r2.approved.json")
    assert approved["state_path"].endswith("/.cns-local/chains/ch-sq-r2.state.json")

    # Legacy .cns-local/chains/<id>.draft.json fallback also works.
    sq_store = cns_storage.StoreRegistry.for_repo(repo).get_provider()
    legacy_manifest = dict(manifest, chain_id="ch-sq-legacy")
    legacy_bytes = cns_chain.canonical_manifest_bytes(
        cns_chain.validate_and_normalize_manifest(repo, legacy_manifest, is_posix=False)[0]
    )
    legacy_sha = cns_chain.compute_sha256_hex(legacy_bytes)
    legacy_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=sq_store.mount_id,
        logical_key=".cns-local/chains/ch-sq-legacy.draft.json",
    )
    sq_store.write_cas(
        legacy_ref,
        legacy_bytes.decode("utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        mode=0o600,
    )
    legacy_approved = cns_chain.approve_chain(
        repo,
        "ch-sq-legacy",
        confirm_sha=legacy_sha,
        actor="tester",
    )
    assert legacy_approved["ok"] is True

    # chain_lock with store=None resolves sqlite_local without creating POSIX lockfile.
    with cns_chain.chain_lock(repo) as lock_path:
        assert lock_path.name == ".chain.lock"
    assert not (repo / ".cns-local" / "chains" / ".chain.lock").exists()


def test_p1_r2_3_publish_audit_catches_p0_secret_sqlite_local_store_none(tmp_path: Path) -> None:
    repo = tmp_path / "audit_sq"
    repo.mkdir()
    _write_sqlite_default_config(repo, repo_posture="public")
    sq_store = cns_storage.StoreRegistry.for_repo(repo).get_provider()
    _seed_sqlite_epic(sq_store, "specs/EPIC_001_PUB", "EPIC_001_PUB")
    fake_aws = "AKIA" + "IOSFODNN7EXAMPLE"
    _seed_sqlite_card(
        sq_store,
        "specs/EPIC_001_PUB",
        "S1-LEAK",
        title="Leaked credential card",
        body=f"Key: {fake_aws}",
    )

    report = cns_publish_audit.run_publish_audit(repo, write_report=False)
    assert report["verdict"] == "FAIL_P0_HARD_BLOCKERS"
    assert report["counts"]["P0"] >= 1
    assert any(
        "S1-LEAK.md" in str(f.get("path") or "")
        for f in report["findings"]["P0"]
    )


def test_p1_r2_3_epic_find_repo_root_load_cards_and_parse_card_sqlite_local(tmp_path: Path) -> None:
    # 1. Non-git sqlite_local repo (no .git directory).
    nongit = tmp_path / "nongit_sq"
    nongit.mkdir()
    _write_sqlite_default_config(nongit)
    sq_nongit = cns_storage.StoreRegistry.for_repo(nongit).get_provider()
    _seed_sqlite_epic(sq_nongit, "specs/EPIC_001_NG", "EPIC_001_NG")
    _seed_sqlite_card(sq_nongit, "specs/EPIC_001_NG", "S1-01", title="Non-git SQLite card")

    assert epic.find_repo_root(nongit / "specs" / "EPIC_001_NG" / "_cns" / "work") == nongit.resolve()

    parsed = epic.parse_card(nongit / "specs" / "EPIC_001_NG" / "_cns" / "work" / "S1-01.md")
    assert parsed.error is None
    assert parsed.id == "S1-01"
    assert parsed.title == "Non-git SQLite card"

    ep_ng = epic.Epic(nongit / "specs" / "EPIC_001_NG")
    loaded_ng, errs_ng = epic.load_cards(ep_ng)
    assert errs_ng == []
    assert list(loaded_ng.keys()) == ["S1-01"]

    # 2. Git-initialized sqlite_local repo with store=None.
    gitrepo = tmp_path / "git_sq"
    gitrepo.mkdir()
    subprocess.run(["git", "-C", str(gitrepo), "init", "-q"], check=True)
    _write_sqlite_default_config(gitrepo)
    sq_git = cns_storage.StoreRegistry.for_repo(gitrepo).get_provider()
    _seed_sqlite_epic(sq_git, "specs/EPIC_002_GT", "EPIC_002_GT")
    _seed_sqlite_card(sq_git, "specs/EPIC_002_GT", "S1-02", title="Git SQLite card")

    ep_gt = epic.Epic(gitrepo / "specs" / "EPIC_002_GT")
    loaded_gt, errs_gt = epic.load_cards(ep_gt)
    assert errs_gt == []
    assert list(loaded_gt.keys()) == ["S1-02"]


def test_p1_r2_3_review_and_human_wait_sqlite_local_store_none(tmp_path: Path) -> None:
    repo = tmp_path / "rev_hw_sq"
    repo.mkdir()
    _write_sqlite_default_config(repo)
    sq_store = cns_storage.StoreRegistry.for_repo(repo).get_provider()
    _seed_sqlite_epic(sq_store, "specs/EPIC_001_RH", "EPIC_001_RH")
    card_ref = _seed_sqlite_card(
        sq_store,
        "specs/EPIC_001_RH",
        "S1-01",
        title="Reviewable SQLite card",
        extra_meta={"review_status": "draft", "author": "worker-a"},
    )

    res = cns_review.mark_card_review_status(
        repo / "specs" / "EPIC_001_RH" / "_cns" / "work" / "S1-01.md",
        review_status="reviewed",
        reviewer="owner",
        owner_override=True,
        repo_root=repo,
    )
    assert res["ok"] is True
    assert res["review_status"] == "reviewed"
    updated_text = cns_storage.unwrap_readable(sq_store.read(card_ref, viewer=cns_storage.ViewerContext.local_cli())).as_text()
    assert "review_status: reviewed" in updated_text

    # Seed active human_wait record in sqlite_local and verify reminder records once.
    wait_res = cns_human_wait.request_human_wait(
        repo,
        "EPIC_001_RH",
        "S1-01",
        awaiting_kind="permission",
        reason="Approve test action",
        reminder_threshold_minutes=15.0,
        now_ts=1000.0,
    )
    assert wait_res["ok"] is True

    r1 = cns_human_wait.evaluate_human_wait_reminder(
        repo,
        "EPIC_001_RH",
        "S1-01",
        now_ts=1000.0 + 30.0 * 60.0,
        record_sent=True,
    )
    assert r1["should_remind"] is True
    assert r1["recorded"] is True

    r2 = cns_human_wait.evaluate_human_wait_reminder(
        repo,
        "EPIC_001_RH",
        "S1-01",
        now_ts=1000.0 + 45.0 * 60.0,
        record_sent=True,
    )
    assert r2["should_remind"] is False
    assert r2["reason"] == "reminder_already_sent"
    assert not (repo / ".cns-local" / "human_wait_state.json").exists()


def test_p1_r2_3_remaining_wave2_modules_store_none_sqlite_local(tmp_path: Path) -> None:
    repo = tmp_path / "wave2_sq"
    repo.mkdir()
    _write_sqlite_default_config(repo)
    sq_store = cns_storage.StoreRegistry.for_repo(repo).get_provider()
    _seed_sqlite_epic(sq_store, "specs/EPIC_001_W2", "EPIC_001_W2")
    _seed_sqlite_card(
        sq_store,
        "specs/EPIC_001_W2",
        "S1-01",
        title="Completed Wave-2 card",
        status="done",
        extra_meta={"completed": "2026-12-18"},
    )

    # cns_init: hints state + profile switch preview/apply + xray_repo with store=None
    saved_hints_uri = cns_init._save_hints_state(repo, {"schema_version": 1, "global_last_shown_epoch": 42.0, "hints": {"h1": 1}})
    assert str(saved_hints_uri).startswith("cns://sqlite_local/")
    loaded_hints = cns_init.load_hints_state(repo)
    assert loaded_hints["global_last_shown_epoch"] == 42.0
    assert not (repo / ".cns-local" / cns_init.HINTS_STATE_FILENAME).exists()

    xray = cns_init.xray_repo(repo)
    assert xray["is_git"] is False

    prof = cns_init.upgrade_repo_profile(repo, "full", apply=False)
    assert prof["ok"] is True

    # cns_autopilot_kernel: ResultsLedger & status log with store=None
    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    entry = ledger.record_outcome("win", card_uid="EPIC_001_W2/S1-01", card_id="S1-01", epic_id="EPIC_001_W2", reason="ok")
    assert entry["seq"] == 1
    assert ledger._load_unlocked()["total_wins"] == 1
    assert not (repo / ".cns-local" / "results_ledger.json").exists()

    st_res = cns_autopilot_kernel.append_autopilot_status_entry(
        repo,
        {"state": "idle"},
    )
    assert st_res["seq"] == 1
    assert st_res["state"] == "idle"
    assert not (repo / ".cns-local" / cns_autopilot_kernel.AUTOPILOT_STATUS_LOG_FILENAME).exists()

    # cns_routing: record_routing_audit_event with store=None
    audit_uri = cns_routing.record_routing_audit_event(
        repo,
        {"event": "route_selected", "route_id": "r1"},
        card_id="S1-01",
    )
    assert "intake_routing_audit.json" in str(audit_uri)
    assert not (repo / ".cns-local" / "intake_routing_audit.json").exists()

    # cns_reflex: _reflex_state_lock with store=None
    with cns_reflex._reflex_state_lock(repo) as lk:
        assert lk.name == "reflex_state.lock"
    assert not (repo / ".cns-local" / "reflex_state.lock").exists()

    # cns_triggers: _split_front_matter with store=None
    fm = cns_triggers._split_front_matter(
        repo / "specs" / "EPIC_001_W2" / "_cns" / "work" / "S1-01.md",
        repo_root=repo,
    )
    assert fm.get("id") == "S1-01"

    # cns_digest: helper functions with store=None read directly from sqlite_local
    priv_ids, priv_prefs = cns_digest._collect_private_stream_prefixes(repo)
    assert isinstance(priv_ids, set)
    ep_dirs, _priv_epics = cns_digest._discover_epics(
        repo,
        exclude_private=True,
        private_prefixes=priv_prefs,
    )
    assert [d.name for d in ep_dirs] == ["EPIC_001_W2"]
    active_epics, _blockers = cns_digest._collect_strategy_epic_and_card_state(
        ep_dirs,
        exclude_private=True,
        private_stream_ids=priv_ids,
        repo_root=repo,
    )
    assert len(active_epics) == 1
    assert active_epics[0]["epic_id"] == "EPIC_001_W2"

    # Store usage_ledger.json in sqlite_local and verify _collect_usage_totals reads it with store=None.
    usage_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=sq_store.mount_id,
        logical_key=".cns-local/usage_ledger.json",
    )
    sq_store.write_cas(
        usage_ref,
        json.dumps(
            {
                "events": [
                    {
                        "ts": "2026-12-18T12:00:00Z",
                        "epic_id": "EPIC_001_W2",
                        "card_id": "S1-01",
                        "cost_usd": 1.25,
                        "total_tokens": 500,
                    }
                ]
            }
        ),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        mode=0o600,
    )
    totals = cns_digest._collect_finops_totals(
        repo,
        cutoff_epoch=0.0,
        exclude_private=True,
        private_epic_ids=set(),
        private_card_uids=set(),
    )
    assert totals["events_count"] == 1
    assert totals["cost_usd"] == pytest.approx(1.25)
