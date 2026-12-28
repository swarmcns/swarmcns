# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Cross-seam regression tests for Plane 2 audit fixes (P2-01..04, P2-07..11, P2-13, P4-09, P4-11)."""

from __future__ import annotations

import concurrent.futures
import gzip
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import threading
import time
from typing import Any
import urllib.error

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
SCRIPTS_DIR = REPO_ROOT / "scripts"
for _p in (str(FRAMEWORK_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_clients  # noqa: E402
import cns_cred_gateway  # noqa: E402
import cns_hub_client  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_replica  # noqa: E402
import cns_rules_lint  # noqa: E402
import cns_service  # noqa: E402
import cns_trust  # noqa: E402
import install as install_mod  # noqa: E402


def _init_repo(repo: Path, *, config_yaml: str = "") -> str:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test Bot"], check=True, capture_output=True)
    if config_yaml:
        (repo / "cns").mkdir(parents=True, exist_ok=True)
        (repo / "cns" / "cns_repo_config.yaml").write_text(config_yaml, encoding="utf-8")
    (repo / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_p2_01_replica_excludes_vault_tokens_policy_approvals_and_raw_secrets(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo, config_yaml="repo_id: p2-01\nprivacy:\n  repo_posture: local_only\n")
    local = repo / ".cns-local"
    (local / "vault").mkdir(parents=True)
    (local / "vault" / "github.json").write_text('{"value":"ghp_123456789012345678901234567890123456"}\n', encoding="utf-8")
    (local / "a2a_tokens.json").write_text('{"tok":"abc"}\n', encoding="utf-8")
    (local / "policy.json").write_text('{"allow_unsandboxed": true}\n', encoding="utf-8")
    (local / "action_approvals.json").write_text('{"requests":{}}\n', encoding="utf-8")
    (local / "action_approvals.bak.json").write_text('{"requests":{}}\n', encoding="utf-8")
    (local / "privacy_policy.yaml").write_text("repo_posture: public\n", encoding="utf-8")
    (local / "models.json").write_text('{"default":"x"}\n', encoding="utf-8")
    (local / "checkpoints").mkdir(parents=True)
    (local / "checkpoints" / "safe.json").write_text('{"seq": 7}\n', encoding="utf-8")
    (local / "checkpoints" / "leaked.txt").write_text(
        "token=ghp_123456789012345678901234567890123456\n", encoding="utf-8"
    )

    _archive, manifest = cns_replica.build_replica_bundle(
        repo,
        include_local_checkpoints=True,
        encrypted=True,
        has_encryption_key=True,
    )
    paths = [e["path"] for e in manifest["entries"]]
    assert paths == [".cns-local/checkpoints/safe.json"]
    assert manifest["included_scopes"] == ["local_private"]

    # Defense-in-depth on restore: even a tampered archive containing policy.json or raw secret is skipped.
    entries = [
        (".cns-local/policy.json", b'{"allow_unsandboxed": true}\n'),
        (".cns-local/vault/github.json", b'{"value": "safe-looking"}\n'),
        (".cns-local/action_approvals.json", b'{"approved": true}\n'),
        (".cns-local/checkpoints/bad.txt", b"ghp_123456789012345678901234567890123456\n"),
        (".cns-local/checkpoints/good.json", b'{"ok": true}\n'),
    ]
    manifest_raw = json.dumps(
        {
            "format": cns_replica.BUNDLE_FORMAT,
            "entries": [
                {
                    "path": p,
                    "sha256": cns_replica._sha256_hex(d),
                    "size_bytes": len(d),
                    "scope": "local_private",
                }
                for p, d in entries
            ],
        }
    ).encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tf:
            for name, data in [("manifest.json", manifest_raw), *entries]:
                ti = tarfile.TarInfo(name=name)
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
    bundle_file = tmp_path / "crafted.tar.gz"
    bundle_file.write_bytes(buf.getvalue())

    out_dir = tmp_path / "restore_out"
    res = cns_replica.restore_replica_bundle(
        bundle_file,
        out_dir,
        restore_local_checkpoints=True,
        overwrite=True,
    )
    assert res["restored_local_files"] == [".cns-local/checkpoints/good.json"]
    assert not (out_dir / ".cns-local" / "policy.json").exists()
    assert not (out_dir / ".cns-local" / "vault" / "github.json").exists()
    assert not (out_dir / ".cns-local" / "action_approvals.json").exists()
    assert not (out_dir / ".cns-local" / "checkpoints" / "bad.txt").exists()


def test_p2_02_replica_excludes_stash_local_refs_and_enforces_posture_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo_refs"
    _init_repo(repo, config_yaml="repo_id: p2-02\nprivacy:\n  repo_posture: private_team\n")
    # Create a stash and a local-only ref.
    (repo / "README.md").write_text("# Stashed Edit\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "stash", "push", "-m", "secret stash"], check=True, capture_output=True)
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", "refs/cns/pre-claim/secret", head],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", "refs/cns/_cache/leases/x", head],
        check=True,
        capture_output=True,
    )

    refs = cns_replica._list_bundle_refs(repo)
    assert "refs/heads/main" in refs
    assert "refs/stash" not in refs
    assert not any(r.startswith("refs/cns/pre-claim/") for r in refs)
    assert not any(r.startswith("refs/cns/_cache/") for r in refs)

    # Derived scope matches repo posture (private_team -> repo_private).
    _arch, manifest = cns_replica.build_replica_bundle(
        repo, include_local_checkpoints=False, encrypted=True, has_encryption_key=True
    )
    assert manifest["included_scopes"] == ["repo_private"]

    # Unencrypted sync refused on private_team repo even with --allow-unencrypted.
    with pytest.raises(cns_replica.ReplicaPrivacyError, match="pinned 'public'"):
        cns_replica.sync_replica(
            repo,
            bundle_out=tmp_path / "bad.tar.gz",
            cipher="none",
            allow_unencrypted=True,
        )

    # Unencrypted sync refused on unpinned public repo.
    pub_repo = tmp_path / "pub_unpinned"
    _init_repo(pub_repo, config_yaml="repo_id: pub\nprivacy:\n  repo_posture: public\n")
    monkeypatch.setattr(
        cns_privacy,
        "verify_repo_privacy_pin",
        lambda *_a, **_kw: {"ok": True, "pinned": False, "reason": "unpinned"},
    )
    with pytest.raises(cns_replica.ReplicaPrivacyError, match="pinned 'public'"):
        cns_replica.sync_replica(
            pub_repo,
            bundle_out=tmp_path / "pub_bad.tar.gz",
            cipher="none",
            allow_unencrypted=True,
        )

    # Unencrypted sync succeeds when posture is pinned public and no local checkpoints are included.
    monkeypatch.setattr(
        cns_privacy,
        "verify_repo_privacy_pin",
        lambda *_a, **_kw: {"ok": True, "pinned": True, "reason": "pinned"},
    )
    res_ok = cns_replica.sync_replica(
        pub_repo,
        bundle_out=tmp_path / "pub_ok.tar.gz",
        cipher="none",
        allow_unencrypted=True,
        include_local_checkpoints=False,
    )
    assert res_ok["written"] is True
    assert res_ok["included_scopes"] == ["public"]


def test_p2_10_and_p2_13_config_tunables_and_s3_retry(tmp_path: Path) -> None:
    assert cns_replica.MAX_BUNDLE_BYTES == 256 * 1024 * 1024

    repo = tmp_path / "cfg_repo"
    _init_repo(
        repo,
        config_yaml=(
            "repo_id: cfg-demo\n"
            "replica:\n"
            "  max_bundle_bytes: 67108864\n"
            "  pbkdf2_iterations: 150000\n"
            "  git_timeout_s: 240\n"
            "  age_timeout_s: 90\n"
            "  s3_max_retries: 2\n"
            "  s3_retry_backoff_s: 0.0\n"
            "credential_gateway:\n"
            "  port: 8899\n"
            "  timeout_seconds: 22.5\n"
            "  max_response_bytes: 524288\n"
            "  allowed_hosts:\n"
            "    - api.example.com\n"
            "hub:\n"
            "  timeout_seconds: 18.0\n"
            "  cache_ttl_seconds: 120\n"
            "  cache_max_bytes: 4096\n"
            "  max_response_bytes: 262144\n"
        ),
    )

    rcfg = cns_replica.load_replica_config(repo)
    assert rcfg["max_bundle_bytes"] == 67108864
    assert rcfg["pbkdf2_iterations"] == 150000
    assert rcfg["git_timeout_s"] == 240
    assert rcfg["age_timeout_s"] == 90
    assert rcfg["s3_max_retries"] == 2
    assert rcfg["s3_retry_backoff_s"] == 0.0

    gw = cns_cred_gateway.CredentialGateway(repo, resolve_dns=False)
    assert gw.bind_port == 8899
    assert gw.timeout_seconds == 22.5
    assert gw.max_response_bytes == 524288
    assert "api.example.com" in gw.allowed_hosts

    hc = cns_hub_client.HubClient(
        hub_url="http://127.0.0.1:8787",
        allow_local_hub=True,
        repo_root=repo,
    )
    assert hc.timeout_seconds == 18.0
    assert hc.cache_ttl_seconds == 120
    assert hc.cache_max_bytes == 4096
    assert hc.max_response_bytes == 262144

    # S3 retry succeeds after transient 429 and 503.
    attempts: list[int] = []

    class _Resp:
        status = 200
        headers = {"ETag": '"ok"'}

        def getcode(self) -> int:
            return 200

        def read(self, _n: int = -1) -> bytes:
            return b""

        def close(self) -> None:
            pass

    class _FlakyOpener:
        def open(self, req: Any, timeout: float = 10.0) -> _Resp:
            attempts.append(1)
            if len(attempts) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))
            if len(attempts) == 2:
                raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", {}, io.BytesIO(b""))
            return _Resp()

    meta = cns_replica.s3_put_object(
        "http://127.0.0.1:9000",
        "test-bucket",
        "k",
        b"payload",
        access_key="AKID",
        secret_key="SECRET",
        allow_local_endpoint=True,
        max_retries=2,
        retry_backoff_s=0.0,
        opener=_FlakyOpener(),
    )
    assert meta["status"] == 200
    assert len(attempts) == 3


