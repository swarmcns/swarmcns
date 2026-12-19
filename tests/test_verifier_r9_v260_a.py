"""Regression tests for Verifier Round-9 findings P0-R9-1 and P1-R9-1."""
from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import autopilot as autopilot_mod  # noqa: E402
import cns_autopilot_kernel  # noqa: E402
import cns_followon  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _write_epic(ep_dir: Path, epic_id: str, *, extra_meta: dict | None = None) -> None:
    meta_dir = ep_dir / "_cns"
    (meta_dir / "work").mkdir(parents=True, exist_ok=True)
    meta: dict = {"id": epic_id, "title": epic_id, "status": "active"}
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    (meta_dir / "EPIC.md").write_text(f"---\n{fm}\n---\n\n# {epic_id}\n", encoding="utf-8")


def _write_card(
    ep_dir: Path,
    card_id: str,
    title: str,
    *,
    status: str = "todo",
    body: str = "Card body.",
    extra_meta: dict | None = None,
    subdir: str = "work",
) -> Path:
    dest_dir = ep_dir / "_cns" / subdir
    dest_dir.mkdir(parents=True, exist_ok=True)
    meta: dict = {
        "id": card_id,
        "title": title,
        "stage": "S1",
        "status": status,
        "risk": "low",
        "estimated_effort": "S",
        "tags": ["feat"],
    }
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    out = dest_dir / f"{card_id}.md"
    out.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    return out


