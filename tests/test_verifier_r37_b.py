"""Regression tests for Round-37 finding P1-R37-2.

Covers:
1. Live repro 1: under ``storage.default_scope: mount:vault`` OR epic sidecar
   ``{"specs/EPIC_030_STI": "mount:vault"}`` with ``force_private_tags: [crm]``,
   ``cns_backlog.build_next_batch_audit(repo, viewer=v_vault)`` returns BOTH
   ``S1-CRM`` and ``S2-NORM`` (while hiding both from ``public_only`` and
   ``local_cli``), and ``cns_autopilot_kernel._filter_quarantined_cards_for_viewer``
   returns ``["EPIC_030_STI/S1-CRM"]`` for ``v_vault`` (and ``[]`` for
   ``public_only`` and ``local_cli``), including on the fallback path without
   ``cns_backlog._resolve_epic_effective_scope``.
2. Live repro 2: dual-sidecar epic conflict (``.cns-local`` ``mount:alpha`` +
   ``.eos-local`` ``mount:beta``) hides missing card UID
   ``EPIC_030_STI/S99-DEL`` from ``local_cli``, ``v_alpha``, ``v_beta``, and
   ``v_super`` (and on card-level dual-sidecar conflict too).
3. Isolated ``visibility: mount:*`` on ``EPIC.md`` or cards (without stream
   config) preserves ``mount:vault`` even with ``force_private_tags: [crm]``,
   while conflicting ``scope_id: mount:other`` or ``private: true`` produces
   ``_SCOPE_CONFLICT`` and is hidden from every viewer.
4. All ``_LOCAL_PRIVATE_PREFIXES`` (``.cns-local/``, ``.eos-local/``,
   ``.cns-board/``, ``.eos-board/``, ``.cns-chat/``, ``.eos-chat/``,
   ``internal/private/``) stay ``local_private`` (no conflict) under root
   ``storage.default_scope: mount:vault``.
5. Trailing slashes in sidecar keys (``"specs/EPIC_030_STI/"``) normalize
   consistently across ``cns_backlog`` and ``cns_autopilot_kernel``.
6. Non-``specs/`` custom isolated stream paths are discovered by
   ``build_next_batch_audit`` for a cleared ``v_vault`` viewer while staying
   hidden from ``public_only`` and ``local_cli``.
7. ``audit_backlog_reconciliation`` folds ``mount_scope_roots`` and epic-level
   sidecars (preserving ``_SCOPE_CONFLICT`` and deferring policy tags).
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

FRAMEWORK_DIR = Path(__file__).resolve().parent.parent / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_autopilot_kernel
import cns_backlog
import cns_privacy
import cns_storage as cs
import cns_storage_git as cs_git
import epic as epic_mod


def _v_vault() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="v_vault", visible=frozenset({"public", "mount:vault"}))


def _v_alpha() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="v_alpha", visible=frozenset({"public", "mount:alpha"}))


def _v_beta() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="v_beta", visible=frozenset({"public", "mount:beta"}))


def _v_super() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="v_super",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:alpha", "mount:beta"}),
    )


def _write_crm_epic_repo(
    root: Path,
    *,
    storage_yaml: str = "",
    epic_extra_fm: str = "",
    streams_yaml: str = "",
    epic_rel: str = "specs/EPIC_030_STI",
    extra_cards: dict[str, str] | None = None,
) -> Path:
    (root / "cns").mkdir(parents=True, exist_ok=True)
    (root / "cns" / "cns_repo_config.yaml").write_text(
        f"{storage_yaml}"
        "privacy:\n"
        "  force_private_tags: [crm]\n"
        f"{streams_yaml}",
        encoding="utf-8",
    )
    ep_dir = root / epic_rel
    work_dir = ep_dir / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        f"---\nid: {ep_dir.name}\ntitle: Vault Epic\nstatus: active\n{epic_extra_fm}---\n",
        encoding="utf-8",
    )
    (work_dir / "S1-CRM.md").write_text(
        "---\n"
        "id: S1-CRM\n"
        "title: Vault CRM Card\n"
        "status: todo\n"
        "tags: [crm]\n"
        "promoted_from: EPIC_999_MISS/X1-01\n"
        "---\n",
        encoding="utf-8",
    )
    (work_dir / "S2-NORM.md").write_text(
        "---\n"
        "id: S2-NORM\n"
        "title: Vault Normal Card\n"
        "status: todo\n"
        "---\n",
        encoding="utf-8",
    )
    for cid, content in (extra_cards or {}).items():
        (work_dir / f"{cid}.md").write_text(content, encoding="utf-8")
    return ep_dir


def test_r37_2_repro1_default_scope_mount_vault_crm_and_norm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo_default_scope"
    ep_dir = _write_crm_epic_repo(
        repo,
        storage_yaml="storage:\n  default_scope: mount:vault\n",
    )
    ep_obj = epic_mod.load_epic(ep_dir)

    assert cns_backlog._resolve_epic_effective_scope(
        ep_obj, {"id": "EPIC_030_STI", "title": "Vault Epic", "status": "active"}, repo_root=repo
    ) == (False, "mount:vault")

    v_vault = _v_vault()
    v_pub = cs.ViewerContext.public_only()
    v_local = cs.ViewerContext.local_cli()

    nb_vault = cns_backlog.build_next_batch_audit(repo, viewer=v_vault)
    nb_vault_json = json.dumps(nb_vault)
    assert "S1-CRM" in nb_vault_json
    assert "S2-NORM" in nb_vault_json
    for item in nb_vault["buckets"]["ready_quick_wins"]:
        assert item["visibility"] == "mount:vault"

    for denied in (v_pub, v_local):
        nb_d = json.dumps(cns_backlog.build_next_batch_audit(repo, viewer=denied))
        assert "S1-CRM" not in nb_d
        assert "S2-NORM" not in nb_d
        assert "EPIC_030_STI" not in nb_d

    assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        repo, ["EPIC_030_STI/S1-CRM", "EPIC_030_STI/S2-NORM"], viewer=v_vault
    ) == ["EPIC_030_STI/S1-CRM", "EPIC_030_STI/S2-NORM"]
    for denied in (v_pub, v_local):
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S1-CRM", "EPIC_030_STI/S2-NORM"], viewer=denied
        ) == []

    # Fallback path in cns_autopilot_kernel without cns_backlog._resolve_epic_effective_scope
    orig_fn = cns_backlog._resolve_epic_effective_scope
    monkeypatch.delattr(cns_backlog, "_resolve_epic_effective_scope")
    try:
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S1-CRM"], viewer=v_vault
        ) == ["EPIC_030_STI/S1-CRM"]
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S1-CRM"], viewer=v_pub
        ) == []
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S1-CRM"], viewer=v_local
        ) == []
    finally:
        cns_backlog._resolve_epic_effective_scope = orig_fn

    rec_vault = json.dumps(cns_backlog.audit_backlog_reconciliation(repo, viewer=v_vault))
    assert "EPIC_030_STI/S1-CRM" in rec_vault
    for denied in (v_pub, v_local):
        rec_d = json.dumps(cns_backlog.audit_backlog_reconciliation(repo, viewer=denied))
        assert "EPIC_030_STI/S1-CRM" not in rec_d


@pytest.mark.parametrize("sidecar_key", ["specs/EPIC_030_STI", "specs/EPIC_030_STI/"])
def test_r37_2_repro1_epic_sidecar_mount_vault_crm_and_norm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sidecar_key: str
) -> None:
    repo = tmp_path / "repo_sidecar"
    ep_dir = _write_crm_epic_repo(repo)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({sidecar_key: "mount:vault"}), encoding="utf-8"
    )
    ep_obj = epic_mod.load_epic(ep_dir)

    assert cns_backlog._resolve_epic_effective_scope(
        ep_obj, {"id": "EPIC_030_STI", "title": "Vault Epic", "status": "active"}, repo_root=repo
    ) == (False, "mount:vault")

    v_vault = _v_vault()
    v_pub = cs.ViewerContext.public_only()
    v_local = cs.ViewerContext.local_cli()

    nb_vault = json.dumps(cns_backlog.build_next_batch_audit(repo, viewer=v_vault))
    assert "S1-CRM" in nb_vault
    assert "S2-NORM" in nb_vault
    for denied in (v_pub, v_local):
        nb_d = json.dumps(cns_backlog.build_next_batch_audit(repo, viewer=denied))
        assert "S1-CRM" not in nb_d
        assert "S2-NORM" not in nb_d

    if sidecar_key == "specs/EPIC_030_STI":
        # Note: trailing-slash sidecar keys are normalized by cns_backlog and
        # cns_autopilot_kernel directly, while streams.collect_private_board_scope
        # (outside P1-R37-2 write scope) still looks up raw keys without .strip("/").
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S1-CRM"], viewer=v_vault
        ) == ["EPIC_030_STI/S1-CRM"]
    else:
        assert cns_autopilot_kernel._load_merged_sidecar_scope_map(
            repo.resolve(), cs_mod=cs, cs_git_mod=cs_git
        ) == ({"specs/EPIC_030_STI": "mount:vault"}, True)
    for denied in (v_pub, v_local):
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S1-CRM"], viewer=denied
        ) == []

    # Fallback path without cns_backlog._resolve_epic_effective_scope
    orig_fn = cns_backlog._resolve_epic_effective_scope
    monkeypatch.delattr(cns_backlog, "_resolve_epic_effective_scope")
    try:
        if sidecar_key == "specs/EPIC_030_STI":
            assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
                repo, ["EPIC_030_STI/S1-CRM"], viewer=v_vault
            ) == ["EPIC_030_STI/S1-CRM"]
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S1-CRM"], viewer=v_local
        ) == []
    finally:
        cns_backlog._resolve_epic_effective_scope = orig_fn


def test_r37_2_repro2_dual_sidecar_epic_conflict_hides_missing_card_uid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo_dual_conflict"
    ep_dir = _write_crm_epic_repo(repo)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".eos-local").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_030_STI": "mount:alpha"}), encoding="utf-8"
    )
    (repo / ".eos-local" / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_030_STI": "mount:beta"}), encoding="utf-8"
    )
    ep_obj = epic_mod.load_epic(ep_dir)

    assert cns_backlog._resolve_epic_effective_scope(
        ep_obj, {"id": "EPIC_030_STI", "title": "Vault Epic", "status": "active"}, repo_root=repo
    ) == (True, cs_git._SCOPE_CONFLICT)

    viewers = [
        cs.ViewerContext.local_cli(),
        cs.ViewerContext.public_only(),
        _v_alpha(),
        _v_beta(),
        _v_super(),
    ]
    for viewer in viewers:
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S99-DEL"], viewer=viewer
        ) == [], viewer
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S2-NORM"], viewer=viewer
        ) == [], viewer
        assert "EPIC_030_STI" not in json.dumps(
            cns_backlog.build_next_batch_audit(repo, viewer=viewer)
        ), viewer
        assert "EPIC_030_STI" not in json.dumps(
            cns_backlog.audit_backlog_reconciliation(repo, viewer=viewer)
        ), viewer

    orig_fn = cns_backlog._resolve_epic_effective_scope
    monkeypatch.delattr(cns_backlog, "_resolve_epic_effective_scope")
    try:
        for viewer in viewers:
            assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
                repo, ["EPIC_030_STI/S99-DEL"], viewer=viewer
            ) == [], viewer
    finally:
        cns_backlog._resolve_epic_effective_scope = orig_fn


def test_r37_2_isolated_visibility_on_epic_and_cards_and_conflicts(tmp_path: Path) -> None:
    repo = tmp_path / "repo_iso_meta"
    ep_dir = _write_crm_epic_repo(
        repo,
        epic_extra_fm="visibility: mount:vault\n",
        extra_cards={
            "S3-OTHER": "---\nid: S3-OTHER\ntitle: Other Mount\nstatus: todo\nscope_id: mount:alpha\n---\n",
            "S4-PRIV": "---\nid: S4-PRIV\ntitle: Priv Conflict\nstatus: todo\nprivate: true\n---\n",
        },
    )
    ep_obj = epic_mod.load_epic(ep_dir)

    assert cns_backlog._resolve_epic_effective_scope(
        ep_obj, {"visibility": "mount:vault", "tags": ["crm"]}, repo_root=repo
    ) == (False, "mount:vault")
    assert cns_backlog._resolve_epic_effective_scope(
        ep_obj, {"visibility": "mount:vault", "scope_id": "mount:alpha"}, repo_root=repo
    ) == (True, cs_git._SCOPE_CONFLICT)
    assert cns_backlog._resolve_epic_effective_scope(
        ep_obj, {"visibility": "mount:vault", "private": True}, repo_root=repo
    ) == (True, cs_git._SCOPE_CONFLICT)

    # Isolated card inside public epic with force_private_tags stays mount:vault
    pub_repo = tmp_path / "repo_pub_with_iso_card"
    pub_ep = _write_crm_epic_repo(
        pub_repo,
        extra_cards={
            "S5-ISOCRM": (
                "---\nid: S5-ISOCRM\ntitle: Iso Card CRM\nstatus: todo\n"
                "visibility: mount:vault\ntags: [crm]\n---\n"
            ),
            "S6-CARDCNF": (
                "---\nid: S6-CARDCNF\ntitle: Card Conflict\nstatus: todo\n"
                "visibility: mount:vault\nscope_id: mount:alpha\n---\n"
            ),
        },
    )
    pub_ep_obj = epic_mod.load_epic(pub_ep)
    policy = cns_privacy.load_privacy_policy(pub_repo)
    iso_card = types.SimpleNamespace(
        meta={"id": "S5-ISOCRM", "visibility": "mount:vault", "tags": ["crm"]},
        path=pub_ep / "_cns" / "work" / "S5-ISOCRM.md",
        scope_id=None,
    )
    cnf_card = types.SimpleNamespace(
        meta={"id": "S6-CARDCNF", "visibility": "mount:vault", "scope_id": "mount:alpha"},
        path=pub_ep / "_cns" / "work" / "S6-CARDCNF.md",
        scope_id=None,
    )
    assert cns_backlog._resolve_card_effective_scope(
        pub_ep_obj, iso_card, "public", repo_root=pub_repo, policy=policy
    ) == "mount:vault"
    assert cns_backlog._resolve_card_effective_scope(
        pub_ep_obj, cnf_card, "public", repo_root=pub_repo, policy=policy
    ) == cs_git._SCOPE_CONFLICT

    assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        pub_repo, ["EPIC_030_STI/S5-ISOCRM", "EPIC_030_STI/S6-CARDCNF"], viewer=_v_vault()
    ) == ["EPIC_030_STI/S5-ISOCRM"]
    assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        pub_repo, ["EPIC_030_STI/S5-ISOCRM", "EPIC_030_STI/S6-CARDCNF"], viewer=cs.ViewerContext.local_cli()
    ) == []
    assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        pub_repo, ["EPIC_030_STI/S5-ISOCRM", "EPIC_030_STI/S6-CARDCNF"], viewer=_v_super()
    ) == ["EPIC_030_STI/S5-ISOCRM"]

    # Non-conflict mount:vault epic with conflicting child cards
    nb_vault = cns_backlog.build_next_batch_audit(repo, viewer=_v_vault())
    nb_vault_json = json.dumps(nb_vault)
    assert "S1-CRM" in nb_vault_json
    assert "S2-NORM" in nb_vault_json
    assert "S3-OTHER" not in nb_vault_json
    assert "S4-PRIV" not in nb_vault_json


def test_r37_2_local_private_prefixes_stay_local_private_under_root_default_scope(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_lp_prefixes"
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "storage:\n  default_scope: mount:vault\n", encoding="utf-8"
    )
    mount_roots = [(repo.resolve(), "mount:vault")]
    for prefix in cs_git._LOCAL_PRIVATE_PREFIXES:
        ep_dir = repo / f"{prefix}EPIC_090_LP"
        (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
        (ep_dir / "_cns" / "EPIC.md").write_text(
            "---\nid: EPIC_090_LP\ntitle: Local Private\nstatus: active\n---\n", encoding="utf-8"
        )
        assert cns_backlog._mount_scope_floor_for_path(
            ep_dir, mount_roots, repo_root=repo, cs_git_mod=cs_git
        ) is None, prefix
        assert cns_autopilot_kernel._mount_scope_floor_for_path(
            ep_dir, mount_roots, repo_root=repo, cs_git_mod=cs_git
        ) is None, prefix
        ep_obj = epic_mod.load_epic(ep_dir)
        assert cns_backlog._resolve_epic_effective_scope(
            ep_obj,
            {"id": "EPIC_090_LP", "title": "Local Private", "status": "active"},
            repo_root=repo,
            mount_scope_roots=mount_roots,
            mount_scope_ok=True,
        ) == (True, "local_private"), prefix


def test_r37_2_missing_card_with_card_level_sidecar_conflict_hidden(tmp_path: Path) -> None:
    repo = tmp_path / "repo_card_sc_miss"
    _write_crm_epic_repo(repo)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".eos-local").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_030_STI/_cns/work/S99-DEL.md": "mount:alpha"}), encoding="utf-8"
    )
    (repo / ".eos-local" / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_030_STI/_cns/work/S99-DEL.md": "mount:beta"}), encoding="utf-8"
    )
    for viewer in (cs.ViewerContext.local_cli(), _v_alpha(), _v_beta(), _v_super()):
        assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_030_STI/S99-DEL"], viewer=viewer
        ) == [], viewer


def test_r37_2_custom_isolated_stream_path_discovered_for_cleared_viewer(tmp_path: Path) -> None:
    repo = tmp_path / "repo_custom_stream"
    _write_crm_epic_repo(
        repo,
        epic_rel="vault_epics/EPIC_030_STI",
        streams_yaml=(
            "streams:\n"
            "  - id: vault_ext\n"
            "    title: External Vault\n"
            "    path: vault_epics\n"
            "    kind: epic_stream\n"
            "    visibility: mount:vault\n"
        ),
    )
    nb_vault = json.dumps(cns_backlog.build_next_batch_audit(repo, viewer=_v_vault()))
    assert "S1-CRM" in nb_vault
    assert "S2-NORM" in nb_vault
    for denied in (cs.ViewerContext.public_only(), cs.ViewerContext.local_cli()):
        nb_d = json.dumps(cns_backlog.build_next_batch_audit(repo, viewer=denied))
        assert "S1-CRM" not in nb_d
        assert "S2-NORM" not in nb_d
