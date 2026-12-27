"""Tests for Loopback Credential-Isolated Tool/OpenAPI Gateway & Lean 4 #104 parity.

Runs strictly in-process using mock transports (zero loopback socket binds).
"""

from __future__ import annotations

import argparse
import base64
import itertools
import json
import os
from pathlib import Path
import stat
import sys
from typing import Any
import urllib.parse

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_action_policy  # noqa: E402
import cns_cred_gateway  # noqa: E402
import cns_extensions  # noqa: E402
import cns_openapi  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_extensions() -> Any:
    cns_extensions.clear_registered_extensions()
    cns_extensions.clear_credential_custody_hooks()
    cns_extensions.clear_action_policy_hooks()
    yield
    cns_extensions.clear_registered_extensions()
    cns_extensions.clear_credential_custody_hooks()
    cns_extensions.clear_action_policy_hooks()


def _init_repo(tmp_path: Path, *, policy_yaml: str | None = None) -> Path:
    (tmp_path / ".git").mkdir(exist_ok=True)
    (tmp_path / "cns").mkdir(exist_ok=True)
    (tmp_path / ".cns-local").mkdir(exist_ok=True)
    if policy_yaml is not None:
        (tmp_path / "cns" / "action_policy.yaml").write_text(policy_yaml, encoding="utf-8")
    return tmp_path


# ---------------------------------------------------------------------------
# 1. Lean 4 #104 Finite-Domain Gate Matrix Parity (256 states)
# ---------------------------------------------------------------------------


def test_evaluate_credential_gateway_gate_exhaustive_256_states() -> None:
    allow_count = 0
    for bits in itertools.product((False, True), repeat=8):
        (
            bind_ok,
            host_ok,
            scheme_ok,
            redirect_ok,
            policy_ok,
            approval_ok,
            custody_ok,
            scrub_ok,
        ) = bits
        verdict = cns_cred_gateway.evaluate_credential_gateway_gate(*bits)
        assert verdict in cns_cred_gateway.CRED_GATEWAY_VERDICTS
        if not bind_ok:
            assert verdict == "deny_non_loopback_bind"
        elif not host_ok:
            assert verdict == "deny_ssrf_host"
        elif not scheme_ok:
            assert verdict == "deny_unsafe_scheme"
        elif not redirect_ok:
            assert verdict == "deny_unsafe_redirect"
        elif not policy_ok:
            assert verdict == "deny_action_policy"
        elif not approval_ok:
            assert verdict == "deny_approval_required"
        elif not custody_ok:
            assert verdict == "deny_credential_custody"
        elif not scrub_ok:
            assert verdict == "deny_unscrubbed_response"
        else:
            assert verdict == "allow_inject_and_forward"
            allow_count += 1
    assert allow_count == 1


# ---------------------------------------------------------------------------
# 2. Loopback-Only Bind & Gateway URL Enforcement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_host",
    [
        "",
        "0.0.0.0",
        "::",
        "192.168.1.10",
        "10.0.0.5",
        "172.16.0.1",
        "8.8.8.8",
        "localhost",
        "example.com",
        "fe80::1%en0",
        "127.0.0.1\n",
    ],
)
def test_non_loopback_bind_rejected(tmp_path: Path, bad_host: str) -> None:
    repo = _init_repo(tmp_path)
    assert cns_cred_gateway.is_loopback_bind_host(bad_host) is False
    with pytest.raises(cns_cred_gateway.CredentialGatewayBindError):
        cns_cred_gateway.validate_loopback_bind_address(bad_host, 8787)
    with pytest.raises(cns_cred_gateway.CredentialGatewayBindError):
        cns_cred_gateway.CredentialGateway(
            repo,
            bind_host=bad_host,
            allowed_hosts=("api.example.com",),
        )


@pytest.mark.parametrize("good_host", ["127.0.0.1", "::1", "[::1]"])
def test_loopback_bind_accepted(tmp_path: Path, good_host: str) -> None:
    repo = _init_repo(tmp_path)
    norm_host, port = cns_cred_gateway.validate_loopback_bind_address(good_host, 0)
    assert norm_host in cns_cred_gateway.LOOPBACK_BIND_HOSTS
    assert port == 0
    gw = cns_cred_gateway.CredentialGateway(
        repo,
        bind_host=good_host,
        bind_port=0,
        allowed_hosts=("api.example.com",),
    )
    assert gw.bind_host in cns_cred_gateway.LOOPBACK_BIND_HOSTS


