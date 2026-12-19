"""Regression tests for Verifier Round-2 findings P0-R2-1, P0-R2-2, P1-R2-1, and P2-R2-1."""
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
import cns_device  # noqa: E402
import cns_hygiene  # noqa: E402
import cns_intake  # noqa: E402
import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic as epic_mod  # noqa: E402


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


def _write_epic(ep_dir: Path, epic_id: str, *, extra_meta: dict | None = None) -> None:
    meta_dir = ep_dir / "_cns"
    (meta_dir / "work").mkdir(parents=True, exist_ok=True)
    meta: dict = {"id": epic_id, "title": epic_id, "status": "active"}
    if extra_meta:
        meta.update(extra_meta)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    (meta_dir / "EPIC.md").write_text(f"---\n{fm}\n---\n\n# {epic_id}\n", encoding="utf-8")


def _seed_sqlite_epic(sq: cns_storage_sqlite.SqliteLocalStore, rel_dir: str, epic_id: str, *, scope_id: str) -> None:
    ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=sq.mount_id,
        logical_key=f"{rel_dir}/_cns/EPIC.md",
    )
    sq.write_cas(
        ref,
        f"---\nid: {epic_id}\ntitle: {epic_id}\nstatus: active\nscope_id: {scope_id}\n---\n\n# {epic_id}\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=scope_id,
    )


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


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


# ---------------------------------------------------------------------------
# P0-R2-1: Non-POSIX (sqlite_local) intake privacy enforcement
# ---------------------------------------------------------------------------


def test_p0_r2_1_sqlite_intake_blocks_policy_private_promote_and_route(tmp_path: Path) -> None:
    repo = tmp_path / "intake_priv_sq"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "intake_priv_sq",
        "privacy": {
            "repo_posture": "public",
            "force_private_tags": ["confidential"],
        },
        "storage": {
            "default_backend": "sqlite_local",
        },
        "streams": [
            {
                "id": "pub_stream",
                "title": "Public Stream",
                "path": "specs/EPIC_002_ST",
                "private": False,
                "kind": "ideas",
            },
            {
                "id": "priv_stream",
                "title": "Private Stream",
                "path": ".cns-local/streams/EPIC_003_PR",
                "private": True,
                "kind": "ideas",
            },
        ],
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    sq = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo,
        in_memory=True,
        default_scope=cns_storage.SCOPE_REPO_PRIVATE,
    )
    _seed_sqlite_epic(sq, "specs/EPIC_001_PUB", "EPIC_001_PUB", scope_id=cns_storage.SCOPE_PUBLIC)
    _seed_sqlite_epic(sq, "specs/EPIC_002_ST", "EPIC_002_ST", scope_id=cns_storage.SCOPE_PUBLIC)
    _seed_sqlite_epic(sq, ".cns-local/streams/EPIC_003_PR", "EPIC_003_PR", scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)
    viewer = cns_storage.ViewerContext.local_cli()
    leases = sq.lease_provider()

    drop_conf = cns_intake.create_intake_drop(
        repo,
        title="Confidential design",
        body="Secret payload alpha.",
        source_channel="cli",
        tags=["confidential"],
        enforce_rate_limit=False,
        notify_board=False,
        store=sq,
        viewer=viewer,
        leases=leases,
    )

    # Promoting a policy-private card into a public epic with visibility="public" MUST fail closed.
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_intake.promote_intake_card(
            repo,
            card_id=drop_conf["card_id"],
            to_epic="EPIC_001_PUB",
            stage="S1",
            visibility="public",
            confirm=True,
            actor="human_triage",
            store=sq,
            viewer=viewer,
            leases=leases,
        )

    # Routing a policy-private card into a public/tracked stream epic MUST fail closed.
    with pytest.raises(cns_privacy.PrivacyPolicyError):
        cns_intake.route_intake_card(
            repo,
            card_id=drop_conf["card_id"],
            to_stream="pub_stream",
            visibility="public",
            actor="human_triage",
            store=sq,
            viewer=viewer,
            leases=leases,
        )

    # Direct _write_transition_card MUST never write SCOPE_PUBLIC when card_matches_private_policy is True.
    priv_ep = epic_mod.Epic(repo / ".cns-local" / "streams" / "EPIC_003_PR")
    cns_intake._write_transition_card(
        priv_ep,
        target_id="S1-99",
        title="Policy Private Transition",
        stage="S1",
        status="todo",
        lane=None,
        gate=None,
        stream=None,
        visibility="public",
        tags=["confidential"],
        scope_txt="Sensitive scope",
        acc_txt="- Verify",
        kf_txt="- From test",
        hist_entry="Test transition",
        extra_meta={"quarantine": False},
        store=sq,
        repo_root=repo,
    )
    ref_99 = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=sq.mount_id,
        logical_key=".cns-local/streams/EPIC_003_PR/_cns/work/S1-99.md",
    )
    pub_read = sq.read(ref_99, viewer=cns_storage.ViewerContext.public_only())
    assert not isinstance(pub_read, cns_storage.Readable)
    owner_read = sq.read(ref_99, viewer=viewer)
    assert isinstance(owner_read, cns_storage.Readable)
    assert owner_read.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE

    # Non-private drop can still promote cleanly to EPIC_001_PUB as SCOPE_PUBLIC.
    drop_pub = cns_intake.create_intake_drop(
        repo,
        title="Public feature",
        body="Publicly sharable request.",
        source_channel="cli",
        tags=["feature"],
        enforce_rate_limit=False,
        notify_board=False,
        store=sq,
        viewer=viewer,
        leases=leases,
    )
    promoted = cns_intake.promote_intake_card(
        repo,
        card_id=drop_pub["card_id"],
        to_epic="EPIC_001_PUB",
        stage="S1",
        visibility="public",
        confirm=True,
        actor="human_triage",
        store=sq,
        viewer=viewer,
        leases=leases,
    )
    assert promoted["ok"] is True
    ref_pub = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=sq.mount_id,
        logical_key=f"specs/EPIC_001_PUB/_cns/work/{promoted['dest_card_id']}.md",
    )
    assert isinstance(sq.read(ref_pub, viewer=cns_storage.ViewerContext.public_only()), cns_storage.Readable)


