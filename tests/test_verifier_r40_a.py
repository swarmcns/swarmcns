"""Regression tests for Round-40 P1-R40-1.

Covers:
1. Mixed-case ``Mount:Vault`` stream and ``EPIC.md`` scope normalization plus
   stream+epic ``is_private`` / ``local_private`` conflict clamping to
   ``_SCOPE_CONFLICT`` across ``cns_mcp`` (``_epic_scope_info``,
   ``_item_scope_for_row``, live ``cns_ready``, live ``cns_card_read``) and
   ``cns_housekeep._resolve_epic_scope_id``.
2. Invalid sidecar keys (``specs/./...``, ``../``, NUL byte, empty segments)
   failing closed across ``cns_mcp._load_sidecar_scope_map``,
   ``cns_mcp._epic_scope_info``, ``cns_housekeep._resolve_epic_scope_id``,
   live MCP ``cns_housekeep_plan`` (no leak to ``public_only`` / ``local_cli``),
   and live MCP ``cns_ready`` (no unhandled ``StorageError``).
3. ``cns_gc._collect_repo_epics_and_cards`` skipping ``ArtifactLockedError``
   with ``reason == "scope_conflict"`` even for ``local_cli`` / ``v_super_vault``,
   so ``cns_housekeep.run_housekeep`` and live MCP ``cns_housekeep_plan`` do not
   crash on ``{scope_id: mount:vault, is_private: true}`` streams.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_housekeep  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git as cs_git  # noqa: E402


def _make_stream_repo(
    tmp_path: Path,
    stream_entry: dict[str, object],
    *,
    epic_frontmatter: str = "---\nid: EPIC_035_ST\ntitle: Stream Epic\nstatus: active\n---\n",
    card_id: str = "C1-VAULT",
) -> tuple[Path, Path]:
    import yaml

    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg = {"streams": [stream_entry]}
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8"
    )
    ep_dir = repo / str(stream_entry["path"]) / "EPIC_035_ST"
    work_dir = ep_dir / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        epic_frontmatter + "\nStream epic body.\n", encoding="utf-8"
    )
    (work_dir / f"{card_id}.md").write_text(
        f"---\nid: {card_id}\ntitle: Vault Card\nstatus: todo\n---\n\nVAULT_CARD_SECRET_40\n",
        encoding="utf-8",
    )
    return repo, ep_dir


def _vault_viewer() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="vault_user",
        visible=frozenset({cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE, "mount:vault"}),
    )


def _super_vault_viewer() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="super_vault_user",
        visible=frozenset(
            {cs.SCOPE_PUBLIC, cs.SCOPE_REPO_PRIVATE, cs.SCOPE_LOCAL_PRIVATE, "mount:vault"}
        ),
    )


def _call_mcp_tool(
    repo: Path,
    tool_name: str,
    arguments: dict[str, object],
    *,
    viewer: cs.ViewerContext | None = None,
) -> dict[str, object]:
    srv = cns_mcp.CnsMcpServer(repo_root=repo, profile="full", viewer=viewer)
    resp = srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": dict(arguments)},
        }
    )
    assert isinstance(resp, dict)
    if "error" in resp:
        raise RuntimeError(f"MCP error: {resp['error']}")
    result = resp.get("result") or {}
    if result.get("isError"):
        content = result.get("content") or [{}]
        raise cns_privacy.PrivacyPolicyError(str(content[0].get("text") or "MCP tool error"))
    sc = result.get("structuredContent")
    if isinstance(sc, dict):
        return sc
    content = result.get("content") or []
    if content and isinstance(content[0], dict) and content[0].get("type") == "text":
        return json.loads(content[0]["text"])
    return {}


def test_r40_repro1_mixed_case_mount_vault_stream_and_epic(tmp_path: Path) -> None:
    repo, ep_dir = _make_stream_repo(
        tmp_path,
        {
            "id": "s_mnt",
            "kind": "epics_dir",
            "path": "specs/VAULT_STREAM",
            "scope_id": "Mount:Vault",
        },
        epic_frontmatter="---\nid: EPIC_035_ST\ntitle: Stream Epic\nstatus: active\nscope_id: Mount:Vault\n---\n",
    )
    v_local = cs.ViewerContext.local_cli()
    v_vault = _vault_viewer()

    assert cns_mcp._epic_scope_info(repo, ep_dir) == (True, "mount:vault")
    assert cns_housekeep._resolve_epic_scope_id(repo, ep_dir) == "mount:vault"

    # local_cli MUST NOT see EPIC_035_ST in queue_revs or cards
    ready_local = _call_mcp_tool(repo, "cns_ready", {}, viewer=v_local)
    assert "EPIC_035_ST" not in (ready_local.get("queue_revs") or {})
    assert not [c for c in (ready_local.get("cards") or []) if c.get("id") == "C1-VAULT"]

    # v_vault MUST see EPIC_035_ST in cns_ready and be able to read C1-VAULT
    ready_vault = _call_mcp_tool(repo, "cns_ready", {}, viewer=v_vault)
    assert "EPIC_035_ST" in (ready_vault.get("queue_revs") or {})
    card_vault = _call_mcp_tool(
        repo, "cns_card_read", {"epic": "EPIC_035_ST", "card_id": "C1-VAULT"}, viewer=v_vault
    )
    assert card_vault.get("card_id") == "C1-VAULT"
    assert "VAULT_CARD_SECRET_40" in str(card_vault.get("body") or "")

    # local_cli MUST be denied reading C1-VAULT
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        _call_mcp_tool(
            repo, "cns_card_read", {"epic": "EPIC_035_ST", "card_id": "C1-VAULT"}, viewer=v_local
        )


@pytest.mark.parametrize(
    ("stream_entry", "epic_fm"),
    [
        (
            {
                "id": "s_mnt_priv",
                "kind": "epics_dir",
                "path": "specs/VAULT_STREAM",
                "scope_id": "Mount:Vault",
                "is_private": True,
            },
            "---\nid: EPIC_035_ST\ntitle: Stream Epic\nstatus: active\n---\n",
        ),
        (
            {
                "id": "s_priv_only",
                "kind": "epics_dir",
                "path": "specs/VAULT_STREAM",
                "is_private": True,
            },
            "---\nid: EPIC_035_ST\ntitle: Stream Epic\nstatus: active\nscope_id: mount:vault\n---\n",
        ),
        (
            {
                "id": "s_lp_only",
                "kind": "epics_dir",
                "path": "specs/VAULT_STREAM",
                "local_private": True,
            },
            "---\nid: EPIC_035_ST\ntitle: Stream Epic\nstatus: active\nscope_id: Mount:Vault\n---\n",
        ),
    ],
)
def test_r40_repro1_stream_and_epic_conflict_hidden_from_all_viewers(
    tmp_path: Path, stream_entry: dict[str, object], epic_fm: str
) -> None:
    repo, ep_dir = _make_stream_repo(tmp_path, stream_entry, epic_frontmatter=epic_fm)
    v_local = cs.ViewerContext.local_cli()
    v_super = _super_vault_viewer()
    v_vault = _vault_viewer()

    assert cns_mcp._epic_scope_info(repo, ep_dir) == (True, cns_mcp._SCOPE_CONFLICT)
    assert cns_housekeep._resolve_epic_scope_id(repo, ep_dir) == cs_git._SCOPE_CONFLICT

    for v in (v_local, v_super, v_vault):
        ready = _call_mcp_tool(repo, "cns_ready", {}, viewer=v)
        assert "EPIC_035_ST" not in (ready.get("queue_revs") or {})
        assert not (ready.get("cards") or [])


@pytest.mark.parametrize(
    "bad_key",
    [
        "specs/./EPIC_040_SEC",
        "specs/../EPIC_040_SEC",
        "specs//EPIC_040_SEC",
        "specs/EPIC_040_SEC\x00bad",
        "///",
    ],
)
def test_r40_repro2_invalid_sidecar_fails_closed_without_crash(tmp_path: Path, bad_key: str) -> None:
    repo = tmp_path / "repo_bad_sc"
    ep_dir = repo / "specs" / "EPIC_040_SEC"
    work_dir = ep_dir / "_cns" / "work"
    work_dir.mkdir(parents=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_040_SEC\ntitle: Secret Epic\nstatus: active\n---\n\nBODY\n",
        encoding="utf-8",
    )
    (work_dir / "C1-SEC.md").write_text(
        "---\nid: C1-SEC\ntitle: Secret Card\nstatus: todo\n---\n\nSECRET_CARD_40\n",
        encoding="utf-8",
    )
    (repo / ".cns-local").mkdir()
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({bad_key: "mount:secret"}), encoding="utf-8"
    )

    assert cns_mcp._load_sidecar_scope_map(repo) == ({}, False)
    assert cns_mcp._epic_scope_info(repo, ep_dir) == (True, cns_mcp._SCOPE_CONFLICT)
    assert cns_housekeep._resolve_epic_scope_id(repo, ep_dir) == cs_git._SCOPE_CONFLICT

    for v in (cs.ViewerContext.public_only(), cs.ViewerContext.local_cli(), _super_vault_viewer()):
        ready = _call_mcp_tool(repo, "cns_ready", {}, viewer=v)
        assert "EPIC_040_SEC" not in (ready.get("queue_revs") or {})
        assert not (ready.get("cards") or [])

        plan = _call_mcp_tool(repo, "cns_housekeep_plan", {}, viewer=v)
        assert plan.get("ok") is False
        assert "EPIC_040_SEC" not in json.dumps(plan)
        assert "C1-SEC" not in json.dumps(plan)
        assert "mount:secret" not in json.dumps(plan)


def test_r40_repro3_scope_conflict_stream_does_not_crash_housekeep(tmp_path: Path) -> None:
    repo, _ep_dir = _make_stream_repo(
        tmp_path,
        {
            "id": "s_mnt_priv",
            "kind": "epics_dir",
            "path": "specs/VAULT_STREAM",
            "scope_id": "mount:vault",
            "is_private": True,
        },
    )
    for v in (cs.ViewerContext.local_cli(), _super_vault_viewer()):
        res = cns_housekeep.run_housekeep(repo, mode="report", viewer=v)
        assert isinstance(res, dict)
        assert "EPIC_035_ST" not in json.dumps(res)
        plan = _call_mcp_tool(repo, "cns_housekeep_plan", {}, viewer=v)
        assert isinstance(plan, dict)
        assert "EPIC_035_ST" not in json.dumps(plan)


def test_r40_item_scope_and_frontmatter_local_private_and_conflict() -> None:
    assert cns_mcp._item_scope_for_row({"scope_id": "Mount:Vault"}) == "mount:vault"
    assert cns_mcp._item_scope_for_row({"scope_id": "Mount:Vault", "local_private": True}) == cns_mcp._SCOPE_CONFLICT
    assert cns_mcp._item_scope_for_row({"scope_id": "mount:vault", "is_private": "yes"}) == cns_mcp._SCOPE_CONFLICT
    assert cns_mcp._item_scope_for_row({"scope_id": "mount:vault", "visibility": "mount:other"}) == cns_mcp._SCOPE_CONFLICT
    assert cns_mcp._item_scope_for_row({"scope_id": "public", "local_private": True}) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_mcp._item_scope_for_row({"scope_id": cns_mcp._SCOPE_CONFLICT}) == cns_mcp._SCOPE_CONFLICT
    assert cns_mcp._item_scope_for_row({"scope_id": "public", "visibility": False}) == cs.SCOPE_PUBLIC

    assert cns_housekeep._scope_from_frontmatter({"scope_id": "Mount:Vault"}, cs) == "mount:vault"
    assert cns_housekeep._scope_from_frontmatter({"scope_id": "Mount:Vault", "local_private": True}, cs) == cs_git._SCOPE_CONFLICT
    assert cns_housekeep._scope_from_frontmatter({"scope_id": "mount:vault", "private": True}, cs) == cs_git._SCOPE_CONFLICT
    assert cns_housekeep._scope_from_frontmatter({"scope_id": "mount:vault", "is_private": "1"}, cs) == cs_git._SCOPE_CONFLICT
    assert cns_housekeep._scope_from_frontmatter({"scope_id": "public", "local_private": True}, cs) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_housekeep._scope_from_frontmatter({"visibility": "bogus_vis"}, cs) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_housekeep._scope_from_frontmatter({"scope_id": "mount:vault", "visibility": "bogus_vis"}, cs) == cs_git._SCOPE_CONFLICT
    assert cns_housekeep._scope_from_frontmatter({"scope_id": cs_git._SCOPE_CONFLICT}, cs) == cs_git._SCOPE_CONFLICT