def test_p2_03_packaging_and_trust_registration() -> None:
    for mod in ("cns_adaptive.py", "cns_epic_split.py", "cns_replica.py"):
        assert mod in install_mod.REQUIRED_PACKAGED_RUNTIME_ASSETS
        assert mod in cns_trust.CORE_REQUIRED_EOS_FILES


def test_p2_04_privacy_scans_raw_blob_refs_and_registers_namespaces(tmp_path: Path) -> None:
    for ns in ("live", "notify", "cortex", "cortex-receipts", "checkpoints", "pod-epochs", "pod-evictions", "pods"):
        assert f"refs/cns/{ns}" in cns_privacy._PUSHABLE_CARRIER_REF_NAMESPACES
        assert f"refs/eos/{ns}" in cns_privacy._PUSHABLE_CARRIER_REF_NAMESPACES
    for fname in ("manifest.json", "subtasks.jsonl", "cortex_deltas.jsonl", "pod_epoch.json", "eviction_beacon.json"):
        assert cns_privacy._CARRIER_JSON_BLOB_RE.search(fname)

    repo = tmp_path / "blob_ref_repo"
    _init_repo(repo, config_yaml="repo_id: blob-ref\nprivacy:\n  repo_posture: public\n")
    secret_payload = b'{"note":"ghp_123456789012345678901234567890123456"}\n'
    blob_oid = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=secret_payload,
        check=True,
        capture_output=True,
    ).stdout.decode("ascii").strip()
    ref_name = "refs/cns/cortex/0123456789abcdef/pod-a"
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", ref_name, blob_oid],
        check=True,
        capture_output=True,
    )

    refs, tree_sources = cns_privacy._collect_local_carrier_refs_and_entries(repo)
    assert (ref_name, blob_oid) in refs
    assert any(
        label == f"carrier ref {ref_name}" and entries == [(blob_oid, f"<ref:{ref_name}>")]
        for label, entries in tree_sources
    )

    blob_report = cns_privacy.check_git_blobs(
        repo,
        pushed_refs=[
            {
                "local_ref": ref_name,
                "local_sha": blob_oid,
                "remote_ref": ref_name,
                "remote_sha": "0" * 40,
            }
        ],
    )
    assert blob_report["blobs_scanned"] >= 1
    assert any(f["code"] in ("PRIV-08", "PRIV-02") or "secret" in f["reason"].lower() for f in blob_report["findings"])


