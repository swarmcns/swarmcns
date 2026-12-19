"""Regression tests for Verifier Round-3 findings P0-R3-1, P0-R3-2, and P1-R3-1."""
from __future__ import annotations

import json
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
        "updated": "2026-12-19 01:00",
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


def _setup_worktree_scope_repo(tmp_path: Path, *, name: str) -> dict[str, Path]:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": name,
        "privacy": {"repo_posture": "public"},
        "storage": {
            "mounts": {
                "vault": {
                    "backend": "sqlite_local",
                    "db_dir": ".cns-local/mounts/vault",
                    "default_scope": "mount:vault",
                    "in_memory": True,
                }
            }
        },
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    ep_pub = repo / "specs" / "EPIC_001_PUB"
    _write_epic(ep_pub, "EPIC_001_PUB")
    ep_priv = repo / "internal" / "private" / "EPIC_PRIV"
    _write_epic(ep_priv, "EPIC_PRIV", extra_meta={"visibility": "local_private", "private": True})

    wt_pub = tmp_path / f"{name}_wt_pub"
    wt_priv = tmp_path / f"{name}_wt_local_priv"
    wt_vault = tmp_path / f"{name}_wt_vault_secret"
    wt_unbound_priv = tmp_path / f"{name}_wt_unbound_EPIC_PRIV"
    for wt_path, br_name in (
        (wt_pub, "feat/pub-ok"),
        (wt_priv, "feat/local-priv"),
        (wt_vault, "feat/vault-secret"),
        (wt_unbound_priv, "feat/EPIC_PRIV-untracked"),
    ):
        subprocess.run(
            ["git", "worktree", "add", "-b", br_name, str(wt_path)],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    _write_card(
        ep_pub,
        "S1-PUB",
        "PublicWorktreeCard",
        status="done",
        extra_meta={"branch": "feat/pub-ok", "worktree": str(wt_pub)},
    )
    _write_card(
        ep_pub,
        "S1-VAULT",
        "VaultWorktreeCard",
        status="done",
        extra_meta={
            "scope_id": "mount:vault",
            "branch": "feat/vault-secret",
            "worktree": str(wt_vault),
        },
    )
    _write_card(
        ep_priv,
        "S1-PRIV",
        "LocalPrivWorktreeCard",
        status="done",
        extra_meta={
            "visibility": "local_private",
            "scope_id": "local_private",
            "branch": "feat/local-priv",
            "worktree": str(wt_priv),
        },
    )

    return {
        "repo": repo,
        "wt_pub": wt_pub,
        "wt_priv": wt_priv,
        "wt_vault": wt_vault,
        "wt_unbound_priv": wt_unbound_priv,
    }


# ---------------------------------------------------------------------------
# P0-R3-1: MCP cns_worktree_status combined-arg gate + cns_worktree_gc pre-screen
# ---------------------------------------------------------------------------


def test_p0_r3_1_worktree_status_combined_card_and_worktree_enforces_scope(tmp_path: Path) -> None:
    paths = _setup_worktree_scope_repo(tmp_path, name="r3_wt_status")
    repo = paths["repo"]
    wt_pub = paths["wt_pub"]
    wt_priv = paths["wt_priv"]
    wt_vault = paths["wt_vault"]
    wt_unbound_priv = paths["wt_unbound_priv"]

    # Dirty a file referencing private epic in wt_vault to confirm no leak in dirty_eos_files.
    (wt_vault / "internal" / "private").mkdir(parents=True, exist_ok=True)
    (wt_vault / "internal" / "private" / "secret.md").write_text("vault secret\n", encoding="utf-8")

    core_ro = cns_mcp.EosMcpServer(
        repo,
        profile="owner_readonly",
        agent="core-ro",
        allowed_scopes=["public", "repo_private", "local_private"],
    )
    pub_ro = cns_mcp.EosMcpServer(
        repo,
        profile="readonly",
        agent="pub-ro",
        allowed_scopes=["public"],
    )
    vault_ro = cns_mcp.EosMcpServer(
        repo,
        profile="owner_readonly",
        agent="vault-ro",
        allowed_scopes=["public", "repo_private", "local_private", "mount:vault"],
    )

    # Passing public card_id alongside mount:vault worktree MUST fail closed for both viewers.
    for srv in (core_ro, pub_ro):
        is_err, payload = _call_mcp(
            srv,
            "cns_worktree_status",
            {"epic": "EPIC_001_PUB", "card_id": "S1-PUB", "worktree": str(wt_vault)},
        )
        assert is_err is True, payload
        assert payload.get("error_type") == "PrivacyPolicyError"
        txt = json.dumps(payload)
        assert "wt_vault_secret" not in txt
        assert "feat/vault-secret" not in txt

    # Passing public card_id alongside local_private worktree MUST fail closed for public viewer.
    is_err_priv, payload_priv = _call_mcp(
        pub_ro,
        "cns_worktree_status",
        {"epic": "EPIC_001_PUB", "card_id": "S1-PUB", "worktree": str(wt_priv)},
    )
    assert is_err_priv is True, payload_priv
    assert payload_priv.get("error_type") == "PrivacyPolicyError"
    assert "feat/local-priv" not in json.dumps(payload_priv)

    # Passing public card_id alongside unbound worktree referencing private epic MUST fail closed.
    is_err_unb, payload_unb = _call_mcp(
        pub_ro,
        "cns_worktree_status",
        {"epic": "EPIC_001_PUB", "card_id": "S1-PUB", "worktree": str(wt_unbound_priv)},
    )
    assert is_err_unb is True, payload_unb
    assert payload_unb.get("error_type") == "PrivacyPolicyError"
    assert "EPIC_PRIV" not in json.dumps(payload_unb)

    # Authorized viewers continue to succeed.
    is_err_ok_pub, ok_pub = _call_mcp(
        pub_ro,
        "cns_worktree_status",
        {"epic": "EPIC_001_PUB", "card_id": "S1-PUB", "worktree": str(wt_pub)},
    )
    assert is_err_ok_pub is False, ok_pub
    assert ok_pub.get("head_sha")
    assert ok_pub.get("branch") == "feat/pub-ok"

    is_err_ok_vault, ok_vault = _call_mcp(
        vault_ro,
        "cns_worktree_status",
        {"epic": "EPIC_001_PUB", "card_id": "S1-PUB", "worktree": str(wt_vault)},
    )
    assert is_err_ok_vault is False, ok_vault
    assert ok_vault.get("head_sha")


def test_p0_r3_1_worktree_gc_protects_out_of_scope_and_omits_isolated(tmp_path: Path) -> None:
    paths = _setup_worktree_scope_repo(tmp_path, name="r3_wt_gc")
    repo = paths["repo"]
    wt_pub = paths["wt_pub"]
    wt_priv = paths["wt_priv"]
    wt_vault = paths["wt_vault"]
    wt_unbound_priv = paths["wt_unbound_priv"]

    cos_pub = cns_mcp.EosMcpServer(
        repo,
        profile="cos",
        agent="cos-pub",
        allowed_scopes=["public"],
    )

    # 1. Dry-run: isolated mount:vault worktree MUST be omitted from eligible/removed/skipped;
    #    local_private and unbound private worktrees MUST NOT be eligible.
    is_err_dry, dry_res = _call_mcp(cos_pub, "cns_worktree_gc", {"confirm": False})
    assert is_err_dry is False, dry_res
    dry_txt = json.dumps(dry_res)
    assert "wt_vault_secret" not in dry_txt
    assert "feat/vault-secret" not in dry_txt
    assert "S1-VAULT" not in dry_txt
    assert "EPIC_PRIV" not in dry_txt
    assert "feat/local-priv" not in dry_txt
    assert "feat/EPIC_PRIV-untracked" not in dry_txt
    eligible_paths = [str(e.get("path") or "") for e in dry_res["eligible"]]
    assert any("r3_wt_gc_wt_pub" in p for p in eligible_paths)
    assert len(dry_res["eligible"]) == 1

    # 2. confirm=True: public done/merged worktree is removed, while out-of-scope
    #    local_private, mount:vault, and unbound private worktrees stay on disk.
    is_err_live, live_res = _call_mcp(cos_pub, "cns_worktree_gc", {"confirm": True})
    assert is_err_live is False, live_res
    assert wt_pub.exists() is False
    assert wt_priv.exists() is True
    assert wt_vault.exists() is True
    assert wt_unbound_priv.exists() is True

    live_txt = json.dumps(live_res)
    assert "wt_vault_secret" not in live_txt
    assert "feat/vault-secret" not in live_txt
    assert "S1-VAULT" not in live_txt
    assert "EPIC_PRIV" not in live_txt
    assert "feat/local-priv" not in live_txt
    assert "wt_local_priv" not in live_txt
    assert "wt_unbound_EPIC_PRIV" not in live_txt
    assert len(live_res["removed"]) == 1
    assert "r3_wt_gc_wt_pub" in str(live_res["removed"][0].get("path") or "")


# ---------------------------------------------------------------------------
# P0-R3-2: cns_bulk & cns_hygiene preserve EPIC.md frontmatter on sqlite_local
# ---------------------------------------------------------------------------


def test_p0_r3_2_bulk_and_hygiene_enforce_epic_frontmatter_privacy_on_sqlite_local(tmp_path: Path) -> None:
    repo = tmp_path / "r3_sqlite_epic_priv"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "r3_sqlite_epic_priv",
        "privacy": {"repo_posture": "private_team"},
        "storage": {"default_backend": "sqlite_local"},
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    sq = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo,
        in_memory=True,
        default_scope=cns_storage.SCOPE_REPO_PRIVATE,
    )
    epic_rel = "specs/EPIC_001_FOUNDER"
    sq.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key=f"{epic_rel}/_cns/EPIC.md"),
        (
            "---\n"
            "id: EPIC_001_FOUNDER\n"
            "title: Founder Acquisition\n"
            "status: active\n"
            "visibility: local_private\n"
            "private: true\n"
            "---\n\n"
            "# EPIC_001_FOUNDER\n"
        ),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="repo_private",
    )
    sq.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key=f"{epic_rel}/_cns/work/S1-01.md"),
        (
            "---\n"
            "id: S1-01\n"
            "title: SecretFounderAcquisitionPlan\n"
            "stage: S1\n"
            "status: todo\n"
            "owner: null\n"
            "depends_on: []\n"
            "decisions: []\n"
            "spec: []\n"
            "evidence: []\n"
            "tags: []\n"
            "created: '2026-12-19'\n"
            "updated: '2026-12-19 01:00'\n"
            "---\n\n"
            "# S1-01 — SecretFounderAcquisitionPlan\n\n"
            "Codeword AlphaMerger.\n"
        ),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="repo_private",
    )
    # Also seed a malformed EPIC.md to verify fail-closed parsing on sqlite_local.
    sq.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_002_BADYAML/_cns/EPIC.md"),
        "---\nid: EPIC_002_BADYAML\nstatus: [unclosed\n---\n\n# Bad\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="repo_private",
    )
    sq.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/EPIC_002_BADYAML/_cns/work/S1-01.md"),
        (
            "---\n"
            "id: S1-01\n"
            "title: MalformedEpicCard\n"
            "stage: S1\n"
            "status: todo\n"
            "owner: null\n"
            "depends_on: []\n"
            "decisions: []\n"
            "spec: []\n"
            "evidence: []\n"
            "tags: []\n"
            "created: '2026-12-19'\n"
            "updated: '2026-12-19 01:00'\n"
            "---\n\n"
            "# S1-01 — MalformedEpicCard\n\n"
            "Codeword BadYamlSecret.\n"
        ),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="repo_private",
    )

    team_viewer = cns_storage.ViewerContext.create("team-tok", visible=frozenset({"public", "repo_private"}))
    owner_viewer = cns_storage.ViewerContext.local_cli()

    for inc_priv in (False, True):
        bulk_team = cns_bulk.run_bulk_card_operation(
            repo,
            all_epics=True,
            add_tags=["audit"],
            apply=False,
            include_private=inc_priv,
            store=sq,
            viewer=team_viewer,
        )
        assert bulk_team["matched_count"] == 0, bulk_team
        bulk_txt = json.dumps(bulk_team)
        assert "SecretFounderAcquisitionPlan" not in bulk_txt
        assert "MalformedEpicCard" not in bulk_txt

        hyg_team = cns_hygiene.audit_backlog_hygiene(
            repo,
            include_private=inc_priv,
            store=sq,
            viewer=team_viewer,
        )
        hyg_txt = json.dumps(hyg_team)
        assert "SecretFounderAcquisitionPlan" not in hyg_txt
        assert "AlphaMerger" not in hyg_txt
        assert "MalformedEpicCard" not in hyg_txt
        assert "BadYamlSecret" not in hyg_txt

    # Positive control: local CLI owner viewer with include_private=True can match the epic.
    bulk_owner = cns_bulk.run_bulk_card_operation(
        repo,
        all_epics=True,
        add_tags=["audit"],
        apply=False,
        include_private=True,
        store=sq,
        viewer=owner_viewer,
    )
    assert bulk_owner["matched_count"] >= 1


