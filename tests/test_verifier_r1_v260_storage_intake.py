"""Regression tests for verifier Round-1 findings P1-1, P1-2, and P0-1."""

from __future__ import annotations

from pathlib import Path
import sys
import yaml

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_board
import cns_bulk
import cns_chain
import cns_gc
import cns_human_wait
import cns_hygiene
import cns_intake
import cns_reflex
import cns_storage
import cns_storage_companion_git
import cns_storage_sqlite
import cns_triggers


def _write_sqlite_default_config(root: Path, *, extra_streams: list[dict] | None = None) -> None:
    cfg_dir = root / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg: dict = {
        "storage": {
            "default_backend": "sqlite_local",
            "db_dir": ".cns-local/sqlite_store",
        }
    }
    if extra_streams is not None:
        cfg["streams"] = extra_streams
    (cfg_dir / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )


def _seed_sqlite_epic(
    store: cns_storage_sqlite.SqliteLocalStore,
    epic_rel: str,
    epic_id: str,
    *,
    status: str = "active",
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
        f"status: {status}\n"
        f"scope_id: {scope_id}\n"
        f"---\n\n"
        f"# {epic_id}\n"
    )
    store.write_cas(ref, text, expected_version=cns_storage.UNCONDITIONAL, scope_id=scope_id)


def _seed_sqlite_card(
    store: cns_storage_sqlite.SqliteLocalStore,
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
        "created": "2026-12-01",
        "updated": "2026-12-01",
    }
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False).strip()
    text = f"---\n{fm}\n---\n\n# {card_id} — {title}\n\n## Scope\n\n{body}\n\n## History\n\n- 2026-12-01 — created.\n"
    ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=store.mount_id,
        logical_key=f"{epic_rel}/_cns/work/{card_id}.md",
    )
    store.write_cas(ref, text, expected_version=cns_storage.UNCONDITIONAL, scope_id=scope_id)
    return ref


def _write_disk_epic(root: Path, rel: str, epic_id: str) -> Path:
    ep = root / rel
    meta_dir = ep / "_cns"
    work_dir = meta_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: Epic {epic_id}\nstatus: active\n---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    return ep


def _write_disk_card(
    ep: Path,
    card_id: str,
    *,
    title: str,
    body: str,
    scope_id: str = "public",
    status: str = "todo",
    tags: list[str] | None = None,
) -> Path:
    meta = {
        "id": card_id,
        "title": title,
        "stage": "S1",
        "lane": None,
        "gate": None,
        "status": status,
        "scope_id": scope_id,
        "owner": None,
        "depends_on": [],
        "decisions": [],
        "spec": [],
        "evidence": [],
        "tags": tags or [],
        "created": "2026-12-01",
        "updated": "2026-12-01",
    }
    fm = yaml.safe_dump(meta, sort_keys=False).strip()
    p = ep / "_cns" / "work" / f"{card_id}.md"
    p.write_text(
        f"---\n{fm}\n---\n\n# {card_id} — {title}\n\n## Scope\n\n{body}\n\n## History\n\n- 2026-12-01 — created.\n",
        encoding="utf-8",
    )
    return p