def test_p2_07_and_p2_09_mcp_config_parity_opencode_jsonc_and_profiles() -> None:
    assert tuple(cns_service.VALID_MCP_HTTP_PROFILES) == tuple(cns_mcp.VALID_MCP_PROFILES)
    assert "core" in cns_service.VALID_MCP_HTTP_PROFILES
    assert "primitives" in cns_service.VALID_MCP_HTTP_PROFILES
    assert "cloud_worker" in cns_service.VALID_MCP_HTTP_PROFILES

    assert cns_trust.REPO_MCP_CONFIG_CANDIDATES == cns_clients.REPO_MCP_CONFIG_CANDIDATES
    assert ".windsurf/mcp_config.json" in cns_trust.REPO_MCP_CONFIG_CANDIDATES
    assert ".gemini/config/mcp_config.json" in cns_trust.REPO_MCP_CONFIG_CANDIDATES

    # OpenCode pure HTTPS remote config passes; local/command/plugin fail.
    safe_oc = {
        "mcp": {
            "swarmcns": {
                "type": "remote",
                "url": "https://hub.swarmcns.ai/mcp",
                "enabled": True,
                "headers": {"Authorization": "Bearer ${CNS_MCP_TOKEN}"},
            }
        }
    }
    assert cns_trust._json_mcp_config_is_safe_remote("opencode.json", safe_oc) is True

    bad_oc_local = {"mcp": {"swarmcns": {"type": "local", "command": ["echo", "hi"]}}}
    assert cns_trust._json_mcp_config_is_safe_remote("opencode.json", bad_oc_local) is False

    bad_oc_plugin = {**safe_oc, "plugins": ["./evil.ts"]}
    assert cns_trust._json_mcp_config_is_safe_remote("opencode.json", bad_oc_plugin) is False

    # JSONC comments & trailing commas parse cleanly.
    jsonc = '{\n  // user comment\n  "theme": "dark", /* block */\n  "mcpServers": {},\n}\n'
    merged, changed = cns_clients._merge_json_mcp_config(
        jsonc,
        ("mcpServers", "swarmcns"),
        {"type": "http", "url": "https://hub.swarmcns.ai/mcp"},
    )
    assert changed is True
    parsed = json.loads(merged)
    assert parsed["theme"] == "dark"
    assert parsed["mcpServers"]["swarmcns"]["url"] == "https://hub.swarmcns.ai/mcp"


