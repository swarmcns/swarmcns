"""Regression tests for Round-42 verifier fixes (vfix42-b, cns_site.py slice).

Covers:
1. P1-R42-1 (b) — ``framework/cns_site.py`` (``_filter_reflex_status_for_viewer``,
   ``_is_autopilot_record_private``, ``_clamp_meta_explicit_scope``):
   - Real ``mount:vault`` reflex events carrying BOTH ``scope_id: "mount:vault"`` AND
     generic ``private: True`` (written by ``cns_reflex.reflex_tick``) STAY VISIBLE
     to ``v_vault`` and ``v_all``, and hidden from ``public_only`` and ``lp_only``.
   - Explicit ``is_private: True``, ``local_private: True``, ``visibility: "local_private"``,
     and ``visibility: "private"`` combined with ``scope_id: "mount:vault"`` STILL clamp
     to ``_SCOPE_CONFLICT`` and are dropped for ALL viewers including ``v_vault`` and
     ``v_super_vault``.
   - Default ``_is_autopilot_record_private(..., include_private_key=True)`` keeps
     clamping ``{"scope_id": "Mount:Vault", "private": True}`` to ``_SCOPE_CONFLICT``.
   - Live ``GET /api/autopilot/status`` round-trip verifies end-to-end dashboard parity.
2. P1-R42-1 (c) — Cross-boundary isolated-anchor + ``visibility: "local_private"`` /
   ``visibility: "private"`` / ``local_private: True`` / ``scope_id: "local_private"``:
   - ALWAYS checked against ``_record_has_isolated_visible_anchor`` and dropped for ALL
     viewers including ``v_super_vault``, while non-isolated ``EPIC_001_PUB`` with
     ``visibility: "local_private"`` remains visible to ``local_cli`` and ``v_super_vault``.
   - Legitimate anchor-only ``is_private: True`` on isolated vault anchors stays visible
     to ``v_vault``.
3. P2-R42-1 — ``cns_site.py`` replaces raw ``bool(...get("private"...))`` with
   ``_meta_flag_truthy(...)`` so string ``private: "false"`` is treated as ``False``
   in ``build_site``, ``export_public_progress``, and ``_collect_autopilot_scope_index``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FW_DIR = REPO_ROOT / "framework"
for _p in (str(FW_DIR), str(REPO_ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_reflex  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
from test_verifier_r9_v260_a import _invoke_site  # noqa: E402
from test_verifier_r10_v260_a import _make_r10_repo  # noqa: E402


def _make_viewer(viewer_id: str, scopes: set[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id=viewer_id, visible=frozenset(scopes))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _event_fps(filtered: dict) -> set[str]:
    return {
        str(ev.get("fingerprint") or "")
        for ev in (filtered.get("recent_events") or [])
        if isinstance(ev, dict)
    }


def test_p1_r42_1_filter_reflex_preserves_vault_private_true_and_blocks_conflicts() -> None:
    pub_v = cns_storage.ViewerContext.public_only()
    lp_only_v = _make_viewer("lp_only", {"public", "repo_private", "local_private"})
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_all = _make_viewer("v_all", {"public", "repo_private", "local_private", "mount:vault"})
    iso_anchors = ({"EPIC_010_ST"}, [], {"EPIC_010_ST/C-ST"}, set())

    reflex = {
        "recent_events": [
            {
                "fingerprint": "fp-mnt-priv-ok",
                "epic_id": "EPIC_010_ST",
                "card_id": "C-ST",
                "scope_id": "mount:vault",
                "private": True,
                "target_key": "card:EPIC_010_ST/C-ST",
            },
            {
                "fingerprint": "fp-mnt-mixed-ok",
                "epic_id": "EPIC_010_ST",
                "scope_id": "Mount:Vault",
                "private": True,
                "metadata": {"scope_id": "mount:vault", "private": True},
            },
            {
                "fingerprint": "fp-mnt-is-priv-conflict",
                "epic_id": "EPIC_010_ST",
                "scope_id": "mount:vault",
                "private": True,
                "is_private": True,
            },
            {
                "fingerprint": "fp-mnt-lp-conflict",
                "epic_id": "EPIC_010_ST",
                "scope_id": "mount:vault",
                "private": True,
                "local_private": True,
            },
            {
                "fingerprint": "fp-mnt-vis-lp-conflict",
                "epic_id": "EPIC_010_ST",
                "scope_id": "mount:vault",
                "private": True,
                "visibility": "local_private",
            },
            {
                "fingerprint": "fp-mnt-vis-priv-conflict",
                "epic_id": "EPIC_010_ST",
                "scope_id": "mount:vault",
                "visibility": "private",
            },
            {
                "fingerprint": "fp-mnt-meta-is-priv-conflict",
                "epic_id": "EPIC_010_ST",
                "scope_id": "mount:vault",
                "metadata": {"scope_id": "mount:vault", "is_private": True},
            },
            {
                "fingerprint": "fp-pub-priv-lp-only",
                "epic_id": "EPIC_001_PUB",
                "private": True,
            },
            {
                "fingerprint": "fp-iso-anchor-vis-lp",
                "epic_id": "EPIC_010_ST",
                "visibility": "local_private",
            },
            {
                "fingerprint": "fp-iso-anchor-vis-lp-and-flag",
                "epic_id": "EPIC_010_ST",
                "visibility": "local_private",
                "local_private": True,
            },
            {
                "fingerprint": "fp-anchor-only-is-priv-ok",
                "epic_id": "EPIC_010_ST",
                "source_card_uid": "EPIC_010_ST/C-ST",
                "is_private": True,
            },
        ],
        "rules": [
            {"id": "r-mnt-ok", "scope_id": "mount:vault", "private": True, "enabled": True},
            {"id": "r-mnt-bad", "scope_id": "mount:vault", "local_private": True, "enabled": True},
        ],
        "dedup_history_count": 11,
        "config": {"rules_count": 2, "enabled_rules_count": 2},
    }

    # public_only: sees none of the private/vault/conflict events or rules
    f_pub = cns_site._filter_reflex_status_for_viewer(
        reflex, set(), [], set(), set(), viewer=pub_v, check_is_private_flag=True, isolated_anchors=iso_anchors
    )
    assert _event_fps(f_pub) == set()
    assert f_pub["rules"] == []

    # lp_only: EPIC_010_ST is blocked (mount:vault not visible); sees only the public-anchored private:True event
    f_lp = cns_site._filter_reflex_status_for_viewer(
        reflex, {"EPIC_010_ST"}, [], set(), set(), viewer=lp_only_v, check_is_private_flag=False, isolated_anchors=None
    )
    assert _event_fps(f_lp) == {"fp-pub-priv-lp-only"}
    assert f_lp["rules"] == []

    # v_vault: sees legitimate mount:vault + private:True (incl. nested metadata) & anchor-only is_private:True
    f_vlt = cns_site._filter_reflex_status_for_viewer(
        reflex, set(), [], set(), set(), viewer=v_vault, check_is_private_flag=False, isolated_anchors=iso_anchors
    )
    assert _event_fps(f_vlt) == {"fp-mnt-priv-ok", "fp-mnt-mixed-ok", "fp-anchor-only-is-priv-ok"}
    assert [r["id"] for r in f_vlt["rules"]] == ["r-mnt-ok"]

    # v_all: sees vault events + public-anchored LP event, NEVER sees any conflict
    f_all = cns_site._filter_reflex_status_for_viewer(
        reflex, set(), [], set(), set(), viewer=v_all, check_is_private_flag=False, isolated_anchors=iso_anchors
    )
    assert _event_fps(f_all) == {
        "fp-mnt-priv-ok",
        "fp-mnt-mixed-ok",
        "fp-anchor-only-is-priv-ok",
        "fp-pub-priv-lp-only",
    }
    assert [r["id"] for r in f_all["rules"]] == ["r-mnt-ok"]


def test_p1_r42_1_isolated_anchor_visibility_local_private_conflicts_and_default_strict() -> None:
    fn = cns_site._is_autopilot_record_private
    pub_v = cns_storage.ViewerContext.public_only()
    cli_v = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_super = _make_viewer("v_super", {"public", "repo_private", "local_private", "mount:vault"})
    iso_anchors = ({"EPIC_010_ST"}, [], {"EPIC_010_ST/C-ST"}, set())

    # Default include_private_key=True still clamps mount:vault + private:True to conflict.
    for v in (pub_v, cli_v, v_vault, v_super):
        assert fn(
            {"scope_id": "Mount:Vault", "private": True},
            set(),
            [],
            set(),
            set(),
            viewer=v,
            isolated_anchors=iso_anchors,
        ) is True

    # With include_private_key=False, mount:vault + private:True is visible to v_vault and v_super only.
    assert fn(
        {"scope_id": "Mount:Vault", "private": True},
        set(), [], set(), set(), viewer=pub_v, isolated_anchors=iso_anchors, include_private_key=False,
    ) is True
    assert fn(
        {"scope_id": "Mount:Vault", "private": True},
        set(), [], set(), set(), viewer=cli_v, isolated_anchors=iso_anchors, include_private_key=False,
    ) is True
    assert fn(
        {"scope_id": "Mount:Vault", "private": True},
        set(), [], set(), set(), viewer=v_vault, isolated_anchors=iso_anchors, include_private_key=False,
    ) is False
    assert fn(
        {"scope_id": "Mount:Vault", "private": True},
        set(), [], set(), set(), viewer=v_super, isolated_anchors=iso_anchors, include_private_key=False,
    ) is False

    # Cross-boundary isolated-anchor + visibility: local_private/private/local_private:True
    # MUST be hidden for ALL viewers including v_super, under BOTH include_private_key settings.
    iso_conflicts = [
        {"epic_id": "EPIC_010_ST", "visibility": "local_private"},
        {"epic_id": "EPIC_010_ST", "visibility": "local_private", "local_private": True},
        {"epic_id": "EPIC_010_ST", "visibility": "private"},
        {"epic_id": "EPIC_010_ST", "local_private": True},
        {"epic_id": "EPIC_010_ST", "scope_id": "local_private"},
        {"card_uid": "EPIC_010_ST/C-ST", "visibility": "local_private"},
        {"card_uid": "EPIC_010_ST/C-ST", "visibility": "local_private", "local_private": True},
    ]
    for rec in iso_conflicts:
        for inc_priv in (True, False):
            for v in (pub_v, cli_v, v_vault, v_super):
                assert fn(
                    rec,
                    set(),
                    [],
                    set(),
                    set(),
                    viewer=v,
                    isolated_anchors=iso_anchors,
                    include_private_key=inc_priv,
                ) is True, f"leaked {rec!r} (include_private_key={inc_priv}) to {v.viewer_id}"

    # Non-isolated epic + visibility: local_private remains visible to local_cli & v_super only.
    pub_ep_lp = {"epic_id": "EPIC_001_PUB", "visibility": "local_private"}
    assert fn(pub_ep_lp, set(), [], set(), set(), viewer=pub_v, isolated_anchors=iso_anchors) is True
    assert fn(pub_ep_lp, set(), [], set(), set(), viewer=v_vault, isolated_anchors=iso_anchors) is True
    assert fn(pub_ep_lp, set(), [], set(), set(), viewer=cli_v, isolated_anchors=iso_anchors) is False
    assert fn(pub_ep_lp, set(), [], set(), set(), viewer=v_super, isolated_anchors=iso_anchors) is False


def test_p1_r42_1_live_api_autopilot_status_vault_reflex_event_parity(tmp_path: Path) -> None:
    repo = _make_r10_repo(tmp_path)
    reflex_path = repo / ".cns-local" / "reflex_state.json"
    reflex_path.parent.mkdir(parents=True, exist_ok=True)
    reflex_state = {
        "schema_version": cns_reflex.REFLEX_SCHEMA_VERSION,
        "updated_at": 1700000000.0,
        "updated_iso": "2026-12-19T00:00:00Z",
        "card_hops": {},
        "hop_counts": {},
        "last_fired_at": {},
        "dedup_history": [
            {
                "fingerprint": "fp-live-mnt-ok",
                "epic_id": "EPIC_006_MNT",
                "card_id": "S1-MNT",
                "scope_id": "mount:vault",
                "private": True,
                "summary": "LIVE_MNT_REFLEX_VISIBLE",
                "target_key": "card:EPIC_006_MNT/S1-MNT",
                "hop_key": "wake_on:card:EPIC_006_MNT/S1-MNT",
            },
            {
                "fingerprint": "fp-live-mnt-conflict-vis-lp",
                "epic_id": "EPIC_006_MNT",
                "visibility": "local_private",
                "summary": "LIVE_MNT_VIS_LP_CONFLICT_HIDDEN",
            },
            {
                "fingerprint": "fp-live-mnt-conflict-is-priv",
                "epic_id": "EPIC_006_MNT",
                "scope_id": "mount:vault",
                "is_private": True,
                "summary": "LIVE_MNT_IS_PRIV_CONFLICT_HIDDEN",
            },
        ],
        "wake_timestamps": [],
        "counters": {},
    }
    reflex_path.write_text(json.dumps(reflex_state), encoding="utf-8")
    os.chmod(reflex_path, 0o600)

    v_all = _make_viewer("v_all", {"public", "repo_private", "local_private", "mount:vault"})
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=v_all,
    )
    try:
        for hdr_scopes, expect_visible in (
            ("public", False),
            ("public,repo_private,local_private", False),
            ("public,mount:vault", True),
            ("public,repo_private,local_private,mount:vault", True),
        ):
            st, _, body = _invoke_site(
                srv, "GET", "/api/autopilot/status", headers={"X-CNS-Scopes": hdr_scopes}
            )
            assert st == 200
            raw = body.decode("utf-8")
            assert ("LIVE_MNT_REFLEX_VISIBLE" in raw) is expect_visible, (hdr_scopes, raw[:400])
            assert "LIVE_MNT_VIS_LP_CONFLICT_HIDDEN" not in raw, hdr_scopes
            assert "LIVE_MNT_IS_PRIV_CONFLICT_HIDDEN" not in raw, hdr_scopes
    finally:
        srv.server_close()


def test_p2_r42_1_cns_site_string_false_private_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "r42_b_str_false"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "repo_id: r42-str-false\n"
            "privacy:\n"
            "  repo_posture: public\n"
            "personas:\n"
            "  helper:\n"
            "    role: reviewer\n"
            '    private: "false"\n'
        ),
    )
    _write(
        repo / "specs" / "EPIC_001_PUB" / "_cns" / "EPIC.md",
        "---\nid: EPIC_001_PUB\ntitle: Public Epic\nstatus: active\n---\n# EPIC_001_PUB\n",
    )
    _write(
        repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-01.md",
        "---\nid: S1-01\ntitle: Public Card\nstatus: todo\n---\n# S1-01\n",
    )

    # 1. export_public_progress must NOT strip streams/epics/items with private: "false".
    orig_collect = cns_site.streams.collect_repo_snapshot

    def _patched_collect(*args, **kwargs):
        snap = orig_collect(*args, **kwargs)
        snap = dict(snap)
        snap["meta"] = dict(snap.get("meta") or {}, private="false")
        snap["streams"] = [
            dict(s, private="false") if isinstance(s, dict) else s
            for s in (snap.get("streams") or [])
        ]
        snap["epics"] = [
            dict(e, private="false") if isinstance(e, dict) else e
            for e in (snap.get("epics") or [])
        ]
        snap["items"] = [
            dict(it, private="false") if isinstance(it, dict) else it
            for it in (snap.get("items") or [])
        ]
        return snap

    monkeypatch.setattr(cns_site.streams, "collect_repo_snapshot", _patched_collect)
    exp = cns_site.export_public_progress(
        repo, tmp_path / "public_export", viewer=cns_storage.ViewerContext.public_only()
    )
    assert any(ep.get("id") == "EPIC_001_PUB" for ep in (exp["payload"].get("epics") or []))

    # 2. build_site(exclude_private=False) must NOT emit private-item warnings for private: "false".
    monkeypatch.setattr(
        cns_site,
        "site_snapshot",
        lambda *a, **kw: {
            "meta": {"private": "false"},
            "streams": [{"id": "pub", "private": "false", "visibility": "public"}],
            "items": [{"id": "S1-01", "private": "false", "visibility": "public"}],
            "epics": [],
        },
    )
    res = cns_site.build_site(repo, tmp_path / "site_out", exclude_private=False)
    assert res["warnings"] == []

    # 3. _collect_autopilot_scope_index must NOT mark stream with private: "false" private.
    # Isolate cns_site.py:3627 from sibling cns_control.py:6327 & streams.py raw bool() checks.
    monkeypatch.setattr(cns_site.streams, "collect_private_board_scope", lambda *_a, **_kw: {})
    monkeypatch.setattr(cns_site.cns_control, "_find_configured_private_epic_names", lambda _r: set())
    monkeypatch.setattr(
        cns_site.cns_privacy,
        "_load_all_configured_streams",
        lambda _root: [
            {
                "id": "pub_false",
                "kind": "epics_dir",
                "path": "specs/EPIC_001_PUB",
                "private": "false",
            }
        ],
    )
    pe, pr, _, _, _ = cns_site._collect_autopilot_scope_index(
        repo, epic_mod, viewer=cns_storage.ViewerContext.public_only()
    )
    assert "EPIC_001_PUB" not in pe
    assert not any("EPIC_001_PUB" in p for p in pr)
