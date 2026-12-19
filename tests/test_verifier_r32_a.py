"""Regression tests for Verifier Round-32 finding P1-R32-1."""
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
from test_verifier_r9_v260_a import _write_epic  # noqa: E402


def _write_storage_cfg(repo: Path, storage_cfg: dict) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    cfg["storage"] = storage_cfg
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def _write_privacy_crm_policy(repo: Path) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    priv = dict(cfg.get("privacy") or {})
    priv["repo_posture"] = "public"
    priv["force_private_tags"] = ["crm"]
    cfg["privacy"] = priv
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def test_p1_r32_1_decision_section_incomparable_conflict_stripped_not_local_private(tmp_path: Path) -> None:
    """Repro 1: local_private DECISIONS.md with a mount:vault section strips the section and never leaks."""
    repo = _make_r12_b_repo(tmp_path / "r32_dec_conflict")

    # 1A: Sub-mount with default_scope: local_private containing a mount:vault decision section
    sub_lp = repo / "sub_lp"
    (sub_lp / "_cns").mkdir(parents=True, exist_ok=True)
    sub_dec = sub_lp / "_cns" / "DECISIONS.md"
    sub_dec.write_text(
        "# Decisions\n\n"
        "## D-20261219-01 — Normal local decision\n"
        "- **Status:** active\n"
        "- **Rationale:** SUB_LP_OK_DEC_TOKEN\n\n"
        "## D-20261219-02 — Conflicting vault decision\n"
        "- **Status:** active\n"
        "- **scope_id:** mount:vault\n"
        "- **Rationale:** SUB_LP_VAULT_DEC_SECRET\n",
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

    # 1B: Default mount local_private stream DECISIONS.md with a mount:vault decision section
    lpe_dec = repo / ".cns-local" / "streams" / "EPIC_003_LPE" / "_cns" / "DECISIONS.md"
    lpe_dec.parent.mkdir(parents=True, exist_ok=True)
    lpe_dec.write_text(
        "# Decisions\n\n"
        "## D-20261219-01 — Local stream ok\n"
        "- **Status:** active\n"
        "- **Rationale:** DEF_LP_OK_DEC_TOKEN\n\n"
        "## D-20261219-02 — Conflicting vault section in local_private stream\n"
        "- **Status:** active\n"
        "- **scope_id:** mount:vault\n"
        "- **Rationale:** DEF_LP_VAULT_DEC_SECRET\n",
        encoding="utf-8",
    )

    # Direct wrapper check: _decision_section_effective_scope returns _SCOPE_CONFLICT
    inner = cns_storage_git.GitPlainStore(sub_lp, mount_id="sub_lp", default_scope="local_private")
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        inner,
        repo_root=repo,
        mount_root_path=sub_lp,
        scope_map={},
        sidecar_ok=True,
        scope_floor="local_private",
    )
    conflict_lines = [
        "## D-20261219-02 — Conflicting vault decision",
        "- **Status:** active",
        "- **scope_id:** mount:vault",
        "- **Rationale:** SUB_LP_VAULT_DEC_SECRET",
    ]
    assert wrapper._decision_section_effective_scope(conflict_lines, "local_private") == cns_recall._SCOPE_CONFLICT
    assert wrapper._decision_section_effective_scope(conflict_lines, "mount:other") == cns_recall._SCOPE_CONFLICT

    # Frontmatter conflict in _narrow_decisions_content locks the file without passing _SCOPE_CONFLICT as Locked.scope_id
    fm_conflict_text = "---\nscope_id: mount:vault\n---\n# Decisions\n\n## D-1 — X\n- **Status:** active\n"
    eff_sc, filtered = wrapper._narrow_decisions_content("_cns/DECISIONS.md", fm_conflict_text, "local_private")
    assert eff_sc == cns_recall._SCOPE_CONFLICT
    assert filtered is None

    v_cli = cns_storage.ViewerContext.local_cli()
    v_all = cns_storage.ViewerContext.create(
        "all",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )

    # Sub-mount auto-shard path via query_recall
    for secret in ("SUB_LP_VAULT_DEC_SECRET", "DEF_LP_VAULT_DEC_SECRET"):
        res_cli = cns_recall.query_recall(repo, secret, viewer=v_cli, exclude_private=False, refresh=True)
        assert not res_cli.get("anchors"), f"{secret} leaked to local_cli: {res_cli}"
        res_all = cns_recall.query_recall(repo, secret, viewer=v_all, exclude_private=False, refresh=False)
        assert not res_all.get("anchors"), f"{secret} leaked to v_all: {res_all}"

    # Direct sync_mounts_to_recall_shards check on default mount
    reg = cns_storage.StoreRegistry(repo_root=repo)
    reg.register_mount(
        cns_storage.DEFAULT_MOUNT,
        cns_storage_git.GitPlainStore(repo, mount_id=cns_storage.DEFAULT_MOUNT, default_scope="public"),
        root_path=repo,
        default_scope="public",
    )
    reg.register_mount("sub_lp", inner, root_path=sub_lp, default_scope="local_private")
    shard_dir = tmp_path / "shards"
    shard_dir.mkdir(parents=True, exist_ok=True)
    prov = cns_recall_shards.SqliteRecallShardProvider(shard_dir)
    try:
        cns_recall.sync_mounts_to_recall_shards(reg, prov, viewer=v_all, mode="disk")
        s_def = cns_recall._SidecarNarrowingStoreWrapper(
            reg.get_provider(cns_storage.DEFAULT_MOUNT),
            repo_root=repo,
            mount_root_path=repo,
            scope_map={},
            sidecar_ok=True,
        )
        ref_lpe = cns_storage.ObjRef(
            backend="git_plain",
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key=".cns-local/streams/EPIC_003_LPE/_cns/DECISIONS.md",
        )
        read_lpe = s_def.read(ref_lpe, viewer=v_cli)
        assert isinstance(read_lpe, cns_storage.Readable)
        assert "DEF_LP_OK_DEC_TOKEN" in read_lpe.as_text()
        assert "DEF_LP_VAULT_DEC_SECRET" not in read_lpe.as_text()

        ref_sub = cns_storage.ObjRef(backend="git_plain", mount="sub_lp", logical_key="_cns/DECISIONS.md")
        read_sub = wrapper.read(ref_sub, viewer=v_cli)
        assert isinstance(read_sub, cns_storage.Readable)
        assert "SUB_LP_OK_DEC_TOKEN" in read_sub.as_text()
        assert "SUB_LP_VAULT_DEC_SECRET" not in read_sub.as_text()
    finally:
        prov.close_all()

    # Compatible local_private section in sub_lp remains readable via read() and frontmatter lock returns valid scope_id
    fm_dec = sub_lp / "_cns" / "DECISIONS.md"
    fm_dec.write_text(fm_conflict_text, encoding="utf-8")
    locked_res = wrapper.read(ref_sub, viewer=v_all)
    assert isinstance(locked_res, cns_storage.Locked)
    assert locked_res.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE


