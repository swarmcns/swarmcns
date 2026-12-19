"""Regression tests for Verifier Round-30 finding P1-R30-1."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(FW), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_recall  # noqa: E402
import cns_recall_shards  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
from test_verifier_r12_v260_b import _make_r12_b_repo  # noqa: E402


class _SyntheticScopeStore:
    """Minimal in-memory store returning arbitrary explicit scopes for floor tests."""

    def __init__(self, entries: list[tuple[str, str, str]], *, default_scope: str = "public") -> None:
        self.default_scope = default_scope
        self._entries = entries

    def capabilities(self) -> cns_storage.StoreCapabilities:
        return cns_storage.StoreCapabilities(backend_id="fake_r30")

    def list_refs(
        self,
        prefix: str = "",
        *,
        viewer: cns_storage.ViewerContext | None = None,
        recursive: bool = True,
    ) -> list[cns_storage.ArtifactEntry]:
        out: list[cns_storage.ArtifactEntry] = []
        for idx, (key, scope_id, _text) in enumerate(self._entries):
            if prefix and not key.startswith(prefix):
                continue
            if viewer is not None and not viewer.can_see(scope_id):
                continue
            out.append(
                cns_storage.ArtifactEntry(
                    ref=cns_storage.ObjRef(backend="fake_r30", mount="vault_m", logical_key=key),
                    scope_id=scope_id,
                    content_hash=f"h{idx}",
                    version_token=f"v{idx}",
                )
            )
        return out

    def stat(
        self,
        ref: cns_storage.ObjRef,
        *,
        viewer: cns_storage.ViewerContext | None = None,
    ) -> cns_storage.ArtifactMeta | cns_storage.Locked:
        for idx, (key, scope_id, _text) in enumerate(self._entries):
            if key == ref.logical_key:
                if viewer is not None and not viewer.can_see(scope_id):
                    return cns_storage.Locked(ref=ref, scope_id=scope_id, reason="no_clearance")
                return cns_storage.ArtifactMeta(
                    ref=ref,
                    scope_id=scope_id,
                    content_hash=f"h{idx}",
                    version_token=f"v{idx}",
                )
        raise cns_storage.ArtifactNotFoundError(ref.logical_key)

    def read(
        self,
        ref: cns_storage.ObjRef,
        *,
        viewer: cns_storage.ViewerContext | None = None,
        max_bytes: int | None = None,
    ) -> cns_storage.Readable | cns_storage.Locked:
        for idx, (key, scope_id, text) in enumerate(self._entries):
            if key == ref.logical_key:
                if viewer is not None and not viewer.can_see(scope_id):
                    return cns_storage.Locked(ref=ref, scope_id=scope_id, reason="no_clearance")
                meta = cns_storage.ArtifactMeta(
                    ref=ref,
                    scope_id=scope_id,
                    content_hash=f"h{idx}",
                    version_token=f"v{idx}",
                )
                return cns_storage.Readable(
                    ref=ref,
                    scope_id=scope_id,
                    meta=meta,
                    content=text.encode("utf-8"),
                    content_hash=f"h{idx}",
                    version_token=f"v{idx}",
                )
        raise cns_storage.ArtifactNotFoundError(ref.logical_key)

    def write_cas(self, *args, **kwargs):
        raise NotImplementedError

    def append_record(self, *args, **kwargs):
        raise NotImplementedError

    def transition_bucket(self, *args, **kwargs):
        raise NotImplementedError

    def read_blob(self, *args, **kwargs):
        raise NotImplementedError

    def write_blob(self, *args, **kwargs):
        raise NotImplementedError

    def purge_trashed_only(self, *args, **kwargs):
        raise NotImplementedError


def test_p1_r30_1_clamp_scope_with_floor_or_none_parity() -> None:
    """_clamp_scope_with_floor_or_none matches shards helper and fails closed on conflicts."""
    lat = cns_storage.ScopeLattice()
    cases = [
        ("public", None, "public"),
        ("public", "public", "public"),
        ("public", "repo_private", "repo_private"),
        ("repo_private", "local_private", "local_private"),
        ("public", "mount:vault", "mount:vault"),
        ("repo_private", "mount:vault", "mount:vault"),
        ("mount:vault", "public", "mount:vault"),
        ("mount:vault", "repo_private", "mount:vault"),
        ("mount:vault", "mount:vault", "mount:vault"),
        ("local_private", "mount:vault", None),
        ("mount:vault", "local_private", None),
        ("mount:other", "mount:vault", None),
        ("mount:vault", "mount:other", None),
        ("tenant:acme", "stream:sec", None),
        ("mount:bad!!", "mount:vault", None),
        ("mount:vault", "mount:bad!!", None),
        ("", "mount:vault", None),
        ("mount:vault", "", "mount:vault"),
    ]
    for scope_id, floor, expected in cases:
        assert cns_recall._clamp_scope_with_floor_or_none(scope_id, floor, lat) == expected
        if (
            cns_storage.is_valid_scope_id(scope_id)
            and (floor is None or cns_storage.is_valid_scope_id(floor))
        ):
            assert cns_recall_shards._clamp_scope_with_floor(scope_id, floor, lat) == expected

    # Custom lattice ordering must be respected
    custom_lat = cns_storage.ScopeLattice(extra_edges=[("mount:vault", "mount:parent")])
    assert cns_recall._clamp_scope_with_floor_or_none("mount:vault", "mount:parent", custom_lat) == "mount:parent"
    assert cns_recall._clamp_scope_with_floor_or_none("mount:parent", "mount:vault", custom_lat) == "mount:parent"


def test_p1_r30_1_sidecar_wrapper_and_sync_mounts_mount_vault_floor(tmp_path: Path) -> None:
    """Repro 1: repo-backed StoreRegistry(repo_root=repo) with default_scope='mount:vault'."""
    repo = _make_r12_b_repo(tmp_path)
    mount_dir = tmp_path / "vault_mount"
    mount_dir.mkdir()
    (mount_dir / "lp.md").write_text("---\nvisibility: local_private\n---\nTOK_MNT_FLOOR_LP\n", encoding="utf-8")
    (mount_dir / "other.md").write_text("---\nscope_id: mount:other\n---\nTOK_MNT_FLOOR_OTHER\n", encoding="utf-8")
    (mount_dir / "pub.md").write_text("---\nvisibility: public\n---\nTOK_MNT_FLOOR_PUB\n", encoding="utf-8")
    (mount_dir / "vault.md").write_text("---\nscope_id: mount:vault\n---\nTOK_MNT_FLOOR_VAULT\n", encoding="utf-8")

    v_all = cns_storage.ViewerContext.create(
        "all",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )
    v_mnt = cns_storage.ViewerContext.create("mnt", visible=frozenset({"public", "mount:vault"}))
    v_cli = cns_storage.ViewerContext.local_cli()

    raw_store = cns_storage_git.GitPlainStore(mount_dir, default_scope="mount:vault")
    # Direct wrapper assertions: list_refs skips incomparable conflicts, stat/read return Locked
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        raw_store,
        repo_root=repo,
        mount_root_path=mount_dir,
        scope_map={},
        sidecar_ok=True,
        scope_floor="mount:vault",
    )
    listed_keys = {e.ref.logical_key for e in wrapper.list_refs(viewer=v_all)}
    assert "pub.md" in listed_keys
    assert "vault.md" in listed_keys
    assert "lp.md" not in listed_keys
    assert "other.md" not in listed_keys

    # Test with synthetic store whose inner returns incomparable raw scopes directly
    synth = _SyntheticScopeStore(
        [
            ("lp.md", "local_private", "# LP\nTOK_MNT_FLOOR_LP\n"),
            ("other.md", "mount:other", "# Other\nTOK_MNT_FLOOR_OTHER\n"),
            ("pub.md", "public", "# Pub\nTOK_MNT_FLOOR_PUB\n"),
            ("vault.md", "mount:vault", "# Vault\nTOK_MNT_FLOOR_VAULT\n"),
        ],
        default_scope="mount:vault",
    )
    synth_wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        synth,
        repo_root=repo,
        mount_root_path=mount_dir,
        scope_map={},
        sidecar_ok=True,
        scope_floor="mount:vault",
    )
    assert {e.ref.logical_key for e in synth_wrapper.list_refs(viewer=v_all)} == {"pub.md", "vault.md"}
    for bad_key in ("lp.md", "other.md"):
        bad_ref = cns_storage.ObjRef(backend="fake_r30", mount="vault_m", logical_key=bad_key)
        assert isinstance(synth_wrapper.stat(bad_ref, viewer=v_all), cns_storage.Locked)
        assert isinstance(synth_wrapper.read(bad_ref, viewer=v_all), cns_storage.Locked)

    # Sidecar override introducing incomparable conflict must also fail closed
    conflict_wrapper_exact = cns_recall._SidecarNarrowingStoreWrapper(
        synth,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={"vault.md": "mount:other"},
        sidecar_ok=True,
        scope_floor="public",
    )
    assert "vault.md" not in {e.ref.logical_key for e in conflict_wrapper_exact.list_refs(viewer=v_all)}
    v_ref = cns_storage.ObjRef(backend="fake_r30", mount="vault_m", logical_key="vault.md")
    assert isinstance(conflict_wrapper_exact.stat(v_ref, viewer=v_all), cns_storage.Locked)
    assert isinstance(conflict_wrapper_exact.read(v_ref, viewer=v_all), cns_storage.Locked)

    # Also verify real GitPlainStore + StoreRegistry(repo_root=repo) repro 1
    reg_git = cns_storage.StoreRegistry(repo_root=repo)
    reg_git.register_mount("vault_git", raw_store, root_path=mount_dir, default_scope="mount:vault")
    sp_git = cns_recall_shards.SqliteRecallShardProvider(tmp_path / "git_shards")
    (tmp_path / "git_shards").mkdir()
    git_sync = cns_recall.sync_mounts_to_recall_shards(reg_git, sp_git, viewer=v_all, force_full=True)
    assert "local_private" not in git_sync["per_mount"]["vault_git"]["scopes_touched"]
    for tok in ("TOK_MNT_FLOOR_LP", "TOK_MNT_FLOOR_OTHER"):
        assert not (
            cns_recall.query_recall(repo, tok, viewer=v_cli, exclude_private=False, refresh=False, shard_provider=sp_git).get("anchors")
        )

    # End-to-end StoreRegistry(repo_root=repo) + sync_mounts_to_recall_shards
    reg = cns_storage.StoreRegistry(repo_root=repo)
    reg.register_mount("vault_m", synth, root_path=None, default_scope="mount:vault")
    sp = cns_recall_shards.SqliteRecallShardProvider(repo)
    sync_res = cns_recall.sync_mounts_to_recall_shards(reg, sp, viewer=v_all, force_full=True)
    scopes_touched = sync_res["per_mount"]["vault_m"]["scopes_touched"]
    assert scopes_touched == ["mount:vault"]
    assert "local_private" not in scopes_touched

    for tok in ("TOK_MNT_FLOOR_LP", "TOK_MNT_FLOOR_OTHER"):
        assert not (
            cns_recall.query_recall(repo, tok, viewer=v_cli, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")
        ), f"{tok} leaked to local_cli"
        assert not (
            cns_recall.query_recall(repo, tok, viewer=v_all, exclude_private=False, refresh=False, shard_provider=sp).get("anchors")
        ), f"{tok} leaked to v_all"

    for tok in ("TOK_MNT_FLOOR_PUB", "TOK_MNT_FLOOR_VAULT"):
        assert cns_recall.query_recall(
            repo, tok, viewer=v_mnt, exclude_private=False, refresh=False, shard_provider=sp
        ).get("anchors")


def test_p1_r30_1_local_private_floor_and_repo_scope_floor_query_recall(tmp_path: Path) -> None:
    """Repro 2: default_scope='local_private' and storage.default_scope repo_scope_floor in query_recall."""
    v_all = cns_storage.ViewerContext.create(
        "all",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:other"}),
    )
    v_cli = cns_storage.ViewerContext.local_cli()
    v_mnt = cns_storage.ViewerContext.create("mnt", visible=frozenset({"public", "mount:vault"}))

    # Case A: repo-backed StoreRegistry + mount default_scope='local_private' with mount:vault doc
    repo_a = _make_r12_b_repo(tmp_path / "case_a")
    synth_a = _SyntheticScopeStore(
        [
            ("v.md", "mount:vault", "# Vault\nTOK_LP_FLOOR_MNT\n"),
            ("p.md", "public", "# Pub\nTOK_LP_FLOOR_PUB\n"),
        ],
        default_scope="local_private",
    )
    reg_a = cns_storage.StoreRegistry(repo_root=repo_a)
    reg_a.register_mount("lp_m", synth_a, root_path=None, default_scope="local_private")
    sp_a = cns_recall_shards.SqliteRecallShardProvider(repo_a)
    res_a = cns_recall.sync_mounts_to_recall_shards(reg_a, sp_a, viewer=v_all, force_full=True)
    assert res_a["per_mount"]["lp_m"]["scopes_touched"] == ["local_private"]
    assert not (
        cns_recall.query_recall(repo_a, "TOK_LP_FLOOR_MNT", viewer=v_cli, exclude_private=False, refresh=False, shard_provider=sp_a).get("anchors")
    )
    assert not (
        cns_recall.query_recall(repo_a, "TOK_LP_FLOOR_MNT", viewer=v_all, exclude_private=False, refresh=False, shard_provider=sp_a).get("anchors")
    )
    assert cns_recall.query_recall(
        repo_a, "TOK_LP_FLOOR_PUB", viewer=v_cli, exclude_private=False, refresh=False, shard_provider=sp_a
    ).get("anchors")

    # Case B: cns_repo_config.yaml storage.default_scope: local_private with mount:vault doc
    repo_b = _make_r12_b_repo(tmp_path / "case_b")
    cfg_b = repo_b / "cns" / "cns_repo_config.yaml"
    cfg_b.parent.mkdir(parents=True, exist_ok=True)
    cfg_b.write_text(
        "schema_version: 1\nstorage:\n  default_backend: git_plain\n  default_scope: local_private\n",
        encoding="utf-8",
    )
    (repo_b / "specs" / "v.md").write_text("---\nscope_id: mount:vault\n---\nTOK_CFG_LP_FLOOR_MNT\n", encoding="utf-8")
    (repo_b / "specs" / "p.md").write_text("---\nvisibility: public\n---\nTOK_CFG_LP_FLOOR_PUB\n", encoding="utf-8")

    # query_recall auto-shard path (triggers refresh + _sync_visible_doc_scopes_to_shard_provider)
    assert not (
        cns_recall.query_recall(repo_b, "TOK_CFG_LP_FLOOR_MNT", viewer=v_cli, exclude_private=False, refresh=True).get("anchors")
    )
    assert not (
        cns_recall.query_recall(repo_b, "TOK_CFG_LP_FLOOR_MNT", viewer=v_all, exclude_private=False, refresh=False).get("anchors")
    )
    assert cns_recall.query_recall(
        repo_b, "TOK_CFG_LP_FLOOR_PUB", viewer=v_cli, exclude_private=False, refresh=False
    ).get("anchors")

    # Case C: cns_repo_config.yaml storage.default_scope: mount:vault with mount:other & local_private docs
    repo_c = _make_r12_b_repo(tmp_path / "case_c")
    cfg_c = repo_c / "cns" / "cns_repo_config.yaml"
    cfg_c.parent.mkdir(parents=True, exist_ok=True)
    cfg_c.write_text(
        "schema_version: 1\nstorage:\n  default_backend: git_plain\n  default_scope: mount:vault\n",
        encoding="utf-8",
    )
    (repo_c / "specs" / "other.md").write_text("---\nscope_id: mount:other\n---\nTOK_CFG_MNT_FLOOR_OTHER\n", encoding="utf-8")
    (repo_c / "specs" / "lp.md").write_text("---\nvisibility: local_private\n---\nTOK_CFG_MNT_FLOOR_LP\n", encoding="utf-8")
    (repo_c / "specs" / "pub.md").write_text("---\nvisibility: public\n---\nTOK_CFG_MNT_FLOOR_PUB\n", encoding="utf-8")

    for tok in ("TOK_CFG_MNT_FLOOR_OTHER", "TOK_CFG_MNT_FLOOR_LP"):
        assert not (
            cns_recall.query_recall(repo_c, tok, viewer=v_cli, exclude_private=False, refresh=True).get("anchors")
        ), f"{tok} leaked to local_cli"
        assert not (
            cns_recall.query_recall(repo_c, tok, viewer=v_all, exclude_private=False, refresh=False).get("anchors")
        ), f"{tok} leaked to v_all"
    assert cns_recall.query_recall(
        repo_c, "TOK_CFG_MNT_FLOOR_PUB", viewer=v_mnt, exclude_private=False, refresh=False
    ).get("anchors")
    assert not (
        cns_recall.query_recall(repo_c, "TOK_CFG_MNT_FLOOR_PUB", viewer=v_cli, exclude_private=False, refresh=False).get("anchors")
    )

    # Case D: sync_mounts_to_recall_shards skips incomparable mount when repo_scope_floor is set
    repo_d = _make_r12_b_repo(tmp_path / "case_d")
    cfg_d = repo_d / "cns" / "cns_repo_config.yaml"
    cfg_d.parent.mkdir(parents=True, exist_ok=True)
    cfg_d.write_text(
        "schema_version: 1\nstorage:\n  default_backend: git_plain\n  default_scope: mount:vault\n",
        encoding="utf-8",
    )
    _smap_d, _sok_d, reg_d, mounts_ok_d, _ = cns_recall._load_live_card_index_scope_guards(repo_d)
    assert mounts_ok_d is True
    assert cns_recall._effective_default_repo_scope_floor(reg_d) == "mount:vault"
    other_synth = _SyntheticScopeStore(
        [("x.md", "mount:other", "# Other\nTOK_REG_MNT_OTHER\n")],
        default_scope="mount:other",
    )
    reg_d.register_mount("other_m", other_synth, root_path=None, default_scope="mount:other")
    sp_d = cns_recall_shards.SqliteRecallShardProvider(repo_d)
    res_d = cns_recall.sync_mounts_to_recall_shards(reg_d, sp_d, viewer=v_all, force_full=True)
    assert "other_m" not in res_d["mounts_synced"]
    assert not (
        cns_recall.query_recall(repo_d, "TOK_REG_MNT_OTHER", viewer=v_all, exclude_private=False, refresh=False, shard_provider=sp_d).get("anchors")
    )
