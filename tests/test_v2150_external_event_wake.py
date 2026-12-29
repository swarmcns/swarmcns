"""Tests for SwarmCNS Core v2.15.0 S1-02: wake_on.external_event & Lean 4 gate."""

from __future__ import annotations

import itertools
import json
import os
import re
import stat
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
for _p in (ROOT, FRAMEWORK):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402
import cns_triggers  # noqa: E402


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _init_git_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test Agent")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    return repo


def _write_epic(repo: Path, rel_dir: str, epic_id: str, *, epic_meta_extra: str = "") -> Path:
    ep = repo / rel_dir
    (ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    extra = f"{epic_meta_extra.rstrip()}\n" if epic_meta_extra.strip() else ""
    (ep / "_cns" / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: {epic_id}\nstatus: active\n{extra}---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    return ep


def _write_card(
    ep_dir: Path,
    card_id: str,
    *,
    status: str = "deferred",
    hold: bool | None = None,
    visibility: str | None = None,
    wake_on_yaml: str | None = None,
) -> Path:
    lines = [
        "---",
        f"id: {card_id}",
        f'title: "Card {card_id}"',
        f"stage: {card_id.split('-', 1)[0]}",
        f"status: {status}",
    ]
    if hold is not None:
        lines.append(f"hold: {'true' if hold else 'false'}")
    if visibility is not None:
        lines.append(f"visibility: {visibility}")
    if wake_on_yaml is not None:
        lines.append(wake_on_yaml.rstrip())
    lines.extend(["---", "", f"# {card_id}", ""])
    p = ep_dir / "_cns" / "work" / f"{card_id}.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# 1. Constants & Existing Status Enum Untouched
# ---------------------------------------------------------------------------


def test_external_event_constants_registered() -> None:
    assert "external_event" in cns_triggers.WAKE_ON_ALLOWED_KEYS
    assert "external_event" in cns_triggers.WAKE_ON_CONDITION_KEYS
    assert cns_triggers.EXTERNAL_EVENT_WAITING_STATUSES == frozenset({"todo", "blocked", "deferred"})
    assert "external_event_wake" in cns_reflex.IMMUTABLE_NOOP_EVENT_TYPES
    rule = next(r for r in cns_reflex.DEFAULT_REFLEX_RULES if r["event_type"] == "external_event_wake")
    assert rule["classification"] == "local_noop"
    assert rule["wake_target"] == "none"
    assert rule["auto_execute"] is False


# ---------------------------------------------------------------------------
# 2. Pure 64-State Gate & Lean 4 Matrix Parity
# ---------------------------------------------------------------------------


def test_evaluate_external_event_wake_gate_all_64_states() -> None:
    seen: set[str] = set()
    for (
        schema_valid,
        card_is_waiting,
        external_event_matched,
        snooze_expired,
        mode_satisfied,
        human_confirmed,
    ) in itertools.product([False, True], repeat=6):
        dec = cns_triggers.evaluate_external_event_wake_gate(
            schema_valid=schema_valid,
            card_is_waiting=card_is_waiting,
            external_event_matched=external_event_matched,
            snooze_expired=snooze_expired,
            mode_satisfied=mode_satisfied,
            human_confirmed=human_confirmed,
        )
        dec_pos = cns_triggers.evaluate_external_event_wake_gate(
            schema_valid,
            card_is_waiting,
            external_event_matched,
            snooze_expired,
            mode_satisfied,
            human_confirmed,
        )
        assert dec == dec_pos
        assert dec in cns_triggers.EXTERNAL_EVENT_WAKE_GATE_DECISIONS
        seen.add(dec)

        if not schema_valid:
            assert dec == "deny_invalid_schema"
        elif not card_is_waiting:
            assert dec == "noop_not_waiting"
        elif human_confirmed:
            assert dec == "allow_human_wake"
        elif external_event_matched and mode_satisfied:
            assert dec == "surface_wake_external_event"
        elif snooze_expired:
            assert dec == "surface_wake_snooze_expired"
        else:
            assert dec == "waiting_unmet"

    assert seen == set(cns_triggers.EXTERNAL_EVENT_WAKE_GATE_DECISIONS)


def test_lean_external_event_wake_gate_matrix_matches_python_exactly() -> None:
    lean_path = ROOT / "formal" / "lean" / "CnsFormal" / "ExternalEventWakeGateMatrix.lean"
    assert lean_path.is_file()
    text = lean_path.read_text(encoding="utf-8")
    assert re.search(r"\bsorry\b", text) is None
    assert re.search(r"\baxiom\b", text) is None
    assert "namespace CnsFormal.ExternalEventWakeGateMatrix" in text

    row_re = re.compile(
        r"^\s*\|\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false)"
        r"\s*=>\s*ExternalEventWakeGateDecision\.([a-z_]+)\s*$",
        re.MULTILINE,
    )
    rows = row_re.findall(text)
    assert len(rows) == 64

    seen_inputs: set[tuple[bool, ...]] = set()
    for a, b, c, d, e, f, lean_dec in rows:
        args = tuple(tok == "true" for tok in (a, b, c, d, e, f))
        assert args not in seen_inputs
        seen_inputs.add(args)
        py_dec = cns_triggers.evaluate_external_event_wake_gate(*args)
        assert lean_dec == py_dec, f"Mismatch for {args}: lean={lean_dec} python={py_dec}"


# ---------------------------------------------------------------------------
# 3. Schema Validation & Hash Normalization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "valid_value",
    [
        "ci:run_99",
        "event:id_01",
        "build/pipeline-2.v1@sha256",
        "a",
        "a" * 128,
        ["ci:run_99"],
        ["event:id_01", "event:id_02", "event:id_01"],
        ("ci:run_1", "ci:run_2"),
    ],
)
def test_validate_wake_on_schema_accepts_valid_external_events(valid_value: Any) -> None:
    errs, warns = cns_triggers.validate_wake_on_schema(
        {"external_event": valid_value},
        card_status="deferred",
    )
    assert errs == []
    assert warns == []


@pytest.mark.parametrize(
    "bad_value",
    [
        "",
        [],
        ["ci:run_99", ""],
        ["ci:run_99", 42],
        ["ci:run_99", True],
        123,
        True,
        None,
        {"token": "ci:run_99"},
        "a" * 129,
        "ci run",
        " ci:run_99",
        "ci:run_99 ",
        "ci:run\t99",
        "ci:run\n99",
        "ci:run\x0099",
        "ci:run\x7f99",
        "../escape",
        "ci..run",
        "ci//run",
        "ci\\run",
        "-leading-dash",
        "ev;rm",
        "ev$(id)",
        [f"ev:{i}" for i in range(65)],
    ],
)
def test_validate_wake_on_schema_rejects_invalid_external_events(bad_value: Any) -> None:
    errs, _warns = cns_triggers.validate_wake_on_schema(
        {"external_event": bad_value},
        card_status="deferred",
    )
    assert errs, f"Expected schema error for {bad_value!r}"


def test_status_placement_for_external_event() -> None:
    for closed in ("done", "dropped", "moved"):
        errs, _ = cns_triggers.validate_wake_on_schema(
            {"external_event": "ci:run_99"}, card_status=closed
        )
        assert errs
        errs_h, _ = cns_triggers.validate_wake_on_schema(
            {"external_event": "ci:run_99"}, card_status=closed, hold=True
        )
        assert errs_h

    for waiting_status in ("todo", "blocked", "deferred"):
        errs, warns = cns_triggers.validate_wake_on_schema(
            {"external_event": "ci:run_99"}, card_status=waiting_status, hold=False
        )
        assert errs == []
        assert warns == []

    errs_ip, warns_ip = cns_triggers.validate_wake_on_schema(
        {"external_event": "ci:run_99"}, card_status="in_progress", hold=False
    )
    assert errs_ip == []
    assert len(warns_ip) == 1


def test_normalize_wake_on_for_hash_external_event_canonical() -> None:
    base = cns_triggers.normalize_wake_on_for_hash(
        {
            "external_event": ["ev:b", "ev:a", "ev:a"],
            "snoozed_until": "2026-12-31",
            "mode": "all",
        }
    )
    reordered = cns_triggers.normalize_wake_on_for_hash(
        {
            "mode": "all",
            "external_event": ["ev:a", "ev:b"],
            "snoozed_until": "2027-01-15",
        }
    )
    assert base == {"external_event": ["ev:a", "ev:b"], "mode": "all"}
    assert reordered == base

    single = cns_triggers.normalize_wake_on_for_hash({"external_event": "ci:run_99"})
    assert single == {"external_event": "ci:run_99"}


# ---------------------------------------------------------------------------
# 4. Deterministic Wake Semantics (Event OR Snooze Expiry, mode: any vs all)
# ---------------------------------------------------------------------------


def test_evaluate_wake_on_external_event_or_snooze_expiry(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    today = date(2026, 12, 20)

    for status in ("todo", "blocked", "deferred"):
        card = {
            "id": f"S1-{status}",
            "status": status,
            "wake_on": {"external_event": "ci:run_99", "snoozed_until": "2026-12-30"},
        }
        # Before snooze expiry, no matching event -> snoozed_defer
        res_wait = cns_triggers.evaluate_wake_on(
            card, repo_root=repo, epic_id="EPIC_001_TST", today=today, received_events=[]
        )
        assert res_wait["decision"] == "snoozed_defer"
        assert res_wait["external_event_gate_decision"] == "waiting_unmet"
        assert res_wait["wake_reason"] is None

        # Before snooze expiry, matching event arrives -> wakes early!
        res_evt = cns_triggers.evaluate_wake_on(
            card, repo_root=repo, epic_id="EPIC_001_TST", today=today, received_events={"ci:run_99"}
        )
        assert res_evt["decision"] == "surface_ready_to_wake"
        assert res_evt["external_event_gate_decision"] == "surface_wake_external_event"
        assert res_evt["wake_reason"] == "external_event"
        assert res_evt["external_events_matched"] == ["ci:run_99"]

        # Snooze expires, no event ever arrived -> wakes on expiry!
        res_exp = cns_triggers.evaluate_wake_on(
            card, repo_root=repo, epic_id="EPIC_001_TST", today=date(2026, 12, 30), received_events=set()
        )
        assert res_exp["decision"] == "surface_ready_to_wake"
        assert res_exp["external_event_gate_decision"] == "surface_wake_snooze_expired"
        assert res_exp["wake_reason"] == "snooze_expired"
        assert res_exp["snooze_expired"] is True

        # Human wake override works even before event or snooze expiry
        res_hum = cns_triggers.evaluate_wake_on(
            card,
            repo_root=repo,
            epic_id="EPIC_001_TST",
            today=today,
            received_events=set(),
            human_confirmed=True,
        )
        assert res_hum["decision"] == "allow_human_wake"
        assert res_hum["external_event_gate_decision"] == "allow_human_wake"
        assert res_hum["wake_reason"] == "human_override"

    # Without snoozed_until, card stays waiting until event matches
    no_snooze = {"id": "S1-NS", "status": "deferred", "wake_on": {"external_event": "event:id_01"}}
    res_ns = cns_triggers.evaluate_wake_on(
        no_snooze, repo_root=repo, epic_id="EPIC_001_TST", today=today, received_events={"other:1"}
    )
    assert res_ns["decision"] == "waiting_condition_unmet"
    assert res_ns["external_event_gate_decision"] == "waiting_unmet"

    # Closed statuses never wake even with matching event, expired snooze, and human override
    for closed in ("done", "dropped", "moved"):
        res_closed = cns_triggers.evaluate_wake_on(
            {
                "id": f"S1-{closed}",
                "status": closed,
                "wake_on": {"external_event": "ci:run_99", "snoozed_until": "2026-12-01"},
            },
            repo_root=repo,
            epic_id="EPIC_001_TST",
            today=today,
            received_events={"ci:run_99"},
            human_confirmed=True,
        )
        assert res_closed["decision"] == "deny_invalid_schema"
        assert res_closed["external_event_gate_decision"] == "deny_invalid_schema"

    # in_progress without hold=True does not wake
    res_ip = cns_triggers.evaluate_wake_on(
        {"id": "S1-IP", "status": "in_progress", "wake_on": {"external_event": "ci:run_99"}},
        repo_root=repo,
        epic_id="EPIC_001_TST",
        today=today,
        received_events={"ci:run_99"},
    )
    assert res_ip["decision"] == "noop_not_waiting"
    assert res_ip["external_event_gate_decision"] == "noop_not_waiting"

    # Invalid schema fails closed even with human_confirmed=True
    res_bad = cns_triggers.evaluate_wake_on(
        {"id": "S1-BAD", "status": "deferred", "wake_on": {"external_event": "bad token"}},
        repo_root=repo,
        epic_id="EPIC_001_TST",
        today=today,
        received_events={"bad token"},
        human_confirmed=True,
    )
    assert res_bad["decision"] == "deny_invalid_schema"
    assert res_bad["external_event_gate_decision"] == "deny_invalid_schema"


def test_evaluate_wake_on_external_event_modes_any_and_all(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    today = date(2026, 12, 20)

    # List token matching under mode: any vs mode: all
    card_any = {
        "id": "S1-ANY",
        "status": "deferred",
        "wake_on": {"mode": "any", "external_event": ["ev:a", "ev:b"]},
    }
    res_any = cns_triggers.evaluate_wake_on(
        card_any, repo_root=repo, epic_id="EPIC_001_TST", today=today, received_events={"ev:b"}
    )
    assert res_any["decision"] == "surface_ready_to_wake"
    assert res_any["wake_reason"] == "external_event"
    assert res_any["external_events_matched"] == ["ev:b"]
    assert res_any["external_events_unmet"] == ["ev:a"]

    card_all = {
        "id": "S1-ALL",
        "status": "deferred",
        "wake_on": {"mode": "all", "external_event": ["ev:a", "ev:b"]},
    }
    res_all_partial = cns_triggers.evaluate_wake_on(
        card_all, repo_root=repo, epic_id="EPIC_001_TST", today=today, received_events={"ev:a"}
    )
    assert res_all_partial["decision"] == "waiting_condition_unmet"
    assert res_all_partial["external_event_gate_decision"] == "waiting_unmet"

    res_all_done = cns_triggers.evaluate_wake_on(
        card_all, repo_root=repo, epic_id="EPIC_001_TST", today=today, received_events={"ev:a", "ev:b"}
    )
    assert res_all_done["decision"] == "surface_ready_to_wake"
    assert res_all_done["wake_reason"] == "external_event"

    # Mixed conditions (external_event + date) under mode: all
    mixed_all = {
        "id": "S1-MIX-ALL",
        "status": "blocked",
        "wake_on": {"mode": "all", "external_event": "ci:run_99", "date": "2099-01-01"},
    }
    res_mix_wait = cns_triggers.evaluate_wake_on(
        mixed_all, repo_root=repo, epic_id="EPIC_001_TST", today=today, received_events={"ci:run_99"}
    )
    assert res_mix_wait["decision"] == "waiting_condition_unmet"
    assert res_mix_wait["external_event_gate_decision"] == "waiting_unmet"

    res_mix_ok = cns_triggers.evaluate_wake_on(
        mixed_all,
        repo_root=repo,
        epic_id="EPIC_001_TST",
        today=date(2099, 1, 1),
        received_events={"ci:run_99"},
    )
    assert res_mix_ok["decision"] == "surface_ready_to_wake"
    assert res_mix_ok["wake_reason"] == "external_event"

    # Mixed conditions under mode: any (date met, external_event unmet, not snoozed)
    mixed_any = {
        "id": "S1-MIX-ANY",
        "status": "deferred",
        "wake_on": {"mode": "any", "external_event": "ci:run_99", "date": "2026-12-01"},
    }
    res_mix_any = cns_triggers.evaluate_wake_on(
        mixed_any, repo_root=repo, epic_id="EPIC_001_TST", today=today, received_events=set()
    )
    assert res_mix_any["decision"] == "surface_ready_to_wake"
    assert res_mix_any["wake_reason"] == "condition_met"


# ---------------------------------------------------------------------------
# 5. record_external_event() & load_external_events() Safety / Zero Overhead
# ---------------------------------------------------------------------------


def test_record_and_load_external_events_lifecycle(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)

    # Zero overhead when unused: returns {} and does not create .cns-board/
    assert cns_triggers.load_external_events(repo) == {}
    assert not (repo / ".cns-board").exists()

    rec1 = cns_triggers.record_external_event(
        repo,
        "ci:run_99",
        source="ci",
        metadata={"status": "ok"},
        recorded_at_utc="2026-12-29T07:00:00Z",
    )
    assert rec1["duplicate"] is False
    assert rec1["token"] == "ci:run_99"
    assert rec1["recorded_at_utc"] == "2026-12-29T07:00:00Z"

    ev_path = repo / ".cns-board" / "external_events.json"
    assert ev_path.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(ev_path.stat().st_mode) == 0o600

    # Idempotent re-record preserves original timestamp
    rec_dup = cns_triggers.record_external_event(
        repo,
        "ci:run_99",
        source="ci",
        recorded_at_utc="2026-12-29T09:00:00Z",
    )
    assert rec_dup["duplicate"] is True
    assert rec_dup["recorded_at_utc"] == "2026-12-29T07:00:00Z"

    loaded = cns_triggers.load_external_events(repo)
    assert "ci:run_99" in loaded
    assert loaded["ci:run_99"]["metadata"] == {"status": "ok"}

    # Public-only viewer fails closed (cannot read local_private .cns-board/)
    pub_viewer = cns_storage.ViewerContext.from_exclude_private(True)
    assert cns_triggers.load_external_events(repo, viewer=pub_viewer) == {}

    # Reject invalid token / source / metadata
    with pytest.raises(ValueError):
        cns_triggers.record_external_event(repo, "bad token")
    with pytest.raises(ValueError):
        cns_triggers.record_external_event(repo, "event:ok", source="bad source")
    with pytest.raises(ValueError):
        cns_triggers.record_external_event(repo, "event:ok", metadata="not-a-dict")  # type: ignore[arg-type]


def test_external_events_symlink_and_corrupt_fail_closed(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    bdir = repo / ".cns-board"
    bdir.mkdir(parents=True, exist_ok=True)
    ev_path = bdir / "external_events.json"

    # Corrupt JSON fails loudly
    ev_path.write_text("{corrupt json", encoding="utf-8")
    os.chmod(ev_path, 0o600)
    with pytest.raises(cns_triggers.ExternalEventStateError):
        cns_triggers.load_external_events(repo)

    # Unsafe permissions fail closed
    if os.name != "nt":
        ev_path.write_text(json.dumps({"events": {}}), encoding="utf-8")
        os.chmod(ev_path, 0o644)
        with pytest.raises(cns_triggers.ExternalEventStateError):
            cns_triggers.load_external_events(repo)

    # Symlinked file fails closed
    ev_path.unlink()
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"events": {"ci:run_1": {"token": "ci:run_1"}}}), encoding="utf-8")
    ev_path.symlink_to(outside)
    with pytest.raises(cns_triggers.ExternalEventStateError):
        cns_triggers.load_external_events(repo)


def test_scan_repo_wake_triggers_external_events_and_privacy(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    ep_pub = _write_epic(repo, "specs/EPIC_001_PUB", "EPIC_001_PUB")
    _write_card(
        ep_pub,
        "S1-01",
        status="deferred",
        wake_on_yaml="wake_on:\n  external_event: ci:run_99",
    )
    _write_card(
        ep_pub,
        "S1-02",
        status="todo",
        wake_on_yaml="wake_on:\n  external_event: event:priv_01",
        visibility="private",
    )

    cns_triggers.record_external_event(repo, "ci:run_99", source="ci")
    cns_triggers.record_external_event(repo, "event:priv_01", source="local")

    # Public scan excludes private card and uses caller-supplied received_events
    pub_scan = cns_triggers.scan_repo_wake_triggers(
        repo,
        exclude_private=True,
        received_events={"ci:run_99", "event:priv_01"},
        today=date(2026, 12, 29),
    )
    assert [c["card_id"] for c in pub_scan["woken_candidates"]] == ["S1-01"]
    assert pub_scan["woken_candidates"][0]["wake_reason"] == "external_event"

    # Full local scan loads persisted .cns-board/external_events.json and finds both
    full_scan = cns_triggers.scan_repo_wake_triggers(
        repo,
        exclude_private=False,
        today=date(2026, 12, 29),
    )
    assert {c["card_id"] for c in full_scan["woken_candidates"]} == {"S1-01", "S1-02"}


# ---------------------------------------------------------------------------
# 6. cns_reflex.py Deterministic $0 Integration (Zero LLM Wake Budget)
# ---------------------------------------------------------------------------


def test_reflex_external_event_wake_is_zero_budget_and_bypasses_llm_rate_limit(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    ep = _write_epic(repo, "specs/EPIC_001_PUB", "EPIC_001_PUB")
    _write_card(
        ep,
        "S1-01",
        status="deferred",
        wake_on_yaml='wake_on:\n  external_event: "ci:run_99"\n  snoozed_until: "2027-01-15"',
    )
    _write_card(
        ep,
        "S1-02",
        status="todo",
        hold=True,
        wake_on_yaml='wake_on:\n  date: "2026-01-01"',
    )
    cns_triggers.record_external_event(repo, "ci:run_99", source="ci")

    # Fill the 5/min LLM reflex wake bucket first
    base_ts = datetime(2026, 12, 29, 7, 0, 0, tzinfo=timezone.utc).timestamp()
    for i in range(5):
        cns_reflex.evaluate_reflexes(
            repo,
            dry_run=False,
            now=base_ts + i,
            enforce_wake_rate_limit=True,
            event_overrides=[
                {
                    "event_type": "card_ready_unclaimed",
                    "epic_id": "EPIC_001_PUB",
                    "card_id": f"FILL-{i}",
                    "trust_tier": "trusted_owner",
                    "summary": f"fill bucket {i}",
                }
            ],
        )

    # Now evaluate full repo scan: S1-01 fires via $0 external_event_wake even with full 5/min bucket!
    res = cns_reflex.evaluate_reflexes(
        repo,
        dry_run=True,
        exclude_private=False,
        now=base_ts + 10.0,
        enforce_wake_rate_limit=True,
    )
    assert res["llm_tokens_used"] == 0
    assert res["wakes_in_last_minute"] == 5

    ext_recs = [r for r in res["local_noops"] if r.get("event_type") == "external_event_wake"]
    assert len(ext_recs) == 1
    assert ext_recs[0]["card_id"] == "S1-01"
    assert ext_recs[0]["classification"] == "local_noop"
    assert ext_recs[0]["wake_reason"] == "external_event"
    assert ext_recs[0]["consumes_llm_wake_budget"] is False
    assert ext_recs[0]["cost_usd"] == 0.0
    assert res["summary"]["external_event_wake_count"] == 1

    # Classic wake_on card S1-02 still emits wake_on_ready (approval) and IS rate-limited by 5/min bucket
    classic_recs = [r for r in res["events"] if r.get("card_id") == "S1-02"]
    assert len(classic_recs) == 1
    assert classic_recs[0]["event_type"] == "wake_on_ready"
    assert classic_recs[0]["classification"] == "approval"
    assert classic_recs[0]["gate_reason"] == "deny_rate_limit"


def test_reflex_tick_explicit_external_event_in_memory_and_override_blocked(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)

    # Attempting to override external_event_wake to burn LLM budget via reflex.yaml is rejected
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "reflex.yaml").write_text(
        "rules:\n  - id: bad_ext\n    event_type: external_event_wake\n    classification: addressed\n",
        encoding="utf-8",
    )
    _cfg, rules, warnings = cns_reflex._load_reflex_config(repo)
    assert any("external_event_wake" in w or "local_noop" in w for w in warnings)
    ext_rule = next(r for r in rules if r["event_type"] == "external_event_wake")
    assert ext_rule["classification"] == "local_noop"

    # Explicit external_event passed into reflex_tick matches caller cards in memory with zero disk write
    cards = [
        {
            "id": "S1-01",
            "epic_id": "EPIC_001_PUB",
            "status": "deferred",
            "wake_on": {"external_event": "event:id_01"},
        },
        {
            "id": "S1-02",
            "epic_id": "EPIC_001_PUB",
            "status": "deferred",
            "visibility": "private",
            "wake_on": {"external_event": "event:id_01"},
        },
        {
            "id": "S1-03",
            "epic_id": "EPIC_001_PUB",
            "status": "deferred",
            "wake_on": {"external_event": "event:other"},
        },
    ]
    res = cns_reflex.reflex_tick(
        repo,
        events=[{"event_type": "external_event", "token": "event:id_01"}],
        cards=cards,
        now_utc="2026-12-29T07:30:00Z",
        dry_run=True,
        exclude_private=True,
    )
    assert not (repo / ".cns-board" / "external_events.json").exists()
    assert res["llm_tokens_used"] == 0
    assert res["wakes_in_last_minute"] == 0
    ext_recs = [r for r in res["local_noops"] if r.get("event_type") == "external_event_wake"]
    assert [r["card_id"] for r in ext_recs] == ["S1-01"]
    assert ext_recs[0]["wake_reason"] == "external_event"
    assert ext_recs[0]["external_events_matched"] == ["event:id_01"]
    assert ext_recs[0]["consumes_llm_wake_budget"] is False
