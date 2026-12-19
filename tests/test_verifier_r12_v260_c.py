"""Regression tests for Verifier Round-12 findings P0-R12-2 (items 1 & 2) and P1-R12-1 (item 1)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
if str(FW) not in sys.path:
    sys.path.insert(0, str(FW))

import cns_mcp  # noqa: E402
import cns_preflight  # noqa: E402
import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _write_epic(ep_dir: Path, epic_id: str, *, extra_meta: dict[str, Any] | None = None) -> None:
    meta_dir = ep_dir / "_cns"
    (meta_dir / "work").mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {
        "id": epic_id,
        "title": epic_id,
        "status": "active",
        "scope": f"Synthetic scope for {epic_id}",
        "tracked_by": ["_cns/STATE.md"],
        "open_items": [],
        "depends_on": [],
    }
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    (meta_dir / "EPIC.md").write_text(f"---\n{fm}\n---\n\n# {epic_id}\n", encoding="utf-8")
    (meta_dir / "STATE.md").write_text(
        f"# State — {epic_id}\n\n<!-- eos:auto:start -->\n<!-- eos:auto:end -->\n",
        encoding="utf-8",
    )
    (meta_dir / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")


def _write_card(
    ep_dir: Path,
    card_id: str,
    title: str,
    *,
    status: str = "todo",
    body: str = "## Scope\nDo work.\n\n## Acceptance\n- Done and verified.\n",
    extra_meta: dict[str, Any] | None = None,
    raw_text: str | None = None,
) -> Path:
    dest_dir = ep_dir / "_cns" / "work"
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / f"{card_id}.md"
    if raw_text is not None:
        out.write_text(raw_text, encoding="utf-8")
        return out
    meta: dict[str, Any] = {
        "id": card_id,
        "title": title,
        "stage": "S1",
        "status": status,
        "risk": "low",
        "estimated_effort": "S",
        "tags": ["feat"],
    }
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    out.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    return out


def _call_mcp(server: cns_mcp.CnsMcpServer, tool: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        }
    )
    assert isinstance(resp, dict)
    result = resp.get("result") or {}
    is_err = bool(result.get("isError"))
    content = result.get("content") or []
    txt = str(content[0].get("text") or "") if content else "{}"
    try:
        parsed = json.loads(txt)
    except json.JSONDecodeError:
        parsed = {"raw": txt}
    return is_err, parsed


def _make_r12_repo(tmp_path: Path, name: str = "r12_scope_repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _init_git_repo(repo)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "config.yaml").write_text(
        yaml.safe_dump(
            {
                "project_name": name,
                "privacy": {"repo_posture": "public"},
                "streams": [
                    {"id": "public", "path": "specs", "visibility": "public"},
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(
        pub_ep,
        "S1-PUB",
        "PublicTodoCard",
        status="todo",
        extra_meta={"visibility": "public"},
    )
    # Intentionally invalid/missing frontmatter keys on non-public cards so epic.validate
    # would emit errors citing S2-SIDECAR-LP.md, S4-LP-QUAR.md, S5-RP-QUAR.md, and S2-SC.md
    # if viewer filtering did not skip them!
    _write_card(
        pub_ep,
        "S2-SIDECAR-LP",
        "SidecarLocalPrivCard",
        raw_text="no front matter here for S2-SIDECAR-LP\n",
    )
    _write_card(
        pub_ep,
        "S4-LP-QUAR",
        "LocalPrivQuarantineCard",
        status="blocked",
        extra_meta={"visibility": "local_private", "private": True, "quarantine": True, "depends_on": ["NO-SUCH-LP"]},
    )
    _write_card(
        pub_ep,
        "S5-RP-QUAR",
        "RepoPrivQuarantineCard",
        status="blocked",
        extra_meta={"visibility": "repo_private", "quarantine": True, "depends_on": ["NO-SUCH-RP"]},
    )
    _write_card(
        pub_ep,
        "S2-SC",
        "SidecarMountVaultCard",
        status="todo",
        extra_meta={"updated": "2026-12-19"},
    )

    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_epic(mnt_ep, "EPIC_006_MNT", extra_meta={"scope_id": "mount:vault"})
    _write_card(
        mnt_ep,
        "S1-MNT",
        "MountVaultTodo",
        status="todo",
        extra_meta={"scope_id": "mount:vault"},
    )

    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "storage_scopes_default.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "local_private",
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:vault",
                    "specs/EPIC_006_MNT/_cns/EPIC.md": "mount:vault",
                    "specs/EPIC_006_MNT/_cns/work/S1-MNT.md": "mount:vault",
                },
            }
        ),
        encoding="utf-8",
    )

    bdir = repo / ".cns-board"
    bdir.mkdir(parents=True, exist_ok=True)
    msgs = [
        {
            "id": "msg-pub",
            "from_agent": "worker-a",
            "to": "@coordinator",
            "kind": "note",
            "epic": "EPIC_001_PUB",
            "card": "S1-PUB",
            "message": "TOK_BOARD_PUB hello from public card",
        },
        {
            "id": "msg-sc-lp",
            "from_agent": "worker-b",
            "to": "@coordinator",
            "kind": "directive",
            "epic": "EPIC_001_PUB",
            "card": "S2-SIDECAR-LP",
            "message": "TOK_BOARD_SC_LP secret sidecar local_private note",
        },
        {
            "id": "msg-sc-mnt",
            "from_agent": "worker-c",
            "to": "@coordinator",
            "kind": "directive",
            "epic": "EPIC_001_PUB",
            "card": "S2-SC",
            "message": "TOK_BOARD_SC_MNT secret sidecar mount note",
        },
        {
            "id": "msg-mnt",
            "from_agent": "worker-d",
            "to": "@coordinator",
            "kind": "directive",
            "epic": "EPIC_006_MNT",
            "card": "S1-MNT",
            "message": "TOK_BOARD_MNT secret mount epic note",
        },
    ]
    (bdir / "messages.jsonl").write_text(
        "\n".join(json.dumps(m) for m in msgs) + "\n",
        encoding="utf-8",
    )
    return repo


def test_r12_validate_skips_locked_cards_direct_and_mcp(tmp_path: Path) -> None:
    repo = _make_r12_repo(tmp_path, "r12_validate_scopes")
    ep = epic_mod.Epic(repo / "specs" / "EPIC_001_PUB")

    # 1. Direct epic.validate with public viewer skips locked/redacted cards completely
    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    rep_pub = epic_mod.validate(ep, viewer=v_pub)
    pub_dump = json.dumps({"errors": rep_pub.errors, "warnings": rep_pub.warnings, "info": rep_pub.info})
    for forbidden in ("S2-SIDECAR-LP", "S4-LP-QUAR", "S5-RP-QUAR", "S2-SC", "NO-SUCH-LP", "NO-SUCH-RP"):
        assert forbidden not in pub_dump, (forbidden, pub_dump)

    # 2. Direct epic.validate with public + repo_private sees S5-RP-QUAR but NOT local_private/mount:vault
    v_rp = cns_storage.ViewerContext.create(visible=frozenset({"public", "repo_private"}), viewer_id="rp")
    rep_rp = epic_mod.validate(ep, viewer=v_rp)
    rp_dump = json.dumps({"errors": rep_rp.errors, "warnings": rep_rp.warnings, "info": rep_rp.info})
    assert "S5-RP-QUAR" in rp_dump
    for forbidden in ("S2-SIDECAR-LP", "S4-LP-QUAR", "S2-SC", "NO-SUCH-LP"):
        assert forbidden not in rp_dump, (forbidden, rp_dump)

    # 3. Direct epic.validate with public + mount:vault hides local_private & repo_private
    v_mnt = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:vault"}), viewer_id="mnt")
    rep_mnt = epic_mod.validate(ep, viewer=v_mnt)
    mnt_dump = json.dumps({"errors": rep_mnt.errors, "warnings": rep_mnt.warnings, "info": rep_mnt.info})
    for forbidden in ("S2-SIDECAR-LP", "S4-LP-QUAR", "S5-RP-QUAR", "NO-SUCH-LP", "NO-SUCH-RP"):
        assert forbidden not in mnt_dump, (forbidden, mnt_dump)

    # 4. MCP cns_validate({}) with readonly + allowed_scopes=["public"]
    srv_pub = cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["public"])
    is_err, payload_pub = _call_mcp(srv_pub, "cns_validate", {})
    assert is_err is False, payload_pub
    mcp_pub_dump = json.dumps(payload_pub)
    for forbidden in ("S2-SIDECAR-LP", "S4-LP-QUAR", "S5-RP-QUAR", "S2-SC", "NO-SUCH-LP", "NO-SUCH-RP", "EPIC_006_MNT"):
        assert forbidden not in mcp_pub_dump, (forbidden, mcp_pub_dump)

    # 5. MCP cns_validate({}) with public + repo_private:
    #    - readonly profile enforces exclude_private=True (public-only)
    #    - full profile with exclude_private=False sees S5-RP-QUAR but hides LP & mount:vault
    srv_rp_ro = cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["public", "repo_private"])
    is_err_rp_ro, payload_rp_ro = _call_mcp(srv_rp_ro, "cns_validate", {})
    assert is_err_rp_ro is False, payload_rp_ro
    assert payload_rp_ro["exclude_private"] is True
    for forbidden in ("S2-SIDECAR-LP", "S4-LP-QUAR", "S5-RP-QUAR", "S2-SC", "EPIC_006_MNT"):
        assert forbidden not in json.dumps(payload_rp_ro), forbidden

    srv_rp = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private"])
    is_err_rp, payload_rp = _call_mcp(srv_rp, "cns_validate", {"exclude_private": False})
    assert is_err_rp is False, payload_rp
    mcp_rp_dump = json.dumps(payload_rp)
    assert "S5-RP-QUAR" in mcp_rp_dump
    for forbidden in ("S2-SIDECAR-LP", "S4-LP-QUAR", "S2-SC", "EPIC_006_MNT"):
        assert forbidden not in mcp_rp_dump, (forbidden, mcp_rp_dump)

    # 6. MCP cns_validate({}) with public + mount:vault (pass explicit public epic or verify no LP/RP leaks)
    srv_mnt = cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["public", "mount:vault"])
    is_err_mnt, payload_mnt = _call_mcp(srv_mnt, "cns_validate", {"epic": "EPIC_001_PUB"})
    assert is_err_mnt is False, payload_mnt
    mcp_mnt_dump = json.dumps(payload_mnt)
    for forbidden in ("S2-SIDECAR-LP", "S4-LP-QUAR", "S5-RP-QUAR", "NO-SUCH-LP", "NO-SUCH-RP"):
        assert forbidden not in mcp_mnt_dump, (forbidden, mcp_mnt_dump)


def test_r12_validate_hides_locked_moved_to_and_duplicate_load_errors(tmp_path: Path) -> None:
    repo = _make_r12_repo(tmp_path, "r12_validate_moved_dup")
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_card(
        pub_ep,
        "S1-MOVED",
        "MovedToMount",
        status="moved",
        extra_meta={"visibility": "public", "moved_to": "EPIC_006_MNT/S1-MNT"},
    )
    # Create a readable card whose frontmatter id intentionally collides with locked card filename S2-SC
    _write_card(
        pub_ep,
        "S2-SC",
        "SidecarMountVaultCard",
        status="todo",
        extra_meta={"id": "S2-SC", "title": "SidecarMountVaultCard"},
    )
    _write_card(
        pub_ep,
        "S3-COLLIDE",
        "CollidingIdCard",
        status="todo",
        extra_meta={"id": "S2-SC", "visibility": "public"},
    )
    ep = epic_mod.Epic(pub_ep)
    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    rep = epic_mod.validate(ep, viewer=v_pub)
    err_dump = json.dumps(rep.errors)
    # Locked card S2-SC.md duplicate error must be suppressed for public viewer
    assert "duplicate card id S2-SC" not in err_dump
    assert "S2-SC.md" not in err_dump
    # Moved target status inside EPIC_006_MNT must not leak as readable error
    assert "target card is unreadable" not in err_dump


def test_r12_preflight_narrows_sidecar_scopes(tmp_path: Path) -> None:
    repo = _make_r12_repo(tmp_path, "r12_preflight_sidecar")
    # Ensure S2-SIDECAR-LP has valid frontmatter without visibility/private so only the sidecar marks it local_private.
    _write_card(
        repo / "specs" / "EPIC_001_PUB",
        "S2-SIDECAR-LP",
        "SidecarLocalPrivCard",
        status="todo",
        body="## Scope\nSecret sidecar card.\n",
        extra_meta={"fast_filed": True},
    )

    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    res_pub = cns_preflight.run_preflight_check(repo, viewer=v_pub, exclude_private=True)
    pub_dump = json.dumps(res_pub)
    for forbidden in ("S2-SIDECAR-LP", "S2-SC", "EPIC_006_MNT", "S1-MNT", "S4-LP-QUAR", "S5-RP-QUAR"):
        assert forbidden not in pub_dump, (forbidden, pub_dump)
    assert "EPIC_001_PUB/S1-PUB" in res_pub["target_cards"]

    srv_pub = cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["public"])
    is_err, mcp_res = _call_mcp(srv_pub, "cns_preflight_check", {})
    assert is_err is False, mcp_res
    mcp_dump = json.dumps(mcp_res)
    for forbidden in ("S2-SIDECAR-LP", "S2-SC", "EPIC_006_MNT", "S1-MNT", "S4-LP-QUAR", "S5-RP-QUAR"):
        assert forbidden not in mcp_dump, (forbidden, mcp_dump)
    assert "EPIC_001_PUB/S1-PUB" in mcp_res["target_cards"]

    # Viewer with public + mount:vault sees S2-SC & EPIC_006_MNT/S1-MNT, NOT S2-SIDECAR-LP
    v_mnt = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:vault"}), viewer_id="mnt")
    res_mnt = cns_preflight.run_preflight_check(repo, viewer=v_mnt, exclude_private=False)
    assert "EPIC_001_PUB/S2-SC" in res_mnt["target_cards"]
    assert "EPIC_006_MNT/S1-MNT" in res_mnt["target_cards"]
    assert "EPIC_001_PUB/S2-SIDECAR-LP" not in json.dumps(res_mnt)


def test_r12_reflex_filters_board_messages_by_sidecar_and_oos_epics(tmp_path: Path) -> None:
    repo = _make_r12_repo(tmp_path, "r12_reflex_board")
    # Ensure S2-SIDECAR-LP has valid frontmatter without visibility/private so only sidecar scopes it.
    _write_card(
        repo / "specs" / "EPIC_001_PUB",
        "S2-SIDECAR-LP",
        "SidecarLocalPrivCard",
        status="todo",
        extra_meta={"updated": "2026-12-19"},
    )

    # 1. MCP cns_reflex_status with allowed_scopes=["public"] and exclude_private=False
    srv_pub = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public"])
    is_err_p, pay_p = _call_mcp(srv_pub, "cns_reflex_status", {"exclude_private": False, "include_events": True})
    assert is_err_p is False, pay_p
    dump_p = json.dumps(pay_p)
    assert "TOK_BOARD_PUB" in dump_p
    for forbidden in ("TOK_BOARD_SC_LP", "S2-SIDECAR-LP", "TOK_BOARD_SC_MNT", "S2-SC", "TOK_BOARD_MNT", "EPIC_006_MNT"):
        assert forbidden not in dump_p, (forbidden, dump_p)

    # 2. MCP cns_reflex_status with allowed_scopes=["public", "repo_private", "local_private"] and exclude_private=False
    srv_core = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"])
    is_err_c, pay_c = _call_mcp(srv_core, "cns_reflex_status", {"exclude_private": False, "include_events": True})
    assert is_err_c is False, pay_c
    dump_c = json.dumps(pay_c)
    assert "TOK_BOARD_PUB" in dump_c
    assert "TOK_BOARD_SC_LP" in dump_c
    for forbidden in ("TOK_BOARD_SC_MNT", "S2-SC", "TOK_BOARD_MNT", "EPIC_006_MNT", "S1-MNT"):
        assert forbidden not in dump_c, (forbidden, dump_c)

    # 3. Direct evaluate_reflexes with public+mount:vault sees mount messages, NOT local_private sidecar message
    v_mnt = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:vault"}), viewer_id="mnt")
    ev_mnt = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=v_mnt)
    assert ev_mnt["ok"] is True
    dump_m = json.dumps(ev_mnt)
    assert "TOK_BOARD_PUB" in dump_m
    assert "TOK_BOARD_SC_MNT" in dump_m
    assert "TOK_BOARD_MNT" in dump_m
    assert "TOK_BOARD_SC_LP" not in dump_m
    assert "S2-SIDECAR-LP" not in dump_m


def test_r12_reflex_board_message_without_epic_and_corrupt_sidecar_fail_closed(tmp_path: Path) -> None:
    repo = _make_r12_repo(tmp_path, "r12_reflex_edge")
    # Add board message referencing sidecar card ID with no epic field
    bpath = repo / ".cns-board" / "messages.jsonl"
    existing = bpath.read_text(encoding="utf-8")
    extra_msg = {
        "id": "msg-no-epic",
        "from_agent": "worker-e",
        "to": "@coordinator",
        "kind": "directive",
        "card": "S2-SIDECAR-LP",
        "message": "TOK_BOARD_NO_EPIC_SC_LP hidden",
    }
    bpath.write_text(existing + json.dumps(extra_msg) + "\n", encoding="utf-8")

    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    ev_pub = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=v_pub)
    assert "TOK_BOARD_NO_EPIC_SC_LP" not in json.dumps(ev_pub)

    # Corrupt sidecar -> fail closed on epic/card-tagged board messages (zero leaked events, no crash)
    (repo / ".cns-local" / "storage_scopes_default.json").write_text("{corrupt", encoding="utf-8")
    ev_corrupt = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=v_pub)
    assert ev_corrupt.get("events") == []
    assert "TOK_BOARD_NO_EPIC_SC_LP" not in json.dumps(ev_corrupt)
