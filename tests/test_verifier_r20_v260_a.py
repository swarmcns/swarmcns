"""Regression tests for Verifier Round-20 finding P1-R20-1 (framework/cns_recall.py)."""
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
from test_verifier_r9_v260_a import _write_card, _write_epic  # noqa: E402


def _recall_body_blob(payload: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in payload.items() if k != "query"})


def _write_sidecar(repo: Path, dotdir: str, mapping: dict[str, str]) -> Path:
    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(json.dumps({"version": 1, "scopes": mapping}), encoding="utf-8")
    return sc_path


def _add_force_private_tag(repo: Path, tag: str) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    priv = cfg.setdefault("privacy", {})
    tags = list(priv.get("force_private_tags") or [])
    if tag not in tags:
        tags.append(tag)
    priv["force_private_tags"] = tags
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def test_p1_r20_1_decisions_is_private_and_policy_tags_stream_stripped(tmp_path: Path) -> None:
    """Is Private: true and policy-private Tags:/Stream: decision sections MUST be stripped and clamped."""
    repo = _make_r12_b_repo(tmp_path)
    _add_force_private_tag(repo, "secret-tag")

    tok_vault = "R20_VAULT_KEEP_101"
    tok_is_priv = "R20_IS_PRIVATE_SECRET_102"
    tok_tag = "R20_TAG_SECRET_103"
    tok_tag_ml = "R20_TAG_MULTILINE_SECRET_104"
    tok_stream = "R20_STREAM_SECRET_105"
    tok_vis_conflict = "R20_IS_PRIV_VS_VIS_PUB_106"
    tok_pub_keep = "R20_PUB_KEEP_201"
    tok_pub_is_priv = "R20_PUB_IS_PRIV_202"
    tok_pub_tag = "R20_PUB_TAG_203"

    mnt_dec = repo / "specs" / "EPIC_006_MNT" / "_cns" / "DECISIONS.md"
    mnt_dec.parent.mkdir(parents=True, exist_ok=True)
    mnt_dec.write_text(
        "# Decisions\n\n"
        f"## D-20261219-01 — Keep In Vault\n"
        f"- **Date/Time (ET):** 2026-12-19 10:00 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Decision:** Keep {tok_vault} in mount:vault.\n\n"
        f"## D-20261219-02 — Is Private Override\n"
        f"- **Date/Time (ET):** 2026-12-19 10:01 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Is Private:** true\n"
        f"- **Decision:** Guard {tok_is_priv} strictly in local_private.\n\n"
        f"## D-20261219-03 — Policy Tag Override\n"
        f"- **Date/Time (ET):** 2026-12-19 10:02 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Tags:** secret-tag\n"
        f"- **Decision:** Guard {tok_tag} strictly in local_private.\n\n"
        f"## D-20261219-04 — Multiline Policy Tag Override\n"
        f"- **Date/Time (ET):** 2026-12-19 10:03 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Tags:**\n"
        f"  - secret-tag\n"
        f"- **Decision:** Guard {tok_tag_ml} strictly in local_private.\n\n"
        f"## D-20261219-05 — Policy Stream Override\n"
        f"- **Date/Time (ET):** 2026-12-19 10:04 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Stream:** local-stream\n"
        f"- **Decision:** Guard {tok_stream} strictly in local_private.\n\n"
        f"## D-20261219-06 — Is Private Beats Visibility Public\n"
        f"- **Date/Time (ET):** 2026-12-19 10:05 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Visibility:** public\n"
        f"- **Is Private:** true\n"
        f"- **Decision:** Guard {tok_vis_conflict} even when visibility says public.\n",
        encoding="utf-8",
    )

    pub_dec = repo / "specs" / "EPIC_001_PUB" / "_cns" / "DECISIONS.md"
    pub_dec.parent.mkdir(parents=True, exist_ok=True)
    pub_dec.write_text(
        "# Public Decisions\n\n"
        f"## D-20261219-11 — Keep Public\n"
        f"- **Date/Time (ET):** 2026-12-19 10:10 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Decision:** Keep {tok_pub_keep} public.\n\n"
        f"## D-20261219-12 — Public File Is Private Decision\n"
        f"- **Date/Time (ET):** 2026-12-19 10:11 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Is Private:** true\n"
        f"- **Decision:** Hide {tok_pub_is_priv} from public.\n\n"
        f"## D-20261219-13 — Public File Tagged Private Decision\n"
        f"- **Date/Time (ET):** 2026-12-19 10:12 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Tags:** secret-tag\n"
        f"- **Decision:** Hide {tok_pub_tag} from public.\n",
        encoding="utf-8",
    )

    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )
    v_mnt = cns_storage.ViewerContext.create(visible={"public", "mount:vault"})
    v_lp_only = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"})
    v_pub = cns_storage.ViewerContext.public_only()

    # Build recall index and shard mirrors under broad clearance.
    cns_recall.query_recall(repo, tok_vault, viewer=v_all, exclude_private=False, refresh=True)
    reg = cns_storage.StoreRegistry.for_repo(repo)
    shard_provider = cns_recall.open_recall_shard_provider(repo)
    try:
        cns_recall.sync_mounts_to_recall_shards(reg, shard_provider, viewer=v_all, force_full=True)
    finally:
        shard_provider.close_all()

    # mount:vault viewer sees D-20261219-01 via vault ref and decision row.
    mnt_ok = cns_recall.query_recall(repo, tok_vault, viewer=v_mnt, exclude_private=False, refresh=False)
    assert tok_vault in _recall_body_blob(mnt_ok)
    mnt_ids = {a["doc_id"] for a in mnt_ok["anchors"]}
    assert any(d.startswith("ref:cns://git_plain/vault/") and d.endswith("/DECISIONS.md") for d in mnt_ids)
    assert "decision:EPIC_006_MNT/D-20261219-01" in mnt_ids

    # mount:vault viewer MUST NEVER see any of D-20261219-02..06.
    for secret_tok, dec_id in (
        (tok_is_priv, "decision:EPIC_006_MNT/D-20261219-02"),
        (tok_tag, "decision:EPIC_006_MNT/D-20261219-03"),
        (tok_tag_ml, "decision:EPIC_006_MNT/D-20261219-04"),
        (tok_stream, "decision:EPIC_006_MNT/D-20261219-05"),
        (tok_vis_conflict, "decision:EPIC_006_MNT/D-20261219-06"),
    ):
        mnt_leak = cns_recall.query_recall(repo, secret_tok, viewer=v_mnt, exclude_private=False, refresh=False)
        assert secret_tok not in _recall_body_blob(mnt_leak)
        assert mnt_leak["anchors"] == []

        # Individual decision rows are clamped to local_private (never leaked via vault ref blob).
        lp_ok = cns_recall.query_recall(repo, secret_tok, viewer=v_lp_only, exclude_private=False, refresh=False)
        assert secret_tok in _recall_body_blob(lp_ok)
        lp_anchors = {a["doc_id"]: a["scope_id"] for a in lp_ok["anchors"]}
        assert lp_anchors.get(dec_id) == "local_private"
        assert not any(d.startswith("ref:cns://git_plain/vault/") for d in lp_anchors)

    # Public default mount DECISIONS.md MUST keep D-11 and strip D-12 / D-13.
    pub_ok = cns_recall.query_recall(repo, tok_pub_keep, viewer=v_pub, refresh=False)
    assert tok_pub_keep in _recall_body_blob(pub_ok)
    for pub_secret in (tok_pub_is_priv, tok_pub_tag):
        pub_leak = cns_recall.query_recall(repo, pub_secret, viewer=v_pub, refresh=False)
        assert pub_secret not in _recall_body_blob(pub_leak)
        assert pub_leak["anchors"] == []