# ---------------------------------------------------------------------------
# P0-R2-2: Derived scope enforcement in cns_bulk and cns_hygiene
# ---------------------------------------------------------------------------


def test_p0_r2_2_bulk_and_hygiene_hide_policy_private_cards_from_repo_private_viewer(tmp_path: Path) -> None:
    repo = tmp_path / "team_repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "team_repo",
        "privacy": {
            "repo_posture": "private_team",
            "force_private_tags": ["founder_secret"],
        },
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    ep_dir = repo / "specs" / "EPIC_001_TEAM"
    _write_epic(ep_dir, "EPIC_001_TEAM")
    _write_card(
        ep_dir,
        "S1-OPEN",
        "TeamVisibleCard",
        body="Regular team work item.",
        extra_meta={"tags": ["backend"]},
    )
    _write_card(
        ep_dir,
        "S1-TAGONLY",
        "FounderOnlyByTag",
        body="Codeword FounderTagBeta.",
        extra_meta={"tags": ["founder_secret"]},
    )
    _write_card(
        ep_dir,
        "S1-DEPT",
        "FounderDeptCard",
        body="Codeword DeptSecretGamma.",
        extra_meta={"private_department": True},
    )
    _write_card(
        ep_dir,
        "S1-EMAIL",
        "FounderEmailCard",
        body="Codeword EmailSecretDelta.",
        extra_meta={"source_visibility": "private_email"},
    )

    team_viewer = cns_storage.ViewerContext.create(
        "team-tok",
        visible=frozenset({"public", "repo_private"}),
    )
    owner_viewer = cns_storage.ViewerContext.local_cli()

    # cns_bulk: even with include_private=True, repo_private viewer must NOT match policy-private cards.
    for kw in ("FounderTagBeta", "DeptSecretGamma", "EmailSecretDelta"):
        bulk_team = cns_bulk.run_bulk_card_operation(
            repo,
            epic_paths=[ep_dir],
            match_text=kw,
            include_private=True,
            viewer=team_viewer,
        )
        assert bulk_team["matched_count"] == 0, (kw, bulk_team)
        assert bulk_team["matched_cards"] == []

    bulk_owner = cns_bulk.run_bulk_card_operation(
        repo,
        epic_paths=[ep_dir],
        match_text="FounderTagBeta",
        include_private=True,
        viewer=owner_viewer,
    )
    assert [c["card_id"] for c in bulk_owner["matched_cards"]] == ["S1-TAGONLY"]

    # cns_hygiene: even with exclude_private=False and include_private=True, team viewer must NOT see titles.
    hyg_team = cns_hygiene.audit_backlog_hygiene(
        repo,
        exclude_private=False,
        include_private=True,
        viewer=team_viewer,
    )
    hyg_team_txt = json.dumps(hyg_team)
    for leaked in ("FounderOnlyByTag", "FounderDeptCard", "FounderEmailCard", "S1-TAGONLY", "S1-DEPT", "S1-EMAIL"):
        assert leaked not in hyg_team_txt, leaked

    hyg_owner = cns_hygiene.audit_backlog_hygiene(
        repo,
        exclude_private=False,
        include_private=True,
        viewer=owner_viewer,
    )
    assert hyg_owner["summary"]["total_cards"] == 1
    assert hyg_owner["private_summary"]["total_cards"] == 3


