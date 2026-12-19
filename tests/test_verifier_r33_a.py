"""Regression tests for Verifier Round-33 finding P1-R33-1 (framework/cns_recall.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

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
from test_verifier_r9_v260_a import _write_card, _write_epic  # noqa: E402


def _write_storage_cfg(repo: Path, storage_cfg: dict) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    cfg["storage"] = storage_cfg
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def _write_privacy_policy(repo: Path, *, force_private_tags: list[str]) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    priv = dict(cfg.get("privacy") or {})
    priv["repo_posture"] = "public"
    priv["force_private_tags"] = force_private_tags
    cfg["privacy"] = priv
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def _write_sidecar(repo: Path, dotdir: str, mapping: dict[str, str]) -> Path:
    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(json.dumps(mapping), encoding="utf-8")
    return sc_path


def test_p1_r33_1_wrapper_catches_fm_and_epic_conflicts_under_lp_and_isolated(tmp_path: Path) -> None:
    """_SidecarNarrowingStoreWrapper MUST fail closed when GitPlainStore collapses conflicts to local_private."""
    repo = _make_r12_b_repo(tmp_path / "r33_wrapper_conflicts")

    # 1A: default_scope=local_private sub-mount containing a doc with frontmatter scope_id: mount:vault
    sub_lp = repo / "sub_lp"
    sub_lp.mkdir(parents=True, exist_ok=True)
    (sub_lp / "VAULT_DOC.md").write_text(
        "---\nscope_id: mount:vault\n---\n# Conflict Doc\n\nSUB_LP_VAULT_DOC_SECRET\n",
        encoding="utf-8",
    )
    (sub_lp / "LOCAL_DOC.md").write_text(
        "# Normal Local Doc\n\nSUB_LP_LOCAL_OK_TOKEN\n",
        encoding="utf-8",
    )
    _write_storage_cfg(
        repo,
        {
            "default_backend": "git_plain",
            "mounts": {
                "sub_lp": {
                    "backend": "git_plain",
                    "root": "sub_lp",
                    "default_scope": "local_private",
                }
            },
        },
    )

    # 1B: epic with scope_id: mount:other containing a doc with frontmatter scope_id: mount:vault
    ep20 = repo / "specs" / "EPIC_020_MNT"
    _write_epic(ep20, "EPIC_020_MNT", extra_meta={"scope_id": "mount:other"})
    (ep20 / "VAULT_DOC.md").write_text(
        "---\nscope_id: mount:vault\n---\n# Epic Conflict Doc\n\nEP20_OTHER_VS_VAULT_SECRET\n",
        encoding="utf-8",
    )
    (ep20 / "notes.txt").write_text("EP20_NON_MD_OTHER_TOKEN\n", encoding="utf-8")

    v_cli = cns_storage.ViewerContext.local_cli()
    v_all = cns_storage.ViewerContext.create(
        "all",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )

    # Direct wrapper checks for sub_lp
    inner_sub = cns_storage_git.GitPlainStore(sub_lp, mount_id="sub_lp", default_scope="local_private")
    w_sub = cns_recall._SidecarNarrowingStoreWrapper(
        inner_sub,
        repo_root=repo,
        mount_root_path=sub_lp,
        scope_map={},
        sidecar_ok=True,
        scope_floor="local_private",
    )
    sub_listed = {e.ref.logical_key for e in w_sub.list_refs(viewer=v_cli)}
    assert "VAULT_DOC.md" not in sub_listed
    assert "LOCAL_DOC.md" in sub_listed
    ref_vault_sub = cns_storage.ObjRef(backend="git_plain", mount="sub_lp", logical_key="VAULT_DOC.md")
    assert isinstance(w_sub.stat(ref_vault_sub, viewer=v_cli), cns_storage.Locked)
    assert isinstance(w_sub.read(ref_vault_sub, viewer=v_cli), cns_storage.Locked)
    assert isinstance(w_sub.read(ref_vault_sub, viewer=v_all), cns_storage.Locked)
    ref_local_sub = cns_storage.ObjRef(backend="git_plain", mount="sub_lp", logical_key="LOCAL_DOC.md")
    assert isinstance(w_sub.read(ref_local_sub, viewer=v_cli), cns_storage.Readable)

    # Direct wrapper checks for default mount EPIC_020_MNT (epic=mount:other vs doc fm=mount:vault)
    inner_def = cns_storage_git.GitPlainStore(repo, mount_id=cns_storage.DEFAULT_MOUNT, default_scope="public")
    w_def = cns_recall._SidecarNarrowingStoreWrapper(
        inner_def,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={},
        sidecar_ok=True,
        scope_floor="public",
    )
    def_listed = {e.ref.logical_key for e in w_def.list_refs("specs/EPIC_020_MNT", viewer=v_cli)}
    assert "specs/EPIC_020_MNT/VAULT_DOC.md" not in def_listed
    ref_ep20_vault = cns_storage.ObjRef(
        backend="git_plain",
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key="specs/EPIC_020_MNT/VAULT_DOC.md",
    )
    assert isinstance(w_def.stat(ref_ep20_vault, viewer=v_cli), cns_storage.Locked)
    assert isinstance(w_def.read(ref_ep20_vault, viewer=v_cli), cns_storage.Locked)
    assert isinstance(w_def.read(ref_ep20_vault, viewer=v_all), cns_storage.Locked)
    # Non-markdown file whose inner scope is local_private inside mount:other epic fails closed
    assert w_def._narrow_policy_scope("specs/EPIC_020_MNT/notes.txt", "local_private") == cns_recall._SCOPE_CONFLICT

    # End-to-end query_recall check (no leak to local_cli or v_all)
    for secret in ("SUB_LP_VAULT_DOC_SECRET", "EP20_OTHER_VS_VAULT_SECRET"):
        res_cli = cns_recall.query_recall(repo, secret, viewer=v_cli, exclude_private=False, refresh=True)
        assert not res_cli.get("anchors"), f"{secret} leaked to local_cli: {res_cli}"
        res_all = cns_recall.query_recall(repo, secret, viewer=v_all, exclude_private=False, refresh=False)
        assert not res_all.get("anchors"), f"{secret} leaked to v_all: {res_all}"

    # Direct sync_mounts_to_recall_shards check for EPIC_020_MNT/VAULT_DOC.md
    reg = cns_storage.StoreRegistry.for_repo(repo)
    shard_dir = tmp_path / "r33_shards"
    shard_dir.mkdir(parents=True, exist_ok=True)
    prov = cns_recall_shards.SqliteRecallShardProvider(shard_dir)
    try:
        cns_recall.sync_mounts_to_recall_shards(reg, prov, viewer=v_all, mode="disk")
        hits_cli = cns_recall_shards.query_visible_shards(prov, v_cli, "EP20_OTHER_VS_VAULT_SECRET")
        assert hits_cli["results"] == []
        hits_all = cns_recall_shards.query_visible_shards(prov, v_all, "EP20_OTHER_VS_VAULT_SECRET")
        assert hits_all["results"] == []
        hits_sub_cli = cns_recall_shards.query_visible_shards(prov, v_cli, "SUB_LP_VAULT_DOC_SECRET")
        assert hits_sub_cli["results"] == []
    finally:
        prov.close_all()


def test_p1_r33_1_dual_eos_and_cns_sidecar_merge_conflicts_fail_closed(tmp_path: Path) -> None:
    """Conflicting .eos-local + .cns-local sidecars (including trailing slashes) MUST return _SCOPE_CONFLICT."""
    repo = _make_r12_b_repo(tmp_path / "r33_dual_sidecar")
    spec_rel = "specs/EPIC_001_PUB/DUAL_SIDECAR_SPEC.md"
    spec_path = repo / spec_rel
    spec_path.write_text("# Dual Sidecar Spec\n\nDUAL_SIDECAR_CONFLICT_SECRET\n", encoding="utf-8")

    # Build recall index while public
    cns_recall.build_or_refresh_recall_index(repo)

    # Write conflicting scopes across .eos-local and .cns-local (and trailing slash normalization)
    _write_sidecar(
        repo,
        ".eos-local",
        {
            spec_rel: "mount:other",
            "specs/EPIC_002_TRL/": "mount:other",
        },
    )
    _write_sidecar(
        repo,
        ".cns-local",
        {
            spec_rel: "mount:vault",
            "specs/EPIC_002_TRL": "mount:vault",
        },
    )

    smap, ok = cns_recall._load_sidecar_scope_map_fail_closed(repo)
    assert ok is True
    assert smap[spec_rel] == cns_recall._SCOPE_CONFLICT
    assert smap["specs/EPIC_002_TRL"] == cns_recall._SCOPE_CONFLICT

    _reg, _prov, idx_smap, _is_gp, idx_ok = cns_recall._open_local_scope_lookup_for_indexer(repo)
    assert idx_ok is True
    assert idx_smap[spec_rel] == cns_recall._SCOPE_CONFLICT
    assert idx_smap["specs/EPIC_002_TRL"] == cns_recall._SCOPE_CONFLICT

    v_cli = cns_storage.ViewerContext.local_cli()
    v_all = cns_storage.ViewerContext.create(
        "all",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )
    for do_refresh in (False, True):
        res_cli = cns_recall.query_recall(
            repo,
            "DUAL_SIDECAR_CONFLICT_SECRET",
            viewer=v_cli,
            exclude_private=False,
            refresh=do_refresh,
        )
        assert not res_cli.get("anchors"), (
            f"refresh={do_refresh} leaked dual-sidecar conflict to local_cli: {res_cli}"
        )
        res_all = cns_recall.query_recall(
            repo,
            "DUAL_SIDECAR_CONFLICT_SECRET",
            viewer=v_all,
            exclude_private=False,
            refresh=False,
        )
        assert not res_all.get("anchors"), (
            f"refresh={do_refresh} leaked dual-sidecar conflict to v_all: {res_all}"
        )


def test_p1_r33_1_decision_policy_evaluated_on_section_intrinsic_scope(tmp_path: Path) -> None:
    """Unmarked Tags:/Stream: policy sections inside mount:vault strip as _SCOPE_CONFLICT; explicit mount:vault+crm stays."""
    repo = _make_r12_b_repo(tmp_path / "r33_dec_policy")
    _write_privacy_policy(repo, force_private_tags=["crm", "secret-tag"])

    mnt_dec = repo / "specs" / "EPIC_006_MNT" / "_cns" / "DECISIONS.md"
    mnt_dec.parent.mkdir(parents=True, exist_ok=True)
    mnt_dec.write_text(
        "# Decisions\n\n"
        "## D-20261219-01 — Keep Plain Vault Decision\n"
        "- **Status:** accepted\n"
        "- **Decision:** R33_VAULT_KEEP_PLAIN\n\n"
        "## D-20261219-02 — Explicit Vault CRM Decision\n"
        "- **Status:** accepted\n"
        "- **scope_id:** mount:vault\n"
        "- **Tags:** crm\n"
        "- **Decision:** R33_VAULT_CRM_KEEP\n\n"
        "## D-20261219-03 — Unmarked Secret Tag In Vault\n"
        "- **Status:** accepted\n"
        "- **Tags:** secret-tag\n"
        "- **Decision:** R33_UNMARKED_TAG_SECRET\n\n"
        "## D-20261219-04 — Unmarked Local Stream In Vault\n"
        "- **Status:** accepted\n"
        "- **Stream:** local-stream\n"
        "- **Decision:** R33_UNMARKED_STREAM_SECRET\n",
        encoding="utf-8",
    )

    inner = cns_storage_git.GitPlainStore(repo, mount_id=cns_storage.DEFAULT_MOUNT, default_scope="public")
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        inner,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={},
        sidecar_ok=True,
    )
    assert (
        wrapper._decision_section_effective_scope(
            [
                "## D-20261219-02 — Explicit Vault CRM Decision",
                "- **scope_id:** mount:vault",
                "- **Tags:** crm",
            ],
            "mount:vault",
        )
        == "mount:vault"
    )
    assert (
        wrapper._decision_section_effective_scope(
            [
                "## D-20261219-02 — Explicit Vault CRM Decision",
                "- **scope_id:** mount:vault",
                "- **Tags:** crm",
            ],
            "local_private",
        )
        == cns_recall._SCOPE_CONFLICT
    )
    assert (
        wrapper._decision_section_effective_scope(
            ["## D-20261219-03 — Unmarked Secret Tag", "- **Tags:** secret-tag"],
            "mount:vault",
        )
        == cns_recall._SCOPE_CONFLICT
    )
    assert (
        wrapper._decision_section_effective_scope(
            ["## D-20261219-04 — Unmarked Local Stream", "- **Stream:** local-stream"],
            "mount:vault",
        )
        == cns_recall._SCOPE_CONFLICT
    )

    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )
    v_mnt = cns_storage.ViewerContext.create(visible={"public", "mount:vault"})
    v_cli = cns_storage.ViewerContext.local_cli()

    cns_recall.query_recall(repo, "R33_VAULT_KEEP_PLAIN", viewer=v_all, exclude_private=False, refresh=True)
    reg = cns_storage.StoreRegistry.for_repo(repo)
    shard_provider = cns_recall.open_recall_shard_provider(repo)
    try:
        cns_recall.sync_mounts_to_recall_shards(reg, shard_provider, viewer=v_all, force_full=True)
    finally:
        shard_provider.close_all()

    for keep_tok in ("R33_VAULT_KEEP_PLAIN", "R33_VAULT_CRM_KEEP"):
        res_mnt = cns_recall.query_recall(repo, keep_tok, viewer=v_mnt, exclude_private=False, refresh=False)
        assert keep_tok in json.dumps(res_mnt.get("anchors") or [])
        assert all(a["scope_id"] == "mount:vault" for a in res_mnt["anchors"])

    for secret_tok in ("R33_UNMARKED_TAG_SECRET", "R33_UNMARKED_STREAM_SECRET"):
        res_mnt = cns_recall.query_recall(repo, secret_tok, viewer=v_mnt, exclude_private=False, refresh=False)
        assert not res_mnt.get("anchors"), f"{secret_tok} leaked to mount:vault: {res_mnt}"
        res_cli = cns_recall.query_recall(repo, secret_tok, viewer=v_cli, exclude_private=False, refresh=False)
        assert not res_cli.get("anchors"), f"{secret_tok} leaked to local_cli: {res_cli}"


def test_p1_r33_1_inherited_isolated_scope_with_crm_tags_preserved(tmp_path: Path) -> None:
    """Inherited mount:vault epics and Markdown specs with tags:[crm] keep mount:vault (not _SCOPE_CONFLICT)."""
    # Case A: repo-wide storage.default_scope=mount:vault + repo_private epic tagged [crm]
    repo_a = _make_r12_b_repo(tmp_path / "r33_repo_default_vault")
    _write_privacy_policy(repo_a, force_private_tags=["crm"])
    _write_storage_cfg(
        repo_a,
        {
            "default_backend": "git_plain",
            "default_scope": "mount:vault",
        },
    )
    ep15 = repo_a / "specs" / "EPIC_015_RPCRM"
    _write_epic(ep15, "EPIC_015_RPCRM", extra_meta={"visibility": "repo_private", "tags": ["crm"]})
    _write_card(ep15, "S1-RPCRM", "VaultInheritedCrmCard", body="R33_EP15_VAULT_CRM_CARD")

    v_vault = cns_storage.ViewerContext.create("vault", visible=frozenset({"public", "mount:vault"}))
    v_cli = cns_storage.ViewerContext.local_cli()
    v_pub = cns_storage.ViewerContext.public_only()

    reg_a, ok_a = cns_recall._load_validated_repo_storage_registry(repo_a)
    assert ok_a is True and reg_a is not None
    assert (
        cns_recall._epic_frontmatter_and_mount_scope(repo_a, ep15, registry=reg_a)
        == "mount:vault"
    )
    assert (
        cns_recall._epic_frontmatter_and_mount_scope(
            repo_a, ep15, registry=None, mount_scope_floor="mount:vault"
        )
        == "mount:vault"
    )

    ep_idx = cns_recall.list_epics_index(repo_a, viewer=v_vault, exclude_private=False, refresh=True)
    ep_map = {e["epic_dir"]: e["scope_id"] for e in ep_idx["epics"]}
    assert ep_map.get("specs/EPIC_015_RPCRM") == "mount:vault"

    card_res = cns_recall.query_recall(
        repo_a, "R33_EP15_VAULT_CRM_CARD", viewer=v_vault, exclude_private=False, refresh=False
    )
    assert any(a["scope_id"] == "mount:vault" for a in card_res.get("anchors", []))
    assert not cns_recall.query_recall(
        repo_a, "R33_EP15_VAULT_CRM_CARD", viewer=v_cli, exclude_private=False, refresh=False
    ).get("anchors")

    # Case B: Markdown spec with tags:[crm] inheriting scope_id: mount:vault from EPIC_020_MNT
    repo_b = _make_r12_b_repo(tmp_path / "r33_md_crm_vault")
    _write_privacy_policy(repo_b, force_private_tags=["crm"])
    ep20 = repo_b / "specs" / "EPIC_020_MNT"
    _write_epic(ep20, "EPIC_020_MNT", extra_meta={"scope_id": "mount:vault"})
    (ep20 / "CRM_SPEC.md").write_text(
        "---\ntags:\n  - crm\n---\n# Vault CRM Spec\n\nR33_EP20_MD_CRM_VAULT_TOKEN\n",
        encoding="utf-8",
    )
    pub_ep = repo_b / "specs" / "EPIC_001_PUB"
    (pub_ep / "CRM_SPEC.md").write_text(
        "---\ntags:\n  - crm\n---\n# Public Epic CRM Spec\n\nR33_PUB_MD_CRM_LP_TOKEN\n",
        encoding="utf-8",
    )

    spec_v = cns_recall.query_recall(
        repo_b, "R33_EP20_MD_CRM_VAULT_TOKEN", viewer=v_vault, exclude_private=False, refresh=True
    )
    assert [
        (a["doc_id"], a["scope_id"])
        for a in spec_v.get("anchors", [])
        if a["doc_id"] == "spec:specs/EPIC_020_MNT/CRM_SPEC.md"
    ] == [("spec:specs/EPIC_020_MNT/CRM_SPEC.md", "mount:vault")]
    assert not cns_recall.query_recall(
        repo_b, "R33_EP20_MD_CRM_VAULT_TOKEN", viewer=v_cli, exclude_private=False, refresh=False
    ).get("anchors")
    assert not cns_recall.query_recall(
        repo_b, "R33_EP20_MD_CRM_VAULT_TOKEN", viewer=v_pub, exclude_private=False, refresh=False
    ).get("anchors")

    # Control: CRM spec in a public epic still clamps to local_private
    pub_crm_cli = cns_recall.query_recall(
        repo_b, "R33_PUB_MD_CRM_LP_TOKEN", viewer=v_cli, exclude_private=False, refresh=False
    )
    assert [
        (a["doc_id"], a["scope_id"])
        for a in pub_crm_cli.get("anchors", [])
        if a["doc_id"] == "spec:specs/EPIC_001_PUB/CRM_SPEC.md"
    ] == [("spec:specs/EPIC_001_PUB/CRM_SPEC.md", "local_private")]
    assert not cns_recall.query_recall(
        repo_b, "R33_PUB_MD_CRM_LP_TOKEN", viewer=v_vault, exclude_private=False, refresh=False
    ).get("anchors")
