"""Regression tests for Verifier Round-7 finding P0-R7-1 (a, b, c, d)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
if str(FW) not in sys.path:
    sys.path.insert(0, str(FW))

import cns_backlog  # noqa: E402
import cns_bulk  # noqa: E402
import cns_hygiene  # noqa: E402
import cns_mcp  # noqa: E402
import cns_replay  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams as streams_mod  # noqa: E402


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
) -> Path:
    work = ep_dir / "_cns" / "work"
    work.mkdir(parents=True, exist_ok=True)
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
    out = work / f"{card_id}.md"
    out.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    return out


def _make_r7_stream_repo(tmp_path: Path, name: str = "r7_stream_repo", *, posture: str = "private_team") -> tuple[Path, Path, Path]:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": name,
        "privacy": {"repo_posture": posture},
        "streams": [
            {
                "id": "team_stream",
                "kind": "epics_dir",
                "path": "specs/team",
                "visibility": "repo_private",
            },
            {
                "id": "local_stream_non_dot",
                "kind": "epics_dir",
                "path": "specs/secret_local",
                "private": True,
            },
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    team_ep = repo / "specs" / "team" / "EPIC_002_STR"
    _write_epic(team_ep, "EPIC_002_STR")
    _write_card(team_ep, "S1-STR", "StreamInheritedTeamCard", body="TEAM_ONLY_DOC_SENTINEL", extra_meta={"persona": "team_persona"})

    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(pub_ep, "S1-PUB", "PublicVisibleCard", body="PUBLIC_OK_SENTINEL", extra_meta={"visibility": "public"})

    return repo, team_ep, pub_ep


def _invoke_site(srv, method: str, target: str, *, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    import io

    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    buf = io.BytesIO()

    class _FakeSocket:
        def makefile(self, mode: str, *_a, **_kw):
            if "r" in mode:
                raw = f"{method} {target} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                for k, v in hdrs.items():
                    raw += f"{k}: {v}\r\n"
                raw += "\r\n"
                return io.BytesIO(raw.encode("utf-8"))
            return buf

        def sendall(self, data: bytes) -> None:
            buf.write(data)

        def close(self) -> None:
            pass

    srv.RequestHandlerClass(_FakeSocket(), ("127.0.0.1", 12345), srv)
    raw_resp = buf.getvalue()
    head_bytes, _, body = raw_resp.partition(b"\r\n\r\n")
    lines = head_bytes.decode("latin1").split("\r\n")
    status = int(lines[0].split()[1])
    resp_hdrs: dict[str, str] = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            resp_hdrs[k.strip().lower()] = v.strip()
    return status, resp_hdrs, body


def _call_mcp(server: cns_mcp.CnsMcpServer, tool: str, args: dict) -> tuple[bool, dict]:
    resp = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
    )
    assert resp is not None
    res = resp.get("result") or {}
    is_err = bool(res.get("isError"))
    content = res.get("content") or []
    txt = content[0]["text"] if content else "{}"
    return is_err, json.loads(txt)


def test_p0_r7_1a_git_plain_store_monotonic_scope_floor(tmp_path: Path) -> None:
    repo, _team_ep, _pub_ep = _make_r7_stream_repo(tmp_path)

    # Local-private epic with child claiming visibility: public MUST stay local_private
    lp_ep = repo / "specs" / "EPIC_003_LPE"
    _write_epic(lp_ep, "EPIC_003_LPE", extra_meta={"private": True, "visibility": "local_private"})
    _write_card(lp_ep, "S1-WIDEN", "AttemptedWidenCard", body="LP_SECRET_SENTINEL", extra_meta={"visibility": "public"})

    # Unmarked epic/card in non-.cns-local/ private: true stream
    ls_ep = repo / "specs" / "secret_local" / "EPIC_004_LPR"
    _write_epic(ls_ep, "EPIC_004_LPR")
    _write_card(ls_ep, "S1-LOC", "LocalStreamCard", body="LOCAL_STREAM_SENTINEL")

    # Clean repo_private stream card explicitly claiming visibility: public MUST stay repo_private
    _write_card(repo / "specs" / "team" / "EPIC_002_STR", "S2-WIDEN", "TeamWidenCard", body="TEAM_WIDEN_SENTINEL", extra_meta={"visibility": "public"})

    store = cns_storage_git.GitPlainStore(repo)
    pub_v = cns_storage.ViewerContext.public_only()
    team_v = cns_storage.ViewerContext.create("team", visible=frozenset({"public", "repo_private"}))
    local_v = cns_storage.ViewerContext.local_cli()

    # 1. Stream-inherited repo_private is Locked to public_only, Readable to public+repo_private
    ref_str = cns_storage.ObjRef("git_plain", "default", "specs/team/EPIC_002_STR/_cns/work/S1-STR.md")
    res_pub = store.read(ref_str, viewer=pub_v)
    assert isinstance(res_pub, cns_storage.Locked), res_pub
    assert res_pub.scope_id == "repo_private"
    res_team = store.read(ref_str, viewer=team_v)
    assert isinstance(res_team, cns_storage.Readable)
    assert res_team.scope_id == "repo_private"

    # 2. Child with visibility: public inside repo_private stream stays repo_private
    ref_tw = cns_storage.ObjRef("git_plain", "default", "specs/team/EPIC_002_STR/_cns/work/S2-WIDEN.md")
    res_tw_pub = store.read(ref_tw, viewer=pub_v)
    assert isinstance(res_tw_pub, cns_storage.Locked), res_tw_pub
    assert res_tw_pub.scope_id == "repo_private"
    assert isinstance(store.read(ref_tw, viewer=team_v), cns_storage.Readable)

    # 3. Child with visibility: public inside local_private epic stays local_private
    ref_widen = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_003_LPE/_cns/work/S1-WIDEN.md")
    res_w_pub = store.read(ref_widen, viewer=pub_v)
    assert isinstance(res_w_pub, cns_storage.Locked), res_w_pub
    assert res_w_pub.scope_id == "local_private"
    res_w_team = store.read(ref_widen, viewer=team_v)
    assert isinstance(res_w_team, cns_storage.Locked), res_w_team
    assert res_w_team.scope_id == "local_private"
    res_w_loc = store.read(ref_widen, viewer=local_v)
    assert isinstance(res_w_loc, cns_storage.Readable)
    assert res_w_loc.scope_id == "local_private"

    # 4. Non-.cns-local/ private: true stream evaluates to local_private
    ref_loc = cns_storage.ObjRef("git_plain", "default", "specs/secret_local/EPIC_004_LPR/_cns/work/S1-LOC.md")
    res_l_pub = store.read(ref_loc, viewer=pub_v)
    assert isinstance(res_l_pub, cns_storage.Locked), res_l_pub
    assert res_l_pub.scope_id == "local_private"
    assert isinstance(store.read(ref_loc, viewer=team_v), cns_storage.Locked)
    assert isinstance(store.read(ref_loc, viewer=local_v), cns_storage.Readable)

    # 5. Monotonic helper ordering: local_private > isolated > repo_private > public
    assert cns_storage_git._more_restrictive_scope("public", "repo_private") == "repo_private"
    assert cns_storage_git._more_restrictive_scope("repo_private", "mount:vault") == "mount:vault"
    assert cns_storage_git._more_restrictive_scope("mount:vault", "local_private") == "local_private"
    assert cns_storage_git._more_restrictive_scope("public", "local_private") == "local_private"
    assert cns_storage_git._more_restrictive_scope("mount:a", "tenant:b") == "local_private"

    # 6. Public card stays Readable to public_only
    ref_pub = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_001_PUB/_cns/work/S1-PUB.md")
    res_ok = store.read(ref_pub, viewer=pub_v)
    assert isinstance(res_ok, cns_storage.Readable)
    assert res_ok.scope_id == "public"

    # 7. Scope sidecar claiming "public" cannot downgrade stream or parent-epic floor
    sidecar = repo / ".cns-local" / "storage_scopes_default.json"
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/team/EPIC_002_STR/_cns/work/S1-STR.md": "public",
                    "specs/EPIC_003_LPE/_cns/work/S1-WIDEN.md": "public",
                },
            }
        ),
        encoding="utf-8",
    )
    assert isinstance(store.read(ref_str, viewer=pub_v), cns_storage.Locked)
    assert isinstance(store.read(ref_widen, viewer=team_v), cns_storage.Locked)


def test_p0_r7_1b_site_http_and_streams_private_scope(tmp_path: Path) -> None:
    repo, _team_ep, _pub_ep = _make_r7_stream_repo(tmp_path)

    # streams.collect_private_board_scope recognizes repo_private streams
    p_scope = streams_mod.collect_private_board_scope(repo)
    assert "EPIC_002_STR" in p_scope["priv_epic_names"]
    assert "EPIC_002_STR/S1-STR" in p_scope["priv_card_uids"]
    assert "EPIC_001_PUB" not in p_scope["priv_epic_names"]

    # _collect_orchestration_snapshot hides stream-inherited repo_private from public_only
    orch_pub = cns_site._collect_orchestration_snapshot(
        repo,
        epic_mod=epic_mod,
        exclude_private=True,
        viewer=cns_storage.ViewerContext.public_only(),
    )
    orch_pub_dump = json.dumps(orch_pub)
    assert "EPIC_002_STR" not in orch_pub_dump
    assert "S1-STR" not in orch_pub_dump
    assert "team_persona" not in orch_pub_dump

    # _collect_orchestration_snapshot STILL shows clean repo_private to public+repo_private viewer
    team_v = cns_storage.ViewerContext.create("team", visible=frozenset({"public", "repo_private"}))
    orch_team = cns_site._collect_orchestration_snapshot(
        repo,
        epic_mod=epic_mod,
        exclude_private=False,
        viewer=team_v,
    )
    orch_team_dump = json.dumps(orch_team)
    assert "S1-STR" in orch_team_dump

    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
    )
    try:
        # GET /api/doc with X-CNS-Scopes: public -> 403
        st_doc, _h_doc, b_doc = _invoke_site(
            srv,
            "GET",
            "/api/doc?path=specs/team/EPIC_002_STR/_cns/work/S1-STR.md",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_doc == 403, (st_doc, b_doc)
        assert b"TEAM_ONLY_DOC_SENTINEL" not in b_doc

        # Public doc remains 200
        st_pdoc, _h_pdoc, b_pdoc = _invoke_site(
            srv,
            "GET",
            "/api/doc?path=specs/EPIC_001_PUB/_cns/work/S1-PUB.md",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_pdoc == 200
        assert b"PUBLIC_OK_SENTINEL" in b_pdoc

        # GET /api/card/dirty-diff with X-CNS-Scopes: public -> 403
        st_dd, _h_dd, b_dd = _invoke_site(
            srv,
            "GET",
            "/api/card/dirty-diff?epic=EPIC_002_STR&card=S1-STR",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_dd == 403, (st_dd, b_dd)
        assert b"TEAM_ONLY_DOC_SENTINEL" not in b_dd

        # GET /api/autopilot/dry-run with X-CNS-Scopes: public omits EPIC_002_STR/S1-STR (installed module path)
        st_dr, _h_dr, b_dr = _invoke_site(
            srv,
            "GET",
            "/api/autopilot/dry-run",
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_dr == 200
        dr_json = json.loads(b_dr.decode("utf-8"))
        cand_uids = set(dr_json.get("candidate_cards") or [])
        assert "EPIC_002_STR/S1-STR" not in cand_uids
        assert "EPIC_001_PUB/S1-PUB" in cand_uids

        # Fallback path (modules/autopilot absent) also omits EPIC_002_STR/S1-STR from ready_items
        from unittest.mock import patch

        with patch.object(cns_site, "_load_cns_autopilot_module", return_value=None):
            st_dr_fb, _h_dr_fb, b_dr_fb = _invoke_site(
                srv,
                "GET",
                "/api/autopilot/dry-run",
                headers={"X-CNS-Scopes": "public"},
            )
        assert st_dr_fb == 200
        dr_fb_json = json.loads(b_dr_fb.decode("utf-8"))
        ready_uids = {it.get("card_uid") for it in dr_fb_json.get("dispatched") or []}
        assert "EPIC_002_STR/S1-STR" not in ready_uids
        assert "EPIC_001_PUB/S1-PUB" in ready_uids
    finally:
        srv.server_close()


def test_p0_r7_1c_replay_excludes_stream_inherited_repo_private(tmp_path: Path) -> None:
    for posture in ("private_team", "local_only"):
        repo, _team_ep, _pub_ep = _make_r7_stream_repo(tmp_path, name=f"r7_replay_{posture}", posture=posture)
        bundle_default = cns_replay.compile_replay_bundle(repo)
        dump_default = json.dumps(bundle_default)
        assert "EPIC_002_STR" not in dump_default, posture
        assert "S1-STR" not in dump_default, posture
        assert "StreamInheritedTeamCard" not in dump_default, posture
        assert "EPIC_001_PUB" in dump_default, posture

        bundle_pub = cns_replay.compile_replay_bundle(repo, viewer=cns_storage.ViewerContext.public_only())
        dump_pub = json.dumps(bundle_pub)
        assert "EPIC_002_STR" not in dump_pub, posture
        assert "S1-STR" not in dump_pub, posture
        assert "StreamInheritedTeamCard" not in dump_pub, posture


def test_p0_r7_1d_bulk_hygiene_backlog_and_mcp_enforce_stream_visibility(tmp_path: Path) -> None:
    repo, _team_ep, _pub_ep = _make_r7_stream_repo(tmp_path)

    # Also add an epic with explicit EPIC.md visibility: repo_private outside team_stream
    ep_rp_direct = repo / "specs" / "EPIC_005_RPD"
    _write_epic(ep_rp_direct, "EPIC_005_RPD", extra_meta={"visibility": "repo_private"})
    _write_card(ep_rp_direct, "S1-RPD", "DirectEpicRepoPrivCard", body="DIRECT_RP_SENTINEL")

    pub_v = cns_storage.ViewerContext.public_only()
    team_v = cns_storage.ViewerContext.create("team", visible=frozenset({"public", "repo_private"}))

    # 1. MCP with allowed_scopes=["public"] hides EPIC_002_STR/S1-STR & EPIC_005_RPD/S1-RPD
    pub_srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    is_err, nb_mcp = _call_mcp(pub_srv, "cns_next_batch", {})
    assert not is_err
    nb_mcp_dump = json.dumps(nb_mcp)
    assert "EPIC_002_STR" not in nb_mcp_dump
    assert "S1-STR" not in nb_mcp_dump
    assert "S1-RPD" not in nb_mcp_dump
    assert "S1-PUB" in nb_mcp_dump

    is_err, hyg_mcp = _call_mcp(pub_srv, "cns_backlog_hygiene", {})
    assert not is_err
    hyg_mcp_dump = json.dumps(hyg_mcp)
    assert "EPIC_002_STR" not in hyg_mcp_dump
    assert "S1-STR" not in hyg_mcp_dump
    assert "S1-RPD" not in hyg_mcp_dump
    assert hyg_mcp["summary"]["total_cards"] == 1

    is_err, bulk_mcp = _call_mcp(pub_srv, "cns_bulk_preview", {"all_epics": True, "add_tags": ["t"]})
    assert not is_err
    bulk_mcp_ids = [c.get("uid") for c in bulk_mcp.get("matched_cards") or []]
    assert "EPIC_002_STR/S1-STR" not in bulk_mcp_ids
    assert "EPIC_005_RPD/S1-RPD" not in bulk_mcp_ids
    assert "EPIC_001_PUB/S1-PUB" in bulk_mcp_ids

    # 2. Direct cns_bulk preview AND apply with public_only MUST NOT match/mutate stream-inherited repo_private
    bulk_pub = cns_bulk.run_bulk_card_operation(
        repo,
        all_epics=True,
        include_private=False,
        add_tags=["should_not_apply"],
        apply=True,
        viewer=pub_v,
        epic_mod=epic_mod,
    )
    matched_pub = [c.get("uid") for c in bulk_pub.get("matched_cards") or []]
    assert matched_pub == ["EPIC_001_PUB/S1-PUB"]
    str_card_text = (repo / "specs" / "team" / "EPIC_002_STR" / "_cns" / "work" / "S1-STR.md").read_text(encoding="utf-8")
    assert "should_not_apply" not in str_card_text

    # Positive check: team_viewer (public + repo_private) sees clean repo_private items in bulk, hygiene, backlog
    bulk_team = cns_bulk.run_bulk_card_operation(
        repo,
        all_epics=True,
        include_private=True,
        add_tags=["t"],
        apply=False,
        viewer=team_v,
        epic_mod=epic_mod,
    )
    matched_team = {c.get("uid") for c in bulk_team.get("matched_cards") or []}
    assert "EPIC_002_STR/S1-STR" in matched_team
    assert "EPIC_005_RPD/S1-RPD" in matched_team
    assert "EPIC_001_PUB/S1-PUB" in matched_team

    # 3. Direct cns_hygiene
    hyg_pub = cns_hygiene.audit_backlog_hygiene(
        repo,
        exclude_private=True,
        include_private=False,
        viewer=pub_v,
        epic_mod=epic_mod,
    )
    hyg_pub_dump = json.dumps(hyg_pub)
    assert "EPIC_002_STR" not in hyg_pub_dump
    assert "S1-STR" not in hyg_pub_dump
    assert "S1-RPD" not in hyg_pub_dump

    hyg_team = cns_hygiene.audit_backlog_hygiene(
        repo,
        exclude_private=False,
        include_private=True,
        viewer=team_v,
        epic_mod=epic_mod,
    )
    hyg_team_dump = json.dumps(hyg_team)
    assert "S1-STR" in hyg_team_dump
    assert "S1-RPD" in hyg_team_dump

    # 4. Direct cns_backlog.build_next_batch_audit
    nb_pub = cns_backlog.build_next_batch_audit(
        repo,
        exclude_private=True,
        viewer=pub_v,
        epic_mod=epic_mod,
    )
    nb_pub_dump = json.dumps(nb_pub)
    assert "EPIC_002_STR" not in nb_pub_dump
    assert "S1-STR" not in nb_pub_dump
    assert "S1-RPD" not in nb_pub_dump
    assert "S1-PUB" in nb_pub_dump

    nb_team = cns_backlog.build_next_batch_audit(
        repo,
        exclude_private=False,
        viewer=team_v,
        epic_mod=epic_mod,
    )
    nb_team_dump = json.dumps(nb_team)
    assert "S1-STR" in nb_team_dump
    assert "S1-RPD" in nb_team_dump

    # 5. Direct cns_backlog.audit_backlog_reconciliation (both stream-inherited & EPIC.md visibility: repo_private)
    rec_pub = cns_backlog.audit_backlog_reconciliation(
        repo,
        exclude_private=True,
        viewer=pub_v,
        epic_mod=epic_mod,
    )
    rec_pub_dump = json.dumps(rec_pub)
    assert "EPIC_002_STR" not in rec_pub_dump
    assert "EPIC_005_RPD" not in rec_pub_dump
    assert "S1-STR" not in rec_pub_dump
    assert "S1-RPD" not in rec_pub_dump
    assert rec_pub["epics_scanned"] == 1
    assert rec_pub["cards_scanned"] == 1

    rec_team = cns_backlog.audit_backlog_reconciliation(
        repo,
        exclude_private=False,
        viewer=team_v,
        epic_mod=epic_mod,
    )
    assert rec_team["epics_scanned"] == 3
    assert rec_team["cards_scanned"] == 3
