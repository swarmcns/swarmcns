"""Regression tests for Verifier Round-31 finding P1-R31-1."""
from __future__ import annotations

import sys
from pathlib import Path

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


def _write_storage_cfg(repo: Path, storage_cfg: dict) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    cfg["storage"] = storage_cfg
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def test_p1_r31_1_clamp_many_scopes_or_none() -> None:
    """_clamp_many_scopes_or_none returns None when empty and _SCOPE_CONFLICT on conflicts."""
    assert cns_recall._clamp_many_scopes_or_none() is None
    assert cns_recall._clamp_many_scopes_or_none(None, "") is None
    assert cns_recall._clamp_many_scopes_or_none("public", None) == "public"
    assert cns_recall._clamp_many_scopes_or_none("public", "mount:vault") == "mount:vault"
    assert cns_recall._clamp_many_scopes_or_none("repo_private", "mount:vault") == "mount:vault"
    assert cns_recall._clamp_many_scopes_or_none("mount:vault", "public") == "mount:vault"
    assert cns_recall._clamp_many_scopes_or_none("mount:vault", "mount:vault") == "mount:vault"
    assert cns_recall._clamp_many_scopes_or_none("public", "repo_private", "local_private") == "local_private"
    assert cns_recall._clamp_many_scopes_or_none("mount:vault", "mount:other") == cns_recall._SCOPE_CONFLICT
    assert cns_recall._clamp_many_scopes_or_none("local_private", "mount:vault") == cns_recall._SCOPE_CONFLICT
    assert cns_recall._clamp_many_scopes_or_none("mount:vault", "local_private") == cns_recall._SCOPE_CONFLICT
    assert cns_recall._clamp_many_scopes_or_none("mount:bad!!") == cns_recall._SCOPE_CONFLICT
    assert cns_recall._clamp_many_scopes_or_none(cns_recall._SCOPE_CONFLICT, "public") == cns_recall._SCOPE_CONFLICT


def test_p1_r31_1_repro1_posix_submount_conflict_no_local_private_cross_route(tmp_path: Path) -> None:
    """Repro 1: POSIX sub-mount default_scope: mount:other containing scope_id: mount:vault card/epic."""
    repo = _make_r12_b_repo(tmp_path / "repro1")
    # Configure POSIX sub-mount at specs/EPIC_006_MNT with default_scope: mount:other
    # (so repo_scope_floor is None), while EPIC_006_MNT/S1-MNT declares scope_id: mount:vault.
    _write_storage_cfg(
        repo,
        {
            "default_backend": "git_plain",
            "mounts": {
                "sub_other": {
                    "backend": "git_plain",
                    "root": "specs/EPIC_006_MNT",
                    "default_scope": "mount:other",
                }
            },
        },
    )
    # Also add a sibling epic whose EPIC.md itself has NO conflict, while its card conflicts,
    # plus a DECISIONS.md entry and a standalone spec doc with conflicting mount:vault scope.
    mnt2_ep = repo / "specs" / "EPIC_007_SUB"
    _write_epic(mnt2_ep, "EPIC_007_SUB", extra_meta={"visibility": "public"})
    _write_card(
        mnt2_ep,
        "S1-SUB-CONF",
        "ConflictingSubCard",
        status="pending",
        body="SUB_CONF_SECRET",
        extra_meta={"scope_id": "mount:vault"},
    )
    _write_card(
        mnt2_ep,
        "S2-SUB-OK",
        "CompatibleSubCard",
        status="pending",
        body="SUB_OK_TOKEN",
        extra_meta={"visibility": "public"},
    )
    (mnt2_ep / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n"
        "## D-20261219-01 — Conflicting decision\n"
        "- **Status:** active\n"
        "- **scope_id:** mount:vault\n"
        "- **Rationale:** SUB_DEC_SECRET\n",
        encoding="utf-8",
    )
    (mnt2_ep / "NOTES.md").write_text(
        "---\nscope_id: mount:vault\n---\nSUB_MD_SECRET\n",
        encoding="utf-8",
    )
    # Update config to mount both epics with default_scope: mount:other
    _write_storage_cfg(
        repo,
        {
            "default_backend": "git_plain",
            "mounts": {
                "sub_other": {
                    "backend": "git_plain",
                    "root": "specs/EPIC_006_MNT",
                    "default_scope": "mount:other",
                },
                "sub_other2": {
                    "backend": "git_plain",
                    "root": "specs/EPIC_007_SUB",
                    "default_scope": "mount:other",
                },
            },
        },
    )

    v_cli = cns_storage.ViewerContext.local_cli()
    v_all = cns_storage.ViewerContext.create(
        "all",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )
    v_other = cns_storage.ViewerContext.create("other", visible=frozenset({"public", "mount:other"}))

    for secret in ("MNT_SECRET", "SUB_CONF_SECRET", "SUB_DEC_SECRET", "SUB_MD_SECRET"):
        res_cli = cns_recall.query_recall(
            repo, secret, viewer=v_cli, exclude_private=False, refresh=True
        )
        assert not res_cli.get("anchors"), f"{secret} leaked to local_cli via query_recall: {res_cli}"
        res_all = cns_recall.query_recall(
            repo, secret, viewer=v_all, exclude_private=False, refresh=False
        )
        assert not res_all.get("anchors"), f"{secret} leaked to v_all via query_recall: {res_all}"

    # Compatible public card inside mount:other is clamped to mount:other (visible to v_other, hidden from v_cli)
    ok_cli = cns_recall.query_recall(repo, "SUB_OK_TOKEN", viewer=v_cli, exclude_private=False, refresh=False)
    assert not ok_cli.get("anchors")
    ok_other = cns_recall.query_recall(repo, "SUB_OK_TOKEN", viewer=v_other, exclude_private=False, refresh=False)
    assert ok_other.get("anchors")
    assert all(a.get("scope_id") == "mount:other" for a in ok_other["anchors"])

    for q in ("MNT_SECRET", "SUB_CONF_SECRET"):
        sr_cli = cns_recall.search_cards_index(repo, query=q, viewer=v_cli, refresh=True)
        assert not sr_cli.get("matches"), f"{q} leaked via search_cards_index to local_cli: {sr_cli}"
        sr_all = cns_recall.search_cards_index(repo, query=q, viewer=v_all, refresh=False)
        assert not sr_all.get("matches"), f"{q} leaked via search_cards_index to v_all: {sr_all}"

    act_cli = cns_recall.get_today_activity(repo, since="2020-01-01", viewer=v_cli, refresh=True)
    act_uids_cli = {item["uid"] for item in act_cli.get("items", [])}
    assert "EPIC_006_MNT/S1-MNT" not in act_uids_cli
    assert "EPIC_007_SUB/S1-SUB-CONF" not in act_uids_cli

    ep_cli = cns_recall.list_epics_index(repo, viewer=v_cli, refresh=True)
    ep_ids_cli = {e["epic_id"] for e in ep_cli.get("epics", [])}
    assert "EPIC_006_MNT" not in ep_ids_cli
    assert "EPIC_007_SUB" not in ep_ids_cli


