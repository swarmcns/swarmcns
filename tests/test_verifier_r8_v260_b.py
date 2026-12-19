"""Round-8 @verifier regression tests for P0-R8-2.

Covers:
1. ``epic._store_write_text`` / ``_default_scope_for_store_write`` enforces the
   monotonic scope floor (``local_private > isolated > repo_private > public``;
   conflicting isolated scopes -> ``local_private``) across all four sources:
   (a) target file YAML frontmatter,
   (b) path-based default (``.cns-local/``, ``internal/private/``, etc.),
   (c) existing stored ``scope_id`` via ``provider.stat(..., viewer=local_cli())``,
   (d) enclosing ``EPIC.md`` frontmatter (provider + POSIX fallback) and owning
       stream visibility (lazy-loaded ``cns_privacy._resolve_stream_for_epic``).
2. ``cns_blueprints.apply_blueprint`` followed by ``epic._store_write_text`` on a
   stream-inherited ``repo_private`` epic (``specs/team/EPIC_903_STR``) preserves
   ``scope_id='repo_private'`` on ``sqlite_local`` (invisible to
   ``ViewerContext.public_only()``).
3. Writing an unmarked card, receipt, or ``DECISIONS.md`` via
   ``epic._store_write_text`` inside ``specs/EPIC_901_SEC`` (``EPIC.md`` with
   ``private: true, visibility: local_private``) writes ``scope_id='local_private'``.
4. ``cns_card_lifecycle._atomic_move_card_text`` (archive -> unarchive -> trash ->
   restore) and ``transition_card_bucket`` on ``sqlite_local`` never downgrade
   ``scope_id`` to ``'public'`` in either ``local_private`` or stream-inherited
   ``repo_private`` epics.
5. Isolated scope preservation (``mount:*``) and conflicting isolated-scope
   escalation to ``local_private``.
6. SQLite-only stream config and SQLite-only ``EPIC.md`` inheritance.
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

import cns_blueprints
import cns_card_lifecycle
import cns_storage
import cns_storage_sqlite
import epic


def _init_repo(
    repo: Path,
    *,
    backend: str = "sqlite_local",
    posture: str = "private_team",
    streams: list[dict[str, Any]] | None = None,
    write_cfg: bool = True,
) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo), check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\ninternal/private/\n", encoding="utf-8")
    if write_cfg:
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


def _rp_viewer() -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(
        viewer_id="rp_viewer",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}),
    )


def _card_md(card_id: str, *, extra_fm: dict[str, Any] | None = None, body: str = "Body.\n") -> str:
    fm: dict[str, Any] = {"id": card_id, "title": f"Card {card_id}", "status": "todo"}
    if extra_fm:
        fm.update(extra_fm)
    return f"---\n{yaml.safe_dump(fm, sort_keys=False)}---\n\n{body}"


# ---------------------------------------------------------------------------
# 1. Stream-inherited repo_private preservation across apply_blueprint -> update
# ---------------------------------------------------------------------------


def test_p0_r8_2_store_write_text_preserves_stream_inherited_repo_private_after_blueprint(
    tmp_path: Path,
) -> None:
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
    assert "S1-01" in res["created_ids"]

    pub = cns_storage.ViewerContext.public_only()
    rp = _rp_viewer()
    assert sq_store.list_refs("", viewer=pub, recursive=True) == []

    card_path = ep_obj.root / "_cns" / "work" / "S1-01.md"
    # Simulate a normal claim/status edit with unmarked frontmatter AND an explicit downgrade attempt.
    epic._store_write_text(
        card_path,
        _card_md("S1-01", extra_fm={"status": "in_progress", "owner": "agent-1"}),
        store=sq_store,
        repo_root=repo,
    )
    assert sq_store.list_refs("", viewer=pub, recursive=True) == []

    epic._store_write_text(
        card_path,
        _card_md("S1-01", extra_fm={"status": "in_progress", "visibility": "public"}),
        store=sq_store,
        repo_root=repo,
    )
    assert sq_store.list_refs("", viewer=pub, recursive=True) == []

    card_ref = cns_storage.ObjRef(
        backend=sq_store.capabilities().backend_id,
        mount=sq_store.mount_id,
        logical_key="specs/team/EPIC_903_STR/_cns/work/S1-01.md",
    )
    st = sq_store.stat(card_ref, viewer=rp)
    assert isinstance(st, cns_storage.ArtifactMeta)
    assert st.scope_id == cns_storage.SCOPE_REPO_PRIVATE
    assert isinstance(sq_store.read(card_ref, viewer=pub), cns_storage.Locked)


# ---------------------------------------------------------------------------
# 2. Unmarked card, receipt, DECISIONS.md inside local_private EPIC.md
# ---------------------------------------------------------------------------


def test_p0_r8_2_store_write_text_inherits_local_private_epic_for_unmarked_artifacts(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path / "repo_lp", backend="sqlite_local", posture="public")
    ep_obj = _create_epic_dir(
        repo / "specs" / "EPIC_901_SEC",
        "EPIC_901_SEC",
        extra_fm={"private": True, "visibility": "local_private"},
    )
    sq_store = _make_sqlite_store(repo, default_scope=cns_storage.SCOPE_PUBLIC)

    targets = [
        (ep_obj.root / "_cns" / "work" / "S1-99.md", _card_md("S1-99")),
        (ep_obj.root / "_cns" / "evidence" / "receipt_01.md", "# Verification receipt\nok: true\n"),
        (ep_obj.root / "_cns" / "DECISIONS.md", "# Decisions\n\n- DEC-001: Keep local.\n"),
    ]
    for path, content in targets:
        epic._store_write_text(path, content, store=sq_store, repo_root=repo)

    pub = cns_storage.ViewerContext.public_only()
    rp = _rp_viewer()
    cli = cns_storage.ViewerContext.local_cli()

    assert sq_store.list_refs("", viewer=pub, recursive=True) == []
    assert sq_store.list_refs("", viewer=rp, recursive=True) == []
    cli_refs = sq_store.list_refs("", viewer=cli, recursive=True)
    assert len(cli_refs) == len(targets)
    for entry in cli_refs:
        assert entry.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE
        assert isinstance(sq_store.read(entry.ref, viewer=pub), cns_storage.Locked)
        assert isinstance(sq_store.read(entry.ref, viewer=rp), cns_storage.Locked)


# ---------------------------------------------------------------------------
# 3. Card lifecycle archive -> unarchive -> trash -> restore on sqlite_local
# ---------------------------------------------------------------------------


def test_p0_r8_2_card_lifecycle_roundtrip_preserves_local_private_and_stream_repo_private(
    tmp_path: Path,
) -> None:
    repo = _init_repo(
        tmp_path / "repo_lc",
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
    ep_lp = _create_epic_dir(
        repo / "specs" / "EPIC_901_SEC",
        "EPIC_901_SEC",
        extra_fm={"private": True, "visibility": "local_private"},
    )
    ep_str = _create_epic_dir(repo / "specs" / "team" / "EPIC_903_STR", "EPIC_903_STR")
    sq_store = _make_sqlite_store(repo, default_scope=cns_storage.SCOPE_PUBLIC)

    pub = cns_storage.ViewerContext.public_only()
    rp = _rp_viewer()
    cli = cns_storage.ViewerContext.local_cli()

    cases = [
        (ep_lp, "specs/EPIC_901_SEC", cns_storage.SCOPE_LOCAL_PRIVATE),
        (ep_str, "specs/team/EPIC_903_STR", cns_storage.SCOPE_REPO_PRIVATE),
    ]
    for ep_obj, ep_rel, expected_scope in cases:
        work_p = ep_obj.root / "_cns" / "work" / "S1-01.md"
        arch_p = ep_obj.root / "_cns" / "archive" / "S1-01.md"
        trash_p = ep_obj.root / "_cns" / "trash" / "S1-01.md"

        epic._store_write_text(work_p, _card_md("S1-01"), store=sq_store, repo_root=repo)

        transitions = [
            (work_p, arch_p, f"{ep_rel}/_cns/archive/S1-01.md", "archived: true"),
            (arch_p, work_p, f"{ep_rel}/_cns/work/S1-01.md", "archived: false"),
            (work_p, trash_p, f"{ep_rel}/_cns/trash/S1-01.md", "trashed: true"),
            (trash_p, work_p, f"{ep_rel}/_cns/work/S1-01.md", "trashed: false"),
        ]
        for src_p, dst_p, dst_key, body_tag in transitions:
            updated = _card_md("S1-01", body=f"{body_tag}\n")
            cns_card_lifecycle._atomic_move_card_text(
                src_p,
                dst_p,
                updated,
                is_private=False,
                store=sq_store,
                repo_root=repo,
            )
            dst_ref = cns_storage.ObjRef(
                backend=sq_store.capabilities().backend_id,
                mount=sq_store.mount_id,
                logical_key=dst_key,
            )
            st = sq_store.stat(dst_ref, viewer=cli)
            assert isinstance(st, cns_storage.ArtifactMeta)
            assert st.scope_id == expected_scope, (
                f"Expected {expected_scope} at {dst_key}, got {st.scope_id}"
            )
            assert isinstance(sq_store.read(dst_ref, viewer=pub), cns_storage.Locked)
            if expected_scope == cns_storage.SCOPE_LOCAL_PRIVATE:
                assert isinstance(sq_store.read(dst_ref, viewer=rp), cns_storage.Locked)

    assert sq_store.list_refs("", viewer=pub, recursive=True) == []


def test_p0_r8_2_transition_card_bucket_clamps_to_target_epic_floor(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_tb", backend="sqlite_local", posture="public")
    _create_epic_dir(repo / "specs" / "EPIC_PUB", "EPIC_PUB")
    _create_epic_dir(
        repo / "specs" / "EPIC_901_SEC",
        "EPIC_901_SEC",
        extra_fm={"private": True, "visibility": "local_private"},
    )
    sq_store = _make_sqlite_store(repo, default_scope=cns_storage.SCOPE_PUBLIC)
    src_ref = cns_storage.ObjRef(
        backend=sq_store.capabilities().backend_id,
        mount=sq_store.mount_id,
        logical_key="specs/EPIC_PUB/_cns/work/S1-01.md",
    )
    dst_ref = cns_storage.ObjRef(
        backend=sq_store.capabilities().backend_id,
        mount=sq_store.mount_id,
        logical_key="specs/EPIC_901_SEC/_cns/work/S1-01.md",
    )
    sq_store.write_cas(
        src_ref,
        _card_md("S1-01"),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    cli = cns_storage.ViewerContext.local_cli()
    cns_card_lifecycle.transition_card_bucket(
        src_ref,
        dst_ref,
        store=sq_store,
        viewer=cli,
        epic_mod=epic,
        updates={"status": "archived"},
        history_entry="- 2026-12-19 — moved to private epic.",
        is_private=False,
    )
    st = sq_store.stat(dst_ref, viewer=cli)
    assert isinstance(st, cns_storage.ArtifactMeta)
    assert st.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE


# ---------------------------------------------------------------------------
# 4. Isolated scope preservation & conflicting isolated -> local_private
# ---------------------------------------------------------------------------


def test_p0_r8_2_isolated_scope_preserved_and_conflict_escalates_to_local_private(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path / "repo_iso", backend="sqlite_local", posture="private_team")
    ep_obj = _create_epic_dir(repo / "specs" / "EPIC_ISO", "EPIC_ISO")
    sq_store = _make_sqlite_store(repo, default_scope=cns_storage.SCOPE_PUBLIC)

    card_path = ep_obj.root / "_cns" / "work" / "S1-01.md"
    card_ref = cns_storage.ObjRef(
        backend=sq_store.capabilities().backend_id,
        mount=sq_store.mount_id,
        logical_key="specs/EPIC_ISO/_cns/work/S1-01.md",
    )
    sq_store.write_cas(
        card_ref,
        _card_md("S1-01", extra_fm={"scope_id": "mount:alpha"}),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id="mount:alpha",
    )

    # Unmarked update must preserve mount:alpha even when local_cli cannot unlock mount:alpha.
    epic._store_write_text(card_path, _card_md("S1-01", body="Updated.\n"), store=sq_store, repo_root=repo)
    iso_alpha = cns_storage.ViewerContext(
        viewer_id="alpha",
        visible=frozenset({cns_storage.SCOPE_PUBLIC, "mount:alpha"}),
    )
    st = sq_store.stat(card_ref, viewer=iso_alpha)
    assert isinstance(st, cns_storage.ArtifactMeta)
    assert st.scope_id == "mount:alpha"

    # Conflicting isolated scope in updated frontmatter (mount:beta vs existing mount:alpha) fails closed.
    with pytest.raises(cns_storage.ScopeViolationError):
        epic._store_write_text(
            card_path,
            _card_md("S1-01", extra_fm={"scope_id": "mount:beta"}),
            store=sq_store,
            repo_root=repo,
        )
    # Existing isolated artifact must remain untouched under mount:alpha.
    st2 = sq_store.stat(card_ref, viewer=iso_alpha)
    assert isinstance(st2, cns_storage.ArtifactMeta)
    assert st2.scope_id == "mount:alpha"


# ---------------------------------------------------------------------------
# 5. SQLite-only stream config and SQLite-only EPIC.md
# ---------------------------------------------------------------------------


def test_p0_r8_2_sqlite_only_stream_config_and_epic_md(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo_sqonly", backend="sqlite_local", posture="private_team", write_cfg=False)
    sq_store = _make_sqlite_store(repo, default_scope=cns_storage.SCOPE_PUBLIC)

    cfg_ref = cns_storage.ObjRef(
        backend=sq_store.capabilities().backend_id,
        mount=sq_store.mount_id,
        logical_key="cns/cns_repo_config.yaml",
    )
    sq_store.write_cas(
        cfg_ref,
        yaml.safe_dump(
            {
                "privacy": {"repo_posture": "private_team"},
                "storage": {"default_backend": "sqlite_local"},
                "streams": [
                    {
                        "id": "team_stream",
                        "kind": "epics_dir",
                        "path": "specs/team",
                        "visibility": "repo_private",
                    }
                ],
            },
            sort_keys=False,
        ),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_REPO_PRIVATE,
    )
    ep_ref = cns_storage.ObjRef(
        backend=sq_store.capabilities().backend_id,
        mount=sq_store.mount_id,
        logical_key="specs/team/EPIC_904_SQL/_cns/EPIC.md",
    )
    sq_store.write_cas(
        ep_ref,
        "---\nid: EPIC_904_SQL\ntitle: SQLite Only\nstatus: active\n---\n\n# EPIC_904_SQL\n",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )

    card_path = repo / "specs" / "team" / "EPIC_904_SQL" / "_cns" / "work" / "S1-01.md"
    epic._store_write_text(card_path, _card_md("S1-01"), store=sq_store, repo_root=repo)

    pub = cns_storage.ViewerContext.public_only()
    rp = _rp_viewer()
    card_ref = cns_storage.ObjRef(
        backend=sq_store.capabilities().backend_id,
        mount=sq_store.mount_id,
        logical_key="specs/team/EPIC_904_SQL/_cns/work/S1-01.md",
    )
    assert isinstance(sq_store.read(card_ref, viewer=pub), cns_storage.Locked)
    st = sq_store.stat(card_ref, viewer=rp)
    assert isinstance(st, cns_storage.ArtifactMeta)
    assert st.scope_id == cns_storage.SCOPE_REPO_PRIVATE