def _invoke_site(
    srv: object,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    handler_cls = srv.RequestHandlerClass  # type: ignore[attr-defined]
    captured: dict[str, object] = {"status": 0, "headers": {}, "body": b""}
    hdrs = dict(headers or {})
    hdrs.setdefault("Host", "127.0.0.1")
    if body:
        hdrs.setdefault("Content-Length", str(len(body)))

    class _DummySock:
        def makefile(self, *_args: object, **_kwargs: object) -> io.BytesIO:
            return io.BytesIO()

        def close(self) -> None:
            return None

    h = handler_cls.__new__(handler_cls)
    h.rfile = io.BytesIO(body)
    h.wfile = io.BytesIO()
    h.client_address = ("127.0.0.1", 55555)
    h.server = srv
    h.requestline = f"{method} {path} HTTP/1.1"
    h.request_version = "HTTP/1.1"
    h.command = method
    h.path = path
    h.close_connection = True
    h.headers = hdrs
    h.connection = _DummySock()

    def _send_response(code: int, _message: str | None = None) -> None:
        captured["status"] = int(code)

    def _send_header(key: str, val: str) -> None:
        captured["headers"][str(key).lower()] = str(val)  # type: ignore[index]

    def _end_headers() -> None:
        return None

    h.send_response = _send_response
    h.send_header = _send_header
    h.end_headers = _end_headers
    if method == "GET":
        h.do_GET()
    elif method == "POST":
        h.do_POST()
    else:
        raise ValueError(f"Unsupported method: {method}")
    captured["body"] = h.wfile.getvalue()
    return int(captured["status"]), dict(captured["headers"]), bytes(captured["body"])  # type: ignore[arg-type]


def _make_r9_repo(tmp_path: Path, name: str = "r9_repo") -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": name,
        "privacy": {"repo_posture": "private_team"},
        "modules": {
            "autopilot": {
                "enabled": True,
                "followons": {"enabled": True},
            }
        },
        "autopilot": {
            "enabled": True,
            "followons": {"enabled": True, "policy_allows_tier2": True, "max_auto_promoted_per_wave": 5},
        },
        "streams": [
            {"id": "main_specs", "kind": "epics_dir", "path": "specs", "visibility": "public"},
            {"id": "team_stream", "kind": "epics_dir", "path": "specs/team", "visibility": "repo_private"},
            {"id": "local_stream_non_dot", "kind": "epics_dir", "path": "specs/secret_local", "private": True},
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    # Public epic with done S1-PUB, sidecar local_private S2-SIDECAR-LP,
    # sidecar mount:vault S2-SC, and quarantined LP/RP cards inside the public epic.
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(pub_ep, "S1-PUB", "PublicDoneCard", status="done", extra_meta={"visibility": "public"})
    _write_card(pub_ep, "S2-SIDECAR-LP", "SidecarLocalPrivTodo", status="todo", body="SIDECAR_LP_SENTINEL")
    _write_card(pub_ep, "S2-SC", "SidecarMountVaultCard", status="done", body="SIDECAR_MNT_SENTINEL")
    _write_card(
        pub_ep,
        "S4-LP-QUAR",
        "QuarantinedLocalPriv",
        status="todo",
        extra_meta={"private": True, "visibility": "local_private"},
    )
    _write_card(
        pub_ep,
        "S5-RP-QUAR",
        "QuarantinedRepoPriv",
        status="todo",
        extra_meta={"visibility": "repo_private"},
    )

    # Local-private epic (non-dot stream)
    lp_ep = repo / "specs" / "secret_local" / "EPIC_003_LPE"
    _write_epic(lp_ep, "EPIC_003_LPE")
    _write_card(lp_ep, "S1-LPE", "LocalPrivCard", status="done", body="LPE_SENTINEL")

    # Isolated mount:vault epic with active + archived card
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_epic(mnt_ep, "EPIC_006_MNT", extra_meta={"scope_id": "mount:vault"})
    _write_card(
        mnt_ep,
        "S1-MNT",
        "MountVaultTodo",
        status="todo",
        body="MNT_ONLY_SENTINEL",
        extra_meta={"scope_id": "mount:vault"},
    )
    _write_card(
        mnt_ep,
        "S2-MNT-ARCH",
        "MountVaultArchived",
        status="done",
        body="MNT_ARCH_SENTINEL",
        extra_meta={"scope_id": "mount:vault"},
        subdir="archive",
    )

    # Write durable GitPlainStore per-mount scope sidecar
    sc_dir = repo / ".cns-local"
    sc_dir.mkdir(parents=True, exist_ok=True)
    (sc_dir / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "local_private",
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:vault",
                },
            }
        ),
        encoding="utf-8",
    )

    # Record active quarantines for LP & RP cards inside public epic
    cns_autopilot_kernel.record_card_quarantine_failure(
        repo,
        epic_root=pub_ep,
        epic_id="EPIC_001_PUB",
        card_id="S4-LP-QUAR",
        reason="lp_fail",
        force_until_human=True,
    )
    cns_autopilot_kernel.record_card_quarantine_failure(
        repo,
        epic_root=pub_ep,
        epic_id="EPIC_001_PUB",
        card_id="S5-RP-QUAR",
        reason="rp_fail",
        force_until_human=True,
    )

    # Add public, repo_private, local_private, and mount:vault follow-ons
    cns_followon.add_followon(
        repo,
        kind="implied",
        title="PUBLIC_FOLLOWON_TITLE",
        severity="P2",
        visibility="public",
        source_epic="EPIC_001_PUB",
    )
    cns_followon.add_followon(
        repo,
        kind="implied",
        title="REPO_PRIVATE_FOLLOWON_TITLE",
        severity="P2",
        visibility="repo_private",
        source_epic="EPIC_001_PUB",
    )
    cns_followon.add_followon(
        repo,
        kind="implied",
        title="TOP_SECRET_LP_FOLLOWON_TITLE",
        severity="P1",
        visibility="local_private",
        source_epic="EPIC_001_PUB",
    )
    cns_followon.add_followon(
        repo,
        kind="implied",
        title="VAULT_MOUNT_FOLLOWON_TITLE",
        severity="P2",
        scope_id="mount:vault",
        source_epic="EPIC_006_MNT",
    )
    return repo


def _dump_followon_titles(payload: dict) -> set[str]:
    fo = payload.get("followons") or {}
    titles: set[str] = set()
    for bucket in ("promoted", "escalated", "held", "deferred_cap"):
        for item in fo.get(bucket) or []:
            if isinstance(item, dict) and item.get("title"):
                titles.add(str(item["title"]))
    return titles


