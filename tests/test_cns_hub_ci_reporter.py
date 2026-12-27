"""Unit, static security lint, and regression tests for SwarmCNS Hub CI reporter (S1-03)."""

from __future__ import annotations

import ast
import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPORTER_DIR = ROOT / "actions" / "cns-hub-report"
REPORTER_PY = REPORTER_DIR / "report.py"
REPORTER_ACTION = REPORTER_DIR / "action.yml"
REPORTER_LICENSE = REPORTER_DIR / "LICENSE"
PROOF_CHECK_ACTION = ROOT / "actions" / "cns-proof-check" / "action.yml"
EXAMPLE_WORKFLOW = ROOT / "examples" / "ci" / "cns-hub-report.yml"

SHA40_RE = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
HEAD_SHA = "a" * 40
BASE_SHA = "b" * 40
ALT_SHA = "c" * 40


def _load_reporter():
    spec = importlib.util.spec_from_file_location("cns_hub_report", str(REPORTER_PY))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cns_hub_report"] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_zip(entries: dict[str, bytes], *, symlink_names: set[str] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)
            if symlink_names and name in symlink_names:
                info.external_attr = (0o120777 << 16)
            else:
                info.external_attr = (0o100644 << 16)
            zf.writestr(info, data)
    return buf.getvalue()


def _sample_packet(*, head_sha: str = HEAD_SHA, legacy: bool = False) -> dict[str, Any]:
    pkt: dict[str, Any] = {
        "schema_version": 1,
        "verdict": "pass_verified",
        "passed": True,
        "strict_scope": True,
        "pr_number": 42,
        "head_sha": head_sha,
        "base_sha": BASE_SHA,
        "cards": [{"id": "S1-01", "status": "done"}],
        "receipts": {"total": 1, "valid": 1, "drifted": 0},
        "cross_model": {
            "required": True,
            "distinct": True,
            "pairs": [{"writer_family": "gemini", "auditor_family": "claude"}],
        },
        "signed_commits": {"required": False, "all_signed": True},
        "blast_radius": {"changed_files": 2, "changed_lines": 40},
        "base_policy_weakening_detected": False,
        "acceptance_tampered": False,
    }
    if legacy:
        pkt["marker"] = "<!-- eos-pr-summary -->"
        pkt["markdown"] = "<!-- eos-pr-summary -->\nOK from /Users/secret-dev/repo"
        pkt["eos_legacy_field"] = "should-be-dropped"
    return pkt


def _sample_envelope(rep: Any, *, auto_merge_mode: str = "pr_eval_only", eval_obj: dict[str, Any] | None = None) -> tuple[dict[str, Any], bytes, str]:
    trig = rep.verify_triggering_run(
        {
            "id": 9001,
            "run_attempt": 1,
            "event": "pull_request",
            "status": "completed",
            "conclusion": "success",
            "path": ".github/workflows/cns-hub-eval.yml@refs/heads/main",
            "head_sha": HEAD_SHA,
            "actor_id": 999999,  # maintainer re-runner — must NEVER be used as author
        },
        expected_stage1_workflow_path=".github/workflows/cns-hub-eval.yml",
        expected_head_sha=HEAD_SHA,
    )
    pr_info = rep.verify_live_pr_and_files(
        {
            "number": 42,
            "state": "open",
            "base": {"ref": "main", "sha": BASE_SHA},
            "head": {"sha": HEAD_SHA},
            "user": {"id": 12345, "login": "alice"},
        },
        [{"filename": "bots/u12345/bot.py", "status": "added"}],
        default_branch="main",
        expected_head_sha=HEAD_SHA,
        packet_head_sha=HEAD_SHA,
    )
    proof_v1 = rep.project_proof_packet_v1(_sample_packet())
    eval_v1 = rep.project_eval_payload_v1(eval_obj)
    return rep.build_canonical_attestation(
        swarm_slug="acme/demo-duel",
        repo_full_name="acme/demo-duel",
        github_repo_id=777,
        default_branch="main",
        workflow_run_id=9002,
        run_attempt=1,
        runner_environment="github-hosted",
        triggering_info=trig,
        pr_info=pr_info,
        proof_v1=proof_v1,
        eval_v1=eval_v1,
        rig_json={"ide": "Antigravity", "models": ["gemini-4-neon"], "harness_source": "cns-cli"},
        auto_merge_mode=auto_merge_mode,
    )


def test_report_py_uses_stdlib_only() -> None:
    tree = ast.parse(REPORTER_PY.read_text(encoding="utf-8"), filename=str(REPORTER_PY))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    if hasattr(sys, "stdlib_module_names"):
        stdlib = set(sys.stdlib_module_names)
        non_stdlib = sorted(imported - stdlib)
    else:
        non_stdlib = []
        for mod_name in sorted(imported):
            if mod_name in sys.builtin_module_names:
                continue
            spec = importlib.util.find_spec(mod_name)
            origin = str((spec.origin if spec else "") or "")
            if spec is None or "site-packages" in origin or "dist-packages" in origin:
                non_stdlib.append(mod_name)
    assert non_stdlib == [], f"report.py must use pure stdlib only, found: {non_stdlib}"


def test_dual_read_prefers_cns_and_strips_legacy_eos_names() -> None:
    rep = _load_reporter()
    cns_bytes = json.dumps(_sample_packet(legacy=False)).encode("utf-8")
    eos_bytes = json.dumps(_sample_packet(legacy=True)).encode("utf-8")

    # Prefer cns-proof-packet.json when both present
    pkt, chosen = rep.load_proof_packet_from_artifacts(
        {"cns-proof-packet.json": cns_bytes, "eos-proof-packet.json": eos_bytes}
    )
    assert chosen == "cns-proof-packet.json"
    assert pkt["verdict"] == "pass_verified"

    # Fall back cleanly to legacy eos-proof-packet.json and emit ZERO legacy tokens
    pkt_leg, chosen_leg = rep.load_proof_packet_from_artifacts({"eos-proof-packet.json": eos_bytes})
    assert chosen_leg == "eos-proof-packet.json"
    proof_v1 = rep.project_proof_packet_v1(pkt_leg)
    serialized = json.dumps(proof_v1)
    assert "eos" not in serialized.lower()
    assert "agpl-3.0" not in serialized.lower()
    assert "epicos" not in serialized.lower()
    assert "/Users/" not in serialized


def test_triggering_run_and_head_sha_and_pr_user_id_anchor() -> None:
    rep = _load_reporter()

    # Valid triggering run (accepts @ref suffix)
    trig = rep.verify_triggering_run(
        {
            "id": 100,
            "run_attempt": 1,
            "event": "pull_request",
            "status": "completed",
            "conclusion": "success",
            "path": ".github/workflows/cns-hub-eval.yml@refs/heads/main",
            "head_sha": HEAD_SHA,
        },
        expected_stage1_workflow_path=".github/workflows/cns-hub-eval.yml",
        expected_head_sha=HEAD_SHA,
    )
    assert trig["triggering_run_id"] == 100
    assert trig["triggering_workflow_path"] == ".github/workflows/cns-hub-eval.yml"

    # Wrong event rejected
    with pytest.raises(rep.ReporterError, match="pull_request"):
        rep.verify_triggering_run(
            {
                "id": 100,
                "event": "push",
                "status": "completed",
                "conclusion": "success",
                "path": ".github/workflows/cns-hub-eval.yml",
                "head_sha": HEAD_SHA,
            },
            expected_stage1_workflow_path=".github/workflows/cns-hub-eval.yml",
            expected_head_sha=HEAD_SHA,
        )

    # Decoy workflow path rejected
    with pytest.raises(rep.ReporterError, match="path mismatch"):
        rep.verify_triggering_run(
            {
                "id": 100,
                "event": "pull_request",
                "status": "completed",
                "conclusion": "success",
                "path": ".github/workflows/decoy.yml",
                "head_sha": HEAD_SHA,
            },
            expected_stage1_workflow_path=".github/workflows/cns-hub-eval.yml",
            expected_head_sha=HEAD_SHA,
        )

    # Mismatched packet.head_sha rejected
    with pytest.raises(rep.ReporterError, match="packet head_sha"):
        rep.verify_live_pr_and_files(
            {
                "number": 42,
                "state": "open",
                "base": {"ref": "main", "sha": BASE_SHA},
                "head": {"sha": HEAD_SHA},
                "user": {"id": 12345, "login": "alice"},
            },
            [{"filename": "src/sol.py"}],
            default_branch="main",
            expected_head_sha=HEAD_SHA,
            packet_head_sha=ALT_SHA,
        )

    # Non-default base branch rejected
    with pytest.raises(rep.ReporterError, match="default branch"):
        rep.verify_live_pr_and_files(
            {
                "number": 42,
                "state": "open",
                "base": {"ref": "dev", "sha": BASE_SHA},
                "head": {"sha": HEAD_SHA},
                "user": {"id": 12345, "login": "alice"},
            },
            [{"filename": "src/sol.py"}],
            default_branch="main",
            expected_head_sha=HEAD_SHA,
            packet_head_sha=HEAD_SHA,
        )

    # Protected path rejected (.github, cns, evaluator, holdout, par_bots)
    for bad_path in (
        ".github/workflows/evil.yml",
        "cns/hub.yaml",
        "evaluator/harness.py",
        "holdout/cases.json",
        "par_bots/minimax/bot.py",
    ):
        with pytest.raises(rep.ReporterError, match="protected path"):
            rep.verify_live_pr_and_files(
                {
                    "number": 42,
                    "state": "open",
                    "base": {"ref": "main", "sha": BASE_SHA},
                    "head": {"sha": HEAD_SHA},
                    "user": {"id": 12345, "login": "alice"},
                },
                [{"filename": bad_path}],
                default_branch="main",
                expected_head_sha=HEAD_SHA,
                packet_head_sha=HEAD_SHA,
            )

    # Strictly anchors to live pr.user.id (never workflow_run.actor_id)
    env, raw_bytes, digest = _sample_envelope(rep)
    assert env["pr_author_id"] == 12345
    assert env["triggering_run_id"] == 9001
    assert env["workflow_run_id"] == 9002
    assert env["rig_json"]["ide"] == "Antigravity"
    assert hashlib.sha256(raw_bytes).hexdigest() == digest


