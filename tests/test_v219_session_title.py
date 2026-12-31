"""Tests for v2.19.0 universal ``cns session title`` adapter (EPIC_077_EXT / S1-02)."""

from __future__ import annotations

import argparse
import ast
import base64
import http.client
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_clients  # noqa: E402
import cns_config  # noqa: E402
import cns_session  # noqa: E402


class _FakeTtyBuffer:
    """In-memory writable TTY stub for OSC sequence verification."""

    def __init__(self, *, is_tty: bool = True) -> None:
        self._buf = io.StringIO()
        self._is_tty = is_tty
        self.flushed = False

    def isatty(self) -> bool:
        return self._is_tty

    def write(self, data: str) -> int:
        return self._buf.write(data)

    def flush(self) -> None:
        self.flushed = True

    def getvalue(self) -> str:
        return self._buf.getvalue()


class _FakeHttpResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def read(self, amt: int | None = None) -> bytes:
        return self._body if amt is None else self._body[:amt]


class _FakeHttpConnectionRecorder:
    """In-process ``http.client.HTTPConnection`` stub that works offline and inside sandboxes."""

    def __init__(
        self,
        *,
        status_code: int = 200,
        response_body: dict[str, Any] | bytes | None = None,
        raise_exc: Exception | None = None,
    ) -> None:
        self.requests: list[dict[str, Any]] = []
        self.status_code = status_code
        if isinstance(response_body, bytes):
            self._resp_bytes = response_body
        else:
            self._resp_bytes = json.dumps(response_body if response_body is not None else {"ok": True}).encode("utf-8")
        self.raise_exc = raise_exc

    def make_cls(self) -> type:
        rec = self

        class _Conn:
            def __init__(self, host: str, port: int | None = None, timeout: float | None = None) -> None:
                self._host = host
                self._port = port
                self._timeout = timeout
                self.closed = False

            def request(
                self,
                method: str,
                url: str,
                body: bytes | None = None,
                headers: dict[str, str] | None = None,
            ) -> None:
                rec.requests.append(
                    {
                        "connect_ip": self._host,
                        "port": self._port,
                        "timeout": self._timeout,
                        "method": method,
                        "path": url,
                        "headers": {k.lower(): v for k, v in (headers or {}).items()},
                        "body": json.loads(body.decode("utf-8")) if body else None,
                    }
                )
                if rec.raise_exc is not None:
                    raise rec.raise_exc

            def getresponse(self) -> _FakeHttpResponse:
                return _FakeHttpResponse(rec.status_code, rec._resp_bytes)

            def close(self) -> None:
                self.closed = True

        return _Conn


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_board.clear_caches()


def _init_cns_repo(tmp_path: Path, *, config_yaml: str = "") -> Path:
    repo = tmp_path / "demo_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        config_yaml or "worktree:\n  enabled: false\n",
        encoding="utf-8",
    )
    return repo


# ---------------------------------------------------------------------------
# 1. Registry, Zero-Network & Hygiene Invariants
# ---------------------------------------------------------------------------


