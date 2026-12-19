"""Regression tests for Round-36 findings P1-R36-3 (cns_site) and P1-R36-4 (cns_site + cns_reflex)."""

from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_intake  # noqa: E402
import cns_privacy  # noqa: E402
import cns_reflex  # noqa: E402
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


def _v_super() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="super",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )


def _make_crm_in_vault_repo(base: Path) -> Path:
    repo = base / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "streams:\n"
            "  - id: vault_stream\n"
            "    path: specs/EPIC_030_STI\n"
            "    visibility: mount:vault\n"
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
            "team: vault_crm_team\n"
            "---\n"
            "# EPIC_030_STI\n"
        ),
    )
    _write(
        ep_dir / "_cns" / "work" / "S1-CRM.md",
        (
            "---\n"
            "id: S1-CRM\n"
            "title: CRM Card in Vault\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "tags: [crm]\n"
            "---\n"
            "CRM_VAULT_BODY_TOK_R36C\n"
        ),
    )
    _write(
        ep_dir / "_cns" / "work" / "S2-PRIV.md",
        (
            "---\n"
            "id: S2-PRIV\n"
            "title: Explicit Private Card in Vault\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "private: true\n"
            "---\n"
            "PRIV_CONFLICT_BODY_TOK_R36C\n"
        ),
    )
    _write(
        ep_dir / "_cns" / "work" / "S3-OTHER.md",
        (
            "---\n"
            "id: S3-OTHER\n"
            "title: Conflicting Other Mount Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "scope_id: mount:other\n"
            "---\n"
            "OTHER_CONFLICT_BODY_TOK_R36C\n"
        ),
    )
    # Control: public epic with policy-only tags: [crm] card (should remain local_private)
    pub_dir = repo / "specs" / "EPIC_031_PUB"
    _write(
        pub_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_031_PUB\ntitle: Public Epic\nstatus: active\n---\n",
    )
    _write(
        pub_dir / "_cns" / "work" / "P1-CRM.md",
        (
            "---\n"
            "id: P1-CRM\n"
            "title: CRM Card in Public Epic\n"
            "status: ready\n"
            "tags: [crm]\n"
            "---\n"
            "CRM_PUBLIC_LP_TOK_R36C\n"
        ),
    )
    # Sidecar control: public epic with policy-only tags: [crm] card overridden to mount:vault by sidecar
    _write(
        pub_dir / "_cns" / "work" / "P2-SIDECAR-CRM.md",
        (
            "---\n"
            "id: P2-SIDECAR-CRM\n"
            "title: Sidecar Vault CRM Card\n"
            "status: ready\n"
            "tags: [crm]\n"
            "---\n"
            "CRM_SIDECAR_VAULT_TOK_R36C\n"
        ),
    )
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_031_PUB/_cns/work/P2-SIDECAR-CRM.md": "mount:vault"}),
    )
    return repo


