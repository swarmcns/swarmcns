"""Tests for EPIC_079_K8S S1-03: Helm v3 chart, OCI Dockerfile, proxy, GHCR workflow, and ACR script."""

from __future__ import annotations

import http.client
import http.server
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
CHART_DIR = REPO_ROOT / "deploy" / "charts" / "swarmcns"
TEMPLATES_DIR = CHART_DIR / "templates"
DOCKER_DIR = REPO_ROOT / "deploy" / "docker" / "cns-mcp"
PROXY_PATH = DOCKER_DIR / "k8s_pod_proxy.py"
ENTRYPOINT_PATH = DOCKER_DIR / "entrypoint.sh"
DOCKERFILE_PATH = DOCKER_DIR / "Dockerfile"
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "publish-cns-mcp-oci.yml"
ACR_SCRIPT_PATH = REPO_ROOT / "deploy" / "scripts" / "build-and-push-acr.sh"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_invariants():
    return _load_module("_cns_invariants_s103", REPO_ROOT / "scripts" / "check_cns_invariants.py")


def _load_proxy():
    return _load_module("_k8s_pod_proxy_s103", PROXY_PATH)


def _strip_helm_directives(text: str) -> str:
    """Replace Helm Go template expressions with harmless placeholders for structural YAML checks."""
    out = re.sub(r"\{\{-?.*?-?\}\}", "placeholder", text)
    return out


