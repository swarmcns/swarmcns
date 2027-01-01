"""Tests for framework/cns_deploy.py (EPIC_079_K8S / S1-02)."""

from __future__ import annotations

import ast
import base64
import concurrent.futures
import copy
import hashlib
import itertools
import json
import os
import random
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_deploy  # noqa: E402
import cns_mcp_http  # noqa: E402
import cns_version  # noqa: E402
import cns_yaml_fallback  # noqa: E402
import epic  # noqa: E402

BANNED_NETWORK_MODULES = frozenset(
    {"urllib", "http", "socket", "requests", "httpx", "ssl", "ftplib", "smtplib", "aiohttp"}
)


def _load_docs(yaml_text: str) -> list[dict[str, Any]]:
    return cns_deploy._yaml_safe_load_all(yaml_text)


def _dump_docs(docs: list[dict[str, Any]]) -> str:
    return cns_deploy._yaml_safe_dump_all(docs)


# ---------------------------------------------------------------------------
# 1. Static AST, Purity & Constitutional Invariants
# ---------------------------------------------------------------------------


def test_cns_deploy_zero_network_imports_and_clean_handlers() -> None:
    src_path = FRAMEWORK_DIR / "cns_deploy.py"
    source = src_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(src_path))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                assert root not in BANNED_NETWORK_MODULES, f"Banned import {alias.name!r} at line {node.lineno}"
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            root = node.module.split(".", 1)[0]
            assert root not in BANNED_NETWORK_MODULES, f"Banned import from {node.module!r} at line {node.lineno}"
        elif isinstance(node, ast.ExceptHandler):
            is_bare = node.type is None
            is_pass_only = len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
            assert not is_bare, f"Bare except at line {node.lineno}"
            assert not (
                isinstance(node.type, ast.Name) and node.type.id in {"Exception", "BaseException"} and is_pass_only
            ), f"Silent except-pass at line {node.lineno}"


def test_cns_deploy_zero_legacy_brand_tokens() -> None:
    source = (FRAMEWORK_DIR / "cns_deploy.py").read_text(encoding="utf-8")
    for forbidden in ("epicos.dev", "AGPL-3.0", "eos_deploy", "_eos/", "EOS_"):
        assert forbidden not in source, f"Legacy brand token {forbidden!r} found in cns_deploy.py"


def test_cns_mcp_http_constitutional_symbols_intact() -> None:
    mcp_http = (FRAMEWORK_DIR / "cns_mcp_http.py").read_text(encoding="utf-8")
    assert "def is_loopback_bind_host(" in mcp_http
    assert "def evaluate_mcp_http_auth_gate(" in mcp_http


# ---------------------------------------------------------------------------
# 2. Exhaustive 256-State Pure Finite Gate
# ---------------------------------------------------------------------------


def _oracle_gate(
    namespace_valid: bool,
    single_namespace_confined: bool,
    rbac_namespace_only: bool,
    app_secret_readonly_only: bool,
    zero_in_app_dns_management: bool,
    postgres_tls_valid: bool,
    containers_hardened: bool,
    no_cloud_lockin: bool,
) -> str:
    checks = [
        (namespace_valid, "deny_invalid_namespace"),
        (single_namespace_confined, "deny_multi_namespace_escape"),
        (rbac_namespace_only, "deny_cluster_role_write"),
        (app_secret_readonly_only, "deny_app_secret_write_access"),
        (zero_in_app_dns_management, "deny_in_app_dns_management"),
        (postgres_tls_valid, "deny_external_postgres_without_tls"),
        (containers_hardened, "deny_unhardened_container"),
        (no_cloud_lockin, "deny_cloud_provider_lockin"),
    ]
    for ok, verdict in checks:
        if not ok:
            return verdict
    return "allow_k8s_deploy"


def test_evaluate_k8s_deploy_gate_all_256_states() -> None:
    seen_verdicts: set[str] = set()
    allow_count = 0
    for bits in itertools.product((False, True), repeat=8):
        actual = cns_deploy.evaluate_k8s_deploy_gate(*bits)
        expected = _oracle_gate(*bits)
        assert actual == expected, f"Mismatch for bits={bits}: got {actual}, want {expected}"
        assert actual in cns_deploy.K8S_DEPLOY_GATE_DECISIONS
        seen_verdicts.add(actual)
        if actual == "allow_k8s_deploy":
            allow_count += 1
            assert bits == (True,) * 8
    assert seen_verdicts == set(cns_deploy.K8S_DEPLOY_GATE_DECISIONS)
    assert allow_count == 1


# ---------------------------------------------------------------------------
# 3. Namespace & External Postgres URL Validators
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ns",
    ["swarmcns", "a", "z0", "team-prod-01", "a" + "b" * 61 + "c"],
)
def test_validate_k8s_namespace_accepts_valid(ns: str) -> None:
    ok, err = cns_deploy.validate_k8s_namespace(ns)
    assert ok is True
    assert err == ""


@pytest.mark.parametrize(
    "ns",
    [
        "",
        "SwarmCNS",
        "swarm_cns",
        "-leading",
        "trailing-",
        "a" * 64,
        "swarmcns\n",
        "kube-system",
        "kube-public",
        "kube-node-lease",
        "ns.with.dots",
        "ns with space",
    ],
)
def test_validate_k8s_namespace_rejects_invalid(ns: str) -> None:
    ok, err = cns_deploy.validate_k8s_namespace(ns)
    assert ok is False
    assert err


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://app:s3cr3t@db.example.com:5432/swarmcns?sslmode=require",
        "postgres://app:p@ss!word@db.example.com/swarmcns?sslmode=verify-ca",
        "postgresql://app:secret@[::1]:5432/swarmcns?application_name=cns&SSLMODE=VERIFY-FULL",
        "postgresql://db.internal:5432/swarmcns?sslmode=require",
    ],
)
def test_validate_external_postgres_url_accepts_tls(url: str) -> None:
    ok, err = cns_deploy.validate_external_postgres_url(url)
    assert ok is True
    assert err == ""


@pytest.mark.parametrize(
    "url,secret_marker",
    [
        ("postgresql://app:ULTRA_SECRET_1@db.example.com:5432/swarmcns", "ULTRA_SECRET_1"),
        ("postgresql://app:ULTRA_SECRET_2@db.example.com:5432/swarmcns?sslmode=disable", "ULTRA_SECRET_2"),
        ("postgresql://app:ULTRA_SECRET_3@db.example.com:5432/swarmcns?sslmode=prefer", "ULTRA_SECRET_3"),
        ("postgresql://app:ULTRA_SECRET_4@db.example.com:5432/swarmcns?sslmode=allow", "ULTRA_SECRET_4"),
        (
            "postgresql://app:ULTRA_SECRET_5@db.example.com:5432/swarmcns?sslmode=require&sslmode=disable",
            "ULTRA_SECRET_5",
        ),
        ("mysql://app:ULTRA_SECRET_6@db.example.com:3306/swarmcns?sslmode=require", "ULTRA_SECRET_6"),
        ("postgresql://app:ULTRA_SECRET_7@db.example.com:99999/swarmcns?sslmode=require", "ULTRA_SECRET_7"),
        ("postgresql://app:ULTRA_SECRET_8@db.example.com/swarmcns?sslmode=require\n", "ULTRA_SECRET_8"),
        ("postgresql://app:ULTRA_SECRET_9@db.example.com/swarmcns?%73slmode=disable", "ULTRA_SECRET_9"),
        ("postgresql://app:ULTRA_SECRET_10@db.example.com/swarmcns?%73slmode=require", "ULTRA_SECRET_10"),
        ("postgresql://app:ULTRA_SECRET_11@db.example.com/swarmcns?sslmode=req%75ire", "ULTRA_SECRET_11"),
        ("postgresql://app:ULTRA_SECRET_12@db.example.com/swarmcns?foo;sslmode=require", "ULTRA_SECRET_12"),
        ("postgresql://app:ULTRA_SECRET_13@db.example.com/swarmcns?sslmode=require;disable", "ULTRA_SECRET_13"),
    ],
)
def test_validate_external_postgres_url_rejects_and_never_leaks_password(
    url: str, secret_marker: str
) -> None:
    ok, err = cns_deploy.validate_external_postgres_url(url)
    assert ok is False
    assert secret_marker not in err
    assert secret_marker not in cns_deploy.redact_url_credentials(url)


# ---------------------------------------------------------------------------
# 4. Rendering Values & Manifests + Pure-Stdlib Fallback Round-Trip
# ---------------------------------------------------------------------------