def test_p1_r20_1_card_index_live_sidecar_epic_and_card_refresh_false(tmp_path: Path) -> None:
    """search_cards_index and get_today_activity MUST enforce live sidecars even with refresh=False."""
    repo = _make_r12_b_repo(tmp_path)
    # Remove pre-existing sidecars from fixture so S1-PUB is public at index build time.
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )
    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(visible={"public", "local_private"})

    # Build card_index before applying the epic-level sidecar.
    before_pub = cns_recall.search_cards_index(repo, viewer=v_pub, refresh=True)
    before_uids = {m["uid"] for m in before_pub["matches"]}
    assert "EPIC_001_PUB/S1-PUB" in before_uids
    before_count = int(before_pub["indexed_cards"])
    before_today = cns_recall.get_today_activity(repo, viewer=v_pub, refresh=False)
    assert "EPIC_001_PUB/S1-PUB" in {m["uid"] for m in before_today["items"]}

    # Narrow entire EPIC_001_PUB via bare EPIC.md sidecar without refreshing index.
    sc_path = _write_sidecar(repo, ".cns-local", {"specs/EPIC_001_PUB/EPIC.md": "local_private"})

    for query_kw in ({}, {"query": "PUB_BODY"}):
        res_pub = cns_recall.search_cards_index(repo, viewer=v_pub, refresh=False, **query_kw)
        assert not any(m["uid"].startswith("EPIC_001_PUB/") for m in res_pub["matches"])
        assert int(res_pub["indexed_cards"]) < before_count

    today_pub = cns_recall.get_today_activity(repo, viewer=v_pub, refresh=False)
    assert not any(m["uid"].startswith("EPIC_001_PUB/") for m in today_pub["items"])
    assert int(today_pub["indexed_cards"]) < int(before_today["indexed_cards"])

    # Authorized local_private viewer still sees S1-PUB with narrowed scope_id.
    res_lp = cns_recall.search_cards_index(repo, viewer=v_lp, exclude_private=False, refresh=False)
    lp_by_uid = {m["uid"]: m for m in res_lp["matches"]}
    assert "EPIC_001_PUB/S1-PUB" in lp_by_uid
    assert lp_by_uid["EPIC_001_PUB/S1-PUB"]["scope_id"] == "local_private"
    assert lp_by_uid["EPIC_001_PUB/S1-PUB"]["private"] is True

    # Replace with card-level sidecar ONLY and re-check with refresh=False.
    sc_path.write_text(
        json.dumps({"version": 1, "scopes": {"specs/EPIC_001_PUB/_cns/work/S1-PUB.md": "local_private"}}),
        encoding="utf-8",
    )
    for query_kw in ({}, {"query": "PUB_BODY"}):
        res_card = cns_recall.search_cards_index(repo, viewer=v_pub, refresh=False, **query_kw)
        assert "EPIC_001_PUB/S1-PUB" not in {m["uid"] for m in res_card["matches"]}
    today_card = cns_recall.get_today_activity(repo, viewer=v_pub, refresh=False)
    assert "EPIC_001_PUB/S1-PUB" not in {m["uid"] for m in today_card["items"]}
    # Confirm v_all can still inspect authorized cards without breaking index integrity.
    res_all = cns_recall.search_cards_index(repo, viewer=v_all, exclude_private=False, refresh=False)
    assert "EPIC_001_PUB/S1-PUB" in {m["uid"] for m in res_all["matches"]}


