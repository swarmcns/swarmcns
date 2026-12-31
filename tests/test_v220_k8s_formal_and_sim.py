"""Tests for EPIC_079_K8S S2-01: CLI wiring, Lean 4 #129, TLA+ #30, Sim-Lab #32, and CI ratchets."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
for _p in (REPO_ROOT, FRAMEWORK_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_deploy  # noqa: E402
import cns_sim  # noqa: E402


def _load_script_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_invariants():
    return _load_script_module("_cns_inv_s201", REPO_ROOT / "scripts" / "check_cns_invariants.py")


def _load_run_tlc():
    return _load_script_module("_cns_tlc_s201", REPO_ROOT / "scripts" / "run_tlc.py")


def _run_epic_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(FRAMEWORK_DIR / "epic.py"), *args],
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(path), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test User"], check=True, capture_output=True)
    (path / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", ".gitignore"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "commit", "-m", "init"], check=True, capture_output=True)
    return path


class TestEpicCliDeployWiring:
    def test_top_level_help_lists_deploy(self) -> None:
        proc = _run_epic_cli("--help")
        assert proc.returncode == 0
        assert "deploy" in proc.stdout

    def test_deploy_k8s_values_and_manifests_and_validate(self, tmp_path: Path) -> None:
        values_out = tmp_path / "values.yaml"
        p_val = _run_epic_cli(
            "deploy",
            "k8s",
            "--namespace",
            "swarmcns-cli",
            "--postgres-mode",
            "bundled",
            "--format",
            "values",
            "--output",
            str(values_out),
            "--json",
        )
        assert p_val.returncode == 0, p_val.stderr
        payload_val = json.loads(p_val.stdout)
        assert payload_val["ok"] is True
        assert values_out.is_file()
        assert "swarmcns-cli" in values_out.read_text(encoding="utf-8")

        manifests_out = tmp_path / "manifests.yaml"
        p_man = _run_epic_cli(
            "deploy",
            "k8s",
            "--namespace",
            "swarmcns-cli",
            "--postgres-mode",
            "external",
            "--external-postgres-url",
            "postgresql://app@pg.internal:5432/swarmcns?sslmode=require",
            "--audit",
            "--output",
            str(manifests_out),
            "--json",
        )
        assert p_man.returncode == 0, p_man.stderr
        payload_man = json.loads(p_man.stdout)
        assert payload_man["ok"] is True
        assert payload_man["audit"]["decision"] == "allow_k8s_deploy"

        p_check = _run_epic_cli(
            "deploy",
            "validate",
            "--file",
            str(manifests_out),
            "--namespace",
            "swarmcns-cli",
            "--postgres-mode",
            "external",
            "--json",
        )
        assert p_check.returncode == 0, p_check.stderr
        assert json.loads(p_check.stdout)["decision"] == "allow_k8s_deploy"

        # Hostile manifest via stdin must fail validate.
        bad_yaml = (
            "apiVersion: rbac.authorization.k8s.io/v1\n"
            "kind: ClusterRole\n"
            "metadata:\n"
            "  name: bad\n"
            "rules:\n"
            "  - apiGroups: ['']\n"
            "    resources: ['secrets']\n"
            "    verbs: ['create']\n"
        )
        p_bad = subprocess.run(
            [
                sys.executable,
                str(FRAMEWORK_DIR / "epic.py"),
                "deploy",
                "validate",
                "--file",
                "-",
                "--namespace",
                "swarmcns-cli",
                "--json",
            ],
            input=bad_yaml,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert p_bad.returncode == 1
        bad_res = json.loads(p_bad.stdout)
        assert bad_res["ok"] is False
        assert bad_res["decision"] == "deny_multi_namespace_escape"
        assert bad_res["checks"]["rbac_namespace_only"] is False
        assert bad_res["checks"]["app_secret_readonly_only"] is False

    def test_deploy_init_secrets_via_top_repo_and_rotation(self, tmp_path: Path) -> None:
        repo = _init_git_repo(tmp_path / "cli_sec_repo")
        p1 = _run_epic_cli(
            "--repo",
            str(repo),
            "deploy",
            "init-secrets",
            "--namespace",
            "swarmcns-cli",
            "--mode",
            "k8s-secret",
            "--json",
        )
        assert p1.returncode == 0, p1.stderr
        r1 = json.loads(p1.stdout)
        assert r1["ok"] is True
        assert r1["created"] is True
        assert r1["bootstrap_epoch"] == 1
        assert r1["bearer_token"]

        p2 = _run_epic_cli(
            "deploy",
            "init-secrets",
            "--repo-root",
            str(repo),
            "--namespace",
            "swarmcns-cli",
            "--mode",
            "k8s-secret",
            "--json",
        )
        assert p2.returncode == 0, p2.stderr
        r2 = json.loads(p2.stdout)
        assert r2["created"] is False
        assert r2["rotated"] is False
        assert r2["bootstrap_epoch"] == 1

        p3 = _run_epic_cli(
            "deploy",
            "init-secrets",
            "--repo-root",
            str(repo),
            "--namespace",
            "swarmcns-cli",
            "--mode",
            "k8s-secret",
            "--rotate",
            "--json",
        )
        assert p3.returncode == 0, p3.stderr
        r3 = json.loads(p3.stdout)
        assert r3["rotated"] is True
        assert r3["bootstrap_epoch"] == 2

    def test_deploy_fast_path_skips_heavy_unused_imports(self) -> None:
        code = (
            "import sys; sys.path.insert(0, %r); import epic; "
            "rc = epic.main(['deploy', 'k8s', '--format', 'values']); "
            "assert rc == 0; "
            "assert 'cns_sim' not in sys.modules; "
            "assert 'cns_mcp_http' not in sys.modules"
        ) % str(FRAMEWORK_DIR)
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr


class TestLean4K8sDeployGateMatrix:
    def test_lean_exporter_check_under_optimize(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-O", str(REPO_ROOT / "scripts" / "export_cns_tables_to_lean.py"), "--check"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout

    def test_lean_file_structure_and_import(self) -> None:
        lean_path = REPO_ROOT / "formal" / "lean" / "CnsFormal" / "K8sDeployGateMatrix.lean"
        assert lean_path.is_file()
        text = lean_path.read_text(encoding="utf-8")
        assert "inductive K8sDeployDecision where" in text
        assert "def k8sDeployGateTable" in text
        assert "def evalK8sDeployGateModel" in text
        assert "theorem table_matches_model" in text
        assert not re.search(r"\bsorry\b|\badmit\b|\baxiom\b", text)
        theorems = re.findall(r"^theorem\s+([A-Za-z0-9_]+)", text, re.M)
        assert len(theorems) == 9
        for dec in cns_deploy.K8S_DEPLOY_GATE_DECISIONS:
            assert f"  | {dec}" in text
        # Verify exact 256 match arms exported.
        arms = re.findall(r"^  \| (?:true|false), ", text, re.M)
        assert len(arms) == 256

        root_lean = (REPO_ROOT / "formal" / "lean" / "CnsFormal.lean").read_text(encoding="utf-8")
        assert "import CnsFormal.K8sDeployGateMatrix" in root_lean


class TestTlaK8sSecretBootstrapLock:
    def test_tla_discovery_and_known_registration(self) -> None:
        run_tlc = _load_run_tlc()
        assert "CnsK8sSecretBootstrapLock" in run_tlc.KNOWN_TLA_MODULES
        discovered = [c for c in run_tlc.discover_configs() if c["module"] == "CnsK8sSecretBootstrapLock"]
        assert len(discovered) == 2
        by_exp = {c["expected"]: c for c in discovered}
        assert "pass" in by_exp and by_exp["pass"]["config"].name == "CnsK8sSecretBootstrapLock_Fixed.cfg"
        assert "fail" in by_exp and by_exp["fail"]["config"].name == "CnsK8sSecretBootstrapLock_Buggy.cfg"

        tla_text = (REPO_ROOT / "formal" / "tla" / "CnsK8sSecretBootstrapLock.tla").read_text(encoding="utf-8")
        assert "Models: framework/cns_deploy.py" in tla_text
        assert "PodAttemptMutateSecret(p)" in tla_text
        for inv in ("InvNoConcurrentBootstrapWrite", "InvNoUnrotatedOverwrite", "InvPodNeverMutatesSecret"):
            assert inv in tla_text

    def test_tlc_fixed_and_buggy_when_installed(self) -> None:
        run_tlc = _load_run_tlc()
        if not run_tlc.find_java() or not run_tlc.find_tla2tools_jar():
            pytest.skip("java or tla2tools.jar not available locally")
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "run_tlc.py"),
                "--module",
                "CnsK8sSecretBootstrapLock",
                "--require-tlc",
                "--json",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        data = json.loads(proc.stdout)
        assert data["ok"] is True
        assert len(data["results"]) == 2
        assert all(r["ok"] for r in data["results"])


class TestSimLabK8sSuite:
    def test_run_sim_lab_k8s_suite_direct_and_cli(self) -> None:
        res = cns_sim.run_sim_lab(suite="k8s")
        assert res["suite"] == "k8s"
        assert res["all_passed"] is True, res
        assert res["total_count"] == 1
        assert res["passed_count"] == 1
        assert res["token_cost_usd"] == 0.0
        assert res["scenarios"][0]["id"] == "k8s_portable_deploy_and_security_gates"

        proc = _run_epic_cli("sim-lab", "--suite", "k8s", "--json")
        assert proc.returncode == 0, proc.stderr
        cli_res = json.loads(proc.stdout)
        assert cli_res["all_passed"] is True
        assert cli_res["scenarios"][0]["id"] == "k8s_portable_deploy_and_security_gates"


class TestEpic079Ratchets:
    def _make_minimal_passing_repo(self, tmp_path: Path) -> Path:
        root = tmp_path / "ratchet_repo"
        (root / "framework").mkdir(parents=True)
        (root / "framework" / "cns_deploy.py").write_text("import json\nimport os\n", encoding="utf-8")
        tpl_dir = root / "deploy" / "charts" / "swarmcns" / "templates"
        tpl_dir.mkdir(parents=True)
        (root / "deploy" / "charts" / "swarmcns" / "values.yaml").write_text(
            "runAsNonRoot: true\n"
            "readOnlyRootFilesystem: true\n"
            "allowPrivilegeEscalation: false\n"
            "automountServiceAccountToken: false\n",
            encoding="utf-8",
        )
        (tpl_dir / "rbac.yaml").write_text(
            "apiVersion: rbac.authorization.k8s.io/v1\n"
            "kind: Role\n"
            "rules:\n"
            "  - apiGroups: ['']\n"
            "    resources: ['configmaps']\n"
            "    verbs: ['get', 'list', 'watch']\n",
            encoding="utf-8",
        )
        lean_mod = root / "formal" / "lean" / "CnsFormal" / "K8sDeployGateMatrix.lean"
        lean_mod.parent.mkdir(parents=True)
        lean_mod.write_text("theorem table_matches_model : True := by decide\n", encoding="utf-8")
        (root / "formal" / "lean" / "CnsFormal.lean").write_text(
            "import CnsFormal.K8sDeployGateMatrix\n", encoding="utf-8"
        )
        (root / "scripts").mkdir(parents=True)
        (root / "scripts" / "export_cns_tables_to_lean.py").write_text(
            'FILES = {"CnsFormal/K8sDeployGateMatrix.lean": ""}\n', encoding="utf-8"
        )
        tla_dir = root / "formal" / "tla"
        tla_dir.mkdir(parents=True)
        for sfx in (".tla", "_Fixed.cfg", "_Buggy.cfg"):
            (tla_dir / f"CnsK8sSecretBootstrapLock{sfx}").write_text("", encoding="utf-8")
        (root / "scripts" / "run_tlc.py").write_text(
            'KNOWN_TLA_MODULES = ("CnsK8sSecretBootstrapLock",)\n', encoding="utf-8"
        )
        return root

    def test_real_repo_passes_epic079_ratchet(self) -> None:
        inv = _load_invariants()
        errors: list[str] = []
        inv.check_v220_epic079_k8s_ratchets(errors, repo_root=REPO_ROOT)
        assert errors == []

    def test_negative_network_import_rejected(self, tmp_path: Path) -> None:
        inv = _load_invariants()
        root = self._make_minimal_passing_repo(tmp_path)
        (root / "framework" / "cns_deploy.py").write_text("import urllib.request\n", encoding="utf-8")
        errors: list[str] = []
        inv.check_v220_epic079_k8s_ratchets(errors, repo_root=root)
        assert any("banned network module" in e for e in errors)

    def test_negative_cluster_role_and_secret_write_and_dns_rejected(self, tmp_path: Path) -> None:
        inv = _load_invariants()
        root = self._make_minimal_passing_repo(tmp_path)
        tpl_dir = root / "deploy" / "charts" / "swarmcns" / "templates"
        (tpl_dir / "rbac.yaml").write_text(
            "kind: ClusterRole\n"
            "metadata:\n"
            "  annotations:\n"
            "    external-dns.alpha.kubernetes.io/hostname: x.example.com\n"
            "rules:\n"
            "  - apiGroups: ['']\n"
            "    resources: ['secrets']\n"
            "    verbs: ['get', 'update']\n",
            encoding="utf-8",
        )
        errors: list[str] = []
        inv.check_v220_epic079_k8s_ratchets(errors, repo_root=root)
        assert any("ClusterRole" in e for e in errors)
        assert any("secret write verbs" in e for e in errors)
        assert any("external-dns" in e for e in errors)

    def test_negative_block_style_secret_write_and_rolebinding_clusterrole_rejected(self, tmp_path: Path) -> None:
        inv = _load_invariants()
        root = self._make_minimal_passing_repo(tmp_path)
        tpl_dir = root / "deploy" / "charts" / "swarmcns" / "templates"
        (tpl_dir / "rbac.yaml").write_text(
            "apiVersion: rbac.authorization.k8s.io/v1\n"
            "kind: Role\n"
            "metadata:\n"
            "  name: block-secret-writer\n"
            "rules:\n"
            "  - apiGroups:\n"
            "      - ''\n"
            "    resources:\n"
            "      - secrets/status\n"
            "    verbs:\n"
            "      - get\n"
            "      - patch\n"
            "  - resources:\n"
            "      - secrets\n"
            "    apiGroups: ['']\n"
            "    verbs: ['create']\n"
            "---\n"
            "apiVersion: rbac.authorization.k8s.io/v1\n"
            "kind: RoleBinding\n"
            "metadata:\n"
            "  name: esc-rb\n"
            "roleRef:\n"
            "  apiGroup: rbac.authorization.k8s.io\n"
            "  kind: clusterrole\n"
            "  name: admin\n"
            "---\n"
            "apiVersion: rbac.authorization.k8s.io/v1\n"
            "kind: RoleBinding\n"
            "metadata:\n"
            "  name: esc-rb-flow\n"
            "roleRef: {apiGroup: rbac.authorization.k8s.io, kind: ClusterRole, name: edit}\n",
            encoding="utf-8",
        )
        errors: list[str] = []
        inv.check_v220_epic079_k8s_ratchets(errors, repo_root=root)
        secret_errs = [e for e in errors if "secret write verbs" in e]
        rb_errs = [e for e in errors if "roleRef.kind: ClusterRole" in e]
        assert len(secret_errs) == 2, f"Expected 2 secret write errors, got {errors}"
        assert len(rb_errs) == 2, f"Expected 2 RoleBinding->ClusterRole errors, got {errors}"

    def test_negative_external_secret_cluster_secret_store_rejected(self, tmp_path: Path) -> None:
        inv = _load_invariants()
        root = self._make_minimal_passing_repo(tmp_path)
        tpl_dir = root / "deploy" / "charts" / "swarmcns" / "templates"
        (tpl_dir / "external-secret.yaml").write_text(
            "apiVersion: external-secrets.io/v1beta1\n"
            "kind: ExternalSecret\n"
            "metadata:\n"
            "  name: es-block\n"
            "spec:\n"
            "  secretStoreRef:\n"
            "    name: global-store\n"
            "    kind: ClusterSecretStore\n"
            "---\n"
            "apiVersion: external-secrets.io/v1beta1\n"
            "kind: ExternalSecret\n"
            "metadata:\n"
            "  name: es-flow\n"
            "spec:\n"
            "  secretStoreRef: {name: global-store, kind: clustersecretstore}\n",
            encoding="utf-8",
        )
        errors: list[str] = []
        inv.check_v220_epic079_k8s_ratchets(errors, repo_root=root)
        es_errs = [e for e in errors if "secretStoreRef.kind: ClusterSecretStore" in e]
        assert len(es_errs) == 2, f"Expected 2 ClusterSecretStore errors, got {errors}"

    def test_r1_p0_1_doctor_doc19_priv05_info_severity_does_not_fail_strict(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import cns_doctor
        import cns_privacy

        repo = _init_git_repo(tmp_path / "doc19_repo")
        monkeypatch.setattr(
            cns_privacy,
            "check_privacy",
            lambda root, strict=False: {
                "findings": [
                    {
                        "code": "PRIV-05",
                        "severity": "info",
                        "path": "deploy/charts/swarmcns/templates/deployment.yaml",
                        "reason": "Template YAML cannot be parsed before rendering.",
                    },
                    {
                        "code": "PRIV-05",
                        "severity": "MYSTERY_VALUE",
                        "path": "leaked.yaml",
                        "reason": "Unknown severity clamps to error.",
                    },
                ]
            },
        )
        findings, _applied, summary = cns_doctor._scan_governance_and_ledger_hygiene_doc19(repo)
        assert summary["priv05_leaks"] == 1
        by_path = {f["path"]: f for f in findings}
        info_f = by_path["deploy/charts/swarmcns/templates/deployment.yaml"]
        assert info_f["severity"] == "info"
        assert info_f["category"] == "template_yaml_info"
        err_f = by_path["leaked.yaml"]
        assert err_f["severity"] == "error"
        assert err_f["category"] == "private_department_leak"

    def test_negative_unhardened_values_rejected(self, tmp_path: Path) -> None:
        inv = _load_invariants()
        root = self._make_minimal_passing_repo(tmp_path)
        (root / "deploy" / "charts" / "swarmcns" / "values.yaml").write_text(
            "runAsNonRoot: false\n"
            "readOnlyRootFilesystem: false\n"
            "allowPrivilegeEscalation: true\n"
            "automountServiceAccountToken: true\n",
            encoding="utf-8",
        )
        errors: list[str] = []
        inv.check_v220_epic079_k8s_ratchets(errors, repo_root=root)
        assert any("runAsNonRoot: false" in e for e in errors)
        assert any("readOnlyRootFilesystem: false" in e for e in errors)
        assert any("allowPrivilegeEscalation: true" in e for e in errors)
        assert any("automountServiceAccountToken: true" in e for e in errors)

    def test_negative_missing_lean_and_tla_rejected(self, tmp_path: Path) -> None:
        inv = _load_invariants()
        root = self._make_minimal_passing_repo(tmp_path)
        os.unlink(root / "formal" / "lean" / "CnsFormal" / "K8sDeployGateMatrix.lean")
        os.unlink(root / "formal" / "tla" / "CnsK8sSecretBootstrapLock_Buggy.cfg")
        errors: list[str] = []
        inv.check_v220_epic079_k8s_ratchets(errors, repo_root=root)
        assert any("K8sDeployGateMatrix.lean" in e for e in errors)
        assert any("CnsK8sSecretBootstrapLock_Buggy.cfg" in e for e in errors)