def test_render_k8s_manifests_bundled_passes_audit_and_contains_all_workloads() -> None:
    yaml_text = cns_deploy.render_k8s_manifests(
        "cns-prod",
        postgres_mode="bundled",
        create_namespace=True,
        image_registry="myregistry.azurecr.io/swarmcns",
        image_tag="v2.20.0",
        replicas=2,
    )
    docs = _load_docs(yaml_text)
    kinds_names = {(d.get("kind"), d.get("metadata", {}).get("name")) for d in docs}

    assert ("Namespace", "cns-prod") in kinds_names
    assert ("ServiceAccount", "swarmcns-app") in kinds_names
    assert ("Role", "swarmcns-app-role") in kinds_names
    assert ("RoleBinding", "swarmcns-app-rolebinding") in kinds_names
    assert ("NetworkPolicy", "swarmcns-default-isolation") in kinds_names
    assert ("Deployment", "cns-mcp") in kinds_names
    assert ("Deployment", "campaigns-steward") in kinds_names
    assert ("PersistentVolumeClaim", "enclaves-custodian-data") in kinds_names
    assert ("Deployment", "enclaves-custodian") in kinds_names
    assert ("StatefulSet", "postgres") in kinds_names
    assert ("Service", "postgres") in kinds_names
    assert all(d.get("kind") not in ("ClusterRole", "ClusterRoleBinding") for d in docs)

    audit = cns_deploy.audit_k8s_manifests(
        yaml_text, expected_namespace="cns-prod", postgres_mode="bundled"
    )
    assert audit["ok"] is True
    assert audit["decision"] == "allow_k8s_deploy"
    assert audit["findings"] == []

    # Verify custom image registry, component images, unified ports, CNS_* envs,
    # per-pod isolated Secrets, defaultMode 0o400 (256), probes, PVC, and Postgres UID 70.
    mcp_dep = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp")
    assert mcp_dep["spec"]["replicas"] == 2
    mcp_pod = mcp_dep["spec"]["template"]["spec"]
    mcp_container = mcp_pod["containers"][0]
    assert mcp_container["image"] == "myregistry.azurecr.io/swarmcns/cns-mcp:v2.20.0"
    assert "args" not in mcp_container
    mcp_secret_vol = next(v for v in mcp_pod["volumes"] if v["name"] == "secrets")
    assert mcp_secret_vol["secret"]["secretName"] == "swarmcns-secrets-mcp"
    assert mcp_secret_vol["secret"]["defaultMode"] == 0o400
    mcp_env = {e["name"]: e for e in mcp_container["env"]}
    assert mcp_env["CNS_NAMESPACE"]["value"] == "cns-prod"
    assert mcp_env["CNS_POSTGRES_SSLMODE"]["value"] == "disable"
    assert mcp_env["SWARMCNS_POSTGRES_SSLMODE"]["value"] == "disable"
    assert mcp_env["CNS_MCP_SERVICE_NAME"]["value"] == "cns-mcp"
    assert mcp_env["CNS_MCP_INTERNAL_PORT"]["value"] == "18766"
    assert mcp_env["CNS_MCP_LISTEN_PORT"]["value"] == "8766"
    assert mcp_env["CNS_REPO_ROOT"]["value"] == "/var/lib/swarmcns/repo"
    assert mcp_env["CNS_MCP_TOKENS_SECRET_PATH"]["value"] == "/etc/swarmcns/secrets/mcp_http_tokens.json"
    assert mcp_env["POD_NAMESPACE"]["valueFrom"]["fieldRef"]["fieldPath"] == "metadata.namespace"
    assert mcp_env["DATABASE_URL"]["valueFrom"]["secretKeyRef"]["name"] == "swarmcns-secrets-mcp"
    assert mcp_env["DATABASE_URL"]["valueFrom"]["secretKeyRef"]["key"] == "database_url"
    assert any(m["mountPath"] == "/var/lib/swarmcns/repo/.cns-local" for m in mcp_container["volumeMounts"])

    steward_dep = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "campaigns-steward")
    steward_pod = steward_dep["spec"]["template"]["spec"]
    steward_c = steward_pod["containers"][0]
    assert steward_c["image"] == "myregistry.azurecr.io/swarmcns/campaigns-steward:v2.20.0"
    assert steward_c["ports"][0]["containerPort"] == 8080
    assert steward_c["livenessProbe"]["httpGet"]["path"] == "/healthz"
    assert steward_c["readinessProbe"]["httpGet"]["path"] == "/readyz"
    steward_secret_vol = next(v for v in steward_pod["volumes"] if v["name"] == "secrets")
    assert steward_secret_vol["secret"]["secretName"] == "swarmcns-secrets-campaigns"
    assert steward_secret_vol["secret"]["defaultMode"] == 256
    steward_local_vol = next(v for v in steward_pod["volumes"] if v["name"] == "cns-local-memory")
    assert steward_local_vol["emptyDir"] == {"medium": "Memory", "sizeLimit": "64Mi"}
    assert any(m["mountPath"] == "/app/.cns-local" and m["name"] == "cns-local-memory" for m in steward_c["volumeMounts"])
    steward_env = {e["name"]: e for e in steward_c["env"]}
    assert steward_env["CAMPAIGNS_STEWARD_HOST"]["value"] == "0.0.0.0"
    assert steward_env["CAMPAIGNS_STEWARD_PORT"]["value"] == "8080"
    assert steward_env["CAMPAIGNS_DATABASE_URL"]["valueFrom"]["secretKeyRef"] == {
        "name": "swarmcns-secrets-campaigns",
        "key": "database_url",
        "optional": False,
    }
    assert steward_env["CAMPAIGNS_STEWARD_REQUIRE_PG_TLS"]["value"] == "false"

    custodian_pvc = next(
        d for d in docs if d["kind"] == "PersistentVolumeClaim" and d["metadata"]["name"] == "enclaves-custodian-data"
    )
    assert custodian_pvc["metadata"]["namespace"] == "cns-prod"
    assert custodian_pvc["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert custodian_pvc["spec"]["resources"]["requests"]["storage"] == "1Gi"
    assert "storageClassName" not in custodian_pvc["spec"]

    custodian_dep = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "enclaves-custodian")
    custodian_pod = custodian_dep["spec"]["template"]["spec"]
    custodian_c = custodian_pod["containers"][0]
    assert custodian_c["image"] == "myregistry.azurecr.io/swarmcns/enclaves-custodian:v2.20.0"
    assert custodian_c["ports"][0]["containerPort"] == 8090
    assert custodian_c["livenessProbe"]["httpGet"]["path"] == "/healthz"
    assert custodian_c["readinessProbe"]["httpGet"]["path"] == "/readyz"
    custodian_secret_vol = next(v for v in custodian_pod["volumes"] if v["name"] == "secrets")
    assert custodian_secret_vol["secret"]["secretName"] == "swarmcns-secrets-enclaves"
    assert custodian_secret_vol["secret"]["defaultMode"] == 256
    custodian_data_vol = next(v for v in custodian_pod["volumes"] if v["name"] == "custodian-data")
    assert custodian_data_vol["persistentVolumeClaim"]["claimName"] == "enclaves-custodian-data"
    assert any(m["mountPath"] == "/data" and m["name"] == "custodian-data" for m in custodian_c["volumeMounts"])
    custodian_env = {e["name"]: e for e in custodian_c["env"]}
    assert "DATABASE_URL" not in custodian_env
    assert custodian_env["CNS_ENC_CUSTODIAN_HOST"]["value"] == "0.0.0.0"
    assert custodian_env["CNS_ENC_CUSTODIAN_PORT"]["value"] == "8090"
    assert custodian_env["CNS_ENC_CUSTODIAN_ALLOW_NON_LOOPBACK"]["value"] == "1"
    assert custodian_env["CNS_ENC_CUSTODIAN_STATE"]["value"] == "/data/custodian_state.json"
    assert custodian_env["CNS_ENC_CUSTODIAN_ALLOWED_HOSTS"]["value"] == (
        "enclaves-custodian,enclaves-custodian.cns-prod.svc,enclaves-custodian.cns-prod.svc.cluster.local"
    )
    assert custodian_env["CNS_ENC_CUSTODIAN_ADMIN_TOKEN_FILE"]["value"] == (
        "/etc/swarmcns/secrets/CNS_ENC_CUSTODIAN_ADMIN_TOKEN"
    )

    pg_sts = next(d for d in docs if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "postgres")
    pg_pod_sc = pg_sts["spec"]["template"]["spec"]["securityContext"]
    pg_c_sc = pg_sts["spec"]["template"]["spec"]["containers"][0]["securityContext"]
    assert pg_pod_sc["runAsUser"] == 70
    assert pg_pod_sc["runAsGroup"] == 70
    assert pg_pod_sc["fsGroup"] == 70
    assert pg_c_sc["runAsUser"] == 70
    assert pg_c_sc["runAsGroup"] == 70
    pg_secret_vol = next(v for v in pg_sts["spec"]["template"]["spec"]["volumes"] if v["name"] == "secrets")
    assert pg_secret_vol["secret"]["secretName"] == "swarmcns-secrets-postgres"
    assert pg_secret_vol["secret"]["defaultMode"] == 256
    pg_env = {e["name"]: e for e in pg_sts["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert pg_env["POSTGRES_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] == "swarmcns-secrets-postgres"
    assert pg_env["POSTGRES_PASSWORD"]["valueFrom"]["secretKeyRef"]["key"] == "postgres_password"
    vct_spec = pg_sts["spec"]["volumeClaimTemplates"][0]["spec"]
    assert "storageClassName" not in vct_spec


def _assert_keys_subset(actual: Any, schema: Any, prefix: str = "") -> None:
    if isinstance(actual, dict):
        assert isinstance(schema, dict), f"Schema at {prefix!r} is not a mapping"
        for k, v in actual.items():
            full = f"{prefix}.{k}" if prefix else k
            assert k in schema, f"Key {full!r} emitted by render_k8s_values() is missing from deploy/charts/swarmcns/values.yaml"
            _assert_keys_subset(v, schema[k], full)


def test_render_k8s_values_matches_helm_chart_schema_and_bare_semver() -> None:
    chart_values = cns_deploy._yaml_safe_load_all(
        (REPO_ROOT / "deploy" / "charts" / "swarmcns" / "values.yaml").read_text(encoding="utf-8")
    )[0]
    rendered = cns_deploy.render_k8s_values(
        "schema-ns",
        postgres_mode="external",
        external_postgres_url="postgresql://svc:HIDE_ME@db.internal:5433/appdb?sslmode=verify-full",
        image_registry="myorg.azurecr.io/swarmcns",
        secrets_mode="external-secrets",
        secret_name="custom-secret",
        as_dict=True,
    )
    assert isinstance(rendered, dict)
    _assert_keys_subset(rendered, chart_values)
    assert rendered["cnsMcp"]["image"]["tag"] == cns_version.CNS_VERSION
    assert not rendered["cnsMcp"]["image"]["tag"].startswith("v")
    assert rendered["campaignsSteward"]["image"]["repository"] == "campaigns-steward"
    assert rendered["campaignsSteward"]["service"]["port"] == 8080
    assert rendered["campaignsSteward"]["livenessProbe"] == {"path": "/healthz"}
    assert rendered["campaignsSteward"]["readinessProbe"] == {"path": "/readyz"}
    assert rendered["enclavesCustodian"]["image"]["repository"] == "enclaves-custodian"
    assert rendered["enclavesCustodian"]["service"]["port"] == 8090
    assert rendered["enclavesCustodian"]["livenessProbe"] == {"path": "/healthz"}
    assert rendered["enclavesCustodian"]["readinessProbe"] == {"path": "/readyz"}
    assert rendered["enclavesCustodian"]["persistence"] == {
        "enabled": True,
        "mountPath": "/data",
        "storageClassName": "",
        "size": "1Gi",
    }
    assert rendered["secrets"]["existingSecretName"] == "custom-secret"
    assert rendered["secrets"]["mcpSecretName"] == "custom-secret-mcp"
    assert rendered["secrets"]["campaignsSecretName"] == "custom-secret-campaigns"
    assert rendered["secrets"]["enclavesSecretName"] == "custom-secret-enclaves"
    assert rendered["secrets"]["postgresSecretName"] == "custom-secret-postgres"
    assert rendered["secrets"]["secretDefaultMode"] == 256
    assert rendered["postgres"]["external"]["host"] == "db.internal"
    assert rendered["postgres"]["external"]["port"] == 5433
    assert rendered["postgres"]["external"]["database"] == "appdb"
    assert rendered["postgres"]["external"]["sslMode"] == "verify-full"
    assert "HIDE_ME" not in json.dumps(rendered)

    default_docs = _load_docs(cns_deploy.render_k8s_manifests("tag-ns"))
    mcp_dep = next(d for d in default_docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp")
    assert mcp_dep["spec"]["template"]["spec"]["containers"][0]["image"].endswith(f":{cns_version.CNS_VERSION}")
    assert ":v" not in mcp_dep["spec"]["template"]["spec"]["containers"][0]["image"]


def test_render_k8s_manifests_external_omits_postgres_and_enforces_tls() -> None:
    ext_url = "postgresql://svc:MY_TOP_SECRET@pg.managed.example:5432/swarmcns?sslmode=verify-full"
    values_text = str(
        cns_deploy.render_k8s_values(
            "ext-ns",
            postgres_mode="external",
            external_postgres_url=ext_url,
            secrets_mode="external-secrets",
        )
    )
    assert "MY_TOP_SECRET" not in values_text
    assert "verify-full" in values_text

    yaml_text = cns_deploy.render_k8s_manifests(
        "ext-ns",
        postgres_mode="external",
        external_postgres_url=ext_url,
        secrets_mode="external-secrets",
    )
    assert "MY_TOP_SECRET" not in yaml_text
    docs = _load_docs(yaml_text)
    assert all(not (d.get("kind") == "StatefulSet" and d.get("metadata", {}).get("name") == "postgres") for d in docs)
    steward_dep = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "campaigns-steward")
    steward_env = {e["name"]: e for e in steward_dep["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert steward_env["CAMPAIGNS_STEWARD_REQUIRE_PG_TLS"]["value"] == "true"

    audit = cns_deploy.audit_k8s_manifests(
        yaml_text, expected_namespace="ext-ns", postgres_mode="external"
    )
    assert audit["ok"] is True
    assert audit["decision"] == "allow_k8s_deploy"
    assert audit["findings"] == []

    with pytest.raises(ValueError, match="sslmode"):
        cns_deploy.render_k8s_manifests(
            "ext-ns",
            postgres_mode="external",
            external_postgres_url="postgresql://svc:LEAK_ME_NOT@pg.example:5432/db?sslmode=disable",
        )


def test_fallback_yaml_round_trip_without_pyyaml(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cns_deploy, "_load_yaml_module", lambda: cns_yaml_fallback)
    for mode in ("bundled", "external"):
        rendered = cns_deploy.render_k8s_manifests("fallback-ns", postgres_mode=mode)
        audit = cns_deploy.audit_k8s_manifests(
            rendered, expected_namespace="fallback-ns", postgres_mode=mode
        )
        assert audit["ok"] is True, f"Fallback audit failed for {mode}: {audit['findings']}"
        assert audit["decision"] == "allow_k8s_deploy"


# ---------------------------------------------------------------------------
# 5. Static Manifest Auditor Negative Security Tests
# ---------------------------------------------------------------------------


def _base_docs(namespace: str = "swarmcns", postgres_mode: str = "bundled") -> list[dict[str, Any]]:
    return _load_docs(cns_deploy.render_k8s_manifests(namespace, postgres_mode=postgres_mode))


def test_audit_rejects_cluster_role_and_binding() -> None:
    docs = _base_docs()
    docs.append(
        {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "ClusterRole",
            "metadata": {"name": "evil-cluster-role"},
            "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get"]}],
        }
    )
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res["ok"] is False
    assert res["checks"]["rbac_namespace_only"] is False
    assert res["decision"] in ("deny_multi_namespace_escape", "deny_cluster_role_write")


