# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for S5-02 Cross-Pod Shared Cortex Delta Sync & Multi-Pod Fleet Heatmap API/UI."""

from __future__ import annotations

import hashlib
import http.client
import http.server
import io
import json
import socketserver
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping
import urllib.parse

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO_ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_cortex  # noqa: E402
import cns_cortex_sync  # noqa: E402
import cns_recall  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_TRUSTED_RUNTIME", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_config._REPO_CONFIG_CACHE.clear()
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    streams.clear_caches()
    return fake_home


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )


def _init_bare_mirror(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "--bare")
    return path


def _init_pod_repo(
    path: Path,
    name: str,
    *,
    config: dict[str, Any] | None = None,
    multi_user: bool = False,
    local_handle: str = "alice",
    local_role: str = "leader",
) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "pod@swarmcns.local")
    _git(path, "config", "user.name", name)
    (path / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (path / ".cns-board").mkdir(parents=True, exist_ok=True)
    (path / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")
    (path / ".cns-local").mkdir(parents=True, exist_ok=True)
    (path / "cns").mkdir(parents=True, exist_ok=True)
    if config is not None:
        cfg = dict(config)
    elif multi_user:
        cfg = {
            "repo_id": name,
            "site": {"title": name},
            "team": {
                "mode": "multi_user",
                "leader": "alice",
                "members": [
                    {"uid": "u-alice", "handle": "alice", "role": "leader"},
                    {"uid": "u-bob", "handle": "bob", "role": "contributor"},
                ],
            },
        }
    else:
        cfg = {"repo_id": name, "site": {"title": name}}
    (path / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    if multi_user:
        (path / ".cns-local" / "identity.json").write_text(
            json.dumps({"uid": f"u-{local_handle}", "handle": local_handle, "role": local_role}),
            encoding="utf-8",
        )
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "init")
    return path


def _make_unbound_server(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    writable: bool = True,
) -> Any:
    def _fake_bind(self: Any) -> None:
        self.server_address = ("127.0.0.1", 8765)

    monkeypatch.setattr(socketserver.TCPServer, "server_bind", _fake_bind)
    monkeypatch.setattr(socketserver.TCPServer, "server_activate", lambda self: None)
    monkeypatch.setattr(http.server.BaseHTTPRequestHandler, "log_message", lambda self, *args: None)
    srv = cns_site.create_live_server(
        repo,
        port=8765,
        writable=writable,
        epic_mod=epic_mod,
    )
    srv.server_close = lambda: None  # type: ignore[method-assign]
    return srv


def _dispatch(
    server: Any,
    method: str,
    path: str,
    *,
    body_json: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    csrf: bool = False,
) -> tuple[int, Any, dict[str, str]]:
    port = server.server_address[1]
    req_hdrs = {"Host": f"127.0.0.1:{port}"}
    body_bytes = b""
    if body_json is not None:
        body_bytes = json.dumps(body_json).encode("utf-8")
        req_hdrs["Content-Type"] = "application/json"
        req_hdrs["Content-Length"] = str(len(body_bytes))
    if csrf:
        req_hdrs["X-SwarmCNS-CSRF"] = server.cns_csrf_token
    if headers:
        req_hdrs.update(headers)

    class _FakeSocket:
        def __init__(self, req_bytes: bytes) -> None:
            self._in = io.BytesIO(req_bytes)
            self._out = io.BytesIO()

        def makefile(self, mode: str, *args: object, **kwargs: object):
            return self._in if "r" in mode else self._out

        def sendall(self, data: bytes) -> None:
            self._out.write(data)

        def close(self) -> None:
            return None

    req_lines = [f"{method} {path} HTTP/1.1"]
    req_lines.extend(f"{k}: {v}" for k, v in req_hdrs.items())
    req_lines.append("")
    raw_req = ("\r\n".join(req_lines) + "\r\n").encode("utf-8") + body_bytes
    sock = _FakeSocket(raw_req)
    server.RequestHandlerClass(sock, ("127.0.0.1", 50000), server)
    resp_raw = sock._out.getvalue()

    class _FakeRespSock:
        def __init__(self, data: bytes) -> None:
            self._bio = io.BytesIO(data)

        def makefile(self, mode: str, *args: object, **kwargs: object):
            return self._bio

    resp = http.client.HTTPResponse(_FakeRespSock(resp_raw))  # type: ignore[arg-type]
    resp.begin()
    raw_body = resp.read()
    resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except Exception:
        parsed = raw_body.decode("utf-8", errors="replace")
    return resp.status, parsed, resp_hdrs


def test_tier0_zero_sqlite_import_and_protocol_conformance(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, %r); import cns_cortex_sync; assert 'sqlite3' not in sys.modules"
            % str(FRAMEWORK),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout

    mirror = _init_bare_mirror(tmp_path / "mirror.git")
    pod = _init_pod_repo(tmp_path / "pod-a", "pod-a")
    git_adapter = cns_cortex_sync.GitRefCortexSync(pod, mirror, pod_id="pod-a")
    http_adapter = cns_cortex_sync.HttpCortexDeltaSync(
        pod,
        "https://relay.swarmcns.ai",
        pod_id="pod-a",
        allowed_hosts=["relay.swarmcns.ai"],
        transport=lambda m, u, h, b: (200, {}, b"[]"),
    )
    assert isinstance(git_adapter, cns_cortex.CortexSync)
    assert isinstance(http_adapter, cns_cortex.CortexSync)


def test_pod_a_to_pod_b_proved_and_dead_end_sync_plus_recall_and_race_cancel(tmp_path: Path) -> None:
    mirror = _init_bare_mirror(tmp_path / "mirror.git")
    pod_a = _init_pod_repo(tmp_path / "pod-a", "pod-a")
    pod_b = _init_pod_repo(tmp_path / "pod-b", "pod-b")
    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    # Pod B starts a competing race:2 semantic lease on subgoal:Erdos.42.
    race_claim = cns_cortex.claim_semantic_race(
        pod_b,
        "subgoal:Erdos.42",
        k=2,
        approach="spectral",
        holder="pod-b-worker-1",
        card_id="S5-B1",
        file_path="Spectral.lean",
        scope_id="public",
        viewer=pub_viewer,
    )
    assert race_claim["ok"] is True

    # Pod A proves subgoal:Erdos.42 (with a real on-disk PASS receipt) and records a DEAD_END on subgoal:Erdos.99.
    rcpt_a = pod_a / "specs" / "EPIC_001_MTH" / "evidence" / "verify-S5-A1.log"
    rcpt_a.parent.mkdir(parents=True, exist_ok=True)
    rcpt_a_bytes = (
        "SwarmCNS Verification Receipt (v2.14.0)\n"
        "Card: S5-A1\n"
        "Epic: EPIC_001_MTH\n"
        "Command: lake build\n"
        "Status: PASS\n"
        "Exit Code: 0\n"
        "Duration (s): 1.12\n"
        "Holdout Gate: NONE\n"
        "\n--- STDOUT ---\nBuild completed successfully.\n"
    ).encode("utf-8")
    rcpt_a.write_bytes(rcpt_a_bytes)
    rcpt_a_sha = "sha256:" + hashlib.sha256(rcpt_a_bytes).hexdigest()

    cns_cortex.publish_fact(
        pod_a,
        fact_type="PROVED",
        target_key="subgoal:Erdos.42",
        payload={"signature": "theorem erdos42 : True", "summary": "Closed via elementary bound"},
        scope_id="public",
        verify_receipt_sha=rcpt_a_sha,
        author="pod-a-prover",
        holder="pod-a-prover",
        viewer=pub_viewer,
        post_board_message=False,
    )
    cns_cortex.publish_fact(
        pod_a,
        fact_type="DEAD_END",
        target_key="subgoal:Erdos.99",
        approach_hash="h-greedy-99",
        payload={"blocker": "Counterexample at n=17", "summary": "Greedy induction fails at n=17"},
        scope_id="public",
        author="pod-a-explorer",
        viewer=pub_viewer,
        post_board_message=False,
    )

    sync_a = cns_cortex_sync.GitRefCortexSync(pod_a, mirror, pod_id="pod-a")
    sync_b = cns_cortex_sync.GitRefCortexSync(pod_b, mirror, pod_id="pod-b")

    # Wave on Pod A pushes its 2 public facts to mirror.
    wave_a = cns_cortex_sync.sync_cortex_wave(
        pod_a,
        sync_a,
        pod_id="pod-a",
        domain="lean-math",
        viewer=pub_viewer,
        active_agents=42,
        mirror_health={"ref_format": "files", "healthy": True, "upgrade_hint": "git >= 2.45"},
        post_board_message=False,
    )
    assert wave_a["ok"] is True
    assert wave_a["pushed"] == 2
    assert wave_a["ingested"] == 0

    # Single sync wave on Pod B propagates both facts, feeds Hebbian recall, and cancels Pod B's race lease.
    wave_b = cns_cortex_sync.sync_cortex_wave(
        pod_b,
        sync_b,
        pod_id="pod-b",
        domain="lean-math",
        viewer=pub_viewer,
        active_agents=18,
        mirror_health={"ref_format": "reftable", "healthy": True},
        post_board_message=True,
    )
    assert wave_b["ok"] is True
    assert wave_b["pulled"] == 2
    assert wave_b["ingested"] == 2
    assert wave_b["cortex_sync_lag_s"] >= 0.0
    assert len(wave_b["superseded_leases"]) == 1
    assert wave_b["superseded_leases"][0]["holder"] == "pod-b-worker-1"
    assert wave_b["superseded_leases"][0]["status"] == "superseded"
    assert len(wave_b["superseded_wakeups"]) == 1
    assert wave_b["superseded_wakeups"][0]["event"] == "card_superseded"
    assert wave_b["heartbeat"]["pod_id"] == "pod-b"
    assert wave_b["heartbeat"]["active_agents"] == 18

    # Pod B local Hebbian recall immediately sees both PROVED and DEAD_END.
    recall_proved = cns_recall.query_cortex_sync(
        pod_b,
        "erdos 42 elementary bound",
        target_keys=["subgoal:Erdos.42"],
        viewer=pub_viewer,
    )
    assert any(f["target_key"] == "subgoal:Erdos.42" and f["fact_type"] == "PROVED" for f in recall_proved["proved_lemmas"])

    recall_dead = cns_recall.query_cortex_sync(
        pod_b,
        "erdos 99 counterexample",
        target_keys=["subgoal:Erdos.99"],
        viewer=pub_viewer,
    )
    assert any(f["target_key"] == "subgoal:Erdos.99" and f["fact_type"] == "DEAD_END" for f in recall_dead["dead_ends"])

    # Verify board wakeup message landed on Pod B.
    msgs_raw = (pod_b / ".cns-board" / "messages.jsonl").read_text(encoding="utf-8")
    assert "card_superseded" in msgs_raw
    assert "subgoal:Erdos.42" in msgs_raw

    # Second wave is idempotent (no duplicate ingestion).
    wave_b2 = cns_cortex_sync.sync_cortex_wave(
        pod_b,
        sync_b,
        pod_id="pod-b",
        domain="lean-math",
        viewer=pub_viewer,
        active_agents=18,
        post_board_message=False,
    )
    assert wave_b2["ingested"] == 0
    assert wave_b2["pulled"] == 0


def test_independent_per_pod_seq_cursors(tmp_path: Path) -> None:
    mirror = _init_bare_mirror(tmp_path / "mirror.git")
    pod_a = _init_pod_repo(tmp_path / "pod-a", "pod-a")
    pod_b = _init_pod_repo(tmp_path / "pod-b", "pod-b")
    pod_c = _init_pod_repo(tmp_path / "pod-c", "pod-c")
    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    # Pod A publishes 5 facts (seq 1..5).
    for i in range(1, 6):
        cns_cortex.publish_fact(
            pod_a,
            fact_type="NEEDED_LEMMA",
            target_key=f"symbol:A.lemma_{i}",
            payload={"summary": f"A lemma {i}"},
            scope_id="public",
            author="a",
            viewer=pub_viewer,
            post_board_message=False,
        )
    sync_a = cns_cortex_sync.GitRefCortexSync(pod_a, mirror, pod_id="pod-a")
    cns_cortex_sync.sync_cortex_wave(pod_a, sync_a, pod_id="pod-a", viewer=pub_viewer, post_board_message=False)

    sync_b = cns_cortex_sync.GitRefCortexSync(pod_b, mirror, pod_id="pod-b")
    w1 = cns_cortex_sync.sync_cortex_wave(pod_b, sync_b, pod_id="pod-b", viewer=pub_viewer, post_board_message=False)
    assert w1["ingested"] == 5

    # Pod C joins later and starts at seq=1 — Pod B must still ingest it!
    cns_cortex.publish_fact(
        pod_c,
        fact_type="STRATEGY_PIVOT",
        target_key="subgoal:Pivot.1",
        payload={"summary": "Switch to induction on k"},
        scope_id="public",
        author="c",
        viewer=pub_viewer,
        post_board_message=False,
    )
    sync_c = cns_cortex_sync.GitRefCortexSync(pod_c, mirror, pod_id="pod-c")
    cns_cortex_sync.sync_cortex_wave(pod_c, sync_c, pod_id="pod-c", viewer=pub_viewer, post_board_message=False)

    w2 = cns_cortex_sync.sync_cortex_wave(pod_b, sync_b, pod_id="pod-b", viewer=pub_viewer, post_board_message=False)
    assert w2["ingested"] == 1
    assert w2["last_seq_by_pod"]["pod-a"] == 5
    assert w2["last_seq_by_pod"]["pod-c"] == 1


def test_priv06_local_private_never_exported_or_pulled(tmp_path: Path) -> None:
    mirror = _init_bare_mirror(tmp_path / "mirror.git")
    pod_a = _init_pod_repo(tmp_path / "pod-a", "pod-a")
    pod_b = _init_pod_repo(tmp_path / "pod-b", "pod-b")
    full_viewer = cns_storage.ViewerContext.create(
        "full",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_LOCAL_PRIVATE}),
    )
    pub_viewer = cns_storage.ViewerContext.create("pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    cns_cortex.publish_fact(
        pod_a,
        fact_type="DEAD_END",
        target_key="subgoal:Secret.Token",
        payload={"summary": "TOP-SECRET-PRIVATE-DO-NOT-LEAK"},
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        author="a-priv",
        viewer=full_viewer,
        post_board_message=False,
    )
    cns_cortex.publish_fact(
        pod_a,
        fact_type="PROVED",
        target_key="symbol:Public.Safe",
        payload={"summary": "Safe public theorem"},
        scope_id=cns_storage.SCOPE_PUBLIC,
        author="a-pub",
        viewer=full_viewer,
        post_board_message=False,
    )

    sync_a = cns_cortex_sync.GitRefCortexSync(pod_a, mirror, pod_id="pod-a")
    snap = sync_a.sync_snapshot(pod_a, viewer=full_viewer)
    assert snap["pushed"] == 1
    assert snap["skipped_private"] == 1

    # Ensure no ref in mirror contains the private payload or local_private scope hash.
    refs_out = _git(mirror, "for-each-ref", "--format=%(refname) %(objectname)", "refs/cns/cortex/").stdout
    assert refs_out.strip()
    priv_hash = cns_cortex_sync._scope_hash(cns_storage.SCOPE_LOCAL_PRIVATE)
    assert priv_hash not in refs_out
    for line in refs_out.splitlines():
        _rname, oid = line.strip().split()
        blob = _git(mirror, "cat-file", "-p", oid).stdout
        assert "TOP-SECRET-PRIVATE-DO-NOT-LEAK" not in blob

    # Pulling local_private fails closed.
    sync_b = cns_cortex_sync.GitRefCortexSync(pod_b, mirror, pod_id="pod-b")
    with pytest.raises(cns_cortex_sync.CortexSyncSecurityError):
        sync_b.pull_facts(0, scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)

    # Pod B only sees public fact.
    pulled = sync_b.pull_facts(0, scope_id=cns_storage.SCOPE_PUBLIC)
    assert len(pulled) == 1
    assert pulled[0]["target_key"] == "symbol:Public.Safe"

    # sync_cortex_wave refuses local_private explicitly.
    with pytest.raises(cns_cortex_sync.CortexSyncSecurityError):
        cns_cortex_sync.sync_cortex_wave(
            pod_b,
            sync_b,
            pod_id="pod-b",
            scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
            viewer=pub_viewer,
        )