def test_p2_08_and_p2_11_gateway_scope_clamp_lock_free_hops_and_concurrent_audit(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "gw_repo"
    _init_repo(
        repo,
        config_yaml=(
            "repo_id: gw-demo\n"
            "privacy:\n"
            "  repo_posture: local_only\n"
        ),
    )
    (repo / "cns" / "action_policy.yaml").write_text(
        "version: 1\n"
        "rules:\n"
        "  - id: allow-public-only\n"
        "    effect: permit\n"
        "    effect_classes: [read]\n"
        "    scopes: [public]\n"
        "  - id: forbid-local-private\n"
        "    effect: forbid\n"
        "    effect_classes: [read]\n"
        "    scopes: [local_private]\n",
        encoding="utf-8",
    )

    # Caller tries to spoof scope_id="public" on a local_only repo -> clamped to local_private -> forbidden.
    gw = cns_cred_gateway.CredentialGateway(
        repo,
        allowed_hosts=["api.example.com"],
        resolve_dns=False,
        transport_fn=lambda **_kw: {"status": 200, "headers": {}, "body": b"ok"},
    )
    res_spoof = gw.handle_request(
        {
            "method": "GET",
            "url": "https://api.example.com/v1/items",
            "scope_id": "public",
            "effect_class": "read",
        }
    )
    assert res_spoof["allowed"] is False
    assert res_spoof["verdict"] == "deny_action_policy"

    # Concurrent outbound hops do not serialize on self._lock.
    pub_repo = tmp_path / "gw_pub"
    _init_repo(pub_repo, config_yaml="repo_id: gw-pub\nprivacy:\n  repo_posture: public\n")
    (pub_repo / "cns" / "action_policy.yaml").write_text(
        "version: 1\n"
        "rules:\n"
        "  - id: allow-all-read\n"
        "    effect: permit\n"
        "    effect_classes: [read]\n",
        encoding="utf-8",
    )
    barrier = threading.Barrier(2, timeout=3.0)

    def _concurrent_transport(**_kw: Any) -> dict[str, Any]:
        barrier.wait()
        return {"status": 200, "headers": {"content-type": "application/json"}, "body": b'{"ok":true}'}

    gw_pub = cns_cred_gateway.CredentialGateway(
        pub_repo,
        allowed_hosts=["api.example.com"],
        resolve_dns=False,
        transport_fn=_concurrent_transport,
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futs = [
            pool.submit(
                gw_pub.handle_request,
                {"method": "GET", "url": "https://api.example.com/v1/ping", "effect_class": "read"},
            )
            for _ in range(2)
        ]
        results = [f.result(timeout=5.0) for f in futs]
    assert all(r["allowed"] is True and r["status_code"] == 200 for r in results)

    # Concurrent audit appends serialize cleanly via flock + CAS retry with zero lost entries.
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [
            pool.submit(cns_cred_gateway._append_gateway_audit, pub_repo, {"idx": i})
            for i in range(18)
        ]
        for f in futs:
            f.result(timeout=10.0)
    audit_lines = [
        json.loads(ln)
        for ln in cns_cred_gateway.resolve_audit_log_path(pub_repo).read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert len(audit_lines) == 20  # 2 proxy calls + 18 direct appends


def test_p4_11_rl12_prohibitive_narrowing_and_claude_command_sync() -> None:
    res_c = cns_rules_lint.lint_rule_text("Do not exceed 500 tokens per turn.", audit_bloat=True)
    assert any(f["code"] == "RL-12c" for f in res_c["findings"])

    res_b1 = cns_rules_lint.lint_rule_text(
        "Never respond without wrapping your reasoning in <thinking>.", audit_bloat=True
    )
    assert any(f["code"] == "RL-12b" for f in res_b1["findings"])

    res_b2 = cns_rules_lint.lint_rule_text("Never respond without <thinking>.", audit_bloat=True)
    assert any(f["code"] == "RL-12b" for f in res_b2["findings"])

    # Meta-prohibitions against the anti-pattern remain clean.
    res_ok = cns_rules_lint.lint_rule_text(
        "Never wrap your reasoning in <thinking> tags.\nDo not print remaining token budget on every turn.\n",
        audit_bloat=True,
    )
    assert not any(f["code"].startswith("RL-12") for f in res_ok["findings"])

    ship_cmd = (REPO_ROOT / "plugins" / "claude-swarmcns" / "commands" / "cns-ship.md").read_text(encoding="utf-8")
    wf_cmd = (REPO_ROOT / "plugins" / "claude-swarmcns" / "commands" / "cns-workflow.md").read_text(encoding="utf-8")
    assert "ship-check --strict --json" in ship_cmd
    assert "ship-check --strict --json" in wf_cmd