def test_audit_rejects_rolebinding_to_clusterrole() -> None:
    docs = _base_docs()
    for d in docs:
        if d["kind"] == "RoleBinding":
            d["roleRef"]["kind"] = "ClusterRole"
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res["ok"] is False
    assert res["decision"] == "deny_cluster_role_write"


def test_audit_rejects_secret_write_verbs_and_writable_mount() -> None:
    docs = _base_docs()
    for d in docs:
        if d["kind"] == "Role":
            d["rules"].append({"apiGroups": [""], "resources": ["secrets"], "verbs": ["get", "patch"]})
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res["ok"] is False
    assert res["decision"] == "deny_app_secret_write_access"

    docs2 = _base_docs()
    for d in docs2:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp":
            d["spec"]["template"]["spec"]["containers"][0]["volumeMounts"][0]["readOnly"] = False
    res2 = cns_deploy.audit_k8s_manifests(_dump_docs(docs2), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res2["ok"] is False
    assert res2["decision"] == "deny_app_secret_write_access"

    docs3 = _base_docs()
    for d in docs3:
        if d["kind"] == "ServiceAccount":
            d["automountServiceAccountToken"] = True
    res3 = cns_deploy.audit_k8s_manifests(_dump_docs(docs3), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res3["ok"] is False
    assert res3["decision"] == "deny_app_secret_write_access"


@pytest.mark.parametrize(
    "annotation_key",
    [
        "external-dns.alpha.kubernetes.io/hostname",
        "route53.amazonaws.com/hosted-zone-id",
        "cloudflare.com/dns-proxied",
        "azure-dns.io/zone",
    ],
)
def test_audit_rejects_in_app_dns_management(annotation_key: str) -> None:
    docs = _base_docs()
    for d in docs:
        if d["kind"] == "Service" and d["metadata"]["name"] == "cns-mcp":
            d["metadata"]["annotations"] = {annotation_key: "mcp.example.com"}
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res["ok"] is False
    assert res["decision"] == "deny_in_app_dns_management"


def test_audit_rejects_unencrypted_external_postgres() -> None:
    docs = _base_docs(postgres_mode="external")
    for d in docs:
        if d["kind"] == "ConfigMap":
            d["data"]["SWARMCNS_POSTGRES_SSLMODE"] = "disable"
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="external")
    assert res["ok"] is False
    assert res["decision"] == "deny_external_postgres_without_tls"

    # Missing TLS key entirely also fails closed.
    docs2 = _base_docs(postgres_mode="external")
    for d in docs2:
        if d["kind"] == "ConfigMap":
            d["data"].pop("SWARMCNS_POSTGRES_SSLMODE", None)
            d["data"].pop("CNS_POSTGRES_SSLMODE", None)
        if d["kind"] == "Deployment":
            d["spec"]["template"]["spec"]["containers"][0]["env"] = [
                e
                for e in d["spec"]["template"]["spec"]["containers"][0]["env"]
                if e["name"] not in ("SWARMCNS_POSTGRES_SSLMODE", "CNS_POSTGRES_SSLMODE")
            ]
    res2 = cns_deploy.audit_k8s_manifests(_dump_docs(docs2), expected_namespace="swarmcns", postgres_mode="external")
    assert res2["ok"] is False
    assert res2["decision"] == "deny_external_postgres_without_tls"

    # Base64-encoded Secret.data["database_url"] and ["database-url"] without TLS fail closed.
    for db_key in ("database_url", "database-url"):
        docs3 = _base_docs(postgres_mode="external")
        bad_url = "postgresql://u:SECRET_B64@db.example:5432/swarmcns?sslmode=disable"
        docs3.append(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"name": "ext-db", "namespace": "swarmcns"},
                "data": {db_key: base64.b64encode(bad_url.encode("utf-8")).decode("ascii")},
            }
        )
        res3 = cns_deploy.audit_k8s_manifests(_dump_docs(docs3), expected_namespace="swarmcns", postgres_mode="external")
        assert res3["ok"] is False
        assert res3["decision"] == "deny_external_postgres_without_tls"
        assert "SECRET_B64" not in json.dumps(res3)

    # CNS_POSTGRES_SSLMODE alone satisfies external Postgres TLS check.
    docs4 = _base_docs(postgres_mode="external")
    for d in docs4:
        if d["kind"] == "ConfigMap":
            d["data"].pop("SWARMCNS_POSTGRES_SSLMODE", None)
            d["data"]["CNS_POSTGRES_SSLMODE"] = "verify-full"
        if d["kind"] == "Deployment":
            d["spec"]["template"]["spec"]["containers"][0]["env"] = [
                e for e in d["spec"]["template"]["spec"]["containers"][0]["env"] if e["name"] != "SWARMCNS_POSTGRES_SSLMODE"
            ]
    res4 = cns_deploy.audit_k8s_manifests(_dump_docs(docs4), expected_namespace="swarmcns", postgres_mode="external")
    assert res4["ok"] is True
    assert res4["decision"] == "allow_k8s_deploy"


