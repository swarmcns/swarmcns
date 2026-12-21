"""Regression tests for Cloud Agents Dashboard UI & HTTP API (EPIC_059_CLD S2-01, v2.7.0).

Covers:
1. ``RUNTIME`` exposure of ``cloud_brief_api``, ``cloud_status_api``, and
   ``cloud_token_revoke_api`` across live-writable, live-readonly, and static modes.
2. ``GET /api/card/cloud-brief``:
   - 200 on public card with PRIV-06-safe prompt, ``Vary`` and ``Cache-Control: no-store``.
   - Unconditional 403 ``cloud_brief_private_card_blocked`` on ``local_private`` cards
     even on a local owner tab (``exclude_private=False``).
   - 400 on missing/invalid selectors.
3. ``GET /api/cloud/status``:
   - Metadata-only ``cloud_worker`` token rows (ZERO plaintext token or ``token_sha256``),
     excludes non-``cloud_worker`` profiles, includes adapters, Mode A/B readiness,
     ``doc24`` summary, and copyable CLI mint command.
   - ``Vary: Authorization, X-CNS-Scopes`` and ``Cache-Control: no-store``.
4. ``POST /api/cloud/tokens/revoke``:
   - Enforces Host check, CSRF check, and ``writable`` check (read-only returns 405).
   - Refuses non-``cloud_worker`` token revocation (403).
   - Revokes by ``label`` and by ``fingerprint``; persists revocation in token store.
   - Confirms NO browser token minting endpoint exists (D-20261220-06).
5. 14-locale i18n parity, sorted keys, placeholders, ``zh`` vs ``zh-TW`` divergence,
   BiDi Trojan hygiene, RTL-safe ``setPrivacyLtrAttrs`` / ``dir="ltr"`` CSS rules,
   ``if (force) docCache.clear();`` invariant, and Node VM DOM assertions for both
   Card Inspector "Copy Cloud Agent Prompt" button and Settings -> Cloud Agents panel.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.client import HTTPResponse
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
ASSETS_DIR = FRAMEWORK / "site_assets"
I18N_DIR = ASSETS_DIR / "i18n"

if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_cloud  # noqa: E402
import cns_mcp_http  # noqa: E402
import cns_site  # noqa: E402
import epic  # noqa: E402

EXPECTED_LOCALES = (
    "en",
    "es",
    "fr",
    "de",
    "pt",
    "ja",
    "zh",
    "zh-TW",
    "ar",
    "ko",
    "hi",
    "it",
    "nl",
    "he",
)

NEW_CLOUD_I18N_KEYS = (
    "inspector.cloud_brief_copied",
    "inspector.cloud_brief_copy_aria",
    "inspector.cloud_brief_copy_btn",
    "inspector.cloud_brief_copy_failed",
    "inspector.cloud_brief_copy_success",
    "inspector.cloud_brief_loading",
    "inspector.cloud_brief_private_tooltip",
    "settings.cloud_active_count",
    "settings.cloud_adapters_heading",
    "settings.cloud_adapters_none",
    "settings.cloud_cli_copied_toast",
    "settings.cloud_cli_copy_btn",
    "settings.cloud_cli_mint_label",
    "settings.cloud_doc24_clean",
    "settings.cloud_doc24_issues",
    "settings.cloud_doc24_label",
    "settings.cloud_doc24_unavailable",
    "settings.cloud_live_required",
    "settings.cloud_load_failed",
    "settings.cloud_mode_a_label",
    "settings.cloud_mode_b_label",
    "settings.cloud_mode_not_ready",
    "settings.cloud_mode_ready",
    "settings.cloud_readonly_hint",
    "settings.cloud_revoke_btn",
    "settings.cloud_revoke_failed",
    "settings.cloud_revoke_success",
    "settings.cloud_status_active",
    "settings.cloud_status_expired",
    "settings.cloud_status_revoked",
    "settings.cloud_subtitle",
    "settings.cloud_title",
    "settings.cloud_tokens_action",
    "settings.cloud_tokens_binding",
    "settings.cloud_tokens_empty",
    "settings.cloud_tokens_expires",
    "settings.cloud_tokens_fingerprint",
    "settings.cloud_tokens_heading",
    "settings.cloud_tokens_label",
    "settings.cloud_tokens_scopes",
    "settings.cloud_tokens_status",
    "settings.cloud_tokens_unbound",
)

PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")
BIDI_TROJAN_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")


class _FakeSock:
    """In-process socket wrapper for driving BaseHTTPRequestHandler with zero port bind."""

    def __init__(self, raw_request: bytes) -> None:
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, *args: Any, **kwargs: Any) -> io.BytesIO:
        if "r" in mode:
            return self._rfile
        return self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def settimeout(self, _timeout: float | None) -> None:
        pass

    def close(self) -> None:
        pass

    @property
    def raw_response(self) -> bytes:
        return self._wfile.getvalue()


def _dispatch_http(
    server: Any,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    host: str | None = None,
) -> tuple[int, dict[str, str], dict[str, Any], str]:
    eff_host = host if host is not None else f"127.0.0.1:{server.server_port}"
    hdrs: dict[str, str] = {"Host": eff_host}
    if headers:
        hdrs.update(headers)
    raw_body = b""
    if body is not None:
        raw_body = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
        hdrs.setdefault("Content-Length", str(len(raw_body)))
    lines = [f"{method} {path} HTTP/1.1"]
    for k, v in hdrs.items():
        lines.append(f"{k}: {v}")
    raw_req = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + raw_body
    sock = _FakeSock(raw_req)
    server.RequestHandlerClass(sock, ("127.0.0.1", 55555), server)
    resp = HTTPResponse(sock)  # type: ignore[arg-type]
    # Rewind raw response bytes for HTTPResponse.
    resp_sock = _FakeSock(sock.raw_response)
    resp = HTTPResponse(resp_sock)  # type: ignore[arg-type]
    resp.begin()
    text = resp.read().decode("utf-8", errors="replace")
    resp_headers = {k.lower(): v for k, v in resp.getheaders()}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = {"raw": text}
    return resp.status, resp_headers, parsed, text


def _init_cloud_test_repo(repo: Path) -> Path:
    """Create a minimal repo with one public epic/card and one local_private card."""
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    pub_epic = repo / "specs" / "EPIC_010_PUB"
    (pub_epic / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (pub_epic / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_010_PUB\ntitle: Public Test Epic\nvisibility: public\n---\n",
        encoding="utf-8",
    )
    (pub_epic / "_cns" / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        "title: Public Cloud Task\n"
        "kind: task\n"
        "stage: S1\n"
        "status: todo\n"
        "visibility: public\n"
        "owns_paths: [\"src/hello.py\"]\n"
        "---\n\n"
        "## Scope\n\nImplement public helper.\n\n"
        "## Acceptance\n\nUnit tests pass.\n",
        encoding="utf-8",
    )
    (pub_epic / "_cns" / "work" / "S1-PRIV.md").write_text(
        "---\n"
        "id: S1-PRIV\n"
        "title: Secret Local Private Task\n"
        "kind: task\n"
        "stage: S1\n"
        "status: todo\n"
        "visibility: local_private\n"
        "private: true\n"
        "owns_paths: [\"internal/secret.py\"]\n"
        "---\n\n"
        "## Scope\n\nTop-secret internal work.\n",
        encoding="utf-8",
    )
    # Also create a private stream card under .cns-local/streams/
    priv_epic = repo / ".cns-local" / "streams" / "PRIV" / "EPIC_099_SEC"
    (priv_epic / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (priv_epic / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_099_SEC\ntitle: Private Stream Epic\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    (priv_epic / "_cns" / "work" / "S1-99.md").write_text(
        "---\nid: S1-99\ntitle: Private Stream Card\nstatus: todo\nvisibility: local_private\n---\n\n## Scope\nPrivate only.\n",
        encoding="utf-8",
    )
    cns_cloud.init_cloud_adapters(repo, providers=["claude", "codex"], mode="auto")
    return repo


def _extract_runtime_json(html: str) -> dict[str, Any]:
    m = re.search(r"window\.__EOS_RUNTIME__\s*=\s*(\{.*?\});", html, re.DOTALL)
    assert m is not None, "Missing window.__EOS_RUNTIME__ in rendered HTML"
    return json.loads(m.group(1))


def test_runtime_config_exposes_cloud_endpoints_by_mode(tmp_path: Path) -> None:
    repo = _init_cloud_test_repo(tmp_path / "repo")
    snap = {"repo": "test", "epics": [], "cards": [], "meta": {"repo_root": str(repo)}}

    html_write = cns_site.render_site_html(
        snap, live_api_url="/api/snapshot.json", writable=True, csrf_token="tok"
    )
    rt_write = _extract_runtime_json(html_write)
    assert rt_write["cloud_brief_api"] == "/api/card/cloud-brief"
    assert rt_write["cloud_status_api"] == "/api/cloud/status"
    assert rt_write["cloud_token_revoke_api"] == "/api/cloud/tokens/revoke"

    html_multi = cns_site.render_site_html(
        snap, live_api_url="/api/repos/demo/snapshot.json", api_base="/api/repos/demo", writable=True, csrf_token="tok"
    )
    rt_multi = _extract_runtime_json(html_multi)
    assert rt_multi["cloud_brief_api"] == "/api/repos/demo/card/cloud-brief"
    assert rt_multi["cloud_status_api"] == "/api/repos/demo/cloud/status"
    assert rt_multi["cloud_token_revoke_api"] == "/api/repos/demo/cloud/tokens/revoke"

    html_ro = cns_site.render_site_html(
        snap, live_api_url="/api/snapshot.json", writable=False, csrf_token="tok"
    )
    rt_ro = _extract_runtime_json(html_ro)
    assert rt_ro["cloud_brief_api"] == "/api/card/cloud-brief"
    assert rt_ro["cloud_status_api"] == "/api/cloud/status"
    assert rt_ro["cloud_token_revoke_api"] is None

    html_static = cns_site.render_site_html(snap, live_api_url=None, writable=False)
    rt_static = _extract_runtime_json(html_static)
    assert rt_static["cloud_brief_api"] is None
    assert rt_static["cloud_status_api"] is None
    assert rt_static["cloud_token_revoke_api"] is None


def test_cloud_brief_endpoint_public_200_and_private_unconditional_403(tmp_path: Path) -> None:
    repo = _init_cloud_test_repo(tmp_path / "repo")
    # Local owner server with exclude_private=False!
    srv = cns_site.create_live_server(
        repo, host="127.0.0.1", port=0, writable=True, exclude_private=False, epic_mod=epic
    )
    try:
        # 1. Public card returns 200 with PRIV-06-clean prompt + Vary + Cache-Control: no-store
        st, hdrs, data, _ = _dispatch_http(
            srv, "GET", "/api/card/cloud-brief?epic=EPIC_010_PUB&card=S1-01&provider=claude"
        )
        assert st == 200, data
        assert data["ok"] is True
        assert data["gate_decision"] == "allow_cloud_dispatch"
        assert "Public Cloud Task" in data["prompt"]
        assert data["priv06_clean"] is True
        assert hdrs.get("cache-control") == "no-store"
        vary = hdrs.get("vary", "")
        assert "Authorization" in vary and "X-CNS-Scopes" in vary

        # 2. Private card in public epic returns unconditional 403 even on owner tab (exclude_private=False)
        st_p, hdrs_p, data_p, raw_p = _dispatch_http(
            srv, "GET", "/api/card/cloud-brief?epic=EPIC_010_PUB&card=S1-PRIV"
        )
        assert st_p == 403, data_p
        assert data_p["error"] == "cloud_brief_private_card_blocked"
        assert "Top-secret internal work" not in raw_p
        assert hdrs_p.get("cache-control") == "no-store"
        assert "Authorization" in hdrs_p.get("vary", "")

        # 3. Private stream card returns unconditional 403 even on owner tab
        st_s, hdrs_s, data_s, raw_s = _dispatch_http(
            srv, "GET", "/api/card/cloud-brief?epic=EPIC_099_SEC&card=S1-99"
        )
        assert st_s == 403, data_s
        assert data_s["error"] == "cloud_brief_private_card_blocked"
        assert "Private only" not in raw_s
        assert hdrs_s.get("cache-control") == "no-store"
        assert "Authorization" in hdrs_s.get("vary", "")

        # 4. Missing/invalid selectors return 400 with Vary
        st_m, hdrs_m, data_m, _ = _dispatch_http(srv, "GET", "/api/card/cloud-brief?epic=EPIC_010_PUB")
        assert st_m == 400
        assert data_m["error"] == "missing_card_selector"
        assert "Authorization" in hdrs_m.get("vary", "")
    finally:
        srv.server_close()


def test_cloud_status_metadata_only_zero_secret_or_sha_leakage(tmp_path: Path) -> None:
    repo = _init_cloud_test_repo(tmp_path / "repo")
    minted_cw = cns_mcp_http.ensure_mcp_http_token(
        repo,
        label="cw-alpha",
        profile="cloud_worker",
        allowed_scopes=["public"],
        ttl_seconds=3600,
        bind_epic="EPIC_010_PUB",
        bind_card="S1-01",
    )
    minted_core = cns_mcp_http.ensure_mcp_http_token(
        repo,
        label="local-core",
        profile="core",
    )
    raw_cw_token = minted_cw["token"]
    raw_cw_sha = hashlib.sha256(raw_cw_token.encode("utf-8")).hexdigest()
    raw_core_token = minted_core["token"]

    srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=True, epic_mod=epic)
    try:
        st, hdrs, data, raw_text = _dispatch_http(srv, "GET", "/api/cloud/status")
        assert st == 200, data
        assert hdrs.get("cache-control") == "no-store"
        vary = hdrs.get("vary", "")
        assert "Authorization" in vary and "X-CNS-Scopes" in vary

        assert data["ok"] is True
        assert data["mode_a_ready"] is True
        assert data["mode_b_ready"] is True
        assert "claude" in data["configured_providers"]
        assert "codex" in data["configured_providers"]
        assert data["doc24"]["available"] is True
        assert data["doc24"]["status"] == "clean"
        assert data["doc24"]["paths_checked"] == 18
        assert isinstance(data["doc24"]["findings"], list)
        assert "cns mcp token create --profile cloud_worker" in data["mint_command_template"]

        # Only cloud_worker tokens returned
        assert [t["label"] for t in data["tokens"]] == ["cw-alpha"]
        row = data["tokens"][0]
        assert row["fingerprint"] == raw_cw_sha[:12]
        assert row["bind_epic"] == "EPIC_010_PUB"
        assert row["bind_card"] == "S1-01"
        assert row["revoked"] is False

        # ZERO plaintext token or SHA-256 hash anywhere in JSON payload
        assert "token" not in row
        assert "token_sha256" not in row
        assert "raw_token" not in row
        assert raw_cw_token not in raw_text
        assert raw_cw_sha not in raw_text
        assert raw_core_token not in raw_text
        assert "cns_mcp_" not in raw_text
    finally:
        srv.server_close()


def test_cloud_token_revoke_enforces_host_csrf_writable_and_revokes(tmp_path: Path) -> None:
    repo = _init_cloud_test_repo(tmp_path / "repo")
    t1 = cns_mcp_http.ensure_mcp_http_token(
        repo, label="cw-one", profile="cloud_worker", allowed_scopes=["public"], ttl_seconds=3600
    )
    t2 = cns_mcp_http.ensure_mcp_http_token(
        repo, label="cw-two", profile="cloud_worker", allowed_scopes=["public"], ttl_seconds=3600
    )
    cns_mcp_http.ensure_mcp_http_token(repo, label="core-keep", profile="core")
    fp2 = hashlib.sha256(t2["token"].encode("utf-8")).hexdigest()[:12]

    # Read-only server must reject POST /api/cloud/tokens/revoke with 405
    srv_ro = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=False, epic_mod=epic)
    try:
        st_ro, _, data_ro, _ = _dispatch_http(
            srv_ro,
            "POST",
            "/api/cloud/tokens/revoke",
            headers={"X-SwarmCNS-CSRF": srv_ro.cns_csrf_token},
            body={"label": "cw-one"},
        )
        assert st_ro == 405, data_ro
    finally:
        srv_ro.server_close()

    srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=True, epic_mod=epic)
    try:
        # 1. Invalid Host header -> 403
        st_host, _, _, _ = _dispatch_http(
            srv,
            "POST",
            "/api/cloud/tokens/revoke",
            host="evil.example.com:9999",
            headers={"X-SwarmCNS-CSRF": srv.cns_csrf_token},
            body={"label": "cw-one"},
        )
        assert st_host == 403

        # 2. Missing/invalid CSRF -> 403
        st_csrf, _, _, _ = _dispatch_http(
            srv,
            "POST",
            "/api/cloud/tokens/revoke",
            headers={"X-SwarmCNS-CSRF": "wrong-token"},
            body={"label": "cw-one"},
        )
        assert st_csrf == 403

        # 3. Refuse non-cloud_worker token revocation -> 403
        st_core, _, data_core, _ = _dispatch_http(
            srv,
            "POST",
            "/api/cloud/tokens/revoke",
            headers={"X-SwarmCNS-CSRF": srv.cns_csrf_token},
            body={"label": "core-keep"},
        )
        assert st_core == 403, data_core
        assert data_core["error"] == "not_cloud_worker_token"

        # 4. Revoke by label -> 200
        st_ok1, _, data_ok1, raw_ok1 = _dispatch_http(
            srv,
            "POST",
            "/api/cloud/tokens/revoke",
            headers={"X-SwarmCNS-CSRF": srv.cns_csrf_token},
            body={"label": "cw-one"},
        )
        assert st_ok1 == 200, data_ok1
        assert data_ok1["revoked"] is True
        assert data_ok1["label"] == "cw-one"
        assert t1["token"] not in raw_ok1
        assert "token_sha256" not in raw_ok1

        # 5. Revoke by fingerprint -> 200
        st_ok2, _, data_ok2, _ = _dispatch_http(
            srv,
            "POST",
            "/api/cloud/tokens/revoke",
            headers={"X-SwarmCNS-CSRF": srv.cns_csrf_token},
            body={"fingerprint": fp2},
        )
        assert st_ok2 == 200, data_ok2
        assert data_ok2["revoked"] is True
        assert data_ok2["label"] == "cw-two"

        # Verify persisted revocations (and core-keep untouched)
        listed = {r["label"]: r for r in cns_mcp_http.list_mcp_http_tokens(repo)["tokens"]}
        assert listed["cw-one"]["revoked"] is True
        assert listed["cw-two"]["revoked"] is True
        assert listed["core-keep"]["revoked"] is False

        # 6. Verify NO browser token mint endpoint exists (D-20261220-06)
        for bad_path in ("/api/cloud/tokens/create", "/api/cloud/tokens/mint"):
            st_mint, _, _, _ = _dispatch_http(
                srv,
                "POST",
                bad_path,
                headers={"X-SwarmCNS-CSRF": srv.cns_csrf_token},
                body={"profile": "cloud_worker"},
            )
            assert st_mint in (404, 405), f"Unexpected {st_mint} on forbidden mint endpoint {bad_path}"

        # 7. R2-2: live HTTP GET /api/cloud/status?scopes=public & ?scopes= and POST revoke enforce ViewerContext
        cns_mcp_http.ensure_mcp_http_token(
            repo,
            label="cw-pub-vis",
            profile="cloud_worker",
            allowed_scopes=("public",),
            bind_epic="EPIC_001_CLD",
            bind_card="S1-01",
        )
        cns_mcp_http.ensure_mcp_http_token(
            repo,
            label="cw-rpriv-vis",
            profile="cloud_worker",
            allowed_scopes=("public", "repo_private"),
            bind_epic="EPIC_001_CLD",
            bind_card="S1-01",
        )
        st_pub, _, data_pub, _ = _dispatch_http(srv, "GET", "/api/cloud/status?scopes=public")
        assert st_pub == 200, data_pub
        pub_labels = {r["label"] for r in data_pub["tokens"]}
        assert "cw-pub-vis" in pub_labels
        assert "cw-rpriv-vis" not in pub_labels

        st_empty, _, data_empty, _ = _dispatch_http(srv, "GET", "/api/cloud/status?scopes=")
        assert st_empty == 200, data_empty
        assert data_empty["tokens"] == []

        st_rev_pub, _, data_rev_pub, _ = _dispatch_http(
            srv,
            "POST",
            "/api/cloud/tokens/revoke?scopes=public",
            headers={"X-SwarmCNS-CSRF": srv.cns_csrf_token},
            body={"label": "cw-pub-vis"},
        )
        assert st_rev_pub == 200, data_rev_pub
        rev_labels = {r["label"] for r in data_rev_pub["tokens"]}
        assert "cw-rpriv-vis" not in rev_labels
        assert cns_site._token_row_visible_to_viewer({"allowed_scopes": ["public"]}, True) is False

        # Label-branch ViewerContext symmetry: ?scopes=public cannot revoke repo_private token by label
        st_rev_priv_lbl, _, data_rev_priv_lbl, _ = _dispatch_http(
            srv,
            "POST",
            "/api/cloud/tokens/revoke?scopes=public",
            headers={"X-SwarmCNS-CSRF": srv.cns_csrf_token},
            body={"label": "cw-rpriv-vis"},
        )
        assert st_rev_priv_lbl == 404, data_rev_priv_lbl
        assert data_rev_priv_lbl["error"] == "token_not_found"

        # Soft ?if_none_match=<etag> polling on /api/chains/status and /api/followons returns 200 unchanged
        for poll_ep in ("/api/chains/status", "/api/followons"):
            st_p1, hdrs_p1, _, _ = _dispatch_http(srv, "GET", poll_ep)
            assert st_p1 == 200
            etag_p1 = hdrs_p1.get("etag") or hdrs_p1.get("ETag") or ""
            assert etag_p1
            st_p2, _, data_p2, _ = _dispatch_http(
                srv, "GET", f"{poll_ep}?if_none_match={urllib.parse.quote(etag_p1, safe='')}"
            )
            assert st_p2 == 200 and data_p2.get("unchanged") is True
    finally:
        srv.server_close()


def test_cloud_ui_i18n_14_locales_parity_and_rtl_divergence() -> None:
    locales_meta = json.loads((I18N_DIR / "locales.json").read_text(encoding="utf-8"))
    assert tuple(item["code"] for item in locales_meta) == EXPECTED_LOCALES

    en_cat = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    assert list(en_cat.keys()) == sorted(en_cat.keys())
    for key in NEW_CLOUD_I18N_KEYS:
        assert key in en_cat and en_cat[key].strip(), f"Missing {key} in en.json"

    for code in EXPECTED_LOCALES:
        raw = (I18N_DIR / f"{code}.json").read_text(encoding="utf-8")
        assert not BIDI_TROJAN_RE.search(raw), f"BiDi Trojan char found in {code}.json"
        cat = json.loads(raw)
        assert list(cat.keys()) == sorted(cat.keys()), f"{code}.json keys are not sorted"
        for key in NEW_CLOUD_I18N_KEYS:
            assert key in cat and isinstance(cat[key], str) and cat[key].strip(), f"Bad {key} in {code}.json"
            assert sorted(PLACEHOLDER_RE.findall(cat[key])) == sorted(
                PLACEHOLDER_RE.findall(en_cat[key])
            ), f"Placeholder mismatch in {code}.json[{key!r}]"
            # Allow exact linguistic cognates (e.g., French "Action", German/Dutch/Portuguese "Status").
            if code != "en" and (code, key) not in {
                ("fr", "settings.cloud_tokens_action"),
                ("de", "settings.cloud_tokens_status"),
                ("nl", "settings.cloud_tokens_label"),
                ("nl", "settings.cloud_tokens_status"),
                ("pt", "settings.cloud_tokens_status"),
            }:
                assert cat[key] != en_cat[key], f"Untranslated {code}.json[{key!r}]"

    # Genuine native zh vs zh-TW divergence
    zh = json.loads((I18N_DIR / "zh.json").read_text(encoding="utf-8"))
    zhtw = json.loads((I18N_DIR / "zh-TW.json").read_text(encoding="utf-8"))
    diffs = sum(1 for k in NEW_CLOUD_I18N_KEYS if zh[k] != zhtw[k])
    assert diffs >= 35, f"Expected strong zh vs zh-TW divergence, got {diffs}/{len(NEW_CLOUD_I18N_KEYS)}"


def test_cloud_ui_static_wiring_invariants_and_rtl_css() -> None:
    js_text = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
    css_text = (ASSETS_DIR / "styles.css").read_text(encoding="utf-8")

    # Critical invariant preserved verbatim
    assert "if (force) docCache.clear();" in js_text

    for tok in (
        "inspCopyCloudPromptBtn",
        "inspector.cloud_brief_private_tooltip",
        "inspector.cloud_brief_copy_btn",
        "audit.live_server_required",
        "RUNTIME.cloud_brief_api",
        "RUNTIME.cloud_status_api",
        "RUNTIME.cloud_token_revoke_api",
        "settingsCloudAgentsMount",
        "renderCloudAgentsSettingsSection",
        "fetchCloudStatus",
        "revokeCloudTokenRequest",
        "$CNS_MCP_TOKEN",
        "setPrivacyLtrAttrs",
    ):
        assert tok in js_text, f"Missing {tok} in app.js"

    # Ensure no plaintext token_sha256 rendering anywhere in Cloud Agents panel code
    start = js_text.index("function renderCloudAgentsSettingsSection")
    end = js_text.index("function renderShippedGcSettingsSection", start)
    panel_src = js_text[start:end]
    assert "token_sha256" not in panel_src or "ZERO plaintext token or token_sha256" in panel_src
    assert "row.token_sha256" not in panel_src
    assert "row.token)" not in panel_src
    assert "row.token " not in panel_src
    assert "setPrivacyLtrAttrs" in panel_src

    # CSS RTL rules
    assert ".cloud-agents-card" in css_text
    assert '[dir="rtl"] .cloud-agents-card' in css_text
    assert "direction: ltr;" in css_text
    assert "unicode-bidi: isolate;" in css_text


def test_cloud_ui_node_vm_inspector_button_and_settings_panel() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed")

    node_script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const js = fs.readFileSync("framework/site_assets/app.js", "utf8");
const en = JSON.parse(fs.readFileSync("framework/site_assets/i18n/en.json", "utf8"));
const ar = JSON.parse(fs.readFileSync("framework/site_assets/i18n/ar.json", "utf8"));

// Minimal DOM mock supporting element creation, attrs, dataset, and textContent.
function makeEl(tag, cls, text) {
  const attrs = {};
  const listeners = {};
  return {
    tagName: String(tag || "div").toUpperCase(),
    className: cls || "",
    textContent: text != null ? String(text) : "",
    id: "",
    type: "",
    title: "",
    disabled: false,
    hidden: false,
    dataset: {},
    children: [],
    appendChild(c) { this.children.push(c); return c; },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k]; },
    addEventListener(ev, fn) { listeners[ev] = fn; },
    listeners,
    attrs,
  };
}

function findAll(node, pred, out = []) {
  if (!node) return out;
  if (pred(node)) out.push(node);
  for (const ch of node.children || []) findAll(ch, pred, out);
  return out;
}

// Verify renderCloudAgentsSettingsSection emits dir="ltr" on CLI command, $CNS_MCP_TOKEN,
// fingerprints, and bindings, never shows raw secrets, and disables Revoke when read-only.
const fnStart = js.indexOf("function renderCloudAgentsSettingsSection");
const fnEnd = js.indexOf("function renderShippedGcSettingsSection", fnStart);
assert(fnStart > 0 && fnEnd > fnStart, "renderCloudAgentsSettingsSection slice missing");
const fnSrc = js.slice(fnStart, fnEnd);

for (const [localeName, cat] of [["en", en], ["ar", ar]]) {
  for (const writable of [true, false]) {
    const state = {
      cloudStatusData: {
        ok: true,
        mode_a_ready: true,
        mode_b_ready: true,
        configured_providers: ["claude", "codex"],
        providers: { claude: { rule_path: "CLAUDE.md" }, codex: { rule_path: "AGENTS.md" } },
        doc24: { available: true, status: "clean", flagged_files: 0, files_scanned: 2, paths_checked: 18 },
        mint_command_template: "cns mcp token create --profile cloud_worker --ttl 4h --scopes public --bind-epic <EPIC> --bind-card <CARD>",
        tokens: [
          {
            label: "cw-test",
            profile: "cloud_worker",
            fingerprint: "abc123def456",
            allowed_scopes: ["public"],
            bind_epic: "EPIC_010_PUB",
            bind_card: "S1-01",
            expires_at: "2026-12-22T00:00:00Z",
            revoked: false,
            expired: false,
            token: "cns_mcp_MUST_NEVER_RENDER_RAW",
            token_sha256: "deadbeef".repeat(8),
          },
        ],
      },
      cloudStatusError: "",
      cloudStatusRevokingLabel: "",
    };
    const sandbox = {
      _HAS_DOCUMENT: true,
      RUNTIME: {
        cloud_status_api: "/api/cloud/status",
        cloud_token_revoke_api: writable ? "/api/cloud/tokens/revoke" : null,
        writable,
        untrusted_forced_readonly: false,
      },
      state,
      clearDomNode: (el) => { el.children = []; },
      makePrivacyEl: (tag, cls, text) => makeEl(tag, cls, text),
      setPrivacyLtrAttrs: (el) => { el.setAttribute("dir", "ltr"); el.setAttribute("translate", "no"); return el; },
      t: (k, params) => {
        let s = cat[k] || en[k] || k;
        if (params) {
          for (const [pk, pv] of Object.entries(params)) s = s.replace(`{${pk}}`, String(pv));
        }
        return s;
      },
      formatLocalizedNumber: (n) => String(n),
      showToast: () => {},
      revokeCloudTokenRequest: () => {},
      navigator: { clipboard: { writeText: async () => {} } },
    };
    vm.runInNewContext(fnSrc + "\nrenderCloudAgentsSettingsSection(host);", Object.assign(sandbox, { host: makeEl("div") }));
    const root = sandbox.host;
    const allNodes = findAll(root, () => true);
    const allText = allNodes.map((n) => n.textContent || "").join(" ");

    assert(!allText.includes("cns_mcp_MUST_NEVER_RENDER_RAW"), "Raw token leaked to DOM!");
    assert(!allText.includes("deadbeefdeadbeef"), "token_sha256 leaked to DOM!");

    const cmdNode = allNodes.find((n) => n.id === "cloudMintCliCmd");
    assert(cmdNode && cmdNode.getAttribute("dir") === "ltr", `Missing dir=ltr on mint command (${localeName})`);

    const envNode = allNodes.find((n) => n.textContent === "$CNS_MCP_TOKEN");
    assert(envNode && envNode.getAttribute("dir") === "ltr", `Missing dir=ltr on $CNS_MCP_TOKEN (${localeName})`);

    const fpNode = allNodes.find((n) => n.textContent === "abc123def456");
    assert(fpNode && fpNode.getAttribute("dir") === "ltr", `Missing dir=ltr on fingerprint (${localeName})`);

    const revBtn = allNodes.find((n) => n.dataset && n.dataset.cloudRevokeLabel === "cw-test");
    assert(revBtn, "Revoke button missing");
    assert.strictEqual(Boolean(revBtn.disabled), !writable, `Revoke button disabled mismatch for writable=${writable}`);
  }
}

console.log("CLOUD UI NODE VM OK");
"""
    proc = subprocess.run(
        [node_bin, "-"],
        input=node_script,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Node exited {proc.returncode}:\n{proc.stdout}\n{proc.stderr}"
    assert "CLOUD UI NODE VM OK" in proc.stdout
