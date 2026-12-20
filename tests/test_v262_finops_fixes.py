"""Regression tests for S1-02 FinOps v2.6.2 fixes.

Covers:
1. Rollup ``cache_denom_tokens`` backfill in ``archive_pruned_events()`` and
   read-time self-heal for legacy/corrupted rollup buckets.
2. Cross-repo dominance fencing in ``_antigravity_transcript_in_scope()``.
3. Model display-name slug normalization and ``verified_cards`` attribution when
   ``verified_done`` markers omit the model.
4. ``since_days`` filtering (API + CLI ``--since-days``),
   ``summary.unattributed_breakdown`` accounting, and ``summary.last_ingest_at``.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_device  # noqa: E402
import cns_finops  # noqa: E402
import cns_finops_parsers  # noqa: E402


def _make_verified_card(
    repo: Path,
    epic_name: str,
    card_id: str,
    *,
    status: str = "done",
    writer_tool: str = "antigravity",
    writer_model: str = "",
    session_id: str = "",
    started: str = "2026-12-10T10:00:00Z",
    completed: str = "2026-12-10T10:30:00Z",
    claim_epoch: int = 1,
) -> str:
    meta_dir = repo / "specs" / epic_name / "_cns"
    work_dir = meta_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    epic_md = meta_dir / "EPIC.md"
    if not epic_md.is_file():
        epic_md.write_text(f"---\nid: {epic_name}\nstatus: active\n---\n# {epic_name}\n", encoding="utf-8")
    lines = [
        "---",
        f"id: {card_id}",
        f'title: "Test {card_id}"',
        "kind: task",
        "stage: S1",
        f"status: {status}",
        f"writer_tool: {writer_tool}",
    ]
    if status == "done":
        lines.append('evidence: ["verify: passed"]')
    if writer_model:
        lines.append(f'writer_model: "{writer_model}"')
    if session_id:
        lines.append(f'session_id: "{session_id}"')
        lines.append(f'claimed_session_id: "{session_id}"')
    lines.extend([
        f"claim_epoch: {claim_epoch}",
        f'claimed_at: "{started}"',
        f'completed_at: "{completed}"',
        "cross_model_attestation: transcript_corroborated",
        "---",
        f"# {card_id}",
        "",
    ])
    (work_dir / f"{card_id}.md").write_text("\n".join(lines), encoding="utf-8")
    return f"{epic_name}/{card_id}"


def _write_rollup(repo: Path, buckets: dict[str, dict[str, Any]], *, archived_count: int = 1) -> Path:
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    path = local_dir / "finops_rollup.json"
    payload = {
        "version": 1,
        "updated_at": "2026-12-15T00:00:00Z",
        "archived_events_count": archived_count,
        "archived_event_ids": [],
        "buckets": buckets,
        "summary": {},
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _write_ledger(repo: Path, events: list[dict[str, Any]]) -> Path:
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    path = local_dir / "usage_ledger.json"
    payload = {"version": 1, "events": events}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def test_archive_pruned_events_backfills_legacy_none_cache_denom(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    ev_base = {
        "card_uid": "",
        "tool": "antigravity",
        "model": "gemini-4-neon-high",
        "model_family": "google_gemini",
        "runner": "",
        "stage": "",
        "cost_source": "estimated_fallback",
        "attempt_outcome": "active",
        "actor": "",
        "session_id": "",
        "claim_epoch": 0,
        "kind": "usage",
    }
    b_key, meta = cns_finops._bucket_key_for_event(ev_base)
    _write_rollup(
        repo,
        {
            b_key: {
                **meta,
                "tokens": 100000,
                "input_tokens": 4000,
                "output_tokens": 1000,
                "cache_read_tokens": 95000,
                "cache_write_tokens": 0,
                "cache_denom_tokens": None,  # Legacy bucket predating field
                "cost_usd": 1.0,
                "wall_seconds": 10.0,
                "acus": 0.0,
                "event_count": 5,
                "claim_count": 0,
                "first_ts_epoch": 1700000000.0,
                "last_ts_epoch": 1700000100.0,
            }
        },
        archived_count=5,
    )

    new_ev = {
        **ev_base,
        "tokens": 10000,
        "input_tokens": 500,
        "output_tokens": 100,
        "cache_read_tokens": 9500,
        "cache_write_tokens": 0,
        "cost_usd": 0.1,
        "ts_epoch": 1700000200.0,
        "source_fingerprint": "fp-new-1",
    }
    out = cns_finops.archive_pruned_events(repo, [new_ev])
    bucket = out["buckets"][b_key]
    # Existing legacy denom = 4000 + 95000 = 99000; new denom = 500 + 9500 = 10000
    assert bucket["cache_denom_tokens"] == 109000
    assert bucket["cache_read_tokens"] == 104500
    assert out["summary"]["cache_denom_tokens"] == 109000


def test_archive_pruned_events_heals_corrupted_cache_denom_before_merge(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    ev_base = {
        "card_uid": "",
        "tool": "antigravity",
        "model": "gemini-4-neon-high",
        "model_family": "google_gemini",
        "runner": "",
        "stage": "",
        "cost_source": "estimated_fallback",
        "attempt_outcome": "active",
        "actor": "",
        "session_id": "",
        "claim_epoch": 0,
        "kind": "usage",
    }
    b_key, meta = cns_finops._bucket_key_for_event(ev_base)
    _write_rollup(
        repo,
        {
            b_key: {
                **meta,
                "tokens": 100000,
                "input_tokens": 4000,
                "output_tokens": 1000,
                "cache_read_tokens": 96000,
                "cache_write_tokens": 0,
                "cache_denom_tokens": 12000,  # Corrupted by v2.6.1 (< cache_read_tokens)
                "cost_usd": 1.0,
                "wall_seconds": 10.0,
                "acus": 0.0,
                "event_count": 5,
                "claim_count": 0,
                "first_ts_epoch": 1700000000.0,
                "last_ts_epoch": 1700000100.0,
            }
        },
        archived_count=5,
    )

    new_ev = {
        **ev_base,
        "tokens": 10000,
        "input_tokens": 400,
        "output_tokens": 100,
        "cache_read_tokens": 9600,
        "cache_write_tokens": 0,
        "cost_usd": 0.1,
        "ts_epoch": 1700000200.0,
        "source_fingerprint": "fp-new-2",
    }
    out = cns_finops.archive_pruned_events(repo, [new_ev])
    bucket = out["buckets"][b_key]
    assert bucket["cache_denom_tokens"] == 110000
    assert bucket["cache_read_tokens"] == 105600
    assert out["summary"]["cache_denom_tokens"] == 110000


def test_leaderboard_self_heals_corrupted_rollup_cache_hit_pct(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write_rollup(
        repo,
        {
            "corrupted-ag": {
                "card_uid": "",
                "tool": "antigravity",
                "model": "gemini-4-neon-high",
                "model_family": "google_gemini",
                "runner": "",
                "stage": "",
                "cost_source": "estimated_fallback",
                "attempt_outcome": "active",
                "actor": "",
                "session_id": "",
                "claim_epoch": 0,
                "kind": "usage",
                "tokens": 100000,
                "input_tokens": 3500,
                "output_tokens": 500,
                "cache_read_tokens": 96500,
                "cache_write_tokens": 0,
                "cache_denom_tokens": 5000,  # Corrupted (< 96500)
                "cost_usd": 2.0,
                "wall_seconds": 5.0,
                "acus": 0.0,
                "event_count": 10,
                "claim_count": 0,
                "last_ts_epoch": time.time(),
            }
        },
        archived_count=10,
    )
    _write_ledger(repo, [])

    lb = cns_finops.compute_finops_leaderboard(repo)
    assert lb["summary"]["cache_denom_tokens"] == 100000
    assert lb["summary"]["cache_read_tokens"] == 96500
    assert lb["summary"]["cache_hit_pct"] == 96.5
    assert lb["summary"]["cache_hit_pct"] < 100.0


def test_antigravity_transcript_in_scope_cross_repo_fencing(tmp_path: Path) -> None:
    parent = tmp_path / "projects"
    target = parent / "agent-exchange"
    sibling = parent / "swarmcns"
    target.mkdir(parents=True)
    sibling.mkdir(parents=True)
    (parent / "NOVA_REPO_INDEX.md").write_text("index", encoding="utf-8")

    # 1. Authoritative conversation id stays in scope even if sibling dominates.
    auth_tx = tmp_path / "brain" / "conv-auth" / ".system_generated" / "logs" / "transcript.jsonl"
    auth_tx.parent.mkdir(parents=True)
    auth_tx.write_text(f"{sibling}/a\n" * 10 + f"{target}/x\n", encoding="utf-8")
    assert cns_finops_parsers._antigravity_transcript_in_scope(
        auth_tx,
        [target],
        {"sid_to_uids": {"conv-auth": {"EPIC_001/S1-01"}}},
    ) is True

    # 2. Target-only transcript stays in scope (legacy compatibility).
    only_tx = tmp_path / "brain" / "conv-only" / ".system_generated" / "logs" / "transcript.jsonl"
    only_tx.parent.mkdir(parents=True)
    only_tx.write_text(f'Working in "{target}/src/app.py"\n', encoding="utf-8")
    assert cns_finops_parsers._antigravity_transcript_in_scope(only_tx, [target], {}) is True

    # 3. Sibling dominates (>= 2x target and >= 3 refs) -> rejected.
    dom_tx = tmp_path / "brain" / "conv-dom" / ".system_generated" / "logs" / "transcript.jsonl"
    dom_tx.parent.mkdir(parents=True)
    dom_tx.write_text(
        "".join(f'cwd: "{sibling}/framework/m{i}.py"\n' for i in range(6))
        + f'Pasted report mentioning "{target}/README.md" and "{target}/docs/a.md"\n',
        encoding="utf-8",
    )
    assert cns_finops_parsers._antigravity_transcript_in_scope(dom_tx, [target], {}) is False

    # 4. Sibling appears first and dominates early context (4 vs 1 in first 64KB), even when
    # total counts (4 vs 3) are below the overall 2x rejection threshold -> rejected.
    early_tx = tmp_path / "brain" / "conv-early" / ".system_generated" / "logs" / "transcript.jsonl"
    early_tx.parent.mkdir(parents=True)
    early_tx.write_text(
        f'Active workspace: {sibling}\nCommand Working Directory: {sibling}\n'
        f'File: {sibling}/pyproject.toml\nFile: {sibling}/README.md\n'
        f'Also compared with {target}/a\n'
        + ("x" * 70000)
        + f'\nLater pasted {target}/b and {target}/c\n',
        encoding="utf-8",
    )
    assert cns_finops_parsers._antigravity_transcript_in_scope(early_tx, [target], {}) is False

    # 5. Target dominates with incidental sibling mention -> accepted.
    inc_tx = tmp_path / "brain" / "conv-inc" / ".system_generated" / "logs" / "transcript.jsonl"
    inc_tx.parent.mkdir(parents=True)
    inc_tx.write_text(
        "".join(f'edit "{target}/src/f{i}.py"\n' for i in range(5))
        + f'Saw note about "{sibling}/README.md"\n',
        encoding="utf-8",
    )
    assert cns_finops_parsers._antigravity_transcript_in_scope(inc_tx, [target], {}) is True

    # 6. Hidden dirs, Library, and plain files in parent are ignored (never cause false reject).
    noise_tx = tmp_path / "brain" / "conv-noise" / ".system_generated" / "logs" / "transcript.jsonl"
    noise_tx.parent.mkdir(parents=True)
    noise_tx.write_text(
        "".join(f'{parent}/.gemini/log{i}\n' for i in range(10))
        + "".join(f'{parent}/Library/Caches/c{i}\n' for i in range(10))
        + "".join(f'{parent}/NOVA_REPO_INDEX.md\n' for i in range(10))
        + f'{target}/main.py\n',
        encoding="utf-8",
    )
    assert cns_finops_parsers._antigravity_transcript_in_scope(noise_tx, [target], {}) is True

    # 7. JSON-escaped slashes are handled for sibling dominance check.
    esc_sib = str(sibling).replace("/", "\\/")
    esc_tgt = str(target).replace("/", "\\/")
    esc_tx = tmp_path / "brain" / "conv-esc" / ".system_generated" / "logs" / "transcript.jsonl"
    esc_tx.parent.mkdir(parents=True)
    esc_tx.write_text(
        "".join(f'{{"path":"{esc_sib}\\/f{i}.py"}}\n' for i in range(5))
        + f'{{"note":"{esc_tgt}\\/README.md"}}\n',
        encoding="utf-8",
    )
    assert cns_finops_parsers._antigravity_transcript_in_scope(esc_tx, [target], {}) is False


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Gemini 4 Neon (High)", "gemini-4-neon-high"),
        ("Gemini 4 Carbon (High)", "gemini-4-carbon-high"),
        ("Gemini 4 Hydrogen (High)", "gemini-4-hydrogen-high"),
        ("Gemini Helium (High)", "gemini-helium-high"),
        ("Claude Opus 5.5 (High)", "claude-opus-5-5-high"),
        ("Claude Sonnet 5.5 (High)", "claude-sonnet-5-5-high"),
        ("Gemini 4 Neon (Extra High)", "gemini-4-neon-extra-high"),
        ("gemini-4-neon-high", "gemini-4-neon-high"),
        ("claude-opus-5-5-high", "claude-opus-5-5-high"),
        ("gpt-5.3-codex", "gpt-5.3-codex"),
        ("anthropic/claude-opus-4-6", "anthropic/claude-opus-4-6"),
        ("anthropic_claude", "anthropic_claude"),
        ("unknown", "unknown"),
        ("", ""),
    ],
)
def test_normalize_model_slug(raw: str, expected: str) -> None:
    assert cns_finops._normalize_model_slug(raw) == expected


def test_verified_card_credit_prefers_metered_model_over_empty_done_marker(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    uid1 = _make_verified_card(repo, "EPIC_001_TST", "S1-01", status="done", writer_model="")
    uid2 = _make_verified_card(repo, "EPIC_001_TST", "S1-02", status="done", writer_model="Gemini 4 Carbon (High)")
    now = 1797000000.0
    _write_ledger(
        repo,
        [
            # Card 1: display-name model + metered cost + empty-model verified_done marker
            {
                "card_uid": uid1,
                "tool": "antigravity",
                "model": "Gemini 4 Neon (High)",
                "tokens": 50000,
                "input_tokens": 2000,
                "output_tokens": 1000,
                "cache_read_tokens": 47000,
                "cost_usd": 1.25,
                "cost_source": "estimated_fallback",
                "attempt_outcome": "active",
                "kind": "usage",
                "ts_epoch": now - 200,
            },
            {
                "card_uid": uid1,
                "tool": "antigravity",
                "model": "gemini-4-neon-high",
                "tokens": 10000,
                "input_tokens": 500,
                "output_tokens": 200,
                "cache_read_tokens": 9300,
                "cost_usd": 0.25,
                "cost_source": "estimated_fallback",
                "attempt_outcome": "active",
                "kind": "usage",
                "ts_epoch": now - 150,
            },
            {
                "card_uid": uid1,
                "tool": "antigravity",
                "model": "",
                "tokens": 0,
                "cost_usd": 0.0,
                "cost_source": "unattributed",
                "attempt_outcome": "verified_done",
                "kind": "release",
                "ts_epoch": now - 100,
            },
            # Card 2: no metered events, empty done marker, writer_model is display name
            {
                "card_uid": uid2,
                "tool": "antigravity",
                "model": "",
                "tokens": 0,
                "cost_usd": 0.0,
                "cost_source": "unattributed",
                "attempt_outcome": "verified_done",
                "kind": "release",
                "ts_epoch": now - 50,
            },
        ],
    )

    lb = cns_finops.compute_finops_leaderboard(repo, now_epoch=now)
    by_model = {r["model"]: r for r in lb["rows"]}

    assert "Gemini 4 Neon (High)" not in by_model
    neon = by_model["gemini-4-neon-high"]
    assert neon["verified_cards"] == 1
    assert neon["verified_cost_usd"] == pytest.approx(1.5, abs=1e-6)
    assert neon["cost_per_verified_card_usd"] == pytest.approx(1.5, abs=1e-6)
    assert neon["cache_hit_pct"] == pytest.approx((56300 / 58800) * 100.0, abs=0.1)

    carbon = by_model["gemini-4-carbon-high"]
    assert carbon["verified_cards"] == 1
    assert by_model.get("unknown", {}).get("verified_cards", 0) == 0


def test_since_days_unattributed_breakdown_and_last_ingest_at(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    now = 1797000000.0  # Fixed reference time

    # Two verified cards sharing the same session id -> ambiguous_session_attribution (multi_card_session)
    _make_verified_card(
        repo,
        "EPIC_002_TST",
        "S1-01",
        status="done",
        session_id="shared-sess",
        started="2026-12-11T10:00:00Z",
        completed="2026-12-11T11:00:00Z",
    )
    _make_verified_card(
        repo,
        "EPIC_002_TST",
        "S1-02",
        status="done",
        session_id="shared-sess",
        started="2026-12-11T10:00:00Z",
        completed="2026-12-11T11:00:00Z",
    )
    # One active unverified card
    unver_uid = _make_verified_card(
        repo,
        "EPIC_002_TST",
        "S1-03",
        status="in_progress",
        session_id="unver-sess",
        started="2026-12-11T10:00:00Z",
        completed="2026-12-11T12:00:00Z",
    )
    # Window timestamp inside S1-03's claim window (with a different session id -> swarm_worker_session)
    win_ts = cns_finops._parse_iso_epoch("2026-12-11T10:30:00Z")
    assert win_ts is not None
    # Make sure reference `now` is after the claim window
    ref_now = max(now, win_ts + 3600.0)
    old_ts = ref_now - (20 * 86400.0)

    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "ingest_state.json").write_text(
        json.dumps({"version": 1, "updated_at": "2026-12-17T15:20:56Z", "files": {}}),
        encoding="utf-8",
    )

    _write_ledger(
        repo,
        [
            # 1. multi_card_session (inside 7d window)
            {
                "card_uid": "",
                "tool": "antigravity",
                "model": "gemini-4-neon-high",
                "session_id": "shared-sess",
                "tokens": 1000,
                "cost_usd": 1.11,
                "cost_source": "estimated_fallback",
                "kind": "usage",
                "ts_epoch": win_ts,
            },
            # 2. swarm_worker_session (inside S1-03 window, mismatched session id)
            {
                "card_uid": "",
                "tool": "antigravity",
                "model": "gemini-4-neon-high",
                "session_id": "worker-other-sess",
                "tokens": 2000,
                "cost_usd": 2.22,
                "cost_source": "estimated_fallback",
                "kind": "usage",
                "ts_epoch": win_ts,
            },
            # 3. non_card_chat (outside any window: before cards started, still within 7d)
            {
                "card_uid": "",
                "tool": "antigravity",
                "model": "gemini-4-neon-high",
                "session_id": "casual-chat",
                "tokens": 3000,
                "cost_usd": 3.33,
                "cost_source": "estimated_fallback",
                "kind": "usage",
                "ts_epoch": win_ts - 3600.0,
            },
            # 4. unverified_card (explicit card_uid, status=in_progress)
            {
                "card_uid": unver_uid,
                "tool": "antigravity",
                "model": "gemini-4-neon-high",
                "session_id": "unver-sess",
                "tokens": 4000,
                "cost_usd": 4.44,
                "cost_source": "estimated_fallback",
                "kind": "usage",
                "ts_epoch": win_ts,
            },
            # 5. Old non_card_chat (20 days ago -> excluded by since_days=7)
            {
                "card_uid": "",
                "tool": "antigravity",
                "model": "gemini-4-neon-high",
                "session_id": "old-chat",
                "tokens": 5000,
                "cost_usd": 10.00,
                "cost_source": "estimated_fallback",
                "kind": "usage",
                "ts_epoch": old_ts,
            },
        ],
    )

    lb_all = cns_finops.compute_finops_leaderboard(repo, since_days=None, now_epoch=ref_now)
    assert lb_all["filters"]["since_days"] is None
    assert lb_all["summary"]["last_ingest_at"] == "2026-12-17T15:20:56Z"
    bd_all = lb_all["summary"]["unattributed_breakdown"]
    assert bd_all["multi_card_session"] == {"usd": 1.11, "events": 1}
    assert bd_all["swarm_worker_session"] == {"usd": 2.22, "events": 1}
    assert bd_all["non_card_chat"] == {"usd": 13.33, "events": 2}
    assert bd_all["unverified_card"] == {"usd": 4.44, "events": 1}
    total_bd = round(sum(v["usd"] for v in bd_all.values()), 6)
    assert total_bd == pytest.approx(lb_all["summary"]["unattributed_cost_usd"], abs=1e-6)

    # since_days=0 behaves as All time
    lb_zero = cns_finops.compute_finops_leaderboard(repo, since_days=0, now_epoch=ref_now)
    assert lb_zero["filters"]["since_days"] == 0
    assert lb_zero["summary"]["unattributed_cost_usd"] == lb_all["summary"]["unattributed_cost_usd"]

    # since_days=7 filters out the 20-day-old event
    lb_7 = cns_finops.compute_finops_leaderboard(repo, since_days=7, now_epoch=ref_now)
    assert lb_7["filters"]["since_days"] == 7
    bd_7 = lb_7["summary"]["unattributed_breakdown"]
    assert bd_7["non_card_chat"] == {"usd": 3.33, "events": 1}
    assert round(sum(v["usd"] for v in bd_7.values()), 6) == pytest.approx(
        lb_7["summary"]["unattributed_cost_usd"], abs=1e-6
    )

    # CLI --since-days flag works end-to-end
    proc = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK_DIR / "epic.py"),
            "usage",
            "leaderboard",
            "--repo",
            str(repo),
            "--since-days",
            "7",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    cli_data = json.loads(proc.stdout)
    assert cli_data["filters"]["since_days"] == 7
    assert "unattributed_breakdown" in cli_data["summary"]
    assert cli_data["summary"]["last_ingest_at"] == "2026-12-17T15:20:56Z"


@pytest.mark.parametrize(
    "display_model,expected_key",
    [
        ("Gemini 4 Neon (High)", "gemini-4-neon"),
        ("Gemini 4 Carbon (High)", "gemini-4-carbon"),
        ("Gemini Helium (High)", "gemini-helium-high"),
        ("Claude Sonnet 4.5 (High)", "claude-sonnet-4-5"),
        ("anthropic/Claude Sonnet 4.5 (High)", "claude-sonnet-4-5"),
    ],
)
def test_display_name_models_resolve_pricing(tmp_path: Path, display_model: str, expected_key: str) -> None:
    resolved = cns_finops.resolve_model_pricing(display_model, tool="antigravity", repo_root=tmp_path)
    assert resolved["priced"] is True
    assert resolved["match_type"] == "exact"
    assert resolved["matched_model"] == expected_key

    est = cns_finops.estimate_event_cost(
        tmp_path,
        model=display_model,
        tool="antigravity",
        input_tokens=10000,
        output_tokens=2000,
    )
    assert est["unpriced"] is False
    assert est["match_type"] == "exact"
    assert est["matched_model"] == expected_key
    assert est["cost_usd"] is not None and est["cost_usd"] > 0.0


def test_unpriced_and_prefix_labels_are_normalized(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    now = 1797000000.0
    _write_ledger(
        repo,
        [
            {
                "card_uid": "",
                "tool": "antigravity",
                "model": "Unknown Display Model (High)",
                "tokens": 5000,
                "input_tokens": 4000,
                "output_tokens": 1000,
                "cost_usd": None,
                "cost_source": "unpriced",
                "unpriced": True,
                "kind": "usage",
                "ts_epoch": now - 10,
            },
            {
                "card_uid": "",
                "tool": "antigravity",
                "model": "unknown-display-model-high",
                "tokens": 5000,
                "input_tokens": 4000,
                "output_tokens": 1000,
                "cost_usd": None,
                "cost_source": "unpriced",
                "unpriced": True,
                "kind": "usage",
                "ts_epoch": now - 5,
            },
        ],
    )
    summ = cns_finops.summarize_unpriced_and_prefix_models(repo)
    assert summ["unpriced_models"] == ["unknown-display-model-high"]

    lb = cns_finops.compute_finops_leaderboard(repo, now_epoch=now)
    assert lb["summary"]["unpriced_models"] == ["unknown-display-model-high"]


def test_reprice_unpriced_records_uses_cache_write_and_heals_cache_denom(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write_rollup(
        repo,
        {
            "b-unpriced-claude": {
                "card_uid": "",
                "tool": "claude",
                "model": "Claude Sonnet 4.5 (High)",
                "model_family": "anthropic_claude",
                "runner": "",
                "stage": "",
                "cost_source": "unattributed",
                "attempt_outcome": "active",
                "actor": "",
                "session_id": "",
                "claim_epoch": 0,
                "kind": "usage",
                "tokens": 110000,
                "input_tokens": 10000,
                "output_tokens": 2000,
                "cache_read_tokens": 80000,
                "cache_write_tokens": 18000,
                "cache_denom_tokens": 5000,  # Corrupted (< cache_read_tokens)
                "cost_usd": None,
                "unpriced": True,
                "unpriced_events": 2,
                "unpriced_tokens": 110000,
                "wall_seconds": 10.0,
                "acus": 0.0,
                "event_count": 2,
                "claim_count": 0,
                "first_ts_epoch": 1700000000.0,
                "last_ts_epoch": 1700000100.0,
            }
        },
        archived_count=2,
    )

    expected = cns_finops.estimate_event_cost(
        repo,
        model="Claude Sonnet 4.5 (High)",
        tool="claude",
        input_tokens=10000,
        output_tokens=2000,
        cache_read_tokens=80000,
        cache_creation_tokens=18000,
        total_tokens=110000,
    )
    expected_no_cw = cns_finops.estimate_event_cost(
        repo,
        model="Claude Sonnet 4.5 (High)",
        tool="claude",
        input_tokens=10000,
        output_tokens=2000,
        cache_read_tokens=80000,
        cache_creation_tokens=0,
        total_tokens=110000,
    )
    assert expected["cost_usd"] > expected_no_cw["cost_usd"]

    res = cns_finops.reprice_unpriced_records(repo)
    assert res["repriced_buckets"] == 1
    assert res["repriced_models"] == ["claude-sonnet-4-5-high"]

    rollup = cns_finops.load_finops_rollup(repo)
    bucket = rollup["buckets"]["b-unpriced-claude"]
    assert bucket["unpriced"] is False
    assert bucket["cost_usd"] == pytest.approx(expected["cost_usd"], abs=1e-6)
    # Anthropic cache_denom = input + cache_read + cache_write = 10000 + 80000 + 18000
    assert rollup["summary"]["cache_denom_tokens"] == 108000


def test_antigravity_transcript_in_scope_home_toolchains_placeholders_and_header(tmp_path: Path) -> None:
    home = tmp_path / "home_user"
    target = home / "my-repo"
    conda_dir = home / "miniconda3"
    go_dir = home / "go"
    custom_venv = home / "custom-venv"
    other_repo = home / "other-repo"
    for d in (target, conda_dir, go_dir, custom_venv, other_repo):
        d.mkdir(parents=True)

    # 1. $HOME-parented repo with 6-frame miniconda3 + go traceback -> accepted.
    conda_tx = tmp_path / "brain" / "conv-conda" / ".system_generated" / "logs" / "transcript.jsonl"
    conda_tx.parent.mkdir(parents=True)
    conda_tx.write_text(
        f"Active Workspaces:\n- {target}\nCommand Working Directory: {target}\n"
        + "".join(f'  File "{conda_dir}/lib/python3.12/site-packages/m{i}.py", line {i}\n' for i in range(6))
        + "".join(f'{go_dir}/pkg/mod/x{i}.go\n' for i in range(5)),
        encoding="utf-8",
    )
    assert cns_finops_parsers._antigravity_transcript_in_scope(conda_tx, [target], {}) is True

    # 2. Non-existent placeholder paths under existing $HOME parent -> ignored.
    placeholder_tx = tmp_path / "brain" / "conv-ph" / ".system_generated" / "logs" / "transcript.jsonl"
    placeholder_tx.parent.mkdir(parents=True)
    placeholder_tx.write_text(
        f"Working in {target}/README.md\n"
        + "".join(f"Example: {home}/path-to-repo/file{i}.py\n" for i in range(8)),
        encoding="utf-8",
    )
    assert cns_finops_parsers._antigravity_transcript_in_scope(placeholder_tx, [target], {}) is True

    # 3. Explicit Active Workspaces header pointing to target resists non-ignored toolchain traceback.
    hdr_tx = tmp_path / "brain" / "conv-hdr" / ".system_generated" / "logs" / "transcript.jsonl"
    hdr_tx.parent.mkdir(parents=True)
    hdr_tx.write_text(
        f"Active Workspaces:\n- {target}\nCommand Working Directory: {target}\n"
        + "".join(f'  File "{custom_venv}/lib/python3.12/site-packages/p{i}.py", line {i}\n' for i in range(6)),
        encoding="utf-8",
    )
    assert cns_finops_parsers._antigravity_transcript_in_scope(hdr_tx, [target], {}) is True

    # 4. Transcript whose workspace header points to a real competing sibling repo is still rejected.
    sib_hdr_tx = tmp_path / "brain" / "conv-sib" / ".system_generated" / "logs" / "transcript.jsonl"
    sib_hdr_tx.parent.mkdir(parents=True)
    sib_hdr_tx.write_text(
        f"Active Workspaces:\n- {other_repo}\nCommand Working Directory: {other_repo}\n"
        + f"Referenced {target}/README.md\n"
        + "".join(f"Edited {other_repo}/src/f{i}.py\n" for i in range(4)),
        encoding="utf-8",
    )
    assert cns_finops_parsers._antigravity_transcript_in_scope(sib_hdr_tx, [target], {}) is False


def test_mcp_finops_leaderboard_since_days_parity(tmp_path: Path) -> None:
    import cns_mcp

    repo = tmp_path / "repo"
    repo.mkdir()
    now = time.time()
    _write_ledger(
        repo,
        [
            {
                "card_uid": "",
                "tool": "antigravity",
                "model": "gemini-4-neon-high",
                "tokens": 1000,
                "cost_usd": 1.0,
                "cost_source": "estimated_fallback",
                "kind": "usage",
                "ts_epoch": now - 3600.0,
            },
            {
                "card_uid": "",
                "tool": "antigravity",
                "model": "gemini-4-neon-high",
                "tokens": 2000,
                "cost_usd": 5.0,
                "cost_source": "estimated_fallback",
                "kind": "usage",
                "ts_epoch": now - (30 * 86400.0),
            },
        ],
    )

    srv = cns_mcp.EosMcpServer(repo, profile="readonly", agent="ro-agent")
    tool_spec = cns_mcp._build_tool_registry()["cns_finops_leaderboard"]
    assert tool_spec.input_schema["additionalProperties"] is False
    assert tool_spec.input_schema["properties"]["since_days"]["type"] == "integer"
    assert tool_spec.input_schema["properties"]["since_days"]["minimum"] == 0

    def _call(args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        resp = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "cns_finops_leaderboard", "arguments": args},
            }
        )
        assert resp is not None
        res = resp["result"]
        return bool(res.get("isError")), json.loads(res["content"][0]["text"])

    is_err, lb_7 = _call({"since_days": 7})
    assert is_err is False
    assert lb_7["filters"]["since_days"] == 7
    assert lb_7["summary"]["total_cost_usd"] == pytest.approx(1.0, abs=1e-6)

    is_err, lb_0 = _call({"since_days": 0})
    assert is_err is False
    assert lb_0["filters"]["since_days"] is None
    assert lb_0["summary"]["total_cost_usd"] == pytest.approx(6.0, abs=1e-6)

    is_err, lb_bad = _call({"since_days": -1})
    assert is_err is True
    assert "error" in lb_bad or "since_days" in json.dumps(lb_bad)


def test_r2_reprice_live_ledger_preserves_cache_write_tokens(tmp_path: Path) -> None:
    """Round-2 regression: reprice_unpriced_records() must read cache_write_tokens on live usage_ledger.json events."""
    repo = tmp_path / "reprice_cw_repo"
    repo.mkdir()
    _make_verified_card(repo, "EPIC_001_TST", "S1-01")
    _write_ledger(
        repo,
        [
            {
                "card_uid": "EPIC_001_TST/S1-01",
                "tool": "claude",
                "model": "claude-sonnet-5-5",
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 1_000_000,
                "tokens": 0,
                "cost_usd": None,
                "cost_source": "unattributed",
                "unpriced": True,
                "kind": "usage",
                "ts_epoch": time.time() - 60.0,
            }
        ],
    )
    res = cns_finops.reprice_unpriced_records(repo, dry_run=False)
    assert res["repriced_events"] == 1
    ledger = json.loads((repo / ".cns-local" / "usage_ledger.json").read_text(encoding="utf-8"))
    ev = ledger["events"][0]
    assert ev["cost_source"] == "estimated_fallback"
    assert ev["unpriced"] is False
    # claude-sonnet-5-5 cache_write_per_1m = $3.75
    assert ev["cost_usd"] == pytest.approx(3.75, abs=1e-4)
