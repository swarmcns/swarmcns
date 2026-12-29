"""Regression tests for configurable epic size warning thresholds (500/400 default)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_config  # noqa: E402
import epic as epic_mod  # noqa: E402


def _make_epic(repo: Path, name: str, *, extra_epic_fm: str = "", card_count: int = 4) -> epic_mod.Epic:
    ep_dir = repo / "specs" / name
    cns_dir = ep_dir / "_cns"
    work_dir = cns_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (cns_dir / "EPIC.md").write_text(
        f"---\nid: {name}\ntitle: {name}\nstatus: active\n{extra_epic_fm}created: '2026-12-29'\nupdated: '2026-12-29'\n---\n\n# {name}\n",
        encoding="utf-8",
    )
    (cns_dir / "STATE.md").write_text(
        "# State\n\nLast checkpoint: 2026-12-29 01:00 ET\n",
        encoding="utf-8",
    )
    (cns_dir / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    for i in range(1, card_count + 1):
        cid = f"S1-{i:02d}"
        (work_dir / f"{cid}.md").write_text(
            f"---\nid: {cid}\ntitle: Card {i}\nstage: S1\nstatus: todo\nagent: null\ndepends_on: []\ndecisions: []\nspec: []\nevidence: []\ncreated: '2026-12-29'\nupdated: '2026-12-29'\n---\n\n# {cid}\n\n## Scope\nTest.\n\n## Acceptance\n- OK.\n\n## History\n- 2026-12-29 01:00 ET — created.\n",
            encoding="utf-8",
        )
    return epic_mod.load_epic(ep_dir)


def test_default_stays_500_cards_and_400_decisions_across_tiers_and_streams(tmp_path: Path) -> None:
    ep = _make_epic(tmp_path, "EPIC_001_T0")
    assert epic_mod.resolve_epic_size_thresholds(ep) == (500, 400)

    # Tier 1 (git_indexed) also keeps the 500/400 default unless explicitly configured
    cfg_dir = tmp_path / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "cns_repo_config.yaml").write_text("storage:\n  mode: git_indexed\n", encoding="utf-8")
    assert epic_mod.resolve_epic_size_thresholds(ep) == (500, 400)

    # Standing streams also keep the 500/400 default unless explicitly configured
    stream_ep = _make_epic(tmp_path, "CRM_PIPELINE", extra_epic_fm="stream_kind: standing_stream\n")
    assert epic_mod.resolve_epic_size_thresholds(stream_ep) == (500, 400)


def test_explicit_repo_config_override_and_zero_disable(tmp_path: Path) -> None:
    ep = _make_epic(tmp_path, "EPIC_002_CFG", card_count=5)
    cfg_dir = tmp_path / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)

    # Explicit low threshold triggers warning with cns epic split + config hint
    (cfg_dir / "cns_repo_config.yaml").write_text(
        "epic:\n  size_warn_cards: 3\n  size_warn_decisions: 10\n",
        encoding="utf-8",
    )
    cards, _ = epic_mod.load_cards(ep)
    warns = epic_mod.size_warnings(cards, [], epic=ep)
    assert len(warns) == 1
    assert "5 cards in one epic (above 3)" in warns[0]
    assert "cns epic split" in warns[0]
    assert "epic.size_warn_cards" in warns[0]

    # Explicit higher threshold (e.g. 2000) silences warning
    (cfg_dir / "cns_repo_config.yaml").write_text(
        "epic:\n  size_warn_cards: 2000\n",
        encoding="utf-8",
    )
    assert epic_mod.resolve_epic_size_thresholds(ep) == (2000, 400)
    assert epic_mod.size_warnings(cards, [], epic=ep) == []

    # Setting size_warn_cards / size_warn_decisions to 0 disables warnings (resolved as None)
    (cfg_dir / "cns_repo_config.yaml").write_text(
        "epic:\n  size_warn_cards: 0\n  size_warn_decisions: 0\n",
        encoding="utf-8",
    )
    assert epic_mod.resolve_epic_size_thresholds(ep) == (None, None)
    assert epic_mod.size_warnings(cards, [], epic=ep) == []


def test_validation_fallback_block_and_invalid_values(tmp_path: Path) -> None:
    ep = _make_epic(tmp_path, "EPIC_003_VAL", card_count=4)
    cfg_dir = tmp_path / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)

    # validation: fallback block works when epic: is absent
    (cfg_dir / "cns_repo_config.yaml").write_text(
        "validation:\n  size_warn_cards: 1200\n  size_warn_decisions: 600\n",
        encoding="utf-8",
    )
    assert epic_mod.resolve_epic_size_thresholds(ep) == (1200, 600)

    # Invalid values (negative, bool, string, > 1_000_000) safely fall back to default
    parsed = cns_config.load_epic_size_config(
        {"epic": {"size_warn_cards": -5, "size_warn_decisions": True}}
    )
    assert parsed == {"size_warn_cards": None, "size_warn_decisions": None}
    parsed_over = cns_config.load_epic_size_config(
        {"epic": {"size_warn_cards": 1_000_001, "size_warn_decisions": "bad"}}
    )
    assert parsed_over == {"size_warn_cards": None, "size_warn_decisions": None}


def test_monkeypatch_compatibility_when_unconfigured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ep = _make_epic(tmp_path, "EPIC_004_MP", card_count=4)
    monkeypatch.setattr(epic_mod, "SIZE_WARN_CARDS", 2)
    monkeypatch.setattr(epic_mod, "SIZE_WARN_DECISIONS", 0)
    assert epic_mod.resolve_epic_size_thresholds(ep) == (2, 0)
    cards, _ = epic_mod.load_cards(ep)
    warns = epic_mod.size_warnings(cards, [], epic=ep)
    assert len(warns) == 1
    assert "4 cards in one epic (above 2)" in warns[0]
