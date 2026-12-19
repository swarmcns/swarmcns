"""Round-6 @verifier regression tests for P0-R6-1(a), P0-R6-1(c), and P1-R6-2 (blueprints).

Covers:
1. P0-R6-1(a): ``ViewerContext.public_only()`` fails closed with ``IntakeConfigError``
   (wrapping ``ArtifactLockedError``) on 0o600 ``.cns-local/inbox_bridge.yaml`` and
   ``.cns-local/cns_routing.yaml`` (and external ``~/.cns/``-style paths, plus
   in-repo ``.cns-local/`` ``from_json``/``from_eml`` inputs) with ``store=None`` and
   ``store=SqliteLocalStore`` on both ``git_plain`` and ``sqlite_local`` repos, while
   ``ViewerContext.local_cli()`` continues to succeed.
2. P0-R6-1(c): ``cns_blueprints._card_scope_from_meta`` delegates to
   ``streams._derive_item_scope_id`` so ``{"visibility": "private"}``,
   ``{"scope_id": "local_private"}``, and truthy ``private``/``is_private``/
   ``local_private`` flags all return ``"local_private"`` without widening, while
   ``repo_private`` and ``public`` cases behave accurately.
3. P1-R6-2: ``apply_blueprint(ep, "agency-multi-client", epic_mod=epic, dry_run=True, apply_streams=True)``
   succeeds on ``storage.default_backend: sqlite_local`` with POSIX ``cns/cns_repo_config.yaml``,
   and ``_read_repo_config_text_spi`` enforces ``.cns-local/`` scope on POSIX disk and falls
   back to SQLite when absent on disk.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_blueprints
import cns_intake
import cns_routing
import cns_storage
import cns_storage_sqlite
import epic


def _init_repo(repo: Path, *, backend: str) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo), check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {
        "privacy": {"repo_posture": "public"},
        "storage": {"default_backend": backend},
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    os.chmod(repo / ".cns-local", 0o700)
    return repo


def _write_0600_yaml(path: Path, data: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def _make_sqlite_store(repo: Path) -> cns_storage_sqlite.SqliteLocalStore:
    return cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo,
        in_memory=True,
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
    )


@pytest.mark.parametrize("backend", ["git_plain", "sqlite_local"])
@pytest.mark.parametrize("use_sqlite_store", [False, True])
def test_p0_r6_1a_public_only_blocked_on_local_bridge_and_routing_configs(
    tmp_path: Path,
    backend: str,
    use_sqlite_store: bool,
) -> None:
    repo = _init_repo(tmp_path / f"repo_{backend}_{use_sqlite_store}", backend=backend)
    store = _make_sqlite_store(repo) if use_sqlite_store else None
    pub = cns_storage.ViewerContext.public_only()
    cli = cns_storage.ViewerContext.local_cli()

    _write_0600_yaml(
        repo / ".cns-local" / "inbox_bridge.yaml",
        {
            "sender_allowlist": ["secret@founder.private"],
            "expected_recipient_alias": "owner+secret@example.com",
            "expected_repo_slug": "r6-test",
        },
    )
    _write_0600_yaml(
        repo / ".cns-local" / "cns_routing.yaml",
        {
            "version": 1,
            "routes": [
                {
                    "id": "secret-local",
                    "target_stream": "inbox",
                    "target_stream_kind": "non_code_stream",
                    "addresses": ["founder@example.com"],
                }
            ],
        },
    )

    # 1. local_cli succeeds on both configs
    cli_bridge = cns_intake.load_inbox_bridge_config(repo, store=store, viewer=cli)
    assert cli_bridge["sender_allowlist"] == ["secret@founder.private"]

    cli_routing = cns_routing.load_routing_config(repo, store=store, viewer=cli)
    assert "secret-local" in [r["id"] for r in cli_routing["routes"]]

    # 2. public_only fails closed with IntakeConfigError wrapping ArtifactLockedError
    with pytest.raises(cns_intake.IntakeConfigError) as exc_b:
        cns_intake.load_inbox_bridge_config(repo, store=store, viewer=pub)
    assert isinstance(exc_b.value.__cause__, cns_storage.ArtifactLockedError)

    with pytest.raises(cns_intake.IntakeConfigError) as exc_r:
        cns_routing.load_routing_config(repo, store=store, viewer=pub)
    assert isinstance(exc_r.value.__cause__, cns_storage.ArtifactLockedError)

    # 3. With only .cns-local/cns_routing.yaml (no inbox_bridge.yaml), routing fails closed
    routing_only_repo = _init_repo(
        tmp_path / f"routing_only_{backend}_{use_sqlite_store}",
        backend=backend,
    )
    ro_store = _make_sqlite_store(routing_only_repo) if use_sqlite_store else None
    local_r = _write_0600_yaml(
        routing_only_repo / ".cns-local" / "cns_routing.yaml",
        {
            "version": 1,
            "routes": [
                {
                    "id": "secret-local-only",
                    "target_stream": "inbox",
                    "target_stream_kind": "non_code_stream",
                    "addresses": ["only@example.com"],
                }
            ],
        },
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_routing.load_routing_config(routing_only_repo, store=ro_store, viewer=pub)

    # Explicit config_path inside repo .cns-local/ also fails closed
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_routing.load_routing_config(
            routing_only_repo,
            config_path=local_r,
            store=ro_store,
            viewer=pub,
        )

    # local_cli still reads routing_only_repo
    ok_ro = cns_routing.load_routing_config(routing_only_repo, store=ro_store, viewer=cli)
    assert [r["id"] for r in ok_ro["routes"]] == ["secret-local-only"]


def test_p0_r6_1a_external_cns_paths_and_in_repo_intake_inputs_fail_closed(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_ext", backend="git_plain")
    pub = cns_storage.ViewerContext.public_only()
    cli = cns_storage.ViewerContext.local_cli()

    # External ~/.cns/inbox_bridge.yaml-style config path
    ext_dir = tmp_path / "fake_home" / ".cns"
    ext_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(ext_dir, 0o700)
    ext_bridge = _write_0600_yaml(
        ext_dir / "inbox_bridge.yaml",
        {
            "sender_allowlist": ["home@founder.private"],
            "expected_recipient_alias": "owner+home@example.com",
            "expected_repo_slug": "r6-ext",
        },
    )
    assert cns_intake.load_inbox_bridge_config(repo, config_path=ext_bridge, viewer=cli)["sender_allowlist"] == [
        "home@founder.private"
    ]
    with pytest.raises(cns_intake.IntakeConfigError) as exc_ext_b:
        cns_intake.load_inbox_bridge_config(repo, config_path=ext_bridge, viewer=pub)
    assert isinstance(exc_ext_b.value.__cause__, cns_storage.ArtifactLockedError)

    # External .cns/cns_routing.yaml via explicit config_path
    ext_routing = _write_0600_yaml(
        ext_dir / "cns_routing.yaml",
        {"version": 1, "default_stream": "inbox", "routes": []},
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_routing.load_routing_config(repo, config_path=ext_routing, viewer=pub)

    # Shared tracked cns/cns_routing.yaml remains readable by public_only
    shared_routing = repo / "cns" / "cns_routing.yaml"
    shared_routing.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "default_stream": "inbox",
                "routes": [
                    {
                        "id": "public-route",
                        "target_stream": "inbox",
                        "target_stream_kind": "non_code_stream",
                        "addresses": ["public@example.com"],
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    pub_shared = cns_routing.load_routing_config(repo, viewer=pub)
    assert [r["id"] for r in pub_shared["routes"]] == ["public-route"]

    # from_json and from_eml inside .cns-local/ fail closed for public_only
    in_local_json = repo / ".cns-local" / "secret_drop.json"
    in_local_json.write_text(json.dumps([{"from": "a@example.com", "subject": "secret"}]), encoding="utf-8")
    in_local_eml = repo / ".cns-local" / "secret_drop.eml"
    in_local_eml.write_text("From: a@example.com\nSubject: secret\n\nBody\n", encoding="utf-8")

    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_intake.sync_email_inbox(repo, from_json=in_local_json, viewer=pub)
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_intake.sync_email_inbox(repo, from_eml=in_local_eml, viewer=pub)


def test_p0_r6_1c_card_scope_from_meta_matches_streams_derivation() -> None:
    assert cns_blueprints._card_scope_from_meta({"visibility": "private"}) == "local_private"
    assert cns_blueprints._card_scope_from_meta({"scope_id": "local_private"}) == "local_private"
    assert cns_blueprints._card_scope_from_meta({"visibility": "local_private"}) == "local_private"
    assert cns_blueprints._card_scope_from_meta({"private": True}) == "local_private"
    assert cns_blueprints._card_scope_from_meta({"is_private": True}) == "local_private"
    assert cns_blueprints._card_scope_from_meta({"local_private": True}) == "local_private"
    assert cns_blueprints._card_scope_from_meta({"private": "true", "scope_id": "public"}) == "local_private"
    assert cns_blueprints._card_scope_from_meta({"is_private": "yes", "visibility": "repo_private"}) == "local_private"
    assert cns_blueprints._card_scope_from_meta({"visibility": "repo_private", "private": True}) == "local_private"
    assert cns_blueprints._card_scope_from_meta({"visibility": "repo_private"}) == "repo_private"
    assert cns_blueprints._card_scope_from_meta({"scope_id": "repo_private"}) == "repo_private"
    assert cns_blueprints._card_scope_from_meta({"visibility": "public"}) == "public"
    assert cns_blueprints._card_scope_from_meta({"scope_id": "public"}) == "public"
    assert cns_blueprints._card_scope_from_meta({"private": "false"}) == "public"
    assert cns_blueprints._card_scope_from_meta({}) == "public"


def test_p1_r6_2_apply_blueprint_sqlite_local_with_posix_repo_config(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_bp_sqlite", backend="sqlite_local")
    ep_dir = repo / "specs" / "EPIC_001_BP"
    (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_dir / "001_000_BP_MASTER_ORCHESTRATION.md").write_text(
        "---\nid: EPIC_001_BP\ntitle: Blueprint SQLite Test\n---\n\n# Blueprint SQLite Test\n",
        encoding="utf-8",
    )
    (ep_dir / "_cns" / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Seed\nstatus: todo\ntype: task\nphase: S1\n---\n\nSeed card.\n",
        encoding="utf-8",
    )
    ep = epic.load_epic(ep_dir)

    res = cns_blueprints.apply_blueprint(
        ep,
        "agency-multi-client",
        epic_mod=epic,
        dry_run=True,
        apply_streams=True,
    )
    assert res["ok"] is True
    assert res["dry_run"] is True
    assert res["blueprint"] == "agency-multi-client"
    assert "streams_to_add" in res
    assert "local_streams_to_add" in res
    assert "streams_skipped" in res

    # Fallback to non-POSIX store when absent on POSIX disk
    sq_store = _make_sqlite_store(repo)
    absent_cfg = repo / ".cns-local" / "only_in_sqlite.yaml"
    assert not absent_cfg.exists()
    sq_ref = cns_storage.ObjRef(
        backend=sq_store.capabilities().backend_id,
        mount=sq_store.mount_id,
        logical_key=".cns-local/only_in_sqlite.yaml",
    )
    sq_store.write_cas(
        sq_ref,
        "streams:\n  - id: sqlite_only_stream\n",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    assert "sqlite_only_stream" in (
        cns_blueprints._read_repo_config_text_spi(
            absent_cfg,
            root_dir=repo,
            store=sq_store,
            viewer=cns_storage.ViewerContext.local_cli(),
        )
        or ""
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_blueprints._read_repo_config_text_spi(
            absent_cfg,
            root_dir=repo,
            store=sq_store,
            viewer=cns_storage.ViewerContext.public_only(),
        )

    # Scope enforcement on POSIX .cns-local/ streams config under sqlite_local
    local_streams = _write_0600_yaml(
        repo / ".cns-local" / "cns_local_streams.yaml",
        {"streams": [{"id": "secret_stream", "kind": "epics_dir", "path": "specs/secret"}]},
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_blueprints._read_repo_config_text_spi(
            local_streams,
            root_dir=repo,
            viewer=cns_storage.ViewerContext.public_only(),
        )
    assert (
        "secret_stream"
        in (
            cns_blueprints._read_repo_config_text_spi(
                local_streams,
                root_dir=repo,
                viewer=cns_storage.ViewerContext.local_cli(),
            )
            or ""
        )
    )
