"""Regression tests for Verifier Round-22 finding P1-R22-1 (framework/cns_recall.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(FW), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_recall  # noqa: E402
import cns_storage  # noqa: E402
from test_verifier_r12_v260_b import _make_r12_b_repo  # noqa: E402


def _recall_body_blob(payload: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in payload.items() if k != "query"})


def _add_privacy_policy(
    repo: Path,
    *,
    private_departments: list[str] | None = None,
) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    priv = cfg.setdefault("privacy", {})
    if private_departments:
        depts = list(priv.get("private_departments") or [])
        for dept in private_departments:
            if dept not in depts:
                depts.append(dept)
        priv["private_departments"] = depts
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def test_p1_r22_1_query_recall_default_scope_validation_and_floor(tmp_path: Path) -> None:
    """storage.default_scope MUST fail closed across all viewers when invalid and clamp repo-wide on refresh=False/True."""
    repo = _make_r12_b_repo(tmp_path)
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    orig_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_late = cns_storage.ViewerContext.create(visible={"public", "mount:late_vault"})
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault", "mount:late_vault"}
    )

    # Warm recall index under healthy config (default_backend: git_plain).
    pre = cns_recall.query_recall(repo, "PUB_BODY", viewer=v_all, exclude_private=False, refresh=True)
    assert len(pre["anchors"]) >= 1
    assert "PUB_BODY" in _recall_body_blob(pre)

    # 1. Invalid storage.default_scope under default_backend="git_plain" MUST fail closed across ALL viewers
    #    on BOTH refresh=False and refresh=True, and in indexer/shard-policy helpers.
    bad_cfg = dict(orig_cfg)
    bad_cfg["storage"] = dict(orig_cfg["storage"], default_scope="bad scope!!")
    cfg_path.write_text(yaml.safe_dump(bad_cfg, sort_keys=False), encoding="utf-8")

    reg_idx, _prov_idx, _smap_idx, _is_gp_idx, ok_idx = cns_recall._open_local_scope_lookup_for_indexer(repo)  # noqa: SLF001
    assert ok_idx is False
    assert reg_idx is None

    allow_d, mode_d, reg_d = cns_recall._resolve_repo_shard_disk_policy(repo)  # noqa: SLF001
    assert allow_d is False
    assert mode_d == "memory"
    assert reg_d is None

    for do_refresh in (False, True):
        for vwr in (v_pub, v_lp, v_all):
            res_bad = cns_recall.query_recall(
                repo, "PUB_BODY", viewer=vwr, exclude_private=False, refresh=do_refresh
            )
            assert res_bad["anchors"] == []
            assert res_bad["bridges"] == []
            assert res_bad["meta"]["total_hits"] == 0
            assert "PUB_BODY" not in _recall_body_blob(res_bad)

    # 2. Invalid storage.default_scope with default_backend omitted MUST also fail closed.
    bad_omitted = dict(orig_cfg)
    bad_st = {k: v for k, v in orig_cfg["storage"].items() if k != "default_backend"}
    bad_st["default_scope"] = "bad scope!!"
    bad_omitted["storage"] = bad_st
    cfg_path.write_text(yaml.safe_dump(bad_omitted, sort_keys=False), encoding="utf-8")

    for vwr in (v_pub, v_lp, v_all):
        res_bad2 = cns_recall.query_recall(
            repo, "PUB_BODY", viewer=vwr, exclude_private=False, refresh=False
        )
        assert res_bad2["anchors"] == []
        assert res_bad2["meta"]["total_hits"] == 0

    # 3. Valid non-public storage.default_scope="mount:late_vault" under git_plain MUST enforce
    #    a repo-wide floor on BOTH refresh=False and refresh=True, and on shard sync.
    floor_cfg = dict(orig_cfg)
    floor_cfg["storage"] = dict(orig_cfg["storage"], default_scope="mount:late_vault")
    cfg_path.write_text(yaml.safe_dump(floor_cfg, sort_keys=False), encoding="utf-8")

    for do_refresh in (False, True):
        res_pub = cns_recall.query_recall(
            repo, "PUB_BODY", viewer=v_pub, exclude_private=False, refresh=do_refresh
        )
        assert res_pub["anchors"] == []
        assert res_pub["bridges"] == []
        assert "PUB_BODY" not in _recall_body_blob(res_pub)
        assert "EPIC_001_PUB" not in _recall_body_blob(res_pub)

        res_lp = cns_recall.query_recall(
            repo, "PUB_BODY", viewer=v_lp, exclude_private=False, refresh=do_refresh
        )
        assert "PUB_BODY" not in _recall_body_blob(res_lp)
        assert "EPIC_001_PUB" not in _recall_body_blob(res_lp)

        res_late = cns_recall.query_recall(
            repo, "PUB_BODY", viewer=v_late, exclude_private=False, refresh=do_refresh
        )
        assert len(res_late["anchors"]) >= 1
        assert "PUB_BODY" in _recall_body_blob(res_late)
        assert all(a["scope_id"] == "mount:late_vault" for a in res_late["anchors"])

    # Also verify shard sync respects repo-wide floor from validated registry.
    _smap, _sok, reg_floor, mounts_ok, _ = cns_recall._load_live_card_index_scope_guards(repo)  # noqa: SLF001
    assert mounts_ok is True
    assert cns_recall._effective_default_repo_scope_floor(reg_floor) == "mount:late_vault"  # noqa: SLF001
    sp = cns_recall.open_recall_shard_provider(
        repo,
        allow_plaintext_disk_index=False,
        default_mode="memory",
        unlocked_scopes=sorted(v_pub.visible),
    )
    try:
        sync_res = cns_recall.sync_mounts_to_recall_shards(reg_floor, sp, viewer=v_pub)
        assert sync_res["mounts_synced"] == []
        assert sync_res["total_ingested"] == 0
    finally:
        sp.close_all()


def test_p1_r22_1_corrupt_and_symlink_sidecar_fail_closed_all_viewers(tmp_path: Path) -> None:
    """Corrupt or symlinked sidecars MUST fail closed across ALL viewers (never widening mount:vault to local_private)."""
    repo = _make_r12_b_repo(tmp_path)
    sc_dir = repo / ".cns-local"
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:vault",
                    "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "local_private",
                },
            }
        ),
        encoding="utf-8",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )

    # Healthy warm index first: v_all sees S2-SC, v_lp does NOT see S2-SC.
    pre_all = cns_recall.query_recall(repo, "SC_MNT_BODY", viewer=v_all, exclude_private=False, refresh=True)
    assert "SC_MNT_BODY" in _recall_body_blob(pre_all)
    pre_lp = cns_recall.query_recall(repo, "SC_MNT_BODY", viewer=v_lp, exclude_private=False, refresh=False)
    assert "SC_MNT_BODY" not in _recall_body_blob(pre_lp)

    def _assert_all_viewers_fail_closed() -> None:
        for do_refresh in (False, True):
            for vwr in (v_pub, v_lp, v_all):
                for term in ("SC_MNT_BODY", "PUB_BODY", "SC_LP_BODY"):
                    res = cns_recall.query_recall(
                        repo, term, viewer=vwr, exclude_private=False, refresh=do_refresh
                    )
                    assert res["anchors"] == []
                    assert res["bridges"] == []
                    assert res["meta"]["total_hits"] == 0
                    blob = _recall_body_blob(res)
                    assert "SC_MNT_BODY" not in blob
                    assert "PUB_BODY" not in blob
                    assert "SC_LP_BODY" not in blob

        # _SidecarNarrowingStoreWrapper MUST fail closed on list_refs/read/stat for ALL viewers.
        raw_prov = cns_storage.StoreRegistry.for_repo(repo).get_mount(cns_storage.DEFAULT_MOUNT).provider
        wrapper = cns_recall._SidecarNarrowingStoreWrapper(  # noqa: SLF001
            raw_prov,
            repo_root=repo,
            mount_root_path=repo,
            scope_map={},
            sidecar_ok=False,
        )
        assert wrapper.list_refs("specs/EPIC_001_PUB", viewer=v_all) == []
        ref = cns_storage.ObjRef(
            backend=cns_storage.DEFAULT_BACKEND,
            mount=cns_storage.DEFAULT_MOUNT,
            logical_key="specs/EPIC_001_PUB/_cns/work/S2-SC.md",
        )
        assert isinstance(wrapper.read(ref, viewer=v_all), cns_storage.Locked)
        assert isinstance(wrapper.stat(ref, viewer=v_all), cns_storage.Locked)

        # sync_mounts_to_recall_shards and _sync_visible_doc_scopes_to_shard_provider MUST fail closed.
        sp = cns_recall.open_recall_shard_provider(
            repo,
            allow_plaintext_disk_index=False,
            default_mode="memory",
            unlocked_scopes=sorted(v_all.visible),
        )
        try:
            sm = cns_recall.sync_mounts_to_recall_shards(
                cns_storage.StoreRegistry.for_repo(repo),
                sp,
                viewer=v_all,
                sidecar_ok=False,
            )
            assert sm.get("fail_closed") is True
            assert sm["mounts_synced"] == []
            assert sm["total_ingested"] == 0
            # Direct shard query MUST also fail closed across all viewers.
            sh_res = cns_recall.query_recall(
                repo, "SC_MNT_BODY", viewer=v_all, exclude_private=False, shard_provider=sp
            )
            assert sh_res["anchors"] == []
            assert sh_res["meta"]["total_hits"] == 0
        finally:
            sp.close_all()

    # Case A: Corrupt sidecar JSON
    sc_path.write_text("{corrupt sidecar json", encoding="utf-8")
    _assert_all_viewers_fail_closed()

    # Case B: Symlinked sidecar JSON
    target_dir = tmp_path / "ext_sidecar_target"
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / "real_scopes.json"
    target_file.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")
    sc_path.unlink()
    sc_path.symlink_to(target_file)
    _assert_all_viewers_fail_closed()


def test_p1_r22_1_duplicate_stream_and_department_monotonic(tmp_path: Path) -> None:
    """Duplicate Stream:/Department: lines MUST clamp monotonically regardless of order in wrapper and corpus indexer."""
    repo = _make_r12_b_repo(tmp_path)
    _add_privacy_policy(repo, private_departments=["finance"])

    raw_prov = cns_storage.StoreRegistry.for_repo(repo).get_mount(cns_storage.DEFAULT_MOUNT).provider
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(  # noqa: SLF001
        raw_prov,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={},
        sidecar_ok=True,
    )

    sec_st_strict_first = [
        "## D-20261219-50 — Duplicate Stream Strict First",
        "- **Stream:** local-stream",
        "- **Stream:** public-stream",
    ]
    sec_st_weak_first = [
        "## D-20261219-51 — Duplicate Stream Weak First",
        "- **Stream:** public-stream",
        "- **Stream:** local-stream",
    ]
    sec_dp_strict_first = [
        "## D-20261219-52 — Duplicate Department Strict First",
        "- **Department:** finance",
        "- **Department:** engineering",
    ]
    sec_dp_weak_first = [
        "## D-20261219-53 — Duplicate Department Weak First",
        "- **Department:** engineering",
        "- **Department:** finance",
    ]
    for sec in (sec_st_strict_first, sec_st_weak_first, sec_dp_strict_first, sec_dp_weak_first):
        assert wrapper._decision_section_effective_scope(sec, "public") == "local_private"  # noqa: SLF001

    # End-to-end corpus indexing / query_recall check for all four orders.
    pub_dec = repo / "specs" / "EPIC_001_PUB" / "_cns" / "DECISIONS.md"
    pub_dec.parent.mkdir(parents=True, exist_ok=True)
    toks = (
        "R22_DUP_ST_SF_50",
        "R22_DUP_ST_WF_51",
        "R22_DUP_DP_SF_52",
        "R22_DUP_DP_WF_53",
    )
    pub_dec.write_text(
        "# Decisions\n\n"
        f"## D-20261219-50 — Duplicate Stream Strict First\n"
        f"- **Status:** accepted\n"
        f"- **Stream:** local-stream\n"
        f"- **Stream:** public-stream\n\n"
        f"Secret {toks[0]}.\n\n"
        f"## D-20261219-51 — Duplicate Stream Weak First\n"
        f"- **Status:** accepted\n"
        f"- **Stream:** public-stream\n"
        f"- **Stream:** local-stream\n\n"
        f"Secret {toks[1]}.\n\n"
        f"## D-20261219-52 — Duplicate Department Strict First\n"
        f"- **Status:** accepted\n"
        f"- **Department:** finance\n"
        f"- **Department:** engineering\n\n"
        f"Secret {toks[2]}.\n\n"
        f"## D-20261219-53 — Duplicate Department Weak First\n"
        f"- **Status:** accepted\n"
        f"- **Department:** engineering\n"
        f"- **Department:** finance\n\n"
        f"Secret {toks[3]}.\n",
        encoding="utf-8",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    cns_recall.build_or_refresh_recall_index(repo, force=True)

    for tok in toks:
        res_pub = cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=False)
        assert tok not in _recall_body_blob(res_pub)
        res_lp = cns_recall.query_recall(repo, tok, viewer=v_lp, exclude_private=False, refresh=False)
        assert tok in _recall_body_blob(res_lp)
        assert all(a["scope_id"] == "local_private" for a in res_lp["anchors"] if tok in json.dumps(a))
