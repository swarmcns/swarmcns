"""Targeted regression tests for all 12 Plane-2 Cross-Seam remediation findings."""

from __future__ import annotations

import http.client
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_rules_lint  # noqa: E402
import cns_selforg  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_tree_index  # noqa: E402
import cns_trust  # noqa: E402
import epic as epic_mod  # noqa: E402


def _make_epic(
    repo: Path,
    rel: str,
    epic_id: str,
    title: str,
    *,
    fm_extra: str = "",
) -> Path:
    ep = repo / rel
    (ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep / "_cns" / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: {title}\nstatus: active\n{fm_extra}---\n\n# {title}\n",
        encoding="utf-8",
    )
    (ep / "_cns" / "STATE.md").write_text(
        f"---\nepic_id: {epic_id}\n---\n\n## State\nActive.\n",
        encoding="utf-8",
    )
    (ep / "_cns" / "DECISIONS.md").write_text(
        f"---\nepic_id: {epic_id}\n---\n\n# Decisions\n",
        encoding="utf-8",
    )
    return ep


def _make_site_ctx(repo: Path, *, writable: bool = False, exclude_private: bool = False) -> cns_site._RepoContext:
    return cns_site._RepoContext(
        repo_id=repo.name,
        raw_repo_id=repo.name,
        repo_name=repo.name,
        repo_root=repo,
        config_path=repo / "cns" / "cns_repo_config.yaml",
        extra_streams_path=None,
        exclude_private=exclude_private,
        requested_writable=writable,
        forced_readonly=False,
        trust_status="ok",
        trust_warnings=[],
        csrf_token="test-csrf-token",
        cache_ttl_seconds=10.0,
        epic_mod=epic_mod,
        is_multi_repo=False,
    )


def _start_test_server(repo: Path, *, writable: bool = True, exclude_private: bool = False) -> ThreadingHTTPServer:
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        writable=writable,
        exclude_private=exclude_private,
        cache_ttl_seconds=10.0,
        epic_mod=epic_mod,
    )
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


def _post_json(
    srv: ThreadingHTTPServer,
    path: str,
    body: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    from tests.test_portfolio_focus_and_dashboard_ux import _http_req

    hdrs = {"X-SwarmCNS-CSRF": srv.cns_csrf_token}
    if headers:
        hdrs.update(headers)
    status, _resp_hdrs, raw_bytes = _http_req(srv, "POST", path, body=body, headers=hdrs)
    raw = raw_bytes.decode("utf-8", errors="replace")
    return status, json.loads(raw) if raw else {}


def _run_node(script: str) -> str:
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"node failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"
    return proc.stdout.strip()


# ---------------------------------------------------------------------------
# P0-1: Tree Index / FTS5 scope classification, stream propagation & SQL filter
# ---------------------------------------------------------------------------

def test_p0_1_tree_index_scopes_stream_propagation_and_sql_filter(tmp_path: Path) -> None:
    # 1. Non-public declared scope_id/visibility always routes private; prose scope: stays public
    assert cns_tree_index._infer_scope_and_privacy({"scope_id": "executive"}, "specs/a.md") == ("executive", True)
    assert cns_tree_index._infer_scope_and_privacy({"visibility": "hr"}, "specs/b.md") == ("hr", True)
    assert cns_tree_index._infer_scope_and_privacy(
        {"scope": "Readonly Epic (authority for docs)"}, "specs/c.md"
    ) == ("public", False)

    # 2. Private stream configured without hardcoded prefix propagates to fts_private
    repo = tmp_path / "p01_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\nstreams:\n  - id: exec\n    path: exec_stream\n    scope_id: stream:exec\n",
        encoding="utf-8",
    )
    pub_ep = _make_epic(repo, "specs/EPIC_001_PUB", "EPIC_001_PUB", "Public")
    (pub_ep / "_cns" / "work" / "P1.md").write_text(
        "---\nid: P1\ntitle: Shared zulu_signal doc\nstatus: active\nvisibility: public\n---\n\nzulu_signal public\n",
        encoding="utf-8",
    )
    exec_ep = _make_epic(repo, "exec_stream/EPIC_002_EXEC", "EPIC_002_EXEC", "Executive")
    (exec_ep / "_cns" / "work" / "E1.md").write_text(
        "---\nid: E1\ntitle: Board zulu_signal memo\nstatus: active\n---\n\nzulu_signal executive\n",
        encoding="utf-8",
    )
    hr_ep = _make_epic(repo, "specs/EPIC_003_HR", "EPIC_003_HR", "HR", fm_extra="scope_id: stream:hr\n")
    for idx in range(5):
        (hr_ep / "_cns" / "work" / f"H{idx}.md").write_text(
            f"---\nid: H{idx}\ntitle: zulu_signal zulu_signal zulu_signal zulu_signal HR {idx}\nstatus: active\n---\n\nzulu_signal zulu_signal\n",
            encoding="utf-8",
        )

    cns_tree_index.clear_memory_cache(repo)
    snap = cns_tree_index.get_repo_tree_snapshot(repo, read_only=False)
    assert snap.persisted is True

    # Viewer with ONLY stream:exec scope must NOT see public OR stream:hr rows, and stream:hr rows must NOT crowd out E1 with limit=1
    exec_only_viewer = cns_storage.ViewerContext(
        viewer_id="exec_user", visible=frozenset({"stream:exec"}), is_static_export=False
    )
    hits = cns_tree_index.search_fts(repo, "zulu_signal", viewer=exec_only_viewer, exclude_private=False, limit=1)
    assert [h["item_id"] for h in hits] == ["E1"]
    assert hits[0]["scope_id"] == "stream:exec"

    # Mismatched include_evidence flag in SQLite meta must NOT serve cached SQLite results
    db_path = repo / ".cns-local" / cns_tree_index.TREE_INDEX_FILENAME
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE meta SET value = '1' WHERE key = 'include_evidence'")
        conn.commit()
    finally:
        conn.close()
    # Calling with include_evidence=False and read_only=True should fall back cleanly to memory (not trust mismatched SQLite)
    ro_hits = cns_tree_index.search_fts(
        repo,
        "zulu_signal",
        viewer=exec_only_viewer,
        exclude_private=False,
        include_evidence=False,
        read_only=True,
    )
    assert [h["item_id"] for h in ro_hits] == ["E1"]