def test_p1_r32_1_sidecar_ancestor_and_file_conflict_not_local_private(tmp_path: Path) -> None:
    """Repro 2: conflicting ancestor + file sidecars return _SCOPE_CONFLICT and block refresh=False reads."""
    # Direct unit checks on all 3 sidecar folding helpers
    smap = {
        "specs/EPIC_001_PUB": "mount:other",
        "specs/EPIC_001_PUB/_cns/EPIC.md": "mount:vault",
        "specs/EPIC_001_PUB/SIDECAR_SPEC.md": "mount:vault",
        "specs/EPIC_002_OK": "public",
        "specs/EPIC_002_OK/SPEC.md": "mount:vault",
    }
    assert cns_recall._sidecar_scope_for_epic("specs/EPIC_001_PUB", smap) == cns_recall._SCOPE_CONFLICT
    assert (
        cns_recall._sidecar_scope_for_rel("specs/EPIC_001_PUB/SIDECAR_SPEC.md", smap)
        == cns_recall._SCOPE_CONFLICT
    )
    assert (
        cns_recall._sidecar_scope_for_rel("specs/EPIC_001_PUB/OTHER_FILE.md", smap)
        == cns_recall._SCOPE_CONFLICT
    )
    assert cns_recall._sidecar_scope_for_rel("specs/EPIC_002_OK/SPEC.md", smap) == "mount:vault"

    repo_res = (tmp_path / "shard_unit").resolve()
    (repo_res / "specs" / "EPIC_001_PUB").mkdir(parents=True, exist_ok=True)
    assert (
        cns_recall._sidecar_scope_for_shard_doc(
            {"doc_id": "spec:specs/EPIC_001_PUB/SIDECAR_SPEC.md", "rel_path": "specs/EPIC_001_PUB/SIDECAR_SPEC.md"},
            {},
            repo_root_res=repo_res,
            mount_roots={},
            scope_map=smap,
        )
        == cns_recall._SCOPE_CONFLICT
    )
    assert (
        cns_recall._sidecar_scope_for_shard_doc(
            {
                "doc_id": "ref:cns://git_plain/sub/SIDECAR_SPEC.md",
                "rel_path": "specs/EPIC_001_PUB/SIDECAR_SPEC.md",
            },
            {"mount": "sub", "logical_key": "SIDECAR_SPEC.md"},
            repo_root_res=repo_res,
            mount_roots={"sub": repo_res / "specs" / "EPIC_001_PUB"},
            scope_map={
                "specs/EPIC_001_PUB": "mount:other",
                "specs/EPIC_001_PUB/SIDECAR_SPEC.md": "mount:vault",
            },
        )
        == cns_recall._SCOPE_CONFLICT
    )

    # Live repro: build index while public, then add conflicting ancestor + file sidecars and query with refresh=False
    repo = _make_r12_b_repo(tmp_path / "r32_sidecar_conflict")
    spec_path = repo / "specs" / "EPIC_001_PUB" / "SIDECAR_SPEC.md"
    spec_path.write_text("# Sidecar Spec\n\nSIDECAR_ISO_CONFLICT_SECRET\n", encoding="utf-8")
    cns_recall.build_or_refresh_recall_index(repo)

    sidecar_path = repo / ".cns-local" / "storage_scopes_default.json"
    sidecar_path.parent.mkdir(parents=True, exist_ok=True)
    sidecar_path.write_text(
        json.dumps(
            {
                "specs/EPIC_001_PUB": "mount:other",
                "specs/EPIC_001_PUB/SIDECAR_SPEC.md": "mount:vault",
            }
        ),
        encoding="utf-8",
    )

    v_cli = cns_storage.ViewerContext.local_cli()
    v_all = cns_storage.ViewerContext.create(
        "all",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )

    for do_refresh in (False, True):
        res_cli = cns_recall.query_recall(
            repo,
            "SIDECAR_ISO_CONFLICT_SECRET",
            viewer=v_cli,
            exclude_private=False,
            refresh=do_refresh,
        )
        assert not res_cli.get("anchors"), (
            f"refresh={do_refresh} leaked conflicting sidecar spec to local_cli: {res_cli}"
        )
        res_all = cns_recall.query_recall(
            repo,
            "SIDECAR_ISO_CONFLICT_SECRET",
            viewer=v_all,
            exclude_private=False,
            refresh=False,
        )
        assert not res_all.get("anchors"), (
            f"refresh={do_refresh} leaked conflicting sidecar spec to v_all: {res_all}"
        )

    # Also verify _SidecarNarrowingStoreWrapper skips/locks the conflicting spec
    inner = cns_storage_git.GitPlainStore(repo, mount_id=cns_storage.DEFAULT_MOUNT, default_scope="public")
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        inner,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={
            "specs/EPIC_001_PUB": "mount:other",
            "specs/EPIC_001_PUB/SIDECAR_SPEC.md": "mount:vault",
        },
        sidecar_ok=True,
    )
    assert wrapper._narrow_scope("specs/EPIC_001_PUB/SIDECAR_SPEC.md", "public") is None
    spec_ref = cns_storage.ObjRef(
        backend="git_plain",
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key="specs/EPIC_001_PUB/SIDECAR_SPEC.md",
    )
    assert isinstance(wrapper.read(spec_ref, viewer=v_all), cns_storage.Locked)


