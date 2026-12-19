"""Regression tests for Verifier Round-23 finding P1-R23-1 (framework/cns_recall.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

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


def _recall_body_blob(payload: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in payload.items() if k != "query"})


def test_p1_r23_1_derive_scope_id_and_ledger_fail_closed_on_unknown_visibility() -> None:
    """Unknown non-empty visibility strings MUST fail closed to local_private."""
    assert cns_recall._derive_scope_id(visibility="") == cns_storage.SCOPE_PUBLIC
    assert cns_recall._derive_scope_id(visibility=None) == cns_storage.SCOPE_PUBLIC
    assert cns_recall._derive_scope_id(visibility="public") == cns_storage.SCOPE_PUBLIC
    assert cns_recall._derive_scope_id(visibility="repo_private") == cns_storage.SCOPE_REPO_PRIVATE
    assert cns_recall._derive_scope_id(visibility="tracked") == cns_storage.SCOPE_REPO_PRIVATE
    assert cns_recall._derive_scope_id(visibility="local_private") == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_recall._derive_scope_id(visibility="private") == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_recall._derive_scope_id(visibility="mount:vault") == "mount:vault"

    for unknown in ("internal", "confidential", "true", "secret", "restricted", "false"):
        assert cns_recall._derive_scope_id(visibility=unknown, is_private=False) == cns_storage.SCOPE_LOCAL_PRIVATE
        assert cns_recall._derive_ledger_entry_scope({"visibility": unknown}) == cns_storage.SCOPE_LOCAL_PRIVATE


def test_p1_r23_1_unknown_and_duplicate_visibility_order_independent_in_corpus_and_shards(tmp_path: Path) -> None:
    """Unknown & duplicate Visibility lines MUST fail closed to local_private in any order across corpus and shards."""
    repo = _make_r12_b_repo(tmp_path)
    dec_path = repo / "specs" / "EPIC_001_PUB" / "_cns" / "DECISIONS.md"
    dec_path.write_text(
        "# Decisions\n\n"
        "## D-20261219-90 — Internal-only decision\n"
        "- **Status:** active\n"
        "- **Visibility:** internal\n"
        "- **Rationale:** Secret token TOK_INT_90.\n\n"
        "## D-20261219-91 — Duplicate internal then repo_private\n"
        "- **Status:** active\n"
        "- **Visibility:** internal\n"
        "- **Visibility:** repo_private\n"
        "- **Rationale:** Secret token TOK_INT_91.\n\n"
        "## D-20261219-92 — Duplicate repo_private then internal\n"
        "- **Status:** active\n"
        "- **Visibility:** repo_private\n"
        "- **Visibility:** internal\n"
        "- **Rationale:** Secret token TOK_INT_92.\n\n"
        "## D-20261219-93 — Authorized repo_private decision\n"
        "- **Status:** active\n"
        "- **Visibility:** repo_private\n"
        "- **Rationale:** Allowed token TOK_RP_93.\n\n"
        "## D-20261219-94 — Duplicate public then confidential\n"
        "- **Status:** active\n"
        "- **Visibility:** public\n"
        "- **Visibility:** confidential\n"
        "- **Rationale:** Secret token TOK_CONF_94.\n",
        encoding="utf-8",
    )

    # Narrow DECISIONS.md to repo_private via sidecar to exercise repo_private shard isolation.
    sc_dir = repo / ".cns-local"
    sc_dir.mkdir(parents=True, exist_ok=True)
    (sc_dir / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_001_PUB/_cns/DECISIONS.md": "repo_private"}),
        encoding="utf-8",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_rp = cns_storage.ViewerContext.create(visible={"public", "repo_private"})
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )

    # 1. Direct _SidecarNarrowingStoreWrapper.read must strip D-90/91/92/94 while keeping D-93.
    reg = cns_storage.StoreRegistry.for_repo(repo)
    gp = cns_storage_git.get_git_plain_store(repo)
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        gp,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={"specs/EPIC_001_PUB/_cns/DECISIONS.md": "repo_private"},
        sidecar_ok=True,
        lattice=cns_storage.DEFAULT_SCOPE_LATTICE,
    )
    ref = cns_storage.ObjRef(
        backend="git_plain",
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key="specs/EPIC_001_PUB/_cns/DECISIONS.md",
    )
    res = wrapper.read(ref, viewer=v_rp)
    assert isinstance(res, cns_storage.Readable)
    body = res.content.decode("utf-8") if isinstance(res.content, bytes) else str(res.content)
    assert "TOK_RP_93" in body
    for leaked in ("TOK_INT_90", "TOK_INT_91", "TOK_INT_92", "TOK_CONF_94"):
        assert leaked not in body

    # 2. Explicit shard provider sync + query_recall(..., shard_provider=sp) must not leak to repo_private or public.
    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    cns_recall.sync_mounts_to_recall_shards(
        reg,
        sp,
        viewer=v_all,
        sidecar_map={"specs/EPIC_001_PUB/_cns/DECISIONS.md": "repo_private"},
        sidecar_ok=True,
    )
    tok_to_dec = {
        "TOK_INT_90": "decision:EPIC_001_PUB/D-20261219-90",
        "TOK_INT_91": "decision:EPIC_001_PUB/D-20261219-91",
        "TOK_INT_92": "decision:EPIC_001_PUB/D-20261219-92",
        "TOK_CONF_94": "decision:EPIC_001_PUB/D-20261219-94",
    }
    for tok, dec_doc_id in tok_to_dec.items():
        rp_hits = cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=True, shard_provider=sp)
        assert not (rp_hits.get("anchors") or []), f"{tok} leaked anchor to repo_private via shard_provider"
        assert tok not in _recall_body_blob(rp_hits), f"{tok} leaked to repo_private via shard_provider"
        pub_hits = cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=False, shard_provider=sp)
        assert not (pub_hits.get("anchors") or []), f"{tok} leaked anchor to public via shard_provider"
        assert tok not in _recall_body_blob(pub_hits), f"{tok} leaked to public via shard_provider"

    rp_allowed = cns_recall.query_recall(repo, "TOK_RP_93", viewer=v_rp, exclude_private=False, refresh=False, shard_provider=sp)
    assert any(a.get("doc_id") == "decision:EPIC_001_PUB/D-20261219-93" or "DECISIONS.md" in str(a.get("doc_id", "")) for a in (rp_allowed.get("anchors") or []))

    # 3. Standard query_recall (_collect_repo_corpus) must be order-independent for duplicate Visibility lines.
    for tok, dec_doc_id in tok_to_dec.items():
        rp_res = cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=True)
        assert not (rp_res.get("anchors") or []), f"{tok} leaked anchor to repo_private via corpus"
        assert tok not in _recall_body_blob(rp_res), f"{tok} leaked to repo_private via corpus"
        pub_res = cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=False)
        assert not (pub_res.get("anchors") or []), f"{tok} leaked anchor to public via corpus"
        assert tok not in _recall_body_blob(pub_res), f"{tok} leaked to public via corpus"
        lp_res = cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False)
        lp_anchors = {a.get("doc_id"): a for a in (lp_res.get("anchors") or [])}
        assert dec_doc_id in lp_anchors, f"{dec_doc_id} missing for authorized local_private viewer"
        assert lp_anchors[dec_doc_id].get("scope_id") == cns_storage.SCOPE_LOCAL_PRIVATE

    rp_ok = cns_recall.query_recall(repo, "TOK_RP_93", viewer=v_rp, exclude_private=False, refresh=False)
    rp_anchors = {a.get("doc_id"): a for a in (rp_ok.get("anchors") or [])}
    assert "decision:EPIC_001_PUB/D-20261219-93" in rp_anchors
    assert rp_anchors["decision:EPIC_001_PUB/D-20261219-93"].get("scope_id") == cns_storage.SCOPE_REPO_PRIVATE


def test_p1_r24_1_isolated_visibility_decisions_preserved_without_local_private_leak(tmp_path: Path) -> None:
    """P1-R24-1: Visibility: mount:vault decisions MUST stay mount:vault (never collapse to local_private)."""
    repo = _make_r12_b_repo(tmp_path)

    # Isolated epic DECISIONS.md with Visibility: mount:vault
    mnt_dec = repo / "specs" / "EPIC_006_MNT" / "_cns" / "DECISIONS.md"
    mnt_dec.write_text(
        "# Decisions\n\n"
        "## D-20261219-66 — Vault-scoped decision inside isolated epic\n"
        "- **Status:** active\n"
        "- **Visibility:** mount:vault\n"
        "- **Rationale:** Isolated token TOK_EPIC006_MNT_66.\n",
        encoding="utf-8",
    )

    # Public epic DECISIONS.md narrowed to mount:vault via sidecar, carrying Visibility: mount:vault
    pub_dec = repo / "specs" / "EPIC_001_PUB" / "_cns" / "DECISIONS.md"
    pub_dec.write_text(
        "# Decisions\n\n"
        "## D-20261219-67 — Vault-scoped decision inside public epic\n"
        "- **Status:** active\n"
        "- **Visibility:** mount:vault\n"
        "- **Rationale:** Isolated token TOK_PUB_MNT_67.\n",
        encoding="utf-8",
    )
    sc_dir = repo / ".cns-local"
    sc_dir.mkdir(parents=True, exist_ok=True)
    (sc_dir / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_001_PUB/_cns/DECISIONS.md": "mount:vault"}),
        encoding="utf-8",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_mnt = cns_storage.ViewerContext.create(visible={"public", "mount:vault"})
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )

    # 1. Corpus query_recall: zero leak to local_private-only viewer; visible to mount:vault viewer.
    for tok, doc_id in (
        ("TOK_EPIC006_MNT_66", "decision:EPIC_006_MNT/D-20261219-66"),
        ("TOK_PUB_MNT_67", "decision:EPIC_001_PUB/D-20261219-67"),
    ):
        lp_res = cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=True)
        assert not (lp_res.get("anchors") or []), f"{tok} leaked to local_private-only viewer"
        assert tok not in _recall_body_blob(lp_res)

        pub_res = cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=False)
        assert not (pub_res.get("anchors") or []), f"{tok} leaked to public viewer"

        mnt_res = cns_recall.query_recall(repo, tok, viewer=v_mnt, exclude_private=False, refresh=False)
        mnt_anchors = {a.get("doc_id"): a for a in (mnt_res.get("anchors") or [])}
        assert doc_id in mnt_anchors, f"{doc_id} missing for authorized mount:vault viewer"
        assert mnt_anchors[doc_id].get("scope_id") == "mount:vault"

    # 2. _SidecarNarrowingStoreWrapper.read & shard sync must preserve TOK_PUB_MNT_67 for mount:vault.
    reg = cns_storage.StoreRegistry.for_repo(repo)
    gp = cns_storage_git.get_git_plain_store(repo)
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        gp,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={"specs/EPIC_001_PUB/_cns/DECISIONS.md": "mount:vault"},
        sidecar_ok=True,
        lattice=cns_storage.DEFAULT_SCOPE_LATTICE,
    )
    ref = cns_storage.ObjRef(
        backend="git_plain",
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key="specs/EPIC_001_PUB/_cns/DECISIONS.md",
    )
    res = wrapper.read(ref, viewer=v_mnt)
    assert isinstance(res, cns_storage.Readable)
    body = res.content.decode("utf-8") if isinstance(res.content, bytes) else str(res.content)
    assert "TOK_PUB_MNT_67" in body

    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    cns_recall.sync_mounts_to_recall_shards(
        reg,
        sp,
        viewer=v_all,
        sidecar_map={"specs/EPIC_001_PUB/_cns/DECISIONS.md": "mount:vault"},
        sidecar_ok=True,
    )
    mnt_shard_res = cns_recall.query_recall(
        repo, "TOK_PUB_MNT_67", viewer=v_mnt, exclude_private=False, refresh=False, shard_provider=sp
    )
    assert mnt_shard_res.get("anchors"), "TOK_PUB_MNT_67 stripped from mount:vault shard"
    lp_shard_res = cns_recall.query_recall(
        repo, "TOK_PUB_MNT_67", viewer=v_lp, exclude_private=False, refresh=False, shard_provider=sp
    )
    assert not (lp_shard_res.get("anchors") or []), "TOK_PUB_MNT_67 leaked into local_private shard"


def test_p1_r24_2_explicit_public_or_repo_private_clamped_by_stricter_visibility(tmp_path: Path) -> None:
    """P1-R24-2: explicit public/repo_private scope_id MUST clamp monotonically against stricter visibility."""
    assert cns_recall._derive_scope_id(explicit_scope="public", visibility="internal") == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_recall._derive_scope_id(explicit_scope="repo_private", visibility="internal") == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_recall._derive_scope_id(explicit_scope="public", visibility="local_private") == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_recall._derive_scope_id(explicit_scope="public", visibility="repo_private") == cns_storage.SCOPE_REPO_PRIVATE
    assert cns_recall._derive_scope_id(explicit_scope="repo_private", visibility="public") == cns_storage.SCOPE_REPO_PRIVATE
    # Isolated explicit_scope remains untouched by fallback visibility="private"
    assert cns_recall._derive_scope_id(explicit_scope="mount:vault", visibility="private") == "mount:vault"
    assert cns_recall._derive_ledger_entry_scope({"scope_id": "public", "visibility": "internal"}) == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_recall._derive_ledger_entry_scope({"scope_id": "repo_private", "visibility": "internal"}) == cns_storage.SCOPE_LOCAL_PRIVATE

    repo = _make_r12_b_repo(tmp_path)
    ep_pub = repo / "specs" / "EPIC_001_PUB"
    (ep_pub / "_cns" / "work" / "S1-RP-INT.md").write_text(
        "---\n"
        "id: S1-RP-INT\n"
        "title: RepoPrivateWithInternalVisibility\n"
        "status: todo\n"
        "stage: S1\n"
        "scope_id: repo_private\n"
        "visibility: internal\n"
        "---\n\n"
        "Card secret TOK_CARD_RP_INT_71.\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_RP_INT.md").write_text(
        "---\n"
        "title: PublicScopeWithInternalVisibility\n"
        "scope_id: public\n"
        "visibility: internal\n"
        "---\n\n"
        "Spec secret TOK_SPEC_PUB_INT_72.\n",
        encoding="utf-8",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_rp = cns_storage.ViewerContext.create(visible={"public", "repo_private"})
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})

    for tok in ("TOK_CARD_RP_INT_71", "TOK_SPEC_PUB_INT_72"):
        rp_res = cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=True)
        assert not (rp_res.get("anchors") or []), f"{tok} leaked to repo_private via query_recall"
        pub_res = cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=False)
        assert not (pub_res.get("anchors") or []), f"{tok} leaked to public via query_recall"
        lp_res = cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False)
        assert lp_res.get("anchors"), f"{tok} missing for local_private viewer"
        assert all(a.get("scope_id") == cns_storage.SCOPE_LOCAL_PRIVATE for a in lp_res["anchors"])

    rp_cards = cns_recall.search_cards_index(
        repo, query="RepoPrivateWithInternalVisibility", viewer=v_rp, exclude_private=False, refresh=True
    )
    assert not any(c.get("card_id") == "S1-RP-INT" for c in (rp_cards.get("matches") or []))
    pub_cards = cns_recall.search_cards_index(
        repo, query="RepoPrivateWithInternalVisibility", viewer=v_pub, exclude_private=False, refresh=False
    )
    assert not any(c.get("card_id") == "S1-RP-INT" for c in (pub_cards.get("matches") or []))
    lp_cards = cns_recall.search_cards_index(
        repo, query="RepoPrivateWithInternalVisibility", viewer=v_lp, exclude_private=False, refresh=False
    )
    assert any(c.get("card_id") == "S1-RP-INT" for c in (lp_cards.get("matches") or []))


def test_p1_r25_1_frontmatter_visibility_unknown_and_isolated_across_git_store_shards_and_epics(tmp_path: Path) -> None:
    """P1-R25-1: _infer_front_matter_scope, shards, DECISIONS.md, and EPIC.md frontmatter MUST honor internal & mount:*."""
    import yaml

    repo = _make_r12_b_repo(tmp_path)
    ep_pub = repo / "specs" / "EPIC_001_PUB"
    (ep_pub / "_cns" / "work" / "S1-RP-INT.md").write_text(
        "---\nid: S1-RP-INT\ntitle: RpInt\nstatus: todo\nstage: S1\nscope_id: repo_private\nvisibility: internal\n---\nTOK_R25_RP_INT_1\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_RP_INT.md").write_text(
        "---\ntitle: PubInt\nscope_id: public\nvisibility: internal\n---\nTOK_R25_PUB_INT_2\n",
        encoding="utf-8",
    )
    (ep_pub / "_cns" / "work" / "S1-ONLY-INT.md").write_text(
        "---\nid: S1-ONLY-INT\ntitle: OnlyInt\nstatus: todo\nstage: S1\nvisibility: internal\n---\nTOK_R25_ONLY_INT_3\n",
        encoding="utf-8",
    )
    (ep_pub / "_cns" / "work" / "S1-MNT-VIS.md").write_text(
        "---\nid: S1-MNT-VIS\ntitle: MntVis\nstatus: todo\nstage: S1\nvisibility: mount:vault\n---\nTOK_R25_MNT_VIS_4\n",
        encoding="utf-8",
    )

    # DECISIONS.md with YAML frontmatter visibility: mount:vault
    (ep_pub / "_cns" / "DECISIONS.md").write_text(
        "---\nvisibility: mount:vault\n---\n# Decisions\n\n"
        "## D-20261219-89 — Unmarked vault frontmatter decision\n"
        "- **Status:** active\n"
        "- **Rationale:** Secret TOK_R25_DEC_FM_MNT_89.\n",
        encoding="utf-8",
    )

    # Second public epic with DECISIONS.md frontmatter scope_id: repo_private + visibility: internal
    ep_rpi = repo / "specs" / "EPIC_008_RPI"
    (ep_rpi / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_rpi / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_008_RPI\ntitle: EpicRpInt\nscope_id: repo_private\nvisibility: internal\n---\n",
        encoding="utf-8",
    )
    (ep_rpi / "_cns" / "work" / "S1-CHILD.md").write_text(
        "---\nid: S1-CHILD\ntitle: ChildOfRpInt\nstatus: todo\nstage: S1\n---\nTOK_R25_EPIC_RPI_CHILD\n",
        encoding="utf-8",
    )
    (ep_rpi / "008_SPEC.md").write_text("# Spec\nTOK_R25_EPIC_RPI_SPEC\n", encoding="utf-8")
    (ep_rpi / "_cns" / "DECISIONS.md").write_text(
        "---\nscope_id: repo_private\nvisibility: internal\n---\n# Decisions\n\n"
        "## D-20261219-88 — Unmarked rp+int frontmatter decision\n"
        "- **Status:** active\n"
        "- **Rationale:** Secret TOK_R25_DEC_FM_RPI_88.\n",
        encoding="utf-8",
    )

    # Third epic with EPIC.md frontmatter scope_id: repo_private + visibility: mount:vault
    ep_rpm = repo / "specs" / "EPIC_009_RPM"
    (ep_rpm / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_rpm / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_009_RPM\ntitle: EpicRpMnt\nscope_id: repo_private\nvisibility: mount:vault\n---\n",
        encoding="utf-8",
    )
    (ep_rpm / "_cns" / "work" / "S1-MNTCHILD.md").write_text(
        "---\nid: S1-MNTCHILD\ntitle: ChildOfRpMnt\nstatus: todo\nstage: S1\n---\nTOK_R25_EPIC_RPM_CHILD\n",
        encoding="utf-8",
    )

    # Ensure repo config includes EPIC_008_RPI and EPIC_009_RPM under specs/
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    v_pub = cns_storage.ViewerContext.public_only()
    v_rp = cns_storage.ViewerContext.create(visible={"public", "repo_private"})
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_mnt = cns_storage.ViewerContext.create(visible={"public", "mount:vault"})
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )

    # 1. Direct GitPlainStore.read must lock internal & mount:vault files for public_only()
    gp = cns_storage_git.get_git_plain_store(repo)
    for rel in (
        "specs/EPIC_001_PUB/SPEC_RP_INT.md",
        "specs/EPIC_001_PUB/_cns/work/S1-ONLY-INT.md",
        "specs/EPIC_001_PUB/_cns/work/S1-MNT-VIS.md",
    ):
        ref = cns_storage.ObjRef(backend="git_plain", mount=cns_storage.DEFAULT_MOUNT, logical_key=rel)
        assert isinstance(gp.read(ref, viewer=v_pub), cns_storage.Locked), f"{rel} readable by public!"

    # 2. Explicit shard provider sync + query_recall(..., shard_provider=sp)
    reg = cns_storage.StoreRegistry.for_repo(repo)
    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_all)
    for tok in ("TOK_R25_RP_INT_1", "TOK_R25_PUB_INT_2", "TOK_R25_ONLY_INT_3"):
        rp_res = cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=True, shard_provider=sp)
        assert not (rp_res.get("anchors") or []), f"{tok} leaked to repo_private via shard_provider"
    mnt_vis_rp = cns_recall.query_recall(repo, "TOK_R25_MNT_VIS_4", viewer=v_rp, exclude_private=False, refresh=False, shard_provider=sp)
    assert not (mnt_vis_rp.get("anchors") or []), "TOK_R25_MNT_VIS_4 leaked to repo_private via shard_provider"
    mnt_vis_ok = cns_recall.query_recall(repo, "TOK_R25_MNT_VIS_4", viewer=v_mnt, exclude_private=False, refresh=False, shard_provider=sp)
    assert mnt_vis_ok.get("anchors"), "TOK_R25_MNT_VIS_4 missing for mount:vault via shard_provider"

    # 3. DECISIONS.md & EPIC.md frontmatter inheritance in query_recall
    assert not (cns_recall.query_recall(repo, "TOK_R25_DEC_FM_MNT_89", viewer=v_pub, exclude_private=False, refresh=True).get("anchors") or [])
    assert not (cns_recall.query_recall(repo, "TOK_R25_DEC_FM_MNT_89", viewer=v_lp, exclude_private=False, refresh=False).get("anchors") or [])
    assert cns_recall.query_recall(repo, "TOK_R25_DEC_FM_MNT_89", viewer=v_mnt, exclude_private=False, refresh=False).get("anchors")

    for tok in ("TOK_R25_EPIC_RPI_CHILD", "TOK_R25_EPIC_RPI_SPEC", "TOK_R25_DEC_FM_RPI_88"):
        assert not (cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=False).get("anchors") or []), f"{tok} leaked to repo_private"
        assert cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False).get("anchors"), f"{tok} missing for local_private"

    assert not (cns_recall.query_recall(repo, "TOK_R25_EPIC_RPM_CHILD", viewer=v_rp, exclude_private=False, refresh=False).get("anchors") or [])
    assert not (cns_recall.query_recall(repo, "TOK_R25_EPIC_RPM_CHILD", viewer=v_lp, exclude_private=False, refresh=False).get("anchors") or [])
    assert cns_recall.query_recall(repo, "TOK_R25_EPIC_RPM_CHILD", viewer=v_mnt, exclude_private=False, refresh=False).get("anchors")


def test_p1_r25_2_explicit_public_or_repo_private_clamped_by_force_private_tags_and_is_private(tmp_path: Path) -> None:
    """P1-R25-2: scope_id: public|repo_private MUST clamp to local_private on tags:[crm]/force_private_tags & ledger is_private."""
    import yaml

    assert cns_recall._derive_ledger_entry_scope({"scope_id": "public", "is_private": True}) == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_recall._derive_ledger_entry_scope({"scope_id": "mount:vault", "is_private": True}) == "mount:vault"
    assert cns_recall._derive_scope_id(explicit_scope="repo_private", visibility=None, is_private=True) == cns_storage.SCOPE_REPO_PRIVATE

    repo = _make_r12_b_repo(tmp_path)
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg.setdefault("privacy", {})["repo_posture"] = "public"
    cfg.setdefault("privacy", {})["force_private_tags"] = ["secret-lp-tag"]
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    ep_pub = repo / "specs" / "EPIC_001_PUB"
    (ep_pub / "_cns" / "work" / "S1-PUB-BUILTIN.md").write_text(
        "---\nid: S1-PUB-BUILTIN\ntitle: PubBuiltinCrm\nstatus: todo\nstage: S1\nscope_id: public\ntags: [crm]\n---\nTOK_R25_PUB_CRM_1\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_PUB_BUILTIN.md").write_text(
        "---\ntitle: SpecPubBuiltinCrm\nscope_id: public\ntags: [crm]\n---\nTOK_R25_SPEC_CRM_2\n",
        encoding="utf-8",
    )
    (ep_pub / "_cns" / "work" / "S1-RP-BUILTIN.md").write_text(
        "---\nid: S1-RP-BUILTIN\ntitle: RpBuiltinCrm\nstatus: todo\nstage: S1\nscope_id: repo_private\ntags: [crm]\n---\nTOK_R25_RP_CRM_3\n",
        encoding="utf-8",
    )
    (ep_pub / "SPEC_RP_TAG.md").write_text(
        "---\ntitle: SpecRpSecretTag\nscope_id: repo_private\ntags: [secret-lp-tag]\n---\nTOK_R25_SPEC_TAG_4\n",
        encoding="utf-8",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_rp = cns_storage.ViewerContext.create(visible={"public", "repo_private"})
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )

    reg = cns_storage.StoreRegistry.for_repo(repo)
    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_all)

    for tok in ("TOK_R25_PUB_CRM_1", "TOK_R25_SPEC_CRM_2", "TOK_R25_RP_CRM_3", "TOK_R25_SPEC_TAG_4"):
        assert not (cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=True).get("anchors") or []), f"{tok} leaked to public"
        assert not (cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=False).get("anchors") or []), f"{tok} leaked to repo_private"
        assert not (cns_recall.query_recall(repo, tok, viewer=v_rp, exclude_private=False, refresh=False, shard_provider=sp).get("anchors") or []), f"{tok} leaked to repo_private via shards"
        lp_res = cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False)
        assert lp_res.get("anchors"), f"{tok} missing for local_private"
        assert all(a.get("scope_id") == cns_storage.SCOPE_LOCAL_PRIVATE for a in lp_res["anchors"])

    for q_title, cid in (("PubBuiltinCrm", "S1-PUB-BUILTIN"), ("RpBuiltinCrm", "S1-RP-BUILTIN")):
        assert not any(c.get("card_id") == cid for c in (cns_recall.search_cards_index(repo, query=q_title, viewer=v_pub, exclude_private=False, refresh=True).get("matches") or []))
        assert not any(c.get("card_id") == cid for c in (cns_recall.search_cards_index(repo, query=q_title, viewer=v_rp, exclude_private=False, refresh=False).get("matches") or []))
        assert any(c.get("card_id") == cid for c in (cns_recall.search_cards_index(repo, query=q_title, viewer=v_lp, exclude_private=False, refresh=False).get("matches") or []))
