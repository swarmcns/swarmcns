"""Unit & adversarial tests for S1-03: cns_replica_router, FinOps prefix-cache telemetry & Lean #119."""

from __future__ import annotations

import ast
import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_finops  # noqa: E402
import cns_replica  # noqa: E402
import cns_replica_router  # noqa: E402


def _init_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    return repo


def _write_local_models(repo: Path, payload: dict, *, mode: int = 0o600) -> Path:
    local_dir = repo / ".cns-local"
    local_dir.mkdir(exist_ok=True)
    path = local_dir / "models.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    os.chmod(path, mode)
    return path


def test_no_collision_with_backup_cns_replica() -> None:
    assert cns_replica.__file__ != cns_replica_router.__file__
    assert hasattr(cns_replica, "build_replica_bundle")
    assert hasattr(cns_replica_router, "ReplicaPoolRouter")


def test_cns_replica_router_offline_and_zero_raw_io() -> None:
    src = (FRAMEWORK / "cns_replica_router.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    banned_imports = {"socket", "ssl", "http", "urllib.request", "urllib.error", "requests", "httpx", "aiohttp"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name not in banned_imports, f"Disallowed network import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "") not in banned_imports, f"Disallowed network import: {node.module}"
        elif isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            assert name not in {"open", "read_text", "write_text", "read_bytes", "write_bytes", "atomic_write_text"}, (
                f"Disallowed raw IO call: {name}"
            )


def test_lean_119_matches_python_gate_all_128_states() -> None:
    lean_path = ROOT / "formal" / "lean" / "CnsFormal" / "ReplicaAffinityRouteGateMatrix.lean"
    lean_text = lean_path.read_text(encoding="utf-8")
    assert "sorry" not in lean_text
    assert re.search(r"\baxiom\b", lean_text) is None

    row_re = re.compile(
        r"^\s*\|\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*"
        r"(true|false),\s*(true|false),\s*(true|false)\s*=>\s*ReplicaAffinityRouteDecision\.(\w+)\s*$",
        re.MULTILINE,
    )
    rows = row_re.findall(lean_text)
    assert len(rows) == 128
    lean_table = {tuple(x == "true" for x in r[:7]): r[7] for r in rows}

    for args in itertools.product((False, True), repeat=7):
        py_dec = cns_replica_router.evaluate_replica_affinity_route_gate(*args)
        assert lean_table[args] == py_dec, f"Mismatch at {args}: python={py_dec}, lean={lean_table[args]}"


def test_deterministic_sticky_pinning_and_failover() -> None:
    specs = [
        cns_replica_router.ReplicaSpec(
            replica_id=f"r{i}",
            provider="vllm",
            model="Qwen/Qwen2.5-7B-Instruct",
            base_url=f"http://127.0.0.1:{8000 + i}/v1",
            max_slots=2,
            pin_source="loopback",
        )
        for i in range(4)
    ]
    router = cns_replica_router.ReplicaPoolRouter(specs, circuit_breaker_threshold=2, circuit_breaker_cooldown_seconds=30.0)

    d1 = router.route(scope_id="public", repo_id="demo", affinity_key="agent-1", model_id="Qwen/Qwen2.5-7B-Instruct")
    assert d1.ok is True
    assert d1.decision == "route_primary_sticky"
    assert d1.affinity_hit is True
    assert d1.failover is False
    primary_id = d1.replica_id
    router.release_slot(primary_id)

    # Repeated turn routes deterministically to same replica.
    d2 = router.route(scope_id="public", repo_id="demo", affinity_key="agent-1", model_id="Qwen/Qwen2.5-7B-Instruct")
    assert d2.ok is True and d2.replica_id == primary_id and d2.affinity_hit is True

    # Saturate primary slots (max_slots=2) -> deterministic failover.
    d3 = router.route(scope_id="public", repo_id="demo", affinity_key="agent-1", model_id="Qwen/Qwen2.5-7B-Instruct")
    assert d3.ok is True and d3.replica_id == primary_id
    d4 = router.route(scope_id="public", repo_id="demo", affinity_key="agent-1", model_id="Qwen/Qwen2.5-7B-Instruct")
    assert d4.ok is True and d4.failover is True and d4.affinity_hit is False
    assert d4.decision == "failover_secondary_healthy"
    assert d4.replica_id != primary_id
    fb_id = d4.replica_id
    router.release_slot(d4.replica_id)
    router.release_slot(primary_id)
    router.release_slot(primary_id)

    # Trip circuit breaker on primary -> same secondary selected deterministically.
    assert router.record_failure(primary_id, now_ts=100.0) == "degraded"
    assert router.record_failure(primary_id, now_ts=101.0) == "circuit_open"
    d5 = router.route(
        scope_id="public",
        repo_id="demo",
        affinity_key="agent-1",
        model_id="Qwen/Qwen2.5-7B-Instruct",
        now_ts=105.0,
    )
    assert d5.ok is True and d5.failover is True and d5.replica_id == fb_id
    router.release_slot(fb_id)

    # Recovery after cooldown + success restores sticky primary.
    router.record_success(primary_id)
    d6 = router.route(
        scope_id="public",
        repo_id="demo",
        affinity_key="agent-1",
        model_id="Qwen/Qwen2.5-7B-Instruct",
        now_ts=200.0,
    )
    assert d6.ok is True and d6.affinity_hit is True and d6.replica_id == primary_id


