"""Regression tests for Verifier Round-9 finding P1-R9-2.

Covers:
1. MCP ``cns_bulk_preview`` on ``storage.default_backend: sqlite_local`` with
   ``allowed_scopes=["public", "repo_private"]`` and ``include_private=True``:
   when a public epic (``EPIC_001_PUB``) contains ONLY a ``local_private`` card
   (``S1-ONLY-LP``) alongside a ``repo_private`` stream epic (``EPIC_002_STR`` /
   ``S1-STR``), ``cns_bulk_preview`` succeeds (``isError=False``), matches
   ``EPIC_002_STR/S1-STR``, omits ``S1-ONLY-LP``, and never leaks ``S1-ONLY-LP``.
2. MCP ``cns_backlog_hygiene`` on the same ``sqlite_local`` repo with
   ``allowed_scopes=["public", "repo_private"]`` and ``include_private=True``
   succeeds, includes ``EPIC_002_STR`` / ``S1-STR`` in the private partition,
   and never leaks ``S1-ONLY-LP``.
3. Direct ``cns_bulk.run_bulk_card_operation(..., all_epics=True,
   include_private=False, viewer=rp_viewer, add_tags=["t"])`` on ``sqlite_local``
   skips the locked ``local_private`` card and matches ``EPIC_002_STR/S1-STR``
   without raising ``ArtifactLockedError``.
4. ``cns_mcp._scrub_private_error_text`` redacts ANY ``cns://`` URI (including
   public-epic card URIs such as
   ``cns://sqlite_local/default/specs/EPIC_001_PUB/_cns/work/S1-ONLY-LP.md``)
   to ``cns://<redacted>`` while preserving surrounding punctuation/text.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
if str(FW) not in sys.path:
    sys.path.insert(0, str(FW))

import cns_bulk  # noqa: E402
import cns_mcp  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_sqlite_r9_repo(tmp_path: Path) -> Path:
    """Create a sqlite_local repo with EPIC_001_PUB (only local_private card) and EPIC_002_STR (repo_private)."""
    repo = tmp_path / "r9_sqlite_bulk"
    (repo / "cns").mkdir(parents=True)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    os.chmod(repo / ".cns-local", 0o700)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\ninternal/private/\n", encoding="utf-8")
    cfg: dict[str, Any] = {
        "repo_id": "r9_sqlite_bulk",
        "privacy": {"repo_posture": "private_team"},
        "storage": {"default_backend": "sqlite_local"},
        "streams": [
            {
                "id": "team_stream",
                "kind": "epics_dir",
                "path": "specs/team",
                "visibility": "repo_private",
            }
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md", ".gitignore", "cns/cns_repo_config.yaml"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    # Create BOTH POSIX files (to trigger cns_bulk disk-probe if include_private=True)
    # and mirrored SQLite rows with explicit scopes.
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    (pub_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    pub_epic_text = "---\nid: EPIC_001_PUB\ntitle: Public Epic\nstatus: active\nvisibility: public\n---\n\n# EPIC_001_PUB\n"
    (pub_ep / "_cns" / "EPIC.md").write_text(pub_epic_text, encoding="utf-8")
    lp_card_text = (
        "---\n"
        "id: S1-ONLY-LP\n"
        "title: TopSecretOnlyLocalPrivate\n"
        "stage: S1\n"
        "status: todo\n"
        "risk: low\n"
        "estimated_effort: S\n"
        "private: true\n"
        "visibility: local_private\n"
        "---\n\n"
        "LP_ONLY_SENTINEL_R9\n"
    )
    (pub_ep / "_cns" / "work" / "S1-ONLY-LP.md").write_text(lp_card_text, encoding="utf-8")

    str_ep = repo / "specs" / "team" / "EPIC_002_STR"
    (str_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    str_epic_text = "---\nid: EPIC_002_STR\ntitle: Stream Epic\nstatus: active\n---\n\n# EPIC_002_STR\n"
    (str_ep / "_cns" / "EPIC.md").write_text(str_epic_text, encoding="utf-8")
    str_card_text = (
        "---\n"
        "id: S1-STR\n"
        "title: TeamStreamRepoPrivateCard\n"
        "stage: S1\n"
        "status: todo\n"
        "risk: low\n"
        "estimated_effort: S\n"
        "---\n\n"
        "STR_RP_SENTINEL_R9\n"
    )
    (str_ep / "_cns" / "work" / "S1-STR.md").write_text(str_card_text, encoding="utf-8")

    store = cns_storage.StoreRegistry.for_repo(repo).get_provider()
    assert store.capabilities().posix_path_backed is False

    for key, text, scope_id in (
        ("specs/EPIC_001_PUB/_cns/EPIC.md", pub_epic_text, cns_storage.SCOPE_PUBLIC),
        ("specs/EPIC_001_PUB/_cns/work/S1-ONLY-LP.md", lp_card_text, cns_storage.SCOPE_LOCAL_PRIVATE),
        ("specs/team/EPIC_002_STR/_cns/EPIC.md", str_epic_text, cns_storage.SCOPE_REPO_PRIVATE),
        ("specs/team/EPIC_002_STR/_cns/work/S1-STR.md", str_card_text, cns_storage.SCOPE_REPO_PRIVATE),
    ):
        ref = store.ref_for(key) if hasattr(store, "ref_for") else cns_storage.ObjRef(
            backend="sqlite_local",
            mount="default",
            logical_key=key,
        )
        store.write_cas(
            ref,
            text,
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=scope_id,
        )
    return repo


def _call_mcp(server: cns_mcp.CnsMcpServer, tool: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    resp = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
    )
    assert resp is not None
    res = resp.get("result") or {}
    is_err = bool(res.get("isError"))
    content = res.get("content") or []
    txt = content[0]["text"] if content else "{}"
    try:
        payload = json.loads(txt)
    except json.JSONDecodeError:
        payload = {"error": txt}
    return is_err, payload


def test_p1_r9_2_mcp_bulk_preview_and_hygiene_on_sqlite_local(tmp_path: Path) -> None:
    repo = _init_sqlite_r9_repo(tmp_path)
    rp_srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=["public", "repo_private"])

    # 1. cns_bulk_preview with include_private=True, exclude_private=False MUST succeed
    #    without ArtifactLockedError, match S1-STR, and never leak S1-ONLY-LP.
    is_err, bulk = _call_mcp(
        rp_srv,
        "cns_bulk_preview",
        {"all_epics": True, "include_private": True, "exclude_private": False, "add_tags": ["t"]},
    )
    assert is_err is False, f"unexpected MCP error: {bulk}"
    bulk_dump = json.dumps(bulk)
    matched_uids = {c.get("uid") for c in bulk.get("matched_cards") or []}
    assert matched_uids == {"EPIC_002_STR/S1-STR"}
    assert "S1-ONLY-LP" not in bulk_dump
    assert "LP_ONLY_SENTINEL_R9" not in bulk_dump
    assert "TopSecretOnlyLocalPrivate" not in bulk_dump

    # 2. cns_backlog_hygiene on sqlite_local with include_private=True, exclude_private=False
    #    MUST succeed, include EPIC_002_STR in private partition, and never leak S1-ONLY-LP.
    is_err, hyg = _call_mcp(
        rp_srv,
        "cns_backlog_hygiene",
        {"include_private": True, "exclude_private": False},
    )
    assert is_err is False, f"unexpected MCP error: {hyg}"
    hyg_dump = json.dumps(hyg)
    assert "EPIC_002_STR" in hyg_dump
    assert hyg["private_summary"]["total_cards"] == 1
    assert "S1-ONLY-LP" not in hyg_dump
    assert "LP_ONLY_SENTINEL_R9" not in hyg_dump
    assert "TopSecretOnlyLocalPrivate" not in hyg_dump

    # 3. Direct cns_bulk.run_bulk_card_operation with include_private=False and repo_private viewer
    #    MUST skip the locked local_private card and match S1-STR without raising ArtifactLockedError.
    rp_viewer = cns_storage.ViewerContext(
        viewer_id="rp-test",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}),
    )
    direct = cns_bulk.run_bulk_card_operation(
        repo,
        all_epics=True,
        include_private=False,
        viewer=rp_viewer,
        add_tags=["t"],
        apply=False,
        epic_mod=epic_mod,
    )
    direct_uids = {c.get("uid") for c in direct.get("matched_cards") or []}
    assert direct_uids == {"EPIC_002_STR/S1-STR"}
    direct_dump = json.dumps(direct)
    assert "S1-ONLY-LP" not in direct_dump
    assert "LP_ONLY_SENTINEL_R9" not in direct_dump

    # 4. _scrub_private_error_text MUST redact ALL cns:// URIs (including public-epic card URIs).
    raw_err = (
        "Artifact cns://sqlite_local/default/specs/EPIC_001_PUB/_cns/work/S1-ONLY-LP.md "
        "is locked (scope=local_private)"
    )
    scrubbed = cns_mcp._scrub_private_error_text(rp_srv, raw_err)
    assert "cns://<redacted>" in scrubbed
    assert "S1-ONLY-LP" not in scrubbed
    assert "cns://sqlite_local" not in scrubbed

    # Also verify trailing punctuation is preserved when redacting URIs.
    raw_paren = "Ref=(cns://sqlite_local/default/specs/EPIC_001_PUB/_cns/work/S1-ONLY-LP.md);"
    scrubbed_paren = cns_mcp._scrub_private_error_text(rp_srv, raw_paren)
    assert scrubbed_paren == "Ref=(cns://<redacted>);"