def test_cns_clients_title_registry_zero_network_and_all_clients() -> None:
    expected = (
        "antigravity",
        "herdr",
        "opencode",
        "claude",
        "codex",
        "gemini-cli",
        "hermes",
        "cursor",
        "windsurf",
        "zed",
        "cline",
        "roo",
        "vscode",
    )
    assert cns_clients.supported_title_clients() == expected
    assert cns_clients.VALID_TITLE_CLIENTS == expected
    assert set(cns_clients.CLIENT_TITLE_CAPABILITIES_BY_ID) == set(expected)

    # Zero network imports in cns_clients.py
    tree = ast.parse((FRAMEWORK / "cns_clients.py").read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint({"urllib", "http", "socket", "ssl", "requests", "httpx", "aiohttp"})

    # Alias normalization
    assert cns_clients.normalize_title_client_id("Claude-Code") == "claude"
    assert cns_clients.normalize_title_client_id("gemini") == "gemini-cli"
    assert cns_clients.normalize_title_client_id("roo-code") == "roo"
    assert cns_clients.normalize_title_client_id("VS-Code") == "vscode"
    assert cns_clients.get_client_title_capability("unknown-ide") is None

    # Noop clients report supports_rename=False
    for cid in ("cursor", "windsurf", "zed", "cline", "roo", "vscode"):
        cap = cns_clients.get_client_title_capability(cid)
        assert cap is not None
        assert cap.supports_rename is False
        assert cap.title_transport == "noop_presence"


def test_cns_session_hygiene_no_shell_true_no_hardcoded_paths_no_raw_io() -> None:
    src = (FRAMEWORK / "cns_session.py").read_text(encoding="utf-8")
    assert "/Users/" not in src
    assert "urllib.request" not in src
    assert "urlopen(" not in src

    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    raise AssertionError(f"shell=True forbidden at line {node.lineno}")
            if isinstance(node.func, ast.Name) and node.func.id == "open":
                raise AssertionError(f"raw open() forbidden at line {node.lineno}")


def test_detect_active_session_client_precedence() -> None:
    assert cns_clients.detect_active_session_client({}) is None
    assert cns_clients.detect_active_session_client({"TERM_PROGRAM": "iTerm.app"}) is None
    assert cns_clients.detect_active_session_client({"TERM_PROGRAM": "vscode"}) == "vscode"
    assert cns_clients.detect_active_session_client({"VSCODE_PID": "1234", "CLAUDE_CODE_SESSION_ID": "abc"}) == "claude"
    assert cns_clients.detect_active_session_client({"VSCODE_PID": "1234", "HC_TERMINAL_ID": "t1"}) == "herdr"
    assert cns_clients.detect_active_session_client({"ANTIGRAVITY_CONVERSATION_ID": "cid-1"}) == "antigravity"
    assert cns_clients.detect_active_session_client({"OPENCODE_SESSION_ID": "oc-1"}) == "opencode"
    assert cns_clients.detect_active_session_client({"CODEX_THREAD_ID": "cx-1"}) == "codex"
    assert cns_clients.detect_active_session_client({"GEMINI_CLI": "1"}) == "gemini-cli"
    assert cns_clients.detect_active_session_client({"HERMES_SESSION_ID": "hm-1"}) == "hermes"
    assert cns_clients.detect_active_session_client({"CNS_SESSION_CLIENT": "claude-code", "VSCODE_PID": "9"}) == "claude"


# ---------------------------------------------------------------------------
# 2. Sanitization & SSRF Loopback Validation
# ---------------------------------------------------------------------------


def test_sanitize_session_title_strips_controls_escapes_and_bounds_length() -> None:
    poisoned = (
        "CNS\x1b]52;c;ZXZpbA==\x07 - Epic\x1b[31m\r\n"
        "Line2\x07\x00\x0b\x1f\x7f\x85\x9b31m\u202e\U000e0001   Done\tNow"
    )
    cleaned = cns_session.sanitize_session_title(poisoned)
    assert cleaned == "CNS - Epic Line2 Done Now"
    assert not any(ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F for ch in cleaned)
    assert "\x1b" not in cleaned
    assert "\x07" not in cleaned
    assert "\r" not in cleaned
    assert "\n" not in cleaned

    long_title = "A" * 200
    bounded = cns_session.sanitize_session_title(long_title, max_len=40)
    assert len(bounded) == 40
    assert bounded.endswith("...")
    assert cns_session.sanitize_session_title(None) == ""
    assert cns_session.sanitize_session_title("   \x1b[0m\x07  ") == ""


@pytest.mark.parametrize(
    ("raw_url", "expected"),
    [
        ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
        ("http://127.0.0.1:4096/api/", "http://127.0.0.1:4096/api"),
        ("https://127.0.0.1", "https://127.0.0.1"),
        ("http://localhost:3000", "http://localhost:3000"),
        ("http://[::1]:9090/v1", "http://[::1]:9090/v1"),
    ],
)
def test_validate_loopback_url_allows_strict_loopback(raw_url: str, expected: str) -> None:
    assert cns_session._validate_loopback_url(raw_url) == expected


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://example.com:8080",
        "https://api.github.com",
        "http://192.168.1.10:8080",
        "http://10.0.0.1:8080",
        "http://169.254.169.254/latest/meta-data",
        "http://127.0.0.2:8080",
        "http://0.0.0.0:8080",
        "http://[::ffff:127.0.0.1]:8080",
        "http://127.0.0.1.evil.com:8080",
        "http://localhost.evil.com:8080",
        "http://2130706433:8080",
        "file:///etc/passwd",
        "ftp://127.0.0.1:21",
        "gopher://127.0.0.1:70",
        "ws://127.0.0.1:8080",
        "javascript:alert(1)",
        "http://user:pass@127.0.0.1:8080",
        "http://127.0.0.1:8080?next=http://evil.com",
        "http://127.0.0.1:8080#frag",
        "http://127.0.0.1:8080/a/../b",
        "http://127.0.0.1:8080\r\nX-Injected: 1",
        "http://127.0.0.1:99999",
    ],
)
def test_validate_loopback_url_rejects_ssrf_and_invalid(bad_url: str) -> None:
    with pytest.raises(ValueError):
        cns_session._validate_loopback_url(bad_url)


