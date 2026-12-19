"""Regression tests for Verifier Round-10 finding P1-R10-1 item 2.

Verifies that explicit scoped board shards
``(.cns-board|.eos-board)/scopes/<16-hex>/<file>`` preserve explicit non-public
scopes (``repo_private``, ``mount:*``, ``tenant:*``, ``stream:*``,
``local_private``) on ``GitPlainStore`` and ``SqliteLocalStore`` without ever
allowing ``public`` or weakening regular ``.cns-board/`` / ``.eos-board/`` paths.
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(ROOT), str(FW)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_followon  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_git_repo(repo: Path, *, backend: str = "git_plain") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg: dict = {
        "repo_id": repo.name,
        "privacy": {"repo_posture": "private_team"},
        "modules": {"autopilot": {"enabled": True, "followons": {"enabled": True}}},
    }
    if backend != "git_plain":
        cfg["storage"] = {"default_backend": backend}
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8"
    )
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _invoke_site_get(
    srv: object,
    path: str,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    handler_cls = srv.RequestHandlerClass  # type: ignore[attr-defined]
    captured: dict[str, object] = {"status": 0, "headers": {}, "body": b""}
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
    h.requestline = f"GET {path} HTTP/1.1"
    h.request_version = "HTTP/1.1"
    h.command = "GET"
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
    h.do_GET()
    captured["body"] = h.wfile.getvalue()
    return int(captured["status"]), dict(captured["headers"]), bytes(captured["body"])  # type: ignore[arg-type]


@pytest.mark.parametrize("backend", ["git_plain", "sqlite_local"])
def test_p1_r10_1_consecutive_repo_private_and_mount_vault_followons(
    tmp_path: Path, backend: str
) -> None:
    repo = tmp_path / f"fo_{backend}"
    _init_git_repo(repo, backend=backend)

    # Clear singleton caches so storage backend selection is clean per repo.
    cns_storage_git.clear_git_plain_store_cache()
    registry = cns_storage.StoreRegistry.for_repo(repo)
    assert registry.get_provider(cns_storage.DEFAULT_MOUNT).capabilities().backend_id == backend

    # 1. Public follow-on
    cns_followon.add_followon(
        repo,
        kind="implied",
        title="PUB_FO_1",
        visibility="public",
        registry=registry,
    )

    # 2. 1st, 2nd, and 3rd consecutive repo_private follow-ons (plus dedup check)
    r1 = cns_followon.add_followon(
        repo,
        kind="implied",
        title="RP_FO_1",
        visibility="repo_private",
        registry=registry,
    )
    r2 = cns_followon.add_followon(
        repo,
        kind="bug",
        title="RP_FO_2",
        visibility="repo_private",
        registry=registry,
    )
    r3 = cns_followon.add_followon(
        repo,
        kind="explicit",
        title="RP_FO_3",
        visibility="repo_private",
        registry=registry,
    )
    r_dup = cns_followon.add_followon(
        repo,
        kind="implied",
        title="RP_FO_1",
        visibility="repo_private",
        registry=registry,
    )
    assert r1["ok"] and r2["ok"] and r3["ok"]
    assert r_dup["deduplicated"] is True
    assert r_dup["followon"]["seen_count"] == 2

    # 3. Local-private follow-on
    cns_followon.add_followon(
        repo,
        kind="implied",
        title="LP_FO_SECRET",
        visibility="local_private",
        registry=registry,
    )

    # 4. Multiple consecutive mount:vault follow-ons
    m1 = cns_followon.add_followon(
        repo,
        kind="implied",
        title="MV_FO_1",
        scope_id="mount:vault",
        registry=registry,
    )
    m2 = cns_followon.add_followon(
        repo,
        kind="bug",
        title="MV_FO_2",
        scope_id="mount:vault",
        registry=registry,
    )
    m3 = cns_followon.add_followon(
        repo,
        kind="explicit",
        title="MV_FO_3",
        scope_id="mount:vault",
        registry=registry,
    )
    assert m1["ok"] and m2["ok"] and m3["ok"]

    # 5. Viewer visibility checks
    v_pub = cns_storage.ViewerContext.public_only()
    v_rp = cns_storage.ViewerContext.create(
        viewer_id="viewer-rp",
        visible=frozenset({"public", "repo_private"}),
    )
    v_lp = cns_storage.ViewerContext.create(
        viewer_id="viewer-lp",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    v_mv = cns_storage.ViewerContext.create(
        viewer_id="viewer-mv",
        visible=frozenset({"public", "mount:vault"}),
    )

    titles_pub = {it["title"] for it in cns_followon.list_followons(repo, viewer=v_pub, registry=registry)}
    assert titles_pub == {"PUB_FO_1"}

    titles_rp = {it["title"] for it in cns_followon.list_followons(repo, viewer=v_rp, registry=registry)}
    assert titles_rp == {"PUB_FO_1", "RP_FO_1", "RP_FO_2", "RP_FO_3"}

    titles_lp = {it["title"] for it in cns_followon.list_followons(repo, viewer=v_lp, registry=registry)}
    assert titles_lp == {"PUB_FO_1", "RP_FO_1", "RP_FO_2", "RP_FO_3", "LP_FO_SECRET"}

    titles_mv = {it["title"] for it in cns_followon.list_followons(repo, viewer=v_mv, registry=registry)}
    assert titles_mv == {"PUB_FO_1", "MV_FO_1", "MV_FO_2", "MV_FO_3"}

    # Verify HTTP /api/followons honors X-CNS-Scopes: public,repo_private on git_plain
    if backend == "git_plain":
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
        try:
            st, _hdrs, body = _invoke_site_get(
                srv, "/api/followons", headers={"X-CNS-Scopes": "public,repo_private"}
            )
            assert st == 200
            data = json.loads(body.decode("utf-8"))
            http_titles = {it["title"] for it in data.get("items") or []}
            assert http_titles == {"PUB_FO_1", "RP_FO_1", "RP_FO_2", "RP_FO_3"}
        finally:
            srv.server_close()


def test_p1_r10_1_regular_board_and_unregistered_shards_stay_local_private(tmp_path: Path) -> None:
    repo = tmp_path / "board_clamp"
    _init_git_repo(repo, backend="git_plain")
    cns_storage_git.clear_git_plain_store_cache()
    store = cns_storage_git.GitPlainStore(repo)

    v_pub = cns_storage.ViewerContext.public_only()
    v_rp = cns_storage.ViewerContext.create(viewer_id="rp", visible=frozenset({"public", "repo_private"}))
    v_lp = cns_storage.ViewerContext.create(viewer_id="lp", visible=frozenset({"local_private"}))
    v_mv = cns_storage.ViewerContext.create(viewer_id="mv", visible=frozenset({"public", "mount:vault"}))

    # 1. Regular .cns-board/ and .eos-board/ files + malformed/non-hex scopes/ paths stay strictly local_private
    non_shard_keys = [
        ".cns-board/messages.jsonl",
        ".cns-board/followons.json",
        ".eos-board/legacy_only.jsonl",
        ".cns-board/scopes/not16hex/followons.json",
        ".cns-board/scopes/ABCDEF0123456789/followons.json",
        ".cns-board/scopes/0123456789abcdef0/followons.json",
    ]
    for idx, key in enumerate(non_shard_keys):
        ref = cns_storage.ObjRef.local(key)
        attempted_scope = ("public", "repo_private", "mount:vault")[idx % 3]
        wr = store.write_cas(
            ref,
            f"secret-{idx}\n",
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=attempted_scope,
        )
        assert wr.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE, f"{key} downgraded to {wr.scope_id}"
        assert isinstance(store.read(ref, viewer=v_pub), cns_storage.Locked), key
        assert isinstance(store.read(ref, viewer=v_rp), cns_storage.Locked), key
        assert isinstance(store.read(ref, viewer=v_mv), cns_storage.Locked), key
        assert isinstance(store.read(ref, viewer=v_lp), cns_storage.Readable), key

    # 2. Tampering sidecar to "public", "repo_private", or "mount:vault" on regular .cns-board/ files is ignored
    valid_shard_key = ".cns-board/scopes/0123456789abcdef/followons.json"
    unreg_shard_key = ".cns-board/scopes/fedcba9876543210/followons.json"
    rp_shard_key = cns_followon._scoped_followons_logical_key("repo_private")

    for raw_key in (valid_shard_key, unreg_shard_key, rp_shard_key):
        fpath = repo / raw_key
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text('{"schema_version": 1, "items": []}\n', encoding="utf-8")

    # Ensure a raw .eos-board/ file on disk is also clamped even when tampered in sidecar.
    raw_eos_key = ".eos-board/tampered.jsonl"
    raw_eos_path = repo / raw_eos_key
    raw_eos_path.parent.mkdir(parents=True, exist_ok=True)
    raw_eos_path.write_text('{"msg": "secret"}\n', encoding="utf-8")

    # Sidecar attempts to downgrade regular file and valid shard to "public"
    sidecar = repo / ".cns-local" / "storage_scopes_default.json"
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    ".cns-board/messages.jsonl": "public",
                    ".eos-board/tampered.jsonl": "repo_private",
                    ".cns-board/scopes/not16hex/followons.json": "repo_private",
                    ".cns-board/scopes/ABCDEF0123456789/followons.json": "mount:vault",
                    valid_shard_key: "public",
                },
            }
        ),
        encoding="utf-8",
    )

    for key in (
        ".cns-board/messages.jsonl",
        ".eos-board/tampered.jsonl",
        ".cns-board/scopes/not16hex/followons.json",
        ".cns-board/scopes/ABCDEF0123456789/followons.json",
        valid_shard_key,
        unreg_shard_key,
    ):
        ref = cns_storage.ObjRef.local(key)
        assert isinstance(store.read(ref, viewer=v_pub), cns_storage.Locked), key
        assert isinstance(store.read(ref, viewer=v_rp), cns_storage.Locked), key
        assert isinstance(store.read(ref, viewer=v_mv), cns_storage.Locked), key
        assert isinstance(store.read(ref, viewer=v_lp), cns_storage.Readable), key

    # 3. Direct write_cas(..., scope_id="public") on a valid scoped shard clamps fail-closed to local_private
    pub_attempt_key = ".cns-board/scopes/1122334455667788/followons.json"
    pub_attempt_ref = cns_storage.ObjRef.local(pub_attempt_key)
    wr_pub = store.write_cas(
        pub_attempt_ref,
        '{"schema_version": 1, "items": []}\n',
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    assert wr_pub.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE
    assert isinstance(store.read(pub_attempt_ref, viewer=v_pub), cns_storage.Locked)
    assert isinstance(store.read(pub_attempt_ref, viewer=v_lp), cns_storage.Readable)

    # 4. Unregistered pre-existing repo_private shard file fails closed with ArtifactLockedError on add_followon
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_followon.add_followon(
            repo,
            kind="implied",
            title="SHOULD_NOT_OVERWRITE_UNREGISTERED",
            visibility="repo_private",
        )