def test_p1_1_to_ref_infers_sqlite_and_companion_mount_and_rejects_symlink(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write_sqlite_default_config(repo)
    reg = cns_storage.StoreRegistry.for_repo(repo)
    ref = reg.to_ref(repo / "specs" / "EPIC_001" / "_cns" / "work" / "S1-01.md")
    assert ref.backend == "sqlite_local"
    assert ref.mount == "default"
    assert ref.logical_key == "specs/EPIC_001/_cns/work/S1-01.md"

    # Companion mount inference (both absolute path match and explicit mount=)
    import subprocess

    vault_root = tmp_path / "vault"
    (vault_root / "specs" / "EPIC_V" / "_cns" / "work").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(vault_root)], check=True)
    vault_card = vault_root / "specs" / "EPIC_V" / "_cns" / "work" / "S1-01.md"
    vault_card.write_text("---\nid: S1-01\ntitle: Vault\nstatus: todo\n---\n", encoding="utf-8")

    reg2 = cns_storage.StoreRegistry(repo_root=repo)
    gp_repo = tmp_path / "gp_repo"
    gp_repo.mkdir()
    from cns_storage_git import GitPlainStore

    reg2.register_mount("default", GitPlainStore(gp_repo), root_path=gp_repo)
    vault_store = cns_storage_companion_git.CompanionGitStore(
        vault_root,
        mount_id="vault",
        primary_repo_root=gp_repo,
    )
    reg2.register_mount("vault", vault_store, root_path=vault_root)

    inferred_abs = reg2.to_ref(vault_card)
    assert inferred_abs.mount == "vault"
    assert inferred_abs.backend == "companion_git"
    assert inferred_abs.logical_key == "specs/EPIC_V/_cns/work/S1-01.md"

    inferred_explicit = reg2.to_ref("specs/EPIC_V/_cns/work/S1-01.md", mount="vault")
    assert inferred_explicit.mount == "vault"
    assert inferred_explicit.backend == "companion_git"

    # Symlink inside default pointing into companion mount MUST still be rejected.
    sym = gp_repo / "escape_link"
    sym.symlink_to(vault_card)
    with pytest.raises(cns_storage.PathEscapeError):
        reg2.to_ref(sym)