def test_p1_r31_1_repro2a_repo_default_scope_mount_vault_blocks_local_private(tmp_path: Path) -> None:
    """Repro 2A: storage.default_scope: mount:vault must NOT leak local_private cards/epics to local_cli."""
    repo_c = _make_r12_b_repo(tmp_path / "repro2a")
    _write_storage_cfg(
        repo_c,
        {
            "default_backend": "git_plain",
            "default_scope": "mount:vault",
        },
    )

    v_cli = cns_storage.ViewerContext.local_cli()
    v_mnt = cns_storage.ViewerContext.create("mnt", visible=frozenset({"public", "mount:vault"}))
    v_all = cns_storage.ViewerContext.create(
        "all",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )

    # Under Round-36 P1-R36-4, root storage.default_scope: mount:vault does NOT apply to _LOCAL_PRIVATE_PREFIXES
    # (`.cns-local/streams/EPIC_003_LPE`), which stays local_private for local_cli, whereas non-local-private
    # `EPIC_001_PUB/S2-SIDECAR-LP` and `EPIC_006_MNT/S1-MNT` collide with mount:vault and remain blocked for ALL viewers.
    sr_cli = cns_recall.search_cards_index(repo_c, viewer=v_cli, refresh=True)
    cli_uids = {m["uid"] for m in sr_cli.get("matches", [])}
    assert "EPIC_001_PUB/S2-SIDECAR-LP" not in cli_uids
    assert "EPIC_001_PUB/S1-PUB" not in cli_uids
    assert "EPIC_006_MNT/S1-MNT" not in cli_uids
    assert "EPIC_003_LPE/S1-LPE" in cli_uids

    act_cli = cns_recall.get_today_activity(repo_c, since="2020-01-01", viewer=v_cli, refresh=True)
    act_cli_uids = {item["uid"] for item in act_cli.get("items", [])}
    assert "EPIC_001_PUB/S2-SIDECAR-LP" not in act_cli_uids
    assert "EPIC_006_MNT/S1-MNT" not in act_cli_uids

    ep_cli = cns_recall.list_epics_index(repo_c, viewer=v_cli, refresh=True)
    ep_cli_ids = {e["epic_id"] for e in ep_cli.get("epics", [])}
    assert "EPIC_001_PUB" not in ep_cli_ids
    assert "EPIC_006_MNT" not in ep_cli_ids
    assert "EPIC_003_LPE" in ep_cli_ids

    # Even v_all must not see incomparable non-local-private local_private sidecar cards under mount:vault floor.
    sr_all = cns_recall.search_cards_index(repo_c, viewer=v_all, refresh=False)
    all_uids = {m["uid"] for m in sr_all.get("matches", [])}
    assert "EPIC_001_PUB/S2-SIDECAR-LP" not in all_uids
    assert "EPIC_003_LPE/S1-LPE" in all_uids
    # Public card EPIC_001_PUB/S1-PUB is clamped up to mount:vault and visible to v_mnt.
    sr_mnt = cns_recall.search_cards_index(repo_c, viewer=v_mnt, refresh=False)
    mnt_uids = {m["uid"]: m["scope_id"] for m in sr_mnt.get("matches", [])}
    assert mnt_uids.get("EPIC_001_PUB/S1-PUB") == "mount:vault"


