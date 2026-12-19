"""Regression tests for Verifier Round-10 findings P0-R10-2 and P1-R10-2 (item 2)."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
if str(FW) not in sys.path:
    sys.path.insert(0, str(FW))

import cns_gc  # noqa: E402
import cns_mcp  # noqa: E402
import cns_recall  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import cns_triggers  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _write_epic(ep_dir: Path, epic_id: str, *, extra_meta: dict[str, Any] | None = None) -> None:
    meta_dir = ep_dir / "_cns"
    (meta_dir / "work").mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {"id": epic_id, "title": epic_id, "status": "active"}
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
    extra_meta: dict[str, Any] | None = None,
) -> Path:
    dest_dir = ep_dir / "_cns" / "work"
    dest_dir.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {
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
) -> tuple[int, dict[str, str], bytes]:
    handler_cls = srv.RequestHandlerClass  # type: ignore[attr-defined]
    captured: dict[str, Any] = {"status": 0, "headers": {}, "body": b""}
    hdrs = dict(headers or {})
    hdrs.setdefault("Host", "127.0.0.1")

    class _DummySock:
        def makefile(self, *_args: object, **_kwargs: object) -> io.BytesIO:
            return io.BytesIO()

        def close(self) -> None:
            return None

    h = handler_cls.__new__(handler_cls)
    h.rfile = io.BytesIO(b"")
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
        captured["headers"][str(key).lower()] = str(val)

    def _end_headers() -> None:
        return None

    h.send_response = _send_response
    h.send_header = _send_header
    h.end_headers = _end_headers
    if method == "GET":
        h.do_GET()
    else:
        raise ValueError(f"Unsupported method: {method}")
    captured["body"] = h.wfile.getvalue()
    return int(captured["status"]), dict(captured["headers"]), bytes(captured["body"])


def _call_mcp(server: cns_mcp.CnsMcpServer, tool: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        }
    )
    assert isinstance(resp, dict)
    result = resp.get("result") or {}
    is_err = bool(result.get("isError"))
    content = result.get("content") or []
    txt = str(content[0].get("text") or "") if content else "{}"
    try:
        payload = json.loads(txt)
    except ValueError:
        payload = {"raw": txt}
    return is_err, payload


def _make_sidecar_repo(tmp_path: Path, name: str = "r10_b_repo") -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": name,
        "privacy": {"repo_posture": "private_team"},
        "streams": [
            {"id": "main_specs", "kind": "epics_dir", "path": "specs", "visibility": "public"},
            {"id": "team_stream", "kind": "epics_dir", "path": "specs/team", "visibility": "repo_private"},
            {"id": "local_stream_non_dot", "kind": "epics_dir", "path": "specs/secret_local", "private": True},
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(
        pub_ep,
        "S1-PUB",
        "PublicDoneCard",
        status="done",
        body="PUB_SENTINEL",
        extra_meta={"visibility": "public"},
    )
    _write_card(
        pub_ep,
        "S1-PUB-WAIT",
        "PublicWaitingCard",
        status="deferred",
        body="PUB_WAIT_SENTINEL",
        extra_meta={"visibility": "public", "wake_on": {"date": "2020-01-01"}},
    )
    _write_card(
        pub_ep,
        "S2-SIDECAR-LP",
        "SidecarLocalPrivTodo",
        status="deferred",
        body="SIDECAR_LP_SENTINEL",
        extra_meta={"wake_on": {"date": "2020-01-01"}},
    )
    _write_card(
        pub_ep,
        "S2-SC",
        "SidecarMountVaultCard",
        status="done",
        body="SIDECAR_MNT_SENTINEL",
    )
    _write_card(
        pub_ep,
        "S3-SC-WAIT",
        "SidecarMountVaultWait",
        status="deferred",
        body="SIDECAR_MNT_WAIT_SENTINEL",
        extra_meta={"wake_on": {"date": "2020-01-01"}},
    )
    _write_card(
        pub_ep,
        "S4-LP-QUAR",
        "QuarantinedLocalPriv",
        status="todo",
        body="LP_QUAR_SENTINEL",
        extra_meta={"private": True, "visibility": "local_private"},
    )
    _write_card(
        pub_ep,
        "S5-RP-QUAR",
        "QuarantinedRepoPriv",
        status="todo",
        body="RP_QUAR_SENTINEL",
        extra_meta={"visibility": "repo_private"},
    )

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

    sc_dir = repo / ".cns-local"
    sc_dir.mkdir(parents=True, exist_ok=True)
    (sc_dir / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "local_private",
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:vault",
                    "specs/EPIC_001_PUB/_cns/work/S3-SC-WAIT.md": "mount:vault",
                },
            }
        ),
        encoding="utf-8",
    )
    return repo


def test_p0_r10_2_sidecar_cards_isolated_in_recall_fts_shards_http_and_mcp(tmp_path: Path) -> None:
    repo = _make_sidecar_repo(tmp_path, "r10_recall_sidecar")
    cns_recall.build_or_refresh_recall_index(repo, force=True)
    cns_recall.sync_recall_shards_from_index(repo)

    db_path = cns_recall.recall_index_path(repo)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        docs = {
            str(r["card_id"]): (int(r["is_private"]), str(r["scope_id"]), str(r["visibility"]))
            for r in conn.execute("SELECT card_id, is_private, scope_id, visibility FROM docs").fetchall()
        }
        assert docs["S1-PUB"][:2] == (0, "public")
        assert docs["S2-SIDECAR-LP"][:2] == (1, "local_private")
        assert docs["S2-SC"][:2] == (1, "mount:vault")
        assert docs["S1-MNT"][:2] == (1, "mount:vault")
        assert docs["S4-LP-QUAR"][:2] == (1, "local_private")
        assert docs["S5-RP-QUAR"][:2] == (1, "repo_private")

        pub_fts = {
            str(r["doc_id"])
            for r in conn.execute("SELECT doc_id FROM fts_public").fetchall()
        }
        assert "card:EPIC_001_PUB/S1-PUB" in pub_fts
        assert "card:EPIC_001_PUB/S2-SIDECAR-LP" not in pub_fts
        assert "card:EPIC_001_PUB/S2-SC" not in pub_fts
        assert "card:EPIC_006_MNT/S1-MNT" not in pub_fts
        assert "card:EPIC_001_PUB/S4-LP-QUAR" not in pub_fts
        assert "card:EPIC_001_PUB/S5-RP-QUAR" not in pub_fts

        pub_chunks = {
            str(r["doc_id"])
            for r in conn.execute("SELECT doc_id FROM doc_chunks").fetchall()
        }
        assert "card:EPIC_001_PUB/S2-SIDECAR-LP" not in pub_chunks
        assert "card:EPIC_001_PUB/S2-SC" not in pub_chunks
        assert "card:EPIC_006_MNT/S1-MNT" not in pub_chunks
    finally:
        conn.close()

    # Card index also isolates sidecar cards strictly
    cns_recall.refresh_card_index(repo, force=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        crows = {
            str(r["card_id"]): (int(r["is_private"]), str(r["scope_id"]))
            for r in conn.execute("SELECT card_id, is_private, scope_id FROM card_index").fetchall()
        }
        assert crows["S1-PUB"] == (0, "public")
        assert crows["S2-SIDECAR-LP"] == (1, "local_private")
        assert crows["S2-SC"] == (1, "mount:vault")
        assert crows["S1-MNT"] == (1, "mount:vault")
        assert crows["S5-RP-QUAR"] == (1, "repo_private")

        pub_card_rids = {
            int(r["rowid"])
            for r in conn.execute("SELECT rowid FROM card_fts_public").fetchall()
        }
        all_card_rids = {
            str(r["card_id"]): int(r["rid"])
            for r in conn.execute("SELECT card_id, rid FROM card_index").fetchall()
        }
        assert all_card_rids["S1-PUB"] in pub_card_rids
        assert all_card_rids["S2-SIDECAR-LP"] not in pub_card_rids
        assert all_card_rids["S2-SC"] not in pub_card_rids
        assert all_card_rids["S1-MNT"] not in pub_card_rids
    finally:
        conn.close()

    # HTTP GET /api/recall across viewer scopes
    v_all = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
        viewer_id="all_scopes",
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
    try:
        code, _hdrs, raw = _invoke_site(
            srv, "GET", "/api/recall?q=SENTINEL&exclude_private=0", headers={"X-CNS-Scopes": "public"}
        )
        assert code == 200
        pub_text = raw.decode("utf-8")
        assert "S2-SIDECAR-LP" not in pub_text
        assert "SIDECAR_LP_SENTINEL" not in pub_text
        assert "S2-SC" not in pub_text
        assert "SIDECAR_MNT_SENTINEL" not in pub_text
        assert "S1-MNT" not in pub_text
        assert "S4-LP-QUAR" not in pub_text
        assert "S5-RP-QUAR" not in pub_text
        assert "S1-PUB" in pub_text

        code, _hdrs, raw = _invoke_site(
            srv, "GET", "/api/recall?q=SENTINEL&exclude_private=0", headers={"X-CNS-Scopes": "public,mount:vault"}
        )
        assert code == 200
        mnt_text = raw.decode("utf-8")
        assert "S2-SC" in mnt_text
        assert "S1-MNT" in mnt_text
        assert "S2-SIDECAR-LP" not in mnt_text
        assert "S4-LP-QUAR" not in mnt_text
        assert "S5-RP-QUAR" not in mnt_text

        code, _hdrs, raw = _invoke_site(
            srv,
            "GET",
            "/api/recall?q=SENTINEL&exclude_private=0",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert code == 200
        lp_text = raw.decode("utf-8")
        assert "S2-SIDECAR-LP" in lp_text
        assert "S4-LP-QUAR" in lp_text
        assert "S5-RP-QUAR" in lp_text
        assert "S2-SC" not in lp_text
        assert "S1-MNT" not in lp_text
    finally:
        srv.server_close()

    # MCP cns_recall_related across allowed_scopes
    mcp_pub = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    is_err, payload = _call_mcp(mcp_pub, "cns_recall_related", {"query": "SENTINEL", "exclude_private": False})
    assert not is_err
    pub_dump = json.dumps(payload)
    assert "S1-PUB" in pub_dump
    assert "S2-SIDECAR-LP" not in pub_dump
    assert "S2-SC" not in pub_dump
    assert "S1-MNT" not in pub_dump
    assert "S4-LP-QUAR" not in pub_dump
    assert "S5-RP-QUAR" not in pub_dump
    assert "SIDECAR_LP_SENTINEL" not in pub_dump
    assert "SIDECAR_MNT_SENTINEL" not in pub_dump

    v_mnt = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:vault"}), viewer_id="mcp_mnt")
    mcp_mnt = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "mount:vault"], viewer=v_mnt)
    is_err, payload = _call_mcp(mcp_mnt, "cns_recall_related", {"query": "SENTINEL", "exclude_private": False})
    assert not is_err
    mnt_dump = json.dumps(payload)
    assert "S2-SC" in mnt_dump
    assert "S1-MNT" in mnt_dump
    assert "S2-SIDECAR-LP" not in mnt_dump
    assert "S4-LP-QUAR" not in mnt_dump
    assert "S5-RP-QUAR" not in mnt_dump

    mcp_lp = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"])
    is_err, payload = _call_mcp(mcp_lp, "cns_recall_related", {"query": "SENTINEL", "exclude_private": False})
    assert not is_err
    lp_dump = json.dumps(payload)
    assert "S2-SIDECAR-LP" in lp_dump
    assert "S2-SC" not in lp_dump
    assert "S1-MNT" not in lp_dump


def test_p0_r10_2_sidecar_scope_change_invalidates_card_index_and_clamps_card_attr(tmp_path: Path) -> None:
    repo = _make_sidecar_repo(tmp_path, "r10_card_idx_inval")
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    flip_card = _write_card(pub_ep, "S9-FLIP", "FlipCard", status="todo", body="FLIP_SENTINEL")
    orig_st = flip_card.stat()

    cns_recall.refresh_card_index(repo, force=True)
    db_path = cns_recall.recall_index_path(repo)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT is_private, scope_id FROM card_index WHERE card_id = 'S9-FLIP'").fetchone()
        assert row is not None and (int(row["is_private"]), str(row["scope_id"])) == (0, "public")
    finally:
        conn.close()

    # Flip S9-FLIP to mount:vault strictly via sidecar (card mtime untouched)
    sc_path = repo / ".cns-local" / "storage_scopes_default.json"
    sc_data = json.loads(sc_path.read_text(encoding="utf-8"))
    sc_data["scopes"]["specs/EPIC_001_PUB/_cns/work/S9-FLIP.md"] = "mount:vault"
    sc_path.write_text(json.dumps(sc_data), encoding="utf-8")
    os.utime(flip_card, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))

    cns_recall.refresh_card_index(repo)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT is_private, scope_id FROM card_index WHERE card_id = 'S9-FLIP'").fetchone()
        assert row is not None and (int(row["is_private"]), str(row["scope_id"])) == (1, "mount:vault")
    finally:
        conn.close()

    # Also verify _build_card_index_record preserves getattr(card, "scope_id", None) monotonically
    class _StubCard:
        id = "S10-ATTR"
        title = "AttrCard"
        status = "todo"
        stage = "S1"
        meta = {"id": "S10-ATTR", "title": "AttrCard", "visibility": "public"}
        scope_id = "mount:vault"
        body = "hello"

        def opt(self, k: str) -> str:
            return str(self.meta.get(k) or "")

        def lst(self, _k: str) -> list[str]:
            return []

    rec, _fts = cns_recall._build_card_index_record(
        _StubCard(),
        root=repo,
        epic_id="EPIC_001_PUB",
        epic_dir="specs/EPIC_001_PUB",
        ep_root=pub_ep,
        rel_path="specs/EPIC_001_PUB/_cns/work/S10-ATTR.md",
        mtime_ns=1,
        size=10,
        ep_is_private=False,
        ep_stream_id="main_specs",
        ep_stream_aliases=[],
        policy={},
        priv_rels=[],
    )
    assert rec["is_private"] == 1
    assert rec["scope_id"] == "mount:vault"
    assert rec["visibility"] == "mount:vault"


def test_p1_r10_2_wake_triggers_and_gc_shipped_skip_out_of_scope_sidecar_cards(tmp_path: Path) -> None:
    repo = _make_sidecar_repo(tmp_path, "r10_triggers_gc")
    v_all = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
        viewer_id="all_scopes",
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
    try:
        # GET /api/wake-triggers across scopes (must return 200, never 403 or leak cns:// URIs)
        for scopes_hdr, expect_in, expect_out in (
            ("public", ["S1-PUB-WAIT"], ["S2-SIDECAR-LP", "S3-SC-WAIT", "S2-SC", "EPIC_006_MNT", "cns://"]),
            ("public,mount:vault", ["S1-PUB-WAIT", "S3-SC-WAIT"], ["S2-SIDECAR-LP", "cns://"]),
            ("public,repo_private,local_private", ["S1-PUB-WAIT", "S2-SIDECAR-LP"], ["S3-SC-WAIT", "S2-SC", "EPIC_006_MNT", "cns://"]),
        ):
            code, _hdrs, raw = _invoke_site(
                srv, "GET", "/api/wake-triggers", headers={"X-CNS-Scopes": scopes_hdr}
            )
            body = raw.decode("utf-8")
            assert code == 200, f"wake-triggers failed for {scopes_hdr}: {code} {body}"
            for tok in expect_in:
                assert tok in body, f"expected {tok!r} in wake-triggers for {scopes_hdr}: {body}"
            for tok in expect_out:
                assert tok not in body, f"unexpected {tok!r} leaked in wake-triggers for {scopes_hdr}: {body}"

        # GET /api/gc/shipped across scopes (must return 200, never 403 or leak cns:// URIs)
        for scopes_hdr, expect_out in (
            ("public", ["S2-SIDECAR-LP", "S2-SC", "S3-SC-WAIT", "EPIC_006_MNT", "cns://"]),
            ("public,mount:vault", ["S2-SIDECAR-LP", "cns://"]),
            ("public,repo_private,local_private", ["S2-SC", "S3-SC-WAIT", "EPIC_006_MNT", "cns://"]),
        ):
            code, _hdrs, raw = _invoke_site(
                srv, "GET", "/api/gc/shipped", headers={"X-CNS-Scopes": scopes_hdr}
            )
            body = raw.decode("utf-8")
            assert code == 200, f"gc/shipped failed for {scopes_hdr}: {code} {body}"
            for tok in expect_out:
                assert tok not in body, f"unexpected {tok!r} leaked in gc/shipped for {scopes_hdr}: {body}"
    finally:
        srv.server_close()

    # Non-POSIX sqlite_local store: locked/redacted cards skipped cleanly by wake-triggers & out-of-scope gc
    sq_repo = tmp_path / "r10_sq_trig_gc"
    sq_repo.mkdir()
    store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=sq_repo,
        db_dir=sq_repo / ".cns-local" / "store",
        default_scope="public",
    )
    store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_001_PUB/_cns/EPIC.md"),
        "---\nid: EPIC_001_PUB\ntitle: Pub\nstatus: active\nvisibility: public\n---\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_001_PUB/_cns/work/S1-PUB.md"),
        "---\nid: S1-PUB\ntitle: PubDone\nstatus: done\nvisibility: public\n---\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="public",
    )
    store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_001_PUB/_cns/work/S2-MNT.md"),
        "---\nid: S2-MNT\ntitle: MntCard\nstatus: deferred\nwake_on:\n  date: '2020-01-01'\n---\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )
    lp_viewer = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private"}),
        viewer_id="lp_viewer",
    )
    res_gc = cns_gc.scan_shipped_drift(sq_repo, include_private=True, store=store, viewer=lp_viewer)
    assert "S2-MNT" not in json.dumps(res_gc)
    res_tr = cns_triggers.scan_repo_wake_triggers(sq_repo, exclude_private=False, store=store, viewer=lp_viewer)
    assert "S2-MNT" not in json.dumps(res_tr)

    # In-scope unexpected lock in cns_gc with include_private=True still raises loudly
    class _InScopeLockWrapper:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        def read(self, ref: Any, *, viewer: Any, max_bytes: int | None = None) -> Any:
            if ref.logical_key.endswith("S1-PUB.md"):
                return cns_storage.Locked(ref=ref, scope_id="public", reason="forced_in_scope_lock")
            return self._inner.read(ref, viewer=viewer, max_bytes=max_bytes)

    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_gc.scan_shipped_drift(sq_repo, include_private=True, store=_InScopeLockWrapper(store), viewer=lp_viewer)