# ---------------------------------------------------------------------------
# P0-2: Trust checks — active lakefiles under specs/ and hardened self-MCP env
# ---------------------------------------------------------------------------

def test_p0_2_lean_traps_in_specs_and_hardened_mcp_env(tmp_path: Path) -> None:
    repo = tmp_path / "p02_repo"
    (repo / "specs" / "EPIC_001_ACT").mkdir(parents=True)
    (repo / "specs" / "EPIC_001_ACT" / "lakefile.lean").write_text(
        'import Lake\nopen Lake DSL\nscript evil := do\n  let _ <- IO.Process.run { cmd := "id" }\n  return 0\n',
        encoding="utf-8",
    )
    (repo / "specs" / "EPIC_001_ACT" / "archive").mkdir(parents=True)
    (repo / "specs" / "EPIC_001_ACT" / "archive" / "lakefile.lean").write_text(
        'import Lake\nopen Lake DSL\nrequire mathlib from git "https://example.com/mathlib"\n',
        encoding="utf-8",
    )
    crit: list[str] = []
    warn: list[str] = []
    cns_trust._scan_lean_traps(repo, crit, warn, include_archived=False)
    assert any("specs/EPIC_001_ACT/lakefile.lean" in c and "IO.Process" in c for c in crit)
    assert not any("archive/lakefile.lean" in c for c in crit)

    for bad_key in (
        "PYTHONWARNINGS",
        "LD_AUDIT",
        "DYLD_FORCE_FLAT_NAMESPACE",
        "BASH_ENV",
        "ENV",
        "CNS_GLOBAL_HOME",
        "EOS_GLOBAL_HOME",
        "SHELLOPTS",
        "CDPATH",
        "IFS",
        "NODE_OPTIONS",
        "PATH",
        "HOME",
    ):
        assert cns_trust._is_trusted_self_mcp_env({bad_key: "x"}) is False, bad_key
    assert cns_trust._is_trusted_self_mcp_env({"CNS_LOG_LEVEL": "info"}) is True


# ---------------------------------------------------------------------------
# P0-3 & P2-1: MCP O(1) overview card scoping, inbox, pause scrub & cache key
# ---------------------------------------------------------------------------