@pytest.mark.parametrize(
    "mutator",
    [
        lambda c, p: c.__setitem__("privileged", True),
        lambda c, p: c.__setitem__("runAsUser", 0),
        lambda c, p: c.__setitem__("runAsNonRoot", False),
        lambda c, p: c.__setitem__("readOnlyRootFilesystem", False),
        lambda c, p: c.__setitem__("allowPrivilegeEscalation", True),
        lambda c, p: c.__setitem__("capabilities", {"drop": []}),
        lambda c, p: c.__setitem__("capabilities", {"drop": ["ALL"], "add": ["NET_ADMIN"]}),
        lambda c, p: c.__setitem__("seccompProfile", {"type": "Unconfined"}),
        lambda c, p: p.__setitem__("hostNetwork", True),
    ],
)
def test_audit_rejects_unhardened_containers(mutator: Any) -> None:
    docs = _base_docs()
    for d in docs:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp":
            pod_spec = d["spec"]["template"]["spec"]
            c_sc = pod_spec["containers"][0]["securityContext"]
            mutator(c_sc, pod_spec)
            break
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res["ok"] is False
    assert res["decision"] == "deny_unhardened_container"


def test_audit_rejects_multi_namespace_escape() -> None:
    docs = _base_docs()
    for d in docs:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "campaigns-steward":
            d["metadata"]["namespace"] = "other-team"
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res["ok"] is False
    assert res["decision"] == "deny_multi_namespace_escape"

    docs2 = _base_docs()
    for d in docs2:
        if d["kind"] == "NetworkPolicy":
            d["spec"]["egress"].append({"to": [{"namespaceSelector": {}}]})
    res2 = cns_deploy.audit_k8s_manifests(_dump_docs(docs2), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res2["ok"] is False
    assert res2["decision"] == "deny_multi_namespace_escape"


def test_audit_rejects_cloud_provider_lockin() -> None:
    docs = _base_docs(postgres_mode="bundled")
    for d in docs:
        if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "postgres":
            d["spec"]["volumeClaimTemplates"][0]["spec"]["storageClassName"] = "gp3"
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res["ok"] is False
    assert res["decision"] == "deny_cloud_provider_lockin"

    docs2 = _base_docs()
    for d in docs2:
        if d["kind"] == "Service" and d["metadata"]["name"] == "cns-mcp":
            d["metadata"]["annotations"] = {"service.beta.kubernetes.io/aws-load-balancer-type": "nlb"}
    res2 = cns_deploy.audit_k8s_manifests(_dump_docs(docs2), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res2["ok"] is False
    assert res2["decision"] == "deny_cloud_provider_lockin"

    # Ingress.spec.ingressClassName against cloud-locked classes fails closed.
    docs3 = _base_docs()
    docs3.append(
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "Ingress",
            "metadata": {"name": "cns-ing", "namespace": "swarmcns"},
            "spec": {"ingressClassName": "alb"},
        }
    )
    res3 = cns_deploy.audit_k8s_manifests(_dump_docs(docs3), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res3["ok"] is False
    assert res3["decision"] == "deny_cloud_provider_lockin"


def test_audit_hardening_hostpath_cronjob_dns_egress_and_rbac_edge_cases() -> None:
    # hostPath volume fails containers_hardened.
    docs_hp = _base_docs()
    for d in docs_hp:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp":
            d["spec"]["template"]["spec"]["volumes"].append({"name": "host", "hostPath": {"path": "/etc"}})
    res_hp = cns_deploy.audit_k8s_manifests(_dump_docs(docs_hp), expected_namespace="swarmcns")
    assert res_hp["ok"] is False
    assert res_hp["decision"] == "deny_unhardened_container"

    # CronJob nested jobTemplate annotations caught for DNS management.
    docs_cj = _base_docs()
    docs_cj.append(
        {
            "apiVersion": "batch/v1",
            "kind": "CronJob",
            "metadata": {"name": "dns-job", "namespace": "swarmcns"},
            "spec": {
                "jobTemplate": {
                    "metadata": {"annotations": {"external-dns.alpha.kubernetes.io/hostname": "bad.example"}},
                    "spec": {"template": {"metadata": {}, "spec": {"automountServiceAccountToken": False, "containers": []}}},
                }
            },
        }
    )
    res_cj = cns_deploy.audit_k8s_manifests(_dump_docs(docs_cj), expected_namespace="swarmcns")
    assert res_cj["ok"] is False
    assert res_cj["decision"] == "deny_in_app_dns_management"

    # Explicit kube-dns/CoreDNS UDP/TCP port-53 egress is allowed in NetworkPolicy.
    docs_dns = _base_docs()
    for d in docs_dns:
        if d["kind"] == "NetworkPolicy":
            d["spec"]["egress"].append(
                {
                    "to": [
                        {
                            "namespaceSelector": {},
                            "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
                        }
                    ],
                    "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
                }
            )
    res_dns = cns_deploy.audit_k8s_manifests(_dump_docs(docs_dns), expected_namespace="swarmcns")
    assert res_dns["ok"] is True
    assert res_dns["decision"] == "allow_k8s_deploy"

    # Absent automountServiceAccountToken (not explicitly false) fails closed.
    docs_am = _base_docs()
    for d in docs_am:
        if d["kind"] == "ServiceAccount":
            d.pop("automountServiceAccountToken", None)
    res_am = cns_deploy.audit_k8s_manifests(_dump_docs(docs_am), expected_namespace="swarmcns")
    assert res_am["ok"] is False
    assert res_am["decision"] == "deny_app_secret_write_access"

    # Secret subresource write verbs fail closed.
    docs_sub = _base_docs()
    for d in docs_sub:
        if d["kind"] == "Role":
            d["rules"].append({"apiGroups": [""], "resources": ["secrets/status"], "verbs": ["patch"]})
    res_sub = cns_deploy.audit_k8s_manifests(_dump_docs(docs_sub), expected_namespace="swarmcns")
    assert res_sub["ok"] is False
    assert res_sub["decision"] == "deny_app_secret_write_access"

    # Case-insensitive roleRef.kind == "clusterrole" fails closed.
    docs_cr = _base_docs()
    for d in docs_cr:
        if d["kind"] == "RoleBinding":
            d["roleRef"]["kind"] = "clusterrole"
    res_cr = cns_deploy.audit_k8s_manifests(_dump_docs(docs_cr), expected_namespace="swarmcns")
    assert res_cr["ok"] is False
    assert res_cr["decision"] == "deny_cluster_role_write"


def test_audit_empty_and_invalid_namespace_precedence() -> None:
    res_empty = cns_deploy.audit_k8s_manifests("   \n# comment only\n", expected_namespace="swarmcns")
    assert res_empty["ok"] is False
    assert res_empty["decision"] == "deny_multi_namespace_escape"

    res_ns = cns_deploy.audit_k8s_manifests("", expected_namespace="kube-system")
    assert res_ns["ok"] is False
    assert res_ns["decision"] == "deny_invalid_namespace"


# ---------------------------------------------------------------------------
# 6. Out-of-Band Secret Bootstrap (init_k8s_secrets)
# ---------------------------------------------------------------------------


def test_init_k8s_secrets_k8s_secret_mode_permissions_idempotency_and_rotation(tmp_path: Path) -> None:
    first = cns_deploy.init_k8s_secrets(
        tmp_path,
        namespace="alpha",
        mode="k8s-secret",
        allowed_scopes=["public", "repo_private"],
    )
    assert first["ok"] is True
    assert first["created"] is True
    assert first["rotated"] is False
    assert first["bootstrap_epoch"] == 1
    assert first["bearer_token"] and first["bearer_token"].startswith("cns_mcp_")

    secret_file = Path(first["output_path"])
    assert secret_file.exists()
    assert ".cns-local" in secret_file.parts
    if os.name != "nt":
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600

    raw_yaml = secret_file.read_text(encoding="utf-8")
    # Plaintext bearer token MUST NEVER be persisted to disk.
    assert first["bearer_token"] not in raw_yaml
    parsed_docs = _load_docs(raw_yaml)
    assert len(parsed_docs) == 4
    by_name = {d["metadata"]["name"]: d for d in parsed_docs}
    assert set(by_name.keys()) == {
        "swarmcns-secrets-mcp",
        "swarmcns-secrets-campaigns",
        "swarmcns-secrets-enclaves",
        "swarmcns-secrets-postgres",
    }
    for doc in parsed_docs:
        assert doc["kind"] == "Secret"
        assert doc["metadata"]["namespace"] == "alpha"

    mcp_sec = by_name["swarmcns-secrets-mcp"]
    assert set(mcp_sec["stringData"].keys()) == {
        "mcp_http_tokens.json",
        "database_url",
        "signing_key",
        "session_signing_key",
    }
    assert mcp_sec["stringData"]["database_url"].endswith("?sslmode=disable")

    campaigns_sec = by_name["swarmcns-secrets-campaigns"]
    assert set(campaigns_sec["stringData"].keys()) == {
        "database_url",
        "signing_key",
        "session_signing_key",
    }
    assert campaigns_sec["stringData"]["database_url"].endswith("?sslmode=disable")

    enclaves_sec = by_name["swarmcns-secrets-enclaves"]
    assert set(enclaves_sec["stringData"].keys()) == {
        "CNS_ENC_CUSTODIAN_ADMIN_TOKEN",
        "signing_key",
    }
    assert enclaves_sec["stringData"]["CNS_ENC_CUSTODIAN_ADMIN_TOKEN"]

    postgres_sec = by_name["swarmcns-secrets-postgres"]
    assert set(postgres_sec["stringData"].keys()) == {
        "postgres_user",
        "postgres_password",
    }

    tokens_obj = json.loads(mcp_sec["stringData"]["mcp_http_tokens.json"])
    rec = tokens_obj["tokens"]["k8s-default"]
    assert rec["profile"] == "readonly"
    assert cns_mcp_http.profile_leq(rec["profile"], "readonly") is True
    expected_sha = hashlib.sha256(first["bearer_token"].encode("utf-8")).hexdigest()
    assert rec["token_sha256"] == expected_sha
    assert rec["fingerprint"] == expected_sha[:12]
    assert rec["allowed_scopes"] == ["public", "repo_private"]
    # StoreRegistry anchored at repo_root, NOT nested inside secret output directory.
    assert not (secret_file.parent / ".cns-local").exists()

    # Second call without rotate=True MUST NOT overwrite existing secrets.
    second = cns_deploy.init_k8s_secrets(tmp_path, namespace="alpha", mode="k8s-secret")
    assert second["created"] is False
    assert second["rotated"] is False
    assert second["bearer_token"] is None
    assert second["bootstrap_epoch"] == 1
    assert secret_file.read_text(encoding="utf-8") == raw_yaml

    # Rotation increments monotonic bootstrap_epoch and generates new credentials.
    third = cns_deploy.init_k8s_secrets(tmp_path, namespace="alpha", mode="k8s-secret", rotate=True)
    assert third["created"] is False
    assert third["rotated"] is True
    assert third["bootstrap_epoch"] == 2
    assert third["bearer_token"] != first["bearer_token"]
    assert third["token_fingerprint"] != first["token_fingerprint"]
    assert third["bearer_token"] not in secret_file.read_text(encoding="utf-8")


def test_init_k8s_secrets_external_secrets_mode_zero_raw_secrets(tmp_path: Path) -> None:
    res = cns_deploy.init_k8s_secrets(tmp_path, namespace="beta", mode="external-secrets")
    assert res["ok"] is True
    assert res["created"] is True
    assert res["bearer_token"] is None
    assert res["bootstrap_epoch"] == 1
    content = Path(res["output_path"]).read_text(encoding="utf-8")
    parsed_docs = _load_docs(content)
    assert len(parsed_docs) == 4
    assert "cns_mcp_" not in content
    by_name = {d["metadata"]["name"]: d for d in parsed_docs}
    assert set(by_name.keys()) == {
        "swarmcns-secrets-mcp",
        "swarmcns-secrets-campaigns",
        "swarmcns-secrets-enclaves",
        "swarmcns-secrets-postgres",
    }
    for doc in parsed_docs:
        assert doc["kind"] == "ExternalSecret"
        assert "stringData" not in doc

    assert [e["secretKey"] for e in by_name["swarmcns-secrets-mcp"]["spec"]["data"]] == [
        "mcp_http_tokens.json",
        "database_url",
        "signing_key",
        "session_signing_key",
    ]
    assert [e["secretKey"] for e in by_name["swarmcns-secrets-campaigns"]["spec"]["data"]] == [
        "database_url",
        "signing_key",
        "session_signing_key",
    ]
    assert [e["secretKey"] for e in by_name["swarmcns-secrets-enclaves"]["spec"]["data"]] == [
        "CNS_ENC_CUSTODIAN_ADMIN_TOKEN",
        "signing_key",
    ]
    assert [e["secretKey"] for e in by_name["swarmcns-secrets-postgres"]["spec"]["data"]] == [
        "postgres_user",
        "postgres_password",
    ]


def test_init_k8s_secrets_rejects_relative_symlink_before_resolve(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("symlink test requires POSIX")
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    link = repo / "escape_link"
    link.symlink_to(outside)
    with pytest.raises(PermissionError, match="symlink"):
        cns_deploy.init_k8s_secrets(
            repo,
            namespace="sym-ns",
            mode="k8s-secret",
            output_path="escape_link/secrets.yaml",
        )


def test_epic_deploy_freeze_guard_and_repo_alias(tmp_path: Path) -> None:
    parser = epic.build_parser(_argv=["deploy", "init-secrets", "--repo", str(tmp_path)])
    args_init = parser.parse_args(["deploy", "init-secrets", "--repo", str(tmp_path)])
    assert epic._is_cli_command_mutating(args_init) is True

    args_k8s_out = parser.parse_args(["deploy", "k8s", "-o", str(tmp_path / "m.yaml")])
    assert epic._is_cli_command_mutating(args_k8s_out) is True

    args_k8s_ro = parser.parse_args(["deploy", "k8s", "--namespace", "ro-ns"])
    assert epic._is_cli_command_mutating(args_k8s_ro) is False

    rc = cns_deploy.main_deploy(
        ["init-secrets", "--repo", str(tmp_path), "--namespace", "alias-ns", "--mode", "external-secrets", "--json"]
    )
    assert rc == 0


def test_init_k8s_secrets_refuses_tracked_and_unignored_git_paths(tmp_path: Path) -> None:
    repo = tmp_path / "gitrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n", encoding="utf-8")
    tracked = repo / "tracked-secret.yaml"
    tracked.write_text("placeholder: true\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", ".gitignore", "tracked-secret.yaml"], check=True)

    # Tracked file refused.
    with pytest.raises(PermissionError, match="tracked Git path"):
        cns_deploy.init_k8s_secrets(repo, mode="k8s-secret", output_path=tracked)

    # Unignored path inside Git repo refused for raw secrets.
    with pytest.raises(PermissionError, match="non-ignored Git path"):
        cns_deploy.init_k8s_secrets(repo, mode="k8s-secret", output_path=repo / "unignored.yaml")

    # Ignored .cns-local path allowed.
    ok_res = cns_deploy.init_k8s_secrets(repo, namespace="safe", mode="k8s-secret")
    assert ok_res["ok"] is True
    assert ok_res["created"] is True


def test_init_k8s_secrets_concurrent_threads_and_lock_timeout(tmp_path: Path) -> None:
    def _run_once(_i: int) -> dict[str, Any]:
        return cns_deploy.init_k8s_secrets(tmp_path, namespace="conc", mode="k8s-secret")

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_run_once, range(6)))

    created_count = sum(1 for r in results if r["created"])
    assert created_count == 1
    assert all(r["bootstrap_epoch"] == 1 for r in results)

    # Verify lock timeout fails loudly when lock is externally held on POSIX.
    if os.name != "nt":
        import fcntl

        lock_target = tmp_path / "held" / "secrets.yaml"
        lock_file = lock_target.parent / ".secrets.yaml.lock"
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with pytest.raises(TimeoutError):
                cns_deploy.init_k8s_secrets(
                    tmp_path / "held",
                    mode="k8s-secret",
                    output_path=lock_target,
                    lock_timeout_seconds=0.15,
                )
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


