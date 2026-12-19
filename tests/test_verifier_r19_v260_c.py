"""Regression tests for Verifier Round-19 finding P1-R19-3.

Covers:
1. Mount-only ``EPIC_006_MNT`` (``storage.mounts.vault.default_scope: mount:vault``,
   no frontmatter ``scope_id`` on ``EPIC.md`` or cards):
   - ``cns_mcp._epic_scope_info``, ``cns_mcp`` ``cns_autopilot_status`` and
     ``cns_skills_status`` hide epic-anchored and card-anchored ``is_private=True``
     records from ``public`` and ``public,repo_private,local_private`` while
     exposing them to ``public,mount:vault``.
   - ``cns_site._resolve_epic_stream_scope``, ``cns_site._collect_autopilot_scope_index``,
     ``GET /api/autopilot/status``, and ``cns_site._filter_quarantined_cards_for_viewer``
     do the same.
   - Implicit unconfigured default mount ``repo_private`` is NOT folded into
     public epics (``EPIC_001_PUB`` stays ``public``).
2. ``cns_mcp._sidecar_scope_for_epic`` matches ``<ep_rel>/EPIC.md`` (and
   ``EPIC.md`` for repo-root epics).
3. ``cns_mcp._resolve_locked_card_scope`` routes through ``StoreRegistry.for_repo``
   for external ``companion_git`` mounts and non-POSIX ``sqlite_local`` mounts
   (including cross-mount frontmatter meet -> ``local_private`` and failing closed
   on unmounted external paths).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_autopilot_kernel  # noqa: E402
import cns_mcp  # noqa: E402
import cns_site  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic as epic_mod  # noqa: E402
from test_verifier_r12_v260_b import _call_tool, _make_r12_b_repo  # noqa: E402
from test_verifier_r9_v260_a import _init_git_repo, _invoke_site, _write_card, _write_epic  # noqa: E402


def _viewer(scopes: list[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id="test", visible=frozenset(scopes))


def _update_cfg(repo: Path, mutator: Any) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    mutator(cfg)
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def test_p1_r19_3_mount_only_epic_mcp_and_site_autopilot_status(tmp_path: Path) -> None:
    """Mount-only EPIC_006_MNT (no frontmatter scope_id) isolates records to mount:vault."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    # Strip frontmatter scope_id so scope comes ONLY from storage.mounts.vault.default_scope.
    _write_epic(mnt_ep, "EPIC_006_MNT")
    _write_card(mnt_ep, "S1-MNT", "VaultMountOnlyCard", status="pending", body="MNT_ONLY_CARD_SECRET")

    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    ledger.record_outcome(
        "win",
        epic_id="EPIC_006_MNT",
        reason="MNT_ONLY_EPIC_LEDGER_991",
        is_private=True,
    )
    ledger.record_outcome(
        "win",
        epic_id="EPIC_006_MNT",
        card_uid="EPIC_006_MNT/S1-MNT",
        card_id="S1-MNT",
        reason="MNT_ONLY_CARD_LEDGER_992",
        is_private=True,
    )
    obs_ep = cns_skills.record_observation(
        repo,
        "MNT_ONLY_EPIC_SKILL_993",
        name="mnt-only-ep-skill",
        epic_id="EPIC_006_MNT",
        is_private=True,
    )
    cns_skills.admit_skill(
        repo,
        obs_ep["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )
    obs_cd = cns_skills.record_observation(
        repo,
        "MNT_ONLY_CARD_SKILL_994",
        name="mnt-only-card-skill",
        epic_id="EPIC_006_MNT",
        source_card_uid="EPIC_006_MNT/S1-MNT",
        is_private=True,
    )
    cns_skills.admit_skill(
        repo,
        obs_cd["observation_id"],
        verify_receipt_ok=True,
        bakeoff_delta=1.0,
        human_approved=True,
        admitted_by="owner",
    )

    sentinels = (
        "MNT_ONLY_EPIC_LEDGER_991",
        "MNT_ONLY_CARD_LEDGER_992",
        "MNT_ONLY_EPIC_SKILL_993",
        "MNT_ONLY_CARD_SKILL_994",
    )

    # Direct scope helper assertions.
    assert cns_mcp._epic_scope_info(repo, mnt_ep) == (True, "mount:vault")
    assert cns_site._resolve_epic_stream_scope(repo, mnt_ep, {}) == (False, "mount:vault")

    # Implicit unconfigured default mount repo_private must NOT leak onto public epics.
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    assert cns_mcp._epic_scope_info(repo, pub_ep) == (False, "public")
    assert cns_site._resolve_epic_stream_scope(repo, pub_ep, {"visibility": "public"}) == (False, "public")

    # MCP checks: denied for public & public+repo_private+local_private; visible for public+mount:vault.
    for denied in (["public"], ["public", "repo_private", "local_private"]):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=denied)
        for tool in ("cns_autopilot_status", "cns_skills_status"):
            is_err, pay = _call_tool(srv, tool, {"exclude_private": False})
            assert not is_err, pay
            blob = json.dumps(pay)
            for s in sentinels:
                assert s not in blob, (denied, tool, s)

    srv_v = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"])
    is_err_ap, pay_ap = _call_tool(srv_v, "cns_autopilot_status", {"exclude_private": False})
    assert not is_err_ap, pay_ap
    ap_blob = json.dumps(pay_ap)
    for s in ("MNT_ONLY_EPIC_LEDGER_991", "MNT_ONLY_CARD_LEDGER_992"):
        assert s in ap_blob, ("cns_autopilot_status", s)

    is_err_sk, pay_sk = _call_tool(srv_v, "cns_skills_status", {"exclude_private": False})
    assert not is_err_sk, pay_sk
    sk_blob = json.dumps(pay_sk)
    for s in ("MNT_ONLY_EPIC_SKILL_993", "MNT_ONLY_CARD_SKILL_994"):
        assert s in sk_blob, ("cns_skills_status", s)

    # Site HTTP GET /api/autopilot/status checks.
    site_srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=_viewer(["public", "repo_private", "local_private", "mount:vault"]),
    )
    try:
        for hdr in ("public", "public,repo_private,local_private"):
            st, _, body = _invoke_site(
                site_srv,
                "GET",
                "/api/autopilot/status",
                headers={"X-CNS-Scopes": hdr},
            )
            assert st == 200
            raw = body.decode("utf-8")
            for s in sentinels:
                assert s not in raw, (hdr, s)

        st_v, _, body_v = _invoke_site(
            site_srv,
            "GET",
            "/api/autopilot/status",
            headers={"X-CNS-Scopes": "public,mount:vault"},
        )
        assert st_v == 200
        raw_v = body_v.decode("utf-8")
        for s in sentinels:
            assert s in raw_v, ("public,mount:vault", s)
    finally:
        site_srv.server_close()

    # _filter_quarantined_cards_for_viewer must also honor mount-only default_scope.
    q_uids = ["EPIC_006_MNT/S1-MNT", "EPIC_001_PUB/S1-PUB"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, q_uids, viewer=_viewer(["public"]), epic_mod=epic_mod
    ) == ["EPIC_001_PUB/S1-PUB"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, q_uids, viewer=_viewer(["public", "repo_private", "local_private"]), epic_mod=epic_mod
    ) == ["EPIC_001_PUB/S1-PUB"]
    assert cns_site._filter_quarantined_cards_for_viewer(
        repo, q_uids, viewer=_viewer(["public", "mount:vault"]), epic_mod=epic_mod
    ) == ["EPIC_006_MNT/S1-MNT", "EPIC_001_PUB/S1-PUB"]