def test_http_cortex_delta_sync_ssrf_and_cursor(tmp_path: Path) -> None:
    pod = _init_pod_repo(tmp_path / "pod-http", "pod-http")

    # Fail-closed SSRF checks.
    for bad_url, allowed, allow_http in (
        ("https://relay.example.com", None, False),
        ("https://relay.example.com", [], False),
        ("https://evil.example.com", ["relay.example.com"], False),
        ("http://relay.example.com", ["relay.example.com"], False),
        ("file:///etc/passwd", ["relay.example.com"], False),
        ("https://169.254.169.254/latest", ["169.254.169.254"], True),
        ("https://user:pass@relay.example.com", ["relay.example.com"], False),
        ("https://relay.example.com?foo=bar", ["relay.example.com"], False),
        ("https://relay.example.com/v1/../admin", ["relay.example.com"], False),
    ):
        with pytest.raises(cns_cortex_sync.CortexSyncSecurityError):
            cns_cortex_sync.HttpCortexDeltaSync(
                pod,
                bad_url,
                allowed_hosts=allowed,
                allow_insecure_http=allow_http,
                transport=lambda m, u, h, b: (200, {}, b"{}"),
            )

    # Injectable in-memory relay transport verifying cursor progression + PRIV-06 defense-in-depth.
    relay_store: list[dict[str, Any]] = []
    seen_urls: list[str] = []

    def _fake_transport(
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> tuple[int, Mapping[str, str], bytes]:
        seen_urls.append(f"{method} {url}")
        if method == "POST":
            doc = json.loads((body or b"{}").decode("utf-8"))
            for item in doc.get("facts") or []:
                relay_store.append(item)
            return 200, {"content-type": "application/json"}, json.dumps({"pushed": len(doc.get("facts") or [])}).encode("utf-8")
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        since_seq = int((qs.get("since_seq") or ["0"])[0])
        return 200, {"content-type": "application/json"}, json.dumps({"facts": [r for r in relay_store if int(r.get("origin_seq") or r.get("seq") or 0) > since_seq]}).encode("utf-8")

    adapter_a = cns_cortex_sync.HttpCortexDeltaSync(
        pod,
        "https://relay.swarmcns.ai/edge",
        pod_id="pod-a",
        allowed_hosts=["relay.swarmcns.ai"],
        transport=_fake_transport,
    )
    push_res = adapter_a.push_facts([
        {
            "fact_id": "CTX-000001-pub",
            "seq": 1,
            "fact_type": "PROVED",
            "target_key": "symbol:Http.T1",
            "scope_id": "public",
            "payload": {"summary": "remote proved"},
        },
        {
            "fact_id": "CTX-000002-priv",
            "seq": 2,
            "fact_type": "DEAD_END",
            "target_key": "symbol:Http.Secret",
            "scope_id": "local_private",
            "payload": {"summary": "must not push"},
        },
    ])
    assert push_res["pushed"] == 1
    assert push_res["skipped_private"] == 1
    assert len(relay_store) == 1

    # Simulate a compromised relay trying to slip a local_private fact into pull response.
    relay_store.append({
        "fact_id": "CTX-000003-evil",
        "origin_seq": 3,
        "origin_pod_id": "pod-evil",
        "fact_type": "DEAD_END",
        "target_key": "symbol:Evil.Priv",
        "scope_id": "local_private",
        "payload": {"summary": "sneaky"},
    })
    relay_store.append({
        "fact_id": "CTX-000004-ok",
        "origin_seq": 4,
        "origin_pod_id": "pod-c",
        "fact_type": "NEEDED_LEMMA",
        "target_key": "symbol:Http.T4",
        "scope_id": "public",
        "payload": {"summary": "lemma 4"},
    })

    adapter_b = cns_cortex_sync.HttpCortexDeltaSync(
        pod,
        "https://relay.swarmcns.ai/edge",
        pod_id="pod-b",
        allowed_hosts=["relay.swarmcns.ai"],
        transport=_fake_transport,
    )
    wave1 = cns_cortex_sync.sync_cortex_wave(
        pod,
        adapter_b,
        pod_id="pod-b",
        export_local=False,
        post_board_message=False,
    )
    assert wave1["ingested"] == 2
    assert wave1["last_seq"] == 4

    wave2 = cns_cortex_sync.sync_cortex_wave(
        pod,
        adapter_b,
        pod_id="pod-b",
        export_local=False,
        post_board_message=False,
    )
    assert wave2["ingested"] == 0
    assert any("since_seq=4" in u for u in seen_urls)

    # Non-2xx fails loudly.
    bad_adapter = cns_cortex_sync.HttpCortexDeltaSync(
        pod,
        "https://relay.swarmcns.ai",
        pod_id="pod-b",
        allowed_hosts=["relay.swarmcns.ai"],
        transport=lambda m, u, h, b: (503, {}, b"unavailable"),
    )
    with pytest.raises(cns_cortex_sync.CortexSyncError, match="503"):
        bad_adapter.pull_facts(0)


def test_fleet_pods_api_hidden_tier0_and_visible_tier2_with_priv06(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_pod_repo(tmp_path / "fleet-repo", "fleet-repo")
    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    # Tier 0/1: zero heartbeats, git_plain -> enabled: false
    st, data, hdrs = _dispatch(srv, "GET", "/api/fleet/pods")
    assert st == 200
    assert data["ok"] is True
    assert data["enabled"] is False
    assert data["pods"] == []
    assert hdrs.get("cache-control") == "no-store"
    assert "x-cns-viewer-scope" in hdrs.get("vary", "").lower() or "vary" in hdrs

    # Seed a public pod heartbeat and a private pod heartbeat.
    cns_board._spi_write_json(
        repo,
        repo / ".cns-board" / "fleet" / "pods.json",
        {
            "version": 1,
            "pods": {
                "pod-pub-1": {
                    "pod_id": "pod-pub-1",
                    "domain": "lean-math",
                    "scope_id": "public",
                    "status": "healthy",
                    "active_agents": 120,
                    "max_agents_hint": 200,
                    "cortex_sync_lag_s": 14.2,
                    "mirror_health": {"ref_format": "reftable", "healthy": True},
                },
                "pod-priv-1": {
                    "pod_id": "pod-priv-1",
                    "domain": "secret",
                    "scope_id": "local_private",
                    "status": "healthy",
                    "active_agents": 30,
                    "max_agents_hint": 200,
                    "cortex_sync_lag_s": 180.5,
                    "mirror_health": {"ref_format": "files", "healthy": False},
                },
            },
        },
        scope_id="public",
    )

    st_pub, data_pub, _hdrs = _dispatch(srv, "GET", "/api/fleet/pods?exclude_private=1")
    assert st_pub == 200
    assert data_pub["enabled"] is True
    pod_ids = [p["pod_id"] for p in data_pub["pods"]]
    assert pod_ids == ["pod-pub-1"]
    assert data_pub["summary"]["total_pods"] == 1
    assert data_pub["summary"]["total_agents"] == 120
    assert data_pub["summary"]["unhealthy_mirrors"] == 0


def test_fleet_control_api_security_rbac_and_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Read-only server rejects POST /api/fleet/control.
    ro_repo = _init_pod_repo(tmp_path / "ro-repo", "ro-repo", multi_user=True, local_handle="alice", local_role="leader")
    ro_srv = _make_unbound_server(ro_repo, monkeypatch, writable=False)
    st_ro, _data, _hdrs = _dispatch(
        ro_srv,
        "POST",
        "/api/fleet/control",
        body_json={"scope": "global", "action": "pause", "reason_code": "ops_check", "reason": "read only test"},
        csrf=True,
    )
    assert st_ro == 405

    # 2. Contributor in multi_user mode is blocked (leader RBAC).
    contrib_repo = _init_pod_repo(tmp_path / "contrib-repo", "contrib-repo", multi_user=True, local_handle="bob", local_role="contributor")
    contrib_srv = _make_unbound_server(contrib_repo, monkeypatch, writable=True)
    # Missing CSRF -> 403
    st_nocsrf, _data, _hdrs = _dispatch(
        contrib_srv,
        "POST",
        "/api/fleet/control",
        body_json={"scope": "global", "action": "pause", "reason_code": "ops_check", "reason": "no csrf"},
        csrf=False,
    )
    assert st_nocsrf == 403
    # With CSRF, still blocked for contributor -> 403 leader_required
    st_role, data_role, _hdrs = _dispatch(
        contrib_srv,
        "POST",
        "/api/fleet/control",
        body_json={"scope": "global", "action": "pause", "reason_code": "ops_check", "reason": "not leader"},
        csrf=True,
    )
    assert st_role == 403
    assert data_role["error"] == "leader_required"

    # 3. Leader succeeds across validation & lifecycle actions.
    lead_repo = _init_pod_repo(tmp_path / "lead-repo", "lead-repo", multi_user=True, local_handle="alice", local_role="leader")
    lead_srv = _make_unbound_server(lead_repo, monkeypatch, writable=True)

    # Validation failures
    for bad_body in (
        {"scope": "mars", "action": "pause", "reason_code": "ops_check", "reason": "bad scope"},
        {"scope": "global", "action": "nuke", "reason_code": "ops_check", "reason": "bad action"},
        {"scope": "pod", "action": "pause", "target_id": "", "reason_code": "ops_check", "reason": "missing target"},
        {"scope": "global", "action": "pause", "reason_code": "", "reason": "missing code"},
        {"scope": "global", "action": "pause", "reason_code": "ops_check", "reason": "no"},
        {"scope": "global", "action": "throttle", "throttle_factor": 1.5, "reason_code": "ops_check", "reason": "too high"},
        {"scope": "global", "action": "resume", "reason_code": "ops_check", "reason": "missing confirm"},
        {"scope": "global", "action": "kill_switch_trigger", "reason_code": "incident", "reason": "missing confirm"},
        {"scope": "pod", "action": "kill_switch_trigger", "target_id": "pod-1", "confirm_token": "wrong", "reason_code": "incident", "reason": "wrong confirm"},
        {"scope": "pod", "action": "kill_switch_clear", "target_id": "pod-1", "confirm_token": "wrong", "reason_code": "ops_check", "reason": "wrong confirm"},
    ):
        st_bad, _d, _h = _dispatch(lead_srv, "POST", "/api/fleet/control", body_json=bad_body, csrf=True)
        assert st_bad == 400, f"Expected 400 for {bad_body}, got {st_bad}: {_d}"

    # Pause -> Throttle -> Kill-Switch -> Clear Kill-Switch -> Resume
    st_p, d_p, h_p = _dispatch(
        lead_srv,
        "POST",
        "/api/fleet/control",
        body_json={"scope": "pod", "target_id": "pod-1", "action": "pause", "reason_code": "lag_spike", "reason": "High cortex lag"},
        csrf=True,
    )
    assert st_p == 200 and d_p["ok"] is True and d_p["state"]["paused"] is True
    assert h_p.get("cache-control") == "no-store"

    st_t, d_t, _h = _dispatch(
        lead_srv,
        "POST",
        "/api/fleet/control",
        body_json={"scope": "domain", "target_id": "lean-math", "action": "throttle", "throttle_factor": 0.4, "reason_code": "rate_cap", "reason": "Throttle domain load"},
        csrf=True,
    )
    assert st_t == 200 and d_t["state"]["throttle_factor"] == pytest.approx(0.4)

    st_k, d_k, _h = _dispatch(
        lead_srv,
        "POST",
        "/api/fleet/control",
        body_json={"scope": "global", "action": "kill_switch_trigger", "confirm_token": "global", "reason_code": "incident", "reason": "Emergency fleet halt"},
        csrf=True,
    )
    assert st_k == 200 and d_k["state"]["kill_switch"] is True and d_k["state"]["paused"] is True

    st_kc, d_kc, _h = _dispatch(
        lead_srv,
        "POST",
        "/api/fleet/control",
        body_json={"scope": "global", "action": "kill_switch_clear", "confirm_token": "global", "reason_code": "recovered", "reason": "Incident resolved"},
        csrf=True,
    )
    assert st_kc == 200 and d_kc["state"]["kill_switch"] is False and d_kc["state"]["paused"] is False

    st_r, d_r, _h = _dispatch(
        lead_srv,
        "POST",
        "/api/fleet/control",
        body_json={"scope": "pod", "target_id": "pod-1", "action": "resume", "confirm_token": "pod-1", "reason_code": "recovered", "reason": "Lag normalized"},
        csrf=True,
    )
    assert st_r == 200 and d_r["state"]["paused"] is False


def test_dashboard_fleet_heatmap_js_helpers_and_dom_safety() -> None:
    script = r'''
const assert = require("assert");
const app = require("./framework/site_assets/app.js");

assert.strictEqual(app.classifyCortexLagHeat(0), "good");
assert.strictEqual(app.classifyCortexLagHeat(29.9), "good");
assert.strictEqual(app.classifyCortexLagHeat(30), "warn");
assert.strictEqual(app.classifyCortexLagHeat(119.9), "warn");
assert.strictEqual(app.classifyCortexLagHeat(120), "danger");
assert.strictEqual(app.shouldRenderFleetHeatmap(null), false);
assert.strictEqual(app.shouldRenderFleetHeatmap({ enabled: false, pods: [] }), false);
assert.strictEqual(app.shouldRenderFleetHeatmap({ enabled: true, pods: [] }), true);

const nowSec = Math.floor(Date.now() / 1000);
assert.ok(app.formatFleetHeartbeatAge({ last_heartbeat_epoch: nowSec - 12 }).includes("s"));
assert.ok(app.formatFleetHeartbeatAge({ heartbeat_epoch: nowSec - 18 }).includes("s"));
assert.ok(app.formatFleetHeartbeatAge({}).length > 0);
console.log("JS_FLEET_OK");
'''
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "JS_FLEET_OK" in proc.stdout


def test_fleet_ui_resolver_matches_real_multipod_list_fleet_pods(tmp_path: Path) -> None:
    """E2E JS seam check: app._resolveFleetEffectiveState parses real cns_multipod.list_fleet_pods() payloads."""
    import cns_multipod

    repo = _init_pod_repo(tmp_path / "mp-ui-repo", "mp-ui-repo")
    cns_multipod.register_pod_heartbeat(
        repo,
        pod_id="pod-a",
        domain="lean-math",
        active_agents=42,
        max_agents_hint=200,
        cortex_sync_lag_s=2.5,
        mirror_health={"ref_format": "reftable", "healthy": True},
        status="healthy",
        scope_id="public",
    )

    snapshots: dict[str, Any] = {}
    snapshots["initial"] = cns_multipod.list_fleet_pods(repo)

    cns_multipod.control_fleet_pods(repo, scope="pod", action="pause", actor="alice", target_id="pod-a", reason_code="ops_test", reason="pause pod")
    snapshots["paused_pod"] = cns_multipod.list_fleet_pods(repo)

    cns_multipod.control_fleet_pods(repo, scope="pod", action="resume", actor="alice", target_id="pod-a", reason_code="ops_test", reason="resume pod")
    cns_multipod.control_fleet_pods(repo, scope="domain", action="throttle", actor="alice", target_id="lean-math", throttle_factor=0.35, reason_code="ops_test", reason="throttle dom")
    snapshots["throttled_dom"] = cns_multipod.list_fleet_pods(repo)

    cns_multipod.control_fleet_pods(repo, scope="global", action="kill_switch_trigger", actor="alice", confirm_token="global", reason_code="ops_test", reason="halt all")
    snapshots["killed_global"] = cns_multipod.list_fleet_pods(repo)

    cns_multipod.control_fleet_pods(repo, scope="global", action="kill_switch_clear", actor="alice", confirm_token="global", reason_code="ops_test", reason="clear halt")
    cns_multipod.control_fleet_pods(repo, scope="domain", action="resume", actor="alice", target_id="lean-math", reason_code="ops_test", reason="resume dom")
    snapshots["resumed_all"] = cns_multipod.list_fleet_pods(repo)

    payload_json = json.dumps(snapshots)
    script = r'''
const assert = require("assert");
const app = require("./framework/site_assets/app.js");
const snaps = JSON.parse(process.env.FLEET_SNAPS);

// Initial: healthy
let st = app._resolveFleetEffectiveState(snaps.initial.control, "pod", "pod-a", snaps.initial.pods[0]);
assert.strictEqual(st.paused, false);
assert.strictEqual(st.kill_switch, false);
assert.strictEqual(st.throttled, false);
assert.strictEqual(st.throttle_factor, 1);

// Pause pod via real cns_multipod state="paused"
st = app._resolveFleetEffectiveState(snaps.paused_pod.control, "pod", "pod-a", snaps.paused_pod.pods[0]);
assert.strictEqual(st.paused, true);
assert.strictEqual(st.kill_switch, false);

// Throttle domain via real cns_multipod state="throttled"
let domSt = app._resolveFleetEffectiveState(snaps.throttled_dom.control, "domain", "lean-math");
assert.strictEqual(domSt.paused, false);
assert.strictEqual(domSt.throttled, true);
assert.ok(Math.abs(domSt.throttle_factor - 0.35) < 1e-6);
st = app._resolveFleetEffectiveState(snaps.throttled_dom.control, "pod", "pod-a", snaps.throttled_dom.pods[0]);
assert.strictEqual(st.throttled, true);
assert.ok(Math.abs(st.throttle_factor - 0.35) < 1e-6);

// Global kill-switch via real cns_multipod kill_switch_active=true
let gSt = app._resolveFleetEffectiveState(snaps.killed_global.control, "global", "");
assert.strictEqual(gSt.kill_switch, true);
assert.strictEqual(gSt.paused, true);
st = app._resolveFleetEffectiveState(snaps.killed_global.control, "pod", "pod-a", snaps.killed_global.pods[0]);
assert.strictEqual(st.kill_switch, true);
assert.strictEqual(st.paused, true);

// Clear kill-switch + resume domain
gSt = app._resolveFleetEffectiveState(snaps.resumed_all.control, "global", "");
assert.strictEqual(gSt.kill_switch, false);
assert.strictEqual(gSt.paused, false);
st = app._resolveFleetEffectiveState(snaps.resumed_all.control, "pod", "pod-a", snaps.resumed_all.pods[0]);
assert.strictEqual(st.kill_switch, false);
assert.strictEqual(st.paused, false);
assert.strictEqual(st.throttled, false);
console.log("MULTIPOD_UI_SEAM_OK");
'''
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(REPO_ROOT),
        env={**dict(__import__("os").environ), "FLEET_SNAPS": payload_json},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "MULTIPOD_UI_SEAM_OK" in proc.stdout


def test_cortex_sync_cross_scope_cursor_isolation(tmp_path: Path) -> None:
    """Public sync waves must never advance repo_private cursors or leak private fact IDs."""
    repo = _init_pod_repo(tmp_path / "iso-pod", "iso-pod")
    v_all = cns_storage.ViewerContext.create(
        "sync-all",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}),
    )
    v_pub = cns_storage.ViewerContext.create("sync-pub", visible=frozenset({cns_storage.SCOPE_PUBLIC}))

    pub1 = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="thm/pub-1",
        payload={"summary": "public 1"},
        scope_id="public",
        viewer=v_all,
        post_board_message=False,
    )
    priv = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="thm/secret-priv",
        payload={"summary": "secret internal"},
        scope_id="repo_private",
        viewer=v_all,
        post_board_message=False,
    )
    pub2 = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="thm/pub-2",
        payload={"summary": "public 2"},
        scope_id="public",
        viewer=v_all,
        post_board_message=False,
    )

    class _CaptureAdapter:
        supports_per_pod_cursor = True

        def __init__(self) -> None:
            self.pushed: list[dict[str, Any]] = []

        def push_facts(self, facts: Any) -> dict[str, Any]:
            batch = [dict(f) for f in facts]
            self.pushed.extend(batch)
            return {"ok": True, "pushed": len(batch), "skipped_private": 0}

        def pull_facts(self, since_seq: int = 0, **kwargs: Any) -> list[dict[str, Any]]:
            return []

        def sync_snapshot(self, repo_root: Path | str, *, viewer: Any = None) -> dict[str, Any]:
            return {"ok": True}

    adapter = _CaptureAdapter()
    # First run public wave (sees seq 1 and seq 3; must NOT advance repo_private cursor past seq 2).
    res_pub = cns_cortex_sync.sync_cortex_wave(
        repo,
        adapter,
        pod_id="pod-iso",
        scope_id="public",
        viewer=v_pub,
        post_board_message=False,
    )
    assert res_pub["pushed"] == 2
    assert {f["fact_id"] for f in adapter.pushed} == {pub1["fact"]["fact_id"], pub2["fact"]["fact_id"]}

    pub_cursor_path = cns_cortex_sync._cursor_state_path(repo, scope_id="public")
    priv_cursor_path = cns_cortex_sync._cursor_state_path(repo, scope_id="repo_private")
    assert pub_cursor_path != priv_cursor_path
    pub_cursor_raw = pub_cursor_path.read_text(encoding="utf-8")
    assert priv["fact"]["fact_id"] not in pub_cursor_raw

    # Now run repo_private wave — seq 2 MUST still be exported!
    adapter.pushed.clear()
    res_priv = cns_cortex_sync.sync_cortex_wave(
        repo,
        adapter,
        pod_id="pod-iso",
        scope_id="repo_private",
        viewer=v_all,
        post_board_message=False,
    )
    assert res_priv["pushed"] == 1
    assert [f["fact_id"] for f in adapter.pushed] == [priv["fact"]["fact_id"]]
    priv_cursor = json.loads(priv_cursor_path.read_text(encoding="utf-8"))
    assert priv_cursor["scope_id"] == "repo_private"