def test_init_k8s_secrets_rejects_cloud_worker_local_private(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="local_private"):
        cns_deploy.init_k8s_secrets(
            tmp_path,
            mode="k8s-secret",
            token_profile="cloud_worker",
            allowed_scopes=["public", "local_private"],
        )


def test_r1_p1_2_cloud_worker_token_authenticates_e2e_via_mcp_http(tmp_path: Path) -> None:
    repo = tmp_path / "cw_repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True, capture_output=True)
    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")
    (repo / "cns").mkdir(exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", ".gitignore", "cns/cns_repo_config.yaml"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    # Default cloud_worker settings use DEFAULT_REPO_ROOT_MOUNT and 14400s TTL.
    default_res = cns_deploy.init_k8s_secrets(
        repo,
        namespace="cw-default",
        mode="k8s-secret",
        token_profile="cloud_worker",
        allowed_scopes=["public"],
    )
    assert default_res["ttl_seconds"] == 14400
    assert default_res["expires_at"]
    assert default_res["repo_root_sha256"] == hashlib.sha256(
        str(Path(cns_deploy.DEFAULT_REPO_ROOT_MOUNT).expanduser().resolve()).encode("utf-8")
    ).hexdigest()
    assert default_res["bind_epic"] is None
    assert default_res["bind_card"] is None

    # Invalid TTLs are rejected cleanly.
    for bad_ttl in (59, 86401, True):
        with pytest.raises(ValueError, match="token_ttl"):
            cns_deploy.init_k8s_secrets(
                repo,
                namespace="cw-bad",
                mode="k8s-secret",
                token_profile="cloud_worker",
                token_ttl=bad_ttl,  # type: ignore[arg-type]
            )

    # Mint via CLI args bound to `repo` and verify live HTTP 200 auth via cns_mcp_http.
    res = cns_deploy.init_k8s_secrets(
        repo,
        namespace="cw-e2e",
        mode="k8s-secret",
        token_profile="cloud_worker",
        allowed_scopes=["public"],
        token_ttl=3600,
        in_cluster_repo_root=str(repo),
    )
    parsed = _load_docs(Path(res["output_path"]).read_text(encoding="utf-8"))[0]
    tokens_json = parsed["stringData"]["mcp_http_tokens.json"]
    tokens_obj = json.loads(tokens_json)
    rec = tokens_obj["tokens"]["k8s-default"]
    assert rec["profile"] == "cloud_worker"
    assert rec["ttl_seconds"] == 3600
    assert rec["expires_at"].endswith("Z")
    assert rec["repo_root_sha256"] == cns_mcp_http._repo_root_sha256(repo)
    assert rec["bind_epic"] is None
    assert rec["bind_card"] is None
    assert "local_private" not in rec["allowed_scopes"]

    # Place the minted mcp_http_tokens.json at the repo's 0o600 MCP HTTP token store.
    tok_store = repo / ".cns-local" / "mcp_http_tokens.json"
    tok_store.parent.mkdir(parents=True, exist_ok=True)
    tok_store.write_text(tokens_json, encoding="utf-8")
    if os.name != "nt":
        os.chmod(tok_store, 0o600)

    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "k8s-cw-test", "version": "1.0.0"},
            },
        }
    ).encode("utf-8")
    resp = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {res['bearer_token']}",
        body_bytes=payload,
        profile="cloud_worker",
        audit=False,
    )
    assert resp["status_code"] == 200, f"Unexpected HTTP response: {resp}"
    assert "result" in resp["body"]


