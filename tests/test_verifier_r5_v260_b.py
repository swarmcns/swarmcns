"""Round-5 verifier regression tests for P1-R5-2 (POSIX vs non-POSIX config reads).

Covers:
  1. sync_email_inbox on storage.default_backend: sqlite_local with 0o600
     .cns-local/inbox_bridge.yaml AND POSIX cns/cns_routing.yaml (and
     .cns-local/cns_routing.yaml) succeeds cleanly and merges routing rules.
  2. load_inbox_bridge_config(repo, store=sq_store) succeeds both when
     .cns-local/inbox_bridge.yaml exists on POSIX disk and when stored only
     inside SqliteLocalStore (including when sq_store has no repo_root).
  3. load_routing_config(repo, store=sq_store) succeeds both when
     cns/cns_routing.yaml (and .cns-local/cns_routing.yaml) exists on POSIX
     disk and when stored only inside SqliteLocalStore, plus fails closed on
     Locked artifacts for under-privileged viewers.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_intake
import cns_routing
import cns_storage
import cns_storage_sqlite


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)


def _make_sqlite_repo(repo: Path, *, repo_id: str = "r5_sqlite_cfg") -> Path:
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg = {
        "repo_id": repo_id,
        "privacy": {"repo_posture": "private_team"},
        "storage": {"default_backend": "sqlite_local"},
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    _init_git_repo(repo)
    return repo


def _write_0600(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    if os.name != "nt":
        os.chmod(path, 0o600)
    return path


def _make_eml(mid: str, recipient: str, subject: str, body: str) -> str:
    return (
        f"From: alice@example.com\r\n"
        f"To: {recipient}\r\n"
        f"Subject: {subject}\r\n"
        f"Message-ID: <{mid}@example.com>\r\n"
        f"Authentication-Results: mx.example.com; dkim=pass; spf=pass; dmarc=pass\r\n"
        f"Content-Type: text/plain; charset=utf-8\r\n"
        f"\r\n"
        f"{body}\r\n"
    )


def test_sync_email_inbox_sqlite_local_with_posix_routing_yamls(tmp_path: Path) -> None:
    repo = _make_sqlite_repo(tmp_path / "repo_sync_posix_routing")

    _write_0600(
        repo / ".cns-local" / "inbox_bridge.yaml",
        {
            "sender_allowlist": ["alice@example.com"],
            "expected_recipient_alias": "owner+cns-inbox-r5@example.com",
            "expected_repo_slug": "r5",
            "account_profile": "default",
        },
    )
    (repo / "cns" / "cns_routing.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "default_stream": "inbox",
                "routes": [
                    {
                        "id": "shared-support",
                        "target_stream": "support",
                        "target_stream_kind": "non_code_stream",
                        "addresses": ["owner+cns-inbox-r5@example.com"],
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (repo / ".cns-local" / "cns_routing.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "routes": [
                    {
                        "id": "local-ideas",
                        "target_stream": "ideas",
                        "target_stream_kind": "non_code_stream",
                        "addresses": ["ideas+cns-inbox-r5@example.com"],
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    eml = _make_eml(
        "r5-sync-1",
        "owner+cns-inbox-r5@example.com",
        "R5 SQLite Routing Test",
        "Checking POSIX cns_routing.yaml merge under sqlite_local backend.",
    )
    res = cns_intake.sync_email_inbox(repo, stdin_text=eml)
    assert res["ok"] is True
    assert res["counts"] == {"total": 1, "ingested": 1, "rejected": 0}, res
    assert res["ingested"][0]["decision"] == "allow_quarantine_ingest"

    # Also verify load_routing_config merged both shared and local POSIX YAML files.
    cfg = cns_routing.load_routing_config(repo)
    route_ids = {r["id"] for r in cfg["routes"]}
    assert "shared-support" in route_ids
    assert "local-ideas" in route_ids
    assert str((repo / "cns" / "cns_routing.yaml").resolve()) in cfg["sources"]
    assert str((repo / ".cns-local" / "cns_routing.yaml").resolve()) in cfg["sources"]


def test_load_inbox_bridge_config_posix_and_sqlite_only(tmp_path: Path) -> None:
    repo = _make_sqlite_repo(tmp_path / "repo_bridge_cfg")

    # 1. POSIX disk .cns-local/inbox_bridge.yaml with explicit SqliteLocalStore (with and without repo_root)
    bridge_path = _write_0600(
        repo / ".cns-local" / "inbox_bridge.yaml",
        {
            "sender_allowlist": ["posix@example.com"],
            "expected_recipient_alias": "owner+cns-inbox-posix@example.com",
            "expected_repo_slug": "r5p",
            "account_profile": "posix_prof",
        },
    )
    sq_with_root = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo,
        in_memory=True,
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    sq_no_root = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=None,
        in_memory=True,
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
    )

    for store in (sq_with_root, sq_no_root):
        loaded = cns_intake.load_inbox_bridge_config(repo, store=store)
        assert loaded["sender_allowlist"] == ["posix@example.com"]
        assert loaded["account_profile"] == "posix_prof"
        assert loaded["config_path"] == str(bridge_path.resolve())

    # 2. Absent on POSIX disk; stored only inside SqliteLocalStore
    repo_store_only = _make_sqlite_repo(tmp_path / "repo_bridge_store_only")
    assert not (repo_store_only / ".cns-local" / "inbox_bridge.yaml").exists()
    sq_only = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo_store_only,
        in_memory=True,
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    ref = cns_storage.ObjRef(
        backend=sq_only.capabilities().backend_id,
        mount=sq_only.mount_id,
        logical_key=".cns-local/inbox_bridge.yaml",
    )
    sq_only.write_cas(
        ref,
        yaml.safe_dump(
            {
                "sender_allowlist": ["sqlite@example.com"],
                "expected_recipient_alias": "owner+cns-inbox-sql@example.com",
                "expected_repo_slug": "r5s",
                "account_profile": "sql_prof",
            },
            sort_keys=False,
        ),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    loaded_sql = cns_intake.load_inbox_bridge_config(repo_store_only, store=sq_only)
    assert loaded_sql["sender_allowlist"] == ["sqlite@example.com"]
    assert loaded_sql["account_profile"] == "sql_prof"
    assert loaded_sql["config_path"] == str((repo_store_only / ".cns-local" / "inbox_bridge.yaml").resolve())

    # Explicit config_path absent on POSIX disk falls back to sq_only
    loaded_explicit = cns_intake.load_inbox_bridge_config(
        repo_store_only,
        config_path=repo_store_only / ".cns-local" / "inbox_bridge.yaml",
        store=sq_only,
    )
    assert loaded_explicit["sender_allowlist"] == ["sqlite@example.com"]

    # Fail-closed: public viewer cannot read local_private store-only bridge config
    with pytest.raises(cns_intake.IntakeConfigError) as exc_info:
        cns_intake.load_inbox_bridge_config(
            repo_store_only,
            store=sq_only,
            viewer=cns_storage.ViewerContext.public_only(),
        )
    assert isinstance(exc_info.value.__cause__, cns_storage.ArtifactLockedError)


def test_load_routing_config_posix_and_sqlite_only(tmp_path: Path) -> None:
    repo = _make_sqlite_repo(tmp_path / "repo_routing_cfg")
    shared_path = repo / "cns" / "cns_routing.yaml"
    shared_path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "default_stream": "support",
                "routes": [
                    {
                        "id": "posix-shared",
                        "target_stream": "support",
                        "target_stream_kind": "non_code_stream",
                        "addresses": ["help@example.com"],
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo,
        in_memory=True,
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    cfg_posix = cns_routing.load_routing_config(repo, store=sq_store)
    assert cfg_posix["default_stream"] == "support"
    assert [r["id"] for r in cfg_posix["routes"]] == ["posix-shared"]
    assert str(shared_path.resolve()) in cfg_posix["sources"]

    # Store-only cns/cns_routing.yaml and .cns-local/cns_routing.yaml (absent on POSIX disk)
    repo_sql_only = _make_sqlite_repo(tmp_path / "repo_routing_sql_only")
    assert not (repo_sql_only / "cns" / "cns_routing.yaml").exists()
    sq_only = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo_sql_only,
        in_memory=True,
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    shared_ref = cns_storage.ObjRef(
        backend=sq_only.capabilities().backend_id,
        mount=sq_only.mount_id,
        logical_key="cns/cns_routing.yaml",
    )
    local_ref = cns_storage.ObjRef(
        backend=sq_only.capabilities().backend_id,
        mount=sq_only.mount_id,
        logical_key=".cns-local/cns_routing.yaml",
    )
    bridge_ref = cns_storage.ObjRef(
        backend=sq_only.capabilities().backend_id,
        mount=sq_only.mount_id,
        logical_key=".cns-local/inbox_bridge.yaml",
    )
    sq_only.write_cas(
        shared_ref,
        yaml.safe_dump(
            {
                "version": 1,
                "default_stream": "notes",
                "routes": [
                    {
                        "id": "sql-shared",
                        "target_stream": "notes",
                        "target_stream_kind": "non_code_stream",
                        "addresses": ["notes@example.com"],
                    }
                ],
            },
            sort_keys=False,
        ),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    sq_only.write_cas(
        local_ref,
        yaml.safe_dump(
            {
                "version": 1,
                "routes": [
                    {
                        "id": "sql-local",
                        "target_stream": "ideas",
                        "target_stream_kind": "non_code_stream",
                        "addresses": ["ideas@example.com"],
                    }
                ],
            },
            sort_keys=False,
        ),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    sq_only.write_cas(
        bridge_ref,
        yaml.safe_dump(
            {
                "sender_allowlist": ["vip@example.com"],
                "expected_recipient_alias": "owner+cns-inbox-sql@example.com",
                "routes": [
                    {
                        "id": "sql-bridge",
                        "target_stream": "support",
                        "target_stream_kind": "non_code_stream",
                        "addresses": ["vip@example.com"],
                    }
                ],
            },
            sort_keys=False,
        ),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )

    cfg_sql = cns_routing.load_routing_config(repo_sql_only, store=sq_only)
    assert cfg_sql["default_stream"] == "notes"
    assert {r["id"] for r in cfg_sql["routes"]} == {"sql-shared", "sql-local", "sql-bridge"}
    assert cfg_sql["bridge_config"]["sender_allowlist"] == ["vip@example.com"]
