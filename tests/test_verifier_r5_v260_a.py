"""Regression tests for Verifier Round-5 findings P0-R5-1 and P1-R5-1."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
if str(FW) not in sys.path:
    sys.path.insert(0, str(FW))

import cns_mcp  # noqa: E402
import cns_storage  # noqa: E402
import streams as streams_mod  # noqa: E402


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _write_epic(ep_dir: Path, epic_id: str, *, extra_meta: dict | None = None) -> None:
    meta_dir = ep_dir / "_cns"
    (meta_dir / "work").mkdir(parents=True, exist_ok=True)
    meta: dict = {"id": epic_id, "title": epic_id, "status": "active"}
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    (meta_dir / "EPIC.md").write_text(f"---\n{fm}\n---\n\n# {epic_id}\n", encoding="utf-8")


def _write_card(
    ep_dir: Path,
    card_id: str,
    title: str,
    *,
    status: str = "todo",
    body: str = "Card body.",
    extra_meta: dict | None = None,
) -> Path:
    work = ep_dir / "_cns" / "work"
    work.mkdir(parents=True, exist_ok=True)
    meta: dict = {
        "id": card_id,
        "title": title,
        "stage": "S1",
        "status": status,
        "owner": None,
        "depends_on": [],
        "decisions": [],
        "spec": [],
        "evidence": [],
        "tags": [],
        "created": "2026-12-19",
        "updated": "2026-12-19 02:00",
    }
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    path = work / f"{card_id}.md"
    path.write_text(f"---\n{fm}\n---\n\n# {card_id} — {title}\n\n{body}\n", encoding="utf-8")
    return path


def _call_mcp(server: cns_mcp.CnsMcpServer, tool_name: str, arguments: dict) -> tuple[bool, dict]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
    )
    res = resp.get("result") or {}
    is_err = bool(res.get("isError"))
    content = res.get("content") or []
    txt = content[0]["text"] if content else "{}"
    return is_err, json.loads(txt)


def test_p0_r5_1_and_p1_r5_1_worktrees_mixed_and_clean_scopes(tmp_path: Path) -> None:
    repo = tmp_path / "r5_wt_repo"
    (repo / "cns").mkdir(parents=True)
    vault_dir = tmp_path / "vault_mount"
    vault_dir.mkdir(parents=True)
    cfg = {
        "repo_id": "r5_wt_repo",
        "privacy": {"repo_posture": "public"},
        "storage": {
            "mounts": {
                "vault": {
                    "backend": "git_plain",
                    "path": str(vault_dir),
                    "default_scope": "mount:vault",
                }
            }
        },
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8"
    )
    _init_git_repo(repo)

    ep_rp = repo / "specs" / "EPIC_002_RPR"
    _write_epic(ep_rp, "EPIC_002_RPR", extra_meta={"visibility": "repo_private"})
    ep_vault = repo / "specs" / "EPIC_003_VLT"
    _write_epic(ep_vault, "EPIC_003_VLT", extra_meta={"scope_id": "mount:vault"})
    ep_secret = repo / "internal" / "private" / "EPIC_SECRET_ACQ"
    _write_epic(
        ep_secret,
        "EPIC_SECRET_ACQ",
        extra_meta={"visibility": "local_private", "private": True},
    )

    wt_rp_mix = tmp_path / "wt_EPIC_SECRET_ACQ"
    wt_rp_clean = tmp_path / "wt_team_clean"
    wt_rp_dirty = tmp_path / "wt_team_dirty_lp"
    wt_vault_clean = tmp_path / "wt_vault_clean"
    wt_vault_mix = tmp_path / "wt_vault_mix_lp"
    for wt_path, br_name in (
        (wt_rp_mix, "feat/EPIC_SECRET_ACQ-leak"),
        (wt_rp_clean, "feat/team-ok"),
        (wt_rp_dirty, "feat/team-dirty-neutral"),
        (wt_vault_clean, "feat/vault-ok"),
        (wt_vault_mix, "feat/EPIC_SECRET_ACQ-vault"),
    ):
        subprocess.run(
            ["git", "worktree", "add", "-b", br_name, str(wt_path)],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    # Dirty local_private file inside wt_rp_dirty
    dirty_card = (
        wt_rp_dirty / "internal" / "private" / "EPIC_SECRET_ACQ" / "_cns" / "work" / "S9-LEAK.md"
    )
    dirty_card.parent.mkdir(parents=True, exist_ok=True)
    dirty_card.write_text("---\nid: S9-LEAK\n---\n", encoding="utf-8")

    # Mixed repo_private card bound to local_private path/branch (closed)
    _write_card(
        ep_rp,
        "S1-MIX",
        "MixedRepoPrivCard",
        status="done",
        extra_meta={
            "scope_id": "repo_private",
            "branch": "feat/EPIC_SECRET_ACQ-leak",
            "worktree": str(wt_rp_mix),
        },
    )
    # Repo_private card bound to clean-named worktree with dirty local_private file (closed)
    _write_card(
        ep_rp,
        "S3-DIRTY",
        "DirtyMixedRepoPrivCard",
        status="done",
        extra_meta={
            "scope_id": "repo_private",
            "branch": "feat/team-dirty-neutral",
            "worktree": str(wt_rp_dirty),
        },
    )
    # Clean repo_private card bound to clean repo_private worktree (closed)
    _write_card(
        ep_rp,
        "S2-TEAM",
        "CleanTeamCard",
        status="done",
        extra_meta={
            "scope_id": "repo_private",
            "branch": "feat/team-ok",
            "worktree": str(wt_rp_clean),
        },
    )
    # Clean mount:vault card bound to clean mount:vault worktree
    _write_card(
        ep_vault,
        "S1-VLT",
        "CleanVaultCard",
        status="in_progress",
        extra_meta={
            "scope_id": "mount:vault",
            "branch": "feat/vault-ok",
            "worktree": str(wt_vault_clean),
        },
    )
    # Mixed mount:vault card bound to local_private path/branch (closed)
    _write_card(
        ep_vault,
        "S2-VMIX",
        "MixedVaultCard",
        status="done",
        extra_meta={
            "scope_id": "mount:vault",
            "branch": "feat/EPIC_SECRET_ACQ-vault",
            "worktree": str(wt_vault_mix),
        },
    )

    cos_team = cns_mcp.CnsMcpServer(
        repo, profile="cos", agent="team-cos", allowed_scopes=["public", "repo_private"]
    )
    cos_vault = cns_mcp.CnsMcpServer(
        repo, profile="cos", agent="vault-cos", allowed_scopes=["public", "mount:vault"]
    )

    # 1. cns_list_worktrees for ["public", "repo_private"]:
    #    - Clean repo_private worktree IS visible & unredacted
    #    - Mixed repo_private worktrees (path/branch and dirty_eos_files) ARE redacted
    #    - Isolated mount:vault worktrees ARE hidden
    err_ls_t, ls_team = _call_mcp(cos_team, "cns_list_worktrees", {})
    assert err_ls_t is False, ls_team
    ls_team_txt = json.dumps(ls_team)
    assert "wt_team_clean" in ls_team_txt
    assert "feat/team-ok" in ls_team_txt
    assert "S2-TEAM" in ls_team_txt
    for secret in (
        "EPIC_SECRET_ACQ",
        "wt_EPIC_SECRET_ACQ",
        "feat/EPIC_SECRET_ACQ-leak",
        "wt_team_dirty_lp",
        "S9-LEAK",
        "wt_vault_clean",
        "wt_vault_mix_lp",
        "S1-VLT",
        "S2-VMIX",
    ):
        assert secret not in ls_team_txt, f"Leaked {secret!r} to team list_worktrees: {ls_team_txt}"

    # 2. cns_list_worktrees for ["public", "mount:vault"]:
    #    - Clean mount:vault worktree IS visible & unredacted
    #    - Mixed mount:vault worktree (with local_private marker) IS hidden
    err_ls_v, ls_vault = _call_mcp(cos_vault, "cns_list_worktrees", {})
    assert err_ls_v is False, ls_vault
    ls_vault_txt = json.dumps(ls_vault)
    assert "wt_vault_clean" in ls_vault_txt
    assert "feat/vault-ok" in ls_vault_txt
    assert "S1-VLT" in ls_vault_txt
    for secret in ("EPIC_SECRET_ACQ", "wt_vault_mix_lp", "S2-VMIX", "wt_team_clean", "S2-TEAM"):
        assert secret not in ls_vault_txt, f"Leaked {secret!r} to vault list_worktrees: {ls_vault_txt}"

    # 3. cns_worktree_status for clean partial-scope worktrees SUCCEEDS
    err_st_t, st_team = _call_mcp(
        cos_team, "cns_worktree_status", {"epic": "EPIC_002_RPR", "card_id": "S2-TEAM"}
    )
    assert err_st_t is False, st_team
    assert st_team.get("branch") == "feat/team-ok"
    assert "wt_team_clean" in str(st_team.get("worktree") or "")

    err_st_v, st_vault = _call_mcp(
        cos_vault, "cns_worktree_status", {"epic": "EPIC_003_VLT", "card_id": "S1-VLT"}
    )
    assert err_st_v is False, st_vault
    assert st_vault.get("branch") == "feat/vault-ok"
    assert "wt_vault_clean" in str(st_vault.get("worktree") or "")

    # 4. cns_worktree_status on mixed-scope repo_private & mount:vault worktrees NEVER leaks
    for q_args in (
        {"worktree": str(wt_rp_mix)},
        {"epic": "EPIC_002_RPR", "card_id": "S1-MIX"},
        {"worktree": str(wt_rp_dirty)},
        {"epic": "EPIC_002_RPR", "card_id": "S3-DIRTY"},
    ):
        err_m, res_m = _call_mcp(cos_team, "cns_worktree_status", q_args)
        assert err_m is False, res_m
        txt_m = json.dumps(res_m)
        for secret in ("EPIC_SECRET_ACQ", "wt_EPIC_SECRET_ACQ", "wt_team_dirty_lp", "S9-LEAK"):
            assert secret not in txt_m, f"Leaked {secret!r} in worktree_status({q_args}): {txt_m}"
        assert res_m.get("worktree") == "[redacted]"
        assert res_m.get("branch") == "[redacted]"
        assert res_m.get("head_sha") is None

    err_vm, res_vm = _call_mcp(
        cos_vault, "cns_worktree_status", {"epic": "EPIC_003_VLT", "card_id": "S2-VMIX"}
    )
    assert err_vm is True
    assert res_vm.get("error_type") == "PrivacyPolicyError"
    assert "EPIC_SECRET_ACQ" not in json.dumps(res_vm)

    # 5. cns_worktree_gc(confirm=True) for ["public", "repo_private"]:
    #    - MUST NOT leak or delete mixed-scope repo_private or mount:vault worktrees
    #    - MAY clean up the authorized clean closed repo_private worktree
    err_gc, gc_res = _call_mcp(cos_team, "cns_worktree_gc", {"confirm": True})
    assert err_gc is False, gc_res
    assert wt_rp_mix.exists() is True
    assert wt_rp_dirty.exists() is True
    assert wt_vault_clean.exists() is True
    assert wt_vault_mix.exists() is True
    assert wt_rp_clean.exists() is False
    gc_txt = json.dumps(gc_res)
    for secret in (
        "EPIC_SECRET_ACQ",
        "wt_EPIC_SECRET_ACQ",
        "feat/EPIC_SECRET_ACQ-leak",
        "wt_team_dirty_lp",
        "S9-LEAK",
        "wt_vault_clean",
        "wt_vault_mix_lp",
        "S1-VLT",
        "S2-VMIX",
    ):
        assert secret not in gc_txt, f"Leaked {secret!r} in worktree_gc: {gc_txt}"


def test_p0_r5_1_scope_id_repo_private_never_widens_local_private(tmp_path: Path) -> None:
    cs = cns_storage
    # Direct unit matrix on streams._derive_item_scope_id and cns_mcp._item_scope_for_row
    assert (
        streams_mod._derive_item_scope_id(
            explicit_scope="repo_private", visibility="local_private", is_private=False
        )
        == cs.SCOPE_LOCAL_PRIVATE
    )
    assert (
        streams_mod._derive_item_scope_id(
            explicit_scope="repo_private", visibility="private", is_private=False
        )
        == cs.SCOPE_LOCAL_PRIVATE
    )
    assert (
        streams_mod._derive_item_scope_id(
            explicit_scope="repo_private", visibility=True, is_private=False
        )
        == cs.SCOPE_LOCAL_PRIVATE
    )
    assert (
        streams_mod._derive_item_scope_id(explicit_scope="repo_private", is_private=True)
        == cs.SCOPE_LOCAL_PRIVATE
    )
    assert (
        streams_mod._derive_item_scope_id(
            explicit_scope="repo_private", visibility="repo_private", is_private=False
        )
        == cs.SCOPE_REPO_PRIVATE
    )
    assert (
        cns_mcp._item_scope_for_row(
            {"scope_id": "repo_private", "private": True, "visibility": "local_private"}
        )
        == cs.SCOPE_LOCAL_PRIVATE
    )
    assert (
        cns_mcp._item_scope_for_row({"scope_id": "repo_private", "is_private": "true"})
        == cs.SCOPE_LOCAL_PRIVATE
    )
    assert (
        cns_mcp._item_scope_for_row({"scope_id": "repo_private", "private": "false"})
        == cs.SCOPE_REPO_PRIVATE
    )

    repo = tmp_path / "r5_ready_validate"
    (repo / "cns").mkdir(parents=True)
    cfg = {"repo_id": "r5_ready_validate", "privacy": {"repo_posture": "public"}}
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8"
    )
    _init_git_repo(repo)

    ep_secret = repo / "internal" / "private" / "EPIC_SECRET"
    _write_epic(
        ep_secret,
        "EPIC_SECRET",
        extra_meta={"visibility": "local_private", "private": True, "scope_id": "repo_private"},
    )
    _write_card(
        ep_secret,
        "S1-SEC",
        "HiddenSecretCard",
        extra_meta={"visibility": "local_private", "private": True, "scope_id": "repo_private"},
    )

    ep_rp = repo / "specs" / "EPIC_002_RPR"
    _write_epic(ep_rp, "EPIC_002_RPR", extra_meta={"visibility": "repo_private"})
    _write_card(
        ep_rp,
        "S1-OK",
        "VisibleTeamCard",
        extra_meta={"scope_id": "repo_private"},
    )

    ro_team = cns_mcp.CnsMcpServer(
        repo, profile="owner_readonly", agent="team-ro", allowed_scopes=["public", "repo_private"]
    )

    # cns_ready hides EPIC_SECRET from queue_revs and cards while keeping EPIC_002_RPR visible
    err_r, ready_res = _call_mcp(ro_team, "cns_ready", {})
    assert err_r is False, ready_res
    assert "EPIC_SECRET" not in json.dumps(ready_res.get("queue_revs") or {})
    assert "EPIC_SECRET" not in json.dumps(ready_res)
    assert "HiddenSecretCard" not in json.dumps(ready_res)
    assert "EPIC_002_RPR" in (ready_res.get("queue_revs") or {})
    assert "VisibleTeamCard" in json.dumps(ready_res)

    # cns_validate blocks EPIC_SECRET while allowing clean EPIC_002_RPR
    err_vs, val_sec = _call_mcp(ro_team, "cns_validate", {"epic": "EPIC_SECRET"})
    assert err_vs is True
    assert val_sec.get("error_type") == "PrivacyPolicyError"

    err_vt, val_team = _call_mcp(ro_team, "cns_validate", {"epic": "EPIC_002_RPR"})
    assert err_vt is False, val_team
    assert val_team.get("epic") == "EPIC_002_RPR"