class TestHelmChartStructureAndInvariants:
    REQUIRED_FILES = [
        "Chart.yaml",
        ".helmignore",
        "README.md",
        "values.yaml",
        "values-bundled-postgres.yaml",
        "values-external-postgres.yaml",
    ]
    REQUIRED_TEMPLATES = [
        "_helpers.tpl",
        "namespace.yaml",
        "serviceaccount.yaml",
        "rbac.yaml",
        "networkpolicy.yaml",
        "configmap.yaml",
        "cns-mcp-deployment.yaml",
        "cns-mcp-service.yaml",
        "campaigns-steward-deployment.yaml",
        "campaigns-steward-service.yaml",
        "enclaves-custodian-deployment.yaml",
        "enclaves-custodian-service.yaml",
        "postgres-statefulset.yaml",
        "postgres-service.yaml",
        "externalsecret.yaml",
        "NOTES.txt",
    ]
    WORKLOAD_TEMPLATES = [
        "cns-mcp-deployment.yaml",
        "campaigns-steward-deployment.yaml",
        "enclaves-custodian-deployment.yaml",
        "postgres-statefulset.yaml",
    ]

    def test_chart_files_exist_and_chart_yaml_valid(self) -> None:
        for rel in self.REQUIRED_FILES:
            assert (CHART_DIR / rel).is_file(), f"Missing chart file: {rel}"
        for rel in self.REQUIRED_TEMPLATES:
            assert (TEMPLATES_DIR / rel).is_file(), f"Missing template: {rel}"

        chart = yaml.safe_load((CHART_DIR / "Chart.yaml").read_text(encoding="utf-8"))
        assert chart["apiVersion"] == "v2"
        assert chart["type"] == "application"
        assert chart["name"] == "swarmcns"
        assert str(chart["appVersion"]) == "2.19.1"
        assert chart.get("annotations", {}).get("artifacthub.io/license") == "Apache-2.0"

    def test_values_files_valid_and_cloud_agnostic(self) -> None:
        values = yaml.safe_load((CHART_DIR / "values.yaml").read_text(encoding="utf-8"))
        bundled = yaml.safe_load((CHART_DIR / "values-bundled-postgres.yaml").read_text(encoding="utf-8"))
        external = yaml.safe_load((CHART_DIR / "values-external-postgres.yaml").read_text(encoding="utf-8"))

        assert values["namespace"]["create"] is False
        assert values["serviceAccount"]["automountServiceAccountToken"] is False
        assert values["podSecurityContext"]["runAsNonRoot"] is True
        assert values["podSecurityContext"]["runAsUser"] == 10001
        assert values["podSecurityContext"]["seccompProfile"]["type"] == "RuntimeDefault"

        csc = values["containerSecurityContext"]
        assert csc["runAsNonRoot"] is True
        assert csc["runAsUser"] == 10001
        assert csc["readOnlyRootFilesystem"] is True
        assert csc["allowPrivilegeEscalation"] is False
        assert csc["capabilities"]["drop"] == ["ALL"]
        assert csc["seccompProfile"]["type"] == "RuntimeDefault"

        # 0440 octal = 288 decimal: readable by fsGroup 10001, not world-readable.
        assert values["secrets"]["secretDefaultMode"] == 0o440
        assert values["secrets"]["mode"] == "k8s-secret"
        assert values["networkPolicy"]["enabled"] is True
        assert values["postgres"]["mode"] == "bundled"
        assert values["postgres"]["bundled"]["persistence"]["storageClassName"] == ""
        assert values["postgres"]["external"]["sslMode"] == "require"

        assert bundled["postgres"]["mode"] == "bundled"
        assert bundled["postgres"]["bundled"]["persistence"]["storageClassName"] == ""

        assert external["postgres"]["mode"] == "external"
        assert external["postgres"]["external"]["sslMode"] in {"require", "verify-ca", "verify-full"}

        # Ensure zero vendor-locked StorageClasses or DNS controller keys.
        raw_values = (CHART_DIR / "values.yaml").read_text(encoding="utf-8").lower()
        for forbidden in ("gp2", "gp3", "managed-csi", "standard-rwo", "external-dns", "route53", "cloudflare"):
            assert forbidden not in raw_values, f"Unexpected vendor/DNS token in values.yaml: {forbidden}"

    def test_rbac_strictly_namespace_scoped_and_zero_secret_writes(self) -> None:
        rbac_text = (TEMPLATES_DIR / "rbac.yaml").read_text(encoding="utf-8")
        assert "kind: Role\n" in rbac_text
        assert "kind: RoleBinding\n" in rbac_text
        assert "ClusterRole" not in rbac_text
        assert "ClusterRoleBinding" not in rbac_text
        assert 'include "swarmcns.namespace"' in rbac_text
        for verb in ('"create"', '"update"', '"patch"', '"delete"'):
            assert verb not in rbac_text, f"Unexpected write verb {verb} in rbac.yaml"
        assert '"secrets"' not in rbac_text

    def test_zero_cluster_roles_dns_annotations_or_cloud_lockin_across_all_templates(self) -> None:
        forbidden_patterns = [
            (r"\bClusterRole(?:Binding)?\b", "ClusterRole/ClusterRoleBinding forbidden"),
            (r"external-dns\.alpha\.kubernetes\.io", "ExternalDNS annotation forbidden"),
            (r"\broute53\b", "Route53 reference forbidden"),
            (r"\bcloudflare(?:-dns)?\b", "Cloudflare DNS reference forbidden"),
            (r"\bazure-dns\b", "Azure DNS reference forbidden"),
            (r"cert-manager\.io/dns", "DNS challenge annotation forbidden"),
            (r"eks\.amazonaws\.com/role-arn", "AWS IAM role annotation forbidden"),
            (r"iam\.gke\.io/gcp-service-account", "GKE IAM annotation forbidden"),
            (r"azure\.workload\.identity", "Azure workload identity annotation forbidden"),
        ]
        for tmpl in sorted(TEMPLATES_DIR.iterdir()):
            if not tmpl.is_file():
                continue
            text = tmpl.read_text(encoding="utf-8")
            for pattern, reason in forbidden_patterns:
                assert not re.search(pattern, text, re.IGNORECASE), f"{tmpl.name}: {reason}"

    def test_workload_templates_enforce_hardening_probes_resources_and_readonly_secrets(self) -> None:
        for rel in self.WORKLOAD_TEMPLATES:
            text = (TEMPLATES_DIR / rel).read_text(encoding="utf-8")
            assert 'include "swarmcns.namespace"' in text, f"{rel} missing namespace helper"
            assert "automountServiceAccountToken: false" in text, f"{rel} must disable SA token automount"
            assert "toYaml .Values.podSecurityContext" in text, f"{rel} missing podSecurityContext"
            assert "toYaml .Values.containerSecurityContext" in text, f"{rel} missing containerSecurityContext"
            assert "readOnly: true" in text, f"{rel} missing read-only Secret mount"
            assert "mountPath: /etc/swarmcns/secrets" in text, f"{rel} missing secret mount path"
            assert "livenessProbe:" in text, f"{rel} missing livenessProbe"
            assert "readinessProbe:" in text, f"{rel} missing readinessProbe"
            assert "resources:" in text, f"{rel} missing resources"
            assert "secretName: {{ .Values.secrets.existingSecretName }}" in text, f"{rel} missing existingSecretName"

        cns_mcp_text = (TEMPLATES_DIR / "cns-mcp-deployment.yaml").read_text(encoding="utf-8")
        assert "medium: Memory" in cns_mcp_text
        assert "path: /health" in cns_mcp_text
        assert "path: /readyz" in cns_mcp_text
        assert "fieldPath: status.podIP" in cns_mcp_text
        assert "fieldPath: metadata.namespace" in cns_mcp_text

    def test_postgres_modes_and_external_ssl_fail_guard(self) -> None:
        helpers_text = (TEMPLATES_DIR / "_helpers.tpl").read_text(encoding="utf-8")
        sts_text = (TEMPLATES_DIR / "postgres-statefulset.yaml").read_text(encoding="utf-8")
        svc_text = (TEMPLATES_DIR / "postgres-service.yaml").read_text(encoding="utf-8")
        cfg_text = (TEMPLATES_DIR / "configmap.yaml").read_text(encoding="utf-8")
        ext_secret_text = (TEMPLATES_DIR / "externalsecret.yaml").read_text(encoding="utf-8")

        for label, txt in (("helpers", helpers_text), ("statefulset", sts_text)):
            assert '"require" "verify-ca" "verify-full"' in txt, f"{label} missing sslMode allowlist"
            assert "fail (" in txt, f"{label} missing Helm fail guard"

        assert 'eq .Values.postgres.mode "bundled"' in sts_text
        assert 'eq .Values.postgres.mode "bundled"' in svc_text
        assert "if .Values.postgres.bundled.persistence.storageClassName" in sts_text
        assert 'include "swarmcns.postgresSslMode"' in cfg_text
        assert 'eq .Values.secrets.mode "external-secrets"' in ext_secret_text
        assert "kind: ExternalSecret" in ext_secret_text
        assert "data:" in ext_secret_text and "stringData:" not in ext_secret_text

    def test_serviceaccount_and_networkpolicy_invariants(self) -> None:
        sa_text = (TEMPLATES_DIR / "serviceaccount.yaml").read_text(encoding="utf-8")
        assert "automountServiceAccountToken: false" in sa_text
        np_text = (TEMPLATES_DIR / "networkpolicy.yaml").read_text(encoding="utf-8")
        assert "kind: NetworkPolicy" in np_text
        assert "default-deny" in np_text
        assert "allow-intra-namespace" in np_text
        assert 'include "swarmcns.namespace"' in np_text

    def test_optional_helm_cli_lint_and_render(self) -> None:
        helm_bin = shutil.which("helm")
        if not helm_bin:
            pytest.skip("helm CLI not installed on this runner")
        lint = subprocess.run([helm_bin, "lint", str(CHART_DIR)], capture_output=True, text=True, check=False)
        assert lint.returncode == 0, lint.stdout + lint.stderr

        bundled = subprocess.run(
            [helm_bin, "template", "swarmcns", str(CHART_DIR), "-f", str(CHART_DIR / "values-bundled-postgres.yaml"), "-n", "team-a"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert bundled.returncode == 0, bundled.stderr
        assert "kind: StatefulSet" in bundled.stdout
        assert "namespace: team-a" in bundled.stdout

        external = subprocess.run(
            [helm_bin, "template", "swarmcns", str(CHART_DIR), "-f", str(CHART_DIR / "values-external-postgres.yaml"), "-n", "team-b"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert external.returncode == 0, external.stderr
        assert "kind: StatefulSet" not in external.stdout
        assert 'CNS_POSTGRES_SSLMODE: "require"' in external.stdout

        bad_ssl = subprocess.run(
            [
                helm_bin,
                "template",
                "swarmcns",
                str(CHART_DIR),
                "-f",
                str(CHART_DIR / "values-external-postgres.yaml"),
                "--set",
                "postgres.external.sslMode=disable",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert bad_ssl.returncode != 0


class TestDockerfileAndEntrypoint:
    def test_dockerfile_multistage_nonroot_healthcheck_and_labels(self) -> None:
        text = DOCKERFILE_PATH.read_text(encoding="utf-8")
        assert text.count("FROM ") == 2
        assert "python:3.12-slim" in text
        assert "AS builder" in text
        assert "AS runtime" in text
        assert "--wheel" in text
        assert "--no-index --find-links=/wheels" in text
        assert "USER 10001:10001" in text
        assert "HEALTHCHECK" in text and "/health" in text
        assert "org.opencontainers.image.title=" in text
        assert "org.opencontainers.image.source=" in text
        assert "org.opencontainers.image.licenses=" in text
        assert "org.opencontainers.image.version=" in text
        assert "EXPOSE 8766" in text
        assert "| sh" not in text and "| bash" not in text

    def test_entrypoint_syntax_and_kubelet_symlink_staging(self, tmp_path: Path) -> None:
        assert os.access(ENTRYPOINT_PATH, os.X_OK)
        chk = subprocess.run(["sh", "-n", str(ENTRYPOINT_PATH)], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, chk.stderr

        # Simulate Kubernetes Secret volume layout (..data symlink -> timestamp dir).
        secret_mount = tmp_path / "secret_mount"
        ts_dir = secret_mount / "..2026_12_31_00_00_00"
        ts_dir.mkdir(parents=True)
        payload = {"schema_version": 1, "tokens": {"bot": {"sha256": "a" * 64, "profile": "readonly"}}}
        (ts_dir / "mcp_http_tokens.json").write_text(json.dumps(payload), encoding="utf-8")
        os.symlink(ts_dir.name, secret_mount / "..data")
        os.symlink("..data/mcp_http_tokens.json", secret_mount / "mcp_http_tokens.json")

        repo_root = tmp_path / "repo"
        repo_root.mkdir()
        env = os.environ.copy()
        env["CNS_REPO_ROOT"] = str(repo_root)
        env["CNS_MCP_TOKENS_SECRET_PATH"] = str(secret_mount / "mcp_http_tokens.json")
        res = subprocess.run(
            ["sh", str(ENTRYPOINT_PATH), "--stage-only"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr

        staged = repo_root / ".cns-local" / "mcp_http_tokens.json"
        st = os.lstat(staged)
        assert stat.S_ISREG(st.st_mode), "Staged token file must be a regular file, not symlink"
        assert stat.S_IMODE(st.st_mode) == 0o600
        assert json.loads(staged.read_text(encoding="utf-8")) == payload

        # Corrupt secret must fail loudly without printing secret bytes.
        (ts_dir / "mcp_http_tokens.json").write_text("SECRET_SHOULD_NOT_LEAK_NOT_JSON", encoding="utf-8")
        bad = subprocess.run(
            ["sh", str(ENTRYPOINT_PATH), "--stage-only"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert bad.returncode != 0
        assert "SECRET_SHOULD_NOT_LEAK" not in bad.stdout + bad.stderr


class TestK8sPodProxy:
    def test_refuses_startup_without_kubernetes_service_host(self) -> None:
        mod = _load_proxy()
        with pytest.raises(RuntimeError, match="KUBERNETES_SERVICE_HOST"):
            mod.create_proxy_server(
                listen_host="127.0.0.1",
                listen_port=0,
                internal_port=18766,
                allowed_hosts=frozenset({"localhost"}),
                env={},
            )

    def test_host_allowlist_validation(self) -> None:
        mod = _load_proxy()
        allowed = mod.build_allowed_hosts(
            service_name="swarmcns-cns-mcp",
            namespace="team-a",
            pod_ip="10.42.0.17",
            extra_hosts=["mcp.internal.example", "*.evil.example", "http://bad.example"],
        )
        assert mod.is_allowed_host_header("localhost:8766", allowed)
        assert mod.is_allowed_host_header("127.0.0.1:8766", allowed)
        assert mod.is_allowed_host_header("[::1]:8766", allowed)
        assert mod.is_allowed_host_header("10.42.0.17:8766", allowed)
        assert mod.is_allowed_host_header("swarmcns-cns-mcp.team-a.svc.cluster.local:8766", allowed)
        assert mod.is_allowed_host_header("swarmcns-cns-mcp.team-a.svc", allowed)
        assert mod.is_allowed_host_header("mcp.internal.example", allowed)

        assert not mod.is_allowed_host_header("", allowed)
        assert not mod.is_allowed_host_header("attacker.example:8766", allowed)
        assert not mod.is_allowed_host_header("evil.example", allowed)
        assert not mod.is_allowed_host_header("user@localhost:8766", allowed)
        assert not mod.is_allowed_host_header("localhost/evil", allowed)
        assert not mod.is_allowed_host_header("localhost:99999", allowed)
        assert not mod.is_allowed_host_header("localhost:abc", allowed)
        assert not mod.is_allowed_host_header("swarmcns-cns-mcp.team-b.svc.cluster.local", allowed)

    def test_end_to_end_proxy_health_readyz_mcp_and_sse(self) -> None:
        mod = _load_proxy()
        state = {"token_store_valid": True, "last_auth": "", "last_host": "", "last_session": ""}

        class _UpstreamHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                path = urllib.parse.urlsplit(self.path).path
                if path == "/health":
                    raw = json.dumps({"ok": True, "token_store_valid": state["token_store_valid"]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                if path == "/mcp" and "text/event-stream" in (self.headers.get("Accept") or ""):
                    state["last_auth"] = self.headers.get("Authorization") or ""
                    state["last_host"] = self.headers.get("Host") or ""
                    sse = b"event: endpoint\ndata: /mcp\n\n: keepalive\n\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(sse)
                    self.wfile.flush()
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                state["last_auth"] = self.headers.get("Authorization") or ""
                state["last_host"] = self.headers.get("Host") or ""
                state["last_session"] = self.headers.get("Mcp-Session-Id") or ""
                length = int(self.headers.get("Content-Length") or "0")
                req_body = self.rfile.read(length)
                req = json.loads(req_body.decode("utf-8"))
                raw = json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "result": {"pong": True}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "sess-123")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_DELETE(self) -> None:  # noqa: N802
                raw = json.dumps({"ok": True, "deleted": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _UpstreamHandler)
        upstream_port = upstream.server_address[1]
        up_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        up_thread.start()

        allowed = mod.build_allowed_hosts(
            service_name="swarmcns-cns-mcp",
            namespace="swarmcns",
            pod_ip="10.0.0.5",
        )
        proxy = mod.create_proxy_server(
            listen_host="127.0.0.1",
            listen_port=0,
            internal_port=upstream_port,
            allowed_hosts=allowed,
            env={"KUBERNETES_SERVICE_HOST": "10.96.0.1"},
        )
        proxy_port = proxy.server_address[1]
        px_thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        px_thread.start()

        try:
            def _req(method: str, path: str, *, host: str = "127.0.0.1", body: bytes | None = None, headers: dict | None = None):
                conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=5)
                hdrs = {"Host": f"{host}:{proxy_port}" if ":" not in host else host}
                if headers:
                    hdrs.update(headers)
                conn.request(method, path, body=body, headers=hdrs)
                resp = conn.getresponse()
                data = resp.read()
                resp_hdrs = dict(resp.getheaders())
                status = resp.status
                conn.close()
                return status, resp_hdrs, data

            # /health allowed via cluster FQDN Host
            st, _, data = _req("GET", "/health", host="swarmcns-cns-mcp.swarmcns.svc.cluster.local:8766")
            assert st == 200 and json.loads(data)["ok"] is True

            # Invalid Host rejected
            st, _, data = _req("GET", "/health", host="evil.example:8766")
            assert st == 403 and json.loads(data)["error"] == "deny_invalid_host_header"

            # /readyz tracks upstream token_store_valid
            st, _, data = _req("GET", "/readyz", host="10.0.0.5:8766")
            assert st == 200 and json.loads(data)["token_store_valid"] is True
            state["token_store_valid"] = False
            st, _, data = _req("GET", "/readyz", host="10.0.0.5:8766")
            assert st == 503 and json.loads(data)["ok"] is False
            state["token_store_valid"] = True

            # POST /mcp rewrites Host to loopback upstream and forwards Authorization & session
            payload = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}).encode("utf-8")
            st, rh, data = _req(
                "POST",
                "/mcp",
                host="swarmcns-cns-mcp.swarmcns.svc.cluster.local:8766",
                body=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer test-token-value",
                    "Mcp-Session-Id": "sess-123",
                },
            )
            assert st == 200
            assert json.loads(data)["result"]["pong"] is True
            assert state["last_host"] == f"127.0.0.1:{upstream_port}"
            assert state["last_auth"] == "Bearer test-token-value"
            assert state["last_session"] == "sess-123"
            assert rh.get("Mcp-Session-Id") == "sess-123"

            # GET /mcp SSE streaming
            st, rh, data = _req("GET", "/mcp", headers={"Accept": "text/event-stream", "Authorization": "Bearer sse-tok"})
            assert st == 200
            assert "text/event-stream" in (rh.get("Content-Type") or "")
            assert b"event: endpoint" in data

            # DELETE /mcp
            st, _, data = _req("DELETE", "/mcp")
            assert st == 200 and json.loads(data)["deleted"] is True

            # Unknown path returns 404
            st, _, _ = _req("GET", "/admin")
            assert st == 404

            # Oversized body rejected with 413
            st, _, _ = _req("POST", "/mcp", body=b"", headers={"Content-Length": str(mod.MAX_BODY_BYTES + 1)})
            assert st == 413
        finally:
            proxy.shutdown()
            proxy.server_close()
            upstream.shutdown()
            upstream.server_close()


class TestGhcrWorkflowAndAcrScript:
    def test_ghcr_workflow_valid_and_passes_supply_chain_ratchet(self) -> None:
        wf = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
        # PyYAML parses top-level `on:` as boolean True.
        triggers = wf.get(True) or wf.get("on")
        assert "v*.*.*" in triggers["push"]["tags"]
        assert "workflow_dispatch" in triggers
        assert wf["permissions"] == {"contents": "read"}

        raw = WORKFLOW_PATH.read_text(encoding="utf-8")
        assert "linux/amd64" in raw
        assert "linux/arm64" in raw
        assert "ghcr.io" in raw
        assert "swarmcns/cns-mcp" in raw
        assert "oci://ghcr.io/swarmcns/charts" in raw

        # Check every third-party uses: is 40-char SHA pinned via the repo's real CI ratchet.
        inv = _load_invariants()
        errors: list[str] = []
        inv.check_ci_supply_chain_ratchet(errors, repo_root=REPO_ROOT)
        wf_errors = [e for e in errors if "publish-cns-mcp-oci.yml" in e]
        assert not wf_errors, f"Supply-chain ratchet violations: {wf_errors}"

    def test_acr_script_syntax_and_dry_run_providers(self) -> None:
        assert os.access(ACR_SCRIPT_PATH, os.X_OK)
        chk = subprocess.run(["bash", "-n", str(ACR_SCRIPT_PATH)], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, chk.stderr

        # Missing --registry fails loudly.
        missing = subprocess.run(["bash", str(ACR_SCRIPT_PATH)], capture_output=True, text=True, check=False)
        assert missing.returncode != 0

        # Mutable-only 'latest' tag refused.
        bad_tag = subprocess.run(
            ["bash", str(ACR_SCRIPT_PATH), "--registry", "myorg.azurecr.io", "--tag", "latest"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert bad_tag.returncode != 0

        # Bundled + External dry-run checks across ACR, ECR, GAR, Harbor.
        for registry, expected_provider in [
            ("myorg.azurecr.io", "acr"),
            ("123456789012.dkr.ecr.us-east-1.amazonaws.com", "ecr"),
            ("us-docker.pkg.dev/my-proj/swarmcns", "gar"),
            ("harbor.example.internal", "harbor"),
        ]:
            res = subprocess.run(
                ["bash", str(ACR_SCRIPT_PATH), "--registry", registry, "--namespace", "cns-prod"],
                capture_output=True,
                text=True,
                check=False,
            )
            assert res.returncode == 0, res.stderr
            assert f"Provider:   {expected_provider}" in res.stdout
            assert "Mode:       DRY-RUN" in res.stdout
            assert ":2.19.1" in res.stdout
            assert ":sha-" in res.stdout
            assert "helm upgrade --install" in res.stdout
            assert "--namespace cns-prod" in res.stdout

        ext = subprocess.run(
            [
                "bash",
                str(ACR_SCRIPT_PATH),
                "--registry",
                "myorg.azurecr.io",
                "--postgres-mode",
                "external",
                "--external-pg-host",
                "pg.internal",
                "--external-pg-sslmode",
                "verify-full",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert ext.returncode == 0, ext.stderr
        assert "values-external-postgres.yaml" in ext.stdout
        assert "postgres.external.sslMode=verify-full" in ext.stdout

        ext_bad = subprocess.run(
            [
                "bash",
                str(ACR_SCRIPT_PATH),
                "--registry",
                "myorg.azurecr.io",
                "--postgres-mode",
                "external",
                "--external-pg-sslmode",
                "disable",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert ext_bad.returncode != 0

    def test_zero_legacy_brand_tokens_in_all_s103_files(self) -> None:
        inv = _load_invariants()
        owned_files: list[str] = []
        for base in (CHART_DIR, DOCKER_DIR, REPO_ROOT / "deploy" / "scripts"):
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    owned_files.append(p.relative_to(REPO_ROOT).as_posix())
        owned_files.append(WORKFLOW_PATH.relative_to(REPO_ROOT).as_posix())
        errors: list[str] = []
        inv.check_cns_brand_token_ratchet(errors, repo_root=REPO_ROOT, tracked_files=owned_files)
        assert not errors, f"Brand-token ratchet violations: {errors}"