def test_p1_1_has_configured_storage_mounts_variants(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    cfg_path = repo / "cns" / "cns_repo_config.yaml"

    cfg_path.write_text("storage:\n  default_backend: git_plain\n", encoding="utf-8")
    assert cns_board._has_configured_storage_mounts(repo) is False

    cfg_path.write_text("storage:\n  default_backend: sqlite_local\n", encoding="utf-8")
    assert cns_board._has_configured_storage_mounts(repo) is True

    cfg_path.write_text("storage:\n  backend: sqlite_local\n", encoding="utf-8")
    assert cns_board._has_configured_storage_mounts(repo) is True

    cfg_path.write_text(
        "storage:\n  mounts:\n    vault:\n      backend: companion_git\n      path: ../vault\n",
        encoding="utf-8",
    )
    assert cns_board._has_configured_storage_mounts(repo) is True

    cfg_path.write_text(
        "storage:\n  mounts:\n    - mount_id: vault\n      backend: companion_git\n      path: ../vault\n",
        encoding="utf-8",
    )
    assert cns_board._has_configured_storage_mounts(repo) is True


def test_p1_1_wave2_default_sqlite_backend_with_store_none(tmp_path: Path) -> None:
    repo = tmp_path / "sqlite_default_repo"
    repo.mkdir()
    _write_sqlite_default_config(repo)

    # 1. cns_intake.create_intake_drop with store=None
    drop_res = cns_intake.create_intake_drop(
        repo,
        title="Default SQLite Drop",
        body="Stored without explicit store kwarg.",
        source_channel="cli",
        enforce_rate_limit=False,
        notify_board=False,
    )
    assert drop_res["ok"] is True
    assert not (repo / ".cns-local" / "streams" / "inbox" / "_cns" / "work").exists()

    # 2. cns_human_wait.request_human_wait with store=None
    wait_res = cns_human_wait.request_human_wait(
        repo,
        "EPIC_001_TST",
        "S1-01",
        awaiting_kind="permission",
        reason="Need approval",
    )
    assert wait_res["ok"] is True

    # 3. cns_chain.plan_chain(..., save=True) with store=None
    manifest = {
        "schema_version": 1,
        "chain_id": "ch-sqlite-default",
        "title": "SQLite Default Chain",
        "mode": "background",
        "worktree_mode": "isolated",
        "visibility": "public",
        "streams": [
            {
                "id": "s1",
                "title": "Stream 1",
                "adapter": "print_only",
                "prompt": "Parity dry run",
                "owns_paths": ["README.md"],
            }
        ],
    }
    chain_res = cns_chain.plan_chain(repo, manifest, save=True)
    assert chain_res["ok"] is True
    assert str(chain_res["draft_path"]).startswith("cns://sqlite_local/")

    # 4. cns_reflex.reset_reflex_state with store=None
    reflex_res = cns_reflex.reset_reflex_state(repo)
    assert reflex_res["ok"] is True

    # 5. cns_triggers.evaluate_schedule_due with store=None
    sched_res = cns_triggers.evaluate_schedule_due(
        "nightly-audit",
        "0 9 * * *",
        repo_root=repo,
        record=True,
    )
    assert "ticks" in sched_res

    # 6. cns_hygiene.audit_backlog_hygiene & cns_gc.scan_shipped_drift with store=None
    sq_store = cns_storage.StoreRegistry.for_repo(repo).get_provider()
    _seed_sqlite_epic(sq_store, "specs/EPIC_001_TST", "EPIC_001_TST")
    _seed_sqlite_card(
        sq_store,
        "specs/EPIC_001_TST",
        "S1-01",
        title="SQLite Public Card",
        status="todo",
        scope_id=cns_storage.SCOPE_PUBLIC,
        body="Shipped check body.",
    )
    hyg = cns_hygiene.audit_backlog_hygiene(repo)
    assert hyg["summary"]["epics_scanned"] == 1
    assert hyg["summary"]["total_cards"] == 1

    gc_scan = cns_gc.scan_shipped_drift(repo, include_private=True)
    # Includes EPIC_001_TST plus the private #1 Inbox epic created in step 1.
    assert gc_scan["epics_scanned"] == 2
    assert gc_scan["cards_scanned"] == 2


def test_p1_2_intake_triage_transitions_sqlite_local_parity(tmp_path: Path) -> None:
    repo = tmp_path / "intake_sqlite_repo"
    repo.mkdir()
    _write_sqlite_default_config(
        repo,
        extra_streams=[
            {
                "id": "ideas",
                "title": "Ideas",
                "path": ".cns-local/streams/ideas",
                "private": True,
                "kind": "notes",
            }
        ],
    )
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo,
        in_memory=True,
        default_scope=cns_storage.SCOPE_REPO_PRIVATE,
    )
    _seed_sqlite_epic(sq_store, "specs/EPIC_001_PRJ", "EPIC_001_PRJ", scope_id=cns_storage.SCOPE_PUBLIC)
    viewer = cns_storage.ViewerContext.local_cli()
    leases = sq_store.lease_provider()

    # 1. drop_intake_card on sqlite_local
    d1 = cns_intake.create_intake_drop(
        repo,
        title="Noise report",
        body="Drop me.",
        source_channel="cli",
        enforce_rate_limit=False,
        notify_board=False,
        store=sq_store,
        viewer=viewer,
        leases=leases,
    )
    dropped = cns_intake.drop_intake_card(
        repo,
        card_id=d1["card_id"],
        rationale="Duplicate noise",
        actor="human_triage",
        store=sq_store,
        viewer=viewer,
        leases=leases,
    )
    assert dropped["ok"] is True
    assert dropped["status"] == "dropped"

    # 2. promote_intake_card -> resolve_ship_notify_targets -> draft_intake_reply on sqlite_local
    d2 = cns_intake.create_intake_drop(
        repo,
        title="Feature request",
        body="Please add offline sqlite triage.",
        source_channel="email_gmail",
        sender="Alice",
        sender_email="alice@example.org",
        reply_to="alice@example.org",
        enforce_rate_limit=False,
        notify_board=False,
        store=sq_store,
        viewer=viewer,
        leases=leases,
    )
    promoted = cns_intake.promote_intake_card(
        repo,
        card_id=d2["card_id"],
        to_epic="EPIC_001_PRJ",
        stage="S1",
        visibility="public",
        confirm=True,
        actor="human_triage",
        store=sq_store,
        viewer=viewer,
        leases=leases,
    )
    assert promoted["ok"] is True
    assert promoted["promoted_from"] == d2["card_id"]
    assert not (repo / "specs").exists()

    targets = cns_intake.resolve_ship_notify_targets(
        repo,
        promoted["dest_uid"],
        store=sq_store,
        viewer=viewer,
    )
    assert targets["ok"] is True
    assert targets["has_targets"] is True
    assert targets["targets"][0]["target_ref"] == "alice@example.org"

    draft = cns_intake.draft_intake_reply(
        repo,
        promoted["dest_uid"],
        summary="Shipped offline sqlite triage.",
        use_recall=False,
        store=sq_store,
        viewer=viewer,
        leases=leases,
    )
    assert draft["ok"] is True
    assert draft["inb_card_id"] == d2["card_id"]
    assert not (repo / ".cns-local" / "intake_reply_drafts.json").exists()

    # 3. route_intake_card (markdown stream fallback) on sqlite_local
    d3 = cns_intake.create_intake_drop(
        repo,
        title="Future idea",
        body="Idea details.",
        source_channel="cli",
        enforce_rate_limit=False,
        notify_board=False,
        store=sq_store,
        viewer=viewer,
        leases=leases,
    )
    routed = cns_intake.route_intake_card(
        repo,
        card_id=d3["card_id"],
        to_stream="ideas",
        actor="human_triage",
        store=sq_store,
        viewer=viewer,
        leases=leases,
    )
    assert routed["ok"] is True
    assert routed["to_stream"] == "ideas"
    assert not (repo / ".cns-local" / "streams" / "ideas").exists()


