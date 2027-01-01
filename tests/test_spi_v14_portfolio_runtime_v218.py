"""Tests for Neutral Core SPI v1.4-min, pinned Python runtime, portfolio CSRF domain separation, and hints API."""

from __future__ import annotations

import io
import json
import os
import plistlib
import stat
import subprocess
import sys
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for _p in (str(FRAMEWORK), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_extensions
import cns_service
import cns_site
import epic
import install_global


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_repo(repo: Path, *, repo_id: str, extra_cfg: str = "") -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Tester")
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    cfg = (
        f"repo_id: {repo_id}\n"
        "approval_authority: Owner\n"
        "worktree:\n  enabled: false\n"
        "validate:\n  worktree_check: false\n"
        f"{extra_cfg}"
    )
    (cns_dir / "cns_repo_config.yaml").write_text(cfg, encoding="utf-8")
    (repo / "README.md").write_text(f"# {repo_id}\n", encoding="utf-8")
    epic.init_epic(repo / "specs" / "EPIC_001_TST", "EPIC_001_TST", "Test Epic", light=True)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    return repo


def _dispatch(
    server: Any,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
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

    status_holder: list[int] = [500]
    out_buf = io.BytesIO()

    class _FakeSock:
        def makefile(self, mode: str, *a: Any, **kw: Any) -> Any:
            return io.BytesIO() if "r" in mode else out_buf

        def sendall(self, data: bytes) -> None:
            out_buf.write(data)

    handler = server.RequestHandlerClass.__new__(server.RequestHandlerClass)
    handler.server = server
    handler.client_address = ("127.0.0.1", 55555)
    handler.connection = _FakeSock()
    handler.rfile = io.BytesIO(raw_bytes)
    handler.wfile = out_buf
    handler.command = method
    handler.path = path
    handler.request_version = "HTTP/1.1"
    handler.close_connection = True
    from email.message import Message

    msg = Message()
    for k, v in req_hdrs.items():
        msg[k] = v
    handler.headers = msg
    handler.send_response = lambda code, message=None: status_holder.__setitem__(0, int(code))  # type: ignore[assignment]
    handler.send_header = lambda k, v: None  # type: ignore[assignment]
    handler.end_headers = lambda: None  # type: ignore[assignment]

    fn = getattr(handler, f"do_{method}")
    fn()
    raw_out = out_buf.getvalue().decode("utf-8", errors="replace")
    try:
        return status_holder[0], json.loads(raw_out) if raw_out else None
    except json.JSONDecodeError:
        return status_holder[0], raw_out


@pytest.fixture(autouse=True)
def _clean_extensions() -> Any:
    cns_extensions.clear_registered_extensions()
    cns_extensions.clear_extension_cache()
    yield
    cns_extensions.clear_registered_extensions()
    cns_extensions.clear_extension_cache()


# ---------------------------------------------------------------------------
# 1. Runtime selection & ~/.cns/runtime.json pinning
# ---------------------------------------------------------------------------


def test_select_global_python_prefers_310_with_yaml_and_avoids_clt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clt_py = tmp_path / "clt_python"
    py312_noyaml = tmp_path / "py312_noyaml"
    py311_yaml = tmp_path / "py311_yaml"
    py_symlink = tmp_path / "py_link"
    for p in (clt_py, py312_noyaml, py311_yaml):
        p.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(p, 0o755)
    py_symlink.symlink_to(py311_yaml)

    # Pretend clt_py is Apple CLT 3.9.6 with yaml; py312 has no yaml; py311 has yaml.
    monkeypatch.setattr(install_global, "_APPLE_CLT_PYTHON_PATHS", frozenset({str(clt_py)}))
    monkeypatch.setattr(install_global.sys, "executable", str(clt_py))
    monkeypatch.setattr(install_global.shutil, "which", lambda name: str(py312_noyaml) if name == "python3" else (str(py_symlink) if name == "python3.11" else None))
    monkeypatch.delenv("CONDA_PREFIX", raising=False)

    fake_probes = {
        os.path.realpath(clt_py): {"version_tuple": (3, 9, 6), "python_version": "3.9.6", "has_yaml": True},
        os.path.realpath(py312_noyaml): {"version_tuple": (3, 12, 4), "python_version": "3.12.4", "has_yaml": False},
        os.path.realpath(py311_yaml): {"version_tuple": (3, 11, 9), "python_version": "3.11.9", "has_yaml": True},
    }
    monkeypatch.setattr(install_global, "_probe_python_info", lambda exe: fake_probes.get(exe))

    selected = install_global._select_global_python()
    assert selected == os.path.realpath(py311_yaml)
    assert not os.path.islink(selected)

    # Without yaml on any >=3.10, still prefer >=3.10 over Apple CLT 3.9.6 with yaml.
    fake_probes[os.path.realpath(py311_yaml)] = {"version_tuple": (3, 11, 9), "python_version": "3.11.9", "has_yaml": False}
    selected_no_yaml = install_global._select_global_python()
    assert selected_no_yaml == os.path.realpath(py312_noyaml)


def test_select_global_python_skips_in_repo_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_root = tmp_path / "repo_src"
    fake_root.mkdir()
    in_repo_py = fake_root / "python3"
    out_repo_py = tmp_path / "external_python3"
    for p in (in_repo_py, out_repo_py):
        p.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(p, 0o755)
    monkeypatch.setattr(install_global, "ROOT", fake_root)
    monkeypatch.setattr(install_global.sys, "executable", str(in_repo_py))
    monkeypatch.setattr(install_global.shutil, "which", lambda name: str(out_repo_py) if name == "python3" else None)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    monkeypatch.setattr(
        install_global,
        "_probe_python_info",
        lambda exe: {"version_tuple": (3, 12, 1), "python_version": "3.12.1", "has_yaml": True},
    )
    assert install_global._select_global_python() == os.path.realpath(out_repo_py)


def test_write_and_read_runtime_pin_mode_0600_and_symlink_refusal(tmp_path: Path) -> None:
    prefix = tmp_path / ".cns"
    pin_path = install_global.write_runtime_pin(prefix, python_exe=sys.executable)
    assert pin_path == prefix.resolve() / "runtime.json"
    assert stat.S_IMODE(pin_path.stat().st_mode) == 0o600
    data = install_global.read_runtime_pin(prefix)
    assert data is not None
    assert data["schema_version"] == 1
    assert data["runtime_python"] == os.path.realpath(sys.executable)
    assert data["entry_point_group"] == "swarmcns.plugins"
    assert data["python_version"]
    assert data["selected_at"].endswith("Z")

    # Symlinked runtime.json must be refused on both read and write.
    sym_prefix = tmp_path / ".cns-sym"
    sym_prefix.mkdir()
    (sym_prefix / "runtime.json").symlink_to(pin_path)
    assert install_global.read_runtime_pin(sym_prefix) is None
    with pytest.raises(RuntimeError, match="symlinked"):
        install_global.write_runtime_pin(sym_prefix, python_exe=sys.executable)


def test_install_global_cns_writes_runtime_pin(tmp_path: Path) -> None:
    prefix = tmp_path / "global_cns"
    res = install_global.install_global_cns(prefix, python_exe=sys.executable)
    assert res["runtime_pin_path"].is_file()
    pin = install_global.read_runtime_pin(prefix)
    assert pin is not None
    assert pin["entry_point_group"] == "swarmcns.plugins"
    assert pin["runtime_python"] == os.path.realpath(sys.executable)


def test_cns_service_reads_pinned_runtime_python_and_renders_units(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cns_dir = home / ".cns"
    cns_dir.mkdir(parents=True)
    pinned_py = tmp_path / "pinned_python3"
    pinned_py.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(pinned_py, 0o755)
    real_pinned = os.path.realpath(pinned_py)

    install_global.write_runtime_pin(cns_dir, python_exe=real_pinned)
    assert cns_service.read_pinned_runtime_python(home_dir=home) == real_pinned

    # Symlinked runtime.json falls back to sys.executable.
    bad_home = tmp_path / "bad_home"
    (bad_home / ".cns").mkdir(parents=True)
    (bad_home / ".cns" / "runtime.json").symlink_to(cns_dir / "runtime.json")
    assert cns_service.read_pinned_runtime_python(home_dir=bad_home) == sys.executable

    # Service config rendering picks up pinned Python runtime.
    repo = _init_repo(tmp_path / "svc_repo", repo_id="svc-repo")
    (repo / "cns" / "epic.py").write_text("# stub\n", encoding="utf-8")
    mac_cfg = cns_service.render_service_configs(
        repo,
        os_name="macos",
        services=("dashboard",),
        home_dir=home,
        target_dir=tmp_path / "launch_agents",
    )
    plist_obj = plistlib.loads(mac_cfg["services"][0]["content"].encode("utf-8"))
    assert plist_obj["ProgramArguments"][0] == real_pinned

    lin_cfg = cns_service.render_service_configs(
        repo,
        os_name="linux",
        services=("dashboard",),
        home_dir=home,
        target_dir=tmp_path / "systemd_user",
    )
    assert real_pinned in lin_cfg["services"][0]["content"]


# ---------------------------------------------------------------------------
# 2. SPI v1.4 API version, context tabs, read_post, hard-locked POST CSRF & diagnostics
# ---------------------------------------------------------------------------


def test_spi_v14_api_version_and_backcompat() -> None:
    assert cns_extensions.EXTENSION_API_VERSION == "1.5"
    assert cns_extensions.SUPPORTED_EXTENSION_API_VERSIONS == ("1.0", "1.1", "1.2", "1.3", "1.4", "1.5")

    class _LegacyV13Plugin:
        name = "legacy-v13"
        version = "1.0.0"
        api_version = "1.3"

        def register_dashboard_tabs(self) -> list[dict[str, Any]]:
            return [{"id": "legacy_tab", "label": "Legacy Tab"}]

    cns_extensions.register_extension(_LegacyV13Plugin())
    tabs = cns_extensions.collect_dashboard_tabs()
    assert len(tabs) == 1
    assert tabs[0]["id"] == "legacy_tab"
    assert tabs[0]["scope"] == "repo"


def test_collect_dashboard_tabs_passes_readonly_context_and_gates_portfolio_scope(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "ctx_repo", repo_id="ctx-repo")
    seen_contexts: list[Any] = []

    class _PortfolioPlugin:
        name = "pf-plugin"
        version = "1.4.0"
        api_version = "1.4"

        def register_dashboard_tabs(self, context: Any) -> list[dict[str, Any]]:
            seen_contexts.append(context)
            return [
                {"id": "repo_only", "label": "Repo Tab", "scope": "repo"},
                {"id": "pf_ok", "label": "Portfolio Ok", "scope": "portfolio", "kind": "declarative"},
                {"id": "pf_iframe", "label": "Portfolio Iframe", "scope": "portfolio", "kind": "sandboxed_iframe", "asset_url": "/api/ext/pf-plugin/asset/index.html"},
                {"id": "pf_inrepo", "label": "Portfolio InRepo", "scope": "portfolio", "kind": "declarative", "in_repo_origin": True},
            ]

    cns_extensions.register_extension(_PortfolioPlugin())

    # Repo scope filters out portfolio tabs and passes read-only MappingProxyType context.
    repo_tabs = cns_extensions.collect_dashboard_tabs(
        repo_root=repo,
        scope="repo",
        viewer_scopes=["public"],
        portfolio_repos=[{"repo_id": "ctx-repo"}],
    )
    assert [t["id"] for t in repo_tabs] == ["repo_only"]
    assert isinstance(seen_contexts[0], MappingProxyType)
    assert seen_contexts[0]["scope"] == "repo"
    assert seen_contexts[0]["repo_root"] == str(repo.resolve())
    with pytest.raises(TypeError):
        seen_contexts[0]["scope"] = "tampered"  # type: ignore[index]

    # Portfolio scope rejects unallowlisted plugin.
    unallowed_pf = cns_extensions.collect_dashboard_tabs(repo_root=repo, scope="portfolio")
    assert unallowed_pf == []

    # Portfolio scope allows ONLY declarative, non-in-repo tabs from allowlisted plugin.
    pf_tabs = cns_extensions.collect_dashboard_tabs(
        repo_root=repo,
        scope="portfolio",
        trust_policy={"allowed_extensions": ["pf-plugin"]},
        portfolio_repos=[{"repo_id": "ctx-repo"}],
    )
    assert [t["id"] for t in pf_tabs] == ["pf_ok"]
    assert pf_tabs[0]["scope"] == "portfolio"
    assert pf_tabs[0]["kind"] == "declarative"


def test_collect_dashboard_routes_hardlocks_post_csrf_and_preserves_endpoint_class(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "route_repo", repo_id="route-repo")

    class _RoutePlugin:
        name = "route-plug"
        version = "1.4.0"
        api_version = "1.4"

        def register_dashboard_routes(self) -> list[dict[str, Any]]:
            return [
                {"method": "GET", "path": "/api/ext/route-plug/info", "handler": lambda ctx: {"ok": True}},
                {
                    "method": "POST",
                    "path": "/api/ext/route-plug/search",
                    "endpoint_class": "read_post",
                    "csrf_required": False,  # MUST be ignored & hard-locked True!
                    "handler": lambda ctx: {"ok": True},
                },
                {
                    "method": "POST",
                    "path": "/api/ext/route-plug/write",
                    "endpoint_class": "mutating",
                    "writable_required": False,  # MUST be forced True for mutating!
                    "csrf_required": False,  # MUST be hard-locked True!
                    "handler": lambda ctx: {"ok": True},
                },
                {
                    "method": "GET",
                    "path": "/api/ext/route-plug/bad-ec",
                    "endpoint_class": "mutating",  # Invalid GET+mutating -> rejected
                    "handler": lambda ctx: {"ok": True},
                },
                {
                    "method": "POST",
                    "path": "/api/ext/route-plug/bad-post",
                    "endpoint_class": "read_query",  # Invalid POST+read_query -> rejected
                    "handler": lambda ctx: {"ok": True},
                },
                {
                    "method": "POST",
                    "path": "/api/portfolio/ext/route-plug/agg",
                    "scope": "portfolio",
                    "endpoint_class": "read_post",
                    "csrf_required": False,
                    "handler": lambda ctx: {"ok": True},
                },
            ]

    cns_extensions.register_extension(_RoutePlugin())

    repo_routes = cns_extensions.collect_dashboard_routes(repo_root=repo, scope="repo")
    by_path = {r["path"]: r for r in repo_routes}
    assert set(by_path) == {
        "/api/ext/route-plug/info",
        "/api/ext/route-plug/search",
        "/api/ext/route-plug/write",
    }
    assert by_path["/api/ext/route-plug/info"]["endpoint_class"] == "read_query"
    assert by_path["/api/ext/route-plug/info"]["writable_required"] is False
    assert by_path["/api/ext/route-plug/info"]["csrf_required"] is False

    assert by_path["/api/ext/route-plug/search"]["endpoint_class"] == "read_post"
    assert by_path["/api/ext/route-plug/search"]["writable_required"] is False
    assert by_path["/api/ext/route-plug/search"]["csrf_required"] is True

    assert by_path["/api/ext/route-plug/write"]["endpoint_class"] == "mutating"
    assert by_path["/api/ext/route-plug/write"]["writable_required"] is True
    assert by_path["/api/ext/route-plug/write"]["csrf_required"] is True

    # Portfolio route excluded when unallowlisted, allowed when allowlisted.
    assert cns_extensions.collect_dashboard_routes(repo_root=repo, scope="portfolio") == []
    pf_routes = cns_extensions.collect_dashboard_routes(
        repo_root=repo,
        scope="portfolio",
        trust_policy={"allowed_extensions": ["route-plug"]},
    )
    assert len(pf_routes) == 1
    assert pf_routes[0]["path"] == "/api/portfolio/ext/route-plug/agg"
    assert pf_routes[0]["scope"] == "portfolio"
    assert pf_routes[0]["csrf_required"] is True
    assert pf_routes[0]["writable_required"] is False


def test_evaluate_portfolio_extension_route_gate_precedence() -> None:
    gate = cns_extensions.evaluate_portfolio_extension_route_gate
    assert gate(True, True, True, True, "post", "read_post", True, True, True) == "deny_in_repo"
    assert gate(False, False, True, True, "post", "read_post", True, True, True) == "deny_unallowlisted"
    assert gate(False, True, False, True, "post", "read_post", True, True, True) == "deny_trust_pin"
    assert gate(False, True, True, False, "post", "read_post", True, True, True) == "deny_scope_mismatch"
    assert gate(False, True, True, True, "get_head", "mutating", True, True, True) == "deny_method"
    assert gate(False, True, True, True, "post", "read_post", False, False, True) == "deny_csrf_missing"
    assert gate(False, True, True, True, "post", "read_post", False, True, False) == "deny_csrf_domain_mismatch"
    assert gate(False, True, True, True, "post", "mutating", False, True, True) == "deny_readonly"
    assert gate(False, True, True, True, "post", "read_post", False, True, True) == "allow"
    assert gate(False, True, True, True, "post", "mutating", True, True, True) == "allow"
    assert gate(False, True, True, True, "get_head", "read_query", False, False, False) == "allow"


def test_extension_diagnostics_redacts_secrets_and_captures_tab_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "diag_repo", repo_id="diag-repo")
    cns_home = tmp_path / "cns_home"
    install_global.write_runtime_pin(cns_home, python_exe=sys.executable)
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(cns_home))

    class _ExplodingTabPlugin:
        name = "boom-plug"
        version = "1.0.0"
        api_version = "1.4"

        def register_dashboard_tabs(self, context: Any) -> list[dict[str, Any]]:
            raise RuntimeError("boom with sk-1234567890abcdefghijklmnop and token=supersecretvalue")

    cns_extensions.register_extension(_ExplodingTabPlugin())
    assert cns_extensions.collect_dashboard_tabs(repo_root=repo) == []
    diag = cns_extensions.collect_extension_diagnostics(repo_root=repo)
    assert diag["ok"] is False
    assert diag["runtime_python"] == os.path.realpath(sys.executable)
    assert diag["runtime_source"] == "runtime_json"
    assert diag["errored_count"] == 1
    reason = diag["errored"][0]["reason"]
    assert "sk-1234567890" not in reason
    assert "supersecretvalue" not in reason


# ---------------------------------------------------------------------------
# 3. HTTP integration: read_post, CSRF domain separation, portfolio quarantine & hints API
# ---------------------------------------------------------------------------


def test_site_spi_v14_read_post_csrf_domain_separation_and_context_obj(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_ro = _init_repo(tmp_path / "repo_ro", repo_id="repo-ro")
    repo_rw = _init_repo(tmp_path / "repo_rw", repo_id="repo-rw")
    cns_home = tmp_path / "cns_home"
    install_global.write_runtime_pin(cns_home, python_exe=sys.executable)
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(cns_home))

    # Allowlist plugin via local trust policy helper patch.
    import cns_trust

    monkeypatch.setattr(
        cns_trust,
        "load_local_trust_policy",
        lambda _root: {"allowed_extensions": ["suite-plug"]},
    )

    seen_handler_ctx: dict[str, Any] = {}

    class _SuitePlugin:
        name = "suite-plug"
        version = "1.4.0"
        api_version = "1.4"

        def register_dashboard_tabs(self, context: Any) -> list[dict[str, Any]]:
            return [
                {"id": "suite_pf", "label": "Suite PF", "scope": "portfolio", "kind": "declarative"},
                {"id": "suite_repo", "label": "Suite Repo", "scope": "repo", "kind": "declarative"},
            ]

        def register_dashboard_routes(self) -> list[dict[str, Any]]:
            def _capture(ctx: dict[str, Any]) -> dict[str, Any]:
                seen_handler_ctx.clear()
                seen_handler_ctx.update(ctx)
                return {"ok": True, "scope": ctx["scope"], "repo_id": ctx["repo_id"], "echo": ctx["body"]}

            return [
                {
                    "method": "POST",
                    "path": "/api/ext/suite-plug/query",
                    "endpoint_class": "read_post",
                    "csrf_required": False,
                    "handler": _capture,
                },
                {
                    "method": "POST",
                    "path": "/api/ext/suite-plug/mutate",
                    "endpoint_class": "mutating",
                    "handler": _capture,
                },
                {
                    "method": "GET",
                    "path": "/api/portfolio/ext/suite-plug/summary",
                    "scope": "portfolio",
                    "handler": _capture,
                },
                {
                    "method": "POST",
                    "path": "/api/portfolio/ext/suite-plug/query",
                    "scope": "portfolio",
                    "endpoint_class": "read_post",
                    "csrf_required": False,
                    "handler": _capture,
                },
                {
                    "method": "POST",
                    "path": "/api/portfolio/ext/suite-plug/mutate",
                    "scope": "portfolio",
                    "endpoint_class": "mutating",
                    "handler": _capture,
                },
            ]

    cns_extensions.register_extension(_SuitePlugin())

    srv = cns_site.create_live_server(
        repo_ro,
        host="127.0.0.1",
        port=0,
        repos=[repo_ro, repo_rw],
        writable_repos=["repo-rw"],
        epic_mod=epic,
    )
    try:
        tok_ro = srv.cns_repo_csrf_tokens["repo-ro"]
        tok_rw = srv.cns_repo_csrf_tokens["repo-rw"]
        tok_pf = srv.cns_portfolio_csrf_token
        assert tok_pf not in (tok_ro, tok_rw)

        # GET /api/portfolio exposes portfolio_tabs, runtime_python, diagnostics, portfolio_csrf_token.
        st_pf, pf = _dispatch(srv, "GET", "/api/portfolio")
        assert st_pf == 200
        assert pf["portfolio_csrf_token"] == tok_pf
        assert pf["runtime_python"] == os.path.realpath(sys.executable)
        assert [t["id"] for t in pf["portfolio_tabs"]] == ["suite_pf"]
        assert pf["extension_diagnostics"]["runtime_source"] == "runtime_json"

        # read_post on read-only repo SUCCEEDS with matching repo CSRF.
        # Strict CSRF domain separation: repo-scoped routes receive ONLY their own repo's token.
        st, body = _dispatch(
            srv,
            "POST",
            "/api/repos/repo-ro/ext/suite-plug/query",
            body={"q": "hello"},
            headers={"X-SwarmCNS-CSRF": tok_ro},
        )
        assert st == 200 and body["ok"] is True and body["echo"] == {"q": "hello"}
        assert "viewer" in seen_handler_ctx
        assert seen_handler_ctx["writable_repos"] == ()
        assert seen_handler_ctx["cns_repo_csrf_tokens"] == {"repo-ro": tok_ro}
        assert seen_handler_ctx["portfolio_csrf_token"] is None
        assert seen_handler_ctx["portfolio_repos"] == ()

        # Portfolio CSRF token MUST be rejected on repo-scoped POST.
        st_cross_repo, body_cross_repo = _dispatch(
            srv,
            "POST",
            "/api/repos/repo-ro/ext/suite-plug/query",
            body={"q": "x"},
            headers={"X-SwarmCNS-CSRF": tok_pf},
        )
        assert st_cross_repo == 403 and body_cross_repo["error"] == "invalid_csrf"

        # Repo CSRF token MUST be rejected on portfolio-scoped POST.
        st_cross_pf, body_cross_pf = _dispatch(
            srv,
            "POST",
            "/api/portfolio/ext/suite-plug/query",
            body={"q": "x"},
            headers={"X-SwarmCNS-CSRF": tok_rw},
        )
        assert st_cross_pf == 403 and body_cross_pf["error"] == "invalid_csrf"

        # Missing CSRF rejected on read_post even though plugin asked for csrf_required=False.
        st_nocsrf, _ = _dispatch(
            srv,
            "POST",
            "/api/repos/repo-ro/ext/suite-plug/query",
            body={"q": "x"},
        )
        assert st_nocsrf == 403

        # Mutating POST on read-only repo MUST return 405 even with valid repo CSRF.
        st_mut_ro, _ = _dispatch(
            srv,
            "POST",
            "/api/repos/repo-ro/ext/suite-plug/mutate",
            body={"x": 1},
            headers={"X-SwarmCNS-CSRF": tok_ro},
        )
        assert st_mut_ro == 405

        # Mutating POST on writable repo succeeds with matching repo CSRF (still repo-isolated).
        st_mut_rw, body_mut_rw = _dispatch(
            srv,
            "POST",
            "/api/repos/repo-rw/ext/suite-plug/mutate",
            body={"x": 1},
            headers={"X-SwarmCNS-CSRF": tok_rw},
        )
        assert st_mut_rw == 200 and body_mut_rw["ok"] is True
        assert seen_handler_ctx["writable_repos"] == ("repo-rw",)
        assert seen_handler_ctx["cns_repo_csrf_tokens"] == {"repo-rw": tok_rw}
        assert seen_handler_ctx["portfolio_csrf_token"] is None
        assert seen_handler_ctx["portfolio_repos"] == ()

        # Portfolio GET and portfolio POST (read_post + mutating) succeed with portfolio_csrf_token
        # and receive full cross-repo portfolio context.
        st_pf_get, body_pf_get = _dispatch(srv, "GET", "/api/portfolio/ext/suite-plug/summary")
        assert st_pf_get == 200 and body_pf_get["scope"] == "portfolio"
        assert seen_handler_ctx["writable_repos"] == ["repo-rw"]
        assert set(seen_handler_ctx["cns_repo_csrf_tokens"]) == {"repo-ro", "repo-rw"}
        assert seen_handler_ctx["portfolio_csrf_token"] == tok_pf
        assert len(seen_handler_ctx["portfolio_repos"]) == 2

        st_pf_q, body_pf_q = _dispatch(
            srv,
            "POST",
            "/api/portfolio/ext/suite-plug/query",
            body={"all": True},
            headers={"X-SwarmCNS-CSRF": tok_pf},
        )
        assert st_pf_q == 200 and body_pf_q["scope"] == "portfolio"

        st_pf_m, body_pf_m = _dispatch(
            srv,
            "POST",
            "/api/portfolio/ext/suite-plug/mutate",
            body={"all": True},
            headers={"X-SwarmCNS-CSRF": tok_pf},
        )
        assert st_pf_m == 200 and body_pf_m["scope"] == "portfolio"
    finally:
        srv.server_close()


def test_portfolio_per_repo_trust_anchor_quarantine_and_tab_diag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good_repo = _init_repo(tmp_path / "good_repo", repo_id="good-repo")
    bad_repo = _init_repo(tmp_path / "bad_repo", repo_id="bad-repo")

    real_anchor = cns_extensions.verify_local_trust_anchor

    def _mock_anchor(*, repo_root: Path | str | None = None, **kw: Any) -> dict[str, Any]:
        if repo_root is not None and Path(repo_root).resolve() == bad_repo.resolve():
            return {"ok": False, "reason": "simulated_anchor_failure sk-secret999999999999"}
        return real_anchor(repo_root=repo_root, **kw)

    monkeypatch.setattr(cns_extensions, "verify_local_trust_anchor", _mock_anchor)

    # Also simulate collect_dashboard_tabs throwing to verify non-silent capture in cns_site.
    monkeypatch.setattr(
        cns_extensions,
        "collect_dashboard_tabs",
        lambda **_kw: (_ for _ in ()).throw(RuntimeError("tab boom token=hidden123456")),
    )

    class _Dummy:
        name = "dummy-plug"
        version = "1.0.0"
        api_version = "1.4"

    cns_extensions.register_extension(_Dummy())

    srv = cns_site.create_live_server(
        good_repo,
        host="127.0.0.1",
        port=0,
        repos=[good_repo, bad_repo],
        writable_repos=["good-repo", "bad-repo"],
        epic_mod=epic,
    )
    try:
        st, pf = _dispatch(srv, "GET", "/api/portfolio")
        assert st == 200
        by_id = {r["repo_id"]: r for r in pf["repos"]}
        assert by_id["good-repo"]["tile_quarantined"] is False
        assert by_id["good-repo"]["trust_anchor_ok"] is True
        assert by_id["good-repo"]["writable"] is True

        assert by_id["bad-repo"]["tile_quarantined"] is True
        assert by_id["bad-repo"]["trust_anchor_ok"] is False
        assert by_id["bad-repo"]["trust_status"] == "quarantined"
        assert by_id["bad-repo"]["writable"] is False
        assert "sk-secret999999999999" not in json.dumps(by_id["bad-repo"])

        diag = pf["extension_diagnostics"]
        assert diag["ok"] is False
        assert diag["errored_count"] == 1
        assert len(diag["errored"]) == 1
        assert "hidden123456" not in json.dumps(diag)
    finally:
        srv.server_close()


def test_hints_get_and_dismiss_api(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "hints_repo", repo_id="hints-repo")
    srv_ro = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=False, epic_mod=epic)
    try:
        st_get, data = _dispatch(srv_ro, "GET", "/api/hints")
        assert st_get == 200 and data["ok"] is True
        assert data["repo_id"] == "hints-repo"
        assert isinstance(data["scale_advisories"], list)
        assert data["dismissed_ids"] == []

        # Read-only server rejects dismiss with 405.
        st_dis_ro, _ = _dispatch(
            srv_ro,
            "POST",
            "/api/hints/dismiss",
            body={"hint_id": "scale_advisor_topology"},
            headers={"X-SwarmCNS-CSRF": srv_ro.cns_csrf_token},
        )
        assert st_dis_ro == 405
    finally:
        srv_ro.server_close()

    srv_rw = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=True, epic_mod=epic)
    try:
        # Missing CSRF rejected with 403.
        st_nocsrf, _ = _dispatch(srv_rw, "POST", "/api/hints/dismiss", body={"hint_id": "scale_advisor_topology"})
        assert st_nocsrf == 403

        # Invalid hint_id rejected with 400.
        st_bad, _ = _dispatch(
            srv_rw,
            "POST",
            "/api/hints/dismiss",
            body={"hint_id": "../evil"},
            headers={"X-SwarmCNS-CSRF": srv_rw.cns_csrf_token},
        )
        assert st_bad == 400

        # Unknown (syntactically valid) hint_id rejected with 400 unknown_hint_id.
        st_unk, unk_body = _dispatch(
            srv_rw,
            "POST",
            "/api/hints/dismiss",
            body={"hint_id": "not_a_real_hint"},
            headers={"X-SwarmCNS-CSRF": srv_rw.cns_csrf_token},
        )
        assert st_unk == 400 and unk_body["error"] == "unknown_hint_id"

        # Valid dismiss succeeds and persists.
        st_ok, dis_data = _dispatch(
            srv_rw,
            "POST",
            "/api/hints/dismiss",
            body={"hint_id": "scale_advisor_topology"},
            headers={"X-SwarmCNS-CSRF": srv_rw.cns_csrf_token},
        )
        assert st_ok == 200 and dis_data["ok"] is True
        assert "scale_advisor_topology" in dis_data["dismissed"]

        st_after, after = _dispatch(srv_rw, "GET", "/api/hints")
        assert st_after == 200
        assert "scale_advisor_topology" in after["dismissed_ids"]

        # Special hint_id="all" remains allowed.
        st_all, all_data = _dispatch(
            srv_rw,
            "POST",
            "/api/hints/dismiss",
            body={"hint_id": "all"},
            headers={"X-SwarmCNS-CSRF": srv_rw.cns_csrf_token},
        )
        assert st_all == 200 and all_data["ok"] is True
    finally:
        srv_rw.server_close()