# ---------------------------------------------------------------------------
# P1-R3-1: cns_intake send_intake_reply + dedup helpers honor sqlite_local
# ---------------------------------------------------------------------------


def test_p1_r3_1_intake_reply_and_dedup_roundtrip_on_sqlite_local(tmp_path: Path) -> None:
    repo = tmp_path / "r3_sqlite_intake"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "r3_sqlite_intake",
        "privacy": {"repo_posture": "private_team"},
        "storage": {"default_backend": "sqlite_local"},
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    sq = cns_storage.StoreRegistry.for_repo(repo).get_provider()
    assert not sq.capabilities().posix_path_backed
    sq.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key=".cns-local/streams/inbox/_cns/EPIC.md"),
        "---\nid: INBOX\ntitle: Inbox\nstatus: active\nvisibility: local_private\nprivate: true\n---\n\n# Inbox\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="local_private",
    )

    drop = cns_intake.create_intake_drop(
        repo,
        title="Customer bug report",
        body="Issue needs follow-up.",
        source_channel="email_gmail",
        sender="user@example.com",
        sender_email="user@example.com",
        reply_to="user@example.com",
        source_visibility="private",
        source_ref="msg-orig-1",
    )

    # Round-trip with store=None so helpers must resolve sqlite_local from config.
    draft = cns_intake.draft_intake_reply(repo, drop["card_id"], summary="Fixed in main", use_recall=False)
    assert draft["ok"] is True
    assert not (repo / ".cns-local" / "intake_reply_drafts.json").exists()

    dry_res = cns_intake.send_intake_reply(
        repo,
        draft["draft_id"],
        toctou_hash=draft["toctou_hash"],
        human_approved=True,
        actor="human",
        dry_run=True,
    )
    assert dry_res["ok"] is True
    assert dry_res["dry_run"] is True
    assert dry_res["sent"] is False

    sent_payloads: list[dict] = []
    send_res = cns_intake.send_intake_reply(
        repo,
        draft["draft_id"],
        toctou_hash=draft["toctou_hash"],
        human_approved=True,
        actor="human",
        transport_fn=lambda d: (sent_payloads.append(d) or {"id": "msg-sqlite-1"}),
        dry_run=False,
    )
    assert send_res["ok"] is True
    assert send_res["sent"] is True
    assert len(sent_payloads) == 1
    assert not (repo / ".cns-local" / "intake_reply_drafts.json").exists()

    # Second send observes persisted status='sent' from sqlite_local.
    with pytest.raises(cns_intake.IntakeQuarantineError):
        cns_intake.send_intake_reply(
            repo,
            draft["draft_id"],
            toctou_hash=draft["toctou_hash"],
            human_approved=True,
            actor="human",
            transport_fn=lambda _d: {"id": "msg-sqlite-2"},
            dry_run=False,
        )

    # Dedup helpers resolve sqlite_local when store=None.
    assert cns_intake.has_dedup_id(repo, "dedup-r3-001") is False
    assert cns_intake.record_dedup_id(repo, "dedup-r3-001") is True
    assert cns_intake.record_dedup_id(repo, "dedup-r3-001") is False
    assert cns_intake.has_dedup_id(repo, "dedup-r3-001") is True
    assert not (repo / ".cns-local" / "inbox_dedup.json").exists()
