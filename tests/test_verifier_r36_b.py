"""Regression tests for Round-36 finding P1-R36-3.

Covers:
1. ``streams.collect_repo_snapshot`` preserves ``visibility: mount:vault`` streams
   (and EPIC/DECISION visibility) instead of collapsing them to ``local_private``
   and leaking stream metadata to ``local_cli``. Conflicting stream boundaries
   (``private: true`` or ``scope_id: mount:other``) resolve to ``_SCOPE_CONFLICT``
   and are hidden from every viewer.
2. Root ``storage.default_scope: mount:vault`` skips ``_is_local_private_rel``
   paths (``.cns-local/*``, ``internal/private/*``) in ``streams`` so local-private
   epics do not collide into ``_SCOPE_CONFLICT``.
3. Policy-only ``force_private_tags`` (``tags: [crm]``) narrows ONLY when effective
   scope is still in ``(public, repo_private)``, keeping ``S1-CRM`` inside
   ``mount:vault`` readable for cleared ``v_vault`` viewers across ``streams``
   (snapshot, private-board scope, stale-evidence scan),
   ``cns_autopilot_kernel._filter_quarantined_cards_for_viewer``, and
   ``cns_backlog`` (``_resolve_card_effective_scope``,
   ``audit_backlog_reconciliation``, ``build_next_batch_audit``), while explicit
   conflicts (``private: true`` / ``scope_id: mount:other`` / conflicting sidecar)
   still collide into ``_SCOPE_CONFLICT``.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

FRAMEWORK_DIR = Path(__file__).resolve().parent.parent / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_autopilot_kernel
import cns_backlog
import cns_privacy
import cns_storage as cs
import cns_storage_git as cs_git
import epic as epic_mod
import streams


def _write_vault_stream_repo(root: Path, *, extra_stream_yaml: str = "") -> None:
    (root / "cns").mkdir(parents=True, exist_ok=True)
    (root / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n"
        "  force_private_tags: [crm]\n"
        "streams:\n"
        "  - id: vault_stream\n"
        "    title: Secret Vault Stream\n"
        "    path: specs/EPIC_030_STI\n"
        "    kind: epic_stream\n"
        "    visibility: mount:vault\n"
        f"{extra_stream_yaml}",
        encoding="utf-8",
    )
    ep_dir = root / "specs" / "EPIC_030_STI" / "_cns"
    work_dir = ep_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "EPIC.md").write_text(
        "---\ntitle: Vault Epic\nstatus: active\nvisibility: mount:vault\n---\n",
        encoding="utf-8",
    )
    (ep_dir / "DECISIONS.md").write_text(
        "## D-20261219-01 — Vault Decision\n"
        "- **Date/Time (ET):** 2026-12-19 10:00 AM ET\n"
        "- **By:** architect\n"
        "- **Visibility:** mount:vault\n"
        "- **Status:** active\n"
        "- **Decision:** Keep vault decision isolated.\n",
        encoding="utf-8",
    )
    (work_dir / "S1-CRM.md").write_text(
        "---\n"
        "id: S1-CRM\n"
        "title: Vault CRM Card\n"
        "status: todo\n"
        "tags: [crm]\n"
        "evidence:\n"
        "  - missing/stale_ref.txt\n"
        "---\n",
        encoding="utf-8",
    )
    (work_dir / "S1-PRIV.md").write_text(
        "---\n"
        "id: S1-PRIV\n"
        "title: Conflicting Private Card\n"
        "status: todo\n"
        "private: true\n"
        "evidence:\n"
        "  - missing/stale_priv.txt\n"
        "---\n",
        encoding="utf-8",
    )


def _v_vault() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="v_vault", visible=frozenset({"public", "mount:vault"}))


def _v_super() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="super",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )


def test_p1_r36_3_collect_repo_snapshot_preserves_vault_stream_and_hides_conflicts(tmp_path: Path) -> None:
    extra = (
        "  - id: conflict_priv_stream\n"
        "    title: Conflict Private Stream\n"
        "    path: specs/EPIC_031_CNF\n"
        "    kind: epic_stream\n"
        "    visibility: mount:vault\n"
        "    private: true\n"
        "  - id: conflict_mount_stream\n"
        "    title: Conflict Mount Stream\n"
        "    path: specs/EPIC_032_CNM\n"
        "    kind: epic_stream\n"
        "    visibility: mount:vault\n"
        "    scope_id: mount:other\n"
    )
    _write_vault_stream_repo(tmp_path, extra_stream_yaml=extra)
    for ep_name in ("EPIC_031_CNF", "EPIC_032_CNM"):
        d = tmp_path / "specs" / ep_name / "_cns" / "work"
        d.mkdir(parents=True, exist_ok=True)
        (d.parent / "EPIC.md").write_text(f"---\ntitle: {ep_name}\nstatus: active\n---\n", encoding="utf-8")
        (d / "S1-01.md").write_text("---\nid: S1-01\ntitle: Hidden\nstatus: todo\n---\n", encoding="utf-8")

    v_vault = _v_vault()
    v_local = cs.ViewerContext.local_cli()
    v_pub = cs.ViewerContext.public_only()
    v_super = _v_super()

    snap_vault = streams.collect_repo_snapshot(tmp_path, viewer=v_vault)
    assert [(s["id"], s["visibility"], s["private"]) for s in snap_vault["streams"]] == [
        ("vault_stream", "mount:vault", False)
    ]
    assert [(e["id"], e["visibility"], e["scope_id"]) for e in snap_vault["epics"]] == [
        ("EPIC_030_STI", "mount:vault", "mount:vault")
    ]
    assert [(i["id"], i["scope_id"]) for i in snap_vault["items"]] == [("S1-CRM", "mount:vault")]
    assert [(d["id"], d["visibility"], d["scope_id"]) for d in snap_vault["decisions"]] == [
        ("D-20261219-01", "mount:vault", "mount:vault")
    ]

    for denied in (v_local, v_pub):
        snap_d = streams.collect_repo_snapshot(tmp_path, viewer=denied)
        assert "vault_stream" not in [s["id"] for s in snap_d["streams"]]
        assert "Secret Vault Stream" not in json.dumps(snap_d["streams"])
        assert "conflict_priv_stream" not in [s["id"] for s in snap_d["streams"]]
        assert "conflict_mount_stream" not in [s["id"] for s in snap_d["streams"]]
        assert "EPIC_030_STI" not in [e["id"] for e in snap_d["epics"]]
        assert "S1-CRM" not in [i["id"] for i in snap_d["items"]]
        assert "S1-PRIV" not in [i["id"] for i in snap_d["items"]]

    snap_super = streams.collect_repo_snapshot(tmp_path, viewer=v_super)
    super_sids = [s["id"] for s in snap_super["streams"]]
    assert "vault_stream" in super_sids
    assert "conflict_priv_stream" not in super_sids
    assert "conflict_mount_stream" not in super_sids
    assert [e["id"] for e in snap_super["epics"]] == ["EPIC_030_STI"]
    assert [(i["id"], i["scope_id"]) for i in snap_super["items"]] == [("S1-CRM", "mount:vault")]


def test_p1_r36_3_root_default_scope_skips_local_private_prefixes_in_streams(tmp_path: Path) -> None:
    (tmp_path / "cns").mkdir(parents=True, exist_ok=True)
    (tmp_path / "cns" / "cns_repo_config.yaml").write_text(
        "storage:\n"
        "  default_scope: mount:vault\n"
        "privacy:\n"
        "  force_private_tags: [crm]\n",
        encoding="utf-8",
    )
    (tmp_path / ".cns-local").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".cns-local" / "cns_local_streams.yaml").write_text(
        "streams:\n"
        "  - id: int_priv\n"
        "    title: Internal Private\n"
        "    path: internal/private/EPIC_099_INT\n"
        "    kind: epic_stream\n"
        "    private: true\n",
        encoding="utf-8",
    )
    for rel, title in (
        ("specs/EPIC_030_STI", "Vault Epic"),
        (".cns-local/streams/inbox", "Local Inbox"),
        ("internal/private/EPIC_099_INT", "Internal Private Epic"),
    ):
        d = tmp_path / rel / "_cns" / "work"
        d.mkdir(parents=True, exist_ok=True)
        (d.parent / "EPIC.md").write_text(f"---\ntitle: {title}\nstatus: active\n---\n", encoding="utf-8")
        tags = "tags: [crm]\n" if rel.startswith("specs/") else ""
        (d / "S1-01.md").write_text(
            f"---\nid: S1-01\ntitle: {title} Card\nstatus: todo\n{tags}---\n", encoding="utf-8"
        )

    assert streams._mount_default_scope_for_path(
        tmp_path / ".cns-local" / "streams" / "inbox",
        [(tmp_path.resolve(), "mount:vault")],
        repo_root=tmp_path,
    ) is None
    assert streams._mount_default_scope_for_path(
        tmp_path / "internal" / "private" / "EPIC_099_INT",
        [(tmp_path.resolve(), "mount:vault")],
        repo_root=tmp_path,
    ) is None
    assert streams._mount_default_scope_for_path(
        tmp_path / "specs" / "EPIC_030_STI",
        [(tmp_path.resolve(), "mount:vault")],
        repo_root=tmp_path,
    ) == "mount:vault"

    snap_local = streams.collect_repo_snapshot(tmp_path, viewer=cs.ViewerContext.local_cli())
    local_epics = {e["id"] for e in snap_local["epics"]}
    assert "EPIC_099_INT" in local_epics
    assert "EPIC_030_STI" not in local_epics

    snap_vault = streams.collect_repo_snapshot(tmp_path, viewer=_v_vault())
    vault_epics = {e["id"] for e in snap_vault["epics"]}
    assert "EPIC_030_STI" in vault_epics
    assert "EPIC_099_INT" not in vault_epics
    assert [(i["epic_id"], i["id"], i["scope_id"]) for i in snap_vault["items"]] == [
        ("EPIC_030_STI", "S1-01", "mount:vault")
    ]


def test_p1_r36_3_stale_evidence_scan_preserves_vault_crm_and_drops_conflicts(tmp_path: Path) -> None:
    _write_vault_stream_repo(tmp_path)

    stale_vault = streams.scan_repo_stale_evidence(tmp_path, viewer=_v_vault())
    assert [e["uid"] for e in stale_vault] == ["EPIC_030_STI/S1-CRM"]

    stale_local = streams.scan_repo_stale_evidence(tmp_path, viewer=cs.ViewerContext.local_cli())
    assert stale_local == []

    stale_super = streams.scan_repo_stale_evidence(tmp_path, viewer=_v_super())
    assert [e["uid"] for e in stale_super] == ["EPIC_030_STI/S1-CRM"]


def test_p1_r36_3_autopilot_kernel_quarantine_filter_vault_crm_and_conflicts(tmp_path: Path) -> None:
    _write_vault_stream_repo(tmp_path)
    pub_dir = tmp_path / "specs" / "EPIC_040_PUB" / "_cns" / "work"
    pub_dir.mkdir(parents=True, exist_ok=True)
    (pub_dir.parent / "EPIC.md").write_text("---\ntitle: Public Epic\nstatus: active\n---\n", encoding="utf-8")
    (pub_dir / "P1-CRM.md").write_text(
        "---\nid: P1-CRM\ntitle: Public CRM\nstatus: todo\ntags: [crm]\n---\n", encoding="utf-8"
    )
    (tmp_path / "specs" / "EPIC_030_STI" / "_cns" / "work" / "S1-OTHER.md").write_text(
        "---\nid: S1-OTHER\ntitle: Other Mount\nstatus: todo\nscope_id: mount:other\n---\n",
        encoding="utf-8",
    )

    uids = [
        "EPIC_030_STI/S1-CRM",
        "EPIC_030_STI/S1-PRIV",
        "EPIC_030_STI/S1-OTHER",
        "EPIC_040_PUB/P1-CRM",
    ]
    assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        tmp_path, uids, viewer=_v_vault()
    ) == ["EPIC_030_STI/S1-CRM"]
    assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        tmp_path, uids, viewer=cs.ViewerContext.local_cli()
    ) == ["EPIC_040_PUB/P1-CRM"]
    assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        tmp_path, uids, viewer=cs.ViewerContext.public_only()
    ) == []
    assert cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
        tmp_path, uids, viewer=_v_super()
    ) == ["EPIC_030_STI/S1-CRM", "EPIC_040_PUB/P1-CRM"]


def test_p1_r36_3_backlog_card_scope_and_consumer_paths(tmp_path: Path) -> None:
    _write_vault_stream_repo(tmp_path)
    policy = cns_privacy.load_privacy_policy(tmp_path)
    ep = epic_mod.load_epic(tmp_path / "specs" / "EPIC_030_STI")
    card_path = tmp_path / "specs" / "EPIC_030_STI" / "_cns" / "work" / "S1-CRM.md"
    rel_card = card_path.relative_to(tmp_path).as_posix()

    crm_card = types.SimpleNamespace(meta={"id": "S1-CRM", "tags": ["crm"]}, path=card_path, scope_id=None)
    priv_card = types.SimpleNamespace(meta={"id": "S1-PRIV", "private": True}, path=card_path, scope_id=None)
    other_card = types.SimpleNamespace(
        meta={"id": "S1-OTHER", "scope_id": "mount:other"}, path=card_path, scope_id=None
    )

    assert (
        cns_backlog._resolve_card_effective_scope(
            ep, crm_card, "mount:vault", repo_root=tmp_path, policy=policy
        )
        == "mount:vault"
    )
    assert (
        cns_backlog._resolve_card_effective_scope(
            ep, crm_card, "public", repo_root=tmp_path, policy=policy
        )
        == "local_private"
    )
    assert (
        cns_backlog._resolve_card_effective_scope(
            ep, priv_card, "mount:vault", repo_root=tmp_path, policy=policy
        )
        == cs_git._SCOPE_CONFLICT
    )
    assert (
        cns_backlog._resolve_card_effective_scope(
            ep, other_card, "mount:vault", repo_root=tmp_path, policy=policy
        )
        == cs_git._SCOPE_CONFLICT
    )
    assert (
        cns_backlog._resolve_card_effective_scope(
            ep,
            crm_card,
            "mount:vault",
            repo_root=tmp_path,
            policy=policy,
            sidecar_map={rel_card: "mount:other"},
        )
        == cs_git._SCOPE_CONFLICT
    )

    # Consumer path: audit_backlog_reconciliation & build_next_batch_audit
    # Add a dangling promoted_from on S1-CRM so reconciliation emits a finding only when visible.
    card_path.write_text(
        "---\n"
        "id: S1-CRM\n"
        "title: Vault CRM Card\n"
        "status: todo\n"
        "tags: [crm]\n"
        "promoted_from: EPIC_999_MISS/X1-01\n"
        "---\n",
        encoding="utf-8",
    )
    rec_vault = cns_backlog.audit_backlog_reconciliation(tmp_path, viewer=_v_vault())
    assert "EPIC_030_STI/S1-CRM" in json.dumps(rec_vault)
    assert "S1-PRIV" not in json.dumps(rec_vault)

    rec_local = cns_backlog.audit_backlog_reconciliation(tmp_path, viewer=cs.ViewerContext.local_cli())
    assert "EPIC_030_STI/S1-CRM" not in json.dumps(rec_local)
    assert "S1-PRIV" not in json.dumps(rec_local)

    nb_vault = cns_backlog.build_next_batch_audit(tmp_path, viewer=_v_vault())
    assert "S1-PRIV" not in json.dumps(nb_vault)
    nb_local = cns_backlog.build_next_batch_audit(tmp_path, viewer=cs.ViewerContext.local_cli())
    assert "EPIC_030_STI/S1-CRM" not in json.dumps(nb_local)
    assert "S1-PRIV" not in json.dumps(nb_local)