def test_read_post_with_writable_required_fails_closed_405(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cns_trust

    repo_ro = _init_repo(tmp_path / "wp_ro", repo_id="wp-ro")
    monkeypatch.setattr(cns_trust, "load_local_trust_policy", lambda _root: {"allowed_extensions": ["wp-plug"]})

    class _WritableReadPostPlugin:
        name = "wp-plug"
        version = "1.4.0"
        api_version = "1.4"

        def register_dashboard_routes(self) -> list[dict[str, Any]]:
            return [
                {
                    "method": "POST",
                    "path": "/api/ext/wp-plug/check",
                    "endpoint_class": "read_post",
                    "writable_required": True,
                    "handler": lambda _ctx: {"ok": True},
                },
                {
                    "method": "POST",
                    "path": "/api/portfolio/ext/wp-plug/check",
                    "scope": "portfolio",
                    "endpoint_class": "read_post",
                    "writable_required": True,
                    "handler": lambda _ctx: {"ok": True},
                },
            ]

    cns_extensions.register_extension(_WritableReadPostPlugin())
    srv = cns_site.create_live_server(repo_ro, host="127.0.0.1", port=0, writable=False, epic_mod=epic)
    try:
        st_repo, _ = _dispatch(
            srv,
            "POST",
            "/api/ext/wp-plug/check",
            body={},
            headers={"X-SwarmCNS-CSRF": srv.cns_csrf_token},
        )
        assert st_repo == 405

        st_pf, _ = _dispatch(
            srv,
            "POST",
            "/api/portfolio/ext/wp-plug/check",
            body={},
            headers={"X-SwarmCNS-CSRF": srv.cns_portfolio_csrf_token},
        )
        assert st_pf == 405
    finally:
        srv.server_close()


def test_runtime_pin_validation_and_secondary_portfolio_repo_origin_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. install_global._select_global_python rejects bad explicit python_exe values.
    non_exec = tmp_path / "non_exec_py"
    non_exec.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(non_exec, 0o644)
    with pytest.raises(ValueError, match="Explicit python_exe"):
        install_global._select_global_python(str(non_exec))
    with pytest.raises(ValueError, match="Explicit python_exe"):
        install_global._select_global_python(str(tmp_path / "does_not_exist_py"))
    in_repo_dir = tmp_path / "fake_root"
    in_repo_dir.mkdir()
    in_repo_py = in_repo_dir / "python3"
    in_repo_py.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(in_repo_py, 0o755)
    monkeypatch.setattr(install_global, "ROOT", in_repo_dir)
    with pytest.raises(ValueError, match="Explicit python_exe"):
        install_global._select_global_python(str(in_repo_py))

    # 2. cns_extensions._read_pinned_runtime_info rejects ephemeral/relative/non-exec paths.
    cns_home = tmp_path / "cns_rt"
    cns_home.mkdir()
    ephemeral_py = tmp_path / ".cache" / "uv" / "python3"
    ephemeral_py.parent.mkdir(parents=True)
    ephemeral_py.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(ephemeral_py, 0o755)
    for bad_py in (str(ephemeral_py), "relative/python3", str(non_exec), f"{sys.executable}\n"):
        (cns_home / "runtime.json").write_text(
            json.dumps({"runtime_python": bad_py, "python_version": "3.12.0"}),
            encoding="utf-8",
        )
        rt = cns_extensions._read_pinned_runtime_info(cns_home=cns_home)
        assert rt["runtime_source"] == "sys_executable"

    # 3. scope="portfolio" rejects plugin originating inside a SECONDARY portfolio repo.
    primary_repo = _init_repo(tmp_path / "pf_primary", repo_id="pf-primary")
    secondary_repo = _init_repo(tmp_path / "pf_secondary", repo_id="pf-secondary")
    sec_plugin_file = secondary_repo / "sec_pf_plugin.py"
    sec_plugin_file.write_text(
        "class SecPfPlugin:\n"
        "    name = 'sec-pf-plug'\n"
        "    version = '1.4.0'\n"
        "    api_version = '1.4'\n"
        "    def register_dashboard_tabs(self):\n"
        "        return [{'id': 'sec_tab', 'label': 'Sec', 'scope': 'portfolio', 'kind': 'declarative'}]\n"
        "    def register_dashboard_routes(self):\n"
        "        return [{'method': 'GET', 'path': '/api/portfolio/ext/sec-pf-plug/x', 'scope': 'portfolio', 'handler': lambda _c: {'ok': True}}]\n",
        encoding="utf-8",
    )
    import importlib.util

    spec = importlib.util.spec_from_file_location("sec_pf_plugin", sec_plugin_file)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sec_pf_plugin"] = mod
    try:
        spec.loader.exec_module(mod)
        cns_extensions.register_extension(mod.SecPfPlugin())
        pol = {"allowed_extensions": ["sec-pf-plug"]}

        tabs = cns_extensions.collect_dashboard_tabs(
            repo_root=primary_repo,
            scope="portfolio",
            portfolio_repo_roots=[str(primary_repo), str(secondary_repo)],
            trust_policy=pol,
        )
        assert not any(t["id"] == "sec_tab" for t in tabs)

        routes = cns_extensions.collect_dashboard_routes(
            repo_root=primary_repo,
            scope="portfolio",
            portfolio_repo_roots=[str(primary_repo), str(secondary_repo)],
            trust_policy=pol,
        )
        assert not any(r["path"] == "/api/portfolio/ext/sec-pf-plug/x" for r in routes)
    finally:
        sys.modules.pop("sec_pf_plugin", None)


def test_untrusted_repo_denied_and_post_boot_quarantine_isolated_in_portfolio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cns_trust

    repo_a = _init_repo(tmp_path / "pf_q_a", repo_id="repo-a")
    repo_b = _init_repo(tmp_path / "pf_q_b", repo_id="repo-b")
    monkeypatch.setattr(
        cns_trust,
        "load_local_trust_policy",
        lambda _root: {"allowed_extensions": ["trust-gate-plug"]},
    )

    quarantined_roots: set[Path] = set()
    real_anchor = cns_extensions.verify_local_trust_anchor

    def _dynamic_anchor(*, repo_root: Path | str | None = None, **kw: Any) -> dict[str, Any]:
        if repo_root is not None and Path(repo_root).resolve() in quarantined_roots:
            return {"ok": False, "reason": "post_boot_trust_anchor_revoked"}
        return real_anchor(repo_root=repo_root, **kw)

    monkeypatch.setattr(cns_extensions, "verify_local_trust_anchor", _dynamic_anchor)

    captured: dict[str, Any] = {}

    class _TrustGatePlugin:
        name = "trust-gate-plug"
        version = "1.4.0"
        api_version = "1.4"

        def register_dashboard_tabs(self, _ctx: Any) -> list[dict[str, Any]]:
            return [{"id": "tg_pf_tab", "label": "TG PF", "scope": "portfolio", "kind": "declarative"}]

        def register_dashboard_routes(self) -> list[dict[str, Any]]:
            def _cap(ctx: dict[str, Any]) -> dict[str, Any]:
                captured.clear()
                captured.update(ctx)
                return {"ok": True, "repo_id": ctx["repo_id"], "scope": ctx["scope"]}

            return [
                {"method": "GET", "path": "/api/ext/trust-gate-plug/info", "handler": _cap},
                {
                    "method": "POST",
                    "path": "/api/ext/trust-gate-plug/read",
                    "endpoint_class": "read_post",
                    "handler": _cap,
                },
                {
                    "method": "POST",
                    "path": "/api/ext/trust-gate-plug/write",
                    "endpoint_class": "mutating",
                    "handler": _cap,
                },
                {
                    "method": "GET",
                    "path": "/api/portfolio/ext/trust-gate-plug/info",
                    "scope": "portfolio",
                    "handler": _cap,
                },
                {
                    "method": "POST",
                    "path": "/api/portfolio/ext/trust-gate-plug/read",
                    "scope": "portfolio",
                    "endpoint_class": "read_post",
                    "handler": _cap,
                },
                {
                    "method": "POST",
                    "path": "/api/portfolio/ext/trust-gate-plug/write",
                    "scope": "portfolio",
                    "endpoint_class": "mutating",
                    "handler": _cap,
                },
            ]

    cns_extensions.register_extension(_TrustGatePlugin())

    srv = cns_site.create_live_server(
        repo_a,
        host="127.0.0.1",
        port=0,
        repos=[repo_a, repo_b],
        writable_repos=["repo-a"],
        epic_mod=epic,
    )
    try:
        tok_a = srv.cns_repo_csrf_tokens["repo-a"]
        tok_b = srv.cns_repo_csrf_tokens["repo-b"]
        tok_pf = srv.cns_portfolio_csrf_token

        # Quarantine primary repo (repo-a) AFTER server boot; repo-b remains trusted (read-only).
        quarantined_roots.add(repo_a.resolve())

        # Untrusted repo MUST be denied on GET, read_post, AND mutating /api/ext/* routes.
        st_get_q, body_get_q = _dispatch(srv, "GET", "/api/repos/repo-a/ext/trust-gate-plug/info")
        assert st_get_q == 403 and body_get_q["error"] == "deny_trust_pin"

        st_rp_q, body_rp_q = _dispatch(
            srv,
            "POST",
            "/api/repos/repo-a/ext/trust-gate-plug/read",
            body={},
            headers={"X-SwarmCNS-CSRF": tok_a},
        )
        assert st_rp_q == 403 and body_rp_q["error"] == "deny_trust_pin"

        st_mut_q, body_mut_q = _dispatch(
            srv,
            "POST",
            "/api/repos/repo-a/ext/trust-gate-plug/write",
            body={},
            headers={"X-SwarmCNS-CSRF": tok_a},
        )
        assert st_mut_q == 403 and body_mut_q["error"] == "deny_trust_pin"

        # Trusted sibling repo (repo-b) still serves /api/ext/* GET and read_post.
        st_get_b, _ = _dispatch(srv, "GET", "/api/repos/repo-b/ext/trust-gate-plug/info")
        assert st_get_b == 200
        st_rp_b, _ = _dispatch(
            srv,
            "POST",
            "/api/repos/repo-b/ext/trust-gate-plug/read",
            body={},
            headers={"X-SwarmCNS-CSRF": tok_b},
        )
        assert st_rp_b == 200

        # GET /api/portfolio still exposes portfolio_tabs via trusted sibling repo-b.
        st_pf, pf = _dispatch(srv, "GET", "/api/portfolio")
        assert st_pf == 200
        assert [t["id"] for t in pf["portfolio_tabs"]] == ["tg_pf_tab"]

        # Portfolio GET/read_post still succeed via repo-b, AND quarantined repo-a is
        # stripped from cns_repo_csrf_tokens and writable_repos.
        st_pf_get, _ = _dispatch(srv, "GET", "/api/portfolio/ext/trust-gate-plug/info")
        assert st_pf_get == 200
        assert "repo-a" not in captured["cns_repo_csrf_tokens"]
        assert "repo-b" in captured["cns_repo_csrf_tokens"]
        assert captured["writable_repos"] == []
        pf_by_id = {item["repo_id"]: item for item in captured["portfolio_repos"]}
        assert pf_by_id["repo-a"]["tile_quarantined"] is True
        assert pf_by_id["repo-a"]["writable"] is False

        # Since the only writable repo (repo-a) is quarantined, mutating portfolio POST returns 405.
        st_pf_mut, _ = _dispatch(
            srv,
            "POST",
            "/api/portfolio/ext/trust-gate-plug/write",
            body={},
            headers={"X-SwarmCNS-CSRF": tok_pf},
        )
        assert st_pf_mut == 405

        # Quarantine ALL repos -> portfolio_tabs empty and /api/portfolio/ext/* denied 403.
        quarantined_roots.add(repo_b.resolve())
        st_pf_all, pf_all = _dispatch(srv, "GET", "/api/portfolio")
        assert st_pf_all == 200 and pf_all["portfolio_tabs"] == []

        st_pf_get_all, body_pf_get_all = _dispatch(srv, "GET", "/api/portfolio/ext/trust-gate-plug/info")
        assert st_pf_get_all == 403 and body_pf_get_all["error"] == "deny_trust_pin"
    finally:
        srv.server_close()
