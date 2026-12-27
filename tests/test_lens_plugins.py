"""Tests for EPIC_067_LNS/S2-01:
- Shared zero-DOM-sink cns-lens-widget.js (all 8 Tier-1 primitives)
- Dashboard View Plugin Renderer (Tier 1 declarative + Tier 2 sandboxed_iframe)
- Multi-Scope Substrate SPI public-only default clamping & allow_view_plugins
- /api/ext/<plugin>/asset/<file> strict CSP & traversal/symlink rejection
- Lean 4 #101 LensPluginGateMatrix parity & soundness checks
"""

from __future__ import annotations

import io
import itertools
import json
import re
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

import cns_config  # noqa: E402
import cns_extensions  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402

ASSETS_DIR = FRAMEWORK / "site_assets"
WIDGET_PATH = ASSETS_DIR / "cns-lens-widget.js"
LEAN_MATRIX_PATH = ROOT / "formal" / "lean" / "CnsFormal" / "LensPluginGateMatrix.lean"
LEAN_ROOT_PATH = ROOT / "formal" / "lean" / "CnsFormal.lean"

EXPECTED_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'none'"
)


class _DummyLensPlugin:
    name = "demo-lens"
    version = "1.0.0"
    api_version = "1.1"

    def __init__(self, tabs: list[dict[str, Any]], asset_dir: Path | None = None) -> None:
        self._tabs = tabs
        self._asset_dir = asset_dir

    def register_dashboard_tabs(self) -> list[dict[str, Any]]:
        return list(self._tabs)

    def register_dashboard_assets(self) -> str | None:
        return str(self._asset_dir) if self._asset_dir is not None else None


@pytest.fixture(autouse=True)
def _reset_extensions() -> Any:
    cns_extensions.clear_registered_extensions()
    yield
    cns_extensions.clear_registered_extensions()


def _init_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "cns_repo_config.yaml").write_text(
        "repo_id: lens-plugin-test\n"
        "approval_authority: Owner\n"
        "worktree:\n  enabled: false\n",
        encoding="utf-8",
    )
    return repo


def test_lens_plugin_gate_matrix_128_states_and_lean_parity() -> None:
    assert LEAN_MATRIX_PATH.is_file()
    lean_txt = LEAN_MATRIX_PATH.read_text(encoding="utf-8")
    assert not re.search(r"\b(sorry|admit|axiom)\b", lean_txt), "Lean matrix contains forbidden word"
    assert "import CnsFormal.LensPluginGateMatrix" in LEAN_ROOT_PATH.read_text(encoding="utf-8")

    # Exhaustively verify all 128 finite states (2^6 bools x 2 render kinds)
    for (
        in_repo,
        allowlisted,
        kind,
        sandbox_ok,
        csp_ok,
        scope_ok,
        writable,
    ) in itertools.product(
        (False, True),
        (False, True),
        ("declarative", "sandboxed_iframe"),
        (False, True),
        (False, True),
        (False, True),
        (False, True),
    ):
        v = cns_extensions.evaluate_lens_plugin_gate(
            in_repo_origin=in_repo,
            plugin_allowlisted=allowlisted,
            render_kind=kind,
            sandbox_strict=sandbox_ok,
            csp_strict=csp_ok,
            viewer_scope_ok=scope_ok,
            writable_requested=writable,
        )
        assert v in cns_extensions.LENS_PLUGIN_GATE_VERDICTS
        if in_repo:
            assert v == "deny_in_repo"
        elif kind == "sandboxed_iframe" and not allowlisted:
            assert v == "deny_unallowlisted"
        elif kind == "sandboxed_iframe" and not sandbox_ok:
            assert v == "deny_unsafe_sandbox"
        elif kind == "sandboxed_iframe" and not csp_ok:
            assert v == "deny_weak_csp"
        elif writable:
            assert v == "deny_writable_channel"
        elif not scope_ok:
            assert v == "deny_scope_isolation"
        elif kind == "sandboxed_iframe":
            assert v == "allow_sandboxed_iframe"
        else:
            assert v == "allow_declarative"

    # Unknown render_kind always fails closed
    assert (
        cns_extensions.evaluate_lens_plugin_gate(False, True, "raw_html", True, True, True, False)
        == "deny_invalid_kind"
    )