def test_p1_r32_1_isolated_decision_with_policy_tag_preserved(tmp_path: Path) -> None:
    """Repro 3: mount:vault decision with Tags: crm stays mount:vault instead of dropping as _SCOPE_CONFLICT."""
    repo = _make_r12_b_repo(tmp_path / "r32_iso_dec_crm")
    _write_privacy_crm_policy(repo)

    pub_ep = repo / "specs" / "EPIC_009_DEC"
    _write_epic(pub_ep, "EPIC_009_DEC", extra_meta={"visibility": "public"})
    dec_file = pub_ep / "_cns" / "DECISIONS.md"
    dec_file.write_text(
        "# Decisions\n\n"
        "## D-20261219-10 — Isolated vault CRM decision\n"
        "- **Status:** active\n"
        "- **scope_id:** mount:vault\n"
        "- **Tags:** crm\n"
        "- **Rationale:** VAULT_CRM_DEC_TOKEN\n\n"
        "## D-20261219-11 — Local private CRM decision\n"
        "- **Status:** active\n"
        "- **Tags:** crm\n"
        "- **Rationale:** LP_CRM_DEC_TOKEN\n",
        encoding="utf-8",
    )

    # Direct wrapper unit checks on _decision_section_effective_scope
    inner = cns_storage_git.GitPlainStore(repo, mount_id=cns_storage.DEFAULT_MOUNT, default_scope="public")
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        inner,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={},
        sidecar_ok=True,
    )
    vault_crm_lines = [
        "## D-20261219-10 — Isolated vault CRM decision",
        "- **Status:** active",
        "- **scope_id:** mount:vault",
        "- **Tags:** crm",
        "- **Rationale:** VAULT_CRM_DEC_TOKEN",
    ]
    lp_crm_lines = [
        "## D-20261219-11 — Local private CRM decision",
        "- **Status:** active",
        "- **Tags:** crm",
        "- **Rationale:** LP_CRM_DEC_TOKEN",
    ]
    assert wrapper._decision_section_effective_scope(vault_crm_lines, "public") == "mount:vault"
    assert wrapper._decision_section_effective_scope(vault_crm_lines, "mount:vault") == "mount:vault"
    assert wrapper._decision_section_effective_scope(vault_crm_lines, "local_private") == cns_recall._SCOPE_CONFLICT
    assert wrapper._decision_section_effective_scope(lp_crm_lines, "public") == "local_private"

    # End-to-end recall indexing & querying
    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = cns_storage.ViewerContext.create("vault", visible=frozenset({"public", "mount:vault"}))

    res_vault = cns_recall.query_recall(
        repo, "VAULT_CRM_DEC_TOKEN", viewer=v_vault, exclude_private=False, refresh=True
    )
    vault_anchors = [
        (a.get("doc_id"), a.get("scope_id"))
        for a in res_vault.get("anchors", [])
        if a.get("doc_id") == "decision:EPIC_009_DEC/D-20261219-10"
    ]
    assert vault_anchors == [("decision:EPIC_009_DEC/D-20261219-10", "mount:vault")], (
        f"Expected mount:vault decision visible to vault viewer, got: {res_vault.get('anchors')}"
    )

    res_cli_vault = cns_recall.query_recall(
        repo, "VAULT_CRM_DEC_TOKEN", viewer=v_cli, exclude_private=False, refresh=False
    )
    assert not any(
        a.get("doc_id") == "decision:EPIC_009_DEC/D-20261219-10"
        for a in res_cli_vault.get("anchors", [])
    )

    res_pub_vault = cns_recall.query_recall(
        repo, "VAULT_CRM_DEC_TOKEN", viewer=v_pub, exclude_private=False, refresh=False
    )
    assert not any(
        a.get("doc_id") == "decision:EPIC_009_DEC/D-20261219-10"
        for a in res_pub_vault.get("anchors", [])
    )

    # Non-isolated CRM decision still clamps to local_private (visible to local_cli, hidden from vault & public)
    res_cli_lp = cns_recall.query_recall(
        repo, "LP_CRM_DEC_TOKEN", viewer=v_cli, exclude_private=False, refresh=False
    )
    lp_anchors = [
        (a.get("doc_id"), a.get("scope_id"))
        for a in res_cli_lp.get("anchors", [])
        if a.get("doc_id") == "decision:EPIC_009_DEC/D-20261219-11"
    ]
    assert lp_anchors == [("decision:EPIC_009_DEC/D-20261219-11", "local_private")]

    res_vault_lp = cns_recall.query_recall(
        repo, "LP_CRM_DEC_TOKEN", viewer=v_vault, exclude_private=False, refresh=False
    )
    assert not any(
        a.get("doc_id") == "decision:EPIC_009_DEC/D-20261219-11"
        for a in res_vault_lp.get("anchors", [])
    )
