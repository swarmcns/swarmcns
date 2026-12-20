"""Regression tests for Round-39 finding P1-R39-2 (cns_site sidecar/mount fail-closed, .markdown, scope_id: private)."""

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

import cns_site  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402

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


def _v_vault() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))


def _v_super_vault() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="super_vault",
        visible=frozenset(
            {"public", "repo_private", "local_private", "mount:vault", "mount:alpha", "mount:beta", "mount:secret"}
        ),
    )


def _all_viewers() -> list[tuple[str, cs.ViewerContext]]:
    return [
        ("public_only", cs.ViewerContext.public_only()),
        ("local_cli", cs.ViewerContext.local_cli()),
        ("v_vault", _v_vault()),
        ("v_super_vault", _v_super_vault()),
    ]


def _make_sidecar_repo(base: Path) -> Path:
    repo = base / "r39_b_sidecar_repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "privacy:\n  repo_posture: public\n  force_private_tags:\n    - crm\n",
    )
    ep = repo / "specs" / "EPIC_040_SEC"
    _write(
        ep / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_040_SEC\n"
            "title: Sidecar Isolated Epic\n"
            "status: active\n"
            "team: secret_sidecar_team\n"
            "---\n"
            "# EPIC_040_SEC\n"
        ),
    )
    _write(
        ep / "_cns" / "work" / "S1-SEC.md",
        (
            "---\n"
            "id: S1-SEC\n"
            "title: Sidecar Secret Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "team: secret_sidecar_team\n"
            "---\n"
            "SIDECAR_SECRET_BODY\n"
        ),
    )
    return repo


def _make_doc_repo(base: Path) -> Path:
    repo = base / "r39_b_doc_repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "privacy:\n  repo_posture: public\n  force_private_tags:\n    - crm\n",
    )
    ep = repo / "specs" / "EPIC_033_PUB"
    _write(
        ep / "_cns" / "EPIC.md",
        "---\nid: EPIC_033_PUB\ntitle: Public Epic\nstatus: active\nteam: public_team\n---\n# EPIC_033_PUB\n",
    )
    _write(
        ep / "CRM.markdown",
        "---\ntitle: CRM Note\ntags: [crm]\n---\nMARKDOWN_CRM_SECRET\n",
    )
    _write(
        ep / "CONFLICT.markdown",
        "---\ntitle: Conflict Note\nscope_id: mount:alpha\nvisibility: mount:beta\n---\nMARKDOWN_AB_SECRET\n",
    )
    _write(
        ep / "PUB.markdown",
        "---\ntitle: Public Note\n---\nMARKDOWN_PUBLIC_OK\n",
    )
    _write(
        ep / "_cns" / "work" / "C-PRIV.md",
        (
            "---\n"
            "id: C-PRIV\n"
            "title: Local Private Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "scope_id: private\n"
            "---\n"
            "LOCAL_PRIVATE_CARD_BODY\n"
        ),
    )
    return repo


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "   ",
        "///",
        "../bad",
        "specs/../bad",
        "specs/./EPIC_040_SEC",
        "specs//EPIC_040_SEC",
        "specs/EPIC_040_SEC\x00x",
    ],
)
def test_load_merged_sidecar_scope_map_rejects_invalid_keys(tmp_path: Path, bad_key: str) -> None:
    repo = tmp_path / "repo_bad_key"
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({bad_key: "mount:secret"}),
    )
    ok, data = cns_site._load_merged_sidecar_scope_map(repo)
    assert (ok, data) == (False, {})

    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"version": 1, "scopes": {"specs/EPIC_040_SEC": "mount:secret", bad_key: "public"}}),
    )
    ok2, data2 = cns_site._load_merged_sidecar_scope_map(repo)
    assert (ok2, data2) == (False, {})


def test_load_merged_sidecar_scope_map_normalizes_trailing_slash_and_conflicts(tmp_path: Path) -> None:
    repo = tmp_path / "repo_valid_key"
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_SEC/": "mount:secret"}),
    )
    ok, data = cns_site._load_merged_sidecar_scope_map(repo)
    assert ok is True
    assert data == {"specs/EPIC_040_SEC": "mount:secret"}

    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_SEC": "mount:alpha", "specs/EPIC_040_SEC/": "mount:beta"}),
    )
    ok2, data2 = cns_site._load_merged_sidecar_scope_map(repo)
    assert ok2 is True
    assert data2 == {"specs/EPIC_040_SEC": _CONFLICT}


