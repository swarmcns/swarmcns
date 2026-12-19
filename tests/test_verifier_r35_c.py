"""Regression tests for Round-35 finding P1-R35-3 (cross-boundary _SCOPE_CONFLICT fail-closed)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_autopilot_kernel  # noqa: E402
import cns_backlog  # noqa: E402
import cns_replay  # noqa: E402
import cns_site  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402
import epic  # noqa: E402

_CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _invoke_get(srv, target: str) -> tuple[int, str]:
    buf = io.BytesIO()

    class _FakeSocket:
        def makefile(self, mode: str, *args, **kwargs):
            if "r" in mode:
                return io.BytesIO(
                    f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii")
                )
            return buf

        def sendall(self, data: bytes) -> None:
            buf.write(data)

        def close(self) -> None:
            pass

    srv.RequestHandlerClass(_FakeSocket(), ("127.0.0.1", 50000), srv)
    raw = buf.getvalue().decode("utf-8", errors="replace")
    head, _, body = raw.partition("\r\n\r\n")
    status = int(head.splitlines()[0].split()[1])
    return status, body


def _make_conflict_repo(
    base: Path,
    *,
    stream_extra_yaml: str = "    scope_id: mount:other\n",
    stream_visibility: str = "mount:vault",
    team_name: str = "vault_secret_team",
    epic_extra_fm: str = "",
) -> tuple[Path, Path, Path]:
    repo = base / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: vault_stream\n"
            "    path: specs/EPIC_030_STI\n"
            f"    visibility: {stream_visibility}\n"
            f"{stream_extra_yaml}"
        ),
    )
    ep_dir = repo / "specs" / "EPIC_030_STI"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_030_STI\n"
            "title: Secret Vault Epic\n"
            "status: active\n"
            f"team: {team_name}\n"
            f"{epic_extra_fm}"
            "---\n"
            "# EPIC_030_STI\n"
        ),
    )
    card_p = _write(
        ep_dir / "_cns" / "work" / "S1-STI.md",
        (
            "---\n"
            "id: S1-STI\n"
            "title: S1-STI Vault Card\n"
            "status: ready\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "---\n"
            "CARD_CONFLICT_TOK_R35C\n"
        ),
    )
    return repo, ep_dir, card_p


class _AllowAllMockViewer:
    """Pathological viewer whose .can_see always returns True to verify explicit _SCOPE_CONFLICT guard."""

    is_static_export = False
    visible = frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"})

    def can_see(self, scope_id: object) -> bool:
        return True

    def restrict(self, **kwargs):
        return self


@pytest.mark.parametrize(
    "label,stream_extra_yaml",
    [
        ("scope_id_conflict", "    scope_id: mount:other\n"),
        ("private_true_conflict", "    private: true\n"),
    ],
)
def test_r35_3_live_api_state_hides_conflicting_epic_team_from_local_cli(
    tmp_path: Path, label: str, stream_extra_yaml: str
) -> None:
    """Live repro 1: GET /api/state never leaks orchestration.teams for conflicting stream to local_cli."""
    repo, ep_dir, card_p = _make_conflict_repo(
        tmp_path / label,
        stream_extra_yaml=stream_extra_yaml,
    )
    assert cns_site._resolve_epic_stream_scope(
        repo, ep_dir, {"visibility": "public", "team": "vault_secret_team"}
    ) == (True, _CONFLICT)

    viewers = [
        ("public", cs.ViewerContext.public_only()),
        ("local_cli", cs.ViewerContext.local_cli()),
        ("vault", cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))),
        ("other", cs.ViewerContext(viewer_id="other", visible=frozenset({"public", "mount:other"}))),
    ]
    for v_label, viewer in viewers:
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            status, body = _invoke_get(srv, "/api/state")
            assert status == 200, (label, v_label, status, body)
            assert "vault_secret_team" not in body, (label, v_label, body)
            assert "EPIC_030_STI" not in body, (label, v_label, body)
            assert "CARD_CONFLICT_TOK_R35C" not in body, (label, v_label, body)
            payload = json.loads(body)
            teams = (payload.get("orchestration") or {}).get("teams") or []
            assert not any(
                t.get("name") == "vault_secret_team" or "EPIC_030_STI" in (t.get("epics") or [])
                for t in teams
            ), (label, v_label, teams)

            doc_status, doc_body = _invoke_get(
                srv, "/api/doc?path=specs/EPIC_030_STI/_cns/work/S1-STI.md"
            )
            assert doc_status in (403, 404), (label, v_label, doc_status, doc_body)
            assert "CARD_CONFLICT_TOK_R35C" not in doc_body, (label, v_label, doc_body)
        finally:
            srv.server_close()

    # Non-conflicting control: valid mount:vault stream still visible to mount:vault viewer
    repo_ok, ep_ok, _ = _make_conflict_repo(
        tmp_path / f"{label}_ok",
        stream_extra_yaml="",
    )
    assert cns_site._resolve_epic_stream_scope(
        repo_ok, ep_ok, {"visibility": "public", "team": "vault_secret_team"}
    ) == (False, "mount:vault")
    v_vault_ok = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))
    orch_ok = cns_site._collect_orchestration_snapshot(repo_ok, epic_mod=epic, viewer=v_vault_ok)
    assert any(t.get("name") == "vault_secret_team" for t in (orch_ok.get("teams") or []))
    srv_ok = cns_site.create_live_server(repo_ok, port=0, viewer=v_vault_ok)
    try:
        doc_ok_st, doc_ok_body = _invoke_get(
            srv_ok, "/api/doc?path=specs/EPIC_030_STI/_cns/work/S1-STI.md"
        )
        assert doc_ok_st == 200 and "CARD_CONFLICT_TOK_R35C" in doc_ok_body
    finally:
        srv_ok.server_close()
    assert card_p.is_file()


def test_r35_3_filter_quarantined_cards_drops_conflict_uids_for_all_viewers(tmp_path: Path) -> None:
    """Live repro 2: _filter_quarantined_cards_for_viewer drops conflicting-epic UIDs even when card is None."""
    repo, ep_dir, _ = _make_conflict_repo(
        tmp_path / "conflict",
        stream_extra_yaml="    scope_id: mount:other\n",
    )
    # S2-ARCH intentionally does NOT exist in work/ (exercises card is None path)
    uids = ["EPIC_030_STI/S2-ARCH", "EPIC_030_STI/S1-STI"]
    viewers = [
        cs.ViewerContext.public_only(),
        cs.ViewerContext.local_cli(),
        cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"})),
        cs.ViewerContext(viewer_id="other", visible=frozenset({"public", "mount:other"})),
        _AllowAllMockViewer(),
    ]
    for viewer in viewers:
        kept_site = cns_site._filter_quarantined_cards_for_viewer(repo, uids, viewer=viewer)
        assert kept_site == [], (viewer, kept_site)
        kept_kern = cns_autopilot_kernel._filter_quarantined_cards_for_viewer(repo, uids, viewer=viewer)
        assert kept_kern == [], (viewer, kept_kern)

    # Also verify fallback path in cns_autopilot_kernel without backlog helper
    orig_fn = cns_backlog._resolve_epic_effective_scope
    try:
        delattr(cns_backlog, "_resolve_epic_effective_scope")
        for viewer in viewers:
            kept_fb = cns_autopilot_kernel._filter_quarantined_cards_for_viewer(repo, uids, viewer=viewer)
            assert kept_fb == [], (viewer, kept_fb)
    finally:
        cns_backlog._resolve_epic_effective_scope = orig_fn

    # Non-conflicting control: valid mount:vault stream visible to cleared mount:vault viewer
    repo_ok, _, _ = _make_conflict_repo(
        tmp_path / "ok",
        stream_extra_yaml="",
    )
    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))
    v_cli = cs.ViewerContext.local_cli()
    assert cns_site._filter_quarantined_cards_for_viewer(repo_ok, ["EPIC_030_STI/S1-STI"], viewer=v_vault) == [
        "EPIC_030_STI/S1-STI"
    ]
    assert cns_site._filter_quarantined_cards_for_viewer(repo_ok, ["EPIC_030_STI/S1-STI"], viewer=v_cli) == []
    assert (
        cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo_ok, ["EPIC_030_STI/S1-STI"], viewer=v_vault
        )
        == ["EPIC_030_STI/S1-STI"]
    )
    assert (
        cns_autopilot_kernel._filter_quarantined_cards_for_viewer(
            repo_ok, ["EPIC_030_STI/S1-STI"], viewer=v_cli
        )
        == []
    )
    assert ep_dir.is_dir()


def test_r35_3_backlog_replay_sidecar_and_epic_conflict_handling(tmp_path: Path) -> None:
    """cns_backlog, cns_replay, sidecar mergers, and epic.py propagate _SCOPE_CONFLICT fail-closed."""
    repo, ep_dir, card_p = _make_conflict_repo(
        tmp_path / "conflict",
        stream_extra_yaml="    scope_id: mount:other\n",
    )
    ep_obj = epic.Epic(ep_dir)
    v_cli = cs.ViewerContext.local_cli()
    mock_all = _AllowAllMockViewer()

    # cns_backlog
    assert cns_backlog._resolve_epic_effective_scope(
        ep_obj, {"visibility": "public"}, repo_root=repo
    ) == (True, _CONFLICT)
    assert cns_backlog._viewer_can_see_scope(v_cli, _CONFLICT) is False
    assert cns_backlog._viewer_can_see_scope(mock_all, _CONFLICT) is False
    audit = cns_backlog.audit_backlog_reconciliation(repo, viewer=v_cli)
    assert "EPIC_030_STI" not in json.dumps(audit)

    # cns_replay
    assert (
        cns_replay.evaluate_replay_export_filter(
            "public", "card_transition", "core", False, viewer=mock_all, scope_id=_CONFLICT
        )
        == "strip_event"
    )
    assert cns_replay._viewer_can_see_scope(mock_all, _CONFLICT) is False
    replay_out = cns_replay.compile_replay_bundle(repo, viewer=v_cli)
    assert "EPIC_030_STI" not in json.dumps(replay_out)

    # Sidecar merge conflicts (_cns vs _eos)
    sc_repo = tmp_path / "sidecar_repo"
    _write(
        sc_repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_030_STI/_cns/EPIC.md": "mount:vault"}),
    )
    _write(
        sc_repo / ".eos-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_030_STI/_cns/EPIC.md": "mount:other"}),
    )
    sc_ok_site, sc_map_site = cns_site._load_merged_sidecar_scope_map(sc_repo.resolve())
    assert sc_ok_site is True
    assert cns_site._sidecar_scope_lookup(sc_map_site, "specs/EPIC_030_STI/_cns/EPIC.md") == _CONFLICT
    sc_map_kern, sc_ok_kern = cns_autopilot_kernel._load_merged_sidecar_scope_map(
        sc_repo.resolve(), cs_mod=cs, cs_git_mod=cns_storage_git
    )
    assert sc_ok_kern is True
    assert sc_map_kern["specs/EPIC_030_STI/_cns/EPIC.md"] == _CONFLICT

    # epic.py
    assert (
        epic._stream_entry_scope_floor(
            {"visibility": "mount:vault", "scope_id": "mount:other", "private": False},
            cs_mod=cs,
            csg_mod=cns_storage_git,
        )
        == _CONFLICT
    )
    with pytest.raises(cs.ScopeViolationError):
        epic._default_scope_for_store_write("specs/EPIC_030_STI/_cns/EPIC.md", repo_root=repo)
    assert (
        epic._effective_claim_card_scope(repo, ep_dir, None, card_path=card_p) == _CONFLICT
    )
    assert epic._can_disclose_overlap_card(_CONFLICT, "public", viewer=v_cli) is False
    assert epic._can_disclose_overlap_card("local_private", _CONFLICT, viewer=v_cli) is False
