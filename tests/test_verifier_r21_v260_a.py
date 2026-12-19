"""Regression tests for Verifier Round-21 finding P1-R21-1 (framework/cns_recall.py)."""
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
    force_private_tags: list[str] | None = None,
    private_departments: list[str] | None = None,
) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    priv = cfg.setdefault("privacy", {})
    if force_private_tags:
        tags = list(priv.get("force_private_tags") or [])
        for tag in force_private_tags:
            if tag not in tags:
                tags.append(tag)
        priv["force_private_tags"] = tags
    if private_departments:
        depts = list(priv.get("private_departments") or [])
        for dept in private_departments:
            if dept not in depts:
                depts.append(dept)
        priv["private_departments"] = depts
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def test_p1_r21_1_stream_department_trailing_prose_and_multiline_scope_visibility(
    tmp_path: Path,
) -> None:
    """Trailing prose after Stream:/Department:/Tags: and multiline Scope ID:/Visibility: MUST clamp cleanly."""
    repo = _make_r12_b_repo(tmp_path)
    _add_privacy_policy(
        repo,
        force_private_tags=["secret-tag"],
        private_departments=["finance"],
    )

    tok_stream_prose = "R21_STREAM_PROSE_SECRET_21"
    tok_dept_prose = "R21_DEPT_PROSE_SECRET_22"
    tok_scope_ml = "R21_SCOPE_MULTILINE_SECRET_23"
    tok_vis_ml = "R21_VIS_MULTILINE_SECRET_24"
    tok_tags_prose = "R21_TAGS_PROSE_KEEP_25"
    tok_tags_ml_prose = "R21_TAGS_ML_PROSE_SECRET_26"
    tok_quoted_stream = "R21_STREAM_QUOTED_SECRET_27"
    tok_blank_after_empty = "R21_BLANK_AFTER_EMPTY_KEEP_28"

    pub_dec = repo / "specs" / "EPIC_001_PUB" / "_cns" / "DECISIONS.md"
    pub_dec.parent.mkdir(parents=True, exist_ok=True)
    pub_dec.write_text(
        "# Public Decisions\n\n"
        f"## D-20261219-21 — Stream With Trailing Prose\n"
        f"- **Date/Time (ET):** 2026-12-19 11:00 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Stream:** local-stream\n\n"
        f"Rationale prose explaining {tok_stream_prose} must stay local_private.\n\n"
        f"## D-20261219-22 — Department With Trailing Prose\n"
        f"- **Date/Time (ET):** 2026-12-19 11:01 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Department:** finance\n\n"
        f"Rationale prose explaining {tok_dept_prose} must stay local_private.\n\n"
        f"## D-20261219-23 — Multiline Scope ID\n"
        f"- **Date/Time (ET):** 2026-12-19 11:02 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Scope ID:**\n"
        f"  mount:vault\n\n"
        f"Rationale prose explaining {tok_scope_ml} must stay in mount:vault.\n\n"
        f"## D-20261219-24 — Multiline Visibility\n"
        f"- **Date/Time (ET):** 2026-12-19 11:03 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Visibility:**\n"
        f"  `local_private`\n\n"
        f"Rationale prose explaining {tok_vis_ml} must stay local_private.\n\n"
        f"## D-20261219-25 — Public Tags Followed By Prose Mentioning Secret Word\n"
        f"- **Date/Time (ET):** 2026-12-19 11:04 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Tags:** alpha\n"
        f"This prose mentions secret-tag casually for {tok_tags_prose}.\n\n"
        f"## D-20261219-26 — Multiline Tags Followed Immediately By Prose\n"
        f"- **Date/Time (ET):** 2026-12-19 11:05 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Tags:**\n"
        f"  - `secret-tag`\n"
        f"Trailing prose line for {tok_tags_ml_prose} should not become a tag.\n\n"
        f"## D-20261219-27 — Quoted Stream With Trailing Prose\n"
        f"- **Date/Time (ET):** 2026-12-19 11:06 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Stream:** \"local-stream\"\n"
        f"No blank line prose for {tok_quoted_stream}.\n\n"
        f"## D-20261219-28 — Empty Scope ID Followed By Blank Line And Prose\n"
        f"- **Date/Time (ET):** 2026-12-19 11:07 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Scope ID:**\n\n"
        f"General public rationale for {tok_blank_after_empty}.\n",
        encoding="utf-8",
    )

    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )
    v_pub = cns_storage.ViewerContext.public_only()
    v_lp_only = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private"}
    )
    v_mnt = cns_storage.ViewerContext.create(visible={"public", "mount:vault"})

    cns_recall.query_recall(repo, tok_stream_prose, viewer=v_all, exclude_private=False, refresh=True)
    reg = cns_storage.StoreRegistry.for_repo(repo)
    shard_provider = cns_recall.open_recall_shard_provider(repo)
    try:
        cns_recall.sync_mounts_to_recall_shards(reg, shard_provider, viewer=v_all, force_full=True)
    finally:
        shard_provider.close_all()

    # local_private policy decisions (21, 22, 24, 26, 27) MUST NOT leak to public or mount:vault-only.
    for tok, dec_id in (
        (tok_stream_prose, "decision:EPIC_001_PUB/D-20261219-21"),
        (tok_dept_prose, "decision:EPIC_001_PUB/D-20261219-22"),
        (tok_vis_ml, "decision:EPIC_001_PUB/D-20261219-24"),
        (tok_tags_ml_prose, "decision:EPIC_001_PUB/D-20261219-26"),
        (tok_quoted_stream, "decision:EPIC_001_PUB/D-20261219-27"),
    ):
        pub_res = cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=False)
        assert tok not in _recall_body_blob(pub_res), f"leaked {dec_id} to public"
        assert pub_res["anchors"] == []

        mnt_res = cns_recall.query_recall(repo, tok, viewer=v_mnt, exclude_private=False, refresh=False)
        assert tok not in _recall_body_blob(mnt_res), f"leaked {dec_id} to mount:vault"
        assert mnt_res["anchors"] == []

        lp_res = cns_recall.query_recall(repo, tok, viewer=v_lp_only, exclude_private=False, refresh=False)
        assert tok in _recall_body_blob(lp_res)
        lp_anchors = {a["doc_id"]: a["scope_id"] for a in lp_res["anchors"]}
        assert lp_anchors.get(dec_id) == "local_private"

    # D-20261219-23 (multiline Scope ID: mount:vault) MUST NOT leak to public or local_private-only.
    for label, vwr in (("public", v_pub), ("local_private", v_lp_only)):
        leak_23 = cns_recall.query_recall(repo, tok_scope_ml, viewer=vwr, exclude_private=False, refresh=False)
        assert tok_scope_ml not in _recall_body_blob(leak_23), f"leaked D-20261219-23 to {label}"
        assert leak_23["anchors"] == []

    mnt_23 = cns_recall.query_recall(repo, tok_scope_ml, viewer=v_mnt, exclude_private=False, refresh=False)
    assert tok_scope_ml in _recall_body_blob(mnt_23)
    mnt_anchors_23 = {a["doc_id"]: a["scope_id"] for a in mnt_23["anchors"]}
    assert mnt_anchors_23.get("decision:EPIC_001_PUB/D-20261219-23") == "mount:vault"

    # D-20261219-25: trailing prose mentioning "secret-tag" MUST NOT pollute tags and hide a public decision.
    pub_25 = cns_recall.query_recall(repo, tok_tags_prose, viewer=v_pub, exclude_private=False, refresh=False)
    assert tok_tags_prose in _recall_body_blob(pub_25)
    pub_anchors_25 = {a["doc_id"]: a["scope_id"] for a in pub_25["anchors"]}
    assert pub_anchors_25.get("decision:EPIC_001_PUB/D-20261219-25") == "public"

    # D-20261219-26: trailing prose words MUST NOT be ingested into metadata tags.
    lp_26 = cns_recall.query_recall(repo, tok_tags_ml_prose, viewer=v_lp_only, exclude_private=False, refresh=False)
    a26 = next(a for a in lp_26["anchors"] if a["doc_id"] == "decision:EPIC_001_PUB/D-20261219-26")
    # Fetch directly via index metadata to verify exact tag list contains no prose words.
    idx_conn = cns_recall._open_recall_db(repo, create=False, init_schema=False)  # noqa: SLF001
    assert idx_conn is not None
    try:
        row_26 = idx_conn.execute(
            "SELECT meta_json FROM doc_meta WHERE doc_id = ?",
            ("decision:EPIC_001_PUB/D-20261219-26",),
        ).fetchone()
    finally:
        idx_conn.close()
    assert a26["scope_id"] == "local_private"
    assert row_26 is not None
    assert json.loads(row_26["meta_json"])["tags"] == ["secret-tag"]

    # D-20261219-28: empty Scope ID followed by blank line + prose MUST NOT swallow prose as invalid scope.
    pub_28 = cns_recall.query_recall(
        repo, tok_blank_after_empty, viewer=v_pub, exclude_private=False, refresh=False
    )
    assert tok_blank_after_empty in _recall_body_blob(pub_28)
    pub_anchors_28 = {a["doc_id"]: a["scope_id"] for a in pub_28["anchors"]}
    assert pub_anchors_28.get("decision:EPIC_001_PUB/D-20261219-28") == "public"


