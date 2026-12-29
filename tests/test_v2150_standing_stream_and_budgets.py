"""Unit tests for EPIC_071_SPI S1-01: standing_stream config protection & window_budgets."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_config  # noqa: E402
import cns_gc  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402


EPIC_MD_TMPL = """---
id: {epic_id}
title: "{title}"
status: active
created: "2026-12-29"
{extra}---

# {epic_id} — {title}
"""

CARD_DONE_MD_TMPL = """---
id: {card_id}
title: "{title}"
stage: {stage}
lane: null
gate: null
status: done
owner: null
depends_on: []
decisions: []
spec: []
evidence: []
created: "2026-12-29"
updated: "2026-12-29"
---

# {card_id} — {title}

## Scope

Completed unit of work.

## History

- 2026-12-29 02:00 ET — created (todo).
- 2026-12-29 02:10 ET — status todo -> done.
"""


def _write_epic(
    root: Path,
    rel_dir: str,
    epic_id: str,
    *,
    title: str = "Test Epic",
    extra_fm: str = "",
    card_id: str = "S1-01",
    stage: str = "S1",
) -> Path:
    ep_dir = root / rel_dir
    work_dir = ep_dir / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        EPIC_MD_TMPL.format(epic_id=epic_id, title=title, extra=extra_fm),
        encoding="utf-8",
    )
    (work_dir / f"{card_id}.md").write_text(
        CARD_DONE_MD_TMPL.format(card_id=card_id, title=f"Card {card_id}", stage=stage),
        encoding="utf-8",
    )
    return ep_dir


def _init_cns_dir(root: Path, repo_cfg_yaml: str = "", local_streams_yaml: str = "") -> None:
    cns_dir = root / "cns"
    cns_dir.mkdir(parents=True, exist_ok=True)
    if repo_cfg_yaml:
        (cns_dir / "cns_repo_config.yaml").write_text(repo_cfg_yaml, encoding="utf-8")
    if local_streams_yaml:
        (cns_dir / "cns_local_streams.yaml").write_text(local_streams_yaml, encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. cns_gc._is_standing_stream_epic & GC protection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "marker_yaml",
    [
        "stream_kind: standing_stream",
        "standing_stream: true",
        "kind: standing_stream",
    ],
)
def test_gc_repo_config_standing_stream_markers_by_path(tmp_path: Path, marker_yaml: str) -> None:
    _init_cns_dir(
        tmp_path,
        repo_cfg_yaml=(
            "repo_id: test-repo\n"
            "streams:\n"
            "  - id: ops_feed\n"
            "    path: specs/EPIC_090_OPS\n"
            f"    {marker_yaml}\n"
        ),
    )
    ep_standing = _write_epic(tmp_path, "specs/EPIC_090_OPS", "EPIC_090_OPS")
    ep_sibling = _write_epic(tmp_path, "specs/EPIC_090_OPS_EXTRA", "EPIC_090_OPS_EXTRA")
    ep_delivery = _write_epic(tmp_path, "specs/EPIC_091_DEL", "EPIC_091_DEL")

    assert cns_gc._is_standing_stream_epic(tmp_path, ep_standing, {"id": "EPIC_090_OPS"}, []) is True
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_sibling, {"id": "EPIC_090_OPS_EXTRA"}, []) is False
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_delivery, {"id": "EPIC_091_DEL"}, []) is False

    scan = cns_gc.scan_shipped_drift(tmp_path)
    flagged_epics = {it["epic_id"] for it in scan["items"] if it["kind"] == "completed_epic_active"}
    assert "EPIC_090_OPS" not in flagged_epics
    assert {"EPIC_090_OPS_EXTRA", "EPIC_091_DEL"} <= flagged_epics


def test_gc_repo_config_matches_dir_name_epic_id_and_container_prefix(tmp_path: Path) -> None:
    _init_cns_dir(
        tmp_path,
        repo_cfg_yaml=(
            "repo_id: test-repo\n"
            "streams:\n"
            "  - id: EPIC_050_DIR\n"
            "    standing_stream: true\n"
            "  - id: custom_alias\n"
            "    epic_id: EPIC_051_EID\n"
            "    stream_kind: standing_stream\n"
            "  - id: evergreen_root\n"
            "    path: streams/evergreen\n"
            "    kind: standing_stream\n"
            "  - id: not_standing\n"
            "    path: specs/EPIC_052_STD\n"
            "    stream_kind: delivery_epic\n"
            "    standing_stream: false\n"
            "  - id: string_false\n"
            "    path: specs/EPIC_053_STR\n"
            '    standing_stream: "false"\n'
        ),
    )
    ep_dir_match = _write_epic(tmp_path, "specs/EPIC_050_DIR", "OTHER_ID")
    ep_id_match = _write_epic(tmp_path, "specs/folder_alias", "EPIC_051_EID")
    ep_nested = _write_epic(tmp_path, "streams/evergreen/EPIC_055_SUB", "EPIC_055_SUB")
    ep_std = _write_epic(tmp_path, "specs/EPIC_052_STD", "EPIC_052_STD")
    ep_str_false = _write_epic(tmp_path, "specs/EPIC_053_STR", "EPIC_053_STR")

    assert cns_gc._is_standing_stream_epic(tmp_path, ep_dir_match, {"id": "OTHER_ID"}, []) is True
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_id_match, {"id": "EPIC_051_EID"}, []) is True
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_nested, {"id": "EPIC_055_SUB"}, []) is True
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_std, {"id": "EPIC_052_STD"}, []) is False
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_str_false, {"id": "EPIC_053_STR"}, []) is False


@pytest.mark.parametrize(
    "marker_yaml",
    [
        "stream_kind: standing_stream",
        "standing_stream: true",
        "kind: standing_stream",
    ],
)
def test_gc_local_streams_standing_protection_and_privacy(tmp_path: Path, marker_yaml: str) -> None:
    _init_cns_dir(
        tmp_path,
        repo_cfg_yaml="repo_id: test-repo\n",
        local_streams_yaml=(
            "streams:\n"
            "  - id: local_ops\n"
            "    path: private_streams/EPIC_080_LOC\n"
            f"    {marker_yaml}\n"
            "  - id: local_spec_standing\n"
            "    path: specs/EPIC_081_LOC\n"
            f"    {marker_yaml}\n"
        ),
    )
    ep_outside = _write_epic(tmp_path, "private_streams/EPIC_080_LOC", "EPIC_080_LOC")
    ep_inside = _write_epic(tmp_path, "specs/EPIC_081_LOC", "EPIC_081_LOC")

    # Discovered and protected when include_private=True
    discovered = cns_gc._discover_epic_dirs(tmp_path, include_private=True)
    assert ep_outside.resolve() in {p.resolve() for p in discovered}
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_outside, {"id": "EPIC_080_LOC"}, [], include_private=True) is True
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_inside, {"id": "EPIC_081_LOC"}, [], include_private=True) is True

    # Excluded when include_private=False
    discovered_pub = cns_gc._discover_epic_dirs(tmp_path, include_private=False)
    assert ep_outside.resolve() not in {p.resolve() for p in discovered_pub}
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_inside, {"id": "EPIC_081_LOC"}, [], include_private=False) is False

    # GC apply closes neither standing epic
    res = cns_gc.run_shipped_gc(tmp_path, apply=True, include_private=True)
    assert res["applied_count"] == 0
    assert res["deleted_files"] == []


def test_gc_preserves_frontmatter_deferred_suffix_and_ledger_stage_checks(tmp_path: Path) -> None:
    _init_cns_dir(tmp_path, repo_cfg_yaml="repo_id: test-repo\n")
    ep_def = _write_epic(tmp_path, "specs/DEFERRED/EPIC_010_DEF", "EPIC_010_DEF")
    ep_suf = _write_epic(tmp_path, "specs/EPIC_011_CRM", "EPIC_011_CRM")
    ep_fm = _write_epic(tmp_path, "specs/EPIC_012_FMK", "EPIC_012_FMK", extra_fm="ongoing: true\n")
    ep_led = _write_epic(tmp_path, "specs/EPIC_013_LED", "EPIC_013_LED", stage="NOT")
    ep_norm = _write_epic(tmp_path, "specs/EPIC_014_NRM", "EPIC_014_NRM")

    assert cns_gc._is_standing_stream_epic(tmp_path, ep_def, {"id": "EPIC_010_DEF"}, []) is True
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_suf, {"id": "EPIC_011_CRM"}, []) is True
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_fm, {"id": "EPIC_012_FMK", "ongoing": True}, []) is True
    assert cns_gc._is_standing_stream_epic(
        tmp_path,
        ep_led,
        {"id": "EPIC_013_LED"},
        [{"meta": {"stage": "NOT"}}],
    ) is True
    assert cns_gc._is_standing_stream_epic(tmp_path, ep_norm, {"id": "EPIC_014_NRM"}, []) is False


# ---------------------------------------------------------------------------
# 2. cns_config.parse_window_budgets & validate_window_budgets
# ---------------------------------------------------------------------------


def test_window_budgets_omitted_returns_none_and_valid() -> None:
    assert cns_config.validate_window_budgets(None) == []
    assert cns_config.parse_window_budgets(None) is None
    assert cns_config.validate_window_budgets({}) == []
    assert cns_config.parse_window_budgets({}) is None
    assert (
        cns_config.parse_window_budgets(
            {"daily_action_cap": None, "replenish_target": None, "circuit_breakers": None}
        )
        is None
    )


def test_window_budgets_valid_normalization_and_no_aliasing() -> None:
    raw = {
        "daily_action_cap": 10,
        "replenish_target": 25,  # backlog target > daily cap is valid
        "circuit_breakers": {
            "max_failure_rate": 0.25,
            "consecutive_errors": 3,
            "pause_threshold": 0,
        },
    }
    assert cns_config.validate_window_budgets(raw) == []
    parsed = cns_config.parse_window_budgets(raw)
    assert parsed == {
        "daily_action_cap": 10,
        "replenish_target": 25,
        "circuit_breakers": {
            "consecutive_errors": 3,
            "max_failure_rate": 0.25,
            "pause_threshold": 0,
        },
    }
    assert list(parsed["circuit_breakers"].keys()) == [
        "consecutive_errors",
        "max_failure_rate",
        "pause_threshold",
    ]
    # Mutating returned dict does not mutate input
    parsed["circuit_breakers"]["consecutive_errors"] = 99
    assert raw["circuit_breakers"]["consecutive_errors"] == 3

    # Zero caps are valid (pause state)
    assert cns_config.parse_window_budgets({"daily_action_cap": 0, "replenish_target": 0}) == {
        "daily_action_cap": 0,
        "replenish_target": 0,
    }


@pytest.mark.parametrize(
    "bad_value,expected_substr",
    [
        (True, "must be a mapping"),
        (False, "must be a mapping"),
        ("10", "must be a mapping"),
        ([1, 2], "must be a mapping"),
        (42, "must be a mapping"),
        ({"daily_action_cap": -1}, "daily_action_cap"),
        ({"daily_action_cap": True}, "daily_action_cap"),
        ({"daily_action_cap": False}, "daily_action_cap"),
        ({"daily_action_cap": 1.5}, "daily_action_cap"),
        ({"daily_action_cap": "5"}, "daily_action_cap"),
        ({"replenish_target": -3}, "replenish_target"),
        ({"replenish_target": True}, "replenish_target"),
        ({"replenish_target": 2.0}, "replenish_target"),
        ({"replenish_target": []}, "replenish_target"),
        ({"circuit_breakers": True}, "circuit_breakers"),
        ({"circuit_breakers": ["err"]}, "circuit_breakers"),
        ({"circuit_breakers": "strict"}, "circuit_breakers"),
        ({"circuit_breakers": {"max_err": -1}}, "max_err"),
        ({"circuit_breakers": {"err_rate": -0.01}}, "err_rate"),
        ({"circuit_breakers": {"enabled": True}}, "enabled"),
        ({"circuit_breakers": {"err_rate": float("nan")}}, "err_rate"),
        ({"circuit_breakers": {"err_rate": float("inf")}}, "err_rate"),
        ({"circuit_breakers": {"max_err": "3"}}, "max_err"),
        ({"circuit_breakers": {"": 1}}, "non-empty strings"),
        ({"circuit_breakers": {"bad\nkey": 1}}, "non-empty strings"),
        ({"unknown_field": 1}, "unknown key(s): unknown_field"),
    ],
)
def test_window_budgets_rejects_invalid_inputs(bad_value: Any, expected_substr: str) -> None:
    errs = cns_config.validate_window_budgets(bad_value, field_prefix="streams[0].window_budgets")
    assert errs
    assert any("streams[0].window_budgets" in e for e in errs)
    assert any(expected_substr in e for e in errs)
    with pytest.raises(ValueError, match=r"streams\[0\]\.window_budgets"):
        cns_config.parse_window_budgets(bad_value, field_prefix="streams[0].window_budgets")


# ---------------------------------------------------------------------------
# 3. cns_site read-only window_budgets surfacing (omitted when absent)
# ---------------------------------------------------------------------------


def test_site_snapshot_window_budgets_omitted_when_absent_and_surfaced_when_present(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _init_cns_dir(
        tmp_path,
        repo_cfg_yaml=(
            "repo_id: site-wb-test\n"
            "streams:\n"
            "  - id: ops_stream\n"
            "    path: specs/EPIC_020_CFG\n"
            "    stream_kind: standing_stream\n"
            "    window_budgets:\n"
            "      daily_action_cap: 8\n"
            "      replenish_target: 16\n"
            "      circuit_breakers:\n"
            "        max_failures: 2\n"
        ),
        local_streams_yaml=(
            "streams:\n"
            "  - id: local_ops\n"
            "    path: specs/EPIC_023_LOC\n"
            "    stream_kind: standing_stream\n"
            "    window_budgets:\n"
            "      daily_action_cap: 4\n"
        ),
    )
    ep_none = _write_epic(tmp_path, "specs/EPIC_019_NON", "EPIC_019_NON")
    ep_cfg = _write_epic(tmp_path, "specs/EPIC_020_CFG", "EPIC_020_CFG")
    ep_fm = _write_epic(
        tmp_path,
        "specs/EPIC_021_FMK",
        "EPIC_021_FMK",
        extra_fm=(
            "standing_stream: true\n"
            "window_budgets:\n"
            "  daily_action_cap: 12\n"
            "  circuit_breakers:\n"
            "    max_rate: 0.1\n"
        ),
    )
    ep_override = _write_epic(
        tmp_path,
        "specs/EPIC_022_OVR",
        "EPIC_022_OVR",
        extra_fm=(
            "standing_stream: true\n"
            "window_budgets:\n"
            "  daily_action_cap: -5\n"
        ),
    )
    ep_loc = _write_epic(tmp_path, "specs/EPIC_023_LOC", "EPIC_023_LOC")

    snapshot: dict[str, Any] = {
        "meta": {"repo_root": str(tmp_path), "exclude_private": False},
        "items": [],
        "epics": [
            {"id": "EPIC_019_NON", "folder_name": "EPIC_019_NON", "rel_path": "specs/EPIC_019_NON", "path": str(ep_none), "health": "active"},
            {"id": "EPIC_020_CFG", "folder_name": "EPIC_020_CFG", "rel_path": "specs/EPIC_020_CFG", "path": str(ep_cfg), "health": "active"},
            {"id": "EPIC_021_FMK", "folder_name": "EPIC_021_FMK", "rel_path": "specs/EPIC_021_FMK", "path": str(ep_fm), "health": "active"},
            {"id": "EPIC_022_OVR", "folder_name": "EPIC_022_OVR", "rel_path": "specs/EPIC_022_OVR", "path": str(ep_override), "health": "active"},
            {"id": "EPIC_023_LOC", "folder_name": "EPIC_023_LOC", "rel_path": "specs/EPIC_023_LOC", "path": str(ep_loc), "health": "active"},
        ],
    }

    with caplog.at_level(logging.WARNING, logger="cns_site"):
        out = cns_site._enrich_snapshot_execution_metadata(
            snapshot,
            repo_root=tmp_path,
            viewer=cns_storage.ViewerContext.local_cli(),
        )
    by_id = {ep["id"]: ep for ep in out["epics"]}

    # Byte-compatible omission when absent
    assert "window_budgets" not in by_id["EPIC_019_NON"]

    # Stream config surfaced
    assert by_id["EPIC_020_CFG"]["window_budgets"] == {
        "daily_action_cap": 8,
        "replenish_target": 16,
        "circuit_breakers": {"max_failures": 2},
    }

    # EPIC.md frontmatter surfaced
    assert by_id["EPIC_021_FMK"]["window_budgets"] == {
        "daily_action_cap": 12,
        "circuit_breakers": {"max_rate": 0.1},
    }

    # Invalid window_budgets warned and omitted
    assert "window_budgets" not in by_id["EPIC_022_OVR"]
    assert any("EPIC_022_OVR" in rec.message for rec in caplog.records)

    # Local streams surfaced for private viewer
    assert by_id["EPIC_023_LOC"]["window_budgets"] == {"daily_action_cap": 4}

    # Overview snapshot preserves key when present and omits when absent
    overview = cns_site.build_overview_snapshot(out)
    ov_by_id = {ep["id"]: ep for ep in overview["epics"]}
    assert "window_budgets" not in ov_by_id["EPIC_019_NON"]
    assert ov_by_id["EPIC_020_CFG"]["window_budgets"]["daily_action_cap"] == 8

    # Public viewer does NOT receive local_streams window_budgets
    pub_snapshot: dict[str, Any] = {
        "meta": {"repo_root": str(tmp_path), "exclude_private": True},
        "items": [],
        "epics": [
            {"id": "EPIC_023_LOC", "folder_name": "EPIC_023_LOC", "rel_path": "specs/EPIC_023_LOC", "path": str(ep_loc), "health": "active"},
            {"id": "EPIC_020_CFG", "folder_name": "EPIC_020_CFG", "rel_path": "specs/EPIC_020_CFG", "path": str(ep_cfg), "health": "active"},
        ],
    }
    pub_out = cns_site._enrich_snapshot_execution_metadata(
        pub_snapshot,
        repo_root=tmp_path,
        viewer=cns_storage.ViewerContext.public_only(),
    )
    pub_by_id = {ep["id"]: ep for ep in pub_out["epics"]}
    assert "window_budgets" not in pub_by_id["EPIC_023_LOC"]
    assert pub_by_id["EPIC_020_CFG"]["window_budgets"]["daily_action_cap"] == 8


def test_site_snapshot_frontmatter_overrides_stream_config(tmp_path: Path) -> None:
    _init_cns_dir(
        tmp_path,
        repo_cfg_yaml=(
            "repo_id: site-ovr-test\n"
            "streams:\n"
            "  - id: ops_stream\n"
            "    path: specs/EPIC_030_OVR\n"
            "    stream_kind: standing_stream\n"
            "    window_budgets:\n"
            "      daily_action_cap: 5\n"
            "      replenish_target: 10\n"
        ),
    )
    ep_ovr = _write_epic(
        tmp_path,
        "specs/EPIC_030_OVR",
        "EPIC_030_OVR",
        extra_fm=(
            "window_budgets:\n"
            "  daily_action_cap: 20\n"
        ),
    )
    snap: dict[str, Any] = {
        "meta": {"repo_root": str(tmp_path), "exclude_private": False},
        "items": [],
        "epics": [
            {
                "id": "EPIC_030_OVR",
                "folder_name": "EPIC_030_OVR",
                "rel_path": "specs/EPIC_030_OVR",
                "path": str(ep_ovr),
                "health": "active",
            }
        ],
    }
    out = cns_site._enrich_snapshot_execution_metadata(snap, repo_root=tmp_path)
    assert out["epics"][0]["window_budgets"] == {"daily_action_cap": 20}