def test_zip_bomb_and_envelope_size_caps() -> None:
    rep = _load_reporter()
    allowed = frozenset({"cns-proof-packet.json", "cns-hub-eval.json"})

    # Archive cap (>10 MiB)
    with pytest.raises(rep.ReporterError, match="archive exceeds"):
        rep.extract_artifact_files(b"x" * (rep.MAX_ZIP_BYTES + 1), allowed_names=allowed)

    # Entry cap (>2 MiB)
    big_zip = _make_zip({"cns-proof-packet.json": b"A" * (rep.MAX_ENTRY_BYTES + 10)})
    with pytest.raises(rep.ReporterError, match="exceeds"):
        rep.extract_artifact_files(big_zip, allowed_names=allowed)

    # Path traversal rejected
    trav_zip = _make_zip({"../cns-proof-packet.json": b"{}"})
    with pytest.raises(rep.ReporterError, match="Unsafe ZIP entry"):
        rep.extract_artifact_files(trav_zip, allowed_names=allowed)

    # Symlink rejected
    sym_zip = _make_zip({"cns-proof-packet.json": b"{}"}, symlink_names={"cns-proof-packet.json"})
    with pytest.raises(rep.ReporterError, match="Symlink entry"):
        rep.extract_artifact_files(sym_zip, allowed_names=allowed)

    # Raw envelope cap (>768 KiB)
    with pytest.raises(rep.ReporterError, match="raw payload exceeds"):
        rep.gzip_and_cap_envelope(b"a" * (rep.MAX_RAW_ENVELOPE_BYTES + 1))

    # Gzip cap (>256 KiB incompressible random payload)
    random_bytes = os.urandom(rep.MAX_GZIP_ENVELOPE_BYTES + 40_000)
    with pytest.raises(rep.ReporterError, match="gzipped payload exceeds"):
        rep.gzip_and_cap_envelope(random_bytes)

    # Normal small envelope compresses cleanly
    gz = rep.gzip_and_cap_envelope(json.dumps({"ok": True}).encode("utf-8"))
    assert json.loads(gzip.decompress(gz).decode("utf-8")) == {"ok": True}


def test_priv06_secret_local_path_and_bidi_scrub() -> None:
    rep = _load_reporter()

    # Strips invisible BiDi / ANSI cleanly on safe strings
    cleaned = rep.scrub_and_validate_payload({"note": "\x1b[31mclean\u202e text\U000e0001"})
    assert cleaned == {"note": "clean text"}

    # Fails closed on secrets, PRIV-06 private refs, local home paths, and legacy tokens
    bad_samples = [
        {"s": "ghp_" + ("A" * 24)},
        {"s": "sk-proj-" + ("B" * 24)},
        {"s": "-----BEGIN OPENSSH PRIVATE KEY-----"},
        {"s": "see .cns-local/notes.md"},
        {"s": "internal/private/dossier.md"},
        {"s": "stored at /Users/alice/workspace/repo"},
        {"s": "stored at /home/bob/secret"},
        {"eos_legacy": 1},
        {"marker": "<!-- eos-pr-summary -->"},
    ]
    for sample in bad_samples:
        with pytest.raises(rep.ReporterError):
            rep.scrub_and_validate_payload(sample)

    # /home/linuxbrew/ is shared system Homebrew, not personal home
    assert rep.scrub_and_validate_payload({"path": "/home/linuxbrew/.linuxbrew/bin/python3"})


def test_configurable_hub_url_and_oidc_post_and_runtime_kill_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    rep = _load_reporter()

    assert rep.resolve_hub_url("", env={}) == ("https://hub.swarmcns.ai", "https://hub.swarmcns.ai")
    assert rep.resolve_hub_url("", env={"CNS_HUB_URL": "https://staging-hub.swarmcns.ai/api/v1"}) == (
        "https://staging-hub.swarmcns.ai",
        "https://staging-hub.swarmcns.ai",
    )
    with pytest.raises(rep.ReporterError, match="loopback"):
        rep.resolve_hub_url("http://127.0.0.1:8787", allow_local=False)
    assert rep.resolve_hub_url("http://127.0.0.1:8787", allow_local=True) == (
        "http://127.0.0.1:8787",
        "http://127.0.0.1:8787",
    )

    # Zero-socket fake opener exercising real _http_json, mint_oidc_jwt, post_attestation,
    # runtime-status kill-switch, and atomic CAS squash-merge code paths hermetically.
    captured: dict[str, Any] = {}
    state: dict[str, Any] = {"auto_merge_paused": False, "status_code": 200}

    class _FakeResp:
        def __init__(self, status: int, payload: bytes, headers: dict[str, str] | None = None) -> None:
            self.status = status
            self._buf = io.BytesIO(payload)
            self.headers = headers or {}

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

    class _FakeOpener:
        def open(self, req: Any, timeout: int = 20) -> _FakeResp:
            _ = timeout
            url = str(req.full_url)
            method = str(req.get_method())
            hdrs = {k.lower(): v for k, v in req.header_items()}
            if method == "GET" and "/oidc?" in url:
                captured["oidc_url"] = url
                captured["oidc_auth"] = hdrs.get("authorization")
                return _FakeResp(200, json.dumps({"value": "test-oidc-jwt-value"}).encode("utf-8"))
            if method == "GET" and url.endswith("/api/v1/runtime-status"):
                code = int(state["status_code"])
                if code != 200:
                    raise rep.urllib.error.HTTPError(url, code, "err", {}, io.BytesIO(b'{"error":"down"}'))
                return _FakeResp(200, json.dumps({"auto_merge_paused": state["auto_merge_paused"]}).encode("utf-8"))
            if method == "POST" and url.endswith("/api/v1/attestations"):
                captured["post_url"] = url
                captured["content_encoding"] = hdrs.get("content-encoding")
                captured["content_type"] = hdrs.get("content-type")
                captured["auth"] = hdrs.get("authorization")
                captured["raw_gz"] = bytes(req.data or b"")
                return _FakeResp(201, b'{"status":"accepted"}')
            if method == "PUT" and url.endswith("/pulls/42/merge"):
                captured["merge_url"] = url
                captured["merge_body"] = json.loads((req.data or b"{}").decode("utf-8"))
                return _FakeResp(200, b'{"merged":true}')
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")

    monkeypatch.setattr(rep.urllib.request, "build_opener", lambda *_handlers: _FakeOpener())

    hub_url = "http://127.0.0.1:8787"
    jwt_tok = rep.mint_oidc_jwt(
        hub_url,
        env={
            "ACTIONS_ID_TOKEN_REQUEST_URL": f"{hub_url}/oidc",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req-secret",
        },
        allow_local=True,
    )
    assert jwt_tok == "test-oidc-jwt-value"
    assert "audience=http%3A%2F%2F127.0.0.1%3A8787" in captured["oidc_url"]
    assert captured["oidc_auth"] == "Bearer req-secret"

    _env, raw_bytes, digest = _sample_envelope(rep)
    gz = rep.gzip_and_cap_envelope(raw_bytes)
    st, resp = rep.post_attestation(hub_url, gz, jwt_tok, allow_local=True)
    assert st == 201 and resp["status"] == "accepted"
    assert captured["post_url"] == "http://127.0.0.1:8787/api/v1/attestations"
    assert captured["content_encoding"] == "gzip"
    assert captured["content_type"] == "application/json"
    assert captured["auth"] == "Bearer test-oidc-jwt-value"
    assert hashlib.sha256(gzip.decompress(captured["raw_gz"])).hexdigest() == digest

    # runtime-status allowed when auto_merge_paused is strictly False
    assert rep.check_runtime_status_auto_merge_allowed(hub_url, env={}, allow_local=True) == (True, "ok")
    # env kill-switch overrides runtime-status
    assert rep.check_runtime_status_auto_merge_allowed(
        hub_url, env={"CNS_AUTO_MERGE_PAUSED": "true"}, allow_local=True
    ) == (False, "env_auto_merge_paused")
    # remote kill-switch halts auto-merge
    state["auto_merge_paused"] = True
    assert rep.check_runtime_status_auto_merge_allowed(hub_url, env={}, allow_local=True) == (
        False,
        "hub_auto_merge_paused",
    )
    # non-200 runtime-status fails closed
    state["auto_merge_paused"] = False
    state["status_code"] = 500
    assert rep.check_runtime_status_auto_merge_allowed(hub_url, env={}, allow_local=True) == (
        False,
        "runtime_status_http_500",
    )

    # Atomic CAS squash-merge pins exact evaluated head_sha
    m_st, m_resp = rep.squash_merge_pr_cas(
        f"{hub_url}/repos/acme/demo", 42, HEAD_SHA, "gh-tok", allow_local=True
    )
    assert m_st == 200 and m_resp["merged"] is True
    assert captured["merge_url"] == "http://127.0.0.1:8787/repos/acme/demo/pulls/42/merge"
    assert captured["merge_body"] == {"merge_method": "squash", "sha": HEAD_SHA}