# ---------------------------------------------------------------------------
# 3. Client Adapters
# ---------------------------------------------------------------------------


def test_antigravity_adapter_loopback_rpc_ssrf_and_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_cns_repo(tmp_path)
    rec = _FakeHttpConnectionRecorder(status_code=200)
    monkeypatch.setattr(http.client, "HTTPConnection", rec.make_cls())

    res = cns_session.set_session_title(
        "CNS - EPIC 077\x1b[32m\r\nSession",
        repo_root=repo,
        client="antigravity",
        agent="w-session",
        env={
            "ANTIGRAVITY_LS_ADDRESS": "localhost:51234",
            "ANTIGRAVITY_CSRF_TOKEN": "tok-secret-1234",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-abc",
        },
        timeout_seconds=10.0,  # clamped <= 2.0s internally
    )
    assert res["ok"] is True
    assert res["client"] == "antigravity"
    assert res["adapter_applied"] is True
    assert res["presence_updated"] is True
    assert res["title"] == "CNS - EPIC 077 Session"
    assert len(rec.requests) == 1
    req = rec.requests[0]
    # localhost must be pinned directly to 127.0.0.1 to defeat DNS rebinding
    assert req["connect_ip"] == "127.0.0.1"
    assert req["port"] == 51234
    assert req["timeout"] == 2.0
    assert req["method"] == "POST"
    assert req["path"] == "/product.v1.ConversationService/UpdateConversation"
    assert req["headers"]["host"] == "localhost:51234"
    assert req["headers"]["connect-protocol-version"] == "1"
    assert req["headers"]["x-antigravity-csrf-token"] == "tok-secret-1234"
    assert req["body"] == {"conversationId": "conv-abc", "title": "CNS - EPIC 077 Session"}

    # Transport error redacts CSRF token and falls back cleanly to presence.json
    err_rec = _FakeHttpConnectionRecorder(raise_exc=OSError("boom tok-secret-1234 refused"))
    monkeypatch.setattr(http.client, "HTTPConnection", err_rec.make_cls())
    err_res = cns_session.set_session_title(
        "Fallback On Refused",
        repo_root=repo,
        client="antigravity",
        env={
            "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:51234",
            "ANTIGRAVITY_CSRF_TOKEN": "tok-secret-1234",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-abc",
        },
    )
    assert err_res["ok"] is True
    assert err_res["adapter_applied"] is False
    assert err_res["adapter"]["reason"] == "transport_error"
    assert "tok-secret-1234" not in err_res["adapter"]["error"]
    assert "[REDACTED]" in err_res["adapter"]["error"]
    assert err_res["presence_updated"] is True

    # Non-loopback host rejected fail-closed with zero network attempts
    rec.requests.clear()
    monkeypatch.setattr(http.client, "HTTPConnection", rec.make_cls())
    bad = cns_session.set_session_title(
        "Blocked",
        repo_root=repo,
        client="antigravity",
        env={
            "ANTIGRAVITY_LS_ADDRESS": "https://evil.example.com",
            "ANTIGRAVITY_CSRF_TOKEN": "tok-secret-1234",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-abc",
        },
    )
    assert bad["ok"] is False
    assert bad["adapter_applied"] is False
    assert bad["adapter"]["reason"] == "non_loopback_rejected"
    assert rec.requests == []

    # Unavailable env falls back gracefully to presence.json
    missing = cns_session.set_session_title(
        "Fallback Title",
        repo_root=repo,
        client="antigravity",
        env={},
    )
    assert missing["ok"] is True
    assert missing["adapter_applied"] is False
    assert missing["adapter"]["reason"] == "antigravity_env_unavailable"
    assert missing["presence_updated"] is True


