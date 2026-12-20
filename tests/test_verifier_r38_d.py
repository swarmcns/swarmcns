"""Regression tests for Round-38 verifier fixes P1-R38-3 and P2-R38-1.

Covers:
1. ``P1-R38-3`` (``framework/cns_storage_git.py``):
   - Sidecar key normalization (``replace("\\\\", "/").strip("/")``) for
     trailing/leading slashes and backslashes across ``.cns-local`` and
     legacy ``.eos-local`` sidecars.
   - Same-sidecar duplicate key merging via ``_clamp_boundary_scope``
     (monotonic narrowing and ``_SCOPE_CONFLICT`` preservation on conflict).
   - ``_persist_scope_map_locked`` preservation of same-sidecar duplicate
     conflicting raw keys (never emits ``__cns_scope_conflict__`` and never
     silently drops a conflicting lock).
   - Fail-closed rejection (``StorageError``) of empty, whitespace-only,
     null-byte, ``..``, ``.``, and empty-segment sidecar keys.
2. ``P2-R38-1`` (``framework/cns_reflex.py``):
   - ``evaluate_reflexes``, ``reflex_tick``, and
     ``get_reflex_status`` succeed under root
     ``storage.default_scope: mount:vault`` for cleared (``v_vault``) and
     restricted (``public_only``, ``local_cli``) viewers without raising
     ``ArtifactLockedError``, while honoring config bounds and exposing zero
     out-of-scope events.
   - Symlinked ``cns/cns_repo_config.yaml`` is still refused with a warning.
   - Locked non-POSIX (off-disk) repo config still re-raises
     ``ArtifactLockedError``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FW_DIR = REPO_ROOT / "framework"
if str(FW_DIR) not in sys.path:
    sys.path.insert(0, str(FW_DIR))

import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _bump_mtime(path: Path, delta: float = 2.0) -> None:
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + delta))


def _make_viewer(name: str, scopes: set[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext.create(name, visible=frozenset(scopes))


def _event_card_ids(res: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for bucket in (
        "events",
        "wake_recommendations",
        "suppressed_events",
        "shadow_observations",
        "local_noops",
    ):
        for ev in res.get(bucket) or []:
            if isinstance(ev, dict):
                cid = str(ev.get("card_id") or "").strip()
                if cid:
                    out.add(cid)
    return out


def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    fake_home = tmp_path / f"home_{name}"
    (fake_home / ".cns").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_MASTER_POLICY_PATH", raising=False)
    monkeypatch.delenv("EOS_MASTER_POLICY_PATH", raising=False)


def _seed_epic(repo: Path, epic_id: str, card_id: str = "S1", *, extra_card_fm: str = "") -> Path:
    ep = repo / "specs" / epic_id / "_cns"
    _write(
        ep / "EPIC.md",
        f"---\nid: {epic_id}\ntitle: Epic {epic_id}\nstatus: active\n---\n\n# {epic_id}\n",
    )
    return _write(
        ep / "work" / f"{card_id}.md",
        (
            f"---\nid: {card_id}\ntitle: Card {card_id} in {epic_id}\nstatus: todo\n"
            f"{extra_card_fm}---\n\nSECRET_BODY_{epic_id}_{card_id}\n"
        ),
    )


def test_p1_r38_3_sidecar_normalizes_slashes_and_backslashes(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_norm"
    c_trl = _seed_epic(repo, "EPIC_040_TRL")
    c_lsl = _seed_epic(repo, "EPIC_041_LSL")
    c_bsl = _seed_epic(repo, "EPIC_042_BSL")
    c_crd = _seed_epic(repo, "EPIC_045_CRD")
    c_pub = _seed_epic(repo, "EPIC_046_PUB")

    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_040_TRL/": "mount:secret",
                    "/specs/EPIC_041_LSL/": "mount:secret",
                    "specs\\EPIC_042_BSL\\": "mount:secret",
                    "specs/EPIC_045_CRD/_cns/work/S1.md/": "mount:secret",
                },
            }
        ),
    )

    store = cns_storage_git.GitPlainStore(repo)
    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_secret = _make_viewer("v_secret", {"public", "mount:secret"})

    for card_path in (c_trl, c_lsl, c_bsl, c_crd):
        rel = card_path.relative_to(repo).as_posix()
        ref = cns_storage.ObjRef("git_plain", "default", rel)
        for denied_v in (v_pub, v_cli):
            res = store.read(ref, viewer=denied_v)
            assert isinstance(res, cns_storage.Locked), (rel, denied_v.viewer_id, res)
            assert res.scope_id == "mount:secret", (rel, res)
            with pytest.raises(cns_storage.ArtifactLockedError):
                store.read_local_path_bounded(card_path, viewer=denied_v)
        ok_res = store.read(ref, viewer=v_secret)
        assert isinstance(ok_res, cns_storage.Readable), (rel, ok_res)
        assert ok_res.scope_id == "mount:secret"
        raw, _trunc = store.read_local_path_bounded(card_path, viewer=v_secret)
        assert b"SECRET_BODY_" in raw

    # Unlisted public epic remains readable.
    pub_ref = cns_storage.ObjRef("git_plain", "default", c_pub.relative_to(repo).as_posix())
    assert isinstance(store.read(pub_ref, viewer=v_pub), cns_storage.Readable)


def test_p1_r38_3_sidecar_duplicate_normalized_keys_merge_and_persist_conflict(
    tmp_path: Path,
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_dup"
    c_conf = _seed_epic(repo, "EPIC_040_TRL")
    c_narrow = _seed_epic(repo, "EPIC_044_NR")
    c_agree = _seed_epic(repo, "EPIC_043_AG")
    c_other = _seed_epic(repo, "EPIC_049_OTH")

    sidecar = _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps(
            {
                "version": 1,
                "scopes": {
                    "specs/EPIC_040_TRL": "mount:a",
                    "specs/EPIC_040_TRL/": "mount:b",
                    "specs/EPIC_044_NR": "public",
                    "specs/EPIC_044_NR/": "mount:secret",
                    "specs/EPIC_043_AG": "mount:secret",
                    "specs/EPIC_043_AG/": "mount:secret",
                },
            }
        ),
    )

    store = cns_storage_git.GitPlainStore(repo)
    with store._lock:
        smap = dict(store._load_scope_map_locked())
    assert smap["specs/EPIC_040_TRL"] == cns_storage_git._SCOPE_CONFLICT
    assert smap["specs/EPIC_044_NR"] == "mount:secret"
    assert smap["specs/EPIC_043_AG"] == "mount:secret"

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_a = _make_viewer("v_a", {"public", "repo_private", "local_private", "mount:a"})
    v_b = _make_viewer("v_b", {"public", "repo_private", "local_private", "mount:b"})
    v_all = _make_viewer(
        "v_all", {"public", "repo_private", "local_private", "mount:a", "mount:b", "mount:secret"}
    )

    ref_conf = cns_storage.ObjRef("git_plain", "default", c_conf.relative_to(repo).as_posix())
    for v in (v_pub, v_cli, v_a, v_b, v_all):
        res = store.read(ref_conf, viewer=v)
        assert isinstance(res, cns_storage.Locked), (v.viewer_id, res)
        assert res.reason == "scope_conflict", (v.viewer_id, res)

    ref_narrow = cns_storage.ObjRef("git_plain", "default", c_narrow.relative_to(repo).as_posix())
    assert isinstance(store.read(ref_narrow, viewer=v_pub), cns_storage.Locked)
    assert isinstance(store.read(ref_narrow, viewer=v_all), cns_storage.Readable)

    ref_agree = cns_storage.ObjRef("git_plain", "default", c_agree.relative_to(repo).as_posix())
    assert isinstance(store.read(ref_agree, viewer=v_pub), cns_storage.Locked)
    assert isinstance(store.read(ref_agree, viewer=v_all), cns_storage.Readable)

    # Trigger _persist_scope_map_locked via an unrelated write and verify the
    # raw conflicting pair is preserved without emitting the internal sentinel.
    ref_other = cns_storage.ObjRef("git_plain", "default", c_other.relative_to(repo).as_posix())
    store.write_cas(
        ref_other,
        c_other.read_text(encoding="utf-8") + "\nupdated\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="repo_private",
    )
    persisted = json.loads(sidecar.read_text(encoding="utf-8"))
    scopes_on_disk = persisted["scopes"]
    assert cns_storage_git._SCOPE_CONFLICT not in scopes_on_disk.values()
    assert scopes_on_disk["specs/EPIC_040_TRL"] == "mount:a"
    assert scopes_on_disk["specs/EPIC_040_TRL/"] == "mount:b"
    assert scopes_on_disk[ref_other.logical_key] == "repo_private"

    # Fresh store reload keeps EPIC_040_TRL locked as scope_conflict.
    fresh_store = cns_storage_git.GitPlainStore(repo)
    fresh_res = fresh_store.read(ref_conf, viewer=v_all)
    assert isinstance(fresh_res, cns_storage.Locked)
    assert fresh_res.reason == "scope_conflict"


def test_p1_r38_3_legacy_eos_sidecar_duplicate_conflict_locks_all_viewers(tmp_path: Path) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_eos_dup"
    card = _seed_epic(repo, "EPIC_040_EOS")
    _write(
        repo / ".eos-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_EOS": "mount:x", "specs/EPIC_040_EOS/": "mount:y"}),
    )
    store = cns_storage_git.GitPlainStore(repo)
    ref = cns_storage.ObjRef("git_plain", "default", card.relative_to(repo).as_posix())
    v_all = _make_viewer("v_all", {"public", "repo_private", "local_private", "mount:x", "mount:y"})
    res = store.read(ref, viewer=v_all)
    assert isinstance(res, cns_storage.Locked)
    assert res.reason == "scope_conflict"


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "   ",
        "/",
        "\\\\",
        "specs/../secret",
        "../secret",
        "..",
        "specs/a\x00b",
        "specs//EPIC_040_TRL",
        "specs/./EPIC_040_TRL",
        "./specs/EPIC_040_TRL",
    ],
)
def test_p1_r38_3_sidecar_rejects_invalid_keys(tmp_path: Path, bad_key: str) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    repo = tmp_path / "repo_bad_key"
    _seed_epic(repo, "EPIC_040_BAD")
    sidecar = _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({bad_key: "mount:secret"}),
    )
    store = cns_storage_git.GitPlainStore(repo)
    with pytest.raises(cns_storage.StorageError):
        with store._lock:
            store._load_scope_map_locked()

    # Recovering to a valid sidecar reloads cleanly.
    sidecar.write_text(json.dumps({"specs/EPIC_040_BAD/": "mount:secret"}), encoding="utf-8")
    _bump_mtime(sidecar)
    with store._lock:
        assert store._load_scope_map_locked()["specs/EPIC_040_BAD"] == "mount:secret"


def test_p2_r38_1_reflex_handles_root_mount_default_scope_without_crashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p2_r38_1")

    repo = tmp_path / "repo_vault_root"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "repo_id: vault-root-test\n"
            "storage:\n"
            "  default_scope: mount:vault\n"
            "reflex:\n"
            "  max_reflex_hops: 2\n"
        ),
    )
    _seed_epic(repo, "EPIC_060_VLT", "S1-VAULT-FAIL", extra_card_fm="verify_status: failed\n")
    _write(
        repo / ".cns-local" / "reflex_state.json",
        json.dumps(
            {
                "version": 1,
                "dedup_history": [],
                "card_hops": {"EPIC_060_VLT/S1-VAULT-FAIL": 1},
            }
        ),
    )

    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()

    r_vault = cns_reflex.evaluate_reflexes(repo, viewer=v_vault)
    assert r_vault["ok"] is True
    assert r_vault["max_reflex_hops"] == 2
    assert "S1-VAULT-FAIL" in _event_card_ids(r_vault)

    for v in (v_pub, v_cli):
        r = cns_reflex.evaluate_reflexes(repo, viewer=v)
        assert r["ok"] is True
        assert r["max_reflex_hops"] == 2
        assert _event_card_ids(r) == set(), (v.viewer_id, r)

        r18 = cns_reflex.reflex_tick(repo, dry_run=True, viewer=v)
        assert r18["ok"] is True
        assert _event_card_ids(r18) == set(), (v.viewer_id, r18)

        st = cns_reflex.get_reflex_status(repo, viewer=v)
        assert st["ok"] is True
        assert st["config"]["max_reflex_hops"] == 2
        assert "EPIC_060_VLT/S1-VAULT-FAIL" not in (st.get("card_hops") or {})

    r18_vault = cns_reflex.reflex_tick(repo, dry_run=True, viewer=v_vault)
    assert r18_vault["ok"] is True
    assert "S1-VAULT-FAIL" in _event_card_ids(r18_vault)

    st_vault = cns_reflex.get_reflex_status(repo, viewer=v_vault)
    assert st_vault["ok"] is True
    assert st_vault["config"]["max_reflex_hops"] == 2


def test_p2_r38_1_symlinked_repo_config_still_refused_and_offdisk_lock_reraises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p2_r38_1_edge")

    # 1. Symlinked cns/cns_repo_config.yaml must still be refused with warning.
    repo_sym = tmp_path / "repo_sym"
    outside_cfg = _write(tmp_path / "outside.yaml", "reflex:\n  max_reflex_hops: 1\n")
    (repo_sym / "cns").mkdir(parents=True)
    (repo_sym / "cns" / "cns_repo_config.yaml").symlink_to(outside_cfg)

    cfg, _rules, warns = cns_reflex._load_reflex_config(repo_sym)
    assert any("symlink" in w.lower() for w in warns), warns
    assert cfg["max_reflex_hops"] == cns_reflex.DEFAULT_MAX_REFLEX_HOPS

    # 2. If shared_path is NOT a regular POSIX file and _safe_load_yaml_dict raises
    # ArtifactLockedError (e.g. locked non-POSIX backend artifact), re-raise loudly.
    repo_locked = tmp_path / "repo_locked"
    cfg_path = _write(repo_locked / "cns" / "cns_repo_config.yaml", "reflex:\n  max_reflex_hops: 2\n")

    def _raise_locked(*_args: Any, **_kwargs: Any) -> Any:
        raise cns_storage.ArtifactLockedError("locked in non-posix store", scope_id="mount:vault")

    monkeypatch.setattr(cns_reflex, "_find_shared_repo_config_path", lambda _root: cfg_path.with_name("missing.yaml"))
    monkeypatch.setattr(cns_reflex, "_safe_load_yaml_dict", _raise_locked)
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_reflex._load_reflex_config(repo_locked)
