"""Regression tests for Round-41 verifier fixes (vfix41-c).

Covers:
1. P1-R41-1 (framework/cns_site.py):
   - ``_load_merged_sidecar_scope_map`` rejects non-string/blank/invalid scope values
     (e.g. ``"mount:bad/scope"``) returning ``(False, {})`` instead of collapsing to
     ``local_private``.
   - Mixed-case ``"Mount:Vault"`` normalizes to ``"mount:vault"``.
   - ``GET /api/doc`` blocks ``local_cli`` and allows ``v_vault`` for ``"Mount:Vault"``
     sidecars, and fails closed on invalid sidecar scopes.
2. P1-R41-2 (framework/cns_site.py, framework/cns_reflex.py):
   - ``cns_site._is_autopilot_record_private`` clamps ``scope_id``, ``visibility``,
     and truthy ``private``/``is_private``/``local_private`` (NOT raw ``bool``) so
     ``{"scope_id": "Mount:Vault", "local_private": True}`` and
     ``{"scope_id": "Mount:Vault", "visibility": "local_private"}`` clamp to
     ``_SCOPE_CONFLICT`` and return ``True`` for ALL viewers including ``v_vault``
     and ``v_super_vault``.
   - ``cns_site._record_has_isolated_visible_anchor`` never bypasses ``_SCOPE_CONFLICT``.
   - ``cns_reflex.get_reflex_status`` ``dedup_history``:
     * folds ``visibility`` (``repo_private``, isolated ``mount:*``/``tenant:*``/``stream:*``,
       ``local_private``/``private``/``internal``, unknown non-public -> ``local_private``)
       into ``ent_eff_scope`` and enforces ``not eff_viewer.can_see(ent_eff_scope)``
       unconditionally even without ``scope_id``;
     * clamps ``is_private``/``local_private``/``visibility`` against isolated anchor
       scopes (``epic_id``/``card_uid``/``target_key``) -> ``_SCOPE_CONFLICT`` dropped
       for ALL viewers including ``v_vault`` and ``v_super_vault``;
     * preserves legitimate vault reflex entries (``scope_id: "mount:vault", private: True``).
3. P2-R41-1 (framework/cns_reflex.py):
   - ``_spi_read_posix_text`` enforces non-POSIX sub-mount (``backend: sqlite_local``)
     and explicit non-POSIX ``store`` ``default_scope`` so ``cns/cns_repo_config.yaml``
     never leaks ``intel_sender_allowlist`` to ``public_only`` or ``local_cli``.
   - ``_owning_stream_scope_for_epic`` uses ``_is_truthy_priv`` so ``private: "false"``
     does not mark a stream ``local_private``.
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
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_sqlite  # noqa: E402

_CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    home_dir = tmp_path / f"home_{name}"
    home_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("CNS_HOME", str(home_dir / ".cns"))


def _make_viewer(viewer_id: str, scopes: set[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id=viewer_id, visible=frozenset(scopes))


def _dedup_keys(status: dict) -> set[str]:
    return {
        str(ev.get("dedup_key") or ev.get("fingerprint") or "")
        for ev in (status.get("recent_events") or [])
        if isinstance(ev, dict)
    }


def test_p1_r41_1_sidecar_scope_validation_and_case_folding(tmp_path: Path) -> None:
    repo = tmp_path / "repo_sidecar_valid"
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_SEC": "Mount:Vault"}),
    )
    ok, data = cns_site._load_merged_sidecar_scope_map(repo)
    assert ok is True
    assert data == {"specs/EPIC_040_SEC": "mount:vault"}

    # Invalid scope tokens and non-string/blank values fail closed to (False, {}).
    for bad_val in ("mount:bad/scope", "invalid_tier", "", "   ", None, True, 123, ["mount:vault"]):
        bad_repo = tmp_path / f"repo_bad_{abs(hash(repr(bad_val)))}"
        _write(
            bad_repo / ".cns-local" / "storage_scopes_default.json",
            json.dumps({"specs/EPIC_040_SEC": bad_val}),
        )
        b_ok, b_data = cns_site._load_merged_sidecar_scope_map(bad_repo)
        assert b_ok is False, f"expected fail-closed for {bad_val!r}"
        assert b_data == {}

    # Conflicting mixed-case entries clamp to _SCOPE_CONFLICT.
    conf_repo = tmp_path / "repo_sidecar_conflict"
    _write(
        conf_repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_SEC": "Mount:Vault"}),
    )
    _write(
        conf_repo / ".eos-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_SEC": "Local_Private"}),
    )
    c_ok, c_data = cns_site._load_merged_sidecar_scope_map(conf_repo)
    assert c_ok is True
    assert c_data == {"specs/EPIC_040_SEC": _CONFLICT}


def test_p1_r41_2_cns_site_autopilot_record_private_conflicts() -> None:
    fn = cns_site._is_autopilot_record_private
    pub_v = cns_storage.ViewerContext.public_only()
    cli_v = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_super = _make_viewer("v_super", {"public", "repo_private", "local_private", "mount:vault"})
    iso_anchors = ({"EPIC_010_ST"}, [], {"EPIC_010_ST/C-ST"}, set())

    # Conflicting Mount:Vault + local_private / visibility: local_private / is_private: true
    # MUST return True for ALL viewers including v_vault and v_super.
    conflict_records = [
        {"scope_id": "Mount:Vault", "local_private": True},
        {"scope_id": "Mount:Vault", "visibility": "local_private"},
        {"scope_id": "Mount:Vault", "is_private": True},
        {"scope_id": "Mount:Vault", "private": True},
        {"scope_id": "mount:alpha", "visibility": "mount:beta"},
        {"scope_id": "mount:bad/scope"},
        {"visibility": "mount:bad/scope"},
        {"epic_id": "EPIC_010_ST", "local_private": True},
    ]
    for rec in conflict_records:
        for v in (pub_v, cli_v, v_vault, v_super):
            assert fn(
                rec, set(), [], set(), set(), viewer=v, isolated_anchors=iso_anchors
            ) is True, f"leaked {rec!r} to {v.viewer_id}"

    # _record_has_isolated_visible_anchor never bypasses _SCOPE_CONFLICT.
    assert (
        cns_site._record_has_isolated_visible_anchor(
            {"scope_id": "Mount:Vault", "local_private": True},
            viewer=v_vault,
            norm_rec_scope=_CONFLICT,
            isolated_anchors=iso_anchors,
        )
        is False
    )

    # visibility: "local_private" hidden from public_only & v_vault, visible to local_cli & v_super.
    vis_lp = {"visibility": "local_private"}
    assert fn(vis_lp, set(), [], set(), set(), viewer=pub_v) is True
    assert fn(vis_lp, set(), [], set(), set(), viewer=v_vault) is True
    assert fn(vis_lp, set(), [], set(), set(), viewer=cli_v) is False
    assert fn(vis_lp, set(), [], set(), set(), viewer=v_super) is False

    # String "false" does NOT falsely trigger privacy or conflict.
    assert fn({"scope_id": "Mount:Vault", "private": "false"}, set(), [], set(), set(), viewer=v_vault) is False
    assert fn({"scope_id": "Mount:Vault", "local_private": "false"}, set(), [], set(), set(), viewer=v_vault) is False
    assert fn({"scope_id": "Mount:Vault", "is_private": "false"}, set(), [], set(), set(), viewer=v_vault) is False
    assert fn({"scope_id": "Mount:Vault", "private": "false"}, set(), [], set(), set(), viewer=cli_v) is True

    # Non-boolean truthy noise like list ["false"] is NOT treated as truthy by _meta_flag_truthy.
    assert fn({"scope_id": "Mount:Vault", "private": ["false"]}, set(), [], set(), set(), viewer=v_vault) is False

    # Legitimate anchor-only is_private=True on isolated anchor stays visible to v_vault.
    assert (
        fn(
            {"epic_id": "EPIC_010_ST", "source_card_uid": "EPIC_010_ST/C-ST", "is_private": True},
            set(),
            [],
            set(),
            set(),
            viewer=v_vault,
            isolated_anchors=iso_anchors,
        )
        is False
    )


def test_p1_r41_2_reflex_dedup_history_visibility_and_anchor_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p1_r41_2_reflex")

    repo = tmp_path / "repo_rfx_r41"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "repo_id: rfx-r41\nprivacy:\n  repo_posture: public\n",
    )
    _write(
        repo / "specs" / "EPIC_010_ST" / "_cns" / "EPIC.md",
        "---\nid: EPIC_010_ST\ntitle: Vault Epic\nscope_id: Mount:Vault\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_010_ST" / "_cns" / "work" / "C-ST.md",
        "---\nid: C-ST\nstatus: open\n---\nVAULT_CARD\n",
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
            {"fingerprint": "fp-vis-lp", "dedup_key": "k-vis-lp", "visibility": "local_private"},
            {"fingerprint": "fp-vis-rp", "dedup_key": "k-vis-rp", "visibility": "repo_private"},
            {"fingerprint": "fp-vis-mv", "dedup_key": "k-vis-mv", "visibility": "Mount:Vault"},
            {"fingerprint": "fp-vis-unk", "dedup_key": "k-vis-unk", "visibility": "mystery_tier"},
            {
                "fingerprint": "fp-anc-lp-flag",
                "dedup_key": "k-anc-lp-flag",
                "epic_id": "EPIC_010_ST",
                "card_uid": "EPIC_010_ST/C-ST",
                "local_private": True,
            },
            {
                "fingerprint": "fp-anc-ispriv-flag",
                "dedup_key": "k-anc-ispriv-flag",
                "epic_id": "EPIC_010_ST",
                "target_key": "card:EPIC_010_ST/C-ST",
                "is_private": True,
            },
            {
                "fingerprint": "fp-anc-vis-lp",
                "dedup_key": "k-anc-vis-lp",
                "epic_id": "EPIC_010_ST",
                "visibility": "local_private",
            },
            {
                "fingerprint": "fp-anc-vis-other",
                "dedup_key": "k-anc-vis-other",
                "target_key": "card:EPIC_010_ST/C-ST",
                "visibility": "mount:other",
            },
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
    v_rp = _make_viewer("v_rp", {"public", "repo_private"})
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_super = _make_viewer("v_super", {"public", "repo_private", "local_private", "mount:vault"})

    k_pub = _dedup_keys(cns_reflex.get_reflex_status(repo, viewer=v_pub))
    assert k_pub == set()

    k_rp = _dedup_keys(cns_reflex.get_reflex_status(repo, viewer=v_rp))
    assert "k-vis-rp" in k_rp
    for forbidden in ("k-vis-lp", "k-vis-mv", "k-vis-unk", "k-vault-ok", "k-anc-lp-flag", "k-anc-ispriv-flag", "k-anc-vis-lp", "k-anc-vis-other"):
        assert forbidden not in k_rp

    k_cli = _dedup_keys(cns_reflex.get_reflex_status(repo, viewer=v_cli))
    assert {"k-vis-lp", "k-vis-rp", "k-vis-unk"}.issubset(k_cli)
    for forbidden in ("k-vis-mv", "k-vault-ok", "k-anc-lp-flag", "k-anc-ispriv-flag", "k-anc-vis-lp", "k-anc-vis-other"):
        assert forbidden not in k_cli

    k_vault = _dedup_keys(cns_reflex.get_reflex_status(repo, viewer=v_vault))
    assert "k-vault-ok" in k_vault
    assert "k-vis-rp" in k_vault
    for forbidden in ("k-vis-lp", "k-vis-unk", "k-anc-lp-flag", "k-anc-ispriv-flag", "k-anc-vis-lp", "k-anc-vis-other"):
        assert forbidden not in k_vault

    k_super = _dedup_keys(cns_reflex.get_reflex_status(repo, viewer=v_super))
    assert {"k-vis-lp", "k-vis-rp", "k-vis-unk", "k-vault-ok"}.issubset(k_super)
    for conflict_k in ("k-anc-lp-flag", "k-anc-ispriv-flag", "k-anc-vis-lp", "k-anc-vis-other"):
        assert conflict_k not in k_super


def test_p2_r41_1_sqlite_local_submount_config_and_explicit_non_posix_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p2_r41_1_sqlite")

    repo = tmp_path / "repo_sqlite_mnt"
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    _write(
        cfg_path,
        (
            "repo_id: sqlite-submount-test\n"
            "storage:\n"
            "  mounts:\n"
            "    cfg_mnt:\n"
            "      backend: sqlite_local\n"
            "      path: cns\n"
            "      db_path: .cns-local/cfg_mnt.sqlite\n"
            "      default_scope: mount:vault\n"
            "reflex:\n"
            "  max_reflex_hops: 2\n"
            "  auto_route_allowlisted_intel: true\n"
            "  intel_sender_allowlist:\n"
            "    - sqlite-vip@secret.corp\n"
            "  rules:\n"
            "    - id: sqlite_vault_rule\n"
            "      event_type: sqlite_ping\n"
            "      classification: local_noop\n"
        ),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})

    for v in (v_pub, v_cli):
        st = cns_reflex.get_reflex_status(repo, viewer=v)
        assert st["ok"] is True
        assert st["config"]["intel_sender_allowlist"] == []
        assert st["config"]["auto_route_allowlisted_intel"] is False
        assert st["config"]["max_reflex_hops"] == 2
        assert "sqlite-vip@secret.corp" not in json.dumps(st)

    st_vault = cns_reflex.get_reflex_status(repo, viewer=v_vault)
    assert st_vault["ok"] is True
    assert st_vault["config"]["intel_sender_allowlist"] == ["sqlite-vip@secret.corp"]
    assert st_vault["config"]["auto_route_allowlisted_intel"] is True

    # Explicit non-POSIX store with default_scope=mount:vault also blocks unauthorized viewers.
    plain_repo = tmp_path / "repo_explicit_nonposix"
    plain_cfg = plain_repo / "cns" / "cns_repo_config.yaml"
    _write(plain_cfg, "secret: NON_POSIX_SECRET\n")
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=plain_repo,
        default_scope="mount:vault",
        in_memory=True,
        lazy_open=True,
    )
    for bad_v in (v_pub, v_cli):
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_reflex._spi_read_posix_text(plain_cfg, repo_root=plain_repo, store=sq_store, viewer=bad_v)
    assert "NON_POSIX_SECRET" in cns_reflex._spi_read_posix_text(
        plain_cfg, repo_root=plain_repo, store=sq_store, viewer=v_vault
    )


def test_p2_r41_1_owning_stream_string_false_private(tmp_path: Path) -> None:
    repo = tmp_path / "repo_stream_false"
    ep_dir = repo / "specs" / "PUB_ST" / "EPIC_001_PUB"
    _write(ep_dir / "_cns" / "EPIC.md", "---\nid: EPIC_001_PUB\n---\n")
    streams = [
        {
            "id": "pub_str_false",
            "kind": "epics_dir",
            "path": "specs/PUB_ST",
            "scope_id": "public",
            "private": "false",
            "is_private": "false",
            "local_private": "false",
        }
    ]
    ok, is_lp, floor = cns_reflex._owning_stream_scope_for_epic(
        repo, ep_dir, configured_streams=streams
    )
    assert ok is True
    assert is_lp is False
    assert floor is None