def test_p1_r20_1_card_index_fails_closed_on_corrupt_sidecar_and_invalid_mount(tmp_path: Path) -> None:
    """Corrupt sidecar or invalid storage mount config MUST fail closed (empty) on refresh=False."""
    repo = _make_r12_b_repo(tmp_path)
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )
    cns_recall.search_cards_index(repo, viewer=v_all, exclude_private=False, refresh=True)

    # 1. Corrupt sidecar JSON -> fail closed on all three index readers.
    sc_path = repo / ".cns-local" / "storage_scopes_default.json"
    sc_path.parent.mkdir(parents=True, exist_ok=True)
    orig_sc = sc_path.read_text(encoding="utf-8") if sc_path.exists() else None
    sc_path.write_text("{corrupt json", encoding="utf-8")
    try:
        sc_res = cns_recall.search_cards_index(repo, viewer=v_all, exclude_private=False, refresh=False)
        td_res = cns_recall.get_today_activity(repo, viewer=v_all, exclude_private=False, refresh=False)
        ep_res = cns_recall.list_epics_index(repo, viewer=v_all, exclude_private=False, refresh=False)
        assert sc_res["matches"] == [] and sc_res["indexed_cards"] == 0
        assert td_res["items"] == [] and td_res["indexed_cards"] == 0
        assert ep_res["epics"] == [] and ep_res["indexed_cards"] == 0
    finally:
        if orig_sc is not None:
            sc_path.write_text(orig_sc, encoding="utf-8")
        else:
            sc_path.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")

    # 2. Invalid storage mount config -> fail closed on all three index readers.
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    orig_cfg = cfg_path.read_text(encoding="utf-8")
    cfg_path.write_text("schema_version: 1\nstorage:\n  mounts: [not-a-valid: mount: {\n", encoding="utf-8")
    try:
        sc_res2 = cns_recall.search_cards_index(repo, viewer=v_all, exclude_private=False, refresh=False)
        td_res2 = cns_recall.get_today_activity(repo, viewer=v_all, exclude_private=False, refresh=False)
        ep_res2 = cns_recall.list_epics_index(repo, viewer=v_all, exclude_private=False, refresh=False)
        assert sc_res2["matches"] == [] and sc_res2["indexed_cards"] == 0
        assert td_res2["items"] == [] and td_res2["indexed_cards"] == 0
        assert ep_res2["epics"] == [] and ep_res2["indexed_cards"] == 0
    finally:
        cfg_path.write_text(orig_cfg, encoding="utf-8")


