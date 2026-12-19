"""Regression tests for Verifier Round-4 findings P0-R4-1, P1-R4-1, and P2-R4-1(item 1)."""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
if str(FW) not in sys.path:
    sys.path.insert(0, str(FW))

import cns_bulk  # noqa: E402
import cns_hygiene  # noqa: E402
import cns_intake  # noqa: E402
import cns_mcp  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402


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


def _call_mcp(server: cns_mcp.EosMcpServer, tool_name: str, arguments: dict) -> tuple[bool, dict]:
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


# ---------------------------------------------------------------------------
# P0-R4-1(a): evaluate_mcp_resource_gate clamps explicit item_scope="public"
# ---------------------------------------------------------------------------


def test_p0_r4_1_evaluate_mcp_resource_gate_private_stream_never_widened() -> None:
    v_pub = cns_storage.ViewerContext.create("pub", visible=frozenset({"public"}))
    v_repo = cns_storage.ViewerContext.create("team", visible=frozenset({"public", "repo_private"}))
    v_owner = cns_storage.ViewerContext.local_cli()

    # Exact board #50 repro
    assert (
        cns_mcp.evaluate_mcp_resource_gate(
            False,
            True,
            True,
            True,
            viewer=v_pub,
            item_scope="public",
        )
        == "filter_private"
    )

    # Full 8-state sweep for is_private_stream=True with explicit item_scope="public"
    for opt_in, multi_user, excl_req in itertools.product((False, True), repeat=3):
        ceiling = opt_in and (not multi_user) and (not excl_req)
        assert (
            cns_mcp.evaluate_mcp_resource_gate(
                opt_in,
                multi_user,
                True,
                excl_req,
                viewer=v_pub,
                item_scope="public",
            )
            == "filter_private"
        )
        assert (
            cns_mcp.evaluate_mcp_resource_gate(
                opt_in,
                multi_user,
                True,
                excl_req,
                viewer=v_repo,
                item_scope="public",
            )
            == "filter_private"
        )
        expected_owner = "allow_private_local" if ceiling else "filter_private"
        assert (
            cns_mcp.evaluate_mcp_resource_gate(
                opt_in,
                multi_user,
                True,
                excl_req,
                viewer=v_owner,
                item_scope="public",
            )
            == expected_owner
        )

    # Positive controls: non-private public and granted isolated scopes stay allowed
    assert (
        cns_mcp.evaluate_mcp_resource_gate(
            False, True, False, True, viewer=v_pub, item_scope="public"
        )
        == "allow_public"
    )
    v_a = cns_storage.ViewerContext.create("va", visible=frozenset({"public", "mount:client_a"}))
    assert (
        cns_mcp.evaluate_mcp_resource_gate(
            True, False, False, False, viewer=v_a, item_scope="mount:client_a"
        )
        == "allow_private_local"
    )


# ---------------------------------------------------------------------------
# P0-R4-1(b): Mixed-scope worktrees bound to public cards across list/status/gc
# ---------------------------------------------------------------------------


