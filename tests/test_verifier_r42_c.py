"""Regression tests for Round-42 verifier fixes (vfix42-c, P1-R42-2).

Covers:
1. ``cns_reflex._narrow_scope_monotonic`` validates normalized tokens via
   ``cns_storage.is_valid_scope_id`` instead of collapsing invalid tokens
   (such as ``"mount:bad/scope"``) to ``"local_private"``.
2. ``cns_reflex._narrow_visibility_scope`` rejects invalid namespaced visibility
   tokens (``mount:*``, ``tenant:*``, ``stream:*``) and ``_SCOPE_CONFLICT`` across
   all ``cns_reflex`` visibility checks (including ``dedup_history`` in
   ``get_reflex_status``) rather than falling back to ``"local_private"``.
3. ``cns_reflex._spi_read_posix_text``:
   - explicit non-POSIX ``store`` with ``default_scope = "mount:bad/scope"`` (or
     non-string ``default_scope``) raises ``ArtifactLockedError(reason="scope_conflict")``
     for ALL viewers including ``local_cli`` and ``v_super_vault``;
   - explicit non-POSIX ``store`` lacking ``default_scope`` / ``_default_scope``
     (or with blank/``None`` ``default_scope``) fails closed to
     ``SCOPE_LOCAL_PRIVATE`` (raises ``ArtifactLockedError`` for ``public_only``)
     instead of falling back to ``GitPlainStore(..., default_scope=SCOPE_PUBLIC)``.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FW_DIR = REPO_ROOT / "framework"
if str(FW_DIR) not in sys.path:
    sys.path.insert(0, str(FW_DIR))

import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_sqlite  # noqa: E402

_CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_viewer(viewer_id: str, scopes: set[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id=viewer_id, visible=frozenset(scopes))


def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    home_dir = tmp_path / f"home_{name}"
    home_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("CNS_HOME", str(home_dir / ".cns"))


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


class _CustomDefaultScopeNonPosixStore(_AttrlessNonPosixStore):
    def __init__(self, default_scope: object) -> None:
        self.default_scope = default_scope


def test_narrow_scope_monotonic_rejects_invalid_tokens() -> None:
    assert cns_reflex._narrow_scope_monotonic("public", "Mount:Vault") == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", None) == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", "") == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("PUBLIC", "Repo_Private") == "repo_private"
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", "mount:other") == _CONFLICT
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", "local_private") == _CONFLICT
    assert cns_reflex._narrow_scope_monotonic(_CONFLICT, "public") == _CONFLICT
    assert cns_reflex._narrow_scope_monotonic("public", _CONFLICT) == _CONFLICT

    for bad in ("mount:bad/scope", "tenant:a/b", "stream:bad scope", "mount:", "bogus", "private"):
        assert cns_reflex._narrow_scope_monotonic("public", bad) == _CONFLICT, bad
        assert cns_reflex._narrow_scope_monotonic(bad, "public") == _CONFLICT, bad
        assert cns_reflex._narrow_scope_monotonic(bad, None) == _CONFLICT, bad


def test_narrow_visibility_scope_rejects_invalid_namespaced_and_conflict() -> None:
    assert cns_reflex._narrow_visibility_scope("public", "public") == "public"
    assert cns_reflex._narrow_visibility_scope("public", "repo_private") == "repo_private"
    assert cns_reflex._narrow_visibility_scope("public", "tracked", allow_tracked=True) == "repo_private"
    assert cns_reflex._narrow_visibility_scope("public", "tracked", allow_tracked=False) == "local_private"
    assert cns_reflex._narrow_visibility_scope("public", "mount:vault") == "mount:vault"
    assert cns_reflex._narrow_visibility_scope("local_private", "mount:vault") == _CONFLICT
    assert cns_reflex._narrow_visibility_scope("public", "private") == "local_private"
    assert cns_reflex._narrow_visibility_scope("public", "local_private") == "local_private"
    assert cns_reflex._narrow_visibility_scope("public", "internal") == "local_private"
    assert cns_reflex._narrow_visibility_scope("public", "custom_legacy") == "local_private"

    for bad in ("mount:bad/scope", "tenant:bad/id", "stream:bad scope", "mount:", _CONFLICT):
        assert cns_reflex._narrow_visibility_scope("public", bad) == _CONFLICT, bad
        assert cns_reflex._narrow_visibility_scope("repo_private", bad) == _CONFLICT, bad


def test_get_reflex_status_drops_invalid_visibility_dedup_history_for_all_viewers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _isolate_home(tmp_path, monkeypatch, "r42_dedup")
    repo = tmp_path / "repo_r42_dedup"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "repo_id: rfx-r42\nprivacy:\n  repo_posture: public\n",
    )
    _write(
        repo / "specs" / "EPIC_004_PB2" / "_cns" / "EPIC.md",
        "---\nid: EPIC_004_PB2\ntitle: Normal Vault Epic\nscope_id: mount:vault\n---\n",
    )
    state = {
        "schema_version": cns_reflex.REFLEX_SCHEMA_VERSION,
        "updated_at": 1700000000.0,
        "updated_iso": "2026-12-19T00:00:00Z",
        "card_hops": {},
        "hop_counts": {},
        "last_fired_at": {},
        "wake_timestamps": [],
        "counters": {},
        "dedup_history": [
            {"fingerprint": "fp-bad-vis", "dedup_key": "k-bad-vis", "visibility": "mount:bad/scope"},
            {"fingerprint": "fp-bad-tenant", "dedup_key": "k-bad-tenant", "visibility": "tenant:bad/tenant"},
            {"fingerprint": "fp-bad-scope", "dedup_key": "k-bad-scope", "scope_id": "mount:bad/scope"},
            {"fingerprint": "fp-conflict-vis", "dedup_key": "k-conflict-vis", "visibility": _CONFLICT},
            {"fingerprint": "fp-vis-rp", "dedup_key": "k-vis-rp", "visibility": "repo_private"},
            {"fingerprint": "fp-vis-lp", "dedup_key": "k-vis-lp", "visibility": "local_private"},
            {
                "fingerprint": "fp-vault-ok",
                "dedup_key": "k-vault-ok",
                "epic_id": "EPIC_004_PB2",
                "scope_id": "mount:vault",
                "private": True,
            },
        ],
    }
    state_path = repo / ".cns-local" / "reflex_state.json"
    _write(state_path, json.dumps(state, indent=2) + "\n")
    state_path.chmod(0o600)

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_super_vault = _make_viewer("v_super_vault", {"public", "repo_private", "local_private", "mount:vault"})

    for viewer in (v_pub, v_cli, v_vault, v_super_vault):
        st = cns_reflex.get_reflex_status(repo, viewer=viewer)
        assert st["ok"] is True
        keys = {
            str(e.get("dedup_key") or e.get("fingerprint") or "")
            for e in (st.get("recent_events") or [])
            if isinstance(e, dict)
        }
        for bad_key in ("k-bad-vis", "k-bad-tenant", "k-bad-scope", "k-conflict-vis"):
            assert bad_key not in keys, (viewer.viewer_id, bad_key, keys)
        if viewer is v_pub:
            assert keys == set()
        elif viewer is v_cli:
            assert {"k-vis-rp", "k-vis-lp"}.issubset(keys)
            assert "k-vault-ok" not in keys
        elif viewer is v_vault:
            assert {"k-vis-rp", "k-vault-ok"}.issubset(keys)
            assert "k-vis-lp" not in keys
        else:
            assert {"k-vis-rp", "k-vis-lp", "k-vault-ok"}.issubset(keys)


def test_spi_read_posix_text_invalid_non_posix_default_scope_raises_scope_conflict(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_r42_bad_ds"
    doc = repo / "README.md"
    _write(doc, "SECRET_BAD_DS\n")

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_super_vault = _make_viewer("v_super_vault", {"public", "repo_private", "local_private", "mount:vault"})

    for bad_ds in ("mount:bad/scope", "tenant:a/b", _CONFLICT, 123):
        store = _CustomDefaultScopeNonPosixStore(bad_ds)
        for viewer in (v_pub, v_cli, v_super_vault):
            with pytest.raises(cns_storage.ArtifactLockedError) as exc_info:
                cns_reflex._spi_read_posix_text(doc, repo_root=repo, store=store, viewer=viewer)
            assert exc_info.value.reason == "scope_conflict", (bad_ds, viewer.viewer_id, exc_info.value.reason)

    # Also verify via SqliteLocalStore subclass/mutation with invalid default_scope.
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo,
        default_scope="mount:vault",
        in_memory=True,
        lazy_open=True,
    )
    sq_store.default_scope = "mount:bad/scope"
    with pytest.raises(cns_storage.ArtifactLockedError) as exc_info:
        cns_reflex._spi_read_posix_text(doc, repo_root=repo, store=sq_store, viewer=v_cli)
    assert exc_info.value.reason == "scope_conflict"


def test_spi_read_posix_text_attrless_non_posix_store_fails_closed_local_private(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_r42_attrless"
    doc = repo / "README.md"
    _write(doc, "ATTRLESS_SECRET\n")

    v_pub = cns_storage.ViewerContext.public_only()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_cli = cns_storage.ViewerContext.local_cli()

    for store in (
        _AttrlessNonPosixStore(),
        _CustomDefaultScopeNonPosixStore(None),
        _CustomDefaultScopeNonPosixStore(""),
        _CustomDefaultScopeNonPosixStore("   "),
    ):
        for viewer in (v_pub, v_vault):
            with pytest.raises(cns_storage.ArtifactLockedError) as exc_info:
                cns_reflex._spi_read_posix_text(doc, repo_root=repo, store=store, viewer=viewer)
            assert exc_info.value.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE
        assert "ATTRLESS_SECRET" in cns_reflex._spi_read_posix_text(
            doc, repo_root=repo, store=store, viewer=v_cli
        )