def _make_root_default_scope_repo(base: Path) -> tuple[Path, Path, Path, Path]:
    repo = base / "repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "storage:\n"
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
        ),
    )
    # 1. Default triage inbox under .cns-local/streams/inbox
    inbox_dir = cns_intake.resolve_triage_inbox_epic_dir(repo)
    _write(
        inbox_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_000_INB\ntitle: Triage Inbox\nstatus: active\nkind: triage_inbox\n---\n",
    )
    _write(
        inbox_dir / "_cns" / "work" / "INB-1.md",
        (
            "---\n"
            "id: INB-1\n"
            "title: Untriaged Note\n"
            "status: todo\n"
            "---\n"
            "INBOX_LOCAL_TOK_R36C\n"
        ),
    )
    # 2. Internal private epic under internal/private/EPIC_099_INT
    int_dir = repo / "internal" / "private" / "EPIC_099_INT"
    _write(
        int_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_099_INT\ntitle: Internal Private Epic\nstatus: active\nprivate: true\n---\n",
    )
    _write(
        int_dir / "_cns" / "work" / "INT-1.md",
        (
            "---\n"
            "id: INT-1\n"
            "title: Internal Blocked Card\n"
            "status: todo\n"
            "verify_status: failed\n"
            "---\n"
            "INTERNAL_LOCAL_TOK_R36C\n"
        ),
    )
    # 3. Tracked triage_inbox epic (policy-only kind: triage_inbox, no private: true)
    trg_dir = repo / "specs" / "EPIC_000_TRG"
    _write(
        trg_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_000_TRG\ntitle: Tracked Vault Triage\nstatus: active\nkind: triage_inbox\n---\n",
    )
    _write(
        trg_dir / "_cns" / "work" / "TRG-1.md",
        (
            "---\n"
            "id: TRG-1\n"
            "title: Vault Triage Card\n"
            "status: todo\n"
            "---\n"
            "TRACKED_TRG_VAULT_TOK_R36C\n"
        ),
    )
    # 4. Tracked triage_inbox WITH explicit private: true -> genuine conflict under mount:vault
    trg_priv_dir = repo / "specs" / "EPIC_000_TRG_PRIV"
    _write(
        trg_priv_dir / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_000_TRG_PRIV\n"
            "title: Conflicting Tracked Triage\n"
            "status: active\n"
            "kind: triage_inbox\n"
            "private: true\n"
            "---\n"
        ),
    )
    _write(
        trg_priv_dir / "_cns" / "work" / "TRGP-1.md",
        (
            "---\n"
            "id: TRGP-1\n"
            "title: Conflicting Triage Card\n"
            "status: todo\n"
            "---\n"
            "TRG_PRIV_CONFLICT_TOK_R36C\n"
        ),
    )
    # 5. Ordinary tracked epic under root storage.default_scope: mount:vault
    vault_dir = repo / "specs" / "EPIC_030_STI"
    _write(
        vault_dir / "_cns" / "EPIC.md",
        "---\nid: EPIC_030_STI\ntitle: Default Vault Epic\nstatus: active\n---\n",
    )
    _write(
        vault_dir / "_cns" / "work" / "VLT-1.md",
        "---\nid: VLT-1\ntitle: Vault Card\nstatus: ready\n---\nROOT_VAULT_DOC_TOK_R36C\n",
    )
    return repo, inbox_dir, int_dir, trg_dir


def test_p1_r36_3_cns_site_crm_card_in_mount_vault_live_doc(tmp_path: Path) -> None:
    """P1-R36-3: Policy-only tags: [crm] stays mount:vault; explicit private: true / mount:other conflict."""
    repo = _make_crm_in_vault_repo(tmp_path)
    v_pub = cs.ViewerContext.public_only()
    v_cli = cs.ViewerContext.local_cli()
    v_vault = _v_vault()
    v_super = _v_super()

    cases = [
        ("public", v_pub, False, False, False),
        ("local_cli", v_cli, False, True, False),
        ("vault", v_vault, True, False, True),
        ("super", v_super, True, True, True),
    ]
    for label, viewer, exp_crm_vault, exp_crm_pub, exp_sidecar_crm in cases:
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            st, body = _invoke_get(srv, "/api/doc?path=specs/EPIC_030_STI/_cns/work/S1-CRM.md")
            if exp_crm_vault:
                assert st == 200 and "CRM_VAULT_BODY_TOK_R36C" in body, (label, st, body)
            else:
                assert st in (403, 404) and "CRM_VAULT_BODY_TOK_R36C" not in body, (label, st, body)

            # Explicit private: true and conflicting mount:other inside mount:vault MUST stay blocked for ALL viewers.
            for conf_path, conf_tok in (
                ("/api/doc?path=specs/EPIC_030_STI/_cns/work/S2-PRIV.md", "PRIV_CONFLICT_BODY_TOK_R36C"),
                ("/api/doc?path=specs/EPIC_030_STI/_cns/work/S3-OTHER.md", "OTHER_CONFLICT_BODY_TOK_R36C"),
            ):
                cst, cbody = _invoke_get(srv, conf_path)
                assert cst in (403, 404) and conf_tok not in cbody, (label, conf_path, cst, cbody)

            # Control: policy-only CRM card inside public epic narrows to local_private.
            pst, pbody = _invoke_get(srv, "/api/doc?path=specs/EPIC_031_PUB/_cns/work/P1-CRM.md")
            if exp_crm_pub:
                assert pst == 200 and "CRM_PUBLIC_LP_TOK_R36C" in pbody, (label, pst, pbody)
            else:
                assert pst in (403, 404) and "CRM_PUBLIC_LP_TOK_R36C" not in pbody, (label, pst, pbody)

            # Sidecar control: policy-only CRM card with sidecar mount:vault stays mount:vault.
            sst, sbody = _invoke_get(srv, "/api/doc?path=specs/EPIC_031_PUB/_cns/work/P2-SIDECAR-CRM.md")
            if exp_sidecar_crm:
                assert sst == 200 and "CRM_SIDECAR_VAULT_TOK_R36C" in sbody, (label, sst, sbody)
            else:
                assert sst in (403, 404) and "CRM_SIDECAR_VAULT_TOK_R36C" not in sbody, (label, sst, sbody)
        finally:
            srv.server_close()


