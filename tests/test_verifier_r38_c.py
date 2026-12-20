"""Regression tests for Round-38 finding P1-R38-2 (cns_site explicit frontmatter clamping)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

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


def _v_vault() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))


def _v_super_vault() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="super_vault",
        visible=frozenset(
            {"public", "repo_private", "local_private", "mount:vault", "mount:alpha", "mount:beta"}
        ),
    )


def _all_viewers() -> list[tuple[str, cs.ViewerContext]]:
    return [
        ("public_only", cs.ViewerContext.public_only()),
        ("local_cli", cs.ViewerContext.local_cli()),
        ("v_vault", _v_vault()),
        ("v_super_vault", _v_super_vault()),
    ]


def _make_conflict_repo(base: Path) -> Path:
    repo = base / "r38_c_repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
        ),
    )
    # 1. Epic with conflicting scope_id: mount:vault + private: true
    ep_vp = repo / "specs" / "EPIC_031_VP"
    _write(
        ep_vp / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_031_VP\n"
            "title: Vault Private Conflict\n"
            "status: active\n"
            "scope_id: mount:vault\n"
            "private: true\n"
            "team: team_vp_conflict\n"
            "---\n"
            "# EPIC_031_VP\n"
        ),
    )
    _write(
        ep_vp / "_cns" / "work" / "C1-VP.md",
        (
            "---\n"
            "id: C1-VP\n"
            "title: VP Secret Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "team: team_vp_conflict\n"
            "---\n"
            "VP_CARD_SECRET_BODY\n"
        ),
    )
    # 2. Epic with conflicting scope_id: mount:alpha + visibility: mount:beta
    ep_ab = repo / "specs" / "EPIC_032_AB"
    _write(
        ep_ab / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_032_AB\n"
            "title: Alpha Beta Epic Conflict\n"
            "status: active\n"
            "scope_id: mount:alpha\n"
            "visibility: mount:beta\n"
            "team: team_ab_epic_conflict\n"
            "---\n"
            "# EPIC_032_AB\n"
        ),
    )
    _write(
        ep_ab / "_cns" / "work" / "C1-AB.md",
        (
            "---\n"
            "id: C1-AB\n"
            "title: AB Epic Secret Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "team: team_ab_epic_conflict\n"
            "---\n"
            "AB_EPIC_CARD_SECRET_BODY\n"
        ),
    )
    # 3. Public epic containing a card with conflicting scope_id: mount:alpha + visibility: mount:beta
    ep_pub = repo / "specs" / "EPIC_033_PUB"
    _write(
        ep_pub / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_033_PUB\n"
            "title: Public Epic\n"
            "status: active\n"
            "team: public_team\n"
            "---\n"
            "# EPIC_033_PUB\n"
        ),
    )
    _write(
        ep_pub / "_cns" / "work" / "C2-CARD-AB.md",
        (
            "---\n"
            "id: C2-CARD-AB\n"
            "title: Card AB Conflict\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "scope_id: mount:alpha\n"
            "visibility: mount:beta\n"
            "team: secret_card_ab_team\n"
            "---\n"
            "AB_CARD_SECRET_BODY\n"
        ),
    )
    _write(
        ep_pub / "_cns" / "work" / "C3-PUB.md",
        (
            "---\n"
            "id: C3-PUB\n"
            "title: Public Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "team: public_team\n"
            "---\n"
            "PUBLIC_CARD_BODY\n"
        ),
    )
    # 4. Non-conflicting mount:vault + tags:[crm] card (must remain visible to v_vault).
    ep_vcrm = repo / "specs" / "EPIC_034_VCR"
    _write(
        ep_vcrm / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_034_VCR\n"
            "title: Vault CRM Epic\n"
            "status: active\n"
            "scope_id: mount:vault\n"
            "team: vault_crm_team\n"
            "---\n"
            "# EPIC_034_VCR\n"
        ),
    )
    _write(
        ep_vcrm / "_cns" / "work" / "V1-CRM.md",
        (
            "---\n"
            "id: V1-CRM\n"
            "title: Vault CRM Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "scope_id: mount:vault\n"
            "tags: [crm]\n"
            "team: vault_crm_team\n"
            "---\n"
            "VAULT_CRM_VISIBLE_BODY\n"
        ),
    )
    return repo


def test_clamp_meta_explicit_scope_matrix() -> None:
    fn = cns_site._clamp_meta_explicit_scope
    assert fn(None) == "public"
    assert fn({}) == "public"
    assert fn({"visibility": "public"}) == "public"
    assert fn({"visibility": "repo_private"}) == "repo_private"
    assert fn({"visibility": "tracked"}) == "repo_private"
    assert fn({"visibility": "private"}) == "local_private"
    assert fn({"visibility": "local_private"}) == "local_private"
    assert fn({"visibility": "true"}) == "local_private"
    assert fn({"visibility": "yes"}) == "local_private"
    assert fn({"visibility": "1"}) == "local_private"
    assert fn({"visibility": True}) == "local_private"
    assert fn({"visibility": "some_unknown_tier"}) == "local_private"
    assert fn({"visibility": "mount:bad!"}) == _CONFLICT
    assert fn({"scope_id": "mount:vault", "tags": ["crm"]}) == "mount:vault"
    assert fn({"scope_id": "mount:vault", "visibility": "public"}) == "mount:vault"
    assert fn({"scope_id": "mount:vault", "visibility": "repo_private"}) == "mount:vault"
    assert fn({"scope_id": "mount:vault", "private": True}) == _CONFLICT
    assert fn({"scope_id": "mount:vault", "is_private": "yes"}) == _CONFLICT
    assert fn({"scope_id": "mount:vault", "local_private": "1"}) == _CONFLICT
    assert fn({"scope_id": "mount:vault", "stream": "private"}) == _CONFLICT
    assert fn({"scope_id": "mount:vault", "visibility": "local_private"}) == _CONFLICT
    assert fn({"scope_id": "mount:vault", "visibility": "unknown_tier"}) == _CONFLICT
    assert fn({"scope_id": "mount:alpha", "visibility": "mount:beta"}) == _CONFLICT
    assert fn({"scope_id": "mount:beta"}, extra_scope="mount:alpha") == _CONFLICT
    assert fn({"scope_id": "mount:vault"}, explicit_private=True) == _CONFLICT
    assert fn({"scope_id": "public"}, extra_scope=_CONFLICT) == _CONFLICT


def test_r38_repro1_api_state_and_orchestration_hide_conflicts_keep_vault_crm(tmp_path: Path) -> None:
    repo = _make_conflict_repo(tmp_path)
    secret_teams = ("team_vp_conflict", "team_ab_epic_conflict", "secret_card_ab_team")
    for label, viewer in _all_viewers():
        orch_direct = cns_site._collect_orchestration_snapshot(repo, viewer=viewer)
        raw_direct = json.dumps(orch_direct)

        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            st, body = _invoke_get(srv, "/api/state")
        finally:
            srv.server_close()
        assert st == 200, (label, st, body[:300])
        raw_api = json.dumps(json.loads(body)["orchestration"])

        for src, raw in (("direct", raw_direct), ("api_state", raw_api)):
            for team in secret_teams:
                assert team not in raw, (label, src, team, raw)
            assert "public_team" in raw, (label, src, raw)
            if label in ("v_vault", "v_super_vault"):
                assert "vault_crm_team" in raw, (label, src, raw)
            else:
                assert "vault_crm_team" not in raw, (label, src, raw)


def test_r38_repro2_api_doc_and_quarantine_filter_block_conflicts_keep_vault_crm(tmp_path: Path) -> None:
    repo = _make_conflict_repo(tmp_path)
    conflict_paths = [
        ("specs/EPIC_031_VP/_cns/work/C1-VP.md", "VP_CARD_SECRET_BODY"),
        ("specs/EPIC_032_AB/_cns/work/C1-AB.md", "AB_EPIC_CARD_SECRET_BODY"),
        ("specs/EPIC_033_PUB/_cns/work/C2-CARD-AB.md", "AB_CARD_SECRET_BODY"),
    ]
    conflict_uids = [
        "EPIC_031_VP/C1-VP",
        "EPIC_032_AB/C1-AB",
        "EPIC_033_PUB/C2-CARD-AB",
    ]
    for label, viewer in _all_viewers():
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            for doc_rel, secret_marker in conflict_paths:
                st, body = _invoke_get(srv, f"/api/doc?path={doc_rel}")
                assert st != 200, (label, doc_rel, st, body[:200])
                assert secret_marker not in body, (label, doc_rel, body[:200])
            st_vcrm, body_vcrm = _invoke_get(srv, "/api/doc?path=specs/EPIC_034_VCR/_cns/work/V1-CRM.md")
            if label in ("v_vault", "v_super_vault"):
                assert st_vcrm == 200, (label, st_vcrm, body_vcrm[:200])
                assert "VAULT_CRM_VISIBLE_BODY" in body_vcrm, (label, body_vcrm[:200])
            else:
                assert st_vcrm != 200, (label, st_vcrm, body_vcrm[:200])
                assert "VAULT_CRM_VISIBLE_BODY" not in body_vcrm, (label, body_vcrm[:200])
        finally:
            srv.server_close()

        kept_conflicts = cns_site._filter_quarantined_cards_for_viewer(repo, conflict_uids, viewer=viewer)
        assert kept_conflicts == [], (label, kept_conflicts)

        kept_vcrm = cns_site._filter_quarantined_cards_for_viewer(
            repo, ["EPIC_034_VCR/V1-CRM"], viewer=viewer
        )
        if label in ("v_vault", "v_super_vault"):
            assert kept_vcrm == ["EPIC_034_VCR/V1-CRM"], (label, kept_vcrm)
        else:
            assert kept_vcrm == [], (label, kept_vcrm)


def test_r38_scope_index_and_dry_run_block_conflicts_keep_vault_crm(tmp_path: Path) -> None:
    repo = _make_conflict_repo(tmp_path)
    conflict_uids = {
        "EPIC_031_VP/C1-VP",
        "EPIC_032_AB/C1-AB",
        "EPIC_033_PUB/C2-CARD-AB",
    }
    orig_load_ap = cns_site._load_cns_autopilot_module
    try:
        cns_site._load_cns_autopilot_module = lambda _r: None
        for label, viewer in _all_viewers():
            idx = cns_site._collect_autopilot_scope_index(repo, viewer=viewer)
            priv_uids = idx[2]
            assert conflict_uids.issubset(priv_uids), (label, conflict_uids - priv_uids)
            if label in ("v_vault", "v_super_vault"):
                assert "EPIC_034_VCR/V1-CRM" not in priv_uids, (label, priv_uids)
            else:
                assert "EPIC_034_VCR/V1-CRM" in priv_uids, (label, priv_uids)

            ctx = cns_site._RepoContext(
                repo_id="r38c",
                raw_repo_id="r38c",
                repo_name="r38c",
                repo_root=repo,
                config_path=None,
                extra_streams_path=None,
                exclude_private=False,
                requested_writable=False,
                forced_readonly=True,
                trust_status="ok",
                trust_warnings=[],
                csrf_token="tok",
                cache_ttl_seconds=0.0,
                epic_mod=epic,
                is_multi_repo=False,
                viewer=viewer,
            )
            dr = cns_site._collect_autopilot_dry_run_payload(ctx, viewer=viewer)
            assert dr.get("module_installed") is False
            dr_uids = [item["card_uid"] for item in (dr.get("dispatched") or [])]
            for uid in conflict_uids:
                assert uid not in dr_uids, (label, uid, dr_uids)
            if label in ("v_vault", "v_super_vault"):
                assert "EPIC_034_VCR/V1-CRM" in dr_uids, (label, dr_uids)
            else:
                assert "EPIC_034_VCR/V1-CRM" not in dr_uids, (label, dr_uids)
    finally:
        cns_site._load_cns_autopilot_module = orig_load_ap


def test_r38_stream_entry_scope_conflict_and_unknown_visibility(tmp_path: Path) -> None:
    assert cns_site._effective_stream_entry_scope(
        {"scope_id": "mount:alpha", "visibility": "mount:beta"}
    ) == _CONFLICT
    assert cns_site._effective_stream_entry_scope(
        {"scope_id": "mount:vault", "private": True}
    ) == _CONFLICT
    assert cns_site._effective_stream_entry_scope(
        {"visibility": "mystery_tier"}
    ) == "local_private"

    repo = tmp_path / "stream_repo"
    _write(repo / "private_stream_dir" / "note.md", "# STREAM_CONFLICT_SECRET\n")
    _write(
        repo / ".cns-local" / "cns_local_streams.yaml",
        (
            "streams:\n"
            "  - id: conflict_stream\n"
            "    path: private_stream_dir\n"
            "    scope_id: mount:alpha\n"
            "    visibility: mount:beta\n"
        ),
    )
    for label, viewer in _all_viewers():
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            st, body = _invoke_get(srv, "/api/doc?path=private_stream_dir/note.md")
        finally:
            srv.server_close()
        assert st != 200, (label, st, body[:200])
        assert "STREAM_CONFLICT_SECRET" not in body, (label, body[:200])
