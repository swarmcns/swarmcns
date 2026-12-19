"""Regression tests for Verifier Round-13 finding P0-R13-1.

Covers:
1. Legacy ``.eos-local/storage_scopes_default.json`` honored when ``.cns-local/``
   directory already exists (``_dual_read_meta_key``, ``GitPlainStore``,
   ``GET /api/snapshot.json``, ``cns_validate({})``, and ``cns_reflex_status``).
2. Partial migration where BOTH ``.cns-local/storage_scopes_default.json`` and
   ``.eos-local/storage_scopes_default.json`` exist (monotonic narrowing,
   conflicting isolated -> ``local_private``, and ``_cns``/``_eos`` key aliases).
3. Symlinked/corrupt sidecars (either ``.cns-local/`` or ``.eos-local/`` file or
   dir) fail closed in ``GitPlainStore``, ``streams._load_sidecar_scope_map``,
   ``streams.collect_private_board_scope``, and
   ``cns_reflex._load_sidecar_scope_map_readonly``.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_board  # noqa: E402
import cns_mcp  # noqa: E402
import cns_reflex  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402
from test_verifier_r9_v260_a import _invoke_site  # noqa: E402
from test_verifier_r10_v260_a import _make_r10_repo  # noqa: E402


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
    is_error = bool(result.get("isError"))
    content = result.get("content") or []
    payload: dict[str, Any] = {}
    if content and isinstance(content[0], dict):
        raw_txt = str(content[0].get("text") or "")
        try:
            parsed = json.loads(raw_txt)
            if isinstance(parsed, dict):
                payload = parsed
            else:
                payload = {"value": parsed}
        except json.JSONDecodeError:
            payload = {"raw": raw_txt}
    return is_error, payload


def _move_sidecar_to_legacy_eos_local(repo: Path) -> tuple[Path, Path]:
    cns_dir = repo / ".cns-local"
    cns_sc = cns_dir / "storage_scopes_default.json"
    eos_dir = repo / ".eos-local"
    eos_dir.mkdir(parents=True, exist_ok=True)
    eos_sc = eos_dir / "storage_scopes_default.json"
    assert cns_sc.is_file(), "expected _make_r10_repo to create .cns-local/storage_scopes_default.json"
    shutil.move(str(cns_sc), str(eos_sc))
    # Ensure .cns-local/ directory STILL exists alongside legacy .eos-local/ sidecar.
    cns_dir.mkdir(parents=True, exist_ok=True)
    (cns_dir / "marker.txt").write_text("present\n", encoding="utf-8")
    return cns_sc, eos_sc


def _seed_sidecar_board_messages(repo: Path) -> None:
    cns_board.post_message(
        repo,
        from_agent="tester",
        to="@all",
        message="TOK_R13_PUB public note",
        epic="EPIC_001_PUB",
        card="S1-PUB",
        kind="note",
    )
    cns_board.post_message(
        repo,
        from_agent="tester",
        to="@all",
        message="TOK_R13_LP sidecar local_private note",
        epic="EPIC_001_PUB",
        card="S2-SIDECAR-LP",
        kind="note",
    )
    cns_board.post_message(
        repo,
        from_agent="tester",
        to="@all",
        message="TOK_R13_SC sidecar mount vault note",
        epic="EPIC_001_PUB",
        card="S2-SC",
        kind="note",
    )


def test_p0_r13_1_legacy_eos_local_sidecar_honored_with_cns_local_dir_present(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = _make_r10_repo(tmp_path)
    cns_sc, eos_sc = _move_sidecar_to_legacy_eos_local(repo)
    assert not cns_sc.exists()
    assert eos_sc.is_file()
    assert (repo / ".cns-local").is_dir()

    _seed_sidecar_board_messages(repo)

    # 1. _dual_read_meta_key resolves to legacy file when .cns-local/ dir exists without target file.
    resolved_read = cns_storage._dual_read_meta_key(
        ".cns-local/storage_scopes_default.json",
        repo.resolve(),
        for_write=False,
    )
    assert resolved_read == ".eos-local/storage_scopes_default.json"

    # Writes still target canonical .cns-local/ when .cns-local/ exists.
    resolved_write = cns_storage._dual_read_meta_key(
        ".cns-local/storage_scopes_default.json",
        repo.resolve(),
        for_write=True,
    )
    assert resolved_write == ".cns-local/storage_scopes_default.json"

    # 2. GitPlainStore loads legacy sidecar and enforces scopes monotonically.
    store = cns_storage_git.GitPlainStore(repo)
    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(
        viewer_id="lp-no-vault",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    ref_lp = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md")
    ref_sc = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_001_PUB/_cns/work/S2-SC.md")

    assert isinstance(store.read(ref_lp, viewer=v_pub), cns_storage.Locked)
    assert isinstance(store.read(ref_sc, viewer=v_pub), cns_storage.Locked)
    assert isinstance(store.read(ref_lp, viewer=v_lp), cns_storage.Readable)
    assert isinstance(store.read(ref_sc, viewer=v_lp), cns_storage.Locked)

    # 3. streams.collect_private_board_scope & cns_reflex._load_sidecar_scope_map_readonly
    sc_pub = streams.collect_private_board_scope(repo, viewer=v_pub)
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in sc_pub["priv_card_uids"]
    assert "EPIC_001_PUB/S2-SC" in sc_pub["priv_card_uids"]
    sc_ok, sc_map = cns_reflex._load_sidecar_scope_map_readonly(repo)
    assert sc_ok is True
    assert sc_map.get("specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md") == "local_private"
    assert sc_map.get("specs/EPIC_001_PUB/_cns/work/S2-SC.md") == "mount:vault"

    # 4. GET /api/snapshot.json isolates S2-SIDECAR-LP and S2-SC with 0 leaks.
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
    )
    try:
        st_pub, _hdr_pub, body_pub = _invoke_site(
            srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": "public"}
        )
        assert st_pub == 200
        txt_pub = body_pub.decode("utf-8")
        for tok in ("S2-SIDECAR-LP", "S2-SC", "TOK_R13_LP", "TOK_R13_SC"):
            assert tok not in txt_pub, f"GET /api/snapshot.json (public) leaked {tok}"
        assert "S1-PUB" in txt_pub

        st_lp, _hdr_lp, body_lp = _invoke_site(
            srv,
            "GET",
            "/api/snapshot.json",
            headers={"X-CNS-Scopes": "public,repo_private,local_private"},
        )
        assert st_lp == 200
        txt_lp = body_lp.decode("utf-8")
        for tok in ("S2-SC", "TOK_R13_SC"):
            assert tok not in txt_lp, f"GET /api/snapshot.json (lp-no-vault) leaked {tok}"
        assert "S2-SIDECAR-LP" in txt_lp
    finally:
        srv.server_close()

    # 5. MCP cns_validate({}) and cns_reflex_status isolate S2-SIDECAR-LP and S2-SC.
    mcp_pub = cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["public"])
    is_err_val, val_payload = _call_mcp(mcp_pub, "cns_validate", {})
    assert not is_err_val
    val_txt = json.dumps(val_payload)
    for tok in ("S2-SIDECAR-LP", "S2-SC"):
        assert tok not in val_txt, f"cns_validate (public) leaked {tok}"

    is_err_rfx, rfx_payload = _call_mcp(
        mcp_pub, "cns_reflex_status", {"exclude_private": False, "include_events": True}
    )
    assert not is_err_rfx
    rfx_txt = json.dumps(rfx_payload)
    for tok in ("S2-SIDECAR-LP", "S2-SC", "TOK_R13_LP", "TOK_R13_SC"):
        assert tok not in rfx_txt, f"cns_reflex_status (public) leaked {tok}"
    assert "TOK_R13_PUB" in rfx_txt

    mcp_lp = cns_mcp.CnsMcpServer(
        repo, profile="full", allowed_scopes=["public", "repo_private", "local_private"]
    )
    is_err_rfx_lp, rfx_lp_payload = _call_mcp(
        mcp_lp, "cns_reflex_status", {"exclude_private": False, "include_events": True}
    )
    assert not is_err_rfx_lp
    rfx_lp_txt = json.dumps(rfx_lp_payload)
    for tok in ("S2-SC", "TOK_R13_SC"):
        assert tok not in rfx_lp_txt, f"cns_reflex_status (lp-no-vault) leaked {tok}"
    assert "TOK_R13_LP" in rfx_lp_txt


def test_p0_r13_1_partial_migration_merges_both_sidecars_monotonically(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = _make_r10_repo(tmp_path)
    cns_sc = repo / ".cns-local" / "storage_scopes_default.json"
    eos_dir = repo / ".eos-local"
    eos_dir.mkdir(parents=True, exist_ok=True)
    eos_sc = eos_dir / "storage_scopes_default.json"

    # Canonical sidecar attempts to broaden S2-SIDECAR-LP to public and assigns mount:vault to S2-SC.
    cns_sc.write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "public",
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:vault",
                },
            }
        ),
        encoding="utf-8",
    )
    # Legacy sidecar keeps S2-SIDECAR-LP local_private and assigns conflicting mount:other to S2-SC.
    eos_sc.write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "local_private",
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:other",
                    "specs/EPIC_001_PUB/_eos/work/S1-PUB.md": "repo_private",
                },
            }
        ),
        encoding="utf-8",
    )

    store = cns_storage_git.GitPlainStore(repo)
    with store._lock:
        merged = dict(store._load_scope_map_locked())
    assert merged["specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md"] == "local_private"
    # Round-34 fail-closed: conflicting isolated scopes (mount:vault vs mount:other) become _SCOPE_CONFLICT.
    assert merged["specs/EPIC_001_PUB/_cns/work/S2-SC.md"] == cns_storage_git._SCOPE_CONFLICT
    assert merged["specs/EPIC_001_PUB/_eos/work/S1-PUB.md"] == "repo_private"

    # Verify viewers with mount:vault or local_private cannot read conflicting S2-SC.
    v_vault = cns_storage.ViewerContext.create(
        viewer_id="vault-only",
        visible=frozenset({"public", "mount:vault"}),
    )
    ref_sc = cns_storage.ObjRef("git_plain", "default", "specs/EPIC_001_PUB/_cns/work/S2-SC.md")
    res_sc_vault = store.read(ref_sc, viewer=v_vault)
    assert isinstance(res_sc_vault, cns_storage.Locked)
    assert res_sc_vault.reason == "scope_conflict"
    v_lp_only = cns_storage.ViewerContext.create(
        viewer_id="lp-only",
        visible=frozenset({"public", "repo_private", "local_private"}),
    )
    res_sc_lp = store.read(ref_sc, viewer=v_lp_only)
    assert isinstance(res_sc_lp, cns_storage.Locked)
    assert res_sc_lp.reason == "scope_conflict"

    # Verify streams checks both _cns and _eos aliases monotonically.
    sc_pub = streams.collect_private_board_scope(repo, viewer=cns_storage.ViewerContext.public_only())
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in sc_pub["priv_card_uids"]
    assert "EPIC_001_PUB/S2-SC" in sc_pub["priv_card_uids"]
    assert "EPIC_001_PUB/S1-PUB" in sc_pub["priv_card_uids"]
    assert "S1-PUB" in sc_pub["unique_priv_cids"]

    # Verify cns_reflex _narrow_scope_monotonic fails closed with _SCOPE_CONFLICT on incomparable isolated conflicts.
    assert cns_reflex._narrow_scope_monotonic("local_private", "mount:vault") == cns_storage_git._SCOPE_CONFLICT
    assert cns_reflex._narrow_scope_monotonic("mount:vault", "mount:other") == cns_storage_git._SCOPE_CONFLICT
    assert cns_reflex._narrow_scope_monotonic("public", "mount:vault") == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("repo_private", "mount:vault") == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("public", "repo_private") == "repo_private"

    # Updating legacy sidecar invalidates cache and narrows immediately.
    eos_sc.write_text(
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_001_PUB/_cns/work/S2-SIDECAR-LP.md": "local_private",
                    "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:other",
                    "specs/EPIC_001_PUB/_cns/work/S1-PUB.md": "local_private",
                },
            }
        ),
        encoding="utf-8",
    )
    os.utime(eos_sc, (eos_sc.stat().st_atime, eos_sc.stat().st_mtime + 2))
    with store._lock:
        merged_after = dict(store._load_scope_map_locked())
    assert merged_after["specs/EPIC_001_PUB/_cns/work/S1-PUB.md"] == "local_private"


@pytest.mark.parametrize("target_side", ["cns", "eos"])
def test_p0_r13_1_symlinked_sidecar_fails_closed(tmp_path: Path, target_side: str) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = _make_r10_repo(tmp_path)
    _seed_sidecar_board_messages(repo)

    outside = tmp_path / "outside_scopes.json"
    outside.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")

    cns_dir = repo / ".cns-local"
    eos_dir = repo / ".eos-local"
    cns_dir.mkdir(parents=True, exist_ok=True)
    eos_dir.mkdir(parents=True, exist_ok=True)
    cns_sc = cns_dir / "storage_scopes_default.json"
    eos_sc = eos_dir / "storage_scopes_default.json"

    if target_side == "cns":
        if cns_sc.exists() or cns_sc.is_symlink():
            cns_sc.unlink()
        cns_sc.symlink_to(outside)
    else:
        # Leave valid canonical sidecar present to verify a symlinked legacy sidecar STILL fails closed.
        if eos_sc.exists() or eos_sc.is_symlink():
            eos_sc.unlink()
        eos_sc.symlink_to(outside)

    # 1. GitPlainStore rejects symlinked sidecar.
    store = cns_storage_git.GitPlainStore(repo)
    with pytest.raises(cns_storage.PathEscapeError):
        with store._lock:
            store._load_scope_map_locked()

    # 2. streams._load_sidecar_scope_map raises (never returns {}).
    with pytest.raises(cns_storage.PathEscapeError):
        streams._load_sidecar_scope_map(repo)

    # 3. streams.collect_private_board_scope fails closed for public AND local_cli viewers.
    sc_pub = streams.collect_private_board_scope(repo, viewer=cns_storage.ViewerContext.public_only())
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in sc_pub["priv_card_uids"]
    assert "EPIC_001_PUB/S2-SC" in sc_pub["priv_card_uids"]
    assert "EPIC_001_PUB" in sc_pub["priv_epic_names"]

    sc_cli = streams.collect_private_board_scope(repo, viewer=cns_storage.ViewerContext.local_cli())
    assert "EPIC_001_PUB/S2-SC" in sc_cli["priv_card_uids"]

    # 4. cns_reflex._load_sidecar_scope_map_readonly fails closed -> (False, {})
    ok, smap = cns_reflex._load_sidecar_scope_map_readonly(repo)
    assert ok is False
    assert smap == {}

    mcp_pub = cns_mcp.CnsMcpServer(repo, profile="readonly", allowed_scopes=["public"])
    is_err_rfx, rfx_payload = _call_mcp(
        mcp_pub, "cns_reflex_status", {"exclude_private": False, "include_events": True}
    )
    # Failing closed may either return isError=True (PathEscapeError/StorageError)
    # or return an ok payload with all scoped messages suppressed; either way 0 leaks.
    assert is_err_rfx or isinstance(rfx_payload, dict)
    rfx_txt = json.dumps(rfx_payload)
    for tok in ("TOK_R13_LP", "TOK_R13_SC", "S2-SIDECAR-LP", "S2-SC"):
        assert tok not in rfx_txt, f"cns_reflex_status leaked {tok} with symlinked {target_side} sidecar"


@pytest.mark.parametrize("target_side", ["cns", "eos"])
def test_p0_r13_1_corrupt_sidecar_json_fails_closed(tmp_path: Path, target_side: str) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = _make_r10_repo(tmp_path)
    eos_dir = repo / ".eos-local"
    eos_dir.mkdir(parents=True, exist_ok=True)
    target = (
        repo / ".cns-local" / "storage_scopes_default.json"
        if target_side == "cns"
        else eos_dir / "storage_scopes_default.json"
    )
    target.write_text("{not valid json", encoding="utf-8")

    store = cns_storage_git.GitPlainStore(repo)
    with pytest.raises(cns_storage.StorageError):
        with store._lock:
            store._load_scope_map_locked()

    with pytest.raises(cns_storage.StorageError):
        streams._load_sidecar_scope_map(repo)

    sc_pub = streams.collect_private_board_scope(repo, viewer=cns_storage.ViewerContext.public_only())
    assert "EPIC_001_PUB/S2-SIDECAR-LP" in sc_pub["priv_card_uids"]
    assert "EPIC_001_PUB/S2-SC" in sc_pub["priv_card_uids"]

    ok, smap = cns_reflex._load_sidecar_scope_map_readonly(repo)
    assert ok is False
    assert smap == {}