@pytest.mark.parametrize(
    "payload",
    [
        json.dumps({"specs/./EPIC_040_SEC": "mount:secret"}),
        json.dumps({"specs//EPIC_040_SEC": "mount:secret"}),
        json.dumps({"../bad": "public"}),
        json.dumps({"///": "public"}),
        "{corrupt_json",
    ],
)
def test_r39_repro1_and_2_api_state_hides_team_on_invalid_or_corrupt_sidecar(
    tmp_path: Path, payload: str
) -> None:
    repo = _make_sidecar_repo(tmp_path)
    _write(repo / ".cns-local" / "storage_scopes_default.json", payload)

    for label, viewer in _all_viewers():
        orch = cns_site._collect_orchestration_snapshot(repo, viewer=viewer)
        assert "secret_sidecar_team" not in json.dumps(orch), (label, payload, orch)

        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            st, body = _invoke_get(srv, "/api/state")
        finally:
            srv.server_close()
        assert st == 200, (label, payload, st, body[:200])
        assert "secret_sidecar_team" not in json.dumps(json.loads(body)["orchestration"]), (
            label,
            payload,
        )


def test_resolve_epic_stream_scope_fails_closed_to_conflict_on_mount_error(tmp_path: Path) -> None:
    repo = _make_sidecar_repo(tmp_path)
    ep = repo / "specs" / "EPIC_040_SEC"
    is_priv, scope = cns_site._resolve_epic_stream_scope(
        repo,
        ep,
        {"scope_id": "mount:vault"},
        mount_scope_roots=[],
        mount_scope_ok=False,
    )
    assert is_priv is True
    assert scope == _CONFLICT

    is_priv2, scope2 = cns_site._resolve_epic_stream_scope(
        repo,
        ep,
        {"scope_id": "mount:alpha", "visibility": "mount:beta"},
        mount_scope_roots=[],
        mount_scope_ok=False,
    )
    assert is_priv2 is True
    assert scope2 == _CONFLICT


def test_r39_repro3_markdown_extension_privacy_and_conflict_blocking(tmp_path: Path) -> None:
    repo = _make_doc_repo(tmp_path)
    assert cns_site._is_private_visibility_card_file(repo / "specs" / "EPIC_033_PUB" / "CONFLICT.markdown") is True
    assert cns_site._is_private_visibility_card_file(repo / "specs" / "EPIC_033_PUB" / "PUB.markdown") is False

    for label, viewer in _all_viewers():
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            st_crm, body_crm = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/CRM.markdown")
            if label in ("public_only", "v_vault"):
                assert st_crm != 200, (label, st_crm, body_crm[:200])
                assert "MARKDOWN_CRM_SECRET" not in body_crm
            else:
                assert st_crm == 200, (label, st_crm, body_crm[:200])
                assert "MARKDOWN_CRM_SECRET" in body_crm

            st_ab, body_ab = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/CONFLICT.markdown")
            assert st_ab != 200, (label, st_ab, body_ab[:200])
            assert "MARKDOWN_AB_SECRET" not in body_ab

            st_pub, body_pub = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/PUB.markdown")
            assert st_pub == 200, (label, st_pub, body_pub[:200])
            assert "MARKDOWN_PUBLIC_OK" in body_pub
        finally:
            srv.server_close()


def test_clamp_meta_explicit_scope_normalizes_private_and_preserves_conflicts(tmp_path: Path) -> None:
    fn = cns_site._clamp_meta_explicit_scope
    assert fn({"scope_id": "private"}) == "local_private"
    assert fn({"scope_id": "PRIVATE"}) == "local_private"
    assert fn(None, extra_scope="private") == "local_private"
    assert fn({"scope_id": "Mount:Vault"}) == "mount:vault"
    assert fn({"scope_id": "mount:alpha", "visibility": "mount:beta"}) == _CONFLICT
    assert fn({"scope_id": "private", "visibility": "mount:vault"}) == _CONFLICT
    assert fn({"scope_id": _CONFLICT}) == _CONFLICT
    assert fn(None, extra_scope=_CONFLICT) == _CONFLICT

    repo = _make_doc_repo(tmp_path)
    for label, viewer in _all_viewers():
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            st, body = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/_cns/work/C-PRIV.md")
        finally:
            srv.server_close()
        kept = cns_site._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_033_PUB/C-PRIV"], viewer=viewer
        )
        if label in ("local_cli", "v_super_vault"):
            assert st == 200, (label, st, body[:200])
            assert "LOCAL_PRIVATE_CARD_BODY" in body
            assert kept == ["EPIC_033_PUB/C-PRIV"], (label, kept)
        else:
            assert st != 200, (label, st, body[:200])
            assert "LOCAL_PRIVATE_CARD_BODY" not in body
            assert kept == [], (label, kept)