def test_p1_r19_3_mcp_bare_epic_md_sidecar_scope(tmp_path: Path) -> None:
    """cns_mcp._sidecar_scope_for_epic honors <ep_rel>/EPIC.md and root EPIC.md."""
    repo = _make_r12_b_repo(tmp_path)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    sc_path = repo / ".cns-local" / "storage_scopes_default.json"
    sc_path.parent.mkdir(parents=True, exist_ok=True)
    sc_path.write_text(json.dumps({"specs/EPIC_001_PUB/EPIC.md": "local_private"}), encoding="utf-8")

    assert cns_mcp._sidecar_scope_for_epic(
        repo, pub_ep, {"specs/EPIC_001_PUB/EPIC.md": "local_private"}
    ) == "local_private"
    assert cns_mcp._sidecar_scope_for_epic(repo, repo, {"EPIC.md": "local_private"}) == "local_private"

    assert cns_mcp._epic_scope_info(repo, pub_ep) == (True, "local_private")
    oos_eps, _, _, _ = cns_mcp._collect_out_of_scope_for_viewer(repo, _viewer(["public"]))
    assert "EPIC_001_PUB" in oos_eps


def test_p1_r19_3_resolve_locked_card_scope_external_companion_and_sqlite_mounts(tmp_path: Path) -> None:
    """_resolve_locked_card_scope resolves external companion_git and sqlite_local mounts via StoreRegistry."""
    repo = _make_r12_b_repo(tmp_path)
    ext_cmp = tmp_path / "external_companion_mount"
    ext_cmp.mkdir(parents=True, exist_ok=True)
    _init_git_repo(ext_cmp)
    sql_dir = tmp_path / "external_sqlite_mount"
    sql_dir.mkdir(parents=True, exist_ok=True)

    def _add_mounts(cfg: dict[str, Any]) -> None:
        mounts = cfg.setdefault("storage", {}).setdefault("mounts", {})
        mounts["cmp"] = {
            "backend": "companion_git",
            "path": str(ext_cmp),
            "default_scope": "mount:cmp",
        }
        mounts["sqlm"] = {
            "backend": "sqlite_local",
            "db_dir": str(sql_dir),
            "default_scope": "mount:sqlm",
        }
        mounts["vault_b"] = {
            "backend": "git_plain",
            "root": "specs/EPIC_007_MNB",
            "default_scope": "mount:vault_b",
        }

    _update_cfg(repo, _add_mounts)

    # 1. External companion_git mount card (both with card.ref and with card.path only).
    cmp_store = cns_storage_companion_git.CompanionGitStore(
        ext_cmp, mount_id="cmp", primary_repo_root=repo, default_scope="mount:cmp"
    )
    cmp_rel = "specs/EPIC_008_CMP/_cns/work/S1-CMP.md"
    cmp_ref = cns_storage.ObjRef(backend="companion_git", mount="cmp", logical_key=cmp_rel)
    cmp_store.write_cas(
        cmp_ref,
        "---\nid: S1-CMP\nscope_id: mount:cmp\n---\n\nCMP_SECRET\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:cmp",
    )
    cmp_path = ext_cmp / cmp_rel
    ep_dummy = SimpleNamespace(name="EPIC_008_CMP", root=ext_cmp / "specs" / "EPIC_008_CMP")
    card_cmp_ref = SimpleNamespace(
        path=cmp_path,
        ref=cmp_ref,
        error="Locked (scope=mount:cmp)",
        scope_id="mount:cmp",
        meta={},
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep_dummy, "S1-CMP", card_cmp_ref, "mount:cmp", {}, True
    ) == ("mount:cmp", True)

    card_cmp_path_only = SimpleNamespace(
        path=cmp_path,
        ref=None,
        error="Locked (scope=mount:cmp)",
        scope_id="mount:cmp",
        meta={},
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep_dummy, "S1-CMP", card_cmp_path_only, "mount:cmp", {}, True
    ) == ("mount:cmp", True)

    # Round-34 fail-closed: external companion_git card conflict (sidecar mount:cmp + frontmatter mount:vault_b -> _SCOPE_CONFLICT).
    cmp_meet_rel = "specs/EPIC_008_CMP/_cns/work/S2-MEET.md"
    cmp_meet_ref = cns_storage.ObjRef(backend="companion_git", mount="cmp", logical_key=cmp_meet_rel)
    cmp_store.write_cas(
        cmp_meet_ref,
        "---\nid: S2-MEET\nscope_id: mount:vault_b\n---\n\nCMP_MEET_SECRET\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:cmp",
    )
    card_cmp_meet = SimpleNamespace(
        path=ext_cmp / cmp_meet_rel,
        ref=cmp_meet_ref,
        error="Locked (scope=mount:cmp)",
        scope_id="mount:cmp",
        meta={},
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep_dummy, "S2-MEET", card_cmp_meet, "mount:cmp", {}, True
    ) == (cns_mcp._SCOPE_CONFLICT, True)

    # Unmounted external file MUST still fail closed to (local_private, False).
    unmounted_file = tmp_path / "unmounted.md"
    unmounted_file.write_text("---\nid: S9-UNM\nscope_id: mount:cmp\n---\n", encoding="utf-8")
    card_unmounted = SimpleNamespace(
        path=unmounted_file,
        ref=None,
        error="Locked (scope=mount:cmp)",
        scope_id="mount:cmp",
        meta={},
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep_dummy, "S9-UNM", card_unmounted, "mount:cmp", {}, True
    ) == ("local_private", False)

    # 2. Non-POSIX sqlite_local mount card (path=None and synthetic non-existent path).
    sql_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="sqlm", repo_root=repo, db_dir=sql_dir, default_scope="mount:sqlm"
    )
    try:
        sql_rel = "specs/EPIC_009_SQL/_cns/work/S1-SQL.md"
        sql_ref = cns_storage.ObjRef(backend="sqlite_local", mount="sqlm", logical_key=sql_rel)
        sql_store.write_cas(
            sql_ref,
            "---\nid: S1-SQL\nscope_id: mount:sqlm\n---\n\nSQL_SECRET\n",
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id="mount:sqlm",
        )
        sql_meet_rel = "specs/EPIC_009_SQL/_cns/work/S2-SQL-MEET.md"
        sql_meet_ref = cns_storage.ObjRef(backend="sqlite_local", mount="sqlm", logical_key=sql_meet_rel)
        sql_store.write_cas(
            sql_meet_ref,
            "---\nid: S2-SQL-MEET\nscope_id: mount:vault_b\n---\n\nSQL_MEET_SECRET\n",
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id="mount:sqlm",
        )
    finally:
        sql_store.close()

    ep_sql = SimpleNamespace(name="EPIC_009_SQL", root=repo / "specs" / "EPIC_009_SQL")
    card_sql_none_path = SimpleNamespace(
        path=None,
        ref=sql_ref,
        error="Locked (scope=mount:sqlm)",
        scope_id="mount:sqlm",
        meta={},
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep_sql, "S1-SQL", card_sql_none_path, "mount:sqlm", {}, True
    ) == ("mount:sqlm", True)

    card_sql_synth_path = SimpleNamespace(
        path=repo / sql_rel,
        ref=sql_ref,
        error="Locked (scope=mount:sqlm)",
        scope_id="mount:sqlm",
        meta={},
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep_sql, "S1-SQL", card_sql_synth_path, "mount:sqlm", {}, True
    ) == ("mount:sqlm", True)

    card_sql_meet = SimpleNamespace(
        path=None,
        ref=sql_meet_ref,
        error="Locked (scope=mount:sqlm)",
        scope_id="mount:sqlm",
        meta={},
    )
    assert cns_mcp._resolve_locked_card_scope(
        repo, ep_sql, "S2-SQL-MEET", card_sql_meet, "mount:sqlm", {}, True
    ) == (cns_mcp._SCOPE_CONFLICT, True)
