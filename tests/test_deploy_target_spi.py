"""Tests for the pluggable DeployTarget SPI, CLI wiring, Lean 4 #132, and Sim-Lab #35."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
for _p in (REPO_ROOT, FRAMEWORK_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_deploy  # noqa: E402
import cns_deploy_spi  # noqa: E402
import cns_sim  # noqa: E402


BANNED_NETWORK_MODULES = frozenset(
    {
        "urllib",
        "urllib3",
        "http",
        "https",
        "socket",
        "ssl",
        "requests",
        "httpx",
        "aiohttp",
        "websocket",
        "websockets",
    }
)


class _DummyTarget:
    def __init__(
        self,
        name: str = "dummy",
        *,
        capabilities: frozenset[str] = frozenset({"validate", "provision", "status", "teardown"}),
        egress_policy: str = "none",
        secret_isolation: str = "readonly_mount",
        fail_with: Exception | None = None,
    ) -> None:
        self.name = name
        self.capabilities = capabilities
        self.egress_policy = egress_policy
        self.secret_isolation = secret_isolation
        self.fail_with = fail_with
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def provision(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(("provision", dict(spec)))
        if self.fail_with is not None:
            raise self.fail_with
        return {"ok": True, "target": self.name, "op": "provision"}

    def validate(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(("validate", dict(spec)))
        if self.fail_with is not None:
            raise self.fail_with
        return {"ok": True, "target": self.name, "op": "validate"}

    def status(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(("status", dict(spec)))
        if self.fail_with is not None:
            raise self.fail_with
        return {"ok": True, "target": self.name, "op": "status"}

    def teardown(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(("teardown", dict(spec)))
        if self.fail_with is not None:
            raise self.fail_with
        return {"ok": True, "target": self.name, "op": "teardown"}


class _FakeEntryPoint:
    def __init__(self, name: str, obj: Any) -> None:
        self.name = name
        self._obj = obj

    def load(self) -> Any:
        if isinstance(self._obj, Exception):
            raise self._obj
        return self._obj


@pytest.fixture(autouse=True)
def _clean_custom_targets():
    cns_deploy_spi.clear_custom_deploy_targets()
    yield
    cns_deploy_spi.clear_custom_deploy_targets()


class TestZeroNetworkImports:
    @pytest.mark.parametrize("filename", ["cns_deploy_spi.py", "cns_deploy.py"])
    def test_no_banned_network_imports(self, filename: str) -> None:
        path = FRAMEWORK_DIR / filename
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    assert top not in BANNED_NETWORK_MODULES, f"{filename}:{node.lineno} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                assert top not in BANNED_NETWORK_MODULES, f"{filename}:{node.lineno} imports from {node.module}"


class TestDeployTargetContractAndValidation:
    def test_protocol_and_valid_target(self) -> None:
        target = _DummyTarget("cloudflare-computer", egress_policy="allowlist", secret_isolation="external_vault")
        assert isinstance(target, cns_deploy_spi.DeployTarget)
        desc = cns_deploy_spi.validate_deploy_target(target)
        assert desc.name == "cloudflare-computer"
        assert desc.egress_policy == "allowlist"
        assert desc.secret_isolation == "external_vault"
        assert desc.operations == cns_deploy_spi.VALID_DEPLOY_OPERATIONS

    @pytest.mark.parametrize(
        "bad_name",
        ["", "UPPER", "../escape", "bad name", "-leading", "a" * 65],
    )
    def test_invalid_target_names_rejected(self, bad_name: str) -> None:
        with pytest.raises(ValueError, match="DeployTarget.name"):
            cns_deploy_spi.validate_deploy_target(_DummyTarget(name=bad_name))

    def test_invalid_capabilities_rejected(self) -> None:
        with pytest.raises(ValueError, match="not a bare string"):
            cns_deploy_spi.validate_deploy_target(_DummyTarget(capabilities="validate"))  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="must not be empty"):
            cns_deploy_spi.validate_deploy_target(_DummyTarget(capabilities=frozenset()))
        with pytest.raises(ValueError, match="invalid capability"):
            cns_deploy_spi.validate_deploy_target(_DummyTarget(capabilities=frozenset({"BAD CAP!"})))

    def test_invalid_egress_or_secret_isolation_rejected(self) -> None:
        with pytest.raises(ValueError, match="egress_policy"):
            cns_deploy_spi.validate_deploy_target(_DummyTarget(egress_policy="wild-west"))
        with pytest.raises(ValueError, match="secret_isolation"):
            cns_deploy_spi.validate_deploy_target(_DummyTarget(secret_isolation="magic"))

    def test_missing_method_rejected(self) -> None:
        class _Incomplete:
            name = "incomplete"
            capabilities = frozenset({"validate"})
            egress_policy = "none"
            secret_isolation = "readonly_mount"

            def validate(self, spec: Mapping[str, Any]) -> dict[str, Any]:
                return {"ok": True}

        with pytest.raises(ValueError, match="missing callable method"):
            cns_deploy_spi.validate_deploy_target(_Incomplete())


class TestEvaluateDeployTargetGateExhaustive:
    def test_all_64_states_and_priority_order(self) -> None:
        seen_decisions: set[str] = set()
        count = 0
        for reg in (False, True):
            for posture in (False, True):
                for priv06 in (False, True):
                    for egress in (False, True):
                        for secret in (False, True):
                            for op_ok in (False, True):
                                count += 1
                                dec = cns_deploy_spi.evaluate_deploy_target_gate(
                                    reg, posture, priv06, egress, secret, op_ok
                                )
                                seen_decisions.add(dec)
                                if not reg:
                                    assert dec == "deny_unregistered_target"
                                elif not posture:
                                    assert dec == "deny_invalid_posture"
                                elif not priv06:
                                    assert dec == "deny_priv06_violation"
                                elif not egress:
                                    assert dec == "deny_egress_policy"
                                elif not secret:
                                    assert dec == "deny_secret_isolation"
                                elif not op_ok:
                                    assert dec == "deny_unsupported_operation"
                                else:
                                    assert dec == "allow_deploy_target"
        assert count == 64
        assert seen_decisions == set(cns_deploy_spi.DEPLOY_TARGET_GATE_DECISIONS)

    def test_helper_classifiers_fail_closed(self) -> None:
        assert cns_deploy_spi.is_posture_valid("private_team") is True
        assert cns_deploy_spi.is_posture_valid("unknown") is False
        assert cns_deploy_spi.is_posture_priv06_safe("public", contains_private_data=True) is False
        assert cns_deploy_spi.is_posture_priv06_safe("private_may_publish", contains_private_data=True) is False
        assert cns_deploy_spi.is_posture_priv06_safe("private_team", target_is_public=True, contains_private_data=True) is False
        assert cns_deploy_spi.is_posture_priv06_safe("private_team", contains_private_data=True) is True
        assert cns_deploy_spi.is_posture_priv06_safe("local_only", contains_private_data=True) is True
        assert cns_deploy_spi.is_posture_priv06_safe("public", contains_private_data=False) is True

        assert cns_deploy_spi.is_egress_policy_allowed("none") is True
        assert cns_deploy_spi.is_egress_policy_allowed("allowlist") is True
        assert cns_deploy_spi.is_egress_policy_allowed("scoped_https") is False
        assert cns_deploy_spi.is_egress_policy_allowed("scoped_https", allow_scoped_https=True) is True
        assert cns_deploy_spi.is_egress_policy_allowed("unrestricted") is False
        assert cns_deploy_spi.is_egress_policy_allowed("unrestricted", allow_scoped_https=True) is False
        assert cns_deploy_spi.is_egress_policy_allowed("unrestricted", allow_unrestricted=True) is True
        assert cns_deploy_spi.is_egress_policy_allowed("bogus") is False

        assert cns_deploy_spi.is_secret_isolation_allowed("readonly_mount") is True
        assert cns_deploy_spi.is_secret_isolation_allowed("env_secret_ref") is True
        assert cns_deploy_spi.is_secret_isolation_allowed("external_vault") is True
        assert cns_deploy_spi.is_secret_isolation_allowed("shared_plaintext") is False
        assert cns_deploy_spi.is_secret_isolation_allowed("unknown") is False


class TestRegistryAndEntryPointDiscovery:
    def test_builtin_k8s_registered_and_protected(self) -> None:
        listed = cns_deploy_spi.list_deploy_targets(include_entry_points=False)
        by_name = {item["name"]: item for item in listed}
        assert "k8s" in by_name
        assert by_name["k8s"]["source"] == "builtin"
        assert by_name["k8s"]["egress_policy"] == "none"
        assert by_name["k8s"]["secret_isolation"] == "readonly_mount"

        with pytest.raises(ValueError, match="cannot shadow built-in"):
            cns_deploy_spi.register_deploy_target(_DummyTarget("k8s"))
        with pytest.raises(ValueError, match="cannot unregister built-in"):
            cns_deploy_spi.unregister_deploy_target("k8s")

    def test_custom_registration_and_unregister(self) -> None:
        fly = _DummyTarget("fly-io", egress_policy="allowlist", secret_isolation="env_secret_ref")
        desc = cns_deploy_spi.register_deploy_target(fly)
        assert desc.name == "fly-io"
        assert desc.source == "custom"
        assert cns_deploy_spi.get_deploy_target("fly-io", include_entry_points=False) is fly
        with pytest.raises(ValueError, match="already registered"):
            cns_deploy_spi.register_deploy_target(fly)
        assert cns_deploy_spi.unregister_deploy_target("fly-io") is True
        assert cns_deploy_spi.unregister_deploy_target("fly-io") is False

    def test_entry_point_discovery_resilience_and_shadow_blocking(self) -> None:
        ep_instance = _DummyTarget("railway", egress_policy="allowlist", secret_isolation="env_secret_ref")
        ep_factory = _DummyTarget("modal", egress_policy="allowlist", secret_isolation="external_vault")
        ep_shadow = _DummyTarget("k8s")
        ep_collide = _DummyTarget("railway")

        def loader(group: str) -> list[_FakeEntryPoint]:
            assert group == cns_deploy_spi.DEPLOY_TARGET_ENTRY_POINT_GROUP
            return [
                _FakeEntryPoint("railway-ep", ep_instance),
                _FakeEntryPoint("modal-ep", lambda: ep_factory),
                _FakeEntryPoint("bad-load", RuntimeError("boom")),
                _FakeEntryPoint("bad-target", object()),
                _FakeEntryPoint("shadow-k8s", ep_shadow),
                _FakeEntryPoint("dup-railway", ep_collide),
            ]

        targets, sources, diags = cns_deploy_spi.discover_deploy_targets_with_diagnostics(
            include_entry_points=True,
            entry_points_loader=loader,
        )
        assert sources["k8s"] == "builtin"
        assert targets["railway"] is ep_instance
        assert sources["railway"] == "entry_point:railway-ep"
        assert targets["modal"] is ep_factory
        assert sources["modal"] == "entry_point:modal-ep"
        assert len(diags) == 4
        diag_names = {d["entry_point"] for d in diags}
        assert diag_names == {"bad-load", "bad-target", "shadow-k8s", "dup-railway"}


class TestDispatchAndK8sBuiltinWrapper:
    def test_k8s_lifecycle_offline(self, tmp_path: Path) -> None:
        out = tmp_path / "k8s-out.yaml"
        val_res = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "validate",
            {"namespace": "swarmcns-test", "postgres_mode": "bundled"},
            include_entry_points=False,
        )
        assert val_res["ok"] is True
        assert val_res["decision"] == "allow_deploy_target"
        assert val_res["result"]["decision"] == "allow_k8s_deploy"

        prov_res = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "provision",
            {"namespace": "swarmcns-test", "format": "manifests", "output_path": str(out), "audit": True},
            include_entry_points=False,
        )
        assert prov_res["ok"] is True
        assert out.is_file()
        assert "swarmcns-test" in out.read_text(encoding="utf-8")

        values_res = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "provision",
            {"namespace": "swarmcns-test", "format": "values"},
            include_entry_points=False,
        )
        assert values_res["ok"] is True
        assert "swarmcns-test" in values_res["result"]["content"]

        status_res = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "status",
            {"namespace": "swarmcns-test", "output_path": str(out)},
            include_entry_points=False,
        )
        assert status_res["ok"] is True
        assert status_res["result"]["artifact_exists"] is True
        assert status_res["result"]["live_cluster_queried"] is False

        td_res = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "teardown",
            {"namespace": "swarmcns-test"},
            include_entry_points=False,
        )
        assert td_res["ok"] is False
        assert td_res["decision"] == "allow_deploy_target"
        assert td_res["result"]["supported"] is False

    def test_k8s_llm_egress_requires_scoped_opt_in(self) -> None:
        denied = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "provision",
            {"namespace": "swarmcns-test", "allow_llm_https_egress": True},
            allow_scoped_https=False,
            include_entry_points=False,
        )
        assert denied["ok"] is False
        assert denied["decision"] == "deny_egress_policy"

        allowed = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "provision",
            {"namespace": "swarmcns-test", "allow_llm_https_egress": True},
            allow_scoped_https=True,
            include_entry_points=False,
        )
        assert allowed["ok"] is True
        assert allowed["egress_policy"] == "scoped_https"

    def test_denied_gates_never_invoke_target_methods(self) -> None:
        safe = _DummyTarget("safe-t")
        plain = _DummyTarget("plain-t", secret_isolation="shared_plaintext")
        wide = _DummyTarget("wide-t", egress_policy="unrestricted")
        for t in (safe, plain, wide):
            cns_deploy_spi.register_deploy_target(t)

        r1 = cns_deploy_spi.dispatch_deploy_target(
            "safe-t", "provision", {}, posture="public", contains_private_data=True, include_entry_points=False
        )
        assert r1["decision"] == "deny_priv06_violation"

        r2 = cns_deploy_spi.dispatch_deploy_target(
            "plain-t", "provision", {}, posture="private_team", include_entry_points=False
        )
        assert r2["decision"] == "deny_secret_isolation"

        r3 = cns_deploy_spi.dispatch_deploy_target(
            "wide-t", "provision", {}, posture="private_team", include_entry_points=False
        )
        assert r3["decision"] == "deny_egress_policy"

        r4 = cns_deploy_spi.dispatch_deploy_target(
            "safe-t", "destroy", {}, posture="private_team", include_entry_points=False
        )
        assert r4["decision"] == "deny_unsupported_operation"

        assert safe.calls == []
        assert plain.calls == []
        assert wide.calls == []

    def test_adapter_exception_fails_loudly(self) -> None:
        boom = _DummyTarget("boom-t", fail_with=RuntimeError("adapter boom"))
        cns_deploy_spi.register_deploy_target(boom)
        res = cns_deploy_spi.dispatch_deploy_target(
            "boom-t", "provision", {}, include_entry_points=False
        )
        assert res["ok"] is False
        assert res["decision"] == "allow_deploy_target"
        assert "adapter boom" in res["error"]


class TestCliDeployTargetsAndRun:
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(FRAMEWORK_DIR / "epic.py"), *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_cli_targets_and_run_and_backwards_compat(self, tmp_path: Path) -> None:
        p_t = self._run_cli("deploy", "targets", "--no-entry-points", "--json")
        assert p_t.returncode == 0, p_t.stderr
        t_data = json.loads(p_t.stdout)
        assert t_data["ok"] is True
        assert t_data["entry_point_group"] == "swarmcns.deploy_targets"
        assert any(t["name"] == "k8s" and t["source"] == "builtin" for t in t_data["targets"])

        p_val = self._run_cli(
            "deploy",
            "run",
            "--target",
            "k8s",
            "--op",
            "validate",
            "--namespace",
            "swarmcns-cli",
            "--no-entry-points",
            "--json",
        )
        assert p_val.returncode == 0, p_val.stderr
        assert json.loads(p_val.stdout)["decision"] == "allow_deploy_target"

        p_deny = self._run_cli(
            "deploy",
            "run",
            "--target",
            "missing-cloud",
            "--op",
            "validate",
            "--no-entry-points",
            "--json",
        )
        assert p_deny.returncode == 2
        assert json.loads(p_deny.stdout)["decision"] == "deny_unregistered_target"

        p_priv = self._run_cli(
            "deploy",
            "run",
            "--target",
            "k8s",
            "--op",
            "provision",
            "--posture",
            "public",
            "--contains-private-data",
            "--no-entry-points",
            "--json",
        )
        assert p_priv.returncode == 2
        assert json.loads(p_priv.stdout)["decision"] == "deny_priv06_violation"

        # Backwards-compat: existing `cns deploy k8s` still works directly.
        out_vals = tmp_path / "vals.yaml"
        p_k8s = self._run_cli(
            "deploy",
            "k8s",
            "--namespace",
            "swarmcns-cli",
            "--format",
            "values",
            "--output",
            str(out_vals),
            "--json",
        )
        assert p_k8s.returncode == 0, p_k8s.stderr
        assert out_vals.is_file()

        # Direct main_deploy smoke check for text output of `targets`.
        assert cns_deploy.main_deploy(["targets", "--no-entry-points"]) == 0


class TestLean4AndSimLabDeploySpi:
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
        lean_path = REPO_ROOT / "formal" / "lean" / "CnsFormal" / "DeployTargetGateMatrix.lean"
        assert lean_path.is_file()
        text = lean_path.read_text(encoding="utf-8")
        assert "inductive DeployTargetDecision where" in text
        assert "def deployTargetGateTable" in text
        assert "def evalDeployTargetGateModel" in text
        assert "theorem table_matches_model" in text
        assert not re.search(r"\bsorry\b|\badmit\b|\baxiom\b", text)
        theorems = re.findall(r"^theorem\s+([A-Za-z0-9_]+)", text, re.M)
        assert len(theorems) == 7
        for dec in cns_deploy_spi.DEPLOY_TARGET_GATE_DECISIONS:
            assert f"  | {dec}" in text
        arms = re.findall(r"^  \| (?:true|false), ", text, re.M)
        assert len(arms) == 64

        root_lean = (REPO_ROOT / "formal" / "lean" / "CnsFormal.lean").read_text(encoding="utf-8")
        assert "import CnsFormal.DeployTargetGateMatrix" in root_lean

    def test_sim_lab_deploy_spi_direct_and_cli(self) -> None:
        res = cns_sim.run_sim_lab(suite="deploy_spi")
        assert res["suite"] == "deploy_spi"
        assert res["all_passed"] is True, res
        assert res["total_count"] == 1
        assert res["passed_count"] == 1
        assert res["token_cost_usd"] == 0.0
        assert res["scenarios"][0]["id"] == "deploy_target_spi_and_gates"

        proc = subprocess.run(
            [sys.executable, str(FRAMEWORK_DIR / "epic.py"), "sim-lab", "--suite", "deploy_spi", "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        cli_res = json.loads(proc.stdout)
        assert cli_res["all_passed"] is True
        assert cli_res["scenarios"][0]["id"] == "deploy_target_spi_and_gates"


class TestVerifierHardeningRegressions:
    """Regressions for Cold Cross-Model @verifier P1-1, P1-2, and P1-3 findings."""

    def test_p1_1_default_posture_is_fail_closed_private_may_publish(self) -> None:
        res = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "validate",
            {"namespace": "swarmcns"},
            contains_private_data=True,
            include_entry_points=False,
        )
        assert res["ok"] is False
        assert res["decision"] == "deny_priv06_violation"
        assert res["checks"]["priv06_safe"] is False

        proc = subprocess.run(
            [
                sys.executable,
                str(FRAMEWORK_DIR / "epic.py"),
                "deploy",
                "run",
                "--target",
                "k8s",
                "--op",
                "validate",
                "--contains-private-data",
                "--no-entry-points",
                "--json",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode == 2
        payload = json.loads(proc.stdout)
        assert payload["decision"] == "deny_priv06_violation"
        assert payload["checks"]["priv06_safe"] is False

    def test_p1_2_entry_point_batch_atomicity_and_mutated_custom_quarantine(self) -> None:
        class _ValidTarget:
            def __init__(self, name: str) -> None:
                self.name = name
                self.capabilities = frozenset({"validate"})
                self.egress_policy = "none"
                self.secret_isolation = "readonly_mount"

            def validate(self, spec: dict) -> dict:
                return {"ok": True}

            def provision(self, spec: dict) -> dict:
                return {"ok": True}

            def status(self, spec: dict) -> dict:
                return {"ok": True}

            def teardown(self, spec: dict) -> dict:
                return {"ok": True}

        class _BatchShadowEP:
            name = "batch_shadow"

            def load(self):
                return [_ValidTarget("leaked-target"), _ValidTarget("k8s")]

        targets, _sources, diags = cns_deploy_spi.discover_deploy_targets_with_diagnostics(
            include_entry_points=True,
            entry_points_loader=lambda _g: [_BatchShadowEP()],
        )
        assert "leaked-target" not in targets
        assert any(d["entry_point"] == "batch_shadow" for d in diags)

        mut = _ValidTarget("mut-target")
        cns_deploy_spi.register_deploy_target(mut)
        try:
            mut.egress_policy = "invalid_mutated_policy"
            listed = cns_deploy_spi.list_deploy_targets(include_entry_points=False)
            assert all(item["name"] != "mut-target" for item in listed)
            t2, _s2, d2 = cns_deploy_spi.discover_deploy_targets_with_diagnostics(
                include_entry_points=False
            )
            assert "mut-target" not in t2
            assert any(d["entry_point"] == "custom:mut-target" for d in d2)
        finally:
            cns_deploy_spi.unregister_deploy_target("mut-target")

    def test_p1_3_strict_bool_replicas_and_k8s_only_egress_flag(self) -> None:
        # String "false" must NOT enable scoped_https egress
        res_false = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "provision",
            {"namespace": "swarmcns", "allow_llm_https_egress": "false"},
            include_entry_points=False,
        )
        assert res_false["ok"] is True
        assert res_false["egress_policy"] == "none"

        # Invalid bool string fails closed on egress gate
        res_bad_bool = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "provision",
            {"namespace": "swarmcns", "allow_llm_https_egress": "maybe"},
            include_entry_points=False,
        )
        assert res_bad_bool["ok"] is False
        assert res_bad_bool["decision"] == "deny_egress_policy"

        # replicas=0 and replicas=False must NOT silently coerce to 1
        res_zero = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "validate",
            {"namespace": "swarmcns", "replicas": 0},
            include_entry_points=False,
        )
        assert res_zero["ok"] is False
        assert "error" in res_zero

        res_bool_rep = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "validate",
            {"namespace": "swarmcns", "replicas": True},
            include_entry_points=False,
        )
        assert res_bool_rep["ok"] is False
        assert "error" in res_bool_rep

        # --allow-llm-https-egress must NOT grant allow_scoped_https to non-k8s targets
        class _ScopedThirdParty:
            name = "thirdparty-scoped"
            capabilities = frozenset({"validate"})
            egress_policy = "scoped_https"
            secret_isolation = "external_vault"

            def validate(self, spec: dict) -> dict:
                return {"ok": True}

            def provision(self, spec: dict) -> dict:
                return {"ok": True}

            def status(self, spec: dict) -> dict:
                return {"ok": True}

            def teardown(self, spec: dict) -> dict:
                return {"ok": True}

        cns_deploy_spi.register_deploy_target(_ScopedThirdParty())
        try:
            import cns_deploy as cns_deploy_mod

            rc = cns_deploy_mod.main_deploy(
                [
                    "run",
                    "--target",
                    "thirdparty-scoped",
                    "--op",
                    "validate",
                    "--allow-llm-https-egress",
                    "--no-entry-points",
                    "--json",
                ]
            )
            assert rc == 2
        finally:
            cns_deploy_spi.unregister_deploy_target("thirdparty-scoped")

    def test_k8s_target_per_component_image_tags_and_sslmode_defaults(self) -> None:
        prov_vals = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "provision",
            {
                "namespace": "spi-tags",
                "format": "values",
                "image_tag": "2.40.0",
                "mcp_image_tag": "2.41.0",
                "steward_image_tag": "2.42.0",
                "custodian_image_tag": "2.43.0",
            },
            include_entry_points=False,
        )
        assert prov_vals["ok"] is True
        content = prov_vals["result"]["content"]
        assert "2.41.0" in content
        assert "2.42.0" in content
        assert "2.43.0" in content
        assert "sslMode: disable" in content

        val_res = cns_deploy_spi.dispatch_deploy_target(
            "k8s",
            "validate",
            {
                "namespace": "spi-tags",
                "image_tag": "2.40.0",
                "custodian_image_tag": "2.43.0",
            },
            include_entry_points=False,
        )
        assert val_res["ok"] is True
        assert val_res["result"]["decision"] == "allow_k8s_deploy"

        # CLI `cns deploy run` forwards per-component image tag flags.
        rc = cns_deploy.main_deploy(
            [
                "run",
                "--target",
                "k8s",
                "--op",
                "provision",
                "--namespace",
                "spi-tags",
                "--format",
                "values",
                "--image-tag",
                "2.50.0",
                "--mcp-image-tag",
                "2.51.0",
                "--steward-image-tag",
                "2.52.0",
                "--custodian-image-tag",
                "2.53.0",
                "--no-entry-points",
                "--json",
            ]
        )
        assert rc == 0