@pytest.mark.parametrize("bad_store_kind", ["ClusterSecretStore", "clustersecretstore", "", "CustomStore"])
def test_r1_p1_3_audit_rejects_external_secret_non_secretstore_ref(bad_store_kind: str) -> None:
    docs = _base_docs(namespace="swarmcns", postgres_mode="bundled")
    docs.append(
        {
            "apiVersion": "external-secrets.io/v1beta1",
            "kind": "ExternalSecret",
            "metadata": {"name": "es-escape", "namespace": "swarmcns"},
            "spec": {
                "secretStoreRef": {
                    "name": "global-store",
                    "kind": bad_store_kind,
                },
                "target": {"name": "swarmcns-secrets"},
            },
        }
    )
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res["ok"] is False
    assert res["checks"]["single_namespace_confined"] is False
    assert any(
        f["check"] == "single_namespace_confined" and "secretStoreRef.kind" in f["message"]
        for f in res["findings"]
    )


def test_r1_p1_3_audit_accepts_external_secret_namespace_secretstore_ref() -> None:
    docs = _base_docs(namespace="swarmcns", postgres_mode="bundled")
    docs.append(
        {
            "apiVersion": "external-secrets.io/v1beta1",
            "kind": "ExternalSecret",
            "metadata": {"name": "es-ok", "namespace": "swarmcns"},
            "spec": {
                "secretStoreRef": {
                    "name": "ns-store",
                    "kind": "SecretStore",
                },
                "target": {"name": "swarmcns-secrets"},
            },
        }
    )
    res = cns_deploy.audit_k8s_manifests(_dump_docs(docs), expected_namespace="swarmcns", postgres_mode="bundled")
    assert res["ok"] is True
    assert res["decision"] == "allow_k8s_deploy"


