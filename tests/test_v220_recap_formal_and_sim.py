"""Verification tests for EPIC_080_RCP S2-03: Lean 4 #130, $0 Sim-Lab #33, AST ratchet,
Handbook #61, 60-second disposable trial onboarding, docs/i18n sync & $0 assistant Q&A.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for _p in (FRAMEWORK, SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import check_cns_invariants  # noqa: E402
import cns_control  # noqa: E402
import cns_recap  # noqa: E402
import cns_sim  # noqa: E402
import cns_version  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams as streams_mod  # noqa: E402


def _init_repo(tmp_path: Path, name: str = "recap_doc_repo") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True, capture_output=True)
    (repo / "cns").mkdir()
    (repo / "cns" / "cns_repo_config.yaml").write_text("repo_id: recap-doc-test\n", encoding="utf-8")
    (repo / "README.md").write_text("# Test\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    return repo


def test_cns_version_stays_at_2191() -> None:
    assert cns_version.CNS_VERSION == "2.19.1"


def test_lean_130_recap_matrix_registered_zero_sorry_and_check_passes() -> None:
    lean_file = ROOT / "formal" / "lean" / "CnsFormal" / "RecapAndBriefGateMatrix.lean"
    lean_root = ROOT / "formal" / "lean" / "CnsFormal.lean"
    exporter = ROOT / "scripts" / "export_cns_tables_to_lean.py"

    assert lean_file.is_file()
    txt = lean_file.read_text(encoding="utf-8")
    assert not re.search(r"\bsorry\b|\badmit\b|\baxiom\b", txt)
    assert "theorem table_matches_model" in txt
    pub_theorems = re.findall(r"(?m)^\s*theorem\s+", txt)
    assert len(pub_theorems) == 9
    assert "import CnsFormal.RecapAndBriefGateMatrix" in lean_root.read_text(encoding="utf-8")
    assert '"CnsFormal/RecapAndBriefGateMatrix.lean"' in exporter.read_text(encoding="utf-8")

    # Exhaustive 128-state parity check between live Python gate and exported Lean table arms.
    arm_re = re.compile(
        r"^\s*\|\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*"
        r"(true|false),\s*(true|false),\s*(true|false)\s*=>\s*RecapAndBriefDecision\.([a-z_]+)\s*$",
        re.M,
    )
    arms = arm_re.findall(txt)
    assert len(arms) == 128
    for row in arms:
        args = [tok == "true" for tok in row[:7]]
        expected_dec = row[7]
        assert cns_recap.evaluate_recap_and_brief_gate(*args) == expected_dec

    # Verify live exporter under `python3 -O --check`.
    proc = subprocess.run(
        [sys.executable, "-O", str(exporter), "--check"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"


def test_sim_lab_33_recap_scenario_passes_at_zero_cost() -> None:
    res = cns_sim.run_sim_lab(suite="recap")
    assert res["suite"] == "recap"
    assert res["total_count"] == 1
    assert res["passed_count"] == 1, res
    assert res["all_passed"] is True, res
    assert res["token_cost_usd"] == 0.0
    assert res["scenarios"][0]["id"] == "recap_anti_yolo_and_session_finder"
    assert res["rubric_grade"]["passed"] is True


def test_ast_ratchet_passes_live_and_catches_violations(tmp_path: Path) -> None:
    live_errors: list[str] = []
    check_cns_invariants.check_v220_epic080_recap_and_brief_ratchet(live_errors, repo_root=ROOT)
    assert live_errors == [], live_errors

    # Synthetic negative test: missing trial doc, banned import, skill drift.
    fake = tmp_path / "fake_repo"
    (fake / "framework").mkdir(parents=True)
    (fake / "framework" / "cns_recap.py").write_text("import urllib.request\n", encoding="utf-8")
    for rel in (
        ".agents/skills/cns-recap/SKILL.md",
        "plugins/agent-plugin/skills/cns-recap/SKILL.md",
        "plugins/antigravity-swarmcns/skills/cns-recap/SKILL.md",
        "plugins/claude-swarmcns/skills/cns-recap/SKILL.md",
    ):
        p = fake / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("drift\n" if "claude" in rel else "base\n", encoding="utf-8")

    neg_errors: list[str] = []
    check_cns_invariants.check_v220_epic080_recap_and_brief_ratchet(neg_errors, repo_root=fake)
    joined = "\n".join(neg_errors)
    assert "urllib.request" in joined
    assert "differs from" in joined
    assert "RecapAndBriefGateMatrix.lean" in joined
    assert "recap_anti_yolo_and_session_finder" in joined
    assert "DISPOSABLE_60S_TRIAL_PROMPT.md" in joined


def test_handbook_61_trial_doc_and_frontdoor_i18n_sync() -> None:
    hb61 = ROOT / "docs" / "handbooks" / "HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md"
    assert hb61.is_file()
    hb61_txt = hb61.read_text(encoding="utf-8")
    for tok in (
        "1. Executive Summary",
        "2. Real-World Use Cases",
        "3. Concrete High-Level Worked Example",
        "4. Step-by-Step Setup & Implementation Guide",
        "5. Full Technical Specification & Reference Details",
        "RecapAndBriefGateMatrix.lean",
        "recap_anti_yolo_and_session_finder",
        "52/52/2/7/14/20/94/97",
    ):
        assert tok in hb61_txt, f"Handbook #61 missing {tok!r}"

    hb_readme = (ROOT / "docs" / "handbooks" / "README.md").read_text(encoding="utf-8")
    assert "All 62 Handbooks by Domain" in hb_readme
    assert "HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md" in hb_readme

    trial = ROOT / "instructions" / "DISPOSABLE_60S_TRIAL_PROMPT.md"
    assert trial.is_file()
    trial_txt = trial.read_text(encoding="utf-8")
    for tok in ("cns init", "cns recap", "cns attention", "cns find-session", "rm -rf /tmp/cns-60s-trial"):
        assert tok in trial_txt, f"Trial prompt missing {tok!r}"

    # Verify front-door SHA-256 sync and external-reader hygiene across all 7 localized docs + English.
    i18n_errors: list[str] = []
    check_cns_invariants.check_i18n_frontdoor_sync(i18n_errors, repo_root=ROOT)
    assert i18n_errors == [], i18n_errors

    hyg_errors: list[str] = []
    check_cns_invariants.check_frontdoor_external_hygiene(hyg_errors, repo_root=ROOT)
    assert hyg_errors == [], hyg_errors

    for name in ("README.md", "QUICKSTART.md"):
        src_txt = (ROOT / name).read_text(encoding="utf-8")
        assert "EPIC_080_RCP" not in src_txt
        assert "DISPOSABLE_60S_TRIAL_PROMPT.md" in src_txt
        assert "/recap" in src_txt


def test_assistant_knowledge_and_chat_cover_recap_anti_yolo_and_session_finder(tmp_path: Path) -> None:
    knowledge = (FRAMEWORK / "CNS_ASSISTANT_KNOWLEDGE.md").read_text(encoding="utf-8")
    for tok in (
        "52/52/2/7/14/20/94/97",
        "`97` MCP tools",
        "131` Lean 4 modules",
        "1,124` public",
        "34` `$0` Sim-Lab scenarios",
        "62` step-by-step operational handbooks",
        "RecapAndBriefGateMatrix",
        "DISPOSABLE_60S_TRIAL_PROMPT.md",
        "Anti-YOLO",
        "cns find-session",
    ):
        assert tok in knowledge, f"CNS_ASSISTANT_KNOWLEDGE.md missing {tok!r}"

    repo = _init_repo(tmp_path)
    snap = streams_mod.collect_repo_snapshot(repo, epic_mod=epic_mod)
    res = cns_control.handle_chat_message(
        repo,
        snap,
        "How do /recap, Anti-YOLO blast-radius briefs, cns find-session, and the 60-second disposable trial work?",
        writable=False,
    )
    assert res["provider"] == "local"
    for tok in (
        "cns recap",
        "cns_recap",
        "Anti-YOLO",
        "blast-radius",
        "cns find-session",
        "DISPOSABLE_60S_TRIAL_PROMPT.md",
        "RecapAndBriefGateMatrix.lean",
        "52/52/2/7/14/20/94/97",
    ):
        assert tok in res["reply"], f"Chat reply missing {tok!r}: {res['reply']}"


def test_verification_and_cli_docs_reflect_epic080_totals() -> None:
    ver = (ROOT / "docs" / "VERIFICATION.md").read_text(encoding="utf-8")
    for tok in (
        "132 Lean 4 modules with `1,131` public theorems",
        "RecapAndBriefGateMatrix.lean",
        "33` scenarios total",
        "recap_anti_yolo_and_session_finder",
    ):
        assert tok in ver, f"docs/VERIFICATION.md missing {tok!r}"

    cli = (ROOT / "docs" / "CLI_REFERENCE.md").read_text(encoding="utf-8")
    for tok in ("cns recap", "cns find-session", "cns recall --sessions", "cns_recap", "`97` tools"):
        assert tok in cli, f"docs/CLI_REFERENCE.md missing {tok!r}"

    tour = (ROOT / "docs" / "DASHBOARD_TOUR.md").read_text(encoding="utf-8")
    for tok in ("Active Workstreams", "Find Session", "Anti-YOLO blast-radius", "/api/kanban.json", "3,947"):
        assert tok in tour, f"docs/DASHBOARD_TOUR.md missing {tok!r}"


def test_sim_template_and_catalog_count_parity() -> None:
    sim_src = (FRAMEWORK / "cns_sim.py").read_text(encoding="utf-8")
    assert '"k8s", "recap"' in sim_src
    assert "35 total" in sim_src
    assert "recap=1" in sim_src
    assert "all 35 scenarios" in sim_src

    hb61 = (ROOT / "docs" / "handbooks" / "HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md").read_text(encoding="utf-8")
    assert "check_v220_epic080_recap_and_brief_ratchet" not in hb61

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "3,947 UI keys" in readme
    assert "129 FAQs" in readme
    assert "docs/CAPABILITIES.md" in readme

    qs = (ROOT / "QUICKSTART.md").read_text(encoding="utf-8")
    assert "132` Lean 4 modules / `1,335` theorems" in qs
    assert "35` `$0` Sim-Lab scenarios" in qs
    assert "129` Q&A" in qs
    assert "62 Operational Handbooks" in qs
    assert "3,947` keys" in qs

    faq = (ROOT / "docs" / "FAQ.md").read_text(encoding="utf-8")
    assert "3,947` UI keys" in faq
    assert "52/52/2/7/14/20/94/97" in faq
    assert "91` offline tools" in faq
