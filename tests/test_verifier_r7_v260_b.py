"""Round-7 @verifier regression tests for P0-R7-2 and P1-R7-1(a, b).

Covers:
1. P0-R7-2: ``cns_blueprints._write_plan_atomically`` monotonically clamps staged
   card ``scope_id`` (``local_private > isolated > repo_private > public``) against
   the target epic's effective scope (path prefixes, ``EPIC.md`` front matter, and
   owning stream visibility) across ``local_private``, ``repo_private``, and
   stream-inherited ``repo_private`` epics on ``SqliteLocalStore``.
2. P1-R7-1(a): ``cns_bakeoff.load_rubric_spec`` reads existing POSIX rubric files
   via explicit ``GitPlainStore`` under ``storage.default_backend: sqlite_local``
   (enforcing ``.cns-local/`` and outside-repo ``.cns/``/``.eos/``/``private/``
   scopes).
3. P1-R7-1(b): ``cns_digest._collect_private_stream_prefixes`` unions SQLite and
   POSIX ``.cns-local/cns_local_streams.yaml`` entries on ``sqlite_local`` while
   enforcing ``.cns-local/`` scope isolation for ``ViewerContext.public_only()``.
"""

from __future__ import annotations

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

import cns_bakeoff
import cns_blueprints
import cns_digest
import cns_storage
import cns_storage_sqlite
import epic


def _init_repo(
    repo: Path,
    *,
    backend: str = "sqlite_local",
    posture: str = "private_team",
    streams: list[dict[str, Any]] | None = None,
) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo), check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\ninternal/private/\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {
        "privacy": {"repo_posture": posture},
        "storage": {"default_backend": backend},
    }
    if streams is not None:
        cfg["streams"] = streams
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    os.chmod(repo / ".cns-local", 0o700)
    return repo


def _make_sqlite_store(
    repo: Path,
    *,
    mount_id: str = "default",
    default_scope: str = cns_storage.SCOPE_PUBLIC,
) -> cns_storage_sqlite.SqliteLocalStore:
    return cns_storage_sqlite.SqliteLocalStore(
        mount_id=mount_id,
        repo_root=repo,
        in_memory=True,
        default_scope=default_scope,
    )