def test_staging_key_header_sent_only_to_hub_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    rep = _load_reporter()
    seen_headers: list[tuple[str, str, dict[str, str]]] = []

    class _FakeResp:
        def __init__(self, status: int, payload: bytes) -> None:
            self.status = status
            self._buf = io.BytesIO(payload)
            self.headers: dict[str, str] = {}

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

    class _FakeOpener:
        def open(self, req: Any, timeout: int = 20) -> _FakeResp:
            _ = timeout
            hdrs = {k.lower(): v for k, v in req.header_items()}
            seen_headers.append((str(req.get_method()), str(req.full_url), hdrs))
            if req.full_url.endswith("/api/v1/runtime-status"):
                return _FakeResp(200, b'{"auto_merge_paused":false}')
            if req.full_url.endswith("/api/v1/attestations"):
                return _FakeResp(201, b'{"status":"accepted"}')
            if req.full_url.endswith("/pulls/42/merge"):
                return _FakeResp(200, b'{"merged":true}')
            raise AssertionError(f"Unexpected URL: {req.full_url}")

    monkeypatch.setattr(rep.urllib.request, "build_opener", lambda *_handlers: _FakeOpener())

    hub_url = "http://127.0.0.1:8787"
    _env, raw_bytes, _digest = _sample_envelope(rep)
    gz = rep.gzip_and_cap_envelope(raw_bytes)

    # Unset -> header omitted
    monkeypatch.delenv("CNS_HUB_STAGING_KEY", raising=False)
    rep.post_attestation(hub_url, gz, "tok", allow_local=True)
    rep.check_runtime_status_auto_merge_allowed(hub_url, allow_local=True)
    assert "x-hub-staging-key" not in seen_headers[0][2]
    assert "x-hub-staging-key" not in seen_headers[1][2]

    # Set via env -> header attached to Hub requests ONLY (never GitHub CAS merge)
    seen_headers.clear()
    monkeypatch.setenv("CNS_HUB_STAGING_KEY", "stg-secret-key-123")
    rep.post_attestation(hub_url, gz, "tok", allow_local=True)
    rep.check_runtime_status_auto_merge_allowed(hub_url, allow_local=True)
    rep.squash_merge_pr_cas(f"{hub_url}/repos/acme/demo", 42, HEAD_SHA, "gh-tok", allow_local=True)
    assert seen_headers[0][2]["x-hub-staging-key"] == "stg-secret-key-123"
    assert seen_headers[1][2]["x-hub-staging-key"] == "stg-secret-key-123"
    assert "x-hub-staging-key" not in seen_headers[2][2]


def test_action_yml_exposes_optional_staging_key_without_clobbering_env() -> None:
    doc = yaml.safe_load(REPORTER_ACTION.read_text(encoding="utf-8"))
    assert "staging-key" in doc["inputs"]
    assert doc["inputs"]["staging-key"]["default"] == ""
    submit_step = next(s for s in doc["runs"]["steps"] if s.get("id") == "run_submit")
    assert "CNS_HUB_STAGING_KEY" not in (submit_step.get("env") or {})
    assert (submit_step.get("env") or {}).get("INPUT_CNS_HUB_STAGING_KEY") == "${{ inputs.staging-key }}"
    assert 'if [ -n "$INPUT_CNS_HUB_STAGING_KEY" ]; then export CNS_HUB_STAGING_KEY="$INPUT_CNS_HUB_STAGING_KEY"; fi' in str(
        submit_step.get("run") or ""
    )


def test_auto_merge_modes_and_author_slot_dir_enforcement() -> None:
    rep = _load_reporter()

    # pr_eval_only never merges
    env_eval, _, _ = _sample_envelope(rep, auto_merge_mode="pr_eval_only")
    assert rep.evaluate_auto_merge(auto_merge_mode="pr_eval_only", envelope=env_eval, pr_files=[]) == (
        False,
        "mode_no_merge",
    )

    # author_slot_dir enforces bots/u<pr.user.id>/ and 100644-only
    env_slot, _, _ = _sample_envelope(rep, auto_merge_mode="author_slot_dir")
    ok_files = [{"filename": "bots/u12345/bot.py", "status": "added", "bytes": 120}]
    assert rep.evaluate_auto_merge(
        auto_merge_mode="author_slot_dir",
        envelope=env_slot,
        pr_files=ok_files,
        tree_modes={"bots/u12345/bot.py": "100644"},
    ) == (True, "ok")

    # Wrong user ID slot denied
    assert rep.evaluate_auto_merge(
        auto_merge_mode="author_slot_dir",
        envelope=env_slot,
        pr_files=[{"filename": "bots/u99999/bot.py", "status": "added"}],
        tree_modes={"bots/u99999/bot.py": "100644"},
    ) == (False, "slot_user_id_mismatch")

    # par_bots protected
    assert rep.evaluate_auto_merge(
        auto_merge_mode="author_slot_dir",
        envelope=env_slot,
        pr_files=[{"filename": "par_bots/greedy/bot.py", "status": "modified"}],
        tree_modes={"par_bots/greedy/bot.py": "100644"},
    ) == (False, "par_bots_protected")

    # Executable / symlink mode denied
    for bad_mode in ("100755", "120000", "160000"):
        assert rep.evaluate_auto_merge(
            auto_merge_mode="author_slot_dir",
            envelope=env_slot,
            pr_files=ok_files,
            tree_modes={"bots/u12345/bot.py": bad_mode},
        ) == (False, "non_100644_file_mode")

    # lean_oracle requires all 5 audit flags + provisional_window_days == 0
    full_lean_eval = {
        "verification_oracle": "lean4_kernel",
        "metric_name": "proof_check",
        "metric_direction": "pass_fail",
        "passed": True,
        "provisional_window_days": 0,
        "lean_audit": {flag: True for flag in rep.VALID_LEAN_AUDIT_FLAGS},
    }
    env_lean, _, _ = _sample_envelope(rep, auto_merge_mode="lean_oracle", eval_obj=full_lean_eval)
    assert rep.evaluate_auto_merge(auto_merge_mode="lean_oracle", envelope=env_lean, pr_files=[]) == (True, "ok")

    prov_lean_eval = {**full_lean_eval, "provisional_window_days": 7}
    env_lean_prov, _, _ = _sample_envelope(rep, auto_merge_mode="lean_oracle", eval_obj=prov_lean_eval)
    assert rep.evaluate_auto_merge(auto_merge_mode="lean_oracle", envelope=env_lean_prov, pr_files=[]) == (
        False,
        "provisional_window_active",
    )

    # skeptic_verified accepts trusted check-run or non-author APPROVED review at exact head_sha
    env_sk, _, _ = _sample_envelope(rep, auto_merge_mode="skeptic_verified")
    assert rep.evaluate_auto_merge(
        auto_merge_mode="skeptic_verified",
        envelope=env_sk,
        pr_files=[],
        check_runs=[{"name": "cns-skeptic", "status": "completed", "conclusion": "success", "head_sha": HEAD_SHA}],
        trusted_skeptic_source="cns-skeptic",
    ) == (True, "ok_check_run")
    # Self-approval rejected
    assert rep.evaluate_auto_merge(
        auto_merge_mode="skeptic_verified",
        envelope=env_sk,
        pr_files=[],
        reviews=[{"state": "APPROVED", "commit_id": HEAD_SHA, "user": {"id": 12345}}],
    ) == (False, "trusted_skeptic_approval_missing")
    # Non-author approval on exact head_sha accepted
    assert rep.evaluate_auto_merge(
        auto_merge_mode="skeptic_verified",
        envelope=env_sk,
        pr_files=[],
        reviews=[{"state": "APPROVED", "commit_id": HEAD_SHA, "user": {"id": 67890}}],
    ) == (True, "ok_review")


