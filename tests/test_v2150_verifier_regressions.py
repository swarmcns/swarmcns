"""Regression tests for EPIC_071_SPI (v2.15.0) cold cross-model verifier findings."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_backlog  # noqa: E402
import cns_card_lifecycle  # noqa: E402
import cns_control  # noqa: E402
import cns_gc  # noqa: E402
import cns_inbound_hooks  # noqa: E402
import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402
import cns_triggers  # noqa: E402
import epic as epic_mod  # noqa: E402


def _init_minimal_epic(repo: Path, name: str, *, extra_epic_fm: str = "") -> epic_mod.Epic:
    ep_dir = repo / "specs" / name
    cns_dir = ep_dir / "_cns"
    work_dir = cns_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (cns_dir / "EPIC.md").write_text(
        f"---\nid: {name}\ntitle: {name}\nstatus: active\nscope: Test epic\n"
        f"tracked_by:\n  - _cns/STATE.md\nopen_items: []\nsupersedes: []\nsuperseded_by: []\n"
        f"{extra_epic_fm}created: '2026-12-29'\nupdated: '2026-12-29'\n---\n\n# {name}\n",
        encoding="utf-8",
    )
    (cns_dir / "STATE.md").write_text(
        "# State\n\nLast checkpoint: 2026-12-29 01:00 ET\n\n<!-- eos:auto:start -->\n<!-- eos:auto:end -->\n",
        encoding="utf-8",
    )
    (cns_dir / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    return epic_mod.load_epic(ep_dir)


def _write_card(
    ep: epic_mod.Epic,
    cid: str,
    *,
    status: str = "todo",
    deps: list[str] | None = None,
    extra_fm: str = "",
) -> Path:
    deps_yaml = "[" + ", ".join(deps or []) + "]"
    p = ep.work / f"{cid}.md"
    p.write_text(
        f"---\nid: {cid}\ntitle: Card {cid}\nstage: S1\nlane: core\ngate: G1\nowner: test\n"
        f"status: {status}\nagent: null\n"
        f"depends_on: {deps_yaml}\ndecisions: []\nspec: []\nevidence: []\n"
        f"{extra_fm}created: '2026-12-29'\nupdated: '2026-12-29'\n---\n\n# {cid}\n\n"
        f"## Scope\nReal scope text.\n\n## Key facts\n- Verified.\n\n## Remaining\n- None.\n\n"
        f"## Acceptance\n- Done.\n\n## History\n- 2026-12-29 01:00 ET — created.\n",
        encoding="utf-8",
    )
    return p


def test_p0_02_compact_promote_same_epic_cross_epic_deps_and_wake_on_card_done(tmp_path: Path) -> None:
    src = _init_minimal_epic(tmp_path, "EPIC_001_SRC")
    dst = _init_minimal_epic(tmp_path, "EPIC_002_DST")
    watcher = _init_minimal_epic(tmp_path, "EPIC_003_WCH")

    _write_card(src, "S1-01", status="todo", extra_fm="wake_on:\n  external_event: ci:run_1\n")
    _write_card(src, "S1-02", status="todo", deps=["S1-01"])
    _write_card(watcher, "S1-01", status="todo", deps=["EPIC_001_SRC/S1-01"])
    _write_card(
        watcher,
        "S1-02",
        status="deferred",
        extra_fm="wake_on:\n  card_done: EPIC_001_SRC/S1-01\n",
    )
    epic_mod.render_epic(src)
    epic_mod.render_epic(dst)
    epic_mod.render_epic(watcher)

    res = cns_backlog.promote_card(
        tmp_path,
        src_card_id="S1-01",
        from_epic="EPIC_001_SRC",
        to_epic="EPIC_002_DST",
        compact_source=True,
        epic_mod=epic_mod,
    )
    assert res["compacted"] is True
    assert not (src.work / "S1-01.md").exists()

    # Archived source stub had wake_on cleared (P1-02)
    arch_card = epic_mod.parse_card(src.eos / "archive" / "S1-01.md")
    assert arch_card.meta.get("wake_on") is None

    # Same-epic depends_on (src/S1-02) and cross-epic depends_on (watcher/S1-01) validate cleanly!
    rep_src = epic_mod.validate(src)
    assert rep_src.errors == [], rep_src.errors
    rep_dst = epic_mod.validate(dst)
    assert rep_dst.errors == [], rep_dst.errors
    rep_wch = epic_mod.validate(watcher)
    assert rep_wch.errors == [], rep_wch.errors

    # Before dst/S1-01 is done, src/S1-02 and watcher/S1-01 MUST NOT be ready
    assert [c.id for c in epic_mod.ready_cards(epic_mod.load_cards(src)[0], epic=src, repo_root=tmp_path)] == []
    assert [c.id for c in epic_mod.ready_cards(epic_mod.load_cards(watcher)[0], epic=watcher, repo_root=tmp_path)] == []

    # Complete destination card and verify ready_cards, brief_card, preflight, and wake_on.card_done all resolve via compacted ledger!
    epic_mod._set_status_unlocked(dst, res["dest_card_id"], "done", "Finished target card")
    src_ready = [c.id for c in epic_mod.ready_cards(epic_mod.load_cards(src)[0], epic=src, repo_root=tmp_path)]
    wch_ready = [c.id for c in epic_mod.ready_cards(epic_mod.load_cards(watcher)[0], epic=watcher, repo_root=tmp_path)]
    assert "S1-02" in src_ready
    assert "S1-01" in wch_ready
    brief_txt = epic_mod.build_brief(src, "S1-02", no_recall=True, no_repo_map=True)
    assert "MISSING CARD" not in brief_txt
    assert "compacted; moved to EPIC_002_DST/" in brief_txt

    import cns_preflight  # noqa: PLC0415

    pf_res = cns_preflight.run_preflight_check(
        tmp_path,
        epics=["EPIC_001_SRC", "EPIC_003_WCH"],
        cards=["EPIC_001_SRC/S1-02", "EPIC_003_WCH/S1-01"],
    )
    missing_blockers = [b for b in pf_res.get("hard_blockers", []) if b.get("code") == "MISSING_PREREQUISITE"]
    assert missing_blockers == [], missing_blockers

    scan = cns_triggers.scan_repo_wake_triggers(tmp_path)
    ready_ids = {item["card_id"] for item in scan.get("woken_candidates", [])}
    assert "S1-02" in ready_ids


def test_p1_01_inbound_replay_dedup_immune_to_unsigned_source_spoofing(tmp_path: Path) -> None:
    ep = _init_minimal_epic(tmp_path, "EPIC_001_INB")
    _write_card(ep, "S1-01", status="todo", extra_fm="tags: null\nwake_on:\n  external_event: ev:go\n")

    class _Handler:
        handler_id = "h1"
        source = "trusted_hook"
        allowed_transitions = {"todo": frozenset({"done"})}

        def plan_transitions(self, request: object, payload: dict, *, fenced_body: str) -> list[cns_inbound_hooks.PlannedCardTransition]:
            return [
                cns_inbound_hooks.PlannedCardTransition(
                    epic_id="EPIC_001_INB",
                    card_id="S1-01",
                    new_status="done",
                    add_tags=("hooked",),
                    note="closed via webhook",
                )
            ]

    secret = b"s3cr3t-hmac-key"
    ts = int(time.time())
    body = b'{"ok":true}'
    sig = cns_inbound_hooks.compute_inbound_hmac_sha256(secret, body, timestamp=ts)
    disp = cns_inbound_hooks.InboundWebhookDispatcher(
        tmp_path,
        secret_resolver=lambda hid: secret if hid == "h1" else None,
        handlers=[{"handler_id": "h1", "source": "trusted_hook", "trusted": True, "handler": _Handler()}],
    )

    r1 = disp.dispatch(
        cns_inbound_hooks.InboundWebhookRequest(
            handler_id="h1",
            source="caller_src_a",
            event_id="evt_99",
            raw_body=body,
            signature=sig,
            timestamp=ts,
        ),
        now_ts=float(ts),
    )
    assert r1.ok is True
    assert r1.verdict == "allow_dispatch"

    # Closed card has wake_on stripped and tags: null upgraded cleanly (P1-02)
    c1 = epic_mod.parse_card(ep.work / "S1-01.md")
    assert c1.status == "done"
    assert c1.meta.get("wake_on") is None
    assert "hooked" in (c1.meta.get("tags") or [])
    assert epic_mod.validate(ep).errors == []

    # Replaying exact signed body with mutated unsigned request.source MUST fail with deny_replay_event!
    r2 = disp.dispatch(
        cns_inbound_hooks.InboundWebhookRequest(
            handler_id="h1",
            source="spoofed_src_b",
            event_id="evt_99",
            raw_body=body,
            signature=sig,
            timestamp=ts,
        ),
        now_ts=float(ts),
    )
    assert r2.ok is False
    assert r2.verdict == "deny_replay_event"


def test_p1_02_external_event_rejects_dotdot_and_isolates_callback_error(tmp_path: Path) -> None:
    bad = cns_inbound_hooks.PlannedCardTransition(
        epic_id="EPIC_001_INB",
        card_id="S1-01",
        new_status="in_progress",
        external_event="ci..run",
    )
    ok_bad, _msg = cns_inbound_hooks._validate_transition_plan_item(bad)
    assert ok_bad is False

    bad_nl = cns_inbound_hooks.PlannedCardTransition(
        epic_id="EPIC_001_INB",
        card_id="S1-01",
        new_status="in_progress",
        external_event="ci:run\n",
    )
    ok_nl, _msg2 = cns_inbound_hooks._validate_transition_plan_item(bad_nl)
    assert ok_nl is False

    ep = _init_minimal_epic(tmp_path, "EPIC_001_CB")
    _write_card(ep, "S1-01", status="todo", extra_fm="tags:\n  - alpha\n")

    class _CbHandler:
        handler_id = "hcb"
        source = "cb_hook"

        def plan_transitions(self, request: object, payload: dict, *, fenced_body: str) -> list[cns_inbound_hooks.PlannedCardTransition]:
            return [
                cns_inbound_hooks.PlannedCardTransition(
                    epic_id="EPIC_001_CB",
                    card_id="S1-01",
                    new_status="in_progress",
                    add_tags=("beta",),
                    external_event="ci:ok_1",
                )
            ]

    def _boom(_tok: str, _meta: dict) -> None:
        raise RuntimeError("callback_failed")

    secret = b"cb-secret"
    ts = int(time.time())
    body = b"{}"
    sig = cns_inbound_hooks.compute_inbound_hmac_sha256(secret, body, timestamp=ts)
    disp = cns_inbound_hooks.InboundWebhookDispatcher(
        tmp_path,
        secret_resolver=lambda _hid: secret,
        handlers=[{"handler_id": "hcb", "source": "cb_hook", "trusted": True, "handler": _CbHandler()}],
        on_external_event=_boom,
    )
    res = disp.dispatch(
        cns_inbound_hooks.InboundWebhookRequest(
            handler_id="hcb",
            source="cb_hook",
            event_id="evt_cb_1",
            raw_body=body,
            signature=sig,
            timestamp=ts,
        ),
        now_ts=float(ts),
    )
    # Callback failure is caught cleanly outside epic_lock and reported in errors
    assert res.ok is False
    assert any(e.get("error") == "external_event_callback_failed" for e in res.errors)
    # Block-list tags preserved + merged!
    c_after = epic_mod.parse_card(ep.work / "S1-01.md")
    assert set(c_after.meta.get("tags") or []) >= {"alpha", "beta"}


def test_p1_03_reflex_tick_merges_persisted_and_explicit_external_events_for_mode_all(tmp_path: Path) -> None:
    ep = _init_minimal_epic(tmp_path, "EPIC_001_ALL")
    _write_card(
        ep,
        "S1-01",
        status="todo",
        extra_fm="wake_on:\n  mode: all\n  external_event:\n    - ev:a\n    - ev:b\n",
    )
    cns_triggers.record_external_event(tmp_path, "ev:a", source="test")
    tick = cns_reflex.reflex_tick(
        tmp_path,
        events=[{"event_type": "external_event", "token": "ev:b"}],
        dry_run=True,
    )
    assert tick["summary"]["external_event_wake_count"] == 1
    # Pure external_event pulse must NOT emit a spurious raw external_event item
    all_eval_types = [
        r.get("event_type")
        for bucket in ("local_noops", "evaluated_events", "wake_recommendations", "suppressed")
        for r in tick.get(bucket, [])
    ]
    assert "external_event" not in all_eval_types
    assert "external_event_wake" in all_eval_types


def test_p1_04_validate_window_budgets_and_gc_viewer_clamping(tmp_path: Path) -> None:
    bad_ep = _init_minimal_epic(
        tmp_path,
        "EPIC_001_BADWB",
        extra_epic_fm="window_budgets:\n  daily_action_cap: -5\n",
    )
    rep = epic_mod.validate(bad_ep)
    assert any("window_budgets" in e for e in rep.errors), rep.errors

    # Repo config stream window_budgets validation
    good_ep = _init_minimal_epic(tmp_path, "EPIC_002_GOOD")
    (tmp_path / "cns").mkdir(parents=True, exist_ok=True)
    (tmp_path / "cns" / "cns_repo_config.yaml").write_text(
        "streams:\n  - id: ops\n    path: specs/EPIC_002_GOOD\n    window_budgets:\n      replenish_target: true\n",
        encoding="utf-8",
    )
    rep_cfg = epic_mod.validate(good_ep)
    assert any("window_budgets" in e for e in rep_cfg.errors), rep_cfg.errors

    # ViewerContext.public_only() clamps include_private in cns_gc (default include_private=True)
    priv_streams = cns_gc._load_configured_stream_entries(tmp_path, include_private=False)
    assert all(not e.get("private") for e in priv_streams)
    priv_local_ep = _init_minimal_epic(tmp_path, "EPIC_099_PRIVLOC")
    _write_card(priv_local_ep, "S1-01", status="done")
    _write_card(good_ep, "S1-01", status="done", extra_fm="tags: [crm]\n")
    (tmp_path / "cns" / "cns_local_streams.yaml").write_text(
        "streams:\n  - id: local_priv\n    path: specs/EPIC_099_PRIVLOC\n    visibility: local_private\n",
        encoding="utf-8",
    )
    pub_scan = cns_gc.scan_shipped_drift(tmp_path, viewer=cns_storage.ViewerContext.public_only())
    scanned_ep_ids = {e.get("epic_id") for e in pub_scan.get("unclosed_epics", [])}
    assert "EPIC_099_PRIVLOC" not in scanned_ep_ids
    scanned_card_ids = {c.get("card_id") for c in pub_scan.get("unclosed_cards", [])}
    assert "S1-01" not in scanned_card_ids


def test_p2_01_chat_assistant_advertises_extension_api_v13() -> None:
    ans = cns_control._local_grounded_chat(
        {},
        "What is EXTENSION_API_VERSION and register_inbound_webhook_handlers?",
        writable=False,
    )
    assert 'EXTENSION_API_VERSION = "1.3"' in ans["reply"]
    assert "register_inbound_webhook_handlers" in ans["reply"]


def test_p2_02_lifecycle_viewer_kwarg_and_audit_forward_ledger(tmp_path: Path) -> None:
    src = _init_minimal_epic(tmp_path, "EPIC_001_AUD")
    dst = _init_minimal_epic(tmp_path, "EPIC_002_AUD")
    _write_card(src, "S1-01", status="todo")
    res = cns_backlog.promote_card(
        tmp_path,
        src_card_id="S1-01",
        from_epic="EPIC_001_AUD",
        to_epic="EPIC_002_AUD",
        compact_source=True,
        epic_mod=epic_mod,
    )
    dest_card = epic_mod.parse_card(dst.work / f"{res['dest_card_id']}.md")
    chk = cns_card_lifecycle.check_card_reference_integrity(
        tmp_path,
        dst,
        dest_card,
        epic_mod=epic_mod,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert chk["ok"] is False
    assert chk["promoted_from_link"] is not None

    # Clear promoted_from on dest card and confirm audit_backlog_reconciliation catches it!
    epic_mod._mutate_card_front_matter_unlocked(
        dst,
        res["dest_card_id"],
        {"promoted_from": None},
        "Test clearing promoted_from",
        allow_if_claimed=True,
    )
    aud = cns_backlog.audit_backlog_reconciliation(tmp_path, epic_mod=epic_mod)
    assert aud["ok"] is False
    assert any("compacted ledger points to" in e.get("summary", "") for e in aud["errors"])