def test_p1_r21_1_sidecar_wrapper_quoted_and_blank_line_decisions(tmp_path: Path) -> None:
    """_SidecarNarrowingStoreWrapper MUST strip quotes and never swallow prose after blank lines."""
    repo = _make_r12_b_repo(tmp_path)
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(  # noqa: SLF001
        cns_storage.StoreRegistry.for_repo(repo).get_mount(cns_storage.DEFAULT_MOUNT).provider,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={},
        sidecar_ok=True,
    )
    # Quoted scope_id clamps cleanly to mount:vault.
    sec_quoted = [
        "## D-20261219-30 — Quoted Scope ID",
        '- **Scope ID:** "mount:vault"',
    ]
    assert wrapper._decision_section_effective_scope(sec_quoted, "public") == "mount:vault"  # noqa: SLF001

    # Empty Scope ID followed by blank line + prose MUST stay public (not fail-closed on prose).
    sec_blank = [
        "## D-20261219-31 — Empty Scope ID Then Blank Line",
        "- **Scope ID:**",
        "",
        "General rationale prose explaining nothing sensitive.",
    ]
    assert wrapper._decision_section_effective_scope(sec_blank, "public") == "public"  # noqa: SLF001

    # Bulleted tags followed by prose without blank line MUST stop at first non-bullet line.
    _add_privacy_policy(repo, force_private_tags=["secret-tag"])
    wrapper_pol = cns_recall._SidecarNarrowingStoreWrapper(  # noqa: SLF001
        cns_storage.StoreRegistry.for_repo(repo).get_mount(cns_storage.DEFAULT_MOUNT).provider,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={},
        sidecar_ok=True,
    )
    sec_tag_prose = [
        "## D-20261219-32 — Bulleted Tag Then Prose",
        "- **Tags:**",
        "  - benign",
        "This prose mentions secret-tag incidentally.",
    ]
    assert wrapper_pol._decision_section_effective_scope(sec_tag_prose, "public") == "public"  # noqa: SLF001


