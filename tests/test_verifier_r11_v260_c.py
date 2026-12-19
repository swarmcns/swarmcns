"""Regression tests for Verifier Round-11 finding P1-R11-2 (cns_reflex & cns_digest)."""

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

import cns_digest  # noqa: E402
import cns_mcp  # noqa: E402
import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402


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
    meta: dict[str, Any] = {"id": epic_id, "title": epic_id, "status": "active"}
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
    extra_meta: dict[str, Any] | None = None,
) -> Path:
    dest_dir = ep_dir / "_cns" / "work"
    dest_dir.mkdir(parents=True, exist_ok=True)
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
    out = dest_dir / f"{card_id}.md"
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


def _make_r11_repo(tmp_path: Path, name: str = "r11_scope_repo") -> Path:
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
        body="PUB_ONLY_SENTINEL",
        extra_meta={"visibility": "public"},
    )
    _write_card(
        pub_ep,
        "S2-SIDECAR-LP",
        "SidecarLocalPrivCard",
        status="todo",
        body="SIDECAR_LP_SENTINEL",
        extra_meta={"updated": "2026-12-19"},
    )
    _write_card(
        pub_ep,
        "S2-SC",
        "SidecarMountVaultCard",
        status="done",
        body="SIDECAR_MNT_SENTINEL",
        extra_meta={"updated": "2026-12-19"},
    )
    _write_card(
        pub_ep,
        "S3-SC-WAIT",
        "SidecarMountVaultWait",
        status="deferred",
        body="SIDECAR_MNT_WAIT_SENTINEL",
        extra_meta={"wake_on": {"date": "2020-01-01"}},
    )

    lp_ep = repo / "specs" / "EPIC_003_LPE"
    _write_epic(lp_ep, "EPIC_003_LPE", extra_meta={"visibility": "local_private", "private": True})
    _write_card(
        lp_ep,
        "S1-LPE",
        "LocalPrivTodoCard",
        status="todo",
        body="LP_EPIC_SENTINEL",
        extra_meta={"visibility": "local_private", "private": True},
    )

    rp_ep = repo / "specs" / "EPIC_005_RPD"
    _write_epic(rp_ep, "EPIC_005_RPD", extra_meta={"visibility": "repo_private"})
    _write_card(
        rp_ep,
        "S1-RPD",
        "RepoPrivTodoCard",
        status="todo",
        body="RP_EPIC_SENTINEL",
        extra_meta={"visibility": "repo_private"},
    )

    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_epic(mnt_ep, "EPIC_006_MNT", extra_meta={"scope_id": "mount:vault"})
    _write_card(
        mnt_ep,
        "S1-MNT",
        "MountVaultTodo",
        status="todo",
        body="MNT_ONLY_SENTINEL",
        extra_meta={"scope_id": "mount:vault"},
    )
    (mnt_ep / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n## D-20261219-01 — MNT_DECISION_SENTINEL\n- **date/time (ET):** 2026-12-19 05:00\n",
        encoding="utf-8",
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
                    "specs/EPIC_001_PUB/_cns/work/S3-SC-WAIT.md": "mount:vault",
                    "specs/EPIC_006_MNT/_cns/EPIC.md": "mount:vault",
                    "specs/EPIC_006_MNT/_cns/work/S1-MNT.md": "mount:vault",
                    "specs/EPIC_006_MNT/_cns/DECISIONS.md": "mount:vault",
                },
            }
        ),
        encoding="utf-8",
    )
    (local_dir / "reflex_state.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "updated_at": 1766130000.0,
                "card_hops": {
                    "card:EPIC_001_PUB/S1-PUB": 1,
                    "card:EPIC_003_LPE/S1-LPE": 2,
                    "card:EPIC_006_MNT/S1-MNT": 3,
                },
                "hop_counts": {
                    "card:EPIC_001_PUB/S1-PUB": 1,
                    "card:EPIC_003_LPE/S1-LPE": 2,
                    "card:EPIC_006_MNT/S1-MNT": 3,
                },
                "last_fired_at": {
                    "card_ready_unclaimed::EPIC_001_PUB/S1-PUB": 1766130000.0,
                    "card_ready_unclaimed::EPIC_003_LPE/S1-LPE": 1766130000.0,
                    "card_ready_unclaimed::EPIC_006_MNT/S1-MNT": 1766130000.0,
                },
                "dedup_history": [
                    {"target_key": "EPIC_001_PUB/S1-PUB", "hop_key": "card:EPIC_001_PUB/S1-PUB", "private": False},
                    {"target_key": "EPIC_003_LPE/S1-LPE", "hop_key": "card:EPIC_003_LPE/S1-LPE", "private": True},
                    {"target_key": "EPIC_006_MNT/S1-MNT", "hop_key": "card:EPIC_006_MNT/S1-MNT", "private": False},
                ],
                "counters": {},
            }
        ),
        encoding="utf-8",
    )
    return repo