def test_cortex_sync_paginates_over_1000_facts(tmp_path: Path) -> None:
    """sync_cortex_wave exports all >1,000 facts in ascending seq order (no silent cutoff)."""
    repo = _init_pod_repo(tmp_path / "bulk-pod", "bulk-pod")
    facts_path = cns_board.board_dir(repo) / cns_cortex.CORTEX_DIR_NAME / "facts.jsonl"
    facts_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for seq in range(1, 1051):
        lines.append(
            json.dumps(
                {
                    "seq": seq,
                    "fact_id": f"CTX-{seq:06d}-bulk",
                    "fact_type": "PROVED",
                    "target_key": f"thm/item-{seq}",
                    "approach_hash": "",
                    "scope_id": "public",
                    "author": "agent-bulk",
                    "verify_receipt_sha": "",
                    "payload": {"idx": seq},
                    "created_at": "2026-12-27T00:00:00Z",
                }
            )
        )
    facts_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    class _BulkCapture:
        supports_per_pod_cursor = True

        def __init__(self) -> None:
            self.seqs: list[int] = []

        def push_facts(self, facts: Any) -> dict[str, Any]:
            self.seqs = [int(f["seq"]) for f in facts]
            return {"ok": True, "pushed": len(self.seqs), "skipped_private": 0}

        def pull_facts(self, since_seq: int = 0, **kwargs: Any) -> list[dict[str, Any]]:
            return []

        def sync_snapshot(self, repo_root: Path | str, *, viewer: Any = None) -> dict[str, Any]:
            return {"ok": True}

    cap = _BulkCapture()
    res = cns_cortex_sync.sync_cortex_wave(
        repo,
        cap,
        pod_id="pod-bulk",
        scope_id="public",
        post_board_message=False,
    )
    assert res["pushed"] == 1050
    assert cap.seqs == list(range(1, 1051))