def _create_epic_dir(
    epic_root: Path,
    epic_id: str,
    *,
    extra_fm: dict[str, Any] | None = None,
) -> epic.Epic:
    meta_dir = epic_root / "_cns"
    (meta_dir / "work").mkdir(parents=True, exist_ok=True)
    fm: dict[str, Any] = {"id": epic_id, "title": f"Test {epic_id}", "status": "active"}
    if extra_fm:
        fm.update(extra_fm)
    (meta_dir / "EPIC.md").write_text(
        f"---\n{yaml.safe_dump(fm, sort_keys=False)}---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    return epic.Epic(root=epic_root)


def _sample_rubric_yaml(rubric_name: str = "r7-test") -> str:
    return yaml.safe_dump(
        {
            "name": rubric_name,
            "version": 1,
            "pass_threshold": 0.7,
            "criteria": [
                {"id": "tests_green", "weight": 1.0, "hard_fail": True, "min_score": 1.0, "op": "bool"},
            ],
        },
        sort_keys=False,
    )


# ---------------------------------------------------------------------------
# P0-R7-2: cns_blueprints monotonic scope clamping on non-POSIX stores
# ---------------------------------------------------------------------------


def test_p0_r7_2_clamp_scope_monotonic_ordering() -> None:
    clamp = cns_blueprints._clamp_scope
    assert clamp("public", "local_private") == "local_private"
    assert clamp("repo_private", "local_private") == "local_private"
    assert clamp("stream:alpha", "local_private") == "local_private"
    assert clamp("local_private", "public") == "local_private"
    assert clamp("public", "stream:alpha") == "stream:alpha"
    assert clamp("repo_private", "stream:alpha") == "stream:alpha"
    assert clamp("stream:alpha", "repo_private") == "stream:alpha"
    assert clamp("public", "repo_private") == "repo_private"
    assert clamp("repo_private", "public") == "repo_private"
    assert clamp("public", "public") == "public"
    assert clamp("stream:alpha", "stream:alpha") == "stream:alpha"
    # Incomparable isolated scopes fail closed to local_private
    assert clamp("stream:alpha", "stream:beta") == "local_private"


def test_p0_r7_2_apply_blueprint_clamps_local_private_epic(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_lp", backend="sqlite_local", posture="public")
    ep_obj = _create_epic_dir(
        repo / "internal" / "private" / "EPIC_901_SEC",
        "EPIC_901_SEC",
        extra_fm={"private": True, "visibility": "local_private"},
    )
    sq_store = _make_sqlite_store(repo, default_scope=cns_storage.SCOPE_PUBLIC)

    res = cns_blueprints.apply_blueprint(
        ep_obj,
        "solo-founder",
        epic_mod=epic,
        dry_run=False,
        apply_streams=False,
        store=sq_store,
    )
    assert res["ok"] is True
    created_ids = res["created_ids"]
    assert len(created_ids) >= 1

    pub = cns_storage.ViewerContext.public_only()
    rp_viewer = cns_storage.ViewerContext(
        viewer_id="rp_viewer",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}),
    )
    cli = cns_storage.ViewerContext.local_cli()

    assert sq_store.list_refs("", viewer=pub, recursive=True) == []
    assert sq_store.list_refs("", viewer=rp_viewer, recursive=True) == []
    cli_refs = sq_store.list_refs("", viewer=cli, recursive=True)
    assert len(cli_refs) == len(created_ids)
    for entry in cli_refs:
        assert entry.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE
        assert isinstance(sq_store.read(entry.ref, viewer=pub), cns_storage.Locked)
        assert isinstance(sq_store.read(entry.ref, viewer=rp_viewer), cns_storage.Locked)
        rd = cns_storage.unwrap_readable(sq_store.read(entry.ref, viewer=cli))
        assert rd.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE


def test_p0_r7_2_apply_blueprint_clamps_repo_private_epic(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_rp", backend="sqlite_local", posture="private_team")
    ep_obj = _create_epic_dir(
        repo / "specs" / "EPIC_902_RPR",
        "EPIC_902_RPR",
        extra_fm={"visibility": "repo_private"},
    )
    sq_store = _make_sqlite_store(repo, default_scope=cns_storage.SCOPE_PUBLIC)

    res = cns_blueprints.apply_blueprint(
        ep_obj,
        "solo-founder",
        epic_mod=epic,
        dry_run=False,
        apply_streams=False,
        store=sq_store,
    )
    assert res["ok"] is True
    created_ids = res["created_ids"]
    assert len(created_ids) >= 1

    pub = cns_storage.ViewerContext.public_only()
    rp_viewer = cns_storage.ViewerContext(
        viewer_id="rp_viewer",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}),
    )

    assert sq_store.list_refs("", viewer=pub, recursive=True) == []
    rp_refs = sq_store.list_refs("", viewer=rp_viewer, recursive=True)
    assert len(rp_refs) == len(created_ids)
    for entry in rp_refs:
        assert entry.scope_id == cns_storage.SCOPE_REPO_PRIVATE
        assert isinstance(sq_store.read(entry.ref, viewer=pub), cns_storage.Locked)
        rd = cns_storage.unwrap_readable(sq_store.read(entry.ref, viewer=rp_viewer))
        assert rd.scope_id == cns_storage.SCOPE_REPO_PRIVATE