def test_max_replicas_cap_enforced() -> None:
    too_many = [
        cns_replica_router.ReplicaSpec(replica_id=f"r{i:02d}", base_url=f"http://127.0.0.1:{9000 + i}/v1")
        for i in range(cns_replica_router.MAX_REPLICAS + 1)
    ]
    with pytest.raises(cns_replica_router.ReplicaRouterError) as exc_info:
        cns_replica_router.ReplicaPoolRouter(too_many)
    assert exc_info.value.code == "too_many_replicas"


def test_failover_never_relaxes_egress_policy() -> None:
    specs = [
        cns_replica_router.ReplicaSpec(
            replica_id="pub-0",
            provider="openai_compat",
            model="m1",
            base_url="https://api.example.com/v1",
            pin_source="public_https",
        ),
        cns_replica_router.ReplicaSpec(
            replica_id="pub-1",
            provider="openai_compat",
            model="m1",
            base_url="https://api2.example.com/v1",
            pin_source="public_https",
        ),
    ]
    router = cns_replica_router.ReplicaPoolRouter(specs)
    d = router.route(scope_id="local_private", repo_id="r", affinity_key="a", model_id="m1", egress_policy="local_only")
    assert d.ok is False
    assert d.decision == "deny_egress_noncompliant"


def test_lan_pin_security_and_metadata_blocked_forever(tmp_path: Path) -> None:
    # Untrusted YAML/card/MCP sources rejected immediately.
    for src in ("tracked_yaml", "card_frontmatter", "mcp_args"):
        with pytest.raises(cns_replica_router.ReplicaSecurityError):
            cns_replica_router.reject_untrusted_lan_pin_fields(
                {"allow_private_lan_replicas": True, "allowed_lan_cidrs": ["10.0.0.0/24"]},
                source=src,
            )

    repo = _init_git_repo(tmp_path)

    # Insecure permissions (0o644) fail closed.
    _write_local_models(
        repo,
        {
            "allow_private_lan_replicas": True,
            "allowed_lan_cidrs": ["10.0.2.0/24"],
            "replica_pool": {
                "replicas": [
                    {
                        "replica_id": "lan-0",
                        "provider": "vllm",
                        "model": "qwen",
                        "base_url": "http://10.0.2.10:8000/v1",
                        "allow_insecure_lan_http": True,
                    }
                ]
            },
        },
        mode=0o644,
    )
    insecure_pin = cns_replica_router.load_local_lan_pin_config(repo)
    assert insecure_pin.allow_private_lan_replicas is False
    assert insecure_pin.mode_ok is False

    # Valid 0o600 local pin enables private-LAN pod.
    _write_local_models(
        repo,
        {
            "allow_private_lan_replicas": True,
            "allowed_lan_cidrs": ["10.0.2.0/24"],
            "replica_pool": {
                "replicas": [
                    {
                        "replica_id": "lan-0",
                        "provider": "vllm",
                        "model": "qwen",
                        "base_url": "http://10.0.2.10:8000/v1",
                        "allow_insecure_lan_http": True,
                    }
                ]
            },
        },
        mode=0o600,
    )
    pool = cns_replica_router.load_replica_pool_from_local_config(repo)
    d = pool.route(scope_id="public", repo_id="r", affinity_key="a", model_id="qwen")
    assert d.ok is True and d.replica_id == "lan-0"

    # Cloud metadata CIDR in allowed_lan_cidrs is rejected unconditionally.
    _write_local_models(
        repo,
        {"allow_private_lan_replicas": True, "allowed_lan_cidrs": ["169.254.0.0/16"]},
        mode=0o600,
    )
    with pytest.raises(cns_replica_router.ReplicaSecurityError) as exc_info:
        cns_replica_router.load_local_lan_pin_config(repo)
    assert exc_info.value.code == "metadata_cidr_blocked"

    # Metadata IPs blocked even with authorized LAN pin.
    lan_ok = cns_replica_router.LocalLanPinConfig(
        allow_private_lan_replicas=True,
        allowed_lan_cidrs=("10.0.2.0/24",),
        mode_ok=True,
    )
    for bad_url in (
        "https://169.254.169.254/v1",
        "https://100.100.100.200/v1",
        "https://[fe80::1]/v1",
        "https://[fd00:ec2::254]/v1",
        "https://metadata.google.internal/v1",
    ):
        egress_ok, lan_auth, _reason = cns_replica_router.validate_replica_endpoint_offline(
            cns_replica_router.ReplicaSpec(replica_id="bad", base_url=bad_url, pin_source="local_lan_pin"),
            local_lan_pin=lan_ok,
        )
        assert egress_ok is False and lan_auth is False


