"""Regression tests for Round-36 finding P1-R36-4 (cns_mcp & cns_recall).

Root ``storage.default_scope: mount:vault`` MUST NOT apply onto
``GitPlainStore._LOCAL_PRIVATE_PREFIXES`` (``.cns-local/*``, ``.eos-local/*``,
``.cns-board/*``, ``.eos-board/*``, ``.cns-chat/*``, ``.eos-chat/*``,
``internal/private/*``), which remain ``local_private`` for ``local_cli`` and
super-viewer while staying hidden from ``public_only`` and ``mount:vault``-only
viewers. Non-local-private paths with explicit ``local_private`` visibility
MUST still collide with ``storage.default_scope: mount:vault`` as fail-closed
``_SCOPE_CONFLICT``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_mcp  # noqa: E402
import cns_recall  # noqa: E402
import cns_recall_shards  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_vault_default_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo_vault_default"
    _write(
        repo / ".gitignore",
        ".cns-local/\n.eos-local/\n.cns-board/\n.eos-board/\n.cns-chat/\n.eos-chat/\ninternal/private/\n",
    )
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "schema_version: 1\n"
            "privacy:\n"
            "  repo_posture: public\n"
            "storage:\n"
            "  default_backend: git_plain\n"
            "  default_scope: mount:vault\n"
        ),
    )
    _write(
        repo / ".cns-local" / "cns_local_streams.yaml",
        (
            "streams:\n"
            "  - id: internal_private\n"
            "    path: internal/private\n"
            "    private: true\n"
            "  - id: triage_inbox\n"
            "    kind: triage_inbox\n"
            "    path: .cns-local/streams/inbox\n"
            "    private: true\n"
        ),
    )

    # Local-private epic under internal/private/
    ep_int = repo / "internal" / "private" / "EPIC_099_INT"
    _write(
        ep_int / "_cns" / "EPIC.md",
        "---\nid: EPIC_099_INT\ntitle: Internal Private Epic\nstatus: active\n---\nINTERNAL_EPIC_TOK\n",
    )
    _write(
        ep_int / "_cns" / "work" / "S1-INT.md",
        (
            "---\n"
            "id: S1-INT\n"
            "title: Internal Private Card\n"
            "status: todo\n"
            "---\n"
            "INTERNAL_CARD_TOK_R36D\n"
        ),
    )

    # Default triage inbox under .cns-local/streams/inbox
    ep_inb = repo / ".cns-local" / "streams" / "inbox"
    _write(
        ep_inb / "_cns" / "EPIC.md",
        "---\nid: EPIC_000_INB\ntitle: Local Triage Inbox\nstatus: active\n---\nINBOX_EPIC_TOK\n",
    )
    _write(
        ep_inb / "_cns" / "work" / "T1-INB.md",
        (
            "---\n"
            "id: T1-INB\n"
            "title: Local Inbox Item\n"
            "status: todo\n"
            "---\n"
            "INBOX_CARD_TOK_R36D\n"
        ),
    )

    # Normal tracked epic (inherits storage.default_scope: mount:vault)
    ep_vlt = repo / "specs" / "EPIC_015_VLT"
    _write(
        ep_vlt / "_cns" / "EPIC.md",
        "---\nid: EPIC_015_VLT\ntitle: Vault Tracked Epic\nstatus: active\n---\nVAULT_EPIC_TOK\n",
    )
    _write(
        ep_vlt / "_cns" / "work" / "V1-VLT.md",
        (
            "---\n"
            "id: V1-VLT\n"
            "title: Vault Tracked Card\n"
            "status: todo\n"
            "---\n"
            "VAULT_CARD_TOK_R36D\n"
        ),
    )

    # Non-local-private doc with explicit visibility: local_private (MUST still conflict)
    _write(
        repo / "specs" / "lp_conflict.md",
        "---\nvisibility: local_private\n---\nLP_CONFLICT_TOK_R36D\n",
    )
    return repo


def _viewers() -> tuple[cs.ViewerContext, cs.ViewerContext, cs.ViewerContext, cs.ViewerContext]:
    v_cli = cs.ViewerContext.local_cli()
    v_super = cs.ViewerContext.create(
        "super",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )
    v_pub = cs.ViewerContext.public_only()
    v_vault = cs.ViewerContext.create("vault", visible=frozenset({"public", "mount:vault"}))
    return v_cli, v_super, v_pub, v_vault


def test_p1_r36_4_mcp_local_private_prefixes_exempt_from_root_vault_default_scope(tmp_path: Path) -> None:
    """cns_mcp._epic_scope_info, _tool_overview, and _tool_ready serve local-private epics cleanly."""
    repo = _make_vault_default_repo(tmp_path)
    ep_int = repo / "internal" / "private" / "EPIC_099_INT"
    ep_inb = repo / ".cns-local" / "streams" / "inbox"
    ep_vlt = repo / "specs" / "EPIC_015_VLT"

    # Every _LOCAL_PRIVATE_PREFIXES path stays (True, "local_private"), never _SCOPE_CONFLICT
    assert cns_mcp._epic_scope_info(repo, ep_int) == (True, cs.SCOPE_LOCAL_PRIVATE)
    assert cns_mcp._epic_scope_info(repo, ep_inb) == (True, cs.SCOPE_LOCAL_PRIVATE)
    assert cns_mcp._epic_scope_info(repo, ep_vlt) == (True, "mount:vault")

    for pfx in cns_storage_git._LOCAL_PRIVATE_PREFIXES:
        synth_ep = repo / pfx.rstrip("/") / "EPIC_088_PFX"
        _write(synth_ep / "_cns" / "EPIC.md", "---\nid: EPIC_088_PFX\n---\n")
        assert cns_mcp._epic_scope_info(repo, synth_ep) == (True, cs.SCOPE_LOCAL_PRIVATE), pfx

    v_cli, v_super, v_pub, v_vault = _viewers()

    # super-viewer sees internal/private/EPIC_099_INT, .cns-local/streams/inbox, and specs/EPIC_015_VLT
    # in _tool_overview (local_cli overview is tested separately below due to streams.py:4433-4448).
    srv_super = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_super)
    ov_super = cns_mcp._tool_overview(srv_super, {"exclude_private": False})
    ov_super_rels = {str(e.get("rel_path") or "") for e in (ov_super.get("epics") or [])}
    assert "internal/private/EPIC_099_INT" in ov_super_rels, ov_super_rels
    assert ".cns-local/streams/inbox" in ov_super_rels, ov_super_rels
    assert "specs/EPIC_015_VLT" in ov_super_rels, ov_super_rels

    # local_cli and super-viewer see S1-INT in _tool_ready (triage_inbox T1-INB is non-dispatchable by design)
    for viewer, expect_vault in ((v_cli, False), (v_super, True)):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", viewer=viewer)
        rd = cns_mcp._tool_ready(srv, {"exclude_private": False})
        rd_ids = {str(c.get("id") or "") for c in (rd.get("cards") or [])}
        assert "S1-INT" in rd_ids, (viewer.viewer_id, rd_ids)
        assert ("V1-VLT" in rd_ids) is expect_vault, (viewer.viewer_id, rd_ids)

    # public_only and mount:vault-only viewers MUST NOT see internal/private or .cns-local epics/cards
    for viewer, expect_vault in ((v_pub, False), (v_vault, True)):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", viewer=viewer)
        ov = cns_mcp._tool_overview(srv, {"exclude_private": False})
        ov_rels = {str(e.get("rel_path") or "") for e in (ov.get("epics") or [])}
        assert "internal/private/EPIC_099_INT" not in ov_rels, (viewer.viewer_id, ov_rels)
        assert ".cns-local/streams/inbox" not in ov_rels, (viewer.viewer_id, ov_rels)
        assert ("specs/EPIC_015_VLT" in ov_rels) is expect_vault, (viewer.viewer_id, ov_rels)

        rd = cns_mcp._tool_ready(srv, {"exclude_private": False})
        rd_ids = {str(c.get("id") or "") for c in (rd.get("cards") or [])}
        assert "S1-INT" not in rd_ids, (viewer.viewer_id, rd_ids)
        assert "T1-INB" not in rd_ids, (viewer.viewer_id, rd_ids)
        assert ("V1-VLT" in rd_ids) is expect_vault, (viewer.viewer_id, rd_ids)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Out-of-scope framework/streams.py:4433-4448 (collect_repo_snapshot) still applies root "
        "storage.default_scope: mount:vault onto _LOCAL_PRIVATE_PREFIXES and drops them for local_cli."
    ),
)
def test_p1_r36_4_mcp_overview_local_cli_awaits_streams_py_fix(tmp_path: Path) -> None:
    """Consumer-path guard: _tool_overview for local_cli awaits streams.py local-private exemption."""
    repo = _make_vault_default_repo(tmp_path)
    v_cli, _v_super, _v_pub, _v_vault = _viewers()
    srv_cli = cns_mcp.CnsMcpServer(repo, profile="full", viewer=v_cli)
    ov_cli = cns_mcp._tool_overview(srv_cli, {"exclude_private": False})
    ov_cli_rels = {str(e.get("rel_path") or "") for e in (ov_cli.get("epics") or [])}
    assert "internal/private/EPIC_099_INT" in ov_cli_rels
    assert ".cns-local/streams/inbox" in ov_cli_rels
    assert "specs/EPIC_015_VLT" not in ov_cli_rels


def test_p1_r36_4_recall_local_private_prefixes_exempt_from_root_vault_default_scope(tmp_path: Path) -> None:
    """cns_recall list_epics_index, search_cards_index, query_recall, and shard sync preserve local_private."""
    repo = _make_vault_default_repo(tmp_path)
    ep_int = repo / "internal" / "private" / "EPIC_099_INT"
    ep_inb = repo / ".cns-local" / "streams" / "inbox"
    ep_vlt = repo / "specs" / "EPIC_015_VLT"

    # _mount_default_scope_for_path returns None for all _LOCAL_PRIVATE_PREFIXES, mount:vault for normal paths
    reg, mounts_ok = cns_recall._load_validated_repo_storage_registry(repo)
    assert mounts_ok is True and reg is not None
    assert cns_recall._mount_default_scope_for_path(reg, ep_int) is None
    assert cns_recall._mount_default_scope_for_path(reg, ep_inb) is None
    assert cns_recall._mount_default_scope_for_path(reg, ep_vlt) == "mount:vault"
    for pfx in cns_storage_git._LOCAL_PRIVATE_PREFIXES:
        assert cns_recall._mount_default_scope_for_path(reg, repo / pfx.rstrip("/") / "x.md") is None, pfx

    v_cli, v_super, v_pub, v_vault = _viewers()

    # 1. list_epics_index
    ep_cli = cns_recall.list_epics_index(repo, viewer=v_cli, refresh=True)
    ep_super = cns_recall.list_epics_index(repo, viewer=v_super, refresh=False)
    ep_pub = cns_recall.list_epics_index(repo, viewer=v_pub, refresh=False)
    ep_vault = cns_recall.list_epics_index(repo, viewer=v_vault, refresh=False)

    cli_map = {e["epic_dir"]: e["scope_id"] for e in ep_cli["epics"]}
    super_map = {e["epic_dir"]: e["scope_id"] for e in ep_super["epics"]}
    pub_map = {e["epic_dir"]: e["scope_id"] for e in ep_pub["epics"]}
    vault_map = {e["epic_dir"]: e["scope_id"] for e in ep_vault["epics"]}

    assert cli_map.get("internal/private/EPIC_099_INT") == cs.SCOPE_LOCAL_PRIVATE, cli_map
    assert cli_map.get(".cns-local/streams/inbox") == cs.SCOPE_LOCAL_PRIVATE, cli_map
    assert "specs/EPIC_015_VLT" not in cli_map, cli_map

    assert super_map.get("internal/private/EPIC_099_INT") == cs.SCOPE_LOCAL_PRIVATE, super_map
    assert super_map.get(".cns-local/streams/inbox") == cs.SCOPE_LOCAL_PRIVATE, super_map
    assert super_map.get("specs/EPIC_015_VLT") == "mount:vault", super_map

    assert "internal/private/EPIC_099_INT" not in pub_map
    assert ".cns-local/streams/inbox" not in pub_map
    assert "specs/EPIC_015_VLT" not in pub_map

    assert "internal/private/EPIC_099_INT" not in vault_map
    assert ".cns-local/streams/inbox" not in vault_map
    assert vault_map.get("specs/EPIC_015_VLT") == "mount:vault", vault_map

    # 2. search_cards_index
    cards_cli = cns_recall.search_cards_index(repo, query="Internal Private Card", viewer=v_cli, refresh=False)
    cards_inb_cli = cns_recall.search_cards_index(repo, query="Local Inbox Item", viewer=v_cli, refresh=False)
    cards_super = cns_recall.search_cards_index(repo, query="Internal Private Card", viewer=v_super, refresh=False)
    cards_pub = cns_recall.search_cards_index(repo, query="Internal Private Card", viewer=v_pub, refresh=False)
    cards_vault = cns_recall.search_cards_index(repo, query="Internal Private Card", viewer=v_vault, refresh=False)

    assert [(c["card_id"], c["scope_id"]) for c in cards_cli["matches"]] == [("S1-INT", cs.SCOPE_LOCAL_PRIVATE)]
    assert [(c["card_id"], c["scope_id"]) for c in cards_inb_cli["matches"]] == [("T1-INB", cs.SCOPE_LOCAL_PRIVATE)]
    assert [(c["card_id"], c["scope_id"]) for c in cards_super["matches"]] == [("S1-INT", cs.SCOPE_LOCAL_PRIVATE)]
    assert cards_pub["matches"] == []
    assert cards_vault["matches"] == []

    # 3. query_recall (auto-shard path)
    first = True
    for tok, expected_scope in (
        ("INTERNAL_CARD_TOK_R36D", cs.SCOPE_LOCAL_PRIVATE),
        ("INBOX_CARD_TOK_R36D", cs.SCOPE_LOCAL_PRIVATE),
    ):
        r_cli = cns_recall.query_recall(repo, tok, viewer=v_cli, exclude_private=False, refresh=first)
        first = False
        r_super = cns_recall.query_recall(repo, tok, viewer=v_super, exclude_private=False, refresh=False)
        r_pub = cns_recall.query_recall(repo, tok, viewer=v_pub, exclude_private=False, refresh=False)
        r_vault = cns_recall.query_recall(repo, tok, viewer=v_vault, exclude_private=False, refresh=False)

        assert any(a.get("scope_id") == expected_scope for a in (r_cli.get("anchors") or [])), (tok, r_cli)
        assert any(a.get("scope_id") == expected_scope for a in (r_super.get("anchors") or [])), (tok, r_super)
        assert not (r_pub.get("anchors") or []), (tok, r_pub)
        assert not (r_vault.get("anchors") or []), (tok, r_vault)

    # Vault doc still scoped to mount:vault; non-local-private specs/lp_conflict.md still conflicts
    r_vlt_cli = cns_recall.query_recall(repo, "VAULT_CARD_TOK_R36D", viewer=v_cli, exclude_private=False, refresh=False)
    r_vlt_vault = cns_recall.query_recall(repo, "VAULT_CARD_TOK_R36D", viewer=v_vault, exclude_private=False, refresh=False)
    assert not (r_vlt_cli.get("anchors") or [])
    assert any(a.get("scope_id") == "mount:vault" for a in (r_vlt_vault.get("anchors") or []))

    for v in (v_cli, v_super, v_pub, v_vault):
        r_conf = cns_recall.query_recall(repo, "LP_CONFLICT_TOK_R36D", viewer=v, exclude_private=False, refresh=False)
        assert not (r_conf.get("anchors") or []), (v.viewer_id, r_conf)

    # 4. Direct sync_mounts_to_recall_shards preserves internal/private & .cns-local for local_cli & super
    shard_dir = tmp_path / "direct_shards"
    shard_dir.mkdir(parents=True, exist_ok=True)
    sp = cns_recall_shards.SqliteRecallShardProvider(shard_dir)
    try:
        sync_cli = cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_cli, force_full=True)
        assert "default" in sync_cli["mounts_synced"]
        q_int_cli = cns_recall.query_recall(
            repo, "INTERNAL_CARD_TOK_R36D", viewer=v_cli, exclude_private=False, refresh=False, shard_provider=sp
        )
        assert any(a.get("scope_id") == cs.SCOPE_LOCAL_PRIVATE for a in (q_int_cli.get("anchors") or [])), q_int_cli
        q_vlt_cli = cns_recall.query_recall(
            repo, "VAULT_CARD_TOK_R36D", viewer=v_cli, exclude_private=False, refresh=False, shard_provider=sp
        )
        assert not (q_vlt_cli.get("anchors") or []), q_vlt_cli

        sync_pub = cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_pub, force_full=True)
        assert sync_pub["mounts_synced"] == []

        sync_super = cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_super, force_full=True)
        assert "default" in sync_super["mounts_synced"]
        q_int_super = cns_recall.query_recall(
            repo, "INTERNAL_CARD_TOK_R36D", viewer=v_super, exclude_private=False, refresh=False, shard_provider=sp
        )
        assert any(a.get("scope_id") == cs.SCOPE_LOCAL_PRIVATE for a in (q_int_super.get("anchors") or [])), q_int_super
        q_vlt_super = cns_recall.query_recall(
            repo, "VAULT_CARD_TOK_R36D", viewer=v_super, exclude_private=False, refresh=False, shard_provider=sp
        )
        assert any(a.get("scope_id") == "mount:vault" for a in (q_vlt_super.get("anchors") or [])), q_vlt_super
    finally:
        sp.close_all()