def test_p0_1_bulk_and_hygiene_enforce_viewer_scope_no_oracle_no_dos(tmp_path: Path) -> None:
    repo = tmp_path / "bulk_scope_repo"
    repo.mkdir()
    ep = _write_disk_epic(repo, "specs/EPIC_001", "EPIC_001")
    _write_disk_card(
        ep,
        "S1-PUB",
        title="Public Feature",
        body="Safe public roadmap item.",
        scope_id="public",
    )
    _write_disk_card(
        ep,
        "S1-SECRET",
        title="Confidential Merger Plan",
        body="Codeword ProjectOmega secret details.",
        scope_id="local_private",
    )

    pub_viewer = cns_storage.ViewerContext.public_only()

    # Zero substring oracle on private sibling card (omitted fail-closed by store.list_refs)
    oracle_res = cns_bulk.run_bulk_card_operation(
        repo,
        epic_paths="specs/EPIC_001",
        match_text="ProjectOmega",
        include_private=False,
        viewer=pub_viewer,
    )
    assert oracle_res["matched_count"] == 0
    assert "S1-SECRET" not in repr(oracle_res)
    assert "ProjectOmega" not in repr(oracle_res)
    assert "Confidential Merger Plan" not in repr(oracle_res)

    # Zero ArtifactLockedError DoS when mutating public card alongside locked sibling
    mut_res = cns_bulk.run_bulk_card_operation(
        repo,
        epic_paths="specs/EPIC_001",
        add_tags=["t1"],
        include_private=False,
        apply=False,
        viewer=pub_viewer,
    )
    assert mut_res["ok"] is True
    assert [c["card_id"] for c in mut_res["matched_cards"]] == ["S1-PUB"]
    assert "S1-SECRET" not in repr(mut_res)

    # Hygiene must never leak Confidential Merger Plan title to public viewer
    hyg = cns_hygiene.audit_backlog_hygiene(
        repo,
        exclude_private=True,
        include_private=False,
        viewer=pub_viewer,
    )
    assert "Confidential Merger Plan" not in repr(hyg)
    assert "ProjectOmega" not in repr(hyg)

    # Pure sqlite_local bulk discovery + apply with zero disk .md files
    sq_repo = tmp_path / "bulk_sq_repo"
    sq_repo.mkdir()
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=sq_repo,
        in_memory=True,
        default_scope=cns_storage.SCOPE_PUBLIC,
    )
    _seed_sqlite_epic(sq_store, "specs/EPIC_001", "EPIC_001", scope_id=cns_storage.SCOPE_PUBLIC)
    _seed_sqlite_card(
        sq_store,
        "specs/EPIC_001",
        "S1-SQ",
        title="SQLite Bulk Target",
        body="Body text.",
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    sq_res = cns_bulk.run_bulk_card_operation(
        sq_repo,
        epic_paths="specs/EPIC_001",
        add_tags=["sqlite-tag"],
        apply=True,
        store=sq_store,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert sq_res["ok"] is True
    assert sq_res["modified_count"] == 1
    assert not (sq_repo / "specs").exists()