def test_r11_reflex_direct_and_mcp_skip_out_of_scope_mount_epic(tmp_path: Path) -> None:
    repo = _make_r11_repo(tmp_path, "r11_reflex_mount")
    v_core = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private"}),
        viewer_id="core",
    )
    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")
    v_mnt = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "mount:vault"}),
        viewer_id="mnt",
    )

    # 1. Direct get_reflex_status & evaluate_reflexes with v_core (exclude_private=False)
    st_core = cns_reflex.get_reflex_status(repo, exclude_private=False, viewer=v_core)
    assert st_core["ok"] is True
    st_core_dump = json.dumps(st_core)
    assert "EPIC_006_MNT" not in st_core_dump
    assert "S1-MNT" not in st_core_dump
    assert "EPIC_001_PUB/S1-PUB" in st_core_dump
    assert "EPIC_003_LPE/S1-LPE" in st_core_dump

    ev_core = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=v_core)
    assert ev_core["ok"] is True
    ev_core_dump = json.dumps(ev_core)
    for forbidden in ("EPIC_006_MNT", "S1-MNT", "S2-SC", "S3-SC-WAIT", "MNT_ONLY_SENTINEL", "SIDECAR_MNT_SENTINEL"):
        assert forbidden not in ev_core_dump, forbidden
    assert "EPIC_001_PUB/S1-PUB" in ev_core_dump
    assert "EPIC_003_LPE/S1-LPE" in ev_core_dump

    # 2. Direct get_reflex_status & evaluate_reflexes with v_pub (exclude_private=True)
    st_pub = cns_reflex.get_reflex_status(repo, exclude_private=True, viewer=v_pub)
    assert st_pub["ok"] is True
    st_pub_dump = json.dumps(st_pub)
    for forbidden in ("EPIC_006_MNT", "S1-MNT", "EPIC_003_LPE", "S1-LPE"):
        assert forbidden not in st_pub_dump, forbidden

    ev_pub = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=True, viewer=v_pub)
    assert ev_pub["ok"] is True
    ev_pub_dump = json.dumps(ev_pub)
    for forbidden in (
        "EPIC_006_MNT",
        "S1-MNT",
        "S2-SC",
        "S3-SC-WAIT",
        "S2-SIDECAR-LP",
        "EPIC_003_LPE",
        "EPIC_005_RPD",
        "MNT_ONLY_SENTINEL",
        "LP_EPIC_SENTINEL",
        "RP_EPIC_SENTINEL",
    ):
        assert forbidden not in ev_pub_dump, forbidden
    assert "EPIC_001_PUB/S1-PUB" in ev_pub_dump

    # 3. Direct evaluate_reflexes with v_mnt (public + mount:vault) sees EPIC_006_MNT/S1-MNT when exclude_private=False
    # and omits local_private / repo_private epics & sidecar cards without crashing.
    ev_mnt = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=v_mnt)
    assert ev_mnt["ok"] is True
    ev_mnt_dump = json.dumps(ev_mnt)
    assert "EPIC_006_MNT/S1-MNT" in ev_mnt_dump
    assert "EPIC_001_PUB/S3-SC-WAIT" in ev_mnt_dump
    for forbidden in ("EPIC_003_LPE", "S1-LPE", "EPIC_005_RPD", "S1-RPD", "S2-SIDECAR-LP"):
        assert forbidden not in ev_mnt_dump, forbidden

    # With exclude_private=True, v_mnt still succeeds without crashing and honors explicit exclude_private.
    ev_mnt_excl = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=True, viewer=v_mnt)
    assert ev_mnt_excl["ok"] is True
    ev_mnt_excl_dump = json.dumps(ev_mnt_excl)
    assert "EPIC_006_MNT/S1-MNT" not in ev_mnt_excl_dump
    assert "EPIC_003_LPE" not in ev_mnt_excl_dump
    assert "S2-SIDECAR-LP" not in ev_mnt_excl_dump

    # 4. MCP cns_reflex_status under core and public allowed_scopes
    for scopes, extra_forbidden in (
        (
            ["public", "repo_private", "local_private"],
            ("EPIC_006_MNT", "S1-MNT", "S2-SC", "S3-SC-WAIT", "MNT_ONLY_SENTINEL"),
        ),
        (
            ["public"],
            ("EPIC_006_MNT", "S1-MNT", "S2-SC", "S3-SC-WAIT", "S2-SIDECAR-LP", "EPIC_003_LPE", "EPIC_005_RPD"),
        ),
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
        is_err, payload = _call_mcp(srv, "cns_reflex_status", {"exclude_private": False, "include_events": True})
        assert is_err is False, (scopes, payload)
        dump = json.dumps(payload)
        for token in extra_forbidden:
            assert token not in dump, (scopes, token)
        assert "EPIC_001_PUB/S1-PUB" in dump


def test_r11_digest_direct_and_mcp_skip_out_of_scope_mount_epic(tmp_path: Path) -> None:
    repo = _make_r11_repo(tmp_path, "r11_digest_mount")
    v_core = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private"}),
        viewer_id="core",
    )
    v_pub = cns_storage.ViewerContext.public_only(viewer_id="pub")

    # 1. Direct build_strategy_digest with exclude_private=False, viewer=v_core
    sd_core = cns_digest.build_strategy_digest(repo, exclude_private=False, viewer=v_core)
    assert sd_core["ok"] is True
    sd_core_dump = json.dumps(sd_core)
    for forbidden in (
        "EPIC_006_MNT",
        "S1-MNT",
        "S2-SC",
        "S3-SC-WAIT",
        "MNT_ONLY_SENTINEL",
        "MNT_DECISION_SENTINEL",
        "SIDECAR_MNT_SENTINEL",
    ):
        assert forbidden not in sd_core_dump, forbidden
    epic_ids_core = {e["epic_id"] for e in sd_core["active_epics"]}
    assert "EPIC_001_PUB" in epic_ids_core
    assert "EPIC_003_LPE" in epic_ids_core
    assert "EPIC_005_RPD" in epic_ids_core
    assert "EPIC_006_MNT" not in epic_ids_core

    # 2. Direct build_weekly_digest with exclude_private=False, viewer=v_core
    wd_core = cns_digest.build_weekly_digest(repo, exclude_private=False, viewer=v_core)
    assert wd_core["ok"] is True
    wd_core_dump = json.dumps(wd_core)
    for forbidden in ("EPIC_006_MNT", "S1-MNT", "S2-SC", "MNT_ONLY_SENTINEL", "MNT_DECISION_SENTINEL"):
        assert forbidden not in wd_core_dump, forbidden

    # 3. Direct build_strategy_digest with exclude_private=False, viewer=v_pub omits out-of-scope epics
    sd_pub = cns_digest.build_strategy_digest(repo, exclude_private=False, viewer=v_pub)
    assert sd_pub["ok"] is True
    sd_pub_dump = json.dumps(sd_pub)
    for forbidden in ("EPIC_006_MNT", "EPIC_003_LPE", "EPIC_005_RPD", "S2-SIDECAR-LP", "S2-SC"):
        assert forbidden not in sd_pub_dump, forbidden
    assert "EPIC_001_PUB" in sd_pub_dump

    # 4. MCP cns_strategy_digest({"exclude_private": False}) under core and public allowed_scopes
    for scopes, forbidden_tokens in (
        (
            ["public", "repo_private", "local_private"],
            ("EPIC_006_MNT", "S1-MNT", "S2-SC", "MNT_ONLY_SENTINEL", "MNT_DECISION_SENTINEL"),
        ),
        (
            ["public"],
            ("EPIC_006_MNT", "S1-MNT", "S2-SC", "EPIC_003_LPE", "EPIC_005_RPD", "MNT_ONLY_SENTINEL"),
        ),
    ):
        srv = cns_mcp.CnsMcpServer(repo, profile="full", allowed_scopes=scopes)
        is_err, payload = _call_mcp(srv, "cns_strategy_digest", {"exclude_private": False})
        assert is_err is False, (scopes, payload)
        dump = json.dumps(payload)
        for token in forbidden_tokens:
            assert token not in dump, (scopes, token)
        assert "EPIC_001_PUB" in dump


