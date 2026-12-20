"""Regression tests for Round-41 P1-R41-1, P1-R41-2, and P2-R41-3 (cns_mcp & cns_housekeep).

Covers:
1. P1-R41-1:
   - ``cns_mcp._load_sidecar_scope_map`` and ``cns_housekeep._load_scope_and_storage_context``
     lowercase mixed-case ``"Mount:Vault"`` -> ``"mount:vault"`` (``ok=True``), validate
     with ``cs.is_valid_scope_id(v_low)``, reject invalid values like ``"mount:bad/scope"``
     (``ok=False`` / fail-closed ``_SCOPE_CONFLICT``), and reject traversal/NUL keys.
   - Live MCP ``cns_ready`` and ``cns_card_read`` do NOT leak ``Mount:Vault`` or
     ``mount:bad/scope`` sidecar-scoped epics/cards to ``ViewerContext.local_cli()``.
2. P1-R41-2:
   - ``cns_mcp._sanitize_reflex_items_list`` lowercases ``scope_id`` (preserving
     ``_SCOPE_CONFLICT``), honors ``local_private``/``is_private``/``visibility`` and
     ``_is_truthy_private_flag``, keeps ``private: True`` + ``scope_id: Mount:Vault``
     visible to ``v_vault``, and drops ``_SCOPE_CONFLICT`` (e.g. ``Mount:Vault`` +
     ``is_private``/``local_private``/``visibility: local_private``) for ALL viewers
     including ``v_vault`` and ``v_super_vault``.
   - ``cns_mcp._is_autopilot_record_private`` and ``_is_autopilot_record_oos_for_viewer``
     clamp ``scope_id``, ``visibility``, ``is_private``, ``local_private``, and ``private``
     via ``_clamp_boundary_scope``, honor ``_is_truthy_private_flag``, drop
     ``_SCOPE_CONFLICT`` for ALL viewers, and block explicit ``local_private`` entries
     even when anchored to a visible isolated card.
3. P2-R41-3:
   - ``private: "false"`` on public and ``Mount:Vault`` streams is NOT treated as truthy
     ``local_private`` in ``cns_mcp`` and ``cns_housekeep``.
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
import cns_storage as cs  # noqa: E402


def _viewer(scopes: set[str], label: str = "test") -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id=label, visible=frozenset(scopes))


V_PUBLIC = cs.ViewerContext.public_only()
V_LOCAL = cs.ViewerContext.local_cli()
V_VAULT = _viewer({"public", "repo_private", "mount:vault"}, "v_vault")
V_SUPER_VAULT = _viewer({"public", "repo_private", "local_private", "mount:vault"}, "v_super_vault")


def _make_sidecar_repo(
    tmp_path: Path,
    sidecar_map: dict[str, str],
    *,
    dir_name: str = ".cns-local",
    epic_id: str = "EPIC_040_SEC",
    card_id: str = "C1-SEC",
    secret_text: str = "TOP_SECRET_VAULT_TOKEN_R41",
) -> Path:
    repo = tmp_path / "repo"
    ep_dir = repo / "specs" / epic_id
    (ep_dir / "_cns").mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: Vault Sidecar Epic\nstatus: active\n---\n# {epic_id}\n",
        encoding="utf-8",
    )
    (ep_dir / f"{card_id}.md").write_text(
        f"---\nid: {card_id}\ntitle: Secret Card\nstatus: ready\n---\n{secret_text}\n",
        encoding="utf-8",
    )
    (ep_dir / "NOTE_SEC.md").write_text(f"{secret_text}\n", encoding="utf-8")
    sc_dir = repo / dir_name
    sc_dir.mkdir(parents=True, exist_ok=True)
    (sc_dir / "storage_scopes_default.json").write_text(
        json.dumps(sidecar_map),
        encoding="utf-8",
    )
    return repo


def _make_stream_repo(
    tmp_path: Path,
    stream_entry: dict[str, object],
    *,
    epic_id: str = "EPIC_042_ST",
    card_id: str = "C1-ST",
) -> Path:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    rel_dir = str(stream_entry.get("path") or f"specs/{epic_id}")
    ep_dir = repo / rel_dir
    (ep_dir / "_cns").mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: Stream Epic\nstatus: active\n---\n# {epic_id}\n",
        encoding="utf-8",
    )
    (ep_dir / f"{card_id}.md").write_text(
        f"---\nid: {card_id}\ntitle: Stream Card\nstatus: ready\n---\nbody\n",
        encoding="utf-8",
    )
    lines = ["streams:"]
    for k, v in stream_entry.items():
        if isinstance(v, bool):
            vs = "true" if v else "false"
        else:
            vs = json.dumps(v)
        lines.append(f"  - {k}: {vs}" if k == "id" else f"    {k}: {vs}")
    (repo / "cns" / "cns_repo_config.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return repo


def _call_mcp(server: cns_mcp.CnsMcpServer, tool: str, args: dict[str, object]) -> dict[str, object]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        }
    )
    return resp or {}


# ---------------------------------------------------------------------------
# P1-R41-1: Sidecar scope map normalization and fail-closed validation
# ---------------------------------------------------------------------------


def test_p1_r41_1_sidecar_mixed_case_normalizes_to_lowercase_mount_vault(tmp_path: Path) -> None:
    repo = _make_sidecar_repo(tmp_path, {"specs/EPIC_040_SEC": "Mount:Vault"})

    mcp_map, mcp_ok = cns_mcp._load_sidecar_scope_map(repo)
    assert mcp_ok is True
    assert mcp_map == {"specs/EPIC_040_SEC": "mount:vault"}

    hk_map, hk_ok, hk_err, _reg, _def = cns_housekeep._load_scope_and_storage_context(repo)
    assert hk_ok is True
    assert not hk_err
    assert hk_map == {"specs/EPIC_040_SEC": "mount:vault"}

    assert (
        cns_housekeep._resolve_epic_scope_id(repo, repo / "specs" / "EPIC_040_SEC")
        == "mount:vault"
    )


@pytest.mark.parametrize(
    "bad_sidecar",
    [
        {"specs/EPIC_040_SEC": "mount:bad/scope"},
        {"specs/EPIC_040_SEC": "Mount:Bad Space"},
        {"specs/./EPIC_040_SEC": "Mount:Vault"},
        {"specs/../EPIC_040_SEC": "Mount:Vault"},
        {"specs/EPIC_040_SEC\x00x": "Mount:Vault"},
    ],
)
def test_p1_r41_1_sidecar_invalid_value_or_key_fails_closed(
    tmp_path: Path, bad_sidecar: dict[str, str]
) -> None:
    repo = _make_sidecar_repo(tmp_path, bad_sidecar)

    mcp_map, mcp_ok = cns_mcp._load_sidecar_scope_map(repo)
    assert mcp_ok is False
    assert mcp_map == {}

    hk_map, hk_ok, _hk_err, _reg, _def = cns_housekeep._load_scope_and_storage_context(repo)
    assert hk_ok is False
    assert hk_map == {}

    assert (
        cns_housekeep._resolve_epic_scope_id(repo, repo / "specs" / "EPIC_040_SEC")
        == cns_housekeep._SCOPE_CONFLICT
    )


def test_p1_r41_1_dual_sidecar_mixed_case_conflict_clamps_to_sentinel(tmp_path: Path) -> None:
    repo = _make_sidecar_repo(tmp_path, {"specs/EPIC_040_SEC": "Mount:Vault"}, dir_name=".cns-local")
    eos_dir = repo / ".eos-local"
    eos_dir.mkdir(parents=True, exist_ok=True)
    (eos_dir / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_040_SEC": "Mount:Other"}),
        encoding="utf-8",
    )

    mcp_map, mcp_ok = cns_mcp._load_sidecar_scope_map(repo)
    assert mcp_ok is True
    assert mcp_map["specs/EPIC_040_SEC"] == cns_mcp._SCOPE_CONFLICT

    hk_map, hk_ok, _err, _reg, _def = cns_housekeep._load_scope_and_storage_context(repo)
    assert hk_ok is True
    assert hk_map["specs/EPIC_040_SEC"] == cns_housekeep._SCOPE_CONFLICT


@pytest.mark.parametrize("sidecar_val", ["Mount:Vault", "mount:bad/scope"])
def test_p1_r41_1_live_mcp_ready_and_card_read_do_not_leak_to_local_cli(
    tmp_path: Path, sidecar_val: str
) -> None:
    secret = "TOP_SECRET_VAULT_TOKEN_R41"
    repo = _make_sidecar_repo(
        tmp_path, {"specs/EPIC_040_SEC": sidecar_val}, secret_text=secret
    )
    server = cns_mcp.CnsMcpServer(repo, profile="owner_readonly", viewer=V_LOCAL)

    ready_res = _call_mcp(server, "cns_ready", {"exclude_private": False})
    assert secret not in json.dumps(ready_res)
    assert "EPIC_040_SEC" not in json.dumps(ready_res)

    card_res = _call_mcp(
        server, "cns_card_read", {"epic": "EPIC_040_SEC", "card_id": "C1-SEC", "exclude_private": False}
    )
    assert secret not in json.dumps(card_res)


# ---------------------------------------------------------------------------
# P1-R41-2: Reflex & autopilot record filters (mixed-case, flags, conflicts)
# ---------------------------------------------------------------------------


def _reflex_filter(
    server: cns_mcp.CnsMcpServer,
    items: list[dict[str, object]],
    *,
    viewer: cs.ViewerContext | None,
    exclude_private: bool = True,
    use_binary_priv_sets: bool | None = None,
    vis_iso_anchors: tuple[set[str], list[str], set[str], set[str]] | None = None,
) -> list[str]:
    sec_ctx = {"multi_user": False, "local_handle": "", "team_cfg": {}}
    out = cns_mcp._sanitize_reflex_items_list(
        server,
        items,
        exclude_private=exclude_private,
        sec_ctx=sec_ctx,
        private_epic_names=set(),
        private_rel_prefixes=[],
        viewer=viewer,
        use_binary_priv_sets=use_binary_priv_sets,
        vis_iso_anchors=vis_iso_anchors,
    )
    return [str(r.get("dedup_key")) for r in out]


def test_p1_r41_2_sanitize_reflex_items_mixed_case_flags_and_conflicts(tmp_path: Path) -> None:
    repo = tmp_path / "rx"
    repo.mkdir()
    server = cns_mcp.CnsMcpServer(repo, profile="owner_readonly")

    items: list[dict[str, object]] = [
        {"dedup_key": "k-mv-priv", "scope_id": "Mount:Vault", "private": True},
        {
            "dedup_key": "k-mv-str-false",
            "scope_id": "Mount:Vault",
            "private": "false",
            "is_private": "false",
            "local_private": "false",
        },
        {"dedup_key": "k-pub-str-false", "scope_id": "public", "private": "false"},
        {"dedup_key": "k-conf-lp", "scope_id": "Mount:Vault", "local_private": True},
        {"dedup_key": "k-conf-ip", "scope_id": "Mount:Vault", "is_private": True},
        {"dedup_key": "k-conf-vis", "scope_id": "Mount:Vault", "visibility": "local_private"},
        {"dedup_key": "k-bad-sc", "scope_id": "mount:bad/scope"},
        {"dedup_key": "k-sentinel", "scope_id": cns_mcp._SCOPE_CONFLICT},
        {"dedup_key": "k-vis-lp", "visibility": "local_private"},
        {"dedup_key": "k-vis-priv", "visibility": "private"},
        {"dedup_key": "k-vis-int", "visibility": "internal"},
        {"dedup_key": "k-vis-unk", "visibility": "mystery_tier"},
        {"dedup_key": "k-vis-rp", "visibility": "repo_private"},
        {"dedup_key": "k-vis-mv", "visibility": "Mount:Vault"},
        {
            "dedup_key": "k-anchor-lp",
            "epic_id": "EPIC_010_ST",
            "card_uid": "EPIC_010_ST/C-ST",
            "local_private": True,
        },
    ]
    anchors = ({"EPIC_010_ST"}, ["specs/EPIC_010_ST"], {"EPIC_010_ST/C-ST"}, {"C-ST"})

    got_vault = _reflex_filter(
        server, items, viewer=V_VAULT, exclude_private=True, use_binary_priv_sets=False, vis_iso_anchors=anchors
    )
    assert "k-mv-priv" in got_vault
    assert "k-mv-str-false" in got_vault
    assert "k-pub-str-false" in got_vault
    assert "k-vis-mv" in got_vault
    assert "k-vis-rp" in got_vault
    for blocked in (
        "k-conf-lp",
        "k-conf-ip",
        "k-conf-vis",
        "k-bad-sc",
        "k-sentinel",
        "k-vis-lp",
        "k-vis-priv",
        "k-vis-int",
        "k-vis-unk",
        "k-anchor-lp",
    ):
        assert blocked not in got_vault, f"{blocked} leaked to v_vault"

    got_super = _reflex_filter(
        server, items, viewer=V_SUPER_VAULT, exclude_private=False, use_binary_priv_sets=False
    )
    for blocked in ("k-conf-lp", "k-conf-ip", "k-conf-vis", "k-bad-sc", "k-sentinel"):
        assert blocked not in got_super, f"{blocked} leaked to v_super_vault"
    assert "k-mv-priv" in got_super
    assert "k-vis-lp" in got_super

    got_public = _reflex_filter(
        server, items, viewer=V_PUBLIC, exclude_private=True, use_binary_priv_sets=True
    )
    assert got_public == ["k-pub-str-false"]

    got_local = _reflex_filter(
        server, items, viewer=V_LOCAL, exclude_private=False, use_binary_priv_sets=False
    )
    assert "k-pub-str-false" in got_local
    assert "k-vis-rp" in got_local
    assert "k-vis-lp" in got_local
    for blocked in (
        "k-mv-priv",
        "k-mv-str-false",
        "k-vis-mv",
        "k-conf-lp",
        "k-conf-ip",
        "k-conf-vis",
        "k-bad-sc",
        "k-sentinel",
    ):
        assert blocked not in got_local, f"{blocked} leaked to local_cli"

    got_none = _reflex_filter(server, items, viewer=None, exclude_private=False, use_binary_priv_sets=False)
    for blocked in ("k-conf-lp", "k-conf-ip", "k-conf-vis", "k-bad-sc", "k-sentinel"):
        assert blocked not in got_none, f"{blocked} leaked when viewer=None"


def test_p1_r41_2_autopilot_record_filters_mixed_case_flags_and_conflicts() -> None:
    anchors = ({"EPIC_010_ST"}, ["specs/EPIC_010_ST"], {"EPIC_010_ST/C-ST"}, {"C-ST"})

    def _oos(rec: dict[str, object], viewer: cs.ViewerContext, *, check_priv: bool = False) -> bool:
        return cns_mcp._is_autopilot_record_oos_for_viewer(
            rec,
            eff_viewer=viewer,
            oos_epic_names=set(),
            oos_rel_prefixes=[],
            oos_card_uids=set(),
            oos_only_card_ids=set(),
            check_is_private_flag=check_priv,
            vis_iso_anchors=anchors,
        )

    # Mixed-case Mount:Vault visible only to vault-cleared viewers
    rec_mv = {"scope_id": "Mount:Vault"}
    assert _oos(rec_mv, V_VAULT) is False
    assert _oos(rec_mv, V_SUPER_VAULT) is False
    assert _oos(rec_mv, V_LOCAL) is True
    assert _oos(rec_mv, V_PUBLIC) is True

    # String "false" flags are NOT treated as truthy private
    rec_mv_false = {
        "scope_id": "Mount:Vault",
        "private": "false",
        "is_private": "false",
        "local_private": "false",
    }
    assert _oos(rec_mv_false, V_VAULT) is False
    assert _oos(rec_mv_false, V_LOCAL) is True

    rec_pub_false = {
        "scope_id": "public",
        "private": "false",
        "is_private": "false",
        "local_private": "false",
    }
    assert (
        cns_mcp._is_autopilot_record_private(
            rec_pub_false, set(), [], set(), set(), check_is_private_flag=True
        )
        is False
    )
    assert _oos(rec_pub_false, V_PUBLIC, check_priv=True) is False

    # Cross-boundary conflicts dropped for ALL viewers, even check_is_private_flag=False
    for conflict_rec in (
        {"scope_id": "Mount:Vault", "local_private": True},
        {"scope_id": "Mount:Vault", "is_private": True},
        {"scope_id": "Mount:Vault", "private": True},
        {"scope_id": "Mount:Vault", "visibility": "local_private"},
        {"scope_id": "mount:bad/scope"},
    ):
        assert (
            cns_mcp._is_autopilot_record_private(
                conflict_rec, set(), [], set(), set(), check_is_private_flag=False
            )
            is True
        )
        for v in (V_PUBLIC, V_LOCAL, V_VAULT, V_SUPER_VAULT):
            assert _oos(conflict_rec, v, check_priv=False) is True

    # Visibility tiers and unknown non-public visibility -> local_private
    for lp_rec in (
        {"visibility": "local_private"},
        {"visibility": "private"},
        {"visibility": "internal"},
        {"visibility": "mystery_tier"},
    ):
        assert (
            cns_mcp._is_autopilot_record_private(
                lp_rec, set(), [], set(), set(), check_is_private_flag=True
            )
            is True
        )
        assert _oos(lp_rec, V_PUBLIC) is True
        assert _oos(lp_rec, V_VAULT) is True
        assert _oos(lp_rec, V_SUPER_VAULT) is False

    assert _oos({"visibility": "repo_private"}, V_PUBLIC) is True
    assert _oos({"visibility": "repo_private"}, V_LOCAL) is False
    assert _oos({"visibility": "Mount:Vault"}, V_VAULT) is False
    assert _oos({"visibility": "Mount:Vault"}, V_LOCAL) is True

    # Anchored record with explicit local_private: True must NOT leak to v_vault
    rec_anchor_lp = {
        "epic_id": "EPIC_010_ST",
        "card_uid": "EPIC_010_ST/C-ST",
        "local_private": True,
    }
    assert _oos(rec_anchor_lp, V_VAULT) is True
    assert _oos(rec_anchor_lp, V_PUBLIC) is True


# ---------------------------------------------------------------------------
# P2-R41-3: private: "false" on streams is NOT treated as truthy local_private
# ---------------------------------------------------------------------------


def test_p2_r41_3_stream_private_string_false_public_and_mount_vault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cns_privacy  # noqa: PLC0415

    # Isolate cns_mcp / cns_housekeep checks from unmerged cns_privacy raw-bool sites
    # (fixed separately on vfix41-a's branch in commit 8132b03).
    monkeypatch.setattr(cns_privacy, "is_epic_in_private_stream", lambda *a, **kw: False)
    monkeypatch.setattr(cns_privacy, "list_private_streams", lambda *a, **kw: [])

    pub_stream = {
        "id": "s_pub_false",
        "kind": "epics_dir",
        "path": "specs/EPIC_042_ST",
        "visibility": "public",
        "private": "false",
    }
    pub_repo = _make_stream_repo(tmp_path / "pub", pub_stream)
    monkeypatch.setattr(cns_privacy, "_load_all_configured_streams", lambda *a, **kw: [pub_stream])
    ep_priv, ep_scope = cns_mcp._epic_scope_info(pub_repo, pub_repo / "specs" / "EPIC_042_ST")
    assert ep_priv is False
    assert ep_scope == cs.SCOPE_PUBLIC
    assert (
        cns_housekeep._resolve_epic_scope_id(
            pub_repo, pub_repo / "specs" / "EPIC_042_ST", configured_streams=[pub_stream]
        )
        == cs.SCOPE_PUBLIC
    )
    priv_names, _priv_rels, _priv_dirs = cns_mcp._collect_private_epic_scope(pub_repo)
    assert "EPIC_042_ST" not in priv_names

    mv_stream = {
        "id": "s_mv_false",
        "kind": "epics_dir",
        "path": "specs/EPIC_042_ST",
        "scope_id": "Mount:Vault",
        "private": "false",
    }
    mv_repo = _make_stream_repo(tmp_path / "mv", mv_stream)
    monkeypatch.setattr(cns_privacy, "_load_all_configured_streams", lambda *a, **kw: [mv_stream])
    mv_priv, mv_scope = cns_mcp._epic_scope_info(mv_repo, mv_repo / "specs" / "EPIC_042_ST")
    assert mv_priv is True
    assert mv_scope == "mount:vault"
    assert (
        cns_housekeep._resolve_epic_scope_id(
            mv_repo, mv_repo / "specs" / "EPIC_042_ST", configured_streams=[mv_stream]
        )
        == "mount:vault"
    )
    hk_oos = cns_housekeep._collect_scope_visibility_index(mv_repo, V_VAULT)
    assert "s_mv_false" not in hk_oos["out_of_scope_ids"]
    hk_priv_ids, _hk_priv_rels = cns_housekeep._collect_private_scope(mv_repo)
    assert "s_mv_false" not in hk_priv_ids
