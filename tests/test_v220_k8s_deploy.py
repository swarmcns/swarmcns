"""Tests for framework/cns_deploy.py (EPIC_079_K8S / S1-02)."""

from __future__ import annotations

import ast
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
import cns_yaml_fallback  # noqa: E402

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

    # Verify custom image registry and zero default storageClassName lock-in.
    mcp_dep = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "cns-mcp")
    assert mcp_dep["spec"]["replicas"] == 2
    assert mcp_dep["spec"]["template"]["spec"]["containers"][0]["image"] == "myregistry.azurecr.io/swarmcns/cns-mcp:v2.20.0"

    pg_sts = next(d for d in docs if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "postgres")
    vct_spec = pg_sts["spec"]["volumeClaimTemplates"][0]["spec"]
    assert "storageClassName" not in vct_spec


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
        if d["kind"] == "Deployment":
            d["spec"]["template"]["spec"]["containers"][0]["env"] = [
                e for e in d["spec"]["template"]["spec"]["containers"][0]["env"] if e["name"] != "SWARMCNS_POSTGRES_SSLMODE"
            ]
    res2 = cns_deploy.audit_k8s_manifests(_dump_docs(docs2), expected_namespace="swarmcns", postgres_mode="external")
    assert res2["ok"] is False
    assert res2["decision"] == "deny_external_postgres_without_tls"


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
    parsed = _load_docs(raw_yaml)[0]
    assert parsed["kind"] == "Secret"
    assert parsed["metadata"]["namespace"] == "alpha"
    tokens_obj = json.loads(parsed["stringData"]["mcp_http_tokens.json"])
    rec = tokens_obj["tokens"]["k8s-default"]
    expected_sha = hashlib.sha256(first["bearer_token"].encode("utf-8")).hexdigest()
    assert rec["token_sha256"] == expected_sha
    assert rec["fingerprint"] == expected_sha[:12]
    assert rec["allowed_scopes"] == ["public", "repo_private"]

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
    parsed = _load_docs(content)[0]
    assert parsed["kind"] == "ExternalSecret"
    assert "stringData" not in parsed
    assert "cns_mcp_" not in content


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
