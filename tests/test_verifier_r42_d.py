"""Regression tests for Round-42 verifier fixes (P2-R42-1 & P2-R42-2).

Covers:
1. P2-R42-1:
   - ``cns_privacy._load_all_configured_streams_uncached`` normalizes ``private``,
     ``is_private``, and ``local_private`` string/int flags to real ``bool`` values
     so non-empty ``"false"`` is never treated as truthy downstream.
   - Live repro with ``s_pub`` (``private: "false"``) and ``s_vault``
     (``scope_id: Mount:Vault``, ``private: "false"``) across
     ``streams.collect_repo_snapshot`` and live MCP ``cns_overview`` for
     ``public_only``, ``v_vault``, and ``v_super``.
   - Truthy private flag parsing in ``cns_digest``, ``cns_backlog``,
     ``cns_autopilot_kernel``, ``cns_recall``, and ``cns_preflight``.
2. P2-R42-2:
   - ``cns_recall._PolicyScopedStore._read_frontmatter_text_for_key`` preserves
     ``reason="scope_conflict"`` when raising ``ArtifactLockedError`` from ``Locked``.
   - ``cns_recall._PolicyScopedStore._narrow_policy_scope`` returns ``_SCOPE_CONFLICT``
     (never clamps to ``local_private``) on ``ArtifactLockedError(reason="scope_conflict")``.
   - ``cns_recall._extract_locked_local_scope_for_indexer`` returns ``None`` on
     ``Locked(reason="scope_conflict")``.
   - Live ``cns_recall`` indexing & query hide a ``scope_conflict`` card from both
     ``ViewerContext.local_cli()`` and ``v_super``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

FRAMEWORK_DIR = Path(__file__).resolve().parent.parent / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_autopilot_kernel
import cns_backlog
import cns_digest
import cns_mcp
import cns_preflight
import cns_privacy
import cns_recall
import cns_storage
import cns_storage_git
import streams


_CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_epic(
    epic_dir: Path,
    epic_id: str,
    title: str,
    *,
    epic_extra_fm: str = "",
    card_id: str = "C-001",
    card_title: str = "Sample card",
    card_extra_fm: str = "",
    card_body: str = "Sample body content.\n",
) -> Path:
    _write_text(
        epic_dir / "_cns" / "EPIC.md",
        f"---\nid: {epic_id}\ntitle: {title}\nstatus: active\n{epic_extra_fm}---\n\n# {title}\n",
    )
    card_path = epic_dir / "_cns" / "work" / f"{card_id}.md"
    _write_text(
        card_path,
        f"---\nid: {card_id}\ntitle: {card_title}\nstatus: todo\n{card_extra_fm}---\n\n{card_body}",
    )
    return card_path


def _make_viewer(viewer_id: str, scopes: set[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id=viewer_id, visible=frozenset(scopes))


def _make_r42_streams_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo_r42_streams"
    repo.mkdir()
    _write_text(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "streams:\n"
            "  - id: s_pub\n"
            "    kind: epics_dir\n"
            "    path: specs/PUB_ST\n"
            '    private: "false"\n'
            "  - id: s_vault\n"
            "    kind: epics_dir\n"
            "    path: specs/VAULT_ST\n"
            "    scope_id: Mount:Vault\n"
            '    private: "false"\n'
        ),
    )
    _write_epic(repo / "specs" / "PUB_ST" / "EPIC_001_PUB", "EPIC_001_PUB", "Public Stream Epic")
    _write_epic(repo / "specs" / "VAULT_ST" / "EPIC_002_VLT", "EPIC_002_VLT", "Vault Stream Epic")
    return repo


# ---------------------------------------------------------------------------
# P2-R42-1 tests
# ---------------------------------------------------------------------------


def test_load_all_configured_streams_normalizes_private_flags(tmp_path: Path) -> None:
    repo = tmp_path / "repo_norm"
    repo.mkdir()
    _write_text(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "streams:\n"
            "  - id: s_false\n"
            "    kind: epics_dir\n"
            "    path: specs/FALSE\n"
            '    private: "false"\n'
            '    is_private: "no"\n'
            '    local_private: "0"\n'
            "  - id: s_true\n"
            "    kind: epics_dir\n"
            "    path: specs/TRUE\n"
            '    private: "yes"\n'
            '    is_private: "1"\n'
            '    local_private: "true"\n'
        ),
    )
    loaded = {s["id"]: s for s in cns_privacy._load_all_configured_streams_uncached(repo)}
    assert loaded["s_false"]["private"] is False
    assert loaded["s_false"]["is_private"] is False
    assert loaded["s_false"]["local_private"] is False
    assert loaded["s_true"]["private"] is True
    assert loaded["s_true"]["is_private"] is True
    assert loaded["s_true"]["local_private"] is True


def test_streams_snapshot_and_mcp_overview_respect_string_false_private(tmp_path: Path) -> None:
    repo = _make_r42_streams_repo(tmp_path)
    v_pub = cns_storage.ViewerContext.public_only()
    v_vault = _make_viewer("vault", {"public", "repo_private", "mount:vault"})
    v_super = _make_viewer("super", {"public", "repo_private", "local_private", "mount:vault"})

    pub_epics = [
        e.get("id") or e.get("epic_id")
        for e in streams.collect_repo_snapshot(repo, viewer=v_pub)["epics"]
    ]
    assert "EPIC_001_PUB" in pub_epics
    assert "EPIC_002_VLT" not in pub_epics

    vault_epics = [
        e.get("id") or e.get("epic_id")
        for e in streams.collect_repo_snapshot(repo, viewer=v_vault)["epics"]
    ]
    assert "EPIC_002_VLT" in vault_epics

    super_epics = [
        e.get("id") or e.get("epic_id")
        for e in streams.collect_repo_snapshot(repo, viewer=v_super)["epics"]
    ]
    assert "EPIC_001_PUB" in super_epics
    assert "EPIC_002_VLT" in super_epics

    # Live MCP cns_overview as public_only includes EPIC_001_PUB and hides EPIC_002_VLT.
    server = cns_mcp.EosMcpServer(repo, viewer=v_pub)
    res = cns_mcp._tool_overview(server, {"lite": True})
    mcp_epics = [e.get("id") or e.get("epic_id") for e in res.get("epics", [])]
    assert "EPIC_001_PUB" in mcp_epics
    assert "EPIC_002_VLT" not in mcp_epics


def test_sibling_modules_treat_string_false_private_as_false(tmp_path: Path) -> None:
    repo = tmp_path / "repo_siblings"
    repo.mkdir()
    _write_text(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "streams:\n"
            "  - id: s_pub\n"
            "    kind: epics_dir\n"
            "    path: specs/PUB_ST\n"
            '    private: "false"\n'
            "  - id: s_priv\n"
            "    kind: epics_dir\n"
            "    path: specs/PRIV_ST\n"
            '    private: "true"\n'
        ),
    )
    _write_text(
        repo / ".cns-local" / "cns_local_streams.yaml",
        (
            "streams:\n"
            "  - id: s_local_open\n"
            "    kind: epics_dir\n"
            "    path: specs/LOCAL_OPEN\n"
            '    private: "false"\n'
            "  - id: s_local_default\n"
            "    kind: epics_dir\n"
            "    path: specs/LOCAL_DEF\n"
        ),
    )
    pub_ep = repo / "specs" / "PUB_ST" / "EPIC_001_PUB"
    priv_ep = repo / "specs" / "PRIV_ST" / "EPIC_002_PRIV"
    _write_epic(pub_ep, "EPIC_001_PUB", "Public")
    _write_epic(priv_ep, "EPIC_002_PRIV", "Private")

    # cns_digest
    priv_ids, _priv_prefixes = cns_digest._collect_private_stream_prefixes(repo)
    assert "s_pub" not in priv_ids
    assert "s_local_open" not in priv_ids
    assert "s_priv" in priv_ids
    assert "s_local_default" in priv_ids
    assert cns_digest._is_card_private({"private": "false"}, private_stream_ids=set()) is False
    assert cns_digest._is_card_private({"private": "true"}, private_stream_ids=set()) is True

    # cns_backlog
    pub_lp, _rp, _vis, _sc = cns_backlog._resolve_owning_stream_scope(
        SimpleNamespace(root=pub_ep), repo_root=repo
    )
    priv_lp, _rp2, _vis2, _sc2 = cns_backlog._resolve_owning_stream_scope(
        SimpleNamespace(root=priv_ep), repo_root=repo
    )
    assert pub_lp is False
    assert priv_lp is True

    # cns_autopilot_kernel
    assert cns_autopilot_kernel._is_private_record({"is_private": "false"}) is False
    assert cns_autopilot_kernel._is_private_record({"is_private": "true"}) is True

    # cns_preflight
    assert cns_preflight._is_meta_private({"private": "false"}) is False
    assert cns_preflight._is_meta_private({"private": "true"}) is True
    assert cns_preflight._resolve_scope_from_meta({"private": "false"}, fallback_scope="public") == "public"
    assert cns_preflight._resolve_scope_from_meta({"private": "true"}, fallback_scope="public") == "local_private"


def test_streams_builtin_inbox_normalizes_string_false_private(tmp_path: Path) -> None:
    repo = tmp_path / "repo_inbox"
    repo.mkdir()
    out = streams._ensure_builtin_inbox_stream_first(
        [{"id": "inbox", "kind": "triage_inbox", "private": "false"}],
        repo,
    )
    assert out[0]["private"] is False


# ---------------------------------------------------------------------------
# P2-R42-2 tests
# ---------------------------------------------------------------------------


class _ConflictInnerStore:
    def __init__(self, *, reason: str = "scope_conflict", scope_id: str = "local_private") -> None:
        self._reason = reason
        self._scope_id = scope_id

    def capabilities(self) -> Any:
        return cns_storage.Capabilities(backend_id="custom_nonposix")

    def read(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> Any:
        return cns_storage.Locked(ref=ref, scope_id=self._scope_id, reason=self._reason)

    def stat(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> Any:
        return cns_storage.Locked(ref=ref, scope_id=self._scope_id, reason=self._reason)


def test_policy_scoped_store_preserves_scope_conflict_from_locked_read(tmp_path: Path) -> None:
    repo = tmp_path / "repo_conflict_store"
    repo.mkdir()
    inner = _ConflictInnerStore(reason="scope_conflict", scope_id="local_private")
    store = cns_recall._SidecarNarrowingStoreWrapper(
        inner,
        repo_root=repo,
        mount_root_path=None,
        scope_map={},
        sidecar_ok=True,
    )
    ref = cns_storage.ObjRef(backend="custom_nonposix", mount="custom", logical_key="work/C-CONF.md")
    viewer = _make_viewer("super", {"public", "repo_private", "local_private", "mount:vault"})

    with pytest.raises(cns_storage.ArtifactLockedError) as exc_info:
        store._read_frontmatter_text_for_key("work/C-CONF.md", entry_ref=ref, viewer=viewer)
    assert exc_info.value.reason == "scope_conflict"

    eff_sc = store._narrow_policy_scope(
        "work/C-CONF.md",
        "local_private",
        entry_ref=ref,
        viewer=viewer,
    )
    assert eff_sc == _CONFLICT


def test_extract_locked_local_scope_for_indexer_returns_none_on_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo_idx_conflict"
    repo.mkdir()
    card = _write_epic(
        repo / "specs" / "EPIC_001_C",
        "EPIC_001_C",
        "Conflict Epic",
        card_id="C-CONF",
        card_extra_fm="scope_id: mount:vault\nlocal_private: true\n",
    )
    fake_prov = SimpleNamespace(
        capabilities=lambda: SimpleNamespace(backend_id=cns_storage.DEFAULT_BACKEND),
        stat=lambda ref, viewer: cns_storage.Locked(
            ref=ref, scope_id="local_private", reason="scope_conflict"
        ),
    )
    fake_reg = SimpleNamespace(
        to_ref=lambda p, repo_root, for_write: cns_storage.ObjRef(
            mount=cns_storage.DEFAULT_MOUNT, logical_key="specs/EPIC_001_C/_cns/work/C-CONF.md"
        ),
        get_provider=lambda mount: fake_prov,
    )
    assert cns_recall._extract_locked_local_scope_for_indexer(repo, card, registry=fake_reg) is None


def test_cns_recall_hides_scope_conflict_card_from_local_cli_and_super(tmp_path: Path) -> None:
    repo = tmp_path / "repo_recall_conflict"
    repo.mkdir()
    _write_epic(
        repo / "specs" / "EPIC_001_MIX",
        "EPIC_001_MIX",
        "Mixed Scope Epic",
        card_id="C-PUB",
        card_title="Visible public card",
        card_body="PUBLIC_SENTINEL_TOKEN_R42\n",
    )
    _write_epic(
        repo / "specs" / "EPIC_002_VLT",
        "EPIC_002_VLT",
        "Vault Scope Epic",
        epic_extra_fm="scope_id: mount:vault\n",
        card_id="C-CONF",
        card_title="Conflicting scope card",
        card_extra_fm="scope_id: local_private\n",
        card_body="CONFLICT_SENTINEL_TOKEN_R42\n",
    )
    _write_text(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_001_MIX/_cns/work/C-SC.md": "mount:alpha"}),
    )
    _write_text(
        repo / "specs" / "EPIC_001_MIX" / "_cns" / "work" / "C-SC.md",
        (
            "---\n"
            "id: C-SC\n"
            "title: Sidecar conflicting card\n"
            "status: todo\n"
            "scope_id: mount:beta\n"
            "---\n\n"
            "SIDECAR_CONFLICT_SENTINEL_R42\n"
        ),
    )

    cns_recall.build_or_refresh_recall_index(repo, force=True)

    v_cli = cns_storage.ViewerContext.local_cli()
    v_super = _make_viewer(
        "super",
        {"public", "repo_private", "local_private", "mount:vault", "mount:alpha", "mount:beta"},
    )

    for token, card_id in (
        ("CONFLICT_SENTINEL_TOKEN_R42", "C-CONF"),
        ("SIDECAR_CONFLICT_SENTINEL_R42", "C-SC"),
    ):
        for label, viewer in (("local_cli", v_cli), ("super", v_super)):
            res = cns_recall.query_recall(
                repo,
                token,
                viewer=viewer,
                exclude_private=False,
            )
            assert res["meta"]["total_hits"] == 0, f"leaked hit count to {label}: {res}"
            payload = json.dumps({k: v for k, v in res.items() if k != "query"})
            assert token not in payload, f"leaked {token} to {label}"
            assert card_id not in payload, f"conflict card id {card_id} leaked to {label}"

    pub_res = cns_recall.query_recall(
        repo,
        "PUBLIC_SENTINEL_TOKEN_R42",
        viewer=v_cli,
        exclude_private=False,
    )
    assert pub_res["meta"]["total_hits"] >= 1
    pub_payload = json.dumps({k: v for k, v in pub_res.items() if k != "query"})
    assert "PUBLIC_SENTINEL_TOKEN_R42" in pub_payload or "C-PUB" in pub_payload