def test_p0_r7_2_apply_blueprint_clamps_stream_inherited_repo_private_epic(tmp_path: Path) -> None:
    repo = _init_repo(
        tmp_path / "repo_str",
        backend="sqlite_local",
        posture="private_team",
        streams=[
            {
                "id": "team_stream",
                "kind": "epics_dir",
                "path": "specs/team",
                "visibility": "repo_private",
            }
        ],
    )
    # EPIC.md intentionally omits visibility/private; scope must inherit from team_stream.
    ep_obj = _create_epic_dir(repo / "specs" / "team" / "EPIC_903_STR", "EPIC_903_STR")
    sq_store = _make_sqlite_store(repo, default_scope=cns_storage.SCOPE_PUBLIC)

    res = cns_blueprints.apply_blueprint(
        ep_obj,
        "solo-founder",
        epic_mod=epic,
        dry_run=False,
        apply_streams=False,
        store=sq_store,
    )
    assert res["ok"] is True
    created_ids = res["created_ids"]
    assert len(created_ids) >= 1

    pub = cns_storage.ViewerContext.public_only()
    rp_viewer = cns_storage.ViewerContext(
        viewer_id="rp_viewer",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}),
    )

    assert sq_store.list_refs("", viewer=pub, recursive=True) == []
    rp_refs = sq_store.list_refs("", viewer=rp_viewer, recursive=True)
    assert len(rp_refs) == len(created_ids)
    for entry in rp_refs:
        assert entry.scope_id == cns_storage.SCOPE_REPO_PRIVATE
        assert isinstance(sq_store.read(entry.ref, viewer=pub), cns_storage.Locked)
        rd = cns_storage.unwrap_readable(sq_store.read(entry.ref, viewer=rp_viewer))
        assert rd.scope_id == cns_storage.SCOPE_REPO_PRIVATE


def test_p0_r7_2_apply_blueprint_clamps_pure_sqlite_epic_md_and_stream_config(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_sq_only", backend="sqlite_local", posture="private_team")
    sq_store = _make_sqlite_store(repo, default_scope=cns_storage.SCOPE_PUBLIC)

    # Stream config exists only in SQLite, not on POSIX disk.
    sq_store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="cns/cns_repo_config.yaml"),
        yaml.safe_dump(
            {
                "privacy": {"repo_posture": "private_team"},
                "storage": {"default_backend": "sqlite_local"},
                "streams": [{"id": "sq_team", "kind": "epics_dir", "path": "specs/sq_team", "visibility": "repo_private"}],
            },
            sort_keys=False,
        ),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_REPO_PRIVATE,
    )
    ep_dir = repo / "specs" / "sq_team" / "EPIC_904_SQL"
    ep_obj = epic.Epic(root=ep_dir)
    # EPIC.md exists only in SQLite (no visibility set; inherits from sq_team stream in SQLite).
    sq_store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount="default", logical_key="specs/sq_team/EPIC_904_SQL/_cns/EPIC.md"),
        "---\nid: EPIC_904_SQL\ntitle: SQL Only\nstatus: active\n---\n\n# SQL Only\n",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_REPO_PRIVATE,
    )

    res = cns_blueprints.apply_blueprint(
        ep_obj,
        "solo-founder",
        epic_mod=epic,
        dry_run=False,
        apply_streams=False,
        store=sq_store,
    )
    assert res["ok"] is True

    pub = cns_storage.ViewerContext.public_only()
    rp_viewer = cns_storage.ViewerContext(
        viewer_id="rp_viewer",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}),
    )
    # public_only sees neither config, EPIC.md, nor blueprint cards
    assert sq_store.list_refs("specs/sq_team/EPIC_904_SQL/_cns/work", viewer=pub, recursive=True) == []
    work_refs = sq_store.list_refs("specs/sq_team/EPIC_904_SQL/_cns/work", viewer=rp_viewer, recursive=True)
    assert len(work_refs) == len(res["created_ids"])
    for entry in work_refs:
        assert entry.scope_id == cns_storage.SCOPE_REPO_PRIVATE
        assert isinstance(sq_store.read(entry.ref, viewer=pub), cns_storage.Locked)


# ---------------------------------------------------------------------------
# P1-R7-1(a): cns_bakeoff.load_rubric_spec on sqlite_local
# ---------------------------------------------------------------------------