def test_r11_in_scope_unexpected_lock_still_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_r11_repo(tmp_path, "r11_inscope_lock")
    v_core = cns_storage.ViewerContext.create(
        visible=frozenset({"public", "repo_private", "local_private"}),
        viewer_id="core",
    )

    orig_parse = cns_digest._parse_markdown_front_matter

    def _lock_in_scope_lp(path: Any, **kwargs: Any) -> tuple[dict[str, Any], str]:
        if "EPIC_003_LPE" in str(path):
            raise cns_storage.ArtifactLockedError("in-scope sealed vault", scope_id="local_private")
        return orig_parse(path, **kwargs)

    monkeypatch.setattr(cns_digest, "_parse_markdown_front_matter", _lock_in_scope_lp)

    # Digest MUST still fail closed when exclude_private=False and locked scope IS inside viewer.visible
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_digest.build_strategy_digest(repo, exclude_private=False, viewer=v_core)

    # Reflex MUST still fail closed when exclude_private=False and locked scope IS inside viewer.visible
    orig_epic_id = cns_reflex.cns_triggers._epic_id_for_dir

    def _lock_reflex_lp(ep_dir: Path, **kwargs: Any) -> str:
        if ep_dir.name == "EPIC_003_LPE":
            raise cns_storage.ArtifactLockedError("in-scope sealed vault", scope_id="local_private")
        return orig_epic_id(ep_dir, **kwargs)

    monkeypatch.setattr(cns_reflex.cns_triggers, "_epic_id_for_dir", _lock_reflex_lp)
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=v_core)