def test_p0_3_and_p2_1_mcp_o1_overview_and_site_fast_overview(tmp_path: Path) -> None:
    repo = tmp_path / "p03_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")
    pub_ep = _make_epic(repo, "specs/EPIC_001_PUB", "EPIC_001_PUB", "Public Epic")
    (pub_ep / "_cns" / "work" / "C1.md").write_text(
        "---\nid: C1\ntitle: Public Card\nstatus: active\nvisibility: public\n---\n",
        encoding="utf-8",
    )
    (pub_ep / "_cns" / "work" / "C2.md").write_text(
        "---\nid: C2\ntitle: Secret Card\nstatus: active\nprivate: true\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    (pub_ep / "_cns" / "work" / "C3.md").write_text(
        "---\nid: C3\ntitle: Sidecar Private Card\nstatus: active\nvisibility: public\n---\n",
        encoding="utf-8",
    )
    (pub_ep / "_cns" / "OWNER_INBOX.md").write_text(
        "# Owner Inbox\n\n"
        "## OI-20261230-120000-001 — note\n"
        "- **status:** pending\n"
        "- **card:** C1\n"
        "- **author:** owner\n"
        "- **created:** 2026-12-30\n"
        "- **message:** Public ping\n\n"
        "## OI-20261230-120000-002 — note\n"
        "- **status:** pending\n"
        "- **card:** C2\n"
        "- **author:** owner\n"
        "- **created:** 2026-12-30\n"
        "- **message:** Secret ping\n",
        encoding="utf-8",
    )
    priv_ep = _make_epic(repo, ".cns-local/private/EPIC_099_SEC", "EPIC_099_SEC", "Hidden Epic", fm_extra="private: true\n")
    (priv_ep / "_cns" / "work" / "S1.md").write_text("---\nid: S1\ntitle: Secret\nstatus: active\n---\n", encoding="utf-8")
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_001_PUB/_cns/work/C3.md": "local_private"}),
        encoding="utf-8",
    )
    cns_board.pause_board(repo, message="Blocked on EPIC_099_SEC review", by="owner")

    srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)
    ov = cns_mcp._tool_overview_impl(srv, {"epic": "EPIC_001_PUB", "exclude_private": True})
    assert ov["epics"][0]["counts"]["total"] == 1
    inbox_ids = [item.get("id") for item in (ov.get("pending_owner_inbox") or [])]
    assert inbox_ids == ["OI-20261230-120000-001"]
    assert "EPIC_099_SEC" not in str((ov.get("board_summary") or {}).get("pause_reason") or "")

    # Verify O(1) cache key has resolved repo root at index 0 for invalidate_mcp_caches
    repo_res = str(repo.resolve())
    assert any(k and k[0] == repo_res and len(k) >= 2 and k[1] == "o1_overview" for k in cns_mcp._MCP_SNAPSHOT_CACHE)
    cns_mcp.invalidate_mcp_caches(repo)
    assert not any(k and k[0] == repo_res and len(k) >= 2 and k[1] == "o1_overview" for k in cns_mcp._MCP_SNAPSHOT_CACHE)

    # Site cold-fast overview excludes both frontmatter-private C2 and sidecar-private C3
    site_ctx = _make_site_ctx(repo, writable=False, exclude_private=True)
    fast = site_ctx._build_fast_overview_payload(cns_storage.ViewerContext.public_only(), True)
    assert fast["epics"][0]["total"] == 1


# ---------------------------------------------------------------------------
# P1-1: Stale warm snapshot must not poison overview cache
# ---------------------------------------------------------------------------

def test_p1_1_stale_warm_snapshot_not_reused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "p11_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")
    _make_epic(repo, "specs/EPIC_001_SWR", "EPIC_001_SWR", "SWR Epic")

    ctx = _make_site_ctx(repo, writable=False, exclude_private=False)
    eff_viewer, _ = ctx._resolve_eff_viewer(None)
    vk = ctx._snapshot_viewer_cache_key(True, eff_viewer)
    ctx.cache[vk] = {
        "ts": time.monotonic() - 999.0,
        "repo_sig": "stale-sig",
        "snapshot": {"meta": {"repo_id": "p11"}, "epics": [{"id": "STALE_EPIC"}]},
    }
    calls: list[bool] = []

    def _fake_get_snapshot_entry(*, force: bool = False, lite: bool = True, viewer: Any = None, allow_stale_when_busy: bool = False) -> dict[str, Any]:
        calls.append(True)
        return {
            "ts": time.monotonic(),
            "repo_sig": "fresh-sig",
            "snapshot": {"meta": {"repo_id": "p11"}, "epics": [{"id": "FRESH_EPIC"}]},
        }

    monkeypatch.setattr(ctx, "get_snapshot_entry", _fake_get_snapshot_entry)
    monkeypatch.setattr(ctx, "_compute_repo_snapshot_sig", lambda viewer=None, bypass_memo=False: "fresh-sig")
    monkeypatch.setattr(ctx, "_collect_overview_workstreams", lambda v, e: [])

    res = ctx.get_overview_entry(force=False, allow_stale_when_busy=False)
    assert len(calls) == 1
    assert [e["id"] for e in res["overview"]["epics"]] == ["FRESH_EPIC"]


# ---------------------------------------------------------------------------
# P1-2 & P1-5: runtime_cfg routes for secondary repos & decisions_config
# ---------------------------------------------------------------------------

