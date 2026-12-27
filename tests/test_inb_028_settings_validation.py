"""Regression tests for INB-028: atomic pre-validation of POST /api/settings."""

from __future__ import annotations

import http.client
import io
import json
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
import cns_chat_store  # noqa: E402
import cns_config  # noqa: E402
import cns_site  # noqa: E402
import epic  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    fake_home = tmp_path / "isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.setenv("CNS_GLOBAL_SETTINGS_PATH", str(fake_home / ".cns" / "settings.json"))
    monkeypatch.delenv("CNS_CHAT_PROVIDER", raising=False)
    monkeypatch.delenv("EOS_CHAT_PROVIDER", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_board.clear_caches()
    epic.clear_path_caches()
    yield


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_repo(repo: Path, *, write_config: bool = True) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Tester")
    if write_config:
        cns_dir = repo / "cns"
        cns_dir.mkdir(exist_ok=True)
        (cns_dir / "cns_repo_config.yaml").write_text(
            "repo_id: inb-028-test\n"
            "approval_authority: Owner\n"
            "worktree:\n  enabled: false\n"
            "validate:\n  worktree_check: false\n"
            "finops:\n  auto_ingest_enabled: false\n  auto_ingest_cooldown_minutes: 15\n",
            encoding="utf-8",
        )
    (repo / "README.md").write_text("# inb-028-test\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init repo")
    return repo


def _dispatch(
    server: Any,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    port = server.server_address[1]
    raw_bytes = b""
    req_hdrs = {"Host": f"127.0.0.1:{port}"}
    if headers:
        req_hdrs.update(headers)
    if body is not None:
        raw_bytes = json.dumps(body).encode("utf-8")
        req_hdrs["Content-Type"] = "application/json"
        req_hdrs["Content-Length"] = str(len(raw_bytes))
    elif method == "POST":
        req_hdrs.setdefault("Content-Length", "0")

    class _FakeSocket:
        def __init__(self, req_data: bytes) -> None:
            self._in = io.BytesIO(req_data)
            self._out = io.BytesIO()

        def makefile(self, mode: str, *args: Any, **kwargs: Any):
            return self._in if "r" in mode else self._out

        def sendall(self, data: bytes) -> None:
            self._out.write(data)

        def close(self) -> None:
            return None

    req_lines = [f"{method} {path} HTTP/1.1"]
    for k, v in req_hdrs.items():
        req_lines.append(f"{k}: {v}")
    req_lines.append("")
    req_bytes = ("\r\n".join(req_lines) + "\r\n").encode("utf-8") + raw_bytes

    fake_sock = _FakeSocket(req_bytes)
    server.RequestHandlerClass(fake_sock, ("127.0.0.1", 55555), server)
    resp_raw = fake_sock._out.getvalue()

    class _FakeRespSock:
        def __init__(self, data: bytes) -> None:
            self._bio = io.BytesIO(data)

        def makefile(self, mode: str, *args: Any, **kwargs: Any):
            return self._bio

    resp = http.client.HTTPResponse(_FakeRespSock(resp_raw))  # type: ignore[arg-type]
    resp.begin()
    resp_body = resp.read()
    ctype = resp.getheader("Content-Type") or ""
    if "application/json" in ctype:
        return resp.status, json.loads(resp_body.decode("utf-8"))
    return resp.status, {"raw": resp_body.decode("utf-8", errors="replace")}


def _make_server(repo: Path) -> Any:
    return cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=True, epic_mod=epic)


@pytest.mark.parametrize(
    "bad_chat_fields,scope",
    [
        ({"provider": "openrouter", "api_key_env": "sk-or-v1-raw-secret-key"}, "repo"),
        ({"provider": "openrouter", "api_key_env": "bad env var!"}, "global"),
        ({"provider": "ollama", "base_url": "ftp://example.com/v1"}, "repo"),
        ({"provider": "ollama", "base_url": "not-a-url"}, "global"),
        ({"provider": "local", "api_key_env": "sk-raw-secret"}, "clear_repo"),
    ],
)
def test_post_settings_invalid_chat_leaves_repo_config_untouched(
    tmp_path: Path,
    bad_chat_fields: dict[str, Any],
    scope: str,
) -> None:
    repo = _init_repo(tmp_path / f"repo_{scope}_{abs(hash(str(bad_chat_fields))) % 10000}")
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    before_bytes = cfg_path.read_bytes()
    before_mtime_ns = cfg_path.stat().st_mtime_ns

    repo_chat_path = cns_chat_store._repo_settings_path(repo)
    if scope == "clear_repo":
        cns_chat_store.save_settings(repo, {"provider": "ollama", "model": "qwen2.5:7b"}, scope="repo")
    before_chat_exists = repo_chat_path.exists()
    before_chat_bytes = repo_chat_path.read_bytes() if before_chat_exists else None

    srv = _make_server(repo)
    try:
        hdrs = {"X-SwarmCNS-CSRF": srv.cns_csrf_token}
        payload: dict[str, Any] = {"scope": scope, **bad_chat_fields}
        if scope != "global":
            payload["finops"] = {"auto_ingest_enabled": True, "auto_ingest_cooldown_minutes": 30}
            payload["preflight"] = {"mode": "light", "block_on": "hard_only"}
        else:
            # Mixing global scope with repo-scoped sections must fail closed with scope_mismatch
            st_mix, data_mix = _dispatch(
                srv,
                "POST",
                "/api/settings",
                body={
                    "scope": "global",
                    "finops": {"auto_ingest_enabled": True, "auto_ingest_cooldown_minutes": 30},
                    **bad_chat_fields,
                },
                headers=hdrs,
            )
            assert st_mix == 400 and data_mix["error"] == "scope_mismatch"
        status, data = _dispatch(srv, "POST", "/api/settings", body=payload, headers=hdrs)
        assert status == 400, f"expected 400, got {status}: {data}"
        assert data["error"] == "invalid_settings"
    finally:
        srv.server_close()

    assert cfg_path.read_bytes() == before_bytes
    assert cfg_path.stat().st_mtime_ns == before_mtime_ns
    assert repo_chat_path.exists() == before_chat_exists
    if before_chat_bytes is not None:
        assert repo_chat_path.read_bytes() == before_chat_bytes


def test_post_settings_invalid_chat_does_not_create_missing_repo_config(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_no_cfg", write_config=False)
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    assert not cfg_path.exists()

    srv = _make_server(repo)
    try:
        hdrs = {"X-SwarmCNS-CSRF": srv.cns_csrf_token}
        status, data = _dispatch(
            srv,
            "POST",
            "/api/settings",
            body={
                "scope": "repo",
                "finops_auto_ingest_enabled": True,
                "finops_auto_ingest_cooldown_minutes": 60,
                "base_url": "file:///etc/passwd",
            },
            headers=hdrs,
        )
        assert status == 400, f"expected 400, got {status}: {data}"
        assert data["error"] == "invalid_settings"
    finally:
        srv.server_close()

    assert not cfg_path.exists()


def test_post_settings_symlink_config_rejects_before_saving_chat(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_sym_cfg", write_config=False)
    target = tmp_path / "outside.yaml"
    target.write_text("repo_id: outside\n", encoding="utf-8")

    repo_chat_path = cns_chat_store._repo_settings_path(repo)
    assert not repo_chat_path.exists()

    srv = _make_server(repo)
    try:
        # Simulate TOCTOU / runtime symlink swap after server startup.
        cfg_dir = repo / "cns"
        cfg_dir.mkdir(exist_ok=True)
        (cfg_dir / "cns_repo_config.yaml").symlink_to(target)

        hdrs = {"X-SwarmCNS-CSRF": srv.cns_csrf_token}
        status, data = _dispatch(
            srv,
            "POST",
            "/api/settings",
            body={
                "scope": "repo",
                "finops": {"auto_ingest_enabled": True, "auto_ingest_cooldown_minutes": 30},
                "provider": "ollama",
                "model": "qwen2.5:14b",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key_env": "",
            },
            headers=hdrs,
        )
        assert status == 403, f"expected 403, got {status}: {data}"
        assert data["error"] == "symlink_config"
    finally:
        srv.server_close()

    assert not repo_chat_path.exists()


def test_post_settings_valid_combined_saves_repo_config_and_chat(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_valid")
    cfg_path = repo / "cns" / "cns_repo_config.yaml"

    srv = _make_server(repo)
    try:
        hdrs = {"X-SwarmCNS-CSRF": srv.cns_csrf_token}
        status, data = _dispatch(
            srv,
            "POST",
            "/api/settings",
            body={
                "scope": "repo",
                "finops": {"auto_ingest_enabled": True, "auto_ingest_cooldown_minutes": 45},
                "preflight": {"mode": "light", "block_on": "hard_only"},
                "provider": "ollama",
                "model": "qwen2.5:14b",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key_env": "",
            },
            headers=hdrs,
        )
        assert status == 200, f"expected 200, got {status}: {data}"
        assert data["ok"] is True
        assert data["settings"]["provider"] == "ollama"
        assert data["settings"]["model"] == "qwen2.5:14b"
        assert data["settings"]["finops"]["auto_ingest_enabled"] is True
        assert data["settings"]["finops"]["auto_ingest_cooldown_minutes"] == 45
    finally:
        srv.server_close()

    saved_cfg = cns_config.yaml_safe_load(cfg_path.read_text(encoding="utf-8"))
    assert saved_cfg["finops"]["auto_ingest_enabled"] is True
    assert saved_cfg["finops"]["auto_ingest_cooldown_minutes"] == 45
    assert saved_cfg["preflight"]["mode"] == "light"
    assert saved_cfg["preflight"]["block_on"] == "hard_only"

    reloaded = cns_chat_store.load_settings(repo)
    assert reloaded["provider"] == "ollama"
    assert reloaded["model"] == "qwen2.5:14b"
    assert reloaded["source"] == "repo"
