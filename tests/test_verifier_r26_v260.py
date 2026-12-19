"""Regression tests for Verifier Round-26 findings P1-R26-1 and P1-R26-2."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(FW), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_recall  # noqa: E402
import cns_recall_shards  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
from test_verifier_r12_v260_b import _make_r12_b_repo  # noqa: E402


def _make_wrapper(repo: Path) -> tuple[cns_storage.StoreRegistry, cns_recall._SidecarNarrowingStoreWrapper]:
    reg = cns_storage.StoreRegistry.for_repo(repo)
    mount = reg.get_mount(cns_storage.DEFAULT_MOUNT)
    scope_map, sidecar_ok = cns_recall._load_sidecar_scope_map_fail_closed(repo)
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        mount.provider,
        repo_root=repo,
        mount_root_path=getattr(mount, "root_path", None),
        scope_map=scope_map,
        sidecar_ok=sidecar_ok,
        scope_floor=mount.default_scope,
    )
    return reg, wrapper


def test_p1_r26_1_mixed_case_and_conflicting_isolated_scopes(tmp_path: Path, caplog) -> None:
    """P1-R26-1: Mixed-case isolated visibility and conflicting isolated scopes must match and fail closed."""
    assert cns_recall._is_valid_isolated_scope("Mount:Vault") is True
    assert cns_recall._is_valid_isolated_scope("TENANT:Acme") is True
    assert cns_recall._is_valid_isolated_scope("Stream:Sec1") is True
    assert cns_recall._is_valid_isolated_scope("mount:bad!!") is False
    assert cns_recall._is_valid_isolated_scope("public") is False

    # Unit checks for _infer_front_matter_scope
    fm_mixed = b"---\nvisibility: Mount:Vault\n---\nbody\n"
    assert cns_storage_git._infer_front_matter_scope("a.md", fm_mixed) == "mount:vault"

    fm_conflict_1 = b"---\nscope_id: mount:vault\nvisibility: mount:vault\nvisibility: mount:other\n---\n"
    fm_conflict_2 = b"---\nscope_id: mount:vault\nvisibility: mount:other\nvisibility: mount:vault\n---\n"
    fm_conflict_bad = b"---\nscope_id: mount:vault\nvisibility: mount:vault\nvisibility: mount:bad!!\n---\n"
    assert cns_storage_git._infer_front_matter_scope("c1.md", fm_conflict_1) == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_storage_git._infer_front_matter_scope("c2.md", fm_conflict_2) == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_storage_git._infer_front_matter_scope("cb.md", fm_conflict_bad) == cns_storage.SCOPE_LOCAL_PRIVATE

    # Unit checks for _derive_scope_id / _derive_ledger_entry_scope
    assert cns_recall._derive_scope_id(explicit_scope="mount:vault", visibility="mount:other") == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_recall._derive_scope_id(explicit_scope="mount:vault", visibility="mount:bad!!") == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_recall._derive_scope_id(explicit_scope="mount:vault", visibility="Mount:Vault") == "mount:vault"
    assert cns_recall._derive_scope_id(explicit_scope="mount:vault", visibility="private") == "mount:vault"
    assert cns_recall._derive_ledger_entry_scope({"scope_id": "mount:vault", "visibility": "mount:other"}) == cns_storage.SCOPE_LOCAL_PRIVATE

    # End-to-end across GitPlainStore, corpus query_recall, and shard_provider
    repo = _make_r12_b_repo(tmp_path)
    ep_pub = repo / "specs" / "EPIC_001_PUB"
    (ep_pub / "_cns" / "work" / "S1-CASE-MNT.md").write_text(
        "---\nid: S1-CASE-MNT\ntitle: CaseMnt\nstatus: todo\nstage: S1\nvisibility: Mount:Vault\n---\nTOK_CASE_MNT_1\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_CONFLICT_ISO.md").write_text(
        "---\ntitle: ConflictIso\nscope_id: mount:vault\nvisibility: mount:other\n---\nTOK_CONFLICT_ISO_2\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_DUP_ISO_ORDER1.md").write_text(
        "---\ntitle: DupIso1\nscope_id: mount:vault\nvisibility: mount:vault\nvisibility: mount:other\n---\nTOK_DUP_ISO_1\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_DUP_ISO_ORDER2.md").write_text(
        "---\ntitle: DupIso2\nscope_id: mount:vault\nvisibility: mount:other\nvisibility: mount:vault\n---\nTOK_DUP_ISO_2\n",
        encoding="utf-8",
    )

    v_rp = cns_storage.ViewerContext.create(visible={"public", "repo_private"})
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_mnt = cns_storage.ViewerContext.create(visible={"public", "mount:vault"})
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )

    gp = cns_storage_git.get_git_plain_store(repo)
    ref_case = cns_storage.ObjRef(
        backend="git_plain",
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key="specs/EPIC_001_PUB/_cns/work/S1-CASE-MNT.md",
    )
    assert isinstance(gp.read(ref_case, viewer=v_lp), cns_storage.Locked)
    assert isinstance(gp.read(ref_case, viewer=v_mnt), cns_storage.Readable)

    for rel in (
        "specs/EPIC_001_PUB/SPEC_CONFLICT_ISO.md",
        "specs/EPIC_001_PUB/SPEC_DUP_ISO_ORDER1.md",
        "specs/EPIC_001_PUB/SPEC_DUP_ISO_ORDER2.md",
    ):
        ref_c = cns_storage.ObjRef(
            backend="git_plain",
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key=rel,
        )
        assert isinstance(gp.read(ref_c, viewer=v_mnt), cns_storage.Locked)
        assert isinstance(gp.read(ref_c, viewer=v_lp), cns_storage.Readable)

    reg = cns_storage.StoreRegistry.for_repo(repo)
    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_all)

    with caplog.at_level(logging.WARNING):
        # Corpus refresh
        assert not (cns_recall.query_recall(repo, "TOK_CASE_MNT_1", viewer=v_lp, exclude_private=False, refresh=True).get("anchors") or [])
        assert cns_recall.query_recall(repo, "TOK_CASE_MNT_1", viewer=v_mnt, exclude_private=False, refresh=False).get("anchors")
        # Shards
        assert not (cns_recall.query_recall(repo, "TOK_CASE_MNT_1", viewer=v_lp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors") or [])
        assert cns_recall.query_recall(repo, "TOK_CASE_MNT_1", viewer=v_mnt, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")

        for tok in ("TOK_CONFLICT_ISO_2", "TOK_DUP_ISO_1", "TOK_DUP_ISO_2"):
            assert not (cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=False).get("anchors") or [])
            assert not (cns_recall.query_recall(repo, tok, viewer=v_mnt, exclude_private=False, refresh=False).get("anchors") or [])
            assert not (cns_recall.query_recall(repo, tok, viewer=v_mnt, exclude_private=False, refresh=False, shard_provider=sp).get("anchors") or [])
            assert cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False).get("anchors")
            assert cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")

    spurious = [r.getMessage() for r in caplog.records if "Unrecognized visibility" in r.getMessage() and "mount:vault" in r.getMessage().lower()]
    assert not spurious, f"Unexpected unrecognized visibility warnings: {spurious}"


def test_p1_r26_2_wrapper_list_refs_stat_incremental_sync_and_md_case(tmp_path: Path) -> None:
    """P1-R26-2: Wrapper list_refs/stat/read must enforce policy clamp for .md/.MD/.markdown and incremental sync."""
    import yaml

    repo = _make_r12_b_repo(tmp_path)
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg.setdefault("privacy", {})["repo_posture"] = "public"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    ep_pub = repo / "specs" / "EPIC_001_PUB"
    (ep_pub / "_cns" / "work" / "S1-PUB-BUILTIN.md").write_text(
        "---\nid: S1-PUB-BUILTIN\ntitle: PubBuiltin\nstatus: todo\nstage: S1\nscope_id: public\ntags: [crm]\n---\nTOK_PUB_BUILTIN_CRM\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_UPPER_CRM.MD").write_text(
        "---\ntitle: UpperCrm\nscope_id: public\ntags: [crm]\n---\nTOK_UPPER_CRM_MD\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_MARKDOWN_CRM.markdown").write_text(
        "---\ntitle: MarkdownCrm\nscope_id: public\ntags: [crm]\n---\nTOK_MARKDOWN_CRM\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_TAG_FLIP.md").write_text(
        "---\ntitle: TagFlip\nscope_id: repo_private\ntags: [secret-lp-tag]\n---\nTOK_A1_TAG\n",
        encoding="utf-8",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_rp = cns_storage.ViewerContext.create(visible={"public", "repo_private"})
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )

    reg, wrapper = _make_wrapper(repo)
    pub_keys = {e.ref.logical_key for e in wrapper.list_refs(viewer=v_pub)}
    all_entries = {e.ref.logical_key: e for e in wrapper.list_refs(viewer=v_all)}
    for rel in (
        "specs/EPIC_001_PUB/_cns/work/S1-PUB-BUILTIN.md",
        "specs/EPIC_001_PUB/SPEC_UPPER_CRM.MD",
        "specs/EPIC_001_PUB/SPEC_MARKDOWN_CRM.markdown",
    ):
        assert rel not in pub_keys, f"{rel} leaked to public list_refs"
        assert all_entries[rel].scope_id == cns_storage.SCOPE_LOCAL_PRIVATE, f"{rel} wrong list_refs scope"
        ref = cns_storage.ObjRef(backend="git_plain", mount=cns_storage.DEFAULT_MOUNT, logical_key=rel)
        assert isinstance(wrapper.stat(ref, viewer=v_pub), cns_storage.Locked), f"{rel} leaked to public stat"
        st_all = wrapper.stat(ref, viewer=v_all)
        assert isinstance(st_all, (cns_storage.ArtifactEntry, cns_storage.ArtifactMeta)) and st_all.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE
        assert isinstance(wrapper.read(ref, viewer=v_rp), cns_storage.Locked), f"{rel} leaked to repo_private read"

    # Initial sync before force_private_tags is added: SPEC_TAG_FLIP.md is in repo_private
    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_all, force_full=True)
    for tok in ("TOK_UPPER_CRM_MD", "TOK_MARKDOWN_CRM", "TOK_PUB_BUILTIN_CRM"):
        assert not (cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors") or [])
        assert cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")
    assert cns_recall.query_recall(repo, "TOK_A1_TAG", viewer=v_rp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")

    # Mutate cns_repo_config.yaml to add force_private_tags: [secret-lp-tag], then run incremental sync
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg.setdefault("privacy", {})["force_private_tags"] = ["secret-lp-tag"]
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_all, force_full=False)
    assert not (cns_recall.query_recall(repo, "TOK_A1_TAG", viewer=v_rp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors") or []), (
        "TOK_A1_TAG leaked to repo_private after incremental sync following force_private_tags edit"
    )
    assert cns_recall.query_recall(repo, "TOK_A1_TAG", viewer=v_lp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")


def test_p1_r26_2_decisions_and_epic_frontmatter_policy_clamping(tmp_path: Path) -> None:
    """P1-R26-2: DECISIONS.md and EPIC.md YAML frontmatter tags:[crm] must clamp across all surfaces."""
    import yaml

    repo = _make_r12_b_repo(tmp_path)
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg.setdefault("privacy", {})["repo_posture"] = "public"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    # DECISIONS.md with scope_id: public + tags: [crm]
    ep_pub = repo / "specs" / "EPIC_001_PUB"
    (ep_pub / "_cns" / "DECISIONS.md").write_text(
        "---\nscope_id: public\ntags: [crm]\n---\n# Decisions\n\n"
        "## D-20261219-95 — Unmarked crm frontmatter decision\n"
        "- **Status:** active\n"
        "- **Rationale:** Secret TOK_DEC_PUB_CRM_95.\n",
        encoding="utf-8",
    )

    # Second epic with DECISIONS.md scope_id: repo_private + tags: [crm]
    ep_rpdec = repo / "specs" / "EPIC_009_RPDEC"
    (ep_rpdec / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_rpdec / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_009_RPDEC\ntitle: RpDec\nscope_id: repo_private\n---\n",
        encoding="utf-8",
    )
    (ep_rpdec / "_cns" / "DECISIONS.md").write_text(
        "---\nscope_id: repo_private\ntags: [crm]\n---\n# Decisions\n\n"
        "## D-20261219-96 — Unmarked rp crm frontmatter decision\n"
        "- **Status:** active\n"
        "- **Rationale:** Secret TOK_DEC_RP_CRM_96.\n",
        encoding="utf-8",
    )

    # Epic with EPIC.md scope_id: public + tags: [crm]
    ep_crm = repo / "specs" / "EPIC_010_CRM"
    (ep_crm / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_crm / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_010_CRM\ntitle: SecretCrmEpic\nscope_id: public\ntags: [crm]\n---\n",
        encoding="utf-8",
    )
    (ep_crm / "_cns" / "work" / "S1-CRM-CHILD.md").write_text(
        "---\nid: S1-CRM-CHILD\ntitle: SecretCrmChild\nstatus: todo\nstage: S1\n---\nTOK_EPIC_PUB_CRM_CHILD\n",
        encoding="utf-8",
    )
    (ep_crm / "010_CRM_SPEC.md").write_text("# Spec\nTOK_EPIC_PUB_CRM_SPEC\n", encoding="utf-8")

    # Epic with EPIC.md scope_id: repo_private + tags: [crm]
    ep_rpcrm = repo / "specs" / "EPIC_011_RPCRM"
    (ep_rpcrm / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_rpcrm / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_011_RPCRM\ntitle: SecretRpCrmEpic\nscope_id: repo_private\ntags: [crm]\n---\n",
        encoding="utf-8",
    )
    (ep_rpcrm / "_cns" / "work" / "S1-RPCRM-CHILD.md").write_text(
        "---\nid: S1-RPCRM-CHILD\ntitle: SecretRpCrmChild\nstatus: todo\nstage: S1\n---\nTOK_EPIC_RP_CRM_CHILD\n",
        encoding="utf-8",
    )

    # Isolated mount epic with tags: [crm] must preserve mount:vault
    ep_mnt = repo / "specs" / "EPIC_012_MNTCRM"
    (ep_mnt / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_mnt / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_012_MNTCRM\ntitle: VaultCrmEpic\nscope_id: mount:vault\ntags: [crm]\n---\n",
        encoding="utf-8",
    )
    (ep_mnt / "_cns" / "work" / "S1-MNTCRM-CHILD.md").write_text(
        "---\nid: S1-MNTCRM-CHILD\ntitle: VaultCrmChild\nstatus: todo\nstage: S1\n---\nTOK_EPIC_MNT_CRM_CHILD\n",
        encoding="utf-8",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_rp = cns_storage.ViewerContext.create(visible={"public", "repo_private"})
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_mnt = cns_storage.ViewerContext.create(visible={"public", "mount:vault"})
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )

    reg, wrapper = _make_wrapper(repo)
    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_all)

    # Wrapper checks (list_refs, stat, read)
    rp_keys = {e.ref.logical_key for e in wrapper.list_refs(viewer=v_rp)}
    for rel in (
        "specs/EPIC_001_PUB/_cns/DECISIONS.md",
        "specs/EPIC_009_RPDEC/_cns/DECISIONS.md",
        "specs/EPIC_010_CRM/_cns/EPIC.md",
        "specs/EPIC_010_CRM/_cns/work/S1-CRM-CHILD.md",
        "specs/EPIC_010_CRM/010_CRM_SPEC.md",
        "specs/EPIC_011_RPCRM/_cns/EPIC.md",
        "specs/EPIC_011_RPCRM/_cns/work/S1-RPCRM-CHILD.md",
    ):
        assert rel not in rp_keys, f"{rel} leaked to repo_private wrapper.list_refs"
        ref = cns_storage.ObjRef(backend="git_plain", mount=cns_storage.DEFAULT_MOUNT, logical_key=rel)
        assert isinstance(wrapper.stat(ref, viewer=v_rp), cns_storage.Locked), f"{rel} leaked to repo_private wrapper.stat"
        assert isinstance(wrapper.read(ref, viewer=v_rp), cns_storage.Locked), f"{rel} leaked to repo_private wrapper.read"

    # query_recall (corpus + shards)
    for tok in (
        "TOK_DEC_PUB_CRM_95",
        "TOK_DEC_RP_CRM_96",
        "TOK_EPIC_PUB_CRM_CHILD",
        "TOK_EPIC_PUB_CRM_SPEC",
        "TOK_EPIC_RP_CRM_CHILD",
    ):
        assert not (cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=True).get("anchors") or []), f"{tok} leaked to public"
        assert not (cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=False).get("anchors") or []), f"{tok} leaked to repo_private"
        assert not (cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors") or []), f"{tok} leaked to repo_private via shards"
        assert cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False).get("anchors"), f"{tok} missing for local_private"
        assert cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors"), f"{tok} missing for local_private via shards"

    # search_cards_index
    for q_title, cid in (("SecretCrmChild", "S1-CRM-CHILD"), ("SecretRpCrmChild", "S1-RPCRM-CHILD")):
        assert not any(c.get("card_id") == cid for c in (cns_recall.search_cards_index(repo, query=q_title, viewer=v_pub, exclude_private=False, refresh=True).get("matches") or []))
        assert not any(c.get("card_id") == cid for c in (cns_recall.search_cards_index(repo, query=q_title, viewer=v_rp, exclude_private=False, refresh=False).get("matches") or []))
        assert any(c.get("card_id") == cid for c in (cns_recall.search_cards_index(repo, query=q_title, viewer=v_lp, exclude_private=False, refresh=False).get("matches") or []))

    # list_epics_index
    pub_epics = {e.get("epic_id") for e in (cns_recall.list_epics_index(repo, viewer=v_pub, exclude_private=False, refresh=True).get("epics") or [])}
    rp_epics = {e.get("epic_id") for e in (cns_recall.list_epics_index(repo, viewer=v_rp, exclude_private=False, refresh=False).get("epics") or [])}
    lp_epics = {e.get("epic_id") for e in (cns_recall.list_epics_index(repo, viewer=v_lp, exclude_private=False, refresh=False).get("epics") or [])}
    for eid in ("EPIC_010_CRM", "EPIC_011_RPC"):
        assert eid not in pub_epics, f"{eid} leaked to public list_epics_index"
        assert eid not in rp_epics, f"{eid} leaked to repo_private list_epics_index"
        assert eid in lp_epics, f"{eid} missing from local_private list_epics_index"

    # Isolated mount:vault epic preserves mount:vault despite tags: [crm]
    assert not (cns_recall.query_recall(repo, "TOK_EPIC_MNT_CRM_CHILD", viewer=v_lp, exclude_private=False, refresh=False).get("anchors") or [])
    assert cns_recall.query_recall(repo, "TOK_EPIC_MNT_CRM_CHILD", viewer=v_mnt, exclude_private=False, refresh=False).get("anchors")
    assert cns_recall.query_recall(repo, "TOK_EPIC_MNT_CRM_CHILD", viewer=v_mnt, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")


def test_p1_r27_1_non_markdown_children_under_policy_clamped_epic(tmp_path: Path) -> None:
    """P1-R27-1: .txt/.json children under a tags:[crm] epic must clamp in wrapper.read() and shards."""
    repo = _make_r12_b_repo(tmp_path)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    ep_dir = repo / "specs" / "EPIC_010_CRM"
    (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_010_CRM\ntitle: CRM Epic\nstatus: active\nscope_id: public\ntags: [crm]\n---\n# CRM\n",
        encoding="utf-8",
    )
    (ep_dir / "notes.txt").write_text(
        "Secret notes TOK_EPIC_PUB_CRM_TXT\n", encoding="utf-8"
    )
    (ep_dir / "data.json").write_text(
        '{"secret": "TOK_EPIC_PUB_CRM_JSON"}\n', encoding="utf-8"
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_rp = cns_storage.ViewerContext.create("rp", visible=frozenset({"public", "repo_private"}))
    v_lp = cns_storage.ViewerContext.local_cli()
    reg, wrapper = _make_wrapper(repo)

    for rel in ("specs/EPIC_010_CRM/notes.txt", "specs/EPIC_010_CRM/data.json"):
        ref = cns_storage.ObjRef(backend="git_plain", mount=cns_storage.DEFAULT_MOUNT, logical_key=rel)
        assert isinstance(wrapper.stat(ref, viewer=v_rp), cns_storage.Locked), f"{rel} stat leaked"
        assert isinstance(wrapper.read(ref, viewer=v_rp), cns_storage.Locked), f"{rel} read leaked"
        res_lp = wrapper.read(ref, viewer=v_lp)
        assert isinstance(res_lp, cns_storage.Readable)
        assert res_lp.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE

    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_lp, force_full=True)
    for tok in ("TOK_EPIC_PUB_CRM_TXT", "TOK_EPIC_PUB_CRM_JSON"):
        assert not (
            cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")
            or []
        ), f"{tok} leaked to public via shards"
        assert not (
            cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")
            or []
        ), f"{tok} leaked to repo_private via shards"
        assert cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors"), (
            f"{tok} missing for local_private via shards"
        )


def test_p1_r28_1_isolated_scope_narrowing_and_incomparable_conflict_in_shards(tmp_path: Path) -> None:
    """P1-R28-1: public->mount:vault narrows into mount:vault (not local_private), and incomparable conflicts fail closed."""
    repo = _make_r12_b_repo(tmp_path)
    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    v_all = cns_storage.ViewerContext.create("all", visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}))
    v_lp = cns_storage.ViewerContext.local_cli()
    v_mnt = cns_storage.ViewerContext.create("mnt", visible=frozenset({"public", "mount:vault"}))

    class _FakeNarrowStore:
        backend_id = "fake_narrow"
        mount_id = "default"
        default_scope = "public"

        def capabilities(self):
            return cns_storage.StoreCapabilities(backend_id="fake_narrow")

        def list_refs(self, prefix: str = "", *, viewer=None, recursive: bool = True):
            return [
                cns_storage.ArtifactEntry(
                    ref=cns_storage.ObjRef(backend="fake_narrow", mount="default", logical_key="specs/m1.md"),
                    scope_id="public",
                    content_hash="h1",
                    version_token="v1",
                ),
                cns_storage.ArtifactEntry(
                    ref=cns_storage.ObjRef(backend="fake_narrow", mount="default", logical_key="specs/m2.md"),
                    scope_id="mount:vault",
                    content_hash="h2",
                    version_token="v2",
                ),
            ]

        def read(self, ref, *, viewer=None):
            if ref.logical_key == "specs/m1.md":
                return cns_storage.Readable(
                    ref=ref,
                    scope_id="mount:vault",
                    meta=cns_storage.ArtifactMeta(ref=ref, scope_id="mount:vault", content_hash="h1", version_token="v1"),
                    content=b"# Vault Doc\nTOK_R28_VAULT_NARROW\n",
                    content_hash="h1",
                    version_token="v1",
                )
            return cns_storage.Readable(
                ref=ref,
                scope_id="mount:other",
                meta=cns_storage.ArtifactMeta(ref=ref, scope_id="mount:other", content_hash="h2", version_token="v2"),
                content=b"# Conflict Doc\nTOK_R28_INCOMP_CONFLICT\n",
                content_hash="h2",
                version_token="v2",
            )

    res = cns_recall_shards.ingest_store_into_shards(
        _FakeNarrowStore(),
        sp,
        viewer=v_all,
        mount_id="default",
        backend_id="fake_narrow",
        force_full=True,
    )
    assert "mount:vault" in res["scopes_touched"]
    assert "local_private" not in res["scopes_touched"]
    assert not (cns_recall.query_recall(repo, "TOK_R28_VAULT_NARROW", viewer=v_lp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors") or [])
    assert cns_recall.query_recall(repo, "TOK_R28_VAULT_NARROW", viewer=v_mnt, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")
    # Incomparable mount:vault vs mount:other must NOT leak into local_private or mount:other
    assert not (cns_recall.query_recall(repo, "TOK_R28_INCOMP_CONFLICT", viewer=v_all, exclude_private=False, refresh=False, shard_provider=sp).get("anchors") or [])


def test_p1_r29_1_clamp_scope_with_floor_preserves_isolated_and_fails_closed_on_conflicts(tmp_path: Path) -> None:
    """P1-R29-1: scope_floor='repo_private' preserves mount:vault; scope_floor='mount:vault' fails closed on local_private/mount:other."""
    lat = cns_storage.ScopeLattice()
    assert cns_recall_shards._clamp_scope_with_floor("mount:vault", "repo_private", lat) == "mount:vault"
    assert cns_recall_shards._clamp_scope_with_floor("public", "mount:vault", lat) == "mount:vault"
    assert cns_recall_shards._clamp_scope_with_floor("repo_private", "mount:vault", lat) == "mount:vault"
    assert cns_recall_shards._clamp_scope_with_floor("local_private", "mount:vault", lat) is None
    assert cns_recall_shards._clamp_scope_with_floor("mount:other", "mount:vault", lat) is None
    assert cns_recall_shards._clamp_scope_with_floor("mount:vault", "local_private", lat) is None

    repo = _make_r12_b_repo(tmp_path)
    (repo / "specs" / "v.md").write_text("---\nscope_id: mount:vault\n---\nTOK_R29_MNT_FLOOR_RP\n", encoding="utf-8")
    (repo / "specs" / "lp.md").write_text("---\nvisibility: local_private\n---\nTOK_R29_ISO_FLOOR_LP\n", encoding="utf-8")
    (repo / "specs" / "other.md").write_text("---\nscope_id: mount:other\n---\nTOK_R29_ISO_FLOOR_OTHER\n", encoding="utf-8")

    v_all = cns_storage.ViewerContext.create("all", visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}))
    v_rp = cns_storage.ViewerContext.create("rp", visible=frozenset({"public", "repo_private"}))
    v_mnt = cns_storage.ViewerContext.create("mnt", visible=frozenset({"public", "mount:vault"}))

    # 1. default_scope='repo_private' must NOT downgrade mount:vault to repo_private
    sp1 = cns_recall_shards.SqliteRecallShardProvider(repo)
    store_rp = cns_storage_git.GitPlainStore(repo, default_scope="repo_private")
    res_rp = cns_recall_shards.ingest_store_into_shards(
        store_rp, sp1, viewer=v_all, scope_floor="repo_private", force_full=True
    )
    assert "mount:vault" in res_rp["scopes_touched"]
    assert not (cns_recall.query_recall(repo, "TOK_R29_MNT_FLOOR_RP", viewer=v_rp, exclude_private=False, refresh=False, shard_provider=sp1).get("anchors") or [])
    assert cns_recall.query_recall(repo, "TOK_R29_MNT_FLOOR_RP", viewer=v_mnt, exclude_private=False, refresh=False, shard_provider=sp1).get("anchors")

    # 2. default_scope='mount:vault' must NOT cross-route local_private or mount:other into mount:vault
    sp2 = cns_recall_shards.SqliteRecallShardProvider(tmp_path / "repo_iso")
    (tmp_path / "repo_iso").mkdir()
    store_mnt = cns_storage_git.GitPlainStore(repo, default_scope="mount:vault")
    cns_recall_shards.ingest_store_into_shards(
        store_mnt, sp2, viewer=v_all, scope_floor="mount:vault", force_full=True
    )
    for tok in ("TOK_R29_ISO_FLOOR_LP", "TOK_R29_ISO_FLOOR_OTHER"):
        assert not (cns_recall.query_recall(repo, tok, viewer=v_mnt, exclude_private=False, refresh=False, shard_provider=sp2).get("anchors") or []), (
            f"{tok} leaked into mount:vault"
        )