def test_finops_replica_cache_telemetry_aggregation(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    cns_finops.record_replica_telemetry(
        repo,
        replica_id="r0",
        model="Qwen/Qwen2.5-7B-Instruct",
        provider="vllm",
        prompt_tokens=1000,
        cached_tokens=800,
        affinity_hit=True,
        failover=False,
        latency_ms=100,
        now_epoch=1000.0,
    )
    cns_finops.record_replica_telemetry(
        repo,
        replica_id="r0",
        model="Qwen/Qwen2.5-7B-Instruct",
        provider="vllm",
        prompt_tokens=1000,
        cached_tokens=600,
        affinity_hit=True,
        failover=False,
        latency_ms=200,
        now_epoch=1001.0,
    )
    cns_finops.record_replica_telemetry(
        repo,
        replica_id="r1",
        model="Qwen/Qwen2.5-7B-Instruct",
        provider="vllm",
        prompt_tokens=500,
        cached_tokens=0,
        affinity_hit=False,
        failover=True,
        latency_ms=400,
        now_epoch=1002.0,
    )

    agg = cns_finops.summarize_replica_cache_telemetry(repo, now_epoch=1010.0)
    assert agg["total_calls"] == 3
    assert agg["total_prompt_tokens"] == 2500
    assert agg["total_cached_tokens"] == 1400
    assert agg["prefix_cache_hit_pct"] == 56.0
    assert agg["affinity_hits"] == 2
    assert agg["affinity_stickiness_pct"] == 66.7
    assert agg["estimated_prompt_tokens_saved"] == 1400
    assert agg["failover_count"] == 1
    assert agg["by_replica"]["r0"]["prefix_cache_hit_pct"] == 70.0
    assert agg["by_replica"]["r0"]["avg_latency_ms"] == 150.0
    assert agg["by_replica"]["r1"]["failover_count"] == 1
    assert agg["by_replica"]["r1"]["affinity_stickiness_pct"] == 0.0


def test_viewer_isolation_for_replica_pool_and_telemetry(tmp_path: Path) -> None:
    import cns_storage

    repo = _init_git_repo(tmp_path / "populated")
    empty_repo = _init_git_repo(tmp_path / "empty")
    _write_local_models(
        repo,
        {
            "allow_private_lan_replicas": True,
            "allowed_lan_cidrs": ["10.0.2.0/24"],
            "replica_pool": {
                "replicas": [
                    {
                        "replica_id": "lan-priv",
                        "provider": "vllm",
                        "model": "qwen",
                        "base_url": "https://10.0.2.10:8000/v1",
                    }
                ]
            },
        },
        mode=0o600,
    )
    cns_finops.record_replica_telemetry(
        repo,
        replica_id="lan-priv",
        model="qwen",
        provider="vllm",
        prompt_tokens=500,
        cached_tokens=400,
        affinity_hit=True,
        failover=False,
        cost_usd=0.12,
        now_epoch=2000.0,
    )

    pub_viewer = cns_storage.ViewerContext.public_only()
    pub_pool = cns_replica_router.load_replica_pool_from_local_config(repo, viewer=pub_viewer)
    empty_pool = cns_replica_router.load_replica_pool_from_local_config(empty_repo, viewer=pub_viewer)
    assert len(pub_pool.replicas) == 0
    assert pub_pool.status_snapshot() == empty_pool.status_snapshot()

    pub_tel = cns_finops.summarize_replica_cache_telemetry(repo, now_epoch=2010.0, viewer=pub_viewer)
    empty_tel = cns_finops.summarize_replica_cache_telemetry(empty_repo, now_epoch=2010.0, viewer=pub_viewer)
    assert pub_tel["total_calls"] == 0
    assert pub_tel["by_replica"] == {}
    assert pub_tel == empty_tel

    cli_tel = cns_finops.summarize_replica_cache_telemetry(repo, now_epoch=2010.0, viewer=cns_storage.ViewerContext.local_cli())
    assert cli_tel["total_calls"] == 1
    assert "lan-priv" in cli_tel["by_replica"]


@pytest.mark.parametrize(
    "obfuscated_host",
    [
        "0xa9fea9fe",
        "2852039166",
        "0251.0376.0251.0376",
        "169.254.43518",
        "0x646464c8",
    ],
)
def test_offline_hex_octal_decimal_short_ipv4_metadata_blocked(tmp_path: Path, obfuscated_host: str) -> None:
    import cns_llm_router

    rep = cns_replica_router.ReplicaSpec(
        replica_id="obf-meta",
        provider="vllm",
        base_url=f"https://{obfuscated_host}/v1",
        pin_source="public_https",
    )
    egress_ok, lan_ok, _reason = cns_replica_router.validate_replica_endpoint_offline(rep)
    assert egress_ok is False and lan_ok is False

    # Also blocked inside allowed_lan_hosts.
    repo = _init_git_repo(tmp_path / f"obf_{obfuscated_host.replace('.', '_')}")
    _write_local_models(
        repo,
        {"allow_private_lan_replicas": True, "allowed_lan_hosts": [obfuscated_host]},
        mode=0o600,
    )
    with pytest.raises(cns_replica_router.ReplicaSecurityError):
        cns_replica_router.load_local_lan_pin_config(repo)

    # Also blocked offline in cns_llm_router.sanitize_profile(..., resolve_dns=False).
    with pytest.raises(cns_llm_router.LlmRouterSSRFError):
        cns_llm_router.sanitize_profile(
            "bad_obf",
            {"provider": "vllm", "model": "qwen", "base_url": f"https://{obfuscated_host}/v1"},
            resolve_dns=False,
        )

    # Obfuscated RFC1918 private LAN (10.0.0.1 = 0x0a000001 = 167772161) blocked when unpinned.
    for priv_host in ("0x0a000001", "167772161"):
        _eg, priv_lan_ok, _why = cns_replica_router.validate_replica_endpoint_offline(
            cns_replica_router.ReplicaSpec(replica_id="obf-priv", base_url=f"https://{priv_host}/v1")
        )
        assert priv_lan_ok is False
        with pytest.raises(cns_llm_router.LlmRouterSSRFError):
            cns_llm_router.sanitize_profile(
                "bad_priv",
                {"provider": "vllm", "model": "qwen", "base_url": f"https://{priv_host}/v1"},
                resolve_dns=False,
            )
