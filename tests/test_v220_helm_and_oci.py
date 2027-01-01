"""Tests for EPIC_079_K8S S1-03: Helm v3 chart, OCI Dockerfile, proxy, GHCR workflow, and ACR script."""

from __future__ import annotations

import http.client
import http.server
import importlib.util
import json
import os
import re
import shlex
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
        "enclaves-custodian-pvc.yaml",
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
        assert str(chart["appVersion"]) == "2.20.0"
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

        # 0400 octal = 256 decimal: owner read-only.
        assert values["secrets"]["secretDefaultMode"] == 0o400
        assert values["secrets"]["mode"] == "k8s-secret"
        assert values["networkPolicy"]["enabled"] is True
        assert values["networkPolicy"]["allowLlmHttpsEgress"] is False
        assert values["secrets"]["externalSecrets"]["llmKeyNames"] == []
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
            if rel == "postgres-statefulset.yaml":
                assert "toYaml .Values.postgres.bundled.podSecurityContext" in text, f"{rel} missing postgres podSecurityContext"
                assert "toYaml .Values.postgres.bundled.containerSecurityContext" in text, f"{rel} missing postgres containerSecurityContext"
            else:
                assert "toYaml .Values.podSecurityContext" in text, f"{rel} missing podSecurityContext"
                assert "toYaml .Values.containerSecurityContext" in text, f"{rel} missing containerSecurityContext"
            assert "readOnly: true" in text, f"{rel} missing read-only Secret mount"
            assert "mountPath: /etc/swarmcns/secrets" in text, f"{rel} missing secret mount path"
            assert "livenessProbe:" in text, f"{rel} missing livenessProbe"
            assert "readinessProbe:" in text, f"{rel} missing readinessProbe"
            assert "resources:" in text, f"{rel} missing resources"
            expected_secret_helper = {
                "cns-mcp-deployment.yaml": 'include "swarmcns.mcpSecretName"',
                "campaigns-steward-deployment.yaml": 'include "swarmcns.campaignsSecretName"',
                "enclaves-custodian-deployment.yaml": 'include "swarmcns.enclavesSecretName"',
                "postgres-statefulset.yaml": 'include "swarmcns.postgresSecretName"',
            }[rel]
            assert expected_secret_helper in text, f"{rel} missing isolated secret helper {expected_secret_helper}"

        values = yaml.safe_load((CHART_DIR / "values.yaml").read_text(encoding="utf-8"))
        pg_pod_sc = values["postgres"]["bundled"]["podSecurityContext"]
        pg_ctr_sc = values["postgres"]["bundled"]["containerSecurityContext"]
        assert pg_pod_sc["runAsNonRoot"] is True
        assert pg_pod_sc["runAsUser"] == 70
        assert pg_pod_sc["runAsGroup"] == 70
        assert pg_pod_sc["fsGroup"] == 70
        assert pg_ctr_sc["runAsNonRoot"] is True
        assert pg_ctr_sc["runAsUser"] == 70
        assert pg_ctr_sc["runAsGroup"] == 70
        assert pg_ctr_sc["readOnlyRootFilesystem"] is True
        assert pg_ctr_sc["allowPrivilegeEscalation"] is False
        assert pg_ctr_sc["capabilities"]["drop"] == ["ALL"]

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
        notes_text = (TEMPLATES_DIR / "NOTES.txt").read_text(encoding="utf-8")

        for label, txt in (("helpers", helpers_text), ("statefulset", sts_text)):
            assert '"require" "verify-ca" "verify-full"' in txt, f"{label} missing sslMode allowlist"
            assert "fail (" in txt, f"{label} missing Helm fail guard"

        # Empty external host and non-SecretStore (ClusterSecretStore escape) must fail closed.
        assert "postgres.external.host" in helpers_text
        assert "non-empty postgres.external.host" in helpers_text
        assert 'ne $storeKind "SecretStore"' in helpers_text
        assert "ClusterSecretStore is blocked" in helpers_text
        assert 'include "swarmcns.validate"' in ext_secret_text

        # Canonical underscore Secret keys across ExternalSecret, values.yaml, and NOTES.txt.
        canonical_keys = (
            "mcp_http_tokens.json",
            "database_url",
            "postgres_user",
            "postgres_password",
            "signing_key",
            "session_signing_key",
            "CNS_ENC_CUSTODIAN_ADMIN_TOKEN",
        )
        for key in canonical_keys:
            assert f"secretKey: {key}" in ext_secret_text, f"externalsecret.yaml missing canonical key {key}"
            assert key in notes_text, f"NOTES.txt missing canonical key {key}"

        values = yaml.safe_load((CHART_DIR / "values.yaml").read_text(encoding="utf-8"))
        remote_keys = values["secrets"]["externalSecrets"]["remoteKeys"]
        assert set(remote_keys.values()) == {f"swarmcns/{k}" for k in canonical_keys}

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
        assert ".Values.networkPolicy.allowLlmHttpsEgress" in np_text
        assert 'list "cns-mcp" "campaigns-steward"' in np_text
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

        egress = subprocess.run(
            [
                helm_bin,
                "template",
                "swarmcns",
                str(CHART_DIR),
                "--set",
                "networkPolicy.allowLlmHttpsEgress=true",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert egress.returncode == 0, egress.stderr
        assert "swarmcns-llm-https-egress-cns-mcp" in egress.stdout
        assert "swarmcns-llm-https-egress-campaigns-steward" in egress.stdout
        assert "swarmcns-llm-https-egress-enclaves-custodian" not in egress.stdout
        assert "swarmcns-llm-https-egress-postgres" not in egress.stdout


class TestDockerfileAndEntrypoint:
    def test_dockerfile_multistage_nonroot_healthcheck_and_labels(self) -> None:
        text = DOCKERFILE_PATH.read_text(encoding="utf-8")
        assert text.count("FROM ") == 2
        assert "python:3.12-slim" in text
        assert "AS builder" in text
        assert "AS runtime" in text
        assert "--wheel" in text
        assert "--no-isolation" in text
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

    def test_entrypoint_sigterm_exits_zero_and_clears_traps(self) -> None:
        text = ENTRYPOINT_PATH.read_text(encoding="utf-8")
        assert "trap - TERM INT" in text
        assert "exit 0" in text
        assert "trap on_signal TERM INT" in text

        # Extract the exact cleanup/on_signal/trap section and execute it under sh.
        # Each background child prints CHILD after execve() and restoring SIG_DFL
        # so Linux dash (sched_child_runs_first=0) cannot deliver SIGTERM to a child
        # still inheriting the parent's trap handler before execve().
        m = re.search(r"(cleanup\(\)\s*\{.*?trap on_signal TERM INT)", text, re.DOTALL)
        assert m is not None, "Could not locate cleanup/on_signal/trap block in entrypoint.sh"
        py_bin = shlex.quote(sys.executable)
        child_cmd = (
            f'{py_bin} -c "'
            "import signal, sys, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_DFL); "
            "sys.stdout.write('CHILD\\n'); sys.stdout.flush(); "
            'time.sleep(30)"'
        )
        harness = (
            "set -eu\n"
            'MCP_PID=""\n'
            'PROXY_PID=""\n'
            + m.group(1)
            + f"\n{child_cmd} &\nMCP_PID=$!\n{child_cmd} &\nPROXY_PID=$!\necho READY\nwait\n"
        )
        shells = ["sh"]
        if shutil.which("dash"):
            shells.append("dash")
        for shell_bin in shells:
            proc = subprocess.Popen(
                [shell_bin, "-c", harness],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                assert proc.stdout is not None
                seen = [proc.stdout.readline().strip() for _ in range(3)]
                assert sorted(seen) == ["CHILD", "CHILD", "READY"], f"{shell_bin} readiness mismatch: {seen!r}"
                proc.terminate()
                rc = proc.wait(timeout=10)
                assert rc == 0, f"{shell_bin}: expected exit 0 on SIGTERM, got {rc}"
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)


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

    def test_proxy_smuggling_oversized_upstream_sse_error_and_concurrency_cap(self) -> None:
        import socket

        mod = _load_proxy()
        sse_gate = threading.Event()

        class _HardeningUpstreamHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/mcp?case=oversized":
                    payload = b"X" * (mod.MAX_BODY_BYTES + 1024)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    try:
                        self.wfile.write(payload)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                if self.path == "/mcp?case=sse_drop":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(b"event: message\ndata: hello\n\n")
                    self.wfile.flush()
                    # Abruptly drop socket mid-stream.
                    self.connection.close()
                    return
                if self.path == "/mcp?case=slow":
                    sse_gate.wait(timeout=3.0)
                    raw = b'{"ok":true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    try:
                        self.wfile.write(raw)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                raw = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        def _raw_http(port: int, payload: bytes) -> bytes:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.sendall(payload)
                chunks: list[bytes] = []
                while True:
                    data = sock.recv(4096)
                    if not data:
                        break
                    chunks.append(data)
                return b"".join(chunks)

        upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HardeningUpstreamHandler)
        upstream_port = upstream.server_address[1]
        threading.Thread(target=upstream.serve_forever, daemon=True).start()

        allowed = mod.build_allowed_hosts(service_name="swarmcns-cns-mcp", namespace="swarmcns")
        proxy = mod.create_proxy_server(
            listen_host="127.0.0.1",
            listen_port=0,
            internal_port=upstream_port,
            allowed_hosts=allowed,
            env={"KUBERNETES_SERVICE_HOST": "10.96.0.1"},
            max_concurrent_requests=1,
        )
        proxy_port = proxy.server_address[1]
        threading.Thread(target=proxy.serve_forever, daemon=True).start()

        try:
            # Duplicate Host -> 400
            raw = _raw_http(
                proxy_port,
                b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
            )
            assert raw.startswith(b"HTTP/1.1 400 ")

            # Any Transfer-Encoding (even non-chunked) -> 411
            raw = _raw_http(
                proxy_port,
                b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: gzip\r\nConnection: close\r\n\r\n",
            )
            assert raw.startswith(b"HTTP/1.1 411 ")

            # Duplicate Content-Length -> 400
            raw = _raw_http(
                proxy_port,
                b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}",
            )
            assert raw.startswith(b"HTTP/1.1 400 ")

            # Non-ASCII-digit Content-Length -> 400 (leading/trailing OWS is valid per RFC 9110 §5.5)
            for bad_cl in (b"+2", "\u0662".encode("utf-8"), b"2_0", b"2,2"):
                raw = _raw_http(
                    proxy_port,
                    b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: " + bad_cl + b"\r\nConnection: close\r\n\r\n{}",
                )
                assert raw.startswith(b"HTTP/1.1 400 "), f"Expected 400 for Content-Length={bad_cl!r}, got {raw[:40]!r}"

            # Control character in forwarded request header -> 400
            raw = _raw_http(
                proxy_port,
                b"GET /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nUser-Agent: bad\x01agent\r\nConnection: close\r\n\r\n",
            )
            assert raw.startswith(b"HTTP/1.1 400 ")

            # Oversized upstream non-SSE body -> clean 502 JSON (never truncated 200)
            raw = _raw_http(
                proxy_port,
                b"GET /mcp?case=oversized HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
            )
            assert raw.startswith(b"HTTP/1.1 502 "), f"Expected 502 for oversized upstream body, got {raw[:80]!r}"
            assert b"bad_gateway" in raw

            # SSE mid-stream drop after headers_sent -> no injected 502 payload
            raw = _raw_http(
                proxy_port,
                b"GET /mcp?case=sse_drop HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept: text/event-stream\r\nConnection: close\r\n\r\n",
            )
            assert raw.startswith(b"HTTP/1.1 200 ")
            assert b"event: message" in raw
            assert b"bad_gateway" not in raw
            assert b"502" not in raw

            # Concurrency semaphore cap -> 503 when saturated
            slow_resp: list[bytes] = []
            t = threading.Thread(
                target=lambda: slow_resp.append(
                    _raw_http(proxy_port, b"GET /mcp?case=slow HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
                ),
                daemon=True,
            )
            t.start()
            import time

            time.sleep(0.15)
            sat = _raw_http(
                proxy_port,
                b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
            )
            sse_gate.set()
            t.join(timeout=5)
            assert sat.startswith(b"HTTP/1.1 503 "), f"Expected 503 under saturation, got {sat[:40]!r}"
            assert slow_resp and slow_resp[0].startswith(b"HTTP/1.1 200 ")
        finally:
            sse_gate.set()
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
        assert "docker buildx create --name cns-builder --driver docker-container --bootstrap --use" in raw
        assert '--app-version "${VERSION}"' in raw
        attest_idx = raw.index("Attest Helm chart provenance")
        attest_block = raw[attest_idx : attest_idx + 200]
        assert "github.event_name == 'push' || inputs.dry_run == false" in attest_block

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

        # Trailing option without value fails loudly via shift guard (not unbound/shift error).
        for dangling_flag in ("--registry", "--tag", "--namespace", "--provider"):
            dang = subprocess.run(
                ["bash", str(ACR_SCRIPT_PATH), dangling_flag],
                capture_output=True,
                text=True,
                check=False,
            )
            assert dang.returncode == 2
            assert "requires a value" in dang.stderr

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
            assert ":2.20.0" in res.stdout
            assert ":sha-" in res.stdout
            assert "--app-version 2.20.0" in res.stdout
            assert "--set cnsMcp.image.registry=" in res.stdout
            assert "--set cnsMcp.image.repository=cns-mcp" in res.stdout
            assert "--set imageRegistry=" not in res.stdout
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
