"""Regression suite for S5-03 Plane 3 Cross-Seam & Cross-Epic Audit (P3-01..P3-11).

Covers:
  - P3-01 (P0): PRIV-06 scope_id persistence in wave_history.json & ResultsLedger,
    eff_viewer enforcement in cns_adaptive._spi_read_json, and fail-closed legacy rows.
  - P3-02 (P1): Fence-safe StartupContextMiddleware & build_targeted_startup_packet
    headroom reservation and truncation (zero severed <untrusted_*> XML tags).
  - P3-03, P3-04, P3-11 (P1/P2): summarize_models_status / save_models_config /
    save_global_models_config trait round-tripping, cns_repo_config.yaml trait merging,
    removal of _FRONTIER_MODEL_RE / _LOW_COST_MODEL_RE, Anthropic output_config gating,
    OpenAI reasoning vs non-reasoning separation & 1-hop wire probe, test_model_connection
    thinking headroom, LoopbackLlmProxy nested Gemini/Anthropic clamping, cns_control.py &
    sibling caller min_response_tokens floors.
  - P3-05, P3-06, P3-07 (P1): Live cns_frontier GapLedger & cns_recall Hebbian signals,
    evaluate_ceremony_level strict receipt_verified check, concurrent mutex+CAS bandit &
    ceremony persistence with bounded LRU eviction, Impossibility Dossier DEC-REFRAME-*
    card blocking + cns_mandates freeze/cooloff/L0 clamping, and live autopilot.py wiring.
  - P3-08, P3-09, P3-10 (P1/P2): Multi-mount & zero-knowledge private-ref:<sha8> split
    barriers in cns_triggers.py, .cns-local schedule_state.json resolution with .eos-local
    dual-read fallback, stat-keyed admitted_skills & per-wave load_cards caching, and
    scoped ps -E -p descendant sweep in watchdog.py.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
AUTOPILOT = ROOT / "modules" / "autopilot"
for _p in (FRAMEWORK, AUTOPILOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import autopilot  # noqa: E402
import cns_adaptive  # noqa: E402
import cns_autopilot_kernel  # noqa: E402
import cns_control  # noqa: E402
import cns_llm_router  # noqa: E402
import cns_mandates  # noqa: E402
import cns_privacy  # noqa: E402
import cns_recall  # noqa: E402
import cns_routing  # noqa: E402
import cns_skills  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import cns_triggers  # noqa: E402
import epic as epic_mod  # noqa: E402
import runners  # noqa: E402
import watchdog  # noqa: E402

_SHA_A = "a" * 64
_SHA_B = "b" * 64


def _init_git_repo(
    tmp_path: Path,
    name: str = "repo",
    *,
    extra_cfg: dict[str, Any] | None = None,
) -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {"version": 1}
    if extra_cfg:
        cfg.update(extra_cfg)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", ".gitignore", "cns/cns_repo_config.yaml"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    return repo


def _write_epic(
    repo: Path,
    epic_name: str,
    *,
    rel_parent: str = "specs",
    visibility: str = "public",
    split_children: list[str] | None = None,
) -> Path:
    ep_dir = repo / rel_parent / epic_name
    meta_dir = ep_dir / "_cns"
    (meta_dir / "work").mkdir(parents=True, exist_ok=True)
    fm: dict[str, Any] = {
        "id": epic_name,
        "title": f"Epic {epic_name}",
        "status": "active",
        "visibility": visibility,
    }
    if split_children is not None:
        fm["split_children"] = list(split_children)
    (meta_dir / "EPIC.md").write_text(
        "---\n" + yaml.safe_dump(fm, sort_keys=False) + "---\n",
        encoding="utf-8",
    )
    return ep_dir


def _write_card(
    ep_dir: Path,
    card_id: str,
    *,
    title: str = "Card",
    status: str = "todo",
    owns_paths: list[str] | None = None,
    depends_on: list[str] | None = None,
    extra_meta: dict[str, Any] | None = None,
) -> Path:
    fm: dict[str, Any] = {
        "id": card_id,
        "title": title,
        "kind": "task",
        "stage": "S1",
        "status": status,
        "depends_on": list(depends_on or []),
        "owns_paths": list(owns_paths or []),
    }
    if extra_meta:
        fm.update(extra_meta)
    cpath = ep_dir / "_cns" / "work" / f"{card_id}.md"
    cpath.write_text(
        "---\n" + yaml.safe_dump(fm, sort_keys=False) + f"---\n\n# {card_id} — {title}\n\n## Scope\n\nTest scope.\n\n## Acceptance\n\n1. Pass.\n",
        encoding="utf-8",
    )
    return cpath


def _assert_balanced_untrusted_tags(text: str) -> None:
    tag_re = re.compile(r"<(/?)(untrusted_[A-Za-z0-9_:-]+)\b[^>]*>", re.IGNORECASE)
    stack: list[str] = []
    for m in tag_re.finditer(text):
        is_close = m.group(1) == "/"
        name = m.group(2).lower()
        if not is_close:
            stack.append(name)
        else:
            assert stack, f"Unexpected closing tag </{name}> in:\n{text}"
            top = stack.pop()
            assert top == name, f"Mismatched tag </{name}> for <{top}> in:\n{text}"
    assert not stack, f"Unclosed <untrusted_*> tag(s) {stack} in:\n{text}"


# ---------------------------------------------------------------------------
# 1. P3-01 (P0): PRIV-06 Cross-Scope Isolation & Fail-Closed Defaults
# ---------------------------------------------------------------------------


def test_p3_01_wave_history_and_results_ledger_scope_isolation_and_fail_closed(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path, "p3_01_repo")
    _write_epic(repo, "EPIC_PUB", visibility="public")
    _write_epic(repo, "EPIC_TEAM", visibility="repo_private")
    _write_epic(repo, "EPIC_PRIV", rel_parent=".cns-local/private", visibility="local_private")

    # 1. record_wave_history_event stamps authoritative scope_id (and fails closed when omitted on unknown cards)
    ev_pub = cns_autopilot_kernel.record_wave_history_event(
        repo,
        epic_id="EPIC_PUB",
        card_id="C-PUB",
        outcome="loss",
        scope_id="public",
        is_private=False,
    )
    assert ev_pub["scope_id"] == "public"
    assert ev_pub["is_private"] is False

    ev_team = cns_autopilot_kernel.record_wave_history_event(
        repo,
        epic_id="EPIC_TEAM",
        card_id="C-TEAM",
        outcome="loss",
        scope_id="repo_private",
        is_private=True,
    )
    assert ev_team["scope_id"] == "repo_private"
    assert ev_team["is_private"] is True

    ev_priv = cns_autopilot_kernel.record_wave_history_event(
        repo,
        epic_id="EPIC_PRIV",
        card_id="C-PRIV",
        outcome="loss",
    )
    assert ev_priv["scope_id"] == "local_private"
    assert ev_priv["is_private"] is True

    # Inject a legacy row lacking both scope_id and is_private targeting a public card ID:
    # fail-closed reader MUST treat unscoped rows as local_private and never perturb public S(c).
    wh_path = repo / ".cns-local" / "wave_history.json"
    wh_doc = json.loads(wh_path.read_text(encoding="utf-8"))
    wh_doc["events"].append(
        {
            "ts": 9999999999.0,
            "epic_id": "EPIC_PUB",
            "card_id": "C-CLEAN",
            "card_uid": "EPIC_PUB/C-CLEAN",
            "wave": 2,
            "kind": "wave_outcome",
            "outcome": "loss",
        }
    )
    wh_path.write_text(json.dumps(wh_doc), encoding="utf-8")

    # 2. ResultsLedger.record_outcome stamps authoritative scope_id (preserving repo_private vs local_private)
    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    r_team = ledger.record_outcome(
        "loss",
        card_uid="EPIC_TEAM/C-TEAM",
        card_id="C-TEAM",
        epic_id="EPIC_TEAM",
        scope_id="repo_private",
        is_private=True,
    )
    r_priv = ledger.record_outcome(
        "loss",
        card_uid="EPIC_PRIV/C-PRIV",
        card_id="C-PRIV",
        epic_id="EPIC_PRIV",
        scope_id="local_private",
        is_private=True,
    )
    assert r_team["scope_id"] == "repo_private"
    assert r_priv["scope_id"] == "local_private"

    # Public-only signal collection sees ONLY EPIC_PUB/C-PUB; zero private or legacy-unscoped leakage!
    sig_pub = cns_adaptive.collect_adaptive_priority_signals(
        repo,
        ledger_entries=ledger.load(exclude_private=False)["entries"],
        exclude_private=True,
    )
    assert sig_pub["fail_rates"] == {"EPIC_PUB/C-PUB": 1.0, "C-PUB": 1.0}
    assert "EPIC_TEAM/C-TEAM" not in sig_pub["fail_rates"]
    assert "EPIC_PRIV/C-PRIV" not in sig_pub["fail_rates"]
    assert "EPIC_PUB/C-CLEAN" not in sig_pub["fail_rates"]
    assert "EPIC_TEAM/C-TEAM" not in sig_pub["salience_map"]
    assert "EPIC_PRIV/C-PRIV" not in sig_pub["salience_map"]

    # Team viewer (public + repo_private) sees repo_private but NOT local_private
    team_viewer = cns_storage.ViewerContext(
        viewer_id="team_pod",
        visible=frozenset({"public", "repo_private"}),
    )
    sig_team = cns_adaptive.collect_adaptive_priority_signals(
        repo,
        ledger_entries=ledger.load(exclude_private=False)["entries"],
        viewer=team_viewer,
    )
    assert "EPIC_TEAM/C-TEAM" in sig_team["fail_rates"]
    assert "EPIC_TEAM/C-TEAM" in sig_team["salience_map"]
    assert "EPIC_PRIV/C-PRIV" not in sig_team["fail_rates"]
    assert "EPIC_PRIV/C-PRIV" not in sig_team["salience_map"]

    # Private failures on a public-named sibling cannot perturb public select_ready_cards order
    candidates = [
        {"card_uid": "EPIC_PUB/C-CLEAN", "card_id": "C-CLEAN"},
        {"card_uid": "EPIC_PUB/C-OTHER", "card_id": "C-OTHER"},
    ]
    ranked = cns_adaptive.select_ready_cards(candidates, repo_root=repo, exclude_private=True)
    assert [c["card_id"] for c in ranked] == ["C-CLEAN", "C-OTHER"]


# ---------------------------------------------------------------------------
# 2. P3-02 (P1): Fence-Safe StartupContextMiddleware Budgeting & Truncation
# ---------------------------------------------------------------------------


def test_p3_02_startup_context_never_severs_untrusted_xml_fences_and_reserves_headroom(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path, "p3_02_repo")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    for idx in range(15):
        (repo / "src" / f"mod_{idx}.py").write_text(f"def sym_{idx}():\n    return {idx}\n", encoding="utf-8")

    ledger = cns_autopilot_kernel.ResultsLedger(repo)
    for idx in range(6):
        ledger.record_outcome(
            "loss",
            card_uid=f"EPIC_01/C-{idx}",
            card_id=f"C-{idx}",
            epic_id="EPIC_01",
            summary=f"Detailed failure summary {idx}: " + ("alpha " * 40),
            is_private=False,
            scope_id="public",
        )

    obs_dir = repo / ".cns-local" / "observational_memory"
    obs_dir.mkdir(parents=True, exist_ok=True)
    pub_hash = hashlib.sha256(b"public").hexdigest()[:24]
    (obs_dir / f"{pub_hash}.json").write_text(
        json.dumps(
            {
                "scope_id": "public",
                "doc_id": "obs_pub",
                "retained": [
                    {"id": f"o{i}", "summary": f"mod_0.py sym_0 invariant note {i} " + ("beta " * 35)}
                    for i in range(4)
                ],
            }
        ),
        encoding="utf-8",
    )

    recalls = [
        {"author": "recall", "summary": f"Recall hint {i} for mod_0.py " + ("gamma " * 35)}
        for i in range(4)
    ]

    for cap in (512, 650, 888, 1250, 1900, 2750, 3400, 4800, 8000):
        mw = cns_autopilot_kernel.StartupContextMiddleware(
            repo,
            max_total_chars=cap,
            exclude_private=True,
        )
        out = mw.build_context(
            active_card={
                "id": "C-TARGET",
                "uid": "EPIC_01/C-TARGET",
                "title": "Harden mod_0.py",
                "owns_paths": ["src/mod_0.py"],
                "target_symbols": ["sym_0"],
                "scope": "Scope text " * 30,
                "acceptance": "Acceptance text " * 30,
            },
            active_epic={"id": "EPIC_01", "title": "Epic 01"},
            ledger=ledger,
            recall_hints=recalls,
            attempt_timeout_seconds=180,
            campaign_elapsed_seconds=12.0,
            campaign_wall_cap_seconds=900,
            scoped_spend_band="green",
        )
        prompt = out["rendered_prompt"]
        assert len(prompt) <= cap
        _assert_balanced_untrusted_tags(prompt)
        pkt = out["targeted_startup_packet"]
        if pkt is not None and pkt.get("rendered"):
            _assert_balanced_untrusted_tags(pkt["rendered"])
            if pkt["rendered"] not in prompt:
                assert pkt["truncated"] is True

    # At default 8000 chars, targeted_startup_packet headroom is reserved and present
    mw_default = cns_autopilot_kernel.StartupContextMiddleware(repo, max_total_chars=8000, exclude_private=True)
    out_def = mw_default.build_context(
        active_card={"id": "C-TARGET", "owns_paths": ["src/mod_0.py"], "target_symbols": ["sym_0"]},
        ledger=ledger,
        recall_hints=recalls,
    )
    assert out_def["targeted_startup_packet"] is not None
    assert "Targeted Startup Context" in out_def["rendered_prompt"]
    assert "mod_0.py sym_0 invariant note" in out_def["rendered_prompt"]


# ---------------------------------------------------------------------------
# 3. P3-03, P3-04, P3-11: Router Round-Trip, Wire Formats, Proxy & Headroom
# ---------------------------------------------------------------------------


def test_p3_03_models_status_roundtrip_partial_ui_projection_and_repo_yaml_traits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_git_repo(
        tmp_path,
        "p3_03_repo",
        extra_cfg={
            "models": {
                "default_effort": "high",
                "capabilities": {
                    "gemini/gemini-future-x": {
                        "supports_effort": True,
                        "effort_wire_format": "gemini_thinking_level",
                        "max_output_tokens": 65536,
                    }
                },
            },
            "adaptive": {
                "model_traits": {
                    "anthropic/claude-future-y": {
                        "supports_effort": True,
                        "effort_wire_format": "anthropic_adaptive",
                        "default_ceremony_hint": "C0",
                    }
                }
            },
        },
    )
    global_settings = tmp_path / "global_settings.json"
    monkeypatch.setenv("CNS_GLOBAL_SETTINGS_PATH", str(global_settings))

    eff = cns_llm_router.load_effective_models_config(repo)
    assert eff["default_effort"] == "high"
    assert eff["capabilities"]["gemini/gemini-future-x"]["effort_wire_format"] == "gemini_thinking_level"
    assert eff["capabilities"]["anthropic/claude-future-y"]["effort_wire_format"] == "anthropic_adaptive"

    cns_llm_router.save_models_config(
        repo,
        {
            "profiles": {
                "gem_prof": {
                    "provider": "gemini",
                    "model": "gemini-future-x",
                    "api_key_env": "GEMINI_API_KEY",
                    "effort": "max",
                    "max_tokens": 32768,
                    "timeout_seconds": 95,
                    "supports_thinking_level": True,
                    "default_ceremony_hint": "C0",
                }
            }
        },
        merge=True,
    )
    status = cns_llm_router.summarize_models_status(repo)
    assert status["default_effort"] == "high"
    assert status["default_max_tokens_per_call"] == 65536
    assert "gemini/gemini-future-x" in status["capabilities"]
    gprof = status["profiles"]["gem_prof"]
    assert gprof["effort"] == "max"
    assert gprof["max_tokens"] == 32768
    assert gprof["timeout_seconds"] == 95
    assert gprof["supports_thinking_level"] is True

    # Simulate legacy 8-key UI save with merge=False: existing effort & capability traits are preserved!
    cns_llm_router.save_models_config(
        repo,
        {
            "profiles": {
                "gem_prof": {
                    "provider": "gemini",
                    "model": "gemini-future-x",
                    "base_url": "https://generativelanguage.googleapis.com/v1beta",
                    "api_key_env": "GEMINI_API_KEY",
                    "cost_tier": "frontier",
                    "allow_card_override": False,
                    "data_collection": "deny",
                    "enabled": True,
                }
            }
        },
        merge=False,
    )
    status_after = cns_llm_router.summarize_models_status(repo)
    gprof_after = status_after["profiles"]["gem_prof"]
    assert gprof_after["effort"] == "max"
    assert gprof_after["max_tokens"] == 32768
    assert gprof_after["supports_thinking_level"] is True

    # Global scope save helper also preserves effort, traits, and capabilities
    cns_llm_router.save_global_models_config(
        {
            "default_effort": "medium",
            "capabilities": {"openai/o9-future": {"supports_effort": True, "max_tokens_param": "max_completion_tokens"}},
            "profiles": {
                "glob_oai": {
                    "provider": "openai",
                    "model": "o9-future",
                    "api_key_env": "OPENAI_API_KEY",
                    "effort": "high",
                    "max_tokens_param": "max_completion_tokens",
                }
            },
        },
        merge=False,
    )
    g_raw = json.loads(global_settings.read_text(encoding="utf-8"))
    assert g_raw["models"]["profiles"]["glob_oai"]["effort"] == "high"
    assert g_raw["models"]["profiles"]["glob_oai"]["max_tokens_param"] == "max_completion_tokens"
    assert "openai/o9-future" in g_raw["models"]["capabilities"]


def test_p3_04_and_p3_11_wire_formats_connection_test_proxy_clamping_and_callers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Zero hardcoded model-version regex constants in cns_llm_router
    assert not hasattr(cns_llm_router, "_FRONTIER_MODEL_RE")
    assert not hasattr(cns_llm_router, "_LOW_COST_MODEL_RE")

    # 2. Anthropic non-adaptive thinking never leaks output_config.effort when eff_max_tok is small
    ant_small: dict[str, Any] = {}
    cns_llm_router.apply_effort_to_payload(
        ant_small,
        provider="anthropic",
        kind="anthropic",
        capabilities=cns_llm_router.PROVIDER_CAPABILITIES_FALLBACK["anthropic"],
        eff_max_tok=512,
        effort="high",
        explicit_max_tokens=True,
    )
    assert "output_config" not in ant_small

    # 3. OpenAI non-reasoning vs reasoning separation + max->high mapping + 1-hop 400 probe
    oai_non_reas = cns_llm_router.resolve_model_capabilities("gpt-4.1-mini", provider="openai", warn_on_fallback=False)
    assert oai_non_reas["supports_effort"] is False
    assert oai_non_reas["omit_max_tokens_by_default"] is True
    p_non: dict[str, Any] = {}
    cns_llm_router.apply_effort_to_payload(
        p_non,
        provider="openai",
        kind="openai_compat",
        capabilities=oai_non_reas,
        eff_max_tok=65536,
        effort="low",
        explicit_max_tokens=False,
    )
    assert "reasoning_effort" not in p_non
    assert "max_tokens" not in p_non

    oai_reas = cns_llm_router.resolve_model_capabilities(
        "o9-reasoning",
        provider="openai",
        profile={"supports_effort": True},
        warn_on_fallback=False,
    )
    p_reas: dict[str, Any] = {}
    cns_llm_router.apply_effort_to_payload(
        p_reas,
        provider="openai",
        kind="openai_compat",
        capabilities=oai_reas,
        eff_max_tok=16384,
        effort="max",
        explicit_max_tokens=True,
    )
    assert p_reas["reasoning_effort"] == "high"
    assert p_reas["max_completion_tokens"] == 16384
    assert "temperature" not in p_reas

    # 1-hop HTTP 400 wire probe when uncataloged OpenAI reasoning model rejects max_tokens/temperature
    sent_payloads: list[dict[str, Any]] = []

    def _fake_probe_send(url: str, payload: dict[str, Any], headers: dict[str, str], **kw: Any):
        sent_payloads.append(json.loads(json.dumps(payload)))
        if len(sent_payloads) == 1 and ("temperature" in payload or "max_tokens" in payload):
            return None, 400, "http_400", "HTTP 400: Unsupported parameter: 'max_tokens' is not supported; use 'max_completion_tokens'."
        return {"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}], "usage": {}}, 200, "", ""

    monkeypatch.setattr(cns_llm_router, "_send_http_json", _fake_probe_send)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-oai")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test-gem")

    repo = _init_git_repo(tmp_path, "p3_04_repo")
    conn_oai = cns_llm_router.test_model_connection(
        repo,
        profile_config={
            "provider": "openai",
            "model": "uncataloged-o99",
            "api_key_env": "OPENAI_API_KEY",
        },
        resolve_dns=False,
    )
    assert conn_oai["ok"] is True
    assert len(sent_payloads) == 2
    assert "max_completion_tokens" in sent_payloads[-1]
    assert sent_payloads[-1]["max_completion_tokens"] >= 1024

    # 4. test_model_connection on Gemini uses effort="low" and >= 1024 tokens (never 64)
    gem_payloads: list[dict[str, Any]] = []

    def _fake_gem_send(url: str, payload: dict[str, Any], headers: dict[str, str], **kw: Any):
        gem_payloads.append(json.loads(json.dumps(payload)))
        return {
            "candidates": [{"content": {"parts": [{"text": '{"target_stream":"inbox","confidence":0.9,"reason":"ok"}'}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 10},
        }, 200, "", ""

    monkeypatch.setattr(cns_llm_router, "_send_http_json", _fake_gem_send)
    conn_gem = cns_llm_router.test_model_connection(
        repo,
        profile_config={
            "provider": "gemini",
            "model": "gemini-2.5-pro",
            "api_key_env": "GEMINI_API_KEY",
        },
        resolve_dns=False,
    )
    assert conn_gem["ok"] is True
    g_cfg = gem_payloads[-1]["generationConfig"]
    assert g_cfg["maxOutputTokens"] >= 1024
    assert g_cfg["thinkingConfig"]["thinkingBudget"] < g_cfg["maxOutputTokens"]

    # 5. cns_routing & cns_control use min_response_tokens floors instead of tight 512/4096 ceilings
    cns_llm_router.save_models_config(
        repo,
        {
            "profiles": {
                "gem_triage": {
                    "provider": "gemini",
                    "model": "gemini-2.5-flash",
                    "api_key_env": "GEMINI_API_KEY",
                }
            },
            "surfaces": {
                "inbox_triage": {"profile": "gem_triage", "fallbacks": []},
                "dashboard_chat": {"profile": "gem_triage", "fallbacks": []},
            },
        },
    )
    gem_payloads.clear()
    triage_res = cns_routing.classify_with_llm_router(
        repo,
        title="Bug report",
        body="App crashes on login",
        resolve_dns=False,
    )
    assert triage_res["ok"] is True
    assert gem_payloads[-1]["generationConfig"]["maxOutputTokens"] >= 4096

    gem_payloads.clear()
    txt, err = cns_control._call_gemini_provider(
        {"provider": "gemini", "model": "gemini-2.5-pro", "api_key_env": "GEMINI_API_KEY", "effort": "high"},
        "<cns_snapshot_data>{}</cns_snapshot_data>",
        "status?",
        [],
    )
    assert err == ""
    assert txt is not None
    assert gem_payloads[-1]["generationConfig"]["maxOutputTokens"] >= 16384
    assert gem_payloads[-1]["generationConfig"]["thinkingConfig"]["thinkingBudget"] > 2048

    # 6. LoopbackLlmProxy nested Gemini & Anthropic clamping
    forwarded_bodies: list[dict[str, Any]] = []

    class _CaptureOpener:
        def open(self, req: Any, timeout: float = 10.0) -> Any:
            forwarded_bodies.append(json.loads(req.data.decode("utf-8")))

            class _R:
                status = 200
                headers = {"Content-Type": "application/json"}

                def read(self, _n: int = -1) -> bytes:
                    return b'{"ok": true}'

                def __enter__(self) -> "_R":
                    return self

                def __exit__(self, *a: Any) -> bool:
                    return False

            return _R()

    monkeypatch.setattr(cns_llm_router, "_build_llm_opener", lambda **kw: _CaptureOpener())

    proxy_ant = cns_llm_router.LoopbackLlmProxy(
        run_token="tok-proxy-1",
        upstream_base_url="https://api.anthropic.com/v1",
        upstream_api_key="test-upstream-key-stub",
        provider="anthropic",
        max_tokens=2048,
        resolve_dns=False,
    )
    st_code, _, _ = proxy_ant._forward_request(
        method="POST",
        raw_path="/v1/messages",
        req_headers={"Authorization": "Bearer tok-proxy-1", "Content-Type": "application/json"},
        body_bytes=json.dumps(
            {
                "model": "claude-sonnet-4",
                "max_tokens": 16000,
                "thinking": {"type": "enabled", "budget_tokens": 12000},
                "messages": [{"role": "user", "content": "hi"}],
            }
        ).encode("utf-8"),
    )
    assert st_code == 200
    assert forwarded_bodies[-1]["max_tokens"] == 2048
    assert 1024 <= forwarded_bodies[-1]["thinking"]["budget_tokens"] < 2048

    proxy_gem = cns_llm_router.LoopbackLlmProxy(
        run_token="tok-proxy-2",
        upstream_base_url="https://generativelanguage.googleapis.com/v1beta",
        upstream_api_key="AIza-real",
        provider="gemini",
        max_tokens=1500,
        resolve_dns=False,
    )
    st_code_g, _, _ = proxy_gem._forward_request(
        method="POST",
        raw_path="/v1beta/models/gemini-2.5-pro:generateContent",
        req_headers={"Authorization": "Bearer tok-proxy-2", "Content-Type": "application/json"},
        body_bytes=json.dumps(
            {
                "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
                "generationConfig": {"maxOutputTokens": 65536, "thinkingConfig": {"thinkingBudget": 32000}},
            }
        ).encode("utf-8"),
    )
    assert st_code_g == 200
    assert forwarded_bodies[-1]["generationConfig"]["maxOutputTokens"] == 1500
    assert forwarded_bodies[-1]["generationConfig"]["thinkingConfig"]["thinkingBudget"] < 1500

    # 7. Sibling callers (cns_reflex, cns_email_cos, cns_digest) guarantee >= 1024..3072 min_response_tokens headroom
    import cns_digest  # noqa: PLC0415
    import cns_email_cos  # noqa: PLC0415
    import cns_reflex  # noqa: PLC0415

    routed_min_resp: list[tuple[str, int | None]] = []
    orig_route = cns_llm_router.route_llm_call

    def _spy_route(*a: Any, **kw: Any):
        routed_min_resp.append((str(kw.get("surface")), kw.get("min_response_tokens")))
        return orig_route(*a, **kw)

    monkeypatch.setattr(cns_llm_router, "route_llm_call", _spy_route)
    cns_reflex.evaluate_reflex_llm_hook(repo, prompt="status?", dry_run=True)
    cns_email_cos.triage_inbox_item_with_router(repo, title="Hello", body="World")
    cns_digest.build_strategy_digest(repo, summarize=True, max_tokens=600)

    surf_map = dict(routed_min_resp)
    assert surf_map["autopilot_reflex"] is not None and surf_map["autopilot_reflex"] >= 1536
    assert surf_map["inbox_triage"] is not None and surf_map["inbox_triage"] >= 1024
    assert surf_map["summarizer_and_digest"] is not None and surf_map["summarizer_and_digest"] >= 2048


# ---------------------------------------------------------------------------
# 4. P3-05, P3-06, P3-07: Live Signals, Receipt-Verified Ceremony, CAS+LRU,
#    Impossibility Dossier Blocking/Mandates & Live Autopilot Wiring
# ---------------------------------------------------------------------------


def test_p3_05_p3_06_p3_07_ceremony_cas_concurrency_dossier_blocking_and_autopilot_e2e(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_git_repo(tmp_path, "p3_05_repo")

    # 1. Live GapLedger & Hebbian signal pull when .cns-local/gap_ledger.json is absent
    monkeypatch.setattr(
        "cns_frontier.build_frontier",
        lambda *a, **kw: {"gap_ledger": [{"node_id": "EPIC_LIVE/C-GAP", "failed_attempts": 5, "scope_id": "public"}]},
    )
    monkeypatch.setattr(
        cns_recall,
        "collect_card_hebbian_boosts",
        lambda *a, **kw: {"EPIC_LIVE/C-GAP": 1.75},
    )
    live_sig = cns_adaptive.collect_adaptive_priority_signals(repo, exclude_private=True)
    assert live_sig["gap_failures"]["EPIC_LIVE/C-GAP"] == 5
    assert live_sig["hebbian_boosts"]["EPIC_LIVE/C-GAP"] == 1.75

    # 2. evaluate_ceremony_level NEVER treats unverified wins as verified
    unverified_wins = [
        {"model_id": "m-test", "domain": "lean4", "subtree_id": "s1", "wave": w, "outcome": "win"}
        for w in (1, 2, 3)
    ]
    cer_unver = cns_adaptive.evaluate_ceremony_level(
        repo,
        model_id="m-test",
        domain="lean4",
        subtree_id="s1",
        wave_events=unverified_wins,
    )
    assert cer_unver["consecutive_stalled_waves"] == 3
    assert cer_unver["ceremony_level"] == "c1_guided_dag"

    # 3. Concurrent ThreadPoolExecutor CAS updates + bounded LRU eviction on bandit & ceremony state
    small_lru_cfg = cns_adaptive.load_adaptive_config(repo, warn_on_fallback=False)
    small_lru_cfg["bandit"]["max_contexts"] = 16
    small_lru_cfg["ceremony"]["max_arms"] = 16

    def _worker_task(idx: int) -> tuple[dict[str, Any], dict[str, Any]]:
        b_out = cns_adaptive.record_bandit_outcome(
            repo,
            scope_id="public",
            domain=f"dom_{idx % 20}",
            strategy=f"strat_{idx % 4}",
            model_profile="prof_a",
            depth=1,
            rollup_id="shared-dedup-rollup" if idx >= 20 else f"rollup-{idx}",
            verified_win=True,
            verify_receipt_sha=_SHA_A,
            total_subtree_cost_usd=0.05,
            parent_reservation_usd=1.0,
            config=small_lru_cfg,
        )
        c_out = cns_adaptive.evaluate_ceremony_level(
            repo,
            model_id="m-conc",
            domain="general",
            subtree_id=f"sub_{idx}",
            wave_events=[],
            config=small_lru_cfg,
        )
        return b_out, c_out

    with ThreadPoolExecutor(max_workers=8) as pool:
        conc_results = list(pool.map(_worker_task, range(26)))

    dedup_accepts = sum(1 for idx, (b_out, _) in enumerate(conc_results) if idx >= 20 and b_out["accepted"])
    assert dedup_accepts == 1  # Strictly 1 of 6 concurrent duplicate rollup_id writers succeeded!
    b_post = cns_adaptive.load_bandit_posteriors(repo)
    assert len(b_post["contexts"]) <= 16
    cer_doc = json.loads((repo / ".cns-local" / "ceremony_state.json").read_text(encoding="utf-8"))
    assert len(cer_doc["arms"]) <= 16

    # 4. Impossibility Dossier registers blocked_cards/target_paths & honors freeze / L0 goal locks
    ep_dir = _write_epic(repo, "EPIC_070_DOS", visibility="public")
    _write_card(
        ep_dir,
        "S1-FALSE",
        title="Falsified conjecture",
        owns_paths=["src/conj.py"],
        extra_meta={"kernel_falsified": True, "epistemic_rank": 3},
    )
    dos_hold = cns_adaptive.emit_impossibility_dossier(
        repo,
        goal_id="S1-FALSE",
        epic_id="EPIC_070_DOS",
        trigger_reason="kernel_falsified",
        kernel_counterexample="counterexample x=0",
        target_paths=["src/conj.py"],
        mandate_verdict="hold_for_human",
    )
    assert dos_hold["action"] == "paused_awaiting_human"
    ep_obj = epic_mod.Epic(ep_dir)
    cards_map, _ = epic_mod.load_cards(ep_obj)
    blockers = cns_mandates.resolve_blocking_decisions(repo, ep_dir, cards_map["S1-FALSE"], all_cards=cards_map)
    assert any(b.get("decision_id") == dos_hold["decision_id"] for b in blockers)

    # Target goal itself L0-locked forces paused_awaiting_human even under mandate_verdict="allow"
    dos_l0 = cns_adaptive.emit_impossibility_dossier(
        repo,
        goal_id="S1-L0-GOAL",
        epic_id="EPIC_070_DOS",
        mandate_verdict="allow",
        allow_autonomous_reframing=True,
        goal_l0_locked=True,
        spend_band="green",
        register_decision_record=False,
    )
    assert dos_l0["action"] == "paused_awaiting_human"
    assert dos_l0["status_reason"] == "target_goal_l0_locked"

    # Autopilot soft-freeze also clamps autonomous_reframe -> paused_awaiting_human
    cns_mandates.freeze_autopilot(repo, reason="audit freeze test", actor="human")
    try:
        dos_frozen = cns_adaptive.emit_impossibility_dossier(
            repo,
            goal_id="S1-FROZEN-GOAL",
            epic_id="EPIC_070_DOS",
            mandate_verdict="allow",
            allow_autonomous_reframing=True,
            spend_band="green",
            register_decision_record=False,
        )
        assert dos_frozen["action"] == "paused_awaiting_human"
        assert dos_frozen["status_reason"] == "autopilot_frozen"
    finally:
        cns_mandates.unfreeze_autopilot(repo, actor="human")

    # 5. Live autopilot.dispatch_epic strict_v2 win enriches wave_history + ResultsLedger + bandit
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(tmp_path / "global_cns_home"))
    repo_ap = _init_git_repo(
        tmp_path,
        "p3_05_ap_live",
        extra_cfg={
            "repo_id": "test-p3-ap",
            "modules": ["autopilot"],
            "autopilot": {"enabled": True, "max_workers": 1},
            "autopilot_v2": {"enabled": True, "max_workers": 1},
            "worktree": {"enabled": True, "isolation_mode": "sibling"},
        },
    )
    (repo_ap / "src").mkdir(parents=True, exist_ok=True)
    (repo_ap / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    ep_ap = repo_ap / "specs" / "EPIC_001_APT"
    epic_mod.init_epic(ep_ap, "EPIC_001_APT", "Autopilot Plane 3 Live Test", light=False, scope="Test scope.")
    ep_ap_obj = epic_mod.load_epic(ep_ap)
    epic_mod.new_card(
        ep_ap_obj,
        "S1-01",
        "Update VALUE",
        "S1",
        lane="core",
        owns_paths=["src/app.py"],
        scope="Update src/app.py VALUE.",
        acceptance="src/app.py sets VALUE = 2.",
    )
    subprocess.run(["git", "-C", str(repo_ap), "add", "src/app.py", "specs"], check=True)
    subprocess.run(["git", "-C", str(repo_ap), "commit", "-q", "-m", "seed epic"], check=True)

    runners_cfg = repo_ap / ".cns-local" / "autopilot_runners.json"
    runners_cfg.write_text(
        json.dumps(
            {
                "runners": {
                    "py-edit": {
                        "command": [
                            sys.executable,
                            "-c",
                            "from pathlib import Path; Path('src/app.py').write_text('VALUE = 2\\n', encoding='utf-8')",
                        ],
                        "prompt_mode": "stdin",
                        "timeout_seconds": 30,
                    },
                    "py-fail": {
                        "command": [sys.executable, "-c", "import sys; sys.exit(1)"],
                        "prompt_mode": "stdin",
                        "timeout_seconds": 30,
                    },
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    os.chmod(runners_cfg, 0o600)

    disp = autopilot.dispatch_epic(
        repo_ap,
        epic_path=ep_ap,
        runner_name="py-edit",
        profile_name="engineer",
        strict_v2=True,
        budget_cap_usd=10.0,
        grace_seconds=0.1,
        verify_cmd=[sys.executable, "-c", "import sys; sys.exit(0)"],
        cross_model_verifier=lambda _ctx: {
            "passed": True,
            "auditor_name": "gemini-verifier",
            "auditor_model_family": "google_gemini",
        },
        module_enabled=True,
    )
    assert disp["ok"] is True, disp
    assert len(disp["dispatched"]) == 1
    w_res = disp["dispatched"][0]
    assert w_res["outcome"] == "win"
    assert w_res["ceremony"] is not None
    assert w_res["bandit"] is not None and w_res["bandit"]["accepted"] is True

    wh_live = cns_autopilot_kernel.load_wave_history(repo_ap)
    win_evs = [e for e in wh_live["events"] if e.get("outcome") == "win"]
    assert len(win_evs) == 1
    assert win_evs[0]["scope_id"] == "public"
    assert win_evs[0]["model_id"]
    assert win_evs[0]["domain"]
    assert win_evs[0]["subtree_id"]
    assert re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", win_evs[0]["verify_receipt_sha"])

    # 6. Live autopilot.dispatch_epic on kernel_falsified card failure emits Impossibility Dossier
    #    and blocks subsequent re-dispatch via DEC-REFRAME-*!
    epic_mod.new_card(
        ep_ap_obj,
        "S1-02",
        "Falsified conjecture card",
        "S1",
        lane="core",
        owns_paths=["src/app.py"],
        scope="Attempt falsified conjecture.",
        acceptance="Should fail and emit DEC-REFRAME-*.",
    )
    c2_path = ep_ap / "_cns" / "work" / "S1-02.md"
    c2_raw = c2_path.read_text(encoding="utf-8").replace("stage: S1\n", "stage: S1\nkernel_falsified: true\nepistemic_rank: 3\n", 1)
    c2_path.write_text(c2_raw, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_ap), "add", "specs"], check=True)
    subprocess.run(["git", "-C", str(repo_ap), "commit", "-q", "-m", "add falsified card"], check=True)

    disp_fail = autopilot.dispatch_epic(
        repo_ap,
        epic_path=ep_ap,
        card_id="S1-02",
        runner_name="py-fail",
        profile_name="engineer",
        strict_v2=True,
        budget_cap_usd=10.0,
        grace_seconds=0.1,
        module_enabled=True,
    )
    assert disp_fail["ok"] is False
    w_fail = disp_fail["dispatched"][0]
    assert w_fail["impossibility_dossier"] is not None
    assert w_fail["impossibility_dossier"]["action"] == "paused_awaiting_human"
    assert w_fail["impossibility_dossier"]["decision_id"].startswith("DEC-REFRAME-")

    # Re-dispatching S1-02 is immediately blocked by DEC-REFRAME-*
    disp_re = autopilot.dispatch_epic(
        repo_ap,
        epic_path=ep_ap,
        card_id="S1-02",
        runner_name="py-edit",
        profile_name="engineer",
        strict_v2=True,
        budget_cap_usd=10.0,
        dry_run=True,
        module_enabled=True,
    )
    assert disp_re["gate_allowed"] is False
    assert disp_re["gate_reason"] == "deny_blocking_decision"


# ---------------------------------------------------------------------------
# 5. P3-08, P3-09, P3-10: Multi-Mount & Zero-Knowledge Triggers, .cns-local
#    Schedule Paths, Stat-Keyed Caches & Scoped Watchdog ps -E
# ---------------------------------------------------------------------------


def test_p3_08_p3_09_triggers_multi_mount_upward_privacy_split_and_cns_local_schedule(
    tmp_path: Path,
) -> None:
    sqlite_dir = tmp_path / "mounted_archive_sql"
    sqlite_dir.mkdir(parents=True, exist_ok=True)
    repo = _init_git_repo(
        tmp_path,
        "p3_08_repo",
        extra_cfg={
            "storage": {
                "mounts": {
                    "archive_sql": {
                        "backend": "sqlite_local",
                        "db_dir": str(sqlite_dir),
                        "scope": "public",
                    }
                }
            }
        },
    )

    # Seed child epic EPIC_SQL_CHILD inside the secondary SQLite mount
    reg = cns_storage.StoreRegistry.for_repo(repo)
    sql_store = reg.get_provider("archive_sql")
    sql_store.write_cas(
        cns_storage.ObjRef("sqlite_local", "archive_sql", "specs/EPIC_SQL_CHILD/_cns/EPIC.md"),
        "---\nid: EPIC_SQL_CHILD\ntitle: Mounted Child\nstatus: active\n---\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    sql_card_ref = cns_storage.ObjRef("sqlite_local", "archive_sql", "specs/EPIC_SQL_CHILD/_cns/work/M-01.md")
    sql_store.write_cas(
        sql_card_ref,
        "---\nid: M-01\ntitle: Mounted Task\nstatus: todo\n---\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )

    # Seed upward-split private child epic EPIC_PRIV_SECRET in .cns-local/private/
    priv_child_dir = _write_epic(
        repo,
        "EPIC_PRIV_SECRET",
        rel_parent=".cns-local/private",
        visibility="local_private",
    )
    priv_card_path = _write_card(priv_child_dir, "SEC-99", title="Top secret card", status="todo")
    priv_tok = cns_privacy.private_ref_token("EPIC_PRIV_SECRET")

    # Public parent epic depends on BOTH the SQLite-mounted child AND the private-ref child
    pub_parent_dir = _write_epic(
        repo,
        "EPIC_PUB_PARENT",
        visibility="public",
        split_children=["EPIC_SQL_CHILD", priv_tok],
    )
    _write_card(pub_parent_dir, "P-01", title="Parent done card", status="done")

    # Downstream public release card waiting on epic_complete: EPIC_PUB_PARENT
    pub_downstream_dir = _write_epic(repo, "EPIC_PUB_RELEASE", visibility="public")
    _write_card(
        pub_downstream_dir,
        "REL-01",
        title="Cut release after parent",
        status="deferred",
        extra_meta={"wake_on": {"epic_complete": "EPIC_PUB_PARENT"}},
    )

    # 1) While mounted child & private child are todo -> waiting (zero private ID leak)
    scan_1 = cns_triggers.scan_repo_wake_triggers(repo, exclude_private=True, today=date(2026, 12, 28))
    assert scan_1["woken_candidates"] == []
    assert len(scan_1["waiting_triggers"]) == 1
    dump_1 = json.dumps(scan_1)
    assert "EPIC_PRIV_SECRET" not in dump_1
    assert "SEC-99" not in dump_1

    # 2) Close mounted SQLite child -> still waiting on private-ref barrier
    sql_store.write_cas(
        sql_card_ref,
        "---\nid: M-01\ntitle: Mounted Task\nstatus: done\n---\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    scan_2 = cns_triggers.scan_repo_wake_triggers(repo, exclude_private=True, today=date(2026, 12, 28))
    assert scan_2["woken_candidates"] == []

    # 3) Close private child card -> public barrier unblocks for local CLI scan with ZERO private ID/count leak!
    priv_card_path.write_text(
        "---\nid: SEC-99\ntitle: Top secret card\nstatus: done\n---\n",
        encoding="utf-8",
    )
    scan_3 = cns_triggers.scan_repo_wake_triggers(repo, exclude_private=True, today=date(2026, 12, 28))
    assert [c["card_id"] for c in scan_3["woken_candidates"]] == ["REL-01"]
    dump_3 = json.dumps(scan_3)
    assert "EPIC_PRIV_SECRET" not in dump_3
    assert "SEC-99" not in dump_3

    # 4) Unauthorized public_only viewer fails closed on private-ref barrier
    scan_unauth = cns_triggers.scan_repo_wake_triggers(
        repo,
        exclude_private=True,
        viewer=cns_storage.ViewerContext.public_only(),
        today=date(2026, 12, 28),
    )
    assert scan_unauth["woken_candidates"] == []
    assert len(scan_unauth["waiting_triggers"]) == 1

    # 5) P3-09: Cron schedule persistence writes to .cns-local/schedule_state.json (zero stray .eos-local/)
    sched_res = cns_triggers.evaluate_schedule_due(
        "hourly_ops",
        "0 * * * *",
        now_utc=datetime(2026, 12, 28, 5, 0, tzinfo=timezone.utc),
        repo_root=repo,
        record=True,
    )
    assert sched_res["due"] is True
    assert (repo / ".cns-local" / "schedule_state.json").is_file()
    assert not (repo / ".eos-local").exists()

    # Dual-read fallback for legacy .eos-local-only repo
    leg_repo = tmp_path / "legacy_eos_sched"
    (leg_repo / ".eos-local").mkdir(parents=True)
    leg_state = leg_repo / ".eos-local" / "schedule_state.json"
    leg_state.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "updated_at_utc": "2026-12-28T05:00:00Z",
                "schedules": {
                    "hourly_ops": {
                        "cron": "0 * * * *",
                        "last_fired_utc": "2026-12-28T05:00:00Z",
                        "fire_count": 1,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    os.chmod(leg_state, 0o600)
    leg_eval = cns_triggers.evaluate_schedule_due(
        "hourly_ops",
        "0 * * * *",
        now_utc=datetime(2026, 12, 28, 5, 15, tzinfo=timezone.utc),
        repo_root=leg_repo,
        record=False,
    )
    assert leg_eval["due"] is False


def test_p3_10_stat_keyed_skill_cache_per_wave_load_cards_cache_and_scoped_watchdog_ps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_git_repo(tmp_path, "p3_10_repo", extra_cfg={"autopilot": {"enabled": True}})
    cns_adaptive.clear_startup_caches()

    # 1. Stat-keyed verify_admitted_skills cache hits on unchanged file and invalidates on write
    skills_path = repo / ".cns-local" / "admitted_skills.json"
    skills_path.write_text(json.dumps({"version": 1, "entries": []}), encoding="utf-8")
    os.chmod(skills_path, 0o600)

    verify_calls = {"count": 0}
    orig_verify = cns_skills.verify_admitted_skills

    def _counting_verify(*a: Any, **kw: Any) -> dict[str, Any]:
        verify_calls["count"] += 1
        return orig_verify(*a, **kw)

    monkeypatch.setattr(cns_skills, "verify_admitted_skills", _counting_verify)

    for _ in range(4):
        cns_adaptive.build_targeted_startup_packet(
            repo,
            active_card={"title": "Test", "owns_paths": ["src/a.py"]},
            cortex_recall={"dead_ends": [], "proved_lemmas": []},
            obs_memory=[],
        )
    assert verify_calls["count"] == 1

    # Touching admitted_skills.json invalidates stat cache immediately
    skills_path.write_text(json.dumps({"version": 1, "entries": [], "updated": 2}), encoding="utf-8")
    os.chmod(skills_path, 0o600)
    cns_adaptive.build_targeted_startup_packet(
        repo,
        active_card={"title": "Test", "owns_paths": ["src/a.py"]},
        cortex_recall={"dead_ends": [], "proved_lemmas": []},
        obs_memory=[],
    )
    assert verify_calls["count"] == 2

    # 2. Per-wave load_cards snapshot cache avoids redundant card re-parsing across dry-run wave tick
    ep_dir = _write_epic(repo, "EPIC_001_CACHE", visibility="public")
    _write_card(ep_dir, "S1-01", title="Cached card", owns_paths=["src/a.py"])
    load_calls = {"count": 0}
    orig_load_cards = epic_mod.load_cards

    def _counting_load_cards(*a: Any, **kw: Any):
        load_calls["count"] += 1
        return orig_load_cards(*a, **kw)

    monkeypatch.setattr(epic_mod, "load_cards", _counting_load_cards)
    autopilot.dispatch_epic(
        repo,
        epic_path=ep_dir,
        dry_run=True,
        exclude_private=True,
        module_enabled=True,
    )
    assert load_calls["count"] == 1

    # 3. Watchdog non-/proc fallback never calls host-wide `ps -E -ax`
    ps_invocations: list[list[str]] = []
    orig_subproc_run = subprocess.run

    def _spy_ps_run(argv: Any, *a: Any, **kw: Any):
        if isinstance(argv, list) and argv and argv[0] == "ps":
            ps_invocations.append(list(argv))
            if "-o" in argv and "pid=,ppid=,pgid=" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout=f"  99999 {os.getpid()} 88888\n", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        return orig_subproc_run(argv, *a, **kw)

    monkeypatch.setattr(watchdog.subprocess, "run", _spy_ps_run)
    if not Path("/proc").is_dir():
        watchdog.sweep_descendants_by_run_token("tok-unit-check", root_pid=99999, pgid=88888)
        assert ps_invocations
        for cmd in ps_invocations:
            assert not ("-E" in cmd and "-ax" in cmd), f"Host-wide ps -E -ax forbidden: {cmd}"
        assert any("-E" in cmd and "-p" in cmd for cmd in ps_invocations)
