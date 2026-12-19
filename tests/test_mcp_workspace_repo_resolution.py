"""Regression tests for BUG-01: MCP stdio workspace resolution and optional repo override."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO_ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_mcp  # noqa: E402
import cns_mcp_http  # noqa: E402
import epic as epic_mod  # noqa: E402


def _make_workspace_repo(base: Path, *, epic_id: str = "EPIC_049_IDE", multi_user: bool = False) -> Path:
    repo = base / "workspace_repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / ".git").mkdir(exist_ok=True)
    epic_dir = repo / "specs" / epic_id
    epic_mod.init_epic(epic_dir, epic_id, "Workspace Test Epic")
    if multi_user:
        cfg_dir = repo / "cns"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "cns_repo_config.yaml").write_text(
            "team:\n  mode: multi_user\n",
            encoding="utf-8",
        )
    return repo


def _make_plugin_dir(base: Path) -> Path:
    plugin_dir = base / "plugins" / "cns"
    (plugin_dir / "hooks").mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.json").write_text('{"name": "cns"}\n', encoding="utf-8")
    (plugin_dir / "mcp_config.json").write_text(
        '{"mcpServers": {"cns": {"command": "python3", "args": ["./hooks/cns_mcp_launch.py", "mcp", "serve", "--profile", "cos"]}}}\n',
        encoding="utf-8",
    )
    return plugin_dir


def _call_tool(server: cns_mcp.CnsMcpServer, name: str, arguments: dict) -> tuple[bool, dict]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    assert resp is not None and "result" in resp, resp
    res = resp["result"]
    payload = json.loads(res["content"][0]["text"])
    return bool(res.get("isError")), payload


def test_plugin_dir_cwd_explicit_repo_param_allows_cns_bug_and_tools_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in cns_mcp._WORKSPACE_ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    plugin_dir = _make_plugin_dir(tmp_path)
    workspace = _make_workspace_repo(tmp_path, epic_id="EPIC_049_IDE")

    server = cns_mcp.CnsMcpServer(plugin_dir, profile="cos", allow_repo_override=True)
    assert server._repo_unresolved is True

    # tools/list exposes optional 'repo' on cns_bug and 'repo_path' on slug-bearing tools.
    listed = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    by_name = {t["name"]: t for t in listed}
    assert "repo" in by_name["cns_bug"]["inputSchema"]["properties"]
    assert by_name["cns_bug"]["inputSchema"]["additionalProperties"] is False
    assert "repo" in by_name["cns_new_card"]["inputSchema"]["properties"]
    assert "repo" in by_name["cns_card_status"]["inputSchema"]["properties"]
    assert "repo_path" in by_name["cns_skills_catalog_search"]["inputSchema"]["properties"]
    assert "owner/repo" in by_name["cns_skills_catalog_search"]["inputSchema"]["properties"]["repo"]["description"]
    assert "repo_path" in by_name["cns_skills_propose_external"]["inputSchema"]["properties"]

    # Calling without 'repo' while unresolved fails cleanly with actionable RepoResolutionError.
    is_err, err_payload = _call_tool(
        server,
        "cns_bug",
        {"epic": "EPIC_049_IDE", "title": "Should prompt for repo"},
    )
    assert is_err is True
    assert err_payload["error_type"] == "RepoResolutionError"
    assert "plugin directory" in err_payload["message"]
    assert "repo" in err_payload["message"]

    # Calling with explicit repo='<workspace>' succeeds and writes card into workspace (never plugin_dir).
    is_err, ok_payload = _call_tool(
        server,
        "cns_bug",
        {
            "epic": "EPIC_049_IDE",
            "title": "MCP repo override bug card",
            "severity": "P1",
            "scope": "Verify per-call repo override from plugin cwd.",
            "repo": str(workspace),
        },
    )
    assert is_err is False, ok_payload
    assert ok_payload["card_id"] == "BUG-01"
    assert (workspace / "specs" / "EPIC_049_IDE" / "_cns" / "work" / "BUG-01.md").is_file()
    assert not (plugin_dir / "specs").exists()
    # Per-call override does not mutate the server's unresolved base state.
    assert server._repo_unresolved is True


def test_plugin_dir_cwd_resolves_via_env_initialize_and_roots_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in cns_mcp._WORKSPACE_ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    plugin_dir = _make_plugin_dir(tmp_path)
    workspace = _make_workspace_repo(tmp_path, epic_id="EPIC_050_ENV")

    # 1. Workspace env var resolves immediately at construction time.
    monkeypatch.setenv("CNS_REPO", str(workspace))
    srv_env = cns_mcp.CnsMcpServer(plugin_dir, profile="cos", allow_repo_override=True)
    assert srv_env._repo_unresolved is False
    assert srv_env.repo_root == workspace.resolve()
    monkeypatch.delenv("CNS_REPO", raising=False)

    # 2. MCP initialize rootUri resolves workspace cleanly.
    srv_init = cns_mcp.CnsMcpServer(plugin_dir, profile="cos", allow_repo_override=True)
    assert srv_init._repo_unresolved is True
    init_resp = srv_init.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "rootUri": workspace.as_uri(),
                "capabilities": {},
            },
        }
    )
    assert init_resp is not None and "result" in init_resp
    assert srv_init._repo_unresolved is False
    assert srv_init.repo_root == workspace.resolve()

    # 3. MCP 2025-06-18 roots/list over serve_stdio resolves workspace cleanly without blocking.
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"roots": {"listChanged": True}},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": "cns-roots-1",
            "result": {"roots": [{"uri": workspace.as_uri(), "name": "workspace"}]},
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "cns_bug",
                "arguments": {
                    "epic": "EPIC_050_ENV",
                    "title": "Filed after roots/list",
                    "severity": "P2",
                },
            },
        },
    ]
    in_buf = io.StringIO("\n".join(json.dumps(m) for m in messages) + "\n")
    out_buf = io.StringIO()
    rc = cns_mcp.serve_stdio(
        plugin_dir,
        profile="cos",
        stdin=in_buf,
        stdout=out_buf,
        stderr=io.StringIO(),
        allow_repo_override=True,
    )
    assert rc == 0
    lines = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    # Expected outbound: initialize response, roots/list request, tools/call response.
    assert any(m.get("method") == "roots/list" and m.get("id") == "cns-roots-1" for m in lines)
    call_resp = next(m for m in lines if m.get("id") == 2)
    assert call_resp["result"]["isError"] is False
    payload = json.loads(call_resp["result"]["content"][0]["text"])
    assert payload["card_id"] == "BUG-01"
    assert (workspace / "specs" / "EPIC_050_ENV" / "_cns" / "work" / "BUG-01.md").is_file()


def test_repo_override_security_boundaries_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in cns_mcp._WORKSPACE_ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    plugin_dir = _make_plugin_dir(tmp_path)
    workspace_a = _make_workspace_repo(tmp_path / "a", epic_id="EPIC_051_AAA")
    workspace_b = _make_workspace_repo(tmp_path / "b", epic_id="EPIC_052_BBB")
    mu_workspace = _make_workspace_repo(tmp_path / "mu", epic_id="EPIC_053_MMM", multi_user=True)
    plain_dir = tmp_path / "not_a_repo"
    plain_dir.mkdir()

    # 1. Default pinned server (allow_repo_override=False) does NOT expose or accept 'repo'.
    pinned = cns_mcp.CnsMcpServer(workspace_a, profile="cos")
    pinned_tools = {t["name"]: t for t in pinned.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    assert "repo" not in pinned_tools["cns_bug"]["inputSchema"]["properties"]
    is_err, payload = _call_tool(
        pinned,
        "cns_bug",
        {"epic": "EPIC_052_BBB", "title": "Blocked", "repo": str(workspace_b)},
    )
    assert is_err is True
    assert payload["error_type"] == "InvalidArgumentsError"
    assert "Unknown argument 'repo'" in payload["message"]

    # 2. HTTP MCP transport is strictly pinned and rejects 'repo'.
    http_resp = cns_mcp_http.dispatch_mcp_jsonrpc(
        workspace_a,
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "cns_overview",
                "arguments": {"repo": str(workspace_b)},
            },
        },
        profile="readonly",
    )
    assert http_resp is not None
    assert http_resp["result"]["isError"] is True
    http_payload = json.loads(http_resp["result"]["content"][0]["text"])
    assert http_payload["error_type"] == "InvalidArgumentsError"

    # 3. inbox_only / caller_identity / allowed_scopes force allow_repo_override=False even if True passed.
    inbox_srv = cns_mcp.CnsMcpServer(workspace_a, profile="inbox_only", allow_repo_override=True)
    assert inbox_srv.allow_repo_override is False
    scoped_srv = cns_mcp.CnsMcpServer(
        workspace_a,
        profile="cos",
        allowed_scopes={"public"},
        allow_repo_override=True,
    )
    assert scoped_srv.allow_repo_override is False
    id_srv = cns_mcp.CnsMcpServer(
        workspace_a,
        profile="cos",
        caller_identity="user@example.com",
        allow_repo_override=True,
    )
    assert id_srv.allow_repo_override is False

    # 4. Multi-user session refuses switching to another repository.
    mu_srv = cns_mcp.CnsMcpServer(mu_workspace, profile="cos", allow_repo_override=True)
    is_err, mu_payload = _call_tool(mu_srv, "cns_overview", {"repo": str(workspace_b)})
    assert is_err is True
    assert mu_payload["error_type"] == "ProfileDeniedError"

    # 5. Path traversal, relative path, system dir, plugin dir, and non-repo dirs are rejected.
    unpinned = cns_mcp.CnsMcpServer(plugin_dir, profile="cos", allow_repo_override=True)
    for bad_repo in (
        "relative/path",
        f"{workspace_a}/../b/workspace_repo",
        "/etc",
        "/",
        str(plugin_dir),
        str(plain_dir),
        f"{workspace_a}\x00evil",
    ):
        is_err, bad_payload = _call_tool(unpinned, "cns_overview", {"repo": bad_repo})
        assert is_err is True, (bad_repo, bad_payload)
        assert bad_payload["error_type"] == "InvalidArgumentsError", (bad_repo, bad_payload)


def test_cli_mcp_serve_from_plugin_cwd_handles_explicit_repo_override_e2e(tmp_path: Path) -> None:
    plugin_dir = _make_plugin_dir(tmp_path)
    workspace = _make_workspace_repo(tmp_path, epic_id="EPIC_049_IDE")

    req_lines = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "cns_bug",
                        "arguments": {
                            "epic": "EPIC_049_IDE",
                            "title": "CLI subprocess e2e bug card",
                            "severity": "P1",
                            "repo": str(workspace),
                        },
                    },
                }
            ),
        ]
    ) + "\n"
    clean_env = {k: v for k, v in os.environ.items() if k not in cns_mcp._WORKSPACE_ENV_VARS}
    proc = subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), "mcp", "serve", "--profile", "cos"],
        cwd=str(plugin_dir),
        input=req_lines,
        text=True,
        capture_output=True,
        env=clean_env,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    call_resp = next(r for r in responses if r.get("id") == 2)
    assert call_resp["result"]["isError"] is False, call_resp
    payload = json.loads(call_resp["result"]["content"][0]["text"])
    assert payload["card_id"] == "BUG-01"
    assert (workspace / "specs" / "EPIC_049_IDE" / "_cns" / "work" / "BUG-01.md").is_file()


def test_slug_collision_subdir_resolution_roots_changed_and_pinned_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for k in cns_mcp._WORKSPACE_ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    plugin_dir = _make_plugin_dir(tmp_path)
    workspace_a = _make_workspace_repo(tmp_path / "a", epic_id="EPIC_054_SUB")
    workspace_b = _make_workspace_repo(tmp_path / "b", epic_id="EPIC_055_SWP")
    sub_dir = workspace_a / "apps" / "worker"
    sub_dir.mkdir(parents=True)

    # 1. Subdirectory inside a workspace resolves cleanly to its enclosing repo root.
    srv = cns_mcp.CnsMcpServer(plugin_dir, profile="cos", allow_repo_override=True)
    is_err, ok_sub = _call_tool(srv, "cns_overview", {"repo": str(sub_dir)})
    assert is_err is False, ok_sub

    # 2. Slug-bearing tool keeps 'repo' as owner/repo slug and accepts 'repo_path' for target repo.
    is_err, ok_slug = _call_tool(
        srv,
        "cns_skills_catalog_search",
        {"repo": "example-org/skills-repo", "repo_path": str(workspace_a)},
    )
    assert is_err is False, ok_slug
    # Calling slug tool without repo_path while unresolved returns RepoResolutionError naming repo_path.
    is_err, err_slug = _call_tool(
        srv,
        "cns_skills_catalog_search",
        {"repo": "example-org/skills-repo"},
    )
    assert is_err is True
    assert err_slug["error_type"] == "RepoResolutionError"
    assert err_slug["repo_param"] == "repo_path"

    # 3. resources/read and prompts/get fail cleanly when unresolved.
    res_resp = srv.handle_message(
        {"jsonrpc": "2.0", "id": 31, "method": "resources/read", "params": {"uri": "cns://overview"}}
    )
    assert res_resp is not None and "error" in res_resp
    assert "plugin directory" in res_resp["error"]["message"]
    prompt_resp = srv.handle_message(
        {"jsonrpc": "2.0", "id": 32, "method": "prompts/get", "params": {"name": "cos_daily_briefing"}}
    )
    assert prompt_resp is not None and "error" in prompt_resp
    assert "plugin directory" in prompt_resp["error"]["message"]

    # 4. notifications/roots/list_changed switches active workspace cleanly on unpinned stdio.
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {"roots": {"listChanged": True}}},
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": "cns-roots-1",
            "result": {"roots": [{"uri": workspace_a.as_uri()}]},
        },
        {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"},
        {
            "jsonrpc": "2.0",
            "id": "cns-roots-2",
            "result": {"roots": [{"uri": workspace_b.as_uri()}]},
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "cns_bug",
                "arguments": {"epic": "EPIC_055_SWP", "title": "Switched root bug"},
            },
        },
    ]
    out_buf = io.StringIO()
    rc = cns_mcp.serve_stdio(
        plugin_dir,
        profile="cos",
        stdin=io.StringIO("\n".join(json.dumps(m) for m in messages) + "\n"),
        stdout=out_buf,
        stderr=io.StringIO(),
        allow_repo_override=True,
    )
    assert rc == 0
    lines = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    call_resp = next(m for m in lines if m.get("id") == 2)
    assert call_resp["result"]["isError"] is False, call_resp
    assert (workspace_b / "specs" / "EPIC_055_SWP" / "_cns" / "work" / "BUG-01.md").is_file()

    # 5. CLI `--repo <workspace_a> mcp serve` stays strictly pinned and rejects 'repo' override.
    pinned_reqs = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "cns_overview", "arguments": {"repo": str(workspace_b)}},
                }
            ),
        ]
    ) + "\n"
    clean_env = {k: v for k, v in os.environ.items() if k not in cns_mcp._WORKSPACE_ENV_VARS}
    proc = subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), "--repo", str(workspace_a), "mcp", "serve", "--profile", "cos"],
        cwd=str(plugin_dir),
        input=pinned_reqs,
        text=True,
        capture_output=True,
        env=clean_env,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    pinned_lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    pinned_call = next(m for m in pinned_lines if m.get("id") == 2)
    assert pinned_call["result"]["isError"] is True
    pinned_payload = json.loads(pinned_call["result"]["content"][0]["text"])
    assert pinned_payload["error_type"] == "InvalidArgumentsError"


def test_p1_r27_3_non_repo_home_cwd_and_workspace_plugin_subdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-R27-3: non-repo cwd (e.g. $HOME) honors env/initialize/roots/list, and workspace plugin subdirs resolve cleanly."""
    for k in cns_mcp._WORKSPACE_ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    workspace = _make_workspace_repo(tmp_path, epic_id="EPIC_056_HOM")

    # 1. Non-repo cwd honors CNS_REPO env var immediately
    monkeypatch.setenv("CNS_REPO", str(workspace))
    srv_env = cns_mcp.CnsMcpServer(fake_home, profile="cos", allow_repo_override=True)
    assert srv_env._repo_unresolved is False
    assert srv_env.repo_root == workspace.resolve()
    monkeypatch.delenv("CNS_REPO", raising=False)

    # 2. Non-repo cwd starts unresolved and resolves via initialize(rootUri=...)
    srv_init = cns_mcp.CnsMcpServer(fake_home, profile="cos", allow_repo_override=True)
    assert srv_init._repo_unresolved is True
    srv_init.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "rootUri": workspace.as_uri()},
        }
    )
    assert srv_init._repo_unresolved is False
    assert srv_init.repo_root == workspace.resolve()

    # 3. Non-repo cwd emits roots/list after notifications/initialized when client supports roots
    srv_roots = cns_mcp.CnsMcpServer(fake_home, profile="cos", allow_repo_override=True)
    srv_roots.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {"roots": {"listChanged": True}}},
        }
    )
    srv_roots.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
    pending = srv_roots.drain_pending_client_requests()
    assert len(pending) == 1 and pending[0]["method"] == "roots/list"
    srv_roots.handle_client_response(
        {"jsonrpc": "2.0", "id": pending[0]["id"], "result": {"roots": [{"uri": workspace.as_uri()}]}}
    )
    assert srv_roots._repo_unresolved is False
    assert srv_roots.repo_root == workspace.resolve()

    # 4. Workspace subdirectories containing plugin.json / .mcp.json / .eos-plugin.json resolve to enclosing workspace
    pkg_plugin = workspace / "packages" / "my_plugin"
    pkg_plugin.mkdir(parents=True)
    (pkg_plugin / "plugin.json").write_text('{"name": "my-plugin"}\n', encoding="utf-8")
    (pkg_plugin / ".mcp.json").write_text('{}\n', encoding="utf-8")
    opencode_dir = workspace / ".opencode"
    opencode_dir.mkdir(parents=True)
    (opencode_dir / ".cns-plugin.json").write_text('{"name": "cns"}\n', encoding="utf-8")

    for subdir in (pkg_plugin, opencode_dir):
        resolved_ws, err = cns_mcp._validate_repo_override_path(str(subdir))
        assert err is None, (subdir, err)
        assert resolved_ws == workspace.resolve()

    # 5. Standalone legacy .eos-plugin.json outside any repo is still rejected as a plugin install dir
    legacy_plugin = tmp_path / "standalone_legacy_plugin"
    legacy_plugin.mkdir()
    (legacy_plugin / ".eos-plugin.json").write_text('{"name": "eos"}\n', encoding="utf-8")
    assert cns_mcp._is_plugin_install_dir(legacy_plugin) is True
    bad_ws, bad_err = cns_mcp._validate_repo_override_path(str(legacy_plugin))
    assert bad_ws is None and bad_err is not None and "plugin installation directory" in bad_err