def test_p0_r9_1_autopilot_dry_run_followons_sidecar_lp_quarantined_and_mount_vault(tmp_path: Path) -> None:
    repo = _make_r9_repo(tmp_path)
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )
    srv_default = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
    )
    try:
        # Default local_cli() server must NOT let X-CNS-Scopes widen into mount:vault.
        st_esc, _, b_esc = _invoke_site(
            srv_default,
            "GET",
            "/api/autopilot/dry-run?epic=EPIC_006_MNT",
            headers={"X-CNS-Scopes": "public,mount:vault"},
        )
        assert st_esc == 200
        assert json.loads(b_esc.decode("utf-8")).get("candidate_cards") == []
    finally:
        srv_default.server_close()

    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=v_all,
    )
    try:
        # 1. X-CNS-Scopes: public -> zero LP/RP/mount leaks across candidates, quarantined_cards, followons
        st_pub, _hp, b_pub = _invoke_site(
            srv, "GET", "/api/autopilot/dry-run?max_workers=10", headers={"X-CNS-Scopes": "public"}
        )
        assert st_pub == 200
        d_pub = json.loads(b_pub.decode("utf-8"))
        assert "EPIC_001_PUB/S2-SIDECAR-LP" not in (d_pub.get("candidate_cards") or [])
        assert "EPIC_006_MNT/S1-MNT" not in (d_pub.get("candidate_cards") or [])
        assert "EPIC_001_PUB/S4-LP-QUAR" not in (d_pub.get("quarantined_cards") or [])
        assert "EPIC_001_PUB/S5-RP-QUAR" not in (d_pub.get("quarantined_cards") or [])
        titles_pub = _dump_followon_titles(d_pub)
        assert "TOP_SECRET_LP_FOLLOWON_TITLE" not in titles_pub
        assert "REPO_PRIVATE_FOLLOWON_TITLE" not in titles_pub
        assert "VAULT_MOUNT_FOLLOWON_TITLE" not in titles_pub
        assert "PUBLIC_FOLLOWON_TITLE" in titles_pub

        # 2. X-CNS-Scopes: public,repo_private -> still blocks LP sidecar, LP quarantine, LP followon, and mount:vault
        st_rp, _hrp, b_rp = _invoke_site(
            srv, "GET", "/api/autopilot/dry-run?max_workers=10", headers={"X-CNS-Scopes": "public,repo_private"}
        )
        assert st_rp == 200
        d_rp = json.loads(b_rp.decode("utf-8"))
        assert "EPIC_001_PUB/S2-SIDECAR-LP" not in (d_rp.get("candidate_cards") or [])
        assert "EPIC_006_MNT/S1-MNT" not in (d_rp.get("candidate_cards") or [])
        assert "EPIC_001_PUB/S4-LP-QUAR" not in (d_rp.get("quarantined_cards") or [])
        assert "EPIC_001_PUB/S5-RP-QUAR" in (d_rp.get("quarantined_cards") or [])
        titles_rp = _dump_followon_titles(d_rp)
        assert "TOP_SECRET_LP_FOLLOWON_TITLE" not in titles_rp
        assert "VAULT_MOUNT_FOLLOWON_TITLE" not in titles_rp

        # 3. X-CNS-Scopes: public,repo_private,local_private -> sees LP items, still hides mount:vault
        st_lp, _hlp, b_lp = _invoke_site(
            srv,
            "GET",
            "/api/autopilot/dry-run?max_workers=10",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st_lp == 200
        d_lp = json.loads(b_lp.decode("utf-8"))
        assert "EPIC_001_PUB/S2-SIDECAR-LP" in (d_lp.get("candidate_cards") or [])
        assert "EPIC_006_MNT/S1-MNT" not in (d_lp.get("candidate_cards") or [])
        assert "EPIC_001_PUB/S4-LP-QUAR" in (d_lp.get("quarantined_cards") or [])
        assert "EPIC_001_PUB/S5-RP-QUAR" in (d_lp.get("quarantined_cards") or [])
        titles_lp = _dump_followon_titles(d_lp)
        assert "TOP_SECRET_LP_FOLLOWON_TITLE" in titles_lp
        assert "VAULT_MOUNT_FOLLOWON_TITLE" not in titles_lp

        # 4. X-CNS-Scopes: public,mount:vault on EPIC_006_MNT returns EPIC_006_MNT/S1-MNT!
        st_mv, _hmv, b_mv = _invoke_site(
            srv,
            "GET",
            "/api/autopilot/dry-run?epic=EPIC_006_MNT",
            headers={"X-CNS-Scopes": "public,mount:vault"},
        )
        assert st_mv == 200
        d_mv = json.loads(b_mv.decode("utf-8"))
        assert d_mv.get("candidate_cards") == ["EPIC_006_MNT/S1-MNT"]
        titles_mv = _dump_followon_titles(d_mv)
        assert "TOP_SECRET_LP_FOLLOWON_TITLE" not in titles_mv
        assert "REPO_PRIVATE_FOLLOWON_TITLE" not in titles_mv

        # 5. Direct EPIC_006_MNT query without mount:vault returns empty candidate_cards
        for denied_hdr in ("public", "public,repo_private", "public,repo_private,local_private"):
            st_d, _hd, b_d = _invoke_site(
                srv,
                "GET",
                "/api/autopilot/dry-run?epic=EPIC_006_MNT",
                headers={"X-CNS-Scopes": denied_hdr},
            )
            assert st_d == 200
            assert json.loads(b_d.decode("utf-8")).get("candidate_cards") == [], denied_hdr
    finally:
        srv.server_close()

    # 6. Direct cns_followon.triage_open_followons_for_autopilot honors viewer= cleanly
    v_pub = cns_storage.ViewerContext.create(viewer_id="pub", visible=frozenset({"public"}))
    v_rp = cns_storage.ViewerContext.create(viewer_id="rp", visible=frozenset({"public", "repo_private"}))
    v_mv = cns_storage.ViewerContext.create(viewer_id="mv", visible=frozenset({"public", "mount:vault"}))
    t_pub = _dump_followon_titles({"followons": cns_followon.triage_open_followons_for_autopilot(repo, dry_run=True, viewer=v_pub)})
    assert t_pub == {"PUBLIC_FOLLOWON_TITLE"}
    v_lp = cns_storage.ViewerContext.create(viewer_id="lp", visible=frozenset({"public", "repo_private", "local_private"}))
    t_rp = _dump_followon_titles({"followons": cns_followon.triage_open_followons_for_autopilot(repo, dry_run=True, viewer=v_rp)})
    assert "TOP_SECRET_LP_FOLLOWON_TITLE" not in t_rp
    assert "VAULT_MOUNT_FOLLOWON_TITLE" not in t_rp
    assert "PUBLIC_FOLLOWON_TITLE" in t_rp
    t_lp = _dump_followon_titles({"followons": cns_followon.triage_open_followons_for_autopilot(repo, dry_run=True, viewer=v_lp)})
    assert {"PUBLIC_FOLLOWON_TITLE", "REPO_PRIVATE_FOLLOWON_TITLE", "TOP_SECRET_LP_FOLLOWON_TITLE"}.issubset(t_lp)
    assert "VAULT_MOUNT_FOLLOWON_TITLE" not in t_lp
    t_mv = _dump_followon_titles({"followons": cns_followon.triage_open_followons_for_autopilot(repo, dry_run=True, viewer=v_mv)})
    assert t_mv == {"PUBLIC_FOLLOWON_TITLE", "VAULT_MOUNT_FOLLOWON_TITLE"}


def test_p0_r9_1_autopilot_dry_run_sqlite_local_scope_gating(tmp_path: Path) -> None:
    repo = tmp_path / "r9_sqlite"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "r9_sqlite",
        "privacy": {"repo_posture": "private_team"},
        "storage": {"default_backend": "sqlite_local"},
        "modules": {"autopilot": {"enabled": True}},
        "autopilot": {"enabled": True},
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})

    store = cns_storage_sqlite.SqliteLocalStore(mount_id="default", repo_root=repo)
    ref_lp = cns_storage.ObjRef(
        backend="sqlite_local",
        mount="default",
        logical_key="specs/EPIC_001_PUB/_cns/work/S1-SQL-LP.md",
    )
    ref_mv = cns_storage.ObjRef(
        backend="sqlite_local",
        mount="default",
        logical_key="specs/EPIC_001_PUB/_cns/work/S2-SQL-MV.md",
    )
    ref_pub = cns_storage.ObjRef(
        backend="sqlite_local",
        mount="default",
        logical_key="specs/EPIC_001_PUB/_cns/work/S3-SQL-PUB.md",
    )
    store.write_cas(
        ref_lp,
        "---\nid: S1-SQL-LP\ntitle: SqliteLP\nstage: S1\nstatus: todo\nrisk: low\nestimated_effort: S\n---\n\nLP\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
    )
    store.write_cas(
        ref_mv,
        "---\nid: S2-SQL-MV\ntitle: SqliteVault\nstage: S1\nstatus: todo\nrisk: low\nestimated_effort: S\n---\n\nMV\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )
    store.write_cas(
        ref_pub,
        "---\nid: S3-SQL-PUB\ntitle: SqlitePub\nstage: S1\nstatus: todo\nrisk: low\nestimated_effort: S\n---\n\nPUB\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )

    v_pub = cns_storage.ViewerContext.create(viewer_id="pub", visible=frozenset({"public"}))
    v_mv = cns_storage.ViewerContext.create(viewer_id="mv", visible=frozenset({"public", "mount:vault"}))

    res_pub = autopilot_mod.dispatch_epic(repo, epic_path="EPIC_001_PUB", dry_run=True, once=True, max_workers=5, viewer=v_pub)
    assert res_pub["candidate_cards"] == ["EPIC_001_PUB/S3-SQL-PUB"]

    res_mv = autopilot_mod.dispatch_epic(repo, epic_path="EPIC_001_PUB", dry_run=True, once=True, max_workers=5, viewer=v_mv)
    assert "EPIC_001_PUB/S2-SQL-MV" in res_mv["candidate_cards"]
    assert "EPIC_001_PUB/S1-SQL-LP" not in res_mv["candidate_cards"]


def test_p1_r9_1_http_routes_block_mount_vault_for_local_private_viewer(tmp_path: Path) -> None:
    repo = _make_r9_repo(tmp_path, name="r9_http_mount")
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=v_all,
    )
    srv_default = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
    )
    fake_raw_wts = [
        {"path": str(repo / "wt_pub"), "is_primary": False, "is_linked": True, "exists": True, "branch": "wt/EPIC_001_PUB/S1-PUB", "head_sha": "aaa111"},
        {"path": str(repo / "wt_mnt"), "is_primary": False, "is_linked": True, "exists": True, "branch": "wt/EPIC_006_MNT/S1-MNT", "head_sha": "bbb222"},
        {"path": str(repo / "wt_sc"), "is_primary": False, "is_linked": True, "exists": True, "branch": "wt/EPIC_001_PUB/S2-SC", "head_sha": "ccc333"},
    ]
    fake_bakeoffs = [
        {"card_uid": "EPIC_001_PUB/S1-PUB", "card_is_private": False, "title": "pub"},
        {"card_uid": "EPIC_006_MNT/S1-MNT", "card_is_private": False, "title": "mnt"},
        {"card_uid": "EPIC_001_PUB/S2-SC", "card_is_private": False, "title": "sc"},
    ]
    try:
        checks = [
            (srv, {"X-CNS-Scopes": "public,repo_private,local_private"}),
            (srv_default, {}),
        ]
        for s_obj, hdrs in checks:
            # dirty-diff
            st_dd1, _, _ = _invoke_site(s_obj, "GET", "/api/card/dirty-diff?epic=EPIC_006_MNT&card=S1-MNT", headers=hdrs)
            assert st_dd1 == 403, (hdrs, st_dd1)
            st_dd2, _, _ = _invoke_site(s_obj, "GET", "/api/card/dirty-diff?epic=EPIC_001_PUB&card=S2-SC", headers=hdrs)
            assert st_dd2 == 403, (hdrs, st_dd2)
            # attempts
            st_at, _, _ = _invoke_site(s_obj, "GET", "/api/card/attempts?epic=EPIC_006_MNT&card=S1-MNT", headers=hdrs)
            assert st_at == 403, (hdrs, st_at)
            # doc
            st_doc, _, _ = _invoke_site(s_obj, "GET", "/api/doc?path=specs/EPIC_006_MNT/_cns/work/S1-MNT.md", headers=hdrs)
            assert st_doc == 403, (hdrs, st_doc)
            # lifecycle
            st_lc, _, b_lc = _invoke_site(s_obj, "GET", "/api/cards/lifecycle", headers=hdrs)
            assert st_lc == 200
            lc_uids = {r.get("uid") for r in json.loads(b_lc.decode("utf-8")).get("archived") or []}
            assert "EPIC_006_MNT/S2-MNT-ARCH" not in lc_uids, hdrs
            # worktrees
            with patch.object(cns_site.cns_worktree, "discover_worktrees", return_value=fake_raw_wts), patch.object(
                cns_site.cns_worktree, "gc_worktrees", return_value={"eligible": [], "skipped": []}
            ), patch.object(
                cns_site.cns_worktree, "verify_branch_merged", return_value={"merged": False, "method": "mock"}
            ):
                st_wt, _, b_wt = _invoke_site(s_obj, "GET", "/api/worktrees", headers=hdrs)
            assert st_wt == 200
            wt_ids = {
                (
                    (w.get("bound_card") or {}).get("epic_id"),
                    (w.get("bound_card") or {}).get("id"),
                )
                for w in json.loads(b_wt.decode("utf-8")).get("worktrees") or []
                if isinstance(w.get("bound_card"), dict)
            }
            assert ("EPIC_006_MNT", "S1-MNT") not in wt_ids, (hdrs, wt_ids)
            assert ("EPIC_001_PUB", "S2-SC") not in wt_ids, (hdrs, wt_ids)
            assert ("EPIC_001_PUB", "S1-PUB") in wt_ids, (hdrs, wt_ids)
            # bakeoffs
            fake_bo_mod = SimpleNamespace(
                list_bakeoff_reports=lambda *_a, **_kw: fake_bakeoffs,
                render_bakeoff_scorecard_svg=lambda *_a, **_kw: "<svg/>",
            )
            with patch.object(cns_site, "_load_eos_bakeoff", return_value=fake_bo_mod):
                st_bo, _, b_bo = _invoke_site(s_obj, "GET", "/api/bakeoffs", headers=hdrs)
            assert st_bo == 200
            bo_uids = {r["card_uid"] for r in json.loads(b_bo.decode("utf-8")).get("reports") or []}
            assert bo_uids == {"EPIC_001_PUB/S1-PUB"}, (hdrs, bo_uids)

        # Positive checks when mount:vault IS granted
        mv_hdrs = {"X-CNS-Scopes": "public,mount:vault"}
        st_dd1_ok, _, _ = _invoke_site(srv, "GET", "/api/card/dirty-diff?epic=EPIC_006_MNT&card=S1-MNT", headers=mv_hdrs)
        assert st_dd1_ok == 200
        st_dd2_ok, _, _ = _invoke_site(srv, "GET", "/api/card/dirty-diff?epic=EPIC_001_PUB&card=S2-SC", headers=mv_hdrs)
        assert st_dd2_ok == 200
        st_at_ok, _, _ = _invoke_site(srv, "GET", "/api/card/attempts?epic=EPIC_006_MNT&card=S1-MNT", headers=mv_hdrs)
        assert st_at_ok == 200
        st_doc_ok, _, b_doc_ok = _invoke_site(srv, "GET", "/api/doc?path=specs/EPIC_006_MNT/_cns/work/S1-MNT.md", headers=mv_hdrs)
        assert st_doc_ok == 200 and b"MNT_ONLY_SENTINEL" in b_doc_ok
        st_lc_ok, _, b_lc_ok = _invoke_site(srv, "GET", "/api/cards/lifecycle", headers=mv_hdrs)
        assert st_lc_ok == 200
        lc_uids_ok = {r.get("uid") for r in json.loads(b_lc_ok.decode("utf-8")).get("archived") or []}
        assert "EPIC_006_MNT/S2-MNT-ARCH" in lc_uids_ok
        with patch.object(cns_site.cns_worktree, "discover_worktrees", return_value=fake_raw_wts), patch.object(
            cns_site.cns_worktree, "gc_worktrees", return_value={"eligible": [], "skipped": []}
        ), patch.object(
            cns_site.cns_worktree, "verify_branch_merged", return_value={"merged": False, "method": "mock"}
        ):
            st_wt_ok, _, b_wt_ok = _invoke_site(srv, "GET", "/api/worktrees", headers=mv_hdrs)
        assert st_wt_ok == 200
        wt_ids_ok = {
            (
                (w.get("bound_card") or {}).get("epic_id"),
                (w.get("bound_card") or {}).get("id"),
            )
            for w in json.loads(b_wt_ok.decode("utf-8")).get("worktrees") or []
            if isinstance(w.get("bound_card"), dict)
        }
        assert {("EPIC_001_PUB", "S1-PUB"), ("EPIC_006_MNT", "S1-MNT"), ("EPIC_001_PUB", "S2-SC")}.issubset(wt_ids_ok), wt_ids_ok
        fake_bo_mod = SimpleNamespace(
            list_bakeoff_reports=lambda *_a, **_kw: fake_bakeoffs,
            render_bakeoff_scorecard_svg=lambda *_a, **_kw: "<svg/>",
        )
        with patch.object(cns_site, "_load_eos_bakeoff", return_value=fake_bo_mod):
            st_bo_ok, _, b_bo_ok = _invoke_site(srv, "GET", "/api/bakeoffs", headers=mv_hdrs)
        assert st_bo_ok == 200
        bo_uids_ok = {r["card_uid"] for r in json.loads(b_bo_ok.decode("utf-8")).get("reports") or []}
        assert bo_uids_ok == {"EPIC_001_PUB/S1-PUB", "EPIC_006_MNT/S1-MNT", "EPIC_001_PUB/S2-SC"}
    finally:
        srv.server_close()
        srv_default.server_close()