def test_p0_r4_1_mixed_scope_worktrees_redacted_and_protected_on_gc(tmp_path: Path) -> None:
    repo = tmp_path / "r4_wt_repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {"repo_id": "r4_wt_repo", "privacy": {"repo_posture": "public"}}
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    ep_pub = repo / "specs" / "EPIC_001_PUB"
    _write_epic(ep_pub, "EPIC_001_PUB")
    ep_secret = repo / "internal" / "private" / "EPIC_SECRET_ACQ"
    _write_epic(ep_secret, "EPIC_SECRET_ACQ", extra_meta={"visibility": "local_private", "private": True})

    wt_secret_dirty = tmp_path / "wt_EPIC_SECRET_ACQ"
    wt_secret_clean = tmp_path / "wt_EPIC_SECRET_ACQ_CLEAN"
    wt_unbound_dirty = tmp_path / "wt_unbound_clean_name"
    wt_pub_ok = tmp_path / "wt_pub_ok"
    for wt_path, br_name in (
        (wt_secret_dirty, "feat/EPIC_SECRET_ACQ-leak"),
        (wt_secret_clean, "feat/EPIC_SECRET_ACQ-clean"),
        (wt_unbound_dirty, "feat/neutral-work"),
        (wt_pub_ok, "feat/pub-ok"),
    ):
        subprocess.run(
            ["git", "worktree", "add", "-b", br_name, str(wt_path)],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    # Dirty private epic files inside wt_secret_dirty and wt_unbound_dirty
    for wt_p, cid in ((wt_secret_dirty, "S1-ACQ"), (wt_unbound_dirty, "S2-ACQ")):
        dirty_card = wt_p / "internal" / "private" / "EPIC_SECRET_ACQ" / "_cns" / "work" / f"{cid}.md"
        dirty_card.parent.mkdir(parents=True, exist_ok=True)
        dirty_card.write_text("---\nid: " + cid + "\n---\n", encoding="utf-8")

    # Bind closed public cards to the mixed-scope worktrees and one genuinely public worktree
    _write_card(
        ep_pub,
        "S1-PUB",
        "MixedDirtyPublicCard",
        status="done",
        extra_meta={"branch": "feat/EPIC_SECRET_ACQ-leak", "worktree": str(wt_secret_dirty)},
    )
    _write_card(
        ep_pub,
        "S2-PUB",
        "MixedCleanPublicCard",
        status="done",
        extra_meta={"branch": "feat/EPIC_SECRET_ACQ-clean", "worktree": str(wt_secret_clean)},
    )
    _write_card(
        ep_pub,
        "S3-PUB",
        "CleanPublicCard",
        status="done",
        extra_meta={"branch": "feat/pub-ok", "worktree": str(wt_pub_ok)},
    )

    ro_pub = cns_mcp.EosMcpServer(repo, profile="readonly", agent="pub-ro", allowed_scopes=["public"])

    # 1. cns_list_worktrees must redact path/branch/head_sha/dirty_eos_files on mixed & dirty-private worktrees
    is_err_ls, ls_res = _call_mcp(ro_pub, "cns_list_worktrees", {})
    assert is_err_ls is False, ls_res
    ls_txt = json.dumps(ls_res)
    for secret in ("EPIC_SECRET_ACQ", "S1-ACQ", "S2-ACQ", "wt_EPIC_SECRET_ACQ", "wt_unbound_clean_name"):
        assert secret not in ls_txt, f"Leaked {secret!r} in cns_list_worktrees: {ls_txt}"

    # 2. cns_worktree_status (worktree-only and combined matching card_id) redacts everything
    for q_args in (
        {"worktree": str(wt_secret_dirty)},
        {"epic": "EPIC_001_PUB", "card_id": "S1-PUB", "worktree": str(wt_secret_dirty)},
        {"worktree": str(wt_unbound_dirty)},
    ):
        is_err_st, st_res = _call_mcp(ro_pub, "cns_worktree_status", q_args)
        assert is_err_st is False, st_res
        st_txt = json.dumps(st_res)
        for secret in ("EPIC_SECRET_ACQ", "S1-ACQ", "S2-ACQ", "wt_EPIC_SECRET_ACQ", "wt_unbound_clean_name"):
            assert secret not in st_txt, f"Leaked {secret!r} in cns_worktree_status({q_args}): {st_txt}"
        assert st_res.get("worktree") == "[redacted]"
        assert st_res.get("branch") == "[redacted]"
        assert st_res.get("head_sha") is None

    # 3. Cross-card combined query with a DIFFERENT public card raises PrivacyPolicyError
    is_err_x, x_res = _call_mcp(
        ro_pub,
        "cns_worktree_status",
        {"epic": "EPIC_001_PUB", "card_id": "S3-PUB", "worktree": str(wt_secret_dirty)},
    )
    assert is_err_x is True
    assert x_res.get("error_type") == "PrivacyPolicyError"
    assert "EPIC_SECRET_ACQ" not in json.dumps(x_res)

    # 4. cns_worktree_gc(confirm=True) must NOT leak OR delete mixed-scope clean worktree on disk
    cos_pub = cns_mcp.EosMcpServer(repo, profile="cos", agent="pub-cos", allowed_scopes=["public"])
    is_err_gc, gc_res = _call_mcp(cos_pub, "cns_worktree_gc", {"confirm": True})
    assert is_err_gc is False, gc_res
    assert wt_secret_clean.exists() is True
    assert wt_secret_dirty.exists() is True
    assert wt_unbound_dirty.exists() is True
    assert wt_pub_ok.exists() is False
    gc_txt = json.dumps(gc_res)
    for secret in ("EPIC_SECRET_ACQ", "S1-ACQ", "S2-ACQ", "wt_EPIC_SECRET_ACQ", "wt_unbound_clean_name"):
        assert secret not in gc_txt, f"Leaked {secret!r} in cns_worktree_gc: {gc_txt}"


# ---------------------------------------------------------------------------
# P0-R4-1(c): Sibling scope-widening clamps in cns_mcp, cns_bulk, cns_hygiene
# ---------------------------------------------------------------------------


def test_p0_r4_1_scope_widening_clamped_across_mcp_bulk_hygiene(tmp_path: Path) -> None:
    cs = cns_storage
    # Direct _derive_effective_card_scope matrix
    assert cns_mcp._derive_effective_card_scope({"scope_id": "public", "private": True}, cs.SCOPE_PUBLIC) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_mcp._derive_effective_card_scope({"scope_id": "repo_private", "private": True}, cs.SCOPE_PUBLIC) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_mcp._derive_effective_card_scope({"scope_id": "public", "is_private": "true"}, cs.SCOPE_PUBLIC) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_mcp._derive_effective_card_scope({"scope_id": "public", "visibility": "local_private"}, cs.SCOPE_PUBLIC) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_mcp._derive_effective_card_scope({"scope_id": "repo_private", "visibility": True}, cs.SCOPE_PUBLIC) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_mcp._derive_effective_card_scope({"scope_id": "public"}, cs.SCOPE_LOCAL_PRIVATE) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_mcp._derive_effective_card_scope({"scope_id": "public"}, cs.SCOPE_REPO_PRIVATE) == cs.SCOPE_REPO_PRIVATE
    assert cns_mcp._derive_effective_card_scope({"scope_id": "public"}, cs.SCOPE_PUBLIC, card_private=True) == cs.SCOPE_LOCAL_PRIVATE
    assert cns_mcp._derive_effective_card_scope({"scope_id": "public", "visibility": "repo_private"}, cs.SCOPE_PUBLIC) == cs.SCOPE_REPO_PRIVATE
    assert cns_mcp._derive_effective_card_scope({"scope_id": "repo_private"}, "mount:vault") == "mount:vault"

    repo = tmp_path / "r4_scope_clamp"
    (repo / "cns").mkdir(parents=True)
    cfg = {"repo_id": "r4_scope_clamp", "privacy": {"repo_posture": "private_team"}}
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    ep_pub = repo / "specs" / "EPIC_001_PUB"
    _write_epic(ep_pub, "EPIC_001_PUB")
    _write_card(ep_pub, "S1-OK", "VisiblePublicCard", extra_meta={"scope_id": "public"})
    _write_card(
        ep_pub,
        "S1-WIDEN-PUB",
        "ClampedLocalPrivCard",
        extra_meta={"visibility": "local_private", "scope_id": "public"},
    )
    _write_card(
        ep_pub,
        "S1-WIDEN-RP",
        "ClampedRepoPrivCard",
        extra_meta={"private": True, "scope_id": "repo_private"},
    )
    ep_priv = repo / "internal" / "private" / "EPIC_002_PRIV"
    _write_epic(ep_priv, "EPIC_002_PRIV", extra_meta={"scope_id": "public"})
    _write_card(ep_priv, "S1-EPRIV", "PrivatePartitionWidenedEpic", extra_meta={"scope_id": "public"})

    v_team = cs.ViewerContext.create("team", visible=frozenset({"public", "repo_private"}))
    bulk_res = cns_bulk.run_bulk_card_operation(
        repo,
        all_epics=True,
        add_tags=["audit"],
        apply=False,
        include_private=True,
        viewer=v_team,
    )
    bulk_txt = json.dumps(bulk_res)
    assert "S1-OK" in bulk_txt
    for secret in ("ClampedLocalPrivCard", "ClampedRepoPrivCard", "PrivatePartitionWidenedEpic"):
        assert secret not in bulk_txt, f"cns_bulk leaked {secret!r}: {bulk_txt}"

    hyg_res = cns_hygiene.audit_backlog_hygiene(
        repo,
        include_private=True,
        viewer=v_team,
    )
    hyg_txt = json.dumps(hyg_res)
    for secret in ("ClampedLocalPrivCard", "ClampedRepoPrivCard", "PrivatePartitionWidenedEpic"):
        assert secret not in hyg_txt, f"cns_hygiene leaked {secret!r}: {hyg_txt}"


# ---------------------------------------------------------------------------
# P1-R4-1: cns_intake.sync_email_inbox on storage.default_backend: sqlite_local
# ---------------------------------------------------------------------------


def test_p1_r4_1_sync_email_inbox_sqlite_local_stdin_eml_json(tmp_path: Path) -> None:
    repo = tmp_path / "r4_sqlite_sync"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "r4_sqlite_sync",
        "privacy": {"repo_posture": "private_team"},
        "storage": {"default_backend": "sqlite_local"},
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)
    assert not (repo / ".gitignore").exists()

    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    bridge_path = local_dir / "inbox_bridge.yaml"
    bridge_cfg = {
        "sender_allowlist": ["alice@example.com"],
        "expected_recipient_alias": "owner+cns-inbox-r4@example.com",
        "expected_repo_slug": "r4",
        "account_profile": "default",
    }
    bridge_path.write_text(yaml.safe_dump(bridge_cfg, sort_keys=False), encoding="utf-8")
    os.chmod(bridge_path, 0o600)

    def _make_eml(mid: str, subject: str, body: str) -> str:
        return (
            f"From: alice@example.com\r\n"
            f"To: owner+cns-inbox-r4@example.com\r\n"
            f"Subject: {subject}\r\n"
            f"Message-ID: <{mid}@example.com>\r\n"
            f"Authentication-Results: mx.example.com; dkim=pass; spf=pass; dmarc=pass\r\n"
            f"Content-Type: text/plain; charset=utf-8\r\n"
            f"\r\n"
            f"{body}\r\n"
        )

    # 1. stdin_text
    eml_stdin = _make_eml("stdin-1", "Stdin SQlite Test", "Body via stdin.")
    res_stdin = cns_intake.sync_email_inbox(repo, stdin_text=eml_stdin)
    assert res_stdin["ok"] is True
    assert res_stdin["counts"] == {"total": 1, "ingested": 1, "rejected": 0}, res_stdin
    assert res_stdin["ingested"][0]["decision"] == "allow_quarantine_ingest"

    # Replay via stdin_text must be rejected by sqlite_local dedup persistence
    res_replay = cns_intake.sync_email_inbox(repo, stdin_text=eml_stdin)
    assert res_replay["counts"] == {"total": 1, "ingested": 0, "rejected": 1}, res_replay
    assert res_replay["rejected"][0]["decision"] == "deny_replayed"

    # 2. from_eml sitting directly under repo_root on sqlite_local
    eml_file = repo / "batch.eml"
    eml_file.write_text(_make_eml("eml-1", "EML File Test", "Body via batch.eml."), encoding="utf-8")
    res_eml = cns_intake.sync_email_inbox(repo, from_eml=eml_file)
    assert res_eml["ok"] is True
    assert res_eml["counts"] == {"total": 1, "ingested": 1, "rejected": 0}, res_eml

    # 3. from_json sitting directly under repo_root on sqlite_local
    json_file = repo / "batch.json"
    json_file.write_text(
        json.dumps(
            [
                {
                    "sender": "alice@example.com",
                    "recipients": ["owner+cns-inbox-r4@example.com"],
                    "subject": "JSON File Test",
                    "body": "Body via batch.json.",
                    "message_id": "<json-1@example.com>",
                    "authentication_results": "mx.example.com; dkim=pass; spf=pass; dmarc=pass",
                }
            ]
        ),
        encoding="utf-8",
    )
    sq_store = cns_storage.StoreRegistry.for_repo(repo).get_provider()
    assert not sq_store.capabilities().posix_path_backed
    res_json = cns_intake.sync_email_inbox(
        repo,
        from_json=json_file,
        store=sq_store,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert res_json["ok"] is True
    assert res_json["counts"] == {"total": 1, "ingested": 1, "rejected": 0}, res_json

    # Ensure dedup was NOT written to POSIX .cns-local/inbox_dedup.json
    assert not (local_dir / "inbox_dedup.json").exists()


# ---------------------------------------------------------------------------
# P2-R4-1(item 1): build_mcp_client_config guards global_cns.is_file() EPERM
# ---------------------------------------------------------------------------


def test_p2_r4_1_build_mcp_client_config_handles_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "r4_mcp_cfg"
    repo.mkdir(parents=True)
    orig_is_file = Path.is_file

    def _deny_global_cns(self: Path) -> bool:
        if self.name in ("cns", "eos") and self.parent.name == "bin":
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_is_file(self)

    monkeypatch.setattr(Path, "is_file", _deny_global_cns)
    client = cns_mcp.VALID_MCP_CLIENTS[0]
    cfg = cns_mcp.build_mcp_client_config(repo, profile="readonly", client=client)
    assert isinstance(cfg, dict) and cfg
    cfg_txt = json.dumps(cfg)
    assert "readonly" in cfg_txt
    assert str(repo.resolve()) in cfg_txt