def test_p1_r36_3_cns_site_helpers_crm_in_mount_vault(tmp_path: Path) -> None:
    """P1-R36-3: _filter_quarantined_cards_for_viewer, scope index, dry-run, and orchestration snapshot."""
    repo = _make_crm_in_vault_repo(tmp_path)
    v_pub = cs.ViewerContext.public_only()
    v_cli = cs.ViewerContext.local_cli()
    v_vault = _v_vault()
    v_super = _v_super()

    uids = [
        "EPIC_030_STI/S1-CRM",
        "EPIC_030_STI/S2-PRIV",
        "EPIC_030_STI/S3-OTHER",
    ]
    assert cns_site._filter_quarantined_cards_for_viewer(repo, uids, viewer=v_vault) == [
        "EPIC_030_STI/S1-CRM"
    ]
    assert cns_site._filter_quarantined_cards_for_viewer(repo, uids, viewer=v_super) == [
        "EPIC_030_STI/S1-CRM"
    ]
    assert cns_site._filter_quarantined_cards_for_viewer(repo, uids, viewer=v_cli) == []
    assert cns_site._filter_quarantined_cards_for_viewer(repo, uids, viewer=v_pub) == []

    # _collect_autopilot_scope_index returns (priv_epics, priv_rels, priv_card_uids, priv_cids, iso_anchors).
    # Note: isolate streams.collect_private_board_scope (owned by sibling streams.py P1-R36-3 fix) so this
    # unit test verifies cns_site's own card-scope loop directly, AND assert iso_anchors unmocked.
    idx_vault_raw = cns_site._collect_autopilot_scope_index(repo, viewer=v_vault, epic_mod=epic)
    assert "EPIC_030_STI/S1-CRM" in idx_vault_raw[4][2]
    assert "EPIC_030_STI/S2-PRIV" not in idx_vault_raw[4][2]
    assert "EPIC_030_STI/S3-OTHER" not in idx_vault_raw[4][2]
    assert "EPIC_030_STI/S2-PRIV" in idx_vault_raw[2]
    assert "EPIC_030_STI/S3-OTHER" in idx_vault_raw[2]

    orig_bscope = cns_site.streams.collect_private_board_scope
    try:
        cns_site.streams.collect_private_board_scope = lambda *_a, **_kw: {}
        idx_vault = cns_site._collect_autopilot_scope_index(repo, viewer=v_vault, epic_mod=epic)
        assert "EPIC_030_STI/S1-CRM" not in idx_vault[2]
        assert "EPIC_030_STI/S1-CRM" in idx_vault[4][2]
        assert "EPIC_030_STI/S2-PRIV" in idx_vault[2]
        assert "EPIC_030_STI/S3-OTHER" in idx_vault[2]
        idx_super = cns_site._collect_autopilot_scope_index(repo, viewer=v_super, epic_mod=epic)
        assert "EPIC_030_STI/S1-CRM" not in idx_super[2]
        assert "EPIC_030_STI/S2-PRIV" in idx_super[2]
        assert "EPIC_030_STI/S3-OTHER" in idx_super[2]
        idx_cli = cns_site._collect_autopilot_scope_index(repo, viewer=v_cli, epic_mod=epic)
        assert "EPIC_030_STI/S1-CRM" in idx_cli[2]
        assert "EPIC_030_STI/S2-PRIV" in idx_cli[2]
        assert "EPIC_030_STI/S3-OTHER" in idx_cli[2]
    finally:
        cns_site.streams.collect_private_board_scope = orig_bscope

    # _collect_autopilot_dry_run_payload fallback ready-preview path (module_installed=False)
    orig_load_ap = cns_site._load_cns_autopilot_module
    try:
        cns_site._load_cns_autopilot_module = lambda _r: None
        for viewer, expect_crm in ((v_vault, True), (v_super, True), (v_cli, False), (v_pub, False)):
            ctx = cns_site._RepoContext(
                repo_id="r36c",
                raw_repo_id="r36c",
                repo_name="r36c",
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
            dr = cns_site._collect_autopilot_dry_run_payload(ctx, epic_id="EPIC_030_STI", viewer=viewer)
            assert dr.get("module_installed") is False
            dr_uids = [item["card_uid"] for item in (dr.get("dispatched") or [])]
            assert ("EPIC_030_STI/S1-CRM" in dr_uids) is expect_crm, (viewer, dr_uids)
            assert "EPIC_030_STI/S2-PRIV" not in dr_uids, (viewer, dr_uids)
            assert "EPIC_030_STI/S3-OTHER" not in dr_uids, (viewer, dr_uids)
    finally:
        cns_site._load_cns_autopilot_module = orig_load_ap


def test_p1_r36_4_cns_site_local_private_prefixes_under_root_default_scope(tmp_path: Path) -> None:
    """P1-R36-4: Root storage.default_scope: mount:vault never overrides _LOCAL_PRIVATE_PREFIXES."""
    repo, inbox_dir, int_dir, trg_dir = _make_root_default_scope_repo(tmp_path)
    assert cns_site._resolve_epic_stream_scope(repo, inbox_dir, {"id": "EPIC_000_INB"}) == (
        True,
        "local_private",
    )
    assert cns_site._resolve_epic_stream_scope(repo, int_dir, {"id": "EPIC_099_INT", "private": True}) == (
        True,
        "local_private",
    )
    assert cns_site._resolve_epic_stream_scope(repo, trg_dir, {"id": "EPIC_000_TRG", "kind": "triage_inbox"}) == (
        False,
        "mount:vault",
    )
    assert cns_site._resolve_epic_stream_scope(repo, repo / "specs" / "EPIC_030_STI", {"id": "EPIC_030_STI"}) == (
        False,
        "mount:vault",
    )

    v_pub = cs.ViewerContext.public_only()
    v_cli = cs.ViewerContext.local_cli()
    v_vault = _v_vault()
    v_super = _v_super()

    inbox_rel = (inbox_dir / "_cns" / "work" / "INB-1.md").resolve().relative_to(repo.resolve()).as_posix()
    for label, viewer, exp_lp, exp_vault in (
        ("public", v_pub, False, False),
        ("local_cli", v_cli, True, False),
        ("vault", v_vault, False, True),
        ("super", v_super, True, True),
    ):
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            inb_st, inb_body = _invoke_get(srv, f"/api/doc?path={inbox_rel}")
            if exp_lp:
                assert inb_st == 200 and "INBOX_LOCAL_TOK_R36C" in inb_body, (label, inb_st, inb_body)
            else:
                assert inb_st in (403, 404) and "INBOX_LOCAL_TOK_R36C" not in inb_body, (label, inb_st, inb_body)

            int_st, int_body = _invoke_get(srv, "/api/doc?path=internal/private/EPIC_099_INT/_cns/work/INT-1.md")
            if exp_lp:
                assert int_st == 200 and "INTERNAL_LOCAL_TOK_R36C" in int_body, (label, int_st, int_body)
            else:
                assert int_st in (403, 404) and "INTERNAL_LOCAL_TOK_R36C" not in int_body, (label, int_st, int_body)

            vlt_st, vlt_body = _invoke_get(srv, "/api/doc?path=specs/EPIC_030_STI/_cns/work/VLT-1.md")
            if exp_vault:
                assert vlt_st == 200 and "ROOT_VAULT_DOC_TOK_R36C" in vlt_body, (label, vlt_st, vlt_body)
            else:
                assert vlt_st in (403, 404) and "ROOT_VAULT_DOC_TOK_R36C" not in vlt_body, (label, vlt_st, vlt_body)
        finally:
            srv.server_close()


def test_p1_r36_4_cns_reflex_local_private_and_tracked_triage_under_root_default_scope(tmp_path: Path) -> None:
    """P1-R36-4: cns_reflex keeps _LOCAL_PRIVATE_PREFIXES local_private and tracked triage_inbox mount:vault."""
    repo, inbox_dir, int_dir, trg_dir = _make_root_default_scope_repo(tmp_path)
    policy = cns_privacy.load_privacy_policy(repo)
    cfg_streams = cns_privacy._load_all_configured_streams(repo)
    now_ts = time.time()

    v_pub = cs.ViewerContext.public_only()
    v_cli = cs.ViewerContext.local_cli()
    v_vault = _v_vault()
    v_super = _v_super()

    def _event_epics(viewer: cs.ViewerContext) -> set[str]:
        evs, _ = cns_reflex._collect_repo_events(
            repo,
            epic_dir=None,
            exclude_private=False,
            budget_band="healthy",
            stale_claim_seconds=3600,
            now_ts=now_ts,
            policy=policy,
            configured_streams=cfg_streams,
            viewer=viewer,
        )
        return {str(ev.get("epic_id") or "") for ev in evs}

    ep_pub = _event_epics(v_pub)
    ep_cli = _event_epics(v_cli)
    ep_vault = _event_epics(v_vault)
    ep_super = _event_epics(v_super)

    assert ep_pub == set(), ep_pub
    assert "EPIC_000_INB" in ep_cli and "EPIC_099_INT" in ep_cli, ep_cli
    assert "EPIC_000_TRG" not in ep_cli, ep_cli
    assert "EPIC_000_TRG_PRIV" not in ep_cli, ep_cli

    assert "EPIC_000_INB" not in ep_vault and "EPIC_099_INT" not in ep_vault, ep_vault
    assert "EPIC_000_TRG" in ep_vault, ep_vault
    assert "EPIC_000_TRG_PRIV" not in ep_vault, ep_vault

    assert {"EPIC_000_INB", "EPIC_099_INT", "EPIC_000_TRG"}.issubset(ep_super), ep_super
    assert "EPIC_000_TRG_PRIV" not in ep_super, ep_super

    # Direct scope check on tracked triage_inbox in a plain public repo (no storage.default_scope)
    plain_repo = tmp_path / "plain_repo"
    plain_trg = plain_repo / "specs" / "EPIC_000_TRG"
    _write(
        plain_trg / "_cns" / "EPIC.md",
        "---\nid: EPIC_000_TRG\ntitle: Plain Triage\nstatus: active\nkind: triage_inbox\n---\n",
    )
    ok_plain, sc_plain = cns_reflex._compute_epic_effective_scope(
        plain_repo,
        plain_trg,
        plain_trg.resolve(),
        None,
        is_priv_ep=False,
        is_policy_triage_ep=True,
        eff_viewer=v_cli,
        mount_scope_roots=[],
    )
    assert ok_plain is True and sc_plain == "local_private"

    # Direct check confirms conflicting private: true + mount:vault fails closed (either _SCOPE_CONFLICT
    # or ArtifactLockedError(reason='scope_conflict') when reading EPIC.md through GitPlainStore).
    try:
        ok_conf, sc_conf = cns_reflex._compute_epic_effective_scope(
            repo,
            repo / "specs" / "EPIC_000_TRG_PRIV",
            (repo / "specs" / "EPIC_000_TRG_PRIV").resolve(),
            None,
            is_priv_ep=True,
            is_policy_triage_ep=True,
            eff_viewer=v_super,
            mount_scope_roots=[(repo.resolve(), "mount:vault")],
        )
        assert ok_conf is True and sc_conf == _CONFLICT
    except cs.ArtifactLockedError as exc:
        assert exc.reason == "scope_conflict"

    assert inbox_dir.is_dir() and int_dir.is_dir() and trg_dir.is_dir()