def test_cortex_sync_preserves_existing_pod_heartbeat_telemetry(tmp_path: Path) -> None:
    """Omitting active_agents / mirror_health in sync_cortex_wave must not clobber existing pod metrics."""
    repo = _init_pod_repo(tmp_path / "hb-pod", "hb-pod")
    cns_board._spi_write_json(
        repo,
        repo / ".cns-board" / "fleet" / "pods.json",
        {
            "version": 1,
            "pods": {
                "pod-alpha": {
                    "pod_id": "pod-alpha",
                    "domain": "lean-math",
                    "scope_id": "public",
                    "status": "healthy",
                    "active_agents": 77,
                    "max_agents_hint": 300,
                    "cortex_sync_lag_s": 5.0,
                    "mirror_health": {"ref_format": "reftable", "healthy": True},
                }
            },
        },
        scope_id="public",
    )

    class _NoopAdapter:
        supports_per_pod_cursor = True

        def push_facts(self, facts: Any) -> dict[str, Any]:
            return {"ok": True, "pushed": 0, "skipped_private": 0}

        def pull_facts(self, since_seq: int = 0, **kwargs: Any) -> list[dict[str, Any]]:
            return []

        def sync_snapshot(self, repo_root: Path | str, *, viewer: Any = None) -> dict[str, Any]:
            return {"ok": True}

    res = cns_cortex_sync.sync_cortex_wave(
        repo,
        _NoopAdapter(),
        pod_id="pod-alpha",
        domain="lean-math",
        scope_id="public",
        active_agents=None,
        mirror_health=None,
        post_board_message=False,
    )
    assert res["ok"] is True
    pods_doc = json.loads((repo / ".cns-board" / "fleet" / "pods.json").read_text(encoding="utf-8"))
    pod = pods_doc["pods"]["pod-alpha"]
    assert pod["active_agents"] == 77
    assert pod["max_agents_hint"] == 300
    assert pod["mirror_health"] == {"ref_format": "reftable", "healthy": True}