# ---------------------------------------------------------------------------
# P1-R2-1: MCP cns_worktree_status(worktree=...) isolation and redaction
# ---------------------------------------------------------------------------


def test_p1_r2_1_mcp_worktree_status_by_path_isolates_mount_and_redacts_private(tmp_path: Path) -> None:
    repo = tmp_path / "wt_mcp_repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "wt_mcp_repo",
        "privacy": {"repo_posture": "public"},
        "storage": {
            "mounts": [
                {
                    "id": "vault",
                    "backend": "git_plain",
                    "root": "internal/vault",
                    "default_scope": "mount:vault",
                    "private": True,
                }
            ]
        },
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    _init_git_repo(repo)

    ep_pub = repo / "specs" / "EPIC_001_PUB"
    _write_epic(ep_pub, "EPIC_001_PUB")
    ep_priv = repo / "internal" / "private" / "EPIC_PRIV"
    _write_epic(ep_priv, "EPIC_PRIV", extra_meta={"visibility": "local_private", "private": True})

    wt_vault = tmp_path / "wt_vault_secret"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feat/vault-secret", str(wt_vault)],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    _write_card(
        ep_pub,
        "S1-VAULT-WT",
        "VaultWorktreeCard",
        extra_meta={
            "scope_id": "mount:vault",
            "branch": "feat/vault-secret",
            "worktree": str(wt_vault),
        },
    )

    wt_priv = tmp_path / "wt_local_priv"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feat/local-priv", str(wt_priv)],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    _write_card(
        ep_priv,
        "S1-PRIV-WT",
        "LocalPrivWorktreeCard",
        extra_meta={
            "visibility": "local_private",
            "scope_id": "local_private",
            "branch": "feat/local-priv",
            "worktree": str(wt_priv),
        },
    )

    core_ro = cns_mcp.EosMcpServer(
        repo,
        profile="owner_readonly",
        agent="core-ro",
        allowed_scopes=["public", "repo_private", "local_private"],
    )
    vault_ro = cns_mcp.EosMcpServer(
        repo,
        profile="owner_readonly",
        agent="vault-ro",
        allowed_scopes=["public", "repo_private", "local_private", "mount:vault"],
    )
    pub_ro = cns_mcp.EosMcpServer(
        repo,
        profile="readonly",
        agent="pub-ro",
        allowed_scopes=["public"],
    )

    # Out-of-scope mount:vault worktree queried by path MUST raise PrivacyPolicyError (isError=True).
    is_err, payload = _call_mcp(core_ro, "cns_worktree_status", {"worktree": str(wt_vault)})
    assert is_err is True, payload
    assert payload.get("error_type") == "PrivacyPolicyError"
    assert "wt_vault_secret" not in json.dumps(payload)

    # Authorized vault viewer can inspect mount:vault worktree.
    is_err_ok, payload_ok = _call_mcp(vault_ro, "cns_worktree_status", {"worktree": str(wt_vault)})
    assert is_err_ok is False, payload_ok
    assert payload_ok.get("head_sha")

    # Public viewer querying a non-primary local_private worktree by path gets redacted path & head_sha.
    is_err_priv, payload_priv = _call_mcp(pub_ro, "cns_worktree_status", {"worktree": str(wt_priv)})
    assert is_err_priv is False, payload_priv
    assert payload_priv.get("worktree") == "[redacted]"
    assert payload_priv.get("head_sha") is None
    assert payload_priv.get("branch") == "[redacted]"
    if isinstance(payload_priv.get("merge"), dict):
        assert payload_priv["merge"].get("head_sha") is None
    assert payload_priv.get("bound_card", {}).get("card_id") == "[redacted]"