def test_p1_r7_1a_load_rubric_spec_on_sqlite_local_and_scope_lock(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_bakeoff", backend="sqlite_local", posture="public")
    pub_rubric = repo / "my_rubric.yaml"
    pub_rubric.write_text(_sample_rubric_yaml("repo-root-rubric"), encoding="utf-8")

    # Must not crash with ArtifactNotFoundError on sqlite_local.
    spec = cns_bakeoff.load_rubric_spec(pub_rubric)
    assert spec.name == "repo-root-rubric"

    # .cns-local/ scope lock enforced even on sqlite_local repos.
    priv_rubric = repo / ".cns-local" / "secret_rubric.yaml"
    priv_rubric.write_text(_sample_rubric_yaml("secret-rubric"), encoding="utf-8")
    os.chmod(priv_rubric, 0o600)

    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_bakeoff.load_rubric_spec(
            priv_rubric,
            viewer=cns_storage.ViewerContext.public_only(),
        )
    assert cns_bakeoff.load_rubric_spec(priv_rubric).name == "secret-rubric"

    # Outside-repo private dotdir (.cns/) defaults to local_private.
    ext_priv_dir = tmp_path / ".cns" / "rubrics"
    ext_priv_dir.mkdir(parents=True, exist_ok=True)
    ext_priv_rubric = ext_priv_dir / "ext_secret.yaml"
    ext_priv_rubric.write_text(_sample_rubric_yaml("ext-secret"), encoding="utf-8")
    os.chmod(ext_priv_rubric, 0o600)

    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_bakeoff.load_rubric_spec(
            ext_priv_rubric,
            viewer=cns_storage.ViewerContext.public_only(),
        )
    assert cns_bakeoff.load_rubric_spec(ext_priv_rubric).name == "ext-secret"

    # Plain outside-repo file stays readable for public_only.
    ext_plain = tmp_path / "plain_rubric.yaml"
    ext_plain.write_text(_sample_rubric_yaml("ext-plain"), encoding="utf-8")
    assert (
        cns_bakeoff.load_rubric_spec(
            ext_plain,
            viewer=cns_storage.ViewerContext.public_only(),
        ).name
        == "ext-plain"
    )


# ---------------------------------------------------------------------------
# P1-R7-1(b): cns_digest._collect_private_stream_prefixes union on sqlite_local
# ---------------------------------------------------------------------------


def test_p1_r7_1b_digest_unions_posix_and_sqlite_local_streams(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_digest", backend="sqlite_local", posture="public")
    posix_local = repo / ".cns-local" / "cns_local_streams.yaml"
    posix_local.write_text(
        yaml.safe_dump(
            {
                "streams": [
                    {
                        "id": "posix_secret",
                        "kind": "epics_dir",
                        "path": "vault/posix_only",
                        "visibility": "local_private",
                    }
                ]
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    os.chmod(posix_local, 0o600)

    sq_store = _make_sqlite_store(
        repo,
        mount_id="sq_dg",
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    sq_store.write_cas(
        cns_storage.ObjRef(
            backend="sqlite_local",
            mount="sq_dg",
            logical_key=".cns-local/cns_local_streams.yaml",
        ),
        yaml.safe_dump(
            {
                "streams": [
                    {
                        "id": "sqlite_secret",
                        "kind": "epics_dir",
                        "path": "vault/sqlite_only",
                        "visibility": "local_private",
                    }
                ]
            },
            sort_keys=False,
        ),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        mode=0o600,
    )

    # Local CLI viewer unions BOTH POSIX disk and SQLite entries.
    priv_ids, priv_prefixes = cns_digest._collect_private_stream_prefixes(
        repo,
        store=sq_store,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert "posix_secret" in priv_ids
    assert "sqlite_secret" in priv_ids
    assert "vault/posix_only/" in priv_prefixes
    assert "vault/sqlite_only/" in priv_prefixes

    # Restricted viewer must fail closed on .cns-local/ on POSIX disk even if SQLite is empty.
    empty_sq = _make_sqlite_store(
        repo,
        mount_id="sq_empty",
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    with pytest.raises((cns_storage.ArtifactLockedError, cns_storage.ArtifactRedactedError)):
        cns_digest._collect_private_stream_prefixes(
            repo,
            store=empty_sq,
            viewer=cns_storage.ViewerContext.public_only(),
        )