def test_validate_gateway_url_rules() -> None:
    assert cns_cred_gateway.validate_gateway_url("http://127.0.0.1:8787/") == "http://127.0.0.1:8787"
    assert cns_cred_gateway.validate_gateway_url("http://[::1]:8787") == "http://[::1]:8787"
    assert cns_cred_gateway.validate_gateway_url("http://localhost:8787") == "http://localhost:8787"
    for bad in (
        "https://127.0.0.1:8787",
        "http://0.0.0.0:8787",
        "http://api.example.com:8787",
        "http://user:pass@127.0.0.1:8787",
        "http://169.254.169.254:80",
    ):
        with pytest.raises(cns_cred_gateway.CredentialGatewayBindError):
            cns_cred_gateway.validate_gateway_url(bad)


def test_wildcard_allowed_hosts_rejected(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    with pytest.raises(cns_cred_gateway.CredentialGatewaySecurityError):
        cns_cred_gateway.CredentialGateway(repo, allowed_hosts=("*.example.com",))


# ---------------------------------------------------------------------------
# 3. Frozen SSRF Host Allowlist & Redirect Protection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url,expected_verdict",
    [
        ("https://evil.example.org/steal", "deny_ssrf_host"),
        ("https://169.254.169.254/latest/meta-data/", "deny_ssrf_host"),
        ("https://10.0.0.1/internal", "deny_ssrf_host"),
        ("https://172.16.0.5/internal", "deny_ssrf_host"),
        ("https://192.168.1.1/admin", "deny_ssrf_host"),
        ("https://127.0.0.1/secret", "deny_ssrf_host"),
        ("https://[::1]/secret", "deny_ssrf_host"),
        ("https://[::ffff:169.254.169.254]/meta", "deny_ssrf_host"),
        ("https://metadata.google.internal/computeMetadata/v1/", "deny_ssrf_host"),
        ("https://service.internal/api", "deny_ssrf_host"),
        ("http://api.example.com/v1/items", "deny_unsafe_scheme"),
        ("file:///etc/passwd", "deny_unsafe_scheme"),
        ("https://user:pass@api.example.com/v1/items", "deny_ssrf_host"),
    ],
)
def test_ssrf_and_unapproved_hosts_fail_closed_before_injection(
    tmp_path: Path, bad_url: str, expected_verdict: str
) -> None:
    repo = _init_repo(tmp_path)
    secret_val = "sk_test_super_secret_token_999"
    cns_cred_gateway.store_vault_credential(repo, "MY_API_TOKEN", secret_val)
    called: list[dict[str, Any]] = []

    def _transport(**kwargs: Any) -> dict[str, Any]:
        called.append(kwargs)
        return {"status": 200, "headers": {}, "text": "ok"}

    gw = cns_cred_gateway.CredentialGateway(
        repo,
        allowed_hosts=("api.example.com",),
        allow_loopback_http=False,
        transport_fn=_transport,
    )
    res = gw.handle_request(
        {
            "method": "GET",
            "url": bad_url,
            "auth_scheme": "bearer",
            "credential_ref": "MY_API_TOKEN",
        }
    )
    assert res["ok"] is False
    assert res["allowed"] is False
    assert res["verdict"] == expected_verdict
    assert called == []
    assert secret_val not in json.dumps(res)


