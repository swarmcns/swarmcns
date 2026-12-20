"""Regression tests for Verifier Round-17 finding P1-R17-1 part 1 (cns_mcp & cns_storage_git)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(FW), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_mcp  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
from test_verifier_r9_v260_a import _write_card, _write_epic  # noqa: E402
from test_verifier_r12_v260_b import (  # noqa: E402
    _call_tool,
    _make_r12_b_repo,
    _read_resource as _read_resource_json,
)


def _read_resource(server: cns_mcp.CnsMcpServer, uri: str) -> str:
    return json.dumps(_read_resource_json(server, uri, exclude_private=False))


def _write_sidecar(repo: Path, dotdir: str, mapping: dict[str, str]) -> Path:
    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(json.dumps({"version": 1, "scopes": mapping}), encoding="utf-8")
    return sc_path


def _add_pb2_epic_with_cards(repo: Path) -> Path:
    pb2_ep = repo / "specs" / "EPIC_004_PB2"
    _write_epic(pb2_ep, "EPIC_004_PB2")
    _write_card(
        pb2_ep,
        "S1-PUB2",
        "PB2ReadySecretCard",
        status="todo",
        body="PB2_READY_SENTINEL_TOKEN for cross-mount meet verification.",
    )
    _write_card(
        pb2_ep,
        "S2-CLM",
        "PB2ClaimedSecretCard",
        status="in_progress",
        body="PB2_CLAIMED_SENTINEL_TOKEN for active-scope verification.",
    )
    # Mark S2-CLM as claimed and done-checkable for cns://active-scope.
    s2_path = pb2_ep / "_cns" / "work" / "S2-CLM.md"
    txt = s2_path.read_text(encoding="utf-8")
    txt = txt.replace("status: in_progress", "status: in_progress\nclaimed_by: worker-pb2\nowns_paths:\n  - src/pb2_secret.py")
    s2_path.write_text(txt, encoding="utf-8")
    return pb2_ep


def test_p1_r17_1_derive_effective_card_scope_sidecar_and_fail_closed(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    pb2_ep = _add_pb2_epic_with_cards(repo)

    import epic as epic_mod

    ep_obj = epic_mod.load_epic(pb2_ep)
    card_obj = epic_mod.parse_card(pb2_ep / "_cns" / "work" / "S1-PUB2.md")

    # Fail closed immediately to _SCOPE_CONFLICT when sidecar_ok=False (Round-40).
    assert (
        cns_mcp._derive_effective_card_scope(
            card_obj.meta,
            "public",
            sidecar_ok=False,
        )
        == cns_mcp._SCOPE_CONFLICT
    )

    # Round-34 fail-closed: epic sidecar mount:vault + card sidecar mount:vault_b -> _SCOPE_CONFLICT.
    _write_sidecar(
        repo,
        ".cns-local",
        {
            "specs/EPIC_004_PB2/_cns/EPIC.md": "mount:vault",
            "specs/EPIC_004_PB2/_cns/work/S1-PUB2.md": "mount:vault_b",
        },
    )
    assert (
        cns_mcp._derive_effective_card_scope(
            card_obj.meta,
            "mount:vault",
            repo_root=repo,
            ep=ep_obj,
            card_id="S1-PUB2",
            card=card_obj,
        )
        == cns_mcp._SCOPE_CONFLICT
    )

    # Corrupt sidecar fails closed to _SCOPE_CONFLICT when repo_root is passed (Round-40).
    (repo / ".cns-local" / "storage_scopes_default.json").write_text("{bad json", encoding="utf-8")
    assert (
        cns_mcp._derive_effective_card_scope(
            card_obj.meta,
            "public",
            repo_root=repo,
            ep=ep_obj,
            card_id="S1-PUB2",
            card=card_obj,
        )
        == cns_mcp._SCOPE_CONFLICT
    )


def test_p1_r17_1_mnt_card_narrowed_via_write_cas_hidden_across_mcp_surfaces(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    mnt_card_rel = "specs/EPIC_006_MNT/_cns/work/S1-MNT.md"
    mnt_card_path = repo / mnt_card_rel

    # Make S1-MNT a ready card (`status: todo`) and claimed-able metadata without broadening scope.
    raw_txt = mnt_card_path.read_text(encoding="utf-8")
    raw_txt = raw_txt.replace("status: done", "status: todo")
    if "VaultMountCard" not in raw_txt:
        raw_txt = raw_txt.replace("title:", "title: VaultMountCard #", 1)
    if "claimed_by:" not in raw_txt:
        raw_txt = raw_txt.replace("status: todo", "status: todo\nclaimed_by: worker-mnt", 1)
    mnt_card_path.write_text(raw_txt, encoding="utf-8")

    # Narrow S1-MNT (ready) and S2-MNT (claimed) via GitPlainStore.write_cas(..., scope_id="mount:vault_b")
    # on top of EPIC_006_MNT (mount:vault).
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_card(
        mnt_ep,
        "S2-MNT",
        "VaultMountClaimedCard",
        status="in_progress",
        body="MNT_CLAIMED_SENTINEL_TOKEN for active-scope cross-mount isolation.",
    )
    mnt_s2_rel = "specs/EPIC_006_MNT/_cns/work/S2-MNT.md"
    mnt_s2_path = repo / mnt_s2_rel
    s2_txt = mnt_s2_path.read_text(encoding="utf-8")
    s2_txt = s2_txt.replace(
        "status: in_progress",
        "status: in_progress\nclaimed_by: worker-mnt\nowns_paths:\n  - src/mnt_secret.py",
        1,
    )
    mnt_s2_path.write_text(s2_txt, encoding="utf-8")

    store = cns_storage_git.GitPlainStore(repo)
    ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=mnt_card_rel)
    store.write_cas(
        ref,
        mnt_card_path.read_bytes(),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault_b",
    )
    ref_s2 = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=mnt_s2_rel)
    store.write_cas(
        ref_s2,
        mnt_s2_path.read_bytes(),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault_b",
    )

    for hidden_scopes in (
        ["public"],
        ["public", "mount:vault"],
        ["public", "mount:vault_b"],
        ["public", "mount:vault", "mount:vault_b"],
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=hidden_scopes)

        # cns://proof-packets
        pp_text = _read_resource(srv, "cns://proof-packets")
        assert "S1-MNT" not in pp_text, (hidden_scopes, pp_text)
        assert "S2-MNT" not in pp_text, (hidden_scopes, pp_text)
        assert "VaultMountCard" not in pp_text, (hidden_scopes, pp_text)
        assert "VaultMountClaimedCard" not in pp_text, (hidden_scopes, pp_text)

        # cns_ready
        is_err_rd, rd_pay = _call_tool(srv, "cns_ready", {"exclude_private": False})
        assert not is_err_rd, rd_pay
        rd_text = json.dumps(rd_pay)
        assert "S1-MNT" not in rd_text, (hidden_scopes, rd_text)
        assert "VaultMountCard" not in rd_text, (hidden_scopes, rd_text)

        # cns_worktree_status (direct card_id AND repo-wide listing)
        is_err_wt, wt_pay = _call_tool(
            srv,
            "cns_worktree_status",
            {"epic": "EPIC_006_MNT", "card_id": "S1-MNT", "exclude_private": False},
        )
        assert is_err_wt, (hidden_scopes, wt_pay)
        assert "VaultMountCard" not in json.dumps(wt_pay)

        is_err_wt_all, wt_all_pay = _call_tool(
            srv,
            "cns_list_worktrees",
            {"exclude_private": False},
        )
        assert not is_err_wt_all, wt_all_pay
        assert "S1-MNT" not in json.dumps(wt_all_pay)
        assert "VaultMountCard" not in json.dumps(wt_all_pay)

        # cns://active-scope
        as_text = _read_resource(srv, "cns://active-scope")
        assert "S1-MNT" not in as_text, (hidden_scopes, as_text)
        assert "S2-MNT" not in as_text, (hidden_scopes, as_text)
        assert "src/mnt_secret.py" not in as_text, (hidden_scopes, as_text)
        assert "VaultMountCard" not in as_text, (hidden_scopes, as_text)

        # Card lifecycle tool (cns_card_status)
        is_err_cs, cs_pay = _call_tool(
            srv,
            "cns_card_status",
            {"epic": "EPIC_006_MNT", "card_id": "S1-MNT", "status": "in_progress", "exclude_private": False},
        )
        assert is_err_cs, (hidden_scopes, cs_pay)
        assert "VaultMountCard" not in json.dumps(cs_pay)

    # Round-34 fail-closed: conflicting cross-mount scopes remain hidden even from local_private + both mounts.
    srv_all = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        allowed_scopes=["public", "repo_private", "local_private", "mount:vault", "mount:vault_b"],
    )
    pp_all = _read_resource(srv_all, "cns://proof-packets")
    assert "S1-MNT" not in pp_all
    as_all = _read_resource(srv_all, "cns://active-scope")
    assert "S2-MNT" not in as_all


def test_p1_r17_1_pb2_epic_and_card_sidecar_meet_hidden_without_local_private(tmp_path: Path) -> None:
    repo = _make_r12_b_repo(tmp_path)
    _add_pb2_epic_with_cards(repo)

    _write_sidecar(
        repo,
        ".cns-local",
        {
            "specs/EPIC_004_PB2/_cns/EPIC.md": "mount:vault",
            "specs/EPIC_004_PB2/_cns/work/S1-PUB2.md": "mount:vault_b",
            "specs/EPIC_004_PB2/_cns/work/S2-CLM.md": "mount:vault_b",
        },
    )

    # Without local_private, even granting BOTH mount:vault AND mount:vault_b must hide both cards.
    for scopes in (
        ["public"],
        ["public", "mount:vault"],
        ["public", "mount:vault_b"],
        ["public", "mount:vault", "mount:vault_b"],
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)

        pp_text = _read_resource(srv, "cns://proof-packets")
        assert "S1-PUB2" not in pp_text, (scopes, pp_text)
        assert "S2-CLM" not in pp_text, (scopes, pp_text)
        assert "PB2ReadySecretCard" not in pp_text, (scopes, pp_text)
        assert "PB2ClaimedSecretCard" not in pp_text, (scopes, pp_text)

        as_text = _read_resource(srv, "cns://active-scope")
        assert "S1-PUB2" not in as_text, (scopes, as_text)
        assert "S2-CLM" not in as_text, (scopes, as_text)
        assert "src/pb2_secret.py" not in as_text, (scopes, as_text)

        is_err_rd, rd_pay = _call_tool(srv, "cns_ready", {"exclude_private": False})
        assert not is_err_rd, rd_pay
        rd_text = json.dumps(rd_pay)
        assert "S1-PUB2" not in rd_text, (scopes, rd_text)
        assert "S2-CLM" not in rd_text, (scopes, rd_text)
        assert "PB2ReadySecretCard" not in rd_text, (scopes, rd_text)

    # Round-34 fail-closed: conflicting epic/card sidecar scopes stay hidden even with local_private + both mounts.
    srv_lp = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        allowed_scopes=["public", "repo_private", "local_private", "mount:vault", "mount:vault_b"],
    )
    assert "S1-PUB2" not in _read_resource(srv_lp, "cns://proof-packets")
    assert "S2-CLM" not in _read_resource(srv_lp, "cns://active-scope")
    is_err_rd_lp, rd_lp = _call_tool(srv_lp, "cns_ready", {"exclude_private": False})
    assert not is_err_rd_lp, rd_lp
    assert "S1-PUB2" not in json.dumps(rd_lp)


@pytest.mark.parametrize("dotdir", [".cns-local", ".eos-local"])
@pytest.mark.parametrize(
    "epic_key",
    [
        "specs/EPIC_004_PB2/_cns/EPIC.md",
        "specs/EPIC_004_PB2/_eos/EPIC.md",
        "specs/EPIC_004_PB2",
    ],
)
def test_p1_r17_1_git_plain_infer_parent_epic_scope_honors_sidecar_floor(
    tmp_path: Path,
    dotdir: str,
    epic_key: str,
) -> None:
    repo = tmp_path / "clean_repo"
    repo.mkdir(parents=True, exist_ok=True)
    _add_pb2_epic_with_cards(repo)

    store = cns_storage_git.GitPlainStore(repo)
    card_key = "specs/EPIC_004_PB2/_cns/work/S1-PUB2.md"

    # Fast path when no sidecar exists: public epic yields None and does not create dotdir.
    assert store._infer_parent_epic_scope(card_key) is None
    assert not (repo / ".cns-local").exists()
    assert not (repo / ".eos-local").exists()

    # Single sidecar entry narrows inferred parent epic scope to mount:vault.
    _write_sidecar(repo, dotdir, {epic_key: "mount:vault"})
    assert store._infer_parent_epic_scope(card_key) == "mount:vault"

    # Round-34 fail-closed: merging the sibling dotdir with a distinct isolated scope yields _SCOPE_CONFLICT.
    other_dotdir = ".eos-local" if dotdir == ".cns-local" else ".cns-local"
    _write_sidecar(repo, other_dotdir, {"specs/EPIC_004_PB2": "mount:vault_b"})
    assert store._infer_parent_epic_scope(card_key) == cns_storage_git._SCOPE_CONFLICT

    # Reading the card via GitPlainStore enforces fail-closed scope_conflict for all viewers including local_private.
    card_ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=card_key)
    for viewer_id, vis in (
        ("both_mounts", frozenset({"public", "mount:vault", "mount:vault_b"})),
        ("lp_and_both", frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:vault_b"})),
    ):
        v_chk = cns_storage.ViewerContext.create(
            viewer_id,
            visible=vis,
            is_static_export=False,
            multi_user=False,
        )
        read_res = store.read(card_ref, viewer=v_chk)
        assert isinstance(read_res, cns_storage.Locked)
        assert read_res.scope_id == "local_private"
        assert read_res.reason == "scope_conflict"
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_storage.unwrap_readable(read_res)


@pytest.mark.parametrize("dotdir", [".cns-local", ".eos-local"])
@pytest.mark.parametrize("fault_kind", ["corrupt", "symlink"])
def test_p1_r17_1_git_plain_infer_parent_epic_scope_fails_closed(
    tmp_path: Path,
    dotdir: str,
    fault_kind: str,
) -> None:
    repo = _make_r12_b_repo(tmp_path)
    _add_pb2_epic_with_cards(repo)

    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    if sc_path.exists() or sc_path.is_symlink():
        sc_path.unlink()
    if fault_kind == "corrupt":
        sc_path.write_text("{invalid json", encoding="utf-8")
    else:
        outside = tmp_path / "ext_sidecar.json"
        outside.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")
        os.symlink(outside, sc_path)

    store = cns_storage_git.GitPlainStore(repo)
    with pytest.raises((cns_storage.StorageError, cns_storage.PathEscapeError)):
        store._infer_parent_epic_scope("specs/EPIC_004_PB2/_cns/work/S1-PUB2.md")
