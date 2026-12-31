"""End-to-end API, security-gate, PRIV-06, and Node UI round-trip tests for v2.14.0 Dashboard Adaptive UI (S5-02a)."""

from __future__ import annotations

import hashlib
import http.client
import http.server
import io
import json
import shutil
import socketserver
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
ASSETS_DIR = FRAMEWORK / "site_assets"
I18N_DIR = ASSETS_DIR / "i18n"

if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_adaptive  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_cortex  # noqa: E402
import cns_frontier  # noqa: E402
import cns_llm_router  # noqa: E402
import cns_multipod  # noqa: E402
import cns_pods  # noqa: E402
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


def _make_repo(
    tmp_path: Path,
    name: str,
    *,
    multi_user: bool = False,
    local_handle: str = "alice",
    local_role: str = "leader",
    init_git: bool = True,
) -> Path:
    repo = tmp_path / name
    (repo / ".cns-board").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {
        "repo_id": name,
        "site": {"title": name},
        "privacy": {"repo_posture": "private_team"},
    }
    if multi_user:
        cfg["team"] = {
            "mode": "multi_user",
            "leader": "alice",
            "members": [
                {"uid": "u-alice", "handle": "alice", "role": "leader"},
                {"uid": "u-bob", "handle": "bob", "role": "contributor"},
            ],
        }
        uid = "u-alice" if local_handle == "alice" else "u-bob"
        (repo / ".cns-local" / "identity.json").write_text(
            json.dumps(
                {
                    "uid": uid,
                    "handle": local_handle,
                    "display_name": local_handle.title(),
                    "role": local_role,
                }
            ),
            encoding="utf-8",
        )
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    (repo / ".cns-local" / "privacy_posture.json").write_text(
        json.dumps({"repo_posture": "private_team", "pinned_by": "owner"}),
        encoding="utf-8",
    )
    if init_git:
        subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True, capture_output=True)
        (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
        epic_mod.init_epic(repo / "specs" / "EPIC_001_PUB", "EPIC_001_PUB", "Public Epic", light=True)
        subprocess.run(["git", "-C", str(repo), "add", "README.md", "cns", "specs"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    return repo


def _make_unbound_server(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    writable: bool = True,
    exclude_private: bool = False,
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
        exclude_private=exclude_private,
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

        def makefile(self, mode: str, *args: object, **kwargs: object) -> Any:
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

        def makefile(self, mode: str, *args: object, **kwargs: object) -> Any:
            return self._bio

    resp = http.client.HTTPResponse(_FakeRespSock(resp_raw))  # type: ignore[arg-type]
    resp.begin()
    raw_body = resp.read()
    resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    ctype = resp_hdrs.get("content-type", "")
    payload: Any = (
        json.loads(raw_body.decode("utf-8"))
        if "application/json" in ctype
        else raw_body.decode("utf-8", errors="replace")
    )
    return resp.status, payload, resp_hdrs


def _run_node(script: str) -> str:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed in test environment")
    proc = subprocess.run(
        [node_bin, "-"],
        input=script,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"Node exited {proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout


def test_models_config_effort_65536_and_capability_traits_roundtrip_repo_and_global(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path, "models-rt")
    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    st_init, data_init, _ = _dispatch(srv, "GET", "/api/models/config")
    assert st_init == 200
    assert data_init["default_max_tokens_per_call"] == 65536
    assert data_init["caps"]["max_tokens_per_call"] == 65536

    for scope in ("repo", "global"):
        save_payload = {
            "scope": scope,
            "merge": False,
            "active_preset": "custom",
            "default_effort": "high",
            "capabilities": {
                "gemini-4-neon": {
                    "supports_effort": True,
                    "effort_wire_format": "gemini_thinking_level",
                    "max_output_tokens": 65536,
                    "min_response_tokens": 4096,
                    "omit_max_tokens_by_default": True,
                }
            },
            "profiles": {
                "neon_worker": {
                    "provider": "gemini",
                    "model": "gemini-4-neon",
                    "base_url": "https://generativelanguage.googleapis.com/v1beta",
                    "api_key_env": "GEMINI_API_KEY",
                    "cost_tier": "frontier",
                    "effort": "max",
                    "max_tokens": 65536,
                    "timeout_seconds": 180,
                    "supports_effort": True,
                    "effort_wire_format": "gemini_thinking_level",
                    "max_output_tokens": 65536,
                    "min_response_tokens": 4096,
                    "omit_max_tokens_by_default": True,
                    "allow_card_override": True,
                    "data_collection": "deny",
                    "enabled": True,
                }
            },
            "surfaces": {
                "headless_worker": {"profile": "neon_worker", "fallbacks": ["local_default"]},
            },
            "caps": {
                "max_usd_per_day": 25.0,
                "max_usd_per_card": 2.5,
                "max_tokens_per_call": 65536,
            },
        }
        st_save, data_save, _ = _dispatch(srv, "POST", "/api/models/config", body_json=save_payload, csrf=True)
        assert st_save == 200, data_save
        assert data_save["default_effort"] == "high"
        assert data_save["default_max_tokens_per_call"] == 65536
        assert data_save["caps"]["max_tokens_per_call"] == 65536
        assert data_save["capabilities"]["gemini-4-neon"]["max_output_tokens"] == 65536
        prof = data_save["profiles"]["neon_worker"]
        assert prof["effort"] == "max"
        assert prof["max_tokens"] == 65536
        assert prof["timeout_seconds"] == 180
        assert prof["supports_effort"] is True
        assert prof["effort_wire_format"] == "gemini_thinking_level"
        assert prof["max_output_tokens"] == 65536
        assert prof["min_response_tokens"] == 4096
        assert prof["omit_max_tokens_by_default"] is True

        # Partial UI update omitting capability traits with merge=False must STILL preserve traits on same model/provider
        partial_ui_save = {
            "scope": scope,
            "merge": False,
            "active_preset": "custom",
            "profiles": {
                "neon_worker": {
                    "provider": "gemini",
                    "model": "gemini-4-neon",
                    "base_url": "https://generativelanguage.googleapis.com/v1beta",
                    "api_key_env": "GEMINI_API_KEY",
                    "cost_tier": "frontier",
                    "allow_card_override": False,
                    "data_collection": "deny",
                    "enabled": True,
                }
            },
            "caps": {"max_tokens_per_call": 65536},
        }
        st_part, data_part, _ = _dispatch(srv, "POST", "/api/models/config", body_json=partial_ui_save, csrf=True)
        assert st_part == 200, data_part
        prof_after = data_part["profiles"]["neon_worker"]
        assert prof_after["effort"] == "max"
        assert prof_after["max_output_tokens"] == 65536
        assert prof_after["effort_wire_format"] == "gemini_thinking_level"
        assert data_part["default_effort"] == "high"
        assert "gemini-4-neon" in data_part["capabilities"]

        # UI 'none' sentinel clears effort cleanly without raising 400 invalid_effort
        st_none, data_none, _ = _dispatch(
            srv,
            "POST",
            "/api/models/config",
            body_json={"scope": scope, "merge": True, "default_effort": "none"},
            csrf=True,
        )
        assert st_none == 200, data_none
        assert data_none["default_effort"] == ""


def test_cortex_dead_end_invalidate_forwards_overturn_rank_and_receipt_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path, "cortex-inv")
    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    # Publish a Rank-1 (agreement across 2 independent models) DEAD_END fact
    f_rank1 = cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="lemma:rank1_target",
        author="worker-1",
        scope_id="public",
        payload={
            "summary": "Failed across two independent models",
            "models_tried": ["gemini-4-neon", "claude-opus-4"],
            "epistemic_mark": "agreement",
        },
    )
    fid1 = f_rank1["fact"]["fact_id"]

    # Publish a Rank-3 (verified on-disk receipt) DEAD_END fact
    rcpt_dir = repo / "specs" / "EPIC_001_PUB" / "evidence"
    rcpt_dir.mkdir(parents=True, exist_ok=True)
    orig_rcpt = rcpt_dir / "dead_end_rcpt.json"
    orig_rcpt_bytes = json.dumps({"status": "FAIL", "card_id": "S1-01", "exit_code": 1}).encode("utf-8")
    orig_rcpt.write_bytes(orig_rcpt_bytes)
    orig_sha = f"sha256:{hashlib.sha256(orig_rcpt_bytes).hexdigest()}"

    f_rank3 = cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="lemma:rank3_target",
        author="worker-2",
        scope_id="public",
        payload={"summary": "Kernel counterexample receipt"},
        verify_receipt_sha=orig_sha,
        receipt_path="specs/EPIC_001_PUB/evidence/dead_end_rcpt.json",
    )
    fid3 = f_rank3["fact"]["fact_id"]

    # Security gates: missing CSRF -> 403, bad Host -> 403
    st_nocsrf, _, _ = _dispatch(
        srv,
        "POST",
        "/api/cortex/dead-end/invalidate",
        body_json={"fact_id": fid1, "reason": "attempt without csrf"},
        csrf=False,
    )
    assert st_nocsrf == 403
    st_badhost, _, _ = _dispatch(
        srv,
        "POST",
        "/api/cortex/dead-end/invalidate",
        body_json={"fact_id": fid1, "reason": "attempt bad host"},
        headers={"Host": "evil.example.com"},
        csrf=True,
    )
    assert st_badhost == 403

    # Rank-1 DEAD_END rejected when overturn evidence is omitted (rank 0 < rank 1)
    st_low, data_low, _ = _dispatch(
        srv,
        "POST",
        "/api/cortex/dead-end/invalidate",
        body_json={"fact_id": fid1, "reason": "no overturn evidence supplied"},
        csrf=True,
    )
    assert st_low == 400
    assert data_low["error"] == "invalid_request"

    # Rank-1 DEAD_END overturned when independent_models + overturn_rank=1 are forwarded
    st_ok1, data_ok1, _ = _dispatch(
        srv,
        "POST",
        "/api/cortex/dead-end/invalidate",
        body_json={
            "fact_id": fid1,
            "reason": "Confirmed viable by two independent frontier models",
            "overturn_rank": 1,
            "independent_models": ["gemini-4-neon", "gpt-5"],
        },
        csrf=True,
    )
    assert st_ok1 == 200, data_ok1
    assert data_ok1["invalidation"]["overturn_rank"] == 1

    # Rank-3 DEAD_END overturned when verified receipt SHA + path are forwarded
    overturn_rcpt = rcpt_dir / "overturn_rcpt.json"
    overturn_bytes = json.dumps({"status": "PASS", "card_id": "S1-01", "exit_code": 0}).encode("utf-8")
    overturn_rcpt.write_bytes(overturn_bytes)
    overturn_sha = f"sha256:{hashlib.sha256(overturn_bytes).hexdigest()}"

    st_ok3, data_ok3, _ = _dispatch(
        srv,
        "POST",
        "/api/cortex/dead-end/invalidate",
        body_json={
            "fact_id": fid3,
            "reason": "Kernel proof compiled with verified receipt",
            "overturn_rank": 3,
            "verify_receipt_sha": overturn_sha,
            "verify_receipt_path": "specs/EPIC_001_PUB/evidence/overturn_rcpt.json",
        },
        csrf=True,
    )
    assert st_ok3 == 200, data_ok3
    assert data_ok3["invalidation"]["overturn_rank"] == 3
    assert data_ok3["invalidation"]["receipt_verified"] is True


def test_settings_get_post_v214_sections_validation_and_chat_store_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path, "settings-v214")
    srv = _make_unbound_server(repo, monkeypatch, writable=True)

    # Explicit global scope must reject v2.14.0 repo-config sections
    st_glob, data_glob, _ = _dispatch(
        srv,
        "POST",
        "/api/settings",
        body_json={"scope": "global", "adaptive": {"ceremony": {"level": "c1"}}},
        csrf=True,
    )
    assert st_glob == 400
    assert data_glob["error"] == "scope_mismatch"

    # Raw secret inside replica must fail closed via validate_replica_config
    st_sec, data_sec, _ = _dispatch(
        srv,
        "POST",
        "/api/settings",
        body_json={"scope": "repo", "replica": {"secret_key": "super-secret-value"}},
        csrf=True,
    )
    assert st_sec == 400
    assert data_sec["error"] == "invalid_replica_settings"

    # Save all v2.14.0 sections (including shorthand ceremony.level='1' -> 'c1') without touching chat_store
    st_save, data_save, _ = _dispatch(
        srv,
        "POST",
        "/api/settings",
        body_json={
            "scope": "repo",
            "adaptive": {"ceremony": {"level": "1"}},
            "pods": {"max_agents_per_pod": 160, "checkpoint_interval_s": 25.0},
            "scale": {"auto_scale": True, "max_tier": 2},
            "merge_train": {"batch_cap": 16, "disjoint_batch_cap": 96, "stale_contract_preflight": True},
            "cortex": {"notify_debounce_ms": 200, "max_subtask_depth": 10},
            "percolation": {"base_dwell_seconds": 45.0, "max_flips_before_quarantine": 4},
            "replica": {"bucket": "cns-offhost-backups", "cipher": "stdlib-aead", "passphrase_env": "CNS_REPLICA_PASS"},
        },
        csrf=True,
    )
    assert st_save == 200, data_save
    enriched = data_save["settings"]
    assert enriched["adaptive"]["ceremony"]["level"] in ("c1", "c1_guided_dag")
    assert enriched["pods"]["max_agents_per_pod"] == 160
    assert enriched["pods"]["checkpoint_interval_s"] == 25.0
    assert enriched["scale"]["max_tier"] == 2
    assert enriched["merge_train"]["disjoint_batch_cap"] == 96
    assert enriched["cortex"]["max_subtask_depth"] == 10
    assert enriched["percolation"]["base_dwell_seconds"] == 45.0
    assert enriched["replica"]["bucket"] == "cns-offhost-backups"

    st_get, data_get, _ = _dispatch(srv, "GET", "/api/settings")
    assert st_get == 200
    assert data_get["adaptive"]["ceremony"]["level"] in ("c1", "c1_guided_dag")
    assert data_get["pods"]["max_agents_per_pod"] == 160
    assert data_get["merge_train"]["batch_cap"] == 16
    assert data_get["replica"]["cipher"] == "stdlib-aead"


def test_adaptive_status_and_frontier_percolation_enforce_priv06_viewer_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path, "adaptive-priv06")
    # Create a private epic
    epic_mod.init_epic(repo / "specs" / "EPIC_002_SEC", "EPIC_002_SEC", "Confidential Stream", light=True)
    epic_md = repo / "specs" / "EPIC_002_SEC" / "_cns" / "EPIC.md"
    if not epic_md.is_file():
        epic_md = repo / "specs" / "EPIC_002_SEC" / "_eos" / "EPIC.md"
    epic_md.write_text(
        epic_md.read_text(encoding="utf-8").replace("status: active", "status: active\nprivate: true"),
        encoding="utf-8",
    )

    # Emit one public Impossibility Dossier and one local_private Impossibility Dossier
    pub_dos = cns_adaptive.emit_impossibility_dossier(
        repo,
        goal_id="PUB-GOAL-1",
        epic_id="EPIC_001_PUB",
        scope_id="public",
        trigger_reason="kernel_falsified",
        kernel_counterexample="Counterexample at n=7",
    )
    priv_dos = cns_adaptive.emit_impossibility_dossier(
        repo,
        goal_id="SECRET-ENTERPRISE-GOAL",
        epic_id="EPIC_002_SEC",
        scope_id="local_private",
        trigger_reason="stall_across_families",
        kernel_counterexample="Confidential commercial formula",
    )
    assert pub_dos["decision_id"].startswith("DEC-REFRAME-")
    assert priv_dos["decision_id"].startswith("DEC-REFRAME-")

    # Record receipt-attested bandit outcomes in both scopes
    b_pub = cns_adaptive.record_bandit_outcome(
        repo,
        scope_id="public",
        domain="lean",
        strategy="direct",
        model_profile="neon",
        ceremony_level="C0",
        verified_win=True,
        verify_receipt_sha="a" * 64,
        total_subtree_cost_usd=0.05,
        parent_reservation_usd=1.0,
    )
    b_priv = cns_adaptive.record_bandit_outcome(
        repo,
        scope_id="local_private",
        domain="secret_domain",
        strategy="secret_arm",
        model_profile="private_prof",
        ceremony_level="C2",
        verified_win=True,
        verify_receipt_sha="b" * 64,
        total_subtree_cost_usd=0.10,
        parent_reservation_usd=1.0,
    )
    assert b_pub["accepted"] is True
    assert b_priv["accepted"] is True

    # Record percolation states in public and local_private scopes
    cns_frontier._save_percolation_scope_doc_unlocked(
        repo,
        "public",
        {
            "schema_version": 1,
            "scope_id": "public",
            "nodes": {
                "lemma:pub_contested": {"status": "CONTESTED", "contested": True, "invalidation_epoch": 1},
                "lemma:pub_falsified": {"status": "FALSIFIED", "falsified": True, "invalidation_epoch": 2},
            },
        },
    )
    cns_frontier._save_percolation_scope_doc_unlocked(
        repo,
        "local_private",
        {
            "schema_version": 1,
            "scope_id": "local_private",
            "nodes": {
                "lemma:secret_private_node": {"status": "FALSIFIED", "falsified": True, "invalidation_epoch": 9},
            },
        },
    )

    srv_owner = _make_unbound_server(repo, monkeypatch, writable=True, exclude_private=False)
    st_own, data_own, _ = _dispatch(srv_owner, "GET", "/api/adaptive/status")
    assert st_own == 200
    own_goals = {d["goal_id"] for d in data_own["impossibility_dossiers"]}
    assert "PUB-GOAL-1" in own_goals
    assert "SECRET-ENTERPRISE-GOAL" in own_goals
    assert data_own["bandit"]["arms_count"] == 2

    # Public-only viewer must NEVER see local_private dossiers, private bandit arms, or private percolation nodes
    st_pub, data_pub, _ = _dispatch(srv_owner, "GET", "/api/adaptive/status?scopes=public")
    assert st_pub == 200
    pub_dump = json.dumps(data_pub)
    assert "PUB-GOAL-1" in pub_dump
    assert "SECRET-ENTERPRISE-GOAL" not in pub_dump
    assert priv_dos["decision_id"] not in pub_dump
    assert "secret_arm" not in pub_dump
    assert data_pub["bandit"]["arms_count"] == 1
    assert data_pub["can_recover_pods"] is False

    st_fr_pub, data_fr_pub, _ = _dispatch(srv_owner, "GET", "/api/frontier?scopes=public")
    assert st_fr_pub == 200
    fr_dump = json.dumps(data_fr_pub)
    assert "lemma:pub_contested" in fr_dump
    assert "lemma:pub_falsified" in fr_dump
    assert "lemma:secret_private_node" not in fr_dump
    assert data_fr_pub["percolation_summary"]["counts"]["contested"] == 1
    assert data_fr_pub["percolation_summary"]["counts"]["falsified"] == 1


