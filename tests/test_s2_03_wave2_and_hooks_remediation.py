"""Regression tests for S2-03 Remediation Slice 2 (Wave-2 modules, board/followon/sentinel, and hooks)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
HOOKS_DIR = REPO_ROOT / "plugins" / "antigravity-swarmcns" / "hooks"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_autopilot_kernel
import cns_board
import cns_bulk
import cns_chain
import cns_digest
import cns_followon
import cns_housekeep
import cns_init
import cns_intake
import cns_rollback
import cns_routing
import cns_sentinel
import cns_storage
import cns_storage_git
import cns_storage_leases
import cns_storage_sqlite
import cns_triggers
import cns_v19_gates
import epic


def _load_hook_module(name: str, filename: str) -> Any:
    path = HOOKS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _scope_hash(scope_id: str) -> str:
    return hashlib.sha256(scope_id.encode("utf-8")).hexdigest()[:16]


def _make_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    return repo


# ---------------------------------------------------------------------------
# 1. Board / Follow-on / Sentinel
# ---------------------------------------------------------------------------


def test_board_emit_private_event_cannot_be_downgraded_by_public_scope(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    ev = cns_board.emit_card_event(
        repo,
        event="card_freed",
        epic="EPIC_001_TST",
        card_id="C-01",
        status="todo",
        private=True,
        scope_id="public",
    )
    assert ev["private"] is True
    assert ev["scope_id"] == "local_private"

    pub_file = repo / ".cns-board" / "events.jsonl"
    assert not pub_file.exists() or pub_file.read_text(encoding="utf-8").strip() == ""
    assert cns_board.read_board_events(repo, viewer=cns_storage.ViewerContext.public_only()) == []
    priv_evs = cns_board.read_board_events(repo, viewer=cns_storage.ViewerContext.local_cli())
    assert [e["card_id"] for e in priv_evs] == ["C-01"]


def test_board_read_events_since_seq_does_not_drop_lower_seq_private_events(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    for idx in range(1, 6):
        cns_board.emit_card_event(
            repo,
            event="card_freed",
            epic="EPIC_PUB",
            card_id=f"P-{idx:02d}",
            status="todo",
            private=False,
        )
    cns_board.emit_card_event(
        repo,
        event="card_freed",
        epic="EPIC_PRIV",
        card_id="S-01",
        status="todo",
        private=True,
        scope_id="local_private",
    )
    events = cns_board.read_board_events(
        repo,
        since_seq=5,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert [e["card_id"] for e in events] == ["S-01"]


def test_board_watch_inbox_suppressed_for_public_only_viewer(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    inbox_work = repo / ".cns-local" / "streams" / "triage_inbox" / "_cns" / "work"
    inbox_work.mkdir(parents=True, exist_ok=True)
    with patch.object(cns_board, "_resolve_triage_inbox_work_dir_no_subproc") as mock_resolve:
        code, payload = cns_board.watch_board(
            repo,
            agent="pub-watcher",
            timeout_seconds=0.05,
            poll_interval=0.01,
            watch_inbox=True,
            viewer=cns_storage.ViewerContext.public_only(),
        )
    assert code == 0
    assert payload["event"] == "TIMEOUT"
    mock_resolve.assert_not_called()


def test_followon_add_cannot_downgrade_visibility_via_scope_id(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    res_priv = cns_followon.add_followon(
        repo,
        kind="implied",
        title="Secret local item",
        visibility="local_private",
        scope_id="public",
    )
    assert res_priv["followon"]["scope_id"] == "local_private"
    assert res_priv["followon"]["visibility"] == "local_private"

    res_rp = cns_followon.add_followon(
        repo,
        kind="implied",
        title="Repo private item",
        visibility="repo_private",
        scope_id="public",
    )
    assert res_rp["followon"]["scope_id"] == "repo_private"
    assert res_rp["followon"]["visibility"] == "repo_private"

    res_clamp = cns_followon.add_followon(
        repo,
        kind="implied",
        title="Still local private",
        visibility="local_private",
        scope_id="repo_private",
    )
    assert res_clamp["followon"]["scope_id"] == "local_private"

    pub_file = repo / ".cns-board" / "followons.json"
    assert not pub_file.exists()


def test_sentinel_sync_fails_closed_on_uncleared_viewer_and_derives_repo_private(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    ep_dir = repo / "specs" / "EPIC_010_RP"
    meta_dir = ep_dir / "_cns"
    work_dir = meta_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / "EPIC.md").write_text(
        "---\nid: EPIC_010_RP\ntitle: Repo Private Epic\nvisibility: repo_private\n---\n",
        encoding="utf-8",
    )
    (work_dir / "RP-01.md").write_text(
        "---\nid: RP-01\ntitle: Task\nstatus: todo\n---\n",
        encoding="utf-8",
    )

    cns_sentinel.set_sentinel(
        repo,
        "epic_010_rp",
        status="BLOCKED",
        error_summary="CI failed",
        scope_id="repo_private",
    )
    res = cns_sentinel.sync_epic_auto_sentinel(
        repo,
        ep_dir,
        viewer=cns_storage.ViewerContext.public_only(),
    )
    assert res["ok"] is False
    assert res["error"] == "viewer_not_cleared"
    assert not (repo / ".cns-board" / "sentinels" / "epic_010_rp.json").exists()

    chk = cns_sentinel.check_sentinel(
        repo,
        "epic_010_rp",
        scope_id="repo_private",
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert chk["status"] == "BLOCKED"


def test_sentinel_clear_scoped_multimount_check_and_non_git_head(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    reg = cns_storage.StoreRegistry()
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="sq1",
        repo_root=repo,
        in_memory=True,
        default_scope="local_private",
    )
    reg.register_mount("sq1", sq_store, root_path=None, default_scope="local_private")

    cns_sentinel.set_sentinel(
        repo,
        "chain-alpha",
        status="READY",
        ci_verified_green=True,
        scope_id="local_private",
        registry=reg,
        mount_id="sq1",
    )
    # mount_id=None must still find sentinel on non-default mount sq1
    chk = cns_sentinel.check_sentinel(
        repo,
        "chain-alpha",
        scope_id="local_private",
        registry=reg,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert chk["status"] == "READY"

    with pytest.raises(cns_storage.ScopeViolationError):
        cns_sentinel.clear_sentinel(
            repo,
            "chain-alpha",
            scope_id="local_private",
            registry=reg,
            viewer=cns_storage.ViewerContext.public_only(),
        )

    cleared = cns_sentinel.clear_sentinel(
        repo,
        "chain-alpha",
        scope_id="local_private",
        registry=reg,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert cleared["cleared"] is True
    chk_after = cns_sentinel.check_sentinel(
        repo,
        "chain-alpha",
        scope_id="local_private",
        registry=reg,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert chk_after["status"] == "MISSING"

    with patch.object(subprocess, "run") as mock_run:
        assert cns_sentinel._detect_git_head(repo, store=sq_store) == ""
        mock_run.assert_not_called()


# ---------------------------------------------------------------------------
# 2. Rollback
# ---------------------------------------------------------------------------


def test_rollback_gate_facade_matches_cns_v19_gates() -> None:
    assert cns_rollback.evaluate_decision_rollback_gate(
        actor_is_human=True,
        preview_sha_matched=True,
        epoch_matched=True,
        no_unrecorded_human_commits=True,
        non_destructive_if_merged_main=True,
        diamond_preserved=True,
    ) == cns_v19_gates.evaluate_decision_rollback_gate(
        actor_is_human=True,
        preview_sha_matched=True,
        epoch_matched=True,
        no_unrecorded_human_commits=True,
        non_destructive_if_merged_main=True,
        diamond_preserved=True,
    )


def test_rollback_non_git_validation_and_scope_preservation(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="sq_rb",
        repo_root=repo,
        in_memory=True,
        default_scope="public",
    )
    with pytest.raises(NotImplementedError):
        cns_rollback._execute_non_git_decision_rollback(
            repo, "DEC-001", store=sq_store, narrow_rule=True
        )
    with pytest.raises(NotImplementedError):
        cns_rollback._execute_non_git_decision_rollback(
            repo, "DEC-001", store=sq_store, resume=True
        )

    # Unknown decision fails closed
    unk = cns_rollback._execute_non_git_decision_rollback(
        repo, "NOT-A-DEC", store=sq_store, dry_run=True
    )
    assert unk["ok"] is False
    assert unk["gate_verdict"] == "deny_unknown_decision"

    # Seed public artifact and revision ledger so restore preserves scope_id="public"
    ref = cns_storage.ObjRef(backend="sqlite_local", mount="sq_rb", logical_key="docs/note.md")
    sq_store.write_cas(
        ref, "v1", expected_version=cns_storage.CREATE_IF_ABSENT, scope_id="public", mode=0o644
    )
    cs_prov = cns_storage_leases.StoreBackedChangeSetProvider(
        sq_store, mount_id="sq_rb", viewer=cns_storage.ViewerContext.local_cli(), scope_id="public"
    )
    r1 = cs_prov.record_revision(
        "rev-1",
        changed_refs=[ref],
        blobs={ref.logical_key: b"v1"},
    )
    sq_store.write_cas(
        ref, "v2", expected_version=cns_storage.UNCONDITIONAL, scope_id="public", mode=0o644
    )
    cs_prov.record_revision(
        "rev-2",
        parent_revision=r1,
        changed_refs=[ref],
        blobs={ref.logical_key: b"v2"},
    )

    preview = cns_rollback._execute_non_git_decision_rollback(
        repo,
        "DEC-007",
        store=sq_store,
        changesets=cs_prov,
        target_revision=r1,
        dry_run=True,
        actor="owner",
    )
    assert preview["ok"] is True

    # 1-char confirm_sha prefix must be rejected
    short_sha = cns_rollback._execute_non_git_decision_rollback(
        repo,
        "DEC-007",
        store=sq_store,
        changesets=cs_prov,
        target_revision=r1,
        confirm_sha=preview["preview_sha"][:1],
        actor="owner",
    )
    assert short_sha["ok"] is False
    assert short_sha["gate_verdict"] == "deny_preview_sha_mismatch"

    # Full >=8 hex prefix with actor="owner" succeeds and preserves scope_id="public"
    applied = cns_rollback._execute_non_git_decision_rollback(
        repo,
        "DEC-007",
        store=sq_store,
        changesets=cs_prov,
        target_revision=r1,
        confirm_sha=preview["preview_sha"][:8],
        actor="owner",
    )
    assert applied["ok"] is True
    after = sq_store.read(ref, viewer=cns_storage.ViewerContext.public_only())
    assert isinstance(after, cns_storage.Readable)
    assert after.scope_id == "public"
    assert after.as_text() == "v1"


# ---------------------------------------------------------------------------
# 3. Digest
# ---------------------------------------------------------------------------


def test_digest_private_stream_prefixes_and_finops_fail_closed(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="sq_dg",
        repo_root=repo,
        in_memory=True,
        default_scope="local_private",
    )
    streams_ref = cns_storage.ObjRef(
        backend="sqlite_local", mount="sq_dg", logical_key="cns/cns_local_streams.yaml"
    )
    sq_store.write_cas(
        streams_ref,
        "streams:\n  - id: secret\n    path: internal/private/secret\n",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id="local_private",
        mode=0o600,
    )
    with pytest.raises((cns_storage.ArtifactLockedError, cns_storage.ArtifactRedactedError)):
        cns_digest._collect_private_stream_prefixes(
            repo, store=sq_store, viewer=cns_storage.ViewerContext.public_only()
        )

    ledger_ref = cns_storage.ObjRef(
        backend="sqlite_local", mount="sq_dg", logical_key=".cns-local/usage_ledger.json"
    )
    sq_store.write_cas(
        ledger_ref,
        json.dumps({"events": []}),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id="local_private",
        mode=0o600,
    )
    with pytest.raises((cns_storage.ArtifactLockedError, cns_storage.ArtifactRedactedError)):
        cns_digest._collect_finops_totals(
            repo,
            cutoff_epoch=0.0,
            exclude_private=False,
            private_epic_ids=set(),
            private_card_uids=set(),
            store=sq_store,
            viewer=cns_storage.ViewerContext.public_only(),
        )


def test_digest_passes_eff_viewer_and_reuses_rewind_lessons(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    seen_viewers: list[Any] = []
    orig_rewind = cns_digest._collect_rewind_attempts

    def _spy_rewind(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        seen_viewers.append(kwargs.get("viewer"))
        return orig_rewind(*args, **kwargs)

    with patch.object(cns_digest, "_collect_rewind_attempts", side_effect=_spy_rewind):
        cns_digest.build_weekly_digest(repo, exclude_private=True, viewer=None)
    assert len(seen_viewers) == 1
    assert seen_viewers[0] is not None
    assert not seen_viewers[0].can_see("local_private")


# ---------------------------------------------------------------------------
# 4. Bulk (non-POSIX parse + SPI rollback)
# ---------------------------------------------------------------------------


def test_bulk_non_posix_parses_from_store_and_rolls_back_spi(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="sq_bk",
        repo_root=repo,
        in_memory=True,
        default_scope="public",
    )
    ep_dir = repo / "specs" / "EPIC_002_BK"
    work_dir = ep_dir / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    epic_rel = "specs/EPIC_002_BK/_cns/EPIC.md"
    c1_rel = "specs/EPIC_002_BK/_cns/work/BK-01.md"
    c2_rel = "specs/EPIC_002_BK/_cns/work/BK-02.md"
    c1_orig = "---\nid: BK-01\ntitle: One\nstatus: todo\n---\n\nBody 1\n"
    c2_orig = "---\nid: BK-02\ntitle: Two\nstatus: todo\n---\n\nBody 2\n"
    epic_md = "---\nid: EPIC_002_BK\ntitle: Bulk Test\n---\n"
    (ep_dir / "_cns" / "EPIC.md").write_text(epic_md, encoding="utf-8")
    (work_dir / "BK-01.md").write_text(c1_orig, encoding="utf-8")
    (work_dir / "BK-02.md").write_text(c2_orig, encoding="utf-8")
    sq_store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="sq_bk", logical_key=epic_rel),
        epic_md,
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id="public",
    )
    ref1 = cns_storage.ObjRef(backend="sqlite_local", mount="sq_bk", logical_key=c1_rel)
    ref2 = cns_storage.ObjRef(backend="sqlite_local", mount="sq_bk", logical_key=c2_rel)
    sq_store.write_cas(ref1, c1_orig, expected_version=cns_storage.CREATE_IF_ABSENT, scope_id="public")
    sq_store.write_cas(ref2, c2_orig, expected_version=cns_storage.CREATE_IF_ABSENT, scope_id="public")

    orig_write_cas = sq_store.write_cas
    orig_parse = epic.parse_card
    calls = {"n": 0, "parse_during_apply": 0}

    def _fail_second_write(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("injected mid-batch failure")
        return orig_write_cas(*args, **kwargs)

    def _spy_parse(*args: Any, **kwargs: Any) -> Any:
        if calls["n"] >= 1:
            calls["parse_during_apply"] += 1
        return orig_parse(*args, **kwargs)

    with (
        patch.object(sq_store, "write_cas", side_effect=_fail_second_write),
        patch.object(epic, "parse_card", side_effect=_spy_parse),
    ):
        with pytest.raises(RuntimeError, match="injected mid-batch failure"):
            cns_bulk.run_bulk_card_operation(
                repo,
                epic_paths=[ep_dir],
                include_private=True,
                set_priority=1,
                apply=True,
                store=sq_store,
                viewer=cns_storage.ViewerContext.local_cli(),
            )
    assert calls["parse_during_apply"] == 0
    after1 = sq_store.read(ref1, viewer=cns_storage.ViewerContext.local_cli())
    assert isinstance(after1, cns_storage.Readable)
    assert after1.as_text() == c1_orig


# ---------------------------------------------------------------------------
# 5. Intake & Routing
# ---------------------------------------------------------------------------


def test_intake_resolve_checks_viewer_before_mutex_and_parse(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    inbox_work = repo / ".cns-local" / "streams" / "triage_inbox" / "_cns" / "work"
    inbox_work.mkdir(parents=True, exist_ok=True)
    card_path = inbox_work / "INB-001.md"
    card_path.write_text(
        "---\nid: INB-001\ntitle: Private drop\nstatus: todo\nquarantine: true\nauto_dispatch: false\n---\n",
        encoding="utf-8",
    )
    os.chmod(card_path, 0o600)
    with (
        patch.object(cns_intake, "_acquire_intake_epic_mutex") as mock_lock,
        patch.object(epic, "parse_card") as mock_parse,
    ):
        with pytest.raises((cns_storage.ArtifactLockedError, cns_storage.ArtifactRedactedError)):
            cns_intake.resolve_intake_card(
                repo,
                card_id="INB-001",
                resolution_note="done",
                viewer=cns_storage.ViewerContext.public_only(),
            )
    mock_lock.assert_not_called()
    mock_parse.assert_not_called()


def test_intake_bridge_config_permission_error_and_non_git_ls_files(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="sq_in",
        repo_root=repo,
        in_memory=True,
        default_scope="local_private",
    )
    cand = repo / ".cns-local" / "inbox_bridge.yaml"
    with patch.object(subprocess, "run") as mock_run:
        cns_intake._assert_safe_bridge_config_path(cand, repo_root=repo, store=sq_store)
        mock_run.assert_not_called()

    with patch.object(cns_intake, "_assert_safe_bridge_config_path", side_effect=PermissionError("sandbox")):
        cfg = cns_intake.load_inbox_bridge_config(repo)
        assert cfg["config_path"] is None


def test_routing_skips_entry_points_scan_when_extensions_disabled(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    import cns_extensions

    with patch.object(cns_extensions, "has_installed_extensions") as mock_has:
        cns_routing.resolve_intake_route(repo, title="hello", body="world", resolve_dns=False)
        mock_has.assert_not_called()


# ---------------------------------------------------------------------------
# 6. Chain, Autopilot Kernel, Housekeep, Init, Triggers
# ---------------------------------------------------------------------------


def test_chain_status_forwards_store_and_viewer_on_posix(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    chains_dir = repo / ".cns-local" / "chains"
    chains_dir.mkdir(parents=True, exist_ok=True)
    (chains_dir / "ch-1.state.json").write_text(
        json.dumps({"chain_id": "ch-1", "status": "approved", "visibility": "local_private"}),
        encoding="utf-8",
    )
    git_store = cns_storage_git.GitPlainStore(repo_root=repo)
    with pytest.raises((cns_storage.ArtifactLockedError, cns_storage.ArtifactRedactedError)):
        cns_chain.get_chain_status(
            repo,
            "ch-1",
            store=git_store,
            viewer=cns_storage.ViewerContext.public_only(),
        )


def test_autopilot_kernel_status_log_cap_and_locked_row_and_non_posix_write(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="sq_ak",
        repo_root=repo,
        in_memory=True,
        default_scope="local_private",
    )
    seen_limits: list[Any] = []

    def _fake_read_append_log(ref: Any, *, viewer: Any = None, limit: int = 500) -> list[dict[str, Any]]:
        seen_limits.append(limit)
        return [{"seq": 1, "locked": True, "scope_id": "local_private"}]

    with patch.object(sq_store, "read_append_log", create=True, side_effect=_fake_read_append_log):
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_autopilot_kernel._read_status_log_unlocked(
                repo, store=sq_store, viewer=cns_storage.ViewerContext.public_only()
            )
    assert seen_limits == [cns_autopilot_kernel.MAX_LEDGER_ENTRIES_CAP]

    entry = cns_autopilot_kernel.append_autopilot_status_entry(
        repo,
        {"epic_id": "EPIC_001_AK", "state": "running"},
        store=sq_store,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert entry["seq"] == 1


def test_housekeep_dedup_fails_closed_when_store_supplied(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    priv_dir = cns_intake.resolve_triage_inbox_epic_dir(repo)
    priv_work = priv_dir / "_cns" / "work"
    priv_work.mkdir(parents=True, exist_ok=True)
    card = priv_work / "INB-099.md"
    card.write_text("---\nid: INB-099\ntitle: Priv\nstatus: todo\n---\n", encoding="utf-8")
    os.chmod(card, 0o600)
    git_store = cns_storage_git.GitPlainStore(repo_root=repo)
    with pytest.raises((cns_storage.ArtifactLockedError, cns_storage.ArtifactRedactedError)):
        cns_housekeep._collect_open_housekeep_fingerprints(
            repo,
            exclude_private=False,
            store=git_store,
            viewer=cns_storage.ViewerContext.public_only(),
        )


def test_init_badge_snippet_skips_git_on_non_git_store(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="sq_init",
        repo_root=repo,
        in_memory=True,
        default_scope="public",
    )
    with patch.object(subprocess, "run") as mock_run:
        snippet = cns_init.build_verified_badge_snippet(repo, store=sq_store)
        mock_run.assert_not_called()
    assert "<owner>/<repo>" in snippet


def test_triggers_evaluate_repo_wake_ons_forwards_store_and_viewer(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    work_dir = repo / "specs" / "EPIC_003_TR" / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "T-01.md").write_text(
        "---\nid: T-01\ntitle: Deferred\nstatus: deferred\nwake_on:\n  date: '2099-01-01'\n---\n",
        encoding="utf-8",
    )
    git_store = cns_storage_git.GitPlainStore(repo_root=repo)
    pub_viewer = cns_storage.ViewerContext.public_only()
    captured: list[tuple[Any, Any]] = []
    orig_eval = cns_triggers.evaluate_wake_on

    def _spy(*args: Any, **kwargs: Any) -> dict[str, Any]:
        captured.append((kwargs.get("store"), kwargs.get("viewer")))
        return orig_eval(*args, **kwargs)

    with patch.object(cns_triggers, "evaluate_wake_on", side_effect=_spy):
        cns_triggers.scan_repo_wake_triggers(repo, store=git_store, viewer=pub_viewer)
    assert captured == [(git_store, pub_viewer)]


# ---------------------------------------------------------------------------
# 7. Hooks (cns_followon_harvest.py & cns_board_poll.py)
# ---------------------------------------------------------------------------


def test_hooks_scoped_followons_harvest_strict_mode_and_radar(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    harvest = _load_hook_module("cns_followon_harvest_test", "cns_followon_harvest.py")
    poll = _load_hook_module("cns_board_poll_test", "cns_board_poll.py")

    extracted = [
        {"title": "Mount scoped task", "kind": "implied", "severity": "P1", "scope_id": "mount:alpha"},
        {"title": "Downgrade attempt", "kind": "implied", "severity": "P2", "visibility": "local_private", "scope_id": "public"},
        {"title": "Unknown scope fails closed", "kind": "implied", "severity": "P2", "scope_id": "bad/scope!"},
        {"title": "Public task", "kind": "implied", "severity": "P2"},
    ]
    added = harvest._auto_harvest_items(repo, extracted, session_id="sess-1", agent="tester")
    assert added == 4

    pub_file = repo / ".cns-board" / "followons.json"
    pub_data = json.loads(pub_file.read_text(encoding="utf-8"))
    assert [it["title"] for it in pub_data["items"]] == ["Public task"]

    mount_file = repo / ".cns-board" / "scopes" / _scope_hash("mount:alpha") / "followons.json"
    assert mount_file.is_file()
    assert stat.S_IMODE(mount_file.stat().st_mode) == 0o600
    mount_data = json.loads(mount_file.read_text(encoding="utf-8"))
    assert mount_data["scope_id"] == "mount:alpha"
    assert [it["title"] for it in mount_data["items"]] == ["Mount scoped task"]

    priv_file = repo / ".cns-board" / "scopes" / _scope_hash("local_private") / "followons.json"
    assert priv_file.is_file()
    assert stat.S_IMODE(priv_file.stat().st_mode) == 0o600
    priv_titles = {it["title"] for it in json.loads(priv_file.read_text(encoding="utf-8"))["items"]}
    assert priv_titles == {"Downgrade attempt", "Unknown scope fails closed"}

    # Strict-mode _find_unlogged_items must scan scopes/*/followons.json
    assert harvest._find_unlogged_items(repo, extracted, session_id="sess-1") == []

    # _is_strict_mode detects framework/cns_repo_config.yaml and root cns_repo_config.yaml
    (repo / "cns_repo_config.yaml").write_text("followons:\n  strict_stop_hook: true\n", encoding="utf-8")
    assert harvest._is_strict_mode(repo) is True

    # _inspect_followon_radar aggregates across public + scoped followons.json
    radar = poll._inspect_followon_radar(repo)
    assert radar == "[CNS FOLLOW-ONS] open=4 (high=1)"
