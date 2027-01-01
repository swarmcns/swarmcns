"""Regression tests for DEC-02-04: K8s operator key selector and opt-in scoped HTTPS egress."""

from __future__ import annotations

import ast
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
CHART_DIR = REPO_ROOT / "deploy" / "charts" / "swarmcns"
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_deploy  # noqa: E402


def _load_docs(rendered: str) -> list[dict[str, Any]]:
    return [doc for doc in yaml.safe_load_all(rendered) if isinstance(doc, dict)]


def _dump_docs(docs: list[dict[str, Any]]) -> str:
    return yaml.safe_dump_all(docs, sort_keys=False)


def _netpol_docs(rendered: str) -> list[dict[str, Any]]:
    return [doc for doc in _load_docs(rendered) if doc.get("kind") == "NetworkPolicy"]


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
    (path / ".gitignore").write_text(".cns-local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", ".gitignore"], check=True)
    return path


class TestAmbientEnvIsolationAndStaticAudit:
    def test_cns_deploy_never_reads_os_environ(self) -> None:
        src = (FRAMEWORK_DIR / "cns_deploy.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("environ", "getenv"):
                if isinstance(node.value, ast.Name) and node.value.id == "os":
                    pytest.fail(
                        f"framework/cns_deploy.py:{node.lineno} must not access os.{node.attr}"
                    )

    def test_ambient_env_keys_are_never_harvested(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        sentinel_a = "SENTINEL_AMBIENT_KEY_ALPHA_DO_NOT_COPY"
        sentinel_b = "SENTINEL_AMBIENT_KEY_BETA_DO_NOT_COPY"
        monkeypatch.setenv("GEMINI_API_KEY", sentinel_a)
        monkeypatch.setenv("CAMPAIGNS_LLM_API_KEY", sentinel_b)
        monkeypatch.setenv("CUSTOM_PROVIDER_KEY", "SENTINEL_AMBIENT_CUSTOM")

        res = cns_deploy.init_k8s_secrets(tmp_path, namespace="ns-iso", mode="k8s-secret")
        assert res["ok"] is True
        assert res["llm_key_names"] == []
        out_file = Path(res["output_path"])
        raw = out_file.read_text(encoding="utf-8")
        assert sentinel_a not in raw
        assert sentinel_b not in raw
        assert "GEMINI_API_KEY" not in raw
        assert "CAMPAIGNS_LLM_API_KEY" not in raw
        assert "SENTINEL_AMBIENT_CUSTOM" not in raw

        # k8s-secret mode with --llm-key-name but no explicit file MUST fail loudly
        # even though the variable exists in os.environ.
        with pytest.raises(ValueError, match="ambient environment variables are never harvested"):
            cns_deploy.init_k8s_secrets(
                tmp_path,
                namespace="ns-iso-named",
                mode="k8s-secret",
                llm_key_names=["GEMINI_API_KEY"],
            )

        # external-secrets mode emits placeholders only and never copies ambient values.
        es_res = cns_deploy.init_k8s_secrets(
            tmp_path,
            namespace="ns-es-iso",
            mode="external-secrets",
            llm_key_names=["GEMINI_API_KEY", "CAMPAIGNS_LLM_API_KEY"],
        )
        es_raw = Path(es_res["output_path"]).read_text(encoding="utf-8")
        assert sentinel_a not in es_raw
        assert sentinel_b not in es_raw
        es_docs = _load_docs(es_raw)
        assert len(es_docs) == 4
        es_by_name = {d["metadata"]["name"]: d for d in es_docs}
        for llm_sec_name in ("swarmcns-secrets-mcp", "swarmcns-secrets-campaigns"):
            secret_keys = [entry["secretKey"] for entry in es_by_name[llm_sec_name]["spec"]["data"]]
            assert "GEMINI_API_KEY" in secret_keys
            assert "CAMPAIGNS_LLM_API_KEY" in secret_keys
        for iso_sec_name in ("swarmcns-secrets-enclaves", "swarmcns-secrets-postgres"):
            secret_keys = [entry["secretKey"] for entry in es_by_name[iso_sec_name]["spec"]["data"]]
            assert "GEMINI_API_KEY" not in secret_keys
            assert "CAMPAIGNS_LLM_API_KEY" not in secret_keys

        captured = capsys.readouterr()
        assert sentinel_a not in captured.out + captured.err
        assert sentinel_b not in captured.out + captured.err


class TestOperatorLlmKeyFlags:
    def test_llm_env_file_repeatable_and_comma_separated_zero_echo(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        secret_g = "test-gemini-value-987654"
        secret_c = "test-campaigns-value-123456"
        secret_ignored = "should-not-be-copied-000"
        env_file = tmp_path / "operator.env"
        env_file.write_text(
            "\n".join(
                [
                    "# Operator-managed LLM keys",
                    f'export GEMINI_API_KEY="{secret_g}"',
                    f"CAMPAIGNS_LLM_API_KEY='{secret_c}'",
                    f"UNRELATED_KEY={secret_ignored}",
                    "debug=true",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        # Repeatable --llm-key-name via CLI (--json mode).
        rc = cns_deploy.main_deploy(
            [
                "init-secrets",
                "--repo-root",
                str(tmp_path),
                "--namespace",
                "team-env",
                "--llm-env-file",
                str(env_file),
                "--llm-key-name",
                "GEMINI_API_KEY",
                "--llm-key-name",
                "CAMPAIGNS_LLM_API_KEY",
                "--json",
            ]
        )
        assert rc == 0
        captured_json = capsys.readouterr()
        payload = json.loads(captured_json.out)
        assert payload["ok"] is True
        assert payload["llm_key_names"] == ["GEMINI_API_KEY", "CAMPAIGNS_LLM_API_KEY"]
        assert secret_g not in captured_json.out + captured_json.err
        assert secret_c not in captured_json.out + captured_json.err
        assert secret_ignored not in captured_json.out + captured_json.err

        out_path = Path(payload["output_path"])
        assert stat.S_IMODE(out_path.lstat().st_mode) == 0o600
        docs = _load_docs(out_path.read_text(encoding="utf-8"))
        assert len(docs) == 4
        by_name = {d["metadata"]["name"]: d for d in docs}
        for llm_sec_name in ("swarmcns-secrets-mcp", "swarmcns-secrets-campaigns"):
            sd = by_name[llm_sec_name]["stringData"]
            assert sd["GEMINI_API_KEY"] == secret_g
            assert sd["CAMPAIGNS_LLM_API_KEY"] == secret_c
            assert "UNRELATED_KEY" not in sd
        for iso_sec_name in ("swarmcns-secrets-enclaves", "swarmcns-secrets-postgres"):
            sd = by_name[iso_sec_name]["stringData"]
            assert "GEMINI_API_KEY" not in sd
            assert "CAMPAIGNS_LLM_API_KEY" not in sd
            assert "UNRELATED_KEY" not in sd
        assert secret_ignored not in out_path.read_text(encoding="utf-8")

        state_raw = (out_path.parent / ".bootstrap_state.json").read_text(encoding="utf-8")
        state = json.loads(state_raw)
        assert state["llm_key_names"] == ["GEMINI_API_KEY", "CAMPAIGNS_LLM_API_KEY"]
        assert secret_g not in state_raw
        assert secret_c not in state_raw

        # Comma-separated --llm-key-name via CLI (human text mode).
        rc2 = cns_deploy.main_deploy(
            [
                "init-secrets",
                "--repo-root",
                str(tmp_path),
                "--namespace",
                "team-csv",
                "--llm-env-file",
                str(env_file),
                "--llm-key-name",
                "GEMINI_API_KEY,CAMPAIGNS_LLM_API_KEY",
            ]
        )
        assert rc2 == 0
        captured_txt = capsys.readouterr()
        assert "LLM key names included: GEMINI_API_KEY, CAMPAIGNS_LLM_API_KEY" in captured_txt.out
        assert secret_g not in captured_txt.out + captured_txt.err
        assert secret_c not in captured_txt.out + captured_txt.err

        # Idempotent re-read preserves llm_key_names metadata without echoing.
        idem = cns_deploy.init_k8s_secrets(tmp_path, namespace="team-env")
        assert idem["created"] is False
        assert idem["llm_key_names"] == ["GEMINI_API_KEY", "CAMPAIGNS_LLM_API_KEY"]

    def test_llm_env_file_without_key_name_loads_all_valid_keys(self, tmp_path: Path) -> None:
        env_file = tmp_path / "all.env"
        env_file.write_text(
            "GEMINI_API_KEY=alpha-val\nCUSTOM_LLM_TOKEN=beta-val\n",
            encoding="utf-8",
        )
        res = cns_deploy.init_k8s_secrets(
            tmp_path,
            namespace="team-all",
            llm_env_file=env_file,
        )
        assert res["llm_key_names"] == ["GEMINI_API_KEY", "CUSTOM_LLM_TOKEN"]
        by_name = {d["metadata"]["name"]: d for d in _load_docs(Path(res["output_path"]).read_text(encoding="utf-8"))}
        assert by_name["swarmcns-secrets-mcp"]["stringData"]["GEMINI_API_KEY"] == "alpha-val"
        assert by_name["swarmcns-secrets-mcp"]["stringData"]["CUSTOM_LLM_TOKEN"] == "beta-val"
        assert by_name["swarmcns-secrets-campaigns"]["stringData"]["GEMINI_API_KEY"] == "alpha-val"
        assert by_name["swarmcns-secrets-campaigns"]["stringData"]["CUSTOM_LLM_TOKEN"] == "beta-val"
        assert "GEMINI_API_KEY" not in by_name["swarmcns-secrets-enclaves"]["stringData"]
        assert "CUSTOM_LLM_TOKEN" not in by_name["swarmcns-secrets-postgres"]["stringData"]

    def test_llm_key_file_default_and_named(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        key_val = "single-raw-key-value-xyz"
        key_file = tmp_path / "llm.key"
        key_file.write_text(f"  {key_val}  \n", encoding="utf-8")

        res_default = cns_deploy.init_k8s_secrets(
            tmp_path,
            namespace="key-default",
            llm_key_file=key_file,
        )
        assert res_default["llm_key_names"] == ["GEMINI_API_KEY"]
        p_def = Path(res_default["output_path"])
        assert stat.S_IMODE(p_def.lstat().st_mode) == 0o600
        def_by_name = {d["metadata"]["name"]: d for d in _load_docs(p_def.read_text(encoding="utf-8"))}
        assert def_by_name["swarmcns-secrets-mcp"]["stringData"]["GEMINI_API_KEY"] == key_val
        assert def_by_name["swarmcns-secrets-campaigns"]["stringData"]["GEMINI_API_KEY"] == key_val
        assert "GEMINI_API_KEY" not in def_by_name["swarmcns-secrets-enclaves"]["stringData"]
        assert "GEMINI_API_KEY" not in def_by_name["swarmcns-secrets-postgres"]["stringData"]

        rc = cns_deploy.main_deploy(
            [
                "init-secrets",
                "--repo-root",
                str(tmp_path),
                "--namespace",
                "key-named",
                "--llm-key-file",
                str(key_file),
                "--llm-key-name",
                "CAMPAIGNS_LLM_API_KEY",
                "--json",
            ]
        )
        assert rc == 0
        out = capsys.readouterr()
        assert key_val not in out.out + out.err
        payload = json.loads(out.out)
        assert payload["llm_key_names"] == ["CAMPAIGNS_LLM_API_KEY"]
        p_named = Path(payload["output_path"])
        assert stat.S_IMODE(p_named.lstat().st_mode) == 0o600
        named_by_name = {d["metadata"]["name"]: d for d in _load_docs(p_named.read_text(encoding="utf-8"))}
        assert named_by_name["swarmcns-secrets-mcp"]["stringData"]["CAMPAIGNS_LLM_API_KEY"] == key_val
        assert named_by_name["swarmcns-secrets-campaigns"]["stringData"]["CAMPAIGNS_LLM_API_KEY"] == key_val
        assert "CAMPAIGNS_LLM_API_KEY" not in named_by_name["swarmcns-secrets-enclaves"]["stringData"]
        assert "CAMPAIGNS_LLM_API_KEY" not in named_by_name["swarmcns-secrets-postgres"]["stringData"]

    def test_external_secrets_mode_writes_placeholders_only_even_with_file_flag(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        raw_val = "MUST_NOT_APPEAR_IN_EXTERNAL_SECRET"
        env_file = tmp_path / "keys.env"
        env_file.write_text(f"GEMINI_API_KEY={raw_val}\n", encoding="utf-8")

        res = cns_deploy.init_k8s_secrets(
            tmp_path,
            namespace="ext-sec",
            mode="external-secrets",
            llm_env_file=env_file,
        )
        assert res["llm_key_names"] == ["GEMINI_API_KEY"]
        out_path = Path(res["output_path"])
        assert stat.S_IMODE(out_path.lstat().st_mode) == 0o600
        raw_yaml = out_path.read_text(encoding="utf-8")
        assert raw_val not in raw_yaml
        docs = _load_docs(raw_yaml)
        assert len(docs) == 4
        by_name = {d["metadata"]["name"]: d for d in docs}
        for doc in docs:
            assert doc["kind"] == "ExternalSecret"
            assert "stringData" not in doc
        for llm_sec_name in ("swarmcns-secrets-mcp", "swarmcns-secrets-campaigns"):
            assert {
                "secretKey": "GEMINI_API_KEY",
                "remoteRef": {"key": "swarmcns/ext-sec/GEMINI_API_KEY"},
            } in by_name[llm_sec_name]["spec"]["data"]
        for iso_sec_name in ("swarmcns-secrets-enclaves", "swarmcns-secrets-postgres"):
            assert all(e["secretKey"] != "GEMINI_API_KEY" for e in by_name[iso_sec_name]["spec"]["data"])

        key_file = tmp_path / "single.key"
        key_file.write_text(f"{raw_val}\n", encoding="utf-8")
        res2 = cns_deploy.init_k8s_secrets(
            tmp_path,
            namespace="ext-sec-key",
            mode="external-secrets",
            llm_key_file=key_file,
            llm_key_names=["CAMPAIGNS_LLM_API_KEY"],
        )
        raw_yaml2 = Path(res2["output_path"]).read_text(encoding="utf-8")
        assert raw_val not in raw_yaml2
        docs2 = _load_docs(raw_yaml2)
        assert len(docs2) == 4
        by_name2 = {d["metadata"]["name"]: d for d in docs2}
        for llm_sec_name in ("swarmcns-secrets-mcp", "swarmcns-secrets-campaigns"):
            assert {
                "secretKey": "CAMPAIGNS_LLM_API_KEY",
                "remoteRef": {"key": "swarmcns/ext-sec-key/CAMPAIGNS_LLM_API_KEY"},
            } in by_name2[llm_sec_name]["spec"]["data"]
        for iso_sec_name in ("swarmcns-secrets-enclaves", "swarmcns-secrets-postgres"):
            assert all(e["secretKey"] != "CAMPAIGNS_LLM_API_KEY" for e in by_name2[iso_sec_name]["spec"]["data"])

        captured = capsys.readouterr()
        assert raw_val not in captured.out + captured.err

    @pytest.mark.parametrize(
        "bad_name",
        ["", "A", "lowercase_key", "1STARTS_DIGIT", "BAD-HYPHEN", "A" * 65, "HAS SPACE"],
    )
    def test_invalid_llm_key_names_rejected(self, tmp_path: Path, bad_name: str) -> None:
        with pytest.raises(ValueError):
            cns_deploy.init_k8s_secrets(
                tmp_path,
                namespace="bad-name",
                mode="external-secrets",
                llm_key_names=[bad_name],
            )

    def test_valid_boundary_llm_key_names_accepted(self, tmp_path: Path) -> None:
        max_name = "A" + "B" * 63
        res = cns_deploy.init_k8s_secrets(
            tmp_path,
            namespace="ok-name",
            mode="external-secrets",
            llm_key_names=["AB", max_name, "GEMINI_API_KEY", "CAMPAIGNS_LLM_API_KEY"],
        )
        assert res["llm_key_names"] == ["AB", max_name, "GEMINI_API_KEY", "CAMPAIGNS_LLM_API_KEY"]

    def test_llm_input_validation_errors_never_echo_values(self, tmp_path: Path) -> None:
        secret_tok = "SUPER_SECRET_ERROR_SENTINEL"

        env_file = tmp_path / "env.txt"
        env_file.write_text(f"GEMINI_API_KEY={secret_tok}\n", encoding="utf-8")
        key_file = tmp_path / "key.txt"
        key_file.write_text(f"{secret_tok}\n", encoding="utf-8")

        # Cannot combine both sources.
        with pytest.raises(ValueError, match="cannot combine"):
            cns_deploy.init_k8s_secrets(
                tmp_path,
                namespace="err-both",
                llm_env_file=env_file,
                llm_key_file=key_file,
            )

        # Missing requested key fails loudly.
        with pytest.raises(ValueError, match="CAMPAIGNS_LLM_API_KEY"):
            cns_deploy.init_k8s_secrets(
                tmp_path,
                namespace="err-miss",
                llm_env_file=env_file,
                llm_key_names=["CAMPAIGNS_LLM_API_KEY"],
            )

        # Malformed line never echoes secret text.
        bad_env = tmp_path / "bad.env"
        bad_env.write_text(f"NOT_AN_ASSIGNMENT_{secret_tok}\n", encoding="utf-8")
        with pytest.raises(ValueError) as exc_info:
            cns_deploy.init_k8s_secrets(tmp_path, namespace="err-bad", llm_env_file=bad_env)
        assert secret_tok not in str(exc_info.value)

        # Empty value fails loudly.
        empty_val_env = tmp_path / "empty_val.env"
        empty_val_env.write_text("GEMINI_API_KEY=\n", encoding="utf-8")
        with pytest.raises(ValueError, match="must not be empty"):
            cns_deploy.init_k8s_secrets(tmp_path, namespace="err-empty", llm_env_file=empty_val_env)

        # Duplicate key fails loudly.
        dup_env = tmp_path / "dup.env"
        dup_env.write_text("GEMINI_API_KEY=a\nGEMINI_API_KEY=b\n", encoding="utf-8")
        with pytest.raises(ValueError, match="duplicate"):
            cns_deploy.init_k8s_secrets(tmp_path, namespace="err-dup", llm_env_file=dup_env)

        # Multi-line key file fails loudly without echoing value.
        multi_key = tmp_path / "multi.key"
        multi_key.write_text(f"{secret_tok}\nsecond-line\n", encoding="utf-8")
        with pytest.raises(ValueError) as exc_info2:
            cns_deploy.init_k8s_secrets(tmp_path, namespace="err-multi", llm_key_file=multi_key)
        assert secret_tok not in str(exc_info2.value)

        # More than one key name with --llm-key-file fails loudly.
        with pytest.raises(ValueError, match="at most one"):
            cns_deploy.init_k8s_secrets(
                tmp_path,
                namespace="err-two",
                llm_key_file=key_file,
                llm_key_names=["GEMINI_API_KEY", "CAMPAIGNS_LLM_API_KEY"],
            )

        # Symlink input rejected.
        link_env = tmp_path / "link.env"
        os.symlink(env_file, link_env)
        with pytest.raises(PermissionError, match="symlink"):
            cns_deploy.init_k8s_secrets(tmp_path, namespace="err-sym", llm_env_file=link_env)

        # Directory input rejected.
        with pytest.raises(ValueError, match="regular file"):
            cns_deploy.init_k8s_secrets(tmp_path, namespace="err-dir", llm_env_file=tmp_path)

    def test_refuses_tracked_git_writes_with_llm_keys(self, tmp_path: Path) -> None:
        repo = _init_git_repo(tmp_path / "repo")
        key_file = tmp_path / "key.txt"
        key_file.write_text("secret-value\n", encoding="utf-8")

        with pytest.raises(PermissionError, match="non-ignored Git path"):
            cns_deploy.init_k8s_secrets(
                repo,
                namespace="git-bad",
                output_path=repo / "secrets.yaml",
                llm_key_file=key_file,
            )

        ok_res = cns_deploy.init_k8s_secrets(
            repo,
            namespace="git-safe",
            llm_key_file=key_file,
        )
        assert ok_res["ok"] is True
        assert ".cns-local" in ok_res["output_path"]
        assert stat.S_IMODE(Path(ok_res["output_path"]).lstat().st_mode) == 0o600


class TestScopedLlmHttpsEgressAndValidate:
    def test_default_zero_egress_values_and_manifests(self) -> None:
        values = cns_deploy.render_k8s_values("swarmcns", as_dict=True)
        assert isinstance(values, dict)
        assert values["networkPolicy"]["allowLlmHttpsEgress"] is False

        rendered = cns_deploy.render_k8s_manifests("swarmcns")
        nps = _netpol_docs(rendered)
        assert len(nps) == 1
        assert nps[0]["metadata"]["name"] == "swarmcns-default-isolation"
        for rule in nps[0]["spec"]["egress"]:
            for port in rule.get("ports", []):
                assert port.get("port") != 443

        assert cns_deploy.audit_k8s_manifests(rendered, expected_namespace="swarmcns")["ok"] is True

    def test_opt_in_egress_scopes_strictly_to_cns_mcp_and_campaigns_steward(self) -> None:
        values = cns_deploy.render_k8s_values("team-a", allow_llm_https_egress=True, as_dict=True)
        assert isinstance(values, dict)
        assert values["networkPolicy"]["allowLlmHttpsEgress"] is True

        rendered = cns_deploy.render_k8s_manifests("team-a", allow_llm_https_egress=True)
        nps = _netpol_docs(rendered)
        llm_nps = [np for np in nps if "llm-https-egress" in np["metadata"]["name"]]
        assert len(llm_nps) == 2

        targeted = set()
        for np in llm_nps:
            sel = np["spec"]["podSelector"]["matchLabels"]
            comp = sel["app.kubernetes.io/component"]
            targeted.add(comp)
            assert np["spec"]["policyTypes"] == ["Egress"]
            assert np["spec"]["egress"] == [{"ports": [{"protocol": "TCP", "port": 443}]}]

        assert targeted == {"cns-mcp", "campaigns-steward"}
        assert "enclaves-custodian" not in targeted
        assert "postgres" not in targeted

        # Default validation rejects unrequested TCP 443 egress.
        denied = cns_deploy.audit_k8s_manifests(rendered, expected_namespace="team-a")
        assert denied["ok"] is False
        assert denied["decision"] == "deny_multi_namespace_escape"
        assert denied["allow_llm_https_egress"] is False
        assert any("allow_llm_https_egress is disabled" in f["message"] for f in denied["findings"])

        # Opt-in validation accepts the strictly scoped manifest.
        allowed = cns_deploy.audit_k8s_manifests(
            rendered,
            expected_namespace="team-a",
            allow_llm_https_egress=True,
        )
        assert allowed["ok"] is True
        assert allowed["allow_llm_https_egress"] is True

    @pytest.mark.parametrize(
        ("pod_selector", "egress_rule", "label"),
        [
            (
                {"matchLabels": {"app.kubernetes.io/component": "enclaves-custodian"}},
                {"ports": [{"protocol": "TCP", "port": 443}]},
                "enclaves-custodian",
            ),
            (
                {"matchLabels": {"app.kubernetes.io/component": "postgres"}},
                {"ports": [{"protocol": "TCP", "port": 443}]},
                "postgres",
            ),
            (
                {},
                {"ports": [{"protocol": "TCP", "port": 443}]},
                "empty-selector",
            ),
            (
                {"matchLabels": {"app.kubernetes.io/name": "swarmcns"}},
                {"ports": [{"protocol": "TCP", "port": 443}]},
                "missing-component-label",
            ),
            (
                {
                    "matchExpressions": [
                        {"key": "app.kubernetes.io/component", "operator": "NotIn", "values": ["postgres"]}
                    ]
                },
                {"ports": [{"protocol": "TCP", "port": 443}]},
                "notin-widens-to-custodian",
            ),
            (
                {
                    "matchExpressions": [
                        {
                            "key": "app.kubernetes.io/component",
                            "operator": "In",
                            "values": ["cns-mcp", "enclaves-custodian"],
                        }
                    ]
                },
                {"ports": [{"protocol": "TCP", "port": 443}]},
                "in-includes-custodian",
            ),
            (
                {
                    "matchExpressions": [
                        {
                            "key": "app.kubernetes.io/component",
                            "operator": "In",
                            "values": ["cns-mcp", "other-worker"],
                        }
                    ]
                },
                {"ports": [{"protocol": "TCP", "port": 443}]},
                "in-includes-unknown-component",
            ),
            (
                {"matchLabels": {"app.kubernetes.io/component": "cns-mcp"}},
                {"ports": [{"protocol": "TCP", "port": 80}]},
                "non-443-port-on-cns-mcp",
            ),
            (
                {"matchLabels": {"app.kubernetes.io/component": "cns-mcp"}},
                {},
                "all-ports-on-cns-mcp",
            ),
            (
                {"matchLabels": {"app.kubernetes.io/component": "enclaves-custodian"}},
                {"to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}], "ports": [{"protocol": "TCP", "port": 443}]},
                "ipblock-443-on-custodian",
            ),
        ],
    )
    def test_validate_rejects_disallowed_egress_even_with_flag(
        self,
        pod_selector: dict[str, Any],
        egress_rule: dict[str, Any],
        label: str,
    ) -> None:
        docs = _load_docs(cns_deploy.render_k8s_manifests("swarmcns"))
        docs.append(
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": {"name": f"bad-egress-{label}", "namespace": "swarmcns"},
                "spec": {
                    "podSelector": pod_selector,
                    "policyTypes": ["Egress"],
                    "egress": [egress_rule],
                },
            }
        )
        res = cns_deploy.audit_k8s_manifests(
            _dump_docs(docs),
            expected_namespace="swarmcns",
            allow_llm_https_egress=True,
        )
        assert res["ok"] is False, f"Expected failure for {label}"
        assert res["decision"] == "deny_multi_namespace_escape"

    def test_validate_accepts_match_expressions_in_and_ipblock_strictly_scoped(self) -> None:
        docs = _load_docs(cns_deploy.render_k8s_manifests("swarmcns"))
        docs.append(
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": {"name": "scoped-expr", "namespace": "swarmcns"},
                "spec": {
                    "podSelector": {
                        "matchExpressions": [
                            {
                                "key": "app.kubernetes.io/component",
                                "operator": "In",
                                "values": ["cns-mcp", "campaigns-steward"],
                            }
                        ]
                    },
                    "policyTypes": ["Egress"],
                    "egress": [
                        {
                            "to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}],
                            "ports": [{"protocol": "TCP", "port": 443}],
                        }
                    ],
                },
            }
        )
        rendered = _dump_docs(docs)
        assert cns_deploy.audit_k8s_manifests(rendered, expected_namespace="swarmcns")["ok"] is False
        assert (
            cns_deploy.audit_k8s_manifests(
                rendered,
                expected_namespace="swarmcns",
                allow_llm_https_egress=True,
            )["ok"]
            is True
        )

    def test_cli_k8s_and_validate_allow_llm_https_egress_roundtrip(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        out_yaml = tmp_path / "manifests.yaml"
        rc_gen = cns_deploy.main_deploy(
            [
                "k8s",
                "--namespace",
                "cli-egress",
                "--postgres-mode",
                "external",
                "--postgres-sslmode",
                "verify-full",
                "--allow-llm-https-egress",
                "--audit",
                "--output",
                str(out_yaml),
                "--json",
            ]
        )
        assert rc_gen == 0
        gen_payload = json.loads(capsys.readouterr().out)
        assert gen_payload["ok"] is True
        assert gen_payload["audit"]["allow_llm_https_egress"] is True

        rc_val_off = cns_deploy.main_deploy(
            [
                "validate",
                "-f",
                str(out_yaml),
                "--namespace",
                "cli-egress",
                "--postgres-mode",
                "external",
                "--json",
            ]
        )
        assert rc_val_off == 1
        assert json.loads(capsys.readouterr().out)["ok"] is False

        rc_val_on = cns_deploy.main_deploy(
            [
                "validate",
                "-f",
                str(out_yaml),
                "--namespace",
                "cli-egress",
                "--postgres-mode",
                "external",
                "--allow-llm-https-egress",
                "--json",
            ]
        )
        assert rc_val_on == 0
        assert json.loads(capsys.readouterr().out)["ok"] is True

        # Values format emits allowLlmHttpsEgress: true
        rc_vals = cns_deploy.main_deploy(
            ["k8s", "--namespace", "cli-egress", "--format", "values", "--allow-llm-https-egress"]
        )
        assert rc_vals == 0
        vals_doc = yaml.safe_load(capsys.readouterr().out)
        assert vals_doc["networkPolicy"]["allowLlmHttpsEgress"] is True

    def test_helm_template_egress_and_externalsecret_llm_keys(self) -> None:
        helm_bin = shutil.which("helm")
        if not helm_bin:
            pytest.skip("helm CLI not installed on this runner")

        default_render = subprocess.run(
            [helm_bin, "template", "swarmcns", str(CHART_DIR), "-n", "helm-ns"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert default_render.returncode == 0, default_render.stderr
        assert cns_deploy.audit_k8s_manifests(default_render.stdout, expected_namespace="helm-ns")["ok"] is True

        egress_render = subprocess.run(
            [
                helm_bin,
                "template",
                "swarmcns",
                str(CHART_DIR),
                "-n",
                "helm-ns",
                "--set",
                "networkPolicy.allowLlmHttpsEgress=true",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert egress_render.returncode == 0, egress_render.stderr
        assert (
            cns_deploy.audit_k8s_manifests(egress_render.stdout, expected_namespace="helm-ns")["ok"]
            is False
        )
        assert (
            cns_deploy.audit_k8s_manifests(
                egress_render.stdout,
                expected_namespace="helm-ns",
                allow_llm_https_egress=True,
            )["ok"]
            is True
        )

        es_render = subprocess.run(
            [
                helm_bin,
                "template",
                "swarmcns",
                str(CHART_DIR),
                "-n",
                "helm-ns",
                "--set",
                "secrets.mode=external-secrets",
                "--set",
                "secrets.externalSecrets.llmKeyNames={GEMINI_API_KEY,CAMPAIGNS_LLM_API_KEY}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert es_render.returncode == 0, es_render.stderr
        es_docs = [d for d in _load_docs(es_render.stdout) if d.get("kind") == "ExternalSecret"]
        assert len(es_docs) == 4
        es_by_name = {d["metadata"]["name"]: d for d in es_docs}
        assert set(es_by_name.keys()) == {
            "swarmcns-secrets-mcp",
            "swarmcns-secrets-campaigns",
            "swarmcns-secrets-enclaves",
            "swarmcns-secrets-postgres",
        }
        for llm_sec_name in ("swarmcns-secrets-mcp", "swarmcns-secrets-campaigns"):
            assert {
                "secretKey": "GEMINI_API_KEY",
                "remoteRef": {"key": "swarmcns/helm-ns/GEMINI_API_KEY"},
            } in es_by_name[llm_sec_name]["spec"]["data"]
            assert {
                "secretKey": "CAMPAIGNS_LLM_API_KEY",
                "remoteRef": {"key": "swarmcns/helm-ns/CAMPAIGNS_LLM_API_KEY"},
            } in es_by_name[llm_sec_name]["spec"]["data"]
        for iso_sec_name in ("swarmcns-secrets-enclaves", "swarmcns-secrets-postgres"):
            iso_keys = [entry["secretKey"] for entry in es_by_name[iso_sec_name]["spec"]["data"]]
            assert "GEMINI_API_KEY" not in iso_keys
            assert "CAMPAIGNS_LLM_API_KEY" not in iso_keys

        es_bad = subprocess.run(
            [
                helm_bin,
                "template",
                "swarmcns",
                str(CHART_DIR),
                "-n",
                "helm-ns",
                "--set",
                "secrets.mode=external-secrets",
                "--set",
                "secrets.externalSecrets.llmKeyNames={bad_lowercase}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert es_bad.returncode != 0

    def test_parse_llm_env_file_rejects_quoted_whitespace_only(self, tmp_path: Path) -> None:
        env1 = tmp_path / "dq.env"
        env1.write_text('GEMINI_API_KEY="   "\n', encoding="utf-8")
        env1.chmod(0o600)
        with pytest.raises(ValueError, match="must not be empty"):
            cns_deploy._parse_llm_env_file(env1)

        env2 = tmp_path / "sq.env"
        env2.write_text("GEMINI_API_KEY='\t  '\n", encoding="utf-8")
        env2.chmod(0o600)
        with pytest.raises(ValueError, match="must not be empty"):
            cns_deploy._parse_llm_env_file(env2)