def test_r1_p2_1_main_deploy_init_secrets_prints_one_time_bearer_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = cns_deploy.main_deploy(
        [
            "init-secrets",
            "--repo-root",
            str(tmp_path),
            "--namespace",
            "plain-ns",
            "--mode",
            "k8s-secret",
            "--token-profile",
            "cloud_worker",
            "--token-ttl",
            "7200",
            "--in-cluster-repo-root",
            "/var/lib/swarmcns/repo",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "cns_mcp_" in out
    assert "shown once" in out.lower()
    assert "save now" in out.lower()

    # Re-running without --rotate does not print or regenerate the token.
    rc2 = cns_deploy.main_deploy(
        [
            "init-secrets",
            "--repo-root",
            str(tmp_path),
            "--namespace",
            "plain-ns",
            "--mode",
            "k8s-secret",
        ]
    )
    assert rc2 == 0
    out2 = capsys.readouterr().out
    assert "cns_mcp_" not in out2
    assert "Kept existing" in out2


# ---------------------------------------------------------------------------
# 7. CLI Helper (main_deploy)
# ---------------------------------------------------------------------------


def test_main_deploy_cli_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out_yaml = tmp_path / "manifests.yaml"
    rc = cns_deploy.main_deploy(
        ["k8s", "--namespace", "cli-ns", "--audit", "--output", str(out_yaml), "--json"]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["audit"]["decision"] == "allow_k8s_deploy"

    rc_val = cns_deploy.main_deploy(
        ["validate", "-f", str(out_yaml), "--namespace", "cli-ns", "--json"]
    )
    assert rc_val == 0
    val_payload = json.loads(capsys.readouterr().out)
    assert val_payload["ok"] is True

    # Hostile manifest fails validate with exit code 1.
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text(
        out_yaml.read_text(encoding="utf-8").replace("readOnlyRootFilesystem: true", "readOnlyRootFilesystem: false"),
        encoding="utf-8",
    )
    rc_bad = cns_deploy.main_deploy(["validate", "-f", str(bad_yaml), "--namespace", "cli-ns", "--json"])
    assert rc_bad == 1
    bad_payload = json.loads(capsys.readouterr().out)
    assert bad_payload["decision"] == "deny_unhardened_container"

    rc_sec = cns_deploy.main_deploy(
        ["init-secrets", "--repo-root", str(tmp_path), "--namespace", "cli-ns", "--mode", "external-secrets", "--json"]
    )
    assert rc_sec == 0
    sec_payload = json.loads(capsys.readouterr().out)
    assert sec_payload["ok"] is True
    assert sec_payload["mode"] == "external-secrets"

    rc_vals = cns_deploy.main_deploy(
        ["k8s", "--namespace", "cli-ns", "--format", "values", "--postgres-mode", "external", "--postgres-sslmode", "verify-full"]
    )
    assert rc_vals == 0
    assert "verify-full" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# 8. Seeded Property/Fuzz Test
# ---------------------------------------------------------------------------


def test_seeded_fuzz_audit_matches_gate_and_never_crashes() -> None:
    rng = random.Random(20261231)
    for _ in range(200):
        pg_mode = rng.choice(["bundled", "external"])
        ns = rng.choice(["swarmcns", "team-a", "kube-system"])
        base_ns = ns if ns != "kube-system" else "swarmcns"
        docs = copy.deepcopy(_base_docs(namespace=base_ns, postgres_mode=pg_mode))

        if rng.random() < 0.25:
            docs.append(
                {
                    "apiVersion": "rbac.authorization.k8s.io/v1",
                    "kind": "ClusterRole",
                    "metadata": {"name": "fuzz-cr"},
                    "rules": [],
                }
            )
        if rng.random() < 0.25:
            for d in docs:
                if d["kind"] == "Role":
                    d["rules"].append({"apiGroups": [""], "resources": ["secrets"], "verbs": ["create"]})
        if rng.random() < 0.25:
            for d in docs:
                if d["kind"] == "Service":
                    d["metadata"].setdefault("annotations", {})["external-dns.alpha.kubernetes.io/hostname"] = "x.example"
                    break
        if rng.random() < 0.25:
            for d in docs:
                if d["kind"] == "ConfigMap":
                    d["data"]["SWARMCNS_POSTGRES_SSLMODE"] = rng.choice(["disable", "allow", "require"])
        if rng.random() < 0.25:
            for d in docs:
                if d["kind"] == "Deployment":
                    d["spec"]["template"]["spec"]["containers"][0]["securityContext"]["privileged"] = True
                    break
        if rng.random() < 0.25:
            for d in docs:
                if d["kind"] == "Deployment":
                    d["metadata"]["namespace"] = "escape-ns"
                    break
        if rng.random() < 0.25 and pg_mode == "bundled":
            for d in docs:
                if d["kind"] == "StatefulSet":
                    d["spec"]["volumeClaimTemplates"][0]["spec"]["storageClassName"] = "gp3"

        result = cns_deploy.audit_k8s_manifests(
            _dump_docs(docs),
            expected_namespace=ns,
            postgres_mode=pg_mode,
        )
        expected_decision = cns_deploy.evaluate_k8s_deploy_gate(**result["checks"])
        assert result["decision"] == expected_decision
        assert result["ok"] == (expected_decision == "allow_k8s_deploy")
        assert isinstance(result["findings"], list)


# ---------------------------------------------------------------------------
# 9. S2-07 / INB-20270101-008 4-Container Seam Parity Regressions
# ---------------------------------------------------------------------------


def test_per_component_image_tags_and_fallbacks(capsys: pytest.CaptureFixture[str]) -> None:
    vals = cns_deploy.render_k8s_values(
        "tags-ns",
        image_tag="2.30.0",
        mcp_image_tag="2.31.1",
        steward_image_tag="2.32.2",
        custodian_image_tag="2.33.3",
        storage_class="local-path",
        as_dict=True,
    )
    assert isinstance(vals, dict)
    assert vals["cnsMcp"]["image"]["tag"] == "2.31.1"
    assert vals["campaignsSteward"]["image"]["tag"] == "2.32.2"
    assert vals["enclavesCustodian"]["image"]["tag"] == "2.33.3"
    assert vals["enclavesCustodian"]["persistence"]["storageClassName"] == "local-path"

    # Partial override falls back to image_tag, then _get_cns_version().
    vals_partial = cns_deploy.render_k8s_values(
        "tags-ns",
        image_tag="2.30.0",
        custodian_image_tag="2.33.9",
        as_dict=True,
    )
    assert isinstance(vals_partial, dict)
    assert vals_partial["cnsMcp"]["image"]["tag"] == "2.30.0"
    assert vals_partial["campaignsSteward"]["image"]["tag"] == "2.30.0"
    assert vals_partial["enclavesCustodian"]["image"]["tag"] == "2.33.9"

    rendered = cns_deploy.render_k8s_manifests(
        "tags-ns",
        image_tag="2.30.0",
        mcp_image_tag="2.31.1",
        custodian_image_tag="2.33.3",
        storage_class="local-path",
    )
    docs = _load_docs(rendered)
    images = {
        d["metadata"]["name"]: d["spec"]["template"]["spec"]["containers"][0]["image"]
        for d in docs
        if d["kind"] == "Deployment"
    }
    assert images["cns-mcp"].endswith(":2.31.1")
    assert images["campaigns-steward"].endswith(":2.30.0")
    assert images["enclaves-custodian"].endswith(":2.33.3")
    pvc = next(d for d in docs if d["kind"] == "PersistentVolumeClaim" and d["metadata"]["name"] == "enclaves-custodian-data")
    assert pvc["spec"]["storageClassName"] == "local-path"

    # CLI flags on `cns deploy k8s`
    rc = cns_deploy.main_deploy(
        [
            "k8s",
            "--namespace",
            "tags-cli",
            "--format",
            "values",
            "--image-tag",
            "2.40.0",
            "--mcp-image-tag",
            "2.41.0",
            "--steward-image-tag",
            "2.42.0",
            "--custodian-image-tag",
            "2.43.0",
        ]
    )
    assert rc == 0
    cli_vals = _load_docs(capsys.readouterr().out)[0]
    assert cli_vals["cnsMcp"]["image"]["tag"] == "2.41.0"
    assert cli_vals["campaignsSteward"]["image"]["tag"] == "2.42.0"
    assert cli_vals["enclavesCustodian"]["image"]["tag"] == "2.43.0"


def test_bundled_sslmode_defaults_disable_and_external_defaults_require(
    capsys: pytest.CaptureFixture[str],
) -> None:
    vals_bundled = cns_deploy.render_k8s_values("pg-ns", postgres_mode="bundled", as_dict=True)
    assert isinstance(vals_bundled, dict)
    assert vals_bundled["postgres"]["external"]["sslMode"] == "disable"

    vals_ext = cns_deploy.render_k8s_values("pg-ns", postgres_mode="external", as_dict=True)
    assert isinstance(vals_ext, dict)
    assert vals_ext["postgres"]["external"]["sslMode"] == "require"

    with pytest.raises(ValueError, match="postgres_sslmode"):
        cns_deploy.render_k8s_values("pg-ns", postgres_mode="external", postgres_sslmode="disable")

    bundled_docs = _load_docs(cns_deploy.render_k8s_manifests("pg-ns", postgres_mode="bundled"))
    cm = next(d for d in bundled_docs if d["kind"] == "ConfigMap")
    assert cm["data"]["CNS_POSTGRES_SSLMODE"] == "disable"
    assert cm["data"]["SWARMCNS_POSTGRES_SSLMODE"] == "disable"

    # Bundled audit allows sslmode=disable in DATABASE_URL env var.
    for d in bundled_docs:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp":
            d["spec"]["template"]["spec"]["containers"][0]["env"].append(
                {
                    "name": "SWARMCNS_DATABASE_URL",
                    "value": "postgresql://swarmcns:pw@postgres.pg-ns.svc.cluster.local:5432/swarmcns?sslmode=disable",
                }
            )
    bundled_audit = cns_deploy.audit_k8s_manifests(
        _dump_docs(bundled_docs), expected_namespace="pg-ns", postgres_mode="bundled"
    )
    assert bundled_audit["ok"] is True

    # External audit stays fail-closed for sslmode=disable in CAMPAIGNS_DATABASE_URL.
    ext_docs = _load_docs(cns_deploy.render_k8s_manifests("pg-ns", postgres_mode="external"))
    for d in ext_docs:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "campaigns-steward":
            d["spec"]["template"]["spec"]["containers"][0]["env"].append(
                {
                    "name": "CAMPAIGNS_DATABASE_URL",
                    "value": "postgresql://swarmcns:pw@pg.external:5432/swarmcns?sslmode=disable",
                }
            )
    ext_audit = cns_deploy.audit_k8s_manifests(
        _dump_docs(ext_docs), expected_namespace="pg-ns", postgres_mode="external"
    )
    assert ext_audit["ok"] is False
    assert ext_audit["decision"] == "deny_external_postgres_without_tls"

    # CLI --postgres-sslmode default is None so bundled emits disable.
    rc = cns_deploy.main_deploy(["k8s", "--namespace", "pg-ns", "--format", "values"])
    assert rc == 0
    cli_vals = _load_docs(capsys.readouterr().out)[0]
    assert cli_vals["postgres"]["external"]["sslMode"] == "disable"


def test_audit_rejects_shared_secrets_isolated_llm_keys_and_loose_default_mode() -> None:
    # (a) enclaves-custodian sharing Secret with cns-mcp fails app_secret_readonly_only.
    docs_shared = _base_docs()
    for d in docs_shared:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "enclaves-custodian":
            for v in d["spec"]["template"]["spec"]["volumes"]:
                if v["name"] == "secrets":
                    v["secret"]["secretName"] = "swarmcns-secrets-mcp"
    res_shared = cns_deploy.audit_k8s_manifests(_dump_docs(docs_shared), expected_namespace="swarmcns")
    assert res_shared["ok"] is False
    assert res_shared["checks"]["app_secret_readonly_only"] is False
    assert res_shared["decision"] == "deny_app_secret_write_access"

    # (a2) postgres sharing Secret via secretKeyRef with campaigns-steward fails.
    docs_pg_shared = _base_docs()
    for d in docs_pg_shared:
        if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "postgres":
            for e in d["spec"]["template"]["spec"]["containers"][0]["env"]:
                if e["name"] == "POSTGRES_PASSWORD":
                    e["valueFrom"]["secretKeyRef"]["name"] = "swarmcns-secrets-campaigns"
    res_pg_shared = cns_deploy.audit_k8s_manifests(_dump_docs(docs_pg_shared), expected_namespace="swarmcns")
    assert res_pg_shared["ok"] is False
    assert res_pg_shared["checks"]["app_secret_readonly_only"] is False

    # (b) Secret and ExternalSecret for enclaves-custodian/postgres with LLM keys fail.
    for comp, sec_name, bad_key in (
        ("enclaves-custodian", "swarmcns-secrets-enclaves", "GEMINI_API_KEY"),
        ("enclaves-custodian", "swarmcns-secrets-enclaves", "OPENAI_API_KEY"),
        ("enclaves-custodian", "swarmcns-secrets-enclaves", "ANTHROPIC_API_KEY"),
        ("postgres", "swarmcns-secrets-postgres", "CAMPAIGNS_LLM_API_KEY"),
        ("postgres", "swarmcns-secrets-postgres", "CUSTOM_API_KEY"),
        ("enclaves-custodian", "swarmcns-secrets-enclaves", "PROVIDER_LLM_API_KEY"),
    ):
        docs_llm = _base_docs()
        docs_llm.append(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {
                    "name": sec_name,
                    "namespace": "swarmcns",
                    "labels": {"app.kubernetes.io/component": comp},
                },
                "stringData": {bad_key: "SHOULD_NOT_ECHO_VALUE"},
            }
        )
        res_llm = cns_deploy.audit_k8s_manifests(_dump_docs(docs_llm), expected_namespace="swarmcns")
        assert res_llm["ok"] is False, f"Expected failure for {comp}/{bad_key}"
        assert res_llm["checks"]["app_secret_readonly_only"] is False
        assert "SHOULD_NOT_ECHO_VALUE" not in json.dumps(res_llm)

    docs_es_llm = _base_docs()
    docs_es_llm.append(
        {
            "apiVersion": "external-secrets.io/v1beta1",
            "kind": "ExternalSecret",
            "metadata": {
                "name": "swarmcns-secrets-enclaves",
                "namespace": "swarmcns",
                "labels": {"app.kubernetes.io/component": "enclaves-custodian"},
            },
            "spec": {
                "secretStoreRef": {"name": "ns-store", "kind": "SecretStore"},
                "data": [{"secretKey": "GEMINI_API_KEY", "remoteRef": {"key": "k"}}],
            },
        }
    )
    res_es_llm = cns_deploy.audit_k8s_manifests(_dump_docs(docs_es_llm), expected_namespace="swarmcns")
    assert res_es_llm["ok"] is False
    assert res_es_llm["checks"]["app_secret_readonly_only"] is False

    # (c) Secret volume defaultMode > 0o400 (256) fails app_secret_readonly_only.
    for bad_mode in (0o440, 0o644):
        docs_dm = _base_docs()
        for d in docs_dm:
            if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp":
                for v in d["spec"]["template"]["spec"]["volumes"]:
                    if v["name"] == "secrets":
                        v["secret"]["defaultMode"] = bad_mode
        res_dm = cns_deploy.audit_k8s_manifests(_dump_docs(docs_dm), expected_namespace="swarmcns")
        assert res_dm["ok"] is False
        assert res_dm["checks"]["app_secret_readonly_only"] is False
        assert res_dm["decision"] == "deny_app_secret_write_access"

    # Projected Secret volume defaultMode > 0o400 also fails.
    docs_proj = _base_docs()
    for d in docs_proj:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "campaigns-steward":
            d["spec"]["template"]["spec"]["volumes"].append(
                {
                    "name": "proj-sec",
                    "projected": {
                        "defaultMode": 0o440,
                        "sources": [{"secret": {"name": "swarmcns-secrets-campaigns"}}],
                    },
                }
            )
    res_proj = cns_deploy.audit_k8s_manifests(_dump_docs(docs_proj), expected_namespace="swarmcns")
    assert res_proj["ok"] is False
    assert res_proj["checks"]["app_secret_readonly_only"] is False


def test_verifier_p1_regressions_default_mode_items_externalsecret_and_helm_pg_alias() -> None:
    import shutil

    # P1-2a: Omitted defaultMode on Secret volume fails closed (K8s default is 0644).
    docs_omit = _base_docs()
    for d in docs_omit:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp":
            for v in d["spec"]["template"]["spec"]["volumes"]:
                if v["name"] == "secrets":
                    v["secret"].pop("defaultMode", None)
    res_omit = cns_deploy.audit_k8s_manifests(_dump_docs(docs_omit), expected_namespace="swarmcns")
    assert res_omit["ok"] is False
    assert res_omit["checks"]["app_secret_readonly_only"] is False

    # P1-2b: Secret volume items[*].mode > 0o400 fails closed.
    docs_item = _base_docs()
    for d in docs_item:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp":
            for v in d["spec"]["template"]["spec"]["volumes"]:
                if v["name"] == "secrets":
                    v["secret"]["items"] = [{"key": "signing_key", "path": "signing_key", "mode": 420}]
    res_item = cns_deploy.audit_k8s_manifests(_dump_docs(docs_item), expected_namespace="swarmcns")
    assert res_item["ok"] is False
    assert res_item["checks"]["app_secret_readonly_only"] is False

    # P1-2c: Projected Secret omitted defaultMode and items[*].mode > 0o400 fail closed.
    docs_proj_omit = _base_docs()
    for d in docs_proj_omit:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "campaigns-steward":
            d["spec"]["template"]["spec"]["volumes"].append(
                {
                    "name": "proj-sec-omit",
                    "projected": {"sources": [{"secret": {"name": "swarmcns-secrets-campaigns"}}]},
                }
            )
    res_po = cns_deploy.audit_k8s_manifests(_dump_docs(docs_proj_omit), expected_namespace="swarmcns")
    assert res_po["ok"] is False
    assert res_po["checks"]["app_secret_readonly_only"] is False

    docs_proj_item = _base_docs()
    for d in docs_proj_item:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "campaigns-steward":
            d["spec"]["template"]["spec"]["volumes"].append(
                {
                    "name": "proj-sec-item",
                    "projected": {
                        "defaultMode": 0o400,
                        "sources": [
                            {
                                "secret": {
                                    "name": "swarmcns-secrets-campaigns",
                                    "items": [{"key": "signing_key", "path": "signing_key", "mode": 0o440}],
                                }
                            }
                        ],
                    },
                }
            )
    res_pi = cns_deploy.audit_k8s_manifests(_dump_docs(docs_proj_item), expected_namespace="swarmcns")
    assert res_pi["ok"] is False
    assert res_pi["checks"]["app_secret_readonly_only"] is False

    # P1-3a: ExternalSecret targeting isolated secret via spec.target.name carrying LLM key fails closed.
    docs_es_target = _base_docs()
    docs_es_target.append(
        {
            "apiVersion": "external-secrets.io/v1beta1",
            "kind": "ExternalSecret",
            "metadata": {"name": "es-generic-sync", "namespace": "swarmcns"},
            "spec": {
                "secretStoreRef": {"name": "ns-store", "kind": "SecretStore"},
                "target": {"name": "swarmcns-secrets-enclaves"},
                "data": [{"secretKey": "GEMINI_API_KEY", "remoteRef": {"key": "k"}}],
            },
        }
    )
    res_est = cns_deploy.audit_k8s_manifests(_dump_docs(docs_es_target), expected_namespace="swarmcns")
    assert res_est["ok"] is False
    assert res_est["checks"]["app_secret_readonly_only"] is False

    # P1-3b: ExternalSecret targeting isolated secret with spec.dataFrom fails closed.
    docs_es_df = _base_docs()
    docs_es_df.append(
        {
            "apiVersion": "external-secrets.io/v1beta1",
            "kind": "ExternalSecret",
            "metadata": {"name": "es-bulk-sync", "namespace": "swarmcns"},
            "spec": {
                "secretStoreRef": {"name": "ns-store", "kind": "SecretStore"},
                "target": {"name": "swarmcns-secrets-enclaves"},
                "dataFrom": [{"extract": {"key": "all-secrets"}}],
            },
        }
    )
    res_edf = cns_deploy.audit_k8s_manifests(_dump_docs(docs_es_df), expected_namespace="swarmcns")
    assert res_edf["ok"] is False
    assert res_edf["checks"]["app_secret_readonly_only"] is False

    # P1-3c: Release-prefixed workload with stripped component labels still caught for shared Secret.
    docs_strip = _base_docs()
    for d in docs_strip:
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "enclaves-custodian":
            d["metadata"]["name"] = "myrel-enclaves-custodian"
            d["metadata"].pop("labels", None)
            d["spec"]["template"]["metadata"].pop("labels", None)
            for v in d["spec"]["template"]["spec"]["volumes"]:
                if v["name"] == "secrets":
                    v["secret"]["secretName"] = "swarmcns-secrets-mcp"
    res_strip = cns_deploy.audit_k8s_manifests(_dump_docs(docs_strip), expected_namespace="swarmcns")
    assert res_strip["ok"] is False
    assert res_strip["checks"]["app_secret_readonly_only"] is False

    # P1-1 & P1-2 (Helm chart): bundled Helm render emits Service/postgres alias and rejects secretDefaultMode > 256.
    helm_bin = shutil.which("helm")
    if helm_bin:
        chart_dir = REPO_ROOT / "deploy" / "charts" / "swarmcns"
        rendered_helm = subprocess.run(
            [helm_bin, "template", "myrel", str(chart_dir), "-n", "helm-pg"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert rendered_helm.returncode == 0, rendered_helm.stderr
        helm_docs = _load_docs(rendered_helm.stdout)
        pg_svcs = {
            d["metadata"]["name"]
            for d in helm_docs
            if d.get("kind") == "Service" and d.get("metadata", {}).get("labels", {}).get("app.kubernetes.io/component") == "postgres"
        }
        assert "postgres" in pg_svcs
        assert "myrel-swarmcns-postgres" in pg_svcs
        assert cns_deploy.audit_k8s_manifests(rendered_helm.stdout, expected_namespace="helm-pg")["ok"] is True

        bad_mode_helm = subprocess.run(
            [helm_bin, "template", "myrel", str(chart_dir), "-n", "helm-pg", "--set", "secrets.secretDefaultMode=288"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert bad_mode_helm.returncode != 0