def test_p1_r28_3_subdir_normalization_and_dotfiles_home_git_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-R28-3: Workspace plugin subdirs normalize to repo root in __init__, and ~/.git never hijacks $HOME."""
    for k in cns_mcp._WORKSPACE_ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    fake_home = tmp_path / "fake_home"
    (fake_home / ".git").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))

    workspace = _make_workspace_repo(fake_home / "projects", epic_id="EPIC_057_SUB")
    pkg_plugin = workspace / "packages" / "my_plugin"
    pkg_plugin.mkdir(parents=True)
    (pkg_plugin / "plugin.json").write_text('{"name": "my-plugin"}\n', encoding="utf-8")

    # 1. Starting CnsMcpServer in <workspace>/packages/my_plugin normalizes self.repo_root to <workspace>
    srv_sub = cns_mcp.CnsMcpServer(pkg_plugin, profile="cos", allow_repo_override=True)
    assert srv_sub._repo_unresolved is False
    assert srv_sub.repo_root == workspace.resolve()
    is_err, ov = _call_tool(srv_sub, "cns_overview", {})
    assert is_err is False, ov
    assert any(e.get("id") == "EPIC_057_SUB" for e in ov.get("epics") or [])

    # 2. Starting CnsMcpServer in $HOME when $HOME/.git exists (dotfiles repo) stays unresolved and honors initialize/CNS_REPO
    assert cns_mcp._find_workspace_repo_root(fake_home) is None
    srv_home = cns_mcp.CnsMcpServer(fake_home, profile="cos", allow_repo_override=True)
    assert srv_home._repo_unresolved is True
    srv_home.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "rootUri": workspace.as_uri()},
        }
    )
    assert srv_home._repo_unresolved is False
    assert srv_home.repo_root == workspace.resolve()

    # 3. Global ~/.config/opencode with .cns-plugin.json is classified as plugin dir even if ~/.config/.git exists
    opencode_global = fake_home / ".config" / "opencode"
    opencode_global.mkdir(parents=True)
    (fake_home / ".config" / ".git").mkdir(exist_ok=True)
    (opencode_global / ".cns-plugin.json").write_text('{"name": "cns"}\n', encoding="utf-8")
    assert cns_mcp._is_plugin_install_dir(opencode_global) is True


def test_p1_r29_3_non_git_cns_workspace_and_subdirs_under_dotfiles_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-R29-3: Non-Git SwarmCNS workspaces (specs/CNS_HOME.md) and their plugin subdirs resolve even when $HOME/.git exists."""
    for k in cns_mcp._WORKSPACE_ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    fake_home = tmp_path / "fake_home"
    (fake_home / ".git").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))

    # Non-Git SwarmCNS workspace inside $HOME (which has dotfiles $HOME/.git)
    cns_ws = fake_home / "projects" / "cns_only_ws"
    (cns_ws / "specs").mkdir(parents=True)
    (cns_ws / "specs" / "CNS_HOME.md").write_text("# CNS Home\n", encoding="utf-8")
    (cns_ws / "cns").mkdir(parents=True)
    (cns_ws / "cns" / "cns_repo_config.yaml").write_text("repo_id: cns-only\n", encoding="utf-8")
    epic_mod.init_epic(cns_ws / "specs" / "EPIC_058_NGT", "EPIC_058_NGT", "Non-Git Workspace")

    # 1. Direct non-Git workspace resolves cleanly despite $HOME/.git
    res_ws, err_ws = cns_mcp._validate_repo_override_path(str(cns_ws))
    assert err_ws is None, err_ws
    assert res_ws == cns_ws.resolve()

    # 2. Plugin subdirectory inside specs/CNS_HOME.md-only workspace (no .git) resolves to cns_ws
    pkg_plugin = cns_ws / "packages" / "my_plugin"
    pkg_plugin.mkdir(parents=True)
    (pkg_plugin / "plugin.json").write_text('{"name": "my-plugin"}\n', encoding="utf-8")
    assert cns_mcp._is_plugin_install_dir(pkg_plugin) is False
    res_sub, err_sub = cns_mcp._validate_repo_override_path(str(pkg_plugin))
    assert err_sub is None, err_sub
    assert res_sub == cns_ws.resolve()

    srv = cns_mcp.CnsMcpServer(pkg_plugin, profile="cos", allow_repo_override=True)
    assert srv._repo_unresolved is False
    assert srv.repo_root == cns_ws.resolve()
    is_err, ov = _call_tool(srv, "cns_overview", {})
    assert is_err is False, ov
    assert any(e.get("id") == "EPIC_058_NGT" for e in ov.get("epics") or [])
