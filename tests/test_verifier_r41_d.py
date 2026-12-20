"""Regression tests for Round-41 verifier fixes (P1-R41-1 & P2-R41-1 siblings).

Covers:
1. Strict key/value validation, lowercase normalization, backslash/slash key
   normalization, and conflict-preserving duplicate merging in sibling sidecar
   loaders:
   - ``cns_recall._load_sidecar_scope_map_fail_closed``
   - ``cns_autopilot_kernel._load_merged_sidecar_scope_map``
   - ``cns_preflight._load_sidecar_scope_map_fast``
   - ``cns_preflight._narrow_scope_monotonic``
2. Sub-mount resolution via ``StoreRegistry.to_ref`` and non-POSIX mount
   ``default_scope`` clearance enforcement (never falling back to
   ``SCOPE_PUBLIC``) in sibling ``_spi_read_posix_text`` helpers:
   - ``cns_autopilot_kernel._spi_read_posix_text``
   - ``cns_cross_repo._spi_read_posix_text``
   - ``cns_init._spi_read_posix_text`` / ``_spi_read_posix_bytes``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

FRAMEWORK_DIR = Path(__file__).resolve().parent.parent / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_autopilot_kernel
import cns_cross_repo
import cns_init
import cns_preflight
import cns_recall
import cns_storage
import cns_storage_git
import cns_storage_sqlite


_CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_viewer(viewer_id: str, scopes: set[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id=viewer_id, visible=frozenset(scopes))


def _load_all_sidecars(repo: Path) -> list[tuple[str, dict[str, str], bool]]:
    r_map, r_ok = cns_recall._load_sidecar_scope_map_fail_closed(repo)
    k_map, k_ok = cns_autopilot_kernel._load_merged_sidecar_scope_map(
        repo,
        cs_mod=cns_storage,
        cs_git_mod=cns_storage_git,
    )
    p_ok, p_map, _p_err = cns_preflight._load_sidecar_scope_map_fast(repo)
    return [
        ("cns_recall", r_map, r_ok),
        ("cns_autopilot_kernel", k_map, k_ok),
        ("cns_preflight", p_map, p_ok),
    ]


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"specs/./EPIC_001_A": "mount:vault"},
        {"specs//EPIC_001_A": "mount:vault"},
        {"../bad": "mount:vault"},
        {"specs/../bad": "mount:vault"},
        {"///": "mount:vault"},
        {"   ": "mount:vault"},
        {"specs/EPIC\x00BAD": "mount:vault"},
        {"specs/EPIC_001_A": ""},
        {"specs/EPIC_001_A": "   "},
        {"specs/EPIC_001_A": 123},
        {"specs/EPIC_001_A": True},
        {"specs/EPIC_001_A": None},
        {"specs/EPIC_001_A": "mount:bad/scope"},
        {"specs/EPIC_001_A": "mount:a..b"},
        {"specs/EPIC_001_A": "unknown_scope"},
        {"specs/EPIC_001_A": "mount:"},
    ],
)
def test_sibling_sidecar_loaders_reject_invalid_keys_and_values(
    tmp_path: Path, bad_payload: dict[str, Any]
) -> None:
    repo = tmp_path / "repo_bad"
    _write_json(repo / ".cns-local" / "storage_scopes_default.json", bad_payload)
    for name, smap, ok in _load_all_sidecars(repo):
        assert ok is False, f"{name} unexpectedly accepted {bad_payload!r}: {smap!r}"
        assert smap == {}, f"{name} returned non-empty map on failure: {smap!r}"


def test_sibling_sidecar_loaders_lowercase_and_normalize_keys(tmp_path: Path) -> None:
    repo = tmp_path / "repo_norm"
    _write_json(
        repo / ".cns-local" / "storage_scopes_default.json",
        {
            "version": 1,
            "scopes": {
                "specs\\EPIC_040_SEC/": "Mount:Vault",
                "specs/EPIC_041_PUB": "PUBLIC",
            },
        },
    )
    for name, smap, ok in _load_all_sidecars(repo):
        assert ok is True, f"{name} failed on valid mixed-case sidecar"
        assert smap == {
            "specs/EPIC_040_SEC": "mount:vault",
            "specs/EPIC_041_PUB": "public",
        }, f"{name} mismatch: {smap!r}"


def test_sibling_sidecar_loaders_merge_duplicates_preserving_conflict(tmp_path: Path) -> None:
    repo_iso_conflict = tmp_path / "repo_iso_conflict"
    _write_json(
        repo_iso_conflict / ".cns-local" / "storage_scopes_default.json",
        {
            "specs/EPIC_001_A": "Mount:Alpha",
            "specs/EPIC_001_A/": "mount:beta",
            "specs/EPIC_002_B": "Mount:Vault",
            "specs\\EPIC_002_B/": "local_private",
            "specs/EPIC_003_C": "public",
            "specs/EPIC_003_C/": "Mount:Vault",
            "specs/EPIC_004_D": "Mount:Vault",
            "specs/EPIC_004_D/": "mount:vault",
        },
    )
    for name, smap, ok in _load_all_sidecars(repo_iso_conflict):
        assert ok is True, f"{name} failed unexpectedly"
        assert smap["specs/EPIC_001_A"] == _CONFLICT, name
        assert smap["specs/EPIC_002_B"] == _CONFLICT, name
        assert smap["specs/EPIC_003_C"] == "mount:vault", name
        assert smap["specs/EPIC_004_D"] == "mount:vault", name

    # Cross-sidecar conflict (.eos-local + .cns-local)
    repo_dual = tmp_path / "repo_dual"
    _write_json(
        repo_dual / ".eos-local" / "storage_scopes_default.json",
        {"specs/EPIC_005_E": "Mount:Vault"},
    )
    _write_json(
        repo_dual / ".cns-local" / "storage_scopes_default.json",
        {"specs\\EPIC_005_E/": "local_private"},
    )
    for name, smap, ok in _load_all_sidecars(repo_dual):
        assert ok is True, f"{name} failed unexpectedly"
        assert smap["specs/EPIC_005_E"] == _CONFLICT, name


def test_preflight_narrow_scope_monotonic_matches_boundary_clamp() -> None:
    assert cns_preflight._narrow_scope_monotonic("public", "Mount:Vault") == "mount:vault"
    assert cns_preflight._narrow_scope_monotonic("Mount:Vault", None) == "mount:vault"
    assert cns_preflight._narrow_scope_monotonic("Mount:Vault", "mount:vault") == "mount:vault"
    assert cns_preflight._narrow_scope_monotonic("Mount:Vault", "mount:other") == _CONFLICT
    assert cns_preflight._narrow_scope_monotonic("Mount:Vault", "local_private") == _CONFLICT
    assert cns_preflight._narrow_scope_monotonic("local_private", "Mount:Vault") == _CONFLICT
    assert cns_preflight._narrow_scope_monotonic(_CONFLICT, "public") == _CONFLICT
    assert cns_preflight._narrow_scope_monotonic("mount:bad/scope", "public") == _CONFLICT


def _call_sibling_readers(
    target: Path,
    *,
    repo_root: Path,
    store: Any = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> list[tuple[str, Any]]:
    return [
        (
            "kernel",
            lambda: cns_autopilot_kernel._spi_read_posix_text(
                target, repo_root=repo_root, store=store, viewer=viewer
            ),
        ),
        (
            "cross_repo",
            lambda: cns_cross_repo._spi_read_posix_text(
                target, repo_root=repo_root, store=store, viewer=viewer
            ),
        ),
        (
            "init_text",
            lambda: cns_init._spi_read_posix_text(
                target, repo_root=repo_root, store=store, viewer=viewer
            ),
        ),
        (
            "init_bytes",
            lambda: cns_init._spi_read_posix_bytes(
                target, repo_root=repo_root, store=store, viewer=viewer
            ).decode("utf-8"),
        ),
    ]


def test_spi_read_posix_text_resolves_git_plain_submount(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_git_submount"
    cfg = _write_text(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "repo_id: submount-git\n"
            "storage:\n"
            "  mounts:\n"
            "    cfg_mnt:\n"
            "      backend: git_plain\n"
            "      path: cns\n"
            "      default_scope: mount:vault\n"
            "secret: vault-git-token\n"
        ),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})

    for v in (v_pub, v_cli):
        for name, fn in _call_sibling_readers(cfg, repo_root=repo, viewer=v):
            with pytest.raises(cns_storage.ArtifactLockedError, match=".*"):
                fn()

    for name, fn in _call_sibling_readers(cfg, repo_root=repo, viewer=v_vault):
        assert "vault-git-token" in fn(), name


def test_spi_read_posix_text_enforces_sqlite_submount_default_scope(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_sqlite_submount"
    cfg = _write_text(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "repo_id: submount-sqlite\n"
            "storage:\n"
            "  mounts:\n"
            "    cfg_mnt:\n"
            "      backend: sqlite_local\n"
            "      path: cns\n"
            "      db_path: .cns-local/cfg_mnt.sqlite\n"
            "      default_scope: mount:vault\n"
            "secret: vault-sqlite-token\n"
        ),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})

    for v in (v_pub, v_cli):
        for name, fn in _call_sibling_readers(cfg, repo_root=repo, viewer=v):
            with pytest.raises(cns_storage.ArtifactLockedError):
                fn()

    for name, fn in _call_sibling_readers(cfg, repo_root=repo, viewer=v_vault):
        assert "vault-sqlite-token" in fn(), name


def test_spi_read_posix_text_enforces_sqlite_default_backend_scope(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_sqlite_default"
    cfg = _write_text(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "repo_id: default-sqlite\n"
            "storage:\n"
            "  default_backend: sqlite_local\n"
            "  default_scope: mount:vault\n"
            "  in_memory: true\n"
            "secret: default-sqlite-vault\n"
        ),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})

    for v in (v_pub, v_cli):
        for name, fn in _call_sibling_readers(cfg, repo_root=repo, viewer=v):
            with pytest.raises(cns_storage.ArtifactLockedError):
                fn()

    for name, fn in _call_sibling_readers(cfg, repo_root=repo, viewer=v_vault):
        assert "default-sqlite-vault" in fn(), name


def test_spi_read_posix_text_enforces_explicit_non_posix_store_scope(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_explicit_store"
    doc = _write_text(repo / "README.md", "secret-via-explicit-store\n")

    sq = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo,
        in_memory=True,
        default_scope="mount:vault",
    )
    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})

    for v in (v_pub, v_cli):
        for name, fn in _call_sibling_readers(doc, repo_root=repo, store=sq, viewer=v):
            with pytest.raises(cns_storage.ArtifactLockedError):
                fn()

    for name, fn in _call_sibling_readers(doc, repo_root=repo, store=sq, viewer=v_vault):
        assert "secret-via-explicit-store" in fn(), name

    # Conflicting explicit default_scope vs mount default_scope fails closed even for super viewer
    v_super = _make_viewer("v_super", {"public", "repo_private", "local_private", "mount:vault"})
    with pytest.raises(cns_storage.ArtifactLockedError) as exc_info:
        cns_autopilot_kernel._spi_read_posix_text(
            doc,
            repo_root=repo,
            store=sq,
            viewer=v_super,
            default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
        )
    assert exc_info.value.reason == "scope_conflict"


def test_spi_read_posix_text_attrless_non_posix_store_fails_closed(tmp_path: Path) -> None:
    repo = tmp_path / "repo_attrless"
    doc = _write_text(repo / "README.md", "should-not-leak-public\n")

    class _AttrlessNonPosixStore:
        def capabilities(self) -> cns_storage.StoreCapabilities:
            return cns_storage.StoreCapabilities(
                backend_id="custom_np",
                posix_path_backed=False,
                supports_cas=False,
                supports_append_log=False,
                supports_blobs=False,
                supports_locking=False,
            )

    v_pub = cns_storage.ViewerContext.public_only()
    for name, fn in _call_sibling_readers(
        doc, repo_root=repo, store=_AttrlessNonPosixStore(), viewer=v_pub
    ):
        with pytest.raises(cns_storage.ArtifactLockedError):
            fn()