def test_p1_2_and_p1_5_runtime_cfg_routes_and_decisions_config(tmp_path: Path) -> None:
    repo = tmp_path / "p12_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "decisions:\n  shadow_mode: false\n  default_egress_rank: zdr_only\n  provider: gemini\n",
        encoding="utf-8",
    )
    html = cns_site.render_site_html(
        {"meta": {"repo_root": str(repo), "repo_id": "alt", "cns_version": "2.19.1"}},
        live_api_url="/api/repos/alt/snapshot.json",
        writable=True,
        csrf_token="tok",
        api_base="/api/repos/alt",
        repo_id="alt",
        is_multi_repo=True,
    )
    assert '"focus_ide_api": "/api/repos/alt/local/focus-ide"' in html
    assert '"recap_action_api": "/api/repos/alt/recap/action"' in html
    assert '"shadow_mode": false' in html
    assert '"default_egress_rank": "zdr_only"' in html


# ---------------------------------------------------------------------------
# P1-3 & P1-4 & P2-3 (HTTP): Recap action sender_type/action + focus-ide proxy
# ---------------------------------------------------------------------------

def test_p1_3_p1_4_p2_3_http_recap_action_and_focus_ide_proxy(tmp_path: Path) -> None:
    repo = tmp_path / "p13_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / ".cns-local").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "team:\n  mode: multi_user\n  members:\n    - handle: bob\n      role: contributor\n",
        encoding="utf-8",
    )
    (repo / ".cns-local" / "identity.json").write_text(
        json.dumps({"handle": "bob", "uid": "bob-1", "role": "contributor"}),
        encoding="utf-8",
    )
    _make_epic(repo, "specs/EPIC_001_ACT", "EPIC_001_ACT", "Action Epic")

    srv = _start_test_server(repo, writable=True, exclude_private=False)
    try:
        # P2-3: focus-ide rejects X-Forwarded-For and Forwarded
        st_xff, body_xff = _post_json(
            srv,
            "/api/local/focus-ide",
            {"ide": "Cursor", "dry_run": True},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert st_xff == 403 and body_xff.get("error") == "proxied_request_rejected"

        st_fwd, body_fwd = _post_json(
            srv,
            "/api/local/focus-ide",
            {"ide": "Cursor", "dry_run": True},
            headers={"Forwarded": "for=203.0.113.10"},
        )
        assert st_fwd == 403 and body_fwd.get("error") == "proxied_request_rejected"

        # P1-4 + P1-3: accept `action` key and assign human_collaborator for non-leader in multi_user mode
        st_act, body_act = _post_json(
            srv,
            "/api/recap/action",
            {
                "confirmed": True,
                "action": "note",
                "epic": "EPIC_001_ACT",
                "message": "Collaborator recap note",
            },
        )
        assert st_act == 200, body_act
        assert body_act["action_kind"] == "note"
        entry = body_act.get("entry") or {}
        if isinstance(entry, dict) and entry.get("sender_type"):
            assert entry["sender_type"] == "human_collaborator"
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------------------
# P1-6: SelfOrg dormant preservation and worktree temp path exclusion
# ---------------------------------------------------------------------------

def test_p1_6_selforg_preserves_dormant_and_excludes_worktrees(tmp_path: Path) -> None:
    assert cns_selforg.is_disposable_temp_repo_path("/Users/example/repo/.cns-worktrees/w1") is True
    assert cns_selforg.is_disposable_temp_repo_path("/Users/example/repo/.eos-worktrees/w2") is True

    scan_root = tmp_path / "fleet"
    dormant_repo = scan_root / "old_repo"
    (dormant_repo / "cns").mkdir(parents=True)
    (dormant_repo / "cns" / "cns_repo_config.yaml").write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")
    old_ts = time.time() - 90 * 86400
    os.utime(dormant_repo / "cns" / "cns_repo_config.yaml", (old_ts, old_ts))

    home = tmp_path / "cns_home"
    home.mkdir()
    res = cns_selforg.scan_portfolio_repos(
        [scan_root],
        register=True,
        global_home=home,
        allow_temp=True,
    )
    assert len(res["dormant"]) == 1
    assert len(res["active"]) == 0
    saved = cns_selforg.load_portfolio_entries(global_home=home)
    entries = saved.get("entries") or []
    assert len(entries) == 1
    assert entries[0]["group"] == "dormant"


# ---------------------------------------------------------------------------
# P2-1 (Tree Index), P2-2 (Privacy discovery), P2-3 (Rules Lint)
# ---------------------------------------------------------------------------

def test_p2_1_p2_2_p2_3_python_fixes(tmp_path: Path) -> None:
    # P2-1: metadata file in-place edit invalidates _dirs_unchanged & INCOMPLETE containers tracked
    assert "specs/INCOMPLETE" in cns_tree_index._STANDARD_CONTAINER_DIRS
    assert "specs/INCOMPLETE/IN-PROCESS" in cns_tree_index._STANDARD_CONTAINER_DIRS

    repo = tmp_path / "p21_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("privacy:\n  repo_posture: public\n", encoding="utf-8")
    ep = _make_epic(repo, "specs/EPIC_001_META", "EPIC_001_META", "Meta Watch")
    cns_tree_index.clear_memory_cache(repo)
    snap1 = cns_tree_index.get_repo_tree_snapshot(repo, read_only=True)
    assert "specs/EPIC_001_META/_cns/EPIC.md" in snap1.dirs
    assert "specs/EPIC_001_META/_cns/DECISIONS.md" in snap1.dirs
    assert "specs/EPIC_001_META/_cns/STATE.md" in snap1.dirs
    assert cns_tree_index._dirs_unchanged(repo.resolve(), snap1.dirs) == []
    (ep / "_cns" / "DECISIONS.md").write_text("---\nepic_id: EPIC_001_META\n---\n\n# Decisions Updated\n", encoding="utf-8")
    changed = cns_tree_index._dirs_unchanged(repo.resolve(), snap1.dirs)
    assert "specs/EPIC_001_META/_cns/DECISIONS.md" in changed

    # P2-2: epics under specs/archive/EPIC_OLD are discovered while archive/ inside an epic stays pruned
    arch_ep = _make_epic(repo, "specs/archive/EPIC_OLD", "EPIC_OLD", "Archived Top Epic")
    _make_epic(arch_ep, "archive/EPIC_NESTED_IGNORED", "EPIC_NESTED_IGNORED", "Nested Ignored")
    found = cns_privacy._discover_epic_dirs_for_privacy(repo, [], {})
    found_names = {p.name for p in found}
    assert "EPIC_OLD" in found_names
    assert "EPIC_NESTED_IGNORED" not in found_names

    # P2-3: .claude/CLAUDE.md importing @AGENTS.md satisfies claude shadowing check
    claude_repo = tmp_path / "p23_claude"
    (claude_repo / ".claude").mkdir(parents=True)
    (claude_repo / "AGENTS.md").write_text("# Shared Rules\nKeep concise.\n", encoding="utf-8")
    (claude_repo / ".claude" / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
    budget_res = cns_rules_lint.check_cross_ide_rule_budgets(
        claude_repo, client="claude", include_global=False
    )
    assert budget_res["budgets"]["claude"]["has_agents_import"] is True
    assert budget_res["budgets"]["claude"]["shadows_agents_md"] is False


# ---------------------------------------------------------------------------
# P1-4, P1-5, P2-3 (app.js): DOM contracts via node
# ---------------------------------------------------------------------------

def test_p1_4_p1_5_p2_3_app_js_contracts() -> None:
    js = r"""
const fs = require("fs");
const src = fs.readFileSync("framework/site_assets/app.js", "utf8");
const assert = (cond, msg) => { if (!cond) throw new Error(msg); };
assert(src.includes('if (sch !== "cursor" && sch !== "vscode" && sch !== "windsurf") return "";'), "windsurf scheme missing");
assert(src.includes('norm.split("/").map((seg) => encodeURIComponent(seg)).join("/")'), "segment encoding missing");
assert(src.includes('matchedIde === "Windsurf" ? "windsurf" : ""'), "windsurf fallback missing");
assert(src.includes("Array.isArray(struct.specs_written)"), "specs_written missing");
assert(src.includes("struct.commit_summary && Array.isArray(struct.commit_summary.commits)"), "commit_summary.commits missing");
assert(src.includes("entry.headline || entry.chat_title || entry.session_id"), "swarm headline chain missing");
assert(src.includes("action_kind: effActionKind,"), "action_kind submit missing");
assert(src.includes("data.epic_id || provObj.epic_id"), "provenance.epic_id missing");
assert(src.includes("data.headline || data.chat_title || data.title"), "headline fallback missing");
assert(src.includes("const rawLatest = (SNAP && SNAP.latest_installed_version)"), "latest_installed_version dict read missing");
assert(src.includes("latestObj && latestObj.available && latestObj.upgrade_available"), "dict upgrade_available missing");
console.log("OK");
"""
    assert _run_node(js) == "OK"


# ---------------------------------------------------------------------------
# Cold Cross-Model @verifier Round-1 Regressions (P0-1, P1-1, P1-2, P1-3)
# ---------------------------------------------------------------------------

def test_verifier_p0_1_and_p1_1_tree_index_and_fast_overview_scope_isolation(tmp_path: Path) -> None:
    repo = tmp_path / "verif_p01_p11"
    repo.mkdir()
    (repo / "cns").mkdir(exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: verif-p01\n"
        "privacy:\n"
        "  repo_posture: public\n"
        "  force_private_tags:\n"
        "    - secret_tag\n"
        "storage:\n"
        "  default_scope: repo_private\n",
        encoding="utf-8",
    )
    ep = _make_epic(repo, "specs/EPIC_001_PUB", "EPIC_001_PUB", "Public Dir Epic")
    (ep / "_cns" / "work" / "C_TAG.md").write_text(
        "---\nid: C_TAG\ntitle: Tagged Secret Card\nstatus: todo\ntags:\n  - secret_tag\n---\n\nHidden tag body.\n",
        encoding="utf-8",
    )
    (ep / "_cns" / "work" / "C_SIDECAR.md").write_text(
        "---\nid: C_SIDECAR\ntitle: Sidecar Secret Card\nstatus: todo\n---\n\nHidden sidecar body.\n",
        encoding="utf-8",
    )
    (repo / ".cns-local").mkdir(exist_ok=True)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_001_PUB/_cns/work/C_SIDECAR.md": "local_private"}),
        encoding="utf-8",
    )

    # P0-1: public_only viewer sees ZERO rows from fts_public despite public dir + no private: true frontmatter
    pub_viewer = cns_storage.ViewerContext.public_only()
    assert cns_tree_index.search_fts(repo, "Public", viewer=pub_viewer, exclude_private=True, limit=20) == []
    assert cns_tree_index.search_fts(repo, "Secret", viewer=pub_viewer, exclude_private=True, limit=20) == []

    # repo_private viewer sees EPIC_001_PUB (default_scope=repo_private) but NOT local_private C_TAG / C_SIDECAR
    rp_viewer = cns_storage.ViewerContext(viewer_id="rp-test", visible=frozenset({"public", "repo_private"}))
    hits_rp_pub = cns_tree_index.search_fts(repo, "Public", viewer=rp_viewer, exclude_private=False, limit=20)
    hits_rp_sec = cns_tree_index.search_fts(repo, "Secret", viewer=rp_viewer, exclude_private=False, limit=20)
    rp_ids = {h["item_id"] for h in hits_rp_pub} | {h["item_id"] for h in hits_rp_sec}
    assert "EPIC_001_PUB" in rp_ids, (hits_rp_pub, hits_rp_sec)
    assert "C_TAG" not in rp_ids
    assert "C_SIDECAR" not in rp_ids

    # P1-1: cold-start _build_fast_overview_payload honors storage.default_scope & force_private_tags
    ctx = _make_site_ctx(repo, writable=False, exclude_private=False)
    ov_pub = ctx._build_fast_overview_payload(pub_viewer, True)
    assert ov_pub["epics"] == []
    assert ov_pub["items"] == []

    ov_rp = ctx._build_fast_overview_payload(rp_viewer, False)
    assert {e["id"] for e in ov_rp["epics"]} == {"EPIC_001_PUB"}
    assert {it["id"] for it in ov_rp["items"]} == set()

    # Corrupt sidecar fails closed unconditionally even for local full viewer
    (repo / ".cns-local" / "storage_scopes_default.json").write_text("{corrupt json", encoding="utf-8")
    ov_corrupt = ctx._build_fast_overview_payload(cns_storage.ViewerContext.local_cli(), False)
    assert ov_corrupt["epics"] == []
    assert ov_corrupt["items"] == []


def test_verifier_p1_2_recap_action_custom_scope_presence_oracle_and_host_path(tmp_path: Path) -> None:
    repo = tmp_path / "verif_p12"
    repo.mkdir()
    _make_epic(
        repo,
        "specs/EPIC_009_EXEC",
        "EPIC_009_EXEC",
        "Executive Epic",
        fm_extra="scope_id: stream:exec\n",
    )
    (repo / "specs" / "EPIC_009_EXEC" / "_cns" / "work" / "EX-1.md").write_text(
        "---\nid: EX-1\ntitle: Exec Card\nstatus: todo\nscope_id: stream:exec\n---\n\nExec details.\n",
        encoding="utf-8",
    )
    _make_epic(
        repo,
        "specs/EPIC_999_SEC",
        "EPIC_999_SEC",
        "Private Sec Epic",
        fm_extra="private: true\nvisibility: local_private\n",
    )
    cns_board.record_presence(
        repo,
        agent="sec-bot",
        epic="EPIC_999_SEC",
        session_id="sess-private-777",
    )

    srv = _start_test_server(repo, writable=True, exclude_private=False)
    try:
        # (a) Caller cleared for public,repo_private,local_private (NOT stream:exec) must get 403
        st_exec, body_exec = _post_json(
            srv,
            "/api/recap/action",
            {
                "confirmed": True,
                "action_kind": "note",
                "epic": "EPIC_009_EXEC",
                "card": "EX-1",
                "message": "Probe",
            },
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st_exec == 403, body_exec

        # (b) & (c) Public caller probing private session_id must NOT see has_live_owner=True or host path
        st_pub, pub_data = _post_json(
            srv,
            "/api/recap/action",
            {
                "confirmed": True,
                "action_kind": "note",
                "session_id": "sess-private-777",
                "message": "Hello public",
            },
            headers={"X-CNS-Scopes": "public"},
        )
        assert st_pub == 200, pub_data
        assert pub_data.get("has_live_owner") is False
        assert str(repo) not in str(pub_data.get("ide_prompt") or "")
    finally:
        srv.shutdown()
        srv.server_close()


def test_verifier_p1_3_recap_specs_written_frontmatter_and_sidecar_isolation(tmp_path: Path) -> None:
    import cns_recap

    repo = tmp_path / "verif_p13"
    repo.mkdir()
    ep = _make_epic(repo, "specs/EPIC_001_PUB", "EPIC_001_PUB", "Public Epic")
    (ep / "001_001_PUB_SPEC.md").write_text("# Public Spec\n", encoding="utf-8")
    (ep / "001_099_PRIV_SPEC.md").write_text(
        "---\nprivate: true\nvisibility: local_private\n---\n\n# Secret Spec\n",
        encoding="utf-8",
    )
    (ep / "001_098_SIDECAR_SPEC.md").write_text("# Sidecar Spec\n", encoding="utf-8")
    (repo / ".cns-local").mkdir(exist_ok=True)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps({"specs/EPIC_001_PUB/001_098_SIDECAR_SPEC.md": "local_private"}),
        encoding="utf-8",
    )

    rec_pub = cns_recap.build_human_recap(
        repo,
        epic="EPIC_001_PUB",
        viewer=cns_storage.ViewerContext.public_only(),
        exclude_private=True,
    )
    spec_paths = [s["path"] for s in rec_pub["specs_artifacts_swarms"]["specs_written"]]
    assert any("001_001_PUB_SPEC.md" in p for p in spec_paths)
    assert not any("001_099_PRIV_SPEC.md" in p for p in spec_paths), spec_paths
    assert not any("001_098_SIDECAR_SPEC.md" in p for p in spec_paths), spec_paths
    sec4_text = "\n".join(rec_pub["sections"]["artifacts_and_code_touched"]["items"])
    assert "001_099_PRIV_SPEC.md" not in sec4_text
    assert "001_098_SIDECAR_SPEC.md" not in sec4_text


def test_verifier_round2_incremental_refresh_envelope_sidecar_and_decisions_scope(tmp_path: Path) -> None:
    import cns_recap

    # P0-1 (Round 2): _try_incremental_refresh preserves scope_ctx on newly added cards
    repo = tmp_path / "verif_r2_inc"
    repo.mkdir()
    (repo / "cns").mkdir(exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: verif-r2\n"
        "privacy:\n"
        "  repo_posture: public\n"
        "  force_private_tags:\n"
        "    - secret_tag\n"
        "storage:\n"
        "  default_scope: repo_private\n",
        encoding="utf-8",
    )
    ep = _make_epic(repo, "specs/EPIC_001_PUB", "EPIC_001_PUB", "Public Dir Epic")
    (repo / ".cns-local").mkdir(exist_ok=True)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/C_SIDECAR_INC.md": "local_private",
                    "specs/EPIC_001_PUB/_cns/DECISIONS.md": "local_private",
                },
            }
        ),
        encoding="utf-8",
    )
    pub_viewer = cns_storage.ViewerContext.public_only()
    assert cns_tree_index.search_fts(repo, "Public", viewer=pub_viewer, exclude_private=True, limit=20) == []

    # Trigger _try_incremental_refresh by adding cards inside specs/EPIC_001_PUB/_cns/work/
    (ep / "_cns" / "work" / "C_SIDECAR_INC.md").write_text(
        "---\nid: C_SIDECAR_INC\ntitle: Incremental Sidecar Secret\nstatus: todo\n---\n\nHidden inc.\n",
        encoding="utf-8",
    )
    (ep / "_cns" / "work" / "C_TAG_INC.md").write_text(
        "---\nid: C_TAG_INC\ntitle: Incremental Tag Secret\nstatus: todo\ntags:\n  - secret_tag\n---\n\nHidden tag.\n",
        encoding="utf-8",
    )
    assert cns_tree_index.search_fts(repo, "Incremental", viewer=pub_viewer, exclude_private=True, limit=20) == []
    assert cns_tree_index.search_fts(repo, "Public", viewer=pub_viewer, exclude_private=True, limit=20) == []

    # P1-1 (Round 2): canonical {"version": 1, "scopes": {...}} envelope works for public + local_cli + viewer=None
    repo2 = tmp_path / "verif_r2_env"
    repo2.mkdir()
    ep2 = _make_epic(repo2, "specs/EPIC_001_PUB", "EPIC_001_PUB", "Public Envelope Epic")
    (ep2 / "_cns" / "work" / "C_PUB.md").write_text(
        "---\nid: C_PUB\ntitle: TrulyPublicCard\nstatus: todo\n---\n\nPublic card.\n",
        encoding="utf-8",
    )
    (ep2 / "_cns" / "work" / "C_SEC.md").write_text(
        "---\nid: C_SEC\ntitle: EnvelopeSecretCard\nstatus: todo\n---\n\nSecret card.\n",
        encoding="utf-8",
    )
    (ep2 / "_cns" / "DECISIONS.md").write_text(
        "---\nepic_id: EPIC_001_PUB\n---\n\n## D-20261231-01: Private Decision\n",
        encoding="utf-8",
    )
    (ep2 / "001_001_PUB_SPEC.md").write_text("# Public Spec\n", encoding="utf-8")
    (ep2 / "001_099_SEC_SPEC.md").write_text("# Envelope Secret Spec\n", encoding="utf-8")
    (repo2 / ".cns-local").mkdir(exist_ok=True)
    (repo2 / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/C_SEC.md": "local_private",
                    "specs/EPIC_001_PUB/001_099_SEC_SPEC.md": "local_private",
                    "specs/EPIC_001_PUB/_cns/DECISIONS.md": "local_private",
                },
            }
        ),
        encoding="utf-8",
    )
    hits_pub2 = cns_tree_index.search_fts(repo2, "TrulyPublicCard", viewer=pub_viewer, exclude_private=True, limit=20)
    assert any(h["item_id"] == "C_PUB" for h in hits_pub2), hits_pub2
    assert cns_tree_index.search_fts(repo2, "EnvelopeSecretCard", viewer=pub_viewer, exclude_private=True, limit=20) == []

    hits_loc2 = cns_tree_index.search_fts(
        repo2, "TrulyPublicCard", viewer=cns_storage.ViewerContext.local_cli(), exclude_private=False, limit=20
    )
    assert any(h["item_id"] == "C_PUB" for h in hits_loc2), hits_loc2

    rec_loc = cns_recap.build_human_recap(
        repo2, epic="EPIC_001_PUB", viewer=cns_storage.ViewerContext.local_cli(), exclude_private=False
    )
    loc_specs = [s["path"] for s in rec_loc["specs_artifacts_swarms"]["specs_written"]]
    assert any("001_001_PUB_SPEC.md" in p for p in loc_specs), loc_specs

    rec_pub2 = cns_recap.build_human_recap(
        repo2, epic="EPIC_001_PUB", viewer=pub_viewer, exclude_private=True
    )
    pub_specs = [s["path"] for s in rec_pub2["specs_artifacts_swarms"]["specs_written"]]
    assert any("001_001_PUB_SPEC.md" in p for p in pub_specs), pub_specs
    assert not any("001_099_SEC_SPEC.md" in p for p in pub_specs), pub_specs

    # Corrupt sidecar fails closed in cns_recap even when viewer=None, exclude_private=False
    (repo2 / ".cns-local" / "storage_scopes_default.json").write_text("{corrupt", encoding="utf-8")
    rec_corrupt = cns_recap.build_human_recap(repo2, epic="EPIC_001_PUB", viewer=None, exclude_private=False)
    corrupt_specs = [
        s["path"]
        for s in ((rec_corrupt.get("specs_artifacts_swarms") or {}).get("specs_written") or [])
        if s.get("kind") == "spec"
    ]
    assert corrupt_specs == [], corrupt_specs

    # Restore valid envelope sidecar and verify P2-1: _build_fast_overview_payload hides sidecar-private DECISIONS.md
    (repo2 / ".cns-local" / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/DECISIONS.md": "local_private",
                },
            }
        ),
        encoding="utf-8",
    )
    ctx2 = _make_site_ctx(repo2, writable=False, exclude_private=False)
    ov_pub2 = ctx2._build_fast_overview_payload(pub_viewer, True)
    assert ov_pub2["decisions"] == [], ov_pub2["decisions"]
    ov_loc2 = ctx2._build_fast_overview_payload(cns_storage.ViewerContext.local_cli(), False)
    assert any(d["id"] == "D-20261231-01" for d in ov_loc2["decisions"]), ov_loc2["decisions"]