def test_pods_recover_endpoint_gates_dry_run_default_and_failover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path, "pods-rec")
    epic_mod.init_epic(repo / "specs" / "EPIC_002_TWO", "EPIC_002_TWO", "Second Epic", light=True)
    subprocess.run(["git", "-C", str(repo), "add", "specs"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add second epic"], check=True, capture_output=True)

    boot_res = cns_pods.bootstrap_pods(
        repo,
        pods=2,
        mirror_root=".cns-local/pods",
        relocate_epics=True,
        apply=True,
    )
    assert boot_res["ok"] is True
    pod_ids = [p["pod_id"] for p in boot_res["plan"]["assignments"]]
    src_pod, dst_pod = pod_ids[0], pod_ids[1]

    monkeypatch.setenv("CNS_POD_BEACON_SECRET", "test-fleet-hmac-secret-key-0123456789")
    cfg_after_boot = cns_config.load_repo_config(repo_root=repo)
    src_carrier = cns_pods._resolve_pod_carrier_path(repo, cfg_after_boot, src_pod, None)
    cns_multipod.register_pod_heartbeat(repo, pod_id=dst_pod, status="healthy", carrier_path=src_carrier)
    ev_flush = cns_multipod.flush_pod_checkpoint_on_eviction(
        repo,
        pod_id=src_pod,
        carrier_path=src_carrier,
        scope_id="public",
    )
    assert ev_flush["ok"] is True

    # Read-only server must block POST /api/pods/recover (405 Method Not Allowed)
    srv_ro = _make_unbound_server(repo, monkeypatch, writable=False)
    st_ro, _, _ = _dispatch(
        srv_ro,
        "POST",
        "/api/pods/recover",
        body_json={"pod_id": src_pod, "to_pod": dst_pod},
        csrf=True,
    )
    assert st_ro in (403, 405)

    srv = _make_unbound_server(repo, monkeypatch, writable=True)
    # Missing CSRF -> 403
    st_csrf, _, _ = _dispatch(
        srv,
        "POST",
        "/api/pods/recover",
        body_json={"pod_id": src_pod, "to_pod": dst_pod},
        csrf=False,
    )
    assert st_csrf == 403

    # Public viewer -> 403 privacy_denied
    st_priv, data_priv, _ = _dispatch(
        srv,
        "POST",
        "/api/pods/recover?scopes=public",
        body_json={"pod_id": src_pod, "to_pod": dst_pod},
        csrf=True,
    )
    assert st_priv == 403
    assert data_priv["error"] == "privacy_denied"

    # Destructive cleanup is strictly forbidden -> 400
    st_destr, data_destr, _ = _dispatch(
        srv,
        "POST",
        "/api/pods/recover",
        body_json={"pod_id": src_pod, "to_pod": dst_pod, "destructive_cleanup": True},
        csrf=True,
    )
    assert st_destr == 400
    assert data_destr["error"] == "deny_destructive_cleanup"

    # Path traversal in carrier_path -> 400
    st_trav, data_trav, _ = _dispatch(
        srv,
        "POST",
        "/api/pods/recover",
        body_json={"pod_id": src_pod, "to_pod": dst_pod, "carrier_path": "../../etc"},
        csrf=True,
    )
    assert st_trav == 400
    assert data_trav["error"] == "invalid_pod_recover_path"

    # Default apply=False runs a safe dry-run check without mutating mounts
    st_dry, data_dry, _ = _dispatch(
        srv,
        "POST",
        "/api/pods/recover",
        body_json={"pod_id": src_pod, "to_pod": dst_pod},
        csrf=True,
    )
    assert st_dry == 200, data_dry
    assert data_dry["ok"] is True
    assert data_dry["dry_run"] is True
    assert data_dry["applied"] is False

    # apply=True executes 4-phase zero-loss failover and bumps pod_epoch
    st_app, data_app, _ = _dispatch(
        srv,
        "POST",
        "/api/pods/recover",
        body_json={"pod_id": src_pod, "to_pod": dst_pod, "apply": True},
        csrf=True,
    )
    assert st_app == 200, data_app
    assert data_app["ok"] is True
    assert data_app["applied"] is True


def test_node_app_js_adaptive_panel_models_65536_effort_and_rtl_percolation_badges() -> None:
    node_script = r'''
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const localesMeta = JSON.parse(fs.readFileSync("framework/site_assets/i18n/locales.json", "utf8"));
const enCatalog = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));
const bundles = {};
for (const m of localesMeta) {
  bundles[m.code] = JSON.parse(fs.readFileSync(`framework/site_assets/i18n/${m.code}.json`, "utf8"));
}
const appJs = fs.readFileSync("framework/site_assets/app.js", "utf8");

const byId = new Map();
const allCreated = [];
function makeClassList(el) {
  return {
    add: (...cls) => {
      const s = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
      cls.forEach((c) => s.add(c));
      el.className = Array.from(s).join(" ");
    },
    remove: (...cls) => {
      const s = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
      cls.forEach((c) => s.delete(c));
      el.className = Array.from(s).join(" ");
    },
    toggle: (c, force) => {
      const s = new Set(String(el.className || "").split(/\s+/).filter(Boolean));
      const next = force === undefined ? !s.has(c) : Boolean(force);
      if (next) s.add(c); else s.delete(c);
      el.className = Array.from(s).join(" ");
      return next;
    },
    contains: (c) => String(el.className || "").split(/\s+/).filter(Boolean).includes(c),
  };
}
function makeEl(tag, props = {}) {
  let htmlBuf = "";
  const listeners = {};
  const el = {
    tagName: String(tag).toUpperCase(),
    id: props.id || "",
    className: props.className || "",
    hidden: Boolean(props.hidden),
    open: false,
    value: "",
    checked: false,
    disabled: false,
    textContent: "",
    title: "",
    placeholder: "",
    children: [],
    attrs: {},
    dataset: props.dataset || {},
    style: {},
    scrollTop: 0,
    listeners,
    get firstChild() { return this.children[0] || null; },
    get innerHTML() { return htmlBuf; },
    set innerHTML(val) {
      htmlBuf = String(val == null ? "" : val);
      for (const m of htmlBuf.matchAll(/\bid="([^"]+)"/g)) {
        if (!byId.has(m[1])) makeEl("div", { id: m[1] });
      }
    },
    setAttribute(k, v) {
      this.attrs[k] = String(v);
      if (k === "id") { this.id = String(v); byId.set(this.id, this); }
      if (k === "lang") this.lang = String(v);
      if (k === "dir") this.dir = String(v);
    },
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    appendChild(c) { c.parentNode = this; this.children.push(c); if (c.id) byId.set(c.id, c); return c; },
    removeChild(c) { this.children = this.children.filter((x) => x !== c); return c; },
    remove() { if (this.id) byId.delete(this.id); },
    insertBefore(c) { c.parentNode = this; this.children.push(c); if (c.id) byId.set(c.id, c); return c; },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    showModal() { this.open = true; },
    close() { this.open = false; },
    focus() {},
    scrollIntoView() {},
    closest() { return null; },
    querySelectorAll() { return []; },
    querySelector(sel) {
      if (typeof sel === "string" && sel.startsWith("#")) return byId.get(sel.slice(1)) || null;
      if (sel === ".toast-close-btn" || sel === ".toast-close") return makeEl("button");
      return null;
    },
    getBoundingClientRect() { return { left: 0, top: 0, right: 800, bottom: 600 }; },
  };
  Object.assign(el, props);
  el.classList = makeClassList(el);
  if (el.id) byId.set(el.id, el);
  allCreated.push(el);
  return el;
}

const docRoot = makeEl("html", { lang: "en-US", dir: "ltr" });
const body = makeEl("body");
docRoot.appendChild(body);
const navTabs = makeEl("nav", { className: "tabs" });
for (const t of ["overview", "kanban", "epics", "graphs", "audit", "chronology", "mission", "board"]) {
  navTabs.appendChild(makeEl("button", { id: `tab-${t}`, className: "tab-btn", dataset: { tab: t } }));
  body.appendChild(makeEl("section", { id: `panel-${t}`, className: "tab-panel" }));
}
body.appendChild(navTabs);
for (const id of [
  "repoTitle", "repoMeta", "count-kanban", "count-epics", "count-graphs", "count-audit", "count-chronology",
  "globalSearch", "globalSearchClear", "globalSearchKbd", "refreshBtn", "autoRefreshWrap", "autoRefreshChk",
  "quickAddBtn", "alertsToggleBtn", "settingsBtn", "chatToggleBtn", "chatCloseBtn", "chatForm", "chatInput",
  "chatFabWrap", "chatFabBtn", "chatFabHideBtn", "inspectorDialog", "inspectorTitle", "inspectorBadges",
  "inspectorBody", "cmdPalette", "cmdPaletteInput", "cmdPaletteList", "cmdPaletteBtn", "exportMenuWrap",
  "exportMenuBtn", "exportDropdown", "toastStack", "topInboxBtn", "topInboxUnreadBadge",
  "portfolioControlsWrap", "portfolioRepoSelect", "portfolioDrawerBtn", "portfolioCountBadge",
  "globalTrustAlertBanner", "serverReloadBtn", "serverRestartBanner", "popoutTabBtn"
]) {
  makeEl("div", { id });
}

const postedPayloads = [];
async function fakeFetch(url, opts = {}) {
  const u = String(url);
  if (opts && opts.method === "POST") {
    const parsed = JSON.parse(opts.body || "{}");
    postedPayloads.push({ url: u, body: parsed });
    if (u.endsWith("/models/config")) {
      return { ok: true, status: 200, json: async () => ({ ok: true, active_preset: "custom", default_effort: parsed.default_effort || "high", default_max_tokens_per_call: 65536, profiles: parsed.profiles || {}, surfaces: parsed.surfaces || {}, caps: parsed.caps || { max_tokens_per_call: 65536 }, capabilities: parsed.capabilities || {} }) };
    }
    return { ok: true, status: 200, json: async () => ({ ok: true, decision: "allow_pod_failover", settings: { adaptive: { ceremony: { level: "c1" } }, pods: { max_agents_per_pod: 200, checkpoint_interval_s: 30 }, repo_config_sha256: "abc123" } }) };
  }
  if (u.includes("/settings")) {
    return { ok: true, status: 200, json: async () => ({ source: "repo", provider: "local", model: "cns-local", providers: [{ id: "gemini", label: "Google Gemini", default_model: "gemini-4-neon" }], adaptive: { ceremony: { level: "auto" } }, pods: { max_agents_per_pod: 200, checkpoint_interval_s: 30 }, repo_config_sha256: "sha-init" }) };
  }
  if (u.includes("/models/config")) {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        active_preset: "custom",
        default_effort: "high",
        default_max_tokens_per_call: 65536,
        capabilities: { "gemini-4-neon": { max_output_tokens: 65536, supports_effort: true } },
        profiles: {
          local_default: { name: "local_default", provider: "local", model: "cns-local", cost_tier: "zero", enabled: true },
          neon_p: {
            name: "neon_p",
            provider: "gemini",
            model: "gemini-4-neon",
            cost_tier: "frontier",
            effort: "max",
            max_tokens: 65536,
            supports_effort: true,
            effort_wire_format: "gemini_thinking_level",
            max_output_tokens: 65536,
            omit_max_tokens_by_default: true,
            enabled: true,
          },
        },
        surfaces: { headless_worker: { profile: "neon_p", fallbacks: [] } },
        caps: { max_usd_per_day: null, max_usd_per_card: null, max_tokens_per_call: 65536 },
        providers: [{ id: "local", label: "Local" }, { id: "gemini", label: "Gemini" }],
      }),
    };
  }
  if (u.includes("/adaptive/status")) {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        ceremony: { configured_level: "auto", runtime_level: "c1_guided_dag", short_label: "C1", arms_count: 1, arms: [] },
        default_effort: "high",
        default_max_tokens_per_call: 65536,
        scale: { effective_tier: 1, effective_mode: "git_indexed", auto_scale: true, pinned: false },
        pods: { healthy: true, checkpoint_interval_s: 30, max_agents_per_pod: 200, count: 2, items: [{ pod_id: "pod-a", pod_epoch: 3, liveness_state: "healthy", healthy: true, assigned_epics: ["EPIC_001"] }, { pod_id: "pod-b", pod_epoch: 1, liveness_state: "healthy", healthy: true, assigned_epics: [] }] },
        impossibility_dossiers: [{ decision_id: "DEC-REFRAME-1234ABCD", goal_id: "G-STALLED", status: "paused_awaiting_human", reframe_generation: 1, max_reframe_generations: 2, reframe_options: [{ id: "weaken", label: "Weaken Hypothesis", description: "Bound domain" }] }],
        bandit: { contexts_count: 2, arms_count: 4, arms: [] },
      }),
    };
  }
  if (u.includes("/frontier")) {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        frontier_mode: "problem_solving",
        auto_show_mission_tab: true,
        lenses: [{ lens_id: "lean-proof", builtin: true }],
        percolation_summary: {
          counts: { contested: 1, suspect_hold: 1, stale_contract: 1, falsified: 1 },
          nodes: [
            { node_id: "lemma:alpha", badges: ["CONTESTED"] },
            { node_id: "lemma:beta", badges: ["SUSPECT_HOLD"] },
            { node_id: "branch:feat-1", badges: ["STALE_CONTRACT"] },
            { node_id: "thm:gamma", badges: ["FALSIFIED"] },
          ],
        },
      }),
    };
  }
  return { ok: true, status: 200, json: async () => ({ ok: true, facts: [], leases: [] }) };
}

const storage = new Map();
const sandbox = {
  console,
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: (fn) => fn(),
  fetch: fakeFetch,
  URL,
  Blob,
  URLSearchParams,
  Intl,
  navigator: { languages: ["en-US"], language: "en-US" },
  HTMLDialogElement: function () {},
  AbortController,
  ResizeObserver: class { observe() {} disconnect() {} },
  localStorage: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  },
  document: {
    documentElement: docRoot,
    body,
    createElement: (t) => makeEl(t),
    createTextNode: (txt) => ({ textContent: String(txt) }),
    getElementById: (id) => byId.get(id) || null,
    querySelector: (sel) => (sel === 'meta[name="color-scheme"]' ? makeEl("meta") : null),
    querySelectorAll: (sel) => {
      if (sel === ".tab-btn" || sel === "[data-tab]") return navTabs.children;
      return [];
    },
    addEventListener: () => {},
  },
  addEventListener: () => {},
  removeEventListener: () => {},
  window: null,
};
sandbox.window = sandbox;
sandbox.window.location = { hash: "", pathname: "/", search: "", origin: "http://127.0.0.1:8765" };
sandbox.location = sandbox.window.location;
sandbox.window.history = { replaceState: () => {}, pushState: () => {} };
sandbox.window.matchMedia = () => ({ matches: false, addEventListener: () => {} });
sandbox.window.__EOS_SNAPSHOT__ = { epics: [], items: [], decisions: [], generated_at: "2026-12-28T00:00:00Z" };
sandbox.window.__EOS_LIVE_API__ = "/api/state";
sandbox.window.__EOS_RUNTIME__ = {
  writable: true,
  csrf_token: "tok-test",
  settings_api: "/api/settings",
  models_config_api: "/api/models/config",
  adaptive_status_api: "/api/adaptive/status",
  pods_recover_api: "/api/pods/recover",
  frontier_api: "/api/frontier",
  privacy_posture_api: "/api/privacy/posture",
};
sandbox.window.__EOS_I18N_META__ = localesMeta;
sandbox.window.__EOS_I18N_EN__ = enCatalog;
sandbox.window.__EOS_I18N_BUNDLES__ = bundles;

vm.createContext(sandbox);
vm.runInContext(appJs, sandbox);

(async () => {
  // Switch to Arabic RTL and open Settings modal -> General + Advanced Models
  await sandbox.window.__EOS_I18N_TEST_HOOK__?.setLocale?.("ar");
  const settingsBtn = byId.get("settingsBtn");
  assert(settingsBtn && settingsBtn.listeners.click, "settingsBtn click listener missing");
  await settingsBtn.listeners.click[0]();

  const adpCard = byId.get("settingsAdaptiveOrchestrationCard");
  assert(adpCard, "Adaptive Orchestration card must mount in Settings -> General");
  assert(byId.get("settingsAdaptiveCeremonySelect"), "Ceremony selector missing");
  assert(byId.get("settingsAdaptiveDefaultEffortSelect"), "Default effort selector missing");
  assert(byId.get("settingsPodRecoverDryRunBtn"), "Pod recover dry-run button missing");
  assert(byId.get("settingsPodRecoverApplyBtn"), "Pod recover apply button missing");

  const collectText = (n, acc = []) => {
    if (n && n.textContent) acc.push(n.textContent);
    for (const c of (n && n.children) || []) collectText(c, acc);
    return acc;
  };
  const adpText = collectText(adpCard).join(" | ");
  assert(adpText.includes("DEC-REFRAME-1234ABCD"), "Impossibility Dossier ID missing from panel");
  assert(adpText.includes("C1"), "Runtime ceremony short label missing");

  // Switch to Models tab (lazy-fetches /api/models/config), then switch pane to Advanced and verify 65536 default + effort & trait preservation on save
  const modelsTabBtn = byId.get("settingsTabBtnModels");
  if (modelsTabBtn && modelsTabBtn.listeners && modelsTabBtn.listeners.click) {
    modelsTabBtn.listeners.click[0]();
    await new Promise((r) => setTimeout(r, 0));
  }
  const advBtn = byId.get("settingsModelsModeAdvancedBtn");
  assert(advBtn && advBtn.listeners.click, "Models Advanced mode button missing");
  advBtn.listeners.click[0]();

  const maxTokInput = byId.get("modelsAdvMaxTokens");
  assert(maxTokInput, "modelsAdvMaxTokens input missing");
  assert.strictEqual(maxTokInput.value, "65536", "Models UI max_tokens_per_call must default to 65536, not 16384");
  assert(byId.get("modelsAdvDefaultEffort"), "Top-level default_effort selector missing");

  const saveModelsBtn = byId.get("modelsSaveAdvancedBtn");
  assert(saveModelsBtn && saveModelsBtn.listeners.click, "modelsSaveAdvancedBtn missing");
  await saveModelsBtn.listeners.click[0]();

  const savedModelsReq = postedPayloads.find((p) => p.url.endsWith("/models/config"));
  assert(savedModelsReq, "Expected POST /api/models/config");
  assert.strictEqual(savedModelsReq.body.default_effort, "high");
  assert.strictEqual(savedModelsReq.body.caps.max_tokens_per_call, 65536);
  assert.strictEqual(savedModelsReq.body.profiles.neon_p.effort, "max");
  assert.strictEqual(savedModelsReq.body.profiles.neon_p.max_output_tokens, 65536);
  assert.strictEqual(savedModelsReq.body.profiles.neon_p.effort_wire_format, "gemini_thinking_level");
  assert.strictEqual(savedModelsReq.body.capabilities["gemini-4-neon"].max_output_tokens, 65536);

  // Trigger Mission tab render and verify localized percolation badges
  const missionTab = byId.get("tab-mission");
  if (missionTab && missionTab.listeners.click) {
    missionTab.listeners.click[0]();
  }
  await new Promise((r) => setTimeout(r, 0));
  if (missionTab && missionTab.listeners.click) {
    missionTab.listeners.click[0]();
  }
  const badgeEls = allCreated.filter((e) => e.dataset && e.dataset.percolationBadge);
  const badgeCodes = new Set(badgeEls.map((e) => e.dataset.percolationBadge));
  for (const expected of ["CONTESTED", "SUSPECT_HOLD", "STALE_CONTRACT", "FALSIFIED"]) {
    assert(badgeCodes.has(expected), `Missing percolation badge ${expected} in rendered Mission view`);
  }

  console.log("V214_ADAPTIVE_UI_NODE_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
'''
    out = _run_node(node_script)
    assert "V214_ADAPTIVE_UI_NODE_OK" in out