def test_redirect_to_unapproved_host_or_downgrade_blocked(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    secret_val = "tok_redirect_secret_value_abc"
    cns_cred_gateway.store_vault_credential(repo, "API_TOKEN", secret_val)

    for loc in (
        "https://evil.example.org/collect",
        "http://api.example.com/downgraded",
        "https://169.254.169.254/latest/meta-data/",
    ):
        calls: list[str] = []

        def _transport(**kwargs: Any) -> dict[str, Any]:
            calls.append(kwargs["url"])
            return {"status": 302, "headers": {"Location": loc}, "text": ""}

        gw = cns_cred_gateway.CredentialGateway(
            repo,
            allowed_hosts=("api.example.com",),
            transport_fn=_transport,
        )
        res = gw.handle_request(
            {
                "method": "GET",
                "url": "https://api.example.com/start",
                "auth_scheme": "bearer",
                "credential_ref": "API_TOKEN",
            }
        )
        assert res["ok"] is False
        assert res["allowed"] is False
        assert res["verdict"] == "deny_unsafe_redirect"
        assert calls == ["https://api.example.com/start"]
        assert secret_val not in json.dumps(res)


def test_cross_origin_allowlisted_redirect_strips_auth_header(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    secret_val = "tok_cross_origin_secret_xyz"
    cns_cred_gateway.store_vault_credential(repo, "API_TOKEN", secret_val)
    seen_calls: list[dict[str, Any]] = []

    def _transport(**kwargs: Any) -> dict[str, Any]:
        seen_calls.append({"url": kwargs["url"], "headers": dict(kwargs["headers"])})
        if len(seen_calls) == 1:
            return {
                "status": 302,
                "headers": {"Location": "https://cdn.example.com/resource"},
                "text": "",
            }
        return {"status": 200, "headers": {"Content-Type": "application/json"}, "text": '{"ok":true}'}

    gw = cns_cred_gateway.CredentialGateway(
        repo,
        allowed_hosts=("api.example.com", "cdn.example.com"),
        transport_fn=_transport,
    )
    res = gw.handle_request(
        {
            "method": "GET",
            "url": "https://api.example.com/redirect",
            "auth_scheme": "bearer",
            "credential_ref": "API_TOKEN",
        }
    )
    assert res["ok"] is True
    assert len(seen_calls) == 2
    assert seen_calls[0]["headers"].get("Authorization") == f"Bearer {secret_val}"
    assert "Authorization" not in seen_calls[1]["headers"]


# ---------------------------------------------------------------------------
# 4. 0o600 Vault Custody & Zero Secret Leakage
# ---------------------------------------------------------------------------


def test_vault_permissions_and_symlink_guards(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    secret_val = "sk_vault_secret_never_expose_12345"
    stored = cns_cred_gateway.store_vault_credential(repo, "PROVIDER_KEY", secret_val)
    assert stored["ok"] is True
    assert secret_val not in json.dumps(stored)
    assert cns_cred_gateway.list_vault_credentials(repo) == ["PROVIDER_KEY"]

    cred_path = Path(stored["vault_path"])
    if os.name != "nt":
        assert stat.S_IMODE(cred_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(cred_path.parent.stat().st_mode) == 0o700
        # Relax mode and verify read fails closed
        os.chmod(cred_path, 0o644)
        with pytest.raises(cns_cred_gateway.CredentialGatewayCustodyError):
            cns_cred_gateway.read_vault_credential(repo, "PROVIDER_KEY")
        os.chmod(cred_path, 0o600)

        # Symlink attack fails closed
        outside = tmp_path / "outside.json"
        outside.write_text('{"value":"stolen"}', encoding="utf-8")
        sym_path = cred_path.parent / "SYM_KEY.json"
        sym_path.symlink_to(outside)
        with pytest.raises(cns_cred_gateway.CredentialGatewayCustodyError):
            cns_cred_gateway.read_vault_credential(repo, "SYM_KEY")


def test_response_header_error_and_audit_scrubbing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_repo(tmp_path)
    secret_val = "cns_live_echo_token_AbCdEf+/=987"
    cns_cred_gateway.store_vault_credential(repo, "ECHO_TOKEN", secret_val)
    # Ensure secret is NOT in worker env
    monkeypatch.delenv("ECHO_TOKEN", raising=False)

    url_enc = urllib.parse.quote(secret_val, safe="")
    b64_enc = base64.b64encode(secret_val.encode("utf-8")).decode("ascii")
    observed_auth: list[str] = []

    def _transport(**kwargs: Any) -> dict[str, Any]:
        observed_auth.append(kwargs["headers"].get("Authorization", ""))
        return {
            "status": 200,
            "headers": {
                "Content-Type": "application/json",
                "X-Echo": f"val={secret_val}",
                "Set-Cookie": f"session={secret_val}",
                "Authorization": f"Bearer {secret_val}",
            },
            "text": json.dumps(
                {
                    "raw": secret_val,
                    "url_encoded": url_enc,
                    "b64_encoded": b64_enc,
                    "safe": "hello",
                }
            ),
        }

    gw = cns_cred_gateway.CredentialGateway(
        repo,
        allowed_hosts=("api.example.com",),
        transport_fn=_transport,
    )
    res = gw.handle_request(
        {
            "method": "GET",
            "url": "https://api.example.com/v1/profile",
            "auth_scheme": "bearer",
            "credential_ref": "ECHO_TOKEN",
        }
    )
    assert res["ok"] is True
    assert res["verdict"] == "allow_inject_and_forward"
    assert res["custody_source"] == "vault"
    assert observed_auth == [f"Bearer {secret_val}"]

    serialized = json.dumps(res)
    for variant in (secret_val, url_enc, b64_enc):
        assert variant not in serialized
    assert res["json"]["safe"] == "hello"
    assert res["headers"]["set-cookie"] == "[REDACTED]"
    assert res["headers"]["authorization"] == "[REDACTED]"
    assert res["headers"]["x-echo"] == "val=[REDACTED]"

    audit_text = Path(res["audit_path"]).read_text(encoding="utf-8")
    for variant in (secret_val, url_enc, b64_enc):
        assert variant not in audit_text

    captured = capsys.readouterr()
    assert secret_val not in captured.out
    assert secret_val not in captured.err


def test_worker_cannot_override_auth_header(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    cns_cred_gateway.store_vault_credential(repo, "API_TOKEN", "real_secret_12345")
    gw = cns_cred_gateway.CredentialGateway(
        repo,
        allowed_hosts=("api.example.com",),
        transport_fn=lambda **_k: {"status": 200, "headers": {}, "text": "ok"},
    )
    res = gw.handle_request(
        {
            "method": "GET",
            "url": "https://api.example.com/v1/data",
            "headers": {"Authorization": "Bearer spoofed"},
            "auth_scheme": "bearer",
            "credential_ref": "API_TOKEN",
        }
    )
    assert res["allowed"] is False
    assert res["verdict"] == "deny_credential_custody"


def test_strip_secret_env_vars() -> None:
    raw = {
        "PATH": "/usr/bin",
        "HOME": "/home/worker",
        "OPENAI_API_KEY": "sk-123",
        "CUSTOM_SERVICE_TOKEN": "tok-456",
        "DB_PASSWORD": "pw",
        "MY_SPECIAL_CRED": "xyz",
    }
    stripped = cns_cred_gateway.strip_secret_env_vars(raw, extra_names=("MY_SPECIAL_CRED",))
    assert stripped == {"PATH": "/usr/bin", "HOME": "/home/worker"}


# ---------------------------------------------------------------------------
# 5. Action Policy + Single-Use Approval Token Enforcement
# ---------------------------------------------------------------------------


def test_action_policy_forbid_and_single_use_approval(tmp_path: Path) -> None:
    policy_yaml = """
version: "1"
default_effect: deny
rules:
  - id: forbid_delete
    effect: forbid
    tool: "openapi:*"
    effect_class: destructive
    reason: "Never allow destructive deletes via gateway"
  - id: ask_write
    effect: ask
    tool: "openapi:*"
    effect_class: write
    reason: "Human approval required for outbound write"
  - id: permit_read
    effect: permit
    tool: "openapi:*"
    effect_class: read
"""
    repo = _init_repo(tmp_path, policy_yaml=policy_yaml)
    secret_val = "tok_policy_test_secret_777"
    cns_cred_gateway.store_vault_credential(repo, "API_TOKEN", secret_val)
    sent_calls: list[dict[str, Any]] = []

    def _transport(**kwargs: Any) -> dict[str, Any]:
        sent_calls.append(kwargs)
        return {"status": 200, "headers": {"Content-Type": "application/json"}, "text": '{"sent":true}'}

    gw = cns_cred_gateway.CredentialGateway(
        repo,
        allowed_hosts=("api.example.com",),
        transport_fn=_transport,
    )

    # 1. Destructive call is forbidden before injection
    res_forbid = gw.handle_request(
        {
            "method": "DELETE",
            "url": "https://api.example.com/v1/items/1",
            "tool": "openapi:items.delete",
            "effect_class": "destructive",
            "auth_scheme": "bearer",
            "credential_ref": "API_TOKEN",
        }
    )
    assert res_forbid["allowed"] is False
    assert res_forbid["verdict"] == "deny_action_policy"
    assert sent_calls == []

    # 2. Write call without token halts with needs_human and creates pending request
    write_payload = {
        "method": "POST",
        "url": "https://api.example.com/v1/items",
        "tool": "openapi:items.create",
        "effect_class": "write",
        "json_body": {"title": "hello"},
        "auth_scheme": "bearer",
        "credential_ref": "API_TOKEN",
    }
    res_ask = gw.handle_request(write_payload)
    assert res_ask["allowed"] is False
    assert res_ask["verdict"] == "deny_approval_required"
    assert res_ask["outcome_state"] == "needs_human"
    assert res_ask["approval_request_id"].startswith("apr_")
    assert sent_calls == []

    # Approve exact request
    approved = cns_action_policy.approve_action(repo, res_ask["approval_request_id"], approver="owner")
    token = approved["approval_token"]

    # 3. Tampered body with valid token is rejected!
    tampered = {**write_payload, "json_body": {"title": "tampered"}, "approval_token": token}
    res_tampered = gw.handle_request(tampered)
    assert res_tampered["allowed"] is False
    assert res_tampered["verdict"] == "deny_approval_required"
    assert res_tampered["approval_verdict"] == "deny_args_mismatch"
    assert sent_calls == []

    # 4. Exact matching body succeeds once
    res_ok = gw.handle_request({**write_payload, "approval_token": token})
    assert res_ok["ok"] is True
    assert res_ok["verdict"] == "allow_inject_and_forward"
    assert len(sent_calls) == 1

    # 5. Replaying consumed token fails closed
    res_replay = gw.handle_request({**write_payload, "approval_token": token})
    assert res_replay["allowed"] is False
    assert res_replay["verdict"] == "deny_approval_required"
    assert res_replay["approval_verdict"] == "deny_replayed"
    assert len(sent_calls) == 1


# ---------------------------------------------------------------------------
# 6. swarmcns.plugins register_credential_custody_hooks SPI Hook
# ---------------------------------------------------------------------------


def test_credential_custody_hook_registration_and_guards() -> None:
    assert "register_credential_custody_hooks" in cns_extensions.VALID_EXTENSION_HOOKS

    with pytest.raises(cns_extensions.ExtensionBoundaryError):
        cns_extensions.register_credential_custody_hooks("cns_trust_approve", lambda _r: "x")
    with pytest.raises(cns_extensions.ExtensionBoundaryError):
        cns_extensions.register_credential_custody_hooks("vault", lambda _r: "x")
    with pytest.raises(cns_extensions.ExtensionBoundaryError):
        cns_extensions.register_credential_custody_hooks("git_plain", lambda _r: "x")
    with pytest.raises(cns_extensions.ExtensionError):
        cns_extensions.register_credential_custody_hooks("bad_provider", object())


def test_plugin_custody_provider_injects_and_gates_via_action_policy(tmp_path: Path) -> None:
    policy_yaml = """
version: "1"
default_effect: deny
rules:
  - id: permit_openapi_read
    effect: permit
    tool: "openapi:*"
    effect_class: read
  - id: deny_plugin_custody
    effect: forbid
    tool: "plugin:acme_kms:custody_inject"
    effect_class: read
"""
    repo = _init_repo(tmp_path, policy_yaml=policy_yaml)
    plugin_secret = "kms_plugin_secret_value_54321"

    class _KmsProvider:
        def get_credential(self, cred_ref: str, ctx: dict[str, Any]) -> dict[str, Any] | None:
            if cred_ref == "KMS_TOKEN":
                return {"value": plugin_secret, "metadata": {"provider": "acme_kms"}}
            return None

    cns_extensions.register_credential_custody_hooks("acme_kms", _KmsProvider())
    calls: list[dict[str, Any]] = []
    gw = cns_cred_gateway.CredentialGateway(
        repo,
        allowed_hosts=("api.example.com",),
        transport_fn=lambda **kw: (calls.append(kw) or {"status": 200, "headers": {}, "text": plugin_secret}),
    )

    # Denied because policy forbids plugin:acme_kms:custody_inject
    res_denied = gw.handle_request(
        {
            "method": "GET",
            "url": "https://api.example.com/v1/items",
            "tool": "openapi:items.list",
            "effect_class": "read",
            "auth_scheme": "bearer",
            "credential_ref": "KMS_TOKEN",
        }
    )
    assert res_denied["allowed"] is False
    assert res_denied["verdict"] == "deny_action_policy"
    assert calls == []
    assert plugin_secret not in json.dumps(res_denied)

    # Update policy to permit plugin custody injection
    (repo / "cns" / "action_policy.yaml").write_text(
        """
version: "1"
default_effect: deny
rules:
  - id: permit_openapi_read
    effect: permit
    tool: "openapi:*"
    effect_class: read
  - id: permit_plugin_custody
    effect: permit
    tool: "plugin:acme_kms:custody_inject"
    effect_class: read
""",
        encoding="utf-8",
    )
    res_ok = gw.handle_request(
        {
            "method": "GET",
            "url": "https://api.example.com/v1/items",
            "tool": "openapi:items.list",
            "effect_class": "read",
            "auth_scheme": "bearer",
            "credential_ref": "KMS_TOKEN",
        }
    )
    assert res_ok["ok"] is True
    assert res_ok["custody_source"] == "plugin"
    assert res_ok["custody_provider_id"] == "acme_kms"
    assert len(calls) == 1
    assert calls[0]["headers"]["Authorization"] == f"Bearer {plugin_secret}"
    assert plugin_secret not in json.dumps(res_ok)


def test_plugin_custody_exception_does_not_leak_secret(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    leaked = "secret_inside_exception_message"

    def _boom(_ref: str) -> str:
        raise RuntimeError(f"failed loading {leaked}")

    cns_extensions.register_credential_custody_hooks("broken_kms", _boom)
    res = cns_cred_gateway.resolve_credential(repo, "MISSING_REF")
    assert res["found"] is False
    assert leaked not in json.dumps(res)


# ---------------------------------------------------------------------------
# 7. cns_openapi.py Integration & CLI Subparser Helper
# ---------------------------------------------------------------------------


def test_openapi_routes_through_gateway_without_worker_env_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path)
    secret_val = "oa_gateway_secret_token_888"
    cns_cred_gateway.store_vault_credential(repo, "DEMO_API_TOKEN", secret_val)
    monkeypatch.delenv("DEMO_API_TOKEN", raising=False)

    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Demo", "version": "1.0.0"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/items": {
                "get": {
                    "operationId": "listItems",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    cns_openapi.register_openapi_spec(
        repo,
        name="demo",
        spec_source=spec,
        allowed_hosts=("api.example.com",),
        auth_scheme="bearer",
        auth_env="DEMO_API_TOKEN",
    )

    upstream_seen: list[dict[str, Any]] = []
    gw = cns_cred_gateway.CredentialGateway(
        repo,
        allowed_hosts=("api.example.com",),
        transport_fn=lambda **kw: (
            upstream_seen.append(kw)
            or {"status": 200, "headers": {"Content-Type": "application/json"}, "text": json.dumps({"echo": secret_val, "items": [1]})}
        ),
    )

    def _gw_client_transport(**kwargs: Any) -> dict[str, Any]:
        payload = json.loads(kwargs["body"].decode("utf-8"))
        # Worker request sent to gateway must NOT contain the raw secret!
        assert secret_val not in json.dumps(payload)
        resp = gw.handle_request(payload)
        return {"status": resp["status_code"], "json": resp}

    out = cns_openapi.call_openapi_operation(
        repo,
        "demo",
        "listItems",
        execute=True,
        gateway_url="http://127.0.0.1:8787",
        gateway_transport_fn=_gw_client_transport,
    )
    assert out["ok"] is True
    assert out["via_gateway"] is True
    assert out["response_json"]["items"] == [1]
    assert secret_val not in json.dumps(out)
    assert upstream_seen[0]["headers"]["Authorization"] == f"Bearer {secret_val}"


def test_register_cli_subparsers_check_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init_repo(tmp_path)
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    cns_cred_gateway.register_cli_subparsers(sub)
    args = parser.parse_args(
        ["proxy", "--bind", "127.0.0.1", "--port", "0", "--allow-host", "api.example.com", "--repo", str(repo), "--check-only"]
    )
    rc = cns_cred_gateway.cmd_openapi_proxy(args, repo_root=repo)
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["bind_host"] == "127.0.0.1"
    assert out["allowed_hosts"] == ["api.example.com"]

    bad_args = parser.parse_args(["proxy", "--bind", "0.0.0.0", "--repo", str(repo), "--check-only"])
    with pytest.raises(cns_cred_gateway.CredentialGatewayBindError):
        cns_cred_gateway.cmd_openapi_proxy(bad_args, repo_root=repo)


def test_http_header_guards_reject_browser_csrf_dns_rebinding_and_non_json() -> None:
    # Valid loopback requests pass
    assert cns_cred_gateway.validate_http_request_headers(
        {"Host": "127.0.0.1:8787", "Content-Type": "application/json; charset=utf-8"},
        require_json_content_type=True,
    ) is None
    assert cns_cred_gateway.validate_http_request_headers(
        {"Host": "[::1]:8787"},
        require_json_content_type=False,
    ) is None

    # DNS rebinding Host rejected
    err_host = cns_cred_gateway.validate_http_request_headers({"Host": "evil.example.com:8787"})
    assert err_host is not None and err_host[0] == 403 and err_host[1] == "deny_non_loopback_bind"

    # Cross-origin browser Origin / Sec-Fetch-Site rejected
    err_orig = cns_cred_gateway.validate_http_request_headers(
        {"Host": "127.0.0.1:8787", "Origin": "https://evil.example.com", "Content-Type": "application/json"},
        require_json_content_type=True,
    )
    assert err_orig is not None and err_orig[0] == 403
    err_sfs = cns_cred_gateway.validate_http_request_headers(
        {"Host": "127.0.0.1:8787", "Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"},
        require_json_content_type=True,
    )
    assert err_sfs is not None and err_sfs[0] == 403

    # Simple-request text/plain rejected with 415 on POST
    err_ct = cns_cred_gateway.validate_http_request_headers(
        {"Host": "127.0.0.1:8787", "Content-Type": "text/plain"},
        require_json_content_type=True,
    )
    assert err_ct is not None and err_ct[0] == 415


def test_missing_vault_ref_does_not_burn_single_use_approval_token(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "cns" / "action_policy.yaml").write_text(
        "version: '1'\ndefault_effect: deny\nrules:\n"
        "  - id: ask-write\n    effect: ask\n    tools: ['openapi:*']\n    effect_classes: ['write']\n",
        encoding="utf-8",
    )
    gw = cns_cred_gateway.CredentialGateway(
        repo,
        allowed_hosts=["api.example.com"],
        resolve_dns=False,
        transport_fn=lambda **_kw: {"status_code": 200, "headers": {}, "body": b'{"ok":true}'},
    )
    req_payload = {
        "method": "POST",
        "url": "https://api.example.com/items",
        "tool": "openapi:demo.createItem",
        "effect_class": "write",
        "actor": "worker-1",
        "profile": "core",
        "credential_ref": "missing_secret_ref",
        "auth_scheme": "bearer",
    }
    first = gw.handle_request(req_payload)
    assert first["ok"] is False and first["outcome_state"] == "needs_human"
    ap = cns_action_policy.approve_action(repo, first["approval_request_id"], approver="owner")
    token = ap["approval_token"]

    # Calling with missing vault ref fails custody WITHOUT consuming the single-use token
    miss = gw.handle_request({**req_payload, "approval_token": token})
    assert miss["ok"] is False and miss["verdict"] == "deny_credential_custody"

    # Once vault ref is stored, the SAME single-use token succeeds once and then cannot replay
    cns_cred_gateway.store_vault_credential(repo, "missing_secret_ref", "tok_live_987654")
    ok = gw.handle_request({**req_payload, "approval_token": token})
    assert ok["ok"] is True
    replay = gw.handle_request({**req_payload, "approval_token": token})
    assert replay["ok"] is False and replay["approval_verdict"] == "deny_replayed"