def test_p1_r31_1_repro2b_refresh_false_live_guard_blocks_mount_conflict(tmp_path: Path) -> None:
    """Repro 2B: refresh=False live guard must skip mount:vault card after switching default_scope to mount:other."""
    repo = _make_r12_b_repo(tmp_path / "repro2b")
    cns_recall.refresh_card_index(repo)

    # Switch storage.default_scope to mount:other WITHOUT refreshing the index.
    _write_storage_cfg(
        repo,
        {
            "default_backend": "git_plain",
            "default_scope": "mount:other",
        },
    )

    v_vault = cns_storage.ViewerContext.create(
        "vault_only",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )
    sr = cns_recall.search_cards_index(repo, query="MNT_SECRET", viewer=v_vault, refresh=False)
    assert sr.get("matches") == [], f"mount:vault card leaked as local_private under mount:other floor: {sr['matches']}"

    act = cns_recall.get_today_activity(repo, since="2020-01-01", viewer=v_vault, refresh=False)
    act_uids = {item["uid"] for item in act.get("items", [])}
    assert "EPIC_006_MNT/S1-MNT" not in act_uids
    assert "EPIC_001_PUB/S2-SIDECAR-LP" not in act_uids

    ep = cns_recall.list_epics_index(repo, viewer=v_vault, refresh=False)
    ep_ids = {e["epic_id"] for e in ep.get("epics", [])}
    assert "EPIC_006_MNT" not in ep_ids

    # Direct resolver unit check
    live_smap, _live_sok, live_reg, live_mounts_ok, has_non_pub = cns_recall._load_live_card_index_scope_guards(repo)
    assert live_mounts_ok is True
    assert has_non_pub is True
    ep_fn, card_fn = cns_recall._make_live_index_scope_resolvers(repo, live_smap, live_reg, has_non_pub)
    assert ep_fn("specs/EPIC_006_MNT", "mount:vault") is None
    assert card_fn("specs/EPIC_006_MNT/_cns/work/S1-MNT.md", "specs/EPIC_006_MNT", "mount:vault") is None
    assert card_fn("specs/EPIC_001_PUB/_cns/work/S1-PUB.md", "specs/EPIC_001_PUB", "public") == "mount:other"
    assert cns_recall._mount_default_scope_for_path(live_reg, repo / "specs" / "EPIC_006_MNT") == "mount:other"

    # Also test sub-mount conflicting with repo_floor inside _mount_default_scope_for_path
    _write_storage_cfg(
        repo,
        {
            "default_backend": "git_plain",
            "default_scope": "mount:other",
            "mounts": {
                "vault": {
                    "backend": "git_plain",
                    "root": "specs/EPIC_006_MNT",
                    "default_scope": "mount:vault",
                }
            },
        },
    )
    _s2, _ok2, reg2, mok2, np2 = cns_recall._load_live_card_index_scope_guards(repo)
    assert mok2 is True and np2 is True
    assert cns_recall._mount_default_scope_for_path(reg2, repo / "specs" / "EPIC_006_MNT") == cns_recall._SCOPE_CONFLICT
    ep_fn2, card_fn2 = cns_recall._make_live_index_scope_resolvers(repo, _s2, reg2, np2)
    assert ep_fn2("specs/EPIC_006_MNT", "public") is None
    assert card_fn2("specs/EPIC_006_MNT/_cns/work/S1-MNT.md", "specs/EPIC_006_MNT", "public") is None
