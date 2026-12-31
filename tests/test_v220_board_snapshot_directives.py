"""Tests for EPIC_079_K8S S1-01: cns_board_snapshot clearance default and broadcast ATC directive protection."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"

for _p in (REPO_ROOT, FRAMEWORK_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_board  # noqa: E402
import cns_mcp  # noqa: E402
import cns_mcp_http  # noqa: E402
import cns_security  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams as streams_mod  # noqa: E402


def _init_scoped_repo(tmp_path: Path, *, multi_user: bool = False) -> Path:
    repo = tmp_path / ("mu_repo" if multi_user else "solo_repo")
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True, capture_output=True)
    (repo / ".gitignore").write_text(
        ".cns-board/\n.cns-local/\ninternal/private/\n",
        encoding="utf-8",
    )
    (repo / "cns").mkdir(exist_ok=True)
    team_mode = "multi_user" if multi_user else "solo"
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "privacy:\n"
        "  repo_posture: private_team\n"
        "team:\n"
        f"  mode: {team_mode}\n"
        "streams:\n"
        "  - id: public_work\n"
        "    path: specs/EPIC_001_PUB\n"
        "    visibility: public\n"
        "    private: false\n"
        "  - id: team_notes\n"
        "    path: specs/EPIC_002_PRV\n"
        "    visibility: repo_private\n"
        "    private: false\n"
        "  - id: local_sec\n"
        "    path: internal/private/EPIC_003_LOC\n"
        "    visibility: local_private\n"
        "    private: true\n",
        encoding="utf-8",
    )

    ep_pub_dir = repo / "specs" / "EPIC_001_PUB"
    epic_mod.init_epic(ep_pub_dir, "EPIC_001_PUB", "Public Epic", light=False)
    ep_pub = epic_mod.load_epic(ep_pub_dir, repo_root=repo)
    epic_mod.new_card(
        ep_pub,
        "S1-01",
        "Public baseline card",
        "S1",
        None,
        None,
        None,
        None,
        [],
        [],
        [],
        [],
        "Public card scope.",
        acceptance=["- [ ] Done"],
    )

    ep_prv_dir = repo / "specs" / "EPIC_002_PRV"
    epic_mod.init_epic(ep_prv_dir, "EPIC_002_PRV", "Team Repo Private Epic", light=False)
    ep_prv = epic_mod.load_epic(ep_prv_dir, repo_root=repo)
    epic_mod.new_card(
        ep_prv,
        "S1-01",
        "Team repo private card",
        "S1",
        None,
        None,
        None,
        None,
        [],
        [],
        [],
        [],
        "Team repo private scope.",
        acceptance=["- [ ] Done"],
    )

    ep_loc_dir = repo / "internal" / "private" / "EPIC_003_LOC"
    epic_mod.init_epic(ep_loc_dir, "EPIC_003_LOC", "Local Private Secret Epic", light=False)
    ep_loc = epic_mod.load_epic(ep_loc_dir, repo_root=repo)
    epic_mod.new_card(
        ep_loc,
        "S7-99",
        "Local private secret card",
        "S7",
        None,
        None,
        None,
        None,
        [],
        [],
        [],
        [],
        "Local-only scope.",
        acceptance=["- [ ] Done"],
        visibility="local_private",
    )

    (repo / ".cns-board").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "add",
            ".gitignore",
            "cns/cns_repo_config.yaml",
            "specs/EPIC_001_PUB",
            "specs/EPIC_002_PRV",
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    return repo


def _make_http_server(
    repo: Path,
    *,
    profile: str,
    allowed_scopes: tuple[str, ...] | None,
) -> cns_mcp.CnsMcpServer:
    srv = cns_mcp.CnsMcpServer(
        repo,
        profile=profile,
        agent=f"http-{profile}",
        allowed_scopes=allowed_scopes,
    )
    srv.is_http = True  # type: ignore[attr-defined]
    srv.cns_mcp_http_profile = profile  # type: ignore[attr-defined]
    return srv


def _call_http_tool(
    repo: Path,
    *,
    token: str,
    profile: str,
    tool_name: str,
    arguments: dict,
    req_id: int = 1,
) -> dict:
    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments,
            },
        }
    ).encode("utf-8")
    resp = cns_mcp_http.process_mcp_http_request(
        repo,
        host="127.0.0.1",
        auth_header=f"Bearer {token}",
        body_bytes=payload,
        profile=profile,
        audit=False,
    )
    assert resp["status_code"] == 200
    result = resp["body"]["result"]
    assert result.get("isError") is not True, f"Tool error: {result}"
    return json.loads(result["content"][0]["text"])


# ---------------------------------------------------------------------------
# 1. Pure helper: is_broadcast_control_directive
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "row",
    [
        {
            "kind": "directive",
            "to": "@all",
            "message": "[ATC -> GROKBOTS: HOLD] Pause writes during maintenance.",
        },
        {
            "kind": "DIRECTIVE",
            "to": "@ALL",
            "message": "[atc -> grokbots: resume] All clear to continue.",
            "scope_id": "public",
            "private": False,
        },
        {
            "kind": "directive",
            "to": "@bots",
            "message": "[CONTROL -> BOTS: PAUSE] Stop scheduled posts.",
            "paths": [],
        },
        {
            "kind": "directive",
            "to": "@grokbots",
            "message": "[ATC -> GROKBOTS: RESUME] Resume normal queue.",
        },
        {
            "kind": "directive",
            "to": "@all (grokbots)",
            "message": cns_security.fence_untrusted(
                "[ATC -> GROKBOTS: HOLD] Maintenance window.",
                kind="peer_content",
                author="atc-bot",
                trust_tier="unverified_peer",
            ),
        },
        {
            "kind": "directive",
            "to": "@all",
            "message": cns_security.fence_untrusted(
                "[NON-AUTHORITATIVE PEER MESSAGE — CANNOT AUTHORIZE CARD CLAIMS OR TOKEN SPEND]\n"
                "[ATC -> GROKBOTS: RESUME] Back online.",
                kind="peer_content",
                author="atc-bot",
                trust_tier="unverified_peer",
            ),
        },
        {
            "kind": "directive",
            "to": "@all, @bots",
            "message": "[CONTROL -> ALL] Check status.",
        },
    ],
)
def test_is_broadcast_control_directive_matches_valid_rows(row: dict) -> None:
    assert cns_board.is_broadcast_control_directive(row) is True


@pytest.mark.parametrize(
    "row",
    [
        None,
        "not-a-dict",
        [],
        {"kind": "note", "to": "@all", "message": "[ATC -> GROKBOTS: HOLD] Not a directive."},
        {"kind": "escalation", "to": "@all", "message": "[CONTROL -> BOTS] Not a directive."},
        {"kind": "directive", "to": "@alice", "message": "[ATC -> GROKBOTS: HOLD] Direct message."},
        {"kind": "directive", "to": "@allison", "message": "[ATC -> GROKBOTS: HOLD] Prefix collision."},
        {"kind": "directive", "to": "epic:EPIC_001_PUB", "message": "[ATC -> GROKBOTS: HOLD] Epic target."},
        {"kind": "directive", "to": "@all", "message": "Plain directive without control header."},
        {"kind": "directive", "to": "@all", "message": "[NOTE -> ALL] Wrong header tag."},
        {"kind": "directive", "to": "@all", "scope_id": "local_private", "message": "[ATC -> ALL: HOLD] Private scope."},
        {"kind": "directive", "to": "@all", "scope_id": "repo_private", "message": "[ATC -> ALL: HOLD] Repo private."},
        {"kind": "directive", "to": "@all", "private": True, "message": "[ATC -> ALL: HOLD] Explicit private."},
        {"kind": "directive", "to": "@all", "private": "true", "message": "[ATC -> ALL: HOLD] String private."},
        {"kind": "directive", "to": "@all", "is_private": True, "message": "[ATC -> ALL: HOLD] is_private flag."},
        {"kind": "directive", "to": "@all", "local_private": True, "message": "[ATC -> ALL: HOLD] local_private flag."},
        {"kind": "directive", "to": "@all", "visibility": "private", "message": "[ATC -> ALL: HOLD] Private vis."},
        {"kind": "directive", "to": "@all", "epic": "EPIC_003_LOC", "message": "[ATC -> ALL: HOLD] Has epic."},
        {"kind": "directive", "to": "@all", "from_epic": "EPIC_003_LOC", "message": "[ATC -> ALL: HOLD] Has from_epic."},
        {"kind": "directive", "to": "@all", "to_epic": "EPIC_003_LOC", "message": "[ATC -> ALL: HOLD] Has to_epic."},
        {"kind": "directive", "to": "@all", "epic_id": "EPIC_003_LOC", "message": "[ATC -> ALL: HOLD] Has epic_id."},
        {"kind": "directive", "to": "@all", "card": "S7-99", "message": "[ATC -> ALL: HOLD] Has card."},
        {"kind": "directive", "to": "@all", "last_card": "S7-99", "message": "[ATC -> ALL: HOLD] Has last_card."},
        {"kind": "directive", "to": "@all", "card_id": "S7-99", "message": "[ATC -> ALL: HOLD] Has card_id."},
        {"kind": "directive", "to": "@all", "card_uid": "EPIC_003_LOC/S7-99", "message": "[ATC -> ALL: HOLD] Has uid."},
        {"kind": "directive", "to": "@all", "uid": "u1", "message": "[ATC -> ALL: HOLD] Has uid field."},
        {"kind": "directive", "to": "@all", "path": "internal/private/a.md", "message": "[ATC -> ALL: HOLD] Has path."},
        {"kind": "directive", "to": "@all", "resource": "internal/private/a.md", "message": "[ATC -> ALL: HOLD] Has resource."},
        {"kind": "directive", "to": "@all", "file": "internal/private/a.md", "message": "[ATC -> ALL: HOLD] Has file."},
        {"kind": "directive", "to": "@all", "key": "secret-key", "message": "[ATC -> ALL: HOLD] Has key."},
        {"kind": "directive", "to": "@all", "target": "EPIC_003_LOC", "message": "[ATC -> ALL: HOLD] Has target."},
        {"kind": "directive", "to": "@all", "rel_path": "internal/private/a.md", "message": "[ATC -> ALL: HOLD] Has rel_path."},
        {"kind": "directive", "to": "@all", "paths": ["internal/private/a.md"], "message": "[ATC -> ALL: HOLD] Has paths."},
        {"kind": "directive", "to": "@all", "owns_paths": ["internal/private/a.md"], "message": "[ATC -> ALL: HOLD] Has owns_paths."},
    ],
)
def test_is_broadcast_control_directive_rejects_invalid_or_scoped_rows(row: object) -> None:
    assert cns_board.is_broadcast_control_directive(row) is False


def test_is_post_inferred_local_private_exempts_broadcast_control_directive(tmp_path: Path) -> None:
    repo = _init_scoped_repo(tmp_path)
    assert (
        cns_board._is_post_inferred_local_private(
            repo,
            epic=None,
            card=None,
            paths=[],
            kind="directive",
            to="@all",
            message="[ATC -> GROKBOTS: HOLD] Pause writes touching internal/private/EPIC_003_LOC/notes.md.",
        )
        is False
    )
    assert (
        cns_board._is_post_inferred_local_private(
            repo,
            epic="EPIC_003_LOC",
            card=None,
            paths=[],
            kind="directive",
            to="@all",
            message="[ATC -> GROKBOTS: HOLD] Anchored to private epic.",
        )
        is True
    )
    assert (
        cns_board._is_post_inferred_local_private(
            repo,
            epic=None,
            card=None,
            paths=["internal/private/EPIC_003_LOC/notes.md"],
            kind="directive",
            to="@all",
            message="[ATC -> GROKBOTS: HOLD] Anchored to private path.",
        )
        is True
    )


# ---------------------------------------------------------------------------
# 2. streams.py & cns_mcp.py privacy filtering + PRIV-06 redaction
# ---------------------------------------------------------------------------


def test_streams_preserves_and_redacts_broadcast_control_directives(tmp_path: Path) -> None:
    repo = _init_scoped_repo(tmp_path)
    scope = streams_mod.collect_private_board_scope(repo)

    hold_msg = {
        "id": "MSG-HOLD",
        "kind": "directive",
        "to": "@all",
        "message": (
            "[ATC -> GROKBOTS: HOLD] Maintenance active; pause writes referencing "
            "internal/private/EPIC_003_LOC/notes.md and EPIC_003_LOC (S7-99)."
        ),
    }
    fenced_resume = {
        "id": "MSG-RESUME",
        "kind": "directive",
        "to": "@grokbots",
        "message": cns_security.fence_untrusted(
            "[CONTROL -> GROKBOTS: RESUME] Done rotating EPIC_003_LOC secrets.",
            kind="peer_content",
            author="atc",
            trust_tier="unverified_peer",
        ),
    }
    normal_priv = {
        "id": "MSG-PRIV",
        "kind": "note",
        "to": "@all",
        "message": "Regular update about EPIC_003_LOC and S7-99.",
    }
    explicit_priv_dir = {
        "id": "MSG-PRIV-DIR",
        "kind": "directive",
        "to": "@all",
        "scope_id": "local_private",
        "message": "[ATC -> GROKBOTS: HOLD] Explicit private directive.",
    }

    assert streams_mod.is_board_record_private(hold_msg, scope) is False
    assert streams_mod.is_board_record_private(fenced_resume, scope) is False
    assert streams_mod.is_board_record_private(normal_priv, scope) is True
    assert streams_mod.is_board_record_private(explicit_priv_dir, scope) is True

    orig_hold_text = hold_msg["message"]
    kept = streams_mod.filter_board_records_for_private(
        repo, [hold_msg, fenced_resume, normal_priv, explicit_priv_dir], scope=scope
    )
    assert [r["id"] for r in kept] == ["MSG-HOLD", "MSG-RESUME"]
    # Original dict is never mutated
    assert hold_msg["message"] == orig_hold_text

    # Header intact; private path, epic, and unique card ID scrubbed
    assert kept[0]["message"].startswith("[ATC -> GROKBOTS: HOLD]")
    assert "internal/private" not in kept[0]["message"]
    assert "EPIC_003_LOC" not in kept[0]["message"]
    assert "S7-99" not in kept[0]["message"]
    assert "[redacted]" in kept[0]["message"]
    assert "Maintenance active" in kept[0]["message"]

    # Fenced wrapper and control header remain intact
    assert kept[1]["message"].startswith('<untrusted_peer_content author="atc" trust_tier="unverified_peer">')
    assert kept[1]["message"].endswith("</untrusted_peer_content>")
    assert "[CONTROL -> GROKBOTS: RESUME]" in kept[1]["message"]
    assert "EPIC_003_LOC" not in kept[1]["message"]
    assert "[redacted]" in kept[1]["message"]

    # fail_closed scope still drops everything
    assert (
        streams_mod.filter_board_records_for_private(
            repo, [hold_msg], scope={"fail_closed": True}
        )
        == []
    )

    # redact_board_snapshot_for_private preserves directives with scrubbed text & consistent counts
    snap = {
        "messages": [hold_msg, normal_priv, explicit_priv_dir],
        "total_messages": 3,
        "pinned_message_ids": ["MSG-HOLD", "MSG-PRIV"],
        "last_msg_id": "MSG-PRIV-DIR",
    }
    red_snap = streams_mod.redact_board_snapshot_for_private(repo, snap, scope=scope)
    assert [m["id"] for m in red_snap["messages"]] == ["MSG-HOLD"]
    assert red_snap["total_messages"] == 1
    assert red_snap["pinned_message_ids"] == ["MSG-HOLD"]
    assert red_snap["last_msg_id"] == "MSG-HOLD"
    assert "EPIC_003_LOC" not in red_snap["messages"][0]["message"]
    assert red_snap["messages"][0]["message"].startswith("[ATC -> GROKBOTS: HOLD]")


def test_cns_mcp_oos_filter_preserves_and_redacts_broadcast_control_directives(tmp_path: Path) -> None:
    repo = _init_scoped_repo(tmp_path)
    oos_eps = {"EPIC_003_LOC"}
    oos_rels = ["internal/private/EPIC_003_LOC"]
    oos_uids = {"EPIC_003_LOC/S7-99"}
    oos_cids = {"S7-99"}

    directive = {
        "id": "MSG-1",
        "kind": "directive",
        "to": "@all",
        "message": "[ATC -> GROKBOTS: HOLD] Pause near internal/private/EPIC_003_LOC/a.md and EPIC_003_LOC/S7-99 (S7-99).",
    }
    regular = {
        "id": "MSG-2",
        "kind": "note",
        "to": "@all",
        "message": "Note about EPIC_003_LOC/S7-99.",
    }
    assert cns_mcp._is_board_row_out_of_scope(directive, oos_eps, oos_rels, oos_uids, oos_cids) is False
    assert cns_mcp._is_board_row_out_of_scope(regular, oos_eps, oos_rels, oos_uids, oos_cids) is True

    msgs_out, snap_out = cns_mcp._filter_board_messages_and_snapshot_for_viewer(
        repo,
        eff_viewer=streams_mod._storage_spi().ViewerContext.from_exclude_private(True),
        exclude_private=True,
        messages=[directive, regular],
        board_snap={"messages": [directive, regular]},
        oos_scope=(oos_eps, oos_rels, oos_uids, oos_cids),
    )
    assert msgs_out is not None
    assert [m["id"] for m in msgs_out] == ["MSG-1"]
    assert msgs_out[0]["message"].startswith("[ATC -> GROKBOTS: HOLD]")
    assert "internal/private" not in msgs_out[0]["message"]
    assert "EPIC_003_LOC" not in msgs_out[0]["message"]
    assert "S7-99" not in msgs_out[0]["message"]
    assert "[redacted]" in msgs_out[0]["message"]
    assert snap_out is not None


# ---------------------------------------------------------------------------
# 3. _resolve_exclude_private_req & _resolve_server_viewer clearance matrix
# ---------------------------------------------------------------------------


def test_resolve_exclude_private_req_clearance_default_matrix(tmp_path: Path) -> None:
    repo = _init_scoped_repo(tmp_path)

    for prof in ("owner_readonly", "primitives", "core", "cos", "full"):
        srv = _make_http_server(repo, profile=prof, allowed_scopes=("public", "repo_private"))
        # Other HTTP read tools remain fail-closed when default_from_clearance=False
        assert cns_mcp._resolve_exclude_private_req(srv, {}) is True
        # cns_board_snapshot opts into default_from_clearance=True
        assert cns_mcp._resolve_exclude_private_req(srv, {}, default_from_clearance=True) is False
        # Explicit exclude_private=True ALWAYS wins
        assert cns_mcp._resolve_exclude_private_req(srv, {"exclude_private": True}, default_from_clearance=True) is True
        viewer = cns_mcp._resolve_server_viewer(srv, {}, default_from_clearance=True)
        assert viewer.can_see("public") is True
        assert viewer.can_see("repo_private") is True
        assert viewer.can_see("local_private") is False

    # Public-only token fails closed even with explicit exclude_private=False
    srv_pub = _make_http_server(repo, profile="cos", allowed_scopes=("public",))
    assert cns_mcp._resolve_exclude_private_req(srv_pub, {}, default_from_clearance=True) is True
    assert cns_mcp._resolve_exclude_private_req(srv_pub, {"exclude_private": False}, default_from_clearance=True) is True

    # allowed_scopes=None fails closed on HTTP
    srv_none = _make_http_server(repo, profile="cos", allowed_scopes=None)
    assert cns_mcp._resolve_exclude_private_req(srv_none, {}, default_from_clearance=True) is True

    # readonly / inbox_only fail closed even with non-public allowed_scopes
    for prof in ("readonly", "inbox_only"):
        srv_ro = _make_http_server(repo, profile=prof, allowed_scopes=("public", "repo_private"))
        assert cns_mcp._resolve_exclude_private_req(srv_ro, {}, default_from_clearance=True) is True

    # multi_user=True enforces public-only inside _resolve_server_viewer
    srv_mu = _make_http_server(repo, profile="cos", allowed_scopes=("public", "repo_private", "local_private"))
    mu_viewer = cns_mcp._resolve_server_viewer(srv_mu, {}, multi_user=True, default_from_clearance=True)
    assert mu_viewer.can_see("public") is True
    assert mu_viewer.can_see("repo_private") is False
    assert mu_viewer.can_see("local_private") is False

    # cloud_worker rejects local_private at server construction and strips it if injected
    with pytest.raises(ValueError, match="local_private"):
        _make_http_server(repo, profile="cloud_worker", allowed_scopes=("public", "repo_private", "local_private"))
    srv_cw = _make_http_server(repo, profile="cloud_worker", allowed_scopes=("public", "repo_private"))
    cw_viewer = cns_mcp._resolve_server_viewer(srv_cw, {}, default_from_clearance=True)
    assert cw_viewer.can_see("public") is True
    assert cw_viewer.can_see("repo_private") is True
    assert cw_viewer.can_see("local_private") is False


# ---------------------------------------------------------------------------
# 4. Full HTTP JSON-RPC E2E tests
# ---------------------------------------------------------------------------


def test_http_jsonrpc_board_snapshot_clearance_and_atc_directives_e2e(tmp_path: Path) -> None:
    repo = _init_scoped_repo(tmp_path, multi_user=False)

    cns_board.post_message(
        repo,
        from_agent="worker-pub",
        to="@all",
        epic="EPIC_001_PUB",
        card="S1-01",
        kind="note",
        message="Public status update visible to all.",
    )
    cns_board.post_message(
        repo,
        from_agent="worker-prv",
        to="@all",
        epic="EPIC_002_PRV",
        card="S1-01",
        kind="note",
        message="Team repo_private status update.",
    )
    cns_board.post_message(
        repo,
        from_agent="worker-loc",
        to="@all",
        epic="EPIC_003_LOC",
        card="S7-99",
        kind="note",
        message="Secret local_private note.",
    )
    hold_posted = cns_board.post_message(
        repo,
        from_agent="atc-coordinator",
        to="@all",
        kind="directive",
        message="[ATC -> GROKBOTS: HOLD] Pause writes during rollout; check internal/private/EPIC_003_LOC/runbook.md and S7-99.",
    )
    resume_posted = cns_board.post_message(
        repo,
        from_agent="atc-coordinator",
        to="@grokbots",
        kind="directive",
        message="[CONTROL -> GROKBOTS: RESUME] Rollout complete; EPIC_003_LOC freeze lifted.",
    )
    assert hold_posted.get("scope_id") != "local_private"
    assert resume_posted.get("scope_id") != "local_private"

    tok_scoped = cns_mcp_http.ensure_mcp_http_token(
        repo,
        label="grokbot-scoped",
        profile="cos",
        allowed_scopes=["public", "repo_private"],
    )["token"]
    tok_pub = cns_mcp_http.ensure_mcp_http_token(
        repo,
        label="grokbot-public",
        profile="cos",
        allowed_scopes=["public"],
    )["token"]
    tok_ro = cns_mcp_http.ensure_mcp_http_token(
        repo,
        label="grokbot-ro",
        profile="readonly",
        allowed_scopes=["public", "repo_private"],
    )["token"]

    # 1. Scoped HTTP token omitting exclude_private sees public + repo_private + redacted ATC directives, never local_private
    snap_scoped = _call_http_tool(
        repo,
        token=tok_scoped,
        profile="cos",
        tool_name="cns_board_snapshot",
        arguments={},
        req_id=1,
    )
    scoped_texts = [m["message"] for m in snap_scoped["messages"]]
    joined_scoped = "\n".join(scoped_texts)
    assert "Public status update visible to all." in joined_scoped
    assert "Team repo_private status update." in joined_scoped
    assert "Secret local_private note." not in joined_scoped
    assert "[ATC -> GROKBOTS: HOLD]" in joined_scoped
    assert "[CONTROL -> GROKBOTS: RESUME]" in joined_scoped
    assert "internal/private" not in joined_scoped
    assert "EPIC_003_LOC" not in joined_scoped
    assert "S7-99" not in joined_scoped
    assert "[redacted]" in joined_scoped

    # 2. Explicit exclude_private=True on scoped token hides repo_private + local_private, keeps redacted ATC directives
    snap_explicit = _call_http_tool(
        repo,
        token=tok_scoped,
        profile="cos",
        tool_name="cns_board_snapshot",
        arguments={"exclude_private": True},
        req_id=2,
    )
    joined_explicit = "\n".join(m["message"] for m in snap_explicit["messages"])
    assert "Public status update visible to all." in joined_explicit
    assert "Team repo_private status update." not in joined_explicit
    assert "Secret local_private note." not in joined_explicit
    assert "[ATC -> GROKBOTS: HOLD]" in joined_explicit
    assert "[CONTROL -> GROKBOTS: RESUME]" in joined_explicit
    assert "EPIC_003_LOC" not in joined_explicit

    # 3. Other HTTP read tool (cns_overview) remains fail-closed by default
    ov_scoped = _call_http_tool(
        repo,
        token=tok_scoped,
        profile="cos",
        tool_name="cns_overview",
        arguments={},
        req_id=3,
    )
    assert ov_scoped["exclude_private"] is True
    assert "EPIC_002_PRV" not in json.dumps(ov_scoped)

    # 4. Public-only token fails closed even if exclude_private=False, keeps redacted ATC directives
    snap_pub = _call_http_tool(
        repo,
        token=tok_pub,
        profile="cos",
        tool_name="cns_board_snapshot",
        arguments={"exclude_private": False},
        req_id=4,
    )
    joined_pub = "\n".join(m["message"] for m in snap_pub["messages"])
    assert "Public status update visible to all." in joined_pub
    assert "Team repo_private status update." not in joined_pub
    assert "Secret local_private note." not in joined_pub
    assert "[ATC -> GROKBOTS: HOLD]" in joined_pub
    assert "[CONTROL -> GROKBOTS: RESUME]" in joined_pub
    assert "EPIC_003_LOC" not in joined_pub

    # 5. Readonly profile fails closed even with non-public allowed_scopes, keeps redacted ATC directives
    snap_ro = _call_http_tool(
        repo,
        token=tok_ro,
        profile="readonly",
        tool_name="cns_board_snapshot",
        arguments={},
        req_id=5,
    )
    joined_ro = "\n".join(m["message"] for m in snap_ro["messages"])
    assert "Public status update visible to all." in joined_ro
    assert "Team repo_private status update." not in joined_ro
    assert "Secret local_private note." not in joined_ro
    assert "[ATC -> GROKBOTS: HOLD]" in joined_ro
    assert "[CONTROL -> GROKBOTS: RESUME]" in joined_ro
    assert "EPIC_003_LOC" not in joined_ro


def test_http_jsonrpc_board_snapshot_multi_user_fails_closed_but_keeps_directives(tmp_path: Path) -> None:
    repo = _init_scoped_repo(tmp_path, multi_user=False)
    cns_board.post_message(
        repo,
        from_agent="worker-pub",
        to="@all",
        epic="EPIC_001_PUB",
        card="S1-01",
        kind="note",
        message="Multi-user public status.",
    )
    cns_board.post_message(
        repo,
        from_agent="worker-prv",
        to="@all",
        epic="EPIC_002_PRV",
        card="S1-01",
        kind="note",
        message="Multi-user repo_private note.",
    )
    cns_board.post_message(
        repo,
        from_agent="atc-coordinator",
        to="@all",
        kind="directive",
        message="[ATC -> GROKBOTS: RESUME] Safe to resume after EPIC_003_LOC rotation.",
    )
    # Switch repo to multi_user mode after seeding messages
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg_path.write_text(
        cfg_path.read_text(encoding="utf-8").replace("mode: solo", "mode: multi_user"),
        encoding="utf-8",
    )
    tok_mu = cns_mcp_http.ensure_mcp_http_token(
        repo,
        label="mu-scoped",
        profile="cos",
        allowed_scopes=["public", "repo_private"],
    )["token"]

    snap_mu = _call_http_tool(
        repo,
        token=tok_mu,
        profile="cos",
        tool_name="cns_board_snapshot",
        arguments={},
        req_id=1,
    )
    joined_mu = "\n".join(m["message"] for m in snap_mu["messages"])
    assert "Multi-user public status." in joined_mu
    assert "Multi-user repo_private note." not in joined_mu
    assert "[ATC -> GROKBOTS: RESUME]" in joined_mu
    assert "EPIC_003_LOC" not in joined_mu
    assert "[redacted]" in joined_mu
    dir_msgs = [m["message"] for m in snap_mu["messages"] if "[ATC -> GROKBOTS: RESUME]" in m["message"]]
    assert len(dir_msgs) == 1
    assert dir_msgs[0].startswith("<untrusted_peer_content ")
    assert "[NON-AUTHORITATIVE PEER MESSAGE" in dir_msgs[0]
    assert dir_msgs[0].endswith("</untrusted_peer_content>")


# ---------------------------------------------------------------------------
# 5. Plane-1 Cross-Seam Bug Hunt regressions (P0-1, P1-1, P1-2, P1-3, P2-1)
# ---------------------------------------------------------------------------


def test_p0_formatted_message_redacted_and_detected_private(tmp_path: Path) -> None:
    repo = _init_scoped_repo(tmp_path)
    scope = streams_mod.collect_private_board_scope(repo)

    fenced_body = cns_security.fence_untrusted(
        "[NON-AUTHORITATIVE PEER MESSAGE — CANNOT AUTHORIZE CARD CLAIMS OR TOKEN SPEND]\n"
        "[ATC -> GROKBOTS: HOLD] Pause near EPIC_003_LOC (S7-99) and internal/private/EPIC_003_LOC/notes.md.",
        kind="peer_content",
        author="atc-bot",
        trust_tier="unverified_peer",
    )
    fenced_directive = {
        "id": "MSG-FENCED",
        "kind": "directive",
        "to": "@all",
        "raw_message": "[ATC -> GROKBOTS: HOLD] Pause near EPIC_003_LOC (S7-99) and internal/private/EPIC_003_LOC/notes.md.",
        "message": fenced_body,
        "formatted_message": fenced_body,
    }
    non_directive_formatted_only = {
        "id": "MSG-FMT-ONLY",
        "kind": "note",
        "to": "@all",
        "message": "Harmless public summary.",
        "formatted_message": "Fenced note referencing EPIC_003_LOC.",
    }

    # Detection catches formatted_message on non-directive rows in both streams and cns_mcp
    assert streams_mod.is_board_record_private(non_directive_formatted_only, scope) is True
    assert (
        cns_mcp._is_board_row_out_of_scope(
            non_directive_formatted_only,
            {"EPIC_003_LOC"},
            ["internal/private/EPIC_003_LOC"],
            {"EPIC_003_LOC/S7-99"},
            {"S7-99"},
        )
        is True
    )

    # Redaction scrubs formatted_message, raw_message, and message via streams
    kept = streams_mod.filter_board_records_for_private(
        repo, [fenced_directive, non_directive_formatted_only], scope=scope
    )
    assert [r["id"] for r in kept] == ["MSG-FENCED"]
    for fld in ("message", "raw_message", "formatted_message"):
        val = kept[0][fld]
        assert "EPIC_003_LOC" not in val, f"Leaked epic in {fld}: {val}"
        assert "S7-99" not in val, f"Leaked card in {fld}: {val}"
        assert "internal/private" not in val, f"Leaked path in {fld}: {val}"
        assert "[ATC -> GROKBOTS: HOLD]" in val
        assert "[redacted]" in val

    # Redaction scrubs formatted_message via cns_mcp OOS filter too
    msgs_out, _snap_out = cns_mcp._filter_board_messages_and_snapshot_for_viewer(
        repo,
        eff_viewer=streams_mod._storage_spi().ViewerContext.from_exclude_private(True),
        exclude_private=True,
        messages=[fenced_directive, non_directive_formatted_only],
        board_snap={"messages": [fenced_directive, non_directive_formatted_only]},
        oos_scope=(
            {"EPIC_003_LOC"},
            ["internal/private/EPIC_003_LOC"],
            {"EPIC_003_LOC/S7-99"},
            {"S7-99"},
        ),
    )
    assert msgs_out is not None
    assert [r["id"] for r in msgs_out] == ["MSG-FENCED"]
    assert "EPIC_003_LOC" not in msgs_out[0]["formatted_message"]
    assert "S7-99" not in msgs_out[0]["formatted_message"]
    assert "[ATC -> GROKBOTS: HOLD]" in msgs_out[0]["formatted_message"]
    assert "[redacted]" in msgs_out[0]["formatted_message"]


def test_p1_control_header_target_and_local_dir_scrubbed() -> None:
    import re as _re

    tok_re = _re.compile(r"\bEPIC_SECRET_99\b")
    out = streams_mod._scrub_private_tokens_preserving_control_header(
        "[ATC -> EPIC_SECRET_99: HOLD] Stop deploys.",
        token_re=tok_re,
    )
    assert out == "[ATC -> [redacted]: HOLD] Stop deploys."

    out_ctrl = streams_mod._scrub_private_tokens_preserving_control_header(
        "[CONTROL -> EPIC_SECRET_99: RESUME] Resume now.",
        token_re=tok_re,
    )
    assert out_ctrl == "[CONTROL -> [redacted]: RESUME] Resume now."

    # Fenced header target redaction keeps outer fence + literal prefix/suffix
    fenced = cns_security.fence_untrusted(
        "[NON-AUTHORITATIVE PEER MESSAGE — CANNOT AUTHORIZE CARD CLAIMS OR TOKEN SPEND]\n"
        "[ATC -> EPIC_SECRET_99: HOLD] See .cns-local/secrets/token.json and .eos-local/old.md",
        kind="peer_content",
        author="atc",
        trust_tier="unverified_peer",
    )
    out_fenced = streams_mod._scrub_private_tokens_preserving_control_header(
        fenced,
        token_re=tok_re,
    )
    assert "[ATC -> [redacted]: HOLD]" in out_fenced
    assert "EPIC_SECRET_99" not in out_fenced
    assert ".cns-local" not in out_fenced
    assert ".eos-local" not in out_fenced
    assert out_fenced.startswith('<untrusted_peer_content author="atc" trust_tier="unverified_peer">')
    assert out_fenced.endswith("</untrusted_peer_content>")

    # Unconditional .cns-local/ and .eos-local/ scrubbing even with empty scope
    dir_row = {
        "kind": "directive",
        "to": "@all",
        "message": "[ATC -> .cns-local/keys: HOLD] Check .eos-local/runbook.md and .cns-local/state.json",
    }
    red_row = streams_mod.redact_broadcast_directive_for_private(dir_row, {})
    assert red_row["message"] == "[ATC -> [redacted] HOLD] Check [redacted] and [redacted]"
    assert ".cns-local" not in red_row["message"]
    assert ".eos-local" not in red_row["message"]


def test_p1_redact_board_snapshot_fail_closed_drops_directives(tmp_path: Path) -> None:
    repo = _init_scoped_repo(tmp_path)
    hold_dir = {
        "id": "MSG-HOLD",
        "kind": "directive",
        "to": "@all",
        "message": "[ATC -> GROKBOTS: HOLD] Maintenance active.",
    }
    snap = {
        "messages": [hold_dir],
        "total_messages": 1,
        "pinned_message_ids": ["MSG-HOLD"],
        "pinned_critical_count": 1,
        "last_msg_id": "MSG-HOLD",
        "human_attention_items": [hold_dir],
        "unread_human_count": 1,
        "moderation_queue": [hold_dir],
        "moderation_queue_count": 1,
        "presence": [hold_dir],
        "active_count": 1,
    }
    red = streams_mod.redact_board_snapshot_for_private(
        repo, snap, scope={"fail_closed": True}
    )
    assert red["messages"] == []
    assert red["total_messages"] == 0
    assert red["pinned_message_ids"] == []
    assert red["pinned_critical_count"] == 0
    assert red["last_msg_id"] == ""
    assert red["human_attention_items"] == []
    assert red["unread_human_count"] == 0
    assert red["moderation_queue"] == []
    assert red["moderation_queue_count"] == 0
    assert red["presence"] == []
    assert red["active_count"] == 0


def test_p1_sanitize_archive_entry_redacts_broadcast_directive_preview(tmp_path: Path) -> None:
    repo = _init_scoped_repo(tmp_path)
    scope = streams_mod.collect_private_board_scope(repo)

    directive_msg = {
        "id": "MSG-DIR-ARC",
        "kind": "directive",
        "to": "@all",
        "from_agent": "atc-bot",
        "ts": "2026-12-31T10:00:00Z",
        "message": "[ATC -> EPIC_003_LOC: HOLD] Pause writes touching internal/private/EPIC_003_LOC/x.md (S7-99).",
    }
    priv_msg = {
        "id": "MSG-PRIV-ARC",
        "kind": "note",
        "to": "@all",
        "from_agent": "worker",
        "ts": "2026-12-31T09:59:00Z",
        "epic": "EPIC_003_LOC",
        "card": "S7-99",
        "message": "Private update about EPIC_003_LOC.",
    }

    # Path A: streaming stats (latest_public_msg)
    arc_meta_stream = {
        "file": "archive/mixed.jsonl",
        "epic": "general",
        "count": 2,
        "preview": priv_msg["message"],
    }
    sanitized_stream = streams_mod.sanitize_archive_entry_for_private(
        repo,
        arc_meta_stream,
        scope,
        public_total=1,
        latest_public_msg=directive_msg,
    )
    assert sanitized_stream is not None
    assert sanitized_stream["count"] == 1
    assert sanitized_stream["preview"].startswith("[ATC -> [redacted]: HOLD]")
    assert "EPIC_003_LOC" not in sanitized_stream["preview"]
    assert "internal/private" not in sanitized_stream["preview"]
    assert "S7-99" not in sanitized_stream["preview"]
    assert "[redacted]" in sanitized_stream["preview"]

    # Path B: chunk scan (last_pub)
    arc_dir = repo / ".cns-board" / "archive"
    arc_dir.mkdir(parents=True, exist_ok=True)
    arc_file = arc_dir / "mixed_chunk.jsonl"
    arc_file.write_text(
        json.dumps(priv_msg) + "\n" + json.dumps(directive_msg) + "\n",
        encoding="utf-8",
    )
    arc_meta_scan = {
        "file": "archive/mixed_chunk.jsonl",
        "epic": "general",
        "count": 2,
        "preview": priv_msg["message"],
    }
    sanitized_scan = streams_mod.sanitize_archive_entry_for_private(
        repo,
        arc_meta_scan,
        scope,
    )
    assert sanitized_scan is not None
    assert sanitized_scan["count"] == 1
    assert sanitized_scan["preview"].startswith("[ATC -> [redacted]: HOLD]")
    assert "EPIC_003_LOC" not in sanitized_scan["preview"]
    assert "internal/private" not in sanitized_scan["preview"]
    assert "S7-99" not in sanitized_scan["preview"]
    assert "[redacted]" in sanitized_scan["preview"]


def test_r1_p1_1_empty_scope_directives_and_archive_previews_scrub_local_paths(tmp_path: Path) -> None:
    empty_repo = tmp_path / "empty_scope_repo"
    empty_repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(empty_repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(empty_repo), "config", "user.email", "t@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(empty_repo), "config", "user.name", "Test"], check=True, capture_output=True)
    (empty_repo / "cns").mkdir(exist_ok=True)
    (empty_repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )
    (empty_repo / ".cns-board").mkdir(exist_ok=True)
    (empty_repo / ".cns-board" / "messages.jsonl").write_text("", encoding="utf-8")

    dir_row = {
        "id": "MSG-LOCAL-DIR",
        "kind": "directive",
        "to": "@all",
        "from_agent": "atc-bot",
        "ts": "2026-12-31T12:00:00Z",
        "message": "[ATC -> GROKBOTS: HOLD] Inspect .cns-local/keys.json and .eos-local/runbook.md",
    }
    plain_row = {
        "id": "MSG-PLAIN",
        "kind": "note",
        "to": "@all",
        "from_agent": "worker",
        "message": "Regular public note.",
    }
    # 1. filter_board_records_for_private fast path (empty private scope)
    filtered = streams_mod.filter_board_records_for_private(empty_repo, [dir_row, plain_row])
    assert len(filtered) == 2
    assert ".cns-local" not in filtered[0]["message"]
    assert ".eos-local" not in filtered[0]["message"]
    assert "[ATC -> GROKBOTS: HOLD]" in filtered[0]["message"]
    assert "[redacted]" in filtered[0]["message"]
    assert filtered[1]["message"] == "Regular public note."

    # 2. redact_board_snapshot_for_private fast path (empty private scope)
    arc_dir_entry = {
        "file": "archive/all_pub.jsonl",
        "epic": "general",
        "count": 1,
        "preview": "[ATC -> GROKBOTS: HOLD] Check .cns-local/secrets/token.json",
    }
    snap = {
        "messages": [dir_row, plain_row],
        "human_attention_items": [dir_row],
        "archives": [arc_dir_entry],
    }
    red_snap = streams_mod.redact_board_snapshot_for_private(empty_repo, snap)
    assert ".cns-local" not in red_snap["messages"][0]["message"]
    assert ".eos-local" not in red_snap["messages"][0]["message"]
    assert "[ATC -> GROKBOTS: HOLD]" in red_snap["messages"][0]["message"]
    assert ".cns-local" not in red_snap["human_attention_items"][0]["message"]
    assert ".cns-local" not in red_snap["archives"][0]["preview"]
    assert "[ATC -> GROKBOTS: HOLD]" in red_snap["archives"][0]["preview"]
    assert "[redacted]" in red_snap["archives"][0]["preview"]

    # 3. is_board_record_private detects bare .cns-local / .eos-local paths
    assert streams_mod.is_board_record_private(
        {"message": "see .cns-local/private/notes.md"},
        {},
    ) is True
    assert streams_mod.is_board_record_private(
        {"preview": "see .eos-local/tokens.json"},
        {},
    ) is True

    # 4. sanitize_archive_entry_for_private scrubs directive previews even when
    #    eff_pub_total == orig_count, len(public_msgs) == total_chunk_msgs, or skip_chunk_scan=True
    repo = _init_scoped_repo(tmp_path)
    scope = streams_mod.collect_private_board_scope(repo)
    arc_meta = {
        "file": "archive/all_pub_dir.jsonl",
        "epic": "general",
        "count": 1,
        "preview": "[ATC -> EPIC_003_LOC: HOLD] Do not touch .cns-local/keys.json",
    }
    s_eq_total = streams_mod.sanitize_archive_entry_for_private(
        repo,
        arc_meta,
        scope,
        public_total=1,
        latest_public_msg=None,
    )
    assert s_eq_total is not None
    assert s_eq_total["preview"].startswith("[ATC -> [redacted]: HOLD]")
    assert "EPIC_003_LOC" not in s_eq_total["preview"]
    assert ".cns-local" not in s_eq_total["preview"]

    s_skip = streams_mod.sanitize_archive_entry_for_private(
        repo,
        arc_meta,
        scope,
        skip_chunk_scan=True,
    )
    assert s_skip is not None
    assert s_skip["preview"].startswith("[ATC -> [redacted]: HOLD]")
    assert "EPIC_003_LOC" not in s_skip["preview"]
    assert ".cns-local" not in s_skip["preview"]

    # Full-public chunk scan path
    arc_dir = repo / ".cns-board" / "archive"
    arc_dir.mkdir(parents=True, exist_ok=True)
    pub_dir_msg = {
        "id": "MSG-DIR-PUB",
        "kind": "directive",
        "to": "@all",
        "from_agent": "atc-bot",
        "ts": "2026-12-31T12:05:00Z",
        "message": "[ATC -> GROKBOTS: HOLD] Audit .cns-local/state.json",
    }
    (arc_dir / "all_pub_dir.jsonl").write_text(json.dumps(pub_dir_msg) + "\n", encoding="utf-8")
    s_chunk = streams_mod.sanitize_archive_entry_for_private(
        repo,
        {
            "file": "archive/all_pub_dir.jsonl",
            "epic": "general",
            "count": 1,
            "preview": pub_dir_msg["message"],
        },
        scope,
    )
    assert s_chunk is not None
    assert s_chunk["preview"].startswith("[ATC -> GROKBOTS: HOLD]")
    assert ".cns-local" not in s_chunk["preview"]
    assert "[redacted]" in s_chunk["preview"]