def test_p1_r20_1_card_index_live_mount_default_scope_floor_refresh_false(tmp_path: Path) -> None:
    """Adding a non-public mount default_scope after indexing MUST hide cards on refresh=False."""
    repo = _make_r12_b_repo(tmp_path)
    late_ep = repo / "specs" / "EPIC_009_LAT"
    _write_epic(late_ep, "EPIC_009_LAT", extra_meta={"visibility": "public"})
    _write_card(
        late_ep,
        "S1-LATE",
        "LateMountedCard",
        status="pending",
        body="LATE_MOUNT_SENTINEL_303",
        extra_meta={"visibility": "public"},
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_mnt = cns_storage.ViewerContext.create(visible={"public", "mount:late_vault"})

    # Initially indexed as public.
    pre = cns_recall.search_cards_index(repo, viewer=v_pub, refresh=True)
    assert "EPIC_009_LAT/S1-LATE" in {m["uid"] for m in pre["matches"]}

    # Add mount default_scope without refreshing card_index.
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["storage"]["mounts"]["late_vault"] = {
        "backend": "git_plain",
        "root": "specs/EPIC_009_LAT",
        "default_scope": "mount:late_vault",
    }
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    # Public viewer MUST NOT see EPIC_009_LAT on refresh=False.
    assert "EPIC_009_LAT/S1-LATE" not in {
        m["uid"] for m in cns_recall.search_cards_index(repo, viewer=v_pub, refresh=False)["matches"]
    }
    assert "EPIC_009_LAT/S1-LATE" not in {
        m["uid"] for m in cns_recall.get_today_activity(repo, viewer=v_pub, refresh=False)["items"]
    }
    assert "EPIC_009_LAT" not in {
        e["epic_id"] for e in cns_recall.list_epics_index(repo, viewer=v_pub, refresh=False)["epics"]
    }

    # Authorized mount:late_vault viewer sees it with narrowed scope_id.
    post_mnt = cns_recall.search_cards_index(repo, viewer=v_mnt, exclude_private=False, refresh=False)
    by_uid = {m["uid"]: m for m in post_mnt["matches"]}
    assert "EPIC_009_LAT/S1-LATE" in by_uid
    assert by_uid["EPIC_009_LAT/S1-LATE"]["scope_id"] == "mount:late_vault"
    assert by_uid["EPIC_009_LAT/S1-LATE"]["private"] is True


def test_p1_r20_1_narrowed_rows_do_not_starve_visible_limit(tmp_path: Path) -> None:
    """Narrowed top rows MUST NOT truncate away visible rows behind SQL LIMIT."""
    repo = _make_r12_b_repo(tmp_path)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    for cid, prio in (("S0-N1", "P0"), ("S0-N2", "P0"), ("S0-N3", "P0")):
        _write_card(
            pub_ep,
            cid,
            f"Narrowed{cid}",
            status="pending",
            body="STARVE_CHECK_BODY",
            extra_meta={"visibility": "public", "severity": prio},
        )
    _write_card(
        pub_ep,
        "S9-VIS",
        "VisibleSurvivor",
        status="pending",
        body="STARVE_CHECK_BODY",
        extra_meta={"visibility": "public", "severity": "P3"},
    )
    v_pub = cns_storage.ViewerContext.public_only()
    cns_recall.search_cards_index(repo, viewer=v_pub, refresh=True)

    _write_sidecar(
        repo,
        ".cns-local",
        {
            "specs/EPIC_001_PUB/_cns/work/S0-N1.md": "local_private",
            "specs/EPIC_001_PUB/_cns/work/S0-N2.md": "local_private",
            "specs/EPIC_001_PUB/_cns/work/S0-N3.md": "local_private",
        },
    )
    res = cns_recall.search_cards_index(
        repo,
        query="STARVE_CHECK_BODY",
        viewer=v_pub,
        limit=1,
        refresh=False,
    )
    assert [m["uid"] for m in res["matches"]] == ["EPIC_001_PUB/S9-VIS"]
    assert res["truncated"] is False