def test_sandbox_and_csp_validators_strict() -> None:
    assert cns_extensions.is_strict_sandbox_attr("allow-scripts") is True
    assert cns_extensions.is_strict_sandbox_attr("allow-scripts allow-same-origin") is False
    assert cns_extensions.is_strict_sandbox_attr("allow-scripts allow-top-navigation") is False
    assert cns_extensions.is_strict_sandbox_attr("allow-scripts allow-forms") is False
    assert cns_extensions.is_strict_sandbox_attr("") is False

    assert cns_extensions.is_strict_iframe_csp(EXPECTED_CSP) is True
    assert cns_extensions.is_strict_iframe_csp("default-src *") is False
    assert cns_extensions.is_strict_iframe_csp(EXPECTED_CSP + "; frame-src *") is False
    assert cns_extensions.is_strict_iframe_csp("") is False


def test_multi_scope_public_only_default_and_config_opt_in(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")

    # Public scope allowed by default for sandboxed_iframe
    pub = cns_extensions.evaluate_scope_view_plugin_policy(
        ["public"], repo_root=repo, render_kind="sandboxed_iframe"
    )
    assert pub["viewer_scope_ok"] is True

    # Non-public scope clamped (blocked) by default for sandboxed_iframe
    priv = cns_extensions.evaluate_scope_view_plugin_policy(
        ["public", "local_private"], repo_root=repo, render_kind="sandboxed_iframe"
    )
    assert priv["viewer_scope_ok"] is False
    assert priv["scope_clamped_public"] is True
    assert "local_private" in priv["blocked_scopes"]

    # Non-disk-indexed mount defaults to blocked for sandboxed_iframe
    no_idx = cns_extensions.evaluate_scope_view_plugin_policy(
        ["public"], repo_root=repo, has_no_disk_index_mount=True, render_kind="sandboxed_iframe"
    )
    assert no_idx["viewer_scope_ok"] is False
    assert "no_disk_index_mount" in no_idx["blocked_scopes"]

    # Declarative tier stays allowed under ViewerContext filtering
    decl = cns_extensions.evaluate_scope_view_plugin_policy(
        ["public", "local_private"], repo_root=repo, has_no_disk_index_mount=True, render_kind="declarative"
    )
    assert decl["viewer_scope_ok"] is True

    # Explicit per-scope allow_view_plugins opt-in unlocks sandboxed_iframe for that scope
    opted = cns_extensions.evaluate_scope_view_plugin_policy(
        ["public", "team_alpha"],
        repo_root=repo,
        trust_policy={"allow_view_plugins_scopes": ["team_alpha"]},
        render_kind="sandboxed_iframe",
    )
    assert opted["viewer_scope_ok"] is True

    # cns_config parses boolean allow_view_plugins on storage.mounts
    mount_dir = tmp_path / "mnt"
    mount_dir.mkdir()
    parsed = cns_config.load_storage_mounts_config(
        {
            "storage": {
                "mounts": {
                    "m1": {
                        "backend": "git_plain",
                        "path": str(mount_dir),
                        "default_scope": "mount:m1",
                        "allow_view_plugins": False,
                    }
                }
            }
        },
        repo_root=repo,
    )
    assert parsed["m1"]["allow_view_plugins"] is False

    with pytest.raises(cns_config.SwarmCNSConfigError):
        cns_config.load_storage_mounts_config(
            {
                "storage": {
                    "mounts": {
                        "m1": {
                            "backend": "git_plain",
                            "path": str(mount_dir),
                            "allow_view_plugins": "yes",
                        }
                    }
                }
            },
            repo_root=repo,
        )


def test_collect_dashboard_tabs_tier1_tier2_and_reserved_rejection(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    ext_assets = tmp_path / "ext_assets"
    ext_assets.mkdir()
    (ext_assets / "index.html").write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")

    plugin = _DummyLensPlugin(
        tabs=[
            {"id": "mission", "label": "Hijack"},  # reserved -> dropped
            {
                "id": "custom-decl",
                "label": "Custom Declarative",
                "kind": "declarative",
                "data_url": "/api/ext/demo-lens/data",
            },
            {
                "id": "custom-iframe-bad",
                "label": "Unsafe Sandbox",
                "kind": "sandboxed_iframe",
                "asset_url": "/api/ext/demo-lens/asset/index.html",
                "sandbox": "allow-scripts allow-same-origin",
            },
            {
                "id": "custom-iframe-ok",
                "label": "3D Proof Graph",
                "kind": "sandboxed_iframe",
                "asset_url": "/api/ext/demo-lens/asset/index.html",
            },
            {
                "id": "custom-inrepo",
                "label": "In-Repo JS",
                "kind": "declarative",
                "in_repo_origin": True,
                "data_url": "/api/ext/demo-lens/data",
            },
        ],
        asset_dir=ext_assets,
    )
    cns_extensions.register_extension(plugin, name="demo-lens", replace=True)

    # Without allowlist, iframe is denied while declarative works
    tabs_no_allow = cns_extensions.collect_dashboard_tabs(
        repo_root=repo,
        trust_policy={"allow_extensions": True, "allowed_extensions": []},
        viewer_scopes=["public"],
    )
    by_id = {t["id"]: t for t in tabs_no_allow}
    assert "mission" not in by_id
    assert by_id["custom-decl"]["allowed"] is True
    assert by_id["custom-decl"]["gate_verdict"] == "allow_declarative"
    assert by_id["custom-iframe-ok"]["iframe_allowed"] is False
    assert by_id["custom-iframe-ok"]["gate_verdict"] == "deny_unallowlisted"
    assert by_id["custom-inrepo"]["allowed"] is False
    assert by_id["custom-inrepo"]["gate_verdict"] == "deny_in_repo"

    # With allowlist + public viewer, strict iframe allowed; unsafe sandbox denied
    tabs_allow = cns_extensions.collect_dashboard_tabs(
        repo_root=repo,
        trust_policy={"allow_extensions": True, "allowed_extensions": ["demo-lens"]},
        viewer_scopes=["public"],
    )
    by_id = {t["id"]: t for t in tabs_allow}
    assert by_id["custom-iframe-bad"]["iframe_allowed"] is False
    assert by_id["custom-iframe-bad"]["gate_verdict"] == "deny_unsafe_sandbox"
    assert by_id["custom-iframe-ok"]["iframe_allowed"] is True
    assert by_id["custom-iframe-ok"]["sandbox"] == "allow-scripts"
    assert by_id["custom-iframe-ok"]["csp"] == EXPECTED_CSP
    assert by_id["custom-iframe-ok"]["read_only"] is True
    assert by_id["custom-iframe-ok"]["state_message_type"] == "cns.lens.state.v1"

    # Non-public viewer clamps iframe off by default
    tabs_priv = cns_extensions.collect_dashboard_tabs(
        repo_root=repo,
        trust_policy={"allow_extensions": True, "allowed_extensions": ["demo-lens"]},
        viewer_scopes=["public", "local_private"],
    )
    by_id_priv = {t["id"]: t for t in tabs_priv}
    assert by_id_priv["custom-iframe-ok"]["iframe_allowed"] is False
    assert by_id_priv["custom-iframe-ok"]["gate_verdict"] == "deny_scope_isolation"
    assert by_id_priv["custom-decl"]["allowed"] is True


def test_resolve_dashboard_plugin_asset_security_and_csp(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    ext_assets = tmp_path / "ext_assets"
    ext_assets.mkdir()
    (ext_assets / "index.html").write_text("<!doctype html><html><body>viz</body></html>", encoding="utf-8")
    (ext_assets / "evil.py").write_text("print('no')", encoding="utf-8")
    outside = tmp_path / "secret.html"
    outside.write_text("secret", encoding="utf-8")
    (ext_assets / "link.html").symlink_to(outside)

    plugin = _DummyLensPlugin(tabs=[], asset_dir=ext_assets)
    cns_extensions.register_extension(plugin, name="demo-lens", replace=True)
    policy = {"allow_extensions": True, "allowed_extensions": ["demo-lens"]}

    ok = cns_extensions.resolve_dashboard_plugin_asset(
        "/api/ext/demo-lens/asset/index.html",
        repo_root=repo,
        trust_policy=policy,
        viewer_scopes=["public"],
    )
    assert ok["ok"] is True
    assert ok["status"] == 200
    assert ok["csp"] == EXPECTED_CSP
    assert ok["sandbox"] == "allow-scripts"

    # Traversal rejected
    bad_trav = cns_extensions.resolve_dashboard_plugin_asset(
        "/api/ext/demo-lens/asset/../secret.html",
        repo_root=repo,
        trust_policy=policy,
        viewer_scopes=["public"],
    )
    assert bad_trav["ok"] is False
    assert bad_trav["status"] == 400

    # Symlink rejected
    bad_sym = cns_extensions.resolve_dashboard_plugin_asset(
        "/api/ext/demo-lens/asset/link.html",
        repo_root=repo,
        trust_policy=policy,
        viewer_scopes=["public"],
    )
    assert bad_sym["ok"] is False
    assert bad_sym["status"] == 403

    # Disallowed extension rejected
    bad_ext = cns_extensions.resolve_dashboard_plugin_asset(
        "/api/ext/demo-lens/asset/evil.py",
        repo_root=repo,
        trust_policy=policy,
        viewer_scopes=["public"],
    )
    assert bad_ext["ok"] is False
    assert bad_ext["status"] == 403

    # Unallowlisted rejected
    bad_unallow = cns_extensions.resolve_dashboard_plugin_asset(
        "/api/ext/demo-lens/asset/index.html",
        repo_root=repo,
        trust_policy={"allow_extensions": True, "allowed_extensions": []},
        viewer_scopes=["public"],
    )
    assert bad_unallow["ok"] is False
    assert bad_unallow["status"] == 403
    assert bad_unallow["error"] == "deny_unallowlisted"

    # Non-public viewer rejected by default
    bad_scope = cns_extensions.resolve_dashboard_plugin_asset(
        "/api/ext/demo-lens/asset/index.html",
        repo_root=repo,
        trust_policy=policy,
        viewer_scopes=["public", "local_private"],
    )
    assert bad_scope["ok"] is False
    assert bad_scope["status"] == 403
    assert bad_scope["error"] == "deny_scope_isolation"

    # In-repo asset directory always rejected
    in_repo_dir = repo / "plugins"
    in_repo_dir.mkdir()
    (in_repo_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    in_repo_plugin = _DummyLensPlugin(tabs=[], asset_dir=in_repo_dir)
    cns_extensions.register_extension(in_repo_plugin, name="inrepo-lens", replace=True)
    bad_inrepo = cns_extensions.resolve_dashboard_plugin_asset(
        "/api/ext/inrepo-lens/asset/index.html",
        repo_root=repo,
        trust_policy={"allow_extensions": True, "allowed_extensions": ["inrepo-lens"]},
        viewer_scopes=["public"],
    )
    assert bad_inrepo["ok"] is False
    assert bad_inrepo["status"] == 403
    assert bad_inrepo["error"] == "deny_in_repo"


def test_http_handler_plugin_asset_route_csp_in_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _init_repo(tmp_path / "repo")
    ext_assets = tmp_path / "ext_assets"
    ext_assets.mkdir()
    (ext_assets / "viz.html").write_text("<!doctype html><html><body>ok-viz</body></html>", encoding="utf-8")
    plugin = _DummyLensPlugin(tabs=[], asset_dir=ext_assets)
    cns_extensions.register_extension(plugin, name="demo-lens", replace=True)

    # Patch load_trust_policy to allow demo-lens cleanly without mutating user ~/.cns
    import cns_trust

    monkeypatch.setattr(
        cns_trust,
        "load_local_trust_policy",
        lambda *_a, **_kw: {"allow_extensions": True, "allowed_extensions": ["demo-lens"]},
    )

    # Invoke handler directly in-process via create_live_server (port=0, no loopback connect)
    import epic

    server = cns_site.create_live_server(
        repo,
        port=0,
        writable=False,
        cache_ttl_seconds=60.0,
        epic_mod=epic,
    )
    try:
        handler_cls = server.RequestHandlerClass  # type: ignore[attr-defined]
        primary_ctx = server.cns_repo_registry[next(iter(server.cns_repo_registry))]  # type: ignore[attr-defined]
        h = handler_cls.__new__(handler_cls)
        h.server = server
        h.path = "/api/ext/demo-lens/asset/viz.html?scopes=public"
        h.request_version = "HTTP/1.1"
        h.command = "GET"
        h.headers = {}
        h.wfile = io.BytesIO()
        sent: dict[str, Any] = {"status": 0, "headers": {}}
        h.send_response = lambda code, message=None: sent.__setitem__("status", code)
        h.send_header = lambda k, v: sent["headers"].__setitem__(k, v)
        h.end_headers = lambda: None

        ok_dispatch = h._try_dispatch_extension_route(
            primary_ctx,
            "GET",
            "/api/ext/demo-lens/asset/viz.html",
            qs={"scopes": ["public"]},
            head_only=False,
        )
        assert ok_dispatch is True
        assert sent["status"] == 200
        assert sent["headers"]["Content-Security-Policy"] == EXPECTED_CSP
        assert sent["headers"]["Referrer-Policy"] == "no-referrer"
        assert sent["headers"]["X-Content-Type-Options"] == "nosniff"
        assert sent["headers"]["X-Frame-Options"] == "SAMEORIGIN"
        assert sent["headers"]["Cache-Control"] == "no-store"
        assert b"ok-viz" in h.wfile.getvalue()

        # Non-public viewer clamped to 403 deny_scope_isolation
        h2 = handler_cls.__new__(handler_cls)
        h2.server = server
        h2.path = "/api/ext/demo-lens/asset/viz.html?scopes=public,local_private"
        h2.request_version = "HTTP/1.1"
        h2.command = "GET"
        h2.headers = {}
        h2.wfile = io.BytesIO()
        sent2: dict[str, Any] = {"status": 0, "headers": {}}
        h2.send_response = lambda code, message=None: sent2.__setitem__("status", code)
        h2.send_header = lambda k, v: sent2["headers"].__setitem__(k, v)
        h2.end_headers = lambda: None
        ok_priv = h2._try_dispatch_extension_route(
            primary_ctx,
            "GET",
            "/api/ext/demo-lens/asset/viz.html",
            qs={"scopes": ["public", "local_private"]},
            head_only=False,
        )
        assert ok_priv is True
        assert sent2["status"] == 403
        assert b"deny_scope_isolation" in h2.wfile.getvalue()
    finally:
        server.server_close()


def test_cns_lens_widget_zero_dom_sinks_and_8_primitives() -> None:
    assert WIDGET_PATH.is_file()
    js = WIDGET_PATH.read_text(encoding="utf-8")
    # Zero DOM HTML injection sinks
    assert not re.search(r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write(?:ln)?)\b", js)
    assert not re.search(r"</script\b", js, re.IGNORECASE)
    # Zero inline event handler strings
    assert not re.search(r"\bon(?:click|load|error|mouseover)\s*=", js, re.IGNORECASE)

    # All 8 Tier-1 primitives present
    for prim in (
        "kpi_strip",
        "frontier_sparkline",
        "depth_histogram",
        "solution_tree",
        "trajectory_plot",
        "epistemic_feed",
        "gap_ledger",
        "key_value_table",
    ):
        assert f'"{prim}"' in js

    # Dashboard HTML/JS/CSS wiring checks
    idx_html = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    app_js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    assert 'id="tab-mission"' in idx_html
    assert 'id="panel-mission"' in idx_html
    assert "data-i18n=\"tabs.mission\" hidden" in idx_html
    assert "window.CnsMissionLenses = CnsMissionLenses;" in app_js
    assert 'iframe.setAttribute("sandbox", "allow-scripts")' in app_js
    assert 'iframe.setAttribute("referrerpolicy", "no-referrer")' in app_js
    assert "allow-same-origin" not in app_js.split("function _renderExtensionTabContent", 1)[1].split("function _renderBuiltinLensDeclarative", 1)[0]
    assert 'type: "cns.lens.state.v1"' in app_js
    assert "cns-lens-widget.js" in cns_site._STATIC_ASSET_ALLOWLIST

    # Node runtime verification of widget API & safeUrl
    node_bin = shutil.which("node")
    if node_bin:
        script = (
            f"const w = require({json.dumps(str(WIDGET_PATH))});"
            "if (w.PRIMITIVE_TYPES.length !== 8) throw new Error('expected 8 primitives');"
            "if (w.safeUrl('javascript:alert(1)') !== '') throw new Error('js url allowed');"
            "if (w.safeUrl('data:text/html,x') !== '') throw new Error('data url allowed');"
            "if (w.safeUrl('file:///etc/passwd') !== '') throw new Error('file url allowed');"
            "if (w.safeUrl('/api/lens/lean-proof') !== '/api/lens/lean-proof') throw new Error('rel url blocked');"
            "if (w.safeUrl('https://hub.swarmcns.ai/s/demo') !== 'https://hub.swarmcns.ai/s/demo') throw new Error('https blocked');"
            "if (w.formatEpistemicStamp('kernel').glyph !== '\\u26D3') throw new Error('kernel glyph');"
            "if (w.formatEpistemicStamp('roundtrip').glyph !== '\\u2713') throw new Error('roundtrip glyph');"
            "if (w.formatEpistemicStamp('agreement').glyph !== '\\u2248') throw new Error('agreement glyph');"
            "if (w.formatEpistemicStamp('claim').glyph !== 'claim') throw new Error('claim glyph');"
            "console.log('OK');"
        )
        res = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=True)
        assert res.stdout.strip() == "OK"