def test_fleet_control_api_priv06_filters_response_for_narrowed_viewer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/fleet/control must filter private pods/domains/audit_trail from narrowed viewers."""
    repo = _init_pod_repo(
        tmp_path / "priv-ctl-repo",
        "priv-ctl-repo",
        multi_user=True,
        local_handle="alice",
        local_role="leader",
    )
    cns_board._spi_write_json(
        repo,
        repo / ".cns-board" / "fleet" / "pods.json",
        {
            "version": 1,
            "pods": {
                "pod-pub-1": {
                    "pod_id": "pod-pub-1",
                    "domain": "pub-dom",
                    "scope_id": "public",
                    "status": "healthy",
                    "active_agents": 10,
                    "max_agents_hint": 100,
                },
                "pod-priv-1": {
                    "pod_id": "pod-priv-1",
                    "domain": "priv-dom",
                    "scope_id": "local_private",
                    "status": "healthy",
                    "active_agents": 5,
                    "max_agents_hint": 100,
                },
            },
        },
        scope_id="local_private",
    )
    cns_board._spi_write_json(
        repo,
        repo / ".cns-board" / "fleet" / "control.json",
        {
            "version": 1,
            "epoch": 2,
            "kill_switch_active": False,
            "global": {"state": "active", "throttle_factor": 1.0},
            "domains": {
                "priv-dom": {
                    "state": "paused",
                    "reason": "SECRET_DOMAIN_REASON",
                    "scope_id": "local_private",
                }
            },
            "pods": {
                "pod-priv-1": {
                    "state": "paused",
                    "reason": "SECRET_POD_REASON",
                    "updated_by": "secret-ops",
                    "scope_id": "local_private",
                }
            },
            "audit_trail": [
                {
                    "epoch": 1,
                    "scope": "pod",
                    "target_id": "pod-priv-1",
                    "action": "pause",
                    "actor": "secret-ops",
                    "reason": "SECRET_AUDIT_REASON",
                    "scope_id": "local_private",
                }
            ],
        },
        scope_id="local_private",
    )
    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    # Attempting to control private pod directly with narrowed viewer -> 403
    st_priv, _d_priv, _h = _dispatch(
        srv,
        "POST",
        "/api/fleet/control?exclude_private=1",
        body_json={
            "scope": "pod",
            "target_id": "pod-priv-1",
            "action": "pause",
            "reason_code": "ops_check",
            "reason": "try private",
        },
        csrf=True,
    )
    assert st_priv == 403

    # Controlling public pod with narrowed viewer -> 200 with zero private leakage
    st_pub, d_pub, _h = _dispatch(
        srv,
        "POST",
        "/api/fleet/control?exclude_private=1",
        body_json={
            "scope": "pod",
            "target_id": "pod-pub-1",
            "action": "pause",
            "reason_code": "ops_check",
            "reason": "public pause",
        },
        csrf=True,
    )
    assert st_pub == 200
    assert "pod-pub-1" in d_pub["control"]["pods"]
    assert "pod-priv-1" not in d_pub["control"]["pods"]
    assert "priv-dom" not in d_pub["control"]["domains"]
    raw_dump = json.dumps(d_pub)
    for leak in ("pod-priv-1", "priv-dom", "SECRET_DOMAIN_REASON", "SECRET_POD_REASON", "SECRET_AUDIT_REASON", "secret-ops"):
        assert leak not in raw_dump, f"PRIV-06 leak detected: {leak!r}"