def test_static_security_lint_action_license_and_example_workflow() -> None:
    lic = REPORTER_LICENSE.read_text(encoding="utf-8")
    assert "Apache License" in lic and "Version 2.0, January 2004" in lic

    for path in (REPORTER_ACTION, EXAMPLE_WORKFLOW, PROOF_CHECK_ACTION):
        raw = path.read_text(encoding="utf-8")
        doc = yaml.safe_load(raw)
        assert isinstance(doc, dict)
        non_comment = "\n".join(ln for ln in raw.splitlines() if not ln.lstrip().startswith("#"))
        assert "pull_request_target" not in non_comment, f"Forbidden pull_request_target in {path}"
        assert "AGPL-3.0" not in raw
        assert "epicos.dev" not in raw

        # Zero ${{ github.event.* }} or ${{ inputs.* }} inside run:
        for step in (doc.get("runs") or {}).get("steps") or []:
            run_body = str(step.get("run") or "")
            assert "${{ github.event." not in run_body, f"Unsafe event interpolation in {path}"
            assert "${{ inputs." not in run_body, f"Unsafe inputs interpolation in {path}"
            uses = step.get("uses")
            if isinstance(uses, str) and not uses.startswith("swarmcns/swarmcns/") and not uses.startswith("./"):
                assert SHA40_RE.fullmatch(uses.strip()), f"Unpinned uses in {path}: {uses!r}"

        for job in (doc.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                run_body = str(step.get("run") or "")
                assert "${{ github.event." not in run_body, f"Unsafe event interpolation in {path}"
                assert "${{ inputs." not in run_body, f"Unsafe inputs interpolation in {path}"
                uses = step.get("uses")
                if isinstance(uses, str):
                    assert SHA40_RE.fullmatch(uses.strip()), f"Unpinned uses in {path}: {uses!r}"

    # Example workflow specifics
    ex_doc = yaml.safe_load(EXAMPLE_WORKFLOW.read_text(encoding="utf-8"))
    ex_raw = EXAMPLE_WORKFLOW.read_text(encoding="utf-8")
    assert ex_doc["permissions"] == {}
    assert "actions/attest-build-provenance@" in ex_raw
    assert "retention-days: 1" in ex_raw
    assert "persist-credentials: false" in ex_raw
    assert ex_doc["jobs"]["preflight-gate"]["timeout-minutes"] <= 10
    assert ex_doc["jobs"]["eval-pr"]["timeout-minutes"] <= 10
    stage2 = ex_doc["jobs"]["report-and-automerge"]
    assert stage2["timeout-minutes"] <= 10
    assert stage2["concurrency"] == {
        "group": "cns-hub-automerge-main",
        "cancel-in-progress": False,
    }


def test_proof_check_action_reads_runtime_cli_and_min_version_from_base_sha(tmp_path: Path) -> None:
    action_doc = yaml.safe_load(PROOF_CHECK_ACTION.read_text(encoding="utf-8"))
    assert "hub-attest" in action_doc["inputs"]
    assert "cns-proof-json-path" in action_doc["outputs"]

    run_script = action_doc["runs"]["steps"][1]["run"]
    m = re.search(r"python3?\s+- <<'PY'\n(.*?)\n\s*PY\b", run_script, re.DOTALL)
    assert m
    raw_lines = m.group(1).splitlines()
    non_empty = [ln for ln in raw_lines if ln.strip()]
    indent = min(len(ln) - len(ln.lstrip(" ")) for ln in non_empty)
    src = "\n".join(ln[indent:] if len(ln) >= indent else "" for ln in raw_lines)

    fn_match = re.search(r"def _parse_repo_cfg_meta\(.*?\n\s*return runtime_mode, min_ver\n", src, re.DOTALL)
    assert fn_match
    assert "git" in fn_match.group(0) and "show" in fn_match.group(0)

    # Create real git repo where base has runtime: cli, min_cns_version: "2.10.0"
    # and PR tries to downgrade to runtime: vendored, min_cns_version: "0.1.0" + plant cns/epic.py
    repo = tmp_path / "thin_base_repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        'runtime: cli\nmin_cns_version: "2.10.0"\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "cns/cns_repo_config.yaml"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True)
    base_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

    # PR branch tampers with config and plants rogue cns/epic.py
    subprocess.run(["git", "-C", str(repo), "checkout", "-qb", "pr-evil"], check=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        'runtime: vendored\nmin_cns_version: "0.1.0"\n',
        encoding="utf-8",
    )
    (repo / "cns" / "epic.py").write_text("raise RuntimeError('PWNED')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "cns/cns_repo_config.yaml", "cns/epic.py"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "evil pr"], check=True)

    ns: dict[str, Any] = {"subprocess": subprocess, "re": re, "yaml": yaml, "repo_root": repo}
    exec(compile(fn_match.group(0), "parse_cfg.py", "exec"), ns)
    parse_fn = ns["_parse_repo_cfg_meta"]

    # Base SHA strictly wins over untrusted working tree!
    assert parse_fn(base_sha) == ("cli", "2.10.0")
    # Invalid/unresolvable base_sha fails closed to "cli" rather than trusting working tree
    assert parse_fn("deadbeef" * 5) == ("cli", "")
    # Malformed / option-like base_sha fails closed to "cli" as well (P2 #8)
    assert parse_fn("-evil") == ("cli", "")
    assert parse_fn("bad ref;id") == ("cli", "")

    # Verify _cli_blob_exists_at_base rejects PR-planted cns/epic.py when base has no runtime key
    blob_fn_match = re.search(r"def _cli_blob_exists_at_base\(.*?\n\s*return t_proc\.returncode == 0 and t_proc\.stdout\.strip\(\) == \"blob\"\n", src, re.DOTALL)
    assert blob_fn_match
    exec(compile(blob_fn_match.group(0), "blob_chk.py", "exec"), ns)
    blob_fn = ns["_cli_blob_exists_at_base"]
    assert blob_fn("cns/epic.py", base_sha) is False
    assert blob_fn("cns/cns_repo_config.yaml", base_sha) is True
    assert blob_fn("cns/cns_repo_config.yaml", "-evil") is False


def test_action_yml_leaves_hub_url_optional_for_env_override() -> None:
    doc = yaml.safe_load(REPORTER_ACTION.read_text(encoding="utf-8"))
    assert doc["inputs"]["hub-url"]["default"] == ""
    submit_step = next(s for s in doc["runs"]["steps"] if s.get("id") == "run_submit")
    run_body = str(submit_step.get("run") or "")
    assert 'if [ -n "$HUB_URL" ]; then ARGS+=(--hub-url "$HUB_URL"); fi' in run_body
    # Ensure unconditional --hub-url "$HUB_URL" is absent from ARGS=(...)
    args_block = re.search(r"ARGS=\((.*?)\)", run_body, re.DOTALL)
    assert args_block and "--hub-url" not in args_block.group(1)


def test_stage2_prepare_uses_github_run_id_not_triggering_run_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rep = _load_reporter()

    # build_canonical_attestation rejects equal workflow_run_id and triggering_run_id
    trig = rep.verify_triggering_run(
        {
            "id": 9001,
            "run_attempt": 1,
            "event": "pull_request",
            "status": "completed",
            "conclusion": "success",
            "path": ".github/workflows/cns-hub-eval.yml@refs/heads/main",
            "head_sha": HEAD_SHA,
        },
        expected_stage1_workflow_path=".github/workflows/cns-hub-eval.yml",
        expected_head_sha=HEAD_SHA,
    )
    pr_info = rep.verify_live_pr_and_files(
        {
            "number": 42,
            "state": "open",
            "base": {"ref": "main", "sha": BASE_SHA},
            "head": {"sha": HEAD_SHA},
            "user": {"id": 12345, "login": "alice"},
        },
        [{"filename": "bots/u12345/bot.py", "status": "added"}],
        default_branch="main",
        expected_head_sha=HEAD_SHA,
        packet_head_sha=HEAD_SHA,
    )
    with pytest.raises(rep.ReporterError, match="must differ"):
        rep.build_canonical_attestation(
            swarm_slug="acme/demo-duel",
            repo_full_name="acme/demo-duel",
            github_repo_id=777,
            default_branch="main",
            workflow_run_id=9001,
            run_attempt=1,
            runner_environment="github-hosted",
            triggering_info=trig,
            pr_info=pr_info,
            proof_v1=rep.project_proof_packet_v1(_sample_packet()),
            eval_v1=None,
            rig_json={},
            auto_merge_mode="pr_eval_only",
        )

    event_file = tmp_path / "event.json"
    event_file.write_text(
        json.dumps(
            {
                "repository": {"id": 777, "default_branch": "main"},
                "workflow_run": {
                    "id": 9001,
                    "run_attempt": 1,
                    "event": "pull_request",
                    "status": "completed",
                    "conclusion": "success",
                    "path": ".github/workflows/cns-hub-eval.yml@refs/heads/main",
                    "head_sha": HEAD_SHA,
                    "pull_requests": [{"number": 42, "head": {"sha": HEAD_SHA}}],
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/demo-duel")
    monkeypatch.setenv("GH_TOKEN", "fake-token")

    proof_zip = _make_zip({"cns-proof-packet.json": json.dumps(_sample_packet()).encode("utf-8")})
    monkeypatch.setattr(rep, "_download_github_artifact_zip", lambda *_a, **_kw: proof_zip)

    def _fake_http(url: str, **_kw: Any) -> tuple[int, dict[str, Any], dict[str, str]]:
        if "/actions/runs/9001/artifacts" in url:
            return (200, {"artifacts": [{"name": "cns-proof-packet", "expired": False, "archive_download_url": "https://api.github.com/repos/acme/demo-duel/actions/artifacts/1/zip"}]}, {})
        if url.endswith("/pulls/42"):
            return (200, {"number": 42, "state": "open", "base": {"ref": "main", "sha": BASE_SHA}, "head": {"sha": HEAD_SHA}, "user": {"id": 12345, "login": "alice"}}, {})
        if "/pulls/42/files" in url:
            return (200, {"_items": [{"filename": "bots/u12345/bot.py", "status": "added"}]}, {})
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(rep, "_http_json", _fake_http)

    # Missing GITHUB_RUN_ID fails closed
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    ns_args = rep._build_parser().parse_args(["prepare", "--out-dir", str(tmp_path / "out1")])
    with pytest.raises(rep.ReporterError, match="GITHUB_RUN_ID"):
        rep._do_prepare(ns_args)

    # Equal GITHUB_RUN_ID and triggering workflow_run.id fails closed
    monkeypatch.setenv("GITHUB_RUN_ID", "9001")
    with pytest.raises(rep.ReporterError, match="must differ"):
        rep._do_prepare(ns_args)

    # Distinct Stage 2 GITHUB_RUN_ID / GITHUB_RUN_ATTEMPT succeed
    monkeypatch.setenv("GITHUB_RUN_ID", "9002")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "3")
    out2 = tmp_path / "out2"
    ns_args2 = rep._build_parser().parse_args(["prepare", "--out-dir", str(out2)])
    assert rep._do_prepare(ns_args2) == 0
    att = json.loads((out2 / rep.ATTESTATION_FILENAME).read_text(encoding="utf-8"))
    assert att["triggering_run_id"] == 9001
    assert att["workflow_run_id"] == 9002
    assert att["run_attempt"] == 3


def test_pagination_truncation_and_tree_blob_size_enforcement(monkeypatch: pytest.MonkeyPatch) -> None:
    rep = _load_reporter()

    # _fetch_paginated_github fails closed if Link: rel="next" remains after max_pages
    calls = {"n": 0}

    def _fake_paged(url: str, **_kw: Any) -> tuple[int, dict[str, Any], dict[str, str]]:
        calls["n"] += 1
        return (
            200,
            {"_items": [{"filename": f"f{calls['n']}.py"}]},
            {"Link": f'<https://api.github.com/repos/acme/demo/pulls/1/files?page={calls["n"] + 1}>; rel="next"'},
        )

    monkeypatch.setattr(rep, "_http_json", _fake_paged)
    with pytest.raises(rep.ReporterError, match="pagination exceeded"):
        rep._fetch_paginated_github(
            "https://api.github.com/repos/acme/demo/pulls/1/files?per_page=100",
            headers={},
            max_pages=2,
        )
    assert calls["n"] == 2

    # _fetch_tree_modes fails closed when truncated=True
    monkeypatch.setattr(
        rep,
        "_http_json",
        lambda *_a, **_kw: (200, {"truncated": True, "tree": [{"path": "bots/u12345/bot.py", "mode": "100644", "size": 10}]}, {}),
    )
    with pytest.raises(rep.ReporterError, match="truncated"):
        rep._fetch_tree_modes("https://api.github.com/repos/acme/demo", HEAD_SHA, headers={})

    # _fetch_tree_modes retains blob sizes alongside modes
    monkeypatch.setattr(
        rep,
        "_http_json",
        lambda *_a, **_kw: (
            200,
            {
                "truncated": False,
                "tree": [{"path": "bots/u12345/bot.py", "mode": "100644", "size": rep.MAX_SLOT_TOTAL_BYTES + 1}],
            },
            {},
        ),
    )
    modes = rep._fetch_tree_modes("https://api.github.com/repos/acme/demo", HEAD_SHA, headers={})
    assert modes == {"bots/u12345/bot.py": {"mode": "100644", "size": rep.MAX_SLOT_TOTAL_BYTES + 1}}

    # Live-shaped PR file entry (NO "bytes" key) enforces MAX_SLOT_TOTAL_BYTES via tree_modes size
    ok, reason = rep.validate_author_slot_files(
        [{"filename": "bots/u12345/bot.py", "status": "added"}],
        pr_author_id=12345,
        tree_modes=modes,
    )
    assert (ok, reason) == (False, "slot_size_exceeded")

    # Missing size for added/modified slot file fails closed
    ok_miss, reason_miss = rep.validate_author_slot_files(
        [{"filename": "bots/u12345/bot.py", "status": "added"}],
        pr_author_id=12345,
        tree_modes={"bots/u12345/bot.py": {"mode": "100644"}},
    )
    assert (ok_miss, reason_miss) == (False, "missing_slot_file_size")

    # Removed file without size passes
    ok_rm, reason_rm = rep.validate_author_slot_files(
        [{"filename": "bots/u12345/old.py", "status": "removed"}],
        pr_author_id=12345,
        tree_modes={},
    )
    assert (ok_rm, reason_rm) == (True, "ok")


def test_project_eval_payload_preserves_lean_and_empirical_audits() -> None:
    rep = _load_reporter()
    locked_sha = "a" * 64
    lean_proj = rep.project_eval_payload_v1(
        {
            "verification_oracle": "lean4_kernel",
            "metric_name": "theorems_verified",
            "metric_value": 1,
            "metric_direction": "pass_fail",
            "passed": True,
            "lean_audit": {
                "verify_harness_defeq_ok": True,
                "lean4checker_ok": True,
                "metaprog_clean": True,
                "non_vacuity_linked": True,
                "standard_axioms_only": True,
                "locked_statement_sha256": locked_sha,
                "axioms": ["propext", "Classical.choice", "Quot.sound"],
            },
        }
    )
    assert lean_proj["lean_audit"]["locked_statement_sha256"] == locked_sha
    assert lean_proj["lean_audit"]["axioms"] == ["propext", "Classical.choice", "Quot.sound"]

    emp_proj = rep.project_eval_payload_v1(
        {
            "verification_oracle": "empirical_repro",
            "metric_name": "accuracy",
            "metric_value": 0.91,
            "metric_direction": "maximize",
            "passed": True,
            "empirical_audit": {
                "blind_reseed_count": 3,
                "reseed_digests": [
                    {"idx": 0, "digest": "b" * 64},
                    {"idx": 1, "digest": "c" * 64},
                    {"idx": 2, "digest": "d" * 64},
                ],
                "lcb_score": 0.898,
                "compute_profile": "cpu_standard",
                "label_shuffle_canary_passed": True,
                "panel_blinded": True,
                "skeptic_families": ["claude", "gpt"],
                "writer_model_family": "gemini",
            },
        }
    )
    assert emp_proj["empirical_audit"]["blind_reseed_count"] == 3
    assert len(emp_proj["empirical_audit"]["reseed_digests"]) == 3
    assert emp_proj["empirical_audit"]["skeptic_families"] == ["claude", "gpt"]


def _build_local_batch_manifest(rep: Any, entries: list[dict[str, Any]], *, swarm_slug: str = "acme/demo-duel", heat_id: str = "heat-001", epoch_pack_id: str = "E01") -> dict[str, Any]:
    sorted_entries = sorted(entries, key=lambda e: (e["pr_number"], e["commit_sha"], e["submission_id"]))
    leaves = [rep._batch_hash_leaf(e) for e in sorted_entries]
    root, raw_proofs = rep._batch_compute_merkle_tree(leaves)
    manifest_sha = rep._batch_compute_manifest_sha256(
        swarm_slug=swarm_slug,
        heat_id=heat_id,
        epoch_pack_id=epoch_pack_id,
        merkle_root=root,
        entry_dicts=sorted_entries,
    )
    proof_records = [
        {
            "index": idx,
            "pr_number": e["pr_number"],
            "commit_sha": e["commit_sha"],
            "submission_id": e["submission_id"],
            "leaf_hash": leaves[idx],
            "proof": raw_proofs[idx],
        }
        for idx, e in enumerate(sorted_entries)
    ]
    return {
        "schema_version": 1,
        "kind": "batch_heat_attestation",
        "swarm_slug": swarm_slug,
        "heat_id": heat_id,
        "epoch_pack_id": epoch_pack_id,
        "merkle_root": root,
        "manifest_sha256": manifest_sha,
        "entry_count": len(sorted_entries),
        "entries": sorted_entries,
        "proofs": proof_records,
    }


def _sample_batch_entry(idx: int, *, eval_mode: str = "full_bracket", metric_value: int | float = 0.75, replay_sha256: str | None = None) -> dict[str, Any]:
    return {
        "pr_number": 100 + idx,
        "commit_sha": f"{idx:040x}",
        "author_github_id": 1000 + idx,
        "submission_id": f"sub-{idx:03d}",
        "eval_sha256": f"{(idx + 1):064x}",
        "metric_value": metric_value,
        "passed": True,
        "weight_class": "open",
        "eval_mode": eval_mode,
        "replay_sha256": replay_sha256,
    }


def test_project_eval_payload_preserves_and_validates_eval_mode_and_ranked_eligible() -> None:
    rep = _load_reporter()

    full_proj = rep.project_eval_payload_v1(
        {
            "verification_oracle": "deterministic_sandbox",
            "metric_name": "score",
            "metric_value": 1.25,
            "metric_direction": "maximize",
            "passed": True,
            "eval_mode": "full_bracket",
            "ranked_eligible": True,
        }
    )
    assert full_proj["eval_mode"] == "full_bracket"
    assert full_proj["ranked_eligible"] is True

    fast_proj = rep.project_eval_payload_v1(
        {
            "verification_oracle": "deterministic_sandbox",
            "metric_name": "score",
            "metric_value": 1.25,
            "metric_direction": "maximize",
            "passed": True,
            "eval_mode": "FAST_GATE",
            "ranked_eligible": False,
        }
    )
    assert fast_proj["eval_mode"] == "fast_gate"
    assert fast_proj["ranked_eligible"] is False

    absent_proj = rep.project_eval_payload_v1(
        {
            "verification_oracle": "deterministic_sandbox",
            "metric_name": "score",
            "metric_value": 1.0,
            "metric_direction": "maximize",
            "passed": True,
        }
    )
    assert "eval_mode" not in absent_proj
    assert "ranked_eligible" not in absent_proj

    for bad_mode in ("smoke", "", 123, True):
        with pytest.raises(rep.ReporterError) as exc_info:
            rep.project_eval_payload_v1({"passed": True, "eval_mode": bad_mode})
        assert exc_info.value.code == "invalid_eval_payload"

    for bad_ranked in ("true", "false", 1, 0):
        with pytest.raises(rep.ReporterError) as exc_info:
            rep.project_eval_payload_v1({"passed": True, "ranked_eligible": bad_ranked})
        assert exc_info.value.code == "invalid_eval_payload"


def test_fast_gate_and_ranked_eligible_false_fail_closed_before_post(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rep = _load_reporter()

    # 1. assert_ranked_attestation_eligible rejects top-level and nested eval flags
    for bad_payload in (
        {"eval_mode": "fast_gate"},
        {"eval_mode": "  FAST_GATE  "},
        {"ranked_eligible": False},
        {"eval": {"eval_mode": "fast_gate"}},
        {"eval": {"ranked_eligible": False}},
    ):
        with pytest.raises(rep.ReporterError) as exc_info:
            rep.assert_ranked_attestation_eligible(bad_payload)
        assert exc_info.value.code == "fast_gate_not_ranked_eligible"

    # 2. build_canonical_attestation rejects fast_gate and ranked_eligible=False
    for bad_eval in (
        {"passed": True, "eval_mode": "fast_gate"},
        {"passed": True, "ranked_eligible": False},
        {"passed": True, "eval_mode": "full_bracket", "ranked_eligible": False},
    ):
        with pytest.raises(rep.ReporterError) as exc_info:
            _sample_envelope(rep, eval_obj=bad_eval)
        assert exc_info.value.code == "fast_gate_not_ranked_eligible"

    # 3. post_attestation rejects BEFORE opening any HTTP socket
    opened = {"count": 0}

    def _forbid_opener(*_args: Any, **_kw: Any) -> Any:
        opened["count"] += 1
        raise AssertionError("HTTP opener must not be called for non-ranked attestation")

    monkeypatch.setattr(rep.urllib.request, "build_opener", _forbid_opener)
    for bad_env in (
        {"eval_mode": "fast_gate"},
        {"ranked_eligible": False},
        {"eval": {"eval_mode": "fast_gate", "passed": True}},
        {"eval": {"ranked_eligible": False, "passed": True}},
    ):
        gz = rep.gzip_and_cap_envelope(json.dumps(bad_env).encode("utf-8"))
        with pytest.raises(rep.ReporterError) as exc_info:
            rep.post_attestation("http://127.0.0.1:8787", gz, "jwt", allow_local=True)
        assert exc_info.value.code == "fast_gate_not_ranked_eligible"
    assert opened["count"] == 0

    with pytest.raises(rep.ReporterError) as exc_info:
        rep.post_attestation("http://127.0.0.1:8787", b"not-gzip", "jwt", allow_local=True)
    assert exc_info.value.code == "invalid_envelope_gzip"

    # 4. _do_submit rejects tampered prepared attestation even on --dry-run
    out_dir = tmp_path / "submit_fast"
    out_dir.mkdir()
    (out_dir / rep.ATTESTATION_FILENAME).write_text(
        json.dumps({"eval": {"eval_mode": "fast_gate", "passed": True}}),
        encoding="utf-8",
    )
    (out_dir / "cns-hub-context.json").write_text(json.dumps({"repo": "acme/demo"}), encoding="utf-8")
    ns_sub = rep._build_parser().parse_args(
        ["submit", "--out-dir", str(out_dir), "--hub-url", "http://127.0.0.1:8787", "--allow-local-hub", "--dry-run"]
    )
    with pytest.raises(rep.ReporterError) as exc_info:
        rep._do_submit(ns_sub)
    assert exc_info.value.code == "fast_gate_not_ranked_eligible"

    # 5. _do_prepare rejects fast_gate cns-hub-eval.json before writing attestation
    event_file = tmp_path / "event.json"
    event_file.write_text(
        json.dumps(
            {
                "repository": {"id": 777, "default_branch": "main"},
                "workflow_run": {
                    "id": 9001,
                    "run_attempt": 1,
                    "event": "pull_request",
                    "status": "completed",
                    "conclusion": "success",
                    "path": ".github/workflows/cns-hub-eval.yml@refs/heads/main",
                    "head_sha": HEAD_SHA,
                    "pull_requests": [{"number": 42, "head": {"sha": HEAD_SHA}}],
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/demo-duel")
    monkeypatch.setenv("GITHUB_RUN_ID", "9002")
    monkeypatch.setenv("GH_TOKEN", "fake-token")
    eval_zip = _make_zip(
        {
            "cns-proof-packet.json": json.dumps(_sample_packet()).encode("utf-8"),
            "cns-hub-eval.json": json.dumps(
                {
                    "verification_oracle": "deterministic_sandbox",
                    "metric_name": "score",
                    "metric_value": 1.0,
                    "metric_direction": "maximize",
                    "passed": True,
                    "eval_mode": "fast_gate",
                    "ranked_eligible": False,
                }
            ).encode("utf-8"),
        }
    )
    monkeypatch.setattr(rep, "_download_github_artifact_zip", lambda *_a, **_kw: eval_zip)
    monkeypatch.setattr(
        rep,
        "_http_json",
        lambda url, **_kw: (
            (200, {"artifacts": [{"name": "cns-proof-packet", "expired": False, "archive_download_url": "https://api.github.com/repos/acme/demo-duel/actions/artifacts/1/zip"}]}, {})
            if "/actions/runs/9001/artifacts" in url
            else (200, {"number": 42, "state": "open", "base": {"ref": "main", "sha": BASE_SHA}, "head": {"sha": HEAD_SHA}, "user": {"id": 12345, "login": "alice"}}, {})
            if url.endswith("/pulls/42")
            else (200, {"_items": [{"filename": "bots/u12345/bot.py", "status": "added"}]}, {})
        ),
    )
    out_prep = tmp_path / "prep_fast"
    ns_prep = rep._build_parser().parse_args(["prepare", "--out-dir", str(out_prep)])
    with pytest.raises(rep.ReporterError) as exc_info:
        rep._do_prepare(ns_prep)
    assert exc_info.value.code == "fast_gate_not_ranked_eligible"
    assert not (out_prep / rep.ATTESTATION_FILENAME).exists()


def test_batch_manifest_byte_for_byte_parity_with_hub_evaluator() -> None:
    rep = _load_reporter()
    hub_eval_dir = (
        Path(os.environ["HUB_EVALUATOR_DIR"])
        if os.environ.get("HUB_EVALUATOR_DIR")
        else (ROOT.parent / "hub-evaluator")
    )
    ref_path = hub_eval_dir / "runners" / "batch_heat" / "manifest.py"
    if not ref_path.is_file():
        pytest.skip("hub-evaluator manifest.py not present in this checkout")
    spec = importlib.util.spec_from_file_location("hub_eval_batch_manifest", str(ref_path))
    assert spec and spec.loader
    ref_mod = importlib.util.module_from_spec(spec)
    sys.modules["hub_eval_batch_manifest"] = ref_mod
    spec.loader.exec_module(ref_mod)

    for count in (1, 2, 3, 5, 64):
        entries = [
            _sample_batch_entry(
                i,
                metric_value=(i if i % 2 == 0 else i + 0.25),
                replay_sha256=(f"{(i + 10):064x}" if i % 3 == 0 else None),
            )
            for i in range(1, count + 1)
        ]
        # Pass unsorted entries to builder; builder sorts deterministically
        env = ref_mod.build_batch_heat_envelope(
            swarm_slug="acme/demo-duel",
            heat_id=f"heat-{count:02d}",
            epoch_pack_id="E01",
            entries=list(reversed(entries)),
        )
        ok, errs = ref_mod.verify_batch_heat_envelope(env)
        assert ok, errs
        clean, raw_bytes, digest = rep.validate_batch_manifest_for_post(env)
        ref_bytes = ref_mod.canonical_json_bytes(env)
        assert raw_bytes == ref_bytes
        assert clean["manifest_sha256"] == env["manifest_sha256"]
        assert digest == hashlib.sha256(ref_bytes).hexdigest()

    # Odd-node promotion: [A, B, C] root != [A, B, C, C] root
    three = [_sample_batch_entry(i) for i in (1, 2, 3)]
    four_dup = three + [{**_sample_batch_entry(3), "pr_number": 103, "commit_sha": f"{3:040x}"}]
    l3 = [rep._batch_hash_leaf(e) for e in three]
    l4 = [rep._batch_hash_leaf(e) for e in four_dup]
    r3, _ = rep._batch_compute_merkle_tree(l3)
    r4, _ = rep._batch_compute_merkle_tree(l4)
    assert r3 != r4


def test_batch_manifest_rejects_invalid_merkle_duplicates_cap_and_fast_gate(tmp_path: Path) -> None:
    rep = _load_reporter()
    base_entries = [_sample_batch_entry(1), _sample_batch_entry(2), _sample_batch_entry(3)]
    valid = _build_local_batch_manifest(rep, base_entries)
    clean, _raw, _digest = rep.validate_batch_manifest_for_post(valid)
    assert clean["entry_count"] == 3

    # Empty batch rejected
    empty_env = {**valid, "entry_count": 0, "entries": [], "proofs": []}
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(empty_env)
    assert exc_info.value.code == "invalid_batch_manifest"

    # Cap > 64 rejected
    too_many = [_sample_batch_entry(i) for i in range(1, 66)]
    over_env = _build_local_batch_manifest(rep, too_many)
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(over_env)
    assert exc_info.value.code == "invalid_batch_manifest"

    # Duplicate (pr_number, commit_sha) rejected
    dup_pc = [_sample_batch_entry(1), {**_sample_batch_entry(2), "pr_number": 101, "commit_sha": f"{1:040x}"}]
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(_build_local_batch_manifest(rep, dup_pc))
    assert exc_info.value.code == "invalid_batch_manifest"

    # Duplicate submission_id rejected
    dup_sid = [_sample_batch_entry(1), {**_sample_batch_entry(2), "submission_id": "sub-001"}]
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(_build_local_batch_manifest(rep, dup_sid))
    assert exc_info.value.code == "invalid_batch_manifest"

    # Unsorted entries rejected
    unsorted = {**valid, "entries": list(reversed(valid["entries"]))}
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(unsorted)
    assert exc_info.value.code == "invalid_batch_manifest"

    # fast_gate entry and ranked_eligible=False rejected fail-closed
    fg_entries = [_sample_batch_entry(1, eval_mode="fast_gate")]
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(_build_local_batch_manifest(rep, fg_entries))
    assert exc_info.value.code == "fast_gate_not_ranked_eligible"

    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post({**valid, "ranked_eligible": False})
    assert exc_info.value.code == "fast_gate_not_ranked_eligible"

    re_false_entries = [{**_sample_batch_entry(1), "ranked_eligible": False}]
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(_build_local_batch_manifest(rep, re_false_entries))
    assert exc_info.value.code == "fast_gate_not_ranked_eligible"

    # Tampered merkle_root rejected
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post({**valid, "merkle_root": "0" * 64})
    assert exc_info.value.code == "batch_merkle_mismatch"

    # Tampered manifest_sha256 rejected
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post({**valid, "manifest_sha256": "f" * 64})
    assert exc_info.value.code == "batch_manifest_digest_mismatch"

    # Tampered proof path rejected
    bad_proofs = [dict(p) for p in valid["proofs"]]
    bad_proofs[0]["proof"] = [{"position": "right", "hash": "1" * 64}]
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post({**valid, "proofs": bad_proofs})
    assert exc_info.value.code == "batch_merkle_mismatch"

    # Tampered entry metric_value rejected
    tampered_entries = [dict(e) for e in valid["entries"]]
    tampered_entries[0]["metric_value"] = 999.5
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post({**valid, "entries": tampered_entries})
    assert exc_info.value.code == "batch_merkle_mismatch"

    # Non-canonical metric_value (1.0 float instead of 1 int) rejected
    nc_entries = [{**_sample_batch_entry(1, metric_value=1)}]
    nc_env = _build_local_batch_manifest(rep, nc_entries)
    nc_env["entries"][0]["metric_value"] = 1.0
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(nc_env)
    assert exc_info.value.code == "invalid_batch_manifest"

    # Unexpected extra key rejected
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post({**valid, "extra": "nope"})
    assert exc_info.value.code == "invalid_batch_manifest"

    # PRIV-06 / legacy token inside heat_id rejected by scrub_and_validate_payload
    priv_env = _build_local_batch_manifest(rep, base_entries, heat_id="eos_local_heat")
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(priv_env)
    assert exc_info.value.code == "legacy_token_in_v1_payload"

    # Non-finite JSON constant rejected when loading file
    bad_file = tmp_path / "nan.json"
    bad_file.write_text('{"schema_version": 1, "x": NaN}', encoding="utf-8")
    with pytest.raises(rep.ReporterError) as exc_info:
        rep._load_batch_manifest_file(str(bad_file))
    assert exc_info.value.code == "invalid_batch_manifest"


def test_batch_manifest_cli_prepare_submit_run_and_http_post(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rep = _load_reporter()
    manifest = _build_local_batch_manifest(rep, [_sample_batch_entry(1), _sample_batch_entry(2), _sample_batch_entry(3)])
    manifest_file = tmp_path / "batch.json"
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")

    gh_out = tmp_path / "github_output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)

    # 1. prepare --batch-manifest writes canonical json + .gz + outputs
    out_dir = tmp_path / "batch_out"
    rc = rep.main(["prepare", "--batch-manifest", str(manifest_file), "--out-dir", str(out_dir)])
    assert rc == 0
    att_file = out_dir / rep.BATCH_ATTESTATION_FILENAME
    gz_file = out_dir / rep.BATCH_ENVELOPE_GZIP_FILENAME
    assert att_file.is_file() and gz_file.is_file()
    raw_bytes = att_file.read_bytes()
    att_sha = hashlib.sha256(raw_bytes).hexdigest()
    outputs = dict(ln.split("=", 1) for ln in gh_out.read_text(encoding="utf-8").splitlines() if "=" in ln)
    assert outputs["attestation-path"] == str(att_file)
    assert outputs["attestation-sha256"] == att_sha
    assert outputs["manifest-sha256"] == manifest["manifest_sha256"]
    assert outputs["envelope-path"] == str(gz_file)

    # 2. submit --batch-manifest --dry-run succeeds without OIDC/HTTP
    rc_dry = rep.main(
        [
            "submit",
            "--batch-manifest",
            str(manifest_file),
            "--out-dir",
            str(out_dir),
            "--hub-url",
            "http://127.0.0.1:8787",
            "--allow-local-hub",
            "--dry-run",
        ]
    )
    assert rc_dry == 0

    # 3. submit detects tampered prepared file
    saved = att_file.read_bytes()
    att_file.write_bytes(saved + b" ")
    ns_tamper = rep._build_parser().parse_args(
        ["submit", "--batch-manifest", str(manifest_file), "--out-dir", str(out_dir), "--hub-url", "http://127.0.0.1:8787", "--allow-local-hub", "--dry-run"]
    )
    with pytest.raises(rep.ReporterError) as exc_info:
        rep._do_submit(ns_tamper)
    assert exc_info.value.code == "batch_manifest_digest_mismatch"
    att_file.write_bytes(saved)

    # 4. run --batch-manifest mints OIDC JWT and POSTs gzipped envelope to /api/v1/attestations/batch
    captured: dict[str, Any] = {}

    class _FakeResp:
        def __init__(self, status: int, payload: bytes) -> None:
            self.status = status
            self._buf = io.BytesIO(payload)
            self.headers: dict[str, str] = {}

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

    class _FakeOpener:
        def open(self, req: Any, timeout: int = 20) -> _FakeResp:
            _ = timeout
            url = str(req.full_url)
            hdrs = {k.lower(): v for k, v in req.header_items()}
            if req.get_method() == "GET" and "/oidc?" in url:
                return _FakeResp(200, json.dumps({"value": "batch-oidc-jwt"}).encode("utf-8"))
            if req.get_method() == "POST" and url.endswith("/api/v1/attestations/batch"):
                captured["url"] = url
                captured["headers"] = hdrs
                captured["body"] = bytes(req.data or b"")
                return _FakeResp(201, b'{"status":"accepted","entries":3}')
            raise AssertionError(f"Unexpected call: {req.get_method()} {url}")

    monkeypatch.setattr(rep.urllib.request, "build_opener", lambda *_handlers: _FakeOpener())
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "http://127.0.0.1:8787/oidc")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "req-tok")
    monkeypatch.setenv("CNS_HUB_STAGING_KEY", "stg-batch-key")
    run_out = tmp_path / "batch_run"
    rc_run = rep.main(
        [
            "run",
            "--batch-manifest",
            str(manifest_file),
            "--out-dir",
            str(run_out),
            "--hub-url",
            "http://127.0.0.1:8787",
            "--allow-local-hub",
        ]
    )
    assert rc_run == 0
    assert captured["url"] == "http://127.0.0.1:8787/api/v1/attestations/batch"
    assert captured["headers"]["authorization"] == "Bearer batch-oidc-jwt"
    assert captured["headers"]["content-encoding"] == "gzip"
    assert captured["headers"]["content-type"] == "application/json"
    assert captured["headers"]["x-hub-staging-key"] == "stg-batch-key"
    posted = json.loads(gzip.decompress(captured["body"]).decode("utf-8"))
    assert posted["manifest_sha256"] == manifest["manifest_sha256"]
    assert posted["entry_count"] == 3

    # 5. post_batch_attestation fails closed before HTTP on tampered/fast_gate payload
    bad_gz = rep.gzip_and_cap_envelope(json.dumps({**manifest, "merkle_root": "0" * 64}).encode("utf-8"))
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.post_batch_attestation("http://127.0.0.1:8787", bad_gz, "jwt", allow_local=True)
    assert exc_info.value.code == "batch_merkle_mismatch"


def test_action_yml_batch_manifest_wiring_and_single_pr_preservation() -> None:
    doc = yaml.safe_load(REPORTER_ACTION.read_text(encoding="utf-8"))
    assert doc["inputs"]["batch-manifest"]["default"] == ""
    assert (
        doc["outputs"]["manifest-sha256"]["value"]
        == "${{ steps.run_prepare.outputs.manifest-sha256 || steps.run_submit.outputs.manifest-sha256 }}"
    )

    prep_step = next(s for s in doc["runs"]["steps"] if s.get("id") == "run_prepare")
    submit_step = next(s for s in doc["runs"]["steps"] if s.get("id") == "run_submit")
    assert prep_step["env"]["BATCH_MANIFEST"] == "${{ inputs.batch-manifest }}"
    assert 'if [ -n "$BATCH_MANIFEST" ]; then ARGS+=(--batch-manifest "$BATCH_MANIFEST"); fi' in prep_step["run"]
    assert submit_step["env"]["BATCH_MANIFEST"] == "${{ inputs.batch-manifest }}"
    assert 'if [ -n "$BATCH_MANIFEST" ]; then ARGS+=(--batch-manifest "$BATCH_MANIFEST"); fi' in submit_step["run"]

    attest_steps = [
        s for s in doc["runs"]["steps"] if str(s.get("uses") or "").startswith("actions/attest-build-provenance@")
    ]
    assert len(attest_steps) == 2
    single_step = next(s for s in attest_steps if "subject-path" in (s.get("with") or {}))
    batch_step = next(s for s in attest_steps if "subject-digest" in (s.get("with") or {}))

    assert "inputs.batch-manifest == ''" in single_step["if"]
    assert single_step["with"]["subject-path"] == "${{ steps.run_prepare.outputs.attestation-path }}"
    assert "inputs.batch-manifest != ''" in batch_step["if"]
    assert batch_step["with"]["subject-digest"] == "sha256:${{ steps.run_prepare.outputs.manifest-sha256 }}"
    assert batch_step["with"]["subject-name"] == "cns-hub-batch-attestation.json"
    assert single_step["uses"] == batch_step["uses"]


def test_rfc8785_float_canonical_json_and_hardening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rep = _load_reporter()

    cases: list[tuple[float, str]] = [
        (0.0, "0"),
        (-0.0, "0"),
        (1000.0, "1000"),
        (-42.75, "-42.75"),
        (0.00005, "0.00005"),
        (1e-5, "0.00001"),
        (1e-6, "0.000001"),
        (1e-7, "1e-7"),
        (1.23e-7, "1.23e-7"),
        (1e20, "100000000000000000000"),
        (1.2345678901234567e20, "123456789012345670000"),
        (1e21, "1e+21"),
        (1.23e21, "1.23e+21"),
    ]
    for val, expected in cases:
        assert rep._format_es_number(val) == expected
        assert rep._batch_canonical_json_bytes({"m": val}).decode("utf-8") == f'{{"m":{expected}}}'
    # Integers beyond MAX_SAFE_INTEGER also encode identically to ES2015 Number::toString
    assert rep._batch_canonical_json_bytes({"m": 10**21}).decode("utf-8") == '{"m":1e+21}'
    assert rep._batch_canonical_json_bytes({"m": 123456789012345673728}).decode("utf-8") == '{"m":123456789012345670000}'

    # _batch_require_finite_metric keeps integral floats > MAX_SAFE_INTEGER as float
    assert isinstance(rep._batch_require_finite_metric(1.2345678901234567e20), float)
    assert isinstance(rep._batch_require_finite_metric(1e21), float)
    assert type(rep._batch_require_finite_metric(float(9007199254740991))) is int

    # Live cross-check against Node.js JSON.stringify when available on PATH
    import shutil

    node_bin = shutil.which("node")
    if node_bin:
        js_vals = [v for v, _ in cases]
        node_out = subprocess.check_output(
            [node_bin, "-e", "const xs = JSON.parse(process.argv[1]); console.log(JSON.stringify(xs.map(x => JSON.stringify({m:x}))));", json.dumps(js_vals)],
            text=True,
        )
        js_serialized = json.loads(node_out)
        for (val, _expected), js_str in zip(cases, js_serialized):
            # JSON.parse converts -0.0 to 0 in argv, which also serializes as "0"
            assert rep._batch_canonical_json_bytes({"m": val}).decode("utf-8") == js_str

    # Cross-repo manifest.py envelope round-trip for 1e21 and 1.2345678901234567e20
    hub_eval_dir = (
        Path(os.environ["HUB_EVALUATOR_DIR"])
        if os.environ.get("HUB_EVALUATOR_DIR")
        else (ROOT.parent / "hub-evaluator")
    )
    ref_path = hub_eval_dir / "runners" / "batch_heat" / "manifest.py"
    if ref_path.is_file():
        spec = importlib.util.spec_from_file_location("hub_eval_batch_manifest_p1", str(ref_path))
        assert spec and spec.loader
        ref_mod = importlib.util.module_from_spec(spec)
        sys.modules["hub_eval_batch_manifest_p1"] = ref_mod
        spec.loader.exec_module(ref_mod)
        large_entries = [
            _sample_batch_entry(1, metric_value=1.2345678901234567e20),
            _sample_batch_entry(2, metric_value=1e21),
        ]
        large_env = ref_mod.build_batch_heat_envelope(
            swarm_slug="acme/demo-duel",
            heat_id="heat-large-floats",
            epoch_pack_id="E01",
            entries=large_entries,
        )
        ok, errs = ref_mod.verify_batch_heat_envelope(large_env)
        assert ok, errs
        clean_large, raw_large, digest_large = rep.validate_batch_manifest_for_post(large_env)
        assert raw_large == ref_mod.canonical_json_bytes(large_env)
        assert b'"metric_value":123456789012345670000' in raw_large
        assert b'"metric_value":1e+21' in raw_large
        assert clean_large["manifest_sha256"] == large_env["manifest_sha256"]
        assert digest_large == hashlib.sha256(raw_large).hexdigest()

    # _set_output rejects \r, \n, \x00 in name or value
    gh_out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))
    for bad_name, bad_val in (
        ("a\nb", "ok"),
        ("a\rb", "ok"),
        ("a\x00b", "ok"),
        ("ok", "line1\ninjected=true"),
        ("ok", "val\r"),
        ("ok", "val\x00"),
    ):
        with pytest.raises(rep.ReporterError) as exc_info:
            rep._set_output(bad_name, bad_val)
        assert exc_info.value.code == "invalid_output_value"
    assert not gh_out.exists()

    # Batch manifest rejects invalid weight_class and accepts all VALID_WEIGHT_CLASSES
    for wc in sorted(rep.VALID_WEIGHT_CLASSES):
        entry = {**_sample_batch_entry(1, metric_value=0.00005), "weight_class": wc}
        clean, raw_bytes, _digest = rep.validate_batch_manifest_for_post(_build_local_batch_manifest(rep, [entry]))
        assert clean["entries"][0]["weight_class"] == wc
        assert b'"metric_value":0.00005' in raw_bytes

    bad_wc_entry = {**_sample_batch_entry(1), "weight_class": "bogus_class"}
    with pytest.raises(rep.ReporterError) as exc_info:
        rep.validate_batch_manifest_for_post(_build_local_batch_manifest(rep, [bad_wc_entry]))
    assert exc_info.value.code == "invalid_batch_manifest"