# ---------------------------------------------------------------------------
# P2-R2-1: OS sandbox PermissionError on ~/.cns in cns_privacy and cns_device
# ---------------------------------------------------------------------------


def test_p2_r2_1_sandbox_permission_error_in_privacy_exceptions_and_device_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "sandbox_repo"
    (repo / "cns").mkdir(parents=True)
    cfg = {
        "repo_id": "sandbox_repo",
        "privacy": {"repo_posture": "public"},
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    ep_pub = repo / "specs" / "EPIC_001_PUB"
    _write_epic(ep_pub, "EPIC_001_PUB")
    _write_card(
        ep_pub,
        "S1-PUB",
        "PublicCard",
        extra_meta={"visibility": "public", "scope_id": "public"},
    )

    for env_key in ("CNS_HOME", "CNS_GLOBAL_HOME", "EOS_HOME", "EOS_GLOBAL_HOME"):
        monkeypatch.delenv(env_key, raising=False)

    blocked_dir = Path.home() / ".cns"
    blocked_exact = {
        str(blocked_dir),
        str(blocked_dir / "privacy_exceptions.json"),
        str(blocked_dir / "device_profile.json"),
        str(blocked_dir / "settings.json"),
    }
    orig_exists = Path.exists
    orig_is_file = Path.is_file
    orig_is_symlink = Path.is_symlink

    def _is_blocked(p: Path) -> bool:
        return str(p) in blocked_exact

    def _exists(self: Path) -> bool:
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_exists(self)

    def _is_file(self: Path) -> bool:
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_is_file(self)

    def _is_symlink(self: Path) -> bool:
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_is_symlink(self)

    monkeypatch.setattr(Path, "exists", _exists)
    monkeypatch.setattr(Path, "is_file", _is_file)
    monkeypatch.setattr(Path, "is_symlink", _is_symlink)

    # cns_privacy exceptions fail closed (no exception granted) instead of crashing.
    exc_res = cns_privacy.has_valid_privacy_exception(
        repo,
        "README.md",
        "warn_internal_term",
        content_sha256="0" * 64,
    )
    assert exc_res["valid"] is False
    assert cns_privacy.list_privacy_exceptions(repo) == []

    # cns_device profile read gracefully handles PermissionError on ~/.cns/device_profile.json.
    prof = cns_device.load_detected_device_profile(repo)
    assert isinstance(prof, dict)
    assert prof.get("max_tier") is not None

    # MCP cns_usage_record on a valid public card succeeds under OS sandbox.
    pub_cos = cns_mcp.EosMcpServer(
        repo,
        profile="cos",
        agent="pub-agent",
        allowed_scopes=["public"],
    )
    is_err, res = _call_mcp(
        pub_cos,
        "cns_usage_record",
        {
            "epic": "EPIC_001_PUB",
            "card_id": "S1-PUB",
            "tokens": 150,
            "cost_usd": 0.01,
        },
    )
    assert is_err is False, res