def test_herdr_adapter_hc_label_shell_false_and_osc7501(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_cns_repo(tmp_path)
    recorded_calls: list[tuple[list[str], dict[str, Any]]] = []

    def _fake_which(name: str) -> str | None:
        return "/usr/local/bin/hc" if name == "hc" else None

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded_calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(shutil, "which", _fake_which)
    monkeypatch.setattr(subprocess, "run", _fake_run)

    tty = _FakeTtyBuffer(is_tty=True)
    res = cns_session.set_session_title(
        "Herdr\x1b]0;evil\x07 Build",
        repo_root=repo,
        client="herdr",
        env={"HC_TERMINAL_ID": "term-42"},
        stream=tty,
    )
    assert res["ok"] is True
    assert res["adapter_applied"] is True
    assert res["adapter"]["hc_applied"] is True
    assert res["adapter"]["osc_emitted"] is True
    assert res["adapter"]["reason"] == "hc_and_osc7501"
    assert len(recorded_calls) == 1
    cmd, kwargs = recorded_calls[0]
    assert cmd == ["/usr/local/bin/hc", "label", "term-42", "cns.title=Herdr Build"]
    assert kwargs["shell"] is False
    assert kwargs["timeout"] <= 2.0

    # Verify OSC 7501 sequence contains base64 of sanitized title only
    expected_b64 = base64.b64encode(b"Herdr Build").decode("ascii")
    assert tty.getvalue() == f"\x1b]7501;state=working:app=swarmcns:title={expected_b64}\x1b\\"
    assert tty.flushed is True

    # Unsafe terminal ID starting with '-' is rejected without calling hc
    recorded_calls.clear()
    unsafe_res = cns_session.set_session_title(
        "Safe Title",
        repo_root=repo,
        client="herdr",
        env={"HC_TERMINAL_ID": "--exec=evil"},
        emit_osc=False,
    )
    assert unsafe_res["adapter"]["hc_applied"] is False
    assert unsafe_res["adapter"]["reason"] == "invalid_terminal_id"
    assert recorded_calls == []


def test_opencode_adapter_loopback_patch_and_ssrf_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_cns_repo(tmp_path)
    rec = _FakeHttpConnectionRecorder(status_code=200)
    monkeypatch.setattr(http.client, "HTTPConnection", rec.make_cls())

    res = cns_session.set_session_title(
        "OpenCode Refactor\nPart 2",
        repo_root=repo,
        client="opencode",
        env={
            "OPENCODE_SERVER_URL": "http://[::1]:4096",
            "OPENCODE_SESSION_ID": "ses_12345",
        },
    )
    assert res["ok"] is True
    assert res["adapter_applied"] is True
    assert res["presence_updated"] is True
    assert len(rec.requests) == 1
    req = rec.requests[0]
    assert req["connect_ip"] == "::1"
    assert req["port"] == 4096
    assert req["timeout"] <= 2.0
    assert req["method"] == "PATCH"
    assert req["path"] == "/session/ses_12345"
    assert req["body"] == {"title": "OpenCode Refactor Part 2"}

    # Oversized response is rejected cleanly
    big_rec = _FakeHttpConnectionRecorder(
        status_code=200,
        response_body=b"x" * (cns_session.MAX_LOOPBACK_RESPONSE_BYTES + 10),
    )
    monkeypatch.setattr(http.client, "HTTPConnection", big_rec.make_cls())
    big_res = cns_session.set_session_title(
        "Too Big Response",
        repo_root=repo,
        client="opencode",
        env={"OPENCODE_SERVER_URL": "http://127.0.0.1:4096", "OPENCODE_SESSION_ID": "ses_1"},
    )
    assert big_res["ok"] is True
    assert big_res["adapter_applied"] is False
    assert big_res["adapter"]["reason"] == "response_too_large"

    # Non-loopback URL rejected
    rec.requests.clear()
    monkeypatch.setattr(http.client, "HTTPConnection", rec.make_cls())
    bad_url = cns_session.set_session_title(
        "Nope",
        repo_root=repo,
        client="opencode",
        env={"OPENCODE_SERVER_URL": "https://remote.example.org", "OPENCODE_SESSION_ID": "ses_1"},
    )
    assert bad_url["ok"] is False
    assert bad_url["adapter"]["reason"] == "non_loopback_rejected"
    assert rec.requests == []

    # Traversal session ID rejected
    bad_sid = cns_session.set_session_title(
        "Nope",
        repo_root=repo,
        client="opencode",
        env={"OPENCODE_SERVER_URL": "http://127.0.0.1:4096", "OPENCODE_SESSION_ID": "../../admin"},
    )
    assert bad_sid["ok"] is False
    assert bad_sid["adapter"]["reason"] == "invalid_session_id"


@pytest.mark.parametrize("client_id", ["claude", "codex", "gemini-cli", "hermes"])
def test_osc_terminal_clients_emit_sanitized_osc_and_update_presence(
    tmp_path: Path,
    client_id: str,
) -> None:
    repo = _init_cns_repo(tmp_path)
    tty = _FakeTtyBuffer(is_tty=True)
    res = cns_session.set_session_title(
        f"{client_id}\x1b[33m Task\x07\r\n1",
        repo_root=repo,
        client=client_id,
        osc_code=0,
        stream=tty,
        agent="worker-a",
    )
    assert res["ok"] is True
    assert res["adapter_applied"] is True
    assert res["adapter"]["transport"] == "osc_terminal"
    assert res["adapter"]["osc_emitted"] is True
    assert tty.getvalue() == f"\x1b]0;{client_id} Task 1\x07"
    assert res["presence_updated"] is True

    # Non-TTY skips escape emission while still updating presence.json
    non_tty = _FakeTtyBuffer(is_tty=False)
    res2 = cns_session.set_session_title(
        f"{client_id} NonTTY",
        repo_root=repo,
        client=client_id,
        stream=non_tty,
        agent="worker-a",
    )
    assert res2["ok"] is True
    assert res2["adapter_applied"] is False
    assert res2["adapter"]["reason"] == "no_tty"
    assert non_tty.getvalue() == ""
    assert res2["presence_updated"] is True


@pytest.mark.parametrize("client_id", ["cursor", "windsurf", "zed", "cline", "roo", "vscode"])
def test_unsupported_chat_rename_clients_graceful_noop_with_presence(
    tmp_path: Path,
    client_id: str,
) -> None:
    repo = _init_cns_repo(tmp_path)
    res = cns_session.set_session_title(
        f"{client_id} Session",
        repo_root=repo,
        client=client_id,
        agent="dev-1",
    )
    assert res["ok"] is True
    assert res["adapter_applied"] is False
    assert res["adapter"]["transport"] == "noop_presence"
    assert res["adapter"]["reason"] == "client_chat_rename_unsupported"
    assert res["presence_updated"] is True

    pres_path = Path(res["presence"]["path"])
    data = json.loads(pres_path.read_text(encoding="utf-8"))
    rec = data["sessions"][res["presence"]["key"]]
    assert rec["session_title"] == f"{client_id} Session"
    assert rec["session_title_client"] == client_id


# ---------------------------------------------------------------------------
# 4. Presence Preservation, Prefixing, Scope Expansion & CLI Handler
# ---------------------------------------------------------------------------


def test_presence_preserves_fields_isolates_forked_sids_and_skips_non_cns_repo(tmp_path: Path) -> None:
    repo = _init_cns_repo(tmp_path)
    cns_board.record_presence(
        repo,
        agent="worker-1",
        status="active",
        role="worker",
        epic="EPIC_077_EXT",
        card="S1-02",
        owns_paths=["framework/cns_session.py"],
        session_id="sid-alpha",
    )
    res_a = cns_session.set_session_title(
        "Alpha Title",
        repo_root=repo,
        client="claude",
        agent="worker-1",
        session_id="sid-alpha",
        emit_osc=False,
    )
    res_b = cns_session.set_session_title(
        "Beta Fork Title",
        repo_root=repo,
        client="claude",
        agent="worker-1",
        session_id="sid-beta",
        emit_osc=False,
    )
    assert res_a["presence"]["key"] != res_b["presence"]["key"]

    pres_data = json.loads(Path(res_a["presence"]["path"]).read_text(encoding="utf-8"))
    rec_a = pres_data["sessions"][res_a["presence"]["key"]]
    assert rec_a["epic"] == "EPIC_077_EXT"
    assert rec_a["card"] == "S1-02"
    assert rec_a["owns_paths"] == ["framework/cns_session.py"]
    assert rec_a["session_title"] == "Alpha Title"

    rec_b = pres_data["sessions"][res_b["presence"]["key"]]
    assert rec_b["session_title"] == "Beta Fork Title"

    # Non-CNS directory must not create .cns-board/
    plain_dir = tmp_path / "plain_dir"
    plain_dir.mkdir()
    plain_res = cns_session.set_session_title(
        "No Board Here",
        repo_root=plain_dir,
        client="cursor",
        emit_osc=False,
    )
    assert plain_res["ok"] is True
    assert plain_res["presence_updated"] is False
    assert plain_res["presence"]["reason"] == "not_a_cns_repo"
    assert not (plain_dir / ".cns-board").exists()


def test_prefix_and_scope_expansion_refresh_and_idempotence(tmp_path: Path) -> None:
    repo = _init_cns_repo(
        tmp_path,
        config_yaml="session:\n  title_prefix: CNS\n",
    )
    r1 = cns_session.set_session_title(
        "EPIC 077: Core",
        repo_root=repo,
        client="vscode",
        agent="coord",
        session_id="sid-1",
    )
    assert r1["title"] == "CNS - EPIC 077: Core"

    # Already prefixed is not doubled
    r2 = cns_session.set_session_title(
        "CNS - EPIC 077: Core",
        repo_root=repo,
        client="vscode",
        agent="coord",
        session_id="sid-1",
    )
    assert r2["title"] == "CNS - EPIC 077: Core"

    # --no-prefix suppresses repo prefix
    r3 = cns_session.set_session_title(
        "Plain Title",
        repo_root=repo,
        client="vscode",
        no_prefix=True,
        agent="coord",
        session_id="sid-2",
    )
    assert r3["title"] == "Plain Title"

    # Scope expansion appends to existing presence title
    exp1 = cns_session.refresh_session_title_on_scope_expand(
        "Hooks",
        repo_root=repo,
        client="vscode",
        agent="coord",
        session_id="sid-1",
    )
    assert exp1["ok"] is True
    assert exp1["previous_title"] == "CNS - EPIC 077: Core"
    assert exp1["title"] == "CNS - EPIC 077: Core + Hooks"
    assert exp1["scope_expand"] is True
    assert exp1["changed"] is True

    # Idempotent repeat of same scope
    exp2 = cns_session.refresh_session_title_on_scope_expand(
        "hooks",
        repo_root=repo,
        client="vscode",
        agent="coord",
        session_id="sid-1",
    )
    assert exp2["title"] == "CNS - EPIC 077: Core + Hooks"
    assert exp2["changed"] is False

    pres_data = json.loads(Path(exp1["presence"]["path"]).read_text(encoding="utf-8"))
    rec = pres_data["sessions"][exp1["presence"]["key"]]
    assert rec["session_title_scope_expanded"] is True


def test_cmd_session_title_cli_handler(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init_cns_repo(tmp_path)
    ns = argparse.Namespace(
        title="CLI Session Title",
        repo=str(repo),
        client="cursor",
        scope_expand=False,
        no_prefix=False,
        agent="cli-agent",
        session_id="cli-sid",
        no_osc=True,
        prefix="CNS",
        json=True,
        base_title=None,
    )
    rc = cns_session.cmd_session_title(ns)
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["title"] == "CNS - CLI Session Title"

    # Invalid client returns exit code 2
    bad_ns = argparse.Namespace(
        title="Bad Client",
        repo=str(repo),
        client="nonexistent",
        scope_expand=False,
        no_prefix=False,
        agent=None,
        session_id=None,
        no_osc=True,
        prefix=None,
        json=True,
        base_title=None,
    )
    assert cns_session.cmd_session_title(bad_ns) == 2
    err_payload = json.loads(capsys.readouterr().out)
    assert err_payload["ok"] is False


# ---------------------------------------------------------------------------
# Cross-seam regression tests (Worker 1 / w-fix-sec)
# ---------------------------------------------------------------------------


def test_resolve_repo_prefix_from_subdirectory(tmp_path: Path) -> None:
    repo = _init_cns_repo(tmp_path)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "session:\n  title_prefix: SUBPFX\n",
        encoding="utf-8",
    )
    sub = repo / "src" / "pkg" / "deep"
    sub.mkdir(parents=True)
    assert cns_session.apply_title_prefix("Fix Bug", repo_root=sub) == "SUBPFX - Fix Bug"


def test_set_session_title_skips_presence_on_adapter_error_or_readonly(tmp_path: Path) -> None:
    repo = _init_cns_repo(tmp_path)
    pres_path = repo / ".cns-board" / "presence.json"

    # Adapter failure (ok=False) must NOT write presence.json.
    bad = cns_session.set_session_title(
        "Blocked",
        repo_root=repo,
        client="antigravity",
        env={
            "ANTIGRAVITY_LS_ADDRESS": "https://evil.example.com",
            "ANTIGRAVITY_CSRF_TOKEN": "tok-secret-1234",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-abc",
        },
    )
    assert bad["ok"] is False
    assert bad["presence_updated"] is False
    assert bad["presence"]["reason"] == "adapter_failed"
    assert not pres_path.exists()

    # CNS_READ_ONLY=1 must skip presence.json write even when adapter succeeds.
    ro = cns_session.set_session_title(
        "Readonly Title",
        repo_root=repo,
        client="cursor",
        env={"CNS_READ_ONLY": "1"},
    )
    assert ro["ok"] is True
    assert ro["presence_updated"] is False
    assert ro["presence"]["reason"] == "read_only_env"
    assert not pres_path.exists()

    # CNS_FORCED_READONLY=1 must also skip presence.json write.
    fro = cns_session.set_session_title(
        "Forced Readonly Title",
        repo_root=repo,
        client="cursor",
        env={"CNS_FORCED_READONLY": "1"},
    )
    assert fro["ok"] is True
    assert fro["presence_updated"] is False
    assert fro["presence"]["reason"] == "read_only_env"
    assert not pres_path.exists()


def test_epic_cli_session_title_resolves_repo_root_from_subdir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import epic

    repo = _init_cns_repo(tmp_path)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "session:\n  title_prefix: CLISUB\n",
        encoding="utf-8",
    )
    sub = repo / "nested" / "dir"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    rc = epic.main(["session", "title", "Nested Call", "--client", "cursor", "--no-osc", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["title"] == "CLISUB - Nested Call"
    assert payload["presence_updated"] is True
    assert (repo / ".cns-board" / "presence.json").is_file()