def test_p1_r21_1_storage_default_scope_validation_and_floor_refresh_false(tmp_path: Path) -> None:
    """storage.default_scope MUST fail closed when invalid and enforce a repo-wide floor on refresh=False."""
    repo = _make_r12_b_repo(tmp_path)
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    orig_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault", "mount:late_vault"}
    )
    v_lp_only = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private"}
    )
    v_pub = cns_storage.ViewerContext.public_only()
    v_late = cns_storage.ViewerContext.create(visible={"public", "mount:late_vault"})

    # Warm card_index under healthy config (default_backend: git_plain).
    pre = cns_recall.search_cards_index(repo, viewer=v_all, exclude_private=False, refresh=True)
    assert len(pre["matches"]) >= 1

    # 1. Invalid storage.default_scope under default_backend="git_plain" MUST fail closed across ALL viewers.
    bad_cfg = dict(orig_cfg)
    bad_cfg["storage"] = dict(orig_cfg["storage"], default_scope="bad scope!!")
    cfg_path.write_text(yaml.safe_dump(bad_cfg, sort_keys=False), encoding="utf-8")

    for vwr in (v_pub, v_lp_only, v_all):
        sc_bad = cns_recall.search_cards_index(repo, viewer=vwr, exclude_private=False, refresh=False)
        td_bad = cns_recall.get_today_activity(repo, viewer=vwr, exclude_private=False, refresh=False)
        ep_bad = cns_recall.list_epics_index(repo, viewer=vwr, exclude_private=False, refresh=False)
        assert sc_bad["matches"] == [] and sc_bad["indexed_cards"] == 0
        assert td_bad["items"] == [] and td_bad["indexed_cards"] == 0
        assert ep_bad["epics"] == [] and ep_bad["indexed_cards"] == 0

    # 2. Invalid storage.default_scope with default_backend omitted MUST also fail closed.
    bad_omitted = dict(orig_cfg)
    bad_st = {k: v for k, v in orig_cfg["storage"].items() if k != "default_backend"}
    bad_st["default_scope"] = "bad scope!!"
    bad_omitted["storage"] = bad_st
    cfg_path.write_text(yaml.safe_dump(bad_omitted, sort_keys=False), encoding="utf-8")

    sc_bad2 = cns_recall.search_cards_index(repo, viewer=v_all, exclude_private=False, refresh=False)
    assert sc_bad2["matches"] == [] and sc_bad2["indexed_cards"] == 0

    # 3. Valid non-public storage.default_scope="mount:late_vault" under git_plain MUST enforce repo-wide floor.
    floor_cfg = dict(orig_cfg)
    floor_cfg["storage"] = dict(orig_cfg["storage"], default_scope="mount:late_vault")
    cfg_path.write_text(yaml.safe_dump(floor_cfg, sort_keys=False), encoding="utf-8")

    # Public viewer MUST see zero matches/epics under repo-wide mount:late_vault floor.
    sc_pub = cns_recall.search_cards_index(repo, viewer=v_pub, exclude_private=False, refresh=False)
    td_pub = cns_recall.get_today_activity(repo, viewer=v_pub, exclude_private=False, refresh=False)
    ep_pub = cns_recall.list_epics_index(repo, viewer=v_pub, exclude_private=False, refresh=False)
    assert sc_pub["matches"] == [] and sc_pub["indexed_cards"] == 0
    assert td_pub["items"] == [] and td_pub["indexed_cards"] == 0
    assert ep_pub["epics"] == [] and ep_pub["indexed_cards"] == 0

    # local_private-only viewer MUST NOT see EPIC_001_PUB/S1-PUB (now mount:late_vault), only local_private rows.
    sc_lp = cns_recall.search_cards_index(repo, viewer=v_lp_only, exclude_private=False, refresh=False)
    lp_uids = {m["uid"] for m in sc_lp["matches"]}
    assert "EPIC_001_PUB/S1-PUB" not in lp_uids
    assert all(m["scope_id"] == "local_private" for m in sc_lp["matches"])
    td_lp = cns_recall.get_today_activity(repo, viewer=v_lp_only, exclude_private=False, refresh=False)
    assert "EPIC_001_PUB/S1-PUB" not in {m["uid"] for m in td_lp["items"]}
    ep_lp = cns_recall.list_epics_index(repo, viewer=v_lp_only, exclude_private=False, refresh=False)
    assert "EPIC_001_PUB" not in {e["epic_id"] for e in ep_lp["epics"]}

    # Authorized mount:late_vault viewer sees EPIC_001_PUB/S1-PUB narrowed to mount:late_vault.
    sc_late = cns_recall.search_cards_index(repo, viewer=v_late, exclude_private=False, refresh=False)
    by_uid = {m["uid"]: m for m in sc_late["matches"]}
    assert "EPIC_001_PUB/S1-PUB" in by_uid
    assert by_uid["EPIC_001_PUB/S1-PUB"]["scope_id"] == "mount:late_vault"
    assert by_uid["EPIC_001_PUB/S1-PUB"]["private"] is True
    # EPIC_006_MNT/mount:vault clamped with mount:late_vault becomes incomparable -> local_private (hidden from v_late).
    assert not any(uid.startswith("EPIC_006_MNT/") for uid in by_uid)
